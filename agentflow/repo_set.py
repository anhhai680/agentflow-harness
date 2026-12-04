"""The repositories a workspace holds, found from the user's `workspace` settings.

A scan reads directory names and the existence of `.git` and `.agentflow/config.yaml`, and nothing inside a
repository: nothing is opened or run there. The one subprocess is the `git rev-parse --git-common-dir` that
`pack.checkout_root` starts to find a repository's main checkout."""

from __future__ import annotations

import os
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from . import layers, pack

MAX_CHILDREN = 2000  # the children of one folder that a scan examines; the rest are ignored
MAX_FOLDERS = 5000  # the folders below one root that a scan lists; the rest are ignored


@dataclass(frozen=True)
class RepoRef:
    id: str  # `pack.repo_id` of the main checkout: the name of its state dir
    name: str  # the folder name, or `name (parent folder)` when another repository has the same name
    path: Path  # the main checkout, resolved
    state: Literal["live", "not_set_up"]  # `live` when the checkout has a `.agentflow/config.yaml`


@dataclass(frozen=True)
class Skipped:
    entry: str  # the settings entry as written
    reason: str


@dataclass(frozen=True)
class RepoSet:
    settings: layers.WorkspaceSettings
    repos: tuple[RepoRef, ...]
    skipped: tuple[Skipped, ...]

    @property
    def live(self) -> tuple[RepoRef, ...]:
        return tuple(r for r in self.repos if r.state == "live")


class NoWorkspace(Exception):
    """The user's settings name no root and no repository."""


_UNREADABLE = (OSError, RuntimeError, ValueError)  # what a probe or a resolve of an odd path can raise


def _is_checkout(path: Path) -> bool:
    return (path / ".git").exists()  # a folder in a main checkout, a file in a linked worktree


def _probe(check, path: Path) -> bool:
    """`check(path)` (a `Path` test), with a path that cannot be probed counting as a no."""
    try:
        return bool(check(path))
    except _UNREADABLE:
        return False


class Budget:
    """How many more folders a walk may list below its root; each folder listed spends one."""

    def __init__(self, left: int) -> None:
        self.left = left


def _children(root: Path, skipped: list[Skipped], entry: str, depth: int = layers.DEFAULT_WORKSPACE_DEPTH,
              exclude: tuple[str, ...] = (), budget: Budget | None = None) -> list[Path]:
    """The folders below `root`, at most `depth` levels down, that look like repositories: not hidden, not a
    symlink, holding `.git`. A repository's folder is never searched further, and neither is a folder below the root
    that `exclude` names. Each listing is read whole, but at most `MAX_CHILDREN` of its names are examined, in name
    order, and at most `MAX_FOLDERS` folders are listed below the root (a `budget` the caller passes is spent
    instead, shared with its other walks; the `Skipped` note is then the caller's to make). An unreadable folder
    below the root is simply not searched."""
    out: list[Path] = []
    own = budget is None
    if budget is None:
        budget = Budget(MAX_FOLDERS)
    refused = False

    def walk(folder: Path, level: int) -> None:
        nonlocal refused
        if folder != root:
            if budget.left <= 0:
                if own and not refused:
                    skipped.append(Skipped(entry, f"more than {MAX_FOLDERS} folders searched; the rest are ignored"))
                refused = True
                return
            budget.left -= 1
        try:
            with os.scandir(folder) as scan:
                found = sorted(scan, key=lambda e: e.name)
        except OSError as exc:
            if folder == root:
                skipped.append(Skipped(entry, f"cannot be read: {exc.strerror or exc}"))
            return
        if len(found) > MAX_CHILDREN:
            where = entry if folder == root else f"{entry}: {_label(folder)}"
            skipped.append(Skipped(where, f"more than {MAX_CHILDREN} entries; the rest are ignored"))
            found = found[:MAX_CHILDREN]
        for child in found:
            try:
                if child.name.startswith(".") or child.is_symlink() or not child.is_dir(follow_symlinks=False):
                    continue
            except OSError:
                continue
            path = Path(child.path)
            if _probe(_is_checkout, path):  # an unreadable child is not a candidate
                out.append(path)
            elif level < depth and not _excluded_folder(path, exclude):
                walk(path, level + 1)

    walk(root, 1)
    return out


def home_path(path: Path) -> str:
    """`path` as a user file writes it: `~` or `~/...` under the home directory, else as it is."""
    try:
        home, path = Path.home().resolve(), Path(path).resolve()
    except (OSError, RuntimeError):
        return str(path)
    if path == home:
        return "~"
    return "~/" + path.relative_to(home).as_posix() if path.is_relative_to(home) else str(path)


def _excluded_folder(folder: Path, exclude: tuple[str, ...]) -> bool:
    """`folder` (below a root, not a repository) is named by `exclude`, so a deeper scan does not enter it."""
    try:
        return _excluded(folder.resolve(), exclude)
    except _UNREADABLE:  # a folder that cannot be resolved is not entered either
        return True


