"""Text on a child's stdin, sent as UTF-8 bytes.

In text mode Python writes a child's stdin through a `TextIOWrapper`, which on Windows turns `\\n` into `\\r\\n`. Git
ends a line at `\\n` only, so `git mktree` stored a claim's file as `claim.json\\r`. Engine code that feeds text to a
child uses `run_fed`, or `fed_file` for a child it reads from while it runs (an agent); `test_invariants.py` refuses a
text-mode `subprocess` call that feeds stdin (`tests/stdin_scan.py`).
"""
from __future__ import annotations

import subprocess
import tempfile
from collections.abc import Sequence
from typing import IO, Any


def _decoded(data: bytes) -> str:
    """`data` as text mode reads it: UTF-8, every line ending in `\\n`."""
    return data.decode("utf-8", errors="replace").replace("\r\n", "\n").replace("\r", "\n")


def fed_file(text: str) -> IO[bytes]:
    """An unnamed temporary file holding `text` as UTF-8, at its start, to pass as `stdin=`. It is deleted when closed.
    A file and not a pipe: writing a long text to a pipe can block while the child has not read it. A character UTF-8
    can't hold (a lone surrogate, as a JSON `\\ud800` gives) becomes `?`."""
    handle = tempfile.TemporaryFile()
    handle.write(text.encode("utf-8", errors="replace"))
    handle.seek(0)
    return handle


def run_fed(argv: Sequence[str], text: str, **options: Any) -> subprocess.CompletedProcess:
    """`subprocess.run(argv)` with `text` on stdin exactly as it is, and stdout and stderr captured and returned as
    `str`. `options` are `subprocess.run`'s other keywords, never a text-mode one."""
    proc = subprocess.run(argv, input=text.encode("utf-8"), capture_output=True, check=False, **options)
    proc.stdout, proc.stderr = _decoded(proc.stdout), _decoded(proc.stderr)
    return proc
