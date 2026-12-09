# Spec: the Workspace view counts distinct links per grain and gives each repository a role and a language badge

Status: proposed

**Depends on:** none

Module `issue-148`, from GitHub issue #148 ("Graph tab Workspace view: count distinct links per type and give each
repository a role and language badge"). It changes the `repos` view that K9v built
(`docs/agentflow-issue-118-proposal.md`, status `proposed`, shipped): §2's `attrs` of a `repo` node and §4's map
component. K9v's walks, refusals, routes, layout and pickers stay as built except where this spec says otherwise.

The run's define step settled seven questions (the run's `questions.md`, each answered as recommended). They are
product decisions, recorded here as Decisions 1 to 7 and Amendment 1. In short: one more bounded integer-only
aggregate read of each sibling store (an amendment to K9v's Decision 9); the server's edge label stays ASCII and the
map draws the `×`/`·` glyphs from integers; a fixed role precedence; `web`'s language clause counts `tsx` only; a
repository no rule fits has no role; the edge's `count` and the `links_<grain>` attrs become distinct counts too; and
seven languages get a badge.

## Objective

On the Graph tab's Workspace (`repos`) view every node is kind `repo`, so "Colour by: kind" paints them one colour,
and nothing says what a repository is. Every edge is labelled with its grains only (`module, package`,
`agentflow/graph_walk.py:1804`), so a link with 1023 import sites looks like one with 1. #139 asked to "count distinct
things, not rows"; 3.56 dropped the counts instead.

After this change a developer reading the Workspace view sees:

- **How strong each link is, per grain:** an edge reads `module ×400 · package ×1` or `http ×9`, each count being
  distinct things (routes, files, keys), never rows.
- **What each repository is:** "Colour by: kind" colours a repository by a role worked out from the index
  (`service`, `web`, `library`, `contracts`, `deploy`, or no role), and the legend names the roles.
- **What it is written in:** a short language badge (`C#`, `TS`, `JS`, `Py`, `Go`, `Jv`) inside the circle.

The rule is fixed and lives in the engine; no model decides a role. No config key, store node kind or edge kind is
added. The users are developers on the dashboard with a workspace (`workspace.graph` on). Success is issue #148's
acceptance criteria (see "Success criteria").

## Assumptions

1. A route node's `name` is its key (`graph_resolve.route_key`): `http:<METHOD>:<template>`, `grpc:<path>`,
   `screen:<path>` or `msg:<name>`, and its `path` is the file it came from, whose `files.lang` says whether it is a
   contract (`openapi`, `proto`) or code.
2. `.jsx` files are indexed as `javascript` (`graph_select._LANGUAGES`), so JSX cannot be told from plain JS.
3. The index reads no Dockerfile, Helm chart, Kubernetes YAML or Terraform file. A "config only" repository is seen
   only through its `manifest` files (`pyproject.toml`, `package.json`, `go.mod`, …) and its markdown.
4. Every link row the view counts has already passed `graph_impact.safe_row`, between two repositories of the gated
   `LinkSet` (`graph_links.restricted`, then `http_gated`), as today.
5. `test_dashboard_js.py` runs the map's pure helpers under `node` with no DOM, and its `innerHTML` scan covers
   `graph.js` and `graph_map.js`.

## Design

### 1. Distinct counts per grain (`graph_walk.py`)

One pure helper says what one row counts as, so the edge label, the edge's `count` and the repository's
`links_<grain>` attrs agree (Decision 6):

```python
# graph_walk.py
def link_unit(row: graph_link.Row) -> tuple[str, str, str]  # the row type `graph_links` imports
    # http, grpc, message -> ("route", row.provider, row.key)          a provider route key
    # module               -> ("file", row.consumer, row.consumer_path)  a consumer file
    # package, proto       -> ("key", row.provider, row.key)            a key
```

`repos(links, declared)` keeps its signature and its one edge per `(consumer, provider)` pair, its dashed rule and its
`note`. For each pair it collects, per grain, the set of `link_unit`s of the pair's rows, and the edge becomes:

- `label`: `clean(", ".join(f"{grain} x{n}" for grain, n in sorted(per_grain)))`, for example
  `module x400, package x1`. ASCII only, through the existing cleaner, unchanged (Decision 2). The CLI's and MCP's
  Mermaid show this label.
- `count`: the sum of the per-grain distinct counts (401 in the example), so the line width and K9v's `degree` follow
  the label.
- `grains`: a new `DEdge` field, `tuple[tuple[str, int], ...]`, default `()`, the per-grain counts in grain-name
  order. Only `repos` fills it.

The docstring drops "no counts" and states the rule above.

### 2. The edge JSON (`graph_diagram.as_json`)

Every edge of every answer gains one additive key, `grains`: an object of grain name to integer, holding only names in
`graph_links.GRAINS` with an integer of 1 or more, and `{}` on every edge `repos` did not make. No other key changes.
The Mermaid text of every view other than `repos` is byte-identical.

```json
{"src": "n0", "dst": "n1", "label": "module x400, package x1", "dashed": false, "kind": "link", "count": 401,
 "grains": {"module": 400, "package": 1}, "cycle": false, "proposed": false}
```

### 3. A repository's role (`graph_choices.py`, `graph_view.py`)

**The data (Amendment 1).** `graph_choices.aggregate(conn)` gains one bounded query over the same connection, under the
same per-store clock (`graph_view._bound`) and the same failure rule (any failure gives `EMPTY`):

```sql
SELECT CASE WHEN substr(n.name, 1, 7) = 'screen:' THEN 'screen'
            WHEN f.lang IN ('openapi', 'proto') THEN 'contract'
            ELSE 'server' END AS bucket, COUNT(*)
FROM nodes n LEFT JOIN files f ON f.path = n.path
WHERE n.kind = 'route' AND n.trust != 'model'
GROUP BY bucket LIMIT 3
```

Only the three literal bucket names and non-negative integers are kept; any other value is skipped. No text of a
sibling's store is read. `Aggregate` gains, each with a default so `EMPTY` and existing callers keep working:

| Field | Meaning |
|---|---|
| `readable: bool` | `True` only when every query succeeded (`EMPTY` has `False`) |
| `server_routes: int` | route nodes with an `http:`, `grpc:` or `msg:` key from a code file (not `openapi`/`proto`) |
| `screen_routes: int` | route nodes with a `screen:` key |
| `manifests: int` | files of lang `manifest` |
| `markdown: int` | files of lang `markdown` |

The existing language query already returns the `manifest` and `markdown` groups, so these two need no new query.

**The rule.** A pure function in `graph_choices.py`:

```python
ROLES = ("service", "web", "library", "contracts", "deploy")  # the fixed order: the legend's and the colours'
CONTRACT_LANGS = ("openapi", "proto")
NOT_CODE = IGNORED_LANGS + CONTRACT_LANGS + ("schema",)  # every other language of graph_select.LANGUAGES is code
def role(agg: Aggregate, imported: bool) -> str  # a ROLES value, or ""
```

With `code` the files of code languages and `tsx` the files of lang `tsx`, the first rule that holds wins
(Decisions 3 to 5):

1. `""` when `agg.readable` is false (a store that failed to read is never `deploy`).
2. `contracts` when `code == 0` and the repository has at least one `openapi` or `proto` file.
3. `web` when `screen_routes > server_routes`, or when `server_routes == 0` and `2 * tsx > code`.
4. `service` when `server_routes > 0`.
5. `library` when `server_routes == 0`, `screen_routes == 0` and `imported` is true.
6. `deploy` when `manifests > 0` and every indexed file is a manifest or markdown
   (`agg.files == manifests + markdown`).
7. `""` otherwise: a CLI tool, a library nothing in the workspace imports, a markdown-only repository.

**`imported`** is computed in `graph_view._repo_attrs` from the links it already holds: some row, passing
`graph_impact.safe_row`, between two repositories of `links`, has this member as provider, another as consumer, and
grain `module` or `package`.

**The attrs.** `graph_diagram.REPO_ATTRS` gains `role` (a string, through `_attrs`' cleaner, 80 characters).
`_repo_attrs` sends `role(agg, imported)`. Its `links_<grain>` values become distinct counts: the size of the set of
`link_unit`s over the rows where the member is the consumer or the provider (Decision 6). No other attr changes.

### 4. The map (`dashboard_ui/graph_map.js`, `graph.js`)

All text below comes from fixed tables in the file, set with `textContent` or a text node; no server string is drawn
as a role, a badge or a grain name.

- **Edge chips.** For an edge whose `grains` object is non-empty, the chip text is built from it: each name that is in
  a fixed `GRAIN_NAMES` table (`package`, `module`, `proto`, `http`, `grpc`, `message`), in name order, as
  `<name> ×<n>` with `n` a positive integer (`String(Number(n))`), joined by ` · `: `module ×400 · package ×1`. A name
  outside the table, or a value that is not a positive integer, is skipped; if nothing is left, the chip falls back to
  the cleaned `label`. Every other edge keeps its `label`. The `~ ` mark for a dashed chip in a solid bundle stays.
- **Role colour.** `colourKey(node, "kind")` returns, for a `repo` node, its role when `attrs.role` is one of a fixed
  `ROLE_ORDER` (`service`, `web`, `library`, `contracts`, `deploy`), else `"no role"`. Each role has a fixed palette
  class (its index in `ROLE_ORDER`), so a role keeps its colour across reloads; `no role` gets the neutral
  `MAP_NO_COLOUR`. Every other node, and every other "Colour by" mode, is unchanged.
- **The legend.** In "kind" mode, the legend lists each `repo` node's role key instead of `repo`, in `ROLE_ORDER` with
  `no role` last, only those present. Clicking a role item hides or shows the repositories of that role
  (`visibleIds` hides a node whose kind is hidden, or a `repo` node whose role key is hidden). Other views' legends are
  unchanged.
- **The badge.** A `repo` node whose `attrs.language` is in a fixed table gets its badge drawn centred in the circle:
  `csharp` `C#`, `typescript` `TS`, `tsx` `TS`, `javascript` `JS`, `python` `Py`, `go` `Go`, `java` `Jv`
  (Decision 7). Any other language, and `""`, draws no badge. The badge fits the smallest repo circle (`REPO_R_MIN`)
  and stays readable over every role colour; the plan picks the size and contrast.
- **The details panel** (`graph.js`) gains a "Role" row for a repository: the `ROLE_ORDER` name, or `no role`. Its
  links row now shows distinct counts; its text is unchanged.

### 5. Docs, changelog and version

- `docs/agentflow-issue-118-proposal.md`: §2 (`repo` attrs gain `role`; `links_<grain>` are distinct counts; edges gain
  `grains`), §4 (chips from `grains`, role colours, the badge), and a new Amendment there naming this spec's
  Amendment 1 to its Decision 9.
- `docs/agentflow-playbook.md` §18, the **The map.** paragraph (under "Diagrams"): the counted chips, the roles and their
  rule in one sentence each, the badge.
- `CHANGELOG.md`: `Added` (roles, badge, `grains`) and `Changed` (the `repos` edge label in the dashboard, the CLI's and
  MCP's Mermaid, its `count`, and the `links_<grain>` attrs are distinct counts). Version bump per CLAUDE.md
  (the next minor, both `pyproject.toml` and `pack.ENGINE_VERSION`).
- `ARCHITECTURES.md` and `CLAUDE.md`: the K9v paragraph names the role and the distinct counts in a clause.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_walk.py agentflow/tests/test_graph_choices.py agentflow/tests/test_graph_view.py agentflow/tests/test_graph_diagram.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate                  # 0 warnings
```

No CLI command, route or config key is added. `GET /api/graph?view=repos` answers with the new keys.

## Project structure

```
agentflow/graph_walk.py             link_unit(); repos() counts per grain, DEdge.grains
agentflow/graph_diagram.py          REPO_ATTRS gains role; as_json edges gain grains
agentflow/graph_choices.py          Aggregate gains readable, server_routes, screen_routes, manifests, markdown;
                                    the route-bucket query; ROLES, role()
agentflow/graph_view.py             _repo_attrs: role, imported, distinct links_<grain>
agentflow/dashboard_ui/graph_map.js GRAIN_NAMES, ROLE_ORDER, LANG_BADGE; chips, colourKey, legend, visibleIds, badge
agentflow/dashboard_ui/graph.js     the panel's Role row
agentflow/dashboard.html            the badge's style
agentflow/tests/test_graph_walk.py, test_graph_choices.py, test_graph_view.py, test_graph_diagram.py,
                test_dashboard_js.py (and any test that pins the old `repos` label)
docs/agentflow-issue-118-proposal.md, docs/agentflow-playbook.md §18, ARCHITECTURES.md, CLAUDE.md, CHANGELOG.md,
pyproject.toml, agentflow/pack.py
```

No file in the security overlay's `when_paths` changes.

## Testing strategy

pytest under `agentflow/tests/`, the fake stores and `LinkSet`s the graph tests already build; the JS helpers under
`node` in `test_dashboard_js.py`.

- **`test_graph_walk.py`**: `link_unit` for each grain; a pair with 1023 `module` rows from 400 consumer files and 1
  `package` row gives label `module x400, package x1`, `grains` `(("module", 400), ("package", 1))` and `count` 401;
  `http` rows from 50 call sites to 9 distinct provider keys give `http x9`; a row that fails `safe_row` or has
  `consumer == provider` counts nowhere; still one edge per pair, the dashed rule and `note` unchanged.
- **`test_graph_choices.py`**: the bucket query on a store with `http:`, `screen:`, `grpc:`, `msg:` routes from code
  files and `http:`/`grpc:` routes from `openapi`/`proto` files; a hostile value (a wrong type, an unknown bucket) is
  skipped; a failing read is `EMPTY` with `readable` false; `role()` for each rule, each precedence edge (screens equal
  to server routes is `service`; a Next.js-like store with more screens is `web`; a vendored `openapi.yaml` in a `tsx`
  front end does not make it `service`), and each no-role case (failed read, markdown only, code with no routes and
  not imported).
- **`test_graph_view.py`** (issue's criterion): a repository with routes is `service`, one with only screens is `web`,
  one others import by `module` with no routes is `library`, one with only manifests is `deploy`, each its own test;
  `links_<grain>` are distinct counts; the sibling store is still opened only through `graph_workspace.open_linked`
  and read only by `aggregate`.
- **`test_graph_diagram.py`**: `grains` is on every edge, `{}` outside `repos`, holds only `GRAINS` names with positive
  integers; `role` is in a repo node's `attrs` and cleaned; the Mermaid of `module`, `flow`, `trace` is unchanged.
- **`test_dashboard_js.py`**: the chip text from `grains` (`module ×400 · package ×1`), an unknown grain or a
  non-integer skipped, the fallback to `label`; `colourKey` gives each role its own class and `no role` the neutral
  one, and an unknown `role` string is `no role`; the legend lists roles in order; hiding a role hides only those
  repositories; the badge table, and an unknown language draws none; the `innerHTML` scan still passes.
- The golden `explain` files, `test_portability.py`, `validate` and `ruff` pass unchanged.

## Boundaries

- **Always:**
  - Count only rows that pass `graph_impact.safe_row`, between two repositories of the gated `LinkSet`.
  - Build every server label with `graph_diagram.clean`; draw glyphs, roles, badges and grain names only from fixed
    tables in the JS; set every text with `textContent` or a text node.
  - Read a sibling's store only through `graph_workspace.open_linked`, under the existing clocks, for integers only.
  - Keep the role rule pure, fixed and in the engine.
- **Ask first:**
  - A config key, a store node or edge kind, a route or a CLI command.
  - Any sibling-store read beyond `aggregate`'s queries as amended here.
  - Adding `×` or `·` (or any character) to `clean`'s allow-list.
  - A role outside `ROLES`, or a change to their precedence.
- **Never:**
  - Let a model decide a role.
  - Send a sibling's text (a path, a name, a key) to the browser for a role or a count.
  - Use `innerHTML` or one of its relatives.
  - Change the golden `explain` files.

## Success criteria

Issue #148's acceptance criteria, with Decision 2 applied:

1. A pair with 1023 `module` rows from 400 files and 1 `package` row is drawn `module ×400 · package ×1` on the map,
   with server label `module x400, package x1`, `grains` `{"module": 400, "package": 1}` and `count` 401.
2. A pair with `http` rows to 9 distinct provider routes is drawn `http ×9`, however many call sites there are.
3. A repository with routes is `service`, one with only screens is `web`, one others import with no routes is
   `library`, and one whose indexed files are only manifests (and markdown) is `deploy`, each with a
   `test_graph_view.py` test.
4. "Colour by: kind" on the Workspace view gives each role its own colour and `no role` the neutral one, and the
   legend names the roles.
5. A repo node shows its language badge from the fixed table, and an unknown language shows none.
6. `test_dashboard_js.py` still finds no `innerHTML` in the map files; the golden files are unchanged;
   `test_portability.py`, `validate`, `test_packaging.py` and `uvx ruff@0.17.4 check .` pass.
7. Outside `repos`, `/api/graph`'s answers differ only by the `grains: {}` key on each edge, and the CLI's and MCP's
   Mermaid is byte-identical.

## Out of scope (deferred)

- **Named clusters** (the prototype's "Edge", "Ordering", "Money"): K9v's Decision 12 stands.
- **Gateway, `proposed` and `endpoints ×N` edges**: K9d-topology.
- **The role in the CLI's and MCP's Mermaid output.** The CLI's `repos` path builds no aggregates, so it is not free.
- **A role filter in the Repositories picker.** K9v's Amendment 3 waits for a `repos` row field; `role` could be that
  field in a later change.
- **Seeing a deploy repository through Dockerfiles, Helm or Terraform**: the index reads none of them (Assumption 3).
- **JSX told apart from plain JS**: needs a `graph_select` language change.

## Amendments

1. **To K9v's Decision 9** (`docs/agentflow-issue-118-proposal.md`; issue-118's Boundaries put any other sibling-store
   read under "Ask first", and this run's define step asked it as a `boundary` question, answered A). `aggregate` may
   read one more aggregate of each linked sibling store: route nodes counted by bucket (`screen`, `contract`,
   `server`), integers only, no text, under the same per-store clock and row bound and through the same hostile-input
   opener. A failed read gives no role. The build records this as an amendment in the issue-118 proposal. The plan
   uses `security-and-hardening` for it, as K9v's did for Decision 9.

## Decisions

1. **Role data comes from one more integer-only aggregate** (q1, A). See Amendment 1.
2. **The server label stays ASCII; the map draws the glyphs** (q2, A). The server's label is
   `http x12, package x1`, cleaned as today and shown by the CLI's and MCP's Mermaid. The per-grain integers go in the
   edge's `grains`, and the map builds `http ×12 · package ×1` from them with a fixed grain table and fixed glyphs.
   `clean` is unchanged, so K6 §3's Mermaid-safety argument holds. A label past 80 characters (six grains with
   five-digit counts) is cut by `clean`; `grains` stays exact.
3. **Role precedence** (q3, A): `contracts`, then `web`/`service` by majority (screens must outnumber server routes,
   so a tie is `service`), then `library`, then `deploy`. Routes from `openapi`/`proto` files are not server routes,
   so a front end that vendors an API document is not a `service`.
4. **`web`'s language clause counts `tsx` only** (q4, A): more than half the code files. A JSX-only app is `web` only
   through its screen routes.
5. **No role when no rule fits** (q5, A): `attrs.role` is `""`, drawn neutral, named `no role` in the legend. `deploy`
   needs a readable store with at least one manifest and nothing but manifests and markdown, so a markdown-only
   repository and a failed read have no role.
6. **The numbers follow the label** (q6, A): the edge's `count` is the sum of its per-grain distinct counts (width and
   degree agree with the label), and `links_<grain>` counts distinct things by the same `link_unit` rule, with the
   repository as consumer or provider.
7. **Badges for the exact-read languages** (q7, A): `csharp` `C#`, `typescript` and `tsx` `TS`, `javascript` `JS`,
   `python` `Py`, `go` `Go`, `java` `Jv`. Every other language, and `""`, gets none.

## Open Questions

None. The seven define-step questions are resolved as Decisions 1 to 7.

## Next step

A human approves this spec by changing `Status: proposed` to `approved`. Then `writing-plans` writes
`docs/plans/<date>-issue-148-….md`, with `frontend-ui-engineering` for the map. No file in the security overlay
changes, but the plan uses `security-and-hardening` for Amendment 1's sibling-store read, which opens hostile input.
