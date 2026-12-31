"""The conflict sync of the `ci` step on every integration (issue-339): the same scenarios once per forge, each on its own
stand-in. A conflict is synced at once or flagged, and a stale or missing answer starts no sync."""

from __future__ import annotations

from types import SimpleNamespace

import azure_fixture
import gitlab_fixture
import pytest
import test_ci
import test_ci_early_hosts
import test_ghe_run
from conflicts import during_checks, once_before_ci, reads_at_sync
from conftest import land_on_origin
from fake_gitlab import job, state
from test_azure_repos_run import WATCH_AT_FINISH, head_of, to_ship
from test_ci import PASS, PENDING
from test_ci_conflict_lane import answers
from test_ci_conflict_ready import no_fetch, ready_event, summaries
from test_git_auth_ghe import write_ghe_user
from test_sync import own_work, resolving

from agentflow.ci_conflict import ready_summary
from agentflow.forge_azure import AzureForge
from agentflow.forge_github import GitHubForge
from agentflow.forge_gitlab import GitLabForge

gh, notified = test_ci.gh, test_ci.notified
ado, served = test_ci_early_hosts.ado, test_ci_early_hosts.served
_clean_env = test_ghe_run._clean_env  # no token or host of the machine, and no cached one

GHE = test_ci_early_hosts.GHE
CI = {"poll_s": 30, "appear_min": 2, "timeout_min": 30, "early_pr_after": ""}  # minutes of `clock`'s, never waited
PATCH = {**WATCH_AT_FINISH, "ci": {**WATCH_AT_FINISH["ci"], **CI}}
OLDER = "b" * 40  # a head the runner did not push
SHARED = "shared.txt"  # the file both the run and the target add
SYNC = "ship/ci/sync-1"


@pytest.fixture(params=["github", "github_enterprise", "azure_repos", "gitlab", "gitlab_enterprise"])
def host(request, flow_repo, monkeypatch, tmp_path) -> SimpleNamespace:
    """Makes `flow_repo` a repository of one integration. `forge_class` is its forge, `running()` and `passed()` say
    what CI shows from then on, and `conflicts(head=None)` makes the stand-in report a conflict, at `head` when one is
    given. Its clock is simulated."""
    kind = request.param

    def on_github() -> SimpleNamespace:
        fake = request.getfixturevalue("gh")
        if kind == "github":
            flow_repo.configure(PATCH, autopilot=True)
        else:
            write_ghe_user(hostname=GHE)
            test_ghe_run.world(flow_repo, fake, monkeypatch, tmp_path, GHE, f"https://{GHE}/fabrikam/app.git", PATCH)
        gitlab_fixture.clock(monkeypatch, SimpleNamespace(tick=lambda: None))
        fake.play(PASS)

        def conflicts(head: str | None = None) -> None:
            monkeypatch.setenv("FAKE_GH_MERGEABLE", "CONFLICTING")
            monkeypatch.setenv("FAKE_GH_MERGE_STATE", "DIRTY")
            if head is not None:
                monkeypatch.setenv("FAKE_GH_HEAD", head)

        return SimpleNamespace(forge_class=GitHubForge, running=lambda: fake.play(PENDING),
                               passed=lambda: fake.play(PASS), conflicts=conflicts)

    def on_azure() -> SimpleNamespace:
        ado = request.getfixturevalue("ado")
        azure_fixture.setup(flow_repo, monkeypatch, ado, patch=PATCH)
        repos = ado.repos(head=head_of(flow_repo))
        repos.add_policy("unit", results=("succeeded",))
        repos.post_status(1, "", "e2e", "succeeded")
        gitlab_fixture.clock(monkeypatch, SimpleNamespace(tick=lambda: None))

        def shows(state: str) -> None:
            repos.statuses[1][0]["state"] = state

        def conflicts(head: str | None = None) -> None:
            repos.prs[1]["mergeStatus"] = "conflicts"
            if head is not None:
                repos._live.discard(1)  # its head no longer follows the branch
                repos.prs[1]["lastMergeSourceCommit"] = {"commitId": head}
            read = repos._head_of
            at = read(1)

            def merged_again(pr_id: int) -> str:
                now = read(pr_id)
                if now != at:  # a push: Azure merges again, and the sync's merge has no conflict
                    repos.prs[pr_id]["mergeStatus"] = "succeeded"
                return now

            monkeypatch.setattr(repos, "_head_of", merged_again)

        return SimpleNamespace(forge_class=AzureForge, running=lambda: shows("pending"),
                               passed=lambda: shows("succeeded"), conflicts=conflicts)

    def on_gitlab() -> SimpleNamespace:
        fake = request.getfixturevalue("served")
        gitlab_fixture.setup(flow_repo, monkeypatch, fake, kind=kind, patch={"ci": CI})
        gitlab_fixture.clock(monkeypatch, fake)

        def conflicts(head: str | None = None) -> None:
            fake.mrs[0]["has_conflicts"] = True
            if head is not None:
                fake.head_of = lambda branch: head

        def passed() -> None:
            for pipeline in fake._runs.values():  # the pipelines there are end; a later head's passes by itself
                pipeline.moments, pipeline.at = [state(job("test"))], 0

        # `plan` is for the next pushed sha, so `running` is for before the run starts
        return SimpleNamespace(forge_class=GitLabForge,
                               running=lambda: fake.plan(state(job("test", "running"))),
                               passed=passed, conflicts=conflicts)

    return {"azure_repos": on_azure, "gitlab": on_gitlab, "gitlab_enterprise": on_gitlab}.get(kind, on_github)()


