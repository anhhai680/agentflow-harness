"""`git_auth.env_for`: the scoped PAT header for the runner's own git calls (issue-157, slice A3, section 8, C4)."""

from __future__ import annotations

import ast
import base64
import contextlib
import json
import os
import re
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import fake_az
import pytest
from conftest import user_config_file

from agentflow import ado_auth, claims, git_auth, github_auth, gitops, integrations, integrations_run, layers
from agentflow.gitops import GitError
from agentflow.tests import fake_ado
from agentflow.tests.fake_ado import AZ_SENTINEL, SENTINEL, FakeAdo, leaks

ORG_URL = "https://dev.azure.com/contoso"
HTTPS_ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/repo"
B64 = base64.b64encode(f":{SENTINEL}".encode()).decode("ascii")
GH_ORIGIN = "https://github.com/acme/private.git"
GH_SENTINEL = "ghp_SENTINELsentinel0123456789"
GH_B64 = base64.b64encode(f"x-access-token:{GH_SENTINEL}".encode()).decode("ascii")
SERVER_ROOT = Path(__file__).resolve().parents[2]


def write_user(
    *, azure: bool = True, git_auth: str = "pat", connections: list[str] | None = None, token: str = "env:AGENTFLOW_ADO_TEST_PAT"
) -> None:
    lines = ["azure_devops:", f"  enabled: {str(azure).lower()}"]
    *, azure: bool = True, git_auth: str = "pat", connections: list[str] | None = None, github: bool = False,
) -> None:
    # GitHub is off unless asked for: with it on and no `github.token`, a real `gh` on the developer's PATH would be
    # asked for a login (its keychain is not hidden by `GH_CONFIG_DIR`)
    lines = ["github:", f"  enabled: {str(github).lower()}", "azure_devops:", f"  enabled: {str(azure).lower()}"]
    urls = [ORG_URL] if connections is None else connections
    if urls:
        lines.append("  connections:")
        for url in urls:
            lines += [f"    - url: {url}", f"      token: {token}", f"      git_auth: {git_auth}"]
    user_config_file().write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def reads(monkeypatch):
    """A recorder for `ado_auth.token`: the connections a token was asked for."""
    asked: list[object] = []

    def token(conn):
        asked.append(conn)
        return SENTINEL

    monkeypatch.setattr(ado_auth, "token", token)
    return asked


@pytest.fixture
def origin(monkeypatch):
    def put(url: str | None) -> None:
        monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)

    put(HTTPS_ORIGIN)
    return put


@pytest.fixture(autouse=True)
def _clean_env(monkeypatch):
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_ADO_BASE", "AGENTFLOW_TESTING", "AGENTFLOW_GITHUB_GIT_BASE"):
        monkeypatch.delenv(name, raising=False)


def test_env_for_is_empty_when_azure_is_off():
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from agentflow import git_auth\n"
        "env = git_auth.env_for(Path('.'))\n"
        "print(json.dumps([env, 'agentflow.ado_auth' in sys.modules, 'agentflow.ado_http' in sys.modules]))\n"
    )
    write_user(azure=False)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [{}, False, False]


def test_env_for_is_empty_when_azure_is_off_and_reads_no_token(reads, origin):
    write_user(azure=False)
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


@pytest.mark.parametrize("url", ["git@ssh.dev.azure.com:v3/contoso/Fabrikam/repo", "https://github.com/a/b", None])
def test_env_for_is_empty_for_ssh_github_or_no_origin(reads, origin, url):
    write_user()
    origin(url)
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


def test_env_for_is_empty_for_an_ssh_url_with_a_scheme(reads, origin):
    write_user()
    origin("ssh://git@ssh.dev.azure.com/v3/contoso/Fabrikam/repo")
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


def test_env_for_is_empty_for_credential_manager(reads, origin):
    write_user(git_auth="credential_manager")
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


def test_env_for_is_empty_for_a_tie(reads, origin, monkeypatch):
    """`parse_connections` drops a repeated organization and project, so a tie is simulated at `match`."""
    write_user()

    def tie(conns, org, project):
        raise integrations.Tie(0, 1)

    monkeypatch.setattr(integrations, "match", tie)
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


def test_env_for_is_empty_for_another_org(reads, origin):
    write_user(connections=["https://dev.azure.com/other"])
    assert git_auth.env_for(Path(".")) == {}
    assert reads == []


def test_env_for_pat_gives_the_three_variables(reads, origin):
    write_user()
    assert git_auth.env_for(Path(".")) == {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_0": "Authorization: Basic " + B64,
    }
    assert len(reads) == 1


@pytest.fixture
def az(monkeypatch, tmp_path):
    return fake_az.install(monkeypatch, tmp_path / "azcfg")


def test_env_for_pat_with_az_cli_gives_bearer(origin, az):
    write_user(token="az_cli")
    assert git_auth.env_for(Path(".")) == {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Bearer {AZ_SENTINEL}",
    }


def test_env_for_appends_after_existing_git_config(reads, origin, monkeypatch):
    write_user()
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    env = git_auth.env_for(Path("."))
    assert env == {
        "GIT_CONFIG_COUNT": "3",
        "GIT_CONFIG_KEY_2": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_2": "Authorization: Basic " + B64,
    }


@pytest.mark.parametrize("count", ["abc", "-1", "1000", "", "01", " 1", "1.0"])
def test_env_for_refuses_a_bad_count(reads, origin, monkeypatch, count):
    write_user()
    monkeypatch.setenv("GIT_CONFIG_COUNT", count)
    with pytest.raises(gitops.GitError) as caught:
        git_auth.env_for(Path("."))
    assert str(caught.value) == git_auth.GIT_CONFIG_COUNT_LINE
    assert reads == []


