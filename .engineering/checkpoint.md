# Checkpoint

- Written: 2026-12-28T23:12:32Z
- Handoff: clean
- Git: `main` at `78fe59b chore(engineering): accept M1-06 and refresh M1-02/M1-04 evidence` with 17 uncommitted path(s)
- Accepted tasks: 16/72

## Next action

Start M1-08 SDK client foundation and CLI skeleton (ready: M1-08, M1-09, M2-01)

## In progress

- none

## Ready

- M1-08 SDK client foundation and CLI skeleton
- M1-09 Dashboard shell: setup, login, projects
- M2-01 Core evaluation domain and protocols

## Notes

- Accepted M1-07 Artifact storage boundary (16/72 total); refreshed M1-02, M1-03, M1-05, M1-06.
- All gates green: 206 Python tests, ruff, mypy, web check, strict graph validation.

## Uncommitted

- ` M .engineering/evidence/M1-02.json`
- ` M .engineering/evidence/M1-03.json`
- ` M .engineering/evidence/M1-05.json`
- ` M .engineering/evidence/M1-06.json`
- ` M .engineering/graph.json`
- ` M .engineering/progress.md`
- ` M .engineering/requirements.md`
- ` M apps/server/openapi.json`
- ` M apps/server/src/opentrace_server/api/deps.py`
- ` M apps/server/src/opentrace_server/app.py`
- ` M apps/server/src/opentrace_server/services/projects.py`
- ` M apps/server/tests/conftest.py`
- `?? .engineering/evidence/M1-07.json`
- `?? apps/server/src/opentrace_server/api/artifacts.py`
- `?? apps/server/src/opentrace_server/services/artifacts.py`
- `?? apps/server/src/opentrace_server/storage/`
- `?? apps/server/tests/test_artifacts.py`

## Resume

Follow `docs/engineering-protocol.md` §11. Start with `python3 tools/eng.py validate --evidence`.