def _excluded(checkout: Path, exclude: tuple[str, ...]) -> bool:
    for entry in exclude:
        if "/" in entry or entry.startswith("~"):
            try:
                if Path(entry).expanduser().resolve() == checkout:
                    return True
            except _UNREADABLE:  # an entry that cannot be resolved matches nothing
                continue
        elif entry == checkout.name:
            return True
    return False


def _is_utf8(path: Path) -> bool:
    try:
        str(path).encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def _label(path: Path) -> str:
    """A folder's name for a reason line, with any byte that is not UTF-8 replaced."""
    return path.name.encode("utf-8", "replace").decode("utf-8")


def _main_checkout(candidate: Path) -> Path | None:
    """The main checkout holding `candidate`, or None when it is not one: git names no checkout (a submodule's
    `.git` file leads into its superproject's `.git/modules`) or the path cannot be probed."""
    try:
        checkout = pack.checkout_root(candidate)
        return checkout if (checkout / ".git").is_dir() else None
    except _UNREADABLE:
        return None


def root_folders(settings: layers.WorkspaceSettings) -> tuple[Path, ...]:
    """The `roots` of `settings` that are folders, each resolved as `resolve` resolves it; one that can't be read
    or isn't a folder is left out. Never raises."""
    out: list[Path] = []
    for entry in settings.roots:
        try:
            root = Path(entry).expanduser()
            if root.is_dir():
                out.append(root.resolve())
        except _UNREADABLE:
            continue
    return tuple(out)


def resolve(settings: layers.WorkspaceSettings) -> RepoSet:
    """The repositories of `settings`: each root's repositories in name order, up to `settings.depth` folder
    levels down (1: its children only), then the `repos` entries, each as
    its main checkout and once, with `exclude` applied last. An entry that cannot be read is `Skipped`
    (a root's unreadable child is simply not a candidate); nothing here raises for one bad path."""
    skipped: list[Skipped] = []
    # the path; the `repos` entry that named it (None for a root's child); and for a root's child, its root
    # (resolved) with the root entry as written
    candidates: list[tuple[Path, str | None, tuple[Path, str] | None]] = []
    for entry in settings.roots:
        try:
            root = Path(entry).expanduser()
            is_folder = root.is_dir()
            resolved_root = root.resolve() if is_folder else root
        except _UNREADABLE as exc:
            skipped.append(Skipped(entry, f"cannot be read: {exc}"))
            continue
        if not is_folder:
            skipped.append(Skipped(entry, "is not a folder"))
            continue
        candidates.extend((child, None, (resolved_root, entry))
                          for child in _children(root, skipped, entry, settings.depth, settings.exclude))
    for entry in settings.repos:
        try:
            path = Path(entry).expanduser()  # named by the developer, so a symlink is followed
            named = path.is_dir() and _is_checkout(path)
        except _UNREADABLE as exc:
            skipped.append(Skipped(entry, f"cannot be read: {exc}"))
            continue
        if named:
            candidates.append((path, entry, None))
        else:
            skipped.append(Skipped(entry, "is not a git checkout"))
    seen: set[Path] = set()
    checkouts: list[Path] = []
    for candidate, entry, from_root in candidates:
        checkout = _main_checkout(candidate)
        if checkout is None:
            if entry is not None:
                skipped.append(Skipped(entry, "is not a git checkout"))
            elif from_root is not None:
                skipped.append(Skipped(
                    from_root[1], f"{_label(candidate)}: not a standalone git checkout (a submodule, or git refused it)"))
            continue
        if not _is_utf8(checkout):  # such a name can't be put in JSON or addressed in a URL
            skipped.append(Skipped(entry or from_root[1], f"{_label(candidate)}: its path is not valid UTF-8"))
            continue
        if from_root is not None and (checkout == from_root[0] or not checkout.is_relative_to(from_root[0])):
            skipped.append(Skipped(
                from_root[1], f"{_label(candidate)}: its main checkout {checkout} is outside this root"))
            continue
        drop = checkout in seen or _excluded(checkout, settings.exclude)
        seen.add(checkout)
        if not drop:
            checkouts.append(checkout)
    shared = Counter(c.name for c in checkouts)
    repos = tuple(
        RepoRef(
            pack.repo_id(c),
            f"{c.name} ({c.parent.name})" if shared[c.name] > 1 else c.name,
            c,
            "live" if _probe(Path.is_file, c / pack.PACK_DIR / "config.yaml") else "not_set_up",
        )
        for c in checkouts
    )
    return RepoSet(settings, repos, tuple(skipped))


def from_user_config() -> RepoSet:
    """The workspace of the user's config file; `NoWorkspace` when it names none, `layers.LayerError` when the
    file is unusable."""
    settings = layers.load_user_settings().workspace
    if not settings.roots and not settings.repos:
        try:
            where = str(layers.user_config_path())
        except RuntimeError:  # no home directory
            where = "your user config file"
        raise NoWorkspace(f"no workspace: set workspace.roots in {where}")
    return resolve(settings)
