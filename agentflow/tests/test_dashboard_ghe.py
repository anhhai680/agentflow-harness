"""GitHub Enterprise in `GET /api/user-config` and `/api/info` (E4, C7)."""

from __future__ import annotations

import json
import os
import stat
import sys
from pathlib import Path

import pytest
import test_dashboard
import yaml
from conftest import user_config_file

from agentflow import ghe_auth, integrations_view, pack
from agentflow.integrations_view import NEEDS_CONFIRM, NOT_PASSED

GHE_REFUSED = "that is not a GitHub Enterprise hostname and organization"
GHE_NO_CONNECTION = "no GitHub Enterprise connection in your user config has that hostname and organization"
GHE_BAD_PAT = "pat must be 1 to 255 letters, digits, _ and -"
GHE_OFF_NEEDS_PAT = "GitHub Enterprise is off; paste a token to test the connection"
GHE_LAST = "Turn GitHub Enterprise off first, or add another connection."

dash = test_dashboard.dash
payload = test_dashboard.payload

USER_ON = ("github_enterprise:\n  enabled: true\n  connections:\n"
           "    - hostname: ghe.example.com\n      organization: acme\n      token: keychain\n")


@pytest.fixture
def keychain_marker(tmp_path, monkeypatch):
    """A fake `security` and `secret-tool` first on PATH: each writes a marker file when it runs."""
    marker = tmp_path / "keychain-ran"
    bin_dir = tmp_path / "fake-bin"
    bin_dir.mkdir()
    for name in ("security", "secret-tool"):
        tool = bin_dir / name
        tool.write_text(f"#!{sys.executable}\nfrom pathlib import Path\nPath({str(marker)!r}).write_text('ran')\n",
                        encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    return marker


def test_user_config_and_info_carry_github_enterprise(dash, keychain_marker):
    status, _, body = dash.get("/api/user-config")
    assert status == 200
    assert payload(body)["integrations"]["github_enterprise"] == {"enabled": False, "connections": []}
    assert payload(dash.get("/api/info")[2])["integrations"]["github_enterprise"] is False

    user_config_file().write_text(USER_ON, encoding="utf-8")
    shown = payload(dash.get("/api/user-config")[2])["integrations"]["github_enterprise"]
    assert shown == {"enabled": True, "connections": [{
        "index": 0, "hostname": "ghe.example.com", "organization": "acme", "token": "keychain", "git_auth": "token",
        "stored": False, "checked_at": None, "scopes": None, "repos": []}]}
    assert payload(dash.get("/api/info")[2])["integrations"]["github_enterprise"] is True
    assert not keychain_marker.exists()  # the status reads the log, never a keychain


# --------------------------------------------------------------------------- the three routes (E4, C11)

SENTINEL = "GHE-SENTINEL-TOKEN-9f3a7c"
HOST, ORG = "github.contoso.com", "fabrikam"
PAIR = {"hostname": HOST, "organization": ORG}
ENGINE_BIN = Path(__file__).resolve().parent / "bin"
TEST, TOKEN_ROUTE, REMOVE = ("/api/user-config/ghe/test", "/api/user-config/ghe/token", "/api/user-config/ghe/remove")


@pytest.fixture
def ghe_gh(tmp_path, monkeypatch):
    """The fake `gh` first on PATH, with a classic `repo` token, and its argv and environment logs."""
    bins = tmp_path / "ghe-gh-bin"
    bins.mkdir()
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_SCOPES", "repo")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(tmp_path / "gh-env.log"))
    monkeypatch.delenv("FAKE_GH_GHE_FAIL", raising=False)
    ghe_auth._CACHE.clear()
    yield tmp_path
    ghe_auth._CACHE.clear()


def write_ghe_user(*, enabled: bool = True, orgs: tuple[str, ...] = (ORG,), token: str = "file") -> None:
    block = {"enabled": enabled, "connections": [{"hostname": HOST, "organization": o, "token": token} for o in orgs]}
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": block}), encoding="utf-8")


def token_path(org: str = ORG) -> Path:
    return pack.user_state_root() / "secrets" / f"ghe-{HOST}-{org}.token"


def put_token(org: str = ORG, value: str = SENTINEL) -> None:
    path = token_path(org)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(value + "\n", encoding="utf-8")
    path.chmod(0o600)  # the token file is refused at any other mode


def gh_calls(tmp: Path) -> list[list[str]]:
    path = tmp / "gh.log"
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def ghe_post(dash, route: str, body) -> tuple[int, dict]:
    status, _, raw = dash.post(route, body)
    return status, payload(raw)


def ghe_log() -> list[dict]:
    path = integrations_view.log_path()
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()] if path.exists() else []


