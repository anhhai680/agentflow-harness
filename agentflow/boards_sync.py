"""The pure rules of the Azure Boards backlog sync: the grammars of the names a query is built from, and WIQL quoting.

Pure: reads no file, clock or network, and never raises except `quote` (and the `ValueError` `query_error` builds, which
a caller raises). Every `*_problem` function returns `None` for a good value or the text of the first problem, so
`validate` and the query builder share one grammar.
"""

from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Callable, Mapping, Sequence
from types import MappingProxyType
from typing import TYPE_CHECKING

from .backlog_file import BacklogItem

if TYPE_CHECKING:  # config imports this module, so the policy types are for the checker only
    from agentflow.config import AzureBoardsPolicy, IssuePolicy

PREDECESSORS_MAX = 200
LANES_MAX = 50
TYPES_MAX = 20
TYPE_MAX = 128
PATH_LEVELS_MAX = 14
NAME_MAX = 64
SEGMENT_MAX = 255
TAG_MAX = 100
# Characters Azure does not allow in a team, area or iteration name.
NAME_FORBIDDEN = "\\/:*?\"<>|#$&%+;,=@[]'^"
# The query's "no filter" value for a list of types or states.
ALL_ITEMS = "*"
WIQL_TOP = 101  # the query's `$top`: one past the Backlog's 100 synced items, so "more than 100" can be told
KEY_PROJECT = "project"  # the project stand-in of the cache key, so the key follows the filter and not the project
CURRENT_ITERATION = "@CurrentIteration"

# Mirrors of `backlog`'s limits and reasons (a test holds them equal), so this module imports nothing of the Backlog.
ISSUES_MAX = 100
REFS_MAX = 100
TITLE_MAX = 200
UNKNOWN_TRUNCATED = "the list is longer than GitHub returned"
UNKNOWN_BAD = "a blocker could not be read"
IMPORT_TITLE = "Azure Boards work item AB#{number}"
PREDECESSOR = "System.LinkTypes.Dependency-Reverse"
SUCCESSOR = "System.LinkTypes.Dependency-Forward"
CLOSED_CATEGORIES = ("Completed", "Removed")
TAGS_READ_MAX = 4096  # characters of an item's `System.Tags` read
REPLY_ITEMS_MAX = 1000  # the most items of a reply read: a batch holds at most 101, so more is hostile

WEB_URL = re.compile(r"(?:https://[A-Za-z0-9.-]{1,253}|http://127\.0\.0\.1:[0-9]{1,5})/(?:[^/\s?#]{1,255}/){1,2}"
                     r"_workitems/edit/([1-9][0-9]{0,9})")
RELATION_URL = re.compile(r"https://([A-Za-z0-9.-]{1,253})/(?:[^/\s?#]{1,255}/){0,3}_apis/wit/(?i:workitems)/"
                          r"([1-9][0-9]{0,9})")
URL_MAX = 2048
# The run id grammar of `claims_boards.CLAIM_LINE` (a test holds them equal).
RUN_GRAMMAR = r"[0-9]{8}-[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*"
UNKNOWN_CLAIM: Mapping[str, str] = MappingProxyType({"by": "unknown", "run": "", "phase": "unknown", "updated": ""})

_TAG_TEXT = (f"must be text of at most {TAG_MAX} characters with no ';', no control character and no leading or "
             "trailing space")
_DOTS = "is '.' or '..', or starts or ends with a space"
_LINE_SEPARATORS = "  "


def _control(char: str) -> bool:
    """A control character: any Unicode `C*` category (control, format, surrogate, private, unassigned) or a line
    separator."""
    return unicodedata.category(char).startswith("C") or char in _LINE_SEPARATORS


def _has_control(text: str) -> bool:
    return any(_control(char) for char in text)


