"""The rules of a vuln run over several targets: what its targets are, which alerts are left out, and which targets
are still kept.

A target is one `(ecosystem, package, manifest)` with its open alerts. Pure: it reads no file, clock, git or `gh`;
the inputs are the facts of `alert.json`, a parsed alerts listing and the run's own events, all of them untrusted.
Nothing here returns a description, a summary or a reference.
"""
from __future__ import annotations

from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass

from agentflow import vuln

Key = tuple[str, str, str]  # (ecosystem, package, manifest)

# The values GitHub documents for an alert's `dependency.scope` and `dependency.relationship`.
SCOPES = ("development", "runtime")
RELATIONSHIPS = ("direct", "transitive", "unknown", "inconclusive")

NO_PATCH = "no patched version yet"
UNREADABLE = "the alert could not be read"
NO_MANIFEST = "the manifest is not a file at project.fork_from"
HELD = "held by run {run}"
SKIPPED = "skipped at triage: {reason}"
NOT_REPRODUCED = "the probe did not name it before the patch"
REASON_MAX = 300  # characters of a reason, which is always one line


@dataclass(frozen=True)
class Target:
    ecosystem: str
    package: str
    manifest: str
    severity: str
    ids: tuple[str, ...]
    alerts: tuple[int, ...]
    advisories: tuple[dict, ...]
    dependabot_prs: tuple[int, ...]
    scope: str = ""  # one of SCOPES when every alert of the target gives it, else ""
    relationship: str = ""  # the same, of RELATIONSHIPS

    @property
    def key(self) -> Key:
        return self.ecosystem, self.package, self.manifest

    def row(self) -> dict:
        """The entry of `alert.json`'s `targets`."""
        return {"ecosystem": self.ecosystem, "package": self.package, "manifest": self.manifest,
                "severity": self.severity, "ids": list(self.ids), "alerts": list(self.alerts),
                "advisories": [{**a, "ids": list(a["ids"])} for a in self.advisories],
                "dependabot_prs": list(self.dependabot_prs), "scope": self.scope, "relationship": self.relationship}


@dataclass(frozen=True)
class LeftOut:
    ecosystem: str
    package: str
    manifest: str
    alerts: tuple[int, ...]
    ids: tuple[str, ...]
    urls: tuple[str, ...]
    reason: str

    @property
    def key(self) -> Key:
        return self.ecosystem, self.package, self.manifest

    def row(self) -> dict:
        return {"ecosystem": self.ecosystem, "package": self.package, "manifest": self.manifest,
                "alerts": list(self.alerts), "ids": list(self.ids), "urls": list(self.urls), "reason": self.reason}


@dataclass(frozen=True)
class Selection:
    targets: tuple[Target, ...]
    left_out: tuple[LeftOut, ...]
    capped: bool


@dataclass(frozen=True)
class Standing:
    kept: tuple[Target, ...]
    left_open: tuple[LeftOut, ...]


# --------------------------------------------------------------------------- reading the facts


def _line(text: str) -> str:
    """`text` as one line of at most `REASON_MAX` characters, with no control or format character."""
    kept = "".join(ch for ch in text[: REASON_MAX * 4] if ch.isprintable() or ch.isspace())
    return " ".join(kept.split())[:REASON_MAX].rstrip()


def _str(value: object, what: str, *, empty: bool = False) -> str:
    if not isinstance(value, str) or not value.isprintable() or not (value or empty):
        raise vuln.AlertError(f"{what} is missing or not one line of text")
    return value


def _list(value: object, what: str) -> list:
    if not isinstance(value, list):
        raise vuln.AlertError(f"{what} is missing or not a list")
    return value


def _number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value > 0


def _numbers(value: object, what: str) -> tuple[int, ...]:
    found = _list(value, what)
    if not all(_number(n) for n in found):
        raise vuln.AlertError(f"{what} are not positive integers")
    return tuple(found)


def _ids(value: object, what: str) -> tuple[str, ...]:
    found = _list(value, what)
    if not all(isinstance(i, str) and (vuln.GHSA_ID.fullmatch(i) or vuln.CVE_ID.fullmatch(i)) for i in found):
        raise vuln.AlertError(f"{what} are not advisory ids")
    return tuple(found)


def listed(value: object, allowed: Sequence[str]) -> str:
    """`value` when it is one of `allowed`, else ""."""
    return value if isinstance(value, str) and value in allowed else ""


