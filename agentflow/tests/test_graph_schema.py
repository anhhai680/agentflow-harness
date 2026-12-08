"""K9e: the schema reader: SQL migrations, Laravel migrations, Prisma models and the EF Core snapshot body."""

from __future__ import annotations

import dataclasses
import json
import random
import re
from pathlib import Path

import pytest

from agentflow.graph_model import MAX_NOTES, TABLE_NAME, TABLES_MAX, check_facts, to_json
from agentflow.graph_schema import SCHEMA_DEPTH_MAX, SCHEMA_STATEMENT_MAX, TOKENS_MAX, extract, snapshot

FIXTURES = Path(__file__).parent / "fixtures" / "graph"
FIXTURE_SCHEMA_FILES = (
    "k9e-sql/db/migrations/001_init.sql",
    "k9e-sql/db/migrations/002_items.sql",
    "k9e-sql/db/migrations/003_drop.sql",
    "k9e-sql/database/migrations/2026_01_01_create_carts.php",
    "k9e-sql/database/migrations/2026_01_02_add_lines.php",
    "k9e-prisma/prisma/schema.prisma",
)


def facts_of(rel):
    """Read one fixture file and run `extract` on it, under the path it would have in a repository."""
    path = FIXTURES / rel
    return extract(rel.split("/", 1)[1], path.read_text(encoding="utf-8"))


def pairs(facts):
    return {(k.src, k.dst) for k in facts.fks}


def test_sql_tables_and_every_fk_form():
    a, b = facts_of("k9e-sql/db/migrations/001_init.sql"), facts_of("k9e-sql/db/migrations/002_items.sql")
    assert [t.name for t in a.tables] == ["customers", "orders"]
    assert pairs(a) == {("orders", "customers")}
    assert [t.name for t in b.tables] == ["order_items", "products"]  # [dbo]. is dropped
    assert pairs(b) == {("order_items", "orders"), ("order_items", "products")}
    assert a.lang == "schema" and b.lang == "schema"


def test_a_statements_line_is_where_it_starts():
    a = facts_of("k9e-sql/db/migrations/001_init.sql")
    assert [(t.name, t.line) for t in a.tables] == [("customers", 2), ("orders", 8)]
    assert [(k.dst, k.line) for k in a.fks] == [("customers", 10)]  # the REFERENCES clause's own line


def test_a_drop_is_ignored():
    f = facts_of("k9e-sql/db/migrations/003_drop.sql")
    assert f.tables == () and f.fks == ()


def test_laravel_create_table_and_constrained():
    c = facts_of("k9e-sql/database/migrations/2026_01_01_create_carts.php")
    d = facts_of("k9e-sql/database/migrations/2026_01_02_add_lines.php")
    assert [t.name for t in c.tables] == ["carts"]  # a commented-out Schema::create is no table
    assert pairs(c) == {("carts", "customers")}
    assert d.tables == ()  # Schema::table alters, it creates nothing
    assert pairs(d) == {("carts", "owners"), ("carts", "store")}  # a bare constrained(): the column's stem


def test_prisma_models_map_and_one_edge_per_relation():
    p = facts_of("k9e-prisma/prisma/schema.prisma")
    assert {(t.name, t.model) for t in p.tables} == {("orders", "Order"), ("Customer", "Customer")}
    assert [(k.src, k.dst) for k in p.fks] == [("Order", "Customer")]
    assert [(k.line) for k in p.fks] == [10]


def test_sql_comments_dollar_blocks_and_strings_give_no_table():
    text = ("-- CREATE TABLE a (x int);\n/* CREATE TABLE b (x int); */\n"
            "DO $$ BEGIN CREATE TABLE c (x int); END $$;\nINSERT INTO t VALUES ('CREATE TABLE d (x int);');\n"
            "CREATE INDEX i ON t (x);\nCREATE VIEW v AS SELECT 1;\nCREATE TABLE real_one (x int);")
    f = extract("db/migrations/9.sql", text)
    assert [t.name for t in f.tables] == ["real_one"]
    assert f.tables[0].line == 7  # comments, a dollar block and a string keep their lines


def test_sql_variants_of_create_and_alter():
    text = ("create temporary table if not exists `a` (x int);\n"
            "CREATE TABLE public . b (x int, y int REFERENCES  public.\"a\" (x));\n"
            "ALTER TABLE ONLY public.b ADD CONSTRAINT k FOREIGN KEY (x) REFERENCES [dbo].[c](id);\n"
            "ALTER TABLE IF EXISTS d ADD COLUMN z int;\n")
    f = extract("migrations/x.sql", text)
    assert [t.name for t in f.tables] == ["a", "b"]
    assert pairs(f) == {("b", "a"), ("b", "c")}


