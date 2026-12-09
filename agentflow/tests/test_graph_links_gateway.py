"""Steps 8 and 9 of `graph_link.link`: the two rows of a declared gateway hop (pure, dataclass inputs only)."""

import pytest

from agentflow import graph_link
from agentflow.graph_link import (
    GATEWAY_ROUTES_PER_ENDPOINT,
    Ask,
    GatewayEndpoint,
    HttpRoute,
    Offer,
    Want,
    gateway_holds,
    gateway_rewrite,
    link,
    same_template,
    segments_hold,
)


def ep(prefix, match="prefix", rewrite="", cluster="bff-service", path="envoy.yaml", line=3):
    return GatewayEndpoint(path, line, match, prefix, rewrite, cluster)


def call(key, path="src/api/orders.ts", line=12):
    return Want(key, path, line, False)


@pytest.mark.parametrize("prefix, match, template, held", [
    ("/v1/b-x", "prefix", "/v1/b-x/list", True), ("/v1/b-x", "prefix", "/v1/b-x", True),
    ("/v1/b-k", "prefix", "/v1/b-kho", False),          # segment-aligned (Decision 58)
    ("/v1/b-x", "path", "/v1/b-x/list", False), ("/v1/b-x/health", "path", "/v1/b-x/health", True),
    ("/v1/:/x", "sep", "/v1/abc/x/y", True), ("/v1/b-x", "prefix", "/v1/:/list", False),
    ("/v1/b-x", "prefix", "/v1/B-x/list", False),       # case-sensitive
    ("/v1/b-x/list", "prefix", "/v1/b-x", False),       # the template is shorter than the prefix
])
def test_gateway_holds(prefix, match, template, held):
    assert gateway_holds(ep(prefix, match), template) is held


def test_segments_hold_root_prefix_holds_everything_unless_whole():
    assert segments_hold("/", "/v1/x", whole=False) is True
    assert segments_hold("/", "/v1/x", whole=True) is False
    assert segments_hold("/", "/", whole=True) is True


def test_gateway_rewrite():
    assert gateway_rewrite(ep("/v1/b-x", rewrite="/v1/bff-x"), "/v1/b-x/list") == "/v1/bff-x/list"
    assert gateway_rewrite(ep("/v1/b-x", rewrite="/"), "/v1/b-x/list") == "/list"
    assert gateway_rewrite(ep("/v1/b-x", rewrite="/"), "/v1/b-x") == "/"
    assert gateway_rewrite(ep("/v1/b-x"), "/v1/b-x/list") == "/v1/b-x/list"
    assert gateway_rewrite(ep("/v1/b-x/health", "path", rewrite="/h"), "/v1/b-x/health") == "/v1/b-x/health"


@pytest.mark.parametrize("a, b, same", [
    ("/v1/x/:", "/v1/x/:", True), ("/v1/x/:", "/v1/x/42", True), ("/v1/:/y", "/v1/x/y", True),
    ("/v1/x", "/v1/y", False), ("/v1/x", "/v1/x/y", False),
])
def test_same_template(a, b, same):
    assert same_template(a, b) is same


def test_step_8_needs_declared_and_two_literals():
    offer = Offer("gw", (), (), endpoints=(ep("/v1/b-x"), ep("/a", cluster="svc-a", line=9)))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"), call("call:GET:/a/z", line=20)))
    assert link(offer, ask)[0] == ()
    rows, note = link(offer, ask, declared=True)
    assert [(r.key, r.provider_path, r.package_path, r.consumer_path, r.line, r.grain, r.confidence, r.via)
            for r in rows] == [
        ("gw:prefix:/v1/b-x", "envoy.yaml", "", "src/api/orders.ts", 12, "http", "heuristic", "")]
    assert note == "short_prefix 1"


def test_step_8_first_endpoint_of_a_file_wins():
    offer = Offer("gw", (), (), endpoints=(ep("/v1/b-x/list", line=20), ep("/v1/b-x", line=3),
                                           ep("/v1/b-x/list/all", line=30)))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"),))
    rows, _ = link(offer, ask, declared=True)
    assert [r.key for r in rows] == ["gw:prefix:/v1/b-x"]  # the lower line holds it, the later ones are shadowed


def test_step_8_one_row_for_each_file_that_holds():
    offer = Offer("gw", (), (), endpoints=(ep("/v1/b-x", path="a.yaml"), ep("/v1/b-x/list", path="b.yaml")))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"),))
    rows, _ = link(offer, ask, declared=True)
    assert [(r.provider_path, r.key) for r in rows] == [
        ("a.yaml", "gw:prefix:/v1/b-x"), ("b.yaml", "gw:prefix:/v1/b-x/list")]


def test_step_8_caps_rows_per_call():
    endpoints = tuple(ep("/v1/b-x", path=f"env{n:02}.yaml") for n in range(11))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"),))
    rows, _ = link(Offer("gw", (), (), endpoints=endpoints), ask, declared=True)
    assert [r.provider_path for r in rows] == [f"env{n:02}.yaml" for n in range(10)]


def test_step_8_ignores_a_call_that_is_not_http_and_an_endpoint_with_a_bad_prefix():
    offer = Offer("gw", (), (), endpoints=(ep("/v1/b-x"), ep("/v1/{x}/y", path="b.yaml"), ep("/v1/b/", path="c.yaml")))
    ask = Ask("web", (), (call("msgcall:/v1/b-x/list"), call("call:GET:/v1/b-x/list", line=30)))
    rows, _ = link(offer, ask, declared=True)
    assert [(r.provider_path, r.line) for r in rows] == [("envoy.yaml", 30)]