def user_sha(dash) -> str:
    return payload(dash.get("/api/user-config")[2])["sha256"]


@pytest.mark.parametrize("route", [TEST, TOKEN_ROUTE, REMOVE])
def test_ghe_routes_need_the_token_and_same_site(dash, route):
    write_ghe_user()
    body = {**PAIR, "pat": "x", "base_sha256": "0" * 64, "confirm": True}
    assert dash.post(route, body, token=None)[0] == 403
    assert dash.post(route, body, token="wrong")[0] == 403
    assert dash.post(route, body, headers={"Origin": "https://evil.example"})[0] == 403
    assert dash.post(route, body, headers={"Origin": "null"})[0] == 403


def test_ghe_routes_answer_with_ghe_off(dash, ghe_gh):
    for route in (TEST, TOKEN_ROUTE, REMOVE):
        assert dash.get(route)[0] == 404
    status, body = ghe_post(dash, TEST, {**PAIR, "pat": SENTINEL})  # no user file at all: GHE is off
    assert (status, body["ok"]) == (200, True)
    for route in ("test", "token"):  # the Azure routes that check a token are still 404 with Azure off
        assert dash.post(f"/api/user-config/azure/{route}", {"url": "https://dev.azure.com/contoso"})[0] == 404


def test_ghe_body_limits(dash):
    write_ghe_user()
    cases = [
        (b'{"hostname": "' + b"x" * 4090 + b'"}', "the body must be at most 4096 bytes"),
        (json.dumps({**PAIR, SENTINEL: 1}).encode(), "the body has a key this route does not take"),
        (json.dumps({**PAIR, "pat": 5}).encode(), "pat has the wrong type"),
        (json.dumps({"organization": ORG}).encode(), "hostname is required"),
    ]
    for raw, text in cases:
        status, _, body = dash.post(TEST, raw)
        assert (status, payload(body)) == (400, {"error": text}), text


def test_ghe_test_rows(dash, ghe_gh):
    write_ghe_user()
    status, body = ghe_post(dash, TEST, {**PAIR, "pat": SENTINEL})
    assert status == 200 and body["ok"] is True
    assert [row["name"] for row in body["checks"]] == ["ghe token valid", "ghe organization", "ghe scopes", "ghe version"]
    assert [row["status"] for row in body["checks"]] == ["ok"] * 4
    assert ghe_log() == []  # a pasted token leaves no log line
    put_token()
    status, body = ghe_post(dash, TEST, PAIR)
    assert status == 200 and body["ok"] is True
    (line,) = ghe_log()
    assert {k: v for k, v in line.items() if k != "at"} == {
        "event": "ghe_connection_tested", "org": ORG, "host": HOST, "ok": True, "scopes": ["repo"]}
    envs = [json.loads(row) for row in (ghe_gh / "gh-env.log").read_text(encoding="utf-8").splitlines()]
    assert envs and all(env["GH_HOST"] == HOST for env in envs)


def test_ghe_test_a_failing_scope_is_logged_empty(dash, ghe_gh, monkeypatch):
    write_ghe_user()
    put_token()
    monkeypatch.setenv("FAKE_GH_SCOPES", "read:org")
    status, body = ghe_post(dash, TEST, PAIR)
    assert status == 200 and body["ok"] is False
    assert [line["scopes"] for line in ghe_log()] == [[]]


def test_ghe_test_a_missing_token_is_a_failed_row(dash, ghe_gh):
    write_ghe_user()
    status, body = ghe_post(dash, TEST, PAIR)  # nothing stored
    assert status == 200 and body["ok"] is False
    assert [(row["name"], row["status"]) for row in body["checks"]] == [("ghe token", "fail")]
    assert gh_calls(ghe_gh) == [] and ghe_log() == []


