/** Public entry point for the `opentrace` npm package. */

export {
  ApiKeysClient,
  ArtifactsClient,
  AuthClient,
  DEFAULT_BASE_URL,
  HealthClient,
  MembersClient,
  OpenTrace,
  type OpenTraceClientOptions,
  ProjectsClient,
  validateBaseUrl,
} from "./client.js";
export {
  bytesHash,
  canonicalJson,
  caseContentHash,
  checkCleanText,
  contentHash,
  datasetContentHash,
  extractVariables,
  HASH_PREFIX,
  MAX_ERROR_LOC_CHARS,
  MAX_ERROR_LOC_PARTS,
  MAX_ERROR_MESSAGE_BYTES,
  PromptRenderError,
  redactSecrets,
  redactUrlUserinfo,
  renderMessages,
  renderPrompt,
  sanitizeErrorMessage,
} from "./core.js";
export {
  OpenTraceApiError,
  OpenTraceConfigError,
  OpenTraceError,
  OpenTraceTransportError,
  type ValidationProblem,
} from "./errors.js";
export {
  ContainsEvaluator,
  EvaluatorContractViolation,
  EvaluatorError,
  type EvaluatorInfo,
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
} from "./evaluators.js";
export type * from "./types.js";
