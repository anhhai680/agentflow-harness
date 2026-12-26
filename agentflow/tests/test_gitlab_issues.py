"""The pure rules of a GitLab issue: who may see it, its URLs, its reply shapes, its blockers and when to read them."""
from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from agentflow import finding_issues
from agentflow.gitlab_issues import (
    PROJECT,
    any_url,
    blockers,
    card_rows,
    closes,
    due,
    is_open_to_all,
    issue,
    own_url,
    state,
)

HOST = "gitlab.com"
WEB = "https://gitlab.com/fabrikam/platform/api"
RAW = {"iid": 7, "title": "T", "description": None, "state": "opened", "labels": ["bug"], "confidential": False,
       "issue_type": "issue", "web_url": "https://evil.example/x"}
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)


def test_only_exactly_false_is_open_to_all():
    assert is_open_to_all({"confidential": False})
    for reply in ({}, *({"confidential": odd} for odd in (True, None, 0, "", "false", []))):
        assert not is_open_to_all(reply)


def test_an_issue():
    assert issue(RAW, 7, WEB) == {"title": "T", "body": "", "url": f"{WEB}/-/issues/7", "labels": [{"name": "bug"}]}
    assert issue({**RAW, "description": "D"}, 7, WEB)["body"] == "D"


@pytest.mark.parametrize("change", [{"iid": 8}, {"iid": True}, {"iid": "7"}, {"title": None}, {"description": 3},
                                    {"state": "locked"}, {"labels": "bug"}, {"labels": [{"name": "bug"}]}])
def test_an_odd_issue_is_refused(change):
    assert issue({**RAW, **change}, 7, WEB) is None


@pytest.mark.parametrize("reply", [None, [], "x", 7, {}, {**RAW, "state": []}])
def test_a_reply_of_another_shape_is_refused_without_an_error(reply):
    assert issue(reply, 7, WEB) is None


@pytest.mark.parametrize("url, found", [
    ("https://gitlab.com/a/b/-/issues/7", ("a/b", "7")), ("https://GITLAB.com/a/b/c/d/-/work_items/7", ("a/b/c/d", "7")),
    ("https://gitlab.com/a/b/-/issues/07", None), ("https://gitlab.com/a/b/-/issues/12345678901", None),
    ("https://gitlab.com/a/-/issues/7", None), ("http://gitlab.com/a/b/-/issues/7", None),
    ("https://gitlab.com:8443/a/b/-/issues/7", None), ("https://u@gitlab.com/a/b/-/issues/7", None),
    ("https://gitlab.com/a/b/-/issues/7?x=1", None), ("https://gitlab.com/a/b/-/issues/7#n", None),
    ("https://gitlab.com.evil.example/a/b/-/issues/7", None), ("https://gitlab.com/a/b/-/issues/7\n", None),
    ("https://gitlab.com/a/b/-/issues/٧", None)])
def test_any_url(url, found):
    match = any_url("gitlab.com").fullmatch(url)
    assert (match and match.groups()) == found


@pytest.mark.parametrize("path", ["a", "a/..", "../a", "./a/b", "a/./b", "a/-/b", "a//b", "a/b/", "a/b c", "a/é"])
def test_a_path_that_is_no_project(path):
    assert PROJECT.fullmatch(path) is None
    assert any_url(HOST).fullmatch(f"https://{HOST}/{path}/-/issues/7") is None


@pytest.mark.parametrize("path", ["a/b", "a/b/c/d", "a.b/.github", "-a/b-", "a/..."])
def test_a_project_path(path):
    assert PROJECT.fullmatch(path)


def test_own_url():
    own = own_url(HOST, "a.b/c")
    for url in ("https://gitlab.com/a.b/c/-/issues/7", "https://gitlab.com/a.b/c/-/work_items/7",
                "HTTPS://GitLab.com/A.B/C/-/Issues/7"):
        assert own.fullmatch(url).group(1) == "7"
    for url in ("https://gitlab.com/axb/c/-/issues/7", "https://gitlab.com/a.b/c/d/-/issues/7",
                "https://gitlabxcom/a.b/c/-/issues/7", "https://gitlab.com/a.b/c/-/issues/07",
                "https://gitlab.com/a.b/c/-/issues/7\n"):
        assert own.fullmatch(url) is None


