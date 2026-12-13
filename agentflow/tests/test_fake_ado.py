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


def complete(pr_id=1, commit="a" * 40, **options):
    body = {"status": "completed", "lastMergeSourceCommit": {"commitId": commit}}
    body["completionOptions"] = {"mergeStrategy": "squash", **options}
    return call("PATCH", PRS + [str(pr_id)], body)


def refused_status(*args, **kwargs):
    with pytest.raises(AdoError) as raised:
        complete(*args, **kwargs)
    return raised.value.status


def test_completion_body_recorded_and_completes_after_reads(ado):
    state = ado.repos()
    create()
    state.script_completion(1, reads=2)
    answered = complete(commit="A" * 40, deleteSourceBranch=False)
    assert (answered["status"], answered["mergeStatus"]) == ("active", "queued")
    assert state.completions == [
        {
            "status": "completed",
            "lastMergeSourceCommit": {"commitId": "A" * 40},
            "completionOptions": {"mergeStrategy": "squash", "deleteSourceBranch": False},
        }
    ]
    for _ in range(2):
        queued = call("GET", PRS + ["1"])
        assert (queued["status"], queued["mergeStatus"]) == ("active", "queued")
    assert call("GET", PRS + ["1"])["status"] == "completed"
    assert call("GET", PRS + ["1"])["status"] == "completed"


def test_completion_defaults_to_one_read(ado):
    ado.repos()
    create()
    assert complete()["status"] == "active"
    assert call("GET", PRS + ["1"])["mergeStatus"] == "queued"
    assert call("GET", PRS + ["1"])["status"] == "completed"


def test_completion_wrong_head_is_409(ado):
    state = ado.repos()
    create()
    assert refused_status(commit="b" * 40) == 409
    assert call("GET", PRS + ["1"])["status"] == "active"
    assert call("GET", PRS + ["1"])["mergeStatus"] == "succeeded"
    assert len(state.completions) == 1


def test_completion_with_unapproved_blocking_policy_is_400(ado):
    state = ado.repos()
    reviewer = state.add_policy("reviewers", kind="reviewer")
    create()
    assert refused_status() == 400
    state.evaluate(reviewer, 1, "approved")
    assert complete()["mergeStatus"] == "queued"


def test_completion_ignores_a_non_blocking_or_not_applicable_policy(ado):
    state = ado.repos()
    state.add_policy("advice", kind="reviewer", blocking=False)
    other = state.add_policy("later", kind="status")
    create()
    state.evaluate(other, 1, "notApplicable")
    assert complete()["mergeStatus"] == "queued"


@pytest.mark.parametrize("end", ["conflicts", "rejectedByPolicy", "failure", None])
def test_completion_scripted_end_words(ado, end):
    state = ado.repos()
    create()
    state.script_completion(1, reads=1, end=end)
    complete()
    assert call("GET", PRS + ["1"])["mergeStatus"] == "queued"
    for _ in range(3):
        read = call("GET", PRS + ["1"])
        assert read["status"] == "active"
        assert read["mergeStatus"] == (end or "queued")


def test_completion_scripted_refusal_is_one_shot(ado):
    state = ado.repos()
    create()
    state.script_completion(1, refuse=503)
    assert refused_status() == 503
    assert complete()["mergeStatus"] == "queued"
    assert len(state.completions) == 2


def test_cancel_accepted_and_refused(ado):
    state = ado.repos()
    create()
    state.script_completion(1, end=None)
    complete()
    cancelled = call("PATCH", PRS + ["1"], {"status": "active"})
    assert (cancelled["status"], cancelled["mergeStatus"]) == ("active", "notSet")
    assert call("GET", PRS + ["1"])["mergeStatus"] == "notSet"
    state.script_completion(1, cancel=403)
    with pytest.raises(AdoError) as raised:
        call("PATCH", PRS + ["1"], {"status": "active"})
    assert raised.value.status == 403
    assert len(state.completions) == 1


def test_search_completed_with_top(ado):
    state = ado.repos()
    for number in (1, 2, 3):
        create(**{"sourceRefName": f"refs/heads/flow/{number}"})
    for number in (1, 2):
        complete(number)
        call("GET", PRS + [str(number)])
        assert call("GET", PRS + [str(number)])["status"] == "completed"
    done = call("GET", PRS, query={"searchCriteria.status": "completed"})
    assert sorted(pr["pullRequestId"] for pr in done["value"]) == [1, 2]
    top = call("GET", PRS, query={"searchCriteria.status": "completed", "$top": "1"})
    assert [pr["pullRequestId"] for pr in top["value"]] == [2]
    assert top["count"] == 1
    assert [pr["pullRequestId"] for pr in call("GET", PRS)["value"]] == [3]
    assert state.prs[3]["status"] == "active"


