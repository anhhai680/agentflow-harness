"""GitLab in `GET /api/user-config` and `/api/info` (issue-284, P3 and P4)."""

from __future__ import annotations

import json
import subprocess
import sys
from dataclasses import dataclass, replace
from pathlib import Path

import pytest
import test_dashboard_setup
import yaml
from conftest import user_config_file
from test_integrations_run import configure

from agentflow import doctor_gitlab, gitlab_auth, integrations_gitlab, integrations_view, repo_context, token_store, views
from agentflow.doctor import Check
from agentflow.tests import fake_gitlab
from agentflow.tests.fake_gitlab import FakeGitLab

ROOT = Path(__file__).resolve().parents[2]

add_repo = test_dashboard_setup.add_repo
serve = test_dashboard_setup.serve
gh_log = test_dashboard_setup.gh_log
integrations_of = test_dashboard_setup.integrations_of

OFF = {"enabled": False, "connections": []}
TEAM = {"path": "fabrikam/team", "token": "keychain"}
GROUP = {"path": "fabrikam", "token": "file"}
SELF_MANAGED = {"hostname": "gitlab.contoso.com", "path": "platform", "token": "env:GL_PAT"}
API_URL = "https://gitlab.com/fabrikam/team/api.git"
WEB_URL = "https://gitlab.com/fabrikam/web.git"
OPS_URL = "https://gitlab.contoso.com/platform/ops.git"


def write_user(**blocks: dict) -> None:
    user_config_file().write_text(yaml.safe_dump(blocks), encoding="utf-8")


def listed(found: dict, kind: str) -> list[tuple[str, list[str]]]:
    return [(conn["path"], conn["repos"]) for conn in found[kind]["connections"]]


def test_info_names_the_five_switches(add_repo, serve):
    dash = serve(add_repo("api", API_URL))
    write_user(gitlab={"enabled": True, "connections": [TEAM]}, azure_devops={"enabled": True})
    assert json.loads(dash.get("/api/info")[2])["integrations"] == {
        "github": True, "azure_devops": True, "github_enterprise": False, "gitlab": True, "gitlab_enterprise": False}


def test_the_gitlab_objects_are_always_there(add_repo, serve):
    found = integrations_of(serve(add_repo("api", API_URL)))
    assert found["gitlab"] == OFF and found["gitlab_enterprise"] == OFF


def test_connections_are_listed_with_the_switch_off(add_repo, serve):
    write_user(gitlab={"enabled": False, "connections": [GROUP, TEAM]},
               gitlab_enterprise={"enabled": False, "connections": [SELF_MANAGED]})
    found = integrations_of(serve(add_repo("api", API_URL), add_repo("web", WEB_URL), add_repo("ops", OPS_URL)))
    assert listed(found, "gitlab") == [("fabrikam", ["web"]), ("fabrikam/team", ["api"])]
    assert listed(found, "gitlab_enterprise") == [("platform", ["ops"])]
    (ops,) = found["gitlab_enterprise"]["connections"]
    assert (ops["kind"], ops["hostname"], ops["token"]) == ("gitlab_enterprise", "gitlab.contoso.com", "env:GL_PAT")


def test_the_log_is_read_for_a_listed_connection_with_every_switch_off(add_repo, serve):
    write_user(gitlab={"enabled": False, "connections": [TEAM]})
    integrations_view.append_log("gitlab_token_replaced", "fabrikam/team", host="gitlab.com", scopes=["api"])
    (conn,) = integrations_of(serve(add_repo("api", API_URL)))["gitlab"]["connections"]
    assert (conn["stored"], conn["scopes"]) == (True, ["api"]) and conn["checked_at"] is not None


def test_a_pinned_repository_is_served_by_no_gitlab_connection(add_repo, serve):
    write_user(gitlab={"enabled": True, "connections": [TEAM]})
    pinned = add_repo("pinned", API_URL)
    cfg, stamp = repo_context.load_stamped(configure(pinned.repo, forge={"host": "github"}))
    found = integrations_of(serve(replace(pinned, cfg=cfg, stamp=stamp), add_repo("api", API_URL)))
    assert listed(found, "gitlab") == [("fabrikam/team", ["api"])]


def test_a_user_file_that_cannot_be_read_gives_empty_lists(add_repo, serve):
    dash = serve(add_repo("api", API_URL))
    user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    found = integrations_of(dash)
    assert found["gitlab"] == OFF and found["gitlab_enterprise"] == OFF


