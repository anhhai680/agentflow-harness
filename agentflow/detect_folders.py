"""Pure facts about a repository's folders: where its lockfiles are, and what kind of check a CI step or gate is."""

from __future__ import annotations

import posixpath
import re
from collections.abc import Iterable
from dataclasses import dataclass

_MANAGERS = {"pnpm-lock.yaml": "pnpm", "package-lock.json": "npm", "npm-shrinkwrap.json": "npm", "yarn.lock": "yarn",
             "uv.lock": "uv"}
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
