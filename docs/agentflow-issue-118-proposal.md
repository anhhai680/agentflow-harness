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
`Diagram` gains four fields, each with an empty default so that K6's callers and the Mermaid text do not change:

- **`degree`**: the sum of `count` over the kept edges that touch the node (C1). It needs no further query.
- **`cluster` and `clusters`.** With `cluster="dir"` (the default, Open Question 16), a node's cluster is the
  directory part of its repository-relative path, cut to its first `CLUSTER_DEPTH = 2` segments. A node with no path
  (repo, link, more, item, run) has no cluster. With `cluster="links"`, clusters come from a deterministic label
  propagation over the kept edges: each node starts with its own index as its label, there are `PROPAGATION_ROUNDS =
  10` rounds in kept-node order, and each node takes the label most of its neighbours hold, ties going to the
  smallest. Only a cluster of 2 or more nodes is listed. Clusters are numbered `c0`, `c1`, … by size, then by label,
  and at most `CLUSTERS_MAX = 24` are listed; the nodes of the rest have no cluster. Each listed cluster carries its
  label (`clean`ed; for `links`, the label of its node with the highest degree) and `more: 0`. K9e fills `more` with
  the per-cluster cut.
- **`cycles`**: the kept edges of kind `imports` or `calls` whose two ends lie in the same strongly connected
  component, of size 2 or more, of the kept `imports`/`calls` graph. The component search is iterative (no
  recursion limit on a hostile graph).
- **`seed`**: an integer `(x, y)` start position for each kept node. It is a pure function of the node's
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
  rest. The target is `current`. The walk is `graph_walk.neighbours(conn, root, max_nodes) -> Subgraph` with
  `view="neighbours"`, stopped at `HARD_STOP * max_nodes`.
- **`cluster`** (`dir` | `links`) is taken by `repos`, `module` and `neighbours`. Its default is `dir`.
- **`max`** defaults to `MAP_MAX_NODES` for `repos`, `module` and `neighbours`, and to `MAX_NODES` for `flow` and
  `trace` (C3). The limit stays `MAX_NODES_LIMIT` (300).
- **`as_json`** gains, all additive (C3): per node `degree`, `cluster`, `seed` and `attrs`; per edge `kind`,
  `count`, `cycle` and `proposed` (`dashed` stays, true when `heuristic` or `proposed`); and at the top `clusters`.
  `attrs` is `{}` except on a `repo` or `link` node:
  - A `repo` node's `attrs` hold `files`, `routes`, `language` (its main one, or `""`), `has_pack`, `commit` (8
    hex) and `indexed_on`, and its links by grain (`{"package": 3, "http": 1}`).
  - A `link` node's `attrs` hold the eight checked values of its row that K6 already lets through.
  - Every value is a whole number, a boolean, or a `clean`ed string under 80 characters.

  The repository counts come from each linked member's store (Open Question 4).
- **Refusal text.** A K9v parameter sent to a view that does not take it is refused as `the <view> view takes no
  <name>` (C3). The texts K6 and K9b already ship (`unknown parameter depth`, `unknown parameter direction`, `the
  repos view takes no target`) do not change, so today's tests and callers keep their answers (C6). No value from the
  browser appears in any message.

`run_trace` is unchanged apart from the additive keys, and still caps at `MAX_NODES`.

### 3. `GET /api/graph/node?id=ID` (`graph_view.node`)

This route serves the details panel, with C3's contract and body. `id` is the only parameter. It must be a store
node id of a `CLICKABLE` kind that the live store of the repository serving the request holds. A sibling's store is
never opened for it (Decision 45). The body is:

- `id`, `kind`, `label` (`clean`ed), `path`, `line` and `key` (a checked key or `""`).
- `signature`: `clean(…, 80)`, for a symbol only.
- `repo`: `""`.
- `indexed`: `{repo, commit (8 hex), indexed_on}`.
- `degree`: `{"in": {kind: n}, "out": {kind: n}}`, counted over the store's edges by kind. Each count is capped at
  `DEGREE_COUNT_MAX = 10_000`, and a capped count is sent as the cap.
