# Development setup

OpenTrace develops without Docker. PostgreSQL and Redis run from the host under `.local/`. Docker Compose is the self-hosting path (see `docs/self-hosting.md`), and it is verified separately.

## 1. Check prerequisites

```bash
python3 tools/envcheck.py        # add --json for machine-readable output
```

Every line reads `OK`, `MISSING` (required; the line below it gives the exact remedy) or `UNVERIFIED` (optional: Docker, Ollama, GPU, the Claude CLI). The command exits non-zero only when a required item is missing.

| Requirement | macOS (Apple Silicon or Intel) | Debian/Ubuntu and Windows via WSL2 |
|---|---|---|
| uv | `brew install uv` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` (review the script first) |
| Python 3.12 and 3.11 | `uv python install 3.12 3.11` | same |
| Node.js ≥ 22.12 (24 LTS recommended) | `nvm install 24` | `nvm install 24` |
| pnpm | `corepack enable pnpm` | same |
| PostgreSQL ≥ 16 | `brew install postgresql@16` | `sudo apt install postgresql-16` (enable the [PGDG apt repository](https://apt.postgresql.org/) on Debian 12 / Ubuntu 22.04; default repos are < 16) |
| Redis ≥ 7 | `brew install redis` | `sudo apt install redis-server` (use the [packages.redis.io](https://packages.redis.io/) apt repository on Debian 12 / Ubuntu 22.04; default Ubuntu 22.04 repo is < 7) |

On WSL2, keep the repository on the Linux filesystem (for example `~/src/opentrace`), not under `/mnt/c`. File watching and PostgreSQL permissions are unreliable on the Windows mount. Distribution packages may also start system-wide PostgreSQL and Redis services. They use the default ports, while the development services below use their own ports, so they do not conflict.

## 2. Install and start services

```bash
make install                      # uv sync --all-packages + pnpm install --frozen-lockfile
python3 tools/devservices.py start
python3 tools/devservices.py status
python3 tools/devservices.py env  # connection URLs for your shell or .env
```

- PostgreSQL listens on `127.0.0.1:54329`, with databases `opentrace` and `opentrace_test`. Redis listens on `127.0.0.1:63799`.
- Both bind to loopback only.
- PostgreSQL uses trust authentication on loopback, which is suitable for development only and never for a deployment.
- Override the location with `OPENTRACE_DEVSERVICES_DIR` and the ports with `OPENTRACE_DEV_PG_PORT` and `OPENTRACE_DEV_REDIS_PORT`.
- `python3 tools/devservices.py stop` shuts both down. Data in `.local/` persists until you delete it.

Tests read `OPENTRACE_TEST_DATABASE_URL` and `OPENTRACE_TEST_REDIS_URL`, and default to the services above.

## 3. Everyday commands

```bash
make check     # ruff, ruff format --check, mypy, pytest, web lint/typecheck/test/build, graph validation
make py311     # the test suite on the oldest supported Python, in .venv-3.11
make fmt       # apply Python and web formatting
```

Hooks and `tools/` run on the system `python3`, which only needs 3.9. The application packages need Python ≥ 3.11.

## 4. Engineering workflow

Work follows `docs/engineering-protocol.md`. The task graph, evidence and checkpoint live in `.engineering/`:

```bash
python3 tools/eng.py ready
python3 tools/eng.py validate --evidence
python3 tools/eng.py checkpoint --next "<exact next action>"
```

## Claude Code hooks

`.claude/settings.json` registers four project hooks (`tools/hooks/`). Each one is fast (under 2 s) and uses only the standard library:

| Event | What it does |
|---|---|
| SessionStart | Prints the accepted-task count, the checkpoint's next action, in-progress, ready and blocked tasks. |
| PostToolUse (Edit, Write) | When `.engineering/graph.json` was edited by hand, reports validation errors back to the agent. |
| PreCompact | Refreshes `.engineering/checkpoint.md`, keeping the last recorded next action. |
| Stop | Blocks stopping once if the graph changed after the last checkpoint. It never blocks twice in a row, and any newer checkpoint (including `--incomplete`) lets the session stop. |

Expensive verification stays in `make check` and CI, never in hooks.

## Continuation

`tools/supervisor.py` resumes work across Claude Code process exits. It runs one `claude -p` child session at a time within explicit budgets:

```bash
python3 tools/supervisor.py                                   # defaults: 8 sessions, 240 minutes
python3 tools/supervisor.py --max-sessions 4 --max-minutes 120 --max-budget-usd 20
```

- **Children and logs:** each child gets the resume prompt from `docs/engineering-protocol.md` §11 and the remaining budget. Its JSON result is logged to `.engineering/supervisor-logs/` (ignored by git).
- **Permissions:** children use `--permission-mode auto` by default. Pass another mode explicitly if you want one. `bypassPermissions` is always refused.
- **Stop rules:** the supervisor stops when:
  - the session or time budget runs out
  - you press Ctrl-C or send SIGTERM
  - a child is denied a permission
  - authentication or billing fails
  - task `M9-04` is accepted
  - two child sessions in a row make no verified progress (no newly accepted task and no new commit)
- **On exit:** it writes `.engineering/checkpoint.md`, marking the handoff incomplete when work was cut short, and releases `.engineering/supervisor.lock`.
- **Concurrency:** a second supervisor, or one started inside a supervised child, refuses to run. Do not run it while an interactive session is working in the repository.

**Resume later:** run the same command again. Interactively, open Claude Code in the repository and paste the resume prompt from `docs/engineering-protocol.md` §11.
