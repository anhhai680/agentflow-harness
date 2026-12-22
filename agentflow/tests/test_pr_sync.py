"""The pure rules of the pr_sync pass (`pr_sync.py`): which runs to look at, and what to do about each PR."""

from __future__ import annotations

import fcntl
import io
import json
import os
import types
from pathlib import Path

import pytest
from conftest import add_vuln_lane, land_on_origin, run_git
from test_ci import BIN, FAIL, FIX, PASS, PIPE, Gh, go, to_ship
from test_ci import URL as CI_URL
from test_config import issues_for

from agentflow import ci_lane, forge_github, gitops, hitl, pipeline, pr_sync, pr_sync_run, run_control, slots, state, sync_lane, views
from agentflow.config import PR_SYNC_PIPELINE, RETRO_PIPELINE
from agentflow.flow import main
from agentflow.forge import MergeState
from agentflow.pipeline import RunOptions
from agentflow.state import Run, list_runs, runs_root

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


def test_a_finished_pr_sync_record_is_not_project_work(flow_repo):
    from datetime import datetime, timezone

    from agentflow import graph_runs, lessons, retro

    rec = _record(flow_repo)
    run_control.cancel(rec, "test")
    assert rec.id not in [r.id for r in retro.finished_runs(flow_repo.root, None)]
    events = next(evs for r, evs in retro._runs(flow_repo.root) if r.id == rec.id)
    assert lessons._run_facts(events, datetime.now(timezone.utc), ()) is None
    assert graph_runs.run_graph(rec.id, events, touched=[], item_docs=[]) == ([], [], [])


def test_a_pr_sync_record_holds_a_slot_and_retro_does_not(flow_repo):
    cfg = flow_repo.configure({"slots": {"count": 3}})
    sync = Run.create(cfg, flow_repo.root, PR_SYNC_PIPELINE, SOURCE, engine_pipeline=True)
    retro = Run.create(cfg, flow_repo.root, RETRO_PIPELINE, {}, engine_pipeline=True)
    for rec in (sync, retro):
        rec.emit("run_updated", branch="b", worktree=str(flow_repo.root), base_sha=flow_repo.head())
        rec.emit("slot_acquired", slot=1, count=3)
    assert slots.held(cfg, flow_repo.root) == {1: sync.id}


# ---- end to end: `agentflow sync-prs` on the python fixture pack (GitHub's reads are faked at the Python level) ----

KEPT = {**PIPE, "ci": {**PIPE["ci"], "keep_mergeable": ["bug"]}}
RESOLVE = {"write": {"fixed.txt": "ok\n"}, "result": {"status": "done", "summary": "resolved"}}
SYNC1 = "ship/ci/sync-1"
CONFLICT, CLEAN = ("CONFLICTING", "DIRTY"), ("MERGEABLE", "CLEAN")


