"""Issue 345: a run's `gates` and `gate_sets` are those of the pack committed at the last `main` commit it took in
(`config_trust.pin_gates`); every other setting stays the main checkout's."""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from agentflow import accept, config_trust, pipeline
from agentflow.config import FLOOR_ID, ConfigError, load_config
from agentflow.gitops import merge_in_progress
from agentflow.pipeline import RunOptions, start
import test_sync
from conftest import run_git
from test_pipeline import _user_file
from test_sync import BASE, go, own_work, target_moves

PACK = ".agentflow/config.yaml"
gh = test_sync.gh  # the fake `gh` fixture, under its own name here


def committed(flow_repo, patch: dict | None = None) -> tuple[Path, str]:
    """The configured pack, committed on the fork branch and loaded from the main checkout: its path and its text."""
    flow_repo.configure({**BASE, **(patch or {})})
    text = Path(flow_repo.cfg.path).read_text(encoding="utf-8")
    pack_file = flow_repo.root / PACK
    commit_pack(flow_repo, text)
    flow_repo.cfg = load_config(pack_file)
    return pack_file, text


def commit_pack(flow_repo, text: str) -> None:
    pack_file = flow_repo.root / PACK
    pack_file.parent.mkdir(exist_ok=True)
    pack_file.write_text(text, encoding="utf-8")
    run_git(flow_repo.root, "add", PACK)
    run_git(flow_repo.root, "commit", "-q", "-m", "pack")
    run_git(flow_repo.root, "push", "-q", "origin", "next")


def changed(text: str, gate: str = "ok", run: str = "echo newer", extra: str = "") -> str:
    """`text` with `gate` running `run`, and with `extra` a new gate that a step and `gate_sets.verify` then name."""
    data = yaml.safe_load(text)
    data["gates"][gate] = {"run": run}
    if extra:
        data["gates"][extra] = {"run": "echo extra"}
        data["gate_sets"]["verify"] = [gate, extra]
        step = next(s for p in data["phases"].values() for s in p["steps"] if isinstance(s, dict) and s.get("gates"))
        step["gates"] = [extra]
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def begin(flow_repo):
    return start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))


def resumed(run, pack_file: Path) -> pipeline._Loop:
    """The loop a new runner builds: the main checkout's file as it is now."""
    return pipeline._Loop(run, load_config(pack_file), RunOptions(), 0)


@pytest.mark.parametrize("commit", [False, True])
def test_a_resumed_run_keeps_the_gates_of_its_fork_commit(flow_repo, commit):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    if commit:
        commit_pack(flow_repo, changed(text))
    else:
        pack_file.write_text(changed(text), encoding="utf-8")
    _user_file("defaults:\n  run_budget_usd: 7\n")

    loop = resumed(run, pack_file)

    assert loop.cfg.gates["ok"].run == "echo fine"
    assert loop.cfg.defaults.run_budget_usd == 7


def test_a_reload_that_names_a_gate_the_run_lacks_is_skipped(flow_repo):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    loop = resumed(run, pack_file)

    pack_file.write_text(changed(text, extra="extra"), encoding="utf-8")
    loop.reload()

    last = run.events.read()[-1]
    assert last["type"] == "config_reload_skipped" and "'extra' is neither a gate nor a gate set" in last["reason"]
    assert loop.cfg.gate_sets["verify"] == ["ok"] and "extra" not in loop.cfg.gates


def test_a_resume_that_names_a_gate_the_run_lacks_goes_on_with_the_committed_gates(flow_repo):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    pack_file.write_text(changed(text, extra="extra"), encoding="utf-8")
    _user_file("defaults:\n  run_budget_usd: 7\n")
    main = load_config(pack_file)
    fork = load_config(pack_file, data=text.encode())

    loop = resumed(run, pack_file)

    assert loop.cfg.gate_sets["verify"] == ["ok"] and loop.cfg.gates["ok"].run == "echo fine"
    assert loop.cfg.defaults.run_budget_usd == 7  # the user file still applies
    phase, at = gated(main)
    assert loop.cfg.phases[phase].steps[at].gates == fork.phases[phase].steps[at].gates
    (skipped,) = flow_repo.events(run, "config_reload_skipped")
    assert "'extra' is neither a gate nor a gate set" in skipped["reason"]
    assert main.phases[phase].steps[at].id in skipped["changed"]
    assert skipped["commit"] == run.state["base_sha"]


