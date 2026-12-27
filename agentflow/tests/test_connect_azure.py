"""Connecting Azure DevOps in one step (connect-hosts H3, Task 2): check, store, save the user file, and undo what was
stored when the save fails. The server is `FakeAdo`, `az` is the fake one and `git ls-remote` is stubbed
(`test_connect_azure_checks.py` runs the real one)."""

from __future__ import annotations

import json
import logging
import os
import shutil
import socket
import ssl
import stat
import subprocess
import sys
import types
from dataclasses import dataclass, field, replace
from pathlib import Path

import fake_az
import pytest
import test_connect_azure_checks as checked
import yaml
from conftest import user_config_file
from test_host_connect import Saver

from agentflow import (ado_auth, config_edit, doctor, git_auth, host_connect, host_http, integrations_run,
                       integrations_view, pack, token_store)
from agentflow.config import Config
from agentflow.integrations import Connection, Hosts
from agentflow.tests.fake_ado import AZ_SENTINEL, SENTINEL, leaks

fake, base_cfg, _no_user_git_settings = checked.fake, checked.base_cfg, checked._no_user_git_settings

OLD = "oldPat0123456789abcdefghij"
PROJECTS = ("Alpha", "Beta")
CANT_KEEP = "The token stored now can't be kept safe. Remove the connection first."
OTHER_HOST = "Change origin of these repositories to that address, or remove that connection first."
AZ_LOGIN = "Run `az login` (add `--allow-no-subscriptions`"


@dataclass
class World:
    root: Path
    base: Config
    saver: Saver = field(default_factory=Saver)
    repos: list = field(default_factory=list)
    git: list = field(default_factory=list)  # (argv, checkout, environment) of each `git ls-remote`
    git_result: tuple[int, str] = (0, "")

    def checkout(self, name: str, url: str, hosts: Hosts, **merged) -> tuple[Path, Config]:
        repo = checked.clone(self.root, name, url)
        integrations_run._ORIGINS.clear()
        cfg = replace(self.base, hosts=hosts, merged={**self.base.merged, **merged})
        self.repos.append((name, repo, cfg))
        return repo, cfg

    def azure(self, project: str, name: str, org: str = "contoso") -> tuple[Path, Config]:
        return self.checkout(name, f"https://dev.azure.com/{org}/{project}/_git/{name}", Hosts("azure_repos", "github"))

    def connect(self, **over) -> tuple[int, dict]:
        """A request for `contoso` with the sentinel PAT in the file store; a None value leaves its key out."""
        data = {"base_sha256": config_edit.user_sha256(), "kind": "azure_devops", "hostname": "dev.azure.com",
                "organizations": ["contoso"], "sign_in": "token", "token": SENTINEL, "store": "file", **over}
        raw = json.dumps({key: value for key, value in data.items() if value is not None}).encode()
        return host_connect.connect(raw, self.saver.preview, self.saver.save, self.repos)


AZ = {"sign_in": "az_cli", "token": None, "store": None}
ENV = {"sign_in": "env", "env_name": "ADO_PAT", "token": None, "store": None}


@pytest.fixture
def world(fake, base_cfg, tmp_path, monkeypatch) -> World:
    found = World(tmp_path, base_cfg)
    real = doctor.run_bounded

    def serve(argv, cwd, env=None):
        if "ls-remote" not in argv:
            return real(argv, cwd, env)
        found.git.append((list(argv), cwd, dict(env or {})))
        return found.git_result

    monkeypatch.setattr(doctor, "run_bounded", serve)
    for org in ("contoso", "fabrikam"):
        fake.reply("GET", f"/{org}/_apis/connectionData", 200, {"authenticatedUser": {}})
    for project, repo in (("Alpha", "one"), ("Beta", "two")):
        checked.serve_project(fake, project, repo)
    integrations_run._ORIGINS.clear()
    yield found
    integrations_run._ORIGINS.clear()


@pytest.fixture
def az(monkeypatch, tmp_path) -> fake_az.FakeAz:
    return fake_az.install(monkeypatch, tmp_path / "azcfg")


def connection(org: str = "contoso", token: str = "file") -> Connection:
    return Connection(0, org, None, "https://dev.azure.com", token, "pat")


def stored() -> dict[str, str]:
    folder = pack.user_state_root() / "secrets"
    return {p.name: p.read_text(encoding="utf-8").strip() for p in folder.iterdir()} if folder.is_dir() else {}


