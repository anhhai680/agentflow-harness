"""K9e's build half: what the resolver makes of tables, foreign keys, the table-entity join and Prisma calls
(docs/agentflow-issue-131-proposal.md §4). Each fixture is built with the real worker, then its edges are read from the store."""

from __future__ import annotations

import dataclasses
import json
from pathlib import Path
from types import SimpleNamespace

import pytest
from conftest import PYTHON_CONFIG
from test_graph_build import build, commit, make_repo, need_grammars, read, store_of
from test_graph_languages import edges_of

from agentflow import graph_store
from agentflow.config import GraphPolicy, load_config
from agentflow.graph_resolve import entity_key, model_key, snake, table_key

FIXTURES = Path(__file__).parent / "fixtures" / "graph"
OWNERS_AND_STORES = "CREATE TABLE owners (id int);\nCREATE TABLE stores (id int);\n"
DJANGO_HEAD = "from django.db import models\n\n"
PY_ENTITY_ORDER_LINE = DJANGO_HEAD + "class OrderLine(models.Model):\n    pass\n"
PY_ENTITY_TAG = DJANGO_HEAD + "class Tag(models.Model):\n    pass\n"


@pytest.fixture
def cfg():
    return dataclasses.replace(load_config(PYTHON_CONFIG), graph=GraphPolicy(enabled=True))


def fixture_files(name: str) -> dict[str, bytes]:
    root = FIXTURES / name
    return {p.relative_to(root).as_posix(): p.read_bytes() for p in sorted(root.rglob("*")) if p.is_file() and p.name != ".DS_Store"}


def built_repo(tmp_path: Path, cfg, name: str, extra: dict[str, str] | None = None) -> Path:
    need_grammars()
    files = {**fixture_files(name), **{path: text.encode() for path, text in (extra or {}).items()}}
    repo = make_repo(tmp_path, files, name)
    build(repo, cfg, download=False)
    return repo


def built(tmp_path: Path, cfg, name: str, extra: dict[str, str] | None = None):
    """The fixture (and `extra` files), built; its edges `(kind, src, dst, confidence, origin)`."""
    return edges_of(built_repo(tmp_path, cfg, name, extra))


def built_files(tmp_path: Path, cfg, files: dict[str, str], name: str = "files"):
    return built_files_nodes(tmp_path, cfg, files, name)[0]


def built_files_nodes(tmp_path: Path, cfg, files: dict[str, str], name: str = "files"):
    need_grammars()
    repo = make_repo(tmp_path, {path: text.encode() for path, text in files.items()}, name)
    build(repo, cfg, download=False)
    return edges_of(repo), nodes_of(repo)


def nodes_of(repo: Path):
    rows = read(repo, graph_store.dump)["nodes"]
    return [SimpleNamespace(id=r[0], kind=r[1], name=r[2], path=r[3], signature=r[7]) for r in rows]


def name_of(node: str) -> str:
    """The name of a node id `<kind>:<path>#<name>`, as the graph names it."""
    return node.partition("#")[2]


def bare(node: str) -> str:
    name = name_of(node)
    return name.removeprefix("table:")


def has_pairs(edges) -> set[tuple[str, str]]:
    return {(bare(src), bare(dst)) for kind, src, dst, _, _ in edges if kind == "has"}


def confidence(edges, kind: str, src: str, dst: str) -> str:
    found = [c for k, s, d, c, _ in edges if k == kind and bare(s) == src and bare(d) == dst]
    assert len(found) == 1, found
    return found[0]


def stores_rows(edges) -> set[tuple[str, str, str]]:
    return {(name_of(src), "table:" + name_of(dst), c) for kind, src, dst, c, _ in edges if kind == "stores" and dst.startswith("table:")}


def maps_rows(edges) -> set[tuple[str, str, str]]:
    return {(name_of(src), bare(dst), c) for kind, src, dst, c, _ in edges if kind == "maps"}


