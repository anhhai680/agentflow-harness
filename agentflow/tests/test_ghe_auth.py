"""`ghe_auth.py`: where a GitHub Enterprise connection's token comes from (github-enterprise spec section 4, C6)."""

from __future__ import annotations

import os
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
import yaml
from conftest import user_config_file

from agentflow import ghe_auth, pack, token_store
from agentflow.ghe_auth import GhEnterpriseAuthError
from agentflow.integrations import GheConnection

SENTINEL = "SENTINELghe0123456789"
SERVER = GheConnection(0, "github.contoso.com", "fabrikam", "env:MY_PAT", "token")
DOTCOM = GheConnection(1, "contoso.ghe.com", "fabrikam", "keychain", "token")
FILE_CONN = GheConnection(2, "github.contoso.com", "fabrikam", "file", "token")
KEYCHAIN_CONN = GheConnection(3, "github.contoso.com", "fabrikam", "keychain", "token")


@pytest.fixture(autouse=True)
def _fresh_cache():
    ghe_auth._CACHE.clear()
    yield
    ghe_auth._CACHE.clear()


def write_token_file(conn: GheConnection, text: str | bytes, mode: int = 0o600) -> Path:
    path = ghe_auth.token_file(conn)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(text if isinstance(text, bytes) else text.encode())
    os.chmod(path, mode)
    return path


def fake_tool(directory: Path, name: str, out: str = "", code: int = 0) -> Path:
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / name
    script.write_text(f"#!/bin/sh\nprintf '%s' '{out}'\nexit {code}\n")
    script.chmod(0o755)
    return script


def only_path(monkeypatch: pytest.MonkeyPatch, *directories: Path) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(str(d) for d in directories))


def recorder(monkeypatch: pytest.MonkeyPatch, stdout: bytes = b"tok\n", code: int = 0) -> list:
    calls: list = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, code, stdout, b"")

    monkeypatch.setattr(token_store.subprocess, "run", run)
    return calls


def test_token_variable():
    assert ghe_auth.token_variable("contoso.ghe.com") == "GH_TOKEN"
    assert ghe_auth.token_variable("github.contoso.com") == "GH_ENTERPRISE_TOKEN"
    assert ghe_auth.token_variable("ghe.com.evil.test") == "GH_ENTERPRISE_TOKEN"


def test_gh_env(monkeypatch):
    parent = {"GH_TOKEN": "a", "GITHUB_TOKEN": "b", "GH_ENTERPRISE_TOKEN": "c", "GITHUB_ENTERPRISE_TOKEN": "d",
              "GH_HOST": "github.com", "PATH": "/bin"}
    before = dict(parent)
    environ = dict(os.environ)
    assert ghe_auth.gh_env(SERVER, SENTINEL, parent) == {
        "PATH": "/bin", "GH_HOST": "github.contoso.com", "GH_ENTERPRISE_TOKEN": SENTINEL}
    assert ghe_auth.gh_env(DOTCOM, SENTINEL, parent) == {
        "PATH": "/bin", "GH_HOST": "contoso.ghe.com", "GH_TOKEN": SENTINEL}
    assert parent == before
    assert dict(os.environ) == environ


def test_names_and_labels():
    assert ghe_auth.account(SERVER) == "github.contoso.com/fabrikam"
    assert ghe_auth.token_file(SERVER) == pack.user_state_root() / "secrets" / "ghe-github.contoso.com-fabrikam.token"
    assert ghe_auth.source_name("keychain") == "keychain"
    assert ghe_auth.source_name("file") == "file"
    assert ghe_auth.source_name("env:X") == "env"
    assert ghe_auth.source_label("keychain") == "the keychain (agentflow-ghe)"
    assert ghe_auth.source_label("env:X") == "the environment variable X"
    assert ghe_auth.source_label("file") == "the token file"
    assert ghe_auth.SOURCE_NAMES == ("keychain", "file", "env")
    assert ghe_auth.KEYCHAIN_SERVICE == "agentflow-ghe"
    assert ghe_auth.GH_TOKEN_VARIABLES == ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN")
    err = pytest.raises(GhEnterpriseAuthError, ghe_auth.token, FILE_CONN).value
    assert "the token file ghe-github.contoso.com-fabrikam.token" in str(err)


