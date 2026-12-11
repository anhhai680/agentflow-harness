"""The tracker seam (docs/agentflow-issue-155-proposal.md C2): `tracker.py` is pure, `tracker_github.py` runs `gh` with
the argv, retries and error text the callers used to carry."""

from __future__ import annotations

import ast
import dataclasses
import json
import subprocess
from pathlib import Path

import pytest

from agentflow import feature_lane, forge, intake, tracker, tracker_github
from agentflow.forge_github import GhError
from agentflow.tracker import WorkItem
from agentflow.tracker_github import ISSUE_LIST_FIELDS, ISSUE_LIST_FIELDS_OLD, TRACKER, create_argv


def _argv(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_for_repo_returns_one_github_tracker(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("for_repo ran a process")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    one = tracker.for_repo(tmp_path)
    assert one is tracker.for_repo("nowhere", cfg=object()) is tracker.for_repo(Path("."))
    assert one is TRACKER
    assert one.name == "github"


def test_work_item_is_frozen():
    item = WorkItem(id="7", title="T", kind="issue", state="open", tags=("a",), parent="1", predecessors=("2",),
                    url="https://github.com/acme/repo/issues/7", text="body")
    assert (item.id, item.title, item.kind, item.state, item.tags, item.parent, item.predecessors, item.url,
            item.text) == ("7", "T", "issue", "open", ("a",), "1", ("2",), "https://github.com/acme/repo/issues/7",
                           "body")
    for field in dataclasses.fields(item):
        with pytest.raises(dataclasses.FrozenInstanceError):
            setattr(item, field.name, "other")


def test_issue_runs_intakes_argv(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE", json.dumps({"title": "T", "body": "B", "url": "u", "labels": []}))
    reply = tracker.for_repo(tmp_path).issue(tmp_path, "7")
    assert reply == {"title": "T", "body": "B", "url": "u", "labels": []}
    assert _argv(gh) == [["issue", "view", "7", "--json", "title,body,url,labels"]]


def test_issue_with_no_object_raises(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE", "[]")
    with pytest.raises(GhError, match=r"^gh issue view 7 printed no issue$"):
        TRACKER.issue(tmp_path, "7")


def test_issue_state_runs_module_queues_argv(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE", '{"state": "CLOSED"}')
    assert TRACKER.issue_state(tmp_path, "7") == {"state": "CLOSED"}
    assert _argv(gh) == [["issue", "view", "7", "--json", "state"]]


def test_open_issues_runs_the_full_field_list(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", '[{"number": 3}]')
    assert TRACKER.open_issues(tmp_path, None, 100) == ([{"number": 3}], False)
    assert TRACKER.open_issues(tmp_path, "x", 7) == ([{"number": 3}], False)
    assert _argv(gh) == [
        ["issue", "list", "--state", "open", "--json", ISSUE_LIST_FIELDS, "--limit", "100"],
        ["issue", "list", "--label", "x", "--state", "open", "--json", ISSUE_LIST_FIELDS, "--limit", "7"],
    ]


def test_open_issues_retries_an_old_gh(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_OLD", "1")
    monkeypatch.setenv("FAKE_GH_ISSUE_LIST", '[{"number": 3}]')
    assert TRACKER.open_issues(tmp_path, "x", 100) == ([{"number": 3}], True)
    assert _argv(gh) == [
        ["issue", "list", "--label", "x", "--state", "open", "--json", ISSUE_LIST_FIELDS, "--limit", "100"],
        ["issue", "list", "--label", "x", "--state", "open", "--json", ISSUE_LIST_FIELDS_OLD, "--limit", "100"],
    ]


def test_open_issues_raises_any_other_first_failure(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL", "1")
    with pytest.raises(GhError, match="failing as asked"):
        TRACKER.open_issues(tmp_path, None, 100)
    assert len(_argv(gh)) == 1


def test_open_issues_raises_when_the_retry_fails_too(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_OLD", "1")
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "issue list --state open --json " + ISSUE_LIST_FIELDS_OLD)
    with pytest.raises(GhError):
        TRACKER.open_issues(tmp_path, None, 100)
    assert len(_argv(gh)) == 2


def test_issue_status_facts_retries_an_old_gh(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_OLD", "1")
    monkeypatch.setenv("FAKE_GH_ISSUE", '{"state": "OPEN", "labels": []}')
    assert TRACKER.issue_status_facts(tmp_path, "7") == ({"state": "OPEN", "labels": []}, True)
    assert _argv(gh) == [["issue", "view", "7", "--json", "state,labels,blockedBy"],
                         ["issue", "view", "7", "--json", "state,labels"]]


def test_issue_status_facts_asks_once_for_a_current_gh(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_ISSUE", '{"state": "OPEN", "labels": []}')
    assert TRACKER.issue_status_facts(tmp_path, "7") == ({"state": "OPEN", "labels": []}, False)
    assert _argv(gh) == [["issue", "view", "7", "--json", "state,labels,blockedBy"]]


def test_labels_and_comment_run_todays_argv(tmp_path, gh):
    body = tmp_path / "body.md"
    body.write_text("hello", encoding="utf-8")
    TRACKER.add_label(tmp_path, "7", "x")
    TRACKER.remove_label(tmp_path, "7", "x")
    TRACKER.create_label(tmp_path, "x")
    TRACKER.create_label(tmp_path, "x", "d")
    TRACKER.comment(tmp_path, "7", body)
    assert _argv(gh) == [
        ["issue", "edit", "7", "--add-label", "x"],
        ["issue", "edit", "7", "--remove-label", "x"],
        ["label", "create", "x"],
        ["label", "create", "x", "--description", "d"],
        ["issue", "comment", "7", "--body-file", str(body)],
    ]


def test_a_failing_gh_call_raises_with_gh_s_message(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "label create")
    with pytest.raises(GhError, match=r"^fake gh: failing as asked$"):
        TRACKER.create_label(tmp_path, "x")


def test_create_issue_returns_the_url(tmp_path, gh):
    body = tmp_path / "body.md"
    body.write_text("hello", encoding="utf-8")
    url = TRACKER.create_issue(tmp_path, "T", body, ["a"])
    assert url == "https://github.com/acme/repo/issues/101"
    assert _argv(gh) == [create_argv("T", str(body), ["a"])]
    assert create_argv("T", "/b", ["a", "b"]) == ["issue", "create", "--title", "T", "--body-file", "/b",
                                                  "--label", "a", "--label", "b"]


def test_create_issue_failure_carries_gh_s_message(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "issue create")
    with pytest.raises(GhError, match=r"^fake gh: failing as asked$"):
        TRACKER.create_issue(tmp_path, "T", tmp_path / "b.md", [])


def test_link_pr_is_the_api_link(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_CLOSING", "7")
    assert TRACKER.link_pr(tmp_path, "7", "https://github.com/acme/repo/pull/42") == "keyword"
    assert _argv(gh) == [["pr", "view", "https://github.com/acme/repo/pull/42", "--json",
                          "id,closingIssuesReferences"]]


def test_link_pr_refuses_a_bad_node_id_before_the_mutation(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_PR_ID", "bad id; rm")
    with pytest.raises(ValueError, match="no valid node id"):
        TRACKER.link_pr(tmp_path, "7", "https://github.com/acme/repo/pull/42")
    assert not any(call[:2] == ["api", "graphql"] for call in _argv(gh))


def test_closing_line(gh):
    assert TRACKER.closing_line("7", False) == "Closes #7"
    assert TRACKER.closing_line("7", True) == "Refs #7"
    assert not gh.exists()


def test_issue_line_uses_the_tracker():
    assert feature_lane.issue_line({}, TRACKER) is None
    assert feature_lane.issue_line({"issue": 7}, TRACKER) == "Closes #7"
    assert feature_lane.issue_line({"issue": 7, "issue_epic": True}, TRACKER) == "Refs #7"


def test_issue_line_azure_repos_with_boards():
    from types import SimpleNamespace

    from agentflow import config, tracker_azure

    boards = tracker_azure.for_config(Path("."), SimpleNamespace(azure_boards=config.AzureBoardsPolicy()))
    assert feature_lane.issue_line({"issue": "12"}, boards, forge_name="azure_repos") == "AB#12"
    assert feature_lane.issue_line({"issue": "12", "issue_epic": True}, boards, forge_name="azure_repos") == "AB#12"
    assert feature_lane.issue_line({"issue": 12}, boards, forge_name=forge.AZURE_REPOS) == "AB#12"
    assert feature_lane.issue_line({"issue": "1234567890"}, boards, forge_name="azure_repos") == "AB#1234567890"
    for bad in ("012", "0", "12345678901", "x", "12 ", "-1"):
        assert feature_lane.issue_line({"issue": bad}, boards, forge_name="azure_repos") is None, bad
    assert feature_lane.issue_line({}, boards, forge_name="azure_repos") is None
    # every other pair answers as before: GitHub's tracker words its own line, and a GitHub forge with Boards asks the tracker
    assert feature_lane.issue_line({"issue": "12"}, TRACKER, forge_name="azure_repos") == "Closes #12"
    assert feature_lane.issue_line({"issue": "12"}, boards) == "Fixes AB#12"
    assert feature_lane.issue_line({"issue": "12", "issue_epic": True}, boards, forge_name=forge.GITHUB) == "AB#12"


def test_gather_refuses_a_bad_issue_number_before_the_tracker(tmp_path, gh):
    with pytest.raises(ValueError, match="--issue takes an issue number"):
        intake.gather({"issue": "7 --repo x"}, tmp_path)
    assert not gh.exists()


def test_tracker_module_is_pure():
    tree = ast.parse(Path(tracker.__file__).read_text(encoding="utf-8"))
    imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
            imported.update(f"{module}.{alias.name}" for alias in node.names)
    assert not imported & {"agentflow.forge_github", "agentflow.tracker_github"}
    assert not {name.split(".")[0] for name in imported} & {"subprocess", "os", "socket"}
    assert ast.get_docstring(tree)
    assert tracker.HostError is forge.HostError


def test_the_github_tracker_holds_the_moved_names():
    assert tracker_github.ISSUE_FIELDS == "title,body,url,labels"
    assert ISSUE_LIST_FIELDS == "number,title,labels,url,blockedBy,blocking"
    assert ISSUE_LIST_FIELDS_OLD == "number,title,labels,url"


def _hosts_cfg(*, github=True, azure=False, tracker_key="github"):
    from types import SimpleNamespace

    from agentflow import integrations

    return SimpleNamespace(switches=integrations.Switches(github, azure), hosts=integrations.Hosts("github", tracker_key))


def test_for_repo_azure_boards(tmp_path):
    from agentflow import integrations, tracker_azure

    on = tracker.for_repo(tmp_path, _hosts_cfg(azure=True, tracker_key="azure_boards"))
    assert isinstance(on, tracker_azure.AzureTracker)
    with pytest.raises(integrations.HostOff) as caught:
        tracker.for_repo(tmp_path, _hosts_cfg(azure=False, tracker_key="azure_boards"))
    assert caught.value.host == "azure_devops"


def test_for_repo_github_tracker_with_github_off(tmp_path):
    from agentflow import integrations

    with pytest.raises(integrations.HostOff) as caught:
        tracker.for_repo(tmp_path, _hosts_cfg(github=False, azure=True))
    assert caught.value.host == "github"
    assert tracker.for_repo(tmp_path, _hosts_cfg()) is TRACKER
