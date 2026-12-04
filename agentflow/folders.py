"""The folders under the home directory, listed one level at a time for the dashboard's folder picker.

A path is `~` or `~/name/...`; a browser names it, so it is untrusted. Each name is checked, then every folder on the
way is read with `lstat` and must be a real folder: a symlink, a file or a name that cannot be read is `NotFound`,
with one message, so a probe learns nothing. Only folder names and two marks (a `.git` and a `.agentflow/config.yaml`
that exist) are ever returned: no file name, and nothing inside a repository. The one race between the `lstat` of a
folder and the `scandir` of it is accepted: using it takes write access to the home folder."""

from __future__ import annotations

import os
import stat as stat_mod
from pathlib import Path

from . import pack, repo_set

MAX_NAMES = 32  # the folders deep a path may go
MAX_NAME_BYTES = 255  # one name's length in UTF-8


class BadPath(ValueError):
    """The text is not `~` or `~/...` (HTTP 400)."""


class NotFound(LookupError):
    """No such folder, whatever the cause (HTTP 404)."""


def _no_folder() -> NotFound:
    return NotFound("no such folder")


def _name_ok(part: str) -> bool:
    if not part or part.startswith(".") or "\0" in part:
        return False
    try:
        return len(part.encode("utf-8")) <= MAX_NAME_BYTES
    except UnicodeEncodeError:
        return False


def parse(text: str) -> tuple[str, ...]:
    """The folder names of a `~` path: `~` is `()`, `~/a/b` is `("a", "b")`."""
    if text == "~":
        return ()
    if not text.startswith("~/"):
        raise BadPath("path must be ~ or start with ~/")
    parts = text[2:].split("/")
    if len(parts) > MAX_NAMES or not all(_name_ok(p) for p in parts):
        raise _no_folder()
    return tuple(parts)


def _is(path: Path, kind) -> bool:
    try:
        return kind(os.lstat(path).st_mode)
    except OSError:
        return False


def _walk(home: Path, names: tuple[str, ...]) -> Path:
    """The folder `names` lead to below `home`, each a real folder (never a symlink)."""
    folder = home
    for name in names:
        folder = folder / name
        if not _is(folder, stat_mod.S_ISDIR):
            raise _no_folder()
    return folder


def _is_repo(folder: Path) -> bool:
    git = folder / ".git"
    return _is(git, stat_mod.S_ISDIR) or _is(git, stat_mod.S_ISREG)


def _has_pack(folder: Path) -> bool:
    root = folder / pack.PACK_DIR
    return _is(root, stat_mod.S_ISDIR) and _is(root / "config.yaml", stat_mod.S_ISREG)


def _count(folder: Path, depth: int, exclude: tuple[str, ...], budget: repo_set.Budget) -> int | None:
    """The repositories below `folder` that a workspace root there would hold, or None when the walk's budget has run
    out (before it, or by the time it ended: the count may be short)."""
    if budget.left <= 0:
        return None
    found = repo_set._children(folder, [], "", depth, exclude, budget)
    if budget.left <= 0:
        return None
    return sum(1 for p in found if not repo_set._excluded_folder(p, exclude))


def _label(names: tuple[str, ...]) -> str:
    return "~/" + "/".join(names) if names else "~"


def listing(home: Path, names: tuple[str, ...], depth: int, exclude: tuple[str, ...]) -> dict:
    """The folders directly inside `~/names`, each with its marks and its count of repositories inside."""
    folder = _walk(home, names)
    try:
        with os.scandir(folder) as scan:
            found = sorted(scan, key=lambda e: e.name)
    except OSError:
        raise _no_folder() from None
    truncated = len(found) > repo_set.MAX_CHILDREN
    budget = repo_set.Budget(repo_set.MAX_FOLDERS)
    total = None if _is_repo(folder) else _count(folder, depth, exclude, budget)
    entries = []
    for child in found[:repo_set.MAX_CHILDREN]:
        try:
            if child.name.startswith(".") or child.is_symlink() or not child.is_dir(follow_symlinks=False):
                continue
            child.name.encode("utf-8")
        except (OSError, UnicodeEncodeError):
            continue
        path = Path(child.path)
        repo = _is_repo(path)
        entries.append({"name": child.name, "repo": repo, "pack": _has_pack(path),
                        "inside": None if repo else _count(path, depth, exclude, budget)})
    return {"path": _label(names), "parent": _label(names[:-1]) if names else None, "found": total,
            "entries": entries, "truncated": truncated}


def stat(home: Path, names: tuple[str, ...], depth: int, exclude: tuple[str, ...]) -> dict:
    """The folder `~/names` itself: how many repositories a root there would hold, and its two marks."""
    folder = _walk(home, names)
    repo = _is_repo(folder)
    found = None if repo else _count(folder, depth, exclude, repo_set.Budget(repo_set.MAX_FOLDERS))
    return {"found": found, "repo": repo, "pack": _has_pack(folder)}
