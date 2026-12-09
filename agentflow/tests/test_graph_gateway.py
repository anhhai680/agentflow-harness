"""graph_gateway: an Envoy route table (YAML or JSON) read into endpoint facts, in the parser worker."""

from __future__ import annotations

import json
import time
from pathlib import Path

import pytest
import yaml
from conftest import SPARSE_PACK, run_git
from test_graph_build import commit

from agentflow import flow, graph_build, graph_gateway, graph_pin, graph_store, graph_worker, graph_yaml, pack
from agentflow.config import load_config
from agentflow.graph_model import MAX_ROUTES, check_facts, to_json
from agentflow.graph_parse import Parser, worker_argv

FIX = Path(__file__).parent / "fixtures" / "graph" / "k9d-topology" / "gateway"

HEAD = """static_resources:
  listeners:
    - filter_chains:
        - filters:
            - typed_config:
"""
ROUTES_AT = "                route_config:\n                  virtual_hosts:\n                    - name: v\n                      routes:\n"

ROUTE_WITH_RDS = HEAD + "                rds:\n                  route_config_name: local\n"
FLOW_STYLE_ROUTE = HEAD + ROUTES_AT + '                        - match: { prefix: "/v1/x" }\n                          route:\n                            cluster: a\n'
ALIASED_ROUTES = HEAD + "                route_config:\n                  virtual_hosts:\n                    - name: v\n                      routes: *r\n"
PREFIX_WITH_BRACE = HEAD + ROUTES_AT + "                        - match:\n                            prefix: /v1/{id}\n                          route:\n                            cluster: a\n"


def route(prefix: str, cluster: str = "svc-a", rewrite: str | None = None) -> str:
    rw = f"                            prefix_rewrite: {rewrite}\n" if rewrite is not None else ""
    return f"                        - match:\n                            prefix: {prefix}\n                          route:\n                            cluster: {cluster}\n{rw}"


def yaml_of(*routes: str) -> bytes:
    return (HEAD + ROUTES_AT + "".join(routes)).encode()


def notes_of(facts) -> dict[str, str]:
    return {n.split(": ")[0]: (n.split(": ")[1] if ": " in n else "1") for n in facts.notes}


def match_lines(path: Path) -> list[int]:
    return [i for i, line in enumerate(path.read_text().split("\n"), 1) if line.strip() in ("match:", "- match:")]


def test_the_fixture_gives_its_endpoints():
    facts = graph_gateway.extract("envoy.yaml", (FIX / "envoy.yaml").read_bytes())
    got = [(e.match, e.prefix, e.rewrite, e.cluster) for e in facts.endpoints]
    assert got == [
        ("prefix", "/v1/b-x", "/v1/bff-x", "bff-service"),
        ("prefix", "/v1/a", "", "svc-a"),
        ("path", "/v1/b-x/health", "", "bff-service"),
        ("sep", "/v2/orders", "", "svc-a"),
        ("prefix", "/v1/pay/x", "", "payments"),
    ]
    assert [e.line for e in facts.endpoints] == match_lines(FIX / "envoy.yaml")[:5]  # the `match:` key lines
    assert notes_of(facts) == {"routes_regex": "1", "rewrite_regex": "1", "routes_no_cluster": "4", "cluster_skipped": "1", "endpoints_shadowed": "1"}
    assert facts.lang == "envoy"


def test_the_notes_come_in_the_order_of_envoy_notes():
    facts = graph_gateway.extract("envoy.yaml", (FIX / "envoy.yaml").read_bytes())
    assert facts.notes == (
        "routes_regex: 1", "rewrite_regex: 1", "routes_no_cluster: 4", "cluster_skipped: 1", "endpoints_shadowed: 1",
    )


