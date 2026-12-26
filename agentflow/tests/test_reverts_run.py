"""The revert-rate actor (agentflow/reverts_run.py) on throwaway git repos with exact committer times."""

from __future__ import annotations

import os
import subprocess
from datetime import UTC, datetime
from types import SimpleNamespace

import pytest

from agentflow import guards, reverts, reverts_run

T0 = 1_700_000_000.0
DAY = 86400.0
HOUR = 3600.0


def G(repo, ts, *args):
    """`git <args>` in `repo` with both dates fixed at `ts`."""
    stamp = f"{int(ts)} +0000"
    env = {**os.environ, "GIT_COMMITTER_DATE": stamp, "GIT_AUTHOR_DATE": stamp}
    done = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, check=True, env=env)
    return done.stdout.strip()


def commit(repo, ts, name, message):
    (repo / name).write_text(f"{message}\n", encoding="utf-8")
    G(repo, ts, "add", "-A")
    G(repo, ts, "commit", "-q", "-m", message)
    return G(repo, ts, "rev-parse", "HEAD")


def publish(repo):
    """What `git fetch` leaves: the remote-tracking ref of the base branch."""
    G(repo, T0, "update-ref", "refs/remotes/origin/main", "main")


def iso(ts):
    return datetime.fromtimestamp(ts, UTC).isoformat()


def at(ts):
    return datetime.fromtimestamp(ts, UTC)


def fake_run(rid, number, opened, pushed, *, lane="bug", base=None, merged=False):
    events = [{"type": "pr_opened", "url": f"https://github.com/o/r/pull/{number}", "ts": iso(opened), "sha": pushed[0]}]
    events += [{"type": "pr_updated", "ts": iso(opened), "sha": sha} for sha in pushed[1:]]
    if merged:
        events.append({"type": "pr_merged", "ts": iso(opened)})
    return SimpleNamespace(
        id=rid, state={"pipeline": lane, "base_sha": base}, events=SimpleNamespace(read=lambda: events)
    )


def cfg(*, bar=None, listed=("bug",)):
    return SimpleNamespace(
        ci={"auto_merge": list(listed), "max_revert_rate": bar},
        project=SimpleNamespace(fork_from="main"),
        lanes=["bug", "feature"],
    )


@pytest.fixture
def finished(monkeypatch):
    runs = []
    monkeypatch.setattr(reverts_run.retro, "finished_runs", lambda repo, since: list(runs))
    return runs


def squash(repo, ts_open, ts_merge, number, *, lane="bug"):
    """A run's branch and its squash merge on main; returns (run, squash sha)."""
    G(repo, ts_open, "checkout", "-q", "-b", f"feat{number}")
    f1 = commit(repo, ts_open, f"f{number}.txt", "feature work")
    G(repo, ts_open, "checkout", "-q", "main")
    G(repo, ts_merge, "merge", "--squash", "-q", f"feat{number}")
    G(repo, ts_merge, "commit", "-q", "-m", f"Fix it (#{number})")
    return fake_run(f"run{number}", number, ts_open, [f1], lane=lane), G(repo, ts_merge, "rev-parse", "HEAD")


def rebased(repo, revert_at=None):
    """A two-commit branch cherry-picked onto main, as a rebase merge does; optionally its last commit reverted."""
    root = G(repo, T0, "rev-parse", "HEAD")
    G(repo, T0, "checkout", "-q", "-b", "feat7")
    f1 = commit(repo, T0, "f1.txt", "one")
    f2 = commit(repo, T0 + HOUR, "f2.txt", "two")
    G(repo, T0, "checkout", "-q", "main")
    G(repo, T0 + DAY, "cherry-pick", f1)
    G(repo, T0 + DAY + HOUR, "cherry-pick", f2)
    c2 = G(repo, T0, "rev-parse", "HEAD")
    if revert_at is not None:
        commit(repo, revert_at, "r.txt", f"Revert two\n\nThis reverts commit {c2}.")
    publish(repo)
    return fake_run("run7", 7, T0, [f1, f2], base=root)


def test_squash_reverted_within_window_counts_reverted(tmp_git, finished):
    run, sha = squash(tmp_git, T0, T0 + DAY, 5)
    commit(tmp_git, T0 + 4 * DAY, "r.txt", f"Revert it (#6)\n\nThis reverts commit {sha}.")
    publish(tmp_git)
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, 1)
    assert got.listed is True


def test_squash_reverted_after_window_is_clean(tmp_git, finished):
    run, sha = squash(tmp_git, T0, T0 + DAY, 5)
    commit(tmp_git, T0 + DAY + 31 * DAY, "r.txt", f"Revert it (#6)\n\nThis reverts commit {sha}.")
    publish(tmp_git)
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, 0)


