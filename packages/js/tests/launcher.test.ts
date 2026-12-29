import { chmodSync, mkdirSync, mkdtempSync, readFileSync, rmSync, statSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { runCli } from "../src/cli.js";
import {
  clearPlatformState,
  getPlatformPaths,
  loadOrCreatePlatformConfig,
  readPlatformState,
  writePlatformState,
} from "../src/launcher/config.js";
import { formatDoctorReport, runDoctor } from "../src/launcher/doctor.js";
import { buildReleaseAssetUrl, sha256Bytes, verifySha256 } from "../src/launcher/runtime.js";
import { reduceMenuKey, renderNonInteractiveGuide, renderWelcomeScreen } from "../src/launcher/tui.js";

const tempDirs: string[] = [];

function makeTempDir(prefix: string): string {
  const dir = mkdtempSync(join(tmpdir(), prefix));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir) rmSync(dir, { recursive: true, force: true });
  }
});

describe("launcher config & state", () => {
  it("creates private 0600 config atomically and preserves secrets on reload", () => {
    const home = makeTempDir("ot-home-");
    const paths = getPlatformPaths("0.2.0", { OPENTRACE_HOME: home });
    const first = loadOrCreatePlatformConfig(paths);
    expect(first.created).toBe(true);
    expect(first.config.secretKey.length).toBeGreaterThan(20);
    expect(first.config.bootstrapToken.length).toBeGreaterThan(20);
    const mode = statSync(paths.configPath).mode & 0o777;
    if (process.platform !== "win32") {
      expect(mode).toBe(0o600);
    }
    const second = loadOrCreatePlatformConfig(paths);
    expect(second.created).toBe(false);
    expect(second.config.secretKey).toBe(first.config.secretKey);
    expect(second.config.bootstrapToken).toBe(first.config.bootstrapToken);
  });

  it("writes, reads, and clears platform state cleanly", () => {
    const home = makeTempDir("ot-state-");
    const paths = getPlatformPaths("0.2.0", { OPENTRACE_HOME: home });
    expect(readPlatformState(paths)).toBeNull();
    writePlatformState(paths, {
      version: "0.2.0",
      url: "http://127.0.0.1:8000",
      apiHost: "127.0.0.1",
      apiPort: 8000,
      pgPort: 54339,
      redisPort: 63809,
      apiPid: 12345,
      pgManaged: true,
      redisPid: 12346,
      dockerProject: null,
      startedAt: "2026-12-30T00:00:00Z",
    });
    expect(readPlatformState(paths)?.url).toBe("http://127.0.0.1:8000");
    clearPlatformState(paths);
    expect(readPlatformState(paths)).toBeNull();
  });
});

describe("welcome TUI", () => {
  it("renders requested branding and choices", () => {
    const text = renderWelcomeScreen({ version: "0.2.0", selected: 1, color: false });
    expect(text).toContain("OpenTrace");
    expect(text).toContain("LLM Evaluation & Observability Platform");
    expect(text).toContain("Ready");
    expect(text).toContain("Welcome to OpenTrace.");
    expect(text).toContain("Evaluate. Observe. Understand.");
    expect(text).toContain("01  Continue in CLI");
    expect(text).toContain("02  Open Web Dashboard");

    const guide = renderNonInteractiveGuide("0.2.0");
    expect(guide).toContain("npx @garvit-821/opentrace start");
    expect(guide).toContain("npx @garvit-821/opentrace doctor");
  });

  it("handles arrow keys, number shortcuts, enter, and quit", () => {
    expect(reduceMenuKey(0, { name: "down" })).toEqual({ index: 1, action: null });
    expect(reduceMenuKey(1, { name: "up" })).toEqual({ index: 0, action: null });
    expect(reduceMenuKey(0, { name: "return" })).toEqual({ index: 0, action: "cli" });
    expect(reduceMenuKey(1, { name: "return" })).toEqual({ index: 1, action: "dashboard" });
    expect(reduceMenuKey(0, { sequence: "2" })).toEqual({ index: 1, action: "dashboard" });
    expect(reduceMenuKey(1, { sequence: "1" })).toEqual({ index: 0, action: "cli" });
    expect(reduceMenuKey(0, { name: "q" })).toEqual({ index: 0, action: "quit" });
    expect(reduceMenuKey(0, { name: "c", ctrl: true })).toEqual({ index: 0, action: "quit" });
  });
});

