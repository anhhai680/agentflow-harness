# Knowledge graph K9v (the map, pickers and details panel) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Turn the dashboard's Graph tab and the run page's Trace tab into one interactive map. Pickers replace the
target box, a details panel opens on a click, and the map has a deterministic force layout, bundled edges, clusters,
cycles and SVG export. The server side is three new read-only routes and `view=neighbours` on `/api/graph`.

**Architecture:** The server stays pure where it can. `graph_diagram.build` gains degree, clusters, cycles and seeds;
`graph_walk` gains the `neighbours` walk; the new pure module `graph_choices.py` builds the pickers' lists and the
aggregate counts from open stores; `graph_view.py` checks parameters, opens stores and returns `(status, body)`. The
browser gets one new file, `dashboard_ui/graph_map.js`: pure helpers (layout, bundling, merge, filters) tested under
`node`, plus the SVG drawing. `graph.js` keeps the tab (pickers, URL, panel) and draws through it.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (engine), SQLite through `graph_store`, plain browser JS with no
library, pytest, and `node` for the JS tests.

**Spec:** `docs/agentflow-issue-118-proposal.md` (K9v slice of `docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`).
Read its §1–§7, Decisions 1–14 and Amendments 1–8 beside this plan. Use `frontend-ui-engineering` for Tasks 7–9 and
`security-and-hardening` for Task 4 (the sibling-store reads, Decision 9). The `security-auditor` agent reviews Task 4.

## Global Constraints

- Engine imports stay stdlib + `pyyaml>=6`. No third-party JS or Python dependency.
- No project strings in engine files (`test_portability.py`). The golden `agentflow/tests/fixtures/explain/*.txt` never change.
- No new config key, CLI command, node kind or edge kind. No route beyond: `view=neighbours` on `/api/graph`, `GET /api/graph/node`, `GET /api/graph/card`, `GET /api/graph/choices` (each also under `/api/repos/<id>/…`).
- `graph_diagram.build`'s default cap stays `MAX_NODES = 60`. Only `graph_view` passes `MAP_MAX_NODES = 150`, and only for `repos`, `module` and `neighbours`. The CLI `graph diagram` and MCP `graph_diagram` output stays byte-identical.
- The Mermaid text (`graph_diagram.mermaid`) does not change for any input.
- Refusal texts: K6's and K9b's stay word for word. The one changed text is `view must be one of repos, module, flow, trace, neighbours`.
- No refusal text echoes a browser value. Never open a path the browser names; a target is only ever a store lookup.
- Never send to the browser: a `repo:` or `link:` key, a node's `text`, a summary, doc prose, a model-written answer, a `pr` node, or a local path.
- Every label passes `graph_diagram.clean`. Every key passes `context_pack.SAFE_ID` or is `""`.
- `graph.js` and `graph_map.js` use no `innerHTML`, `outerHTML`, `insertAdjacentHTML`, `document.write`, `eval(` or `new Function`, and every `setAttribute(` call has a string literal as its first argument.
- The layout uses no random source and no clock: no `Math.random`, `Date` or `performance` anywhere in `graph_map.js`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Agents in a run never commit; each task ends with lint and the task's tests, and the runner commits.

## Review Focus

1. **Store ids hold `#`, `:` and `/`** (every id is `<repo_id>:<kind>:<path>#<name>`). An id put into `/api/graph?…target=`, `/api/graph/node?id=` or the page's `#/graph/…?target=` without encoding is cut at the `#`. Every query is built with `URLSearchParams` (Task 8 test `test_graph_queries_encode_hash_ids`).
2. **A fast run of picker changes.** An older answer must not draw over a newer one. Every load goes through one request counter, as `loadGraph` does today (Task 8 test `test_graph_late_answer_is_dropped`).
3. **An empty or brand-new repository** (index with a commit but no files, or a library with no entry point). `choices` answers `{"groups": [], …}` or the roots and "Start from code", never an error, and the map says "Nothing to draw." (Task 6 `test_choices_empty_store_is_no_error`, Task 8 `test_graph_empty_answer_says_nothing_to_draw`).
4. **A stale or edited URL** (a repository that left the workspace, a target from another repository, a made-up cluster). The value is dropped, not echoed, and not sent (Task 8 `test_graph_url_values_the_lists_lack_are_dropped`).
5. **Expand near the cap.** Repeated Expand on hubs reaches `MAX_NODES_LIMIT` (300). The merge is refused with a fixed line and the drawn map is unchanged (Task 7 `test_merge_refused_past_300`).

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/graph_diagram.py` (modify) | the cut, ids, layout, and now degree, clusters, cycles and seeds; `as_json`'s additive keys and flat `attrs` | `MAP_MAX_NODES`, `CLUSTERS`, `CLUSTER_DEPTH`, `PROPAGATION_ROUNDS`, `CLUSTERS_MAX`, `CYCLE_KINDS`, `SEED_BUCKETS`, `SEED_SPREAD`, `SEED_RING`, `REPO_ATTRS`, `LINK_ATTRS`; `build(sub, max_nodes=MAX_NODES, *, target="", cluster="dir")`; `as_json(d, attrs=None)` | `graph_view`, `flow` (CLI), `graph_mcp` (unchanged callers) |
| `agentflow/graph_walk.py` (modify) | the walks: `neighbours` added, `module` and `trace` fill `DNode.path`, `repos` sets `DEdge.count` | `neighbours(conn, root: Node, max_nodes: int) -> Subgraph`; `node_label(node: Node) -> str` | `graph_view`, `graph_choices`, `graph_diagram` (types) |
| `agentflow/graph_choices.py` (create, pure) | the pickers' lists and the aggregate counts, from open stores the caller passes; reads no file and no clock | `LISTS`, `ROWS_MAX`, `ROOTS_MAX`, `LOOKED_FOR`, `IGNORED_LANGS`, `Aggregate`, `EMPTY`, `aggregate(conn) -> Aggregate`, `choices(name, stores, links, members) -> dict` | `graph_view` |
| `agentflow/graph_view.py` (modify) | the four routes' parameter checks, store opening, repo and link `attrs`, and the time-bounded opening of sibling stores | `Params`, `diagram`, `node`, `card`, `choices`, `NODE_NAMES`, `CHOICE_NAMES`, `DEGREE_COUNT_MAX`, `AGGREGATE_S`, `STORE_READ_S` | `dashboard` |
| `agentflow/graph_workspace.py` (modify) | opens linked members' stores through its existing checks (`_refusals`, `_open`) | `open_linked(skip: str, deadline: float) -> list[tuple[Member, sqlite3.Connection \| None]]`; `member_of(root: Path) -> Member` | `graph_view` |
| `agentflow/graph_store.py` (modify) | three read helpers for the lists | `file_ids(conn)`, `route_counts(conn)`, `roots(conn, cap)` | `graph_choices` |
| `agentflow/graph_select.py` (modify) | the language names a `files.lang` value may hold | `LANGUAGES: frozenset[str]` | `graph_choices` |
| `agentflow/dashboard.py` (modify) | dispatches `/api/graph/node`, `/api/graph/card`, `/api/graph/choices` (both forms); lists `graph_map.js` | — | — |
| `agentflow/dashboard_ui/graph_map.js` (create) | the map: pure layout, bundling, merge and filters, plus the SVG drawing, interaction and saving | see Task 7 | `graph.js` |
| `agentflow/dashboard_ui/graph.js` (modify) | the tab: pickers, URL, panel, card text; the run page's Trace tab body | see Tasks 8 and 9 | `run.js` |
| `agentflow/dashboard_ui/run.js` (modify) | `parseRoute`/`viewHash` learn `#/graph/<view>?…` | `graphRoute(parts, search, repo)` | — |
| `agentflow/dashboard.html` (modify) | the map's styles (palette, hulls, chips, panel, pickers) | — | — |
| tests | `test_graph_diagram.py`, `test_graph_walk.py`, `test_graph_view.py`, `test_graph_choices.py` (new), `test_graph_map_js.py` (new), `test_dashboard_js.py` | — | — |

`graph_map.js`'s tests live in a new `test_graph_map_js.py` (same `conftest.js` harness), so Tasks 7 and 8 do not
edit one file at the same time. `run.js` changes only for the URL; the Trace tab draws through `graph.js`'s
`traceNode`, which Task 8 moves onto the map.

Test command prefix used below: `uv run --no-project --with pyyaml --with pytest pytest` … `--import-mode=prepend -q`.

---

