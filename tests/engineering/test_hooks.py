import json
import os
import subprocess
import sys
import time
from pathlib import Path

import eng
import pytest

HOOKS = Path(__file__).resolve().parents[2] / "tools" / "hooks"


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
def repo(git_repo: Path) -> Path:
    (git_repo / "README.md").write_text("x\n")
    eng.save(graph(), git_repo)
    subprocess.run(["git", "-C", str(git_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(git_repo), "commit", "-qm", "init"], check=True)
    return git_repo


def hook(repo: Path, name: str, payload: dict) -> subprocess.CompletedProcess:
    started = time.monotonic()
    proc = subprocess.run(
        [sys.executable, str(HOOKS / name)],
        input=json.dumps(payload),
        text=True,
        capture_output=True,
        env=dict(os.environ, CLAUDE_PROJECT_DIR=str(repo)),
        timeout=10,
    )
    assert time.monotonic() - started < 2, "hook exceeded its 2 s budget"
    return proc


def test_session_start_summarises_state_and_next_action(repo: Path) -> None:
    eng.write_text(
        repo / ".engineering" / "checkpoint.md",
        eng.render_checkpoint(eng.load(repo), repo, "Implement M0-01", [], incomplete=True),
    )
    out = hook(repo, "session_start.py", {"source": "startup"}).stdout
    assert "accepted tasks: 0/1" in out
    assert "checkpoint next action: Implement M0-01" in out
    assert "INCOMPLETE" in out
    assert "ready: M0-01" in out
    assert len(out.splitlines()) <= 40


def test_session_start_survives_a_missing_graph(git_repo: Path) -> None:
    proc = hook(git_repo, "session_start.py", {})
    assert proc.returncode == 0
    assert "could not read" in proc.stdout


def test_graph_guard_reports_invalid_graph_edits(repo: Path) -> None:
    g = graph()
    g["tasks"][0]["depends_on"] = ["M9-99"]
    eng.save(g, repo)
    proc = hook(
        repo,
        "graph_guard.py",
        {"tool_name": "Edit", "tool_input": {"file_path": str(repo / ".engineering/graph.json")}},
    )
    assert proc.returncode == 2
    assert "unknown dependency M9-99" in proc.stderr


def test_graph_guard_ignores_other_files_and_valid_graphs(repo: Path) -> None:
    assert hook(repo, "graph_guard.py", {"tool_input": {"file_path": str(repo / "README.md")}}).returncode == 0
    assert (
        hook(repo, "graph_guard.py", {"tool_input": {"file_path": str(repo / ".engineering/graph.json")}}).returncode
        == 0
    )


def test_pre_compact_writes_checkpoint_keeping_next_action(repo: Path) -> None:
    eng.write_text(
        repo / ".engineering" / "checkpoint.md",
        eng.render_checkpoint(eng.load(repo), repo, "Finish the migration test", [], incomplete=False),
    )
    assert hook(repo, "pre_compact.py", {"trigger": "auto"}).returncode == 0
    text = (repo / ".engineering" / "checkpoint.md").read_text()
    assert "Finish the migration test" in text
    assert "before context compaction (auto)" in text


def touch_later(path: Path) -> None:
    later = time.time() + 5
    os.utime(path, (later, later))


def test_stop_guard_blocks_once_when_graph_is_newer_than_checkpoint(repo: Path) -> None:
    checkpoint = repo / ".engineering" / "checkpoint.md"
    checkpoint.write_text("old")
    touch_later(repo / ".engineering" / "graph.json")
    blocked = json.loads(hook(repo, "stop_guard.py", {"stop_hook_active": False}).stdout)
    assert blocked["decision"] == "block"
    assert "tools/eng.py checkpoint" in blocked["reason"]
    assert hook(repo, "stop_guard.py", {"stop_hook_active": True}).stdout == ""  # never blocks twice


def test_stop_guard_allows_after_any_newer_checkpoint(repo: Path) -> None:
    checkpoint = repo / ".engineering" / "checkpoint.md"
    eng.write_text(checkpoint, eng.render_checkpoint(eng.load(repo), repo, "x", [], incomplete=True))
    touch_later(checkpoint)
    proc = hook(repo, "stop_guard.py", {"stop_hook_active": False})
    assert proc.returncode == 0
    assert proc.stdout == ""


def test_pre_compact_keeps_an_incomplete_handoff_and_its_notes(repo: Path) -> None:
    checkpoint = repo / ".engineering" / "checkpoint.md"
    eng.write_text(
        checkpoint,
        eng.render_checkpoint(eng.load(repo), repo, "Run the downgrade", ["alembic half-applied"], incomplete=True),
    )
    assert hook(repo, "pre_compact.py", {"trigger": "auto"}).returncode == 0
    assert hook(repo, "pre_compact.py", {"trigger": "auto"}).returncode == 0  # twice: notes are not duplicated
    text = checkpoint.read_text()
    assert "INCOMPLETE" in text
    assert "alembic half-applied" in text
    assert text.count("before context compaction (auto)") == 1
    assert "INCOMPLETE" in hook(repo, "session_start.py", {}).stdout


def test_graph_guard_reports_a_malformed_graph_instead_of_crashing(repo: Path) -> None:
    g = graph()
    g["requirements"].append({"text": "requirement without an id"})
    eng.save(g, repo)
    proc = hook(repo, "graph_guard.py", {"tool_input": {"file_path": str(repo / ".engineering/graph.json")}})
    assert proc.returncode == 2
    assert "could not be validated" in proc.stderr


def test_graph_guard_checks_shell_edits_of_the_graph(repo: Path) -> None:
    g = graph()
    g["tasks"][0]["depends_on"] = ["M9-99"]
    eng.save(g, repo)
    edited = hook(
        repo, "graph_guard.py", {"tool_name": "Bash", "tool_input": {"command": "sed -i x .engineering/graph.json"}}
    )
    assert edited.returncode == 2
    other = hook(repo, "graph_guard.py", {"tool_name": "Bash", "tool_input": {"command": "ls -la"}})
    assert other.returncode == 0
