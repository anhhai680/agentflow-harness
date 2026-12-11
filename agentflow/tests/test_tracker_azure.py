"""`tracker_azure.AzureTracker` (issue-160, slice A6, task 4): the Boards tracker, against the fake Boards server."""

from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import parse_qs

import azure_fixture
import pytest
from fake_ado import FakeAdo, leaks

from agentflow import ado_http, integrations, integrations_run, tracker, tracker_azure
from agentflow.integrations import HostError
from agentflow.tracker_azure import AzureTracker, Item

BASE_PATCH = {"tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam"}}
WORK_ITEM_ROUTE = "/contoso/Fabrikam/_apis/wit/workitems/{}"


@pytest.fixture
def ado():
    with FakeAdo() as served:
        yield served


class Rig:
    def __init__(self, flow, ado, boards):
        self.flow, self.ado, self.boards = flow, ado, boards
        self.tracker = tracker_azure.for_config(flow.root, flow.cfg)
        self.repo = flow.root

    def requests(self, method=None, fragment=""):
        return [r for r in self.ado.requests if (method is None or r["method"] == method) and fragment in r["path"]]


def make(flow_repo, ado, monkeypatch, *, forge="github", patch=None, complete_on_merge=None):
    boards = ado.boards()
    azure = {**BASE_PATCH["azure_boards"]}
    if complete_on_merge is not None:
        azure["complete_on_merge"] = complete_on_merge
    merged = {**BASE_PATCH, "azure_boards": azure, "forge": {"host": forge}, **(patch or {})}
    azure_fixture.setup(flow_repo, monkeypatch, ado, patch=merged)
    return Rig(flow_repo, ado, boards)


@pytest.fixture
def rig(flow_repo, ado, monkeypatch):
    return make(flow_repo, ado, monkeypatch)


def test_for_config_calls_nothing(flow_repo, ado, monkeypatch):
    made = make(flow_repo, ado, monkeypatch)
    assert isinstance(made.tracker, AzureTracker) and made.tracker.name == "azure_boards"
    assert ado.requests == []


def test_tracker_for_repo_gives_the_azure_tracker(rig):
    on = tracker.for_repo(rig.repo, rig.flow.cfg)
    assert isinstance(on, tracker_azure.AzureTracker)
    assert rig.ado.requests == []


def test_issue_builds_the_intake_dict(rig):
    rig.boards.add_item(42, kind="User Story", state="New", tags="ux; sso", fields={
        "System.Description": "<p>Hello <script>x()</script><a href='https://e.x'>there</a></p>",
        "Microsoft.VSTS.Common.AcceptanceCriteria": "<ul><li>one</li></ul>",
        "System.AreaPath": "Fabrikam\\Web", "System.IterationPath": "Fabrikam\\S1"})
    data = rig.tracker.issue(rig.repo, "42")
    assert data["url"] == f"{rig.ado.url}contoso/Fabrikam/_workitems/edit/42"
    assert data["labels"] == [] and data["kind"] == "User Story" and data["title"] == "Login with SSO"
    assert data["body"] == ("Type: User Story\nState: New\nArea: Fabrikam\\Web\nIteration: Fabrikam\\S1\nTags: ux; sso\n\n"
                            "## Description\n\nHello there\n\n## Acceptance criteria\n\n- one")
    got = rig.requests("GET", "workitems/42")[0]
    assert parse_qs(got["query"])["$expand"] == ["relations"] and parse_qs(got["query"])["api-version"] == ["7.1"]
    assert not leaks(data)


def test_issue_leaves_out_missing_sections_and_repro_for_bugs(rig):
    rig.boards.add_item(7, kind="Bug", state="Active", fields={
        "Microsoft.VSTS.TCM.ReproSteps": "<div>open <b>the</b> page</div><div>click</div>",
        "System.Description": "<p> </p>"})
    data = rig.tracker.issue(rig.repo, "7")
    assert data["kind"] == "Bug"
    assert data["body"] == "Type: Bug\nState: Active\n\n## Repro steps\n\nopen the page\n\nclick"
    rig.boards.add_item(8, kind="User Story", state="New")
    assert rig.tracker.issue(rig.repo, "8")["body"] == "Type: User Story\nState: New"


def test_title_cleaned_and_capped(rig):
    rig.boards.add_item(9, title="a\x00b\nc" * 200)
    title = rig.tracker.issue(rig.repo, "9")["title"]
    assert len(title) <= 256 and title.isprintable() and "\n" not in title and title.startswith("ab cab c")
    assert rig.tracker.read_item("9").title == title