### Task 1: The diagram gains degree, clusters, cycles, seeds and the additive JSON keys

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_diagram.py` (constants after line 20, `Diagram` at 25–37, `build` at 86–102, `as_json` at 146–176)
- Test: `agentflow/tests/test_graph_diagram.py`

**Interfaces:**
- Produces:
  - Constants: `MAP_MAX_NODES = 150`, `CLUSTERS = ("dir", "links")`, `CLUSTER_DEPTH = 2`, `PROPAGATION_ROUNDS = 10`, `CLUSTERS_MAX = 24`, `CYCLE_KINDS = ("imports", "calls")`, `SEED_BUCKETS = (17, 60, 150, 300)`, `SEED_SPREAD = 12`, `SEED_RING = 3`.
  - `REPO_ATTRS = ("id", "files", "routes", "language", "has_pack", "commit", "indexed_on", "links_package", "links_module", "links_proto", "links_http")` and `LINK_ATTRS = ("provider", "provider_path", "package_path", "key", "grain", "consumer_path", "line", "confidence", "rows")`. Integer keys are `files`, `routes`, `links_*`, `line` and `rows`; `has_pack` is boolean; the rest are strings.
  - `Diagram` gains five trailing fields with empty defaults: `degree: Mapping[str, int]`, `cluster: Mapping[str, str]`, `clusters: tuple[tuple[str, str, int], ...]`, `cycles: frozenset[tuple[str, str]]`, `seed: Mapping[str, tuple[int, int]]` (use `field(default_factory=dict)` for the mappings).
  - `build(sub: Subgraph, max_nodes: int = MAX_NODES, *, target: str = "", cluster: str = "dir") -> Diagram`. A `cluster` not in `CLUSTERS` raises `ValueError("cluster must be one of dir, links")`.
  - `as_json(d: Diagram, attrs: Mapping[str, Mapping[str, object]] | None = None) -> dict`. `attrs` is keyed by `DNode.key`.

- [x] **Step 1: Write the failing tests** in `test_graph_diagram.py` (reuse its `node`, `edge` and `sub` helpers; give `node` a `path` keyword that sets `DNode.path`, and `edge` a `count` keyword):

```python
def test_degree_is_the_summed_count():
    d = build(sub([node("a"), node("b"), node("c")], [edge("a", "b", count=3), edge("b", "c")]))
    assert dict(d.degree) == {"a": 3, "b": 4, "c": 1}
    assert as_json(d)["nodes"][0]["degree"] == 3

def test_dir_clusters_cut_at_two_segments_and_drop_singletons():
    nodes = [node("a", path="x/y/z/a.py"), node("b", path="x/y/b.py"), node("c", path="q/c.py"), node("r", kind="repo")]
    d = build(sub(nodes, view="module"))
    assert d.clusters == (("c0", "x/y", 0),)
    assert d.cluster == {"a": "c0", "b": "c0"}            # c alone in q: not listed; r has no path: no cluster

def test_links_clusters_are_stable_under_reorder():
    nodes = [node(k) for k in "abcdef"]
    edges = [edge("a", "b"), edge("b", "c"), edge("c", "a"), edge("d", "e"), edge("e", "f"), edge("f", "d")]
    one = build(sub(nodes, edges, view="module"), cluster="links")
    two = build(sub(list(reversed(nodes)), list(reversed(edges)), view="module"), cluster="links")
    assert one.clusters == two.clusters and one.cluster == two.cluster and len(one.clusters) == 2

def test_cycles_mark_imports_not_references():
    nodes = [node(k) for k in "abcxyz"]
    edges = [edge("a", "b"), edge("b", "c"), edge("c", "a"),
             edge("x", "y", kind="references"), edge("y", "z", kind="references"), edge("z", "x", kind="references")]
    d = build(sub(nodes, edges, view="module"))
    assert d.cycles == {("a", "b"), ("b", "c"), ("c", "a")}
    marked = {(e["src"], e["dst"]) for e in as_json(d)["edges"] if e["cycle"]}
    assert len(marked) == 3

def test_seed_is_stable_and_unmoved_by_an_unrelated_node():
    nodes = [node("a", path="p/a.py"), node("b", path="p/b.py")]
    first = build(sub(nodes, view="module")).seed
    again = build(sub(nodes + [node("r", kind="repo")], view="module")).seed  # no path: joins no cluster
    assert first == build(sub(nodes, view="module")).seed
    assert first["a"] == again["a"] and all(isinstance(v, int) for xy in first.values() for v in xy)

def test_unknown_cluster_raises():
    with pytest.raises(ValueError):
        build(sub([node("a")]), cluster="x")

def test_as_json_additive_keys_on_every_view():
    for view in VIEWS:
        body = as_json(build(sub([node("a"), node("b")], [edge("a", "b")], view=view)))
        assert body["clusters"] == [] or all(set(c) == {"id", "label", "more"} for c in body["clusters"])
        assert body["tests"] == [] and body["tests_total"] == 0
        assert {"degree", "cluster", "seed", "attrs"} <= set(body["nodes"][0])
        assert body["edges"][0] | {} == {"src": "n0", "dst": "n1", "label": "", "dashed": False,
                                         "kind": "imports", "count": 1, "cycle": False, "proposed": False}

def test_as_json_attrs_are_flat_and_fixed_per_kind():
    repo = node("repo:r1", kind="repo")
    d = build(sub([repo, node("link:p:a.py:k", kind="link")], view="repos"))
    body = as_json(d, {"repo:r1": {"id": "r1", "files": 3, "language": "<b>" + "x" * 200, "evil": {"a": 1}}})
    attrs = {n["kind"]: n["attrs"] for n in body["nodes"]}
    assert list(attrs["repo"]) == list(REPO_ATTRS) and attrs["repo"]["files"] == 3 and attrs["repo"]["routes"] == 0
    assert attrs["repo"]["has_pack"] is False and len(attrs["repo"]["language"]) <= 80 and "<" not in attrs["repo"]["language"]
    assert list(attrs["link"]) == list(LINK_ATTRS)
    assert as_json(build(sub([node("a")])))["nodes"][0]["attrs"] == {}

def test_k6_keys_and_mermaid_unchanged_by_the_new_fields():
    # literal_diagram's existing snapshot: every K6/K9b key keeps its value; mermaid is byte-equal
    d = literal_diagram("pkg/a.py", (Indexed("", "1a2b3c4d", "2026-12-05"),))
    old = {"view", "direction", "indexed", "nodes", "groups", "edges", "more", "more_plus", "mermaid"}
    body = as_json(d)
    assert old <= set(body) and mermaid(d) == body["mermaid"]
    # paste the pre-change as_json(d) output for these keys as a literal and compare key by key
```

  The last test's literal is the `as_json` output of `literal_diagram` taken **before** editing (run it once on the
  unchanged module and paste it), restricted to K6's and K9b's keys.

- [x] **Step 2: Run the tests to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py --import-mode=prepend -q`
Expected: FAIL (`build() got an unexpected keyword argument 'cluster'`, missing names).

- [x] **Step 3: Implement in `graph_diagram.py`**

  - `degree`: over the kept edges, `degree[src] += count`, `degree[dst] += count`; a kept node no edge touches is 0.
  - `dir` clusters: a node's directory is `path.rpartition("/")[0]` cut to its first `CLUSTER_DEPTH` segments, and
    `"."` for a file at the root. A node with `path == ""` has none. `links` clusters: label propagation as spec §1
    says (each node's label starts as its kept index; `PROPAGATION_ROUNDS` rounds in kept order, updating in place;
    the label most neighbours hold over kept edges taken as undirected, ties to the smallest; a node with no
    neighbour keeps its own). Then, for both modes, list groups of 2 or more, numbered `c0…` by size (descending),
    then by label, at most `CLUSTERS_MAX`. A cluster's label is `clean(directory)` for `dir`, and `clean` of the
    label of its highest-degree node (ties to kept order) for `links`. `more` is 0.
  - `cycles`: iterative Tarjan (an explicit stack; no recursion) over kept edges whose kind is in `CYCLE_KINDS`. Keep
    an edge when both ends are in one component of size 2 or more.
  - `seed`: `bucket` is the first of `SEED_BUCKETS` that is at least `len(kept)`, else the last one.
    `spread = SEED_SPREAD * sqrt(bucket)`. With `k` listed clusters, cluster `i`'s centre is
    `(SEED_RING * spread * cos(2πi/k), SEED_RING * spread * sin(2πi/k))`; a node in no cluster is centred on
    `(0, 0)`. Take `h = hashlib.sha256(key.encode("utf-8", "surrogatepass")).digest()`. Then
    `angle = 2π * int.from_bytes(h[0:4], "big") / 2**32` and
    `radius = spread * sqrt(int.from_bytes(h[4:8], "big") / 2**32)`, and the seed is
    `(round(cx + radius*cos(angle)), round(cy + radius*sin(angle)))`.
  - `as_json`: per node add `"degree"`, `"cluster"` (`""` when none), `"seed": [x, y]` and `"attrs"`. `attrs` is `{}`
    unless the node's kind is `repo` or `link`. For those two kinds, emit exactly the keys of `REPO_ATTRS` or
    `LINK_ATTRS` in that order. Take each value from `attrs.get(key)` when its type matches the key's type
    (`type(v) is int`, `type(v) is bool`, or `str` passed through `clean(v, 80)`). Otherwise use the default (`0`,
    `False`, `""`). Per edge add `"kind"`, `"count"`, `"cycle"` (kind in `CYCLE_KINDS` and `(src, dst)` in
    `cycles`) and `"proposed"`, and set `"dashed"` to `heuristic or proposed`. At the top level add `"clusters"`
    (`[{"id", "label", "more"}]` in id order), `"tests"` (`list(sub.tests)`) and `"tests_total"`. To fill these,
    `Diagram` also carries `tests: tuple[str, ...] = ()` and `tests_total: int = 0`, which `build` copies from the
    `Subgraph`.
  - `mermaid` is not touched.

