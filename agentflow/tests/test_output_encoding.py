"""Redirected output under a legacy code page (issue #292): `explain` and a dry run still finish and write UTF-8.

`flow.py` runs as a real subprocess with the encoding forced, so this fails on every OS the way it does on Windows;
`capsys` would hand `main()` a UTF-8 buffer and hide it."""

from __future__ import annotations

import os
import subprocess
import sys

from conftest import ENGINE


def test_explain_and_dry_run_write_utf8_when_redirected_under_cp1252(pack_repo_python):
    env = {**os.environ, "PYTHONUTF8": "0", "PYTHONIOENCODING": "cp1252"}

    def flow(*args: str) -> str:
        proc = subprocess.run([sys.executable, str(ENGINE / "flow.py"), *args],
                              cwd=pack_repo_python, env=env, capture_output=True, timeout=120)
        assert proc.returncode == 0, (proc.stdout + proc.stderr).decode("utf-8", errors="replace")
        return proc.stdout.decode("utf-8")

    # A Vietnamese topic ("fix the login error") plus a lone surrogate, which strict UTF-8 cannot encode either.
    explained = flow("explain", "feature", "--module", "demo", "--topic", "Sửa lỗi đăng nhập \udcff")
    assert "Sửa lỗi đăng nhập \\udcff" in explained
    assert "\u2713 run" in explained and "\u23f8" in explained

    assert "\u23f8" in flow("run", "feature", "--module", "demo", "--dry-run")
