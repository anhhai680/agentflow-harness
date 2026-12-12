"""The feature map reader (`docs/feature-map.md`): its entries as `Feature`s, the ones a change touches, and the
block that names them to the verify step. Pure: it reads no file and no clock, and the map text is repository
content, so every parse failure skips an entry and nothing raises.

An entry is a `` ### `<id>`: <title> `` heading up to the next `##` or `###` heading. Its `- **See it work:**` and
`- **Code:** ` bullets may continue on lines indented by two spaces or more. An entry needs a valid id (the one a
verification criterion binds with), a See it work text and at least one Code link that stays inside the repository."""
from __future__ import annotations

import posixpath
import re
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from agentflow.hitl import clean_fact
from agentflow.verification import FEATURE_ID, MAX_TEXT

MAP_MAX = 1 << 20  # characters of the map that are read
FEATURES_MAX = 20  # features the block describes; the rest are named by id
CODE_MAX = 50  # Code links kept per entry

_HEADING = re.compile(r"^###\s+`([^`\n]*)`:[ \t]*(.*)$")
_ANY_HEADING = re.compile(r"^#{2,3}\s")
_SEE = "- **See it work:**"
_CODE = "- **Code:**"
_LINK = re.compile(r"\]\(([^()\s]*)\)")
_SCHEME = re.compile(r"^[A-Za-z][A-Za-z0-9+.-]*:")

_HEAD = ("This branch changes code of these features of the feature map. Account for each one: run its See it work "
         "check and bind the criterion with `feature`, or list it in `not_verified` with `feature` and the reason.")


@dataclass(frozen=True)
class Feature:
    id: str
    title: str
    see: str
    code: tuple[str, ...]  # repository-relative posix paths


def _target(raw: str, map_dir: str) -> str:
    """One link target as a repository-relative path, or `""` when it is not one (a URL, an absolute path, a
    path that leaves the repository, or something that is not a plain path)."""
    target = raw.split("#", 1)[0]
    if not target or target.startswith("/") or _SCHEME.match(target) or "\\" in target:
        return ""
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in target):
        return ""
    path = posixpath.normpath(posixpath.join(map_dir, target))
    if path in (".", "..") or path.startswith("../") or path.startswith("/"):
        return ""
    return path


def _bullets(body: list[str]) -> dict[str, str]:
    """The text of the See it work and Code bullets of an entry, each joined with its continuation lines."""
    found: dict[str, list[str]] = {}
    current: list[str] | None = None
    for line in body:
        for label in (_SEE, _CODE):
            if line.startswith(label):
                current = found.setdefault(label, [])
                current.append(line[len(label):].strip())
                break
        else:
            if current is not None and line.startswith("  ") and line.strip():
                current.append(line.strip())
            else:
                current = None
    return {label: " ".join(part for part in parts if part) for label, parts in found.items()}


def parse(text: str, map_path: str) -> tuple[Feature, ...]:
    """The map's well-formed entries in map order. A malformed entry (a bad or repeated id, no See it work text, no
    usable Code link) is skipped and the others are kept."""
    map_dir = posixpath.dirname(map_path)
    entries: list[tuple[str, str, list[str]]] = []
    open_entry: tuple[str, str, list[str]] | None = None
    for line in text[:MAP_MAX].splitlines():
        if _ANY_HEADING.match(line):
            open_entry = None
            match = _HEADING.match(line)
            if match:
                open_entry = (match.group(1), match.group(2).strip(), [])
                entries.append(open_entry)
        elif open_entry is not None:
            open_entry[2].append(line)
    features: list[Feature] = []
    seen: set[str] = set()
    for fid, title, body in entries:
        if not FEATURE_ID.fullmatch(fid) or fid in seen:
            continue
        seen.add(fid)
        bullets = _bullets(body)
        see = bullets.get(_SEE, "")
        paths: list[str] = []
        for link in _LINK.findall(bullets.get(_CODE, "")):
            path = _target(link, map_dir)
            if path and path not in paths:
                paths.append(path)
        if see and paths:
            features.append(Feature(fid, title, see, tuple(paths[:CODE_MAX])))
    return tuple(features)


def touched(features: Sequence[Feature], changed: Collection[str]) -> tuple[Feature, ...]:
    """The features with a Code path among the changed paths, in map order."""
    return tuple(f for f in features if any(path in changed for path in f.code))


def _line(raw: str) -> str:
    """One text as one clean line, cut to MAX_TEXT with a trailing `…`."""
    text = clean_fact(raw)  # already cut to hitl.FACT_MAX, so the cut is judged on the raw text, as verification does
    return text[: MAX_TEXT - 1] + "…" if len(raw) > MAX_TEXT else text[:MAX_TEXT]


def block(features: Sequence[Feature]) -> str:
    """The prompt block that names the touched features: one line each for the first FEATURES_MAX, then one line
    naming the others by id. `""` for no features."""
    if not features:
        return ""
    lines = [_HEAD]
    for feature in features[:FEATURES_MAX]:
        lines.append(f"- `{feature.id}`: {_line(feature.title)}. See it work: {_line(feature.see)}")
    rest = features[FEATURES_MAX:]
    if rest:
        lines.append("- also touched: " + ", ".join(f"`{f.id}`" for f in rest))
    return "\n".join(lines)
