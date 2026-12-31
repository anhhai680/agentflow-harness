"""Conformance: which obligations apply, what evidence in a run's events satisfies them, and the audit at `finish`
(the gates it runs, the event it writes, the pull request section and the `block` stop)."""

from __future__ import annotations

import os
import re
from dataclasses import replace
from pathlib import Path

import pytest
from conftest import add_vuln_lane, with_doubt
from test_feature_lane import SMALL, begin_finish, created, gh_calls, review

from agentflow.ci_evidence import ci_paths_changed
from agentflow.conditions import Ctx
from agentflow.config import (
    ADVISORY_CLEARED,
    ADVISORY_FLOOR_ID,
    ADVISORY_PRESENT,
    FLOOR_ID,
    Evidence,
    Obligation,
)
from agentflow.conformance import NO_PROOF, evaluate, last_code_change, missing_gates, render_section, satisfied_by_ci
from agentflow.flow import main
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, advance, start
from agentflow.policy import applicable, step_phase
from agentflow.run_control import retry

FINISH = "ship/finish"
BRANCH_REVIEW = "review/branch_review"


def ev(seq: int, type_: str, **fields) -> dict:
    return {"seq": seq, "ts": "2026-11-10T09:00:00.000+00:00", "type": type_, **fields}


def ob(id_: str, *require: str, **kw) -> Obligation:
    kind_args = [item.partition(":")[::2] for item in require]
    return Obligation(id_, tuple(Evidence(k, a) for k, a in kind_args), **kw)


def finished(seq: int, key: str, status: str = "done") -> dict:
    return ev(seq, "step_finished", key=key, status=status, summary="")


def gates(seq: int, cfg, tree: str, set_name: str = "verify", **over) -> list[dict]:
    return [ev(seq + i, "gate_result", key="verify/verify", gate=g, passed=True, skipped=False, reason="", tree=tree,
               **over) for i, g in enumerate(cfg.gate_sets[set_name])]


def only(findings, id_):
    return next(f for f in findings if f.id == id_)


# --------------------------------------------------------------------------- gates


def test_gates_evidence_needs_the_final_tree(cfg):
    events = gates(1, cfg, "t1")
    floor = ob(FLOOR_ID, "gates:verify")
    assert evaluate(cfg, events, [floor], "t1")[0].status == "satisfied"
    assert evaluate(cfg, events, [floor], "t2")[0].status == "missing"


def test_the_audit_takes_a_pass_on_the_tree_before_the_done_commit(cfg):
    floor = [ob(FLOOR_ID, "gates:verify")]
    n = len(cfg.gate_sets["verify"])

    def written(change: str) -> dict:
        return ev(n + 1, "backlog_updated", item="b", change=change, before_tree="T0", tree="T1")

    assert evaluate(cfg, [*gates(1, cfg, "T0"), written("done")], floor, "T1")[0].status == "satisfied"
    assert evaluate(cfg, [*gates(1, cfg, "T0"), written("spec")], floor, "T1")[0].status == "missing"


def test_gate_result_without_tree_is_not_evidence(cfg):
    events = [{k: v for k, v in e.items() if k != "tree"} for e in gates(1, cfg, "t1")]
    assert evaluate(cfg, events, [ob(FLOOR_ID, "gates:verify")], "t1")[0].status == "missing"
    assert evaluate(cfg, events, [ob(FLOOR_ID, "gates:verify")], "")[0].status == "missing"


def test_a_failed_gate_is_not_evidence_and_the_last_result_on_the_tree_counts(cfg):
    events = gates(1, cfg, "t1")
    first = events[0]["gate"]
    floor = [ob(FLOOR_ID, "gates:verify")]
    failed = [ev(100, "gate_result", key="verify/verify", gate=first, passed=False, skipped=False, reason="", tree="t1")]
    assert evaluate(cfg, events + failed, floor, "t1")[0].status == "missing"
    again = [ev(101, "gate_result", key="verify/verify", gate=first, passed=True, skipped=False, reason="", tree="t1")]
    assert evaluate(cfg, events + failed + again, floor, "t1")[0].status == "satisfied"


def test_a_skipped_gate_counts_with_its_reason(cfg):
    events = gates(1, cfg, "t1")
    events[0] = {**events[0], "passed": False, "skipped": True, "reason": "no web dir"}
    finding = evaluate(cfg, events, [ob(FLOOR_ID, "gates:verify")], "t1")[0]
    assert finding.status == "satisfied" and "no web dir" in finding.note
    assert finding.evidence == [e["seq"] for e in events]


def test_a_pass_with_the_final_trees_input_hash_is_evidence(cfg):
    events = gates(1, cfg, "t1", input_hash="h")
    floor = ob(FLOOR_ID, "gates:verify")
    finding = evaluate(cfg, events, [floor], "t2", input_hashes={g: "h" for g in cfg.gate_sets["verify"]})[0]
    assert finding.status == "satisfied" and finding.evidence == [e["seq"] for e in events]


def test_a_pass_whose_input_hash_differs_is_not_evidence(cfg):
    events = gates(1, cfg, "t1", input_hash="h")
    floor = ob(FLOOR_ID, "gates:verify")
    finding = evaluate(cfg, events, [floor], "t2", input_hashes={g: "other" for g in cfg.gate_sets["verify"]})[0]
    assert finding.status == "missing" and "no result on the final tree" in finding.note
    assert evaluate(cfg, events, [floor], "t2")[0].status == "missing"  # no hashes given: the tree rule alone
    bare = gates(1, cfg, "t1")  # a result with no `input_hash` never matches
    assert evaluate(cfg, bare, [floor], "t2", input_hashes={g: "h" for g in cfg.gate_sets["verify"]})[0].status == "missing"


def test_a_failed_pass_with_a_matching_input_hash_is_not_evidence(cfg):
    events = [{**e, "passed": False} for e in gates(1, cfg, "t1", input_hash="h")]
    floor = ob(FLOOR_ID, "gates:verify")
    finding = evaluate(cfg, events, [floor], "t2", input_hashes={g: "h" for g in cfg.gate_sets["verify"]})[0]
    assert finding.status == "missing"


def test_an_affected_result_is_never_floor_evidence(cfg):
    floor = ob(FLOOR_ID, "gates:verify")
    hashes = {g: "h" for g in cfg.gate_sets["verify"]}
    passed = gates(1, cfg, "t1", tier="affected", input_hash="h")
    skipped = [{**e, "passed": False, "skipped": True, "reason": "no affected paths"}
               for e in gates(50, cfg, "t1", tier="affected")]
    for events in (passed, skipped, passed + skipped):
        finding = evaluate(cfg, events, [floor], "t1", input_hashes=hashes)[0]
        assert finding.status == "missing" and "no result on the final tree" in finding.note
    assert set(missing_gates(cfg, evaluate(cfg, skipped, [floor], "t1"))) == set(cfg.gate_sets["verify"])
    full = gates(100, cfg, "t1")  # a full-tier result, before or after, still counts
    assert evaluate(cfg, full + passed, [floor], "t1")[0].status == "satisfied"
    assert evaluate(cfg, skipped + full, [floor], "t1")[0].evidence == [e["seq"] for e in full]


# --------------------------------------------------------------------------- steps


