# Knowledge graph K9e (the domain map, module collapse and the schema reader) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Give the index a domain picture. A stdlib schema reader and client-state readers produce `table` and
`state` nodes, joined by `has` and `maps` edges. The new `domain` view draws them on the dashboard, the CLI and MCP. The
`module` view gains a collapsed form with Expand and a cut by degree.

**Architecture:** Facts first, views after (Amendment 9). The worker gains `graph_schema.py` (SQL, Prisma, Laravel and,
through the C# walker, EF Core snapshots) and three new `Facts` fields. The tree-sitter walkers gain `table` wires,
Prisma `query` wires and `State` facts. `graph_resolve.py` turns them into `table` and `state` nodes and `has`, `maps`
and `stores` edges, using index keys so a delta build re-resolves the files that depend on a table. `graph_walk.py` gains
`domain()`, the collapsed `module(..., expand=)` and one shared cut by degree. `graph_diagram.as_json` gains the
always-present `source` and `why` keys and `dir` attrs. `graph_view`, `graph_choices`, `flow.py`, `graph_mcp` and the two
dashboard scripts expose them.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (engine), tree-sitter only inside the worker (pins unchanged), SQLite
through `graph_store`, plain browser JS, pytest, `node` for the JS tests.

**Spec:** `docs/agentflow-issue-131-proposal.md` (K9e slice of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`).
Read its §1 to §11, Amendments 1 to 9 and Decisions 1 to 12 beside this plan. Use `security-and-hardening` for Tasks 2, 3, 4,
9 and 10 (untrusted repository bytes; browser input). Ask the `security-auditor` agent to review Task 2 and Task 9. Use
`frontend-ui-engineering` for Task 12.

## Global Constraints

- Engine imports stay stdlib + `pyyaml>=6`. `graph_schema.py` is stdlib only. The worker's tree-sitter pins and `graph_worker.py.lock` do not change.
- No config key. Playbook §14 and `config_edit.py` do not change.
- No project strings in engine files (`test_portability.py`). The golden `agentflow/tests/fixtures/explain/*.txt` never change.
- `graph_model.SCHEMA_VERSION` stays 2. The new stored kinds are exactly: node kinds `table` and `state`, and edge kinds `has` and `maps`. `reaches` and `dir` are view-only, like `link` and `repo`.
- Versions: `EXTRACTOR_VERSIONS` gains `"schema": "1"`; `csharp` → `"5"`; `typescript`, `tsx`, `javascript` → `"6"`; `python` → `"5"`. `COARSE_VERSION` stays `"c1"`.
- Caps: `TABLES_MAX = 1000`, `FKS_MAX = 4000`, `STATES_MAX = 200`, `STATE_TYPES_MAX = 20`, `SCHEMA_STATEMENT_MAX = 65_536`, `SCHEMA_DEPTH_MAX = 16`, `EXPAND_MAX = 8`, `RELATIONS_MAX = 20`, `DOMAIN_DEPTH = 4`. The name rule is `TABLE_NAME = [A-Za-z_][A-Za-z0-9_]{0,63}`.
- Stored from schema bytes: table and model names and foreign-key ends only. Never a column type, default, comment, string literal, SQL text or connection string. Nothing is executed, evaluated, included, imported or fetched.
- A convention join and every edge with several targets is `heuristic`.
- An answer to a request that sends no new parameter is unchanged, except for `source: ""` and `why: []` on every node. Every CLI call without `--expand` or `domain` prints what it printed before, apart from those two `--json` keys. MCP calls with no new argument behave the same, except that a `module` call with no target now draws the whole repository.
- Refusal texts are copied word for word from spec §7, §8 and §9. No text echoes a browser, CLI or MCP value. A target or `expand` value is only ever a store lookup, never opened as a path.
- Every label passes `graph_diagram.clean`. Every key passes `SAFE_ID` or is `""`. `repo:` and `link:` keys never reach the browser. A `dir` node's `attrs.path` is the only path text that is not a cluster label (Decision 12).
- `graph.js` and `graph_map.js` keep the `innerHTML` scan green: they never use `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(` or `new Function`.
- `table` and `state` nodes go into no prompt: `graph card`, the context pack, the impact groups and the PR body read no new kind. They never enter `graph_store.offer`, `ask` or `link_digest`.
- The run never writes `backlog.yml` (Amendment 1).
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task. Agents never commit. Each task ends with lint and its tests, and the runner commits.

## Review Focus

1. **A real migrations folder full of dialect noise** (`CREATE INDEX`, `CREATE VIEW`, `DO $$ ... $$` blocks, `--` and `/* */` comments holding `CREATE TABLE`, `E'...'` strings with semicolons). Only real `CREATE TABLE` and FK statements may give facts, and a dollar-quoted block or a comment must not become a table. Task 2 test: `test_sql_comments_dollar_blocks_and_strings_give_no_table`.
2. **The same table defined in two migrations, in different case** (`orders` in `001.sql`, `Orders` in `007.sql`). One `table` node in the first file by path order. The second file adds only its foreign keys, and FKs that name either spelling join it. Task 5 test: `test_one_table_node_per_name_across_files_and_case`.
3. **A delta build after the defining migration is deleted.** The table node must move to the next file that defines it, and the `has` and `maps` edges made in other files must follow, through the `tbl:` keys those files want. Task 5 test: `test_deleting_the_first_definition_moves_the_table_on_rebuild`.
4. **An `expand` value with an odd shape** (`a//b/`, `./a/`, `a/../b/`, `%2e%2e/`, a trailing-slash-less `a`, a lone surrogate, 513 characters). Each is refused with the one fixed text and nothing echoed, before any store opens. `a` and `a/` are the same value. Task 9 test: `test_expand_shapes_are_refused_or_normalised`.
5. **A domain target that is a plain class** (a DTO with no `stores`, `has` or `maps` edge, the name of a file, or a route key). Each gives 404 `no such entity in the index` and never `no such target ...: <text>`. Task 8 test: `test_non_entity_targets_are_the_fixed_missing`, Task 9 test: `test_domain_missing_is_the_fixed_404`.

---

## File Structure

| File | Responsibility | Interface (new or changed) | Imported by |
|---|---|---|---|
| `agentflow/graph_model.py` (modify) | kinds, records, caps, `check_facts`, versions | `Table`, `ForeignKey`, `State`; `Facts.tables/fks/states`; `TABLE_NAME`; the caps; `WIRE_HOWS` + `"table"` | every graph module |
| `agentflow/graph_schema.py` (create, worker, stdlib) | the statement scanner and the SQL, Prisma, Laravel and EF snapshot readers | `extract(path: str, text: str) -> Facts`; `snapshot(text: str) -> Snapshot`; `Snapshot(tables, fks, notes)`; `SCHEMA_STATEMENT_MAX`, `SCHEMA_DEPTH_MAX` | `graph_worker`, `graph_syntax_csharp` |
| `agentflow/graph_select.py` (modify) | routes the `schema` language by name | `language(path)` returns `"schema"` for the three file families; `LANGUAGES` gains it | `graph_build`, `graph_choices` |
| `agentflow/graph_worker.py` (modify) | sends `schema` files to `graph_schema.extract`; its import allow list gains `graph_schema` | — | `graph_parse` |
| `agentflow/graph_syntax_csharp.py`, `agentflow/graph_bind_csharp.py` (modify) | the snapshot hook; `[Table("t")]` wires | facts of a `*ModelSnapshot.cs` carry `tables`/`fks` | worker |
| `agentflow/graph_bind_python.py` (modify) | `__tablename__ = "t"` table wires | — | `graph_python` |
| `agentflow/graph_bind.py` (modify) | the client-state, Prisma and ORM-table name tables | `STATE_FACTORIES`, `PRISMA_OPS`, `PRISMA_MODULE`, `TABLE_ATTRIBUTES`, `TABLE_DECORATORS` | the bind readers |
| `agentflow/graph_bind_script.py` (modify), `agentflow/graph_syntax.py` (modify) | state facts, Prisma query wires, `@Entity("t")` wires; puts `states` in `Facts` | `states(walk, root, imports) -> tuple[list[State], dict[str, int]]` | `graph_syntax` |
| `agentflow/graph_resolve.py` (modify) | `table`/`state` nodes, `has` (FK, entity, state), `maps`, Prisma `stores`; the index keys | `table_key(name)`, `model_key(name)`, `entity_key(name)` (`tbl:`, `tblmodel:`, `entname:`, lowercased), in `provided`/`wanted` | `graph_build` |
| `agentflow/graph_store.py` (modify) | one read for the domain walk | `edges_of(conn, kind: str, cap: int) -> tuple[list[Edge], int]` | `graph_walk`, `graph_choices`, `graph_view` |
| `agentflow/graph_walk.py` (modify) | `domain()`, the collapsed `module`, the shared cut, `DNode.source`, `Subgraph.attrs/dropped` | see Tasks 7 and 8 | `graph_view`, `flow`, `graph_choices` |
| `agentflow/graph_diagram.py` (modify) | `CLICKABLE` + `table`/`state`, `dir` attrs, `source`/`why` keys, clusters' `more` from `dropped` | `DIR_ATTRS`; `Diagram.attrs`; `as_json` unchanged signature | `graph_view`, `flow`, `graph_mcp` |
| `agentflow/graph_view.py` (modify) | the new parameters and refusals, `relations`, `list=entities`'s checks | `Params.expand: tuple[str, ...]`, `Params.why: bool`; `RELATIONS_MAX` | `dashboard` |
| `agentflow/graph_choices.py` (modify, pure) | the `entities` list | `LISTS` + `"entities"` | `graph_view` |
| `agentflow/flow.py`, `agentflow/graph_mcp.py` (modify) | `graph diagram domain`, `--expand`, `--why`; MCP `view: domain`, `expand`, `why` | spec §9 | — |
| `agentflow/dashboard_ui/graph.js`, `graph_map.js` (modify) | the Domain tab, pickers, Why, Colour by source, (whole repository), dir Expand, relations, cap line | `GRAPH_VIEWS` + `"domain"`, `GRAPH_COLOURS` + `"source"`, `EXPAND_MAX = 8` | `run.js` |
| `agentflow/tests/fixtures/graph/k9e-sql`, `k9e-prisma`, `k9e-front`, `k9e-efcore`, `k9e-hostile` (create) | synthetic fixtures, invented names | — | tests |
| tests | `test_graph_model.py`, `test_graph_schema.py` (new), `test_graph_select.py`, `test_graph_syntax_csharp.py`, `test_graph_python_k9c.py`, `test_graph_syntax_node.py`, `test_graph_domain_k9e.py` (new), `test_graph_walk.py`, `test_graph_diagram.py`, `test_graph_view.py`, `test_graph_choices.py`, `test_graph_cli.py`, `test_graph_mcp.py`, `test_dashboard_js.py`, `test_graph_map_js.py`, `test_graph_store.py` | — | — |

**The index keys (an internal design that no route shows).** A file whose facts hold a `Table` provides `tbl:<name
lowercased>` and, when `model` is set, `tblmodel:<model lowercased>`. A file with an `entity` or `table` wire on a class
provides `entname:<class short name lowercased>`. A file wants the `tbl:`/`tblmodel:` keys its FK ends, `table` wires,
Prisma wires and convention candidates name, and the `entname:` key of each `table` model it defines. So the build's
existing delta wave re-resolves every file whose join or edge depends on another file's table. Table identity is
case-insensitive. The node's spelling is the one written in the first defining file by path order. None of these
prefixes is in `graph_store`'s offer, ask or digest allow lists, so cross-repository links are unchanged (Task 5 pins it).

Test command prefix used below: `uv run --no-project --with pyyaml --with pytest pytest` … `--import-mode=prepend -q`.
Tests that run the real worker on a fixture use `test_graph_build`'s `build`, `make_repo`, `need_grammars` and `read`
helpers, as `test_graph_k9_node.py` does.

---

### Task 1: The model: kinds, records, caps, checks and versions

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_model.py` (kinds at 21–27, versions at 29–45, `WIRE_HOWS` at 53, caps at 63–69, `Facts` at 190, `check_facts` at 638)
- Test: `agentflow/tests/test_graph_model.py`

**Interfaces:**
- Produces:
  - `NODE_KINDS` + `("table", "state")`; `EDGE_KINDS` + `("has", "maps")`; `WIRE_HOWS` + `("table",)`; `LANGUAGES` + `"schema"`.
  - `@dataclass(frozen=True) Table(name: str, line: int, model: str)`, `ForeignKey(src: str, dst: str, line: int)`, `State(name: str, line: int, types: tuple[str, ...])`.
  - `Facts` gains trailing fields `tables: tuple[Table, ...] = ()`, `fks: tuple[ForeignKey, ...] = ()`, `states: tuple[State, ...] = ()`. `LATE_FIELDS` gains `"tables", "fks", "states"`.
  - `TABLE_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9_]{0,63}")`, `TABLES_MAX = 1000`, `FKS_MAX = 4000`, `STATES_MAX = 200`, `STATE_TYPES_MAX = 20`.

- [x] **Step 1: Write the failing tests** in `test_graph_model.py` (reuse its raw-facts builder; call it `raw(**fields)` below):

```python
def test_k9e_kinds_and_versions():
    assert {"table", "state"} <= set(NODE_KINDS) and {"has", "maps"} <= set(EDGE_KINDS)
    assert "table" in WIRE_HOWS and "schema" in LANGUAGES and SCHEMA_VERSION == 2
    assert EXTRACTOR_VERSIONS["schema"] == "1" and EXTRACTOR_VERSIONS["csharp"] == "5" and EXTRACTOR_VERSIONS["python"] == "5"
    assert all(EXTRACTOR_VERSIONS[k] == "6" for k in ("typescript", "tsx", "javascript"))

def test_tables_fks_states_round_trip():
    f = check_facts(raw(tables=[["orders", 3, ""]], fks=[["order_items", "orders", 9]],
                        states=[["cartSlice", 4, ["CartState"]]]), "schema", 20)
    assert f.tables == (Table("orders", 3, ""),) and f.fks == (ForeignKey("order_items", "orders", 9),)
    assert f.states == (State("cartSlice", 4, ("CartState",)),)

@pytest.mark.parametrize("field,value", [
    ("tables", [["x" * 65, 1, ""]]), ("tables", [["dbo.Orders", 1, ""]]), ("tables", [["órders", 1, ""]]),
    ("tables", [["orders", "1", ""]]), ("fks", [["a", "b; drop", 1]]), ("states", [["bad name", 1, []]]),
    ("states", [["s", 1, ["T"] * 21]]), ("tables", [["t", 1, ""]] * 1001), ("fks", [["a", "b", 1]] * 4001),
    ("states", [["s", 1, []]] * 201)])
def test_a_bad_new_field_refuses_the_reply(field, value):
    assert check_facts(raw(**{field: value}), "schema", 5000) is None

def test_a_cached_row_without_the_new_fields_loads():
    f = check_facts(raw(), "typescript", 10, cached=True)  # raw() omits tables, fks, states
    assert f is not None and f.tables == () and f.fks == () and f.states == ()

def test_a_table_wire_is_accepted():
    f = check_facts(raw(wires=[["table", "Order", "orders"]]), "csharp", 10)
    assert f.wires[0].how == "table"
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py --import-mode=prepend -q`
Expected: FAIL (`ImportError: cannot import name 'Table'`).

- [x] **Step 3: Implement the model changes.** Each check follows the existing pattern: a wrong type, a line outside `1..lines`, or a count over the cap refuses the reply (`None`). A table or model name and FK ends must `TABLE_NAME.fullmatch`. `Table.model` may be `""`. `State.name` and each type must `_IDENT.fullmatch`. A state with duplicate types is refused, because the reader deduplicates them.

- [x] **Step 4: Run them and see them pass**, plus the cached-facts tests of the build:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_store.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 2: `graph_schema.py`: SQL, Prisma and Laravel, and the `schema` language (security-sensitive)

**Depends on:** Task 1

**Files:**
- Create: `agentflow/graph_schema.py`
- Modify: `agentflow/graph_select.py:53` (`language`), `agentflow/graph_select.py:35` (`LANGUAGES`), `agentflow/graph_worker.py` (docstring allow list at 23, the extractor table at 140–152)
- Create fixtures: `agentflow/tests/fixtures/graph/k9e-sql/` (`db/migrations/001_init.sql`, `db/migrations/002_items.sql`, `db/migrations/003_drop.sql`, `database/migrations/2026_01_01_create_carts.php`, `database/migrations/2026_01_02_add_lines.php`), `k9e-prisma/prisma/schema.prisma`, `k9e-hostile/migrations/*.sql`
- Test: `agentflow/tests/test_graph_schema.py` (new), `agentflow/tests/test_graph_select.py`

**Interfaces:**
- Consumes: Task 1's `Table`, `ForeignKey`, `Facts`, `TABLE_NAME`, the caps, `NOTE_MAX`, `MAX_NOTES`.
- Produces:
  - `extract(path: str, text: str) -> Facts`: `lang="schema"`, only `tables`, `fks` and `notes` filled. It never raises on any text.
  - `@dataclass(frozen=True) Snapshot(tables: tuple[Table, ...], fks: tuple[ForeignKey, ...], notes: tuple[str, ...])` and `snapshot(text: str) -> Snapshot` (the EF Core body reader; Task 3 calls it).
  - `SCHEMA_STATEMENT_MAX = 65_536`, `SCHEMA_DEPTH_MAX = 16`.
  - `graph_select.language`: `"schema"` for a `.sql` path with a segment equal to `migrations` or `migration` (case-insensitive), any `*.prisma`, and a `.php` path under `database/migrations/`. Every other path keeps its answer.

- [x] **Step 1: Write the fixtures** (invented names). `001_init.sql`: `CREATE TABLE customers`, then `CREATE TABLE IF NOT EXISTS "orders" (... customer_id INT REFERENCES customers(id) ...)`. `002_items.sql`: `CREATE TABLE [dbo].[order_items] (..., FOREIGN KEY (order_id) REFERENCES orders(id))`, then `ALTER TABLE order_items ADD CONSTRAINT fk_p FOREIGN KEY (product_id) REFERENCES products (id);` and `CREATE TABLE products`. `003_drop.sql`: `DROP TABLE customers;`. The Laravel files use `Schema::create('carts', ...)` with `$table->foreignId('customer_id')->constrained('customers')`, and `Schema::table('carts', ...)` with `$table->foreign('owner_id')->references('id')->on('owners')` and a bare `$table->foreignId('store_id')->constrained()`. `schema.prisma`: `model Order { ... customer Customer @relation(fields: [customerId], references: [id]) @@map("orders") }`, `model Customer { orders Order[] }`. The `k9e-hostile` files hold: a 70 000-byte `CREATE TABLE` statement; `CREATE TABLE "tâble"`; a 65-character name; `CREATE TABLE "x; DROP TABLE y"`; 20 nested parentheses inside a `CREATE TABLE`; an unterminated `'` before a later `CREATE TABLE late`.

- [x] **Step 2: Write the failing tests** in `test_graph_schema.py`:

```python
def facts_of(rel):  # read one fixture file and run extract on it
    ...

def test_sql_tables_and_every_fk_form():
    a, b = facts_of("k9e-sql/db/migrations/001_init.sql"), facts_of("k9e-sql/db/migrations/002_items.sql")
    assert [t.name for t in a.tables] == ["customers", "orders"]
    assert {(k.src, k.dst) for k in a.fks} == {("orders", "customers")}
    assert [t.name for t in b.tables] == ["order_items", "products"]           # [dbo]. dropped
    assert {(k.src, k.dst) for k in b.fks} == {("order_items", "orders"), ("order_items", "products")}

def test_a_drop_is_ignored():
    assert facts_of("k9e-sql/db/migrations/003_drop.sql").tables == () and facts_of("k9e-sql/db/migrations/003_drop.sql").fks == ()

def test_laravel_create_table_and_constrained():
    c = facts_of("k9e-sql/database/migrations/2026_01_01_create_carts.php")
    d = facts_of("k9e-sql/database/migrations/2026_01_02_add_lines.php")
    assert [t.name for t in c.tables] == ["carts"] and ("carts", "customers") in {(k.src, k.dst) for k in c.fks}
    assert {(k.src, k.dst) for k in d.fks} == {("carts", "owners"), ("carts", "store")}  # bare constrained(): the stem

def test_prisma_models_map_and_one_edge_per_relation():
    p = facts_of("k9e-prisma/prisma/schema.prisma")
    assert {(t.name, t.model) for t in p.tables} == {("orders", "Order"), ("Customer", "Customer")}
    assert [(k.src, k.dst) for k in p.fks] == [("Order", "Customer")]

def test_sql_comments_dollar_blocks_and_strings_give_no_table():
    text = ("-- CREATE TABLE a (x int);\n/* CREATE TABLE b (x int); */\n"
            "DO $$ BEGIN CREATE TABLE c (x int); END $$;\nINSERT INTO t VALUES ('CREATE TABLE d (x int);');\n"
            "CREATE INDEX i ON t (x);\nCREATE VIEW v AS SELECT 1;\nCREATE TABLE real_one (x int);")
    assert [t.name for t in extract("db/migrations/9.sql", text).tables] == ["real_one"]

@pytest.mark.parametrize("name,note", [
    ("big.sql", "schema: 1 statements over 65536 bytes skipped"),
    ("nested.sql", "schema: 1 statements nested past 16 skipped"),
    ("names.sql", "schema: 3 names outside the name rule dropped")])
def test_hostile_files_are_bounded_and_noted(name, note):
    f = facts_of(f"k9e-hostile/migrations/{name}")
    assert note in f.notes and all(TABLE_NAME.fullmatch(t.name) for t in f.tables)

def test_an_unterminated_quote_ends_the_scan_without_raising():
    f = facts_of("k9e-hostile/migrations/unterminated.sql")
    assert "late" not in {t.name for t in f.tables} and len(f.notes) <= MAX_NOTES

def test_no_type_comment_or_literal_is_kept():
    for rel in FIXTURE_SCHEMA_FILES:
        dumped = json.dumps(dataclasses.asdict(facts_of(rel)))
        assert not re.search(r"(?i)varchar|int\b|default|comment|'|--|/\*", dumped)

def test_any_text_never_raises():  # fuzz with a fixed seed: random bytes, quotes, brackets, 2000 cases
    ...

def test_extract_passes_check_facts():
    for rel in FIXTURE_SCHEMA_FILES:
        f = facts_of(rel)
        assert check_facts(json.loads(json.dumps(to_raw(f))), "schema", 100_000) == f
```

  In `test_graph_select.py`:

```python
@pytest.mark.parametrize("path,lang", [
    ("db/migrations/001.sql", "schema"), ("src/Migration/x.sql", "schema"), ("app/MIGRATIONS/a.sql", "schema"),
    ("prisma/schema.prisma", "schema"), ("database/migrations/2026_x.php", "schema"),
    ("app/Models/User.php", "php"), ("scripts/seed.sql", None)])
def test_schema_language(path, lang):
    assert language(path) == lang
```

- [x] **Step 3: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_schema.py agentflow/tests/test_graph_select.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.graph_schema`).

- [x] **Step 4: Implement `graph_schema.py`.** One linear scanner, `_statements(text, enders) -> Iterator[tuple[int, str]]`, yields `(line, statement)`. It tracks `'…'`, `"…"`, `` `…` ``, `[…]`, `$tag$…$tag$`, `--`, `#` (PHP), `//` and `/* */`, and splits on `;` (SQL) or on a top-level `}` (Prisma model blocks). It counts the bracket depth. An unterminated quote or comment ends the scan, with the note `schema: unterminated quote or comment`. A statement over `SCHEMA_STATEMENT_MAX` bytes or deeper than `SCHEMA_DEPTH_MAX` is skipped and counted. Each source has its own anchored patterns, applied only to a statement's start, with bounded repeats (`{0,64}`) and no nested quantifiers. `_name(raw) -> str | None` strips one quote pair, keeps the last `.`-separated segment and returns it only if it matches `TABLE_NAME`. Otherwise it counts a drop. Each skip reason gives one fixed note with its count, cut to `NOTE_MAX`, at most `MAX_NOTES`. The exact texts are `schema: N statements over 65536 bytes skipped`, `schema: N statements nested past 16 skipped`, `schema: N names outside the name rule dropped`, `schema: N entities with no table skipped` (snapshot) and `schema: unterminated quote or comment`. The tables are cut at `TABLES_MAX` and the FKs at `FKS_MAX`, with a note. Duplicate FKs `(src, dst)` keep the first line. `snapshot(text)` reads `modelBuilder.Entity("Ns.X", b => { ... })` blocks with the same scanner, giving `ToTable("T")` → `Table("T", line, "X")`. An entity with no `ToTable` is counted. Inside entity X, `HasOne("Ns.Y"…)…HasForeignKey(` gives `ForeignKey("X", "Y")`. A principal's `HasMany("Ns.Y"…).WithOne(…).HasForeignKey(` gives `ForeignKey("Y", "X")`, deduplicated.
  - In `graph_worker.py`, add `graph_schema` to the imported modules and `"schema": graph_schema.extract` to the table. Update the docstring's allow list.

- [x] **Step 5: Run them and see them pass**, plus the worker tests:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_schema.py agentflow/tests/test_graph_select.py agentflow/tests/test_graph_parse.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 6: Security review.** Ask the `security-auditor` agent to review `graph_schema.py` for a pattern that could backtrack without limit, unbounded memory, and any byte that could reach the facts other than a name matching `TABLE_NAME`. Fix what it confirms.

- [x] **Step 7: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 3: EF Core snapshots, `[Table]` and `__tablename__` wires (security-sensitive)

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/graph_syntax_csharp.py` (the facts assembly at 200–213), `agentflow/graph_bind_csharp.py` (`_class` at 179), `agentflow/graph_bind_python.py` (`_Reader`), `agentflow/graph_bind.py` (new tables)
- Create fixture: `agentflow/tests/fixtures/graph/k9e-efcore/` (`Data/Migrations/ShopContextModelSnapshot.cs`, `Data/ShopContext.cs`, `Models/Invoice.cs` with `[Table("invoices")]`, `Models/Payment.cs`)
- Test: `agentflow/tests/test_graph_syntax_csharp.py`, `agentflow/tests/test_graph_python_k9c.py`

**Interfaces:**
- Consumes: `graph_schema.snapshot(text) -> Snapshot` (Task 2), `Wire`, `"table"` (Task 1).
- Produces:
  - `graph_bind.TABLE_ATTRIBUTES = {"csharp": frozenset({"Table"})}`, gated by `System.ComponentModel.DataAnnotations.Schema` in `graph_bind.IMPORT_GATES` style (a file without that `using` gives no wire). `graph_bind.SNAPSHOT_BASE = {"csharp": "ModelSnapshot"}`, `graph_bind.SNAPSHOT_SUFFIX = "ModelSnapshot.cs"`.
  - A C# file named `*ModelSnapshot.cs` whose class has `ModelSnapshot` in its base list gets the `tables`, `fks` and notes of `snapshot(text)`. No other C# file calls it.
  - `[Table("invoices")] class Invoice` gives `Wire("table", "<Ns>.Invoice", "invoices")` (`src` written as the class's qualified name, as `entity` wires are). A name failing `TABLE_NAME` gives no wire.
  - Python: in a class that `graph_bind.ENTITY_TABLES` already marks as an entity, `__tablename__ = "orders"` (a string literal only) gives `Wire("table", "<Class>", "orders")`.

- [x] **Step 1: Write the failing tests** (use the existing helpers of each file: the C# walker runner and `need_grammars`):

```python
def test_model_snapshot_gives_tables_and_fks():
    f = walk_csharp("k9e-efcore/Data/Migrations/ShopContextModelSnapshot.cs")
    assert {(t.name, t.model) for t in f.tables} == {("Invoices", "Invoice"), ("Payments", "Payment")}
    assert {(k.src, k.dst) for k in f.fks} == {("Payment", "Invoice")}

def test_a_snapshot_shape_in_another_file_is_not_read():
    f = walk_csharp_text("Data/Other.cs", SNAPSHOT_TEXT)        # same body, wrong file name
    assert f.tables == () and f.fks == ()

def test_table_attribute_wire_needs_its_using():
    assert ("table", "Shop.Models.Invoice", "invoices") in {astuple(w) for w in walk_csharp("k9e-efcore/Models/Invoice.cs").wires}
    assert not [w for w in walk_csharp_text("M.cs", INVOICE_WITHOUT_USING).wires if w.how == "table"]

def test_python_tablename_wire():   # test_graph_python_k9c.py
    f = py_facts("from sqlalchemy.orm import DeclarativeBase\nclass Base(DeclarativeBase): pass\n"
                 "class Order(Base):\n    __tablename__ = 'orders'\n")
    assert Wire("table", "Order", "orders") in f.wires
    assert not [w for w in py_facts("class X:\n    __tablename__ = name\n").wires if w.how == "table"]
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_python_k9c.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement.** The C# walker decides the gate from its tree (the file name, plus a class whose base list names `SNAPSHOT_BASE`) and passes the file's text to `graph_schema.snapshot`. It merges the result into `Facts` and appends its notes, keeping `MAX_NOTES`. `[Table]` is read in `_class` from the attribute list's first string-literal argument. Python reads a class-body `Assign` whose target is `__tablename__` and whose value is an `ast.Constant` string.

- [x] **Step 4: Run them and see them pass**, plus the C# and Python suites the change touches:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_python_k9c.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_graph_python.py --import-mode=prepend -q`
Expected: PASS (the K9 C# and Python expected-edge sets are unchanged).

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 4: Client state, Prisma query wires and `@Entity("t")` in TypeScript and JavaScript (security-sensitive)

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/graph_bind.py`, `agentflow/graph_bind_script.py` (`read` at 99, `_model` at 270), `agentflow/graph_syntax.py` (facts assembly at 254)
- Create fixtures: `agentflow/tests/fixtures/graph/k9e-front/src/` (`cartSlice.ts` Redux, `useCart.ts` Zustand, `stores/user.ts` Pinia, `orders.feature.ts` NgRx, `legacy/store.js` Zustand in plain JS, `types.ts` with `interface CartState { lines: CartLine[] }` and `interface CartLine`), `agentflow/tests/fixtures/graph/k9e-prisma/src/orders.service.ts` (imports `@prisma/client`, `prisma.order.findMany(...)` in `OrdersService.list`, reached from an Express route in `src/orders.routes.ts`), and `k9e-front/src/order.entity.ts` (TypeORM `@Entity({ name: "orders" })`; kept out of `k9e-prisma` so that fixture's `orders` table stays unjoined, `source: schema`)
- Test: `agentflow/tests/test_graph_syntax_node.py`

**Interfaces:**
- Consumes: `State`, `STATES_MAX`, `STATE_TYPES_MAX`, `Wire` `"table"`/`"query"` (Task 1).
- Produces:
  - `graph_bind.STATE_FACTORIES = _js({"createSlice": "@reduxjs/toolkit", "create": "zustand", "defineStore": "pinia", "createFeature": "@ngrx/store"})`. Each row is read only in a file that imports its module.
  - `graph_bind.PRISMA_MODULE = "@prisma/client"`, `graph_bind.PRISMA_OPS = frozenset({"findMany", "findUnique", "findFirst", "findUniqueOrThrow", "findFirstOrThrow", "create", "createMany", "update", "updateMany", "upsert", "delete", "deleteMany", "count", "aggregate", "groupBy"})`.
  - `graph_bind.TABLE_DECORATORS = _js({"Entity": "typeorm"})`.
  - `graph_bind_script.states(walk, root, imports: Sequence[Import]) -> tuple[list[State], dict[str, int]]`; `graph_syntax` puts the list in `Facts.states` (cut at `STATES_MAX`, with a note).
  - `read` adds `Wire("query", "<enclosing def>", "prisma:<model>")` for `<x>.<model>.<op>(...)` with `op` in `PRISMA_OPS`, in a file importing `PRISMA_MODULE`, and `Wire("table", "<Class>", "<t>")` for `@Entity("t")` / `@Entity({ name: "t" })` in a TypeORM file.

- [x] **Step 1: Write the failing tests:**

```python
def test_each_state_library_gives_a_state_with_its_types():
    assert node_facts("k9e-front/src/cartSlice.ts").states == (State("cartSlice", 5, ("CartState", "CartLine")),)
    assert node_facts("k9e-front/src/useCart.ts").states[0].types == ("CartState", "CartLine")
    assert node_facts("k9e-front/src/stores/user.ts").states[0].name == "useUserStore"
    assert node_facts("k9e-front/src/orders.feature.ts").states[0].name == "ordersFeature"

def test_plain_js_state_is_a_node_with_no_types():
    assert node_facts("k9e-front/src/legacy/store.js").states[0].types == ()

def test_no_import_no_state():
    assert node_facts_text("a.ts", "const s = createSlice({ name: 'x', initialState: {} as S });").states == ()

def test_builtin_types_are_dropped():
    s = node_facts_text("a.ts", "import { create } from 'zustand';\nconst useX = create<{ n: number; d: Date }>()(() => ({}));")
    assert s.states[0].types == ()

def test_prisma_call_is_a_query_wire_only_with_the_import():
    f = node_facts("k9e-prisma/src/orders.service.ts")
    assert Wire("query", "OrdersService.list", "prisma:order") in f.wires
    assert not [w for w in node_facts_text("b.ts", "db.order.findMany();").wires if w.dst.startswith("prisma:")]

def test_typeorm_entity_name_is_a_table_wire():
    assert Wire("table", "Order", "orders") in node_facts("k9e-front/src/order.entity.ts").wires
```

  Write the line numbers to match your fixture files.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_node.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** spec §3's table. The types are the type arguments of the factory call, plus the annotation or `as T` of the `initialState` it names (a same-file `const` included), plus Pinia's `state` function's return annotation and NgRx's `createReducer` initial state. Then add one level of field types from a same-file `interface` or type alias of those names. Drop primitives and builtins with a fixed `_BUILTIN_TYPES` set (`string`, `number`, `boolean`, `Date`, `Array`, `Record`, `Map`, `Set`, `Promise`, `unknown`, `any`, `null`, `undefined`, `void`, `never`, `object`, `bigint`, `symbol`). Unwrap `T[]` and `Array<T>` to `T`. Deduplicate in first-seen order and cut at `STATE_TYPES_MAX`. Names must match `_IDENT`.

- [x] **Step 4: Run them and see them pass**, plus the K9 Node set:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_node.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_graph_msg_script.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 5: Resolving tables: `table` nodes, `has` from foreign keys, the `maps` join, Prisma `stores`

**Depends on:** Task 2, Task 3, Task 4

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided` at 600, `wanted` at 920, `_own_nodes` at 1084, the wire loop near 2512 in `resolve` at 2126)
- Test: `agentflow/tests/test_graph_domain_k9e.py` (new; the build half)

**Interfaces:**
- Consumes: Tasks 1–4's facts. `_Lookups.providers`, `_Lookups.facts`, `node_id`.
- Produces:
  - `table_key(name: str) -> str` (`"tbl:" + name.lower()`), `model_key(name: str) -> str` (`"tblmodel:" + name.lower()`), `entity_key(name: str) -> str` (`"entname:" + name.lower()`). These go into `provided` and `wanted` as the File Structure note says.
  - Table node: `Node(id=node_id(repo_id, "table", path, name), kind="table", name="table:" + name, path=path, line=t.line, signature="model " + t.model if t.model else "")`, made only by the first provider in path order of `table_key(name)`, with `contains` from its file.
  - `has` (table → table): `exact` when each FK end matches exactly one table (by `table_key` first, then by `model_key`). A Laravel bare-`constrained()` stem goes through the convention rule and is `heuristic`. A miss adds the note `schema: N foreign keys matched no table` to the file's resolve notes.
  - `maps` (entity symbol → table node): `exact` from a `table` wire, or from a table whose `model` matches the class and `entity_key(class)` has exactly one provider. Otherwise the convention rule applies: `snake(class)` bare, `+ "s"` or `+ "es"`, with exactly one table across all three keys, `heuristic`. Zero or several matches give no edge.
  - `stores` (enclosing symbol → table) from `Wire("query", src, "prisma:<m>")`: the tables of `model_key(m)` whose `model` with its first letter lowered equals `m`. One table gives `exact`, several give `heuristic`.
  - `snake(name: str) -> str`: `OrderItem` → `order_item`, `HTTPLog` → `http_log`.

- [x] **Step 1: Write the failing tests** (build each fixture with `test_graph_build.build`, then read edges with `test_graph_languages.edges_of`):

```python
def test_migrations_only_draw_one_has_per_foreign_key(tmp_path, cfg):
    edges = built(tmp_path, cfg, "k9e-sql")
    assert has_pairs(edges) == {("orders", "customers"), ("order_items", "orders"), ("order_items", "products"),
                                ("carts", "customers"), ("carts", "owners"), ("carts", "stores")}
    assert confidence(edges, "has", "carts", "stores") == "heuristic" and confidence(edges, "has", "orders", "customers") == "exact"

def test_the_prisma_schema_draws_its_relation_and_the_call_stores(tmp_path, cfg):
    edges = built(tmp_path, cfg, "k9e-prisma")
    assert has_pairs(edges) == {("orders", "Customer")}
    assert ("OrdersService.list", "table:orders", "exact") in stores_rows(edges)

def test_written_join_is_exact_convention_heuristic_two_candidates_none(tmp_path, cfg):
    edges = built(tmp_path, cfg, "k9e-efcore")      # Invoice has [Table]; Payment joins Payments by the model name
    assert maps_rows(edges) >= {("Invoice", "invoices", "exact"), ("Payment", "Payments", "exact")}
    conv = built_files(tmp_path, cfg, {"db/migrations/1.sql": "CREATE TABLE order_lines (id int);",
                                       "app/models.py": PY_ENTITY_ORDER_LINE})
    assert maps_rows(conv) == {("OrderLine", "order_lines", "heuristic")}
    two = built_files(tmp_path, cfg, {"db/migrations/1.sql": "CREATE TABLE tag (id int); CREATE TABLE tags (id int);",
                                      "app/models.py": PY_ENTITY_TAG})
    assert maps_rows(two) == set()

def test_one_table_node_per_name_across_files_and_case(tmp_path, cfg):
    edges, nodes = built_files_nodes(tmp_path, cfg, {"db/migrations/001.sql": "CREATE TABLE orders (id int);",
        "db/migrations/007.sql": "CREATE TABLE Orders (id int); CREATE TABLE lines (o int REFERENCES ORDERS(id));"})
    tables = [n for n in nodes if n.kind == "table"]
    assert [(n.name, n.path) for n in tables if n.name.lower() == "table:orders"] == [("table:orders", "db/migrations/001.sql")]
    assert has_pairs(edges) == {("lines", "orders")}

def test_deleting_the_first_definition_moves_the_table_on_rebuild(tmp_path, cfg):
    # build with 001 and 007, delete 001, build again (delta): the node is now in 007 and `lines -> orders` still holds
    ...

def test_table_keys_never_reach_the_offer_or_the_ask(tmp_path, cfg):
    conn = store_of(built_repo(tmp_path, cfg, "k9e-sql"))
    offered = graph_store.offer(conn, "r"); asked = graph_store.ask(conn, "r")
    assert not [k for k in keys_of(offered) + keys_of(asked) if k.startswith(("tbl:", "tblmodel:", "entname:"))]

def test_snake():
    assert [snake(n) for n in ("OrderItem", "HTTPLog", "order")] == ["order_item", "http_log", "order"]
```

  Write `built`, `has_pairs`, `confidence`, `stores_rows`, `maps_rows`, `built_files` and `built_files_nodes` as small
  helpers at the top of the file. Each pair is read by the table's or symbol's name.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** spec §4's "Tables", "has from foreign keys", "Prisma client calls" and "The join". A FK end resolves to its table node as follows: take the first provider in path order of its `table_key` (else of its `model_key`), read that file's facts with `_Lookups.facts`, and use the spelling written there, comparing case-insensitively. A file's own lookups count toward `MAX_LOOKUPS` as other resolution does.

- [x] **Step 4: Run them and see them pass**, plus the resolver and build suites:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_links.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 6: Resolving entities and client state: `has` between entities, `state` nodes

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/graph_resolve.py` (the bind resolution beside `_python_stores` at 1813, `ScriptScope` at 1561, `TypeScope` at 1214)
- Test: `agentflow/tests/test_graph_domain_k9e.py`

**Interfaces:**
- Consumes: Task 5's keys and nodes, `Facts.states`, `Bind`, `MAX_SAME_NAME`.
- Produces:
  - `has` (entity symbol → entity symbol). A class is an entity when its own file's facts hold an `entity` or `table` wire for it. A `field` `Bind` of the class whose type (or a collection's single type argument) resolves to another entity class gives the edge: `exact` for one target, `heuristic` for several, at most `MAX_SAME_NAME` targets. A field typed as a non-entity gives nothing (Decision 10).
  - `state` node: `Node(id=node_id(repo_id, "state", path, s.name), kind="state", name=s.name, path=path, line=s.line, signature="")`, with `contains` from its file. Each type that `ScriptScope` resolves gives `has` from the state to that symbol, `exact` for one and `heuristic` for several. The store definition's `symbol` node is unchanged.

- [x] **Step 1: Write the failing tests:**

```python
def test_the_front_end_draws_state_nodes_with_has(tmp_path, cfg):
    edges, nodes = built_nodes(tmp_path, cfg, "k9e-front")
    assert {n.name for n in nodes if n.kind == "state"} == {"cartSlice", "useCart", "useUserStore", "ordersFeature", "useLegacy"}
    assert ("cartSlice", "CartState", "exact") in has_rows(edges) and ("cartSlice", "CartLine", "exact") in has_rows(edges)
    assert not [e for e in has_rows(edges) if e[0] == "useLegacy"]
    assert {"cartSlice", "useCart"} <= {n.name for n in nodes if n.kind == "symbol"}   # the code twins stay

def test_entity_has_entity_and_not_a_value_object(tmp_path, cfg):
    edges = built_files(tmp_path, cfg, {"app/models.py": PY_ORDER_WITH_LINES_AND_MONEY})  # lines: list[OrderLine]; total: Money
    assert has_rows(edges) == {("Order", "OrderLine", "exact")}
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q`
Expected: FAIL on the two new tests.

- [x] **Step 3: Implement** spec §4's "has between entities" and "has from client state". Entity checks on another file use `scope.lookups.facts(file)`, the way `_python_stores` does.

- [x] **Step 4: Run them and see them pass**, plus the K9 resolver sets:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_k9c.py agentflow/tests/test_graph_resolve_node.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_graph_k9_csharp.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 7: The shared cut, the collapsed `module` and the diagram's new keys

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_walk.py` (`DNode` at 52, `Subgraph` at 81, `module` at 262; new helpers after `_roots` at 246), `agentflow/graph_diagram.py` (`_ATTRS` at 36, `Diagram` at 45, `build` at 231, `_attrs` at 300, `as_json` at 318)
- Test: `agentflow/tests/test_graph_walk.py`, `agentflow/tests/test_graph_diagram.py`

**Interfaces:**
- Produces:
  - `graph_walk.EXPAND_MAX = 8`. `DNode.source: str = ""`. `Subgraph.attrs: Mapping[str, Mapping[str, object]] = field(default_factory=dict)`, `Subgraph.dropped: tuple[tuple[str, int], ...] = ()`.
  - `module(conn, root: Target | None, depth: int, max_nodes: int, *, expand: tuple[str, ...] = ()) -> Subgraph`. With `root` set and `expand=()`, today's walk runs, byte for byte. With `root is None` or `expand` non-empty, the collapsed form runs. A node `Target` with `expand` raises `ValueError("expand needs a directory target")`. More than `EXPAND_MAX` values, or a value the store doesn't hold, raises `ValueError("expand must name a directory the index holds")`.
  - `normal_expand(value: str) -> str | None`: `"<dir>/"`, or None for a blank value, one over 512 characters, one starting with `/`, or one with an empty, `.` or `..` segment. `graph_view`, `flow` and `graph_mcp` reuse it.
  - `expand_held(conn, value: str) -> bool`: True when a `graph_store.files` path starts with the normalised value.
  - `cut(nodes: list[DNode], edges: list[DEdge], max_nodes: int, first: Collection[str] = ()) -> tuple[list[DNode], list[DEdge], int, tuple[tuple[str, int], ...]]`: keeps the nodes in `first`, then the highest-degree nodes (degree summed over `edges` by `count`, before the cut; ties go to the key), up to `max_nodes`. It keeps every edge between kept nodes and returns `(kept, kept_edges, cut_count, dropped)`. `dropped` counts each cut node with a `path` under `graph_diagram`'s cluster label (the first `CLUSTER_DEPTH` segments of its directory), sorted by label.
  - A `dir` DNode: `key = "dir:" + path`, `kind = "dir"`, `label` its last segment, `path` its `<dir>` without the slash. `Subgraph.attrs[key] = {"path": "<dir>/", "files": N, "dirs": M}`.
  - `graph_diagram.DIR_ATTRS = ("path", "files", "dirs")`, `_ATTRS["dir"] = DIR_ATTRS`, with `files` and `dirs` in `_INT_ATTRS`. `Diagram.attrs` is copied from the Subgraph. `as_json` reads its `attrs` argument first, then `Diagram.attrs`. A `dir` node's `path` attr is cleaned with `graph_card.PATH_MAX`, not 80.
  - `as_json` adds `"source": n.source` and `"why": [{"kind", "ref"}]` (from `DNode.why`) to every node. With `Subgraph.dropped` set, each `dir` cluster's `more` is its dropped count, and a label whose nodes were all cut is listed after the clusters with kept nodes (ordered by count descending, then label), bounded by `CLUSTERS_MAX`. With `cluster=links`, every `more` is 0. `build`'s cut needs no change: the collapsed walk hands it at most `max_nodes` nodes, so it cuts nothing and its `more` is `sub.more`.

- [x] **Step 1: Write the failing tests:**

```python
# test_graph_walk.py, on a small store: src/a/x.py imports src/b/y.py; src/b/z/w.py; docs/r.md; top.py
def test_a_directory_target_without_expand_is_byte_identical(store):
    assert module(conn, resolve(conn, "module", "src"), 1, 60) == OLD_MODULE_SUBGRAPH  # pasted before the change

def test_the_whole_repository_draws_top_level_dirs_and_root_files(store):
    sub = module(conn, None, 1, 60)
    assert {(n.kind, n.label) for n in sub.nodes} == {("dir", "src"), ("dir", "docs"), ("file", "file top.py")}
    assert sub.attrs["dir:src"] == {"path": "src/", "files": 3, "dirs": 2}

def test_expand_opens_in_place_nested(store):
    sub = module(conn, None, 1, 60, expand=("src/", "src/b"))
    assert {n.key for n in sub.nodes if n.kind == "dir"} == {"dir:docs", "dir:src/a", "dir:src/b/z"}
    e = [x for x in sub.edges if x.src == "dir:src/a"]
    assert [(x.kind, x.count) for x in e] == [("imports", 1)]

def test_expand_on_a_file_target_or_unknown_dir_raises(store):
    with pytest.raises(ValueError): module(conn, resolve(conn, "module", "top.py"), 1, 60, expand=("src/",))
    with pytest.raises(ValueError): module(conn, None, 1, 60, expand=("nope/",))
    with pytest.raises(ValueError): module(conn, None, 1, 60, expand=tuple(f"src/{i}/" for i in range(9)))

def test_the_cut_keeps_every_edge_between_kept_nodes_and_counts_per_cluster():
    nodes = [DNode(f"n{i}", "file", f"n{i}", path=f"p{i % 3}/q/f{i}.py") for i in range(10)]
    edges = [DEdge("n0", f"n{i}", "imports", "", False) for i in range(1, 10)] + [DEdge("n1", "n2", "imports", "", False)]
    kept, kept_edges, cut_count, dropped = cut(nodes, edges, 3)
    assert [n.key for n in kept] == ["n0", "n1", "n2"] and len(kept_edges) == 3 and cut_count == 7
    assert sum(c for _, c in dropped) == 7

def test_normal_expand():
    assert normal_expand("a") == normal_expand("a/") == "a/"
    assert [normal_expand(v) for v in ("", "/a", "a//b", "./a", "a/../b", "x" * 513)] == [None] * 6

# test_graph_diagram.py
def test_source_and_why_on_every_node_and_dir_attrs():
    body = as_json(build(sub([node("a"), DNode("dir:s", "dir", "s", path="s")], view="module",
                             attrs={"dir:s": {"path": "s/", "files": 2, "dirs": 0}})))
    assert all(n["source"] == "" and n["why"] == [] for n in body["nodes"])
    assert {n["kind"]: n["attrs"] for n in body["nodes"]}["dir"] == {"path": "s/", "files": 2, "dirs": 0}
    assert {n["kind"]: n["key"] for n in body["nodes"]}["dir"] == ""

def test_cluster_more_sums_to_at_most_more():
    d = build(sub(KEPT, view="module", more=7, dropped=(("p0/q", 3), ("p9/q", 4))), cluster="dir")
    body = as_json(d)
    assert sum(c["more"] for c in body["clusters"]) <= body["more"] == 7
    assert body["clusters"][-1] == {"id": body["clusters"][-1]["id"], "label": "p9/q", "more": 4}
    links = as_json(build(sub(KEPT, view="module", more=7, dropped=(("p0/q", 3),)), cluster="links"))
    assert all(c["more"] == 0 for c in links["clusters"]) and links["more"] == 7

def test_k9v_answers_unchanged_but_for_source_and_why():
    # literal_diagram's pre-change as_json, with "source": "" and "why": [] added to each node, equals the new output
    ...
```

  (`sub(...)` in `test_graph_diagram.py` gains `attrs`, `more` and `dropped` keywords.)

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_diagram.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** spec §6. The collapsed form reuses `_links_of` for each file under the root and lifts each end to the drawn node (file, `dir`, or the top-level `dir` of a file outside the root, or a root-level file itself). Each `(src, dst, kind)` is summed into `count`, and an edge inside one node is dropped. The cut runs in the walk with `first` set to the target's own children. The root is never a node.

- [x] **Step 4: Run them and see them pass**, plus the callers' suites:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_mcp.py agentflow/tests/test_graph_flow_k9b.py --import-mode=prepend -q`
Expected: PASS. Update only the snapshots that gained `source` and `why`, and change nothing else in them.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 8: The `domain` walk

**Depends on:** Task 6, Task 7

**Files:**
- Modify: `agentflow/graph_walk.py` (`VIEWS` at 18, `TAKES` at 24, `resolve` at 156; new `domain` after `neighbours` at 1218), `agentflow/graph_diagram.py` (`CLICKABLE` at 21), `agentflow/graph_store.py` (new `edges_of` after `distinct_ends` at 635)
- Test: `agentflow/tests/test_graph_domain_k9e.py`, `agentflow/tests/test_graph_store.py`

**Interfaces:**
- Consumes: Task 5's and Task 6's stored nodes and edges. Task 7's `cut`, `DNode.source`. `graph_walk.flow(..., direction="in", depth=DOMAIN_DEPTH)`, `graph_store.why`, `WHY_ORDER`, `WHY_PER_NODE`.
- Produces:
  - `VIEWS = ("repos", "module", "flow", "trace", "domain")`, `TAKES["domain"] = ("symbol", "table", "state")`, `DOMAIN_GROUPS = (("routes", ("http", "rpc")), ("screens", ("screen",)), ("messages", ("msg",)), ("code", ()))`, `DOMAIN_DEPTH = 4`, `NO_ENTITY = "no such entity in the index"`, `ENTITIES_MAX = 5000` (the entity reads' cap, with `stopped` set past it).
  - `graph_store.edges_of(conn, kind: str, cap: int) -> tuple[list[Edge], int]`: the edges of one kind, sorted `(src, dst, origin)`, one per `(src, dst)` keeping `exact` over `heuristic`, at most `cap`, and how many there were.
  - `entities(conn) -> Entities`, where `Entities(symbols: dict[str, Node], tables: dict[str, Node], states: dict[str, Node], joined: dict[str, str])` and `joined` maps table id → entity symbol id from `maps`. It reads no file. `graph_choices` (Task 10) and `graph_view` (Task 10) reuse it.
  - `resolve(conn, "domain", text)`: the steps are store id, then `table:<name>`, then an exact `search` name among `symbol`, `table` and `state`. Only entities are kept, and a joined table counts as its entity. One left gives `Target`, several give `Ambiguous`, and none gives `Missing(NO_ENTITY)`.
  - `domain(conn, root: Target | None, max_nodes: int, *, why: bool = False) -> Subgraph`, per spec §5. `reaches` edges are `DEdge(entry, code, "reaches", "", heuristic)`. A count node is `DNode("more:" + entity_key, "more", f"{n} code")` with `path=""`, and its edge is `DEdge(count_key, entity_key, "stores", "", False, count=n)`. `source` is `orm`, `schema` or `state`, and `""` elsewhere. With `why`, the doc nodes join with `specifies` edges, each doc drawn once.
  - `graph_diagram.CLICKABLE` + `("table", "state")`.

- [x] **Step 1: Write the failing tests:**

```python
def test_a_target_draws_its_code_entry_points_and_count_nodes(tmp_path, cfg):
    conn = store_of(built_repo(tmp_path, cfg, "k9e-prisma"))
    sub = domain(conn, resolve(conn, "domain", "table:orders"), 150)
    kinds = {(n.kind, n.label) for n in sub.nodes}
    assert ("table", "orders") in kinds and ("symbol", "OrdersService.list") in kinds
    assert any(e.kind == "reaches" and e.count == 1 for e in sub.edges)       # the controller route reaches list
    assert [n.label for n in sub.nodes if n.kind == "more"] == []              # Customer has no code
    assert {n.source for n in sub.nodes if n.kind == "table"} == {"schema"}

def test_all_entities_collapse_every_entitys_code(tmp_path, cfg):
    conn = store_of(built_repo(tmp_path, cfg, "k9e-prisma"))
    sub = domain(conn, None, 150)
    assert not [e for e in sub.edges if e.kind == "reaches"]
    assert [(n.label, e.count) for n in sub.nodes if n.kind == "more" for e in sub.edges if e.src == n.key] == [("1 code", 1)]

def test_a_joined_entity_and_table_are_one_node(tmp_path, cfg):
    sub = domain(store_of(built_repo(tmp_path, cfg, "k9e-efcore")), None, 150)
    assert "Invoice (invoices)" in {n.label for n in sub.nodes} and "invoices" not in {n.label for n in sub.nodes}
    assert {n.source for n in sub.nodes if n.label.startswith("Invoice")} == {"orm"}

def test_why_draws_the_specifying_doc_once(tmp_path, cfg):
    sub = domain(store_of(built_repo(tmp_path, cfg, "k9e-prisma", extra=SPEC_DOC_NAMING_BOTH)), None, 150, why=True)
    docs = [n for n in sub.nodes if n.kind in ("doc", "section")]
    assert len(docs) == 1 and {e.dst for e in sub.edges if e.kind == "specifies"} >= {"<orders id>", "<Customer id>"}
    assert all(n.why == () for n in sub.nodes)

def test_non_entity_targets_are_the_fixed_missing(tmp_path, cfg):
    conn = store_of(built_repo(tmp_path, cfg, "k9e-prisma"))
    for text in ("OrderDto", "src/orders.service.ts", "http:GET:/orders", "nope", "x" * 600):
        assert resolve(conn, "domain", text) == Missing(NO_ENTITY)

def test_the_cut_keeps_the_target_and_its_neighbours_first(tmp_path, cfg):
    conn = store_of(built_repo(tmp_path, cfg, "k9e-sql"))
    sub = domain(conn, resolve(conn, "domain", "table:orders"), 3)
    assert {n.label for n in sub.nodes} >= {"orders", "customers"} and sub.more > 0

def test_edges_of(store):   # test_graph_store.py
    assert edges_of(conn, "has", 10) == ([...], 2)
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_store.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** spec §5. The in-walk runs only for the target. Entry points are the `route` nodes of the in-walk, grouped by `DOMAIN_GROUPS`. A `reaches` edge is `heuristic` when any hop of its path was `heuristic`. The cut's `first` is the target, its `has` neighbours and its code.

- [x] **Step 4: Run them and see them pass**, plus the walk suites:

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_diagram.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 9: `GET /api/graph`: `domain`, `expand`, `why` and the optional `module` target (security-sensitive)

**Depends on:** Task 8

**Files:**
- Modify: `agentflow/graph_view.py` (`NAMES` and `MAP_VIEWS` at 47–49, `Params` at 83, `_params` at 92, `diagram` at 306)
- Test: `agentflow/tests/test_graph_view.py`

**Interfaces:**
- Consumes: `graph_walk.domain`, `module(..., expand=)`, `normal_expand`, `expand_held`, `NO_ENTITY`, `EXPAND_MAX`, `flow(..., why=)`.
- Produces:
  - `NAMES = ("view", "target", "max", "depth", "direction", "cluster", "expand", "why")`. `VIEWS` is `graph_walk.VIEWS + ("neighbours",)`, so the refusal reads `view must be one of repos, module, flow, trace, domain, neighbours`. `MAP_VIEWS = ("repos", "module", "neighbours", "domain")`.
  - `Params` gains `expand: tuple[str, ...]` (normalised, deduplicated, in sent order) and `why: bool`.
  - The refusal order and texts of spec §7, steps 1 to 5. Then the store-side checks: 409 `OFF`, 404 `NO_INDEX`, the target, then `expand needs a directory target` (400), then `expand must name a directory the index holds` (400), and for `domain` 404 `no such entity in the index` or `{"candidates": [...]}`.
  - `view=flow&why=1` passes `why=True` to `graph_walk.flow`, so the nodes' `why` lists are filled. Every other answer's `why` lists are `[]`.

- [x] **Step 1: Write the failing tests** (reuse `test_graph_view.py`'s `ask(query)` helper on a built fixture store):

```python
@pytest.mark.parametrize("query,text", [
    ({"view": ["repos"], "expand": ["a"]}, "the repos view takes no expand"),
    ({"view": ["flow"], "target": ["x"], "expand": ["a"]}, "the flow view takes no expand"),
    ({"view": ["module"], "why": ["1"]}, "the module view takes no why"),
    ({"view": ["domain"], "depth": ["1"]}, "unknown parameter depth"),
    ({"view": ["domain"], "target": [""]}, "send exactly one target"),
    ({"view": ["module"], "target": ["a", "b"]}, "send exactly one target"),
    ({"view": ["domain"], "why": ["yes"]}, "why must be 1"),
    ({"view": ["module"], "expand": ["a/"] * 9}, "expand may be sent at most 8 times"),
    ({"view": ["module"], "expand": ["../etc"]}, "expand must name a directory the index holds"),
    ({"view": ["bogus"]}, "view must be one of repos, module, flow, trace, domain, neighbours")])
def test_new_refusals_in_order_and_unechoed(query, text):
    status, body = ask(query)
    assert status == 400 and body == {"error": text}

def test_expand_shapes_are_refused_or_normalised():
    for bad in ("a//b/", "./a/", "a/../b/", "/a", "x" * 513, "\ud800"):
        assert ask({"view": ["module"], "expand": [bad]}) == (400, {"error": "expand must name a directory the index holds"})
    assert ask({"view": ["module"], "expand": ["src"]})[1]["nodes"] == ask({"view": ["module"], "expand": ["src/"]})[1]["nodes"]

def test_module_without_target_draws_the_whole_repository():
    status, body = ask({"view": ["module"]})
    assert status == 200 and any(n["kind"] == "dir" and n["attrs"]["path"] for n in body["nodes"])

def test_expand_needs_a_directory_target_and_a_held_dir():
    assert ask({"view": ["module"], "target": ["top.py"], "expand": ["src/"]}) == (400, {"error": "expand needs a directory target"})
    assert ask({"view": ["module"], "expand": ["nope/"]}) == (400, {"error": "expand must name a directory the index holds"})

def test_domain_missing_is_the_fixed_404():
    assert ask({"view": ["domain"], "target": ["<script>"]}) == (404, {"error": "no such entity in the index"})

def test_domain_answer_has_source_and_reaches():
    body = ask({"view": ["domain"], "target": ["table:orders"]})[1]
    assert {n["source"] for n in body["nodes"]} >= {"schema"} and "reaches" in {e["kind"] for e in body["edges"]}
    assert body["clusters"] is not None and all(isinstance(n["why"], list) for n in body["nodes"])

def test_why_on_flow_adds_pointers_only_when_sent():
    plain = ask({"view": ["flow"], "target": [ROUTE]})[1]; withwhy = ask({"view": ["flow"], "target": [ROUTE], "why": ["1"]})[1]
    assert all(n["why"] == [] for n in plain["nodes"]) and any(n["why"] for n in withwhy["nodes"])

def test_old_queries_unchanged_but_for_source_and_why():
    # for each K9v query in OLD_QUERIES, the pre-change body with source "" and why [] added equals today's
    ...
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** the checks in spec §7's order. `expand` is the only name that may repeat. Each value is checked with `normal_expand` with no store open, and against `expand_held` after the target resolves. A lone surrogate is caught as `UnicodeEncodeError` and refused with the same text.

- [x] **Step 4: Run them and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py agentflow/tests/test_dashboard.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Security review.** Ask the `security-auditor` agent to review the new parameter checks for an echoed value, a path opened from browser text, or a store opened before a 400. Fix what it confirms.

- [x] **Step 6: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 10: `/api/graph/node`'s `relations` and `list=entities` (security-sensitive)

**Depends on:** Task 9

**Files:**
- Modify: `agentflow/graph_view.py` (`KEY_KINDS` at 57, `_details` at 379, `choices` at 443), `agentflow/graph_choices.py` (`LISTS` at 29, `choices` at 267)
- Test: `agentflow/tests/test_graph_view.py`, `agentflow/tests/test_graph_choices.py`

**Interfaces:**
- Consumes: Task 8's `graph_walk.entities(conn)`, `graph_store.edges_from`/`edges_to`, `graph_walk.node_label`, `graph_diagram.clean`, `CLICKABLE`.
- Produces:
  - `KEY_KINDS = ("route", "package", "table")`. `RELATIONS_MAX = 20`.
  - `_relations(conn, found: Node, ents: Entities) -> dict | None`, per spec §8. The 200 body always has `"relations"`.
  - `graph_choices.LISTS = ("repos", "dirs", "entries", "targets", "entities")`. `choices("entities", {own: conn}, None, members, serving=own)` returns the `Entities`, `Tables` and `Client state` groups of spec §8.
  - `graph_view.choices`: for `entities`, `repo` may be absent. A sent `repo` keeps today's checks, and the list refusal text gains `entities`.

- [x] **Step 1: Write the failing tests:**

```python
def test_relations_are_capped_and_hold_no_text():
    body = node_body(TABLE_WITH_25_HAS_ID)                       # a built store where one table has 25 `has` targets
    rel = body["relations"]
    assert len(rel["out"]["has"]["rows"]) == 20 and rel["out"]["has"]["more"] == 5
    assert set(rel["out"]["has"]["rows"][0]) == {"id", "kind", "label"}
    assert body["key"].startswith("table:") and body["signature"] == ""

def test_relations_null_for_a_plain_file_and_state_key_empty():
    assert node_body(FILE_ID)["relations"] is None
    assert node_body(STATE_ID)["key"] == "" and isinstance(node_body(STATE_ID)["relations"], dict)

def test_relations_drop_model_trust_and_pr_far_ends():
    ...

def test_entities_list_is_grouped_sorted_and_capped():   # test_graph_choices.py
    body = choices("entities", {"r": conn}, None, [member], serving="r")
    assert [g["label"] for g in body["groups"]] == ["Entities", "Tables", "Client state"]
    row = body["groups"][1]["rows"][0]
    assert row["key"].startswith("table:") and row["counts"] == {"files": 0, "routes": 0, "tests": 0} and row["inferred"] is False

def test_entities_without_repo_and_a_non_serving_repo():
    assert view_choices({"list": ["entities"]})[0] == 200
    assert view_choices({"list": ["entities"], "repo": ["other-member"]}) == (400, {"error": "repo must be the repository this route serves"})
    assert view_choices({"list": ["nope"]}) == (400, {"error": "list must be one of repos, dirs, entries, targets, entities"})
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py agentflow/tests/test_graph_choices.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement** spec §8. For each `EDGE_KINDS` kind and each side, read `edges_from`/`edges_to(conn, id, [kind], cap=NEIGHBOURS_MAX)`, which returns the rows and how many there were. Drop `model`-trust and `pr` far ends, sort the rest by `(label, id)` and keep `RELATIONS_MAX`. `more` is the remaining kept rows, plus the rows the read cap left unread. A row's `id` is the far node's id only when its kind is `CLICKABLE`.

- [x] **Step 4: Run them and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py agentflow/tests/test_graph_choices.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 11: The CLI and MCP

**Depends on:** Task 9

**Files:**
- Modify: `agentflow/flow.py` (the diagram subparsers at 1645–1660, `_graph_diagram` at 1955), `agentflow/graph_mcp.py` (the tool schema and description, `check_arguments`' `graph_diagram` branch at 247)
- Test: `agentflow/tests/test_graph_cli.py`, `agentflow/tests/test_graph_mcp.py`

**Interfaces:**
- Consumes: `graph_walk.domain`, `module(..., expand=)`, `normal_expand`, `expand_held`, `NO_ENTITY`, `EXPAND_MAX`.
- Produces: spec §9 exactly. `domain` subparser with `TARGET` (`nargs="?"`, default `""`), `--why`, `--max-nodes`, `--json`. `module`'s `TARGET` is optional, plus `--expand DIR` (`action="append"`, default `[]`, `type=_graph_path`). The texts are `error: expand may be sent at most 8 times` (exit 2, before any store), `error: expand needs a directory target`, `error: expand must name a directory the index holds` and `error: no such entity in the index` (exit 1). MCP gains `domain` in `view`, `expand` (array, `maxItems` 8, `module` only), `why` (boolean, `domain` only), the texts `expand must be a list of strings`, `expand takes at most 8 items`, `each expand must be a string of at most <ARG_MAX> characters`, `view <view> takes no expand`, `view <view> takes no why`, and `view domain takes no depth`. No `needs a target` for `module` or `domain`.

- [ ] **Step 1: Write the failing tests:**

```python
def test_cli_domain_json_equals_view_domain(tmp_path, cfg):     # test_graph_cli.py
    repo = built_repo(tmp_path, cfg, "k9e-prisma")
    out = json.loads(run_cli(repo, "graph", "diagram", "domain", "table:orders", "--json", "--max-nodes", "40").stdout)
    api = graph_view.diagram(repo, cfg, {"view": ["domain"], "target": ["table:orders"], "max": ["40"]})[1]
    assert strip_mermaid(out)["nodes"] == api["nodes"] and out["edges"] == api["edges"]

def test_cli_expand_limits_and_texts(tmp_path, cfg):
    r = run_cli(repo, "graph", "diagram", "module", *sum((["--expand", f"d{i}"] for i in range(9)), []))
    assert r.returncode == 2 and r.stderr.strip().endswith("error: expand may be sent at most 8 times")
    r = run_cli(repo, "graph", "diagram", "module", "top.py", "--expand", "src")
    assert r.returncode == 1 and "error: expand needs a directory target" in r.stderr
    r = run_cli(repo, "graph", "diagram", "domain", "NotAnEntity")
    assert r.returncode == 1 and "error: no such entity in the index" in r.stderr and "NotAnEntity" not in r.stderr

def test_cli_module_without_expand_is_unchanged(tmp_path, cfg):
    assert run_cli(repo, "graph", "diagram", "module", "src").stdout == OLD_MODULE_MERMAID   # pasted before the change

def test_cli_why_on_module_is_argparse_refusal(tmp_path, cfg):
    assert run_cli(repo, "graph", "diagram", "module", "src", "--why").returncode == 2

@pytest.mark.parametrize("arguments,text", [               # test_graph_mcp.py
    ({"view": "flow", "target": "x", "expand": ["a"]}, "view flow takes no expand"),
    ({"view": "module", "why": True}, "view module takes no why"),
    ({"view": "module", "expand": "a"}, "expand must be a list of strings"),
    ({"view": "module", "expand": ["a"] * 9}, "expand takes at most 8 items"),
    ({"view": "domain", "depth": 2}, "view domain takes no depth")])
def test_mcp_new_argument_errors(arguments, text):
    assert check_arguments("graph_diagram", arguments) == text

def test_mcp_domain_and_old_calls():
    assert check_arguments("graph_diagram", {"view": "domain"}).diagram_view == "domain"
    assert check_arguments("graph_diagram", {"view": "module"}).target == ""
    assert check_arguments("graph_diagram", {"view": "flow", "target": "x"}) == OLD_FLOW_NAMESPACE
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement** spec §9. `_graph_diagram` refuses inside a run, as it does today, before any check.

- [ ] **Step 4: Run them and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 12: The dashboard: the Domain tab, collapse and Expand, Why, Colour by source, relations

**Depends on:** Task 10, Task 11

**Files:**
- Modify: `agentflow/dashboard_ui/graph.js` (`GRAPH_VIEWS` at 6, `GRAPH_COLOURS` at 10, the panel at 284–390, `graphExpand` at 509, the bars near 491), `agentflow/dashboard_ui/graph_map.js` (the cap line, the colour sets)
- Test: `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_graph_map_js.py`

**Interfaces:**
- Consumes: Task 9's answers (`source`, `why`, `dir` `attrs.path`, `clusters[].more`), Task 10's `relations` and `list=entities`.
- Produces:
  - `GRAPH_VIEWS = ["repos", "module", "flow-out", "flow-in", "domain", "card", "trace"]`, `GRAPH_COLOURS = ["kind", "repository", "directory", "cluster", "source"]`, `EXPAND_MAX = 8`, `EXPAND_FULL = "At most 8 directories can be open."`.
  - The URL is `#/graph/domain?repo=<id>&target=<id>[&why=1]`. A value the lists don't hold is dropped.
  - Domain bar: **Repositories** (multi-select) › **Entity**, where "(all entities)" is offered only with one repository chosen, plus a **Why** toggle. The Entity rows merge each chosen repository's `/api/repos/<id>/graph/choices?list=entities` answer.
  - Module bar: the Directory list's first row is "(whole repository)", which sends no target. A directory row sends `target=<id>&expand=<id>`. Expand on a `dir` node re-asks with one more `expand=<attrs.path>` and replaces the map. It is disabled past `EXPAND_MAX` with `EXPAND_FULL`. Expand on any other keyed node stays `view=neighbours`.
  - The panel of a `table`, `state` or entity node lists `relations` out and in by kind, as text. The cap line reads each cluster's `more`.

- [ ] **Step 1: Write the failing tests** (the `conftest.js` node harness both files use):

```python
def test_domain_url_round_trips_and_drops_unknown_values(js):
    assert js("graphRoute(['graph','domain'], '?repo=r1&target=r1%3Atable%3Adb%2Fm.sql%23orders&why=1', 'r1')") == {...}
    assert js("domainQuery({repo:'r1', target:'nope', why:true}, ENTITY_ROWS)") == "view=domain&why=1"

def test_all_entities_only_with_one_repository(js):
    assert js("entityOptions(['r1'], ROWS)")[0]["label"] == "(all entities)"
    assert js("entityOptions(['r1','r2'], ROWS)")[0]["label"] != "(all entities)"

def test_whole_repository_sends_no_target_and_dir_rows_send_expand(js):
    assert js("moduleQuery({dir: ''})") == "view=module"
    assert js("moduleQuery({dir: 'src/'})") == "view=module&target=src%2F&expand=src%2F"

def test_expand_on_a_dir_adds_one_and_stops_at_eight(js):
    assert js("dirExpand({expand:['a/']}, {kind:'dir', attrs:{path:'b/'}})") == {"expand": ["a/", "b/"]}
    assert js("dirExpand({expand: EIGHT}, {kind:'dir', attrs:{path:'z/'}})") == {"disabled": "At most 8 directories can be open."}

def test_colour_by_source_sets(js):   # test_graph_map_js.py
    assert js("colourSets(NODES_WITH_SOURCES, 'source')") == {"orm": ["n0"], "schema": ["n1"], "state": ["n2"], "": ["n3"]}

def test_cap_line_reads_cluster_more(js):
    assert js("capLine({more: 7, clusters:[{label:'p0/q', more:3}]})") == "7 more not drawn (p0/q: 3)"

def test_relations_panel_is_text(js):
    ...

def test_no_inner_html():   # the existing scan covers both files; keep it green
    ...
```

  Use the helper names you add to `graph.js` and `graph_map.js`. Each test calls a pure function, as K9v's tests do.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_graph_map_js.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement** spec §10. Build every query with `URLSearchParams`. Set every label with `textContent`.

- [ ] **Step 4: Run them and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_graph_map_js.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

---

### Task 13: Docs, changelog and the version bump

**Depends on:** Task 5, Task 6, Task 10, Task 11, Task 12

**Files:**
- Modify: `docs/agentflow-playbook.md` (§18 "The map" and its "What the index reads" text), `ARCHITECTURES.md`, `CLAUDE.md` (`graph_schema.py`, the new kinds, the `domain` view), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `agentflow/tests/test_portability.py`, `agentflow/tests/test_packaging.py`

- [ ] **Step 1: Write the docs.** Playbook §18 gains the domain view, the module collapse and Expand, the schema reader and client state. It also gains the five known limits of spec §11: migrations are read as a union; the convention join's rule; Prisma calls are read only with `@prisma/client`; `database/migrations/*.php` is read as `schema`; an unqueried, unrelated entity class is not drawn. `ARCHITECTURES.md` and `CLAUDE.md` gain one K9e paragraph each, in the K9 paragraphs' style.

- [ ] **Step 2: Changelog and version.** Add one `Added` line (K9e: the domain map, module collapse and Expand, `graph_schema.py`, client state). Add three `Changed` lines: the view list text `view must be one of repos, module, flow, trace, domain, neighbours`; the choices text `list must be one of repos, dirs, entries, targets, entities`; and `view=module`, `graph diagram module` and the MCP `module` call with no target now draw the whole repository instead of refusing. Bump `pyproject.toml` and `pack.ENGINE_VERSION` from `3.52` to `3.53`, or to the next minor past `main`'s version if `main` moved on. Rename `## [Unreleased]` to `## [3.53] - <today>` and open a fresh `## [Unreleased]` above it. Don't touch `backlog.yml` or the pack's `version:`.

- [ ] **Step 3: Run the checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py agentflow/tests/test_explain_golden.py --import-mode=prepend -q`
Expected: PASS.

Run: `bin/agentflow validate`
Expected: `0 warnings`.

- [ ] **Step 4: Lint.** Run: `uvx ruff@0.17.4 check .` Expected: `All checks passed!`

  The PR body names the human follow-up of Amendment 1: `agentflow backlog add` for `agentflow-knowledge-graph-build-rev`.

---

## Self-review notes

- **Spec coverage.** §1 → Task 1; §2 → Tasks 2 and 3; §3 → Task 4; §4 → Tasks 5 and 6; §5 → Task 8; §6 → Task 7; §7 → Task 9; §8 → Task 10; §9 → Task 11; §10 → Task 12; §11 → Task 13. Success criteria: 1 and 9 → Task 13; 2 and 3 → Tasks 10 and 12; 4 → Task 11; 5 → Task 5; 6 → Task 6; 7 → Tasks 7, 9, 11 and 12; 8 → Task 2.
- **Choices the spec leaves to the plan.** The index keys `tbl:`, `tblmodel:` and `entname:`, and case-insensitive table identity, are internal resolver design: no route, model or public interface shows them. They follow K3b's `proto:` and K9a's `conv:csharp` key pattern, so a delta build stays correct. The `dir:` DNode key prefix never reaches the browser, because a `dir` node's answer `key` is `""`. MCP's `view domain takes no depth` follows spec §7's table (`domain` refuses `depth`) in the MCP's existing text form.
- **Order.** The worker tasks (1–4) come before the resolver (5–6), the walks (7–8), the routes (9–10), the CLI and MCP (11), the dashboard (12) and the docs (13), as Amendment 9 asks. Task 7 has no dependency, so it can run beside Tasks 1–6. Tasks that edit the same file are chained (5 → 6 on `graph_resolve.py`; 7 → 8 on `graph_walk.py`; 9 → 10 on `graph_view.py`).
