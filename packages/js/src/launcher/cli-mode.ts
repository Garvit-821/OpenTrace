/** Direct CLI mode guide and local Ollama evaluation helpers (`opentrace cli` / `opentrace ollama`). */

import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { join, resolve } from "node:path";
import { getEvaluator } from "../evaluators.js";
import type { CanonicalCase } from "../types.js";
import { DEFAULT_OLLAMA_URL, type PlatformPaths } from "./config.js";

export function formatCliModeBanner(version: string): string {
  return [
    `OpenTrace CLI v${version}`,
    "Run deterministic evaluations, inspect local Ollama models, and automate CI checks.",
    "",
    "Common commands:",
    "  opentrace eval --list",
    "  opentrace eval --evaluator json_valid --output '{\"ok\":true}'",
    "  opentrace ollama list",
    "  opentrace ollama eval --model qwen2.5:7b --prompt 'Reply OK' --evaluator contains --config '{\"substrings\":[\"OK\"]}'",
    "  opentrace ollama eval --model qwen2.5:7b --dataset bench.jsonl --evaluator json_valid --report out.json",
    "  opentrace health --ready",
    "  opentrace project list",
    "  opentrace start     # Launch self-hosted web dashboard",
    "  opentrace doctor    # Check Node, Python/uv, Postgres, Redis, and Ollama",
    "",
  ].join("\n");
}

export interface OllamaModelSummary {
  name: string;
  sizeBytes: number | null;
  family: string | null;
  parameterSize: string | null;
  quantization: string | null;
}

export async function listOllamaModels(
  baseUrl = DEFAULT_OLLAMA_URL,
  fetchFn: typeof globalThis.fetch = globalThis.fetch,
): Promise<OllamaModelSummary[]> {
  const clean = baseUrl.replace(/\/+$/, "");
  const resp = await fetchFn(`${clean}/api/tags`, { signal: AbortSignal.timeout(5000) });
  if (!resp.ok) {
    throw new Error(`Ollama returned HTTP ${resp.status} from ${clean}/api/tags.`);
  }
  const body = (await resp.json()) as {
    models?: Array<{
      name?: unknown;
      size?: unknown;
      details?: { family?: unknown; parameter_size?: unknown; quantization_level?: unknown };
    }>;
  };
  const out: OllamaModelSummary[] = [];
  for (const item of body.models ?? []) {
    if (typeof item.name !== "string" || !item.name.trim()) continue;
    out.push({
      name: item.name,
      sizeBytes: typeof item.size === "number" ? item.size : null,
      family: typeof item.details?.family === "string" ? item.details.family : null,
      parameterSize: typeof item.details?.parameter_size === "string" ? item.details.parameter_size : null,
      quantization:
        typeof item.details?.quantization_level === "string" ? item.details.quantization_level : null,
    });
  }
  return out;
}

export interface OllamaEvalCaseResult {
  case_id: string;
  prompt: string;
  output_text: string;
  latency_ms: number;
  passed: boolean;
  evaluations: Array<{
    metric_key: string;
    status: string;
    score_numeric: number | null;
    score_label: string | null;
    explanation: string | null;
  }>;
}

export interface OllamaEvalReport {
  model: string;
  evaluator: string;
  endpoint_url: string;
  created_at: string;
  total_cases: number;
  passed_cases: number;
  pass_rate: number;
  results: OllamaEvalCaseResult[];
}

