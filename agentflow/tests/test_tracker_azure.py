"""`tracker_azure.AzureTracker` (issue-160, slice A6, task 4): the Boards tracker, against the fake Boards server."""

from __future__ import annotations

import json
import os
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import parse_qs

import azure_fixture
import pytest
from fake_ado import FakeAdo, leaks, relation

from agentflow import ado_http, boards_sync, integrations, integrations_run, tracker, tracker_azure
from agentflow.claims_boards import progress_text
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
    assert rig.tracker.issue_status_facts(rig.repo, "42") == (None, False)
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



# ---------------------------------------------------------------------- the Backlog's reads (issue-161, slice A7)

PRED = "System.LinkTypes.Dependency-Reverse"
RUN_ID = "20261211-1138-feature-ab-123-login-sso"
WHEN = datetime(2026, 12, 11, 14, 20, tzinfo=UTC)


def sync_rig(flow_repo, ado, monkeypatch, tag="*", **azure):
    patch = {"tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam", "sync_tag": tag, **azure}}
    return make(flow_repo, ado, monkeypatch, patch=patch)


@pytest.fixture
def srig(flow_repo, ado, monkeypatch):
    return sync_rig(flow_repo, ado, monkeypatch)


def note_progress(boards, number, run=RUN_ID, phase="build"):
    text = progress_text(by="Lee Dana", run=run, phase=phase, position=None, when=WHEN, pr=None, final=None)
    with boards._lock:
        cid = boards._next_comment
        boards._next_comment += 1
        boards.comments.setdefault(number, []).append(
            {"id": cid, "text": text, "createdBy": {"displayName": "Lee Dana"}, "modifiedDate": "2026-12-11T14:20:00Z",
             "isDeleted": False})


def test_read_cards_one_query_one_batch(srig):
    srig.boards.add_item(5, kind="Bug")
    srig.boards.add_item(7)
    cards, key, note = srig.tracker.read_cards()
    assert [c["number"] for c in cards] == ["5", "7"]
    assert [c["lane"] for c in cards] == ["bug", srig.flow.cfg.issues.sync_lane]
    assert key == boards_sync.cache_key(srig.flow.cfg.azure_boards) and key.startswith("boards:") and note == ""
    assert len(srig.boards.queries) == 1
    assert srig.boards.batches == [{"ids": [5, 7], "$expand": "Relations", "errorPolicy": "Omit"}]
    sent = srig.requests("POST", "wiql")[0]
    assert parse_qs(sent["query"])["$top"] == [str(boards_sync.WIQL_TOP)]
    assert all(c["claim"] is None for c in cards)


@pytest.mark.parametrize("tag, words", [("*", ""), ("agentflow", " tagged 'agentflow'")])
def test_read_cards_caps_at_100_with_note(flow_repo, ado, monkeypatch, tag, words):
    made = sync_rig(flow_repo, ado, monkeypatch, tag=tag)
    for number in range(1, 102):
        made.boards.add_item(number)
    cards, _, note = made.tracker.read_cards()
    assert len(cards) == 100 and cards[-1]["number"] == "100"
    assert note == f"only the first 100 work items{words} are shown"
    assert made.boards.batches[0]["ids"] == list(range(1, 101))


def test_read_cards_exactly_100_has_no_note(srig):
    for number in range(1, 101):
        srig.boards.add_item(number)
    cards, _, note = srig.tracker.read_cards()
    assert len(cards) == 100 and note == ""


def test_read_cards_query_holds_closed_states(srig):
    srig.boards.states["Bug"] = [*srig.boards.states["Bug"], ("Removed", "Removed")]
    srig.boards.add_item(5)
    srig.tracker.read_cards()
    assert "[System.State] NOT IN ('Closed', 'Removed')" in srig.boards.queries[0]
    assert "'Resolved'" not in srig.boards.queries[0]


def test_read_cards_drops_a_closed_item_the_query_returned(srig):
    srig.boards.add_item(5, state="Closed")
    srig.boards.add_item(6, state="Active")
    cards, _, _ = srig.tracker.read_cards()
    assert [c["number"] for c in cards] == ["6"]


def test_read_cards_refuses_bad_grammar_before_any_request(flow_repo, ado, monkeypatch):
    made = sync_rig(flow_repo, ado, monkeypatch, area_path="Fabrikam\\a*b")
    with pytest.raises(ValueError, match="azure_boards.area_path cannot be used in a query"):
        made.tracker.read_cards()
    assert ado.requests == []