def entry(url: str = "https://dev.azure.com/contoso", token: str = "file", **more) -> dict:
    return {"url": url, "token": token, **more}


def write_user(*entries: dict) -> None:
    block = {"enabled": True, "connections": list(entries)}
    user_config_file().write_text(yaml.safe_dump({"azure_devops": block}, sort_keys=False), encoding="utf-8")


def listed() -> list[dict]:
    return yaml.safe_load(user_config_file().read_text(encoding="utf-8"))["azure_devops"]["connections"]


def user_bytes() -> bytes | None:
    path = user_config_file()
    return path.read_bytes() if path.exists() else None


def rows(answer: dict) -> list[tuple[str, str, str, str | None]]:
    return [(row["organization"], row["name"], row["status"], row.get("action")) for row in answer["checks"]]


def failed(answer: dict) -> list[tuple[str, str, str, str | None]]:
    return [row for row in rows(answer) if row[2] != "ok"]


def events() -> list[dict]:
    return [{key: value for key, value in line.items() if key != "at"} for line in integrations_view.read_log()]


# --------------------------------------------------------------------------- from a fresh file


def test_a_fresh_file_reaches_a_usable_repository_by_token(world):
    repo, cfg = world.azure("Alpha", "one")

    status, answer = world.connect()

    assert status == 200 and answer["ok"] is True, answer
    assert (answer["connected"], answer["ready"]) == (["dev.azure.com/contoso"], ["one"])
    assert "git_auth: pat" in answer["diff"]
    assert yaml.safe_load(user_config_file().read_text(encoding="utf-8")) == {"azure_devops": {
        "connections": [{"url": "https://dev.azure.com/contoso", "token": "file", "git_auth": "pat"}],
        "enabled": True}}
    assert stored() == {"ado-contoso.token": SENTINEL}
    assert stat.S_IMODE(os.stat(ado_auth.token_file("contoso")).st_mode) == 0o600
    assert events() == [{"event": "ado_token_replaced", "org": "contoso", "scopes": ["Code", "Build"],
                         "probed": ["Code", "Build"]}]
    assert [row for row in doctor._ado_checks(cfg, repo) if row.status == "fail"] == []


def test_a_fresh_file_reaches_a_usable_repository_by_azure_cli(world, az):
    repo, cfg = world.azure("Alpha", "one")

    status, answer = world.connect(**AZ)

    assert status == 200 and answer["ok"] is True, answer
    assert answer["ready"] == ["one"]
    assert listed() == [{"url": "https://dev.azure.com/contoso", "token": "az_cli", "git_auth": "pat"}]
    assert stored() == {}
    assert events() == [{"event": "ado_connection_tested", "org": "contoso", "ok": True, "scopes": ["Code", "Build"],
                         "probed": ["Code", "Build"]}]
    assert [row for row in doctor._ado_checks(cfg, repo) if row.status == "fail"] == []


@pytest.mark.parametrize(("over", "source", "files"), [
    ({}, "file", {"ado-contoso.token": SENTINEL, "ado-fabrikam.token": SENTINEL}),
    (ENV, "env:ADO_PAT", {}),
    (AZ, "az_cli", {}),
])
def test_several_organizations_connect_at_once(world, az, monkeypatch, over, source, files):
    monkeypatch.setenv("ADO_PAT", SENTINEL)

    status, answer = world.connect(organizations=["contoso", "Fabrikam"], **over)

    assert status == 200 and answer["ok"] is True, answer
    assert answer["connected"] == ["dev.azure.com/contoso", "dev.azure.com/fabrikam"]
    assert listed() == [{"url": "https://dev.azure.com/contoso", "token": source, "git_auth": "pat"},
                        {"url": "https://dev.azure.com/Fabrikam", "token": source, "git_auth": "pat"}]
    assert stored() == files
    assert [line["org"] for line in events()] == ["contoso", "fabrikam"]


def test_a_token_that_covers_one_of_two_saves_neither(world, fake):
    fake._replies.clear()
    fake.reply("GET", "/contoso/_apis/connectionData", 200, {"authenticatedUser": {}})
    fake.reply("GET", "/fabrikam/_apis/connectionData", 401, {"message": "no"})

    status, answer = world.connect(organizations=["contoso", "fabrikam"])

    assert (status, answer["ok"]) == (200, False)
    assert rows(answer) == [("contoso", "ado token valid", "ok", None), ("contoso", "ado scopes", "ok", None),
                            ("fabrikam", "ado token valid", "fail", "drop_organization")]
    assert "Leave fabrikam out" in answer["checks"][-1]["fix"]
    assert user_bytes() is None and stored() == {} and world.saver.previews == []

    status, answer = world.connect(organizations=["contoso"])

    assert answer["ok"] is True and stored() == {"ado-contoso.token": SENTINEL}


