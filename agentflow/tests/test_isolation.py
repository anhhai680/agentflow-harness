"""The suite never reaches the developer's own user file, state dir or Claude settings, even from a test file run
without this directory's fixtures (a copy in a scratch folder that imports from here, or `--noconftest`)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest

import conftest

PROBE = """
import sys
sys.path.insert(0, sys.argv[1])
import conftest  # what a test file does when it imports a helper from here
from agentflow import layers, pack
print(layers.user_config_path())
print(pack.user_state_root())
print(__import__("os").environ["CLAUDE_CONFIG_DIR"])
"""


def test_importing_conftest_alone_moves_the_user_dirs_out_of_home(tmp_path):
    home = tmp_path / "home"
    home.mkdir()
    env = {k: v for k, v in os.environ.items() if k not in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR")}
    env["HOME"] = str(home)
    out = subprocess.run([sys.executable, "-c", PROBE, str(conftest.ENGINE / "tests")], env=env, cwd=conftest.ROOT,
                         capture_output=True, text=True, check=True).stdout.split("\n")
    for line in out[:3]:
        assert line and not Path(line).resolve().is_relative_to(home.resolve()), line
    assert not any(home.iterdir())


def test_the_user_file_helper_refuses_a_path_outside_the_temp_dir(monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(conftest.ROOT / "no-such-config-home"))
    with pytest.raises(RuntimeError, match="outside the temp dir"):
        conftest.user_config_file()
    assert not (conftest.ROOT / "no-such-config-home").exists()


def test_the_user_file_helper_gives_the_tests_own_file(_config_home):
    path = conftest.user_config_file()
    assert path == _config_home / "agentflow" / "config.yaml" and path.parent.is_dir()


def test_importing_conftest_keeps_a_dir_a_parent_test_already_put_in_the_temp_dir(tmp_path):
    """A child process a test starts inherits that test's dirs and must keep them: two children sharing a lock
    under the parent's state dir must not each be moved to a folder of their own."""
    outside = conftest.ROOT / "no-such-config-home"  # outside the temp dir, as the developer's own would be
    env = {k: v for k, v in os.environ.items() if k not in ("XDG_CONFIG_HOME", "XDG_STATE_HOME", "CLAUDE_CONFIG_DIR")}
    env.update(XDG_STATE_HOME=str(tmp_path / "kept"), XDG_CONFIG_HOME=str(outside))
    out = subprocess.run([sys.executable, "-c", PROBE, str(conftest.ENGINE / "tests")], env=env, cwd=conftest.ROOT,
                         capture_output=True, text=True, check=True).stdout.split("\n")
    assert Path(out[1]) == tmp_path / "kept" / "agentflow"  # inside the temp dir already: kept
    assert not Path(out[0]).is_relative_to(outside) and not outside.exists()  # outside it: moved
