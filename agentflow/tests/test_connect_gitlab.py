"""The rows Connect and Check again share for GitLab (issue-284, section 2): `connect_gitlab.check_rows`, and Connect
itself (P1), `connect_gitlab.GitLabAdapter` through `host_connect.connect`. GitLab is `FakeGitLab` and the git row is
stubbed (`test_doctor_gitlab.py` runs the real one)."""

from __future__ import annotations

import json
import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest
import test_host_connect
import yaml
from conftest import user_config_file

from agentflow import (config_edit, connect_gitlab, doctor_gitlab, git_network, gitlab_auth, gitlab_http, host_connect,
                       integrations, integrations_gitlab, integrations_run, integrations_view, pack, token_store)
from agentflow.config import Config, load_config
from agentflow.doctor import Check
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

SENTINEL = "GL-SENTINEL-TOKEN-7c2d"
SELF = "/api/v4/personal_access_tokens/self"
VERSION = "/api/v4/version"
DESCRIPTION = {"id": 1, "user_id": 7, "scopes": ["api"], "active": True, "revoked": False, "expires_at": None}
ROLE = {"permissions": {"project_access": {"access_level": 30}, "group_access": None}}
HOSTNAMES = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}
REQUEST_ROWS = [("", "gitlab token valid", "ok"), ("", "gitlab scopes", "ok"), ("", "gitlab version", "ok")]


def project(path: str) -> str:
    return f"/api/v4/projects/{path.replace('/', '%2F')}"


def names(rows: list[tuple[str, Check]]) -> list[tuple[str, str, str]]:
    return [(path, row.name, row.status) for path, row in rows]


@pytest.fixture(params=["gitlab", "gitlab_enterprise"])
def kind(request) -> str:
    return request.param


@pytest.fixture
def fake(monkeypatch):
    with FakeGitLab() as served:
        for name, value in fake_gitlab.env(served).items():
            monkeypatch.setenv(name, value)
        served.reply("GET", SELF, 200, DESCRIPTION)
        served.reply("GET", VERSION, 200, {"version": "17.5.1"})
        yield served


@pytest.fixture(autouse=True)
def _fresh_caches():
    integrations_run._ORIGINS.clear()
    gitlab_auth._CACHE.clear()
    yield
    integrations_run._ORIGINS.clear()
    gitlab_auth._CACHE.clear()


@dataclass
class World:
    root: Path
    cfg: Config
    kind: str
    fake: FakeGitLab
    repos: list = field(default_factory=list)
    git_calls: list = field(default_factory=list)

    @property
    def host(self) -> str:
        return HOSTNAMES[self.kind]

    def checkout(self, name: str, url: str, cfg: object = None) -> Path:
        path = self.root / name
        path.mkdir(exist_ok=True)  # "." is the root, which holds the pack
        for argv in (["init", "-q", "-b", "main"], ["remote", "add", "origin", url]):
            subprocess.run(["git", *argv], cwd=path, check=True, capture_output=True)
        integrations_run._ORIGINS.clear()
        self.repos.append((name, path, cfg or self.cfg))
        return path

    def served(self, name: str, path: str, *, status: int = 200, body: object = ROLE) -> Path:
        """A checkout with an HTTPS `origin` of the project `path`, and what GitLab says of it."""
        self.fake.reply("GET", project(path), status, body)
        return self.checkout(name, f"https://{self.host}/{path}.git")

    def conns(self, *paths: str) -> list[integrations_gitlab.GitLabConnection]:
        extra = {"hostname": self.host} if self.kind == "gitlab_enterprise" else {}
        found, errors = integrations_gitlab.parse_connections(
            self.kind, [{**extra, "path": path, "token": "keychain"} for path in paths])
        assert not errors
        return found

    def check(self, *paths: str, listed: tuple[str, ...] = (), check_project: str = ""):
        """`check_rows` for `paths` (default `fabrikam`), in a list that holds `listed` too."""
        paths = paths or ("fabrikam",)
        everything = self.conns(*dict.fromkeys((*listed, *paths)))
        wanted = [next(conn for conn in everything if conn.path == path) for path in paths]
        return connect_gitlab.check_rows(wanted, everything, SENTINEL, self.repos, check_project)

    def asked(self) -> list[str]:
        return [request["path"] for request in self.fake.requests]


