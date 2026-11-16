#!/usr/bin/env python3
"""Stand-in for `claude -p` in supervisor tests. Each call consumes one mode from FAKE_CLAUDE_SCRIPT."""

import json
import os
import subprocess
import sys
import time
from pathlib import Path

script = Path(os.environ["FAKE_CLAUDE_SCRIPT"])
modes = script.read_text().split()
mode = modes[0] if modes else "noop"
script.write_text("\n".join(modes[1:]))
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(json.dumps({"argv": sys.argv[1:], "child_env": os.environ.get("OPENTRACE_SUPERVISOR_CHILD")}) + "\n")

if mode == "progress":
    subprocess.run(["git", "commit", "-q", "--allow-empty", "-m", "fake progress"], check=True)
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "did a task"}))
elif mode == "sleep":
    time.sleep(120)
elif mode == "denied":
    print(
        json.dumps(
            {
                "type": "result",
                "subtype": "success",
                "is_error": False,
                "result": "blocked",
                "permission_denials": [{"tool_name": "Bash", "tool_input": {"command": "rm -rf x"}}],
            }
        )
    )
elif mode == "auth":
    print(
        json.dumps(
            {"type": "result", "subtype": "error", "is_error": True, "result": "Invalid API key · Please run /login"}
        )
    )
    sys.exit(1)
else:
    print(json.dumps({"type": "result", "subtype": "success", "is_error": False, "result": "nothing to do"}))
