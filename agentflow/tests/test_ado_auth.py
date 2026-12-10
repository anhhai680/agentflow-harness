"""Tests for `ado_auth.py`: where an Azure DevOps token comes from, how it is stored and forgotten, and the git
header. The keychain tools are the fakes in `tests/bin` (`security`, `secret-tool`); `HOME` is a temp folder."""

from __future__ import annotations

import base64
import json
import os
import stat
import sys
from pathlib import Path

import pytest

from agentflow import ado_auth, integrations
from agentflow.ado_auth import AdoAuthError

BIN = Path(__file__).parent / "bin"
PAT = "AZDO" + "xY7q" * 20  # 84 ASCII letters and digits, a new-format PAT's shape
PAT2 = "AZDO" + "pQ3z" * 20
KINDS = ("missing", "empty", "malformed", "refused_file", "no_tool", "tool_failed", "env_source")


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
    monkeypatch.setattr(ado_auth, "_platform", lambda: "darwin")
    return home


@pytest.fixture
def linux(home, monkeypatch):
    monkeypatch.setattr(ado_auth, "_platform", lambda: "linux")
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
    monkeypatch.setattr(ado_auth, "_platform", lambda: platform)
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


@pytest.mark.parametrize("platform", ["darwin", "linux"])
def test_missing_tool(home, tmp_path, monkeypatch, platform):
    monkeypatch.setattr(ado_auth, "_platform", lambda: platform)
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
    monkeypatch.setattr(ado_auth, "_platform", lambda: "darwin")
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
    monkeypatch.setattr(ado_auth, "_platform", lambda: platform)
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

    monkeypatch.setattr(ado_auth, "_platform", lambda: "darwin")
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
    for exc in raised:
        clean(exc, PAT)
        assert "contoso" in str(exc) and "contoso" in exc.fix
    assert {exc.kind for exc in raised} == {"malformed", "env_source", "empty", "refused_file"}