@pytest.fixture
def gh(monkeypatch, tmp_path):
    """The fake `gh` with a scripted `pr checks` (test_ci's), in place of the module-wide fixture of the same name."""
    log, checks = tmp_path / "gh.jsonl", tmp_path / "checks.json"
    monkeypatch.setenv("PATH", f"{BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(log))
    monkeypatch.setenv("FAKE_GH_URL", CI_URL)
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    log.touch()
    return Gh(log, checks)


def finished(flow_repo, gh, patch=KEPT):
    """A bug run that finished: green CI, its pull request marked ready."""
    gh.play(PASS)
    run = to_ship(flow_repo, patch)
    assert go(flow_repo, run) == "done"
    return run


def origin_head(flow_repo, run) -> str:
    return run_git(flow_repo.origin, "rev-parse", f"refs/heads/{run.state['branch']}").strip()


def hub(monkeypatch, flow_repo, run, *pairs, draft=False, state="OPEN", head=None, branch=None):
    """GitHub's view of the run's pull request: each read plays the next (mergeable, merge_state), the last repeating;
    the head is origin's source branch unless `head` says otherwise."""
    seen = []

    def read(_cwd, _url):
        seen.append(1)
        mergeable, merge_state = pairs[min(len(seen) - 1, len(pairs) - 1)]
        return MergeState(mergeable, merge_state, head or origin_head(flow_repo, run), "t", 42, state, draft,
                          run.state["branch"] if branch is None else branch)

    monkeypatch.setattr(forge_github, "pr_merge_state", read)
    monkeypatch.setattr(forge_github, "pr_head", lambda _cwd, _url: head or origin_head(flow_repo, run))
    return seen


def conflict(flow_repo, tmp_path) -> None:
    land_on_origin(flow_repo, tmp_path, {"fixed.txt": "theirs\n"}, fetch=False)


def spy_pushes(monkeypatch) -> list:
    """The arguments (after `push`) of every `git push` the runner makes from here on."""
    seen: list[tuple] = []
    real = gitops._git

    def spy(cwd, *args, **kw):
        if "push" in args:
            seen.append(tuple(args[args.index("push") + 1:]))
        return real(cwd, *args, **kw)

    monkeypatch.setattr(gitops, "_git", spy)
    return seen


def sync_prs(flow_repo, **kw):
    out = io.StringIO()
    code = pr_sync_run.run_pass(flow_repo.cfg, flow_repo.root, out=out, **kw)
    return code, out.getvalue()


def records(flow_repo) -> list:
    return [r for r in list_runs(flow_repo.root) if r.refresh()["pipeline"] == "pr_sync"]


def test_off_creates_nothing_and_calls_no_gh(flow_repo, gh):
    finished(flow_repo, gh, {**KEPT, "ci": {**KEPT["ci"], "keep_mergeable": []}})
    before = gh.calls()
    code, text = sync_prs(flow_repo)
    assert code == 0 and "nothing to keep mergeable" in text
    assert records(flow_repo) == [] and gh.calls() == before


def test_conflicting_pr_is_synced_and_ends_done(flow_repo, gh, monkeypatch, tmp_path):
    run = finished(flow_repo, gh)
    events = run.events.path.read_bytes()
    pushed = origin_head(flow_repo, run)
    hub(monkeypatch, flow_repo, run, CONFLICT, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    pushes = spy_pushes(monkeypatch)
    code, text = sync_prs(flow_repo)
    assert code == 0 and run.events.path.read_bytes() == events
    (record,) = records(flow_repo)
    assert record.refresh()["status"] == "done"
    log = record.events.read()
    kinds = [e["type"] for e in log]
    assert kinds.index("pr_synced") < kinds.index("pr_sync_finished")
    assert [e for e in log if e["type"] == "pr_sync_finished"][-1]["outcome"] == "ok"
    new = origin_head(flow_repo, run)
    assert new != pushed
    # one push per sync (GitHub reads CONFLICT twice, so two): each the sha the runner made, never forced
    assert len(pushes) == 2 and pushes[-1] == ("--no-verify", "-q", "origin", f"{new}:refs/heads/{run.state['branch']}")
    assert all(p[:3] == ("--no-verify", "-q", "origin") and len(p) == 4 and p[3].endswith(f":refs/heads/{run.state['branch']}")
               for p in pushes)
    assert not Path(record.state["worktree"]).exists()
    run_git(flow_repo.origin, "merge-base", "--is-ancestor", pushed, new)
    assert run_git(flow_repo.origin, "show", f"{new}:fixed.txt") == "ok\n"
    assert "pull/42" in text and pr_sync_run.last_pass(flow_repo.root) is not None


@pytest.mark.parametrize("pairs, kwargs, reason", [
    ([("MERGEABLE", "BEHIND")], {}, "mergeable"),
    ([("MERGEABLE", "CLEAN")], {}, "mergeable"),
    ([CONFLICT], {"state": "MERGED"}, "closed"),
    ([CONFLICT], {"state": "CLOSED"}, "closed"),
    ([CONFLICT], {"draft": True}, "draft"),
    ([CONFLICT], {"branch": "other"}, "branch"),
])
def test_skips_create_no_record(flow_repo, gh, monkeypatch, pairs, kwargs, reason):
    run = finished(flow_repo, gh)
    pushed = origin_head(flow_repo, run)
    hub(monkeypatch, flow_repo, run, *pairs, **kwargs)
    code, text = sync_prs(flow_repo)
    assert code == 0 and reason in text
    assert records(flow_repo) == [] and origin_head(flow_repo, run) == pushed
    assert reason in str(pr_sync_run.last_pass(flow_repo.root))


def test_unlisted_lane_is_not_a_candidate(flow_repo, gh, monkeypatch):
    run = finished(flow_repo, gh, {**KEPT, "ci": {**KEPT["ci"], "keep_mergeable": ["feature"]}})
    hub(monkeypatch, flow_repo, run, CONFLICT)
    code, text = sync_prs(flow_repo)
    assert code == 0 and records(flow_repo) == []


def test_head_not_last_pushed_is_head_moved(flow_repo, gh, monkeypatch):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT, head="f" * 40)
    code, text = sync_prs(flow_repo)
    assert code == 0 and "head_moved" in text and records(flow_repo) == []


def test_dry_run_creates_nothing(flow_repo, gh, monkeypatch):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT)
    code, text = sync_prs(flow_repo, dry_run=True)
    assert code == 0 and records(flow_repo) == []
    assert pr_sync_run.last_pass(flow_repo.root) is None


