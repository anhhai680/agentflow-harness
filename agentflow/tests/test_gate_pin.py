"""Issue 345: a run's `gates` and `gate_sets` are those of the pack committed at the last `main` commit it took in
(`config_trust.pin_gates`); every other setting stays the main checkout's."""

from __future__ import annotations

import copy
from pathlib import Path

import pytest
import yaml

from agentflow import accept, config_trust, pipeline
from agentflow.config import FLOOR_ID, ConfigError, load_config
from agentflow.gitops import merge_in_progress
from agentflow.pipeline import RunOptions, start
import test_sync
from conftest import run_git
from late_review_kit import LATE, finding, late_entries, verdict
from test_pipeline import _user_file
from test_sync import BASE, SYNC, go, own_work, resolving, target_moves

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


@pytest.mark.parametrize(("had", "sync"), [("", False), ("", True), ("ok", True)])
def test_a_probe_gate_only_the_newer_pack_has_is_left_out_until_the_merge(flow_repo, git, had, sync):
    patch = {"vuln": {"probe": had}} if had else {}
    pack_file, text = committed(flow_repo, patch)
    run = begin(flow_repo)
    data = yaml.safe_load(text)
    data["gates"]["extra"] = {"run": "echo extra"}
    data["lanes"] = [*data["lanes"], "vuln"]
    data["vuln"] = {"probe": "extra", "sync": sync}
    newer = yaml.safe_dump(data, sort_keys=False)
    pack_file.write_text(newer, encoding="utf-8")

    cfg = resumed(run, pack_file).cfg

    # no probe means the run can't pass the vuln floor; the Backlog can't sync alerts without one
    kept = (had, sync and bool(had))
    assert (cfg.vuln.probe, cfg.vuln.sync) == kept
    assert (cfg.raw["vuln"]["probe"], cfg.raw["vuln"]["sync"]) == kept
    (skipped,) = flow_repo.events(run, "config_reload_skipped")
    assert "vuln.probe" in skipped["changed"]

    merged(flow_repo, git, run, newer)
    assert config_trust.take_gates(run, cfg)
    assert (cfg.vuln.probe, cfg.vuln.sync) == ("extra", sync)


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


def merged(flow_repo, git, run, pack_text: str) -> None:
    """`pack_text` lands on `origin` and the run records that it merged it."""
    target_moves(flow_repo, git, {PACK: pack_text})
    run.emit("base_synced", key="ship/finish", target=git(flow_repo.origin, "rev-parse", "next").strip())


def holds(cfg, what: str) -> bool:
    """Whether `cfg` holds what `only_on_main(what)` adds."""
    if what == "step":
        return "extra_check" in [s.id for s in cfg.phases["build"].steps]
    if what == "obligation":
        return "extra_ob" in cfg.policy.obligations
    return cfg.guardrails.constraint_gates == ["extra"]


@pytest.mark.parametrize("live", [False, True])
@pytest.mark.parametrize("what", ["step", "obligation", "override"])
def test_what_was_left_out_is_back_after_the_merge(flow_repo, git, what, live):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    data = yaml.safe_load(text)
    only_on_main(data, what)
    newer = yaml.safe_dump(data, sort_keys=False)
    loop = resumed(run, pack_file) if live else None
    pack_file.write_text(newer, encoding="utf-8")
    if loop is None:
        loop = resumed(run, pack_file)  # left out
    else:
        loop.reload()  # skipped
    assert flow_repo.events(run, "config_reload_skipped") and not holds(loop.cfg, what)
    pack_file.write_text(text, encoding="utf-8")

    merged(flow_repo, git, run, newer)
    assert config_trust.take_gates(run, loop.cfg)

    assert holds(loop.cfg, what) and "extra" in loop.cfg.gates and loop.cfg.unfitted is None


