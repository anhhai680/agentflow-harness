"""The forge module: its remote URL parser (docs/agentflow-issue-155-proposal.md §4) and the GitHub forge behind it."""

import ast
import dataclasses
import importlib
import inspect
import json
import subprocess
import sys
from pathlib import Path

import pytest

from agentflow import forge, forge_github
from agentflow.forge import Remote, host_of

ENGINE_PARENT = Path(forge.__file__).resolve().parents[1]

GH = Remote(host="github", owner="acme", name="repo")
AZ = Remote(host="azure_repos", org="org", project="p", repo="r")
AZ_SPACE = Remote(host="azure_repos", org="org", project="My Project", repo="r")

# (url, expected Remote). GitHub rows are also run with a `.git` suffix.
GITHUB_FORMS = [
    ("https://github.com/acme/repo", GH),
    ("https://user:secret@github.com/acme/repo", GH),
    ("https://user@github.com/acme/repo", GH),
    ("git@github.com:acme/repo", GH),
    ("ssh://git@github.com/acme/repo", GH),
    ("ssh://git@github.com:22/acme/repo", GH),
    ("https://GitHub.COM/acme/repo", GH),
    ("git@GITHUB.com:acme/repo", GH),
]

AZURE_FORMS = [
    ("https://dev.azure.com/org/p/_git/r", AZ),
    ("https://org@dev.azure.com/org/p/_git/r", AZ),
    ("https://DEV.azure.com/org/p/_git/r", AZ),
    ("https://dev.azure.com/org/My%20Project/_git/r", AZ_SPACE),
    ("https://org.visualstudio.com/DefaultCollection/p/_git/r", AZ),
    ("https://org.visualstudio.com/p/_git/r", AZ),
    ("https://ORG.visualstudio.com/p/_git/r", AZ),
    ("git@ssh.dev.azure.com:v3/org/p/r", AZ),
    ("git@ssh.dev.azure.com:v3/org/My%20Project/r", AZ_SPACE),
    ("ssh://git@ssh.dev.azure.com/v3/org/p/r", AZ),
    ("ssh://git@ssh.dev.azure.com:22/v3/org/p/r", AZ),
    ("org@vs-ssh.visualstudio.com:v3/org/p/r", AZ),
    ("ssh://org@vs-ssh.visualstudio.com/v3/org/p/r", AZ),
]


def _github_rows():
    for url, want in GITHUB_FORMS:
        for suffix in ("", ".git", "/", ".git/"):
            yield url + suffix, want


def _recognised():
    return list(_github_rows()) + [(u, w) for u, w in AZURE_FORMS] + [(u + "/", w) for u, w in AZURE_FORMS]


