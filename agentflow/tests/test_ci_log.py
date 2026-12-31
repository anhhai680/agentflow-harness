"""`plain_log` (issue-337): a CI log without escape sequences or control characters, before a session reads it."""

from __future__ import annotations

import pytest

from agentflow.ci_log import plain_log


@pytest.mark.parametrize("raw, clean", [
    ("\x1b[31;1mboom\x1b[0m\n", "boom\n"),  # colour codes
    ("\x1b]0;the title\x07boom", "boom"),  # a window title, ended by BEL
    ("\x1b]8;;https://ci.example\x1b\\link\x1b]8;;\x1b\\", "link"),  # OSC ended by ST
    ("\x1b(Bboom", "boom"),  # a character set
    ("boom \x1b[31", "boom [31"),  # unfinished: only the ESC goes
    ("boom \x1b]0;title\nnext", "boom ]0;title\nnext"),  # an unfinished title takes no text with it
    ("10%\r100%\r\ndone", "10%100%\ndone"),  # a lone carriage return and a Windows line end
    ("a\x00b\x08c\x0bd\x0ce\x7ff\x85g\x9bh", "abcdefgh"),
    ("a\tb\n\nc é 漢 ##[error]x", "a\tb\n\nc é 漢 ##[error]x"),  # tab, newline and text stay
    ("", ""),
])
def test_plain_log(raw, clean):
    assert plain_log(raw) == clean


@pytest.mark.parametrize("piece", ["\x1b[31mline\x1b[0m\n", "\x1b]" + "a" * 20, "\x1b[" + "1;" * 20, "\x1b"])
def test_plain_log_of_a_very_large_or_hostile_log(piece):
    cleaned = plain_log(piece * 100_000)
    assert not [c for c in set(cleaned) if c not in "\t\n" and (ord(c) < 32 or 127 <= ord(c) < 160)]
