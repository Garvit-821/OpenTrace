import copy
import json
import subprocess
from pathlib import Path

import eng
import pytest


def make_task(tid, milestone, deps=(), state="planned", paths=("src/a.py",), reqs=("R1",)):
    return {
        "id": tid,
        "milestone": milestone,
        "title": tid,
        "requirements": list(reqs),
        "deliverable": "d",
        "depends_on": list(deps),
        "acceptance": ["works"],
        "state": state,
        "owner": None,
        "paths": list(paths),
        "verification": [],
        "evidence": None,
        "fingerprint": None,
        "tested_revision": None,
        "review": {"status": "none", "findings": []},
        "blockers": [],
        "next_action": None,
    }


def base_graph():
    return {
        "schema_version": 1,
        "milestones": [
            {"id": "M0", "title": "zero", "depends_on": []},
            {"id": "M1", "title": "one", "depends_on": ["M0"]},
            {"id": "M2", "title": "two", "depends_on": ["M0"]},
        ],
        "requirements": [
            {"id": "R1", "text": "req one", "priority": "P0", "release": True},
            {"id": "R2", "text": "later", "priority": "P1", "release": False},
        ],
        "tasks": [make_task("M0-01", "M0"), make_task("M1-01", "M1", deps=["M0-01"])],
    }


def write_evidence(root: Path, tid: str, graph=None, **over):
    """Evidence as a check run writes it, including the fingerprint of the files it checked."""
    ev = {
        "task": tid,
        "result": "pass",
        "checks": [{"command": "pytest", "exit_code": 0, "summary": "1 passed"}],
        "review": {"reviewer": "self-review", "must_fix_open": 0, "findings": []},
    }
    if graph is not None:
        ev["fingerprint"] = eng.fingerprint(eng.get_task(graph, tid), root)
    ev.update(over)
    path = root / ".engineering" / "evidence" / (tid + ".json")
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(ev))
    return path


@pytest.fixture
def repo(git_repo):
    (git_repo / "src").mkdir()
    (git_repo / "src" / "a.py").write_text("print('a')\n")
    eng.save(base_graph(), git_repo)
    subprocess.run(["git", "-C", str(git_repo), "add", "."], check=True)
    subprocess.run(["git", "-C", str(git_repo), "commit", "-qm", "init"], check=True)
    return git_repo


def test_valid_graph_has_no_errors(repo):
    assert eng.validate(base_graph(), repo) == []


def test_unknown_dependency_is_reported(repo):
    g = base_graph()
    g["tasks"][1]["depends_on"] = ["M0-99"]
    assert any("unknown dependency M0-99" in e for e in eng.validate(g, repo))


def test_task_cycle_is_reported(repo):
    g = base_graph()
    g["tasks"][0]["depends_on"] = ["M0-02"]
    g["tasks"].append(make_task("M0-02", "M0", deps=["M0-01"]))
    errors = eng.validate(g, repo)
    assert any(e.startswith("task cycle: ") and "M0-01" in e and "M0-02" in e for e in errors)


def test_milestone_cycle_and_unknown_milestone_dependency(repo):
    g = base_graph()
    g["milestones"][0]["depends_on"] = ["M1"]
    g["milestones"][2]["depends_on"] = ["M9"]
    errors = eng.validate(g, repo)
    assert any(e.startswith("milestone cycle:") for e in errors)
    assert any("unknown dependency M9" in e for e in errors)


def test_dependency_outside_milestone_ancestry(repo):
    g = base_graph()
    g["tasks"].append(make_task("M2-01", "M2", deps=["M1-01"]))  # M2 does not depend on M1
    assert any("which M2 does not depend on" in e for e in eng.validate(g, repo))


def test_uncovered_release_requirement(repo):
    g = base_graph()
    g["requirements"].append({"id": "R3", "text": "must ship", "priority": "P0", "release": True})
    errors = eng.validate(g, repo)
    assert "release requirement R3 is not covered by any task" in errors
    assert not any("R2" in e for e in errors)  # non-release requirements may stay uncovered


def test_invalidate_works_while_a_dependent_is_in_progress(repo):
    g = base_graph()
    accepted(g, repo, "M0-01")
    eng.set_state(g, "M1-01", "implementing", repo)
    (repo / "src" / "a.py").write_text("shared code changed mid-task\n")
    assert run_main(repo, g, ["invalidate", "--stale"]) == 0
    states = {t["id"]: t["state"] for t in eng.load(repo)["tasks"]}
    assert states == {"M0-01": "needs_reverification", "M1-01": "implementing"}