def test_env_for_a_bad_count_is_ignored_when_no_header_would_be_sent(reads, origin, monkeypatch):
    write_user(git_auth="credential_manager")
    monkeypatch.setenv("GIT_CONFIG_COUNT", "abc")
    assert git_auth.env_for(Path(".")) == {}


def test_env_for_unreadable_user_file(reads, origin):
    user_config_file().write_text("azure_devops: [unclosed\n", encoding="utf-8")
    with pytest.raises(layers.LayerError) as expected:
        integrations_run.switches()
    with pytest.raises(gitops.GitError) as caught:
        git_auth.env_for(Path("."))
    assert str(caught.value) == str(expected.value)
    assert reads == []


def test_env_for_token_failure_is_loud(origin, monkeypatch):
    write_user()
    failure = ado_auth.AdoAuthError("missing", "Set a token.", "Azure DevOps token for organization contoso: missing.")

    def refuse(conn):
        raise failure

    monkeypatch.setattr(ado_auth, "token", refuse)
    with pytest.raises(gitops.GitError) as caught:
        git_auth.env_for(Path("."))
    assert str(caught.value) == str(failure)
    assert not leaks(caught.value)


def test_env_for_az_failure_is_loud(origin, az):
    write_user(token="az_cli")
    az.script([{"exit": 1, "stderr": AZ_SENTINEL + " ERROR: please run az login"}])
    with pytest.raises(gitops.GitError) as caught:
        git_auth.env_for(Path("."))
    assert "az login" in str(caught.value)
    assert not leaks(caught.value)
    assert "please run az login" not in str(caught.value)


def test_env_for_never_writes_os_environ(reads, origin, monkeypatch):
    write_user()
    monkeypatch.setenv("GIT_CONFIG_COUNT", "1")
    monkeypatch.setenv("GIT_CONFIG_KEY_0", "user.name")
    monkeypatch.setenv("GIT_CONFIG_VALUE_0", "Someone")
    before = dict(os.environ)
    git_auth.env_for(Path("."))
    assert dict(os.environ) == before


def test_seam_scope(reads, origin, monkeypatch):
    write_user()
    with FakeAdo() as fake:
        for name, value in fake_ado.env(fake).items():
            monkeypatch.setenv(name, value)
        env = git_auth.env_for(Path("."))
        assert env["GIT_CONFIG_KEY_0"] == f"http.http://127.0.0.1:{fake.port}/contoso/.extraheader"
        monkeypatch.delenv("AGENTFLOW_TESTING")
        env = git_auth.env_for(Path("."))
        assert env["GIT_CONFIG_KEY_0"] == "http.https://dev.azure.com/contoso/.extraheader"


def test_redact_scrubs_the_header_token(reads, origin):
    write_user()
    env = git_auth.env_for(Path("."))
    text = f"fatal: {SENTINEL} {B64} {env['GIT_CONFIG_VALUE_0']}"
    assert leaks(text)
    assert not leaks(git_auth.redact(text, env))
    assert git_auth.redact("fatal: nothing here", env) == "fatal: nothing here"
    assert git_auth.redact(text, {}) == text


def test_redact_scrubs_the_bearer_token(origin, az):
    write_user(token="az_cli")
    env = git_auth.env_for(Path("."))
    text = f"fatal: {AZ_SENTINEL} refused; sent {env['GIT_CONFIG_VALUE_0']}"
    assert leaks(text)
    scrubbed = git_auth.redact(text, env)
    assert not leaks(scrubbed)
    assert "refused" in scrubbed
    assert git_auth.redact("fatal: nothing here", env) == "fatal: nothing here"


def test_lines_are_the_spec_texts():
    assert git_auth.GIT_CONFIG_COUNT_LINE == (
        "GIT_CONFIG_COUNT in agentflow's environment is not a number from 0 to 999; fix or unset it."
    )
    assert git_auth.GITHUB_REJECTED_LINE == (
        "GitHub refused the token from {label} (github.token: {source}); replace it there or check that it may read "
        "this repository. No other source was tried."
    )
    assert git_auth.GITHUB_NO_TOKEN_LINE == (
        "No GitHub token for git over HTTPS (github.token: {source}): set `github.token` in your user config, or run "
        "`gh auth login`."
    )


def test_git_auth_imports_azure_only_inside_env_for():
    tree = ast.parse(Path(git_auth.__file__).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [alias.name for alias in node.names]
        else:
            continue
        assert not any(name.rsplit(".", 1)[-1] in ("ado_auth", "ado_http", "github_auth") for name in names), names


# ---------------------------------------------------------------- the push acceptance test


def _http_backend() -> bool:
    done = subprocess.run(["git", "--exec-path"], capture_output=True, text=True)
    return done.returncode == 0 and (Path(done.stdout.strip()) / "git-http-backend").exists()


def git(cwd: Path, *args: str, check: bool = True, env: dict[str, str] | None = None) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, check=check, env=env)


@dataclass
class Served:
    bare: Path
    work: Path
    sha: str
    argvs: list[list[str]]


@pytest.fixture
def served(tmp_path, monkeypatch):
    """A work repository whose real `origin` is a smart-HTTP remote that answers 401 without the PAT's header, while
    the engine reads `origin` as the Azure URL and finds a `git_auth: pat` connection. Every argv started by
    `subprocess.run` and `Popen` while `served.argvs` is filled is recorded (`record()`)."""
    if not _http_backend():
        pytest.skip("git http-backend is not installed")
    bare = tmp_path / "server" / "repo.git"
    bare.parent.mkdir()
    git(bare.parent, "init", "--bare", "-b", "main", str(bare))
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-b", "main")
    git(work, "config", "user.name", "T")
    git(work, "config", "user.email", "t@example.com")
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-m", "first")
    sha = git(work, "rev-parse", "HEAD").stdout.strip()
    write_user()
    monkeypatch.setenv("AGENTFLOW_ADO_TEST_PAT", SENTINEL)
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: HTTPS_ORIGIN)
    with FakeAdo() as fake:
        remote = fake.serve_git(bare, auth="Basic " + B64)
        for name, value in fake_ado.env(fake).items():
            monkeypatch.setenv(name, value)
        git(work, "remote", "add", "origin", remote)
        git(work, "config", "credential.helper", "")
        yield Served(bare, work, sha, [])


