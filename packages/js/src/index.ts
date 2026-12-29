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
export {
  formatCliModeBanner,
  listOllamaModels,
  type OllamaEvalCaseResult,
  type OllamaEvalReport,
  type OllamaModelSummary,
  runOllamaEvaluation,
} from "./launcher/cli-mode.js";
export {
  DEFAULT_API_HOST,
  DEFAULT_API_PORT,
  DEFAULT_OLLAMA_URL,
  DEFAULT_PG_PORT,
  DEFAULT_REDIS_PORT,
  getPlatformPaths,
  loadOrCreatePlatformConfig,
  type PlatformConfig,
  type PlatformPaths,
  type PlatformState,
  readPlatformState,
  resolveHomeDir,
} from "./launcher/config.js";
export {
  type DoctorCheck,
  type DoctorReport,
  formatDoctorReport,
  runDoctor,
} from "./launcher/doctor.js";
export {
  buildReleaseAssetUrl,
  detectBundledAssets,
  ensureRuntimeAssets,
  findBundledWebDist,
  findBundledWheelsDir,
  type RuntimeAssets,
  sha256Bytes,
  verifySha256,
} from "./launcher/runtime.js";
export {
  type LauncherChoice,
  renderNonInteractiveGuide,
  renderWelcomeScreen,
} from "./launcher/tui.js";
export type * from "./types.js";