- [x] **Step 4: Run the tests to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
Expected: PASS (MCP's diagram outputs unchanged).

- [x] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 2: The walks: `neighbours`, paths in `module` and `trace`, counts in `repos`

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_walk.py` (`module` at 251–280, `_Trace.add` at 912–920, `repos` at 986–1008; new `node_label` near `_flow_label` at 283; new `neighbours` after `trace`)
- Test: `agentflow/tests/test_graph_walk.py`

**Interfaces:**
- Produces:
  - `node_label(node: Node) -> str`: `_flow_label(node)` for `route` and `symbol`, else `_label(node)`. It is the label rule of `neighbours`, `/api/graph/node` and the choices rows.
  - `neighbours(conn: sqlite3.Connection, root: Node, max_nodes: int) -> Subgraph` with `view="neighbours"`.
  - `module` and `trace` DNodes carry `path=node.path`, or `""` when the path starts with `graph_store.RUN_SOURCE`.
  - `repos` edges carry `count=<group count>` (label unchanged: `<grain> x<count>`).

- [x] **Step 1: Write the failing tests** in `test_graph_walk.py` (build stores the way the file's existing helpers do):

```python
def test_neighbours_is_one_hop_each_way_without_answers_or_prs(store):
    # root file f; f imports g; h imports f; an `answer` node (trust model) and a `pr` node each link to f
    sub = graph_walk.neighbours(conn, graph_store.node(conn, F), 150)
    assert sub.view == "neighbours"
    assert {n.key for n in sub.nodes} == {F, G, H}
    root = next(n for n in sub.nodes if n.key == F)
    assert root.current and root.layer == 0 and all(n.layer == 1 for n in sub.nodes if n.key != F)
    assert all(n.path for n in sub.nodes)
    assert {(e.src, e.dst, e.kind) for e in sub.edges} == {(F, G, "imports"), (H, F, "imports")}

def test_neighbours_counts_origins_and_stops_at_the_hard_stop(store):
    # two `references` rows f->s with different origins give one DEdge with count 2; a hub with 30 neighbours and
    # max_nodes=2 stops at HARD_STOP * 2 = 20 nodes with stopped=True

def test_neighbours_labels_follow_node_label(store):
    # a route neighbour is labelled "route GET /a", a symbol "symbol S", a file "file pkg/a.py"

def test_module_and_trace_fill_path(graph_repo_with_runs):
    # every module DNode has path == its store node's path; a trace's run node (path "/runs/<id>") has path ""

def test_repos_edges_carry_the_group_count(workspace):
    # the group of 3 package rows lib->app gives DEdge(label="package x3", count=3)
```

- [x] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q`
Expected: FAIL (`module 'agentflow.graph_walk' has no attribute 'neighbours'`).

- [x] **Step 3: Implement**

  - `neighbours`: the root is `DNode(root.id, root.kind, node_label(root), 0, current=True, path=…, line=root.line)`.
    Then, in the row order `graph_store.neighbours(conn, root.id, 1)` returns, add the far end at layer 1. Skip a far
    node whose `trust == "model"` or whose kind is `answer` or `pr`. Stop adding nodes at `HARD_STOP * max_nodes`
    and set `stopped=True`. For each kept row, one `DEdge(src, dst, kind, kind, confidence == "heuristic",
    count=n)`, where `n` counts the rows with the same `(src, dst, kind, heuristic)`. Use `indexed=(_indexed(conn,
    ""),)`.
  - `graph_walk.VIEWS` does **not** gain `neighbours`.

- [x] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_diagram.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 3: `GET /api/graph`: `neighbours`, `cluster`, the 150 default and link `attrs`

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/graph_view.py` (`NAMES` at 33, `_params` at 54–100, `diagram` at 145–182)
- Test: `agentflow/tests/test_graph_view.py`

**Interfaces:**
- Consumes: `graph_diagram.build(..., cluster=)`, `as_json(d, attrs)`, `MAP_MAX_NODES`, `CLICKABLE`; `graph_walk.neighbours`.
- Produces:
  - `NAMES = ("view", "target", "max", "depth", "direction", "cluster")`; `MAP_VIEWS = ("repos", "module", "neighbours")`.
  - `@dataclass(frozen=True) class Params: view: str; target: str; depth: int; max_nodes: int; direction: str; cluster: str`, and `_params(query) -> Params | str`.
  - `UNKNOWN_NODE = "unknown node"`, `NO_NODE = "no such node in the index"`.
  - `_lookup(conn, text: str) -> Node | tuple[int, str]`: `(400, UNKNOWN_NODE)` for text starting `repo:` or `link:`, `(404, NO_NODE)` when `graph_store.node` finds nothing, `(400, UNKNOWN_NODE)` when the kind is not in `CLICKABLE` or the trust is `model`, else the `Node`. Task 5 reuses it.
  - `_link_attrs(links: LinkSet | None, here: str, keys: Iterable[str]) -> dict[str, dict]`.

- [x] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("query, message", [
    ({"view": "x"}, "view must be one of repos, module, flow, trace, neighbours"),
    ({"view": "neighbours"}, "send exactly one target"),
    ({"view": "neighbours", "target": ["a", "b"]}, "send exactly one target"),
    ({"view": "neighbours", "target": "x" * 513}, "target must be 1 to 512 characters"),
    ({"view": "neighbours", "target": "a", "depth": "1"}, "unknown parameter depth"),
    ({"view": "neighbours", "target": "a", "direction": "in"}, "unknown parameter direction"),
    ({"view": "flow", "target": "a", "cluster": "dir"}, "the flow view takes no cluster"),
    ({"view": "trace", "target": "a", "cluster": "dir"}, "the trace view takes no cluster"),
    ({"view": "module", "target": "a", "cluster": "x"}, "cluster must be one of dir, links"),
    ({"view": "module", "target": "a", "cluster": ""}, "cluster must be one of dir, links"),
    ({"view": "module", "target": "a", "cluster": ["dir", "dir"]}, "cluster must be one of dir, links"),
    ({"view": "flow", "target": "a", "why": "1"}, "unknown parameter why"),
])
def test_k9v_param_checks(graph_repo_with_runs, query, message): ...  # as test_graph_route_param_checks, graph on and off

def test_neighbours_refusals_never_echo(graph_repo_with_runs):
    # "repo:abc" and "link:p:x:k" -> (400, {"error": "unknown node"}); a `section` node id -> 400 unknown node;
    # "nope:file:x#" -> (404, {"error": "no such node in the index"}); no answer text holds the sent value

def test_neighbours_answers_hop_one(graph_repo_with_runs):
    # target = the store id of pkg/a.py: 200, view "neighbours", the root current, no node of kind answer or pr

def test_default_caps(graph_repo_with_runs, monkeypatch):
    # spy on graph_diagram.build: max_nodes is 150 for module and neighbours (and repos in the workspace test),
    # 60 for flow and trace; `max=7` is passed through for each

def test_as_json_tests_keys_on_every_answer(graph_repo_with_runs):
    # module and trace answers: tests == [] and tests_total == 0; a flow answer carries Subgraph.tests

def test_link_attrs_are_the_first_rows_checked_values(workspace, monkeypatch):
    # set_up_http(workspace, "declared"); flow from app/client.py: the link node's attrs keys == LINK_ATTRS,
    # provider == lib's label (never workspace.lib_id), rows >= 1, line is an int; str(workspace.lib) not in the body
```

  The existing `test_graph_route_param_checks` row `({"view": "x"}, "view must be one of repos, module, flow, trace")`
  changes to the new text. No other existing assertion changes.

- [x] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Implement**

  - `_params` keeps K6's check order (spec §2 "The refusals"). The view list is `graph_walk.VIEWS + ("neighbours",)`.
    `neighbours` takes a target, no depth and no direction. `cluster` on `flow`/`trace` gives
    `the <view> view takes no cluster`, checked right after the `target`-on-`repos` check. The `cluster` value check
    comes after `direction`'s. `max` defaults to `MAP_MAX_NODES` for `MAP_VIEWS`, else `MAX_NODES`. `cluster`
    defaults to `"dir"`.
  - `diagram`: for `neighbours`, after the store opens and has a commit, call `_lookup`. A tuple is the answer;
    otherwise call `graph_walk.neighbours(conn, node, max_nodes)`. Then
    `build(sub, max_nodes, target=target, cluster=cluster)`. `flow` and `trace` always build with `"dir"`.
  - Link attrs: on `flow`, call `as_json(d, _link_attrs(links, here, keys of link DNodes))`. `_link_attrs` keeps the
    rows `r` with `r.consumer == here`, `r.provider != here`, `r.provider in links.repos` and
    `graph_impact.safe_row(r, links.repos)`. It groups them by `f"link:{r.provider}:{r.provider_path}:{r.key}"`
    (build the string from the row; never parse a key) and sorts each group by
    `(consumer_path, line, key, provider_path, grain)`. From the first row it builds
    `{"provider": graph_impact.label(links.repos[r.provider]), "provider_path", "package_path", "key", "grain",
    "consumer_path", "line", "confidence", "rows": len(group)}`.
  - The `repos` view's repo `attrs` are Task 4's. Until then, `repos` passes `attrs=None`.

- [x] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 4: Aggregate counts of sibling stores and the `repo` node's `attrs` (security-sensitive)

**Depends on:** Task 3

Plan and review this task with `security-and-hardening`; the `security-auditor` agent reviews it. A sibling's store
is hostile input (Decision 9): open it only through `graph_workspace`'s checks, read only aggregates, and bound the
time.

**Files:**
- Create: `agentflow/graph_choices.py` (this task adds the aggregate part only)
- Modify: `agentflow/graph_workspace.py` (new `open_linked`, `member_of` after `linked_ids` at 283)
- Modify: `agentflow/graph_select.py` (new `LANGUAGES` after `_LANGUAGES` at 26–33)
- Modify: `agentflow/graph_view.py` (repo attrs in `diagram`'s `repos` branch; new `_aggregates`)
- Test: `agentflow/tests/test_graph_choices.py` (new), `agentflow/tests/test_graph_view.py`

**Interfaces:**
- Produces:
  - `graph_select.LANGUAGES: frozenset[str] = frozenset(_LANGUAGES.values()) | {"manifest", "openapi"}`.
  - `graph_choices.IGNORED_LANGS = ("markdown", "manifest")`.
  - `@dataclass(frozen=True) class Aggregate: files: int; routes: int; language: str; langs: tuple[tuple[str, int], ...]; commit: str; indexed_on: str`. `langs` lists the source languages (in `LANGUAGES`, not in `IGNORED_LANGS`) by count, descending, then by name. `language` is `langs[0][0]` or `""`. `commit` is 8 hex or `""`. `indexed_on` comes from `graph_impact.indexed_on`.
  - `graph_choices.EMPTY = Aggregate(0, 0, "", (), "", "date unknown")`.
  - `graph_choices.aggregate(conn: sqlite3.Connection) -> Aggregate`: three queries only, each bounded: `SELECT lang, COUNT(*) FROM files WHERE state IN (<HAS_NODES>) GROUP BY lang ORDER BY 2 DESC, 1 LIMIT 64`, `SELECT COUNT(*) FROM nodes WHERE kind = 'route' AND trust != 'model'`, and `meta`'s `commit` and `built_at`. A value of the wrong type is skipped, and a `lang` not in `LANGUAGES` is dropped. Any `sqlite3.Error`, `graph_store.Unusable`, `ValueError`, `TypeError`, `OverflowError` or `MemoryError` returns `EMPTY`. It never raises.
  - `graph_workspace.member_of(root: Path) -> Member`: this checkout as a `Member` (`member_id`, `_label`, `has_pack=True`, `graph_enabled` and `share` from `_pack_data`, `indexed=True`, `linked` as `linked_ids()` says).
  - `graph_workspace.open_linked(skip: str, deadline: float) -> list[tuple[Member, sqlite3.Connection | None]]`: every linked member except `skip`, in member order. Its connection is `None` when `_refusals` names it, when `_open(entry, notes, deadline)` returns None, or once the deadline has passed (`BuildError(TIMED_OUT)` from `_open` gives None for that member and every later one). Never raises. The caller closes each connection.
  - `graph_view.AGGREGATE_S = 2.0` (the whole request), `graph_view.STORE_READ_S = 0.25` (per store).
  - `graph_view._aggregates(repo: Path, cfg: Config) -> tuple[list[Member], dict[str, Aggregate]]`: the repos list's members (Task 6 reuses it) and their aggregates. The serving repository is always a member: `member_of(checkout)`, read from its own live store with `graph_store.open_read`. The linked siblings come from `open_linked(own_id, time.monotonic() + AGGREGATE_S)`. Before `aggregate`, each connection gets `conn.set_progress_handler(stop, 1000)`, where `stop` returns 1 once `min(deadline, start + STORE_READ_S)` has passed. Every connection is closed in a `finally`.
  - `graph_view._repo_attrs(links, members, aggs) -> dict[str, dict]` keyed `repo:<id>`. Values: `id` (member id), `has_pack`, `files`, `routes`, `language`, `commit`, `indexed_on` from the aggregate (or `EMPTY`), and `links_<grain>` for each of `graph_links.GRAINS`: the rows passing `safe_row` with `consumer != provider` where the member is the consumer or the provider.

- [ ] **Step 1: Write the failing tests**

  In `test_graph_choices.py` (stores built with `graph_store.begin`/`put_file`/`replace_graph`/`set_meta`/`publish`,
  as `test_graph_card.make` does):

```python
def test_aggregate_reads_counts_language_commit_and_date(tmp_path):
    # 3 python files, 1 markdown, 1 manifest, 2 route nodes, 1 model-trust route
    agg = graph_choices.aggregate(conn)
    assert (agg.files, agg.routes, agg.language) == (5, 2, "python")
    assert agg.langs == (("python", 3),) and agg.commit == COMMIT[:8] and agg.indexed_on == "2023-11-14"

def test_aggregate_drops_hostile_languages(tmp_path):
    # files.lang values "<script>", "x" * 10_000, "python\n" and an integer stored in a TEXT column via raw SQL
    assert graph_choices.aggregate(conn).language == ""

def test_aggregate_reads_only_three_tables(tmp_path):
    seen = set()
    conn.set_authorizer(lambda action, a, b, db, trig: seen.add(a) or sqlite3.SQLITE_OK if action == sqlite3.SQLITE_READ else sqlite3.SQLITE_OK)
    graph_choices.aggregate(conn)
    assert seen <= {"files", "nodes", "meta"}

def test_aggregate_of_a_broken_store_is_empty(tmp_path):
    # a connection whose progress handler always interrupts -> EMPTY; a store with the `files` table dropped -> EMPTY
```

  In `test_graph_view.py` (the `workspace` fixture of `test_graph_workspace`):

```python
def test_repo_attrs_are_flat_and_use_the_member_id(workspace, monkeypatch):
    # relink; GET repos: every repo node's attrs keys == REPO_ATTRS; attrs["id"] is the member id (never "repo:…");
    # every value is an int, a bool or a str of at most 80 characters; lib's files/routes match its store

def test_a_share_none_sibling_is_never_opened(workspace, monkeypatch):
    # set stray's graph.share to none; spy on graph_store.open_read: no call names stray's store path;
    # stray is not a repo node (it is not linked)

def test_a_corrupt_or_slow_sibling_gives_zeros(workspace, monkeypatch):
    # overwrite lib's store with b"not sqlite" * 100 -> 200, lib's attrs files 0, language "", commit "";
    # then monkeypatch graph_view.AGGREGATE_S = 0 -> 200 and every sibling's counts are 0
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: FAIL (no module `graph_choices`).

- [ ] **Step 3: Implement** as the Interfaces block says. The `repos` branch of `diagram` calls `_aggregates` only
  after `_links` gives links (no store is opened on a 409). Then it passes
  `as_json(build(...), _repo_attrs(links, members, aggs))`. `open_linked` reuses `_members()` once per call, so the
  user file and each sibling's pack are read once. No SQL other than the three in `aggregate` runs on a sibling
  connection.

- [ ] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py agentflow/tests/test_graph_view.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 5: `GET /api/graph/node` and `GET /api/graph/card`

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/graph_view.py` (new `node`, `card`)
- Modify: `agentflow/dashboard.py` (dispatch after `/api/graph` at 1076–1079; the module docstring's route list at 10–11)
- Test: `agentflow/tests/test_graph_view.py`

**Interfaces:**
- Consumes: `_lookup`, `UNKNOWN_NODE`, `NO_NODE` (Task 3); `graph_walk.node_label` (Task 2).
- Produces:
  - `NODE_NAMES = ("id",)`, `DEGREE_COUNT_MAX = 10_000`, `NOT_SET_UP = "not set up here"`.
  - `node(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]`.
  - `card(repo: Path, cfg: Config | None, query: dict[str, list[str]]) -> tuple[int, dict]`.
  - Routes `/api/graph/node` and `/api/graph/card`. Both forms come from the existing `REPOS_ROUTE` rewrite, parsed with `parse_qs(urlsplit(self.path).query, keep_blank_values=True)` as `/api/graph` is.

- [ ] **Step 1: Write the failing tests**

```python
def test_node_route_refusals_in_order(graph_repo_with_runs):
    r = graph_repo_with_runs
    assert node(r, {"x": ["1"], "id": ["a"]}) == (400, {"error": "unknown parameter x"})
    assert node(r, {}) == (400, {"error": "send exactly one id"})
    assert node(r, {"id": ["a", "b"]}) == (400, {"error": "send exactly one id"})
    assert node(r, {"id": ["x" * 513]}) == (400, {"error": "id must be 1 to 512 characters"})
    assert graph_view.node(r.path, graph_off(r.cfg), {"id": ["a"]}) == (409, {"error": "graph.enabled is off"})
    assert node(r, {"id": ["repo:x"]}) == (400, {"error": "unknown node"})
    assert node(r, {"id": [SECTION_ID]}) == (400, {"error": "unknown node"})
    assert node(r, {"id": ["nope:file:x#"]}) == (404, {"error": "no such node in the index"})

def test_node_route_body_for_a_route_and_a_symbol(store):
    # route http:POST:/orders at orders/api.py:40 handled_by a symbol, 3 incoming calls (one heuristic)
    status, body = ...
    assert status == 200 and set(body) == {"id", "kind", "label", "path", "line", "key", "signature", "repo",
                                           "indexed", "degree", "confidence", "route"}
    assert body["route"] == {"method": "POST", "template": "/orders"} and body["key"] == "http:POST:/orders"
    assert body["degree"] == {"in": {"calls": 3}, "out": {"handled_by": 1}} and body["confidence"] == {"exact": 3, "heuristic": 1}
    assert body["repo"] == "" and body["indexed"]["repo"] == "" and body["signature"] == ""
    # the symbol: signature == clean(sig, 80), route is None, key == ""

def test_node_route_sends_no_text_and_opens_no_sibling(graph_repo_with_runs, monkeypatch):
    # a node whose text holds MARKER: MARKER not in json.dumps(body); spy on graph_store.open_read: one call, own store

def test_node_degree_is_capped(store):
    # 10_001 incoming `references` rows -> degree["in"]["references"] == 10_000

def test_card_route(graph_repo_with_runs):
    # 200 and body == graph_report.card_json(graph_card.card(conn, "")); any parameter -> 400 unknown parameter <name>;
    # graph off -> 409 OFF; cfg None -> 409 "not set up here"; no index -> 404 NO_INDEX

def test_node_and_card_routes_over_http(served):
    # /api/graph/node?id=<encoded id> -> 200; /api/repos/<id>/graph/card -> 200; /api/repos/nope/graph/card -> 404
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement**

  - `node`: check in the spec §3 table's order. The id length limit is `TARGET_MAX` (512). After `_lookup`, build:
    - `label`: `graph_walk.node_label(n)`.
    - `path`: `n.path` when it does not start with `"/"` and `clean(n.path, graph_card.PATH_MAX) == n.path`, else `""`.
    - `line`: `n.line` if it is a positive int, else 0.
    - `key`: `n.name` when the kind is `route` or `package` and `SAFE_ID.fullmatch(n.name)`, else `""`. These are
      the two kinds whose stored name is a key.
    - `signature`: `clean(n.signature, 80)` for a symbol, else `""`.
    - `repo`: `""`.
    - `indexed`: built from `graph_walk._indexed(conn, "")`.
    - `degree` and `confidence`: two grouped queries,
      `SELECT kind, confidence, COUNT(*) FROM edges WHERE dst = ? GROUP BY kind, confidence` and the same with
      `src = ?`. Count only kinds in `EDGE_KINDS`, cap each sum at `DEGREE_COUNT_MAX`, and leave out a kind whose
      count is 0. Count a confidence as `exact` or `heuristic`; any other confidence value is not counted.
    - `route`: from `graph_http.split_key(n.name, graph_http.HTTP)` when the kind is `route`, else `None`.
  - `card`: any parameter gives `unknown parameter <first sorted>`. Then `cfg is None` gives 409 `NOT_SET_UP`. Graph
    off gives 409 `OFF`. Then open the store and check its commit, giving 404 `NO_INDEX`. Then answer
    `card_json(card(conn, ""))`. `UNREADABLE` exceptions give 404 `NO_INDEX`, as in `diagram`.
  - Dispatch: two `elif` branches beside `/api/graph`, each `self._json(*graph_view.<fn>(self._ctx.repo, self._ctx.cfg, query))`.

- [ ] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 6: `GET /api/graph/choices` and the four lists

**Depends on:** Task 4, Task 5

**Files:**
- Modify: `agentflow/graph_choices.py` (lists and `choices`)
- Modify: `agentflow/graph_store.py` (three helpers after `distinct_ends` at 635)
- Modify: `agentflow/graph_view.py` (new `choices`)
- Modify: `agentflow/dashboard.py` (dispatch beside Task 5's branches)
- Test: `agentflow/tests/test_graph_choices.py`, `agentflow/tests/test_graph_view.py`

**Interfaces:**
- Consumes: `Aggregate`, `aggregate`, `_aggregates`, `member_of` (Task 4); `graph_walk.node_label`; `graph_card.card`.
- Produces:
  - `graph_store.file_ids(conn) -> dict[str, tuple[str, str]]`: path to `(node id, kind)` for `file` and `doc` nodes whose trust is not `model`, first by id.
  - `graph_store.route_counts(conn) -> dict[str, int]`: path to the number of `route` nodes there, trust not `model`.
  - `graph_store.roots(conn, cap: int) -> list[Node]`: spec §5 "Roots (inferred)". Files (kind `file`) that are not the `src` of a `tests` edge and not the `dst` of an `imports`, `references` or `tests` edge, by path. Then symbols whose path is not the path of a test file (a `file` node that is the `src` of a `tests` edge) and that are not the `dst` of a `calls` or `references` edge, by path, then line. Trust is never `model`, and the result holds at most `cap` nodes. Typed rows only.
  - `graph_choices.LISTS = ("repos", "dirs", "entries", "targets")`, `ROWS_MAX = 200`, `ROOTS_MAX = 50`, `TARGETS_READ_MAX = 5000`.
  - `graph_choices.LOOKED_FOR: Mapping[str, str]`, exactly: `csharp` → `controllers, minimal APIs, MVC pages, Razor Pages`; `razor` → `Razor Pages`; `typescript`, `tsx`, `javascript` → `Express, Fastify, Koa and NestJS routes, Next.js, React Router, Angular and Vue screens`; `python` → `FastAPI and Flask routes`; `java` → `Spring routes`; `openapi` → `OpenAPI operations`; `proto` → `gRPC services`. `NO_READER = "no reader for these languages"`.
  - `graph_choices.choices(name: str, stores: Mapping[str, sqlite3.Connection], links: LinkSet | None, members: Sequence[Member], *, serving: str = "") -> dict`. For `repos`, `stores` maps member id to connection, or holds no entry for a member whose store failed. For the other lists it holds exactly `{serving: conn}`. `links` is part of C3's signature and is not read in K9v. `aggs` are computed inside from `stores` with `aggregate`, so the caller sets each sibling connection's progress handler first.
  - `graph_view.CHOICE_NAMES = ("list", "repo")`, `NO_REPO = "no such repository in the workspace"`, `NOT_SERVING = "repo must be the repository this route serves"`, and `choices(repo: Path, cfg: Config | None, query) -> tuple[int, dict]`.
  - Route `/api/graph/choices` (both forms).

- [ ] **Step 1: Write the failing tests** in `test_graph_choices.py` (pure, over hand-made stores):

```python
def test_rows_have_every_key():
    # every row of every list: {"id", "key", "label", "kind", "inferred", "counts", "indexed_on"} <= set(row),
    # counts == {"files", "routes", "tests"} keys; only repos rows add language, has_pack, cluster

def test_repos_list_groups_pack_then_git_only_and_cluster_is_empty():
    # members: app (pack), zed (pack), lib (git only, has_pack False); groups == ["pack", "git only"],
    # pack rows sorted by label then id; every row kind "repo", key "", cluster ""; a member without a store -> zeros, indexed_on ""

def test_dirs_list_is_a_flat_tree_without_the_root():
    # files a/b/x.py (2 routes), a/y.py, z.md: rows in order a/, a/b/, a/b/x.py, a/y.py, z.md
    # a/ counts files 2 routes 2; dir rows id end with "/", kind "dir", label last segment; file rows id is the store id

def test_entries_group_by_owner_with_tests():
    # the C# store of test_graph_card.test_owners_group_by_the_handlers_type_else_the_file: groups "Ctl", "api.py",
    # then "Roots (inferred)", then "Start from code"; Ctl rows keys http:GET:/a, http:GET:/b with counts.tests 1;
    # looked_for == ""

def test_entries_of_a_library_say_what_was_looked_for():
    # python files only, no route: groups == ["Roots (inferred)", "Start from code"];
    # looked_for == "No entry points found in lib (python). Looked for: FastAPI and Flask routes."

def test_roots_exclude_test_files_and_are_capped():
    # a test file t/test_a.py with a `tests` edge to a.py: neither t/test_a.py nor its symbols are roots;
    # 60 unreferenced files -> 50 root rows, inferred True

def test_targets_groups_and_first_group_wins():
    # S stores-target and calls-target: only in Entities; I binds-target: Interfaces; M calls-target: Methods;
    # a type with a contains child that is a handled_by target is not an interface; each group by in-degree desc

def test_rows_are_capped_at_200_with_more():
    # 260 files: dirs rows == 200 in total, more == 60

def test_hostile_labels_come_back_cleaned():
    # a symbol named "\x00<img src=x>" + "y" * 10_000: its label has no "<", no control character, len <= 80

def test_choices_empty_store_is_no_error():
    # a store with a commit and no rows: dirs -> {"list": "dirs", "groups": [], "more": 0, "looked_for": ""};
    # entries -> looked_for text, groups []
```

  In `test_graph_view.py`:

```python
@pytest.mark.parametrize("query, status, message", [
    ({"list": ["dirs"], "x": ["1"]}, 400, "unknown parameter x"),
    ({}, 400, "send exactly one list"),
    ({"list": ["entities"]}, 400, "list must be one of repos, dirs, entries, targets"),
    ({"list": ["repos"], "repo": ["a"]}, 400, "the repos list takes no repo"),
    ({"list": ["dirs"]}, 400, "send exactly one repo"),
    ({"list": ["dirs"], "repo": ["nope"]}, 404, "no such repository in the workspace"),
])
def test_choices_refusals(graph_repo_with_runs, query, status, message): ...

def test_choices_refuses_a_sibling_repo_and_opens_nothing(workspace, monkeypatch):
    # list=dirs&repo=<lib id> served by app -> (400, {"error": "repo must be the repository this route serves"});
    # spy on graph_store.open_read: no call at all

def test_choices_over_http_scoped(served):
    # /api/repos/<id>/graph/choices?list=dirs&repo=<id> -> 200 with list "dirs"; graph off -> 409 OFF
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement**

  - `graph_view.choices`: check in the spec §5 table's order. The repos list's ids are the ids of `_aggregates`'
    members, but that call opens stores. So for the `repo` checks, compute the ids without opening anything:
    `{own id} | graph_workspace.linked_ids()` when `graph_workspace.enabled()`, else `{own id}`. Then, for `repos`,
    call `_aggregates` and pass the connections. For the others, open only the serving store, check its commit
    (404 `NO_INDEX`) and pass `{own_id: conn}`. The serving repository's id is
    `graph_workspace.member_id(pack.checkout_root(repo))`.
  - **The serving repository is always a row of the `repos` list.** This keeps its own pickers working when its
    `graph.share` is `none`. Siblings are rows only when linked.
  - Rows: `label` always goes through `graph_diagram.clean`; `key` passes `SAFE_ID` or becomes `""`. The `entries`
    owners come from `graph_card.card(conn, "").entry_points`: one group per `Owner`, labelled `Owner.owner`, with
    each row's `counts.tests = min(row.tests, graph_walk.TESTS_MAX)`. That is the card's count of tests reaching the
    handler's file, which is `_tests`' file rule without listing pointers. `label` is
    `node_label(graph_store.node(conn, row.id))`, and `more` adds each owner's `more`. `looked_for` holds when the
    card has no entry point. Its languages are the serving store's `Aggregate.langs` names, at most 5, joined
    `", "`, or `no source files` when there are none. Its readers are `LOOKED_FOR` values in that language order,
    de-duplicated and joined `", "`, else `NO_READER`. The label comes from the serving member.
  - `ROWS_MAX` applies across groups in order, and a group left with no rows is dropped. `Start from code` fills
    whatever room is left.

- [ ] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py agentflow/tests/test_graph_view.py agentflow/tests/test_graph_store.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 7: `graph_map.js`: layout, bundling, merge, filters, drawing and saving

**Depends on:** Task 1

**Files:**
- Create: `agentflow/dashboard_ui/graph_map.js`
- Test: `agentflow/tests/test_graph_map_js.py` (new; `from conftest import NODE, js, js_async`, skip without node, a `MAP_DOM` stub like `test_dashboard_js.GRAPH_DOM`)

**Interfaces:**
- Consumes: `/api/graph`'s answer (Task 1 keys: `nodes[].id/key/kind/label/layer/order/degree/cluster/seed/attrs`, `edges[].src/dst/label/kind/count/dashed/cycle`, `clusters`, `more`, `more_plus`, `mermaid`), and `copyText`, `el`, `toast` from the page.
- Produces (globals, as the page's other files do):
  - Constants: `MAP_NODE_LIMIT = 300`, `LAYOUT_STEPS = 200`, `SEPARATE_PASSES = 100`, `RADII = [8, 12, 16]`, `LABEL_CUT = 32`, `HUB_MIN = 5`, `MERGE_REFUSED = "Expanding this node would draw more than 300 nodes. Open its own view instead."`.
  - `radiusFor(degree) -> number`: `RADII[0]` for 0–2, `RADII[1]` for 3–6, `RADII[2]` for 7 and up.
  - `wrapLabel(text) -> string[]`: cut to `LABEL_CUT` (31 characters + `…`). Then split at most once, at the space nearest the middle, into 1 or 2 lines.
  - `mapLayout(answer, steps, start = {}, pinned = []) -> {[id]: [x, y]}`: start from `start[id]`, else `seed`. Forces: pairwise repulsion, a spring per edge, collision by `radiusFor(degree)`, a pull to `(0, 0)`, and a pull to the mean seed of the node's cluster. Name each force's coefficient as a `const` at the top of the file. Run `steps` steps, then up to `SEPARATE_PASSES` passes that push apart any pair closer than `r1 + r2 + 2` until none is. Pinned ids never move. No random source and no clock.
  - `layeredPositions(answer) -> {[id]: [x, y]}`: `x = layer * 200, y = order * 60`, swapped for a `trace`.
  - `bundleEdges(edges) -> [{a, b, chips, count, width, dashed}]`: one per unordered pair (`a < b` by id). `chips` are `{src, dst, kind, label, count, dashed}` sorted by `(kind, label)`. `count` is the summed counts. `width` is `bundleWidth(count)`. `dashed` is true only when every chip is dashed.
  - `bundleWidth(count) -> number`: 1.5 for 1, 2.5 for 2–4, 3.5 for 5–19, 5 for 20 and up.
  - `neighbourhood(answer, id) -> string[]`: `id` and its edges' far ends, in node order.
  - `hubIds(answer)`: nodes whose degree is at least `max(HUB_MIN, the 95th percentile of degrees)`. `cycleIds(answer)`: the ends of `cycle: true` edges. `orphanIds(answer)`: degree 0. Each returns ids in node order.
  - `colourKey(node, mode) -> string`: `kind` gives `node.kind`. `repository` gives `attrs.id` for a repo node, `attrs.provider` for a link node, else `""`. `directory` and `cluster` give `node.cluster`.
  - `visibleIds(answer, hiddenKinds) -> string[]`.
  - `searchHits(answer, text) -> string[]`: a case-insensitive substring match on `label`, in node order.
  - `mergeAnswer(old, extra, positions, expandedId) -> {answer, start, pinned} | null`. Nodes match by `key`, or by `kind + "\u0000" + label` when the key is `""`. New nodes take ids `m0, m1, …` past any id in use, and edges are remapped and de-duplicated by `(src, dst, kind)`. A new node's `start` is the expanded node's position plus `(its seed − the seed extra gives the expanded node)`. `pinned` is every old id. Returns `null` when the merged node count would pass `MAP_NODE_LIMIT`.
  - `capLine(answer) -> string | null`: `answer.more + (more_plus ? "+" : "") + " more not drawn"`, or null when `more` is 0.
  - `drawMap(answer, into, opts) -> MapView`. `opts` is `{layout: "map" | "layers", onPick(node), onExpand(node), colour, hidden, lit}`. It draws the SVG (circles, two-line labels, `title`s, arrowheads, bundled lines with chips, soft hulls per cluster, a ring on `current`, the legend) and wires pan, zoom, Fit, drag-to-pin, double-click unpin, hover lighting, the search box with Tab/Enter, and the hubs/cycles/orphans switches. It returns `{svg, positions, redraw()}`.
  - `svgMarkup(svg) -> string` (via `XMLSerializer`) and `downloadSvg(svg, name)`: a `Blob` of type `image/svg+xml`, `URL.createObjectURL`, a temporary `<a download>` clicked, then `URL.revokeObjectURL`. It calls no server route.
  - SVG elements come from typed builders (`svgCircle(cx, cy, r)`, `svgLine(...)`, `svgPath(d)`, `svgText(x, y, text)`, `svgGroup(cls)`) whose `setAttribute` calls all use literal names. Text is set with `textContent` only.

- [ ] **Step 1: Write the failing tests** in `test_graph_map_js.py`:

```python
def answer(n, edges_per=2):  # a deterministic generated answer: ids n0.., seeds from the server rule's shape
    ...

def test_layout_is_deterministic():
    a = answer(60)
    assert js(["graph_map.js"], "[mapLayout(args, LAYOUT_STEPS), mapLayout(args, LAYOUT_STEPS)]", a) == [same, same]

@pytest.mark.parametrize("n", [17, 60, 150, 300])
def test_layout_has_no_overlap(n):
    got = js(["graph_map.js"], """const p = mapLayout(args, LAYOUT_STEPS); const bad = [];
      for (const a of args.nodes) for (const b of args.nodes) if (a.id < b.id) {
        const d = Math.hypot(p[a.id][0] - p[b.id][0], p[a.id][1] - p[b.id][1]);
        if (d < radiusFor(a.degree) + radiusFor(b.degree)) bad.push([a.id, b.id]); }
      bad""", answer(n))
    assert got == []

def test_layout_of_300_nodes_is_under_a_second():
    ms = js(["graph_map.js"], "const t = Date.now(); mapLayout(args, LAYOUT_STEPS); Date.now() - t", answer(300))
    assert ms < 1000

def test_pinned_nodes_do_not_move(): ...
def test_bundle_one_line_per_pair_with_every_label():
    # edges a->b imports, b->a calls (dashed), a->b references: one bundle, chips ordered calls, imports, references,
    # count 3, width 2.5, dashed False
def test_bundle_width_steps(): ...                    # [1, 2, 4, 5, 19, 20] -> [1.5, 2.5, 2.5, 3.5, 3.5, 5]
def test_neighbourhood_is_the_far_ends(): ...
def test_legend_toggles_and_colour_by(): ...          # visibleIds hides kind "file" and its edges; colourKey per mode
def test_hubs_cycles_orphans(): ...
def test_merge_by_key_keeps_old_positions():
    # old n0(key A), n1(key B); extra n0(key B), n1(key C): merged has 3 nodes, C is "m0", pinned == ["n0","n1"],
    # start["m0"] == pos(n1) + (seed C - seed B)
def test_merge_refused_past_300():
    # old of 299 nodes + extra with 2 new ones -> null; MERGE_REFUSED is the fixed text
def test_wrap_label_cuts_at_32_and_two_lines(): ...
def test_cap_line(): ...                              # more 7 -> "7 more not drawn"; more 7, more_plus -> "7+ more not drawn"; 0 -> null
def test_download_svg_builds_a_blob_and_calls_no_api():
    # stubs: XMLSerializer, Blob (records type), URL.createObjectURL/revokeObjectURL, document.createElement('a'),
    # api = () => { throw new Error("api called") }: one Blob of "image/svg+xml", revoke called once, click called once
def test_draw_map_sets_labels_as_text():
    # drawMap over MAP_DOM with a label "<img src=x onerror=alert(1)>": the label is a textContent, no innerHTML write
def test_map_source_scan():
    text = (UI_DIR / "graph_map.js").read_text()
    for bad in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function",
                "Math.random", "Date", "performance", "api("):
        assert bad not in text, bad
    assert not re.search(r"setAttribute\(\s*[^\"'\s]", text)
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_map_js.py --import-mode=prepend -q`
Expected: FAIL (file missing).

- [ ] **Step 3: Implement** `graph_map.js` as the Interfaces block says. Use O(n²) repulsion; at 300 nodes and 200
  steps that stays well under the 1-second budget. Cap each step's move at 20 units and damp velocities by a fixed
  factor. Use a per-kind colour table plus a 12-colour palette for the other "Colour by" modes, as CSS custom
  properties read by class (`graph-c0` … `graph-c11`). The class value is chosen from a fixed list by index, never
  built from server text.

- [ ] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_map_js.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 8: `graph.js`: the pickers, the URL and drawing through the map

**Depends on:** Task 3, Task 6, Task 7

**Files:**
- Modify: `agentflow/dashboard_ui/graph.js` (drop `GRAPH_DRAW_MAX`, `BOX_*`, `COL`, `ROW`, `graphLayout`, `svgEl`, `svgNode`, `svgGraph`, `cutLabel`, the target box and "Draw"; keep `copyText`, `freshnessLine`, `indexedLine`, `graphTabShown`, `graphClick`, the Trace tab functions)
- Modify: `agentflow/dashboard_ui/run.js` (`parseRoute` at 25–49, `viewHash` at 79)
- Modify: `agentflow/dashboard.py` (`UI_SCRIPTS` at 190–191: `"graph_map.js"` right before `"graph.js"`)
- Modify: `agentflow/dashboard.html` (the map's and pickers' styles; `graph-c0`…`graph-c11` and per-kind colours, readable in light and dark)
- Test: `agentflow/tests/test_dashboard_js.py` (replace `test_graph_svg_up_to_60_mermaid_above`, `test_graph_trace_runs_top_down`, `test_graph_picker_without_repos`; keep the rest)

**Interfaces:**
- Consumes: Task 7's `drawMap`, `capLine`, `layeredPositions`; the routes `/api/graph`, `/api/graph/choices`, `/api/graph/card`, `/api/repos`, `/api/repos/<id>/info`.
- Produces:
  - `GRAPH_VIEWS = ["repos", "module", "flow-out", "flow-in", "card", "trace"]`, `GRAPH_LISTS = {module: "dirs", "flow-out": "entries", "flow-in": "targets"}`.
  - `graphRoute(parts, search, repo)` in `run.js`. It turns `#/graph[/<view>]?repo=…&target=…&cluster=…` into `{view: "graph", run: null, tab: null, sub: null, repo, graph: {view, repos: [...], target, cluster}}`, and `viewHash` writes the inverse. A view not in `GRAPH_VIEWS` becomes `module`, or `repos` when it is offered.
  - `graphApiQuery(choice) -> string | null`. `repos` gives `view=repos[&cluster=links]`. `module` gives `view=module&target=<id>[&cluster=links]`. `flow-out` gives `view=flow&target=<id>`. `flow-in` adds `&direction=in`. `trace` gives `view=trace&target=<id>`. `card`, or a missing target, gives null. Built with `URLSearchParams`; `cluster=dir` is never sent.
  - `graphKeep(choice, lists, served) -> choice`. A `repos` value missing from the repos list is dropped. The shared repository is dropped unless it is in `served`. A target missing from the view's list (`GRAPH_LISTS`) is dropped, and so is any trace target, since no list holds one (Decision 10). A cluster other than `links` becomes `""`.
  - `filterRows(groups, text, facets) -> groups`. `facets` is `{language, cluster, pack, family, untested}`. `family` matches the `key` prefix before the first `:`. `untested` keeps `route` rows whose `counts.tests` is 0. `pack` is `"pack"`, `"git"` or `""`.
  - `pickerFacets(name, groups) -> {languages: [], families: []}` (sorted, distinct).
  - `graphServed(reposBody, infos) -> [{id, name}]`: the live rows of `/api/repos` whose `/api/repos/<id>/info` says `graph.enabled`.
  - The state is `graphUi = {view, repo, repos: [], target, cluster: "", layout: "map", lists: {}, served: [], answer: null, request: 0, …}`. Every request names `graphUi.repo` through `api(path, undefined, graphUi.repo)`.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_js.py`:

```python
def test_graph_route_round_trips():
    # parseRoute("#/graph/flow-in?repo=r1&target=r1%3Asymbol%3Aa.py%23S") -> graph {view "flow-in", repos [], repo "r1"
    # (shared), target "r1:symbol:a.py#S", cluster ""}; viewHash of it gives the same hash; "#/graph/bogus" -> module

def test_graph_queries_encode_hash_ids():
    assert js(["graph.js"], "graphApiQuery({view: 'module', target: 'r:file:a b.py#', cluster: 'links'})", None) == \
        "view=module&target=r%3Afile%3Aa+b.py%23&cluster=links"
    # flow-in adds direction=in; repos takes no target; card and a blank target give null

def test_graph_url_values_the_lists_lack_are_dropped():
    # lists hold dirs row "pkg/"; choice target "evil/" -> ""; repos ["r1", "gone"] with repos list [r1] -> ["r1"];
    # cluster "x" -> ""; trace target -> ""; the dropped values appear nowhere in graphApiQuery's output

def test_graph_picker_filters_and_facets():
    # entries groups: family "screen" keeps only screen: keys; untested keeps routes with counts.tests 0;
    # repos rows: language "go", pack "git" keep only matching rows; text filter is case-insensitive on label

def test_graph_served_needs_live_and_graph_on(): ...

def test_graph_late_answer_is_dropped():
    # js_async: two loads; the first api() resolves after the second; only the second answer is drawn

def test_graph_empty_answer_says_nothing_to_draw(): ...   # nodes [] -> "Nothing to draw."; more > 0 -> capLine text shown

def test_graph_trace_tab_draws_through_the_map():
    # traceNode over GRAPH_DOM + graph_map.js: one svg, labels as text, layered layout (layer/order) used

def test_graph_source_scan():
    # graph.js: no innerHTML/outerHTML/insertAdjacentHTML/document.write/eval(/new Function; setAttribute( literal only
```

  Load order in each `js(...)` call: `["graph_map.js", "graph.js"]`, and `run.js` first for the route tests.

- [ ] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k graph --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement**

  - The bar is a view switch plus the pickers of spec §5's table. Each picker is a filter box over a list with
    ArrowUp/ArrowDown/Enter/Escape. A change draws at once and writes the URL with `history.replaceState`. Each
    picker's last row is "Search the whole index for …", which sends the typed text as `target` on today's
    `/api/graph` and shows candidates as today.
  - Before drawing, the page re-reads the list the choice needs (`/api/graph/choices?list=…&repo=<shared id>`, and
    `list=repos` for the workspace map) and applies `graphKeep`.
  - On the workspace map, the Repositories multi-select filters the drawn `repos` answer in the browser (language,
    cluster from the answer's `cluster` ids, pack or git only, "Choose shown", "Clear shown"). "+ their direct
    neighbours" adds the nodes one edge away, drawn at reduced opacity.
  - `repos`, `module` and `neighbours` answers draw with the map layout, and `flow`/`trace` with
    `layeredPositions`. "Layout: map | layers" swaps them in the browser. "Colour by" offers kind, repository,
    directory and cluster; directory and cluster ask again with `cluster=` `dir` and `links`. When `capLine`
    returns text, the map shows it. "Copy SVG", "Copy Mermaid" and "Download SVG" sit beside the Mermaid
    `<details>`.
  - `card` draws `/api/graph/card`'s body as text (Task 9 fills the panel; the Card view's text is here).
  - `traceNode` draws `data` through `drawMap` with the layered layout.

- [ ] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_graph_map_js.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 9: The details panel and Expand

**Depends on:** Task 5, Task 8

**Files:**
- Modify: `agentflow/dashboard_ui/graph.js`
- Modify: `agentflow/dashboard.html` (panel styles)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: `/api/graph/node` (Task 5), `mergeAnswer`, `MERGE_REFUSED`, `mapLayout` (Task 7), `graphServed`, `graphUi` (Task 8).
- Produces:
  - `NOT_SERVED = {not_set_up: "not set up here", graph_off: "graph.enabled is off"}`.
  - `panelRows(body) -> [[label, value]]`: kind, location (`path:line`, or `path`), repository (`this repository` when `repo` is `""`), indexed (`commit` on `indexed_on`), the degree lines (`in calls 3`, `out handled_by 1`), confidence, and the route method and template. Every value is a string.
  - `attrRows(node) -> [[label, value]]` for a `repo` or `link` node, from `attrs` in `REPO_ATTRS`/`LINK_ATTRS` order.
  - `panelActions(node, served, live) -> [{label, go} | {label, disabled}]`. A file, doc or package gives "Module map". A symbol gives "Flow out" and "Flow in". A route gives "Flow out". An item gives "Trace". A node with a key gets "Copy key" and "Expand". A `repo` node gets "Open", "Card", "Module map" and "Flows", enabled when `attrs.id` is in `served`. Otherwise they are `disabled: NOT_SERVED.graph_off` when the id is a live context, else `NOT_SERVED.not_set_up`. A `more` or `call` node gets no action.
  - `graphExpand(node)`: asks `view=neighbours&target=<key>` of the shared repository, then `mergeAnswer`. On `null` it shows `MERGE_REFUSED` and leaves the map as drawn. Otherwise it lays out with the old ids pinned.

- [ ] **Step 1: Write the failing tests**

```python
def test_panel_rows_are_text(): ...            # a hostile label/path come back as strings; no innerHTML write over GRAPH_DOM
def test_panel_actions_route_by_kind():
    # file -> Module map {view module, target key}; symbol -> Flow out + Flow in; route -> Flow out; item -> Trace;
    # more/call -> []; each enabled action's `go` is a choice graphApiQuery accepts (reaches the view it names)
def test_repo_actions_are_disabled_with_the_reason():
    # attrs.id served -> 4 enabled; live but graph off -> disabled "graph.enabled is off"; unknown -> "not set up here"
def test_panel_reads_the_node_route_for_a_keyed_node():
    # js_async: a click on a node with key K asks "/api/graph/node?id=" + encoded K once; a repo node asks nothing
def test_flow_panel_lists_tests(): ...          # tests ["t.py:3"], tests_total 4 -> "4 tests reach this flow" and "t.py:3" as text
def test_expand_merges_and_refuses_past_the_cap():
    # js_async with api stubbed: a merge keeps old positions equal; a 299-node map + 2 new -> MERGE_REFUSED shown, nodes unchanged
```

- [ ] **Step 2: Run to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "panel or expand or repo_actions or flow_panel" --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement.** A click opens the panel. A keyed node reads `/api/graph/node?id=` through
  `URLSearchParams`. A `repo` or `link` node uses `attrRows`. A `more` or `call` node shows its label alone. "Open"
  switches the page's repository (`location.hash` under `#/repo/<id>/graph`). "Card", "Module map" and "Flows" set
  `graphUi.repo` and open that view. "Copy key" uses `copyText`. Every value is set as text.

- [ ] **Step 4: Run to see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_graph_map_js.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint** — `uvx ruff@0.17.4 check .` → `All checks passed!`

---

### Task 10: Docs, changelog, backlog and the version bump

**Depends on:** Task 4, Task 6, Task 9

**Files:**
- Modify: `docs/agentflow-playbook.md` (§18: replace "### Diagrams" at line 1648 with "### The map")
- Modify: `ARCHITECTURES.md`, `CLAUDE.md` (module map and the K6 paragraph: `graph_choices.py`, `graph_map.js`, the three routes)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)
- Not modified: `backlog.yml`. A backlog pack puts it in `guardrails.forbidden_paths` for every run (`config._backlog_forbidden`: only the runner edits it), so no agent can write it. Spec §7's two items are a human follow-up (Step 3).

**Interfaces:** none.

- [ ] **Step 1: Write the docs.** Playbook "The map" covers the pickers, the panel, the layout switch, saving a picture, the URL form `#/graph/<view>?repo=<id>&target=<id>[&cluster=links]`, the 150 default, and the Decision 8 disabled actions. §14 does not change.
- [ ] **Step 2: Changelog.** Under `## [Unreleased]`, add one `Added` line (the map, pickers, details panel, `view=neighbours`, `/api/graph/node`, `/api/graph/card`, `/api/graph/choices`). Add one `Changed` line saying the dashboard's `repos` and `module` default cap is now 150 and that `/api/graph`'s `view must be one of …` refusal now lists `neighbours`.
- [ ] **Step 3: Backlog (human follow-up, no agent edit).** No step of this run writes `backlog.yml`. Spec §7's two items, `agentflow-knowledge-graph-k9e` (K9e's collapsible `module`, `domain`, `graph_schema.py` and client state; `depends_on: [issue-118]`; a note that its plan uses `security-and-hardening` for the worker) and `agentflow-knowledge-graph-build-rev` (`graph build --rev`), are added by a human in the main checkout with `agentflow backlog add` after this PR merges. Run `bin/agentflow validate`; it must print `0 warnings`.
- [ ] **Step 4: Version.** Raise `pyproject.toml` `[project] version` and `pack.ENGINE_VERSION` to the next minor past `main`'s (3.47 → 3.48, or later if `main` moved). Rename `## [Unreleased]` to `## [3.48] - <today>` and add a fresh empty `## [Unreleased]`.
- [ ] **Step 5: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`, and `bin/agentflow validate` → `0 warnings`.

---

## Self-review notes

- Spec coverage: §1 → Task 1; §2 → Tasks 2–4; §3 node and card → Task 5; §4 neighbours → Tasks 2–3; §5 choices → Tasks 4 and 6, pickers → Task 8; §6 panel → Task 9; §7 docs → Task 10. Success criteria 1–10 each map to a test named above.
- Readings of the spec recorded here (no new route, field or key): the serving repository is always a row of the `repos` list (Task 6). The Repository picker learns "live and `graph.enabled`" from the existing `/api/repos` and `/api/repos/<id>/info` (Task 8). `counts.tests` on an entries row is the card's count, capped at `TESTS_MAX` (Task 6).
- Security: Task 4 is the only code that opens a sibling store. It goes through `graph_workspace._refusals` and `_open`, with read-only aggregates, a progress-handler deadline and an authorizer test. Plan and review it with `security-and-hardening` and the `security-auditor`.

Next: subagent-driven-development — 10 tasks with interfaces passed between them, and a security-sensitive Task 4 that wants its own reviewer (lane: feature)
