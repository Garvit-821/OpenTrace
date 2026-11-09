# Roadmap: what is left

Snapshot written 2026-11-27 for the agent that continues this work. Read [`context.md`](context.md) first.

`.engineering/graph.json` is the authority on task status and acceptance criteria. This file explains the order and the pitfalls. To see live status, run `python3 tools/eng.py report` and open `.engineering/progress.md`. For any task's full acceptance criteria, run `python3 tools/eng.py show <TASK-ID>`.

## Where things stand

- **5 of 72 tasks are accepted** (M0-01 to M0-05). Three of those need their evidence re-recorded because shared files changed later.
- **9 more tasks are built and committed** but not yet accepted (M0-06 to M0-09, M1-01 to M1-05). Seven were reviewed and fixed; two (login/sessions and API keys/members) have not been reviewed.
- **58 tasks are not started.** That is most of the product.
- All gates pass today: 169 Python tests, ruff, mypy, and the web check.

## Do these first, in this order

1. **Re-accept the stale tasks.** Run `python3 tools/eng.py validate --evidence`. It lists M0-01, M0-02 and M0-05 as stale. For each one:
   - `python3 tools/eng.py invalidate <ID>`
   - `python3 tools/eng.py set-state <ID> verifying`
   - `python3 tools/eng.py record <ID> …` with that task's verification commands
   - `python3 tools/eng.py accept <ID>`
2. **Accept M0-06 to M0-09.** They are reviewed and their findings are fixed and tested. One small item is still open on M0-06: `tools/envcheck.py` and `docs/development.md` should point Debian 12 and Ubuntu 22.04 users to the PGDG apt repository for PostgreSQL 16 and to packages.redis.io for Redis 7, because the default repositories are too old. Fix that, then record and accept.
3. **Accept M1-01, M1-02 and M1-03.** Reviewed, with findings fixed and tested.
4. **Get M1-04 and M1-05 reviewed** (independent, read-only reviewer, `ponytail-review` method), fix what it finds, then accept:
   - M1-04 is setup, login, logout, sessions and CSRF: `api/auth.py`, `api/deps.py`, `services/auth.py`.
   - M1-05 is API keys, scopes and members: `api/api_keys.py`, `api/members.py`, `services/api_keys.py`, `services/members.py`.
5. **Continue with M1-06** (projects API), then the rest of M1 in order.

## Milestone order

```text
M0 → M1 → M2 → M3
          M2 → M4
     M3 + M4 → M5
     M1 + M4 → M6
M3 + M5 + M6 → M7 → M8 → M9
```

M3 and M4 both follow M2 and could run in parallel, but they both add database migrations. Run them one after the other so the migration chain stays linear.

## Every task, with today's status

### M0 · Contract, repository, and harness (5/9 accepted)

| Task | What | Status today |
|---|---|---|
| M0-01 | Contract documents | accepted (evidence stale: re-record) |
| M0-02 | Engineering graph tooling | accepted (evidence stale: re-record) |
| M0-03 | Python workspace | accepted |
| M0-04 | Web workspace | accepted |
| M0-05 | Development entry points and CI | accepted (evidence stale: re-record) |
| M0-06 | Environment checks and Docker-free dev services | built, reviewed, findings fixed; one small doc item open (see below); not yet accepted |
| M0-07 | Continuation supervisor | built, reviewed, all findings fixed with tests; not yet accepted |
| M0-08 | Project hooks | built, reviewed, all findings fixed with tests; not yet accepted |
| M0-09 | Governance documents | built, reviewed, finding fixed; not yet accepted |

### M1 · Secure foundation (0/11 accepted)

| Task | What | Status today |
|---|---|---|
| M1-01 | Core foundations: ids, canonical hashing, shared schemas | built, reviewed, findings fixed with tests; not yet accepted |
| M1-02 | Server application skeleton and health | built, reviewed, findings fixed with tests; not yet accepted |
| M1-03 | Database foundation and identity schema | built, reviewed, findings fixed (migration 4ba753660e97); not yet accepted |
| M1-04 | Owner bootstrap, sessions, CSRF and audit | built with tests (17 passing); **not yet reviewed** |
| M1-05 | API keys and principal authorization | built with tests (22 passing); **not yet reviewed** |
| M1-06 | Projects API and settings | not started |
| M1-07 | Artifact storage boundary | not started |
| M1-08 | SDK client foundation and CLI skeleton | not started |
| M1-09 | Dashboard shell: setup, login, projects | not started |
| M1-10 | Compose deployment and containers | not started |
| M1-11 | Browser end-to-end foundation | not started |

