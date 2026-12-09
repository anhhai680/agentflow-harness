# Spec: knowledge graph slice K6 — diagrams and the Graph tab

Status: proposed

**Depends on:** knowledge-graph, agentflow-knowledge-graph-k2, agentflow-knowledge-graph-k3a

Slice K6 of `docs/agentflow-knowledge-graph-proposal.md` (status `approved`; §7 "Diagrams", §9 "CLI", the Security
section, the rollout table and success criterion 7). That proposal is the design, and this spec does not repeat it. The
model, the store and the build are K1's and K1b's. The context layer (`item`, `lesson`, `run`, `answer` and `pr` nodes)
is K2's (`docs/specs/agentflow-knowledge-graph-k2.md`). The workspace, `links.sqlite`, the share gate, `graph impact`
and the eight checked values of a sibling's row are K3a's (`docs/specs/agentflow-knowledge-graph-k3a.md`). The `route`
node and its keys are K3b's, and the HTTP rows and the `workspace.calls` gate are K3c's. They stay as built. GitHub
issue #76 is the slice's request.

This spec settles:
- what each of the four views (`repos`, `module`, `flow`, `trace`) walks, over the nodes and edges K1 to K3c built;
- the cap, the walk depth and the "and N more" node, with no config key;
- the Mermaid text: its node ids, its labels and how it stays byte-stable;
- the command `agentflow graph diagram`, which is for people and reads only the live files;
- the dashboard's Graph tab, its routes, its own SVG renderer and its click-through;
- the trace on a run's page.

Where this spec differs from the proposal's text, the difference is listed under "Amendments". The nine product
decisions asked before this spec are listed under "Decisions".

## Objective

A person working in a repository, or across a workspace, can see its structure as a picture instead of a list: which
repositories use which, what a module imports and what imports it, what an entry point reaches, and how a backlog item
became a spec, a plan, runs, PRs and changed files. `agentflow graph diagram <view>` prints Mermaid text, which a
person pastes where Mermaid renders (a GitHub comment, an editor preview). The dashboard's Graph tab draws the same
diagram as an SVG of its own for up to 60 nodes and offers the Mermaid text to copy for a larger one. A run's page shows
the run's trace.

Diagrams are generated on request from the index and never written to a file, in `docs/` or anywhere else.

Not in K6:
- A diagram for agents. `graph diagram` is not on the read-only roles' allow list, and `agents.py` doesn't change.
- A diagram in a PR body.
- A `task` node, a `command` node, a `satisfies` edge or any other change to the model, the extractors or the build.
- A config key. The cap and the depths are engine constants with CLI flags.
- Any editing from the Graph tab, and a button that builds the index.
- A vendored JS library or a new dependency.

## Assumptions

1. **Off means unchanged.** With `graph.enabled` off (the default) and the user's `workspace.graph` off, the CLI's
   other commands, every prompt, every run, the PR body, the dashboard page and `agentflow explain` are byte-identical
   to before. `graph diagram` with no store prints `graph_report.NO_INDEX` and exits 1, as `graph show` does.
2. **Read-only, live files.** A diagram reads the repository's live store (`graph_store.path_for`) and, for `repos` and
   for a `flow` that reaches a link, the user's `links.sqlite` (`graph_links.links_path`). It writes nothing, runs no
   build and calls no network.
3. **Not inside a run.** `graph diagram` refuses when `AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` is set, with
   "graph diagram is for people; it does not run inside an agentflow run" and exit 1, as `graph build` does. No agent
   is given it in K6 (decision 7), and a run's pinned links hold only that run's rows, which would draw a partial
   `repos` view.
4. **The diagram shows what the index holds.** A view draws nodes and edges of the indexed commit, never the working
   tree. Each diagram names the index's commit and date (`graph_impact.indexed_on`).
5. **Labels come from checked values.** A label is built from a node's kind, its path, its name and engine text, each
   passed through one cleaning function. A node's `title`, `summary`, `signature` or text is never drawn, and an
   `answer` node is never a node of any view.
6. **Byte-stable.** The same store and the same links give the same Mermaid text, byte for byte: node ids, node order
   and edge order come from sorted keys, never from a query's row order or a clock.

## Design

### 1. The pieces

- `graph_walk.py` reads: one function per view opens nothing itself, takes an open store connection (and, for `repos`
  and `flow`, a loaded and gated `LinkSet`, §2) and returns a `Subgraph`. It uses only `graph_store`'s existing reads
  (`meta`, `node`, `nodes_at`, `files`, `search`, `neighbours`, `incoming`) and adds no SQL and nothing to the schema.
  An outgoing hop is `graph_store.neighbours(conn, id, 1)` filtered to the edges whose `src` is `id` and whose kind the
  view follows (one hop per call, so the walk's own depth, not `neighbours`' `DEPTH_MAX` of 3, bounds it); an incoming
  hop is `graph_store.incoming(conn, id, kinds)`. A node `neighbours` cuts at its `NEIGHBOURS_MAX` (200) rows is walked
  only that far, and the diagram says nothing of it.
- `graph_diagram.py` is pure (reads no file and no clock): `build(sub, max_nodes) -> Diagram` applies the cap (§4),
  the ids, the labels (§3) and the layout (§7), and two renderers of a `Diagram`: `mermaid(d) -> str` (§6) and
  `as_json(d) -> dict` (§7).
- `flow.py` adds the `graph diagram` subcommand (§6).
- `graph_view.py` serves the dashboard's Graph routes (§7) and the run page's trace route (§8) over the same two
  modules.