@contextlib.contextmanager
def _recording(monkeypatch, argvs: list[list[str]]):
    real_run, real_popen = subprocess.run, subprocess.Popen

    def note(argv) -> None:
        argvs.append([str(part) for part in (argv if isinstance(argv, (list, tuple)) else [argv])])

    def run(argv, *args, **kwargs):
        note(argv)
        return real_run(argv, *args, **kwargs)

    class Popen(real_popen):
        def __init__(self, argv, *args, **kwargs):
            note(argv)
            super().__init__(argv, *args, **kwargs)

    with monkeypatch.context() as patched:
        patched.setattr(subprocess, "run", run)
        patched.setattr(subprocess, "Popen", Popen)
        yield


def _leaks_nowhere(served: Served) -> None:
    assert not leaks(*served.argvs)
    assert not leaks((served.work / ".git" / "config").read_text(encoding="utf-8"))
    assert not leaks((served.bare / "config").read_text(encoding="utf-8"))
    assert not [name for name in os.environ if name.startswith("GIT_CONFIG_")]


def test_the_header_env_reaches_a_remote_that_requires_it(served, monkeypatch):
    """The mechanism alone: the fake remote refuses a push with no header, and takes one run with `env_for`'s env."""
    assert git(served.work, "push", "origin", "main", check=False).returncode != 0
    assert git(served.bare, "rev-parse", "--verify", "-q", "refs/heads/main", check=False).returncode != 0
    env = {**os.environ, **git_auth.env_for(served.work)}
    with _recording(monkeypatch, served.argvs):
        git(served.work, "push", "origin", "main", env=env)
    assert git(served.bare, "rev-parse", "refs/heads/main").stdout.strip() == served.sha
    _leaks_nowhere(served)


def test_push_with_pat_reaches_a_remote_that_requires_the_header(served, monkeypatch):
    assert git(served.work, "push", "origin", "main", check=False).returncode != 0
    with _recording(monkeypatch, served.argvs):
        gitops.push(served.work, "main")
    assert git(served.bare, "rev-parse", "refs/heads/main").stdout.strip() == served.sha
    _leaks_nowhere(served)


# ---------------------------------------------------------------- every runner-owned origin call (Task 7)

MARKER = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "agentflow.test", "GIT_CONFIG_VALUE_0": "1"}
NETWORK = {"push", "fetch", "pull", "ls-remote"}


class Spy:
    """`git_auth.env_for` and `subprocess.run` replaced by recorders: the repos `env_for` was asked for, and each
    `(argv, env)` a git process was started with."""

    def __init__(self, monkeypatch, result):
        self.asked: list[Path] = []
        self.runs: list[tuple[list[str], dict[str, str] | None]] = []
        real_run = subprocess.run

        def env_for(repo):
            self.asked.append(Path(repo))
            if isinstance(result, Exception):
                raise result
            return dict(result)

        def run(argv, *args, **kwargs):
            self.runs.append(([str(part) for part in argv], kwargs.get("env")))
            return real_run(argv, *args, **kwargs)

        monkeypatch.setattr(git_auth, "env_for", env_for)
        monkeypatch.setattr(subprocess, "run", run)

    def network(self) -> list[tuple[list[str], dict[str, str] | None]]:
        return [(argv, env) for argv, env in self.runs if NETWORK & set(argv)]


def _origin_calls(flow_repo, monkeypatch):
    """Each runner-owned origin call, as a thunk, against `flow_repo`'s real (local) `origin`."""
    root = flow_repo.root
    sha = git(root, "rev-parse", "HEAD").stdout.strip()
    git(root, "push", "-q", "origin", f"{sha}:refs/heads/gone")  # the branch `delete_remote_branch` removes
    name = "refs/agentflow/claims/x"
    return [
        ("push", lambda: gitops.push(root, "next")),
        ("push sha", lambda: gitops.push(root, "next", sha)),
        ("delete", lambda: gitops.delete_remote_branch(root, "gone", "main")),
        ("pull_base", lambda: gitops.pull_base(root, "main")),
        ("sync checked out", lambda: gitops.sync_branch(root, "next")),
        ("sync other", lambda: gitops.sync_branch(root, "main")),
        ("fetch_remote_branch", lambda: gitops.fetch_remote_branch(root, "main")),
        ("base_contained", lambda: gitops.base_contained(root, "main", sha)),
        ("claims push", lambda: claims._push(root, name, "", sha)),
        ("claims ls-remote", lambda: claims._ls_remote(root, name)),
        ("claims fetch", lambda: claims._fetch(root, {"x": name})),
    ]


def _every_origin_call_takes(flow_repo, monkeypatch, marker: dict[str, str]) -> None:
    monkeypatch.setenv("AGENTFLOW_TEST_KEEP", "kept")
    calls = _origin_calls(flow_repo, monkeypatch)
    for label, call in calls:
        spy = Spy(monkeypatch, marker)
        call()
        assert spy.asked, label
        assert all(path == flow_repo.root for path in spy.asked), label
        network = spy.network()
        assert network, label
        for argv, env in network:
            assert env is not None, (label, argv)
            assert {name: env.get(name) for name in marker} == marker, (label, argv)
            assert env.get("AGENTFLOW_TEST_KEEP") == "kept", (label, argv)
            joined = " ".join(argv)
            for flag in (*gitops.HARDENED[:1], "core.hooksPath=/dev/null", "core.fsmonitor=false",
                         "credential.helper=", "gc.auto=0", "maintenance.auto=false"):
                assert flag in joined, (label, flag, argv)


