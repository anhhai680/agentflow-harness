# Spec: knowledge graph slice K9b — the flow and the card

Status: proposed

**Depends on:** agentflow-knowledge-graph-k9a-cs (its edges; K9a-node may ship before or after this slice)

Slice K9b of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (status `approved`). That proposal is the
design, and this spec does not repeat it: §3 "The flow (K9b)", §7 "Cost", Contracts C1, C2, C4 and C6, and Decisions
1 to 49 hold as written. The edges this slice walks (`handled_by`, `calls`, `inherits`, `binds`, `stores`, `renders`)
and their confidence rules are K9a-cs's (`docs/plans/2026-12-05-agentflow-knowledge-graph-k9a-cs.md`, Tasks 8 to 11).
K6's walk, `resolve`, `Subgraph`, `graph_diagram.build`, the Graph tab and K8's server stay as built except where this
spec says otherwise.

This spec settles:
- the exact step rules of the walk, out and in, over K9a-cs's edge shapes (a `binds` edge joins types, not methods);
- what a flow does in a language that has no call facts yet (Python, Java, Go, and TypeScript and JavaScript before
  K9a-node), which includes agentflow's own repository;
- the outline's and the card's text, their caps, and what `--why` may carry;
- what of §7 ships here: the MCP tools, `format` and `repo`, and the `edges(dst, kind)` index. The prompt part of §7
  (the card and the one-level flow in `{context}`) moves to a slice of its own, K9b-ctx;
- the CLI shape of `graph card` (no positional repository).

Where this spec differs from the K9 proposal's text, the difference is listed under "Amendments".

## Objective

After K9a-cs the store knows which method handles a route, what each method calls, which implementation an injected
interface stands for and which entity a method stores. Nothing reads it: `graph flow` does not exist, and
`graph diagram flow` still starts at a route's whole file and fans out to every sibling endpoint's references
(K9 Assumption 3). K9b makes those edges answer the question:

- **A developer** types `agentflow graph flow "http:POST:/api/orders"` and reads, as an outline, the handler, what it
  calls, through the interface to the implementation the wiring names, down to the entity it stores and the HTTP calls
  that leave the repository, each step with its `path:line` and its confidence, and, with `--why`, the spec section,
  decision and backlog item that explain it.
- **The same developer, before a change**, types `agentflow graph flow Order --direction in` and gets the endpoints
  that reach the entity and the tests that exercise them.
- **An agent** asks the same through the MCP server (`graph_flow`, `graph_card`), in the outline by default, about
  this repository or, with `repo`, an indexed sibling of the workspace; and a read-only role in a run may run
  `graph flow` and `graph card` on its pinned snapshot.
- **Someone new to a repository** types `agentflow graph card` and gets one page: its entry points grouped by the
  type or file that declares them, its entities and the docs that specify them, its packages, its test count and its
  index's commit and age.

Success is K9 Success criteria 1, 3, 4, 5, 6 and 12 (as far as one repository goes) holding on the fixtures, and the
flow being useful, if coarser, in the languages K9a has not reached yet.

## Assumptions

