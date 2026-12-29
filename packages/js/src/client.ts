/** Typed async HTTP client for the OpenTrace API (`/api/v1`). */

import { randomInt } from "node:crypto";
import {
  OpenTraceApiError,
  OpenTraceConfigError,
  OpenTraceTransportError,
  type ValidationProblem,
} from "./errors.js";
import type {
  ApiKey,
  ApiKeyCreated,
  ApiKeyCreateInput,
  Artifact,
  ArtifactUploadInput,
  HealthLive,
  HealthReady,
  LoginRequest,
  Member,
  MemberCreateInput,
  MemberUpdateInput,
  Page,
  Project,
  ProjectCreateInput,
  ProjectUpdateInput,
  SessionOut,
  SetupRequest,
  SetupStatus,
} from "./types.js";

export const DEFAULT_BASE_URL = "http://localhost:8000";
const IDEMPOTENT_METHODS = new Set(["GET", "HEAD", "OPTIONS", "PUT", "DELETE"]);
const RETRYABLE_STATUSES = new Set([429, 502, 503, 504]);
const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

function hasDisallowedChars(value: string): boolean {
  for (let i = 0; i < value.length; i += 1) {
    const code = value.charCodeAt(i);
    if (code <= 32 || code === 127) {
      return true;
    }
  }
  return false;
}

export function validateBaseUrl(raw: string): string {
  const cleaned = raw.trim().replace(/\/+$/, "");
  if (!cleaned || hasDisallowedChars(cleaned)) {
    throw new OpenTraceConfigError(
      "OPENTRACE_BASE_URL must not be empty or contain whitespace/control characters.",
    );
  }
  let parsed: URL;
  try {
    parsed = new URL(cleaned);
  } catch {
    throw new OpenTraceConfigError("OPENTRACE_BASE_URL must be a valid http:// or https:// URL.");
  }
  if (parsed.protocol !== "http:" && parsed.protocol !== "https:") {
    throw new OpenTraceConfigError("OPENTRACE_BASE_URL must be a valid http:// or https:// URL.");
  }
  if (parsed.username !== "" || parsed.password !== "") {
    throw new OpenTraceConfigError("OPENTRACE_BASE_URL must not embed credentials.");
  }
  if ((parsed.pathname !== "" && parsed.pathname !== "/") || parsed.search !== "" || parsed.hash !== "") {
    throw new OpenTraceConfigError("OPENTRACE_BASE_URL must not include a path, query, or fragment.");
  }
  return parsed.origin;
}

function validateUuid(value: string, fieldName: string): string {
  const trimmed = value.trim();
  if (!UUID_RE.test(trimmed)) {
    throw new OpenTraceConfigError(`Invalid ${fieldName} UUID.`);
  }
  return trimmed;
}

function extractProblems(details: unknown): ValidationProblem[] {
  if (!details || typeof details !== "object" || !("errors" in details)) {
    return [];
  }
  const raw = (details as { errors?: unknown }).errors;
  if (!Array.isArray(raw)) {
    return [];
  }
  const problems: ValidationProblem[] = [];
  for (const item of raw) {
    if (!item || typeof item !== "object") continue;
    const obj = item as Record<string, unknown>;
    if (typeof obj.msg !== "string") continue;
    const loc = Array.isArray(obj.loc) ? obj.loc.map((part) => String(part)) : [];
    const problem: ValidationProblem = { loc, msg: obj.msg };
    if (typeof obj.type === "string") {
      problem.type = obj.type;
    }
    problems.push(problem);
  }
  return problems;
}

async function parseApiError(response: Response): Promise<OpenTraceApiError> {
  const headerRid = response.headers.get("X-Request-ID") ?? null;
  try {
    const body = (await response.json()) as {
      error?: { code?: unknown; message?: unknown; details?: unknown; request_id?: unknown };
    };
    if (body?.error && typeof body.error.code === "string" && typeof body.error.message === "string") {
      const details =
        body.error.details && typeof body.error.details === "object" && !Array.isArray(body.error.details)
          ? (body.error.details as Record<string, unknown>)
          : {};
      return new OpenTraceApiError({
        statusCode: response.status,
        code: body.error.code,
        message: body.error.message,
        details,
        requestId: typeof body.error.request_id === "string" ? body.error.request_id : headerRid,
        problems: extractProblems(details),
      });
    }
  } catch {
    // Non-JSON error body falls through cleanly to generic envelope.
  }
  return new OpenTraceApiError({
    statusCode: response.status,
    code: "http_error",
    message: `HTTP ${response.status} error from server.`,
    requestId: headerRid,
  });
}