@pytest.fixture
def world(kind, fake, tmp_path, tmp_cfg, monkeypatch) -> World:
    found = World(tmp_path, load_config(tmp_cfg()), kind, fake)

    def git_row(repo: Path, conn, token: str) -> Check:
        found.git_calls.append((repo, conn.path, conn.git_auth, token))
        return Check("gitlab git auth", "ok", "git reads origin")

    monkeypatch.setattr(doctor_gitlab, "connect_git_row", git_row)
    return found


def test_the_rows_of_a_green_path(kind, world):
    repo = world.served("app", "fabrikam/app")
    rows, scopes = world.check()
    assert names(rows) == [*REQUEST_ROWS, ("fabrikam", "gitlab project", "ok"), ("fabrikam", "gitlab git auth", "ok")]
    assert scopes == ["api"] and rows[3][1].detail.startswith("fabrikam/app: ")
    assert world.git_calls == [(repo, "fabrikam", "token", SENTINEL)]


def test_each_path_has_its_rows_in_the_order_asked(world):
    world.served("app", "fabrikam/app")
    world.served("api", "fabrikam/team/api")
    rows, _ = world.check("fabrikam/team", "fabrikam")
    assert [(path, row.name) for path, row in rows[3:]] == [
        ("fabrikam/team", "gitlab project"), ("fabrikam/team", "gitlab git auth"),
        ("fabrikam", "gitlab project"), ("fabrikam", "gitlab git auth")]


@pytest.mark.parametrize("status, body", [(429, None), (500, None), (404, None), (401, None),
                                          (200, {**DESCRIPTION, "revoked": True})])
def test_a_token_that_could_not_be_checked_fails_and_ends_the_list(status, body, world, monkeypatch):
    world.served("app", "fabrikam/app")
    world.fake._replies.pop(("GET", SELF))
    world.fake.reply("GET", SELF, status, body)
    rows, scopes = world.check()
    assert names(rows) == [("", "gitlab token valid", "fail")] and scopes is None
    assert world.asked() == [SELF] and world.git_calls == []


def test_a_closed_port_fails_and_ends_the_list(world, monkeypatch):
    world.served("app", "fabrikam/app")
    monkeypatch.setenv("AGENTFLOW_GITLAB_BASE", "http://127.0.0.1:1/")
    rows, scopes = world.check()
    assert names(rows) == [("", "gitlab token valid", "fail")] and scopes is None


def described(world, **change: object) -> None:
    world.fake._replies.pop(("GET", SELF))
    body = {key: value for key, value in {**DESCRIPTION, **change}.items() if value is not ...}
    world.fake.reply("GET", SELF, 200, body)


def test_an_expiry_within_seven_days_stays_a_warning(world):
    world.served("app", "fabrikam/app")
    soon = datetime.now(timezone.utc).date() + timedelta(days=3)
    described(world, expires_at=soon.isoformat())
    rows, scopes = world.check()
    assert names(rows)[0] == ("", "gitlab token valid", "warn") and len(rows) == 5 and scopes == ["api"]


def test_unreadable_scopes_fail(world):
    described(world, scopes=...)
    rows, scopes = world.check()
    assert names(rows)[1] == ("", "gitlab scopes", "fail") and scopes is None


def test_a_missing_api_scope_fails(world):
    described(world, scopes=["read_api"])
    rows, scopes = world.check()
    assert names(rows)[1] == ("", "gitlab scopes", "fail") and scopes == []


@pytest.mark.parametrize("status, body", [(200, {"version": "15.5.0"}), (200, {"version": "junk"}), (500, None)])
def test_the_version_never_fails_and_never_ends_the_list(status, body, world):
    world.served("app", "fabrikam/app")
    world.fake._replies.pop(("GET", VERSION))
    world.fake.reply("GET", VERSION, status, body)
    rows, _ = world.check()
    assert names(rows)[2] == ("", "gitlab version", "warn")
    assert names(rows)[3:] == [("fabrikam", "gitlab project", "ok"), ("fabrikam", "gitlab git auth", "ok")]


def test_an_unreadable_role_fails(world):
    world.served("app", "fabrikam/app", body={})
    described(world, user_id=...)
    rows, _ = world.check()
    assert names(rows)[3] == ("fabrikam", "gitlab project", "fail")
    assert "role" in rows[3][1].detail


def test_a_project_that_could_not_be_reached_ends_the_list(world):
    world.served("app", "fabrikam/app", status=429, body=None)
    world.served("web", "fabrikam/web")
    rows, _ = world.check()
    assert names(rows) == [*REQUEST_ROWS, ("fabrikam", "gitlab project", "fail")]
    assert project("fabrikam/web") not in world.asked() and world.git_calls == []


