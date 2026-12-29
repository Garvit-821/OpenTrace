/** Structured SDK errors never exposing raw secrets or credentials. */

export interface ValidationProblem {
  loc: string[];
  msg: string;
  type?: string;
}

/** Base error for all OpenTrace SDK failures. */
export class OpenTraceError extends Error {
  readonly code: string;

  constructor(message: string, code = "opentrace_error") {
    super(message);
    this.name = "OpenTraceError";
    this.code = code;
  }
}

/** Raised when SDK or CLI configuration (URL, API key, UUID, file path) is invalid. */
export class OpenTraceConfigError extends OpenTraceError {
  constructor(message: string) {
    super(message, "config_error");
    this.name = "OpenTraceConfigError";
  }
}

/** Raised on network, timeout, or invalid JSON response failures talking to OpenTrace. */
export class OpenTraceTransportError extends OpenTraceError {
  constructor(message: string) {
    super(message, "transport_error");
    this.name = "OpenTraceTransportError";
  }
}

/** Structured error returned by OpenTrace HTTP API ErrorEnvelope responses. */
export class OpenTraceApiError extends OpenTraceError {
  readonly statusCode: number;
  readonly apiMessage: string;
  readonly details: Record<string, unknown>;
  readonly requestId: string | null;
  readonly problems: ValidationProblem[];

  constructor(params: {
    statusCode: number;
    code: string;
    message: string;
    details?: Record<string, unknown>;
    requestId?: string | null;
    problems?: ValidationProblem[];
  }) {
    const suffix = params.requestId ? ` (request_id=${params.requestId})` : "";
    super(`[${params.statusCode}] ${params.code}: ${params.message}${suffix}`, params.code);
    this.name = "OpenTraceApiError";
    this.statusCode = params.statusCode;
    this.apiMessage = params.message;
    this.details = params.details ?? {};
    this.requestId = params.requestId ?? null;
    this.problems = params.problems ?? [];
  }
}
