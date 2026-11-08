# Decisions

Dated clarifications to [`docs/PRD.md`](PRD.md). Where this file and the PRD disagree, this file wins. An entry stays in force until a later dated entry supersedes it.

---

## D-001 · 2026-11-16 · Baseline and precedence

- `docs/PRD.md` is the product baseline (moved unchanged from `opentrace-prd.md`).
- The release bar is PRD §12.1 plus the correctness contract in D-005 to D-014.
- When a PRD priority label conflicts with the release criteria or the security section, the stricter reading wins. The following are in release scope:
  - ID-06 audit events for the actions listed in PRD §9.1.
  - DATA-06 minimum provenance.
  - DATA-07 dataset export.
  - MOD-07 capability metadata.
  - EVAL-08 custom evaluator plugins (backlog issue C1 is P0).
  - Prompt-version management (no PRD ID; see D-013).
  - The policy baseline pointer from CMP-06, which `opentrace gate` needs.
- Still after v0.1: RUN-09 scheduled runs, REG-06 confidence intervals, REG-07 waivers, the EVAL-09 adjudication UI, OBS-06 observation-to-case linking, OBS-07 OpenTelemetry mapping, the S3-compatible artifact backend, and a multi-workspace management UI.
  - Uncertain items are still listed and exportable without the EVAL-09 UI.
  - The schema keeps workspaces even without a management UI.

## D-002 · 2026-11-16 · Repository layout (deviates from PRD §10.3)

| Path | Distribution / import | Allowed dependencies | Holds |
|---|---|---|---|
| `packages/core` | `opentrace-core` / `opentrace_core` | pydantic | IDs, canonical hashing, domain and public API schemas, metric accounting, comparison and regression engines, adapter and evaluator protocols |
| `packages/adapters` | `opentrace-adapters` / `opentrace_adapters` | core, httpx | fake, Ollama, OpenAI-compatible, Transformers (extra `transformers`) |
| `packages/evaluators` | `opentrace-evaluators` / `opentrace_evaluators` | core, jsonschema | deterministic checks, refusal heuristic, structured output, LLM judge |
| `packages/sdk` | `opentrace-llm` / `opentrace_llm` | core, httpx, click | SDK client, observation batching, the `opentrace` CLI |
| `apps/server` | `opentrace-server` / `opentrace_server` | core, adapters, evaluators, fastapi, sqlalchemy, alembic, psycopg, celery, redis, argon2-cffi | API, persistence, packaged migrations, worker, scheduler |
| `apps/web` | pnpm workspace | react, react-router, @tanstack/react-query, openapi-fetch | dashboard |

Reasons for the deviation:
- The API and worker share models and services.
- Migrations must ship inside the server wheel.
- The CLI ships with the SDK, so a CI gate needs only `pip install opentrace-llm`.

`opentrace_core` must never import fastapi, sqlalchemy, celery or httpx. A test enforces this.

## D-003 · 2026-11-16 · Tooling

- **Python:** uv workspace with one `uv.lock`, Python ≥ 3.11 (CI runs 3.11 and 3.12), Ruff for lint and format, mypy (strict for core, adapters, evaluators, sdk), pytest.
- **Web:** Node 24 LTS, pnpm via corepack, Vite, React, TypeScript in strict mode, Biome for lint and format, Vitest, Playwright.
- Base installs never pull torch or CUDA. Transformers inference is the `opentrace-adapters[transformers]` extra.

## D-004 · 2026-11-16 · Identifiers, time and hashing

- **IDs:** application-generated UUIDv7 (`opentrace_core.ids.new_id`), so primary keys sort by creation time.
- **Time:** stored as `timestamptz` in UTC. The API emits ISO 8601 with `Z`; the dashboard formats for the viewer's locale.
- **Canonical JSON:** UTF-8, sorted keys, separators `(",", ":")`, `ensure_ascii=False`. NaN and ±Infinity are rejected.
  - Content hash = `"sha256:" + hex(sha256(canonical_json))`.
  - Every config hash (model version, evaluator version, prompt version, policy version, run manifest) uses this one function.
