# Spec: the Domain view puts each entity's usage count on the entity — V1

Status: proposed

**Depends on:** none

Module `issue-149`, from GitHub issue #149 ("Domain view: show each entity's usage count on the entity instead of
separate "N code" nodes"). It is a delta on K9e (`docs/agentflow-issue-131-proposal.md`, §5 "The `domain` walk" and
Amendment 3), which shipped. Everything K9e built holds as built, except the per-entity count nodes this spec removes.

The run's define step settled five questions (the run's `questions.md`, each answered as recommended). They are recorded
under "Decisions" (D1 to D5). In short:

- The JSON `label` stays the entity's name. The count travels as `uses`. The map draws "used in N places" as its own text
  line, and Mermaid appends it as a mark, ` (used in N places)`.
- The cut ranks an entity by its `has` degree plus its `uses`, so the most-used entities still survive the cap.
- A Domain entity's map radius takes `radiusFor`'s steps from `uses` instead of from its degree.
- The target carries `uses` and the line too, but its panel offers no "Show the N places", since they are already drawn.
- The details panel reads `uses` from the node in the map answer it holds. `/api/graph/node` is unchanged.

## Objective

Today, with "(all entities)" (no target), `graph_walk.domain` (`agentflow/graph_walk.py:1717`) draws a grey keyless
`more` node labelled `N code` next to every entity that has code (`:1756-1761`), with a `stores` edge from that node to
the entity. N is `_Domain.count(key)` (`:1641`): the distinct sources of `stores` edges into the entity or its joined
table, plus a client store's twin's callers (`_Domain.code`, `:1623`). On a real repository that is dozens of extra nodes
with the same label. They:

- say nothing a reader understands ("code"), and read backwards in the panel (`2 code → stores → Entity`);
- are dead ends: `graph.js` offers no action for `kind === "more"` (`dashboard_ui/graph.js:483`), and with no key the
  details panel shows only "Kind: more";
- spend the cap: `cut` (`graph_walk.py:435`) ranks the count nodes beside the entities, so entities drop out first;
- can't change how big an entity is drawn: the radius comes from the degree only (`graph_map.js:61`, `:67`).

After this change, an entity carries its count. It is drawn larger the more places use it, its label gains a line
"used in N places", and its details panel offers **Show the N places**, which draws the Domain view with that entity
as the target, so every place appears as a node.

The users are developers on the dashboard's Graph tab, and people and agents reading `graph diagram domain` and the MCP
`graph_diagram` tool. Success is issue #149's acceptance criteria, as made concrete under "Success criteria".

## Assumptions

1. K9e (issue-131), K9v (issue-118) and #139/#143's fixes are on `main`. `_Domain`, `cut(..., first)`, `DNode.source`,
   `Diagram`, `as_json`, `graph_map.js`'s `RADII`/`radiusFor`/`nodeRadius`/`wrapLabel`/`labelBox`, and `graph.js`'s
   `panelActions`/`showPanel`/`domainQuery` exist as read at `853eef36a51f`.
2. In a domain answer, only an entity (a `table`, a `state` or an entity `symbol`) has a non-empty `DNode.source`
   (`orm`, `schema` or `state`). Code, entry points and docs have `source == ""`. The map uses that to tell a Domain
   entity from every other node, so it needs no view argument.
3. With no target, every entity is at layer 0, so `graph_diagram.build`'s own cap keeps every entity that `cut` kept
   (`max(max_nodes, roots)`). The walk's `cut` is the cap that matters for "(all entities)".
4. The `python` fixture pack has the graph off, so the golden `explain` files cannot change.

## Design

### 1. The walk (`graph_walk.py`)

```python
@dataclass(frozen=True)
class DNode:
    ...
    uses: int = 0  # domain only: an entity's _Domain.count (distinct places that read or write it), else 0

def cut(nodes, edges, max_nodes, first=(), weight: Mapping[str, int] | None = None) -> ...
    # degree[key] = sum of edge counts (as today) + weight.get(key, 0); module's call passes no weight
```