def test_a_project_that_is_not_visible_does_not_end_the_list(world):
    world.served("app", "fabrikam/app", status=404, body=None)
    world.served("web", "fabrikam/web")
    rows, _ = world.check()
    assert names(rows)[3:] == [("fabrikam", "gitlab project", "fail"), ("fabrikam", "gitlab project", "ok"),
                               ("fabrikam", "gitlab git auth", "ok")]
    assert rows[4][1].detail.startswith("fabrikam/web: ")


def test_ten_projects_and_a_note(world):
    for number in reversed(range(12)):
        world.served(f"r{number:02}", f"fabrikam/p{number:02}")
    rows, _ = world.check()
    projects = rows[3:-1]
    assert [row.detail.split(": ")[0] for _, row in projects[:10]] == [f"fabrikam/p{n:02}" for n in range(10)]
    assert names(projects[10:]) == [("fabrikam", "gitlab project", "warn")] and "2" in projects[10][1].detail
    assert names(rows)[-1] == ("fabrikam", "gitlab git auth", "ok")
    assert len([path for path in world.asked() if path.startswith("/api/v4/projects/")]) == 10


def test_the_longest_listed_path_takes_the_repository(world):
    world.served("app", "fabrikam/app")
    world.served("api", "fabrikam/team/api")
    rows, _ = world.check("fabrikam", listed=("fabrikam/team",))
    assert [row.detail.split(": ")[0] for _, row in rows if row.name == "gitlab project"] == ["fabrikam/app"]
    assert project("fabrikam/team/api") not in world.asked()


def test_git_is_not_tried_with_ssh_origins_only(world):
    world.fake.reply("GET", project("fabrikam/app"), 200, ROLE)
    world.checkout("app", f"git@{world.host}:fabrikam/app.git")
    rows, _ = world.check()
    assert names(rows)[3:] == [("fabrikam", "gitlab project", "ok"), ("fabrikam", "gitlab git auth", "warn")]
    assert "HTTPS" in rows[4][1].detail and world.git_calls == []


def test_no_repository_uses_check_project(world):
    world.fake.reply("GET", project("Fabrikam/app"), 200, ROLE)
    rows, _ = world.check(check_project="Fabrikam/app")
    assert names(rows)[3:] == [("fabrikam", "gitlab project", "ok"), ("fabrikam", "gitlab git auth", "warn")]
    assert rows[3][1].detail.startswith("Fabrikam/app: ") and project("Fabrikam/app") in world.asked()


@pytest.mark.parametrize("check_project", ["", "fabrikamx/app"])
def test_no_repository_and_no_check_project_uses_the_path(check_project, world):
    world.fake.reply("GET", "/api/v4/groups/fabrikam/projects", 200, [{"id": 1}])
    rows, _ = world.check(check_project=check_project)
    assert names(rows)[3] == ("fabrikam", "gitlab project", "ok") and rows[3][1].detail.startswith("fabrikam: ")
    assert world.asked()[2:] == [project("fabrikam"), "/api/v4/groups/fabrikam/projects"]


def test_check_project_of_another_path_is_not_used(world):
    rows, _ = world.check("contoso", check_project="fabrikam/app")
    assert rows[3][1].detail.startswith("contoso: ")
    assert project("fabrikam/app") not in world.asked()


def test_a_path_that_could_not_be_reached_ends_the_list(world):
    world.fake.reply("GET", project("fabrikam"), 429)
    rows, _ = world.check("fabrikam", "contoso")
    assert names(rows) == [*REQUEST_ROWS, ("fabrikam", "gitlab project", "fail")]
    assert project("contoso") not in world.asked()


def test_unreadable_and_pinned_repositories_are_left_out(world, tmp_cfg):
    def pin(data: dict) -> None:
        data["forge"] = {"host": "github"}

    pinned = load_config(tmp_cfg(pin, name="pinned.yaml"))
    world.checkout("pinned", f"https://{world.host}/fabrikam/pinned.git", cfg=pinned)
    world.checkout("broken", f"https://{world.host}/fabrikam/broken.git", cfg=object())
    unloaded = world.checkout("unloaded", f"https://{world.host}/fabrikam/unloaded.git")
    world.repos[-1] = ("unloaded", unloaded, None)
    world.repos.append(("gone", world.root / "gone", world.cfg))
    world.served("app", "fabrikam/app")
    rows, _ = world.check()
    assert [row.detail.split(": ")[0] for _, row in rows if row.name == "gitlab project"] == ["fabrikam/app"]