def test_read_cards_refuses_empty_sync_tag(flow_repo, ado, monkeypatch):
    made = sync_rig(flow_repo, ado, monkeypatch, tag="")
    with pytest.raises(ValueError) as caught:
        made.tracker.read_cards()
    assert str(caught.value) == 'set azure_boards.sync_tag to a tag, or "*", to choose what to import'
    assert ado.requests == []


def test_read_cards_linked_outside_in_one_fields_batch(srig):
    srig.boards.add_item(5, relations=[relation(PRED, 9)])
    srig.boards.add_item(9, state="Closed")
    srig.boards.wiql_ids = [5]
    cards, _, note = srig.tracker.read_cards()
    assert cards[0]["blocked_by"] == [{"number": "9", "state": "closed", "repo": None}] and cards[0]["deps_complete"]
    assert note == ""
    assert len(srig.boards.batches) == 2
    second = srig.boards.batches[1]
    assert second["ids"] == [9] and "$expand" not in second
    assert second["fields"] == ["System.Id", "System.WorkItemType", "System.State"]


def test_read_cards_linked_in_the_list_needs_no_second_batch(srig):
    srig.boards.add_item(5, relations=[relation(PRED, 7)])
    srig.boards.add_item(7)
    cards, _, _ = srig.tracker.read_cards()
    assert cards[0]["blocked_by"] == [{"number": "7", "state": "open", "repo": None}]
    assert len(srig.boards.batches) == 1


def test_read_cards_linked_batch_fails_is_unknown_bad(srig):
    srig.boards.add_item(5, relations=[relation(PRED, 9)])
    srig.boards.add_item(9)
    srig.boards.wiql_ids = [5]
    srig.boards.fail("POST", "wit/workitemsbatch", 503, after=1)  # the main batch passes, the linked one fails
    cards, _, note = srig.tracker.read_cards()
    assert cards[0]["blocked_by"] == [] and cards[0]["deps_note"] == boards_sync.UNKNOWN_BAD
    assert cards[0]["deps_complete"] is False and note == ""


def test_read_cards_unknown_type_dropped(srig):
    srig.boards.states.pop("Bug")  # Bug is in the pack's types: its states route is a 404 now
    srig.boards.add_item(5, kind="Bug")
    srig.boards.add_item(6)
    cards, _, _ = srig.tracker.read_cards()
    assert [c["number"] for c in cards] == ["6"]
    assert "'Bug'" in srig.boards.queries[0]  # a type whose states cannot be read stays in the query


def test_read_cards_5xx_raises(srig):
    srig.boards.add_item(5)
    srig.boards.fail("POST", "wit/wiql", 503)
    with pytest.raises(ado_http.AdoError) as caught:
        srig.tracker.read_cards()
    assert caught.value.kind == "server"


def test_read_cards_states_5xx_raises(srig):
    srig.boards.add_item(5)
    srig.boards.fail("GET", "wit/workitemtypes", 503)
    with pytest.raises(ado_http.AdoError) as caught:
        srig.tracker.read_cards()
    assert caught.value.kind == "server" and srig.boards.queries == []


def test_read_cards_odd_wiql_reply_is_refused(srig):
    srig.ado.reply("POST", "/contoso/Fabrikam/_apis/wit/wiql", 200, {"workItems": "no"})
    with pytest.raises(ado_http.AdoError) as caught:
        srig.tracker.read_cards()
    assert caught.value.kind == "refused"


def test_read_cards_keeps_distinct_checked_ids(srig):
    srig.boards.add_item(5)
    srig.ado.reply("POST", "/contoso/Fabrikam/_apis/wit/wiql", 200,
                   {"workItems": [{"id": 5}, {"id": 5}, {"id": "7"}, {"id": True}, {"id": 0}, {"id": -3}, "x", {"id": 5}]})
    cards, _, note = srig.tracker.read_cards()
    assert [c["number"] for c in cards] == ["5"] and srig.boards.batches[0]["ids"] == [5] and note == ""


def test_sync_reads_progress_claims(srig):
    tag = srig.flow.cfg.azure_boards.in_progress_tag
    srig.boards.add_item(5, tags=tag)
    srig.boards.add_item(6)
    note_progress(srig.boards, 5)
    cards, key, note = tracker_azure.sync(srig.flow.cfg, srig.repo)
    assert cards[0]["claim"] == {"by": "Lee Dana", "run": RUN_ID, "phase": "build", "updated": "2026-12-11 14:20 UTC"}
    assert cards[1]["claim"] is None and note == "" and key.startswith("boards:")
    assert [r["path"] for r in srig.requests("GET", "comments")] == ["/contoso/Fabrikam/_apis/wit/workItems/5/comments"]


