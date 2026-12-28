"""Connecting GitHub Enterprise in one step (connect-hosts H2, C3): check with the pasted token, store it, save the user
file, and undo what was stored when the save fails. `gh` is the fake one, the keychain a fake tool, and the git row is
stubbed (`test_connect_checks.py` runs the real one)."""

from __future__ import annotations

import json
import logging
import os
import stat
import subprocess
import sys
from dataclasses import dataclass, field, replace
from pathlib import Path

import pytest
import test_dashboard_ghe
import yaml
from conftest import user_config_file

from agentflow import (config_edit, doctor, doctor_ghe, ghe_auth, git_network, host_connect, integrations_run,
                       integrations_view, pack, platform_compat, token_store)
from agentflow.config import Config, load_config
from agentflow.doctor import Check
from agentflow.integrations import GheConnection

ghe_gh = test_dashboard_ghe.ghe_gh  # the fake `gh` first on PATH, a classic `repo` token, its argv and env logs

HOST = "github.contoso.com"
SENTINEL = "GHE-SENTINEL-TOKEN-9f3a7c"
OLD = "old-token-0001"
NEW_TOKEN = f"Make a new token on {HOST} and paste it here."


class Saver:
    """`preview` and `save` as the dashboard's user save answers them, recording each call."""

    def __init__(self) -> None:
        self.previews: list[list] = []
        self.saves: list[list] = []
        self.before_save = None
        self.preview_answer: tuple[int, dict] | None = None
        self.save_answer: tuple[int, dict] | None = None

    def _answer(self, base: str, changes: list, write: bool) -> tuple[int, dict]:
        try:
            proposal = config_edit.propose_user(base, changes)
            if not write:
                return 200, proposal.as_dict()
            if proposal.errors:
                return 400, {"error": "the change does not validate"}
            digest = config_edit.save_user(proposal)
        except config_edit.Conflict as exc:
            return 409, {"error": str(exc)}
        except config_edit.EditError as exc:
            return 400, {"error": str(exc)}
        return 200, {"ok": True, "sha256": digest}

    def preview(self, base: str, changes: list) -> tuple[int, dict]:
        self.previews.append(changes)
        return self.preview_answer or self._answer(base, changes, False)

    def save(self, base: str, changes: list) -> tuple[int, dict]:
        self.saves.append(changes)
        if self.before_save:
            self.before_save()
        return self.save_answer or self._answer(base, changes, True)


@dataclass
class World:
    root: Path
    cfg_path: Path
    cfg: Config
    saver: Saver = field(default_factory=Saver)
    repos: list = field(default_factory=list)
    git_calls: list = field(default_factory=list)
    git_result: Check = Check("ghe git auth", "ok", "git reads origin")

    def checkout(self, name: str, url: str, *, workflows: bool = False, cfg: Config | None = None) -> Path:
        path = self.root / name
        path.mkdir(exist_ok=True)
        run = ["git", "-c", "user.name=T", "-c", "user.email=t@example.com"]
        subprocess.run([*run, "init", "-q", "-b", "main"], cwd=path, check=True, capture_output=True)
        if workflows:
            (path / ".github" / "workflows").mkdir(parents=True)
            (path / ".github" / "workflows" / "ci.yml").write_text("on: push\n", encoding="utf-8")
            subprocess.run([*run, "add", ".github"], cwd=path, check=True, capture_output=True)
            subprocess.run([*run, "commit", "-q", "-m", "ci"], cwd=path, check=True, capture_output=True)
        subprocess.run([*run, "remote", "add", "origin", url], cwd=path, check=True, capture_output=True)
        integrations_run._ORIGINS.clear()  # loading the config has already asked the root checkout for its origin
        self.repos.append((name, path, cfg or self.cfg))
        return path

    def connect(self, **over) -> tuple[int, dict]:
        """A request for `fabrikam` with the sentinel token in the file store; a None value leaves its key out."""
        data = {"base_sha256": config_edit.user_sha256(), "kind": "github_enterprise", "hostname": HOST,
                "organizations": ["fabrikam"], "sign_in": "token", "token": SENTINEL, "store": "file", **over}
        raw = json.dumps({key: value for key, value in data.items() if value is not None}).encode()
        return host_connect.connect(raw, self.saver.preview, self.saver.save, self.repos)