def refuse_store_of(monkeypatch, org: str) -> None:
    real = ado_auth.store

    def store(conn: Connection, pat: str) -> None:
        if conn.org == org:
            raise ado_auth._error("refused_file", conn)
        real(conn, pat)

    monkeypatch.setattr(ado_auth, "store", store)


@pytest.mark.parametrize("earlier", [OLD, None])
def test_a_failed_second_store_undoes_the_first(world, monkeypatch, earlier):
    if earlier:
        ado_auth.store(connection(), earlier)
    refuse_store_of(monkeypatch, "fabrikam")

    status, answer = world.connect(organizations=["contoso", "fabrikam"])

    assert (status, answer["ok"]) == (200, False)
    assert failed(answer) == [("fabrikam", "ado token store", "fail", None)]
    assert "error" not in answer
    assert stored() == ({"ado-contoso.token": earlier} if earlier else {})
    assert user_bytes() is None and world.saver.saves == []


def test_a_refused_keychain_offers_the_file(world, monkeypatch):
    monkeypatch.setattr(token_store, "keychain_tool", lambda platform=None: "secret-tool")

    def refuse(*args):
        raise ado_auth._error("tool_failed", connection(token="keychain"))

    monkeypatch.setattr(token_store, "read_keychain", refuse)

    status, answer = world.connect(store="keychain")

    assert (status, answer["ok"]) == (200, False)
    assert failed(answer) == [("contoso", "ado token store", "fail", "use_file")]
    assert user_bytes() is None


# --------------------------------------------------------------------------- nothing half saved


def closed_port() -> str:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return f"http://127.0.0.1:{sock.getsockname()[1]}/"


def bad_certificate(monkeypatch) -> None:
    def fails(request, timeout):
        raise ssl.SSLCertVerificationError(1, "certificate verify failed")

    monkeypatch.setattr(host_http, "_opener", lambda direct: types.SimpleNamespace(open=fails))


def no_az(monkeypatch) -> None:
    real = shutil.which
    monkeypatch.setattr(ado_auth.shutil, "which", lambda name, *a, **k: None if name == "az" else real(name, *a, **k))


def replying(method: str, path: str, status: int, body: object = None, headers=None):
    def arrange(world, fake, az, monkeypatch) -> None:
        fake._replies.pop((method, path), None)
        fake.reply(method, path, status, body or {"message": "no"}, headers)

    return arrange


VALID = "/contoso/_apis/connectionData"
CODE = "/contoso/Alpha/_apis/git/repositories/one"
BUILD = "/contoso/Alpha/_apis/build/builds"

FAILURES = {
    "policy": (replying("GET", VALID, 403, {"message": "Restrict creation of global PATs"}), {},
               ("ado token valid", "use_az_cli"), "Use the Azure CLI sign-in"),
    "policy_az": (replying("GET", VALID, 403, {"message": "Restrict creation of global PATs"}), AZ,
                  ("ado token valid", None), "administrator which sign-in"),
    "expired": (replying("GET", VALID, 401), {}, ("ado token valid", "open_token_page"), "Make a new one"),
    "expired_az": (replying("GET", VALID, 401), AZ, ("ado token valid", None), "az login --tenant"),
    "sign_in_page": (replying("GET", VALID, 302, headers={"Location": "https://login.example.test/"}), {},
                     ("ado token valid", "open_token_page"), "Make a new one"),
    "no_organization": (replying("GET", VALID, 404), {}, ("ado token valid", None), "no organization contoso"),
    "server": (replying("GET", VALID, 500), {}, ("ado token valid", None), "VPN and proxy"),
    "certificate": (lambda world, fake, az, monkeypatch: bad_certificate(monkeypatch), {},
                    ("ado token valid", None), "CA certificate"),
    "scope": (replying("GET", CODE, 401), {}, ("ado scopes", "open_token_page"), "Your token is still"),
    "may_not_use": (replying("GET", BUILD, 401), AZ, ("ado scopes", None), "access to Alpha"),
    "no_project": (replying("GET", CODE, 404), {}, ("ado scopes", None), "can't see Alpha"),
    "scope_server": (replying("GET", BUILD, 500), {}, ("ado scopes", None), "VPN and proxy"),
    "git": (lambda world, fake, az, monkeypatch: setattr(world, "git_result", (128, "fatal: no")), {},
            ("ado git auth", None), "accepted the token but git did not"),
    "git_az": (lambda world, fake, az, monkeypatch: setattr(world, "git_result", (128, "fatal: no")), AZ,
               ("ado git auth", None), "accepted your sign-in but git did not"),
    "az_missing": (lambda world, fake, az, monkeypatch: no_az(monkeypatch), AZ, ("ado az", None), "Azure CLI"),
    "az_signed_out": (lambda world, fake, az, monkeypatch: az.script([], show_exit=1), AZ, ("ado az", None), AZ_LOGIN),
    "az_no_token": (lambda world, fake, az, monkeypatch: az.script([{"exit": 1}]), AZ, ("ado token", None), AZ_LOGIN),
    "unset_variable": (lambda world, fake, az, monkeypatch: monkeypatch.delenv("ADO_PAT", raising=False), ENV,
                       ("ado token", None), "ADO_PAT"),
}