def test_every_origin_call_takes_env_for(flow_repo, monkeypatch):
    _every_origin_call_takes(flow_repo, monkeypatch, MARKER)


def test_every_origin_call_takes_github_env_for(flow_repo, monkeypatch):
    _every_origin_call_takes(flow_repo, monkeypatch, github_auth.git_env(GH_SENTINEL))


def _verb_functions(path: Path) -> set[str]:
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            if any(isinstance(sub, ast.Constant) and sub.value in NETWORK for sub in ast.walk(node)):
                found.add(node.name)
    return found


def test_origin_calls_are_listed():
    root = Path(gitops.__file__).parent
    assert _verb_functions(root / "gitops.py") == {
        "push", "delete_remote_branch", "pull_base", "sync_branch", "fetch_remote_branch"}
    assert _verb_functions(root / "claims.py") == {"_push", "_ls_remote", "_fetch"}


def test_env_for_failure_keeps_each_contract(flow_repo, monkeypatch):
    root = flow_repo.root
    sha = git(root, "rev-parse", "HEAD").stdout.strip()
    spy = Spy(monkeypatch, GitError("x"))
    with pytest.raises(GitError):
        gitops.push(root, "next")
    with pytest.raises(GitError):
        gitops.push(root, "next", sha)
    with pytest.raises(GitError):
        gitops.pull_base(root, "main")
    with pytest.raises(GitError):
        gitops.delete_remote_branch(root, "gone", "main")
    assert gitops.sync_branch(root, "next").startswith("could not update")
    assert gitops.sync_branch(root, "main").startswith("could not update")
    assert gitops.fetch_remote_branch(root, "main") is False
    assert gitops.base_contained(root, "main", sha) is False
    with pytest.raises(claims.Unreachable, match="could not reach origin: x"):
        claims._ls_remote(root, "refs/agentflow/claims/x")
    with pytest.raises(claims.Unreachable):
        claims._push(root, "refs/agentflow/claims/x", "", sha)
    assert claims._fetch(root, {"x": "refs/agentflow/claims/x"}) is None
    assert spy.runs == []


def test_git_error_text_is_redacted(flow_repo, monkeypatch):
    root = flow_repo.root
    leaky = f"fatal: Authorization: Basic {B64} and {SENTINEL}"
    header = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.extraheader",
              "GIT_CONFIG_VALUE_0": f"Authorization: Basic {B64}"}
    Spy(monkeypatch, header)
    real_run = subprocess.run

    def run(argv, *args, **kwargs):
        if NETWORK & set(map(str, argv)):
            if kwargs.get("check"):
                raise subprocess.CalledProcessError(1, argv, output="", stderr=leaky)
            return subprocess.CompletedProcess(argv, 1, "", leaky)
        return real_run(argv, *args, **kwargs)

    monkeypatch.setattr(subprocess, "run", run)
    for raising in (lambda: gitops.push(root, "next"),
                    lambda: gitops.delete_remote_branch(root, "gone", "main"),
                    lambda: gitops.pull_base(root, "main")):
        with pytest.raises(GitError) as caught:
            raising()
        assert not leaks(str(caught.value)), caught.value
    assert not leaks(gitops.sync_branch(root, "next"))
    assert not leaks(gitops.sync_branch(root, "main"))
    proc = claims._push(root, "refs/agentflow/claims/x", "", "0" * 40)
    assert proc.returncode != 0
    assert not leaks(claims._detail(proc))
    with pytest.raises(claims.Unreachable) as caught:
        claims._ls_remote(root, "refs/agentflow/claims/x")
    assert not leaks(str(caught.value))


# ---------------------------------------------------------------- GitHub (issue-177, C2)


def gh_leaks(*values: object) -> bool:
    forms = [GH_SENTINEL, f"x-access-token:{GH_SENTINEL}", GH_B64, GH_B64.rstrip("=")]
    return any(form in str(value) for value in values for form in forms)


def write_gh_user(token: str | None = "env:MY_GH", *, github: bool = True, azure: bool = False) -> None:
    lines = ["github:", f"  enabled: {str(github).lower()}"]
    if token is not None:
        lines.append(f"  token: {token}")
    lines += ["azure_devops:", f"  enabled: {str(azure).lower()}"]
    user_config_file().write_text("\n".join(lines) + "\n", encoding="utf-8")


@pytest.fixture
def gh_reads(monkeypatch):
    """A recorder for `github_auth.token`: the sources a token was asked for."""
    asked: list[object] = []

    def token(source):
        asked.append(source)
        return GH_SENTINEL

    monkeypatch.setattr(github_auth, "token", token)
    return asked


