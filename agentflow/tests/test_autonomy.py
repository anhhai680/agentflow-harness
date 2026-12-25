"""The runner on its own: phases that move on, findings that hold a phase back, stops it settles itself,
and the stops that stay a human's. `configure(autopilot=True)` is the workflow as shipped."""

from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
import yaml

from agentflow import autonomy, hitl, layers, preflight
from agentflow.autonomy import blocking_of, eligible, is_blocking, phase_findings, recommended_answers, round_limit
from agentflow.config import NEVER_RESOLVED, load_config
from agentflow.config_validate import validate
from agentflow.hitl import answer, approve, reject
from agentflow.preflight import Probe
from agentflow.pipeline import RunOptions, advance, approval_text, start
from agentflow.state import Run
from conftest import PYTHON_CONFIG

AGENTFLOW = Path(__file__).resolve().parents[1]
REPO = AGENTFLOW.parent
PIPE = {"gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []}}
SPEC = "docs/specs/SPEC-demo.md"
SPEC_TEXT = "# Spec: `demo`\n\n**Status: approved** 2026-10-01\n\n## Objective\n\nMẫu.\n\n## Open Questions\n\nNone for this module.\n"
PLAN = "docs/plans/2026-10-29-demo.md"
PLAN_TEXT = "# Plan: demo\n\n### Task 1: First thing\n\n**Depends on:** none\n\n- [ ] **Step 1: Do it**\n"
BLOCKING = {"severity": "blocking", "file": "src/one.py", "line": 3, "text": "Thiếu kiểm tra quyền"}
MEDIUM = {"severity": "medium", "file": "compose.yaml", "line": 19, "text": "Mật khẩu mặc định"}
MINOR = {"severity": "minor", "file": "src/one.py", "line": 9, "text": "đổi tên biến"}
RED = "build/regression_test"
RESOLVE = f"{RED}/resolve-1"
IMPL = "build/build/task-1/implement"
REVIEW = "build/build/task-1/review"
GOOD_TEST = {"result": {"status": "done", "summary": "red", "signals": {"test_command": "test -f fixed.txt"}}}
FIXED = {"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}
BLOCKED = {"result": {"status": "blocked", "summary": "cannot go on"}}


def done(summary: str = "ok", **extra) -> dict:
    return {"result": {"status": "done", "summary": summary, **extra}}


def question(kind: str = "spec_gap", recommended: bool = True) -> dict:
    return {"id": "q1", "question": "Lưu trong bao lâu?", "evidence": [], "kind": kind,
            "options": [{"key": "A", "label": "1 giờ", "recommended": recommended}, {"key": "B", "label": "1 ngày"}]}


@pytest.fixture
def auto(flow_repo):
    flow_repo.configure(PIPE, autopilot=True)
    return flow_repo


@pytest.fixture
def notified(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr("agentflow.hitl.notify", lambda cfg, title, message, run=None: seen.append(message))
    return seen


def begin_bug(flow, to: str = "review") -> Run:
    """A bug run, with `define` already approved: it walks the phases that need no human."""
    run = start(flow.cfg, flow.root, "bug", {"task": "đăng nhập lỗi"}, RunOptions(to_phase=to))
    assert advance(run, flow.cfg, RunOptions()) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "define"
    approve(run, "define", by="me")
    return run


def go(flow, run: Run) -> str:
    return advance(run, flow.cfg, RunOptions())


def called(flow) -> list[str]:
    return [c["step"] for c in flow.calls()]


# --------------------------------------------------------------------------- the shipped workflow


def test_shipped_config_says_who_approves_on_every_phase():
    raw = load_config(PYTHON_CONFIG)
    assert {name: phase.needs_approval for name, phase in raw.phases.items()} == {
        "define": True, "plan": True, "build": False, "verify": False, "review": False, "ship": False}
    assert {name for name, phase in raw.phases.items() if phase.resolve} == {"build", "verify", "review"}
    assert all("needs_approval" in raw.raw["phases"][name] for name in raw.phases)


@pytest.mark.parametrize("path", ["autonomy.py", "ci_lane.py"])
def test_the_runner_never_names_a_phase(path):
    text = (AGENTFLOW / path).read_text(encoding="utf-8")
    assert not re.search(r"""["'](define|plan|build|verify|review|ship)["']""", text)


# The runner merges only for a lane in `ci.auto_merge` (off by default), and only through these modules: the argv
# builder, the ci step that calls it, the guarded `gh pr merge` wrapper, `doctor`'s read of the repository's
# merge-method settings, `azure_checks.py`'s pure table from `ci.merge_method` to Azure's completion strategy, and for
# GitLab `forge_gitlab.py`'s merge call, pinned to the pushed sha, with `gitlab_merge.py`'s pure rules for it.
# Nothing else in the engine, no prompt and no pack config may name a merge.
MERGE_MODULES = {
    "auto_merge.py", "azure_checks.py", "ci_lane.py", "doctor.py", "forge_github.py", "forge_gitlab.py", "gitlab_merge.py",
}


def test_nothing_in_agentflow_can_merge():
    merge = re.compile(r"""["']merge["']|pr\s+merge|--auto\b|--admin\b""")
    others = [p for p in AGENTFLOW.glob("*.py") if p.name not in MERGE_MODULES]
    for path in [*others, *AGENTFLOW.glob("prompts/*.md"), PYTHON_CONFIG]:
        assert not merge.search(path.read_text(encoding="utf-8")), path


def test_no_merge_module_builds_a_forbidden_flag():
    # `--admin`, `--auto` and `--delete-branch` are named only in `forge_github.pr_merge`, which refuses them.
    flag = re.compile(r"""["']--(admin|auto|delete-branch)["']""")
    for name in MERGE_MODULES - {"forge_github.py"}:
        assert not flag.search((AGENTFLOW / name).read_text(encoding="utf-8")), name


def test_phase_missing_needs_approval_fails_validate(tmp_cfg):
    def strip(data):
        del data["phases"]["build"]["needs_approval"]

    cfg = load_config(tmp_cfg(strip))
    assert cfg.phases["build"].needs_approval is True  # a config that skipped validate keeps its human
    assert any(i.path == "phases.build.needs_approval" for i in validate(cfg, REPO))


@pytest.mark.parametrize("value", ["false", 0, None])
def test_only_a_real_false_drops_the_human(tmp_cfg, value):
    cfg = load_config(tmp_cfg(lambda data: data["phases"]["build"].update(needs_approval=value)))
    assert cfg.phases["build"].needs_approval is True
    assert any(i.path == "phases.build.needs_approval" for i in validate(cfg, REPO))


@pytest.mark.parametrize("kind", NEVER_RESOLVED)
def test_a_human_only_stop_cannot_be_listed(tmp_cfg, kind):
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"]["resolve_kinds"].update({kind: 1})))
    assert any(kind in i.path for i in validate(cfg, REPO))


@pytest.mark.parametrize("kind", ["new_advisory", "dependency_review_failed"])
def test_a_dependency_review_stop_is_always_a_humans(tmp_cfg, kind):
    assert kind in NEVER_RESOLVED  # only a person accepts a head the dependency review stopped
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"]["resolve_kinds"].update({kind: 1})))
    assert [i.level for i in validate(cfg, REPO) if i.path == f"autonomy.resolve_kinds.{kind}"] == ["error"]


def test_claim_lost_is_never_resolved_by_autonomy(tmp_cfg):
    assert "claim_lost" in NEVER_RESOLVED  # only a person decides whose claim the item is
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"]["resolve_kinds"].update({"claim_lost": 1})))
    assert [i.level for i in validate(cfg, REPO) if i.path == "autonomy.resolve_kinds.claim_lost"] == ["error"]


# --------------------------------------------------------------------------- findings


def test_findings_fail_closed(cfg):
    keeps = [{"severity": s} for s in ("minor", "LOW", "info", "nit")]
    blocks = [{"severity": s} for s in ("blocking", "critical", "medium", "whatever", "")] + [{}]
    assert blocking_of(cfg, keeps) == []
    assert blocking_of(cfg, blocks) == blocks
    assert blocking_of(cfg, ["a bare string"]) == [{"text": "a bare string"}]


def test_a_review_with_no_findings_moves_on_by_itself(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert not auto.events(run, "phase_approval_raised")[1:]  # only `define` asked
    approved = auto.events(run, "phase_approved")
    assert [(e["phase"], e["by"]) for e in approved[1:]] == [("build", "runner"), ("verify", "runner"), ("review", "runner")]
    assert all(run.state["phases"][p]["handoff"] for p in ("build", "verify", "review"))


def test_a_blocking_branch_review_is_planned_fixed_and_reviewed_again(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                 "review/branch_review": [done("một lỗi", findings=[BLOCKING]), done("sạch")],
                 "review/fix_findings": [{"write": {"src/one.py": "x = 2\n"}, **done("đã sửa")}]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    steps = called(auto)
    plan, fix = steps.index("review/plan_fixes"), steps.index("review/fix_findings")
    reviews = [i for i, s in enumerate(steps) if s == "review/branch_review"]
    assert reviews[0] < plan < fix < reviews[1] and len(reviews) == 2
    rejected = auto.events(run, "phase_rejected")
    assert [(e["phase"], e["by"]) for e in rejected] == [("review", "runner")] and BLOCKING["text"] in rejected[0]["note"]
    assert not auto.events(run, "hitl_raised")
    assert [e["phase"] for e in auto.events(run, "phase_approval_raised")] == ["define"]
    assert any(e["type"] == "step_committed" and e["key"] == "review/fix_findings" for e in run.events.read())


def test_a_clean_re_review_leaves_no_finding_open_in_the_pr_body(auto):
    # Issue #95: round 1 raises a blocking and a minor finding, the fix round follows, and round 2 is clean.
    # The last `step_findings` of the review must then be empty, so `Findings left open` lists nothing for it.
    from agentflow.feature_lane import _open_findings

    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                 "review/branch_review": [done("hai lỗi", findings=[BLOCKING, MINOR]), done("sạch")],
                 "review/fix_findings": [{"write": {"src/one.py": "x = 2\n"}, **done("đã sửa")}]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert called(auto).count("review/branch_review") == 2
    events = run.events.read()
    rounds = [e for e in auto.events(run, "step_findings") if e["key"] == "review/branch_review"]
    assert [[f["text"] for f in e["findings"]] for e in rounds] == [[BLOCKING["text"], MINOR["text"]], []]
    assert [line for line in _open_findings(run.state, events, run.id) if "review/branch_review" in line] == []


def test_a_medium_finding_blocks_too(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                 "review/branch_review": [done("ổn", findings=[MEDIUM]), done("sạch")]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert len(auto.events(run, "phase_rejected")) == 1


def test_a_minor_finding_does_not_hold_the_phase(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED], "review/branch_review": [done("ổn", findings=[MINOR])]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert not auto.events(run, "phase_rejected")
    assert auto.events(run, "step_findings")[-1]["findings"][0]["text"] == MINOR["text"]


def test_a_verify_finding_gets_a_fix_round(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED], "verify/verify": [done("thiếu", findings=[BLOCKING]), done("sạch")]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert [e["phase"] for e in auto.events(run, "phase_rejected")] == ["verify"]
    assert "verify/plan_fixes" in called(auto) and "verify/fix_findings" in called(auto)


def test_a_verify_refine_round_ends_with_verify(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED], "verify/verify": [done("thiếu", findings=[BLOCKING]), done("sạch")]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert [e["phase"] for e in auto.events(run, "phase_rejected")] == ["verify"]
    steps = called(auto)
    assert "review/plan_fixes" not in steps and "review/fix_findings" not in steps  # review inherits no round
    assert "review/branch_review" in steps
    assert run.state["refine"] is None


def drop_verify_fix_steps(data: dict) -> None:
    """The engine default's shape: `verify` holds no fix plan of its own."""
    steps = data["phases"]["verify"]["steps"]
    steps[:] = [s for s in steps if s.get("id") not in ("plan_fixes", "fix_findings")]


def test_a_verify_without_a_fix_plan_reruns_only_verify(auto):
    auto.configure(PIPE, autopilot=True, edit=drop_verify_fix_steps)
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED], "verify/verify": [done("thiếu", findings=[BLOCKING]), done("sạch")]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    assert [e["phase"] for e in auto.events(run, "phase_rejected")] == ["verify"]
    runs = [c for c in auto.calls() if c["step"] == "verify/verify"]
    assert len(runs) == 2
    assert "--resume" not in runs[1]["argv"]  # a fresh session, told the last findings
    assert BLOCKING["text"] in runs[1]["argv"][-1]
    steps = called(auto)
    assert not {"verify/plan_fixes", "review/plan_fixes", "review/fix_findings"} & set(steps)
    assert run.state["refine"] is None


def test_a_verify_finding_that_outlasts_its_rounds_is_not_sent_to_a_fix_plan(auto, notified):
    auto.configure(PIPE, autopilot=True, edit=drop_verify_fix_steps)
    rounds = round_limit(auto.cfg)
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                 "verify/verify": [done("thiếu", findings=[BLOCKING])] * (rounds + 1)})
    run = begin_bug(auto)
    assert go(auto, run) == "awaiting_approval"  # the rounds are used up: the phase goes to a human
    assert run.state["waiting"]["phase"] == "verify"
    assert [e["phase"] for e in auto.events(run, "phase_rejected")] == ["verify"] * rounds
    assert called(auto).count("verify/verify") == rounds + 1  # the first session and one per round, nothing more
    assert not {"verify/plan_fixes", "verify/fix_findings", "review/branch_review"} & set(called(auto))
    page = approval_text(auto.cfg, run, "verify")
    assert "1 blocking finding(s) are still open" in page and BLOCKING["text"] in page


def test_verify_cannot_clear_its_own_finding_by_answering_unchanged(auto):
    unchanged = {"result": {"status": "unchanged", "summary": "không có gì đổi"}}
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                 "verify/verify": [done("thiếu", findings=[BLOCKING]), unchanged, done("sạch")]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    second = [c for c in auto.calls() if c["step"] == "verify/verify"][1]
    assert "--resume" not in second["argv"]  # a fresh session, told the last findings
    assert BLOCKING["text"] in second["argv"][-1]
    assert auto.events(run, "result_reminded")  # `unchanged` is no verify


def test_a_paused_run_starts_no_resolver(auto):
    auto.script({RED: [BLOCKED]})
    run = begin_bug(auto, to="build")
    real = run.emit

    def pausing(type, by="runner", **data):
        event = real(type, by, **data)
        if type == "hitl_raised":
            real("run_paused", "me")
        return event

    run.emit = pausing
    assert go(auto, run) == "paused"
    assert not auto.events(run, "resolve_started")


def test_findings_that_never_clear_reach_a_human_with_the_findings_shown(auto, notified):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                 "review/branch_review": [done("lỗi", findings=[BLOCKING])] * 3})
    run = begin_bug(auto)
    assert go(auto, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "review"
    assert len(auto.events(run, "phase_rejected")) == 2  # `autonomy.finding_rounds`
    page = approval_text(auto.cfg, run, "review")
    assert "1 blocking finding(s) are still open" in page and BLOCKING["text"] in page and "src/one.py:3" in page
    assert any("Phase review is done" in text for text in notified)
    approve(run, "review", by="me")
    assert go(auto, run) == "done"


def carrying(flow) -> None:
    flow.configure({**PIPE, "autonomy": {"residual_findings": "carry"}}, autopilot=True)


def test_medium_findings_left_after_the_rounds_are_carried_to_the_pull_request(flow_repo, notified):
    carrying(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("vẫn còn", findings=[MEDIUM, MINOR])] * 3})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "done"  # no approval page: the run went on by itself
    assert len(flow_repo.events(run, "phase_rejected")) == 2  # the refine rounds still ran first
    assert [e["phase"] for e in flow_repo.events(run, "phase_approval_raised")] == ["define"]
    (carried,) = flow_repo.events(run, "findings_carried")
    assert carried["phase"] == "review" and [f["text"] for f in carried["findings"]] == [MEDIUM["text"]]
    approved = [e for e in flow_repo.events(run, "phase_approved") if e["phase"] == "review"]
    assert [(e["by"], e.get("carried")) for e in approved] == [("runner", 1)]
    assert any("carried 1 medium finding(s) of review" in text for text in notified)
    assert not any("Phase review is done" in text for text in notified)
    from agentflow import conformance

    reviewed = conformance._step(flow_repo.cfg, run.events.read(), "branch_review", [])
    assert not reviewed.ok  # a carried finding is no human's approval: the audit misses it, and no auto-merge follows


