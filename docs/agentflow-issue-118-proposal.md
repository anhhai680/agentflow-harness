# Spec: knowledge graph slice K9v — the map, with pickers and a details panel

Status: proposed

**Depends on:** none

Module `issue-118`, from GitHub issue #118 ("Knowledge graph K9v, K9e: the map, with pickers, a details panel, module
collapse and the domain view"). It is slice K9v of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md` (status
`approved`), which is the design. This spec does not repeat it: §6 "The map: drawing the graph (K9v, K9e)", the
Commands section's dashboard paragraph, Contracts C1 (the K9v parts), C3 (the K9v parts) and C6, Decisions 15, 24 and
45, and the resolved Open Questions 14 to 16 hold as written. K6's walks, `resolve`, `graph_diagram.build`, the CLI's
`graph diagram`, K8's MCP tools and K9b's flow and card stay as built except where this spec says otherwise.

The run's define step settled four questions (the run's `questions.md`, each answered as recommended). They are
product decisions and are recorded under "Amendments", as the K9 proposal's Decision 49 asks ("changes to earlier
records are named here, not edited there"):

- **This run ships K9v only.** K9e (`module` collapse, the `domain` view, `graph_schema.py`, client state) becomes its
  own backlog item that depends on this one.
- **`graph build --rev` is deferred** to its own backlog item.
- **No repository "kind" filter** in the Repositories picker: C3's `repos` row has no field for it.
- **The 150-node default cap applies to the dashboard only.** The CLI `graph diagram` and the MCP `graph_diagram`
  tool keep 60.

A second round (the grilling of the spec's open questions and the API review, 2026-12-06) settled nine more questions,
each answered as recommended. Their decisions are Decisions 6 to 14 and Amendments 5 to 8, and "Resolved" lists them.
In short: the dashboard gains a fourth read-only route, `GET /api/graph/card`; the pickers read the serving
repository's store only (a sibling's store is opened for aggregate counts alone, so the plan uses
`security-and-hardening`); a repository has no `dir` cluster; and `as_json` gains `tests` and `tests_total` but not
`why`.

This spec settles what the K9 proposal leaves to the slice: the seed, cluster and cycle rules; what `view=neighbours`
returns; how the details panel counts degree; where each picker's rows come from, including entry points, inferred
roots and the "looked for" line; the URL form; and the refusal messages.

## Objective

Today the Graph tab and the run page's Trace tab draw the index as boxes on a layer grid
(`agentflow/dashboard_ui/graph.js`, 276 lines). To draw anything the person must type an exact file, symbol, route
or item into a text box, and a typo draws nothing. `GET /api/graph` (`agentflow/graph_view.py:54`, `_params`)
requires a `target` for every view except `repos`. There is no way to ask for one node's neighbours or its details,
and no list of what can be drawn. `graph_diagram.build` (`agentflow/graph_diagram.py:86`) cuts at 60 nodes and
replaces the rest with one "and N more" node. It computes no degree, cluster, cycle or start position, and it does
not bundle edges.

K9v turns both tabs into one interactive map over the facts the index already holds:

- **A person can reach every view without typing.** Pickers list the repositories, directories, entry points and
  flow-in targets. A change in a picker draws at once. A URL names the choice, so a view can be linked.
- **The picture reads at a glance.** Entities are coloured circles sized by degree. Relationships are labelled,
  bundled lines. `repos` and `module` use a deterministic force layout with soft cluster hulls, and `flow` and
  `trace` keep their layered layout. Hubs, cycles and orphans can be lit.
- **A node's attributes are one click away.** A details panel shows structured, cleaned values and has actions that
  open the node's flow, module or trace.
- **The picture can be saved** as SVG or Mermaid, built in the browser (Decision 24).

The users are developers on the dashboard, both with one repository and with a workspace. Success is the acceptance
criteria of issue #118 that belong to K9v (see "Success criteria").

## Assumptions

1. K9a-cs, K9a-node, K9b and K9w are merged on `main` (engine 3.47). So `stores` edges, entry-point routes,
   `graph_card.card`, `graph_walk.handlers`/`owner` and `graph_view.freshness()` exist and can be reused.
2. K9v adds no store node kind and no edge kind. `graph_model.NODE_KINDS` has no entity, table or screen kind (an
   entity is a `symbol` that is a `stores` target, and a screen is a `route` with a `screen:` key), so
   `graph_diagram.CLICKABLE` does not change.
3. The dashboard's request path is unchanged. Every new route goes through `dashboard.py`'s dispatch as K6's do (the
   token, the same-site check, `refusal(ctx)`, the scoped form `/api/repos/<id>/…`), and `graph_view.py` returns
   `(status, body)`.
4. `test_dashboard_js.py` runs the page's pure JS helpers under `node` with no DOM and skips when `node` is missing.
   The layout, bundling, filters, URL parsing and the `innerHTML` scan are tested there.
5. The browser draws SVG with no third-party library, as `graph.js` does today. `graph_map.js` is one more file in
   `dashboard.py`'s list of UI scripts.

## Design

### 1. The diagram gains degree, clusters, cycles and seeds (`graph_diagram.py`)

`build(sub, max_nodes=MAX_NODES, *, target="", cluster="dir")` keeps its cut and its ids as K6 defines them. The
interface, as C1 fixes it (API review, 2026-12-06):

```python
# graph_diagram.py
MAP_MAX_NODES = 150                 # graph_view's default for repos, module and neighbours (Amendment 4)
CLUSTERS = ("dir", "links")         # "dir" is the default (Open Question 16 of the K9 proposal)
CLUSTER_DEPTH = 2
PROPAGATION_ROUNDS = 10
CLUSTERS_MAX = 24
CYCLE_KINDS = ("imports", "calls")

# Diagram gains five fields, each with an empty default, so K6's callers and the Mermaid text do not change:
    degree: Mapping[str, int] = {}                         # DNode.key -> sum of `count` over the kept edges touching it
    cluster: Mapping[str, str] = {}                        # DNode.key -> "c0", "c1", ...; a node in no listed cluster is absent
    clusters: tuple[tuple[str, str, int], ...] = ()        # (id "c0", cleaned label, more); `more` is 0 in K9v
    cycles: frozenset[tuple[str, str]] = frozenset()       # (src key, dst key) of each kept CYCLE_KINDS edge inside a cycle
    seed: Mapping[str, tuple[int, int]] = {}               # DNode.key -> (x, y), integers, centred on (0, 0)

def build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "", cluster: str = "dir") -> Diagram
    # a `cluster` not in CLUSTERS raises ValueError; graph_view refuses it first, so a request never reaches it
```

The fields are filled on every view, so `flow` and `trace` answers carry them too; only `repos`, `module` and
`neighbours` let the request choose `cluster`, and `flow` and `trace` always use `dir`. The rules:

- **`degree`**: the sum of `count` over the kept edges that touch the node (C1). It needs no further query.
- **`cluster` and `clusters`.** With `cluster="dir"` (the default, Open Question 16), a node's cluster is the
  directory part of its repository-relative path, cut to its first `CLUSTER_DEPTH = 2` segments. A node with no path
  (repo, link, more, item, run) has no cluster, so a `repo` node has none under `cluster=dir` and the `repos` view draws
  no hull until `cluster=links` is asked (Decision 12). With `cluster="links"`, clusters come from a deterministic label
  propagation over the kept edges: each node starts with its own index as its label, there are `PROPAGATION_ROUNDS =
  10` rounds in kept-node order, and each node takes the label most of its neighbours hold, ties going to the
  smallest. Only a cluster of 2 or more nodes is listed. Clusters are numbered `c0`, `c1`, … by size, then by label,
  and at most `CLUSTERS_MAX = 24` are listed; the nodes of the rest have no cluster. Each listed cluster carries its
  label (`clean`ed; for `links`, the label of its node with the highest degree) and `more: 0`. K9e fills `more` with
  the per-cluster cut.
- **`cycles`**: the kept edges of kind `imports` or `calls` whose two ends lie in the same strongly connected
  component, of size 2 or more, of the kept `imports`/`calls` graph. The component search is iterative (no
  recursion limit on a hostile graph). `cycles` holds the `(src, dst)` keys of those edges; `as_json` marks an edge
  `cycle: true` when its kind is in `CYCLE_KINDS` and its pair is in `cycles`, so a `references` edge between two
  nodes of a cycle is not marked.
- **`seed`**: an integer `(x, y)` start position for each kept node, in the map's own units with the centre at
  `(0, 0)` (the browser treats one unit as one SVG user unit; the plan sets the circle's and the offset's scale
  constants). It is a pure function of the node's
  `DNode.key`, its cluster and the number of kept nodes. Cluster centres sit evenly on a circle, in cluster order,
  and nodes with no cluster sit at the centre. A node's offset from its centre is an angle and a radius read from the
  SHA-256 of its key, and the radius scales with the square root of the node count. The same answer gives the same
  seeds. A node keeps its seed when other nodes join or leave its cluster, so a merged `neighbours` answer does not
  move what is already drawn.