def test_strategy_policy_configuration_settings_and_type_id(ado):
    state = ado.repos()
    prefix = state.add_policy("strategy", kind="strategy", settings={"useSquashMerge": True})
    state.add_policy("ci")
    rows = call("GET", ["policy", "configurations"])["value"]
    assert rows[0]["type"] == {
        "id": "fa4e907d-c16b-4a4c-9dfa-4916e5d171ab",
        "displayName": "Require a merge strategy",
    }
    assert rows[0]["settings"]["useSquashMerge"] is True
    assert rows[0]["settings"]["displayName"] == "strategy"
    assert "useSquashMerge" not in rows[1]["settings"]
    create()
    artifact = f"vstfs:///CodeReview/CodeReviewId/{fake_ado.PROJECT_ID}/1"
    evaluations = call("GET", ["policy", "evaluations"], query={"artifactId": artifact})["value"]
    assert [e["evaluationId"] for e in evaluations][0] == state.evaluation_id(prefix, 1)
    assert evaluations[0]["status"] == "approved"


def evaluation_rows(artifact_pr=1):
    artifact = f"vstfs:///CodeReview/CodeReviewId/{fake_ado.PROJECT_ID}/{artifact_pr}"
    return call("GET", ["policy", "evaluations"], query={"artifactId": artifact})["value"]


def test_evaluate_flips_a_reviewer(ado):
    state = ado.repos()
    reviewer = state.add_policy("reviewers", kind="reviewer")
    gate = state.add_policy("gate", kind="status")
    create()
    assert evaluation_rows()[0]["status"] == "running"
    state.evaluate(reviewer, 1, "approved")
    state.evaluate(gate, 1, "rejected", expired=True)
    rows = evaluation_rows()
    assert [row["status"] for row in rows] == ["approved", "rejected"]
    assert rows[0]["context"].get("isExpired") is None
    assert rows[1]["context"]["isExpired"] is True


def test_publish_rebuilds_and_publish_expires(ado):
    state = ado.repos()
    state.add_policy("ci", results=["succeeded"])
    create()
    assert evaluation_rows()[0]["context"].get("buildId") is None
    call("PATCH", PRS + ["1"], {"isDraft": False})
    first = evaluation_rows()[0]["context"]["buildId"]
    # a publish by default builds only what has no build for the head, so it is a no-op now
    call("PATCH", PRS + ["1"], {"isDraft": True})
    call("PATCH", PRS + ["1"], {"isDraft": False})
    assert evaluation_rows()[0]["context"]["buildId"] == first

    state.publish_rebuilds = True
    call("PATCH", PRS + ["1"], {"isDraft": True})
    call("PATCH", PRS + ["1"], {"isDraft": False})
    second = evaluation_rows()[0]["context"]["buildId"]
    assert second != first

    state.publish_rebuilds = False
    state.publish_expires = True
    call("PATCH", PRS + ["1"], {"isDraft": True})
    call("PATCH", PRS + ["1"], {"isDraft": False})
    row = evaluation_rows()[0]
    assert row["context"]["buildId"] == second  # nothing was started
    assert row["context"]["isExpired"] is True


def test_a_requeue_clears_the_expired_mark(ado):
    state = ado.repos()
    ci = state.add_policy("ci")
    create()
    state.evaluate(ci, 1, "queued", expired=True)
    assert evaluation_rows()[0]["context"]["isExpired"] is True
    call("PATCH", ["policy", "evaluations", state.evaluation_id(ci, 1)])
    assert "isExpired" not in evaluation_rows()[0]["context"]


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
    got = ado_http.request(
        CONN, TOKEN, "GET", ["connectionData"], project=False, api_version=ado_http.CONNECTION_DATA_API_VERSION
    )
    assert got == {"authenticatedUser": {"id": USER_ID, "providerDisplayName": fake_ado.DISPLAY_NAME}}


@pytest.mark.parametrize("boards", [False, True])
def test_connection_data_refuses_the_plain_api_version(ado, boards):
    """Azure DevOps serves connectionData only as a preview: plain `7.1` is a 400 the client reports as refused (#186)."""
    if boards:
        ado.boards()
    else:
        ado.repos()
    with pytest.raises(ado_http.AdoError) as refused:
        call("GET", ["connectionData"], project=False)
    assert refused.value.kind == "refused"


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