def test_second_pass_while_locked_creates_nothing(flow_repo, gh, monkeypatch):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT)
    lock = runs_root(flow_repo.root) / pr_sync_run.LOCK_NAME
    lock.parent.mkdir(parents=True, exist_ok=True)
    with open(lock, "a", encoding="utf-8") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        assert pr_sync_run.pass_running(flow_repo.root)
        code, text = sync_prs(flow_repo)
    assert code == 0 and "another sync-prs pass is running" in text and records(flow_repo) == []


def test_sync_prs_inside_a_run_is_refused(flow_repo, monkeypatch, capsys):
    monkeypatch.setenv("AGENTFLOW_RUN", "x")
    assert main(["-C", str(flow_repo.root), "sync-prs"]) == 2
    assert "refused inside an agentflow run" in capsys.readouterr().err


@pytest.fixture
def notified(monkeypatch):
    seen: list[str] = []
    monkeypatch.setattr("agentflow.hitl.notify", lambda cfg, title, message, run=None: seen.append(message))
    return seen


def only_record(flow_repo):
    (record,) = records(flow_repo)
    return record


def test_success_is_quiet_and_a_stop_notifies(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    notified.clear()
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    sync_prs(flow_repo)
    assert only_record(flow_repo).refresh()["status"] == "done" and notified == []


def test_a_security_path_conflict_is_resolved_by_the_session_and_recorded(flow_repo, gh, monkeypatch, tmp_path, notified):
    """Issue #198: a security-overlay path is the sync session's, like any other; the record keeps the fact."""
    run = finished(flow_repo, gh)
    monkeypatch.setitem(flow_repo.cfg.overlays, "security", {"when_paths": ["fixed.txt"]})
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["status"] == "done" and SYNC1 in [c["step"] for c in flow_repo.calls()]
    assert flow_repo.events(record, "security_path_resolved_by_agent")[0]["paths"] == ["fixed.txt"]


def test_human_paths_conflict_stops_for_a_person(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    flow_repo.cfg.phases["ship"].steps[1].sync.human_paths = ["fixed.txt"]
    notified.clear()
    pushed = origin_head(flow_repo, run)
    hub(monkeypatch, flow_repo, run, CONFLICT)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    code, text = sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["status"] == "waiting_human" and notified
    assert SYNC1 not in [c["step"] for c in flow_repo.calls()] and origin_head(flow_repo, run) == pushed


def test_conflict_without_markers_stops_for_a_person(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT)
    land_on_origin(flow_repo, tmp_path, {"fixed.txt": "\x00\x01 binary\n"}, fetch=False)
    flow_repo.script({SYNC1: [RESOLVE]})
    sync_prs(flow_repo)
    assert only_record(flow_repo).refresh()["status"] == "waiting_human" and notified
    assert SYNC1 not in [c["step"] for c in flow_repo.calls()]


def test_a_remote_refused_push_stops_for_a_person(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    notified.clear()
    pushed = origin_head(flow_repo, run)
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})

    def refused(worktree, branch, **kw):
        raise gitops.PushRejected("git push failed: ! [remote rejected] x -> y (protected branch hook declined)")

    monkeypatch.setattr(sync_lane, "push", refused)
    sync_prs(flow_repo)
    record = only_record(flow_repo)
    log = record.events.read()
    assert record.refresh()["status"] == "waiting_human" and notified
    assert origin_head(flow_repo, run) == pushed
    assert "pr_sync_skipped" not in [e["type"] for e in log] and "pr_synced" not in [e["type"] for e in log]
    calls = len(flow_repo.calls())
    sync_prs(flow_repo)  # the stopped record is not a fresh candidate, so nothing runs a second sync
    assert len(flow_repo.calls()) == calls


def test_branch_moves_before_push_ends_head_moved(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    notified.clear()
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    real = sync_lane.push

    def moved_then_push(worktree, branch, **kw):
        clone = tmp_path / "mover"
        run_git(tmp_path, "clone", "-q", str(flow_repo.origin), str(clone))
        for key, value in (("user.name", "M"), ("user.email", "m@example.com"), ("commit.gpgsign", "false")):
            run_git(clone, "config", key, value)
        run_git(clone, "checkout", "-q", branch)
        (clone / "other.txt").write_text("someone else\n", encoding="utf-8")
        run_git(clone, "add", "-A")
        run_git(clone, "commit", "-q", "-m", "someone pushed")
        run_git(clone, "push", "-q", "origin", branch)
        return real(worktree, branch, **kw)

    monkeypatch.setattr(sync_lane, "push", moved_then_push)
    code, text = sync_prs(flow_repo)
    record = only_record(flow_repo)
    log = record.events.read()
    assert record.refresh()["status"] == "done" and notified == []
    assert [e["reason"] for e in log if e["type"] == "pr_sync_skipped"] == ["head_moved"]
    assert "pr_sync_finished" not in [e["type"] for e in log]


def test_ci_fails_then_fix_then_ci_failed(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    gh.play(FAIL)
    fixes = {f"ship/ci/fix-{n}": [{"write": {f"src/f{n}.py": "x = 1\n"},
                                   "result": {"status": "done", "summary": "fix"}}] for n in (1, 2, 3)}
    flow_repo.script({SYNC1: [RESOLVE], **fixes})
    sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["status"] == "waiting_human" and record.state["waiting"]["kind"] == "ci_failed"
    assert FIX in [c["step"] for c in flow_repo.calls()] and notified
    log = record.events.read()
    pushed = pr_sync.last_pushed(run.events.read(), [log])
    assert pushed == origin_head(flow_repo, run)
    assert [e for e in log if e["type"] == "ci_round"][-1]["sha"] == pushed


def test_still_conflicting_after_sync_rounds_is_blocked(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh, {**KEPT, "ci": {**KEPT["ci"], "sync_rounds": 1}})
    hub(monkeypatch, flow_repo, run, CONFLICT)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["status"] == "waiting_human" and notified
    assert [e["type"] for e in record.events.read()].count("pr_synced") == 1


def test_record_exception_ends_failed_and_frees_lock(flow_repo, gh, monkeypatch):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT)

    def boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(ci_lane.CILane, "watch_ci", boom)
    monkeypatch.setattr(forge_github, "pr_merge_state", lambda *_a, **_k: MergeState(
        "CONFLICTING", "DIRTY", origin_head(flow_repo, run), "t", 42, "OPEN", False, run.state["branch"]))
    with pytest.raises(RuntimeError):
        sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["status"] == "failed"
    assert not pr_sync_run.pass_running(flow_repo.root)
    assert "run_failed" in [e["type"] for e in record.events.read()]
    assert record.state["worktree"] and not Path(record.state["worktree"]).exists()


def push_other(flow_repo, tmp_path, branch: str) -> str:
    """Someone (or the run's auto-merge) pushes one more commit to origin's `branch`; returns its sha."""
    clone = tmp_path / "pusher"
    run_git(tmp_path, "clone", "-q", str(flow_repo.origin), str(clone))
    for key, value in (("user.name", "M"), ("user.email", "m@example.com"), ("commit.gpgsign", "false")):
        run_git(clone, "config", key, value)
    run_git(clone, "checkout", "-q", branch)
    (clone / "pushed.txt").write_text("one more\n", encoding="utf-8")
    run_git(clone, "add", "-A")
    run_git(clone, "commit", "-q", "-m", "one more")
    run_git(clone, "push", "-q", "origin", branch)
    return run_git(clone, "rev-parse", "HEAD").strip()


def end_record(record, *, approved: bool = False) -> None:
    """A person has dealt with a stopped record: optionally approved (resets the count), then cancelled (not rejected)."""
    if approved:
        with record.locked():
            record.emit("hitl_approved", by="test", key=record.refresh()["waiting"]["key"], kind="blocked",
                        summary="go on")
    run_control.cancel(record, "test")


def test_auto_merge_base_moving_run_is_a_candidate(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh, {**KEPT, "ci": {**KEPT["ci"], "sync_rounds": 1}})
    sha = push_other(flow_repo, tmp_path, run.state["branch"])
    with run.locked():  # the merge the run's own auto-merge pushed last: GitHub's head is its sha
        run.emit("auto_merge_synced", key="ship/ci", sha=sha, round=1, reason="behind")
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    code, text = sync_prs(flow_repo)
    assert code == 0 and "head_moved" not in text
    record = only_record(flow_repo)
    log = record.events.read()
    # sync_rounds is 1 and the run's own auto_merge_synced is not a pr_synced: the record still gets its one sync
    assert record.refresh()["status"] == "done" and [e["type"] for e in log].count("pr_synced") == 1
    assert origin_head(flow_repo, run) != sha


def test_fix_push_is_last_pushed_for_next_pass(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh)
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    conflict(flow_repo, tmp_path)
    gh.play(FAIL)
    fixes = {f"ship/ci/fix-{n}": [{"write": {f"src/f{n}.py": "x = 1\n"},
                                   "result": {"status": "done", "summary": "fix"}}] for n in (1, 2, 3)}
    flow_repo.script({SYNC1: [RESOLVE], **fixes})
    sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["waiting"]["kind"] == "ci_failed"
    synced = [e for e in record.events.read() if e["type"] == "pr_synced"][-1]["sha"]
    fixed = origin_head(flow_repo, run)
    assert fixed != synced  # the CI fix pushed on top of the sync
    end_record(record)
    hub(monkeypatch, flow_repo, run, CLEAN)  # GitHub's head is the fix commit
    code, text = sync_prs(flow_repo)
    assert code == 0 and "head_moved" not in text and "mergeable" in text
    assert len(records(flow_repo)) == 1


def test_sync_count_is_carried_across_passes_until_approved(flow_repo, gh, monkeypatch, tmp_path, notified):
    run = finished(flow_repo, gh, {**KEPT, "ci": {**KEPT["ci"], "sync_rounds": 2}})
    hub(monkeypatch, flow_repo, run, CONFLICT)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})

    def synced(record) -> int:
        return [e["type"] for e in record.events.read()].count("pr_synced")

    sync_prs(flow_repo)
    first = only_record(flow_repo)
    assert first.refresh()["status"] == "waiting_human" and synced(first) == 2
    end_record(first)
    sync_prs(flow_repo)  # a second pass: the two failed syncs are still counted
    second = [r for r in records(flow_repo) if r.id != first.id][0]
    assert second.refresh()["status"] == "waiting_human" and synced(second) == 0
    end_record(second, approved=True)  # a person approved: the count starts again
    sync_prs(flow_repo)
    third = [r for r in records(flow_repo) if r.id not in (first.id, second.id)][0]
    assert synced(third) == 2


