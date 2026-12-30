"""The pure rules of a GitLab issue: who may see it, its URLs, its reply shapes, its blockers and when to read them.

It reads no file and no clock, and makes no request. A reply is untrusted: every field is checked, a URL handed back is
built here from checked parts, and no function raises. `None` is a reply that agentflow refuses.
"""
from __future__ import annotations

import re
import unicodedata
from collections.abc import Mapping, Sequence
from datetime import datetime
from typing import Literal

from agentflow import untrusted

BLOCKERS_EVERY_S = 600  # the least time between two good reads of one card's blockers
# one name of a project's path: GitLab has no name `-`, `.` or `..`
_NAME = r"(?!(?:-|\.\.?)(?:/|\Z))[A-Za-z0-9_.-]+"
_PATH = rf"{_NAME}(?:/{_NAME})+"
PROJECT = re.compile(_PATH, re.ASCII)  # a project's path: two or more names
PROJECT_MAX = 512
_NUMBER = r"[1-9][0-9]{0,9}"  # the bound `intake.issue_number` has
_NUMBER_MAX = 9_999_999_999
_ISSUE = r"/-/(?:issues|work_items)/"
_STATES: dict[str, Literal["OPEN", "CLOSED"]] = {"opened": "OPEN", "closed": "CLOSED"}
_LISTS = {"is_blocked_by": ("blockedBy",), "blocks": ("blocking",), "relates_to": ()}
_BOTH = ("blockedBy", "blocking")


def _url_pattern(hostname: str, path: str) -> re.Pattern[str]:
    return re.compile(rf"https://{re.escape(hostname)}/{path}{_ISSUE}({_NUMBER})", re.ASCII | re.IGNORECASE)


def own_url(hostname: str, project: str) -> re.Pattern[str]:
    """The pattern of one of `project`'s issue URLs; group 1 is the number. Use it with `fullmatch`."""
    return _url_pattern(hostname, re.escape(project))


def any_url(hostname: str) -> re.Pattern[str]:
    """The pattern of any project's issue URL on `hostname`; group 1 is the path, group 2 the number. Use it with
    `fullmatch`."""
    return _url_pattern(hostname, f"({_PATH})")


