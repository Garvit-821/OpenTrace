# Checkpoint

- Written: 2026-12-11T20:38:35Z
- Handoff: clean
- Git: `main` at `a16ab59 chore(engineering): accept M0-06..M0-09 and M1-01..M1-05 with verified evidence` with 13 uncommitted path(s)
- Accepted tasks: 15/72

## Next action

Start M1-07 Artifact storage boundary (other ready tasks: M1-08, M1-09, M2-01)

## In progress

- none

## Ready

- M1-07 Artifact storage boundary
- M1-08 SDK client foundation and CLI skeleton
- M1-09 Dashboard shell: setup, login, projects
- M2-01 Core evaluation domain and protocols

## Notes

- Accepted M1-06 Projects API and settings (15/72 total); re-accepted M1-02 and M1-04.
- All gates green: 189 Python tests, ruff, mypy, web check, strict graph validation.

## Uncommitted

- ` M .engineering/evidence/M1-02.json`
- ` M .engineering/evidence/M1-04.json`
- ` M .engineering/graph.json`
- ` M .engineering/progress.md`
- ` M .engineering/requirements.md`
- ` M apps/server/openapi.json`
- ` M apps/server/src/opentrace_server/app.py`
- ` M apps/server/src/opentrace_server/services/auth.py`
- `?? .engineering/evidence/M1-06.json`
- `?? apps/server/src/opentrace_server/api/pagination.py`
- `?? apps/server/src/opentrace_server/api/projects.py`
- `?? apps/server/src/opentrace_server/services/projects.py`
- `?? apps/server/tests/test_projects.py`

## Resume

Follow `docs/engineering-protocol.md` §11. Start with `python3 tools/eng.py validate --evidence`.