### M2 · First persisted evaluation workflow (0/11 accepted)

| Task | What | Status today |
|---|---|---|
| M2-01 | Core evaluation domain and protocols | not started |
| M2-02 | Fake adapter, adapter registry and contract kit | not started |
| M2-03 | Deterministic evaluators and evaluator registry | not started |
| M2-04 | Model registry API | not started |
| M2-05 | Dataset import, versioning and export API | not started |
| M2-06 | Prompt and evaluator management API | not started |
| M2-07 | Experiments and run creation | not started |
| M2-08 | Worker execution with Celery | not started |
| M2-09 | Metric aggregation and result queries | not started |
| M2-10 | Run export bundle | not started |
| M2-11 | Dashboard: datasets, models, runs, run detail | not started |

### M3 · Trustworthy comparisons and gates (0/8 accepted)

| Task | What | Status today |
|---|---|---|
| M3-01 | Refusal heuristic evaluator | not started |
| M3-02 | Refusal, structured-output and instruction metrics | not started |
| M3-03 | Comparison engine | not started |
| M3-04 | Regression decision engine | not started |
| M3-05 | Comparisons API | not started |
| M3-06 | Regression policies and checks API | not started |
| M3-07 | CLI compare and gate | not started |
| M3-08 | Comparison and gate dashboard | not started |

### M4 · Failure recovery (0/4 accepted)

| Task | What | Status today |
|---|---|---|
| M4-01 | Scheduler: outbox dispatch and re-queue | not started |
| M4-02 | Leases, heartbeats, fencing and stale recovery | not started |
| M4-03 | Cancellation, retries and rescoring | not started |
| M4-04 | Resource limits and artifact-write recovery | not started |

### M5 · Real adapters and optional judging (0/5 accepted)

| Task | What | Status today |
|---|---|---|
| M5-01 | Egress policy for remote endpoints | not started |
| M5-02 | Ollama adapter | not started |
| M5-03 | OpenAI-compatible adapter | not started |
| M5-04 | Transformers adapter | not started |
| M5-05 | LLM-as-judge evaluator | not started |

### M6 · Observation SDK (0/4 accepted)

| Task | What | Status today |
|---|---|---|
| M6-01 | Observation ingestion API | not started |
| M6-02 | SDK management methods and observation recorder | not started |
| M6-03 | Observation query API | not started |
| M6-04 | Privacy verification suite | not started |

### M7 · Complete product interfaces (0/9 accepted)

| Task | What | Status today |
|---|---|---|
| M7-01 | Dashboard: models and prompts | not started |
| M7-02 | Dashboard: datasets and evaluators | not started |
| M7-03 | Dashboard: experiments and full run detail | not started |
| M7-04 | Dashboard: observability | not started |
| M7-05 | Dashboard: regression policies and settings | not started |
| M7-06 | Project home and workspace selector | not started |
| M7-07 | CLI parity | not started |
| M7-08 | Retention and project deletion | not started |
| M7-09 | Full workflow end-to-end | not started |

### M8 · Compatibility, accessibility, and operation (0/7 accepted)

| Task | What | Status today |
|---|---|---|
| M8-01 | Accessibility | not started |
| M8-02 | Responsive layouts | not started |
| M8-03 | Translation readiness and mixed-direction content | not started |
| M8-04 | Pagination bounds and interrupted requests | not started |
| M8-05 | Backup and restore | not started |
| M8-06 | Performance measurement | not started |
| M8-07 | Cross-platform install docs and test matrix | not started |

### M9 · Release candidate (0/4 accepted)

| Task | What | Status today |
|---|---|---|
| M9-01 | Documentation set | not started |
| M9-02 | Release artifacts and scanning | not started |
| M9-03 | Repository audit | not started |
| M9-04 | Release acceptance | not started |

## Notes for the milestones ahead