def test_state():
    assert state(RAW, 7) == "OPEN"
    assert state({**RAW, "state": "closed"}, 7) == "CLOSED"
    assert state({**RAW, "confidential": True}, 7) == "OPEN"
    for reply in ({**RAW, "iid": 8}, {**RAW, "iid": True}, {**RAW, "state": "locked"}, {**RAW, "state": []}, None):
        assert state(reply, 7) is None


def test_card_rows():
    good = {**RAW, "labels": ["bug", "ui"]}
    rows = [good, {**good, "iid": 2, "confidential": True},
            {k: v for k, v in {**good, "iid": 3}.items() if k != "confidential"},
            {**good, "iid": 4, "state": "closed"}, {**good, "iid": 5, "issue_type": "incident"},
            {**good, "iid": 6, "labels": ["ui"]}, {**good, "iid": 8, "title": None}, "row"]
    card = {"number": 7, "title": "T", "url": f"{WEB}/-/issues/7", "labels": [{"name": "bug"}, {"name": "ui"}]}
    assert card_rows(rows, "bug", WEB) == [card]
    assert card_rows(rows, "BUG", WEB) == [card]
    assert [row["number"] for row in card_rows(rows, None, WEB)] == [7, 6]


def test_card_rows_compare_labels_as_normalised_text():
    composed, decomposed = "caf\N{LATIN SMALL LETTER E WITH ACUTE}", "cafe\N{COMBINING ACUTE ACCENT}"
    assert [row["number"] for row in card_rows([{**RAW, "labels": [decomposed]}], composed, WEB)] == [7]


@pytest.mark.parametrize("change", [{"iid": True}, {"iid": "7"}, {"iid": 0}, {"iid": 10**10}, {"description": 3},
                                    {"labels": "bug"}, {"labels": [3]}, {"state": []}])
def test_an_odd_card_row_is_left_out(change):
    assert card_rows([{**RAW, **change}], None, WEB) == []


@pytest.mark.parametrize("reply", [None, {}, "x", 7])
def test_cards_from_a_reply_that_is_no_list(reply):
    assert card_rows(reply, None, WEB) is None


def _link(kind, iid=3, project="a/b", word="opened", host=HOST):
    return {"link_type": kind, "iid": iid, "state": word, "web_url": f"https://{host}/{project}/-/work_items/{iid}",
            "title": "secret"}


def _node(iid=3, project="a/b", word="OPEN"):
    return {"number": iid, "url": f"https://gitlab.com/{project}/-/issues/{iid}", "state": word}


def test_blockers():
    links = [_link("is_blocked_by"), _link("blocks", 4, "c/d/e", "closed"), _link("relates_to", 5)]
    assert blockers(links, HOST) == {"blockedBy": {"nodes": [_node()], "totalCount": 1},
                                     "blocking": {"nodes": [_node(4, "c/d/e", "CLOSED")], "totalCount": 1}}
    empty = {"nodes": [], "totalCount": 0}
    assert blockers([], HOST) == {"blockedBy": empty, "blocking": empty}


@pytest.mark.parametrize("change", [
    {"web_url": "https://evil.example/a/b/-/issues/3"}, {"web_url": None}, {"web_url": 3},
    {"web_url": "https://gitlab.com/a/b/-/issues/4"}, {"web_url": "https://gitlab.com/a/../-/issues/3"},
    {"web_url": f"https://gitlab.com/a/{'b' * 512}/-/issues/3"}, {"iid": True}, {"iid": "3"}, {"iid": 0},
    {"iid": None}, {"state": "locked"}, {"state": []}])
def test_a_link_that_cannot_be_used_is_a_node_without_a_url(change):
    lists = blockers([{**_link("is_blocked_by"), **change}], HOST)
    assert [node["url"] for node in lists["blockedBy"]["nodes"]] == [""]
    assert lists["blockedBy"]["totalCount"] == 1
    assert lists["blocking"] == {"nodes": [], "totalCount": 0}