Read from the code on 2026-12-05 (`main` at 4c50bdc, and K9a-cs's branch at Task 6 of 13).

1. **K9a-cs's edge shapes.** `handled_by` is route → method (an inline handler is its own definition); `calls` is
   method → method, or method → class for a `construct`; `inherits` is class → class; `binds` is type → type for a
   registration or an implementation (an `exact` registration beside `heuristic` implementation edges to the same
   target), and request type → handler method for a mediator; `stores` is method → entity class, always `heuristic`;
   `renders` is action or page model → view file, or component → component. A call to an inherited member already
   resolves to the supertype's member, so `inherits` adds no step a flow needs. The resolver constants
   `graph_resolve.HANDLER_WINDOW` (3, the line window of the `handled_by` rule) and `INHERIT_DEPTH` (4) are K9a-cs
   Task 8's, not yet on its branch; this spec uses them by those names.
2. **Only C# makes them in K9a-cs.** Every other language's `Ref.how` and `Route.handler` are `""`; its files have
   `references`, `tests` and, for routes, nothing to a handler. A coarse-read file never makes them.
3. **`graph_walk.flow`** takes `(conn, root, depth, max_nodes, links, here)`, starts at a route's file and every symbol
   in it that references something (`_flow_roots`), and steps by `imports` and `references` (`_calls_out`). Its
   `link` nodes come from the gated links of files the walk reached. `DEPTHS["flow"]` is `(4, 8)`; `HARD_STOP` is 10.
4. **Nodes carry `path`, `line` and `end`**, so a symbol's span is known without reading a blob.
5. **HTTP calls (K3c)** are stored per file as checked `call:<METHOD>:<template>` keys with their lines (`graph show`
   lists them); a call that matches a route of the same repository makes a `heuristic` `references` edge from the
   calling file to the route. Nothing ties a call to the method that makes it.
6. **`tests` edges** go from a test file or test symbol to the file it exercises (`heuristic`).
7. **`graph_store.why`** returns, for node ids, the groups `docs`, `runs`, `items`, `specs`, `plans`, `decisions`,
   `prs` and `answers`, each capped. K2's `context_pack` never lets an `answer` or `pr` node into a prompt.
8. **The store** has `edges_dst` on `(dst)` and `SCHEMA_VERSION` 2; K9a-cs does not change the schema version.
9. **The MCP server** serves one repository; each tool runs `flow.cmd_graph` with `--json` and returns its stdout
   (`graph_mcp.call_tool`). `agents.GRAPH_READ` is `("status", "query", "show", "why", "impact")`.
10. **The Graph tab** (`dashboard_ui/graph.js`) offers `module`, `flow`, `trace` (and `repos`); `/api/graph` takes
    `view`, `target`, `depth` and `max`. K9v, which replaces the drawing, has not shipped.

## Design

### 1. The walk out

`graph_walk.flow(..., direction="out")` builds layers from the target:

- **Layer 0.** For a route: the route and every symbol it is `handled_by`. For a symbol: the symbol. For a file: the
  file and its own top-level symbols (at most `max_nodes`). A route with no `handled_by` edge gets the **walk-time
  handler** of §3.
- **Steps from a method or function**, in this order, each target once:
  - `calls` to a method or function: a step to it;
  - `calls` to a class (a `construct`): a step to the class;
  - `stores`: a step to the entity class, which takes no further step out;
  - `renders`: a step to the view file or component; a component steps on, a file does not;
  - each HTTP call (Assumption 5) whose line lies in the method's span `[line, end]`: a `call` node (§6).
- **Steps from a class**: its `binds` targets (a mediator request to its handler method). A class takes no other
  step out; its members are reached only by calls.
- **The interface hop.** When a step reaches `T.m` and `T` (the symbol named by the part before the last dot, in the
  same file) has `binds` targets, `T.m` steps to each target type's member `m`: the symbol `U.m` in `U`'s file, else
  the first `m` found up `U`'s `inherits` edges, at most `graph_resolve.INHERIT_DEPTH` levels, else `U` itself. Each
  is a branch (§1, fan-out, below).
- **Fan-out.** A node with several `binds` targets shows each as its own branch, `exact` targets first, then
  `heuristic` ones, each by node id. When an `exact` and a `heuristic` edge reach the same target, it is one branch,
  `exact`. `DNode.branches` is the number of distinct targets, and none is dropped below `max_nodes`.
- **Not a step** unless `--all-edges`: `inherits`, and `references` that no step above covers (a type mention is
  context). With `--all-edges` they are steps too, drawn as their stored confidence.
- **Links.** K6's `link` nodes stay as built: a confirmed, gated link row whose consumer path is a file of a walked
  node gives a `link` node. Continuing into the sibling's store is K9d's.
- A node is expanded once. A cycle ends where it closes.

### 2. The walk in

`--direction in` walks the same edges backwards from the target, and the answer's edges keep their real direction
(caller → callee):

- **Layer 0.** For a symbol: the symbol. For a class: the class and its own members (symbols named `<Class>.*` in its
  file, at most `max_nodes`). For a route: the route. For a file: the file and its own top-level symbols.
- **Steps into a method or function:** each `calls` source; each `renders` source; for a member `U.m` of a type that is
  a `binds` target of `T`, the member `T.m` (or `T` itself when it has no `m`); for a handler method that is a
  mediator `binds` target, the request class; each route that is `handled_by` it (or, without the edge, whose
  walk-time handler it is, §3).
- **Steps into a class:** each `stores` source, each `construct` `calls` source, each `binds` source.
- **A route is a stop.** It is an entry point, so nothing is walked in from it in K9b (K9d continues across a
  confirmed link).
- **Tests** are always listed in `in` (§4). With `--all-edges`, reversed `references` and `inherits` are steps.

K9 Success criterion 3 holds by construction: every step out has its reverse step in.

### 3. Languages with no call facts yet

`graph_walk.CALL_FACT_LANGS = ("csharp",)`. K9a-node and K9c each add their languages in their own PR. A file whose
language is not in it, or that was read coarsely, is a **fallback file**:

- **The walk-time handler.** A route with no `handled_by` edge is handled by the innermost symbol of its file whose
  span holds the route's line (a **type** is never that symbol: one with members named `<name>.<x>` in its file is
  skipped, so a route line inside a class body, as with Spring or NestJS annotations, falls through to the window rule
  and finds the method below it, as `graph_resolve`'s methods-only `handled_by` rule does; Decision 11), else the first
  symbol that starts within `graph_resolve.HANDLER_WINDOW` lines below it
  (a decorator sits above its function), as a `heuristic` `handled_by` edge in the answer only. The store is not
  written. This applies to a route in any language, so a C# route K9a-cs could not tie (a top-level local function)
  gets the same treatment.
- **Steps.** From a symbol in a fallback file, its `references` to symbols and routes are steps (K6's `_calls_out` for
  a symbol), each drawn `heuristic` whatever its stored confidence, because a mention is not a proven call. In `in`,
  the reversed `references` from symbols are steps, `heuristic`. HTTP calls are `call` nodes as in §1.
- **Said once.** The answer carries `fallback`: the sorted languages whose files used these rules; the outline prints
  `note: no call facts for <langs> yet; steps from these files are references (heuristic)`.

So the sibling-callee defect (K9 Success criterion 1) is fixed in every language: no walk starts at a whole file any
more for a route.

### 4. Tests and `--why`

- **Tests are pointers, never nodes.** A test reaches the walk when a `tests` edge's target is a walked node or the
  file of one. `Subgraph.tests` holds their `path:line`, sorted, at most `TESTS_MAX` (20), and `tests_total` all of
  them. `in` always fills them; `out` only with `--include-tests`.
- **`--why`** gives each kept node at most `WHY_PER_NODE` (3) pointers from `graph_store.why` on the node and, for a
  symbol, its file, in this order: `specs` and `docs` (kind `specifies`), `decisions` (`decision`), `items` (`item`),
  `runs` (`run`). A route also gets a `contract` pointer: the checked key of the contract document's operation with
  the same key (K3b), with its `path:line`. `plans`, `prs` and `answers` are never used. Each `ref` is a `path:line`,
  a node id or a checked key that passes `context_pack.SAFE_ID`; nothing else of the node (title, summary, text) is
  carried. `why` is looked up only for the nodes the answer keeps.

### 5. Bounds

`--depth` defaults to 4 (1 to 8, `DEPTHS["flow"]`), `--max-nodes` to 60 (1 to 300), and `HARD_STOP` holds. A node
whose children the depth or the cap left out carries `cut`: how many distinct step targets were not added under it.
The answer's `more` counts nodes the cap dropped in all, and `stopped` stays K6's `HARD_STOP` flag. The walk applies
the cap itself: it keeps `max_nodes` nodes in breadth-first order, computes each node's `cut` against that cap, and
sets `Subgraph.more` to the distinct nodes it found past the cap (up to the hard stop). `flow_lines` and `flow_json`
keep their signatures and read `sub.more`; `graph_diagram.build` adds `sub.more` to its own "and N more" count.

### 6. HTTP calls in the walk

A `call` node stands for one stored HTTP call: its id is `call:<METHOD>:<template>@<path>:<line>` built from the
checked key, its label is `graph_report`'s existing call text (`calls GET /v1/users/{}`), and it is reached from the
method whose span holds its line, by an edge of kind `http`, `heuristic`. Each route of the same repository that
`graph_http.match`es its key (the K3c rule, at most `graph_http.ROUTES_PER_CALL`, 10) is a further step,
`heuristic`, and the flow goes on through that route's handler. A `call` node that matches no route here is
`leaves: true` (`-> leaves repository`). The call node is a walk node only; the store is not written.

### 7. The outline

`graph flow` without `--json` prints the outline. It is ASCII only, because an MCP reply is JSON and every non-ASCII
character becomes six bytes there:

```
$ agentflow graph flow "http:POST:/api/orders" --depth 3 --why
flow out from route POST /api/orders   (index 1a2b3c4d, 2026-12-05)
route POST /api/orders                    Api/Orders.cs:12        why: specifies docs/orders.md:12
`- handled_by OrdersController.Create     Api/Orders.cs:14        (exact)
   |- calls   IOrderService.Place         Core/IOrderService.cs:5 (exact)  (2 bindings; showing 2)
   |  |- binds OrderService.Place         Core/OrderService.cs:18 (exact)  why: item ORD-14
   |  |  |- stores Order                  Core/Order.cs:7         (heuristic)
   |  |  `- http  calls POST /payments    Core/OrderService.cs:30 (heuristic)  -> leaves repository
   |  `- binds FakeOrderService.Place     Tests/Fakes.cs:9        (heuristic)
   `- calls   PlaceOrder                  Core/PlaceOrder.cs:3    (exact)  cut: 1
tests reaching this flow: 4 (Tests/OrdersTests.cs:10, :31, :58, Tests/ServiceTests.cs:22)
```

- One line per kept node, in walk order; a node reached a second time prints `<relation> <label> (see above)`.
- Columns are the relation (the edge kind the node was reached by), the label (built by `graph_diagram.clean`), the
  `path:line`, the confidence, and the markers `(N bindings; showing N)`, `-> leaves repository`, `cut: N` and
  `why: <kind> <ref>, ...`.
- After the tree: the tests line (always in `in`, with `--include-tests` in `out`), `more: N nodes past --max-nodes`
  when the cap dropped any, and the fallback note (§3).
- In `in`, the head is `flow in to <label>`, a child is a caller of its parent (`<- calls`, `<- handled_by`, ...), and
  the entry points reached are listed after the tree as `entry points: N (<key> path:line, ...)`.

### 8. The card

`agentflow graph card [--json]` describes this repository. Another repository is `agentflow -C <path> graph card`,
as for every command; the MCP tool's `repo` (§10) reaches an indexed sibling. The card is deterministic (sorted, no
clock but the index's own date) and holds:

- **entry points**: the repository's route nodes, by key family (`http`, `grpc`, `screen`; `msg`, `cmd` and `job`
  appear when K9d and K9f make them), grouped by **owner**: the type enclosing their handler (the `handled_by` target,
  else the walk-time handler of §3), else the route's file. Each row is a node id, its key, `path:line` and the count
  of tests that reach its handler's file. At most `CARD_OWNERS` (40) owners and `CARD_ROWS` (25) rows per owner,
  each with its `more` count.
