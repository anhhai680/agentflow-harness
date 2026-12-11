"""Plain text from a work item's HTML field.

Pure and never raises: the input is untrusted text from a tracker, anything that
is not a string reads as empty, and no attribute (a link, an image source) is
ever kept. Block tags become lines, ``script``/``style`` content and comments
are dropped, and the result is cut to a limit with a fixed last line.
"""

from __future__ import annotations

import contextlib
import re
from html.parser import HTMLParser

TEXT_MAX = 16_000
HTML_MAX = 1_048_576
CUT_LINE = "(cut)"

_BREAK_START = frozenset({"p", "div", "br", "h1", "h2", "h3", "h4", "h5", "h6", "tr"})
_BREAK_END = frozenset({"div"})
_SKIP = frozenset({"script", "style"})
_SPACES = re.compile(r"\s+")


class _Reader(HTMLParser):
    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self.parts: list[str] = []
        self.skip = 0  # a counter, never a stack per tag

    def handle_starttag(self, tag: str, attrs: list) -> None:
        if tag in _SKIP:
            self.skip += 1
        elif tag == "li":
            self.parts.append("\n- ")
        elif tag in _BREAK_START:
            self.parts.append("\n")

    def handle_startendtag(self, tag: str, attrs: list) -> None:
        if tag in _SKIP:
            return
        self.handle_starttag(tag, attrs)

    def handle_endtag(self, tag: str) -> None:
        if tag in _SKIP:
            if self.skip:
                self.skip -= 1
        elif tag in _BREAK_END:
            self.parts.append("\n")

    def handle_data(self, data: str) -> None:
        if not self.skip:
            self.parts.append(data)


def to_text(html: object, limit: int = TEXT_MAX) -> str:
    if not isinstance(html, str):
        return ""
    reader = _Reader()
    with contextlib.suppress(Exception):  # untrusted input: keep what was read
        # feed() alone: an unterminated trailing tag or comment stays buffered and
        # is never emitted, where close() would emit it (attributes and all) as data
        reader.feed(html[:HTML_MAX])
    lines: list[str] = []
    for raw in "".join(reader.parts).split("\n"):
        line = _SPACES.sub(" ", raw).strip()
        if not line and lines and not lines[-1]:
            continue
        lines.append(line)
    text = "\n".join(lines).strip()
    if len(text) > limit:
        text = text[: max(limit, 0)] + "\n" + CUT_LINE
    return text
