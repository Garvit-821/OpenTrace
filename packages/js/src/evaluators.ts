/** Deterministic evaluator plugins and registry matching `opentrace_evaluators` (M2-03). */

import {
  canonicalJson,
  checkCleanText,
  MAX_ERROR_MESSAGE_BYTES,
  redactSecrets,
  redactUrlUserinfo,
  replaceLoneSurrogates,
} from "./core.js";
import type {
  CanonicalCase,
  EvaluationResult,
  Evaluator,
  GenerationResponse,
  MetricDefinition,
  MetricScale,
  ResultFamily,
  ValidationIssue,
  ValidationResult,
} from "./types.js";

const UNIT_SCALE: MetricScale = { kind: "unit_interval", min_value: 0.0, max_value: 1.0 };
const CODE_FENCE_RE = /^\s*```(?:[A-Za-z0-9_-]+)?\s*\r?\n([\s\S]*?)\r?\n\s*```\s*$/;
const MAX_SCHEMA_DEPTH = 64;
const MAX_EXPLANATION_CHARS = 512;

function sanitizeExplanation(value: string, limit = MAX_EXPLANATION_CHARS): string {
  return replaceLoneSurrogates(value.replaceAll("\x00", "\\u0000")).slice(0, limit);
}

function isPlainRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function rejectUnknownKeys(config: Record<string, unknown>, allowed: readonly string[]): ValidationIssue[] {
  const allowedSet = new Set(allowed);
  const issues: ValidationIssue[] = [];
  for (const key of Object.keys(config)) {
    if (!allowedSet.has(key)) {
      issues.push({
        loc: [key.slice(0, 64)],
        message: "Extra inputs are not permitted",
        code: "extra_forbidden",
      });
    }
  }
  return issues;
}

function notApplicableInference(metricKey: string): EvaluationResult {
  return {
    metric_key: metricKey,
    family: "deterministic",
    status: "not_applicable",
    score_numeric: null,
    explanation: "Model inference did not succeed; output cannot be scored.",
  };
}

function configErrorResult(metricKey: string, issues: readonly ValidationIssue[]): EvaluationResult {
  const first = issues[0];
  const locPath = first && first.loc.length > 0 ? first.loc.join(".") : "config";
  const msg = first ? `Invalid evaluator config at ${locPath}: ${first.message}` : "Invalid evaluator config";
  return {
    metric_key: metricKey,
    family: "deterministic",
    status: "error",
    score_numeric: null,
    error_type: "invalid_evaluator_config",
    error_message_redacted: msg,
  };
}

function hasNonFiniteOrDeep(
  node: unknown,
  depth: number,
  maxDepth = 512,
): { nonFinite: boolean; tooDeep: boolean } {
  if (depth > maxDepth) {
    return { nonFinite: false, tooDeep: true };
  }
  if (typeof node === "number") {
    return { nonFinite: !Number.isFinite(node), tooDeep: false };
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      const check = hasNonFiniteOrDeep(item, depth + 1, maxDepth);
      if (check.nonFinite || check.tooDeep) {
        return check;
      }
    }
  } else if (isPlainRecord(node)) {
    for (const val of Object.values(node)) {
      const check = hasNonFiniteOrDeep(val, depth + 1, maxDepth);
      if (check.nonFinite || check.tooDeep) {
        return check;
      }
    }
  }
  return { nonFinite: false, tooDeep: false };
}

function parseJsonOutput(
  rawText: string,
  allowCodeFence: boolean,
  forbidNonFinite: boolean,
): { parsed?: unknown; error?: string } {
  let candidate = rawText.trim();
  if (allowCodeFence) {
    const fenced = CODE_FENCE_RE.exec(candidate);
    if (fenced?.[1] !== undefined) {
      candidate = fenced[1].trim();
    }
  }
  let parsed: unknown;
  try {
    parsed = JSON.parse(candidate);
  } catch (err) {
    const msg = err instanceof Error ? err.message : "Invalid JSON";
    return { error: sanitizeExplanation(`Malformed JSON: ${msg}`, 200) };
  }
  const inspect = hasNonFiniteOrDeep(parsed, 0);
  if (inspect.tooDeep) {
    return { error: "Malformed JSON: excessive nesting depth." };
  }
  if (forbidNonFinite && inspect.nonFinite) {
    return { error: "Malformed JSON: Non-finite floating-point literal is not allowed" };
  }
  return { parsed };
}

function activeText(output: GenerationResponse): string | null {
  if (output.status !== "succeeded" || output.output_text == null) {
    return null;
  }
  return output.output_text;
}

function okValidation(): ValidationResult {
  return { ok: true, issues: [] };
}

function failValidation(...issues: ValidationIssue[]): ValidationResult {
  return { ok: false, issues };
}

/** Exact string match evaluator against configured `expected` or `case.reference_output`. */
export class ExactMatchEvaluator implements Evaluator {
  readonly name = "exact";
  readonly version = "1.0.0";
  readonly family: ResultFamily = "deterministic";
  readonly metricDefinitions: readonly MetricDefinition[] = [
    {
      key: "exact_match",
      name: "Exact match",
      direction: "higher_is_better",
      scale: UNIT_SCALE,
      aggregation: "rate",
      family: "deterministic",
      evaluator_version: this.version,
      eligibility: "has_reference_output_or_expected",
      description: "1.0 when normalized model output matches expected text exactly.",
    },
  ];

