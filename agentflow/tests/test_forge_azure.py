"""`AzureForge`: resolution, URLs, links, reads and the methods A3 leaves unbuilt (issue-157, slice A3, C2 and C6)."""

from __future__ import annotations

import ast
import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import user_config_file
from fake_ado import OTHER_USER, REPO_ID, SENTINEL, USER_ID, FakeAdo, leaks
from fake_ado import env as ado_env

from agentflow import ado_auth, ado_http, forge_azure, integrations, integrations_run, pr_fit
from agentflow.forge import AZURE_REPOS, Check, CommitChecks, HostError, MergeState, PrRef, Remote
from agentflow.forge_azure import AzureForge, forge_for

TOKEN_ENV = "AGENTFLOW_ADO_TEST_PAT"
ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/repo"
URL = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7"
PR_PATH = f"/contoso/Fabrikam/_apis/git/repositories/{REPO_ID}/pullrequests/7"
REPO_PATH = "/contoso/Fabrikam/_apis/git/repositories/repo"
CONNECTION = f"  connections:\n    - url: https://dev.azure.com/contoso/Fabrikam\n      token: env:{TOKEN_ENV}\n      git_auth: pat\n"


class Azure:
    """One Azure Repos repository served by the fake, and the texts its errors held (a leak is checked at the end)."""

    def __init__(self, ado: FakeAdo, state, root: Path) -> None:
        self.ado, self.state, self.root = ado, state, root
        self.origin = ORIGIN
        self.token_calls = 0
        self.texts: list[str] = []
        self.cfg = SimpleNamespace(hosts=integrations.Hosts(AZURE_REPOS, "github"), merged={})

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


# ------------------------------------------------------------------ unbuilt methods and messages


def test_unbuilt_methods(azure):
    found, wt = azure.forge(), azure.root
    check = Check("x", "fail")
    for call in (
        lambda: found.checks(wt, URL),
        lambda: found.failed_log(wt, check),
        lambda: found.rerun(wt, [check]),
    ):
        assert str(azure.fails(call)) == forge_azure.NOT_YET_CI
    for call in (
        lambda: found.merge(wt, URL, "a" * 40, "squash", "t", 7, "trailer"),
        lambda: found.merged_branches(wt, 5),
        lambda: found.branch_merged(wt, "flow/x"),
    ):
        assert str(azure.fails(call)) == forge_azure.NOT_YET_MERGE
    assert found.checks_at(wt, "a" * 40) == CommitChecks(None, None)
    assert found.job_of(check) is None
    assert azure.ado.requests == [] and azure.token_calls == 0


def test_messages_are_the_spec_texts():
    assert forge_azure.NOT_YET_CI == "Watching CI on Azure Repos arrives in a later release."
    assert forge_azure.NOT_YET_MERGE == "Merging on Azure Repos arrives in a later release."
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
