/** Core hashing, D-011 secret redaction, canonical dataset hashing, and D-013 single-pass prompts. */

import { createHash } from "node:crypto";
import { OpenTraceConfigError, OpenTraceError } from "./errors.js";
import type { CanonicalCase, ChatMessage, PrimitiveVar, PromptMessage, PromptTemplate } from "./types.js";

export const HASH_PREFIX = "sha256:";
export const MAX_ERROR_MESSAGE_BYTES = 1024;
export const MAX_ERROR_LOC_PARTS = 12;
export const MAX_ERROR_LOC_CHARS = 64;

const PLACEHOLDER_RE = /\{\{[ \t]*([A-Za-z_][A-Za-z0-9_]*)[ \t]*\}\}/g;
const VAR_NAME_RE = /^[A-Za-z_][A-Za-z0-9_]*$/;
const SENSITIVE_NAME = "(?:password|passwd|secret|token|api[_-]?key|credential)";

const SECRET_PATTERNS: readonly [RegExp, string][] = [
  [/(authorization\s*[:=]\s*)(bearer\s+)?[^\s,;'"]+/gi, "$1$2[REDACTED]"],
  [/\b(bearer\s+)[A-Za-z0-9._~+/=-]{8,}/gi, "$1[REDACTED]"],
  [/\botk_[A-Za-z0-9]{8}_[A-Za-z0-9_-]{16,}/g, "otk_[REDACTED]"],
  [/\bsk-[A-Za-z0-9_-]{16,}/g, "sk-[REDACTED]"],
  [
    new RegExp(`(?<![\\w-])([\\w-]*${SENSITIVE_NAME}[\\w-]*)("?\\s*[:=]\\s*"?)[^\\s,;'"&]+`, "gi"),
    "$1$2[REDACTED]",
  ],
  [/(:\/\/[^:/@\s]*:)[^@/\s]+@/g, "$1[REDACTED]@"],
];

/** Detect unpaired UTF-16 surrogates that cannot encode cleanly as UTF-8. */
export function hasLoneSurrogate(text: string): boolean {
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = i + 1 < text.length ? text.charCodeAt(i + 1) : 0;
      if (next < 0xdc00 || next > 0xdfff) {
        return true;
      }
      i += 1;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      return true;
    }
  }
  return false;
}

/** Escape or replace unpaired surrogates before serializing untrusted error text. */
export function replaceLoneSurrogates(text: string): string {
  let out = "";
  for (let i = 0; i < text.length; i += 1) {
    const code = text.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff) {
      const next = i + 1 < text.length ? text.charCodeAt(i + 1) : 0;
      if (next >= 0xdc00 && next <= 0xdfff) {
        out += text.slice(i, i + 2);
        i += 1;
        continue;
      }
      out += `\\u${code.toString(16).padStart(4, "0")}`;
    } else if (code >= 0xdc00 && code <= 0xdfff) {
      out += `\\u${code.toString(16).padStart(4, "0")}`;
    } else {
      out += text[i] ?? "";
    }
  }
  return out;
}

export function checkCleanText(value: string, fieldName: string, allowEmpty = false): string {
  if (value.includes("\x00")) {
    throw new OpenTraceConfigError(`${fieldName} must not contain NUL bytes`);
  }
  if (hasLoneSurrogate(value)) {
    throw new OpenTraceConfigError(`${fieldName} must be valid Unicode`);
  }
  if (!allowEmpty && !value.trim()) {
    throw new OpenTraceConfigError(`${fieldName} must not be empty or blank`);
  }
  return value;
}

export function redactSecrets(text: string): string {
  let out = text;
  for (const [pattern, replacement] of SECRET_PATTERNS) {
    out = out.replace(pattern, replacement);
  }
  return out;
}

