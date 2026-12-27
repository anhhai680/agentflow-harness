"""The rules of the `resolutions` pin for a transitive npm patch bump, and for a consolidation of major lines, and the
two folder rules that keep `resolutions` in step with `overrides` and with pnpm-workspace.yaml.

Pure: it reads no file, clock, git or `gh`; the caller passes manifest texts, triage facts and events in. No function
raises on repository, alert or triage text. A manifest that cannot be judged, or a workspace pattern that cannot be
matched safely, fails closed.

An override key that holds a protocol is read in two ways, and each rule uses the reading that refuses more. An entry
is held to the package's rules (an exact version, the target, not removed) when either reading names the package. It may
differ from the base only when every reading does. So a key that may name another package can't hide a **changed**
redirect, at the price of refusing a change under a key such as `parent@npm:1.0.0/lodash`.
"""

from __future__ import annotations

import json
import re
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from types import MappingProxyType

from agentflow.guards import path_matches
from agentflow.vuln_bump import assess, parse_version
from agentflow.workspace_pins import problems

REQUIRED, OPTIONAL, SHAPE = "required", "optional", "shape"  # PinRule.mode; `optional` is the spec's "not required"
OK, REFUSED, CANNOT_RUN = "ok", "refused", "cannot_run"  # Verdict.status
MANIFEST_MAX = 1 << 20  # bytes of a package.json, for every read of one

_DEPENDENCY_FIELDS = ("dependencies", "devDependencies", "optionalDependencies", "peerDependencies")
_EXACT = re.compile(r"[0-9]+\.[0-9]+\.[0-9]+(?:-[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"
                    r"(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?", re.ASCII)
_PRE_RELEASE = re.compile(r"[0-9.]+-([0-9A-Za-z.-]+)", re.ASCII)
_PROTOCOL = re.compile(r"@[A-Za-z][A-Za-z0-9+.-]*:", re.ASCII)
_STARS = re.compile(r"\*+")
_LEADING = re.compile(r"(?:\./|/)*")
_MAX_VERSION_CHARS = 64
_MAX_QUOTE_CHARS = 64
_MAX_FIELDS = 20
_MAX_NAMED = 10  # workspace overrides named in one reason, before a count
_MAX_LABEL_CHARS = 256
_MAX_NESTED_LABEL_CHARS = 1024  # bounds how deep, and how large in memory, a walk of `overrides` can get
_MAX_PATTERN_CHARS = 256
_MAX_STAR_RUNS = 3


@dataclass(frozen=True)
class PinRule:
    package: str
    target: str  # the triage's target version, cleaned; "" when it is not an exact version
    first_patched: str  # the lowest version a new entry may have; "" when no patched version parses
    mode: str


@dataclass(frozen=True)
class Verdict:
    status: str
    reason: str = ""  # "" only when `ok`; one line
    fields: tuple[str, ...] = ()  # the package's entries, as `resolutions["lodash"]`; one that satisfies the pin first
    version: str = ""  # the value of fields[0] when it is an exact version


@dataclass(frozen=True)
class _Entry:
    names: tuple[str, ...]  # the packages its key can be read to name
    value: str | None  # None: not a string
    raw: str  # the value as one line of canonical JSON, what head and base are compared by
    sole: str = ""  # the one package the key names, "" when it may name two (a parent counts)


@dataclass(frozen=True)
class _Manifest:
    data: dict
    entries: dict[str, _Entry]  # every override, by label


# --------------------------------------------------------------------------- reading a package.json


def _no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    found = dict(pairs)
    if len(found) != len(pairs):
        raise ValueError("duplicate key")
    return found


def _parent_end(key: str) -> int:
    """The index of the `>` that ends a key's parents, or -1."""
    # a `>` after a space, `|` or `@` is part of a range (`b@>=1`), not the end of a parent
    return next((i for i in range(len(key) - 1, -1, -1) if key[i] == ">" and (i == 0 or key[i - 1] not in " |@")), -1)


def _name_in(key: str) -> str:
    """The package an override key ends in, without parents (`a>b`, `a/b`) or a range (`b@^1`)."""
    parts = key[_parent_end(key) + 1:].split("/")
    name = "/".join(parts[-2:]) if len(parts) > 1 and parts[-2].startswith("@") else parts[-1]
    at = name.find("@", 1)
    return name[:at] if at > 0 else name


