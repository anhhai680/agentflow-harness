"""The late review before every push after `finish`'s first: a CI fix, a later merge, and `sync-prs`.

`test_ci.py` sets up the pull request and its checks, `test_pr_sync.py` the pass over finished runs, and
`late_review_kit.py` the step entries.
"""

from __future__ import annotations

from pathlib import Path

import pytest

import test_ci
from agentflow.ci_lane import CILane
from agentflow.conformance import render_section
from agentflow.flow import main
from agentflow.hitl import approve
from agentflow.pipeline import RunOptions, start
from agentflow.sync_lane import SyncLane
from conftest import land_on_origin
from late_review_kit import CI_LATE, LATE, begin_late, finding, late_entries, spent_rounds, verdict
from test_ci import (
    FAIL,
    FIX,
    GOOD_TEST,
    LINK,
    PASS,
    PATIENT,
    PIPE,
    RED,
    change,
    count_pushes,
    go,
    origin_hook,
    position,
)
from test_ci import FIXED as GREEN
from test_ci_evidence_lane import CI, Api
from test_ci_evidence_lane import check as named_check
from test_pr_sync import CLEAN, CONFLICT, KEPT, RESOLVE, hub, records, sync_prs
from test_sync import on_origin, own_work, target_moves

gh = test_ci.gh  # the fixture: a scripted `pr checks`
FIX2, LATE_FIX = "ship/ci/fix-2", "ship/ci/late_fix-1"
CI_SYNC = "ship/ci/sync-1"


@pytest.fixture(autouse=True)
def job_log(monkeypatch):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "boom\n")


@pytest.fixture(autouse=True)
def zero_means_spent(monkeypatch):
    spent_rounds(monkeypatch)


def ship_late(flow, patch=PIPE, acts=None, edit=late_entries):
    """`test_ci.to_ship` with the late review's two entries."""
    flow.configure(patch, autopilot=True, edit=edit)
    flow.script({RED: [GOOD_TEST], "build/fix": [GREEN], **(acts or {})})
    run = start(flow.cfg, flow.root, "bug", {"task": "fix the login"}, RunOptions())
    assert go(flow, run) == "awaiting_approval"
    approve(run, "define", by="me")
    return run


def replay(gh, *entries: dict) -> None:
    """Play `entries` from the first: the fake `gh` keeps its place in a file."""
    gh.play(*entries)
    Path(f"{gh.checks}.cursor").unlink(missing_ok=True)


def origin_head(git, flow, run) -> str:
    return git(flow.origin, "rev-parse", run.state["branch"]).strip()


def head(git, run) -> str:
    return git(Path(run.state["worktree"]), "rev-parse", "HEAD").strip()


def steps(flow) -> list[str]:
    return [c["step"] for c in flow.calls()]


def fix_rounds(flow, run) -> list[dict]:
    return [e for e in flow.events(run, "ci_round") if e["action"] == "fix"]


def approve_late(flow, run, key: str = CI_LATE) -> None:
    assert run.state["waiting"]["key"] == key and run.state["waiting"]["kind"] == "review_unresolved"
    approve(run, key, by="me")


def checks(**buckets: str) -> dict:
    states = {"fail": "FAILURE", "pending": "IN_PROGRESS", "pass": "SUCCESS"}
    return {"checks": [{"name": n, "state": states[b], "bucket": b, "link": LINK} for n, b in buckets.items()]}


HUMAN = {**PIPE, "autonomy": {"finding_rounds": 0, "residual_findings": "human"}}
BAD = verdict(finding("high"))


# --------------------------------------------------------------------------- the `ci` step