def patch_pack(data: dict) -> None:
    data["agents"] = {"claude": {**data["agents"]["claude"], "enabled": True, "command": ["claude"]}}
    data["gates"] = {"build": {"run": "true"}}
    data["gate_sets"] = {"verify": ["build"], "build": ["build"]}


@pytest.fixture
def world(ghe_gh, tmp_path, tmp_cfg, monkeypatch) -> World:
    integrations_run._ORIGINS.clear()
    path = tmp_cfg(patch_pack)
    found = World(tmp_path, path, load_config(path))

    def git_row(repo: Path, conn: GheConnection, token: str) -> Check:
        found.git_calls.append((repo, conn.organization, conn.git_auth, token))
        return found.git_result

    monkeypatch.setattr(doctor_ghe, "connect_git_row", git_row)
    yield found
    integrations_run._ORIGINS.clear()


@pytest.fixture
def keychain(tmp_path, monkeypatch):
    """A fake macOS `security`: it logs each call, finds no item, and stores or deletes with the status asked for."""
    log = tmp_path / "keychain.log"
    bins = tmp_path / "keychain-bin"
    bins.mkdir()
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{os.environ['PATH']}")

    def install(status: int = 0) -> Path:
        tool = bins / "security"
        tool.write_text(f"#!{sys.executable}\nimport json, sys\n"
                        f"with open({str(log)!r}, 'a') as handle:\n"
                        "    handle.write(json.dumps(sys.argv[1:]) + '\\n')\n"
                        f"sys.exit(44 if sys.argv[1] == 'find-generic-password' else {status})\n", encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        return log

    return install


def token_path(org: str = "fabrikam") -> Path:
    return pack.user_state_root() / "secrets" / f"ghe-{HOST}-{org}.token"


def stored_files() -> list[str]:
    folder = pack.user_state_root() / "secrets"
    return sorted(p.name for p in folder.iterdir()) if folder.is_dir() else []


def put_token(value: str, org: str = "fabrikam") -> None:
    ghe_auth.store(GheConnection(0, HOST, org, "file", "token"), value)


def write_user(*entries: dict, enabled: bool = True) -> None:
    block = {"enabled": enabled, "connections": list(entries)}
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": block}, sort_keys=False), encoding="utf-8")


def entry(org: str = "fabrikam", token: str = "file", **more) -> dict:
    return {"hostname": HOST, "organization": org, "token": token, **more}


def listed() -> list[dict]:
    return yaml.safe_load(user_config_file().read_text(encoding="utf-8"))["github_enterprise"]["connections"]


def user_bytes() -> bytes | None:
    path = user_config_file()
    return path.read_bytes() if path.exists() else None


def gh_calls(world: World) -> list[str]:
    path = world.root / "gh.log"
    return [json.loads(line)[-1] for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def events() -> list[tuple[str, str]]:
    return [(line["event"], line["org"]) for line in integrations_view.read_log()]


def named(answer: dict) -> list[tuple[str, str, str]]:
    return [(row["organization"], row["name"], row["status"]) for row in answer["checks"]]


def test_a_fresh_file_reaches_a_usable_repository(world, monkeypatch):
    monkeypatch.setattr(token_store, "keychain_tool", lambda platform=None: None)  # so the default store is the file
    world.checkout("web", f"https://{HOST}/litware/web.git")
    world.checkout(".", f"https://{HOST}/fabrikam/app.git")
    world.repos[-1] = ("app", world.root, world.cfg)  # the checkout that holds the pack

    status, answer = world.connect(organizations=["Fabrikam", "litware"], store=None)

    assert status == 200, answer
    assert answer["ok"] is True
    assert answer["connected"] == [f"{HOST}/fabrikam", f"{HOST}/litware"]
    assert answer["ready"] == ["app", "web"]
    assert "+github_enterprise:" in answer["diff"]
    assert user_config_file().read_text(encoding="utf-8") == (  # as the user file editor writes a new block
        "github_enterprise: {connections: ["
        f"{{hostname: {HOST}, organization: fabrikam, token: file}}, "
        f"{{hostname: {HOST}, organization: litware, token: file}}], enabled: true}}\n")
    for org in ("fabrikam", "litware"):
        assert token_path(org).read_text(encoding="utf-8") == SENTINEL + "\n"
        assert stat.S_IMODE(token_path(org).stat().st_mode) == 0o600
    cfg = load_config(world.cfg_path)
    assert cfg.hosts.forge == "github_enterprise"
    assert integrations_run.parked(cfg, world.root) is None
    assert events() == [("ghe_connection_tested", "fabrikam"), ("ghe_connection_tested", "litware"),
                        ("ghe_token_replaced", "fabrikam"), ("ghe_token_replaced", "litware")]
    assert gh_calls(world).count("/user") == 3  # one validity check, then the scopes of each organization


def test_doctor_passes_for_the_repository_connect_checked(world, monkeypatch):
    world.checkout(".", f"https://{HOST}/fabrikam/app.git")
    world.repos[-1] = ("app", world.root, world.cfg)  # the checkout that holds the pack
    sent: list[bool] = []
    monkeypatch.setattr(doctor_ghe, "_ls_remote",  # no real host: record only whether git got a token header
                        lambda repo, env: sent.append(git_network.carries_header(env)) or (0, ""))

    status, answer = world.connect()
    rows = doctor._ghe_checks(load_config(world.cfg_path), world.root, integrations_run.switches())

    assert (status, answer["ok"]) == (200, True), answer
    found = {row.name: row.status for row in rows}
    for name in ("ghe connection", "ghe token", "ghe token valid", "ghe organization", "ghe scopes", "ghe git auth"):
        assert found[name] == "ok", rows
    assert sent == [True]  # doctor's git row used the stored token


def test_the_keychain_is_the_default_where_there_is_one(world, keychain):
    log = keychain()

    status, answer = world.connect(store=None)

    assert (status, answer["ok"]) == (200, True), answer
    assert listed() == [entry(token="keychain")]
    assert ["-i"] in [json.loads(line) for line in log.read_text(encoding="utf-8").splitlines()]
    assert stored_files() == []


@pytest.mark.parametrize("env, git, failed, action", [
    ({"FAKE_GH_GHE_FAIL": "/user"}, None, "ghe token valid", "open_token_page"),
    ({"FAKE_GH_GHE_FAIL": "orgs/fabrikam users/fabrikam"}, None, "ghe organization", "open_token_page"),
    ({"FAKE_GH_SCOPES": "read:org"}, None, "ghe scopes", "open_token_page"),
    ({"FAKE_GH_SCOPES": None, "FAKE_GH_GHE_FAIL": "repos/fabrikam/app"}, None, "ghe scopes", "open_token_page"),
    ({}, Check("ghe git auth", "fail", "git could not read origin: exit 128"), "ghe git auth", None),
])
def test_each_failing_check_saves_nothing(world, keychain, monkeypatch, env, git, failed, action):
    log = keychain()
    for name, value in env.items():
        if value is None:
            monkeypatch.delenv(name)
        else:
            monkeypatch.setenv(name, value)
    world.checkout("app", f"https://{HOST}/fabrikam/app.git")
    world.git_result = git or world.git_result
    write_user(entry("other", "env:OTHER"))
    before = user_bytes()

    status, answer = world.connect(store=None)

    assert (status, answer["ok"]) == (200, False), answer
    assert [(row["name"], row.get("action")) for row in answer["checks"] if row["status"] == "fail"] == [(failed, action)]
    assert user_bytes() == before
    assert stored_files() == [] and not log.exists()
    assert world.saver.previews == [] and world.saver.saves == []
    assert events() == []


def test_a_failed_row_carries_connects_own_fix(world, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "/user")

    _, answer = world.connect()

    assert answer["checks"] == [{
        "organization": "", "name": "ghe token valid", "status": "fail",
        "detail": "the host refused the token (expired, revoked or made for another host)", "fix": NEW_TOKEN,
        "action": "open_token_page"}]


def test_every_organization_is_checked_before_answering(world, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "orgs/fabrikam users/fabrikam orgs/litware users/litware")

    _, answer = world.connect(organizations=["fabrikam", "litware"])

    assert named(answer) == [
        ("", "ghe token valid", "ok"), ("", "ghe version", "ok"),
        ("fabrikam", "ghe organization", "fail"), ("fabrikam", "ghe scopes", "ok"),
        ("fabrikam", "ghe git auth", "warn"),
        ("litware", "ghe organization", "fail"), ("litware", "ghe scopes", "ok"), ("litware", "ghe git auth", "warn")]


def test_a_refused_token_stops_after_one_call(world, monkeypatch):
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "/user")

    world.connect(organizations=["fabrikam", "litware"])

    assert gh_calls(world) == ["/user"]


@pytest.mark.parametrize("answered, expected", [
    ((409, {"error": "your user config changed"}), (409, {"error": "your user config changed"})),
    ((200, {"issues": [{"level": "warning", "path": "a", "message": "first"},
                       {"level": "error", "path": "b", "message": "that does not validate"}]}),
     (400, {"error": "that does not validate"})),
])
def test_a_refused_preview_stores_nothing(world, answered, expected):
    world.saver.preview_answer = answered

    assert world.connect() == expected
    assert stored_files() == [] and world.saver.saves == []


def change_the_file() -> None:
    text = user_bytes() or b""
    user_config_file().write_bytes(text + b"# edited meanwhile\n")


def test_a_changed_file_puts_the_earlier_token_back(world):
    write_user(entry())
    put_token(OLD)
    world.saver.before_save = change_the_file
    before = user_bytes()

    status, answer = world.connect()

    assert status == 409, answer
    assert token_path().read_text(encoding="utf-8") == OLD + "\n"
    assert user_bytes() == before + b"# edited meanwhile\n"
    assert ghe_auth.token(GheConnection(0, HOST, "fabrikam", "file", "token")) == OLD
    assert ("ghe_token_replaced", "fabrikam") not in events()


def test_a_changed_file_leaves_no_new_token(world):
    world.saver.before_save = change_the_file

    status, answer = world.connect()

    assert status == 409 and "could not be removed" not in answer["error"]
    assert stored_files() == []


def test_a_save_that_raises_leaves_no_new_token(world):
    def fail() -> None:
        raise OSError("disk full")

    world.saver.before_save = fail

    with pytest.raises(OSError, match="disk full"):
        world.connect()

    assert stored_files() == []


def refuse_store_of(monkeypatch, organization: str, kind: str = "refused_file") -> None:
    real = ghe_auth.store

    def store(conn: GheConnection, pat: str) -> None:
        if conn.organization == organization:
            raise ghe_auth._error(kind, conn)
        real(conn, pat)

    monkeypatch.setattr(ghe_auth, "store", store)


def test_a_second_store_that_fails_undoes_the_first(world, monkeypatch):
    put_token(OLD)
    refuse_store_of(monkeypatch, "litware")

    status, answer = world.connect(organizations=["fabrikam", "litware"])

    assert (status, answer["ok"]) == (200, False), answer
    assert named(answer)[-1] == ("litware", "ghe token store", "fail")
    assert "action" not in answer["checks"][-1]  # a refused file has no other place to offer
    assert stored_files() == [token_path().name]
    assert token_path().read_text(encoding="utf-8") == OLD + "\n"
    assert world.saver.saves == [] and user_bytes() is None


@pytest.mark.parametrize("earlier", [OLD, None])
def test_a_store_that_fails_after_writing_is_undone(world, monkeypatch, earlier):
    if earlier:
        put_token(earlier)
    real = platform_compat.make_owner_only
    refused: list[Path] = []

    def make_owner_only(path: Path, *, directory: bool) -> None:
        if not directory and not refused:  # once: the token is in the file, its protection fails
            refused.append(path)
            raise OSError("access denied")
        real(path, directory=directory)

    monkeypatch.setattr(platform_compat, "make_owner_only", make_owner_only)

    status, answer = world.connect()

    assert (status, answer["ok"]) == (200, False), answer
    assert named(answer)[-1] == ("fabrikam", "ghe token store", "fail") and "error" not in answer
    assert refused == [token_path()]
    if earlier:
        assert token_path().read_text(encoding="utf-8") == earlier + "\n"
    else:
        assert stored_files() == []
    assert world.saver.saves == [] and user_bytes() is None


def test_an_earlier_token_that_cannot_be_read_is_not_overwritten(world):
    put_token(OLD)
    token_path().chmod(0o644)

    status, answer = world.connect()

    assert (status, answer["ok"]) == (200, False), answer
    assert named(answer)[-1] == ("fabrikam", "ghe token store", "fail")
    assert token_path().read_text(encoding="utf-8") == OLD + "\n"
    assert world.saver.saves == []


def test_an_undo_that_fails_says_so(world, monkeypatch):
    def forget(conn, remaining):
        raise ghe_auth._error("refused_file", conn)

    monkeypatch.setattr(ghe_auth, "forget", forget)
    world.saver.save_answer = (409, {"error": "your user config changed"})

    status, answer = world.connect()

    fix = ghe_auth._error("refused_file", GheConnection(0, HOST, "fabrikam", "file", "token")).fix
    assert (status, answer) == (409, {
        "error": f"your user config changed; the new token for {HOST}/fabrikam could not be removed: {fix}"})


def test_a_refused_keychain_offers_the_file(world, keychain):
    keychain(status=1)

    status, answer = world.connect(store="keychain")

    assert (status, answer["ok"]) == (200, False), answer
    assert answer["checks"][-1]["name"] == "ghe token store"
    assert answer["checks"][-1]["action"] == "use_file"
    assert world.saver.saves == [] and user_bytes() is None


def test_moving_a_token_forgets_the_old_place(world, keychain, monkeypatch):
    write_user(entry(), entry("litware", "keychain"))
    put_token(OLD)
    monkeypatch.setenv("MY_GHE", SENTINEL)

    status, answer = world.connect(sign_in="env", env_name="MY_GHE", token=None, store=None)

    assert (status, answer["ok"]) == (200, True), answer
    assert not token_path().exists()
    log = keychain(status=1)  # the old keychain item cannot be deleted: the connection still works

    status, answer = world.connect(organizations=["litware"])

    assert (status, answer["ok"]) == (200, True), answer
    assert "delete-generic-password" in log.read_text(encoding="utf-8")
    assert [e["token"] for e in listed()] == ["env:MY_GHE", "file"]


def test_other_connections_and_comments_are_kept(world):
    other = {"hostname": "git.other.example", "organization": "Acme", "token": "env:OTHER",
             "git_auth": "credential_manager"}
    user_config_file().write_text(
        "# my settings\ngithub_enterprise:\n  enabled: false  # off for now\n  connections:\n"
        "  - hostname: git.other.example\n    organization: Acme\n    token: env:OTHER\n"
        "    git_auth: credential_manager\nworkspace:\n  depth: 2  # shallow\n", encoding="utf-8")

    status, answer = world.connect()

    assert (status, answer["ok"]) == (200, True), answer
    text = user_config_file().read_text(encoding="utf-8")
    assert "# my settings\n" in text and "depth: 2  # shallow\n" in text
    assert listed() == [other, entry()]
    assert yaml.safe_load(text)["github_enterprise"]["enabled"] is True


@pytest.mark.parametrize("held, request_auth, written", [
    ({}, None, {}),
    ({"git_auth": "credential_manager"}, None, {"git_auth": "token"}),
    ({}, "credential_manager", {"git_auth": "credential_manager"}),
])
def test_an_existing_connection_is_updated_not_repeated(world, held, request_auth, written):
    as_written = {"hostname": "GitHub.Contoso.com", "organization": "Fabrikam"}
    write_user({**as_written, "token": "env:OLD_ONE", **held})

    status, answer = world.connect(git_auth=request_auth)

    assert (status, answer["ok"]) == (200, True), answer
    assert listed() == [{**as_written, "token": "file", **written}]
    assert answer["connected"] == [f"{HOST}/fabrikam"]


def test_env_stores_nothing(world, keychain, monkeypatch):
    log = keychain()
    world.checkout("app", f"https://{HOST}/fabrikam/app.git")
    monkeypatch.setenv("MY_GHE", SENTINEL)

    status, answer = world.connect(sign_in="env", env_name="MY_GHE", token=None, store=None)

    assert (status, answer["ok"]) == (200, True), answer
    assert listed() == [entry(token="env:MY_GHE")]
    assert stored_files() == [] and not log.exists()
    assert events() == [("ghe_connection_tested", "fabrikam")]
    assert [call[3] for call in world.git_calls] == [SENTINEL]


def test_an_unset_variable_is_a_failed_check(world, monkeypatch):
    monkeypatch.delenv("MY_GHE", raising=False)

    status, answer = world.connect(sign_in="env", env_name="MY_GHE", token=None, store=None)

    assert (status, answer["ok"]) == (200, False), answer
    assert named(answer) == [("", "ghe token", "fail")]
    assert "Set MY_GHE" in answer["checks"][0]["fix"]
    assert gh_calls(world) == [] and user_bytes() is None


ORGANIZATIONS = "organizations must be 1 to 8 different names"
MIXED = "token and store go with sign_in token; env_name goes with sign_in env"
TOKEN_SHAPE = "token must be 1 to 255 letters, digits, _ and - and must not start with -"
PAIR = "that is not a GitHub Enterprise hostname and organization"
ENV = {"sign_in": "env", "env_name": "MY_GHE", "token": None, "store": None}


@pytest.mark.parametrize("over, error", [
    ({"kind": "bitbucket"}, "this version can't connect that kind of host"),
    ({"check_project": "fabrikam/app"}, "check_project is for GitLab only"),
    ({"kind": "azure_devops", "check_project": "fabrikam/app"}, "check_project is for GitLab only"),
    ({"organizations": []}, ORGANIZATIONS),
    ({"organizations": [f"org{n}" for n in range(9)]}, ORGANIZATIONS),
    ({"organizations": [7]}, ORGANIZATIONS),
    ({"organizations": ["fabrikam", "Fabrikam"]}, ORGANIZATIONS),
    ({"organizations": "fabrikam"}, "organizations has the wrong type"),
    ({"organizations": None}, "organizations is required"),
    ({"sign_in": "az_cli"}, "sign_in must be token or env"),
    ({**ENV, "token": SENTINEL}, MIXED),
    ({**ENV, "store": "file"}, MIXED),
    ({"env_name": "MY_GHE"}, MIXED),
    ({"token": None}, "token is required"),
    ({**ENV, "env_name": None}, "env_name is required"),
    ({"token": "bad token"}, TOKEN_SHAPE),
    ({"token": "-dash"}, TOKEN_SHAPE),
    ({"store": "env:MY_GHE"}, "store must be keychain or file"),
    ({"git_auth": "ssh"}, "git_auth must be token or credential_manager"),
    ({**ENV, "env_name": "my-ghe"}, "env_name must be a variable name: capitals, digits and _"),
    ({"hostname": "github.com"}, PAIR),
    ({"hostname": f"{HOST}:8443"}, PAIR),
    ({"organizations": ["not/an owner"]}, PAIR),
    ({"surprise": "x"}, "the body has a key this route does not take"),
])
def test_bad_requests(world, over, error):
    assert world.connect(**over) == (400, {"error": error})
    assert gh_calls(world) == [] and stored_files() == [] and world.saver.previews == []


def test_an_unreadable_user_file_is_refused(world):
    user_config_file().write_text("github_enterprise: [unclosed\n", encoding="utf-8")

    status, answer = host_connect.connect(
        json.dumps({"base_sha256": "0", "kind": "github_enterprise", "hostname": HOST, "organizations": ["fabrikam"],
                    "sign_in": "token", "token": SENTINEL}).encode(),
        world.saver.preview, world.saver.save, world.repos)

    assert (status, answer) == (400, {"error": "your user config could not be read"})
    assert gh_calls(world) == []


def test_ssh_and_missing_repositories_do_not_fail(world, monkeypatch):
    world.checkout("app", f"git@{HOST}:fabrikam/app.git")
    world.repos.append(("gone", world.root / "gone", world.cfg))
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "orgs/litware users/litware")

    status, answer = world.connect(organizations=["fabrikam", "litware"])

    git = [row for row in answer["checks"] if row["name"] == "ghe git auth"]
    assert [(row["status"], row["detail"]) for row in git] == [
        ("warn", "not tried: no repository of fabrikam has an HTTPS origin"),
        ("warn", "not tried: no repository of litware has an HTTPS origin")]
    assert [row["name"] for row in answer["checks"] if row["status"] == "fail"] == ["ghe organization"]

    status, answer = world.connect()

    assert (status, answer["ok"], answer["ready"]) == (200, True, ["app"]), answer
    assert world.git_calls == []


