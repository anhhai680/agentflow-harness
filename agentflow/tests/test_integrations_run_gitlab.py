"""The actor side of a GitLab repository (issue-279, L1): it is recognised from `origin`, parked or refused, and never
reaches `gh` (Design §2 and §3, C8 and C9). A connected one may start a run (issue-280, C6 and C7)."""

from __future__ import annotations

import dataclasses
import json
import os
import shlex
import subprocess
import sys
from pathlib import Path

import pytest
import test_dashboard
import test_init
import test_switches
import yaml
from conftest import ROOT, run_git, user_config_file
from test_backlog import ClaimBoard
from test_module_queue import QUEUE_YML

from agentflow import (
    dashboard,
    doctor,
    flow,
    forge,
    gitlab_auth,
    integrations,
    integrations_run,
    layers,
    module_queue,
    pipeline,
    run_cli,
)
from agentflow.config import load_config
from agentflow.integrations import (
    GITHUB_ONLY,
    NO_GITLAB_CONNECTION_LINE,
    PARKED_LINE,
    Hosts,
    HostOff,
)
from agentflow.pipeline import RunOptions, start, start_refusal
from agentflow.state import runs_root
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

# Fixtures the tests of other files define, under their own names.
dash = test_dashboard.dash
bdash = test_dashboard.bdash
idash = test_dashboard.idash
toy_repo = test_init.toy_repo
fakebin = test_init.fakebin
fake_checks = test_switches.fake_checks

KINDS = ["gitlab", "gitlab_enterprise"]
CASES = ["off", "no_match"]  # the two that are parked; a connected repository starts
ISSUE_COMMANDS = [["run", "feature", "--issue", "5"], ["run", "feature", "--issue", "5", "--dry-run"],
                  ["explain", "feature", "--issue", "5"]]
URLS = {
    "gitlab": "https://gitlab.com/fabrikam/app.git",
    "gitlab_enterprise": "https://gitlab.contoso.com/fabrikam/app.git",
}
CONNECTIONS = {
    "gitlab": {"path": "fabrikam", "token": "env:GL_PAT"},
    "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "env:GL_PAT"},
}


@pytest.fixture(autouse=True)
def fresh_origins():
    integrations_run._ORIGINS.clear()  # the repository's origin is read once per process
    yield
    integrations_run._ORIGINS.clear()


# --------------------------------------------------------------------------- helpers


def write_user(**blocks: dict) -> None:
    user_config_file().write_text(yaml.safe_dump(blocks), encoding="utf-8")


def connect(host: str) -> None:
    """A user file whose switch for `host` is on and whose one connection serves the repository."""
    write_user(**{host: {"enabled": True, "connections": [CONNECTIONS[host]]}})


def case(host: str, name: str, **more: dict) -> str:
    """Write the user file of one parked row of Design §3's table and return the line that refuses a start there. A
    self-managed host is only recognised through its connections, so every row keeps one on its hostname."""
    connection = dict(CONNECTIONS[host])
    if name == "no_match":
        connection["path"] = "elsewhere"
    write_user(**{host: {"enabled": name != "off", "connections": [connection]}}, **more)
    return {"off": PARKED_LINE[host], "no_match": NO_GITLAB_CONNECTION_LINE[host]}[name]


def origin(repo: Path, url: str) -> Path:
    run_git(repo, "remote", "add", "origin", url)
    return repo


def configure(repo: Path, **blocks: dict) -> Path:
    """The `python` fixture pack's config with `blocks` written over it: a mapping is merged one level deep."""
    path = repo / ".agentflow" / "config.yaml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    for key, value in blocks.items():
        data[key] = {**data[key], **value} if isinstance(data.get(key), dict) and isinstance(value, dict) else value
    path.write_text(yaml.safe_dump(data), encoding="utf-8")
    return path


def cfg_of(repo: Path):
    return load_config(repo / ".agentflow" / "config.yaml")


def refused(repo: Path) -> list[str]:
    """The run folders of `repo`: none may exist after a refusal."""
    root = runs_root(repo)
    return [p.name for p in root.iterdir() if p.is_dir()] if root.exists() else []


# --------------------------------------------------------------------------- recognising a repository


