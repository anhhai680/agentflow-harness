"""`early_log` on every forge (issue-306, F5): a failed check's log while other checks still run, or None when it
can't be read yet. GitHub runs over the fake `gh`, Azure Repos and GitLab over their fake servers."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from agentflow import azure_checks, ghe_auth, gitlab_auth, gitlab_http, integrations_run
from agentflow.forge import Check, HostError, Remote
from agentflow.forge_azure import AzureForge
from agentflow.forge_github import FORGE, GitHubForge, forge_for_enterprise
from agentflow.forge_gitlab import GitLabForge
from agentflow.integrations import GheConnection
from agentflow.tests import test_forge_azure as azure_tests
from agentflow.tests import test_forge_gitlab as forge_tests
from agentflow.tests.fake_gitlab import job, state

azure = azure_tests.azure  # one Azure Repos repository, with a served fake
world = forge_tests.world  # a repository on each kind of GitLab, with a served fake

JOB_URL = "https://github.com/acme/repo/actions/runs/111/job/222"
PLAIN_REST_ARGV = ["api", "repos/{owner}/{repo}/actions/jobs/222/logs"]
REST_ARGV = [*PLAIN_REST_ARGV, "--allow-escape-sequences"]
VIEW_ARGV = ["run", "view", "--job", "222", "--log-failed"]
GHE = "github.contoso.com"


def _check(link: str = JOB_URL) -> Check:
    return Check("build", "fail", link)


def _ran(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()] if log.exists() else []


@pytest.mark.parametrize("forge_class", [GitHubForge, AzureForge, GitLabForge])
def test_every_forge_has_it(forge_class):
    assert callable(vars(forge_class).get("early_log"))


# ------------------------------------------------------------------ GitHub


@pytest.fixture
def no_view(monkeypatch):
    """`gh run view` fails, as it does while the job's workflow run is still going."""
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")
    monkeypatch.delenv("FAKE_GH_JOB_LOG", raising=False)


def test_github_reads_the_job_log_over_rest(tmp_path, gh, no_view, monkeypatch):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "step one\nboom\n")
    assert FORGE.early_log(tmp_path, _check()) == "step one\nboom\n"
    assert _ran(gh) == [REST_ARGV]


def test_github_reads_a_log_with_colour_codes(tmp_path, gh, no_view, monkeypatch):
    """The forge gives the codes as they are: the `ci` step removes them for every host."""
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "\x1b[31mboom\x1b[0m\n")
    assert FORGE.early_log(tmp_path, _check()) == "\x1b[31mboom\x1b[0m\n"
    assert _ran(gh) == [REST_ARGV]


def test_github_an_older_gh_without_the_flag_reads_the_log_without_it(tmp_path, gh, no_view, monkeypatch):
    monkeypatch.setenv("FAKE_GH_NO_ESCAPE_FLAG", "1")
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "\x1b[31mboom\x1b[0m\n")
    assert FORGE.early_log(tmp_path, _check()) == "\x1b[31mboom\x1b[0m\n"
    assert _ran(gh) == [REST_ARGV, PLAIN_REST_ARGV]


def test_github_an_older_gh_still_falls_back(tmp_path, gh, no_view, monkeypatch):
    monkeypatch.setenv("FAKE_GH_NO_ESCAPE_FLAG", "1")
    assert FORGE.early_log(tmp_path, _check()) is None
    assert _ran(gh) == [REST_ARGV, PLAIN_REST_ARGV, VIEW_ARGV]


@pytest.mark.parametrize("log, kept", [
    ("run\n##[error]boom\ncleanup\n", "run\n##[error]boom\n"),
    ("##[error]one\nmore\n2026-12-30T10:00:00Z ##[error]two\npost 1\npost 2\n",
     "##[error]one\nmore\n2026-12-30T10:00:00Z ##[error]two\n"),
    ("run\n##[error]boom", "run\n##[error]boom"),
    ("run\nboom\n", "run\nboom\n"),
])
def test_github_drops_what_follows_the_last_error_line(tmp_path, gh, no_view, monkeypatch, log, kept):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", log)
    assert FORGE.early_log(tmp_path, _check()) == kept


@pytest.mark.parametrize("rest", [None, "", " \n\t\n", "\ufeff\n"])
def test_github_falls_back_to_the_read_failed_log_uses(tmp_path, gh, monkeypatch, rest):
    if rest is None:
        monkeypatch.delenv("FAKE_GH_JOB_LOG", raising=False)
    else:
        monkeypatch.setenv("FAKE_GH_JOB_LOG", rest)
    monkeypatch.setenv("FAKE_GH_JSON", "failed step: boom")
    assert FORGE.early_log(tmp_path, _check()) == "failed step: boom\n"
    assert _ran(gh) == [REST_ARGV, VIEW_ARGV]