- `domain` stops emitting `more:<entity>` nodes and their `stores` edges (the `else` branch at `:1756-1761`).
- Every drawn entity, the target included (D4), gets `uses=walk.count(key)`. `_Domain.count` is unchanged: it reads only
  the edges `_Domain` already loaded. Only the target runs `walk.code` and the in-walk, as today.
- `domain` passes `weight={key: uses}` for the entities to `cut` (D2). With a target, `first` is unchanged: the target,
  its `has` neighbours, its code. Without one, the ranking is `has` degree plus `uses`, then key, which is what the count
  node's `stores` edge (`count=n`) gave the entity before, minus the slot the count node itself took.
- The target's code nodes, their `stores` edges, the entry points and their `reaches` edges are unchanged.
- The docstrings of `domain` and `DNode` drop "count node" and describe `uses`.

### 2. The diagram (`graph_diagram.py`)

- `as_json` adds `"uses": n.uses` to every node (additive, `0` for every node but a Domain entity with code). The
  `label` key stays the cleaned name (D1).
- `mermaid`'s `line(n)` appends the mark ` (used in N places)`, or ` (used in 1 place)`, when `n.uses > 0`, cutting the
  name to leave it room exactly as `_flow_label` does: `clean(n.label, 80 - len(mark)) + mark`. The mark is fixed text and
  a whole number. Mermaid stays one line per node, with no HTML, `<br>` or markdown string (D1).
- `build` copies `uses` through (`replace` keeps every field). Nothing else in `build` changes.

So `graph diagram domain` (Mermaid) shows the mark, and `graph diagram domain --json`, `GET /api/graph?view=domain` and
the MCP `graph_diagram` tool (which answers JSON) carry `uses`.

### 3. The map (`dashboard_ui/graph_map.js`)

- `nodeRadius(node)`: a node with a non-empty `source` (a Domain entity, Assumption 2) is sized by
  `radiusFor(node.uses)` instead of `radiusFor(node.degree)` (D3: 0-2 → 8, 3-6 → 12, 7 or more → 16). Repo nodes and every
  other node keep today's rule.
- A new pure `usesLine(node)` returns `"used in N places"`, `"used in 1 place"`, or `""` when `uses` is not a positive
  whole number. The node's drawing appends it as its own `svgText` line under `wrapLabel(mapLabel(node))`'s lines, set as
  text, and `labelBox` counts it in the label's height and width, so the layout leaves room for it. "Download SVG" draws
  the same line.

### 4. The details panel (`dashboard_ui/graph.js`)

- `showPanel` shows a muted line "Used in N places" (or "Used in 1 place") for a node with `uses > 0`, read from the node
  in the answer it holds (D5), in both its first paint and the repaint after `/api/graph/node` answers. A node with
  `uses == 0` shows no line, as its label has none.
- `panelActions` adds **Show the N places** (or "Show the 1 place") for a Domain entity with `uses > 0` that is not the
  answer's target (D4), and whose key is a row of the Entity list the page holds (`graphUi.lists.entities`), since
  `domainQuery` drops any other target (D6). Its `go` is `{ view: "domain", target: <key> }`: the same as picking the
  entity in the Entity picker, opening `#/graph/domain?...&target=<key>`, which draws the target's code nodes up to the
  cap. "Copy key" and "Expand" stay as today.
- The `more` and `call` rule at `:483` stays: the Domain view no longer draws `more` nodes per entity, but other views'
  "and N more" and cluster counts still do (issue "Out of scope").

### 5. Docs, changelog and version