@pytest.mark.parametrize("body, on, text", [
    ({"hostname": "github.com", "organization": ORG, "pat": SENTINEL}, True, GHE_REFUSED),
    ({"hostname": "github.com", "organization": ORG, "pat": "not a token!"}, True, GHE_REFUSED),  # before the pat check
    ({**PAIR, "pat": "not a token!"}, True, GHE_BAD_PAT),
    ({**PAIR}, False, GHE_OFF_NEEDS_PAT),
    ({"hostname": "github.contoso.com.evil.test", "organization": ORG}, True, GHE_NO_CONNECTION),
    ({"hostname": HOST, "organization": "other"}, True, GHE_NO_CONNECTION),
])
def test_ghe_test_refusal_order(dash, ghe_gh, body, on, text):
    write_ghe_user(enabled=on)
    put_token()
    status, answer = ghe_post(dash, TEST, body)
    assert (status, answer) == (400, {"error": text})
    assert gh_calls(ghe_gh) == []


def test_ghe_test_matches_the_pair_without_case(dash, ghe_gh):
    write_ghe_user()
    put_token()
    status, body = ghe_post(dash, TEST, {"hostname": "GitHub.Contoso.COM", "organization": "FABRIKAM"})
    assert (status, body["ok"]) == (200, True)


def test_off_reads_no_source(dash, ghe_gh, keychain_marker, monkeypatch):
    monkeypatch.setenv("GHE_PAT", SENTINEL)
    user_config_file().write_text(yaml.safe_dump({"github_enterprise": {"enabled": False, "connections": [
        {**PAIR, "token": "env:GHE_PAT"}, {**PAIR, "organization": "other", "token": "keychain"}]}}), encoding="utf-8")
    for org in (ORG, "other"):
        status, body = ghe_post(dash, TEST, {"hostname": HOST, "organization": org})
        assert (status, body) == (400, {"error": GHE_OFF_NEEDS_PAT})
    assert gh_calls(ghe_gh) == [] and not keychain_marker.exists()


def test_ghe_token_stores_only_after_pass(dash, ghe_gh, monkeypatch):
    write_ghe_user()
    body = {**PAIR, "pat": SENTINEL}
    monkeypatch.setenv("FAKE_GH_GHE_FAIL", "orgs/fabrikam users/fabrikam")
    status, answer = ghe_post(dash, TOKEN_ROUTE, body)
    assert (status, answer["error"]) == (400, NOT_PASSED)
    assert [(row["name"], row["status"]) for row in answer["checks"][:2]] == [
        ("ghe token valid", "ok"), ("ghe organization", "fail")]
    assert not token_path().exists() and ghe_log() == []
    monkeypatch.delenv("FAKE_GH_GHE_FAIL")
    status, answer = ghe_post(dash, TOKEN_ROUTE, body)
    assert (status, answer["ok"], answer["stored"]) == (200, True, True)
    assert token_path().read_text(encoding="utf-8") == SENTINEL + "\n"
    (line,) = ghe_log()
    assert {k: v for k, v in line.items() if k != "at"} == {
        "event": "ghe_token_replaced", "org": ORG, "host": HOST, "scopes": ["repo"]}


def test_ghe_token_refusals(dash, ghe_gh):
    write_ghe_user()
    assert ghe_post(dash, TOKEN_ROUTE, {"hostname": "github.com", "organization": ORG, "pat": SENTINEL}) == (
        400, {"error": GHE_REFUSED})
    assert ghe_post(dash, TOKEN_ROUTE, {**PAIR, "organization": "other", "pat": SENTINEL}) == (
        400, {"error": GHE_NO_CONNECTION})
    assert ghe_post(dash, TOKEN_ROUTE, {**PAIR, "pat": "bad pat"}) == (400, {"error": GHE_BAD_PAT})
    assert dash.post(TOKEN_ROUTE, PAIR)[0] == 400  # pat is required
    assert gh_calls(ghe_gh) == []


def test_ghe_token_for_an_env_source_is_409_before_any_request(dash, ghe_gh):
    write_ghe_user(token="env:GHE_PAT")
    status, answer = ghe_post(dash, TOKEN_ROUTE, {**PAIR, "pat": SENTINEL})
    assert status == 409 and "GHE_PAT" in answer["error"] and SENTINEL not in json.dumps(answer)
    assert gh_calls(ghe_gh) == [] and ghe_log() == []


