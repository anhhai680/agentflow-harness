# Domain view: each entity carries its usage count — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Domain view stops drawing one `N code` count node per entity. Each entity instead carries `uses` (its
`_Domain.count`): the walk's cut ranks by it, the JSON carries it, Mermaid shows it as a ` (used in N places)` mark,
the map draws it as a label line and a radius, and the details panel offers **Show the N places**.

**Architecture:** One new `DNode` field (`uses`) is set by `graph_walk.domain` and passed to `cut` as a `weight`.
`graph_diagram` copies it into the JSON and the Mermaid node line. The dashboard reads it from the map answer it already
holds (`graph_map.js` for drawing, `graph.js` for the panel), so no route changes.

**Tech Stack:** Python 3.12 stdlib (engine), plain browser JS (`agentflow/dashboard_ui/`), pytest with the Node harness
(`conftest.js`/`js_async`, the `GM` file list and the `GRAPH_DOM` stub in `test_dashboard_js.py`) for the JS.

**Spec:** `docs/agentflow-issue-149-proposal.md` (contracts C1–C7 are the source of every signature below).

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new import.
- No new config key, no store node or edge kind, no engine prompt text, no PR text (so no `pack_fix.py` `Retired` entry).
- Every label goes through `graph_diagram.clean`; every map and panel text is set as text (`textContent`/`el(..., {text})`), never `innerHTML`.
- Mermaid stays one line per node: no HTML, no `<br>`, no markdown string. The mark is fixed text plus a whole number.
- `_Domain.count` reads only the edges `_Domain` loaded; the in-walk runs only for the target.
- `module`'s cut is unchanged value for value (`weight=None`).
- `GET /api/graph/node` is unchanged; the panel never reads `uses` from it.
- The golden files `agentflow/tests/fixtures/explain/*.txt` never change.
- Copy, exactly: `" (used in 1 place)"` / `" (used in N places)"` (Mermaid mark), `"used in 1 place"` / `"used in N places"` (map line), `"Used in 1 place"` / `"Used in N places"` (panel line), `"Show the 1 place"` / `"Show the N places"` (button).
- Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!` after every task.

## Review Focus

1. **A `uses` that is not a positive whole number reaches the browser** (a fraction, a string, negative, missing on an old cached answer): no label line, no panel line, no button, and the radius falls to `RADII[0]`. Pinned in Task 3 (`usesLine`, `nodeRadius`) and Task 4 (`panelActions`).
2. **The entity was dropped from the Entity list between drawing and clicking** (the list was refreshed or the repository changed): the button is not offered, and a stale `{entity}` go does nothing. Pinned in Task 4.
3. **A sibling repository's node in the answer** (`repo` set, as in a neighbours merge): it carries `uses: 0` and gets no button. Pinned in Task 2 (`as_json`) and Task 4 (`panelActions`).
4. **A long entity name with a mark**: the Mermaid label is cut so the quoted text is at most 80 characters and still ends in the whole mark. Pinned in Task 2.
5. **Expand (`view=neighbours`) merges into a Domain map**: an existing entity keeps its `uses` (`mergeAnswer` keeps old fields), and neighbours nodes arrive with `uses: 0`, so they are sized by degree as before. Pinned in Task 3.

---

## File Structure

No new file. Every change is to an existing module, following its own patterns.

| File | Responsibility of the change |
|---|---|
| `agentflow/graph_walk.py` | `DNode.uses` (C1); `cut(..., weight=None)` (C2); `domain` drops count nodes, sets `uses`, passes the weight (C3) |
| `agentflow/graph_diagram.py` | `as_json` gains `"uses"` (C4); `mermaid`'s `line(n)` appends the mark (C5) |
| `agentflow/dashboard_ui/graph_map.js` | `usesLine`, `nodeRadius`, `labelBox`, the node drawing (C6) |
| `agentflow/dashboard_ui/graph.js` | `domainRows`, `panelActions(..., domain)`, `graphAct` entity go, `showPanel` line (C7) |
| docs, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | the amendment, playbook and `CLAUDE.md` sentences, the changelog line and the version bump |

---

### Task 1: The walk carries `uses` and drops the count nodes

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_walk.py:53-68` (`DNode`), `:435-455` (`cut`), `:1717-1771` (`domain`)
- Test: `agentflow/tests/test_graph_domain_k9e.py` (the cases at `:302`, `:315`, plus new ones)

