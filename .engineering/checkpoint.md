# Checkpoint

- Written: 2026-11-16T13:27:15Z
- Handoff: INCOMPLETE — work was interrupted mid-task
- Git: `main` at `d3d8750 feat(engineering): add eng.py record to run checks and write evidence` with 0 uncommitted path(s)
- Accepted tasks: 1/72

## Next action

Acceptance batch (run as a bash script; zsh does not word-split $E): invalidate M0-01 (stale only because docs/engineering-protocol.md gained the fingerprint rule), set verifying, 'eng.py record' + accept; then M0-02, M0-03, M0-04, M0-05 (planned -> implementing -> verifying -> record -> accept; all review findings fixed in 31c606c). Then review M0-06..M0-09 and M1-01..M1-03 (implemented and committed), and continue with M1-04.

## In progress

- none

## Ready

- M0-02 Engineering graph tooling
- M0-03 Python workspace
- M0-04 Web workspace

## Notes

- Paused at user request. No background agents running. All review findings so far are resolved and committed.

## Resume

Follow `docs/engineering-protocol.md` §11. Start with `python3 tools/eng.py validate --evidence`.