def test_a_warning_row_adds_no_notes_for_this_host(world):
    world.checkout("app", f"git@{HOST}:fabrikam/app.git")  # SSH only, so the git row is a warning

    status, answer = world.connect()

    assert (status, answer["ok"]) == (200, True), answer
    assert set(answer) == {"ok", "connected", "ready", "diff"}


def test_a_repository_with_workflows_is_preferred(world, monkeypatch):
    world.checkout("plain", f"https://{HOST}/fabrikam/plain.git")
    with_ci = world.checkout("ci", f"https://{HOST}/fabrikam/ci.git", workflows=True)

    _, answer = world.connect()

    assert [row["detail"] for row in answer["checks"] if row["status"] == "fail"] == ["missing the workflow scope"]
    assert [call[0] for call in world.git_calls] == [with_ci]


def test_an_ssh_repository_with_workflows_needs_the_workflow_scope(world):
    world.checkout("app", f"git@{HOST}:fabrikam/app.git", workflows=True)

    _, answer = world.connect()

    assert answer["ok"] is False
    assert [row["detail"] for row in answer["checks"] if row["status"] == "fail"] == ["missing the workflow scope"]
    assert [row["status"] for row in answer["checks"] if row["name"] == "ghe git auth"] == ["warn"]
    assert (world.git_calls, world.saver.saves, stored_files()) == ([], [], [])