  validateConfig(config: Record<string, unknown>): ValidationResult {
    if (!isPlainRecord(config)) {
      return failValidation({ loc: [], message: "Evaluator config must be a mapping", code: "dict_type" });
    }
    const issues = rejectUnknownKeys(config, [
      "expected",
      "use_reference_output",
      "case_sensitive",
      "strip_whitespace",
      "normalize_whitespace",
    ]);
    const expected = config.expected;
    if (expected !== undefined && expected !== null) {
      if (typeof expected !== "string") {
        issues.push({ loc: ["expected"], message: "expected must be a string or null", code: "string_type" });
      } else {
        try {
          checkCleanText(expected, "expected", true);
        } catch (err) {
          issues.push({ loc: ["expected"], message: (err as Error).message, code: "value_error" });
        }
      }
    }
    for (const flag of [
      "use_reference_output",
      "case_sensitive",
      "strip_whitespace",
      "normalize_whitespace",
    ] as const) {
      if (config[flag] !== undefined && typeof config[flag] !== "boolean") {
        issues.push({ loc: [flag], message: `${flag} must be a boolean`, code: "bool_type" });
      }
    }
    const useRef = config.use_reference_output ?? true;
    if ((expected === undefined || expected === null) && useRef === false) {
      issues.push({
        loc: [],
        message: "either expected must be set or use_reference_output must be true",
        code: "value_error",
      });
    }
    return issues.length > 0 ? failValidation(...issues) : okValidation();
  }

  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[] {
    const val = this.validateConfig(config);
    if (!val.ok) {
      return [configErrorResult("exact_match", val.issues)];
    }
    const text = activeText(output);
    if (text === null) {
      return [notApplicableInference("exact_match")];
    }

    let target: string | null = typeof config.expected === "string" ? config.expected : null;
    if (target === null) {
      if (caseItem.reference_output == null) {
        return [
          {
            metric_key: "exact_match",
            family: "deterministic",
            status: "not_applicable",
            score_numeric: null,
            explanation: "Case declares no reference_output for exact match.",
          },
        ];
      }
      target =
        typeof caseItem.reference_output === "string"
          ? caseItem.reference_output
          : canonicalJson(caseItem.reference_output);
    }

    const normalizeWs = Boolean(config.normalize_whitespace ?? false);
    const stripWs = Boolean(config.strip_whitespace ?? true);
    const caseSensitive = Boolean(config.case_sensitive ?? true);

    let actual = text;
    let expectedText = target;
    if (normalizeWs) {
      actual = actual.trim().replace(/\s+/g, " ");
      expectedText = expectedText.trim().replace(/\s+/g, " ");
    } else if (stripWs) {
      actual = actual.trim();
      expectedText = expectedText.trim();
    }
    if (!caseSensitive) {
      actual = actual.toLowerCase();
      expectedText = expectedText.toLowerCase();
    }
    const matched = actual === expectedText;
    return [
      {
        metric_key: "exact_match",
        family: "deterministic",
        status: "scored",
        score_numeric: matched ? 1.0 : 0.0,
        score_label: matched ? "match" : "mismatch",
        scale: UNIT_SCALE,
        direction: "higher_is_better",
        explanation: matched ? "Output matches expected text." : "Output differs from expected text.",
      },
    ];
  }
}

/** Checks whether output contains (or avoids) configured non-empty substrings. */
export class ContainsEvaluator implements Evaluator {
  readonly name = "contains";
  readonly version = "1.0.0";
  readonly family: ResultFamily = "deterministic";
  readonly metricDefinitions: readonly MetricDefinition[] = [
    {
      key: "contains_match",
      name: "Substring match",
      direction: "higher_is_better",
      scale: UNIT_SCALE,
      aggregation: "rate",
      family: "deterministic",
      evaluator_version: this.version,
      eligibility: "all",
      description: "1.0 when configured substring condition holds.",
    },
  ];

  validateConfig(config: Record<string, unknown>): ValidationResult {
    if (!isPlainRecord(config)) {
      return failValidation({ loc: [], message: "Evaluator config must be a mapping", code: "dict_type" });
    }
    const issues = rejectUnknownKeys(config, ["substrings", "mode", "case_sensitive", "negate"]);
    const subs = config.substrings;
    if (!Array.isArray(subs) || subs.length < 1 || subs.length > 64) {
      issues.push({
        loc: ["substrings"],
        message: "substrings must be an array of 1 to 64 non-blank strings",
        code: "list_error",
      });
    } else {
      for (let i = 0; i < subs.length; i += 1) {
        const sub = subs[i];
        if (typeof sub !== "string") {
          issues.push({
            loc: ["substrings", String(i)],
            message: "substring must be a string",
            code: "string_type",
          });
          continue;
        }
        try {
          checkCleanText(sub, `substrings[${i}]`, false);
        } catch (err) {
          issues.push({
            loc: ["substrings", String(i)],
            message: (err as Error).message,
            code: "value_error",
          });
        }
      }
    }
    if (config.mode !== undefined && config.mode !== "all" && config.mode !== "any") {
      issues.push({ loc: ["mode"], message: "mode must be 'all' or 'any'", code: "literal_error" });
    }
    for (const flag of ["case_sensitive", "negate"] as const) {
      if (config[flag] !== undefined && typeof config[flag] !== "boolean") {
        issues.push({ loc: [flag], message: `${flag} must be a boolean`, code: "bool_type" });
      }
    }
    return issues.length > 0 ? failValidation(...issues) : okValidation();
  }

  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[] {
    void caseItem;
    const val = this.validateConfig(config);
    if (!val.ok) {
      return [configErrorResult("contains_match", val.issues)];
    }
    const text = activeText(output);
    if (text === null) {
      return [notApplicableInference("contains_match")];
    }

    const caseSensitive = Boolean(config.case_sensitive ?? true);
    const mode = (config.mode as "all" | "any" | undefined) ?? "all";
    const negate = Boolean(config.negate ?? false);
    const haystack = caseSensitive ? text : text.toLowerCase();

    const uniqueNeedles: string[] = [];
    const seen = new Set<string>();
    for (const raw of config.substrings as string[]) {
      const needle = caseSensitive ? raw : raw.toLowerCase();
      if (!seen.has(needle)) {
        seen.add(needle);
        uniqueNeedles.push(needle);
      }
    }
    const matchedCount = uniqueNeedles.filter((needle) => haystack.includes(needle)).length;
    const rawPass = mode === "all" ? matchedCount === uniqueNeedles.length : matchedCount > 0;
    const passed = negate ? !rawPass : rawPass;

    return [
      {
        metric_key: "contains_match",
        family: "deterministic",
        status: "scored",
        score_numeric: passed ? 1.0 : 0.0,
        score_label: passed ? "match" : "mismatch",
        scale: UNIT_SCALE,
        direction: "higher_is_better",
        explanation: `Matched ${matchedCount}/${uniqueNeedles.length} configured substrings (mode=${mode}).`,
        evidence: { matched_count: matchedCount, total_substrings: uniqueNeedles.length },
      },
    ];
  }
}

const REGEX_FLAG_MAP: Record<string, string> = {
  IGNORECASE: "i",
  MULTILINE: "m",
  DOTALL: "s",
};

/** Regular-expression matching evaluator (`search` or `fullmatch`) with input-size caps. */
export class RegexEvaluator implements Evaluator {
  readonly name = "regex";
  readonly version = "1.0.0";
  readonly family: ResultFamily = "deterministic";
  readonly metricDefinitions: readonly MetricDefinition[] = [
    {
      key: "regex_match",
      name: "Regex match",
      direction: "higher_is_better",
      scale: UNIT_SCALE,
      aggregation: "rate",
      family: "deterministic",
      evaluator_version: this.version,
      eligibility: "all",
      description: "1.0 when configured regular expression condition holds.",
    },
  ];

