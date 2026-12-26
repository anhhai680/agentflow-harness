"""The pure revert-rate rules (agentflow/reverts.py): which PR a run landed, which were reverted, the rate."""

from __future__ import annotations

import json
import re

from agentflow import reverts
from agentflow.reverts import (
    CLEAN,
    CUT,
    ELIGIBLE,
    OVER_BAR,
    PENDING,
    REVERTED,
    TOO_FEW,
    UNKNOWN,
    UNREADABLE,
    Commit,
    Counted,
    Counts,
    Landed,
    RunPr,
)

DAY = 86400.0


def C(sha_char, parents=(), ts=0.0, subject=""):
    return Commit(sha_char * 40, tuple(p * 40 for p in parents), ts, subject)


def R(run, number, opened=0.0, pushed=(), own=(), auto=False):
    return RunPr(run, number, opened, frozenset(p * 40 for p in pushed), tuple(o * 40 for o in own), auto)


def counted(clean=0, reverted=0, pending=0, auto=0, reverted_auto=0):
    """`clean + reverted + pending` runs; the first `auto` of the clean ones are auto-merged, and the first
    `reverted_auto` of the reverted ones."""
    runs = []
    for i in range(clean):
        runs.append(Counted(f"c{i:03d}", CLEAN, i < auto, float(i)))
    for i in range(reverted):
        runs.append(Counted(f"r{i:03d}", REVERTED, i < reverted_auto, float(1000 + i)))
    for i in range(pending):
        runs.append(Counted(f"p{i:03d}", PENDING, False, float(2000 + i)))
    return runs


def test_pr_number():
    assert reverts.pr_number("https://github.com/o/r/pull/42") == 42
    assert reverts.pr_number("https://dev.azure.com/o/p/_git/r/pullrequest/7") == 7
    assert reverts.pr_number("https://github.com/o/r/pull/abc") is None
    assert reverts.pr_number("https://github.com/o/r/pull/") is None
    assert reverts.pr_number("https://github.com/o/r/pull/1234567890") is None
    assert reverts.pr_number("") is None


def test_subject_number_forms():
    assert reverts.subject_number("Fix it (#42)") == 42
    assert reverts.subject_number("Fix it (!42)") == 42
    assert reverts.subject_number("Merge pull request #42 from o/b") == 42
    assert reverts.subject_number("Merged PR 42: Fix") == 42
    assert reverts.subject_number("Fix (#42) later") is None
    assert reverts.subject_number("Merge pull request #42") is None


def test_subject_number_reads_the_whole_number():
    assert reverts.subject_number("x (#1234)") == 1234
    assert reverts.land([R("r", 123, opened=0.0)], [C("a", subject="x (#1234)", ts=10)], {}) == {}


def test_land_merge_commit_by_parent():
    run = R("r", 5, pushed=("p", "q"))
    log = [C("m", parents=("z", "q"), ts=100.0), C("n", parents=("y",), ts=50.0)]
    got = reverts.land([run], log, {})
    assert got == {"r": Landed("r", 100.0, frozenset({"m" * 40, "p" * 40, "q" * 40}), False)}


def test_land_by_subject_each_form():
    for subject in ("Fix it (#42)", "Fix it (!42)", "Merge pull request #42 from o/b", "Merged PR 42: Fix"):
        got = reverts.land([R("r", 42, auto=True)], [C("a", subject=subject, ts=7.0)], {})
        assert got == {"r": Landed("r", 7.0, frozenset({"a" * 40}), True)}, subject
    assert reverts.land([R("r", 42)], [C("a", subject="Fix it (#43)", ts=7.0)], {}) == {}


def test_land_rebase_by_patch_id():
    run = R("r", 5, opened=50.0, own=("o", "p"))
    ids = {"o" * 40: "P1", "p" * 40: "P2", "x" * 40: "P1", "y" * 40: "P2"}
    log = [C("y", ts=70.0), C("x", ts=60.0)]
    got = reverts.land([run], log, ids)
    assert got == {"r": Landed("r", 60.0, frozenset({"x" * 40, "y" * 40}), False)}
    # committed before the PR opened: not this run's
    assert reverts.land([run], [C("w", ts=40.0)], {**ids, "w" * 40: "P1"}) == {}
    # a sha the patch-id map lacks never matches, on either side
    assert reverts.land([run], [C("v", ts=60.0)], ids) == {}
    assert reverts.land([run], log, {"x" * 40: "P1", "y" * 40: "P2"}) == {}