def test_sync_unknown_owner_and_failed_comment(srig):
    tag = srig.flow.cfg.azure_boards.in_progress_tag
    srig.boards.add_item(5, tags=tag)
    srig.boards.add_item(6, tags=tag)
    note_progress(srig.boards, 6)
    srig.boards.fail("GET", "wit/workItems/6/comments", 503)
    cards, _, note = tracker_azure.sync(srig.flow.cfg, srig.repo)
    assert cards[0]["claim"] == dict(boards_sync.UNKNOWN_CLAIM) == cards[1]["claim"]
    assert note == "the progress of 1 taken work items could not be read"


def test_sync_joins_the_capped_note_and_the_comment_note(flow_repo, ado, monkeypatch):
    made = sync_rig(flow_repo, ado, monkeypatch)
    tag = made.flow.cfg.azure_boards.in_progress_tag
    for number in range(1, 102):
        made.boards.add_item(number, tags=tag if number == 1 else "")
    made.boards.fail("GET", "wit/workItems/1/comments", 503)
    _, _, note = tracker_azure.sync(made.flow.cfg, made.repo)
    assert note == "only the first 100 work items are shown; the progress of 1 taken work items could not be read"


def test_sync_claims_off_reads_no_comment(flow_repo, ado, monkeypatch):
    made = make(flow_repo, ado, monkeypatch, patch={
        "tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam", "sync_tag": "*"},
        "backlog": {"claims": False}})
    made.boards.add_item(5, tags=made.flow.cfg.azure_boards.in_progress_tag)
    cards, _, note = tracker_azure.sync(made.flow.cfg, made.repo)
    assert cards[0]["in_progress"] is True and cards[0]["claim"] is None and note == ""
    assert made.requests("GET", "comments") == []


def test_no_sentinel_in_state_after_sync(srig):
    srig.boards.add_item(5, tags=srig.flow.cfg.azure_boards.in_progress_tag)
    srig.boards.add_item(6, relations=[relation(PRED, 5)])
    note_progress(srig.boards, 5)
    values = tracker_azure.sync(srig.flow.cfg, srig.repo)
    root = Path(os.environ["XDG_STATE_HOME"])
    files = [p.read_bytes().decode("utf-8", "replace") for p in root.rglob("*") if p.is_file()]
    assert not leaks(values, *files)


def test_status_closed_tags_and_predecessors(srig):
    srig.boards.add_item(5, state="Active", tags="a; b", relations=[relation(PRED, 8), relation(PRED, 9),
                                                                   relation("System.LinkTypes.Dependency-Forward", 3)])
    srig.boards.add_item(8, state="Closed")
    srig.boards.add_item(9, state="New")
    status = srig.tracker.status("5")
    assert status.closed is False and status.tags == ("a", "b") and status.deps_note == ""
    assert status.blocked_by == ({"number": "8", "state": "closed", "repo": None},
                                 {"number": "9", "state": "open", "repo": None})
    assert srig.boards.batches == [{"ids": [8, 9], "fields": ["System.Id", "System.WorkItemType", "System.State"],
                                    "errorPolicy": "Omit"}]
    srig.boards.add_item(6, state="Closed")
    assert srig.tracker.status("6").closed is True
    srig.boards.states["Bug"] = [*srig.boards.states["Bug"], ("Removed", "Removed")]
    srig.boards.add_item(7, kind="Bug", state="Removed")
    assert srig.tracker.status("7").closed is True


def test_status_without_predecessors_reads_no_batch(srig):
    srig.boards.add_item(5)
    status = srig.tracker.status("5")
    assert status.blocked_by == () and status.deps_note == "" and srig.boards.batches == []


def test_status_more_than_refs_max_truncated(srig):
    srig.boards.add_item(1, relations=[relation(PRED, n) for n in range(10, 10 + boards_sync.REFS_MAX + 1)])
    for number in range(10, 10 + boards_sync.REFS_MAX + 1):
        srig.boards.add_item(number)
    status = srig.tracker.status("1")
    assert status.deps_note == boards_sync.UNKNOWN_TRUNCATED and len(status.blocked_by) == boards_sync.REFS_MAX
    assert len(srig.boards.batches[0]["ids"]) == boards_sync.REFS_MAX