- `confidence`: `{"exact": n, "heuristic": n}` over the same edges.
- `route`: `{"method", "template"}`, rebuilt from the checked `http:` key (`graph_http`'s rules), for an HTTP route.
  It is `null` for every other node, a `screen:` or `grpc:` route included.

The body never carries a node's `text`, a summary, doc prose or a model-written answer. It is not
`graph_report.node_json`.

### 4. The map component (`dashboard_ui/graph_map.js`)

One component draws every view on both tabs and replaces `graph.js`'s `svgGraph` and `graphLayout`. The Mermaid text
stays beside it. The behaviour is §6's: circles coloured by kind, a legend, three radius steps by degree, a ring on
the current node, and labels under the circle wrapped to two lines and cut at 32 characters, with the full label as
the hover title. Edges have arrowheads and a chip with the edge kind (or the grain and count between repositories).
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
| Module (`module`) | **Repository** › **Directory** (the tree, with file and route counts) |
| Flow out (`flow-out`) | **Repository** › **Entry point**: grouped by owner and filtered by kind and by "no test reaches it", closed by **Roots (inferred)** and **Start from code** |
| Flow in (`flow-in`) | **Repository** › **Target**: grouped as entities, interfaces and methods |
| Card (`card`) | **Repository** (Open Question 1) |
| Trace (`trace`) | none (Open Question 5) |

Each picker's last row is "Search the whole index for …". It is the only place free text reaches the server: it runs
today's `GET /api/graph?view=…&target=<text>` (`graph_walk.resolve`). One match draws, and several are listed as
candidates, as today.

The repository chosen is shared by Module, Flow and Card. The URL is
`#/graph/<view>?repo=<id>&target=<id>[&cluster=links]`. A value is used only if the matching list holds it, and the
page re-reads the list before it draws. A value the list does not hold is dropped, never echoed, and never sent to
the server. A Repositories multi-select repeats `repo`. Choosing a repository in the workspace map's panel ("Card",
"Module map", "Flows") sets the shared repository and opens that view.

On the workspace map, the Repositories selection filters the drawn `repos` answer in the browser. "+ their direct
neighbours" adds the repositories one link away, drawn at reduced opacity.

**The route.** `GET /api/graph/choices?list=NAME[&repo=ID]` has C3's parameters, body, `ROWS_MAX = 200` and `more`.
`graph_choices.choices(name, stores, links, members) -> dict` is pure: it reads no file and no clock, and the caller
passes the open stores and the gated links. `graph_view.choices(repo, cfg, query)` checks the parameters, opens the
stores and calls it. The lists for K9v (`entities` is K9e's and answers 400 `list must be one of …` until then) are:

- **`repos`.** One row per linked member when the user's `workspace.graph` is on (`graph_workspace.linked_ids()`, the
  gated links). Otherwise one row for this repository. A row holds its id (`pack.repo_id`, the same as
  `graph_workspace.member_id`), its `clean`ed label, `language` (the most common `files.lang` of its store, ignoring
  docs and manifests), `has_pack`, `cluster` (`dir` mode: the parent folder's name, `clean`ed; `""` when only one),
  `counts.files`, `counts.routes` and `indexed_on`. The grouping is by "pack" and "git only". Rows are capped and
  sorted by label.
- **`dirs`.** The repository's directories from `graph_store.files`, as a flat list in path order (the page builds
  the tree from the `/`s). Each row has `counts.files` and `counts.routes`, and indented under each directory are its
  files. A directory's `id` is its path with a trailing `/`, which `resolve` already takes as a module target. A
  file's `id` is its store node id.
