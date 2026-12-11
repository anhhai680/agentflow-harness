"""`fake_ado`'s stateful Azure Repos routes, driven through `ado_http` (issue-157, slice A3)."""

from __future__ import annotations

import os

import azure_fixture
import pytest

from agentflow import ado_http, integrations_run
from agentflow.ado_http import AdoError
from agentflow.integrations import Connection
from agentflow.tests import fake_ado
from agentflow.tests.fake_ado import REPO_ID, USER_ID, FakeAdo

TOKEN = "tok0123456789abcdefghij"
CONN = Connection(
    index=0,
    org="contoso",
    project="Fabrikam",
    origin="https://dev.azure.com",
    token="env:ADO_PAT",
    git_auth="pat",
)
PRS = ["git", "repositories", REPO_ID, "pullrequests"]
SRC, DST = "refs/heads/flow/x", "refs/heads/main"


@pytest.fixture
def ado(monkeypatch):
    with FakeAdo() as served:
        for name, value in fake_ado.env(served).items():
            monkeypatch.setenv(name, value)
        yield served


def call(method, path, body=None, query=None, project=True):
    return ado_http.request(CONN, TOKEN, method, path, body=body, query=query, project=project)


def create(description="d", **extra):
    body = {
        "title": "t",
        "description": description,
        "sourceRefName": SRC,
        "targetRefName": DST,
        "isDraft": True,
    }
    return call("POST", PRS, {**body, **extra})


def test_repos_create_then_search_and_conflict(ado):
    state = ado.repos()
    assert call("GET", ["git", "repositories", "repo"]) == {
        "id": REPO_ID,
        "name": "repo",
        "project": {"id": fake_ado.PROJECT_ID, "name": "Fabrikam"},
    }
    made = create(workItemRefs=[{"id": "7"}])
    assert made["pullRequestId"] == 1
    assert (made["status"], made["isDraft"], made["mergeStatus"]) == (
        "active",
        True,
        "succeeded",
    )
    assert made["lastMergeSourceCommit"] == {"commitId": "a" * 40}
    assert made["createdBy"] == {"id": USER_ID}
    assert made["workItemRefs"] == [{"id": "7"}]
    query = {
        "searchCriteria.sourceRefName": SRC,
        "searchCriteria.targetRefName": DST,
        "searchCriteria.status": "active",
    }
    found = call("GET", PRS, query=query)
    assert found["count"] == 1 and found["value"][0]["pullRequestId"] == 1
    other = {**query, "searchCriteria.sourceRefName": "refs/heads/other"}
    assert call("GET", PRS, query=other) == {"value": [], "count": 0}
    with pytest.raises(AdoError) as raised:
        create()
    assert raised.value.kind == "conflict"
    assert list(state.prs) == [1]
    assert call("GET", PRS + ["1"])["title"] == "t"


def test_repos_head_follows_the_callable(ado):
    ado.repos(head=lambda branch: ("b" if branch.endswith("x") else "c") * 40)
    assert create()["lastMergeSourceCommit"] == {"commitId": "b" * 40}


def test_patch_applies_description_draft_and_title(ado):
    ado.repos()
    create()
    patched = call("PATCH", PRS + ["1"], {"description": "new", "isDraft": False, "title": "T2"})
    assert (patched["description"], patched["isDraft"], patched["title"]) == (
        "new",
        False,
        "T2",
    )
    assert call("GET", PRS + ["1"])["isDraft"] is False
    with pytest.raises(AdoError) as raised:
        call("PATCH", PRS + ["1"], {"description": "😀" * 2001})
    assert (raised.value.kind, raised.value.status) == ("refused", 400)
    assert call("GET", PRS + ["1"])["description"] == "new"


def test_repos_refuses_a_description_over_4000_units(ado):
    ado.repos()
    with pytest.raises(AdoError) as raised:
        create("😀" * 2001)
    assert (raised.value.kind, raised.value.status) == ("refused", 400)
    assert create("😀" * 2000)["pullRequestId"] == 1


def test_threads_post_find_patch(ado):
    ado.repos()
    create()
    threads = PRS + ["1", "threads"]
    props = {"agentflow": {"$type": "string", "$value": "full-description"}}
    made = call(
        "POST",
        threads,
        {
            "comments": [{"parentCommentId": 0, "content": "full", "commentType": 1}],
            "status": "closed",
            "properties": props,
        },
    )
    assert made["id"] == 10
    assert made["comments"][0] == {
        "id": 1,
        "parentCommentId": 0,
        "commentType": 1,
        "content": "full",
        "author": {"id": USER_ID},
    }
    listed = call("GET", threads)["value"]
    assert [t["id"] for t in listed] == [10]
    assert listed[0]["properties"] == props and listed[0]["status"] == "closed"
    assert call("POST", threads, {"comments": [{"content": "b"}]})["id"] == 11
    changed = call("PATCH", threads + ["10", "comments", "1"], {"content": "edited"})
    assert changed["content"] == "edited"
    assert call("GET", threads)["value"][0]["comments"][0]["content"] == "edited"


def test_connection_data_names_the_user(ado):
    ado.repos()
    assert call("GET", ["connectionData"], project=False) == {"authenticatedUser": {"id": USER_ID}}


def test_once_fails_one_call_then_falls_through(ado):
    ado.repos()
    create()
    threads = PRS + ["1", "threads"]
    ado.once(
        "POST",
        "/contoso/Fabrikam/_apis/git/repositories/" + REPO_ID + "/pullrequests/1/threads",
        500,
    )
    with pytest.raises(AdoError) as raised:
        call("POST", threads, {"comments": [{"content": "x"}]})
    assert raised.value.kind == "server"
    assert call("POST", threads, {"comments": [{"content": "x"}]})["id"] == 10


def test_scripted_reply_beats_the_state(ado):
    ado.repos()
    ado.reply("GET", "/contoso/Fabrikam/_apis/git/repositories/repo", 404)
    with pytest.raises(AdoError) as raised:
        call("GET", ["git", "repositories", "repo"])
    assert raised.value.kind == "not_found"
    # a path with no scripted reply is still the state's
    assert create()["pullRequestId"] == 1


def test_an_unknown_path_is_a_404(ado):
    ado.repos()
    with pytest.raises(AdoError) as raised:
        call("GET", PRS + ["99"])
    assert raised.value.kind == "not_found"


def test_the_flow_fixture_makes_an_azure_repository(flow_repo, monkeypatch, ado):
    azure_fixture.setup(flow_repo, monkeypatch, ado, git_auth="pat")
    assert flow_repo.cfg.hosts.forge == "azure_repos"
    conn = integrations_run.connection_for(flow_repo.root, flow_repo.cfg)
    assert (conn.org, conn.project, conn.git_auth) == ("contoso", "Fabrikam", "pat")
    assert integrations_run._origin_url(flow_repo.root) == azure_fixture.AZURE_ORIGIN
    assert os.environ[azure_fixture.TOKEN_ENV] == fake_ado.SENTINEL