def name_problem(value: object, *, limit: int = NAME_MAX) -> str | None:
    """Why `value` cannot be a team, area or iteration name (or one level of a path), else `None`."""
    if not isinstance(value, str):
        return "is not text"
    if not 1 <= len(value) <= limit:
        return f"must be 1 to {limit} characters"
    if _has_control(value):
        return "holds a control character"
    for char in value:
        if char in NAME_FORBIDDEN:
            return f"holds {char!r}, which Azure does not allow in a name"
    if value in (".", "..") or value != value.strip(" "):
        return _DOTS
    return None


def path_problem(value: object) -> str | None:
    """Why `value` cannot be an area or iteration path (levels joined by a backslash), else `None`."""
    if not isinstance(value, str):
        return "is not text"
    levels = value.split("\\")
    if any(not level for level in levels):
        return "has an empty level"
    if len(levels) > PATH_LEVELS_MAX:
        return f"has more than {PATH_LEVELS_MAX} levels"
    for level in levels:
        problem = name_problem(level, limit=SEGMENT_MAX)
        if problem:
            return problem
    return None


def tag_problem(value: object) -> str | None:
    """Why `value` cannot be a work item tag, else `None`. "" passes: it means "no tag"."""
    if (isinstance(value, str) and len(value) <= TAG_MAX and ";" not in value
            and not any(unicodedata.category(char) == "Cc" for char in value) and value == value.strip(" ")):
        return None
    return _TAG_TEXT


def type_problem(value: object) -> str | None:
    """Why `value` cannot be a work item type name, else `None`. A `'` is fine: `quote` doubles it."""
    if not isinstance(value, str):
        return "is not text"
    if not 1 <= len(value) <= TYPE_MAX:
        return f"must be 1 to {TYPE_MAX} characters"
    if _has_control(value):
        return "holds a control character"
    return None


def quote(value: str) -> str:
    """`value` as a WIQL string literal: single-quoted, with each `'` doubled. A control character is refused."""
    if _has_control(value):
        raise ValueError("a query value holds a control character")
    return "'" + value.replace("'", "''") + "'"


def query_error(key: str, why: str) -> ValueError:
    """The error a query builder raises when the config value `azure_boards.<key>` cannot be put in a query."""
    return ValueError(f"azure_boards.{key} cannot be used in a query: {why}")


def fold(text: str) -> str:
    """`text` as the sync compares tags, types and lanes: NFC, then case folded."""
    return unicodedata.normalize("NFC", text).casefold()


def _checked(key: str, value: object, grammar) -> str:
    """`value` when `grammar` finds no problem with it, else the `ValueError` of `azure_boards.<key>`."""
    problem = grammar(value)
    if problem:
        raise query_error(key, problem)
    return str(value)


def _team_name(value: object) -> str | None:
    """`name_problem`, and no `--`: a name a query's reader could take for a comment is refused."""
    return name_problem(value) or ("holds '--', which can start a comment" if "--" in str(value) else None)


def wiql(policy: AzureBoardsPolicy, project: str, closed_states: Sequence[str]) -> str:
    """The WIQL of the Backlog sync: a fixed template that only `quote`d, grammar-checked values are spliced into.

    Raises `ValueError` (`query_error`'s text) when a pack value fails its grammar. `closed_states` come from a reply:
    a name that fails `type_problem` is left out and the rest are deduplicated (folded), in the order given.
    """
    types = policy.types
    if not isinstance(types, (tuple, list)) or not types:
        raise query_error("types", "must be a non-empty list of work item types")
    lines = ["SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project",
             "AND [System.WorkItemType] IN (" + ", ".join(quote(_checked("types", t, type_problem)) for t in types) + ")"]
    seen: set[str] = set()
    states: list[str] = []
    for state in closed_states:
        if type_problem(state) is None and fold(state) not in seen:
            seen.add(fold(state))
            states.append(quote(state))
    if states:
        lines.append("AND [System.State] NOT IN (" + ", ".join(states) + ")")
    if policy.area_path != "":
        lines.append("AND [System.AreaPath] UNDER " + quote(_checked("area_path", policy.area_path, path_problem)))
    if policy.iteration == CURRENT_ITERATION:
        if policy.team != "":
            team = _checked("team", policy.team, _team_name)
            lines.append("AND [System.IterationPath] = @CurrentIteration("
                         + quote(f"[{_checked('project', project, name_problem)}]\\{team}") + ")")
        else:
            lines.append("AND [System.IterationPath] = @CurrentIteration")
    elif policy.iteration != "":
        lines.append("AND [System.IterationPath] UNDER " + quote(_checked("iteration", policy.iteration, path_problem)))
    if policy.sync_tag not in ("", ALL_ITEMS):
        lines.append("AND [System.Tags] CONTAINS " + quote(_checked("sync_tag", policy.sync_tag, tag_problem)))
    lines.append("ORDER BY [Microsoft.VSTS.Common.StackRank], [System.Id]")
    return " ".join(lines)


