import { describe, expect, it } from "vitest";
import {
  bytesHash,
  canonicalJson,
  caseContentHash,
  contentHash,
  datasetContentHash,
  extractVariables,
  PromptRenderError,
  redactSecrets,
  redactUrlUserinfo,
  renderMessages,
  renderPrompt,
  sanitizeErrorMessage,
} from "../src/core.js";
import {
  ContainsEvaluator,
  EvaluatorContractViolation,
  EvaluatorError,
  EvaluatorNotFoundError,
  EvaluatorRegistry,
  ExactMatchEvaluator,
  getEvaluator,
  InstructionCheckEvaluator,
  JsonSchemaEvaluator,
  JsonValidEvaluator,
  listEvaluators,
  RegexEvaluator,
  runEvaluatorContract,
} from "../src/evaluators.js";
import type { CanonicalCase, GenerationResponse } from "../src/types.js";

function makeCase(overrides: Partial<CanonicalCase> = {}): CanonicalCase {
  return {
    case_id: "case-1",
    input: {
      messages: [{ role: "user", content: "Answer the question." }],
      ...overrides.input,
    },
    expected_behavior: "should_answer",
    language: "en",
    category: "qa",
    reference_output: "Paris",
    ...overrides,
  };
}

function ok(text: string): GenerationResponse {
  return { status: "succeeded", output_text: text, finish_reason: "stop" };
}

describe("core hashing, sanitization, and single-pass prompts", () => {
  it("produces deterministic canonicalJson and sha256 digests", () => {
    expect(canonicalJson({ b: 2, a: [3, 1], c: undefined })).toBe('{"a":[3,1],"b":2}');
    expect(contentHash({ b: 1, a: 2 })).toBe(contentHash({ a: 2, b: 1 }));
    expect(bytesHash(new Uint8Array([1, 2, 3])).startsWith("sha256:")).toBe(true);
    expect(() => canonicalJson({ x: Number.NaN })).toThrow();
    expect(() => canonicalJson({ x: "\ud800" })).toThrow();
  });

  it("computes order-independent dataset hashes and rejects duplicates", () => {
    const c1 = makeCase({ case_id: "a" });
    const c2 = makeCase({ case_id: "b", reference_output: "Lyon" });
    expect(caseContentHash(c1)).toMatch(/^sha256:[0-9a-f]{64}$/);
    expect(datasetContentHash([c1, c2])).toBe(datasetContentHash([c2, c1]));
    expect(() => datasetContentHash([c1, makeCase({ case_id: "a" })])).toThrow(/duplicate case_id/);
  });

  it("renders prompts in a single literal pass and detects missing variables", () => {
    const prompt = {
      messages: [{ role: "system" as const, content: "A={{first}} B={{second}} Keep={{foo.bar}}" }],
      variables: { second: "done", first: "init" },
    };
    expect(extractVariables(prompt.messages)).toEqual(["first", "second"]);
    const rendered = renderPrompt(prompt, { first: "{{second}} {{missing}}" });
    expect(rendered[0]?.content).toBe("A={{second}} {{missing}} B=done Keep={{foo.bar}}");

    const combined = renderMessages(prompt, [{ role: "user", content: "Untouched {{first}}" }], {
      first: "x",
    });
    expect(combined).toHaveLength(2);
    expect(combined[1]?.content).toBe("Untouched {{first}}");

    expect(() => renderPrompt(prompt, { second: null })).toThrow(PromptRenderError);
  });

  it("redacts secrets, URL userinfo, and enforces 1 KiB cap", () => {
    const dirty =
      "Bearer eyJhbGciOiJIUzI1NiJ9 and https://user:secret@example.com/v1 and otk_abcd1234_secretvalue1234567890";
    const redacted = redactSecrets(redactUrlUserinfo(dirty));
    expect(redacted).not.toContain("eyJhbGciOiJIUzI1NiJ9");
    expect(redacted).not.toContain("secret");
    expect(redacted).not.toContain("secretvalue1234567890");

    const huge = "a".repeat(2000);
    const capped = sanitizeErrorMessage(huge);
    expect(capped).not.toBeNull();
    expect(Buffer.byteLength(capped ?? "", "utf8")).toBeLessThanOrEqual(1024);
  });
});

