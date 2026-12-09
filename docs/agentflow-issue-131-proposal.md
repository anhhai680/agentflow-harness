# Spec: knowledge graph slice K9e — the domain map, module collapse and the schema reader

Status: proposed

**Depends on:** issue-118

Module `issue-131`, from GitHub issue #131 ("Knowledge graph K9e: the Domain tab, module collapse and graph_schema.py,
dropped from #118"). It is slice K9e of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (status `approved`),
which is the design. This spec does not repeat it. These parts hold as written: §4 "The schema is a domain source of
its own" and "Client state", §6 "K9e, on the map" and the Domain picker, the Commands lines marked K9e, Contracts C1
(`domain`, `module(..., expand=)`) and C3 (`view=domain`, `expand`, `why`, `cluster`, `list=entities`), and Decisions
17 and 35. K9v (`docs/agentflow-issue-118-proposal.md`) shipped the map, the pickers, the details panel and the
`clusters[].more` field (always 0 there). Its walks, routes, refusal texts and answer keys stay as built, except where
this spec says otherwise.

The run's define step settled nine questions (the run's `questions.md`, each answered as recommended). They are
product decisions. They are recorded under "Amendments", as the K9 proposal's Decision 49 asks ("changes to earlier
records are named here, not edited there"). In short:

- The run doesn't write `backlog.yml`. After merge, a human adds `agentflow-knowledge-graph-build-rev`. No k9e item is
  added, because `issue-131` tracks K9e.
- A domain drawing shows one repository. The multi-select only filters the Entity list.
- The domain view takes no `expand`. The target entity's readers are drawn in full, and every other entity's are
  collapsed into count nodes.
- Prisma client calls get `stores` edges to their `schema.prisma` model.
- Client state stays within its own repository. Joining a screen's body type to a backend entity waits for
  K9d-topology.
- The Module view's Directory picker gains "(whole repository)".
- A migrations directory is read as the union of its `CREATE` and `ADD FOREIGN KEY` statements.
- A convention join needs exactly one snake_case match, bare or with a plain `s`/`es` plural.
- K9e ships as one PR.

This spec also settles what the K9 proposal leaves to the slice: how tables, client state and `has` are stored, what
the `domain` walk draws and cuts, when `module` collapses, `EXPAND_MAX`, the readers' limits, the new parameters'
refusal texts and the `entities` list. Six points it could not settle on its own were put to a human and are recorded
under "Open Questions" as resolved (Decisions 7 to 13).

## Objective

Today the index has no domain picture.

- `agentflow/graph_walk.py:18`: `VIEWS = ("repos", "module", "flow", "trace")`. There is no `domain`.
- `module` (`graph_walk.py:262`) lists every file under a directory and cuts the list in kind order at the cap. It takes
  no `expand`. Past the cap, `graph_diagram.build` replaces the rest with one "and N more" node, and
  `clusters[].more` is always 0. This is the K9 proposal's Assumption 6 defect.