def gated(cfg) -> tuple[str, int]:
    """Where `changed(..., extra=...)` put the new gate: the phase and the step's index."""
    return next((name, i) for name, phase in cfg.phases.items() for i, s in enumerate(phase.steps)
                if s.gates == ["extra"])


def tightened(text: str) -> str:
    """`changed(text, extra="extra")` with every fence the owner can tighten after the fork."""
    data = yaml.safe_load(changed(text, extra="extra"))
    data.setdefault("ci", {})["auto_merge"] = []
    guardrails = data.setdefault("guardrails", {})
    guardrails["forbidden_paths"] = [*guardrails.get("forbidden_paths", []), "secrets/**"]
    guardrails["reject_trailers"] = [*guardrails.get("reject_trailers", []), "Extra-Approved-By"]
    data["phases"]["build"]["needs_approval"] = True
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def fences(cfg) -> tuple:
    return (cfg.ci["auto_merge"], cfg.guardrails.forbidden_paths, cfg.guardrails.reject_trailers,
            {name: phase.needs_approval for name, phase in cfg.phases.items()})


@pytest.mark.parametrize("live", [False, True])
def test_fences_tightened_after_the_fork_survive_a_config_that_names_an_unknown_gate(flow_repo, live):
    pack_file, text = committed(flow_repo, {"ci": {"auto_merge": ["feature"]},
                                            "phases": {"build": {"needs_approval": False}}})
    run = begin(flow_repo)
    pack_file.write_text(tightened(text), encoding="utf-8")
    cfg = load_config(pack_file)
    expected = fences(cfg)

    if live:
        config_trust.take_gates(run, cfg)
    else:
        cfg = resumed(run, pack_file).cfg

    assert cfg.gates["ok"].run == "echo fine" and "extra" not in cfg.gates
    assert fences(cfg) == expected
    assert "secrets/**" in cfg.guardrails.forbidden_paths and cfg.ci["auto_merge"] == []


def only_on_main(data: dict, what: str) -> None:
    data["gates"]["extra"] = {"run": "echo extra"}
    if what == "step":
        data["phases"]["build"]["steps"].append({"id": "extra_check", "type": "gate", "gates": ["extra"]})
    elif what == "obligation":
        data["gate_sets"]["extra_set"] = ["extra"]
        data.setdefault("policy", {}).setdefault("obligations", {})["extra_ob"] = {"require": ["gates:extra_set"]}
    else:
        data.setdefault("guardrails", {})["constraint_override"] = {"trailer": "Constraints-Approved-By",
                                                                    "gates": ["extra"]}
        data["guardrails"]["reject_trailers"] = ["Constraints-Approved-By"]


@pytest.mark.parametrize("what", ["step", "obligation", "override"])
def test_what_only_the_newer_pack_has_is_left_out(flow_repo, what):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    data = yaml.safe_load(text)
    only_on_main(data, what)
    pack_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    cfg = resumed(run, pack_file).cfg

    assert "extra" not in cfg.gates
    assert "extra_check" not in [s.id for s in cfg.phases["build"].steps]
    assert "extra_ob" not in cfg.policy.obligations
    assert cfg.guardrails.constraint_gates == [] and cfg.guardrails.constraint_trailer == ""
    assert FLOOR_ID in cfg.policy.obligations
    assert flow_repo.events(run, "config_reload_skipped")


@pytest.mark.parametrize("session", ["review", "fix", "sync"])
def test_a_session_is_never_left_without_its_gates(flow_repo, session):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    data = yaml.safe_load(text)
    data["gates"]["extra"] = {"run": "echo extra"}
    data["phases"]["build"]["steps"].append(
        {"id": "extra_work", "type": "agent", "prompt": "x", session: {"id": session, "type": "agent",
                                                                      "gates": ["extra"]}})
    pack_file.write_text(yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    with pytest.raises(ConfigError, match="extra_work"):
        resumed(run, pack_file)


def test_a_merge_a_person_committed_and_accepted_moves_the_gates(flow_repo, gh, git, monkeypatch):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {PACK: changed(text, run="exit 1")})
    assert go(flow_repo, run) == "waiting_human"
    worktree = Path(run.state["worktree"])
    run_git(worktree, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "--no-edit")
    for name in ("AGENTFLOW_STEP", "AGENTFLOW_RUN"):
        monkeypatch.delenv(name, raising=False)

    event = accept.accept(run, flow_repo.cfg, run_git(worktree, "rev-parse", "HEAD").strip(), by="Test")

    assert event["target"] == git(flow_repo.origin, "rev-parse", "next").strip()
    pack_file.write_text(text, encoding="utf-8")
    assert resumed(run, pack_file).cfg.gates["ok"].run == "exit 1"


