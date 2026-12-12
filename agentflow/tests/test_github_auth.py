"""`github_auth.py`: where the token for git over HTTPS comes from (issue-177, spec section 2 and C1)."""

from __future__ import annotations

import base64
import json
import os
import shutil
import stat
import subprocess
import types
from pathlib import Path

import pytest
import yaml
from conftest import GH_BIN, user_config_file

from agentflow import github_auth, layers
from agentflow.github_auth import GitHubAuthError

SENTINEL = "ghp_SENTINELsentinel0123456789"


def b64(text: str) -> str:
    return base64.b64encode(text.encode()).decode("ascii")


def leaky(text: str) -> bool:
    return any(piece in text for piece in (SENTINEL, f"x-access-token:{SENTINEL}", b64(f"x-access-token:{SENTINEL}")))


def write_user(value: object) -> Path:
    path = user_config_file()
    path.write_text(yaml.safe_dump({"github": {"token": value}}))
    return path


def write_token_file(text: str | bytes, mode: int = 0o600) -> Path:
    path = github_auth.token_file()
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as handle:
        handle.write(text if isinstance(text, bytes) else text.encode())
    os.chmod(path, mode)
    return path


def fake_tool(directory: Path, name: str, out: str = "", code: int = 0, log: Path | None = None) -> Path:
    """A `<name>` script in `directory` that logs its argv (one per line), prints `out` and exits `code`."""
    directory.mkdir(parents=True, exist_ok=True)
    script = directory / name
    logging = f"printf '%s\\n' \"$@\" > '{log}'\n" if log else ""
    script.write_text(f"#!/bin/sh\n{logging}printf '%s' '{out}'\nexit {code}\n")
    script.chmod(0o755)
    return script


def only_path(monkeypatch: pytest.MonkeyPatch, *directories: Path) -> None:
    monkeypatch.setenv("PATH", os.pathsep.join(str(d) for d in directories))


def recorder(monkeypatch: pytest.MonkeyPatch, stdout: bytes = b"tok\n", stderr: bytes = b"", code: int = 0) -> list:
    calls: list = []

    def run(argv, **kwargs):
        calls.append((argv, kwargs))
        return subprocess.CompletedProcess(argv, code, stdout, stderr)

    monkeypatch.setattr(github_auth.subprocess, "run", run)
    return calls


def gh_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, token: str | None = None, sleep: str | None = None) -> Path:
    """The fake `gh` first on PATH, answering from `GH_CONFIG_DIR` (`tests/bin/gh`)."""
    config = tmp_path / "gh-config"
    config.mkdir(exist_ok=True)
    monkeypatch.setenv("GH_CONFIG_DIR", str(config))
    monkeypatch.setenv("PATH", f"{GH_BIN}{os.pathsep}{os.environ['PATH']}")
    if token is not None:
        (config / "fake_token").write_text(token)
    if sleep is not None:
        (config / "fake_sleep").write_text(sleep)
    return config


@pytest.fixture(autouse=True)
def _fresh_cache():
    github_auth.forget()
    yield
    github_auth.forget()


@pytest.mark.parametrize("value", ["keychain", "file", "gh", "none", "env:MY_GH", "env:_X9"])
def test_configured_accepts_each_form(value):
    write_user(value)
    assert github_auth.configured() == value


def test_configured_unset_is_none():
    assert github_auth.configured() is None
    user_config_file().write_text("github:\n  enabled: true\n")
    assert github_auth.configured() is None


@pytest.mark.parametrize("value", [SENTINEL, "env:lower", "env:", "env:" + "A" * 65, [1, 2], 42, "Keychain"])
def test_configured_refuses_without_echo(value):
    write_user(value)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.configured()
    assert err.value.kind == "malformed"
    assert "github.token" in str(err.value)
    text = f"{err.value} {err.value.fix}"
    assert SENTINEL not in text
    assert "lower" not in text and "A" * 65 not in text and "Keychain" not in text


def test_configured_unreadable_user_file_raises_layer_error():
    user_config_file().write_text("a: [unclosed\n")
    with pytest.raises(layers.LayerError):
        github_auth.configured()


def test_source_name_table():
    expected = {None: "gh", "gh": "gh", "keychain": "keychain", "file": "file", "env:MY_GH": "env", "none": "none"}
    for source, name in expected.items():
        assert github_auth.source_name(source) == name
        assert name in github_auth.SOURCE_NAMES


def test_source_label_table():
    assert github_auth.source_label("keychain") == "the keychain (agentflow-github)"
    assert github_auth.source_label("file") == "the token file github.token"
    assert github_auth.source_label("env:MY_GH") == "the environment variable MY_GH"
    assert github_auth.source_label("gh") == "gh auth token"
    assert github_auth.source_label(None) == "gh auth token"
    assert github_auth.source_label("none") == "no source"