def test_no_row_holds_the_token(world):
    world.served("app", "fabrikam/app", status=403, body={"error": SENTINEL, "message": SENTINEL})
    world.served("web", "fabrikam/web", status=429, body={"message": SENTINEL})
    described(world, scopes=[SENTINEL])
    rows, scopes = world.check()
    assert SENTINEL not in repr(rows) and SENTINEL not in repr(scopes)
    for status in (401, 404, 429, 500):
        world.fake._replies.pop(("GET", SELF))
        world.fake.reply("GET", SELF, status, {"message": SENTINEL})
        assert SENTINEL not in repr(world.check())


# --------------------------------------------------------------------------- Connect (P1)

REAL_GIT_ROW = doctor_gitlab.connect_git_row
NEW_TOKEN = "Make a new token and paste it here."
WAIT = "GitLab didn't answer. Nothing was saved. Press Connect again."
OLD = "old-token-0001"
EXPECTED = {"gitlab": {"path": "fabrikam", "token": "file"},
            "gitlab_enterprise": {"hostname": "gitlab.contoso.com", "path": "fabrikam", "token": "file"}}


@dataclass
class ConnectWorld(World):
    saver: test_host_connect.Saver = field(default_factory=test_host_connect.Saver)
    patch: pytest.MonkeyPatch | None = None

    def connect(self, **over) -> tuple[int, dict]:
        """A request for `fabrikam` with the sentinel token in the file store; a None value leaves its key out."""
        data = {"base_sha256": config_edit.user_sha256(), "kind": self.kind, "hostname": self.host,
                "organizations": ["fabrikam"], "sign_in": "token", "token": SENTINEL, "store": "file", **over}
        raw = json.dumps({key: value for key, value in data.items() if value is not None}).encode()
        return host_connect.connect(raw, self.saver.preview, self.saver.save, self.repos)

    def group(self, path: str) -> None:
        """A group `path` with a project the token reaches: what a path with no local repository asks for."""
        self.fake.reply("GET", f"/api/v4/groups/{path.replace('/', '%2F')}/projects", 200, [{"id": 1}])

    def entry(self, path: str = "fabrikam", token: str = "file", **more: str) -> dict:
        host = {"hostname": self.host} if self.kind == "gitlab_enterprise" else {}
        return {**host, "path": path, "token": token, **more}

    def write_user(self, *entries: dict, enabled: bool = True) -> None:
        block = {self.kind: {"enabled": enabled, "connections": list(entries)}}
        user_config_file().write_text(yaml.safe_dump(block, sort_keys=False), encoding="utf-8")

    def listed(self) -> list[dict]:
        return yaml.safe_load(user_text())[self.kind]["connections"]

    def conn(self, path: str = "fabrikam", token: str = "file") -> integrations_gitlab.GitLabConnection:
        (found,), _ = integrations_gitlab.parse_connections(self.kind, [self.entry(path, token)])
        return found

    def put(self, value: str, path: str = "fabrikam") -> None:
        gitlab_auth.store(self.conn(path), value)

    def held(self, path: str = "fabrikam") -> str | None:
        file = gitlab_auth.token_file(self.conn(path))
        return file.read_text(encoding="utf-8").strip() if file.exists() else None


@pytest.fixture
def connecting(world, monkeypatch) -> ConnectWorld:
    return ConnectWorld(world.root, world.cfg, world.kind, world.fake, world.repos, world.git_calls,
                        patch=monkeypatch)


def user_text() -> str:
    path = user_config_file()
    return path.read_text(encoding="utf-8") if path.exists() else ""


def events() -> list[tuple[str, str]]:
    return [(line["event"], line["org"]) for line in integrations_view.read_log()]


def stored_files() -> list[str]:
    folder = pack.user_state_root() / "secrets"
    return sorted(path.name for path in folder.iterdir()) if folder.is_dir() else []


def change_the_file() -> None:
    user_config_file().write_text(user_text() + "# edited meanwhile\n", encoding="utf-8")


