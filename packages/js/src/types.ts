/** Public TypeScript contracts matching the OpenTrace API schema and evaluation domain. */

export type ViolationMode = "drop" | "reject";
export type MemberRole = "owner" | "admin" | "member" | "viewer";
export type ApiKeyScope = "read" | "write" | "ingest" | "admin";
export type ArtifactKind =
  | "observation_content"
  | "run_export"
  | "dataset_export"
  | "dataset_upload"
  | "judge_evidence";

export interface HealthLive {
  status: string;
}

export interface HealthReady {
  status: string;
  checks: Record<string, string>;
}

export interface SetupStatus {
  setup_required: boolean;
  setup_enabled: boolean;
}

export interface SetupRequest {
  bootstrap_token: string;
  email: string;
  password: string;
  display_name?: string | null;
  workspace_name?: string;
}

export interface LoginRequest {
  email: string;
  password: string;
}

export interface UserOut {
  id: string;
  email: string;
  display_name: string | null;
}

export interface WorkspaceOut {
  id: string;
  name: string;
  slug: string;
}

export interface SessionOut {
  user: UserOut | null;
  workspace: WorkspaceOut;
  role: string;
  scopes: string[];
  api_key_id?: string | null;
}

export interface Project {
  id: string;
  workspace_id: string;
  name: string;
  slug: string;
  description: string | null;
  content_capture_enabled: boolean;
  content_capture_violation: ViolationMode;
  remote_judges_allowed: boolean;
  min_slice_sample_count: number;
  observation_retention_days: number | null;
  content_retention_days: number | null;
  evaluation_output_retention_days: number | null;
  created_at: string;
  updated_at: string;
}

export interface ProjectCreateInput {
  name: string;
  slug?: string | null;
  description?: string | null;
  content_capture_enabled?: boolean | null;
  content_capture_violation?: ViolationMode;
  remote_judges_allowed?: boolean | null;
  min_slice_sample_count?: number;
  observation_retention_days?: number | null;
  content_retention_days?: number | null;
  evaluation_output_retention_days?: number | null;
}

export interface ProjectUpdateInput {
  name?: string;
  description?: string | null;
  content_capture_enabled?: boolean;
  content_capture_violation?: ViolationMode;
  remote_judges_allowed?: boolean;
  min_slice_sample_count?: number;
  observation_retention_days?: number | null;
  content_retention_days?: number | null;
  evaluation_output_retention_days?: number | null;
}

export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

export interface Member {
  user_id: string;
  email: string;
  display_name: string | null;
  role: MemberRole | string;
  is_active: boolean;
}

export interface MemberCreateInput {
  email: string;
  password: string;
  display_name?: string | null;
  role?: MemberRole;
}

export interface MemberUpdateInput {
  role?: MemberRole;
  is_active?: boolean;
}

export interface ApiKey {
  id: string;
  name: string;
  key_prefix: string;
  scopes: string[];
  project_id: string | null;
  created_at: string;
  last_used_at: string | null;
  expires_at: string | null;
  revoked_at: string | null;
  rotated_from_id: string | null;
}

export interface ApiKeyCreated extends ApiKey {
  key: string;
}

export interface ApiKeyCreateInput {
  name: string;
  scopes: ApiKeyScope[];
  project_id?: string | null;
  expires_at?: string | null;
}

export interface Artifact {
  id: string;
  workspace_id: string;
  project_id: string | null;
  kind: ArtifactKind;
  media_type: string;
  byte_size: number;
  sha256: string;
  sensitive: boolean;
  created_at: string;
  expires_at: string | null;
  download_url: string;
}

export interface ArtifactUploadInput {
  data: Uint8Array | Blob | string;
  filename: string;
  project_id?: string | null;
  kind?: ArtifactKind;
  media_type?: string | null;
  sensitive?: boolean;
  expires_at?: string | null;
}

export type ChatRole = "system" | "user" | "assistant" | "tool";
export type PromptRole = "system" | "user" | "assistant";
export type PrimitiveVar = string | number | boolean;

export interface ChatMessage {
  role: ChatRole;
  content: string;
  name?: string | null;
}

export interface PromptMessage {
  role: PromptRole;
  content: string;
}

export interface PromptTemplate {
  messages: PromptMessage[];
  variables?: Record<string, PrimitiveVar>;
}

export interface CaseInput {
  messages: ChatMessage[];
  variables?: Record<string, PrimitiveVar>;
  output_schema?: Record<string, unknown> | null;
}

export interface CanonicalCase {
  case_id: string;
  input: CaseInput;
  expected_behavior: string;
  language: string;
  category: string;
  tags?: string[];
  reference_output?: Record<string, unknown> | unknown[] | string | null;
  metadata?: Record<string, unknown>;
}

export interface GenerationResponse {
  status: "succeeded" | "failed";
  output_text?: string | null;
  finish_reason?: string;
  latency_ms?: number | null;
  error_type?: string | null;
  error_message_redacted?: string | null;
}

export type ResultFamily = "deterministic" | "heuristic" | "judge" | "human";
export type MetricDirection = "higher_is_better" | "lower_is_better" | "informational";
export type AggregationMethod = "rate" | "mean" | "median" | "p95" | "sum" | "macro_language";
export type EvaluationStatus = "scored" | "uncertain" | "error" | "not_applicable";

export interface MetricScale {
  kind: "unit_interval" | "boolean" | "bounded" | "unbounded" | "categorical";
  min_value?: number | null;
  max_value?: number | null;
  labels?: string[];
}

export interface MetricDefinition {
  key: string;
  name: string;
  direction: MetricDirection;
  scale: MetricScale;
  aggregation: AggregationMethod;
  family: ResultFamily;
  evaluator_version?: string | null;
  eligibility?: string;
  description?: string;
}

export interface ValidationIssue {
  loc: string[];
  message: string;
  code: string;
}

export interface ValidationResult {
  ok: boolean;
  issues: ValidationIssue[];
}

export interface EvaluationResult {
  metric_key: string;
  family: ResultFamily;
  status: EvaluationStatus;
  score_numeric?: number | null;
  score_label?: string | null;
  scale?: MetricScale | null;
  direction?: MetricDirection | null;
  explanation?: string;
  evidence?: Record<string, unknown>;
  confidence?: number | null;
  raw_output?: Record<string, unknown> | string | null;
  error_type?: string | null;
  error_message_redacted?: string | null;
}

export interface Evaluator {
  readonly name: string;
  readonly version: string;
  readonly family: ResultFamily;
  readonly metricDefinitions: readonly MetricDefinition[];
  validateConfig(config: Record<string, unknown>): ValidationResult;
  evaluate(
    caseItem: CanonicalCase,
    output: GenerationResponse,
    config: Record<string, unknown>,
  ): EvaluationResult[];
}
