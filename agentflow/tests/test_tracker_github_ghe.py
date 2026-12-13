"""`tracker_github`'s GitHub Enterprise host (E2, task 2): every issue call carries the host's `gh` environment.
`gh` is the fake first on PATH; `subprocess.run` is wrapped only to keep each call's `env`."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from agentflow import forge_github, ghe_auth, integrations_run, tracker_github
from agentflow.forge_github import GhError
from agentflow.integrations import GheConnection
from agentflow.tracker_github import TRACKER, tracker_for_enterprise

HOSTNAME = "github.contoso.com"
ORIGIN = f"https://{HOSTNAME}/fabrikam/app.git"
CONN = GheConnection(0, HOSTNAME, "fabrikam", "env:MY_GHE", "token")
SENTINEL = "ghe_sentinel_0123456789"


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> list[tuple[list[str], dict[str, str] | None]]:
    seen: list[tuple[list[str], dict[str, str] | None]] = []
    real = subprocess.run

    def run(argv, *args, **kwargs):
        if argv and argv[0] == "gh":
            seen.append((list(argv), kwargs.get("env")))
        return real(argv, *args, **kwargs)

    monkeypatch.setattr(forge_github.subprocess, "run", run)
    return seen


@pytest.fixture
def env_log(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    path = tmp_path / "gh-env.log"
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(path))
    return path


@pytest.fixture(autouse=True)
def ghe_world(monkeypatch: pytest.MonkeyPatch, gh: Path) -> None:
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: ORIGIN)
    monkeypatch.setattr(ghe_auth, "_CACHE", {})
    monkeypatch.setenv("MY_GHE", SENTINEL)
    monkeypatch.setenv("GH_TOKEN", "parent_gh")
    monkeypatch.setenv("GH_HOST", "github.com")
    monkeypatch.delenv("GH_REPO", raising=False)


def test_github_com_tracker_is_unchanged(tmp_path: Path, calls: list) -> None:
    assert TRACKER.name == "github"
    TRACKER.add_label(tmp_path, "5", "x")
    assert calls == [(["gh", "issue", "edit", "5", "--add-label", "x"], None)]


def _every_call(tmp: Path) -> dict:
    body = tmp / "body.md"
    body.write_text("body", encoding="utf-8")
    pr = f"https://{HOSTNAME}/fabrikam/app/pull/7"
    return {
        "issue": lambda t: t.issue(tmp, "5"),
        "issue_state": lambda t: t.issue_state(tmp, "5"),
        "issue_status_facts": lambda t: t.issue_status_facts(tmp, "5"),
        "open_issues": lambda t: t.open_issues(tmp, "bug", 10),
        "add_label": lambda t: t.add_label(tmp, "5", "x"),
        "remove_label": lambda t: t.remove_label(tmp, "5", "x"),
        "create_label": lambda t: t.create_label(tmp, "x", "d"),
        "comment": lambda t: t.comment(tmp, "5", body),
        "create_issue": lambda t: t.create_issue(tmp, "T", body, ["a"]),
        "link_pr": lambda t: t.link_pr(tmp, "5", pr),
    }


@pytest.mark.parametrize("method", ["issue", "issue_state", "issue_status_facts", "open_issues", "add_label",
                                    "remove_label", "create_label", "comment", "create_issue", "link_pr"])
def test_ghe_tracker_calls_carry_the_host(tmp_path: Path, calls: list, env_log: Path, method: str) -> None:
    _every_call(tmp_path)[method](tracker_for_enterprise(CONN))
    rows = [json.loads(line) for line in env_log.read_text(encoding="utf-8").splitlines() if line]
    assert rows
    assert all(row["GH_HOST"] == HOSTNAME and row["tokens"] == ["GH_ENTERPRISE_TOKEN"] for row in rows)
    assert len(calls) == len(rows)
    assert all(env is not None and env["GH_REPO"] == f"{HOSTNAME}/fabrikam/app" for _, env in calls)


def test_ghe_tracker_name_and_format() -> None:
    ghe = tracker_for_enterprise(CONN)
    assert ghe.name == "github_enterprise"
    assert ghe.ref_prefix == "#"
    assert ghe.finding_format == "markdown"


def test_ghe_tracker_token_error_is_a_gh_error(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: list) -> None:
    monkeypatch.delenv("MY_GHE")
    with pytest.raises(GhError) as caught:
        tracker_for_enterprise(CONN).add_label(tmp_path, "5", "x")
    assert f"{HOSTNAME}/fabrikam" in str(caught.value)
    assert "MY_GHE" in str(caught.value)
    assert calls == []


def test_module_functions_default_to_github_com(tmp_path: Path, calls: list) -> None:
    tracker_github.issue_state(tmp_path, "5")
    assert calls[0][1] is None
