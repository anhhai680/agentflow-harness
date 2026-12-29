"""Card parsing and the host it is checked against (issue-283, C8): `IssueHost`, `host_for` and the parsers."""

import json
from types import SimpleNamespace

import pytest
from conftest import user_config_file
from test_git_auth_gitlab import write_gitlab_user

from agentflow import backlog, gitlab_auth, integrations, integrations_run, issue_cards, synced_issues, tracker
from agentflow.issue_cards import (
    GITHUB_HOST,
    UNKNOWN_BAD,
    UNKNOWN_GITLAB,
    UNKNOWN_TRUNCATED_GITLAB,
    IssueHost,
)
from agentflow.state import runs_root

HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
PROJECT = "fabrikam/platform/api"


def _cfg(forge, tracker=None):
    return SimpleNamespace(hosts=integrations.Hosts(forge, tracker or forge), lanes={"feature": {}},
                           issues=SimpleNamespace(sync_label="*"))


def _origin(monkeypatch, url):
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)


def _gitlab_host(monkeypatch, tmp_path, kind="gitlab", project=PROJECT):
    write_gitlab_user(kind, path=project.split("/")[0], hostname=HOSTNAMES[kind])
    _origin(monkeypatch, f"https://{HOSTNAMES[kind]}/{project}.git")
    return issue_cards.host_for(_cfg(kind), tmp_path)


def _field(*urls):
    nodes = [{"number": int(url.rsplit("/", 1)[1]), "url": url, "state": "OPEN"} for url in urls]
    return {"nodes": nodes, "totalCount": len(nodes)}


@pytest.mark.parametrize("forge, tracker", [
    ("github", "github"), ("github_enterprise", "github_enterprise"), ("github", "azure_boards"),
])
def test_github_is_the_default_host(monkeypatch, tmp_path, forge, tracker):
    def fail(repo):
        raise AssertionError("origin was read")

    monkeypatch.setattr(integrations_run, "_origin_url", fail)

    assert GITHUB_HOST == IssueHost("GitHub", issue_cards.ISSUE_URL, issue_cards.ISSUE_REF_URL, issue_cards.REPO_NAME,
                                    issue_cards.REPO_MAX, issue_cards.UNKNOWN_TRUNCATED)
    assert issue_cards.host_for(_cfg(forge, tracker), tmp_path) is GITHUB_HOST


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
def test_host_for_gitlab(monkeypatch, tmp_path, kind):
    def fail(*args, **kwargs):
        raise AssertionError("a token was read")

    monkeypatch.setattr(gitlab_auth, "token", fail)
    hostname = HOSTNAMES[kind]

    host = _gitlab_host(monkeypatch, tmp_path, kind)

    assert host.name == "GitLab"
    assert host.own.fullmatch(f"https://{hostname}/{PROJECT}/-/issues/7").group(1) == "7"
    assert host.own.fullmatch(f"https://{hostname}/{PROJECT}/-/work_items/7").group(1) == "7"
    assert host.own.fullmatch(f"https://{hostname}/other/deep/project/-/issues/7") is None
    other = host.ref.fullmatch(f"https://{hostname}/other/deep/project/-/issues/9")
    assert other.groups() == ("other/deep/project", "9")
    assert host.ref.fullmatch("https://gitlab.example.org/other/project/-/issues/9") is None
    assert host.repo.fullmatch("a/b/c") and host.repo_max == 512
    assert host.truncated == UNKNOWN_TRUNCATED_GITLAB


def _unreadable_user_file(monkeypatch):
    user_config_file().write_text("gitlab_enterprise: [unclosed\n", encoding="utf-8")
    _origin(monkeypatch, f"https://gitlab.contoso.com/{PROJECT}.git")


@pytest.mark.parametrize("arrange", [
    lambda monkeypatch: _origin(monkeypatch, "https://github.com/fabrikam/api.git"),
    lambda monkeypatch: _origin(monkeypatch, None),
    _unreadable_user_file,
], ids=["github_origin", "no_origin", "unreadable_user_file"])
def test_an_origin_on_another_host_matches_nothing(monkeypatch, tmp_path, arrange):
    arrange(monkeypatch)

    host = issue_cards.host_for(_cfg("gitlab_enterprise"), tmp_path)

    assert host.name == "GitLab" and host.truncated == UNKNOWN_TRUNCATED_GITLAB
    for url in ("https://github.com/fabrikam/api/issues/1", "https://github.com/fabrikam/api/-/issues/1",
                "https://gitlab.com/fabrikam/api/-/issues/1", f"https://gitlab.contoso.com/{PROJECT}/-/issues/1",
                ""):
        assert host.own.fullmatch(url) is None
        assert host.ref.fullmatch(url) is None