def test_blocked_requires_recorded_blocker(repo):
    g = base_graph()
    g["tasks"][0]["state"] = "blocked"
    assert any("blocked without a recorded blocker" in e for e in eng.validate(g, repo))


def test_set_state_enforces_transitions_and_deps(repo):
    g = base_graph()
    with pytest.raises(SystemExit, match="dependencies not accepted"):
        eng.set_state(g, "M1-01", "implementing", repo)
    with pytest.raises(SystemExit, match="cannot move planned -> verifying"):
        eng.set_state(g, "M0-01", "verifying", repo)
    eng.set_state(g, "M0-01", "implementing", repo)
    eng.set_state(g, "M0-01", "verifying", repo)
    with pytest.raises(SystemExit, match="use `accept`"):
        eng.set_state(g, "M0-01", "accepted", repo)
    with pytest.raises(SystemExit, match="blocked needs --blocker"):
        eng.set_state(g, "M1-01", "blocked", repo)


def to_verifying(g, repo, tid="M0-01"):
    eng.set_state(g, tid, "implementing", repo)
    eng.set_state(g, tid, "verifying", repo)


def test_accept_requires_passing_evidence(repo):
    g = base_graph()
    to_verifying(g, repo)
    with pytest.raises(SystemExit, match="evidence file missing"):
        eng.accept(g, "M0-01", repo)
    write_evidence(repo, "M0-01", result="fail")
    with pytest.raises(SystemExit, match="not 'pass'"):
        eng.accept(g, "M0-01", repo)
    write_evidence(repo, "M0-01", review={"must_fix_open": 2})
    with pytest.raises(SystemExit, match="open must-fix"):
        eng.accept(g, "M0-01", repo)
    write_evidence(repo, "M0-01", checks=[])
    with pytest.raises(SystemExit, match="records no checks"):
        eng.accept(g, "M0-01", repo)
    assert g["tasks"][0]["state"] == "verifying"


def test_accept_refuses_paths_without_files(repo):
    g = base_graph()
    g["tasks"][0]["paths"] = ["does/not/exist"]
    to_verifying(g, repo)
    write_evidence(repo, "M0-01")
    with pytest.raises(SystemExit, match="paths match no files"):
        eng.accept(g, "M0-01", repo)


def test_accept_then_stale_then_invalidate(repo):
    g = base_graph()
    to_verifying(g, repo)
    evidence = write_evidence(repo, "M0-01", g)
    fp = eng.accept(g, "M0-01", repo)
    task = g["tasks"][0]
    assert task["state"] == "accepted"
    assert task["fingerprint"] == fp
    assert fp.startswith("sha256:")
    assert json.loads(evidence.read_text())["fingerprint"] == fp  # accept never rewrites evidence
    assert eng.validate(g, repo) == []
    assert eng.stale_tasks(g, repo) == []

    (repo / "src" / "a.py").write_text("print('changed')\n")
    assert eng.stale_tasks(g, repo) == ["M0-01"]
    (repo / "src" / "b.py").write_text("new file under a task directory pattern\n")
    g["tasks"][0]["paths"] = ["src/"]
    assert eng.stale_tasks(g, repo) == ["M0-01"]

    rc = run_main(repo, g, ["invalidate", "--stale"])
    assert rc == 0
    assert eng.load(repo)["tasks"][0]["state"] == "needs_reverification"


def test_ready_lists_tasks_with_accepted_deps(repo):
    g = base_graph()
    assert [t["id"] for t in eng.ready_tasks(g)] == ["M0-01"]
    to_verifying(g, repo)
    write_evidence(repo, "M0-01", g)
    eng.accept(g, "M0-01", repo)
    assert [t["id"] for t in eng.ready_tasks(g)] == ["M1-01"]


def run_main(repo, graph, argv):
    eng.save(graph, repo)
    old = eng.ROOT
    eng.ROOT = repo
    try:
        return eng.main(argv)
    finally:
        eng.ROOT = old


def test_main_refuses_to_save_a_broken_graph(repo, capsys):
    g = base_graph()
    g["requirements"].append({"id": "R9", "text": "uncovered", "priority": "P0", "release": True})
    before = copy.deepcopy(g)
    rc = run_main(repo, g, ["set-state", "M0-01", "implementing"])
    assert rc == 1
    assert "R9" in capsys.readouterr().err
    assert eng.load(repo) == before