def test_connect_from_an_empty_user_file(kind, connecting):
    connecting.served("app", "fabrikam/app")

    status, answer = connecting.connect()

    assert status == 200 and answer["ok"] is True, answer
    assert answer["connected"] == [f"{HOSTNAMES[kind]}/fabrikam"] and answer["ready"] == ["app"]
    assert "notes" not in answer and f"+{kind}:" in answer["diff"]
    written = yaml.safe_load(user_text())[kind]
    assert written == {"enabled": True, "connections": [EXPECTED[kind]]}
    assert list(written["connections"][0]) == list(EXPECTED[kind])  # hostname first for Enterprise, no git_auth
    assert connecting.held() == SENTINEL
    assert events() == [("gitlab_connection_tested", "fabrikam"), ("gitlab_token_replaced", "fabrikam")]
    tested, replaced = integrations_view.read_log()
    assert (tested["host"], tested["ok"], tested["scopes"]) == (HOSTNAMES[kind], True, ["api"])
    assert (replaced["host"], replaced["scopes"]) == (HOSTNAMES[kind], ["api"])


def test_doctor_passes_for_the_repository_connect_checked(connecting, monkeypatch):
    connecting.fake.reply("GET", project("fabrikam/app"), 200, {**ROLE, "ci_config_path": None})
    connecting.checkout(".", f"https://{connecting.host}/fabrikam/app.git")
    connecting.repos[-1] = ("app", connecting.root, connecting.cfg)  # the checkout that holds the pack
    monkeypatch.setattr(doctor_gitlab, "_ls_remote", lambda repo, env: (0, ""))

    status, answer = connecting.connect()
    cfg = load_config(connecting.root / ".agentflow" / "config.yaml")
    rows = doctor_gitlab.gitlab_checks(cfg, connecting.root, integrations_run.switches())

    assert status == 200 and answer["ok"] is True, answer
    assert rows and {row.status for row in rows} == {"ok"}, rows


REFUSED_ADDRESS = "that is not a GitLab hostname and path"
TOKEN_SHAPE = "token must be 1 to 512 letters, digits, _, - and . and must not start with -"
NOT_UNDER = "check_project must be one of the organizations or a path under one"
REFUSALS = [
    ({"hostname": "bad host"}, REFUSED_ADDRESS),
    ({"hostname": "gitlab.example.org:8443"}, REFUSED_ADDRESS),
    ({"organizations": ["../nope"]}, REFUSED_ADDRESS),
    ({"organizations": ["fabrikam", "team/app.git"]}, REFUSED_ADDRESS),
    ({"token": "bad token"}, TOKEN_SHAPE),
    ({"token": "-dash"}, TOKEN_SHAPE),
    ({"token": "x" * 513}, TOKEN_SHAPE),
    ({"check_project": "../x"}, NOT_UNDER),
    ({"check_project": "contoso/app"}, NOT_UNDER),
    ({"check_project": "fabrikamx"}, NOT_UNDER),
    ({"project": "Payments"}, host_connect.PROJECT_REFUSED),
    ({"sign_in": "az_cli", "token": None, "store": None}, host_connect.SIGN_IN_REFUSED),
    ({"sign_in": "env", "env_name": "my-gl", "token": None, "store": None}, host_connect.ENV_NAME_REFUSED),
    ({"git_auth": "ssh"}, host_connect.GIT_AUTH_REFUSED),
]


@pytest.mark.parametrize("body, text", REFUSALS)
def test_a_request_that_is_refused_asks_nothing(body, text, connecting):
    assert connecting.connect(**body) == (400, {"error": text})
    assert connecting.fake.requests == [] and events() == [] and stored_files() == []
    assert connecting.saver.previews == []


def test_each_kind_takes_only_its_own_hostname(kind, connecting):
    other = "gitlab.contoso.com" if kind == "gitlab" else "gitlab.com"

    assert connecting.connect(hostname=other) == (400, {"error": REFUSED_ADDRESS})
    assert connecting.fake.requests == []


def test_a_host_of_github_enterprise_is_refused_first(connecting):
    if connecting.kind != "gitlab_enterprise":
        pytest.skip("gitlab.com is no GitHub Enterprise host")
    ghe = {"hostname": connecting.host, "organization": "fabrikam", "token": "keychain"}
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": {"connections": [ghe]}}), encoding="utf-8")

    assert connecting.connect() == (
        400, {"error": "a GitHub Enterprise connection already uses that host; remove it first"})
    assert connecting.fake.requests == [] and events() == [] and stored_files() == []


def test_check_project_is_never_saved(connecting):
    connecting.fake.reply("GET", project("fabrikam/Hidden-One"), 200, ROLE)

    status, answer = connecting.connect(check_project="fabrikam/Hidden-One")

    assert status == 200 and answer["ok"] is True, answer
    assert project("fabrikam/Hidden-One") in connecting.asked()
    for text in (user_text(), json.dumps(integrations_view.read_log()), json.dumps(connecting.saver.previews)):
        assert "hidden-one" not in text.lower()