def agreed(values: Iterable[str]) -> str:
    """The value every one of `values` gives, else ""."""
    found = set(values)
    return found.pop() if len(found) == 1 else ""


def _advisory_row(entry: object) -> dict:
    """One `advisories` entry, rebuilt from the keys intake writes: any other key is dropped."""
    if not isinstance(entry, dict):
        raise vuln.AlertError("an advisory of a target is not an object")
    number, severity, patched = entry.get("number"), entry.get("severity"), entry.get("patched")
    if number is not None and not _number(number):
        raise vuln.AlertError("an advisory's number is not a positive integer")
    if severity not in (*vuln.SEVERITIES, "unknown"):  # a global advisory can be unrated
        raise vuln.AlertError("an advisory's severity is not one GitHub documents")
    return {"number": number, "severity": severity, "ids": list(_ids(entry.get("ids"), "an advisory's ids")),
            "vulnerable_range": _str(entry.get("vulnerable_range"), "an advisory's vulnerable range"),
            "patched": None if patched is None else _str(patched, "an advisory's patched version"),
            "url": vuln._url(_str(entry.get("url"), "an advisory's url", empty=True))}


def _target(row: object) -> Target:
    if not isinstance(row, Mapping):
        raise vuln.AlertError("a target is not an object")
    ecosystem, severity = row.get("ecosystem"), row.get("severity")
    if ecosystem not in vuln.ECOSYSTEMS:
        raise vuln.AlertError("a target's ecosystem is not one GitHub documents")
    if severity not in vuln.SEVERITIES:
        raise vuln.AlertError("a target's severity is not one of the severities")
    ids = _ids(row.get("ids"), "a target's ids")
    if not ids:
        raise vuln.AlertError("a target names no advisory id")
    return Target(
        ecosystem, _str(row.get("package"), "a target's package"), _str(row.get("manifest"), "a target's manifest"),
        severity, ids, _numbers(row.get("alerts"), "a target's alerts"),
        tuple(_advisory_row(a) for a in _list(row.get("advisories"), "a target's advisories")),
        _numbers(row.get("dependabot_prs"), "a target's Dependabot PRs"),
        listed(row.get("scope"), SCOPES), listed(row.get("relationship"), RELATIONSHIPS))


def is_batch(facts: Mapping) -> bool:
    """True for the facts of an `--all-alerts` run, which names no one alert."""
    return facts.get("source") == "dependabot" and facts.get("alert") is None


def targets_of(facts: Mapping) -> list[Target]:
    """The targets of a run's facts. Facts with no `targets` key (a run already in flight) are one target, read from
    the top level. A `targets` that is there but bad is an `AlertError`, never a fall back to the top level."""
    if "targets" not in facts:
        return [_target(facts)]
    rows = _list(facts["targets"], "the targets")
    if not rows:
        raise vuln.AlertError("the targets are empty")
    return [_target(row) for row in rows]


def _left_out(row: object) -> LeftOut:
    if not isinstance(row, Mapping):
        raise vuln.AlertError("a left-out entry is not an object")
    urls = _list(row.get("urls"), "a left-out entry's urls")
    return LeftOut(
        *(_str(row.get(k), f"a left-out entry's {k}", empty=True) for k in ("ecosystem", "package", "manifest")),
        _numbers(row.get("alerts"), "a left-out entry's alerts"), _ids(row.get("ids"), "a left-out entry's ids"),
        tuple(u for u in urls if isinstance(u, str) and vuln._url(u)),
        _line(_str(row.get("reason"), "a left-out entry's reason")))


def left_out_of(facts: Mapping) -> list[LeftOut]:
    """What intake left out of the run; [] when the facts name nothing."""
    return [_left_out(row) for row in _list(facts.get("left_out", []), "the left-out entries")]


def union(targets: Sequence[Target]) -> dict:
    """The top-level facts of several targets: their alerts, ids and Dependabot PRs in target order with no
    duplicate, and the highest severity ("" with no target)."""
    return {"alerts": list(dict.fromkeys(n for t in targets for n in t.alerts)),
            "ids": list(dict.fromkeys(i for t in targets for i in t.ids)),
            "severity": max((t.severity for t in targets), key=vuln.SEVERITIES.index, default=""),
            "dependabot_prs": list(dict.fromkeys(n for t in targets for n in t.dependabot_prs))}