def test_ssh_workflows_count_beside_a_plain_https_repository(world):
    plain = world.checkout("plain", f"https://{HOST}/fabrikam/plain.git")
    world.checkout("ci", f"git@{HOST}:fabrikam/ci.git", workflows=True)

    _, answer = world.connect()

    assert [row["detail"] for row in answer["checks"] if row["status"] == "fail"] == ["missing the workflow scope"]
    assert [call[0] for call in world.git_calls] == [plain]


def test_a_fine_grained_token_is_probed_on_an_ssh_repository(world, monkeypatch):
    world.checkout("app", f"git@{HOST}:fabrikam/app.git")
    monkeypatch.delenv("FAKE_GH_SCOPES")
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "repos/fabrikam/app repos/fabrikam/app/pulls?per_page=1 "
                                           "repos/fabrikam/app/issues?per_page=1")

    _, answer = world.connect()

    assert answer["ok"] is False
    assert [row["name"] for row in answer["checks"] if row["status"] == "fail"] == ["ghe scopes"] * 3
    assert (world.saver.saves, stored_files()) == ([], [])


def test_a_pinned_repository_is_not_ready(world):
    pinned = replace(world.cfg, merged={**world.cfg.merged, "forge": {"host": "github"}})
    named_host = replace(world.cfg, merged={**world.cfg.merged, "forge": {"host": "github_enterprise"}})
    world.checkout("pinned", f"https://{HOST}/fabrikam/pinned.git", cfg=pinned)
    world.checkout("named", f"https://{HOST}/fabrikam/named.git", cfg=named_host)
    world.checkout("elsewhere", f"https://{HOST}/litware/web.git")

    _, answer = world.connect()

    assert answer["ready"] == ["named"]