def test_a_ci_fix_is_reviewed_before_its_push(flow_repo, gh, git):
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, acts={FIX: [change()], CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    (seen,) = flow_repo.events(run, "late_reviewed")
    assert seen["key"] == CI_LATE and seen["step"] == "ship/ci"
    assert position(run, "late_reviewed") < position(run, "ci_round")
    assert seen["head"] == origin_head(git, flow_repo, run) == fix_rounds(flow_repo, run)[0]["sha"]


def test_several_fix_sessions_get_one_review(flow_repo, gh):
    gh.play(checks(unit="fail", e2e="pending"), checks(unit="fail", e2e="fail"), PASS)
    run = ship_late(flow_repo, PATIENT, acts={FIX: [change()], FIX2: [change("src/b.py")], CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    (seen,) = flow_repo.events(run, "late_reviewed")
    committed = [e["sha"] for e in flow_repo.events(run, "step_committed") if e["key"] in (FIX, FIX2)]
    assert len(committed) == 2 and seen["commits"] == committed
    assert steps(flow_repo).count(CI_LATE) == 1


def test_late_fixes_do_not_use_up_fix_rounds(flow_repo, gh):
    gh.play(FAIL, PASS)
    patch = {**PIPE, "ci": {**PIPE["ci"], "fix_rounds": 1}}
    run = ship_late(flow_repo, patch, acts={
        FIX: [change()], CI_LATE: [BAD, verdict()], LATE_FIX: [change("src/late.py")]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert len(fix_rounds(flow_repo, run)) == 1
    (seen,) = flow_repo.events(run, "late_reviewed")
    assert seen["rounds"] == 1 and len(seen["commits"]) == 2


def test_no_new_fix_session_starts_while_a_pass_is_open(flow_repo, gh):
    gh.play(checks(unit="fail", e2e="pending"))
    run = ship_late(flow_repo, {**HUMAN, "ci": PATIENT["ci"]}, acts={
        FIX: [change()], FIX2: [change("src/b.py")], CI_LATE: [BAD]})
    assert go(flow_repo, run) == "waiting_human"
    approve_late(flow_repo, run)
    flow_repo.script({FIX2: [change("src/b.py")], CI_LATE: [verdict()], "ship/ci/ci_late_review-2": [verdict()]})
    replay(gh, checks(unit="fail", e2e="fail"), PASS)
    assert go(flow_repo, run) == "done", run.state["waiting"]
    first = fix_rounds(flow_repo, run)[0]
    assert first["failed"] == ["unit"]  # `e2e`, failed meanwhile, is the next round's
    assert position(run, "ci_round") < position(run, "ci_handed", session=FIX2)


def test_a_merge_made_by_ci_uses_the_ci_entry(flow_repo, gh, git, tmp_path, monkeypatch):
    gh.play(test_ci.NONE, PASS)
    run = ship_late(flow_repo, acts={CI_SYNC: [RESOLVE], CI_LATE: [verdict()]})
    conflicting_once(flow_repo, run, git, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "done", run.state["waiting"]
    (seen,) = flow_repo.events(run, "late_reviewed")
    assert seen["key"] == CI_LATE
    assert position(run, "late_reviewed") < position(run, "sync_pushed")
    assert seen["head"] == origin_head(git, flow_repo, run)


def conflicting_once(flow, run, git, tmp_path, monkeypatch, path: str = "fixed.txt") -> None:
    """The `ci` watch finds the pull request conflicting once: the target changed `path`, and the branch `fixed.txt`."""
    looks = iter([True])

    def mergeable(self, url):
        if not flow.events(run, "ci_watching") or next(looks, None) is None:
            return "MERGEABLE"
        land_on_origin(flow, tmp_path, {path: "theirs\n"})
        return "CONFLICTING"

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)


def test_a_stop_before_the_push_pushes_nothing(flow_repo, gh, git):
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, HUMAN, acts={FIX: [change()], CI_LATE: [BAD]})
    pushes = count_pushes(flow_repo, run)
    assert go(flow_repo, run) == "waiting_human"
    assert len(pushes.read_text().splitlines()) == 1 and not fix_rounds(flow_repo, run)  # `finish`'s alone
    approve_late(flow_repo, run)
    flow_repo.script({CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert len(pushes.read_text().splitlines()) == 2
    assert origin_head(git, flow_repo, run) == head(git, run)


def test_an_unpushed_merge_goes_first_on_resume(flow_repo, gh, git, tmp_path, monkeypatch):
    gh.play(test_ci.NONE, PASS)
    run = ship_late(flow_repo, HUMAN, acts={CI_SYNC: [RESOLVE], CI_LATE: [BAD]})
    conflicting_once(flow_repo, run, git, tmp_path, monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    (merge,) = [e for e in flow_repo.events(run, "base_synced") if e["key"] == "ship/ci"]
    assert origin_head(git, flow_repo, run) != merge["sha"]
    approve_late(flow_repo, run)
    flow_repo.script({CI_LATE: [verdict()]})
    before = len([c for c in gh.calls() if c[:2] == ["pr", "checks"]])
    origin_hook(flow_repo, "post-receive", f"wc -l < '{gh.path}' >> '{tmp_path / 'at_push'}'")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    at_push = int((tmp_path / "at_push").read_text().split()[0])
    assert len([c for c in gh.calls()[:at_push] if c[:2] == ["pr", "checks"]]) == before
    assert origin_head(git, flow_repo, run) == merge["sha"]
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "unpushed"


def test_a_failed_push_is_retried_without_a_second_review(flow_repo, gh, git):
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, acts={FIX: [change()], CI_LATE: [verdict()]})
    # the second push, the CI fix's, is refused
    origin_hook(flow_repo, "pre-receive", "echo >> pushes.seen; test $(wc -l < pushes.seen) -ne 2")
    assert go(flow_repo, run) == "waiting_human"
    assert run.state["waiting"]["kind"] == "blocked" and "push" in run.state["waiting"]["summary"]
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert steps(flow_repo).count(CI_LATE) == 1 and len(flow_repo.events(run, "late_reviewed")) == 1
    assert origin_head(git, flow_repo, run) == head(git, run)


def refuse_updates(flow, run) -> None:
    """`origin` takes the run's branch when it is new and refuses every later push of it, until `accept_updates`."""
    ref = f"refs/heads/{run.state['branch']}"
    origin_hook(flow, "update", f'case "$1 $2" in "{ref} 0000000"*) exit 0;; "{ref} "*) exit 1;; esac')


def accept_updates(flow) -> None:
    (flow.origin / "hooks" / "update").unlink()


def refused_clean_merge(flow, git, run, key: str) -> dict:
    """The run stopped at `key` on the refused push of a merge no agent edited: no review is owed. Its event."""
    waiting = run.state["waiting"]
    assert (waiting["key"], waiting["kind"]) == (key, "blocked") and "after syncing it" in waiting["summary"]
    merge = flow.events(run, "base_synced")[-1]
    assert merge["key"] == key and merge["agent_edited"] is False
    assert not flow.events(run, "late_reviewed") and not flow.events(run, "sync_pushed")
    assert origin_head(git, flow, run) != merge["sha"] == head(git, run)
    return merge


def test_a_refused_push_of_a_clean_merge_goes_first_on_resume(flow_repo, gh, git, tmp_path, monkeypatch):
    """The old head's checks pass: read before the push, they would mark the pull request ready without the merge."""
    gh.play(test_ci.NONE, PASS)
    run = ship_late(flow_repo)
    conflicting_once(flow_repo, run, git, tmp_path, monkeypatch, "upstream.txt")
    refuse_updates(flow_repo, run)
    assert go(flow_repo, run) == "waiting_human"
    merge = refused_clean_merge(flow_repo, git, run, "ship/ci")
    before = len([c for c in gh.calls() if c[:2] == ["pr", "checks"]])
    accept_updates(flow_repo)
    origin_hook(flow_repo, "post-receive", f"wc -l < '{gh.path}' >> '{tmp_path / 'at_push'}'")
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert origin_head(git, flow_repo, run) == merge["sha"]
    at_push = int((tmp_path / "at_push").read_text().split()[0])
    assert len([c for c in gh.calls()[:at_push] if c[:2] == ["pr", "checks"]]) == before
    assert flow_repo.events(run, "ci_synced")[-1]["reason"] == "unpushed"
    assert not flow_repo.events(run, "late_reviewed")


def no_sync(data: dict) -> None:
    late_entries(data)
    next(s for s in data["phases"]["ship"]["steps"] if s.get("type") == "finish").pop("sync")


def test_a_pack_with_no_sync_still_pushes_what_a_stop_left(flow_repo, gh, git):
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, acts={FIX: [change()], CI_LATE: [verdict()]}, edit=no_sync)
    origin_hook(flow_repo, "pre-receive", "echo >> pushes.seen; test $(wc -l < pushes.seen) -ne 2")
    assert go(flow_repo, run) == "waiting_human"
    approve(run, "ship/ci", by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert origin_head(git, flow_repo, run) == head(git, run)
    assert steps(flow_repo).count(CI_LATE) == 1 and not flow_repo.events(run, "base_synced")
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "unpushed"


# --------------------------------------------------------------------------- the audit before the ready mark


def no_entries(data: dict) -> None:
    """The `ship` steps with no `review:` entry, whatever the defaults carry."""
    for step in data["phases"]["ship"]["steps"]:
        step.pop("review", None)


def body_shows(run, check: dict) -> None:
    assert "\n".join(render_section(check, run.id)) in (run.dir / "pr.md").read_text(encoding="utf-8")


def reviewed(check: dict) -> str:
    return next(o["status"] for o in check["obligations"] if o["id"] == "reviewed")


def test_a_ci_fix_is_audited_again_before_ready(flow_repo, gh):
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, acts={FIX: [change()], CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    _, again = flow_repo.events(run, "conformance_checked")
    assert position(run, "ci_round") < position(run, "conformance_checked", seq=again["seq"])
    assert position(run, "conformance_checked", seq=again["seq"]) < position(run, "pr_marked_ready")
    body_shows(run, again)


def test_the_audit_is_not_repeated_after_ci_evidence(flow_repo, gh, tmp_path, monkeypatch):
    Api(tmp_path, monkeypatch).runs(named_check())
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, CI, acts={FIX: [change()], CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    fixed = position(run, "ci_round")
    after = [e for e in flow_repo.events(run, "conformance_checked")
             if position(run, "conformance_checked", seq=e["seq"]) > fixed]
    assert len(after) == 1 and flow_repo.events(run, "ci_evidence")


def test_an_audit_a_stop_left_out_still_reads_the_ci_evidence(flow_repo, gh, tmp_path, monkeypatch):
    Api(tmp_path, monkeypatch).runs(named_check())
    gh.play(FAIL, PASS)
    real, asked = CILane._recheck, []

    def lost_once(self, key, ci_sha):  # the first audit after the evidence never happens
        asked.append(ci_sha)
        if len(asked) > 1:
            real(self, key, ci_sha)

    monkeypatch.setattr(CILane, "_recheck", lost_once)
    run = ship_late(flow_repo, CI, acts={FIX: [change()], CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    sha = fix_rounds(flow_repo, run)[0]["sha"]
    assert asked == [sha, sha]


def test_a_missing_review_never_stops_ci(flow_repo, gh):
    gh.play(FAIL, PASS)
    run = ship_late(flow_repo, {**PIPE, "policy": {"enforce": "block"}}, acts={FIX: [change()]}, edit=no_entries)
    assert go(flow_repo, run) == "done", run.state["waiting"]
    check = flow_repo.events(run, "conformance_checked")[-1]
    assert check["enforce"] == "block" and not check["passed"] and reviewed(check) == "missing"
    assert flow_repo.events(run, "pr_marked_ready")
    body_shows(run, check)


@pytest.mark.usefixtures("eligible_rates")  # a lane that lists `ci.auto_merge` needs its revert rate
@pytest.mark.parametrize("case, reason", [("no_entry", "conformance"), ("clean", None), ("approved", "human_override")])
def test_auto_merge_leaves_an_unreviewed_ci_fix(flow_repo, gh, case, reason):
    gh.play(FAIL, PASS)
    patch = {**(HUMAN if case == "approved" else PIPE), "ci": {**PIPE["ci"], "auto_merge": ["bug"]}}
    acts = {FIX: [change()], CI_LATE: [BAD if case == "approved" else verdict()]}
    run = ship_late(flow_repo, patch, acts=acts, edit=no_entries if case == "no_entry" else late_entries)
    if case == "approved":
        assert go(flow_repo, run) == "waiting_human"
        approve_late(flow_repo, run)
        flow_repo.script({CI_LATE: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert [e["reason"] for e in flow_repo.events(run, "auto_merge_skipped")] == ([reason] if reason else [])
    assert gh.did("pr", "merge") is (reason is None)


# --------------------------------------------------------------------------- `finish`, with the pull request open


def merged_after_opening(flow, git, monkeypatch, patch=None):
    """A `finish` whose first merge is clean but gate-fixed, and whose pull request GitHub then calls conflicting."""
    gate = {"run": "test ! -f upstream.txt || test -f fixed.txt"}
    run = begin_late(flow, {"gates": {"ok": gate}, **(patch or {})})
    own_work(flow, run, {"mine.txt": "mine\n"})
    target_moves(flow, git, {"upstream.txt": "theirs\n"})
    verdicts = iter(["CONFLICTING"])

    def mergeable(self, url):
        verdict_ = next(verdicts, "MERGEABLE")
        if verdict_ == "CONFLICTING":
            target_moves(flow, git, {"mine.txt": "theirs\n"})
        return verdict_

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)
    return run


FIXED = {"write": {"fixed.txt": "x\n"}, "result": {"status": "done", "summary": "fixed it"}}
SYNC1, SYNC2 = "ship/finish/sync-1", "ship/finish/sync-2"
MINE = {"write": {"mine.txt": "both\n"}, "result": {"status": "done", "summary": "resolved"}}
LATE2 = "ship/finish/late_review-2"


def test_confirm_mergeable_reviews_its_merge(flow_repo, gh, git, monkeypatch):
    run = merged_after_opening(flow_repo, git, monkeypatch)
    flow_repo.script({SYNC1: [FIXED], LATE: [verdict()], SYNC2: [MINE], LATE2: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    first, again = flow_repo.events(run, "late_reviewed")
    assert (first["key"], again["key"]) == (LATE, LATE2)
    merge = flow_repo.events(run, "base_synced")[-1]
    assert again["commits"] == [merge["sha"]]
    assert position(run, "late_reviewed", key=LATE2) < position(run, "sync_pushed")
    assert on_origin(git, flow_repo, run, "mine.txt") == "both\n"


def test_a_stopped_merge_after_the_pull_request_opened_is_pushed_on_resume(flow_repo, gh, git, monkeypatch):
    run = merged_after_opening(flow_repo, git, monkeypatch, {"autonomy": HUMAN["autonomy"]})
    flow_repo.script({SYNC1: [FIXED], LATE: [verdict()], SYNC2: [MINE], LATE2: [BAD]})
    assert go(flow_repo, run) == "waiting_human"
    merge = flow_repo.events(run, "base_synced")[-1]
    assert flow_repo.events(run, "pr_opened") and origin_head(git, flow_repo, run) != merge["sha"]
    approve_late(flow_repo, run, LATE2)
    flow_repo.script({LATE2: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert origin_head(git, flow_repo, run) == merge["sha"]
    assert len(flow_repo.events(run, "base_synced")) == 2


def test_a_refused_push_of_a_clean_merge_is_sent_by_finish_on_resume(flow_repo, gh, git, monkeypatch):
    run = begin_late(flow_repo)
    own_work(flow_repo, run, {"mine.txt": "mine\n"})
    verdicts = iter(["CONFLICTING"])

    def mergeable(self, url):
        verdict_ = next(verdicts, "MERGEABLE")
        if verdict_ == "CONFLICTING":
            target_moves(flow_repo, git, {"upstream.txt": "theirs\n"})
        return verdict_

    monkeypatch.setattr(SyncLane, "_mergeable", mergeable)
    refuse_updates(flow_repo, run)
    assert go(flow_repo, run) == "waiting_human"
    merge = refused_clean_merge(flow_repo, git, run, "ship/finish")
    assert flow_repo.events(run, "pr_opened")
    accept_updates(flow_repo)
    approve(run, "ship/finish", by="me")
    assert go(flow_repo, run) == "done", run.state["waiting"]
    assert origin_head(git, flow_repo, run) == merge["sha"]
    assert not flow_repo.events(run, "late_reviewed")


def test_an_open_pass_ends_before_the_target_is_pulled_again(flow_repo, gh, git, monkeypatch):
    """What a person left is in a file the target then changes: a pull before the pass commits it would be refused."""
    run = merged_after_opening(flow_repo, git, monkeypatch, {"autonomy": HUMAN["autonomy"]})
    sync3, late3 = "ship/finish/sync-3", "ship/finish/late_review-3"
    flow_repo.script({SYNC1: [FIXED], LATE: [verdict()], SYNC2: [MINE], LATE2: [BAD]})
    assert go(flow_repo, run) == "waiting_human"
    (Path(run.state["worktree"]) / "mine.txt").write_text("a person's fix\n", encoding="utf-8")
    target_moves(flow_repo, git, {"mine.txt": "theirs again\n"})
    approve_late(flow_repo, run, LATE2)
    merged = {"write": {"mine.txt": "all\n"}, "result": {"status": "done", "summary": "resolved"}}
    flow_repo.script({LATE2: [verdict()], sync3: [merged], late3: [verdict()]})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    (left,) = [e for e in flow_repo.events(run, "step_committed") if e["key"] == f"{LATE2}/left"]
    merge = flow_repo.events(run, "base_synced")[-1]
    assert left["seq"] < merge["seq"]
    git(Path(run.state["worktree"]), "merge-base", "--is-ancestor", left["sha"], merge["sha"])
    assert origin_head(git, flow_repo, run) == merge["sha"] == head(git, run)


# --------------------------------------------------------------------------- `sync-prs`


def synced_record(flow_repo, gh, monkeypatch, tmp_path, acts, patch=None):
    """A `sync-prs` pass over a finished run whose pull request conflicts."""
    gh.play(PASS)
    run = ship_late(flow_repo, {**KEPT, **(patch or {})})
    assert go(flow_repo, run) == "done", run.state["waiting"]
    hub(monkeypatch, flow_repo, run, CONFLICT, CONFLICT, CLEAN)
    land_on_origin(flow_repo, tmp_path, {"fixed.txt": "theirs\n"}, fetch=False)
    flow_repo.script({CI_SYNC: [RESOLVE], **acts})
    code, text = sync_prs(flow_repo)
    assert code == 0, text
    (record,) = records(flow_repo)
    record.refresh()
    return run, record


def test_a_sync_record_reviews_before_its_push(flow_repo, gh, git, monkeypatch, tmp_path):
    run, record = synced_record(flow_repo, gh, monkeypatch, tmp_path, {CI_LATE: [verdict()]})
    assert record.state["status"] == "done", record.state["waiting"]
    (seen,) = flow_repo.events(record, "late_reviewed")
    assert seen["key"] == CI_LATE and not flow_repo.events(run, "late_reviewed")
    assert position(record, "late_reviewed") < position(record, "sync_pushed")
    assert seen["head"] == origin_head(git, flow_repo, run)


def test_any_leftover_stops_there(flow_repo, gh, git, monkeypatch, tmp_path):
    run, record = synced_record(
        flow_repo, gh, monkeypatch, tmp_path, {CI_LATE: [verdict(finding("medium"))]},
        {"autonomy": {"finding_rounds": 0, "residual_findings": "issue"}})
    assert record.state["status"] == "waiting_human"
    assert record.state["waiting"]["kind"] == "review_unresolved" and record.state["waiting"]["key"] == CI_LATE
    assert not flow_repo.events(record, "findings_queued") and not gh.did("issue", "create")
    assert not flow_repo.events(record, "sync_pushed") and not flow_repo.events(record, "late_reviewed")
    (merge,) = flow_repo.events(record, "base_synced")
    assert origin_head(git, flow_repo, run) != merge["sha"]
    text = Path(flow_repo.events(record, "hitl_raised")[-1]["inbox"]).read_text(encoding="utf-8")
    assert "comment on the pull request" in text and "ends this record" in text
    assert "refine round" not in text and "earns fresh sync rounds" not in text


def comments(gh) -> list[list[str]]:
    return [c for c in gh.calls() if c[:2] == ["pr", "comment"]]


def stopped_record(flow_repo, gh, monkeypatch, tmp_path):
    """A `sync-prs` record stopped on its late review, with GitHub still seeing the conflict."""
    run, record = synced_record(flow_repo, gh, monkeypatch, tmp_path, {CI_LATE: [BAD]},
                                {"autonomy": HUMAN["autonomy"]})
    assert record.state["waiting"]["key"] == CI_LATE
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)  # nothing was pushed
    return run, record


def approve_record(flow_repo, record) -> None:
    assert main(["approve", record.id, CI_LATE, "--config", str(flow_repo.cfg.path)]) == 0
    record.refresh()


def test_findings_that_cannot_be_listed_are_not_pushed(flow_repo, gh, git, monkeypatch, tmp_path):
    run, record = stopped_record(flow_repo, gh, monkeypatch, tmp_path)
    (merge,) = flow_repo.events(record, "base_synced")
    flow_repo.script({CI_LATE: [BAD]})
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "pr comment")
    approve_record(flow_repo, record)
    assert record.state["status"] == "waiting_human"
    assert record.state["waiting"]["kind"] == "blocked" and record.state["waiting"]["key"] == CI_LATE
    assert not flow_repo.events(record, "sync_pushed") and not flow_repo.events(record, "late_reviewed")
    assert origin_head(git, flow_repo, run) != merge["sha"]
    looks = len(flow_repo.events(record, "review_result"))
    monkeypatch.delenv("FAKE_GH_FAIL_ON")
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)
    pushes = count_pushes(flow_repo, record)
    approve_record(flow_repo, record)
    assert record.state["status"] == "done", record.state["waiting"]
    assert len(flow_repo.events(record, "review_result")) == looks
    assert len(pushes.read_text().splitlines()) == 1
    assert origin_head(git, flow_repo, run) == merge["sha"]


def test_a_clean_last_look_makes_no_comment(flow_repo, gh, git, monkeypatch, tmp_path):
    run, record = stopped_record(flow_repo, gh, monkeypatch, tmp_path)
    flow_repo.script({CI_LATE: [verdict()]})
    approve_record(flow_repo, record)
    assert record.state["status"] == "done", record.state["waiting"]
    assert not comments(gh)


def test_after_approve_the_next_pass_goes_on_from_the_review(flow_repo, gh, git, monkeypatch, tmp_path):
    run, record = synced_record(flow_repo, gh, monkeypatch, tmp_path, {CI_LATE: [BAD]},
                                {"autonomy": HUMAN["autonomy"]})
    assert record.state["waiting"]["key"] == CI_LATE
    (merge,) = flow_repo.events(record, "base_synced")
    pushes = count_pushes(flow_repo, record)
    hub(monkeypatch, flow_repo, run, CONFLICT, CLEAN)  # GitHub still sees the conflict: nothing was pushed
    flow_repo.script({CI_LATE: [BAD]})  # the last look still finds it
    edits = sum(c[:2] == ["pr", "edit"] for c in gh.calls())
    assert main(["approve", record.id, CI_LATE, "--config", str(flow_repo.cfg.path)]) == 0
    record.refresh()
    assert record.state["status"] == "done", record.state["waiting"]
    assert not [s for s in steps(flow_repo) if "late_fix" in s]
    assert sum(c[:2] == ["pr", "edit"] for c in gh.calls()) == edits
    (posted,) = comments(gh)
    assert posted[2] == record.state["params"]["url"]
    assert "one side's change was lost" in posted[3] and merge["sha"] in posted[3]
    assert flow_repo.events(record, "late_reviewed")[-1]["outcome"] == "approved"
    assert len(flow_repo.events(record, "base_synced")) == 1
    assert len(pushes.read_text().splitlines()) == 1
    assert origin_head(git, flow_repo, run) == merge["sha"]
    assert not flow_repo.events(record, "conformance_checked")
