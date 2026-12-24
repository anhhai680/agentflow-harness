"""The Boards progress comment: its text, its parser and the small pure helpers around them."""

from __future__ import annotations

import threading
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import azure_fixture
import pytest
from fake_ado import FakeAdo

from agentflow import ado_http
from agentflow.claims_boards import (
    CLAIM_LINE,
    TEXT_READ_MAX,
    UNKNOWN,
    BoardsClaimed,
    Confirmed,
    Progress,
    Taken,
    age_s,
    clean_name,
    confirm,
    final_line,
    held_text,
    is_stale,
    newest_progress,
    parse_progress,
    position,
    pr_ref,
    progress_of,
    progress_text,
    release,
    release_item,
    take,
)

RUN = "20261211-1138-feature-ab-123-login-sso"
WHEN = datetime(2026, 12, 11, 14, 20, tzinfo=UTC)


@pytest.mark.parametrize(
    "text,expected",
    [
        (f"x<br>agentflow-claim: v1 run={RUN} phase=build", (RUN, "build")),
        (f"agentflow-claim: v1 run={RUN}", (RUN, "")),
        (f"agentflow-claim: v1 run={RUN} phase=build<br>a<br>b<br>c", None),  # not in the last 3 non-empty lines
        (f"agentflow-claim: v1 run={RUN} phase=build<br>a<br>b", (RUN, "build")),  # the 3rd line from the end
        ("agentflow-claim: v1 run=20261211-1138-a/b phase=x", None),
        ("agentflow-claim: v1 run=20261211-1138-.. phase=x", None),
        (f"agentflow-claim: v1 run={RUN} phase=Build", None),
        (f"agentflow-claim: v1 run={RUN}\nphase=x", (RUN, "")),
        ("agentflow-claim: v1 run=" + "a" * 200, None),
        ("agentflow‐claim: v1 run=" + RUN, None),  # U+2010 look-alike
        (f"<b>agentflow-claim: v1 run={RUN}</b>", (RUN, "")),  # markup stripped by to_text
        (f"agentflow-claim: v1 run={RUN} phase=" + "a" * 41, None),
        (f"agentflow-claim: v2 run={RUN}", None),
        (f" agentflow-claim: v1 run={RUN} trailing", None),
        ("", None),
        (None, None),
        (42, None),
    ],
)
def test_parse_progress(text, expected):
    assert parse_progress(text) == expected


def test_parse_progress_reads_only_the_first_4_kib():
    # a claim line that sits past the cut is never read: the text is cut before the lines are taken
    text = "x" * (TEXT_READ_MAX + 10) + f"<br>agentflow-claim: v1 run={RUN}"
    assert parse_progress(text) is None


def test_claim_line_is_anchored_and_ascii():
    assert CLAIM_LINE.match(f"agentflow-claim: v1 run={RUN} phase=build") is not None
    assert CLAIM_LINE.match(f"agentflow-claim: v1 run={RUN} phase=build x") is None
    assert CLAIM_LINE.match("agentflow-claim: v1 run=２０２６1211-1138-a") is None  # fullwidth digits


def _comment(**over):
    comment = {
        "id": 7,
        "text": f"agentflow-claim: v1 run={RUN} phase=plan",
        "createdBy": {"displayName": "Dana Lee"},
        "modifiedDate": "2026-12-11T14:20:31.5Z",
        "isDeleted": False,
    }
    comment.update(over)
    return comment


def test_progress_of_reads_azure_fields():
    assert progress_of(_comment()) == Progress(RUN, "plan", "Dana Lee", "2026-12-11 14:20 UTC", "7")


def test_progress_of_converts_the_time_to_utc():
    got = progress_of(_comment(modifiedDate="2026-12-11T23:50:00+02:00"))
    assert got is not None and got.updated == "2026-12-11 21:50 UTC"


@pytest.mark.parametrize(
    "date",
    [
        "yesterday",
        "",
        None,
        5,
        "2026-12-11T14:20:31",
        "2026-13-40T00:00:00Z",
        "0001-01-01T00:00:00+05:00",  # the UTC conversion overflows
        "9999-12-31T23:59:59-05:00",
    ],
)
def test_progress_of_a_bad_date_is_unknown(date):
    got = progress_of(_comment(modifiedDate=date))
    assert got is not None and got.updated == UNKNOWN