- **entities**: the distinct targets of `stores` edges, each with at most 3 `docs`/`specs` pointers from
  `graph_store.why`, at most `CARD_ENTITIES` (50).
- **packages**: the names of the `depends_on` targets that pass `SAFE_ID`, at most `CARD_PACKAGES` (50).
- **tests**: the number of distinct `tests` edge sources.
- **index**: the commit (12 hex) and the date it was built.
- `calls` and `called_by` are `[]` (K9d fills them).

The text card prints the same sections, one line per row, each list cut at its cap with `... and N more`. A repository
with no entry point prints `entry points: none found (looked for: <the key families above>)`. The token-share cut of
the prompt's card (250 tokens, Decision 26) is K9b-ctx's.

### 9. The diagram and the Graph tab

- `graph diagram flow TARGET [--direction out|in] [--depth N] [--max-nodes N] [--json]` draws the K9b walk. The
  Mermaid text is K6's, with a branching node's label gaining `(N bindings)` and a leaving node's `(leaves)`; heuristic
  edges stay dashed. `--why` and tests are not drawn.
- `graph_diagram.as_json` gains `direction` and, per node, `leaves`, `branches` and `cut`. K6's keys keep their meaning
  (C6).
- `GET /api/graph?view=flow` takes `direction` (`out` or `in`; 400 for any other value, and for `direction` on another
  view, as `depth` is refused today). `graph.js` gains one select, shown for the flow view only. Nothing else on the
  tab changes; K9v replaces the drawing.

### 10. The MCP server

As C4, for this slice:

- **`graph_flow`** (`target` required; `direction`, `depth` 1 to 8, `max_nodes` 1 to 300, `all_edges`, `why`,
  `include_tests`) and **`graph_card`** (no argument of its own) are added. `graph_diagram` gains `direction` (flow
  only). `domain`, `expand` and `why` on `graph_diagram` are K9e's.
- **Every tool gains `format`** (`outline` or `json`): `outline` is the CLI's text, capped at `REPLY_MAX_LINES` (200)
  lines and then one `cut: N more lines` line; `json` is the CLI's `--json` stdout, byte for byte, never cut. The
  default is `outline` for `graph_flow` and `graph_card` and `json` for K8's six, so their replies are unchanged.
- **Every tool gains `repo`**: a workspace member's id, else a label exactly one member has. The server resolves it to
  one indexed member whose store exists and whose `Member.share` is not `none` (`graph_workspace.members`; `share` is
  read fail-closed, Decision 9), and runs the same subcommand with that member's main checkout as its repository and
  no pack: `settings_for` is not called, and `status` prints no `behind` (Decision 8). The sibling's store is opened
  as hostile input, as `graph_workspace` opens it. A `repo` naming the
  served repository is the same as none. The two refusals and their fixed texts are C4's, and neither echoes the
  value: `no such indexed repository in the workspace` (also with `workspace.graph` off) and, inside a run for any
  other repository, `cannot read another repository inside an agentflow run`.