- `graph_view.NAMES` (`graph_view.py:47`) has no `expand` or `why`, so `why=1` is refused as `unknown parameter why`.
- `graph_choices.LISTS` (`graph_choices.py:29`) has no `entities`.
- `dashboard_ui/graph.js:6`: the tabs are `repos, module, flow-out, flow-in, card, trace`.
- `graph_model.NODE_KINDS` has no `table` or `state`, and `EDGE_KINDS` has no `has` or `maps`.
- No reader turns a migration, a `schema.prisma` or an EF Core model snapshot into facts. So a repository whose ORM has
  no adapter, or a front end whose model is its client state, has an empty domain (the K9 proposal's Assumption 14).

K9e adds:

- **The domain map.** Entities, tables and client state are the nodes, and `has` edges join them. The code and the
  entry points that use an entity hang off it. "Why" adds the doc that specifies each entity. It is offered as a
  dashboard tab, as `agentflow graph diagram domain` and through the MCP `graph_diagram` tool.
- **A module map that collapses.** A directory is one node. "Expand" opens it in place. A cut past the cap keeps the
  best-connected nodes and every edge between them, and counts what it dropped per cluster.
- **`graph_schema.py`.** A stdlib worker reader for SQL migrations, `schema.prisma` and Laravel migrations, plus EF
  Core's `*ModelSnapshot.cs` through the C# walker. These give `table` nodes and one `has` edge per foreign key, so a
  domain map needs no ORM adapter.
- **Client state.** Redux Toolkit, Zustand, Pinia and NgRx store definitions become `state` nodes with `has` edges to
  the types they declare.

The users are developers on the dashboard, and agents and people on the CLI and MCP. Success is the acceptance criteria
of issue #131, with the backlog criterion reworded by Amendment 1 (see "Success criteria").

## Assumptions

1. K9v (issue-118) is merged on `main`, along with K9a-cs, K9a-node, K9b, K9c-py, K9d-flow and K9w. So the map, the
   pickers, `/api/graph/node`, `/api/graph/choices`, `graph_walk.neighbours`, `Diagram.clusters`, `stores` edges and
   ORM `entity` wires all exist.
2. At resolve time, the resolver can read another file's facts through `scope.lookups.facts(file)`, as
   `_python_stores` does (`graph_resolve.py:1813`). A cross-file read accepts the staleness gap of the K9 proposal's
   Decision 29.
3. `graph_model.SCHEMA_VERSION` stays 2. K9 added `route` and six edge kinds without a bump, and the new kinds here are
   additive in the same way. Cached facts are extracted again through `EXTRACTOR_VERSIONS`.
4. The `python` fixture pack has the graph off, so the golden `explain` files cannot change.
5. Neither `graph_schema.py` nor the readers' modules are on `overlays.security.when_paths`. They still parse untrusted
   bytes, so the plan uses `security-and-hardening` and the `security-auditor` agent (issue #131 "Rules", K9
   "Boundaries").

## Design

### 1. The model (`graph_model.py`)

All of this is additive:

- **`NODE_KINDS` gains `table` and `state`**, and **`EDGE_KINDS` gains `has` and `maps`**. The K9 proposal names `has`
  (§4, §6) and the `table` key family (Amendments), and it lists "entity, table, client state" among the map's kinds. So
  these don't fall under its "Ask first: any new edge kind beyond the six" boundary. `maps` is the table↔entity join,
  an eighth stored kind that the K9 proposal doesn't name. A human approved it (Decision 7, Resolved Q1). Only the
  domain walk reads it, so `stores` keeps meaning "code reads or writes", and K2, K3 and K9b are unchanged.
- **`Facts` gains three fields.** `LATE_FIELDS` gains all three, so a cached row without them still loads:

  ```python
  @dataclass(frozen=True)
  class Table:
      name: str    # the table's name: an ASCII identifier, quoting and any schema prefix removed
      line: int
      model: str   # the entity or model name the schema writes for it (Prisma `model X`, the snapshot's `Entity("Ns.X")` last
                   # segment); "" for SQL and Laravel
  @dataclass(frozen=True)
  class ForeignKey:
      src: str     # the table (or Prisma model) that holds the key
      dst: str     # the table (or model) it references
      line: int
  @dataclass(frozen=True)
  class State:
      name: str    # the store definition's name (`cartSlice`, `useCart`, `useCartStore`, `cartFeature`)
      line: int
      types: tuple[str, ...]  # the type names its state declares, deduplicated, at most STATE_TYPES_MAX
  # Facts gains: tables: tuple[Table, ...] = (), fks: tuple[ForeignKey, ...] = (), states: tuple[State, ...] = ()
  ```

- **`WIRE_HOWS` gains `table`.** A written ORM-side mapping (`[Table("orders")]`, `__tablename__ = "orders"`,
  TypeORM `@Entity("orders")` or `@Entity({ name: "orders" })`) is `Wire("table", "<Class>", "<table>")`. A Prisma
  client call is `Wire("query", "<enclosing def>", "prisma:<model>")` (see §4).
- **The checks.** `check_facts` checks every new field with its own cap: `TABLES_MAX = 1000`, `FKS_MAX = 4000`,
  `STATES_MAX = 200` and `STATE_TYPES_MAX = 20` per file. A table or model name must match
  `TABLE_NAME = [A-Za-z_][A-Za-z0-9_]{0,63}`, and `State.name` and its types must match `_IDENT`. A reply that breaks a
  rule is refused, as today.
- **Versions.** `LANGUAGES` gains `schema`, and `EXTRACTOR_VERSIONS` gains `"schema": "1"`. These bump:
  - `csharp` to `5`: the model snapshot and `[Table]`.
  - `typescript`, `tsx` and `javascript` to `6`: client state, Prisma calls and `@Entity("name")`.
  - `python` to `6`: `__tablename__` (`5`) and a field's collection annotation as a `Bind` (`6`, Decision 13).

### 2. `graph_schema.py` (worker, stdlib)

**Which files.** `graph_select.language` returns `schema` for:

- a `.sql` file with a path segment named `migrations` or `migration` (case-insensitive);
- any `*.prisma` file;
- a `.php` file under `database/migrations/` (Decision 11: such a file is no longer read as coarse `php`, so
  `COARSE_VERSION` stays as it is).

`graph_worker.py` sends a `schema` file to `graph_schema.extract(path, text) -> Facts`. The C# walker calls
`graph_schema.snapshot(...)` for a file named `*ModelSnapshot.cs` whose class derives from `ModelSnapshot`. That rule
uses the library's names, as Decision 30 asks. Every reply goes through `check_facts`.

**The rules.** They are `graph_openapi.py`'s hostile-input rules:

- Nothing is executed or evaluated, and no `include`, `import` or URL is followed.
- The text is cut into statements by a linear scanner that knows quotes and comments. A statement over
  `SCHEMA_STATEMENT_MAX = 65_536` bytes is skipped and counted.
- Brackets and blocks nest at most `SCHEMA_DEPTH_MAX = 16` deep. A statement past that is skipped and counted.
- Every pattern is anchored and bounded, so none can backtrack without limit.
- A name is unquoted (`"x"`, `` `x` ``, `[x]`), and its schema prefix is dropped (`dbo.Orders` is `Orders`). It is
  kept only if it matches `TABLE_NAME`. Any other name is dropped and counted.
- Only names are kept. No column type, default, comment, string literal or SQL text is stored. Columns themselves are
  not stored: a column matters only as the source of a foreign key.
- Each skip reason gives one note with its count (fixed engine text, at most `NOTE_MAX`), for example
  `schema: 2 statements over 65536 bytes skipped`.

**What each source gives.** Migrations are a union (Amendment 7): drops and renames are ignored, and files are not
replayed in order.

| Source | `Table` | `ForeignKey` |
|---|---|---|
| SQL | `CREATE TABLE [IF NOT EXISTS] <name> (` | inline `REFERENCES <t>`, a table-level `FOREIGN KEY (...) REFERENCES <t>`, and `ALTER TABLE <name> ADD [CONSTRAINT <c>] FOREIGN KEY (...) REFERENCES <t>` |
| `schema.prisma` | each `model X { ... }`: the name is `@@map("t")`'s value when present, else `X`; `model` is `X` | a field with `@relation(fields: [...], references: [...])` gives `X -> <field's model>`. Only the side that writes `fields:` makes the edge, so there is one edge per key |
| Laravel | `Schema::create('t', ...)` | inside `Schema::create('t', ...)` or `Schema::table('t', ...)`: `foreign(...)->references(...)->on('u')` gives `t -> u`; `foreignId('x_id')->constrained('u')` gives `t -> u`; a bare `constrained()` gives `t -> x` (the column's stem), joined to a table only by §4's name rule |
| EF Core snapshot | `modelBuilder.Entity("Ns.X", b => { ... b.ToTable("T") ... })`, with `model` `X`. An entity with no `ToTable` gives no table and is counted | `b.HasOne("Ns.Y", ...)...HasForeignKey(...)` inside `Entity("Ns.X", ...)` gives `X -> Y`. A `HasMany(...).WithOne(...).HasForeignKey(...)` on the principal gives the same edge, which is deduplicated |

### 3. Client state (`graph_bind_script.py`)

These are new adapter rows in `graph_bind.py`, each read only in a file that imports the library (Decision 36):

| Library (import) | Store definition | Types declared |
|---|---|---|
| Redux Toolkit (`@reduxjs/toolkit`) | `const X = createSlice({...})` | `createSlice<...>` arguments, and the annotation or `as T` of the `initialState` it names (a same-file variable included) |
| Zustand (`zustand`) | `const X = create<T>()(...)` or `create<T>(...)` | the type arguments |
| Pinia (`pinia`) | `const X = defineStore(...)` | the type arguments, and the `state` function's return annotation |
| NgRx (`@ngrx/store`) | `const X = createFeature({...})` | the annotation of the `initialState` its `createReducer(...)` names |

`State.types` also holds the field type names of a same-file interface or type literal named in that list, one level
deep. A builtin or primitive name is dropped. Plain JavaScript has no types, so its state has no `has` edge but is still
a node.

### 4. Resolving (`graph_resolve.py`)

- **Tables.** A repository has one `table` node per table name. Its id is `node_id(repo_id, "table", path, name)`, where
  `path` is the first file, in path order, whose facts hold that table. The node's `name` is the key
  `table:<name>`, and `graph_view.KEY_KINDS` gains `table`. Its `signature` is `model <model>` when a source writes a
  model, else `""`. A file `contains` each table it defines first. The same table defined in another file adds only
  that file's foreign keys.
- **`has` from foreign keys.** A `ForeignKey` matches each of its names to a table: by table name first, then by a
  `model` name (case-insensitive). If both ends match exactly one table, it gives `has` from the src table to the dst
  table, `exact`. A bare Laravel `constrained()` stem uses the name rule below and is `heuristic`. With no match, there
  is no edge and the miss is counted in the file's notes.
- **`has` between entities.** A class is an entity when its own file's facts hold an `entity` wire for it (as
  `_python_stores` reads them) or a `table` wire. An entity class with a field `Bind` whose type resolves to another
  entity class, a collection's single type argument included, gives `has` to it. The edge is `exact` for one target
  and `heuristic` for several, and the targets are capped by `MAX_SAME_NAME`. For Python, the extractor
  (`graph_python.py`, `graph_bind_python.py`) gives a field annotated with a collection, such as
  `lines: list[OrderLine]`, a `Bind` with `type=<collection>` and `args=(T,)`, as it does for a plain, `Optional` or
  quoted annotation (Decision 13); the resolver then reads it like any other field `Bind`.
- **`has` from client state.** For each `State`, the resolver makes a `state` node, `node_id(repo_id, "state", path,
  name)`, at the definition's line. The file `contains` it. Each type name in `State.types` that resolves through
  `ScriptScope` gives `has` to that symbol, `exact` for one and `heuristic` for several. The definition's `symbol` node
  stays as it is: it is the state's code twin, and calls reach the twin.
- **Prisma client calls** (Amendment 4). In a file that imports `@prisma/client`, a member call `<x>.<model>.<op>(...)`
  where `<op>` is in `graph_bind.PRISMA_OPS` (`findMany`, `findUnique`, `findFirst`, their `OrThrow` forms, `create`,
  `createMany`, `update`, `updateMany`, `upsert`, `delete`, `deleteMany`, `count`, `aggregate`, `groupBy`) gives
  `Wire("query", <enclosing def>, "prisma:<model>")`. It resolves to `stores` from the enclosing symbol to each table
  whose `model`, with its first letter lowered, equals `<model>`. One match is `exact`, several are `heuristic`, and
  none gives no edge.
- **The join of a table and an entity** is written or by convention, and is drawn as one node (§5). It is stored as a
  `maps` edge from the entity symbol to the table (Decision 7):
  - **Written.** A `table` wire on a class, or a table whose `model` names exactly one entity class, gives `exact`.
  - **Convention** (Amendment 8). An entity class with no written mapping joins a table only when exactly one table
    equals its name in snake_case, compared case-insensitively, either bare or with a plain `s` or `es` appended. The
    edge is `heuristic`. With zero or several matches, there is no join.

### 5. The `domain` walk (`graph_walk.domain`)

```python
VIEWS = ("repos", "module", "flow", "trace", "domain")
TAKES["domain"] = ("symbol", "table", "state")
DOMAIN_GROUPS = (("routes", ("http", "rpc")), ("screens", ("screen",)), ("messages", ("msg",)), ("code", ()))
DOMAIN_DEPTH = 4           # the in-walk that finds the target's entry points (graph_walk.flow's default depth)
def domain(conn, root: Target | None, max_nodes: int, *, why: bool = False) -> Subgraph   # None = all entities
```

- **Entities.** The walk's entities are the `table` and `state` nodes, plus every `symbol` that is a `stores` target or
  has a `has` edge in or out. A joined entity and table are one node: it has the symbol's key, the label
  `<Class> (<table>)`, and the table's `has` edges moved onto it. An entity class with no query, no relation and no
  table is not drawn. That is a known limit, and the playbook says so.
- **The target** (API review). `resolve(conn, "domain", text)` takes, in this order, the first step that finds
  something winning: a store node id (any text with `:`, looked up with `graph_store.node`); a `table:<name>` key (the
  `table` nodes whose stored name equals the text); an exact name that `graph_store.search` finds among `symbol`,
  `table` and `state` nodes. A path is never a domain target, and the text is never opened. The found nodes are then
  kept only when they are entities (the "Entities" bullet above; a `table` joined to an entity counts as that entity). One
  left is the `Target`. Several are `Ambiguous`, answered `{"candidates": [...]}` as today. None, a kind outside
  `TAKES["domain"]` or a symbol that is no entity, is `Missing` with the fixed text `no such entity in the index`
  (never the typed text, unlike the other views' `no such target` text), which `graph_view` answers 404 and the CLI
  prints as its `error:` line. With a target, the walk draws:
  - the target and the entities it reaches over `has` in both directions, one hop;
  - the target's code (the source of each `stores` edge into the target or its joined table, and the callers of a state
    node's code twin), each with its edge;
  - the entry points of `DOMAIN_GROUPS` that `graph_walk.flow(direction="in", depth=DOMAIN_DEPTH)` reaches from that
    code, each joined to the code it reaches by a view-only `reaches` edge, from the entry point to the code. Like
    `link`, it is never stored. Its `DEdge.heuristic` is true, so the answer's `dashed` is true, when a hop of that
    path was `heuristic`. One entry point and one code node give one `reaches` edge with `count` 1.
- **Count nodes** (Amendment 3). Every other drawn entity's code is one keyless `more` node per entity, labelled
  `N code`, with one `stores` edge from the count node to the entity whose `count` is N (the distinct sources of
  `stores` edges into the entity or its joined table, plus a state's twin's callers). An entity with no code gets no
  count node. For the target only, the walk runs the in-walk, so a whole-domain drawing stays cheap. A count node's
  DNode `path` is `""`, so it has no `dir` cluster.
- **`DNode.source`** (a new field, default `""`; C1 is additive): `orm` for an entity symbol (joined to a table or
  not), `schema` for a `table` node that no entity joins, `state` for a `state` node, and `""` for every other node
  (code, entry points, docs, count nodes). Only `domain` sets it.
- **No target ("(all entities)").** Every entity and every `has` edge, with each entity's code collapsed as above.
- **`why`.** For each drawn entity, at most `WHY_PER_NODE` of the docs or sections that `specifies` it or its file,
  from the `specs` and `docs` rows of `WHY_ORDER`, are drawn as their own nodes (the store's node, of its stored kind,
  with a `key` only when that kind is `CLICKABLE`) with a `specifies` edge from the doc to the entity, the stored
  direction. A doc several entities share is drawn
  once. No doc text is read. A domain answer carries no per-node `why` pointers (§7); its docs are nodes.
- **The cut.** It works as in §6: the target, its `has` neighbours and its code come first, then by degree.

### 6. `module` collapse and expand (`graph_walk.module`)

```python
EXPAND_MAX = 8
def module(conn, root: Target | None, depth: int, max_nodes: int, *, expand: tuple[str, ...] = ()) -> Subgraph
    # root None or expand non-empty: the collapsed form. root must then be None or a directory Target
    #   (Target.prefix set); a node Target with expand raises ValueError.
    # expand: each value "<dir>/" (repository-relative, no leading "/", no empty, "." or ".." segment), a prefix of
    #   a path graph_store.files holds; more than EXPAND_MAX values or one the store doesn't hold raises ValueError.
    #   graph_view, the CLI and MCP refuse both first, so a request never reaches the raise (K9v's `cluster` pattern).
    #   Duplicates count once; a value that names no drawn dir node changes nothing.
DIR_ATTRS = ("path", "files", "dirs")  # graph_diagram._ATTRS gains "dir": DIR_ATTRS
# Subgraph gains (default empty, so every other walk is unchanged):
    attrs: Mapping[str, Mapping[str, object]] = {}    # DNode.key -> a dir node's attrs, filled only by the collapsed form
    dropped: tuple[tuple[str, int], ...] = ()         # (dir cluster label, nodes the walk's cut dropped there), sorted
# Diagram gains `attrs` (copied from the Subgraph). as_json reads the `attrs` argument first (repo and link nodes, as
# K9v), then Diagram.attrs (dir nodes), so the CLI's --json, which passes no argument, still gets a dir node's attrs.
```

- **When it collapses.** The collapsed form is used when the target is absent ("(whole repository)", Amendment 6) or
  when `expand` is sent. A file, doc or package target, or a directory target with no `expand`, keeps today's walk and
  its answer byte for byte. So does every CLI call with no `--expand` (issue #131 "Rules"; Decision 8 keeps collapse off
  by default for a directory target). The dashboard's Directory picker sends `target=<dir>` together
  with `expand=<dir>`, so the dashboard always draws the collapsed form.
- **The collapsed form.** The root is the target directory, or the repository's root. Its children are drawn: each
  file as itself, and each subdirectory as one `dir` node. A directory in `expand` is replaced by its own children, and
  this repeats for nested `expand` values. A `dir` node is not a store node. Its kind is `dir`, its answer `key` is
  `""`, its DNode `path` is its repository-relative path (for the `dir` cluster), and its label is its last segment.
  Its `attrs` are `{"path": "<dir>/", "files": N, "dirs": M}`: `path` is the same value the `dirs` choices row of that
  directory carries as its `id` (Decision 12), `files` the indexed files under it at any depth, and `dirs` its
  direct subdirectories. `CLICKABLE` doesn't gain `dir`, so `/api/graph/node` refuses it as today. The map's "Expand"
  on a `dir` node asks again with one more `expand=<attrs.path>`, never `view=neighbours`. The root itself is never a
  node: an `expand` equal to the root changes nothing.
- **Edges.** An edge between two drawn nodes is the sum of the file-level `imports`, `tests` and lifted `references`
  edges between the files under each, per kind, carried in `count`; a lifted `references` edge is dropped where an
  `imports` edge joins the same two nodes (#139). An edge inside one node is dropped. A file outside
  the root that a root file reaches within `depth` hops is drawn as its top-level directory's `dir` node, or as itself
  when it sits at the repository's root.
- **The cut** (also used by `domain`). It runs in the walk, so `build` receives at most `max_nodes` nodes and makes no
  cut of its own. Past `max_nodes`, the walk keeps the nodes with the highest degree. Degree is counted over all the
  walk's edges, before the cut, and ties go to the node id. It keeps every edge between kept nodes. Each cut node with
  a `path` is counted under its `dir` cluster label (`graph_diagram`'s rule: the first `CLUSTER_DEPTH` segments of its
  directory) in `Subgraph.dropped`, and `Subgraph.more` counts every cut node. In the answer:
  - `more` keeps K9v's meaning: every node not drawn (`Subgraph.more`, plus `build`'s cut, which is 0 here).
  - With `cluster=dir`, each listed cluster's `more` is its `dropped` count. A label whose nodes were all cut is still
    listed, with its count, after the clusters that have kept nodes, ordered by count, then by label; `CLUSTERS_MAX`
    still bounds the list, and a dropped count past it stays only in the top-level `more`.
  - With `cluster=links`, clusters come from the kept edges only (K9v's propagation), so every cluster's `more` is 0
    and the cut is reported by the top-level `more` alone.
  - So the sum of the clusters' `more` is at most the top-level `more`. The Mermaid text keeps K6's one `more` node,
    as K9v left it.
- **The limits.** At most `EXPAND_MAX` `expand` values. Each must be a directory the store holds: a prefix of an
  indexed file's path, checked against `graph_store.files`, and never opened or parsed as a filesystem path. A value
  is taken with or without its trailing `/` and normalised to `<dir>/` before the check.

### 7. `GET /api/graph` (`graph_view.py`)

`NAMES` gains `expand` and `why`, and `MAP_VIEWS` gains `domain`. The parameters after K9e are below; each is sent at
most once, except `expand`.

| Name | `repos` | `module` | `flow` | `trace` | `neighbours` | `domain` |
|---|---|---|---|---|---|---|
| `target` | refused | optional (absent: the whole repository) | required | required | required, a store node id | optional, 1 to 512 characters, resolved |
| `depth` | refused | 1 to 3, default 1 | 1 to 8, default 4 | refused | refused | refused |
| `direction` | refused | refused | `out` or `in` | refused | refused | refused |
| `cluster` | `dir` or `links` | `dir` or `links` | refused | refused | `dir` or `links` | `dir` or `links` |
| `expand` | refused | repeats, at most `EXPAND_MAX` | refused | refused | refused | refused |
| `why` | refused | refused | `1` | refused | refused | `1` |
| `max` | default 150 | default 150 | default 60 | default 60 | default 150 | default 150 |

**Refusals** (API review: K9v §2's numbered order, each step gaining K9e's checks; each a 400 with
`{"error": "<text>"}` and no browser value in any text):

1. A name not in `NAMES`: `unknown parameter <name>` (unchanged; `expand` and `why` are now names).
2. `send exactly one view`, or `view must be one of repos, module, flow, trace, domain, neighbours`. This text gains
   `domain`, and a `Changed` line says so.
3. A parameter the view does not take, checked in this order: `unknown parameter depth` (K6's text; `domain` takes no
   depth), `unknown parameter direction` (K9b's), `the repos view takes no target` (K6's), `the <view> view takes no
   cluster` (K9v's; `flow` and `trace`), then `the <view> view takes no expand` (every view but `module`) and `the
   <view> view takes no why` (every view but `flow` and `domain`).
4. `target`: required for `flow`, `trace` and `neighbours` as today. For `module` and `domain` it may be absent, but a
   sent one that is blank or repeated is `send exactly one target`. Too long: `target must be 1 to 512 characters`.
5. The values: `depth`, `max`, `direction` and `cluster` keep their texts; then `why` blank, repeated or not `1`: `why
   must be 1`; then `expand` sent more than `EXPAND_MAX` times: `expand may be sent at most 8 times`; then an `expand`
   value that is blank, over 512 characters, starts with `/`, or has an empty, `.` or `..` segment: `expand must name
   a directory the index holds` (checked with no store open).

After the parameters pass, in K9v's order: 409 `OFF`; 404 `graph_report.NO_INDEX`; then the target:

- `module`: a sent target resolves as today (`resolve`'s 404, 400 or `{"candidates": [...]}`). With `expand`, a target
  that resolves to a node (a file, doc or package) rather than a directory is 400 `expand needs a directory target`.
  Then each `expand` value is checked against `graph_store.files`: one the store doesn't hold is 400 `expand must name
  a directory the index holds`.
- `domain`: a sent target resolves by §5's rule: `{"candidates": [...]}` when ambiguous, else 404 `no such entity in
  the index`, the fixed text, for every `Missing`.

`view=module` with no target was a 400 (`send exactly one target`). It now draws the whole repository, and a `Changed`
line says so.

**The answer**, all additive. Every key below is present on every node and edge of every answer (K9v §2's rule),
including `flow`'s, `trace`'s and the run page's trace:

- `source` (a string) on every node: `DNode.source` (§5), so `orm`, `schema` or `state` only in a `domain` answer, and
  `""` elsewhere.
- `why` (a list) on every node: `[{"kind": "specifies", "ref": "path:line"}]`, the `DNode.why` pointers (C1's `Why`:
  `kind` one of `specifies`, `decision`, `item`, `run`, `contract`; `ref` `SAFE_ID`-gated, at most 512 characters, at
  most `WHY_PER_NODE` per node). It is filled only on a `flow` answer to `why=1`; otherwise it is `[]`. This is the
  per-node field K9v's Decision 13 moved to K9e. A `domain` answer's `why=1` draws doc nodes instead (§5), so its
  nodes' `why` stays `[]`.
- `attrs` on a `dir` node: `{"path", "files", "dirs"}` (§6), every key present; `{}` on every node but `repo`,
  `link` and `dir`, as today.
- The node `kind` value `dir`, and the edge `kind` value `reaches` (view-only, like `link`). `count` on a module edge
  between two collapsed nodes is the number of file-level edges it sums; on a domain count node's `stores` edge, the
  number of code nodes it stands for.
- `clusters[].more` filled, as §6's cut says.

An answer to a query that sends no new parameter is unchanged, apart from the `source` and `why` keys, which are `""`
and `[]` there.

`graph_diagram.CLICKABLE` gains `table` and `state`. `repo:` and `link:` keys still never reach the browser.

### 8. `/api/graph/node` and `/api/graph/choices`

- **`/api/graph/node`** accepts `table` and `state` ids (they are `CLICKABLE`); its parameters, refusals and their
  order are K9v §3's, unchanged. The 200 body gains one key, `relations`, present in every body as `route` is (K9v §3:
  every key present):

  ```json
  {"relations": {"out": {"has": {"rows": [{"id": "<store node id or \"\">", "kind": "table", "label": "<cleaned>"}],
                                 "more": 0}},
                 "in": {"stores": {"rows": [...], "more": 3}}}}
  ```

  - It is an object only for a `table` node, a `state` node and an entity symbol (§5's "Entities" rule), and `null`
    for every other node, so every other body only gains `"relations": null`.
  - The edges are the node's stored edges of every `EDGE_KINDS` kind (`contains` included), read by kind and
    direction; a kind with no kept row is absent, and a side with none is `{}`. `rows` are the far ends, sorted by
    `label`, then by store id, at most `RELATIONS_MAX = 20` per kind and side; `more` counts the kept far ends past
    the cap. `model`-trust and `pr` far ends are dropped before the count.
  - A row's `kind` is the far node's kind, its `label` is `graph_walk.node_label`'s, `clean`ed, and its `id` is the
    far node's store id when its kind is `CLICKABLE` (the id the panel may ask for next), else `""`. A row carries no
    path, signature, text or confidence; `degree` and `confidence` still give the store's counts.
  - `key` for a `table` node is its `table:<name>` key (`KEY_KINDS` gains `table`); for a `state` node it is `""`.
    `signature` stays `""` for both (only a symbol has one).
- **`list=entities`** (`graph_choices.LISTS` gains it) lists the serving repository's entities. The answer is K9v §5's
  body, with these rows and groups, in this order (a group with no rows is left out):
  - **`Entities`**: the entity symbols, `kind: "symbol"`, `key: ""`, `label` `_flow_label`'s, or `<Class> (<table>)`
    for one joined to a table (the same label the domain view draws).
  - **`Tables`**: the `table` nodes that no entity joins, `kind: "table"`, `key` the checked `table:<name>` key,
    `label` the table's name.
  - **`Client state`**: the `state` nodes, `kind: "state"`, `key: ""`, `label` the store definition's name.

  Every row's `id` is its store node id (what `view=domain&target=` takes), `inferred` is `false`, `counts` is
  `{"files": 0, "routes": 0, "tests": 0}` and `indexed_on` is `""`. Each group is sorted by label, then by id.
  `ROWS_MAX` and `more` count all groups together, as K9v's lists do, and `looked_for` is `""`.
- **The route's checks** are K9v §5's table, with two changes: the list refusal reads `list must be one of repos,
  dirs, entries, targets, entities` (a `Changed` line says so), and for `entities` `repo` may be absent. A sent `repo`
  that is blank or repeated is `send exactly one repo`, and one that is not the serving repository's own id is 404
  `no such repository in the workspace` or 400 `repo must be the repository this route serves`, as for the other
  lists. The page asks each chosen repository's scoped route (`/api/repos/<id>/graph/choices?list=entities`) and
  merges the rows itself. This replaces C3's repeated `repo` (Decision 9), so no route opens a sibling's store
  for rows.

### 9. The CLI and MCP

- `agentflow graph diagram domain [TARGET] [--why] [--max-nodes N] [--json]` and `agentflow graph diagram module
  [TARGET] [--depth N] [--expand DIR ...] [--max-nodes N] [--json]`. Both are refused inside a run, as every `graph
  diagram` is. The CLI's default cap stays 60. The contract (API review):
  - `diagram_sub` gains a `domain` subparser. Its `TARGET` is optional (`nargs="?"`, default `""`; absent means all
    entities), and it takes `--why` (`store_true`) and `--max-nodes`; no `--depth`. `module`'s `TARGET` becomes
    optional the same way and it gains `--expand DIR` (`action="append"`, default `[]`, each value through
    `_graph_path`). Because each view has its own subparser, `--expand` on another view and `--why` on another view are
    argparse's own refusals (exit 2), as `--direction` is today.
  - Checked before any store is opened, exit 2 with one `error:` line: more than `EXPAND_MAX` `--expand` values, `error:
    expand may be sent at most 8 times`.
  - Checked against the store, exit 1 with one `error:` line, as C2's `Missing` is: `error: expand needs a directory
    target`, `error: expand must name a directory the index holds`, and for `domain` `error: no such entity in the
    index`. A domain target that is `Ambiguous` prints C2's candidate lines, exit 1.
  - `--json` prints `graph_diagram.as_json` as today, so `graph diagram domain --json --max-nodes N` gives the same
    nodes and edges as `view=domain&max=N` for the same target, and `graph diagram module --json` gives a `dir` node's
    `attrs` (§6).
- MCP `graph_diagram` (`graph_mcp.check_arguments`, C4) gains `domain` in `view`'s enum, and two arguments:
  - `expand`: `{"type": "array", "items": <the text schema>, "maxItems": EXPAND_MAX}`, `module` only. Its texts follow
    `graph_impact`'s `path`: `expand must be a list of strings`, `expand takes at most 8 items`, `each expand must be a
    string of at most <ARG_MAX> characters`, then `_graph_path`'s own text.
  - `why`: `{"type": "boolean", "default": false}`, `domain` only, read with `_boolean`.
  - On another view, each is the tool error `view <view> takes no expand` or `view <view> takes no why` (the MCP's
    existing `view <view> takes no depth` form). `view module needs a target` and `view domain needs a target` are
    never returned: both targets are optional. A call with no new argument returns what it did before, except that a
    `module` call with no `target` now draws the whole repository instead of that error (a `Changed` line).
  - The tool's description text gains `domain`. The store-side refusals are `cmd_graph`'s exit-1 lines, so they reach
    the client as `isError` text, as today.
- `graph show` and `graph query` list `table` and `state` nodes like any other. `graph card`, the context pack, the
  impact groups and the prompts read no new kind in this slice.

### 10. The dashboard (`graph.js`, `graph_map.js`)

- `GRAPH_VIEWS` gains `domain`, drawn after `flow-in`. The bar is **Repositories** (a multi-select of the indexed
  repositories that the dashboard serves) › **Entity**, with "(all entities)" offered only when exactly one repository
  is chosen (Amendment 2).
- Choosing an entity draws its own repository's domain through that repository's scoped `/api/graph`. The URL is
  `#/graph/domain?repo=<id>&target=<id>[&why=1]`. A value that the lists don't hold is dropped and never echoed, as
  K9v does.
- **"Why"** is a toggle that sends `why=1`. **"Colour by"** gains **source**, read from the node's `source`.
- The Module bar's Directory list gains a first row, "(whole repository)", which sends no target (and so draws the
  collapsed form with no `expand`). A directory row sends `target=<row id>&expand=<row id>`. "Expand" on a `dir` node
  asks the same query again with one more `expand=<attrs.path>`, and the page replaces the drawn map with the answer
  (it is not a `neighbours` merge). Past `EXPAND_MAX`, the button is disabled with a fixed line. "Expand" on any other
  keyed node stays K9v's `view=neighbours` merge.