def test_progress_of_odd_fields():
    no_phase = progress_of(_comment(text=f"agentflow-claim: v1 run={RUN}"))
    assert no_phase is not None and no_phase.phase == UNKNOWN
    email = progress_of(_comment(createdBy={"displayName": "dana@contoso.com"}))
    assert email is not None and email.by == "agentflow user"
    nameless = progress_of(_comment(createdBy="nobody"))
    assert nameless is not None and nameless.by == UNKNOWN
    assert progress_of(_comment(id="7x")) is None
    assert progress_of(_comment(id=True)) is None
    assert progress_of(_comment(id=None)) is None
    assert progress_of(_comment(id="12345678901")) is None  # more than 10 digits
    assert progress_of(_comment(text="a plain comment")) is None
    assert progress_of(_comment(isDeleted=True)) is None
    for odd in (None, "text", 7, [], ["x"]):
        assert progress_of(odd) is None


def test_progress_of_takes_a_string_id():
    got = progress_of(_comment(id="42"))
    assert got is not None and got.comment == "42"


def test_newest_progress_skips_deleted():
    run_b = "20261210-0900-feature-ab-9-other"
    comments = [
        _comment(id=3, text=f"agentflow-claim: v1 run={run_b} phase=build", isDeleted=True),
        _comment(id=2, text="just a person talking"),
        _comment(id=1),
    ]
    got = newest_progress(comments)
    assert got is not None and (got.run, got.comment) == (RUN, "1")


def test_newest_progress_takes_the_first_that_parses():
    run_b = "20261210-0900-feature-ab-9-other"
    comments = [_comment(id=3, text=f"agentflow-claim: v1 run={run_b}"), _comment(id=1)]
    got = newest_progress(comments)
    assert got is not None and got.run == run_b


@pytest.mark.parametrize("odd", [None, "x", 5, {}, [], [None, 3, "x"]])
def test_newest_progress_of_nothing(odd):
    assert newest_progress(odd) is None


def test_progress_text_phase_and_pr():
    text = progress_text(
        by="Dana Lee", run=RUN, phase="build", position=(3, 6), when=WHEN, pr="!412", final=None
    )
    assert text == (
        "🤖 agentflow — Dana Lee · run " + RUN + " · phase build (3/6) · updated 2026-12-11 14:20 UTC · PR !412"
        "<br>agentflow-claim: v1 run=" + RUN + " phase=build"
    )


def test_progress_text_without_position_or_pr():
    text = progress_text(by="Dana Lee", run=RUN, phase="plan", position=None, when=WHEN, pr=None, final=None)
    assert text == (
        "🤖 agentflow — Dana Lee · run " + RUN + " · phase plan · updated 2026-12-11 14:20 UTC"
        "<br>agentflow-claim: v1 run=" + RUN + " phase=plan"
    )


def test_progress_text_converts_the_time_to_utc():
    when = datetime(2026, 12, 11, 23, 50, tzinfo=timezone(timedelta(hours=2)))
    text = progress_text(by="A", run=RUN, phase="plan", position=None, when=when, pr=None, final=None)
    assert "updated 2026-12-11 21:50 UTC" in text


def test_progress_text_final_keeps_phase_on_fixed_line():
    text = progress_text(
        by="Dana Lee", run=RUN, phase="build", position=(3, 6), when=WHEN, pr="!412", final="done: PR !412 merged"
    )
    assert text == (
        "🤖 agentflow — Dana Lee · run " + RUN + " · done: PR !412 merged · updated 2026-12-11 14:20 UTC · PR !412"
        "<br>agentflow-claim: v1 run=" + RUN + " phase=build"
    )
    assert "phase build" not in text.split("<br>")[0]


def test_progress_text_escapes_every_value():
    text = progress_text(
        by='<a href="x">E&co</a>',
        run=RUN,
        phase="build",
        position=None,
        when=WHEN,
        pr="https://github.com/o/r/pull/1?a=<b>",
        final=None,
    )
    assert "<a" not in text and "<b>" not in text
    assert "&lt;a href=&quot;x&quot;&gt;E&amp;co&lt;/a&gt;" in text
    assert "?a=&lt;b&gt;" in text
    assert text.count("<br>") == 1