def test_status_bad_predecessor_url(srig):
    bad = {"rel": PRED, "url": "https://evil.example/_apis/wit/workItems/9", "attributes": {}}
    srig.boards.add_item(5, relations=[bad, relation(PRED, 8)])
    srig.boards.add_item(8)
    status = srig.tracker.status("5")
    assert status.deps_note == boards_sync.UNKNOWN_BAD
    assert status.blocked_by == ({"number": "8", "state": "open", "repo": None},)
    assert srig.tracker.read_item("5").predecessor_bad is True


def test_status_failed_linked_batch_is_unknown_bad(srig):
    srig.boards.add_item(5, relations=[relation(PRED, 8)])
    srig.boards.add_item(8)
    srig.boards.fail("POST", "wit/workitemsbatch", 503)
    status = srig.tracker.status("5")
    assert status.blocked_by == () and status.deps_note == boards_sync.UNKNOWN_BAD


def test_status_unreadable_item_or_states_raises(srig):
    with pytest.raises(ado_http.AdoError) as caught:
        srig.tracker.status("404")
    assert caught.value.kind == "not_found"
    srig.boards.add_item(5, kind="Task")  # no states route for it
    with pytest.raises(ado_http.AdoError) as other:
        srig.tracker.status("5")
    assert other.value.kind == "refused"


def test_item_predecessors_parsed_with_defaults():
    plain = Item("1", 2, "t", "Bug", "New", (), ())
    assert plain.predecessors == () and plain.predecessor_bad is False
    item = tracker_azure._item("5", {"fields": {"System.WorkItemType": "Bug", "System.State": "New", "System.Rev": 1},
                                      "relations": [relation(PRED, 8), relation(PRED, 8), relation(PRED, 9)]},
                               "dev.azure.com")
    assert item.predecessors == ("8", "9") and item.predecessor_bad is False and item.links == ()


def test_issue_state_open_closed(srig):
    srig.boards.add_item(5, state="Active")
    srig.boards.add_item(6, state="Closed")
    assert srig.tracker.issue_state(srig.repo, "5") == {"state": "OPEN"}
    assert srig.tracker.issue_state(srig.repo, "6") == {"state": "CLOSED"}
    srig.boards.add_item(7, kind="Task")
    with pytest.raises(ado_http.AdoError) as caught:
        srig.tracker.issue_state(srig.repo, "7")
    assert caught.value.kind == "refused"
    with pytest.raises(ado_http.AdoError):
        srig.tracker.issue_state(srig.repo, "404")


def test_the_reply_cap_of_a_batch_is_the_sync_cap(srig, monkeypatch):
    seen = []
    real = ado_http.request

    def spy(*args, **kwargs):
        seen.append((args[2], args[3], kwargs.get("limit")))
        return real(*args, **kwargs)

    monkeypatch.setattr(ado_http, "request", spy)
    srig.boards.add_item(5)
    srig.tracker.read_cards()
    assert [limit for method, path, limit in seen if path[-1] == "workitemsbatch"] == [tracker_azure.SYNC_REPLY_MAX]


# ---------------------------------------------------------------------- filing a finding (issue-162, slice A8)

PARENT = "System.LinkTypes.Hierarchy-Reverse"
RELATED = "System.LinkTypes.Related"
LABELS = ("agentflow:review-finding", "severity:medium")


def finding_body(tmp_path, text="<ul><li>x</li></ul>"):
    body = tmp_path / "finding.html"
    body.write_text(text, encoding="utf-8")
    return body


def filing(tmp_path, **extra):
    base = {"parent": "42", "pr_url": PR}
    return tracker.Filing("A finding", finding_body(tmp_path), LABELS, **{**base, **extra})


def parent_url(rig, number="42"):
    return f"{ado_http.base_url(rig.tracker._connection())}_apis/wit/workItems/{number}"


def writes_to(rig, number):
    return [ops for n, ops in rig.boards.patches if n == number]


def link_ops(rig, number=1000):
    return [op["value"]["rel"] for ops in writes_to(rig, number) for op in ops if op["path"] == "/relations/-"]


def story(rig, area="P\\Team A", kind="User Story"):
    rig.boards.add_item(42, kind=kind, fields={"System.AreaPath": area} if area is not None else None)


def test_the_tracker_says_how_it_files(rig):
    assert rig.tracker.finding_format == "html" and rig.tracker.ref_prefix == "AB#"
    assert not hasattr(integrations.UnbuiltTracker, "create_issue")


