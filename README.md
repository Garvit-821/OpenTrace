<p align="center">
  <img src="docs/assets/logo.jpg" alt="OpenTrace — LLM Evaluation & Observability" width="560" />
</p>

# OpenTrace

Self-hosted evaluation and observability for LLM behaviour. Run deterministic and structured checks against repeatable test suites, manage multi-project privacy policies, compare model versions transparently, and enforce release gates in CI — all on infrastructure you control.

> **Status: active milestone build.** Authentication, scoped API keys, project privacy policies, artifact storage, web Evaluation Studio (`Projects`, `Models`, `Datasets`, `Runs`, `Compare`, `Workspace`, `Settings`), zero-clone `@garvit-821/opentrace` npm launcher (`start`, `stop`, `doctor`, `cli`, `ollama`), `opentrace_llm` Python SDK, Docker Compose API stack, canonical domain models, `FakeAdapter` / `OllamaAdapter` / `OpenAICompatibleAdapter`, and 6 built-in deterministic evaluators are **implemented and tested today**. Celery workers, `Transformers` adapter, LLM-as-judge, and CLI CI regression gates are being completed milestone by milestone ([`ROADMAP.md`](ROADMAP.md), [`.engineering/progress.md`](.engineering/progress.md)).

> **Naming:** `"OpenTrace"`, `opentrace-llm`, `opentrace-server`, and the `opentrace` CLI command are provisional working names and have not yet been cleared for trademark or package-registry availability (PRD §14.1).

---

## Screenshots

### Web Workspace: Setup, Sign-In, and Project Policies

| First-Run Owner Setup (`/setup`) | Workspace Sign-In (`/login`) |
|---|---|
| ![OpenTrace Owner Setup](docs/assets/screenshots/01-owner-setup.png) | ![OpenTrace Sign In](docs/assets/screenshots/02-sign-in.png) |

**Projects Dashboard (`/projects`)** showing per-project privacy controls (`Metadata only` / `Capture enabled`, `Local judges only`) and project creation:

![OpenTrace Projects Workspace](docs/assets/screenshots/03-projects-workspace.png)

### Evaluation Studio & CLI

| Evaluation Runs (`/runs`) | Run Comparisons (`/compare`) |
|---|---|
| ![OpenTrace Evaluation Runs](docs/assets/screenshots/06-evaluation-runs.png) | ![OpenTrace Run Comparisons](docs/assets/screenshots/07-run-comparison.png) |

| Interactive Launcher & CLI (`@garvit-821/opentrace`) | Python Evaluators + `FakeAdapter` |
|---|---|
| ![OpenTrace CLI Workflow](docs/assets/screenshots/04-cli-workflow.png) | ![Python Evaluator Quickstart](docs/assets/screenshots/05-evaluator-quickstart.png) |

---

## Quickstart (Run Locally in Minutes)

> For full step-by-step setup, Docker Compose deployment, API endpoints, SDK functions, and troubleshooting, read the **[Complete User Guide (`docs/user-guide.md`)](docs/user-guide.md)**.

### 1. Host Development Setup (macOS / Linux / WSL2, No Docker Required)

```bash
# 1. Verify prerequisites (Python 3.11 & 3.12, uv, Node >= 22, pnpm, PostgreSQL >= 16, Redis >= 7)
python3 tools/envcheck.py

# 2. Install Python workspace packages and web frontend dependencies
make install

# 3. Start loopback PostgreSQL (127.0.0.1:54329) and Redis (127.0.0.1:63799)
python3 tools/devservices.py start

# 4. Generate .env with cryptographic OPENTRACE_SECRET_KEY & OPENTRACE_BOOTSTRAP_TOKEN
uv run opentrace init --path .env --base-url http://localhost:8000

# 5. Apply PostgreSQL migrations and start the API + Web UI server
uv run opentrace-server migrate upgrade
OPENTRACE_WEB_DIST=apps/web/dist uv run opentrace-server api --host 127.0.0.1 --port 8000
```

Open **`http://localhost:8000`** to finish the one-time owner setup (using `OPENTRACE_BOOTSTRAP_TOKEN` from `.env`), then **remove `OPENTRACE_BOOTSTRAP_TOKEN` from `.env`** and restart the server.

