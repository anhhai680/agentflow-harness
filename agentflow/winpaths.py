"""Windows path and file helpers for the knowledge graph (issue #247). Each takes the platform as an argument, so a
test can run it on any OS. Stdlib only, and it reads nothing but the `os` calls it names.

- `normpath`: `posixpath.normpath`, the one normalisation of a pinned command on every OS.
- `forward_slashes`: the form a run pins and a permission rule names (`\\` is a rule character).
- `replace`: `os.replace` that, on Windows, waits out a reader that holds the target open.
"""

from __future__ import annotations

import os
import posixpath
import sys
import time
from collections.abc import Callable
from pathlib import Path

normpath = posixpath.normpath
REPLACE_TRIES = 8  # at 0.05 s, 0.10 s ... : a reader that lets go within about 1.4 s
REPLACE_PAUSE_S = 0.05


def is_windows() -> bool:
    return sys.platform == "win32"


def forward_slashes(text: str, *, windows: bool | None = None) -> str:
    """`text` with each `\\` turned into `/` on Windows (`windows` defaults to this platform); else `text` as it is,
    because a `\\` in a POSIX file name is a character of the name."""
    return text.replace("\\", "/") if (is_windows() if windows is None else windows) else text


def replace(src: Path | str, dst: Path | str, *, windows: bool | None = None,
            sleep: Callable[[float], None] = time.sleep) -> None:
    """`os.replace(src, dst)`. On Windows a `PermissionError` (the target is open in another process) is retried a
    few times with a growing pause, then raised as it is: the caller leaves the target untouched and removes `src`."""
    patient = is_windows() if windows is None else windows
    for attempt in range(1, REPLACE_TRIES + 1):
        try:
            os.replace(src, dst)
            return
        except PermissionError:
            if not patient or attempt == REPLACE_TRIES:
                raise
            sleep(REPLACE_PAUSE_S * attempt)
