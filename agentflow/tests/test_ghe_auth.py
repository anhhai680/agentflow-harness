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

from agentflow import ghe_auth, pack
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

    monkeypatch.setattr(ghe_auth.subprocess, "run", run)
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
    monkeypatch.setattr(ghe_auth, "_platform", lambda: "darwin")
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
    monkeypatch.setattr(ghe_auth, "_platform", lambda: "linux")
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
    monkeypatch.setattr(ghe_auth, "_platform", lambda: "darwin")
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
    monkeypatch.setattr(ghe_auth, "_platform", lambda: "win32")
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "no_tool"


def test_keychain_timeout_is_tool_failed(tmp_path, monkeypatch):
    monkeypatch.setattr(ghe_auth, "_platform", lambda: "darwin")
    tools = tmp_path / "tools"
    fake_tool(tools, "security", out=SENTINEL)
    only_path(monkeypatch, tools)

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10)

    monkeypatch.setattr(ghe_auth.subprocess, "run", slow)
    with pytest.raises(GhEnterpriseAuthError) as err:
        ghe_auth.token(KEYCHAIN_CONN)
    assert err.value.kind == "tool_failed"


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
    monkeypatch.setattr(ghe_auth, "_platform", lambda: "darwin")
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
