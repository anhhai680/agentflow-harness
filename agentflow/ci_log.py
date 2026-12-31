"""The text of a CI job's log before a session reads it (issue-337). Pure: a log is untrusted text from the host."""

from __future__ import annotations

import re

# No repetition is nested and none can run past the start of the next match, so a hostile log costs linear time.
_NOISE = re.compile(
    r"\x1b\][^\x07\x1b\n]*(?:\x07|\x1b\\)"  # OSC, such as a window title
    r"|\x1b\[[0-?]*[ -/]*[@-~]"  # colour and cursor codes
    r"|\x1b[()][0-9A-Za-z]"  # a character set
    r"|[\x00-\x08\x0b-\x1f\x7f-\x9f]"  # every other control character, an unfinished sequence's ESC among them
)


def plain_log(text: str) -> str:
    """`text` without escape sequences and without control characters other than tab and newline."""
    return _NOISE.sub("", text)
