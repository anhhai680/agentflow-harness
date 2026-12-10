"""The 4000-unit cut of a PR description (issue-157, contract C3)."""

import ast
import random
from pathlib import Path

import pytest

from agentflow import pr_fit
from agentflow.pr_fit import DESCRIPTION_MAX, POINTER, fit, units

SUFFIX = "\n\n" + POINTER
FLOOR = units(POINTER) + 2


def body(preamble, *sections):
    return preamble + "".join(f"## S{i}\n{text}" for i, text in enumerate(sections))


def test_pointer_and_limit_are_the_spec_values():
    assert DESCRIPTION_MAX == 4000
    assert POINTER == "Full description in the first comment."


def test_units_counts_utf16():
    assert units("abc") == 3
    assert units("é") == 1
    assert units("😀") == 2
    assert units("") == 0


def test_a_body_that_fits_is_unchanged():
    exact = "a" * 4000
    assert units(exact) == 4000
    assert fit(exact, 4000) == (exact, False)
    assert fit("", 4000) == ("", False)
    emoji = "😀" * 2000
    assert fit(emoji) == (emoji, False)


def test_cut_at_each_section_boundary():
    preamble = "P\n"
    sections = [("y" * 23 + "\n") for _ in range(6)]
    assert all(units(f"## S{i}\n{s}") == 30 for i, s in enumerate(sections))
    b = body(preamble, *sections)
    prefixes = [
        body(preamble, *sections[:k]).rstrip("\n") for k in range(len(sections) + 1)
    ]
    for limit in range(FLOOR, units(b)):
        text, cut = fit(b, limit)
        assert cut is True
        assert text.endswith(SUFFIX)
        assert units(text) <= limit
        kept = text[: -len(SUFFIX)]
        room = limit - units(SUFFIX)
        fitting = [p for p in prefixes if units(p) <= room]
        # the longest whole-section prefix that fits, and never part of a section
        assert kept == (fitting[-1] if fitting else "")


def test_pointer_is_reserved():
    preamble = "P\n"
    section = "z" * 60 + "\n"
    b = body(preamble, section, "q" * 50 + "\n")
    first = (preamble + "## S0\n" + section).rstrip("\n")
    # no room for the pointer next to the first section: it is dropped
    text, cut = fit(b, units(first))
    assert cut is True
    assert "## S0" not in text
    assert text == "P" + SUFFIX
    # with the pointer's room the same section stays
    text, _ = fit(b, units(first) + units(SUFFIX))
    assert text == first + SUFFIX


def test_stops_at_first_section_that_does_not_fit():
    a = "## A\n" + "a" * 4 + "\n"
    big = "## B\n" + "b" * 494 + "\n"
    c = "## C\n" + "c" * 4 + "\n"
    assert (units(a), units(big), units(c)) == (10, 500, 10)
    b = a + big + c
    limit = units(SUFFIX) + 25
    text, cut = fit(b, limit)
    assert cut is True
    assert text == a.rstrip("\n") + SUFFIX


def test_preamble_alone_cut_at_last_whole_line():
    lines = ["a" * 20 + "\n", "b" * 20 + "\n", "c" * 20 + "\n"]
    b = body("".join(lines), "s" * 100 + "\n")
    limit = units(SUFFIX) + 50
    text, cut = fit(b, limit)
    assert cut is True
    assert text == (lines[0] + lines[1]).rstrip("\n") + SUFFIX


def test_single_line_longer_than_room():
    b = "x" * 5000
    text, cut = fit(b, 4000)
    assert cut is True
    assert units(text) <= 4000
    assert text == "x" * (4000 - units(SUFFIX)) + SUFFIX


@pytest.mark.parametrize("limit", [4000, 3999])
def test_astral_characters_count_two_and_never_split(limit):
    b = "😀" * 3000
    text, cut = fit(b, limit)
    assert cut is True
    assert units(text) <= limit
    text.encode("utf-16-le").decode("utf-16-le")  # a lone surrogate would raise
    assert text.endswith(SUFFIX)
    kept = text[: -len(SUFFIX)]
    assert set(kept) == {"😀"}
    # as many whole characters as fit
    assert units(kept) in (limit - units(SUFFIX), limit - units(SUFFIX) - 1)


def test_heading_inside_a_fence_starts_a_section():
    inside = "## inside\n" + "w" * 200 + "\n```\n"
    b = "```\n" + inside + "## after\n" + "v" * 50 + "\n"
    text, cut = fit(b, units(SUFFIX) + 30)
    assert cut is True
    assert text == "```" + SUFFIX


def test_small_limit_raises():
    with pytest.raises(ValueError):
        fit("x" * 100, units(POINTER) + 1)
    text, cut = fit("x" * 100, units(POINTER) + 2)
    assert cut is True
    assert units(text) == units(POINTER) + 2


def test_never_exceeds_the_limit_property():
    rng = random.Random(157)
    alphabet = ["a", "b", " ", "é", "😀", "#", "`"]

    def line():
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 300))) + "\n"

    for _ in range(500):
        preamble = "".join(line() for _ in range(rng.randint(0, 4)))
        sections = [
            "".join(line() for _ in range(rng.randint(0, 5)))
            for _ in range(rng.randint(0, 20))
        ]
        b = body(preamble, *sections)
        limit = rng.randint(FLOOR, 5000)
        text, cut = fit(b, limit)
        assert units(text) <= limit
        assert cut == (text != b)
        if cut:
            assert text.endswith(SUFFIX)
        text.encode("utf-16-le").decode("utf-16-le")


def test_module_is_pure():
    tree = ast.parse(Path(pr_fit.__file__).read_text(encoding="utf-8"))
    banned = {"os", "subprocess", "socket", "time", "pathlib", "urllib"}
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported |= {a.name.split(".")[0] for a in node.names}
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported.add(node.module.split(".")[0])
    assert not imported & banned
