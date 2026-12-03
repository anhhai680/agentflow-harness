"""The pure rules of the pr_sync pass (`pr_sync.py`): which runs to look at, and what to do about each PR."""

from __future__ import annotations

import types

import pytest

from agentflow import hitl, pipeline, pr_sync, run_control, slots, state, views
from agentflow.config import PR_SYNC_PIPELINE, RETRO_PIPELINE
from agentflow.gitops import MergeState
from agentflow.pipeline import RunOptions
from agentflow.state import Run

PUSHED = "a" * 40
URL = "https://github.com/o/r/pull/42"


def _cfg(**ci):
    return types.SimpleNamespace(ci=ci)


def ms(mergeable="MERGEABLE", merge_state="CLEAN", head=PUSHED, state="OPEN", draft=False, branch="flow/feature/x"):
    return MergeState(mergeable, merge_state, head, "t", 42, state, draft, branch)


def ev(type, ts="2026-12-04T10:00:00Z", **data):
    return {"type": type, "ts": ts, **data}


# --- verdict -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("state, reason", [
    (ms(state="MERGED"), "closed"), (ms(state="CLOSED"), "closed"), (ms(draft=True), "draft"),
    (ms(branch="other"), "branch"), (ms(head="f" * 40), "head_moved"),
    (ms(mergeable="UNKNOWN"), "unknown"), (ms(merge_state="BEHIND"), "mergeable"),
    (ms(merge_state="CLEAN"), "mergeable"), (ms(merge_state="BLOCKED"), "mergeable"),
])
def test_verdict_skips(state, reason):
    v = pr_sync.verdict(state, "flow/feature/x", PUSHED)
    assert (v.action, v.reason) == ("skip", reason) and reason in pr_sync.SKIP_REASONS


def test_verdict_details():
    assert pr_sync.verdict(ms(state="MERGED"), "flow/feature/x", PUSHED).detail == "MERGED"
    assert pr_sync.verdict(ms(branch="other"), "flow/feature/x", PUSHED).detail == "other"
    assert pr_sync.verdict(ms(merge_state="BEHIND"), "flow/feature/x", PUSHED).detail == "BEHIND"


def test_verdict_declined_skips():
    v = pr_sync.verdict(ms(mergeable="CONFLICTING"), "flow/feature/x", PUSHED, declined=True)
    assert (v.action, v.reason) == ("skip", "declined")


def test_verdict_declined_comes_before_the_merge_state_rows():
    v = pr_sync.verdict(ms(), "flow/feature/x", PUSHED, declined=True)
    assert (v.action, v.reason) == ("skip", "declined")


@pytest.mark.parametrize("state", [ms(mergeable="CONFLICTING", merge_state="DIRTY"), ms(mergeable="CONFLICTING"),
                                   ms(merge_state="DIRTY")])
def test_verdict_conflicting_or_dirty_syncs(state):
    v = pr_sync.verdict(state, "flow/feature/x", PUSHED)
    assert (v.action, v.reason) == ("sync", "conflicts")


def test_verdict_order_closed_beats_draft():
    v = pr_sync.verdict(ms(state="CLOSED", draft=True, branch="other", head="f" * 40, mergeable="CONFLICTING"),
                        "flow/feature/x", PUSHED, declined=True)
    assert v.reason == "closed"


def test_verdict_order_draft_beats_branch_and_head():
    v = pr_sync.verdict(ms(draft=True, branch="other", head="f" * 40), "flow/feature/x", PUSHED)
    assert v.reason == "draft"


def test_verdict_order_branch_beats_head_moved():
    v = pr_sync.verdict(ms(branch="other", head="f" * 40), "flow/feature/x", PUSHED)
    assert v.reason == "branch"


def test_verdict_order_head_moved_beats_declined_and_conflicts():
    v = pr_sync.verdict(ms(head="f" * 40, mergeable="CONFLICTING"), "flow/feature/x", PUSHED, declined=True)
    assert v.reason == "head_moved"


def test_verdict_a_conflict_on_a_moved_head_never_syncs():
    v = pr_sync.verdict(ms(head="f" * 40, mergeable="CONFLICTING", merge_state="DIRTY"), "flow/feature/x", PUSHED)
    assert v.action == "skip"


# --- candidates --------------------------------------------------------------------------------------------------


def _run(pipeline="feature", status="done", archived=None, ready=True, merged=False, url=URL, opened="2026-12-01T00:00:00Z",
         run_id="r1", branch="flow/feature/x"):
    state = {"run_id": run_id, "pipeline": pipeline, "status": status, "archived": archived, "branch": branch}
    events = [ev("pr_opened", ts=opened, url="https://old.example/pull/1"),
              ev("pr_opened", ts=opened, url=url)]
    if ready:
        events.append(ev("pr_marked_ready", url=url))
    if merged:
        events.append(ev("pr_merged", url=url))
    return state, events


