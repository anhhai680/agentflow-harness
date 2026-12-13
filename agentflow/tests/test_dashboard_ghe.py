"""GitHub Enterprise in `GET /api/user-config` and `/api/info` (E4, C7)."""

from __future__ import annotations

import os
import stat
import sys

import pytest
import test_dashboard
from conftest import user_config_file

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
        "stored": False, "checked_at": None, "scopes": None}]}
    assert payload(dash.get("/api/info")[2])["integrations"]["github_enterprise"] is True
    assert not keychain_marker.exists()  # the status reads the log, never a keychain