def test_json_gives_the_same_endpoints_as_yaml():
    yaml_facts = graph_gateway.extract("envoy.yaml", (FIX / "envoy.yaml").read_bytes())
    facts = graph_gateway.extract("edge.envoy.json", (FIX / "edge.envoy.json").read_bytes())
    assert [(e.match, e.prefix, e.rewrite, e.cluster) for e in facts.endpoints] == [
        (e.match, e.prefix, e.rewrite, e.cluster) for e in yaml_facts.endpoints[:4]
    ]
    assert [e.line for e in facts.endpoints] == [1, 1, 1, 1]  # one line of JSON
    assert facts.notes == ()


def test_a_json_route_has_the_line_of_its_match_key():
    doc = json.loads((FIX / "edge.envoy.json").read_text())
    src = json.dumps(doc, indent=2).encode()
    facts = graph_gateway.extract("edge.envoy.json", src)
    expected = [i for i, line in enumerate(src.decode().split("\n"), 1) if line.strip() == '"match": {']
    assert len(expected) == 4 and [e.line for e in facts.endpoints] == expected


@pytest.mark.parametrize("text, note", [
    ("static_resources:\n  clusters:\n    - name: a\n", None),  # Envoy with no routes: no note, no endpoint
    ("openapi: 3.0.0\n", "not_envoy"),
    ("notes: hello\n", "not_envoy"),  # a file named envoy-notes.yaml (Decision 65)
    ("static_resources:\n\tlisteners: []\n", "malformed"),
    (ROUTE_WITH_RDS, "rds_skipped"),
    (FLOW_STYLE_ROUTE, "yaml_flow"),
    (ALIASED_ROUTES, "yaml_alias"),
    (PREFIX_WITH_BRACE, "prefix_skipped"),
])
def test_each_fault_is_a_note_and_no_endpoint(text, note):
    facts = graph_gateway.extract("envoy.yaml", text.encode())
    assert facts.endpoints == ()
    if note is None:
        assert facts.notes == ()
    else:
        assert note in notes_of(facts)


def test_a_file_that_is_not_text_or_not_a_mapping_is_malformed():
    assert graph_gateway.extract("envoy.yaml", b"\xff\xfe\x00static_resources").notes == ("malformed",)
    assert graph_gateway.extract("envoy.json", b"[1, 2]").notes == ("malformed",)
    assert graph_gateway.extract("envoy.json", b'{"static_resources": ').notes == ("malformed",)
    assert graph_gateway.extract("envoy.json", b'{"a": 1}').notes == ("not_envoy",)


@pytest.mark.parametrize("cluster", ["bff.svc.cluster.local", "10.0.0.1", "outbound|8080||bff", "0123456789abcdef0123456789abcdef01234567"])
def test_an_address_shaped_cluster_is_dropped(cluster):
    facts = graph_gateway.extract("envoy.yaml", yaml_of(route("/v1/x", f'"{cluster}"')))
    assert facts.endpoints == ()
    assert notes_of(facts) == {"cluster_skipped": "1"}
    assert cluster not in repr(facts)


def test_a_secret_shaped_prefix_segment_becomes_a_parameter():
    secret = "0123456789abcdef0123456789abcdef01234567"
    facts = graph_gateway.extract("envoy.yaml", yaml_of(route(f"/v1/{secret}/x")))
    assert [e.prefix for e in facts.endpoints] == ["/v1/:/x"]
    assert secret not in repr(facts)


def test_prefix_rewrite_root_is_kept_and_a_trailing_slash_dropped():
    facts = graph_gateway.extract("envoy.yaml", yaml_of(route("/v1/b-x/", rewrite="/"), route("/v1/c", rewrite="/v1/d/"), route("/v1/e", rewrite='""')))
    assert [(e.prefix, e.rewrite) for e in facts.endpoints] == [("/v1/b-x", "/"), ("/v1/c", "/v1/d"), ("/v1/e", "")]


def test_a_root_prefix_and_a_colon_in_a_value_are_refused():
    facts = graph_gateway.extract("envoy.yaml", yaml_of(route("/"), route('"/v1/a:b"'), route("/v1/ok", rewrite='"/v1/x:y"')))
    assert facts.endpoints == ()
    assert notes_of(facts) == {"prefix_skipped": "3"}