def tables_of(nodes) -> list[tuple[str, str]]:
    return [(n.name, n.path) for n in nodes if n.kind == "table"]


def built_nodes(repo: Path):
    return nodes_of(repo)


def has_rows(edges) -> set[tuple[str, str, str]]:
    return {(bare(src), bare(dst), c) for kind, src, dst, c, _ in edges if kind == "has"}


PY_ORDER_WITH_LINES_AND_MONEY = DJANGO_HEAD + (
    "class OrderLine(models.Model):\n    pass\n\n\n"
    "class Money:\n    pass\n\n\n"
    "class Order(models.Model):\n    lines: list[OrderLine]\n    total: Money\n")


# --- tables and foreign keys ---


def test_migrations_only_draw_one_has_per_foreign_key(tmp_path, cfg):
    edges = built(tmp_path, cfg, "k9e-sql", {"db/migrations/004_more.sql": OWNERS_AND_STORES})
    assert has_pairs(edges) == {("orders", "customers"), ("order_items", "orders"), ("order_items", "products"),
                                ("carts", "customers"), ("carts", "owners"), ("carts", "stores")}
    assert confidence(edges, "has", "carts", "stores") == "heuristic" and confidence(edges, "has", "orders", "customers") == "exact"
    assert confidence(edges, "has", "carts", "owners") == "exact"


def test_a_table_node_carries_its_model_and_its_file_contains_it(tmp_path, cfg):
    repo = built_repo(tmp_path, cfg, "k9e-prisma")
    tables = {n.name: n for n in nodes_of(repo) if n.kind == "table"}
    assert set(tables) == {"table:orders", "table:Customer"}
    assert (tables["table:orders"].signature, tables["table:Customer"].signature) == ("model Order", "model Customer")
    contained = {name_of(dst) for kind, src, dst, _, _ in edges_of(repo) if kind == "contains" and dst.startswith("table:")}
    assert contained == {"orders", "Customer"}


def test_a_foreign_key_that_matches_no_table_gives_no_edge_and_one_note(tmp_path, cfg):
    need_grammars()
    repo = make_repo(tmp_path, {"db/migrations/1.sql": b"CREATE TABLE a (x int REFERENCES nowhere(id), y int REFERENCES gone(id));"})
    result = build(repo, cfg, download=False)
    assert not [e for e in edges_of(repo) if e[0] == "has"]
    assert [n for n in result.notes if "foreign keys matched no table" in n] == ["db/migrations/1.sql: schema: 2 foreign keys matched no table"]


def test_a_sql_foreign_key_to_a_near_name_is_no_edge_and_one_note(tmp_path, cfg):
    need_grammars()
    repo = make_repo(tmp_path, {"db/migrations/1.sql": b"CREATE TABLE users (id int);\nCREATE TABLE a (u int REFERENCES user(id));"})
    result = build(repo, cfg, download=False)
    assert not [e for e in edges_of(repo) if e[0] == "has"]  # the name rule is for a bare Laravel stem only
    assert [n for n in result.notes if "foreign keys matched no table" in n] == ["db/migrations/1.sql: schema: 1 foreign keys matched no table"]


# --- the Prisma schema and its client calls ---


def test_the_prisma_schema_draws_its_relation_and_the_call_stores(tmp_path, cfg):
    edges = built(tmp_path, cfg, "k9e-prisma")
    assert has_pairs(edges) == {("orders", "Customer")}
    assert ("OrdersService.list", "table:orders", "exact") in stores_rows(edges)


def test_a_prisma_call_on_two_tables_of_one_model_is_heuristic(tmp_path, cfg):
    schema = "model Order {\n  id Int @id\n  @@map(\"orders\")\n}\nmodel Order {\n  id Int @id\n  @@map(\"orders_b\")\n}\n"
    edges = built_files(tmp_path, cfg, {"prisma/other.prisma": schema,
                                        "src/s.ts": 'import { PrismaClient } from "@prisma/client";\n'
                                                    "const prisma = new PrismaClient();\n"
                                                    "export function list() { return prisma.order.findMany(); }\n"})
    assert stores_rows(edges) == {("list", "table:orders", "heuristic"), ("list", "table:orders_b", "heuristic")}