# ---- a person's way out of a stop: approve, retry, reject ----


def blocked(flow_repo, gh, monkeypatch, tmp_path):
    """A source run and its `pr_sync` record, stopped for a person: one sync round, and GitHub still says conflicting."""
    run = finished(flow_repo, gh, {**KEPT, "ci": {**KEPT["ci"], "sync_rounds": 1}})
    hub(monkeypatch, flow_repo, run, CONFLICT)
    conflict(flow_repo, tmp_path)
    flow_repo.script({SYNC1: [RESOLVE]})
    sync_prs(flow_repo)
    record = only_record(flow_repo)
    assert record.refresh()["status"] == "waiting_human"
    return run, record


def kinds(record) -> list[str]:
    return [e["type"] for e in record.events.read()]


def test_approve_earns_fresh_rounds_and_continues(flow_repo, gh, monkeypatch, tmp_path, notified):
    run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    key = record.state["waiting"]["key"]
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)  # the read on resume, then the read once CI passed on the new head
    land_on_origin(flow_repo, tmp_path, {"fixed.txt": "theirs again\n"}, fetch=False)
    flow_repo.script({"ship/ci/sync-2": [RESOLVE]})  # the round's first session was sync-1; the approved one is the next
    assert main(["approve", record.id, key, "--config", str(flow_repo.cfg.path)]) == 0
    assert record.refresh()["status"] == "done", record.state["waiting"]
    assert kinds(record).count("pr_synced") == 2 # the first round, and the one the approval earned
    assert kinds(record).index("hitl_approved") < kinds(record).index("pr_synced", kinds(record).index("hitl_approved"))
    assert not Path(record.state["worktree"]).exists()


