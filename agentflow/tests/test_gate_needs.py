"""The keys `gates.<name>.needs` and `gate_sets.lockfiles`: how they load, order and validate, and a gate that runs
also running the gates it needs."""
from __future__ import annotations

import dataclasses
import os
import shlex
from types import SimpleNamespace

import pytest

from agentflow import init, sync_lane, vuln, vuln_batch
from agentflow.config import ADVISORY_CLEARED, ADVISORY_PRESENT, Affected, ConfigError, Gate, load_config
from agentflow.config_validate import validate
from agentflow.gate_select import LOCKFILES, cycle, order
from agentflow.gates import GateResult, command_digest, record_results, run_gates, run_gates_reusing
from conftest import PYTHON_CONFIG


def made(**needs: tuple[str, ...]) -> dict[str, Gate]:
    return {name: Gate(name=name, run="true", needs=wanted) for name, wanted in needs.items()}


def found(tmp_cfg, patch: dict, path: str) -> list[tuple[str, str]]:
    """The (level, message) pairs at `path` that loading and validating the patched pack gives."""
    config = tmp_cfg(patch)
    try:
        issues = validate(load_config(config), config.parent.parent)
    except ConfigError as exc:
        return [("error", exc.message)] if exc.path == path else []
    return [(issue.level, issue.message) for issue in issues if issue.path == path]


def test_order():
    gates = made(build=(), types=("build",), e2e=("types",), lint=())
    assert order(["lint", "e2e", "types"], gates) == ["lint", "build", "types", "e2e"]
    assert order(["types", "build"], gates) == ["build", "types"]


def test_order_ends_on_a_cycle():
    assert order(["a", "b"], made(a=("b",), b=("a",))) == ["b", "a"]
    assert order(["a"], made(a=("a",))) == ["a"]


def test_order_leaves_out_a_need_that_is_no_gate():
    assert order(["a"], made(a=("nope",))) == ["a"]


def test_cycle():
    assert cycle(made(a=("b",), b=("a",))) == ["a", "b", "a"]
    assert cycle(made(x=("a",), a=("b",), b=("a",))) == ["a", "b", "a"]  # without the way into it
    assert cycle(made(a=("b", "c"), b=("c",), c=())) == []  # a gate needed twice is no cycle
    assert cycle(made(a=("nope",))) == []


def test_needs_loads(tmp_cfg):
    cfg = load_config(tmp_cfg({"gates": {"a": {"run": "true", "needs": ["b"]}, "b": {"run": "true"}}}))
    assert cfg.gates["a"].needs == ("b",) and cfg.gates["b"].needs == ()


def test_validate_accepts_a_need(tmp_cfg):
    gates = {"a": {"run": "true", "needs": ["b"], "group": "g"}, "b": {"run": "true", "group": "g"}}
    assert found(tmp_cfg, {"gates": gates}, "gates.a.needs") == []


@pytest.mark.parametrize(("needs", "other", "text"), [
    ("b", {}, "a list of gate names"),
    ([1], {}, "a list of gate names"),
    (["nope"], {}, "'nope' is not a defined gate"),
    (["a"], {}, "needs itself"),
    (["b"], {"needs": ["a"]}, "a -> b -> a"),
    (["b"], {"group": "slow"}, "another `group`"),
], ids=["a-string", "a-number", "unknown", "itself", "cycle", "another-group"])
def test_validate_refuses(tmp_cfg, needs, other, text):
    gates = {"a": {"run": "true", "needs": needs}, "b": {"run": "true", **other}}
    [(level, message)] = found(tmp_cfg, {"gates": gates}, "gates.a.needs")
    assert level == "error" and text in message


def test_validate_names_a_cycle_beside_a_gate_that_needs_itself(tmp_cfg):
    gates = {"a": {"run": "true", "needs": ["a"]}, "b": {"run": "true", "needs": ["c"]},
             "c": {"run": "true", "needs": ["b"]}}
    [(level, message)] = found(tmp_cfg, {"gates": gates}, "gates.b.needs")
    assert level == "error" and "b -> c -> b" in message