def fingerprint(query: str) -> str:
    """A short, stable name of a query: `boards:` and the first 16 hex digits of its SHA-256."""
    return "boards:" + hashlib.sha256(query.encode("utf-8")).hexdigest()[:16]


def cache_key(policy: AzureBoardsPolicy) -> str:
    """The Backlog cache's key for the pack's filter: the fingerprint of the query with a fixed project stand-in and no
    closed states, so it needs no network. "" when the pack's values cannot be put in a query."""
    try:
        return fingerprint(wiql(policy, KEY_PROJECT, ()))
    except ValueError:
        return ""


def empty_note(policy: AzureBoardsPolicy) -> str:
    """What the Backlog says when a sync with the pack's filter found no work item, worded from the settings alone (no
    call to Azure). The caller decides that the sync is on and found nothing."""
    what = "work items" if policy.sync_tag == ALL_ITEMS else f"work items tagged {policy.sync_tag!r}"
    if policy.iteration == CURRENT_ITERATION:
        where = (f"the current iteration of team {policy.team!r}" if policy.team
                 else "the current iteration of the project's default team")
    elif policy.iteration == "":
        where = "any iteration"
    else:
        where = f"iteration {policy.iteration!r}"
    return f"no {what} in {where}"


def lane_of(policy: AzureBoardsPolicy, issues_policy: IssuePolicy, lanes: Sequence[str], kind: str,
            tags: Sequence[str]) -> str | None:
    """The lane a work item of type `kind` carrying `tags` starts in: the first `tag_lanes` entry (in the pack's order)
    whose tag the item carries, then the type's `type_lanes` entry, then `issues.sync_lane`. A lane the pack lacks is
    skipped; `None` when no lane is left."""
    carried = {fold(tag) for tag in tags}
    for tag, lane in policy.tag_lanes.items():
        if fold(tag) in carried and lane in lanes:
            return lane
    for name, lane in policy.type_lanes.items():
        if fold(name) == fold(kind) and lane in lanes:
            return lane
    return issues_policy.sync_lane if issues_policy.sync_lane in lanes else None


def relation_number(url: object, host: str) -> str | None:
    """The work item number a relation's `url` names, when it is a work item URL on `host` (compared without case)."""
    if not isinstance(url, str) or len(url) > URL_MAX:
        return None
    found = RELATION_URL.fullmatch(url)
    if found is None or found.group(1).casefold() != str(host).casefold():
        return None
    return found.group(2)


def _items(reply: object) -> list:
    """The items of a `workitemsbatch` reply (`None` items kept: the reply omits an unreadable one), never raising."""
    value = reply.get("value") if isinstance(reply, dict) else None
    return value[:REPLY_ITEMS_MAX] if isinstance(value, list) else []


def _dependencies(row: dict) -> tuple[list[tuple[str, object]], bool]:
    """A row's Predecessor and Successor relations as `(relation, url)`, at most `REFS_MAX` of them, and whether
    there were more."""
    relations = row.get("relations")
    found = [(rel["rel"], rel.get("url")) for rel in (relations[:REPLY_ITEMS_MAX] if isinstance(relations, list) else [])
             if isinstance(rel, dict) and rel.get("rel") in (PREDECESSOR, SUCCESSOR)]
    return found[:REFS_MAX], len(found) > REFS_MAX