@pytest.mark.parametrize("finding", [BLOCKING, {**MEDIUM, "severity": "high"}, {**MEDIUM, "severity": "critical"},
                                     {**MEDIUM, "severity": ""}, {"text": "no severity"}])
def test_only_medium_findings_are_ever_carried(flow_repo, finding):
    carrying(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("vẫn còn", findings=[MEDIUM, finding])] * 3})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "review"
    assert not flow_repo.events(run, "findings_carried")


def test_carry_still_runs_every_refine_round_first(flow_repo):
    carrying(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("ổn", findings=[MEDIUM]), done("sạch")]})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "done"
    assert len(flow_repo.events(run, "phase_rejected")) == 1  # fixed in round 1: nothing left to carry
    assert not flow_repo.events(run, "findings_carried")


HIGH = {**MEDIUM, "severity": "high", "text": "Cổng mở cho mọi người"}


def issuing(flow) -> None:
    flow.configure({**PIPE, "autonomy": {"residual_findings": "issue"}}, autopilot=True)


def test_medium_and_high_findings_left_after_the_rounds_are_queued(flow_repo, notified):
    issuing(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("vẫn còn", findings=[MEDIUM, HIGH, MINOR])] * 3})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "done"  # no human stop
    assert len(flow_repo.events(run, "phase_rejected")) == 2
    (queued,) = flow_repo.events(run, "findings_queued")
    assert queued["phase"] == "review" and [f["severity"] for f in queued["findings"]] == ["medium", "high"]
    assert all(len(f["digest"]) == 16 and f["key"] == "review/branch_review" for f in queued["findings"])
    approved = [e for e in flow_repo.events(run, "phase_approved") if e["phase"] == "review"]
    assert [(e["by"], e.get("queued")) for e in approved] == [("runner", 2)]
    assert not flow_repo.events(run, "findings_carried")
    assert any("queued 2 finding(s) of review to file as issues" in text for text in notified)
    assert not any("Phase review is done" in text for text in notified)


@pytest.mark.parametrize("finding", [{**MEDIUM, "severity": "critical"}, {**MEDIUM, "severity": ""},
                                     {"text": "no severity"}])
def test_a_critical_or_unknown_finding_still_stops_for_a_person(flow_repo, finding):
    issuing(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("vẫn còn", findings=[HIGH, finding])] * 3})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "review"
    assert not flow_repo.events(run, "findings_queued")


def test_a_security_overlay_run_is_never_queued(flow_repo, monkeypatch):
    issuing(flow_repo)
    monkeypatch.setattr("agentflow.overlays.security_path", lambda cfg, ctx: True)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("vẫn còn", findings=[MEDIUM])] * 3})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "review"
    assert not flow_repo.events(run, "findings_queued")