def test_rule_two_wins_over_patch_ids():
    ids = {"o" * 40: "P", "p" * 40: "P", "s" * 40: "P", "t" * 40: "P"}
    a = R("a", 7, opened=0.0, own=("o",))
    # a is matched by its subject, so the second commit with its patch id is not taken for it
    got = reverts.land([a], [C("t", ts=20.0), C("s", subject="x (#7)", ts=10.0)], ids)
    assert got == {"a": Landed("a", 10.0, frozenset({"s" * 40}), False)}
    # the commit rule 2 claimed for a is never matched by rule 3 for b
    b = R("b", 8, opened=0.0, own=("p",))
    got = reverts.land([a, b], [C("s", subject="x (#7)", ts=10.0)], ids)
    assert set(got) == {"a"}


def test_rebase_commit_lands_one_run_only():
    ids = {"o" * 40: "P", "p" * 40: "P", "x" * 40: "P"}
    a = R("a", 1, opened=10.0, own=("o",))
    b = R("b", 2, opened=20.0, own=("p",))
    assert set(reverts.land([a, b], [C("x", ts=30.0)], ids)) == {"b"}
    # committed before b opened: only a can own it
    assert set(reverts.land([a, b], [C("x", ts=15.0)], ids)) == {"a"}


def test_unmerged_run_has_no_key():
    got = reverts.land([R("r", 5, pushed=("p",), own=("o",))], [C("a", parents=("z",), subject="other (#9)")], {})
    assert "r" not in got


def test_revert_shas():
    a, b = "a" * 40, "b" * 40
    assert reverts.revert_shas(f"Revert x\n\nThis reverts commit {a}.\n") == {a}
    assert reverts.revert_shas(f'Revert "x"\n\nThis reverts commit {a}') == {a}
    squashed = f"Revert both (#9)\n\n* Revert x\n\nThis reverts commit {a}.\n\n* Revert y\n\nThis reverts commit {b}.\n"
    assert reverts.revert_shas(squashed) == {a, b}
    assert reverts.revert_shas(f"This reverts commit {'A' * 40}") == frozenset()
    assert reverts.revert_shas("This reverts commit abcdef123456") == frozenset()
    assert reverts.revert_shas(f"reverts {a}") == frozenset()


def test_outcome_window_edges():
    t, sha = 1_000_000.0, "a" * 40
    landed = Landed("r", t, frozenset({sha}), False)
    assert reverts.outcome(landed, {sha: t + 29 * DAY}, t + 40 * DAY) == REVERTED
    assert reverts.outcome(landed, {sha: t + 31 * DAY}, t + 40 * DAY) == CLEAN
    assert reverts.outcome(landed, {sha: t + 31 * DAY}, t + 30 * DAY) == CLEAN
    assert reverts.outcome(landed, {sha: t - 1}, t + 40 * DAY) == CLEAN
    # a revert inside the window counts at once, before the window closes
    assert reverts.outcome(landed, {sha: t + 5 * DAY}, t + 10 * DAY) == REVERTED
    assert reverts.outcome(landed, {}, t + 10 * DAY) == PENDING
    assert reverts.outcome(landed, {}, t + 30 * DAY) == CLEAN
    # a revert naming some other sha is not this run's
    assert reverts.outcome(landed, {"b" * 40: t + DAY}, t + 40 * DAY) == CLEAN


def test_revert_numbers():
    # GitLab's Revert button on a commit that landed a merge request: the whole message
    assert reverts.revert_numbers('Revert "Fix it"\n\nThis reverts merge request !5') == {5}
    squashed = "Revert both\n\nThis reverts merge request !5\n\nThis reverts merge request !123456789.\n"
    assert reverts.revert_numbers(squashed) == {5, 123456789}
    assert reverts.revert_numbers("This reverts merge request group/project!5") == frozenset()
    assert reverts.revert_numbers("This reverts merge request !1234567890") == frozenset()
    assert reverts.revert_numbers("This reverts merge request #5") == frozenset()
    assert reverts.revert_numbers(None) == frozenset()


