import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import eng
import pytest
import supervisor

FAKE = Path(__file__).with_name("fake_claude.py")


def graph() -> dict:
    task = {
        "id": "M0-01",
        "milestone": "M0",
        "title": "first",
        "requirements": ["R1"],
        "deliverable": "d",
        "depends_on": [],
        "acceptance": ["a"],
        "state": "planned",
        "paths": ["README.md"],
    }
    return {
        "milestones": [{"id": "M0", "title": "zero", "depends_on": []}],
        "requirements": [{"id": "R1", "text": "r", "release": True}],
        "tasks": [task],
    }


@pytest.fixture
def repo(git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (git_repo / "README.md").write_text("x\n")
    eng.save(graph(), git_repo)
    subprocess.run(["git", "-C", str(git_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(git_repo), "commit", "-qm", "init"], check=True)
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(git_repo / ".fake-script"))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(git_repo / ".fake-log"))
    monkeypatch.delenv(supervisor.CHILD_ENV, raising=False)
    return git_repo


def launcher(tmp: Path) -> str:
    exe = tmp / "fake-claude"
    exe.write_text(f"#!/bin/sh\nexec '{sys.executable}' '{FAKE}' \"$@\"\n")
    exe.chmod(0o755)
    return str(exe)


def run(repo: Path, modes: str, *extra: str) -> int:
    (repo / ".fake-script").write_text(modes)
    return supervisor.run(["--root", str(repo), "--claude", launcher(repo), *extra])


def calls(repo: Path) -> list:
    log = repo / ".fake-log"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def checkpoint(repo: Path) -> str:
    return (repo / ".engineering" / "checkpoint.md").read_text()


def test_stops_after_two_sessions_without_progress(repo: Path) -> None:
    assert run(repo, "progress noop noop progress", "--max-sessions", "8") == 0
    assert len(calls(repo)) == 3
    assert "two consecutive sessions without verified progress" in checkpoint(repo)
    assert not (repo / ".engineering" / "supervisor.lock").exists()


def test_session_budget_and_child_flags(repo: Path) -> None:
    run(repo, "progress progress progress", "--max-sessions", "2", "--max-budget-usd", "5")
    made = calls(repo)
    assert len(made) == 2
    argv = made[0]["argv"]
    assert argv[0] == "-p"
    assert "--output-format" in argv
    assert "json" in argv
    assert argv[argv.index("--permission-mode") + 1] == "auto"
    assert argv[argv.index("--max-budget-usd") + 1] == "5.0"
    assert made[0]["child_env"] == "1"
    assert "session budget exhausted" in checkpoint(repo)
    assert "INCOMPLETE" in checkpoint(repo)


def test_time_budget_kills_a_hung_child(repo: Path) -> None:
    started = time.monotonic()
    run(repo, "sleep", "--max-minutes", "0.05")
    assert time.monotonic() - started < 30
    assert "time budget exhausted" in checkpoint(repo)


def test_permission_denial_stops(repo: Path) -> None:
    run(repo, "denied progress")
    assert len(calls(repo)) == 1
    assert "permission it was denied: Bash" in checkpoint(repo)


def test_auth_failure_stops(repo: Path) -> None:
    run(repo, "auth progress")
    assert len(calls(repo)) == 1
    assert "authentication or billing failure" in checkpoint(repo)


def test_release_acceptance_stops_before_any_session(repo: Path) -> None:
    g = eng.load(repo)
    g["tasks"][0].update({"id": supervisor.RELEASE_TASK, "state": "accepted"})
    eng.save(g, repo)
    run(repo, "progress")
    assert calls(repo) == []
    assert "release acceptance" in checkpoint(repo)


def test_refuses_bypass_mode_child_context_and_held_lock(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(repo, "progress", "--permission-mode", "bypassPermissions") == 2
    lock = repo / ".engineering" / "supervisor.lock"
    lock.write_text(str(os.getpid()))  # a live owner
    assert run(repo, "progress") == 2
    lock.write_text("999999")  # dead owner: stale lock is reclaimed
    assert run(repo, "noop noop") == 0
    monkeypatch.setenv(supervisor.CHILD_ENV, "1")
    assert run(repo, "progress") == 2
    assert len(calls(repo)) == 2  # only the stale-lock run launched children


def test_interrupt_stops_child_writes_incomplete_checkpoint_and_resume_works(repo: Path) -> None:
    (repo / ".fake-script").write_text("sleep")
    proc = subprocess.Popen(
        [sys.executable, str(Path(supervisor.__file__)), "--root", str(repo), "--claude", launcher(repo)],
        env=dict(os.environ, PYTHONPATH=str(Path(supervisor.__file__).parent)),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
    )
    deadline = time.monotonic() + 20
    while not (repo / ".fake-log").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    proc.send_signal(signal.SIGINT)
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 0, out
    assert "interrupted by signal" in checkpoint(repo)
    assert "INCOMPLETE" in checkpoint(repo)
    assert not (repo / ".engineering" / "supervisor.lock").exists()
    # Resume: a new supervisor starts from the checkpoint and launches a new child.
    assert run(repo, "noop noop") == 0
    assert len(calls(repo)) == 3