def test_approve_detach_continues_through_pr_sync_run(flow_repo, gh, monkeypatch, tmp_path, notified):
    from agentflow import run_cli

    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    key = record.state["waiting"]["key"]
    called: list[str] = []

    def advance(*_a, **_k):
        raise AssertionError("a pr_sync record is never advanced by the pipeline")

    monkeypatch.setattr(pipeline, "advance", advance)
    monkeypatch.setattr(run_cli, "_preflight", lambda _cfg: None)
    monkeypatch.setattr(pr_sync_run, "resume_record", lambda _cfg, rec, **_k: called.append(rec.id) or "done")
    assert main(["approve", record.id, key, "--no-continue"]) == 0
    assert called == []  # a held approval continues nothing
    assert main(["resume", record.id, "--config", str(flow_repo.cfg.path)]) == 0  # what `--detach` and the dashboard spawn
    assert called == [record.id]


def test_retry_keeps_the_rounds(flow_repo, gh, monkeypatch, tmp_path, notified):
    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    key = record.state["waiting"]["key"]
    assert pr_sync.failed_in_a_row([record.events.read()]) == 1
    assert main(["retry", record.id, key, "--no-continue"]) == 0
    assert "hitl_approved" not in kinds(record) and "step_retry" in kinds(record)
    assert pr_sync.failed_in_a_row([record.events.read()]) == 1  # a retry earns no round
    assert main(["resume", record.id, "--config", str(flow_repo.cfg.path)]) == 0
    assert kinds(record).count("pr_synced") == 1  # still over the limit: stopped again, not synced again
    assert record.refresh()["status"] == "waiting_human"


