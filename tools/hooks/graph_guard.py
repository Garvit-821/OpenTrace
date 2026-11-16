#!/usr/bin/env python3
"""PostToolUse(Edit|Write|MultiEdit): if .engineering/graph.json was edited, report validation errors to Claude."""

from __future__ import annotations

import sys

import _common
import eng


def main() -> int:
    data = _common.hook_input()
    path = str((data.get("tool_input") or {}).get("file_path") or "")
    if not path.replace("\\", "/").endswith(".engineering/graph.json"):
        return 0
    root = _common.root()
    try:
        errors = eng.validate(eng.load(root), root)
    except (OSError, ValueError) as exc:
        errors = ["graph.json is unreadable: {}".format(exc)]
    if not errors:
        return 0
    sys.stderr.write("The edit left .engineering/graph.json invalid; fix it (prefer tools/eng.py):\n")
    sys.stderr.write("\n".join("- " + e for e in errors[:20]) + "\n")
    return 2  # exit 2: stderr is fed back to Claude


if __name__ == "__main__":
    sys.exit(main())
