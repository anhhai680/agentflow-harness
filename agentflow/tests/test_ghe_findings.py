"""GitHub Enterprise E3, task 1: a finding filed as an issue on a GHE host is read back, and linked in the PR body,
only when its URL is on that host."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentflow import feature_lane, finding_issues
from agentflow.finding_issues import issue_number, issue_url
from agentflow.tracker import Filed, Filing
from agentflow.tracker_github import tracker_for_enterprise

from test_tracker_github_ghe import CONN, HOSTNAME
from test_tracker_github_ghe import env_log as env_log  # fixtures these tests share
from test_tracker_github_ghe import ghe_world as ghe_world

F = {"severity": "high", "file": "a.py", "line": 3, "text": "boom"}
GHE_URL = f"https://{HOSTNAME}/fabrikam/app/issues/12"


def test_issue_url_for_github_com_is_unchanged() -> None:
    assert issue_url() is finding_issues.ISSUE_URL
    assert issue_number("https://github.com/acme/repo/issues/3") == 3


def test_issue_number_on_a_ghe_host() -> None:
    assert issue_number(GHE_URL + "\n", HOSTNAME) == 12
    assert issue_number("https://contoso.ghe.com/fabrikam/app/issues/5", "contoso.ghe.com") == 5


@pytest.mark.parametrize("url", [
    "https://github.com/fabrikam/app/issues/12",
    "https://github.contoso.com.evil.test/fabrikam/app/issues/12",
    "https://githubXcontoso.com/fabrikam/app/issues/12",
    "https://evil.test/github.contoso.com/app/issues/12",
    "http://github.contoso.com/fabrikam/app/issues/12",
    "https://github.contoso.com/fabrikam/app/issues/0",
    "https://github.contoso.com/fabrikam/app/pull/12",
])
def test_a_ghe_issue_url_on_another_host_is_refused(url: str) -> None:
    with pytest.raises(ValueError, match="not an issue URL"):
        issue_number(url, HOSTNAME)


def _filing(tmp_path: Path) -> Filing:
    body = tmp_path / "body.md"
    body.write_text("body", encoding="utf-8")
    return Filing("t", body, ("x",))


def test_ghe_tracker_files_a_finding_on_its_host(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, env_log: Path) -> None:
    monkeypatch.setenv("FAKE_GH_ISSUE_BASE", f"https://{HOSTNAME}/fabrikam/app/issues/")
    filed = tracker_for_enterprise(CONN).file_finding(tmp_path, _filing(tmp_path))
    assert filed == Filed(101, f"https://{HOSTNAME}/fabrikam/app/issues/101")  # the fake gh numbers from 101
    rows = [json.loads(line) for line in env_log.read_text(encoding="utf-8").splitlines() if line]
    assert rows
    assert all(row["GH_HOST"] == HOSTNAME for row in rows)


def test_ghe_tracker_refuses_a_github_com_issue_url(tmp_path: Path) -> None:
    with pytest.raises(ValueError, match="not an issue URL"):
        tracker_for_enterprise(CONN).file_finding(tmp_path, _filing(tmp_path))


def _state(url: str, **extra: str) -> dict:
    key = finding_issues.digest("r1", {**F, "key": "review/review"})
    return {**extra, "finding_issues": {key: {"url": url}}}


def test_pr_body_links_a_ghe_finding_only_on_its_host() -> None:
    link = feature_lane._issue_link
    assert link(_state(GHE_URL, ghe_host=HOSTNAME), "r1", "review/review", F) == f" ([#12]({GHE_URL}))"
    on_com = "https://github.com/fabrikam/app/issues/12"
    assert link(_state(on_com, ghe_host=HOSTNAME), "r1", "review/review", F) == ""
    assert link(_state(on_com), "r1", "review/review", F) == f" ([#12]({on_com}))"
    assert link(_state(GHE_URL), "r1", "review/review", F) == ""