def test_env_source(monkeypatch):
    monkeypatch.setenv("MY_PAT", SENTINEL + "\n")
    assert ghe_auth.token(SERVER) == SENTINEL
    ghe_auth.drop_cached(SERVER)
    monkeypatch.delenv("MY_PAT")
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(SERVER)
    assert err.value.kind == "missing"
    assert str(err.value) == (
        "GitHub Enterprise token for github.contoso.com/fabrikam (the environment variable MY_PAT): "
        "no token was found.")
    assert "MY_PAT" in err.value.fix and "\n" not in err.value.fix
    monkeypatch.setenv("MY_PAT", "")
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(SERVER)
    assert err.value.kind == "empty"
    monkeypatch.setenv("MY_PAT", "bad token!")
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(SERVER)
    assert err.value.kind == "malformed"


def test_file_source(tmp_path):
    write_token_file(FILE_CONN, SENTINEL + "\n")
    assert ghe_auth.token(FILE_CONN) == SENTINEL
    ghe_auth.drop_cached(FILE_CONN)
    write_token_file(FILE_CONN, SENTINEL, mode=0o644)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(FILE_CONN)
    assert err.value.kind == "refused_file"
    path = write_token_file(FILE_CONN, SENTINEL)
    path.unlink()
    real = tmp_path / "real.token"
    real.write_text(SENTINEL)
    real.chmod(0o600)
    path.symlink_to(real)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(FILE_CONN)
    assert err.value.kind == "refused_file"
    path.unlink()
    write_token_file(FILE_CONN, "a" * (ghe_auth.FILE_MAX_BYTES + 1))
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(FILE_CONN)
    assert err.value.kind == "refused_file"
    ghe_auth.token_file(FILE_CONN).unlink()
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(FILE_CONN)
    assert err.value.kind == "missing"


def test_keychain_argv_on_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "security", out=SENTINEL + "\n")
    only_path(monkeypatch, tools)
    monkeypatch.setenv("HOME", "/home/x")
    monkeypatch.setenv("GH_TOKEN", "leak")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    calls = recorder(monkeypatch, stdout=(SENTINEL + "\n").encode())
    assert ghe_auth.token(KEYCHAIN_CONN) == SENTINEL
    argv, kwargs = calls[0]
    assert argv == [str(tool), "find-generic-password", "-s", "agentflow-ghe", "-a", "github.contoso.com/fabrikam", "-w"]
    assert kwargs["env"] == {"PATH": str(tools), "HOME": "/home/x"}
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == ghe_auth.TOOL_TIMEOUT_S