**M1 (rest): projects, artifacts, SDK foundation, dashboard shell, Compose, browser tests**
- M1-06 projects: follow the tenant pattern in `db/models/projects.py`. Capture and remote-judge settings are admin-only and audited.
- M1-07 artifacts: storage keys must never contain user-controlled path parts. Write atomically (temp file, then rename).
- M1-08 SDK and CLI: the `opentrace` entry point is not declared yet. Add it to `packages/sdk/pyproject.toml` when the CLI module exists. `opentrace init` must generate `OPENTRACE_SECRET_KEY` and `OPENTRACE_BOOTSTRAP_TOKEN`.
- M1-09 dashboard: types come from `apps/server/openapi.json` through `openapi-typescript`. All strings go through `t()` and `src/i18n/en.json` from the first screen (D-017).
- M1-10 Compose: cannot be run on this machine (no Docker). Write it, validate what can be validated, and record it as unverified.
- M1-11 browser tests: Playwright browsers are not installed yet. Installing Chromium is a ~150 MB download; that is expected for this task.

**M2: the first full evaluation run**
- M2-01 domain models: models that carry content (cases, outputs) must set pydantic's `hide_input_in_errors=True`, so validation errors never contain values.
- M2-07 run creation: the run request may only narrow the experiment (D-009). The manifest, the run targets, the run items, the initial evaluation execution and one outbox row are all written in one transaction.
- M2-08 worker: Celery prints exception messages for failed tasks. Catch every exception inside the task body and log it through the safe logger, or content can reach the logs. The Redis result backend stays disabled. Tests will need per-session queue names, like the per-session database.
- M2-09 metrics: implement the counting invariant in D-005 as code assertions and property tests. `error_rate` is the one special case.

**M3: comparisons and gates**
- The comparison and regression engines are pure functions in `packages/core`. Test them exhaustively there before any API work. D-007 is the specification, rule by rule.
- The CLI takes `RUN_ID[:TARGET_LABEL]`. Exit codes are 0 pass, 1 fail, 2 warn or inconclusive, 3 error.

**M4: recovery**
- Leases, heartbeats and fencing are specified in D-010. The lease columns already exist on `project_deletions` (`LeaseColumns` mixin); reuse the mixin.
- Test with real process kills (`SIGKILL` on a worker subprocess), not mocks.

**M5: real adapters and the judge**
- The Ollama adapter and the OpenAI-compatible adapter can both be smoke-tested locally against Ollama with `qwen3.5:2b` (Ollama also serves an OpenAI-compatible endpoint).
- The Transformers adapter can only be tested with mocks here unless the owner agrees to install torch.
- Local versus remote endpoints are classified at connect time on the resolved address (D-011). This is the defence against DNS rebinding.

**M6 to M9**
- M6: the SDK's `capture_content` default is `False`. The server decides; the SDK can never force capture on.
- M7: every visible dashboard action must work against the real API. No placeholder screens.
- M8: accessibility target is WCAG 2.2 AA. Responsive checks run at 360, 768 and 1440 px and must be recorded as emulation, not real devices.
- M9: release acceptance needs the owner's sign-off on the demo dataset labels (D-014).

## What cannot be verified on this machine

Record these as unverified in the evidence; never mark them passed.

| Item | Why | What unblocks it |
|---|---|---|
| Docker Compose deployment | Docker is not installed | Owner installs Docker Desktop or OrbStack |
| Linux x86_64 and Windows WSL2 hosts | Only a Mac is available | CI on GitHub (Linux), a WSL2 machine |
| GitHub Actions workflows | Never run on GitHub yet | The first push that triggers CI |
| NVIDIA/CUDA inference | No such hardware | Optional; stays unverified |
| Real Transformers inference | torch not installed | Owner agrees to install it |
| Real phones and tablets | None attached | Owner tests by hand, or it stays emulation-only |

## Things only the owner can do

- Turn on **private vulnerability reporting** in the GitHub repository settings (Settings → Security). `SECURITY.md` tells reporters to use it, and it is off by default.
- Review and sign off the demo dataset labels before release (D-014).
- Decide on the final product and package names. The current ones are provisional and not cleared (D-020).
- Push commits. Agents never push.

## Resume prompt for an agent

```text
Continue OpenTrace. Read context.md, ROADMAP.md, CLAUDE.md and docs/engineering-protocol.md.
Run `python3 tools/eng.py validate --evidence` and `git status` before trusting saved state.
Start with the "Do these first" list in ROADMAP.md, then take the next ready task
(`python3 tools/eng.py ready`) and follow the implement → verify → review → repair →
commit → record → accept loop. Keep every gate green (`make check`). Never weaken a test
or mark something verified that you could not run. Commit locally; never push.
```