def test_reject_ends_cancelled_and_next_pass_declines(flow_repo, gh, monkeypatch, tmp_path, notified):
    run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    key = record.state["waiting"]["key"]
    worktree = Path(record.state["worktree"])
    assert worktree.is_dir()
    assert main(["reject", record.id, key, "--note", "leave this one"]) == 0
    assert record.refresh()["status"] == "cancelled" and not worktree.exists()
    ended = [e for e in record.events.read() if e["type"] == "run_cancelled"][-1]
    assert ended["reason"] == "rejected" and ended["note"] == "leave this one"
    assert "phase_rejected" not in kinds(record)  # no refine round
    pushes = spy_pushes(monkeypatch)
    code, text = sync_prs(flow_repo)
    assert code == 0 and len(records(flow_repo)) == 1 and pushes == []
    (row,) = pr_sync_run.last_pass(flow_repo.root)["prs"]
    assert (row["verdict"], row["reason"], row["record"]) == ("skip", "declined", None)
    push_other(flow_repo, tmp_path, run.state["branch"])  # a person pushes: the rejection is over
    hub(monkeypatch, flow_repo, run, CONFLICT)
    sync_prs(flow_repo)
    (row,) = pr_sync_run.last_pass(flow_repo.root)["prs"]
    assert (row["verdict"], row["reason"]) == ("skip", "head_moved") and len(records(flow_repo)) == 1


def test_cancel_drops_the_record_worktree(flow_repo, gh, monkeypatch, tmp_path, notified):
    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    worktree = Path(record.state["worktree"])
    assert worktree.is_dir()
    run_control.cancel(record, "test")
    assert record.refresh()["status"] == "cancelled" and not worktree.exists()


def test_archive_drops_a_record_worktree_left_behind(flow_repo, gh, monkeypatch, tmp_path, notified):
    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    worktree = Path(record.state["worktree"])
    with record.locked():
        record.emit("run_cancelled", by="test", reason="a crash before the tree was dropped")
    assert worktree.is_dir()
    run_control.archive(record, "test")
    assert not worktree.exists()


