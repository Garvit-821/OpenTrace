#!/usr/bin/env python3
"""Stop: block once if the task graph changed after the last checkpoint, so state is handed off.

Never blocks twice in a row (stop_hook_active), and allows stopping once any checkpoint
(including an explicit `--incomplete` handoff) is newer than the graph.
"""

from __future__ import annotations

import json
import sys

import _common


def decision(data: dict) -> dict:
    if data.get("stop_hook_active"):
        return {}
    eng_dir = _common.root() / ".engineering"
    graph, checkpoint = eng_dir / "graph.json", eng_dir / "checkpoint.md"
    if not graph.exists():
        return {}
    if checkpoint.exists() and checkpoint.stat().st_mtime >= graph.stat().st_mtime:
        return {}
    return {
        "decision": "block",
        "reason": (
            "The task graph changed after the last checkpoint. Run `python3 tools/eng.py checkpoint --next "
            '"<exact next action>"` (add --incomplete if work stopped mid-task), then stop.'
        ),
    }


if __name__ == "__main__":
    out = decision(_common.hook_input())
    if out:
        print(json.dumps(out))
    sys.exit(0)
