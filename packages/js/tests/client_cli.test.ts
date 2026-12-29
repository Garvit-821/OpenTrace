import { mkdtempSync, readFileSync, rmSync, statSync, symlinkSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import { join } from "node:path";
import { afterEach, describe, expect, it } from "vitest";
import { EXIT_ERROR, runCli } from "../src/cli.js";
import { OpenTrace, validateBaseUrl } from "../src/client.js";
import { type OpenTraceApiError, OpenTraceConfigError, OpenTraceTransportError } from "../src/errors.js";

const tempDirs: string[] = [];

function makeTempDir(): string {
  const dir = mkdtempSync(join(tmpdir(), "opentrace-js-test-"));
  tempDirs.push(dir);
  return dir;
}

afterEach(() => {
  while (tempDirs.length > 0) {
    const dir = tempDirs.pop();
    if (dir) {
      rmSync(dir, { recursive: true, force: true });
    }
  }
});

describe("OpenTrace SDK client", () => {
  it("validates base URL and API keys safely", () => {
    expect(validateBaseUrl("http://localhost:8000/")).toBe("http://localhost:8000");
    expect(() => validateBaseUrl("https://user:pass@localhost:8000")).toThrow(OpenTraceConfigError);
    expect(() => validateBaseUrl("http://localhost:8000/api")).toThrow(OpenTraceConfigError);
    expect(() => new OpenTrace({ apiKey: "   " })).toThrow(OpenTraceConfigError);
    expect(() => new OpenTrace({ apiKey: "bad\nkey" })).toThrow(OpenTraceConfigError);
  });

  it("retries idempotent GET on 503 and returns parsed projects", async () => {
    let calls = 0;
    const mockFetch: typeof fetch = async (input, init) => {
      calls += 1;
      const authHeader = new Headers(init?.headers).get("Authorization");
      expect(authHeader).toBe("Bearer otk_test1234_secretvalue");
      expect(String(input)).toContain("/api/v1/projects");
      if (calls === 1) {
        return new Response(JSON.stringify({ error: { code: "unavailable", message: "try again" } }), {
          status: 503,
          headers: { "Content-Type": "application/json", "Retry-After": "0" },
        });
      }
      return new Response(
        JSON.stringify({
          items: [
            {
              id: "0195f8b0-0000-7000-8000-000000000001",
              workspace_id: "0195f8b0-0000-7000-8000-000000000000",
              name: "Demo",
              slug: "demo",
              description: null,
              content_capture_enabled: false,
              content_capture_violation: "drop",
              remote_judges_allowed: false,
              min_slice_sample_count: 30,
              observation_retention_days: null,
              content_retention_days: null,
              evaluation_output_retention_days: null,
              created_at: "2026-12-29T00:00:00Z",
              updated_at: "2026-12-29T00:00:00Z",
            },
          ],
          next_cursor: null,
        }),
        { status: 200, headers: { "Content-Type": "application/json" } },
      );
    };

    const client = new OpenTrace({
      baseUrl: "http://127.0.0.1:8000",
      apiKey: "otk_test1234_secretvalue",
      sleep: async () => {},
      jitter: () => 0,
      fetch: mockFetch,
    });
    const page = await client.projects.list({ limit: 10 });
    expect(calls).toBe(2);
    expect(page.items).toHaveLength(1);
    expect(page.items[0]?.slug).toBe("demo");
  });

  it("never retries plain POST and parses structured ErrorEnvelope into OpenTraceApiError", async () => {
    let calls = 0;
    const client = new OpenTrace({
      baseUrl: "http://127.0.0.1:8000",
      apiKey: "otk_test1234_secretvalue",
      sleep: async () => {},
      fetch: async () => {
        calls += 1;
        return new Response(
          JSON.stringify({
            error: {
              code: "validation_error",
              message: "Request validation failed.",
              details: { errors: [{ loc: ["body", "name"], msg: "Field required" }] },
              request_id: "req_123",
            },
          }),
          { status: 422, headers: { "Content-Type": "application/json", "X-Request-ID": "req_123" } },
        );
      },
    });

    await expect(client.projects.create({ name: "" })).rejects.toMatchObject({
      name: "OpenTraceApiError",
      statusCode: 422,
      code: "validation_error",
      requestId: "req_123",
    } satisfies Partial<OpenTraceApiError>);
    expect(calls).toBe(1);
  });

  it("wraps transport errors without exposing raw API key", async () => {
    const secret = "otk_abcd1234_supersecretkey999999999";
    const client = new OpenTrace({
      baseUrl: "http://127.0.0.1:8000",
      apiKey: secret,
      maxRetries: 0,
      fetch: async () => {
        throw new TypeError("fetch failed");
      },
    });
    let caught: unknown;
    try {
      await client.health.live();
    } catch (err) {
      caught = err;
    }
    expect(caught).toBeInstanceOf(OpenTraceTransportError);
    expect((caught as Error).message).not.toContain(secret);
  });

  it("supports multipart artifact upload and binary download", async () => {
    const client = new OpenTrace({
      baseUrl: "http://127.0.0.1:8000",
      apiKey: "otk_test1234_secretvalue",
      fetch: async (input, init) => {
        const url = String(input);
        if (url.endsWith("/api/v1/artifacts") && init?.method === "POST") {
          expect(init.body).toBeInstanceOf(FormData);
          return new Response(
            JSON.stringify({
              id: "0195f8b0-0000-7000-8000-000000000099",
              workspace_id: "0195f8b0-0000-7000-8000-000000000000",
              project_id: "0195f8b0-0000-7000-8000-000000000001",
              kind: "dataset_upload",
              media_type: "application/jsonl",
              byte_size: 12,
              sha256: "sha256:abc",
              sensitive: false,
              created_at: "2026-12-29T00:00:00Z",
              expires_at: null,
              download_url: "/api/v1/artifacts/0195f8b0-0000-7000-8000-000000000099/content",
            }),
            { status: 201 },
          );
        }
        return new Response(new Uint8Array([65, 66, 67]), { status: 200 });
      },
    });
    const uploaded = await client.artifacts.upload({
      data: '{"a":"b"}\n',
      filename: "cases.jsonl",
      project_id: "0195f8b0-0000-7000-8000-000000000001",
      kind: "dataset_upload",
    });
    expect(uploaded.byte_size).toBe(12);
    const bytes = await client.artifacts.download(uploaded.id);
    expect(Array.from(bytes)).toEqual([65, 66, 67]);
  });
});

describe("opentrace Node CLI", () => {
  it("writes 0600 .env safely on init and refuses symlinks or unforced overwrites", async () => {
    const dir = makeTempDir();
    const stdout: string[] = [];
    const stderr: string[] = [];
    const envPath = join(dir, ".env");

    const code1 = await runCli(["init", "--path", ".env", "--base-url", "http://127.0.0.1:8000", "--json"], {
      cwd: dir,
      stdout: (s) => stdout.push(s),
      stderr: (s) => stderr.push(s),
    });
    expect(code1).toBe(0);
    expect(stderr).toEqual([]);
    const parsed = JSON.parse(stdout[0] ?? "") as { generated: string[] };
    expect(parsed.generated).toEqual(["OPENTRACE_SECRET_KEY", "OPENTRACE_BOOTSTRAP_TOKEN"]);
    expect(statSync(envPath).mode & 0o777).toBe(0o600);
    expect(readFileSync(envPath, "utf8")).toContain("OPENTRACE_BASE_URL=http://127.0.0.1:8000");

    const codeNoForce = await runCli(["init", "--path", ".env", "--json"], {
      cwd: dir,
      stdout: () => {},
      stderr: (s) => stderr.push(s),
    });
    expect(codeNoForce).toBe(EXIT_ERROR);
    expect(JSON.parse(stderr[0] ?? "").error.code).toBe("env_exists");

    const realTarget = join(dir, "real.txt");
    writeFileSync(realTarget, "keep");
    const sym = join(dir, "link.env");
    symlinkSync(realTarget, sym);
    const codeSym = await runCli(["init", "--path", "link.env", "--force"], {
      cwd: dir,
      stdout: () => {},
      stderr: (s) => stderr.push(s),
    });
    expect(codeSym).toBe(EXIT_ERROR);
  });

  it("runs local eval command cleanly in text and json modes", async () => {
    const out: string[] = [];
    const code = await runCli(
      [
        "eval",
        "--evaluator",
        "json_valid",
        "--output",
        '{"answer":"Paris"}',
        "--config",
        '{"require_type":"object"}',
        "--json",
      ],
      { stdout: (s) => out.push(s), stderr: () => {} },
    );
    expect(code).toBe(0);
    const res = JSON.parse(out[0] ?? "") as Array<{ status: string; score_numeric: number }>;
    expect(res[0]?.status).toBe("scored");
    expect(res[0]?.score_numeric).toBe(1.0);
  });

  it("manages projects via CLI with global or local flags and returns EXIT_ERROR on API error", async () => {
    const out: string[] = [];
    const err: string[] = [];
    const mockFetch: typeof fetch = async (input, init) => {
      const url = String(input);
      if (url.endsWith("/api/v1/projects") && init?.method === "POST") {
        return new Response(
          JSON.stringify({
            id: "0195f8b0-0000-7000-8000-000000000001",
            workspace_id: "0195f8b0-0000-7000-8000-000000000000",
            name: "Support RAG",
            slug: "support-rag",
            description: null,
            content_capture_enabled: false,
            content_capture_violation: "drop",
            remote_judges_allowed: false,
            min_slice_sample_count: 30,
            observation_retention_days: null,
            content_retention_days: null,
            evaluation_output_retention_days: null,
            created_at: "2026-12-29T00:00:00Z",
            updated_at: "2026-12-29T00:00:00Z",
          }),
          { status: 201 },
        );
      }
      return new Response(JSON.stringify({ error: { code: "not_found", message: "project not found" } }), {
        status: 404,
      });
    };

    const okCode = await runCli(
      [
        "--base-url",
        "http://localhost:8000",
        "--api-key",
        "otk_abcd1234_secretvalue",
        "project",
        "create",
        "--name",
        "Support RAG",
      ],
      { fetch: mockFetch, stdout: (s) => out.push(s), stderr: (s) => err.push(s) },
    );
    expect(okCode).toBe(0);
    expect(out[0]).toContain("support-rag");

    const badCode = await runCli(["project", "get", "0195f8b0-0000-7000-8000-000000000099", "--json"], {
      fetch: mockFetch,
      env: { OPENTRACE_BASE_URL: "http://localhost:8000" },
      stdout: () => {},
      stderr: (s) => err.push(s),
    });
    expect(badCode).toBe(EXIT_ERROR);
    expect(JSON.parse(err[0] ?? "").error.code).toBe("not_found");
  });
});