- The details panel of a `table`, `state` or entity node lists `relations` out and in by edge kind, as text.
- The cap line reads each cluster's `more`. Every label is set as text, and the `innerHTML` scan still passes.

### 11. Docs, changelog and version

- Playbook §18 "The map" gains the domain view and the module collapse and expand. Its "What the index reads" text gains
  the schema reader and client state, with their known limits:
  - migrations are read as a union;
  - the convention join's rule;
  - Prisma client calls are read only in files that import `@prisma/client`;
  - `database/migrations/*.php` files are read as `schema`;
  - an unqueried, unrelated entity class is not drawn.
- `ARCHITECTURES.md` and `CLAUDE.md` gain `graph_schema.py`, the new kinds and the `domain` view.
- A changelog `Added` line and three `Changed` lines (the view list text; the choices route's list text; and
  `view=module`, `graph diagram module` and the MCP `module` call with no target drawing the whole repository instead
  of refusing), plus the
  minor version bump in `pyproject.toml` and `pack.ENGINE_VERSION`.
- No config key is added, so playbook §14 and `config_edit.py` don't change.
- The PR body names the human follow-up of Amendment 1.

## Commands

```bash
# What K9e adds (no config key):
agentflow graph diagram domain [TARGET] [--why] [--max-nodes N] [--json]
agentflow graph diagram module [TARGET] [--expand DIR ...] [--max-nodes N] [--json]
#   GET /api/graph?view=domain[&target=ID][&why=1][&max=N][&cluster=dir|links]
#   GET /api/graph?view=module[&target=DIR][&expand=DIR ...]
#   GET /api/graph?view=flow&target=...&why=1
#   GET /api/graph/choices?list=entities[&repo=ID]
# each also under /api/repos/<id>/…

# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_schema.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate   # 0 warnings
```