HOSTILE = [
    # look-alike hosts
    "https://github.com.evil.example/o/r",
    "https://evilgithub.com/o/r",
    "https://github.com./o/r",
    "https://a.b.visualstudio.com/p/_git/r",
    "https://dev.azure.com.evil.example/org/p/_git/r",
    "https://vs-ssh.visualstudio.com/p/_git/r",
    "https://org.visualstudio.com.evil.example/p/_git/r",
    "git@github.com.evil.example:o/r",
    "https://Korg.visualstudio.com/p/_git/r",
    # userinfo tricks
    "https://github.com@evil.example/o/r",
    "https://evil.example\\@github.com/o/r",
    "https://github.com:x@evil.example/o/r",
    "ssh://evil@github.com/o/r",
    "ssh://git:secret@github.com/o/r",
    # hostile segments
    "https://github.com/o/..",
    "https://github.com/../r",
    "https://github.com/./r",
    "https://github.com//r",
    "https://github.com/o//r",
    "https://github.com/o%2Fx/r",
    "https://github.com/o%2fx/r",
    "https://github.com/o%5Cx/r",
    "https://github.com/o%5cx/r",
    "https://github.com/o\\x/r",
    "https://github.com/o/r%0A",
    "https://github.com/o/r\x00",
    "https://github.com/o/r\n",
    "https://github.com/o/%2E%2E",
    "https://github.com/o/%2e%2e",
    "https://github.com/o/%FF",
    "https://dev.azure.com/org/%2E%2E/_git/r",
    "git@github.com:/o/r",
    "git@github.com:o//r",
    # wrong shapes
    "https://github.com/o",
    "https://github.com/o/r/x",
    "https://github.com/",
    "https://dev.azure.com/org/p/r",
    "https://dev.azure.com/org/p/repo/x",
    "https://dev.azure.com/org/p/_git",
    "https://dev.azure.com/org/p/_git/r/extra",
    "https://org.visualstudio.com/DefaultCollection/p/q/_git/r",
    "https://org.visualstudio.com/A/B/p/_git/r",
    "git@ssh.dev.azure.com:org/p/r",
    "git@ssh.dev.azure.com:v3/org/p/r/extra",
    "git@ssh.dev.azure.com:v3/org/p",
    "org@vs-ssh.visualstudio.com:org/p/r",
    "ssh://git@ssh.dev.azure.com/org/p/r",
    # not a remote
    "file:///tmp/r",
    "/tmp/r",
    "http://",
    "https://",
    "http://github.com/o/r",
    "git://github.com/o/r",
    "",
    " https://github.com/o/r",
    # query, fragment, port, homoglyph, empty name
    "https://github.com/o/r?x=1",
    "https://github.com/o/r#y",
    "https://github.com/o/r?",
    "https://github.com:443/o/r",
    "https://github.com:/o/r",
    "https://dev.azure.com:443/org/p/_git/r",
    "ssh://git@github.com:abc/o/r",
    "ssh://git@github.com:/o/r",
    "https://gіthub.com/o/r",
    "https://github.com/o/.git",
    "https://github.com/o/.git/",
]


@pytest.mark.parametrize("url, want", _recognised())
def test_remote_parses_every_recognised_form(url, want):
    assert Remote.parse(url) == want


def test_remote_is_frozen_and_unused_fields_are_empty():
    got = Remote.parse("https://github.com/acme/repo")
    assert (got.org, got.project, got.repo) == ("", "", "")
    got = Remote.parse("https://dev.azure.com/org/p/_git/r")
    assert (got.owner, got.name) == ("", "")
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(got, "host", "github")


def test_remote_keeps_no_userinfo():
    urls = [u for u, _ in _recognised() if "@" in u]
    assert urls
    for url in urls:
        got = Remote.parse(url)
        assert got is not None
        for field in dataclasses.fields(got):
            value = getattr(got, field.name)
            assert "user" not in value and "secret" not in value and "@" not in value, (url, field.name)


@pytest.mark.parametrize("url", HOSTILE)
def test_remote_refuses_hostile_forms(url):
    assert Remote.parse(url) is None
    assert host_of(url) is None


@pytest.mark.parametrize("value", [None, b"https://github.com/o/r", 42, ["x"], {"a": 1}])
def test_remote_refuses_non_strings(value):
    assert Remote.parse(value) is None
    assert host_of(value) is None


def test_host_of_agrees_with_parse():
    for url in [u for u, _ in _recognised()] + HOSTILE:
        parsed = Remote.parse(url)
        assert host_of(url) == (parsed.host if parsed else None), url
    assert host_of("https://github.com/o/r") == "github"
    assert host_of("https://dev.azure.com/org/p/_git/r") == "azure_repos"


GL = frozenset({"gitlab.contoso.com"})