def test_github_none_when_both_reads_fail(tmp_path, gh, no_view):
    assert FORGE.early_log(tmp_path, _check()) is None
    assert _ran(gh) == [REST_ARGV, VIEW_ARGV]


@pytest.mark.parametrize("text", ["", "  \n\n"])
def test_github_none_for_an_empty_or_blank_log(tmp_path, gh, monkeypatch, text):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", text)
    monkeypatch.setenv("FAKE_GH_JSON", text)
    assert FORGE.early_log(tmp_path, _check()) is None


def test_github_none_for_a_log_that_is_not_utf8(tmp_path, gh, no_view, monkeypatch):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "boom \udcff\n")  # the byte 0xff
    assert FORGE.early_log(tmp_path, _check()) is None


@pytest.mark.parametrize("link", [
    "",
    "https://ci.example/build/9",
    "https://github.com/acme/repo/actions/runs/111",
    "https://github.com/acme/repo/actions/runs/111/job/abc",
    "https://github.com/acme/repo/actions/runs/111/job/222abc",
    "https://github.com/acme/repo/actions/runs/111/job/222/../../x",
    "https://github.com/acme/repo/actions/runs/111/job/\u0662\u0662\u0662",  # Arabic-Indic digits
])
def test_github_runs_nothing_for_a_link_with_no_plain_job_id(tmp_path, gh, monkeypatch, link):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "boom")
    assert FORGE.early_log(tmp_path, _check(link)) is None
    assert _ran(gh) == []


@pytest.mark.parametrize("tail", ["?pr=42", "#step:3:1"])
def test_github_reads_a_job_link_with_a_query_or_fragment(tmp_path, gh, no_view, monkeypatch, tail):
    monkeypatch.setenv("FAKE_GH_JOB_LOG", "boom")
    assert FORGE.early_log(tmp_path, _check(JOB_URL + tail)) == "boom"
    assert _ran(gh) == [REST_ARGV]


def test_github_log_is_cut_as_failed_logs_is(tmp_path, gh, monkeypatch):
    """The forge cuts neither: the CI lane keeps the whole log in a file and the tail in the prompt."""
    text = "".join(f"line {n}\n" for n in range(5000))
    monkeypatch.setenv("FAKE_GH_JOB_LOG", text)
    monkeypatch.setenv("FAKE_GH_JSON", text[:-1])  # the stand-in prints it with a newline
    assert FORGE.early_log(tmp_path, _check()) == FORGE.failed_log(tmp_path, _check()) == text


def test_github_enterprise_calls_carry_the_host(tmp_path, gh, monkeypatch):
    env_log = tmp_path / "gh-env.log"
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(env_log))
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run view")
    monkeypatch.delenv("FAKE_GH_JOB_LOG", raising=False)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: f"https://{GHE}/fabrikam/app.git")
    monkeypatch.setattr(ghe_auth, "_CACHE", {})
    monkeypatch.setenv("MY_GHE", "ghe_sentinel_0123456789")
    forge = forge_for_enterprise(GheConnection(0, GHE, "fabrikam", "env:MY_GHE", "token"))
    assert forge.early_log(tmp_path, _check(f"https://{GHE}/f/a/actions/runs/111/job/222")) is None
    rows = [json.loads(line) for line in env_log.read_text(encoding="utf-8").splitlines()]
    assert [(row["argv"], row["GH_HOST"]) for row in rows] == [(REST_ARGV, GHE), (VIEW_ARGV, GHE)]


# ------------------------------------------------------------------ Azure Repos


def _azure_build(azure, records: list[dict]) -> int:
    azure.add_pr()
    number = azure.state.add_build(7, result="failed")
    azure.state.timeline(number, records)
    return number


def test_azure_a_readable_log_gives_its_text(azure):
    number = _azure_build(azure, [azure_tests.task(1, log={"id": 11, "lineCount": 5000})])
    azure.state.log(number, 11, [f"l{k}" for k in range(1, 5001)])
    check = azure_tests.log_check(azure, number)
    text = azure.forge().early_log(azure.root, check)
    assert text.startswith("## build1\nl3001\n") and text.endswith("\nl5000")
    assert text == azure.forge().failed_log(azure.root, check)


def test_azure_none_when_a_task_log_cannot_be_read(azure):
    number = _azure_build(azure, [azure_tests.task(1), azure_tests.task(2)])
    azure.state.log(number, 11, ["boom"])
    azure.ado.reply("GET", f"{azure_tests.build_path(number)}/logs/12", 500, {})
    assert azure.forge().early_log(azure.root, azure_tests.log_check(azure, number)) is None


@pytest.mark.parametrize("lines", [[], ["", "  "]])
def test_azure_none_for_an_empty_or_blank_log(azure, lines):
    number = _azure_build(azure, [azure_tests.task(1)])
    azure.state.log(number, 11, lines)
    assert azure.forge().early_log(azure.root, azure_tests.log_check(azure, number)) is None