@pytest.mark.parametrize("url", ["https://gitlab.com/fabrikam/platform/api.git",
                                 "https://GITLAB.com/Fabrikam/Platform/API/",
                                 "git@gitlab.com:fabrikam/platform/api",
                                 "ssh://git@gitlab.com:22/fabrikam/platform/api.git"])
def test_every_form_of_origin_finds_the_same_connection(pack_repo_python, url):
    write_user(gitlab={"enabled": True, "connections": [{"path": "fabrikam", "token": "env:GL_PAT"},
                                                        {"path": "fabrikam/platform", "token": "env:GL_PAT"}]})
    repo = origin(pack_repo_python, url)
    cfg = cfg_of(repo)
    assert cfg.hosts == Hosts("gitlab", "gitlab")
    assert integrations_run.gitlab_connection_for(repo, cfg).path == "fabrikam/platform"


def test_a_neighbouring_group_gets_no_connection(pack_repo_python):
    write_user(gitlab={"enabled": True, "connections": [CONNECTIONS["gitlab"]]})
    repo = origin(pack_repo_python, "https://gitlab.com/fabrikam-labs/api.git")
    assert integrations_run.gitlab_connection_for(repo, cfg_of(repo)) is None


def test_gitlab_hosts_ignores_the_switch():
    assert integrations_run.gitlab_hosts() == frozenset()  # no user file
    write_user(gitlab={"connections": [CONNECTIONS["gitlab"]]},
               gitlab_enterprise={"enabled": False, "connections": [CONNECTIONS["gitlab_enterprise"],
                                                                    {"hostname": "gitlab.com", "path": "x",
                                                                     "token": "file"}]})
    assert integrations_run.gitlab_hosts() == frozenset({"gitlab.contoso.com"})


def test_a_self_managed_host_without_a_connection_is_github(pack_repo_python):
    repo = origin(pack_repo_python, URLS["gitlab_enterprise"])
    assert cfg_of(repo).hosts == GITHUB_ONLY


def test_a_host_in_both_lists_is_github_enterprise(pack_repo_python):
    ghe = {"hostname": "gitlab.contoso.com", "organization": "fabrikam", "token": "env:GHE_PAT"}
    write_user(github_enterprise={"enabled": True, "connections": [ghe]},
               gitlab_enterprise={"enabled": True, "connections": [CONNECTIONS["gitlab_enterprise"]]})
    repo = origin(pack_repo_python, URLS["gitlab_enterprise"])
    assert cfg_of(repo).hosts == Hosts("github_enterprise", "github_enterprise")
    configure(repo, forge={"host": "gitlab_enterprise"})
    cfg = cfg_of(repo)
    assert cfg.hosts == Hosts("gitlab_enterprise", "gitlab_enterprise")
    assert integrations_run.gitlab_connection_for(repo, cfg) is None


def test_an_explicit_gitlab_forge_on_another_origin_gets_no_connection(pack_repo_python):
    write_user(gitlab={"enabled": True, "connections": [CONNECTIONS["gitlab"]]})
    repo = origin(pack_repo_python, "https://github.com/fabrikam/app.git")
    configure(repo, forge={"host": "gitlab"})
    cfg = cfg_of(repo)
    assert cfg.hosts == Hosts("gitlab", "gitlab")
    assert integrations_run.gitlab_connection_for(repo, cfg) is None


def test_forge_host_github_keeps_a_gitlab_com_repository_on_github(pack_repo_python):
    repo = origin(pack_repo_python, URLS["gitlab"])
    configure(repo, forge={"host": "github"})
    cfg = cfg_of(repo)
    assert cfg.hosts == GITHUB_ONLY
    assert integrations_run.start_line(cfg, repo) is None


def test_a_github_repository_is_not_refused(pack_repo_python):
    repo = origin(pack_repo_python, "https://github.com/acme/app.git")
    assert integrations_run.start_line(cfg_of(repo), repo) is None


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("host", KINDS)
def test_the_three_cases(host, name, pack_repo_python):
    line = case(host, name)
    repo = origin(pack_repo_python, URLS[host])
    cfg = cfg_of(repo)
    assert cfg.hosts == Hosts(host, host)
    assert integrations_run.parked(cfg, repo).line == line
    assert integrations_run.start_line(cfg, repo) == start_refusal(cfg, repo, {}) == line