@pytest.mark.parametrize("url, kind, hostname, owner, name", [
    ("https://gitlab.com/fabrikam/api.git", "gitlab", "gitlab.com", "fabrikam", "api"),
    ("https://GitLab.com/Fabrikam/Platform/API/", "gitlab", "gitlab.com", "Fabrikam/Platform", "API"),
    ("git@gitlab.com:fabrikam/platform/api.git", "gitlab", "gitlab.com", "fabrikam/platform", "api"),
    ("ssh://git@gitlab.com/a/b.git", "gitlab", "gitlab.com", "a", "b"),
    ("ssh://git@gitlab.contoso.com:2222/a/b/c/d.git", "gitlab_enterprise", "gitlab.contoso.com", "a/b/c", "d"),
    ("git@gitlab.contoso.com:a/b.git", "gitlab_enterprise", "gitlab.contoso.com", "a", "b"),
    ("https://user@gitlab.contoso.com/a/b", "gitlab_enterprise", "gitlab.contoso.com", "a", "b"),
])
def test_gitlab_remotes(url, kind, hostname, owner, name):
    got = Remote.parse(url, gitlab_hosts=GL)
    assert got is not None
    assert (got.host, got.hostname, got.owner, got.name) == (kind, hostname, owner, name)
    assert host_of(url, frozenset(), GL) == kind


@pytest.mark.parametrize("url", [
    "https://gitlab.com.evil.example/a/b", "https://evil-gitlab.com/a/b", "https://sub.gitlab.com/a/b",
    "https://gitlab.com/onlyone", "https://gitlab.com/a/-/b", "https://gitlab.com/a/b/-/tree/main",
    "https://gitlab.com/a/%2D/b", "git@gitlab.com:a/b/-", "git@gitlab.contoso.com:onlyone",
    "https://gitlab.com/a/../b", "https://gitlab.com/a//b", "https://gitlab.com/a/%2e%2e/b",
    "https://gitlab.com/a/b%2Fc", "http://gitlab.com/a/b", "https://gitlab.com:8443/a/b",
    "https://gitlab.com/a/b?x=1", "https://gitlab.com/a/.git", "ssh://root@gitlab.com/a/b",
    "ssh://root@gitlab.contoso.com/a/b", "https://gitlab.other.com/a/b", "git@gitlab.other.com:a/b",
])
def test_not_a_gitlab_remote(url):
    assert Remote.parse(url, gitlab_hosts=GL) is None


def test_a_self_managed_gitlab_host_needs_to_be_named():
    assert forge.GITLAB == "gitlab" and forge.GITLAB_ENTERPRISE == "gitlab_enterprise"
    assert Remote.parse("https://gitlab.contoso.com/a/b") is None
    assert Remote.parse("git@gitlab.contoso.com:a/b") is None
    assert host_of("https://gitlab.com/a/b") == "gitlab"  # built in
    assert host_of("git@gitlab.contoso.com:a/b", frozenset(), frozenset({"GitLab.Contoso.com"})) == "gitlab_enterprise"


def test_an_overlapping_host_is_github_enterprise():
    assert host_of("https://gitlab.contoso.com/a/b", GL, GL) == "github_enterprise"


def test_gitlab_com_is_never_an_enterprise_host():
    both = frozenset({"gitlab.com"})
    assert host_of("https://gitlab.com/a/b", both, both) == "gitlab"
    assert host_of("ssh://git@gitlab.com/a/b", both, both) == "gitlab"
    assert host_of("https://github.com/a/b", frozenset(), frozenset({"github.com"})) == "github"


def test_forge_module_is_pure():
    tree = ast.parse(Path(forge.__file__).read_text(encoding="utf-8"))
    banned = {"subprocess", "os", "socket", "agentflow.forge_github", "agentflow.tracker_github"}
    imported: set[str] = set()
    for node in tree.body:
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            module = node.module or ""
            imported.add(module)
            imported.update(f"{module}.{alias.name}" for alias in node.names)
    assert not imported & banned, imported & banned
    assert not {name.split(".")[0] for name in imported} & {"subprocess", "os", "socket"}
    assert ast.get_docstring(tree)


# --- the GitHub forge (`forge.for_repo`, `forge_github`) ------------------------------------------------------------