## Project structure

```
agentflow/graph_model.py          table, state, has; Table, ForeignKey, State; WIRE_HOWS "table"; caps; versions
agentflow/graph_select.py         the `schema` language: migrations .sql, *.prisma, database/migrations/*.php
agentflow/graph_schema.py         NEW worker, stdlib: SQL, Prisma, Laravel; snapshot() for the C# walker
agentflow/graph_worker.py         sends `schema` files to graph_schema
agentflow/graph_syntax_csharp.py  (or its walker module) *ModelSnapshot.cs; `[Table]` wires
agentflow/graph_bind.py           client-state rows, PRISMA_OPS, ORM-side table mapping rows
agentflow/graph_bind_script.py    state facts, Prisma query wires, `@Entity("name")`
agentflow/graph_bind_python.py    `__tablename__` wires
agentflow/graph_resolve.py        table and state nodes, has, Prisma stores, the table-entity join
agentflow/graph_walk.py           VIEWS, domain(), module(..., expand=), EXPAND_MAX, the cut by degree
agentflow/graph_diagram.py        CLICKABLE, dir attrs, `source`, `reaches`, clusters' `more`, per-node `why`
agentflow/graph_view.py           NAMES, MAP_VIEWS, the parameters and refusals, relations in node()
agentflow/graph_choices.py        LISTS gains entities
agentflow/flow.py                 graph diagram domain, --why, --expand
agentflow/graph_mcp.py            graph_diagram's domain, why, expand
agentflow/dashboard_ui/graph.js   the Domain tab, the pickers, Why, Colour by source, (whole repository), relations
agentflow/dashboard_ui/graph_map.js  Expand on a dir node, the per-cluster cap line
agentflow/tests/fixtures/graph/k9e-*  the fixtures below
docs/agentflow-playbook.md, ARCHITECTURES.md, CLAUDE.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py
```