@pytest.mark.parametrize("edit", ["broken", "phases"])
def test_a_skipped_reload_that_is_broken_in_itself_is_not_taken_up_at_the_merge(flow_repo, git, edit):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    loop = resumed(run, pack_file)
    data = yaml.safe_load(changed(text, extra="extra"))
    data["phases"]["later"] = copy.deepcopy(data["phases"]["ship"])
    pack_file.write_text("gates: [\n" if edit == "broken" else yaml.safe_dump(data, sort_keys=False), encoding="utf-8")

    loop.reload()

    assert flow_repo.events(run, "config_reload_skipped") and loop.cfg.unfitted is None
    merged(flow_repo, git, run, changed(text, run="echo merged"))
    assert config_trust.take_gates(run, loop.cfg)
    assert loop.cfg.gates["ok"].run == "echo merged" and "later" not in loop.cfg.phases


def test_a_merge_in_one_run_leaves_a_config_two_runs_share_alone(flow_repo, git):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    shared = load_config(pack_file)
    first, second = (pipeline._Loop(run, shared, RunOptions(), 0) for _ in range(2))
    before = copy.deepcopy((shared.phases, shared.gates, second.cfg.phases, second.cfg.gates))

    merged(flow_repo, git, run, listing(text, "lint", "echo lint"))
    pack_file.write_text(listing(text, "lint", "echo lint"), encoding="utf-8")
    first.cfg.unfitted = load_config(pack_file)
    assert config_trust.take_gates(run, first.cfg)

    assert (shared.phases, shared.gates, second.cfg.phases, second.cfg.gates) == before


def test_a_merged_pack_that_does_not_load_is_a_stop_that_names_it(flow_repo, gh, git):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {PACK: "gates: [\n"})
    pack_file.write_text(text, encoding="utf-8")

    assert go(flow_repo, run) == "waiting_human"

    run.refresh()
    assert run.state["waiting"]["kind"] == "blocked" and "gates of origin/next" in run.state["waiting"]["summary"]


def ship_step(data: dict, id: str) -> dict:
    return next(s for s in data["phases"]["ship"]["steps"] if s["id"] == id)


def listing(text: str, name: str, command: str) -> str:
    """`text` with the gate `name` beside `ok`, listed by the `sync` session and by a gate step after `finish`."""
    data = yaml.safe_load(text)
    data["gates"][name] = {"run": command}
    ship_step(data, "finish")["sync"]["gates"] = ["ok", name]
    data["phases"]["ship"]["steps"].append({"id": "after", "type": "gate", "gates": ["ok", name]})
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)


def test_a_merge_that_renames_a_listed_gate_moves_the_steps_in_hand(flow_repo, gh, git, tmp_path):
    pack_file, text = committed(flow_repo)
    commit_pack(flow_repo, listing(text, "lint", "echo lint"))
    flow_repo.cfg = load_config(pack_file)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    marker = tmp_path / "renamed-gate-ran"
    target_moves(flow_repo, git, {PACK: listing(text, "ruff", f"echo ruff >> '{marker}'")})

    assert go(flow_repo, run) == "done"

    assert marker.is_file()
    run.refresh()
    assert run.state["steps"]["ship/after"]["status"] == "done"  # the step after `finish` in the same walk


def test_a_late_fix_after_a_merge_that_renames_a_gate_runs_the_new_gates(flow_repo, gh, git):
    pack_file, text = committed(flow_repo)

    def reviewed(name: str) -> str:
        data = yaml.safe_load(listing(text, name, f"echo {name}"))
        late_entries(data)
        return yaml.safe_dump(data, sort_keys=False, allow_unicode=True)

    commit_pack(flow_repo, reviewed("lint"))
    flow_repo.cfg = load_config(pack_file)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"README.md": "mine\n"})
    target_moves(flow_repo, git, {"README.md": "theirs\n", PACK: reviewed("ruff")})
    late_fix = "ship/finish/late_fix-1"
    flow_repo.script({
        SYNC.format(n=1): [resolving("README.md", "both\n")],
        LATE: [verdict(finding("high")), verdict()],
        late_fix: [{"write": {"fixed.txt": "x\n"}, "result": {"status": "done", "summary": "fixed it"}}]})

    assert go(flow_repo, run) == "done", run.state["waiting"]

    assert [e["gate"] for e in flow_repo.events(run, "gate_result") if e["key"] == late_fix] == ["ok", "ruff"]
    assert flow_repo.events(run, "late_reviewed")[0]["outcome"] == "clean"


