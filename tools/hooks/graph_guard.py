#!/usr/bin/env python3
"""PostToolUse(Edit|Write|Bash): if .engineering/graph.json may have been edited, report validation errors."""

from __future__ import annotations

import sys

import _common
import eng


def touches_graph(tool_input: dict) -> bool:
    path = str(tool_input.get("file_path") or "").replace("\\", "/")
    # Shell edits (sed -i, heredocs, scripts) bypass Edit/Write, so any command naming the file is checked.
    return path.endswith(".engineering/graph.json") or "graph.json" in str(tool_input.get("command") or "")


def main() -> int:
    data = _common.hook_input()
    tool_input = data.get("tool_input")
    if not isinstance(tool_input, dict) or not touches_graph(tool_input):
        return 0
    root = _common.root()
    try:
        errors = eng.validate(eng.load(root), root)
    except Exception as exc:  # a malformed graph must reach the agent as a finding, not crash the hook
        errors = ["graph.json could not be validated: {}: {}".format(type(exc).__name__, exc)]
    if not errors:
        return 0
    sys.stderr.write("The edit left .engineering/graph.json invalid; fix it (prefer tools/eng.py):\n")
    sys.stderr.write("\n".join("- " + e for e in errors[:20]) + "\n")
    return 2  # exit 2: stderr is fed back to Claude


if __name__ == "__main__":
    sys.exit(main())
