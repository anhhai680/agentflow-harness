"""K9b-ctx: the pure pieces of `context_pack` that find and name entry points (constants, shares, route keys, phrases)."""
from __future__ import annotations

import dataclasses

import pytest

from agentflow import context_pack as cp
from agentflow.graph_model import Node


def node(kind, path, name="", *, line=1, end=1, trust="code", sig="", text=""):
    return Node(f"r:{kind}:{path}#{name}", kind, name or path, path, line, end, trust, sig, text)


def test_shares():
    assert cp.shares(800) == (250, 250)
    assert cp.shares(400) == (125, 125)
    assert cp.shares(0) == (0, 0)
    assert cp.shares(-5) == (0, 0)


def test_route_text():
    assert cp.route_text("http:POST:/api/orders/:") == ("http", "POST /api/orders/{}")
    assert cp.route_text("grpc:pkg.Svc/Method") == ("grpc", "pkg.Svc/Method")
    assert cp.route_text("screen:/cart/:") == ("screen", "/cart/{}")
    for bad in ("screen:cart", "http:FOO:/x", "http:GET:/a b", "cmd:x", ""):
        assert cp.route_text(bad) is None


def test_kind_words_cover_every_family():
    assert cp.KIND_WORD == {"http": "route", "grpc": "rpc", "screen": "screen"}


def test_k2_route_still_drops_screen():
    assert cp._route(node("route", "a.ts", "screen:/cart")) is None


def test_phrases_keys_and_method_paths_in_order():
    text = "see http:POST:/api/orders then GET /users/{id} and grpc:pkg.Svc/M"
    assert cp.phrases([text]) == ("http:POST:/api/orders", "http:GET:/users/:", "grpc:pkg.Svc/M")


@pytest.mark.parametrize("text", ["`POST /api/orders`.", "(POST /api/orders)", "POST /api/orders."])
def test_phrases_strip_markdown_punctuation(text):
    assert cp.phrases([text]) == ("http:POST:/api/orders",)


def test_phrases_read_a_written_screen_key_and_keep_a_trailing_parameter():
    assert cp.phrases(["open screen:/cart/: now"]) == ("screen:/cart/:",)


def test_phrases_ignore_what_is_not_a_phrase():
    assert cp.phrases(["post /x/y"]) == ()
    assert cp.phrases(["FETCH /x"]) == ()
    assert cp.phrases(["XPOST /x/y"]) == ()
    assert cp.phrases(["http:FOO:/x"]) == ()
    assert cp.phrases(["GET relative/path"]) == ()


def test_phrases_read_any_and_keep_a_duplicate_once():
    assert cp.phrases(["ANY /x/y and ANY /x/y and http:ANY:/x/y"]) == ("http:ANY:/x/y",)


def test_phrases_skip_non_str_and_over_long_candidates():
    assert cp.phrases([None, 7, "GET /" + "a" * 300, "GET /ok"]) == ("http:GET:/ok",)


def test_phrases_stop_at_the_eighth_and_read_the_plan_first():
    many = " ".join(f"GET /p/{n}" for n in range(12))
    got = cp.phrases([many])
    assert len(got) == cp.PHRASES_MAX == 8
    assert got[-1] == "http:GET:/p/7"
    assert cp.phrases(["GET /p/one", "GET /t/two"])[0] == "http:GET:/p/one"


def test_records_are_frozen():
    block = cp.Block("card", ("h",), ("a",), (), 1)
    assert block.roots == ()
    with pytest.raises(dataclasses.FrozenInstanceError):
        block.lines = ()


def test_constants_match_the_spec():
    assert cp.CARD_PHASES == ("define", "plan")
    assert (cp.ENTRIES_MAX, cp.PHRASES_MAX, cp.PHRASE_CHARS) == (2, 8, 200)
    assert (cp.ENTRY_NODES, cp.STEPS_SHOWN, cp.BRANCHES_SHOWN, cp.ENTRY_TESTS) == (12, 6, 3, 3)
    assert cp.PLAN_BYTES == 256 * 1024
    assert (cp.REACH_SEEDS, cp.REACH_WORK, cp.REACH_LINES, cp.REACH_ROUTES, cp.REACH_TESTS) == (20, 600, 5, 3, 5)
    assert (cp.CARD_ENTRIES, cp.CARD_ENTITIES_SHOWN, cp.CARD_PACKAGES_SHOWN) == (8, 5, 10)
    assert (cp.ENTRY_DEPTH, cp.REACH_DEPTH, cp.REACH_NODES) == (2, 4, 60)
    assert cp.PARTS == ("card", "entries", "reach")
