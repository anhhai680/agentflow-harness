"""The pure Azure Boards query grammars: names, area and iteration paths, tags, work item types and WIQL quoting."""

from __future__ import annotations

import pytest

from agentflow import config
from agentflow.boards_sync import (
    ALL_ITEMS,
    LANES_MAX,
    NAME_MAX,
    PATH_LEVELS_MAX,
    PREDECESSORS_MAX,
    SEGMENT_MAX,
    TAG_MAX,
    TYPE_MAX,
    TYPES_MAX,
    name_problem,
    path_problem,
    query_error,
    quote,
    tag_problem,
    type_problem,
)

DOTS = "is '.' or '..', or starts or ends with a space"


def test_limits():
    assert (PREDECESSORS_MAX, LANES_MAX, TYPES_MAX, TYPE_MAX) == (200, 50, 20, 128)
    assert (PATH_LEVELS_MAX, NAME_MAX, SEGMENT_MAX, TAG_MAX, ALL_ITEMS) == (14, 64, 255, 100, "*")


@pytest.mark.parametrize("bad, why", [
    (3, "is not text"),
    (None, "is not text"),
    ("", "must be 1 to 64 characters"),
    ("x" * 65, "must be 1 to 64 characters"),
    ("a\nb", "holds a control character"),
    ("a\x00", "holds a control character"),
    ("a b", "holds a control character"),
    ("a​b", "holds a control character"),
    ("Team'", "holds \"'\", which Azure does not allow in a name"),
    ("T]", "holds ']', which Azure does not allow in a name"),
    ("a\\b", "holds '\\\\', which Azure does not allow in a name"),
    ("..", DOTS),
    (".", DOTS),
    (" T", DOTS),
    ("T ", DOTS),
])
def test_name_problem(bad, why):
    assert name_problem(bad) == why


def test_name_ok():
    assert name_problem("Platform Team") is None
    assert name_problem("Ünïcode-ok_1") is None
    assert name_problem("x" * 64) is None


def test_name_limit_is_a_parameter():
    assert name_problem("x" * 255, limit=SEGMENT_MAX) is None
    assert name_problem("x" * 256, limit=SEGMENT_MAX) == "must be 1 to 255 characters"


@pytest.mark.parametrize("bad, why", [
    ("\\Fabrikam", "has an empty level"),
    ("Fabrikam\\", "has an empty level"),
    ("A\\\\B", "has an empty level"),
    ("", "has an empty level"),
    ("\\".join(["a"] * 15), "has more than 14 levels"),
    ("Fab\\..", DOTS),
    ("Fab\\x'y", "holds \"'\", which Azure does not allow in a name"),
    (5, "is not text"),
])
def test_path_problem(bad, why):
    assert path_problem(bad) == why


def test_path_ok():
    assert path_problem("Fabrikam\\Platform\\Sprint 12") is None
    assert path_problem("\\".join(["a"] * 14)) is None
    assert path_problem("Fab\\" + "y" * 255) is None
    assert path_problem("Fab\\" + "y" * 256) == "must be 1 to 255 characters"


def test_tag_problem_shares_a6_grammar():
    for ok in ("", "agentflow", "team: x", "x" * 100):
        assert tag_problem(ok) is None
    for bad in ("a;b", " lead", "trail ", "x" * 101, "t\tab", 3):
        assert tag_problem(bad) == (
            "must be text of at most 100 characters with no ';', no control character and no leading or trailing space")


def test_type_problem():
    assert type_problem("User Story") is None
    assert type_problem("It's") is None  # quote handles "'"
    assert type_problem("x" * 128) is None
    for bad in ("", "x" * 129, "a\rb", None):
        assert type_problem(bad) is not None
    assert type_problem(None) == "is not text"
    assert type_problem("") == "must be 1 to 128 characters"
    assert type_problem("a\rb") == "holds a control character"


def test_quote_doubles_single_quotes():
    assert quote("O'Brien''s") == "'O''Brien''''s'"
    assert quote("plain") == "'plain'"


@pytest.mark.parametrize("bad", ["a\nb", "a\x00", "a b", "a b"])
def test_quote_refuses_control(bad):
    with pytest.raises(ValueError):
        quote(bad)


def test_query_error_text():
    err = query_error("team", "has an empty level")
    assert isinstance(err, ValueError)
    assert str(err) == "azure_boards.team cannot be used in a query: has an empty level"


def test_config_tag_ok_uses_tag_problem():
    for v in ("", "agentflow", "a;b", " x", 5):
        assert config.boards_tag_ok(v) == (tag_problem(v) is None)