function parseRetryAfterSeconds(response: Response): number | null {
  const raw = response.headers.get("Retry-After");
  if (!raw?.trim()) {
    return null;
  }
  const num = Number(raw.trim());
  if (Number.isFinite(num) && num > 0) {
    return num;
  }
  const parsedDate = Date.parse(raw.trim());
  if (!Number.isNaN(parsedDate)) {
    const deltaSec = (parsedDate - Date.now()) / 1000;
    return deltaSec > 0 ? deltaSec : null;
  }
  return null;
}

export interface OpenTraceClientOptions {
  baseUrl?: string;
  apiKey?: string;
  timeoutMs?: number;
  maxRetries?: number;
  backoffBaseMs?: number;
  backoffCapMs?: number;
  fetch?: typeof globalThis.fetch;
  sleep?: (ms: number) => Promise<void>;
  jitter?: (ceilingMs: number) => number;
}

interface RequestOptions {
  params?: Record<string, string | number | undefined>;
  json?: unknown;
  body?: NonNullable<RequestInit["body"]>;
  headers?: Record<string, string>;
  rawResponse?: boolean;
}

export class OpenTrace {
  readonly baseUrl: string;
  private readonly apiKey: string;
  private readonly timeoutMs: number;
  private readonly maxRetries: number;
  private readonly backoffBaseMs: number;
  private readonly backoffCapMs: number;
  private readonly fetchImpl: typeof globalThis.fetch;
  private readonly sleepFn: (ms: number) => Promise<void>;
  private readonly jitterFn: (ceilingMs: number) => number;

  readonly health: HealthClient;
  readonly auth: AuthClient;
  readonly projects: ProjectsClient;
  readonly members: MembersClient;
  readonly apiKeys: ApiKeysClient;
  readonly artifacts: ArtifactsClient;