def test_inbox_names_source_run_and_url(flow_repo, gh, monkeypatch, tmp_path, notified, capsys):
    run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    key = record.state["waiting"]["key"]
    capsys.readouterr()
    assert main(["-C", str(flow_repo.root), "inbox"]) == 0
    out = capsys.readouterr().out
    assert f"{run.id} · {run.state['pr_url']}" in out
    assert f"agentflow approve {record.id} {key}" in out and f"agentflow retry {record.id} {key}" in out
    assert f"agentflow reject {record.id} {key} --note" in out


def test_agents_and_dashboard_label_name_source_run_and_url(flow_repo, gh, monkeypatch, tmp_path, notified):
    run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    assert views._label(record.state, record.id) == f"{run.id} · {run.state['pr_url']}"


def test_status_shows_last_pass(flow_repo, gh, monkeypatch, tmp_path, notified, capsys):
    run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    capsys.readouterr()
    assert main(["-C", str(flow_repo.root), "status"]) == 0
    out = capsys.readouterr().out
    assert "Last sync-prs pass" in out
    assert f"{run.state['pr_url']} sync conflicts -> {record.id} waiting_human" in out


@pytest.mark.parametrize("name", ["retro", "ask"])
def test_retro_and_ask_records_still_refuse_a_way_on(flow_repo, name):
    rec = Run.create(flow_repo.cfg, flow_repo.root, name, {}, engine_pipeline=True)
    rec.emit("phase_started", phase=name)
    hitl.raise_hitl(flow_repo.cfg, rec, "blocked", f"{name}/{name}", "Stopped", [])
    with pytest.raises(hitl.NotWaiting):
        hitl.approve(rec, f"{name}/{name}", by="me")
    with pytest.raises(hitl.NotWaiting):
        hitl.reject(rec,f"{name}/{name}", by="me", note="no")
    assert rec.refresh()["status"] != "cancelled"


def test_resume_never_goes_on_with_a_rejected_record(flow_repo, gh, monkeypatch, tmp_path, notified, capsys):
    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    key = record.state["waiting"]["key"]
    assert main(["reject", record.id, key, "--note", "leave this one"]) == 0
    before = record.events.read()
    capsys.readouterr()
    assert main(["resume", record.id, "--config", str(flow_repo.cfg.path)]) == 1
    assert "cancelled" in capsys.readouterr().out
    assert record.refresh()["status"] == "cancelled" and record.events.read() == before


def test_resume_of_a_waiting_record_needs_an_approval_or_a_retry_first(flow_repo, gh, monkeypatch, tmp_path, notified,
                                                                       capsys):
    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    before = record.events.read()
    capsys.readouterr()
    assert main(["resume", record.id, "--config", str(flow_repo.cfg.path)]) == 1
    assert "approve it or retry it first" in capsys.readouterr().out
    assert record.refresh()["status"] == "waiting_human" and record.events.read() == before


def test_resume_of_a_record_another_runner_holds_is_an_error_line(flow_repo, gh, monkeypatch, tmp_path, notified,
                                                                  capsys):
    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    assert main(["retry", record.id, record.state["waiting"]["key"], "--no-continue"]) == 0
    held = record.lock()
    assert held.acquire()
    try:
        capsys.readouterr()
        assert main(["resume", record.id, "--config", str(flow_repo.cfg.path)]) == 1
        assert "another runner is working on" in capsys.readouterr().out
    finally:
        held.release()


def test_dashboard_reject_of_a_pr_sync_record_goes_on_with_nothing(flow_repo, gh, monkeypatch, tmp_path, notified):
    from agentflow import dashboard

    _run, record = blocked(flow_repo, gh, monkeypatch, tmp_path)
    body, go_on = dashboard._reject(record, {"note": "leave this one"})
    assert body == {} and go_on is False
    assert record.refresh()["status"] == "cancelled"


@pytest.mark.parametrize("blocking", [True, False])
def test_the_pass_lock_passes_its_waiting_choice_to_the_seam(flow_repo, monkeypatch, blocking):
    from agentflow import platform_compat

    asked: list[bool] = []
    released: list[object] = []
    monkeypatch.setattr(platform_compat, "lock", lambda _t, *, blocking=True: asked.append(blocking))
    monkeypatch.setattr(platform_compat, "unlock", released.append)
    with pr_sync_run._pass_lock(flow_repo.root, blocking=blocking) as held:
        assert held is True and released == []
    assert asked == [blocking] and len(released) == 1