@pytest.mark.parametrize("outcome", ["ok", "valid", "git", "store", "conflict", "undo", "env"])
def test_the_token_is_nowhere(world, monkeypatch, caplog, outcome):
    caplog.set_level(logging.DEBUG)
    world.checkout("app", f"https://{HOST}/fabrikam/app.git")
    monkeypatch.setenv("MY_GHE", SENTINEL)
    over = ENV if outcome == "env" else {}
    if outcome == "valid":
        monkeypatch.setenv("FAKE_GH_GHE_FAIL", "/user")
    if outcome == "git":
        world.git_result = Check("ghe git auth", "fail", "git could not read origin: exit 128")
    if outcome == "store":
        refuse_store_of(monkeypatch, "fabrikam")
    if outcome in ("conflict", "undo"):
        world.saver.before_save = change_the_file
    if outcome == "undo":
        def forget(conn, remaining):
            raise ghe_auth._error("refused_file", conn)

        monkeypatch.setattr(ghe_auth, "forget", forget)

    status, answer = world.connect(**over)

    said = [json.dumps(answer), caplog.text, (world.root / "gh.log").read_text(encoding="utf-8"),
            (user_bytes() or b"").decode(), json.dumps(integrations_view.read_log()), json.dumps(world.saver.previews)]
    assert status in (200, 409) and said[2]
    assert not [text for text in said if SENTINEL in text]