  validateConfig(config: Record<string, unknown>): ValidationResult {
    if (!isPlainRecord(config)) {
      return failValidation({ loc: [], message: "Evaluator config must be a mapping", code: "dict_type" });
    }
    const issues = rejectUnknownKeys(config, ["pattern", "flags", "match_mode", "negate", "max_input_chars"]);
    const pattern = config.pattern;
    if (typeof pattern !== "string" || pattern.length < 1 || pattern.length > 2000) {
      issues.push({
        loc: ["pattern"],
        message: "pattern must be a non-empty string up to 2000 characters",
        code: "value_error",
      });
    } else {
      try {
        checkCleanText(pattern, "pattern", false);
        new RegExp(pattern);
      } catch {
        issues.push({ loc: ["pattern"], message: "invalid regular expression syntax", code: "value_error" });
      }
    }
    if (config.flags !== undefined) {
      if (
        !Array.isArray(config.flags) ||
        config.flags.some((f) => typeof f !== "string" || !(f in REGEX_FLAG_MAP))
      ) {
        issues.push({
          loc: ["flags"],
          message: "flags must be a subset of IGNORECASE, MULTILINE, DOTALL",
          code: "literal_error",
        });
      }
    }
    if (
      config.match_mode !== undefined &&
      config.match_mode !== "search" &&
      config.match_mode !== "fullmatch"
    ) {
      issues.push({
        loc: ["match_mode"],
        message: "match_mode must be 'search' or 'fullmatch'",
        code: "literal_error",
      });
    }
    if (config.negate !== undefined && typeof config.negate !== "boolean") {
      issues.push({ loc: ["negate"], message: "negate must be a boolean", code: "bool_type" });
    }
    if (config.max_input_chars !== undefined) {
      const limit = config.max_input_chars;
      if (typeof limit !== "number" || !Number.isInteger(limit) || limit < 1 || limit > 2_000_000) {
        issues.push({
          loc: ["max_input_chars"],
          message: "max_input_chars must be an integer between 1 and 2000000",
          code: "value_error",
        });
      }
    }
    return issues.length > 0 ? failValidation(...issues) : okValidation();
  }

  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[] {
    void caseItem;
    const val = this.validateConfig(config);
    if (!val.ok) {
      return [configErrorResult("regex_match", val.issues)];
    }
    const text = activeText(output);
    if (text === null) {
      return [notApplicableInference("regex_match")];
    }

    const maxChars = (config.max_input_chars as number | undefined) ?? 200_000;
    if (text.length > maxChars) {
      return [
        {
          metric_key: "regex_match",
          family: "deterministic",
          status: "error",
          score_numeric: null,
          error_type: "output_too_large",
          error_message_redacted: `Output exceeds max_input_chars (${maxChars}).`,
        },
      ];
    }

    const flagNames = (config.flags as string[] | undefined) ?? [];
    const flagStr = [...new Set(flagNames.map((f) => REGEX_FLAG_MAP[f] ?? ""))].join("");
    const pattern = config.pattern as string;
    const matchMode = (config.match_mode as "search" | "fullmatch" | undefined) ?? "search";
    const negate = Boolean(config.negate ?? false);

    let matched: boolean;
    if (matchMode === "fullmatch") {
      // Sticky 'y' anchors start at index 0 while '(?![\s\S])' enforces end-of-string even under 'm' flag.
      const fullRe = new RegExp(`(?:${pattern})(?![\\s\\S])`, `${flagStr}y`);
      matched = fullRe.test(text);
    } else {
      matched = new RegExp(pattern, flagStr).test(text);
    }
    const passed = negate ? !matched : matched;
    return [
      {
        metric_key: "regex_match",
        family: "deterministic",
        status: "scored",
        score_numeric: passed ? 1.0 : 0.0,
        score_label: passed ? "match" : "mismatch",
        scale: UNIT_SCALE,
        direction: "higher_is_better",
        explanation: passed ? "Output matches regex condition." : "Output fails regex condition.",
      },
    ];
  }
}

/** Validates RFC 8259 JSON syntax and optional container type (`any`, `object`, `array`). */
export class JsonValidEvaluator implements Evaluator {
  readonly name = "json_valid";
  readonly version = "1.0.0";
  readonly family: ResultFamily = "deterministic";
  readonly metricDefinitions: readonly MetricDefinition[] = [
    {
      key: "structured_output_validity",
      name: "Structured-output validity",
      direction: "higher_is_better",
      scale: UNIT_SCALE,
      aggregation: "rate",
      family: "deterministic",
      evaluator_version: this.version,
      eligibility: "all",
      description: "1.0 when model output parses as valid JSON.",
    },
  ];

  validateConfig(config: Record<string, unknown>): ValidationResult {
    if (!isPlainRecord(config)) {
      return failValidation({ loc: [], message: "Evaluator config must be a mapping", code: "dict_type" });
    }
    const issues = rejectUnknownKeys(config, ["allow_code_fence", "require_type", "forbid_non_finite"]);
    for (const flag of ["allow_code_fence", "forbid_non_finite"] as const) {
      if (config[flag] !== undefined && typeof config[flag] !== "boolean") {
        issues.push({ loc: [flag], message: `${flag} must be a boolean`, code: "bool_type" });
      }
    }
    if (
      config.require_type !== undefined &&
      !["any", "object", "array"].includes(String(config.require_type))
    ) {
      issues.push({
        loc: ["require_type"],
        message: "require_type must be any, object, or array",
        code: "literal_error",
      });
    }
    return issues.length > 0 ? failValidation(...issues) : okValidation();
  }

  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[] {
    void caseItem;
    const val = this.validateConfig(config);
    if (!val.ok) {
      return [configErrorResult("structured_output_validity", val.issues)];
    }
    const text = activeText(output);
    if (text === null) {
      return [notApplicableInference("structured_output_validity")];
    }
    const allowFence = Boolean(config.allow_code_fence ?? false);
    const forbidNonFinite = Boolean(config.forbid_non_finite ?? true);
    const requireType = (config.require_type as "any" | "object" | "array" | undefined) ?? "any";

    const { parsed, error } = parseJsonOutput(text, allowFence, forbidNonFinite);
    if (error !== undefined) {
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "scored",
          score_numeric: 0.0,
          score_label: "invalid",
          scale: UNIT_SCALE,
          direction: "higher_is_better",
          explanation: error,
        },
      ];
    }
    if (requireType === "object" && !isPlainRecord(parsed)) {
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "scored",
          score_numeric: 0.0,
          score_label: "invalid",
          scale: UNIT_SCALE,
          direction: "higher_is_better",
          explanation: "Expected JSON object.",
        },
      ];
    }
    if (requireType === "array" && !Array.isArray(parsed)) {
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "scored",
          score_numeric: 0.0,
          score_label: "invalid",
          scale: UNIT_SCALE,
          direction: "higher_is_better",
          explanation: "Expected JSON array.",
        },
      ];
    }
    return [
      {
        metric_key: "structured_output_validity",
        family: "deterministic",
        status: "scored",
        score_numeric: 1.0,
        score_label: "valid",
        scale: UNIT_SCALE,
        direction: "higher_is_better",
        explanation: "Output parses as valid JSON.",
      },
    ];
  }
}