def test_bad_number_is_refused_before_any_call(rig):
    for bad in ("", "4x", "../1", "1 2", "-1", "12345678901"):
        with pytest.raises(ado_http.AdoError) as caught:
            rig.tracker.read_item(bad)
        assert caught.value.kind == "refused", bad
    assert rig.ado.requests == []


def scripted(rig, number, fields=None, relations=None, **extra):
    base = {"System.Rev": 3, "System.WorkItemType": "Bug", "System.State": "New", "System.Title": "t", "System.Tags": ""}
    body = {"id": number, "rev": 3, "fields": base if fields is None else fields, "relations": relations or [], **extra}
    rig.ado.reply("GET", WORK_ITEM_ROUTE.format(number), 200, body)


def test_read_item_reads_fields_tags_and_links(rig):
    relations = [
        {"rel": "ArtifactLink", "url": "vstfs:///Git/PullRequestId/a%2Fb%2F7", "attributes": {"name": "Pull Request"}},
        {"rel": "Hyperlink", "url": "https://example.test/x"},
        {"rel": "AttachedFile", "url": "https://example.test/file"},
        {"rel": "Hyperlink"},
        "junk",
    ]
    rig.boards.add_item(5, kind="Bug", state="Active", tags=" ux ;; sso;", relations=relations)
    item = rig.tracker.read_item("5")
    assert item == Item("5", 1, "Login with SSO", "Bug", "Active", ("ux", "sso"),
                        (("ArtifactLink", "vstfs:///Git/PullRequestId/a%2Fb%2F7"), ("Hyperlink", "https://example.test/x")))


@pytest.mark.parametrize("fields,relations", [
    ("not a dict", []),
    ({"System.Rev": True, "System.WorkItemType": "Bug", "System.State": "New", "System.Title": "t"}, []),
    ({"System.Rev": "3", "System.WorkItemType": "Bug", "System.State": "New", "System.Title": "t"}, []),
    ({"System.Rev": 3, "System.WorkItemType": "Bug", "System.State": "New", "System.Title": "t"},
     [{"rel": "Hyperlink", "url": "https://e.x"}] * 201),
])
def test_read_item_refuses_odd_replies(rig, fields, relations):
    scripted(rig, 42, fields, relations)
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.read_item("42")
    assert caught.value.kind == "refused"


def test_read_item_keeps_200_relations(rig):
    scripted(rig, 42, None, [{"rel": "Hyperlink", "url": f"https://e.x/{n}"} for n in range(200)])
    assert len(rig.tracker.read_item("42").links) == 200


def test_read_item_not_found_is_an_ado_error(rig):
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.read_item("404")
    assert caught.value.kind == "not_found"


def test_patch_item_prefixes_the_rev_test(rig):
    rig.boards.add_item(42)
    item = rig.tracker.patch_item("42", 1, [{"op": "add", "path": "/fields/System.State", "value": "Active"}])
    assert rig.boards.patches[-1][1][0] == {"op": "test", "path": "/rev", "value": 1}
    assert rig.boards.patches[-1][1][1]["path"] == "/fields/System.State"
    assert item.rev == 2 and item.state == "Active"
    sent = rig.requests("PATCH", "workitems/42")[0]
    assert sent["headers"]["content-type"] == "application/json-patch+json"


def test_patch_conflict_412_and_400_with_newer_rev(rig):
    rig.boards.add_item(42)
    ops = [{"op": "add", "path": "/fields/System.Tags", "value": "x"}]
    rig.boards.remove_tag(42, "nothing")  # the revision goes to 2
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.patch_item("42", 1, ops)
    assert caught.value.kind == "conflict"
    rig.boards.conflict_status = 400  # Azure answers a failed `test` with a 400 and a TF code
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.patch_item("42", 1, ops)
    assert caught.value.kind == "conflict"
    # a 400 for the current revision is not a conflict: the item did not change under us
    rig.boards.items[42]["rev"] = 2
    rig.ado.reply("PATCH", WORK_ITEM_ROUTE.format(42), 400, {"message": "bad field"})
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.patch_item("42", 2, ops)
    assert caught.value.kind == "refused" and caught.value.status == 400


