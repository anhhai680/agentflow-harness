"""Facts about a repository's folders, and what `init` proposes from them: where its lockfiles are, what kind of check
a CI step or gate is, which gates can have `inputs`, the CI test jobs and the frozen installs. Only `propose` reads the
repository (through git, with `detect`'s reader of the base branch); nothing here runs anything from it."""

from __future__ import annotations

import json
import posixpath
import re
import tomllib
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any

from agentflow import gitops
from agentflow.transitive_pin import workspace_owner

if TYPE_CHECKING:
    from agentflow.ci_tools import Stated

# The managers whose frozen-install command passed the check by hand: it passed on a matching lockfile, failed on a
# stale one and wrote nothing git would show. Yarn is not one: its install writes `.pnp.cjs` and its install state.
TESTED: tuple[str, ...] = ("pnpm", "npm", "uv")
FAST_WORDS = re.compile(r"\b(lint|ruff|eslint|flake8|mypy|pyright|tsc|typecheck|vet|clippy)\b", re.IGNORECASE)
MAX_CI_JOBS = 10
_VERSION = r"[0-9]+(\.[0-9]+){0,2}"  # matched in full: it is repository text that becomes part of a command

_MANAGERS = {"pnpm-lock.yaml": "pnpm", "package-lock.json": "npm", "npm-shrinkwrap.json": "npm", "yarn.lock": "yarn",
             "uv.lock": "uv"}
_MANIFESTS = {"pnpm": "package.json", "npm": "package.json", "yarn": "package.json", "uv": "pyproject.toml"}
_SETTINGS = {"pnpm": ("pnpm-workspace.yaml",), "yarn": (".yarnrc.yml",)}  # read by the install beside the lockfile
_PART = re.compile(r"[A-Za-z0-9_.@-]+")  # a folder name no YAML, glob or shell reads in another way
_KIND_WORDS = {  # the words of `detect`'s gate and fast-check lists, by kind, plus those of format and build
    "test": "test|tests|pytest|unittest|jest|vitest|tox",
    "lint": "lint|ruff|eslint|flake8|vet|clippy",
    "types": "mypy|pyright|tsc|typecheck|type[ -]check|types",
    "format": "format|fmt|prettier",
    "build": "build",
}
_KINDS = {kind: re.compile(rf"\b({words})\b", re.IGNORECASE) for kind, words in _KIND_WORDS.items()}
_EXPORT = re.compile(r"\bexport [A-Za-z_]\w*=[^\n]*")  # a gate script's env lines: their values name no check
_OPTION = re.compile(r"(?<!\S)--?[A-Za-z][\w-]*(=\S+)?")  # `--output-format=github` is no format check
Read = Callable[[str], "str | None"]


@dataclass(frozen=True)
class Lockfile:
    path: str
    folder: str  # "" is the repository's root
    manager: str  # "pnpm", "npm", "yarn" or "uv"


def lockfiles(paths: Iterable[str]) -> list[Lockfile]:
    """The lockfiles among `paths` (repository paths), sorted; those of installed packages are left out."""
    return [Lockfile(path, posixpath.dirname(path), _MANAGERS[posixpath.basename(path)]) for path in sorted(set(paths))
            if posixpath.basename(path) in _MANAGERS and "node_modules" not in path.split("/")]


def kinds(name: str, run: str) -> frozenset[str]:
    """The kinds of check (`test`, `lint`, `types`, `format`, `build`) a step or gate named `name` running `run` is."""
    text = f"{_OPTION.sub(' ', name).replace('_', ' ')}\n{_OPTION.sub(' ', _EXPORT.sub(' ', run))}"
    return frozenset(kind for kind, pattern in _KINDS.items() if pattern.search(text))


def ci_test_jobs(verify: list[str], gates: Mapping[str, dict], jobs: Mapping[str, str | None]) -> tuple[str, ...]:
    """The distinct CI jobs of the gates in the verify set that came from one and are no fast check, in order."""
    found = [job for name in verify if (job := jobs.get(name)) is not None and not FAST_WORDS.search(name)
             and not FAST_WORDS.search(gates.get(name, {}).get("run", ""))]
    return tuple(dict.fromkeys(found))[:MAX_CI_JOBS]


