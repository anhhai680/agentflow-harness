"""The doctor's `ghe git auth` row (GitHub Enterprise E2): `git ls-remote origin HEAD` with the header the runner would
give it, against a real smart-HTTP remote that answers 401 without it."""

from __future__ import annotations

import os
import stat
import subprocess
from pathlib import Path

import pytest
from test_doctor_ghe import ENGINE_BIN, SYSTEM_PATH, ghe_rows
from test_git_auth import GH_SENTINEL
import test_git_auth_ghe
from test_git_auth_ghe import write_ghe_user

from agentflow import ghe_auth, integrations_run
from agentflow.doctor_ghe import GHE_GIT_FIX

# the real-git remote and the clean environment of the GHE git tests, registered here under their own names
ghe_served = test_git_auth_ghe.ghe_served
_clean_env = test_git_auth_ghe._clean_env


@pytest.fixture
def work(ghe_served, tmp_path, monkeypatch) -> Path:
    """The served work repository, with a `gh` that answers the other `ghe` rows."""
    bins = tmp_path / "fakebin"
    bins.mkdir()
    (bins / "gh").symlink_to(ENGINE_BIN / "gh")
    for name in ("claude", "codex"):
        script = bins / name
        script.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        script.chmod(script.stat().st_mode | stat.S_IXUSR)
    monkeypatch.setenv("PATH", f"{bins}{os.pathsep}{SYSTEM_PATH}")
    monkeypatch.setenv("FAKE_GH_SCOPES", "repo, workflow")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    monkeypatch.setenv("FAKE_GH_ENV_LOG", str(tmp_path / "gh-env.log"))
    integrations_run._ORIGINS.clear()
    ghe_auth._CACHE.clear()
    yield ghe_served.work
    integrations_run._ORIGINS.clear()
    ghe_auth._CACHE.clear()


def test_ghe_git_auth_ok_is_the_last_ghe_row(tmp_cfg, work):
    rows = ghe_rows(tmp_cfg, work)
    assert [c.name for c in rows] == ["ghe connection", "ghe token", "ghe token valid", "ghe organization",
                                      "ghe scopes", "ghe version", "ghe git auth"]
    last = rows[-1]
    assert (last.status, last.detail) == ("ok", "git reads origin (token from env)")


def test_ghe_git_auth_wrong_token_fails_with_one_fix(tmp_cfg, work, monkeypatch):
    monkeypatch.setenv("MY_GHE", "wrongtoken0123")
    last = ghe_rows(tmp_cfg, work)[-1]
    assert last.name == "ghe git auth" and last.status == "fail"
    assert last.detail.startswith("git could not read origin: GitHub Enterprise (github.contoso.com/fabrikam) refused")
    assert last.fix == GHE_GIT_FIX.format(index=0)
    assert "wrongtoken0123" not in last.detail + last.fix


def test_ghe_git_auth_absent_when_an_earlier_row_ends_the_list(tmp_cfg, work, monkeypatch):
    monkeypatch.delenv("MY_GHE")
    names = [c.name for c in ghe_rows(tmp_cfg, work)]
    assert names == ["ghe connection", "ghe token"]


def test_ghe_git_auth_never_shows_the_token(tmp_cfg, work):
    rows = ghe_rows(tmp_cfg, work)
    assert rows[-1].name == "ghe git auth"
    assert not [c for c in rows if GH_SENTINEL in c.detail or GH_SENTINEL in c.fix]


def test_ghe_git_auth_credential_manager_reads_without_the_header(tmp_cfg, work):
    write_ghe_user(git_auth="credential_manager")
    subprocess.run(["git", "remote", "set-url", "origin", str(work.parent / "server" / "repo.git")], cwd=work,
                   check=True, capture_output=True)
    last = ghe_rows(tmp_cfg, work)[-1]
    assert (last.name, last.status, last.detail) == ("ghe git auth", "ok", "git reads origin (credential manager)")


def test_ghe_git_auth_a_failed_read_that_is_not_a_refusal_names_git_s_last_line(tmp_cfg, work):
    subprocess.run(["git", "remote", "set-url", "origin", str(work.parent / "missing.git")], cwd=work, check=True,
                   capture_output=True)
    last = ghe_rows(tmp_cfg, work)[-1]
    assert last.status == "fail" and last.detail.startswith("git could not read origin: ")
    assert last.detail == "git could not read origin: and the repository exists."  # git's last line, as it is
    assert last.fix == GHE_GIT_FIX.format(index=0)