**Interfaces:**
- Produces: `DNode.uses: int = 0` as the new **last** field (after `source`), comment `# domain only: an entity's _Domain.count (distinct places that read or write it), else 0`.
- Produces: `cut(nodes: list[DNode], edges: list[DEdge], max_nodes: int, first: Collection[str] = (), weight: Mapping[str, int] | None = None) -> tuple[list[DNode], list[DEdge], int, tuple[tuple[str, int], ...]]`. Rank key `(n.key not in ahead, -(degree[n.key] + (weight or {}).get(n.key, 0)), n.key)`; the return is unchanged.
- Produces: `domain(conn, root, max_nodes, *, why=False) -> Subgraph`, signature unchanged; no node of kind `more`, no key starting `more:`.

- [x] **Step 1: Rewrite the two count-node tests and add the new ones (failing)**

In `test_graph_domain_k9e.py`:

```python
def test_a_target_draws_its_code_entry_points_and_carries_uses(tmp_path, cfg):  # replaces :302
    conn = opened(tmp_path, cfg, "k9e-prisma")
    ids = table_ids(conn)
    sub = domain(conn, resolve(conn, "domain", "table:orders"), 150)
    # keep every existing assertion of the old test, with `kind == "more"` → assert no node of kind "more" at all
    assert not [n for n in sub.nodes if n.kind == "more" or n.key.startswith("more:")]
    uses = {n.key: n.uses for n in sub.nodes}
    assert uses[ids["orders"]] == 1 and uses[ids["Customer"]] == 0          # the target carries uses too (D4)
    assert all(n.uses == 0 for n in sub.nodes if not n.source)              # code and routes carry none

def test_all_entities_carry_their_count_and_draw_no_count_node(tmp_path, cfg):  # replaces :315
    conn = opened(tmp_path, cfg, "k9e-prisma")
    sub = domain(conn, None, 150)
    ids = table_ids(conn)
    assert not [n for n in sub.nodes if n.kind == "more" or n.key.startswith("more:")]
    assert not [e for e in sub.edges if e.kind == "stores"]                 # no target: no code node, so no stores edge
    assert not [e for e in sub.edges if e.kind == "reaches"]
    assert sorted(e.kind for e in sub.edges) == ["has"]
    walk = graph_walk._Domain(conn)
    assert {n.key: n.uses for n in sub.nodes} == {n.key: walk.count(n.key) for n in sub.nodes}
    assert {n.key: n.uses for n in sub.nodes}[ids["orders"]] == 1

def test_all_entities_spend_no_slot_on_a_count_node(tmp_path, cfg):
    conn = opened(tmp_path, cfg, "k9e-prisma")
    ids = table_ids(conn)
    sub = domain(conn, None, 2)
    assert len(sub.nodes) == 2 and all(n.source for n in sub.nodes)         # two entities, not one entity + its count node
    assert {n.key for n in domain(conn, None, 1).nodes} == {ids["orders"]}  # has 1 + uses 1 beats has 1 + uses 0

def test_cut_weight_ranks_a_used_entity_above_a_better_connected_one():
    a, b, c = (DNode(k, "table", k, source="schema") for k in ("a", "b", "c"))
    edges = [DEdge("b", "c", "has", "", False)]
    assert [n.key for n in cut([a, b, c], edges, 1, weight={"a": 5})[0]] == ["a"]
    assert [n.key for n in cut([a, b, c], edges, 1)[0]] == ["b"]            # no weight: today's ranking
    assert cut([a, b, c], edges, 2) == cut([a, b, c], edges, 2, weight=None) == cut([a, b, c], edges, 2, weight={})
```