@pytest.mark.parametrize("failure", sorted(FAILURES))
def test_each_failing_check_saves_nothing(world, fake, az, monkeypatch, failure):
    arrange, over, (name, action), fix = FAILURES[failure]
    world.azure("Alpha", "one")
    user_config_file().write_text("# mine\ndashboard:\n  port: 9000\n", encoding="utf-8")
    before = user_bytes()
    arrange(world, fake, az, monkeypatch)

    status, answer = world.connect(**over)

    assert (status, answer["ok"]) == (200, False), answer
    assert {(row[1], row[3]) for row in failed(answer)} == {(name, action)}
    assert all(fix in row["fix"] for row in answer["checks"] if row["status"] != "ok"), answer
    assert user_bytes() == before and stored() == {}
    assert world.saver.previews == [] and world.saver.saves == [] and events() == []


def test_an_unreachable_host_saves_nothing(world, monkeypatch):
    monkeypatch.setenv("AGENTFLOW_ADO_BASE", closed_port())

    status, answer = world.connect()

    assert (status, answer["ok"]) == (200, False)
    assert rows(answer) == [("contoso", "ado token valid", "warn", None)]  # a warning stops it too
    assert answer["checks"][0]["fix"] == checked.NETWORK
    assert user_bytes() is None and stored() == {} and world.saver.previews == []


def test_connect_again_after_az_login_asks_for_a_new_token(world, fake, az):
    reply = {"accessToken": AZ_SENTINEL, "tokenType": "Bearer", "expires_on": int(az.now) + 3600}
    az.script([{"reply": {**reply, "accessToken": "other.tenant.token"}}, {"reply": reply}])
    fake.require_auth(f"Bearer {AZ_SENTINEL}")

    assert world.connect(**AZ)[1]["ok"] is False
    assert world.connect(**AZ)[1]["ok"] is True


# --------------------------------------------------------------------------- the stored token


@pytest.mark.parametrize("answered", [(409, {"error": "the file changed"}), (400, {"error": "no"})])
def test_a_failed_save_puts_the_shared_token_back(world, answered):
    ado_auth.store(connection(), OLD)
    write_user(entry("https://dev.azure.com/contoso/Beta"))
    before = user_bytes()
    world.saver.save_answer = answered

    status, answer = world.connect()

    assert (status, answer) == answered
    assert len(world.saver.saves) == 1
    assert stored() == {"ado-contoso.token": OLD} and user_bytes() == before and events() == []


def test_an_undo_that_fails_names_the_connection(world, monkeypatch):
    world.saver.save_answer = (409, {"error": "the file changed"})

    def forget(conn, remaining):
        raise ado_auth._error("refused_file", conn)

    monkeypatch.setattr(ado_auth, "forget", forget)

    status, answer = world.connect()

    assert status == 409
    assert "the new token for dev.azure.com/contoso could not be removed: " in answer["error"]