def test_candidates_filters_and_orders():
    cfg = _cfg(keep_mergeable=["feature", "bug"])
    runs = [
        _run(run_id="late", opened="2026-12-03T00:00:00Z", url="https://github.com/o/r/pull/3"),
        _run(run_id="failed", status="failed"),
        _run(run_id="unlisted", pipeline="vuln"),
        _run(run_id="unready", ready=False),
        _run(run_id="merged", merged=True),
        _run(run_id="archived", archived={"by": "me", "at": "x"}),
        _run(run_id="retro", pipeline="retro"),
        _run(run_id="early", pipeline="bug", opened="2026-12-02T00:00:00Z", url="https://github.com/o/r/pull/2"),
    ]
    got = pr_sync.candidates(cfg, runs)
    assert [c.run_id for c in got] == ["early", "late"]
    first = got[0]
    assert (first.lane, first.branch, first.url, first.opened_at) == (
        "bug", "flow/feature/x", "https://github.com/o/r/pull/2", "2026-12-02T00:00:00Z")


def test_candidates_uses_the_last_pr_opened():
    state, events = _run(url="https://github.com/o/r/pull/9")
    assert pr_sync.candidates(_cfg(keep_mergeable=["feature"]), [(state, events)])[0].url.endswith("/pull/9")


def test_candidates_needs_a_url():
    state, events = _run()
    events = [e for e in events if e["type"] != "pr_opened"] + [ev("pr_opened")]
    assert pr_sync.candidates(_cfg(keep_mergeable=["feature"]), [(state, events)]) == []


def test_candidates_never_takes_an_engine_pipeline_even_if_listed():
    assert pr_sync.candidates(_cfg(keep_mergeable=["retro", "ask"]),
                              [_run(pipeline="retro"), _run(pipeline="ask")]) == []


def test_candidates_off_is_empty():
    assert pr_sync.candidates(_cfg(), [_run()]) == []
    assert pr_sync.candidates(_cfg(keep_mergeable=[]), [_run()]) == []


# --- last_pushed -------------------------------------------------------------------------------------------------


def test_last_pushed_across_run_and_records():
    run_events = [ev("pr_opened", ts="2026-12-01T00:00:00Z", sha="1" * 40),
                  ev("ci_round", ts="2026-12-02T00:00:00Z", sha="2" * 40)]
    records = [[ev("pr_synced", ts="2026-12-03T00:00:00Z", sha="3" * 40)]]
    assert pr_sync.last_pushed(run_events, records) == "3" * 40


def test_last_pushed_reads_record_ci_rounds():
    records = [[ev("pr_synced", ts="2026-12-03T00:00:00Z", sha="3" * 40),
                ev("ci_round", ts="2026-12-03T01:00:00Z", sha="4" * 40)]]
    assert pr_sync.last_pushed([ev("pr_updated", ts="2026-12-01T00:00:00Z", sha="1" * 40)], records) == "4" * 40


def test_last_pushed_prefers_the_later_run_event():
    run_events = [ev("auto_merge_synced", ts="2026-12-05T00:00:00Z", sha="5" * 40),
                  ev("base_synced", ts="2026-12-04T00:00:00Z", sha="6" * 40)]
    records = [[ev("pr_synced", ts="2026-12-03T00:00:00Z", sha="3" * 40)]]
    assert pr_sync.last_pushed(run_events, records) == "5" * 40


def test_last_pushed_ignores_other_events_and_empty_shas():
    run_events = [ev("pr_opened", ts="2026-12-01T00:00:00Z", sha="1" * 40),
                  ev("pr_marked_ready", ts="2026-12-02T00:00:00Z", sha="2" * 40),
                  ev("ci_round", ts="2026-12-03T00:00:00Z", sha="")]
    assert pr_sync.last_pushed(run_events, [[ev("run_done", sha="9" * 40)]]) == "1" * 40


def test_last_pushed_none_is_empty():
    assert pr_sync.last_pushed([], []) == ""
    assert pr_sync.last_pushed([ev("pr_marked_ready")], [[ev("run_created")]]) == ""


# --- declined ----------------------------------------------------------------------------------------------------


def test_declined_only_after_reject():
    assert pr_sync.declined([[ev("pr_synced"), ev("run_cancelled", reason="rejected")]]) is True
    assert pr_sync.declined([[ev("pr_synced"), ev("run_cancelled", by="me")]]) is False
    assert pr_sync.declined([[ev("pr_synced")]]) is False
    assert pr_sync.declined([]) is False


def test_declined_a_newer_record_lifts_an_older_rejection():
    older = [ev("pr_synced"), ev("run_cancelled", reason="rejected")]
    newer = [ev("pr_synced"), ev("pr_sync_finished", outcome="ok")]
    assert pr_sync.declined([older, newer]) is False
    assert pr_sync.declined([newer, older]) is True


# --- failed_in_a_row ---------------------------------------------------------------------------------------------


