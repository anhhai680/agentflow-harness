"""The Boards progress comment: its text, its parser and the small pure helpers around them."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow.claims_boards import (
    CLAIM_LINE,
    TEXT_READ_MAX,
    UNKNOWN,
    Progress,
    clean_name,
    final_line,
    newest_progress,
    parse_progress,
    position,
    pr_ref,
    progress_of,
    progress_text,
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
    assert pr_ref("https://github.com/o/r/pull/9", "gitlab") is None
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