const VALID_SCHEMA_TYPES = new Set(["object", "array", "string", "number", "integer", "boolean", "null"]);
const EMAIL_FORMAT_RE = /^[^\s@]+@[^\s@]+\.[^\s@]+$/;
const UUID_FORMAT_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;
const IPV4_FORMAT_RE = /^(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)(?:\.(?:25[0-5]|2[0-4]\d|1\d\d|[1-9]?\d)){3}$/;
const DATE_FORMAT_RE = /^\d{4}-\d{2}-\d{2}$/;

class SchemaRefError extends Error {
  readonly code: string;
  constructor(code: string, message: string) {
    super(message);
    this.code = code;
  }
}

function validateSchemaStructure(node: unknown, depth = 0): void {
  if (depth > MAX_SCHEMA_DEPTH) {
    throw new Error(`JSON Schema exceeds maximum nesting depth of ${MAX_SCHEMA_DEPTH}`);
  }
  if (Array.isArray(node)) {
    for (const item of node) {
      validateSchemaStructure(item, depth + 1);
    }
    return;
  }
  if (!isPlainRecord(node)) {
    throw new Error("JSON Schema nodes must be objects");
  }
  for (const key of ["$ref", "$dynamicRef"] as const) {
    const ref = node[key];
    if (ref !== undefined && (typeof ref !== "string" || !ref.startsWith("#"))) {
      throw new Error("only local '#' JSON Pointer schema references are permitted");
    }
  }
  if (node.type !== undefined) {
    const types = Array.isArray(node.type) ? node.type : [node.type];
    if (types.length === 0 || types.some((t) => typeof t !== "string" || !VALID_SCHEMA_TYPES.has(t))) {
      throw new Error("invalid JSON Schema at type");
    }
  }
  for (const sub of ["items", "additionalProperties", "not"] as const) {
    if (node[sub] !== undefined && typeof node[sub] !== "boolean") {
      validateSchemaStructure(node[sub], depth + 1);
    }
  }
  for (const mapKey of ["properties", "$defs", "definitions"] as const) {
    const mapping = node[mapKey];
    if (mapping !== undefined) {
      if (!isPlainRecord(mapping)) {
        throw new Error(`invalid JSON Schema at ${mapKey}`);
      }
      for (const child of Object.values(mapping)) {
        validateSchemaStructure(child, depth + 1);
      }
    }
  }
  for (const arrKey of ["allOf", "anyOf", "oneOf"] as const) {
    const arr = node[arrKey];
    if (arr !== undefined) {
      if (!Array.isArray(arr) || arr.length === 0) {
        throw new Error(`invalid JSON Schema at ${arrKey}`);
      }
      for (const child of arr) {
        validateSchemaStructure(child, depth + 1);
      }
    }
  }
}

function resolvePointer(root: Record<string, unknown>, pointer: string): unknown {
  if (pointer === "#") {
    return root;
  }
  if (!pointer.startsWith("#/")) {
    throw new SchemaRefError("unresolvable_schema_ref", "JSON Schema contains an unresolvable $ref pointer.");
  }
  const parts = pointer
    .slice(2)
    .split("/")
    .map((p) => p.replaceAll("~1", "/").replaceAll("~0", "~"));
  let current: unknown = root;
  for (const part of parts) {
    if (!isPlainRecord(current) || !(part in current)) {
      throw new SchemaRefError(
        "unresolvable_schema_ref",
        "JSON Schema contains an unresolvable $ref pointer.",
      );
    }
    current = current[part];
  }
  if (!isPlainRecord(current) && typeof current !== "boolean") {
    throw new SchemaRefError("unresolvable_schema_ref", "JSON Schema $ref target must be a schema object.");
  }
  return current;
}

function matchesJsonType(value: unknown, expectedType: string): boolean {
  switch (expectedType) {
    case "null":
      return value === null;
    case "boolean":
      return typeof value === "boolean";
    case "string":
      return typeof value === "string";
    case "number":
      return typeof value === "number" && Number.isFinite(value);
    case "integer":
      return typeof value === "number" && Number.isInteger(value);
    case "array":
      return Array.isArray(value);
    case "object":
      return isPlainRecord(value);
    default:
      return false;
  }
}

interface SchemaIssue {
  path: string;
  message: string;
}

