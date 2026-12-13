"""graph_view: the dashboard's diagram route (`/api/graph`), the run page's trace (`/api/runs/<id>/trace`) and the
`graph` flags of `/api/info`. Parameters are checked before anything is read, and no answer carries a key of another
repository or a path of this machine."""

from __future__ import annotations

import dataclasses
import http.client
import json
import os
import re
import sqlite3
import threading
import urllib.parse
from contextlib import nullcontext
from pathlib import Path

import pytest
import test_graph_build
import test_graph_context
import test_graph_domain_k9e
import test_graph_workspace

from agentflow import (
    dashboard,
    graph_card,
    graph_choices,
    graph_diagram,
    graph_links,
    graph_refresh,
    graph_refresh_run,
    graph_report,
    graph_select,
    graph_store,
    graph_view,
    graph_walk,
    graph_workspace,
    pack,
    repo_context,
)
from agentflow.config import GraphPolicy, load_config
from agentflow.dashboard import make_server, make_workspace_server
from agentflow.graph_impact import indexed_on
from agentflow.graph_model import Node
from agentflow.state import Run
from test_graph_context import RUN, make_run

TOKEN = "k3y-" + "x" * 40

# Fixtures and helpers of the modules this one builds on, reached as attributes so no import is shadowed.
graph_repo = test_graph_context.graph_repo
graph_repo_with_runs = test_graph_context.graph_repo_with_runs
workspace = test_graph_workspace.workspace


def ask(repo, cfg, **query: str | list[str]) -> tuple[int, dict]:
    return graph_view.diagram(repo.path if hasattr(repo, "path") else repo, cfg,
                              {k: v if isinstance(v, list) else [v] for k, v in query.items()})


def serve(server):
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return thread


def fetch(server, path: str) -> tuple[int, dict]:
    conn = http.client.HTTPConnection("127.0.0.1", server.server_address[1], timeout=10)
    try:
        conn.request("GET", path, headers={"X-Agentflow-Token": TOKEN})
        response = conn.getresponse()
        return response.status, json.loads(response.read().decode("utf-8"))
    finally:
        conn.close()


def pin_config(server):
    """Record the stamp of each context's config file, so the dashboard keeps the injected `cfg` (graph on in memory,
    off in the shared fixture file) instead of loading the file on the first request. Returns `server`."""
    for ctx in server.snap.repos.values():
        if ctx.cfg is not None:
            ctx.stamp = repo_context.config_stamp(Path(ctx.cfg.path))
    return server


@pytest.fixture
def served(graph_repo_with_runs):
    server = pin_config(make_server(graph_repo_with_runs.path, graph_repo_with_runs.cfg, "127.0.0.1", 0, TOKEN))
    thread = serve(server)
    yield server
    server.close()
    thread.join(timeout=5)


def graph_off(cfg):
    return dataclasses.replace(cfg, graph=GraphPolicy(enabled=False))


# --- the diagram route ---


def test_graph_route_serves_each_view(graph_repo_with_runs):
    repo = graph_repo_with_runs
    status, module = ask(repo, repo.cfg, view="module", target="pkg/a.py")
    assert status == 200 and module["view"] == "module" and "\nflowchart LR\n" in module["mermaid"]
    assert module["indexed"][0]["commit"] and "nodes" in module and "more" in module
    status, flow = ask(repo, repo.cfg, view="flow", target="pkg/a.py", depth="2", max="10")
    assert status == 200 and flow["view"] == "flow"
    status, trace = ask(repo, repo.cfg, view="trace", target="web")
    assert status == 200 and trace["view"] == "trace"
    assert {n["label"] for n in trace["nodes"] if n["kind"] == "item"} == {"item web", "item core"}
    assert {n["key"] for n in trace["nodes"] if n["kind"] == "item"} == {"item:web", "item:core"}


@pytest.mark.parametrize("query, message", [
    ({"view": "x"}, "view must be one of repos, module, flow, trace, domain, neighbours"),
    ({"view": ["module", "flow"]}, "send exactly one view"),
    ({"view": ""}, "send exactly one view"),
    ({}, "send exactly one view"),
    ({"view": "module", "target": "pkg", "foo": "1"}, "unknown parameter foo"),
    ({"foo": "1"}, "unknown parameter foo"),
    ({"view": "repos", "target": "a"}, "the repos view takes no target"),
    ({"view": "module", "target": ["a", "b"]}, "send exactly one target"),
    ({"view": "module", "target": ""}, "send exactly one target"),
    ({"view": "module", "target": "pkg", "depth": "0"}, "depth must be a whole number from 1 to 3"),
    ({"view": "module", "target": "pkg", "depth": "4"}, "depth must be a whole number from 1 to 3"),
    ({"view": "module", "target": "pkg", "depth": "+1"}, "depth must be a whole number from 1 to 3"),
    ({"view": "module", "target": "pkg", "depth": "١"}, "depth must be a whole number from 1 to 3"),
    ({"view": "flow", "target": "pkg", "depth": "9"}, "depth must be a whole number from 1 to 8"),
    ({"view": "trace", "target": "web", "depth": "1"}, "unknown parameter depth"),
    ({"view": "module", "target": "pkg", "max": "0"}, "max must be a whole number from 1 to 300"),
    ({"view": "module", "target": "pkg", "max": "301"}, "max must be a whole number from 1 to 300"),
    ({"view": "module", "target": "pkg", "max": "1e2"}, "max must be a whole number from 1 to 300"),
    ({"view": "module", "target": "x" * 513}, "target must be 1 to 512 characters"),
    # more digits than int() will read (4300): a 400, never an unhandled ValueError
    ({"view": "module", "target": "pkg", "max": "9" * 5000}, "max must be a whole number from 1 to 300"),
    ({"view": "module", "target": "pkg", "depth": "9" * 5000}, "depth must be a whole number from 1 to 3"),
    ({"view": "module", "target": "pkg", "max": "0" * 5000 + "1"}, "max must be a whole number from 1 to 300"),
    ({"view": "neighbours"}, "send exactly one target"),
    ({"view": "neighbours", "target": ["a", "b"]}, "send exactly one target"),
    ({"view": "neighbours", "target": "x" * 513}, "target must be 1 to 512 characters"),
    ({"view": "neighbours", "target": "a", "depth": "1"}, "unknown parameter depth"),
    ({"view": "neighbours", "target": "a", "direction": "in"}, "unknown parameter direction"),
    ({"view": "neighbours", "target": "a", "max": "0"}, "max must be a whole number from 1 to 300"),
    ({"view": "flow", "target": "a", "cluster": "dir"}, "the flow view takes no cluster"),
    ({"view": "trace", "target": "a", "cluster": "dir"}, "the trace view takes no cluster"),
    ({"view": "trace", "cluster": "links"}, "the trace view takes no cluster"),
    ({"view": "module", "target": "a", "cluster": "x"}, "cluster must be one of dir, links"),
    ({"view": "module", "target": "a", "cluster": ""}, "cluster must be one of dir, links"),
    ({"view": "module", "target": "a", "cluster": ["dir", "dir"]}, "cluster must be one of dir, links"),
    ({"view": "neighbours", "target": "a", "cluster": "x"}, "cluster must be one of dir, links"),
    ({"view": "repos", "cluster": "x"}, "cluster must be one of dir, links"),
    # K9e: the new names, in the order of the spec's §7
    ({"view": "repos", "expand": "a"}, "the repos view takes no expand"),
    ({"view": "flow", "target": "x", "expand": "a"}, "the flow view takes no expand"),
    ({"view": "trace", "target": "x", "expand": "a"}, "the trace view takes no expand"),
    ({"view": "neighbours", "target": "x", "expand": "a"}, "the neighbours view takes no expand"),
    ({"view": "domain", "expand": "a"}, "the domain view takes no expand"),
    ({"view": "module", "why": "1"}, "the module view takes no why"),
    ({"view": "repos", "why": "1"}, "the repos view takes no why"),
    ({"view": "trace", "target": "x", "why": "1"}, "the trace view takes no why"),
    ({"view": "neighbours", "target": "x", "why": "1"}, "the neighbours view takes no why"),
    ({"view": "domain", "depth": "1"}, "unknown parameter depth"),
    ({"view": "domain", "direction": "out"}, "unknown parameter direction"),
    ({"view": "domain", "target": ""}, "send exactly one target"),
    ({"view": "domain", "target": ["a", "b"]}, "send exactly one target"),
    ({"view": "domain", "target": "x" * 513}, "target must be 1 to 512 characters"),
    ({"view": "domain", "max": "0"}, "max must be a whole number from 1 to 300"),
    ({"view": "domain", "cluster": "x"}, "cluster must be one of dir, links"),
    ({"view": "domain", "why": "yes"}, "why must be 1"),
    ({"view": "domain", "why": ["1", "1"]}, "why must be 1"),
    ({"view": "domain", "why": ""}, "why must be 1"),
    ({"view": "flow", "target": "a", "why": "0"}, "why must be 1"),
    ({"view": "module", "expand": ["a/"] * 9}, "expand may be sent at most 8 times"),
    ({"view": "module", "expand": ["../etc"]}, "expand must name a directory the index holds"),
    ({"view": "module", "expand": ["a/", ""]}, "expand must name a directory the index holds"),
    ({"view": "module", "expand": "/a"}, "expand must name a directory the index holds"),
    ({"view": "module", "expand": "a//b"}, "expand must name a directory the index holds"),
    ({"view": "module", "expand": "./a"}, "expand must name a directory the index holds"),
    ({"view": "module", "expand": "x" * 513}, "expand must name a directory the index holds"),
    ({"view": "module", "expand": "\ud800"}, "expand must name a directory the index holds"),
])
def test_graph_route_param_checks(graph_repo_with_runs, query, message):
    repo = graph_repo_with_runs
    assert ask(repo, repo.cfg, **query) == (400, {"error": message})
    assert ask(repo, graph_off(repo.cfg), **query) == (400, {"error": message})  # before graph.enabled is looked at


