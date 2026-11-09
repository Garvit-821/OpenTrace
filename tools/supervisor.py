#!/usr/bin/env python3
"""Bounded continuation supervisor: run one `claude -p` child session at a time until done.

Each child resumes from .engineering/checkpoint.md following docs/engineering-protocol.md.
The supervisor stops on: budget exhaustion (sessions or minutes), user interruption, a
permission denial, an authentication/billing failure, release acceptance, or two child
sessions in a row without verified progress (no newly accepted task and no new commit).
A successful child exit is never treated as project completion. Exit status: 0 when a budget ran
out, the run was interrupted or the release was accepted; 1 when something needs attention
(permission denial, auth/billing failure, no progress, supervisor error); 2 when it refused to
start. POSIX only (macOS, Linux, WSL2). Standard library only.

Verified against Claude Code 2.1.325 flags: -p/--print, --output-format json,
--permission-mode, --max-budget-usd, --append-system-prompt.
"""

from __future__ import annotations

import argparse
import contextlib
import fcntl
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
    def __init__(self, reason: str, incomplete: bool, failure: bool = False) -> None:
        super().__init__(reason)
        self.reason = reason
        self.incomplete = incomplete
        self.failure = failure  # needs a person's attention: exit status 1


def acquire_lock(path: Path) -> int:
    """Take an exclusive advisory lock; the kernel releases it when this process dies (no stale locks)."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        raise Stop("another supervisor owns this repository", incomplete=False) from None
    os.ftruncate(fd, 0)
    os.write(fd, str(os.getpid()).encode())
    return fd


def progress_marker(root: Path) -> Tuple[int, str]:
    graph = eng.load(root)
    accepted = sum(t["state"] == "accepted" for t in graph["tasks"])
    try:
        head = eng.git(root, "rev-parse", "HEAD").strip()
    except (subprocess.CalledProcessError, OSError):
        head = ""
    return accepted, head


def made_progress(root: Path, before: Tuple[int, str], after: Tuple[int, str]) -> bool:
    """Verified progress: a newly accepted task, or a commit that changes files outside .engineering/.

    Checkpoint-only commits and invalidations do not count, so a child that only records a blocker
    each session still trips the two-idle-sessions stop.
    """
    if after[0] > before[0]:
        return True
    if not before[1] or before[1] == after[1]:
        return False
    try:
        changed = eng.git(root, "diff", "--name-only", before[1], after[1], "--", ".", ":(exclude).engineering")
    except (subprocess.CalledProcessError, OSError):
        return False
    return bool(changed.strip())


def release_accepted(root: Path) -> bool:
    return any(t["id"] == RELEASE_TASK and t["state"] == "accepted" for t in eng.load(root)["tasks"])


def classify(returncode: int, stdout: str, stderr: str = "") -> Optional[str]:
    """Return a stop reason for a finished child, or None to keep going. Only stdout holds the JSON result."""
    result: dict = {}
    for line in reversed(stdout.strip().splitlines()):
        try:
            parsed = json.loads(line)
        except ValueError:
            continue
        if isinstance(parsed, dict):
            result = parsed
            break
    if result.get("permission_denials"):
        return "child needed a permission it was denied: {}".format(
            ", ".join(sorted({str(d.get("tool_name", "?")) for d in result["permission_denials"]}))
        )
    text = " ".join(str(result.get(k, "")) for k in ("result", "subtype", "error")) if result else ""
    text = text or (stdout + " " + stderr)[-2000:]
    if (returncode != 0 or result.get("is_error")) and AUTH_BILLING.search(text):
        return "authentication or billing failure: " + text.strip()[:200]
    return None


def stop_child(child: subprocess.Popen) -> None:
    """Ask the child and its tool subprocesses to stop, then force them; partial work stays on disk."""

    def send(sig: int) -> None:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(child.pid, sig)  # the child leads its own process group (start_new_session)

    send(signal.SIGTERM)
    try:
        child.wait(timeout=20)
    except subprocess.TimeoutExpired:
        send(signal.SIGKILL)
        child.wait()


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
    if os.environ.get("CLAUDECODE"):
        # An interactive Claude Code session already works in this repository; a child would be a second writer.
        print("supervisor: refusing to start from inside Claude Code; run it from a plain terminal", file=sys.stderr)
        return 2
    if args.permission_mode in REFUSED_MODES:
        print("supervisor: --permission-mode {} is not allowed".format(args.permission_mode), file=sys.stderr)
        return 2
    if args.max_sessions < 1 or args.max_minutes <= 0:
        print("supervisor: budgets must be positive", file=sys.stderr)
        return 2

    root = args.root.resolve()
    logs = root / ".engineering" / "supervisor-logs"
    deadline = time.monotonic() + args.max_minutes * 60
    child: Optional[subprocess.Popen] = None

    def on_signal(signum: int, _frame: object) -> None:
        raise Stop("interrupted by signal {}".format(signum), incomplete=True)

    try:
        lock_fd = acquire_lock(root / ".engineering" / "supervisor.lock")
    except Stop as stop:
        print("supervisor: " + stop.reason, file=sys.stderr)
        return 2
    handled = [signal.SIGINT, signal.SIGTERM, signal.SIGHUP]  # SIGHUP: terminal closed or ssh dropped
    previous = {sig: signal.signal(sig, on_signal) for sig in handled}
    idle = 0
    # Anything that is not a deliberate Stop (missing executable, corrupt graph) is an incomplete failure.
    reason, incomplete, failure = "supervisor error (see traceback)", True, True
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
                cmd,
                cwd=str(root),
                env=env,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,  # kept apart: a late warning must not hide the JSON result
                text=True,
                start_new_session=True,
            )
            try:
                out, err = child.communicate(timeout=remaining)
            except subprocess.TimeoutExpired:
                stop_child(child)
                raise Stop("time budget exhausted during session {}".format(session), incomplete=True) from None
            rc, child = child.returncode, None
            log_path.write_text((out or "") + ("\n--- stderr ---\n" + err if err else ""), encoding="utf-8")
            stop_reason = classify(rc, out or "", err or "")
            if stop_reason:
                raise Stop(stop_reason, incomplete=True, failure=True)
            idle = 0 if made_progress(root, before, progress_marker(root)) else idle + 1
            if idle >= 2:
                raise Stop("two consecutive sessions without verified progress", incomplete=True, failure=True)
        raise Stop("session budget exhausted ({} sessions)".format(args.max_sessions), incomplete=True)
    except Stop as stop:
        reason, incomplete, failure = stop.reason, stop.incomplete, stop.failure
    finally:
        # Cleanup must finish: a second Ctrl-C here would otherwise skip the checkpoint and orphan the child.
        for sig in handled:
            signal.signal(sig, signal.SIG_IGN)
        try:
            if child is not None and child.poll() is None:
                stop_child(child)
            eng.refresh_checkpoint(root, "Supervisor stopped: " + reason, incomplete)
        finally:
            os.close(lock_fd)  # releases the lock; the file stays (removing it would race a new holder)
            for sig, old in previous.items():
                signal.signal(sig, old)
    print("supervisor: stopped: " + reason)
    return 1 if failure else 0


if __name__ == "__main__":
    sys.exit(run())