URL = "https://github.com/acme/repo/pull/42"
SHA = "c" * 40


def _argv(log: Path) -> list[list[str]]:
    return [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]


def test_for_repo_returns_one_github_forge(tmp_path, monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("for_repo ran a process")

    monkeypatch.setattr(subprocess, "run", boom)
    monkeypatch.setattr(subprocess, "Popen", boom)
    one = forge.for_repo(tmp_path)
    assert one is forge.for_repo("nowhere", cfg=object()) is forge.for_repo(Path("."))
    assert one.name == "github"


def _imports_in_fresh_interpreter(code: str) -> subprocess.CompletedProcess:
    # `-I` ignores the working directory and PYTHON* variables, so the engine's parent folder goes on the path by hand
    prelude = f"import sys; sys.path.insert(0, {str(ENGINE_PARENT)!r}); "
    return subprocess.run([sys.executable, "-I", "-c", prelude + code], cwd=ENGINE_PARENT, capture_output=True,
                          text=True, timeout=120)


def test_importing_the_pure_modules_loads_no_host():
    proc = _imports_in_fresh_interpreter(
        "import sys, agentflow.forge, agentflow.tracker; "
        "print(any(m in sys.modules for m in ('agentflow.forge_github', 'agentflow.tracker_github')))")
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == "False"


@pytest.mark.parametrize("module", ["agentflow.gitops", "agentflow.forge_github", "agentflow.auto_merge"])
def test_host_modules_import_first_in_a_fresh_interpreter(module):
    proc = _imports_in_fresh_interpreter(f"import {module}")
    assert proc.returncode == 0, proc.stderr


def test_gh_error_is_a_host_error():
    assert issubclass(forge_github.GhError, forge.HostError)


def test_github_forge_runs_todays_argv(tmp_path, gh, monkeypatch):
    checks = tmp_path / "checks.json"
    checks.write_text(json.dumps([{"checks": []}]), encoding="utf-8")
    monkeypatch.setenv("FAKE_GH_CHECKS", str(checks))
    monkeypatch.setenv("FAKE_GH_HEAD", "b" * 40)
    body = tmp_path / "body.md"
    body.write_text("body\n", encoding="utf-8")
    host = forge.for_repo(tmp_path)

    assert host.create_draft_pr(tmp_path, "main", "flow/x", "A title", body) == URL
    host.update_pr_body(tmp_path, URL, body)
    assert host.pr_head(tmp_path, URL) == "b" * 40
    assert host.pr_merge_state(tmp_path, URL).head == "b" * 40
    assert host.pr_mergeable(tmp_path, URL) == "MERGEABLE"
    host.comment(tmp_path, URL, "hi")
    host.mark_ready(tmp_path, URL)
    assert host.checks(tmp_path, URL) == []
    assert host.checks_at(tmp_path, SHA) == forge.CommitChecks([], [])

    assert _argv(gh) == [
        ["pr", "create", "--draft", "--base", "main", "--head", "flow/x", "--title", "A title", "--body-file", str(body)],
        ["pr", "edit", URL, "--body-file", str(body)],
        ["pr", "view", URL, "--json", "headRefOid"],
        ["pr", "view", URL, "--json", "mergeable,mergeStateStatus,headRefOid,title,number,state,isDraft,headRefName"],
        ["pr", "view", URL, "--json", "mergeable,mergeStateStatus,headRefOid,title,number,state,isDraft,headRefName"],
        ["pr", "comment", URL, "--body=hi"],
        ["pr", "ready", URL],
        ["pr", "checks", URL, "--json", "name,state,bucket,link"],
        ["api", "--paginate", f"repos/{{owner}}/{{repo}}/commits/{SHA}/check-runs?per_page=100", "--jq",
         ".check_runs[] | {id, name, status, conclusion, app: .app.slug, url: .html_url}"],
        ["api", "--paginate", f"repos/{{owner}}/{{repo}}/commits/{SHA}/status", "--jq",
         ".statuses[] | {id, context, state, url: .target_url}"],
    ]


def test_commit_checks_third_field_defaults():
    assert forge.CommitChecks([], None) == forge.CommitChecks([], None, ())
    assert forge.CommitChecks([], None).unproven == ()
    assert forge.CommitChecks([], None, ("ci",)).unproven == ("ci",)


def test_a_check_has_no_manual_job_by_default():
    check = forge.Check("a", "pass")
    assert (check.manual, check.held, check.allowed) == ((), False, False)


def test_manual_job_defaults_to_the_parent_pipeline():
    assert forge.ManualJob(1, 2, "deploy", True).trigger == ""


def test_the_new_errors_are_host_errors():
    job = forge.ManualJob(1, 2, "deploy", True)
    error = forge.ManualJobFailed("text", job)
    assert isinstance(error, forge.HostError) and str(error) == "text" and error.job is job
    assert issubclass(forge.ChecksNotReady, forge.HostError)


@pytest.mark.parametrize(
    "module, name",
    [("forge", "Forge"), ("forge_github", "GitHubForge"), ("forge_azure", "AzureForge"), ("forge_gitlab", "GitLabForge")],
)
def test_rerun_takes_seen_manual_as_a_keyword(module, name):
    cls = getattr(importlib.import_module(f"agentflow.{module}"), name)
    param = inspect.signature(cls.rerun).parameters["seen_manual"]
    assert (param.kind, param.default) == (inspect.Parameter.KEYWORD_ONLY, ())


def test_github_ignores_seen_manual(tmp_path, gh):
    host = forge.for_repo(tmp_path)
    checks = [forge.Check("a", "fail", "https://github.com/o/r/actions/runs/30/job/1")]
    host.rerun(tmp_path, checks)
    host.rerun(tmp_path, checks, seen_manual=[forge.ManualJob(30, 1, "a", True)])
    assert _argv(gh) == [["run", "rerun", "30", "--failed"]] * 2


def test_policy_and_requeue_defaults():
    policy = forge.Policy("e", "build", "ci", "pass")
    assert policy.blocking is True
    assert policy.expired is False
    assert policy.build is None
    assert forge.Requeue("queued") == ("queued", None)
    assert forge.Requeue("refused", 403).status == 403


def test_github_checks_at_ignores_url(tmp_path, gh):
    host = forge.for_repo(tmp_path)
    host.checks_at(tmp_path, SHA)
    host.checks_at(tmp_path, SHA, url="https://x")
    calls = _argv(gh)
    assert len(calls) == 4
    assert calls[:2] == calls[2:]


def test_github_azure_only_calls_refused(tmp_path, gh):
    host = forge.for_repo(tmp_path)
    assert host.policies(tmp_path, URL) is None
    for call in (
        lambda: host.requeue(tmp_path, URL, "e"),
        lambda: host.publish_wip(tmp_path, URL, "t"),
        lambda: host.mark_ready(tmp_path, URL, title="t"),
    ):
        with pytest.raises(forge.HostError) as raised:
            call()
        assert str(raised.value) == forge_github.NOT_ON_GITHUB
    assert not gh.exists()
    host.mark_ready(tmp_path, URL)
    assert _argv(gh) == [["pr", "ready", URL]]


def test_not_on_github_text():
    assert forge_github.NOT_ON_GITHUB == "That call is for Azure Repos only, so agentflow does not make it on GitHub."


def test_github_forge_takes_and_ignores_work_item(tmp_path, gh):
    body = tmp_path / "body.md"
    body.write_text("body\n", encoding="utf-8")
    host = forge.for_repo(tmp_path)
    assert host.create_draft_pr(tmp_path, "main", "flow/x", "A title", body) == URL
    assert host.create_draft_pr(tmp_path, "main", "flow/x", "A title", body, work_item="12") == URL
    calls = _argv(gh)
    assert len(calls) == 2 and calls[0] == calls[1]
    assert not any("12" in call for call in calls)


def test_github_body_thread_is_empty(tmp_path, gh):
    assert forge.for_repo(tmp_path).body_thread(tmp_path, URL) == ""
    assert not gh.exists()


def test_checks_maps_rows_to_checks(tmp_path, monkeypatch):
    rows = [{"name": "lint", "state": "FAILURE", "bucket": "fail", "link": "https://x/actions/runs/1/job/2"}]
    monkeypatch.setattr(forge_github, "pr_checks", lambda wt, url: rows)
    assert forge.for_repo(tmp_path).checks(tmp_path, URL) == [
        forge.Check("lint", "fail", "https://x/actions/runs/1/job/2", "")]
    monkeypatch.setattr(forge_github, "pr_checks", lambda wt, url: [{"state": "PENDING", "bucket": None}])
    assert forge.for_repo(tmp_path).checks(tmp_path, URL) == [forge.Check("None", "", "", "")]
    monkeypatch.setattr(forge_github, "pr_checks", lambda wt, url: None)
    assert forge.for_repo(tmp_path).checks(tmp_path, URL) is None


def test_check_and_pr_ref_are_frozen():
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(forge.Check("a", "pass"), "name", "b")
    with pytest.raises(dataclasses.FrozenInstanceError):
        setattr(forge.PrRef("1", ""), "url", "x")


def test_github_forge_reaches_a_patched_function(tmp_path, monkeypatch):
    fake = forge.MergeState("MERGEABLE", "CLEAN", "d" * 40, "t", 7, "OPEN")
    monkeypatch.setattr(forge_github, "pr_merge_state", lambda wt, url: fake)
    assert forge.for_repo(tmp_path).pr_merge_state(tmp_path, URL) is fake


def test_merge_timeout_is_a_host_error():
    err = forge.MergeTimeout("late", cancelled=True)
    assert isinstance(err, forge.HostError) and err.cancelled is True and str(err) == "late"
    assert forge.MergeTimeout("late", cancelled=False).cancelled is False


def test_github_pr_merge_state_ignores_policies(tmp_path, monkeypatch):
    fake = forge.MergeState("MERGEABLE", "CLEAN", "d" * 40, "t", 7, "OPEN")
    seen = []

    def double(*args, **kwargs):
        seen.append((args, kwargs))
        return fake

    monkeypatch.setattr(forge_github, "pr_merge_state", double)
    assert forge_github.GitHubForge().pr_merge_state(tmp_path, URL, policies=True) is fake
    assert seen == [((tmp_path, URL), {})]


def test_pr_mergeable_never_raises(tmp_path, monkeypatch):
    def fail(wt, url):
        raise forge_github.GhError("boom")

    monkeypatch.setattr(forge_github, "pr_merge_state", fail)
    assert forge.for_repo(tmp_path).pr_mergeable(tmp_path, URL) == "UNKNOWN"


JOB_URL = "https://github.com/o/r/actions/runs/11/job/22"


def test_job_of_reads_the_actions_job(tmp_path, gh):
    host = forge.for_repo(tmp_path)
    assert host.job_of(forge.Check("a", "fail", JOB_URL)) == "22"
    assert host.job_of(forge.Check("a", "fail", "https://ci.example/build/9")) is None
    assert host.job_of(forge.Check("a", "fail", "")) is None
    assert not gh.exists()


def test_failed_log_refuses_a_check_with_no_job(tmp_path, gh):
    host = forge.for_repo(tmp_path)
    with pytest.raises(ValueError):
        host.failed_log(tmp_path, forge.Check("a", "fail", "https://ci.example/build/9"))
    assert not gh.exists()
    assert host.failed_log(tmp_path, forge.Check("a", "fail", JOB_URL)) == "[]\n"
    assert _argv(gh) == [["run", "view", "--job", "22", "--log-failed"]]


def test_rerun_dedupes_and_sorts_runs(tmp_path, gh, monkeypatch):
    host = forge.for_repo(tmp_path)
    checks = [
        forge.Check("a", "fail", "https://github.com/o/r/actions/runs/30/job/1"),
        forge.Check("b", "fail", "https://github.com/o/r/actions/runs/4/job/2"),
        forge.Check("c", "fail", "https://github.com/o/r/actions/runs/30/job/3"),
        forge.Check("d", "fail", "https://ci.example/build/9"),
    ]
    host.rerun(tmp_path, checks)
    assert _argv(gh) == [["run", "rerun", "30", "--failed"], ["run", "rerun", "4", "--failed"]]

    gh.unlink()
    monkeypatch.setenv("FAKE_GH_FAIL_ON", "run rerun")
    with pytest.raises(forge.HostError):
        host.rerun(tmp_path, checks)
    assert _argv(gh) == [["run", "rerun", "30", "--failed"]]


def test_merge_refuses_before_any_call(tmp_path, gh, monkeypatch):
    host = forge.for_repo(tmp_path)
    with pytest.raises(ValueError):
        host.merge(tmp_path, URL, "a" * 40, "admin", "T", 7, "x")
    with pytest.raises(ValueError):
        host.merge(tmp_path, URL, "a" * 39, "squash", "T", 7, "x")
    real = forge_github.merge_args
    monkeypatch.setattr(forge_github, "merge_args", lambda *a: [*real(*a), "--admin"])
    with pytest.raises(ValueError):
        host.merge(tmp_path, URL, "a" * 40, "squash", "T", 7, "x")
    assert not gh.exists()


def test_merge_runs_todays_argv(tmp_path, gh):
    forge.for_repo(tmp_path).merge(tmp_path, URL, "a" * 40, "squash", "T", 7, "Co-Authored-By: x")
    assert _argv(gh) == [forge_github.merge_args("squash", URL, "a" * 40, "T", 7, "Co-Authored-By: x")]
    assert _argv(gh) == [["pr", "merge", URL, "--squash", "--match-head-commit", "a" * 40,
                          "--subject=T (#7)", "--body=Co-Authored-By: x"]]


def test_github_merge_ignores_transition(tmp_path, gh):
    forge.for_repo(tmp_path).merge(tmp_path, URL, "a" * 40, "squash", "T", 7, "Co-Authored-By: x", transition=True)
    assert _argv(gh) == [forge_github.merge_args("squash", URL, "a" * 40, "T", 7, "Co-Authored-By: x")]


def test_checks_keeps_todays_reads_of_odd_rows(tmp_path, monkeypatch):
    from agentflow import ci_lane

    rows = [{"bucket": None}, {"name": "x", "bucket": "pass"}]
    monkeypatch.setattr(forge_github, "pr_checks", lambda wt, url: rows)
    got = forge.for_repo(tmp_path).checks(tmp_path, URL)
    assert got == [forge.Check("None", "", ""), forge.Check("x", "pass", "")]
    assert ci_lane.failed_checks(got) == [forge.Check("None", "", "")]
    assert ci_lane._failed_names(got) == ["None"]


def test_merged_branches_runs_todays_argv(tmp_path, gh, monkeypatch):
    monkeypatch.setenv("FAKE_GH_JSON", json.dumps([{"headRefName": "a"}, {"headRefName": "b"}, {}]))
    got = forge.for_repo(tmp_path).merged_branches(tmp_path, 200)
    assert got == {"a", "b", ""}
    assert _argv(gh) == [["pr", "list", "--state", "merged", "--json", "headRefName", "--limit", "200"]]


def test_branch_merged_runs_todays_argv(tmp_path, gh, monkeypatch):
    host = forge.for_repo(tmp_path)
    monkeypatch.setenv("FAKE_GH_JSON", "[]")
    assert host.branch_merged(tmp_path, "b") is False
    monkeypatch.setenv("FAKE_GH_JSON", json.dumps([{"number": 3, "mergedAt": "2026-01-01T00:00:00Z"}]))
    assert host.branch_merged(tmp_path, "b") is True
    want = ["pr", "list", "--head", "b", "--state", "merged", "--json", "number,mergedAt", "--limit", "1"]
    assert _argv(gh) == [want, want]


def test_pr_url_pattern_is_views_old_pattern(tmp_path):
    assert forge.for_repo(tmp_path).pr_url_pattern().pattern == r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+"


def test_pr_ref_matches_graph_runs(tmp_path):
    host = forge.for_repo(tmp_path)
    assert host.pr_ref("https://github.com/o/r/pull/7") == forge.PrRef("7", "https://github.com/o/r/pull/7")
    assert host.pr_ref("https://ghe.example.com/o/r/pull/7") == forge.PrRef("7", "https://ghe.example.com/o/r/pull/7")
    assert host.pr_ref("javascript:alert(1)/pull/3") == forge.PrRef("3", "")
    assert host.pr_ref("https://github.com/o/r/issues/7") is None


# --- `for_repo` behind the switches (docs/agentflow-issue-156-proposal.md, Task 4) -----------------------------


def _cfg(*, github=True, azure=False, forge_key="github", tracker_key="github"):
    from types import SimpleNamespace

    from agentflow import integrations

    return SimpleNamespace(switches=integrations.Switches(github, azure), hosts=integrations.Hosts(forge_key, tracker_key))


def test_for_repo_default_is_github(tmp_path):
    assert forge.for_repo(tmp_path) is forge_github.FORGE
    assert forge.for_repo(tmp_path, _cfg()) is forge_github.FORGE


def test_for_repo_github_off_raises_host_off(tmp_path):
    from agentflow import integrations

    with pytest.raises(integrations.HostOff) as caught:
        forge.for_repo(tmp_path, _cfg(github=False, azure=True))
    assert caught.value.host == "github"
    assert str(caught.value) == integrations.PARKED_LINE["github"]
    assert isinstance(caught.value, forge.HostError)


def test_for_repo_returns_a_new_azure_forge(tmp_path):
    from agentflow import forge_azure, integrations

    on = _cfg(azure=True, forge_key="azure_repos", tracker_key="azure_boards")
    first, second = forge.for_repo(tmp_path, on), forge.for_repo(tmp_path, on)
    assert isinstance(first, forge_azure.AzureForge) and isinstance(second, forge_azure.AzureForge)
    assert first is not second
    assert first.name == second.name == "azure_repos"
    with pytest.raises(integrations.HostOff) as off:
        forge.for_repo(tmp_path, _cfg(azure=False, forge_key="azure_repos", tracker_key="azure_boards"))
    assert off.value.host == "azure_devops"


def test_for_repo_with_azure_off_imports_nothing():
    code = (
        "import sys, tempfile\n"
        "from pathlib import Path\n"
        "from types import SimpleNamespace\n"
        "from agentflow import forge, integrations\n"
        "cfg = SimpleNamespace(switches=integrations.Switches(True, False), hosts=integrations.Hosts('azure_repos', 'azure_boards'))\n"
        "try:\n"
        "    forge.for_repo(Path(tempfile.gettempdir()), cfg)\n"
        "except integrations.HostOff:\n"
        "    pass\n"
        "else:\n"
        "    raise SystemExit('no HostOff')\n"
        "loaded = sorted(m for m in ('agentflow.forge_azure', 'agentflow.ado_http', 'agentflow.ado_auth') if m in sys.modules)\n"
        "print(loaded)\n"
    )
    done = subprocess.run([sys.executable, "-I", "-c", f"import sys; sys.path.insert(0, {str(ENGINE_PARENT)!r})\n" + code],
                          capture_output=True, text=True, timeout=60)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "[]"
