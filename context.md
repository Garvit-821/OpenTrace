# Context for the next agent

Read this first, then [`ROADMAP.md`](ROADMAP.md). It explains what OpenTrace is, what exists today, and how to work in this repository without breaking its rules. Written 2026-11-27.

## 1. What this project is

OpenTrace is a self-hosted tool for testing and monitoring LLM behaviour. A user runs the same fixed test suite against a base model and a changed model, sees which cases changed, and gates releases in CI. The full specification is in `docs/`:

| File | What it holds |
|---|---|
| `docs/PRD.md` | The product baseline. **Never edit it**: it must stay byte-identical to the original. |
| `docs/decisions.md` | Dated decisions D-001 to D-022. They override the PRD where the two disagree. |
| `docs/architecture.md` | The data model, state machines, flows and API surface. Keep it in sync with the code. |
| `docs/engineering-protocol.md` | How work is done: the implement → verify → review → repair → commit loop. |
| `CLAUDE.md` | The short list of invariants and working rules. |

The decisions went through four rounds of independent review. Treat them as settled unless you find a real contradiction.

## 2. What exists today

**Everything below is committed, and all checks pass on macOS (Apple M5): 169 Python tests, ruff, mypy, and the web lint, typecheck, test and build.**

- **Engineering harness (milestone M0):**
  - `tools/eng.py`: the task graph tool. It validates the graph, records evidence, and accepts tasks.
  - `tools/envcheck.py`: reports which prerequisites are installed.
  - `tools/devservices.py`: runs PostgreSQL and Redis locally, without Docker.
  - `tools/supervisor.py`: runs unattended Claude Code sessions within a time and session budget.
  - `tools/hooks/` and `.claude/settings.json`: four Claude Code hooks.
  - CI workflows, `Makefile`, and governance docs.
- **Core package** (`packages/core`): UUIDv7 IDs, canonical JSON hashing, and the shared error and page schemas.
- **Server** (`apps/server`):
  - Settings, the app factory, and the error envelope with request IDs.
  - Logging that keeps content and secrets out.
  - Health endpoints.
  - The database layer with two migrations.
  - First-run owner setup, login and logout with cookie sessions and CSRF protection.
  - API keys (create, revoke, rotate) and member management with roles.
- **Web** (`apps/web`): only the Vite + React + TypeScript skeleton. No screens yet.
- **Adapters, evaluators, SDK** (`packages/adapters`, `packages/evaluators`, `packages/sdk`): empty package skeletons.

**Not built yet:** projects, artifacts, models, datasets, prompts, evaluators, runs, the worker, comparisons, regression gates, observations, the dashboard, the SDK and the CLI. That is most of the product. See `ROADMAP.md`.

## 3. How to run things

```bash
python3 tools/envcheck.py              # what is installed and what is missing
make install                           # Python (uv) and web (pnpm) dependencies
python3 tools/devservices.py start     # PostgreSQL on 54329, Redis on 63799
make check                             # every gate: ruff, mypy, pytest, web check, graph validation
make openapi                           # regenerate apps/server/openapi.json after any API change
python3 tools/eng.py ready             # tasks that can start
```

Database migrations:

```bash
DATABASE_URL=postgresql+psycopg://opentrace@127.0.0.1:54329/opentrace uv run opentrace-server migrate upgrade
uv run opentrace-server migrate revision -m "what changed"    # autogenerate, then review by hand
```

## 4. The task graph

- `.engineering/graph.json` holds 72 tasks across milestones M0 to M9, with dependencies and acceptance criteria. It is the only place task status lives.
- Change it only through `tools/eng.py`. A hook validates the graph after edits.
- A task is **accepted** only with evidence. The sequence is:

```bash
python3 tools/eng.py set-state M1-04 implementing --owner <you>
python3 tools/eng.py set-state M1-04 verifying
python3 tools/eng.py record M1-04 --reviewer "independent agent" --must-fix-open 0 \
    --check "uv run pytest apps/server/tests/test_auth.py -q" --finding "what review found and how it was fixed"
python3 tools/eng.py accept M1-04
python3 tools/eng.py report            # regenerates progress.md and requirements.md
```