- **`entries`.** Groups:
  - **The entry points**, grouped by owner as `graph_card.card` groups them (each controller, the minimal APIs,
    convention-routed pages, Razor Pages, screens). Each row is a `route` node with its checked key, `kind` (the key
    family), `inferred: false` and `counts.tests`: the tests that reach the route's handler file, by
    `graph_walk._tests`'s rule, counted up to `TESTS_MAX`.
  - **Roots (inferred).** The files that are neither a source of a `tests` edge nor a target of an `imports`,
    `references` or `tests` edge, plus the symbols in non-test files that are not a target of a `calls` or
    `references` edge. They are computed per request and capped at `ROOTS_MAX = 50`, each with `inferred: true`.
  - **Start from code.** The files of the repository in path order, up to the rows left under `ROWS_MAX`. A file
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

  Each group is sorted by in-degree, then by label. K9d's messages add their group when they exist.

Every row's label goes through `graph_diagram.clean`. Every `key` is a checked key (`SAFE_ID`), or `""`. No path or
label from the browser is opened or echoed. `repo` is refused for `repos`. It is required once for `dirs`, `entries`
and `targets`, and must be a row id of the `repos` list, or the answer is 404 `no such repository in the workspace`.
A `repos` row that the dashboard does not serve with `graph.enabled` on is handled as Open Question 3 decides.

### 6. The details panel (`graph.js`)

Clicking a node opens the panel:

- For a node with a key, the panel reads `GET /api/graph/node?id=<key>`.
- For a `repo` or `link` node, it reads the node's `attrs` from the drawn answer.
- For a `more` or `call` node, it shows the label alone.

The panel sets every value as text. Its actions route by kind as `graphClick` does today: a file, doc or package
opens its module, a symbol or route opens its flow (out, and for a symbol also in), and an item opens its trace.
"Copy key" copies the key. A `repo` node also has "Open", which switches the dashboard to that repository's Graph
tab, and "Card", "Module map" and "Flows", which set the shared repository. Every action reaches the view it names.

### 7. Docs, changelog and backlog

- Playbook §18 gains "The map": the pickers, the panel, the layout switch, saving a picture and the URL form. It
  replaces the "Diagrams" paragraph that describes the box drawing. §14 does not change, because K9v adds no config
  key.
- `ARCHITECTURES.md` and `CLAUDE.md` gain `graph_choices.py`, `graph_map.js` and the three routes in the module map
  and the K6 paragraph.
- `CHANGELOG.md` gets one `Added` line for the map, the pickers and the panel, and one `Changed` line saying that the
  dashboard's `repos` and `module` default cap is now 150. The version is bumped as `CLAUDE.md` requires.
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
agentflow/graph_view.py             neighbours and cluster in _params; node(); choices(); repo attrs
agentflow/dashboard.py              dispatch of /api/graph/node and /api/graph/choices (both forms); graph_map.js listed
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
  - A `repo` node's `attrs` carry only whole numbers, booleans and cleaned short strings.
- **`test_graph_choices.py`**:
  - Each list is grouped, cleaned and capped at 200 with `more`.
  - `repo` is refused for `repos`, required for the others, and an id the `repos` list does not hold is 404 and not
    echoed.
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
  - A route beyond the three C3 names, and the card route (Open Question 1).
  - Opening a sibling's store for anything but the aggregate counts of Open Question 4.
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
   in to each entity are reachable with the pickers alone. A copied URL opens the same view, and a URL value the
   lists do not hold is dropped. Each entity's domain map is K9e's.
5. **Every repository has somewhere to start.** A repository with no entry point shows the "looked for" line and
   offers roots or "Start from code".
6. `/api/graph/choices` returns each list grouped, cleaned and capped at 200 rows with a `more` count. It refuses a
   `repo` the `repos` list does not hold, without echoing it.
7. `view=neighbours` and `/api/graph/node` refuse an id the index does not hold, or a kind a click may not draw,
   without echoing it. The panel JSON holds no doc text, summary or answer, and for a sibling only the link row's
   checked values.
8. `as_json` gives `degree`, `clusters`, `cycle` and `seed` on small graphs as C1 and C3 say. The CLI's and MCP's
   `graph diagram` outputs are byte-identical, and `/api/graph`'s existing keys keep their values for every query
   that names no new parameter, except that the default cap of `repos` and `module` is 150 (Amendment 4).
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