- `docs/agentflow-issue-131-proposal.md`: a new numbered entry at the end of its "Amendments" list, "**Count nodes
  replaced** (issue #149)", that says Amendment 3's count nodes and §5's "Count nodes" bullet are replaced by this spec's
  `uses` (the count on the entity, its label line and radius, and "Show the N places"). The earlier text is not edited,
  so the record stays readable (the K9 proposal's Decision 49 rule).
- `docs/agentflow-playbook.md` §18 "The domain map and the schema reader (K9e)" (`:1798`): the sentence "Every other
  entity shows its code only as one `N code` node" becomes one that says each entity carries "used in N places", is
  drawn larger with more uses, and that "Show the N places" draws that entity's code.
- `CLAUDE.md`'s K9e paragraph: "one `N code` count node for every other entity" becomes "every drawn entity carries
  `uses` (`_Domain.count`), shown as a ` (used in N places)` mark in Mermaid and a label line on the map".
- `CHANGELOG.md`: one `Changed` line under `## [Unreleased]`, and the version bump CLAUDE.md requires for every PR.

No new config key, no store node or edge kind, no prompt text and no PR text. No engine prompt changes, so no
`pack_fix.py` `Retired` entry.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_domain_k9e.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow graph diagram domain            # on an indexed repository: no "N code" node, " (used in N places)" marks
```

## Project structure

| File | Change |
|---|---|
| `agentflow/graph_walk.py` | `DNode.uses`; `cut(..., weight=)`; `domain` drops count nodes, sets `uses`, passes the weight |
| `agentflow/graph_diagram.py` | `as_json` `uses`; `mermaid` mark |
| `agentflow/dashboard_ui/graph_map.js` | `nodeRadius` by `uses` for entities; `usesLine`; drawing and `labelBox` |
| `agentflow/dashboard_ui/graph.js` | panel line; "Show the N places" in `panelActions` |
| `agentflow/tests/test_graph_domain_k9e.py` | count-node cases (`:310`, `:321`) become `uses` cases; the cut case |
| `agentflow/tests/test_graph_diagram.py` | `:601` becomes the `uses` JSON key and the Mermaid mark |
| `agentflow/tests/test_graph_view.py` | `view=domain` answer carries `uses` |
| `agentflow/tests/test_dashboard_js.py` | `nodeRadius`, `usesLine`, `labelBox`, `panelActions`, the `innerHTML` scan |
| `docs/agentflow-issue-131-proposal.md`, `docs/agentflow-playbook.md`, `CLAUDE.md`, `CHANGELOG.md` | §5 above |
| `pyproject.toml`, `agentflow/pack.py` | the version bump |

## Testing strategy

pytest, in the files above, on fixture stores built in the tests (no model, no network). `test_dashboard_js.py` runs
the pure JS functions through its existing Node harness.

- **Walk.** "(all entities)" on the K9e fixture: no node of kind `more`, no `more:` key, no `stores` edge whose source is
  not a code node; each entity's `uses` equals `_Domain.count(key)`; an entity with no code has `uses == 0`. With a
  target: its code nodes, `stores` and `reaches` edges equal today's; the target and its `has` neighbours carry `uses`.
- **Cut.** A store with more entities than the cap: the kept set with `max_nodes=k` holds more entities than the
  count-node version did (no slot goes to a count node), and a heavily used entity with no `has` edge outranks an unused one with one
  `has` edge. `module`'s cut is unchanged (its existing tests stay byte for byte).
- **Diagram.** `as_json` has `uses` on every node; `label` is the name. `mermaid` writes `["Order (used in 3 places)"]`,
  `["Order (used in 1 place)"]`, and the plain name for 0; a long name is cut so the whole line is at most 80 characters
  and ends in the mark.
- **View.** `GET /api/graph?view=domain` returns `uses` (0 and N cases), and no `more` node per entity.
- **Map and panel.** `nodeRadius` for an entity with `uses` 0, 3, 7 against `RADII`, and a non-entity with the same
  `uses` keeps its degree rule; `usesLine` for 0, 1, N and a non-number; `labelBox` grows by a line when `uses > 0`;
  `panelActions` offers "Show the N places" only for a listed, non-target entity with `uses > 0`, and its `go` is
  `{view: "domain", target: key}`. The `innerHTML` scan still passes.

## Boundaries

- **Always:** build every label through `graph_diagram.clean` and set every map and panel text with `textContent`; keep
  `_Domain.count` reading only the edges `_Domain` loaded; run `uvx ruff@0.17.4 check .`; bump the version.
- **Ask first:** changing `cut` for `module`, a new config key, a store node or edge kind, or any change to other views'
  `more` nodes.
- **Never:** run the in-walk for an entity that is not the target; edit the golden `explain` files; put HTML, `<br>` or a
  Mermaid markdown string into a label; read `uses` from the server's node route.

## Success criteria

1. `graph diagram domain` with no target draws no `more:<entity>` node and no `stores` edge from a count node, and each
   entity with code has the mark ` (used in N places)` (` (used in 1 place)` for one), where N equals `_Domain.count`.
2. `GET /api/graph?view=domain` (and `--json`, and MCP `graph_diagram`) returns `uses` on each entity node: `0` for an
   entity with no code, and the same N as the mark otherwise. Every other node carries `uses: 0`.
3. With a target, the target's code nodes and `reaches` edges are unchanged, and the target and its neighbours carry
   `uses` with no count nodes.
4. On the dashboard, in the Domain view only, an entity with more uses is drawn at least as large as one with fewer
   (`radiusFor(uses)`), and its label shows "used in N places" as its own line.
5. Clicking an entity with `uses > 0` shows "Used in N places". If it is not the target and the Entity list holds it,
   the panel offers **Show the N places**, which opens `#/graph/domain?...&target=<entity>` and draws its N code nodes
   (up to the cap). An entity with `uses == 0`, and the target, has no such action.
6. With the same cap, "(all entities)" keeps more entities than before on a store where the cap was hit, and ranks them
   by `has` degree plus `uses`.
7. The tests in "Project structure" are updated for the new shape, the `innerHTML` scan passes, and
   `uvx ruff@0.17.4 check .` passes.
8. The K9e proposal's new amendment, the playbook §18 sentence, the `CLAUDE.md` K9e sentence, a `CHANGELOG.md` `Changed`
   line and the version bump land in the same change.

## Out of scope (deferred)

- Expanding several entities' code in place on one map: "Show the N places" changes the target and merges no answers.
- Counting entry points (routes, screens, messages) per entity in "(all entities)": it needs the in-walk for every
  entity, which Amendment 3 avoided on purpose.
- Other map readability work from #139 (label wrapping, chip placement, layered grid).
- The `more` kind in other views (the "and N more" node, the cluster counts).
- Showing `uses` outside the Domain view, or through `/api/graph/node` (D5).

## Decisions

1. **The count travels as data, not label text** (q1, A). The JSON `label` is the entity's name; `uses` carries N. The
   map draws its own line, and Mermaid appends ` (used in N places)` as a K9b-style mark with the name cut to leave room.
   Rejected: putting the mark into `label` everywhere (`wrapLabel` would split it mid-phrase), and a Mermaid markdown
   string (Mermaid output allows no markup).
2. **The cut ranks by `has` degree plus `uses`** (q2, A), through a `weight` argument to `cut`, so the most-used entities
   survive as they did when the count node's edge carried N. Rejected: `has` only (a heavily used, unrelated entity is
   cut first), and `uses` first.
3. **The radius uses `radiusFor`'s steps** (q3, A): 0-2 → 8, 3-6 → 12, 7 or more → 16, for Domain entities only.
   Rejected: wider fixed steps, and thirds of the answer's largest `uses`.
4. **The target carries `uses` but no action** (q4, A). Its places are already drawn; its neighbours get the action.
5. **The panel reads `uses` from the map answer** (q5, A). `/api/graph/node` is unchanged, so a click loads no `stores`
   edges.
6. **The action needs a listed entity.** "Show the N places" is offered only when the Entity list the page holds has the
   node's key, because `domainQuery` sends only a target its list holds (K9v's rule "a value is used only if its list
   holds it"). This spec's own call, following that existing rule.
7. **A zero count shows nothing.** An entity with `uses == 0` gets no label line, no panel line and no action, as the
   issue says for the label. This spec's own call, for consistency.

## Open Questions

None. The five questions the issue left open were answered as recommended (D1 to D5); D6 and D7 follow existing rules.

## Next step

After approval: `writing-plans`, writing `docs/plans/2026-12-09-issue-149-domain-entity-uses.md`. No file on
`overlays.security.when_paths` changes, but the plan keeps the label rules (`clean`, `textContent`) as explicit checks.
