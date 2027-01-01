"""`AzureForge.checks` while the pull request conflicts (issue-339, section 5): a build that already started counts only
when it is proven to be for the pull request's head, and Azure starts no new one."""

from __future__ import annotations

import json

import pytest
import test_forge_azure
from fake_ado import BUILD_FIRST, SENTINEL
from test_forge_azure import BUILD_URL, BUILDS, EVALUATIONS, STATUSES, URL, build_path

from agentflow import azure_checks, forge
from agentflow.forge import Check

azure = test_forge_azure.azure  # the fixture: one Azure Repos repository served by the fake

OLD = "b" * 40  # a commit that is not the head `add_pr` gives a pull request
SCAN = Check("ext/scan", "pass", "")


def named(sha: str) -> str:
    return json.dumps({"system.pullRequest.sourceCommitId": sha})


def started(azure, *others: str):
    """A conflicting pull request whose build of the policy `ci` (and of each of `others`) has started and not ended:
    the forge, and the policies' prefixes. The next read of the evaluations ends the builds with `succeeded`."""
    azure.add_pr(mergeStatus="conflicts")
    prefixes = [azure.state.add_policy(name, definition=7 + index) for index, name in enumerate(("ci", *others))]
    found = azure.forge()
    found.policies(azure.root, URL)  # makes the builds; reads none of them
    return found, prefixes


def test_started_builds_are_returned_during_a_conflict(azure):
    azure.add_pr(mergeStatus="conflicts")
    azure.state.add_policy("ci")
    azure.state.post_status(7, "ext", "scan", "succeeded")
    found = azure.forge()
    assert found.checks(azure.root, URL) == [Check("ci", "pending", BUILD_URL % BUILD_FIRST), SCAN]
    assert azure.paths("GET").count(build_path(BUILD_FIRST)) == 1  # read for its proof while it runs
    assert found.checks(azure.root, URL) == [Check("ci", "pass", BUILD_URL % BUILD_FIRST), SCAN]


def test_a_policy_with_no_build_gives_none(azure):
    found, _ = started(azure, "docs")
    azure.state._evaluations_of(7)[1].update(status="queued", build=None)
    azure.state.post_status(7, "ext", "scan", "succeeded")
    assert found.checks(azure.root, URL) is None


def test_an_expired_build_gives_none(azure):
    found, (ci,) = started(azure)
    azure.state.builds[BUILD_FIRST].update(status="completed", result="succeeded")
    azure.state.evaluate(ci, 7, "approved", expired=True)
    assert found.checks(azure.root, URL) is None


@pytest.mark.parametrize("ended", [False, True], ids=["running", "ended"])
def test_a_build_for_another_commit_gives_none(azure, ended):
    found, (ci,) = started(azure)
    if not ended:
        azure.state.evaluate(ci, 7, "queued")  # an evaluation that has a build and has not ended
    azure.state.builds[BUILD_FIRST]["parameters"] = named(OLD)
    assert found.checks(azure.root, URL) is None
    assert build_path(BUILD_FIRST) in azure.paths("GET")


@pytest.mark.parametrize(
    "parameters",
    [None, 7, "", "{", "[]", "{}", named("x"), "[" * 5000, "x" * (azure_checks.PARAMETERS_MAX + 1)],
    ids=["null", "number", "empty", "cut", "list", "no-key", "not-a-sha", "deep", "oversized"],
)
def test_malformed_parameters_give_none(azure, parameters):
    found, _ = started(azure)
    azure.state.builds[BUILD_FIRST]["parameters"] = parameters
    assert found.checks(azure.root, URL) is None


@pytest.mark.parametrize("ended", [False, True], ids=["running", "ended"])
def test_a_build_that_cannot_be_read_gives_none(azure, ended):
    found, (ci,) = started(azure)
    if not ended:
        azure.state.evaluate(ci, 7, "queued")
    azure.ado.reply("GET", build_path(BUILD_FIRST), 500, {"message": f"down {SENTINEL}"})
    assert found.checks(azure.root, URL) is None


def test_a_policy_that_does_not_apply_is_ignored(azure):
    found, (_, docs) = started(azure, "docs")
    azure.state.evaluate(docs, 7, "notApplicable")
    azure.state.builds[BUILD_FIRST + 1]["parameters"] = named(OLD)
    assert found.checks(azure.root, URL) == [
        Check("ci", "pass", BUILD_URL % BUILD_FIRST),
        Check("docs", "skipping", BUILD_URL % (BUILD_FIRST + 1)),
    ]


def test_a_pr_with_no_head_commit_gives_none(azure):
    azure.add_pr(mergeStatus="conflicts", lastMergeSourceCommit=None)
    azure.state.add_policy("ci")
    azure.state.post_status(7, "ext", "scan", "succeeded")
    assert azure.forge().checks(azure.root, URL) is None
    assert EVALUATIONS not in azure.paths("GET") and STATUSES not in azure.paths("GET")


def test_no_running_build_is_read_without_a_conflict(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    assert azure.forge().checks(azure.root, URL) == [Check("ci", "pending", BUILD_URL % BUILD_FIRST)]
    assert not [p for p in azure.paths("GET") if p.startswith(BUILDS)]


def policy(kind: str = "build", state: str = "pass", expired: bool = False, build: int | None = 1) -> forge.Policy:
    return forge.Policy("e", kind, "ci", state, True, expired, build)


@pytest.mark.parametrize(
    "policies, proven, expected",
    [
        ([], set(), True),
        ([policy(kind="status", build=None), policy(kind="other", build=None)], set(), True),
        ([policy(state="skipping", build=None)], set(), True),
        ([policy(state="pending")], {1}, True),
        ([policy(build=None)], {1}, False),
        ([policy(expired=True)], {1}, False),
        ([policy(build=2)], {1}, False),
        ([policy(), policy(build=2)], {1}, False),
        (None, set(), False),
    ],
    ids=["none", "no-build-policy", "skipping", "running", "no-build", "expired", "unproven", "one-of-two", "odd-input"],
)
def test_all_proven(policies, proven, expected):
    assert azure_checks.all_proven(policies, proven) is expected
