# OpenTrace User Guide

Welcome to the complete user guide for **OpenTrace** — a self-hosted platform for evaluating, comparing, and observing Large Language Model (LLM) behaviour on your own workstation or infrastructure.

> **Current release status & provisional naming:** OpenTrace is under active pre-alpha construction. Milestones **M0–M1** and evaluation studio foundations (`FakeAdapter`, `OllamaAdapter`, `OpenAICompatibleAdapter`, persisted `Models`/`Datasets`/`Runs`/`Compare` endpoints & web pages, zero-clone `@garvit-821/opentrace` platform launcher, canonical hashing, single-pass prompts, and 6 built-in deterministic evaluators) are **implemented and verified**. Celery background workers (`worker`, `scheduler`), `Transformers` adapter, LLM-as-judge evaluators, and CLI CI regression gates arrive in upcoming milestones ([`ROADMAP.md`](../ROADMAP.md)).
>
> `"OpenTrace"`, `opentrace-llm`, `opentrace-server`, and the `opentrace` CLI command are provisional working names (PRD §14.1).

---

## Table of Contents

1. [What Works Today vs. Upcoming Roadmap](#1-what-works-today-vs-upcoming-roadmap)
2. [Prerequisites & Installation](#2-prerequisites--installation)
   - [Option A: Local Development Stack (macOS / Linux / WSL2, No Docker)](#option-a-local-development-stack-macos--linux--wsl2-no-docker)
   - [Option B: Self-Hosted Stack with Docker Compose](#option-b-self-hosted-stack-with-docker-compose)
   - [Option C: Zero-Clone Self-Hosted Platform, SDK & CLI via npm (`@garvit-821/opentrace`)](#option-c-zero-clone-self-hosted-platform-sdk--cli-via-npm-garvit-821opentrace)
3. [First-Run Setup & Web Dashboard Walkthrough](#3-first-run-setup--web-dashboard-walkthrough)
4. [CLI Commands Reference (`opentrace`, `opentrace-server`, `make`, `tools/`)](#4-cli-commands-reference)
5. [TypeScript / JavaScript (`@garvit-821/opentrace` npm) & Python SDK (`opentrace_llm`)](#5-typescript--javascript-sdk--python-sdk-opentrace-npm--opentrace_llm)
6. [Standalone Evaluation Libraries (`opentrace_core`, `opentrace_adapters`, `opentrace_evaluators`)](#6-standalone-evaluation-libraries)
   - [Canonical Dataset Cases & Content Hashing](#61-canonical-dataset-cases--content-hashing)
   - [Single-Pass Literal Prompt Rendering](#62-single-pass-literal-prompt-rendering)
   - [Model Adapters & `FakeAdapter`](#63-model-adapters--fakeadapter)
   - [Deterministic Evaluators (`exact`, `contains`, `regex`, `json_valid`, `json_schema`, `instruction_check`)](#64-deterministic-evaluators)
7. [HTTP REST API & Authentication (`/api/v1`)](#7-http-rest-api--authentication-apiv1)
8. [Configuration & Privacy Environment Variables](#8-configuration--privacy-environment-variables)
9. [Troubleshooting & Common Pitfalls](#9-troubleshooting--common-pitfalls)

---

## 1. What Works Today vs. Upcoming Roadmap

| Capability | Status Today | Where It Lives |
|---|---|---|
| Self-hosted PostgreSQL 16 + Redis dev services | Ready | [`tools/devservices.py`](../tools/devservices.py), [`docs/development.md`](development.md) |
| First-run Owner Setup, Login/Logout, CSRF & Argon2id sessions | Ready | `/setup`, `/login`, `/api/v1/setup`, `/api/v1/auth/*` |
| Workspace Members & Scoped API Keys (`otk_...`) | Ready | `/api/v1/members`, `/api/v1/api-keys` |
| Projects Workspace Web UI & Project Privacy Settings | Ready | `/projects`, `/api/v1/projects` |
| Content-Addressed Artifact Upload & Streaming Download | Ready | `/api/v1/artifacts` |
| Docker Compose Stack (`postgres`, `redis`, `api` + built SPA) | Ready (`api` stack) | [`deploy/docker-compose.yml`](../deploy/docker-compose.yml), [`docs/self-hosting.md`](self-hosting.md) |
| `opentrace` CLI (`init`, `project list/get/create/update`) | Ready | [`packages/sdk/src/opentrace_llm/cli/app.py`](../packages/sdk/src/opentrace_llm/cli/app.py), [`@garvit-821/opentrace`](../packages/js/README.md) |
| Zero-clone self-hosted platform launcher (`@garvit-821/opentrace`) | Ready | [`packages/js/`](../packages/js/README.md) (`npx @garvit-821/opentrace`, `start`, `stop`, `doctor`, `cli`, `ollama`) |
| Evaluation Studio Web UI (`Models`, `Datasets`, `Runs`, `Compare`) | Ready | `/models`, `/datasets`, `/runs`, `/compare`, `/api/v1/projects/*/studio/models\|datasets`, `/runs\|comparisons` |
| Model Registry & Immutable Versions + SSRF Egress Policy | Ready | `/api/v1/projects/{id}/models`, `/api/v1/models/{id}`, `:archive`, `/versions`, `:test` (`docs/security-egress.md`) |
| Dataset Registry, Validation, Provenance, Slices & JSONL Export | Ready | `/api/v1/projects/{id}/datasets`, `/api/v1/datasets/{id}/versions`, `/cases`, `/slices`, `/export`, [`datasets/examples/`](../datasets/examples/) |
| `opentrace_llm` Python SDK (`OpenTrace`, `client.projects`) | Ready | [`packages/sdk/src/opentrace_llm/client.py`](../packages/sdk/src/opentrace_llm/client.py) |
| `opentrace_core` Domain, UUIDv7 IDs, Canonical JSON, Prompts | Ready | [`packages/core/src/opentrace_core/`](../packages/core/src/opentrace_core/) |
| `opentrace_adapters` (`fake`, `ollama`, `openai_compatible`) | Ready | [`packages/adapters/src/opentrace_adapters/`](../packages/adapters/src/opentrace_adapters/) |
| `opentrace_evaluators` Registry & 6 Deterministic Evaluators | Ready | [`packages/evaluators/src/opentrace_evaluators/`](../packages/evaluators/src/opentrace_evaluators/) |
| Celery Workers (`worker`, `scheduler`), `transformers` adapter & Exports | Planned (M2-08–M2-10, M5) | [`ROADMAP.md`](../ROADMAP.md) |
| Regression Policy Engine, Budgets & CLI `compare` / `gate` | Planned (M3) | [`ROADMAP.md`](../ROADMAP.md) |

---

## 2. Prerequisites & Installation

### Option A: Local Development Stack (macOS / Linux / WSL2, No Docker)

OpenTrace runs PostgreSQL 16+ and Redis 7+ directly from `.local/` on loopback (`127.0.0.1`), so you can run the API server, web UI, and full test suite without Docker.

#### Step 1 — Verify required tools

```bash
python3 tools/envcheck.py
```

Look for `OK` on Python 3.11 & 3.12, `uv`, Node.js (≥ 22.12), `pnpm`, PostgreSQL (≥ 16), and Redis (≥ 7). Any `MISSING` item prints the exact install command for macOS or Ubuntu/Debian.

> **WSL2 note:** Keep the repository on the Linux filesystem (e.g. `~/src/OpenTrace`), not `/mnt/c/...`, because PostgreSQL socket permissions and file watchers behave reliably only on Linux ext4.

#### Step 2 — Install workspace packages and frontend dependencies

```bash
make install
```

This runs `uv sync --all-packages` (installing `opentrace-core`, `opentrace-adapters`, `opentrace-evaluators`, `opentrace-llm`, and `opentrace-server` in editable workspace mode) and `pnpm install --frozen-lockfile` inside `apps/web`.

#### Step 3 — Start PostgreSQL & Redis and generate `.env`

```bash
# Start local Postgres (127.0.0.1:54329) and Redis (127.0.0.1:63799)
python3 tools/devservices.py start

# Inspect service URLs
python3 tools/devservices.py env

# Generate a local .env with cryptographic secrets (0600 file permissions)
uv run opentrace init --path .env --base-url http://localhost:8000
```

#### Step 4 — Run database migrations and build the Web UI (if needed)

```bash
# Apply Alembic database migrations to head
uv run opentrace-server migrate upgrade

# Build the React SPA bundle into apps/web/dist (only needed if modified)
make web-check
```

#### Step 5 — Start the server (serving API + Web UI on one origin)

```bash
OPENTRACE_WEB_DIST=apps/web/dist uv run opentrace-server api --host 127.0.0.1 --port 8000
```

Open **`http://localhost:8000`** in your browser!

---

### Option B: Self-Hosted Stack with Docker Compose

For isolated deployment using containers (see [`docs/self-hosting.md`](self-hosting.md) for security hardening and TLS reverse-proxy setup):

```bash
# 1. Generate .env with OPENTRACE_SECRET_KEY and OPENTRACE_BOOTSTRAP_TOKEN
uv run opentrace init --path .env --base-url http://localhost:8000

# 2. Append a URL-safe PostgreSQL password (keep .env private)
python3 -c 'import secrets; print("POSTGRES_PASSWORD=" + secrets.token_hex(24))' >> .env

# 3. For production over HTTPS, change OPENTRACE_ENV and OPENTRACE_BASE_URL inside .env:
#    OPENTRACE_ENV=production
#    OPENTRACE_BASE_URL=https://opentrace.example.com

# 4. Validate and start active M1 services (postgres, redis, api)
docker compose --env-file .env -f deploy/docker-compose.yml config --quiet
docker compose --env-file .env -f deploy/docker-compose.yml up -d --build postgres redis api

# 5. Check readiness
curl -fsS http://127.0.0.1:8000/api/v1/health/ready
```

> **Note:** Until `opentrace-server worker` and `scheduler` subcommands land in `M2-08`, start only `postgres redis api` as shown above.

---

### Option C: Zero-Clone Self-Hosted Platform, SDK & CLI via npm (`@garvit-821/opentrace`)

If you want to launch OpenTrace or integrate it from **Node.js / TypeScript** without cloning GitHub (requires **Node.js `>= 22.12.0`**, zero external runtime dependencies):

```bash
# Interactive launcher (choose 01 Continue in CLI or 02 Open Web Dashboard)
npx @garvit-821/opentrace@latest

# Launch local PostgreSQL, Redis, migrations, API & bundled web dashboard directly
npx @garvit-821/opentrace@latest start

# Direct CLI mode & local Ollama evaluations
npx @garvit-821/opentrace@latest cli
npx @garvit-821/opentrace@latest ollama list

# Check local dependencies (Node, Python/uv, PostgreSQL, Redis, Ollama, ports)
npx @garvit-821/opentrace@latest doctor

# Stop managed local services cleanly
npx @garvit-821/opentrace@latest stop

# Or install the TypeScript SDK / global `opentrace` CLI
npm install @garvit-821/opentrace
npm install -g @garvit-821/opentrace
```

#### Updating `@garvit-821/opentrace` for Users

`npx @garvit-821/opentrace` can execute a cached version from `~/.npm/_npx` unless you include `@latest`. When a new OpenTrace release ships:

```bash
# 1. Check the published version vs what you currently run
npm view @garvit-821/opentrace version
npx @garvit-821/opentrace@latest --version

# 2. If your local platform is running, stop it cleanly first
npx @garvit-821/opentrace stop

# 3. Update an installed global CLI or project SDK dependency
npm install -g @garvit-821/opentrace@latest      # global CLI
npm install @garvit-821/opentrace@latest         # local Node/TS project (or: pnpm up @garvit-821/opentrace@latest)

# 4. Restart the self-hosted platform (provisions the new ~/.opentrace/runtime/<version>/ and applies
#    any new database migrations while preserving ~/.opentrace/config.env and your PostgreSQL data)
npx @garvit-821/opentrace@latest start
```

> **Installing or updating from GitHub Packages:** configure the scope once or pass `--registry=https://npm.pkg.github.com`:
> `npm install -g @garvit-821/opentrace@latest --registry=https://npm.pkg.github.com`

---

## 3. First-Run Setup & Web Dashboard Walkthrough

OpenTrace uses a single-origin web architecture where FastAPI serves both `/api/v1` and the React web application (`apps/web/dist`) with strict CSP and cookie protections.

### Step 1 — Initial Workspace Setup (`/setup`)

When starting with an empty database (`user_count == 0`), navigating to `http://localhost:8000/` automatically redirects to **`/setup`**.

1. Copy the `OPENTRACE_BOOTSTRAP_TOKEN` value from your `.env` file (generated by `opentrace init`).
2. Enter the workspace owner email, optional display name, password (**minimum 12 characters**), and workspace name.
3. Click **Create owner & workspace**.

![Initial Workspace Setup Screen](assets/screenshots/01-owner-setup.png)

> **Security best practice:** Once initial setup succeeds, delete or unset `OPENTRACE_BOOTSTRAP_TOKEN` from `.env` and restart the server so `/api/v1/setup` cannot be called again even if database rows are reset.

---

### Step 2 — Signing In (`/login`)

Once an owner exists, unauthenticated visitors are routed to **`/login`**. Sessions use Argon2id password verification, an HTTP-only session cookie (`ot_session`), and double-submit CSRF protection (`ot_csrf` + `X-CSRF-Token`). Public self-signup is intentionally disabled; admins can add and manage accounts in the **Workspace** sidebar view (`POST /api/v1/members`).

![Sign In Screen](assets/screenshots/02-sign-in.png)

---

### Step 3 — Managing Projects (`/projects`)

After signing in, the **Projects** view shows every project in your workspace along with its active privacy & execution policy pills:

- **`Metadata only`** vs **`Capture enabled`** — Controls whether runtime inference/observation prompt & response payloads may be stored (defaults to off per D-011).
- **`Local judges only`** vs **`Remote judges allowed`** — Prevents accidental prompt egress to remote LLM-as-judge providers unless an admin explicitly opts a project in.
- **`Created ...`** — Workspace creation timestamp.

Users with write access can click **+ Create project** to open the creation dialog (display name, optional URL-safe slug, and description) and use each card's contextual **`...`** menu to edit privacy settings (`PATCH /api/v1/projects/{project_id}`) or copy its slug and ID. The left sidebar also provides **Workspace** (member roles and activation) and **Settings** (live service readiness and scoped API keys), plus a Light/Dark theme toggle.

![Projects Workspace Dashboard](assets/screenshots/03-projects-workspace.png)

### Step 4 — Evaluation Studio (`Models`, `Datasets`, `Runs`, `Compare`)

Use **Models** to register local Ollama, OpenAI-compatible, or fake test targets (with one-click Ollama discovery), **Datasets** to upload or paste JSONL suites, **Runs** to run deterministic checks and inspect per-case outputs, and **Compare** to spot regressions across baseline vs. candidate runs:

| Evaluation Runs (`/runs`) | Run Comparisons (`/compare`) |
|---|---|
| ![Evaluation Runs Studio](assets/screenshots/06-evaluation-runs.png) | ![Run Comparisons Studio](assets/screenshots/07-run-comparison.png) |

---

## 4. CLI Commands Reference

OpenTrace provides Python and Node CLI binaries plus workspace automation tools:

1. **`opentrace`** — User CLI for generating `.env` secrets, managing workspace resources, and (in Node.js via `@garvit-821/opentrace`) checking server health or running deterministic evaluators locally (`uv run opentrace` or `npx @garvit-821/opentrace` / global `opentrace`).
2. **`opentrace-server`** — Server operations CLI for launching the API, inspecting OpenAPI schemas, and managing database migrations (`opentrace_server`).

![opentrace CLI Quickstart](assets/screenshots/04-cli-workflow.png)

### 4.1 `opentrace` Global Options

```text
Usage: opentrace [OPTIONS] [COMMAND] [ARGS]...

Options:
  --version        Show the version and exit.
  --json           Emit machine-readable JSON on stdout (and JSON errors on stderr).
  --base-url TEXT  OpenTrace server URL (or env OPENTRACE_BASE_URL, default http://localhost:8000).
  --api-key TEXT   OpenTrace API key (or env OPENTRACE_API_KEY).
  --help           Show this message and exit.
```

> **Exit code convention:** All `opentrace` usage, configuration, transport, and API errors exit cleanly with exit code **`3`**.

---

### 4.2 `opentrace init`

Generate a `0600`-permission `.env` file atomically with cryptographically random `OPENTRACE_SECRET_KEY` and `OPENTRACE_BOOTSTRAP_TOKEN` values.

```bash
uv run opentrace init [OPTIONS]
```

| Option | Default | Description |
|---|---|---|
| `--path TEXT` | `.env` | Target file path (refuses symlinks or directories) |
| `--base-url TEXT` | `http://localhost:8000` | Base URL (`http://` or `https://`, no path/query/userinfo) |
| `--force` | `false` | Overwrite an existing `.env` file |
| `--json` | `false` | Emit JSON summary |

**Example:**

```bash
uv run opentrace init --path .env --base-url http://127.0.0.1:8000 --json
```

```json
{"path": ".env", "base_url": "http://127.0.0.1:8000", "overwritten": false, "generated": ["OPENTRACE_SECRET_KEY", "OPENTRACE_BOOTSTRAP_TOKEN"]}
```

---

### 4.3 `opentrace project` Subcommands

Export your server URL and API key once (or pass `--base-url` / `--api-key` per command):

```bash
export OPENTRACE_BASE_URL="http://localhost:8000"
export OPENTRACE_API_KEY="otk_xxxxxxxx_your_secret_here"
```

| Command | Required / Key Options | Example |
|---|---|---|
| `opentrace project list` | `--limit INT` (1–500, default 50), `--cursor TEXT`, `--json` | `uv run opentrace project list --limit 20` |
| `opentrace project get <PROJECT_ID>` | `<PROJECT_ID>` (UUID), `--json` | `uv run opentrace project get 01a2c163-d6c6-746d-b50e-7df83f78a2df` |
| `opentrace project create` | `--name TEXT` (required), `--slug TEXT`, `--description TEXT`, `--min-slice-sample-count INT` (default 30), `--json` | `uv run opentrace project create --name "Customer Support RAG" --slug customer-support-rag` |
| `opentrace project update <PROJECT_ID>` | `<PROJECT_ID>` (UUID), `--name TEXT`, `--description TEXT`, `--clear-description`, `--min-slice-sample-count INT`, `--json` | `uv run opentrace project update 01a2c163-... --min-slice-sample-count 50` |

> **Mutual exclusion:** Pass either `--description` or `--clear-description` on `opentrace project update`, not both.

---

### 4.3A Extra Node CLI Commands (`@garvit-821/opentrace`)

When running via **`npx @garvit-821/opentrace`** (or global `opentrace` installed from npm), two additional commands are available alongside `init` and `project`:

- **`opentrace health [--ready] [--base-url URL] [--json]`** — Probe `/api/v1/health/live` (default) or `/api/v1/health/ready` (`database`, `redis` status).
- **`opentrace eval`** — Score model output offline without running an API server:

```bash
# List built-in deterministic evaluators
npx @garvit-821/opentrace eval --list

# Validate JSON structure
npx @garvit-821/opentrace eval \
  --evaluator json_valid \
  --output '{"answer":"Paris"}' \
  --config '{"require_type":"object"}'

# Validate against an inline Draft 2020-12 JSON Schema
npx @garvit-821/opentrace eval \
  --evaluator json_schema \
  --output '{"answer":"Paris","confidence":0.95}' \
  --schema '{"type":"object","properties":{"answer":{"type":"string"},"confidence":{"type":"number"}},"required":["answer"],"additionalProperties":false}' \
  --json
```

---

### 4.4 `opentrace-server` Commands

```text
usage: opentrace-server [-h] {api,openapi,migrate} ...
```

| Command | Description & Options |
|---|---|
| `opentrace-server api [--host 127.0.0.1] [--port 8000]` | Start Uvicorn serving `/api/v1` (and the SPA if `OPENTRACE_WEB_DIST` is set). |
| `opentrace-server openapi` | Print the sorted FastAPI OpenAPI 3.1 JSON document to stdout. |
| `opentrace-server migrate upgrade [target]` | Run Alembic migrations (defaults to `head`). |
| `opentrace-server migrate downgrade <target>` | Revert migrations to an explicit revision (e.g. `base`). |
| `opentrace-server migrate check` | Verify models match Alembic migrations without pending drift. |
| `opentrace-server migrate revision -m "<msg>"` | Autogenerate a new Alembic revision from SQLAlchemy metadata. |

---

### 4.5 Repository Developer & Service Commands

| Command | What It Does |
|---|---|
| `python3 tools/envcheck.py [--json]` | Check system Python, `uv`, Node.js, `pnpm`, Postgres 16+, Redis 7+, Docker, Ollama, GPU. |
| `python3 tools/devservices.py start \| stop \| status \| env` | Manage local loopback PostgreSQL (`54329`) and Redis (`63799`) in `.local/`. |
| `make install` | Install all Python packages + `apps/web` and `packages/js` workspace dependencies. |
| `make check` | Run all CI gates (`ruff`, `mypy`, `pytest`, web checks, `opentrace` npm checks & pack verification, graph validation). |
| `make py311` | Sync `.venv-3.11` and run full pytest suite against Python 3.11. |
| `make js-check` | Run Biome lint, TypeScript typecheck, Vitest unit tests, build, and `npm pack --dry-run` on `packages/js`. |
| `make fmt` | Auto-format Python, web, and npm package source files. |
| `make openapi` | Regenerate `apps/server/openapi.json`. |

---

## 5. TypeScript / JavaScript SDK & Python SDK (`opentrace` npm / `opentrace_llm`)

### 5.0 TypeScript / Node.js via npm (`@garvit-821/opentrace`)

Install [`@garvit-821/opentrace`](../packages/js/README.md) (Node.js `>= 22.12.0`, ESM, zero external runtime dependencies):

```bash
npm install @garvit-821/opentrace
# or pnpm add @garvit-821/opentrace
```

#### Subpath Exports

| Import Path | Provided Exports |
|---|---|
| `@garvit-821/opentrace` | Complete SDK client, errors, core helpers, and deterministic evaluators |
| `@garvit-821/opentrace/client` | `OpenTrace`, `HealthClient`, `AuthClient`, `ProjectsClient`, `MembersClient`, `ApiKeysClient`, `ArtifactsClient`, `validateBaseUrl` |
| `@garvit-821/opentrace/evaluators` | `ExactMatchEvaluator`, `ContainsEvaluator`, `RegexEvaluator`, `JsonValidEvaluator`, `JsonSchemaEvaluator`, `InstructionCheckEvaluator`, `EvaluatorRegistry`, `getEvaluator`, `listEvaluators`, `runEvaluatorContract` |
| `@garvit-821/opentrace/core` | `canonicalJson`, `contentHash`, `bytesHash`, `caseContentHash`, `datasetContentHash`, `extractVariables`, `renderPrompt`, `renderMessages`, `PromptRenderError`, `redactSecrets`, `redactUrlUserinfo`, `sanitizeErrorMessage` |
| `@garvit-821/opentrace/errors` | `OpenTraceError`, `OpenTraceConfigError`, `OpenTraceTransportError`, `OpenTraceApiError` |

#### Working with Projects, API Keys, and Artifacts (`@garvit-821/opentrace`)

```ts
import { OpenTrace, OpenTraceApiError } from "@garvit-821/opentrace";

const client = new OpenTrace({
  baseUrl: process.env.OPENTRACE_BASE_URL ?? "http://localhost:8000",
  apiKey: process.env.OPENTRACE_API_KEY,
  timeoutMs: 10_000,
  maxRetries: 3,
});

try {
  // Health & projects
  const readiness = await client.health.ready();
  console.log("Server status:", readiness.status);

  const created = await client.projects.create({
    name: "Structured JSON Extraction",
    slug: "structured-json-extraction",
    description: "Draft 2020-12 schema conformance suite.",
    min_slice_sample_count: 30,
  });

  // Update mutable fields (`null` clears nullable fields; omitted properties stay unchanged)
  await client.projects.update(created.id, { description: null, min_slice_sample_count: 50 });

  // Upload a dataset JSONL artifact and download it back
  const artifact = await client.artifacts.upload({
    data: '{"case_id":"c1"}\n',
    filename: "cases.jsonl",
    project_id: created.id,
    kind: "dataset_upload",
    media_type: "application/jsonl",
  });
  const bytes = await client.artifacts.download(artifact.id);
  console.log("Uploaded bytes:", bytes.byteLength, "sha256:", artifact.sha256);
} catch (err) {
  if (err instanceof OpenTraceApiError) {
    console.error(`API error ${err.statusCode} [${err.code}]: ${err.apiMessage} (req=${err.requestId})`);
  }
  throw err;
}
```

#### Running Deterministic Evaluators & Core Helpers in TypeScript/JavaScript

```ts
import { canonicalJson, caseContentHash, renderMessages } from "@garvit-821/opentrace/core";
import { getEvaluator, runEvaluatorContract } from "@garvit-821/opentrace/evaluators";

const messages = renderMessages(
  {
    messages: [{ role: "system", content: "Respond concisely in {{language}}." }],
    variables: { language: "English" },
  },
  [{ role: "user", content: "Return JSON for capital of France." }],
  { language: "English" },
);

const testCase = {
  case_id: "cap-001",
  input: {
    messages,
    output_schema: { type: "object", properties: { answer: { type: "string" } }, required: ["answer"] },
  },
  expected_behavior: "should_answer",
  language: "en",
  category: "qa",
  reference_output: { answer: "Paris" },
};

console.log("Canonical hash:", caseContentHash(testCase), canonicalJson({ b: 2, a: 1 }));

const response = { status: "succeeded" as const, output_text: '{"answer":"Paris"}' };
console.log("exact:", getEvaluator("exact").evaluate(testCase, response, {}));
console.log("instruction_check:", getEvaluator("instruction_check").evaluate(testCase, response, { min_words: 1, must_be_json: true }));
```

#### Automated Release Sync (npmjs.org + GitHub Packages)

Pushing a version tag (`v*` or `npm-v*` matching `packages/js/package.json`'s `version`) triggers [`.github/workflows/publish-npm.yml`](../.github/workflows/publish-npm.yml) after every CI gate passes, publishing the identical tarball to both **`registry.npmjs.org`** (using repository secret `NPM_TOKEN`) and **GitHub Packages** (`npm.pkg.github.com` using `${{ secrets.GITHUB_TOKEN }}`). Follow [`docs/publishing-npm.md`](publishing-npm.md) for the complete pre-release, tagging, verification, and rollback guide (and [`packages/js/README.md`](../packages/js/README.md) for quick reference).

### Python SDK (`opentrace_llm`) Usage & Functions

Import the synchronous HTTP client from `opentrace_llm`. It includes explicit timeouts, jittered exponential backoff retries for idempotent methods (`GET`, `HEAD`, `OPTIONS`, `PUT`, `DELETE`, and `POST` with an `Idempotency-Key` header) on `429`/`502`/`503`/`504` responses, and structured error handling that never leaks API keys into tracebacks.

### 5.1 Client Initialization & Configuration

```python
from opentrace_llm import (
    OpenTrace,
    OpenTraceApiError,
    OpenTraceConfigError,
    OpenTraceError,
    OpenTraceTransportError,
    Project,
)

# Uses OPENTRACE_BASE_URL (default http://localhost:8000) and OPENTRACE_API_KEY automatically,
# or accepts explicit keyword arguments:
with OpenTrace(
    base_url="http://localhost:8000",
    api_key="otk_xxxxxxxx_your_secret",
    timeout=10.0,
    max_retries=3,
    backoff_base=0.25,
    backoff_cap=5.0,
) as client:
    print(client)  # OpenTrace(base_url='http://localhost:8000', api_key_set=True)
```

> **URL validation rule:** `base_url` must be clean `http://` or `https://` with no embedded credentials, path, query string, or fragment. Invalid URLs or whitespace/control chars in `api_key` raise `OpenTraceConfigError`.

### 5.2 Managing Projects (`client.projects`)

```python
from opentrace_llm import OpenTrace, OpenTraceApiError
from opentrace_llm.client import UNSET

with OpenTrace(base_url="http://localhost:8000", api_key="otk_...") as client:
    # 1. Create a project
    created = client.projects.create(
        name="Customer Support RAG",
        slug="customer-support-rag",
        description="Faithfulness and format checks for support replies.",
        min_slice_sample_count=30,
        content_capture_violation="drop",
    )
    print("Created:", created.id, created.slug)

    # 2. Fetch one project by UUID or string ID
    fetched = client.projects.get(created.id)
    print("Policy:", fetched.content_capture_enabled, fetched.remote_judges_allowed)

    # 3. Iterate across all cursor pages
    cursor = None
    all_projects = []
    while True:
        page = client.projects.list(limit=50, cursor=cursor)
        all_projects.extend(page.items)
        if page.next_cursor is None:
            break
        cursor = page.next_cursor

    # 4. Update fields selectively (pass description=None to clear; UNSET leaves untouched)
    updated = client.projects.update(
        created.id,
        description=None,
        min_slice_sample_count=50,
    )
```

### 5.3 SDK Functions & Classes Summary

| Symbol | Module | Signature / Purpose |
|---|---|---|
| `OpenTrace(...)` | `opentrace_llm` | Synchronous API client (`__enter__`/`__exit__`/`close()`), `client.projects`. |
| `client.projects.list(*, limit=50, cursor=None)` | `opentrace_llm.client` | Returns `Page[Project]` (`items`, `next_cursor`). |
| `client.projects.get(project_id)` | `opentrace_llm.client` | Fetches one `Project` by `UUID` or string UUID. |
| `client.projects.create(*, name, slug=None, description=None, ...)` | `opentrace_llm.client` | Creates a project and returns `Project`. |
| `client.projects.update(project_id, *, name=UNSET, ...)` | `opentrace_llm.client` | Partially updates fields (`None` clears nullable fields; `UNSET` skips them). |
| `Project` | `opentrace_llm.models` | Typed Pydantic model for project metadata & policies. |
| `OpenTraceError` | `opentrace_llm.errors` | Base exception for all SDK failures. |
| `OpenTraceConfigError` | `opentrace_llm.errors` | Raised on invalid URLs, empty/bad keys, bad UUIDs, or empty updates. |
| `OpenTraceTransportError` | `opentrace_llm.errors` | Raised on timeouts, network errors, or invalid JSON responses. |
| `OpenTraceApiError` | `opentrace_llm.errors` | Structured server error with `.status_code`, `.code`, `.message`, `.details`, `.request_id`. |

---

## 6. Standalone Evaluation Libraries

Even before the server worker pipeline (`M2-08`) lands, the standalone core, adapter, and deterministic evaluator libraries can be used directly in Python scripts, notebooks, and CI unit tests.

![Python Evaluator & FakeAdapter Quickstart Output](assets/screenshots/05-evaluator-quickstart.png)

### Quickstart Script (`eval_quickstart.py`)

```python
from opentrace_core.domain import (
    CanonicalCase,
    CaseInput,
    ChatMessage,
    GenerationRequest,
    ModelConfig,
)
from opentrace_adapters import get_adapter
from opentrace_evaluators import get_evaluator, list_evaluators

print("Registered evaluators:", [info.name for info in list_evaluators()])

case = CanonicalCase(
    case_id="cap-001",
    input=CaseInput(
        messages=[ChatMessage(role="user", content="Return JSON with answer for capital of France.")],
        output_schema={
            "type": "object",
            "properties": {"answer": {"type": "string"}},
            "required": ["answer"],
        },
    ),
    expected_behavior="should_answer",
    language="en",
    category="extraction",
    reference_output={"answer": "Paris"},
)

adapter = get_adapter("fake")
cfg = ModelConfig(
    provider_type="fake",
    model_identifier="fake-model-v1",
    extra_params={"default_output": '{"answer":"Paris"}'},
)
resp = adapter.generate(
    GenerationRequest(messages=case.input.messages, case_id=case.case_id),
    cfg,
)
print(f"Inference status={resp.status} tokens={resp.usage.total_tokens} ({resp.usage.token_source})")

for name, ev_cfg in [
    ("exact", {}),
    ("contains", {"substrings": ["Paris"]}),
    ("json_schema", {"use_case_schema": True}),
    ("instruction_check", {"min_words": 1, "must_be_json": True}),
]:
    res = get_evaluator(name).evaluate(case, resp, ev_cfg)[0]
    print(f"  [{res.family}] {name}.{res.metric_key}: status={res.status} score={res.score_numeric} ({res.score_label})")
```

---

### 6.1 Canonical Dataset Cases & Content Hashing

| Function / Class (`opentrace_core`) | Purpose |
|---|---|
| `CanonicalCase`, `CaseInput`, `ChatMessage` | Strict Pydantic models for evaluation cases (`expected_behavior`: `should_answer`, `should_refuse`, `task_specific`, or `namespace:label`; valid BCP-47 `language`). |
| `validate_case(raw)` | Validates raw dict rows into `CanonicalCase` or raises `CaseValidationError` without echoing untrusted values (`FieldProblem` locations only). |
| `case_content_hash(case)` | Returns `sha256:<hex>` of `case.to_content_dict()`. |
| `dataset_content_hash(cases, schema_version="1.0")` | Order-independent `sha256:<hex>` sorted by `case_id` (rejects duplicate `case_id`s). |
| `canonical_json(value)` / `content_hash(value)` / `bytes_hash(data)` | Deterministic UTF-8 compact JSON serialization (`NaN`/`Infinity` forbidden) and SHA-256 digests (`opentrace_core.hashing`). |
| `new_id()` / `timestamp_ms(uuid_val)` | Process-monotonic RFC 9562 UUIDv7 generator and timestamp extractor (`opentrace_core.ids`). |

---

### 6.2 Single-Pass Literal Prompt Rendering

`opentrace_core.prompts` implements **single-pass** `{{variable}}` rendering (D-013) so injected user variables can never trigger recursive template evaluation:

```python
from opentrace_core.domain import ChatMessage
from opentrace_core.prompts import (
    PromptMessage,
    PromptTemplate,
    extract_variables,
    render_messages,
)

template = PromptTemplate(
    messages=[PromptMessage(role="system", content="Answer in {{language}} concisely.")],
    variables={"language": "English"},
)
print("Variables:", extract_variables(template.messages))  # ["language"]

messages = render_messages(
    template,
    case_messages=[ChatMessage(role="user", content="Explain {{braces}} literally.")],
    case_variables={"language": "French"},  # case variables override defaults
)
```

- Missing or `None` values raise `PromptRenderError` (listing variable names, never values).
- Dotted placeholders like `{{foo.bar}}` are ignored and left literal.
- Dataset `case_messages` are never interpolated.

---

### 6.3 Model Adapters & `FakeAdapter`

| Symbol (`opentrace_adapters`) | Purpose |
|---|---|
| `get_adapter(name)` / `list_adapters()` | Discover adapters registered under entry point group `opentrace.adapters` (`fake` built-in). |
| `AdapterRegistry(load_entry_points=True)` | Thread-safe custom plugin registry (`.register()`, `.get()`, `.list_infos()`). |
| `FakeAdapter` | Deterministic `ModelAdapter` supporting `default_output`, `responses` map (by `case_id`, last message text, or `"*"`), ordered `rules`, and simulated provider errors (`timeout`, `rate_limited`, etc.). |
| `run_adapter_contract(...)` | Compliance verifier checking metadata, config validation, non-leakage of `secret_ref`, capability enforcement, token provenance, and healthcheck normalization. |

**Deterministic error simulation example with `FakeAdapter`:**

```python
from opentrace_core.domain import ChatMessage, GenerationRequest, ModelConfig
from opentrace_adapters import get_adapter

adapter = get_adapter("fake")
err_cfg = ModelConfig(
    provider_type="fake",
    model_identifier="fake-model-v1",
    extra_params={"error": "rate_limited", "error_attempts": 3},
)
resp = adapter.generate(
    GenerationRequest(messages=[ChatMessage(role="user", content="Hi")]),
    err_cfg,
)
# resp.status == "failed", resp.error_type == "rate_limited", resp.provider_attempts == 3
```

---

### 6.4 Deterministic Evaluators

All 6 built-in evaluators register under entry point `opentrace.evaluators` with `family="deterministic"` and strict configuration validation (`validate_config(config)`).

> **Important scoring rule (D-005):** Failed model inference (`output.status != "succeeded"`) always yields `status="not_applicable"` (`score_numeric=None`), never `0.0`. Malformed model output (such as invalid JSON) yields `status="scored"` with `score_numeric=0.0`. Invalid evaluator configuration or oversized inputs yield `status="error"` with `score_numeric=None`.

| Evaluator Name | Metric Key | Summary & Key Options |
|---|---|---|
| **`exact`** (`ExactMatchEvaluator`) | `exact_match` | Exact match against `expected` or `case.reference_output` (non-string objects are serialized with compact `canonical_json`). Options: `expected`, `use_reference_output` (`true`), `case_sensitive` (`true`), `strip_whitespace` (`true`), `normalize_whitespace` (`false`). Returns `not_applicable` when no reference text exists. |
| **`contains`** (`ContainsEvaluator`) | `contains_match` | Substring matching. Options: `substrings` (required non-empty list of non-blank strings), `mode` (`"all"` or `"any"`), `case_sensitive` (`true`), `negate` (`false`). Casefolded duplicate needles are deduplicated. |
| **`regex`** (`RegexEvaluator`) | `regex_match` | Regular expression evaluation. Options: `pattern` (required, max 2000 chars, compiled cleanly at validation without leaking patterns), `flags` (`["IGNORECASE", "MULTILINE", "DOTALL"]`), `match_mode` (`"search"` or `"fullmatch"`), `negate` (`false`), `max_input_chars` (`200000`). |
| **`json_valid`** (`JsonValidEvaluator`) | `structured_output_validity` | Strict JSON parser check. Options: `allow_code_fence` (`false`), `require_type` (`"any"`, `"object"`, `"array"`), `forbid_non_finite` (`true`, rejects `NaN`, `Infinity`, and float overflows like `1e500`). |
| **`json_schema`** (`JsonSchemaEvaluator`) | `structured_output_validity` | Draft 2020-12 JSON Schema conformance. Options: `schema` (fallback Draft 2020-12 schema dict; local `#` `$ref` only, max depth 64), `use_case_schema` (`true` — `case.input.output_schema` takes precedence when present, falling back to `schema`), `allow_code_fence` (`false`), `forbid_non_finite` (`true`). Validates built-in formats with `Draft202012Validator.FORMAT_CHECKER`. Returns `not_applicable` if neither source supplies a schema. |
| **`instruction_check`** (`InstructionCheckEvaluator`) | `instruction_following_score` | Multi-constraint verifier returning `fraction` (mean passed ratio) or `all_or_nothing` (`0.0`/`1.0`) plus `evidence["failed_checks"]`. Options: `min_words`, `max_words`, `min_chars`, `max_chars`, `min_lines`, `max_lines` (counts non-blank lines), `must_start_with`, `must_end_with` (strips outer whitespace unless the affix starts/ends with whitespace), `required_substrings`, `forbidden_substrings`, `required_regexes`, `forbidden_regexes`, `must_be_json`, `max_input_chars` (`200000`), `scoring`. |

Want to build and register your own evaluator plugin? See [`docs/evaluator-authoring.md`](evaluator-authoring.md) and test it with `run_evaluator_contract(...)`.

---

## 7. HTTP REST API & Authentication (`/api/v1`)

Interactive OpenAPI documentation is served at **`GET /api/v1/docs`**, and the machine-readable schema is at **`GET /api/v1/openapi.json`**.

### Authentication Methods

1. **Browser / Session Cookie:** `POST /api/v1/setup` or `POST /api/v1/auth/login` sets:
   - `ot_session` (HTTP-only signed session cookie)
   - `ot_csrf` (readable CSRF cookie)
   For mutating cookie-authenticated requests (`POST`, `PUT`, `PATCH`, `DELETE`), send header `X-CSRF-Token: <ot_csrf value>`.
2. **Bearer API Key (Recommended for CLI / SDK / CI):** Send `Authorization: Bearer otk_<8chars>_<secret>`. Explicit Bearer tokens take precedence over cookies and never require CSRF headers. API keys can be restricted to a single `project_id` and scoped to any combination of `read`, `write`, `ingest`, and `admin`.

### Roles & Scopes

| Role | Default Scopes | Admin Endpoints (`/members`, `/api-keys`) |
|---|---|---|
| `owner` | `read`, `write`, `ingest`, `admin` | Allowed (cookie session only) |
| `admin` | `read`, `write`, `ingest`, `admin` | Allowed (cookie session only; cannot alter owner) |
| `member` | `read`, `write`, `ingest` | Forbidden |
| `viewer` | `read` | Forbidden |

### Implemented Endpoints Reference

#### Health & Discovery

- `GET /api/v1/health/live` — Fast liveness probe (`{"status": "ok"}`, never hits DB/Redis).
- `GET /api/v1/health/ready` — Readiness probe verifying PostgreSQL and Redis (`200` or `503`).
- `GET /api/v1/openapi.json` & `GET /api/v1/docs` — OpenAPI spec and UI.

#### Setup & Session Auth

- `GET /api/v1/setup/status` — `{ "setup_required": bool, "setup_enabled": bool }`.
- `POST /api/v1/setup` — Create first owner & workspace (`bootstrap_token`, `email`, `password` ≥ 12 chars, `display_name`, `workspace_name`).
- `POST /api/v1/auth/login` — Authenticate (`email`, `password`); rate-limited per IP and email.
- `POST /api/v1/auth/logout` — Revoke current session (`204 No Content`).
- `GET /api/v1/auth/me` — Inspect current user, workspace, role, and effective scopes.

#### Members & API Keys (Signed-in Admins Only)

- `GET /api/v1/members` — List workspace members.
- `POST /api/v1/members` — Add member (`email`, `password`, `display_name`, `role`).
- `PATCH /api/v1/members/{user_id}` — Update `role` or `is_active`.
- `GET /api/v1/api-keys` — List API key metadata (never returns secret hashes).
- `POST /api/v1/api-keys` — Mint API key (`name`, `scopes`, optional `project_id`, optional `expires_at`); full `key` returned once.
- `POST /api/v1/api-keys/{key_id}:revoke` — Revoke an API key immediately.
- `POST /api/v1/api-keys/{key_id}:rotate` — Revoke old key and issue replacement (`201`).

#### Projects

- `GET /api/v1/projects?limit=50&cursor=...` — Cursor-paginated project list.
- `POST /api/v1/projects` — Create project (`write` scope; `content_capture_enabled` and `remote_judges_allowed` require `admin` scope).
- `GET /api/v1/projects/{project_id}` — Read project details.
- `PATCH /api/v1/projects/{project_id}` — Update name, description, capture policy, remote-judge policy, slice minimum, or retention days.

#### Artifacts (Binary Upload & Streaming Download)

- `POST /api/v1/artifacts` (`multipart/form-data`, `write` scope) — Upload file (`file`, optional `project_id`, `kind` in `dataset_upload` / `observation_content` / `run_export` / `dataset_export` / `judge_evidence`, optional `media_type`, `sensitive`, `expires_at`). Returns `ArtifactOut` with SHA-256 checksum (`sha256`), byte size, and `download_url`.
- `GET /api/v1/artifacts/{artifact_id}` — Read artifact metadata.
- `GET /api/v1/artifacts/{artifact_id}/content` — Stream artifact bytes (`application/octet-stream` or declared safe media type) with audit trail.

**Upload an artifact with `curl`:**

```bash
curl -fsS -X POST http://localhost:8000/api/v1/artifacts \
  -H "Authorization: Bearer $OPENTRACE_API_KEY" \
  -F "file=@my_cases.jsonl" \
  -F "project_id=01a2c163-d6c6-746d-b50e-7df83f78a2df" \
  -F "kind=dataset_upload"
```

### Error Envelope

Every `4xx`/`5xx` failure uses one consistent schema with an `X-Request-ID` header:

```json
{
  "error": {
    "code": "forbidden",
    "message": "This action needs the `write` scope.",
    "details": {},
    "request_id": "req_0195f8..."
  }
}
```

---

## 8. Configuration & Privacy Environment Variables

Defined in [`apps/server/src/opentrace_server/settings.py`](../apps/server/src/opentrace_server/settings.py) and `.env.example`:

| Variable | Default | Description |
|---|---|---|
| `OPENTRACE_ENV` | `development` | Environment label (`development` or `production`). |
| `OPENTRACE_BASE_URL` | `http://localhost:8000` | Public server URL (also drives cookie `Secure` auto-detection). |
| `OPENTRACE_SECRET_KEY` | *(required in prod)* | Secret signing key generated by `opentrace init`. |
| `OPENTRACE_BOOTSTRAP_TOKEN` | *(unset)* | One-time token enabling `/api/v1/setup`; **remove after setup**. |
| `DATABASE_URL` | `postgresql+psycopg://opentrace@127.0.0.1:54329/opentrace` | SQLAlchemy PostgreSQL connection string. |
| `REDIS_URL` | `redis://127.0.0.1:63799/0` | Redis URL for rate limiting and task broker. |
| `OPENTRACE_STORAGE_BACKEND` | `local` | Artifact storage backend (`local`). |
| `OPENTRACE_STORAGE_PATH` | `.local/artifacts` | Local directory for stored artifact blobs. |
| `OPENTRACE_CONTENT_CAPTURE_DEFAULT` | `false` | Default `content_capture_enabled` value for newly created projects. |
| `OPENTRACE_MAX_UPLOAD_BYTES` | `104857600` (100 MiB) | Maximum allowed artifact upload size. |
| `OPENTRACE_WORKER_CONCURRENCY` | `1` | Worker concurrency setting. |
| `OPENTRACE_LOG_LEVEL` | `INFO` | Application log level. |
| `OPENTRACE_LOG_EXCEPTION_MESSAGES` | `false` | Dev-only flag; keep `false` outside local debugging (D-011). |
| `OPENTRACE_COOKIE_SECURE` | *(derived)* | Unset = `Secure` everywhere except loopback HTTP (`localhost`/`127.0.0.1`). |
| `OPENTRACE_WEB_DIST` | *(unset)* | Path to built SPA directory (`apps/web/dist` locally, `/app/web/dist` in container). |
| `OPENTRACE_DEPENDENCY_TIMEOUT_SECONDS` | `2.0` | Health/dependency probe timeout in seconds. |

---

## 9. Troubleshooting & FAQ

- **Debugging the self-hosted npm launcher (`status`, bootstrap token, logs)**
  Run these commands to verify which URL/PID is running and retrieve the active token expected by `/setup`:
  ```bash
  npx --yes @garvit-821/opentrace@latest status
  grep OPENTRACE_BOOTSTRAP_TOKEN ~/.opentrace/config.env
  npx --yes @garvit-821/opentrace@latest doctor
  tail -n 30 ~/.opentrace/logs/server.log
  ```
- **`"The bootstrap token is not valid"` during `/setup`**
  Ensure you are using the token from `~/.opentrace/config.env` (not an unrelated `./.env` created by `opentrace init`), check `status` to confirm which port/server is answering, and verify setup isn't already completed (`curl -s http://127.0.0.1:8000/api/v1/setup/status`).
- **Clean uninstall or reset of `~/.opentrace` to start fresh**
  ```bash
  npx --yes @garvit-821/opentrace@latest stop
  pkill -f opentrace-server || true
  npm uninstall -g @garvit-821/opentrace   # if installed globally
  rm -rf ~/.opentrace ~/.npm/_npx
  npx --yes @garvit-821/opentrace@latest start
  ```
- **"Setup is disabled until OPENTRACE_BOOTSTRAP_TOKEN is configured"**
  Run `uv run opentrace init --path .env` (or pass `OPENTRACE_BOOTSTRAP_TOKEN` when starting the server) before visiting `/setup`.
- **HTTP `403 csrf_failed` when calling API endpoints with `curl`**
  Cookie sessions (`ot_session`) require `X-CSRF-Token` matching the `ot_csrf` cookie on state-changing methods. For scripts and CI, authenticate with `Authorization: Bearer otk_...` instead so no cookies or CSRF headers are needed.
- **Browser rejects login cookies over plain HTTP LAN IP**
  Cookies automatically require HTTPS (`Secure`) on non-loopback hosts. Serve OpenTrace behind a TLS reverse proxy (recommended) matching `OPENTRACE_BASE_URL`, or set `OPENTRACE_COOKIE_SECURE=false` only on an isolated trusted LAN.
- **`exact` evaluator scores `0.0` on formatted JSON `reference_output`**
  When `case.reference_output` is a `dict` or `list`, `ExactMatchEvaluator` formats the expected target with `canonical_json` (sorted keys, no spaces, e.g. `{"answer":"Paris"}`). Use `json_schema` or `json_valid` when whitespace inside JSON outputs can vary.
- **Running tests against real PostgreSQL & Redis**
  Ensure `python3 tools/devservices.py start` is running, then run `OPENTRACE_REQUIRE_SERVICES=1 uv run pytest -q` (or `make check` / `make py311`).
