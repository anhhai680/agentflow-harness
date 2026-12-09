"""graph_topology: what a cluster name names, and the `workspace.calls` lines the index proposes (pure)."""

import ast
import hashlib
from pathlib import Path

import pytest

from agentflow import graph_topology
from agentflow.graph_link import GatewayEndpoint, Want
from agentflow.graph_topology import (
    EMPTY,
    EVIDENCE_MAX,
    PROPOSALS_MAX,
    UNMATCHED_MAX,
    Evidence,
    Proposals,
    Resolution,
    Unmatched,
    common_prefix,
    propose,
    proposal_id,
    resolve,
    tokens,
)


def ep(prefix="/v1/b-x", cluster="bff-service", path="envoy.yaml", line=4, rewrite="", match="prefix"):
    return GatewayEndpoint(path, line, match, prefix, rewrite, cluster)


def call(key="call:GET:/v1/b-x/list", path="src/api/orders.ts", line=12):
    return Want(key, path, line, False)


def test_tokens():
    assert tokens("BffService", "") == ("bff",)
    assert tokens("bff-service", "") == ("bff",)
    assert tokens("API_BFF", "") == ("bff",)
    assert tokens("acme-orders-api", "acme") == ("orders", "api")  # only a leading api is dropped
    assert tokens("api", "") == ("api",)  # a drop never empties the list
    assert tokens("acme", "acme") == ("acme",)
    assert tokens("HTTPServer.v2 core", "") == ("http", "server", "v2", "core")


def test_common_prefix():
    assert common_prefix(["acme-web", "acme-bff", "acme-gw"]) == "acme"
    assert common_prefix(["acme-web", "acme-bff"]) == ""  # fewer than 3 labels
    assert common_prefix(["web", "bff", "gw"]) == ""
    assert common_prefix(["acme-web", "acme-bff", "other"]) == "acme"  # more than half
    assert common_prefix(["acme-web", "other-bff", "third", "fourth"]) == ""  # not more than half


@pytest.mark.parametrize("name", ["bff-service", "BffService", "API_BFF", "bff"])
def test_resolve_finds_one(name):
    assert resolve(name, ["frontend", "gateway", "bff", "svc-a"]) == Resolution("bff", "", ())


def test_resolve_drops_the_common_prefix_on_both_sides():
    assert resolve("orders-service", ["acme-web", "acme-orders", "acme-gw"]) == Resolution("acme-orders", "", ())
    assert resolve("acme-orders", ["acme-web", "acme-orders", "acme-gw"]) == Resolution("acme-orders", "", ())


def test_resolve_none_and_ambiguous():
    assert resolve("ledger", ["bff", "web"]) == Resolution("", "none", ())
    assert resolve("payments", ["payments-api", "payments-web"]).reason == "none"  # tokens differ
    assert resolve("payments", ["payments", "Payments"]) == Resolution("", "ambiguous", ("Payments", "payments"))
    assert resolve("bff", ["bff", "bff"]).reason == "ambiguous"  # one label two members share (Review Focus 1)
    assert resolve("---", ["bff", "web"]) == Resolution("", "none", ())  # no token names nothing


def test_propose_both_kinds_with_ids_and_evidence():
    eps = [("gateway", ep(rewrite="/v1/bff-x"))]
    calls = [("frontend", call())]
    got = propose(eps, calls, ["frontend", "gateway", "bff"], declared=set())
    assert [(p.consumer, p.provider, p.n) for p in got.proposals] == [
        ("frontend", "gateway", proposal_id("frontend", "gateway")), ("gateway", "bff", proposal_id("gateway", "bff"))]
    assert got.proposals[0].evidence == (Evidence("gateway", "gw:prefix:/v1/b-x", "frontend", "src/api/orders.ts", 12),)
    assert got.proposals[1].evidence == (Evidence("name", "bff-service", "gateway", "envoy.yaml", 4),)
    assert proposal_id("gateway", "bff") == hashlib.sha256(b"gateway -> bff").hexdigest()[:6]
    assert (got.more, got.unmatched, got.unmatched_more) == (0, (), 0)