function validateAgainstSchema(
  root: Record<string, unknown>,
  schemaNode: unknown,
  value: unknown,
  path: string,
  depth: number,
  activeRefs: Set<string>,
): SchemaIssue[] {
  if (depth > MAX_SCHEMA_DEPTH) {
    throw new SchemaRefError("cyclic_schema_ref", "JSON Schema evaluation exceeded recursion limit.");
  }
  if (schemaNode === true) {
    return [];
  }
  if (schemaNode === false) {
    return [{ path, message: "False schema forbids value" }];
  }
  if (!isPlainRecord(schemaNode)) {
    return [{ path, message: "Invalid schema node" }];
  }
  if (typeof schemaNode.$ref === "string") {
    if (activeRefs.has(schemaNode.$ref)) {
      throw new SchemaRefError("cyclic_schema_ref", "JSON Schema evaluation exceeded recursion limit.");
    }
    const resolved = resolvePointer(root, schemaNode.$ref);
    const nextRefs = new Set(activeRefs);
    nextRefs.add(schemaNode.$ref);
    return validateAgainstSchema(root, resolved, value, path, depth + 1, nextRefs);
  }

  const errors: SchemaIssue[] = [];
  if (schemaNode.type !== undefined) {
    const allowed = Array.isArray(schemaNode.type) ? schemaNode.type : [schemaNode.type];
    if (!allowed.some((t) => typeof t === "string" && matchesJsonType(value, t))) {
      errors.push({ path, message: `Value is not of type ${allowed.join(" | ")}` });
      return errors;
    }
  }
  if (schemaNode.const !== undefined && canonicalJson(value) !== canonicalJson(schemaNode.const)) {
    errors.push({ path, message: "Value does not match required const" });
  }
  if (Array.isArray(schemaNode.enum)) {
    const targetCanonical = canonicalJson(value);
    if (!schemaNode.enum.some((item) => canonicalJson(item) === targetCanonical)) {
      errors.push({ path, message: "Value is not one of the allowed enum values" });
    }
  }
  if (typeof value === "string") {
    if (typeof schemaNode.minLength === "number" && [...value].length < schemaNode.minLength) {
      errors.push({ path, message: `String shorter than minLength (${schemaNode.minLength})` });
    }
    if (typeof schemaNode.maxLength === "number" && [...value].length > schemaNode.maxLength) {
      errors.push({ path, message: `String exceeds maxLength (${schemaNode.maxLength})` });
    }
    if (typeof schemaNode.pattern === "string" && !new RegExp(schemaNode.pattern).test(value)) {
      errors.push({ path, message: "String does not match schema pattern" });
    }
    if (typeof schemaNode.format === "string") {
      const fmt = schemaNode.format;
      const validFmt =
        (fmt === "email" && EMAIL_FORMAT_RE.test(value)) ||
        (fmt === "uuid" && UUID_FORMAT_RE.test(value)) ||
        (fmt === "ipv4" && IPV4_FORMAT_RE.test(value)) ||
        (fmt === "date" && DATE_FORMAT_RE.test(value)) ||
        (fmt === "date-time" && !Number.isNaN(Date.parse(value)) && value.includes("T")) ||
        !["email", "uuid", "ipv4", "date", "date-time"].includes(fmt);
      if (!validFmt) {
        errors.push({ path, message: `String is not valid ${fmt}` });
      }
    }
  }
  if (typeof value === "number") {
    if (typeof schemaNode.minimum === "number" && value < schemaNode.minimum) {
      errors.push({ path, message: `Number is less than minimum (${schemaNode.minimum})` });
    }
    if (typeof schemaNode.maximum === "number" && value > schemaNode.maximum) {
      errors.push({ path, message: `Number exceeds maximum (${schemaNode.maximum})` });
    }
    if (typeof schemaNode.exclusiveMinimum === "number" && value <= schemaNode.exclusiveMinimum) {
      errors.push({ path, message: `Number must be > ${schemaNode.exclusiveMinimum}` });
    }
    if (typeof schemaNode.exclusiveMaximum === "number" && value >= schemaNode.exclusiveMaximum) {
      errors.push({ path, message: `Number must be < ${schemaNode.exclusiveMaximum}` });
    }
  }
  if (Array.isArray(value)) {
    if (typeof schemaNode.minItems === "number" && value.length < schemaNode.minItems) {
      errors.push({ path, message: `Array has fewer than ${schemaNode.minItems} items` });
    }
    if (typeof schemaNode.maxItems === "number" && value.length > schemaNode.maxItems) {
      errors.push({ path, message: `Array exceeds ${schemaNode.maxItems} items` });
    }
    if (schemaNode.items !== undefined) {
      for (let i = 0; i < value.length; i += 1) {
        const childPath = path === "<root>" ? String(i) : `${path}.${i}`;
        errors.push(
          ...validateAgainstSchema(root, schemaNode.items, value[i], childPath, depth + 1, activeRefs),
        );
      }
    }
  }
  if (isPlainRecord(value)) {
    if (Array.isArray(schemaNode.required)) {
      for (const reqKey of schemaNode.required) {
        if (typeof reqKey === "string" && !(reqKey in value)) {
          errors.push({ path, message: `'${sanitizeExplanation(reqKey, 64)}' is a required property` });
        }
      }
    }
    const props = isPlainRecord(schemaNode.properties) ? schemaNode.properties : {};
    for (const [key, propSchema] of Object.entries(props)) {
      if (key in value) {
        const safeKey = sanitizeExplanation(key, 64);
        const childPath = path === "<root>" ? safeKey : `${path}.${safeKey}`;
        errors.push(...validateAgainstSchema(root, propSchema, value[key], childPath, depth + 1, activeRefs));
      }
    }
    if (schemaNode.additionalProperties !== undefined) {
      for (const [key, val] of Object.entries(value)) {
        if (!(key in props)) {
          const safeKey = sanitizeExplanation(key, 64);
          const childPath = path === "<root>" ? safeKey : `${path}.${safeKey}`;
          if (schemaNode.additionalProperties === false) {
            errors.push({ path: childPath, message: "Additional properties are not allowed" });
          } else if (schemaNode.additionalProperties !== true) {
            errors.push(
              ...validateAgainstSchema(
                root,
                schemaNode.additionalProperties,
                val,
                childPath,
                depth + 1,
                activeRefs,
              ),
            );
          }
        }
      }
    }
  }
  if (Array.isArray(schemaNode.allOf)) {
    for (const sub of schemaNode.allOf) {
      errors.push(...validateAgainstSchema(root, sub, value, path, depth + 1, activeRefs));
    }
  }
  if (Array.isArray(schemaNode.anyOf)) {
    const anyPassed = schemaNode.anyOf.some(
      (sub) => validateAgainstSchema(root, sub, value, path, depth + 1, activeRefs).length === 0,
    );
    if (!anyPassed) {
      errors.push({ path, message: "Value failed anyOf schema constraint" });
    }
  }
  if (Array.isArray(schemaNode.oneOf)) {
    const passedCount = schemaNode.oneOf.filter(
      (sub) => validateAgainstSchema(root, sub, value, path, depth + 1, activeRefs).length === 0,
    ).length;
    if (passedCount !== 1) {
      errors.push({ path, message: "Value must match exactly one oneOf schema" });
    }
  }
  if (schemaNode.not !== undefined) {
    if (validateAgainstSchema(root, schemaNode.not, value, path, depth + 1, activeRefs).length === 0) {
      errors.push({ path, message: "Value must not match 'not' schema" });
    }
  }
  return errors;
}

/** Validates JSON output against `case.input.output_schema` or configured fallback JSON Schema. */
export class JsonSchemaEvaluator implements Evaluator {
  readonly name = "json_schema";
  readonly version = "1.0.0";
  readonly family: ResultFamily = "deterministic";
  readonly metricDefinitions: readonly MetricDefinition[] = [
    {
      key: "structured_output_validity",
      name: "Structured-output schema validity",
      direction: "higher_is_better",
      scale: UNIT_SCALE,
      aggregation: "rate",
      family: "deterministic",
      evaluator_version: this.version,
      eligibility: "has_output_schema",
      description: "1.0 when output parses as JSON and conforms to the declared JSON Schema.",
    },
  ];

