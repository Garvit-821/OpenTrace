#!/usr/bin/env python3
"""PreCompact: refresh .engineering/checkpoint.md before context is compacted (keeps the last next action)."""

from __future__ import annotations

import contextlib

import _common
import eng

if __name__ == "__main__":
    data = _common.hook_input()
    with contextlib.suppress(OSError, ValueError, KeyError):  # compaction must never fail because of this
        eng.refresh_checkpoint(
            _common.root(),
            "Refreshed automatically before context compaction ({})".format(data.get("trigger") or "auto"),
            incomplete=False,
        )