def test_ghe_remove(dash, ghe_gh):
    write_ghe_user()
    put_token()
    body = {**PAIR, "base_sha256": user_sha(dash), "confirm": True}
    assert ghe_post(dash, REMOVE, {k: v for k, v in body.items() if k != "confirm"}) == (400, {"error": NEEDS_CONFIRM})
    assert ghe_post(dash, REMOVE, {**body, "confirm": False}) == (400, {"error": NEEDS_CONFIRM})
    assert ghe_post(dash, REMOVE, {**body, "hostname": "github.com"}) == (400, {"error": GHE_REFUSED})
    assert ghe_post(dash, REMOVE, {**body, "organization": "other"}) == (400, {"error": GHE_NO_CONNECTION})
    before = user_config_file().read_bytes()
    assert ghe_post(dash, REMOVE, body) == (409, {"error": GHE_LAST})  # on, and the only connection
    assert user_config_file().read_bytes() == before and token_path().exists() and ghe_log() == []


@pytest.mark.parametrize("on, orgs", [(True, (ORG, "other")), (False, (ORG,))])
def test_ghe_remove_with_a_stale_hash_forgets_nothing(dash, ghe_gh, on, orgs):
    """The refusal comes from the save (a stale hash), not from the last-connection rule: nothing changes."""
    write_ghe_user(enabled=on, orgs=orgs)
    put_token()
    before = user_config_file().read_bytes()
    status, answer = ghe_post(dash, REMOVE, {**PAIR, "base_sha256": "0" * 64, "confirm": True})
    assert status == 409 and answer.get("error") != GHE_LAST
    assert user_config_file().read_bytes() == before and token_path().exists() and ghe_log() == []


def test_ghe_remove_one_of_two_while_on(dash, ghe_gh):
    write_ghe_user(orgs=(ORG, "other"))
    put_token()
    put_token("other", "other-token")
    status, answer = ghe_post(dash, REMOVE, {**PAIR, "base_sha256": user_sha(dash), "confirm": True})
    assert status == 200 and answer["token_forgotten"] is True
    assert not token_path().exists() and token_path("other").exists()
    saved = yaml.safe_load(user_config_file().read_text(encoding="utf-8"))["github_enterprise"]
    assert [c["organization"] for c in saved["connections"]] == ["other"]
    (line,) = ghe_log()
    assert {k: v for k, v in line.items() if k != "at"} == {"event": "ghe_token_removed", "org": ORG, "host": HOST}


def test_ghe_remove_the_last_one_while_off(dash, ghe_gh):
    write_ghe_user(enabled=False)
    put_token()
    status, answer = ghe_post(dash, REMOVE, {**PAIR, "base_sha256": user_sha(dash), "confirm": True})
    assert status == 200 and answer["token_forgotten"] is True and not token_path().exists()


def test_pasted_pat_never_leaks(dash, ghe_gh):
    write_ghe_user(orgs=(ORG, "other"))
    pat = SENTINEL
    answers = [ghe_post(dash, TEST, {**PAIR, "pat": pat})]
    answers.append(ghe_post(dash, TOKEN_ROUTE, {**PAIR, "organization": "other", "pat": pat}))  # passes
    os.environ["FAKE_GH_GHE_FAIL"] = "orgs/fabrikam users/fabrikam"
    try:
        answers.append(ghe_post(dash, TOKEN_ROUTE, {**PAIR, "pat": pat}))  # fails
    finally:
        del os.environ["FAKE_GH_GHE_FAIL"]
    answers.append(ghe_post(dash, REMOVE, {**PAIR, "base_sha256": user_sha(dash), "confirm": True}))
    assert [status for status, _ in answers] == [200, 200, 400, 200]
    assert all(pat not in json.dumps(answer) for _, answer in answers)
    assert pat not in integrations_view.log_path().read_text(encoding="utf-8")
    assert all(pat not in " ".join(call) for call in gh_calls(ghe_gh))
    root = pack.user_state_root()
    holders = [p for p in root.rglob("*") if p.is_file() and pat in p.read_text(encoding="utf-8", errors="ignore")]
    assert holders == [token_path("other")]