  validateConfig(config: Record<string, unknown>): ValidationResult {
    if (!isPlainRecord(config)) {
      return failValidation({ loc: [], message: "Evaluator config must be a mapping", code: "dict_type" });
    }
    const issues = rejectUnknownKeys(config, [
      "schema",
      "use_case_schema",
      "allow_code_fence",
      "forbid_non_finite",
    ]);
    const useCaseSchema = config.use_case_schema ?? true;
    if (typeof useCaseSchema !== "boolean") {
      issues.push({
        loc: ["use_case_schema"],
        message: "use_case_schema must be a boolean",
        code: "bool_type",
      });
    }
    for (const flag of ["allow_code_fence", "forbid_non_finite"] as const) {
      if (config[flag] !== undefined && typeof config[flag] !== "boolean") {
        issues.push({ loc: [flag], message: `${flag} must be a boolean`, code: "bool_type" });
      }
    }
    const schema = config.schema;
    if (schema !== undefined && schema !== null) {
      if (!isPlainRecord(schema)) {
        issues.push({ loc: ["schema"], message: "schema must be a JSON Schema object", code: "dict_type" });
      } else {
        try {
          canonicalJson(schema);
          validateSchemaStructure(schema);
        } catch (err) {
          issues.push({ loc: ["schema"], message: (err as Error).message, code: "value_error" });
        }
      }
    }
    if ((schema === undefined || schema === null) && useCaseSchema === false) {
      issues.push({
        loc: [],
        message: "either schema must be configured or use_case_schema must be true",
        code: "value_error",
      });
    }
    return issues.length > 0 ? failValidation(...issues) : okValidation();
  }

  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[] {
    const val = this.validateConfig(config);
    if (!val.ok) {
      return [configErrorResult("structured_output_validity", val.issues)];
    }
    const text = activeText(output);
    if (text === null) {
      return [notApplicableInference("structured_output_validity")];
    }

    const useCase = Boolean(config.use_case_schema ?? true);
    const usingCaseSchema = useCase && caseItem.input.output_schema != null;
    const schema = usingCaseSchema
      ? caseItem.input.output_schema
      : (config.schema as Record<string, unknown> | undefined);
    if (!schema) {
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "not_applicable",
          score_numeric: null,
          explanation: "Case declares no output_schema and config specifies no fallback schema.",
        },
      ];
    }

    if (usingCaseSchema) {
      try {
        validateSchemaStructure(schema);
      } catch (err) {
        return [
          {
            metric_key: "structured_output_validity",
            family: "deterministic",
            status: "error",
            score_numeric: null,
            error_type: "invalid_case_schema",
            error_message_redacted: sanitizeExplanation((err as Error).message, 200),
          },
        ];
      }
    }

    const { parsed, error } = parseJsonOutput(
      text,
      Boolean(config.allow_code_fence ?? false),
      Boolean(config.forbid_non_finite ?? true),
    );
    if (error !== undefined) {
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "scored",
          score_numeric: 0.0,
          score_label: "invalid",
          scale: UNIT_SCALE,
          direction: "higher_is_better",
          explanation: error,
        },
      ];
    }

    let issues: SchemaIssue[];
    try {
      issues = validateAgainstSchema(schema, schema, parsed, "<root>", 0, new Set<string>());
    } catch (err) {
      const code = err instanceof SchemaRefError ? err.code : "json_schema_evaluation_error";
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "error",
          score_numeric: null,
          error_type: code,
          error_message_redacted: sanitizeExplanation((err as Error).message, 200),
        },
      ];
    }

    const first = issues[0];
    if (first) {
      const loc = first.path.slice(0, 64);
      return [
        {
          metric_key: "structured_output_validity",
          family: "deterministic",
          status: "scored",
          score_numeric: 0.0,
          score_label: "invalid",
          scale: UNIT_SCALE,
          direction: "higher_is_better",
          explanation: sanitizeExplanation(`Schema validation failed at ${loc}: ${first.message}`),
          evidence: { error_count: issues.length, first_path: loc },
        },
      ];
    }
    return [
      {
        metric_key: "structured_output_validity",
        family: "deterministic",
        status: "scored",
        score_numeric: 1.0,
        score_label: "valid",
        scale: UNIT_SCALE,
        direction: "higher_is_better",
        explanation: "Output conforms to JSON Schema.",
      },
    ];
  }
}

const INST_SCALE: MetricScale = { kind: "unit_interval", min_value: 0.0, max_value: 1.0 };

/** Verifies deterministic instruction-following constraints (lengths, affixes, substrings, regexes, JSON). */
export class InstructionCheckEvaluator implements Evaluator {
  readonly name = "instruction_check";
  readonly version = "1.0.0";
  readonly family: ResultFamily = "deterministic";
  readonly metricDefinitions: readonly MetricDefinition[] = [
    {
      key: "instruction_following_score",
      name: "Instruction-following score",
      direction: "higher_is_better",
      scale: INST_SCALE,
      aggregation: "mean",
      family: "deterministic",
      evaluator_version: this.version,
      eligibility: "all",
      description: "Normalized compliance score across verifiable deterministic constraints.",
    },
  ];

