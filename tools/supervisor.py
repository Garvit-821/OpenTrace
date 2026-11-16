#!/usr/bin/env python3
"""Bounded continuation supervisor: run one `claude -p` child session at a time until done.

Each child resumes from .engineering/checkpoint.md following docs/engineering-protocol.md.
The supervisor stops on: budget exhaustion (sessions or minutes), user interruption, a
permission denial, an authentication/billing failure, release acceptance, or two child
sessions in a row without verified progress (no newly accepted task and no new commit).
A successful child exit is never treated as project completion. Standard library only.

Verified against Claude Code 2.1.325 flags: -p/--print, --output-format json,
--permission-mode, --max-budget-usd, --append-system-prompt.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import signal
import subprocess
import sys
import time
from pathlib import Path
from typing import List, Optional, Tuple

import eng

CHILD_ENV = "OPENTRACE_SUPERVISOR_CHILD"
RELEASE_TASK = "M9-04"
REFUSED_MODES = {"bypassPermissions"}  # never bypass the normal permission controls
AUTH_BILLING = re.compile(r"(authenticat|log ?in|credential|billing|credit balance|quota|payment|subscription)", re.I)

PROMPT = """Resume OpenTrace using docs/engineering-protocol.md and the Ponytail skill (full level).
Read CLAUDE.md, .engineering/graph.json, .engineering/checkpoint.md and the relevant evidence.
Inspect actual repository changes before trusting saved status (python3 tools/eng.py validate --evidence).
Select the next ready task and continue the implement -> verify -> review -> repair -> integrate -> checkpoint loop.
Preserve completed work; never weaken acceptance criteria or treat unavailable tests as passed.
Commit each accepted task locally with no AI-attribution lines; never push.
You are a supervised child session: do not run tools/supervisor.py. Remaining budget for this
session: about {minutes} minutes. Before it runs out, write a checkpoint with the exact next action."""


class Stop(Exception):
    def __init__(self, reason: str, incomplete: bool) -> None:
        super().__init__(reason)
        self.reason = reason
        self.incomplete = incomplete


def acquire_lock(path: Path) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    for _ in range(2):
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
        except FileExistsError:
            try:
                pid = int(path.read_text().strip() or "0")
            except (OSError, ValueError):
                pid = 0
            if pid and pid_alive(pid):
                raise Stop("another supervisor (pid {}) owns this repository".format(pid), incomplete=False) from None
            path.unlink()  # stale lock from a dead supervisor
            continue
        with os.fdopen(fd, "w") as fh:
            fh.write(str(os.getpid()))
        return
    raise Stop("could not acquire {}".format(path), incomplete=False)


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    return True


def progress_marker(root: Path) -> Tuple[int, str]:
    graph = eng.load(root)
    accepted = sum(t["state"] == "accepted" for t in graph["tasks"])
    try:
        head = eng.git(root, "rev-parse", "HEAD").strip()
    except (subprocess.CalledProcessError, OSError):
        head = ""
    return accepted, head


def release_accepted(root: Path) -> bool:
    return any(t["id"] == RELEASE_TASK and t["state"] == "accepted" for t in eng.load(root)["tasks"])


def classify(returncode: int, stdout: str) -> Optional[str]:
    """Return a stop reason for a finished child, or None to keep going."""
    try:
        result = json.loads(stdout.strip().splitlines()[-1]) if stdout.strip() else {}
    except ValueError:
        result = {}
    if result.get("permission_denials"):
        return "child needed a permission it was denied: {}".format(
            ", ".join(sorted({str(d.get("tool_name", "?")) for d in result["permission_denials"]}))
        )
    text = " ".join(str(result.get(k, "")) for k in ("result", "subtype", "error")) if result else stdout[-2000:]
    if (returncode != 0 or result.get("is_error")) and AUTH_BILLING.search(text):
        return "authentication or billing failure: " + text.strip()[:200]
    return None


def write_checkpoint(root: Path, reason: str, incomplete: bool) -> None:
    graph = eng.load(root)
    ready = eng.ready_tasks(graph)
    nxt = "Continue with {} {}".format(ready[0]["id"], ready[0]["title"]) if ready else "Inspect blockers in the graph"
    previous = root / ".engineering" / "checkpoint.md"
    if previous.exists():
        m = re.search(r"## Next action\n\n(.+?)\n\n", previous.read_text(encoding="utf-8"), re.S)
        if m:
            nxt = m.group(1).strip()  # keep the child's own, more precise next action
    eng.write_text(previous, eng.render_checkpoint(graph, root, nxt, ["Supervisor stopped: " + reason], incomplete))


def run(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--max-sessions", type=int, default=8)
    parser.add_argument("--max-minutes", type=float, default=240)
    parser.add_argument("--permission-mode", default="auto", help="passed to claude; bypassPermissions is refused")
    parser.add_argument("--max-budget-usd", type=float, help="per-session spending cap passed to claude")
    parser.add_argument("--claude", default="claude", help="Claude Code executable")
    parser.add_argument("--root", type=Path, default=eng.ROOT)
    args = parser.parse_args(argv)

    if os.environ.get(CHILD_ENV):
        print("supervisor: refusing to start inside a supervised child session", file=sys.stderr)
        return 2
    if args.permission_mode in REFUSED_MODES:
        print("supervisor: --permission-mode {} is not allowed".format(args.permission_mode), file=sys.stderr)
        return 2
    if args.max_sessions < 1 or args.max_minutes <= 0:
        print("supervisor: budgets must be positive", file=sys.stderr)
        return 2

    root = args.root.resolve()
    lock = root / ".engineering" / "supervisor.lock"
    logs = root / ".engineering" / "supervisor-logs"
    deadline = time.monotonic() + args.max_minutes * 60
    child: Optional[subprocess.Popen] = None

    def on_signal(signum: int, _frame: object) -> None:
        raise Stop("interrupted by signal {}".format(signum), incomplete=True)

    try:
        acquire_lock(lock)
    except Stop as stop:
        print("supervisor: " + stop.reason, file=sys.stderr)
        return 2
    old_int = signal.signal(signal.SIGINT, on_signal)
    old_term = signal.signal(signal.SIGTERM, on_signal)
    idle = 0
    reason, incomplete = "", False
    try:
        for session in range(1, args.max_sessions + 1):
            if release_accepted(root):
                raise Stop("release acceptance task {} is accepted".format(RELEASE_TASK), incomplete=False)
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise Stop("time budget exhausted", incomplete=True)
            before = progress_marker(root)
            cmd = [
                args.claude,
                "-p",
                PROMPT.format(minutes=int(remaining // 60)),
                "--output-format",
                "json",
                "--permission-mode",
                args.permission_mode,
            ]
            if args.max_budget_usd is not None:
                cmd += ["--max-budget-usd", str(args.max_budget_usd)]
            logs.mkdir(parents=True, exist_ok=True)
            log_path = logs / "session-{}-{}.json".format(int(time.time()), session)
            env = dict(os.environ, **{CHILD_ENV: "1"})
            print("supervisor: session {}/{} ({} min left)".format(session, args.max_sessions, int(remaining // 60)))
            child = subprocess.Popen(
                cmd, cwd=str(root), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True
            )
            try:
                out, _ = child.communicate(timeout=remaining)
            except subprocess.TimeoutExpired:
                stop_child(child)
                raise Stop("time budget exhausted during session {}".format(session), incomplete=True) from None
            rc, child = child.returncode, None
            log_path.write_text(out or "", encoding="utf-8")
            stop_reason = classify(rc, out or "")
            if stop_reason:
                raise Stop(stop_reason, incomplete=True)
            after = progress_marker(root)
            idle = 0 if after != before else idle + 1
            if idle >= 2:
                raise Stop("two consecutive sessions without verified progress", incomplete=True)
        raise Stop("session budget exhausted ({} sessions)".format(args.max_sessions), incomplete=True)
    except Stop as stop:
        reason, incomplete = stop.reason, stop.incomplete
    finally:
        if child is not None and child.poll() is None:
            stop_child(child)
        signal.signal(signal.SIGINT, old_int)
        signal.signal(signal.SIGTERM, old_term)
        try:
            write_checkpoint(root, reason or "stopped", incomplete)
        finally:
            lock.unlink(missing_ok=True)
    print("supervisor: stopped: " + reason)
    return 0


def stop_child(child: subprocess.Popen) -> None:
    """Ask the child to stop, then force it; partial work stays in the working tree."""
    child.terminate()
    try:
        child.wait(timeout=20)
    except subprocess.TimeoutExpired:
        child.kill()
        child.wait()


if __name__ == "__main__":
    sys.exit(run())
