"""Steps 8 and 9 of `graph_link.link`: the two rows of a declared gateway hop (pure, dataclass inputs only), and the
relink of the K9d-topology fixture workspace (cluster sets, gateway rows, proposals)."""

import dataclasses
import shutil
from pathlib import Path

import pytest
from conftest import ENGINE, run_git
from test_graph_build import need_grammars
from test_graph_workspace import build_all, git_repo, links, pack_text, write_user

from agentflow import graph_link, graph_pin, graph_store, graph_topology, graph_workspace
from agentflow.graph_workspace import member_id, relink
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


# --- the relink of the K9d-topology workspace ---

TOPO = ENGINE / "tests" / "fixtures" / "graph" / "k9d-topology"
NAMES = ("frontend", "gateway", "bff", "svc-a")
HOPS = ("frontend -> gateway", "gateway -> bff")
B_X = "gw:prefix:/v1/b-x"


@dataclasses.dataclass
class Topo:
    repos: dict[str, Path]

    def id(self, name: str) -> str:
        return member_id(self.repos[name])


@pytest.fixture
def make(tmp_path, monkeypatch):
    """`make(calls, extra, prepare, shares)`: the four fixture repositories (each changed by `prepare(dirs)` first, when
    it is given; `extra` more repositories with nothing in them; `shares` a member's `graph.share`), indexed and joined."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)  # the suite may itself run inside an agentflow session
    monkeypatch.delenv(graph_pin.ENV, raising=False)
    need_grammars()

    def make_topo(calls=HOPS, extra=(), prepare=None, shares=None) -> Topo:
        root, sources = tmp_path / "topo", tmp_path / "sources"
        dirs = {name: sources / name for name in NAMES}
        for name, path in dirs.items():
            shutil.copytree(TOPO / name, path)
        for name in extra:
            dirs[name] = sources / name
            dirs[name].mkdir()
            (dirs[name] / "README.md").write_text("nothing here\n", encoding="utf-8")
        if prepare is not None:
            prepare(dirs)
        root.mkdir()
        repos = {}
        for name, path in dirs.items():
            graph = {"enabled": True, **({"share": shares[name]} if shares and name in shares else {})}
            repos[name] = git_repo(path, root / name, pack_text(graph))
        write_user(list(repos.values()), graph=True, calls=list(calls))
        build_all()
        relink()
        return Topo(repos)

    return make_topo


def retarget(gateway: Path, old: str, new: str) -> None:
    """Rename a cluster in each of the gateway's Envoy files."""
    for name in ("envoy.yaml", "edge.envoy.json"):
        path = gateway / name
        path.write_text(path.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")


def http_rows() -> set[tuple]:
    return {(r.consumer, r.provider, r.key, r.via) for r in links().rows if r.grain == "http"}


def test_two_declared_hops_give_rows_on_both_pairs(make):  # success criterion 2
    topo = make()
    rows = http_rows()
    assert (topo.id("frontend"), topo.id("gateway"), B_X, "") in rows
    assert (topo.id("gateway"), topo.id("bff"), "http:GET:/v1/bff-x/list", B_X) in rows


@pytest.mark.parametrize("calls, gone", [(("gateway -> bff",), "frontend"), (("frontend -> gateway",), "bff")])
def test_without_a_line_that_hop_has_no_row(make, calls, gone):
    topo = make(calls=calls)
    rows = http_rows()
    assert rows, "the declared hop still has its rows"
    assert not any(gone_id in (consumer, provider) for consumer, provider, _, _ in rows
                   for gone_id in (topo.id(gone),))


def test_a_direct_line_makes_no_row_through_the_gateway(make):
    make(calls=("frontend -> bff",))
    assert http_rows() == set()


def test_a_cluster_that_names_no_member_links_nothing(make):
    def rename(dirs):
        retarget(dirs["gateway"], "bff-service", "ledger")

    topo = make(calls=("gateway -> bff",), prepare=rename)
    assert http_rows() == set()
    assert "cluster_unresolved" in links().pairs[(topo.id("bff"), topo.id("gateway"))].note


def proposals() -> dict[tuple[str, str], set[str]]:
    return {(p.consumer, p.provider): {e.kind for e in p.evidence} for p in links().topology.proposals}


def test_proposals_at_relink(make):  # success criterion 3 (data part)
    make(calls=())
    got = proposals()
    assert got[("gateway", "bff")] == {"name"}
    assert got[("frontend", "gateway")] == {"gateway"}
    assert ("frontend", "bff") not in got


def test_an_ambiguous_cluster_is_unmatched_and_never_proposed(make):
    make(calls=(), extra=("payments", "payments-service"))
    topology = links().topology
    lost = {u.name: u for u in topology.unmatched}
    assert (lost["payments"].reason, lost["payments"].candidates) == ("ambiguous", ("payments", "payments-service"))
    assert not any({"payments", "payments-service"} & {p.consumer, p.provider} for p in topology.proposals)


def test_a_cluster_naming_nobody_is_unmatched_as_none(make):
    make(calls=())
    lost = {u.name: u for u in links().topology.unmatched}
    assert (lost["payments"].reason, lost["payments"].candidates) == ("none", ())


def test_a_declared_pair_is_not_proposed(make):
    make()  # both hops declared
    got = proposals()
    assert ("gateway", "bff") not in got and ("frontend", "gateway") not in got
    assert ("gateway", "svc-a") in got  # an undeclared pair still is


def test_share_none_member_is_never_proposed(make):
    make(calls=(), shares={"bff": "none"})
    topology = links().topology
    assert not any("bff" in (p.consumer, p.provider) for p in topology.proposals)
    lost = {u.name: u for u in topology.unmatched}
    assert (lost["bff-service"].reason, lost["bff-service"].candidates) == ("none", ())


def test_a_focused_relink_keeps_proposals_it_did_not_read(make):  # Review Focus 5
    topo = make(calls=())
    assert ("gateway", "bff") in proposals()
    relink(focus=topo.id("svc-a"))
    assert ("gateway", "bff") in proposals()
    gateway = topo.repos["gateway"]
    retarget(gateway, "bff-service", "svc-a")
    run_git(gateway, "commit", "-q", "-am", "route to svc-a")
    build_all()
    relink(focus=topo.id("gateway"))
    got = proposals()
    assert ("gateway", "bff") not in got
    assert ("gateway", "svc-a") in got


def test_merge_keeps_what_a_relink_did_not_read():
    def line(consumer, provider):
        return graph_topology.Proposal(graph_topology.proposal_id(consumer, provider), consumer, provider, ())

    def lost(name, gateway):
        return graph_topology.Unmatched(name, "none", (), gateway, "envoy.yaml", 3)

    old = graph_topology.Proposals((line("a", "b"), line("a", "c"), line("x", "y")), 0,
                                   (lost("n1", "x"), lost("n2", "a")), 0)
    new = graph_topology.Proposals((line("a", "d"),), 0, (lost("n3", "a"),), 0)
    got = graph_workspace._merge_topology(old, new, {"a", "b", "c", "d"})  # `x` and `y` were not read
    assert [(p.consumer, p.provider) for p in got.proposals] == [("a", "d"), ("x", "y")]
    assert [u.name for u in got.unmatched] == ["n3", "n1"] or [u.name for u in got.unmatched] == ["n1", "n3"]
    assert {u.name for u in got.unmatched} == {"n1", "n3"}


def test_clusters_name_one_member_by_id_or_nothing():
    def store(*clusters):
        endpoints = tuple(ep("/v1/a", cluster=name) for name in clusters)
        return graph_workspace._Store(None, None, None, {"ask": Ask("i0", (), (), endpoints)})  # type: ignore[arg-type]

    stores = {"i0": store("bff-service", "gateway", "nobody")}
    labels = {"i1": "bff", "i2": "gateway", "i3": "gateway"}
    assert graph_workspace._clusters(stores, labels) == {"bff-service": "i1", "gateway": "", "nobody": ""}


def test_the_frontend_store_offers_no_endpoints_and_the_gateway_both(make):
    topo = make(calls=())
    from agentflow import pack

    def read(name):
        conn = graph_store.open_read(graph_store.path_for(pack.state_dir(topo.repos[name])), checkout=topo.repos[name])
        try:
            return graph_store.offer(conn, "x"), graph_store.ask(conn, "x")
        finally:
            conn.close()

    offer, ask = read("frontend")
    assert offer.endpoints == () and ask.endpoints == ()
    offer, ask = read("gateway")
    assert offer.endpoints == ask.endpoints
    first = [e for e in offer.endpoints if e.path == "envoy.yaml"][0]
    assert (first.match, first.prefix, first.rewrite, first.cluster) == ("prefix", "/v1/b-x", "/v1/bff-x", "bff-service")
