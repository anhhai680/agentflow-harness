"""Whether the runner can start an agent's program by its name (issue 341).

On Windows `shutil.which` also finds a `.cmd` file (npm installs `claude.cmd` and `codex.cmd`), but `subprocess.Popen`
given a bare name starts only an `.exe`. A `.cmd` runs through `cmd.exe`, which reads quotes and `&` by its own rules,
and the agent's command line holds the pack's paths (`--settings`), so it is refused and never started.
"""

from __future__ import annotations

import os
import shutil

from . import platform_run

INSTALLERS = {  # by agent name: what installs a native `.exe`
    "claude": "Claude Code's native installer (in PowerShell: `irm https://claude.ai/install.ps1 | iex`)",
    "codex": "Codex's native installer (in PowerShell: `irm https://chatgpt.com/codex/install.ps1 | iex`)",
}


def unstartable(name: str, program: str) -> tuple[str, str] | None:
    """`(what is wrong, what to do)` when `PATH` holds `program` for agent `name` only as a file that can't be started
    by that name; else None, also off Windows and when nothing is found (the caller reports a missing program)."""
    if not platform_run.ON_WINDOWS:
        return None
    found = shutil.which(program)
    # Windows adds `.exe` to a name with no extension, and looks for nothing else: a `.exe` anywhere on `PATH` starts,
    # even behind npm's folder.
    if found is None or os.path.splitext(program)[1].lower() == ".exe" or shutil.which(f"{program}.exe"):
        return None
    installer = INSTALLERS.get(name, "its native `.exe`")
    return (f"`{program}` on PATH is {found}, which agentflow can't start safely: it needs an `.exe`",
            f"install {installer}, or set `agents.{name}.enabled: false`")
