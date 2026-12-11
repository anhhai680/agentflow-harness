"""The pure rules of the Azure Boards backlog sync: the grammars of the names a query is built from, and WIQL quoting.

Pure: reads no file, clock or network, and never raises except `quote` (and the `ValueError` `query_error` builds, which
a caller raises). Every `*_problem` function returns `None` for a good value or the text of the first problem, so
`validate` and the query builder share one grammar.
"""

from __future__ import annotations

import unicodedata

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