@pytest.mark.parametrize("link", [_link("duplicates"), _link(None), _link([]), "link", None])
def test_a_link_of_an_unknown_type_is_in_both_lists(link):
    lists = blockers([link], HOST)
    for name in ("blockedBy", "blocking"):
        assert [node["url"] for node in lists[name]["nodes"]] == [""]
        assert lists[name]["totalCount"] == 1


@pytest.mark.parametrize("reply", [None, {}, "x", 7])
def test_blockers_from_a_reply_that_is_no_list(reply):
    assert blockers(reply, HOST) is None


def test_closes():
    entry = {"iid": 7, "project_id": 42}
    assert closes([{"iid": 1, "project_id": 42}, entry], 7, 42) is True
    assert closes([{"iid": 7, "project_id": 43}], 7, 42) is False
    assert closes([{"iid": 8, "project_id": 42}], 7, 42) is False
    assert closes([], 7, 42) is False
    assert closes([None, "x", {}], 7, 42) is False
    assert closes([{"iid": True, "project_id": 42}], 1, 42) is False
    assert closes([{"iid": 7, "project_id": True}], 7, 1) is False
    for reply in (None, {}, "x"):
        assert closes(reply, 7, 42) is None


def _ago(seconds):
    return (NOW - timedelta(seconds=seconds)).isoformat(timespec="seconds")


def _row(number, deps_at, complete=True):
    return {"number": number, "deps_at": deps_at, "deps_complete": complete}


def test_due():
    cards = [{"number": str(n)} for n in range(1, 7)]
    cached = [_row("2", _ago(599)), _row("3", _ago(601)), _row("4", _ago(-3600)), _row("5", 7),
              _row("6", _ago(3 * 3600))]
    assert due(cards, cached, NOW) == ["1", "4", "5", "6", "3"]


@pytest.mark.parametrize("row, is_due", [
    (_row("1", _ago(10)), False), (_row("1", _ago(10), False), True), (_row("1", _ago(10), 1), True),
    (_row("1", _ago(600)), False), (_row("1", _ago(0)), False), (_row("1", _ago(601)), True),
    (_row("1", "2026-12-26T11:59:00"), True), (_row("1", "yesterday"), True), (_row("1", None), True),
    ({"number": "1", "deps_complete": True}, True)])
def test_whether_one_card_is_due(row, is_due):
    assert due([{"number": "1"}], [row], NOW) == (["1"] if is_due else [])


def test_due_puts_a_time_without_a_zone_before_an_old_read():
    cards = [{"number": "1"}, {"number": "2"}]
    cached = [_row("1", _ago(3600)), _row("2", "2026-12-26T11:59:00")]
    assert due(cards, cached, NOW) == ["2", "1"]


def test_due_passes_over_rows_that_are_no_cards():
    cached = ["row", None, {}, {"number": []}]
    assert due([{"number": "1"}, "card", {}, {"number": 2}], cached, NOW) == ["1"]


@pytest.mark.parametrize("run, url, number", [
    ({"gitlab_host": "gitlab.contoso.com"}, "https://gitlab.contoso.com/a/b/c/-/issues/12", "12"),
    ({"gitlab_host": "gitlab.contoso.com"}, "https://github.com/a/b/issues/12", None),
    ({"gitlab_host": "gitlab.contoso.com"}, "https://gitlab.com/a/b/c/-/issues/12", None),
    ({"gitlab_host": "gitlab.contoso.com"}, "https://gitlab.contoso.com/a/b/c/-/issues/012", None),
    ({}, "https://github.com/a/b/issues/12", "12"),
    ({}, "https://gitlab.com/a/b/-/issues/12", None),
    ({"ghe_host": "ghe.contoso.com"}, "https://ghe.contoso.com/a/b/issues/12", "12"),
    ({"ghe_host": "ghe.contoso.com"}, "https://github.com/a/b/issues/12", None),
    ({}, "https://github.com/a/b/issues/12) [x](https://evil.example", None)])
def test_filed_number(run, url, number):
    assert finding_issues.filed_number(run, url) == number
