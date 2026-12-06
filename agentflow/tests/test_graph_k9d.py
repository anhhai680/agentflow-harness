"""K9d-flow end to end: a flow crossing declared repositories of the invented shop over HTTP, gRPC and messages.

The fixture workspace is `fixtures/graph/k9d/` (`web`, `backend`, `contracts`, `gateway`; every name is invented). Each
test copies it into temp git repositories, indexes them with `workspace.graph` on and joins them with `relink()`.
`expected_flow.yaml` is hand-written from the proposal, never generated from the code's output."""

from __future__ import annotations

import contextlib
import dataclasses
import json
import re
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml
from conftest import ENGINE, run_git
from test_graph_build import need_grammars, read
from test_graph_workspace import build_all, git_repo, links, pack_text, set_pack, write_user

from agentflow import flow as flow_cli
from agentflow import graph_impact, graph_lane, graph_links, graph_mcp, graph_pin, graph_store, graph_workspace
from agentflow.graph_workspace import member_id, relink

K9D = ENGINE / "tests" / "fixtures" / "graph" / "k9d"
REPO_ROOT = Path(__file__).resolve().parents[2]
ROUTE = "http:POST:/checkout"
DECLARED = ("web -> backend",)
NAMES = ("contracts", "web", "backend", "gateway")


@dataclasses.dataclass
class Shop:
    repos: dict[str, Path]

    @property
    def web(self) -> Path:
        return self.repos["web"]

    @property
    def backend(self) -> Path:
        return self.repos["backend"]

    def id(self, name: str) -> str:
        return member_id(self.repos[name])


