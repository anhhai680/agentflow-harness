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

import pytest
import test_graph_context
import test_graph_workspace

from agentflow import (
    dashboard,
    graph_diagram,
    graph_links,
    graph_refresh,
    graph_refresh_run,
    graph_report,
    graph_select,
    graph_store,
    graph_view,
    pack,
    repo_context,
)
from agentflow.config import GraphPolicy, load_config
from agentflow.dashboard import make_server, make_workspace_server
from agentflow.graph_impact import indexed_on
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


@pytest.fixture
def served(graph_repo_with_runs):
    server = make_server(graph_repo_with_runs.path, graph_repo_with_runs.cfg, "127.0.0.1", 0, TOKEN)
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
    ({"view": "x"}, "view must be one of repos, module, flow, trace, neighbours"),
    ({"view": ["module", "flow"]}, "send exactly one view"),
    ({"view": ""}, "send exactly one view"),
    ({}, "send exactly one view"),
    ({"view": "module", "target": "pkg", "foo": "1"}, "unknown parameter foo"),
    ({"foo": "1"}, "unknown parameter foo"),
    ({"view": "repos", "target": "a"}, "the repos view takes no target"),
    ({"view": "module"}, "send exactly one target"),
    ({"view": "module", "target": ["a", "b"]}, "send exactly one target"),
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
    ({"view": "flow", "target": "a", "why": "1"}, "unknown parameter why"),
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


def test_graph_route_json_never_sends_sibling_keys(workspace, monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv("AGENTFLOW_GRAPH_SNAPSHOT", raising=False)
    test_graph_workspace.set_up_http(workspace, "declared")
    cfg = dataclasses.replace(load_config(pack.pack_config(workspace.app)), graph=GraphPolicy(enabled=True))
    status, body = ask(workspace.app, cfg, view="flow", target="app/client.py")
    assert status == 200
    [link] = [n for n in body["nodes"] if n["kind"] == "link"]
    assert link["key"] == ""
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
    assert sum(lib[f"links_{g}"] for g in graph_links.GRAINS) == sum(
        1 for r in test_graph_workspace.links().rows if workspace.lib_id in (r.consumer, r.provider)
        and r.consumer != r.provider)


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
    assert (lib["files"], lib["language"], lib["commit"]) == (0, "", "")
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
    server = make_workspace_server([a, b], repo_context.engine_user_settings(), "127.0.0.1", 0, TOKEN, prefer=a.id)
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