def test_env_for_github_gives_the_three_variables(origin, monkeypatch):
    write_gh_user("env:MY_GH")
    monkeypatch.setenv("MY_GH", GH_SENTINEL)
    origin(GH_ORIGIN)
    env = git_auth.env_for(Path("."))
    assert env == github_auth.git_env(GH_SENTINEL, 0)
    assert env["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"
    assert env["GIT_CONFIG_VALUE_0"] == "Authorization: Basic " + GH_B64
    assert not any("followRedirects" in text for item in env.items() for text in item)


@pytest.mark.parametrize("url", [
    "https://github.com.evil.example/a/b",
    "https://evil.example/github.com/a/b",
    "http://github.com/a/b",
    "git@github.com:a/b.git",
    "ssh://git@github.com/a/b.git",
    "https://ghe.example.com/a/b",
    HTTPS_ORIGIN,
    "https://[unclosed/a/b",
    None,
])
def test_env_for_github_host_is_exact(gh_reads, origin, url):
    write_gh_user()
    origin(url)
    assert git_auth.env_for(Path(".")) == {}
    assert gh_reads == []


def test_env_for_github_host_is_matched_without_regard_to_case(gh_reads, origin):
    write_gh_user()
    origin("https://GitHub.COM/acme/repo")
    assert git_auth.env_for(Path(".")) == github_auth.git_env(GH_SENTINEL, 0)
    assert gh_reads == ["env:MY_GH"]


def test_env_for_github_off_loads_nothing():
    code = (
        "import json, sys\n"
        "from pathlib import Path\n"
        "from agentflow import git_auth, integrations_run\n"
        f"integrations_run._origin_url = lambda repo: {GH_ORIGIN!r}\n"
        "env = git_auth.env_for(Path('.'))\n"
        "print(json.dumps([env, 'agentflow.github_auth' in sys.modules]))\n"
    )
    write_gh_user(github=False, azure=True)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [{}, False]


def test_env_for_github_off_reads_no_token(gh_reads, origin):
    write_gh_user(github=False)
    origin(GH_ORIGIN)
    assert git_auth.env_for(Path(".")) == {}
    assert gh_reads == []


def test_env_for_github_none_reads_nothing(gh_reads, origin):
    write_gh_user("none")
    origin(GH_ORIGIN)
    assert git_auth.env_for(Path(".")) == {}
    assert gh_reads == []


def test_env_for_github_appends_after_existing_git_config(origin, monkeypatch):
    write_gh_user()
    monkeypatch.setenv("MY_GH", GH_SENTINEL)
    origin(GH_ORIGIN)
    monkeypatch.setenv("GIT_CONFIG_COUNT", "2")
    env = git_auth.env_for(Path("."))
    assert env == github_auth.git_env(GH_SENTINEL, 2)
    assert env["GIT_CONFIG_COUNT"] == "3"
    assert sorted(env) == ["GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_2", "GIT_CONFIG_VALUE_2"]


@pytest.mark.parametrize("count", ["x", "1000"])
def test_env_for_github_refuses_a_bad_count(gh_reads, origin, monkeypatch, count):
    write_gh_user()
    origin(GH_ORIGIN)
    monkeypatch.setenv("GIT_CONFIG_COUNT", count)
    with pytest.raises(GitError) as caught:
        git_auth.env_for(Path("."))
    assert str(caught.value) == git_auth.GIT_CONFIG_COUNT_LINE
    assert gh_reads == []


def test_env_for_github_source_failure_is_loud(origin, monkeypatch):
    write_gh_user("env:MY_GH")
    origin(GH_ORIGIN)
    monkeypatch.delenv("MY_GH", raising=False)
    with pytest.raises(github_auth.GitHubAuthError) as expected:
        github_auth.token("env:MY_GH")
    with pytest.raises(GitError) as caught:
        git_auth.env_for(Path("."))
    assert str(caught.value) == f"{expected.value} {expected.value.fix}"
    assert isinstance(caught.value.__cause__, github_auth.GitHubAuthError)
    assert not gh_leaks(caught.value)


def test_env_for_github_malformed_token_key_is_loud(origin):
    write_gh_user("bogus")
    origin(GH_ORIGIN)
    with pytest.raises(GitError) as caught:
        git_auth.env_for(Path("."))
    assert "github.token" in str(caught.value)
    assert isinstance(caught.value.__cause__, github_auth.GitHubAuthError)


def test_env_for_github_unreadable_user_file(gh_reads, origin):
    user_config_file().write_text("github: [unclosed\n", encoding="utf-8")
    origin(GH_ORIGIN)
    with pytest.raises(layers.LayerError) as expected:
        integrations_run.switches()
    with pytest.raises(GitError) as caught:
        git_auth.env_for(Path("."))
    assert str(caught.value) == str(expected.value)
    assert isinstance(caught.value.__cause__, layers.LayerError)
    assert gh_reads == []


def test_env_for_github_unset_and_no_gh_is_empty(origin, monkeypatch, tmp_path):
    write_gh_user(None)
    origin(GH_ORIGIN)
    monkeypatch.setenv("PATH", str(tmp_path / "nowhere"))
    assert git_auth.env_for(Path(".")) == {}


def test_env_for_github_unset_uses_gh(origin, gh, _gh_config_dir):
    write_gh_user(None)
    origin(GH_ORIGIN)
    assert git_auth.env_for(Path(".")) == {}  # the fake gh has no login
    (_gh_config_dir / "fake_token").write_text(GH_SENTINEL, encoding="utf-8")
    github_auth.forget()
    assert git_auth.env_for(Path(".")) == github_auth.git_env(GH_SENTINEL, 0)


def test_env_for_github_seam(origin, monkeypatch):
    write_gh_user()
    monkeypatch.setenv("MY_GH", GH_SENTINEL)
    origin(GH_ORIGIN)
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_GITHUB_GIT_BASE", "http://127.0.0.1:8080/")
    assert git_auth.env_for(Path("."))["GIT_CONFIG_KEY_0"] == "http.http://127.0.0.1:8080/.extraheader"
    monkeypatch.delenv("AGENTFLOW_TESTING")
    assert git_auth.env_for(Path("."))["GIT_CONFIG_KEY_0"] == "http.https://github.com/.extraheader"


def test_env_for_azure_unchanged_with_github_on(reads, origin, gh_reads):
    write_user(github=True)  # azure on with a pat connection, and GitHub on too
    assert git_auth.env_for(Path(".")) == {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_0": "Authorization: Basic " + B64,
    }
    assert gh_reads == []


def test_redact_scrubs_github_header():
    code = (
        "import json, sys\n"
        "from agentflow import git_auth, github_auth\n"
        f"secret = {GH_SENTINEL!r}\n"
        f"b64 = {GH_B64!r}\n"
        "env = github_auth.git_env(secret)\n"
        "text = f'fatal: {secret} x-access-token:{secret} {b64} {b64.rstrip(\"=\")} Authorization: Basic {b64}'\n"
        "out = git_auth.redact(text, env)\n"
        "print(json.dumps([out, git_auth.redact('fatal: nothing here', env), 'agentflow.ado_http' in sys.modules]))\n"
    )
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    out, untouched, ado_loaded = json.loads(done.stdout)
    assert not gh_leaks(out)
    assert out.startswith("fatal: [redacted]")
    assert untouched == "fatal: nothing here"
    assert ado_loaded is False


def test_redact_keeps_the_azure_path_with_a_github_entry_absent(reads, origin):
    write_user()
    env = git_auth.env_for(Path("."))
    assert not leaks(git_auth.redact(f"fatal: {SENTINEL} {B64}", env))


def test_github_source(origin, monkeypatch):
    def forbidden(*args, **kwargs):
        raise AssertionError("github_source must read nothing")

    monkeypatch.setattr(github_auth, "token", forbidden)
    monkeypatch.setattr(subprocess, "run", forbidden)
    for url in ("git@github.com:a/b.git", HTTPS_ORIGIN, None):
        write_gh_user()
        origin(url)
        assert git_auth.github_source(Path(".")) is None
    write_gh_user(github=False)
    origin(GH_ORIGIN)
    assert git_auth.github_source(Path(".")) is None
    for value, expected in ((None, "gh"), ("env:MY_GH", "env"), ("none", "none"), ("keychain", "keychain"),
                            ("file", "file"), ("bogus", git_auth.SOURCE_UNKNOWN)):
        write_gh_user(value)
        assert git_auth.github_source(Path(".")) == expected, value
    assert git_auth.SOURCE_UNKNOWN == "unknown"


def test_github_source_never_raises_on_a_user_file_it_cannot_read(origin, monkeypatch):
    origin(GH_ORIGIN)
    user_config_file().write_text("github: [unclosed\n", encoding="utf-8")
    assert git_auth.github_source(Path(".")) is None  # the switches cannot be read (C2)
    write_gh_user("env:MY_GH")

    def broken():
        raise layers.LayerError("github", "cannot read")

    monkeypatch.setattr(github_auth, "configured", broken)
    assert git_auth.github_source(Path(".")) == git_auth.SOURCE_UNKNOWN


# ---------------------------------------------------------------- GitHub, real git (issue-177, C2)


@pytest.fixture
def gh_served(tmp_path, monkeypatch):
    """A work repository whose real `origin` is a smart-HTTP remote that answers 401 without the GitHub header, while
    the engine reads `origin` as `GH_ORIGIN` and the seam points the header's scope at the remote."""
    if not _http_backend():
        pytest.skip("git http-backend is not installed")
    bare = tmp_path / "server" / "repo.git"
    bare.parent.mkdir()
    git(bare.parent, "init", "--bare", "-b", "main", str(bare))
    work = tmp_path / "work"
    work.mkdir()
    git(work, "init", "-b", "main")
    git(work, "config", "user.name", "T")
    git(work, "config", "user.email", "t@example.com")
    (work / "a.txt").write_text("one\n", encoding="utf-8")
    git(work, "add", ".")
    git(work, "commit", "-m", "first")
    sha = git(work, "rev-parse", "HEAD").stdout.strip()
    monkeypatch.setenv("GIT_TERMINAL_PROMPT", "0")
    monkeypatch.delenv("GIT_ASKPASS", raising=False)
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: GH_ORIGIN)
    with FakeAdo() as fake:
        remote = fake.serve_git(bare, auth="Basic " + GH_B64)
        monkeypatch.setenv("AGENTFLOW_TESTING", "1")
        monkeypatch.setenv("AGENTFLOW_GITHUB_GIT_BASE", fake.url)
        git(work, "remote", "add", "origin", remote)
        git(work, "config", "credential.helper", "")
        yield Served(bare, work, sha, [])