def make_shop(tmp_path: Path, calls=DECLARED, skip=(), prepare=None) -> Shop:
    """The fixture repositories (each changed by `prepare(dirs)` first, when it is given), indexed and joined."""
    root = tmp_path / "shop"
    sources = tmp_path / "sources"
    dirs = {name: sources / name for name in NAMES if name not in skip}
    for name, path in dirs.items():
        shutil.copytree(K9D / name, path)
    if prepare is not None:
        prepare(dirs)
    root.mkdir()
    repos = {name: git_repo(path, root / name, pack_text({"enabled": True})) for name, path in dirs.items()}
    write_user(list(repos.values()), graph=True, calls=list(calls))
    build_all()
    relink()
    return Shop(repos)


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    """The suite may itself run inside an agentflow session: a build would refuse and a flow read that run's snapshot."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)
    need_grammars()


@pytest.fixture
def shop(tmp_path) -> Shop:
    return make_shop(tmp_path)


def cli(capsys, repo: Path, *argv: str) -> tuple[int, str]:
    code = flow_cli.main(["-C", str(repo), "graph", *argv])
    return code, capsys.readouterr().out


def flow_json(capsys, repo: Path, target: str = ROUTE, *extra: str) -> dict:
    code, out = cli(capsys, repo, "flow", target, "--json", *extra)
    assert code == 0, out
    return json.loads(out)


def edge_tuples(reply: dict) -> set[tuple]:
    """Each edge as (src repo, src label, dst repo, dst label, kind, grain, evidence); a node is named by (repo, id)."""
    label = {(n["repo"], n["id"]): n["label"] for n in reply["nodes"]}
    return {(e["src_repo"], label[(e["src_repo"], e["src"])], e["dst_repo"], label[(e["dst_repo"], e["dst"])], e["kind"],
             e["grain"], e["evidence"]) for e in reply["edges"]}


def rows_of(grain: str) -> list[tuple]:
    return sorted((r.provider, r.consumer, r.key, r.consumer_path, r.provider_path, r.confidence)
                  for r in links().rows if r.grain == grain)


def sql(repo: Path, query: str, *args) -> list[tuple]:
    return read(repo, lambda conn: [tuple(row) for row in conn.execute(query, args)])


CALL_LABELS = ("calls POST /api/orders", "calls Orders/Reserve", "publishes msg:type:OrderPlaced")


# --- continuation (criteria 1, 2 and 6) ---


def test_flow_crosses_over_http_grpc_and_message(shop, capsys):  # criterion 1
    spec = yaml.safe_load((K9D / "expected_flow.yaml").read_text(encoding="utf-8"))
    want = {tuple(edge) for edge in spec["edges"]}
    reply = flow_json(capsys, shop.web)
    assert edge_tuples(reply) == want
    crossing = [e for e in reply["edges"] if e["evidence"] == "declared"]
    assert sorted(e["grain"] for e in crossing) == ["grpc", "http", "message"]
    assert {e["dst_repo"] for e in crossing} == {"backend"} and all(e["confidence"] == "heuristic" for e in crossing)
    assert sorted(i["repo"] for i in reply["indexed"]) == ["", "backend", "contracts"]  # each repository the answer reads
    outline = cli(capsys, shop.web, "flow", ROUTE)[1]
    assert "(heuristic, declared web -> backend)" in outline and "[backend]" in outline


def no_crossing(reply: dict) -> None:
    by_label = {n["label"]: n for n in reply["nodes"]}
    assert all(by_label[label]["leaves"] is True for label in CALL_LABELS)
    assert not [n for n in reply["nodes"] if n["repo"]]
    assert not [e for e in reply["edges"] if e["evidence"] or e["dst_repo"] or e["src_repo"]]
    assert "backend" not in [i["repo"] for i in reply["indexed"]]  # its store was never read


def test_without_the_line_the_flow_stops_at_the_edge(tmp_path, capsys):  # criterion 2
    shop = make_shop(tmp_path, calls=())
    no_crossing(flow_json(capsys, shop.web))
    assert "-> leaves repository" in cli(capsys, shop.web, "flow", ROUTE)[1]
    assert not [r for r in links().rows if r.grain in ("http", "grpc", "message")]  # the rows were never joined either


def outside(capsys, shop: Shop, name: str) -> tuple[str, list[str]]:
    """What `graph impact` and the context pack's "Used outside this repository" group say for `name`'s own files."""
    provider = shop.id(name)
    paths = sorted({r.provider_path for r in links().rows_of(provider)} | {"Orders.cs", "Checkout.cs"})
    code, text = cli(capsys, shop.repos[name], "impact", *[item for path in paths for item in ("--path", path)])
    assert code == 0, text
    gated = graph_links.http_gated(links(), graph_workspace.allowed_calls())
    result = graph_impact.impact(paths, (), gated, provider, commit="a" * 40, off="")
    return text, [line for _, line in graph_lane.impact_block(result, gated, provider).lines]


def test_without_the_line_no_impact_or_context_pack_names_the_other_side(tmp_path, capsys):  # criterion 2
    shop = make_shop(tmp_path / "off", calls=())
    for name, other in (("web", "backend"), ("backend", "web")):
        text, group = outside(capsys, shop, name)
        assert not group, group
        assert other not in text and "message" not in text and "grpc" not in text, text
    declared = make_shop(tmp_path / "on")
    text, group = outside(capsys, declared, "backend")  # the positive control: the same read does name web once declared
    assert group and all("web" in line for line in group), group
    assert "web" in text and "message" in text and "grpc" in text, text


def test_share_none_stops_the_flow(shop, capsys):
    set_pack(shop.backend, pack_text({"enabled": True, "share": "none"}))
    relink()
    no_crossing(flow_json(capsys, shop.web))


def test_a_line_removed_after_the_relink_stops_the_flow_at_once(shop, capsys):
    assert [e for e in flow_json(capsys, shop.web)["edges"] if e["evidence"]]
    write_user(list(shop.repos.values()), graph=True, calls=[])  # no relink: the rows are in the file, the gate is not
    no_crossing(flow_json(capsys, shop.web))


@pytest.fixture
def opener_spy(monkeypatch):
    """The sibling opener and the store open behind it, recorded; a flow inside a run must enter neither."""
    seen = {"entered": [], "opened": []}
    real_siblings, real_open = graph_workspace.siblings, graph_workspace._open

    @contextlib.contextmanager
    def siblings(here):
        seen["entered"].append(here)
        with real_siblings(here) as opener:
            yield opener

    def opened(entry, notes, deadline=None):
        seen["opened"].append(entry.member.id)
        return real_open(entry, notes, deadline)

    monkeypatch.setattr(graph_workspace, "siblings", siblings)
    monkeypatch.setattr(graph_workspace, "_open", opened)
    return seen


def test_inside_a_run_the_flow_does_not_continue(shop, capsys, monkeypatch, opener_spy):  # criterion 6
    outside_run = flow_json(capsys, shop.web)
    assert opener_spy["entered"] == [shop.id("web")] and opener_spy["opened"] == [shop.id("backend")]
    assert any(e["evidence"] == "declared" for e in outside_run["edges"])
    opener_spy["entered"].clear()
    opener_spy["opened"].clear()
    monkeypatch.setenv("AGENTFLOW_RUN", "20261206-0900-x")
    reply = flow_json(capsys, shop.web)
    assert not [e for e in reply["edges"] if e["evidence"] == "declared"] and not [n for n in reply["nodes"] if n["repo"]]
    assert opener_spy == {"entered": [], "opened": []}  # the spy was never entered, and no sibling store was opened
    result = graph_mcp.call_tool(shop.web, None, "graph_flow", {"target": ROUTE, "format": "json", "depth": 8})
    assert result["isError"] is False
    mcp = json.loads(result["content"][0]["text"])
    assert not [e for e in mcp["edges"] if e["evidence"] == "declared"] and not [n for n in mcp["nodes"] if n["repo"]]
    assert opener_spy == {"entered": [], "opened": []}
    monkeypatch.delenv("AGENTFLOW_RUN")
    result = graph_mcp.call_tool(shop.web, None, "graph_flow", {"target": ROUTE, "format": "json", "depth": 8})
    assert [e["grain"] for e in json.loads(result["content"][0]["text"])["edges"] if e["evidence"] == "declared"]
    assert opener_spy["opened"] == [shop.id("backend")]  # and outside a run the same MCP tool does continue


# --- messages (criterion 4) ---

LIBRARY_ROWS = (  # (library, language, the consumer's route key, the file in `backend` that holds it)
    ("MassTransit", "csharp", "msg:type:OrderPlaced", "Consumers/MassTransitConsumer.cs"),
    ("NServiceBus", "csharp", "msg:type:ShipOrder", "Consumers/NServiceBusHandler.cs"),
    ("Azure Service Bus", "csharp", "msg:billing", "Consumers/BillingWorker.cs"),
    ("RabbitMQ", "csharp", "msg:shipping-q", "Consumers/ShippingWorker.cs"),
    ("Kafka", "csharp", "msg:order-results", "Consumers/ResultsStream.cs"),
    ("SQS", "csharp", "msg:audit", "Consumers/AuditQueue.cs"),
    ("Azure Service Bus", "node", "msg:invoices", "worker/azure.ts"),
    ("RabbitMQ", "node", "msg:jobs", "worker/rabbit.ts"),
    ("Kafka", "node", "msg:shipments.v1", "worker/kafka.ts"),
    ("SQS", "node", "msg:audit-js", "worker/sqs.ts"),
    ("NestJS", "node", "msg:prices.changed", "worker/nest.ts"),
)


@pytest.mark.parametrize("library, language, key, path", LIBRARY_ROWS, ids=[f"{r[0]}-{r[1]}" for r in LIBRARY_ROWS])
def test_each_library_consumer_is_a_route_with_handled_by(shop, library, language, key, path):  # criterion 4
    [(route,)] = sql(shop.backend, "SELECT id FROM nodes WHERE kind = 'route' AND path = ? AND id LIKE ?", path, f"%#{key}")
    handlers = sql(shop.backend, "SELECT dst FROM edges WHERE src = ? AND kind = 'handled_by'", route)
    assert handlers, f"{library} ({language}): the consumer {key} has no handled_by edge"
    publishers = sql(shop.backend, "SELECT src, confidence FROM edges WHERE dst = ? AND kind = 'calls'", route)
    assert [(src.split(":symbol:", 1)[1].split("#")[0], confidence) for src, confidence in publishers] == [(path, "heuristic")], (
        f"{library} ({language}): the publish in the same repository has no heuristic calls edge to {key}")


def test_type_name_message_links_only_through_contracts(tmp_path):
    shared = make_shop(tmp_path / "shared")
    [row] = [r for r in rows_of("message") if r[2] == "msg:type:OrderPlaced"]
    assert row == (shared.id("backend"), shared.id("web"), "msg:type:OrderPlaced", "Checkout.cs",
                   "Consumers/MassTransitConsumer.cs", "heuristic")
    assert [r for r in rows_of("module") if r[2].startswith("ns:csharp:Orders.Contracts")]  # the shared package is the proof

    def copy_the_type(dirs: dict[str, Path]) -> None:
        for name in ("web", "backend"):
            for path in dirs[name].rglob("*"):
                if path.suffix in (".cs", ".csproj") and path.is_file():
                    text = path.read_text(encoding="utf-8")
                    path.write_text(re.sub(r"^using Orders\.Contracts;\n|^\s*<PackageReference Include=\"Orders\.Contracts\".*\n",
                                           "", text, flags=re.M), encoding="utf-8")
            (dirs[name] / "OrderPlaced.cs").write_text(
                f"namespace {name.capitalize()};\n\npublic record OrderPlaced(Guid OrderId);\n\npublic record ShipOrder(Guid OrderId);\n",
                encoding="utf-8")

    copied = make_shop(tmp_path / "copied", prepare=copy_the_type)
    keys = {r[2] for r in rows_of("message")}
    assert not {k for k in keys if k.startswith("msg:type:")}, keys  # declared, and still no row for a name-only match
    assert "msg:billing" in keys  # the literal names of the same pair link
    assert links().pairs[(copied.id("backend"), copied.id("web"))].calls is True  # the pair itself was joined
    assert not [r for r in links().rows if r.grain in ("module", "package") and r.provider == copied.id("contracts")
                and r.consumer in (copied.id("web"), copied.id("backend"))]


def test_short_literal_events_links_on_the_declared_pair(shop):
    assert (shop.id("backend"), shop.id("web"), "msg:events", "Messaging/RabbitPublisher.cs", "worker/events.ts",
            "heuristic") in rows_of("message")


def test_a_self_consuming_publisher_still_links_out(tmp_path):
    shop = make_shop(tmp_path, calls=("web -> backend", "backend -> web"))
    backend, web = shop.id("backend"), shop.id("web")
    assert sql(shop.backend, "SELECT path FROM wants WHERE key = 'msgcall:orders.placed'") == [("worker/events.ts",)]
    assert sql(shop.backend, "SELECT path FROM provides WHERE key = 'msg:orders.placed'") == [("worker/events.ts",)]  # it handles it
    assert [r for r in rows_of("message") if r[0] == web] == [
        (web, backend, "msg:orders.placed", "worker/events.ts", "Messaging/KafkaStream.cs", "heuristic")]
    [(route,)] = sql(shop.backend, "SELECT id FROM nodes WHERE kind = 'route' AND id LIKE '%#msg:orders.placed'")
    assert sql(shop.backend, "SELECT confidence FROM edges WHERE dst = ? AND kind = 'calls'", route) == [("heuristic",)]


# --- gRPC (criterion 5) ---


def reserve_edges(capsys, repo: Path) -> set[tuple]:
    return {e for e in edge_tuples(flow_json(capsys, repo)) if "Reserve" in e[1] + e[3]}


def test_grpc_client_and_server_share_one_key(tmp_path, capsys):  # criterion 5
    shop = make_shop(tmp_path)
    [row] = [r for r in rows_of("grpc")]
    assert row == (shop.id("backend"), shop.id("web"), "grpc:shop.Orders/Reserve", "Checkout.cs", "protos/orders.proto", "heuristic")
    assert reserve_edges(capsys, shop.web) == {
        ("", "calls Orders/Reserve", "backend", "route shop.Orders/Reserve", "link", "grpc", "declared"),
        ("backend", "route shop.Orders/Reserve", "backend", "symbol OrdersService.Reserve", "handled_by", "", ""),
        ("", "symbol CheckoutController.Post", "", "calls Orders/Reserve", "grpc", "", "")}
    run_git(shop.backend, "rm", "-q", "protos/orders.proto")
    run_git(shop.backend, "commit", "-q", "-m", "drop the proto")
    build_all()
    relink()
    [row] = [r for r in rows_of("grpc")]
    assert row[2:] == ("grpc:Orders/Reserve", "Checkout.cs", "Orders.cs", "heuristic")  # both meet at the code route's key
    assert ("backend", "route Orders/Reserve", "backend", "symbol OrdersService.Reserve", "handled_by", "", "") in (
        reserve_edges(capsys, shop.web))


# --- the card ---


def test_card_lists_msg_and_grpc_entry_points(shop, capsys):
    code, out = cli(capsys, shop.backend, "card")
    assert code == 0
    assert re.search(r"^entry points: [0-9]+ \(.*\bgrpc [0-9]+\b", out, re.M) and re.search(r"\bmsg [0-9]+\b", out), out
    assert re.search(r"^  msg  \S+  \S+$", out, re.M) and re.search(r"^  grpc  OrdersService  Orders\.cs$", out, re.M), out
    assert "    shop.Orders/Reserve  Orders.cs:" in out or "    shop.Orders/Reserve  protos/orders.proto:" in out
    assert "handler OrdersService.Reserve (exact)" in out
    card = json.loads(cli(capsys, shop.backend, "card", "--json")[1])
    assert card["counts"]["msg"] >= len(LIBRARY_ROWS) and card["counts"]["grpc"] == 1 and card["counts"]["http"] == 1


# --- hostile input and machine detail (criterion 7) ---

LEAKS = {
    "an absolute path": re.compile(r"^/|^[A-Za-z]:\\"),
    "an IPv4 address": re.compile(r"\b\d{1,3}(?:\.\d{1,3}){3}\b"),
    "localhost": re.compile(r"localhost", re.I),
    "a port": re.compile(r":\d{2,5}\b"),
    "a scheme": re.compile(r"://"),
    "an account id": re.compile(r"\b\d{12}\b"),
}
CALL_ID_TAIL = re.compile(r"@[^@\s]+:\d+$")  # a call node's id ends `@<path>:<line>`: that colon is no port's


def leaks_in(value, where: str = "") -> list[str]:
    """Every string in `value` (any depth, a row's fields too) that matches one of the machine-detail patterns."""
    if isinstance(value, dict):
        return [hit for key, item in value.items() if key != "commit" for hit in leaks_in(item, f"{where}.{key}")]
    if isinstance(value, (list, tuple, set)):
        return [hit for item in value for hit in leaks_in(item, where)]
    if dataclasses.is_dataclass(value) and not isinstance(value, type):
        return leaks_in(dataclasses.astuple(value), where)
    if not isinstance(value, str):
        return []
    text = CALL_ID_TAIL.sub("", value)
    return [f"{what} in {where}: {value[:80]!r}" for what, pattern in LEAKS.items() if pattern.search(text)]


def test_the_leak_check_catches_each_pattern():
    for text in ("/home/me/x", "C:\\Users\\me", "10.0.0.7", "LocalHost", "queue.internal:5672", "amqp://u@h", "123456789012"):
        assert leaks_in(text), text
    assert not leaks_in({"commit": "123456789012", "id": "call:POST:/api/orders@Checkout.cs:13", "x": ["Checkout.cs"]})


def test_no_machine_detail_in_the_k9d_store_links_or_answers(tmp_path, capsys):  # criterion 7
    shop = make_shop(tmp_path, calls=("web -> backend", "backend -> web"))
    for name, repo in shop.repos.items():
        dump = read(repo, graph_store.dump)
        for table in ("nodes", "edges", "provides", "wants"):
            if name in ("web", "backend") or table == "nodes":  # contracts and gateway want and provide little
                assert dump[table], f"{name}: the {table} table is empty"
            assert not leaks_in(dump[table], f"{name}.{table}")
    rows = links().rows
    assert {r.grain for r in rows} >= {"package", "module", "proto", "http", "grpc", "message"} - {"proto"}
    assert not leaks_in(rows, "links")
    for repo, target in ((shop.web, ROUTE), (shop.backend, "msg:orders.placed"), (shop.backend, "msg:type:OrderPlaced"),
                         (shop.backend, "grpc:shop.Orders/Reserve"), (shop.web, "msg:orders.placed")):
        assert not leaks_in(flow_json(capsys, repo, target), f"flow {target}")
    assert "123456789012" in (shop.web / "Messaging" / "QueuePublisher.cs").read_text(encoding="utf-8")  # the source has one


# --- what stays as it was ---


def test_frozen_outputs():
    """K9a's expected edges, K9b's and the golden `explain` files are as committed: this slice changed none of them."""
    paths = ["agentflow/tests/fixtures/graph/k9-csharp/expected_edges.yaml", "agentflow/tests/fixtures/graph/k9-node/expected_edges.yaml",
             "agentflow/tests/fixtures/graph/k9b", "agentflow/tests/fixtures/explain/"]
    done = subprocess.run(["git", "diff", "--exit-code", "HEAD", "--", *paths], cwd=REPO_ROOT, capture_output=True, text=True,
                          check=False)
    assert done.returncode == 0, done.stdout[:500]