- `flow.cmd_graph` gains the seam the server needs (a repository and graph settings passed in, instead of read from
  the pack); the CLI fills it from the pack as today. The CLI gains no `--repo` (Decision 47).

### 11. In a run

`agents.GRAPH_READ` gains `flow` and `card`, and `GRAPH_BARE` gains `card` (it takes no argument), so a read-only role
may run `graph flow` and `graph card` on the pinned snapshot, through `graph_allow` and only for a command `graph_cmd_ok` passes. They read the snapshot and pinned links
only. No prompt text changes in K9b: the context pack, its `_ASK` line and `{context}` are K9b-ctx's.

### 12. The store

`edges_dst_kind` on `edges (dst, kind)` replaces `edges_dst`, so an `in` step is one indexed lookup. Both are made
`IF NOT EXISTS` / dropped `IF EXISTS` in one transaction whenever the store is opened for writing (a build or a
delta), so an existing store gains it at its next build without a full rebuild; `SCHEMA_VERSION` stays 2. A store
opened read-only (a pinned snapshot, a sibling) is used as it is, only slower.

## Commands

```bash
# What K9b adds
agentflow graph flow TARGET [--direction out|in] [--depth N] [--max-nodes N] [--all-edges] [--why] [--include-tests] [--json]
agentflow graph card [--json]
agentflow -C <path> graph card
agentflow graph diagram flow TARGET [--direction out|in] [--depth N] [--max-nodes N] [--json]
agentflow graph mcp            # graph_flow, graph_card; format and repo on every tool

# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_flow_k9b.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_mcp.py --import-mode=prepend -q

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code agentflow/tests/fixtures/explain/
```

## Contracts

Deltas to the K9 proposal's C1, C2, C4 and C6; everything else there holds. The API review (2026-12-06) made the
shapes below exact; what it could not settle (the base branch and `graph.share` of a `repo`) is Decisions 8 and 9. Two audiences stay apart, as the proposal's
Contracts say: the CLI's and the MCP tools' answers name nodes by store node id and carry `path:line`, `why` and tests;
the dashboard's `as_json` names nodes by diagram id and gains only the three drawing fields of §9. Neither carries a
node's text, a summary, a doc's prose or a model-written answer.

### The walk (`graph_walk.py`)

```python
DIRECTIONS = ("out", "in")
CALL_FACT_LANGS = ("csharp",)     # K9a-node and K9c extend it
TESTS_MAX = 20
WHY_PER_NODE = 3
# Why, DNode's new fields, DEdge.count and Subgraph.direction/tests/tests_total: as C1. DEdge.proposed stays False (K9d).
# DNode.kind gains "call" (§6). DEdge.kind gains "http" (§6) beside K6's "link"; neither is a store edge kind.
# Subgraph gains: fallback: tuple[str, ...] = ()   # the languages §3's rules were used for, sorted
# Subgraph gains: more: int = 0   # flow only (§5): distinct nodes found past max_nodes, up to the hard stop
# TAKES["flow"] stays ("route", "symbol", "file"); resolve() is unchanged.
def flow(conn, root: Target, depth: int, max_nodes: int, links: LinkSet | None, here: str, *,
         direction: str = "out", all_edges: bool = False, why: bool = False,
         include_tests: bool = False) -> Subgraph
    # ValueError for a direction not in DIRECTIONS (a caller's bug; the CLI, MCP and /api/graph check it first).
    # A store row that cannot be read is skipped, never raised (the store is untrusted).
def handlers(conn, route: Node) -> tuple[tuple[Node, bool], ...]
    # (handler, heuristic) for a route node: its `handled_by` targets by node id, each with its stored confidence;
    # else §3's walk-time handler as one heuristic entry; else (). The one rule flow, graph_card and K9b-ctx share.
def owner(conn, symbol: Node) -> Node | None
    # the type declaring `symbol`: the symbol named by its name's part before the last dot, in its file (§1's
    # interface-hop rule); None for a top-level function. The card's owner rule (§8).
```