def test_error_message_shape(monkeypatch):
    monkeypatch.delenv("MY_GH", raising=False)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("env:MY_GH")
    assert str(err.value) == (
        "GitHub token for git over HTTPS (the environment variable MY_GH): no token was found.")
    assert "MY_GH" in err.value.fix
    assert isinstance(err.value, github_auth.forge.HostError)


def test_git_env_exact():
    header = "Authorization: Basic " + b64("x-access-token:abc")
    assert github_auth.git_env("abc", 2) == {
        "GIT_CONFIG_COUNT": "3",
        "GIT_CONFIG_KEY_2": "http.https://github.com/.extraheader",
        "GIT_CONFIG_VALUE_2": header,
    }
    assert github_auth.git_env("abc")["GIT_CONFIG_COUNT"] == "1"
    assert not any("followRedirects" in key for key in github_auth.git_env("abc", 2))
    seam = github_auth.git_env("abc", 0, "http://127.0.0.1:8080/")
    assert seam["GIT_CONFIG_KEY_0"] == "http.http://127.0.0.1:8080/.extraheader"


def test_seam_scope(monkeypatch):
    monkeypatch.setenv("AGENTFLOW_GITHUB_GIT_BASE", "http://127.0.0.1:8080/")
    monkeypatch.delenv("AGENTFLOW_TESTING", raising=False)
    assert github_auth.seam_scope() is None
    monkeypatch.setenv("AGENTFLOW_TESTING", "1")
    assert github_auth.seam_scope() == "http://127.0.0.1:8080/"
    for bad in (
        "http://localhost:8080/", "https://127.0.0.1:8080/", "http://127.0.0.1:0/", "http://127.0.0.1:65536/",
        "http://127.0.0.1:8080/x/", "http://127.0.0.1:8080", "",
    ):
        monkeypatch.setenv("AGENTFLOW_GITHUB_GIT_BASE", bad)
        assert github_auth.seam_scope() is None, bad
    monkeypatch.delenv("AGENTFLOW_GITHUB_GIT_BASE")
    assert github_auth.seam_scope() is None


def test_token_env(monkeypatch):
    monkeypatch.setenv("MY_GH", SENTINEL)
    assert github_auth.token("env:MY_GH") == SENTINEL
    monkeypatch.delenv("MY_GH")
    github_auth.forget()
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("env:MY_GH")
    assert err.value.kind == "missing"
    monkeypatch.setenv("MY_GH", "")
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("env:MY_GH")
    assert err.value.kind == "empty"


ARTEFACTS = [SENTINEL + "\r\n", "﻿" + SENTINEL, SENTINEL + "\nsecond", "a b", "é", "x" * 256, "a\x00b"]


@pytest.mark.parametrize("value", [v for v in ARTEFACTS if "\x00" not in v])  # an environment cannot hold a NUL
def test_token_rejects_editor_artefacts_in_env(value, monkeypatch):
    monkeypatch.setenv("MY_GH", value)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("env:MY_GH")
    assert err.value.kind == "malformed"
    assert not leaky(str(err.value) + err.value.fix)


@pytest.mark.parametrize("value", ARTEFACTS)
def test_token_rejects_editor_artefacts_in_a_file(value):
    write_token_file(value)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "malformed"
    assert not leaky(str(err.value) + err.value.fix)


def test_one_trailing_newline_is_accepted(monkeypatch):
    monkeypatch.setenv("MY_GH", SENTINEL + "\n")
    assert github_auth.token("env:MY_GH") == SENTINEL
    write_token_file(SENTINEL + "\n")
    assert github_auth.token("file") == SENTINEL


def test_token_file(monkeypatch):
    path = write_token_file(SENTINEL + "\n")
    assert github_auth.token("file") == SENTINEL
    assert path == github_auth.token_file()
    assert path.parts[-2:] == ("secrets", "github.token")
    # a mode other than 0600
    github_auth.forget()
    os.chmod(path, 0o644)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "refused_file"
    # too large
    write_token_file("a" * (github_auth.FILE_MAX_BYTES + 1))
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "refused_file"
    # a symlink
    target = path.parent / "elsewhere"
    target.write_text(SENTINEL)
    os.chmod(target, 0o600)
    path.unlink()
    path.symlink_to(target)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "refused_file"
    # missing
    path.unlink()
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "missing"


def test_token_file_identity_swapped_between_the_checks(monkeypatch):
    path = write_token_file(SENTINEL + "\n")
    real = os.lstat
    seen: list[int] = []

    def lstat(target, *args, **kwargs):
        info = real(target, *args, **kwargs)
        if Path(target) != path:
            return info
        seen.append(1)
        if len(seen) == 1:
            return info
        return types.SimpleNamespace(
            st_ino=info.st_ino + 1, st_dev=info.st_dev, st_mode=info.st_mode, st_uid=info.st_uid, st_size=info.st_size)

    monkeypatch.setattr(github_auth.os, "lstat", lstat)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "refused_file"
    assert len(seen) == 2