def test_a_declared_pair_and_a_self_pair_are_never_proposed():
    labels = ["frontend", "gateway", "bff"]
    eps = [("gateway", ep(cluster="gateway-service", line=1)), ("gateway", ep(cluster="bff", line=2))]
    calls = [("frontend", call()), ("gateway", call(line=30))]
    got = propose(eps, calls, labels, declared={("gateway", "bff")})
    assert [(p.consumer, p.provider) for p in got.proposals] == [("frontend", "gateway")]  # no gateway->gateway
    assert got.proposals[0].evidence == (Evidence("gateway", "gw:prefix:/v1/b-x", "frontend", "src/api/orders.ts", 12),)


def test_a_one_literal_prefix_gives_no_gateway_evidence():
    got = propose([("gateway", ep(prefix="/v1"))], [("frontend", call("call:GET:/v1/x"))], ["frontend", "gateway"],
                  declared=set())
    assert got.proposals == ()


def test_a_call_a_prefix_does_not_hold_and_a_non_http_want_give_nothing():
    labels = ["frontend", "gateway"]
    assert propose([("gateway", ep(prefix="/v1/b-k"))], [("frontend", call("call:GET:/v1/b-kho"))], labels,
                   declared=set()).proposals == ()
    assert propose([("gateway", ep())], [("frontend", call("msgcall:orders"))], labels, declared=set()).proposals == ()


def test_unmatched_lists_none_and_ambiguous_with_candidates():
    labels = ["payments", "Payments", "gateway"]
    eps = [("gateway", ep(cluster="payments", path="b.yaml", line=9)), ("gateway", ep(cluster="ledger", path="a.yaml", line=3))]
    got = propose(eps, [], labels, declared=set())
    assert got.proposals == ()
    assert got.unmatched == (Unmatched("ledger", "none", (), "gateway", "a.yaml", 3),
                             Unmatched("payments", "ambiguous", ("Payments", "payments"), "gateway", "b.yaml", 9))


def test_evidence_is_sorted_and_capped_and_more_counts_the_rest():
    assert (EVIDENCE_MAX, PROPOSALS_MAX, UNMATCHED_MAX) == (5, 200, 50)
    calls = [("frontend", call(line=n)) for n in range(7, 0, -1)]
    got = propose([("gateway", ep())], calls, ["frontend", "gateway"], declared=set())
    (proposal,) = got.proposals
    assert [e.line for e in proposal.evidence] == [1, 2, 3, 4, 5] and proposal.more == 2


def test_pairs_and_unmatched_are_capped_and_more_counts_the_rest():
    gateways = [f"g{n:03}" for n in range(250)]
    got = propose([(g, ep()) for g in gateways], [], ["bff", *gateways], declared=set())
    assert len(got.proposals) == 200 and got.more == 50
    assert got.proposals[0].consumer == "g000" and got.proposals[-1].consumer == "g199"
    names = propose([("gateway", ep(cluster=f"x{n:02}", line=n + 1)) for n in range(60)], [], ["gateway"], declared=set())
    assert len(names.unmatched) == 50 and names.unmatched_more == 10 and names.proposals == ()
    assert names.unmatched[0].name == "x00"


def test_empty():
    assert EMPTY == Proposals((), 0, (), 0)
    assert propose([], [], [], declared=set()) == EMPTY


def test_propose_reads_no_file_and_no_clock():
    tree = ast.parse(Path(graph_topology.__file__).read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            imported.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imported.add(node.module)
    assert imported <= {"__future__", "hashlib", "re", "collections", "collections.abc", "dataclasses",
                        "agentflow.graph_link", "agentflow.graph_http"}
    called = {n.func.id for n in ast.walk(tree) if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert not called & {"open", "print", "eval", "exec"}
