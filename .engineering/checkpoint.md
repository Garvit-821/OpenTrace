# Checkpoint

- Written: 2026-11-26T21:58:28Z
- Handoff: clean
- Git: `main` at `c943274 docs: add roadmap of remaining work` with 0 uncommitted path(s)
- Accepted tasks: 5/72

## Next action

Follow 'Do these first' in ROADMAP.md: (1) re-record and re-accept stale M0-01, M0-02, M0-05; (2) fix the Debian/Ubuntu remedy pointers, then accept M0-06..M0-09; (3) accept M1-01..M1-03; (4) get M1-04 and M1-05 independently reviewed, fix, accept; (5) continue with M1-06 projects API.

## In progress

- none

## Ready

- M0-06 Environment checks and Docker-free dev services
- M0-07 Continuation supervisor
- M0-08 Project hooks
- M0-09 Governance documents
- M1-01 Core foundations: ids, canonical hashing, shared schemas

## Notes

- Handoff to another agent on 2026-11-27: read context.md and ROADMAP.md first.
- All gates green at handoff: 169 Python tests, ruff, mypy, web check. Working tree clean.
- Workstation-specific commit instructions are in .local/handoff-private.md (untracked).

## Resume

Follow `docs/engineering-protocol.md` §11. Start with `python3 tools/eng.py validate --evidence`.