def test_issue_mode_still_runs_every_refine_round_first(flow_repo):
    issuing(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("ổn", findings=[MEDIUM]), done("sạch")]})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "done"
    assert len(flow_repo.events(run, "phase_rejected")) == 1  # fixed in round 1: nothing left to queue
    assert not flow_repo.events(run, "findings_queued")


def test_residual_findings_default_to_a_human(auto):
    assert autonomy.residual_mode(auto.cfg) == "human"
    assert not autonomy.carries(auto.cfg, [MEDIUM])
    assert not autonomy.queues(auto.cfg, "feature", False, [MEDIUM])


def test_the_engine_default_is_issue():
    data = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    assert data["autonomy"]["residual_findings"] == "issue"
    assert data["issues"]["lane_labels"]["agentflow:review-finding"] == "bug"


@pytest.mark.parametrize(("lane", "security", "blocking", "ok"), [
    ("feature", False, [MEDIUM], True), ("bug", False, [MEDIUM, {**MEDIUM, "severity": "high"}], True),
    ("feature", False, [], False), ("feature", False, [MEDIUM, {**MEDIUM, "severity": "critical"}], False),
    ("feature", False, [{"text": "no severity"}], False), ("vuln", False, [MEDIUM], False),
    ("feature", True, [MEDIUM], False)])
def test_queues(tmp_cfg, lane, security, blocking, ok):
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"].update(residual_findings="issue")))
    assert autonomy.queues(cfg, lane, security, blocking) is ok


@pytest.mark.parametrize("mode", ["human", "carry", "Issue", True])
def test_only_the_issue_mode_queues(tmp_cfg, mode):
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"].update(residual_findings=mode)))
    assert not autonomy.queues(cfg, "feature", False, [MEDIUM])


def test_finding_untracked_is_never_resolved_by_the_runner():
    assert "finding_untracked" in NEVER_RESOLVED


@pytest.mark.parametrize(("mode", "ok"), [("human", True), ("carry", True), ("issue", True), ("Issue", False),
                                          ("Carry", False), (True, False), (1, False)])
def test_residual_findings_must_be_a_mode(tmp_cfg, mode, ok):
    cfg = load_config(tmp_cfg(lambda data: data["autonomy"].update(residual_findings=mode)))
    issues = [i for i in validate(cfg, REPO) if i.path == "autonomy.residual_findings"]
    assert (not issues) is ok
    if not ok:
        assert autonomy.residual_mode(cfg) == "human"  # a broken value never carries