def test_failed_in_a_row_counts_and_resets():
    failed = [ev("pr_synced"), ev("pr_sync_finished", outcome="stopped")]
    unfinished = [ev("pr_synced")]
    ok = [ev("pr_synced"), ev("pr_sync_finished", outcome="ok")]
    assert pr_sync.failed_in_a_row([]) == 0
    assert pr_sync.failed_in_a_row([failed, unfinished]) == 2
    assert pr_sync.failed_in_a_row([failed, failed, ok]) == 0
    assert pr_sync.failed_in_a_row([failed, ok, failed]) == 1


def test_failed_in_a_row_resets_on_a_human_approval():
    records = [[ev("pr_synced")], [ev("pr_synced")], [ev("hitl_approved", kind="stop")], [ev("pr_synced")]]
    assert pr_sync.failed_in_a_row(records) == 1


def test_failed_in_a_row_ignores_a_finish_that_is_not_ok():
    records = [[ev("pr_synced"), ev("pr_sync_finished", outcome="skipped")], [ev("pr_synced")]]
    assert pr_sync.failed_in_a_row(records) == 2


def test_failed_in_a_row_never_counts_auto_merge_synced():
    records = [[ev("auto_merge_synced"), ev("base_synced"), ev("ci_round")]]
    assert pr_sync.failed_in_a_row(records) == 0


# ---- pr_sync is an engine pipeline: a record that can be approved and holds a slot

SOURCE = {"source_run": "r1", "url": URL}


def _record(flow_repo):
    return Run.create(flow_repo.cfg, flow_repo.root, PR_SYNC_PIPELINE, SOURCE, engine_pipeline=True)


def test_pr_sync_is_an_engine_pipeline(flow_repo):
    rec = _record(flow_repo)
    assert rec.state["pipeline"] == "pr_sync"
    assert state.ENGINE_PIPELINES == ("retro", "ask", "pr_sync") and state.NEVER_RESUMED == ("retro", "ask")
    assert state.engine_refusal(rec.id, "pr_sync") is None
    assert state.engine_refusal("x", "retro") and state.engine_refusal("x", "ask")


def test_advance_refuses_a_pr_sync_record(flow_repo):
    rec = _record(flow_repo)
    with pytest.raises(ValueError, match="pr_sync.*sync-prs"):
        pipeline.advance(rec, flow_repo.cfg, RunOptions())


def test_available_actions_pr_sync_vs_retro(flow_repo):
    questions = [hitl.Question("q1", "Which?", [hitl.Option("A", "this", True)], [], "other")]
    listed = {}
    for name in (PR_SYNC_PIPELINE, RETRO_PIPELINE):
        rec = Run.create(flow_repo.cfg, flow_repo.root, name, {}, engine_pipeline=True)
        rec.emit("phase_started", phase=name)
        hitl.raise_hitl(flow_repo.cfg, rec, "blocked", f"{name}/{name}", "Stopped", [])
        listed[name] = run_control.available_actions(rec)
    assert {"approve", "reject", "cancel"} <= set(listed[PR_SYNC_PIPELINE])
    assert listed[RETRO_PIPELINE] == ["pause", "cancel"]
    rec = Run.create(flow_repo.cfg, flow_repo.root, PR_SYNC_PIPELINE, {}, engine_pipeline=True)
    rec.emit("phase_started", phase=PR_SYNC_PIPELINE)
    hitl.raise_hitl(flow_repo.cfg, rec, "needs_human", "pr_sync/pr_sync", "Stopped", questions)
    assert "answer" in run_control.available_actions(rec)


def test_lane_phases_pr_sync(flow_repo):
    assert views.lane_phases(flow_repo.cfg, "pr_sync") == ["pr_sync"]


def test_a_pr_sync_record_is_approved_not_refused(flow_repo):
    rec = _record(flow_repo)
    rec.emit("phase_started", phase=PR_SYNC_PIPELINE)
    hitl.raise_hitl(flow_repo.cfg, rec, "blocked", "pr_sync/pr_sync", "Stopped", [])
    hitl.approve(rec, "pr_sync/pr_sync", by="me", note="rebase done")  # a retro or ask record raises NotWaiting here
    assert rec.state["waiting"] is None


def test_a_pr_sync_record_holds_a_slot_and_retro_does_not(flow_repo):
    cfg = flow_repo.configure({"slots": {"count": 3}})
    sync = Run.create(cfg, flow_repo.root, PR_SYNC_PIPELINE, SOURCE, engine_pipeline=True)
    retro = Run.create(cfg, flow_repo.root, RETRO_PIPELINE, {}, engine_pipeline=True)
    for rec in (sync, retro):
        rec.emit("run_updated", branch="b", worktree=str(flow_repo.root), base_sha=flow_repo.head())
        rec.emit("slot_acquired", slot=1, count=3)
    assert slots.held(cfg, flow_repo.root) == {1: sync.id}