def test_step_8_two_calls_on_one_line_reaching_one_endpoint_are_one_row():
    offer = Offer("gw", (), (), endpoints=(ep("/v1/b-x"),))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"), call("call:POST:/v1/b-x/list")))
    assert len(link(offer, ask, declared=True)[0]) == 1


def _routes(n, base="/v1/bff-x/r"):
    return tuple(HttpRoute(f"http:GET:{base}{i:02}", f"Api/R{i:02}.cs", False) for i in range(n))


def test_step_9_is_cluster_gated_and_carries_via():
    offer = Offer("bff", (), (), http=(HttpRoute("http:GET:/v1/bff-x/list", "Api/Orders.cs", False),
                                       HttpRoute("http:GET:/v1/other", "Api/Other.cs", False)))
    ask = Ask("gw", (), (), endpoints=(ep("/v1/b-x", rewrite="/v1/bff-x"),))
    rows, _ = link(offer, ask, declared=True, clusters={"bff-service": "bff"})
    assert [(r.key, r.provider_path, r.package_path, r.consumer_path, r.line, r.grain, r.confidence, r.via)
            for r in rows] == [
        ("http:GET:/v1/bff-x/list", "Api/Orders.cs", "", "envoy.yaml", 3, "http", "heuristic", "gw:prefix:/v1/b-x")]
    assert link(offer, ask, clusters={"bff-service": "bff"})[0] == ()  # not declared
    rows, note = link(offer, ask, declared=True, clusters={"bff-service": ""})
    assert rows == () and "cluster_unresolved 1" in note
    rows, note = link(offer, ask, declared=True, clusters={})  # an absent name counts the same
    assert rows == () and "cluster_unresolved 1" in note
    rows, note = link(offer, ask, declared=True, clusters={"bff-service": "other"})  # names another provider
    assert rows == () and "cluster_unresolved" not in note


def test_step_9_caps_at_50_and_counts_the_rest():
    assert GATEWAY_ROUTES_PER_ENDPOINT == 50
    offer = Offer("bff", (), (), http=_routes(60))
    ask = Ask("gw", (), (), endpoints=(ep("/v1/b-x", rewrite="/v1/bff-x"),))
    rows, note = link(offer, ask, declared=True, clusters={"bff-service": "bff"})
    assert len(rows) == 50 and note == "gateway_rows_cut 10"
    assert rows[0].key == "http:GET:/v1/bff-x/r00"


def test_step_9_uses_the_prefix_when_there_is_no_rewrite():
    offer = Offer("bff", (), (), http=(HttpRoute("http:GET:/v1/b-x/list", "Api/A.cs", False),
                                       HttpRoute("http:GET:/v1/b-xy/list", "Api/B.cs", False)))
    ask = Ask("gw", (), (), endpoints=(ep("/v1/b-x"),))
    rows, _ = link(offer, ask, declared=True, clusters={"bff-service": "bff"})
    assert [r.key for r in rows] == ["http:GET:/v1/b-x/list"]  # segment-aligned


def test_step_9_a_root_rewrite_holds_every_route():
    offer = Offer("bff", (), (), http=(HttpRoute("http:GET:/list", "Api/A.cs", False),
                                       HttpRoute("http:GET:/v1/x", "Api/B.cs", False)))
    ask = Ask("gw", (), (), endpoints=(ep("/v1/b-x", rewrite="/"),))
    rows, _ = link(offer, ask, declared=True, clusters={"bff-service": "bff"})
    assert sorted(r.key for r in rows) == ["http:GET:/list", "http:GET:/v1/x"]


def test_notes_come_in_order_after_the_existing_notes_and_only_when_positive():
    offer = Offer("bff", (), (), http=_routes(52))
    ask = Ask("gw", (), (), endpoints=(ep("/v1/b-x", rewrite="/v1/bff-x"), ep("/v1/c-x", cluster="nope", line=8)))
    rows, note = link(offer, ask, cap=40, declared=True, clusters={"bff-service": "bff"})
    assert len(rows) == 40
    assert note == "10 rows past the cap of 40; gateway_rows_cut 2; cluster_unresolved 1"


def test_both_steps_spend_the_http_work_budget(monkeypatch):
    files = tuple(ep("/v1/b-x", path=f"env{n}.yaml") for n in range(3))
    wants = tuple(call(f"call:GET:/v1/b-x/r{n}", line=n + 1) for n in range(4))
    step_8 = (Offer("gw", (), (), endpoints=files), Ask("web", (), wants))
    step_9 = (Offer("bff", (), (), http=_routes(6, "/v1/b-x/r")), Ask("gw", (), (), endpoints=(ep("/v1/b-x"),)))
    clusters = {"bff-service": "bff"}
    assert len(link(*step_8, declared=True, clusters=clusters)[0]) == 12
    assert len(link(*step_9, declared=True, clusters=clusters)[0]) == 6
    monkeypatch.setattr(graph_link, "HTTP_WORK", 5)
    fewer_8 = link(*step_8, declared=True, clusters=clusters)[0]
    fewer_9 = link(*step_9, declared=True, clusters=clusters)[0]
    assert 0 < len(fewer_8) < 12
    assert len(fewer_9) < 6


def test_a_direct_pair_makes_no_row_through_a_rewrite():
    offer = Offer("bff", (), (), http=(HttpRoute("http:GET:/v1/bff-x/list", "Api/Orders.cs", False),))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"),))
    assert link(offer, ask, declared=True, clusters={"bff-service": "bff"})[0] == ()