def _safe(folder: str) -> bool:
    """Whether `folder` can be written into a pack: a leading `@` is a reference, a leading `-` an option."""
    return not folder.startswith(("-", "@")) and all(
        _PART.fullmatch(part) and part not in (".", "..") for part in folder.split("/"))


def _uv_workspace(text: str | None) -> bool:
    """Whether this `pyproject.toml` declares a uv workspace; one that can't be read counts as declaring one."""
    if text is None:
        return True
    try:
        tool = tomllib.loads(text).get("tool")
    except (ValueError, RecursionError):
        return True
    uv = tool.get("uv") if isinstance(tool, dict) else None
    return isinstance(uv, dict) and "workspace" in uv


def _package(text: str | None) -> dict:
    try:
        data = json.loads(text) if text is not None else None
    except (ValueError, RecursionError):
        return {}
    return data if isinstance(data, dict) else {}


def _above(folder: str) -> list[str]:
    """The folders above `folder`, nearest first, ending with the root ""."""
    parts = folder.split("/")
    return ["/".join(parts[:depth]) for depth in range(len(parts) - 1, -1, -1)]


def _owner(folder: str, present: Collection[str], pnpm: Collection[str], read: Read) -> str:
    """The workspace file above `folder` that may include it, or "". Only package.json's list is judged: any
    pnpm-workspace.yaml, go.work or uv workspace above counts."""
    manifests = {path: read(path) for above in _above(folder)
                 if (path := posixpath.join(above, "package.json")) in present}
    if owner := workspace_owner(folder, manifests, pnpm):
        return owner
    for above in _above(folder):
        if (path := posixpath.join(above, "go.work")) in present:
            return path
        if (path := posixpath.join(above, "pyproject.toml")) in present and _uv_workspace(read(path)):
            return path
    return ""


def own_inputs(gates: Mapping[str, dict], paths: Collection[str],
               read: Read) -> tuple[dict[str, list[str]], list[str]]:
    """`inputs` for each gate that runs in a subfolder with its own lockfile and no workspace above it, and a note for
    each other subfolder gate. A root gate gets neither."""
    present = set(paths)
    locked = {lock.folder for lock in lockfiles(present)}
    pnpm = {posixpath.dirname(p) for p in present if posixpath.basename(p) == "pnpm-workspace.yaml"}
    inputs: dict[str, list[str]] = {}
    notes: list[str] = []
    for name, gate in gates.items():
        folder = posixpath.normpath(gate.get("cwd") or ".")
        if folder == ".":
            continue
        if not _safe(folder):
            why = "a folder whose name a glob could read in another way"
        elif folder not in locked:
            why = "which has no lockfile of its own"
        elif owner := _owner(folder, present, pnpm, read):
            why = f"below the workspace file `{owner}`"
        else:
            inputs[name] = [f"{folder}/**"]
            continue
        notes.append(f"`gates.{name}` runs in `{folder}`, {why}: set `inputs` on it if only some files can affect it")
    return inputs, notes


def _pin(folder: str, manager: str, read: Read) -> str | None:
    """What the nearest `packageManager` of `folder` or a folder above states for `manager`, as written."""
    from agentflow.ci_tools import manager_pin  # it imports `detect`, which imports this module

    for place in [folder, *(_above(folder) if folder else [])]:
        pin = manager_pin(read(posixpath.join(place, "package.json")), manager)
        if pin is not None:
            return pin
    return None


def _command(lock: Lockfile, versions: Sequence[Stated], read: Read) -> tuple[str | None, str]:
    """The frozen install of `lock`'s manager, or None and why there is none. The version is repository text that
    becomes a command, so only a plain one is used."""
    if lock.manager == "uv":
        return "uv lock --check", ""
    pin = _pin(lock.folder, lock.manager, read)
    if lock.manager == "yarn":
        if pin is not None and re.fullmatch(_VERSION, pin) and pin.split(".")[0].lstrip("0") not in (
                "", "1"):
            return "yarn install --immutable --mode=skip-build", ""
        return None, "no `packageManager` states Yarn 2 or later"
    if pin is None and lock.manager == "pnpm":
        pin = next((v.version for v in versions if v.tool == "pnpm"), None)
    if pin is None or not re.fullmatch(_VERSION, pin):
        return None, f"no plain {lock.manager} version is stated for it"
    flags = ("install --frozen-lockfile --lockfile-only --ignore-scripts" if lock.manager == "pnpm"
             else "ci --dry-run --ignore-scripts")
    return f"npx --yes {lock.manager}@{pin} {flags}", ""