def test_an_unreadable_result_is_no_clean_review(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    run.result_path("review/branch_review").write_text("not json", encoding="utf-8")
    found = phase_findings(auto.cfg, run, "review")
    assert blocking_of(auto.cfg, found) and "cannot be read" in found[0]["text"]


def test_a_refine_round_on_a_human_phase_still_goes_to_a_human(auto):
    auto.script({"define/debug": [done("đã tìm"), done("đã sửa")]})
    run = start(auto.cfg, auto.root, "bug", {"task": "đăng nhập lỗi"}, RunOptions(to_phase="define"))
    assert go(auto, run) == "awaiting_approval"
    reject(run, "define", by="me", note="xem lại")
    assert go(auto, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "define"


# --------------------------------------------------------------------------- stops the runner settles


def test_a_blocked_step_goes_to_a_resolver_then_back_to_its_session(auto, notified):
    auto.script({RED: [BLOCKED, GOOD_TEST], RESOLVE: [done("nguyên nhân: thiếu tệp")], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert called(auto)[-4:-1] == [RED, RESOLVE, RED] or RESOLVE in called(auto)
    assert not any("cannot go on" in text for text in notified)
    finished = auto.events(run, "resolve_finished")
    assert finished[0]["stop_kind"] == "blocked" and "nguyên nhân" in finished[0]["summary"]
    reopened = auto.events(run, "step_reopened")[0]
    assert reopened["reason"] == "resolve" and "nguyên nhân" in reopened["note"]
    assert not auto.events(run, "hitl_approved")  # nobody approved anything
    assert run.state["resolving"] is None


def test_the_resolver_gets_the_stop_on_opus_and_the_step_keeps_its_session(auto):
    auto.script({RED: [BLOCKED, GOOD_TEST], RESOLVE: [done("đã rõ")], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    resolver = next(c for c in auto.calls() if c["step"] == RESOLVE)
    assert "opus" in resolver["argv"] and "--resume" not in resolver["argv"]
    assert "--resume" in [c for c in auto.calls() if c["step"] == RED][-1]["argv"]


FACT = "the runner's shell sets X_URL to an unreachable host"


def resolver_done(*facts: str, summary: str = "đã rõ") -> dict:
    return done(summary, facts=list(facts))


def test_a_fact_a_resolver_finds_reaches_the_next_session(auto):
    auto.script({RED: [BLOCKED, GOOD_TEST], RESOLVE: [resolver_done(FACT)], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert [(e["text"], e["key"]) for e in auto.events(run, "run_fact")] == [(FACT, RESOLVE)]
    assert run.state["facts"] == [{"text": FACT, "key": RESOLVE}]
    prompt = next(c for c in auto.calls() if c["step"] == "build/fix")["argv"][-1]  # a step that starts after it
    assert f"## What this run already found\n\nEarlier sessions of this run established these. Check one before relying on it; do not diagnose it again.\n\n- {FACT}\n\n## Step `" in prompt


def test_the_same_fact_from_a_second_resolver_is_not_added_twice(auto):
    auto.script({RED: [BLOCKED, BLOCKED, GOOD_TEST], RESOLVE: [resolver_done(FACT)],
                 f"{RED}/resolve-2": [resolver_done(FACT.upper(), "another thing", FACT)], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert [e["text"] for e in auto.events(run, "run_fact")] == [FACT, "another thing"]
    assert [f["text"] for f in run.state["facts"]] == [FACT, "another thing"]


def test_facts_in_a_step_that_is_not_a_resolver_are_ignored(auto):
    auto.script({RED: [{"result": {**GOOD_TEST["result"], "facts": [FACT]}}], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert not auto.events(run, "run_fact") and run.state["facts"] == []
    assert "What this run already found" not in next(c for c in auto.calls() if c["step"] == "build/fix")["argv"][-1]


def test_a_resolver_that_names_no_facts_adds_none(auto):
    auto.script({RED: [BLOCKED, GOOD_TEST], RESOLVE: [done("đã rõ")], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert not auto.events(run, "run_fact") and run.state["facts"] == []
    assert "What this run already found" not in next(c for c in auto.calls() if c["step"] == "build/fix")["argv"][-1]


def test_a_second_resolver_is_told_what_the_first_found_for_another_step(auto):
    auto.script({RED: [BLOCKED, GOOD_TEST], RESOLVE: [done("x" * 700)],
                 "build/fix": [BLOCKED, FIXED], "build/fix/resolve-1": [done("thứ hai")]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    first = next(c for c in auto.calls() if c["step"] == RESOLVE)["argv"][-1]
    second = next(c for c in auto.calls() if c["step"] == "build/fix/resolve-1")["argv"][-1]
    assert "Earlier resolver findings in this run" not in first  # nothing earlier, and it is not its own
    assert "### Earlier resolver findings in this run" in second
    assert f"- `{RED}`: " + "x" * 600 + "\n" in second and "x" * 601 not in second  # cut to 600 characters


def test_the_report_keeps_the_last_three_findings_of_other_steps(auto):
    run = auto.new_run()
    for n in range(5):
        run.emit("resolve_finished", key=f"build/step-{n}", stop_kind="blocked", summary=f"finding {n}")
    run.emit("resolve_finished", key="build/mine", stop_kind="blocked", summary="my own")
    report = auto.executor(run).stop_report("build/mine")
    assert "### Earlier resolver findings in this run" in report
    assert [n for n in range(5) if f"finding {n}" in report] == [2, 3, 4] and "my own" not in report
    assert "### Earlier resolver findings" not in auto.executor(auto.new_run()).stop_report("build/mine")


def test_a_step_that_stays_blocked_stops_for_a_human_after_its_attempts(auto, notified):
    auto.script({RED: [BLOCKED] * 3, f"{RED}/resolve-2": [done("vẫn chưa")]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["key"] == RED
    assert len(auto.events(run, "resolve_started")) == 2  # `autonomy.resolve_kinds.blocked`
    assert sum("cannot go on" in text for text in notified) == 1


def test_a_resolver_that_is_blocked_is_a_human_stop_with_its_diagnosis(auto, notified):
    auto.script({RED: [BLOCKED], RESOLVE: [{"result": {"status": "blocked", "summary": "cần khóa API"}}]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["key"] == RESOLVE
    assert any("cần khóa API" in text for text in notified)


def test_a_runner_killed_mid_resolve_finishes_it_first(auto):
    auto.script({RED: [BLOCKED, GOOD_TEST], RESOLVE: [BLOCKED, done("xong")], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    approve(run, RESOLVE, by="me")
    assert go(auto, run) == "done"
    assert auto.events(run, "resolve_finished")
    assert run.state["resolving"] is None


def test_a_human_stop_gives_fresh_attempts(auto):
    auto.script({RED: [BLOCKED] * 4 + [GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    approve(run, RED, by="me")
    assert go(auto, run) == "done"
    assert len(auto.events(run, "resolve_started")) == 3
    assert called(auto).count(f"{RED}/resolve-3") == 1  # a fresh attempt is a new session, never a finished one


def test_a_repeat_through_the_resolver_path_names_it(flow_repo, notified):
    # A resolver's reopened session is a new one (`step_reopened`, not a `hitl_approved`), so what it leaves is a
    # plain `blocked` with no count: under the shipped `resolve_kinds.blocked_repeat: 2`, in a `resolve: true`
    # phase, the "blocked again" wording never reaches a human. The runner hands a `blocked_repeat` stop to a human
    # directly only when its resolve attempts for the kind are spent (here: none for it), so this test needs 0.
    flow_repo.configure({"autonomy": {"resolve_kinds": {"blocked_repeat": 0}}}, autopilot=True)
    flow_repo.script({RED: [BLOCKED] * 10})
    auto, run = flow_repo, begin_bug(flow_repo, to="build")
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked"
    assert not any("blocked again for the same reason" in text for text in notified)  # the first stop is plain
    approve(run, RED, by="me", note="I changed the environment")
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked_repeat" and run.state["waiting"]["times"] == 2
    assert any("blocked again for the same reason after 1 approval(s)" in text for text in notified)


# --------------------------------------------------------------------------- a stop's class

FIX = "build/fix"
FIX_RESOLVE = f"{FIX}/resolve-1"
FLAKY = done("flaky", stop_class="flaky")
FLAKY_FACT = f"flaky: suite failed in {FIX}, then passed twice when run alone"


def gate_failing(flow, tmp_path: Path, runs: int) -> Path:
    """`verify` is one gate, `suite`, that fails its first `runs` runs and passes after; no fix attempts, so its first
    failure stops `build/fix`. The counter it keeps lives outside the repository."""
    counter = tmp_path / "suite-runs"
    script = f'n=$(cat "{counter}" 2>/dev/null || echo 0); echo $((n + 1)) > "{counter}"; test "$n" -ge {runs}'
    flow.configure({**PIPE, "gate_sets": {**PIPE["gate_sets"], "verify": ["suite"]}, "gates": {"suite": {"run": script}},
                    "defaults": {"fix_attempts": 0}}, autopilot=True)
    return counter


def classified(flow, run: Run) -> list[tuple]:
    return [(e["key"], e.get("session_key"), e["stop_class"], e["action"]) for e in flow.events(run, "stop_classified")]


def flaky_facts(flow, run: Run) -> list[tuple]:
    return [(e["text"], e["key"]) for e in flow.events(run, "run_fact") if e["text"].startswith("flaky: ")]


def test_a_flaky_gate_is_confirmed_and_recorded(flow_repo, tmp_path):
    counter = gate_failing(flow_repo, tmp_path, runs=1)
    flow_repo.script({RED: [GOOD_TEST], FIX: [FIXED, done("tiếp tục")], FIX_RESOLVE: [FLAKY]})
    run = begin_bug(flow_repo, to="build")
    assert go(flow_repo, run) == "done"
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "flaky", "confirmed")]
    assert flaky_facts(flow_repo, run) == [(FLAKY_FACT, FIX_RESOLVE)]
    assert run.state["steps"][FIX]["status"] == "done"
    assert not [e for e in flow_repo.events(run, "gate_result") if str(e.get("key")).startswith(f"{FIX}/flaky")]
    assert counter.read_text().strip() == "4"  # the step's failure, two reruns alone, then the step's own pass


def test_a_gate_that_fails_again_is_not_flaky(flow_repo, tmp_path):
    gate_failing(flow_repo, tmp_path, runs=10**6)
    flow_repo.script({RED: [GOOD_TEST], FIX: [FIXED] + [done("lại")] * 3, FIX_RESOLVE: [FLAKY],
                      f"{FIX}/resolve-2": [FLAKY]})
    run = begin_bug(flow_repo, to="build")
    assert go(flow_repo, run) == "waiting_human"
    flaky = [c for c in classified(flow_repo, run) if c[2] == "flaky"]
    assert flaky and {c[3] for c in flaky} == {"not_confirmed"}
    assert not flaky_facts(flow_repo, run)


def test_a_flaky_claim_after_a_change_records_no_fact(flow_repo, tmp_path):
    counter = gate_failing(flow_repo, tmp_path, runs=1)
    flow_repo.script({RED: [GOOD_TEST], FIX: [FIXED, done("tiếp tục")],
                      FIX_RESOLVE: [{"write": {"notes.txt": "đã sửa\n"}, **FLAKY}]})
    run = begin_bug(flow_repo, to="build")
    assert go(flow_repo, run) == "done"
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "flaky", "tree_changed")]
    assert not flaky_facts(flow_repo, run)
    assert counter.read_text().strip() == "2"  # nothing was rerun alone: the step's failure, then its own pass


def test_a_resume_does_not_classify_again(flow_repo, tmp_path, monkeypatch):
    gate_failing(flow_repo, tmp_path, runs=1)
    flow_repo.script({RED: [GOOD_TEST], FIX: [FIXED, done("tiếp tục")], FIX_RESOLVE: [FLAKY]})
    run = begin_bug(flow_repo, to="build")
    real = autonomy.run_gates
    paused: list[bool] = []

    def pausing(*args, **kwargs):  # a human pauses the run while the first rerun is on
        results = real(*args, **kwargs)
        if not paused:
            paused.append(True)
            run.emit("run_paused", "me")
        return results

    monkeypatch.setattr(autonomy, "run_gates", pausing)
    assert go(flow_repo, run) == "paused"
    assert run.state["resolving"] is not None  # the resolve is left open
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "flaky", "halted")]
    assert go(flow_repo, run) == "done"
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "flaky", "halted")]
    assert len(paused) == 1  # no rerun after the resume
    assert not flaky_facts(flow_repo, run)
    assert run.state["resolving"] is None


def test_a_class_with_no_routing_is_recorded_only(flow_repo, tmp_path):
    counter = gate_failing(flow_repo, tmp_path, runs=1)
    flow_repo.script({RED: [GOOD_TEST], FIX: [FIXED, done("tiếp tục")],
                      FIX_RESOLVE: [done("hợp đồng", stop_class="spec_gap")]})
    run = begin_bug(flow_repo, to="build")
    assert go(flow_repo, run) == "done"
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "spec_gap", "none")]
    assert counter.read_text().strip() == "2"


def test_only_the_last_gate_run_of_the_step_counts(auto):
    run = auto.new_run()
    resolver = autonomy.Resolver(auto.cfg, run, auto.executor(run))
    key, session = "build/x", "build/x/resolve-1"
    assert resolver._confirm_flaky(key, session, changed=False) == "no_failed_gate"
    run.emit("gate_result", key=key, gate="ok", passed=False, skipped=False)
    run.emit("step_retry", key=key)
    run.emit("gate_result", key=key, gate="ok", passed=True, skipped=False)  # a later run that passed
    run.emit("gate_result", key="build/y", gate="ok", passed=False, skipped=False)  # another step's
    assert resolver._confirm_flaky(key, session, changed=False) == "no_failed_gate"
    run.emit("step_retry", key=key)
    run.emit("gate_result", key=key, gate="test_command", passed=False, skipped=False)
    assert resolver._confirm_flaky(key, session, changed=False) == "not_confirmed"  # no gate, so nothing to rerun
    assert resolver._confirm_flaky(key, session, changed=True) == "tree_changed"
    assert not auto.events(run, "run_fact")


def test_spent_attempts_are_recorded_as_a_repeated_failure_once(auto, notified):
    auto.script({RED: [BLOCKED] * 3, f"{RED}/resolve-2": [done("vẫn chưa")]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    assert not autonomy.Resolver(auto.cfg, run, auto.executor(run)).take_over()  # the same stop, looked at again
    repeated = [c for c in classified(auto, run) if c[2] == "repeated_failure"]
    assert repeated == [(RED, None, "repeated_failure", "human")]


def test_a_resolver_that_names_repeated_failure_still_gets_the_runners_record(auto, notified):
    auto.script({RED: [BLOCKED] * 3, RESOLVE: [done("lại nữa", stop_class="repeated_failure")],
                 f"{RED}/resolve-2": [done("vẫn chưa")]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    assert not autonomy.Resolver(auto.cfg, run, auto.executor(run)).take_over()  # spent again, no human in between
    repeated = [c for c in classified(auto, run) if c[2] == "repeated_failure"]
    assert repeated == [(RED, RESOLVE, "repeated_failure", "none"), (RED, None, "repeated_failure", "human")]


# --------------------------------------------------------------------------- an environment stop

ENVIRONMENT = done("pnpm is broken", stop_class="environment")
# `RED` names the bug lane's red-test step here, so the machine's two answers are `MACHINE_RED` and `MACHINE_GREEN`.
MACHINE_RED = Probe(False, ["gate:suite: `pnpm` is not on PATH"], "e" * 64, "f" * 64)
MACHINE_GREEN = Probe(True, [], "0" * 64, "f" * 64)


def machine(monkeypatch, *answers: Probe) -> dict:
    """`preflight.probe` gives the next of `answers` (the last one repeats); every message sent is collected."""
    seen: dict = {"probed": [], "sent": []}

    def probe(cfg, gates, cwd):
        seen["probed"].append(list(gates))
        return answers[min(len(seen["probed"]), len(answers)) - 1]

    monkeypatch.setattr("agentflow.preflight.probe", probe)
    monkeypatch.setattr("agentflow.autonomy.notify_run", lambda cfg, run, message: seen["sent"].append(message))
    monkeypatch.setattr("agentflow.hitl.notify", lambda cfg, title, message, run=None: seen["sent"].append(message))
    return seen


def environment_stop(flow, tmp_path: Path, monkeypatch, *answers: Probe, fix: list[dict] | None = None):
    """`build/fix` runs the gate `suite`, which fails once; its resolver says `environment`. The machine answers
    `answers` from the first probe on, and only messages sent after `define` count."""
    gate_failing(flow, tmp_path, runs=1)
    flow.script({RED: [GOOD_TEST], FIX: fix or [FIXED, done("tiếp tục")], FIX_RESOLVE: [ENVIRONMENT],
                 f"{FIX}/resolve-2": [ENVIRONMENT]})
    run = begin_bug(flow, to="build")
    return run, machine(monkeypatch, *answers)


def environment_raised(flow, run: Run) -> list[dict]:
    return [e for e in flow.events(run, "hitl_raised") if e["kind"] == "environment"]


def test_an_environment_stop_is_one_inbox_item(flow_repo, tmp_path, monkeypatch):
    run, seen = environment_stop(flow_repo, tmp_path, monkeypatch, MACHINE_RED)
    assert go(flow_repo, run) == "waiting_human"
    wait = run.state["waiting"]
    assert wait["kind"] == "environment" and wait["key"] == FIX and "waits on this machine" in wait["summary"]
    assert run.state["resolving"] is None
    assert [item["run_id"] for item in hitl.inbox_items(flow_repo.root)] == [run.id]
    assert len(seen["sent"]) == 1
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "environment", "handed_over")]
    assert seen["probed"] == [["suite"]]
    held = flow_repo.events(run, "environment_waiting")
    assert [(e["key"], e["digest"], e["gates"], e["kind"]) for e in held] == [(FIX, MACHINE_RED.digest, ["suite"], "fix_attempts_exhausted")]
    inbox = run.inbox_path(FIX).read_text(encoding="utf-8")
    assert MACHINE_RED.lines[0] in inbox and "pnpm is broken" in inbox and "approves this itself" in inbox


def test_environment_twice_gives_one_notification(flow_repo, tmp_path, monkeypatch):
    run, seen = environment_stop(flow_repo, tmp_path, monkeypatch, MACHINE_RED)
    assert go(flow_repo, run) == "waiting_human"
    approve(run, FIX, by="me")
    sessions = len(flow_repo.calls())
    assert go(flow_repo, run) == "waiting_human"
    assert len(environment_raised(flow_repo, run)) == 2
    assert run.state["waiting"]["kind"] == "environment"
    assert len(seen["sent"]) == 1
    assert [e["ok"] for e in flow_repo.events(run, "environment_rechecked")] == [False]
    assert len(flow_repo.calls()) == sessions  # no agent session started after the approval


def test_approve_checks_again_and_goes_on_once_green(flow_repo, tmp_path, monkeypatch):
    run, seen = environment_stop(flow_repo, tmp_path, monkeypatch, MACHINE_RED, MACHINE_GREEN)
    assert go(flow_repo, run) == "waiting_human"
    approve(run, FIX, by="me")
    assert go(flow_repo, run) == "done"
    assert [e["ok"] for e in flow_repo.events(run, "environment_rechecked")] == [True]
    assert classified(flow_repo, run)[-1] == (FIX, None, "environment", "environment_fixed")
    assert run.state["steps"][FIX]["status"] == "done"


def test_approve_with_a_note_skips_the_check(flow_repo, tmp_path, monkeypatch):
    run, seen = environment_stop(flow_repo, tmp_path, monkeypatch, MACHINE_RED)
    assert go(flow_repo, run) == "waiting_human"
    approve(run, FIX, by="me", note="fixed by hand")
    sessions = len(flow_repo.calls())
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "environment_rechecked")
    assert seen["probed"] == [["suite"]]  # only the resolver's check
    resumed = [c for c in flow_repo.calls()[sessions:] if c["step"] == FIX]
    assert resumed and "--resume" in resumed[0]["argv"] and "fixed by hand" in resumed[0]["argv"][-1]


def test_a_note_that_did_not_fix_the_machine_notifies_again(flow_repo, tmp_path, monkeypatch):
    gate_failing(flow_repo, tmp_path, runs=10**6)  # the gate never passes: the human's note did not hold
    flow_repo.script({RED: [GOOD_TEST], FIX: [FIXED, done("tiếp tục"), done("vẫn lỗi")], FIX_RESOLVE: [ENVIRONMENT],
                      f"{FIX}/resolve-2": [ENVIRONMENT]})
    run = begin_bug(flow_repo, to="build")
    seen = machine(monkeypatch, MACHINE_RED)
    assert go(flow_repo, run) == "waiting_human"
    assert len(seen["sent"]) == 1
    approve(run, FIX, by="me", note="fixed by hand")  # the human's override: no check
    assert go(flow_repo, run) == "waiting_human"  # the step fails again, its fresh resolver says `environment`
    assert run.state["waiting"]["kind"] == "environment"
    assert [e["digest"] for e in flow_repo.events(run, "environment_waiting")] == [MACHINE_RED.digest] * 2
    assert len(seen["sent"]) == 2  # the human who overrode the check is told it did not hold


def test_the_problem_back_after_a_fix_notifies_again(flow_repo, tmp_path, monkeypatch):
    run, seen = environment_stop(flow_repo, tmp_path, monkeypatch, MACHINE_RED, MACHINE_GREEN, MACHINE_RED,
                                 fix=[FIXED, BLOCKED])
    assert go(flow_repo, run) == "waiting_human"
    approve(run, FIX, by="me")
    assert go(flow_repo, run) == "waiting_human"  # green, then the step blocks and its resolver says `environment`
    assert [e["ok"] for e in flow_repo.events(run, "environment_rechecked")] == [True]
    assert [e["digest"] for e in flow_repo.events(run, "environment_waiting")] == [MACHINE_RED.digest] * 2
    assert run.state["waiting"]["kind"] == "environment"
    assert len(seen["sent"]) == 2


def test_green_probes_reopen_the_step_at_once(flow_repo, tmp_path, monkeypatch):
    run, seen = environment_stop(flow_repo, tmp_path, monkeypatch, MACHINE_GREEN)
    assert go(flow_repo, run) == "done"
    assert classified(flow_repo, run) == [(FIX, FIX_RESOLVE, "environment", "probes_green")]
    assert not environment_raised(flow_repo, run) and not flow_repo.events(run, "environment_waiting")
    assert flow_repo.events(run, "step_reopened")[-1]["key"] == FIX


def test_stop_gates_prefers_the_gates_that_ran(auto):
    cfg = auto.configure({**PIPE, "gate_sets": {**PIPE["gate_sets"], "setup": ["ok"]}}, autopilot=True)
    run = auto.new_run()
    setup = list(cfg.gate_sets["setup"])
    assert autonomy.stop_gates(cfg, run, "build/fix") == preflight.route_gates(cfg, run.state["pipeline"])
    run.emit("gate_result", key="build/fix", gate="lint", passed=False, skipped=False)
    run.emit("gate_result", key="build/fix/resolve-1", gate="lint", passed=True, skipped=False)
    run.emit("gate_result", key="build/fixer", gate="other", passed=False, skipped=False)  # another step's
    assert autonomy.stop_gates(cfg, run, "build/fix") == ["lint", *setup]


def test_stops_outside_a_resolve_phase_are_a_humans(auto, notified):
    auto.script({"define/debug": [BLOCKED]})
    run = start(auto.cfg, auto.root, "bug", {"task": "đăng nhập lỗi"}, RunOptions())
    assert go(auto, run) == "waiting_human"
    assert not auto.events(run, "resolve_started")
    assert any("cannot go on" in text for text in notified)


def test_a_budget_stop_is_never_settled(flow_repo, notified):
    flow_repo.configure({**PIPE, "defaults": {"run_budget_usd": 0.0001, "run_budget_hard_usd": 0.0001}}, autopilot=True)
    flow_repo.script({"define/debug": [{**done("ok"), "cost": 1.0}]})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "budget_exceeded"
    assert not flow_repo.events(run, "resolve_started")


def test_crossing_the_soft_budget_is_never_a_stop(flow_repo, notified):
    flow_repo.configure({**PIPE, "defaults": {"run_budget_usd": 0.0001, "run_budget_hard_usd": 100}}, autopilot=True)
    flow_repo.script({"define/debug": [{**done("ok"), "cost": 1.0}]})
    run = begin_bug(flow_repo)
    go(flow_repo, run)  # the bug lane walks on to whatever stops it next, never the soft budget
    assert (run.state["waiting"] or {}).get("kind") != "budget_exceeded"
    assert len(flow_repo.events(run, "budget_soft_reached")) == 1
    assert not [e for e in flow_repo.events(run, "hitl_raised") if e["kind"] == "budget_exceeded"]
    assert sum("soft budget" in text for text in notified) == 1


# --------------------------------------------------------------------------- questions


def begin_feature(flow, plan: str = PLAN_TEXT) -> Run:
    """A feature run past `plan`, with the spec and the plan (one task by default) written."""
    flow.script({"define/draft": [{"write": {SPEC: SPEC_TEXT}, **done("drafted")}],
                 "plan/plan": [{"write": {PLAN: plan}, **done("planned")}]})
    run = start(flow.cfg, flow.root, "feature", {"module": "demo"}, RunOptions(to_phase="build"))
    for phase in ("define", "plan"):
        assert go(flow, run) == "awaiting_approval"
        approve(run, phase, by="me")
    return run


def script_more(flow, acts: dict) -> None:
    current = json.loads(flow.fake.script_path.read_text(encoding="utf-8"))
    flow.fake.script_path.write_text(json.dumps({**current, **acts}), encoding="utf-8")


def test_a_recommended_answer_is_taken_recorded_and_said_to_be_the_runners(auto, notified):
    run = begin_feature(auto)
    needs = {"result": {"status": "needs_human", "summary": "cần quyết định", "questions": [question()]}}
    script_more(auto, {IMPL: [needs, {"write": {"src/one.py": "x = 1\n"}, **done("xong")}]})
    assert go(auto, run) == "done"
    answered = auto.events(run, "hitl_answered")[-1]
    assert answered["by"] == "runner" and answered["answers"] == {"q1": "A"}
    assert f"{IMPL}/record-q1" in called(auto)  # a spec gap is filed in the spec, as a human's answer is
    assert not any("cần quyết định" in text for text in notified)


def test_no_recommended_option_stops_for_a_human(auto, notified):
    run = begin_feature(auto)
    needs = {"result": {"status": "needs_human", "summary": "cần quyết định", "questions": [question(recommended=False)]}}
    script_more(auto, {IMPL: [needs]})
    assert go(auto, run) == "waiting_human"
    assert any("cần quyết định" in text for text in notified)


def test_a_parkable_question_with_a_recommendation_is_answered_not_parked(auto):
    run = begin_feature(auto)
    needs = {"result": {"status": "needs_human", "summary": "cần", "questions": [question()], "can_continue_without": True}}
    script_more(auto, {IMPL: [needs, {"write": {"src/one.py": "x = 1\n"}, **done("xong")}]})
    assert go(auto, run) == "done"
    assert not auto.events(run, "step_parked")


# --------------------------------------------------------------------------- questions in every phase


def begin_plan(flow, plan_acts: list[dict]) -> Run:
    """A feature run at `plan`, with the spec written and `define` approved."""
    flow.script({"define/draft": [{"write": {SPEC: SPEC_TEXT}, **done("drafted")}], "plan/plan": plan_acts})
    run = start(flow.cfg, flow.root, "feature", {"module": "demo"}, RunOptions(to_phase="plan"))
    assert go(flow, run) == "awaiting_approval"
    approve(run, "define", by="me")
    return run


def asks(*questions: dict, park: bool = False) -> dict:
    return {"result": {"status": "needs_human", "summary": "cần quyết định", "questions": list(questions),
                       **({"can_continue_without": True} if park else {})}}


PLANNED = {"write": {PLAN: PLAN_TEXT}, **done("planned")}


def test_a_plan_question_with_a_recommended_option_is_answered_by_the_runner(auto, notified):
    run = begin_plan(auto, [asks(question()), PLANNED])
    assert go(auto, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "plan"  # the plan step resumed and finished
    answered = auto.events(run, "hitl_answered")
    assert [(e["key"], e["by"], e["answers"]) for e in answered] == [("plan/plan", "runner", {"q1": "A"})]
    assert called(auto).count("plan/plan") == 2
    assert "plan/plan/record-q1" in called(auto)  # a spec gap is filed in the spec, as a human's answer is
    assert "took the recommended answer(s) q1=A in plan/plan; the decision is recorded" in notified
    assert not any("cần quyết định" in text for text in notified)


@pytest.mark.parametrize("kinds", [["boundary"], ["ambiguity", "boundary"]])
def test_a_boundary_question_stops_for_a_human_in_any_phase(auto, notified, kinds):
    questions = [{**question(kind), "id": f"q{n}"} for n, kind in enumerate(kinds, 1)]
    run = begin_plan(auto, [asks(*questions)])
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["key"] == "plan/plan"
    assert not auto.events(run, "hitl_answered")
    assert any("cần quyết định" in text for text in notified)


def test_a_boundary_question_in_a_resolve_phase_stops_for_a_human(auto, notified):
    run = begin_feature(auto)
    script_more(auto, {IMPL: [asks(question("boundary"))]})
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["key"] == IMPL
    assert not auto.events(run, "hitl_answered")
    assert any("cần quyết định" in text for text in notified)


TWO_TASKS = PLAN_TEXT + "\n### Task 2: Second thing\n\n**Depends on:** none\n\n- [ ] **Step 1: Do it too**\n"


def test_a_parked_boundary_question_still_waits_for_a_human(auto, notified):
    run = begin_feature(auto, TWO_TASKS)
    script_more(auto, {IMPL: [asks(question("boundary"), park=True)]})
    assert go(auto, run) == "waiting_human"
    assert [e["key"] for e in auto.events(run, "step_parked")] == [IMPL]  # task 2 was built meanwhile
    assert run.state["waiting"]["key"] == IMPL and run.state["waiting"]["promoted"] is True
    assert run.state["waiting"]["questions"][0]["kind"] == "boundary"
    assert not auto.events(run, "hitl_answered")  # never the runner's, parked or promoted
    assert any(text.startswith(f"parked {IMPL}: blocks task 1") for text in notified)


def test_no_human_question_kinds_lets_the_runner_answer_a_boundary(flow_repo, notified):
    flow_repo.configure({**PIPE, "autonomy": {"human_question_kinds": []}}, autopilot=True)
    run = begin_plan(flow_repo, [asks(question("boundary")), PLANNED])
    assert go(flow_repo, run) == "awaiting_approval"
    assert [e["by"] for e in flow_repo.events(run, "hitl_answered")] == ["runner"]


def test_answer_recommended_off_stops_for_a_human_as_before(flow_repo, notified):
    flow_repo.configure({**PIPE, "autonomy": {"answer_recommended": False}}, autopilot=True)
    run = begin_plan(flow_repo, [asks(question("ambiguity"))])
    assert go(flow_repo, run) == "waiting_human"
    assert not flow_repo.events(run, "hitl_answered")
    assert any("cần quyết định" in text for text in notified)


def test_a_parked_task_question_outside_a_resolve_phase_is_answered_not_parked(flow_repo, notified):
    flow_repo.configure({**PIPE, "phases": {"build": {"resolve": False}}}, autopilot=True)
    run = begin_feature(flow_repo)
    script_more(flow_repo, {IMPL: [asks(question("ambiguity"), park=True), {"write": {"src/one.py": "x = 1\n"},
                                                                             **done("xong")}]})
    assert go(flow_repo, run) == "done"
    assert not flow_repo.events(run, "step_parked")
    assert [(e["key"], e["by"]) for e in flow_repo.events(run, "hitl_answered")] == [(IMPL, "runner")]


def test_a_question_asked_again_after_the_runner_answered_it_goes_to_a_human(auto, notified):
    run = begin_plan(auto, [asks(question("ambiguity")), asks(question("ambiguity"))])
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["key"] == "plan/plan"
    assert [e["by"] for e in auto.events(run, "hitl_answered")] == ["runner"]
    assert any("cần quyết định" in text for text in notified)
    assert answer(run, "plan/plan", {"q1": "B"}, by="me")  # a human's answer goes on as usual


# --------------------------------------------------------------------------- questions at an answered_file checkpoint

ASK_AT_CHECKPOINT = {"phases": {"define": {"steps": [
    {"id": "ask", "skill": "grilling", "role": "plan", "prompt": "idea.md", "output": "runs/{run}/questions.md"},
    {"id": "asked", "type": "checkpoint", "wait_for": "answered_file"},
]}}}
ASKED = "define/asked"


def begin_asking(flow, questions: list[dict], patch: dict | None = None) -> Run:
    """A feature run whose `define` asks `questions` in questions.md and waits at an `answered_file` checkpoint."""
    flow.configure({**PIPE, **ASK_AT_CHECKPOINT, **(patch or {})}, autopilot=True)
    flow.script({"define/ask": [done("asked", questions=questions)]})
    return start(flow.cfg, flow.root, "feature", {"module": "demo"}, RunOptions(to_phase="define"))


def test_a_checkpoint_question_with_a_recommended_option_is_answered_by_the_runner(flow_repo, notified):
    run = begin_asking(flow_repo, [question("ambiguity"), {**question("spec_gap"), "id": "q2"}])
    assert go(flow_repo, run) == "awaiting_approval"
    assert run.state["waiting"]["phase"] == "define"  # past the checkpoint, at the phase's own approval
    answered = flow_repo.events(run, "hitl_answered")
    assert [(e["key"], e["by"], e["answers"]) for e in answered] == [(ASKED, "runner", {"q1": "A", "q2": "A"})]
    (cleared,) = flow_repo.events(run, "checkpoint_cleared")
    assert cleared["key"] == ASKED and cleared["answers"] == {"q1": "A", "q2": "A"}
    assert hitl.parse_answers(run.questions_path()) == {"q1": "A", "q2": "A"}  # what the next step reads
    assert f"took the recommended answer(s) q1=A, q2=A in {ASKED}; the decision is recorded" in notified
    assert not any("Answer the questions" in text for text in notified)


@pytest.mark.parametrize(("questions", "patch"), [
    ([question("boundary")], None),
    ([question("ambiguity"), {**question("boundary"), "id": "q2"}], None),
    ([question(recommended=False)], None),
    ([question("ambiguity")], {"autonomy": {"answer_recommended": False}}),
    ([question("ambiguity")], {"checkpoints": {"asked": "human"}}),
    ([question("ambiguity")], {"checkpoints": {"asked": "humans"}}),  # a typo in a listed entry still asks a person
])
def test_a_checkpoint_the_runner_may_not_answer_stops_for_a_human(flow_repo, notified, questions, patch):
    run = begin_asking(flow_repo, questions, patch)
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["key"] == ASKED and run.state["waiting"]["kind"] == "checkpoint"
    assert not flow_repo.events(run, "hitl_answered")
    assert any("Answer the questions" in text for text in notified)


def test_a_persons_partial_answers_in_questions_md_stand_when_the_runner_fills_the_rest(flow_repo, notified):
    """A run that stopped at the checkpoint before the runner answered checkpoints (an older engine, or
    `answer_recommended` turned on later), half answered by a person, then resumed: the person's answer wins."""
    questions = [question("ambiguity"), {**question("spec_gap"), "id": "q2"}]
    run = begin_asking(flow_repo, questions, {"autonomy": {"answer_recommended": False}})
    assert go(flow_repo, run) == "waiting_human"
    hitl.write_answers(run.questions_path(), {"q1": "B — một ngày"})  # the person answered q1 only
    flow_repo.configure({**PIPE, **ASK_AT_CHECKPOINT}, autopilot=True)  # now the runner takes recommendations
    assert go(flow_repo, run) == "awaiting_approval"
    (answered,) = flow_repo.events(run, "hitl_answered")
    assert answered["by"] == "runner" and answered["answers"] == {"q1": "B — một ngày", "q2": "A"}
    assert hitl.parse_answers(run.questions_path()) == {"q1": "B — một ngày", "q2": "A"}
    assert f"took the recommended answer(s) q2=A in {ASKED}; the decision is recorded" in notified


def test_a_checkpoint_listed_as_the_runners_is_answered_by_the_runner(flow_repo, notified):
    run = begin_asking(flow_repo, [question("ambiguity")], {"checkpoints": {"asked": "runner"}})
    assert go(flow_repo, run) == "awaiting_approval"
    assert [e["by"] for e in flow_repo.events(run, "hitl_answered")] == ["runner"]


def test_a_checkpoint_named_human_in_the_pack_is_a_humans(auto):
    phase = auto.cfg.phases["define"]  # the fixture pack: `idea_answers: human`, on the step named idea_answers
    assert autonomy.human_checkpoint(auto.cfg, phase, "define/idea/idea_answers")
    assert not autonomy.human_checkpoint(auto.cfg, phase, "define/grill_open_questions/r1/answers")
    assert not eligible(auto.cfg, "checkpoint", "define/idea/idea_answers", [question()])


def test_a_checkpoint_without_questions_is_never_the_runners_to_settle(auto):
    cfg = auto.cfg
    assert not eligible(cfg, "checkpoint", ASKED, [])  # a plain checkpoint is a person's decision
    assert eligible(cfg, "checkpoint", ASKED, [question()])


@pytest.mark.parametrize(("questions", "want"), [
    ([question()], {"q1": "A"}),
    ([question(recommended=False)], None),
    ([], None),
    ([{"id": "q1", "options": [{"key": "A", "recommended": True}, {"key": "B", "recommended": True}]}], None),
])
def test_recommended_answers(questions, want):
    assert recommended_answers(questions) == want


# --------------------------------------------------------------------------- guards


def test_a_forbidden_edit_is_put_back_once_and_the_step_told(auto, git):
    edit = {"write": {"CONSTRAINTS.md": "weaker\n"}, **GOOD_TEST}
    auto.script({RED: [edit, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    worktree = Path(run.state["worktree"])
    assert (worktree / "CONSTRAINTS.md").read_text(encoding="utf-8") == "rules\n"
    assert auto.events(run, "forbidden_reverted")[0]["paths"] == ["CONSTRAINTS.md"]
    assert "CONSTRAINTS.md" not in git(worktree, "log", "--name-only", "--format=", auto.head() + "..HEAD")
    assert "no agent may touch" in auto.events(run, "step_reopened")[0]["note"]


def test_a_second_forbidden_edit_stops_for_a_human(auto, notified):
    edit = {"write": {"CONSTRAINTS.md": "weaker\n"}, **GOOD_TEST}
    auto.script({RED: [edit, {"write": {"CONSTRAINTS.md": "weaker still\n"}, **GOOD_TEST}]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "guard_violation"
    assert len(auto.events(run, "forbidden_reverted")) == 1
    assert any("forbidden_path" in text for text in notified)


def test_only_the_flagged_paths_move(auto):
    edit = {"write": {"CONSTRAINTS.md": "weaker\n", "src/keep.py": "x = 1\n"}, **GOOD_TEST}
    auto.script({RED: [edit, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert (Path(run.state["worktree"]) / "src/keep.py").is_file()


def test_a_new_forbidden_file_is_removed(auto):
    edit = {"write": {".claude/new.json": "{}\n"}, **GOOD_TEST}
    auto.script({RED: [edit, GOOD_TEST], "build/fix": [FIXED]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "done"
    assert not (Path(run.state["worktree"]) / ".claude/new.json").exists()


def test_an_agent_commit_is_never_put_right_by_the_runner(auto, notified):
    auto.script({RED: [{"write": {"src/x.py": "x = 1\n"}, "git_commit": "tự commit", **GOOD_TEST}]})
    run = begin_bug(auto, to="build")
    assert go(auto, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "guard_violation"
    assert not auto.events(run, "forbidden_reverted")
    assert notified


# --------------------------------------------------------------------------- review_unresolved


@pytest.fixture
def big(flow_repo):
    flow_repo.configure({**PIPE, "conditions": {"plan_is_small": {"max": 0}}}, autopilot=True)
    return flow_repo


def test_a_runner_approval_never_commits_open_findings(big, git, notified):
    run = begin_feature(big)
    script_more(big, {IMPL: [{"write": {"src/one.py": "x = 1\n"}, **done("xong")}],
                      REVIEW: [done("lỗi", findings=[BLOCKING])] * 3})
    assert go(big, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "review_unresolved"
    assert len(big.events(run, "resolve_started")) == 1
    assert not big.events(run, "task_committed")
    assert any("blocking review finding" in text for text in notified)


def test_a_resolver_that_clears_the_findings_lets_the_task_commit(big, git):
    run = begin_feature(big)
    script_more(big, {IMPL: [{"write": {"src/one.py": "x = 1\n"}, **done("xong")}],
                      REVIEW: [done("lỗi", findings=[BLOCKING]), done("lỗi", findings=[BLOCKING]), done("sạch")]})
    assert go(big, run) == "done"
    message = git(Path(run.state["worktree"]), "log", "-1", "--format=%B")
    assert "accepted by a human" not in message


def test_a_human_can_still_accept_open_findings(big, git):
    run = begin_feature(big)
    script_more(big, {IMPL: [{"write": {"src/one.py": "x = 1\n"}, **done("xong")}],
                      REVIEW: [done("lỗi", findings=[BLOCKING])] * 3})
    assert go(big, run) == "waiting_human"
    approve(run, REVIEW, by="me")
    assert go(big, run) == "done"
    assert "accepted by a human" in git(Path(run.state["worktree"]), "log", "-1", "--format=%B")


# --------------------------------------------------------------------------- the offer, and who hears of what


def test_eligible_reads_the_phase_never_a_name(flow_repo):
    cfg = flow_repo.configure({"phases": {"define": {"resolve": True}}, "autonomy": {"resolve_kinds": {"blocked": 1}}}, autopilot=True)
    assert eligible(cfg, "blocked", "define/debug", [])
    assert not eligible(cfg, "blocked", "plan/plan", [])
    assert not eligible(cfg, "blocked", "define/debug/resolve-1", [])
    assert not eligible(cfg, "budget_exceeded", "define/debug", [])


def test_a_question_is_eligible_in_every_phase_unless_a_human_must_answer_it(flow_repo):
    """A recommended answer no longer needs a `resolve: true` phase; every other kind still does."""
    cfg = flow_repo.configure({"phases": {"define": {"resolve": True}}}, autopilot=True)
    assert not cfg.phases["plan"].resolve
    assert eligible(cfg, "needs_human", "plan/plan", [question()])
    assert eligible(cfg, "needs_human", "define/debug", [question("ambiguity")])
    assert not eligible(cfg, "needs_human", "plan/plan", [question(recommended=False)])
    assert not eligible(cfg, "needs_human", "plan/plan", [question("boundary")])
    assert not eligible(cfg, "needs_human", "plan/plan", [question(), {**question("boundary"), "id": "q2"}])
    assert not eligible(cfg, "needs_human", "plan/plan/resolve-1", [question()])  # a resolver's own stop
    open_ = flow_repo.configure({"autonomy": {"human_question_kinds": []}}, autopilot=True)
    assert eligible(open_, "needs_human", "plan/plan", [question("boundary")])
    off = flow_repo.configure({"autonomy": {"answer_recommended": False}}, autopilot=True)
    assert not eligible(off, "needs_human", "build/build/task-1/implement", [question()])


def test_eligible_unchanged(flow_repo):
    """`eligible` is `asks_ignoring_recommended` and the `answer_recommended` clauses: the truth table is today's."""
    sets = {"one": [question()], "no_recommended": [question(recommended=False)], "boundary": [question("boundary")]}
    table = {  # (answer_recommended, set): eligible
        (True, "one"): True, (True, "no_recommended"): False, (True, "boundary"): False,
        (False, "one"): False, (False, "no_recommended"): False, (False, "boundary"): False,
    }
    for (recommended, name), expected in table.items():
        cfg = flow_repo.configure({"autonomy": {"answer_recommended": recommended}}, autopilot=True)
        assert eligible(cfg, "needs_human", "plan/plan", sets[name]) is expected, (recommended, name)
    cfg = flow_repo.configure({"autonomy": {"answer_recommended": False}}, autopilot=True)
    # the same rule without the `answer_recommended` clause: a question with no recommended option, or with it off, passes
    assert autonomy.asks_ignoring_recommended(cfg, "needs_human", "plan/plan", sets["no_recommended"])
    assert autonomy.asks_ignoring_recommended(cfg, "needs_human", "plan/plan", sets["one"])
    assert not autonomy.asks_ignoring_recommended(cfg, "needs_human", "plan/plan", sets["boundary"])
    assert not autonomy.asks_ignoring_recommended(cfg, "needs_human", "plan/plan/resolve-1", sets["one"])
    assert not autonomy.asks_ignoring_recommended(cfg, "needs_human", "nowhere/step", sets["one"])
    assert not autonomy.asks_ignoring_recommended(cfg, "blocked", "plan/plan", [])


def test_the_doubt_offer_is_on_the_plan_page_and_build_does_not_stop(flow_repo):
    flow_repo.configure({**PIPE, "conditions": {"security_path": {"any": None, "check": "file_exists", "path": "README.md"}}},
                        autopilot=True)
    flow_repo.script({"define/draft": [{"write": {SPEC: SPEC_TEXT}, **done("drafted")}],
                      "plan/plan": [{"write": {PLAN: PLAN_TEXT}, **done("planned")}]})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(to_phase="build"))
    assert go(flow_repo, run) == "awaiting_approval"
    approve(run, "define", by="me")
    assert go(flow_repo, run) == "awaiting_approval"
    page = approval_text(flow_repo.cfg, run, "plan")
    assert "/doubt-driven-development" in page and "The runner never runs it" in page
    assert "doubt" not in approval_text(flow_repo.cfg, run, "define")
    approve(run, "plan", by="me")
    assert go(flow_repo, run) == "done"
    assert not [e for e in flow_repo.events(run, "hitl_raised") if e["kind"] == "checkpoint"]


def test_a_bug_run_stamps_every_evidence_event_with_its_tree(auto):
    auto.script({RED: [GOOD_TEST], "build/fix": [FIXED], "review/branch_review": [done("ổn", findings=[MINOR])]})
    run = begin_bug(auto)
    assert go(auto, run) == "done"
    events = run.events.read()
    for kind in ("gate_result", "expectation_checked", "step_findings"):
        stamped = [e for e in events if e["type"] == kind]
        assert stamped, f"the run wrote no {kind}"
        assert all(e.get("tree") for e in stamped), kind


def test_the_floor_severities_always_block(tmp_cfg):
    path = tmp_cfg({"autonomy": {"non_blocking_severities": ["minor", "medium", "", "none"]}})
    cfg = load_config(path)
    for finding in ({"severity": "Medium"}, {}, {"severity": ""}, {"severity": None}, {"severity": "HIGH"},
                    {"severity": " critical "}):
        assert is_blocking(cfg, finding), finding
    assert not is_blocking(cfg, {"severity": "minor"})


@pytest.mark.parametrize("rounds, expected", [("absent", 1), (0, 1), (3, 3), ([1], 1), (True, 1), (None, 1)])
def test_round_limit_is_at_least_one(tmp_cfg, rounds, expected):
    def patch(data: dict) -> None:
        if rounds == "absent":
            data["autonomy"].pop("finding_rounds", None)
        else:
            data["autonomy"]["finding_rounds"] = rounds

    assert round_limit(load_config(tmp_cfg(patch))) == expected


def test_a_replan_round_is_not_a_finding_round(run):
    run.emit("phase_rejected", phase="plan", round=1, note="the spec changed", by=autonomy.AUTO_BY, kind="replan")
    assert autonomy.finding_rounds(run, "plan") == 0
    run.emit("phase_rejected", phase="plan", round=2, note="a finding", by=autonomy.AUTO_BY)
    assert autonomy.finding_rounds(run, "plan") == 1


# --------------------------------------------------------------------------- precedents: observe holds a set for a human

OBSERVE = {"autonomy": {"precedent": "observe"}}


def found_for(run: Run, key: str, verdict: str = "accepted", option: str = "A") -> None:
    entry = {"question": "q1", "candidates": ["n"], "proposed": {"node": "n", "option": option}, "verdict": verdict,
             "why": "same call", "cite": "previously decided at docs/x.md:12", "quote": "We keep it."}
    run.emit("precedent_found", key=key, entries=[entry])


def held_checkpoint(flow, patch: dict | None = None) -> Run:
    """A run waiting at the questions checkpoint with a recommended option (so the runner could settle it)."""
    run = begin_asking(flow, [question("ambiguity")], {"autonomy": {"answer_recommended": False}})
    assert go(flow, run) == "waiting_human"
    flow.configure({**PIPE, **ASK_AT_CHECKPOINT, **(patch or {})}, autopilot=True)
    return run


def asked_questions(run: Run) -> list[hitl.Question]:
    return [hitl.Question(q["id"], q["question"], [hitl.Option(o["key"], o["label"], o.get("recommended", False))
                                                   for o in q["options"]], [], q["kind"])
            for q in run.state["waiting"]["questions"]]


def settles(flow, run: Run) -> bool:
    return autonomy.runner_settles(flow.cfg, run, "checkpoint", ASKED, run.state["waiting"]["questions"])


def test_an_accepted_precedent_goes_to_a_human(flow_repo, notified):
    run = held_checkpoint(flow_repo, OBSERVE)
    assert settles(flow_repo, run) is True  # nothing found yet: the runner would take the recommended answer
    found_for(run, ASKED)
    assert settles(flow_repo, run) is False
    hitl.raise_hitl(flow_repo.cfg, run, "checkpoint", ASKED, "Answer the questions", asked_questions(run))
    assert flow_repo.events(run, "hitl_raised")[-1]["notified"] is True


def test_take_over_leaves_a_held_set(flow_repo, notified):
    run = held_checkpoint(flow_repo, OBSERVE)
    found_for(run, ASKED)
    assert autonomy.Resolver(flow_repo.cfg, run, None).take_over() is False
    assert not [e for e in flow_repo.events(run, "hitl_answered") if e.get("by") == "runner"]
    assert run.state["waiting"]["key"] == ASKED


def test_no_accepted_precedent_settles_as_today(flow_repo, notified):
    run = held_checkpoint(flow_repo, OBSERVE)
    before = settles(flow_repo, run)
    found_for(run, ASKED, verdict="none")
    assert settles(flow_repo, run) is before is True
    found_for(run, ASKED, verdict="refused:absent")
    assert settles(flow_repo, run) is True


def test_precedent_off_settles_as_today_even_with_an_accepted_found(flow_repo, notified):
    run = held_checkpoint(flow_repo, {"autonomy": {"precedent": "off"}})
    found_for(run, ASKED)
    assert settles(flow_repo, run) is True


def test_an_answered_precedent_does_not_hold_a_later_raise(flow_repo, notified):
    run = held_checkpoint(flow_repo, OBSERVE)
    found_for(run, ASKED)
    assert answer(run, ASKED, {"q1": "A"}, by="me")
    asked = asked_questions(run) if run.state["waiting"] else [hitl.Question(
        "q1", "Lưu trong bao lâu?", [hitl.Option("A", "1 giờ", True), hitl.Option("B", "1 ngày")], [], "ambiguity")]
    hitl.raise_hitl(flow_repo.cfg, run, "checkpoint", ASKED, "again", asked)
    assert settles(flow_repo, run) is True  # the found on the first raise does not follow the new one


def agreed_events(flow, run: Run) -> list[dict]:
    return flow.events(run, "precedent_agreed")


def test_a_checkpoint_cleared_in_questions_md_records_agreement_once(flow_repo, notified):
    run = held_checkpoint(flow_repo, OBSERVE)
    found_for(run, ASKED, option="A")
    hitl.write_answers(run.questions_path(), {"q1": "B"})  # a person edits the Answer: line
    assert go(flow_repo, run) == "awaiting_approval"
    assert [e["by"] for e in flow_repo.events(run, "checkpoint_cleared")] == ["questions.md"]
    (agreed,) = agreed_events(flow_repo, run)
    assert (agreed["key"], agreed["question"], agreed["option"], agreed["answered"], agreed["agreed"]) == \
        (ASKED, "q1", "A", "B", False)


def test_answering_first_and_then_clearing_still_records_one_agreement(flow_repo, notified):
    run = held_checkpoint(flow_repo, OBSERVE)
    found_for(run, ASKED, option="A")
    assert answer(run, ASKED, {"q1": "A"}, by="me")
    assert len(agreed_events(flow_repo, run)) == 1
    assert go(flow_repo, run) == "awaiting_approval"
    (agreed,) = agreed_events(flow_repo, run)
    assert agreed["agreed"] is True


def test_asked_again_counts_a_precedent_answer(auto):
    run = begin_plan(auto, [asks(question("ambiguity"))])
    q = {"id": "q1", "question": "q", "options": [], "evidence": [], "kind": "ambiguity"}
    run.emit("hitl_raised", kind="needs_human", key="plan/plan", phase="plan", summary="s", questions=[q])
    assert not autonomy.asked_again(run, "plan/plan", [q])
    run.emit("hitl_answered", by="precedent", key="plan/plan", answers={"q1": "A"}, precedents=["q1"])
    assert autonomy.asked_again(run, "plan/plan", [q])
    run.emit("hitl_answered", by="alice", key="plan/plan", answers={"q1": "A"})  # a person's attention starts afresh
    assert not autonomy.asked_again(run, "plan/plan", [q])


def test_runner_never_settles_pr_sync(auto):
    from agentflow.config import PR_SYNC_PIPELINE

    qs = [question("ambiguity")]
    feature = Run.create(auto.cfg, auto.root, "feature", {"module": "crm"})
    assert autonomy.runner_settles(auto.cfg, feature, "needs_human", "define/define", qs) is True
    rec = Run.create(auto.cfg, auto.root, PR_SYNC_PIPELINE, {}, engine_pipeline=True)
    assert autonomy.runner_settles(auto.cfg, rec, "needs_human", "pr_sync/pr_sync", qs) is False
    assert autonomy.runner_settles(auto.cfg, rec, "blocked", "pr_sync/pr_sync", []) is False