def test_file_finding_with_a_parent(rig, tmp_path):
    story(rig)
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert filed == tracker.Filed(1000, rig.tracker.web_url("1000"), "parent", "")
    post = rig.requests("POST")
    assert len(post) == 1 and post[0]["path"].endswith("/wit/workitems/%24Task")
    kind, ops = rig.boards.created[0]
    assert kind == "Task" and ops == [
        {"op": "add", "path": "/fields/System.Title", "value": "A finding"},
        {"op": "add", "path": "/fields/System.Description", "value": "<ul><li>x</li></ul>"},
        {"op": "add", "path": "/fields/System.Tags", "value": "agentflow:review-finding; severity:medium"},
        {"op": "add", "path": "/fields/System.AreaPath", "value": "P\\Team A"},
        {"op": "add", "path": "/relations/-", "value": {"rel": "Hyperlink", "url": PR}},
    ]
    assert not any(word in op["path"] for op in ops for word in ("Iteration", "Severity", "Priority", "ReproSteps"))
    assert rig.boards.patches == [(1000, [
        {"op": "test", "path": "/rev", "value": 1},
        {"op": "add", "path": "/relations/-", "value": {"rel": PARENT, "url": parent_url(rig)}},
    ])]
    assert writes_to(rig, 42) == [] and rig.boards.items[42]["relations"] == []


def test_file_finding_with_an_epic_parent_is_related(rig, tmp_path):
    story(rig, kind="epic")  # the pack's epic_types hold "Epic": the compare folds the case
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert filed.link == "related" and filed.number == 1000
    assert link_ops(rig) == [RELATED]
    assert rig.boards.items[1000]["relations"][-1] == {"rel": RELATED, "url": parent_url(rig)}


def test_file_finding_refused_parent_falls_back_to_related(rig, tmp_path):
    story(rig)
    rig.boards.refuse_relation(PARENT)
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert filed.link == "related" and filed.error == ""
    assert link_ops(rig) == [PARENT, RELATED]
    assert [r["rel"] for r in rig.boards.items[1000]["relations"]] == ["Hyperlink", RELATED]


def test_file_finding_both_refused_is_failed(rig, tmp_path):
    story(rig)
    rig.boards.refuse_relation(PARENT)
    rig.boards.refuse_relation(RELATED)
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert filed.link == "failed" and filed.number == 1000 and filed.error
    assert link_ops(rig) == [PARENT, RELATED]


def test_file_finding_network_error_on_the_parent_link_is_failed(rig, tmp_path):
    story(rig)
    rig.boards.fail("PATCH", "wit/workitems/1000", 503)
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert filed.link == "failed" and filed.number == 1000 and filed.error
    assert len(rig.requests("PATCH")) == 1 and link_ops(rig) == []  # no Related write after a 5xx


def test_file_finding_conflict_is_reread_once(rig, tmp_path):
    story(rig)
    rig.boards.before_patch = lambda n: rig.boards.remove_tag(n, "none") if len(rig.boards.patches) == 1 else None
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert filed.link == "parent"
    assert [ops[0]["value"] for ops in writes_to(rig, 1000)] == [1, 2]  # the second write used the new revision
    assert [r["rel"] for r in rig.boards.items[1000]["relations"]] == ["Hyperlink", PARENT]


def test_file_finding_unreadable_parent(rig, tmp_path):
    rig.boards.add_item(42, fields={"System.AreaPath": "P\\Team A"})
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path, parent="77"))
    assert filed.link == "failed" and filed.number == 1000 and filed.error
    assert not any(op["path"] == "/fields/System.AreaPath" for op in rig.boards.created[0][1])
    assert rig.boards.patches == []


def test_file_finding_parent_not_a_number(rig, tmp_path):
    story(rig)
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path, parent="AB#42"))
    assert filed.link == "failed" and filed.error == str(ado_http.AdoError("refused")) and filed.number == 1000
    assert rig.requests("GET") == [] and rig.boards.patches == []
    assert len(rig.boards.created) == 1


def test_file_finding_no_parent(flow_repo, ado, monkeypatch, tmp_path):
    made = make(flow_repo, ado, monkeypatch, patch={"azure_boards": {"project": "Fabrikam", "area_path": "P\\Pack"}})
    filed = made.tracker.file_finding(made.repo, filing(tmp_path, parent=""))
    assert filed.link == "none" and filed.number == 1000 and filed.url == made.tracker.web_url("1000")
    assert made.boards.patches == [] and made.requests("GET") == []
    assert {"op": "add", "path": "/fields/System.AreaPath", "value": "P\\Pack"} in made.boards.created[0][1]