@pytest.mark.parametrize("name,note", [
    ("big.sql", f"schema: 1 statements over {SCHEMA_STATEMENT_MAX} bytes skipped"),
    ("nested.sql", f"schema: 1 statements nested past {SCHEMA_DEPTH_MAX} skipped"),
    ("names.sql", "schema: 3 names outside the name rule dropped")])
def test_hostile_files_are_bounded_and_noted(name, note, tmp_path):
    if name == "big.sql":  # 70 000 bytes: too big to keep in the repository, so it is built here
        text = "CREATE TABLE a_big_one (" + ", ".join(f"c{i} int" for i in range(9000)) + ");\nCREATE TABLE after_it (x int);\n"
        assert len(text) > 70_000
        f = extract("migrations/big.sql", text)
        assert [t.name for t in f.tables] == ["after_it"]
    else:
        f = facts_of(f"k9e-hostile/migrations/{name}")
    assert note in f.notes and all(TABLE_NAME.fullmatch(t.name) for t in f.tables)
    if name == "names.sql":
        assert [t.name for t in f.tables] == ["fine_one"]
    if name == "nested.sql":
        assert [t.name for t in f.tables] == ["shallow_one"]


def test_a_statement_of_exactly_the_cap_is_kept():
    pad = "x" * (SCHEMA_STATEMENT_MAX - len("CREATE TABLE t (") - len(");"))  # the `;` that ends it is the last byte
    f = extract("migrations/a.sql", "CREATE TABLE t (" + pad + ");")
    assert [t.name for t in f.tables] == ["t"] and not f.notes
    g = extract("migrations/a.sql", "CREATE TABLE t (" + pad + "x);")
    assert g.tables == () and len(g.notes) == 1


def test_an_unterminated_quote_ends_the_scan_without_raising():
    f = facts_of("k9e-hostile/migrations/unterminated.sql")
    assert [t.name for t in f.tables] == ["early"]
    assert "schema: unterminated quote or comment" in f.notes and len(f.notes) <= MAX_NOTES


@pytest.mark.parametrize("text", ["CREATE TABLE a (x /* never closed", "DO $tag$ CREATE TABLE a (x int);", 'CREATE TABLE "a'])
def test_every_unterminated_form_ends_the_scan(text):
    f = extract("migrations/x.sql", "CREATE TABLE ok (x int);\n" + text)
    assert [t.name for t in f.tables] == ["ok"] and "schema: unterminated quote or comment" in f.notes


def test_tables_and_foreign_keys_are_cut_at_their_caps():
    text = "".join(f"CREATE TABLE t{i} (x int REFERENCES t{i + 1}(x));\n" for i in range(TABLES_MAX + 5))
    f = extract("migrations/x.sql", text)
    assert len(f.tables) == TABLES_MAX and any("tables cut" in n for n in f.notes)
    assert len(f.fks) == TABLES_MAX + 5 and len({(k.src, k.dst) for k in f.fks}) == len(f.fks)


def test_a_duplicate_foreign_key_keeps_the_first_line():
    f = extract("migrations/x.sql", "CREATE TABLE a (x int REFERENCES b(id));\n\nALTER TABLE a ADD FOREIGN KEY (x) REFERENCES b(id);\n")
    assert [(k.src, k.dst, k.line) for k in f.fks] == [("a", "b", 1)]


def test_no_type_comment_or_literal_is_kept():
    for rel in FIXTURE_SCHEMA_FILES:
        dumped = json.dumps(dataclasses.asdict(facts_of(rel)))
        assert not re.search(r"(?i)varchar|int\b|default|comment|'|--|/\*|anonymous|fine; really", dumped), rel


def test_a_file_with_another_extension_gives_nothing():
    f = extract("db/migrations/x.txt", "CREATE TABLE a (x int);")
    assert f.lang == "schema" and f.tables == () and f.fks == ()


def test_bytes_are_read_as_utf8_with_a_bom_and_bad_bytes_replaced():
    f = extract("migrations/x.sql", b"\xef\xbb\xbfCREATE TABLE a (x int); -- \xff\xfe\nCREATE TABLE b (y int);")
    assert [t.name for t in f.tables] == ["a", "b"]


EF_SNAPSHOT = '''
modelBuilder.HasAnnotation("ProductVersion", "8.0.0");

modelBuilder.Entity("Shop.Data.Order", b =>
    {
        b.Property<int>("Id").ValueGeneratedOnAdd().HasColumnType("int");
        b.HasKey("Id");
        // b.ToTable("ghost");
        b.ToTable("orders");
    });

modelBuilder.Entity("Shop.Data.Customer", b =>
    {
        b.HasKey("Id");
        b.ToTable("Customers", "dbo");
    });

modelBuilder.Entity("Shop.Data.Loose", b =>
    {
        b.HasKey("Id");
    });

modelBuilder.Entity("Shop.Data.Order", b =>
    {
        b.HasOne("Shop.Data.Customer", "Customer")
            .WithMany("Orders")
            .HasForeignKey("CustomerId")
            .OnDelete(DeleteBehavior.Cascade);
        b.Navigation("Customer");
    });

modelBuilder.Entity("Shop.Data.Customer", b =>
    {
        b.HasMany("Shop.Data.Address", "Addresses")
            .WithOne("Owner")
            .HasForeignKey("OwnerId");
    });
'''