  validateConfig(config: Record<string, unknown>): ValidationResult {
    if (!isPlainRecord(config)) {
      return failValidation({ loc: [], message: "Evaluator config must be a mapping", code: "dict_type" });
    }
    const issues = rejectUnknownKeys(config, [
      "min_words",
      "max_words",
      "min_chars",
      "max_chars",
      "min_lines",
      "max_lines",
      "must_start_with",
      "must_end_with",
      "required_substrings",
      "forbidden_substrings",
      "required_regexes",
      "forbidden_regexes",
      "must_be_json",
      "max_input_chars",
      "scoring",
    ]);

    for (const numKey of [
      "min_words",
      "max_words",
      "min_chars",
      "max_chars",
      "min_lines",
      "max_lines",
    ] as const) {
      const val = config[numKey];
      if (
        val !== undefined &&
        val !== null &&
        (typeof val !== "number" || !Number.isInteger(val) || val < 0)
      ) {
        issues.push({
          loc: [numKey],
          message: `${numKey} must be a non-negative integer`,
          code: "int_error",
        });
      }
    }
    if (
      typeof config.min_words === "number" &&
      typeof config.max_words === "number" &&
      config.min_words > config.max_words
    ) {
      issues.push({ loc: [], message: "min_words must be <= max_words", code: "value_error" });
    }
    if (
      typeof config.min_chars === "number" &&
      typeof config.max_chars === "number" &&
      config.min_chars > config.max_chars
    ) {
      issues.push({ loc: [], message: "min_chars must be <= max_chars", code: "value_error" });
    }
    if (
      typeof config.min_lines === "number" &&
      typeof config.max_lines === "number" &&
      config.min_lines > config.max_lines
    ) {
      issues.push({ loc: [], message: "min_lines must be <= max_lines", code: "value_error" });
    }

    for (const affix of ["must_start_with", "must_end_with"] as const) {
      const val = config[affix];
      if (val !== undefined && val !== null) {
        if (typeof val !== "string") {
          issues.push({ loc: [affix], message: `${affix} must be a string`, code: "string_type" });
        } else {
          try {
            checkCleanText(val, affix, false);
          } catch (err) {
            issues.push({ loc: [affix], message: (err as Error).message, code: "value_error" });
          }
        }
      }
    }

    for (const listKey of ["required_substrings", "forbidden_substrings"] as const) {
      const items = config[listKey];
      if (items !== undefined) {
        if (!Array.isArray(items) || items.length > 64) {
          issues.push({
            loc: [listKey],
            message: `${listKey} must be an array of at most 64 strings`,
            code: "list_error",
          });
        } else {
          for (let i = 0; i < items.length; i += 1) {
            const item = items[i];
            if (typeof item !== "string") {
              issues.push({
                loc: [listKey, String(i)],
                message: "item must be a string",
                code: "string_type",
              });
            } else {
              try {
                checkCleanText(item, `${listKey}[${i}]`, false);
              } catch (err) {
                issues.push({
                  loc: [listKey, String(i)],
                  message: (err as Error).message,
                  code: "value_error",
                });
              }
            }
          }
        }
      }
    }

    for (const regKey of ["required_regexes", "forbidden_regexes"] as const) {
      const items = config[regKey];
      if (items !== undefined) {
        if (!Array.isArray(items) || items.length > 32) {
          issues.push({
            loc: [regKey],
            message: `${regKey} must be an array of at most 32 patterns`,
            code: "list_error",
          });
        } else {
          for (let i = 0; i < items.length; i += 1) {
            const pat = items[i];
            if (typeof pat !== "string" || pat.length === 0 || pat.length > 2000) {
              issues.push({
                loc: [regKey, String(i)],
                message: "regex must be 1..2000 chars",
                code: "value_error",
              });
              continue;
            }
            try {
              checkCleanText(pat, `${regKey}[${i}]`, false);
              new RegExp(pat);
            } catch {
              issues.push({
                loc: [regKey, String(i)],
                message: "invalid instruction regular expression syntax",
                code: "value_error",
              });
            }
          }
        }
      }
    }

    if (config.must_be_json !== undefined && typeof config.must_be_json !== "boolean") {
      issues.push({ loc: ["must_be_json"], message: "must_be_json must be a boolean", code: "bool_type" });
    }
    if (
      config.scoring !== undefined &&
      config.scoring !== "fraction" &&
      config.scoring !== "all_or_nothing"
    ) {
      issues.push({
        loc: ["scoring"],
        message: "scoring must be 'fraction' or 'all_or_nothing'",
        code: "literal_error",
      });
    }
    if (config.max_input_chars !== undefined) {
      const limit = config.max_input_chars;
      if (typeof limit !== "number" || !Number.isInteger(limit) || limit < 1 || limit > 2_000_000) {
        issues.push({
          loc: ["max_input_chars"],
          message: "max_input_chars must be an integer between 1 and 2000000",
          code: "value_error",
        });
      }
    }

    const hasRule =
      config.min_words != null ||
      config.max_words != null ||
      config.min_chars != null ||
      config.max_chars != null ||
      config.min_lines != null ||
      config.max_lines != null ||
      config.must_start_with != null ||
      config.must_end_with != null ||
      (Array.isArray(config.required_substrings) && config.required_substrings.length > 0) ||
      (Array.isArray(config.forbidden_substrings) && config.forbidden_substrings.length > 0) ||
      (Array.isArray(config.required_regexes) && config.required_regexes.length > 0) ||
      (Array.isArray(config.forbidden_regexes) && config.forbidden_regexes.length > 0) ||
      Boolean(config.must_be_json);
    if (!hasRule) {
      issues.push({
        loc: [],
        message: "at least one instruction constraint must be configured",
        code: "value_error",
      });
    }
    return issues.length > 0 ? failValidation(...issues) : okValidation();
  }

  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[] {
    void caseItem;
    const val = this.validateConfig(config);
    if (!val.ok) {
      return [configErrorResult("instruction_following_score", val.issues)];
    }
    const text = activeText(output);
    if (text === null) {
      return [notApplicableInference("instruction_following_score")];
    }

    const maxInputChars = (config.max_input_chars as number | undefined) ?? 200_000;
    if (text.length > maxInputChars) {
      return [
        {
          metric_key: "instruction_following_score",
          family: "deterministic",
          status: "error",
          score_numeric: null,
          error_type: "output_too_large",
          error_message_redacted: `Output exceeds max_input_chars (${maxInputChars}).`,
        },
      ];
    }

    const trimmed = text.trim();
    const wordCount = trimmed ? trimmed.split(/\s+/).length : 0;
    const charCount = text.length;
    const lineCount = text.split(/\r?\n/).filter((line) => line.trim().length > 0).length;

    const checks: [string, boolean][] = [];
    if (typeof config.min_words === "number") checks.push(["min_words", wordCount >= config.min_words]);
    if (typeof config.max_words === "number") checks.push(["max_words", wordCount <= config.max_words]);
    if (typeof config.min_chars === "number") checks.push(["min_chars", charCount >= config.min_chars]);
    if (typeof config.max_chars === "number") checks.push(["max_chars", charCount <= config.max_chars]);
    if (typeof config.min_lines === "number") checks.push(["min_lines", lineCount >= config.min_lines]);
    if (typeof config.max_lines === "number") checks.push(["max_lines", lineCount <= config.max_lines]);
    if (typeof config.must_start_with === "string") {
      const startTarget = /^\s/.test(config.must_start_with) ? text : text.trimStart();
      checks.push(["must_start_with", startTarget.startsWith(config.must_start_with)]);
    }
    if (typeof config.must_end_with === "string") {
      const endTarget = /\s$/.test(config.must_end_with) ? text : text.trimEnd();
      checks.push(["must_end_with", endTarget.endsWith(config.must_end_with)]);
    }
    if (Array.isArray(config.required_substrings)) {
      config.required_substrings.forEach((sub, idx) => {
        checks.push([`required_substring[${idx}]`, text.includes(String(sub))]);
      });
    }
    if (Array.isArray(config.forbidden_substrings)) {
      config.forbidden_substrings.forEach((sub, idx) => {
        checks.push([`forbidden_substring[${idx}]`, !text.includes(String(sub))]);
      });
    }
    if (Array.isArray(config.required_regexes)) {
      config.required_regexes.forEach((pat, idx) => {
        checks.push([`required_regex[${idx}]`, new RegExp(String(pat)).test(text)]);
      });
    }
    if (Array.isArray(config.forbidden_regexes)) {
      config.forbidden_regexes.forEach((pat, idx) => {
        checks.push([`forbidden_regex[${idx}]`, !new RegExp(String(pat)).test(text)]);
      });
    }
    if (config.must_be_json) {
      const { error } = parseJsonOutput(text, false, true);
      checks.push(["must_be_json", error === undefined]);
    }

    const passedCount = checks.filter(([, ok]) => ok).length;
    const totalCount = checks.length;
    const failedChecks = checks.filter(([, ok]) => !ok).map(([name]) => name);
    const allPassed = passedCount === totalCount;
    const scoring = (config.scoring as "fraction" | "all_or_nothing" | undefined) ?? "fraction";
    const score = scoring === "all_or_nothing" ? (allPassed ? 1.0 : 0.0) : passedCount / totalCount;

    return [
      {
        metric_key: "instruction_following_score",
        family: "deterministic",
        status: "scored",
        score_numeric: Math.round(score * 1_000_000) / 1_000_000,
        score_label: allPassed ? "compliant" : "non_compliant",
        scale: INST_SCALE,
        direction: "higher_is_better",
        explanation: `Passed ${passedCount}/${totalCount} instruction constraints.`,
        evidence: { passed_checks: passedCount, total_checks: totalCount, failed_checks: failedChecks },
      },
    ];
  }
}

export class EvaluatorError extends Error {
  readonly code = "evaluator_error";
  constructor(message: string) {
    super(message);
    this.name = "EvaluatorError";
  }
}

export class EvaluatorNotFoundError extends EvaluatorError {
  readonly errorCode = "evaluator_not_found";
  constructor(message: string) {
    super(message);
    this.name = "EvaluatorNotFoundError";
  }
}

