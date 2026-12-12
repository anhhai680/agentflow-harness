"""`git_auth.env_for`: the scoped PAT header for the runner's own git calls (issue-157, slice A3, section 8, C4)."""

from __future__ import annotations

import ast
import base64
import contextlib
import json
import os
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path

import fake_az
import pytest
from conftest import user_config_file

from agentflow import ado_auth, claims, git_auth, gitops, integrations, integrations_run
from agentflow.gitops import GitError
from agentflow.tests import fake_ado
from agentflow.tests.fake_ado import AZ_SENTINEL, SENTINEL, FakeAdo, leaks

ORG_URL = "https://dev.azure.com/contoso"
HTTPS_ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/repo"
B64 = base64.b64encode(f":{SENTINEL}".encode()).decode("ascii")
SERVER_ROOT = Path(__file__).resolve().parents[2]


def write_user(
    *, azure: bool = True, git_auth: str = "pat", connections: list[str] | None = None, token: str = "env:AGENTFLOW_ADO_TEST_PAT"
) -> None:
    lines = ["azure_devops:", f"  enabled: {str(azure).lower()}"]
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
    for name in ("GIT_CONFIG_COUNT", "AGENTFLOW_ADO_BASE", "AGENTFLOW_TESTING"):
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
    from agentflow import layers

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


def test_git_auth_imports_azure_only_inside_env_for():
    tree = ast.parse(Path(git_auth.__file__).read_text(encoding="utf-8"))
    for node in tree.body:
        if isinstance(node, ast.Import):
            names = [alias.name for alias in node.names]
        elif isinstance(node, ast.ImportFrom):
            names = [node.module or ""] + [alias.name for alias in node.names]
        else:
            continue
        assert not any(name.rsplit(".", 1)[-1] in ("ado_auth", "ado_http") for name in names), names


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


def test_every_origin_call_takes_env_for(flow_repo, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_TEST_KEEP", "kept")
    calls = _origin_calls(flow_repo, monkeypatch)
    for label, call in calls:
        spy = Spy(monkeypatch, MARKER)
        call()
        assert spy.asked, label
        assert all(path == flow_repo.root for path in spy.asked), label
        network = spy.network()
        assert network, label
        for argv, env in network:
            assert env is not None, (label, argv)
            assert {name: env.get(name) for name in MARKER} == MARKER, (label, argv)
            assert env.get("AGENTFLOW_TEST_KEEP") == "kept", (label, argv)
            joined = " ".join(argv)
            for flag in (*gitops.HARDENED[:1], "core.hooksPath=/dev/null", "core.fsmonitor=false",
                         "credential.helper=", "gc.auto=0", "maintenance.auto=false"):
                assert flag in joined, (label, flag, argv)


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
