/** Environment & dependency diagnostics (`opentrace doctor`). */

import { execFileSync } from "node:child_process";
import { existsSync } from "node:fs";
import { createServer } from "node:net";
import { DEFAULT_OLLAMA_URL, type PlatformPaths, readPlatformState } from "./config.js";

export type CheckStatus = "ok" | "warn" | "error";

export interface DoctorCheck {
  name: string;
  status: CheckStatus;
  detail: string;
  fix?: string;
}

export interface DoctorReport {
  ok: boolean;
  version: string;
  homeDir: string;
  checks: DoctorCheck[];
  ollamaModels: string[];
}

export interface DoctorDeps {
  findBinary?: (cmd: string) => string | null;
  fetch?: typeof globalThis.fetch;
  checkPortFree?: (port: number, host: string) => Promise<boolean>;
  nodeVersion?: string;
  bundledWebReady?: boolean;
  bundledPythonReady?: boolean;
  paths: PlatformPaths;
  version: string;
  ollamaUrl?: string;
  apiPort?: number;
}

export function defaultFindBinary(cmd: string): string | null {
  const tool = process.platform === "win32" ? "where" : "which";
  try {
    const out = execFileSync(tool, [cmd], {
      encoding: "utf8",
      stdio: ["ignore", "pipe", "ignore"],
    }).trim();
    const first = out.split(/\r?\n/)[0]?.trim();
    return first || null;
  } catch {
    return null;
  }
}

export function checkPortFree(port: number, host = "127.0.0.1"): Promise<boolean> {
  return new Promise((resolve) => {
    const server = createServer();
    server.once("error", () => resolve(false));
    server.once("listening", () => {
      server.close(() => resolve(true));
    });
    server.listen(port, host);
  });
}

function parseNodeMajorMinor(raw: string): [number, number] {
  const cleaned = raw.replace(/^v/, "").split(".");
  return [Number(cleaned[0]) || 0, Number(cleaned[1]) || 0];
}