## Testing strategy

- **Fixtures (synthetic, invented names):**
  - `k9e-sql`: SQL migrations with an inline `REFERENCES`, a table-level `FOREIGN KEY`, a later `ALTER TABLE ... ADD
    FOREIGN KEY` and a `DROP TABLE` that is ignored. It also has a Laravel migration directory with `Schema::create`,
    `Schema::table`, `constrained('t')` and a bare `constrained()`.
  - `k9e-prisma`: models, `@@map` and `@relation`, and a TypeScript service that imports `@prisma/client` and calls
    `prisma.order.findMany`.
  - `k9e-front`: a Redux slice, a Zustand store, a Pinia store and an NgRx feature, each with a declared type, plus one
    plain JavaScript store.
  - `k9e-efcore`: a `*ModelSnapshot.cs`, a `DbContext` and an entity with `[Table]`.
  - `k9e-hostile`: a statement over `SCHEMA_STATEMENT_MAX`, a non-ASCII and an over-long table name, a quoted name
    holding SQL, blocks nested past `SCHEMA_DEPTH_MAX`, and an unterminated quote.
- **`test_graph_schema.py`** (the worker functions, directly):
  - each source gives its expected tables and keys;
  - each hostile file gives a bounded result, its note and no stored name that fails `TABLE_NAME`;
  - no column type, comment or literal appears in the facts.