def test_the_first_of_two_equal_matches_is_kept():
    facts = graph_gateway.extract("envoy.yaml", yaml_of(route("/v1/x", "first"), route("/v1/x/", "second")))
    assert [e.cluster for e in facts.endpoints] == ["first"]
    assert notes_of(facts) == {"endpoints_shadowed": "1"}


def test_ten_thousand_routes_are_cut_in_bounded_time():
    text = yaml_of(*(route(f"/v1/r{i}") for i in range(2 * MAX_ROUTES)))
    start = time.monotonic()
    facts = graph_gateway.extract("envoy.yaml", text)
    assert time.monotonic() - start < 10
    assert len(facts.endpoints) == MAX_ROUTES
    assert notes_of(facts) == {"endpoints_cut": str(MAX_ROUTES)}
    doc = {"static_resources": {"listeners": [{"filter_chains": [{"filters": [{"typed_config": {"route_config": {"virtual_hosts": [{"routes": [
        {"match": {"prefix": f"/v1/r{i}"}, "route": {"cluster": "a"}} for i in range(2 * MAX_ROUTES)]}]}}}]}]}]}}
    json_facts = graph_gateway.extract("e.envoy.json", json.dumps(doc).encode())
    assert len(json_facts.endpoints) == MAX_ROUTES and notes_of(json_facts) == {"endpoints_cut": str(MAX_ROUTES)}


def test_nesting_past_max_depth_in_yaml_and_json_is_bounded():
    deep = graph_yaml.MAX_DEPTH * 3
    yaml_facts = graph_gateway.extract("envoy.yaml", ("static_resources:\n  listeners:\n    " + "- " * deep + "x\n").encode())
    assert yaml_facts.endpoints == ()
    assert graph_gateway.extract("envoy.json", b"[" * 200000 + b"]" * 200000).notes == ("malformed",)
    nested = ('{"a":' * deep + "1" + "}" * deep).encode()
    assert graph_gateway.extract("envoy.json", nested).notes == ("not_envoy",)
    inside = ('{"static_resources":{"listeners":' + '[' * deep + "]" * deep + "}}").encode()
    assert graph_gateway.extract("envoy.json", inside).endpoints == ()


def test_a_file_at_the_worker_size_cap_returns():
    pad = b"# " + b"x" * (graph_worker.DATA_MAX_BYTES - 100) + b"\n"
    start = time.monotonic()
    facts = graph_gateway.extract("envoy.yaml", yaml_of(route("/v1/x")) + pad)
    assert time.monotonic() - start < 10
    assert [e.prefix for e in facts.endpoints] == ["/v1/x"]


def test_no_address_port_or_host_reaches_the_facts():
    facts = graph_gateway.extract("envoy.yaml", (FIX / "envoy.yaml").read_bytes())
    text = repr(facts)
    for leak in ("10.1.2.3", "8443", "shop.example.test", "bff.internal.test", "9000"):
        assert leak not in text


def test_the_facts_pass_check_facts():
    data = (FIX / "envoy.yaml").read_bytes()
    facts = graph_gateway.extract("envoy.yaml", data)
    assert check_facts(to_json(facts), "envoy", len(data.decode().split("\n"))) is not None


def test_the_worker_sends_envoy_to_the_gateway_reader():
    data = (FIX / "envoy.yaml").read_bytes()
    with Parser(download=False, argv=worker_argv("stdlib")) as parser:
        assert "envoy" in parser.languages
        facts = parser.parse("envoy.yaml", "envoy", data)
    assert [e.prefix for e in facts.endpoints] == ["/v1/b-x", "/v1/a", "/v1/b-x/health", "/v2/orders", "/v1/pay/x"]
    assert "routes_regex: 1" in facts.notes


# --- the build: endpoints in the store, route nodes, status ---

STATE = "../graph-state"  # beside the repository: a store inside its checkout is refused


