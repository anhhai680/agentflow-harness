"""The pure Azure Boards query grammars: names, area and iteration paths, tags, work item types and WIQL quoting."""

from __future__ import annotations

import hashlib
import re

import pytest

from agentflow import backlog, claims_boards, config
from agentflow.config import AzureBoardsPolicy, IssuePolicy
from agentflow.boards_sync import (
    ALL_ITEMS,
    CLOSED_CATEGORIES,
    ISSUES_MAX,
    PREDECESSOR,
    REFS_MAX,
    RUN_GRAMMAR,
    SUCCESSOR,
    TITLE_MAX,
    UNKNOWN_BAD,
    UNKNOWN_CLAIM,
    UNKNOWN_TRUNCATED,
    WEB_URL,
    cached_claim,
    entries,
    linked_outside,
    relation_number,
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


# ---- entries, linked items, URLs and the cached claim

HOST = "dev.azure.com"
P = policy()
ISSUES = issues()
CATS = {
    "user story": {"new": "Proposed", "active": "InProgress", "closed": "Completed", "removed": "Removed"},
    "bug": {"new": "Proposed", "closed": "Completed", "removed": "Removed"},
    "epic": {"new": "Proposed", "closed": "Completed", "removed": "Removed"},
}
ENTRY_KEYS = {"number", "title", "lane", "in_progress", "url", "blocked_by", "blocks", "deps_complete", "deps_note",
              "epic", "claim"}


def rel_url(n, host=HOST):
    return f"https://{host}/org/proj/_apis/wit/workItems/{n}"


def item(n, kind="User Story", state="New", tags="", title="T", rel=()):
    row = {"id": n, "fields": {"System.WorkItemType": kind, "System.State": state, "System.Tags": tags,
                               "System.Title": title}}
    if rel:
        row["relations"] = [{"rel": r, "url": u} for r, u in rel]
    return row


def run(rows, wanted, others=None, web_url=None, lanes=("feature", "bug")):
    return entries(P, ISSUES, list(lanes), {"value": rows}, wanted, CATS, others or {}, HOST,
                   web_url or (lambda n: f"https://x/p/_workitems/edit/{n}"))


def test_entries_shape_and_order():
    got = run([item(7), item(5, kind="Bug")], ["5", "7"])
    assert [e["number"] for e in got] == ["5", "7"]
    assert set(got[0]) == ENTRY_KEYS
    assert got[0]["lane"] == "bug" and got[1]["lane"] == "feature" and got[1]["claim"] is None
    assert got[0] | {"claim": None} == {
        "number": "5", "title": "T", "lane": "bug", "in_progress": False, "url": "https://x/p/_workitems/edit/5",
        "blocked_by": [], "blocks": [], "deps_complete": True, "deps_note": "", "epic": False, "claim": None}


def test_entries_odd_replies_dropped():
    rows = [None, item(True), item("5"), item(5), item(5), item(6), {"id": 3, "fields": "x"}, "junk",
            {"id": 3}]
    assert [e["number"] for e in run(rows, ["5", "3"])] == ["5"]
    assert run([item(5)], ["5"]) != []
    for reply in (None, [], {"value": "x"}, {"value": None}, {}):
        assert entries(P, ISSUES, ["feature"], reply, ["5"], CATS, {}, HOST, str) == []


def test_entries_closed_or_unknown_type_dropped():
    rows = [item(1, state="Closed"), item(2, state="Removed"), item(3, kind="Task"), item(4)]
    assert [e["number"] for e in run(rows, ["1", "2", "3", "4"])] == ["4"]


def test_entries_item_with_no_lane_is_left_out():
    assert run([item(1)], ["1"], lanes=("bug",)) == []


def test_entries_in_progress_tag_folded():
    got = run([item(1, tags="Other; AgentFlow:In-Progress"), item(2, tags="Other")], ["1", "2"])
    assert [e["in_progress"] for e in got] == [True, False]


def test_entries_epic_types_folded():
    got = run([item(1, kind="epic")], ["1"], lanes=("feature",))
    assert got[0]["epic"] is True and got[0]["number"] == "1"
    assert run([item(2)], ["2"])[0]["epic"] is False


def test_entries_predecessor_in_list_and_outside():
    rows = [item(5, rel=[(PREDECESSOR, rel_url(7)), (PREDECESSOR, rel_url(9)), (SUCCESSOR, rel_url(8))]),
            item(7), item(8, state="Closed")]
    got = run(rows, ["5", "7", "8"], {"9": "closed"})
    five = got[0]
    assert five["blocked_by"] == [{"number": "7", "state": "open", "repo": None},
                                  {"number": "9", "state": "closed", "repo": None}]
    assert five["blocks"] == [{"number": "8", "state": "closed", "repo": None}]
    assert five["deps_complete"] is True and five["deps_note"] == ""


def test_entries_other_relation_kinds_are_ignored():
    got = run([item(5, rel=[("System.LinkTypes.Related", rel_url(7)), ("ArtifactLink", "vstfs:///x")])], ["5"])
    assert got[0]["blocked_by"] == [] and got[0]["deps_complete"] is True


@pytest.mark.parametrize("url", [rel_url(7, "evil.example"), "http://dev.azure.com/o/_apis/wit/workItems/7",
                                 "https://dev.azure.com/o/_apis/wit/workItems/07", "nope", None, 7,
                                 rel_url(7) + "?x=1"])
def test_entries_unparseable_or_foreign_relation_is_unknown_bad(url):
    got = run([item(5, rel=[(PREDECESSOR, url), (PREDECESSOR, rel_url(9))])], ["5"], {"9": "open"})
    assert got[0]["deps_note"] == UNKNOWN_BAD and got[0]["deps_complete"] is False
    assert got[0]["blocked_by"] == [{"number": "9", "state": "open", "repo": None}]


def test_entries_relation_host_compared_without_case():
    got = run([item(5, rel=[(PREDECESSOR, rel_url(9, "DEV.Azure.COM"))])], ["5"], {"9": "open"})
    assert got[0]["deps_note"] == ""


def test_entries_more_than_refs_max_is_truncated():
    rels = [(PREDECESSOR, rel_url(1000 + n)) for n in range(REFS_MAX + 1)]
    got = run([item(5, rel=rels)], ["5"], {str(1000 + n): "open" for n in range(REFS_MAX + 1)})
    assert got[0]["deps_note"] == UNKNOWN_TRUNCATED and got[0]["deps_complete"] is False
    assert [r["number"] for r in got[0]["blocked_by"]] == [str(1000 + n) for n in range(REFS_MAX)]


def test_entries_linked_past_cap_is_unknown_bad():
    got = run([item(5, rel=[(PREDECESSOR, rel_url(9))])], ["5"], {})
    assert got[0]["deps_note"] == UNKNOWN_BAD and got[0]["blocked_by"] == []


def test_entries_title_cleaned():
    got = run([item(5, title="<b>x</b>\n\x07y" + "z" * 300)], ["5"])
    title = got[0]["title"]
    assert title.startswith("<b>x</b> y") and len(title) == TITLE_MAX and title.endswith("…")
    assert title.isprintable() and "\n" not in title
    assert run([item(5, title=None)], ["5"])[0]["title"] == ""


def test_entries_url_empty_when_web_url_raises():
    def boom(n):
        raise ValueError(n)
    assert run([item(5)], ["5"], web_url=boom)[0]["url"] == ""
    assert run([item(5)], ["5"], web_url=lambda n: 5)[0]["url"] == ""


def test_linked_outside_first_seen_dedup_uncut():
    rels = [(PREDECESSOR if n % 2 else SUCCESSOR, rel_url(100 + n)) for n in range(250)]
    reply = {"value": [item(5, rel=rels[:99] + [(PREDECESSOR, rel_url(7))]), item(6, rel=rels[99:199] + rels[:3]),
                       item(7, rel=rels[199:])]}  # 51 rows left: three items, each within REFS_MAX rows
    got = linked_outside(reply, ["5", "6", "7"], HOST)
    assert got == [str(100 + n) for n in range(250)]
    assert linked_outside(None, ["5"], HOST) == [] and linked_outside({"value": [None, "x", {}]}, [], HOST) == []
    assert linked_outside({"value": [item(5, rel=[(PREDECESSOR, rel_url(9, "evil.example"))])]}, [], HOST) == []


def test_relation_number():
    assert relation_number(rel_url(12), HOST) == "12"
    assert relation_number("https://dev.azure.com/o/_apis/wit/workitems/12", HOST) == "12"
    assert relation_number("https://dev.azure.com/_apis/wit/workItems/12", HOST) == "12"
    for bad in (rel_url(12, "evil.example"), rel_url(0), rel_url("1" * 11), "x", None, 5, rel_url(12) + "/"):
        assert relation_number(bad, HOST) is None


def test_web_url_pattern():
    assert WEB_URL.fullmatch("https://dev.azure.com/org/proj/_workitems/edit/12").group(1) == "12"
    assert WEB_URL.fullmatch("http://127.0.0.1:8123/org/proj/_workitems/edit/12")
    for bad in ("http://dev.azure.com/o/p/_workitems/edit/12", "https://dev.azure.com/o/p/_workitems/edit/012",
                "https://dev.azure.com/o/p/_workitems/edit/12/", "https://dev.azure.com/p/_workitems/edit/12 x",
                "http://localhost:80/o/p/_workitems/edit/12"):
        assert WEB_URL.fullmatch(bad) is None


def test_cached_claim():
    ok = {"by": "Dana Lee", "run": "20261211-1624-feature-x", "phase": "build", "updated": "2026-12-11 14:20 UTC"}
    assert cached_claim(ok) == ok and cached_claim(dict(UNKNOWN_CLAIM)) == UNKNOWN_CLAIM
    assert cached_claim({**ok, "run": "", "updated": ""}) == {**ok, "run": "", "updated": ""}
    for bad in (None, [], {**ok, "run": "../../x"}, {**ok, "by": "a@b.c"}, {**ok, "extra": 1}, {**ok, "phase": "Build!"},
                {**ok, "updated": "yesterday"}, {**ok, "by": ""}, {**ok, "by": "x" * 101}, {**ok, "by": "a\nb"},
                {**ok, "phase": ""}, {"by": "x"}, {**ok, "by": 5}):
        assert cached_claim(bad) == UNKNOWN_CLAIM and cached_claim(bad) is not UNKNOWN_CLAIM
    assert UNKNOWN_CLAIM == {"by": "unknown", "run": "", "phase": "unknown", "updated": ""}
    with pytest.raises(TypeError):
        UNKNOWN_CLAIM["by"] = "x"


def test_claim_run_grammar_is_claims_boards():
    assert f"(?P<run>{RUN_GRAMMAR})" in claims_boards.CLAIM_LINE.pattern


def test_mirrored_constants_match_backlog():
    assert (ISSUES_MAX, REFS_MAX, TITLE_MAX, UNKNOWN_TRUNCATED, UNKNOWN_BAD) == (
        backlog.ISSUES_MAX, backlog.REFS_MAX, backlog.TITLE_MAX, backlog.UNKNOWN_TRUNCATED, backlog.UNKNOWN_BAD)
    assert CLOSED_CATEGORIES == ("Completed", "Removed")
