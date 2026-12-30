"""`subprocess.run` with text on stdin, sent as UTF-8 bytes.

In text mode Python writes a child's stdin through a `TextIOWrapper`, which on Windows turns `\\n` into `\\r\\n`. Git
ends a line at `\\n` only, so `git mktree` stored a claim's file as `claim.json\\r`. Engine code that feeds text to a
child uses `run_fed`; `test_invariants.py` refuses a text-mode `subprocess` call that does (`tests/stdin_scan.py`).
"""
from __future__ import annotations

import subprocess
from collections.abc import Sequence
from typing import Any


def _decoded(data: bytes) -> str:
    """`data` as text mode reads it: UTF-8, every line ending in `\\n`."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def run_fed(argv: Sequence[str], text: str, **options: Any) -> subprocess.CompletedProcess:
    """`subprocess.run(argv)` with `text` on stdin exactly as it is, and stdout and stderr captured and returned as
    `str`. `options` are `subprocess.run`'s other keywords, never a text-mode one."""
    proc = subprocess.run(argv, input=text.encode("utf-8"), capture_output=True, check=False, **options)
    proc.stdout, proc.stderr = _decoded(proc.stdout), _decoded(proc.stderr)
    return proc