- **`test_graph_model.py`**:
  - `check_facts` has a case per new field: over the cap, the wrong type, a bad name, and a cached row without the
    fields (it loads and is extracted again);
  - the new `EXTRACTOR_VERSIONS`.
- **`test_graph_domain_k9e.py`** (build, then walk):
  - the migrations-only and Prisma fixtures draw one `has` per foreign key;
  - the front end draws `state` nodes with `has` edges;
  - the Prisma call gives `stores` to its model;
  - a written join is `exact`, a convention join is `heuristic`, and two candidates give no join;
  - a target draws its code and its entry points with `reaches`, and other entities show count nodes;
  - `why` draws the specifying doc once;
  - the CLI's `--json` equals `view=domain` for the same target and cap.
- **Module:**
  - a below-cap directory target with no `expand` is byte-identical to before;
  - the whole-repository form draws the top-level directories;
  - `expand` opens one in place, nested;
  - past the cap, every edge between kept nodes is kept, and `clusters[].more` sums to the cut;
  - a ninth `expand`, or one naming no indexed directory, is refused without echoing it.
- **`test_graph_view.py` and `test_graph_choices.py`:**
  - every new refusal text, in order, with no browser value;
  - `why` on `flow` adds per-node pointers only when sent;
  - `/api/graph/node`'s `relations` are capped and hold no doc text;
  - `list=entities` is grouped and capped, and refuses a non-serving `repo`.