A walk's edges keep their real direction in both directions (caller → callee, §2). A `DEdge` is `heuristic` when its
stored confidence is, and always for a walk-time inference (the walk-time handler, a fallback step, an `http` edge, a
call's route match).

### The card (`graph_card.py`, reads the store; no clock)

```python
CARD_OWNERS, CARD_ROWS, CARD_ENTITIES, CARD_PACKAGES = 40, 25, 50, 50
CARD_DOCS = 3                     # docs pointers per entity
FAMILIES = ("http", "grpc", "screen", "msg", "cmd", "job")  # §8's key families, in the card's order; a route key's
                                  # text before its first ":". A route of no family here is not an entry point.

@dataclass(frozen=True)
class Handler:
    id: str                       # store node id
    label: str                    # graph_diagram.clean
    path: str
    line: int
    heuristic: bool               # a heuristic `handled_by` edge or the walk-time handler (§3)

@dataclass(frozen=True)
class Row:                        # one entry point: a route node
    id: str
    key: str                      # the checked route key
    path: str
    line: int
    tests: int                    # distinct `tests` sources whose target is the handler's file (the route's own
                                  # file when it has no handler)
    handler: Handler | None       # the first of graph_walk.handlers(); None when there is none

@dataclass(frozen=True)
class Owner:
    kind: str                     # a FAMILIES value
    owner: str                    # cleaned label of graph_walk.owner(handler), else the route's file path
    path: str                     # the owner's file (the route's file for a file owner)
    rows: tuple[Row, ...]         # by key, then id; at most CARD_ROWS
    more: int                     # rows past CARD_ROWS

@dataclass(frozen=True)
class Entity:
    id: str
    label: str                    # graph_diagram.clean
    path: str
    line: int
    docs: tuple[str, ...]         # "path:line" of `specs`, then `docs`, from graph_store.why; SAFE_ID; at most CARD_DOCS

@dataclass(frozen=True)
class Card:
    repo: str                     # the label passed in
    commit: str                   # the store's commit, 12 hex, else ""
    indexed_on: str               # graph_impact.indexed_on(meta built_at)
    counts: Mapping[str, int]     # route nodes per FAMILIES value that has any, all of them (never cut)
    entry_points: tuple[Owner, ...]  # by FAMILIES order, then owner, then path; at most CARD_OWNERS
    owners_more: int
    entities: tuple[Entity, ...]  # distinct `stores` targets, by id; at most CARD_ENTITIES
    entities_more: int
    packages: tuple[str, ...]     # distinct `depends_on` target names passing SAFE_ID, sorted; at most CARD_PACKAGES
    packages_more: int
    tests: int                    # distinct `tests` sources

def card(conn, label: str) -> Card   # never raises for what the store holds; an unreadable row is skipped
```

### The report (`graph_report.py`, pure over a Subgraph and a Card)

```python
def flow_lines(sub: Subgraph, target: str, commit: str) -> list[str]     # §7; the head's commit and date are sub.indexed's
def flow_json(sub: Subgraph, target: str, commit: str) -> dict          # C2, plus "fallback"
def card_lines(card: Card) -> list[str]                                 # §8
def card_json(card: Card) -> dict                                       # C2's card object, plus the keys below
```

`target` is the text as typed, cleaned by `graph_diagram.clean` at `graph_walk.MISSING_CUT` (80) characters; `commit`
is the store's commit, 12 hex.

**Flow JSON** is C2's object with these exact values: `direction` is `sub.direction`; `indexed` is `sub.indexed` (8
hex, as K6); each node's `layer` is its walk layer, and `why` is present only with `--why`; each edge's `confidence` is
`"heuristic"` when `DEdge.heuristic`, else `"exact"`, `kind` a store edge kind, `"http"` or `"link"`, `dst_repo` `""`
and `proposed` `false` in K9b, and `grain` set on a `link` edge only; `more`/`more_plus` are the cap's (§5); and
`"fallback": ["python"]` (`[]` when none) follows `tests_total`. A `call` node's `id` is its walk id (§6), `key` its
`call:` key, `kind` `"call"`, `label` its call text, and `path`/`line` the stored call's. A node reached twice is one
node with two edges (the outline's `(see above)` is text only). In `in`, the entry points are the `route` nodes; the
JSON has no separate list.

**Card JSON** is C2's card object, `"repo"` being the served repository's label as `graph_impact.label` prints it (`""`
with no workspace), with these additions (C6: keys are only added):

```json
{"counts": {"http": 12, "screen": 3}, "owners_more": 0, "entities_more": 0, "packages_more": 0,
 "entry_points": [{"kind": "http", "owner": "OrdersController", "path": "Api/Orders.cs", "more": 0,
                   "rows": [{"id": "<node id>", "key": "http:POST:/api/orders", "path": "Api/Orders.cs", "line": 12,
                             "tests": 2,
                             "handler": {"id": "<node id>", "label": "OrdersController.Create",
                                         "path": "Api/Orders.cs", "line": 14, "confidence": "exact"}}]}]}
```

`handler` is `null` for a route with none. `calls` and `called_by` are `[]` (K9d). K9b-ctx's card block reads
`counts`, each row's `handler` and the card's order (§5 of its spec) from the `Card` above.

### The CLI (`flow.py`)

- `graph flow TARGET`: `--direction` (choices `out`, `in`; default `out`), `--depth` (`_graph_number(1, 8)`, default 4),
  `--max-nodes` (`_graph_number(1, 300)`, default 60), `--all-edges`, `--why`, `--include-tests` (flags) and `--json`
  (`_graph_arg`). `graph card` takes `--json` only. `graph diagram flow` gains `--direction`; the other diagram views
  have no such flag, so argparse refuses it (exit 2), as `--depth` on `repos` today.
- `flow` and `card` read as `status`, `query`, `show` and `why` do (`_graph_read`): the run's snapshot inside a run,
  else the live store, even with `graph.enabled` since turned off; neither is refused inside a run (`diagram` still
  is). `flow`'s links are, inside a run, only the pinned `links.sqlite` beside the snapshot (none when it has none, as
  `_impact_links`), and outside one `_diagram_links`' gated live links.
- Exits: 0 with an answer (a walk that found nothing past layer 0 too); 1 with `graph_report.NO_INDEX` when there is no
  readable index; 1 with C2's `error:` lines (on standard output, also with `--json`) for a `Missing` or `Ambiguous`
  target. Every printed line goes through `printable`.

```python
# flow.py: the seam the MCP server's `repo` needs (§10)
@dataclass(frozen=True)
class GraphAt:                    # what a graph read uses instead of _find_repo() and the pack; built only by graph_mcp
    repo: Path                    # the member's main checkout
    store: Path                   # its store as graph_workspace.placements() names it, opened read-only as named
    member: str                   # its graph_workspace.member_id: flow's `here` and impact's provider id
    label: str                    # graph_impact.label of the member: the card's "repo"
    base_branch: str              # "" for every sibling: `status` prints no `behind`; no sibling pack is loaded (Decision 8)
def cmd_graph(args: argparse.Namespace, at: GraphAt | None = None) -> int
    # at=None: today's path, unchanged. With `at`: no pack is loaded and _find_repo() is not called; only the read
    # subcommands run (status, query, show, why, impact, flow, card, diagram), and `build` returns 1 unrun.
```

### The MCP tools (`graph_mcp.py`)

```python
REPLY_MAX_LINES = 200
FORMATS = ("outline", "json")
```