def test_outcome_by_number_window_edges():
    t = 1_000_000.0
    landed = Landed("r", t, frozenset({"a" * 40}), False)
    assert reverts.outcome(landed, {}, t + 40 * DAY, [t + 30 * DAY]) == REVERTED
    assert reverts.outcome(landed, {}, t + 40 * DAY, [t]) == REVERTED
    assert reverts.outcome(landed, {}, t + 40 * DAY, [t + 31 * DAY]) == CLEAN
    assert reverts.outcome(landed, {}, t + 40 * DAY, [t - 1]) == CLEAN
    # any one time inside the window counts, whatever the others are
    assert reverts.outcome(landed, {}, t + 10 * DAY, [t - 1, t + 5 * DAY]) == REVERTED


def test_rate_verdicts():
    def verdict(**kw):
        return reverts.rate("bug", counted(**kw), 0.05, listed=True)

    none = verdict()
    assert (none.verdict, none.all.rate, none.all.settled) == (TOO_FEW, None, 0)
    assert verdict(clean=19).verdict == TOO_FEW
    assert verdict(clean=20).verdict == ELIGIBLE
    at_bar = verdict(clean=19, reverted=1)
    assert (at_bar.verdict, at_bar.all.rate) == (ELIGIBLE, 0.05)
    over = verdict(clean=18, reverted=2)
    assert (over.verdict, over.all.rate) == (OVER_BAR, 0.1)
    assert reverts.rate("bug", counted(clean=20), 0.0, listed=True).verdict == ELIGIBLE
    assert reverts.rate("bug", counted(clean=19, reverted=1), 0.0, listed=True).verdict == OVER_BAR
    cut = reverts.rate("bug", counted(clean=20), 0.05, listed=True, unknown=CUT)
    assert (cut.verdict, cut.unknown, cut.all.settled) == (UNKNOWN, CUT, 20)
    unreadable = reverts.rate("bug", [], 0.05, listed=False, unknown=UNREADABLE)
    assert (unreadable.verdict, unreadable.unknown, unreadable.listed) == (UNKNOWN, UNREADABLE, False)
    assert reverts.rate("bug", counted(clean=20), 0.05, listed=True).unknown == ""
    # a lower minimum is honoured
    assert reverts.rate("bug", counted(clean=3), 0.05, listed=True, minimum=3).verdict == ELIGIBLE
    pend = verdict(clean=20, pending=4)
    assert (pend.all.merged, pend.all.settled, pend.all.pending) == (24, 20, 4)
    assert (pend.bar, pend.minimum, pend.horizon, pend.lane) == (0.05, 20, 100, "bug")


def test_rate_auto_merged_figure():
    got = reverts.rate("bug", counted(clean=19, reverted=1, auto=4, reverted_auto=1), 0.05, listed=True)
    assert got.all.settled == 20
    assert got.auto_merged == Counts(merged=5, settled=5, reverted=1, pending=0, rate=0.2)


def test_horizon():
    old_bad = [Counted(f"r{i:03d}", REVERTED if i < 20 else CLEAN, False, float(i)) for i in range(120)]
    got = reverts.rate("bug", old_bad, 0.05, listed=True)
    assert (got.all.settled, got.all.rate, got.verdict) == (100, 0.0, ELIGIBLE)
    recent_bad = [Counted(f"r{i:03d}", REVERTED if i >= 110 else CLEAN, False, float(i)) for i in range(120)]
    got = reverts.rate("bug", recent_bad, 0.05, listed=True)
    assert (got.all.settled, got.all.rate, got.verdict) == (100, 0.1, OVER_BAR)


def test_horizon_keeps_pending_between_and_drops_older():
    runs = [Counted(f"s{i:03d}", CLEAN, False, float(i)) for i in range(1, 101)]
    newest = Counted("pnew", PENDING, False, 200.0)
    middle = Counted("pmid", PENDING, False, 50.5)
    older = Counted("pold", PENDING, False, 0.5)
    kept = reverts.horizon([*runs, newest, middle, older])
    names = [c.run for c in kept]
    assert "pnew" in names and "pmid" in names and "pold" not in names
    assert len(kept) == 102
    assert names[0] == "pnew"  # newest first


