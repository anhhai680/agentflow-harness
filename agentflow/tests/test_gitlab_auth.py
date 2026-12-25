"""`gitlab_auth.py`: where a GitLab connection's token comes from (issue-279, C5 and Design §6).

The keychain cases patch `token_store.platform_name` and the tool, so they run for macOS, Linux and Windows anywhere.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
import yaml
from conftest import user_config_file

from agentflow import forge, gitlab_auth, pack, token_store
from agentflow.gitlab_auth import GitLabAuthError
from agentflow.integrations_gitlab import GitLabConnection

CONN = GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", "file", "token")
KEYCHAIN_CONN = GitLabConnection(1, "gitlab", "gitlab.com", "fabrikam", "keychain", "token")
ENV_CONN = GitLabConnection(2, "gitlab", "gitlab.com", "fabrikam", "env:GL_PAT", "token")
SENTINEL = "GITLAB-SENTINEL.token_9f3a7c"
SOURCES = {"keychain": KEYCHAIN_CONN, "file": CONN, "env": ENV_CONN}


@pytest.fixture(autouse=True)
def _fresh_cache(monkeypatch):
    monkeypatch.delenv("GL_PAT", raising=False)
    gitlab_auth._CACHE.clear()
    yield
    gitlab_auth._CACHE.clear()


def _fail(kind: str) -> AssertionError:
    return AssertionError(kind)


def write_token_file(raw: bytes) -> Path:
    """An owner-only token file with these bytes, on every platform."""
    path = gitlab_auth.token_file(CONN)
    token_store.write_file(path, "seed", _fail)
    path.write_bytes(raw)
    return path


def keychain(monkeypatch, tmp_path: Path, platform: str, stdout: bytes = b"", code: int = 0) -> list:
    """A keychain tool of `platform` that records its calls and answers `stdout` with `code`."""
    calls: list = []

    def run(argv, **kwargs):
        calls.append(argv)
        return subprocess.CompletedProcess(argv, code, stdout, b"")

    monkeypatch.setattr(token_store, "platform_name", lambda: platform)
    monkeypatch.setattr(token_store.shutil, "which", lambda name: str(tmp_path / name))
    monkeypatch.setattr(token_store.subprocess, "run", run)
    return calls


def refused(conn: GitLabConnection) -> GitLabAuthError:
    with pytest.raises(GitLabAuthError) as err:
        gitlab_auth.token(conn)
    return err.value


def test_the_storage_names_never_change(tmp_path, monkeypatch):
    assert gitlab_auth.token_file(CONN).name == "gitlab-5d1b7f29fa2a6b29842ed74748cad548.token"
    assert gitlab_auth.token_file(CONN).parent == pack.user_state_root() / "secrets"
    assert gitlab_auth.KEYCHAIN_SERVICE == "agentflow-gitlab" and gitlab_auth.account(CONN) == "gitlab.com/fabrikam"

    calls = keychain(monkeypatch, tmp_path, "darwin", stdout=b"tok\n")
    assert gitlab_auth.token(KEYCHAIN_CONN) == "tok"
    assert calls == [[str(tmp_path / "security"), "find-generic-password", "-s", "agentflow-gitlab",
                      "-a", "gitlab.com/fabrikam", "-w"]]

    gitlab_auth.drop_cached(KEYCHAIN_CONN)
    calls = keychain(monkeypatch, tmp_path, "linux", stdout=b"tok")
    assert gitlab_auth.token(KEYCHAIN_CONN) == "tok"
    assert calls == [[str(tmp_path / "secret-tool"), "lookup", "service", "agentflow-gitlab",
                      "host", "gitlab.com", "path", "fabrikam"]]


@pytest.mark.parametrize("source", ["darwin", "linux", "file", "env"])
def test_each_source_is_read(source, tmp_path, monkeypatch):
    stored = (SENTINEL + "\n").encode()
    if source == "file":
        conn = CONN
        write_token_file(stored)
    elif source == "env":
        conn = ENV_CONN
        monkeypatch.setenv("GL_PAT", stored.decode())
    else:
        conn = KEYCHAIN_CONN
        keychain(monkeypatch, tmp_path, source, stdout=stored)
    assert gitlab_auth.token(conn) == SENTINEL


@pytest.mark.parametrize("named", ["keychain", "file", "env"])
def test_no_source_falls_back_to_another(named, tmp_path, monkeypatch):
    missing = named == "keychain"
    calls = keychain(monkeypatch, tmp_path, "darwin", stdout=b"" if missing else SENTINEL.encode(),
                     code=44 if missing else 0)
    if named != "env":
        monkeypatch.setenv("GL_PAT", SENTINEL)
    if named != "file":
        token_store.write_file(gitlab_auth.token_file(CONN), SENTINEL, _fail)
    assert refused(SOURCES[named]).kind == "missing"
    assert len(calls) == (1 if missing else 0)


@pytest.mark.parametrize("raw, kind", [
    (b"", "empty"), (b"\n", "empty"), (b"tok\r\n", "malformed"), (b"tok\nmore\n", "malformed"),
    (b" tok\n", "malformed"), (b"tok \n", "malformed"), (b"\xff\xfe", "malformed"), (b"a" * 513, "malformed"),
    (b"a" * 5000, "refused_file"),
])
def test_a_token_file_made_by_hand(raw, kind):
    write_token_file(raw)
    err = refused(CONN)
    assert err.kind == kind
    assert str(gitlab_auth.token_file(CONN)) in err.fix
    assert str(gitlab_auth.token_file(CONN).parent) not in str(err)


def test_the_longest_token_is_read():
    write_token_file(b"a" * 512 + b"\n")
    assert gitlab_auth.token(CONN) == "a" * 512


def test_a_file_that_others_can_read_is_refused():
    path = write_token_file(SENTINEL.encode())
    if sys.platform == "win32":
        subprocess.run(["icacls", str(path), "/grant", "*S-1-5-32-545:R"], capture_output=True, check=True)
    else:
        os.chmod(path, 0o644)
    assert refused(CONN).kind == "refused_file"


@pytest.mark.skipif(os.name != "posix", reason="symlinks need a privilege on Windows")
def test_a_symlink_is_refused(tmp_path):
    real = tmp_path / "real.token"
    token_store.write_file(real, SENTINEL, _fail)
    path = gitlab_auth.token_file(CONN)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.symlink_to(real)
    assert refused(CONN).kind == "refused_file"


def test_a_written_file_is_read_back():
    token_store.write_file(gitlab_auth.token_file(CONN), SENTINEL, _fail)
    assert gitlab_auth.token(CONN) == SENTINEL


@pytest.mark.parametrize("platform, parts", [
    ("darwin", ["agentflow-gitlab", "gitlab.com/fabrikam"]),
    ("linux", ["service agentflow-gitlab", "host gitlab.com", "path fabrikam"]),
    ("win32", ["file", "env:NAME"]),
])
def test_the_keychain_fix_names_the_item(platform, parts, tmp_path, monkeypatch):
    keychain(monkeypatch, tmp_path, platform, code=44 if platform == "darwin" else 1)
    err = refused(KEYCHAIN_CONN)
    assert err.kind == ("no_tool" if platform == "win32" else "missing")
    for part in parts:
        assert part in err.fix


def test_the_windows_fix_for_a_refused_file(monkeypatch):
    path = write_token_file(b"a" * 5000)
    monkeypatch.setattr(token_store, "platform_name", lambda: "win32")
    fix = refused(CONN).fix
    assert str(path) in fix and "only you" in fix and "env:NAME" in fix and "simpler" in fix
    assert "0600" not in fix


def test_a_miss_is_not_cached_and_a_hit_is():
    assert refused(CONN).kind == "missing"
    write_token_file(b"first\n")
    assert gitlab_auth.token(CONN) == "first"
    gitlab_auth.token_file(CONN).unlink()
    assert gitlab_auth.token(CONN) == "first"  # still in memory
    gitlab_auth.drop_cached(CONN)
    assert refused(CONN).kind == "missing"

    write_token_file(b"second\n")
    assert gitlab_auth.token(CONN) == "second"
    write_token_file(b"third\n")
    assert gitlab_auth.token(CONN) == "second"
    user = user_config_file()
    user.write_text(yaml.safe_dump({"gitlab": {}}), encoding="utf-8")
    assert gitlab_auth.token(CONN) == "third"  # the user file appeared: its mtime is part of the key
    write_token_file(b"fourth\n")
    assert gitlab_auth.token(CONN) == "third"
    info = user.stat()
    os.utime(user, ns=(info.st_atime_ns, info.st_mtime_ns + 10_000_000_000))
    assert gitlab_auth.token(CONN) == "fourth"  # touched: read again


def test_the_cache_is_keyed_by_connection(monkeypatch):
    other = GitLabConnection(3, "gitlab", "gitlab.com", "other", "env:GL_PAT", "token")
    monkeypatch.setenv("GL_PAT", "first")
    assert gitlab_auth.token(ENV_CONN) == "first"
    monkeypatch.setenv("GL_PAT", "second")
    assert gitlab_auth.token(other) == "second"
    gitlab_auth.drop_cached(other)
    assert gitlab_auth.token(ENV_CONN) == "first"


def no_home(monkeypatch) -> None:
    def expanduser(self):
        raise RuntimeError("Could not determine home directory.")

    monkeypatch.delenv("XDG_STATE_HOME", raising=False)
    monkeypatch.setattr(Path, "expanduser", expanduser)


def test_drop_cached_never_raises(monkeypatch):
    gitlab_auth.drop_cached(CONN)  # nothing cached
    no_home(monkeypatch)
    gitlab_auth.drop_cached(CONN)


def test_without_a_home_directory_the_file_source_raises_its_own_error(monkeypatch):
    no_home(monkeypatch)
    err = refused(CONN)
    assert err.kind == "missing" and err.fix


def test_source_name():
    assert gitlab_auth.SOURCE_NAMES == ("keychain", "file", "env")
    assert [gitlab_auth.source_name(s) for s in ("keychain", "file", "env:GL_PAT")] == ["keychain", "file", "env"]


def test_source_label_repeats_no_bad_value():
    assert gitlab_auth.source_label("keychain") == "the keychain (agentflow-gitlab)"
    assert gitlab_auth.source_label("file") == "the token file"
    assert gitlab_auth.source_label("env:GL_PAT") == "the environment variable GL_PAT"
    assert "secret" not in gitlab_auth.source_label("secret value")
    assert "secret" not in gitlab_auth.source_label("env:secret value")
    err = refused(GitLabConnection(4, "gitlab", "gitlab.com", "fabrikam", "secret value", "token"))
    assert err.kind == "malformed" and "secret" not in str(err) + err.fix


def test_no_error_holds_or_chains_a_token(tmp_path, monkeypatch):
    errors: list[GitLabAuthError] = []

    # env: missing, empty, malformed
    errors.append(refused(ENV_CONN))
    for value in ("", SENTINEL + " bad!"):
        monkeypatch.setenv("GL_PAT", value)
        errors.append(refused(ENV_CONN))
    monkeypatch.setenv("GL_PAT", SENTINEL)

    # file: missing, empty, malformed, refused_file
    errors.append(refused(CONN))
    for raw in (b"", (SENTINEL + "\n\n").encode(), SENTINEL.encode() + b"\xff", SENTINEL.encode() * 200):
        write_token_file(raw)
        errors.append(refused(CONN))
    write_token_file(SENTINEL.encode())

    # keychain: missing, empty, malformed, tool_failed, no_tool
    for stdout, code in ((SENTINEL.encode(), 44), (b"\n", 0), ((SENTINEL + " bad!").encode(), 0),
                         (SENTINEL.encode() + b"\xff", 0), (SENTINEL.encode(), 1)):
        keychain(monkeypatch, tmp_path, "darwin", stdout=stdout, code=code)
        errors.append(refused(KEYCHAIN_CONN))

    def slow(argv, **kwargs):
        raise subprocess.TimeoutExpired(argv, 10, output=SENTINEL.encode())

    monkeypatch.setattr(token_store.subprocess, "run", slow)
    errors.append(refused(KEYCHAIN_CONN))
    monkeypatch.setattr(token_store.shutil, "which", lambda name: None)
    errors.append(refused(KEYCHAIN_CONN))

    assert {err.kind for err in errors} == {"missing", "empty", "malformed", "refused_file", "tool_failed", "no_tool"}
    for err in errors:
        assert isinstance(err, forge.HostError)
        for text in (str(err), repr(err), err.fix, repr(err.args)):
            assert SENTINEL not in text
        assert "\n" not in err.fix
        assert err.__cause__ is None and err.__context__ is None


def test_l1_stores_nothing():
    assert not hasattr(gitlab_auth, "store") and not hasattr(gitlab_auth, "forget")