(Import `cut`, `DNode`, `DEdge` and the module `graph_walk` at the top, beside the file's existing `domain`/`resolve`
imports.) Leave every other test in the file,
including `:368` and `:374` (the target cut), unchanged: they must still pass.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q`
Expected: FAIL (`DNode` has no `uses`; `cut` takes no `weight`; a `more` node is found).

- [x] **Step 3: Implement C1–C3 in `agentflow/graph_walk.py`**

- `DNode.uses` as above.
- `cut`: add `weight`; the degree loop is unchanged; only the sort key adds the weight. Docstring: "plus `weight` (domain: an entity's `uses`)".
- `domain`: in the first loop build each entity with `uses=walk.count(key)` (target included). Delete the `else:` branch at `:1756-1761`. Call `cut(..., first, weight={key: nodes[key].uses for key in keys})`. Rewrite the docstring sentence "each entity's code collapsed to one `N code` count node" as "each entity carrying `uses`, the distinct places that read or write it". `_Domain.count`, `walk.code` and `_entry_points` are untouched.

- [x] **Step 4: Run the file and see it pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q`
Expected: all pass. Then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q` (`module`'s cut tests) — all pass unchanged.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `git add agentflow/graph_walk.py agentflow/tests/test_graph_domain_k9e.py` — "Carry each domain entity's usage count on the entity and drop the count nodes".

---

### Task 2: The diagram's JSON `uses` key and the Mermaid mark

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/graph_diagram.py:298-299` (`mermaid`'s inner `line`), `:357-376` (`as_json` node dict)
- Test: `agentflow/tests/test_graph_diagram.py` (`K9_NODE_KEYS` at `:250`, the test at `:599`, new tests), `agentflow/tests/test_graph_view.py` (`:368`)

**Interfaces:**
- Consumes: `DNode.uses` (Task 1).
- Produces: every `as_json` node has `"uses": int` (placed after `"source"`); `label` stays `clean(n.label)`.
- Produces: Mermaid line `<id>["<clean(label, 80 - len(mark))><mark>"]`, mark per Global Constraints, `""` when `uses == 0`. Built only in `line(n)`; `_flow_label` and `build` are not changed.

- [x] **Step 1: Write the failing tests**

`test_graph_diagram.py`:
- `K9_NODE_KEYS` gains `"uses"` (so `test_as_json_direction_and_node_keys` checks the key is on every node of every view).
- Replace `:599` with:

```python
def test_a_domain_entity_carries_uses_and_its_label_stays_the_name():
    nodes = [DNode("t:1", "table", "orders", source="schema", uses=3), DNode("s:1", "state", "cart", source="state")]
    body = as_json(build(sub(nodes, [], view="domain")))
    assert {n["key"]: (n["label"], n["source"], n["uses"]) for n in body["nodes"]} == {
        "t:1": ("orders", "schema", 3), "s:1": ("cart", "state", 0)}
    assert '["orders (used in 3 places)"]' in body["mermaid"] and '["cart"]' in body["mermaid"]

def test_the_mermaid_mark_is_singular_for_one_and_cuts_a_long_name():
    one = mermaid(build(sub([DNode("t:1", "table", "orders", source="schema", uses=1)], [], view="domain")))
    assert '["orders (used in 1 place)"]' in one
    long = mermaid(build(sub([DNode("t:1", "table", "x" * 120, source="schema", uses=12)], [], view="domain")))
    quoted = next(l for l in long.splitlines() if "used in" in l).split('["', 1)[1].rsplit('"]', 1)[0]
    assert len(quoted) <= 80 and quoted.endswith(" (used in 12 places)")

def test_a_sibling_node_and_a_non_domain_node_carry_uses_zero():
    # reuse test_as_json_sibling_node_has_repo_and_no_key's nodes: every node's "uses" == 0
```

`test_graph_view.py` `test_domain_without_a_target_draws_every_entity` (`:368`) gains:

```python
    by_label = {n["label"]: n for n in body["nodes"]}
    assert by_label["orders"]["uses"] == 1 and by_label["Customer"]["uses"] == 0
    assert not [n for n in body["nodes"] if n["kind"] == "more"]
    assert "orders (used in 1 place)" in body["mermaid"]
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: FAIL (no `uses` key; no mark). The view test's `more` assertion already passes after Task 1.

- [x] **Step 3: Implement in `agentflow/graph_diagram.py`**

`as_json`: add `"uses": n.uses,` after `"source"`. `mermaid.line(n)`: compute the mark from `n.uses` and return `f'{d.ids[n.key]}["{clean(n.label, 80 - len(mark)) + mark}"]'`. No other change.

- [x] **Step 4: Run them and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
Expected: all pass (`test_k9v_answers_are_unchanged_but_for_source_and_why` keeps passing: `uses` is present on both sides of its comparison).

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `git add agentflow/graph_diagram.py agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py` — "Show each domain entity's usage count in the diagram JSON and as a Mermaid mark".

---

### Task 3: The map draws "used in N places" and sizes an entity by it

**Depends on:** none (it reads the C4 JSON shape, which tests build by hand)

**Files:**
- Modify: `agentflow/dashboard_ui/graph_map.js:66-71` (`nodeRadius`), `:90-97` (`labelBox`), `:838` (the node drawing), plus the new `usesLine` in the "pure rules" block
- Test: `agentflow/tests/test_dashboard_js.py` (near `test_map_labels_wrap_at_a_dot_and_repo_circles_grow_with_their_files`, `:3022`)

**Interfaces:**
- Produces: `usesLine(node) -> string` (global, pure): `"used in 1 place"` when `node.uses === 1`; `"used in " + node.uses + " places"` when `Number.isInteger(node.uses) && node.uses >= 2`; else `""` (also for a missing node).
- Produces: `nodeRadius(node)`: the repo rule first (unchanged); then, when `typeof node.source === "string" && node.source !== ""`, `radiusFor(node.uses)`; else `radiusFor(node.degree)`.
- Produces: `labelBox(node)`: `extra = usesLine(node) ? 1 : 0`; width uses the longest of the wrapped lines and `usesLine(node)`, times `CHIP_CHAR`; `h = 2 * r + 2 + (lines.length + extra) * LABEL_LINE`.
- Produces: the node drawing appends `svgText(0, r + 13 + lines.length * 12, usesLine(nd))` after the wrapped lines when it is not empty (so "Download SVG", which serialises the drawn SVG, carries it).

- [x] **Step 1: Write the failing tests**

```python
def test_uses_line_is_a_whole_positive_number_only():
    got = js(GM, "args.map((u) => usesLine({uses: u})).concat([usesLine(null), usesLine({})])",
             [0, 1, 3, -2, 1.5, "3", None])
    assert got == ["", "used in 1 place", "used in 3 places", "", "", "", "", "", ""]

def test_a_domain_entity_is_sized_by_uses_and_any_other_node_by_degree():
    ent = lambda u: _map_node(1, "orders", kind="table", source="schema", uses=u, degree=9)
    got = js(GM, "[...args.ents.map(nodeRadius), nodeRadius(args.other), RADII]",
             {"ents": [ent(0), ent(3), ent(7), ent("x")], "other": _map_node(2, "f", uses=9, degree=0, source="")})
    radii = got[-1]
    assert got[:4] == [radii[0], radii[1], radii[2], radii[0]] and got[4] == radii[0]

def test_the_label_box_grows_by_one_line_with_uses():
    got = js(GM, "[labelBox(args[0]), labelBox(args[1]), LABEL_LINE, CHIP_CHAR]",
             [_map_node(1, "orders", kind="table", source="schema", uses=0),
              _map_node(1, "orders", kind="table", source="schema", uses=2)])
    plain, used, line, char = got
    assert used["h"] - plain["h"] == line                                   # same radius (uses 0 and 2 are both RADII[0])
    assert used["w"] >= len("used in 2 places") * char and used["w"] >= plain["w"]

def test_a_drawn_domain_entity_has_its_uses_line_as_text():
    # drawGraph a domain answer (view "domain", one table node uses=3, one uses=0) into made('div') with GRAPH_DOM,
    # as test_graph_workspace_neighbours_are_drawn_faint does; collect the text of the `text` elements under each
    # `g.graph-node`: the first holds "used in 3 places", the second holds no "used in" text.

def test_expand_keeps_an_entitys_uses():
    # mergeAnswer(old, neighbours) where old holds {id, key, source: "schema", uses: 4} and the neighbours answer holds
    # the same key with uses 0 plus a new node with no `uses`: the merged entity keeps uses 4, the new node's usesLine is "".
```

(`_map_node` takes `**kw`, so `source`/`uses` go through it. Assign the `ent` lambda as a nested `def` — an assigned
lambda is ruff E731.)

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "uses or label_box or sized_by" --import-mode=prepend -q`
Expected: FAIL (`usesLine is not defined`).

- [x] **Step 3: Implement C6 in `agentflow/dashboard_ui/graph_map.js`** (update `nodeRadius`'s comment to name the entity rule).

- [x] **Step 4: Run the whole JS file and see it pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: all pass, including the layout overlap test (`:3030`) and the `innerHTML` scan (`:3119`).

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `git add agentflow/dashboard_ui/graph_map.js agentflow/tests/test_dashboard_js.py` — "Draw a domain entity's usage count as a label line and size it by its uses".

---

### Task 4: The panel's "Used in N places" line and "Show the N places"

**Depends on:** Task 3 (`showPanel` calls `usesLine`)

**Files:**
- Modify: `agentflow/dashboard_ui/graph.js` near `:86` (`domainRows`), `:462-486` (`panelActions`), `:490-514` (`graphAct`), `:554-577` (`showPanel`)
- Test: `agentflow/tests/test_dashboard_js.py` (the K9e block near `:2827`)

**Interfaces:**
- Consumes: `usesLine(node)` (Task 3); `entityRowsOf(groups)` (`graph.js:86`); `graphSetEntity(row)` (`graph.js:1060`, unchanged).
- Produces: `domainRows() -> Array<{id, label, repo}>` = `entityRowsOf((graphUi.lists.entities || {}).groups).filter((r) => r.id && (!r.repo || r.repo === graphUi.repo))`.
- Produces: `panelActions(node, served, live, expand, domain)`; `domain` optional `{ target: string, rows: Array<{id}> }`. The button `{ label: "Show the 1 place" | "Show the <uses> places", go: { entity: node.key } }` is pushed after the kind's view buttons and before "Copy key", only when `domain` is given, the node has a key, no `repo`, a non-empty string `source`, `Number.isInteger(node.uses) && node.uses > 0`, `node.key !== domain.target`, and `domain.rows.some((r) => r.id === node.key)`. Without `domain`, the result is today's for every input.
- Produces: `graphAct(go, node)` handles `go.entity` first (before `copy`): `const row = domainRows().find((r) => r.id === go.entity); if (row) return graphSetEntity(row); return;`.
- Produces: `showPanel` passes `graphUi.view === "domain" ? { target: graphUi.target, rows: domainRows() } : undefined` as the fifth argument, and every `paint` shows, when `usesLine(node)` is not empty, `el("p", { class: "muted", text: "Used in 1 place" | "Used in <uses> places" })` right after the key line.

- [x] **Step 1: Write the failing tests**

```python
def test_show_the_n_places_is_offered_only_for_a_listed_non_target_entity_with_uses():
    rows = [{"id": ENTITY_ID}]
    table = {"kind": "table", "key": ENTITY_ID, "source": "schema", "uses": 3, "attrs": {}}
    show = {"label": "Show the 3 places", "go": {"entity": ENTITY_ID}}
    copy_expand = [{"label": "Copy key", "go": {"copy": ENTITY_ID}}, {"label": "Expand", "go": {"expand": ENTITY_ID}}]
    call = "panelActions(args.node, [], [], [], args.domain)"
    assert js(GM, call, {"node": table, "domain": {"target": "", "rows": rows}}) == [show, *copy_expand]
    assert js(GM, call, {"node": {**table, "uses": 1}, "domain": {"target": "", "rows": rows}})[0]["label"] == "Show the 1 place"
    for node, domain in (
        (table, {"target": ENTITY_ID, "rows": rows}),            # the target (D4)
        (table, {"target": "", "rows": []}),                     # not in the Entity list (D6)
        ({**table, "uses": 0}, {"target": "", "rows": rows}),    # zero (D7)
        ({**table, "uses": "3"}, {"target": "", "rows": rows}),  # not a whole number
        ({**table, "source": ""}, {"target": "", "rows": rows}), # not a Domain entity
        ({**table, "repo": "api"}, {"target": "", "rows": rows}),# a sibling's node: no buttons at all
    ):
        assert show not in js(GM, call, {"node": node, "domain": domain})
    assert js(GM, "panelActions(args, [], [], [])", table) == copy_expand   # no fifth argument: today's answer

def test_the_entity_go_draws_that_entity_through_graph_set_entity():
    # GRAPH_DOM; graphUi.repo = 'r1'; graphUi.lists = {entities: {groups: ENTITY_GROUPS}}; stub graphSetEntity to record its row.
    # graphAct({entity: ENTITY_ID}, null) → recorded == [the Tables row of ENTITY_GROUPS] (id, label "orders", repo "r1").
    # graphAct({entity: "r1:table:gone#x"}, null) → nothing recorded, location.hash unchanged.
    # graphUi.repo = 'r2' → graphAct({entity: ENTITY_ID}, null) records nothing (domainRows keeps the answer's repository only).

def test_the_panel_shows_used_in_n_places_as_text_in_every_paint():
    # GRAPH_DOM; api resolves {kind: "table"} for /api/graph/node; graphUi.view = 'domain'; lists as above;
    # showPanel({kind: 'table', key: ENTITY_ID, source: 'schema', uses: 3, attrs: {}}, host): after the first paint and
    # after the node route's answer, one `p.muted` with text "Used in 3 places" follows the key line, and a button
    # "Show the 3 places" is present; with uses 0 no "Used in" text and no such button; with api rejecting, the error
    # paint still holds the line. No innerHTML write (the stub throws).
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "show_the_n_places or entity_go or used_in_n_places" --import-mode=prepend -q`
Expected: FAIL (no button; `graphAct` sends `{entity}` to `graphGo`).

- [x] **Step 3: Implement C7 in `agentflow/dashboard_ui/graph.js`**, and extend `panelActions`'s comment with one sentence on the Domain button. The `more`/`call` rule at `:483` stays.

- [x] **Step 4: Run the whole JS file and see it pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
Expected: all pass, including every existing `panelActions` case (called with four or fewer arguments) and the `innerHTML` scan.

- [x] **Step 5: Lint and commit**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Commit: `git add agentflow/dashboard_ui/graph.js agentflow/tests/test_dashboard_js.py` — "Offer Show the N places and a usage line in a domain entity's panel".

---

### Task 5: Docs, changelog and the version bump

**Depends on:** Task 1, Task 2, Task 3, Task 4

**Files:**
- Modify: `docs/agentflow-issue-131-proposal.md` (Amendments, after item 9 at `:671-672`), `docs/agentflow-playbook.md:1798`, `CLAUDE.md:157`, `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

- [x] **Step 1: Write the text**

- K9e proposal: add item `10. **Count nodes replaced** (issue #149).` saying Amendment 3's count nodes and §5's "Count nodes" bullet are replaced by `docs/agentflow-issue-149-proposal.md`'s `uses`: the count on the entity, its label line and radius, and "Show the N places". Edit no earlier text.
- Playbook `:1798`: replace "Every other entity shows its code only as one `N code` node." with a sentence saying every entity carries "used in N places" (a ` (used in N places)` mark in Mermaid, a label line on the map), is drawn larger the more places use it, and that its panel's **Show the N places** draws that entity with its code.
- `CLAUDE.md:157`: replace "one `N code` count node for every other entity" with "every drawn entity carrying `uses` (`_Domain.count`), shown as a ` (used in N places)` mark in Mermaid and a label line on the map".
- `CHANGELOG.md` under `## [Unreleased]` → `### Changed`: one line, e.g. "The Domain view puts each entity's usage count on the entity (`uses` in the diagram JSON, a ` (used in N places)` Mermaid mark, a map label line and radius, and **Show the N places** in its panel) instead of drawing a separate `N code` node per entity."
- Version: `3.56` → `3.57` in `pyproject.toml` and `ENGINE_VERSION`; rename `## [Unreleased]` to `## [3.57] - 2026-12-09` and add a fresh empty `## [Unreleased]` above it. If `main` already has `3.57` when this lands, bump past it.

- [x] **Step 2: Run the checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: all pass. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 3: Commit**

`git add docs/agentflow-issue-131-proposal.md docs/agentflow-playbook.md CLAUDE.md CHANGELOG.md pyproject.toml agentflow/pack.py` — "Document the domain entities' usage count and release 3.57".

---

## Spec coverage

| Spec item | Task |
|---|---|
| C1 `DNode.uses`, C2 `cut` weight, C3 `domain` (Design §1, success 1, 3, 6) | 1 |
| C4 JSON `uses`, C5 Mermaid mark (Design §2, success 1, 2) | 2 |
| C6 map: `usesLine`, `nodeRadius`, `labelBox`, drawing (Design §3, success 4) | 3 |
| C7 panel: `domainRows`, `panelActions`, `graphAct`, `showPanel` (Design §4, success 5) | 4 |
| Design §5 docs, changelog, version (success 8) | 5 |
| Success 7 (tests, `innerHTML` scan, ruff) | every task's Step 4–5 |