def linked_outside(reply: object, wanted: Sequence[str], host: str) -> list[str]:
    """The numbers the reply's items name as a Predecessor or Successor that are not in `wanted`: first-seen order,
    deduplicated, uncut (the caller reads the first `PREDECESSORS_MAX`). Never raises."""
    inside = set(wanted)
    out: dict[str, None] = {}
    for row in _items(reply):
        if not isinstance(row, dict):
            continue
        for _, url in _dependencies(row)[0]:
            number = relation_number(url, host)
            if number is not None and number not in inside:
                out.setdefault(number)
    return list(out)


def _title(value: object) -> str:
    """A title fit to show: printable, one line, at most `TITLE_MAX` characters. It is only ever shown."""
    if not isinstance(value, str):
        return ""
    line = " ".join("".join(ch if ch.isprintable() else " " for ch in unicodedata.normalize("NFC", value)).split())
    return line if len(line) <= TITLE_MAX else line[: TITLE_MAX - 1] + "…"


def _tags(fields: dict) -> list[str]:
    text = fields.get("System.Tags")
    return [tag.strip() for tag in text[:TAGS_READ_MAX].split(";") if tag.strip()] if isinstance(text, str) else []


def _readable(row: object, wanted: set[str], categories: Mapping[str, Mapping[str, str]], seen: set[str]) -> tuple | None:
    """`(number, fields, type, category)` of one reply row, or `None` when the row cannot be a card."""
    if not isinstance(row, dict):
        return None
    ident, fields = row.get("id"), row.get("fields")
    if isinstance(ident, bool) or not isinstance(ident, int) or not isinstance(fields, dict):
        return None
    number = str(ident)
    kind, state = fields.get("System.WorkItemType"), fields.get("System.State")
    if number not in wanted or number in seen or not isinstance(kind, str) or fold(kind) not in categories:
        return None
    seen.add(number)
    states = categories[fold(kind)]
    return number, fields, kind, states.get(fold(state)) if isinstance(state, str) else None


def entries(policy: AzureBoardsPolicy, issues_policy: IssuePolicy, lanes: Sequence[str], reply: object,
            wanted: Sequence[str], categories: Mapping[str, Mapping[str, str]], others: Mapping[str, str], host: str,
            web_url: Callable[[str], str]) -> list[dict]:
    """The Backlog's entries for a `workitemsbatch` reply, in `wanted`'s order. A row that is not a readable, open
    item of a known type with a lane is dropped. `categories` maps a folded type to `{folded state: category}` and
    `others` a linked number outside the list to "open" or "closed". Never raises on a malformed reply."""
    ask, seen = set(wanted), set()
    readable = {}
    for row in _items(reply):
        found = _readable(row, ask, categories, seen)
        if found is not None:
            readable[found[0]] = (row, *found[1:])
    closed = {number: category in CLOSED_CATEGORIES for number, (_, _, _, category) in readable.items()}
    epics = {fold(kind) for kind in policy.epic_types}
    marker = fold(policy.in_progress_tag) if policy.in_progress_tag else None
    out = []
    for number in wanted:
        if number not in readable or closed[number]:
            continue
        row, fields, kind, _ = readable[number]
        tags = _tags(fields)
        lane = lane_of(policy, issues_policy, lanes, kind, tags)
        if lane is None:
            continue
        blocked_by: list[dict] = []
        blocks: list[dict] = []
        dependencies, cut = _dependencies(row)
        note = ""
        for rel, url in dependencies:
            linked = relation_number(url, host)
            if linked in closed:
                state = "closed" if closed[linked] else "open"
            else:
                state = others.get(linked) if linked is not None else None
            if state not in ("open", "closed"):
                note = UNKNOWN_BAD
                continue
            (blocked_by if rel == PREDECESSOR else blocks).append({"number": linked, "state": state, "repo": None})
        if cut and not note:
            note = UNKNOWN_TRUNCATED
        try:
            url = web_url(number)
        except Exception:
            url = ""
        out.append({
            "number": number, "title": _title(fields.get("System.Title")), "lane": lane,
            "in_progress": marker is not None and marker in {fold(tag) for tag in tags},
            "url": url if isinstance(url, str) else "", "blocked_by": blocked_by, "blocks": blocks,
            "deps_complete": note == "", "deps_note": note, "epic": fold(kind) in epics, "claim": None})
    return out