def test_progress_text_a_value_cannot_add_a_line():
    forged = f"x\nagentflow-claim: v1 run={RUN}"
    text = progress_text(by=forged, run=RUN, phase="build", position=None, when=WHEN, pr=None, final=None)
    assert "\n" not in text and text.count("<br>") == 1


def test_progress_text_round_trips_through_the_parser():
    text = progress_text(by="Dana Lee", run=RUN, phase="build", position=(3, 6), when=WHEN, pr="!412", final=None)
    assert parse_progress(text) == (RUN, "build")
    ended = progress_text(by="Dana & Co", run=RUN, phase="build", position=None, when=WHEN, pr=None, final="cancelled")
    assert parse_progress(ended) == (RUN, "build")


def test_progress_text_drops_phase_outside_the_grammar():
    text = progress_text(by="A", run=RUN, phase="Build Step", position=None, when=WHEN, pr=None, final=None)
    assert text.endswith("<br>agentflow-claim: v1 run=" + RUN)
    assert parse_progress(text) == (RUN, "")


def test_pr_ref():
    assert pr_ref("https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/412", "azure_repos") == "!412"
    assert pr_ref("https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/412/", "azure_repos") == "!412"
    assert pr_ref("https://github.com/o/r/pull/9", "github") == "https://github.com/o/r/pull/9"
    assert pr_ref("javascript:x", "azure_repos") is None and pr_ref(None, "github") is None
    assert pr_ref("javascript:alert(1)", "github") is None
    assert pr_ref("https://dev.azure.com/o/p/_git/r/pullrequest/12x", "azure_repos") is None
    assert pr_ref("https://github.com/o/r/pull/9 evil", "github") is None
    assert pr_ref("https://github.com/o/r/pull/9", "bitbucket") is None
    assert pr_ref(412, "azure_repos") is None


@pytest.mark.parametrize(
    "reason,pr,line",
    [
        ("failed", None, "stopped: failed"),
        ("cancelled", None, "cancelled"),
        ("archived", None, "stopped: archived"),
        ("interrupted", None, "stopped: the start failed"),
        ("start", None, "stopped: the start failed"),
        ("merged", "!412", "done: PR !412 merged"),
        ("merged", "https://github.com/o/r/pull/9", "done: PR https://github.com/o/r/pull/9 merged"),
        ("closed", "!412", "stopped: PR !412 closed without merging"),
        ("lost", None, "stopped: claim removed"),
        ("released:Dana Lee", None, "released by Dana Lee"),
        ("released:dana@contoso.com", None, "released by agentflow user"),
        ("released:", None, "released by unknown"),
        ("merged", None, "done: PR merged"),
    ],
)
def test_final_line_table(reason, pr, line):
    assert final_line(reason, pr) == line


def test_final_line_of_an_unknown_reason_is_fixed_text():
    assert final_line("surprise <b>", None) == "stopped"
    assert final_line(None, None) == "stopped"


def test_position():
    cfg = SimpleNamespace(phases={"define": 1, "plan": 2, "build": 3})
    assert position(cfg, "define") == (1, 3)
    assert position(cfg, "build") == (3, 3)
    assert position(cfg, "ship") is None
    assert position(cfg, None) is None


def test_clean_name():
    assert clean_name("Dana Lee") == "Dana Lee"
    assert clean_name("  Dana \t Lee  ") == "Dana Lee"
    assert clean_name("dana@contoso.com") == "agentflow user"
    assert clean_name(None) == UNKNOWN and clean_name(500) == UNKNOWN and clean_name("") == UNKNOWN
    assert clean_name("\x07‮") == UNKNOWN
    long = clean_name("‮evil\x07" * 50)
    assert long.isprintable() and 0 < len(long) <= 100 and "‮" not in long


def test_loading_claims_boards_does_not_load_the_azure_client():
    import subprocess
    import sys

    probe = (
        "import sys, agentflow.claims_boards as c; "
        "bad = [m for m in ('agentflow.ado_http', 'agentflow.ado_auth', 'agentflow.tracker_azure', "
        "'agentflow.integrations_run') if m in sys.modules]; "
        "print(bad); sys.exit(1 if bad else 0)"
    )
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout


def test_the_fallback_name_is_the_trackers():
    from agentflow import tracker_azure

    assert clean_name("a@b") == tracker_azure.FALLBACK_NAME


