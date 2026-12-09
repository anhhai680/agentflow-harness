# Issue 148: the Workspace view counts distinct links per grain, with a role and a language badge per repository. Implementation plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The Graph tab's `repos` view labels each edge with distinct counts per grain, colours each repository by a fixed
engine-side role, and draws a language badge in each repository circle.

**Architecture:** `graph_walk.link_unit` is the one rule for what a link row counts as. `repos()` and
`graph_view._repo_attrs` both use it, so the label, `count`, the new `DEdge.grains`/edge `grains` key and
`links_<grain>` agree. `graph_choices.aggregate` reads one more integer-only bucket count of route nodes from each
sibling store, and the pure `graph_choices.role()` turns an `Aggregate` plus "imported" into a role. `graph_map.js`
builds the `×`/`·` chip text, the role colours and legend, and the badge from fixed tables only.

**Tech Stack:** Python 3.12 stdlib + SQLite (engine), vanilla JS in `agentflow/dashboard_ui/` (tested under `node` by
`test_dashboard_js.py`), pytest.

**Spec:** `docs/agentflow-issue-148-proposal.md` (§1 to §5, Decisions 1 to 7, Amendment 1).

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No project strings in the engine (`test_portability.py`).
- No config key, store node kind, edge kind, route, route parameter or CLI command is added.
- `graph_diagram.clean` is unchanged: no `×`, `·` or other character is added to its allow-list. The server label is ASCII: `module x400, package x1`.
- Count only rows that pass `graph_impact.safe_row`, have `row.provider in links.repos` and `row.consumer != row.provider` (today's filter).
- A sibling store is read only through `graph_workspace.open_linked`, under `graph_view._bound`, only by `graph_choices.aggregate`, integers only.
- The role rule is pure, fixed, in the engine: `ROLES = ("service", "web", "library", "contracts", "deploy")`, precedence exactly as spec §3 rules 1 to 7.
- JS text for roles, badges, grain names and glyphs comes only from fixed tables in `graph_map.js`, set with `textContent`/text nodes; never `innerHTML` or a relative.
- Mermaid of every view other than `repos` is byte-identical; outside `repos`, JSON answers differ only by `"grains": {}` on each edge.
- The golden files `agentflow/tests/fixtures/explain/*.txt` never change.
- `uvx ruff@0.17.4 check .` prints `All checks passed!` before each commit.

## Review Focus

1. **Prototype names from the server** (`attrs.language` = `"constructor"`/`"__proto__"`, `attrs.role` = `"toString"`): no badge, `no role`. Test in Task 5.
2. **Hostile `grains` values** (`{"module": "400"}`, `{"module": 1.5}`, `{"module": 0}`, `{"__proto__": 3}`, `grains` an array or `null`): skipped, falling back to `label` when nothing is left. Test in Task 5.
3. **A route whose `files` row is missing** (LEFT JOIN gives NULL `lang`): counted in the `server` bucket, never raises. Test in Task 3.
4. **A readable but empty or markdown-only sibling store** (0 files, or only markdown): role `""`, never `deploy`. Test in Task 3.
5. **Six grains with five-digit counts**: the server label is cut at 80 characters by `clean`, while edge `grains` stays exact. Test in Task 2.

---

## File Structure

No new file or package. Each file keeps its role:

| File | Change | Imported by |
|---|---|---|
| `agentflow/graph_walk.py` | `link_unit(row)`; `DEdge.grains`; `repos()` counts per grain | `graph_view`, `graph_diagram` |
| `agentflow/graph_diagram.py` | `REPO_ATTRS` gains `role`; `as_json` edges gain `grains` | `graph_view`, `flow`, `graph_mcp` |
| `agentflow/graph_choices.py` | `Aggregate` gains 5 fields; bucket query; `ROLES`, `CONTRACT_LANGS`, `NOT_CODE`, `role()` | `graph_view` |
| `agentflow/graph_view.py` | `_repo_attrs`: `role`, `imported`, distinct `links_<grain>` | `dashboard` |
| `agentflow/dashboard_ui/graph_map.js` | tables, helpers, chips, colours, legend, `visibleIds`, badge, export CSS | `graph.js` (loaded after it) |
| `agentflow/dashboard_ui/graph.js` | `attrRows` gains the Role row | page |
| `agentflow/dashboard.html` | `.graph-node text.graph-badge` style (light and dark) | page |

---

### Task 1: Distinct per-grain counts on `repos` edges

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_walk.py` (`DEdge` at :72, `repos` at :1781)
- Test: `agentflow/tests/test_graph_walk.py`; fix the old-label pin in `agentflow/tests/test_graph_workspace.py:1383` (`"http"` becomes `"http x1"`) and any other test the run below shows pinning the old grains-only label.

**Interfaces:**
- Produces: `link_unit(row: graph_link.Row) -> tuple[str, str, str]` in `graph_walk.py`; `DEdge.grains: tuple[tuple[str, int], ...] = ()`, declared after `evidence`.
- Produces: a `repos` edge has `label` `"module x400, package x1"`, `count` 401, `grains` `(("module", 400), ("package", 1))`.

- [x] **Step 1: Write the failing tests** in `test_graph_walk.py`, reusing the `repo()`/`Row(...)` builders of the existing repos tests (:532 to :568):

```python
def test_link_unit_per_grain():
    r = lambda grain, key="k": Row("lib", "lib/p", "lib/pyproject.toml", key, grain, "app", "app/a.py", 3, "exact")
    assert graph_walk.link_unit(r("http", "http:GET:/x")) == ("route", "lib", "http:GET:/x")
    assert graph_walk.link_unit(r("grpc")) == ("route", "lib", "k") and graph_walk.link_unit(r("message"))[0] == "route"
    assert graph_walk.link_unit(r("module")) == ("file", "app", "app/a.py")
    assert graph_walk.link_unit(r("package")) == ("key", "lib", "k") and graph_walk.link_unit(r("proto"))[0] == "key"

def test_repos_counts_distinct_things_per_grain():
    # 1023 module rows from 400 consumer files (consumer_path f"app/m{i % 400}.py", distinct keys) + 1 package row
    ...
    (edge,) = sub.edges
    assert edge.label == "module x400, package x1" and edge.count == 401
    assert edge.grains == (("module", 400), ("package", 1))

def test_repos_http_counts_provider_routes_not_call_sites():
    # 50 http rows, consumer_path f"app/c{i}.py", key f"http:GET:/r{i % 9}"
    ...
    assert (edge.label, edge.count, edge.grains) == ("http x9", 9, (("http", 9),))

def test_repos_unsafe_and_self_rows_count_nowhere():
    # one row failing safe_row (e.g. grain "bogus") and one with consumer == provider beside one good module row
    ...
    assert [(e.label, e.count) for e in sub.edges] == [("module x1", 1)]
```

Also assert every non-`repos` walk's edges keep `grains == ()` (one existing module/flow walk test gains `assert all(e.grains == () for e in sub.edges)`).

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py --import-mode=prepend -q -k "link_unit or repos"`
Expected: FAIL (`link_unit` not defined, labels without counts).

- [x] **Step 3: Implement** `link_unit` (spec §1's three cases; reads only `grain`, `provider`, `consumer`, `consumer_path`, `key`; never raises), `DEdge.grains`, and in `repos` collect `per_grain: dict[str, set]` per pair (keep the heuristic-AND and the `gated` flag). Build `label = clean(", ".join(f"{g} x{len(u)}" for g, u in sorted(per_grain.items())))`, `count = sum(len(u) ...)`, `grains = tuple(sorted((g, len(u)) for g, u in per_grain.items()))`. In the docstring, replace "(no counts)" with the counting rule.

- [x] **Step 4: Run the tests again**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` prints `All checks passed!`.

- [x] **Step 5: Commit** (the runner commits in a run): `Count distinct link units per grain on the repos view's edges`

---

### Task 2: `grains` on every JSON edge and `role` in a repo node's attrs

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/graph_diagram.py` (`REPO_ATTRS` :32, `as_json` edges :383)
- Test: `agentflow/tests/test_graph_diagram.py` (add `"grains": {}` after `"count"` in the exact edge dicts at :344 and :449)

**Interfaces:**
- Consumes: `DEdge.grains` (Task 1).
- Produces: each edge dict in `as_json` has `"grains": {name: int}` placed after `"count"`. `REPO_ATTRS` ends with `"role"`, a string attr cleaned to 80 characters, `""` when missing or not a string.

- [x] **Step 1: Write the failing tests**

```python
def test_as_json_edge_grains_only_known_names_and_positive_ints():
    # a Diagram built from a repos Subgraph whose DEdge has
    # grains=(("bogus", 3), ("http", 0), ("module", 400), ("package", True), ("proto", 2))
    assert edge["grains"] == {"module": 400, "proto": 2}
    assert list(edge) == ["src", "dst", "label", "dashed", "kind", "count", "grains", "cycle", "proposed"]

def test_as_json_grains_empty_outside_repos():  # a module diagram: every edge has grains == {}

def test_repos_label_cut_at_80_while_grains_exact():  # Review Focus 5
    # six grains, each with a five-digit count: len(edge["label"]) <= 80 and edge["grains"] holds all six exact values

def test_repo_attrs_role_is_cleaned_string():
    # attrs {"repo:a": {"role": "service"}} -> "service"; {"role": 7} -> ""; missing -> ""; "x" * 200 -> len 80
```

Keep or extend the existing check that the Mermaid of `module`, `flow` and `trace` is unchanged (the golden-string tests at :207 and :505 must pass untouched).

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py --import-mode=prepend -q`
Expected: FAIL (no `grains` key, `role` not in attrs).

- [x] **Step 3: Implement.** Append `"role"` to `REPO_ATTRS`, keeping it out of `_INT_ATTRS` and `_BOOL_ATTRS`. In `as_json`, add `"grains": {g: n for g, n in sorted(e.grains) if g in graph_links.GRAINS and type(n) is int and n >= 1}` after `"count"`. Import `graph_links` only if it isn't imported yet, and check for an import cycle. `replace(e, label=...)` at :262 already carries `grains` through.

- [x] **Step 4: Run the tests again**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_mcp.py --import-mode=prepend -q`
Expected: PASS. Then run ruff.

- [x] **Step 5: Commit:** `Add the grains object to every diagram edge and role to repo attrs`

---

### Task 3: The route-bucket aggregate and the role rule (security-sensitive: sibling store is hostile input)

**Depends on:** none

Plan and review this task with the `security-and-hardening` skill (spec Amendment 1).

**Files:**
- Modify: `agentflow/graph_choices.py` (`Aggregate` :58, `aggregate` :75, module docstring "three" becomes "four")
- Test: `agentflow/tests/test_graph_choices.py` (reuse `make`, `route`, `file_node`)

**Interfaces:**
- Produces: `Aggregate` gains, after `indexed_on`, `readable: bool = False`, `server_routes: int = 0`, `screen_routes: int = 0`, `manifests: int = 0`, `markdown: int = 0`. `EMPTY` is unchanged and so has `readable=False`.
- Produces: `ROLES = ("service", "web", "library", "contracts", "deploy")`, `CONTRACT_LANGS = ("openapi", "proto")`, `NOT_CODE = IGNORED_LANGS + CONTRACT_LANGS + ("schema",)`, `role(agg: Aggregate, imported: bool) -> str` (a `ROLES` value or `""`, pure, never raises).

- [x] **Step 1: Write the failing tests**

```python
def test_aggregate_buckets_routes_by_screen_contract_server(store):
    # routes: a.py http:GET:/a, a.py grpc:x.S/M, a.py msg:orders, web.tsx screen:/home,
    #         api.yaml (lang openapi) http:GET:/a, svc.proto (lang proto) grpc:x.S/M,
    #         orphan.py route with NO files row (Review Focus 3), and one model-trust route
    # files also hold README.md markdown and pyproject.toml manifest
    assert (agg.server_routes, agg.screen_routes, agg.manifests, agg.markdown, agg.readable) == (4, 1, 1, 1, True)

def test_aggregate_skips_hostile_bucket_rows(store):
    # wrap the real connection: for the statement containing "AS bucket" return
    # [("server", "9"), ("evil", 4), ("screen", -1), ("screen", True), ("server", 2)]
    assert (agg.server_routes, agg.screen_routes, agg.readable) == (2, 0, True)

def test_role_rules_in_order():
    A = lambda **kw: dataclasses.replace(graph_choices.EMPTY, readable=True, **kw)
    assert graph_choices.role(graph_choices.EMPTY, True) == ""                                         # rule 1
    assert graph_choices.role(A(langs=(("openapi", 2),), files=2), False) == "contracts"               # rule 2
    assert graph_choices.role(A(langs=(("tsx", 9),), server_routes=2, screen_routes=3), False) == "web"
    assert graph_choices.role(A(langs=(("tsx", 9),), server_routes=3, screen_routes=3), False) == "service"  # tie
    assert graph_choices.role(A(langs=(("tsx", 6), ("javascript", 4)), files=10), False) == "web"      # 2*tsx > code
    assert graph_choices.role(A(langs=(("tsx", 5), ("javascript", 5)), files=10), False) == ""         # not more than half
    assert graph_choices.role(A(langs=(("tsx", 9), ("openapi", 1)), screen_routes=1), False) == "web"  # vendored openapi.yaml
    assert graph_choices.role(A(langs=(("csharp", 9),), server_routes=1), False) == "service"
    assert graph_choices.role(A(langs=(("python", 9),)), True) == "library"
    assert graph_choices.role(A(files=3, manifests=2, markdown=1), False) == "deploy"
    assert graph_choices.role(A(files=2, markdown=2), False) == ""                                     # markdown only
    assert graph_choices.role(A(), False) == ""                                                        # Review Focus 4
    assert graph_choices.role(A(langs=(("python", 9),)), False) == ""                                  # CLI tool, not imported
    assert not graph_choices.EMPTY.readable                                                            # a failed read
```

`test_aggregate_of_a_broken_store_is_empty` keeps asserting `== EMPTY`. `test_aggregate_reads_only_three_tables` must still pass unchanged (`seen <= {"files", "nodes", "meta"}`).

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py --import-mode=prepend -q`
Expected: FAIL (`Aggregate` has no `server_routes`, `role` not defined).

- [x] **Step 3: Implement.** In `aggregate`, run the spec §3 SQL exactly (with `LIMIT 3`) inside the same `try`. Keep a row only when `bucket in ("server", "screen", "contract")` and `type(n) is int and n >= 0`. Keep `server` and `screen`, and drop `contract`. Take `manifests = counts.get("manifest", 0)` and `markdown = counts.get("markdown", 0)` from the existing `counts` dict, and return with `readable=True`. Any failure still returns `EMPTY`. Write `role` per spec §3 rules 1 to 7, with `code`, `tsx` and `contract_files` computed from `agg.langs` as the spec says. Update the docstrings ("four queries"). Security checks: the query returns only the SQL `CASE` literals and `COUNT(*)`, so no node text is read; the result is bounded by `LIMIT 3`; every value is type-checked; it runs under the caller's existing `_bound` progress handler.

- [x] **Step 4: Run the tests again**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_choices.py --import-mode=prepend -q`
Expected: PASS. Then run ruff.

- [x] **Step 5: Commit:** `Read route buckets in the sibling aggregate and add the fixed repository role rule`

---

### Task 4: `_repo_attrs` sends the role and distinct `links_<grain>`

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `agentflow/graph_view.py` (`_repo_attrs` :292, `_aggregates` docstring :285 "three" becomes "four")
- Test: `agentflow/tests/test_graph_view.py`

**Interfaces:**
- Consumes: `graph_walk.link_unit` (Task 1), `REPO_ATTRS` `role` (Task 2), `graph_choices.role` and the `Aggregate` fields (Task 3).
- Produces: `_repo_attrs(links, members, aggs) -> dict[str, dict]` (same signature). Each value also holds `"role": str`, and its `links_<grain>` values are distinct-unit counts.

- [x] **Step 1: Write the failing tests.** Call `graph_view._repo_attrs` directly with a hand-made `graph_links.LinkSet` (built as in `test_graph_walk.py:532`), `Member`s and `Aggregate`s made with `dataclasses.replace(graph_choices.EMPTY, readable=True, ...)`:

```python
def test_a_repository_with_routes_is_service():   # server_routes=3 -> attrs["repo:api"]["role"] == "service"
def test_a_repository_with_only_screens_is_web():  # screen_routes=4, server_routes=0 -> "web"
def test_a_repository_others_import_is_library():  # a module row lib<-app, lib has no routes -> "library"; app (python, no routes, not imported) -> ""
def test_a_repository_of_only_manifests_is_deploy():  # files=2, manifests=2 -> "deploy"
def test_an_http_row_does_not_make_a_provider_imported():  # only an http row lib<-app, lib no routes -> "" not "library"
def test_links_per_grain_are_distinct_counts():
    # 6 module rows from 2 app files + 3 http rows to 1 provider key
    assert attrs["repo:app"]["links_module"] == 2 and attrs["repo:lib"]["links_module"] == 2
    assert attrs["repo:lib"]["links_http"] == 1
```

Extend `test_repo_attrs_are_flat_and_use_the_member_id` (:551) to expect the `role` key. The existing `test_a_share_none_sibling_is_never_opened`/`test_a_corrupt_or_slow_sibling_gives_zeros` must keep passing, and the corrupt sibling now also has `role == ""`.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py --import-mode=prepend -q -k "repo_attrs or role or service or web or library or deploy or imported or distinct or sibling"`
Expected: FAIL (no `role`, row counts).

- [x] **Step 3: Implement.** Over the same filtered rows, collect `units: dict[tuple[str, str], set]` keyed `(side, grain)` and filled with `link_unit(r)` for both sides, plus `imported: set[str]` of `r.provider` for grain `module` or `package`. Send `links_<grain> = len(units.get((member.id, grain), ()))` and `"role": graph_choices.role(agg, member.id in imported)`. Update the docstring.

- [x] **Step 4: Run the tests again**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_view.py agentflow/tests/test_dashboard.py --import-mode=prepend -q`
Expected: PASS. Then run ruff.

- [x] **Step 5: Commit:** `Send each repository's role and distinct link counts on the repos view`

---

### Task 5: The map's counted chips, role colours and legend, the badge, and the panel's Role row

**Depends on:** none (the JS tests use hand-made answers in the shape that Tasks 2 and 4 produce)

**Files:**
- Modify: `agentflow/dashboard_ui/graph_map.js` (tables near `KIND_ORDER` :54; `bundleEdges` :340; `colourKey` :397; `visibleIds` :422; `mapClassFor` :517; `MAP_EXPORT_CSS` :629; `nodeGroup` :825; `drawLegend` :876)
- Modify: `agentflow/dashboard_ui/graph.js` (`attrRows` :417)
- Modify: `agentflow/dashboard.html` (beside `.graph-dot` :509, and in the dark-mode block)
- Test: `agentflow/tests/test_dashboard_js.py` (update the `attrRows` expectations at :3194 and :3197)

**Interfaces:**
- Produces (`graph_map.js`): `GRAIN_NAMES`, `ROLE_ORDER`, `NO_ROLE = "no role"`, `LANG_BADGES`, exactly as spec §4. Also `edgeChipText(edge) -> string`, `roleKey(node) -> string`, `repoBadge(node) -> string`, and the widened `colourKey`, `mapClassFor` and `visibleIds` (same signatures).

- [x] **Step 1: Write the failing tests** (with `js(GM, ...)`, and `GRAPH_DOM` + `drawGraph` + `walkAll` for drawing):

```python
def test_edge_chip_text_from_grains():
    got = js(GM, "args.map(edgeChipText)", [
        {"label": "module x400, package x1", "grains": {"package": 1, "module": 400}},
        {"label": "http x9", "grains": {"http": 9, "bogus": 2, "grpc": 1.5, "proto": "3", "message": 0}},
        {"label": "fallback", "grains": {"__proto__": 3}}, {"label": "arr", "grains": [1]},
        {"label": "nul", "grains": None}, {"label": "imports"}])
    assert got == ["module ×400 · package ×1", "http ×9", "fallback", "arr", "nul", "imports"]
    # bundleEdges' chip label uses it, and a dashed chip in a solid bundle keeps the "~ " mark

def test_role_key_colour_and_class():
    # roles service..deploy -> colourKey(n, "kind") == role and mapClassFor("kind", role, []) == MAP_CLASSES[i];
    # role "", "toString", 7, missing -> "no role" -> "graph-c-none"; a non-repo node keeps its kind; a sibling node keeps "link"

def test_repo_badge_from_fixed_table():
    # csharp C#, typescript TS, tsx TS, javascript JS, python Py, go Go, java Jv;
    # "rust", "", "constructor", "__proto__" -> ""; a "file" node with attrs.language "python" -> ""

def test_hiding_a_role_hides_only_those_repositories():
    # visibleIds(answer, ["service"]) leaves out only repo nodes whose roleKey is service; ["no role"] hides the no-role ones

def test_repos_legend_lists_roles_in_order_and_draws_badges():
    # drawGraph on a repos answer with roles web, "", service, web and languages csharp, rust, ...
    # legend texts == ["service", "web", "no role"]; every badge text node has class graph-badge and its
    # text is from LANG_BADGES; the rust node has none
```

Update `attrRows` expectations: `[["Role", "service"], ["Language", "csharp"], ...]` and the bare repo
`[["Role", "no role"], ["Pack", "no, read from git"], ["Links", "none"]]`. The existing `innerHTML` scan test (:3117) must pass unchanged.

- [x] **Step 2: Run them to see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q -k "graph or map or attr or chip or role or badge or legend"`
Expected: FAIL (`edgeChipText` not defined).

- [x] **Step 3: Implement in `graph_map.js`.**
  - `edgeChipText`: when `grains` is a non-null, non-array object, take each `GRAIN_NAMES` entry that is an own property with `Number.isInteger(n) && n > 0` as `name + " ×" + String(n)` and join with `" · "`. If nothing is left, return `String(edge.label || "")`. `bundleEdges` sets the chip `label: edgeChipText(e)`.
  - `roleKey`: `attrs.role` when it is an own property, a string, and in `ROLE_ORDER`; else `NO_ROLE`. `repoBadge`: `""` unless `node.kind === "repo"` and `attrs.language` is an own property of `LANG_BADGES` (`Object.prototype.hasOwnProperty.call`).
  - `colourKey`, "kind" mode: return `roleKey(node)` for `node.kind === "repo" && !node.repo`, before the existing return.
  - `mapClassFor`, "kind" mode: after `KIND_ORDER`, try `ROLE_ORDER.indexOf(key)`. `NO_ROLE` falls through to `MAP_NO_COLOUR`.
  - `visibleIds`: also hide a node with `kind === "repo" && !nd.repo && hidden.has(roleKey(nd))`.
  - `drawLegend`, "kind" mode: list the distinct kinds of every node except own repo nodes, then `[...ROLE_ORDER, NO_ROLE]` filtered to the role keys present.
  - `nodeGroup`: when `repoBadge(nd)` is non-empty, append `svgText(0, 3, badge)` with class `graph-badge`, after the dot and before the label lines.
  - `MAP_EXPORT_CSS`: add `.graph-node text.graph-badge{font:700 8px sans-serif;fill:#ffffff;stroke:#1f2328;stroke-width:2px;paint-order:stroke;text-anchor:middle;pointer-events:none}`.

  The badge is 8px bold, white with a 2px dark outline, so it reads over every palette colour and the neutral grey. Two characters fit inside `REPO_R_MIN` (10, so 20px across). The selector must be `.graph-node text.graph-badge` to win over `.graph-node text`.
  - `dashboard.html`: add the same rule. In the dark-mode block keep a white fill with a `#0d1117` outline.
  - `graph.js` `attrRows`: for a repo node, the first row is `["Role", roleKey(node)]`.

- [x] **Step 4: Run the tests again**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS. Then run ruff.

- [x] **Step 5: Commit:** `Draw counted chips, role colours and legend, and language badges on the workspace map`

---

### Task 6: Docs, changelog and version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5

**Files:**
- Modify: `docs/agentflow-issue-118-proposal.md`: §2 (:141, `repo` attrs gain `role`, `links_<grain>` are distinct counts, edges gain `grains`), §4 (:299, chips from `grains`, role colours, the badge), and a new numbered entry at the end of `## Amendments` (:691) naming issue-148's Amendment 1 to Decision 9.
- Modify: `docs/agentflow-playbook.md:1778` (**The map.** paragraph): one sentence each on the counted chips, the roles and their rule, and the badge.
- Modify: `ARCHITECTURES.md` and `CLAUDE.md`: in the K9v paragraph, add one clause naming the role (`graph_choices.role`) and the distinct counts (`graph_walk.link_unit`).
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`

- [ ] **Step 1: Edit the docs** as listed. Read each section by `grep -n '^#'` and offset; never read a doc whole.
- [ ] **Step 2: Changelog.** Under `## [Unreleased]`, `Added`: repository roles and the "Colour by: kind" role legend, the language badge, and the edge `grains` key in `/api/graph`, `graph diagram --json` and the MCP `json` format. `Changed`: the `repos` edge label (dashboard, CLI and MCP Mermaid), its `count` and the `links_<grain>` attrs are distinct counts.
- [ ] **Step 3: Version bump.** Raise `pyproject.toml` `version` and `pack.ENGINE_VERSION` to the next minor past `main` (`3.56` becomes `3.57`, unless `main` has moved on). Rename `[Unreleased]` to `## [3.57] - 2026-12-09` and add a fresh empty `## [Unreleased]` above it. Leave `.agentflow/config.yaml`'s `version:` alone.
- [ ] **Step 4: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q`, expecting PASS. Then `bin/agentflow validate`, expecting `0 warnings`, and `uvx ruff@0.17.4 check .`, expecting `All checks passed!`.

- [ ] **Step 5: Commit:** `Document the workspace map's counts, roles and badges and release 3.57`