# ---------------------------------------------------------------------- Azure Boards (issue-160, slice A6)

WIT = ["wit", "workitems"]


def patch_item(number, ops):
    return ado_http.request(CONN, TOKEN, "PATCH", [*WIT, str(number)], body=ops, patch=True)


def comments(number, **query):
    return ado_http.request(
        CONN,
        TOKEN,
        "GET",
        ["wit", "workItems", str(number), "comments"],
        query=query or None,
        api_version=ado_http.COMMENTS_API_VERSION,
    )


def post_comment(number, text):
    return ado_http.request(
        CONN,
        TOKEN,
        "POST",
        ["wit", "workItems", str(number), "comments"],
        body={"text": text},
        api_version=ado_http.COMMENTS_API_VERSION,
    )


def test_boards_patch_with_stale_rev_conflicts(ado):
    boards = ado.boards()
    boards.add_item(42, tags="a")
    with pytest.raises(AdoError) as caught:
        patch_item(
            42,
            [
                {"op": "test", "path": "/rev", "value": 7},
                {"op": "replace", "path": "/fields/System.Tags", "value": "b"},
            ],
        )
    assert caught.value.kind == "conflict" and caught.value.status == 412
    assert boards.items[42]["fields"]["System.Tags"] == "a"
    assert boards.items[42]["rev"] == 1
    assert len(boards.patches) == 1 and boards.patches[0][0] == 42
    boards.conflict_status = 409
    with pytest.raises(AdoError) as caught:
        patch_item(42, [{"op": "test", "path": "/rev", "value": 7}])
    assert caught.value.status == 409


def test_boards_patch_applies_ops_and_bumps_rev(ado):
    boards = ado.boards()
    boards.add_item(42, tags="a")
    done = patch_item(
        42,
        [
            {"op": "test", "path": "/rev", "value": 1},
            {"op": "replace", "path": "/fields/System.Tags", "value": "a; agentflow"},
            {"op": "add", "path": "/fields/System.State", "value": "Active"},
            {"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": "https://x/pr/1"}},
        ],
    )
    assert done["rev"] == 2 and done["fields"]["System.Rev"] == 2
    assert done["fields"]["System.Tags"] == "a; agentflow" and done["fields"]["System.State"] == "Active"
    assert done["relations"] == [{"rel": "Hyperlink", "url": "https://x/pr/1"}]
    read = ado_http.request(CONN, TOKEN, "GET", [*WIT, "42"], query={"$expand": "relations"})
    assert read["rev"] == 2 and read["fields"]["System.WorkItemType"] == "User Story"
    assert read["fields"]["System.Title"] == "Login with SSO"
    assert boards.items[42]["rev"] == 2
    with pytest.raises(AdoError) as missing:
        patch_item(43, [{"op": "test", "path": "/rev", "value": 1}])
    assert missing.value.kind == "not_found"


def test_boards_states_come_from_the_type(ado):
    ado.boards()
    got = ado_http.request(CONN, TOKEN, "GET", ["wit", "workitemtypes", "User Story", "states"])
    assert [(row["name"], row["category"]) for row in got["value"]] == [
        ("New", "Proposed"),
        ("Active", "InProgress"),
        ("Resolved", "Resolved"),
        ("Closed", "Completed"),
    ]


def test_boards_comments_newest_first_and_top(ado):
    boards = ado.boards()
    boards.add_item(42)
    first = post_comment(42, "one")
    post_comment(42, "two")
    third = post_comment(42, "three")
    assert (first["id"], third["id"]) == (1, 3)
    assert first["createdBy"]["displayName"] == fake_ado.DISPLAY_NAME
    boards.delete_comment(42, 2)
    got = comments(42, **{"$top": "2", "order": "desc"})
    assert [(row["id"], row["text"], row["isDeleted"]) for row in got["comments"]] == [
        (3, "three", False),
        (2, "two", True),
    ]
    assert got["comments"][0]["createdBy"]["displayName"] == fake_ado.DISPLAY_NAME and got["comments"][0]["modifiedDate"]
    assert boards.posts == [(42, "one"), (42, "two"), (42, "three")]
    assert [row["id"] for row in comments(42)["comments"]] == [1, 2, 3]
    assert all("api-version=7.1-preview.4" in r["query"] for r in ado.requests if "/comments" in r["path"])