- **Schemas.** `graph_flow`: `target` (`text` schema, required), `direction` (`enum` of `DIRECTIONS`, default `out`),
  `depth` (integer 1 to 8, default 4), `max_nodes` (integer 1 to 300, default 60), `all_edges`, `why`, `include_tests`
  (`{"type": "boolean", "default": false}`). `graph_card`: no property of its own. `graph_diagram` gains `direction`
  (as `graph_flow`'s). Every tool gains `format` (`enum` of `FORMATS`, `default` the tool's: `outline` for `graph_flow`
  and `graph_card`, `json` for K8's six) and `repo` (`text` schema). `additionalProperties` stays `false`. Each new
  tool carries `READ_ONLY` annotations.
- **Argument errors** are `isError` results, one line, never echoing the value, in K8's style: `direction must be one
  of: out, in`, `format must be one of: outline, json`, `<name> must be true or false` (a value that is not a JSON
  boolean), `view <view> takes no direction` (`graph_diagram` on a view other than `flow`), and K8's own messages for
  `target`, `repo` (`_string`), `depth` and `max_nodes`.
- **Replies.** `json` runs the subcommand with `--json` and returns its stdout byte for byte, never cut, so K8's six
  tools without `format` and `repo` answer exactly as before. `outline` runs it without `--json` (for `graph_diagram`
  the Mermaid text, for `graph_impact`, `status`, `query`, `show` and `why` their text) and keeps the first
  `REPLY_MAX_LINES` lines, then one `cut: N more lines` line. `isError` is the exit code's, as K8.
- **`repo`** resolves as §10 to a `GraphAt` (`graph_workspace.members()`: an id, else a label exactly one member has,
  `Member.indexed`, `Member.share` not `none`, and a store at `placements()`' path that exists); a `repo` whose member
  id is the served repository's is the same as none. Every failure
  (`workspace.graph` off, no member, two members with the label, not indexed, `share` `none`, no store) is the one fixed `isError` text `no such indexed repository in the workspace`. Inside a run
  (`AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` set, even empty), any other repository is `cannot read another
  repository inside an agentflow run`, checked before the workspace is read.

### The dashboard (`graph_diagram.py`, `graph_view.py`)

- `Diagram` gains `direction: str = ""` (`build` copies `sub.direction` for the flow view only). `as_json` gains a
  top-level `"direction"` (`"out"` or `"in"` for flow, `""` for the other views) and, per node, `"leaves"` (bool),
  `"branches"` and `"cut"` (integers, 0 by default). Nothing else is added: no `path`, `line`, `why`, `repo` or tests.
- `graph_view.NAMES` gains `direction`. `GET /api/graph` refuses with 400 and K6's body `{"error": <message>}`:
  `unknown parameter direction` on a view other than `flow` (as `depth`), and `direction must be one of out, in` for
  any other value or a repeated parameter. Absent, it is `out`.

### In a run (`agents.py`)

`GRAPH_READ = ("status", "query", "show", "why", "impact", "flow", "card")` and `GRAPH_BARE = ("status", "impact",
"card")`, since `graph card` takes no argument. `graph_allow` and `graph_cmd_ok` are unchanged.

### The store (`graph_store.py`)

The index is `CREATE INDEX IF NOT EXISTS edges_dst_kind ON edges (dst, kind)` and `DROP INDEX IF EXISTS edges_dst`,
in one transaction, on every write-open (§12). `SCHEMA_VERSION` stays 2; a read-only open never creates or drops an
index.

## Project structure

```
agentflow/graph_walk.py        flow out and in, the interface hop, fan-out, the walk-time handler, fallback files,
                               call nodes, tests, why, cut                                                   (modify)
agentflow/graph_card.py        the card's rows from the store                                                 (new)
agentflow/graph_report.py      flow_lines/flow_json, card_lines/card_json                                     (modify)
agentflow/graph_diagram.py     labels for branches and leaving nodes; as_json's new keys                      (modify)
agentflow/graph_store.py       edges_dst_kind on write-open                                                   (modify)
agentflow/flow.py              `graph flow`, `graph card`, `graph diagram flow --direction`; cmd_graph's seam (modify)
agentflow/graph_mcp.py         graph_flow, graph_card; format and repo on every tool                          (modify)
agentflow/graph_view.py        direction on view=flow                                                         (modify)
agentflow/dashboard_ui/graph.js  the direction select                                                         (modify)
agentflow/agents.py            GRAPH_READ gains flow and card                                                 (modify; security overlay)
agentflow/tests/test_graph_flow_k9b.py    walk rules, out and in, fallback, call nodes, why, tests, cut       (new)
agentflow/tests/test_graph_card.py        the card                                                            (new)
agentflow/tests/fixtures/graph/k9b/       expected flows for K9a-cs's C# fixture and a Python fallback fixture (new)
docs/agentflow-playbook.md     §18 "Following a flow"
CHANGELOG.md, pyproject.toml, agentflow/pack.py   the entry and the version bump
CLAUDE.md, ARCHITECTURES.md    the module lines for graph_card.py and the K9b paragraph
```

## Testing strategy

- **Fixtures.** K9a-cs's C# fixture (`Shop.*`) gains a doc that specifies its order endpoint and a test that reaches
  it, if it has none, plus an `expected_flow.yaml`: the edge set of `out` from `http:POST:/api/orders` and the node set
  of `in` from `Order`. A small Python fixture (a Flask or FastAPI route, a service, a test) covers §3. Names are
  invented; `test_portability.py` stays green.
- **Walk rules, table-driven** over hand-built stores: layer 0 for each target kind; each step kind out and in; the
  interface hop to `U.m`, to an inherited `m`, and to `U` itself; an `exact` and a `heuristic` `binds` edge to one
  target give one `exact` branch; N implementations give N branches, `exact` first; a mediator request reaches its
  handler; `stores` is a leaf; `renders` to a file is a leaf and to a component steps on; `inherits` and other
  `references` appear only with `--all-edges`; a cycle ends; `cut` counts what the depth and the cap left out.
- **The defect (Criterion 1).** A file with two routes: the flow from one contains none of the other's callees, in C#
  and in the Python fallback.
- **In is the inverse of out (Criterion 3).** For every edge of the C# fixture's expected flow, `in` from its target
  reaches its source.
- **Fallback (§3).** A Python route gets a walk-time handler (`heuristic`), its steps are `references` drawn
  `heuristic`, `fallback` is `["python"]` and the note prints once; a C# route with an edge uses the edge; a coarse
  file always falls back; the store is unchanged after the walk.
- **Call nodes (§6).** A call inside a method's span hangs under it; one outside every span hangs under none; a call
  matching an own route continues into its handler; an unmatched one is `leaves`.
- **Why and tests (Criterion 6).** `--why` on the fixture's endpoint names its spec section; no `plans`, `prs` or
  `answers` pointer ever appears; a pointer that fails `SAFE_ID` is dropped; no title, summary or text reaches the
  output (a doc with a marker string in its text, asserted absent). `in` from `Order` lists the endpoint and its tests.
- **Outline and JSON.** The outline is ASCII only; a repeated node prints `(see above)`; `flow_json` matches C2 plus
  `fallback`; Missing and Ambiguous print what `graph diagram` prints, exit 1. The fixture's outline is at most a third
  of its JSON's size (Criterion 12's size part).
- **The card.** Owners group by the handler's type, else the file; caps and `more`; entities from `stores`; packages
  pass `SAFE_ID`; a library prints `none found (looked for: ...)`; two runs give byte-identical output.
- **MCP.** `graph_flow` and `graph_card` answer the outline by default; `format: json` is the CLI's stdout byte for
  byte; an outline over 200 lines ends with the cut line; K8's six tools with no new argument answer exactly as
  before; `repo` reaches an indexed sibling with `GraphAt.base_branch` `""`, never calls `settings_for` and never loads its
  pack (a test patches `settings_for` and `load_config` to fail); `status` on a sibling prints no `behind`; an
  unknown, ambiguous or unindexed `repo`, a sibling whose `graph.share` is `none` (or unreadable), and
  `workspace.graph` off, give the fixed text without the value; inside a run another `repo` is
  refused.
- **In a run.** `graph_allow` lists `flow` and `card`; a read-only role's `graph flow` reads the snapshot; `build`
  stays refused.
- **The store.** A store built before K9b gains `edges_dst_kind` and loses `edges_dst` at its next delta build; a
  read-only open of an old store still walks.
- **Dashboard.** `/api/graph?view=flow&direction=in` answers; `direction=sideways` and `direction` on `module` are 400
  without echoing the value; `test_dashboard_js.py` shows the select for flow only.
- **Frozen things.** The explain goldens, K2's context pack, K3's impact groups and K8's six tools without new
  arguments are unchanged.

## Boundaries

The K9 proposal's Boundaries hold. For this slice:

- **Always:** read the store and facts only; refuse a `repo` whose `graph.share` is `none`; mark every walk-time inference (the walk-time handler, fallback steps,
  call matches) `heuristic`; build every label with `graph_diagram.clean` and every pointer through `SAFE_ID`; say
  what was cut and which languages fell back.
- **Ask first:** writing a walk-time inference into the store; any prompt change (it is K9b-ctx's); a `repo` flag in
  the CLI; drawing `--why` or tests on the dashboard (K9v's panel).
- **Never:** put a doc's, test's or decision's text in a flow, a card or a reply; read a sibling's pack; let `repo`
  reach a repository that is not an indexed member, or another repository inside a run; echo a refused value.

`agents.py` is on the security overlay's list, and `repo` opens sibling stores, so the plan adds
`security-and-hardening` and the final review uses the `security-auditor` agent.

## Success criteria

1. `graph flow` from a route of the C# fixture reaches its handler, through the injected interface to the
   implementations (registered one `exact`, first) and through the mediator to the handler, down to the stored
   entity, and contains no sibling endpoint's callee (K9 criteria 1, 4, 5).
2. For every edge of that expected flow, `graph flow <target> --direction in` reaches its source (K9 criterion 3).
3. `--why` from the endpoint names its specifying doc section; `in` from the entity lists the endpoint and its tests
   (K9 criterion 6); no repository prose appears in any output.
4. A Python route's flow starts at its handler, steps by references marked `heuristic`, and says so once.
5. `graph card` on the C# fixture lists its endpoints by controller, its entities with their docs, its packages, its
   test count and its index; on a library it says what it looked for.
6. The MCP `graph_flow` outline of the fixture flow is at most a third of its JSON; `format` and `repo` behave as §10;
   K8's six tools without new arguments answer byte for byte as before.
7. A read-only role in a run may run `graph flow` and `graph card` on its snapshot.
8. The explain goldens are byte-identical, ruff passes, and the full suite passes.

Observed, not gating (K9 Success criteria, "Observed"): on the .NET workspace, the share of routes with a handler, the
mean flow size at depth 4, and the share of flows that stop at an unbound interface; the time of `graph flow` and an
`in` walk on the largest store.

## Out of scope (deferred)

- **K9b-ctx**: the card (at most 250 of `memory.context_max_tokens`) for define and plan steps, the one-level flow for
  a step whose task or changed paths name an entry point, the `_ASK` line naming `graph flow`. Its own backlog item,
  spec section and PR, measured with `context_tokens` and `turns_to_first_edit` (Decision 26).
- **K9d**: continuing a flow into a sibling, gRPC and message steps, `proposed` edges, the card's `calls` and
  `called_by`.
- **K9v**: `--why`, tests and node details on the map; the drawing itself.
- **K9e**: `domain`, `expand` and `why` on `graph_diagram`.
- Call facts for TypeScript and JavaScript (K9a-node) and Python, Java and Go (K9c); each extends `CALL_FACT_LANGS`.
- A CLI `--repo` flag (Decision 47).
- Caching walks between calls.

## Amendments

To `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`, recorded here (Decision 49's rule):

1. **§7 "In a prompt" moves to K9b-ctx.** K9b ships §7's MCP part and the store index; the prompt part is its own
   slice after K9b.
2. **`graph card` takes no `REPO`.** Commands' `graph card [REPO] [--json]` becomes `graph card [--json]`; another
   repository is `-C <path>`, and the MCP `graph_card`'s `repo` is §10's. C4's "the CLI's `REPO` is the `repo`
   argument" becomes "the `repo` argument every tool gains".
3. **§3's steps.** `inherits` is not a step by default (a call already resolves to the inherited member, Assumption
   1); `renders` is a step; HTTP calls are `call` nodes attributed by span (§6).
4. **Languages with no call facts fall back** (§3 of this spec), which the proposal did not say.
5. **The outline is ASCII** (`|-`, `` `- ``), not box drawing, to keep MCP replies small.
6. **C2's text-card cut** ("only the text card and the prompt's card are cut to their token share"): in K9b the text
   card is cut at each list's cap; the token cut is the prompt card's, in K9b-ctx.
