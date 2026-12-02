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
  and `flow`, a loaded `LinkSet`) and returns a `Subgraph` (nodes, edges, the root ids and the count of what the cap
  cut). It uses only `graph_store`'s existing reads (`node`, `nodes_at`, `files`, `search`, `neighbours`, `incoming`,
  `routes_at`, `calls_of`) and adds none to the schema.
- `graph_diagram.py` is pure (reads no file and no clock): a `Subgraph` in, a `Diagram` out (the capped nodes with
  their generated ids, labels, layer and order, the edges, the "and N more" count, the commit and the date), and two
  renderers of a `Diagram`: `mermaid(d) -> str` and `as_json(d) -> dict`.
- `flow.py` adds the `graph diagram` subcommand (§6).
- `graph_view.py` serves the dashboard's Graph routes (§7) and the run page's trace route (§8) over the same two
  modules.
- `dashboard_ui/graph.js` draws a `Diagram`'s JSON as SVG (§7).

```python
@dataclass(frozen=True)
class DNode:
    key: str            # the store's node id, or "link:<n>" for a sibling's terminal node, or "more"
    kind: str           # a NODE_KINDS value, "repo", "link" or "more"
    label: str          # already cleaned (§3)
    repo: str = ""      # the repository label it belongs to, for repos and link nodes
    layer: int = 0      # the walk's distance from a root, used by the layout
    group: str = ""     # the module subgraph it sits in (module view), or ""

@dataclass(frozen=True)
class DEdge:
    src: str            # DNode.key
    dst: str
    kind: str           # an EDGE_KINDS value, or "link" in repos and flow
    label: str          # "" or engine text such as "imports", "package x3"
    heuristic: bool     # drawn dashed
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
1, the message `graph impact` prints). It loads `links.sqlite` live and applies the gates `graph impact` applies
outside a run: the share gate (`graph.share: none` on either side drops the pair, read fail-closed as the linker reads
it) and `graph_links.http_gated(links, graph_workspace.allowed_calls())`. Each `RepoRow` is a node labelled with
`graph_impact.label(repo)`. The edges are the remaining rows grouped by `(consumer, provider, grain, confidence)`:
one edge per group, from the consumer to the provider, labelled `<grain> x<count>` (`package x3`, `http x1`), dashed
when the group's confidence is `heuristic`. A pair with exact and heuristic rows has two edges. A repository with no
rows is still a node. Nothing of a row but its two repositories, grain and confidence reaches this view.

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
on the walk is the `consumer_path` of a row in the gated links (the same gates as `repos`), the row is drawn as one
terminal node in the sibling: its label is the sibling's `graph_impact.label`, the row's `provider_path` and its `key`,
taken from `graph_impact.safe_row` (K3a amendment 5's checked values; a row `safe_row` refuses is left out). The edge
to it is labelled with the row's grain and dashed when the row is `heuristic`. The sibling's own store is never opened
and its `references` are never walked (decision 3). With `workspace.graph` off, the walk stops at the repository's edge
with no note.

**`trace`.** The target is a backlog item id (the `item` node `item:<id>`, K2 §1) or a spec doc's path (the `doc`
node that `specifies` an item; its item becomes the root). From the item, in this order of layers:
1. the spec docs that `specifies` it;
2. their `requirement` and `section` nodes (`contains`);
3. the plan docs that `implements` it;
4. the `run` nodes that `implements` the item, the spec or the plan;
5. each run's `pr` nodes (`contains`);
6. each run's touched files (`touches`).
There is no plan-task layer: the index has no `task` node (decision 1). Every edge of the trace is exact. `answer`
nodes are skipped though a run `contains` them. Items the root `depends_on` are drawn as one more layer of `item`
nodes in front of the root, with no walk past them.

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
it reaches with its layer. Nodes are kept in order of layer, then kind (in `NODE_KINDS` order), then key, until the cap.
When nodes are cut, one node `more` labelled `and N more` (N the count cut) is added, with no edge, and every edge to a
cut node is dropped. The `more` node doesn't count against the cap. The walk itself stops at 10 × the cap nodes, and
then N is shown as `and N+ more`.

### 5. Resolving a target

A target is a string from a person (CLI argument or browser field). It is looked up in this order and is never joined to
a path, opened or passed to git:
1. a node id, when it holds `:` (`item:<id>`, `run:<id>`, `pr:<n>`, or a code node's id, as `graph show` takes it):
   `graph_store.node`;
2. a route key (`http:` or `grpc:` first): the `route` node with that name;
3. an exact path in the `files` table (and, for `module`, a prefix with `/` that some file path starts with);
4. for `flow`, a qualified symbol name found exactly once by `graph_store.search(kind="symbol")`; for `trace`, an item
   id equal to an `item` node's name.

No match prints "no such target in the index: <target>" (the target through `printable`) and exits 1. More than one
match (a name defined twice) prints up to 20 candidate node ids, sorted, and exits 1; the dashboard shows them as a list
to pick from.

### 6. The command

```
agentflow graph diagram repos [--max-nodes N] [--json]
agentflow graph diagram module TARGET [--depth N] [--max-nodes N] [--json]
agentflow graph diagram flow TARGET [--depth N] [--max-nodes N] [--json]
agentflow graph diagram trace TARGET [--max-nodes N] [--json]
```

It prints the Mermaid text (or, with `--json`, `as_json`). `-C <path>` works as for every command. Like `query`,
`show` and `why`, it has no `--all`: the `repos` view is the workspace view (see Open Questions). Every line printed
goes through `printable`. Exit 0 with a diagram, 1 with an error line.

The Mermaid text, for the `repos` view of a three-repository workspace:

```
%% agentflow graph diagram repos
%% indexed: links built 2026-12-02 (app 1a2b3c4d, lib 5e6f7a8b)
flowchart LR
  n0["repo app"]
  n1["repo lib"]
  n2["repo stray"]
  n0 -->|"package x2"| n1
  n0 -.->|"http x1"| n1