def feature(flow, path: str = SHARED):
    """A feature run taken to its end, whose branch adds `path`; the first sync's session resolves `SHARED`."""
    run, status = to_ship(flow, {SYNC: [resolving(SHARED, "both\n")]},
                          on_start=lambda run: own_work(flow, run, {path: "ours\n"}))
    return run, status


def land(flow, tmp_path, path: str = SHARED) -> None:
    """The target gets its own `path`; the run's checkout does not fetch it."""
    land_on_origin(flow, tmp_path, {path: "theirs\n"}, fetch=False)


def assert_flagged(flow, run, notified: list[str], reason: str, path: str) -> None:
    """The pull request is ready, and its event, the step's summary and the one notification say why it conflicts."""
    event = ready_event(flow, run)
    assert (event["conflicts"], event["conflict_reason"], event["conflict_files"]) == (True, reason, [path])
    said = ready_summary(event["url"], flow.cfg.project.fork_from, reason)
    assert summaries(flow, run) == [said]
    assert notified == [said]


def test_a_conflict_while_checks_run_is_synced_within_two_polls(flow_repo, host, tmp_path, monkeypatch):
    host.running()

    def act() -> None:
        land(flow_repo, tmp_path)
        host.conflicts()
        host.passed()

    reads = during_checks(monkeypatch, host.forge_class, act)
    at_sync = reads_at_sync(monkeypatch, reads)
    run, status = feature(flow_repo)
    assert status == "done", run.state["waiting"]
    (synced,) = flow_repo.events(run, "ci_synced")
    assert synced["reason"] == "conflicts"
    assert at_sync == [0]  # the poll after the landing read no check before it synced


def test_green_checks_and_a_conflict_are_synced_first(flow_repo, host, tmp_path, monkeypatch):
    host.passed()

    def act(lane, key) -> None:
        land(flow_repo, tmp_path)
        host.conflicts()

    once_before_ci(monkeypatch, act)
    run, status = feature(flow_repo)
    assert status == "done", run.state["waiting"]
    (synced,) = flow_repo.events(run, "ci_synced")
    event = ready_event(flow_repo, run)
    assert synced["seq"] < event["seq"] and "conflicts" not in event


@pytest.mark.parametrize("stale", ["contained", "older_head"])
def test_a_stale_host_conflict_starts_no_sync(flow_repo, host, tmp_path, monkeypatch, stale):
    host.running()

    def act() -> None:
        if stale == "older_head":
            land_on_origin(flow_repo, tmp_path, {"docs/later.md": "later\n"}, fetch=False)  # git merges it cleanly
        host.conflicts(OLDER if stale == "older_head" else None)
        host.passed()

    during_checks(monkeypatch, host.forge_class, act)
    seen = answers(monkeypatch)
    run, status = feature(flow_repo)
    assert not flow_repo.events(run, "ci_synced")
    if stale == "older_head":  # the stale answer was read; GitLab reads no check of that head, so it ends `ci_failed`
        assert "other_head" in [answer.state for answer in seen]
        return
    assert status == "done", run.state["waiting"]
    assert "conflicts" not in ready_event(flow_repo, run)


def test_a_failed_fetch_starts_no_sync(flow_repo, host, tmp_path, monkeypatch):
    host.running()

    def act() -> None:
        land(flow_repo, tmp_path)
        host.conflicts()
        host.passed()

    during_checks(monkeypatch, host.forge_class, act)
    no_fetch(monkeypatch)
    run, status = feature(flow_repo)
    assert status == "done", run.state["waiting"]
    assert not flow_repo.events(run, "ci_synced")
    event = ready_event(flow_repo, run)
    assert (event["conflicts"], event["conflict_reason"]) == (True, "unfetched")


def test_past_the_limit_the_pr_is_ready_and_flagged(flow_repo, host, notified, tmp_path, monkeypatch):
    flow_repo.cfg.ci["sync_rounds"] = 0
    host.running()

    def act() -> None:
        notified.clear()
        land(flow_repo, tmp_path)
        host.conflicts()
        host.passed()

    during_checks(monkeypatch, host.forge_class, act)
    run, status = feature(flow_repo)
    assert status == "done", run.state["waiting"]
    assert not flow_repo.events(run, "ci_synced")
    assert_flagged(flow_repo, run, notified, "limit", SHARED)


def test_a_reserved_file_is_left_and_flagged(flow_repo, host, notified, tmp_path, monkeypatch):
    host.running()

    def act() -> None:
        notified.clear()
        land(flow_repo, tmp_path, "uv.lock")
        host.conflicts()
        host.passed()

    during_checks(monkeypatch, host.forge_class, act)
    run, status = feature(flow_repo, "uv.lock")
    assert status == "done", run.state["waiting"]
    assert not flow_repo.events(run, "ci_synced")
    assert_flagged(flow_repo, run, notified, "human_only", "uv.lock")