GITLAB_REVERT = 'Revert "Fix it (!5)"\n\nThis reverts merge request !{}'  # what GitLab's Revert button writes


@pytest.mark.parametrize(
    ("number", "days", "reverted"), [(5, 3, 1), (5, 31, 0), (6, 3, 0), (55, 3, 0)]
)
def test_squash_reverted_by_merge_request_number(tmp_git, finished, number, days, reverted):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)
    commit(tmp_git, T0 + DAY + days * DAY, "r.txt", GITLAB_REVERT.format(number))
    publish(tmp_git)
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, reverted)


@pytest.mark.parametrize("real_revert", [True, False])
def test_revert_by_number_before_the_merge_hides_nothing(tmp_git, finished, real_revert):
    commit(tmp_git, T0 + HOUR, "early.txt", GITLAB_REVERT.format(5))  # the number is guessable before the merge
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)
    if real_revert:
        commit(tmp_git, T0 + 4 * DAY, "r.txt", GITLAB_REVERT.format(5))
    publish(tmp_git)
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.reverted) == (1, int(real_revert))


def test_merge_commit_reverted_by_merge_request_number_on_a_second_parent(tmp_git, finished):
    G(tmp_git, T0, "checkout", "-q", "-b", "feat5")
    f1 = commit(tmp_git, T0, "f1.txt", "feature work")
    G(tmp_git, T0, "checkout", "-q", "main")
    G(tmp_git, T0 + DAY, "merge", "--no-ff", "-q", "feat5", "-m", "Merge branch feat5")
    G(tmp_git, T0 + 2 * DAY, "checkout", "-q", "-b", "revert-x")
    revert = commit(tmp_git, T0 + 3 * DAY, "r.txt", GITLAB_REVERT.format(5))
    G(tmp_git, T0, "checkout", "-q", "main")
    G(tmp_git, T0 + 4 * DAY, "merge", "--no-ff", "-q", "revert-x", "-m", "Merge the revert")
    publish(tmp_git)
    assert revert not in G(tmp_git, T0, "log", "--first-parent", "--format=%H").split()
    finished.append(fake_run("run5", 5, T0, [f1]))
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, 1)


def test_merge_commit_reverted_with_m1(tmp_git, finished):
    G(tmp_git, T0, "checkout", "-q", "-b", "feat6")
    f1 = commit(tmp_git, T0, "f1.txt", "feature work")
    G(tmp_git, T0, "checkout", "-q", "main")
    G(tmp_git, T0 + DAY, "merge", "--no-ff", "-q", "feat6", "-m", "Merge branch feat6")
    merge = G(tmp_git, T0, "rev-parse", "HEAD")
    G(tmp_git, T0 + 2 * DAY, "checkout", "-q", "-b", "revert-x")
    G(tmp_git, T0 + 3 * DAY, "revert", "-m", "1", "--no-edit", merge)
    G(tmp_git, T0, "checkout", "-q", "main")
    G(tmp_git, T0 + 4 * DAY, "merge", "--no-ff", "-q", "revert-x", "-m", "Merge the revert")
    publish(tmp_git)
    # the revert commit is on the merge's second parent, never first-parent: the scan reads every parent
    revert = G(tmp_git, T0, "rev-parse", "revert-x")
    assert revert not in G(tmp_git, T0, "log", "--first-parent", "--format=%H").split()
    finished.append(fake_run("run6", 6, T0, [f1]))
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, 1)


def test_rebase_landed_commit_reverted(tmp_git, finished):
    finished.append(rebased(tmp_git, revert_at=T0 + 3 * DAY))
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, 1)


def test_rebase_without_revert_is_clean(tmp_git, finished):
    finished.append(rebased(tmp_git))
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.reverted) == (1, 1, 0)


def test_unmerged_run_not_counted(tmp_git, finished):
    G(tmp_git, T0, "checkout", "-q", "-b", "feat9")
    f1 = commit(tmp_git, T0, "f9.txt", "never merged")
    G(tmp_git, T0, "checkout", "-q", "main")
    commit(tmp_git, T0 + DAY, "other.txt", "unrelated")
    publish(tmp_git)
    finished.append(fake_run("run9", 9, T0, [f1], base=G(tmp_git, T0, "rev-parse", "main~1")))
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert got.all.merged == 0 and got.verdict == reverts.TOO_FEW


def test_pending_not_settled(tmp_git, finished):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)
    publish(tmp_git)
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + DAY + 10 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.all.pending) == (1, 0, 1)