def make_gateway_repo(root: Path, files: dict[str, bytes]) -> Path:
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        run_git(root, "config", key, value)
    config = {**SPARSE_PACK, "graph": {"enabled": True}, "paths": {"state_dir": STATE}}
    (root / ".agentflow").mkdir()
    (root / ".agentflow" / "config.yaml").write_text(yaml.safe_dump(config, sort_keys=False), encoding="utf-8")
    for path, data in files.items():
        (root / path).write_bytes(data)
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", "initial")
    graph_build.build(root, load_config(root / ".agentflow" / "config.yaml"), download=False)
    return root


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)


@pytest.fixture
def gateway_repo(tmp_path) -> Path:
    return make_gateway_repo(tmp_path / "repo", {"envoy.yaml": (FIX / "envoy.yaml").read_bytes(),
                                                  "edge.envoy.json": (FIX / "edge.envoy.json").read_bytes()})


def store_path(repo: Path) -> Path:
    return graph_store.path_for(pack.state_dir(repo))


def sql(repo: Path, query: str, *params) -> list[tuple]:
    conn = graph_store.open_read(store_path(repo))
    try:
        return conn.execute(query, params).fetchall()
    finally:
        conn.close()


def cli(capsys, repo: Path, *argv: str) -> tuple[int, str]:
    code = flow.main(["-C", str(repo), "graph", *argv])
    return code, capsys.readouterr().out


def test_the_build_makes_one_gw_route_node_per_endpoint(gateway_repo):
    rows = sql(gateway_repo, "SELECT name, signature FROM nodes WHERE kind='route' AND path='envoy.yaml' ORDER BY line")
    assert rows[0] == ("gw:prefix:/v1/b-x", "prefix /v1/b-x -> bff-service /v1/bff-x")
    assert rows[1] == ("gw:prefix:/v1/a", "prefix /v1/a -> svc-a")
    assert len(rows) == 5
    line = sql(gateway_repo, "SELECT line FROM nodes WHERE kind='route' AND path='envoy.yaml' AND name='gw:prefix:/v1/a'")[0][0]
    assert line == match_lines(FIX / "envoy.yaml")[1]


def test_endpoints_of_reads_the_table_back_checked(gateway_repo):
    conn = graph_store.open_read(store_path(gateway_repo))
    try:
        got = graph_store.endpoints_of(conn, "envoy.yaml")
        assert [(e.match, e.prefix, e.rewrite, e.cluster, e.path) for e in got][0] == (
            "prefix", "/v1/b-x", "/v1/bff-x", "bff-service", "envoy.yaml")
        assert len(got) == 5 and len(graph_store.endpoints_of(conn)) == 9
        assert [(e.path, e.line, e.node) for e in got] == sorted((e.path, e.line, e.node) for e in got)
    finally:
        conn.close()


def forged(conn, **over) -> None:
    row = {"node": "n", "path": "envoy.yaml", "line": 3, "match": "prefix", "prefix": "/v1/forged", "rewrite": "", "cluster": "svc-a"}
    row.update(over)
    conn.execute("INSERT INTO endpoints VALUES (:node, :path, :line, :match, :prefix, :rewrite, :cluster)", row)


@pytest.mark.parametrize("over", [{"cluster": "a.b"}, {"path": "../x"}, {"line": 0}, {"match": "regex"},
                                  {"prefix": "/"}, {"prefix": "/v1/"}, {"rewrite": "/v1/"}, {"cluster": "a" * 101}])
def test_a_forged_endpoint_row_is_dropped_on_the_way_out(gateway_repo, over):
    conn, temp = graph_store.begin(store_path(gateway_repo))
    forged(conn, **over)
    graph_store.publish(conn, temp, store_path(gateway_repo))
    conn = graph_store.open_read(store_path(gateway_repo))
    try:
        assert len(graph_store.endpoints_of(conn)) == 9
    finally:
        conn.close()


def test_endpoints_of_takes_at_most_max_endpoints_a_file(gateway_repo):
    conn, temp = graph_store.begin(store_path(gateway_repo))
    for i in range(MAX_ROUTES + 5):
        forged(conn, path="big.yaml", prefix=f"/v1/r{i}", node=f"n{i}")
    graph_store.publish(conn, temp, store_path(gateway_repo))
    conn = graph_store.open_read(store_path(gateway_repo))
    try:
        assert len(graph_store.endpoints_of(conn, "big.yaml")) == MAX_ROUTES
    finally:
        conn.close()