def test_token_file_owned_by_someone_else_is_refused(monkeypatch):
    write_token_file(SENTINEL + "\n")
    other = os.getuid() + 1
    monkeypatch.setattr(github_auth.os, "getuid", lambda: other)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("file")
    assert err.value.kind == "refused_file"


def test_token_keychain_on_macos(tmp_path, monkeypatch):
    monkeypatch.setattr(github_auth, "_platform", lambda: "darwin")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "security", out=SENTINEL + "\n")
    only_path(monkeypatch, tools)
    calls = recorder(monkeypatch, stdout=(SENTINEL + "\n").encode())
    monkeypatch.setenv("GH_TOKEN", "leak")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    assert github_auth.token("keychain") == SENTINEL
    argv, kwargs = calls[0]
    assert argv == [str(tool), "find-generic-password", "-s", "agentflow-github", "-a", "github.com", "-w"]
    assert set(kwargs["env"]) <= {"PATH", "HOME"}
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == github_auth.TOOL_TIMEOUT_S


def test_token_keychain_exit_codes(tmp_path, monkeypatch):
    monkeypatch.setattr(github_auth, "_platform", lambda: "darwin")
    tools = tmp_path / "tools"
    only_path(monkeypatch, tools)
    fake_tool(tools, "security", code=44)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("keychain")
    assert err.value.kind == "missing"
    fake_tool(tools, "security", code=1)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("keychain")
    assert err.value.kind == "tool_failed"
    fake_tool(tools, "security", out=SENTINEL + "\n")
    assert github_auth.token("keychain") == SENTINEL


def test_token_keychain_without_a_tool(tmp_path, monkeypatch):
    monkeypatch.setattr(github_auth, "_platform", lambda: "darwin")
    empty = tmp_path / "empty"
    empty.mkdir()
    only_path(monkeypatch, empty)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("keychain")
    assert err.value.kind == "no_tool"
    monkeypatch.setattr(github_auth, "_platform", lambda: "win32")
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("keychain")
    assert err.value.kind == "no_tool"


def test_token_keychain_on_linux(tmp_path, monkeypatch):
    monkeypatch.setattr(github_auth, "_platform", lambda: "linux")
    tools = tmp_path / "tools"
    tool = fake_tool(tools, "secret-tool", out=SENTINEL)
    only_path(monkeypatch, tools)
    monkeypatch.setenv("HOME", "/home/x")
    monkeypatch.setenv("DBUS_SESSION_BUS_ADDRESS", "unix:path=/x")
    monkeypatch.setenv("XDG_RUNTIME_DIR", "/run/x")
    monkeypatch.setenv("GH_TOKEN", "leak")
    calls = recorder(monkeypatch, stdout=SENTINEL.encode())
    assert github_auth.token("keychain") == SENTINEL
    argv, kwargs = calls[0]
    assert argv == [str(tool), "lookup", "service", "agentflow-github", "host", "github.com"]
    assert kwargs["env"] == {
        "PATH": str(tools), "HOME": "/home/x", "DBUS_SESSION_BUS_ADDRESS": "unix:path=/x", "XDG_RUNTIME_DIR": "/run/x"}


def test_token_keychain_on_linux_missing_item(tmp_path, monkeypatch):
    monkeypatch.setattr(github_auth, "_platform", lambda: "linux")
    tools = tmp_path / "tools"
    fake_tool(tools, "secret-tool", code=1)
    only_path(monkeypatch, tools)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("keychain")
    assert err.value.kind == "missing"