describe("doctor & runtime helpers", () => {
  it("reports Ollama Qwen models and detects outdated Node versions", async () => {
    const home = makeTempDir("ot-doc-");
    const paths = getPlatformPaths("0.2.0", { OPENTRACE_HOME: home });
    const mockFetch: typeof globalThis.fetch = async (url) => {
      if (String(url).endsWith("/api/tags")) {
        return new Response(JSON.stringify({ models: [{ name: "qwen2.5:7b" }, { name: "qwen3:8b" }] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("", { status: 404 });
    };
    const report = await runDoctor({
      paths,
      version: "0.2.0",
      nodeVersion: "v24.2.0",
      findBinary: (bin) =>
        bin === "uv" || bin === "pg_ctl" || bin === "initdb" || bin === "redis-server"
          ? `/usr/bin/${bin}`
          : null,
      checkPortFree: async () => true,
      bundledWebReady: true,
      bundledPythonReady: true,
      fetch: mockFetch,
    });
    expect(report.ok).toBe(true);
    expect(report.ollamaModels).toEqual(["qwen2.5:7b", "qwen3:8b"]);
    const rendered = formatDoctorReport(report);
    expect(rendered).toContain("Qwen: qwen2.5:7b, qwen3:8b");

    const oldNode = await runDoctor({
      paths,
      version: "0.2.0",
      nodeVersion: "v20.11.0",
      findBinary: () => null,
      checkPortFree: async () => true,
      fetch: async () => {
        throw new Error("offline");
      },
    });
    expect(oldNode.ok).toBe(false);
  });

  it("builds pinned release URLs and verifies sha256 digests", () => {
    expect(buildReleaseAssetUrl("0.2.0", "opentrace-platform-v0.2.0.tar.gz")).toBe(
      "https://github.com/Garvit-821/OpenTrace/releases/download/v0.2.0/opentrace-platform-v0.2.0.tar.gz",
    );
    const bytes = new TextEncoder().encode("opentrace");
    const hash = sha256Bytes(bytes);
    expect(verifySha256(bytes, hash)).toBe(true);
    expect(verifySha256(bytes, "0".repeat(64))).toBe(false);
  });
});

describe("CLI launcher routing", () => {
  it("routes cli, status, stop, doctor, and ollama commands", async () => {
    const home = makeTempDir("ot-cli-");
    const cwd = makeTempDir("ot-cwd-");
    mkdirSync(cwd, { recursive: true });
    chmodSync(home, 0o700);
    const datasetPath = join(cwd, "mini.jsonl");
    writeFileSync(datasetPath, '{"case_id":"c1","prompt":"Return JSON"}\n', "utf8");
    const reportPath = join(cwd, "report.json");

    const lines: string[] = [];
    const errors: string[] = [];
    const env = { OPENTRACE_HOME: home };

    const mockFetch: typeof globalThis.fetch = async (url) => {
      if (String(url).endsWith("/api/tags")) {
        return new Response(JSON.stringify({ models: [{ name: "qwen2.5:7b" }] }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      if (String(url).endsWith("/api/chat")) {
        return new Response(JSON.stringify({ message: { content: '{"ok":true}' } }), {
          status: 200,
          headers: { "Content-Type": "application/json" },
        });
      }
      return new Response("{}", { status: 404 });
    };

    expect(await runCli(["cli"], { stdout: (s) => lines.push(s), stderr: (s) => errors.push(s), env })).toBe(
      0,
    );
    expect(lines.join("\n")).toContain("opentrace ollama eval");

    lines.length = 0;
    expect(
      await runCli(["status", "--json"], {
        stdout: (s) => lines.push(s),
        stderr: (s) => errors.push(s),
        env,
      }),
    ).toBe(0);
    expect(JSON.parse(lines[0] ?? "{}")).toEqual({ running: false, state: null });

    lines.length = 0;
    expect(
      await runCli(["stop", "--json"], { stdout: (s) => lines.push(s), stderr: (s) => errors.push(s), env }),
    ).toBe(0);
    expect(JSON.parse(lines[0] ?? "{}").stopped).toBe(false);

    lines.length = 0;
    expect(
      await runCli(["doctor", "--json"], {
        stdout: (s) => lines.push(s),
        stderr: (s) => errors.push(s),
        env,
        fetch: mockFetch,
      }),
    ).toBe(0);
    const docJson = JSON.parse(lines[0] ?? "{}") as { ollamaModels: string[] };
    expect(docJson.ollamaModels).toEqual(["qwen2.5:7b"]);

    lines.length = 0;
    expect(
      await runCli(["ollama", "list", "--json"], {
        stdout: (s) => lines.push(s),
        stderr: (s) => errors.push(s),
        env,
        fetch: mockFetch,
      }),
    ).toBe(0);
    expect(JSON.parse(lines[0] ?? "{}").models[0].name).toBe("qwen2.5:7b");

    lines.length = 0;
    expect(
      await runCli(
        [
          "ollama",
          "eval",
          "--model",
          "qwen2.5:7b",
          "--dataset",
          "mini.jsonl",
          "--evaluator",
          "json_valid",
          "--report",
          "report.json",
          "--json",
        ],
        {
          stdout: (s) => lines.push(s),
          stderr: (s) => errors.push(s),
          env,
          cwd,
          fetch: mockFetch,
        },
      ),
    ).toBe(0);
    const evalOut = JSON.parse(lines[0] ?? "{}") as { report: { pass_rate: number }; savedTo: string };
    expect(evalOut.report.pass_rate).toBe(1);
    expect(evalOut.savedTo).toBe(reportPath);
    expect(JSON.parse(readFileSync(reportPath, "utf8")).passed_cases).toBe(1);
    expect(errors).toEqual([]);
  });
});