  constructor(options: OpenTraceClientOptions = {}) {
    const rawUrl = options.baseUrl ?? process.env.OPENTRACE_BASE_URL ?? DEFAULT_BASE_URL;
    this.baseUrl = validateBaseUrl(rawUrl);

    const rawKey = options.apiKey ?? process.env.OPENTRACE_API_KEY;
    if (rawKey !== undefined) {
      const stripped = rawKey.trim();
      if (!stripped || hasDisallowedChars(stripped)) {
        throw new OpenTraceConfigError(
          "OPENTRACE_API_KEY must not be empty or contain whitespace/control chars.",
        );
      }
      this.apiKey = stripped;
    } else {
      this.apiKey = "";
    }

    const timeoutMs = options.timeoutMs ?? 10_000;
    const backoffBaseMs = options.backoffBaseMs ?? 250;
    const backoffCapMs = options.backoffCapMs ?? 5_000;
    const maxRetries = options.maxRetries ?? 3;

    for (const [label, val] of [
      ["timeoutMs", timeoutMs],
      ["backoffBaseMs", backoffBaseMs],
      ["backoffCapMs", backoffCapMs],
    ] as const) {
      if (!Number.isFinite(val) || val <= 0) {
        throw new OpenTraceConfigError(`${label} must be a positive finite number.`);
      }
    }
    if (!Number.isInteger(maxRetries) || maxRetries < 0) {
      throw new OpenTraceConfigError("maxRetries must be a non-negative integer.");
    }

    this.timeoutMs = timeoutMs;
    this.maxRetries = maxRetries;
    this.backoffBaseMs = backoffBaseMs;
    this.backoffCapMs = backoffCapMs;
    this.fetchImpl = options.fetch ?? globalThis.fetch.bind(globalThis);
    this.sleepFn = options.sleep ?? ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));
    this.jitterFn =
      options.jitter ?? ((ceiling) => (ceiling <= 0 ? 0 : randomInt(0, Math.ceil(ceiling) + 1)));

    this.health = new HealthClient(this);
    this.auth = new AuthClient(this);
    this.projects = new ProjectsClient(this);
    this.members = new MembersClient(this);
    this.apiKeys = new ApiKeysClient(this);
    this.artifacts = new ArtifactsClient(this);
  }

  hasApiKey(): boolean {
    return this.apiKey.length > 0;
  }

  private isIdempotent(method: string, headers?: Record<string, string>): boolean {
    const upper = method.toUpperCase();
    if (IDEMPOTENT_METHODS.has(upper)) {
      return true;
    }
    if (upper === "POST" && headers) {
      return Object.entries(headers).some(
        ([k, v]) => k.toLowerCase() === "idempotency-key" && v.trim().length > 0,
      );
    }
    return false;
  }

  private retryDelayMs(attempt: number, response?: Response): number {
    const exp = Math.min(30, attempt);
    const ceiling = Math.min(this.backoffCapMs, this.backoffBaseMs * 2 ** exp);
    let delay = Math.max(0, Math.min(ceiling, this.jitterFn(ceiling)));
    if (response) {
      const retrySec = parseRetryAfterSeconds(response);
      if (retrySec !== null) {
        delay = Math.max(delay, Math.min(this.backoffCapMs, retrySec * 1000));
      }
    }
    return delay;
  }

  async _request<T>(method: string, path: string, opts: RequestOptions = {}): Promise<T> {
    const url = new URL(`${this.baseUrl}${path}`);
    if (opts.params) {
      for (const [k, v] of Object.entries(opts.params)) {
        if (v !== undefined) {
          url.searchParams.set(k, String(v));
        }
      }
    }

    const idempotent = this.isIdempotent(method, opts.headers);
    const attempts = idempotent ? this.maxRetries + 1 : 1;

    for (let attempt = 0; attempt < attempts; attempt += 1) {
      const headers = new Headers(opts.headers);
      if (!headers.has("Accept")) {
        headers.set("Accept", "application/json");
      }
      if (this.apiKey) {
        headers.set("Authorization", `Bearer ${this.apiKey}`);
      }
      let body = opts.body;
      if (opts.json !== undefined) {
        if (!headers.has("Content-Type")) {
          headers.set("Content-Type", "application/json");
        }
        body = JSON.stringify(opts.json);
      }

      const controller = new AbortController();
      const timer = setTimeout(() => controller.abort(), this.timeoutMs);
      let response: Response;
      try {
        response = await this.fetchImpl(url.toString(), {
          method,
          headers,
          body,
          signal: controller.signal,
        });
      } catch (err) {
        clearTimeout(timer);
        if (attempt + 1 < attempts) {
          await this.sleepFn(this.retryDelayMs(attempt));
          continue;
        }
        const errName = err instanceof Error ? err.name : "TransportError";
        throw new OpenTraceTransportError(`Request ${method} ${path} failed: ${errName}`);
      }
      clearTimeout(timer);

      if (RETRYABLE_STATUSES.has(response.status) && attempt + 1 < attempts) {
        await this.sleepFn(this.retryDelayMs(attempt, response));
        continue;
      }

      if (response.status >= 400) {
        throw await parseApiError(response);
      }
      if (opts.rawResponse) {
        return response as unknown as T;
      }
      if (response.status === 204) {
        return undefined as T;
      }
      try {
        const text = await response.text();
        if (!text) {
          return undefined as T;
        }
        return JSON.parse(text) as T;
      } catch {
        throw new OpenTraceTransportError(`Request ${method} ${path} returned invalid JSON.`);
      }
    }
    throw new OpenTraceTransportError(`Request ${method} ${path} exhausted retries.`);
  }
}

export class HealthClient {
  constructor(private readonly client: OpenTrace) {}

  live(): Promise<HealthLive> {
    return this.client._request<HealthLive>("GET", "/api/v1/health/live");
  }

  ready(): Promise<HealthReady> {
    return this.client._request<HealthReady>("GET", "/api/v1/health/ready");
  }
}

export class AuthClient {
  constructor(private readonly client: OpenTrace) {}

  setupStatus(): Promise<SetupStatus> {
    return this.client._request<SetupStatus>("GET", "/api/v1/setup/status");
  }

  setup(input: SetupRequest): Promise<SessionOut> {
    return this.client._request<SessionOut>("POST", "/api/v1/setup", { json: input });
  }

  login(input: LoginRequest): Promise<SessionOut> {
    return this.client._request<SessionOut>("POST", "/api/v1/auth/login", { json: input });
  }

  logout(): Promise<void> {
    return this.client._request<void>("POST", "/api/v1/auth/logout");
  }

