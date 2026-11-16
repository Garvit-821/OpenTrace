#!/usr/bin/env python3
"""SessionStart: print a short summary of the checkpoint and graph so a new session resumes correctly."""

from __future__ import annotations

import _common
import eng

MAX_LINES = 40


def summary() -> str:
    root = _common.root()
    graph = eng.load(root)
    tasks = graph["tasks"]
    accepted = sum(t["state"] == "accepted" for t in tasks)
    lines = [
        "OpenTrace engineering state (from .engineering/; follow docs/engineering-protocol.md):",
        "- accepted tasks: {}/{}".format(accepted, len(tasks)),
    ]
    nxt = eng.current_next_action(root)
    if nxt:
        lines.append("- checkpoint next action: " + " ".join(nxt.split())[:400])
    checkpoint = root / ".engineering" / "checkpoint.md"
    if checkpoint.exists() and "INCOMPLETE" in checkpoint.read_text(encoding="utf-8"):
        lines.append("- previous handoff was INCOMPLETE: inspect `git status` before trusting saved state")
    active = [t for t in tasks if t["state"] in ("implementing", "verifying", "needs_reverification")]
    lines += ["- in progress: {} {} ({})".format(t["id"], t["title"], t["state"]) for t in active[:5]]
    lines += ["- ready: {} {}".format(t["id"], t["title"]) for t in eng.ready_tasks(graph)[:5]]
    blocked = [t for t in tasks if t["state"] == "blocked"]
    lines += ["- blocked: {} ({})".format(t["id"], "; ".join(t.get("blockers", []))[:200]) for t in blocked[:5]]
    lines.append("- verify before trusting: python3 tools/eng.py validate --evidence")
    return "\n".join(lines[:MAX_LINES])


if __name__ == "__main__":
    _common.hook_input()
    try:
        print(summary())
    except (OSError, ValueError, KeyError) as exc:  # never break session start
        print("OpenTrace: could not read .engineering state ({})".format(exc))