def test_tags_op_case_folds(rig):
    item = Item("1", 3, "t", "User Story", "New", ("AgentFlow:In-Progress", "ux"), ())
    assert rig.tracker.tags_op(item, add="agentflow:in-progress") is None
    assert rig.tracker.tags_op(item, remove="agentflow:in-progress") == {
        "op": "replace", "path": "/fields/System.Tags", "value": "ux"}
    assert rig.tracker.tags_op(item, remove="absent") is None
    assert rig.tracker.tags_op(item, add="new") == {
        "op": "replace", "path": "/fields/System.Tags", "value": "AgentFlow:In-Progress; ux; new"}
    assert rig.tracker.tags_op(item) is None


def test_tags_op_compares_nfc(rig):
    item = Item("1", 3, "t", "Bug", "New", ("café",), ())
    assert rig.tracker.tags_op(item, add="café") is None
    assert rig.tracker.tags_op(item, remove="CAFÉ") == {
        "op": "replace", "path": "/fields/System.Tags", "value": ""}


@pytest.mark.parametrize("state,setting,expected", [
    ("New", "", ("Active", "")),
    ("Active", "", ("", "")),
    ("New", "Doing", ("", "unknown_state")),
    ("New", "Resolved", ("Resolved", "")),
])
def test_move(flow_repo, ado, monkeypatch, state, setting, expected):
    made = make(flow_repo, ado, monkeypatch, patch={"azure_boards": {"project": "Fabrikam", "state_on_start": setting}})
    item = Item("1", 3, "t", "User Story", state, (), ())
    got = made.tracker.move(item)
    to, reason = expected
    assert (got.to_state, got.reason) == (to, reason)
    if to:
        assert got.from_state == state
        assert got.ops == ({"op": "add", "path": "/fields/System.State", "value": to},)
    else:
        assert got.ops == () and got.from_state == ""


def test_move_no_in_progress_state(rig):
    rig.boards.states["User Story"] = [("New", "Proposed"), ("Done", "Completed")]
    got = rig.tracker.move(Item("1", 3, "t", "User Story", "New", (), ()))
    assert (got.ops, got.from_state, got.to_state, got.reason) == ((), "", "", "no_in_progress_state")


def test_move_leaves_an_epic_type_alone(rig):
    got = rig.tracker.move(Item("1", 3, "t", "epic", "New", (), ()))
    assert (got.ops, got.from_state, got.to_state, got.reason) == ((), "", "", "")
    assert rig.requests(fragment="states") == []


def test_move_reads_states_once_per_process(rig):
    item = Item("1", 3, "t", "User Story", "New", (), ())
    rig.tracker.move(item)
    rig.tracker.move(item)
    again = tracker_azure.for_config(rig.repo, rig.flow.cfg)
    again.move(item)
    reads = rig.requests("GET", "workitemtypes/User%20Story/states")
    assert len(reads) == 1


def test_move_unreadable_states_raise(rig):
    rig.boards.fail("GET", "wit/workitemtypes", 500)
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.move(Item("1", 3, "t", "User Story", "New", (), ()))
    assert caught.value.kind == "server"


@pytest.mark.parametrize("reply,status,expected", [
    ({"authenticatedUser": {"providerDisplayName": "Dana Lee"}}, 200, "Dana Lee"),
    ({"authenticatedUser": {"providerDisplayName": "dana@contoso.com"}}, 200, "agentflow user"),
    ({"authenticatedUser": {"providerDisplayName": "‮evil\x07" * 50}}, 200, "evil" * 25),
    ({"authenticatedUser": {"providerDisplayName": 7}}, 200, "agentflow user"),
    ({"authenticatedUser": {"providerDisplayName": "  "}}, 200, "agentflow user"),
    ({"authenticatedUser": "x"}, 200, "agentflow user"),
    ({"message": "boom"}, 500, "agentflow user"),
])
def test_display_name(rig, monkeypatch, reply, status, expected):
    monkeypatch.setattr(tracker_azure, "_NAMES", {})
    rig.ado.reply("GET", "/contoso/_apis/connectionData", status, reply)
    assert rig.tracker.display_name() == expected


def test_display_name_is_read_once_per_process(rig, monkeypatch):
    monkeypatch.setattr(tracker_azure, "_NAMES", {})
    assert rig.tracker.display_name() == "Dana Lee"
    assert rig.tracker.display_name() == "Dana Lee"
    assert len(rig.requests("GET", "connectionData")) == 1