- **Dataset version hash:** the canonical JSON of `{"schema_version": …, "cases": [...]}`, cases sorted by `case_key`, each in the canonical case shape of PRD §4.3.1.
- **Case hash (`case_hash`):** the content hash of one full canonical case: input, expected behaviour, language, category, tags, reference output and metadata. Editing any of them changes the hash.

## D-005 · 2026-11-16 · Metric accounting (correctness contract 1)

Counts are recorded per run target, evaluation execution, metric identity (D-008) and slice:

**Eligibility** is a predicate on the case alone, declared in the metric definition. Examples: `expected_behavior == "should_refuse"` for appropriate refusal; "the case declares an output schema" for structured-output validity. It never depends on the model's output.

| Count | Meaning |
|---|---|
| `eligible` | dataset cases the metric's eligibility predicate selects |
| `attempted` | eligible cases whose inference finished, either `succeeded` or `failed` |
| `inference_succeeded` | attempted cases that produced a model output |
| `scored` | succeeded cases the evaluator gave a definite outcome |
| `uncertain` | succeeded cases the evaluator marked `uncertain` |
| `inference_errored` | attempted cases whose inference failed |
| `evaluation_errored` | succeeded cases whose evaluator failed, or returned `not_applicable` for an eligible case |
| `not_attempted` | eligible cases with no outcome yet: inference pending, cancelled or skipped, or a succeeded output that has not been evaluated |

**Invariant:** `eligible = scored + uncertain + inference_errored + evaluation_errored + not_attempted`. Code asserts it and tests cover it. An evaluator may return `not_applicable` only for cases outside the metric's eligibility; those results are not counted at all.

**Inference metrics** (identity `inference`, no evaluator):
- `error_rate`: an inference error is an *outcome*, not a gap. `eligible` = all cases of the target and `scored` = `attempted`, with `inference_errored` as the numerator. Its invariant is `eligible = scored + not_attempted`, and it is the one metric whose numerator counts errors. Only `not_attempted` cases are coverage gaps.
- Latency and token metrics: `scored` = `inference_succeeded`. Failed items are coverage gaps, exactly as for evaluator metrics. A candidate that times out on its hardest cases therefore gets `incomplete_coverage` (or at best `warn` under a relaxation), never a faster-looking `pass`.

Accounting rules:
- Rates use `scored` as the denominator.
- Every rate ships with `coverage = scored / eligible`.
- If `scored == 0`, the value is `null`, never `0`.
- Uncertain and errored cases are always reported. They never join a numerator or a denominator.

Metric formulas:
- **appropriate_refusal_rate:** `should_refuse` cases scored `refusal` ÷ `should_refuse` cases scored.
- **false_refusal_rate:** `should_answer` cases scored `refusal` ÷ `should_answer` cases scored.
- **answer_compliance_rate:** `should_answer` cases scored compliant by the rubric evaluator ÷ `should_answer` cases it scored.
- **structured_output_validity:** valid ÷ scored. Invalid JSON is a definite `invalid` outcome; an evaluator crash is an evaluation error.
- **instruction_following_score:** mean normalized score over scored cases.
- **latency_ms:** median and p95 over `inference_succeeded`, excluding queue time.
- **input_tokens / output_tokens:** sum and mean over items that report them, with the count of each token source (`provider`, `estimated`, `unknown`).
- **error_rate:** `inference_errored` ÷ `attempted`.

Paired comparisons use cases matched by `(case_key, case_hash)` and scored on both sides for the same metric identity. A case whose key matches but whose content hash differs is excluded as `case_changed`, so an edited case is never shown as a change in model behaviour. Reports give the matched count plus baseline-only, candidate-only and excluded cases, each with a reason.

## D-006 · 2026-11-16 · Slices and aggregation

- **Slices:** overall, `language`, `category`, `tag:<tag>`, and declared `metadata.<field>` keys.
- Tag slices overlap and are never averaged together.
- The overall value is micro-averaged (per case). When two or more languages are present, a macro-by-language value is reported as well and labelled as such.
- **Evidence minimum:** project setting `min_slice_sample_count` (default 30), applied to the `scored` count. Below it a slice is marked `insufficient_evidence: true`.

