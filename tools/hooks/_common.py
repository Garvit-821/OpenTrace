"""Shared helpers for project hooks: locate the repository and read the hook's JSON input."""

from __future__ import annotations

import json
import os
import sys
from pathlib import Path

TOOLS = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(TOOLS))


def root() -> Path:
    return Path(os.environ.get("CLAUDE_PROJECT_DIR") or TOOLS.parent)


def hook_input() -> dict:
    try:
        data = json.load(sys.stdin)
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}
