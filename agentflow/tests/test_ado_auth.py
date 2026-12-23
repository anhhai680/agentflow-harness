"""Tests for `ado_auth.py`: where an Azure DevOps token comes from, how it is stored and forgotten, and the git
header. The keychain tools are the fakes in `tests/bin` (`security`, `secret-tool`); `HOME` is a temp folder."""

from __future__ import annotations

import base64
import json
import os
import stat
import subprocess
import sys
import threading
from pathlib import Path

import fake_az
import pytest
from fake_ado import AZ_SENTINEL, AZ_SENTINEL2

from agentflow import ado_auth, integrations, token_store
from agentflow.ado_auth import AdoAuthError

BIN = Path(__file__).parent / "bin"
PAT = "AZDO" + "xY7q" * 20  # 84 ASCII letters and digits, a new-format PAT's shape
PAT2 = "AZDO" + "pQ3z" * 20
KINDS = (
    "missing",
    "empty",
    "malformed",
    "refused_file",
    "no_tool",
    "tool_failed",
    "env_source",
    "no_az",
    "az_failed",
    "az_reply",
    "az_source",
)


def conn(url: str = "https://dev.azure.com/contoso", token: str = "keychain", git_auth: str = "credential_manager"):
    found, errors = integrations.parse_connections([{"url": url, "token": token, "git_auth": git_auth}])
    assert not errors
    return found[0]


def conns(*entries: dict) -> list:
    found, errors = integrations.parse_connections(list(entries))
    assert not errors
    return found


def calls(home: Path) -> list[dict]:
    log = home / ".fake-keychain" / "calls.jsonl"
    return [json.loads(line) for line in log.read_text().splitlines()] if log.exists() else []


def clean(exc: AdoAuthError, *secrets: str) -> None:
    """The error's text, fix, repr and args name no value."""
    assert exc.kind in KINDS
    for secret in secrets:
        for shown in (str(exc), exc.fix, repr(exc), repr(exc.args)):
            assert secret not in shown
            assert "\r" not in shown


@pytest.fixture
def home(tmp_path, monkeypatch):
    folder = tmp_path / "home"
    folder.mkdir()
    monkeypatch.setenv("HOME", str(folder))
    path = os.pathsep.join([str(BIN), str(Path(sys.executable).parent), "/usr/bin", "/bin"])
    monkeypatch.setenv("PATH", path)
    monkeypatch.delenv("AZURE_DEVOPS_EXT_PAT", raising=False)
    return folder