def test_a_busy_pass_lock_from_the_seam_means_not_held(flow_repo, monkeypatch):
    from agentflow import platform_compat

    def busy(_target, *, blocking=True):
        raise BlockingIOError

    released: list[object] = []
    monkeypatch.setattr(platform_compat, "lock", busy)
    monkeypatch.setattr(platform_compat, "unlock", released.append)
    assert pr_sync_run.pass_running(flow_repo.root) is True
    assert released == []  # a lock never taken is never released


# ---- a vuln run's pull request: the pass cannot check its fix, so a person resolves its conflicts ----


def ready_run(flow_repo, lane: str, number: int) -> Run:
    """A finished `lane` run whose pull request is ready, made from its events alone."""
    run = Run.create(flow_repo.cfg, flow_repo.root, lane, {"module": "crm"})
    run.emit("pr_opened", url=f"https://github.com/o/r/pull/{number}", sha=PUSHED)
    run.emit("pr_marked_ready")
    run.emit("run_finished")
    return run


def vuln_source(flow_repo) -> Run:
    flow_repo.configure(patch={"ci": {"keep_mergeable": ["vuln", "bug"]}}, edit=add_vuln_lane)
    return ready_run(flow_repo, "vuln", 7)


def vuln_record(flow_repo) -> Run:
    """A `pr_sync` record of a vuln run (an older pass made it), stopped for a person."""
    params = {"source_run": vuln_source(flow_repo).id, "url": URL}
    record = Run.create(flow_repo.cfg, flow_repo.root, PR_SYNC_PIPELINE, params, engine_pipeline=True)
    hitl.raise_hitl(flow_repo.cfg, record, "blocked", "ship/ci", "Stopped", [])
    return record


@pytest.mark.parametrize("dry_run", [True, False])
def test_a_vuln_runs_pr_is_skipped_before_github_is_read(flow_repo, gh, monkeypatch, dry_run):
    run = vuln_source(flow_repo)
    monkeypatch.setattr(forge_github, "pr_merge_state", lambda *_: pytest.fail("GitHub was read"))
    pushes = spy_pushes(monkeypatch)
    code, out = sync_prs(flow_repo, dry_run=dry_run, as_json=True)
    [row] = json.loads(out)["prs"]
    assert (code, row["run"], row["verdict"], row["reason"], row["record"]) == (0, run.id, "skip", "vuln", None)
    assert records(flow_repo) == [] and pushes == [] and "vuln" in pr_sync.SKIP_REASONS


@pytest.mark.parametrize("verb", ["approve", "retry"])
def test_a_record_of_a_vuln_run_is_never_continued(flow_repo, gh, monkeypatch, notified, capsys, verb):
    record = vuln_record(flow_repo)
    monkeypatch.setattr(slots, "acquire", lambda *_: pytest.fail("a slot was taken"))
    pushes = spy_pushes(monkeypatch)
    assert main([verb, record.id, "ship/ci", "--config", str(flow_repo.cfg.path)]) == 1
    out = capsys.readouterr().out
    assert "resolve the conflict by hand" in out and f"agentflow cancel {record.id}" in out and pushes == []


def test_a_refused_vuln_record_does_not_stop_the_pass_for_others(flow_repo, gh, monkeypatch, notified):
    record = vuln_record(flow_repo)
    ready_run(flow_repo, "bug", 8)
    assert main(["approve", record.id, "ship/ci", "--config", str(flow_repo.cfg.path)]) == 1
    assert record.refresh()["status"] == "running"
    monkeypatch.setattr(forge_github, "pr_merge_state", lambda *_: ms())
    code, out = sync_prs(flow_repo, dry_run=True)
    assert code == 0 and "pull/8 skip" in out and "is still running" not in out


def test_validate_warns_when_keep_mergeable_lists_vuln(tmp_cfg):
    def listed(data):
        add_vuln_lane(data)
        data.setdefault("ci", {})["keep_mergeable"] = ["vuln"]

    [warned] = [i for i in issues_for(tmp_cfg, listed) if i.path == "ci.keep_mergeable"]
    assert warned.level == "warning" and "`sync-prs` skips its PRs" in warned.message
    [lacking] = [i for i in issues_for(tmp_cfg, {"ci": {"keep_mergeable": ["vuln"]}}) if i.path == "ci.keep_mergeable"]
    assert "is not a lane" in lacking.message