def _fake_tool(directory: Path, name: str) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / name
    script.write_text(f"#!/bin/sh\nprintf '%s' '{GH_SENTINEL}'\n", encoding="utf-8")
    script.chmod(0o755)


def _use_source(kind: str, monkeypatch, tmp_path, request) -> None:
    if kind == "env":
        write_gh_user("env:MY_GH")
        monkeypatch.setenv("MY_GH", GH_SENTINEL)
    elif kind == "gh":
        write_gh_user(None)
        request.getfixturevalue("gh")  # the fake `gh` first on PATH
        config = request.getfixturevalue("_gh_config_dir")
        (config / "fake_token").write_text(GH_SENTINEL + "\n", encoding="utf-8")
    elif kind == "keychain":
        write_gh_user("keychain")
        tools = tmp_path / "tools"
        _fake_tool(tools, "security")
        monkeypatch.setattr(github_auth, "_platform", lambda: "darwin")
        monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    else:
        write_gh_user("file")
        path = github_auth.token_file()
        path.parent.mkdir(parents=True, exist_ok=True)
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(GH_SENTINEL + "\n")
        os.chmod(path, 0o600)


@pytest.mark.parametrize("kind", ["gh", "keychain", "file", "env"])
def test_github_sources_reach_a_remote_that_requires_the_header(gh_served, monkeypatch, tmp_path, request, kind):
    _use_source(kind, monkeypatch, tmp_path, request)
    work = gh_served.work
    assert git(work, "push", "origin", "main", check=False).returncode != 0
    assert git(work, "ls-remote", "origin", check=False).returncode != 0
    env = {**os.environ, **git_auth.env_for(work)}
    assert git(work, "ls-remote", "origin", env=env).returncode == 0
    with _recording(monkeypatch, gh_served.argvs):
        gitops.push(work, "main")
        assert git(gh_served.bare, "rev-parse", "refs/heads/main").stdout.strip() == gh_served.sha
        assert gitops.sync_branch(work, "main") == ""
        claims._ls_remote(work, "refs/agentflow/claims/x")
    assert not gh_leaks(*gh_served.argvs)
    assert not gh_leaks((work / ".git" / "config").read_text(encoding="utf-8"))
    assert not gh_leaks((gh_served.bare / "config").read_text(encoding="utf-8"))
    assert not [name for name in os.environ if name.startswith("GIT_CONFIG_")]
    assert not [name for name, value in os.environ.items() if name != "MY_GH" and gh_leaks(value)]