7. **`edges_dst_kind` replaces `edges_dst`** rather than sitting beside it, so the store does not grow by an index.
8. **C4's `repo` settings.** "`graph_workspace.settings_for(member)` as its graph settings" becomes "no sibling pack
   is loaded; `GraphAt.base_branch` is `""`" (Decision 8). Decision 47's "never the sibling's pack" now holds.
9. **C4's `repo` reach.** A `repo` also refuses a member whose `graph.share` is `none`, with the same fixed text
   (Decision 9).

## Decisions

Settled in the spec session on 2026-12-05.

1. **Fall back in languages without call facts** (asked; as recommended). A walk-time handler by the window rule and
   `references` steps, all `heuristic`, said once. Agentflow's own repository and every Python, Java and Go one get a
   useful flow before K9c, and the defect is fixed for them too.
2. **The prompt part is its own slice, K9b-ctx** (asked; as recommended). It changes what every run's agent sees, so it
   is reviewed and measured on its own.
3. **The CLI card has no positional repository** (asked; as recommended). `-C` reaches another checkout; the MCP
   `repo` reaches an indexed sibling. Decision 47 holds without an exception.
4. **Walk-time inferences are never written to the store.** The walk-time handler and call matches live in the
   answer only, so the store stays what the resolver made and a later K9a or K9c replaces them cleanly.