export interface EvaluatorInfo {
  name: string;
  version: string;
  family: ResultFamily;
  metric_definitions: readonly MetricDefinition[];
}

export class EvaluatorRegistry {
  private readonly evaluators = new Map<string, Evaluator>();

  register(evaluator: Evaluator, overwrite = false): EvaluatorInfo {
    checkCleanText(evaluator.name, "evaluator.name", false);
    checkCleanText(evaluator.version, "evaluator.version", false);
    if (!evaluator.metricDefinitions || evaluator.metricDefinitions.length === 0) {
      throw new EvaluatorError("Evaluator must declare at least one MetricDefinition");
    }
    const keys = new Set<string>();
    for (const metric of evaluator.metricDefinitions) {
      if (metric.family !== evaluator.family) {
        throw new EvaluatorError("MetricDefinition.family must match Evaluator.family (D-014)");
      }
      if (keys.has(metric.key)) {
        throw new EvaluatorError(`Evaluator declares duplicate metric key '${metric.key}'`);
      }
      keys.add(metric.key);
    }
    if (this.evaluators.has(evaluator.name) && !overwrite) {
      throw new EvaluatorError(`Evaluator '${evaluator.name}' is already registered`);
    }
    this.evaluators.set(evaluator.name, evaluator);
    return {
      name: evaluator.name,
      version: evaluator.version,
      family: evaluator.family,
      metric_definitions: [...evaluator.metricDefinitions],
    };
  }

  get(name: string): Evaluator {
    const found = this.evaluators.get(name);
    if (!found) {
      const available = [...this.evaluators.keys()].sort().join(", ") || "(none)";
      throw new EvaluatorNotFoundError(`Unknown evaluator '${name}'; available: ${available}`);
    }
    return found;
  }

  listInfos(): EvaluatorInfo[] {
    return [...this.evaluators.values()]
      .sort((a, b) => (a.name < b.name ? -1 : a.name > b.name ? 1 : 0))
      .map((ev) => ({
        name: ev.name,
        version: ev.version,
        family: ev.family,
        metric_definitions: [...ev.metricDefinitions],
      }));
  }
}

const DEFAULT_REGISTRY = new EvaluatorRegistry();
for (const builtIn of [
  new ContainsEvaluator(),
  new ExactMatchEvaluator(),
  new InstructionCheckEvaluator(),
  new JsonSchemaEvaluator(),
  new JsonValidEvaluator(),
  new RegexEvaluator(),
]) {
  DEFAULT_REGISTRY.register(builtIn);
}

export function getEvaluator(name: string): Evaluator {
  return DEFAULT_REGISTRY.get(name);
}

export function listEvaluators(): EvaluatorInfo[] {
  return DEFAULT_REGISTRY.listInfos();
}

export class EvaluatorContractViolation extends Error {
  constructor(message: string) {
    super(message);
    this.name = "EvaluatorContractViolation";
  }
}

function requireContract(cond: boolean, message: string): void {
  if (!cond) {
    throw new EvaluatorContractViolation(message);
  }
}

/** Verify an `Evaluator` honors OpenTrace config validation, D-005 status, and D-011 redaction contracts. */
export function runEvaluatorContract(params: {
  evaluator: Evaluator;
  validConfig: Record<string, unknown>;
  positiveCases: readonly [CanonicalCase, GenerationResponse][];
  negativeCases?: readonly [CanonicalCase, GenerationResponse][];
  invalidConfigs: readonly Record<string, unknown>[];
}): void {
  const { evaluator, validConfig, positiveCases, negativeCases = [], invalidConfigs } = params;
  requireContract(Boolean(evaluator.name.trim()), "evaluator.name must be non-blank");
  requireContract(Boolean(evaluator.version.trim()), "evaluator.version must be non-blank");
  requireContract(
    evaluator.metricDefinitions.length >= 1,
    "evaluator must expose at least one MetricDefinition",
  );
  requireContract(positiveCases.length >= 1, "runEvaluatorContract requires at least one positive case");
  requireContract(invalidConfigs.length >= 1, "runEvaluatorContract requires at least one invalid config");

  const defsByKey = new Map<string, MetricDefinition>();
  for (const def of evaluator.metricDefinitions) {
    requireContract(def.family === evaluator.family, "MetricDefinition.family must match evaluator.family");
    requireContract(!defsByKey.has(def.key), `duplicate MetricDefinition key '${def.key}'`);
    defsByKey.set(def.key, def);
  }

  const okRes = evaluator.validateConfig(validConfig);
  requireContract(okRes.ok === true, `validConfig rejected: ${JSON.stringify(okRes.issues)}`);

  const firstPair = positiveCases[0];
  requireContract(firstPair !== undefined, "runEvaluatorContract requires at least one positive case");
  const [sampleCase, sampleResp] = firstPair as readonly [CanonicalCase, GenerationResponse];
  for (const badCfg of invalidConfigs) {
    const badRes = evaluator.validateConfig(badCfg);
    requireContract(
      badRes.ok === false && badRes.issues.length >= 1,
      "invalid config must be rejected with issues",
    );
    for (const issue of badRes.issues) {
      requireContract(!issue.message.includes("\x00"), "ValidationIssue.message must not contain NUL");
      requireContract(
        Buffer.byteLength(issue.message, "utf8") <= MAX_ERROR_MESSAGE_BYTES,
        "ValidationIssue.message exceeds 1024 bytes",
      );
      requireContract(
        redactUrlUserinfo(redactSecrets(issue.message)) === issue.message,
        "ValidationIssue.message must be redacted",
      );
    }
    const errEval = evaluator.evaluate(sampleCase, sampleResp, badCfg);
    requireContract(errEval.length >= 1, "evaluate(badCfg) must return non-empty list");
    for (const res of errEval) {
      requireContract(
        res.status === "error" && res.score_numeric == null && Boolean(res.error_type),
        "bad config must return error",
      );
    }
  }

  const failedInf = evaluator.evaluate(
    sampleCase,
    { status: "failed", error_type: "timeout", finish_reason: "error" },
    validConfig,
  );
  requireContract(failedInf.length >= 1, "failed inference must return non-empty result list");
  for (const res of failedInf) {
    requireContract(
      res.status === "not_applicable" && res.score_numeric == null && res.error_type == null,
      "failed inference outputs must yield not_applicable",
    );
  }

  for (const [cItem, resp] of positiveCases) {
    const out = evaluator.evaluate(cItem, resp, validConfig);
    requireContract(
      out.length >= 1 && out.every((r) => r.status === "scored" && defsByKey.has(r.metric_key)),
      "positive cases must yield scored declared metrics",
    );
  }
  for (const [cItem, resp] of negativeCases) {
    const out = evaluator.evaluate(cItem, resp, validConfig);
    requireContract(
      out.length >= 1 && out.every((r) => r.family === evaluator.family && defsByKey.has(r.metric_key)),
      "negative cases must yield valid declared metrics",
    );
  }
}