def test_azure_none_when_the_timeline_cannot_be_read(azure):
    number = _azure_build(azure, [])
    azure.ado.reply("GET", f"{azure_tests.build_path(number)}/timeline", 500, {})
    assert azure.forge().early_log(azure.root, azure_tests.log_check(azure, number)) is None


def test_azure_none_with_no_failed_task_or_no_build(azure):
    number = _azure_build(azure, [])
    found = azure.forge()
    assert found.early_log(azure.root, azure_tests.log_check(azure, number)) is None
    assert found.early_log(azure.root, Check("sonar", "fail", "https://sonar.example/report")) is None


def test_azure_none_on_a_host_error(azure, monkeypatch):
    def refuse(conn):
        raise HostError("no token")

    monkeypatch.setattr("agentflow.forge_azure._token", refuse)
    check = Check("ci", "fail", azure_checks.build_link(Remote.parse(azure_tests.ORIGIN), 5))
    assert azure.forge().early_log(azure.root, check) is None


# ------------------------------------------------------------------ GitLab


def _gitlab_check(world, *states) -> Check:
    world.fake.plan(*states)
    world.create()
    (check,) = world.forge.checks(world.root, world.url())
    return check


def _trace(world, number: int) -> str:
    return f"/api/v4/projects/fabrikam%2Fplatform%2Fapi/jobs/{number}/trace"


def test_gitlab_a_readable_log_gives_its_text(world):
    check = _gitlab_check(world, state(job("build", "failed", log="build\nboom\n")))
    assert world.forge.early_log(world.root, check) == "build\nboom\n"


def test_gitlab_log_is_cut_as_failed_logs_is(world, monkeypatch):
    check = _gitlab_check(world, state(job("build", "failed", log="".join(f"l{n}\n" for n in range(9)))))
    monkeypatch.setattr(gitlab_http, "TRACE_READ_MAX", 12)
    world.cfg.context.gate_output_lines = 3
    assert world.forge.early_log(world.root, check) == world.forge.failed_log(world.root, check)
    assert world.forge.early_log(world.root, check).endswith("\nl2\nl3")


@pytest.mark.parametrize("log", ["", "\n  \n"])
def test_gitlab_none_for_an_empty_or_blank_log(world, log):
    check = _gitlab_check(world, state(job("build", "failed", log=log)))
    assert world.forge.early_log(world.root, check) is None


@pytest.mark.parametrize("status", [302, 401, 404, 500])
def test_gitlab_none_for_the_unavailable_text(world, status):
    check = _gitlab_check(world, state(job("build", "failed", log="boom\n")))
    world.fake.reply("GET", _trace(world, 102), status, headers={"Location": f"{world.fake.url}storage/log"})
    assert world.forge.failed_log(world.root, check).startswith("(GitLab")
    assert world.forge.early_log(world.root, check) is None


def test_gitlab_a_childs_logs_give_text_only_when_all_are_read(world):
    check = _gitlab_check(world, state(job("deploy", "failed", child=state(
        job("unit", "failed", log="u\n"), job("e2e", "failed", log="e\n")))))
    assert world.forge.early_log(world.root, check).splitlines() == ["## unit", "u", "## e2e", "e"]
    world.fake.reply("GET", _trace(world, 105), 500)
    assert world.forge.early_log(world.root, check) is None
    assert world.forge.failed_log(world.root, check).splitlines()[:3] == ["## unit", "u", "## e2e"]


def test_gitlab_none_when_there_is_no_log_to_give(world):
    """The lines `failed_log` returns in place of a log: no child in this project, and no known handle."""
    check = _gitlab_check(world, state(job("deploy", "failed", child=state(job("x", "failed")))))
    world.fake.reply("GET", "/api/v4/projects/fabrikam%2Fplatform%2Fapi/pipelines/103", 404)
    assert "reads no log" in world.forge.failed_log(world.root, check)
    assert world.forge.early_log(world.root, check) is None
    assert world.forge.early_log(world.root, Check("sonar", "fail", "https://sonar.example/report")) is None


def test_gitlab_none_on_a_host_error(world, monkeypatch):
    check = _gitlab_check(world, state(job("build", "failed", log="boom\n")))
    monkeypatch.delenv(forge_tests.TOKEN_ENV)
    gitlab_auth._CACHE.clear()
    assert world.forge.early_log(world.root, check) is None
    world.origin = f"https://{world.host}/fabrikam-labs/platform/api.git"  # no connection covers this group
    found = forge_tests.forge_gitlab.forge_for(world.root, world.cfg)
    link = f"https://{world.host}/fabrikam-labs/platform/api/-/jobs/102"
    assert found.early_log(world.root, Check("build", "fail", link)) is None