def self_answers(status: int, body: object = None):
    def script(world: ConnectWorld) -> None:
        world.fake._replies.pop(("GET", SELF))
        world.fake.reply("GET", SELF, status, body)

    return script


def project_answers(status: int, body: object = None):
    def script(world: ConnectWorld) -> None:
        world.fake._replies.pop(("GET", project("fabrikam/app")))
        world.fake.reply("GET", project("fabrikam/app"), status, body)

    return script


def not_a_developer(world: ConnectWorld) -> None:
    project_answers(200, {"permissions": {"project_access": {"access_level": 20}}})(world)
    world.fake.reply("GET", f"{project('fabrikam/app')}/members/all/7", 200, {"access_level": 20})


def untrusted(world: ConnectWorld) -> None:
    def get(*args, **kwargs):
        raise gitlab_http.GitLabError("tls")

    world.patch.setattr(gitlab_http, "get", get)


def git_refuses(world: ConnectWorld) -> None:
    failed = Check("gitlab git auth", "fail", "git could not read origin: exit 128", "doctor's own fix")
    world.patch.setattr(doctor_gitlab, "connect_git_row", lambda repo, conn, token: failed)


OPEN = "open_token_page"
NOT_SEEN = ("This token can't see `fabrikam/app`. Use a token that covers it, or choose a path that leaves it out.")
LOW = "Give the token the Developer role in `fabrikam/app`, or choose a path that leaves it out."
OFF_IN_PROJECT = "Turn them on in `fabrikam/app`'s settings, or choose a path that leaves it out."
FAILURES = [
    (self_answers(401), "gitlab token valid", NEW_TOKEN, OPEN),
    (self_answers(200, {**DESCRIPTION, "revoked": True}), "gitlab token valid", NEW_TOKEN, OPEN),
    (self_answers(200, {**DESCRIPTION, "active": False}), "gitlab token valid", NEW_TOKEN, OPEN),
    (self_answers(200, {**DESCRIPTION, "scopes": ["read_api"]}), "gitlab scopes",
     "Make a token with the `api` scope and paste it here.", OPEN),
    (project_answers(404), "gitlab project", NOT_SEEN, OPEN),
    (not_a_developer, "gitlab project", LOW, None),
    (project_answers(200, {**ROLE, "merge_requests_access_level": "disabled"}), "gitlab project", OFF_IN_PROJECT, None),
    (project_answers(200, {**ROLE, "issues_enabled": False}), "gitlab project", OFF_IN_PROJECT, None),
    (untrusted, "gitlab token valid", doctor_gitlab._tls_fix(), None),
    (self_answers(429), "gitlab token valid", WAIT, None),
    (project_answers(500), "gitlab project", WAIT, None),
    (git_refuses, "gitlab git auth",
     "The host accepted the token but git did not. Check that the token may read this repository, or let your git "
     "credential manager sign in, under Advanced.", None),
    # a server too old to describe a token can't show the scope
    (self_answers(404), "gitlab token valid",
     "Upgrade GitLab to 15.6 or newer, or write the connection by hand (playbook §14).", None),
    # a failure outside the table keeps doctor's fix
    (self_answers(200, {key: value for key, value in DESCRIPTION.items() if key != "scopes"}), "gitlab scopes",
     "give the token of HOST/fabrikam the `api` scope", None),
]


@pytest.mark.parametrize("answers, name, fix, action", FAILURES)
def test_a_failure_saves_and_stores_nothing(answers, name, fix, action, connecting):
    connecting.served("app", "fabrikam/app")
    answers(connecting)

    status, answer = connecting.connect()

    assert status == 200 and answer["ok"] is False, answer
    assert connecting.saver.previews == [] and connecting.saver.saves == [] and stored_files() == []
    assert user_text() == "" and events() == []
    (row,) = [row for row in answer["checks"] if row["status"] == "fail"]
    assert (row["name"], row["fix"], row.get("action")) == (name, fix.replace("HOST", connecting.host), action)
    assert row["organization"] == ("fabrikam" if name in ("gitlab project", "gitlab git auth") else "")