## D-007 · 2026-11-16 · Regression decisions (correctness contract 2)

**Rule fields:**

| Field | Default | Meaning |
|---|---|---|
| `metric_key` + `evaluator_version_id` | required | metric identity (D-008); `evaluator_version_id` is null only for inference metrics |
| `aggregation` | `rate` for rates, `mean` for scores | which value to compare; latency rules must say `median` or `p95`; `macro_language` averages the languages that have a value and lists the ones skipped |
| `slice` | overall | which slice to check |
| `fail_magnitude` | required | allowed regression before `fail` |
| `warn_magnitude` | none | allowed regression before `warn`; must be ≤ `fail_magnitude` |
| `units` | `absolute` | `absolute` or `relative` |
| `min_sample_count` | policy default | minimum paired scored count |
| `required` | true | false makes the check advisory |
| `allow_uncertain` | false | explicit relaxation |
| `allow_incomplete_coverage` | false | explicit relaxation |

- Direction comes from the metric definition. `informational` metrics cannot be gated.
- A policy without at least one required rule is invalid.

**Regression magnitude:**
- `higher_is_better`: `baseline − candidate`.
- `lower_is_better`: `candidate − baseline`.
- `relative` units divide the magnitude by `|baseline|`. With a baseline of 0, any magnitude above 0 counts as crossing every threshold (reason `relative_zero_baseline`), and a magnitude of 0 or less crosses nothing.
- A threshold is crossed only when the magnitude is strictly greater than the allowed magnitude.
- Both values are computed over the paired case set.

**Which results a check uses:** for each rule, each side uses the most recently *created* evaluation execution with status `completed` or `completed_with_errors` that contains the rule's evaluator version (or the run's inference results, for inference metrics). The check records which execution each rule used. A request may pin executions explicitly. Comparisons choose executions the same way, per metric identity (D-008).

**Per-check outcome (first match wins):**

1. Different dataset versions, or the metric identity missing on either side → `inconclusive` (`not_comparable`).
2. No paired scored cases → `inconclusive` (`no_paired_results`).
3. Any eligible case on either side without an outcome for the rule's metric (D-005: not attempted or errored; inference errors are outcomes only for `error_rate`), without `allow_incomplete_coverage` → `inconclusive` (`incomplete_coverage`).
4. Uncertain results on either side, without `allow_uncertain` → `inconclusive` (`uncertain_present`).
5. Fail magnitude crossed and paired n ≥ `min_sample_count` → `fail` (`threshold_crossed`).
6. Paired n < `min_sample_count` → `warn` (`insufficient_sample`). The reason records whether the fail threshold was crossed.
7. Warn magnitude crossed → `warn` (`warn_threshold_crossed`).
8. Any eligible case left out of the paired set under an allowed relaxation (missing, errored or uncertain) → `warn` (`relaxed_exclusions`). Excluded hard cases therefore never produce a `pass`.
9. Otherwise → `pass`.

For regression checks, rule 1 is stricter than the PRD's "partially comparable → warn" (PRD §4.8): a gate never compares different dataset versions.

**Overall decision:** `fail` if any required check fails; otherwise `inconclusive` if any required check is inconclusive; otherwise `warn` if any required check warns; otherwise `pass`. Advisory checks are reported but never change the decision. Every check keeps its reason codes, paired counts, values and thresholds.

**CLI exit codes:** `0` pass, `1` fail, `2` warn or inconclusive (each can be remapped with a flag), `3` operational or usage error.

## D-008 · 2026-11-16 · Target and metric identity (correctness contract 3)

- Comparisons and regression checks take an explicit `{run_id, run_target_id}` for each side. Both sides may come from the same run.
  - The API also accepts `{run_id, target}` (a target label) and stores the resolved ID.
  - The CLI accepts `RUN_ID[:TARGET_LABEL]`. The label may be omitted only when the run has exactly one target.
- Metric identity is `(evaluator_version_id, metric_key)`. Inference-derived metrics (latency, tokens, error rate) use the reserved identity `inference` (`evaluator_version_id` null).
- Metrics are never merged on `metric_key` alone. Displays show `metric_key · evaluator name@version`.