### 2. Docker Compose Self-Hosting (`postgres`, `redis`, `api`)

```bash
uv run opentrace init --path .env --base-url http://localhost:8000
python3 -c 'import secrets; print("POSTGRES_PASSWORD=" + secrets.token_hex(24))' >> .env
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build postgres redis api
curl -fsS http://127.0.0.1:8000/api/v1/health/ready
```

Full deployment details, security defaults, and backups live in [`docs/self-hosting.md`](docs/self-hosting.md).

### 3. Zero-Clone Self-Hosted Platform via `npm` (`@garvit-821/opentrace`, Node.js >= 22.12)

Launch the complete OpenTrace web dashboard, API, database, migrations, or local Ollama CLI evaluations without cloning GitHub:

```bash
# Interactive welcome launcher (01 Continue in CLI / 02 Open Web Dashboard)
npx @garvit-821/opentrace@latest

# Direct CLI mode & local Ollama checks
npx @garvit-821/opentrace@latest cli
npx @garvit-821/opentrace@latest ollama list

# Direct web dashboard mode (starts Postgres/Redis/API/migrations & opens browser)
npx @garvit-821/opentrace@latest start

# Stop local platform & inspect environment health
npx @garvit-821/opentrace@latest stop
npx @garvit-821/opentrace@latest doctor

# Or install the SDK & CLI locally / globally
npm install @garvit-821/opentrace
npm install -g @garvit-821/opentrace
```

**Updating the npm package (without losing local data):**

```bash
# Always run the latest release when using npx (avoids stale ~/.npm/_npx cache)
npx @garvit-821/opentrace@latest --version

# Stop any running local platform, update your install, and restart (runs DB migrations
# automatically while keeping ~/.opentrace/config.env and PostgreSQL data intact)
npx @garvit-821/opentrace stop
npm install -g @garvit-821/opentrace@latest     # or inside a project: npm install @garvit-821/opentrace@latest
npx @garvit-821/opentrace@latest start
```

**Debugging, Troubleshooting & Clean Reset:**

```bash
# Check running platform URL, PID, and readiness
npx --yes @garvit-821/opentrace@latest status

# Print the active one-time bootstrap token used by the self-hosted platform
grep OPENTRACE_BOOTSTRAP_TOKEN ~/.opentrace/config.env

# Check Node, Python/uv, PostgreSQL, Redis, Ollama, and ports
npx --yes @garvit-821/opentrace@latest doctor

# View recent API server logs
tail -n 30 ~/.opentrace/logs/server.log

# Clean uninstall / reset local self-hosted data and start fresh
npx --yes @garvit-821/opentrace@latest stop
pkill -f opentrace-server || true
rm -rf ~/.opentrace ~/.npm/_npx
npx --yes @garvit-821/opentrace@latest start
```

---

## Commands Cheat Sheet

### `opentrace` CLI (Python or `npm` / `npx`)

```bash
export OPENTRACE_BASE_URL="http://localhost:8000"
export OPENTRACE_API_KEY="otk_..."   # create via /api/v1/api-keys while signed in as admin

# Python CLI (from workspace checkout):
uv run opentrace init --path .env --base-url http://localhost:8000 [--force] [--json]
uv run opentrace project create --name "Customer Support RAG" --slug customer-support-rag
uv run opentrace project list [--limit 50] [--cursor <cursor>] [--json]
uv run opentrace project get <PROJECT_ID> [--json]
uv run opentrace project update <PROJECT_ID> --min-slice-sample-count 50 [--clear-description]

# Or via npm package (`npx @garvit-821/opentrace` / global `opentrace`):
npx @garvit-821/opentrace health --ready
npx @garvit-821/opentrace eval --list
npx @garvit-821/opentrace eval --evaluator exact --output "Paris" --reference "Paris" --json
npx @garvit-821/opentrace project list --json
```

### `opentrace-server` & Workspace Tasks