def test_snapshot_reads_entities_to_table_and_both_relation_directions():
    s = snapshot(EF_SNAPSHOT)
    assert {(t.name, t.model) for t in s.tables} == {("orders", "Order"), ("Customers", "Customer")}
    assert {(k.src, k.dst) for k in s.fks} == {("Order", "Customer"), ("Address", "Customer")}
    assert s.notes == ("schema: 1 entities with no table skipped",)
    order = next(t for t in s.tables if t.model == "Order")
    assert order.line == EF_SNAPSHOT[: EF_SNAPSHOT.index('b.ToTable("orders")')].count("\n") + 1


def test_snapshot_of_nothing_or_junk_is_empty():
    for text in ("", "modelBuilder.Entity(", 'modelBuilder.Entity("', "}}}{{{;;;((("):
        s = snapshot(text)
        assert s.tables == () and s.fks == ()


def test_any_text_never_raises():
    rng = random.Random(131)
    alphabet = ["CREATE TABLE ", "ALTER TABLE ", "REFERENCES ", "Schema::create(", "->foreign(", "->constrained(", "model ", "@relation(",
                "modelBuilder.Entity(", ".HasOne(", ".HasForeignKey(", "'", '"', "`", "[", "]", "(", ")", "{", "}", ";", "$$", "$a$", "--",
                "/*", "*/", "//", "#", "\\", "\n", " ", "a", "B_1", "fields:", "@@map(", "ToTable("]
    for _ in range(2000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 60)))
        for path in ("migrations/x.sql", "p/schema.prisma", "database/migrations/x.php"):
            f = extract(path, text)
            assert check_facts(json.loads(json.dumps(to_json(f))), "schema", text.count("\n") + 1) == f, (path, text)
        snapshot(text)
    raw = bytes(rng.randrange(256) for _ in range(4000))
    assert extract("migrations/x.sql", raw).lang == "schema"


def test_a_deeply_unbalanced_file_is_linear():
    text = "CREATE TABLE a (" * 40_000 + "x" * 100_000
    assert extract("migrations/x.sql", text).tables == ()
    assert extract("database/migrations/x.php", "Schema::create('a', " * 20_000).tables == ()
    assert extract("p/schema.prisma", "model A {" * 20_000).tables == ()


def test_a_file_of_nothing_but_separators_stops_at_the_token_cap():
    f = extract("migrations/x.sql", "CREATE TABLE kept (x int);" + ";" * (TOKENS_MAX + 10))
    assert [t.name for t in f.tables] == ["kept"] and f"schema: scan stopped after {TOKENS_MAX} tokens" in f.notes
    g = extract("migrations/x.sql", "CREATE TABLE kept (x int);" + "[" * 100_000 + "CREATE TABLE after_them (x int);")
    assert [t.name for t in g.tables] == ["kept"] or [t.name for t in g.tables] == ["kept", "after_them"]


def test_a_square_bracket_name_is_read_and_one_outside_the_rule_is_counted():
    f = extract("migrations/x.sql", "CREATE TABLE [my table] (x int);\nCREATE TABLE [dbo].[ok] (x int);\nCREATE TABLE [[a]] (x int);")
    assert [t.name for t in f.tables] == ["ok"] and "schema: 2 names outside the name rule dropped" in f.notes  # `[my table]` and `[[a]` (inner `[a`)


def test_double_quoted_laravel_names_and_a_named_prisma_map():
    php = 'Schema::create("lines", function ($t) { $t->foreignId("cart_id")->constrained(table: "carts"); });'
    f = extract("database/migrations/x.php", php)
    assert [t.name for t in f.tables] == ["lines"] and pairs(f) == {("lines", "carts")}
    prisma = 'model Line {\n  cart Cart @relation(\n    fields: [cartId],\n    references: [id]\n  )\n  @@map(name: "lines")\n}\n'
    g = extract("prisma/schema.prisma", prisma)
    assert [(t.name, t.model) for t in g.tables] == [("lines", "Line")] and [(k.src, k.dst, k.line) for k in g.fks] == [("Line", "Cart", 2)]


def test_extract_passes_check_facts():
    for rel in FIXTURE_SCHEMA_FILES:
        f = facts_of(rel)
        text = (FIXTURES / rel).read_text(encoding="utf-8")
        assert check_facts(json.loads(json.dumps(to_json(f))), "schema", text.count("\n") + 1) == f, rel