- `dashboard_ui/graph.js` draws a `Diagram`'s JSON as SVG (§7).

The interfaces between them (`graph_walk` → `graph_diagram` → `flow.py` / `graph_view.py`):

```python
# graph_walk.py
VIEWS = ("repos", "module", "flow", "trace")
DEPTHS = {"module": (1, 3), "flow": (4, 8)}   # view -> (default, max); repos and trace take no depth
HARD_STOP = 10                                # the walk stops at HARD_STOP * max_nodes nodes (§4)

@dataclass(frozen=True)
class Indexed:
    repo: str           # "" for this repository; a sibling's or a workspace member's graph_impact.label
    commit: str         # the first 8 characters of the indexed commit (graph_links.COMMIT checked; else "")
    indexed_on: str     # graph_impact.indexed_on(built_at): "YYYY-MM-DD" or "date unknown"

@dataclass(frozen=True)
class DNode:
    key: str            # unique in a Subgraph: the store's node id; "repo:<member id>"; "link:<provider id>:<provider_path>:<key>"
    kind: str           # a NODE_KINDS value, "repo" or "link" ("more" is added by graph_diagram only)
    label: str          # already cleaned (§3)
    layer: int = 0      # the walk's distance from a root (trace: its fixed layer, §2), used by the cap and the layout
    group: str = ""     # module view: the module's prefix for a node inside it, else ""
    current: bool = False  # run-page trace only (§8): the run's own `run` node and the `pr` nodes it contains

@dataclass(frozen=True)
class DEdge:
    src: str            # DNode.key
    dst: str            # DNode.key
    kind: str           # an EDGE_KINDS value, or "link" in repos and flow
    label: str          # "" or engine text such as "imports", "package x3"
    heuristic: bool     # drawn dashed

@dataclass(frozen=True)
class Subgraph:
    view: str           # a VIEWS value
    nodes: tuple[DNode, ...]  # every node the walk reached, in no particular order
    edges: tuple[DEdge, ...]  # both ends in `nodes`
    indexed: tuple[Indexed, ...]  # this repository's index; repos: each member in `links.repos`; flow: plus each
                                  # sibling a link node names. Sorted by repo label.
    stopped: bool       # the walk hit its hard stop, so the cut count is a floor ("and N+ more")

def repos(links: LinkSet) -> Subgraph
def module(conn, root: Target, depth: int, max_nodes: int) -> Subgraph
def flow(conn, root: Target, depth: int, max_nodes: int, links: LinkSet | None, here: str) -> Subgraph
    # links None: workspace.graph off or no usable links file; here: this repository's member id
def trace(conn, root: Target, max_nodes: int, *, run_id: str = "", runs: bool = True) -> Subgraph
    # set only by §8: run_id marks that run's nodes `current`; runs=False stops after the plan docs (layers 0 to 4)

# Target resolution (§5)
@dataclass(frozen=True)
class Target:
    node: Node | None   # the resolved node, or None for a module directory prefix
    prefix: str = ""    # module view only: "<dir>/" when the target is a directory

@dataclass(frozen=True)
class Missing:
    message: str        # "no such target in the index: <target>", or a kind refusal (§5)

@dataclass(frozen=True)
class Ambiguous:
    candidates: tuple[str, ...]   # up to 20 node ids, sorted

def resolve(conn, view: str, text: str) -> Target | Missing | Ambiguous

# graph_diagram.py
MAX_NODES = 60
MAX_NODES_LIMIT = 300

@dataclass(frozen=True)
class Diagram:
    view: str
    nodes: tuple[DNode, ...]   # the kept nodes, in the kept order of §4
    ids: Mapping[str, str]     # DNode.key -> "n0", "n1", …
    groups: tuple[tuple[str, str], ...]  # (subgraph id "s0", its cleaned label), module view only
    edges: tuple[DEdge, ...]   # both ends kept, sorted as §6 says
    layout: Mapping[str, tuple[int, int]]  # DNode.key -> (layer, order in the layer)
    more: int                  # nodes cut, 0 when none
    more_plus: bool            # Subgraph.stopped
    indexed: tuple[Indexed, ...]
    target: str = ""           # the target as typed, for §6's header only; "" for `repos` and the run page's trace

def clean(text: str, limit: int = 80) -> str
def build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "") -> Diagram
def mermaid(d: Diagram) -> str
def as_json(d: Diagram) -> dict
```

### 2. The four views

Each view has a default depth, a maximum depth and a target. A target is resolved by lookup, never parsed into a path
or opened (§5).

| View | Target | Walk | Depth |
|---|---|---|---|
| `repos` | none | the workspace's repositories and the linker's rows between them | none |
| `module` | a file, a directory, or a `package` node | the module's files, what they import, what imports them | default 1, max 3 |
| `flow` | a route key, a symbol, or a file | outgoing `references` and `imports` from the entry point | default 4, max 8 |
| `trace` | an item id, or a spec doc | item → spec → requirements and sections → plan → runs → PRs → touched files | fixed |

**`repos`.** Needs the user's `workspace.graph` on (else "cross-repository links are off (workspace.graph)" and exit
1, the message `graph impact` prints). It reads no store of this repository, so it works where this repository has no
index. **The gated links**, which `repos` and `flow` both read, are, in this order:
1. `graph_links.load(graph_links.links_path())`; a missing or unusable file (`graph_store.Unusable`, `sqlite3.Error`,
   `OSError`, `ValueError`) gives, for `repos`, "no links yet: run `agentflow graph build --all`" and exit 1 (the
   message `graph impact` prints), and for `flow`, no links (`links=None`);
