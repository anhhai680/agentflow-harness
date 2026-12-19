"""The owner-only family of the Windows backend (issue #237, W2): real ACLs read and written through `advapi32`.

Every test calls the real Windows API, so the module runs in the windows CI job only."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

from agentflow import platform_windows_acl as acl

pytestmark = pytest.mark.skipif(sys.platform != "win32", reason="real Windows ACL calls")


def _icacls(*args: str) -> str:
    done = subprocess.run(["icacls", *args], capture_output=True, text=True, check=True)
    return done.stdout


def _make(path: Path, directory: bool) -> None:
    if directory:
        path.mkdir()
    else:
        path.write_text("secret", encoding="utf-8")


@pytest.mark.parametrize("directory", [False, True])
def test_make_owner_only_then_owner_only_is_true(tmp_path, directory):
    path = tmp_path / "target"
    _make(path, directory)
    acl.make_owner_only(path, directory=directory)
    assert acl.owner_only(path.stat(), path) is True
    listing = _icacls(str(path))
    # one grant for the user and no inherited entry survives the protected DACL
    assert "(I)" not in listing
    grants = [line for line in listing.splitlines() if ":(" in line or line.strip().startswith(str(path))]
    assert len(grants) == 1
    assert ("(OI)(CI)" in listing) is directory


def test_owner_only_is_false_after_users_are_granted_read(tmp_path):
    path = tmp_path / "target"
    _make(path, False)
    acl.make_owner_only(path, directory=False)
    _icacls(str(path), "/grant", "*S-1-5-32-545:R")
    assert acl.owner_only(path.stat(), path) is False


def test_owner_only_is_false_when_security_cannot_be_read(tmp_path):
    path = tmp_path / "missing"
    present = tmp_path / "present"
    present.write_text("x", encoding="utf-8")
    assert acl.owner_only(present.stat(), path) is False


def test_make_owner_only_raises_oserror_for_a_missing_path(tmp_path):
    with pytest.raises(FileNotFoundError):
        acl.make_owner_only(tmp_path / "missing", directory=False)