def test_notes_are_the_warn_rows(connecting):
    soon = datetime.now(timezone.utc).date() + timedelta(days=3)
    described(connecting, expires_at=soon.isoformat())
    connecting.fake._replies.pop(("GET", VERSION))
    connecting.fake.reply("GET", VERSION, 200, {"version": "15.5.0"})
    connecting.fake.reply("GET", project("fabrikam/app"), 200, ROLE)
    connecting.checkout("app", f"git@{connecting.host}:fabrikam/app.git")

    status, answer = connecting.connect()

    assert status == 200 and answer["ok"] is True, answer
    assert [(row["organization"], row["name"], row["status"]) for row in answer["notes"]] == [
        ("", "gitlab token valid", "warn"), ("", "gitlab version", "warn"), ("fabrikam", "gitlab git auth", "warn")]
    assert connecting.held() == SENTINEL and len(connecting.saver.saves) == 1


def test_an_entry_is_updated_in_place(connecting):
    other = connecting.entry("contoso", "env:OTHER", git_auth="credential_manager")
    old = connecting.entry("Fabrikam", "env:OLD_ONE", git_auth="token")
    connecting.write_user(other, old)
    connecting.group("fabrikam")

    status, answer = connecting.connect(organizations=["FABRIKAM"])

    assert status == 200 and answer["ok"] is True, answer
    assert connecting.listed() == [other, {**old, "token": "file"}]
    assert answer["connected"] == [f"{connecting.host}/fabrikam"]


def test_a_refused_entry_stays_as_written(connecting):
    connecting.write_user(connecting.entry("../nope"))
    connecting.group("fabrikam")
    before = user_text()

    status, answer = connecting.connect()

    assert status == 400 and answer["error"].startswith(f"{connecting.kind}.connections[0].path ")
    assert user_text() == before and stored_files() == [] and connecting.saver.saves == []


@pytest.mark.parametrize("path, other", [("fabrikam", "fabrikam/team"), ("fabrikam/team", "fabrikam")])
def test_reconnecting_a_group_leaves_its_subgroup_alone(path, other, connecting):
    connecting.write_user(connecting.entry(other), connecting.entry(path, "env:OLD_ONE"))
    connecting.put(OLD, other)
    connecting.group(path)

    status, answer = connecting.connect(organizations=[path])

    assert status == 200 and answer["ok"] is True, answer
    assert connecting.listed() == [connecting.entry(other), connecting.entry(path)]
    assert connecting.held(other) == OLD and connecting.held(path) == SENTINEL


def test_two_paths_share_one_token(connecting):
    connecting.group("fabrikam")
    connecting.group("contoso")

    status, answer = connecting.connect(organizations=["fabrikam", "contoso"])

    assert status == 200 and answer["ok"] is True, answer
    assert answer["connected"] == [f"{connecting.host}/fabrikam", f"{connecting.host}/contoso"]
    assert connecting.listed() == [connecting.entry("fabrikam"), connecting.entry("contoso")]
    assert connecting.held("fabrikam") == connecting.held("contoso") == SENTINEL
    assert events() == [("gitlab_connection_tested", "fabrikam"), ("gitlab_connection_tested", "contoso"),
                        ("gitlab_token_replaced", "fabrikam"), ("gitlab_token_replaced", "contoso")]


@pytest.mark.parametrize("fails", [False, True])
def test_moving_to_the_file_forgets_the_keychain(fails, connecting, monkeypatch):
    connecting.write_user(connecting.entry(token="keychain"))
    connecting.group("fabrikam")
    forgotten: list[tuple[str, int]] = []  # each source forgotten, and how many saves had been asked for by then
    monkeypatch.setattr(gitlab_auth, "forget",
                        lambda conn: forgotten.append((conn.token, len(connecting.saver.saves))) or False)
    if fails:
        connecting.saver.save_answer = (409, {"error": "your user config changed"})

    status, _ = connecting.connect()

    assert status == (409 if fails else 200)
    assert [one for one in forgotten if one[0] == "keychain"] == ([] if fails else [("keychain", 1)])


@pytest.mark.parametrize("answer", [(409, {"error": "changed"}), (400, {"error": "x"}), RuntimeError("disk")])
def test_a_failed_save_puts_the_old_token_back(answer, connecting):
    connecting.write_user(connecting.entry())
    connecting.put(OLD)
    connecting.group("fabrikam")
    during: list[str | None] = []

    def saving() -> None:
        during.append(connecting.held())
        if isinstance(answer, Exception):
            raise answer

    connecting.saver.before_save = saving
    if isinstance(answer, Exception):
        with pytest.raises(RuntimeError, match="disk"):
            connecting.connect()
    else:
        connecting.saver.save_answer = answer
        assert connecting.connect() == answer

    assert during == [SENTINEL] and connecting.held() == OLD
    assert gitlab_auth.token(connecting.conn()) == OLD
    assert events() == [("gitlab_connection_tested", "fabrikam")]