def test_gh_call_shape(tmp_path, monkeypatch):
    gh_config(tmp_path, monkeypatch)
    for name in ("GH_TOKEN", "GITHUB_TOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "GH_HOST"):
        monkeypatch.setenv(name, "leak")
    calls = recorder(monkeypatch)
    assert github_auth.token(None) == "tok"
    argv, kwargs = calls[0]
    assert argv == [shutil.which("gh"), "auth", "token", "--hostname", "github.com"]
    assert os.path.isabs(argv[0])
    assert set(kwargs["env"]) <= set(github_auth.GH_ENV_PASS)
    assert "GH_CONFIG_DIR" in kwargs["env"]
    assert kwargs["stdin"] is subprocess.DEVNULL
    assert kwargs["timeout"] == 5


def test_gh_unset_is_quiet(tmp_path, monkeypatch):
    config = gh_config(tmp_path, monkeypatch)
    assert github_auth.token(None) is None  # logged out
    (config / "fake_token").write_text("bad token")
    assert github_auth.token(None) is None  # malformed
    (config / "fake_token").write_text(SENTINEL)
    (config / "fake_sleep").write_text("2")
    monkeypatch.setattr(github_auth, "GH_TIMEOUT_S", 0.5)
    assert github_auth.token(None) is None  # too slow
    empty = tmp_path / "empty"
    empty.mkdir()
    only_path(monkeypatch, empty)
    assert github_auth.token(None) is None  # no gh


def test_gh_explicit_is_loud(tmp_path, monkeypatch):
    config = gh_config(tmp_path, monkeypatch)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("gh")
    assert err.value.kind == "missing" and "gh auth token" in str(err.value)
    (config / "fake_token").write_text("bad token")
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("gh")
    assert err.value.kind == "malformed" and "gh auth token" in str(err.value)
    (config / "fake_token").write_text(SENTINEL)
    (config / "fake_sleep").write_text("2")
    monkeypatch.setattr(github_auth, "GH_TIMEOUT_S", 0.5)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("gh")
    assert err.value.kind == "tool_failed" and "gh auth token" in str(err.value)
    empty = tmp_path / "empty"
    empty.mkdir()
    only_path(monkeypatch, empty)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("gh")
    assert err.value.kind == "no_gh" and "gh auth token" in str(err.value)


def test_gh_reads_a_good_token_through_the_fake_gh(tmp_path, monkeypatch):
    config = gh_config(tmp_path, monkeypatch, token=SENTINEL + "\n")
    monkeypatch.setenv("GH_TOKEN", "leak")
    assert github_auth.token("gh") == SENTINEL
    seen = json.loads((config / "auth.log").read_text().splitlines()[0])
    assert seen["argv"] == ["auth", "token", "--hostname", "github.com"]
    assert "GH_TOKEN" not in seen["env"]


def test_gh_reads_stdout_only(tmp_path, monkeypatch):
    gh_config(tmp_path, monkeypatch)
    recorder(monkeypatch, stdout=(SENTINEL + "\n").encode(), stderr=b"warning: something")
    assert github_auth.token("gh") == SENTINEL


def test_gh_two_lines(tmp_path, monkeypatch):
    gh_config(tmp_path, monkeypatch)
    recorder(monkeypatch, stdout=b"a\nb\n")
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("gh")
    assert err.value.kind == "malformed"
    assert github_auth.token(None) is None


def test_cache_hit_is_reused(monkeypatch):
    monkeypatch.setenv("MY_GH", "first")
    assert github_auth.token("env:MY_GH") == "first"
    monkeypatch.setenv("MY_GH", "second")
    assert github_auth.token("env:MY_GH") == "first"
    github_auth.forget()
    assert github_auth.token("env:MY_GH") == "second"


def test_cache_miss_is_not_kept(monkeypatch):
    monkeypatch.delenv("MY_GH", raising=False)
    with pytest.raises(GitHubAuthError) as err:
        github_auth.token("env:MY_GH")
    assert err.value.kind == "missing"
    monkeypatch.setenv("MY_GH", "later")
    assert github_auth.token("env:MY_GH") == "later"


def test_cache_keyed_on_source_and_mtime(monkeypatch):
    path = write_user("env:A")
    os.utime(path, ns=(1_000_000_000, 1_000_000_000))
    monkeypatch.setenv("A", "from-a")
    monkeypatch.setenv("B", "from-b")
    assert github_auth.token("env:A") == "from-a"
    assert github_auth.token("env:B") == "from-b"
    monkeypatch.setenv("A", "new-a")
    assert github_auth.token("env:A") == "from-a"
    os.utime(path, ns=(2_000_000_000, 2_000_000_000))
    assert github_auth.token("env:A") == "new-a"


def test_none_runs_nothing(monkeypatch):
    def boom(*args, **kwargs):
        raise AssertionError("a process was started")

    monkeypatch.setattr(github_auth.subprocess, "run", boom)
    assert github_auth.token("none") is None


def test_writes_no_environ(tmp_path, monkeypatch):
    gh_config(tmp_path, monkeypatch, token=SENTINEL)
    tools = tmp_path / "tools"
    fake_tool(tools, "security", out=SENTINEL)
    monkeypatch.setattr(github_auth, "_platform", lambda: "darwin")
    monkeypatch.setenv("MY_GH", SENTINEL)
    monkeypatch.setenv("PATH", f"{tools}{os.pathsep}{os.environ['PATH']}")
    write_token_file(SENTINEL)
    for source in ("env:MY_GH", "file", "keychain", "gh", None, "none"):
        github_auth.forget()
        before = dict(os.environ)
        github_auth.token(source)
        assert dict(os.environ) == before, source
    assert stat.S_IMODE(github_auth.token_file().stat().st_mode) == 0o600