- **`test_graph_mcp.py`:** `graph_diagram` with `view: domain`, `why` and `expand`, and the old calls unchanged.
- **`test_dashboard_js.py`:**
  - the Domain tab's URL round-trips, and a URL value the `entities` list lacks is dropped;
  - "(whole repository)" sends no target, and Expand on a `dir` node adds one `expand`, disabled past `EXPAND_MAX`;
  - Colour by source gives the expected sets;
  - the `innerHTML` scan passes.
- **Frozen things stay frozen:**
  - the golden `explain` files;
  - K2's context pack, K3's impact groups, K8's tools with no new argument, `graph card`, and every `/api/graph`
    answer that sends no new parameter (apart from `source: ""`).
- The repository's rules: run the files a task touched while working, and the full suite with
  `uvx ruff@0.17.4 check .` before the PR.

## Boundaries

- **Always:**
  - read schema bytes only in the worker, through `check_facts`;
  - mark a convention join and every ambiguous edge `heuristic`;
  - clean labels with `graph_diagram.clean`;
  - check every browser value against the store, and echo none;
  - set every label as text;
  - keep each answer with no new parameter unchanged.
- **Ask first:**
  - any stored edge kind beyond `has` and `maps` (a human approved `maps`, Decision 7);
  - a config key;
  - reading a file family beyond the four sources above;
  - letting `table` or `state` nodes into a prompt.
- **Never:**
  - execute, import or evaluate repository code or SQL;
  - store a column type, a default, a comment, a literal or a connection string;
  - follow an include, import or URL;
  - add a project-specific name or naming convention to the engine;
  - add a third-party dependency (the readers are stdlib, and the worker's tree-sitter pins don't change);
  - write `backlog.yml` in the run.

## Success criteria

Measured on the fixtures, by the tests above. They are issue #131's acceptance criteria; the first one is reworded by
Amendment 1.

1. The run leaves `backlog.yml` alone, and `bin/agentflow validate` prints `0 warnings`. The PR body names the human
   follow-up: `agentflow backlog add` for `agentflow-knowledge-graph-build-rev`.
2. The Graph tab shows a **Domain** tab. Each entity's domain map is reachable with the pickers alone, and a copied URL
   opens the same view. A URL value the `entities` list doesn't hold is dropped.
3. Clicking an entity opens a details panel with its kind, repository, `path:line`, and relationships out and in by edge
   kind. With "Why" on, its specifying doc is drawn as a node.
4. `agentflow graph diagram domain --json` and `view=domain` give the same nodes and edges for the same target and cap.
5. **A domain map needs no ORM adapter.** The migrations-only fixture draws its tables with one `has` edge per foreign
   key, and so does the `schema.prisma` fixture.
6. The front-end fixture draws its client state as `state` nodes with `has` edges.
7. `module` past the cap keeps every edge between its kept nodes and reports what it cut per cluster. `--expand DIR`
   and the "Expand" button open a directory in place, and more than `EXPAND_MAX` expands are refused.
8. The `graph_schema.py` fixtures (an oversized statement, a hostile name, a deeply nested block) each give a bounded
   result and a note, and nothing beyond cleaned names is stored.
9. `test_portability.py`, `validate`, the golden `explain` files and `uvx ruff@0.17.4 check .` pass. `test_packaging.py`
   passes with the version bump and the changelog entry.

## Out of scope (deferred)