def test_a_shared_token_is_checked_for_every_connection(world, fake):
    world.azure("Alpha", "one")
    world.azure("Beta", "two")
    ado_auth.store(connection(), OLD)
    write_user(entry("https://dev.azure.com/contoso/Beta"))
    fake._replies.pop(("GET", "/contoso/Beta/_apis/build/builds"))
    fake.reply("GET", "/contoso/Beta/_apis/build/builds", 401, {"message": "no"})

    status, answer = world.connect(project="Alpha")

    assert (status, answer["ok"]) == (200, False)
    assert [row["detail"] for row in answer["checks"] if row["status"] != "ok"] == ["missing the Build scope"]
    assert stored() == {"ado-contoso.token": OLD} and len(listed()) == 1


def test_a_connection_with_its_own_token_is_not_checked(world, fake, monkeypatch):
    world.azure("Alpha", "one")
    world.azure("Beta", "two")
    write_user(entry("https://dev.azure.com/contoso/Beta", "env:BETA_PAT"))

    status, answer = world.connect(project="Alpha")

    assert answer["ok"] is True and answer["ready"] == ["one"], answer
    assert not [r for r in fake.requests if "/Beta/" in r["path"]]


@pytest.mark.parametrize("earlier", ["short1234", "not a token at all, this one"])
def test_an_earlier_token_that_cannot_be_put_back_is_refused_first(world, earlier):
    ado_auth.store(connection(), OLD)
    ado_auth.token_file("contoso").write_text(earlier + "\n", encoding="utf-8")

    status, answer = world.connect()

    assert (status, answer["ok"]) == (200, False)
    assert failed(answer) == [("contoso", "ado token store", "fail", None)]
    if earlier == "short1234":
        assert answer["checks"][-1]["detail"] == CANT_KEEP
    assert stored() == {"ado-contoso.token": earlier} and user_bytes() is None and world.saver.saves == []


# --------------------------------------------------------------------------- what is written


def test_boards_on_github_connects_its_project(world, fake):
    repo, cfg = world.checkout("app", "https://github.com/acme/app.git", Hosts("github", "azure_boards"),
                               azure_boards={"project": "My Boards"})
    fake.reply("POST", "/contoso/My%20Boards/_apis/wit/wiql", 200, {"workItems": []})

    status, answer = world.connect(project="My Boards")

    assert (status, answer["ok"]) == (200, True), answer
    assert answer["ready"] == ["app"]
    assert listed() == [{"url": "https://dev.azure.com/contoso/My%20Boards", "token": "file", "git_auth": "pat"}]
    assert integrations_run.connection_for(repo, cfg).project == "My Boards"


def test_a_visualstudio_origin_keeps_its_host(world, monkeypatch):
    # without the test seam's scope, so the header's key is the one a real git would get
    monkeypatch.setattr(git_auth, "azure_header", lambda conn, token, url: ado_auth.git_env(conn, token))
    world.checkout("one", "https://contoso.visualstudio.com/Alpha/_git/one", Hosts("azure_repos", "github"))

    status, answer = world.connect(hostname="Contoso.visualstudio.com")

    assert answer["ok"] is True, answer
    assert answer["connected"] == ["contoso.visualstudio.com/contoso"]
    assert listed() == [{"url": "https://contoso.visualstudio.com", "token": "file", "git_auth": "pat"}]
    ((_, _, env),) = world.git
    assert "http.https://contoso.visualstudio.com/.extraheader" in env.values()


@pytest.mark.parametrize(("git_auth_choice", "ready"), [(None, ["new"]), ("credential_manager", ["new", "old"])])
def test_ready_leaves_out_an_https_origin_on_the_other_host(world, fake, git_auth_choice, ready):
    fake.reply("GET", "/contoso/Alpha/_apis/git/repositories/old", 200, {"name": "old"})
    fake.reply("GET", "/contoso/Alpha/_apis/git/repositories/new", 200, {"name": "new"})
    world.checkout("old", "https://contoso.visualstudio.com/Alpha/_git/old", Hosts("azure_repos", "github"))
    world.azure("Alpha", "new")

    status, answer = world.connect(git_auth=git_auth_choice)

    assert (status, answer["ok"]) == (200, True), answer
    assert answer["ready"] == ready  # git's header for dev.azure.com never reaches visualstudio.com