@pytest.fixture
def macos(home, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    return home


@pytest.fixture
def linux(home, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "linux")
    return home


def _round_trip(home: Path, tool_word: str) -> None:
    c = conn()
    ado_auth.store(c, PAT)
    assert ado_auth.token(c) == PAT
    log = calls(home)
    assert log
    for entry in log:
        assert not any(PAT in arg for arg in entry["argv"])
    stores = [entry for entry in log if entry["argv"][0] == tool_word]
    assert stores and stores[0]["stdin"] is True
    reads = log[-1]
    assert reads["stdin"] is False  # a read closes stdin


def test_keychain_round_trip_macos(macos):
    _round_trip(macos, "-i")


def test_keychain_round_trip_linux(linux):
    _round_trip(linux, "store")


def test_keychain_read_never_puts_the_org_in_the_value_position(macos):
    c = conn()
    ado_auth.store(c, PAT)
    ado_auth.token(c)
    read = calls(macos)[-1]["argv"]
    assert read == ["find-generic-password", "-s", "agentflow-ado", "-a", "contoso", "-w"]


def test_env_source(home, monkeypatch):
    c = conn(token="env:ADO_PAT")
    monkeypatch.delenv("ADO_PAT", raising=False)
    with pytest.raises(AdoAuthError) as missing:
        ado_auth.token(c)
    assert missing.value.kind == "missing"
    assert "ADO_PAT" in str(missing.value) and "contoso" in str(missing.value)
    monkeypatch.setenv("ADO_PAT", PAT)
    assert ado_auth.token(c) == PAT
    with pytest.raises(AdoAuthError) as refused:
        ado_auth.store(c, PAT)
    assert refused.value.kind == "env_source"
    clean(refused.value, PAT)
    assert calls(home) == []


@pytest.mark.parametrize(
    "bad",
    [
        "short",
        "a" * 257,
        "abc\nadd-generic-password -s x -a y -w z".ljust(30, "q"),
        "A" * 25 + "-" + "B" * 25,
        "A" * 25 + " " + "B" * 25,
        "A" * 24 + "é" * 2,
        "٣" * 30,  # Arabic-Indic digits are not ASCII digits
        "A" * 29 + "\n",
    ],
)
@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_store_refuses_bad_pats(home, monkeypatch, bad, platform):
    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.store(conn(), bad)
    assert raised.value.kind == "malformed"
    clean(raised.value, bad)
    assert not (home / ".fake-keychain" / "calls.jsonl").exists()


def test_store_refuses_a_bad_pat_before_any_file(home):
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.store(conn(token="file"), "short")
    assert raised.value.kind == "malformed"
    assert not ado_auth.token_file("contoso").parent.exists()


def test_file_source(home):
    c = conn(token="file")
    path = ado_auth.token_file("contoso")
    assert path == ado_auth.pack.user_state_root() / "secrets" / "ado-contoso.token"
    ado_auth.store(c, PAT)
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert stat.S_IMODE(path.parent.stat().st_mode) == 0o700
    assert ado_auth.token(c) == PAT
    ado_auth.store(c, PAT2)
    assert ado_auth.token(c) == PAT2
    assert stat.S_IMODE(path.stat().st_mode) == 0o600
    assert calls(home) == []


def _put(org: str, data: bytes, mode: int = 0o600) -> Path:
    path = ado_auth.token_file(org)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(data)
    path.chmod(mode)
    return path


def _symlink(org: str) -> None:
    path = ado_auth.token_file(org)
    path.parent.mkdir(parents=True, exist_ok=True)
    target = path.parent / "elsewhere"
    target.write_text(PAT + "\n")
    target.chmod(0o600)
    path.symlink_to(target)


@pytest.mark.parametrize(
    "case, kind",
    [
        ("symlink", "refused_file"),
        ("mode_0644", "refused_file"),
        ("mode_0660", "refused_file"),
        ("empty", "empty"),
        ("only_newline", "empty"),
        ("too_big", "refused_file"),
        ("two_lines", "malformed"),
        ("not_ascii", "malformed"),
        ("other_owner", "refused_file"),
        ("a_directory", "refused_file"),
    ],
)
def test_file_source_refuses(home, monkeypatch, case, kind):
    c = conn(token="file")
    if case == "symlink":
        _symlink("contoso")
    elif case == "mode_0644":
        _put("contoso", (PAT + "\n").encode(), 0o644)
    elif case == "mode_0660":
        _put("contoso", (PAT + "\n").encode(), 0o660)
    elif case == "empty":
        _put("contoso", b"")
    elif case == "only_newline":
        _put("contoso", b"\n")
    elif case == "too_big":
        _put("contoso", b"a" * 5000)
    elif case == "two_lines":
        _put("contoso", f"{PAT}\n{PAT2}\n".encode())
    elif case == "not_ascii":
        _put("contoso", (PAT + "é\n").encode())
    elif case == "other_owner":
        _put("contoso", (PAT + "\n").encode())
        uid = os.getuid()
        monkeypatch.setattr(os, "getuid", lambda: uid + 1)
    elif case == "a_directory":
        ado_auth.token_file("contoso").mkdir(parents=True)
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.token(c)
    assert raised.value.kind == kind
    clean(raised.value, PAT, PAT2)


@pytest.mark.parametrize("tail", ["\r\n", "\n\n", "\r", "\n \n"])
def test_file_source_refuses_crlf_and_blank_lines(home, tail):
    _put("contoso", (PAT + tail).encode())
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.token(conn(token="file"))
    assert raised.value.kind == "malformed"
    clean(raised.value, PAT)
    assert "one line" in raised.value.fix


def test_file_source_strips_exactly_one_trailing_newline(home):
    _put("contoso", (PAT + "\n").encode())
    assert ado_auth.token(conn(token="file")) == PAT
    _put("contoso", PAT.encode())
    assert ado_auth.token(conn(token="file")) == PAT


def test_no_fallback_between_sources(macos, monkeypatch):
    monkeypatch.setenv("AZURE_DEVOPS_EXT_PAT", PAT)
    with pytest.raises(AdoAuthError) as no_file:
        ado_auth.token(conn(token="file"))
    assert no_file.value.kind == "missing"
    _put("contoso", (PAT + "\n").encode())
    with pytest.raises(AdoAuthError) as no_entry:
        ado_auth.token(conn(token="keychain"))
    assert no_entry.value.kind == "missing"
    clean(no_file.value, PAT)
    clean(no_entry.value, PAT)
    ado_auth.store(conn(token="keychain"), PAT)  # a stored PAT is no stand-in for a missing az
    monkeypatch.setenv("PATH", str(Path(__file__).parent / "no-such-folder"))
    with pytest.raises(AdoAuthError) as no_az:
        ado_auth.token(conn(token="az_cli"))
    assert no_az.value.kind == "no_az"
    clean(no_az.value, PAT)


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_missing_tool(home, tmp_path, monkeypatch, platform):
    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    empty = tmp_path / "nothing"
    empty.mkdir()
    monkeypatch.setenv("PATH", str(empty))
    for action in (lambda: ado_auth.token(conn()), lambda: ado_auth.store(conn(), PAT)):
        with pytest.raises(AdoAuthError) as raised:
            action()
        assert raised.value.kind == "no_tool"
        clean(raised.value, PAT)
    assert calls(home) == []


def test_a_relative_path_entry_never_finds_a_tool(home, tmp_path, monkeypatch):
    """A `.` on PATH must not run a `security` planted in the working folder."""
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    planted = tmp_path / "work"
    planted.mkdir()
    tool = planted / "security"
    tool.write_text("#!/bin/sh\nexit 0\n")
    tool.chmod(0o755)
    monkeypatch.chdir(planted)
    monkeypatch.setenv("PATH", ".")
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.token(conn())
    assert raised.value.kind == "no_tool"


def test_a_failing_tool_is_tool_failed(macos, monkeypatch):
    c = conn()
    (macos / ".fake-keychain").mkdir()
    (macos / ".fake-keychain" / "fail").write_text("1")
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.token(c)
    assert raised.value.kind == "tool_failed"
    with pytest.raises(AdoAuthError) as stored:
        ado_auth.store(c, PAT)
    assert stored.value.kind == "tool_failed"
    clean(stored.value, PAT)


def test_a_keychain_value_with_odd_characters_is_malformed(macos):
    (macos / ".fake-keychain").mkdir()
    (macos / ".fake-keychain" / "agentflow-ado-contoso").write_text("ab cd\n")
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.token(conn())
    assert raised.value.kind == "malformed"
    clean(raised.value, "ab cd")


def test_an_empty_keychain_value_is_empty(linux):
    (linux / ".fake-keychain").mkdir()
    (linux / ".fake-keychain" / "agentflow-ado-contoso").write_text("")
    with pytest.raises(AdoAuthError) as raised:
        ado_auth.token(conn())
    assert raised.value.kind == "empty"


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_forget(home, monkeypatch, platform):
    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    a, b = conns(
        {"url": "https://dev.azure.com/contoso/one", "token": "keychain"},
        {"url": "https://dev.azure.com/contoso/two", "token": "keychain"},
    )
    ado_auth.store(a, PAT)
    assert ado_auth.forget(a, remaining=[b]) is False
    assert ado_auth.token(a) == PAT
    assert ado_auth.forget(a, remaining=[]) is True
    with pytest.raises(AdoAuthError) as gone:
        ado_auth.token(a)
    assert gone.value.kind == "missing"
    assert ado_auth.forget(a, remaining=[]) is False  # nothing left to remove


def test_forget_keeps_only_for_the_same_organization_and_source(macos):
    a, other_source, other_org = conns(
        {"url": "https://dev.azure.com/contoso/one", "token": "keychain"},
        {"url": "https://dev.azure.com/contoso/two", "token": "file"},
        {"url": "https://dev.azure.com/fabrikam/one", "token": "keychain"},
    )
    ado_auth.store(a, PAT)
    assert ado_auth.forget(a, remaining=[other_source, other_org]) is True


def test_forget_file_and_env(home, monkeypatch):
    f = conn(token="file")
    ado_auth.store(f, PAT)
    assert ado_auth.forget(f, remaining=[]) is True
    assert not ado_auth.token_file("contoso").exists()
    assert ado_auth.forget(f, remaining=[]) is False
    monkeypatch.setenv("ADO_PAT", PAT)
    e = conn(token="env:ADO_PAT")
    assert ado_auth.forget(e, remaining=[]) is False
    assert os.environ["ADO_PAT"] == PAT
    assert calls(home) == []


def test_forget_never_follows_a_symlink(home, tmp_path):
    outside = tmp_path / "outside.txt"
    outside.write_text("keep me")
    path = ado_auth.token_file("contoso")
    path.parent.mkdir(parents=True)
    path.symlink_to(outside)
    assert ado_auth.forget(conn(token="file"), remaining=[]) is True
    assert outside.read_text() == "keep me"
    assert not path.is_symlink()


def test_git_env():
    expected = "Authorization: Basic " + base64.b64encode(b":tok").decode()
    assert ado_auth.git_env(conn(), "tok") == {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_0": expected,
    }
    legacy = conn("https://contoso.visualstudio.com")
    env = ado_auth.git_env(legacy, "tok")
    assert env["GIT_CONFIG_KEY_0"] == "http.https://contoso.visualstudio.com/.extraheader"
    assert set(env) == {"GIT_CONFIG_COUNT", "GIT_CONFIG_KEY_0", "GIT_CONFIG_VALUE_0"}


def test_git_env_az_cli_is_bearer():
    env = ado_auth.git_env(az_conn(), AZ_SENTINEL)
    assert env == {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_0": f"Authorization: Bearer {AZ_SENTINEL}",
    }


def test_git_env_index_zero_is_unchanged():
    assert ado_auth.git_env(conn(), "t") == ado_auth.git_env(conn(), "t", 0)
    assert ado_auth.git_env(conn(), "t") == {
        "GIT_CONFIG_COUNT": "1",
        "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_0": "Authorization: Basic " + base64.b64encode(b":t").decode(),
    }


def test_git_env_index():
    env = ado_auth.git_env(conn(), "t", 2)
    assert env == {
        "GIT_CONFIG_COUNT": "3",
        "GIT_CONFIG_KEY_2": "http.https://dev.azure.com/contoso/.extraheader",
        "GIT_CONFIG_VALUE_2": "Authorization: Basic " + base64.b64encode(b":t").decode(),
    }
    assert "GIT_CONFIG_KEY_0" not in env and "GIT_CONFIG_VALUE_0" not in env


def test_errors_hold_no_token(home, monkeypatch):
    """Every way `token` and `store` refuse, with the PAT put where the error could echo it."""
    raised: list[AdoAuthError] = []

    def collect(action) -> None:
        with pytest.raises(AdoAuthError) as caught:
            action()
        raised.append(caught.value)

    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    collect(lambda: ado_auth.store(conn(), PAT + "-"))
    collect(lambda: ado_auth.store(conn(token="env:ADO_PAT"), PAT))
    monkeypatch.setenv("ADO_PAT", PAT + " tail")
    collect(lambda: ado_auth.token(conn(token="env:ADO_PAT")))
    monkeypatch.setenv("ADO_PAT", "")
    collect(lambda: ado_auth.token(conn(token="env:ADO_PAT")))
    _put("contoso", (PAT + "\r\n").encode())
    collect(lambda: ado_auth.token(conn(token="file")))
    _put("contoso", (PAT + "\n").encode(), 0o644)
    collect(lambda: ado_auth.token(conn(token="file")))
    monkeypatch.setenv("PATH", str(Path(__file__).parent / "no-such-folder"))
    collect(lambda: ado_auth.token(conn(token="az_cli")))
    collect(lambda: ado_auth.store(conn(token="az_cli"), PAT))
    for exc in raised:
        clean(exc, PAT)
        assert "contoso" in str(exc) and "contoso" in exc.fix
    assert {exc.kind for exc in raised} == {"malformed", "env_source", "empty", "refused_file", "no_az", "az_source"}


# --- token: az_cli (issue-163, slice A9) ---

AZ_RESOURCE = "499b84ac-1321-427f-aa17-267ca6975798"
GOOD = {"accessToken": AZ_SENTINEL, "tokenType": "Bearer", "expires_on": 1_900_003_600}


@pytest.fixture
def az(home, tmp_path, monkeypatch):
    return fake_az.install(monkeypatch, tmp_path / "azcfg")


def az_conn(org: str = "contoso"):
    return conn(url=f"https://dev.azure.com/{org}", token="az_cli")


def fetches(az) -> list[dict]:
    return [entry for entry in az.calls() if "get-access-token" in entry["argv"]]


def reply(token: str, expires_on: int | None) -> dict:
    return {"reply": {"accessToken": token, "tokenType": "Bearer", "expires_on": expires_on}}


@pytest.mark.parametrize(
    "body, want",
    [
        (GOOD, ("tok", 1_900_003_600)),
        ({**GOOD, "expires_on": "1900003600"}, ("tok", 1_900_003_600)),
        ({k: v for k, v in GOOD.items() if k != "expires_on"}, ("tok", None)),
        ({**GOOD, "expires_on": True}, ("tok", None)),
        ({**GOOD, "expires_on": 1.9e9}, ("tok", None)),
        ({**GOOD, "expires_on": -5}, ("tok", None)),
        ({**GOOD, "expires_on": "1900003600123"}, ("tok", None)),  # 13 digits
        ({**GOOD, "expires_on": "１９００"}, ("tok", None)),  # non-ASCII digits
        ({"accessToken": AZ_SENTINEL, "expiresOn": "2030-01-01 10:00:00.000000"}, ("tok", None)),
        ({**GOOD, "tokenType": "PAT"}, None),
        ({**GOOD, "accessToken": "a.b+c.d"}, None),
        ({**GOOD, "accessToken": "a.b/c.d"}, None),
        ({**GOOD, "accessToken": "a.b=.d"}, None),
        ({**GOOD, "accessToken": "a.b c.d"}, None),
        ({**GOOD, "accessToken": "a.b\nc.d"}, None),
        ({**GOOD, "accessToken": "a.bé.d"}, None),
        ({**GOOD, "accessToken": "a.b"}, None),
        ({**GOOD, "accessToken": "a.b.c.d"}, None),
        ({**GOOD, "accessToken": "a..d"}, None),
        ({**GOOD, "accessToken": "a" * 8192 + "." + "b" * 8190 + ".c"}, None),  # 16 385 characters, each part in range
        ([GOOD], None),
        ({**GOOD, "accessToken": 7}, None),
    ],
)
def test_parse_az_table(body, want):
    found = ado_auth.parse_az(json.dumps(body).encode())
    if want is None:
        assert found is None
    else:
        assert found is not None
        assert found.token == AZ_SENTINEL and found.expires_on == want[1]


def test_parse_az_refuses_non_json_too_big_and_too_deep():
    assert ado_auth.parse_az(b"not json") is None
    assert ado_auth.parse_az(b" " * 65537) is None
    assert ado_auth.parse_az(b"[" * 100_000) is None
    assert ado_auth.parse_az(b"[" * 60_000) is None  # within the size limit, too deep for the parser
    assert ado_auth.parse_az(b"\xff\xfe{}") is None


def test_parse_az_accepts_surrounding_whitespace():
    found = ado_auth.parse_az(b"\n  " + json.dumps(GOOD).encode() + b"\n")
    assert found is not None and found.token == AZ_SENTINEL


def test_az_token_repr_hides_the_token():
    found = ado_auth.parse_az(json.dumps(GOOD).encode())
    assert found is not None
    assert AZ_SENTINEL not in repr(found)


def test_token_runs_the_fixed_command_with_the_allow_listed_env(az, monkeypatch):
    for name, value in (
        ("AGENTFLOW_RUN", "x"),
        ("AGENTFLOW_ADO_TEST_PAT", "y"),
        ("HTTPS_PROXY", "http://proxy.invalid:3128"),
        ("SECRET_X", "z"),
    ):
        monkeypatch.setenv(name, value)
    assert ado_auth.token(az_conn()) == AZ_SENTINEL
    (entry,) = az.calls()
    assert entry["argv"][1:] == ["account", "get-access-token", "--resource", AZ_RESOURCE, "--output", "json"]
    assert os.path.isabs(entry["argv"][0])
    own = set(entry["env"]) - {"__CF_USER_TEXT_ENCODING"}  # macOS adds this one to every process it starts
    assert own <= set(ado_auth.AZ_ENV_NAMES)
    assert {"HTTPS_PROXY", "AZURE_CONFIG_DIR"} <= set(entry["env"])
    assert not any(name.startswith("AGENTFLOW") for name in entry["env"])


def test_token_is_reused_while_fresh(az):
    c = az_conn()
    assert [ado_auth.token(c) for _ in range(5)] == [AZ_SENTINEL] * 5
    assert len(fetches(az)) == 1


def test_token_is_fetched_again_at_expires_on_minus_300(az):
    c = az_conn()
    az.script([reply(AZ_SENTINEL, 1_900_003_600), reply(AZ_SENTINEL2, 1_900_007_200)])
    az.at(1_900_003_299.0)
    assert ado_auth.token(c) == AZ_SENTINEL
    assert ado_auth.token(c) == AZ_SENTINEL
    assert len(fetches(az)) == 1
    az.at(1_900_003_300.0)
    assert ado_auth.token(c) == AZ_SENTINEL2
    assert len(fetches(az)) == 2


def test_a_token_without_expires_on_is_never_kept(az):
    c = az_conn()
    az.script([{"reply": {"accessToken": AZ_SENTINEL, "tokenType": "Bearer"}}])
    assert ado_auth.token(c) == AZ_SENTINEL
    assert ado_auth.token(c) == AZ_SENTINEL
    assert len(fetches(az)) == 2
    assert ado_auth.last_expiry_known(c) is False
    assert ado_auth._KEPT == {}


def test_last_expiry_known(az):
    c = az_conn()
    assert ado_auth.last_expiry_known(c) is None
    ado_auth.token(c)
    assert ado_auth.last_expiry_known(c) is True
    ado_auth.drop_cached(c, AZ_SENTINEL)
    az.script([{"exit": 1}])
    with pytest.raises(AdoAuthError):
        ado_auth.token(c)
    assert ado_auth.last_expiry_known(c) is True  # a failed fetch changes nothing


def test_a_token_near_expiry_is_used_and_fetched_again(az):
    c = az_conn()
    az.script([reply(AZ_SENTINEL, 1_900_000_060), reply(AZ_SENTINEL2, 1_900_003_600)])
    assert ado_auth.token(c) == AZ_SENTINEL
    assert ado_auth.token(c) == AZ_SENTINEL2
    assert len(fetches(az)) == 2


def test_tokens_are_kept_per_organization(az):
    contoso, fabrikam = az_conn("contoso"), az_conn("fabrikam")
    az.script([reply(AZ_SENTINEL, 1_900_003_600), reply(AZ_SENTINEL2, 1_900_003_600)])
    assert ado_auth.token(contoso) == AZ_SENTINEL
    assert ado_auth.token(fabrikam) == AZ_SENTINEL2
    assert ado_auth.token(contoso) == AZ_SENTINEL and ado_auth.token(fabrikam) == AZ_SENTINEL2
    assert len(fetches(az)) == 2
    ado_auth.drop_cached(contoso, AZ_SENTINEL)
    assert ado_auth.token(fabrikam) == AZ_SENTINEL2
    assert len(fetches(az)) == 2  # fabrikam's token survived
    ado_auth.token(contoso)
    assert len(fetches(az)) == 3


def test_drop_cached_only_the_same_token(az, macos):
    c = az_conn()
    az.script([reply(AZ_SENTINEL, 1_900_003_600), reply(AZ_SENTINEL2, 1_900_003_600)])
    assert ado_auth.token(c) == AZ_SENTINEL
    ado_auth.drop_cached(c, AZ_SENTINEL2)  # a call that failed with another token
    assert ado_auth.token(c) == AZ_SENTINEL
    assert len(fetches(az)) == 1
    ado_auth.drop_cached(conn(), AZ_SENTINEL)  # a keychain connection of the same organization
    assert ado_auth.token(c) == AZ_SENTINEL
    assert len(fetches(az)) == 1
    ado_auth.drop_cached(c, AZ_SENTINEL)
    assert ado_auth.token(c) == AZ_SENTINEL2
    assert len(fetches(az)) == 2


def test_az_missing_or_relative_is_no_az(home, tmp_path, monkeypatch):
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(AdoAuthError) as missing:
        ado_auth.token(az_conn())
    assert missing.value.kind == "no_az"
    assert str(missing.value) == (
        "Azure DevOps token for organization contoso (the Azure CLI sign-in): the Azure CLI (`az`) is not on PATH."
    )
    assert missing.value.fix == (
        "Install the Azure CLI (`az`) so it is on PATH, or set the connection for contoso to keychain, file or env:NAME."
    )
    planted = tmp_path / "cwd"
    planted.mkdir()
    (planted / "az").write_text("#!/bin/sh\nexit 0\n")
    (planted / "az").chmod(0o755)
    monkeypatch.chdir(planted)
    monkeypatch.setenv("PATH", ".")
    with pytest.raises(AdoAuthError) as relative:
        ado_auth.token(az_conn())
    assert relative.value.kind == "no_az"


FIXES = {
    "az_failed": (
        "Run `az login` (add `--allow-no-subscriptions` for an account with no Azure subscription, and `--tenant "
        "<the organization's tenant>` when you belong to several), then try again."
    ),
    "az_reply": "Update the Azure CLI (`az upgrade`), then run `az login`.",
}


@pytest.mark.parametrize(
    "entry, kind, timeout",
    [
        ({"exit": 1}, "az_failed", None),
        ({"sleep": 3, "reply": GOOD}, "az_failed", 1),
        ({"raw": "{}"}, "az_reply", None),
    ],
)
def test_az_failure_kinds(az, monkeypatch, entry, kind, timeout):
    if timeout:
        monkeypatch.setattr(ado_auth, "AZ_TIMEOUT_S", timeout)
    az.script([entry])
    with pytest.raises(AdoAuthError) as caught:
        ado_auth.token(az_conn())
    assert caught.value.kind == kind
    clean(caught.value, AZ_SENTINEL)
    assert caught.value.fix == FIXES[kind]
    assert "contoso" in str(caught.value) and "the Azure CLI sign-in" in str(caught.value)


def test_az_stderr_never_reaches_the_error(az):
    az.script([{"exit": 1, "stderr": AZ_SENTINEL + " ERROR: please run az login"}])
    with pytest.raises(AdoAuthError) as caught:
        ado_auth.token(az_conn())
    clean(caught.value, AZ_SENTINEL, "please run az login")


def _times_out(monkeypatch, module, output: str) -> None:
    """`module`'s `subprocess.run` times out, with `output` as what the tool had printed by then."""

    def run(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 30, output=output.encode())

    monkeypatch.setattr(module.subprocess, "run", run)


def test_a_timed_out_az_chains_nothing(az, monkeypatch):
    """A chained `TimeoutExpired` would carry `az`'s output, and so the token, into a traceback."""
    _times_out(monkeypatch, ado_auth, AZ_SENTINEL)
    with pytest.raises(AdoAuthError) as err:
        ado_auth.token(az_conn())
    assert err.value.kind == "az_failed"
    assert err.value.__cause__ is None and err.value.__context__ is None


def test_a_timed_out_keychain_tool_chains_nothing(macos, monkeypatch):
    _times_out(monkeypatch, token_store, PAT)
    with pytest.raises(AdoAuthError) as err:
        ado_auth.token(conn())
    assert err.value.kind == "tool_failed"
    assert err.value.__cause__ is None and err.value.__context__ is None


def test_two_threads_run_az_once(az):
    az.script([{"sleep": 0.5, "reply": GOOD}])
    c = az_conn()
    got: list[str] = []
    threads = [threading.Thread(target=lambda: got.append(ado_auth.token(c))) for _ in range(2)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert got == [AZ_SENTINEL, AZ_SENTINEL]
    assert len(fetches(az)) == 1


def test_az_signed_in(az, monkeypatch, tmp_path):
    c = az_conn()
    assert ado_auth.az_signed_in(c) is True
    az.script([{"reply": GOOD}], show_exit=1)
    assert ado_auth.az_signed_in(c) is False
    monkeypatch.setattr(ado_auth, "AZ_TIMEOUT_S", 1)
    az.script([{"reply": GOOD}], show_sleep=3)
    assert ado_auth.az_signed_in(c) is False
    assert fetches(az) == [] and ado_auth._KEPT == {}
    monkeypatch.setenv("PATH", str(tmp_path / "empty"))
    with pytest.raises(AdoAuthError) as missing:
        ado_auth.az_signed_in(c)
    assert missing.value.kind == "no_az"


def test_store_az_cli(az, home):
    c = az_conn()
    with pytest.raises(AdoAuthError) as bad:
        ado_auth.store(c, "short!")
    assert bad.value.kind == "malformed"
    with pytest.raises(AdoAuthError) as refused:
        ado_auth.store(c, PAT)
    assert refused.value.kind == "az_source"
    assert refused.value.fix == (
        "The connection for contoso signs in with the Azure CLI; nothing is stored. Change its token source to save a PAT."
    )
    clean(refused.value, PAT)
    assert az.calls() == [] and calls(home) == []


def test_forget_az_cli_keeps_everything(az, macos):
    ado_auth.store(conn(), PAT)
    c = az_conn()
    ado_auth.token(c)
    assert ado_auth._KEPT
    assert ado_auth.forget(c, []) is False
    assert ado_auth._KEPT == {}
    assert ado_auth.token(conn()) == PAT  # the keychain still holds the PAT


@pytest.mark.parametrize("kind", ["no_az", "az_failed", "az_reply", "az_source"])
def test_stop_text_adds_the_fix_for_an_azure_cli_error(kind):
    exc = ado_auth._error(kind, az_conn())
    assert ado_auth.stop_text(exc) == f"{exc} {exc.fix}"


def test_stop_text_is_the_message_alone_for_a_pat_error():
    exc = ado_auth._error("missing", conn())
    assert ado_auth.stop_text(exc) == str(exc)
