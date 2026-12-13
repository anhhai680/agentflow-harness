"""`forge_github`'s GitHub Enterprise host (E2, task 1): the per-call `gh` environment, the origin pin and the URL
patterns. `gh` is the fake first on PATH; `subprocess.run` is wrapped only to keep each call's `env`."""

from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path

import pytest

from agentflow import forge, forge_github, ghe_auth, integrations_run
from agentflow.forge import Check, PrRef
from agentflow.forge_github import FORGE, GHE_ORIGIN_LINE, GhError, GhHost, forge_for_enterprise
from agentflow.integrations import GheConnection

HOSTNAME = "github.contoso.com"
ORIGIN = f"https://{HOSTNAME}/fabrikam/app.git"
CONN = GheConnection(0, HOSTNAME, "fabrikam", "env:MY_GHE", "token")
SENTINEL = "ghe_sentinel_0123456789"
URL = "https://github.com/acme/repo/pull/42"
TOKEN_VARS = ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")


class Calls:
    """Each `subprocess.run` call `forge_github` makes: its argv and its `env` keyword."""

    def __init__(self) -> None:
        self.rows: list[tuple[list[str], dict[str, str] | None]] = []


@pytest.fixture
def calls(monkeypatch: pytest.MonkeyPatch) -> Calls:
    seen = Calls()
    real = subprocess.run

    def run(argv, *args, **kwargs):
        if argv and argv[0] == "gh":
            seen.rows.append((list(argv), kwargs.get("env")))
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
    for name, value in (("GH_TOKEN", "parent_gh"), ("GITHUB_TOKEN", "parent_github"),
                        ("GH_ENTERPRISE_TOKEN", "parent_ent"), ("GH_HOST", "github.com")):
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("GH_REPO", raising=False)


def _env_rows(path: Path) -> list[dict]:
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line]


def test_github_com_forge_is_unchanged(tmp_path: Path, calls: Calls) -> None:
    assert FORGE.host == GhHost(None, None)
    assert FORGE.name == "github"
    FORGE.mark_ready(tmp_path, URL)
    assert calls.rows == [(["gh", "pr", "ready", URL], None)]


def test_github_com_methods_call_module_functions_with_todays_arguments(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(forge_github, "pr_checks", lambda wt, url: [])
    monkeypatch.setattr(forge_github, "mark_pr_ready", lambda wt, url: None)
    assert FORGE.checks(tmp_path, URL) == []
    FORGE.mark_ready(tmp_path, URL)


@pytest.mark.parametrize(("hostname", "var"), [(HOSTNAME, "GH_ENTERPRISE_TOKEN"), ("contoso.ghe.com", "GH_TOKEN")])
def test_ghe_call_env(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: Calls, env_log: Path,
                      hostname: str, var: str) -> None:
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: f"https://{hostname}/fabrikam/app.git")
    conn = GheConnection(0, hostname, "fabrikam", "env:MY_GHE", "token")
    forge_for_enterprise(conn).mark_ready(tmp_path, f"https://{hostname}/fabrikam/app/pull/7")
    (argv, env), = calls.rows
    assert argv[:3] == ["gh", "pr", "ready"]
    assert env is not None
    assert env["GH_HOST"] == hostname
    assert env[var] == SENTINEL
    assert [name for name in TOKEN_VARS if name in env] == [var]
    assert env["GH_REPO"] == f"{hostname}/fabrikam/app"
    assert _env_rows(env_log) == [{"argv": argv[1:], "GH_HOST": hostname, "tokens": [var]}]
    assert "GH_REPO" not in os.environ
    assert os.environ["GH_TOKEN"] == "parent_gh"