def test_horizon_tie_is_broken_by_run():
    runs = [Counted(f"r{i:02d}", CLEAN, False, float(i)) for i in range(1, 100)]
    runs += [Counted("a", CLEAN, False, 0.0), Counted("b", CLEAN, False, 0.0)]
    names = {c.run for c in reverts.horizon(runs)}
    assert "b" in names and "a" not in names
    assert len(names) == 100


def test_horizon_keeps_everything_under_the_limit():
    runs = counted(clean=60, reverted=3, pending=2)
    assert len(reverts.horizon(runs)) == 65


def test_needs_more():
    assert reverts.needs_more(counted(clean=60)) is True
    assert reverts.needs_more(counted(clean=100)) is False
    assert reverts.needs_more(counted(clean=99, pending=10)) is True
    assert reverts.needs_more(counted(clean=90, reverted=10)) is False


def test_detail_texts():
    two = reverts.rate("bug", counted(clean=16, reverted=2), 0.05, listed=True)
    assert reverts.detail(two) == "bug: 2 of 18 settled merged PRs reverted (11.1%); needs 20 settled at most 5.0%"
    zero = reverts.rate("bug", [], 0.05, listed=True)
    assert reverts.detail(zero) == "bug: 0 of 0 settled merged PRs reverted (no rate); needs 20 settled at most 5.0%"
    unreadable = reverts.rate("bug", [], 0.05, listed=True, unknown=UNREADABLE)
    assert reverts.detail(unreadable) == "bug: revert rate unknown (git log unreadable)"
    cut = reverts.rate("bug", [], 0.05, listed=True, unknown=CUT)
    assert reverts.detail(cut) == "bug: revert rate unknown (git log cut at 5000 commits)"
    assert reverts.detail(reverts.rate("bug", counted(clean=20), 0.05, listed=True)) == ""


def test_as_json_shape():
    got = reverts.as_json(reverts.rate("bug", counted(clean=20, reverted=1, pending=4, auto=5), 0.05, listed=True))
    assert set(got) == {
        "lane", "listed", "merged", "settled", "reverted", "pending", "rate", "auto_merged",
        "verdict", "unknown", "bar", "minimum", "horizon", "window_days",
    }
    assert set(got["auto_merged"]) == {"merged", "settled", "reverted", "pending", "rate"}
    assert (got["merged"], got["settled"], got["reverted"], got["pending"]) == (25, 21, 1, 4)
    assert got["rate"] == round(1 / 21, 6)
    assert got["auto_merged"] == {"merged": 5, "settled": 5, "reverted": 0, "pending": 0, "rate": 0.0}
    assert (got["verdict"], got["unknown"], got["bar"], got["minimum"], got["horizon"]) == ("eligible", "", 0.05, 20, 100)
    assert got["window_days"] == 30 and got["listed"] is True and got["lane"] == "bug"
    empty = reverts.as_json(reverts.rate("bug", [], 0.05, listed=False))
    assert empty["rate"] is None and empty["auto_merged"]["rate"] is None and empty["listed"] is False


def test_as_json_holds_no_commit_text():
    sha = "ab" * 20
    runs = [R("20261212-secret-run", 1, opened=0.0, pushed=("p",), auto=True)]
    log = [
        C("m", parents=("p",), ts=5.0, subject="<script>alert(1)</script>"),
        C("n", ts=6.0, subject=f"Merge pull request #1 from evil <{sha}>"),
    ]
    landed = reverts.land(runs, log, {})
    now = 5.0 + 40 * DAY
    items = [Counted(r, reverts.outcome(lz, {}, now), lz.auto, lz.merge_ts) for r, lz in landed.items()]
    assert items
    text = json.dumps(reverts.as_json(reverts.rate("bug", items, 0.05, listed=True)))
    assert "<" not in text and "secret" not in text and "evil" not in text
    assert re.search(r"[0-9a-f]{40}", text) is None