def test_auto_merged_run_is_counted_in_the_auto_figure(tmp_git, finished):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)
    publish(tmp_git)
    run.events.read().append({"type": "pr_merged", "ts": iso(T0 + DAY)})
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.auto_merged.merged, got.auto_merged.settled) == (1, 1)


def test_missing_ref_is_unreadable(tmp_git, finished):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)  # never published: no origin/main
    finished.append(run)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.verdict, got.unknown) == (reverts.UNKNOWN, reverts.UNREADABLE)


def test_no_runs_reads_no_log(tmp_git, finished, monkeypatch):
    publish(tmp_git)
    seen = []
    real = subprocess.run
    monkeypatch.setattr(reverts_run.subprocess, "run", lambda argv, *a, **k: (seen.append(argv), real(argv, *a, **k))[1])
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.all.merged, got.all.settled, got.verdict) == (0, 0, reverts.TOO_FEW)
    assert not [argv for argv in seen if "log" in argv]


def test_lanes_none_takes_counted_and_listed(tmp_git, finished):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5, lane="feature")
    publish(tmp_git)
    finished.append(run)
    both = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY))
    assert list(both) == ["bug", "feature"]
    assert both["bug"].all.merged == 0 and both["bug"].listed is True
    assert both["feature"].all.merged == 1 and both["feature"].listed is False
    assert list(reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["feature"])) == ["feature"]


def test_cut_log_with_few_settled_is_unknown(tmp_git, finished, monkeypatch):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)
    for i in range(5):  # newer commits push the squash commit past the cut
        commit(tmp_git, T0 + 2 * DAY + i, f"later{i}.txt", f"later {i}")
    publish(tmp_git)
    finished.append(run)
    monkeypatch.setattr(reverts_run.reverts, "LOG_MAX", 3)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.verdict, got.unknown) == (reverts.UNKNOWN, reverts.CUT)


def test_cut_log_with_the_horizon_in_reach_is_read_normally(tmp_git, finished, monkeypatch):
    run, _ = squash(tmp_git, T0, T0 + DAY, 5)
    commit(tmp_git, T0 + 2 * DAY, "later0.txt", "later 0")
    commit(tmp_git, T0 + 3 * DAY, "later1.txt", "later 1")
    publish(tmp_git)
    finished.append(run)
    monkeypatch.setattr(reverts_run.reverts, "LOG_MAX", 3)
    monkeypatch.setattr(reverts_run.reverts, "HORIZON", 1)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert (got.unknown, got.all.settled, got.verdict) == ("", 1, reverts.TOO_FEW)


def test_failed_patch_id_leaves_run_without_rule_3(tmp_git, finished, monkeypatch):
    finished.append(rebased(tmp_git, revert_at=T0 + 3 * DAY))

    def broken(repo, shas):
        raise subprocess.CalledProcessError(1, "git")

    monkeypatch.setattr(reverts_run, "_patch_ids", broken)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert got.all.merged == 0 and got.unknown == ""


def test_bar_defaults_when_null(tmp_git, finished):
    publish(tmp_git)
    now = at(T0 + 41 * DAY)
    assert reverts_run.rates(tmp_git, cfg(bar=None), now, ["bug"])["bug"].bar == reverts.DEFAULT_MAX_REVERT_RATE == 0.05
    assert reverts_run.rates(tmp_git, cfg(bar=0.2), now, ["bug"])["bug"].bar == 0.2
    assert reverts_run.rates(tmp_git, cfg(bar=True), now, ["bug"])["bug"].bar == 0.05
    assert reverts_run.rates(tmp_git, cfg(bar=7), now, ["bug"])["bug"].bar == 0.05


def test_git_calls_are_hardened_and_never_fetch(tmp_git, finished, monkeypatch):
    finished.append(rebased(tmp_git, revert_at=T0 + 3 * DAY))
    seen = []
    real = subprocess.run

    def spy(argv, *args, **kwargs):
        seen.append(list(argv))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(reverts_run.subprocess, "run", spy)
    got = reverts_run.rates(tmp_git, cfg(), at(T0 + 41 * DAY), ["bug"])["bug"]
    assert got.all.reverted == 1  # the rebase path ran: log, rev-list, patch-id and the scan
    assert {argv[len(guards.HARDENED) + 1] for argv in seen} >= {"rev-parse", "log", "rev-list", "patch-id"}
    for argv in seen:
        assert argv[: 1 + len(guards.HARDENED)] == ["git", *guards.HARDENED]
        assert not {"fetch", "push", "pull"} & set(argv)