def test_keychain_argv_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "linux")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "secret-tool", out=SENTINEL)
    only_path(monkeypatch, tools)
    monkeypatch.setenv("HOME", "/home/x")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/x")
    monkeypatch.setenv("GH_TOKEN", "leak")
    calls = recorder(monkeypatch, stdout=SENTINEL.encode())
    assert ghe_auth.token(KEYCHAIN_CONN) == SENTINEL
    argv, kwargs = calls[0]
    assert argv == [str(tool), "lookup", "service", "agentflow-ghe", "host", "github.contoso.com", "org", "fabrikam"]
    assert kwargs["env"] == {
        "PATH": str(tools), "HOME": "/home/x", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x", "XDG_RUNTIME_DIR": "/run/x"}


def test_keychain_failures(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    only_path(monkeypatch, tools)
    fake_tool(tools, "security", code=44)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "missing"
    fake_tool(tools, "security", code=1)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "tool_failed"
    empty = tmp_path / "empty"
    empty.mkdir()
    only_path(monkeypatch, empty)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "no_tool"
    assert "security" in err.value.fix
    monkeypatch.setattr(token_store, "platform_name", lambda: "win32")
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "no_tool"


def test_keychain_timeout_is_tool_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    fake_tool(tools, "security", out=SENTINEL)
    only_path(monkeypatch, tools)

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10)

    monkeypatch.setattr(token_store.subprocess, "run", slow)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "tool_failed"


@pytest.mark.parametrize("source", ["keychain", "file"])
def test_two_trailing_newlines_are_malformed(tmp_path, monkeypatch, source):
    stored = SENTINEL + "\n\n"
    if source == "keychain":
        conn = KEYCHAIN_CONN
        monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
        tools = tmp_path / "tools"
        fake_tool(tools, "security")
        only_path(monkeypatch, tools)
        recorder(monkeypatch, stdout=stored.encode())
    else:
        conn = FILE_CONN
        write_token_file(conn, stored)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(conn)
    assert err.value.kind == "malformed"


def test_a_timed_out_keychain_tool_chains_nothing(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    fake_tool(tools, "security")
    only_path(monkeypatch, tools)

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10, output=SENTINEL.encode())

    monkeypatch.setattr(token_store.subprocess, "run", slow)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "tool_failed"
    assert err.value.__cause__ is None and err.value.__context__ is None


def test_cache(monkeypatch):
    monkeypatch.setenv("MY_PAT", "first")
    assert ghe_auth.token(SERVER) == "first"
    monkeypatch.setenv("MY_PAT", "second")
    assert ghe_auth.token(SERVER) == "first"  # read once
    path = user_config_file()
    path.write_text(yaml.safe_dump({"github": {}}))
    assert ghe_auth.token(SERVER) == "second"  # the user file appeared: its mtime is part of the key
    monkeypatch.setenv("MY_PAT", "third")
    assert ghe_auth.token(SERVER) == "second"
    stat = path.stat()
    os.utime(path, ns=(stat.st_atime_ns, stat.st_mtime_ns + 10_000_000_000))
    assert ghe_auth.token(SERVER) == "third"  # touched: read again
    monkeypatch.setenv("MY_PAT", "fourth")
    ghe_auth.drop_cached(SERVER)
    assert ghe_auth.token(SERVER) == "fourth"
    ghe_auth.drop_cached(SERVER)
    ghe_auth.drop_cached(SERVER)  # nothing cached: never raises


def test_a_missing_token_is_not_cached(monkeypatch):
    monkeypatch.delenv("MY_PAT", raising=False)
    with pytest.raises(GhEnterpriseAuthError):
        ghe_auth.token(SERVER)
    monkeypatch.setenv("MY_PAT", SENTINEL)
    assert ghe_auth.token(SERVER) == SENTINEL


def test_the_cache_is_keyed_by_connection(monkeypatch):
    other = GheConnection(5, "github.contoso.com", "other", "env:MY_PAT", "token")
    monkeypatch.setenv("MY_PAT", "first")
    assert ghe_auth.token(SERVER) == "first"
    monkeypatch.setenv("MY_PAT", "second")
    assert ghe_auth.token(other) == "second"


def test_no_value_in_errors(tmp_path, monkeypatch):
    errors: list[GhEnterpriseAuthError] = []

    def collect(conn: GheConnection) -> None:
        with pytest.raises(GhEnterpriseAuthError) as err:
            ghe_auth.token(conn)
        errors.append(err.value)

    monkeypatch.setenv("MY_PAT", SENTINEL + " bad!")  # malformed
    collect(SERVER)
    monkeypatch.delenv("MY_PAT")  # missing
    collect(SERVER)
    monkeypatch.setenv("MY_PAT", "")  # empty
    collect(SERVER)
    write_token_file(FILE_CONN, SENTINEL, mode=0o644)  # refused_file
    collect(FILE_CONN)
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    fake_tool(tools, "security", out=SENTINEL, code=1)  # tool_failed
    only_path(monkeypatch, tools)
    collect(KEYCHAIN_CONN)
    only_path(monkeypatch, tmp_path / "none")  # no_tool
    collect(KEYCHAIN_CONN)
    assert {err.kind for err in errors} == {"malformed", "missing", "empty", "refused_file", "tool_failed", "no_tool"}
    for err in errors:
        assert SENTINEL not in str(err) and SENTINEL not in err.fix
        assert "\n" not in err.fix


def test_never_imported_with_ghe_off(tmp_path, tmp_cfg):
    config = tmp_cfg({})
    repo = config.parent.parent
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=repo, check=True, capture_output=True)
    subprocess.run(["git", "remote", "add", "origin", "https://github.com/acme/app.git"], cwd=repo, check=True)
    script = tmp_path / "probe.py"
    script.write_text(textwrap.dedent("""
        import os
        import sys
        from pathlib import Path

        import agentflow.flow
        from agentflow import integrations_run, run_env
        from agentflow.config import load_config

        assert agentflow.flow.main
        run_env.floor_names(os.environ)
        integrations_run.parked(load_config(Path(sys.argv[1])), Path(sys.argv[2]))
        assert "agentflow.ghe_auth" not in sys.modules, "ghe_auth was imported"
    """))
    root = Path(__file__).resolve().parents[2]
    env = {**os.environ, "PYTHONPATH": str(root)}
    done = subprocess.run([sys.executable, str(script), str(config), str(repo)], cwd=repo, env=env,
                          capture_output=True, text=True, timeout=120)
    assert done.returncode == 0, done.stderr