def test_a_store_without_the_table_has_no_endpoints(gateway_repo):
    conn, temp = graph_store.begin(store_path(gateway_repo))
    conn.execute("DROP TABLE endpoints")
    graph_store.publish(conn, temp, store_path(gateway_repo))
    conn = graph_store.open_read(store_path(gateway_repo))
    try:
        assert graph_store.endpoints_of(conn) == ()
        assert "endpoints" not in graph_store.counts(conn)
    finally:
        conn.close()


def test_status_counts_endpoints_and_the_dropped_notes(gateway_repo, capsys):
    out = cli(capsys, gateway_repo, "status")[1]
    assert " · endpoints 9" in out
    assert "envoy: dropped cluster_skipped 1, endpoints_shadowed 1, rewrite_regex 1, routes_no_cluster 4, routes_regex 1" in out
    code, text = cli(capsys, gateway_repo, "status", "--json")
    data = json.loads(text)
    assert code == 0 and data["endpoints"] == 9
    assert data["envoy_dropped"] == {"cluster_skipped": 1, "endpoints_shadowed": 1, "rewrite_regex": 1, "routes_no_cluster": 4,
                                     "routes_regex": 1}


def test_a_flow_style_route_shows_in_status(tmp_path, capsys):
    repo = make_gateway_repo(tmp_path / "repo", {"envoy.yaml": FLOW_STYLE_ROUTE.encode()})
    line = next(x for x in cli(capsys, repo, "status")[1].splitlines() if x.startswith("envoy: dropped"))
    assert "yaml_flow 1" in line


def test_a_status_without_endpoints_has_no_envoy_line(tmp_path, capsys):
    repo = make_gateway_repo(tmp_path / "repo", {"a.py": b"x = 1\n"})
    out = cli(capsys, repo, "status")[1]
    assert "endpoints" not in out and "envoy" not in out


def test_envoy_notes_file_is_selected_and_gives_no_node(tmp_path):
    repo = make_gateway_repo(tmp_path / "repo", {"envoy-notes.yaml": b"notes: hello\n"})
    assert sql(repo, "SELECT lang, state FROM files WHERE path='envoy-notes.yaml'") == [("envoy", "indexed")]
    assert sql(repo, "SELECT COUNT(*) FROM nodes WHERE kind='route'") == [(0,)]
    assert sql(repo, "SELECT COUNT(*) FROM endpoints") == [(0,)]


def test_dropping_the_file_drops_its_endpoints(gateway_repo):
    conn, temp = graph_store.begin(store_path(gateway_repo))
    graph_store.drop_file(conn, "envoy.yaml")
    graph_store.publish(conn, temp, store_path(gateway_repo))
    assert sql(gateway_repo, "SELECT COUNT(*) FROM endpoints WHERE path='envoy.yaml'") == [(0,)]
    assert sql(gateway_repo, "SELECT COUNT(*) FROM endpoints WHERE path='edge.envoy.json'") == [(4,)]


def test_a_new_commit_replaces_a_files_endpoints(gateway_repo):
    one = route("/v1/only")
    commit(gateway_repo, {"envoy.yaml": yaml_of(one)})
    graph_build.build(gateway_repo, load_config(gateway_repo / ".agentflow" / "config.yaml"), download=False)
    assert sql(gateway_repo, "SELECT prefix, cluster FROM endpoints WHERE path='envoy.yaml'") == [("/v1/only", "svc-a")]
    assert sql(gateway_repo, "SELECT name FROM nodes WHERE kind='route' AND path='envoy.yaml'") == [("gw:prefix:/v1/only",)]


def test_an_envoy_file_provides_no_key(gateway_repo):
    assert sql(gateway_repo, "SELECT key FROM provides WHERE path='envoy.yaml'") == [("path:envoy.yaml",)]