def test_a_prisma_call_on_an_unknown_model_gives_no_edge(tmp_path, cfg):
    edges = built_files(tmp_path, cfg, {"prisma/schema.prisma": "model Order {\n  id Int @id\n}\n",
                                        "src/s.ts": 'import { PrismaClient } from "@prisma/client";\n'
                                                    "const prisma = new PrismaClient();\n"
                                                    "export function list() { return prisma.invoice.findMany(); }\n"})
    assert stores_rows(edges) == set()


# --- the join of a table and an entity ---


def test_written_join_is_exact_convention_heuristic_two_candidates_none(tmp_path, cfg):
    edges = built(tmp_path, cfg, "k9e-efcore")  # Invoice has [Table]; Payment joins Payments by the model name
    assert maps_rows(edges) >= {("Invoice", "Invoices", "exact"), ("Payment", "Payments", "exact")}
    conv = built_files(tmp_path, cfg, {"db/migrations/1.sql": "CREATE TABLE order_lines (id int);",
                                       "app/models.py": PY_ENTITY_ORDER_LINE}, "conv")
    assert maps_rows(conv) == {("OrderLine", "order_lines", "heuristic")}
    two = built_files(tmp_path, cfg, {"db/migrations/1.sql": "CREATE TABLE tag (id int); CREATE TABLE tags (id int);",
                                              "app/models.py": PY_ENTITY_TAG}, "two")
    assert maps_rows(two) == set()


def test_a_table_wire_joins_exactly_and_skips_the_convention(tmp_path, cfg):
    edges = built_files(tmp_path, cfg, {"db/migrations/1.sql": "CREATE TABLE audit_log (id int); CREATE TABLE orders (id int);",
                                        "app/models.py": DJANGO_HEAD + "class Order(models.Model):\n    pass\n",
                                        "app/audit.py": "from sqlalchemy.orm import Mapped\n"
                                                        "class Audit(Base):\n    __tablename__ = 'audit_log'\n"})
    assert maps_rows(edges) == {("Audit", "audit_log", "exact"), ("Order", "orders", "heuristic")}


def test_a_model_name_shared_by_two_classes_joins_nothing(tmp_path, cfg):
    schema = "model Order {\n  id Int @id\n}\n"
    edges = built_files(tmp_path, cfg, {"prisma/schema.prisma": schema,
                                        "a/Order.cs": "namespace A { public class Order {} }",
                                        "b/Order.cs": "namespace B { public class Order {} }"})
    assert maps_rows(edges) == set()


# --- identity across files and builds ---


def test_one_table_node_per_name_across_files_and_case(tmp_path, cfg):
    edges, nodes = built_files_nodes(tmp_path, cfg, {
        "db/migrations/001.sql": "CREATE TABLE orders (id int);",
        "db/migrations/007.sql": "CREATE TABLE Orders (id int); CREATE TABLE lines (o int REFERENCES ORDERS(id));"})
    assert [(name, path) for name, path in tables_of(nodes) if name.lower() == "table:orders"] == [("table:orders", "db/migrations/001.sql")]
    assert has_pairs(edges) == {("lines", "orders")}


