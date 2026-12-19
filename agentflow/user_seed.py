"""The user config that `init` and single-repository `doctor` create once, when there is none (issue #230).

`seed(repo)` writes `layers.user_config_path()` only where nothing is (a file, a folder or a symlink there is left as
it is), holding `workspace.roots` set to the checkout's parent folder, or only comments when no entry can name that
folder. It never raises one of `SEED_ERRORS`, and it never rewrites a file. `root_entry` and `render` are pure; `seed`
is the only function here that touches the file system, `Path.home()` or the environment. The write goes through
`safeio.write_new` and the `platform_compat` seam, so this module makes no `os.chmod`, `os.open` or `dir_fd` call.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from pathlib import Path, PurePath
from typing import Literal, TextIO

import yaml

from agentflow import doctor, layers, pack, platform_compat, safeio

SEED_ERRORS: tuple[type[BaseException], ...] = (OSError, RuntimeError, ValueError, platform_compat.PlatformUnsupported)

HEADER = ("# agentflow user config: your personal settings, for every repository on this machine.\n"
          "# agentflow wrote this file once because there was none; it never rewrites it, so edit it as you like.\n"
          "# Keys: playbook §14 (Pack reference) and §17 (Workspace); `agentflow config show --effective` shows what "
          "applies.\n")
HINT = ("# No workspace.roots is set. To use --all views, add the folder that holds your repositories, for example:\n"
        "# workspace:\n"
        '#   roots: ["~/code"]\n')

_NO_ROOT = "workspace.roots can't name the repository's folder"


@dataclass(frozen=True)
class Seeded:
    """What `seed` did: `wrote` (the file is new), `present` (something was there, or the platform can't write it) or
    `failed` (`reason` says why; `path` is None when there is no user config path at all)."""

    outcome: Literal["wrote", "present", "failed"]
    path: Path | None
    root: str | None
    reason: str


def render(root: str | None) -> str:
    """The file text: a fixed comment header, then `workspace.roots` holding `root`, or a fixed commented hint."""
    if root is None:
        return HEADER + HINT
    return HEADER + yaml.safe_dump({"workspace": {"roots": [root]}}, default_flow_style=False, allow_unicode=True)


def _entry(parent: PurePath, home: PurePath) -> tuple[str | None, str]:
    if parent == home:
        return None, "the repository's folder is your home folder"
    if parent == parent.parent:
        return None, "the repository's folder is a filesystem root"
    if home.is_relative_to(parent):
        return None, "the repository's folder holds your home folder"
    if parent.is_relative_to(home):
        return "~/" + parent.relative_to(home).as_posix(), ""
    if parent.as_posix().startswith("/"):
        return parent.as_posix(), ""
    return None, _NO_ROOT


def root_entry(parent: PurePath, home: PurePath) -> tuple[str | None, str]:
    """`(entry, "")` for the `workspace.roots` entry that names `parent`, or `(None, reason)` when none can. An entry is
    kept only if the YAML `render` writes for it loads back through `layers.workspace_settings` as exactly that one."""
    entry, reason = _entry(parent, home)
    if entry is None:
        return None, reason
    try:
        loaded = yaml.safe_load(render(entry))["workspace"]
        if layers.workspace_settings(loaded).roots == (entry,):
            return entry, ""
    except (layers.LayerError, yaml.YAMLError, KeyError, TypeError, ValueError):
        pass
    return None, _NO_ROOT


def _reason(exc: BaseException) -> str:
    return str(exc) or type(exc).__name__


def _missing_parents(path: Path) -> list[Path]:
    """The folders above `path` that do not exist yet, deepest first."""
    missing: list[Path] = []
    folder = path.parent
    while not os.path.lexists(folder) and folder != folder.parent:
        missing.append(folder)
        folder = folder.parent
    return missing


def _remove_created(folders: list[Path]) -> None:
    """`rmdir` each folder the failed write may have made: only when empty, and an error is ignored."""
    for folder in folders:
        try:
            folder.rmdir()
        except OSError:
            pass


def seed(repo: Path) -> Seeded:
    """Create the user config once; see the module text. Never raises one of `SEED_ERRORS`."""
    try:
        path = layers.user_config_path()
    except SEED_ERRORS as exc:
        return Seeded("failed", None, None, _reason(exc))
    try:
        if os.path.lexists(path):
            return Seeded("present", path, None, "")
        home = Path.home().resolve()
        parent = pack.checkout_root(repo).resolve().parent
        root, reason = root_entry(parent, home)
        created = _missing_parents(path)
    except SEED_ERRORS as exc:
        return Seeded("failed", path, None, _reason(exc))
    try:
        safeio.write_new(path, render(root), mode=0o600)
    except (FileExistsError, safeio.SymlinkRefused, platform_compat.PlatformUnsupported):
        _remove_created(created)
        return Seeded("present", path, None, "")
    except SEED_ERRORS as exc:
        _remove_created(created)
        return Seeded("failed", path, None, _reason(exc))
    try:
        platform_compat.make_owner_only(path, directory=False)
    except SEED_ERRORS:
        pass
    return Seeded("wrote", path, root, reason)


def _shown(path: Path) -> str:
    """`path` as `~/...` when it is under the home folder, else as it is."""
    try:
        home = Path.home()
    except RuntimeError:
        return str(path)
    return "~/" + path.relative_to(home).as_posix() if path.is_relative_to(home) else str(path)


def _doctor_detail(seeded: Seeded) -> str:
    assert seeded.path is not None
    where = _shown(seeded.path)
    if seeded.root is not None:
        return f"created {where} (workspace.roots = {json.dumps([seeded.root], ensure_ascii=False)})"
    return f"created {where} (no workspace.roots: {seeded.reason})"


def _init_line(seeded: Seeded) -> str | None:
    """The line `init` prints for this outcome (before `printable`), or None when it prints nothing."""
    if seeded.outcome == "present":
        return None
    if seeded.outcome == "failed":
        where = _shown(seeded.path) if seeded.path is not None else "the user config"
        return f"note: {where} was not written: {seeded.reason}"
    assert seeded.path is not None
    where = _shown(seeded.path)
    if seeded.root is not None:
        return f"wrote {where}: workspace.roots is {json.dumps([seeded.root], ensure_ascii=False)}"
    return f"wrote {where}: no workspace.roots set ({seeded.reason}); add one to use --all views"


def report_init(repo: Path, out: TextIO) -> None:
    """Seed the user config for `init`, and write one line to `out` saying what happened (nothing when it was there)."""
    line = _init_line(seed(repo))
    if line is not None:
        print(doctor.printable(line), file=out)


def doctor_rows(repo: Path) -> list[doctor.Check]:
    """The `user config` row `doctor` shows when this call created the file; nothing otherwise."""
    seeded = seed(repo)
    if seeded.outcome != "wrote":
        return []
    return [doctor.Check("user config", "ok", doctor.printable(_doctor_detail(seeded)), "")]
