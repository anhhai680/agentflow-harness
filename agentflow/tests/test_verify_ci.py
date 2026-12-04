"""The verify step when CI gives the evidence (`verify.evidence: ci`): its gates run at the affected tier over what the
run changed since its fork commit, plus the test files the run's pinned snapshot says import those paths."""

from __future__ import annotations

from pathlib import Path

import pytest
from test_feature_lane import BIG
from test_graph_lane import CODE, GRAPH, _commit, events, pinned, run_verify, verify_step

from agentflow import ci_evidence, graph_pin, verification
from agentflow.feature_lane import render_pr_body

KEY = "verify/verify"
TESTS = ["tests/*.py"]
LINE = "Changed files with no local tests: "


def ci_flow(flow_repo, evidence: str = "ci", affected: bool = True):
    """`flow_repo` with the graph on, a verify gate whose `affected` command takes `tests/*.py`, and `evidence`."""
    gate = {"affected": {"run": "true {paths}", "paths": TESTS}} if affected else {}
    flow_repo.configure({**BIG, **GRAPH, "gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []},
                         "gates": {"ok": gate}, "verify": {"evidence": evidence, "ci_checks": ["ci"]}})
    _commit(flow_repo.root, CODE)
    return flow_repo


def touch(root: Path, *rels: str) -> None:
    """Change each file in the work tree after the run's fork commit, as the build phase did."""
    for rel in rels:
        target = root / rel
        target.parent.mkdir(parents=True, exist_ok=True)
        old = target.read_text(encoding="utf-8") if target.exists() else ""
        target.write_text(old + "# changed\n", encoding="utf-8")


def verify(flow_repo, run) -> list[dict]:
    """Run the verify step with its gate set; the `gate_result` events of `verify/verify`."""
    assert run_verify(flow_repo, run, verify_step(gates="verify")) == "done"
    return [e for e in events(run, "gate_result") if e["key"] == KEY]


def command(result: dict) -> str:
    return Path(result["log"]).read_text(encoding="utf-8").splitlines()[0]


def test_ci_verify_runs_affected_from_fork_base(flow_repo):
    ci_flow(flow_repo)
    run = pinned(flow_repo)
    touch(flow_repo.root, "tests/test_widget.py")
    results = verify(flow_repo, run)
    assert [(e["tier"], e["passed"]) for e in results] == [("affected", True)]
    assert command(results[0]) == "$ true tests/test_widget.py"


def test_ci_verify_adds_graph_importers(flow_repo):
    ci_flow(flow_repo)
    run = pinned(flow_repo)
    touch(flow_repo.root, "src/widget.py")  # the snapshot says tests/test_widget.py imports it
    results = verify(flow_repo, run)
    assert [e["tier"] for e in results] == ["affected"]
    assert command(results[0]) == "$ true tests/test_widget.py"


@pytest.mark.parametrize("damage", ["missing", "corrupt"])
def test_ci_verify_without_snapshot_uses_changed_paths(flow_repo, damage):
    ci_flow(flow_repo)
    run = pinned(flow_repo)
    snapshot = graph_pin.snapshot_path(run)
    assert snapshot is not None
    if damage == "missing":
        snapshot.unlink()
    else:
        snapshot.write_bytes(b"this is not a database")
    touch(flow_repo.root, "src/widget.py", "tests/test_two.py")  # the importer of src/widget.py is not found now
    results = verify(flow_repo, run)  # no stop
    assert [e["tier"] for e in results] == ["affected"]
    assert command(results[0]) == "$ true tests/test_two.py"


def test_ci_verify_gate_without_affected_runs_full(flow_repo):
    ci_flow(flow_repo, affected=False)
    run = pinned(flow_repo)
    touch(flow_repo.root, "tests/test_widget.py")
    results = verify(flow_repo, run)
    assert len(results) == 1 and results[0]["passed"] and "tier" not in results[0]
    assert command(results[0]) == "$ echo fine"


def test_ci_verify_skips_gate_with_no_mapped_path(flow_repo):
    ci_flow(flow_repo)
    run = pinned(flow_repo)
    touch(flow_repo.root, "README.md")
    results = verify(flow_repo, run)
    assert [(e["tier"], e["skipped"]) for e in results] == [("affected", True)]


def test_untested_paths_in_pr_body(flow_repo):
    _commit(flow_repo.root, {"src/b.py": "def b():\n    return 1\n"}, "b")  # no test imports it
    ci_flow(flow_repo)
    run = pinned(flow_repo)
    touch(flow_repo.root, "src/b.py", "src/widget.py")  # `src/widget.py` has its test, `src/b.py` has none
    verify(flow_repo, run)
    assert [(e["key"], e["paths"]) for e in events(run, "untested_paths")] == [(KEY, ["src/b.py"])]
    assert f"{LINE}`src/b.py`" in render_pr_body(run).splitlines()


def test_local_verify_unchanged(flow_repo):
    ci_flow(flow_repo, evidence="local")
    run = pinned(flow_repo)
    touch(flow_repo.root, "tests/test_widget.py")
    results = verify(flow_repo, run)
    assert len(results) == 1 and results[0]["passed"] and "tier" not in results[0]
    assert command(results[0]) == "$ echo fine"
    assert events(run, "untested_paths") == []
    assert LINE not in render_pr_body(run)


# --------------------------------------------------------------------------- the pure rules


def test_untested_keeps_the_paths_no_pattern_matches():
    changed = ["src/a.py", "tests/test_a.py", "README.md", "tests/sub/test_b.py"]
    assert ci_evidence.untested(changed, TESTS) == ["src/a.py", "README.md", "tests/sub/test_b.py"]
    assert ci_evidence.untested(changed, []) == changed
    assert ci_evidence.untested([], TESTS) == []


def test_render_pr_names_each_untested_path_in_backticks():
    story = verification.Story((), (), (), 0)
    assert verification.render_pr(True, story, None) == []
    assert verification.render_pr(True, story, None, untested=["src/a.py", "src/b.py"]) == [
        f"{LINE}`src/a.py`, `src/b.py`"]
    assert verification.render_pr(False, None, None, ["x.py"]) == [verification.NOT_RUN, f"{LINE}`x.py`"]
    assert verification.render_pr(True, story, None, untested=["a`b.py"]) == [f"{LINE}`a'b.py`"]