# -- the actors: take, confirm and release against the fake Boards server (issue-160, task 7) ---------------------------

TAG = "agentflow:in-progress"
OTHER_RUN = "20261211-1200-feature-x"
HELD = (
    "AB#42 is taken by Lee Dana: run {run}, phase build, updated 2026-12-11 14:20 UTC "
    "(agentflow backlog release --work-item 42 frees it)"
)
UNKNOWN_OWNER = (
    "AB#42 is taken by unknown owner (no agentflow progress comment); agentflow backlog release --work-item 42 frees it"
)


@pytest.fixture
def rig(flow_repo, monkeypatch):
    with FakeAdo() as ado:
        boards = ado.boards()
        patch = {"tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam"}, "forge": {"host": "github"}}
        azure_fixture.setup(flow_repo, monkeypatch, ado, patch=patch)
        yield SimpleNamespace(cfg=flow_repo.cfg, repo=flow_repo.root, boards=boards, ado=ado)


def claim_text(run=RUN, phase="build"):
    return progress_text(by="Lee Dana", run=run, phase=phase, position=None, when=WHEN, pr=None, final=None)


def add_comment(boards, number, text, *, by="Lee Dana"):
    """A comment a person (or another machine) posted: it has an id above every one the runner posts so far."""
    with boards._lock:
        cid = boards._next_comment
        boards._next_comment += 1
        thread = boards.comments.setdefault(number, [])
        thread.append(
            {"id": cid, "text": text, "createdBy": {"displayName": by}, "modifiedDate": "2026-12-11T14:20:00Z",
             "isDeleted": False}
        )
    return cid


def do_take(rig, number="42", **kw):
    args = {"item_id": f"ab-{number}", "run": RUN, "phase": "define", "status": "running", **kw}
    return take(rig.cfg, rig.repo, number, **args)


def row_of(comment="", tag=TAG, number="42"):
    return {"item": f"ab-{number}", "where": "boards", "work_item": number, "comment": str(comment), "tag": tag,
            "phase": "define", "status": "running"}


def tags_of(rig, number=42):
    return rig.boards.items[number]["fields"]["System.Tags"]


def bump_once(rig, *, tag=False):
    """A person edits the item just before our patch lands, once (and tags it too when `tag`)."""
    state = {"left": 1}

    def hook(number):
        if state["left"]:
            state["left"] -= 1
            item = rig.boards.items[number]
            if tag:
                item["fields"]["System.Tags"] = TAG
            item["rev"] += 1

    rig.boards.before_patch = hook


def bump_always(rig):
    """A person edits the item just before every patch lands, so each of our patches conflicts."""

    def hook(number):
        rig.boards.items[number]["rev"] += 1

    rig.boards.before_patch = hook


def test_take_claims_untagged_item_in_one_patch(rig):
    rig.boards.add_item(42, state="New", tags="ux")
    taken = do_take(rig)
    [(_, ops)] = rig.boards.patches
    assert ops == [
        {"op": "test", "path": "/rev", "value": 1},
        {"op": "replace", "path": "/fields/System.Tags", "value": "ux; agentflow:in-progress"},
        {"op": "add", "path": "/fields/System.State", "value": "Active"},
    ]
    assert isinstance(taken, Taken)
    assert taken.comment == "1" and taken.by == "Dana Lee" and taken.tag == TAG and taken.move.to_state == "Active"
    assert taken.item == "ab-42" and taken.work_item == "42" and taken.phase == "define" and taken.status == "running"
    assert taken.rev == 2 and taken.comment_error == ""
    assert len(rig.boards.posts) == 1 and "phase=define" in rig.boards.posts[0][1]
    assert f"run={RUN}" in rig.boards.posts[0][1]


def test_take_refuses_held_item_naming_holder(rig):
    rig.boards.add_item(42, tags=f"ux; {TAG}")
    add_comment(rig.boards, 42, claim_text(OTHER_RUN))
    with pytest.raises(BoardsClaimed) as caught:
        do_take(rig)
    assert str(caught.value) == HELD.format(run=OTHER_RUN)
    assert rig.boards.patches == [] and rig.boards.posts == []