def test_comments_post_edit_use_preview_version_and_no_format(rig):
    rig.boards.add_item(42)
    first = rig.tracker.post_comment("42", "<b>one</b>")
    second = rig.tracker.post_comment("42", "two")
    assert first.isdecimal() and first != second
    rig.tracker.edit_comment("42", first, "one, edited")
    listed = rig.tracker.comments("42")
    assert [c["text"] for c in listed] == ["two", "one, edited"]
    assert rig.boards.posts == [(42, "<b>one</b>"), (42, "two")]
    assert rig.boards.edits == [(42, int(first), "one, edited")]
    calls = rig.requests(fragment="/comments")
    assert len(calls) == 4
    for call in calls:
        query = parse_qs(call["query"])
        assert query["api-version"] == [ado_http.COMMENTS_API_VERSION] and "format" not in query
    got = [c for c in calls if c["method"] == "GET"][0]
    assert parse_qs(got["query"])["$top"] == ["20"] and parse_qs(got["query"])["order"] == ["desc"]
    for call in calls:
        if call["method"] in ("POST", "PATCH"):
            assert set(json.loads(call["body"])) == {"text"}


def test_comment_id_must_be_digits(rig):
    rig.ado.reply("POST", "/contoso/Fabrikam/_apis/wit/workItems/42/comments", 200, {"id": "12a", "text": "x"})
    rig.boards.add_item(42)
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.post_comment("42", "x")
    assert caught.value.kind == "refused"
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.edit_comment("42", "12a", "x")
    assert caught.value.kind == "refused"
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.edit_comment("42", "12345678901", "x")
    assert caught.value.kind == "refused"


def test_comments_refuses_a_reply_without_a_list(rig):
    rig.boards.add_item(42)
    rig.ado.reply("GET", "/contoso/Fabrikam/_apis/wit/workItems/42/comments", 200, {"comments": "no"})
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.comments("42")
    assert caught.value.kind == "refused"


def test_web_url(rig):
    assert rig.tracker.web_url("42") == f"{rig.ado.url}contoso/Fabrikam/_workitems/edit/42"


def test_closing_line(flow_repo, ado, monkeypatch):
    on = make(flow_repo, ado, monkeypatch, complete_on_merge=True).tracker
    off = make(flow_repo, ado, monkeypatch, complete_on_merge=False).tracker
    assert on.closing_line("42", False) == "Fixes AB#42"
    assert on.closing_line("42", True) == "AB#42"
    assert off.closing_line("42", False) == "AB#42"
    assert ado.requests == []


PR = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7"


def test_link_pr_adds_one_hyperlink_then_present(rig):
    rig.boards.add_item(42)
    assert rig.tracker.link_pr(rig.repo, "42", PR) == "relation"
    assert rig.boards.items[42]["relations"] == [{"rel": "Hyperlink", "url": PR}]
    assert rig.boards.patches[-1][1] == [{"op": "test", "path": "/rev", "value": 1},
                                         {"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": PR}}]
    assert rig.tracker.link_pr(rig.repo, "42", PR) == "present"
    assert len(rig.boards.patches) == 1


def test_link_pr_sees_artifact_link_of_the_pr(rig):
    link = {"rel": "ArtifactLink", "url": "vstfs:///Git/PullRequestId/p%2Fr%2F7", "attributes": {"name": "Pull Request"}}
    rig.boards.add_item(42, relations=[link])
    assert rig.tracker.link_pr(rig.repo, "42", PR) == "present"
    other = "https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/17"
    assert rig.tracker.link_pr(rig.repo, "42", other) == "relation"  # `...%2F7` is not pull request 17


def test_link_pr_refuses_a_url_that_is_not_one_line(rig):
    rig.boards.add_item(42)
    with pytest.raises(ValueError):
        rig.tracker.link_pr(rig.repo, "42", "javascript:alert(1)")
    with pytest.raises(ValueError):
        rig.tracker.link_pr(rig.repo, "42", PR + "\nx")
    assert rig.boards.patches == []


def test_link_pr_rereads_once_on_a_conflict(rig):
    rig.boards.add_item(42)
    rig.boards.before_patch = lambda number: rig.boards.remove_tag(number, "none") if len(rig.boards.patches) == 1 else None
    assert rig.tracker.link_pr(rig.repo, "42", PR) == "relation"
    assert len(rig.boards.patches) == 2 and rig.boards.items[42]["relations"] == [{"rel": "Hyperlink", "url": PR}]