def _names(key: str) -> tuple[str, ...]:
    """Both readings of a key: whole, and cut at the first `@<protocol>:`, whose text may hold `/` and `>`."""
    protocol = _PROTOCOL.search(key)
    return (_name_in(key), _name_in(key[:protocol.start()])) if protocol else (_name_in(key),)


def _sole(key: str) -> str:
    """The one package a key names with no parent (`b`, `**/b`, `b@^1`); "" for `a/b`, `a>b` and any other key."""
    names = set(_names(key))
    if len(names) != 1:
        return ""
    name = names.pop()
    rest = key.removeprefix("**/")
    tail = rest[len(name):]
    alone = not tail or (tail[0] == "@" and "/" not in tail and _parent_end(tail) == -1)
    return name if rest.startswith(name) and alone else ""


def _label(field: str, key: str) -> str:
    return f"{field}[{json.dumps(key)}]"


def _entry(key: str | None, value: object, *, nested: bool = False) -> _Entry:
    return _Entry(_names(key) if key is not None else (), value if isinstance(value, str) else None,
                  json.dumps(value, sort_keys=True), "" if nested or key is None else _sole(key))


def _entries(resolutions: dict, pnpm_overrides: dict, overrides: dict) -> dict[str, _Entry]:
    found = {_label(field, key): _entry(key, value)
             for field, pins in (("resolutions", resolutions), ("pnpm.overrides", pnpm_overrides))
             for key, value in pins.items()}
    # label, enclosing key, whether that key is itself under another, object
    stack: list[tuple[str, str | None, bool, dict]] = [("overrides", None, False, overrides)]
    while stack:
        label, enclosing, under, node = stack.pop()
        for key, value in node.items():
            child = _label(label, key)
            if len(child) > _MAX_NESTED_LABEL_CHARS:
                raise ValueError("overrides nested too deeply")
            named = enclosing if key == "." else key  # "." pins the package its object belongs to
            nested = under if key == "." else enclosing is not None
            if isinstance(value, dict):
                stack.append((child, named, nested, value))
            else:
                found[child] = _entry(named, value, nested=nested)
    return found


def _load(text: str | None) -> _Manifest | None:
    """The one reader of a package.json text; None when it is missing or unusable."""
    if text is None:
        return None
    try:
        data = json.loads(text.removeprefix("\ufeff"), object_pairs_hook=_no_duplicates)
        if not isinstance(data, dict):
            return None
        resolutions, overrides, pnpm = (data.get(field, {}) for field in ("resolutions", "overrides", "pnpm"))
        pnpm_overrides = pnpm.get("overrides", {}) if isinstance(pnpm, dict) else None
        if not (isinstance(resolutions, dict) and isinstance(overrides, dict) and isinstance(pnpm_overrides, dict)):
            return None
        return _Manifest(data, _entries(resolutions, pnpm_overrides, overrides))
    except (ValueError, RecursionError):
        return None


# --------------------------------------------------------------------------- versions


def _clean(text: str) -> str:
    text = text.strip().strip("`").strip()
    return text[1:] if text[:1] in ("v", "V") else text


def _is_exact(text: str | None) -> bool:
    return text is not None and len(text) <= _MAX_VERSION_CHARS and _EXACT.fullmatch(text) is not None


def _version(text: str) -> tuple[tuple[int, ...], str] | None:
    """(the numbers without trailing zeros, the pre-release or ""); build parts play no part in order."""
    numbers = parse_version(text)
    if numbers is None:
        return None
    while numbers and not numbers[-1]:
        numbers = numbers[:-1]
    pre = _PRE_RELEASE.match(_clean(text))
    return numbers, pre.group(1) if pre else ""


def _order(a: tuple[tuple[int, ...], str], b: tuple[tuple[int, ...], str]) -> int | None:
    """-1, 0 or 1; None for two different pre-releases of one version, which are not ordered."""
    if a[0] != b[0]:
        return 1 if a[0] > b[0] else -1
    if a[1] == b[1]:
        return 0
    if a[1] and b[1]:
        return None
    return -1 if a[1] else 1


def _rank(text: str) -> tuple[tuple[int, ...], bool, str]:
    numbers, pre = _version(text)
    return numbers, not pre, pre