def test_refs_on_gitlab(monkeypatch, tmp_path):
    host = _gitlab_host(monkeypatch, tmp_path)
    same = f"https://gitlab.com/{PROJECT}/-/issues/3"
    elsewhere = "https://gitlab.com/other/deep/project/-/issues/4"

    refs, note = issue_cards._parse_refs(_field(same, elsewhere), PROJECT, host)

    assert refs == [{"number": "3", "state": "open", "repo": None},
                    {"number": "4", "state": "open", "repo": "other/deep/project"}]
    assert note == ""
    foreign = _field("https://gitlab.example.org/fabrikam/api/-/issues/5")
    assert issue_cards._parse_refs(foreign, PROJECT, host) == ([], UNKNOWN_BAD)
    many = _field(*[f"https://gitlab.com/{PROJECT}/-/issues/{n}" for n in range(1, issue_cards.REFS_MAX + 2)])
    refs, note = issue_cards._parse_refs(many, PROJECT, host)
    assert len(refs) == issue_cards.REFS_MAX and note == UNKNOWN_TRUNCATED_GITLAB
    assert issue_cards._parse_refs(None, PROJECT, host) == ([], UNKNOWN_BAD)


def test_the_projects_letter_case_does_not_matter(monkeypatch, tmp_path):
    host = _gitlab_host(monkeypatch, tmp_path, project="Fabrikam/API")

    refs, note = issue_cards._parse_refs(_field("https://gitlab.com/fabrikam/api/-/issues/3"), "Fabrikam/API", host)

    assert refs == [{"number": "3", "state": "open", "repo": None}] and note == ""


def test_a_gitlab_card_is_parsed_with_its_hosts_patterns(monkeypatch, tmp_path):
    host = _gitlab_host(monkeypatch, tmp_path)
    cfg = _cfg("gitlab")
    cfg.issues = SimpleNamespace(lane_labels={}, sync_lane="feature", in_progress_label="")
    url = f"https://gitlab.com/{PROJECT}/-/issues/7"
    reply = [{"number": 7, "title": "t", "url": url, "labels": [],
              "blockedBy": _field(f"https://gitlab.com/{PROJECT}/-/issues/3"), "blocking": _field()}]

    [card] = issue_cards._parse_issues(cfg, reply, host=host)

    assert card["url"] == url and card["deps_complete"] is True
    assert card["blocked_by"] == [{"number": "3", "state": "open", "repo": None}]


def test_cached_refs_are_checked_with_the_hosts_pattern(monkeypatch, tmp_path):
    host = _gitlab_host(monkeypatch, tmp_path)
    cached = [{"number": "3", "state": "open", "repo": "a/b/c"}]

    assert issue_cards._cached_refs(cached, host) == cached
    assert issue_cards._cached_refs(cached) is None


def test_backlog_syncs_and_rechecks_a_gitlab_issue_with_its_hosts_patterns(monkeypatch, tmp_path):
    _gitlab_host(monkeypatch, tmp_path)
    cfg = _cfg("gitlab")
    cfg.issues = SimpleNamespace(sync_label="*", lane_labels={}, sync_lane="feature", in_progress_label="")
    blocked_by = _field(f"https://gitlab.com/{PROJECT}/-/issues/3")
    url = f"https://gitlab.com/{PROJECT}/-/issues/7"
    row = {"number": 7, "title": "t", "url": url, "labels": [], "blockedBy": blocked_by, "blocking": _field()}
    facts = {"state": "OPEN", "labels": [], "blockedBy": blocked_by}
    adapter = SimpleNamespace(open_issues=lambda repo, label, limit: ([row], False),
                              issue_status_facts=lambda repo, number: (facts, False))
    monkeypatch.setattr(tracker, "for_repo", lambda repo, cfg: adapter)

    assert backlog.sync_issues(cfg, tmp_path) == ""

    [card] = json.loads((runs_root(tmp_path) / backlog.STATE_NAME).read_text(encoding="utf-8"))["issues"]
    assert card["url"] == url and card["blocked_by"] == [{"number": "3", "state": "open", "repo": None}]
    said = synced_issues.taken_now(cfg, tmp_path, "7", backlog._load_state(tmp_path))
    assert said == "issue #7 is blocked: runs after issue #3 (open)"


@pytest.mark.parametrize("note", [UNKNOWN_GITLAB, UNKNOWN_TRUNCATED_GITLAB])
def test_both_new_notes_survive_the_cache(monkeypatch, tmp_path, note):
    host = _gitlab_host(monkeypatch, tmp_path)
    entry = {"number": "3", "title": "t", "lane": "feature", "in_progress": False,
             "url": f"https://gitlab.com/{PROJECT}/-/issues/3", "blocked_by": [], "blocks": [],
             "deps_complete": False, "deps_note": note}

    assert note in issue_cards.UNKNOWN_REASONS
    assert synced_issues.synced(_cfg("gitlab"), {"issues_label": "*", "issues": [entry]}, host) == [entry]