def test_ghe_reads_no_token_until_a_call(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    asked: list[GheConnection] = []

    def token(conn: GheConnection) -> str:
        asked.append(conn)
        return SENTINEL

    monkeypatch.setattr(ghe_auth, "token", token)
    ghe = forge_for_enterprise(CONN)
    assert asked == []
    ghe.mark_ready(tmp_path, f"https://{HOSTNAME}/fabrikam/app/pull/7")
    assert asked == [CONN]


def test_ghe_token_error_is_a_gh_error_and_runs_nothing(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: Calls, env_log: Path) -> None:
    monkeypatch.delenv("MY_GHE")
    with pytest.raises(GhError) as caught:
        forge_for_enterprise(CONN).mark_ready(tmp_path, f"https://{HOSTNAME}/fabrikam/app/pull/7")
    assert f"{HOSTNAME}/fabrikam" in str(caught.value)
    assert "MY_GHE" in str(caught.value)
    assert calls.rows == []
    assert not env_log.exists()


def test_ghe_origin_on_another_host_is_refused_before_the_token(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: Calls) -> None:
    asked: list[GheConnection] = []
    monkeypatch.setattr(ghe_auth, "token", lambda conn: asked.append(conn) or SENTINEL)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://github.com/fabrikam/app.git")
    with pytest.raises(GhError) as caught:
        forge_for_enterprise(CONN).mark_ready(tmp_path, f"https://{HOSTNAME}/fabrikam/app/pull/7")
    assert str(caught.value) == GHE_ORIGIN_LINE.format(host=HOSTNAME)
    assert asked == []
    assert calls.rows == []


def test_ghe_pr_url_pattern() -> None:
    pattern = forge_for_enterprise(CONN).pr_url_pattern()
    assert pattern.fullmatch(f"https://{HOSTNAME}/fabrikam/app/pull/7")
    for bad in ("https://github.com/fabrikam/app/pull/7", f"https://{HOSTNAME}.evil.test/f/a/pull/7",
                f"http://{HOSTNAME}/f/a/pull/7", f"https://{HOSTNAME}/f/a/pull/1234567890"):
        assert not pattern.fullmatch(bad), bad
    assert FORGE.pr_url_pattern() is forge_github.PR_URL


def test_ghe_pr_ref() -> None:
    ghe = forge_for_enterprise(CONN)
    url = f"https://{HOSTNAME}/f/a/pull/7"
    assert ghe.pr_ref(url) == PrRef("7", url)
    assert ghe.pr_ref("https://evil.test/f/a/pull/7") == PrRef("7", "")


def test_ghe_job_of_and_rerun_read_only_the_hosts_links(tmp_path: Path, gh: Path) -> None:
    ghe = forge_for_enterprise(CONN)
    mine = Check("b", "fail", f"https://{HOSTNAME}/f/a/actions/runs/11/job/22")
    com = Check("b", "fail", "https://github.com/f/a/actions/runs/33/job/44")
    evil = Check("b", "fail", "https://evil.test/f/a/actions/runs/55/job/66")
    assert ghe.job_of(mine) == "22"
    assert ghe.job_of(com) is None
    assert ghe.job_of(evil) is None
    ghe.rerun(tmp_path, [mine, com, evil])
    logged = [json.loads(line) for line in gh.read_text(encoding="utf-8").splitlines()]
    assert logged == [["run", "rerun", "11", "--failed"]]


def test_ghe_draft_pr_and_merge_use_the_host_env(tmp_path: Path, env_log: Path) -> None:
    ghe = forge_for_enterprise(CONN)
    body = tmp_path / "body.md"
    body.write_text("body", encoding="utf-8")
    ghe.create_draft_pr(tmp_path, "main", "flow/x", "Title", body)
    ghe.merge(tmp_path, f"https://{HOSTNAME}/fabrikam/app/pull/7", "a" * 40, "squash", "Title", 7, "Trailer")
    rows = _env_rows(env_log)
    assert [row["argv"][:2] for row in rows] == [["pr", "create"], ["pr", "merge"]]
    assert {row["GH_HOST"] for row in rows} == {HOSTNAME}


def test_ghe_forge_name_differs_from_github_com() -> None:
    assert forge_for_enterprise(CONN).name == forge.GITHUB_ENTERPRISE


PR = f"https://{HOSTNAME}/fabrikam/app/pull/7"
JOB = Check("b", "fail", f"https://{HOSTNAME}/f/a/actions/runs/11/job/22")


def _every_gh_method(tmp: Path) -> dict:
    """Every `GitHubForge` method that runs `gh`, each as a call on a forge; a new one that drops `host` fails below."""
    body = tmp / "body.md"
    body.write_text("body", encoding="utf-8")
    return {
        "create_draft_pr": lambda f: f.create_draft_pr(tmp, "main", "flow/x", "T", body),
        "update_pr_body": lambda f: f.update_pr_body(tmp, PR, body),
        "pr_head": lambda f: f.pr_head(tmp, PR),
        "pr_merge_state": lambda f: f.pr_merge_state(tmp, PR),
        "pr_mergeable": lambda f: f.pr_mergeable(tmp, PR),
        "comment": lambda f: f.comment(tmp, PR, "hi"),
        "mark_ready": lambda f: f.mark_ready(tmp, PR),
        "checks": lambda f: f.checks(tmp, PR),
        "checks_at": lambda f: f.checks_at(tmp, "a" * 40),
        "failed_log": lambda f: f.failed_log(tmp, JOB),
        "rerun": lambda f: f.rerun(tmp, [JOB]),
        "merge": lambda f: f.merge(tmp, PR, "a" * 40, "squash", "T", 7, "Trailer"),
        "merged_branches": lambda f: f.merged_branches(tmp, 5),
        "branch_merged": lambda f: f.branch_merged(tmp, "flow/x"),
    }


# The names are a constant so that collecting this file writes no file; the test below keeps them equal to the dict.
GH_METHODS = (
    "create_draft_pr", "update_pr_body", "pr_head", "pr_merge_state", "pr_mergeable", "comment",
    "mark_ready", "checks", "checks_at", "failed_log", "rerun", "merge", "merged_branches", "branch_merged",
)


def test_gh_method_names_match_the_calls(tmp_path: Path) -> None:
    assert tuple(_every_gh_method(tmp_path)) == GH_METHODS


@pytest.mark.parametrize("method", GH_METHODS)
def test_every_ghe_forge_method_sends_the_host_env(
        method: str, tmp_path: Path, calls: Calls, env_log: Path) -> None:
    _every_gh_method(tmp_path)[method](forge_for_enterprise(CONN))
    rows = _env_rows(env_log)
    assert rows, method
    assert {row["GH_HOST"] for row in rows} == {HOSTNAME}
    assert all(row["tokens"] == ["GH_ENTERPRISE_TOKEN"] for row in rows)
    assert all(env is not None and env["GH_REPO"] == f"{HOSTNAME}/fabrikam/app" for _, env in calls.rows)


@pytest.mark.parametrize("method", GH_METHODS)
def test_every_ghe_forge_method_sends_nothing_for_an_origin_on_another_host(
        method: str, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: Calls, env_log: Path) -> None:
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://github.com/fabrikam/app.git")
    try:
        _every_gh_method(tmp_path)[method](forge_for_enterprise(CONN))
    except GhError as exc:
        assert GHE_ORIGIN_LINE.format(host=HOSTNAME) == str(exc)
    assert calls.rows == []
    assert not env_log.exists()


def test_ghe_checks_at_with_an_origin_on_another_host_cannot_be_read(
        tmp_path: Path, monkeypatch: pytest.MonkeyPatch, calls: Calls) -> None:
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: "https://github.com/fabrikam/app.git")
    assert forge_for_enterprise(CONN).checks_at(tmp_path, "a" * 40) == forge.CommitChecks(None, None)
    assert calls.rows == []