def test_reports_are_deterministic_and_count_release_requirements(repo):
    g = base_graph()
    assert eng.render_progress(g) == eng.render_progress(copy.deepcopy(g))
    progress = eng.render_progress(g)
    assert "**Accepted tasks: 0/2**" in progress
    assert "M0-01" in progress
    matrix = eng.render_requirements(g)
    assert "Release requirements met: 0/1." in matrix
    assert "| R2 |" in matrix
    assert "uncovered" in matrix


def test_checkpoint_records_next_action_and_git_state(repo):
    g = base_graph()
    (repo / "dirty.txt").write_text("x")
    text = eng.render_checkpoint(g, repo, "Implement M0-01", ["note one"], incomplete=True)
    assert "Implement M0-01" in text
    assert "INCOMPLETE" in text
    assert "note one" in text
    assert "init" in text
    assert "1 uncommitted path(s)" in text


def accepted(g, repo, tid="M0-01"):
    to_verifying(g, repo, tid)
    write_evidence(repo, tid, g)
    eng.accept(g, tid, repo)


def commit_all(repo):
    subprocess.run(["git", "-C", str(repo), "add", "-A"], check=True)
    subprocess.run(["git", "-C", str(repo), "commit", "-qm", "wip"], check=True)


def test_invalidate_works_when_dependents_are_accepted(repo):
    g = base_graph()
    g["tasks"][1]["paths"] = ["src/m1.py"]
    (repo / "src" / "m1.py").write_text("m1\n")
    accepted(g, repo, "M0-01")
    accepted(g, repo, "M1-01")
    (repo / "src" / "a.py").write_text("changed\n")
    assert run_main(repo, g, ["invalidate", "--stale"]) == 0
    states = {t["id"]: t["state"] for t in eng.load(repo)["tasks"]}
    assert states == {"M0-01": "needs_reverification", "M1-01": "accepted"}


def test_reaccept_with_stale_evidence_is_refused(repo):
    g = base_graph()
    accepted(g, repo)
    (repo / "src" / "a.py").write_text("changed\n")
    run_main(repo, g, ["invalidate", "--stale"])
    g = eng.load(repo)
    eng.set_state(g, "M0-01", "verifying", repo)
    with pytest.raises(SystemExit, match="files changed after the checks ran"):
        eng.accept(g, "M0-01", repo)
    write_evidence(repo, "M0-01", g)  # checks rerun on the new content
    assert eng.accept(g, "M0-01", repo).startswith("sha256:")


def test_accept_refuses_evidence_without_or_with_an_outdated_fingerprint(repo):
    g = base_graph()
    to_verifying(g, repo)
    write_evidence(repo, "M0-01")
    with pytest.raises(SystemExit, match="evidence has no fingerprint"):
        eng.accept(g, "M0-01", repo)
    write_evidence(repo, "M0-01", g)
    (repo / "src" / "a.py").write_text("review nit fixed after the checks\n")
    with pytest.raises(SystemExit, match="files changed after the checks ran"):
        eng.accept(g, "M0-01", repo)


def test_failed_accept_leaves_evidence_untouched(repo, capsys):
    g = base_graph()
    to_verifying(g, repo)
    evidence = write_evidence(repo, "M0-01", g)
    before = evidence.read_text()
    g["requirements"].append({"id": "R9", "text": "uncovered", "priority": "P0", "release": True})
    assert run_main(repo, g, ["accept", "M0-01"]) == 1
    assert evidence.read_text() == before
    assert eng.load(repo)["tasks"][0]["state"] == "verifying"
    assert "sha256:" not in capsys.readouterr().out


def test_accept_refuses_when_any_single_path_matches_nothing(repo):
    g = base_graph()
    g["tasks"][0]["paths"] = ["src", "tests/test_a.py"]
    to_verifying(g, repo)
    write_evidence(repo, "M0-01")
    with pytest.raises(SystemExit, match=r"paths match no files: tests/test_a\.py"):
        eng.accept(g, "M0-01", repo)


def test_new_untracked_file_alone_marks_directory_task_stale(repo):
    g = base_graph()
    g["tasks"][0]["paths"] = ["src/"]
    accepted(g, repo)
    (repo / "src" / "new.py").write_text("new\n")
    assert eng.stale_tasks(g, repo) == ["M0-01"]