- `graph build --rev`: its own backlog item, `agentflow-knowledge-graph-build-rev`, which a human adds (Amendment 1).
- A repository "kind" filter (#118 Amendment 3).
- The Trace picker with an `items` list (#118 Decision 10).
- Commands and jobs (K9f) and PHP by patterns (K9p). The Eloquent-style criterion (K9 success criterion 17's PHP part)
  and `$table` move to K9p.
- Joining a screen's body type to a backend entity over a confirmed link. It waits for K9d-topology (Amendment 5).
- Java's `@Table` and Spring Data entities. Java has no call facts yet (`CALL_FACT_LANGS`), so they go with Java's K9c
  slice.
- Cross-repository domain edges, and a shared-table grain (K9 Open Question 10).
- A canvas or WebGL renderer. SVG stays at 300 nodes at most.
- The "a run ticks a human follow-up nobody does" gap.

## Amendments

These come from the define step's questions (the run's `questions.md`, each answered as recommended):

1. **The backlog** (q1). The run doesn't touch `backlog.yml`, which is a forbidden path in every run of a backlog pack
   (`config._backlog_forbidden`). After merge, a human adds only `agentflow-knowledge-graph-build-rev` with
   `agentflow backlog add`. No k9e item is added, because `issue-131` tracks K9e. Issue #131's step 1 and first
   acceptance criterion become a human follow-up that the PR body names.
2. **One repository per domain drawing** (q2). The Repositories multi-select only filters the Entity list. Choosing an
   entity draws that entity's repository. "(all entities)" is offered only when exactly one repository is chosen. There
   are no cross-repository domain edges in this slice.
3. **No `expand` for `domain`** (q3). The target entity's code and entry points are drawn in full, up to the cap. Every
   other entity's code is collapsed into one keyless count node. The map's existing "Expand" (`view=neighbours`) opens
   an entity in place.
4. **Prisma's `stores` edges ship here** (q4). This closes the K9 proposal's Decision 35.
5. **Client state stays in its own repository** (q5). The §4 sentence about a screen's body type next to the backend
   entity "over the confirmed link" waits for K9d-topology.
6. **"(whole repository)"** (q6). The Directory picker gains it, which closes #118's Decision 7.
7. **Migrations are a union** (q7). Every `CREATE TABLE` and `Schema::create`, plus the foreign keys that `ALTER TABLE
   ... ADD [CONSTRAINT ...] FOREIGN KEY` and `Schema::table` add. Drops and renames are ignored, and files are not
   replayed in order. Playbook §18 states this as a known limit.
8. **The convention join** (q8). A join needs exactly one table equal to the class name in snake_case,
   case-insensitive, bare or with a plain `s`/`es` plural. It is drawn dashed (`heuristic`).
9. **One run and one PR** (q9). The plan puts the worker (`graph_schema.py`, client state) first, and the views and the
   dashboard after it.
10. **Count nodes replaced** (issue #149). Amendment 3's count nodes and §5's "Count nodes" bullet are replaced by
    `docs/agentflow-issue-149-proposal.md`'s `uses`: the count on the entity, its label line and radius, and "Show the N
    places".

This spec's own change to the approved contract: C1's `module(conn, root: Target, ...)` becomes `root: Target | None`.
That is what the K9 Commands line `graph diagram module [TARGET]` and Amendment 6 need.

## Decisions

1. **Collapse only where it is asked for.** A query that names no new parameter is unchanged, which issue #131's
   "Rules" require. The dashboard always asks for the collapsed form (Decision 8).
2. **`EXPAND_MAX = 8`.** C3 leaves the value to K9e. Eight nested opens are enough for a deep tree, and the answer stays
   under the cap.
3. **The cut keeps by degree, and every edge between kept nodes.** It follows the K9 proposal's success criterion 8,
   and `module` and `domain` share it.
4. **`reaches` is view-only, like `link`.** The domain view joins an entry point to the code it reaches without
   drawing the whole flow. The flow view is one click away.
5. **A state node sits beside its code twin.** A `symbol` row carries no def kind, so a separate `state` node is the
   only way to mark a store without changing the symbol rows that K2, K3 and K9b read.
6. **Names only.** The schema reader keeps table and model names and foreign-key ends, and nothing else. That is the
   least it needs to draw the domain.
7. **A `maps` edge joins a table to its entity** (Resolved Q1; a human confirmed this boundary decision). `EDGE_KINDS`
   gets an eighth stored kind, from the entity symbol to its table: `exact` when written (`[Table]`, `__tablename__`,
   `@Entity`, `@@map`, `ToTable`, `$table`), `heuristic` by convention. `stores` keeps meaning "code reads or writes",
   so a never-queried entity is still merged with its table. Only the domain walk reads `maps`. Rejected: reusing
   `stores` (draws a never-queried entity as a reader), and storing no join (throws away the written mappings).
8. **A directory target collapses only where asked for** (Resolved Q2). `module` uses the collapsed form with no target
   or with `expand`. The CLI's `graph diagram module DIR` and every existing test stay byte for byte, and the
   dashboard always sends `expand`. Rejected: collapsing every directory target, which would change the CLI's output.
9. **`list=entities` takes one `repo`** (Resolved Q3). It is the serving repository. The page calls each chosen
   repository's scoped `/api/repos/<id>/graph/choices` route and merges the rows. This replaces C3's repeated `repo`
   and adds no sibling-store read.
10. **`has` joins entities only** (Resolved Q4). A typed field makes `has` only when its declared type, or a
    collection's single type argument, resolves to another entity class. Value objects and DTOs stay out of the domain
    map.
11. **A Laravel migration is `schema` only** (Resolved Q5). A `.php` file under `database/migrations/` loses its coarse
    PHP definitions, which carry no graph value, and `COARSE_VERSION` isn't bumped.
12. **A `dir` node's `attrs` carry `path`** (Resolved Q6). It is the repository-relative `<dir>/`, the value of that
    directory's `dirs` choices row `id`. The browser sends it back only as `expand`, which the server checks against
    `graph_store.files`. This amends K9v §1's sentence "the cluster label is the only path text in a diagram answer"
    for `dir` nodes, and that sentence isn't edited there. `dir` doesn't join `CLICKABLE`.

13. **Python's collection field gives a `Bind`** (Resolved Q7). The Python extractor, not the resolver alone, turns
    `lines: list[OrderLine]` into `Bind(type=<collection>, args=(T,))`, and `EXTRACTOR_VERSIONS["python"]` is bumped to
    `6` so cached facts are read again. This reaches `graph_python.py`, `graph_bind_python.py` and `graph_model.py`
    beyond Task 6's file list, and the literals that pin the version are updated.

## Open Questions

None.

**Resolved (2026-12-08, each as recommended)**

- **Q1 — How is a table↔entity join stored?** A: an eighth stored edge kind `maps`, entity symbol to table, `exact` when
  written and `heuristic` by convention, read only by the domain walk (Decision 7; §1, §4, Boundaries "Ask first").
- **Q2 — Does a directory target collapse by default?** A: no. The collapsed form only with no target or with `expand`;
  the CLI keeps today's output unless `--expand` is given (Decision 8; §6, Decision 1).
- **Q3 — `list=entities` and several repositories.** A: one `repo`, the serving one; the page merges each repository's
  scoped route (Decision 9; §8).
- **Q4 — Which `has` edges does a typed field make?** A: only to another entity class, a collection's single type
  argument included (Decision 10; §4).
- **Q5 — Is a Laravel migration still read as PHP?** A: no, it is `schema` only and `COARSE_VERSION` is unchanged
  (Decision 11; §2).
- **Q6 — How does the map name the directory a `dir` node's "Expand" opens?** A: `attrs.path`, the repository-relative
  `<dir>/`, the `dirs` row's `id`; no `CLICKABLE` change (Decision 12; §6, §7).
- **Q7 — Python's `lines: list[OrderLine]` produces no field Bind.** A: extend the Python extractor so a collection
  annotation gives `Bind(type=<collection>, args=(T,))` and bump the `python` extractor version to `6`, rather than
  accepting plain, `Optional` and quoted annotations only (Decision 13; §1, §4). Decided during Task 6 of the build.

## Next step

After approval: `writing-plans`, writing `docs/plans/2026-12-08-issue-131-<slug>.md`. The plan uses
`security-and-hardening` and the `security-auditor` agent for `graph_schema.py`, the readers and the new
`/api/graph` parameters, and orders the worker tasks before the views and the dashboard.