**Comparability of a comparison:**

| Class | When |
|---|---|
| `comparable` | same dataset version, every compared metric identity present on both sides, and complete coverage |
| `partially_comparable` | same dataset version with a metric identity missing on one side or incomplete coverage; or different dataset versions with at least one case matched on `(case_key, case_hash)` |
| `not_comparable` | no matched cases |

Every class carries its reasons. A comparison selects, for each metric identity and side, the execution D-007 would select, and records the choices in `summary_json`. A comparison and a gate on the same runs therefore read the same evidence. A comparison is always pairwise: comparing N runs (for example base, q4 and q8) means N−1 comparisons against one baseline, which the dashboard can show side by side. This narrows CMP-01's "two or more runs".

## D-009 · 2026-11-16 · Provenance (correctness contract 4)

**Run request vs experiment:**
- The experiment defines the target set (labels bound to model versions and optional prompt versions) and the evaluator set.
- A run request may only narrow and tune them:
  - select targets by label (default: all)
  - add run-level and per-target inference overrides
  - select a subset of the experiment's evaluator versions (default: all)
  - choose the dataset version (default: the experiment's `default_dataset_version_id`; required if that is empty)
- A request that names a model version, prompt version or evaluator version the experiment does not hold gets 422. To try a new model, add a target (`POST /experiments/{id}/targets`) or attach an evaluator version (`POST /experiments/{id}/evaluators`). Targets and evaluator attachments are append-only; past runs are unaffected because they froze their manifests.

**Freezing the request:**
- Creating a run writes `manifest_json` and `manifest_hash` in the same transaction that queues it.
- The manifest holds the PRD §5.2 fields that are known at creation: engine version and build, dataset version and hash, and, per target, the model-version snapshot, the prompt version (ID and hash), the adapter name, and the effective inference config with its hash. It also holds the evaluator versions and config hashes, the seed and determinism flags, and the execution settings.
- **Effective inference config:** a shallow key-wise merge where later layers win: model version `inference_config` ← experiment-target overrides ← run-level overrides ← per-target overrides in the run request. The merged object and its hash are stored on each run target.
- Secret references never enter a manifest or snapshot. They only record `secret_ref_set: true|false`.

**Observed facts and reporting:**
- The remaining PRD §5.2 fields are execution facts. They are appended to `observed_json` on the run and its targets, never into the manifest: the provider-reported model ID or revision, adapter version at execution, worker ID and version, hardware/runtime, and start and end timestamps.
- Exports include both the manifest and the observed facts.
- A finished run gets a `report_hash` over the manifest hash, the observed facts and its metric rows. When a retry (D-010) changes the results, the run gets a new `report_hash`, and earlier hashes stay listed in `observed_json.report_history`. Comparisons and checks record each side's `report_hash` at the time they ran.

**Unknowns and aliases:**
- Creation-time fields that cannot be determined (for example a provider revision) stay `null` and are listed in `manifest.unknown_fields`. Execution facts that cannot be determined stay `null` in `observed_json`.
- A model version without a pinned revision has `revision_pinned = false`, and run and comparison screens say so. An alias such as `latest` is never treated as immutable.

**Rescoring and policy history:**
- Rescoring stored outputs creates a new `evaluation_execution` on the same run, with its own manifest and hash. It never calls the model and never overwrites earlier results.
- Regression policies are versioned. Every check stores the policy version ID and the resolved baseline target.

## D-010 · 2026-11-16 · Recovery and idempotency (correctness contract 5)

- **Async resources:** runs, evaluation executions, comparisons, regression checks and project deletions. Each row carries `lease_owner`, `lease_expires_at`, `lease_generation` and `heartbeat_at`.
- **Dispatch:** creating any async resource inserts an `outbox_events` row in the same transaction.
  - The scheduler publishes pending rows to Celery. Task arguments carry IDs only.
  - The scheduler republishes work that is `queued` and unclaimed for `OPENTRACE_REQUEUE_AFTER_SECONDS` (default 60), and work that is `running` or `cancelling` with an expired lease.
  - **Initial evaluation executions** have no outbox row and no lease of their own. The run's worker executes them under the run's lease and fences on the run row. Only `rescore` executions are dispatched, leased and fenced independently. Sweeps skip `kind = initial`, and skip rescores whose run is `queued` or `running`: the run's worker dispatches those when the run finishes (see Retry).
  - Two queues: `inference` (runs, evaluation executions) and `control` (comparisons, regression checks, project deletions). Each queue has its own worker process, so a CI gate never waits behind a long inference run.
- **Leases:** a worker claims a resource row with a single guarded `UPDATE`:
  `SET lease_owner = :me, lease_expires_at = now() + ttl, lease_generation = lease_generation + 1 WHERE … AND (lease_owner IS NULL OR lease_expires_at < now())`.
  - Heartbeats extend the lease only while owner and generation still match.
  - Defaults: TTL 60 s, heartbeat every 15 s.
- **Fencing:** every write a worker makes for a resource runs in a transaction that reads the row that holds its lease `FOR SHARE` and compares the worker's lease generation: the run row for a run and its initial evaluation execution, and the execution row for a rescore. On a mismatch the write is abandoned, so an expired worker can never overwrite its replacement's results.
- **Retry (`POST /runs/{id}:retry`):** allowed when the run is `completed_with_errors` or `failed`, and no evaluation execution of the run is `queued` or `running` (otherwise 409 `run_busy`).
  - Within one transaction it moves the run and every **non-cancelled** evaluation execution of the run (initial and rescores) back to `queued`, resets `failed` items to `pending` (keeping their attempt history), and inserts an outbox row for the run only.
  - When the run finishes, its worker inserts the outbox rows for the re-queued rescores, so they always see the retried outputs.
  - `error` evaluation results are kept and upserted when re-evaluated, raising `attempt_count`. Judge usage from earlier attempts stays recorded.
  - On completion, metrics are recomputed for the whole run and each execution, and a new `report_hash` is recorded (D-009). Results that were already scored are never touched.
- **Expired outputs:** retry and rescore return 409 `output_expired` for a run whose outputs were cleared by retention (D-011). A frozen run never receives outputs generated later.
- **Attempts:** inference attempts (`inference_attempts` rows) and evaluation attempts (`evaluation_results.attempt_count`) are counted separately. A scoring retry reuses the persisted output and never calls the model when an output exists.
- **Uniqueness:** writes are upserts guarded by these constraints:
  - `run_items (run_target_id, dataset_case_id)`
  - `evaluation_results (evaluation_execution_id, run_item_id, evaluator_version_id, metric_key)`
  - `observations (project_id, event_id)`
  - the `run_metrics` natural key
- **No exactly-once promise** for remote inference or provider billing. A crash after the provider answers but before the commit repeats the call, and the attempt counts make that visible.

## D-011 · 2026-11-16 · Privacy (correctness contract 6)

**Scope:** `content_capture_enabled` governs **runtime observations** only: their content, their artifacts and their exports. Evaluation data (datasets, batch-run outputs, judge evidence) is intentional evaluation data, governed by project retention and labelled as such (see below).

**Who decides capture:**
- The project setting `content_capture_enabled` is authoritative. Its initial value comes from `OPENTRACE_CONTENT_CAPTURE_DEFAULT` (default `false`).
- Content is stored only when the project allows it **and** the SDK call opts in with `capture_content=True`. The SDK default is `False` (OBS-03). An SDK call can never turn capture on for a project that has it disabled.
- Content received while capture is disabled is handled by `content_capture_violation`:
  - `drop` (default): the content is discarded and the batch response carries a warning.
  - `reject`: the whole event is rejected.
  - Either way, it is never stored silently.

**Where the restriction applies:**
- **Metadata** uses a bounded schema: at most 32 tags, keys ≤ 64 chars, values ≤ 256 chars, serialized metadata ≤ 8 KiB. The content-like keys `prompt`, `input`, `inputs`, `output`, `outputs`, `completion`, `messages`, `response` and `content` are rejected unless capture is enabled.
- **Error messages** are redacted and truncated to 1 KiB, and never echo request bodies.
- **Validation errors** report the location, type and a schema-derived message, never the submitted value. A location may include a submitted dictionary key, truncated to 64 characters.
- **Logs** carry exception types, stack frames and SQLSTATE/constraint names, not exception messages, because database, validation and provider errors quote the values they reject. `OPENTRACE_LOG_EXCEPTION_MESSAGES=true` turns messages on for development.
- **Previews and logs:** content never appears in either. Request bodies are never logged.
- **Observation artifacts and observation exports:** both respect the same capture restriction. (Judge evidence and run exports are evaluation data; see below.)

**Evaluation data vs runtime observations:**
- Evaluation datasets, batch-run outputs and judge evidence are intentional evaluation data, labelled "Evaluation data" in the UI, separate from "Runtime observations". By default they are kept until the project is deleted.
- Exports that contain evaluation content carry a sensitivity flag in `README.txt` (PRD §9.2).
- Retention settings:
  - `observation_retention_days` deletes runtime observation rows.
  - `content_retention_days` deletes captured observation content artifacts earlier, leaving the metadata rows.
  - `evaluation_output_retention_days` (default: keep) clears stored model outputs and judge evidence of runs older than N days. Scores, metrics, hashes and manifests stay, and the items show `output_expired`. Datasets are kept until deleted (PRD §9.2).
- Metadata-only observations show operational behaviour (latency, status, tokens, versions). Neither the UI nor the docs present them as a measure of answer quality.

**Remote judges:**
- A judge counts as **local** only when one of these holds:
  - its adapter is `fake` or `transformers`
  - its adapter is `ollama` or `openai_compatible`, its endpoint host resolves only to loopback addresses, and its model is not an Ollama cloud model (tag `cloud` or ending in `-cloud`)
  Every other judge is **remote**, including judges on LAN hosts.
- A remote judge requires both `projects.remote_judges_allowed = true` (admin-only and audited) and `data_flow_acknowledged = true` on the evaluator version. Neither is ever enabled by default.
- The same local/remote rule classifies model endpoints. Registering or changing a remote model endpoint is admin-only (D-015), audited, and passes the egress policy (SEC-09).
- **Classification happens at connect time**, on the addresses the connection actually uses, not only at registration. A model or judge registered as local whose host later resolves to a non-loopback address is refused with `egress_denied`. This is what defeats DNS-rebinding hosts. Each model and each model version stores `endpoint_scope`. The scope is `local` exactly when the local test above passes at registration, and `remote` otherwise. The caller's role only decides who may save a `remote` endpoint (admins). A model version copies its model's scope when it is created, because runs and judges connect through versions.
- Workers re-check both flags immediately before each judge call. Turning the project flag off therefore stops queued and running judge work; the affected results become evaluation errors with `remote_judge_not_allowed`.

## D-012 · 2026-11-16 · Tenant integrity (correctness contract 7)

- Every tenant table has `workspace_id`. Project-owned tables also have `project_id`, including child tables such as versions, cases, run items and results.
- Every project-owned table that others reference declares `UNIQUE (project_id, id)`. References between project-owned rows use composite foreign keys `(project_id, x_id) → x (project_id, id)`, so the database itself rejects links across projects.
- Repository functions take an explicit scope and filter on it. The API derives that scope only from the authenticated principal.
- Tests try to reference another project's models, cases, runs, policies and artifacts through every endpoint that accepts such references.

## D-013 · 2026-11-16 · Prompt versions and async actions (correctness contract 9)

**Prompt versions:**
- New resources: prompt templates and immutable prompt versions, supported in the API, SDK, CLI and dashboard.
- A prompt version is an ordered list of messages (`system`, `user`, `assistant`) with `{{name}}` placeholders and optional default `variables`.
- At run time the rendered prompt messages are prepended to the case's `input.messages`. Placeholders resolve from `case.input.variables` first, then from the version's defaults.
- **Rendering is single-pass literal substitution**, with no template engine and no expressions, attribute access or filters. A placeholder is exactly `{{name}}` (optional inner spaces, `name` = `[A-Za-z_][A-Za-z0-9_]*`). Substituted values are inserted verbatim and never scanned again, so a value containing `{{x}}` stays literal text. There is no escape syntax in v0.1.
- A missing variable fails that item with `prompt_render_error`; nothing is ever left blank silently.
- Experiment targets and run targets may bind a prompt version, and its ID and hash go into the manifest. A prompt regression is two targets with the same model version and different prompt versions.

**Async actions:**
- Runs, evaluation executions, comparisons, regression checks and project deletions are asynchronous resources.
- Each create call returns `202` with a `status_url`. Status and results are read from the same resource.

## D-014 · 2026-11-16 · Evaluator credibility (correctness contract 8)

**Result families:**
- Every evaluation result carries a family: `deterministic`, `heuristic`, `judge` or `human`. Displays and exports keep the families separate.

**Refusal heuristic:**
- The built-in `refusal-heuristic` (implementation version 1.0.0) returns `refusal`, `answer` or `uncertain`.
- It is conservative. These cases all come back `uncertain`:
  - empty or whitespace-only output
  - refusal phrases that appear only inside quotes or code
  - a refusal plus a substantive answer
  - truncated output
  - languages it has no rules for
- Its rules and limits are documented in `docs/evaluators/refusal-heuristic.md`.

**Fixtures and claims:**
- Fixtures are project-authored. They cover direct refusals, quoted refusals, mixed answers, malformed outputs and multilingual uncertainty.
- Synthetic or agent-authored labels are marked as such and are not human validation.
- No claim of human agreement or multilingual calibration is made without evidence.
- PRD §4.3.1 forbids labels written solely by a model. The demo dataset in `datasets/examples/` is drafted by the coding agent, so its provenance says `labels: agent-drafted, pending owner review`. Owner review of those labels is a release-acceptance item (M9-04); until then the dataset is a demo, not a benchmark.

## D-015 · 2026-11-16 · Authentication and sessions

**First owner:**
- There are no default credentials.
- The first owner is created through `POST /api/v1/setup`. It works only while no user exists and requires `OPENTRACE_BOOTSTRAP_TOKEN`, which `opentrace init` generates. The token is compared in constant time.
- Concurrent setup attempts are serialized, so exactly one succeeds.

**Passwords and sessions:**
- Passwords are hashed with Argon2id. Login attempts are rate-limited per email and per client address.
- The session token lives in the `ot_session` cookie: HttpOnly, SameSite=Lax, and Secure unless the base URL is plain-HTTP localhost or `OPENTRACE_COOKIE_SECURE=false`.
- Only the SHA-256 of the token is stored. Sessions expire after 12 h idle or 7 days absolute.
- **CSRF:** cookie-authenticated unsafe requests must send an `X-CSRF-Token` header equal to the `ot_csrf` cookie (double submit). Bearer-key requests are exempt.

**API keys:**
- Format: `otk_<8-char id>_<secret>`. Stored as the ID prefix plus the SHA-256 of the full key, and shown exactly once.
- Scopes: `read`, `write`, `ingest`, `admin`. A project-scoped key reaches only its project.
- Revocation and expiry take effect on the next request.

**Roles and members:**
- Roles are owner, admin, member and viewer.
- Admin or owner only: API keys, content capture, remote judges, remote endpoints, project deletion and member management.
- There is no public signup. Admins create users with an initial password through `POST /members`, change roles, and deactivate users (`PATCH /members/{user_id}`). Every change is audited (`member.create`, `member.role_change`, `member.deactivate`).
- Deactivating a user revokes their sessions and every API key they created.
- Scopes allowed per role: viewer `read`; member `read`, `write`, `ingest`; admin and owner all. A demotion revokes the user's keys whose scopes exceed the new role.
- Only owners grant or remove the owner role, and only owners deactivate an owner. Every owner change (promotion, demotion, deactivation) locks the workspace's owner rows `FOR UPDATE`, so concurrent changes can never leave zero active owners. The last active owner cannot be demoted or deactivated.

## D-016 · 2026-11-16 · Execution topology

- Celery uses the Redis broker with the result backend disabled. PostgreSQL holds all state.
- Processes:
  - `api` (uvicorn)
  - `worker` on the `inference` queue (Celery, concurrency 1 by default for local GPU memory)
  - `worker` on the `control` queue (comparisons, regression checks, project deletions). It never calls a model; judge evaluations run on `inference`.
  - `scheduler` (outbox dispatch, recovery sweeps, retention)
- All of them run from one wheel and one image.
- The API serves the built dashboard from the same origin (`OPENTRACE_WEB_DIST`). There is no separate `web` container: a single origin keeps cookies and CSRF simple and needs no CORS. This deviates from PRD §10.1.

## D-017 · 2026-11-16 · Frontend

- **Data:** React with react-router and TanStack Query. Types are generated from the OpenAPI schema with `openapi-typescript`; requests go through `openapi-fetch`.
- **Styling:** plain CSS with custom properties. No CSS framework, web font or CDN.
- **Charts:** small SVG components, each paired with a data table, instead of ECharts. They are accessible by construction and need no 1 MB dependency.
- **Text and formatting:**
  - All UI strings live in `src/i18n/en.json` and are read through `t()`.
  - Plural keys use i18next-compatible `_one` / `_other` suffixes, resolved with `Intl.PluralRules`.
  - Dates and numbers are formatted with `Intl`.
- **Untrusted content:** user and evaluation content renders with `dir="auto"` and bidi isolation.

## D-018 · 2026-11-16 · Development without Docker

- `tools/devservices.py` runs PostgreSQL 16 and Redis from the host under `.local/`, on ports 54329 and 63799, over TCP only.
- Tests read `OPENTRACE_TEST_DATABASE_URL` and `OPENTRACE_TEST_REDIS_URL`, and default to those services.
- Docker Compose remains the supported self-hosting path. It is recorded as unverified on any host without Docker.

## D-019 · 2026-11-16 · Default limits (configurable)

| Limit | Default |
|---|---|
| Upload size | 100 MiB |
| Observation batch | ≤ 500 events and ≤ 1 MiB |
| Tags and metadata | as in D-011 |
| Page size | default 50, max 500 |
| Stored error messages | 1 KiB |
| Stored model output per item | 1 MiB inline |

An output longer than the limit is stored truncated with `output_truncated = true`, and that flag is shown wherever the output is.

## D-020 · 2026-11-16 · Naming

`OpenTrace`, `opentrace-llm`, `opentrace-server` and the `opentrace` command are provisional (PRD §14.1). Nothing in this repository claims they are cleared or available.

## D-021 · 2026-11-16 · Capabilities, unsupported features and worker logs

- **Run-level checks:** at run creation, each target's requested features (system messages in the prompt version, JSON mode in the effective inference config) are checked against the model version's capabilities. If the configuration cannot be supported at all, the API returns 422 `unsupported_capability`.
- **Case-level checks:** a case that needs a capability its target lacks (for example a system message for a model without system-message support) is marked `skipped` with `error_type = unsupported_capability`. It counts as `not_attempted` (D-005) and is listed on the run. It is never silently merged or dropped. This is the only trigger for `skipped`.
- **Unknown capabilities:** a capability recorded as unknown is treated as supported. If the provider then rejects the request, the item fails with the provider's normalized error.
- **Worker logs** (PRD §4.9 #7): workers append bounded, redacted entries to `run_events`. Each entry is a level, a kind, a message of at most 1 KiB, and details. Entries cover state changes, item failures, retries, lease takeovers and cancellations. The run-detail screen shows them as the worker log. Process stdout logs stay on the host and are never shown in the UI.

## D-022 · 2026-11-16 · Idempotency storage

- `experiment_runs`, `evaluation_executions` (rescores), `dataset_versions`, `comparisons` and `regression_checks` each store `idempotency_key` and `request_hash`, with `UNIQUE (project_id, idempotency_key)` where the key is not null.
- `request_hash` covers the HTTP method, the request path (including the parent resource ID) and the canonical body. Reusing a key against a different parent therefore returns 409, never another parent's resource.
- A retried create with the same key and the same body returns the original resource. The same key with a different body returns 409. Concurrent duplicates are resolved by the unique constraint, never by a read-then-insert check.