def test_file_finding_no_parent_no_pack_area_sends_no_area(rig, tmp_path):
    rig.tracker.file_finding(rig.repo, filing(tmp_path, parent=""))
    assert not any(op["path"] == "/fields/System.AreaPath" for op in rig.boards.created[0][1])


@pytest.mark.parametrize("area", ["P\\a*b", "P\\\\Q", "P\\ Team", "\\".join("abcdefghijklmno")])
def test_file_finding_parent_area_that_fails_path_problem(flow_repo, ado, monkeypatch, tmp_path, area):
    made = make(flow_repo, ado, monkeypatch, patch={"azure_boards": {"project": "Fabrikam", "area_path": "P\\Pack"}})
    made.boards.add_item(42, fields={"System.AreaPath": area})
    assert boards_sync.path_problem(made.tracker.read_item("42").area)
    made.tracker.file_finding(made.repo, filing(tmp_path))
    assert {"op": "add", "path": "/fields/System.AreaPath", "value": "P\\Pack"} in made.boards.created[0][1]


def test_file_finding_failed_create_raises(rig, tmp_path):
    story(rig)
    rig.boards.fail("POST", "wit/workitems/$", 500)
    with pytest.raises(ado_http.AdoError):
        rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert rig.boards.created == [] and rig.boards.patches == []


@pytest.mark.parametrize("odd", ["7", True, 7.5, None])
def test_file_finding_reply_without_an_integer_id_is_a_value_error(rig, tmp_path, odd):
    story(rig)
    rig.boards.create_reply = lambda reply: {**reply, "id": odd}
    with pytest.raises(ValueError):
        rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert rig.boards.patches == []


def test_file_finding_reply_id_out_of_range_is_refused(rig, tmp_path):
    story(rig)
    rig.boards.create_reply = lambda reply: {**reply, "id": 2**31}
    with pytest.raises(ado_http.AdoError) as caught:
        rig.tracker.file_finding(rig.repo, filing(tmp_path))
    assert caught.value.kind == "refused"


@pytest.mark.parametrize("url", ["", "javascript:x"])
def test_file_finding_no_pr_url_no_hyperlink(rig, tmp_path, url):
    story(rig)
    rig.tracker.file_finding(rig.repo, filing(tmp_path, pr_url=url))
    assert not any(op["path"] == "/relations/-" for op in rig.boards.created[0][1])


def test_file_finding_spaced_type(flow_repo, ado, monkeypatch, tmp_path):
    made = make(flow_repo, ado, monkeypatch, patch={"azure_boards": {"project": "Fabrikam", "finding_type": "User Story"}})
    made.boards.add_item(42)
    made.tracker.file_finding(made.repo, filing(tmp_path))
    assert made.requests("POST")[0]["path"].endswith("/workitems/%24User%20Story")
    assert made.boards.created[0][0] == "User Story"
    assert made.boards.items[1000]["fields"]["System.WorkItemType"] == "User Story"


def test_file_finding_cuts_a_long_description(rig, tmp_path):
    story(rig)
    body = finding_body(tmp_path, "a" * 70_000)
    rig.tracker.file_finding(rig.repo, tracker.Filing("t", body, (), parent="", pr_url=""))
    ops = rig.boards.created[0][1]
    sent = next(op["value"] for op in ops if op["path"] == "/fields/System.Description")
    assert len(sent) <= tracker_azure.COMMENT_MAX and sent.endswith("(cut)")
    assert not any(op["path"] == "/fields/System.Tags" for op in ops)  # no label, no tag op


def test_item_reads_area(rig):
    rig.boards.add_item(42, fields={"System.AreaPath": "P\\Team A"})
    rig.boards.add_item(43)
    assert rig.tracker.read_item("42").area == "P\\Team A"
    assert rig.tracker.read_item("43").area == ""


def test_no_sentinel_leaks_when_filing(rig, tmp_path):
    story(rig)
    filed = rig.tracker.file_finding(rig.repo, filing(tmp_path))
    state_home = Path(os.environ["XDG_STATE_HOME"])
    files = [p.read_text(errors="replace") for root in (tmp_path, state_home) for p in root.rglob("*") if p.is_file()]
    bodies = [r["body"] for r in rig.ado.requests]
    assert not leaks(filed, files, bodies, rig.boards.created, rig.boards.patches)