def _inputs(lock: Lockfile, names: Sequence[str], read: Read) -> list[str]:
    """What the frozen install of `lock`'s folder reads: at a workspace's root, its members' manifests too."""
    prefix = f"{lock.folder}/" if lock.folder else ""
    manifest = _MANIFESTS[lock.manager]
    text = read(f"{prefix}{manifest}")
    if lock.manager == "uv":
        root = _uv_workspace(text)
    else:
        root = "workspaces" in _package(text) or (
            lock.manager == "pnpm" and read(f"{prefix}pnpm-workspace.yaml") is not None)
    return [f"{prefix}{'**/' if root else ''}{manifest}",
            *(f"{prefix}{name}" for name in [*names, *_SETTINGS.get(lock.manager, ())])]


def frozen_gates(found: Sequence[Lockfile], versions: Sequence[Stated], taken: Collection[str],
                 read: Read) -> tuple[dict[str, dict], list[str]]:
    """A frozen-install gate for each folder and manager of `found`, under names not in `taken`, and a note for each
    lockfile that gets none."""
    gates: dict[str, dict] = {}
    notes: list[str] = []
    groups: dict[tuple[str, str], list[Lockfile]] = {}
    for lock in found:
        groups.setdefault((lock.folder, lock.manager), []).append(lock)
    for (folder, manager), locks in groups.items():
        lock = locks[0]
        if folder and not _safe(folder):
            run, why = None, "its folder's name could be read in another way"
        elif manager not in TESTED:
            run, why = None, f"no {manager} command has passed the check by hand"
        else:
            run, why = _command(lock, versions, read)
        if run is None:
            notes.append(f"no frozen install proposed for `{lock.path}`: {why}")
            continue
        stem = f"{re.sub(r'[^A-Za-z0-9_]', '_', folder) or 'root'}_lockfile"
        name, number = stem, 1
        while name in taken or name in gates:
            number += 1
            name = f"{stem}_{number}"
        inputs = _inputs(lock, [posixpath.basename(other.path) for other in locks], read)
        gates[name] = {"run": run, **({"cwd": folder} if folder else {}), "inputs": inputs}
    return gates, notes


def propose(src: Any, detected: Iterable[str], gates: dict[str, dict], taken: Collection[str],
            notes: list[str]) -> dict[str, dict]:
    """`detect`'s step for the folders, over `src`, its reader of the base branch: add `inputs` to the `detected`
    gates of `gates` that can have them, add the notes, and return the frozen installs. A repository with no commit
    gets neither."""
    from agentflow import detect  # it imports this module
    from agentflow.ci_tools import stated  # it imports `detect`

    if src.ref is None:
        return {}
    sha = gitops.commit_at(src.repo, src.ref)
    paths = gitops.verified_tree_paths(src.repo, sha) if sha else None
    if paths is None:
        notes.append("the base branch's files can't be listed: no `inputs` or frozen install is proposed")
        return {}
    inputs, more = own_inputs({name: gates[name] for name in detected if name in gates}, paths, src.read)
    for name, globs in inputs.items():
        gates[name] = {**gates[name], "inputs": globs}
    found = lockfiles(paths)
    workflows = {}
    for name in src.ls(detect.WORKFLOWS) if found else []:
        path = f"{detect.WORKFLOWS}/{name}"
        if name.endswith((".yml", ".yaml")) and (text := src.read(path)) is not None:
            workflows[path] = text
    frozen, last = frozen_gates(found, stated(workflows, src.read), taken, src.read)
    notes[:] = dict.fromkeys([*notes, *more, *last])  # a file read twice is noted once
    return frozen
