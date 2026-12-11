"""The pure rules of the Azure Boards backlog sync: the grammars of the names a query is built from, and WIQL quoting.

Pure: reads no file, clock or network, and never raises except `quote` (and the `ValueError` `query_error` builds, which
a caller raises). Every `*_problem` function returns `None` for a good value or the text of the first problem, so
`validate` and the query builder share one grammar.
"""

from __future__ import annotations

import hashlib
import unicodedata
from collections.abc import Sequence
from typing import TYPE_CHECKING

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