def _is_number(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and 0 < value <= _NUMBER_MAX


def _state_word(value: object) -> Literal["OPEN", "CLOSED"] | None:
    return _STATES.get(value) if isinstance(value, str) else None


def is_open_to_all(reply: Mapping[str, object]) -> bool:
    """True only when `confidential` is exactly `false`: a missing or odd value counts as confidential."""
    return isinstance(reply, Mapping) and reply.get("confidential") is False


def _fields(reply: object) -> dict | None:
    """The checked `number`, `title`, `body`, `state` and `labels` of one issue's reply, or None."""
    if not isinstance(reply, Mapping):
        return None
    number, title, body = reply.get("iid"), reply.get("title"), reply.get("description")
    word, labels = _state_word(reply.get("state")), reply.get("labels")
    if not (_is_number(number) and isinstance(title, str) and (body is None or isinstance(body, str)) and word
            and isinstance(labels, list) and all(isinstance(name, str) for name in labels)):
        return None
    return {"number": number, "title": title, "body": body or "", "state": word, "labels": labels}


def _named(labels: list[str]) -> list[dict]:
    return [{"name": name} for name in labels]


def issue(reply: object, number: int, web_url: str) -> dict | None:
    """Issue `number` as the tracker hands it on, or None. It doesn't ask `is_open_to_all`: the caller does."""
    fields = _fields(reply)
    if fields is None or fields["number"] != number:
        return None
    return {"title": fields["title"], "body": fields["body"], "url": f"{web_url}/-/issues/{fields['number']}",
            "labels": _named(fields["labels"])}


def state(reply: object, number: int) -> Literal["OPEN", "CLOSED"] | None:
    """Whether issue `number` is open, or None. A confidential issue answers too: it is only a word."""
    if not isinstance(reply, Mapping) or not _is_number(reply.get("iid")) or reply.get("iid") != number:
        return None
    return _state_word(reply.get("state"))


def _fold(name: str) -> str:
    """A label name as `issue_cards._fold` compares it: without case, NFC first."""
    return unicodedata.normalize("NFC", name).casefold()


def card_rows(reply: object, label: str | None, web_url: str) -> list[dict] | None:
    """The rows that may be cards: open, of type `issue`, open to all and carrying `label` (None asks for no label).
    Any other row is left out."""
    if not isinstance(reply, list):
        return None
    wanted = None if label is None else _fold(label)
    rows = []
    for row in reply:
        fields = _fields(row)
        if fields is None or fields["state"] != "OPEN" or row.get("issue_type") != "issue" or not is_open_to_all(row):
            continue
        if wanted is not None and wanted not in (_fold(name) for name in fields["labels"]):
            continue
        rows.append({"number": fields["number"], "title": fields["title"],
                     "url": f"{web_url}/-/issues/{fields['number']}", "labels": _named(fields["labels"])})
    return rows


def _node(link: Mapping[str, object], hostname: str) -> dict:
    """One link as a node. A link that can't be used has the URL "", which makes its list not known."""
    number, word, url = link.get("iid"), _state_word(link.get("state")), link.get("web_url")
    node = {"number": number if _is_number(number) else 0, "url": "", "state": word or "OPEN"}
    match = any_url(hostname).fullmatch(url) if isinstance(url, str) else None
    if (match and word and _is_number(number) and match.group(2) == str(number)
            and len(match.group(1)) <= PROJECT_MAX):
        node["url"] = f"https://{hostname}/{match.group(1)}/-/issues/{number}"
    return node


def blockers(links: object, hostname: str) -> dict[str, dict] | None:
    """An issue's links as the `blockedBy` and `blocking` lists GitHub's reply has; `relates_to` is in neither."""
    if not isinstance(links, list):
        return None
    nodes: dict[str, list[dict]] = {name: [] for name in _BOTH}
    for link in links:
        row = link if isinstance(link, Mapping) else {}
        kind = row.get("link_type")
        names = _LISTS.get(kind) if isinstance(kind, str) else None
        node = _node(row, hostname)
        if names is None:  # an unknown type may block either way
            names, node = _BOTH, {**node, "url": ""}
        for name in names:
            nodes[name].append(node)
    return {name: {"nodes": found, "totalCount": len(found)} for name, found in nodes.items()}


def closes(entries: object, number: int, project_id: int) -> bool | None:
    """Whether `closes_issues` lists issue `number` of project `project_id`."""
    if not isinstance(entries, list):
        return None
    return any(isinstance(entry, Mapping)
               and _is_number(entry.get("iid")) and entry.get("iid") == number
               and _is_number(entry.get("project_id")) and entry.get("project_id") == project_id
               for entry in entries)


def _read_at(value: object, now: datetime) -> datetime | None:
    """A cached `deps_at` as a time, or None when it is no time with a zone or lies after `now`."""
    if not isinstance(value, str):
        return None
    try:
        at = untrusted.iso_datetime(value)
    except ValueError:
        return None
    return at if at.tzinfo is not None and at <= now else None


def due(cards: Sequence[dict], cached: Sequence[dict], now: datetime) -> list[str]:
    """The numbers of the cards whose blockers are to be read: those never read first, in board order, then the ones
    read longest ago. A card read in full at most `BLOCKERS_EVERY_S` seconds ago is not due."""
    rows = {row["number"]: row for row in cached if isinstance(row, Mapping) and isinstance(row.get("number"), str)}
    never: list[str] = []
    old: list[tuple[datetime, str]] = []
    for card in cards:
        number = card.get("number") if isinstance(card, Mapping) else None
        if not isinstance(number, str):
            continue
        row = rows.get(number, {})
        at = _read_at(row.get("deps_at"), now)
        if at is None:
            never.append(number)
        elif row.get("deps_complete") is not True or (now - at).total_seconds() > BLOCKERS_EVERY_S:
            old.append((at, number))
    return never + [number for _, number in sorted(old, key=lambda entry: entry[0])]