def a_py_id(repo) -> str:
    return f"{repo.repo_id}:file:pkg/a.py#"


def test_neighbours_refusals_never_echo(graph_repo_with_runs):
    repo = graph_repo_with_runs
    section = repo.read(lambda c: next(n.id for n in graph_store.nodes_at(c, "docs/specs/web.md") if n.kind == "section"))
    for target in ("repo:abc", "link:p:x:k", section, f"run:{RUN}", "pr:7"):
        got = ask(repo, repo.cfg, view="neighbours", target=target)
        assert got == (400, {"error": "unknown node"}), target
        assert target not in json.dumps(got)
    for target in ("nope:file:x#", f"{repo.repo_id}:file:pkg/missing.py#", "../../etc/passwd"):
        got = ask(repo, repo.cfg, view="neighbours", target=target)
        assert got == (404, {"error": "no such node in the index"}), target
        assert target not in json.dumps(got)
    assert ask(repo, graph_off(repo.cfg), view="neighbours", target="repo:abc") == (409, {"error": "graph.enabled is off"})


def test_neighbours_refuses_a_model_trust_node(graph_repo_with_runs):
    repo = graph_repo_with_runs
    answers = repo.read(lambda c: [r[0] for r in c.execute("SELECT id FROM nodes WHERE kind = 'answer'")])
    assert answers  # the fixture's runs asked two questions
    for node_id in answers:
        assert ask(repo, repo.cfg, view="neighbours", target=node_id) == (400, {"error": "unknown node"})


def test_neighbours_answers_hop_one(graph_repo_with_runs):
    repo = graph_repo_with_runs
    status, body = ask(repo, repo.cfg, view="neighbours", target=a_py_id(repo))
    assert status == 200 and body["view"] == "neighbours" and body["direction"] == ""
    assert {n["kind"] for n in body["nodes"]}.isdisjoint({"answer", "pr"})
    current = [n for n in body["nodes"] if n["current"]]
    assert [n["key"] for n in current] == [a_py_id(repo)] and current[0]["layer"] == 0
    assert len(body["nodes"]) >= 2 and all(n["layer"] == 1 for n in body["nodes"] if not n["current"])
    assert "\nflowchart LR\n" in body["mermaid"]
    status, again = ask(repo, repo.cfg, view="neighbours", target=a_py_id(repo), cluster="links")
    assert status == 200 and [n["key"] for n in again["nodes"]] == [n["key"] for n in body["nodes"]]


def test_default_caps(graph_repo_with_runs, monkeypatch):
    repo = graph_repo_with_runs
    seen = []
    real = graph_view.graph_diagram.build

    def spy(sub, max_nodes=60, **kwargs):
        seen.append((sub.view, max_nodes, kwargs.get("cluster")))
        return real(sub, max_nodes, **kwargs)

    monkeypatch.setattr(graph_view.graph_diagram, "build", spy)
    queries = {"module": {"target": "pkg/a.py"}, "neighbours": {"target": a_py_id(repo)}, "flow": {"target": "pkg/a.py"},
               "trace": {"target": "web"}}
    for view, extra in queries.items():
        assert ask(repo, repo.cfg, view=view, **extra)[0] == 200
        assert ask(repo, repo.cfg, view=view, max="7", **extra)[0] == 200
    assert seen == [("module", 150, "dir"), ("module", 7, "dir"), ("neighbours", 150, "dir"), ("neighbours", 7, "dir"),
                    ("flow", 60, "dir"), ("flow", 7, "dir"), ("trace", 60, "dir"), ("trace", 7, "dir")]
    del seen[:]
    ask(repo, repo.cfg, view="module", target="pkg/a.py", cluster="links")
    ask(repo, repo.cfg, view="neighbours", target=a_py_id(repo), cluster="links")
    assert seen == [("module", 150, "links"), ("neighbours", 150, "links")]


def test_as_json_tests_keys_on_every_answer(graph_repo_with_runs):
    repo = graph_repo_with_runs
    for view, target in (("module", "pkg/a.py"), ("trace", "web"), ("neighbours", a_py_id(repo)), ("flow", "pkg/a.py")):
        status, body = ask(repo, repo.cfg, view=view, target=target)
        assert status == 200 and isinstance(body["clusters"], list), view
        assert isinstance(body["tests"], list) and body["tests_total"] == len(body["tests"]), view
        assert all({"degree", "cluster", "seed", "attrs"} <= set(n) for n in body["nodes"]), view
        if view != "flow":
            assert body["tests"] == [] and body["tests_total"] == 0
    status, body = ask(repo, repo.cfg, view="trace", target="web")
    assert all(n["attrs"] == {} for n in body["nodes"])


def test_api_graph_direction(graph_repo_with_runs):
    repo = graph_repo_with_runs
    status, body = ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction="in")
    assert status == 200 and body["direction"] == "in"
    status, body = ask(repo, repo.cfg, view="flow", target="pkg/a.py")
    assert status == 200 and body["direction"] == "out"
    status, body = ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction="out")
    assert status == 200 and body["direction"] == "out"
    status, body = ask(repo, repo.cfg, view="module", target="pkg/a.py")
    assert status == 200 and body["direction"] == ""
    wrong = (400, {"error": "direction must be one of out, in"})
    assert ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction="sideways") == wrong
    assert "sideways" not in json.dumps(ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction="sideways"))
    assert ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction="") == wrong
    assert ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction=["in", "in"]) == wrong
    assert ask(repo, repo.cfg, view="flow", target="pkg/a.py", direction=["in", "out"]) == wrong
    for view in ("module", "trace"):
        assert ask(repo, repo.cfg, view=view, target="pkg/a.py", direction="in") == (
            400, {"error": "unknown parameter direction"})
    assert ask(repo, repo.cfg, view="repos", direction="in") == (400, {"error": "unknown parameter direction"})


def test_graph_route_a_kind_refusal_is_a_400(graph_repo_with_runs):
    repo = graph_repo_with_runs
    assert ask(repo, repo.cfg, view="trace", target="pkg/a.py") == (
        400, {"error": "a file node is not a target of the trace view"})


# --- K9e: domain, expand, why and the optional module target ---

EXPAND_TEXT = "expand must name a directory the index holds"
ORDERS_DOC = "# Orders\n\nThe route is in [the routes](../src/orders.routes.ts).\n"


@pytest.fixture
def domain_repo(graph_repo):
    """The repository of `graph_repo` with the `k9e-prisma` fixture and a doc linking to its route file, built."""
    test_graph_build.need_grammars()
    root = test_graph_domain_k9e.FIXTURES / "k9e-prisma"
    files = {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file()}
    files["docs/orders.md"] = ORDERS_DOC.encode()
    graph_repo.build(commit=graph_repo.commit(files))
    return graph_repo


def keys_of(body: dict) -> list[str]:
    return [n["key"] for n in body["nodes"]]


def test_module_without_a_target_draws_the_whole_repository(graph_repo_with_runs):
    repo = graph_repo_with_runs
    status, body = ask(repo, repo.cfg, view="module")
    assert status == 200 and body["view"] == "module"
    assert any(n["kind"] == "dir" and n["attrs"]["path"] for n in body["nodes"])
    assert ask(repo, graph_off(repo.cfg), view="module") == (409, {"error": "graph.enabled is off"})


def test_module_without_a_target_opens_no_store_when_graph_is_off(graph_repo_with_runs, monkeypatch):
    repo = graph_repo_with_runs
    monkeypatch.setattr(graph_store, "open_read", lambda *a, **k: pytest.fail("a store was opened"))
    assert ask(repo, graph_off(repo.cfg), view="module", expand="pkg") == (409, {"error": "graph.enabled is off"})
    assert ask(repo, repo.cfg, view="module", expand="../x") == (400, {"error": EXPAND_TEXT})
    assert ask(repo, repo.cfg, view="domain", why="yes") == (400, {"error": "why must be 1"})


def test_expand_is_normalised_and_opens_the_directory(graph_repo_with_runs):
    repo = graph_repo_with_runs
    plain = ask(repo, repo.cfg, view="module")[1]
    opened = ask(repo, repo.cfg, view="module", expand="pkg")
    assert opened[0] == 200 and opened == ask(repo, repo.cfg, view="module", expand="pkg/")
    assert opened == ask(repo, repo.cfg, view="module", expand=["pkg/", "pkg"])  # deduplicated
    assert "file:pkg/a.py#" in " ".join(keys_of(opened[1])) and keys_of(opened[1]) != keys_of(plain)


def test_expand_is_sent_in_any_order_and_up_to_eight_times(graph_repo_with_runs):
    repo = graph_repo_with_runs
    both = ask(repo, repo.cfg, view="module", expand=["pkg/", "docs/"])
    assert both[0] == 200 and both == ask(repo, repo.cfg, view="module", expand=["docs/", "pkg/"])
    assert ask(repo, repo.cfg, view="module", expand=["pkg/"] * 8)[0] == 200


def test_expand_needs_a_directory_target_and_a_held_directory(graph_repo_with_runs):
    repo = graph_repo_with_runs
    assert ask(repo, repo.cfg, view="module", target="pkg/a.py", expand="pkg/") == (
        400, {"error": "expand needs a directory target"})
    assert ask(repo, repo.cfg, view="module", expand="nope/") == (400, {"error": EXPAND_TEXT})
    assert ask(repo, repo.cfg, view="module", expand=["pkg/", "nope/"]) == (400, {"error": EXPAND_TEXT})
    assert ask(repo, repo.cfg, view="module", target="pkg", expand="pkg/")[0] == 200
    got = ask(repo, repo.cfg, view="module", expand="nope-dir")
    assert "nope-dir" not in json.dumps(got)