export async function runOllamaEvaluation(options: {
  model: string;
  evaluatorName: string;
  evaluatorConfig?: Record<string, unknown>;
  endpointUrl?: string;
  prompt?: string;
  datasetPath?: string;
  reportPath?: string;
  cwd?: string;
  paths?: PlatformPaths;
  fetch?: typeof globalThis.fetch;
}): Promise<{ report: OllamaEvalReport; savedTo: string | null }> {
  const fetchFn = options.fetch ?? globalThis.fetch;
  const endpoint = (options.endpointUrl ?? DEFAULT_OLLAMA_URL).replace(/\/+$/, "");
  const cwd = options.cwd ?? process.cwd();
  const evaluator = getEvaluator(options.evaluatorName);
  const cfg = options.evaluatorConfig ?? {};

  const cases: Array<{ case_id: string; prompt: string; reference_output?: string }> = [];
  if (options.datasetPath) {
    const rawText = readFileSync(resolve(cwd, options.datasetPath), "utf8");
    const lines = rawText
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
    for (let i = 0; i < lines.length; i += 1) {
      const obj = JSON.parse(lines[i] ?? "") as {
        case_id?: string;
        prompt?: string;
        reference_output?: string;
      };
      if (!obj.prompt || typeof obj.prompt !== "string") {
        throw new Error(`Dataset line ${i + 1} is missing a string \`prompt\` field.`);
      }
      cases.push({
        case_id: obj.case_id ? String(obj.case_id) : `case-${i + 1}`,
        prompt: obj.prompt,
        reference_output: typeof obj.reference_output === "string" ? obj.reference_output : undefined,
      });
    }
  } else if (options.prompt) {
    cases.push({ case_id: "case-1", prompt: options.prompt });
  } else {
    throw new Error("Provide either --prompt or --dataset.");
  }

  const results: OllamaEvalCaseResult[] = [];
  for (const item of cases) {
    const started = performance.now();
    const resp = await fetchFn(`${endpoint}/api/chat`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        model: options.model,
        stream: false,
        messages: [{ role: "user", content: item.prompt }],
      }),
      signal: AbortSignal.timeout(120_000),
    });
    const latency = Math.round((performance.now() - started) * 100) / 100;
    if (!resp.ok) {
      throw new Error(`Ollama /api/chat failed with HTTP ${resp.status} for model ${options.model}.`);
    }
    const payload = (await resp.json()) as {
      message?: { content?: unknown };
      response?: unknown;
    };
    const content =
      typeof payload.message?.content === "string"
        ? payload.message.content
        : typeof payload.response === "string"
          ? payload.response
          : "";
    const canonical: CanonicalCase = {
      case_id: item.case_id,
      input: { messages: [{ role: "user", content: item.prompt }] },
      expected_behavior: "should_answer",
      language: "en",
      category: "ollama-cli",
      ...(item.reference_output !== undefined ? { reference_output: item.reference_output } : {}),
    };
    const scored = evaluator.evaluate(
      canonical,
      { status: "succeeded", output_text: content, finish_reason: "stop" },
      cfg,
    );
    const passed = scored.every((s) => s.score_numeric === 1 || s.score_label === "pass");
    results.push({
      case_id: item.case_id,
      prompt: item.prompt,
      output_text: content,
      latency_ms: latency,
      passed,
      evaluations: scored.map((s) => ({
        metric_key: s.metric_key,
        status: s.status,
        score_numeric: s.score_numeric ?? null,
        score_label: s.score_label ?? null,
        explanation: s.explanation ?? null,
      })),
    });
  }

  const passedCases = results.filter((r) => r.passed).length;
  const report: OllamaEvalReport = {
    model: options.model,
    evaluator: options.evaluatorName,
    endpoint_url: endpoint,
    created_at: new Date().toISOString(),
    total_cases: results.length,
    passed_cases: passedCases,
    pass_rate: results.length > 0 ? Math.round((passedCases / results.length) * 10_000) / 10_000 : 0,
    results,
  };

  let savedTo: string | null = null;
  if (options.reportPath) {
    savedTo = resolve(cwd, options.reportPath);
    writeFileSync(savedTo, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  } else if (options.paths) {
    mkdirSync(options.paths.reportsDir, { recursive: true, mode: 0o700 });
    const stamp = new Date().toISOString().replace(/[:.]/g, "-");
    savedTo = join(options.paths.reportsDir, `ollama-${stamp}.json`);
    writeFileSync(savedTo, `${JSON.stringify(report, null, 2)}\n`, "utf8");
  }

  return { report, savedTo };
}
