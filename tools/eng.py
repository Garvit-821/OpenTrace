#!/usr/bin/env python3
"""Engineering graph tool: task states, dependency checks, evidence and reports.

Standard library only and Python 3.9 compatible, so hooks can run it with the
system ``python3`` quickly. ``.engineering/graph.json`` is the single source of
task status; every other report is generated from it.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime as dt
import hashlib
import json
import os
import platform
import re
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Dict, List, Optional

ROOT = Path(os.environ.get("OPENTRACE_ENG_ROOT") or Path(__file__).resolve().parent.parent)

STATES = ("planned", "ready", "implementing", "verifying", "accepted", "blocked", "needs_reverification")
TRANSITIONS = {
    "planned": {"ready", "implementing", "blocked"},
    "ready": {"implementing", "blocked", "planned"},
    "implementing": {"verifying", "blocked", "ready"},
    "verifying": {"accepted", "implementing", "blocked"},
    "accepted": {"needs_reverification"},
    "blocked": {"ready", "implementing", "planned"},
    "needs_reverification": {"verifying", "implementing", "blocked"},
}
# States that may only be entered once every dependency is accepted.
NEEDS_DEPS = {"ready", "implementing", "verifying", "accepted"}
TASK_FIELDS = ("id", "milestone", "title", "requirements", "deliverable", "depends_on", "acceptance", "state", "paths")


def graph_path(root: Path) -> Path:
    return root / ".engineering" / "graph.json"


def load(root: Path = ROOT) -> dict:
    return json.loads(graph_path(root).read_text(encoding="utf-8"))


def save(graph: dict, root: Path = ROOT) -> None:
    write_text(graph_path(root), json.dumps(graph, indent=2, ensure_ascii=False) + "\n")


def write_text(path: Path, text: str) -> None:
    """Atomically replace ``path``: a crash leaves either the old or the new file, never a partial one."""
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix=".tmp-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
            fh.flush()
            os.fsync(fh.fileno())
        os.chmod(tmp, 0o644)  # mkstemp creates 0600; these are ordinary repository files
        os.replace(tmp, path)
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def find_cycle(edges: Dict[str, List[str]]) -> Optional[List[str]]:
    """Return one dependency cycle as a path, or None."""
    color: Dict[str, int] = {}
    stack: List[str] = []

    def visit(node: str) -> Optional[List[str]]:
        color[node] = 1
        stack.append(node)
        for dep in edges.get(node, []):
            if dep not in edges:
                continue  # unknown deps are reported separately
            if color.get(dep) == 1:
                return [*stack[stack.index(dep) :], dep]
            if color.get(dep) is None:
                found = visit(dep)
                if found:
                    return found
        stack.pop()
        color[node] = 2
        return None

    for node in edges:
        if color.get(node) is None:
            found = visit(node)
            if found:
                return found
    return None


def ancestry(milestones: List[dict]) -> Dict[str, set]:
    deps = {m["id"]: list(m.get("depends_on", [])) for m in milestones}
    memo: Dict[str, set] = {}

    def walk(mid: str, seen: frozenset) -> set:
        if mid in memo:
            return memo[mid]
        out = {mid}
        for d in deps.get(mid, []):
            if d in deps and d not in seen:
                out |= walk(d, seen | {mid})
        memo[mid] = out
        return out

    return {mid: walk(mid, frozenset()) for mid in deps}


def evidence_file(task: dict, root: Path) -> Path:
    return root / (task.get("evidence") or ".engineering/evidence/{}.json".format(task["id"]))


def evidence_errors(task: dict, root: Path) -> List[str]:
    path = evidence_file(task, root)
    tid = task["id"]
    if not path.exists():
        return ["{}: evidence file missing ({})".format(tid, path.relative_to(root))]
    try:
        ev = json.loads(path.read_text(encoding="utf-8"))
    except ValueError as exc:
        return ["{}: evidence is not valid JSON ({})".format(tid, exc)]
    errors = []
    if ev.get("task") != tid:
        errors.append("{}: evidence names task {!r}".format(tid, ev.get("task")))
    if ev.get("result") != "pass":
        errors.append("{}: evidence result is {!r}, not 'pass'".format(tid, ev.get("result")))
    if not ev.get("checks"):
        errors.append("{}: evidence records no checks".format(tid))
    if (ev.get("review") or {}).get("must_fix_open", 1) != 0:
        errors.append("{}: evidence has open must-fix review findings".format(tid))
    return errors


def validate(graph: dict, root: Path = ROOT) -> List[str]:
    errors: List[str] = []
    milestones = graph.get("milestones", [])
    mids = [m["id"] for m in milestones]
    if len(set(mids)) != len(mids):
        errors.append("duplicate milestone ids")
    for m in milestones:
        for d in m.get("depends_on", []):
            if d not in mids:
                errors.append("milestone {}: unknown dependency {}".format(m["id"], d))
    cycle = find_cycle({m["id"]: m.get("depends_on", []) for m in milestones})
    if cycle:
        errors.append("milestone cycle: " + " -> ".join(cycle))

    reqs = {r["id"]: r for r in graph.get("requirements", [])}
    if len(reqs) != len(graph.get("requirements", [])):
        errors.append("duplicate requirement ids")
    tasks = graph.get("tasks", [])
    by_id = {t.get("id"): t for t in tasks}
    if len(by_id) != len(tasks):
        errors.append("duplicate task ids")
    anc = ancestry(milestones)
    covered = set()
    for t in tasks:
        tid = t.get("id", "?")
        missing = [f for f in TASK_FIELDS if f not in t]
        if missing:
            errors.append("{}: missing fields {}".format(tid, ", ".join(missing)))
            continue
        if t["milestone"] not in anc:
            errors.append("{}: unknown milestone {}".format(tid, t["milestone"]))
        if t["state"] not in STATES:
            errors.append("{}: unknown state {}".format(tid, t["state"]))
        if not t["acceptance"]:
            errors.append("{}: no acceptance criteria".format(tid))
        if not t["paths"]:
            errors.append("{}: no implementation paths".format(tid))
        for r in t["requirements"]:
            if r not in reqs:
                errors.append("{}: unknown requirement {}".format(tid, r))
            covered.add(r)
        for d in t["depends_on"]:
            dep = by_id.get(d)
            if dep is None:
                errors.append("{}: unknown dependency {}".format(tid, d))
            elif t["milestone"] in anc and dep.get("milestone") not in anc[t["milestone"]]:
                errors.append(
                    "{}: depends on {} from milestone {}, which {} does not depend on".format(
                        tid, d, dep.get("milestone"), t["milestone"]
                    )
                )
        # Dependencies are enforced on every transition (set_state/accept), not statically: a
        # dependency may later return to needs_reverification while dependents carry on.
        if t["state"] == "accepted":
            if not t.get("fingerprint"):
                errors.append("{}: accepted without a fingerprint".format(tid))
            errors.extend(evidence_errors(t, root))
        if t["state"] == "blocked" and not t.get("blockers"):
            errors.append("{}: blocked without a recorded blocker".format(tid))
    cycle = find_cycle({t["id"]: t["depends_on"] for t in tasks if "id" in t and "depends_on" in t})
    if cycle:
        errors.append("task cycle: " + " -> ".join(cycle))
    for rid, r in reqs.items():
        if r.get("release") and rid not in covered:
            errors.append("release requirement {} is not covered by any task".format(rid))
    return errors


def git(root: Path, *args: str) -> str:
    out = subprocess.run(["git", *args], cwd=str(root), capture_output=True, check=True)
    return out.stdout.decode("utf-8", "replace")


def matches(path: str, pattern: str) -> bool:
    """A task path is an exact file or a directory prefix (no globs)."""
    pattern = pattern.rstrip("/")
    return path == pattern or path.startswith(pattern + "/")


def listed_files(root: Path) -> List[str]:
    """Tracked plus untracked-but-not-ignored files: what a commit could contain."""
    return [f for f in git(root, "ls-files", "-co", "--exclude-standard", "-z").split("\0") if f]


def task_files(task: dict, root: Path, listed: Optional[List[str]] = None) -> List[str]:
    listed = listed_files(root) if listed is None else listed
    return sorted(f for f in listed if any(matches(f, p) for p in task["paths"]) and (root / f).is_file())


def unmatched_paths(task: dict, files: List[str]) -> List[str]:
    return [p for p in task["paths"] if not any(matches(f, p) for f in files)]


def fingerprint(task: dict, root: Path = ROOT, listed: Optional[List[str]] = None) -> Optional[str]:
    files = task_files(task, root, listed)
    if not files:
        return None
    digest = hashlib.sha256()
    for f in files:
        digest.update(f.encode("utf-8") + b"\0" + hashlib.sha256((root / f).read_bytes()).hexdigest().encode() + b"\n")
    return "sha256:" + digest.hexdigest()


def stale_tasks(graph: dict, root: Path = ROOT) -> List[str]:
    listed = listed_files(root)  # one git call per run, not per task
    return [
        t["id"]
        for t in graph["tasks"]
        if t["state"] == "accepted" and t.get("fingerprint") != fingerprint(t, root, listed)
    ]


def ready_tasks(graph: dict) -> List[dict]:
    by_id = {t["id"]: t for t in graph["tasks"]}
    return [
        t
        for t in graph["tasks"]
        if t["state"] in ("planned", "ready", "needs_reverification")
        and all(by_id[d]["state"] == "accepted" for d in t["depends_on"] if d in by_id)
    ]


def get_task(graph: dict, tid: str) -> dict:
    for t in graph["tasks"]:
        if t["id"] == tid:
            return t
    raise SystemExit("unknown task {}".format(tid))


def set_state(
    graph: dict,
    tid: str,
    state: str,
    root: Path = ROOT,
    owner: Optional[str] = None,
    blocker: Optional[str] = None,
    next_action: Optional[str] = None,
) -> None:
    task = get_task(graph, tid)
    if state not in STATES:
        raise SystemExit("unknown state {}".format(state))
    if state not in TRANSITIONS[task["state"]]:
        raise SystemExit("{}: cannot move {} -> {}".format(tid, task["state"], state))
    if state == "accepted":
        raise SystemExit("use `accept` so evidence and fingerprint are checked")
    by_id = {t["id"]: t for t in graph["tasks"]}
    if state in NEEDS_DEPS:
        waiting = [d for d in task["depends_on"] if by_id[d]["state"] != "accepted"]
        if waiting:
            raise SystemExit("{}: dependencies not accepted: {}".format(tid, ", ".join(waiting)))
    if state == "blocked":
        if not blocker:
            raise SystemExit("blocked needs --blocker")
        task.setdefault("blockers", []).append(blocker)
    elif task["state"] == "blocked":
        task["blockers"] = []
    task["state"] = state
    if owner is not None:
        task["owner"] = owner or None
    if next_action is not None:
        task["next_action"] = next_action


def accept(graph: dict, tid: str, root: Path = ROOT) -> str:
    task = get_task(graph, tid)
    if task["state"] != "verifying":
        raise SystemExit("{}: accept requires state verifying (is {})".format(tid, task["state"]))
    by_id = {t["id"]: t for t in graph["tasks"]}
    waiting = [d for d in task["depends_on"] if by_id[d]["state"] != "accepted"]
    if waiting:
        raise SystemExit("{}: dependencies not accepted: {}".format(tid, ", ".join(waiting)))
    errors = evidence_errors(task, root)
    if errors:
        raise SystemExit("\n".join(errors))
    files = task_files(task, root)
    missing = unmatched_paths(task, files)
    if missing:
        raise SystemExit("{}: paths match no files: {}".format(tid, ", ".join(missing)))
    fp = fingerprint(task, root, files)
    path = evidence_file(task, root)
    recorded = json.loads(path.read_text(encoding="utf-8")).get("fingerprint")
    if recorded is None:
        raise SystemExit(
            "{}: evidence has no fingerprint; record `python3 tools/eng.py fingerprint {}` when the checks run".format(
                tid, tid
            )
        )
    if recorded != fp:
        raise SystemExit(
            "{}: files changed after the checks ran (evidence fingerprint differs); "
            "rerun the checks and record the new fingerprint".format(tid)
        )
    task["evidence"] = str(path.relative_to(root))
    task["fingerprint"] = fp
    try:
        task["tested_revision"] = git(root, "rev-parse", "--short", "HEAD").strip()
    except (subprocess.CalledProcessError, OSError):
        task["tested_revision"] = None
    task["state"] = "accepted"
    task["owner"] = None
    task["next_action"] = None
    return fp


def record(
    task: dict,
    root: Path,
    checks: List[str],
    reviewer: str,
    must_fix_open: int,
    findings: List[str],
    workflow: str,
    unverified: List[str],
    limits: List[str],
) -> dict:
    """Run each check command, then write evidence with the fingerprint of the files as checked."""
    results = []
    for command in checks:
        started = time.monotonic()
        proc = subprocess.run(command, shell=True, cwd=str(root), capture_output=True, text=True)  # noqa: S602
        tail = [line.strip() for line in (proc.stdout + proc.stderr).splitlines() if line.strip()]
        results.append(
            {
                "command": command,
                "exit_code": proc.returncode,
                "summary": tail[-1][:300] if tail else "",
                "seconds": round(time.monotonic() - started, 1),
            }
        )
    evidence = {
        "task": task["id"],
        "result": "pass" if results and all(r["exit_code"] == 0 for r in results) else "fail",
        "fingerprint": fingerprint(task, root),
        "verified_at": dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "environment": {
            "host": "{} {}".format(platform.system(), platform.machine()),
            "python": platform.python_version(),
        },
        "checks": results,
        "workflow": workflow,
        "review": {"reviewer": reviewer, "must_fix_open": must_fix_open, "findings": findings},
        "unverified": unverified,
        "limits": limits,
    }
    write_text(evidence_file(task, root), json.dumps(evidence, indent=2, ensure_ascii=False) + "\n")
    return evidence


def render_progress(graph: dict) -> str:
    tasks = graph["tasks"]
    lines = [
        "# Progress",
        "",
        "_Generated by `python3 tools/eng.py report` from `.engineering/graph.json`. Do not edit._",
        "",
    ]
    lines += ["| Milestone | Accepted | In progress | Blocked | Remaining |", "|---|---:|---:|---:|---:|"]
    for m in graph["milestones"]:
        mt = [t for t in tasks if t["milestone"] == m["id"]]
        acc = sum(t["state"] == "accepted" for t in mt)
        prog = sum(t["state"] in ("implementing", "verifying", "needs_reverification") for t in mt)
        blk = sum(t["state"] == "blocked" for t in mt)
        lines.append(
            "| {} {} | {}/{} | {} | {} | {} |".format(m["id"], m["title"], acc, len(mt), prog, blk, len(mt) - acc)
        )
    total = sum(t["state"] == "accepted" for t in tasks)
    lines += ["", "**Accepted tasks: {}/{}**".format(total, len(tasks)), ""]
    ready = ready_tasks(graph)
    lines += ["## Ready now", ""] + (["- {} {}".format(t["id"], t["title"]) for t in ready] or ["- none"]) + [""]
    blocked = [t for t in tasks if t["state"] == "blocked"]
    if blocked:
        lines += (
            ["## Blocked", ""]
            + ["- {} {}: {}".format(t["id"], t["title"], "; ".join(t.get("blockers", []))) for t in blocked]
            + [""]
        )
    mark = {"accepted": "x", "implementing": "~", "verifying": "~", "needs_reverification": "!", "blocked": "-"}
    for m in graph["milestones"]:
        lines += ["## {} {}".format(m["id"], m["title"]), ""]
        for t in (t for t in tasks if t["milestone"] == m["id"]):
            lines.append("- [{}] **{}** {} — `{}`".format(mark.get(t["state"], " "), t["id"], t["title"], t["state"]))
        lines.append("")
    return "\n".join(lines)


def render_requirements(graph: dict) -> str:
    by_req: Dict[str, List[dict]] = {}
    for t in graph["tasks"]:
        for r in t["requirements"]:
            by_req.setdefault(r, []).append(t)
    lines = [
        "# Requirement matrix",
        "",
        "_Generated by `python3 tools/eng.py report`. Status is `met` only when every covering task is accepted._",
        "",
        "| Requirement | Source | Priority | Release | Status | Tasks | Text |",
        "|---|---|---|---|---|---|---|",
    ]
    met = 0
    release = [r for r in graph["requirements"] if r.get("release")]
    for r in graph["requirements"]:
        ts = by_req.get(r["id"], [])
        if not ts:
            status = "uncovered"
        elif all(t["state"] == "accepted" for t in ts):
            status = "met"
        elif any(t["state"] != "planned" for t in ts):
            status = "in progress"
        else:
            status = "planned"
        if r.get("release") and status == "met":
            met += 1
        cells = ", ".join("{} ({})".format(t["id"], t["state"]) for t in ts) or "—"
        lines.append(
            "| {} | {} | {} | {} | {} | {} | {} |".format(
                r["id"],
                r.get("source", ""),
                r.get("priority", ""),
                "yes" if r.get("release") else "no",
                status,
                cells,
                r["text"].replace("|", "\\|"),
            )
        )
    lines[2] += " Release requirements met: {}/{}.".format(met, len(release))
    return "\n".join(lines) + "\n"


def render_checkpoint(graph: dict, root: Path, next_action: str, notes: List[str], incomplete: bool) -> str:
    now = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    try:
        branch = git(root, "rev-parse", "--abbrev-ref", "HEAD").strip()
        head = git(root, "log", "-1", "--format=%h %s").strip()
        dirty = [line for line in git(root, "status", "--porcelain").splitlines() if line.strip()]
    except (subprocess.CalledProcessError, OSError):
        branch, head, dirty = "?", "?", []
    tasks = graph["tasks"]
    active = [t for t in tasks if t["state"] in ("implementing", "verifying", "needs_reverification")]
    blocked = [t for t in tasks if t["state"] == "blocked"]
    ready = ready_tasks(graph)
    accepted = sum(t["state"] == "accepted" for t in tasks)
    lines = [
        "# Checkpoint",
        "",
        "- Written: {}".format(now),
        "- Handoff: {}".format("INCOMPLETE — work was interrupted mid-task" if incomplete else "clean"),
        "- Git: `{}` at `{}` with {} uncommitted path(s)".format(branch, head, len(dirty)),
        "- Accepted tasks: {}/{}".format(accepted, len(tasks)),
        "",
        "## Next action",
        "",
        next_action,
        "",
        "## In progress",
        "",
    ]
    lines += [
        "- {} {} (`{}`, owner {})".format(t["id"], t["title"], t["state"], t.get("owner") or "—") for t in active
    ] or ["- none"]
    lines += ["", "## Ready", ""] + (["- {} {}".format(t["id"], t["title"]) for t in ready[:10]] or ["- none"])
    if blocked:
        lines += ["", "## Blocked", ""] + [
            "- {}: {}".format(t["id"], "; ".join(t.get("blockers", []))) for t in blocked
        ]
    if notes:
        lines += ["", "## Notes", ""] + ["- " + n for n in notes]
    if dirty:
        lines += ["", "## Uncommitted", ""] + ["- `{}`".format(line) for line in dirty[:30]]
    lines += [
        "",
        "## Resume",
        "",
        "Follow `docs/engineering-protocol.md` §11. Start with `python3 tools/eng.py validate --evidence`.",
        "",
    ]
    return "\n".join(lines)


def current_next_action(root: Path) -> Optional[str]:
    path = root / ".engineering" / "checkpoint.md"
    if not path.exists():
        return None
    m = re.search(r"## Next action\n\n(.+?)\n\n", path.read_text(encoding="utf-8"), re.S)
    return m.group(1).strip() if m else None


MAX_KEPT_NOTES = 20


def current_notes(text: str) -> List[str]:
    m = re.search(r"## Notes\n\n(.+?)(?:\n\n## |\Z)", text, re.S)
    return [line[2:] for line in m.group(1).splitlines() if line.startswith("- ")] if m else []


def refresh_checkpoint(root: Path, note: str, incomplete: bool) -> None:
    """Rewrite the checkpoint with current state without losing what a person or agent recorded.

    Keeps the last exact next action, the existing notes and an INCOMPLETE handoff marker: an automatic
    refresh (context compaction, supervisor exit) must never turn an interrupted handoff into a clean one.
    """
    graph = load(root)
    path = root / ".engineering" / "checkpoint.md"
    old = path.read_text(encoding="utf-8") if path.exists() else ""
    ready = ready_tasks(graph)
    fallback = "Continue with {} {}".format(ready[0]["id"], ready[0]["title"]) if ready else "Inspect blockers"
    nxt = current_next_action(root) or fallback
    notes = [n for n in current_notes(old) if n != note] + [note]
    incomplete = incomplete or "Handoff: INCOMPLETE" in old
    write_text(path, render_checkpoint(graph, root, nxt, notes[-MAX_KEPT_NOTES:], incomplete))


def main(argv: Optional[List[str]] = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    sub = parser.add_subparsers(dest="cmd", required=True)
    v = sub.add_parser("validate", help="check graph structure, states and evidence")
    v.add_argument("--evidence", action="store_true", help="also report accepted tasks whose files changed")
    v.add_argument("--strict", action="store_true", help="treat stale evidence as an error")
    sub.add_parser("ready", help="list tasks whose dependencies are accepted")
    s = sub.add_parser("show", help="print one task as JSON")
    s.add_argument("task")
    st = sub.add_parser("set-state", help="move a task to a new state (not accepted)")
    st.add_argument("task")
    st.add_argument("state")
    st.add_argument("--owner")
    st.add_argument("--blocker")
    st.add_argument("--next")
    a = sub.add_parser("accept", help="accept a verifying task after checking its evidence")
    a.add_argument("task")
    f = sub.add_parser("fingerprint", help="print a task's current content fingerprint")
    f.add_argument("task")
    inv = sub.add_parser("invalidate", help="move accepted tasks to needs_reverification")
    inv.add_argument("tasks", nargs="*")
    inv.add_argument("--stale", action="store_true", help="invalidate every task with stale evidence")
    sub.add_parser("report", help="regenerate progress.md and requirements.md")
    rec = sub.add_parser("record", help="run verification commands and write the task's evidence file")
    rec.add_argument("task")
    rec.add_argument("--check", action="append", default=[], required=True, help="command to run (repeatable)")
    rec.add_argument("--reviewer", required=True, help="independent agent | self-review | ...")
    rec.add_argument("--must-fix-open", type=int, required=True)
    rec.add_argument("--finding", action="append", default=[], help="review finding and its resolution")
    rec.add_argument("--workflow", default="", help="what was exercised against real services")
    rec.add_argument("--unverified", action="append", default=[])
    rec.add_argument("--limit", action="append", default=[])
    c = sub.add_parser("checkpoint", help="write .engineering/checkpoint.md")
    c.add_argument("--next", required=True, help="the exact next action")
    c.add_argument("--note", action="append", default=[])
    c.add_argument("--incomplete", action="store_true")
    args = parser.parse_args(argv)

    root = ROOT
    graph = load(root)
    invalidated: List[str] = []
    if args.cmd == "validate":
        errors = validate(graph, root)
        for e in errors:
            print("error: " + e)
        stale = stale_tasks(graph, root) if (args.evidence or args.strict) and not errors else []
        for tid in stale:
            print(
                "{}: {}: accepted evidence no longer matches the source".format(
                    "error" if args.strict else "stale", tid
                )
            )
        if errors or (stale and args.strict):
            return 1
        print(
            "graph ok: {} tasks, {} requirements{}".format(
                len(graph["tasks"]),
                len(graph["requirements"]),
                ", {} stale".format(len(stale)) if (args.evidence or args.strict) else "",
            )
        )
        return 0
    if args.cmd == "ready":
        for t in ready_tasks(graph):
            print("{}\t{}\t{}".format(t["id"], t["state"], t["title"]))
        return 0
    if args.cmd == "show":
        print(json.dumps(get_task(graph, args.task), indent=2, ensure_ascii=False))
        return 0
    if args.cmd == "record":
        ev = record(
            get_task(graph, args.task),
            root,
            args.check,
            args.reviewer,
            args.must_fix_open,
            args.finding,
            args.workflow,
            args.unverified,
            args.limit,
        )
        for c in ev["checks"]:
            print("{:>4}  {}  ->  {}".format(c["exit_code"], c["command"], c["summary"]))
        print("result: " + ev["result"])
        return 0 if ev["result"] == "pass" else 1
    if args.cmd == "fingerprint":
        print(fingerprint(get_task(graph, args.task), root) or "no files match")
        return 0
    if args.cmd == "set-state":
        set_state(graph, args.task, args.state, root, args.owner, args.blocker, args.next)
    elif args.cmd == "accept":
        accept(graph, args.task, root)
    elif args.cmd == "invalidate":
        ids = list(args.tasks) + (stale_tasks(graph, root) if args.stale else [])
        for tid in ids:
            task = get_task(graph, tid)
            if task["state"] == "accepted":
                task["state"] = "needs_reverification"
                invalidated.append(tid)
    elif args.cmd == "report":
        write_text(root / ".engineering" / "progress.md", render_progress(graph))
        write_text(root / ".engineering" / "requirements.md", render_requirements(graph))
        return 0
    elif args.cmd == "checkpoint":
        write_text(
            root / ".engineering" / "checkpoint.md",
            render_checkpoint(graph, root, args.next, args.note, args.incomplete),
        )
        return 0
    errors = validate(graph, root)
    if errors:
        print("\n".join("error: " + e for e in errors), file=sys.stderr)
        return 1  # graph (and evidence) left untouched when the change would break it
    save(graph, root)
    if args.cmd == "accept":
        print(get_task(graph, args.task)["fingerprint"])
    for tid in invalidated:
        print("invalidated " + tid)
    return 0


if __name__ == "__main__":
    sys.exit(main())