@pytest.mark.parametrize("host", KINDS)
def test_a_connected_repository_may_start(host, pack_repo_python):
    connect(host)
    repo = origin(pack_repo_python, URLS[host])
    cfg = cfg_of(repo)
    assert cfg.hosts == Hosts(host, host)
    assert integrations_run.parked(cfg, repo) is None
    assert integrations_run.start_line(cfg, repo) is None
    for params in ({}, {"module": "demo"}, {"issue": ""}, {"issue": "5"}):  # a named issue is read, not refused
        assert start_refusal(cfg, repo, params) is None


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("host", KINDS)
def test_a_parked_repository_with_an_issue_shows_the_parked_line(host, name, pack_repo_python):
    line = case(host, name)
    repo = origin(pack_repo_python, URLS[host])
    cfg = cfg_of(repo)
    assert integrations_run.start_line(cfg, repo) == start_refusal(cfg, repo, {"issue": "5"}) == line


def nothing_made(repo: Path) -> None:
    """No run, no branch and no worktree."""
    assert refused(repo) == []
    assert run_git(repo, "for-each-ref", "--format=%(refname)", "refs/heads").split() == ["refs/heads/main"]
    assert run_git(repo, "worktree", "list", "--porcelain").count("worktree ") == 1


def gh_log(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


ISSUE_PATH = "/api/v4/projects/fabrikam%2Fapp/issues/5"
SECRET = "SECRET-TITLE"


@pytest.fixture
def issue_repo(pack_repo_python, tmp_path, monkeypatch):
    """`(repo, bare, served)`: a connected repository whose real `origin` is the bare repository `bare` while host
    detection reads the GitLab URL, and the fake server its project is on. Nothing may start an agent from it."""

    def make(host: str):
        connect(host)
        bare = tmp_path / "bare.git"
        run_git(tmp_path, "init", "-q", "--bare", str(bare))
        repo = origin(pack_repo_python, str(bare))
        monkeypatch.setattr(integrations_run, "_origin_url", lambda path: URLS[host])
        monkeypatch.setattr(gitlab_auth, "_CACHE", {})
        monkeypatch.setenv("GL_PAT", "GL-SENTINEL-TOKEN-issue")
        monkeypatch.setattr(run_cli, "_preflight", lambda cfg: None)  # no agent has to be installed
        monkeypatch.setattr(pipeline, "advance", lambda *args, **kwargs: pytest.fail("a run advanced"))
        monkeypatch.chdir(repo)
        served = FakeGitLab()
        servers.append(served)
        served.__enter__()
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        served.serve("fabrikam/app")
        return repo, bare, served

    servers: list[FakeGitLab] = []
    yield make
    for served in servers:
        served.__exit__(None, None, None)


@pytest.mark.parametrize("answer", ["confidential", "no_flag", "not_found"])
@pytest.mark.parametrize("host", KINDS)
def test_an_issue_is_read_before_anything_is_made(host, answer, issue_repo, gh, capsys):
    repo, bare, served = issue_repo(host)
    line = integrations.GITLAB_CONFIDENTIAL
    if answer == "confidential":
        served.add_issue(5, title=SECRET, description=SECRET, confidential=True)
    elif answer == "no_flag":
        served.reply("GET", ISSUE_PATH, 200, {"iid": 5, "title": SECRET, "description": SECRET, "state": "opened",
                                             "labels": []})
    else:
        line = integrations.GITLAB_ISSUE_NOT_FOUND
    assert flow.main(ISSUE_COMMANDS[0]) == 1
    captured = capsys.readouterr()
    assert captured.out.strip() == f"error: {line.format(number=5)}"
    assert SECRET not in captured.out + captured.err
    assert [(one["method"], one["path"]) for one in served.requests] == [("GET", ISSUE_PATH)]
    nothing_made(repo)
    assert run_git(bare, "for-each-ref") == "" and gh_log(gh) == ""


@pytest.mark.parametrize("args", ISSUE_COMMANDS[1:])
@pytest.mark.parametrize("host", KINDS)
def test_explain_and_a_dry_run_ask_nothing(host, args, issue_repo, gh, capsys):
    repo, _, served = issue_repo(host)
    assert flow.main(args) == 0, capsys.readouterr()
    assert served.requests == [] and gh_log(gh) == ""
    nothing_made(repo)


@pytest.mark.parametrize("url", ["https://gitlab.com/fabrikam/app/-/issues/5",
                                 "https://evil.example/fabrikam/app/-/issues/5"])
@pytest.mark.parametrize("host", KINDS)
def test_an_issue_url_is_no_issue_number(host, url, issue_repo, gh, capsys):
    repo, _, served = issue_repo(host)
    assert flow.main(["run", "feature", "--issue", url]) == 1
    assert capsys.readouterr().out.strip() == f"error: --issue takes an issue number such as 42, not {url!r}"
    assert served.requests == [] and gh_log(gh) == ""
    nothing_made(repo)


def test_a_broken_user_file_keeps_gitlab_com_on_gitlab(pack_repo_python):
    user_config_file().write_text('github:\n  enabled: "yes"\n', encoding="utf-8")
    repo = origin(pack_repo_python, URLS["gitlab"])
    cfg = cfg_of(repo)
    assert cfg.hosts == Hosts("gitlab", "gitlab")
    assert "github.enabled" in start_refusal(cfg, repo, {})
    with pytest.raises(HostOff):
        forge.for_repo(repo, cfg)


def test_a_broken_user_file_keeps_an_explicit_gitlab_forge(pack_repo_python):
    user_config_file().write_text('github:\n  enabled: "yes"\n', encoding="utf-8")
    repo = origin(pack_repo_python, URLS["gitlab_enterprise"])
    configure(repo, forge={"host": "gitlab_enterprise"})
    cfg = cfg_of(repo)  # a self-managed host needs no list here: the pack names it
    assert cfg.hosts == Hosts("gitlab_enterprise", "gitlab_enterprise")
    with pytest.raises(layers.LayerError) as err:
        integrations_run.switches()
    assert start_refusal(cfg, repo, {}) == str(err.value)
    with pytest.raises(HostOff):
        forge.for_repo(repo, cfg)


def test_a_refused_pair_loads_as_gitlab(pack_repo_python):
    repo = origin(pack_repo_python, URLS["gitlab"])
    configure(repo, tracker={"kind": "github"})
    assert cfg_of(repo).hosts == Hosts("gitlab", "gitlab")


FOR_REPO = """
import importlib, json, sys
sys.path.insert(0, sys.argv[1])
from types import SimpleNamespace
from agentflow import integrations
from agentflow.forge import HostError
module = importlib.import_module("agentflow." + sys.argv[2])
def ask(kind, on):
    cfg = SimpleNamespace(hosts=integrations.Hosts(kind, kind),
                          switches=integrations.Switches(True, True, True, on, on))
    try:
        return ["returned", module.for_repo(".", cfg).name]
    except integrations.HostOff as exc:
        return ["off", exc.host]
    except HostError as exc:
        return ["error", str(exc)]
hosts = ("agentflow.forge_github", "agentflow.tracker_github", "agentflow.forge_azure", "agentflow.tracker_azure",
         "agentflow.forge_gitlab", "agentflow.tracker_gitlab")
off = [ask(kind, False) for kind in integrations.GITLAB_KINDS]
loaded = sorted(m for m in hosts if m in sys.modules)
print(json.dumps({"off": off, "loaded": loaded, "on": [ask(kind, True) for kind in integrations.GITLAB_KINDS]}))
"""


@pytest.mark.parametrize("module, on", [
    ("forge", [["returned", "gitlab"], ["returned", "gitlab_enterprise"]]),
    ("tracker", [["returned", "gitlab"], ["returned", "gitlab_enterprise"]]),
])
def test_for_repo_refuses_before_any_import(module, on):
    done = subprocess.run([sys.executable, "-I", "-c", FOR_REPO, str(ROOT), module], cwd=ROOT, capture_output=True,
                          text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    out = json.loads(done.stdout.strip().splitlines()[-1])
    assert out == {"off": [["off", "gitlab"], ["off", "gitlab_enterprise"]], "loaded": [], "on": on}


# --------------------------------------------------------------------------- what the commands and the page show


@pytest.mark.parametrize("args", [["run", "feature", "--module", "demo"],
                                  ["run", "feature", "--module", "demo", "--dry-run"],
                                  ["explain", "feature", "--module", "demo"]])
@pytest.mark.parametrize("name", [*CASES, "refused_pair"])
@pytest.mark.parametrize("host", KINDS)
def test_the_cli_refuses(host, name, args, pack_repo_python, monkeypatch, capsys):
    repo = origin(pack_repo_python, URLS[host])
    if name == "refused_pair":
        line = case(host, "off")
        configure(repo, tracker={"kind": "github"})
    else:
        line = case(host, name)
    monkeypatch.chdir(repo)
    assert flow.main(args) == 2
    captured = capsys.readouterr()
    assert captured.err.strip() == line and captured.out == ""
    assert refused(repo) == []


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("host", KINDS)
def test_the_queue_says_it_once_and_starts_nothing(host, name, flow_repo, tmp_path, monkeypatch):
    board = ClaimBoard(flow_repo, tmp_path, QUEUE_YML)
    line = case(host, name)
    run_git(board.root, "remote", "set-url", "origin", URLS[host])
    cfg = dataclasses.replace(board.cfg, hosts=Hosts(host, host))
    monkeypatch.setattr(module_queue, "_sweep_worktrees", lambda *a, **k: None)
    started: list[str] = []
    said: list[str] = []
    assert module_queue.run_queue(cfg, board.root, 5, lambda m: started.append(m) or "r", once=True,
                                  log=said.append) == 0
    assert said.count(line) == 1 and started == []


def gitlab_page(page, monkeypatch, host: str) -> None:
    """`page`'s repository becomes a GitLab one: a GitLab `origin`, and a pack that names the forge (the fixture's pack
    sits outside the repository, so its `origin` is not read; the server reloads a config whose user file changed)."""
    monkeypatch.setattr(integrations_run, "_ORIGINS", {})  # the origin is read once per path per process
    run_git(page.flow.root, "remote", "set-url", "origin", URLS[host])
    page.server.cfg = page.flow.configure({"issues": {"sync_label": "agentflow"}, "forge": {"host": host}})


@pytest.mark.parametrize("name", CASES)
@pytest.mark.parametrize("host", KINDS)
def test_start_on_the_page_is_a_409_with_the_line(host, name, idash, monkeypatch):
    line = case(host, name)
    gitlab_page(idash, monkeypatch, host)
    code, _, body = idash.post("/api/backlog/start", {"item": "issue:12"})
    assert code == 409 and test_dashboard.payload(body) == {"error": line}
    test_dashboard.settle(idash)
    assert idash.fake.calls == []  # no agent call, no run


def test_the_page_shows_the_pair_and_no_new_switch(dash, monkeypatch):
    def shown(path: str) -> dict:
        return test_dashboard.payload(dash.get(path)[2])

    before = set(shown("/api/user-config")["integrations"])
    line = case("gitlab", "off")
    gitlab_page(dash, monkeypatch, "gitlab")
    info = shown("/api/info")
    assert info["hosts"] == {"forge": "gitlab", "tracker": "gitlab"}
    assert set(info["integrations"]) == {"github", "azure_devops", "github_enterprise"}
    assert set(shown("/api/user-config")["integrations"]) == before
    assert not {"gitlab", "gitlab_enterprise"} & before
    assert [repo["parked"] for repo in shown("/api/repos")["repos"]] == [line]


def test_init_prints_the_parked_line_and_writes_nothing(toy_repo):
    run_git(toy_repo, "remote", "set-url", "origin", "https://gitlab.com/fabrikam/toy.git")
    code, out = test_init.run_init(toy_repo)  # GitLab is off by default
    assert code == 1
    assert PARKED_LINE["gitlab"] in out
    assert not (toy_repo / ".agentflow").exists()


@pytest.mark.parametrize("pair", [{}, {"tracker": {"kind": "github"}}], ids=["auto", "refused_pair"])
def test_no_gh_call(pair, pack_repo_python, tmp_path, gh, monkeypatch, capsys):
    """With GitHub on and the GitHub syncs asked for, nothing about a GitLab repository runs `gh`."""
    bare = tmp_path / "served.git"
    run_git(tmp_path, "init", "-q", "--bare", str(bare))  # what `git ls-remote origin` reads instead of GitLab
    repo = origin(pack_repo_python, URLS["gitlab"])
    lanes = ["feature", "bug", "eval", "design", "vuln"]
    configure(repo, issues={"sync_label": "agentflow"}, vuln={"sync": True}, lanes=lanes, **pair)
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # no git command may reach a real host
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    real = doctor.run_bounded

    def serve(argv, cwd, env=None):
        if argv[:2] == ["git", "ls-remote"]:
            argv = [*argv[:2], str(bare), *argv[3:]]
        return real(argv, cwd, env)

    monkeypatch.setattr(doctor, "run_bounded", serve)
    monkeypatch.chdir(repo)
    for enabled in (False, True):
        connect("gitlab") if enabled else case("gitlab", "off")
        cfg = cfg_of(repo)
        assert cfg.issues.sync_label == "agentflow" and cfg.switches.github
        # a connected repository may start, so there only a start that fails (an issue with no token) or starts nothing
        # is asked
        monkeypatch.delenv("GL_PAT", raising=False)
        args, code = (["--issue", "5"], 1) if enabled else (["--module", "demo"], 2)
        assert flow.main(["run", "feature", *args]) == code
        assert flow.main(["run", "feature", "--module", "demo", "--dry-run"]) == (0 if enabled else 2)
        flow.main(["sync-prs"])
        server = dashboard.make_server(repo, cfg, "127.0.0.1", 0, "k" * 40)
        try:
            dashboard.refresh_once(server)
        finally:
            server.server_close()
        doctor.run_checks(cfg, repo)
        assert module_queue.run_queue(cfg, repo, 5, lambda m: "r", once=True, log=lambda m: None) == 0
    capsys.readouterr()
    assert not gh.exists() or gh.read_text(encoding="utf-8") == ""


# --------------------------------------------------------------------------- what a started run records


SENTINEL = "GL-SENTINEL-TOKEN-start-91ab"


@pytest.fixture
def token_reads(monkeypatch):
    """A recorder for `gitlab_auth.token`: nothing at run start may ask for a token."""
    asked: list[object] = []

    def token(conn):
        asked.append(conn)
        return SENTINEL

    monkeypatch.setattr(gitlab_auth, "token", token)
    monkeypatch.setenv("GL_PAT", SENTINEL)
    return asked


def begin(flow_repo, monkeypatch, url: str):
    """A run started with `url` as `origin`; the config is loaded after the origin is set, so its hosts follow it."""
    monkeypatch.setattr(integrations_run, "_origin_url", lambda repo: url)
    run = start(flow_repo.configure(), flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    [event] = flow_repo.events(run, "run_started")
    return run, event


@pytest.mark.parametrize(("source", "recorded"), [({"token": "env:GL_PAT"}, "env"), ({"token": "keychain"}, "keychain"),
                                                  ({"token": "file"}, "file"),
                                                  ({"token": "keychain", "git_auth": "credential_manager"},
                                                   "credential_manager")])
@pytest.mark.parametrize("host", KINDS)
def test_run_started_names_the_host(host, source, recorded, flow_repo, token_reads, monkeypatch):
    write_user(**{host: {"enabled": True, "connections": [{**CONNECTIONS[host], **source}]}})
    run, event = begin(flow_repo, monkeypatch, URLS[host])
    hostname = URLS[host].split("/")[2]
    assert (event["forge"], event["gitlab_host"], event["gitlab_git_auth"]) == (host, hostname, recorded)
    assert run.state["gitlab_host"] == hostname
    assert token_reads == [] and SENTINEL not in json.dumps(event)


@pytest.mark.parametrize("host", KINDS)
def test_an_ssh_origin_records_the_host_alone(host, flow_repo, token_reads, monkeypatch):
    connect(host)
    hostname = URLS[host].split("/")[2]
    run, event = begin(flow_repo, monkeypatch, f"git@{hostname}:fabrikam/app.git")
    assert event["gitlab_host"] == run.state["gitlab_host"] == hostname
    assert "gitlab_git_auth" not in event and token_reads == []


def test_a_github_run_records_no_gitlab_host(flow_repo, token_reads, monkeypatch):
    connect("gitlab")
    run, event = begin(flow_repo, monkeypatch, "https://github.com/fabrikam/app.git")
    assert event["forge"] == "github"
    assert "gitlab_host" not in event and "gitlab_git_auth" not in event
    assert "gitlab_host" not in run.state


# --------------------------------------------------------------------------- end to end


ABSENT = """
import sys
sys.path.insert(0, sys.argv[1])
from pathlib import Path
from agentflow import doctor, flow
from agentflow.config import load_config
repo = Path.cwd()
code = flow.main(["run", "feature", "--module", "demo", "--dry-run"])
flow.main(["validate"])
rows = doctor.run_checks(load_config(repo / ".agentflow" / "config.yaml"), repo)
assert rows[0].name == "integrations"
names = ("gitlab_auth", "gitlab_http", "gitlab_text", "gitlab_checks", "gitlab_pipelines", "gitlab_repo",
         "gitlab_issues", "forge_gitlab", "tracker_gitlab")
loaded = [name for name in names if "agentflow." + name in sys.modules]
print("RESULT", code, loaded)
"""


@pytest.mark.parametrize("url, code", [("https://gitlab.com/fabrikam/api.git", 2),
                                       ("https://github.com/acme/app.git", 0)])
def test_absent_when_off(url, code, pack_repo_python, gh, monkeypatch):
    write_user(gitlab={"enabled": False, "connections": [CONNECTIONS["gitlab"]]},
               gitlab_enterprise={"enabled": False, "connections": [CONNECTIONS["gitlab_enterprise"]]})
    repo = origin(pack_repo_python, url)
    monkeypatch.setenv("GL_PAT", "GL-SENTINEL-TOKEN-off")
    for name in ("HTTPS_PROXY", "https_proxy", "HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(name, "http://127.0.0.1:9")  # no git command may reach a real host
    monkeypatch.setenv("NO_PROXY", "127.0.0.1,localhost")
    monkeypatch.setenv("no_proxy", "127.0.0.1,localhost")
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        done = subprocess.run([sys.executable, "-c", ABSENT, str(ROOT)], cwd=repo, capture_output=True, text=True,
                              timeout=120)
        assert done.returncode == 0, done.stderr
        assert done.stdout.strip().splitlines()[-1] == f"RESULT {code} []"
        assert served.requests == []


def test_a_github_run_never_shows_a_gitlab_token(flow_repo, fake_checks, tmp_path, monkeypatch):
    """A GitHub run with the GitLab switch on: the connection's `env:NAME` and the five floor names reach no agent and
    no gate, and their value is in no argv, event, run file or state file."""
    sentinel = "GL-SENTINEL-TOKEN-run-77ac"
    names = ["MY_GL_PAT", "GITLAB_TOKEN", "GITLAB_ACCESS_TOKEN", "GITLAB_PRIVATE_TOKEN", "GL_TOKEN", "CI_JOB_TOKEN"]
    for name in names:
        monkeypatch.setenv(name, sentinel)
    monkeypatch.setenv("AGENTFLOW_FAKE_ENV", ",".join(["PATH", *names]))
    write_user(gitlab={"enabled": True, "connections": [{"path": "fabrikam", "token": "env:MY_GL_PAT"}]})
    dump = tmp_path / "gate-env.jsonl"
    record = f"import json, os; open({str(dump)!r}, 'a').write(json.dumps(dict(os.environ)) + chr(10))"
    gate = f"{shlex.quote(sys.executable)} -c {shlex.quote(record)}"
    cfg = test_switches.lane(flow_repo, {"gates": {"ok": {"run": gate}}})
    assert cfg.switches.gitlab and os.environ["MY_GL_PAT"] == sentinel

    run = start(cfg, flow_repo.root, "feature", {"module": "demo"}, RunOptions())
    assert test_switches.finish_lane(run, cfg)[0] == "done"

    gate_envs = [json.loads(line) for line in dump.read_text(encoding="utf-8").splitlines()]
    calls = flow_repo.calls()
    assert gate_envs and calls
    envs = [*gate_envs, *(call["env"] for call in calls)]
    assert all("PATH" in env for env in envs)  # both kinds of record really hold an environment
    held = [sorted(set(names) & set(env)) for env in envs]
    assert not any(held), held  # only the names: a failure never prints an environment
    records = {
        "gate environments": json.dumps(gate_envs), "agent calls": json.dumps(calls),
        "gh argv": json.dumps(test_switches.gh_calls(fake_checks)), "events": json.dumps(run.events.read()),
        "run files": test_switches.written_text(run.dir),
        "state files": test_switches.written_text(runs_root(flow_repo.root).parent),
        "config files": test_switches.written_text(user_config_file().parent),
    }
    assert [where for where, text in records.items() if sentinel in text] == []
