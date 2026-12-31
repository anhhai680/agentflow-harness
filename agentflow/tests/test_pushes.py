"""Which events prove the runner pushed a sha (issue-353, C6), and the record of the push a sync makes."""

from __future__ import annotations

import pytest

import test_sync
from agentflow import sync_lane
from agentflow.ci_early import open_round
from agentflow.gitops import GitError
from agentflow.pr_sync import last_pushed
from agentflow.pushes import pushed_sha
from test_sync import SYNC, begin, conflict, go, resolving

gh = test_sync.gh  # the fake `gh` fixture, shared with the sync tests

PROOF = ("pr_updated", "pr_opened", "ci_round", "auto_merge_synced", "pr_synced", "head_adopted", "sync_pushed")


@pytest.mark.parametrize("kind", PROOF)
def test_these_events_prove_a_push(kind):
    assert pushed_sha({"type": kind, "sha": "a" * 40}) == "a" * 40


def test_a_merge_commit_is_no_proof_once_it_says_who_edited_it():
    merge = {"type": "base_synced", "sha": "b" * 40}
    assert pushed_sha(merge) == "b" * 40  # a log from before `agent_edited`
    assert pushed_sha({**merge, "agent_edited": False}) is None
    assert pushed_sha({**merge, "agent_edited": True}) is None


@pytest.mark.parametrize("sha", [None, "", 7, ["a"]])
def test_an_event_with_no_usable_sha_proves_nothing(sha):
    assert pushed_sha({"type": "pr_updated", "sha": sha}) is None


def test_a_commit_or_an_unknown_event_proves_nothing():
    assert pushed_sha({"type": "step_committed", "sha": "a" * 40}) is None
    assert pushed_sha({}) is None


def test_a_records_sync_push_is_what_the_pass_pushed_last():
    opened = {"type": "pr_opened", "sha": "a" * 40, "ts": "2026-01-01T00:00:00Z"}
    synced = {"type": "sync_pushed", "sha": "b" * 40, "ts": "2026-01-02T00:00:00Z"}
    assert last_pushed([opened], [[synced]]) == "b" * 40


def test_the_pass_reads_pr_synced_from_a_record_only():
    opened = {"type": "pr_opened", "sha": "a" * 40, "ts": "2026-01-01T00:00:00Z"}
    stray = {"type": "pr_synced", "sha": "b" * 40, "ts": "2026-01-02T00:00:00Z"}
    assert last_pushed([opened, stray], []) == "a" * 40


def test_a_syncs_push_ends_the_early_fix_round_and_a_ci_round_of_another_step_does_not():
    handed = {"type": "ci_handed", "key": "ci/watch", "names": ["test"], "session": 1, "head": "a" * 40}
    other = {"type": "ci_round", "key": "other/watch", "sha": "b" * 40}
    assert open_round([handed, other], "ci/watch").handed == ("test",)
    assert open_round([handed, {"type": "sync_pushed", "key": "ci/watch", "sha": "b" * 40}], "ci/watch") is None


def _conflicting_run(flow_repo, git, monkeypatch):
    """A run whose pull request GitHub calls conflicting once, so the runner syncs and pushes after `finish`."""
    monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING,MERGEABLE")
    run = begin(flow_repo)
    conflict(flow_repo, run, git)
    flow_repo.script({SYNC.format(n=1): [resolving("README.md", "hello from both\n")]})
    return run


def test_sync_and_push_records_the_push(flow_repo, gh, git, monkeypatch):
    run = _conflicting_run(flow_repo, git, monkeypatch)
    assert go(flow_repo, run) == "done"
    (event,) = flow_repo.events(run, "sync_pushed")
    assert event["key"] == "ship/finish"
    assert event["sha"] == git(flow_repo.origin, "rev-parse", run.state["branch"]).strip()


def test_a_failed_push_records_no_sync_pushed(flow_repo, gh, git, monkeypatch):
    def refused(*args, **kwargs):
        raise GitError("remote refused")

    monkeypatch.setattr(sync_lane, "push", refused)
    run = _conflicting_run(flow_repo, git, monkeypatch)
    assert go(flow_repo, run) == "waiting_human"
    waiting = run.state["waiting"]
    assert waiting["kind"] == "blocked" and "after syncing it: remote refused" in waiting["summary"]
    assert not flow_repo.events(run, "sync_pushed")
