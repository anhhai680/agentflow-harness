# K9d-topology (issue #146) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read Envoy route tables as `gw:` route nodes, link a declared `consumer -> gateway -> provider` chain with two
gated `http` rows, follow a flow across the gateway's rewrite, and list (never link) proposed pairs that a person
confirms with `agentflow graph links confirm`.

**Architecture:** A new worker reader (`graph_gateway.py`) turns an Envoy file into `Endpoint` facts; the build stores
them as `route` nodes plus an `endpoints` table. `graph_link` gains steps 8 and 9 (pure joins, gated by `declared`),
`graph_topology` (pure) resolves cluster names to members and builds proposals, `graph_workspace._join` wires both into
the relink and `graph_links` stores the proposals in optional tables that `graph_pin` never copies. The flow walker
crosses an endpoint by its step-9 rows (`via`), and the `repos` view draws proposals dashed.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (engine), SQLite, the graph worker (stdlib for this reader), vanilla JS for
the dashboard, pytest with the suite's fixtures.

**Spec:** `docs/agentflow-issue-146-proposal.md` (approved; read by section: `grep -n '^#'`). The K9 proposal
(`docs/agentflow-agentflow-knowledge-graph-k9-proposal.md`) §5 and C5 and the K9d-flow spec
(`docs/agentflow-issue-117-proposal.md`) hold except where the spec amends them.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; `graph_gateway.py` imports `graph_model`, `graph_http`, `graph_yaml` only and never `yaml`. The worker's pins and `graph_worker.py.lock` do not change.
- `graph_topology.py` is pure: reads no file and no clock, imports `graph_link` and `graph_http` only.
- No project strings in the engine (`test_portability.py` `DENYLIST`); fixtures use invented names only.
- The golden files `agentflow/tests/fixtures/explain/*.txt` never change.
- No new config key. `workspace.calls` is the only gate of a row; a proposal is never a row, a flow step, a prompt line, a PR line, a context-pack line or a pinned run file.
- Never store or print a host, address, port, scheme or file path read from an Envoy file. `CLUSTER_NAME = [A-Za-z0-9_-]{1,100}` (no dot) and not `graph_http.token_shaped`.
- `LINKS_SCHEMA` stays 1; the store's `SCHEMA_VERSION` stays 2. Every addition is optional on read (an older store, cached facts row or links file reads as "no endpoints, no proposals").
- Constants: `MAX_ENDPOINTS = graph_model.MAX_ROUTES` (5000); `GATEWAY_ROUTES_PER_ENDPOINT = 50`; `PROPOSALS_MAX = 200`; `EVIDENCE_MAX = 5`; `UNMATCHED_MAX = 50`; `graph_http.CROSS_LITERALS = 2`; `graph_http.ROUTES_PER_CALL = 10`; `EXTRACTOR_VERSIONS["envoy"] = "1"` (a string, as every other entry).
- Proposal id: `hashlib.sha256(f"{consumer} -> {provider}".encode()).hexdigest()[:6]` over labels (Decision 48).
- Refusal text inside a run: `error: graph links <cmd> cannot run inside an agentflow run (<NAME> is set)`, exit 2, for `NAME` in (`AGENTFLOW_GRAPH_SNAPSHOT`, `AGENTFLOW_RUN`).
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task; no `noqa`.
- Security: the slice adds a worker reader of untrusted files and a second writer of the user file. Plan and review Tasks 2, 6, 9 with the `security-and-hardening` skill; the final review uses the `security-auditor` agent.
- Version: this PR bumps `3.56` → `3.57` in `pyproject.toml` and `agentflow/pack.py` together (Task 11).

## Review Focus

1. **A label two members share.** Proposals and `graph_topology` speak labels; the links file stores ids. A label that maps to two ids must never be written as a proposal (a `workspace.calls` line naming it resolves to "two repositories have this name"), and `resolve` must call a cluster that matches both `ambiguous`. Test in Task 6 (`save` drops it) and Task 5 (`resolve` ambiguity on equal labels).
2. **Envoy's string prefix vs. a segment.** `/v1/b-k` must not hold `/v1/b-kho`, a trailing `/` on a prefix must not change what it holds, and a call `:` at a prefix's literal position must not hold. Tests in Task 4.
3. **A cluster name shaped like an address.** `bff.svc.cluster.local`, `10.0.0.1`, `outbound|8080||bff`, a 40-hex token: dropped as `cluster_skipped`, never cut to a first label, never in a note's text. Test in Task 2, and the leak test in Task 11.
4. **A user file that is a symlink, or edited between read and write.** `append_calls` goes through `save_user` (symlink refused, `Conflict` on a changed digest) and writes nothing on any error; `confirm` exits 1. Test in Task 9.
5. **A focused relink.** `relink(focus=x)` must not drop proposals between two members it did not read, and must not keep a proposal whose gateway it did read and whose evidence is gone. Test in Task 7.

---

## File Structure

| File | Responsibility | Interface added | Imported by |
|---|---|---|---|
| `agentflow/graph_gateway.py` (new) | The Envoy reader, in the worker | `LANG`, `MAX_ENDPOINTS`, `extract(path, data) -> Facts` | `graph_worker.py` |
| `agentflow/graph_topology.py` (new) | Name reduction, `resolve`, `propose` (pure) | Contracts' `Evidence`, `Proposal`, `Unmatched`, `Resolution`, `Proposals`, `EMPTY`, `tokens`, `common_prefix`, `resolve`, `propose` | `graph_links`, `graph_workspace`, `graph_walk`, `graph_report`, `flow` |
| `agentflow/graph_model.py` | `Endpoint`, `Facts.endpoints`, `gw_key`, `ENDPOINT_MATCHES`, `CLUSTER_NAME`, `ENVOY_NOTES` | see Task 1 | everything graph |
| `agentflow/graph_select.py` | `envoy` by file name | `language(path)` | build |
| `agentflow/graph_worker.py` | dispatch `envoy` → `graph_gateway.extract` | — | `graph_parse` |
| `agentflow/graph_resolve.py` | one `route` node per endpoint, signature rebuilt from checked values | — | build |
| `agentflow/graph_store.py` | `endpoints` table, `StoredEndpoint`, `set_endpoints`, `endpoints_of`, `_gw_key`, `counts["endpoints"]`, `envoy_dropped`, `offer`/`ask` endpoints | see Task 3, Task 7 | build, links, walk |
| `agentflow/graph_link.py` | steps 8 and 9, `GatewayEndpoint`, `Row.via`, the hold/under/rewrite rules | see Task 4 | `graph_topology`, `graph_walk`, `graph_workspace`, `graph_links` |
| `agentflow/graph_links.py` | `rows.via`, the three optional tables, `LinkSet.topology`, `save(..., topology=)` | see Task 6 | workspace, pin, walk, view, flow |
| `agentflow/graph_workspace.py` | `clusters` per relink, proposals at relink | see Task 7 | — |
| `agentflow/graph_pin.py` | `save(dest, pinned, topology=False)` | — | — |
| `agentflow/graph_walk.py` | `("gw:", "gateway")`, the gateway crossing, `gateway_label`, proposed edges in `repos` | see Tasks 3, 8, 10 | — |
| `agentflow/graph_diagram.py` | `DEdge.proposal` → `as_json` `"proposal"` key | see Task 10 | — |
| `agentflow/graph_report.py` | status `endpoints` line; `propose_lines`, `propose_json` | see Tasks 3, 9 | `flow` |
| `agentflow/graph_card.py`, `agentflow/graph_choices.py` | `gw` family; `envoy` entry-list label | — | — |
| `agentflow/config_edit.py` | `append_calls` | Contracts | `flow` |
| `agentflow/flow.py` | `graph links propose [--json]`, `graph links confirm N [N ...]` | — | — |
| `agentflow/dashboard_ui/graph_map.js`, `graph.js` | click a proposed edge → details panel (text only) | `opts.onEdge` | — |

Test files: `agentflow/tests/test_graph_gateway.py` (new: reader, selection, build, status), `test_graph_topology.py`
(new), `test_graph_links_gateway.py` (new: steps 8/9 unit, workspace end to end, flow, CLI, leak), plus additions to
`test_graph_model.py`, `test_graph_select.py`, `test_graph_store.py`, `test_graph_card.py`, `test_graph_links.py`,
`test_graph_pin.py`, `test_graph_diagram.py`, `test_graph_view.py`, `test_config_edit.py`, `test_dashboard_js.py`.

