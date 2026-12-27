"""The rows Connect and Check again share for GitLab (issue-284, section 2): `connect_gitlab.check_rows`. GitLab is
`FakeGitLab` and the git row is stubbed (`test_doctor_gitlab.py` runs the real one)."""

from __future__ import annotations

import subprocess
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from agentflow import connect_gitlab, doctor_gitlab, gitlab_auth, integrations_gitlab, integrations_run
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
        path.mkdir()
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