def test_a_sync_after_the_pull_request_keeps_the_full_tier_and_takes_the_new_names(flow_repo, git, monkeypatch):
    pack_file, text = committed(flow_repo)
    commit_pack(flow_repo, listing(text, "lint", "echo lint"))
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    target_moves(flow_repo, git, {PACK: listing(text, "ruff", "echo ruff")})
    loop = resumed(run, pack_file)
    loop.worktree = Path(run.state["worktree"])
    executor = loop.executor()
    phase = executor.cfg.phases["ship"]
    step = next(s for s in phase.steps if s.id == "finish")
    step.sync.gate_tier = "affected"
    ran = []
    real = executor._run_merge_gates
    monkeypatch.setattr(executor, "_run_merge_gates",
                        lambda key, names, **kw: ran.append((names, kw["tier"])) or real(key, names, **kw))

    assert executor.sync_and_push(phase, step, "ship/finish")[0] == "done"

    assert ran == [(["ok", "ruff"], "full")]


def test_a_step_held_from_before_the_merge_names_the_new_gates(flow_repo, git):
    pack_file, text = committed(flow_repo)

    def with_fix(name: str) -> str:
        data = yaml.safe_load(listing(text, name, f"echo {name}"))
        data["phases"]["ship"]["steps"].append({"id": "mend", "type": "agent", "prompt": "x", "fix": {
            "id": "fix", "type": "agent", "gates": ["ok", name]}})
        return yaml.safe_dump(data, sort_keys=False)

    commit_pack(flow_repo, with_fix("lint"))
    run = begin(flow_repo)
    loop = resumed(run, pack_file)
    held = loop.cfg.phases["ship"].steps[-1]
    merged(flow_repo, git, run, with_fix("ruff"))

    assert config_trust.take_gates(run, loop.cfg)

    assert held is loop.cfg.phases["ship"].steps[-1] and held.fix.gates == ["ok", "ruff"]


def test_what_a_resume_left_out_comes_back_once_the_merge_has_it(flow_repo, gh, git, tmp_path):
    pack_file, text = committed(flow_repo)
    run = begin(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    marker = tmp_path / "extra-gate-ran"
    data = yaml.safe_load(listing(text, "extra", f"echo extra >> '{marker}'"))
    data["gate_sets"]["security"] = ["extra"]
    data.setdefault("policy", {}).setdefault("obligations", {})["extra_ob"] = {"require": ["gates:security"]}
    data["phases"]["ship"]["steps"].append({"id": "late", "type": "gate", "gates": ["extra"]})
    target_moves(flow_repo, git, {PACK: yaml.safe_dump(data, sort_keys=False)})
    flow_repo.cfg = load_config(pack_file)

    assert go(flow_repo, run) == "done"

    assert "extra_ob" in flow_repo.events(run, "config_reload_skipped")[0]["changed"]  # the resume left it out
    (synced,) = flow_repo.events(run, "base_synced")
    assert [e for e in flow_repo.events(run, "gate_result") if e["gate"] == "extra" and e["seq"] < synced["seq"]]
    assert marker.is_file()
    run.refresh()
    assert run.state["steps"]["ship/late"]["status"] == "done"  # a step only `main` had, in the same walk
    checked = flow_repo.events(run, "conformance_checked")[-1]["obligations"]
    assert "extra_ob" in [finding["id"] for finding in checked]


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