Fixtures: `agentflow/tests/fixtures/graph/k9d-topology/` with four repositories (all names invented):
- `gateway/envoy.yaml`: one listener, a `socket_address` (`address: 10.1.2.3`, `port_value: 8443`), `domains: ["shop.example.test"]`, and routes in this order (the line of each `match:` key is asserted, so keep the file's order):
  1. `prefix: /v1/b-x`, `prefix_rewrite: /v1/bff-x`, `cluster: bff-service`
  2. `prefix: /v1/a`, `cluster: svc-a` (one literal segment: `short_prefix`)
  3. `path: /v1/b-x/health`, `cluster: bff-service`
  4. `path_separated_prefix: /v2/orders`, `cluster: svc-a`
  5. `prefix: /v1/pay/x`, `cluster: payments` (names no member of the four; ambiguous in Task 7's test that adds two empty members `payments` and `payments-service`, which both reduce to `("payments",)`)
  6. `safe_regex` match; 7. `regex_rewrite`; 8. `weighted_clusters`; 9. `cluster_header`; 10. `redirect`; 11. `direct_response`; 12. `cluster: bff.svc.cluster.local`; 13. a duplicate of route 1 (`endpoints_shadowed`)
  - `static_resources.clusters` with `bff-service` at `socket_address: {address: bff.internal.test, port_value: 9000}` written in block style.
- `gateway/edge.envoy.json`: the same routes 1–4 in JSON on one line (two endpoints share line 1: Decision 68).
- `frontend/src/api/orders.ts` (`fetch("/v1/b-x/list")` GET, `fetch("/v2/orders/42")` GET), `frontend/src/pages/orders.tsx` (a React Router screen `GET /orders` whose handler calls the api), `frontend/package.json`.
- `bff/Api/Orders.cs` (ASP.NET `[Route("v1/bff-x")]` controller, `[HttpGet("list")] List()` and `[HttpGet("{id}")] Get()`), `bff/Bff.csproj`.
- `svc-a/` with a FastAPI `GET /v2/orders/{id}` in `app.py` and `pyproject.toml`.

---

### Task 1: The model and the file choice

**Files:**
- Modify: `agentflow/graph_model.py` (`LANGUAGES` :27, `EXTRACTOR_VERSIONS` :29, `LATE_FIELDS` :75, `Facts` :218, `check_facts` :710)
- Modify: `agentflow/graph_select.py` (`LANGUAGES` :35, `language` :64)
- Test: `agentflow/tests/test_graph_model.py`, `agentflow/tests/test_graph_select.py`

**Interfaces:**
- Consumes: `graph_model.route_template`, `route_path_ok`, `graph_http.token_shaped`.
- Produces:
  - `graph_model.ENDPOINT_MATCHES = ("prefix", "path", "sep")`, `CLUSTER_NAME = re.compile(r"[A-Za-z0-9_-]{1,100}")`
  - `@dataclass(frozen=True) class Endpoint: match: str; prefix: str; rewrite: str; cluster: str; line: int`
  - `Facts.endpoints: tuple[Endpoint, ...] = ()` (last field), `"endpoints"` in `LATE_FIELDS`
  - `graph_model.gw_key(match: str, prefix: str) -> str` → `f"gw:{match}:{prefix}"`
  - `graph_model.endpoint_prefix_ok(value: object, *, root: bool = False) -> bool`: `/`-led key template, `route_path_ok`, no `{`, no trailing `/`, not `/` alone unless `root`; each segment non-empty and either `:` or of `_ROUTE_KEY`'s character set without `:`.
  - `graph_model.ENVOY_NOTES = ("not_envoy", "malformed", "routes_regex", "rewrite_regex", "routes_no_cluster", "cluster_skipped", "prefix_skipped", "endpoints_shadowed", "endpoints_cut", "rds_skipped")`
  - `graph_select.language("…/envoy.yaml") == "envoy"`

- [x] **Step 1: Write the failing tests**

```python
# test_graph_model.py
def test_gw_key_and_endpoint_grammar():
    assert graph_model.gw_key("prefix", "/v1/b-x") == "gw:prefix:/v1/b-x"
    assert "envoy" in graph_model.LANGUAGES and graph_model.EXTRACTOR_VERSIONS["envoy"] == "1"
    assert "endpoints" in graph_model.LATE_FIELDS

@pytest.mark.parametrize("ep, ok", [
    (Endpoint("prefix", "/v1/b-x", "/v1/bff-x", "bff-service", 3), True),
    (Endpoint("sep", "/v1/:/x", "", "svc_a", 3), True),
    (Endpoint("path", "/v1/b-x", "/", "bff", 3), True),            # "/" rewrite is the root
    (Endpoint("regex", "/v1", "", "bff", 3), False),
    (Endpoint("prefix", "/", "", "bff", 3), False),                # never "/" alone
    (Endpoint("prefix", "/v1/", "", "bff", 3), False),             # never a trailing "/"
    (Endpoint("prefix", "/v1/{id}", "", "bff", 3), False),
    (Endpoint("prefix", "/v1", "", "bff.svc.local", 3), False),     # a dot: never a cluster
    (Endpoint("prefix", "/v1", "", "a" * 101, 3), False),
    (Endpoint("prefix", "/v1", "", "0123456789abcdef0123456789abcdef01234567", 3), False),  # token-shaped
    (Endpoint("prefix", "/v1", "", "bff", 0), False),
])
def test_check_facts_refuses_a_reply_with_a_bad_endpoint(ep, ok):
    raw = {"lang": "envoy", "endpoints": [dataclasses.asdict(ep)]}
    assert (graph_model.check_facts(raw, "envoy", 100) is not None) is ok

def test_a_cached_row_without_endpoints_reads_as_none():
    facts = graph_model.check_facts({"lang": "envoy"}, "envoy", 10, cached=True)
    assert facts is not None and facts.endpoints == ()

# test_graph_select.py
@pytest.mark.parametrize("path, lang", [
    ("envoy.yaml", "envoy"), ("deploy/envoy-docker.yml", "envoy"), ("edge.envoy.json", "envoy"),
    ("ENVOY.YAML", "envoy"), ("envoy-notes.yaml", "envoy"),
    ("front-envoy.yaml", None), ("config.yaml", None), ("envoy.toml", None),
    ("openapi.envoy.yaml", "openapi"),      # the openapi rule is checked first
])
def test_envoy_files_are_chosen_by_name(path, lang):
    assert graph_select.language(path) == lang
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_select.py --import-mode=prepend -q`
Expected: FAIL (`gw_key` / `Endpoint` not defined; `envoy.yaml` gives None)

- [x] **Step 3: Implement the model and the selection**

In `check_facts`, check `endpoints` like `routes`: a list of at most `MAX_ROUTES` objects with exactly the five keys; `match in ENDPOINT_MATCHES`, `endpoint_prefix_ok(prefix)`, `rewrite == "" or endpoint_prefix_ok(rewrite, root=True)`, `CLUSTER_NAME.fullmatch(cluster) and not graph_http.token_shaped(cluster)` (import as the module already imports its helpers; if `graph_model` cannot import `graph_http`, copy `token_shaped`'s rule into a private `_token_shaped` and add a test that the two agree on `graph_http`'s own test vectors), `1 <= line <= lines`. Any miss refuses the whole reply (returns None). In `graph_select.language`, after the openapi rule: `low.endswith(_CONTRACT_SUFFIXES) and (low.startswith("envoy") or ".envoy." in low)` → `"envoy"`; add `"envoy"` to `LANGUAGES`.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2. Expected: PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_model.py agentflow/graph_select.py agentflow/tests/test_graph_model.py agentflow/tests/test_graph_select.py
git commit -m "Add the Endpoint facts and choose Envoy files by name"
```

**Depends on:** none

---

### Task 2: The Envoy reader (`graph_gateway.py`)

**Files:**
- Create: `agentflow/graph_gateway.py`
- Modify: `agentflow/graph_worker.py` (:22-23 docstring import list, :140-153 the extractor table)
- Create: `agentflow/tests/fixtures/graph/k9d-topology/gateway/envoy.yaml`, `gateway/edge.envoy.json` (see File Structure), `gateway/README.md`
- Test: `agentflow/tests/test_graph_gateway.py` (new)

**Interfaces:**
- Consumes: Task 1's `Endpoint`, `ENDPOINT_MATCHES`, `CLUSTER_NAME`, `endpoint_prefix_ok`, `ENVOY_NOTES`; `graph_yaml.scan(text, wanted, max_items)` and `graph_yaml.MAX_DEPTH`; `graph_http.token_safe`, `token_shaped`; `graph_openapi`'s JSON line-search rule (read `agentflow/graph_openapi.py:58` and copy its approach, not its code).
- Produces: `graph_gateway.LANG = "envoy"`, `MAX_ENDPOINTS = graph_model.MAX_ROUTES`, `MAX_ITEMS` (as `graph_openapi.MAX_ITEMS`), `extract(path: str, data: bytes) -> Facts` (never raises). Notes are `"<name>: <n>"` as `graph_openapi` writes them (`agentflow/graph_openapi.py:73`), in `ENVOY_NOTES` order, then `graph_yaml`'s `yaml_*` notes.

Security (security-and-hardening): every byte is hostile. The walk reads only the path in spec §1; it never reads `domains`, `clusters`, `address`, `socket_address`, ports, TLS or headers; no alias is followed (`graph_yaml` refuses them); the JSON walk carries an explicit depth counter capped at `graph_yaml.MAX_DEPTH` and catches `RecursionError`, `ValueError`, `MemoryError` as `malformed`; a note carries a count only, never a value from the file.

- [x] **Step 1: Write the failing reader tests**

```python
FIX = ENGINE / "tests" / "fixtures" / "graph" / "k9d-topology" / "gateway"

def test_the_fixture_gives_its_endpoints():
    facts = graph_gateway.extract("envoy.yaml", (FIX / "envoy.yaml").read_bytes())
    got = [(e.match, e.prefix, e.rewrite, e.cluster) for e in facts.endpoints]
    assert got == [("prefix", "/v1/b-x", "/v1/bff-x", "bff-service"), ("prefix", "/v1/a", "", "svc-a"),
                   ("path", "/v1/b-x/health", "", "bff-service"), ("sep", "/v2/orders", "", "svc-a"),
                   ("prefix", "/v1/pay/x", "", "payments")]
    assert [e.line for e in facts.endpoints] == match_lines(FIX / "envoy.yaml")[:5]  # the `match:` key lines
    notes = dict(n.split(": ") for n in facts.notes)
    assert notes == {"routes_regex": "1", "rewrite_regex": "1", "routes_no_cluster": "4",
                     "cluster_skipped": "1", "endpoints_shadowed": "1"}

def test_json_gives_the_same_endpoints_as_yaml(): ...   # edge.envoy.json: same four first tuples; every line == 1

@pytest.mark.parametrize("text, note", [
    ("static_resources:\n  listeners: []\n", None),                 # Envoy, no routes: no note, no endpoint
    ("openapi: 3.0.0\n", "not_envoy"), ("notes: hello\n", "not_envoy"),   # envoy-notes.yaml (Decision 65)
    ("static_resources:\n\tlisteners: []\n", "malformed"),
    (ROUTE_WITH_RDS, "rds_skipped"), (FLOW_STYLE_ROUTE, "yaml_flow"), (ALIASED_ROUTES, "yaml_alias"),
    (PREFIX_WITH_BRACE, "prefix_skipped"),
])
def test_each_fault_is_a_note_and_no_endpoint(text, note): ...

@pytest.mark.parametrize("cluster", ["bff.svc.cluster.local", "10.0.0.1", "outbound|8080||bff",
                                     "0123456789abcdef0123456789abcdef01234567"])
def test_an_address_shaped_cluster_is_dropped(cluster): ...   # no endpoint, cluster_skipped 1, value in no note

def test_a_secret_shaped_prefix_segment_becomes_a_parameter(): ...   # /v1/<40 hex>/x -> "/v1/:/x"

def test_prefix_rewrite_root_is_kept_and_a_trailing_slash_dropped(): ...   # "/" -> "/"; "/v1/b-x/" -> "/v1/b-x"

def test_ten_thousand_routes_are_cut_in_bounded_time(): ...   # endpoints_cut 5000, len == MAX_ENDPOINTS, < 10 s
def test_nesting_past_max_depth_in_yaml_and_json_is_bounded(): ...   # no exception; a note
def test_a_file_at_the_worker_size_cap_returns(): ...                # graph_worker.DATA_MAX_BYTES of padding
def test_no_address_port_or_host_reaches_the_facts():
    facts = graph_gateway.extract("envoy.yaml", (FIX / "envoy.yaml").read_bytes())
    text = repr(facts)
    for leak in ("10.1.2.3", "8443", "shop.example.test", "bff.internal.test", "9000"):
        assert leak not in text

def test_the_worker_sends_envoy_to_the_gateway_reader(): ...   # through graph_parse, as test_graph_openapi does
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_gateway.py --import-mode=prepend -q`
Expected: FAIL (`No module named agentflow.graph_gateway`)

- [x] **Step 3: Implement `extract`**

Decode `utf-8-sig` (a `UnicodeDecodeError` is `malformed`). JSON (`path` ends `.json`): `json.loads`, then the depth-capped walk. YAML: `graph_yaml.scan(text, wanted, MAX_ITEMS)` with `wanted` accepting only the key paths of spec §1 (`static_resources`, `listeners[]`, `filter_chains[]`, `filters[]`, `typed_config`/`config`, `route_config`, `rds`, `virtual_hosts[]`, `routes[]`, `match`, `route`, `redirect`, `direct_response` and the leaf keys listed there). Root without `static_resources` → `empty(LANG, "not_envoy")` exactly as `graph_openapi.py:69` returns `not_openapi` (a bare name; `malformed` likewise), and nothing else. The test's note lookup accepts a bare name as `"1"`. Per route, in file order: a `safe_regex` match → `routes_regex`; `route.regex_rewrite` → `rewrite_regex`; no `route.cluster` (`weighted_clusters`, `cluster_header`, `redirect`, `direct_response`) → `routes_no_cluster`; a cluster that fails `CLUSTER_NAME`/`token_shaped` → `cluster_skipped`; a prefix/rewrite value with `{` or `:` or that fails `endpoint_prefix_ok` after `rstrip("/")` and `graph_http.token_safe` → `prefix_skipped`; a `(match, prefix)` already kept → `endpoints_shadowed`; past `MAX_ENDPOINTS` → `endpoints_cut`. `rds` in a filter → `rds_skipped`. Register `"envoy": graph_gateway.extract` in the worker's table and in the docstring list.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2. Expected: PASS. Then `uvx ruff@0.17.4 check .` and `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS.

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_gateway.py agentflow/graph_worker.py agentflow/tests/test_graph_gateway.py agentflow/tests/fixtures/graph/k9d-topology/gateway
git commit -m "Read Envoy route tables in the graph worker"
```

**Depends on:** Task 1

---

### Task 3: Endpoints in the store, the status line and the card

**Files:**
- Modify: `agentflow/graph_resolve.py` (`_own_nodes` :1250, and `provided`: an `envoy` file provides no key)
- Modify: `agentflow/graph_store.py` (write-open :347, `drop_file` :712, `counts` :882, `link_key_fits` :1139; new `StoredEndpoint`, `set_endpoints`, `endpoints_of`, `envoy_dropped`, `_gw_key`)
- Modify: `agentflow/graph_build.py` (`_resolve` :599: write each changed file's endpoints beside `set_keys`)
- Modify: `agentflow/graph_report.py` (`status_lines` :268, `status_json` :316), `agentflow/flow.py` (pass `envoy_dropped` and `endpoints` to the status views where `dropped` is passed)
- Modify: `agentflow/graph_card.py` (`FAMILIES` :21), `agentflow/graph_walk.py` (`ROUTE_KINDS_BY_PREFIX` :203), `agentflow/graph_choices.py` (:42 `"envoy": "Envoy routes"`)
- Test: `agentflow/tests/test_graph_gateway.py` (build part), `agentflow/tests/test_graph_store.py`, `agentflow/tests/test_graph_card.py`

**Interfaces:**
- Consumes: Task 1's `Endpoint`, `gw_key`, `endpoint_prefix_ok`, `CLUSTER_NAME`, `ENVOY_NOTES`; Task 2's reader through the build.
- Produces:
  - `graph_store.StoredEndpoint(node: str, path: str, line: int, match: str, prefix: str, rewrite: str, cluster: str)` (frozen)
  - `graph_store.set_endpoints(conn, path: str, rows: Sequence[StoredEndpoint]) -> None` (delete the path's rows, insert these)
  - `graph_store.endpoints_of(conn, path: str | None = None) -> tuple[StoredEndpoint, ...]`: sorted `(path, line, node)`, each row checked again (the Endpoint grammar, `graph_link.safe_path(path)`, `line >= 1`, `node` a str), a bad row dropped, at most `MAX_ENDPOINTS` per file; no table → `()`; `sqlite3.Error` propagates.
  - `graph_store._gw_key(value) -> str | None`; `link_key_fits(key, "http")` is `_http_key(key) or _gw_key(key)`.
  - `graph_store.counts(conn)["endpoints"]` (only when > 0, as `calls`), `graph_store.envoy_dropped(conn) -> dict[str, int]` (sums `"<name>: <n>"` parts of the notes of `lang = 'envoy'` files, names in `ENVOY_NOTES` or starting `yaml_`, each n at most 9 digits).
  - Route node: `Node(node_id(repo, "route", path, gw_key(...)), "route", gw_key, path, line, line, "code", f"{match} {prefix} -> {cluster}" + (f" {rewrite}" if rewrite else ""), "")`.
  - Status text: the counts line gains ` · endpoints N`; a new line when `envoy_dropped` is non-empty: `envoy: dropped routes_regex 1, yaml_flow 2` (names sorted). `status_json` gains `"endpoints": N` and `"envoy_dropped": {...}`.

- [x] **Step 1: Write the failing tests**

```python
# test_graph_gateway.py (build part; build the fixture gateway as test_graph_openapi builds its fixture)
def test_the_build_makes_one_gw_route_node_per_endpoint(gateway_repo):
    rows = sql(gateway_repo, "SELECT name, signature FROM nodes WHERE kind='route' AND path='envoy.yaml' ORDER BY line")
    assert rows[0] == ("gw:prefix:/v1/b-x", "prefix /v1/b-x -> bff-service /v1/bff-x")
    assert len(rows) == 5

def test_endpoints_of_reads_the_table_back_checked(gateway_repo): ...   # 5 rows for envoy.yaml; a forged row
    # with cluster "a.b" or path "../x" inserted by hand is dropped
def test_a_store_without_the_table_has_no_endpoints(tmp_path): ...       # DROP TABLE endpoints → ()
def test_status_counts_endpoints_and_the_dropped_notes(gateway_repo, capsys):
    out = cli(capsys, gateway_repo, "status")[1]
    assert "endpoints 9" in out            # 5 from envoy.yaml + 4 from edge.envoy.json
    assert "envoy: dropped cluster_skipped 1, endpoints_shadowed 1, rewrite_regex 1, routes_no_cluster 4, routes_regex 1" in out
def test_a_flow_style_route_shows_in_status(tmp_path, capsys): ...       # yaml_flow counted (Decision 63)
def test_envoy_notes_file_is_selected_and_gives_no_node(tmp_path): ...   # files.lang 'envoy', no route node (Decision 65)
def test_dropping_the_file_drops_its_endpoints(gateway_repo): ...

# test_graph_store.py
@pytest.mark.parametrize("key, ok", [("gw:prefix:/v1/b-x", True), ("gw:sep:/v1/:/x", True), ("gw:regex:/v1", False),
                                     ("gw:prefix:/", False), ("gw:prefix:/v1/", False), ("http:GET:/v1", True)])
def test_link_key_fits_takes_a_gw_key_for_http(key, ok):
    assert graph_store.link_key_fits(key, "http") is ok
    assert graph_store.link_key_fits(key, "grpc") is False

# test_graph_card.py
def test_card_lists_endpoints_under_gw(gateway_repo): ...   # FAMILIES has "gw" right after "msg"; entry points count gw 9
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_gateway.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_card.py --import-mode=prepend -q`
Expected: FAIL (no route nodes for `envoy.yaml`; `endpoints_of` not defined)

- [x] **Step 3: Implement**

On write-open add `CREATE TABLE IF NOT EXISTS endpoints (node TEXT NOT NULL, path TEXT NOT NULL, line INTEGER NOT NULL, match TEXT NOT NULL, prefix TEXT NOT NULL, rewrite TEXT NOT NULL, cluster TEXT NOT NULL)` and an index on `path`, beside `edges_dst_kind` (no schema bump). `drop_file` deletes the path's endpoints. `endpoints_of` checks the table exists (`sqlite_master`) before reading. `graph_resolve._own_nodes` adds the route nodes; `graph_build._resolve` calls `set_endpoints` for each changed path (empty for a non-envoy file whose facts have none). `ROUTE_KINDS_BY_PREFIX` gains `("gw:", "gateway")`; `FAMILIES = ("http", "grpc", "screen", "msg", "gw", "cmd", "job")`.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_report.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q` (no regression in the status and route-kind tests; skip a file that does not exist). Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_resolve.py agentflow/graph_store.py agentflow/graph_build.py agentflow/graph_report.py agentflow/flow.py agentflow/graph_card.py agentflow/graph_walk.py agentflow/graph_choices.py agentflow/tests/test_graph_gateway.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_card.py
git commit -m "Store Envoy endpoints as gw route nodes and count them in graph status"
```

**Depends on:** Task 2

---

### Task 4: Steps 8 and 9 in `graph_link` (pure)

**Files:**
- Modify: `agentflow/graph_link.py` (`Offer` :121, `Ask` :132, `Row` :139, `link` :175; new `GatewayEndpoint`, `_GatewayJoins`, rule helpers)
- Test: `agentflow/tests/test_graph_links_gateway.py` (new; unit part, dataclass inputs only)

**Interfaces:**
- Consumes: Task 1's `gw_key`; `graph_http.split_key`, `literal_segments`, `CROSS_LITERALS`, `ROUTES_PER_CALL`, `CALL`, `HTTP`.
- Produces:
  - `GATEWAY_ROUTES_PER_ENDPOINT = 50`
  - `@dataclass(frozen=True) class GatewayEndpoint: path: str; line: int; match: str; prefix: str; rewrite: str; cluster: str`
  - `Offer.endpoints: tuple[GatewayEndpoint, ...] = ()`, `Ask.endpoints: tuple[GatewayEndpoint, ...] = ()`, `Row.via: str = ""` (last field)
  - `link(offer, ask, cap=ROWS_PER_PAIR, *, declared=False, shared_types=frozenset(), clusters: Mapping[str, str] = {}) -> tuple[tuple[Row, ...], str]` (use `MappingProxyType({})` or `None`-then-`{}` for the default; ruff B006)
  - `segments_hold(prefix: str, template: str, *, whole: bool) -> bool`: split both on `/`; `whole` needs equal length, else `len(template) >= len(prefix)`; at each prefix position, a prefix `:` holds any segment, a prefix literal holds only an equal (case-sensitive) template literal (a template `:` there does not hold).
  - `gateway_holds(ep: GatewayEndpoint, template: str) -> bool`: `segments_hold(ep.prefix, template, whole=ep.match == "path")`.
  - `gateway_rewrite(ep: GatewayEndpoint, template: str) -> str`: for `prefix`/`sep` with a rewrite, the rewrite's segments followed by the template's segments past the prefix (`"/"` rewrite: `"/" + rest`, or `"/"` when no rest); else `template` unchanged.
  - `same_template(a: str, b: str) -> bool`: equal segment count, each pair equal or either `:`.
  - Pair notes: `short_prefix N`, `gateway_rows_cut N`, `cluster_unresolved N`, appended in that order after the existing notes, only when N > 0.

- [x] **Step 1: Write the failing tests**

```python
def ep(prefix, match="prefix", rewrite="", cluster="bff-service", path="envoy.yaml", line=3):
    return GatewayEndpoint(path, line, match, prefix, rewrite, cluster)

def call(key, path="src/api/orders.ts", line=12):
    return Want(key, path, line, False)

@pytest.mark.parametrize("prefix, match, template, held", [
    ("/v1/b-x", "prefix", "/v1/b-x/list", True), ("/v1/b-x", "prefix", "/v1/b-x", True),
    ("/v1/b-k", "prefix", "/v1/b-kho", False),          # segment-aligned (Decision 58)
    ("/v1/b-x", "path", "/v1/b-x/list", False), ("/v1/b-x/health", "path", "/v1/b-x/health", True),
    ("/v1/:/x", "sep", "/v1/abc/x/y", True), ("/v1/b-x", "prefix", "/v1/:/list", False),
])
def test_gateway_holds(prefix, match, template, held):
    assert gateway_holds(ep(prefix, match), template) is held

def test_gateway_rewrite():
    assert gateway_rewrite(ep("/v1/b-x", rewrite="/v1/bff-x"), "/v1/b-x/list") == "/v1/bff-x/list"
    assert gateway_rewrite(ep("/v1/b-x", rewrite="/"), "/v1/b-x/list") == "/list"
    assert gateway_rewrite(ep("/v1/b-x/health", "path", rewrite="/h"), "/v1/b-x/health") == "/v1/b-x/health"

def test_step_8_needs_declared_and_two_literals():
    offer = Offer("gw", (), (), endpoints=(ep("/v1/b-x"), ep("/v1/a", cluster="svc-a", line=9)))
    ask = Ask("web", (), (call("call:GET:/v1/b-x/list"), call("call:GET:/v1/a/z", line=20)))
    assert link(offer, ask)[0] == ()
    rows, note = link(offer, ask, declared=True)
    assert [(r.key, r.provider_path, r.package_path, r.consumer_path, r.line, r.grain, r.confidence, r.via) for r in rows] == [
        ("gw:prefix:/v1/b-x", "envoy.yaml", "", "src/api/orders.ts", 12, "http", "heuristic", "")]
    assert "short_prefix 1" in note

def test_step_8_first_endpoint_of_a_file_wins(): ...           # two holding endpoints in one file: the lower line only
def test_step_8_caps_rows_per_call(): ...                       # 11 files each holding → 10 rows (ROUTES_PER_CALL)

def test_step_9_is_cluster_gated_and_carries_via():
    offer = Offer("bff", (), (), http=(HttpRoute("http:GET:/v1/bff-x/list", "Api/Orders.cs", False),
                                       HttpRoute("http:GET:/v1/other", "Api/Other.cs", False)))
    ask = Ask("gw", (), (), endpoints=(ep("/v1/b-x", rewrite="/v1/bff-x"),))
    rows, _ = link(offer, ask, declared=True, clusters={"bff-service": "bff"})
    assert [(r.key, r.provider_path, r.consumer_path, r.line, r.via) for r in rows] == [
        ("http:GET:/v1/bff-x/list", "Api/Orders.cs", "envoy.yaml", 3, "gw:prefix:/v1/b-x")]
    rows, note = link(offer, ask, declared=True, clusters={"bff-service": ""})
    assert rows == () and "cluster_unresolved 1" in note
    rows, note = link(offer, ask, declared=True, clusters={})   # absent name counts the same
    assert rows == () and "cluster_unresolved 1" in note
    assert link(offer, ask, declared=True, clusters={"bff-service": "other"})[0] == ()   # names another provider

def test_step_9_caps_at_50_and_counts_the_rest(): ...           # 60 routes under the rewrite → 50 rows, "gateway_rows_cut 10"
def test_step_9_uses_the_prefix_when_there_is_no_rewrite(): ...
def test_both_steps_spend_the_http_work_budget(monkeypatch): ...   # HTTP_WORK patched to 5: fewer rows, no exception
def test_a_direct_pair_makes_no_row_through_a_rewrite(): ...    # Offer bff + Ask web call /v1/b-x/list → no row (Q6)
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_links_gateway.py --import-mode=prepend -q`
Expected: FAIL (`cannot import name 'GatewayEndpoint'`)

- [x] **Step 3: Implement**

A `_GatewayJoins(offer, ask, clusters)` built only with `declared`, beside `_HttpJoins`: it exposes `count`, `first(cap) -> list[Row]` and `notes()` like `_HttpJoins` (`agentflow/graph_link.py:302`), so `link`'s total, cap and sort code take it unchanged. Step 8: distinct checked `call:` wants (`split_key(key, CALL)`), endpoints grouped by file in `(path, line)` order, each endpoint's prefix checked with `endpoint_prefix_ok` and `safe_path(path)`; an endpoint with fewer than `CROSS_LITERALS` literal segments is skipped and counted once per endpoint in `short_prefix`. Step 9: for each ask endpoint, `clusters.get(cluster, "")`; `""` counts `cluster_unresolved`, another id skips silently; the routes of `offer.http` (checked with `split_key(key, HTTP)`, sorted `(path, key)`) whose template `segments_hold(rewrite or prefix, template, whole=False)`. Charge each endpoint and each route compared to a shared `HTTP_WORK` counter; past it, stop and give no further row. A `Row` of step 9 has `package_path=""` and `via=gw_key(match, prefix)`. Add `via` as the last tie-breaker of `_order`.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2 and `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_link.py --import-mode=prepend -q`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_link.py agentflow/tests/test_graph_links_gateway.py
git commit -m "Join a declared gateway hop in graph_link steps 8 and 9"
```

**Depends on:** Task 1

---

### Task 5: `graph_topology` — names and proposals (pure)

**Files:**
- Create: `agentflow/graph_topology.py`
- Test: `agentflow/tests/test_graph_topology.py` (new)

**Interfaces:**
- Consumes: Task 4's `GatewayEndpoint`, `gateway_holds`, `Want`; `graph_http.split_key`, `literal_segments`, `CROSS_LITERALS`; Task 1's `gw_key` through `graph_link` (re-export or import `graph_model.gw_key` via `graph_link`; the module imports only `graph_link` and `graph_http`).
- Produces: exactly the Contracts block's `PROPOSALS_MAX`, `EVIDENCE_MAX`, `UNMATCHED_MAX`, `EVIDENCE_KINDS`, `Evidence`, `Proposal`, `Unmatched`, `Resolution`, `Proposals`, `tokens`, `common_prefix`, `resolve`, `propose`; plus `EMPTY = Proposals((), 0, (), 0)` and `proposal_id(consumer: str, provider: str) -> str`.

- [x] **Step 1: Write the failing tests**

```python
def test_tokens():
    assert tokens("BffService", "") == ("bff",)
    assert tokens("bff-service", "") == ("bff",)
    assert tokens("API_BFF", "") == ("bff",)
    assert tokens("acme-orders-api", "acme") == ("orders", "api")   # only a leading api is dropped
    assert tokens("api", "") == ("api",)                            # a drop never empties the list

def test_common_prefix():
    assert common_prefix(["acme-web", "acme-bff", "acme-gw"]) == "acme"
    assert common_prefix(["acme-web", "acme-bff"]) == ""            # fewer than 3 labels
    assert common_prefix(["web", "bff", "gw"]) == ""

@pytest.mark.parametrize("name", ["bff-service", "BffService", "API_BFF", "bff"])
def test_resolve_finds_one(name):
    assert resolve(name, ["frontend", "gateway", "bff", "svc-a"]) == Resolution("bff", "", ())

def test_resolve_none_and_ambiguous():
    assert resolve("ledger", ["bff", "web"]) == Resolution("", "none", ())
    assert resolve("payments", ["payments-api", "payments-web"]).reason == "none"   # tokens differ
    assert resolve("payments", ["payments", "Payments"]) == Resolution("", "ambiguous", ("Payments", "payments"))
    assert resolve("bff", ["bff", "bff"]).reason == "ambiguous"     # one label two members share (Review Focus 1)

def test_propose_both_kinds_with_ids_and_evidence():
    eps = [("gateway", GatewayEndpoint("envoy.yaml", 4, "prefix", "/v1/b-x", "/v1/bff-x", "bff-service"))]
    calls = [("frontend", Want("call:GET:/v1/b-x/list", "src/api/orders.ts", 12, False))]
    got = propose(eps, calls, ["frontend", "gateway", "bff"], declared=set())
    assert [(p.consumer, p.provider, p.n) for p in got.proposals] == [
        ("frontend", "gateway", proposal_id("frontend", "gateway")), ("gateway", "bff", proposal_id("gateway", "bff"))]
    assert got.proposals[0].evidence == (Evidence("gateway", "gw:prefix:/v1/b-x", "frontend", "src/api/orders.ts", 12),)
    assert got.proposals[1].evidence == (Evidence("name", "bff-service", "gateway", "envoy.yaml", 4),)
    assert proposal_id("gateway", "bff") == hashlib.sha256(b"gateway -> bff").hexdigest()[:6]

def test_a_declared_pair_and_a_self_pair_are_never_proposed(): ...
def test_a_one_literal_prefix_gives_no_gateway_evidence(): ...
def test_unmatched_lists_none_and_ambiguous_with_candidates(): ...   # sorted (repo, path, line, name)
def test_caps_and_more_counts(): ...   # 7 evidence lines → 5 kept, more 2; 250 pairs → 200, more 50; 60 unmatched → 50, more 10
def test_propose_reads_no_file_and_no_clock(): ...   # module source has no `open(`, `time`, `os`, `Path` (as test_graph_link's purity test)
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_topology.py --import-mode=prepend -q`
Expected: FAIL (`No module named agentflow.graph_topology`)

- [x] **Step 3: Implement**

`tokens`: split on `-`, `_`, `.`, space and lower→upper boundaries (`re.findall(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+", part)` per part), lower-case; drop a first token equal to `common`; drop a trailing `service`, then a leading `api`, each only when another token remains. `common_prefix`: with 3 labels or more, the first token (no common dropped) that more than half of the labels start with, else `""`. `resolve`: compare `tokens(name, c)` with `tokens(label, c)` for `c = common_prefix(labels)`; candidates are the distinct labels that match, sorted; two entries in `labels` that are equal strings count as two matches. `propose`: `name` evidence from each endpoint whose cluster resolves (consumer = gateway label); `gateway` evidence from each `(consumer, call)` × `(gateway, endpoint)` with `consumer != gateway`, `split_key(call.key, CALL)` checked, the endpoint's prefix with `>= CROSS_LITERALS` literal segments and `gateway_holds`. Drop declared and self pairs; group per pair; sort as Contracts says; cut.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2. Expected: PASS. `uvx ruff@0.17.4 check .` and the portability test → PASS.

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_topology.py agentflow/tests/test_graph_topology.py
git commit -m "Add graph_topology: cluster names, resolve and link proposals"
```

**Depends on:** Task 4

---

### Task 6: The links file — `via`, proposals and the pin

**Files:**
- Modify: `agentflow/graph_links.py` (`_TABLES` :45, `_ROW_COLUMNS` :55, `LinkSet` :82, `open_read` :103, `_row` :176, `load` :190, `slice_for` :243, `restricted` :252, `http_gated` :259, `save` :354)
- Modify: `agentflow/graph_pin.py` (:284 `graph_links.save(dest, pinned, topology=False)`)
- Test: `agentflow/tests/test_graph_links.py`, `agentflow/tests/test_graph_pin.py`

**Interfaces:**
- Consumes: Task 4's `Row.via`; Task 5's `Proposals`, `Proposal`, `Evidence`, `Unmatched`, `EMPTY`, `EVIDENCE_KINDS`, caps, `proposal_id`; Task 3's `graph_store._gw_key`; `graph_model.CLUSTER_NAME`; `graph_impact.label(repo)` for a repo's label.
- Produces:
  - `rows` gains `via TEXT NOT NULL DEFAULT ''`; `load` reads a file without the column as `""` (probe `PRAGMA table_info(rows)`); a non-empty `via` failing `_gw_key` drops the row.
  - Optional tables (not in `_TABLES`): `proposals (consumer, provider, n, kind, ref, repo, path, line, more)`, `unmatched (name, reason, candidates, repo, path, line)`, `topology_counts (name TEXT PRIMARY KEY, n INTEGER)`.
  - `LinkSet.topology: graph_topology.Proposals = graph_topology.EMPTY`.
  - `save(path, links, *, topology: bool = True)`: with `topology=False` none of the three tables is created.
  - `slice_for` returns `topology=EMPTY`; `restricted(links, keep)` keeps only proposals whose consumer, provider and every evidence repo are labels of kept repos, and unmatched names whose repo is (dropping a candidate label of no kept repo); `http_gated` keeps `topology` as it is.

Security (security-and-hardening): the links file is untrusted on read; every value is checked, counts are capped, and an unknown column or a junk row never raises.

Label ↔ id rule (Review Focus 1): `save` maps a label to an id through `links.repos` using only labels held by exactly one repo; a proposal whose consumer, provider or an evidence repo is not such a label is not written; an unmatched name's `candidates` are written as the ids of every repo carrying each candidate label. `load` maps ids back with `graph_impact.label`, drops a proposal row whose `n` is not `proposal_id(consumer label, provider label)`, and groups rows per pair (evidence sorted, cut to `EVIDENCE_MAX`).

- [x] **Step 1: Write the failing tests**

```python
def test_via_round_trips_and_an_old_file_reads_as_empty(tmp_path): ...
    # save a LinkSet with one step-9 row (via "gw:prefix:/v1/b-x") and one other; load → same via values;
    # rebuild the file with the pre-slice `rows` DDL (no via column) → every row's via == ""
def test_a_bad_via_drops_the_row(tmp_path): ...            # via "gw:regex:/x" written by hand
def test_proposals_round_trip_in_labels(tmp_path): ...       # topology with 1 proposal (2 evidence), 1 unmatched ambiguous,
    # proposals_more 3, unmatched_more 1 → load gives an equal Proposals
def test_a_file_without_the_topology_tables_opens(tmp_path): ...   # load(...).topology == graph_topology.EMPTY
@pytest.mark.parametrize("column, value", [("n", "zzzzzz"), ("n", "abcdef"), ("kind", "dns"), ("ref", "a.b.c"),
                                           ("path", "../etc/x"), ("line", 0), ("consumer", "nobody"), ("more", -1)])
def test_a_hostile_proposal_row_is_dropped(tmp_path, column, value): ...
def test_proposal_rows_are_capped_on_read(tmp_path): ...    # PROPOSALS_MAX * EVIDENCE_MAX + 50 rows → at most PROPOSALS_MAX proposals
def test_a_label_two_repos_share_is_not_written(tmp_path): ...     # Review Focus 1
def test_save_without_topology_creates_no_topology_table(tmp_path): ...   # sqlite_master has no proposals/unmatched/topology_counts
def test_restricted_filters_proposals_by_kept_labels(): ...

# test_graph_pin.py
def test_a_pinned_links_file_holds_no_proposals(...): ...   # pin a run in a workspace whose links.sqlite has proposals:
    # the run's links.sqlite has rows with via, and sqlite_master lists no proposals, unmatched or topology_counts
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_links.py agentflow/tests/test_graph_pin.py --import-mode=prepend -q`
Expected: FAIL (`LinkSet` has no `topology`; `Row` lacks `via` in the file)

- [x] **Step 3: Implement**

`open_read` still requires only `_TABLES`. `load` reads the optional tables when `sqlite_master` lists them, with `LIMIT PROPOSALS_MAX * EVIDENCE_MAX + 1` and `LIMIT UNMATCHED_MAX + 1`; values through the existing `_text`/`_fullmatch` helpers, `ref` with `CLUSTER_NAME.fullmatch` for `name` and `graph_store._gw_key` for `gateway`, `path` with `safe_path`, ints with `type(x) is int` and `1 <= line`. Write order in `save`: the existing tables, then (with `topology`) the three tables in one transaction.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2, and `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py --import-mode=prepend -q` (no regression). Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_links.py agentflow/graph_pin.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_pin.py
git commit -m "Store link proposals and the gateway rows' via in links.sqlite, never in a run's pin"
```

**Depends on:** Task 3, Task 5

---

### Task 7: The relink — cluster sets, gateway rows and proposals

**Files:**
- Modify: `agentflow/graph_store.py` (`offer` :1196 and `ask` :1292: both fill `endpoints` from `endpoints_of(conn)` as `GatewayEndpoint`s)
- Modify: `agentflow/graph_workspace.py` (`_join` :698, `relink` :600)
- Create: `agentflow/tests/fixtures/graph/k9d-topology/{frontend,bff,svc-a}` (see File Structure)
- Test: `agentflow/tests/test_graph_links_gateway.py` (workspace part)

**Interfaces:**
- Consumes: Tasks 3–6.
- Produces:
  - `graph_workspace._clusters(stores: Mapping[str, _Store], labels: Mapping[str, str]) -> dict[str, str]`: every cluster name of every read store's endpoints → the one id `graph_topology.resolve(name, list(labels.values()))` names (label → id only when the label is unique), else `""`. Built once per relink, passed as `clusters=` to each declared `link` call.
  - `_join` sets `LinkSet.topology`: `graph_topology.propose(endpoints, calls, labels, declared)` over the stores read in this relink (`endpoints` from `reads["offer"].endpoints`, `calls` from `reads["ask"].wants` with a `call:` key, `declared` the label pairs of `calls`), merged with `old.topology`'s proposals whose consumer and provider are both labels of stores *not* read now, and its unmatched names whose gateway was not read now; then re-sorted and re-cut. All under `_check(deadline)`.
  - A store's reads for proposals: every linked member's offer and ask are read when any pair is fresh (a member none of whose pairs is fresh keeps its old proposals by the rule above).

- [x] **Step 1: Write the failing tests**

```python
TOPO = ENGINE / "tests" / "fixtures" / "graph" / "k9d-topology"

def make_topo(tmp_path, calls=("frontend -> gateway", "gateway -> bff"), extra=()): ...
    # as test_graph_k9d.make_shop: copy TOPO's four repos (+ extra empty-pack repos), pack graph on, write_user(calls),
    # build_all(), relink()

def test_two_declared_hops_give_rows_on_both_pairs(tmp_path):   # success criterion 2
    topo = make_topo(tmp_path)
    rows = {(r.consumer, r.provider, r.key, r.via) for r in links().rows if r.grain == "http"}
    assert (topo.id("frontend"), topo.id("gateway"), "gw:prefix:/v1/b-x", "") in rows
    assert (topo.id("gateway"), topo.id("bff"), "http:GET:/v1/bff-x/list", "gw:prefix:/v1/b-x") in rows

@pytest.mark.parametrize("calls, gone", [(("gateway -> bff",), "frontend"), (("frontend -> gateway",), "bff")])
def test_without_a_line_that_hop_has_no_row(tmp_path, calls, gone): ...
def test_a_direct_line_makes_no_row_through_the_gateway(tmp_path): ...   # calls=("frontend -> bff",) → no http row
def test_a_cluster_that_names_no_member_links_nothing(tmp_path): ...     # svc-a cluster "ledger": pair note "cluster_unresolved"
def test_proposals_at_relink(tmp_path):                                  # success criterion 3 (data part)
    make_topo(tmp_path, calls=())
    got = {(p.consumer, p.provider, tuple(e.kind for e in p.evidence)) for p in links().topology.proposals}
    assert ("gateway", "bff", ("name",)) in got and ("frontend", "gateway", ("gateway",)) in got
    assert all((p.consumer, p.provider) != ("frontend", "bff") for p in links().topology.proposals)
def test_an_ambiguous_cluster_is_unmatched_and_never_proposed(tmp_path): ...
    # extra=("payments", "payments-service") → unmatched "payments", reason "ambiguous",
    # candidates ("payments", "payments-service"); no proposal names either; without them: reason "none"
def test_a_declared_pair_is_not_proposed(tmp_path): ...
def test_share_none_member_is_never_proposed(tmp_path): ...
def test_a_focused_relink_keeps_proposals_it_did_not_read(tmp_path): ...       # Review Focus 5: relink(focus=svc-a)
    # keeps gateway -> bff; then remove bff-service from envoy.yaml, rebuild gateway, relink(focus=gateway) → gone
def test_the_frontend_store_offers_no_endpoints_and_the_gateway_both(tmp_path): ...   # offer/ask endpoints
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_links_gateway.py --import-mode=prepend -q`
Expected: FAIL (no gateway rows; `topology` empty)

- [x] **Step 3: Implement** as Interfaces says; keep `_join`'s two passes, passing `clusters=` only in the declared pass.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2 and `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_k9d.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_store.py agentflow/graph_workspace.py agentflow/tests/fixtures/graph/k9d-topology agentflow/tests/test_graph_links_gateway.py
git commit -m "Join declared gateway hops and compute link proposals at relink"
```

**Depends on:** Task 6

---

### Task 8: The flow across a gateway

**Files:**
- Modify: `agentflow/graph_walk.py` (`_flow_label` :594, `_Out.crossings` :1125, `_Out.run` :1157, `_Out.dnodes` :1183; new `gateway_label`, `_Out.gateway_crossings`)
- Test: `agentflow/tests/test_graph_links_gateway.py` (flow part)

**Interfaces:**
- Consumes: Task 3's `endpoints_of`, Task 4's `gateway_rewrite`, `same_template`, Task 6's `Row.via`, Task 7's fixture workspace.
- Produces:
  - `graph_walk.gateway_label(ep: graph_store.StoredEndpoint | None, key: str) -> str`: `gateway <match> <prefix> to <cluster>` (`to`, not `->`: `graph_diagram.clean` drops `>`) + (` rewrite <rewrite>` when set), through `graph_diagram.clean`; with `ep` None, `gateway <match> <prefix>` from the key alone. `_Out` uses it (looking the endpoint up by node id in `endpoints_of(conn, node.path)`, cached per path) for a route node whose name starts `gw:`.
  - `_Out.gateway_crossings(node: Node, final: bool) -> list[_Step]`: for a `gw:` route node, the rows with `consumer == self.member`, `consumer_path == node.path`, `via == node.name`, `grain == "http"`, a linked provider and `graph_impact.safe_row`; when the walk entered the node from a call, only the rows whose route template `same_template(gateway_rewrite(ep, call_template), row_template)`; landing and terminal handling as `crossings` does. The entering call's template is recorded by `crossings` in `root.entered[there.prefix + landing.id]` when the landing is a `gw:` node.
  - Nothing runs without `root.opener` (inside a run the flow stops at the first link, as today).

- [x] **Step 1: Write the failing tests**

```python
FRONTEND_ENTRY = "screen:/orders"   # the React Router screen of frontend/src/pages/orders.tsx; Task 11 reuses it

def test_flow_crosses_the_gateway_to_the_bff_handler(tmp_path, capsys):   # success criterion 2
    topo = make_topo(tmp_path)
    reply = flow_json(capsys, topo.repos["frontend"], FRONTEND_ENTRY)
    labels = [(n["repo"], n["label"]) for n in reply["nodes"]]
    assert ("gateway", "gateway prefix /v1/b-x to bff-service rewrite /v1/bff-x") in labels
    assert ("bff", "route GET /v1/bff-x/list") in labels
    assert ("bff", "route GET /v1/bff-x/:") not in labels      # only the rewritten template's route
    assert any(n["repo"] == "bff" and n["label"].startswith("symbol") for n in reply["nodes"])   # the handler
    out = cli(capsys, topo.repos["frontend"], "flow", FRONTEND_ENTRY)[1]
    assert "declared frontend -> gateway" in out and "declared gateway -> bff" in out

def test_flow_stops_at_the_endpoint_without_the_second_line(tmp_path, capsys): ...
def test_a_flow_started_at_the_endpoint_follows_every_row(tmp_path, capsys): ...   # in gateway repo, "gw:prefix:/v1/b-x"
def test_two_endpoints_on_one_json_line_follow_only_their_own_rows(tmp_path, capsys): ...   # edge.envoy.json (Decision 68)
def test_a_call_covered_only_by_a_proposal_leaves_the_repository(tmp_path, capsys): ...   # calls=(): "-> leaves repository" (Decision 64)
def test_inside_a_run_the_flow_stops_at_the_first_link(tmp_path, capsys, monkeypatch): ...   # as test_graph_k9d's in-run test
def test_flow_json_adds_no_field(tmp_path, capsys): ...   # node and edge key sets equal those of a K9d-flow reply
```

If `graph card` on the built frontend prints a different key for that screen, change only `FRONTEND_ENTRY`.

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_links_gateway.py -k flow --import-mode=prepend -q`
Expected: FAIL (the walk stops at the gateway endpoint)

- [x] **Step 3: Implement** as Interfaces says; in `run`, `steps += walker.gateway_crossings(node, layer >= self.depth)` beside `crossings`.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2 (without `-k`), and `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_k9d.py agentflow/tests/test_graph_walk.py --import-mode=prepend -q`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/graph_walk.py agentflow/tests/test_graph_links_gateway.py
git commit -m "Follow a flow across a declared gateway's rewrite"
```

**Depends on:** Task 7

---

### Task 9: `append_calls` and `graph links propose|confirm`

**Files:**
- Modify: `agentflow/config_edit.py` (new `append_calls`, beside `save_user` :1471)
- Modify: `agentflow/graph_report.py` (new `propose_lines`, `propose_json`)
- Modify: `agentflow/flow.py` (the `graph` subparsers near :1604-1681: `links` with `propose [--json]` and `confirm N [N ...]`; `cmd_graph` :2239 dispatches `links` before `_find_repo`)
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_graph_links_gateway.py` (CLI part)

**Interfaces:**
- Consumes: Task 6's `LinkSet.topology`, `graph_links.load`, `links_path`; Task 5's `Proposals`; `graph_workspace.enabled()`, `call_lines()`; `layers.workspace_settings`, `layers.MAX_WORKSPACE_ENTRIES`; `config_edit.read_user`, `propose_user`, `save_user`, `EditError`, `Refused`, `Conflict`.
- Produces:
  - `config_edit.append_calls(lines: Sequence[str], path: Path | None = None) -> tuple[tuple[str, ...], tuple[str, ...]]` per Contracts. Built on `read_user` → the current `workspace.calls` list → normalise each new line as `layers._call_lines` does → `propose_user(digest, [{"key": "workspace.calls", "value": new_list}], path=path)` → `save_user`. Raises `Refused` first when `AGENTFLOW_RUN` or `AGENTFLOW_GRAPH_SNAPSHOT` is in `os.environ`; `EditError(f"line {i}: ...")` (1-based, never the text) for a bad line or a result past `MAX_WORKSPACE_ENTRIES`.
  - `graph_report.propose_json(top: Proposals) -> dict` and `propose_lines(top: Proposals) -> list[str]` with exactly the Contracts' JSON keys and text form; every string through `printable`.
  - CLI messages: `no proposals (the workspace graph is off)`, `no proposals (no links file: run agentflow graph build --all)`, `added: <line>`, `already there: <line>`, `links follow at the next relink: agentflow graph build --all`.

Security (security-and-hardening): `confirm` writes only the user file, through `save_user` (no symlink followed, `Conflict` on a concurrent edit); it opens no sibling store, runs no relink, takes no refresh lock (Decision 66). `agents.GRAPH_READ` does not gain `links`; `graph_mcp` gains no tool.

- [x] **Step 1: Write the failing tests**

```python
# test_config_edit.py
def test_append_calls_adds_and_reports_already_there(tmp_path, monkeypatch):
    user = write_user_file(tmp_path, "workspace:\n  calls:\n    - web -> api  # kept comment\n")
    assert config_edit.append_calls(["gateway -> bff", "web -> api"], user) == (("gateway -> bff",), ("web -> api",))
    text = user.read_text()
    assert "# kept comment" in text and "gateway -> bff" in text
    assert config_edit.append_calls(["gateway -> bff"], user) == ((), ("gateway -> bff",))
def test_append_calls_creates_the_list(tmp_path): ...
def test_append_calls_is_all_or_nothing(tmp_path): ...   # ["a -> b", "not a line"] → EditError mentioning "line 2", file unchanged
def test_append_calls_refuses_past_the_entry_cap(tmp_path, monkeypatch): ...
@pytest.mark.parametrize("name", ["AGENTFLOW_RUN", "AGENTFLOW_GRAPH_SNAPSHOT"])
def test_append_calls_refuses_inside_a_run(tmp_path, monkeypatch, name): ...   # Refused, file unchanged
def test_append_calls_never_follows_a_symlinked_user_file(tmp_path): ...       # EditError; the link target unchanged

# test_graph_links_gateway.py (CLI)
def test_propose_text_and_json(tmp_path, capsys):   # success criterion 3
    topo = make_topo(tmp_path, calls=())
    code, out = cli(capsys, topo.repos["frontend"], "links", "propose", "--json")
    reply = json.loads(out)
    assert code == 0 and set(reply) == {"proposals", "more", "unmatched", "unmatched_more"}
    assert {p["line"] for p in reply["proposals"]} >= {"gateway -> bff", "frontend -> gateway"}
    assert set(reply["proposals"][0]) == {"n", "line", "consumer", "provider", "evidence", "evidence_more"}
    code, out = cli(capsys, topo.repos["frontend"], "links", "propose")
    assert re.search(r"^[0-9a-f]{6}  gateway -> bff$", out, re.M)
    assert re.search(r"^  name  bff-service  gateway  envoy\.yaml:\d+$", out, re.M)
def test_confirm_writes_the_lines_then_reports_already_there(tmp_path, capsys): ...
def test_confirm_refuses_an_unknown_id_with_nothing_written(tmp_path, capsys): ...   # exit 2; "zzzzzz" (grammar) and "abcdef" (absent)
def test_confirm_refuses_an_id_two_pairs_share(tmp_path, capsys, monkeypatch): ...  # patch proposal_id to collide → exit 2
@pytest.mark.parametrize("cmd", [["propose"], ["confirm", "abcdef"]])
@pytest.mark.parametrize("name", ["AGENTFLOW_RUN", "AGENTFLOW_GRAPH_SNAPSHOT"])
def test_links_commands_refuse_inside_a_run(tmp_path, capsys, monkeypatch, cmd, name): ...   # exit 2, exact message
def test_propose_with_the_graph_off_or_no_links_file(tmp_path, capsys): ...   # exit 0, the two sentences; --json empty object
def test_confirm_on_an_unusable_links_file_exits_1(tmp_path, capsys): ...
def test_propose_drops_a_pair_declared_since_the_relink(tmp_path, capsys): ...
def test_links_is_no_read_only_graph_command_and_no_mcp_tool():
    assert "links" not in agents.GRAPH_READ
    assert not any("links" in t["name"] for t in graph_mcp.TOOLS)   # use graph_mcp's real tool list name
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_graph_links_gateway.py -k "append_calls or propose or confirm or links_" --import-mode=prepend -q`
Expected: FAIL (`append_calls` not defined; `invalid choice: 'links'`)

- [x] **Step 3: Implement** as Interfaces says. `cmd_graph` handles `links` first: the in-run refusal (exit 2) before anything is read; then `graph_workspace.enabled()`, then `graph_links.load(links_path())` (missing file → the no-links sentence; `graph_store.Unusable` → exit 1), then drop pairs declared now (`(line.consumer, line.provider)` of `call_lines()`). `confirm` validates every id against `[0-9a-f]{6}` and the current list (absent or held by two pairs → exit 2) before `append_calls`.

- [x] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2 without `-k`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/config_edit.py agentflow/graph_report.py agentflow/flow.py agentflow/tests/test_config_edit.py agentflow/tests/test_graph_links_gateway.py
git commit -m "Add graph links propose and confirm, and config_edit.append_calls"
```

**Depends on:** Task 7

---

### Task 10: Proposed edges on the map

**Files:**
- Modify: `agentflow/graph_walk.py` (`DEdge` :72 gains `proposal`; `repos` :1781)
- Modify: `agentflow/graph_diagram.py` (`as_json` :348)
- Modify: `agentflow/graph_view.py` (the `repos` view keeps `topology` through `restricted`/`http_gated`, and passes `allowed_calls()` as today; no route added)
- Modify: `agentflow/dashboard_ui/graph_map.js` (`drawMap` :670: an `opts.onEdge(edge)` callback on a click of an edge with `proposal`), `agentflow/dashboard_ui/graph.js` (new `showProposal(edge, host)`)
- Test: `agentflow/tests/test_graph_diagram.py`, `agentflow/tests/test_graph_view.py`, `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 6's `LinkSet.topology`; Task 5's `Proposal`.
- Produces:
  - `DEdge.proposal: graph_topology.Proposal | None = None`.
  - `repos(links, declared)`: for each proposal whose consumer and provider labels each name exactly one repo of `links.repos` and whose `(consumer id, provider id)` is not in `declared`, one `DEdge(f"repo:{c}", f"repo:{p}", "link", "proposed", heuristic=False, proposed=True, proposal=p)`, beside any declared edge of the same pair.
  - `as_json` edge key `"proposal": {"n", "line": f"{consumer} -> {provider}", "evidence": [{"kind", "ref", "repo", "path", "line"}], "evidence_more", "command": f"agentflow graph links confirm {n}"}` only on an edge with `proposed` and a `proposal`; every string through `clean`.
  - `graph.js` `showProposal(edge, host)`: heading `proposed <line>`, one row per evidence line `<kind>  <ref>  <repo>  <path>:<line>`, `and N more` when non-zero, and the command in a `<code>` element; every value set with `textContent`.

- [ ] **Step 1: Write the failing tests**

```python
# test_graph_diagram.py (linkset_with, http_row and prop are local helpers that build a LinkSet, a Row and a Proposal)
def test_a_proposed_edge_sends_its_proposal_and_a_declared_one_none():
    links = linkset_with(rows=[http_row("web", "gw")], topology=Proposals((prop("gw", "bff"),), 0, (), 0))
    reply = graph_diagram.as_json(graph_diagram.build(graph_walk.repos(links, frozenset())))
    proposed = [e for e in reply["edges"] if e["proposed"]]
    assert len(proposed) == 1 and proposed[0]["dashed"] is True and proposed[0]["label"] == "proposed"
    assert proposed[0]["proposal"]["command"] == f"agentflow graph links confirm {proposed[0]['proposal']['n']}"
    assert set(proposed[0]["proposal"]) == {"n", "line", "evidence", "evidence_more", "command"}
    assert all("proposal" not in e for e in reply["edges"] if not e["proposed"])
def test_a_declared_proposal_is_not_drawn(): ...
def test_a_proposal_naming_a_shared_label_is_not_drawn(): ...

# test_graph_view.py
def test_repos_answer_carries_proposals_and_the_routes_are_unchanged(...): ...   # GET /api/graph?view=repos; the route
    # table and GET /api/graph/node behave as before (Decision 67)

# test_dashboard_js.py
def test_graph_proposed_edge_panel_sets_text_only(): ...   # run showProposal with "<img onerror=x>" in ref: the DOM stub
    # holds it as text; the command row reads "agentflow graph links confirm abc123"
# and extend test_graph_source_scan / test_graph_js_labels_are_text so they cover showProposal
```

- [ ] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py agentflow/tests/test_dashboard_js.py -k "proposal or proposed or graph" --import-mode=prepend -q`
Expected: FAIL (no proposed edge; `showProposal` not defined)

- [ ] **Step 3: Implement** as Interfaces says. `graph_diagram.build`'s cap must not drop a proposed edge for a kept pair of nodes (it keeps edges whose ends it keeps).

- [ ] **Step 4: Run the tests to verify they pass**

Run: the command of Step 2 without `-k`. Expected: PASS. `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/graph_walk.py agentflow/graph_diagram.py agentflow/graph_view.py agentflow/dashboard_ui/graph_map.js agentflow/dashboard_ui/graph.js agentflow/tests/test_graph_diagram.py agentflow/tests/test_graph_view.py agentflow/tests/test_dashboard_js.py
git commit -m "Draw link proposals dashed in the repos map with their evidence"
```

**Depends on:** Task 6

---

### Task 11: The leak test, the docs and the release

**Files:**
- Test: `agentflow/tests/test_graph_links_gateway.py` (leak and no-silent-link tests)
- Modify: `docs/agentflow-playbook.md` (§17 "Several repositories": the gateway hop and `graph links propose|confirm`; §18: a new `### Gateways and proposals (K9d-topology)` after "Topology and messages (K9d-flow)"; §10 cheat sheet: the two commands)
- Modify: `CLAUDE.md` (the Commands block: `graph links propose|confirm`; one K9d-topology paragraph after K9d-flow's) and `ARCHITECTURES.md` §5 module table (`graph_gateway.py`, `graph_topology.py`)
- Not modified: `backlog.yml`. The backlog file is the runner's own (a run's agent may not write it, so the build stopped `blocked` on it). The two follow-up items (`graph links export|import`, the card's `calls`/`called_by`, Decision 50 with message and gRPC proposals; and the flow-style YAML reader, Decision 63) stay listed in the proposal's "Out of scope (deferred)" and are named in this task's result summary, so a person adds them with `agentflow backlog add` after the merge.
- Modify: `CHANGELOG.md`, `pyproject.toml` (`version = "3.57"`), `agentflow/pack.py` (`ENGINE_VERSION = "3.57"`)

**Interfaces:**
- Consumes: everything above; `test_graph_k9d.leaks_in` (import it).

- [ ] **Step 1: Write the failing tests**

```python
LEAKS = ("10.1.2.3", "8443", "shop.example.test", "bff.internal.test", "9000", "https://", "http://")

def test_no_machine_detail_anywhere(tmp_path, capsys):   # success criteria 1 and 4
    topo = make_topo(tmp_path)
    texts = [repr(sql(topo.repos["gateway"], "SELECT * FROM nodes")), repr(sql(topo.repos["gateway"], "SELECT * FROM endpoints")),
             repr(sql(topo.repos["gateway"], "SELECT note FROM files")), repr(links()),
             cli(capsys, topo.repos["frontend"], "links", "propose", "--json")[1],
             cli(capsys, topo.repos["frontend"], "flow", FRONTEND_ENTRY)[1],
             cli(capsys, topo.repos["gateway"], "status")[1]]
    for text in texts:
        assert not [leak for leak in LEAKS if leak in text]

def test_no_proposal_reaches_a_row_a_prompt_or_a_pin(tmp_path, capsys, monkeypatch):   # success criterion 5
    topo = make_topo(tmp_path, calls=())
    assert not [r for r in links().rows if r.grain == "http"]
    # the context pack and the plan prompt's "Used outside this repository" group for the frontend name no gateway/bff
    # (as test_graph_k9d.test_without_the_line_no_impact_or_context_pack_names_the_other_side), and a pinned run's
    # links.sqlite lists no topology table
```

- [ ] **Step 2: Run the tests to verify they pass or fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_links_gateway.py --import-mode=prepend -q`
Expected: PASS if Tasks 2–10 hold; a failure here is a leak to fix in the owning task's module, not in the test.

- [ ] **Step 3: Write the docs and the changelog line**

`CHANGELOG.md` `## [Unreleased]` → `### Added`: one line for the Envoy reader, the gateway hop, `graph links propose|confirm` and the dashed proposals. Then the release: rename `## [Unreleased]` to `## [3.57] - <today>` and open a fresh empty `## [Unreleased]` above it; set both versions to `3.57` (bump past `main` again if `main` has moved past 3.56 by then). No engine prompt text changes, so no `pack_fix` `Retired` entry. No config key, so no playbook §14 line.

- [ ] **Step 4: Run the release checks**

Run:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS
- `bin/agentflow validate` → `0 warnings`
- `git diff --exit-code -- agentflow/tests/fixtures/explain/` → no output
- `uvx ruff@0.17.4 check .` → `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/tests/test_graph_links_gateway.py docs/agentflow-playbook.md CLAUDE.md ARCHITECTURES.md CHANGELOG.md pyproject.toml agentflow/pack.py
git commit -m "Document K9d-topology and release 3.57"
```

**Depends on:** Task 8, Task 9, Task 10