def test_a_merge_request_url_is_a_link_only_on_its_own_host(add_repo):
    write_user(github={"enabled": False}, gitlab={"enabled": True, "connections": [TEAM]})
    ctx = add_repo("api", API_URL)
    url = "https://gitlab.com/fabrikam/team/api/-/merge_requests/7"
    assert views._pr_link({"pr_url": url}, ctx.repo, ctx.cfg) == url
    other = url.replace("gitlab.com", "gitlab.example.org")
    assert views._pr_link({"pr_url": other}, ctx.repo, ctx.cfg) is None


STATUS = """
import sys
sys.path.insert(0, sys.argv[1])
from agentflow import integrations, integrations_view
found = integrations_view.live_status(integrations.Switches(False, False), [])
loaded = [name for name in ("gitlab_auth", "gitlab_http") if "agentflow." + name in sys.modules]
print("RESULT", len(found["gitlab"]["connections"]), len(found["gitlab_enterprise"]["connections"]), loaded)
"""


def test_status_loads_no_gitlab_client():
    write_user(gitlab={"enabled": False, "connections": [TEAM]},
               gitlab_enterprise={"enabled": False, "connections": [SELF_MANAGED]})
    done = subprocess.run([sys.executable, "-c", STATUS, str(ROOT)], capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip().splitlines()[-1] == "RESULT 1 1 []"


# --------------------------------------------------------------------------- the two routes (P2)

SENTINEL = "GL-SENTINEL-TOKEN-5e8b"
TEST, REMOVE = "/api/user-config/gitlab/test", "/api/user-config/gitlab/remove"
SELF = "/api/v4/personal_access_tokens/self"
PROJECT = "/api/v4/projects/fabrikam%2Fteam%2Fapi"
DESCRIPTION = {"id": 1, "user_id": 7, "scopes": ["api"], "active": True, "revoked": False, "expires_at": None}
FILE_GROUP = {"path": "fabrikam", "token": "file"}
FILE_TEAM = {"path": "fabrikam/team", "token": "file"}
REFUSED_ENTRY = {"path": "../nope", "token": "file"}
ASK = {"kind": "gitlab", "hostname": "gitlab.com", "path": "fabrikam"}
LABELS = {"gitlab": "GitLab", "gitlab_enterprise": "GitLab Enterprise"}
HOSTS = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.contoso.com"}


def connection(entry: dict, kind: str = "gitlab") -> integrations_gitlab.GitLabConnection:
    hostname = {"hostname": HOSTS[kind]} if kind == "gitlab_enterprise" else {}
    (found,), _ = integrations_gitlab.parse_connections(kind, [{**hostname, **entry}])
    return found


def stored(entry: dict) -> bool:
    return gitlab_auth.token_file(connection(entry)).exists()


def user_text() -> str:
    path = user_config_file()
    return path.read_text(encoding="utf-8", errors="replace") if path.exists() else ""


def log_lines() -> list[dict]:
    path = integrations_view.log_path()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


@dataclass
class Panel:
    dash: object
    fake: FakeGitLab
    capsys: object

    def post(self, route: str, body: dict, **kw) -> tuple[int, dict | None]:
        """A POST, after which the reply, the user file, `integrations.log` and the output are searched for the
        token."""
        status, _, raw = self.dash.post(route, body, **kw)
        shown = self.capsys.readouterr()
        log = json.dumps(log_lines())
        for text in (raw.decode("utf-8"), user_text(), log, shown.out, shown.err):
            assert SENTINEL not in text
        return status, json.loads(raw) if raw else None

    def sha(self) -> str:
        return json.loads(self.dash.get("/api/user-config")[2])["sha256"]

    def remove(self, path: str = "fabrikam", kind: str = "gitlab", **over) -> tuple[int, dict]:
        body = {"base_sha256": self.sha(), "kind": kind, "hostname": HOSTS[kind], "path": path, "confirm": True, **over}
        return self.post(REMOVE, body)

    def answers(self, path: str, status: int, body: object = None) -> None:
        self.fake._replies.pop(("GET", path), None)
        self.fake.reply("GET", path, status, body)


@pytest.fixture
def panel(add_repo, serve, monkeypatch, capsys):
    gitlab_auth._CACHE.clear()
    with FakeGitLab() as fake:
        for name, value in fake_gitlab.env(fake).items():
            monkeypatch.setenv(name, value)
        fake.reply("GET", SELF, 200, DESCRIPTION)
        fake.reply("GET", "/api/v4/version", 200, {"version": "17.5.1"})
        fake.reply("GET", PROJECT, 200, {"permissions": {"project_access": {"access_level": 30}}})
        monkeypatch.setattr(doctor_gitlab, "connect_git_row",
                            lambda repo, conn, token: Check("gitlab git auth", "ok", "git reads origin"))
        yield Panel(serve(add_repo("api", API_URL)), fake, capsys)
    gitlab_auth._CACHE.clear()


def listing(*entries: dict, enabled: bool = True, token: bool = True, kind: str = "gitlab") -> None:
    """The user file with `entries` under `kind`, and the sentinel stored for each valid `file` one."""
    extra = {"hostname": HOSTS[kind]} if kind == "gitlab_enterprise" else {}
    written = [{**extra, **entry} for entry in entries]
    write_user(**{kind: {"enabled": enabled, "connections": written}})
    if token:
        for conn in integrations_gitlab.parse_connections(kind, written)[0]:
            if conn.token == "file":
                gitlab_auth.store(conn, SENTINEL)


def paths_listed(kind: str = "gitlab") -> list[str]:
    return [entry["path"] for entry in yaml.safe_load(user_text())[kind].get("connections", [])]


def test_test_answers_the_rows_and_logs_one_line(panel):
    listing(FILE_TEAM)
    status, answer = panel.post(TEST, {**ASK, "path": "Fabrikam/Team", "hostname": "GitLab.com"})
    assert status == 200 and answer["ok"] is True and set(answer) == {"ok", "checks"}
    assert [(row["name"], row["status"]) for row in answer["checks"]] == [
        ("gitlab token valid", "ok"), ("gitlab scopes", "ok"), ("gitlab version", "ok"), ("gitlab project", "ok"),
        ("gitlab git auth", "ok")]
    assert all(set(row) == {"name", "status", "detail", "fix"} for row in answer["checks"])
    assert answer["checks"][3]["detail"].startswith("fabrikam/team/api: ")
    (line,) = log_lines()
    assert (line["event"], line["org"], line["host"]) == ("gitlab_connection_tested", "fabrikam/team", "gitlab.com")
    assert line["ok"] is True and line["scopes"] == ["api"]


def test_a_failed_check_logs_ok_false(panel):
    listing(FILE_TEAM)
    panel.answers(SELF, 401)
    status, answer = panel.post(TEST, {**ASK, "path": "fabrikam/team"})
    assert status == 200 and answer["ok"] is False
    (line,) = log_lines()
    assert line["event"] == "gitlab_connection_tested" and line["ok"] is False and line["scopes"] is None


def test_an_unreadable_stored_token_is_one_row_and_no_line(panel):
    listing(FILE_TEAM, token=False)
    status, answer = panel.post(TEST, {**ASK, "path": "fabrikam/team"})
    assert status == 200 and answer["ok"] is False
    (row,) = answer["checks"]
    assert (row["name"], row["status"]) == ("gitlab token", "fail") and row["fix"]
    assert log_lines() == [] and panel.fake.requests == []


def test_test_with_the_switch_off_reads_nothing(panel, monkeypatch):
    listing(FILE_TEAM, enabled=False)
    read: list[object] = []
    monkeypatch.setattr(gitlab_auth, "token", read.append)
    assert panel.post(TEST, {**ASK, "path": "fabrikam/team"}) == (
        409, {"error": "GitLab is off; press Connect to check the connection"})
    assert panel.fake.requests == [] and read == [] and log_lines() == []


def test_remove_drops_the_entry_then_the_token(panel, monkeypatch):
    listing(FILE_GROUP, FILE_TEAM)
    real = gitlab_auth.forget
    seen: list[list[str]] = []

    def forget(conn):
        seen.append(paths_listed())
        return real(conn)

    monkeypatch.setattr(gitlab_auth, "forget", forget)
    status, answer = panel.remove("fabrikam/team")
    assert status == 200 and answer["ok"] is True and answer["token_forgotten"] is True and "error" not in answer
    assert answer["sha256"] == panel.sha() and set(answer) == {"ok", "sha256", "restart", "rescanned",
                                                               "token_forgotten"}
    assert seen == [["fabrikam"]] and paths_listed() == ["fabrikam"]
    assert not stored(FILE_TEAM) and stored(FILE_GROUP)
    (line,) = log_lines()
    assert (line["event"], line["org"], line["host"]) == ("gitlab_token_removed", "fabrikam/team", "gitlab.com")
    assert panel.remove("fabrikam/team")[0] == 400  # it is no longer listed


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
def test_remove_works_with_the_switch_off(kind, panel):
    listing(FILE_GROUP, enabled=False, kind=kind)
    status, answer = panel.remove(kind=kind)
    assert status == 200 and answer["token_forgotten"] is True and paths_listed(kind) == []


def test_remove_of_an_env_connection(panel):
    listing({"path": "fabrikam", "token": "env:GL_PAT"}, enabled=False)
    status, answer = panel.remove()
    assert status == 200 and answer["token_forgotten"] is False and "error" not in answer
    assert paths_listed() == [] and log_lines() == []


def test_remove_when_the_token_cannot_be_forgotten(panel, monkeypatch):
    listing(FILE_GROUP, enabled=False)

    def forget(conn):
        raise gitlab_auth.GitLabAuthError("tool_failed", "unlock the keychain", "the keychain tool failed")

    monkeypatch.setattr(gitlab_auth, "forget", forget)
    status, answer = panel.remove()
    assert status == 200 and answer["token_forgotten"] is False and answer["error"] == "unlock the keychain"
    assert paths_listed() == [] and log_lines() == []


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
@pytest.mark.parametrize("beside", [(), (REFUSED_ENTRY,)])
def test_the_last_valid_connection_stays_while_on(kind, beside, panel):
    listing(FILE_GROUP, *beside, kind=kind)
    before = user_text()
    assert panel.remove(kind=kind) == (
        409, {"error": f"Turn {LABELS[kind]} off first, or add another connection."})
    assert user_text() == before
    assert gitlab_auth.token_file(connection(FILE_GROUP, kind)).exists()


def test_remove_leaves_a_refused_entry_as_written(panel):
    # the user save takes no list that holds a refused entry, so the developer repairs the file first
    listing(FILE_GROUP, REFUSED_ENTRY, FILE_TEAM)
    before = user_text()
    status, answer = panel.remove("fabrikam/team")
    assert status == 400 and answer["error"].startswith("gitlab.connections[1].path ")
    assert user_text() == before and stored(FILE_TEAM) and stored(FILE_GROUP) and log_lines() == []


def test_a_stale_hash_forgets_nothing(panel):
    listing(FILE_GROUP, FILE_TEAM)
    before = user_text()
    status, _ = panel.remove("fabrikam/team", base_sha256="0" * 64)
    assert status == 409 and user_text() == before and stored(FILE_TEAM) and log_lines() == []


@pytest.mark.parametrize("path, other", [("fabrikam", "fabrikam/team"), ("fabrikam/team", "fabrikam")])
def test_remove_and_test_take_the_exact_path(path, other, panel):
    listing(FILE_GROUP, FILE_TEAM)
    assert panel.post(TEST, {**ASK, "path": path})[0] == 200
    assert [line["org"] for line in log_lines()] == [path]
    assert panel.remove(path)[0] == 200
    assert paths_listed() == [other]
    assert stored({"path": other, "token": "file"}) and not stored({"path": path, "token": "file"})


def test_a_path_under_a_listed_group_is_not_listed(panel):
    listing(FILE_GROUP, enabled=False)
    refusal = (400, {"error": "no GitLab connection in your user config has that hostname and path"})
    assert panel.remove("fabrikam/team") == refusal
    listing(FILE_GROUP)
    assert panel.post(TEST, {**ASK, "path": "fabrikam/team"}) == refusal
    assert stored(FILE_GROUP) and panel.fake.requests == []


NOT_LISTED = "no GitLab connection in your user config has that hostname and path"
NOT_GITLAB = "that is not a GitLab hostname and path"
OFF_TEXT = "GitLab is off; press Connect to check the connection"
FAULTY = [  # each body has two faults of P2's order, and answers the earlier one
    ("on", REMOVE, {**ASK, "base_sha256": "0" * 64, "extra": 1}, 400, "the body has a key this route does not take"),
    ("on", REMOVE, {**ASK, "kind": "github", "base_sha256": "0" * 64}, 400, integrations_view.NEEDS_CONFIRM),
    ("on", REMOVE, {**ASK, "kind": "github", "path": "../x", "base_sha256": "0" * 64, "confirm": True}, 400,
     "kind must be gitlab or gitlab_enterprise"),
    ("off", TEST, {**ASK, "path": "../x"}, 400, NOT_GITLAB),
    ("off", TEST, {**ASK, "hostname": "gitlab.contoso.com"}, 400, NOT_GITLAB),
    ("unreadable", TEST, ASK, 409, OFF_TEXT),
    ("unreadable", REMOVE, {**ASK, "path": "contoso", "base_sha256": "0" * 64, "confirm": True}, 400,
     integrations_view.USER_FILE_UNREADABLE),
    ("on", REMOVE, {**ASK, "path": "contoso", "base_sha256": "0" * 64, "confirm": True}, 400, NOT_LISTED),
]


@pytest.mark.parametrize("state, route, body, status, text", FAULTY)
def test_the_refusals_answer_in_their_order(state, route, body, status, text, panel):
    listing(FILE_GROUP, enabled=state != "off")
    if state == "unreadable":
        user_config_file().write_text("gitlab: [unclosed\n", encoding="utf-8")
    assert panel.post(route, body) == (status, {"error": text})
    assert panel.fake.requests == []


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
def test_the_texts_name_the_kind(kind, panel):
    ask = {"kind": kind, "hostname": HOSTS[kind], "path": "fabrikam"}
    listing(FILE_GROUP, enabled=False, kind=kind)
    label = LABELS[kind]
    assert panel.post(TEST, ask) == (409, {"error": f"{label} is off; press Connect to check the connection"})
    assert panel.remove("contoso", kind=kind) == (
        400, {"error": f"no {label} connection in your user config has that hostname and path"})
    listing(FILE_GROUP, kind=kind)
    assert panel.remove(kind=kind) == (409, {"error": f"Turn {label} off first, or add another connection."})


def test_there_is_no_token_route(panel):
    body = {**ASK, "token": "x"}
    assert panel.post("/api/user-config/gitlab/token", body) == panel.post("/api/user-config/gitlab/nope", body)


CONNECT = "/api/user-config/connect"
SAVE = "/api/user-config/save"


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
def test_connect_then_turn_the_switch_off_and_on_again(kind, panel):
    panel.answers("/api/v4/projects/fabrikam%2Fteam", 404)
    panel.answers("/api/v4/groups/fabrikam%2Fteam/projects", 200, [{"id": 1}])
    body = {"base_sha256": panel.sha(), "kind": kind, "hostname": HOSTS[kind], "organizations": ["fabrikam/team"],
            "sign_in": "token", "token": SENTINEL, "store": "file"}

    status, answer = panel.post(CONNECT, body)

    assert status == 200 and answer["ok"] is True, answer
    assert answer["connected"] == [f"{HOSTS[kind]}/fabrikam/team"]
    assert answer["ready"] == (["api"] if kind == "gitlab" else [])
    assert yaml.safe_load(user_text())[kind]["enabled"] is True
    for on in (False, True):  # the plain save, which the page's toggle uses; the log still allows the turn-on
        changes = [{"key": [kind, "enabled"], "value": on}]
        status, answer = panel.post(SAVE, {"base_sha256": panel.sha(), "changes": changes})
        assert status == 200, answer
        assert yaml.safe_load(user_text())[kind]["enabled"] is on


@pytest.mark.parametrize("kind", ["gitlab", "gitlab_enterprise"])
@pytest.mark.parametrize("tool, asked", [(None, {"store": "keychain"}),  # native Windows
                                         ("no-such-keychain-tool", {})])  # Linux without `secret-tool`, no store named
def test_connect_with_no_usable_keychain_offers_the_file(kind, tool, asked, panel, monkeypatch):
    panel.answers("/api/v4/projects/fabrikam%2Fteam", 404)
    panel.answers("/api/v4/groups/fabrikam%2Fteam/projects", 200, [{"id": 1}])
    monkeypatch.setattr(token_store, "keychain_tool", lambda platform=None: tool)
    body = {"base_sha256": panel.sha(), "kind": kind, "hostname": HOSTS[kind], "organizations": ["fabrikam/team"],
            "sign_in": "token", "token": SENTINEL, **asked}

    status, answer = panel.post(CONNECT, body)

    assert status == 200 and answer["ok"] is False, answer
    row = answer["checks"][-1]
    assert (row["organization"], row["name"], row["status"], row["action"]) == (
        "fabrikam/team", "gitlab token store", "fail", "use_file")
    assert row["fix"] and user_text() == ""


def test_a_connect_body_over_the_limit_is_400(panel):
    body = {"base_sha256": panel.sha(), "kind": "gitlab", "hostname": "gitlab.com",
            "organizations": ["fabrikam"], "sign_in": "token", "token": SENTINEL, "check_project": "x" * 4100}

    assert panel.post(CONNECT, body) == (400, {"error": "the body must be at most 4096 bytes"})
    assert panel.fake.requests == []


@pytest.mark.parametrize("route", [TEST, REMOVE])
def test_the_routes_need_the_page_token_and_same_site(route, panel):
    listing(FILE_GROUP)
    body = {**ASK, "base_sha256": "0" * 64, "confirm": True} if route == REMOVE else ASK
    assert panel.post(route, body, token=None)[0] == 403
    assert panel.post(route, body, token="wrong")[0] == 403
    assert panel.post(route, body, headers={"Origin": "https://evil.example"})[0] == 403
    assert panel.post(route, body, headers={"Origin": "null"})[0] == 403
    assert panel.fake.requests == []