def _floor(target: str, patched: Sequence[str]) -> str:
    """The highest patched version in the target's major line, else the lowest of all; "" when none parses."""
    found = [text for text in (_clean(p) for p in patched if isinstance(p, str)) if _version(text) is not None]
    major = parse_version(target)
    same = [text for text in found if major and parse_version(text)[:1] == major[:1]]
    if same:
        return max(same, key=_rank)
    return min(found, key=_rank, default="")


# --------------------------------------------------------------------------- the rule and the check


def _consolidates(facts: Mapping[str, object]) -> bool:
    """Whether the triage forces several locked major lines onto one version, which only the pin does."""
    if str(facts.get("method") or "").strip().lower() != "override":
        return False
    # the brackets and quotes are those of a JSON list, which the run keeps as its text
    versions = (parse_version(part.strip(" []'\"")) for part in str(facts.get("locked_versions") or "").split(","))
    return len({version[0] for version in versions if version}) > 1


def _mode(facts: Mapping[str, object]) -> str:
    if assess(facts).major:
        return REQUIRED if _consolidates(facts) else SHAPE
    label =str(facts.get("bump") or "").strip().lower()
    current, target = (parse_version(str(facts.get(key) or "")) for key in ("current_version", "target_version"))
    if label == "minor" and current is not None and target is not None and (current + (0, 0))[:2] != (
            target + (0, 0))[:2]:
        return OPTIONAL
    return REQUIRED  # a label or a version that is unusable, or contradicts the other, never drops the requirement


def rule_for(ecosystem: str, triage_facts: Mapping[str, object], fork_manifest_text: str | None, package: str,
             patched: Sequence[str]) -> PinRule | None:
    """The pin rule of an alert; None for an ecosystem other than npm and for a package the fork commit's manifest
    lists itself. A manifest that cannot be read lists nothing."""
    if ecosystem != "npm":
        return None
    fork = _load(fork_manifest_text)
    if fork is not None and any(isinstance(listed := fork.data.get(field), dict) and package in listed
                                for field in _DEPENDENCY_FIELDS):
        return None
    target = _clean(str(triage_facts.get("target_version") or ""))
    target = target if _is_exact(target) else ""
    return PinRule(package, target, _floor(target, patched), _mode(triage_facts))


def _compare(rule: PinRule, label: str, entry: _Entry, before: _Entry | None) -> tuple[str, str] | None:
    """One of the package's exact entries against the base's, the target and the patched version."""
    pin = f"{label[:_MAX_LABEL_CHARS]} = {repr(entry.value)[:_MAX_QUOTE_CHARS]}"
    changed = before is None or before.raw != entry.raw
    if not rule.target:
        if changed:
            return REFUSED, f"{pin} is new or changed, and the triage names no exact target version"
        return CANNOT_RUN, f"{pin} cannot be compared: the triage names no exact target version"
    version = _version(entry.value)
    target = repr(rule.target)[:_MAX_QUOTE_CHARS]
    against = _order(version, _version(rule.target))
    if not changed:
        if against is None:
            return REFUSED, f"{pin} is not ordered against the target {target}"
        return (REFUSED, f"{pin} is below the target {target}") if against < 0 else None
    if against != 0:
        return REFUSED, f"{pin} is not the target {target}"
    floor = _version(rule.first_patched)
    if floor is None:
        return CANNOT_RUN, f"{pin} cannot be compared: the alert names no patched version that can be read"
    patched = repr(rule.first_patched)[:_MAX_QUOTE_CHARS]
    above = _order(version, floor)
    if above is None:
        return REFUSED, f"{pin} is not ordered against the patched version {patched}"
    if above < 0:
        return REFUSED, f"{pin} is below the patched version {patched}"
    if before is not None and _is_exact(before.value) and _order(version, _version(before.value)) in (None, -1):
        return REFUSED, f"{pin} is lowered from {repr(before.value)[:_MAX_QUOTE_CHARS]}"
    return None