2. `graph_links.restricted(links, graph_workspace.linked_ids())`: the share gate read now, from the user file and
   each member's share gate, fail-closed (an error gives no member). This is one step stricter than `graph impact`,
   which leaves a share turned `none` since the last relink to that relink;
3. `graph_links.http_gated(links, graph_workspace.allowed_calls())`.

Each remaining `RepoRow` is a node keyed `repo:<id>` and labelled `repo <graph_impact.label(repo)>`. The edges are the
remaining rows that pass `graph_impact.safe_row(row, links.repos)` grouped by `(consumer, provider)`:
one edge per pair, from the consumer to the provider, labelled with the pair's distinct grains (`module, package`; no
counts), dashed only when every row of the pair is `heuristic`. When no surviving row has a declared-call grain
(`graph_links.GATED_GRAINS`), the answer's `note` says `no service links: declare workspace.calls` and the tab shows it;
when a pair was joined with a `workspace.calls` line that is still declared (`graph_workspace.allowed_calls`) and matched no
call, the note says `no service links: the declared workspace.calls matched no calls in the index` instead (#143).
A repository with no rows is still a node. Nothing of a row but its two repositories, grain and confidence reaches this view.

**`module`.** The target is a file path in the `files` table, a directory prefix that some indexed file starts with
(`<dir>/`), or a `package` node (its manifest's directory is the prefix). The module's files are the files under the
prefix (or the one file), drawn in one Mermaid `subgraph`. From each, depth 1 adds the `imports` edges out (the files it
imports) and the `imports` and `tests` edges in (the files that import or test it, through `graph_store.incoming`),
collapsed to file level: a symbol's `references` edge becomes one edge between the two files, `heuristic`, labelled
`references`. Depth 2 and 3 repeat from the files depth 1 added. Edges inside the module are drawn; edges among outside
files are not.

**`flow`.** The target is a route (by its key, `http:GET:/users/:id` or `grpc:pkg.Svc/Method`), a symbol (by node id,
or a qualified name that `search` finds exactly once among `symbol` nodes) or a file path. A CLI command is named by its
handler symbol (decision 9). A route steps first to the file that `contains` it. From there the walk follows outgoing
`references` (symbol → symbol, file → route) and `imports` edges, breadth first, to the depth. A `references` edge is
heuristic and drawn dashed, as is every edge whose `confidence` is `heuristic`. When `workspace.graph` is on and a file
on the walk is the `consumer_path` of a row of the gated links whose `consumer` is this repository's member id
(`graph_workspace.member_id(pack.checkout_root(repo))`), the row is drawn as one terminal node in the sibling, keyed
`link:<provider id>:<provider_path>:<key>` (two rows with the same provider, path and key are one node): its label is
the sibling's `graph_impact.label`, the row's `provider_path` and its `key` (K3a amendment 5's checked values; a row
that fails `graph_impact.safe_row(row, links.repos)` is left out). The edge to it is kind `link`, labelled with the
row's grain and dashed when the row is `heuristic`; two rows from the same file to the same link node are one edge,
dashed only when every row of it is `heuristic`. The sibling's own store is never opened
and its `references` are never walked (decision 3). With `workspace.graph` off, the walk stops at the repository's edge
with no note.

**`trace`.** The target is a backlog item id (the `item` node `item:<id>`, K2 §1) or a spec doc's path (the `doc`
node that `specifies` an item; its item becomes the root). The edges as K2 stores them point from the spec, the plan
and the run to the item (`graph_backlog.py`, `graph_runs.py`), so most layers are incoming hops. From the item (layer
1), in this order of layers:
2. the `doc` nodes of `incoming(item, ["specifies"])` (the spec docs);
3. the `section` and `requirement` nodes each spec `contains` (outgoing; `decision` and `question` nodes are not drawn);
4. the `doc` nodes of `incoming(item, ["implements"])` (the plan docs);
5. the `run` nodes of `incoming(x, ["implements"])` for `x` the item, each spec and each plan;
6. each run's `pr` nodes (outgoing `contains`);
7. each run's touched files (outgoing `touches`; an end with no node is skipped).
Layer 0 is the items the root `depends_on` (outgoing), with no walk past them. An end of the wrong kind at a layer is
skipped. There is no plan-task layer: the index has no `task` node (decision 1). Every edge of the trace is exact.
`answer` nodes are skipped though a run `contains` them.

### 3. Labels

`graph_diagram.clean(text, limit=80)` is the one cleaner. Every character outside
`A-Z a-z 0-9 space _ . , : / ( ) @ + = * -` becomes `_`, runs of `_` collapse, and a longer text is cut to `limit`
characters ending in `...`. So no label can hold `"`, `#`, `<`, `>`, a backtick, `{`, `}`, `[`, `]`, `|`, `%`, `;`,
a newline or a non-ASCII character, and none can close a Mermaid label or start a directive.

A label is `<kind> <value>` built only from:
- a file: its path; a directory or package: its path;
- a symbol: its qualified name, a route: its key (rebuilt from the checked key as K3b's context line is), a section or
  requirement: its name, a doc: its path;
- an item: its id; a run: its run id; a pr: `PR #<number>`;
- a repository: `graph_impact.label`; a sibling's link node: `<label>: <provider_path> <key>`;
- engine text: an edge label, the "and N more" node, the header comment.

### 4. The cap and "and N more"

`graph_diagram.MAX_NODES = 60`. `--max-nodes N` takes 1 to 300 (`_graph_number(1, 300)`). The walk records every node
it reaches with its layer. Nodes are kept in order of layer, then kind (in `NODE_KINDS` order, then `repo`, then
`link`), then key, until the cap; the roots (layer 0 of `module`, `flow`; the item of `trace`) are always kept. When
nodes are cut, one node `more` labelled `and N more` (N the count cut) is added, with no edge, and every edge to a cut
node is dropped. The `more` node doesn't count against the cap, and it is not in the JSON `nodes` list: the JSON gives
`more` and `more_plus` instead (§7) and the Mermaid text draws it. The walk itself stops at `HARD_STOP` × the cap nodes,
and then N is shown as `and N+ more`.

### 5. Resolving a target

A target is a string from a person (CLI argument or browser field). It is looked up in this order and is never joined to
a path, opened or passed to git. An empty target, or one over 512 characters, is refused before any lookup. The steps
are tried in this order, and the first that finds something wins (a text that finds nothing at a step goes on to the
next, so a route key, which holds `:`, fails step 1 and is found at step 2):
1. a node id, when the text holds `:` (`item:<id>`, `run:<id>`, `pr:<n>`, or a code node's id, as `graph show` takes
   it): `graph_store.node(conn, text)`;
2. a route key (the text starts `http:` or `grpc:`): the `route` nodes of
   `graph_store.search(conn, text, kind="route", limit=graph_store.SEARCH_MAX)` whose `name` equals the text and whose
   trust is not `model`;
3. a path (the text with one trailing `/` removed): the `file` or `doc` node among `graph_store.nodes_at(conn, path)`
   when `path` is in `graph_store.files(conn)`; for `module` only, else a directory prefix `<path>/` that at least one
   key of `files` starts with (`Target(None, "<path>/")`);
4. for `flow`, the `symbol` nodes of `graph_store.search(conn, text, kind="symbol", limit=graph_store.SEARCH_MAX)`
   whose qualified `name` equals the text; for `trace`, `graph_store.node(conn, "item:" + text)`.

`search` is a word match ranked by bm25, so steps 2 and 4 look at its best `SEARCH_MAX` (200) hits only; a name whose
words are that common can be missed, and its node id (step 1) still finds it. The resolver adds no SQL.

The node a step finds must be of a kind the view takes, else the answer is `Missing("a <kind> node is not a target of
the <view> view")`:

| View | Takes |
|---|---|
| `module` | `file`, `doc`, `package` (its manifest's directory is the prefix), or a directory prefix |
| `flow` | `route`, `symbol`, `file` |
| `trace` | `item`, or a `doc` with an outgoing `specifies` edge (its item is the root; a doc that specifies more than one item is `Ambiguous` over the item ids) |

No match is `Missing("no such target in the index: <target>")`, the target through `printable` and cut to 80
characters. More than one match (a name defined twice) is `Ambiguous`: up to 20 candidate node ids, sorted. The CLI
prints the message, or one candidate per line after "more than one node matches; name one of:", and exits 1 in both
cases; the dashboard answers as §7 says.

### 6. The command

```
agentflow graph diagram repos [--max-nodes N] [--json]
agentflow graph diagram module TARGET [--depth N] [--max-nodes N] [--json]
agentflow graph diagram flow TARGET [--depth N] [--max-nodes N] [--json]
agentflow graph diagram trace TARGET [--max-nodes N] [--json]
```

It prints the Mermaid text (or, with `--json`, `json.dumps(as_json(d), indent=2)`, §7's diagram shape). `-C <path>` and `--config` work as for every `graph` command (`_graph_arg`), and like `show` it loads
the pack and reads the store even when `graph.enabled` is off. Like `query`, `show` and `why`, it has no `--all`: the
`repos` view is the workspace view (decision 10). Every line printed goes through `printable`.

**Arguments.** `diagram` is a parser under `graph` with one subparser per view (`dest="diagram_view"`, required):
`repos` takes no `TARGET`; `module`, `flow` and `trace` take one `TARGET`. `--depth` exists on `module`
(`_graph_number(1, 3)`, default 1) and `flow` (`_graph_number(1, 8)`, default 4) only, and `--max-nodes` on all four
(`_graph_number(1, 300)`, default 60). An argument argparse refuses exits 2, as every command's does.

**Output and exit.** Exit 0 with a diagram. Every refusal is one `error: <message>` line (or, for `Ambiguous`, the line
of §5 and one candidate per line), printed as text even with `--json`, as `graph show` prints its errors, and exits 1:
inside a run (assumption 3), no index (`graph_report.NO_INDEX`, for every view but `repos`), the `repos` refusals of
§2, and `Missing` and `Ambiguous` (§5).

**The header.** The first line is `%% agentflow graph diagram <view>` followed, for a view with a target, by one space
and the cleaned target (`clean`, §3) of `Diagram.target`, which the command and the route pass to `build(..., target=)`;
an empty `target` writes no space and no target. The second is `%% indexed: ` and the `indexed` list joined by `, `: for one
repository `<commit> <indexed_on>`, and for several `<label> <commit> <indexed_on>` (the `Indexed.repo` label, sorted
by it). An empty `Indexed.commit` is written `unknown`.

The Mermaid text, for the `repos` view of a three-repository workspace:

```
%% agentflow graph diagram repos
%% indexed: app 1a2b3c4d 2026-12-02, lib 5e6f7a8b 2026-12-01, stray 9c0d1e2f 2026-11-30
flowchart LR
  n0["repo app"]
  n1["repo lib"]
  n2["repo stray"]
  n0 -->|"package x2"| n1
  n0 -.->|"http x1"| n1
```

- `flowchart LR` for `repos`, `module` and `flow`; `flowchart TD` for `trace`.
- Node ids are `n0`, `n1`, … in the kept order of §4; subgraph ids are `s0`, …; the `more` node is `more`.
- A node line is `  <id>["<label>"]`; the module view's group is `  subgraph s0["module <prefix or path>"]`, its
  nodes' lines indented two more spaces, then `  end`; the `more` node is `  more["and N more"]` (or `N+`), last.
- An exact edge is `-->`, a heuristic edge `-.->`; a label is quoted inside `|"…"|`.
- Edges are sorted by (source id number, target id number, label).
- No `click`, no `classDef` with a URL, no `%%{init}` directive, no HTML, no style line. The two `%%` comment lines are
  engine text and checked values only.

### 7. The dashboard's Graph tab

**When it shows (decision 6).** `/api/info` (and `/api/repos/<id>/info`, its scoped form), the answer the page reads
for its tabs, gains one key, `"graph": {"enabled": bool, "repos": bool}`: `enabled` is the repository's
`cfg.graph.enabled` (`false` when the answer has no config), and `repos` is `graph_workspace.enabled()` (the user's
`workspace.graph`). Its other keys are unchanged. The page adds a Graph tab after Lessons only when `enabled` is true,
and offers the `repos` view in the picker only when `repos` is also true. With both off, the page is unchanged.

**Routes** (in `graph_view.py`, reached through `dashboard.py`'s existing dispatch, so the token, the same-site check
and `refusal(ctx)` for a repository that isn't live apply):
- `GET /api/repos/<id>/graph`, and the legacy `GET /api/graph`, which serves the default repository.
- Query parameters, read from `parse_qs` (so an empty value counts as absent), each sent at most once:

  | Name | Views | Value |
  |---|---|---|
  | `view` | all, required | one of `VIEWS` |
  | `target` | `module`, `flow`, `trace`: required; `repos`: refused | 1 to 512 characters, only looked up (§5) |
  | `depth` | `module`, `flow` only | ASCII digits, in the view's range (§6), default as §6 |
  | `max` | all | ASCII digits, 1 to `MAX_NODES_LIMIT`, default `MAX_NODES` |

  Any other name is refused.
- Every refusal is the dashboard's error body `{"error": "<message>"}`, its message engine text (a target in it goes
  through `printable` and is cut to 80 characters):

  | Status | When | Message |
  |---|---|---|
  | 400 | a parameter refused as the table says | `send exactly one <name>`, `unknown parameter <name>`, `<name> must be a whole number from <low> to <high>`, `view must be one of repos, module, flow, trace`, `the repos view takes no target` |
  | 400 | the target is `Missing` because of its kind (§5) | the `Missing` message |
  | 404 | no index (every view but `repos`) | `graph_report.NO_INDEX`'s text |
  | 404 | the target is `Missing` because nothing matched | the `Missing` message |
  | 409 | the repository's `graph.enabled` is off | `graph.enabled is off` |
  | 409 | `repos` with `workspace.graph` off | `cross-repository links are off (workspace.graph)` |
  | 409 | `repos` with no usable links file | ``no links yet: run `agentflow graph build --all` `` |

  The 409 for `graph.enabled` off follows decision 6: the tab doesn't exist then, so neither does its route (the CLI
  still reads the store, as `graph show` does).
- A 200 answer is one of two shapes. A diagram is `as_json(d)`:

  ```json
  {"view": "module",
   "indexed": [{"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-02"}],
   "nodes": [{"id": "n0", "key": "<store node id or \"\">", "kind": "file", "label": "file agentflow/graph_store.py",
              "layer": 0, "order": 0, "group": "s0", "current": false}],
   "groups": [{"id": "s0", "label": "module agentflow/graph_store.py"}],
   "edges": [{"src": "n0", "dst": "n1", "label": "imports", "dashed": false}],
   "more": 0, "more_plus": false,
   "mermaid": "%% agentflow graph diagram module ..."}
  ```

  `id` is the diagram's own id (§6), `group` a `groups` id or `""`, and `edges` name nodes by `id`, never by key. `key`
  is the store's node id, sent only for a node a click can draw (`file`, `doc`, `package`, `symbol`, `route`, `item`)
  and only when it is at most 512 characters; every other node's `key` is `""`. A `repo:` or `link:` key never reaches
  the browser. An ambiguous target is `{"candidates": ["<node id>", …]}` and nothing else.
- The store is opened per request with `graph_store.open_read` and closed after it; the links file is loaded per
  request as §2 says; no write path exists.

`graph_view.py`'s interface to `dashboard.py` returns the status and the body, and `dashboard.py` writes them with its
own `_json`:

```python
def diagram(repo: Path, cfg: Config, query: Mapping[str, list[str]]) -> tuple[int, dict]
def run_trace(run: Run, repo: Path, cfg: Config) -> tuple[int, dict]   # §8
```

**The page** (`dashboard_ui/graph.js`, listed in `UI_SCRIPTS`):
- a view picker, a target box (hidden for `repos`), a depth box for `module` and `flow`, and a Draw button;
- the index's commit and date over the drawing;
- for 60 nodes or fewer (the `more` node aside), the SVG: `graph_diagram` assigns each node its layer (the walk's
  distance; `trace` uses its fixed layers) and its order in the layer (one barycentre pass over the sorted order, so
  it is deterministic and tested in Python); `graph.js` only turns layer and order into coordinates, draws a box per
  node and a path per edge, dashed with `stroke-dasharray` when `dashed`. Every label is set with `textContent`, never
  `innerHTML`, and an id or class is never built from a label;
- for more than 60 nodes, the Mermaid text in a `<pre>` (set by `textContent`) with a Copy button, and the SVG is not
  drawn; the Mermaid text and Copy are offered under every SVG too;
- a candidate list for an ambiguous target, each a button that draws with that node id;
- clicking a node draws a new view by its node id: a `file`, `doc` or `package` node opens its `module` view, a
  `symbol` or `route` node its `flow` view, an `item` node its `trace` view; a `repo`, `link`, `run`, `pr`, section,
  requirement or `more` node does nothing. The click sends only the node's `key` as `target` (decision 8).

No editing and no build button.

### 8. The trace on a run's page

The run page gains a Trace tab, fed by `GET /api/runs/<run id>/trace` (one more name in `ARTIFACT_ROUTE`, served
wherever the run's other routes are: an unknown run is 404 `no such run`, as `_artifact_get` answers). The route takes
no query parameter (one sent is refused, 400 `unknown parameter <name>`) and draws at `MAX_NODES`. It reads the
repository's **live** store only (decision 2). The run's item is the run state's `params.module`, kept only when it
passes the check `graph_runs.py` makes of it (`_PLAIN`), so the item node looked up is `item:<module>` and nothing else:
- If the store has the run's `run` node (`run:<run id>`), the trace is `graph_walk.trace(conn, root, MAX_NODES,
  run_id=<run id>)` of the `item` that run `implements` (outgoing), with the run's `run` node and the `pr` nodes it `contains`
  marked `"current": true`.
- A run whose `params.module` is empty or fails `_PLAIN` has no `implements` edge to an item (and no `item_docs`
  edges). If the store has its `run` node, the route draws from that node as the root (decision 11): the run (layer 1),
  the `pr` nodes it `contains` (layer 2), the files it `touches` (layer 3), plus any `doc` it `implements` (a spec or
  plan, usually none), with the run and its PRs marked `"current": true`. `graph_walk.trace` takes a `run` root only
  for this route (the CLI's `trace` still takes an item or a spec doc, §5). If the store lacks the run node, nothing
  is drawn and the "not in the index" note below shows. The Trace tab is never hidden.
- Otherwise (a live run, or a finished run the store hasn't indexed yet), the trace of the run's item with
  `runs=False`, whose layers stop after the plan docs (layers 0 to 4 of §2), and the note "This run joins the index after it ends and the next
  `agentflow graph build`."
- If neither the run nor its item is in the store, the note "This run's item is not in the index (built <date>)." and no
  drawing (<date> is `indexed_on`).
- With `graph.enabled` off, the tab isn't shown, and the route answers 409 `graph.enabled is off`; with no index, 404
  with `graph_report.NO_INDEX`'s text.

A 200 answer is §7's diagram shape plus one key, `"note"`: the note's engine text, or `""`. With no drawing, `nodes`,
`groups` and `edges` are empty, `mermaid` is `""` and `more` is 0; `indexed` always carries the index's commit and
date. The answer is never `{"candidates": …}`. The pinned snapshot is never read: it exists only while the run is live
and holds no node for the run itself.

### 9. What doesn't change

`agents.py` (no allow-list entry), the PR body, `context_pack.py`, every prompt, the build, the extractors, the model,
`links.sqlite`'s schema, every config key and `config_edit.py`. No file is added to `.agentflow/` and none to `docs/`
at run time.

## Security

- **Threat:** a repository's text (a section heading, a symbol name, a path) or a sibling's row reaching the browser as
  markup or the Mermaid text as a directive. **Control:** every label passes `clean` (§3), which leaves no character
  that closes a label or starts markup; the SVG sets text with `textContent` only; a sibling's values are the ones
  `graph_impact.safe_row` already checks; `answer` nodes and every model-written text are never drawn.
- **Threat:** a browser-named target reaching the file system. **Control:** a target is looked up in the store's tables
  (§5) and never joined to a path, opened or given to git; the parameters are an enum, two bounded integers and a
  bounded string, each sent once. The routes use the dashboard's token and same-site check.
- **Threat:** a large walk tying up the dashboard. **Control:** the depth caps, the node cap and the walk's hard stop
  at 10 × the cap.
- **Threat:** an agent using the command to read the live store or the full links file from inside a run. **Control:**
  `graph diagram` refuses inside a run (assumption 3), and it is not on any allow list.
- No change to a path in `overlays.security.when_paths`. `flow.py`, `dashboard.py` and the new modules are outside it.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_view.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_graph_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
bin/agentflow graph diagram repos
bin/agentflow graph diagram module agentflow/graph_store.py --depth 2
bin/agentflow graph diagram flow cmd_graph
bin/agentflow graph diagram trace agentflow-knowledge-graph-k6
```

The test file names are the plan's to settle where an existing file already covers the CLI.

## Project structure

```
agentflow/graph_walk.py            the four walks over an open store and a LinkSet (new)
agentflow/graph_diagram.py         Subgraph -> Diagram (cap, ids, labels, layout), mermaid() and as_json() (new, pure)
agentflow/graph_view.py            the dashboard's Graph and run-trace routes (new)
agentflow/dashboard_ui/graph.js    the Graph tab and the run page's Trace tab (new)
agentflow/flow.py                  the `graph diagram` subcommand
agentflow/dashboard.py             dispatch to graph_view, UI_SCRIPTS, ARTIFACT_ROUTE's `trace`, the info flags
agentflow/dashboard.html           the Graph tab's and the Trace tab's containers
agentflow/tests/test_graph_diagram.py, test_graph_walk.py, test_graph_view.py (new)
docs/agentflow-playbook.md         §10 cheat sheet and §18 "Diagrams"
ARCHITECTURES.md, CLAUDE.md        the module map lines
CHANGELOG.md, pyproject.toml, agentflow/pack.py    the version bump
docs/agentflow-knowledge-graph-proposal.md    "As built in K6" when built
```

## Code style

As the other pure graph modules (`graph_impact.py`, `context_pack.py`): frozen dataclasses, module-level constants, no
I/O in `graph_diagram.py`, a sort key on every list that is printed.

```python
MAX_NODES = 60
_UNSAFE = re.compile(r"[^A-Za-z0-9 _.,:/()@+=*-]+")


def clean(text: str, limit: int = 80) -> str:
    """`text` with every character a Mermaid label or the page could read as syntax made `_`, cut to `limit`."""
    out = re.sub(r"_+", "_", _UNSAFE.sub("_", text)).strip()
    return out if len(out) <= limit else out[: limit - 3] + "..."


def _edge(e: DEdge, ids: dict[str, str]) -> str:
    arrow = "-.->" if e.heuristic else "-->"
    label = f'|"{clean(e.label)}"|' if e.label else ""
    return f"  {ids[e.src]} {arrow}{label} {ids[e.dst]}"
```

## Testing strategy

- `test_graph_diagram.py` (pure): `clean` on every refused character, a heading with `"]` and `%%{init`, and a
  non-ASCII name; the cap order, the `and N more` node and the dropped edges; `N+` at the hard stop; node ids and edge
  order stable under a shuffled input; dashed for heuristic only; the layout's layers and orders; `mermaid` of a fixed
  `Diagram` equal to a literal string.
- `test_graph_walk.py` over the `python` fixture pack, built once: `module` of a file, a directory and a package with
  depth 1 and 2; `flow` from a route key, a symbol and a file, with dashed `references`; `trace` from an item and from a
  spec, with no `answer` node and the item's `depends_on` layer; each target form of §5, a missing target and an
  ambiguous one.
- **Success criterion 7:** the fixture workspace (`fixtures/workspace`: `app`, `lib`, `stray`) built with
  `graph build --all`; `graph diagram repos` run twice gives byte-identical text; its edges equal the linker's rows from
  `links.sqlite`, after the same gates, grouped by `(consumer, provider, grain, confidence)` with their counts; every
  heuristic group is `-.->`; `stray` is a node with no edge; a pair `workspace.calls` doesn't declare has no `http` edge;
  a `graph.share: none` repository's pairs are gone. `flow` from `app`'s call file ends in one `link` node for `lib`
  with the row's checked values and no node of `lib`'s store.
- The CLI: `graph diagram` refused with `AGENTFLOW_RUN` set and with `AGENTFLOW_GRAPH_SNAPSHOT` set; `NO_INDEX` with no
  store; `repos` refused with `workspace.graph` off; `--max-nodes 0` and `301` and `--depth 9` refused by argparse;
  `-C` from another directory.
- `test_graph_view.py`: each route and parameter check (an unknown view, a repeated parameter, an unknown parameter, a
  target of `../../etc/passwd` resolved as a lookup that finds nothing, a 513-character target), the legacy route on the
  default repository, `/api/repos/<id>/graph` on another, the info flags in each on/off combination, and the run trace
  for a finished indexed run, a live run and a run with no item in the index.
- `test_dashboard_js.py` covers `graph.js`: the tab hidden when `enabled` is false; `repos` absent from the picker
  when `repos` is false; labels set by `textContent` (a label holding `<img onerror>` renders as text); the Mermaid
  path above 60 nodes; a click on a file node requesting `view=module&target=<its key>`; a click on a `run` node
  requesting nothing.
- `test_graph_walk.py` takes its targets from the id forms `graph_runs.py` and `graph_backlog.py` really write
  (`item:<id>`, `run:<id>`, `pr:<n>`), so no test hard-codes a form the build doesn't make.
- Off means unchanged: the full suite, the golden `explain` files, `test_portability.py`, `validate` printing
  "0 warnings" and `ruff` all pass with no change to a fixture.

## Boundaries

- **Always:** read the live store and links only; resolve a target by lookup; clean every label; sort before printing;
  set dashboard text with `textContent`; keep `graph_diagram.py` free of I/O.
- **Ask first:** a config key for the cap or the depth; vendoring a JS library (the proposal's Boundaries); adding
  `graph diagram` to an allow list or a diagram to a PR body; reading a sibling's store; a new node or edge kind.
- **Never:** write a diagram to a file; draw an `answer` node or a node's title, summary, signature or text; parse a
  browser value into a path; run a build from the dashboard; run inside an agentflow run; change a golden `explain`
  file.

## Success criteria

1. `agentflow graph diagram repos|module|flow|trace` prints Mermaid text as §6 describes, capped at 60 nodes by default
   with an `and N more` node, and `--max-nodes` and `--depth` work within their bounds.
2. Proposal success criterion 7: `graph diagram repos` for the fixture workspace is byte-stable and shows exactly the
   linker's edges, grouped as decision 4 says, and a heuristic edge is dashed.
3. `flow` crosses into a sibling only as one terminal node built from `graph_impact.safe_row`'s values, and only with
   `workspace.graph` on and the pair through the share and `workspace.calls` gates.
4. `trace` walks item → spec → requirements and sections → plan → runs → PRs → touched files, and never draws an
   `answer` node.
5. The Graph tab shows only for a repository with `graph.enabled` on, offers `repos` only with `workspace.graph` on,
   draws an SVG of its own for up to 60 nodes, offers the Mermaid text with Copy for any size, and opens a node's view
   on click by its node id.
6. A run's page shows its trace from the live store, with the note for a run the index doesn't hold yet and the index's
   commit and date.
7. Every browser-named input is allow-listed or looked up; `test_dashboard_js.py` covers `graph.js`.
8. `graph diagram` refuses inside a run, and `agents.py` and the PR body are unchanged.
9. Off means unchanged: the full suite, the golden `explain` files, `ruff`, `validate` and `test_portability.py` pass.
10. The playbook (§10, §18), `ARCHITECTURES.md`, `CLAUDE.md`'s module map, the `CHANGELOG.md` entry and the version bump
    ship in the same change.

## Amendments

To the proposal (`docs/agentflow-knowledge-graph-proposal.md` §7, §9 and the rollout table); each is recorded in its
"As built in K6" list when built:
1. `trace` has no plan-task layer: requirement → spec section → plan doc → run → PR → files touched, because the index
   has no `task` node (decision 1).
2. `flow` crosses repositories through `links.sqlite`'s rows, drawn as one terminal node in the sibling, not through a
   `satisfies` edge, which was never built (decision 3).
3. `flow` takes a route key, a symbol or a file; a CLI command is named by its handler symbol (decision 9).
4. The cap is an engine constant (60) with `--max-nodes` and `--depth`, not a config key (decision 5).
5. Diagrams reach people only in K6: no agent allow-list entry, no PR body diagram (decision 7). The proposal's note
   that Mermaid renders in a PR body stays true for a person pasting it.
6. The run page's trace reads the live store, not the run's pinned snapshot (decision 2).
7. `graph diagram` refuses inside a run, unlike the other read views, which a run's read-only roles may call.
8. `graph diagram` has no `--all`, though proposal §9 says `-C` and `--all` work as for the existing views: only
   `build` and `status` take `--all` today, and the `repos` view is the workspace view (decision 10).
9. The header's target (plan q1, answer A): `Diagram` carries the typed target and `build` takes it as a keyword, so
   `mermaid(d)` can write §6's header. `run_trace` passes none.

## Decisions

Asked before this spec (the run's `idea_questions` step), each answered with its recommended option:
1. **Trace's plan level:** what the index holds; no `task` kind (A).
2. **The run page's trace:** the live store only, with a note for a run not yet indexed (A).
3. **`flow` across repositories:** stop at the boundary with one terminal node per link row (A).
4. **`repos` detail:** one edge per (consumer, provider), labelled with its grains, plus a no-service-links note (A; revised by #139).
5. **Cap and depth:** engine constants and CLI flags, no config key (A).
6. **When the tab shows:** only with `graph.enabled`; `repos` only with `workspace.graph` (A).
7. **Agents and PRs:** neither in K6 (A).
8. **What the tab does:** picker, looked-up target, SVG or Mermaid with Copy, click-through by node id (A).
9. **`flow`'s targets:** route key, symbol or file; no `command` node (A).

Asked in the spec's grill step (`grill_open_questions`), each answered with its recommended option:
10. **`--all` on `graph diagram`:** none; only `-C` works, like `query`, `show` and `why`; the `repos` view is the
    workspace view (A).
11. **The run page's trace for a run with no backlog item:** draw from its indexed `run` node (run, its PRs, its files,
    any doc it `implements`), else the "not in the index" note; the tab stays (A).

## Open Questions

None.

**Resolved (2026-12-02, grill, each as recommended)**
- **Q1 — `--all`.** No `--all` on `graph diagram` (decision 10; §6 text, Amendment 8).
- **Q2 — The run page's trace when the run has no backlog item.** Draw from the run's indexed `run` node, else the
  note (decision 11; §8, a new bullet).

**Resolved (2026-12-02, human answer during build)**
- **Q3 — How the target reaches the Mermaid header.** `Diagram` gains a last field `target: str = ""` and `build` a
  keyword-only `target: str = ""`; `mermaid(d)` writes the header from `d.target` (cleaned, and only when non-empty;
  §1, §6). The run page's trace passes none.

**Resolved (2026-12-02, API review)**
- Checked every contract against the code it calls and found no new open question. §1's interfaces now use only
  `graph_store`'s existing reads (`neighbours` walks both ways and stops at depth 3, so a hop is one filtered call and
  incoming hops use `incoming`), and the trace follows K2's edge directions (spec, plan and run point to the item).
  §2 names the gated-links chain (`load`, `restricted(linked_ids())`, `http_gated(allowed_calls())`), which is one step
  stricter than `graph impact` (it reads the share gate now, not at the last relink), and treats
  `graph_impact.safe_row` as the predicate it is. §5 fixes the lookup order, the kinds each view takes and the `search`
  limit. §6 fixes the parser, the header lines and text errors under `--json`. §7 fixes `/api/info`'s new `graph` key,
  the query parameters, each status with the dashboard's `{"error"}` body, and the one diagram JSON shape, in which
  `edges` name diagram ids and only a clickable node carries its store id. §8 fixes the trace route's answer (the
  diagram plus `note`). The Commands example `flow agentflow/flow.py:cmd_graph` named no resolvable target and is now
  `flow cmd_graph`. The 409 for `graph.enabled` off on the dashboard routes extends decision 6 to the routes behind
  the hidden tab and changes no decision; no other decision is affected.

## Next step

When a human approves this spec (`Status: approved`), `writing-plans` writes
`docs/plans/YYYY-MM-DD-knowledge-graph-k6.md`. No path of the security overlay is touched.