def test_module_missing_target_keeps_its_own_404_before_expand(graph_repo_with_runs):
    repo = graph_repo_with_runs
    status, body = ask(repo, repo.cfg, view="module", target="no/such", expand="pkg/")
    assert status == 404 and body["error"].startswith("no such target")


def test_domain_missing_target_is_the_fixed_404(domain_repo):
    repo = domain_repo
    for text in ("<script>", "nope", "src/orders.routes.ts", "x" * 512, "\ud800", "table:\ud800"):
        got = ask(repo, repo.cfg, view="domain", target=text)
        assert got == (404, {"error": "no such entity in the index"}), text


def test_domain_with_a_target_has_sources_reaches_and_clusters(domain_repo):
    repo = domain_repo
    status, body = ask(repo, repo.cfg, view="domain", target="table:orders")
    assert status == 200 and body["view"] == "domain" and body["direction"] == ""
    assert {n["source"] for n in body["nodes"] if n["kind"] == "table"} == {"schema"}
    assert "reaches" in {e["kind"] for e in body["edges"]}
    assert isinstance(body["clusters"], list) and all(n["why"] == [] for n in body["nodes"])
    assert "\nflowchart LR\n" in body["mermaid"]


def test_domain_without_a_target_draws_every_entity(domain_repo):
    repo = domain_repo
    status, body = ask(repo, repo.cfg, view="domain")
    assert status == 200 and {n["label"] for n in body["nodes"] if n["kind"] == "table"} >= {"orders", "Customer"}
    by_label = {n["label"]: n for n in body["nodes"]}
    assert by_label["orders"]["uses"] == 1 and by_label["Customer"]["uses"] == 0
    assert not [n for n in body["nodes"] if n["kind"] == "more"]
    assert "orders (used in 1 place)" in body["mermaid"]
    assert ask(repo, repo.cfg, view="domain", cluster="links")[0] == 200


def test_domain_why_draws_doc_nodes_but_never_fills_why(domain_repo):
    repo = domain_repo
    status, body = ask(repo, repo.cfg, view="domain", why="1")
    assert status == 200 and all(n["why"] == [] for n in body["nodes"])
    assert not [n for n in ask(repo, repo.cfg, view="domain")[1]["nodes"] if n["kind"] in ("doc", "section")]


def test_domain_ambiguous_target_is_a_200_of_candidates(domain_repo, monkeypatch):
    repo = domain_repo
    monkeypatch.setattr(graph_walk, "resolve", lambda conn, view, text: graph_walk.Ambiguous(("x:1", "x:2")))
    assert ask(repo, repo.cfg, view="domain", target="orders") == (200, {"candidates": ["x:1", "x:2"]})


def test_domain_statuses_come_before_the_store(domain_repo, monkeypatch):
    repo = domain_repo
    assert ask(repo, graph_off(repo.cfg), view="domain", target="table:orders") == (409, {"error": "graph.enabled is off"})
    monkeypatch.setattr(graph_store, "open_read", lambda *a, **k: pytest.fail("a store was opened"))
    assert ask(repo, graph_off(repo.cfg), view="domain") == (409, {"error": "graph.enabled is off"})


def test_domain_over_a_repository_with_no_index(graph_repo):
    assert ask(graph_repo, graph_repo.cfg, view="domain") == (404, {"error": graph_report.NO_INDEX})
    assert ask(graph_repo, graph_repo.cfg, view="module") == (404, {"error": graph_report.NO_INDEX})


def test_default_caps_of_domain_and_module_without_a_target(domain_repo, monkeypatch):
    repo = domain_repo
    seen = []
    real = graph_view.graph_diagram.build

    def spy(sub, max_nodes=60, **kwargs):
        seen.append((sub.view, max_nodes, kwargs.get("cluster")))
        return real(sub, max_nodes, **kwargs)

    monkeypatch.setattr(graph_view.graph_diagram, "build", spy)
    for query in ({"view": "domain"}, {"view": "domain", "max": "7"}, {"view": "module"}, {"view": "domain", "cluster": "links"}):
        assert ask(repo, repo.cfg, **query)[0] == 200
    assert seen == [("domain", 150, "dir"), ("domain", 7, "dir"), ("module", 150, "dir"), ("domain", 150, "links")]


def test_why_on_a_flow_fills_pointers_only_when_sent(domain_repo):
    repo = domain_repo
    plain = ask(repo, repo.cfg, view="flow", target="src/orders.routes.ts")[1]
    sent = ask(repo, repo.cfg, view="flow", target="src/orders.routes.ts", why="1")[1]
    assert plain["nodes"] and all(n["why"] == [] for n in plain["nodes"])
    pointers = [w for n in sent["nodes"] for w in n["why"]]
    assert {"kind": "specifies", "ref": "docs/orders.md:1"} in pointers
    assert [n["key"] for n in sent["nodes"]] == [n["key"] for n in plain["nodes"]]


def test_why_is_passed_to_the_flow_walk_only_for_a_flow(domain_repo, monkeypatch):
    repo = domain_repo
    seen = []
    real = graph_walk.flow

    def spy(*args, **kwargs):
        seen.append(kwargs.get("why"))
        return real(*args, **kwargs)

    monkeypatch.setattr(graph_walk, "flow", spy)
    ask(repo, repo.cfg, view="flow", target="src/orders.routes.ts")
    ask(repo, repo.cfg, view="flow", target="src/orders.routes.ts", why="1")
    assert seen == [False, True]


def test_every_other_answer_keeps_empty_why_and_source(graph_repo_with_runs):
    repo = graph_repo_with_runs
    for view, target in (("module", "pkg/a.py"), ("module", ""), ("trace", "web"), ("neighbours", a_py_id(repo)),
                         ("flow", "pkg/a.py")):
        query = {"view": view, **({"target": target} if target else {})}
        status, body = ask(repo, repo.cfg, **query)
        assert status == 200 and body["nodes"], (view, target)
        assert all(n["source"] == "" and n["why"] == [] for n in body["nodes"]), (view, target)


def test_graph_route_no_index(graph_repo):
    assert ask(graph_repo, graph_repo.cfg, view="module", target="pkg") == (404, {"error": graph_report.NO_INDEX})


def test_graph_route_statuses(graph_repo_with_runs):
    repo = graph_repo_with_runs
    assert ask(repo, graph_off(repo.cfg), view="module", target="pkg") == (409, {"error": "graph.enabled is off"})
    assert ask(repo, None, view="module", target="pkg") == (409, {"error": "graph.enabled is off"})
    assert ask(repo, repo.cfg, view="module", target="nothing/here") == (
        404, {"error": "no such target in the index: nothing/here"})


def test_graph_route_path_like_target_is_a_lookup(graph_repo_with_runs):
    repo = graph_repo_with_runs
    assert ask(repo, repo.cfg, view="module", target="../../etc/passwd") == (
        404, {"error": "no such target in the index: ../../etc/passwd"})
    assert ask(repo, repo.cfg, view="flow", target="/etc/passwd")[0] == 404


def test_graph_route_ambiguous_target_is_a_200_of_candidates(graph_repo_with_runs):
    repo = graph_repo_with_runs
    repo.commit({"pkg/b.py": b"def shared_name():\n    return 1\n", "pkg/c.py": b"def shared_name():\n    return 2\n"})
    repo.build()
    status, body = ask(repo, repo.cfg, view="flow", target="shared_name")
    assert status == 200 and list(body) == ["candidates"]
    assert len(body["candidates"]) == 2 and all(c.endswith("#shared_name") for c in body["candidates"])


def test_graph_route_unreadable_index_is_no_index(graph_repo_with_runs):
    repo = graph_repo_with_runs
    store = graph_store.path_for(pack.state_dir(repo.path))
    store.write_bytes(b"this is not a database")
    assert ask(repo, repo.cfg, view="module", target="pkg") == (404, {"error": graph_report.NO_INDEX})