def test_store_keychain_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "security")
    only_path(monkeypatch, tools)
    monkeypatch.setenv("HOME", "/home/x")
    monkeypatch.setenv("GH_TOKEN", "leak")
    calls = recorder(monkeypatch, stdout=b"")
    ghe_auth.store(KEYCHAIN_CONN, SENTINEL)
    argv, kwargs = calls[0]
    assert argv == [str(tool), "-i"]
    assert kwargs["input"] == (
        b"add-generic-password -U -s agentflow-ghe -a github.contoso.com/fabrikam -w " + SENTINEL.encode() + b"\n")
    assert kwargs["env"] == {"PATH": str(tools), "HOME": "/home/x"}
    assert kwargs["timeout"] == ghe_auth.TOOL_TIMEOUT_S
    assert all(SENTINEL not in part for part in argv)


def test_store_keychain_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "linux")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "secret-tool")
    only_path(monkeypatch, tools)
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    calls = recorder(monkeypatch, stdout=b"")
    ghe_auth.store(KEYCHAIN_CONN, SENTINEL)
    argv, kwargs = calls[0]
    assert argv == [
        str(tool), "store", "--label", "agentflow GitHub Enterprise github.contoso.com/fabrikam",
        "service", "agentflow-ghe", "host", "github.contoso.com", "org", "fabrikam"]
    assert kwargs["input"] == SENTINEL.encode()
    assert kwargs["env"]["DBUS_SESSION_BUS_ADDRESS"] == "unix:path=/x"
    assert all(SENTINEL not in part for part in argv)


def test_store_file():
    ghe_auth.store(FILE_CONN, SENTINEL)
    path = ghe_auth.token_file(FILE_CONN)
    assert path.read_text() == SENTINEL + "\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert path.parent.stat().st_mode & 0o777 == 0o700
    ghe_auth.store(FILE_CONN, "second")
    assert path.read_text() == "second\n"
    assert path.stat().st_mode & 0o777 == 0o600
    assert ghe_auth.token(FILE_CONN) == "second"


def test_store_refusals(monkeypatch):
    calls = recorder(monkeypatch)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.store(SERVER, SENTINEL)
    assert err.value.kind == "env_source"
    assert err.value.fix == (
        "the environment variable MY_PAT for github.contoso.com/fabrikam is read from the environment; "
        "set it there (agentflow stores nothing for it).")
    assert not ghe_auth.token_file(SERVER).exists()
    for bad in ("-U", "", "a b", "x" * 256, "tok\n", "-" + SENTINEL):
        for conn in (FILE_CONN, KEYCHAIN_CONN):
            with pytest.raises(GhEnterpriseAuthError) as err:
                ghe_auth.store(conn, bad)
            assert err.value.kind == "malformed"
    assert not ghe_auth.token_file(FILE_CONN).exists()
    assert calls == []
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.store(SERVER, SENTINEL)
    assert SENTINEL not in str(err.value) and SENTINEL not in err.value.fix