export function redactUrlUserinfo(url: string): string {
  return url.replace(/(:\/\/)([^@/?#\s]+)@/g, "$1[REDACTED]@");
}

export function sanitizeErrorMessage(
  value: string | null | undefined,
  maxBytes = MAX_ERROR_MESSAGE_BYTES,
): string | null {
  if (value == null) {
    return null;
  }
  const clean = replaceLoneSurrogates(value.replaceAll("\x00", "\\u0000"));
  const redacted = redactSecrets(clean);
  if (Buffer.byteLength(redacted, "utf8") <= maxBytes) {
    return redacted;
  }
  const ellipsis = maxBytes > 3 ? "..." : "";
  const budget = Math.max(0, maxBytes - Buffer.byteLength(ellipsis, "utf8"));
  let acc = "";
  let used = 0;
  for (const ch of redacted) {
    const size = Buffer.byteLength(ch, "utf8");
    if (used + size > budget) {
      break;
    }
    acc += ch;
    used += size;
  }
  return acc + ellipsis;
}

function serializeCanonical(value: unknown, seen: WeakSet<object>): string {
  if (value === null) {
    return "null";
  }
  if (typeof value === "boolean") {
    return value ? "true" : "false";
  }
  if (typeof value === "number") {
    if (!Number.isFinite(value)) {
      throw new OpenTraceConfigError("canonicalJson rejects non-finite numbers (NaN/Infinity)");
    }
    return Object.is(value, -0) ? "0" : JSON.stringify(value);
  }
  if (typeof value === "string") {
    if (hasLoneSurrogate(value)) {
      throw new OpenTraceConfigError("canonicalJson rejects lone Unicode surrogates");
    }
    return JSON.stringify(value);
  }
  if (typeof value !== "object") {
    throw new OpenTraceConfigError(`canonicalJson does not support type ${typeof value}`);
  }
  if (seen.has(value)) {
    throw new OpenTraceConfigError("canonicalJson cannot serialize circular references");
  }
  seen.add(value);
  try {
    if (Array.isArray(value)) {
      const items = value.map((item) => serializeCanonical(item, seen));
      return `[${items.join(",")}]`;
    }
    const obj = value as Record<string, unknown>;
    const keys = Object.keys(obj).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    const parts: string[] = [];
    for (const k of keys) {
      const v = obj[k];
      if (v === undefined) {
        continue;
      }
      if (hasLoneSurrogate(k)) {
        throw new OpenTraceConfigError("canonicalJson rejects lone Unicode surrogates in keys");
      }
      parts.push(`${JSON.stringify(k)}:${serializeCanonical(v, seen)}`);
    }
    return `{${parts.join(",")}}`;
  } finally {
    seen.delete(value);
  }
}

/** Deterministic compact UTF-8 JSON with sorted keys (compatible with `opentrace_core.hashing.canonical_json`). */
export function canonicalJson(value: unknown): string {
  return serializeCanonical(value, new WeakSet<object>());
}

/** SHA-256 digest (`sha256:<hex>`) over `canonicalJson(value)`. */
export function contentHash(value: unknown): string {
  return HASH_PREFIX + createHash("sha256").update(canonicalJson(value), "utf8").digest("hex");
}

/** SHA-256 digest (`sha256:<hex>`) over raw bytes. */
export function bytesHash(data: Uint8Array): string {
  return HASH_PREFIX + createHash("sha256").update(data).digest("hex");
}

function toCanonicalCaseDict(item: CanonicalCase): Record<string, unknown> {
  const inputPayload: Record<string, unknown> = {
    messages: item.input.messages.map((m) => {
      const msg: Record<string, unknown> = { role: m.role, content: m.content };
      if (m.name != null) {
        msg.name = m.name;
      }
      return msg;
    }),
  };
  if (item.input.variables && Object.keys(item.input.variables).length > 0) {
    inputPayload.variables = item.input.variables;
  }
  if (item.input.output_schema != null) {
    inputPayload.output_schema = item.input.output_schema;
  }
  return {
    input: inputPayload,
    expected_behavior: item.expected_behavior,
    language: item.language,
    category: item.category,
    tags: [...(item.tags ?? [])],
    reference_output: item.reference_output ?? null,
    metadata: item.metadata ?? {},
  };
}

/** Content hash (`sha256:...`) of one canonical case per D-004. */
export function caseContentHash(item: CanonicalCase): string {
  return contentHash(toCanonicalCaseDict(item));
}

/** Order-independent dataset version hash sorted by `case_id` (D-004). */
export function datasetContentHash(cases: readonly CanonicalCase[], schemaVersion = "1.0"): string {
  const seen = new Set<string>();
  for (const item of cases) {
    if (seen.has(item.case_id)) {
      throw new OpenTraceConfigError(`duplicate case_id '${item.case_id}' in dataset`);
    }
    seen.add(item.case_id);
  }
  const ordered = [...cases].sort((a, b) => (a.case_id < b.case_id ? -1 : a.case_id > b.case_id ? 1 : 0));
  return contentHash({
    schema_version: schemaVersion,
    cases: ordered.map((c) => ({ case_id: c.case_id, ...toCanonicalCaseDict(c) })),
  });
}

/** Raised when prompt rendering fails due to missing or null variables (error code `prompt_render_error`). */
export class PromptRenderError extends OpenTraceError {
  readonly missingVariables: readonly string[];

  constructor(missingVariables: readonly string[]) {
    super(`Missing required prompt variable(s): ${missingVariables.join(", ")}`, "prompt_render_error");
    this.name = "PromptRenderError";
    this.missingVariables = [...missingVariables];
  }
}

/** Return referenced `{{name}}` placeholder names in first-seen order without duplicates. */
export function extractVariables(messages: readonly (PromptMessage | ChatMessage)[]): string[] {
  const seen = new Set<string>();
  const ordered: string[] = [];
  for (const msg of messages) {
    for (const match of msg.content.matchAll(PLACEHOLDER_RE)) {
      const name = match[1];
      if (name && !seen.has(name)) {
        seen.add(name);
        ordered.push(name);
      }
    }
  }
  return ordered;
}

function validateVarEntry(key: string, val: unknown): PrimitiveVar | null {
  if (!VAR_NAME_RE.test(key)) {
    throw new OpenTraceConfigError("invalid prompt variable name");
  }
  if (val === null || val === undefined) {
    return null;
  }
  if (typeof val === "number") {
    if (!Number.isFinite(val)) {
      throw new OpenTraceConfigError("prompt variable numeric values must be finite");
    }
    return val;
  }
  if (typeof val === "string") {
    checkCleanText(val, "prompt variable value", true);
    return val;
  }
  if (typeof val === "boolean") {
    return val;
  }
  throw new OpenTraceConfigError("prompt variable values must be scalar primitives or null");
}

/** Render a `PromptTemplate` alone in a single literal pass (D-013). */
export function renderPrompt(
  prompt: PromptTemplate,
  caseVariables?: Record<string, unknown> | null,
): ChatMessage[] {
  const merged = new Map<string, PrimitiveVar>();
  if (prompt.variables) {
    for (const [key, value] of Object.entries(prompt.variables)) {
      const valid = validateVarEntry(key, value);
      if (valid !== null) {
        merged.set(key, valid);
      }
    }
  }
  if (caseVariables) {
    for (const [key, value] of Object.entries(caseVariables)) {
      const valid = validateVarEntry(key, value);
      if (valid === null) {
        merged.delete(key);
      } else {
        merged.set(key, valid);
      }
    }
  }

  const missing = extractVariables(prompt.messages).filter((name) => !merged.has(name));
  if (missing.length > 0) {
    throw new PromptRenderError(missing);
  }

  return prompt.messages.map((msg) => ({
    role: msg.role,
    content: msg.content.replace(PLACEHOLDER_RE, (_, name: string) => String(merged.get(name) ?? "")),
  }));
}

/** Render prompt messages in a single pass and prepend them before untouched `caseMessages`. */
export function renderMessages(
  prompt: PromptTemplate | null | undefined,
  caseMessages: readonly ChatMessage[],
  caseVariables?: Record<string, unknown> | null,
): ChatMessage[] {
  const tail = caseMessages.map((m) => ({ ...m }));
  if (!prompt) {
    return tail;
  }
  return [...renderPrompt(prompt, caseVariables), ...tail];
}