def test_graph_route_repos_refusals(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    everyone = [workspace.lib, workspace.app, workspace.stray]
    test_graph_workspace.write_user(everyone, graph=False)
    assert ask(workspace.app, cfg, view="repos") == (409, {"error": "cross-repository links are off (workspace.graph)"})
    test_graph_workspace.write_user(everyone, graph=True)
    assert not (graph_view.info(workspace.app, cfg)["repos"])  # no links file yet
    assert ask(workspace.app, cfg, view="repos") == (409, {"error": "no links yet: run `agentflow graph build --all`"})
    test_graph_workspace.relink()
    status, body = ask(workspace.app, cfg, view="repos")
    assert status == 200 and body["view"] == "repos" and {"lib", "app", "stray"} <= {
        n["label"].removeprefix("repo ") for n in body["nodes"]}
    assert all(n["key"] == "" for n in body["nodes"])  # a repo node is no store key
    assert ask(workspace.app, graph_off(cfg), view="repos")[0] == 409  # graph.enabled is off, whatever the links say


def test_view_flow_passes_the_opener(graph_repo_with_runs, monkeypatch):
    from test_graph_cli import RecordedSiblings

    repo = graph_repo_with_runs
    seen = RecordedSiblings(monkeypatch)
    assert ask(repo, repo.cfg, view="flow", target="pkg/a.py")[0] == 200
    assert len(seen.entered) == 1 and seen.exited == 1 and seen.passed == [seen.opener]
    assert ask(repo, repo.cfg, view="module", target="pkg/a.py")[0] == 200  # only the flow view walks siblings
    assert len(seen.entered) == 1 and seen.passed == [seen.opener]


def test_graph_route_json_never_sends_sibling_keys(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.set_up_http(workspace, "declared")
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    status, body = ask(workspace.app, cfg, view="flow", target="app/client.py")
    assert status == 200
    # K9d: outside a run the walk follows the declared call into lib, so lib's own nodes are drawn, not a link node
    sibling = [n for n in body["nodes"] if n["repo"]]
    assert {n["kind"] for n in sibling} == {"route", "symbol"} and {n["repo"] for n in sibling} == {"lib"}
    assert not any(n["kind"] == "link" for n in body["nodes"])
    assert all(n["key"] == "" for n in sibling)  # a sibling's node is no store key of this repository
    assert not any(isinstance(v, str) and v.startswith(("repo:", "link:")) for n in body["nodes"] for v in n.values())
    assert str(workspace.lib) not in json.dumps(body) and workspace.lib_id not in json.dumps(body)


def repos_body(workspace, monkeypatch) -> tuple[int, dict]:
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    return ask(workspace.app, cfg, view="repos")


def raw_counts(repo) -> tuple[int, int, str]:
    """`(files, routes, language)` of a repository's store, counted with plain SQL here, not by the engine."""
    raw = sqlite3.connect(f"file:{test_graph_workspace.store_of(repo)}?mode=ro", uri=True)
    try:
        langs = dict(raw.execute("SELECT lang, COUNT(*) FROM files WHERE state IN ('indexed', 'unparsed') GROUP BY lang"))
        routes = raw.execute("SELECT COUNT(*) FROM nodes WHERE kind = 'route' AND trust != 'model'").fetchone()[0]
    finally:
        raw.close()
    known = {lang: n for lang, n in langs.items() if lang in graph_select.LANGUAGES}
    source = {lang: n for lang, n in known.items() if lang not in ("markdown", "manifest")}
    best = sorted(source.items(), key=lambda item: (-item[1], item[0]))
    return sum(known.values()), routes, best[0][0] if best else ""


def test_repo_attrs_are_flat_and_use_the_member_id(workspace, monkeypatch):
    test_graph_workspace.relink()
    status, body = repos_body(workspace, monkeypatch)
    assert status == 200
    repo_nodes = [n for n in body["nodes"] if n["kind"] == "repo"]
    assert {n["attrs"]["id"] for n in repo_nodes} >= {workspace.lib_id, workspace.app_id}
    for n in repo_nodes:
        assert list(n["attrs"]) == list(graph_diagram.REPO_ATTRS)
        assert not n["attrs"]["id"].startswith("repo:")
        assert all(type(v) in (int, bool, str) and (type(v) is not str or len(v) <= 80) for v in n["attrs"].values())
        assert n["key"] == ""
    lib = next(n["attrs"] for n in repo_nodes if n["attrs"]["id"] == workspace.lib_id)
    files, routes, language = raw_counts(workspace.lib)
    assert files > 0 and routes > 0
    assert (lib["files"], lib["routes"], lib["language"]) == (files, routes, language)
    assert re.fullmatch(r"[0-9a-f]{8}", lib["commit"]) and re.fullmatch(r"\d{4}-\d\d-\d\d", lib["indexed_on"])
    assert lib["has_pack"] is True
    assert lib["role"] in graph_choices.ROLES + ("",)
    assert sum(lib[f"links_{g}"] for g in graph_links.GRAINS) <= sum(  # distinct units, so never more than the rows
        1 for r in test_graph_workspace.links().rows if workspace.lib_id in (r.consumer, r.provider)
        and r.consumer != r.provider)


def _hand_attrs(rows, **aggs):
    """`graph_view._repo_attrs` for repositories `lib` and `app` with hand-made rows and aggregates (a keyword per id)."""
    from agentflow.graph_workspace import Member

    def repo(rid):
        return graph_links.RepoRow(rid, rid, "a" * 40, "2026-12-05T00:00:00Z", "d")

    links = graph_links.LinkSet({"lib": repo("lib"), "app": repo("app")}, {}, tuple(rows))
    members = [Member(rid, rid, Path("/x/" + rid), True, True, "interface", True, True) for rid in ("lib", "app")]
    full = {rid: dataclasses.replace(graph_choices.EMPTY, readable=True, **aggs.get(rid, {})) for rid in ("lib", "app")}
    return graph_view._repo_attrs(links, members, full)


def _row(grain, key, path="a.py", confidence="exact"):
    from agentflow.graph_link import Row

    return Row("lib", "lib/" + path, "lib/pyproject.toml", key, grain, "app", "app/" + path, 3, confidence)


def test_a_repository_with_routes_is_service():
    attrs = _hand_attrs([], lib=dict(files=3, routes=3, server_routes=3, langs=(("python", 3),)))
    assert attrs["repo:lib"]["role"] == "service"


def test_a_repository_with_only_screens_is_web():
    attrs = _hand_attrs([], app=dict(files=4, routes=4, screen_routes=4, langs=(("typescript", 4),)))
    assert attrs["repo:app"]["role"] == "web"


def test_a_repository_others_import_is_library():
    rows = [_row("module", "py:toylib.a")]
    attrs = _hand_attrs(rows, lib=dict(files=2, langs=(("python", 2),)), app=dict(files=2, langs=(("python", 2),)))
    assert attrs["repo:lib"]["role"] == "library"
    assert attrs["repo:app"]["role"] == ""  # it consumes, nothing consumes it


def test_a_repository_of_only_manifests_is_deploy():
    attrs = _hand_attrs([], lib=dict(files=2, manifests=2, langs=(("manifest", 2),)))
    assert attrs["repo:lib"]["role"] == "deploy"


def test_an_http_row_does_not_make_a_provider_imported():
    rows = [_row("http", "http:GET:/x")]
    attrs = _hand_attrs(rows, lib=dict(files=2, langs=(("python", 2),)), app=dict(files=2, langs=(("python", 2),)))
    assert attrs["repo:lib"]["role"] == ""


def test_links_per_grain_are_distinct_counts():
    rows = [_row("module", f"py:toylib.m{i}", path=f"m{i % 2}.py") for i in range(6)]
    rows += [_row("http", "http:GET:/x", path=f"h{i}.py") for i in range(3)]
    attrs = _hand_attrs(rows)
    assert attrs["repo:app"]["links_module"] == 2 and attrs["repo:lib"]["links_module"] == 2
    assert attrs["repo:lib"]["links_http"] == 1 and attrs["repo:app"]["links_http"] == 1


def test_a_share_none_sibling_is_never_opened(workspace, monkeypatch):
    stray_store = test_graph_workspace.store_of(workspace.stray)
    (workspace.stray / ".agentflow").mkdir()
    (workspace.stray / ".agentflow" / "config.yaml").write_text(
        test_graph_workspace.pack_text({"share": "none"}), encoding="utf-8")  # the share gate reads the file itself
    test_graph_workspace.relink()
    opened: list[str] = []
    real = graph_store.open_read

    def spy(path, **kwargs):
        opened.append(os.path.realpath(path))
        return real(path, **kwargs)

    monkeypatch.setattr(graph_store, "open_read", spy)
    status, body = repos_body(workspace, monkeypatch)
    assert status == 200
    assert os.path.realpath(stray_store) not in opened and opened  # the others were read
    assert workspace.stray_id not in {n["attrs"]["id"] for n in body["nodes"] if n["kind"] == "repo"}


def test_a_corrupt_or_slow_sibling_gives_zeros(workspace, monkeypatch):
    test_graph_workspace.relink()
    test_graph_workspace.store_of(workspace.lib).write_bytes(b"not sqlite" * 100)
    status, body = repos_body(workspace, monkeypatch)
    assert status == 200
    lib = next(n["attrs"] for n in body["nodes"] if n["kind"] == "repo" and n["attrs"]["id"] == workspace.lib_id)
    assert (lib["files"], lib["language"], lib["commit"], lib["role"]) == (0, "", "", "")
    monkeypatch.setattr(graph_view, "AGGREGATE_S", 0)
    status, body = repos_body(workspace, monkeypatch)
    assert status == 200
    siblings = [n["attrs"] for n in body["nodes"] if n["kind"] == "repo" and n["attrs"]["id"] != workspace.app_id]
    assert siblings and all((a["files"], a["routes"], a["language"], a["commit"]) == (0, 0, "", "") for a in siblings)


def test_graph_routes_by_repository(graph_repo_with_runs, sparse_repo):
    a = repo_context.single_context(graph_repo_with_runs.path.resolve(), graph_repo_with_runs.cfg)
    b_cfg = load_config(pack.pack_config(sparse_repo))
    b = repo_context.single_context(sparse_repo.resolve(), b_cfg)
    a = dataclasses.replace(a, runs=repo_context.runs_dir(a))
    b = dataclasses.replace(b, runs=repo_context.runs_dir(b))
    server = pin_config(make_workspace_server([a, b], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN, prefer=a.id))
    thread = serve(server)
    try:
        query = "?view=module&target=pkg/a.py"
        assert fetch(server, "/api/graph" + query)[0] == 200  # the default repository
        assert fetch(server, f"/api/repos/{a.id}/graph{query}")[0] == 200
        assert fetch(server, f"/api/repos/{b.id}/graph{query}") == (409, {"error": "graph.enabled is off"})
        assert fetch(server, "/api/repos/nope/graph" + query)[0] == 404
    finally:
        server.close()
        thread.join(timeout=5)


def test_graph_route_over_http(served):
    status, body = fetch(served, "/api/graph?view=trace&target=web")
    assert status == 200 and body["view"] == "trace" and body["mermaid"]
    assert fetch(served, "/api/graph?view=trace&target=web&depth=1") == (400, {"error": "unknown parameter depth"})
    assert fetch(served, "/api/graph?view=")[1] == {"error": "send exactly one view"}  # a blank value still counts


# --- /api/info ---


def test_info_graph_flags(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    cfg = load_config(pack.pack_config(workspace.lib))
    on, off = dataclasses.replace(cfg, graph=GraphPolicy(enabled=True)), graph_off(cfg)
    everyone = [workspace.lib, workspace.app, workspace.stray]
    test_graph_workspace.write_user(everyone, graph=True)
    test_graph_workspace.relink()
    assert graph_view.info(workspace.lib, on) == {"enabled": True, "repos": True, "freshness": None}
    assert graph_view.info(workspace.lib, off) == {"enabled": False, "repos": True, "freshness": None}
    assert graph_view.info(workspace.lib, None) == {"enabled": False, "repos": True, "freshness": None}
    test_graph_workspace.write_user(everyone, graph=False)
    assert graph_view.info(workspace.lib, on) == {"enabled": True, "repos": False, "freshness": None}
    assert graph_view.info(workspace.lib, off) == {"enabled": False, "repos": False, "freshness": None}
    test_graph_workspace.write_user(everyone, graph=True)
    test_graph_workspace.graph_links.links_path().unlink()  # on, but no links file yet
    assert graph_view.info(workspace.lib, on) == {"enabled": True, "repos": False, "freshness": None}


def test_info_route_carries_the_graph_flags(served):
    status, body = fetch(served, "/api/info")
    assert status == 200 and body["graph"] == {"enabled": True, "repos": False, "freshness": None}
    assert {"name", "version", "board_refresh_s", "done_shown", "inbox_legacy"} <= set(body)  # the old keys stay


def write_refresh(rows: list[graph_refresh.RepoStatus], *, running: bool = False) -> None:
    status = graph_refresh.Status(running=running, started_at=50.0, finished_at=None if running else 100.0, repos=tuple(rows))
    path = graph_refresh_run.graph_dir() / graph_refresh_run.STATUS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(graph_refresh.status_json(status)), encoding="utf-8")


def row(label: str, state: str = "current", *, behind: int | None = 0, dropped: int = 0) -> graph_refresh.RepoStatus:
    return graph_refresh.RepoStatus(id=label, label=label, commit="ab" * 20, built_at=1_700_000_000.0, behind=behind,
                                    state=state, dropped=dropped, note="a note")


def test_info_has_freshness(graph_repo):
    assert graph_view.info(graph_repo.path, graph_repo.cfg)["freshness"] is None  # no status file yet
    write_refresh([row("lib"), row("app", "moved", behind=3, dropped=4), row("web", "failed", behind=None, dropped=2)],
                  running=True)
    got = graph_view.info(graph_repo.path, graph_repo.cfg)["freshness"]
    assert got == {"running": True, "current": 1, "total": 3, "dropped": 6, "repos": [
        {"label": "app", "commit": "ab" * 6, "indexed_on": "2023-11-14", "behind": 3, "state": "moved"},
        {"label": "web", "commit": "ab" * 6, "indexed_on": "2023-11-14", "behind": None, "state": "failed"}]}


def test_freshness_lists_at_most_twenty_rows_and_ignores_a_bad_file(graph_repo):
    write_refresh([row(f"r{i:02}", "moved", behind=1) for i in range(25)])
    got = graph_view.freshness()
    assert got["total"] == 25 and got["current"] == 0 and len(got["repos"]) == 20
    path = graph_refresh_run.graph_dir() / graph_refresh_run.STATUS
    for payload in (b"not json", b"[" * 300_000, b"{}"):
        path.write_bytes(payload)
        assert graph_view.freshness() is None


# --- the run page's trace ---


def run_of(repo, run_id: str = RUN) -> Run:
    return Run.load(repo.path, run_id)


def test_run_trace_finished_indexed_run(graph_repo_with_runs):
    repo = graph_repo_with_runs
    status, body = graph_view.run_trace(run_of(repo), repo.path, repo.cfg)
    assert status == 200 and "candidates" not in body and body["note"] == ""
    assert body["view"] == "trace" and body["indexed"]
    by_key = {n["key"]: n for n in body["nodes"] if n["key"]}
    assert "item:web" in by_key
    current = {n["label"] for n in body["nodes"] if n["current"]}
    assert f"run {RUN}" in current and "PR _7" in current
    assert not by_key["item:web"]["current"]
    other = [n for n in body["nodes"] if n["kind"] == "run" and not n["current"]]
    assert [n["label"] for n in other] == ["run 20261129-0901-other"]


def test_run_trace_live_run_note(graph_repo_with_runs):
    repo = graph_repo_with_runs
    live = make_run(repo, "20261202-1200-web", "running")
    status, body = graph_view.run_trace(live, repo.path, repo.cfg)
    assert status == 200 and body["note"] == (
        "This run joins the index after it ends and the next `agentflow graph build`.")
    assert {n["key"] for n in body["nodes"] if n["key"]} >= {"item:web"}
    assert max(n["layer"] for n in body["nodes"]) <= 4  # no run layers: runs=False
    assert not any(n["kind"] in ("run", "pr") for n in body["nodes"])
    assert not any(n["current"] for n in body["nodes"])


@pytest.mark.parametrize("module", ["../x", None])
def test_run_trace_odd_module_is_no_item(graph_repo_with_runs, module):
    repo = graph_repo_with_runs
    live = make_run(repo, "20261202-1201-odd", "running")
    live.state["params"] = {} if module is None else {"module": module}
    built = indexed_on(graph_store_meta(repo)["built_at"])
    status, body = graph_view.run_trace(live, repo.path, repo.cfg)
    assert status == 200 and body["note"] == f"This run's item is not in the index (built {built})."
    assert body["nodes"] == [] and body["groups"] == [] and body["edges"] == []
    assert body["mermaid"] == "" and body["more"] == 0
    assert body["clusters"] == [] and body["tests"] == [] and body["tests_total"] == 0  # the additive keys, too


def graph_store_meta(repo) -> dict:
    return repo.read(graph_store.meta)


def test_run_trace_no_item_indexed_run(graph_repo):
    repo = graph_repo
    repo.commit({"pkg/b.py": b"x = 1\n"})
    make_run(repo, "20261202-1202-odd", "done", module="../x")
    repo.build()
    status, body = graph_view.run_trace(Run.load(repo.path, "20261202-1202-odd"), repo.path, repo.cfg)
    assert status == 200 and body["note"] == ""
    assert [n["key"] for n in body["nodes"] if n["kind"] == "run"] == [""]  # a run node is no clickable key
    assert [n["label"] for n in body["nodes"] if n["current"]] == ["run 20261202-1202-odd"]


def test_run_trace_refuses_params(served, graph_repo_with_runs):
    assert fetch(served, f"/api/runs/{RUN}/trace?x=1") == (400, {"error": "unknown parameter x"})
    status, body = fetch(served, f"/api/runs/{RUN}/trace")
    assert status == 200 and body["note"] == "" and "indexed" in body
    assert fetch(served, "/api/runs/nope/trace")[0] == 404


def test_run_trace_graph_off(graph_repo_with_runs):
    repo = graph_repo_with_runs
    assert graph_view.run_trace(run_of(repo), repo.path, graph_off(repo.cfg)) == (409, {"error": "graph.enabled is off"})
    assert graph_view.run_trace(run_of(repo), repo.path, None) == (409, {"error": "graph.enabled is off"})


def test_run_trace_no_index(graph_repo):
    live = make_run(graph_repo, "20261202-1203-web", "running")
    assert graph_view.run_trace(live, graph_repo.path, graph_repo.cfg) == (404, {"error": graph_report.NO_INDEX})


def test_dashboard_names_the_trace_route():
    assert dashboard.ARTIFACT_ROUTE.match("/api/runs/20261129-0900-web/trace")


def test_link_attrs_are_the_first_rows_checked_values(workspace, monkeypatch):
    from agentflow.graph_diagram import LINK_ATTRS

    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.set_up_http(workspace, "declared")
    # K9d crosses a declared pair into the provider's store; a store that cannot be opened leaves a terminal link node
    monkeypatch.setattr(graph_view.graph_workspace, "siblings", lambda here: nullcontext(lambda member: None))
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    status, body = ask(workspace.app, cfg, view="flow", target="app/client.py")
    assert status == 200
    links = [n for n in body["nodes"] if n["kind"] == "link"]
    assert links
    for link in links:
        attrs = link["attrs"]
        assert list(attrs) == list(LINK_ATTRS)
        assert attrs["provider"] == "lib" and attrs["provider"] != workspace.lib_id
        assert attrs["rows"] >= 1 and type(attrs["line"]) is int and attrs["line"] >= 1
        assert attrs["grain"] == "http" and attrs["consumer_path"] == "app/client.py"
        assert attrs["key"].startswith("http:") and attrs["confidence"] in ("exact", "heuristic")
    assert str(workspace.lib) not in json.dumps(body) and workspace.lib_id not in json.dumps(body)
    assert all(n["attrs"] == {} for n in body["nodes"] if n["kind"] != "link")


def test_flow_crossing_into_a_sibling_has_no_key_and_no_attrs(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.set_up_http(workspace, "declared")
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    status, body = ask(workspace.app, cfg, view="flow", target="app/client.py")
    assert status == 200
    theirs = [n for n in body["nodes"] if n["repo"]]
    assert theirs  # the declared pair is crossed (K9d), not stopped at a link node
    assert all(n["key"] == "" and n["attrs"] == {} for n in theirs)
    assert str(workspace.lib) not in json.dumps(body) and workspace.lib_id not in json.dumps(body)


def test_repos_default_cap_is_150(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.write_user([workspace.lib, workspace.app, workspace.stray], graph=True)
    test_graph_workspace.relink()
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    seen = []
    real = graph_view.graph_diagram.build
    monkeypatch.setattr(graph_view.graph_diagram, "build",
                        lambda sub, max_nodes=60, **kw: seen.append((max_nodes, kw.get("cluster"))) or real(sub, max_nodes, **kw))
    assert ask(workspace.app, cfg, view="repos")[0] == 200
    assert ask(workspace.app, cfg, view="repos", max="9", cluster="links")[0] == 200
    assert seen == [(150, "dir"), (9, "links")]


# --- /api/graph/node and /api/graph/card ---

MARKER = "MARKER-never-sent"
ROUTE_ID = "r:route:orders/api.py#http:POST:/orders"
HANDLER_ID = "r:symbol:orders/api.py#create_order"


def add_graph(repo, nodes, edges=()):
    """Add hand-made `nodes` (by path) and raw `edges` rows (src, dst, kind, confidence, origin) to the repo's store."""
    path = graph_store.path_for(pack.state_dir(repo.path))
    conn, temp = graph_store.begin(path)
    for at in sorted({n.path for n in nodes}):
        graph_store.replace_graph(conn, at, [n for n in nodes if n.path == at], [])
    conn.executemany("INSERT OR REPLACE INTO edges (src, dst, kind, confidence, origin) VALUES (?, ?, ?, ?, ?)", list(edges))
    graph_store.publish(conn, temp, path)


def node_query(repo, **query: str | list[str]) -> tuple[int, dict]:
    return graph_view.node(repo.path, repo.cfg, {k: v if isinstance(v, list) else [v] for k, v in query.items()})


def ordered_route(repo, *, text: str = "") -> dict:
    """The route `POST /orders` handled by a symbol, with 3 incoming calls (one heuristic)."""
    handler = Node(HANDLER_ID, "symbol", "create_order", "orders/api.py", 52, 60, "code", "def create_order(request)", text)
    route = Node(ROUTE_ID, "route", "http:POST:/orders", "orders/api.py", 40, 40, "code", "", "")
    callers = [Node(f"r:symbol:web/c.py#c{i}", "symbol", f"c{i}", "web/c.py", i + 1, i + 1, "code", "", "") for i in range(3)]
    edges = [(ROUTE_ID, HANDLER_ID, "handled_by", "exact", "orders/api.py")]
    edges += [(c.id, ROUTE_ID, "calls", "heuristic" if i == 2 else "exact", "web/c.py") for i, c in enumerate(callers)]
    add_graph(repo, [route, handler, *callers], edges)
    return {"route": route, "handler": handler}


def test_node_route_refusals_in_order(graph_repo_with_runs):
    r = graph_repo_with_runs
    section = r.read(lambda c: next(n.id for n in graph_store.nodes_at(c, "docs/specs/web.md") if n.kind == "section"))
    assert node_query(r, x="1", id="a") == (400, {"error": "unknown parameter x"})
    assert node_query(r) == (400, {"error": "send exactly one id"})
    assert node_query(r, id=["a", "b"]) == (400, {"error": "send exactly one id"})
    assert node_query(r, id="") == (400, {"error": "send exactly one id"})
    assert node_query(r, id="x" * 513) == (400, {"error": "id must be 1 to 512 characters"})
    assert graph_view.node(r.path, graph_off(r.cfg), {"id": ["a"]}) == (409, {"error": "graph.enabled is off"})
    assert graph_view.node(r.path, None, {"id": ["a"]}) == (409, {"error": "graph.enabled is off"})
    for target in ("repo:x", "link:p:x:k", section):
        got = node_query(r, id=target)
        assert got == (400, {"error": "unknown node"}) and target not in json.dumps(got)
    for target in ("nope:file:x#", "../../etc/passwd"):
        got = node_query(r, id=target)
        assert got == (404, {"error": "no such node in the index"}) and target not in json.dumps(got)


def test_node_route_without_an_index(graph_repo):
    assert node_query(graph_repo, id="a") == (404, {"error": graph_report.NO_INDEX})


def test_node_route_refuses_a_model_trust_node(graph_repo_with_runs):
    r = graph_repo_with_runs
    answers = r.read(lambda c: [row[0] for row in c.execute("SELECT id FROM nodes WHERE kind = 'answer'")])
    assert answers
    for node_id in answers:
        assert node_query(r, id=node_id) == (400, {"error": "unknown node"})


def test_node_route_body_for_a_route_and_a_symbol(graph_repo_with_runs):
    r = graph_repo_with_runs
    ordered_route(r)
    status, body = node_query(r, id=ROUTE_ID)
    assert status == 200
    assert list(body) == ["id", "kind", "label", "path", "line", "key", "signature", "repo", "indexed", "degree",
                          "confidence", "route", "relations"]
    assert body["relations"] is None
    assert body["id"] == ROUTE_ID and body["kind"] == "route" and body["path"] == "orders/api.py" and body["line"] == 40
    assert body["route"] == {"method": "POST", "template": "/orders"} and body["key"] == "http:POST:/orders"
    assert body["degree"] == {"in": {"calls": 3}, "out": {"handled_by": 1}}
    assert body["confidence"] == {"exact": 3, "heuristic": 1}
    assert body["repo"] == "" and body["indexed"]["repo"] == "" and body["signature"] == ""
    assert set(body["indexed"]) == {"repo", "commit", "indexed_on"}
    status, sym = node_query(r, id=HANDLER_ID)
    assert status == 200 and sym["kind"] == "symbol" and sym["route"] is None and sym["key"] == ""
    assert sym["signature"] == "def create_order(request)" and sym["line"] == 52
    assert sym["degree"] == {"in": {"handled_by": 1}, "out": {}} and sym["confidence"] == {"exact": 1, "heuristic": 0}


def test_node_route_key_only_for_a_route_or_package_and_only_if_safe(graph_repo_with_runs):
    r = graph_repo_with_runs
    odd = Node("r:route:o.py#http:GET:/a b", "route", "http:GET:/a b", "o.py", 1, 1, "code", "", "")
    pkg = Node("r:package:p.toml#pkg:pypi/x", "package", "pkg:pypi/x", "p.toml", 1, 1, "code", "", "")
    named = Node("r:symbol:o.py#thing", "symbol", "thing", "o.py", 0, 0, "code", "sig " + "x" * 200, "")
    add_graph(r, [odd, pkg, named])
    assert node_query(r, id=odd.id)[1]["key"] == "" and node_query(r, id=odd.id)[1]["route"] is None
    assert node_query(r, id=pkg.id)[1]["key"] == "pkg:pypi/x" and node_query(r, id=pkg.id)[1]["route"] is None
    body = node_query(r, id=named.id)[1]
    assert body["key"] == "" and body["line"] == 0 and len(body["signature"]) <= 80


def test_node_route_sends_no_text_and_opens_one_store(graph_repo_with_runs, monkeypatch):
    r = graph_repo_with_runs
    ordered_route(r, text=MARKER)
    opened = []
    real = graph_store.open_read
    monkeypatch.setattr(graph_store, "open_read", lambda *a, **kw: opened.append(a[0]) or real(*a, **kw))
    for node_id in (ROUTE_ID, HANDLER_ID):
        status, body = node_query(r, id=node_id)
        assert status == 200 and MARKER not in json.dumps(body)
    assert len(opened) == 2 and set(opened) == {graph_store.path_for(pack.state_dir(r.path))}


def test_node_degree_is_capped(graph_repo_with_runs):
    r = graph_repo_with_runs
    target = Node("r:symbol:big.py#hub", "symbol", "hub", "big.py", 1, 1, "code", "", "")
    cap = graph_view.DEGREE_COUNT_MAX
    edges = [(f"x{i}", target.id, "references", "exact" if i % 2 else "heuristic", "big.py") for i in range(cap + 1)]
    edges.append((target.id, "x0", "unknown_kind", "exact", "big.py"))
    edges.append((target.id, "x1", "references", "guess", "big.py"))
    add_graph(r, [target], edges)
    body = node_query(r, id=target.id)[1]
    assert body["degree"] == {"in": {"references": cap}, "out": {"references": 1}}
    assert body["confidence"] == {"exact": cap // 2, "heuristic": cap // 2 + 1}  # the unknown kind and confidence add nothing


TABLE_PATH = "db/schema.sql"
TABLE_ID = "r:table:db/schema.sql#table:orders"


def table_node(path: str = TABLE_PATH, name: str = "orders") -> Node:
    return Node(f"r:table:{path}#table:{name}", "table", f"table:{name}", path, 1, 1, "code", "", MARKER)


def has_targets(count: int, *, prefix: str = "s") -> list[Node]:
    return [Node(f"r:symbol:m/e.py#{prefix}{i:02d}", "symbol", f"{prefix}{i:02d}", "m/e.py", i + 1, i + 1, "code", "", "")
            for i in range(count)]


def test_relations_are_capped_and_hold_no_text(graph_repo_with_runs):
    r = graph_repo_with_runs
    table, targets = table_node(), has_targets(25)
    add_graph(r, [table, *targets], [(table.id, t.id, "has", "exact", TABLE_PATH) for t in targets])
    status, body = node_query(r, id=table.id)
    assert status == 200 and MARKER not in json.dumps(body)
    rel = body["relations"]
    assert rel["in"] == {} and list(rel["out"]) == ["has"]
    assert [row["label"] for row in rel["out"]["has"]["rows"]] == [f"symbol s{i:02d}" for i in range(20)]
    assert rel["out"]["has"]["more"] == 5
    assert rel["out"]["has"]["rows"][0] == {"id": targets[0].id, "kind": "symbol", "label": "symbol s00"}
    assert body["key"] == "table:orders" and body["signature"] == "" and body["kind"] == "table"


def test_relations_count_the_rows_the_read_cap_left_unread(graph_repo_with_runs, monkeypatch):
    r = graph_repo_with_runs
    table, targets = table_node(), has_targets(5)
    add_graph(r, [table, *targets], [(table.id, t.id, "has", "exact", TABLE_PATH) for t in targets])
    monkeypatch.setattr(graph_store, "NEIGHBOURS_MAX", 3)
    rel = node_query(r, id=table.id)[1]["relations"]
    assert len(rel["out"]["has"]["rows"]) == 3 and rel["out"]["has"]["more"] == 2


def test_relations_hold_both_sides_by_kind_and_a_far_end_that_is_not_clickable(graph_repo_with_runs):
    r = graph_repo_with_runs
    table = table_node()
    other = table_node("db/o.sql", "owners")
    user = Node("r:symbol:m/u.py#User", "symbol", "User", "m/u.py", 1, 1, "code", "", "")
    section = Node("r:section:docs/a.md#intro", "section", "Intro", "docs/a.md", 1, 1, "code", "", "")
    edges = [(table.id, other.id, "has", "heuristic", TABLE_PATH), (user.id, table.id, "stores", "exact", "m/u.py"),
             (table.id, section.id, "mentions", "exact", TABLE_PATH)]
    add_graph(r, [table, other, user, section], edges)
    rel = node_query(r, id=table.id)[1]["relations"]
    assert rel["out"]["has"] == {"rows": [{"id": other.id, "kind": "table", "label": "table db/o.sql"}], "more": 0}
    assert rel["in"] == {"stores": {"rows": [{"id": user.id, "kind": "symbol", "label": "symbol User"}], "more": 0}}
    assert [(row["kind"], row["id"]) for row in rel["out"]["mentions"]["rows"]] == [("section", "")]


def test_relations_drop_model_trust_and_pr_far_ends(graph_repo_with_runs):
    r = graph_repo_with_runs
    table = table_node()
    kept = Node("r:symbol:m/e.py#kept", "symbol", "kept", "m/e.py", 1, 1, "code", "", "")
    model = Node("r:symbol:m/e.py#guess", "symbol", "guess", "m/e.py", 2, 2, "model", "", "")
    pr = Node("r:pr:/runs/x#7", "pr", "7", "/runs/x", 1, 1, "code", "", "")
    add_graph(r, [table, kept, model, pr], [(table.id, n.id, "has", "exact", TABLE_PATH) for n in (kept, model, pr)])
    rel = node_query(r, id=table.id)[1]["relations"]
    assert rel["out"]["has"] == {"rows": [{"id": kept.id, "kind": "symbol", "label": "symbol kept"}], "more": 0}


def test_relations_null_for_a_plain_file_and_state_key_empty(graph_repo_with_runs):
    r = graph_repo_with_runs
    file_id = r.read(lambda c: next(row[0] for row in c.execute("SELECT id FROM nodes WHERE kind = 'file' LIMIT 1")))
    assert node_query(r, id=file_id)[1]["relations"] is None
    cart = Node("r:state:web/cart.ts#cart", "state", "cart", "web/cart.ts", 1, 1, "code", "", "")
    twin = Node("r:symbol:web/cart.ts#cart", "symbol", "cart", "web/cart.ts", 1, 3, "code", "", "")
    add_graph(r, [cart, twin], [(cart.id, twin.id, "has", "exact", "web/cart.ts")])
    body = node_query(r, id=cart.id)[1]
    assert body["key"] == "" and body["signature"] == "" and isinstance(body["relations"], dict)
    assert body["relations"]["out"]["has"]["rows"][0]["id"] == twin.id


def test_relations_for_a_symbol_only_when_it_is_an_entity(graph_repo_with_runs):
    r = graph_repo_with_runs
    ordered_route(r)
    assert node_query(r, id=HANDLER_ID)[1]["relations"] is None  # a handler is no entity
    entity = Node("r:symbol:m/o.py#Order", "symbol", "Order", "m/o.py", 1, 1, "code", "", "")
    add_graph(r, [entity], [(HANDLER_ID, entity.id, "stores", "exact", "orders/api.py")])
    rel = node_query(r, id=entity.id)[1]["relations"]
    assert rel == {"out": {}, "in": {"stores": {"rows": [{"id": HANDLER_ID, "kind": "symbol",
                                                        "label": "symbol create_order"}], "more": 0}}}


def test_card_route(graph_repo_with_runs):
    r = graph_repo_with_runs
    ordered_route(r)
    status, body = graph_view.card(r.path, r.cfg, {})
    expected = r.read(lambda c: graph_report.card_json(graph_card.card(c, "")))
    assert status == 200 and body == expected and body["entry_points"]
    assert graph_view.card(r.path, r.cfg, {"b": ["1"], "a": ["2"]}) == (400, {"error": "unknown parameter a"})
    assert graph_view.card(r.path, graph_off(r.cfg), {}) == (409, {"error": "graph.enabled is off"})
    assert graph_view.card(r.path, None, {}) == (409, {"error": "not set up here"})
    assert graph_view.card(r.path, r.cfg, {"x": ["1"]}) == (400, {"error": "unknown parameter x"})


def test_card_route_without_an_index(graph_repo):
    assert graph_view.card(graph_repo.path, graph_repo.cfg, {}) == (404, {"error": graph_report.NO_INDEX})


def test_card_route_with_an_unreadable_index(graph_repo_with_runs):
    r = graph_repo_with_runs
    graph_store.path_for(pack.state_dir(r.path)).write_bytes(b"this is not a database")
    assert graph_view.card(r.path, r.cfg, {}) == (404, {"error": graph_report.NO_INDEX})


def test_node_and_card_routes_over_http(served, graph_repo_with_runs):
    r = graph_repo_with_runs
    ordered_route(r)
    quoted = urllib.parse.quote(ROUTE_ID, safe="")
    status, body = fetch(served, f"/api/graph/node?id={quoted}")
    assert status == 200 and body["id"] == ROUTE_ID and body["route"]["method"] == "POST"
    assert fetch(served, "/api/graph/node?id=")[1] == {"error": "send exactly one id"}  # a blank value still counts
    assert fetch(served, "/api/graph/node?id=repo%3Ax") == (400, {"error": "unknown node"})
    status, body = fetch(served, "/api/graph/card")
    assert status == 200 and body["counts"] == graph_view.card(r.path, r.cfg, {})[1]["counts"]
    assert fetch(served, "/api/graph/card?x=1") == (400, {"error": "unknown parameter x"})


def test_node_and_card_routes_by_repository(graph_repo_with_runs, sparse_repo):
    a = repo_context.single_context(graph_repo_with_runs.path.resolve(), graph_repo_with_runs.cfg)
    b = repo_context.single_context(sparse_repo.resolve(), load_config(pack.pack_config(sparse_repo)))
    a = dataclasses.replace(a, runs=repo_context.runs_dir(a))
    b = dataclasses.replace(b, runs=repo_context.runs_dir(b))
    server = pin_config(make_workspace_server([a, b], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN, prefer=a.id))
    thread = serve(server)
    try:
        assert fetch(server, f"/api/repos/{a.id}/graph/card")[0] == 200
        assert fetch(server, f"/api/repos/{b.id}/graph/card") == (409, {"error": "graph.enabled is off"})
        assert fetch(server, "/api/repos/nope/graph/card")[0] == 404
        assert fetch(server, f"/api/repos/{a.id}/graph/node?id=repo%3Ax") == (400, {"error": "unknown node"})
    finally:
        server.close()
        thread.join(timeout=5)


# --- /api/graph/choices ---


def own_id(path) -> str:
    return graph_workspace.member_id(pack.checkout_root(getattr(path, "path", path)))


def choices_of(fixture, **query: str | list[str]) -> tuple[int, dict]:
    return graph_view.choices(fixture.path, fixture.cfg, {k: v if isinstance(v, list) else [v] for k, v in query.items()})


@pytest.mark.parametrize("query, status, message", [
    ({"list": ["dirs"], "x": ["1"]}, 400, "unknown parameter x"),
    ({}, 400, "send exactly one list"),
    ({"list": ["dirs", "dirs"]}, 400, "send exactly one list"),
    ({"list": [""]}, 400, "send exactly one list"),
    ({"list": ["nope"]}, 400, "list must be one of repos, dirs, entries, targets, entities"),
    ({"list": ["repos"], "repo": ["a"]}, 400, "the repos list takes no repo"),
    ({"list": ["dirs"]}, 400, "send exactly one repo"),
    ({"list": ["dirs"], "repo": ["a", "b"]}, 400, "send exactly one repo"),
    ({"list": ["dirs"], "repo": [""]}, 400, "send exactly one repo"),
    ({"list": ["dirs"], "repo": ["nope"]}, 404, "no such repository in the workspace"),
])
def test_choices_refusals(graph_repo_with_runs, query, status, message):
    r = graph_repo_with_runs
    got = graph_view.choices(r.path, r.cfg, query)
    assert got == (status, {"error": message})
    assert "nope" not in json.dumps(got)  # no browser value is echoed


def test_choices_statuses_before_the_store(graph_repo_with_runs):
    r = graph_repo_with_runs
    mine = own_id(r)
    assert graph_view.choices(r.path, graph_off(r.cfg), {"list": ["dirs"], "repo": [mine]}) == (409, {"error": "graph.enabled is off"})
    assert graph_view.choices(r.path, None, {"list": ["dirs"], "repo": [mine]}) == (409, {"error": "not set up here"})
    assert graph_view.choices(r.path, graph_off(r.cfg), {"list": ["dirs"]}) == (400, {"error": "send exactly one repo"})


def test_choices_without_an_index(graph_repo):
    assert choices_of(graph_repo, list="dirs", repo=own_id(graph_repo)) == (404, {"error": graph_report.NO_INDEX})
    status, body = choices_of(graph_repo, list="repos")  # this repository is a row with zero counts
    assert status == 200 and [r["counts"]["files"] for g in body["groups"] for r in g["rows"]] == [0]


def test_choices_lists_of_the_serving_repository(graph_repo_with_runs):
    r = graph_repo_with_runs
    mine = own_id(r)
    status, dirs = choices_of(r, list="dirs", repo=mine)
    assert status == 200 and dirs["list"] == "dirs" and dirs["groups"][0]["label"] == "Directories"
    ids = [row["id"] for row in dirs["groups"][0]["rows"]]
    assert "pkg/" in ids and any(row["kind"] == "file" and row["label"] == "a.py" for row in dirs["groups"][0]["rows"])
    status, entries = choices_of(r, list="entries", repo=mine)
    assert status == 200 and entries["list"] == "entries" and entries["groups"][-1]["label"] == "Start from code"
    status, targets = choices_of(r, list="targets", repo=mine)
    assert status == 200 and targets["list"] == "targets"
    for body in (dirs, entries, targets):
        assert str(r.path) not in json.dumps(body)


def test_choices_refuses_a_sibling_repo_and_opens_nothing(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.relink()
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    opened: list[object] = []
    real = graph_store.open_read

    def spy(path, **kwargs):
        opened.append(path)
        return real(path, **kwargs)

    monkeypatch.setattr(graph_store, "open_read", spy)
    for name in ("dirs", "entries", "targets"):
        got = graph_view.choices(workspace.app, cfg, {"list": [name], "repo": [workspace.lib_id]})
        assert got == (400, {"error": "repo must be the repository this route serves"})
    assert graph_view.choices(workspace.app, cfg, {"list": ["dirs"], "repo": ["nope"]})[0] == 404
    assert opened == []


def repos_list(workspace, monkeypatch, *, graph: bool = True) -> dict:
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.write_user([workspace.lib, workspace.app, workspace.stray], graph=graph)
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    status, body = graph_view.choices(workspace.app, cfg, {"list": ["repos"]})
    assert status == 200
    return {row["id"]: row for row in (r for g in body["groups"] for r in g["rows"])}


def test_choices_repos_list_reads_each_linked_store(workspace, monkeypatch):
    test_graph_workspace.relink()
    rows = repos_list(workspace, monkeypatch)
    assert set(rows) >= {workspace.lib_id, workspace.app_id}
    files, routes, language = raw_counts(workspace.lib)
    lib = rows[workspace.lib_id]
    assert (lib["counts"]["files"], lib["counts"]["routes"], lib["language"]) == (files, routes, language)
    assert re.fullmatch(r"\d{4}-\d\d-\d\d", lib["indexed_on"]) and lib["kind"] == "repo" and lib["has_pack"] is True
    assert all(row["key"] == "" and row["cluster"] == "" for row in rows.values())
    assert str(workspace.lib) not in json.dumps(rows)


def test_choices_repos_list_always_has_the_serving_repository(workspace, monkeypatch):
    test_graph_workspace.relink()
    rows = repos_list(workspace, monkeypatch, graph=False)  # `workspace.graph` off: no sibling is linked
    assert set(rows) == {workspace.app_id}
    assert rows[workspace.app_id]["counts"]["files"] == raw_counts(workspace.app)[0]


def test_choices_repos_list_leaves_out_a_share_none_sibling_and_zeroes_a_broken_one(workspace, monkeypatch):
    (workspace.stray / ".agentflow").mkdir()
    (workspace.stray / ".agentflow" / "config.yaml").write_text(
        test_graph_workspace.pack_text({"share": "none"}), encoding="utf-8")
    test_graph_workspace.relink()
    test_graph_workspace.store_of(workspace.lib).write_bytes(b"not sqlite" * 100)
    rows = repos_list(workspace, monkeypatch)
    assert workspace.stray_id not in rows
    lib = rows[workspace.lib_id]
    assert (lib["counts"], lib["language"], lib["indexed_on"]) == ({"files": 0, "routes": 0, "tests": 0}, "", "")


def test_choices_over_http_scoped(served, graph_repo_with_runs, sparse_repo):
    mine = own_id(graph_repo_with_runs)
    status, body = fetch(served, f"/api/graph/choices?list=dirs&repo={mine}")
    assert status == 200 and body["list"] == "dirs"
    assert fetch(served, "/api/graph/choices?list=dirs") == (400, {"error": "send exactly one repo"})
    assert fetch(served, f"/api/graph/choices?list=repos&repo={mine}") == (400, {"error": "the repos list takes no repo"})
    assert fetch(served, "/api/graph/choices?list=")[1] == {"error": "send exactly one list"}  # a blank value still counts
    a = repo_context.single_context(graph_repo_with_runs.path.resolve(), graph_repo_with_runs.cfg)
    b = repo_context.single_context(sparse_repo.resolve(), load_config(pack.pack_config(sparse_repo)))
    a = dataclasses.replace(a, runs=repo_context.runs_dir(a))
    b = dataclasses.replace(b, runs=repo_context.runs_dir(b))
    server = pin_config(make_workspace_server([a, b], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN, prefer=a.id))
    thread = serve(server)
    try:
        status, body = fetch(server, f"/api/repos/{a.id}/graph/choices?list=dirs&repo={a.id}")
        assert status == 200 and body["list"] == "dirs"
        assert fetch(server, f"/api/repos/{b.id}/graph/choices?list=dirs&repo={b.id}") == (409, {"error": "graph.enabled is off"})
        assert fetch(server, f"/api/repos/{a.id}/graph/choices?list=dirs&repo={b.id}")[0] == 404  # not a row of a's repos list
        assert fetch(server, "/api/repos/nope/graph/choices?list=repos")[0] == 404
    finally:
        server.close()
        thread.join(timeout=5)


def test_choices_entities_without_repo_and_with_a_wrong_one(graph_repo_with_runs):
    r = graph_repo_with_runs
    table = table_node()
    add_graph(r, [table, *has_targets(1)], [])
    status, body = choices_of(r, list="entities")
    assert status == 200 and body["list"] == "entities"
    assert [g["label"] for g in body["groups"]] == ["Tables"] and body["groups"][0]["rows"][0]["id"] == table.id
    assert choices_of(r, list="entities", repo=own_id(r)) == (status, body)
    assert choices_of(r, list="entities", repo=[""]) == (400, {"error": "send exactly one repo"})
    assert choices_of(r, list="entities", repo=["a", "b"]) == (400, {"error": "send exactly one repo"})
    assert choices_of(r, list="entities", repo="nope") == (404, {"error": "no such repository in the workspace"})
    assert choices_of(r, list="nope") == (400, {"error": "list must be one of repos, dirs, entries, targets, entities"})
    assert graph_view.choices(r.path, graph_off(r.cfg), {"list": ["entities"]}) == (409, {"error": "graph.enabled is off"})


def test_choices_entities_without_an_index(graph_repo):
    assert choices_of(graph_repo, list="entities") == (404, {"error": graph_report.NO_INDEX})


def test_choices_entities_refuses_a_sibling_repo_and_opens_nothing(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.relink()
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    opened: list[object] = []
    real = graph_store.open_read
    monkeypatch.setattr(graph_store, "open_read", lambda path, **kw: opened.append(path) or real(path, **kw))
    got = graph_view.choices(workspace.app, cfg, {"list": ["entities"], "repo": [workspace.lib_id]})
    assert got == (400, {"error": "repo must be the repository this route serves"}) and opened == []


def test_repos_answer_carries_proposals_and_the_routes_are_unchanged(workspace, monkeypatch):
    from agentflow import graph_topology

    test_graph_workspace.write_user([workspace.lib, workspace.app, workspace.stray], graph=True)
    test_graph_workspace.relink()
    real = graph_view._links
    evidence = (graph_topology.Evidence("name", "lib", "stray", "envoy.yaml", 7),)
    proposal = graph_topology.Proposal(graph_topology.proposal_id("stray", "lib"), "stray", "lib", evidence, 2)

    def with_proposal(repo):
        links, why = real(repo)
        return dataclasses.replace(links, topology=graph_topology.Proposals((proposal,), 0, (), 0)), why

    monkeypatch.setattr(graph_view, "_links", with_proposal)
    status, body = repos_body(workspace, monkeypatch)
    assert status == 200
    proposed = [e for e in body["edges"] if e["proposed"]]
    assert len(proposed) == 1 and proposed[0]["dashed"] and proposed[0]["label"] == "proposed"
    got = proposed[0]["proposal"]
    assert got["line"] == "stray -> lib" and got["evidence_more"] == 2
    assert got["command"] == f"agentflow graph links confirm {proposal.n}"
    assert got["evidence"] == [{"kind": "name", "ref": "lib", "repo": "stray", "path": "envoy.yaml", "line": 7}]
    assert all(n["key"] == "" for n in body["nodes"])  # a repo node is still no store key (Decision 67: no route added, the answer is the repos view's own)
    assert str(workspace.lib) not in json.dumps(body)  # no path of this machine


def test_a_proposal_of_an_unlinked_repository_is_not_drawn(workspace, monkeypatch):
    from agentflow import graph_topology

    test_graph_workspace.write_user([workspace.lib, workspace.app], graph=True)  # stray is not a member
    test_graph_workspace.relink()
    real = graph_view._links
    evidence = (graph_topology.Evidence("name", "lib", "stray", "envoy.yaml", 7),)
    proposal = graph_topology.Proposal(graph_topology.proposal_id("stray", "lib"), "stray", "lib", evidence)

    def with_proposal(repo):
        links, why = real(repo)
        return dataclasses.replace(links, topology=graph_topology.Proposals((proposal,), 0, (), 0)), why

    monkeypatch.setattr(graph_view, "_links", with_proposal)
    status, body = repos_body(workspace, monkeypatch)
    assert status == 200 and not [e for e in body["edges"] if e["proposed"]]