def _judge(rule: PinRule, head: dict[str, _Entry], base: dict[str, _Entry], wanted: tuple[str, ...],
           also: Collection[str], copies: Mapping[str, str]) -> tuple[str, str] | None:
    """The first failure as (status, reason), or None."""
    copied = {_label("resolutions", key): value for key, value in copies.items()}
    mine = {label: entry for label, entry in head.items() if rule.package in entry.names}
    for label, entry in mine.items():
        if not _is_exact(entry.value):
            shown = entry.raw if entry.value is None else repr(entry.value)
            return REFUSED, f"{label[:_MAX_LABEL_CHARS]} is not an exact version: {shown[:_MAX_QUOTE_CHARS]}"
    if rule.mode == SHAPE:
        return None
    for label, entry in mine.items():
        if failed := _compare(rule, label, entry, base.get(label)):
            return failed
    for label, entry in base.items():
        if rule.package in entry.names and label not in head:
            return REFUSED, f"{label[:_MAX_LABEL_CHARS]} was removed"
    for label in {**head, **base}:
        now, before = head.get(label), base.get(label)
        entry = now or before
        if set(entry.names) == {rule.package} or entry.sole in also or (now and before and now.raw == before.raw):
            continue
        if now and label in copied and now.value == copied[label]:
            continue  # a copy of an override the workspace file already had
        change = "added" if before is None else "removed" if now is None else "changed"
        return REFUSED, f"{label[:_MAX_LABEL_CHARS]} was {change}: its key names, or may name, another package"
    if rule.mode == REQUIRED and not any(label in mine for label in wanted):
        return REFUSED, f"resolutions has no entry for {repr(rule.package)[:_MAX_QUOTE_CHARS]}"
    return None


def check(rule: PinRule, head_manifest_text: str | None, base_manifest_text: str | None,
          also: Collection[str] = (), copies: Mapping[str, str] = MappingProxyType({})) -> Verdict:
    """Whether the manifest to be pushed (`head`) holds the pin `rule` asks for, compared with the merge base's.
    `also` names the other targets of the same manifest: an entry whose key names only one of them is not another
    package's. It is not judged here, so each of them needs its own `check` of this manifest. `copies` are the
    overrides pnpm-workspace.yaml holds unchanged since the merge base: `resolutions` may repeat one, key and value."""
    base = _load(base_manifest_text)
    if base is None:
        return Verdict(CANNOT_RUN, "package.json at the merge base is missing or cannot be read")
    if rule.mode == REQUIRED and not rule.target:
        return Verdict(CANNOT_RUN, "the triage names no exact target version")
    head = _load(head_manifest_text)
    if head is None:
        return Verdict(REFUSED, "package.json is missing or cannot be read: it must be a JSON object with no duplicate "
                                "key, whose override fields are objects")
    wanted = (_label("resolutions", rule.package), _label("resolutions", f"**/{rule.package}"))
    mine = sorted((label for label, entry in head.entries.items() if rule.package in entry.names),
                  key=lambda label: label not in wanted)
    first = head.entries[mine[0]].value if mine else None
    status, reason = _judge(rule, head.entries, base.entries, wanted, also, copies) or (OK, "")
    return Verdict(status, reason, tuple(label[:_MAX_LABEL_CHARS] for label in mine[:_MAX_FIELDS]),
                   first if _is_exact(first) else "")


# --------------------------------------------------------------------------- the folder rules


def resolutions_of(manifest_text: str | None) -> dict[str, object] | None:
    """A package.json's `resolutions`, {} when it has none; None: the manifest can't be read."""
    manifest = _load(manifest_text)
    return None if manifest is None else manifest.data.get("resolutions", {})


def _shown(entry: _Entry) -> str:
    return (entry.raw if entry.value is None else repr(entry.value))[:_MAX_QUOTE_CHARS]


def override_problem(head_text: str | None, base_text: str | None, targets: Mapping[str, str]) -> str:
    """Why npm's `overrides` and `resolutions` disagree about a target, or "". A new or changed override of a target
    needs `resolutions` to hold it too; wherever both do, the versions are equal."""
    head, base = _load(head_text), _load(base_text)
    if head is None:
        return "package.json is missing or cannot be read"
    before = base.entries if base else {}  # no readable base: every entry is new
    for label, entry in head.entries.items():
        if not label.startswith("overrides["):
            continue
        same_key = "resolutions" + label.removeprefix("overrides")  # only a flat override can have one
        for package in (name for name in entry.names if name in targets):
            others = [same_key] if same_key in head.entries else [
                at for at, other in head.entries.items() if at.startswith("resolutions[") and package in other.names]
            for at in others:
                if head.entries[at].raw != entry.raw:
                    return (f"{label[:_MAX_LABEL_CHARS]} is {_shown(entry)}, "
                            f"and {at[:_MAX_LABEL_CHARS]} is {_shown(head.entries[at])}")
            if not others and (label not in before or before[label].raw != entry.raw):
                return (f"{label[:_MAX_LABEL_CHARS]} is new or changed, and resolutions has no entry for "
                        f"{repr(package)[:_MAX_QUOTE_CHARS]}")
    return ""