def test_deleting_the_first_definition_moves_the_table_on_rebuild(tmp_path, cfg):
    need_grammars()
    repo = make_repo(tmp_path, {"db/migrations/001.sql": b"CREATE TABLE orders (id int);",
                                "db/migrations/007.sql": b"CREATE TABLE Orders (id int);",
                                "db/migrations/008.sql": b"CREATE TABLE lines (o int REFERENCES orders(id));"})
    build(repo, cfg, download=False)
    assert set(tables_of(nodes_of(repo))) == {("table:lines", "db/migrations/008.sql"), ("table:orders", "db/migrations/001.sql")}
    commit(repo, {"db/migrations/001.sql": None})
    result = build(repo, cfg, download=False)
    assert not result.full
    assert set(tables_of(nodes_of(repo))) == {("table:lines", "db/migrations/008.sql"), ("table:Orders", "db/migrations/007.sql")}
    assert has_pairs(edges_of(repo)) == {("lines", "Orders")}
    assert [(kind, src) for kind, src, dst, _, _ in edges_of(repo) if dst == "table:db/migrations/007.sql#Orders" and kind == "has"] == [
        ("has", "table:db/migrations/008.sql#lines")]


def test_table_keys_never_reach_the_offer_or_the_ask(tmp_path, cfg):
    repo = built_repo(tmp_path, cfg, "k9e-sql")
    conn = graph_store.open_read(store_of(repo))
    try:
        provided = {row[0] for row in conn.execute("SELECT key FROM provides")}
        wanted = {row[0] for row in conn.execute("SELECT key FROM wants")}
        offered = json.dumps(dataclasses.asdict(graph_store.offer(conn, "r")))
        asked = json.dumps(dataclasses.asdict(graph_store.ask(conn, "r")))
    finally:
        conn.close()
    assert any(k.startswith("tbl:") for k in provided) and any(k.startswith("tbl:") for k in wanted)  # the keys exist
    for prefix in ("tbl:", "tblmodel:", "entname:"):
        assert prefix not in offered and prefix not in asked


# --- entities and client state ---


def test_the_front_end_draws_state_nodes_with_has(tmp_path, cfg):
    repo = built_repo(tmp_path, cfg, "k9e-front")
    edges = edges_of(repo)
    nodes = built_nodes(repo)
    assert {n.name for n in nodes if n.kind == "state"} == {"cartSlice", "useCart", "useUserStore", "ordersFeature", "useLegacy"}
    rows = has_rows(edges)
    assert {("cartSlice", "CartState", "exact"), ("cartSlice", "CartLine", "exact")} <= rows
    assert not [r for r in rows if r[0] == "useLegacy"]
    assert {"cartSlice", "useCart"} <= {n.name for n in nodes if n.kind == "symbol"}  # the store's symbol twin stays
    contained = {name_of(dst) for kind, src, dst, _, _ in edges if kind == "contains" and dst.startswith("state:")}
    assert contained == {"cartSlice", "useCart", "useUserStore", "ordersFeature", "useLegacy"}


def test_entity_has_entity_and_not_a_value_object(tmp_path, cfg):
    edges = built_files(tmp_path, cfg, {"app/models.py": PY_ORDER_WITH_LINES_AND_MONEY})
    assert has_rows(edges) == {("Order", "OrderLine", "exact")}  # `Money` is no entity: a value object gives nothing


def test_a_collection_of_entities_gives_has_in_csharp(tmp_path, cfg):
    edges = built_files(tmp_path, cfg, {
        "Models/OrderLine.cs": 'using System.ComponentModel.DataAnnotations.Schema;\n[Table("order_lines")]\npublic class OrderLine { }\n',
        "Models/Order.cs": ('using System.Collections.Generic;\nusing System.ComponentModel.DataAnnotations.Schema;\n'
                            '[Table("orders")]\npublic class Order { public List<OrderLine> Lines { get; set; } }\n')})
    assert has_rows(edges) >= {("Order", "OrderLine", "exact")}


# --- the pure helpers ---


def test_snake():
    assert [snake(n) for n in ("OrderItem", "HTTPLog", "order")] == ["order_item", "http_log", "order"]


def test_the_keys_are_lowercased():
    assert (table_key("Orders"), model_key("OrderItem"), entity_key("Order")) == ("tbl:orders", "tblmodel:orderitem", "entname:order")