  me(): Promise<SessionOut> {
    return this.client._request<SessionOut>("GET", "/api/v1/auth/me");
  }
}

export class ProjectsClient {
  constructor(private readonly client: OpenTrace) {}

  list(params: { limit?: number; cursor?: string } = {}): Promise<Page<Project>> {
    return this.client._request<Page<Project>>("GET", "/api/v1/projects", {
      params: { limit: params.limit ?? 50, cursor: params.cursor },
    });
  }

  get(projectId: string): Promise<Project> {
    const pid = validateUuid(projectId, "project_id");
    return this.client._request<Project>("GET", `/api/v1/projects/${pid}`);
  }

  create(input: ProjectCreateInput): Promise<Project> {
    const payload: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(input)) {
      if (v !== undefined && v !== null) {
        payload[k] = v;
      }
    }
    return this.client._request<Project>("POST", "/api/v1/projects", { json: payload });
  }

  update(projectId: string, input: ProjectUpdateInput): Promise<Project> {
    const pid = validateUuid(projectId, "project_id");
    const payload: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(input)) {
      if (v !== undefined) {
        payload[k] = v;
      }
    }
    if (Object.keys(payload).length === 0) {
      throw new OpenTraceConfigError("Provide at least one project field to update.");
    }
    return this.client._request<Project>("PATCH", `/api/v1/projects/${pid}`, { json: payload });
  }
}

export class MembersClient {
  constructor(private readonly client: OpenTrace) {}

  list(): Promise<Member[]> {
    return this.client._request<Member[]>("GET", "/api/v1/members");
  }

  create(input: MemberCreateInput): Promise<Member> {
    return this.client._request<Member>("POST", "/api/v1/members", { json: input });
  }

  update(userId: string, input: MemberUpdateInput): Promise<Member> {
    const uid = validateUuid(userId, "user_id");
    return this.client._request<Member>("PATCH", `/api/v1/members/${uid}`, { json: input });
  }
}

export class ApiKeysClient {
  constructor(private readonly client: OpenTrace) {}

  list(): Promise<ApiKey[]> {
    return this.client._request<ApiKey[]>("GET", "/api/v1/api-keys");
  }

  create(input: ApiKeyCreateInput): Promise<ApiKeyCreated> {
    return this.client._request<ApiKeyCreated>("POST", "/api/v1/api-keys", { json: input });
  }

  revoke(keyId: string): Promise<ApiKey> {
    const kid = validateUuid(keyId, "key_id");
    return this.client._request<ApiKey>("POST", `/api/v1/api-keys/${kid}:revoke`);
  }

  rotate(keyId: string): Promise<ApiKeyCreated> {
    const kid = validateUuid(keyId, "key_id");
    return this.client._request<ApiKeyCreated>("POST", `/api/v1/api-keys/${kid}:rotate`);
  }
}

export class ArtifactsClient {
  constructor(private readonly client: OpenTrace) {}

  upload(input: ArtifactUploadInput): Promise<Artifact> {
    const form = new FormData();
    const blob =
      input.data instanceof Blob
        ? input.data
        : new Blob([
            typeof input.data === "string"
              ? input.data
              : new Uint8Array(input.data.buffer, input.data.byteOffset, input.data.byteLength),
          ]);
    form.set("file", blob, input.filename);
    if (input.project_id) {
      form.set("project_id", validateUuid(input.project_id, "project_id"));
    }
    if (input.kind) {
      form.set("kind", input.kind);
    }
    if (input.media_type) {
      form.set("media_type", input.media_type);
    }
    if (input.sensitive !== undefined) {
      form.set("sensitive", input.sensitive ? "true" : "false");
    }
    if (input.expires_at) {
      form.set("expires_at", input.expires_at);
    }
    return this.client._request<Artifact>("POST", "/api/v1/artifacts", { body: form });
  }

  get(artifactId: string): Promise<Artifact> {
    const aid = validateUuid(artifactId, "artifact_id");
    return this.client._request<Artifact>("GET", `/api/v1/artifacts/${aid}`);
  }

  async download(artifactId: string): Promise<Uint8Array> {
    const aid = validateUuid(artifactId, "artifact_id");
    const response = await this.client._request<Response>("GET", `/api/v1/artifacts/${aid}/content`, {
      rawResponse: true,
    });
    const buffer = await response.arrayBuffer();
    return new Uint8Array(buffer);
  }
}