def test_add_and_remove_label_retry_once_on_conflict(rig):
    rig.boards.add_item(42, tags="ux")
    rig.boards.before_patch = lambda number: rig.boards.remove_tag(number, "none") if len(rig.boards.patches) == 1 else None
    rig.tracker.add_label(rig.repo, "42", "agentflow:in-progress")
    assert rig.boards.items[42]["fields"]["System.Tags"] == "ux; agentflow:in-progress"
    assert len(rig.boards.patches) == 2  # the first conflicted, the second won on the new revision
    rig.boards.before_patch = None
    rig.tracker.add_label(rig.repo, "42", "agentflow:in-progress")  # present: no patch
    assert len(rig.boards.patches) == 2
    rig.boards.before_patch = lambda number: rig.boards.remove_tag(number, "none")
    with pytest.raises(ado_http.AdoError) as caught:  # a second conflict is not retried
        rig.tracker.remove_label(rig.repo, "42", "ux")
    assert caught.value.kind == "conflict"
    rig.boards.before_patch = None
    rig.tracker.remove_label(rig.repo, "42", "ux")
    assert rig.boards.items[42]["fields"]["System.Tags"] == "agentflow:in-progress"
    count = len(rig.boards.patches)
    rig.tracker.remove_label(rig.repo, "42", "absent")  # absent is no error and no patch
    assert len(rig.boards.patches) == count


def test_plain_comment_is_escaped_and_cut(rig, tmp_path):
    rig.boards.add_item(42)
    body = tmp_path / "body.md"
    body.write_text("<b>x</b>\nline", encoding="utf-8")
    rig.tracker.comment(rig.repo, "42", body)
    assert rig.boards.posts == [(42, "&lt;b&gt;x&lt;/b&gt;<br>line")]
    body.write_text("a" * 70_000, encoding="utf-8")
    rig.tracker.comment(rig.repo, "42", body)
    sent = rig.boards.posts[-1][1]
    assert len(sent) <= tracker_azure.COMMENT_MAX and sent.endswith("(cut)") and sent.startswith("aaa")


def test_create_label_is_a_noop(rig):
    assert rig.tracker.create_label(rig.repo, "agentflow:in-progress", "desc") is None
    assert rig.ado.requests == []


def test_inherited_unbuilt_replies(rig):
    assert rig.tracker.open_issues(rig.repo, "x", 5) == ([], False)
    assert rig.tracker.issue_state(rig.repo, "42") is None
    assert rig.tracker.issue_status_facts(rig.repo, "42") == (None, False)
    with pytest.raises(HostError) as caught:
        rig.tracker.create_issue(rig.repo, "t", Path("b.md"), [])
    assert str(caught.value) == integrations.NOT_YET_FINDINGS
    assert rig.ado.requests == []


def test_a_missing_connection_is_an_auth_error(flow_repo, ado, monkeypatch):
    made = make(flow_repo, ado, monkeypatch)
    from conftest import user_config_file

    user_config_file().write_text("github:\n  enabled: true\nazure_devops:\n  enabled: true\n", encoding="utf-8")
    with pytest.raises(ado_http.AdoError) as caught:
        made.tracker.read_item("42")
    assert caught.value.kind == "auth" and ado.requests == []


def test_an_azure_repos_forge_takes_the_project_from_origin(flow_repo, ado, monkeypatch):
    made = make(flow_repo, ado, monkeypatch, forge="azure_repos", patch={"azure_boards": {"project": ""}})
    assert integrations_run.boards_project(made.repo, made.flow.cfg) == "Fabrikam"
    made.boards.add_item(3)
    assert made.tracker.read_item("3").number == "3"


def test_boards_project_and_azure_off(flow_repo, ado, monkeypatch):
    made = make(flow_repo, ado, monkeypatch)
    cfg = made.flow.cfg
    assert integrations_run.boards_project(made.repo, cfg) == "Fabrikam"
    assert integrations_run.azure_off(cfg) is False
    import dataclasses

    assert integrations_run.azure_off(dataclasses.replace(cfg, switches=integrations.Switches(True, False))) is True
    assert integrations_run.azure_off(dataclasses.replace(cfg, hosts=integrations.GITHUB_ONLY,
                                                          switches=integrations.Switches(True, False))) is False
    assert integrations_run.boards_project(made.repo, dataclasses.replace(cfg, hosts=integrations.GITHUB_ONLY)) == ""


def test_the_token_is_never_kept_or_sent_outside_the_header(rig):
    rig.boards.add_item(42)
    rig.tracker.read_item("42")
    assert not any(isinstance(v, str) and leaks(v) for v in vars(rig.tracker).values())
    assert not leaks([{k: v for k, v in r.items() if k not in ("auth", "headers")} for r in rig.ado.requests])