```

- `flowchart LR` for `repos`, `module` and `flow`; `flowchart TD` for `trace`.
- Node ids are `n0`, `n1`, … in the kept order of §4; subgraph ids are `s0`, …; the `more` node is `more`.
- An exact edge is `-->`, a heuristic edge `-.->`; a label is quoted inside `|"…"|`.
- Edges are sorted by (source id number, target id number, label).
- No `click`, no `classDef` with a URL, no `%%{init}` directive, no HTML, no style line. The two `%%` comment lines are
  engine text and checked values only.

### 7. The dashboard's Graph tab

**When it shows (decision 6).** The repository's info answer (the one the page reads for its tabs) gains
`graph: {"enabled": bool, "repos": bool}`: `enabled` is the repository's `graph.enabled`, and `repos` is the user's
`workspace.graph`. The page adds a Graph tab after Lessons only when `enabled` is true, and offers the `repos` view in
the picker only when `repos` is also true. With both off, the page is unchanged.

**Routes** (in `graph_view.py`, reached through `dashboard.py`'s existing dispatch, so the token and the same-site
check apply):
- `GET /api/repos/<id>/graph?view=<v>&target=<t>&depth=<n>&max=<n>`, and the legacy `GET /api/graph`, which serves the
  default repository.
- `view` must be one of the four names; `depth` and `max` are integers in the CLI's ranges; `target` is at most 512
  characters and is only looked up (§5). Each parameter is sent at most once, an unknown one is refused, and a refused
  request is a 400 with a short engine message. A missing store is a 404 with `graph_report.NO_INDEX`'s text.
- The answer is `as_json(d)`: `{"view", "commit", "indexed_on", "nodes": [{"id", "key", "kind", "label", "layer",
  "order", "group"}], "edges": [{"src", "dst", "label", "dashed"}], "more", "mermaid"}`, or
  `{"candidates": [node ids]}` for an ambiguous target.
- The store is opened per request with `graph_store.open_read` and closed after it; no write path exists.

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
wherever the run's other routes are, run id checked as they check it). It reads the repository's **live** store only
(decision 2):
- If the store has the run's `run` node (`run:<run id>`), the trace is the full `trace` view of the item that run
  `implements` (or of its spec when it implements no item), with the run's own nodes marked (`"current": true`).
- Otherwise (a live run, or a finished run the store hasn't indexed yet), the trace of the run's item (its backlog id
  from its state) up to the spec and the plan, and the note "This run joins the index after it ends and the next
  `agentflow graph build`."
- If neither the run nor its item is in the store, the note "This run's item is not in the index (built <date>)." and no
  drawing.
- With `graph.enabled` off, the tab isn't shown.
The answer always carries the index's commit and date. The pinned snapshot is never read: it exists only while the run
is live and holds no node for the run itself.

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
bin/agentflow graph diagram flow agentflow/flow.py:cmd_graph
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

## Decisions

Asked before this spec (the run's `idea_questions` step), each answered with its recommended option:
1. **Trace's plan level:** what the index holds; no `task` kind (A).
2. **The run page's trace:** the live store only, with a note for a run not yet indexed (A).
3. **`flow` across repositories:** stop at the boundary with one terminal node per link row (A).
4. **`repos` detail:** one edge per (consumer, provider, grain, confidence), labelled `<grain> x<n>` (A).
5. **Cap and depth:** engine constants and CLI flags, no config key (A).
6. **When the tab shows:** only with `graph.enabled`; `repos` only with `workspace.graph` (A).
7. **Agents and PRs:** neither in K6 (A).
8. **What the tab does:** picker, looked-up target, SVG or Mermaid with Copy, click-through by node id (A).
9. **`flow`'s targets:** route key, symbol or file; no `command` node (A).

## Open Questions

1. **`--all`.** The idea step took "read-only with `-C`/`--all`" as settled from proposal §9 ("`-C` and `--all` work as
   for the existing views"), but the existing read views (`query`, `show`, `why`, `impact`) take no `--all`; only
   `build` and `status` do. Recommended: no `--all` on `graph diagram` (the `repos` view is the workspace view), as this
   spec says in §6. The other option is `module|flow|trace --all`, which draws the same target in each indexed
   repository in turn.
2. **The run page's trace when the run has no backlog item** (a run started from `--issue` or `--task` with no item).
   Recommended: draw from the run's `run` node when it is indexed (its spec and plan through `implements`), and
   otherwise show the "not in the index" note.

## Next step

When a human approves this spec (`Status: approved`), `writing-plans` writes
`docs/plans/YYYY-MM-DD-knowledge-graph-k6.md`. No path of the security overlay is touched.