@pytest.mark.parametrize(("member", "lanes", "levels"), [
    ({"run": "true"}, ["feature", "vuln"], ["error"]),
    ({"run": "true", "inputs": ["web/**"]}, ["feature"], ["warning"]),
    ({"run": "true", "inputs": ["web/**"]}, ["feature", "vuln"], []),
], ids=["no-inputs", "no-vuln-lane", "right"])
def test_the_lockfiles_set(tmp_cfg, member, lanes, levels):
    patch = {"lanes": lanes, "gates": {"locked": member}, "gate_sets": {LOCKFILES: ["locked"]}}
    assert [level for level, _ in found(tmp_cfg, patch, "gate_sets.lockfiles")] == levels


def test_an_absent_lockfiles_set_gives_no_issue(tmp_cfg):
    assert found(tmp_cfg, {"lanes": ["feature"]}, "gate_sets.lockfiles") == []


# --------------------------------------------------------------------------- running: a gate runs what it needs


@pytest.fixture
def ran(tmp_path):
    """`ran()`: the names the gates of `logged` appended, in order."""
    path = tmp_path / "ran.txt"

    def read() -> list[str]:
        return path.read_text().split() if path.exists() else []

    read.path = path
    return read


def logged(ran, name: str, *needs: str, then: str = "true", **more) -> Gate:
    """A gate that appends its name to the `ran` file, outside the work tree."""
    return Gate(name=name, run=f"echo {name} >> {shlex.quote(str(ran.path))}; {then}", needs=needs, **more)


def cfg_of(*gates: Gate, **more):
    cfg = load_config(PYTHON_CONFIG)
    return dataclasses.replace(cfg, gates={g.name: g for g in gates}, gate_sets={}, **more)


def recorded(run, cfg, tree: str, name: str, *, passed: bool = True, skipped: bool = False,
             tier: str = "full") -> None:
    """One earlier `gate_result` of `name` on `tree`, as `record_results` writes it."""
    cmd = command_digest(cfg.gates[name], cfg.defaults.env)
    record_results(run, "build/one", [GateResult(name, passed, skipped, "", None, "", cmd=cmd, tier=tier)], tree)


def reuse(run, cfg, tmp_git, tmp_path, names: list[str], tree: str = "T1") -> list[GateResult]:
    return run_gates_reusing(cfg, run, "verify/verify", names, tmp_git, tmp_path / "logs", tree)


def reused_names(run) -> list[list[str]]:
    return [e["gates"] for e in run.events.read() if e["type"] == "gates_reused"]


@pytest.mark.parametrize("tier", ["full", "affected"])
def test_a_need_runs_first_at_both_tiers(ran, tmp_git, tmp_path, tier):
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build"))
    results = run_gates(cfg, ["types"], tmp_git, tmp_path / "logs", tier=tier, changed=["src/app.py"])
    assert ran() == ["build", "types"]
    assert [(r.name, r.passed, r.tier) for r in results] == [("build", True, "full"), ("types", True, "full")]


def test_a_chain_and_a_shared_need_run_once(ran, tmp_git, tmp_path):
    cfg = cfg_of(logged(ran, "e2e", "types"), logged(ran, "types", "build"), logged(ran, "lint", "build"),
                 logged(ran, "build"))
    results = run_gates(cfg, ["e2e", "lint"], tmp_git, tmp_path / "logs")
    assert ran() == ["build", "types", "e2e", "lint"]
    assert [r.name for r in results] == ran()