def test_take_refuses_tag_in_other_case(rig):
    rig.boards.add_item(42, tags="AGENTFLOW:IN-PROGRESS")
    with pytest.raises(BoardsClaimed):
        do_take(rig)
    assert rig.boards.patches == []


@pytest.mark.parametrize("how", ["none", "forged", "deleted"])
def test_take_refuses_unknown_owner(rig, how):
    rig.boards.add_item(42, tags=TAG)
    if how == "forged":
        add_comment(rig.boards, 42, "agentflow-claim: v1 run=../../etc phase=x<br><script>")
    if how == "deleted":
        rig.boards.delete_comment(42, add_comment(rig.boards, 42, claim_text(OTHER_RUN)))
    with pytest.raises(BoardsClaimed) as caught:
        do_take(rig)
    assert str(caught.value) == UNKNOWN_OWNER
    assert rig.boards.patches == []


def test_take_race_one_wins(rig):
    rig.boards.add_item(42, tags="ux")
    bump_once(rig, tag=True)  # a rival's claim lands between our read and our patch
    with pytest.raises(BoardsClaimed) as caught:
        do_take(rig)
    assert str(caught.value) == UNKNOWN_OWNER
    assert len(rig.boards.patches) == 1  # no second patch on a tagged item
    assert tags_of(rig) == TAG and rig.boards.posts == []


def test_take_race_untagged_retry_then_twice(rig):
    rig.boards.add_item(42, tags="ux")
    bump_once(rig)  # an unrelated edit: the second patch, on the new revision, wins
    taken = do_take(rig)
    assert len(rig.boards.patches) == 2 and taken.rev == 3
    assert rig.boards.patches[1][1][0] == {"op": "test", "path": "/rev", "value": 2}
    assert tags_of(rig) == f"ux; {TAG}"
    rig.boards.add_item(43)
    bump_always(rig)
    with pytest.raises(BoardsClaimed) as caught:
        do_take(rig, "43")
    assert str(caught.value) == "AB#43 changed while agentflow claimed it; start again"
    assert tags_of(rig, 43) == "" and len(rig.boards.posts) == 1


def test_take_unreachable_and_auth(rig):
    rig.boards.add_item(42)
    rig.boards.fail("GET", "wit/workitems/42", 500)
    with pytest.raises(ValueError) as caught:
        do_take(rig)
    assert not isinstance(caught.value, BoardsClaimed)
    assert str(caught.value) == (
        "could not reach Azure Boards to claim AB#42: server; start again when it is reachable, or set backlog.claims: false"
    )
    assert rig.boards.patches == [] and rig.boards.posts == []
    rig.boards.fail("GET", "wit/workitems/42", 401)
    with pytest.raises(ValueError) as caught:
        do_take(rig)
    assert str(caught.value) == ado_http.MESSAGES["auth"]
    with pytest.raises(ValueError) as caught:
        do_take(rig, "99")
    assert str(caught.value) == "work item AB#99 was not found in Fabrikam"
    assert rig.boards.patches == []


def test_take_unreachable_on_the_patch_leaves_no_comment(rig):
    rig.boards.add_item(42)
    rig.boards.fail("PATCH", "wit/workitems/42", 500)
    with pytest.raises(ValueError, match="could not reach Azure Boards to claim AB#42: server"):
        do_take(rig)
    assert rig.boards.posts == [] and tags_of(rig) == ""


def test_take_comment_failure_keeps_claim(rig):
    rig.boards.add_item(42)
    rig.boards.fail("POST", "wit/workitems/42/comments", 500)
    taken = do_take(rig)
    assert taken.comment == "" and taken.comment_error
    assert ado_http.MESSAGES["server"] == taken.comment_error
    assert tags_of(rig) == TAG  # the claim stands: the next confirm posts the comment


def test_take_epic_tags_but_never_moves(rig):
    rig.boards.add_item(50, kind="Epic", state="New")
    taken = do_take(rig, "50")
    assert taken.move.ops == () and taken.move.to_state == "" and taken.move.reason == ""
    [(_, ops)] = rig.boards.patches
    assert [op["path"] for op in ops] == ["/rev", "/fields/System.Tags"]
    assert rig.boards.items[50]["fields"]["System.State"] == "New" and tags_of(rig, 50) == TAG