export async function runDoctor(deps: DoctorDeps): Promise<DoctorReport> {
  const find = deps.findBinary ?? defaultFindBinary;
  const fetchFn = deps.fetch ?? globalThis.fetch;
  const portCheck = deps.checkPortFree ?? checkPortFree;
  const ollamaUrl = (deps.ollamaUrl ?? DEFAULT_OLLAMA_URL).replace(/\/+$/, "");
  const checks: DoctorCheck[] = [];
  const ollamaModels: string[] = [];

  const nodeVer = deps.nodeVersion ?? process.version;
  const [major, minor] = parseNodeMajorMinor(nodeVer);
  if (major > 22 || (major === 22 && minor >= 12)) {
    checks.push({ name: "node", status: "ok", detail: `Node.js ${nodeVer}` });
  } else {
    checks.push({
      name: "node",
      status: "error",
      detail: `Node.js ${nodeVer} is older than required >= 22.12.0.`,
      fix: "Install Node.js 22.12+ or 24 LTS.",
    });
  }

  const uvBin = find("uv");
  const pyBin = find("python3") ?? find("python");
  if (uvBin) {
    checks.push({ name: "python-runtime", status: "ok", detail: `uv found (${uvBin})` });
  } else if (pyBin) {
    checks.push({ name: "python-runtime", status: "ok", detail: `Python found (${pyBin})` });
  } else {
    checks.push({
      name: "python-runtime",
      status: "warn",
      detail: "Neither uv nor python3 found on PATH.",
      fix: "Install uv (https://docs.astral.sh/uv/) or Python 3.11+ for local backend execution.",
    });
  }

  const pgCtl = find("pg_ctl");
  const initdb = find("initdb");
  const docker = find("docker");
  if (pgCtl && initdb) {
    checks.push({ name: "postgresql", status: "ok", detail: `PostgreSQL host binaries found (${pgCtl})` });
  } else if (docker) {
    checks.push({
      name: "postgresql",
      status: "ok",
      detail: `Docker found (${docker}); PostgreSQL will run via container fallback.`,
    });
  } else {
    checks.push({
      name: "postgresql",
      status: "warn",
      detail: "PostgreSQL binaries and Docker were not found.",
      fix: "Install PostgreSQL 16+ (e.g. `brew install postgresql@16`) or Docker.",
    });
  }

  const redisBin = find("redis-server");
  if (redisBin) {
    checks.push({ name: "redis", status: "ok", detail: `Redis found (${redisBin})` });
  } else if (docker) {
    checks.push({
      name: "redis",
      status: "ok",
      detail: "Docker found; Redis will run via container fallback.",
    });
  } else {
    checks.push({
      name: "redis",
      status: "warn",
      detail: "Redis binary and Docker were not found.",
      fix: "Install Redis (e.g. `brew install redis`) or Docker.",
    });
  }

  checks.push({
    name: "web-dashboard",
    status: deps.bundledWebReady ? "ok" : "warn",
    detail: deps.bundledWebReady
      ? "Bundled web dashboard assets available."
      : "No local bundled web dashboard found (will download release bundle on `start`).",
  });

  checks.push({
    name: "backend-bundle",
    status: deps.bundledPythonReady ? "ok" : "warn",
    detail: deps.bundledPythonReady
      ? "Local backend wheels/venv available."
      : "Backend runtime will be provisioned from release wheels on `start`.",
  });

  const ollamaBin = find("ollama");
  try {
    const resp = await fetchFn(`${ollamaUrl}/api/tags`, { signal: AbortSignal.timeout(2500) });
    if (resp.ok) {
      const data = (await resp.json()) as { models?: Array<{ name?: unknown }> };
      for (const m of data.models ?? []) {
        if (typeof m.name === "string" && m.name.trim()) {
          ollamaModels.push(m.name);
        }
      }
      const qwen = ollamaModels.filter((n) => n.toLowerCase().includes("qwen"));
      const qwenNote = qwen.length > 0 ? ` (Qwen: ${qwen.join(", ")})` : "";
      checks.push({
        name: "ollama",
        status: "ok",
        detail: `Ollama reachable at ${ollamaUrl} with ${ollamaModels.length} model(s)${qwenNote}.`,
      });
    } else {
      checks.push({
        name: "ollama",
        status: "warn",
        detail: `Ollama responded HTTP ${resp.status} at ${ollamaUrl}.`,
      });
    }
  } catch {
    checks.push({
      name: "ollama",
      status: "warn",
      detail: ollamaBin
        ? `Ollama installed (${ollamaBin}) but server is not running at ${ollamaUrl}.`
        : `Ollama not detected at ${ollamaUrl}.`,
      fix: ollamaBin ? "Start it with `ollama serve`." : "Install Ollama to evaluate local models like Qwen.",
    });
  }

  const state = readPlatformState(deps.paths);
  if (state) {
    try {
      const resp = await fetchFn(`${state.url}/api/v1/health/ready`, { signal: AbortSignal.timeout(2000) });
      checks.push({
        name: "opentrace-platform",
        status: resp.ok ? "ok" : "warn",
        detail: resp.ok
          ? `OpenTrace running and ready at ${state.url}`
          : `OpenTrace state found (${state.url}), readiness returned HTTP ${resp.status}.`,
      });
    } catch {
      checks.push({
        name: "opentrace-platform",
        status: "warn",
        detail: `Stale platform state recorded for ${state.url} (not reachable).`,
        fix: "Run `npx @garvit-821/opentrace stop` then `start`.",
      });
    }
  } else {
    const port = deps.apiPort ?? 8000;
    const free = await portCheck(port, "127.0.0.1");
    checks.push({
      name: "opentrace-platform",
      status: free ? "ok" : "warn",
      detail: free
        ? `Not currently running; default port ${port} is free.`
        : `Port ${port} is already in use by another process.`,
      fix: free ? undefined : `Pass --port <PORT> to \`npx @garvit-821/opentrace start\`.`,
    });
  }

  const configExists = existsSync(deps.paths.configPath);
  checks.push({
    name: "config",
    status: "ok",
    detail: configExists
      ? `Config initialized at ${deps.paths.configPath}`
      : `Config will be created on first start at ${deps.paths.configPath}`,
  });

  const ok = !checks.some((c) => c.status === "error");
  return { ok, version: deps.version, homeDir: deps.paths.homeDir, checks, ollamaModels };
}

export function formatDoctorReport(report: DoctorReport): string {
  const lines = [`OpenTrace Doctor v${report.version}`, `Home: ${report.homeDir}`, ""];
  for (const check of report.checks) {
    const tag = check.status === "ok" ? "[OK]  " : check.status === "warn" ? "[WARN]" : "[FAIL]";
    lines.push(`${tag} ${check.name}: ${check.detail}`);
    if (check.fix) {
      lines.push(`       -> ${check.fix}`);
    }
  }
  return lines.join("\n");
}
