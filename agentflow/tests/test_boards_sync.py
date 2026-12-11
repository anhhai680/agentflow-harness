"""The pure Azure Boards query grammars: names, area and iteration paths, tags, work item types and WIQL quoting."""

from __future__ import annotations

import hashlib
import re

import pytest

from agentflow import config
from agentflow.config import AzureBoardsPolicy, IssuePolicy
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
    WIQL_TOP,
    KEY_PROJECT,
    cache_key,
    fingerprint,
    fold,
    lane_of,
    name_problem,
    path_problem,
    query_error,
    quote,
    tag_problem,
    type_problem,
    wiql,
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


# ---- the WIQL, its cache key and the lane rule


def policy(**kw):
    return AzureBoardsPolicy(**kw)


def issues(**kw):
    return IssuePolicy(**kw)


def test_wiql_minimal():
    q = wiql(policy(types=("User Story", "Bug"), sync_tag="*"), "Fabrikam", ())
    assert q == ("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
                 "AND [System.WorkItemType] IN ('User Story', 'Bug') "
                 "ORDER BY [Microsoft.VSTS.Common.StackRank], [System.Id]")


def test_wiql_every_line():
    q = wiql(policy(area_path="Fabrikam\\Platform", iteration="Fabrikam\\Sprint 12", sync_tag="agentflow"), "Fabrikam",
             ["Closed", "Removed"])
    assert ("AND [System.State] NOT IN ('Closed', 'Removed') AND [System.AreaPath] UNDER 'Fabrikam\\Platform' "
            "AND [System.IterationPath] UNDER 'Fabrikam\\Sprint 12' AND [System.Tags] CONTAINS 'agentflow' "
            "ORDER BY") in q
    assert "\n" not in q


def test_wiql_current_iteration_with_and_without_team():
    with_team = wiql(policy(iteration="@CurrentIteration", team="Platform Team"), "Fabrikam", ())
    assert "[System.IterationPath] = @CurrentIteration('[Fabrikam]\\Platform Team')" in with_team
    assert "[System.IterationPath] = @CurrentIteration ORDER" in wiql(policy(iteration="@CurrentIteration"), "Fabrikam", ())


def test_wiql_team_is_ignored_without_the_team_form():
    assert wiql(policy(team="Platform Team"), "Fabrikam", ()) == wiql(policy(), "Fabrikam", ())


@pytest.mark.parametrize("closed, line", [
    ((), None),
    (["Done", "done", "Bad\n", "x" * 129, "It's", 5], "[System.State] NOT IN ('Done', 'It''s') ORDER BY"),
    (["Bad\n"], None),
])
def test_wiql_closed_states_checked_deduped(closed, line):
    q = wiql(policy(), "Fabrikam", closed)
    if line is None:
        assert "[System.State]" not in q
    else:
        assert line in q


@pytest.mark.parametrize("field, value", [
    ("area_path", "a'\\b"), ("area_path", "a\nb"), ("iteration", "x]"), ("team", "T'"), ("team", "--"),
    ("sync_tag", "a;b"), ("types", ("Bug\n",)), ("types", ())])
def test_wiql_hostile_pack_values_refused(field, value):
    extra = {"iteration": "@CurrentIteration"} if field == "team" else {}
    with pytest.raises(ValueError, match=rf"^azure_boards\.{field} cannot be used in a query: "):
        wiql(policy(**{field: value}, **extra), "Fabrikam", ())


LITERAL = re.compile(r"'(?:[^']|'')*'")


def shape(query):
    """The query's tokens outside string literals, with each literal as one `?` token."""
    return LITERAL.sub("?", query).split()


@pytest.mark.parametrize("value", ["') OR 1=1 --", "x'' OR ''='", "/* c */", "@project", "\uff21\uff07\uff22",
                                   "x' ORDER BY [System.Id]"])
def test_wiql_values_stay_inside_one_literal(value):
    safe = dict(area_path="A", iteration="I", sync_tag="t")
    template = shape(wiql(policy(types=("T",), **safe), "P", ["S"]))
    assert shape(wiql(policy(types=(value,), **safe), "P", ["S"])) == template
    assert shape(wiql(policy(types=("T",), **{**safe, "sync_tag": value}), "P", ["S"])) == template
    assert shape(wiql(policy(types=("T",), **safe), "P", [value])) == template
    assert "?" in template and "ORDER" in template


def test_wiql_project_checked_for_team_form():
    with pytest.raises(ValueError, match=r"^azure_boards\.project cannot be used in a query: "):
        wiql(policy(iteration="@CurrentIteration", team="T"), "Fab]", ())
    wiql(policy(), "Fab]", ())  # @project is a macro: the name is never spliced


def test_wiql_top_is_one_past_the_cap():
    assert WIQL_TOP == 101 and KEY_PROJECT == "project"


def test_fingerprint():
    assert fingerprint("q") == "boards:" + hashlib.sha256(b"q").hexdigest()[:16]


def test_cache_key_follows_filter_not_project():
    assert cache_key(policy(sync_tag="a")) != cache_key(policy(sync_tag="b"))
    assert cache_key(policy(team="T", iteration="@CurrentIteration")) != ""
    assert cache_key(policy(sync_tag="a")) == fingerprint(wiql(policy(sync_tag="a"), "project", ()))
    assert cache_key(policy(area_path="a'b")) == ""


def test_fold_is_nfc_casefold():
    assert fold("Caf\u0065\u0301 STRASSE") == fold("caf\u00e9 stra\u00dfe")


def test_lane_of_order():
    p = policy(tag_lanes={"ui": "design", "hotfix": "bug"}, type_lanes={"Bug": "bug"})
    assert lane_of(p, issues(sync_lane="feature"), ["feature", "bug"], "user story", ["HotFix"]) == "bug"
    assert lane_of(p, issues(sync_lane="feature"), ["feature", "bug"], "BUG", []) == "bug"
    assert lane_of(p, issues(sync_lane="feature"), ["feature"], "Bug", ["ui"]) == "feature"
    assert lane_of(p, issues(sync_lane="gone"), ["feature"], "Task", []) is None
    first = policy(tag_lanes={"b": "two", "a": "one"})
    assert lane_of(first, issues(), ["one", "two", "feature"], "Task", ["a", "b"]) == "two"