# --------------------------------------------------------------------------- intake: the whole listing


def _alerts_left(key: Key, alerts: Sequence[vuln.Alert], reason: str) -> LeftOut:
    return LeftOut(*key, tuple(a.number for a in alerts), tuple(dict.fromkeys(i for a in alerts for i in a.ids)),
                   tuple(u for u in (vuln._url(a.url) for a in alerts) if u), _line(reason))


def _from_alerts(key: Key, alerts: Sequence[vuln.Alert]) -> Target:
    rows = tuple({"number": a.number, "severity": a.severity, "ids": list(a.ids),
                  "vulnerable_range": a.vulnerable_range, "patched": a.patched, "url": vuln._url(a.url)}
                 for a in alerts)
    return Target(*key, severity=max((a.severity for a in alerts), key=vuln.SEVERITIES.index),
                  ids=tuple(dict.fromkeys(i for a in alerts for i in a.ids)),
                  alerts=tuple(a.number for a in alerts), advisories=rows, dependabot_prs=(),
                  scope=agreed(a.scope for a in alerts), relationship=agreed(a.relationship for a in alerts))


def select(listing: object, floor: str, is_file: Callable[[str], bool],
           held: Callable[[Key, Collection[int]], str | None]) -> Selection:
    """The targets of an alerts listing, ordered by their lowest alert number, and what is left out with its reason.
    `is_file` says whether a manifest is a file at the fork commit; `held` names the run that holds a target. One bad
    entry never stops the rest; a listing that is no list does."""
    if not isinstance(listing, list):
        raise vuln.AlertError("the alerts listing is not a list")
    found: dict[Key, dict[int, vuln.Alert]] = {}
    unreadable: list[LeftOut] = []
    for entry in listing:
        try:
            alert = vuln.parse_alert(entry)
        except vuln.AlertError:
            number = entry.get("number") if isinstance(entry, dict) else None
            unreadable.append(LeftOut("", "", "", (number,) if _number(number) else (), (), (), UNREADABLE))
            continue
        if alert.state == "open" and vuln.severity_at_least(alert.severity, floor):
            found.setdefault((alert.ecosystem, alert.package, alert.manifest), {})[alert.number] = alert
    targets: list[Target] = []
    left: list[LeftOut] = []
    for key, by_number in found.items():
        members = [by_number[n] for n in sorted(by_number)]
        unpatched = [a for a in members if a.patched is None]
        fixable = [a for a in members if a.patched is not None]
        if unpatched:
            left.append(_alerts_left(key, unpatched, NO_PATCH))
        if not fixable:
            continue
        holder = held(key, tuple(a.number for a in fixable))
        if holder is not None:
            left.append(_alerts_left(key, fixable, HELD.format(run=holder)))
        elif not is_file(key[2]):
            left.append(_alerts_left(key, fixable, NO_MANIFEST))
        else:
            targets.append(_from_alerts(key, fixable))
    targets.sort(key=lambda t: t.alerts[0])
    left.sort(key=lambda o: o.alerts[0])
    return Selection(tuple(targets), (*left, *unreadable), len(listing) >= vuln.ALERTS_MAX)


# --------------------------------------------------------------------------- the probe and the triage


def reproduced(targets: Sequence[Target], matched: Collection[str]) -> tuple[list[Target], list[Target]]:
    """`(named, not named)`: a target is reproduced when the probe matched any of its ids."""
    named = [t for t in targets if any(i in matched for i in t.ids)]
    return named, [t for t in targets if t not in named]


def _names(entry: Mapping, target: Target) -> bool:
    package = entry.get("package")
    return (isinstance(package, str) and entry.get("manifest") == target.manifest
            and vuln.same_package(target.ecosystem, package, target.package))


def match_triage(targets: Sequence[Target], reported: object) -> tuple[list[dict | None], int]:
    """The triage entry of each target (None with no entry, or with more than one), and how many entries name no
    target. A single object is the entry of a run's only target, whatever it names."""
    if isinstance(reported, dict) and len(targets) == 1:
        return [reported], 0
    entries = reported if isinstance(reported, list) else []
    hits = [[e for e in entries if isinstance(e, dict) and _names(e, t)] for t in targets]
    unknown = sum(1 for e in entries if not (isinstance(e, dict) and any(_names(e, t) for t in targets)))
    return [found[0] if len(found) == 1 else None for found in hits], unknown


