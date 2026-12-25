"""Text that is safe to send to GitLab (issue-280, C1 and Design §2). Pure: no I/O, and nothing here raises for a `str`.

GitLab runs a line that starts with `/` and a command's name as a quick action, so every such line is escaped. Only this
module creates a `Safe`, and `gitlab_http.send` refuses other text. A slice, a join or a format of a `Safe` is a plain
`str` again, so the escape is always the last step.
"""

from __future__ import annotations

import re
import unicodedata

TITLE_MAX = 255
DRAFT_PREFIX = "Draft: "

_DRAFTS = re.compile(r"\s*(?:(?:draft:|\[draft\]|\(draft\))\s*)+", re.IGNORECASE)


class Safe(str):
    """Text that may be sent to GitLab."""


def _without_controls(text: str) -> str:
    """`text` without its control characters (category `Cc`), tab, line feed and carriage return kept."""
    return "".join(char for char in text if char in "\t\n\r" or unicodedata.category(char) != "Cc")


def _escape_line(line: str) -> str:
    """`line` with a `\\` before its first `/` when only whitespace and format characters (`Cf`) come before that `/`
    and an ASCII letter follows it."""
    for at, char in enumerate(line):
        if char.isspace() or unicodedata.category(char) == "Cf":
            continue
        after = line[at + 1:at + 2]
        if char == "/" and after.isascii() and after.isalpha():
            return f"{line[:at]}\\{line[at:]}"
        break
    return line


def safe(text: str) -> Safe:
    """`text`, for a description or a note: no line of it starts a quick action, code blocks included."""
    return Safe("".join(_escape_line(line) for line in _without_controls(text).splitlines(keepends=True)))


def strip_draft(text: str) -> str:
    """`text` without any leading `Draft:`, `[Draft]` or `(Draft)`, in any letter case."""
    found = _DRAFTS.match(text)
    return str(text[found.end():] if found else text)


def title(text: str, *, draft: bool) -> Safe:
    """`text` as a merge request's title: one escaped line of at most `TITLE_MAX` characters, the draft prefix
    included."""
    line = _without_controls(" ".join(text.split())).strip()
    escaped = safe(strip_draft(line))
    return Safe(((DRAFT_PREFIX if draft else "") + escaped)[:TITLE_MAX])