# ---------------------------------------------------------------- GitHub, explain (issue-177, C2)

REJECTED_TEXT = "fatal: Authentication failed for 'https://github.com/acme/private.git/'"
NO_USER_TEXT = "fatal: could not read Username for 'https://github.com': terminal prompts disabled"
AZURE_TEXT = "fatal: could not read Username for 'https://dev.azure.com': terminal prompts disabled"


@pytest.fixture
def forgot(monkeypatch):
    """A recorder for `github_auth.forget`: how many times the token cache was emptied."""
    calls: list[int] = []
    monkeypatch.setattr(github_auth, "forget", lambda: calls.append(1))
    return calls


def test_explain_rejected(forgot):
    write_gh_user("env:MY_GH")
    env = github_auth.git_env(GH_SENTINEL)
    out = git_auth.explain(REJECTED_TEXT, env)
    line = git_auth.GITHUB_REJECTED_LINE.format(label="the environment variable MY_GH", source="env")
    assert out == f"{line}\n{REJECTED_TEXT}"
    assert forgot == [1]
    # git asks for a username after a 401 to a request that carried the header: the same verdict
    assert git_auth.explain(NO_USER_TEXT, env) == f"{line}\n{NO_USER_TEXT}"
    assert forgot == [1, 1]


def test_explain_no_token(forgot):
    write_gh_user(None)
    unset = git_auth.GITHUB_NO_TOKEN_LINE.format(source="unset")
    assert git_auth.explain(NO_USER_TEXT, {}) == f"{unset}\n{NO_USER_TEXT}"
    assert git_auth.explain(REJECTED_TEXT, {}) == f"{unset}\n{REJECTED_TEXT}"
    write_gh_user("gh")
    named = git_auth.GITHUB_NO_TOKEN_LINE.format(source="gh")
    assert git_auth.explain(NO_USER_TEXT, {}) == f"{named}\n{NO_USER_TEXT}"
    assert forgot == []


def test_explain_leaves_other_failures(forgot):
    write_gh_user("env:MY_GH")
    env = github_auth.git_env(GH_SENTINEL)
    assert git_auth.explain(AZURE_TEXT, {}) == AZURE_TEXT
    assert git_auth.explain(AZURE_TEXT, env) == AZURE_TEXT
    for text in ("remote: Repository not found.", "fatal: repository 'https://github.com/a/b/' not found"):
        assert git_auth.explain(text, env) == text
    assert forgot == []


def test_explain_with_github_off_imports_nothing():
    code = (
        "import json, sys\n"
        "from agentflow import git_auth\n"
        f"texts = [{REJECTED_TEXT!r}, {NO_USER_TEXT!r}]\n"
        "print(json.dumps([[git_auth.explain(t, {}) for t in texts], 'agentflow.github_auth' in sys.modules]))\n"
    )
    write_gh_user(github=False, azure=True)
    done = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, cwd=SERVER_ROOT,
                          env={**os.environ, "PYTHONPATH": str(SERVER_ROOT)}, timeout=60)
    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [[REJECTED_TEXT, NO_USER_TEXT], False]


def test_explain_never_raises(forgot, monkeypatch):
    unknown = git_auth.GITHUB_NO_TOKEN_LINE.format(source="unknown")
    write_gh_user("bogus")  # malformed: configured() raises GitHubAuthError
    assert git_auth.explain(NO_USER_TEXT, {}) == f"{unknown}\n{NO_USER_TEXT}"
    write_gh_user("env:MY_GH")

    def broken():
        raise layers.LayerError("github", "cannot read")

    with monkeypatch.context() as patched:
        patched.setattr(github_auth, "configured", broken)
        assert git_auth.explain(NO_USER_TEXT, {}) == f"{unknown}\n{NO_USER_TEXT}"
        rejected = git_auth.explain(REJECTED_TEXT, github_auth.git_env(GH_SENTINEL))
    assert rejected.splitlines()[0] == git_auth.GITHUB_REJECTED_LINE.format(
        label="an unreadable source", source="unknown")
    user_config_file().write_text("github: [unclosed\n", encoding="utf-8")
    assert git_auth.explain(NO_USER_TEXT, {}) == NO_USER_TEXT  # the switches cannot be read


def test_explain_seam(monkeypatch):
    write_gh_user("env:MY_GH")
    seam_texts = ["fatal: could not read Username for 'http://127.0.0.1:8080': terminal prompts disabled",
                  "fatal: Authentication failed for 'http://127.0.0.1:8080/x'"]
    for text in seam_texts:
        assert git_auth.explain(text, {}) == text
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    monkeypatch.setenv("AGENTFLOW_GITHUB_GIT_BASE", "http://127.0.0.1:8080/")
    line = git_auth.GITHUB_NO_TOKEN_LINE.format(source="env")
    for text in seam_texts:
        assert git_auth.explain(text, {}) == f"{line}\n{text}"
    other = "fatal: Authentication failed for 'http://127.0.0.1:9090/x'"
    assert git_auth.explain(other, {}) == other
    assert git_auth.explain(AZURE_TEXT, {}) == AZURE_TEXT


