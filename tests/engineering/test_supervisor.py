import fcntl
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
        "id": "M0-01", "milestone": "M0", "title": "first", "requirements": ["R1"], "deliverable": "d",
        "depends_on": [], "acceptance": ["a"], "state": "planned", "paths": ["README.md"],
    }  # fmt: skip
    return {
        "milestones": [{"id": "M0", "title": "zero", "depends_on": []}],
        "requirements": [{"id": "R1", "text": "r", "release": True}],
        "tasks": [task],
    }


@pytest.fixture
def repo(git_repo: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    (git_repo / "README.md").write_text("x\n")
    (git_repo / ".gitignore").write_text(".fake-*\nfake-claude\n.engineering/supervisor*\n")
    eng.save(graph(), git_repo)
    subprocess.run(["git", "-C", str(git_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(git_repo), "commit", "-qm", "init"], check=True)
    monkeypatch.setenv("FAKE_CLAUDE_SCRIPT", str(git_repo / ".fake-script"))
    monkeypatch.setenv("FAKE_CLAUDE_LOG", str(git_repo / ".fake-log"))
    monkeypatch.delenv(supervisor.CHILD_ENV, raising=False)
    monkeypatch.delenv("CLAUDECODE", raising=False)  # these tests themselves may run inside Claude Code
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


def lock_is_free(repo: Path) -> bool:
    fd = os.open(str(repo / ".engineering" / "supervisor.lock"), os.O_CREAT | os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return True
    except OSError:
        return False
    finally:
        os.close(fd)


def test_stops_after_two_sessions_without_progress(repo: Path) -> None:
    assert run(repo, "progress noop noop progress", "--max-sessions", "8") == 1  # needs attention
    assert len(calls(repo)) == 3
    assert "two consecutive sessions without verified progress" in checkpoint(repo)
    assert lock_is_free(repo)


def test_checkpoint_only_commits_are_not_progress(repo: Path) -> None:
    assert run(repo, "checkpoint checkpoint progress") == 1
    assert len(calls(repo)) == 2
    assert "without verified progress" in checkpoint(repo)


def test_session_budget_and_child_flags(repo: Path) -> None:
    assert run(repo, "progress progress progress", "--max-sessions", "2", "--max-budget-usd", "5") == 0
    made = calls(repo)
    assert len(made) == 2
    argv = made[0]["argv"]
    assert argv[0] == "-p"
    assert argv[argv.index("--output-format") + 1] == "json"
    assert argv[argv.index("--permission-mode") + 1] == "auto"
    assert argv[argv.index("--max-budget-usd") + 1] == "5.0"
    assert made[0]["child_env"] == "1"
    assert "session budget exhausted" in checkpoint(repo)
    assert "INCOMPLETE" in checkpoint(repo)


def test_time_budget_kills_a_hung_child(repo: Path) -> None:
    started = time.monotonic()
    assert run(repo, "sleep", "--max-minutes", "0.05") == 0
    assert time.monotonic() - started < 30
    assert "time budget exhausted" in checkpoint(repo)


def test_permission_denial_stops(repo: Path) -> None:
    assert run(repo, "denied progress") == 1
    assert len(calls(repo)) == 1
    assert "permission it was denied: Bash" in checkpoint(repo)


def test_stderr_output_does_not_hide_a_denial(repo: Path) -> None:
    assert run(repo, "denied_then_stderr progress") == 1
    assert len(calls(repo)) == 1
    assert "permission it was denied: Write" in checkpoint(repo)
    assert supervisor.classify(0, '{"permission_denials":[{"tool_name":"Edit"}]}\n', "warning") is not None


def test_auth_failure_stops(repo: Path) -> None:
    assert run(repo, "auth progress") == 1
    assert len(calls(repo)) == 1
    assert "authentication or billing failure" in checkpoint(repo)


def test_release_acceptance_stops_before_any_session(repo: Path) -> None:
    g = eng.load(repo)
    g["tasks"][0].update({"id": supervisor.RELEASE_TASK, "state": "accepted"})
    eng.save(g, repo)
    assert run(repo, "progress") == 0
    assert calls(repo) == []
    assert "release acceptance" in checkpoint(repo)
    assert "Handoff: clean" in checkpoint(repo)


def test_a_crash_is_recorded_as_an_incomplete_failure(repo: Path) -> None:
    (repo / ".fake-script").write_text("progress")
    with pytest.raises(FileNotFoundError):
        supervisor.run(["--root", str(repo), "--claude", str(repo / "no-such-executable")])
    assert "supervisor error" in checkpoint(repo)
    assert "INCOMPLETE" in checkpoint(repo)
    assert lock_is_free(repo)


def test_refuses_bypass_mode_nested_and_claude_code_launches(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    assert run(repo, "progress", "--permission-mode", "bypassPermissions") == 2
    monkeypatch.setenv("CLAUDECODE", "1")
    assert run(repo, "progress") == 2
    monkeypatch.delenv("CLAUDECODE")
    monkeypatch.setenv(supervisor.CHILD_ENV, "1")
    assert run(repo, "progress") == 2
    assert calls(repo) == []


def test_refuses_while_another_supervisor_holds_the_lock(repo: Path) -> None:
    fd = supervisor.acquire_lock(repo / ".engineering" / "supervisor.lock")
    try:
        assert run(repo, "progress") == 2
        assert calls(repo) == []
    finally:
        os.close(fd)
    assert run(repo, "noop noop") == 1  # lock released: the next supervisor runs


def spawn(repo: Path, modes: str) -> subprocess.Popen:
    (repo / ".fake-script").write_text(modes)
    env = dict(os.environ, PYTHONPATH=str(Path(supervisor.__file__).parent))
    env.pop("CLAUDECODE", None)
    proc = subprocess.Popen(
        [sys.executable, str(Path(supervisor.__file__)), "--root", str(repo), "--claude", launcher(repo)],
        env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
    )  # fmt: skip
    deadline = time.monotonic() + 20
    while not (repo / ".fake-log").exists() and time.monotonic() < deadline:
        time.sleep(0.1)
    time.sleep(0.3)  # let the fake child install its signal handling
    return proc


def pid_alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    return True


@pytest.mark.parametrize("sig", [signal.SIGINT, signal.SIGHUP, signal.SIGTERM])
def test_interrupt_stops_child_writes_incomplete_checkpoint_and_resume_works(repo: Path, sig: signal.Signals) -> None:
    proc = spawn(repo, "sleep")
    proc.send_signal(sig)
    out, _ = proc.communicate(timeout=60)
    assert proc.returncode == 0, out
    assert "interrupted by signal" in checkpoint(repo)
    assert "INCOMPLETE" in checkpoint(repo)
    assert not pid_alive(calls(repo)[0]["pid"])
    assert lock_is_free(repo)
    # Resume: a new supervisor starts from the checkpoint and launches a new child.
    assert run(repo, "progress", "--max-sessions", "1") == 0
    assert len(calls(repo)) == 2


def test_second_interrupt_during_cleanup_still_checkpoints_and_reaps_the_child(repo: Path) -> None:
    proc = spawn(repo, "ignore_term")  # the child takes the full grace period to stop
    proc.send_signal(signal.SIGINT)
    time.sleep(1.0)
    proc.send_signal(signal.SIGINT)  # impatient second Ctrl-C while cleanup is waiting
    out, _ = proc.communicate(timeout=90)
    assert proc.returncode == 0, out
    assert "interrupted by signal" in checkpoint(repo)
    assert not pid_alive(calls(repo)[0]["pid"])  # no orphan
    assert lock_is_free(repo)
