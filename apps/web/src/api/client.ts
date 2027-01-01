import createClient, { type Middleware } from "openapi-fetch";
import { t } from "../i18n";
import type { components, paths } from "./schema";

export type SetupStatus = components["schemas"]["SetupStatus"];
export type SessionOut = components["schemas"]["SessionOut"];
export type ProjectOut = components["schemas"]["ProjectOut"];
export type ProjectPage = components["schemas"]["Page_ProjectOut_"];
export type ProjectUpdate = components["schemas"]["ProjectUpdate"];
export type MemberOut = components["schemas"]["MemberOut"];
export type MemberCreate = components["schemas"]["MemberCreate"];
export type MemberUpdate = components["schemas"]["MemberUpdate"];
export type ApiKeyOut = components["schemas"]["ApiKeyOut"];
export type ApiKeyCreated = components["schemas"]["ApiKeyCreated"];
export type ApiKeyCreate = components["schemas"]["ApiKeyCreate"];
export type ErrorEnvelope = components["schemas"]["ErrorEnvelope"];

export interface HealthReady {
  status: string;
  checks?: Record<string, string>;
}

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

export async function updateProject(projectId: string, body: ProjectUpdate): Promise<ProjectOut> {
  const { data, error, response } = await api.PATCH("/api/v1/projects/{project_id}", {
    params: { path: { project_id: projectId } },
    body,
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function listMembers(): Promise<MemberOut[]> {
  const { data, error, response } = await api.GET("/api/v1/members");
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function createMember(body: MemberCreate): Promise<MemberOut> {
  const { data, error, response } = await api.POST("/api/v1/members", { body });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function updateMember(userId: string, body: MemberUpdate): Promise<MemberOut> {
  const { data, error, response } = await api.PATCH("/api/v1/members/{user_id}", {
    params: { path: { user_id: userId } },
    body,
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function listApiKeys(): Promise<ApiKeyOut[]> {
  const { data, error, response } = await api.GET("/api/v1/api-keys");
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function createApiKey(body: ApiKeyCreate): Promise<ApiKeyCreated> {
  const { data, error, response } = await api.POST("/api/v1/api-keys", { body });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function revokeApiKey(keyId: string): Promise<ApiKeyOut> {
  const { data, error, response } = await api.POST("/api/v1/api-keys/{key_id}:revoke", {
    params: { path: { key_id: keyId } },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function rotateApiKey(keyId: string): Promise<ApiKeyCreated> {
  const { data, error, response } = await api.POST("/api/v1/api-keys/{key_id}:rotate", {
    params: { path: { key_id: keyId } },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function getHealthReady(): Promise<HealthReady> {
  const { data, error, response } = await api.GET("/api/v1/health/ready");
  if (error || !data) throw toApiError(response.status, error);
  return data as HealthReady;
}

export type EvaluatorOut = components["schemas"]["EvaluatorOut"];
export type OllamaDiscoveryOut = components["schemas"]["OllamaDiscoveryOut"];
export type EvalModelOut = components["schemas"]["EvalModelOut"];
export type EvalModelCreate = components["schemas"]["EvalModelCreate"];
export type EvalDatasetOut = components["schemas"]["EvalDatasetOut"];
export type EvalDatasetDetailOut = components["schemas"]["EvalDatasetDetailOut"];
export type EvalDatasetCreate = components["schemas"]["EvalDatasetCreate"];
export type EvalRunSummaryOut = components["schemas"]["EvalRunSummaryOut"];
export type EvalRunDetailOut = components["schemas"]["EvalRunDetailOut"];
export type EvalRunCreate = components["schemas"]["EvalRunCreate"];
export type ComparisonOut = components["schemas"]["ComparisonOut"];

export async function listEvaluators(): Promise<EvaluatorOut[]> {
  const { data, error, response } = await api.GET("/api/v1/evaluators");
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function discoverOllamaModels(endpointUrl?: string): Promise<OllamaDiscoveryOut> {
  const { data, error, response } = await api.GET("/api/v1/ollama/models", {
    params: { query: endpointUrl ? { endpoint_url: endpointUrl } : {} },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function listEvalModels(projectId: string): Promise<EvalModelOut[]> {
  const { data, error, response } = await api.GET("/api/v1/projects/{project_id}/studio/models", {
    params: { path: { project_id: projectId } },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function createEvalModel(projectId: string, body: EvalModelCreate): Promise<EvalModelOut> {
  const { data, error, response } = await api.POST("/api/v1/projects/{project_id}/studio/models", {
    params: { path: { project_id: projectId } },
    body,
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function deleteEvalModel(projectId: string, modelId: string): Promise<void> {
  const { error, response } = await api.DELETE("/api/v1/projects/{project_id}/studio/models/{model_id}", {
    params: { path: { project_id: projectId, model_id: modelId } },
  });
  if (!response.ok || error) throw toApiError(response.status, error);
}

export async function listDatasets(projectId: string): Promise<EvalDatasetOut[]> {
  const { data, error, response } = await api.GET("/api/v1/projects/{project_id}/studio/datasets", {
    params: { path: { project_id: projectId } },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function createDataset(
  projectId: string,
  body: EvalDatasetCreate,
): Promise<EvalDatasetDetailOut> {
  const { data, error, response } = await api.POST("/api/v1/projects/{project_id}/studio/datasets", {
    params: { path: { project_id: projectId } },
    body,
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function deleteDataset(projectId: string, datasetId: string): Promise<void> {
  const { error, response } = await api.DELETE("/api/v1/projects/{project_id}/studio/datasets/{dataset_id}", {
    params: { path: { project_id: projectId, dataset_id: datasetId } },
  });
  if (!response.ok || error) throw toApiError(response.status, error);
}

export async function listRuns(projectId: string): Promise<EvalRunSummaryOut[]> {
  const { data, error, response } = await api.GET("/api/v1/projects/{project_id}/runs", {
    params: { path: { project_id: projectId } },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function getRun(projectId: string, runId: string): Promise<EvalRunDetailOut> {
  const { data, error, response } = await api.GET("/api/v1/projects/{project_id}/runs/{run_id}", {
    params: { path: { project_id: projectId, run_id: runId } },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function createRun(projectId: string, body: EvalRunCreate): Promise<EvalRunDetailOut> {
  const { data, error, response } = await api.POST("/api/v1/projects/{project_id}/runs", {
    params: { path: { project_id: projectId } },
    body,
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}

export async function compareRuns(
  projectId: string,
  baselineRunId: string,
  candidateRunId: string,
): Promise<ComparisonOut> {
  const { data, error, response } = await api.GET("/api/v1/projects/{project_id}/comparisons", {
    params: {
      path: { project_id: projectId },
      query: { baseline_run_id: baselineRunId, candidate_run_id: candidateRunId },
    },
  });
  if (error || !data) throw toApiError(response.status, error);
  return data;
}