def test_boards_edit_comment_and_unknown_comment_is_404(ado):
    boards = ado.boards()
    boards.add_item(42)
    post_comment(42, "one")
    path = ["wit", "workItems", "42", "comments", "1"]
    edited = ado_http.request(
        CONN, TOKEN, "PATCH", path, body={"text": "uno"}, api_version=ado_http.COMMENTS_API_VERSION
    )
    assert edited["text"] == "uno" and comments(42)["comments"][0]["text"] == "uno"
    assert boards.edits == [(42, 1, "uno")]
    path[-1] = "9"
    with pytest.raises(AdoError) as caught:
        ado_http.request(CONN, TOKEN, "PATCH", path, body={"text": "x"}, api_version=ado_http.COMMENTS_API_VERSION)
    assert caught.value.kind == "not_found"


def test_boards_connection_data_has_display_name(ado):
    ado.boards()
    preview = ado_http.CONNECTION_DATA_API_VERSION
    got = ado_http.request(CONN, TOKEN, "GET", ["connectionData"], project=False, api_version=preview)
    assert got["authenticatedUser"] == {"id": USER_ID, "providerDisplayName": "Dana Lee"}
    ado.repos()
    got = ado_http.request(CONN, TOKEN, "GET", ["connectionData"], project=False, api_version=preview)
    assert got["authenticatedUser"]["providerDisplayName"] == fake_ado.DISPLAY_NAME


def test_boards_before_patch_hook_runs(ado):
    boards = ado.boards()
    boards.add_item(42, tags="a")
    seen = []

    def race(number):
        seen.append(number)
        boards.remove_tag(number, "a")  # a person edits the item just before the runner's patch lands

    boards.before_patch = race
    with pytest.raises(AdoError) as caught:
        patch_item(42, [{"op": "test", "path": "/rev", "value": 1}])
    assert seen == [42] and caught.value.kind == "conflict"
    assert boards.items[42]["rev"] == 2 and boards.items[42]["fields"]["System.Tags"] == ""


def test_boards_fail_once(ado):
    boards = ado.boards()
    boards.add_item(42)
    boards.fail("GET", "wit/workitems/42", 503)
    with pytest.raises(AdoError) as caught:
        ado_http.request(CONN, TOKEN, "GET", [*WIT, "42"])
    assert caught.value.kind == "server"
    assert ado_http.request(CONN, TOKEN, "GET", [*WIT, "42"])["id"] == 42
    boards.fail("POST", "wit/workItems/42/comments", 0)
    with pytest.raises(AdoError) as dropped:
        post_comment(42, "x")
    assert dropped.value.kind == "network"
    assert post_comment(42, "x")["id"] == 1


# ---------------------------------------------------------------------- Azure Boards sync (issue-161, slice A7)


def test_wiql_records_query_and_honours_top(ado):
    boards = ado.boards()
    for number in (5, 6, 7):
        boards.add_item(number)
    reply = call("POST", ["wit", "wiql"], body={"query": "SELECT 1"}, query={"$top": "2"})
    assert reply["workItems"] == [{"id": 5}, {"id": 6}]
    assert boards.queries == ["SELECT 1"]
    boards.wiql_ids = [7, 5]
    assert call("POST", ["wit", "wiql"], body={"query": "Q2"})["workItems"] == [{"id": 7}, {"id": 5}]
    assert boards.queries == ["SELECT 1", "Q2"]


def test_batch_refuses_fields_with_expand(ado):
    boards = ado.boards()
    boards.add_item(5)
    with pytest.raises(AdoError) as caught:
        call("POST", ["wit", "workitemsbatch"], body={"ids": [5], "fields": ["System.Id"], "$expand": "Relations"})
    assert caught.value.kind == "refused" and caught.value.status == 400
    assert boards.batches == []


def test_batch_null_for_unknown_id(ado):
    boards = ado.boards()
    boards.add_item(5, tags="a")
    boards.items[5]["relations"].append(fake_ado.relation("System.LinkTypes.Dependency-Reverse", 9))
    reply = call("POST", ["wit", "workitemsbatch"], body={"ids": [5, 99], "$expand": "Relations", "errorPolicy": "Omit"})
    assert reply["value"][1] is None and reply["value"][0]["id"] == 5
    assert reply["value"][0]["fields"]["System.Tags"] == "a"
    assert reply["value"][0]["relations"][0]["url"].endswith(f"/{fake_ado.PROJECT_ID}/_apis/wit/workItems/9")
    assert boards.batches == [{"ids": [5, 99], "$expand": "Relations", "errorPolicy": "Omit"}]