_CLAIM_KEYS = {"by", "run", "phase", "updated"}
_PHASE = re.compile(r"[a-z][a-z0-9_-]{0,39}", re.ASCII)
_UPDATED = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2} [0-9]{2}:[0-9]{2} UTC", re.ASCII)
_RUN = re.compile(RUN_GRAMMAR, re.ASCII)


def cached_claim(value: object) -> dict:
    """A cached claim, checked again as untrusted input (the cache file can be edited): a dict of exactly `by`, `run`,
    `phase` and `updated` that each pass the grammar `claims_boards` writes, else a copy of `UNKNOWN_CLAIM`."""
    if isinstance(value, dict) and set(value) == _CLAIM_KEYS and all(isinstance(v, str) for v in value.values()):
        by, run, phase, updated = value["by"], value["run"], value["phase"], value["updated"]
        if (1 <= len(by) <= 100 and by.isprintable() and "@" not in by
                and (run == "" or _RUN.fullmatch(run)) and _PHASE.fullmatch(phase)
                and (updated in ("", "unknown") or _UPDATED.fullmatch(updated))):
            return {"by": by, "run": run, "phase": phase, "updated": updated}
    return dict(UNKNOWN_CLAIM)


def import_plan(entries: Sequence[dict], items: Sequence[BacklogItem], module_lane: str) -> tuple[list[BacklogItem], list[str]]:
    """The `backlog.yml` items `backlog import --from azure-boards` adds, in entry order, and the notes, in entry order.
    An entry is skipped when an item already holds its work item, when its lane is not `module_lane`, or when another
    item has its `ab-<N>` id. `depends_on` maps each predecessor to the id of the item holding that work item (a file
    item of any id, or one this plan adds); one that no item holds is left out and named. Pure, and never raises."""
    held = {}
    for item in items:
        if item.issue is not None:
            held.setdefault(item.issue, item.id)
    taken = {item.id for item in items}
    notes: dict[str, list[str]] = {}
    added: list[tuple[dict, int]] = []
    for entry in entries:
        number = int(entry["number"])
        mark = f"AB#{number}"
        if number in held:
            notes[mark] = [f"{mark} is already item {held[number]}"]
        elif entry["lane"] != module_lane:
            notes[mark] = [f"{mark} runs in {entry['lane']}: it stays a Backlog card"]
        elif f"ab-{number}" in taken:
            notes[mark] = [f"ab-{number} is taken by an item for another work item"]
        else:
            held[number] = f"ab-{number}"
            taken.add(f"ab-{number}")
            notes[mark] = []
            added.append((entry, number))
    planned = {number for _, number in added}
    out: list[BacklogItem] = []
    for entry in entries:
        number = int(entry["number"])
        mark = f"AB#{number}"
        if number not in planned:
            continue
        deps: list[str] = []
        if entry["deps_note"]:
            notes[mark].append(f"{mark}: its predecessors could not be read, so depends_on is empty")
        else:
            for ref in entry["blocked_by"]:
                found = held.get(int(ref["number"]))
                if found is None:
                    notes[mark].append(f"{mark}: its predecessor AB#{ref['number']} is not in backlog.yml, "
                                       "so depends_on leaves it out")
                elif found != f"ab-{number}" and found not in deps:
                    deps.append(found)
        out.append(BacklogItem(id=f"ab-{number}", deps=deps, title=_title(entry["title"]) or IMPORT_TITLE.format(number=number),
                               lane=module_lane, status="backlog", issue=number))
    return out, [line for entry in entries for line in notes[f"AB#{int(entry['number'])}"]]