@pytest.mark.parametrize("env", [None, {}])
def test_scrubbed_explains_with_empty_env(env):
    write_gh_user(None)
    line = git_auth.GITHUB_NO_TOKEN_LINE.format(source="unset")
    assert gitops._scrubbed(NO_USER_TEXT, env) == f"{line}\n{NO_USER_TEXT}"
    assert gitops._scrubbed("fatal: nothing to see", env) == "fatal: nothing to see"


def test_scrubbed_redacts_then_explains(forgot):
    write_gh_user("env:MY_GH")
    env = github_auth.git_env(GH_SENTINEL)
    out = gitops._scrubbed(f"{REJECTED_TEXT} {GH_SENTINEL}", env)
    assert not gh_leaks(out)
    assert out.splitlines()[0].startswith("GitHub refused the token from the environment variable MY_GH")
    assert forgot == [1]


def test_claims_detail_keeps_the_line():
    line = git_auth.GITHUB_NO_TOKEN_LINE.format(source="unset")
    stderr = f"{line}\n{NO_USER_TEXT}\n"
    proc = subprocess.CompletedProcess(["git"], 128, "", stderr)
    detail = claims._detail(proc)
    assert detail == f"{line} ({NO_USER_TEXT})"
    assert len(detail) <= claims._DETAIL_MAX
    plain = subprocess.CompletedProcess(["git"], 128, "", f"remote: x\n{NO_USER_TEXT}\n")
    assert claims._detail(plain) == NO_USER_TEXT
    refused = git_auth.GITHUB_REJECTED_LINE.format(label="the environment variable MY_GH", source="env")
    long = subprocess.CompletedProcess(["git"], 128, "", f"{refused}\nfatal: {'x' * 400}\n")
    assert claims._detail(long).startswith("GitHub refused the token from ")
    assert len(claims._detail(long)) == claims._DETAIL_MAX
    single = subprocess.CompletedProcess(["git"], 128, "", f"{line}\n")
    assert claims._detail(single) == line


# ---------------------------------------------------------------- GitHub, explain, real git (issue-177, C2)


def test_real_git_pins_the_two_messages(gh_served):
    """What git says (Assumption 6, as observed): a server's 401 to a request with no credentials, or only with the
    header, makes git ask for a username (`could not read Username`), so only the env tells "no token" from "refused";
    `Authentication failed` is what git says when a username and password it was given are refused."""
    work = gh_served.work
    scope = github_auth.seam_scope()
    assert scope is not None
    port = scope.rsplit(":", 1)[1].rstrip("/")
    no_user = rf"could not read Username for 'http://127\.0\.0\.1:{port}': terminal prompts disabled"
    bare = git(work, "ls-remote", "origin", check=False)
    assert bare.returncode != 0
    last = bare.stderr.strip().splitlines()[-1]
    assert re.search(no_user, last), last
    wrong = {**os.environ, **github_auth.git_env("wrongtoken0123", 0, scope)}
    bad = git(work, "ls-remote", "origin", check=False, env=wrong)
    assert bad.returncode != 0
    last = bad.stderr.strip().splitlines()[-1]
    assert re.search(no_user, last), last
    url = git(work, "config", "remote.origin.url").stdout.strip().replace("http://", "http://user:pw@")
    given = git(work, "ls-remote", url, check=False)
    assert given.returncode != 0
    last = given.stderr.strip().splitlines()[-1]
    assert re.search(rf"Authentication failed for 'http://127\.0\.0\.1:{port}/", last), last


def test_unset_and_no_gh_names_the_fix(gh_served, gh, _gh_config_dir):
    write_gh_user(None)  # no fake_token: the fake `gh auth token` fails, so no header is sent
    line = gitops.sync_branch(gh_served.work, "main")
    assert line
    assert "`github.token`" in line
    assert "`gh auth login`" in line
    assert "could not read Username" in line
    with pytest.raises(claims.Unreachable) as caught:
        claims._ls_remote(gh_served.work, "refs/agentflow/claims/x")
    assert "github.token" in str(caught.value)


def test_wrong_token_forgets_and_tries_nothing_else(gh_served, gh, _gh_config_dir, monkeypatch):
    write_gh_user("env:MY_GH")
    monkeypatch.setenv("MY_GH", "wrongtoken0123")
    (_gh_config_dir / "fake_token").write_text(GH_SENTINEL + "\n", encoding="utf-8")
    line = gitops.sync_branch(gh_served.work, "main")
    assert "GitHub refused the token from the environment variable MY_GH (github.token: env)" in line
    assert not (_gh_config_dir / "auth.log").exists()  # `gh` was never asked
    assert not gh_leaks(line)
    monkeypatch.setenv("MY_GH", GH_SENTINEL)  # the user fixed it; nothing here calls `forget()`
    gitops.push(gh_served.work, "main")  # the remote was empty; the push proves the fixed token is the one sent
    assert git(gh_served.bare, "rev-parse", "refs/heads/main").stdout.strip() == gh_served.sha
    assert gitops.sync_branch(gh_served.work, "main") == ""


def test_explicit_gh_without_gh_names_the_source(gh_served, monkeypatch):
    write_gh_user("gh")
    real = github_auth.shutil.which

    def which(name, *args, **kwargs):
        return None if name == "gh" else real(name, *args, **kwargs)

    monkeypatch.setattr(github_auth.shutil, "which", which)
    line = gitops.sync_branch(gh_served.work, "main")
    assert "gh auth token" in line
    assert "Install `gh` and run `gh auth login`" in line
    assert not gh_leaks(line)