def _phase_of(event: Mapping) -> str:
    return str(event.get("key") or "").split("/", 1)[0]


def _last_triage(events: Sequence[Mapping], phase: str | None) -> int | None:
    return next((i for i in reversed(range(len(events))) if events[i].get("type") == "triage_rendered"
                 and phase in (None, _phase_of(events[i]))), None)


def proposed_skips(events: Sequence[Mapping], phase: str | None = None) -> dict[Key, str]:
    """The targets the last triage (of `phase`, when given) asks to skip, each with its reason. A proposal only:
    `approved_skips` says which of them count."""
    at = _last_triage(events, phase)
    rows = events[at].get("targets") if at is not None else None
    found: dict[Key, str] = {}
    for row in rows if isinstance(rows, list) else []:
        if not isinstance(row, Mapping):
            continue
        key = (row.get("ecosystem"), row.get("package"), row.get("manifest"))
        skip = row.get("skip")
        if all(isinstance(part, str) for part in key) and isinstance(skip, str) and (reason := _line(skip)):
            found[key] = reason
    return found


def approved_skips(events: Sequence[Mapping]) -> dict[Key, str]:
    """The skips of the last triage once a person has approved its phase: the last decision on the phase after the
    triage is an approval whose `by` is not the runner's. Otherwise {}."""
    from agentflow.autonomy import AUTO_BY

    at = _last_triage(events, None)
    if at is None:
        return {}
    phase = _phase_of(events[at])
    decisions = [e for e in events[at + 1:]
                 if e.get("type") in ("phase_approved", "phase_rejected") and e.get("phase") == phase]
    if not decisions or decisions[-1].get("type") != "phase_approved":
        return {}
    by = decisions[-1].get("by")
    if not isinstance(by, str) or not by or by == AUTO_BY:
        return {}
    return proposed_skips(events, phase)


def unskipped(facts: Mapping, events: Sequence[Mapping]) -> list[Target]:
    """The run's targets without those a person approved to skip."""
    skips = approved_skips(events)
    return [t for t in targets_of(facts) if t.key not in skips]


def _target_left(target: Target, reason: str) -> LeftOut:
    urls = tuple(dict.fromkeys(a["url"] for a in target.advisories if a["url"]))
    return LeftOut(*target.key, target.alerts, target.ids, urls, _line(reason))


def _matched(events: Sequence[Mapping]) -> list | None:
    """The ids the last good `advisory_present` check matched; None when the run has none."""
    from agentflow.config import ADVISORY_PRESENT

    return next((e["matched"] for e in reversed(events)
                 if e.get("type") == "expectation_checked" and e.get("expect") == ADVISORY_PRESENT
                 and e.get("ok") is True and isinstance(e.get("matched"), list)), None)


def standing(facts: Mapping, events: Sequence[Mapping]) -> Standing:
    """The targets the run still patches, and everything it leaves open: intake's exclusions, then the approved
    skips, then the targets the probe did not name before the patch."""
    skips = approved_skips(events)
    targets = targets_of(facts)
    kept = [t for t in targets if t.key not in skips]
    skipped = [_target_left(t, SKIPPED.format(reason=skips[t.key])) for t in targets if t.key in skips]
    unseen: list[Target] = []
    matched = _matched(events)
    if matched is not None:
        kept, unseen = reproduced(kept, matched)
    left = [*left_out_of(facts), *skipped, *(_target_left(t, NOT_REPRODUCED) for t in unseen)]
    return Standing(tuple(kept), tuple(left))


def _page_line(entry: Target | LeftOut) -> str:
    if entry.package:
        return f"- {entry.package} ({entry.ecosystem}) in {entry.manifest}"
    return "- " + (", ".join(f"alert #{n}" for n in entry.alerts) or "an alert")  # one that could not be read


def targets_page(standing: Standing) -> str:
    """`targets.md`: what the patch upgrades (`## Patch`) and what stays open, with why (`## Left out`)."""
    from agentflow.hitl import clean_fact

    patch = [_page_line(t) for t in standing.kept]
    left = [f"{_page_line(o)}: {clean_fact(o.reason)}" for o in standing.left_open]
    return "\n".join(["## Patch", "", *(patch or ["- (none)"]), "", "## Left out", "", *(left or ["- (none)"])]) + "\n"
