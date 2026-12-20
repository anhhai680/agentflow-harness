"""`AGENTFLOW_DASHBOARD_PROFILE=<file>`: profile the dashboard while it serves and write the stats when it stops.

One process-wide `cProfile.Profile` runs from start to stop. It records every thread (handlers, SSE streams and the
background loops) because `cProfile` is process-wide on Python 3.12+ (it sits on `sys.monitoring`), and a second
profiler in the same process raises `ValueError`. The stats are written to a temp file beside `<file>` and moved
into place with `os.replace`: that replaces a symlink at `<file>` itself, refuses a folder, and never deletes one
(`safeio.replace_file` would). A failure costs one stderr line and never stops the dashboard.
"""

from __future__ import annotations

import contextlib
import cProfile
import os
import sys
import tempfile
from collections.abc import Iterator, Mapping

PROFILE_ENV = "AGENTFLOW_DASHBOARD_PROFILE"


def profile_path(environ: Mapping[str, str] | None = None) -> str | None:
    """The stats file the operator named, taken as given; None when the variable is unset or empty."""
    value = (os.environ if environ is None else environ).get(PROFILE_ENV, "")
    return value or None


def _cannot_write(path: str) -> None:
    sys.stderr.write(f"agentflow: cannot write the dashboard profile to {path}\n")


def write_stats(profile: cProfile.Profile, path: str) -> bool:
    """Dump `profile` to `path` through a 0600 temp file in the same folder. False, after one stderr line and with
    no temp file left, when it cannot."""
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(dir=os.path.dirname(os.path.abspath(path)), prefix=".dashboard-profile-")
        os.close(fd)
        profile.dump_stats(tmp)
        os.replace(tmp, path)
        return True
    except (OSError, ValueError):
        if tmp:
            with contextlib.suppress(OSError):
                os.unlink(tmp)
        _cannot_write(path)
        return False


@contextlib.contextmanager
def profiling(path: str | None) -> Iterator[None]:
    """Profile every thread for the body and write the stats to `path` on the way out, whatever ended the body.
    With None it does nothing. It never raises for profiling reasons: a profiler that cannot start costs one line
    at the stop, and nothing is written."""
    if path is None:
        yield
        return
    profile = cProfile.Profile()
    try:
        profile.enable()
        started = True
    except Exception:  # another profiling tool is active, or the runtime has none: serve without a profile
        started = False
    try:
        yield
    finally:
        if started:
            try:
                profile.disable()
            except Exception:  # the stats are then incomplete: say so instead of writing them
                started = False
        if started:
            write_stats(profile, path)
        else:
            _cannot_write(path)