## Decisions

1. **Refusal texts.** K6's and K9b's shipped refusal texts stay. Only K9v's new parameters use C3's generalised `the
   <view> view takes no <name>` (C6: callers keep their answers).
2. **Seeds are keyed by the store key, not the answer id.** `n0`, `n1`, … change with the cut. The key does not, so
   a node keeps its place across a `neighbours` merge and a reload.
3. **`neighbours` leaves out `answer` and `pr` nodes**, as the context pack does. The map draws no model-written
   label, even a cleaned one.
4. **The force layout and the bundling run in the browser over server seeds.** The server sends no positions for map
   views beyond `seed`, so the "Layout: map | layers" switch needs no second request.
5. **"Start from code" lists files.** A symbol starts a flow from its file's panel or the search row. The list stays
   under `ROWS_MAX` without a fourth list.

## Open Questions

1. **The Card view needs a route that C3 does not define.** The dashboard has no card route today, and the issue
   asks for "each repository's … card" to be reachable with the pickers.
   - **A (recommended):** add `GET /api/graph/card` (no parameter, plus the scoped form). It answers
     `graph_report.card_json(graph_card.card(conn, ""))` of the serving repository's live store, which is the CLI's
     `graph card --json` that read-only roles may already run. The panel draws it as text.
   - **B:** leave Card out of K9v's pickers and file it with K9e.
2. **"(whole repository)" in the Directory picker.** §6 lists it, but `resolve` takes no empty module target, and
   without K9e's collapse a whole repository is just its first 150 files.
   - **A (recommended):** leave it out of K9v. K9e adds it, where it means the top-level directories as nodes.
   - **B:** accept `target=.` for `module` as the root prefix, cut at the cap.
3. **Module, Flow and Card for a repository the dashboard does not serve with `graph.enabled` on** (a git-only
   member, or a pack with the graph off). `/api/repos/<id>/graph` answers 409 for it today.
   - **A (recommended):** it is listed on the workspace map and in the Repositories picker only. The Repository
     picker of Module, Flow and Card lists only live, graph-enabled contexts. On such a node, the panel's "Open",
     "Card", "Module map" and "Flows" are disabled with a fixed reason ("not set up here" or "graph.enabled is off"),
     and `choices` answers 409 for it with that text. No sibling store is opened to draw.
   - **B:** draw it through a pack-less store seam like K9b's `flow.GraphAt`.
4. **Where a sibling's counts come from.** The `repos` row (`language`, `files`, `routes`) and the `repo` node's
   `attrs` need numbers that `links.sqlite` does not hold (`RepoRow` has only id, label, commit, built_at and
   digest).
   - **A (recommended):** per request, open each linked member's store read-only, as hostile input, through
     `graph_workspace`'s opener, and only when its `graph.share` is not `none`. Read only aggregates (`files` rows
     by `lang`, the `route` node count, `meta` commit and `built_at`) under a per-store time and row bound. A store
     that fails to open gives zero counts and `""`. This matches C3's `stores` mapping.
   - **B:** take counts only from `links.sqlite` and K9w's `refresh.json`, with no file count and no language, and
     size every repository equally.
5. **Trace in the Graph tab has no picker** in §6 or C3 (there is no `items` list).
   - **A (recommended):** no Trace picker in K9v. A trace is reached from an item node's panel, from the run page's
     Trace tab and from the search row.
   - **B:** add an `items` list to `/api/graph/choices`, which amends C3.

## Next step

A human approves this spec by changing `Status: proposed` to `approved`. Then `writing-plans` writes
`docs/plans/<date>-issue-118-…md` with `frontend-ui-engineering` for `graph_map.js` and the pickers. No file in the
security overlay changes, so the plan needs no `security-and-hardening` unless Open Question 4 A is taken, in which
case it reviews the sibling-store reads.