def test_take_in_progress_item_is_tagged_but_not_moved(rig):
    rig.boards.add_item(42, state="Active")
    taken = do_take(rig)
    assert taken.move.to_state == "" and rig.boards.items[42]["fields"]["System.State"] == "Active"


def test_two_threads_take_exactly_one(rig):
    rig.boards.add_item(42, tags="ux")
    results, gate = [], threading.Barrier(2)

    def go():
        gate.wait()
        try:
            results.append(do_take(rig))
        except BoardsClaimed as exc:
            results.append(exc)

    threads = [threading.Thread(target=go) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join(30)
    assert sorted(type(result).__name__ for result in results) == ["BoardsClaimed", "Taken"]
    assert tags_of(rig) == f"ux; {TAG}"


def case_confirm(rig, case):
    rig.boards.add_item(42, tags=TAG)
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    if case == "deleted":
        rig.boards.delete_comment(42, comment)
    if case == "other_run":
        add_comment(rig.boards, 42, claim_text(OTHER_RUN))
    if case == "untagged":
        rig.boards.remove_tag(42, TAG)
    if case == "item_gone":
        del rig.boards.items[42]
    return row_of(comment)


@pytest.mark.parametrize(
    "case,kind,why",
    [
        ("ours", "ok", ""),
        ("deleted", "reposted", ""),
        ("other_run", "lost", f"AB#42 is claimed by run {OTHER_RUN}"),
        ("untagged", "lost", "the in-progress tag was removed from AB#42"),
        ("item_gone", "lost", "AB#42 no longer exists"),
    ],
)
def test_confirm_table(rig, case, kind, why):
    row = case_confirm(rig, case)
    got = confirm(rig.cfg, rig.repo, row, run=RUN, phase="build", status="running", pr=None)
    assert isinstance(got, Confirmed)
    assert (got.kind, got.why) == (kind, why)
    if kind == "ok":
        assert got.comment == row["comment"]
        assert [(n, c) for n, c, _ in rig.boards.edits] == [(42, int(row["comment"]))] and rig.boards.posts == []
        assert "phase build" in rig.boards.edits[0][2] and f"run={RUN} phase=build" in rig.boards.edits[0][2]
    if kind == "reposted":
        assert len(rig.boards.posts) == 1 and rig.boards.edits == []
        assert got.comment == "2" and got.comment != row["comment"]
    if kind == "lost":
        assert rig.boards.posts == []


def test_confirm_edits_in_place_with_the_new_phase_position_and_pr(rig):
    rig.boards.add_item(42, tags=TAG)
    comment = add_comment(rig.boards, 42, claim_text(RUN, "define"))
    got = confirm(rig.cfg, rig.repo, row_of(comment), run=RUN, phase="build", status="running", pr="!412")
    assert got.kind == "ok" and rig.boards.posts == []
    text = rig.boards.edits[-1][2]
    assert "phase build (" in text and "PR !412" in text and "Dana Lee" in text and f"run={RUN} phase=build" in text


def test_confirm_untagged_edits_comment_to_claim_removed(rig):
    row = case_confirm(rig, "untagged")
    got = confirm(rig.cfg, rig.repo, row, run=RUN, phase="build", status="running", pr=None)
    assert got.kind == "lost"
    [(_, _, text)] = rig.boards.edits
    assert "stopped: claim removed" in text and f"run={RUN}" in text.split("<br>")[1]


def test_confirm_untagged_survives_a_failing_comment_edit(rig):
    row = case_confirm(rig, "untagged")
    rig.boards.fail("PATCH", "wit/workitems/42/comments", 500)
    got = confirm(rig.cfg, rig.repo, row, run=RUN, phase="build", status="running", pr=None)
    assert got.kind == "lost" and got.why == "the in-progress tag was removed from AB#42"


def test_confirm_tag_is_compared_case_folded(rig):
    rig.boards.add_item(42, tags="Agentflow:In-Progress")
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    got = confirm(rig.cfg, rig.repo, row_of(comment), run=RUN, phase="build", status="running", pr=None)
    assert got.kind == "ok"


def test_confirm_5xx_raises_adoerror(rig):
    rig.boards.add_item(42, tags=TAG)
    rig.boards.fail("GET", "wit/workitems/42", 500)
    with pytest.raises(ado_http.AdoError) as caught:
        confirm(rig.cfg, rig.repo, row_of(1), run=RUN, phase="build", status="running", pr=None)
    assert caught.value.kind == "server"
    assert rig.boards.posts == [] and rig.boards.edits == []


def test_confirm_comment_5xx_raises_adoerror(rig):
    rig.boards.add_item(42, tags=TAG)
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    rig.boards.fail("PATCH", "wit/workitems/42/comments", 500)
    with pytest.raises(ado_http.AdoError):
        confirm(rig.cfg, rig.repo, row_of(comment), run=RUN, phase="build", status="running", pr=None)
    assert rig.boards.posts == []  # a server error is not a missing comment: nothing is posted


def test_confirm_posts_owed_comment_once(rig):
    rig.boards.add_item(42, tags=TAG)
    got = confirm(rig.cfg, rig.repo, row_of(""), run=RUN, phase="build", status="running", pr=None)
    assert got.kind == "reposted" and got.why == "" and got.comment == "1"
    assert len(rig.boards.posts) == 1 and rig.boards.edits == []
    again = confirm(rig.cfg, rig.repo, row_of(got.comment), run=RUN, phase="build", status="running", pr=None)
    assert again.kind == "ok" and len(rig.boards.posts) == 1


def test_confirm_reposts_a_comment_that_is_gone(rig):
    rig.boards.add_item(42, tags=TAG)
    got = confirm(rig.cfg, rig.repo, row_of("77"), run=RUN, phase="build", status="running", pr=None)
    assert got.kind == "reposted" and got.comment != "77" and len(rig.boards.posts) == 1


def test_release_removes_recorded_tag_and_finalises(rig):
    rig.boards.add_item(42, tags="ux; agentflow:old")
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    why = release(rig.cfg, rig.repo, row_of(comment, tag="agentflow:old"), final="done: PR !412 merged")
    assert why == ""
    assert tags_of(rig) == "ux"
    [(_, ops)] = rig.boards.patches
    assert ops == [
        {"op": "test", "path": "/rev", "value": 1},
        {"op": "replace", "path": "/fields/System.Tags", "value": "ux"},
    ]
    [(_, edited, text)] = rig.boards.edits
    assert edited == comment and "done: PR !412 merged" in text and "phase build" not in text
    assert text.split("<br>")[1] == f"agentflow-claim: v1 run={RUN} phase=build"


def test_release_conflict_retried_once_then_raises(rig):
    rig.boards.add_item(42, tags=TAG)
    bump_once(rig)
    assert release(rig.cfg, rig.repo, row_of(""), final="cancelled") == ""
    assert len(rig.boards.patches) == 2 and tags_of(rig) == ""
    rig.boards.add_item(43, tags=TAG)
    bump_always(rig)
    before = len(rig.boards.patches)
    with pytest.raises(ado_http.AdoError) as caught:
        release(rig.cfg, rig.repo, row_of("", number="43"), final="cancelled")
    assert caught.value.kind == "conflict" and len(rig.boards.patches) == before + 2


def test_release_untagged_item_still_edits_comment(rig):
    rig.boards.add_item(42, tags="ux")
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    assert release(rig.cfg, rig.repo, row_of(comment), final="stopped: failed") == ""
    assert rig.boards.patches == [] and tags_of(rig) == "ux"
    assert "stopped: failed" in rig.boards.edits[-1][2]


def test_release_comment_failure_returns_why(rig):
    rig.boards.add_item(42, tags=TAG)
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    rig.boards.fail("PATCH", "wit/workitems/42/comments", 500)
    why = release(rig.cfg, rig.repo, row_of(comment), final="cancelled")
    assert why and tags_of(rig) == ""


def test_release_tag_failure_raises_and_leaves_the_comment(rig):
    rig.boards.add_item(42, tags=TAG)
    comment = add_comment(rig.boards, 42, claim_text(RUN))
    rig.boards.fail("PATCH", "wit/workitems/42", 500)
    with pytest.raises(ado_http.AdoError):
        release(rig.cfg, rig.repo, row_of(comment), final="cancelled")
    assert rig.boards.edits == [] and tags_of(rig) == TAG


def test_release_with_the_item_deleted_is_nothing_to_do(rig):
    assert release(rig.cfg, rig.repo, row_of("5"), final="cancelled") == ""
    assert rig.boards.patches == []


def test_release_item_lines(rig):
    rig.boards.add_item(42, tags=f"ux; {TAG}")
    add_comment(rig.boards, 42, claim_text(RUN))
    assert release_item(rig.cfg, rig.repo, "42") == [
        f"AB#42: released the claim of Lee Dana (run {RUN}, build, updated 2026-12-11 14:20 UTC)"
    ]
    assert tags_of(rig) == "ux"
    [(_, _, text)] = rig.boards.edits
    assert "released by Dana Lee" in text and text.split("<br>")[1] == f"agentflow-claim: v1 run={RUN} phase=build"
    rig.boards.add_item(43, tags=TAG)
    assert release_item(rig.cfg, rig.repo, "43") == ["AB#43: released a claim with no agentflow progress comment"]
    assert tags_of(rig, 43) == ""
    rig.boards.add_item(44, tags="ux")
    assert release_item(rig.cfg, rig.repo, "44") == ["no claim on AB#44"]
    assert [number for number, _ in rig.boards.patches] == [42, 43]


def test_release_item_a_failing_comment_edit_still_releases(rig):
    rig.boards.add_item(42, tags=TAG)
    add_comment(rig.boards, 42, claim_text(RUN))
    rig.boards.fail("PATCH", "wit/workitems/42/comments", 500)
    lines = release_item(rig.cfg, rig.repo, "42")
    assert tags_of(rig) == "" and len(lines) == 2 and lines[0].startswith("AB#42: released the claim of Lee Dana")


def test_release_item_errors_propagate(rig):
    with pytest.raises(ado_http.AdoError) as caught:
        release_item(rig.cfg, rig.repo, "42")
    assert caught.value.kind == "not_found"


def test_forged_comment_never_reaches_argv_or_paths(rig):
    rig.boards.add_item(42, tags=TAG)
    add_comment(rig.boards, 42, "agentflow-claim: v1 run=../../etc phase=x<br><script>")
    with pytest.raises(BoardsClaimed) as caught:
        do_take(rig)
    assert str(caught.value) == UNKNOWN_OWNER
    assert release_item(rig.cfg, rig.repo, "42") == ["AB#42: released a claim with no agentflow progress comment"]
    assert all("etc" not in r["path"] and "etc" not in r["query"] for r in rig.ado.requests)


# -- issue-161 (A7): a claim's age, staleness and refusal text from its cached fields -------------------------------------

NOW = datetime(2026, 12, 11, 15, 20, tzinfo=UTC)


def test_age_s():
    assert age_s("2026-12-11 14:20 UTC", NOW) == 3600.0


def test_age_s_naive_now_is_utc():
    assert age_s("2026-12-11 14:20 UTC", NOW.replace(tzinfo=None)) == 3600.0


def test_age_s_aware_now_in_another_zone():
    assert age_s("2026-12-11 14:20 UTC", NOW.astimezone(timezone(timedelta(hours=7)))) == 3600.0


@pytest.mark.parametrize("bad", [UNKNOWN, "", None, 5, "2026-12-11T14:20Z", "2026-13-40 99:99 UTC", "2026-12-11 14:20 UTC\n"])
def test_age_s_none(bad):
    assert age_s(bad, NOW) is None


def test_is_stale_boundary():
    assert not is_stale("2026-12-11 14:20 UTC", 1, NOW) and is_stale("2026-12-11 14:19 UTC", 1, NOW)
    assert not is_stale(UNKNOWN, 0, NOW) and not is_stale("2026-12-12 14:20 UTC", 1, NOW)  # future: negative age
    assert not is_stale(None, 1, NOW)


def test_held_text_names_the_holder():
    claim = {"by": "Lee Dana", "run": OTHER_RUN, "phase": "build", "updated": "2026-12-11 14:20 UTC"}
    assert held_text("42", claim) == HELD.format(run=OTHER_RUN)


def test_held_text_unknown_owner():
    assert held_text("42", {"by": "unknown", "run": "", "phase": "unknown", "updated": ""}) == UNKNOWN_OWNER


def test_held_text_a_named_holder_with_no_run_is_not_the_unknown_owner():
    text = held_text("42", {"by": "unknown", "run": OTHER_RUN, "phase": "unknown", "updated": "unknown"})
    assert text.startswith("AB#42 is taken by unknown: run " + OTHER_RUN)