To make `dir` clusters possible, the `module`, `trace` and new `neighbours` walks fill `DNode.path` (the field
already exists, with default `""`). `flow` already fills it. `as_json` does not send `path` (K9b's rule). The cluster
label is the only path text that reaches the browser, and today's `group` label already carries the same text.

**Edge bundling.** The server keeps one `DEdge` per `(src, dst, kind, heuristic)`, and `count` is how many store
edges or link rows it stands for. In `repos` that is each grain group's count, already shown in the label as
`x<N>`. Elsewhere it is 1. The browser draws one line per unordered pair (§4).

`MAP_MAX_NODES = 150` is a new constant in `graph_diagram.py`. `build`'s default stays `MAX_NODES` (60). Only
`graph_view` passes 150, for the views C3 names (Amendment 4).

### 2. `GET /api/graph` (`graph_view.py`)

K6's `view`, `target`, `depth` and `max` and K9b's `direction` keep their meaning and their refusal texts. The
changes are:

- **`view` gains `neighbours`.** It is a route view, not a walk (C1), so `graph_walk.VIEWS` does not change, and
  `graph_view` accepts `graph_walk.VIEWS + ("neighbours",)`. `target` is required, 1 to 512 characters, and must be
  the store node id of a node the index holds whose kind is in `CLICKABLE`. Otherwise the answer is 400 `unknown
  node` (an id of another kind, a `repo:` or `link:` key included) or 404 `no such node in the index`. The target is
  looked up with `graph_store.node`, never through `resolve`, and never opened as a path. The answer is a diagram of
  the target and its direct neighbours, one hop each way over every edge kind (`graph_store.neighbours(conn, id,
  1)`). A neighbour whose trust is `model` (an `answer`) is left out, and so is a `pr` node, as the context pack
  leaves them out. Labels follow the walks' rules: `_flow_label` for routes and symbols, `_label` for files and the
  rest. The target is `current`. The walk is `graph_walk.neighbours(conn, root: Node, max_nodes: int) -> Subgraph`
  with `view="neighbours"`, stopped at `HARD_STOP * max_nodes`; `graph_view` passes it the `Node` that
  `graph_store.node` returned.
- **`cluster`** (`dir` | `links`) is taken by `repos`, `module` and `neighbours`. Its default is `dir`.
- **`max`** defaults to `MAP_MAX_NODES` for `repos`, `module` and `neighbours`, and to `MAX_NODES` for `flow` and
  `trace` (C3). The limit stays `MAX_NODES_LIMIT` (300).

**The parameters after K9v** (`graph_view.NAMES` gains `cluster`; each is sent at most once):

| Name | `repos` | `module` | `flow` | `trace` | `neighbours` |
|---|---|---|---|---|---|
| `target` | refused | required, free text (`resolve`) | required, free text | required, free text | required, a store node id |
| `depth` | refused | 1 to 3, default 1 | 1 to 8, default 4 | refused | refused |
| `direction` | refused | refused | `out` (default) or `in` | refused | refused |
| `cluster` | `dir` (default) or `links` | `dir` or `links` | refused | refused | `dir` or `links` |
| `max` | 1 to 300, default 150 | 1 to 300, default 150 | 1 to 300, default 60 | 1 to 300, default 60 | 1 to 300, default 150 |

**The refusals**, checked in this order, each a 400 with `{"error": "<text>"}` and no browser value in the text:

1. A name not in `NAMES`: `unknown parameter <name>` (K6's text and order, unchanged: the first such name, sorted).
2. `view` missing, blank or repeated: `send exactly one view`. A value not listed: `view must be one of repos,
   module, flow, trace, neighbours`. This text gains `neighbours`; it is the one shipped refusal text K9v changes,
   and the changelog's `Changed` line says so.
3. `depth` on a view without a depth: `unknown parameter depth` (K6's text). `direction` on a view other than
   `flow`: `unknown parameter direction` (K9b's text). `target` on `repos`: `the repos view takes no target` (K6's
   text). `cluster` on `flow` or `trace`: `the flow view takes no cluster`, `the trace view takes no cluster` (C3's
   generalised form; `cluster` is K9v's only new parameter, so it is the only one that uses it).
4. `target` missing, blank or repeated: `send exactly one target`; too long: `target must be 1 to 512 characters`.
5. `depth`, `max` and `direction` keep their range texts. `cluster` blank, repeated or not listed: `cluster must be
   one of dir, links`.

After the parameters pass: 409 `{"error": OFF}` when `graph.enabled` is off; 409 with K6's links text for `repos`
without links; 404 `graph_report.NO_INDEX` for no index or an unreadable store; for `neighbours`, 400 `unknown node`
or 404 `no such node in the index` as above; for the other views, `resolve`'s 404, 400 or `{"candidates": [...]}`
as today.

**The answer.** `as_json` gains, all additive (C3); every key below is present in every answer, including `flow`'s,
`trace`'s and the run page's trace:

```json
{"clusters": [{"id": "c0", "label": "<cleaned>", "more": 0}],
 "tests": ["tests/test_orders.py:12"], "tests_total": 1,
 "nodes": [{"id": "n0", "key": "...", "...": "K6's and K9b's keys as today",
            "degree": 3, "cluster": "c0", "seed": [-120, 48], "attrs": {}}],
 "edges": [{"src": "n0", "dst": "n1", "label": "imports", "dashed": false,
            "kind": "imports", "count": 1, "cycle": false, "proposed": false}]}
```

- `degree` is the integer `Diagram.degree` value (0 for a node no kept edge touches); `cluster` is a `clusters` id or
  `""`; `seed` is `[x, y]`, two integers.
- `kind` is the `DEdge.kind` (an `EDGE_KINDS` value, or `link`); `count` is an integer of 1 or more; `dashed` is
  `heuristic or proposed`.
- `clusters` is `[]` when the answer has none, in cluster-id order.
- `tests` and `tests_total` (Decision 13) come from the `Subgraph.tests` and `Subgraph.tests_total` fields K9b already
  fills: `tests` is the checked `path:line` list, at most `TESTS_MAX`, and `tests_total` the integer count before the
  cut. Outside `flow` they are `[]` and `0`. The flow panel lists them as text. `why` is not added: it stays refused
  as `unknown parameter why` (it is not in `NAMES`) and moves to K9e with `domain` and a per-node `why` field.
- `attrs` is `{}` except on a `repo` or `link` node. It is flat (C3): every value is an integer, a boolean or a
  `clean`ed string of at most 80 characters, and its key set is fixed per kind, every key present:
  - **`repo`**: `id` (the member id, `pack.repo_id`, which every store node id the browser holds already starts
    with, and which `/api/repos/<id>/` and the `repos` choices rows use; never the `repo:` key), `files`, `routes`,
    `language` (its main one, or `""`), `has_pack`, `commit` (8 hex, or `""`), `indexed_on` (`YYYY-MM-DD` or
    `date unknown`), and one integer per grain of `graph_links.GRAINS`: `links_package`, `links_module`,
    `links_proto`, `links_http`, `links_grpc`, `links_message` (the distinct units it consumes or provides, in the gated links:
    `graph_walk.link_unit`, issue-148), and `role` (one of `graph_choices.ROLES`, or `""`: issue-148's fixed rule,
    `graph_choices.role`). A `repos` edge also carries `grains`, its distinct count per grain. `id` is the member id on
    purpose (Decision 14). `files`, `routes`, `language`, `commit` and `indexed_on` come from the aggregate read of
    each linked member's store (Decision 9).
  - **`link`**: the eight checked values of the first of its rows in `graph_impact`'s row order (`consumer_path`,
    `line`, `key`, `provider_path`, `grain`): `provider` (the provider's `graph_impact.label`, never its id),
    `provider_path`, `package_path`, `key`, `grain`, `consumer_path`, `line` and `confidence`; plus `rows`, how many
    rows the node stands for. The walks already take only rows that pass `graph_impact.safe_row`, so no other row
    reaches `attrs`.

`run_trace` is unchanged apart from the additive keys, and still caps at `MAX_NODES`.

### 3. `GET /api/graph/node?id=ID` (`graph_view.node`)

This route serves the details panel, with C3's contract and body. `id` is the only parameter. It must be a store
node id of a `CLICKABLE` kind that the live store of the repository serving the request holds. A sibling's store is
never opened for it (Decision 45).

```python
# graph_view.py (dashboard.py writes the pair with its own _json, as K6's diagram() does)
NODE_NAMES = ("id",)
DEGREE_COUNT_MAX = 10_000
def node(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]
```

The answers, checked in this order (no browser value in any text):

| Status | Body | When |
|---|---|---|
| 400 | `unknown parameter <name>` | a name other than `id` (the first, sorted) |
| 400 | `send exactly one id` | `id` missing, blank or repeated |
| 400 | `id must be 1 to 512 characters` | too long |
| 409 | `OFF` (K6's text) | `graph.enabled` off |
| 404 | `graph_report.NO_INDEX` | no index, or a store that cannot be read |
| 400 | `unknown node` | the store holds the id, but its kind is not in `CLICKABLE`; or the id starts `repo:` or `link:` |
| 404 | `no such node in the index` | the store does not hold the id |
| 200 | the body below | otherwise |

The 200 body is C3's, every key present:

```json
{"id": "<store node id>", "kind": "route", "label": "<cleaned>", "path": "orders/api.py", "line": 40,
 "key": "http:POST:/orders", "signature": "", "repo": "",
 "indexed": {"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-05"},
 "degree": {"in": {"calls": 3}, "out": {"handled_by": 1}}, "confidence": {"exact": 3, "heuristic": 1},
 "route": {"method": "POST", "template": "/orders"}}
```

- `id` is the id asked for (it passed the store lookup, so it is the store's own value). `label` follows
  `neighbours`' rule (`_flow_label` for routes and symbols, `_label` for the rest), `clean`ed. `path` is the
  repository-relative path (a checked path, else `""`), `line` is 0 when the node has none.
- `key`: the node's stored key when it passes `SAFE_ID` (a route's `http:`, `screen:` or `grpc:` key, for one),
  else `""`.
- `signature`: `clean(…, 80)` for a symbol, `""` for every other kind.
- `repo`: `""` (this repository; K9d fills a sibling's).
- `indexed`: the store's `{repo: "", commit (8 hex, or ""), indexed_on}`, as `as_json`'s `indexed` rows.
- `degree`: `{"in": {kind: n}, "out": {kind: n}}`, counted over the store's edges by kind; a kind with no edge is
  absent. Each count is capped at `DEGREE_COUNT_MAX`, and a capped count is sent as the cap.
- `confidence`: `{"exact": n, "heuristic": n}` over the same edges, in and out together, both keys present, each
  capped the same way.
- `route`: `{"method", "template"}`, rebuilt from the checked `http:` key (`graph_http`'s rules), for an HTTP route.
  It is `null` for every other node, a `screen:` or `grpc:` route included.

The body never carries a node's `text`, a summary, doc prose or a model-written answer. It is not
`graph_report.node_json`.

**The card route (Decision 6).** `GET /api/graph/card` (and `/api/repos/<id>/graph/card`) takes no parameter. It
serves the Card view's text:

```python
# graph_view.py
def card(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]
```

The answers, in this order, with no browser value in any text: 400 `unknown parameter <name>` (any name, the first,
sorted); 409 `OFF` when `graph.enabled` is off; 409 `not set up here` for a context the dashboard does not serve with a
pack (Decision 8); 404 `graph_report.NO_INDEX` for no index or an unreadable store; 200
`graph_report.card_json(graph_card.card(conn, ""))` of the serving repository's live store, which is the CLI's
`graph card --json` (read-only roles may already run it). The panel draws the body as a header (the repository with its commit, index date and counts as chips) over a grid of
titled panels (Entry points, with each owner's route count and first routes; Entities, with their docs; Packages; Tests),
every value set as text (issue #129; it was one monospace text block). It opens no sibling's store
and no path.

### 4. The map component (`dashboard_ui/graph_map.js`)

One component draws every view on both tabs and replaces `graph.js`'s `svgGraph` and `graphLayout`. The Mermaid text
stays beside it. The behaviour is §6's: circles coloured by kind, a legend, three radius steps by degree, a ring on
the current node, and labels under the circle wrapped to two lines and cut at 32 characters, with the full label as
the hover title. Edges have arrowheads and a chip with the edge kind (or, between repositories, the grain and its
distinct count, drawn from the edge's `grains` as `module ×400 · package ×1`; issue-148). Under "Colour by: kind" a
repository is coloured by its role, the legend lists the roles, and a repository circle carries a language badge
(issue-148).
Pan, zoom, Fit, drag-to-pin (double-click unpins), hover lighting, click to open the panel, "Expand" and "Hide", a
search box, Tab and Enter, "Colour by" (kind, repository, directory, cluster) with soft hulls, legend toggles, the
hubs/cycles/orphans switches, "Copy SVG", "Copy Mermaid" and "Download SVG".

The rules this spec adds:

- **Layout.** `repos`, `module` and `neighbours` merges use the force layout. `flow` and `trace` use the layered
  positions `as_json` already sends (`layer`, `order`). "Layout: map | layers" swaps them on any view, in the
  browser only, with no server parameter.
- **The force layout** is a pure function `mapLayout(answer, steps)` with no DOM. Nodes start at their `seed`. The
  forces are repulsion, an edge spring, collision by radius and a pull toward the centre and toward the node's
  cluster centre. It runs `LAYOUT_STEPS` fixed steps before the first paint (the plan sets the number from the
  300-node timing) and uses no random source (no `Math.random`, `Date` or `performance`). Pinned nodes do not move.
  Two runs on one answer give equal positions.
- **Bundling.** `bundleEdges(edges)` groups edges by unordered pair into one line. Each edge keeps its chip, stacked
  in `(kind, label)` order. The line's width is a step function of the summed `count`. The line is dashed when every
  edge in it is dashed; otherwise it is solid and the dashed chips are marked.
- **Expand** asks `view=neighbours&target=<key>` and merges by `key`. A node with no key is merged by its `(kind,
  label)`. New nodes start at their seed, offset around the expanded node, and the layout runs its fixed steps with
  the old nodes pinned, so nothing already drawn jumps. If the merge would pass `MAX_NODES_LIMIT`, it is refused with
  a fixed line. Expand is offered only on a node that has a key (Decision 45).
- **The cap line.** When the answer's `more` is above 0, the map shows a fixed "N more not drawn" line in place of
  K6's "and N more" node. The Mermaid text keeps K6's `more` node unchanged.
- **Text only.** Every label, title and chip is set with `textContent` or a text node, and every attribute name is a
  literal in the file. `graph.js` and `graph_map.js` contain no `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
  `document.write`, `eval` or `new Function`. A test scans for them.
- **Saving.** "Download SVG" serialises the drawn SVG with `XMLSerializer`, wraps it in a `Blob` and an object URL,
  clicks a temporary link and revokes the URL. It calls no server route. "Copy SVG" and "Copy Mermaid" use the
  existing `copyText`.

### 5. The pickers (`graph_choices.py`, `GET /api/graph/choices`, `graph.js`)

`graph.js` keeps the tab's bar, the view switch, the freshness line and the panel, and drops the target box and
"Draw". The bar is a row of pickers read left to right. Each has a filter box (arrow keys, Enter, Escape), and a
change in any of them draws at once:

| View (URL) | Pickers |
|---|---|
| Workspace (`repos`) | **Repositories**: a multi-select filtered by language, cluster and "pack or git only", with "Choose shown", "Clear shown" and "+ their direct neighbours" |
| Module (`module`) | **Repository** › **Directory** (the tree, with file and route counts; no "(whole repository)" row, Decision 7) |
| Flow out (`flow-out`) | **Repository** › **Entry point**: grouped by owner and filtered by kind and by "no test reaches it", closed by **Roots (inferred)** and **Start from code** |
| Flow in (`flow-in`) | **Repository** › **Target**: grouped as entities, interfaces and methods |
| Card (`card`) | **Repository**, drawn from `GET /api/graph/card` as a grid of panels (Decision 6) |
| Trace (`trace`) | none (Decision 10): a trace is reached from an item node's panel, the run page's Trace tab and the search row |

Each picker's last row is "Search the whole index for …". It is the only place free text reaches the server: it runs
today's `GET /api/graph?view=…&target=<text>` (`graph_walk.resolve`). One match draws, and several are listed as
candidates, as today.

The repository chosen is shared by Module, Flow and Card. Its picker lists only the contexts the dashboard serves
live with `graph.enabled` on (Decision 8), read from the dashboard's existing repository list, so `choices` rows need
no new field; a git-only or graph-off member is on the workspace map and in the Repositories picker only. The page
asks each list, `/api/graph`, `/api/graph/node` and `/api/graph/card` of the chosen repository through that
repository's scoped form `/api/repos/<id>/…` (Decision 11). The URL is
`#/graph/<view>?repo=<id>&target=<id>[&cluster=links]`. A value is used only if the matching list holds it, and the
page re-reads the list before it draws. A value the list does not hold is dropped, never echoed, and never sent to
the server. A Repositories multi-select repeats `repo`. Choosing a repository in the workspace map's panel ("Card",
"Module map", "Flows") sets the shared repository and opens that view.

On the workspace map, the Repositories selection filters the drawn `repos` answer in the browser. "+ their direct
neighbours" adds the repositories one link away, drawn at reduced opacity.

**The route.** `GET /api/graph/choices?list=NAME[&repo=ID]` has C3's parameters, body, `ROWS_MAX = 200` and `more`.
`graph_choices.choices(name, stores, links, members) -> dict` is pure: it reads no file and no clock, and the caller
passes the open stores and the gated links. `graph_view.choices(repo, cfg, query)` checks the parameters, opens the
stores and calls it. For `dirs`, `entries` and `targets`, `stores` holds the one live store of the serving
repository (Decision 11). Only for `repos` does `graph_view` also open each linked member's store, read-only and as
hostile input, for the aggregate counts of Decision 9.

```python
# graph_choices.py (pure; reads no file and no clock)
LISTS = ("repos", "dirs", "entries", "targets")   # K9e appends "entities"
ROWS_MAX = 200
ROOTS_MAX = 50
LOOKED_FOR: Mapping[str, str]                      # language -> the readers' fixed text
def choices(name: str, stores: Mapping[str, sqlite3.Connection], links: LinkSet | None,
            members: Sequence[Member]) -> dict
# graph_view.py
CHOICE_NAMES = ("list", "repo")
def choices(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]
```

The answers, checked in this order (no browser value in any text):

| Status | Body | When |
|---|---|---|
| 400 | `unknown parameter <name>` | a name other than `list` and `repo` (the first, sorted) |
| 400 | `send exactly one list` | `list` missing, blank or repeated |
| 400 | `list must be one of repos, dirs, entries, targets` | another value (`entities` included, until K9e appends it) |
| 400 | `the repos list takes no repo` | `repo` with `list=repos` |
| 400 | `send exactly one repo` | `repo` missing, blank or repeated for `dirs`, `entries` or `targets` |
| 409 | `OFF` (K6's text) | `graph.enabled` off |
| 409 | `not set up here` | the serving context is not set up, so there is no pack and no graph to list (Decision 8) |
| 404 | `no such repository in the workspace` | `repo` is not a row id of the `repos` list |
| 400 | `repo must be the repository this route serves` | `repo` is a row id of the `repos` list but not the serving repository's own id (Decision 11) |
| 404 | `graph_report.NO_INDEX` | no index, or a store that cannot be read |
| 200 | the body below | otherwise; a list with no rows is `{"groups": [], ...}`, never an error |

The 200 body is C3's, every key present in every row:

```json
{"list": "entries", "groups": [{"label": "<engine text or a cleaned owner label>",
   "rows": [{"id": "<store node id; a dir path ending in /; or a repo id in the repos list>",
             "key": "<checked key or \"\">", "label": "<cleaned>", "kind": "route", "inferred": false,
             "counts": {"files": 0, "routes": 0, "tests": 2}, "indexed_on": ""}]}],
 "more": 0, "looked_for": ""}
```

- `kind` is the row's node kind (`file`, `symbol`, `route`), or `repo` in the `repos` list and `dir` for a directory
  row in the `dirs` list. An entry point's family (`http`, `screen`, …) is its `key`'s prefix, which the page's
  kind filter reads; there is no separate field.
- `counts` always holds `files`, `routes` and `tests`, 0 where a list does not count it. `indexed_on` is `""`
  outside the `repos` list. `inferred` is `false` outside the Roots group.
- A `repos` row adds `language` (a string, `""` when unknown), `has_pack` (a boolean) and `cluster` (a string,
  always `""` in K9v, Decision 12). No other list's row carries them.
- Groups come in the order the lists below give, rows in each group's order; a group with no rows is left out.
  `ROWS_MAX` counts the rows of all groups together, in that order, and `more` counts the rows past it.
  `looked_for` is `""` except as `entries` says.

The lists for K9v are:

- **`repos`.** One row per linked member when the user's `workspace.graph` is on (`graph_workspace.linked_ids()`, the
  gated links). Otherwise one row for this repository. A row holds its id (`pack.repo_id`, the same as
  `graph_workspace.member_id`), its `clean`ed label, `language` (the most common `files.lang` of its store, ignoring
  docs and manifests), `has_pack`, `cluster` (`""`, Decision 12), `counts.files`, `counts.routes` and `indexed_on`
  (read from each member's store as Decision 9 says; a store that fails gives zero counts and `""`),
  with `kind: "repo"` and `key: ""`. Two groups, labelled `pack` and `git only`, in that order, each sorted by
  label, then by id.
- **`dirs`.** One group, labelled `Directories`: the repository's directories and files from `graph_store.files`,
  as one flat list in path order, a directory's row before the rows under it (when the list is cut at `ROWS_MAX`, the
  directories are kept first and the files fill the rows left, so a folder with many files never hides a later
  folder; the page builds the tree from the
  `/`s). A directory row has `kind: "dir"`, `key: ""`, its path with a trailing `/` as `id` (which `resolve` already
  takes as a module target), its last segment as `label`, and as `counts.files` and `counts.routes` the files and
  `route` nodes under it at any depth (what a module view of that prefix walks). A file row has `kind: "file"`, its
  store node id as `id`, `key: ""`, its file name as `label`, `counts.files: 1` and its `route` nodes as
  `counts.routes`. The repository's root is not a row (Decision 7).
- **`entries`.** Groups, in this order:
  - **The entry points**, one group per owner, labelled and ordered as `graph_card.card` groups them (each
    controller, the minimal APIs, convention-routed pages, Razor Pages, screens). Each row is a `route` node: its
    store node id as `id`, its checked route key (`http:…`, `screen:…`) as `key`, `kind: "route"`, `label` by
    `_flow_label`, `inferred: false` and `counts.tests`: the tests that reach the route's handler file, by
    `graph_walk._tests`'s rule, counted up to `TESTS_MAX`.
  - **Roots (inferred).** The files that are neither a source of a `tests` edge nor a target of an `imports`,
    `references` or `tests` edge, plus the symbols in non-test files that are not a target of a `calls` or
    `references` edge. They are computed per request and capped at `ROOTS_MAX = 50` (files first, in path order, then
    symbols, by path and line), each with `inferred: true`, `kind` `file` or `symbol`, its store node id as `id` and
    `key: ""`. The group is labelled `Roots (inferred)`.
  - **Start from code.** Labelled `Start from code`: the files of the repository in path order, as `dirs`' file
    rows, up to the rows left under `ROWS_MAX`. A file
    starts a flow (`graph_walk.TAKES["flow"]` holds `file`). A symbol is reached from the file's details panel or the
    search row.
  - **`looked_for`.** When a repository has no entry point, `looked_for` is the fixed text "No entry points found in
    <label> (<languages>). Looked for: <readers>." The readers are joined from a `LOOKED_FOR` table keyed by language
    (C# → controllers, minimal APIs, MVC pages, Razor Pages; TypeScript and JavaScript → Express, Fastify, Koa and
    NestJS routes, Next.js, React Router, Angular and Vue screens; Python → FastAPI and Flask routes; Java → Spring
    routes; and so on, one entry per reader the engine has). The page then shows roots and "Start from code", never an
    empty map.
- **`targets`** (flow in). Groups:
  - **Entities**: the symbols that are a `stores` target.
  - **Interfaces**: the symbols that are a target of `binds` or `inherits` and have no `contains` child that is a
    `handled_by` target.
  - **Methods**: the remaining symbols that are a target of `calls`.

  The groups are labelled `Entities`, `Interfaces` and `Methods`, in that order, and a symbol is listed in the first
  group it qualifies for only. Each row is `kind: "symbol"`, its store node id as `id`, `key: ""`, its label by
  `_flow_label`. Each group is sorted by in-degree (descending), then by label, then by id. K9d's messages add their
  group when they exist.

Every row's label goes through `graph_diagram.clean`. Every `key` is a checked key (`SAFE_ID`), or `""`. No path or
label from the browser is opened or echoed. `repo` is refused for `repos`. It is required once for `dirs`, `entries`
and `targets`, and must be a row id of the `repos` list, or the answer is 404 `no such repository in the workspace`.
It must also be the serving repository's own id (Decision 11), or the answer is 400 `repo must be the repository this
route serves`: no sibling store is opened for these lists. A `repos` row that the dashboard does not serve with
`graph.enabled` on stays in the `repos` list (so the workspace map and the Repositories picker show it) and is
handled as Decision 8 says.

### 6. The details panel (`graph.js`)

Clicking a node opens the panel:

- For a node with a key, the panel reads `GET /api/graph/node?id=<key>`.
- For a `repo` or `link` node, it reads the node's `attrs` from the drawn answer.
- For a `more` or `call` node, it shows the label alone.

The panel sets every value as text. Its actions route by kind as `graphClick` does today: a file, doc or package
opens its module, a symbol or route opens its flow (out, and for a symbol also in), and an item opens its trace.
"Copy key" copies the key. A `repo` node also has "Open", which switches the dashboard to that repository's Graph
tab, and "Card", "Module map" and "Flows", which set the shared repository; each uses `attrs.id`, and only when the
`repos` choices list holds that id. On a repository the dashboard does not serve with `graph.enabled` on, "Open",
"Card", "Module map" and "Flows" are disabled and show a fixed reason, `not set up here` or `graph.enabled is off`
(Decision 8). A flow's panel lists `tests` and `tests_total` as text (Decision 13), and the Card view's text is
drawn from `GET /api/graph/card`. Every enabled action reaches the view it names.

### 7. Docs, changelog and backlog

- Playbook §18 gains "The map": the pickers, the panel, the layout switch, saving a picture and the URL form. It
  replaces the "Diagrams" paragraph that describes the box drawing. §14 does not change, because K9v adds no config
  key.
- `ARCHITECTURES.md` and `CLAUDE.md` gain `graph_choices.py`, `graph_map.js` and the three routes (`graph/node`,
  `graph/choices`, `graph/card`) in the module map and the K6 paragraph.
- `CHANGELOG.md` gets one `Added` line for the map, the pickers and the panel, and one `Changed` line saying that the
  dashboard's `repos` and `module` default cap is now 150 and that `/api/graph`'s `view must be one of …` refusal
  now lists `neighbours`. The version is bumped as `CLAUDE.md` requires.
- `backlog.yml` gains two items:
  - `agentflow-knowledge-graph-k9e`: K9e's collapsible `module`, `domain`, `graph_schema.py` and client state, with
    `depends_on: [issue-118]` and a note that its plan uses `security-and-hardening` for the worker.
  - `agentflow-knowledge-graph-build-rev`: `graph build --rev`.

## Commands

```bash
# What K9v adds: no CLI command, no config key. The dashboard gains:
#   GET /api/graph?view=neighbours&target=ID[&max=N][&cluster=dir|links]
#   GET /api/graph?...&cluster=dir|links            (repos, module, neighbours)
#   GET /api/graph/node?id=ID
#   GET /api/graph/card                             (no parameter)
#   GET /api/graph/choices?list=repos|dirs|entries|targets[&repo=ID]
# each also under /api/repos/<id>/…

# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Project structure

```
agentflow/graph_diagram.py          MAP_MAX_NODES, CLUSTER_DEPTH, CLUSTERS_MAX, PROPAGATION_ROUNDS; Diagram.degree,
                                    cluster, clusters, cycles, seed; build(..., cluster=); as_json's additive keys
agentflow/graph_walk.py             neighbours(); module/trace fill DNode.path
agentflow/graph_choices.py          new, pure: LISTS, ROWS_MAX, ROOTS_MAX, LOOKED_FOR, choices()
agentflow/graph_view.py             neighbours and cluster in _params; node(); card(); choices(); repo attrs; the bounded
                                    aggregate reads of sibling stores (Decision 9)
agentflow/dashboard.py              dispatch of /api/graph/node, /api/graph/card and /api/graph/choices (both forms);
                                    graph_map.js listed
agentflow/dashboard_ui/graph_map.js new: layout, bundling, drawing, interaction, saving (pure helpers exported for node)
agentflow/dashboard_ui/graph.js     pickers, URL, panel over graph_map.js; target box and box drawing removed
agentflow/dashboard_ui/run.js       the Trace tab draws through graph_map.js
agentflow/dashboard.html            the map's styles (palette, hulls, chips, panel)
agentflow/tests/test_graph_diagram.py, test_graph_view.py, test_graph_choices.py (new), test_dashboard_js.py
docs/agentflow-playbook.md §18, ARCHITECTURES.md, CLAUDE.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py, backlog.yml
```

The new code follows the engine's split: `graph_choices.py` is pure and tested on its own, and `graph_view.py` opens
the stores and acts. No file in the security overlay's `when_paths` changes.

## Testing strategy

The proposal's "The map (K9v)" paragraph holds. Concretely:

- **`test_graph_diagram.py`**:
  - `degree` on a small graph equals the summed `count`.
  - `dir` clusters cut at 2 segments, and a single-node cluster is not listed.
  - `links` clusters are the same on two calls and on a reordered `Subgraph`.
  - `cycles` marks exactly the edges of a 3-node `imports` cycle and none of a `references` cycle.
  - `seed` is equal across two builds, and a node's seed does not change when an unrelated node joins.
  - K6's existing `mermaid` output and `as_json` keys are unchanged for each existing fixture query (a snapshot of
    the old keys' values).
- **`test_graph_view.py`**:
  - `view=neighbours` refuses a missing, repeated or over-long target, an id of a non-`CLICKABLE` kind, and a `repo:`
    or `link:` key, each without echoing the value.
  - `view=neighbours` answers the hop-1 set without `answer` or `pr` nodes.
  - `cluster` on `flow` gives `the flow view takes no cluster`.
  - `max` defaults to 150 for `repos`, `module` and `neighbours`, and to 60 for `flow` and `trace`.
  - The existing K6 and K9b refusal texts are unchanged.
  - `/api/graph/node` gives C3's body for a route and for a symbol, holds no `text`, summary or doc prose, refuses a
    non-`CLICKABLE` id (400) and an unknown one (404) without echoing either, and never opens a sibling's store.
  - A `repo` node's `attrs` carry only whole numbers, booleans and cleaned short strings, and `attrs.id` is the member
    id, never a `repo:` key (Decision 14).
  - The sibling-store aggregate reads (Decision 9) run only when `graph.share` is not `none`, read only the `files`
    languages, the `route` node count and the `meta` commit and `built_at`, and a store that is corrupt, hostile or
    slow gives zero counts and `""` without failing the answer.
  - `/api/graph/card` gives `card_json` of the serving store, refuses any parameter, and answers 409 `OFF` and 404
    `NO_INDEX` as the other routes do.
  - `as_json` carries `tests` and `tests_total` on every answer (`[]` and 0 outside `flow`), and `why=1` on `flow`
    answers `unknown parameter why`.
- **`test_graph_choices.py`**:
  - Each list is grouped, cleaned and capped at 200 with `more`.
  - `repo` is refused for `repos`, required for the others, and an id the `repos` list does not hold is 404 and not
    echoed. A row id other than the serving repository's own is 400 `repo must be the repository this route serves`
    and opens no sibling store.
  - A repository's `cluster` is `""` in the `repos` list, and the `repos` view draws no `dir` cluster.
  - The C# fixture's entries group by controller.
  - The library fixture (no entry point) gives roots and "Start from code" with the "looked for" line naming its
    language's readers.
  - A hostile label (control characters, markup, 10 KB) comes back cleaned and cut.
  - Roots exclude test files.
- **`test_dashboard_js.py`** (node, no DOM):
  - `mapLayout` gives equal positions twice.
  - On generated answers of 17, 60, 150 and 300 nodes, no two circles overlap after `LAYOUT_STEPS`, and 300 nodes lay
    out in under a second (timed, with a generous margin for CI).
  - `bundleEdges` gives one line per pair with every label.
  - The neighbourhood of a hovered node is its edges' far ends.
  - Legend toggles and "Colour by" give the expected sets.
  - A click routes by kind.
  - Expand merges by key and keeps old positions.
  - The pickers' filters and facets give the expected rows.
  - A URL builds the same choice it was made from, and a URL value the lists do not hold is dropped.
  - "Download SVG" builds a `Blob` and calls no `api(`.
  - A scan of `graph.js` and `graph_map.js` fails on `innerHTML`, `outerHTML`, `insertAdjacentHTML`,
    `document.write`, `eval(`, `new Function` or `setAttribute(` with a non-literal name.
- **Frozen things stay frozen.** `test_portability.py`, the golden `explain` files, `validate` with 0 warnings,
  `test_packaging.py` and `uvx ruff@0.17.4 check .`.

## Boundaries

- **Always:**
  - Read the store and the gated links, never repository code.
  - Build labels with `graph_diagram.clean` and keys with `SAFE_ID`.
  - Set every label on the map as text.
  - Keep the routes read-only and stateless.
  - Refuse an unknown parameter or value without echoing it.
  - Keep the layout deterministic.
- **Ask first:**
  - A new config key, CLI command, node kind or edge kind.
  - A route beyond the four this spec names (C3's `graph/node` and `graph/choices`, `neighbours` on `graph`, and the
    card route of Decision 6).
  - Opening a sibling's store for anything but the aggregate counts of Decision 9.
  - Any third-party JS or Python dependency.
- **Never:**
  - Write a diagram to a file from the engine.
  - Send a `repo:` or `link:` key, a node's `text`, a summary, doc prose or a model-written answer to the browser.
  - Open a path the browser names.
  - Use `innerHTML` or one of its relatives.
  - Use a random source or a clock in the layout.
  - Change the golden `explain` files.

## Success criteria

The K9v items of issue #118's acceptance criteria, with Amendment 4 applied:

1. **Deterministic layout.** One answer draws the same positions twice. On fixtures of 17, 60, 150 and 300 nodes no
   two circles overlap after the first paint's steps, and 300 nodes lay out in under a second (`test_dashboard_js.py`,
   node, no DOM).
2. **Readable.** The fixture workspace's `repos` view and a 150-node `module` view of the agentflow fixture draw with
   every edge's label on the picture and one line per pair.
3. **Attributes are one click away.** Every drawn node opens a details panel with its kind, location, repository,
   index age and degree by edge kind, and every action in it reaches the view it names.
4. **Nothing has to be typed.** Each repository's module map and card, a flow out from each entry point and a flow
   in to each entity are reachable with the pickers alone, for every repository the dashboard serves with
   `graph.enabled` on (any other member is on the workspace map, with its actions disabled and the reason shown). A copied URL opens the same view, and a URL value the
   lists do not hold is dropped. Each entity's domain map is K9e's.
5. **Every repository has somewhere to start.** A repository with no entry point shows the "looked for" line and
   offers roots or "Start from code".
6. `/api/graph/choices` returns each list grouped, cleaned and capped at 200 rows with a `more` count. It refuses a
   `repo` the `repos` list does not hold, and a `repo` that is not the serving repository's own, without echoing it.
7. `view=neighbours` and `/api/graph/node` refuse an id the index does not hold, or a kind a click may not draw,
   without echoing it. The panel JSON holds no doc text, summary or answer, and for a sibling only the link row's
   checked values.
8. `as_json` gives `degree`, `clusters`, `cycle`, `seed`, `tests` and `tests_total` on small graphs as C1 and C3 say
   (`why` is K9e's). The CLI's and MCP's
   `graph diagram` outputs are byte-identical, and `/api/graph`'s existing keys keep their values for every query
   that names no new parameter, except that the default cap of `repos` and `module` is 150 (Amendment 4) and the
   `view must be one of …` refusal lists `neighbours` (§2).
9. "Download SVG" builds its blob in the browser and calls no server route. The scan for `innerHTML` and its
   relatives passes.
10. `test_portability.py`, `validate`, the golden `explain` files and `uvx ruff@0.17.4 check .` pass.
    `test_packaging.py` passes with the version bump and the changelog entry.

## Out of scope (deferred)

- **K9e** (its own backlog item, Amendment 1): `module` collapse and `--expand`, the per-cluster cut report and
  `EXPAND_MAX`, the `domain` view and `graph diagram domain`, `graph_schema.py`, client state, the `entities` list,
  and "Colour by source". The Eloquent-style acceptance item goes with K9e, or with K9p if K9e lands first.
- **`graph build --rev`** (its own backlog item, Amendment 2).
- **A repository "kind" filter** (Amendment 3), until a `repos` row field and a rule to derive it are specified.
- **The `why` parameter and a per-node `why` field** (Decision 13), the **"(whole repository)" Directory row**
  (Decision 7) and a **Trace picker with an `items` list** (Decision 10): K9e, K9e and a later slice respectively.
- **Drawing a repository the dashboard does not serve** (a git-only or graph-off member) from a pack-less store seam
  (Decision 8).
- **A canvas or WebGL renderer** (Open Question 15 of the proposal).
- **Cross-repository flow, messages, gRPC and link proposals** (K9d). The map draws a `proposed` edge dashed once
  one exists.
- **Commands and jobs as entry points** (K9f), PHP (K9p), Python, Java and Go bindings (K9c). The map draws whatever
  kinds the index holds.
- **The card and the flow in a run's prompt** (K9b-ctx).

## Amendments

To the K9 proposal (Decision 49) and to issue #118. Each was settled in this run's define step.

1. **K9v ships alone.** §6 and the issue's Summary leave the split to the plan. This module is K9v. K9e is a backlog
   item that depends on it (§7). K9e's plan uses `security-and-hardening`, because `graph_schema.py` reads untrusted
   schema files in the worker.
2. **`graph build --rev` is not part of this issue.** It is the proposal's §6 "Optional" and the Commands line marked
   K9e. It becomes its own backlog item.
3. **The Repositories picker has no "kind" filter.** §6 lists one (service, web app, library, config), but C3's
   `repos` row has no field for it and nothing in the index classifies a repository. The filters are language,
   cluster and "pack or git only".
4. **`MAP_MAX_NODES` (150) is the dashboard's default only.** C1 calls it "the default cap of the repos, module and
   domain views". `build()` keeps `MAX_NODES` (60) as its default. `graph_view` passes 150 for `repos`, `module` and
   `neighbours`. The CLI `graph diagram` and the MCP `graph_diagram` tool keep 60 unless `--max-nodes` is given, so
   their output is byte-identical. The issue's criterion "existing K6 outputs are unchanged for every query that
   names no new parameter" holds for the CLI and MCP. For `/api/graph` it holds for the keys' values apart from this
   cap, and the changelog says so.
5. **A fourth dashboard route, `GET /api/graph/card`** (Decision 6). C3 names three route changes; this one is added
   so the issue's "each repository's card is reachable with the pickers" holds. It is the CLI's `graph card --json`.
6. **`choices`' `repo` is the serving repository's own id** (Decision 11). C3 let `repo` be any `repos` row id and gave
   `choices` a `stores` mapping of the members' stores. For `dirs`, `entries` and `targets`, `stores` now holds one
   store, and another row id answers 400. The `repos` list alone opens sibling stores, for aggregate counts
   (Decision 9).
7. **A `repos` row's `cluster` is `""`** (Decision 12). §5 gave "the parent folder's name", which names a local path.
8. **`tests` and `tests_total` join `as_json`; `why` moves to K9e** (Decision 13). C3 (headed "K9v, K9e") listed all
   three for K9v and K9e together.
9. **Issue-148's Amendment 1 to Decision 9** (`docs/agentflow-issue-148-proposal.md`). `graph_choices.aggregate` also
   reads each linked sibling store's route nodes counted by bucket (`screen`, `contract`, `server`): integers only, no
   text, under the same per-store clock and row bound and through the same hostile-input opener, and a failed read
   gives no role. The counts feed a repository's `role` attr and the map's role colours. Boundaries still put any
   other sibling-store read under "Ask first".

## Decisions

1. **Refusal texts.** K6's and K9b's shipped refusal texts stay. Only K9v's new parameters use C3's generalised `the
   <view> view takes no <name>` (C6: callers keep their answers). The one exception is the list inside `view must be
   one of …`, which gains `neighbours` because the list is the set of views (API review, §2).
2. **Seeds are keyed by the store key, not the answer id.** `n0`, `n1`, … change with the cut. The key does not, so
   a node keeps its place across a `neighbours` merge and a reload.
3. **`neighbours` leaves out `answer` and `pr` nodes**, as the context pack does. The map draws no model-written
   label, even a cleaned one.
4. **The force layout and the bundling run in the browser over server seeds.** The server sends no positions for map
   views beyond `seed`, so the "Layout: map | layers" switch needs no second request.
5. **"Start from code" lists files.** A symbol starts a flow from its file's panel or the search row. The list stays
   under `ROWS_MAX` without a fourth list.
6. **The card route.** `GET /api/graph/card` (and `/api/repos/<id>/graph/card`) takes no parameter and answers
   `graph_report.card_json(graph_card.card(conn, ""))` of the serving repository's live store; the panel draws it as
   text (§3, Amendment 5). Exposes nothing the CLI's `graph card --json` does not already give read-only roles.
7. **No "(whole repository)" row in the Directory picker.** `resolve` takes no empty module target, and without K9e's
   collapse a whole repository is an arbitrary first 150 files. K9e adds it, meaning the top-level directories as
   nodes.
8. **Module, Flow and Card are for live, graph-enabled contexts only.** A git-only member or a pack with the graph
   off is listed on the workspace map and in the Repositories picker; the Repository picker of Module, Flow and Card
   omits it; the panel's "Open", "Card", "Module map" and "Flows" are disabled with the fixed reason `not set up here`
   or `graph.enabled is off`; `choices` and `card` answer 409 with that text. No sibling store is opened to draw
   (K6's live-store-only rule holds).
9. **Sibling counts are aggregate reads of each linked store.** For the `repos` list and the `repo` node's `attrs`, per
   request, each linked member's store is opened read-only as hostile input through `graph_workspace`'s opener, only
   when its `graph.share` is not `none`. Only aggregates are read (`files` rows by `lang`, the `route` node count,
   `meta` commit and `built_at`), under a per-store time and row bound; a store that fails gives zero counts and `""`.
   This is the one sibling-store read the Boundaries allow, and the plan uses `security-and-hardening` for it.
10. **No Trace picker.** C3 has no `items` list and §6 no picker; a trace is reached from an item node's panel, the run
    page's Trace tab and the search row. An `items` list would amend C3.
11. **`choices` reads the serving repository's store only.** `repo` must be the serving repository's own id (the default
    repository's on the legacy route, `<id>` on `/api/repos/<id>/graph/choices`); another `repos` row id answers 400
    `repo must be the repository this route serves`, an unknown id 404 `no such repository in the workspace`. The page
    asks every list, `/api/graph`, `/api/graph/node` and `/api/graph/card` of a chosen repository through its scoped
    form, so `graph_view` stays stateless and confined to one `RepoContext` (Amendment 6).
12. **A repository has no `dir` cluster in K9v.** The `repos` row's `cluster` is `""`; the `repos` view's clusters come
    only from `cluster=links`, and the Repositories picker's cluster filter reads the drawn answer's `cluster` ids.
    No folder name reaches the browser, and `graph_walk.repos` keeps its signature (Amendment 7).
13. **`tests` and `tests_total` are added to `as_json`; `why` is not.** The two are filled in `Subgraph` by K9b and cost
    additive keys (`[]` and 0 outside `flow`). `why=1` stays refused as `unknown parameter why` until K9e, with
    `domain` and a per-node `why` field (Amendment 8).
14. **A `repo` node's `attrs.id` is the member id.** It is the prefix of every store node id the browser holds and the
    id `/api/repos/<id>/` and the `repos` rows use. It is not a `repo:` key, so Decision 45 of the K9 proposal holds
    unchanged as written.

## Open Questions

None. All nine questions of the second round are resolved below.

**Resolved (2026-12-06, grilling, each as recommended)**

- **Q1 — The Card view's route.** Add `GET /api/graph/card` (Decision 6; §3, Amendment 5, Boundaries, Commands).
- **Q2 — "(whole repository)" in the Directory picker.** Left out; K9e adds it (Decision 7; §5, Out of scope).
- **Q3 — A repository the dashboard does not serve with the graph on.** On the workspace map and the Repositories
  picker only, actions disabled with a fixed reason, `choices` and `card` answer 409 (Decision 8; §5, §6, Out of scope).
- **Q4 — Where a sibling's counts come from.** Bounded read-only aggregate reads of each linked store; the plan uses
  `security-and-hardening` (Decision 9; §2, §5, Testing strategy, Next step).
- **Q5 — A Trace picker.** None in K9v (Decision 10; §5, Out of scope).

**Resolved (2026-12-06, API review, each as recommended)**

- **Q6 — Which store `choices` reads.** The serving repository's own, `repo` must be its id, else 400 (Decision 11;
  §5, Amendment 6, Testing strategy, Success criteria 6).
- **Q7 — A repository's `cluster`.** `""` in K9v, `cluster=links` only (Decision 12; §1, §5, Amendment 7).
- **Q8 — `why`, `tests` and `tests_total`.** `tests` and `tests_total` added, `why` moves to K9e (Decision 13; §2,
  Amendment 8, Success criteria 8, Out of scope).
- **Q9 — `attrs.id` and K9 Decision 45.** `attrs.id` is the member id, Decision 45 holds (Decision 14; §2).

## Next step

A human approves this spec by changing `Status: proposed` to `approved`. Then `writing-plans` writes
`docs/plans/<date>-issue-118-…md` with `frontend-ui-engineering` for `graph_map.js` and the pickers. No file in the
security overlay changes, but the plan uses `security-and-hardening` for the sibling-store aggregate reads of
Decision 9, which open hostile input, and the `security-auditor` agent reviews them.