@pytest.mark.parametrize(("held", "hostname", "name"), [
    ("https://dev.azure.com/contoso", "contoso.visualstudio.com", "dev.azure.com"),
    ("https://contoso.visualstudio.com", "dev.azure.com", "contoso.visualstudio.com"),
])
def test_the_other_hostname_is_refused(world, fake, held, hostname, name):
    write_user(entry(held))
    before = user_bytes()

    status, answer = world.connect(hostname=hostname)

    assert (status, answer["ok"]) == (200, False)
    assert answer["checks"] == [{"organization": "contoso", "name": "ado connection", "status": "fail",
                                 "detail": f"contoso is already connected as {name}", "fix": OTHER_HOST}]
    assert fake.requests == [] and user_bytes() == before and stored() == {}


def test_moving_to_azure_cli_forgets_the_old_token(world, az):
    ado_auth.store(connection(), OLD)
    write_user(entry())

    assert world.connect(**AZ)[1]["ok"] is True

    assert stored() == {} and [e["token"] for e in listed()] == ["az_cli"]


def test_moving_keeps_a_token_another_connection_reads(world, az):
    ado_auth.store(connection(), OLD)
    write_user(entry(), entry("https://dev.azure.com/contoso/Beta"))

    assert world.connect(**AZ)[1]["ok"] is True

    assert stored() == {"ado-contoso.token": OLD}


def test_other_connections_and_comments_are_kept(world):
    user_config_file().write_text(
        "# mine\nazure_devops:\n  enabled: false  # off for now\n  connections:\n"
        "  - url: https://dev.azure.com/other\n    token: env:OTHER\n"
        "  - url: https://dev.azure.com/Contoso/\n    token: env:OLD_PAT\nworkspace:\n  depth: 2  # theirs\n",
        encoding="utf-8")

    status, answer = world.connect(git_auth="credential_manager")

    assert answer["ok"] is True, answer
    text = user_config_file().read_text(encoding="utf-8")
    assert "# mine\n" in text and "depth: 2  # theirs\n" in text
    assert listed() == [{"url": "https://dev.azure.com/other", "token": "env:OTHER"},
                        {"url": "https://dev.azure.com/Contoso/", "token": "file", "git_auth": "credential_manager"}]


def test_env_stores_nothing(world, monkeypatch):
    monkeypatch.setenv("ADO_PAT", SENTINEL)

    status, answer = world.connect(**ENV)

    assert answer["ok"] is True, answer
    assert listed() == [{"url": "https://dev.azure.com/contoso", "token": "env:ADO_PAT", "git_auth": "pat"}]
    assert stored() == {}
    assert [line["event"] for line in events()] == ["ado_connection_tested"]


# --------------------------------------------------------------------------- the request

PAIR = "that is not an Azure DevOps hostname, organization and project"
SEVERAL = "several organizations go with dev.azure.com and no project"
SIGN_IN = "sign_in must be token, env or az_cli"
AZ_MIXED = "az_cli takes no token, env_name or store"
MIXED = "token and store go with sign_in token; env_name goes with sign_in env"
PAT = "token must be 20 to 256 letters and digits"
TWO = ["contoso", "fabrikam"]
VS = "contoso.visualstudio.com"


@pytest.mark.parametrize(("over", "error"), [
    ({"hostname": "example.com"}, PAIR),
    ({"hostname": "dev.azure.com:443"}, PAIR),
    ({"hostname": "other.visualstudio.com"}, PAIR),
    ({"hostname": "\u212a.visualstudio.com", "organizations": ["k"]}, PAIR),
    ({"organizations": ["contoso/Alpha"]}, PAIR),
    ({"organizations": ["contoso/"]}, PAIR),
    ({"organizations": ["not an org"]}, PAIR),
    ({"project": ""}, PAIR),
    ({"project": "a/b"}, PAIR),
    ({"project": ".."}, PAIR),
    ({"project": "\ud800"}, PAIR),
    ({"project": 7}, "project has the wrong type"),
    ({"organizations": TWO, "project": "Alpha"}, SEVERAL),
    ({"organizations": TWO, "hostname": VS}, SEVERAL),
    ({"sign_in": "gh"}, SIGN_IN),
    ({**AZ, "token": SENTINEL}, AZ_MIXED),
    ({**AZ, "env_name": "ADO_PAT"}, AZ_MIXED),
    ({**AZ, "store": "file"}, AZ_MIXED),
    ({**ENV, "store": "file"}, MIXED),
    ({"env_name": "ADO_PAT"}, MIXED),
    ({"token": None}, "token is required"),
    ({**ENV, "env_name": None}, "env_name is required"),
    ({"token": "short"}, PAT),
    ({"token": "has-a-dash-0123456789abcdef"}, PAT),
    ({"store": "env:ADO_PAT"}, "store must be keychain or file"),
    ({"git_auth": "token"}, "git_auth must be pat or credential_manager"),
    ({**ENV, "env_name": "my-pat"}, "env_name must be a variable name: capitals, digits and _"),
    ({"kind": "gitlab"}, "this version connects GitHub Enterprise and Azure DevOps only"),
    ({"kind": "github_enterprise", "hostname": "github.contoso.com", "project": "Alpha"},
     "project is for Azure DevOps only"),
])
def test_bad_requests(world, fake, over, error):
    assert world.connect(**over) == (400, {"error": error})
    assert fake.requests == [] and stored() == {} and world.saver.previews == []