def workspace_problem(resolutions: Mapping[str, object], head: Mapping[str, str], targets: Mapping[str, str],
                      base: Mapping[str, str] = MappingProxyType({})) -> str:
    """Why an override of the workspace file (`head`; `base` at the merge base) may not stand, or "". A target's override
    is its exact target version, and `resolutions` then stands in for every override. An empty one stands in for nothing,
    as pnpm reads the workspace file, so only the overrides the branch added or changed are judged."""
    for key, value in head.items():
        if not resolutions and base.get(key) == value:
            continue
        for package in (name for name in _names(key) if name in targets):
            override = f"pnpm-workspace.yaml: the override {repr(key)[:_MAX_QUOTE_CHARS]}"
            if not targets[package]:
                return f"{override} names a target, and the triage names no exact target version"
            if value != targets[package]:  # `resolutions` is held to the same value below
                return (f"{override} is {repr(value)[:_MAX_QUOTE_CHARS]}, "
                        f"not the target {repr(targets[package])[:_MAX_QUOTE_CHARS]}")
    if not resolutions:
        return ""
    found = problems(head, resolutions)
    if not found:
        return ""
    more = f"; and {len(found) - _MAX_NAMED} more" if len(found) > _MAX_NAMED else ""
    return ("resolutions does not hold every override of pnpm-workspace.yaml: "
            f"{'; '.join(found[:_MAX_NAMED])}{more}")


# --------------------------------------------------------------------------- workspaces and events


def _covers(pattern: object, folder: str) -> bool:
    """Whether a `workspaces` pattern includes `folder`; a pattern that cannot be judged does."""
    if not isinstance(pattern, str):
        return True
    if pattern.startswith("!") and not pattern.startswith("!("):
        return False  # an exclusion never takes a folder out: that could only hide an owner
    # `***` or longer is refused, so each run is at most one `**` and the regex has at most _MAX_STAR_RUNS quantifiers
    if (len(pattern) > _MAX_PATTERN_CHARS or len(_STARS.findall(pattern)) > _MAX_STAR_RUNS or "***" in pattern
            or any(char in pattern for char in "{[(\\")):
        return True
    pattern = pattern[_LEADING.match(pattern).end():].rstrip("/")
    if pattern in ("", "."):
        return False
    if any(part in ("", ".", "..") for part in pattern.split("/")):
        return True
    # a trailing `/**` also matches the folder before it
    return path_matches(folder, pattern) or (pattern.endswith("/**") and path_matches(folder, pattern[:-3]))


def _declares(text: str | None, folder: str) -> bool:
    manifest = _load(text)
    if manifest is None:
        return True
    declared = manifest.data.get("workspaces")
    if isinstance(declared, dict):
        declared = declared.get("packages")
    if declared is None:
        return False
    return not isinstance(declared, list) or any(_covers(pattern, folder) for pattern in declared)


def workspace_owner(folder: str, manifests: Mapping[str, str | None], pnpm_folders: Collection[str]) -> str:
    """The path of the nearest file above `folder` (a repository path, "" for the root) that makes it part of a
    workspace, or "". `manifests` maps each ancestor package.json that exists to its text (None: it cannot be read),
    and `pnpm_folders` are the folders that hold a pnpm-workspace.yaml."""
    parts = folder.split("/") if folder else []
    for depth in range(len(parts) - 1, -1, -1):
        above = "/".join(parts[:depth])
        prefix = f"{above}/" if above else ""
        manifest = f"{prefix}package.json"
        if manifest in manifests and _declares(manifests[manifest], "/".join(parts[depth:])):
            return manifest
        if above in pnpm_folders:
            return f"{prefix}pnpm-workspace.yaml"
    return ""


def last_passed(events: Sequence[Mapping], tree: str) -> dict | None:
    """The last `pin_checked` event on `tree` when it passed, else None: a later refusal beats an earlier pass."""
    if not tree:
        return None
    last = next((e for e in reversed(events) if e.get("type") == "pin_checked" and e.get("tree") == tree), None)
    return last if last is not None and last.get("ok") is True else None