def test_an_acceptance_without_a_merge_keeps_the_fork_commits_gates(flow_repo):
    pack_file, _ = committed(flow_repo)
    run = begin(flow_repo)
    run.emit("commits_accepted", target=None)

    assert resumed(run, pack_file).cfg.gates["ok"].run == "echo fine"


def test_a_fork_commit_without_a_pack_keeps_the_main_checkouts_gates(flow_repo):
    flow_repo.configure(BASE)
    pack_file = flow_repo.install_pack()
    flow_repo.cfg = load_config(pack_file)
    run = begin(flow_repo)
    pack_file.write_text(changed(pack_file.read_text(encoding="utf-8")), encoding="utf-8")

    assert resumed(run, pack_file).cfg.gates["ok"].run == "echo newer"


def test_a_run_on_another_config_keeps_its_own_gates(flow_repo, tmp_path):
    _, text = committed(flow_repo)
    other = tmp_path / "other.yaml"
    other.write_text(changed(text), encoding="utf-8")
    flow_repo.cfg = load_config(other)
    run = begin(flow_repo)

    assert resumed(run, other).cfg.gates["ok"].run == "echo newer"


def test_a_committed_pack_that_cannot_be_loaded_is_not_replaced_by_the_main_checkouts(flow_repo):
    pack_file, text = committed(flow_repo)
    commit_pack(flow_repo, "gates: [\n")
    pack_file.write_text(text, encoding="utf-8")  # fixed in the main checkout only
    flow_repo.cfg = load_config(pack_file)
    run = begin(flow_repo)

    with pytest.raises(ConfigError, match="as committed at|cannot read"):
        resumed(run, pack_file)


@pytest.mark.parametrize("event", ["sync_started", "base_synced"])
def test_gates_never_come_from_a_commit_that_is_not_on_the_target(flow_repo, event):
    """A merge's target is read from the work tree's `MERGE_HEAD`, so one that isn't on `origin` chooses no command."""
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    worktree = Path(run.state["worktree"])
    (worktree / PACK).write_text(changed(text, run="true"), encoding="utf-8")
    run_git(worktree, "add", PACK)
    run_git(worktree, "-c", "user.name=T", "-c", "user.email=t@example.com", "commit", "-q", "-m", "not on main")
    forged = run_git(worktree, "rev-parse", "HEAD").strip()
    merge_head = run_git(worktree, "rev-parse", "--git-path", "MERGE_HEAD").strip()
    (worktree / merge_head).write_text(forged + "\n", encoding="utf-8")
    run.emit(event, key="ship/finish", target_sha=forged, target=forged)

    assert resumed(run, pack_file).cfg.gates["ok"].run == "echo fine"


def test_the_merge_is_checked_with_the_merged_commits_gates(flow_repo, gh, git, tmp_path):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    marker = tmp_path / "merged-gate-ran"
    target_moves(flow_repo, git, {PACK: changed(text, run=f"echo merged >> '{marker}'")})

    assert go(flow_repo, run) == "done"

    assert marker.is_file()
    assert flow_repo.events(run, "base_synced")
    pack_file.write_text(text, encoding="utf-8")  # the main checkout's file goes back; the run has the merge's gates
    assert resumed(run, pack_file).cfg.gates["ok"].run.startswith("echo merged")


def test_a_merge_left_in_progress_resumes_with_the_gates_of_the_commit_being_merged(flow_repo, gh, git):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {PACK: changed(text, run="exit 1")})

    assert go(flow_repo, run) == "waiting_human"
    worktree = Path(run.state["worktree"])
    assert merge_in_progress(worktree) and not flow_repo.events(run, "base_synced")

    pack_file.write_text(text, encoding="utf-8")
    assert resumed(run, pack_file).cfg.gates["ok"].run == "exit 1"
    run_git(worktree, "merge", "--abort")
    assert resumed(run, pack_file).cfg.gates["ok"].run == "echo fine"