def test_step_after_last_code_change(cfg):
    verified = ob("verified", "step:verify")
    late = [finished(10, "verify/verify"), ev(12, "step_committed", key="build/build", sha="a")]
    assert evaluate(cfg, late, [verified], "t")[0].status == "missing"
    early = [ev(8, "step_committed", key="build/build", sha="a"), finished(10, "verify/verify")]
    finding = evaluate(cfg, early, [verified], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [10]


def test_a_step_that_never_finished_done_is_missing(cfg):
    verified = ob("verified", "step:verify")
    assert evaluate(cfg, [], [verified], "t")[0].status == "missing"
    assert evaluate(cfg, [finished(3, "verify/verify", "failed")], [verified], "t")[0].status == "missing"


def test_blocking_findings_make_a_step_unclean_unless_a_human_approved(cfg):
    reviewed = ob("reviewed", "step:branch_review")
    key = "review/branch_review"
    blocking = [{"severity": "critical", "text": "x"}]
    base = [finished(5, key), ev(6, "step_findings", key=key, findings=blocking, tree="t")]
    assert evaluate(cfg, base, [reviewed], "t")[0].status == "missing"
    runner = base + [ev(7, "phase_approved", phase="review", by="runner")]
    assert evaluate(cfg, runner, [reviewed], "t")[0].status == "missing"
    human = base + [ev(7, "phase_approved", phase="review", by="me")]
    finding = evaluate(cfg, human, [reviewed], "t")[0]
    assert finding.status == "satisfied" and "human override" in finding.note
    before = [ev(4, "phase_approved", phase="review", by="me")] + base
    assert evaluate(cfg, before, [reviewed], "t")[0].status == "missing"
    other_phase = base + [ev(7, "phase_approved", phase="verify", by="me")]
    assert evaluate(cfg, other_phase, [reviewed], "t")[0].status == "missing"


def test_non_blocking_findings_and_findings_before_the_last_finish_do_not_count(cfg):
    reviewed = ob("reviewed", "step:branch_review")
    key = "review/branch_review"
    nit = [ev(5, "step_findings", key=key, findings=[{"severity": "nit", "text": "x"}], tree="t"), finished(6, key)]
    assert evaluate(cfg, nit, [reviewed], "t")[0].status == "satisfied"
    stale = [ev(5, "step_findings", key=key, findings=[{"severity": "critical", "text": "x"}], tree="t"), finished(6, key)]
    assert evaluate(cfg, stale, [reviewed], "t")[0].status == "satisfied"
    cleared = [finished(5, key), ev(6, "step_findings", key=key, findings=[{"severity": "critical", "text": "x"}]),
               ev(7, "step_findings", key=key, findings=[])]
    assert evaluate(cfg, cleared, [reviewed], "t")[0].status == "satisfied"


# --------------------------------------------------------------------------- approvals


def test_runner_approval_is_not_approval(cfg):
    planned = ob("plan_approved", "approval:plan")
    assert evaluate(cfg, [ev(2, "phase_approved", phase="plan", by="runner")], [planned], "t")[0].status == "missing"
    finding = evaluate(cfg, [ev(2, "phase_approved", phase="plan", by="me")], [planned], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [2]


def test_a_ramp_approval_is_evidence_for_approval(cfg):
    planned = ob("plan_approved", "approval:plan")
    ramped = [ev(2, "phase_approved", phase="plan", by="runner", ramp={"samples": 5, "profile": "S"})]
    finding = evaluate(cfg, ramped, [planned], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [2] and finding.note == "approval ramp"
    # a person's approval is still the evidence when there is one
    both = [*ramped, ev(3, "phase_approved", phase="plan", by="me")]
    finding = evaluate(cfg, both, [planned], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [3] and finding.note == ""
    # the ramp never overrides a step's blocking findings: that stays a person's
    reviewed = ob("reviewed", "step:plan")
    flagged = [finished(1, "plan/plan"),
               ev(2, "step_findings", key="plan/plan", findings=[{"severity": "high", "text": "x"}]),
               ev(3, "phase_approved", phase="plan", by="runner", ramp={"samples": 5, "profile": "S"})]
    assert evaluate(cfg, flagged, [reviewed], "t")[0].status == "missing"


def test_a_plain_runner_approval_is_not(cfg):
    planned = ob("plan_approved", "approval:plan")
    for event in (ev(2, "phase_approved", phase="plan", by="runner"),
                  ev(2, "phase_approved", phase="plan", by="runner", ramp=None),
                  ev(2, "phase_approved", phase="other", by="runner", ramp={"samples": 5, "profile": "S"})):
        assert evaluate(cfg, [event], [planned], "t")[0].status == "missing"


def test_a_ramp_approval_needs_whole_samples(cfg):
    planned = ob("plan_approved", "approval:plan")
    for ramp in ("yes", [5], {"profile": "S"}, {"samples": "5", "profile": "S"}, {"samples": True, "profile": "S"}):
        event = ev(2, "phase_approved", phase="plan", by="runner", ramp=ramp)
        assert evaluate(cfg, [event], [planned], "t")[0].status == "missing", ramp


def test_a_ramp_approval_is_not_evidence_where_the_security_overlay_holds(cfg):
    planned = ob("plan_approved", "approval:plan")
    ramped = [ev(2, "phase_approved", phase="plan", by="runner", ramp={"samples": 5, "profile": "S"})]
    finding = evaluate(cfg, ramped, [planned], "t", security=True)[0]
    assert finding.status == "missing" and "security overlay" in finding.note
    human = [*ramped, ev(3, "phase_approved", phase="plan", by="me")]  # a person's approval stands either way
    assert evaluate(cfg, human, [planned], "t", security=True)[0].status == "satisfied"


def test_skip_if_skip_is_on_base(cfg):
    planned = ob("plan_approved", "approval:plan")
    skipped = evaluate(cfg, [ev(2, "phase_skipped", phase="plan", reason="plan exists on origin/main", via="skip_if")], [planned], "t")[0]
    assert skipped.status == "satisfied" and "on base" in skipped.note
    marked = [ev(2, "phase_skipped", phase="plan", reason="marked done after build")]
    assert evaluate(cfg, marked, [planned], "t")[0].status == "missing"


def test_all_steps_skipped_is_not_approval(cfg):
    planned = ob("plan_approved", "approval:plan")
    events = [ev(2, "phase_skipped", phase="plan", reason="all steps skipped")]
    assert evaluate(cfg, events, [planned], "t")[0].status == "missing"


def test_a_skip_if_an_agent_decided_is_not_on_base(cfg):
    planned = ob("plan_approved", "approval:plan")
    agent = [ev(2, "phase_skipped", phase="plan", reason="r", via="skip_if", decided_by="agent")]
    assert evaluate(cfg, agent, [planned], "t")[0].status == "missing"
    for by in ("runner", "human"):
        decided = [ev(2, "phase_skipped", phase="plan", reason="r", via="skip_if", decided_by=by)]
        assert evaluate(cfg, decided, [planned], "t")[0].status == "satisfied"


def test_skip_if_skip_without_via_is_not_on_base(cfg):
    planned = ob("plan_approved", "approval:plan")  # an older log: the skip has a reason but no `via`
    events = [ev(2, "phase_skipped", phase="plan", reason="plan exists on origin/main")]
    assert evaluate(cfg, events, [planned], "t")[0].status == "missing"


# --------------------------------------------------------------------------- code changes


def test_conflicted_sync_is_a_code_change_and_clean_is_not(cfg):
    reviewed = ob("reviewed", "step:branch_review")
    key = "review/branch_review"
    conflicted = [finished(5, key), ev(6, "base_synced", conflicts=["a.py"])]
    assert evaluate(cfg, conflicted, [reviewed], "t")[0].status == "missing"
    clean = [finished(5, key), ev(6, "base_synced", conflicts=[])]
    assert evaluate(cfg, clean, [reviewed], "t")[0].status == "satisfied"
    assert last_code_change(conflicted) == 6 and last_code_change(clean) == 0


def test_last_code_change_is_the_last_commit_or_conflicted_sync(cfg):
    assert last_code_change([]) == 0
    events = [ev(2, "step_committed", key="k"), ev(5, "task_committed", key="k"), ev(7, "base_synced", conflicts=[]),
              ev(9, "gate_result", key="k")]
    assert last_code_change(events) == 5


# --------------------------------------------------------------------------- expectations


def test_red_then_green(cfg):
    rtg = ob("red_then_green", "expect:red_then_green")
    red = ev(3, "expectation_checked", key="build/regression_test", expect="red", ok=True, tree="a")
    green = ev(8, "expectation_checked", key="build/fix", expect="green", ok=True, tree="b")
    fix = ev(6, "step_committed", key="build/fix", sha="x")
    finding = evaluate(cfg, [red, fix, green], [rtg], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [3, 8]
    assert evaluate(cfg, [green], [rtg], "t")[0].status == "missing"
    late_commit = ev(9, "step_committed", key="build/other", sha="y")
    assert evaluate(cfg, [red, fix, green, late_commit], [rtg], "t")[0].status == "missing"
    own_commit = ev(9, "step_committed", key="build/fix", sha="y")  # `build/fix` commits after its own green check
    assert evaluate(cfg, [red, fix, green, own_commit], [rtg], "t")[0].status == "satisfied"
    failed_green = {**green, "ok": False}
    assert evaluate(cfg, [red, fix, failed_green], [rtg], "t")[0].status == "missing"
    green_before_red = {**green, "seq": 2}
    assert evaluate(cfg, [green_before_red, red], [rtg], "t")[0].status == "missing"


PROVEN = ob("proven", "proof:verify")


def proof(seq: int, *, claims=(), missing=(), features=(), **over) -> dict:
    fields = {"key": "verify/verify", "tree": "t", "agent": "claude", "claims": list(claims),
              "criteria": {"numbered": 7, "missing": list(missing)},
              "features": {"touched": list(features), "missing": list(features)}, "reminded": False, **over}
    return ev(seq, "verify_proof", **fields)


def claim(index: int, verdict: str) -> dict:
    return {"list": "verified", "index": index, "verdict": verdict, "reason": "" if verdict != "unproven" else "no"}


def test_proof_met(cfg):
    event = proof(5, claims=[claim(0, "backed"), claim(1, "unchecked")], features=())
    finding = evaluate(cfg, [event], [PROVEN], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [5]


def test_proof_missing_reasons(cfg):
    both = proof(5, claims=[claim(0, "unproven"), claim(1, "unproven"), claim(2, "backed")], missing=[4, 7],
                 features=["board"])
    finding = evaluate(cfg, [both], [PROVEN], "t")[0]
    assert finding.status == "missing"
    assert finding.note == "2 unproven claims; criteria 4, 7 unaccounted; feature board unaccounted"
    one = proof(5, claims=[claim(0, "unproven")])
    assert evaluate(cfg, [one], [PROVEN], "t")[0].note == "1 unproven claim"
    criterion = proof(5, missing=[4])
    assert evaluate(cfg, [criterion], [PROVEN], "t")[0].note == "criterion 4 unaccounted"


def test_proof_ignores_malformed_counts(cfg):
    odd = ev(5, "verify_proof", key="verify/verify", claims="x", criteria={"missing": ["a", True, 4.5]},
             features={"missing": [3, "board"]})
    finding = evaluate(cfg, [odd], [PROVEN], "t")[0]
    assert finding.status == "missing" and finding.note == "feature board unaccounted"
    assert evaluate(cfg, [ev(5, "verify_proof", key="verify/verify", claims=[3, None])], [PROVEN], "t")[0].status == "satisfied"


def test_no_proof_event(cfg):
    finding = evaluate(cfg, [finished(3, "verify/verify")], [PROVEN], "t")[0]
    assert finding.status == "missing" and finding.note == NO_PROOF


def test_the_latest_proof_event_counts(cfg):
    events = [proof(5, claims=[claim(0, "unproven")]), proof(9, claims=[claim(0, "backed")])]
    finding = evaluate(cfg, events, [PROVEN], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [9]


def test_proof_stale(cfg):
    event = proof(5, claims=[claim(0, "backed")])
    late = ev(8, "step_committed", key="build/implement", sha="a")
    finding = evaluate(cfg, [event, late], [PROVEN], "t")[0]
    assert finding.status == "missing"
    assert finding.note == "verify's proof check at 5 is older than the last code change at 8"
    own = ev(8, "step_committed", key="verify/verify", sha="a")
    assert evaluate(cfg, [event, own], [PROVEN], "t")[0].status == "satisfied"


def test_a_marked_done_run_waives_a_missing_proof(cfg):
    events = [ev(3, "run_marked_done", by="me"), ev(4, "phase_skipped", phase=step_phase(cfg, "verify"),
                                                    reason="marked done after the build")]
    assert evaluate(cfg, events, [PROVEN], "t")[0].status == "waived"


def test_proof_block_stops_finish(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    def only_proven(data: dict) -> None:
        obligations = data.setdefault("policy", {}).setdefault("obligations", {})
        obligations.update({"verified": None, "reviewed": None, "plan_approved": None})

    flow_repo.configure({**SMALL, "policy": {"enforce": "block"}}, edit=only_proven)
    run.emit("verify_proof", **{k: v for k, v in proof(0, claims=[claim(0, "unproven")]).items()
                                if k not in ("seq", "ts", "type")})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "conformance_failed" and not pushed(git, flow_repo, run)
    assert "1 obligation(s) have no evidence on the tree to be pushed: proven." in raised["summary"]


ADVISORY = ob(ADVISORY_FLOOR_ID, f"expect:{ADVISORY_CLEARED}")


def probe(seq: int, key: str, expect: str, ok: bool = True, **over) -> dict:
    fields = {"verdict": "absent", "matched": [], "tree": "t", "forbidden": [], **over}
    return ev(seq, "expectation_checked", key=key, expect=expect, ok=ok, **fields)


def test_advisory_cleared_needs_present_then_cleared(cfg):
    present = probe(3, "build/advisory_red", ADVISORY_PRESENT, verdict="present", matched=["GHSA-cfgh-2345-vwxj"])
    patch = ev(5, "step_committed", key="build/patch", sha="p")  # the patch's own commit after its check
    cleared = probe(4, "build/patch", ADVISORY_CLEARED)
    finding = evaluate(cfg, [present, cleared, patch], [ADVISORY], "t")[0]
    assert finding.status == "satisfied" and finding.evidence == [3, 4]
    only_cleared = evaluate(cfg, [cleared, patch], [ADVISORY], "t")[0]
    assert only_cleared.status == "missing" and "advisory_present" in only_cleared.note
    assert evaluate(cfg, [{**present, "seq": 6}, cleared], [ADVISORY], "t")[0].status == "missing"  # wrong order
    for bad in ({"ok": False}, {"ok": False, "forbidden": [".nsprc"]}, {"forbidden": [".nsprc"]}):
        assert evaluate(cfg, [{**present, **bad}, cleared], [ADVISORY], "t")[0].status == "missing"
        assert evaluate(cfg, [present, {**cleared, **bad}], [ADVISORY], "t")[0].status == "missing"
    red_green = [ev(3, "expectation_checked", key="build/regression_test", expect="red", ok=True),
                 ev(4, "expectation_checked", key="build/fix", expect="green", ok=True)]
    assert evaluate(cfg, red_green, [ADVISORY], "t")[0].status == "missing"  # another lane's checks are not this


def test_advisory_cleared_counts_only_on_the_final_tree(cfg):
    """Ruling 21: a cleared check is evidence only on exactly the tree to be pushed, like a gate result; any later
    change of the tree (a commit, a fix that ran the verify set, a merge of the base, clean or conflicted, even
    under the check's own key) leaves it missing, and the audit probes the final tree again."""
    present = probe(3, "build/advisory_red", ADVISORY_PRESENT, verdict="present", tree="base")
    cleared = probe(4, "build/patch", ADVISORY_CLEARED, tree="patched")
    assert evaluate(cfg, [present, cleared], [ADVISORY], "patched")[0].status == "satisfied"
    later = ev(9, "step_committed", key="review/fix_findings", sha="f")
    moved = evaluate(cfg, [present, cleared, later], [ADVISORY], "fixed")[0]
    assert moved.status == "missing" and "final tree" in moved.note
    covered = verify_gates(6, cfg, "review/fix_findings")  # a fix that ran the whole verify set: still only the probe
    assert evaluate(cfg, [present, cleared, *covered, later], [ADVISORY], "fixed")[0].status == "missing"
    again = probe(12, "ship/finish", ADVISORY_CLEARED, tree="fixed")  # the audit's re-probe on the tree to be pushed
    finding = evaluate(cfg, [present, cleared, later, again], [ADVISORY], "fixed")[0]
    assert finding.status == "satisfied" and finding.evidence == [3, 12]
    # the reviewer's reproduction: finish cleared, then a later sync under the same key merged with conflicts
    reprobed = probe(12, "ship/finish", ADVISORY_CLEARED, tree="before-sync")
    conflicted = ev(20, "base_synced", key="ship/finish", conflicts=["requirements.txt"])
    assert evaluate(cfg, [present, reprobed, conflicted], [ADVISORY], "merged")[0].status == "missing"
    clean_merge = ev(20, "base_synced", key="ship/finish", conflicts=[])  # the base's code is unprobed too
    assert evaluate(cfg, [present, reprobed, clean_merge], [ADVISORY], "merged")[0].status == "missing"
    no_tree = {**again}
    del no_tree["tree"]  # an event with no tree is no evidence
    assert evaluate(cfg, [present, no_tree], [ADVISORY], "fixed")[0].status == "missing"
    assert evaluate(cfg, [present, again], [ADVISORY], "")[0].status == "missing"  # nor is an unknown final tree
    rtg = ob("red_then_green", "expect:red_then_green")  # red_then_green keeps its change-list staling
    red_green = [ev(3, "expectation_checked", key="build/regression_test", expect="red", ok=True),
                 ev(4, "expectation_checked", key="build/fix", expect="green", ok=True)]
    assert evaluate(cfg, [*red_green, *covered, later], [rtg], "fixed")[0].status == "satisfied"
    assert evaluate(cfg, [*red_green, later], [rtg], "fixed")[0].status == "missing"


def test_marked_done_never_waives_advisory_cleared(tmp_cfg):
    """`advisory_cleared` is the vuln lane's floor: a mark-done that skipped the build waives `verified`, never it."""
    from agentflow.config import load_config

    path = tmp_cfg(add_vuln_lane)
    vuln_cfg = load_config(path)
    obligations = [ob("verified", "step:verify"), ADVISORY]
    for after, skipped in (("define", ("build", "verify", "review")), ("build", ("verify", "review"))):
        events = [ev(4, "run_marked_done", by="me", phase=after),
                  *(ev(5 + i, "phase_skipped", phase=p, reason=f"marked done after {after}")
                    for i, p in enumerate(skipped))]
        findings = evaluate(vuln_cfg, events, obligations, "t")
        assert only(findings, "verified").status == "waived"
        assert only(findings, ADVISORY_FLOOR_ID).status == "missing"


def test_a_steps_own_commit_never_makes_its_evidence_stale(cfg):
    verified = ob("verified", "step:verify")
    own = [ev(5, "step_committed", key="verify/verify", sha="a"), finished(6, "verify/verify"),
           ev(7, "step_committed", key="verify/verify", sha="b")]
    assert evaluate(cfg, own, [verified], "t")[0].status == "satisfied"
    other = own + [ev(8, "step_committed", key="build/other", sha="c")]
    assert evaluate(cfg, other, [verified], "t")[0].status == "missing"


def verify_gates(seq: int, cfg, key: str, **over) -> list[dict]:
    fields = {"passed": True, "skipped": False, "reason": "", "tree": "x", **over}
    return [ev(seq + i, "gate_result", key=key, gate=g, **fields) for i, g in enumerate(cfg.gate_sets["verify"])]


def test_a_fix_that_ran_the_verify_gates_keeps_earlier_evidence(cfg):
    """A refine-round fix (`review/fix_findings`) that ran the whole verify gate set under its own key: the earlier
    verify step and red/green check still count, as they do in today's bar."""
    obligations = [ob("verified", "step:verify"), ob("red_then_green", "expect:red_then_green")]
    key = "review/fix_findings"
    base = [ev(2, "expectation_checked", key="build/regression_test", expect="red", ok=True),
            ev(3, "expectation_checked", key="build/fix", expect="green", ok=True), finished(4, "verify/verify")]
    covered = base + verify_gates(10, cfg, key) + [ev(20, "step_committed", key=key, sha="f")]
    assert [f.status for f in evaluate(cfg, covered, obligations, "t")] == ["satisfied", "satisfied"]
    skipped = base + verify_gates(10, cfg, key, skipped=True, passed=False) + [ev(20, "step_committed", key=key, sha="f")]
    assert [f.status for f in evaluate(cfg, skipped, obligations, "t")] == ["satisfied", "satisfied"]


def test_a_fix_whose_verify_gates_were_reused_keeps_earlier_evidence(cfg):
    """`gates_reused` under the fix's key counts as a pass of each gate it names, in log order: some gates reused and
    the rest run is coverage; a reused gate whose later result under the key failed is not."""
    obligations = [ob("verified", "step:verify")]
    key = "review/fix_findings"
    names = cfg.gate_sets["verify"]
    base = [finished(4, "verify/verify")]
    commit = [ev(30, "step_committed", key=key, sha="f")]
    reused = [ev(10, "gates_reused", key=key, tree="x", gates=names, **{"from": ["verify/verify"]})]
    assert evaluate(cfg, base + reused + commit, obligations, "t")[0].status == "satisfied"
    mixed = [ev(10, "gates_reused", key=key, tree="x", gates=names[1:], **{"from": ["verify/verify"]}),
             ev(11, "gate_result", key=key, gate=names[0], passed=True, skipped=False, reason="", tree="x")]
    assert evaluate(cfg, base + mixed + commit, obligations, "t")[0].status == "satisfied"
    then_failed = reused + [ev(12, "gate_result", key=key, gate=names[0], passed=False, skipped=False, reason="",
                               tree="y")]
    assert evaluate(cfg, base + then_failed + commit, obligations, "t")[0].status == "missing"
    elsewhere = [ev(10, "gates_reused", key="verify/verify", tree="x", gates=names, **{"from": ["build/build"]})]
    assert evaluate(cfg, base + elsewhere + commit, obligations, "t")[0].status == "missing"


def test_a_commit_without_the_verify_gates_still_makes_evidence_stale(cfg):
    obligations = [ob("verified", "step:verify"), ob("red_then_green", "expect:red_then_green")]
    key = "review/fix_findings"
    base = [ev(2, "expectation_checked", key="build/regression_test", expect="red", ok=True),
            ev(3, "expectation_checked", key="build/fix", expect="green", ok=True), finished(4, "verify/verify")]
    commit = [ev(20, "step_committed", key=key, sha="f")]
    assert [f.status for f in evaluate(cfg, base + commit, obligations, "t")] == ["missing", "missing"]
    other_key = verify_gates(10, cfg, "verify/verify")  # the gates ran, but not on this commit's step
    assert [f.status for f in evaluate(cfg, base + other_key + commit, obligations, "t")] == ["missing", "missing"]
    gates = verify_gates(10, cfg, key)
    failed_last = gates + [{**gates[0], "seq": 15, "passed": False}]  # the last result of one gate failed
    assert [f.status for f in evaluate(cfg, base + failed_last + commit, obligations, "t")] == ["missing", "missing"]
    if len(cfg.gate_sets["verify"]) > 1:
        partial = gates[:1]
        assert evaluate(cfg, base + partial + commit, obligations, "t")[0].status == "missing"
    conflicted = base + verify_gates(10, cfg, "ship/finish") + [ev(20, "base_synced", key="ship/finish", conflicts=["a"])]
    assert [f.status for f in evaluate(cfg, conflicted, obligations, "t")] == ["missing", "missing"]


def test_an_unrecognised_item_and_an_empty_require_are_missing(cfg):
    from agentflow.config import UNRECOGNISED

    typo = Obligation("typo", (UNRECOGNISED,))
    empty = Obligation("empty", ())
    events = [finished(2, "verify/verify")]
    found = evaluate(cfg, events, [typo, empty], "t")
    assert [(f.status, f.note) for f in found] == [("missing", "unrecognised evidence item"), ("missing", "no evidence items")]


def test_an_unparseable_item_loads_as_unrecognised(tmp_cfg):
    from agentflow.config import UNRECOGNISED, load_config

    cfg = load_config(tmp_cfg({"policy": {"obligations": {"typo": {"require": ["stepp:verify", "step:verify"]}}}}))
    assert cfg.policy.obligations["typo"].require == (UNRECOGNISED, Evidence("step", "verify"))


# --------------------------------------------------------------------------- waived


def test_marked_done_waives_skipped_phases_but_never_the_floor(cfg):
    obligations = [ob("verified", "step:verify"), ob("reviewed", "step:branch_review"), ob(FLOOR_ID, "gates:verify")]
    events = [ev(4, "run_marked_done", by="me", phase="build"),
              ev(5, "phase_skipped", phase="verify", reason="marked done after build"),
              ev(6, "phase_skipped", phase="review", reason="marked done after build")]
    findings = evaluate(cfg, events, obligations, "t")
    for id_ in ("verified", "reviewed"):
        waived = only(findings, id_)
        assert waived.status == "waived" and waived.note == "waived by me" and waived.evidence == [4]
    assert only(findings, FLOOR_ID).status == "missing"


def test_waiver_needs_the_phase_skipped_after_the_mark_and_an_unmet_item_in_a_skipped_phase(cfg):
    verified = ob("verified", "step:verify")
    skipped_before = [ev(3, "phase_skipped", phase="verify", reason="marked done after build"),
                      ev(4, "run_marked_done", by="me", phase="build")]
    assert evaluate(cfg, skipped_before, [verified], "t")[0].status == "missing"
    no_skip = [ev(4, "run_marked_done", by="me", phase="build")]
    assert evaluate(cfg, no_skip, [verified], "t")[0].status == "missing"
    gated = ob("both", "step:verify", "gates:verify")
    marked = [ev(4, "run_marked_done", by="me", phase="build"), ev(5, "phase_skipped", phase="verify", reason="marked done after build")]
    assert evaluate(cfg, marked, [gated], "t")[0].status == "missing"
    expect = ob("red_then_green", "expect:red_then_green")
    skipped_build = [ev(4, "run_marked_done", by="me", phase="plan"), ev(5, "phase_skipped", phase="build", reason="marked done after build")]
    assert evaluate(cfg, skipped_build, [expect], "t")[0].status == "waived"


def test_a_phase_skipped_for_another_reason_after_the_mark_does_not_waive(cfg):
    verified = ob("verified", "step:verify")
    events = [ev(4, "run_marked_done", by="me", phase="build"), ev(5, "phase_skipped", phase="verify", reason="all steps skipped")]
    assert evaluate(cfg, events, [verified], "t")[0].status == "missing"
    via = [ev(4, "run_marked_done", by="me", phase="build"),
           ev(5, "phase_skipped", phase="verify", reason="checks done on base", via="skip_if")]
    assert evaluate(cfg, via, [verified], "t")[0].status == "missing"


def test_a_satisfied_obligation_is_not_waived(cfg):
    verified = ob("verified", "step:verify")
    events = [finished(2, "verify/verify"), ev(4, "run_marked_done", by="me", phase="build"),
              ev(5, "phase_skipped", phase="verify", reason="marked done after build")]
    assert evaluate(cfg, events, [verified], "t")[0].status == "satisfied"


def test_every_item_must_hold_and_not_applicable_ones_are_reported(cfg):
    both = ob("both", "step:verify", "approval:plan")
    events = [finished(2, "verify/verify")]
    assert evaluate(cfg, events, [both], "t")[0].status == "missing"
    events.append(ev(3, "phase_approved", phase="plan", by="me"))
    finding = evaluate(cfg, events, [both], "t", [ob("red_then_green", "expect:red_then_green")])
    assert [f.status for f in finding] == ["satisfied", "not_applicable"]
    assert finding[1].id == "red_then_green" and finding[1].require == ["expect:red_then_green"]


# --------------------------------------------------------------------------- policy


def test_unknown_when_applies(cfg, tmp_path):
    cfg.conditions["diff_unknown"] = {"check": "changed_paths", "globs": ["x/**"]}
    guess = ob("guess", "step:verify", when="diff_unknown")
    cfg.policy = replace(cfg.policy, obligations={"guess": guess, FLOOR_ID: cfg.policy.obligations[FLOOR_ID]})
    ctx = Ctx(repo=tmp_path, cfg=cfg, values={}, base_ref="origin/does-not-exist")
    got = applicable(cfg, ctx, "feature")
    assert [o.id for o, _ in got] == ["guess", FLOOR_ID]
    assert got[1][1] == "always" and "diff_unknown" in got[0][1]


def test_a_when_the_config_no_longer_defines_applies(cfg, tmp_path):
    lost = ob("lost", "step:verify", when="no_such_condition")  # a pack dropped the condition a default names
    cfg.policy = replace(cfg.policy, obligations={"lost": lost, FLOOR_ID: cfg.policy.obligations[FLOOR_ID]})
    got = applicable(cfg, Ctx(repo=tmp_path, cfg=cfg, values={}, base_ref="origin/main"), "feature")
    assert [o.id for o, _ in got] == ["lost", FLOOR_ID] and "unknown" in got[0][1]


def test_lanes_filter_and_a_false_when_drops_the_obligation(cfg, tmp_path):
    ctx = Ctx(repo=tmp_path, cfg=cfg, values={}, base_ref="origin/main")
    ids = lambda lane: [o.id for o, _ in applicable(cfg, ctx, lane)]  # noqa: E731
    assert "red_then_green" in ids("bug") and "red_then_green" not in ids("feature")
    assert "plan_approved" in ids("feature") and "plan_approved" not in ids("bug")
    assert ids("feature")[-1] == FLOOR_ID and ids("bug")[-1] == FLOOR_ID


def test_step_phase_finds_a_step_at_any_nesting(cfg):
    assert step_phase(cfg, "verify") == "verify"
    assert step_phase(cfg, "branch_review") == "review"
    assert step_phase(cfg, "answers") == "define"  # nested in a group
    assert step_phase(cfg, "no_such_step") is None


# --------------------------------------------------------------------------- missing_gates


def test_missing_gates_lists_each_gate_once_in_set_order(cfg):
    findings = evaluate(cfg, [], [ob(FLOOR_ID, "gates:verify"), ob("built", "gates:build"), ob("v", "step:verify")], "t")
    names = missing_gates(cfg, findings)
    expected = list(dict.fromkeys([*cfg.gate_sets["build"], *cfg.gate_sets["verify"]]))
    assert names == expected and len(set(names)) == len(names)


def test_missing_gates_ignores_satisfied_and_non_gate_findings(cfg):
    events = gates(1, cfg, "t")
    findings = evaluate(cfg, events, [ob(FLOOR_ID, "gates:verify"), ob("v", "step:verify")], "t")
    assert missing_gates(cfg, findings) == []


# --------------------------------------------------------------------------- the audit at finish


def last(flow_repo, run, etype: str) -> dict:
    return flow_repo.events(run, etype)[-1]


def final_tree(git, run) -> str:
    return git(Path(run.state["worktree"]), "rev-parse", "HEAD^{tree}").strip()


def pushed(git, flow_repo, run) -> bool:
    return run.state["branch"] in git(flow_repo.origin, "branch", "--list")


def conformance_section(body: str) -> list[str]:
    return body.split("## Conformance\n\n", 1)[1].split("\n\n## ", 1)[0].splitlines()


def other_evidence(run) -> None:
    """What a walked run would show for every default obligation but `reviewed`: a verify step, a human's plan."""
    run.emit("step_finished", key="verify/verify", status="done", summary="")
    run.emit("verify_proof", **{k: v for k, v in proof(0, claims=[claim(0, "backed")]).items()
                                if k not in ("seq", "ts", "type")})
    run.emit("phase_approved", phase="plan", by="me")


def without_proof(data: dict) -> None:
    """A config edit for a run the test walks with a scripted verify step that makes no proof check (yet): the
    `proven` default is switched off, as a pack would."""
    data.setdefault("policy", {}).setdefault("obligations", {})["proven"] = None


def test_finish_audits_and_reports_in_report_mode(flow_repo, gh, git):
    run = begin_finish(flow_repo)  # no verify or review ran
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    checked = last(flow_repo, run, "conformance_checked")
    tree = final_tree(git, run)
    assert checked["tree"] == tree and checked["enforce"] == "report" and checked["passed"] is False
    ran = [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]
    assert [e["gate"] for e in ran] == flow_repo.cfg.gate_sets["verify"]
    assert all(e["tree"] == tree and e["passed"] for e in ran)
    statuses = {o["id"]: o["status"] for o in checked["obligations"]}
    assert statuses["reviewed"] == "missing" and statuses[FLOOR_ID] == "satisfied"
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert "Conformance: " in body and "`reviewed` missing" in body
    assert body.index("## Gates") < body.index("## Conformance") < body.index("## Skipped steps")
    assert pushed(git, flow_repo, run) and len(created(gh)) == 1


@pytest.mark.parametrize("overlay", [False, True])
def test_the_audit_refuses_a_ramp_approval_once_the_overlay_holds(flow_repo, gh, git, overlay):
    """Ruling T: `define` or `plan` may be approved on the ramp before the run touches a security path; the audit at
    `finish` reads the overlay on the tree it is about to push."""
    run = begin_finish(flow_repo)
    if overlay:
        flow_repo.configure({**SMALL, "conditions": {"security_path": {"any": None, "check": "file_exists",
                                                                         "path": "README.md"}}})
    run.emit("step_finished", key="verify/verify", status="done", summary="")
    run.emit("phase_approved", phase="plan", by="runner", ramp={"samples": 5, "profile": "S"})
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    [plan] = [o for o in last(flow_repo, run, "conformance_checked")["obligations"] if o["id"] == "plan_approved"]
    if overlay:
        assert plan["status"] == "missing" and "security overlay" in plan["note"]
    else:
        assert plan["status"] == "satisfied" and plan["note"] == "approval ramp"


@pytest.mark.parametrize("reviewed", [True, False])
def test_a_ramp_approval_refused_under_the_overlay_names_the_retry_that_asks_a_person(flow_repo, gh, git, reviewed):
    """Ruling Z: the stop names `agentflow retry <run> <phase>/<step>`, the phase's `role: review` step when it ran in
    this run (else its first step), which walks the phase again and raises its approval for a person."""
    run = begin_finish(flow_repo)
    flow_repo.configure({**SMALL, "policy": {"enforce": "block"},
                         "conditions": {"security_path": {"any": None, "check": "file_exists", "path": "README.md"}}},
                        edit=with_doubt)  # `plan` has its review
    run.emit("step_finished", key="verify/verify", status="done", summary="")
    run.emit("step_finished", key="plan/plan", status="done", summary="")
    if reviewed:
        run.emit("step_finished", key="plan/plan_review", status="done", summary="")
    else:  # an XS route skips the plan's review
        run.emit("step_skipped", key="plan/plan_review", phase="plan", reason="route XS")
    run.emit("phase_approved", phase="plan", by="runner", ramp={"samples": 5, "profile": "S"})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "conformance_failed" and not pushed(git, flow_repo, run)
    inbox = " ".join(Path(raised["inbox"]).read_text(encoding="utf-8").split())
    step = "plan/plan_review" if reviewed else "plan/plan"
    assert (f"The approval ramp approved `plan`, but the security overlay holds, so a person must approve it: "
            f"`agentflow retry {run.id} {step}` runs `{step}` again and raises `plan`'s approval; once you approve "
            f"it, `{FINISH}` audits again.") in inbox


def test_block_mode_stops_before_the_push(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**SMALL, "policy": {"enforce": "block"}})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "conformance_failed" and raised["key"] == FINISH
    assert "have no evidence on the tree to be pushed" in raised["summary"] and "reviewed" in raised["summary"]
    assert last(flow_repo, run, "conformance_checked")["passed"] is False
    assert not pushed(git, flow_repo, run) and gh_calls(gh) == []
    inbox = " ".join(Path(raised["inbox"]).read_text(encoding="utf-8").split())
    assert f"agentflow retry {run.id} {BRANCH_REVIEW}" not in inbox  # this run never walked it: retry would refuse it
    assert "never ran `branch_review`, so no retry can bring its evidence" in inbox
    assert f"`agentflow retry {run.id} {FINISH}` audits again" in inbox


def test_retry_after_conformance_stop_audits_again_and_pushes(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**SMALL, "policy": {"enforce": "block"}})
    other_evidence(run)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert [o["id"] for o in last(flow_repo, run, "conformance_checked")["obligations"]
            if o["status"] == "missing"] == ["reviewed"]
    run.emit("step_finished", key=BRANCH_REVIEW, status="done", summary="")
    retry(run, FINISH, "me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    checks = flow_repo.events(run, "conformance_checked")
    assert len(checks) == 2 and checks[-1]["passed"] is True
    assert flow_repo.events(run, "pr_opened") and pushed(git, flow_repo, run)


def test_retrying_the_missing_step_runs_it_again_then_finish_audits_and_pushes(flow_repo, gh, git):
    """The way on the inbox names: `agentflow retry <run> review/branch_review` reruns the review in its approved
    phase, and clears the `conformance_failed` stop, so `finish` audits again and pushes."""
    flow_repo.configure({**SMALL, "policy": {"enforce": "block"}})
    flow_repo.script({BRANCH_REVIEW: [review(), review()]})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"
    run.emit("step_committed", key="review/fix_findings", sha="0" * 40, summary="a change no review has seen")
    other_evidence(run)
    approve(run, "review", by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "conformance_failed" and not pushed(git, flow_repo, run)
    inbox = " ".join(Path(raised["inbox"]).read_text(encoding="utf-8").split())
    assert f"`agentflow retry {run.id} {BRANCH_REVIEW}` runs `{BRANCH_REVIEW}` again" in inbox and "never ran" not in inbox

    assert retry(run, BRANCH_REVIEW, "me") == BRANCH_REVIEW
    assert run.state["waiting"] is None
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"  # the review phase ran it again
    assert [c["step"] for c in flow_repo.calls()].count(BRANCH_REVIEW) == 2
    approve(run, "review", by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    checks = flow_repo.events(run, "conformance_checked")
    assert len(checks) == 2 and checks[-1]["passed"] is True
    assert pushed(git, flow_repo, run) and len(created(gh)) == 1


def test_retrying_a_task_the_walk_does_not_visit_settles_the_phase_once(flow_repo, gh, git):
    """A retried key under a step that is already done (a committed task) is never walked again: the approved phase
    settles once more, then stays approved. It does not reopen on every advance."""
    flow_repo.configure(SMALL)
    flow_repo.script({BRANCH_REVIEW: [review()]})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"
    approve(run, "review", by="me")
    task = "review/branch_review/task-1/implement"  # a key nested under a done step: `run_step` never reaches it
    run.emit("step_started", key=task, phase="review")
    run.emit("step_finished", key=task, status="done", summary="")
    run.emit("pr_opened", url="https://github.com/acme/repo/pull/42", key=FINISH)  # finish already pushed
    retry(run, task, "me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "awaiting_approval"  # walked and settled again, once
    approve(run, "review", by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"  # no fresh approval asked: the retry is settled
    review_approvals = [e for e in flow_repo.events(run, "phase_approved") if e["phase"] == "review"]
    assert [e["by"] for e in review_approvals] == ["me", "me"]  # the first approval, and the one the retry asked
    assert len([e for e in flow_repo.events(run, "handoff_written") if e["phase"] == "review"]) == 1
    assert len([e for e in flow_repo.events(run, "phase_approval_raised") if e.get("phase") == "review"]) == 2
    assert [c["step"] for c in flow_repo.calls()].count(BRANCH_REVIEW) == 1


def test_a_file_left_after_the_first_dirty_check_stops_the_audit(flow_repo, gh, git, monkeypatch):
    """Something between `finish`'s first check and the audit (the sync's merge gates) leaves a file: the audit
    refuses to snapshot a tree the push would not send."""
    from agentflow.sync_lane import SyncLane

    def sync_leaving_a_file(self, phase, step, key):
        (self.worktree / "leftover.txt").write_text("from a gate\n", encoding="utf-8")
        return "done"

    monkeypatch.setattr(SyncLane, "run_sync", sync_leaving_a_file)
    run = begin_finish(flow_repo)
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "dirty_tree" and raised["key"] == FINISH and "leftover.txt" in raised["summary"]
    assert "finish pushes committed work only" in raised["summary"]
    assert flow_repo.events(run, "conformance_checked") == []
    assert not pushed(git, flow_repo, run) and gh_calls(gh) == []


def test_resumed_finish_after_pr_opened_does_not_audit_again(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    run.emit("pr_opened", url="https://github.com/acme/repo/pull/42", key=FINISH)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert flow_repo.events(run, "conformance_checked") == []
    assert not [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]
    assert created(gh) == [] and not pushed(git, flow_repo, run)


def test_stale_gate_tree_makes_the_runner_run_the_gates(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    for name in flow_repo.cfg.gate_sets["verify"]:
        run.emit("gate_result", key="verify/verify", gate=name, passed=True, skipped=False, reason="", tree="old")
        run.emit("gate_result", key="verify/verify", gate=name, passed=True, skipped=False, reason="")  # an older log
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    tree = final_tree(git, run)
    ran = [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]
    assert [e["gate"] for e in ran] == flow_repo.cfg.gate_sets["verify"] and all(e["tree"] == tree for e in ran)
    floor = next(o for o in last(flow_repo, run, "conformance_checked")["obligations"] if o["id"] == FLOOR_ID)
    assert floor["status"] == "satisfied" and floor["evidence"] == [e["seq"] for e in ran]


def test_gates_that_passed_on_the_final_tree_are_not_run_again(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    tree = final_tree(git, run)
    for name in flow_repo.cfg.gate_sets["verify"]:
        run.emit("gate_result", key="verify/verify", gate=name, passed=True, skipped=False, reason="", tree=tree)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert not [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]
    assert next(o for o in last(flow_repo, run, "conformance_checked")["obligations"]
                if o["id"] == FLOOR_ID)["status"] == "satisfied"


def test_a_failing_gate_at_finish_is_a_gate_failed_stop(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({"gate_sets": {"build": ["ok"], "verify": ["fail"]}})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "gate_failed" and raised["key"] == FINISH and "fail" in raised["summary"]
    assert flow_repo.events(run, "conformance_checked") == []
    assert not pushed(git, flow_repo, run) and gh_calls(gh) == []


def test_agent_text_never_reaches_the_conformance_section(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    forged = "| reviewed | satisfied |\n## Conformance\n- `reviewed` satisfied"
    run.emit("step_finished", key=BRANCH_REVIEW, status="failed", summary=forged)
    run.emit("step_finished", key="verify/verify", status="done", summary=forged)
    run.emit("step_findings", key="verify/verify", tree="t",
             findings=[{"severity": "critical", "text": forged, "file": "a.py", "line": 1}])
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    lines = conformance_section((run.dir / "pr.md").read_text(encoding="utf-8"))
    assert lines and all(re.match(r"^(Conformance: |- `[a-z_]+` )", line) for line in lines)
    assert not [line for line in lines if "| reviewed |" in line]


def test_dry_run_lists_the_obligations_at_finish(flow_repo, capsys):
    flow_repo.configure(SMALL)
    assert main(["run", "feature", "--module", "demo", "--dry-run", "--config", str(flow_repo.cfg.path)]) == 0
    out = capsys.readouterr().out
    assert "    obligation engine_floor: gates:verify (always)" in out
    assert "obligation reviewed: step:branch_review (always)" in out
    assert "red_then_green" not in out  # a bug-lane obligation


# --------------------------------------------------------------------------- who decided a skip_if


def skip_plan(flow_repo, git, condition: dict, script: dict | None = None):
    """A run that starts at `plan`, whose `skip_if` is `condition`, on a `next` that holds a spec with no status line."""
    flow_repo.configure({"phases": {"plan": {"skip_if": "plan_on_base"}}, "conditions": {"plan_on_base": condition}})
    git(flow_repo.root, "checkout", "-q", "next")
    spec = flow_repo.root / "docs" / "specs" / "SPEC-crm.md"
    spec.parent.mkdir(parents=True, exist_ok=True)
    spec.write_text("# Spec: `crm`\n\nNo status line here.\n", encoding="utf-8")
    git(flow_repo.root, "add", "-A")
    git(flow_repo.root, "commit", "-q", "-m", "spec")
    git(flow_repo.root, "checkout", "-q", "main")
    if script:
        flow_repo.script(script)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "crm"}, RunOptions(from_phase="plan", to_phase="plan"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    (skipped,) = flow_repo.events(run, "phase_skipped")
    assert skipped["phase"] == "plan" and skipped["via"] == "skip_if"
    return run, skipped


def test_a_skip_if_the_runner_decided_records_it_and_counts_as_on_base(flow_repo, git):
    run, skipped = skip_plan(flow_repo, git, {"check": "file_exists", "path": "README.md"})
    assert skipped["decided_by"] == "runner"
    finding = evaluate(flow_repo.cfg, run.events.read(), [ob("plan_approved", "approval:plan")], "t")[0]
    assert finding.status == "satisfied" and finding.note == "on base"


def test_a_skip_if_an_agent_decided_records_it_and_is_not_approval(flow_repo, git):
    condition = {"check": "status_line", "file": "docs/specs/SPEC-{module}.md", "approved": r"\*\*Status: approved",
                 "pending": "pending approval", "on_unknown": "agent"}
    answer = {"result": {"status": "done", "summary": "looks approved", "signals": {"answer": "yes"}}}
    run, skipped = skip_plan(flow_repo, git, condition, {"plan/skip_if": [answer]})
    assert skipped["decided_by"] == "agent"
    assert evaluate(flow_repo.cfg, run.events.read(), [ob("plan_approved", "approval:plan")], "t")[0].status == "missing"


# --------------------------------------------------------------------------- finish keeps what the audit checked


def test_a_commit_made_during_the_audit_stops_before_the_push(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({"gates": {"sneaky": {"run": "git commit -q --allow-empty -m sneaky"}},
                         "gate_sets": {"build": ["ok"], "verify": ["sneaky"]}})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "blocked" and raised["key"] == FINISH and "HEAD moved" in raised["summary"]
    assert not pushed(git, flow_repo, run) and gh_calls(gh) == []


def test_approving_a_gate_failed_stop_at_finish_runs_the_audit_again(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({"gate_sets": {"build": ["ok"], "verify": ["fail"]}})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert last(flow_repo, run, "hitl_raised")["kind"] == "gate_failed"
    flow_repo.configure(SMALL)  # the human fixed the cause: the verify set passes now
    approve(run, FINISH, by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    (checked,) = flow_repo.events(run, "conformance_checked")
    ran = [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]
    assert [(e["gate"], e["passed"]) for e in ran] == [("fail", False), ("ok", True)]
    floor = next(o for o in checked["obligations"] if o["id"] == FLOOR_ID)
    assert floor["status"] == "satisfied" and floor["evidence"] == [ran[-1]["seq"]]
    assert pushed(git, flow_repo, run)


# --------------------------------------------------------------------------- whole runs: today's bar is 100% met


@pytest.fixture
def ci_gh(monkeypatch, tmp_path):
    from test_ci import BIN, URL, Gh

    log, checks = tmp_path / "ci-gh.jsonl", tmp_path / "checks.json"
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_URL", URL)
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    log.touch()
    gh = Gh(log, checks)
    gh.play({"checks": [{"name": "backend", "state": "SUCCESS", "bucket": "pass", "link": URL}]})
    return gh


def fully_met(flow_repo, run) -> dict:
    (checked,) = flow_repo.events(run, "conformance_checked")
    statuses = {o["id"]: o["status"] for o in checked["obligations"]}
    assert checked["passed"] is True, checked["obligations"]
    assert set(statuses.values()) <= {"satisfied", "not_applicable"}, statuses
    return statuses


def walk(flow_repo, run) -> list[str]:
    asked = []
    status = advance(run, flow_repo.cfg, RunOptions())
    while status == "awaiting_approval":
        asked.append(run.state["waiting"]["phase"])
        approve(run, asked[-1], by="me")
        status = advance(run, flow_repo.cfg, RunOptions())
    assert status == "done", run.state["waiting"]
    return asked


def test_a_whole_feature_run_meets_every_obligation(flow_repo, ci_gh):
    from test_ci import PIPE

    spec, plan = "docs/specs/SPEC-demo.md", "docs/plans/2026-10-29-demo.md"
    flow_repo.configure(PIPE, autopilot=True, edit=without_proof)
    flow_repo.script({
        "define/draft": [{"write": {spec: "# Spec: `demo`\n\n**Status: approved** 2026-10-01\n\n## Open Questions\n\n"
                                          "None for this module.\n"}, "result": {"status": "done", "summary": "drafted"}}],
        "plan/plan": [{"write": {plan: "# Plan: demo\n\n### Task 1: One\n\n**Depends on:** none\n\n- [ ] **Step 1: Do it**\n"},
                       "result": {"status": "done", "summary": "planned"}}],
    })
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    assert walk(flow_repo, run) == ["define", "plan"]
    statuses = fully_met(flow_repo, run)
    assert {k: v for k, v in statuses.items() if v == "satisfied"}.keys() >= {"verified", "reviewed", "plan_approved", FLOOR_ID}


def begin_bug_to_finish(flow_repo, acts: dict):
    from test_ci import FIXED, GOOD_TEST, PIPE, RED

    flow_repo.configure(PIPE, autopilot=True, edit=without_proof)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED], **acts})
    return start(flow_repo.cfg, flow_repo.root, "bug", {"task": "đăng nhập lỗi"}, RunOptions())


def test_a_plain_bug_run_meets_every_obligation(flow_repo, ci_gh):
    run = begin_bug_to_finish(flow_repo, {})
    assert walk(flow_repo, run) == ["define"]
    statuses = fully_met(flow_repo, run)
    assert {k for k, v in statuses.items() if v == "satisfied"} >= {"verified", "reviewed", "red_then_green", FLOOR_ID}


def test_a_bug_run_with_a_review_refine_round_meets_every_obligation(flow_repo, ci_gh):
    blocking = {"severity": "blocking", "file": "src/one.py", "line": 3, "text": "Thiếu kiểm tra quyền"}
    run = begin_bug_to_finish(flow_repo, {
        BRANCH_REVIEW: [{"result": {"status": "done", "summary": "x", "findings": [blocking]}},
                        {"result": {"status": "done", "summary": "clean"}}],
        "review/fix_findings": [{"write": {"src/one.py": "x = 2\n"}, "result": {"status": "done", "summary": "fixed"}}],
    })
    assert walk(flow_repo, run) == ["define"]
    events = run.events.read()
    assert [e["phase"] for e in events if e["type"] == "phase_rejected"] == ["review"]
    fix = [e for e in events if e["type"] == "step_committed" and e["key"] == "review/fix_findings"]
    verify = [e for e in events if e["type"] == "step_finished" and e["key"] == "verify/verify" and e["status"] == "done"]
    assert fix and verify and verify[-1]["seq"] < fix[-1]["seq"]  # the verify step ran before the fix: still counts
    statuses = fully_met(flow_repo, run)
    assert {k for k, v in statuses.items() if v == "satisfied"} >= {"verified", "reviewed", "red_then_green", FLOOR_ID}


def test_an_unknown_enforce_mode_fails_closed_as_block(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**SMALL, "policy": {"enforce": "blok"}})
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    assert last(flow_repo, run, "hitl_raised")["kind"] == "conformance_failed"
    assert last(flow_repo, run, "conformance_checked")["enforce"] == "block"
    assert not pushed(git, flow_repo, run)


def test_an_unparseable_obligation_is_missing_at_finish(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**SMALL, "policy": {"obligations": {"typo": {"require": ["stepp:verify"]}}}})
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"  # report mode: the gap ships, shown
    typo = next(o for o in last(flow_repo, run, "conformance_checked")["obligations"] if o["id"] == "typo")
    assert typo["status"] == "missing" and typo["note"] == "unrecognised evidence item"


def test_audit_reuses_a_pass_by_input_hash(flow_repo, gh, git):
    from test_feature_lane import SMALL

    from agentflow.gates import input_hashes
    from agentflow.guards import snapshot

    flow_repo.configure({**SMALL, "gates": {"ok": {"inputs": ["only_here/**"]}}})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="ship"))
    worktree = Path(run.state["worktree"])
    earlier = input_hashes(flow_repo.cfg, [flow_repo.cfg.gates["ok"]], worktree, snapshot(worktree))
    # the pass is on another tree (the run's code changed since, outside `only_here/**`), and carries the same hash
    run.emit("gate_result", key="verify/verify", gate="ok", passed=True, skipped=False, reason="", tree="older",
             input_hash=earlier["ok"])
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    checked = last(flow_repo, run, "conformance_checked")
    floor = next(o for o in checked["obligations"] if o["id"] == FLOOR_ID)
    assert floor["status"] == "satisfied" and floor["note"] == ""
    assert not [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]


# --------------------------------------------------------------------------- the full verify set once, at finish

# A neutral finding: no security keyword, so no security review joins the round.
TIERED_FINDING = {"severity": "blocking", "file": "src/one.py", "line": 3, "text": "Thiếu kiểm tra giá trị rỗng"}
DONE = {"status": "done", "summary": "did it"}


def tiered(flow_repo, run_cmd: str = "echo fine", sync: dict | None = None, patch: dict | None = None) -> None:
    """The verify set is one gate, `ok`, whose `inputs` and `affected` paths are `src/**`; both `fix_findings` steps
    run the affected tier; the run ends at `finish` (no `ci` step), whose `sync` step gets `sync` on top. `patch`
    goes on top of the config."""
    def edit(data: dict) -> None:
        without_proof(data)
        for phase in ("verify", "review"):
            for step in data["phases"][phase]["steps"]:
                if isinstance(step, dict) and step.get("id") == "fix_findings":
                    step["gate_tier"] = "affected"
        data["phases"]["ship"]["steps"] = [s for s in data["phases"]["ship"]["steps"] if s.get("type") != "ci"]
        next(s for s in data["phases"]["ship"]["steps"] if s.get("type") == "finish")["sync"].update(sync or {})

    gate = {"run": run_cmd, "inputs": ["src/**"], "affected": {"run": "true {paths}", "paths": ["src/**"]}}
    config = {"gate_sets": {"build": ["ok"], "verify": ["ok"], "setup": []}, "gates": {"ok": gate}}
    for name, value in (patch or {}).items():
        config[name] = {**config.get(name, {}), **value}
    flow_repo.configure(config, autopilot=True, edit=edit)


def review_fixing(flow_repo, path: str, extra: dict | None = None) -> None:
    flow_repo.script({BRANCH_REVIEW: [review(TIERED_FINDING), review()],
                      "review/fix_findings": [{"write": {path: "x = 2\n"}, "result": DONE}], **(extra or {})})


def audit_gate_runs(monkeypatch) -> list:
    """The `run_gates` calls the conformance audit makes."""
    import agentflow.conformance as conformance

    calls: list = []
    real = conformance.run_gates

    def recording(cfg, names, *args, **kwargs):
        calls.append(names)
        return real(cfg, names, *args, **kwargs)

    monkeypatch.setattr(conformance, "run_gates", recording)
    return calls


def test_a_tiered_run_runs_the_full_suite_once(flow_repo, gh, git, monkeypatch):
    """The verify step runs the full set; the review's fix lands outside the gate's `inputs`, so its gates reuse that
    pass (no gate result under its key), and its commit still counts as verified work: nothing goes stale."""
    from datetime import UTC, datetime

    from agentflow.metrics import run_metrics
    from agentflow.signals import run_signals

    tiered(flow_repo, patch={"policy": {"enforce": "block"}})
    review_fixing(flow_repo, "docs/note.md")  # outside the gate's `inputs`
    audited = audit_gate_runs(monkeypatch)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="verify"))
    run.emit("phase_approved", phase="plan", by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    events = run.events.read()
    assert not [e for e in events if e["type"] == "gate_result" and e["key"] == "review/fix_findings"]
    reused = [e for e in events if e["type"] == "gates_reused" and e["key"] == "review/fix_findings"]
    assert reused and reused[-1]["gates"] == ["ok"]
    assert [e for e in events if e["type"] == "step_committed" and e["key"] == "review/fix_findings"]
    assert run_signals(events, run_metrics(events, datetime.now(UTC)), full_suite=["ok"])["full_suite_runs"] == 1
    assert last(flow_repo, run, "conformance_checked")["passed"] is True
    assert audited == [] and pushed(git, flow_repo, run) and len(created(gh)) == 1


def test_a_fix_with_no_earlier_full_pass_runs_the_full_set_once_at_finish(flow_repo, gh, git, monkeypatch):
    from datetime import UTC, datetime

    from agentflow.metrics import run_metrics
    from agentflow.signals import run_signals

    tiered(flow_repo)
    review_fixing(flow_repo, "docs/note.md")  # outside the gate's `inputs`
    audited = audit_gate_runs(monkeypatch)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    other_evidence(run)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    events = run.events.read()
    fixed = [e for e in events if e["type"] == "gate_result" and e["key"] == "review/fix_findings"]
    assert [(e["gate"], e.get("tier"), e["skipped"]) for e in fixed] == [("ok", "affected", True)]
    assert run_signals(events, run_metrics(events, datetime.now(UTC)), full_suite=["ok"])["full_suite_runs"] == 1
    assert [e["gate"] for e in events if e["type"] == "gate_result" and e["key"] == FINISH] == ["ok"]
    assert last(flow_repo, run, "conformance_checked")["passed"] is True
    assert audited == [] and pushed(git, flow_repo, run) and len(created(gh)) == 1


def test_a_fix_inside_the_inputs_runs_the_full_set_again_at_finish(flow_repo, gh, git, monkeypatch):
    from agentflow.gates import input_hashes

    tiered(flow_repo)
    review_fixing(flow_repo, "src/x.py")  # inside the gate's `inputs`
    audited = audit_gate_runs(monkeypatch)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="verify"))
    run.emit("phase_approved", phase="plan", by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    tree = final_tree(git, run)
    at_finish = [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH and e["gate"] == "ok"]
    assert len(at_finish) == 1 and "tier" not in at_finish[0] and at_finish[0]["passed"]
    worktree = Path(run.state["worktree"])
    assert at_finish[0]["input_hash"] == input_hashes(flow_repo.cfg, [flow_repo.cfg.gates["ok"]], worktree, tree)["ok"]
    assert audited == []  # the final check gave the audit its evidence
    checked = last(flow_repo, run, "conformance_checked")
    floor = next(o for o in checked["obligations"] if o["id"] == FLOOR_ID)
    assert checked["passed"] is True and floor["evidence"] == [at_finish[0]["seq"]]
    assert pushed(git, flow_repo, run)


def test_a_final_check_failure_goes_to_the_sync_session_and_is_committed(flow_repo, gh, git):
    tiered(flow_repo, run_cmd="test -f fixed.txt")  # the full command fails until `fixed.txt` exists
    review_fixing(flow_repo, "src/x.py", {
        f"{FINISH}/final_fix": [{"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}]})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    events = run.events.read()
    assert not [e for e in events if e["type"] == "hitl_raised"]
    failed = [e for e in events if e["type"] == "gate_result" and e["key"] == FINISH]
    assert [(e["gate"], e["passed"]) for e in failed] == [("ok", False)]
    (commit,) = [e for e in events if e["type"] == "step_committed" and e["key"] == f"{FINISH}/final_fix"]
    (opened,) = [e for e in events if e["type"] == "pr_opened"]
    assert commit["seq"] < opened["seq"]
    worktree = Path(run.state["worktree"])
    assert git(worktree, "log", "-1", "--format=%s").strip() == "Fix what the full verify run found"
    assert git(worktree, "rev-parse", "HEAD").strip() == commit["sha"]
    assert "fixed.txt" in git(flow_repo.origin, "ls-tree", "--name-only", run.state["branch"])
    assert [c["step"] for c in flow_repo.calls()].count(f"{FINISH}/final_fix") == 1


def test_without_a_deferred_run_finish_is_unchanged(flow_repo, gh, git):
    run = begin_finish(flow_repo)  # no step ran the affected tier
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    events = run.events.read()
    assert not [e for e in events if "final_fix" in str(e.get("key") or "")]
    start_seq = next(e["seq"] for e in events if e["type"] == "phase_started")
    assert [e["type"] for e in events if e["seq"] >= start_seq] == [
        "phase_started", "gate_result", "conformance_checked", "pr_opened", "step_finished", "phase_approved",
        "handoff_written", "run_finished"]


def test_a_final_check_failure_with_no_fix_session_is_a_gate_failed_stop(flow_repo, gh, git):
    tiered(flow_repo, run_cmd="test -f fixed.txt", sync={"fix_loop": False})
    review_fixing(flow_repo, "src/x.py")
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "gate_failed" and raised["key"] == FINISH and "would push: ok" in raised["summary"]
    assert f"{FINISH}/final_fix" not in [c["step"] for c in flow_repo.calls()]
    assert flow_repo.events(run, "conformance_checked") == [] and not pushed(git, flow_repo, run)


def test_a_final_fix_with_a_reused_gate_keeps_verified_and_needs_a_late_review(flow_repo, gh, git):
    """Verify set `[ok, other]`. `ok` fails only once the review's fix exists and until `fixed.txt` does; `other`'s
    inputs never change, so every later step reuses its first pass. The final fix's commit is verified work (`ok`
    ran, `other` was reused), so the verify step still counts; no review saw it, so block mode stops the push."""
    tiered(flow_repo, run_cmd="test -f fixed.txt || test ! -f src/x.py", patch={
        "gate_sets": {"verify": ["ok", "other"]}, "gates": {"other": {"run": "echo other", "inputs": ["lib/**"]}},
        "policy": {"enforce": "block"}})
    review_fixing(flow_repo, "src/x.py", {
        f"{FINISH}/final_fix": [{"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}]})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="verify"))
    run.emit("phase_approved", phase="plan", by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human", run.state["waiting"]
    events, fix = run.events.read(), f"{FINISH}/final_fix"
    assert [(e["gate"], e["passed"]) for e in events if e["type"] == "gate_result" and e["key"] == fix] == [("ok", True)]
    assert any(e["type"] == "gates_reused" and e["key"] == fix and e["gates"] == ["other"] for e in events)
    assert [e for e in events if e["type"] == "step_committed" and e["key"] == fix]
    checked = {o["id"]: o["status"] for o in last(flow_repo, run, "conformance_checked")["obligations"]}
    assert (checked["verified"], checked["reviewed"]) == ("satisfied", "missing"), checked
    assert last(flow_repo, run, "hitl_raised")["kind"] == "conformance_failed"
    assert "fixed.txt" not in git(flow_repo.origin, "ls-tree", "--name-only", run.state["branch"])  # fix not pushed


def test_a_stopped_final_fix_resumes_on_approval_and_reaches_a_pull_request(flow_repo, gh, git):
    fix = f"{FINISH}/final_fix"
    tiered(flow_repo, run_cmd="test -f fixed.txt")
    trying = {"write": {"notes/try.txt": "tried\n"}, "result": {"status": "done", "summary": "tried"}}
    review_fixing(flow_repo, "src/x.py", {
        fix: [trying, trying, trying, {"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "fixed"}}]})
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "fix_attempts_exhausted" and waiting["key"] == fix
    assert (Path(run.state["worktree"]) / "notes" / "try.txt").is_file()  # the session's edits are still uncommitted
    approve(run, fix, by="me")
    assert advance(run, flow_repo.cfg, RunOptions()) == "done", run.state["waiting"]
    events = run.events.read()
    assert [e["kind"] for e in events if e["type"] == "hitl_raised"] == ["fix_attempts_exhausted"]
    (commit,) = [e for e in events if e["type"] == "step_committed" and e["key"] == fix]
    (opened,) = [e for e in events if e["type"] == "pr_opened"]
    assert commit["seq"] < opened["seq"] and "fixed.txt" in git(flow_repo.origin, "ls-tree", "--name-only",
                                                                  run.state["branch"])


def test_a_final_check_that_fails_after_the_final_fix_is_done_is_a_gate_failed_stop(flow_repo, gh, git):
    fix = f"{FINISH}/final_fix"
    tiered(flow_repo, run_cmd="test -f fixed.txt")
    review_fixing(flow_repo, "src/x.py")
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions(from_phase="review"))
    run.emit("step_started", key=fix, phase="ship")
    run.emit("step_finished", key=fix, status="done", summary="an earlier final fix")
    assert advance(run, flow_repo.cfg, RunOptions()) == "waiting_human"
    raised = last(flow_repo, run, "hitl_raised")
    assert raised["kind"] == "gate_failed" and raised["key"] == FINISH and "would push: ok" in raised["summary"]
    assert fix not in [c["step"] for c in flow_repo.calls()]
    assert flow_repo.events(run, "conformance_checked") == [] and not pushed(git, flow_repo, run)


# --------------------------------------------------------------------------- verify.evidence: ci

CI_PACK = {"gate_sets": {**SMALL["gate_sets"], "setup": []}, "verify": {"evidence": "ci", "ci_checks": ["tests"]},
           "ci": {"poll_s": 0, "appear_min": 0, "timeout_min": 0},
           "conditions": {"never": {"any": None, "check": "file_exists", "path": "no/such/file"}}}


def with_ci_step(when: str | None = None):
    """A `configure(edit=...)` callable: the `ship` phase gets a `ci` step (the fixture drops it), run when `when` holds."""
    def edit(data: dict) -> None:
        step = {"id": "ci", "type": "ci", "gates": "setup"}
        if when:
            step["when"] = when
        data["phases"]["ship"]["steps"].append(step)
    return edit


def floor_finding(flow_repo, run) -> dict:
    [found] = [o for o in last(flow_repo, run, "conformance_checked")["obligations"] if o["id"] == FLOOR_ID]
    return found


def verify_results(flow_repo, run) -> list[dict]:
    return [e for e in flow_repo.events(run, "gate_result") if e.get("key") == FINISH]


def commit_in_worktree(git, run, rel: str) -> None:
    tree = Path(run.state["worktree"])
    (tree / rel).parent.mkdir(parents=True, exist_ok=True)
    (tree / rel).write_text("changed\n", encoding="utf-8")
    git(tree, "add", "-A")
    git(tree, "commit", "-q", "-m", f"Change {rel}")
    # recorded as the runner's own commit, or the `finish` guard stops on a branch commit it will not push
    run.emit("step_committed", key="build/build", sha=git(tree, "rev-parse", "HEAD").strip(), summary="a change")


def test_ci_mode_marks_verify_waiting_without_local_run(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**CI_PACK, "policy": {"enforce": "block"}}, edit=with_ci_step())
    other_evidence(run)
    run.emit("step_finished", key=BRANCH_REVIEW, status="done", summary="")
    advance(run, flow_repo.cfg, RunOptions())  # the `ci` step after `finish` is not this test's business
    checked = last(flow_repo, run, "conformance_checked")
    found = floor_finding(flow_repo, run)
    assert found["status"] == "waiting_ci" and found["note"] == "waiting for CI"
    assert verify_results(flow_repo, run) == []  # the audit ran no verify gate
    assert checked["passed"] is True and checked["enforce"] == "block"  # waiting is not missing: block mode goes on
    assert flow_repo.events(run, "ci_evidence_fallback") == [] and pushed(git, flow_repo, run)


def test_ci_paths_change_falls_back(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure(CI_PACK, edit=with_ci_step())
    commit_in_worktree(git, run, ".github/workflows/ci.yml")
    advance(run, flow_repo.cfg, RunOptions())
    [fallback] = flow_repo.events(run, "ci_evidence_fallback")
    assert fallback["reason"] == "ci_paths" and fallback["paths"] == [".github/workflows/ci.yml"]
    assert [e["gate"] for e in verify_results(flow_repo, run)] == flow_repo.cfg.gate_sets["verify"]
    assert floor_finding(flow_repo, run)["status"] == "satisfied"


def test_empty_ci_paths_keeps_workflow_floor(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**CI_PACK, "verify": {**CI_PACK["verify"], "ci_paths": []}}, edit=with_ci_step())
    commit_in_worktree(git, run, ".github/workflows/ci.yml")
    advance(run, flow_repo.cfg, RunOptions())
    [fallback] = flow_repo.events(run, "ci_evidence_fallback")
    assert fallback["reason"] == "ci_paths" and fallback["paths"] == [".github/workflows/ci.yml"]
    assert verify_results(flow_repo, run)


@pytest.mark.parametrize("rel", ["azure-pipelines.yml", ".azuredevops/x.yml", ".azure-pipelines/build/x.yml"])
def test_conformance_azure_pipeline_change_not_left_to_ci(flow_repo, gh, git, rel):
    from agentflow.conformance import ci_scope_fallback
    from agentflow.integrations import Hosts

    run = begin_finish(flow_repo)
    flow_repo.configure(CI_PACK, edit=with_ci_step())
    commit_in_worktree(git, run, rel)
    tree, lane = Path(run.state["worktree"]), run.state["pipeline"]
    executor = flow_repo.executor(run)
    # a GitHub pack leaves a pipeline file to CI: it is no CI path there
    assert ci_scope_fallback(flow_repo.cfg, run, tree, executor, lane) is None
    flow_repo.cfg.hosts = Hosts("azure_repos", "github")
    assert ci_scope_fallback(flow_repo.cfg, run, tree, executor, lane) == {"reason": "ci_paths", "paths": [rel]}
    commit_in_worktree(git, run, ".github/workflows/ci.yml")  # the GitHub floor holds on Azure Repos too
    fallback = ci_scope_fallback(flow_repo.cfg, run, tree, executor, lane)
    assert fallback is not None and sorted(fallback["paths"]) == sorted([rel, ".github/workflows/ci.yml"])


def test_pack_ci_paths_add_to_floor(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**CI_PACK, "verify": {**CI_PACK["verify"], "ci_paths": ["ci/**"]}}, edit=with_ci_step())
    commit_in_worktree(git, run, "ci/run.sh")
    advance(run, flow_repo.cfg, RunOptions())
    [fallback] = flow_repo.events(run, "ci_evidence_fallback")
    assert fallback["reason"] == "ci_paths" and fallback["paths"] == ["ci/run.sh"]
    assert verify_results(flow_repo, run)


def test_a_change_outside_ci_paths_still_waits(flow_repo, gh, git):
    run = begin_finish(flow_repo)
    flow_repo.configure({**CI_PACK, "verify": {**CI_PACK["verify"], "ci_paths": ["ci/**"]}}, edit=with_ci_step())
    commit_in_worktree(git, run, "src/app.py")
    advance(run, flow_repo.cfg, RunOptions())
    assert floor_finding(flow_repo, run)["status"] == "waiting_ci"
    assert flow_repo.events(run, "ci_evidence_fallback") == [] and verify_results(flow_repo, run) == []


@pytest.mark.parametrize("edit", [with_ci_step("never"), None], ids=["when false", "no step"])
def test_no_ci_step_falls_back(flow_repo, gh, git, edit):
    run = begin_finish(flow_repo)
    flow_repo.configure(CI_PACK, edit=edit)
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"  # no human
    [fallback] = flow_repo.events(run, "ci_evidence_fallback")
    assert fallback["reason"] == "no_ci_step"
    assert [e["gate"] for e in verify_results(flow_repo, run)] == flow_repo.cfg.gate_sets["verify"]
    assert floor_finding(flow_repo, run)["status"] == "satisfied"


def test_ci_evidence_on_pushed_sha_satisfies(cfg):
    sha, other = "a" * 40, "b" * 40
    events = [ev(1, "ci_evidence", sha=sha, checks=[]), ev(2, "ci_evidence_missing", sha=other, missing=["tests"])]
    assert satisfied_by_ci(events, sha) is True
    assert satisfied_by_ci(events, other) is False  # a missing-checks record is no evidence
    assert satisfied_by_ci(events, "") is False and satisfied_by_ci([], sha) is False
    floor = ob(FLOOR_ID, "gates:verify")
    waiting = only(evaluate(cfg, events[1:], [floor], "t1", waiting={"verify"}), FLOOR_ID)
    assert waiting.status == "waiting_ci" and waiting.via == ""
    met = only(evaluate(cfg, events, [floor], "t1", waiting={"verify"}, ci_sha=sha), FLOOR_ID)
    assert (met.status, met.via, met.evidence) == ("satisfied", "ci_evidence", [1])
    stale = only(evaluate(cfg, events, [floor], "t1", waiting={"verify"}, ci_sha="c" * 40), FLOOR_ID)
    assert stale.status == "waiting_ci"


def test_waiting_gates_do_not_hide_another_missing_item(cfg):
    both = ob("both", "step:verify", "gates:verify")
    found = only(evaluate(cfg, [], [both], "t1", waiting={"verify"}), "both")
    assert found.status == "missing"
    assert missing_gates(cfg, [found], skip={"verify"}) == [] and missing_gates(cfg, [found]) == cfg.gate_sets["verify"]


def test_render_section_shows_waiting_ci():
    event = ev(9, "conformance_checked", tree="t" * 40, enforce="report", passed=True, obligations=[
        {"id": FLOOR_ID, "require": ["gates:verify"], "status": "waiting_ci", "evidence": [], "note": "waiting for CI",
         "via": ""}])
    lines = render_section(event, "run-1")
    assert lines[0] == "Conformance: 1 waiting for CI (report mode)"
    assert any(FLOOR_ID in line and "waiting_ci: gates:verify" in line and "waiting for CI" in line for line in lines[1:])


def test_local_mode_unchanged(flow_repo, gh, git):
    run = begin_finish(flow_repo)  # `verify.evidence` is `local` by default
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    assert flow_repo.events(run, "ci_evidence_fallback") == []
    assert [e["gate"] for e in verify_results(flow_repo, run)] == flow_repo.cfg.gate_sets["verify"]
    assert floor_finding(flow_repo, run)["status"] == "satisfied"


def test_ci_paths_changed_uses_the_guards_glob_rule():
    patterns = [".github/workflows/**", "ci/*.sh"]
    paths = ["src/a.py", ".github/workflows/sub/x.yml", "ci/run.sh", "ci/deep/run.sh", "ci/run.sh"]
    assert ci_paths_changed(paths, patterns) == [".github/workflows/sub/x.yml", "ci/run.sh"]
    assert ci_paths_changed(paths, []) == [] and ci_paths_changed([], patterns) == []
