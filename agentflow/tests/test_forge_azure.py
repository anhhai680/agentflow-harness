"""`AzureForge`: resolution, URLs, links, reads and the methods A3 leaves unbuilt (issue-157, slice A3, C2 and C6)."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs

import pytest
from conftest import user_config_file
from fake_ado import BUILD_FIRST, OTHER_USER, PROJECT_ID, REPO_ID, SENTINEL, USER_ID, FakeAdo, leaks
from fake_ado import env as ado_env

from agentflow import ado_auth, ado_http, azure_checks, ci_evidence, forge_azure, integrations, integrations_run, pr_fit
from agentflow.forge import AZURE_REPOS, Check, CommitChecks, HostError, MergeState, MergeTimeout, PrRef, Remote, Requeue
from agentflow.forge_azure import AzureForge, forge_for

TOKEN_ENV = "AGENTFLOW_ADO_TEST_PAT"
ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/repo"
URL = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7"
PR_PATH = f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/pullrequests/7"
REPO_PATH = "/contoso/Fabrikam/_apis/git/repositories/repo"
EVALUATIONS = "/contoso/Fabrikam/_apis/policy/evaluations"
STATUSES = PR_PATH + "/statuses"
BUILD_URL = "https://dev.azure.com/contoso/Fabrikam/_build/results?buildId=%d"
OTHER_URL = "https://dev.azure.com/other/Fabrikam/_git/repo/pullrequest/7"
SHA = "a" * 40  # the head `add_pr` gives a pull request
BUILDS = "/contoso/Fabrikam/_apis/build/builds"
COMMIT_STATUSES = f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/commits/{SHA}/statuses"
LOG_FAILED = "(Azure DevOps could not give this log: "


def build_path(number: int) -> str:
    return f"/contoso/Fabrikam/_apis/build/builds/{number}"
CONNECTION = f"  connections:\n    - url: https://dev.azure.com/contoso/Fabrikam\n      token: env:{TOKEN_ENV}\n      git_auth: pat\n"


class Azure:
    """One Azure Repos repository served by the fake, and the texts its errors held (a leak is checked at the end)."""

    def __init__(self, ado: FakeAdo, state, root: Path) -> None:
        self.ado, self.state, self.root = ado, state, root
        self.origin = ORIGIN
        self.token_calls = 0
        self.texts: list[str] = []
        self.cfg = SimpleNamespace(
            hosts=integrations.Hosts(AZURE_REPOS, "github"),
            merged={},
            ci={"poll_s": 0, "timeout_min": 1},
            project=SimpleNamespace(fork_from="main"),
        )

    def forge(self) -> AzureForge:
        return forge_for(self.root, self.cfg)

    def add_pr(self, number: int = 7, **fields) -> dict:
        pr = {
            "pullRequestId": number,
            "status": "active",
            "isDraft": False,
            "title": "A title",
            "description": "",
            "sourceRefName": "refs/heads/flow/x",
            "targetRefName": "refs/heads/main",
            "lastMergeSourceCommit": {"commitId": "a" * 40},
            "mergeStatus": "succeeded",
        }
        pr.update(fields)
        self.state.prs[number] = pr
        return pr

    def fails(self, call, *args) -> HostError:
        """Run `call`, which must raise a `HostError`; keep its text for the leak check."""
        with pytest.raises(HostError) as raised:
            call(*args)
        self.texts.append(str(raised.value))
        return raised.value

    def paths(self, method: str) -> list[str]:
        return [r["path"] for r in self.ado.requests if r["method"] == method]


@pytest.fixture
def azure(tmp_path, monkeypatch):
    user_config_file().write_text(
        f"github:\n  enabled: true\nazure_devops:\n  enabled: true\n{CONNECTION}", encoding="utf-8"
    )
    monkeypatch.setenv(TOKEN_ENV, SENTINEL)
    with FakeAdo() as ado:
        for name, value in ado_env(ado).items():
            monkeypatch.setenv(name, value)
        state = ado.repos()
        root = tmp_path / "repo"
        root.mkdir()
        found = Azure(ado, state, root)
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: found.origin)
        monkeypatch.setattr(forge_azure, "_REPO_IDS", {})
        monkeypatch.setattr(forge_azure, "_USER_IDS", {})
        monkeypatch.setattr(forge_azure, "_PROJECT_IDS", {})
        real = ado_auth.token

        def spy(conn):
            found.token_calls += 1
            return real(conn)

        monkeypatch.setattr(ado_auth, "token", spy)
        yield found
        files = [p.read_text(encoding="utf-8", errors="replace") for p in tmp_path.rglob("*") if p.is_file()]
        assert not leaks(found.texts, files)


# ------------------------------------------------------------------ construction and links


def test_forge_for_does_nothing_at_construction(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("construction must do nothing")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(ado_auth, "token", boom)
    monkeypatch.setattr(ado_http, "request", boom)
    cfg = SimpleNamespace(hosts=integrations.Hosts(AZURE_REPOS, "github"), merged={})
    found = forge_for(tmp_path, cfg)
    assert isinstance(found, AzureForge) and found.name == "azure_repos"
    assert found.pr_url_pattern().fullmatch(URL)
    assert found.pr_ref(URL) == PrRef("7", URL)


@pytest.mark.parametrize(
    "url",
    [
        "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7",
        "https://contoso.visualstudio.com/Fabrikam/_git/repo/pullrequest/7",
        "https://contoso.visualstudio.com/DefaultCollection/Fabrikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/My%20Project/_git/repo/pullrequest/7",
    ],
)
def test_pr_url_pattern_accepts_both_forms(url):
    assert forge_azure.PR_URL.fullmatch(url)


@pytest.mark.parametrize(
    "url",
    [
        "http://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7",
        "https://evil.example/contoso/Fabrikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/../Fabrikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/./_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/Fabrikam/_git/..//pullrequest/7",
        "https://dev.azure.com/con%2ftoso/Fabrikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/Fab%2Frikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/Fabrikam/_git/re%5cpo/pullrequest/7",
        "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7/x",
        "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/0",
        "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/1234567890",
        "https://Contoso.visualstudio.com/Fabrikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/" + "p" * 129 + "/_git/repo/pullrequest/7",
    ],
)
def test_pr_url_pattern_refuses_hostile_urls(url):
    assert forge_azure.PR_URL.fullmatch(url) is None


def test_pr_ref_mirrors_github(tmp_path):
    found = AzureForge(tmp_path, SimpleNamespace())
    assert found.pr_ref(URL) == PrRef("7", URL)
    assert found.pr_ref("https://evil.example/x/pullrequest/7") == PrRef("7", "")
    assert found.pr_ref("https://dev.azure.com/contoso/Fabrikam/_git/repo") is None
    assert found.pr_ref("https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7/x") is None


# ------------------------------------------------------------------ resolution


@pytest.mark.parametrize(
    "url",
    [
        "https://dev.azure.com/other/Fabrikam/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/Other/_git/repo/pullrequest/7",
        "https://dev.azure.com/contoso/Fabrikam/_git/other/pullrequest/7",
        "https://dev.azure.com/contoso/Fab%2Frikam/_git/repo/pullrequest/7",
        "https://github.com/acme/repo/pull/7",
        "https://contoso.visualstudio.com/Fabrikam/_git/repo/pullrequest/7",
    ],
)
def test_url_checks_before_any_token_or_request(azure, url):
    found = azure.forge()
    wt = azure.root
    for call in (
        lambda: found.pr_head(wt, url),
        lambda: found.pr_merge_state(wt, url),
        lambda: found.mark_ready(wt, url),
        lambda: found.comment(wt, url, "hello"),
    ):
        assert str(azure.fails(call)) == forge_azure.OTHER_REPO_URL
    assert azure.ado.requests == []
    assert azure.token_calls == 0


def test_the_same_url_in_other_casing_is_accepted(azure):
    azure.add_pr()
    url = "https://dev.azure.com/CONTOSO/fabrikam/_git/REPO/pullrequest/7"
    assert azure.forge().pr_head(azure.root, url) == "a" * 40


def test_not_an_azure_origin(azure):
    azure.origin = "https://github.com/acme/repo.git"
    assert str(azure.fails(azure.forge().pr_head, azure.root, URL)) == forge_azure.NOT_AZURE_ORIGIN
    azure.origin = "not a url"
    assert str(azure.fails(azure.forge().mark_ready, azure.root, URL)) == forge_azure.NOT_AZURE_ORIGIN
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_no_connection(azure):
    user_config_file().write_text(
        "github:\n  enabled: true\nazure_devops:\n  enabled: true\n  connections: []\n", encoding="utf-8"
    )
    assert str(azure.fails(azure.forge().pr_head, azure.root, URL)) == integrations.NO_CONNECTION_LINE
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_repo_guid_is_cached_and_checked(azure):
    azure.add_pr()
    found = azure.forge()
    found.pr_head(azure.root, URL)
    found.pr_head(azure.root, URL)
    assert azure.paths("GET").count(REPO_PATH) == 1
    # a reply whose id is not a GUID is refused, and caches nothing
    forge_azure._REPO_IDS.clear()
    azure.ado.reply("GET", REPO_PATH, 200, {"id": "not-a-guid"})
    error = azure.fails(found.pr_head, azure.root, URL)
    assert str(error) == ado_http.MESSAGES["refused"]
    assert forge_azure._REPO_IDS == {}


# ------------------------------------------------------------------ reads


def test_pr_head(azure):
    found = azure.forge()
    azure.add_pr()
    assert found.pr_head(azure.root, URL) == "a" * 40
    azure.state.prs[7]["lastMergeSourceCommit"] = {"commitId": "b" * 39}
    assert found.pr_head(azure.root, URL) == ""
    del azure.state.prs[7]["lastMergeSourceCommit"]
    assert found.pr_head(azure.root, URL) == ""


@pytest.mark.parametrize(
    "status, state",
    [("active", "OPEN"), ("completed", "MERGED"), ("abandoned", "CLOSED")],
)
@pytest.mark.parametrize(
    "merge_status, mergeable",
    [
        ("succeeded", "MERGEABLE"),
        ("conflicts", "CONFLICTING"),
        ("notSet", "UNKNOWN"),
        ("queued", "UNKNOWN"),
        ("rejectedByPolicy", "UNKNOWN"),
        ("failure", "UNKNOWN"),
        (None, "UNKNOWN"),
    ],
)
def test_pr_merge_state_mapping(azure, status, state, merge_status, mergeable):
    pr = azure.add_pr(status=status)
    if merge_status is None:
        del pr["mergeStatus"]
    else:
        pr["mergeStatus"] = merge_status
    expected = MergeState(mergeable, "UNKNOWN", "a" * 40, "A title", 7, state, False, "flow/x")
    assert azure.forge().pr_merge_state(azure.root, URL) == expected


def test_pr_merge_state_draft_and_branch(azure):
    pr = azure.add_pr(isDraft=True)
    found = azure.forge()
    assert found.pr_merge_state(azure.root, URL).draft is True
    del pr["isDraft"]
    assert found.pr_merge_state(azure.root, URL).draft is False
    pr["sourceRefName"] = "refs/pull/1/merge"
    assert found.pr_merge_state(azure.root, URL).branch == ""
    del pr["sourceRefName"]
    assert found.pr_merge_state(azure.root, URL).branch == ""


@pytest.mark.parametrize(
    "field, value",
    [
        ("pullRequestId", True),
        ("pullRequestId", "7"),
        ("pullRequestId", 8),
        ("status", "weird"),
        ("status", ["active"]),
        ("status", {"active": 1}),
        ("status", 1),
        ("mergeStatus", "odd"),
        ("mergeStatus", ["succeeded"]),
        ("mergeStatus", {"succeeded": 1}),
        ("mergeStatus", 1),
        ("title", 5),
        ("isDraft", "yes"),
        ("lastMergeSourceCommit", {"commitId": "c" * 39}),
    ],
)
def test_pr_merge_state_strict_checks(azure, field, value):
    azure.add_pr()[field] = value
    error = azure.fails(azure.forge().pr_merge_state, azure.root, URL)
    assert str(error) == ado_http.MESSAGES["refused"]


def test_pr_mergeable_never_raises(azure):
    azure.add_pr()
    found = azure.forge()
    assert found.pr_mergeable(azure.root, URL) == "MERGEABLE"
    azure.ado.once("GET", PR_PATH, 500, {"message": "down"})
    assert found.pr_mergeable(azure.root, URL) == "UNKNOWN"
    azure.ado.once("GET", PR_PATH, 200, "<html>not json</html>")
    assert found.pr_mergeable(azure.root, URL) == "UNKNOWN"
    assert found.pr_mergeable(azure.root, URL) == "MERGEABLE"  # both one-shot replies are spent
    other = "https://dev.azure.com/other/Fabrikam/_git/repo/pullrequest/7"
    assert found.pr_mergeable(azure.root, other) == "UNKNOWN"
    # a reply that is valid JSON but holds unhashable values is still UNKNOWN, never a TypeError
    for field in ("status", "mergeStatus"):
        for value in (["x"], {"x": 1}):
            azure.state.prs[7][field] = value
            assert found.pr_mergeable(azure.root, URL) == "UNKNOWN"
        azure.add_pr()


# ------------------------------------------------------------------ writes


def test_mark_ready_patches_is_draft_false(azure):
    azure.add_pr(isDraft=True)
    azure.forge().mark_ready(azure.root, URL)
    patches = [r for r in azure.ado.requests if r["method"] == "PATCH"]
    assert [r["path"] for r in patches] == [PR_PATH]
    assert json.loads(patches[0]["body"]) == {"isDraft": False}
    assert azure.state.prs[7]["isDraft"] is False


def test_comment_posts_a_plain_thread(azure):
    azure.add_pr()
    azure.forge().comment(azure.root, URL, "merged by hand")
    posts = [r for r in azure.ado.requests if r["method"] == "POST"]
    assert [r["path"] for r in posts] == [PR_PATH + "/threads"]
    body = json.loads(posts[0]["body"])
    assert "properties" not in body
    assert [c["content"] for c in body["comments"]] == ["merged by hand"]
    assert [c["content"] for c in azure.state.threads[7][0]["comments"]] == ["merged by hand"]


# ------------------------------------------------------------------ CI: policies, checks, requeue, publish (A4)


def test_project_id_comes_from_the_repository_get(azure):
    azure.add_pr()
    found = azure.forge()
    assert found.policies(azure.root, URL) is None
    assert found.policies(azure.root, URL) is None
    assert azure.paths("GET").count(REPO_PATH) == 1
    assert forge_azure._PROJECT_IDS == {next(iter(forge_azure._REPO_IDS)): PROJECT_ID}
    # a reply with no project id is refused for a CI read, but A3's calls do not need it
    forge_azure._REPO_IDS.clear()
    forge_azure._PROJECT_IDS.clear()
    azure.ado.reply("GET", REPO_PATH, 200, {"id": REPO_ID})
    assert found.pr_head(azure.root, URL) == "a" * 40
    assert str(azure.fails(found.policies, azure.root, URL)) == ado_http.MESSAGES["refused"]


def test_policies_maps_evaluations(azure):
    azure.add_pr()
    build = azure.state.add_policy("ci", kind="build")
    azure.state.add_policy("lint", kind="status", blocking=False)
    azure.state.add_policy("reviewers", kind="reviewer")
    rows = azure.forge().policies(azure.root, URL)
    assert [(p.name, p.kind, p.state, p.blocking) for p in rows] == [
        ("ci", "build", "pending", True),
        ("lint", "status", "pending", False),
        ("reviewers", "other", "pending", True),
    ]
    assert rows[0].evaluation == azure.state.evaluation_id(build, 7)
    assert rows[0].build == BUILD_FIRST and rows[1].build is None
    asked = [r for r in azure.ado.requests if r["path"] == EVALUATIONS]
    assert len(asked) == 1
    assert parse_qs(asked[0]["query"])["artifactId"] == [f"vstfs:///CodeReview/CodeReviewId/{PROJECT_ID}/7"]


def test_policies_reads_settled_builds_only(azure):
    azure.add_pr(isDraft=True)
    azure.state.add_policy("ci")
    found = azure.forge()
    first = found.policies(azure.root, URL)  # a draft's build policy is queued, with no build
    assert (first[0].state, first[0].build) == ("pending", None)
    found.mark_ready(azure.root, URL)  # publishing starts its build
    running = found.policies(azure.root, URL)
    assert (running[0].state, running[0].build) == ("pending", BUILD_FIRST)
    assert not [p for p in azure.paths("GET") if p.startswith("/contoso/Fabrikam/_apis/build/")]
    settled = found.policies(azure.root, URL)  # the build ended: its `result` is read, once
    assert settled[0].state == "pass"
    assert azure.paths("GET").count(build_path(BUILD_FIRST)) == 1


def test_policies_a_failed_build_read_is_pending_not_a_raise(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    found = azure.forge()
    found.policies(azure.root, URL)  # running
    azure.ado.reply("GET", build_path(BUILD_FIRST), 500, {"message": f"down {SENTINEL}"})
    rows = found.policies(azure.root, URL)  # the evaluation is approved, but its build cannot be read
    assert [(p.state, p.build) for p in rows] == [("pending", BUILD_FIRST)]
    assert azure.paths("GET").count(build_path(BUILD_FIRST)) == 1


def gets_after(azure, since: int) -> list[str]:
    """The GET paths sent after the first `since` requests."""
    return [r["path"] for r in azure.ado.requests[since:] if r["method"] == "GET"]


def test_policies_false_is_one_request(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    found = azure.forge()
    found.pr_head(azure.root, URL)  # resolves the repository GUID once
    before = len(azure.ado.requests)
    state = found.pr_merge_state(azure.root, URL)
    assert state.merge_state == "UNKNOWN"
    assert gets_after(azure, before) == [PR_PATH]


def poll(azure, found, times: int) -> MergeState:
    for _ in range(times):
        state = found.pr_merge_state(azure.root, URL, policies=True)
    return state


@pytest.mark.parametrize(
    "policies, merge_status, polls, expected",
    [
        ([("ci", "build", ("succeeded",))], "succeeded", 2, "CLEAN"),
        ([("ci", "build", ("failed",))], "succeeded", 2, "FAILING"),
        ([("ci", "build", ("succeeded",))], "succeeded", 1, "PENDING"),
        ([("reviewers", "reviewer", ())], "succeeded", 2, "BLOCKED"),
        ([], "succeeded", 1, "CLEAN"),
        ([], "conflicts", 1, "UNKNOWN"),
        ([("ci", "build", ("succeeded",))], "conflicts", 2, "UNKNOWN"),
    ],
)
def test_policies_true_derives_each_word(azure, policies, merge_status, polls, expected):
    azure.add_pr(mergeStatus=merge_status)
    for name, kind, results in policies:
        azure.state.add_policy(name, kind=kind, results=results or ("succeeded",))
    found = azure.forge()
    assert poll(azure, found, polls).merge_state == expected
    # the mergeable word is still the PR's own
    assert found.pr_merge_state(azure.root, URL, policies=True).mergeable == (
        "CONFLICTING" if merge_status == "conflicts" else "MERGEABLE"
    )


def test_policies_true_build_for_other_sha_is_pending(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    found = azure.forge()
    assert poll(azure, found, 1).merge_state == "PENDING"  # the build runs, for the head
    azure.state.builds[BUILD_FIRST]["parameters"] = json.dumps({"system.pullRequest.sourceCommitId": "b" * 40})
    state = found.pr_merge_state(azure.root, URL, policies=True)  # the build ended, but for another commit
    assert state.merge_state == "PENDING"


def test_policies_true_a_build_for_the_head_in_any_case_is_proven(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    found = azure.forge()
    poll(azure, found, 1)
    azure.state.builds[BUILD_FIRST]["parameters"] = json.dumps({"system.pullRequest.sourceCommitId": "A" * 40})
    assert found.pr_merge_state(azure.root, URL, policies=True).merge_state == "CLEAN"


def test_policies_true_reads_each_build_once(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    slow = azure.state.add_policy("slow", definition=8)
    found = azure.forge()
    poll(azure, found, 1)  # both builds run: no build read
    assert not [p for p in azure.paths("GET") if p.startswith(BUILDS)]
    azure.state.evaluate(slow, 7, "queued")  # the second one has not ended
    found.pr_merge_state(azure.root, URL, policies=True)  # the first ends
    reads = [p for p in azure.paths("GET") if p.startswith(BUILDS)]
    assert reads == [build_path(BUILD_FIRST)]


def test_policies_true_failed_evaluations_read_is_unknown(azure):
    azure.add_pr()
    azure.state.add_policy("ci")
    found = azure.forge()
    azure.ado.once("GET", EVALUATIONS, 500, {"message": f"down {SENTINEL}"})
    state = found.pr_merge_state(azure.root, URL, policies=True)
    assert state.merge_state == "UNKNOWN"
    assert (state.number, state.state, state.head) == (7, "OPEN", SHA)


@pytest.mark.parametrize("fields", [{"isDraft": True}, {"status": "completed"}, {"status": "abandoned"}])
def test_policies_true_draft_or_closed_reads_nothing_more(azure, fields):
    azure.add_pr(**fields)
    azure.state.add_policy("ci")
    found = azure.forge()
    found.pr_head(azure.root, URL)
    before = len(azure.ado.requests)
    assert found.pr_merge_state(azure.root, URL, policies=True).merge_state == "UNKNOWN"
    assert gets_after(azure, before) == [PR_PATH]


def test_policies_and_checks_replies_unchanged(azure):
    azure.add_pr()
    azure.state.add_policy("ci", results=("failed",))
    azure.state.add_policy("lint", kind="status", blocking=False)
    azure.state.add_policy("reviewers", kind="reviewer")
    azure.state.post_status(7, "ext", "scan", "succeeded", "https://scan.example/1")
    found = azure.forge()
    scan = Check("ext/scan", "pass", "https://scan.example/1")
    first = found.policies(azure.root, URL)
    assert [(p.name, p.kind, p.state, p.blocking, p.build) for p in first] == [
        ("ci", "build", "pending", True, BUILD_FIRST),
        ("lint", "status", "pending", False, None),
        ("reviewers", "other", "pending", True, None),
    ]
    assert found.checks(azure.root, URL) == [Check("ci", "fail", BUILD_URL % BUILD_FIRST), scan]
    assert [(p.name, p.state) for p in found.policies(azure.root, URL)] == [
        ("ci", "fail"),
        ("lint", "pending"),
        ("reviewers", "pending"),
    ]


def test_policies_none_when_none_listed(azure):
    azure.add_pr()
    assert azure.forge().policies(azure.root, URL) is None


def test_checks_none_without_policies_or_statuses(azure):
    azure.add_pr()
    assert azure.forge().checks(azure.root, URL) is None


def test_checks_none_with_only_reviewer_and_unposted_status_policies(azure):
    azure.add_pr()
    azure.state.add_policy("reviewers", kind="reviewer")  # not a check
    azure.state.add_policy("lint", kind="status")  # a status-check policy with no posted status is not one either
    assert azure.forge().checks(azure.root, URL) is None


def test_checks_none_on_conflicts(azure):
    azure.add_pr(mergeStatus="conflicts")
    azure.state.add_policy("ci")
    azure.state.post_status(7, "ext", "scan", "succeeded")
    assert azure.forge().checks(azure.root, URL) is None
    assert EVALUATIONS not in azure.paths("GET") and STATUSES not in azure.paths("GET")


def test_checks_maps_builds_and_statuses(azure):
    azure.add_pr()
    azure.state.add_policy("ci", results=("failed",))
    azure.state.add_policy("lint", kind="status")
    azure.state.add_policy("reviewers", kind="reviewer")
    azure.state.post_status(7, "ext", "scan", "succeeded", "https://scan.example/1")
    found = azure.forge()
    scan = Check("ext/scan", "pass", "https://scan.example/1")
    assert found.checks(azure.root, URL) == [Check("ci", "pending", BUILD_URL % BUILD_FIRST), scan]
    assert found.checks(azure.root, URL) == [Check("ci", "fail", BUILD_URL % BUILD_FIRST), scan]
    # one PR read, one evaluations read, one statuses read and (the build had ended) one build read, per poll at most
    gets = azure.paths("GET")
    assert gets.count(PR_PATH) == 2 and gets.count(EVALUATIONS) == 2 and gets.count(STATUSES) == 2
    assert gets.count(build_path(BUILD_FIRST)) == 1


@pytest.mark.parametrize("path", [PR_PATH, EVALUATIONS, STATUSES])
def test_checks_raises_on_failed_reads(azure, path):
    azure.add_pr()
    azure.state.add_policy("ci")
    azure.ado.reply("GET", path, 500, {"message": f"secret reply {SENTINEL}"})
    error = azure.fails(azure.forge().checks, azure.root, URL)
    assert str(error) == ado_http.MESSAGES["server"]
    assert "secret reply" not in str(error)


def test_requeue_verdicts(azure):
    azure.add_pr()
    prefix = azure.state.add_policy("ci")
    found = azure.forge()
    found.policies(azure.root, URL)  # the evaluation exists, with its first build
    evaluation = azure.state.evaluation_id(prefix, 7)
    azure.state.refuse(evaluation, 400, 403, 409, 429, 503, 0)
    got = [found.requeue(azure.root, URL, evaluation) for _ in range(6)]
    assert got == [
        Requeue("refused", 400),
        Requeue("refused", 403),
        Requeue("refused", 409),
        Requeue("retry", 429),
        Requeue("retry", 503),
        Requeue("retry", None),
    ]
    assert len(azure.state.builds) == 1
    assert found.requeue(azure.root, URL, evaluation) == Requeue("queued", None)
    assert sorted(azure.state.builds) == [BUILD_FIRST, BUILD_FIRST + 1]
    patches = [r for r in azure.ado.requests if r["method"] == "PATCH" and r["path"].endswith(evaluation)]
    assert {r["path"] for r in patches} == {f"{EVALUATIONS}/{evaluation}"} and patches[-1]["body"] == ""
    azure.state.refuse(evaluation, 401)
    azure.fails(found.requeue, azure.root, URL, evaluation)


def test_requeue_non_guid_sends_nothing(azure):
    azure.add_pr()
    for bad in ("../x", "", "7", "a" * 36):
        assert azure.forge().requeue(azure.root, URL, bad) == Requeue("refused", None)
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_publish_wip_and_mark_ready_bodies(azure):
    azure.add_pr(isDraft=True)
    found = azure.forge()
    found.publish_wip(azure.root, URL, "[WIP] feature: demo")
    assert (azure.state.prs[7]["isDraft"], azure.state.prs[7]["title"]) == (False, "[WIP] feature: demo")
    found.mark_ready(azure.root, URL, title="feature: demo")
    found.mark_ready(azure.root, URL)
    bodies = [json.loads(r["body"]) for r in azure.ado.requests if r["method"] == "PATCH"]
    assert bodies == [
        {"isDraft": False, "title": "[WIP] feature: demo"},
        {"isDraft": False, "title": "feature: demo"},
        {"isDraft": False},
    ]
    azure.ado.reply("PATCH", PR_PATH, 500, {"message": f"down {SENTINEL}"})
    azure.fails(found.publish_wip, azure.root, URL, "[WIP] x")
    azure.fails(found.mark_ready, azure.root, URL)


def test_rerun_needs_pr(azure):
    assert forge_azure.RERUN_NEEDS_PR == "On Azure Repos a build is run again through its pull request's policy, not by its check."
    error = azure.fails(azure.forge().rerun, azure.root, [Check("ci", "fail")])
    assert str(error) == forge_azure.RERUN_NEEDS_PR
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_ci_calls_refuse_other_repo_url(azure):
    azure.add_pr()
    found = azure.forge()
    evaluation = azure.state.evaluation_id("00000001", 7)
    for call in (
        lambda: found.checks(azure.root, OTHER_URL),
        lambda: found.policies(azure.root, OTHER_URL),
        lambda: found.requeue(azure.root, OTHER_URL, evaluation),
        lambda: found.publish_wip(azure.root, OTHER_URL, "[WIP] x"),
        lambda: found.mark_ready(azure.root, OTHER_URL, title="x"),
    ):
        assert str(azure.fails(call)) == forge_azure.OTHER_REPO_URL
    assert azure.ado.requests == [] and azure.token_calls == 0


# ------------------------------------------------------------------ CI evidence of a commit: checks_at (A4)


def draft(azure: Azure, *policies: tuple[str, int]) -> None:
    """A draft pull request 7 (its policies start no build of their own) with build policies `(name, definition)`."""
    azure.add_pr(isDraft=True)
    for name, definition in policies:
        azure.state.add_policy(name, definition=definition)


def build_row(number: int, name: str, conclusion: str | None = "success", status: str = "completed") -> dict:
    link = azure_checks.build_link(Remote.parse(ORIGIN), number)
    return {"id": number, "name": name, "status": status, "conclusion": conclusion, "app": "azure-pipelines", "url": link}


def test_checks_at_counts_build_naming_sha(azure):
    draft(azure, ("ci", 7))
    number = azure.state.add_build(7, definition=7)
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.check_runs == [build_row(number, "ci")]
    assert found.statuses == [] and found.unproven == ()
    assert ci_evidence.judge(found.check_runs, found.statuses, ["ci"]).state == "met"
    asked = [r for r in azure.ado.requests if r["path"] == BUILDS]
    assert len(asked) == 1
    assert {key: values[0] for key, values in parse_qs(asked[0]["query"]).items()} == {
        "api-version": ado_http.API_VERSION,
        "repositoryId": REPO_ID,
        "repositoryType": "TfsGit",
        "branchName": "refs/pull/7/merge",
        "queryOrder": "queueTimeDescending",
        "$top": "50",
    }


def test_checks_at_names_builds_by_definition(azure):
    draft(azure, ("ci", 7), ("lint", 8))
    one = azure.state.add_build(7, definition=7, name="pipeline-seven")
    two = azure.state.add_build(7, definition=8, name="pipeline-eight")
    nine = azure.state.add_build(7, definition=9, name="Nine\n")  # no policy names definition 9
    rows = azure.forge().checks_at(azure.root, SHA, url=URL).check_runs
    assert {row["id"]: row["name"] for row in rows} == {one: "ci", two: "lint", nine: "Nine"}


def test_checks_at_other_sha_left_out(azure):
    draft(azure, ("ci", 7))
    azure.state.add_build(7, parameters=json.dumps({"system.pullRequest.sourceCommitId": "b" * 40}))
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.check_runs == [] and found.unproven == ()


def test_checks_at_unproven(azure):
    draft(azure)
    add = azure.state.add_build
    add(7, name="a", parameters=None)
    add(7, name="b", parameters="not json")
    add(7, name="c", parameters="x" * (1 << 20))
    add(7, name="d", parameters="[" * 10_000 + "]" * 10_000)
    add(7, name="a", parameters="not json")  # the same name again: reported once
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.check_runs == []
    assert found.unproven == ("a", "d", "c", "b")  # newest build first, each name once
    # a named check that only such builds ran is never counted
    assert ci_evidence.judge(found.check_runs, found.statuses, ["a"]).state == "missing"


def test_checks_at_unproven_is_cut_at_twenty(azure):
    draft(azure)
    for index in range(25):
        azure.state.add_build(7, name=f"p{index}", parameters=None)
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.unproven == tuple(f"p{index}" for index in range(24, 4, -1))


def test_checks_at_result_words(azure):
    draft(azure)
    ids = {
        word: azure.state.add_build(7, definition=index, result=word, name=word)
        for index, word in enumerate(("partiallySucceeded", "failed", "canceled"), start=20)
    }
    running = azure.state.add_build(7, definition=30, result=None, name="running")
    rows = {row["name"]: row for row in azure.forge().checks_at(azure.root, SHA, url=URL).check_runs}
    for word, number in ids.items():
        assert rows[word] == build_row(number, word, conclusion=word)
        assert ci_evidence.judge(list(rows.values()), [], [word]).state == "failed"
    assert (rows["running"]["status"], rows["running"]["id"]) == ("inProgress", running)
    assert ci_evidence.judge([rows["running"]], [], ["running"]).state == "pending"


def test_checks_at_commit_statuses(azure):
    draft(azure)
    target = "https://scan.example/1"
    for state in ("succeeded", "failed", "error", "pending", "notSet", "notApplicable"):
        azure.state.commit_status(SHA, "ext", f"s-{state}", state, target if state == "succeeded" else "http://x")
    azure.state.commit_status("b" * 40, "ext", "other-commit", "succeeded")  # another commit's status
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.statuses == [
        {"id": 1, "context": "ext/s-succeeded", "state": "success", "url": target},
        {"id": 2, "context": "ext/s-failed", "state": "failure", "url": ""},
        {"id": 3, "context": "ext/s-error", "state": "error", "url": ""},
        {"id": 4, "context": "ext/s-pending", "state": "pending", "url": ""},
        {"id": 5, "context": "ext/s-notSet", "state": "pending", "url": ""},
    ]
    assert found.check_runs == []
    assert COMMIT_STATUSES in azure.paths("GET") and STATUSES not in azure.paths("GET")
    assert ci_evidence.judge([], found.statuses, ["ext/s-succeeded"]).state == "met"
    assert ci_evidence.judge([], found.statuses, ["ext/s-error"]).state == "failed"


def test_checks_at_hostile_commit_status_rows_are_left_out(azure):
    draft(azure)
    good = {"id": 9, "state": "succeeded", "context": {"genre": "ext", "name": "scan"}, "targetUrl": ""}
    rows = [
        {**good, "id": 1, "state": []},
        {**good, "id": 2, "state": {}},
        {**good, "id": 3, "state": None},
        {**good, "id": 4, "state": "bogus"},
        {key: value for key, value in good.items() if key != "id"},
        {**good, "id": "5"},
        {**good, "id": 6, "context": []},
        None,
        "x",
        [],
        good,
    ]
    azure.ado.reply("GET", COMMIT_STATUSES, 200, {"value": rows, "count": len(rows)})
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.statuses == [{"id": 9, "context": "ext/scan", "state": "success", "url": ""}]


@pytest.mark.parametrize(
    "path, builds, statuses",
    [(BUILDS, True, False), (EVALUATIONS, True, False), (COMMIT_STATUSES, False, True)],
)
def test_checks_at_failed_sides(azure, path, builds, statuses):
    draft(azure, ("ci", 7))
    azure.state.add_build(7)
    azure.state.commit_status(SHA, "ext", "scan", "succeeded")
    azure.ado.reply("GET", path, 500, {"message": f"down {SENTINEL}"})
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert (found.check_runs is None) == builds and (found.statuses is None) == statuses
    assert found.unproven == ()
    if builds:
        assert found.statuses == [{"id": 1, "context": "ext/scan", "state": "success", "url": ""}]
    else:
        assert found.check_runs and found.check_runs[0]["name"] == "ci"


def test_checks_at_a_builds_reply_that_is_not_a_list_is_a_failed_side(azure):
    draft(azure, ("ci", 7))
    azure.ado.reply("GET", BUILDS, 200, {"value": "x"})
    found = azure.forge().checks_at(azure.root, SHA, url=URL)
    assert found.check_runs is None and found.unproven == () and found.statuses == []


@pytest.mark.parametrize("sha", ["a" * 39, "g" * 40, "", "a" * 41, "../" + "a" * 37])
def test_checks_at_no_valid_input_no_request(azure, sha):
    draft(azure, ("ci", 7))
    found = azure.forge()
    assert found.checks_at(azure.root, sha, url=URL) == CommitChecks(None, None, ())
    assert found.checks_at(azure.root, SHA) == CommitChecks(None, None, ())
    assert found.checks_at(azure.root, SHA, url=OTHER_URL) == CommitChecks(None, None, ())
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_checks_at_with_an_unusable_origin_is_none(azure):
    azure.origin = "https://github.com/o/r.git"
    assert azure.forge().checks_at(azure.root, SHA, url=URL) == CommitChecks(None, None, ())
    assert azure.ado.requests == []


def test_job_of(azure):
    found = azure.forge()
    remote = Remote.parse(ORIGIN)
    assert found.job_of(Check("ci", "fail", azure_checks.build_link(remote, 42))) == "42"
    assert found.job_of(Check("ext/scan", "pass")) is None
    assert found.job_of(Check("ext/scan", "pass", "https://scan.example/1")) is None
    assert azure.ado.requests == [] and azure.token_calls == 0


@pytest.mark.parametrize(
    "link",
    [
        "https://dev.azure.com/other/Fabrikam/_build/results?buildId=42",
        "https://dev.azure.com/contoso/Other/_build/results?buildId=42",
        "https://contoso.visualstudio.com/Fabrikam/_build/results?buildId=42",
    ],
)
def test_job_of_refuses_foreign_build_links(azure, link):
    assert azure_checks.build_of(link) == "42"  # in build form, but not this repository's
    assert azure.forge().job_of(Check("ci", "fail", link)) is None
    azure.origin = "https://github.com/o/r.git"  # origin cannot be resolved: still no raise
    assert azure.forge().job_of(Check("ci", "fail", link)) is None
    assert azure.forge().job_of(Check("ci", "fail", "https://dev.azure.com/contoso/Fabrikam/_build/results?buildId=42")) is None
    assert azure.ado.requests == [] and azure.token_calls == 0


# ------------------------------------------------------------------ failed_log (A4)


def log_check(azure: Azure, number: int) -> Check:
    return Check("ci", "fail", azure_checks.build_link(Remote.parse(ORIGIN), number))


def task(index: int, **fields) -> dict:
    record = {"type": "Task", "result": "failed", "name": f"build\n{index}", "log": {"id": 10 + index, "lineCount": 2}}
    record.update(fields)
    return record


def test_failed_log_tail(azure):
    azure.add_pr()
    number = azure.state.add_build(7, result="failed")
    records = [
        {"type": "Job", "result": "failed", "name": "the job", "log": {"id": 99, "lineCount": 1}},
        task(0, result="succeeded", name="passed step"),
        task(1),
        task(2),
        task(3, log={"id": 13, "lineCount": 5000}),
        task(4, log={"id": 14, "lineCount": "many"}),
        task(5),
        task(6),
        task(7),
    ]
    azure.state.timeline(number, records)
    for index in (1, 2, 5, 6, 7):
        azure.state.log(number, 10 + index, [f"line {index}a", f"line {index}b"])
    azure.state.log(number, 13, [f"l{k}" for k in range(1, 5001)])
    azure.state.log(number, 14, ["before", f"token {SENTINEL} after"])
    text = azure.forge().failed_log(azure.root, log_check(azure, number))
    headers = [line for line in text.splitlines() if line.startswith("## ")]
    assert headers == ["## build1", "## build2", "## build3", "## build4", "## build5"]
    assert "the job" not in text and "passed step" not in text and "line 6a" not in text
    assert "line 1a\nline 1b" in text
    assert "l3001" in text and "l5000" in text and "l3000" not in text
    assert "before\ntoken [redacted] after" in text and SENTINEL not in text
    logs = {r["path"].rsplit("/", 1)[1]: parse_qs(r["query"]) for r in azure.ado.requests if "/logs/" in r["path"]}
    assert sorted(logs) == ["11", "12", "13", "14", "15"]
    assert logs["13"]["startLine"] == ["3001"]
    assert "startLine" not in logs["11"] and "startLine" not in logs["14"]
    assert azure.paths("GET").count(build_path(number) + "/timeline") == 1


def test_failed_log_a_failed_log_read_is_one_line_in_its_section(azure):
    azure.add_pr()
    number = azure.state.add_build(7, result="failed")
    azure.state.timeline(number, [task(1), task(2)])
    azure.state.log(number, 12, ["second log"])
    azure.ado.reply("GET", build_path(number) + "/logs/11", 500, {"message": f"down {SENTINEL}"})
    text = azure.forge().failed_log(azure.root, log_check(azure, number))
    assert text == f"## build1\n{LOG_FAILED}{ado_http.MESSAGES['server']})\n## build2\nsecond log"


def test_failed_log_failure_is_one_line(azure):
    azure.add_pr()
    number = azure.state.add_build(7, result="failed")
    azure.ado.reply("GET", build_path(number) + "/timeline", 500, {"message": f"down {SENTINEL}"})
    text = azure.forge().failed_log(azure.root, log_check(azure, number))
    assert text == f"{LOG_FAILED}{ado_http.MESSAGES['server']})"


@pytest.mark.parametrize(
    "reply",
    [
        {"records": "x"},
        {"records": [task(1, log=None)]},
        {"records": [task(1, log={"id": "1/../2", "lineCount": 3})]},
        {"records": [task(1, log={"id": True})]},
        {"records": [task(1, log={"id": -3})]},
        {"records": [None, 5, "x", task(1, log=[])]},
        {"records": [task(1, result="succeeded"), {"type": "Job", "result": "failed", "log": {"id": 1}}]},
        {"records": []},
        {},
    ],
)
def test_failed_log_hostile_timeline(azure, reply):
    azure.add_pr()
    number = azure.state.add_build(7, result="failed")
    azure.ado.reply("GET", build_path(number) + "/timeline", 200, reply)
    text = azure.forge().failed_log(azure.root, log_check(azure, number))
    assert text.startswith(LOG_FAILED) and text.endswith(")") and "\n" not in text
    assert azure.paths("GET") == [build_path(number) + "/timeline"]


def test_failed_log_of_a_check_with_no_build_makes_no_request(azure):
    found = azure.forge()
    for check in (Check("ext/scan", "fail"), Check("ci", "fail", "https://dev.azure.com/other/Fabrikam/_build/results?buildId=3")):
        text = found.failed_log(azure.root, check)
        assert text.startswith(LOG_FAILED) and text.endswith(")") and "\n" not in text
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_failed_log_never_raises_without_a_connection(azure):
    azure.origin = "https://github.com/o/r.git"
    text = azure.forge().failed_log(azure.root, Check("ci", "fail", azure_checks.build_link(Remote.parse(ORIGIN), 5)))
    assert text.startswith(LOG_FAILED)


# ------------------------------------------------------------------ unbuilt methods and messages


def completed(azure, number, source, target="main"):
    azure.add_pr(number, status="completed", sourceRefName=f"refs/heads/{source}", targetRefName=f"refs/heads/{target}")


def search_queries(azure):
    return [parse_qs(r["query"]) for r in azure.ado.requests if r["path"].endswith("/pullrequests")]


def test_merged_branches_lists_completed_into_fork_from(azure):
    completed(azure, 1, "a")
    completed(azure, 2, "b")
    azure.add_pr(3, sourceRefName="refs/heads/c")
    completed(azure, 4, "d", target="dev")
    assert azure.forge().merged_branches(azure.root, 10) == {"a", "b"}


@pytest.mark.parametrize(("limit", "top"), [(0, "1"), (5, "5"), (500, "200")])
def test_merged_branches_caps_top(azure, limit, top):
    azure.forge().merged_branches(azure.root, limit)
    asked = search_queries(azure)[0]
    assert asked["$top"] == [top]
    assert asked["searchCriteria.status"] == ["completed"]
    assert asked["searchCriteria.targetRefName"] == ["refs/heads/main"]


def test_merged_branches_drops_hostile_refs(azure):
    refs = ["refs/heads/../x", "refs/heads/-x", "refs/tags/v1", 7, "refs/heads/" + "a" * 10000, "refs/heads/a//b"]
    rows = [{"sourceRefName": ref} for ref in refs] + ["not a dict", {"sourceRefName": "refs/heads/good/one"}]
    azure.ado.once("GET", f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/pullrequests", 200, {"value": rows})
    assert azure.forge().merged_branches(azure.root, 100) == {"good/one"}


def test_merged_branches_read_failure_raises(azure):
    azure.ado.once("GET", "/contoso/Fabrikam/_apis/git/repositories/" + REPO_ID + "/pullrequests", 500, {"message": SENTINEL})
    azure.fails(azure.forge().merged_branches, azure.root, 5)
    azure.ado.once(
        "GET", "/contoso/Fabrikam/_apis/git/repositories/" + REPO_ID + "/pullrequests", 200, {"value": "nope"}
    )
    azure.fails(azure.forge().merged_branches, azure.root, 5)


def test_branch_merged_true_false(azure):
    completed(azure, 1, "flow/x")
    azure.add_pr(2, sourceRefName="refs/heads/flow/y")
    found = azure.forge()
    assert found.branch_merged(azure.root, "flow/x") is True
    assert found.branch_merged(azure.root, "flow/y") is False
    assert found.branch_merged(azure.root, "flow/z") is False
    asked = search_queries(azure)[0]
    assert asked["searchCriteria.sourceRefName"] == ["refs/heads/flow/x"]
    assert asked["$top"] == ["1"]


@pytest.mark.parametrize("name", ["-x", "a..b", ""])
def test_branch_merged_bad_name_sends_nothing(azure, name):
    assert azure.forge().branch_merged(azure.root, name) is False
    assert azure.ado.requests == []


def test_branch_merged_read_failure_raises(azure):
    azure.ado.once("GET", "/contoso/Fabrikam/_apis/git/repositories/" + REPO_ID + "/pullrequests", 500, {"message": SENTINEL})
    azure.fails(azure.forge().branch_merged, azure.root, "flow/x")


# ------------------------------------------------------------------ merge (A5)

REFUSED = forge_azure.REFUSED_TO_COMPLETE
SHA_UP = "A" * 40


def merge(azure: Azure, **override) -> None:
    args = {"sha": "a" * 40, "method": "squash", "title": "t", "number": 7, "trailer": "trailer"}
    args.update(override)
    azure.forge().merge(azure.root, URL, args["sha"], args["method"], args["title"], args["number"], args["trailer"])


def other_pr(azure: Azure, **fields) -> dict:
    """The pull request as Azure would reply to a poll, with `fields` changed."""
    return {**azure.state.prs[7], **fields}


@pytest.mark.parametrize("method", ["merge", "squash", "rebase"])
def test_merge_sends_exactly_the_completion_body(azure, method):
    azure.add_pr()
    merge(azure, sha=SHA_UP, method=method)
    options = {
        "mergeStrategy": azure_checks.STRATEGIES[method],
        "deleteSourceBranch": False,
        "bypassPolicy": False,
        "transitionWorkItems": False,
    }
    if method != "rebase":
        options["mergeCommitMessage"] = "t (!7)\n\ntrailer"
    assert azure.state.completions == [
        {"status": "completed", "lastMergeSourceCommit": {"commitId": "a" * 40}, "completionOptions": options}
    ]
    assert "autoCompleteSetBy" not in json.dumps(sent(azure, "PATCH", PR_PATH))


@pytest.mark.parametrize("transition", [True, False])
def test_merge_transition_sets_transition_work_items(azure, transition):
    azure.add_pr()
    azure.forge().merge(azure.root, URL, "a" * 40, "squash", "t", 7, "trailer", transition=transition)
    [body] = azure.state.completions
    assert body["completionOptions"]["transitionWorkItems"] is transition
    assert body["completionOptions"]["bypassPolicy"] is False


def test_merge_without_transition_keeps_work_items_alone(azure):
    azure.add_pr()
    merge(azure)
    assert azure.state.completions[-1]["completionOptions"]["transitionWorkItems"] is False


@pytest.mark.parametrize("bad", ["yes", 1, None])
def test_merge_transition_must_be_a_bool(azure, bad):
    with pytest.raises(ValueError):
        azure.forge().merge(azure.root, URL, "a" * 40, "squash", "t", 7, "trailer", transition=bad)
    assert azure.state.completions == []


@pytest.mark.parametrize(
    "override",
    [
        {"method": "octopus"},
        {"sha": "abc"},
        {"sha": "g" * 40},
        {"sha": None},
        {"number": 0},
        {"number": True},
        {"number": "7"},
        {"title": None},
        {"trailer": 3},
    ],
)
def test_merge_refuses_bad_input_before_any_request(azure, override):
    azure.add_pr()
    with pytest.raises(ValueError):
        merge(azure, **override)
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_merge_other_repo_url_sends_nothing(azure):
    azure.add_pr()
    error = azure.fails(azure.forge().merge, azure.root, OTHER_URL, "a" * 40, "squash", "t", 7, "trailer")
    assert str(error) == forge_azure.OTHER_REPO_URL
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_merge_returns_on_completed(azure):
    azure.add_pr()
    azure.state.script_completion(7, reads=2)
    merge(azure)
    assert azure.paths("GET").count(PR_PATH) == 3
    assert azure.state.prs[7]["status"] == "completed"


@pytest.mark.parametrize("word", ["conflicts", "rejectedByPolicy", "failure"])
def test_merge_raises_on_each_failure_word(azure, word):
    azure.add_pr()
    azure.state.script_completion(7, reads=1, end=word)
    assert str(azure.fails(merge, azure)) == REFUSED.format(word=word)


def test_merge_raises_on_an_abandoned_pull_request(azure):
    azure.add_pr()
    azure.ado.once("GET", PR_PATH, 200, other_pr(azure, status="abandoned"))
    assert str(azure.fails(merge, azure)) == REFUSED.format(word="abandoned")


def test_merge_raises_when_the_head_moved(azure):
    azure.add_pr()
    azure.ado.once("GET", PR_PATH, 200, other_pr(azure, lastMergeSourceCommit={"commitId": "b" * 40}))
    assert str(azure.fails(merge, azure)) == REFUSED.format(word="head moved")


def test_merge_checks_completed_before_the_head(azure):
    azure.add_pr()
    done = other_pr(azure, status="completed", lastMergeSourceCommit={"commitId": "b" * 40})
    azure.ado.once("GET", PR_PATH, 200, done)
    merge(azure)


def test_merge_head_compare_is_case_blind(azure):
    azure.add_pr()
    queued = other_pr(azure, lastMergeSourceCommit={"commitId": SHA_UP}, mergeStatus="queued")
    azure.ado.once("GET", PR_PATH, 200, queued)
    merge(azure, sha="a" * 40)
    assert azure.state.prs[7]["status"] == "completed"


def test_merge_refused_patch_is_host_error(azure):
    azure.add_pr()
    azure.state.script_completion(7, refuse=409)
    assert str(azure.fails(merge, azure)) == REFUSED.format(word="refused")
    assert azure.paths("GET").count(PR_PATH) == 0


@pytest.mark.parametrize("cancel", [None, 403])
def test_merge_timeout_withdraws(azure, cancel):
    azure.add_pr()
    azure.cfg.ci["timeout_min"] = 0.001
    azure.state.script_completion(7, end=None, cancel=cancel)
    error = azure.fails(merge, azure)
    assert isinstance(error, MergeTimeout) and str(error) == forge_azure.MERGE_TIMEOUT
    assert error.cancelled is (cancel is None)
    last = azure.ado.requests[-1]
    assert (last["method"], last["path"]) == ("PATCH", PR_PATH)
    assert json.loads(last["body"]) == {"status": "active"}
    assert azure.state.prs[7]["status"] == "active"


def test_merge_poll_read_failures_are_still_queued(azure):
    azure.add_pr()
    azure.state.script_completion(7, reads=0)
    for status in (500, 0, 401):
        azure.ado.once("GET", PR_PATH, status, {"message": f"down {SENTINEL}"})
    merge(azure)  # three failed reads, then the completion is read as done
    assert azure.paths("GET").count(PR_PATH) == 4


def test_merge_reads_failing_to_the_end_withdraw(azure):
    azure.add_pr()
    azure.cfg.ci["timeout_min"] = 0.001
    azure.ado.reply("GET", PR_PATH, 500, {"message": f"down {SENTINEL}"})
    error = azure.fails(merge, azure)
    assert isinstance(error, MergeTimeout) and error.cancelled is True
    assert json.loads(azure.ado.requests[-1]["body"]) == {"status": "active"}


def test_merge_texts_hold_no_token_or_reply(azure):
    azure.add_pr()
    fixed = {
        REFUSED.format(word=word)
        for word in ("conflicts", "rejectedByPolicy", "failure", "abandoned", "head moved", "refused")
    } | {forge_azure.MERGE_TIMEOUT}
    azure.state.script_completion(7, refuse=403)
    azure.ado.once("GET", PR_PATH, 500, {"message": SENTINEL})
    texts = [str(azure.fails(merge, azure))]
    azure.state.script_completion(7, end="conflicts")
    texts.append(str(azure.fails(merge, azure)))
    assert set(texts) <= fixed
    assert not leaks(texts)


def test_messages_are_the_spec_texts():
    assert not hasattr(forge_azure, "NOT_YET_CI")
    assert not hasattr(forge_azure, "NOT_YET_MERGE")
    assert (
        forge_azure.NOT_AZURE_ORIGIN
        == "origin is not an Azure Repos remote, so agentflow will not call Azure Repos for it."
    )
    assert (
        forge_azure.OTHER_REPO_URL
        == "That pull request URL is not one of this repository's, so agentflow will not use it."
    )


def test_reply_text_never_reaches_an_error(azure):
    azure.add_pr()
    azure.ado.reply("GET", PR_PATH, 500, {"message": f"secret reply {SENTINEL}"})
    error = azure.fails(azure.forge().pr_head, azure.root, URL)
    assert str(error) == ado_http.MESSAGES["server"]
    assert "secret reply" not in str(error)


def test_module_imports():
    tree = ast.parse(Path(forge_azure.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names |= {alias.name for alias in node.names}
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
            names |= {alias.name for alias in node.names}
    assert not names & {
        "subprocess",
        "agentflow.forge_github",
        "forge_github",
        "agentflow.tracker_github",
        "tracker_github",
    }


def test_built_url_for_each_origin_form(azure):
    found = azure.forge()
    remote = Remote.parse(azure.origin)
    assert found._url(remote, 7) == URL
    assert found._pr_id(URL) == 7
    user_config_file().write_text(
        "github:\n  enabled: true\nazure_devops:\n  enabled: true\n  connections:\n"
        f"    - url: https://contoso.visualstudio.com/My%20Project\n      token: env:{TOKEN_ENV}\n      git_auth: pat\n",
        encoding="utf-8",
    )
    azure.origin = "https://contoso.visualstudio.com/DefaultCollection/My%20Project/_git/my%20repo"
    other = azure.forge()
    built = "https://contoso.visualstudio.com/My%20Project/_git/my%20repo/pullrequest/12"
    assert other._url(Remote.parse(azure.origin), 12) == built
    assert other._pr_id(built) == 12
    assert str(azure.fails(other._pr_id, URL)) == forge_azure.OTHER_REPO_URL


def test_build_link_follows_the_connection_origin(azure):
    remote = Remote.parse(azure.origin)
    dev = azure.forge()
    conn = dev._where()[1]
    assert dev._build_url(remote, conn, 42) == "https://dev.azure.com/contoso/Fabrikam/_build/results?buildId=42"
    old = type(conn)(index=0, org="contoso", project="Fabrikam", origin="https://contoso.visualstudio.com", token="x", git_auth="pat")
    assert dev._build_url(remote, old, 42) == "https://contoso.visualstudio.com/Fabrikam/_build/results?buildId=42"


# ------------------------------------------------------------------ draft PR, description and the runner's thread

PULLS = f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/pullrequests"
PR1 = f"{PULLS}/1"
URL1 = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/1"
MARKER = {"agentflow.prBody": {"$type": "System.String", "$value": "1"}}


def body_file(azure: Azure, text: str) -> Path:
    path = azure.root / "body.md"
    path.write_text(text, encoding="utf-8")
    return path


def create(azure: Azure, found: AzureForge, text: str = "## Summary\n\nhello\n", **kwargs) -> str:
    return found.create_draft_pr(azure.root, "main", "flow/x", "A title", body_file(azure, text), **kwargs)


def sent(azure: Azure, method: str, path: str) -> list[dict]:
    return [json.loads(r["body"]) for r in azure.ado.requests if r["method"] == method and r["path"] == path]


def seed_thread(azure: Azure, number: int, thread_id: int, author: str, marker: object = MARKER) -> None:
    azure.state.threads.setdefault(number, []).append(
        {
            "id": thread_id,
            "status": "closed",
            "properties": marker,
            "comments": [{"id": 1, "content": "old", "author": {"id": author}}],
        }
    )


def test_create_draft_pr_request_body(azure):
    text = "## Summary\n\nhello\n"
    assert create(azure, azure.forge(), text) == URL1
    [body] = sent(azure, "POST", PULLS)
    assert body == {
        "sourceRefName": "refs/heads/flow/x",
        "targetRefName": "refs/heads/main",
        "title": "A title",
        "description": text,
        "isDraft": True,
    }
    assert azure.state.prs[1]["isDraft"] is True


@pytest.mark.parametrize(
    ("work_item", "refs"),
    [("12", [{"id": "12"}]), ("0", None), ("012", None), ("12345678901", None), ("12a", None), ("", None)],
)
def test_work_item_refs_only_for_a_valid_number(azure, work_item, refs):
    create(azure, azure.forge(), work_item=work_item)
    [body] = sent(azure, "POST", PULLS)
    assert body.get("workItemRefs") == refs
    assert ("workItemRefs" in body) is (refs is not None)


def test_returned_url_is_built_not_taken(azure):
    azure.add_pr(1, sourceRefName="refs/heads/other")
    azure.ado.reply(
        "POST",
        PULLS,
        201,
        {"pullRequestId": 1, "url": "https://evil.example/x", "_links": {"web": {"href": "https://evil.example/y"}}},
    )
    assert create(azure, azure.forge()) == URL1


def test_thread_is_created_once_with_the_marker(azure):
    text = "## Summary\n\nhello\n"
    create(azure, azure.forge(), text)
    assert azure.paths("POST") == [PULLS, PR1 + "/threads"]
    [body] = sent(azure, "POST", PR1 + "/threads")
    assert body == {
        "status": "closed",
        "properties": MARKER,
        "comments": [{"parentCommentId": 0, "commentType": 1, "content": text}],
    }
    assert "GET" not in {r["method"] for r in azure.ado.requests if r["path"] == PR1 + "/threads"}


def test_long_body_is_cut_and_full_in_thread(azure):
    text = "intro\n\n" + "".join(f"## Part {n}\n\n{'x' * 2000}\n\n" for n in range(4))
    assert len(text) > 8000
    create(azure, azure.forge(), text)
    cut, was_cut = pr_fit.fit(text)
    assert was_cut and cut.endswith(pr_fit.POINTER)
    assert azure.state.prs[1]["description"] == cut
    assert pr_fit.units(cut) <= pr_fit.DESCRIPTION_MAX
    assert azure.state.threads[1][0]["comments"][0]["content"] == text


def test_update_pr_body_patches_description_and_thread(azure):
    found = azure.forge()
    create(azure, found, "first\n")
    found.update_pr_body(azure.root, URL1, body_file(azure, "second\n"))
    assert sent(azure, "PATCH", PR1) == [{"description": "second\n"}]
    assert sent(azure, "PATCH", PR1 + "/threads/10/comments/1") == [{"content": "second\n"}]
    assert azure.state.prs[1]["description"] == "second\n"
    assert azure.state.threads[1][0]["comments"][0]["content"] == "second\n"


def test_update_with_unchanged_content_sends_no_thread_patch(azure):
    found = azure.forge()
    create(azure, found, "same\n")
    found.update_pr_body(azure.root, URL1, body_file(azure, "same\n"))
    assert not [p for p in azure.paths("PATCH") if "/comments/" in p]
    assert len(azure.state.threads[1]) == 1


def test_update_creates_a_missing_thread(azure):
    azure.add_pr()
    azure.forge().update_pr_body(azure.root, URL, body_file(azure, "body\n"))
    [thread] = azure.state.threads[7]
    assert thread["properties"] == MARKER
    assert thread["comments"][0]["content"] == "body\n"
    assert azure.paths("POST") == [PR_PATH + "/threads"]


def test_marker_thread_by_another_author_is_ignored(azure):
    azure.add_pr()
    seed_thread(azure, 7, 5, OTHER_USER)
    azure.forge().update_pr_body(azure.root, URL, body_file(azure, "mine\n"))
    assert not [p for p in azure.paths("PATCH") if "/comments/" in p]
    assert azure.state.threads[7][0]["comments"][0]["content"] == "old"
    assert [t["comments"][0]["content"] for t in azure.state.threads[7]] == ["old", "mine\n"]


@pytest.mark.parametrize(
    "marker",
    [
        {"agentflow.prBody": "1"},
        {"agentflow.prBody": {"$type": "System.String", "$value": 1}},
        {"agentflow.prBody": {"$type": "System.String", "$value": "2"}},
        {"other": {"$type": "System.String", "$value": "1"}},
        None,
        "1",
    ],
)
def test_marker_shapes(azure, marker):
    azure.add_pr()
    seed_thread(azure, 7, 5, USER_ID, marker)
    azure.forge().update_pr_body(azure.root, URL, body_file(azure, "mine\n"))
    assert not [p for p in azure.paths("PATCH") if "/comments/" in p]
    assert len(azure.state.threads[7]) == 2


def test_two_runner_threads_lowest_id_wins(azure):
    azure.add_pr()
    seed_thread(azure, 7, 12, USER_ID)
    seed_thread(azure, 7, 11, USER_ID)
    azure.forge().update_pr_body(azure.root, URL, body_file(azure, "new\n"))
    assert [p for p in azure.paths("PATCH") if "/comments/" in p] == [PR_PATH + "/threads/11/comments/1"]
    by_id = {t["id"]: t["comments"][0]["content"] for t in azure.state.threads[7]}
    assert by_id == {12: "old", 11: "new\n"}


def test_conflict_adopts_own_draft_and_creates_the_missing_thread(azure):
    azure.add_pr(1, isDraft=True, createdBy={"id": USER_ID})
    assert create(azure, azure.forge(), "adopted body\n") == URL1
    assert len(azure.state.prs) == 1
    assert azure.state.prs[1]["description"] == "adopted body\n"
    assert sent(azure, "PATCH", PR1) == [{"description": "adopted body\n"}]
    [thread] = azure.state.threads[1]
    assert thread["properties"] == MARKER and thread["comments"][0]["content"] == "adopted body\n"
    [search] = [r for r in azure.ado.requests if r["method"] == "GET" and r["path"] == PULLS]
    assert "searchCriteria.sourceRefName=refs%2Fheads%2Fflow%2Fx" in search["query"]
    assert "searchCriteria.status=active" in search["query"]


def _two_matching(azure):
    azure.add_pr(1, isDraft=True, createdBy={"id": USER_ID})
    azure.add_pr(2, isDraft=True, createdBy={"id": USER_ID})


def _not_a_draft(azure):
    azure.add_pr(1, isDraft=False, createdBy={"id": USER_ID})


def _someone_elses(azure):
    azure.add_pr(1, isDraft=True, createdBy={"id": OTHER_USER})


@pytest.mark.parametrize("setup", [_two_matching, _not_a_draft, _someone_elses])
def test_conflict_not_adopted(azure, setup):
    setup(azure)
    error = azure.fails(create, azure, azure.forge())
    assert str(error) == ado_http.MESSAGES["conflict"]
    assert not azure.paths("PATCH") and not azure.state.threads


def test_thread_failure_is_a_host_error(azure):
    azure.ado.once("POST", PR1 + "/threads", 500)
    azure.fails(create, azure, azure.forge())
    found = azure.forge()
    azure.state.prs.clear()
    azure.state.threads.clear()
    create(azure, found, "first\n")
    azure.ado.once("PATCH", PR1 + "/threads/10/comments/1", 500)
    azure.fails(found.update_pr_body, azure.root, URL1, body_file(azure, "second\n"))


def test_body_thread_answers_without_a_request(azure):
    found = azure.forge()
    create(azure, found)
    count = len(azure.ado.requests)
    assert found.body_thread(azure.root, URL1) == "10"
    assert len(azure.ado.requests) == count


def test_body_thread_on_a_new_object_finds_once(azure):
    create(azure, azure.forge())
    threads = [r for r in azure.ado.requests if r["method"] == "GET" and r["path"] == PR1 + "/threads"]
    assert threads == []
    fresh = azure.forge()
    assert fresh.body_thread(azure.root, URL1) == "10"
    assert fresh.body_thread(azure.root, URL1) == "10"
    assert len([r for r in azure.ado.requests if r["method"] == "GET" and r["path"] == PR1 + "/threads"]) == 1


def test_body_thread_never_raises(azure):
    azure.add_pr()
    assert azure.forge().body_thread(azure.root, URL) == ""  # no thread
    seed_thread(azure, 7, 5, USER_ID)
    azure.ado.once("GET", PR_PATH + "/threads", 500)
    assert azure.forge().body_thread(azure.root, URL) == ""  # a failure
    assert azure.forge().body_thread(azure.root, URL) == "5"
    before = len(azure.ado.requests)
    other = "https://dev.azure.com/other/Fabrikam/_git/repo/pullrequest/7"
    assert azure.forge().body_thread(azure.root, other) == ""
    assert len(azure.ado.requests) == before


def test_body_file_is_read_as_utf8(azure):
    text = "## Tóm tắt\n\nđăng nhập 😀\n"
    create(azure, azure.forge(), text)
    assert azure.state.threads[1][0]["comments"][0]["content"] == text
    assert azure.state.prs[1]["description"] == text
