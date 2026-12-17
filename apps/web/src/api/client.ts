import createClient, { type Middleware } from "openapi-fetch";
import { t } from "../i18n";
import type { components, paths } from "./schema";

export type SetupStatus = components["schemas"]["SetupStatus"];
export type SessionOut = components["schemas"]["SessionOut"];
export type ProjectOut = components["schemas"]["ProjectOut"];
export type ProjectPage = components["schemas"]["Page_ProjectOut_"];
export type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];

export interface ValidationProblem {
  loc: string[];
  msg: string;
}

const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

export class ApiClientError extends Error {
  readonly status: number;
  readonly code: string;
  readonly requestId: string | null;
  readonly problems: ValidationProblem[];

  constructor(
    status: number,
    code: string,
    message: string,
    requestId: string | null = null,
    problems: ValidationProblem[] = [],
  ) {
    super(message);
    this.name = "ApiClientError";
    this.status = status;
    this.code = code;
    this.requestId = requestId;
    this.problems = problems;
  }
}

export function readCookie(name: string): string | null {
  const prefix = `${name}=`;
  for (const part of document.cookie.split(";")) {
    const trimmed = part.trim();
    if (trimmed.startsWith(prefix)) {
      return decodeURIComponent(trimmed.slice(prefix.length));
    }
  }
  return null;
}

const csrfMiddleware: Middleware = {
  async onRequest({ request }) {
    if (UNSAFE_METHODS.has(request.method.toUpperCase())) {
      const csrf = readCookie("ot_csrf");
      if (csrf) {
        request.headers.set("X-CSRF-Token", csrf);
      }
    }
    return request;
  },
};

const resolvedBaseUrl =
  typeof window !== "undefined" && window.location.origin.startsWith("http")
    ? window.location.origin
    : "http://localhost";

export const api = createClient<paths>({
  baseUrl: resolvedBaseUrl,
  credentials: "same-origin",
  fetch: (input: Request) => globalThis.fetch(input),
});
api.use(csrfMiddleware);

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
    const msg = "msg" in item && typeof item.msg === "string" ? item.msg : null;
    if (!msg) continue;
    const loc = "loc" in item && Array.isArray(item.loc) ? item.loc.map((part: unknown) => String(part)) : [];
    problems.push({ loc, msg });
  }
  return problems;
}

function toApiError(status: number, errorBody: unknown): ApiClientError {
  if (errorBody && typeof errorBody === "object" && "error" in errorBody) {
    const err = (errorBody as ErrorEnvelope).error;
    if (err && typeof err.code === "string" && typeof err.message === "string") {
      return new ApiClientError(
        status,
        err.code,
        err.message,
        err.request_id ?? null,
        extractProblems(err.details),
      );
    }
  }
  return new ApiClientError(status, "http_error", t("error.http", { status: String(status) }));
}

export async function getSetupStatus(): Promise<SetupStatus> {
  const { data, error, response } = await api.GET("/api/v1/setup/status");
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function setupOwner(body: components["schemas"]["SetupRequest"]): Promise<SessionOut> {
  const { data, error, response } = await api.POST("/api/v1/setup", { body });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function loginUser(body: components["schemas"]["LoginRequest"]): Promise<SessionOut> {
  const { data, error, response } = await api.POST("/api/v1/auth/login", { body });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function logoutUser(): Promise<void> {
  const { error, response } = await api.POST("/api/v1/auth/logout");
  if (!response.ok || error) throw toApiError(response.status, error);
}

export async function getMe(): Promise<SessionOut> {
  const { data, error, response } = await api.GET("/api/v1/auth/me");
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function listProjects(params?: {
  limit?: number;
  cursor?: string | null;
}): Promise<ProjectPage> {
  const query: { limit?: number; cursor?: string | null } = {};
  if (params?.limit !== undefined) query.limit = params.limit;
  if (params?.cursor) query.cursor = params.cursor;
  const { data, error, response } = await api.GET("/api/v1/projects", { params: { query } });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function createProject(body: components["schemas"]["ProjectCreate"]): Promise<ProjectOut> {
  const { data, error, response } = await api.POST("/api/v1/projects", { body });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}