def test_the_default_store_is_the_keychain_where_there_is_one(world, monkeypatch):
    monkeypatch.setattr(token_store, "keychain_tool", lambda platform=None: "secret-tool")
    held: dict[str, str] = {}
    monkeypatch.setattr(ado_auth, "token", lambda conn: held[conn.org] if conn.org in held else _missing(conn))
    monkeypatch.setattr(ado_auth, "store", lambda conn, pat: held.update({conn.org: pat}))

    assert world.connect(store=None)[1]["ok"] is True

    assert listed()[0]["token"] == "keychain" and held == {"contoso": SENTINEL}


def _missing(conn: Connection) -> str:
    raise ado_auth._error("missing", conn)


LOADED = """
import json, sys
sys.path.insert(0, sys.argv[1])
from agentflow import host_connect
AZURE = ("ado_auth", "ado_http", "connect_azure", "doctor_azure")
def ask(**body):
    raw = json.dumps({"base_sha256": "0", "organizations": ["contoso"], "sign_in": "gh", **body}).encode()
    status, _ = host_connect.connect(raw, None, None, [])
    return status, sorted(name for name in AZURE if f"agentflow.{name}" in sys.modules)
print(json.dumps([ask(kind="github_enterprise", hostname="github.contoso.com"),
                  ask(kind="azure_devops", hostname="dev.azure.com")]))
"""


def test_azure_modules_load_only_on_an_azure_request(tmp_path):
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-I", "-c", LOADED, str(root)], cwd=tmp_path, capture_output=True,
                          text=True, timeout=120, env=dict(os.environ))

    assert done.returncode == 0, done.stderr
    assert json.loads(done.stdout) == [[400, []], [400, ["ado_auth", "ado_http", "connect_azure", "doctor_azure"]]]


@pytest.mark.parametrize("outcome", ["token", "az", "env", "valid", "az_valid", "scope", "git", "store", "conflict",
                                     "undo", "unreachable"])
def test_the_token_is_nowhere(world, fake, az, monkeypatch, caplog, outcome):
    caplog.set_level(logging.DEBUG)
    world.azure("Alpha", "one")
    monkeypatch.setenv("ADO_PAT", SENTINEL)
    ado_auth.store(connection(), OLD)
    over = {"az": AZ, "az_valid": AZ, "env": ENV}.get(outcome, {})
    if outcome in ("valid", "az_valid"):
        replying("GET", VALID, 401, {"message": f"no {SENTINEL} {AZ_SENTINEL}"})(world, fake, az, monkeypatch)
    if outcome == "scope":
        replying("GET", CODE, 401, {"message": f"no {SENTINEL}"})(world, fake, az, monkeypatch)
    if outcome == "git":
        world.git_result = (128, f"fatal: refused {SENTINEL}")
    if outcome == "store":
        refuse_store_of(monkeypatch, "contoso")
    if outcome in ("conflict", "undo"):
        world.saver.save_answer = (409, {"error": "the file changed"})
    if outcome == "undo":
        def forget_or_store(conn, pat):
            if pat == OLD:
                raise ado_auth._error("refused_file", conn)

        monkeypatch.setattr(ado_auth, "store", forget_or_store)
    if outcome == "unreachable":
        monkeypatch.setenv("AGENTFLOW_ADO_BASE", closed_port())

    status, answer = world.connect(**over)

    assert status in (200, 409)
    said = [answer, caplog.text, (user_bytes() or b"").decode(), integrations_view.read_log(), world.saver.previews,
            [argv for argv, _, _ in world.git], az.calls()]
    assert not leaks(*said)
    assert OLD not in json.dumps(said)