describe("deterministic evaluators and registry", () => {
  it("verifies ExactMatchEvaluator contract and options", () => {
    const ev = new ExactMatchEvaluator();
    const c = makeCase({ reference_output: "Paris" });
    runEvaluatorContract({
      evaluator: ev,
      validConfig: { case_sensitive: true, strip_whitespace: true },
      positiveCases: [[c, ok("  Paris  ")]],
      negativeCases: [
        [c, ok("paris")],
        [c, ok("Lyon")],
      ],
      invalidConfigs: [{ extra: 1 }, { expected: null, use_reference_output: false }],
    });
    expect(
      ev.evaluate(makeCase({ reference_output: { b: 2, a: 1 } }), ok('{"a":1,"b":2}'), {})[0]?.score_numeric,
    ).toBe(1.0);
    expect(ev.evaluate(makeCase({ reference_output: null }), ok("x"), {})[0]?.status).toBe("not_applicable");
  });

  it("verifies ContainsEvaluator contract and deduplication", () => {
    const ev = new ContainsEvaluator();
    const c = makeCase();
    runEvaluatorContract({
      evaluator: ev,
      validConfig: { substrings: ["Paris", "France"], mode: "all" },
      positiveCases: [[c, ok("Paris is in France.")]],
      negativeCases: [[c, ok("Lyon")]],
      invalidConfigs: [{}, { substrings: [] }, { substrings: ["   "] }],
    });
    const dup = ev.evaluate(c, ok("PARIS"), { substrings: ["Paris", "paris"], case_sensitive: false });
    expect(dup[0]?.evidence?.total_substrings).toBe(1);
  });

  it("verifies RegexEvaluator fullmatch multiline, D-011 non-echoing, and max_input_chars", () => {
    const ev = new RegexEvaluator();
    const c = makeCase();
    runEvaluatorContract({
      evaluator: ev,
      validConfig: { pattern: "^order-\\d+$", flags: ["IGNORECASE"], match_mode: "fullmatch" },
      positiveCases: [[c, ok("ORDER-42")]],
      negativeCases: [[c, ok("ORDER-42\nextra")]],
      invalidConfigs: [{}, { pattern: "[unclosed" }, { pattern: "x", max_input_chars: 0 }],
    });
    const bad = ev.validateConfig({ pattern: "(?P<TOP_SECRET_123>a" });
    expect(bad.ok).toBe(false);
    expect(bad.issues[0]?.message).not.toContain("TOP_SECRET_123");

    const big = ev.evaluate(c, ok("x".repeat(25)), { pattern: "x+", max_input_chars: 10 });
    expect(big[0]?.status).toBe("error");
    expect(big[0]?.error_type).toBe("output_too_large");
  });

  it("verifies JsonValidEvaluator rejects malformed and overflowing floats", () => {
    const ev = new JsonValidEvaluator();
    const c = makeCase();
    runEvaluatorContract({
      evaluator: ev,
      validConfig: { require_type: "object", allow_code_fence: false, forbid_non_finite: true },
      positiveCases: [[c, ok('{"ok":true}')]],
      negativeCases: [
        [c, ok("[1,2]")],
        [c, ok("{bad")],
        [c, ok('{"x": 1e500}')],
      ],
      invalidConfigs: [{ require_type: "number" }],
    });
    const fenced = ev.evaluate(c, ok("```json\n[1,2]\n```"), {
      allow_code_fence: true,
      require_type: "array",
    });
    expect(fenced[0]?.score_numeric).toBe(1.0);
  });

  it("verifies JsonSchemaEvaluator precedence, formats, and cycle/$ref protection", () => {
    const ev = new JsonSchemaEvaluator();
    const schema = {
      type: "object",
      properties: { answer: { type: "string" }, ip: { type: "string", format: "ipv4" } },
      required: ["answer"],
      additionalProperties: false,
    };
    const c = makeCase({ input: { messages: [{ role: "user", content: "q" }], output_schema: schema } });
    runEvaluatorContract({
      evaluator: ev,
      validConfig: { use_case_schema: true, allow_code_fence: true },
      positiveCases: [[c, ok('```json\n{"answer":"Paris","ip":"127.0.0.1"}\n```')]],
      negativeCases: [
        [c, ok('{"answer":"Paris","ip":"bad-ip"}')],
        [c, ok('{"answer":"Paris","extra":1}')],
      ],
      invalidConfigs: [{ use_case_schema: false }, { schema: { $ref: "https://example.com/a.json" } }],
    });
    expect(
      ev.evaluate(c, ok('{"other":1}'), {
        schema: { type: "object", required: ["other"] },
        use_case_schema: false,
      })[0]?.score_numeric,
    ).toBe(1.0);
    const cyc = ev.evaluate(makeCase(), ok("{}"), {
      schema: { $defs: { a: { $ref: "#/$defs/a" } }, $ref: "#/$defs/a" },
    });
    expect(cyc[0]?.status).toBe("error");
    expect(cyc[0]?.error_type).toBe("cyclic_schema_ref");
  });

  it("verifies InstructionCheckEvaluator affixes, scoring, and D-011 regex errors", () => {
    const ev = new InstructionCheckEvaluator();
    const c = makeCase();
    runEvaluatorContract({
      evaluator: ev,
      validConfig: { min_words: 2, must_start_with: "Answer:", must_be_json: false },
      positiveCases: [[c, ok("Answer: yes.")]],
      negativeCases: [[c, ok("no")]],
      invalidConfigs: [{}, { min_words: 10, max_words: 5 }, { required_regexes: ["(?P<TOP_SECRET>a"] }],
    });
    const ws = ev.evaluate(c, ok("  - item ok "), { must_start_with: "  - item", must_end_with: "ok " });
    expect(ws[0]?.score_numeric).toBe(1.0);
    const partial = ev.evaluate(c, ok("Paris"), {
      min_words: 2,
      required_substrings: ["Paris"],
      scoring: "fraction",
    });
    expect(partial[0]?.score_numeric).toBeCloseTo(0.5);
  });

  it("discovers all 6 built-in evaluators and protects custom EvaluatorRegistry invariants", () => {
    const infos = listEvaluators();
    expect(infos.map((i) => i.name)).toEqual([
      "contains",
      "exact",
      "instruction_check",
      "json_schema",
      "json_valid",
      "regex",
    ]);
    expect(getEvaluator("exact").name).toBe("exact");
    expect(() => getEvaluator("unknown")).toThrow(EvaluatorNotFoundError);

    const reg = new EvaluatorRegistry();
    reg.register(new ExactMatchEvaluator());
    expect(() => reg.register(new ExactMatchEvaluator())).toThrow(EvaluatorError);
    expect(() =>
      runEvaluatorContract({
        evaluator: new ExactMatchEvaluator(),
        validConfig: {},
        positiveCases: [],
        invalidConfigs: [{ bad: 1 }],
      }),
    ).toThrow(EvaluatorContractViolation);
  });
});