def test_store_refuses_a_file_it_cannot_write():
    path = ghe_auth.token_file(FILE_CONN)
    path.parent.parent.mkdir(parents=True, exist_ok=True)
    path.parent.write_text("not a folder")  # a file where the secrets folder belongs
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.store(FILE_CONN, SENTINEL)
    assert err.value.kind == "refused_file"
    assert SENTINEL not in str(err.value) and SENTINEL not in err.value.fix


def test_store_without_a_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    only_path(monkeypatch, tmp_path / "none")
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.store(KEYCHAIN_CONN, SENTINEL)
    assert err.value.kind == "no_tool"


def test_store_drops_the_cache():
    write_token_file(FILE_CONN, "old\n")
    assert ghe_auth.token(FILE_CONN) == "old"
    ghe_auth.store(FILE_CONN, SENTINEL)
    assert ghe_auth.token(FILE_CONN) == SENTINEL


def test_store_tool_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    fake_tool(tools, "security", code=1)
    only_path(monkeypatch, tools)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.store(KEYCHAIN_CONN, SENTINEL)
    assert err.value.kind == "tool_failed"
    assert SENTINEL not in str(err.value) and SENTINEL not in err.value.fix


def test_forget_file():
    assert ghe_auth.forget(FILE_CONN, []) is False  # no file
    path = write_token_file(FILE_CONN, SENTINEL + "\n")
    same = GheConnection(7, "github.contoso.com", "fabrikam", "file", "token")
    assert ghe_auth.forget(FILE_CONN, [same]) is False  # another connection shares it
    assert path.exists()
    other = GheConnection(8, "github.contoso.com", "other", "file", "token")
    assert ghe_auth.forget(FILE_CONN, [other]) is True
    assert not path.exists()


def test_forget_drops_the_cache():
    write_token_file(FILE_CONN, SENTINEL + "\n")
    assert ghe_auth.token(FILE_CONN) == SENTINEL
    assert ghe_auth.forget(FILE_CONN, []) is True
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(FILE_CONN)
    assert err.value.kind == "missing"


def test_forget_never_reads(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "security")
    only_path(monkeypatch, tools)
    calls = recorder(monkeypatch, stdout=b"", code=44)
    assert ghe_auth.forget(KEYCHAIN_CONN, []) is False
    assert calls[0][0] == [
        str(tool), "delete-generic-password", "-s", "agentflow-ghe", "-a", "github.contoso.com/fabrikam"]
    calls = recorder(monkeypatch, stdout=b"", code=0)
    assert ghe_auth.forget(KEYCHAIN_CONN, []) is True
    monkeypatch.setattr(token_store, "platform_name", lambda: "linux")
    tool = fake_tool(tools, "secret-tool")
    calls = recorder(monkeypatch, stdout=b"", code=0)
    assert ghe_auth.forget(KEYCHAIN_CONN, []) is True
    assert [call[0] for call in calls] == [
        [str(tool), "clear", "service", "agentflow-ghe", "host", "github.contoso.com", "org", "fabrikam"]]
    assert not any("find-generic-password" in part or "lookup" in part for argv, _ in calls for part in argv)
    calls = recorder(monkeypatch)
    assert ghe_auth.forget(SERVER, []) is False  # env: is never touched
    assert calls == []


def test_forget_keeps_a_shared_keychain_item(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    calls = recorder(monkeypatch, stdout=b"")
    twin = GheConnection(9, "github.contoso.com", "fabrikam", "keychain", "token")
    assert ghe_auth.forget(KEYCHAIN_CONN, [twin]) is False
    assert calls == []


def test_forget_tool_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(token_store, "platform_name", lambda: "darwin")
    tools = tmp_path / "tools"
    fake_tool(tools, "security", code=1)
    only_path(monkeypatch, tools)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.forget(KEYCHAIN_CONN, [])
    assert err.value.kind == "tool_failed"