- `record` runs the commands for real and stores a fingerprint of the task's files. `accept` refuses if any of those files changed afterwards.
- A task cannot move forward until every task it depends on is accepted. Accept in dependency order.
- When shared files change later, `python3 tools/eng.py validate --evidence` lists accepted tasks as stale. Re-record and re-accept them.

## 5. Rules that are easy to break

These come from the decisions and from bugs that reviews already caught.

**Privacy and security**
- Never log or return submitted values, prompts, model outputs or dataset rows.
- Logs carry exception types, stack frames and SQLSTATE codes, not exception messages (D-011).
- Validation errors never echo input.
- Secrets are stored only as `env:NAME` or `file:/path` references. API responses expose `secret_ref_set: true|false`, never the reference.
- A resource in another workspace returns **404**, never 403.

**Database**
- Every project-owned table has `workspace_id` and `project_id`, declares `UNIQUE (project_id, id)`, and references other project rows with composite foreign keys (D-012). See `db/models/projects.py` for the pattern.
- Alembic autogenerate does **not** detect CHECK constraints. Add them to the migration by hand. A test in `test_migrations.py` inserts every enum value, so it catches a missed one.

**Correctness of metrics and gates**
- Rates divide by the `scored` count and always report coverage. A missing value is `null`, never 0 (D-005).
- Regression outcomes follow the nine ordered rules in D-007 exactly.
- Metric identity is `(evaluator_version_id, metric_key)`. Never merge on the key alone (D-008).

**Tests**
- pytest runs in importlib mode, so test files **cannot** `import conftest`. Share helpers through fixtures (see `make_settings`, `make_app`, `bearer` in `apps/server/tests/conftest.py`).
- Each pytest session creates its own database. Use the `db`, `api`, `owner`, `make_app`, `login_as` and `new_client` fixtures. Never connect to a fixed test database.
- A mock proves only the mocked contract. Missing hardware or services means "unverified", never "passed".

**Tooling**
- Files in `tools/` and `tools/hooks/` must run on Python 3.9 (the hooks use the system `python3`).
- `ruff format` must never touch Markdown (configured), because it once rewrote a code block inside the PRD.
- TypeScript stays on 5.9. `openapi-typescript` needs its compiler API, which TypeScript 7 does not provide.
- pnpm ignores packages published less than 7 days ago (`minimumReleaseAge`). Use ranges, not the newest exact version.
- Shell: this machine uses zsh, which does not word-split variables. Write multi-step command sequences as a `bash` script.

**Commits**
- Conventional subjects (`feat(server): …`, `fix(core): …`, `test: …`, `docs: …`).
- One focused change per commit.
- **No AI attribution lines of any kind, never change the git author, and never push.** The owner pushes.
- This workstation has extra commit instructions in `.local/handoff-private.md` (not tracked). Read it before your first commit.

## 6. This workstation

- macOS on Apple Silicon (M5, 16 GB). uv, pnpm (via corepack), PostgreSQL 16 and Redis are installed through Homebrew.
- **No Docker.** The Compose deployment, Linux and WSL2 checks cannot be verified here. Record them as unverified; do not claim them.
- Ollama is installed with the local model `qwen3.5:2b`. Never use Ollama models tagged `cloud`: they are remote and may cost money.
- torch and transformers are not installed. Do not install them without asking the owner.
- The repository path contains spaces. Quote it.

## 7. Review practice that worked

Each task was reviewed by a separate read-only agent using the `ponytail-review` skill, with instructions to give a concrete failing case for every finding. This caught real defects every time (for example, tracebacks leaking SQL parameters, and a supervisor that skipped its checkpoint on a second Ctrl-C). Keep doing it, and re-review after large fixes.

The Ponytail skill (`~/.claude/skills/ponytail*`) is installed and expected at "full" level: the smallest complete change, with a test for any non-trivial logic.
