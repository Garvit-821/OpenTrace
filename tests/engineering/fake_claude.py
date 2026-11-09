#!/usr/bin/env python3
"""Stand-in for `claude -p` in supervisor tests. Each call consumes one mode from FAKE_CLAUDE_SCRIPT."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

script = Path(os.environ["FAKE_CLAUDE_SCRIPT"])
modes = script.read_text().split()
mode = modes[0] if modes else "noop"
script.write_text("\n".join(modes[1:]))
with open(os.environ["FAKE_CLAUDE_LOG"], "a") as log:
    log.write(
        json.dumps(
            {"argv": sys.argv[1:], "child_env": os.environ.get("OPENTRACE_SUPERVISOR_CHILD"), "pid": os.getpid()}
        )
        + "\n"
    )


def commit(path: str, text: str) -> None:
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a") as fh:
        fh.write(text)
    subprocess.run(["git", "add", path], check=True)
    subprocess.run(["git", "commit", "-q", "-m", "fake: " + path], check=True)


OK = {"type": "result", "subtype": "success", "is_error": False}
if mode == "progress":
    commit("work.txt", "implemented something\n")
    print(json.dumps(dict(OK, result="did a task")))
elif mode == "checkpoint":  # only records state: must not count as progress
    commit(".engineering/checkpoint.md", "still blocked\n")
    print(json.dumps(dict(OK, result="blocked, checkpointed")))
elif mode == "sleep":
    time.sleep(120)
elif mode == "ignore_term":  # a child that is slow to stop
    signal.signal(signal.SIGTERM, signal.SIG_IGN)
    time.sleep(120)
elif mode == "denied":
    print(json.dumps(dict(OK, result="blocked", permission_denials=[{"tool_name": "Bash", "tool_input": {}}])))
elif mode == "denied_then_stderr":  # a late warning on stderr must not hide the result
    print(json.dumps(dict(OK, result="blocked", permission_denials=[{"tool_name": "Write", "tool_input": {}}])))
    sys.stdout.flush()
    print("warning: something unrelated", file=sys.stderr)
elif mode == "auth":
    print(
        json.dumps(
            {"type": "result", "subtype": "error", "is_error": True, "result": "Invalid API key · Please run /login"}
        )
    )
    sys.exit(1)
else:
    print(json.dumps(dict(OK, result="nothing to do")))