def test_the_second_token_cannot_be_stored(connecting, monkeypatch):
    connecting.put(OLD)
    connecting.group("fabrikam")
    connecting.group("contoso")
    real = gitlab_auth.store

    def store(conn, token: str) -> None:
        if conn.path == "contoso":
            raise gitlab_auth.GitLabAuthError("refused_file", "look at the file", "the token file was refused")
        real(conn, token)

    monkeypatch.setattr(gitlab_auth, "store", store)

    status, answer = connecting.connect(organizations=["fabrikam", "contoso"])

    assert status == 200 and answer["ok"] is False, answer
    assert answer["checks"][-1] == {"organization": "contoso", "name": "gitlab token store", "status": "fail",
                                    "detail": "the token file was refused", "fix": "look at the file"}
    assert connecting.held("fabrikam") == OLD and connecting.held("contoso") is None
    assert connecting.saver.saves == [] and user_text() == ""


def test_no_keychain_offers_the_file(connecting, monkeypatch):
    connecting.group("fabrikam")
    monkeypatch.setattr(token_store, "platform_name", lambda: "win32")

    status, answer = connecting.connect(store="keychain")

    assert status == 200 and answer["ok"] is False, answer
    row = answer["checks"][-1]
    assert (row["organization"], row["name"], row["action"]) == ("fabrikam", "gitlab token store", "use_file")
    assert row["fix"] and connecting.saver.saves == [] and user_text() == ""


def test_an_environment_variable(connecting, monkeypatch):
    monkeypatch.setenv("MY_GL", SENTINEL)
    connecting.served("app", "fabrikam/app")

    status, answer = connecting.connect(sign_in="env", env_name="MY_GL", token=None, store=None)

    assert status == 200 and answer["ok"] is True, answer
    assert connecting.listed() == [connecting.entry(token="env:MY_GL")]
    assert stored_files() == [] and events() == [("gitlab_connection_tested", "fabrikam")]
    assert [call[3] for call in connecting.git_calls] == [SENTINEL]


def test_an_unset_variable_is_one_row(connecting, monkeypatch):
    monkeypatch.delenv("MY_GL", raising=False)

    status, answer = connecting.connect(sign_in="env", env_name="MY_GL", token=None, store=None)

    assert status == 200 and answer["ok"] is False, answer
    (row,) = answer["checks"]
    assert (row["organization"], row["name"], row["status"]) == ("", "gitlab token", "fail")
    assert "MY_GL" in row["fix"] and connecting.fake.requests == [] and user_text() == ""


def test_ready_leaves_out_a_repository_of_a_narrower_connection(connecting):
    connecting.write_user(connecting.entry("fabrikam/team", "env:TEAM"))
    connecting.served("web", "fabrikam/web")
    connecting.served("app", "fabrikam/app")
    connecting.served("api", "fabrikam/team/api")

    status, answer = connecting.connect()

    assert status == 200 and answer["ok"] is True, answer
    assert answer["ready"] == ["app", "web"]
    assert project("fabrikam/team/api") not in connecting.asked()


def test_the_credential_manager_is_saved_and_gets_no_header(connecting, monkeypatch):
    connecting.served("app", "fabrikam/app")
    sent: list[bool] = []
    monkeypatch.setattr(doctor_gitlab, "connect_git_row", REAL_GIT_ROW)
    monkeypatch.setattr(doctor_gitlab, "_ls_remote",
                        lambda repo, env: sent.append(git_network.carries_header(env)) or (0, ""))

    status, answer = connecting.connect(git_auth="credential_manager")

    assert status == 200 and answer["ok"] is True, answer
    assert connecting.listed() == [connecting.entry(git_auth="credential_manager")] and sent == [False]
    connecting.connect()
    assert sent == [False, True]  # with git_auth token the pasted token is the header


def test_the_kinds_connect_knows():
    assert integrations.GITLAB_KINDS == ("gitlab", "gitlab_enterprise")
    for kind in integrations.GITLAB_KINDS:
        found = host_connect.adapter(kind)
        assert isinstance(found, connect_gitlab.GitLabAdapter) and found.notes is True