def test_batch_fields_only(ado):
    boards = ado.boards()
    boards.add_item(5, kind="Bug", state="Closed", title="hidden")
    reply = call("POST", ["wit", "workitemsbatch"], body={"ids": [5], "fields": ["System.Id", "System.State"]})
    row = reply["value"][0]
    assert row["fields"] == {"System.Id": 5, "System.State": "Closed"} and "relations" not in row


def test_workitemtypes_lists_the_types_the_state_table_holds(ado):
    boards = ado.boards()
    assert [row["name"] for row in call("GET", ["wit", "workitemtypes"])["value"]] == ["User Story", "Bug", "Epic", "Feature"]
    del boards.states["Bug"]
    reply = call("GET", ["wit", "workitemtypes"])
    assert reply["count"] == 3 and "Bug" not in [row["name"] for row in reply["value"]]


PERMISSION = {"alwaysAllowAdministrators": False, "evaluations": [
    {"securityNamespaceId": "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87", "token": "repoV2/p/r", "permissions": 16}]}


def test_permission_evaluation_answers_create_branch_and_records_the_body(ado):
    boards = ado.boards()
    assert call("POST", ["security", "permissionevaluationbatch"], body=PERMISSION, project=False) == {
        "evaluations": [{"value": True}]}
    boards.create_branch = False
    assert call("POST", ["security", "permissionevaluationbatch"], body=PERMISSION, project=False) == {
        "evaluations": [{"value": False}]}
    assert boards.permission_checks == [PERMISSION, PERMISSION]


@pytest.mark.parametrize("status, kind", [(401, "auth"), (403, "auth"), (400, "refused")])
def test_permission_evaluation_answers_a_scripted_status(ado, status, kind):
    ado.boards().create_branch = status
    with pytest.raises(AdoError) as caught:
        call("POST", ["security", "permissionevaluationbatch"], body=PERMISSION, project=False)
    assert caught.value.kind == kind


# ---------------------------------------------------------------------- creating a work item (issue-162, slice A8)


def create_item(kind, ops):
    return ado_http.request(CONN, TOKEN, "POST", [*WIT, "$" + kind], body=ops, patch=True)


def test_boards_create_records_the_ops_and_answers_a_new_item(ado):
    boards = ado.boards()
    boards.add_item(42)
    ops = [
        {"op": "add", "path": "/fields/System.Title", "value": "a finding"},
        {"op": "add", "path": "/fields/System.Tags", "value": "agentflow:review-finding"},
        {"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": "https://x/pr/1"}},
    ]
    made = create_item("Task", ops)
    assert made["id"] == 1000 and made["rev"] == 1
    assert boards.created == [("Task", ops)]
    assert boards.items[1000]["fields"]["System.Title"] == "a finding"
    assert boards.items[1000]["fields"]["System.WorkItemType"] == "Task" and boards.items[1000]["fields"]["System.State"] == "New"
    assert boards.items[1000]["relations"] == [{"rel": "Hyperlink", "url": "https://x/pr/1"}]
    assert create_item("User Story", ops[:1])["id"] == 1001  # the next free number, a type with a space is one segment
    assert boards.created[-1][0] == "User Story"
    assert 42 in boards.items and len(boards.patches) == 0


def test_boards_create_can_fail_and_reply_oddly(ado):
    boards = ado.boards()
    boards.fail("POST", "wit/workitems/$", 500)
    with pytest.raises(AdoError) as caught:
        create_item("Task", [])
    assert caught.value.kind == "server" and 1000 not in boards.items
    boards.create_reply = lambda reply: {**reply, "id": "7"}
    assert create_item("Task", [])["id"] == "7"


def test_boards_refuse_relation_answers_its_status_once_per_time(ado):
    boards = ado.boards()
    boards.add_item(5)
    boards.refuse_relation("System.LinkTypes.Related", 400)
    link = {"op": "add", "path": "/relations/-", "value": {"rel": "System.LinkTypes.Related", "url": "https://x/1"}}
    other = {"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": "https://x/2"}}
    test = {"op": "test", "path": "/rev", "value": 1}
    with pytest.raises(AdoError) as caught:
        patch_item(5, [test, link])
    assert caught.value.kind == "refused" and boards.items[5]["relations"] == []
    assert patch_item(5, [test, other])["rev"] == 2  # another relation is not refused
    assert patch_item(5, [{**test, "value": 2}, link])["rev"] == 3  # the refusal was for one write
    assert len(boards.patches) == 3