@pytest.mark.parametrize("asked", [["types"], ["build", "types"]], ids=["pulled-in", "also-asked"])
def test_a_need_uses_its_own_run(ran, tmp_git, tmp_path, asked):
    narrow = Affected(f"echo narrow >> {shlex.quote(str(ran.path))}; : {{paths}}", ["src/**"])
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build", affected=narrow, inputs=["api/**"]))
    results = run_gates(cfg, asked, tmp_git, tmp_path / "logs", tier="affected", changed=["src/app.py"])
    assert ran() == ["build", "types"]
    assert [(r.name, r.tier) for r in results] == [("build", "full"), ("types", "full")]


@pytest.mark.parametrize("skip", [{"inputs": ["web/**"]}, {"when_exists": "web/package.json"}],
                         ids=["inputs", "when-exists"])
def test_a_skipped_gate_pulls_nothing_in(ran, tmp_git, tmp_path, skip):
    cfg = cfg_of(logged(ran, "types", "build", **skip), logged(ran, "build"))
    results = run_gates(cfg, ["types"], tmp_git, tmp_path / "logs", tier="affected", changed=["src/app.py"])
    assert ran() == []
    assert [(r.name, r.skipped) for r in results] == [("types", True)]


def test_a_failed_need_does_not_stop_its_needer(ran, tmp_git, tmp_path):
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build", then="exit 1"))
    results = run_gates(cfg, ["types"], tmp_git, tmp_path / "logs")
    assert ran() == ["build", "types"]
    assert [(r.name, r.passed) for r in results] == [("build", False), ("types", True)]


def test_a_passed_need_is_reused(run, ran, tmp_git, tmp_path):
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build"))
    recorded(run, cfg, "T1", "build")
    recorded(run, cfg, "T2", "build", passed=False, skipped=True)  # a skip in between doesn't matter
    results = reuse(run, cfg, tmp_git, tmp_path, ["types"])
    assert ran() == ["types"]
    assert [(r.name, r.passed, r.reused_from) for r in results] == [("build", True, "build/one"), ("types", True, None)]
    assert reused_names(run) == [["build"]]


@pytest.mark.parametrize("asked", [["types"], ["build", "types"]], ids=["pulled-in", "also-asked"])
def test_a_need_whose_last_run_failed_runs_again(run, ran, tmp_git, tmp_path, asked):
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build"))
    recorded(run, cfg, "T1", "build")
    recorded(run, cfg, "T1", "build", passed=False)
    results = reuse(run, cfg, tmp_git, tmp_path, asked)
    assert ran() == ["build", "types"]
    assert [(r.name, r.reused_from) for r in results] == [("build", None), ("types", None)]
    assert reused_names(run) == []


@pytest.mark.parametrize("asked", [["types"], ["build", "types"]], ids=["pulled-in", "also-asked"])
@pytest.mark.parametrize("last", [{"tree": "T2"}, {"tree": "T1", "tier": "affected"}], ids=["another-tree", "affected"])
def test_a_need_whose_last_pass_is_not_reusable_runs_again(run, ran, tmp_git, tmp_path, last, asked):
    """`build` has a reusable pass on T1, but a later pass on T2, or a partial one, left the output `types` would read."""
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build"))
    recorded(run, cfg, "T1", "build")
    recorded(run, cfg, name="build", **last)
    results = reuse(run, cfg, tmp_git, tmp_path, asked)
    assert ran() == ["build", "types"]
    assert [(r.name, r.reused_from) for r in results] == [("build", None), ("types", None)]
    assert reused_names(run) == []


def test_a_reused_gate_pulls_nothing_in(run, ran, tmp_git, tmp_path):
    cfg = cfg_of(logged(ran, "types", "build"), logged(ran, "build"))
    recorded(run, cfg, "T1", "types")
    recorded(run, cfg, "T1", "build")
    results = reuse(run, cfg, tmp_git, tmp_path, ["types"])
    assert ran() == []
    assert [r.name for r in results] == ["types"]
    assert reused_names(run) == [["types"]]


def test_a_need_behind_a_reused_need_still_counts(run, ran, tmp_git, tmp_path):
    cfg = cfg_of(logged(ran, "e2e", "types"), logged(ran, "types", "build"), logged(ran, "build"))
    recorded(run, cfg, "T1", "types")
    results = reuse(run, cfg, tmp_git, tmp_path, ["e2e"])
    assert ran() == ["build", "e2e"]
    assert [(r.name, r.reused_from) for r in results] == [("build", None), ("types", "build/one"), ("e2e", None)]


def test_the_sync_baseline_ignores_a_need(ran, tmp_git, tmp_path, monkeypatch):
    """`build` fails on the target and names the same file as `types`, which passes there: `types` is the branch's."""
    cfg = cfg_of(logged(ran, "types", "build", affected=Affected(f"echo types >> {shlex.quote(str(ran.path))}; : {{paths}}", ["src/**"])),
                 logged(ran, "build", then="echo 'src/app.py:1: error'; exit 1"))
    monkeypatch.setattr(sync_lane, "merge_target", lambda worktree: "HEAD")
    monkeypatch.setattr(sync_lane, "worktrees_root", lambda cfg, repo: tmp_path / "trees")
    logs = tmp_path / "logs"
    lane = SimpleNamespace(cfg=cfg, worktree=tmp_git, run=SimpleNamespace(id="r1", repo=tmp_git,
                                                                           gate_log_dir=lambda key: logs),
                           _tree_paths=lambda treeish: {"src/app.py"})
    failed = GateResult("types", False, False, "exit 1", None, "", raw_tail="src/app.py:1: error")
    assert sync_lane.SyncLane._target_red(lane, "ship/sync", [failed]) == []
    assert ran() == ["build", "types"]


def test_a_single_gate_result_is_the_asked_one(ran, tmp_git, tmp_path, monkeypatch):
    """The probe needs `build`: the verdict reads the probe's output and exit code."""
    ghsa = "GHSA-2345-6789-cfgh"
    probe = logged(ran, "probe", "build", then=f"echo {ghsa}; exit 1")
    cfg = cfg_of(probe, logged(ran, "build"))
    cfg = dataclasses.replace(cfg, vuln=dataclasses.replace(cfg.vuln, probe="probe"))
    monkeypatch.setattr(vuln, "read_alert", lambda folder: {})
    monkeypatch.setattr(vuln_batch, "unskipped", lambda facts, events: [])
    monkeypatch.setattr(vuln_batch, "union", lambda targets: {"ids": [ghsa]})
    run = SimpleNamespace(dir=tmp_path, events=SimpleNamespace(read=list), emit=lambda type, **data: None,
                          gate_log_dir=lambda key: tmp_path / "logs")
    verdict, matched, result = vuln.run_probe(cfg, run, tmp_git, "build/patch", ADVISORY_PRESENT)
    assert (result.name, verdict, matched) == ("probe", "present", [ghsa])
    assert ran() == ["build", "probe"]


@pytest.mark.parametrize(("need", "want"), [
    ({"then": "exit 1"}, ("failed", False)),
    ({}, ("absent", True)),
    ({"then": "exit 1", "when_exists": "no-such-dir"}, ("absent", True)),
], ids=["failed", "passed", "skipped"])
def test_a_probe_whose_need_failed_never_clears(ran, tmp_git, tmp_path, monkeypatch, need, want):
    """The probe exits clean and names no id, but `build` failed: it may have read missing or stale output."""
    probe = logged(ran, "probe", "build", then="echo No known vulnerabilities found")
    cfg = cfg_of(probe, logged(ran, "build", **need))
    cfg = dataclasses.replace(cfg, vuln=dataclasses.replace(cfg.vuln, probe="probe"))
    monkeypatch.setattr(vuln, "read_alert", lambda folder: {})
    monkeypatch.setattr(vuln_batch, "standing", lambda facts, events: vuln_batch.Standing((), ()))
    monkeypatch.setattr(vuln_batch, "union", lambda targets: {"ids": ["GHSA-2345-6789-cfgh"]})
    events: list[dict] = []
    run = SimpleNamespace(dir=tmp_path, events=SimpleNamespace(read=list),
                          emit=lambda type, **data: events.append(data), gate_log_dir=lambda key: tmp_path / "logs")
    verdict, matched, result = vuln.run_probe(cfg, run, tmp_git, "build/patch", ADVISORY_CLEARED)
    [checked] = events
    assert (verdict, matched, checked["verdict"], checked["ok"]) == (want[0], [], *want)
    assert ran()[-1] == "probe" and result.name == "probe"  # the probe still ran
    if want[0] == "failed":
        assert "'build'" in result.reason and "exit 1" in result.reason and checked["reason"] == result.reason


def test_an_init_baseline_row_is_the_asked_gate(ran, tmp_git, tmp_path):
    cfg = cfg_of(logged(ran, "up", "tool"), logged(ran, "types", "build"), logged(ran, "tool"),
                 logged(ran, "build", then="exit 1"))
    rows = init._run_all(cfg, [cfg.gates["up"]], [cfg.gates["types"]], tmp_git, tmp_path / "logs",
                         dict(os.environ), set())
    assert [(row.gate, row.status) for row in rows] == [("up", "pass"), ("types", "pass")]
    assert ran() == ["tool", "up", "build", "types"]