5. **A route is a stop when walking in.** Crossing to whoever calls the route is K9d's continuation.
6. **The ASCII outline** (Amendment 5).
7. **The index replaces `edges_dst`** on write-open, with no schema bump (Amendment 7).

Settled in the review on 2026-12-06 (each as recommended):

8. **A `repo` sibling gets no pack and no `behind`.** `GraphAt.base_branch` is `""` for every sibling, `settings_for`
   is never called by a read, and playbook §17 ("only `graph build --all` loads a sibling's pack") stays true. The
   smallest hostile-input surface; `behind` is a build-side nicety (Amendment 8).
9. **A `repo` refuses a sibling whose `graph.share` is `none`.** The fixed text `no such indexed repository in the
   workspace`, with `share` read fail-closed as `Member.share` does: `none` "tells them nothing" (playbook §14, §17),
   and a whole index (flows, card, docs pointers) is more than `interface` ever shares. Running
   `agentflow -C <path> graph ...` in that checkout stays the person's own act (Amendment 9).
10. **Binds branches are not ordered by test path.** §1's order stays `exact` first, then `heuristic`, each by node
    id, with no `graph_select.is_test` rule: fakes arrive as `heuristic` binds already (§7's outline example), and no
    branch is dropped below `max_nodes`, so order is cosmetic.

Settled in the plan phase on 2026-12-06 (as recommended):

11. **The innermost rule skips a type.** A symbol with members named `<name>.<x>` in its file is never the walk-time
    handler, so a route line inside a class body falls through to the `HANDLER_WINDOW` rule. A class takes no step
    out, so the literal rule would leave Java and TypeScript flows empty (§3).
12. **`Subgraph` gains `more`.** The walk applies `max_nodes` in breadth-first order, computes each node's `cut`
    against that cap and sets `Subgraph.more` to the distinct nodes it found past the cap (up to the hard stop);
    `graph_diagram.build` adds `sub.more` to its own count, and `flow_lines`/`flow_json` keep their signatures (§5).
    Both Decisions 11 and 12 were settled in the plan on 2026-12-06 (each as recommended).

## Open Questions

None open.

**Resolved (2026-12-06, review, as recommended)**

- **Q1 — Order of `binds` branches in test directories.** Not ordered by test path (Decision 10; §1 unchanged).

**Resolved (2026-12-06, API review, each as recommended)**

- **Q2 — What `repo` reads of a sibling besides its store.** Nothing: no sibling pack, `GraphAt.base_branch` `""`,
  `status` prints no `behind` (Decision 8; §10, Contracts `GraphAt`, Testing "MCP", Amendment 8).
- **Q3 — May `repo` reach a sibling whose `graph.share` is `none`?** No: refused with the fixed text, `share` read
  fail-closed (Decision 9; §10, the MCP `repo` bullet, Testing "MCP", Boundaries, Amendment 9). The proposal's C4 and
  Decision 47 are not edited; Amendments 8 and 9 record the change.

**Resolved (2026-12-06, plan phase, as recommended)**

- **Q4 — How the innermost rule treats an enclosing type.** It skips a type, so a route line inside a class body falls
  through to the window rule and finds the method below (Decision 11; §3).

**Resolved (2026-12-06, build phase, human answer A)**

- **Q5 — Where `cut` and `more` are computed.** In the walk: `Subgraph` gains `more: int = 0`, the walk keeps `max_nodes`
  nodes in BFS order and computes `cut` against that cap, and `graph_diagram.build` adds `sub.more` to its own count;
  `flow_lines`/`flow_json` take no `max_nodes` (§5, Contracts "The walk").

## Next step

Approve this spec by changing its status line to `Status: approved`. Then plan K9b in
`docs/plans/<date>-agentflow-knowledge-graph-k9b.md` with `writing-plans`, after K9a-cs merges (or against its
Interfaces, rebasing once it does). The plan loads `security-and-hardening` (`agents.py`, sibling stores through
`repo`) and records a `agentflow-knowledge-graph-k9b` backlog item that `depends_on` K9a-cs, and a
`agentflow-knowledge-graph-k9b-ctx` item that depends on K9b.