| Command | Purpose |
|---|---|
| `uv run opentrace-server api [--host 127.0.0.1] [--port 8000]` | Run the HTTP API (and serve `OPENTRACE_WEB_DIST` if set) |
| `uv run opentrace-server migrate upgrade \| downgrade \| check` | Apply or verify PostgreSQL Alembic migrations |
| `uv run opentrace-server openapi` | Print the OpenAPI 3.1 JSON schema |
| `python3 tools/devservices.py start \| status \| env \| stop` | Control local loopback PostgreSQL & Redis |
| `make check` | Run all Python lint, typecheck, pytest, web checks, and graph checks |
| `make py311` | Run the full pytest test suite against Python 3.11 |

---

## Python Functions & Libraries Quick Reference

### 1. Python Client SDK (`opentrace_llm`)

```python
from opentrace_llm import OpenTrace, OpenTraceApiError

with OpenTrace(base_url="http://localhost:8000", api_key="otk_...") as client:
    proj = client.projects.create(
        name="Structured Extraction",
        slug="structured-extraction",
        description="Schema validation for JSON extraction models.",
    )
    page = client.projects.list(limit=20)
    fetched = client.projects.get(proj.id)
    client.projects.update(proj.id, min_slice_sample_count=40)
```

Key SDK exports: `OpenTrace`, `Project`, `OpenTraceError`, `OpenTraceConfigError`, `OpenTraceTransportError`, `OpenTraceApiError`, and sentinel `opentrace_llm.client.UNSET`.

### 2. Core Evaluation & Deterministic Checks (`opentrace_core`, `opentrace_adapters`, `opentrace_evaluators`)

```python
from opentrace_core.domain import CanonicalCase, CaseInput, ChatMessage, GenerationRequest, ModelConfig
from opentrace_adapters import get_adapter
from opentrace_evaluators import get_evaluator, list_evaluators

case = CanonicalCase(
    case_id="cap-001",
    input=CaseInput(
        messages=[ChatMessage(role="user", content="Return JSON with answer for capital of France.")],
        output_schema={"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]},
    ),
    expected_behavior="should_answer",
    language="en",
    category="extraction",
    reference_output={"answer": "Paris"},
)

resp = get_adapter("fake").generate(
    GenerationRequest(messages=case.input.messages, case_id=case.case_id),
    ModelConfig(provider_type="fake", model_identifier="fake-v1", extra_params={"default_output": '{"answer":"Paris"}'}),
)

# Built-in deterministic evaluators: exact, contains, regex, json_valid, json_schema, instruction_check
for evaluator_name, config in [
    ("exact", {}),
    ("contains", {"substrings": ["Paris"]}),
    ("json_schema", {"use_case_schema": True}),
    ("instruction_check", {"min_words": 1, "must_be_json": True}),
]:
    res = get_evaluator(evaluator_name).evaluate(case, resp, config)[0]
    print(evaluator_name, res.status, res.score_numeric, res.score_label)
```

| Package | Highlights |
|---|---|
| `opentrace_core` | `CanonicalCase`, `validate_case`, `case_content_hash`, `dataset_content_hash`, single-pass `render_prompt` / `render_messages`, `canonical_json`, `content_hash`, UUIDv7 `new_id`, `ModelAdapter` / `Evaluator` protocols |
| `opentrace_adapters` | `get_adapter`, `list_adapters`, `AdapterRegistry`, `FakeAdapter`, `run_adapter_contract` |
| `opentrace_evaluators` | `get_evaluator`, `list_evaluators`, `EvaluatorRegistry`, `ExactMatchEvaluator` (`exact`), `ContainsEvaluator` (`contains`), `RegexEvaluator` (`regex`), `JsonValidEvaluator` (`json_valid`), `JsonSchemaEvaluator` (`json_schema`), `InstructionCheckEvaluator` (`instruction_check`), `run_evaluator_contract` |

### 3. TypeScript / JavaScript `npm` Package (`@garvit-821/opentrace`)

For Node.js (`>= 22.12`) and TypeScript projects, install **`@garvit-821/opentrace`** (zero external runtime dependencies) for the typed HTTP client, `opentrace` CLI, canonical utilities, and all 6 deterministic evaluators:

```bash
npm install @garvit-821/opentrace
```

```ts
import { OpenTrace, canonicalJson, getEvaluator, listEvaluators, renderMessages } from "@garvit-821/opentrace";

// 1. Talk to a self-hosted OpenTrace server
const client = new OpenTrace({
  baseUrl: process.env.OPENTRACE_BASE_URL ?? "http://localhost:8000",
  apiKey: process.env.OPENTRACE_API_KEY,
});
const health = await client.health.ready();
const projects = await client.projects.list({ limit: 20 });
console.log(health.status, projects.items.map((p) => p.slug));

// 2. Run deterministic evaluators offline in Node.js / CI
const schemaCheck = getEvaluator("json_schema").evaluate(
  {
    case_id: "case-1",
    input: {
      messages: [{ role: "user", content: "Return JSON with answer." }],
      output_schema: { type: "object", properties: { answer: { type: "string" } }, required: ["answer"] },
    },
    expected_behavior: "should_answer",
    language: "en",
    category: "extraction",
    reference_output: { answer: "Paris" },
  },
  { status: "succeeded", output_text: '{"answer":"Paris"}' },
  { use_case_schema: true },
);
console.log(listEvaluators().map((e) => e.name), schemaCheck[0]);
```

| Subpath Import | Contents |
|---|---|
| `@garvit-821/opentrace` | Full SDK client (`OpenTrace`), errors, core helpers, and deterministic evaluators |
| `@garvit-821/opentrace/client` | `OpenTrace`, `HealthClient`, `AuthClient`, `ProjectsClient`, `MembersClient`, `ApiKeysClient`, `ArtifactsClient` |
| `@garvit-821/opentrace/evaluators` | `getEvaluator`, `listEvaluators`, `EvaluatorRegistry`, all 6 evaluators, `runEvaluatorContract` |
| `@garvit-821/opentrace/core` | `canonicalJson`, `contentHash`, `caseContentHash`, `datasetContentHash`, `renderPrompt`, `renderMessages`, `redactSecrets` |
| `@garvit-821/opentrace/errors` | `OpenTraceError`, `OpenTraceConfigError`, `OpenTraceTransportError`, `OpenTraceApiError` |

See [`packages/js/README.md`](packages/js/README.md) and [`docs/user-guide.md`](docs/user-guide.md) §5 for full npm documentation.

---

## Documentation Index

| Document | Description |
|---|---|
| **[`docs/user-guide.md`](docs/user-guide.md)** | Complete user guide: setup, screenshots, CLI, Python SDK, core evaluation libraries, HTTP API routes, env vars, troubleshooting |
| **[`guide.md`](guide.md)** | Practical guide for benchmarking local LLMs (Ollama, LM Studio, llama.cpp) and logging results in [`findings/`](findings/README.md) |
| [`docs/development.md`](docs/development.md) | Contributor workstation setup without Docker (`tools/envcheck.py`, `tools/devservices.py`, hooks, supervisor) |
| [`docs/self-hosting.md`](docs/self-hosting.md) | Docker Compose deployment, security hardening, TLS reverse proxy, and backups |
| [`docs/publishing-npm.md`](docs/publishing-npm.md) | Step-by-step release checklist, dual-registry publishing (`npmjs.org` + GitHub Packages), verification, and recovery |
| [`docs/evaluator-authoring.md`](docs/evaluator-authoring.md) | Building & registering custom `Evaluator` plugins (`opentrace.evaluators`) |
| [`docs/architecture.md`](docs/architecture.md) | Processes, PostgreSQL schema, state machines, and API architecture |
| [`docs/decisions.md`](docs/decisions.md) | Dated architecture & privacy decisions (`D-001`–`D-022`) |
| [`docs/PRD.md`](docs/PRD.md) | Product Requirements Document (v0.1 baseline) |
| [`CONTRIBUTING.md`](CONTRIBUTING.md) | Development workflow, coding standards, and commit conventions |
| [`SECURITY.md`](SECURITY.md) | Threat model boundaries and private vulnerability reporting |

---

## License

[Apache License 2.0](LICENSE). Dependency and dataset licenses are reviewed before release.