def test_deleted_tracked_file_marks_stale(repo):
    g = base_graph()
    g["tasks"][0]["paths"] = ["src/"]
    (repo / "src" / "b.py").write_text("b\n")
    commit_all(repo)
    accepted(g, repo)
    (repo / "src" / "b.py").unlink()
    assert eng.stale_tasks(g, repo) == ["M0-01"]


def test_directory_path_is_not_a_string_prefix_match(repo):
    g = base_graph()
    g["tasks"][0]["paths"] = ["src"]
    accepted(g, repo)
    (repo / "src2").mkdir()
    (repo / "src2" / "x.py").write_text("x\n")
    assert eng.stale_tasks(g, repo) == []


def test_transitive_milestone_ancestry_is_allowed(repo):
    g = base_graph()
    g["milestones"][2]["depends_on"] = ["M1"]  # M2 -> M1 -> M0
    g["tasks"].append(make_task("M2-01", "M2", deps=["M0-01"]))
    assert eng.validate(g, repo) == []


def test_validate_rejects_accepted_tasks_with_bad_evidence(repo):
    g = base_graph()
    accepted(g, repo)
    write_evidence(repo, "M0-01", task="M0-99")
    assert any("evidence names task 'M0-99'" in e for e in eng.validate(g, repo))
    write_evidence(repo, "M0-01")
    g["tasks"][0]["fingerprint"] = None
    assert any("accepted without a fingerprint" in e for e in eng.validate(g, repo))
    (repo / ".engineering" / "evidence" / "M0-01.json").unlink()
    assert any("evidence file missing" in e for e in eng.validate(g, repo))


def test_unblocking_clears_blockers(repo):
    g = base_graph()
    eng.set_state(g, "M0-01", "blocked", repo, blocker="waiting on hardware")
    assert g["tasks"][0]["blockers"] == ["waiting on hardware"]
    eng.set_state(g, "M0-01", "ready", repo)
    assert g["tasks"][0]["blockers"] == []


def test_strict_alone_fails_on_stale_evidence(repo):
    g = base_graph()
    accepted(g, repo)
    eng.save(g, repo)
    (repo / "src" / "a.py").write_text("changed\n")
    assert run_main(repo, g, ["validate", "--strict"]) == 1


def test_malformed_tasks_are_reported_not_crashing(repo, capsys):
    g = base_graph()
    g["tasks"].append({"depends_on": [], "title": "no id"})  # reaches the cycle-edge filter
    g["tasks"].append({"id": "X", "depends_on": []})  # no milestone or state
    g["tasks"][1]["depends_on"].append("X")  # reaches dep.get("milestone")
    errors = eng.validate(g, repo)
    assert any("missing fields" in e for e in errors)
    assert run_main(repo, g, ["validate", "--evidence"]) == 1
    assert "Traceback" not in capsys.readouterr().err


def test_write_text_is_atomic_and_keeps_normal_permissions(tmp_path, monkeypatch):
    target = tmp_path / "out.txt"
    eng.write_text(target, "v1")
    assert (target.stat().st_mode & 0o777) == 0o644

    def boom(*_args):
        raise OSError("disk full")

    monkeypatch.setattr(eng.os, "replace", boom)
    with pytest.raises(OSError, match="disk full"):
        eng.write_text(target, "v2")
    assert target.read_text() == "v1"
    assert [p.name for p in tmp_path.iterdir()] == ["out.txt"]  # no .tmp-* left behind


def test_record_runs_checks_and_writes_fingerprinted_evidence(repo):
    g = base_graph()
    ok = eng.record(
        eng.get_task(g, "M0-01"), repo, ["python3 -c \"print('3 passed')\""], "self-review", 0, [], "", [], []
    )
    assert ok["result"] == "pass"
    assert ok["checks"][0]["summary"] == "3 passed"
    assert ok["fingerprint"] == eng.fingerprint(eng.get_task(g, "M0-01"), repo)
    to_verifying(g, repo)
    assert eng.accept(g, "M0-01", repo) == ok["fingerprint"]
    bad = eng.record(
        eng.get_task(g, "M1-01"), repo, ["python3 -c 'import sys; sys.exit(3)'"], "self-review", 0, [], "", [], []
    )
    assert bad["result"] == "fail"
    assert bad["checks"][0]["exit_code"] == 3
