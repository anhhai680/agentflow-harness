# Issue #145 — C# and TypeScript constant paths and same-repository HTTP client wrappers: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Read a C# or TypeScript/JavaScript client call whose path is a constant (cross-file in the same repository,
through one local or one helper call), read same-repository wrappers of a known client as clients, and count every
call whose path does not resolve, so the consumers in #145 get `http` rows on their declared pairs.

**Architecture:** The worker records three new fact kinds per file: constants (path- or URL-shaped values only),
wrappers, and call sites whose path is pending. Two new worker-side modules, `graph_paths_csharp.py` and
`graph_paths_script.py`, read them, and the two HTTP readers call them where they used to return early. Resolution
is pure (`graph_resolve.resolved_calls`). It joins a file's sites to other files' `const:` and `wrap:` keys and gives
ordinary `Call`s. `graph_build` stores those calls and their counts in two store tables, and stores their `call:`
and `httpseg:` keys as derived wants. Every reader of a file's calls (edges, `graph show`, flows, the ask) therefore
picks them up.

**Tech Stack:** Python 3.12 stdlib + `pyyaml` (engine), SQLite, the graph worker's tree-sitter walkers (`graph_syntax_csharp.py`, `graph_syntax.py`), pytest with the suite's `exact` worker fixture and fake `gh`.

**Spec:** `docs/agentflow-issue-145-proposal.md` (read by section: `grep -n '^#'`). It amends
`docs/specs/agentflow-knowledge-graph-k3c.md`, whose rules hold except where the spec says otherwise. **The spec's
Open Questions are settled** (run answers, 2026-12-09):
- **Q1 = A.** A constant defined in several files resolves when every definition's stored value (and shape) is the
  same. Different values give no path, and the call counts `calls_unresolved`. `MAX_SAME_NAME` (8) still caps the
  providers.
- **Q2 = A.** A call site whose argument resolves to a `path`-shaped constant, but whose name has no known client and
  no same-repository wrapper, counts `calls_no_client`. The count is resolve-time, stored in `resolve_counts`, and
  shown in `graph status` only (text when not 0, always in `--json`). It reaches no prompt and no row. Q2 = A adds
  `no_client` to the `Resolved` record and the name `"calls_no_client"` to `resolve_counts`.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. `graph_paths_csharp.py` and `graph_paths_script.py` import only
  `agentflow.graph_http` and `agentflow.graph_model` (never `yaml` or `tree_sitter`; they get nodes from the walker).
  The worker's pins and `graph_worker.py.lock` do not change.
- No project strings in the engine (`test_portability.py` `DENYLIST`). Fixture names are invented or the issue's own
  shapes (`ActionUrl`, `GetFullLink`, `CallAPIGetAsync`, `ConfigUrlApi`), and they live only under `agentflow/tests/`.
- The golden files `agentflow/tests/fixtures/explain/*.txt` never change.
- No config key, event, signal, prompt text, PR body section, dashboard view or MCP tool shape. Every call stays
  `heuristic`. The match rule, `ROUTES_PER_CALL` (10), `CROSS_LITERALS` (2), the `workspace.calls` gate and the token
  rule are unchanged.
- Caps (`graph_model`): `MAX_CONSTS = 2000`, `CONST_MEMBERS = 2000`, `MAX_WRAPPERS = 256`, `MAX_CALL_SITES = 5000`,
  `CHAIN_MAX = 4` (identifiers in a name or a reference), `SITE_ARGS_MAX = 8` (arguments of a site, and names in a
  helper part), `ARG_PARTS_MAX = 33` (parts of one argument, `2 * OPERANDS_MAX + 1`). In `graph_resolve`:
  `CONST_LOOKUPS = 2000`, and `MAX_SAME_NAME = 8` is reused.
- `EXTRACTOR_VERSIONS`: `"csharp": "6"`; `"typescript"`, `"tsx"`, `"javascript"`: `"7"`.
- Name grammar: `CONST_NAME = re.compile(r"[A-Za-z_$][A-Za-z0-9_$]{0,99}(?:\.[A-Za-z_$][A-Za-z0-9_$]{0,99}){0,3}")`.
  `WRAPPER_NAME` is one such identifier, with no dot. A TypeScript const object is therefore read 3 member levels below
  its name (`X.a.b.c`), so the name has at most 4 parts.
- Keys: `const:csharp:<name>`, `const:js:<name>`, `wrap:csharp:<name>/<n>`, `wrap:js:<name>/<n>`. The family is
  `csharp` for `csharp` and `js` for `typescript`, `tsx` and `javascript`. No `const:` or `wrap:` key is ever a link
  key, an offer, an ask, a row or a links-file value.
- Store tables are created on write-open (no `SCHEMA_VERSION` bump). A store, or a cached facts row, without them
  reads as "none".
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task, with no `noqa`.
- Security: the slice widens the worker's readers of untrusted bytes. Tasks 2–7 and 10 are planned and reviewed with
  the `security-and-hardening` skill, and the final review uses the `security-auditor` agent. This holds even though
  no `overlays.security.when_paths` file changes.
- Version: this PR bumps `3.59` → `3.60` in `pyproject.toml` and `agentflow/pack.py` together (Task 11).

## Review Focus

1. **Helper calls counted as lost clients.** `GetFullLink(ActionUrl.API_Product, ActionUrl.X, args)` is itself an
   invocation whose arguments resolve to a path constant. If it kept its own site, every helper would count
   `calls_no_client`. A person expects the helper to be read only as part of the call that uses it. Test in Task 3
   (`test_a_helper_invocation_records_no_site_of_its_own`) and Task 5 (the TypeScript twin).
2. **A route registration read as a wrapper call.** Take `router.get("/v1/x", handler)` in an Express file, plus a
   planted wrapper named `get`. The route must not become a call. Invocations on a router receiver record no site.
   Test in Task 5 (`test_a_router_registration_is_never_a_site`).
3. **A plain-variable argument used to be silent.** `GetAsync(uri)`, where `uri` is a parameter, a reassigned local
   or an unknown name, must now count `calls_unresolved` exactly once. A wrapper's own forwarding call must count
   nothing. Tests in Task 3 (`test_a_plain_variable_now_counts_unresolved`) and Task 4
   (`test_the_forwarding_call_is_neither_a_call_nor_a_count`).
4. **The build forgets derived wants.** `_derive` and the changed-path loop rewrite a file's keys with
   `set_keys(..., wanted(path, facts))`, which would wipe the `call:`/`httpseg:` wants a C# file's resolved calls
   added. A later route change would then not re-resolve it, and the ask would lose its rows. Test in Task 8
   (`test_a_controller_change_keeps_the_resolved_call_wants`).
5. **Secrets inside stored argument text.** A site's finished or pending text part is new stored text. A query string,
   credentials in a URL, or a token-shaped segment must never reach the store. Test in Task 2
   (`test_clean_parts_drops_authority_query_and_tokens`) and the leak test in Task 10.

---

## File Structure

| File | Responsibility | Interface added | Imported by |
|---|---|---|---|
| `agentflow/graph_model.py` | records, caps, grammars, versions, `check_facts`, `to_json` | `Const`, `Wrapper`, `CallSite`, `Arg`, `Part`, `Facts.consts/wrappers/sites`, `CONST_SHAPES`, `PART_KINDS`, `CONST_NAME`, `WRAPPER_NAME`, `SITE_TEXT`, caps | everything graph |
| `agentflow/graph_http.py` | pure shared helpers for values and parts; `Found` keeps the new facts and cuts them | `path_shape`, `const_value`, `clean_parts`, `template_parts`, `Found.consts/wrappers/sites`, notes `consts_cut`, `wrappers_cut`, `call_sites_cut` | the readers |
| `agentflow/graph_paths_csharp.py` (new, worker) | C# constants, method scopes (parameters, locals bound once), path arguments, wrapper candidates | `constants`, `Consts`, `Scope`, `Ctx`, `Path`, `argument`, `parameters` | `graph_http_csharp.py` |
| `agentflow/graph_paths_script.py` (new, worker) | the same for TypeScript/TSX/JavaScript, with import un-aliasing | same names | `graph_http_script.py` |
| `agentflow/graph_http_csharp.py` | the hook: pending client calls, non-client sites, wrappers, helper suppression | `read(...)` unchanged signature | `graph_syntax_csharp.py` |
| `agentflow/graph_http_script.py` | the same hook for TS/JS | `read(...)` unchanged signature | `graph_syntax.py` |
| `agentflow/graph_syntax_csharp.py`, `agentflow/graph_syntax.py` | pass `consts`, `wrappers`, `sites` into `Facts` | — | worker |
| `agentflow/graph_resolve.py` | `const:`/`wrap:` keys, `resolved_calls`, `derived_wants`, resolved calls in `resolve` | `Resolved`, `resolved_calls`, `derived_wants`, `CONST_LOOKUPS`, `resolve(..., resolved=None)` | `graph_build` |
| `agentflow/graph_build.py` | store resolved calls, counts and derived wants; keep wants in `_derive` | — | — |
| `agentflow/graph_store.py` | tables, `set_resolved`, `resolved_of`, `set_wants`, `set_provides`, readers merge resolved calls, counts | see Task 8 | build, report, walk, link |
| `agentflow/graph_report.py` | `calls_unresolved` / `calls_no_client` in status text and JSON | — | `flow` |

Test files: `test_graph_model.py`, `test_graph_http.py`, `test_graph_syntax_csharp.py`, `test_graph_syntax.py`,
`test_graph_resolve_consts.py` (new; it reuses `Idx` from `test_graph_resolve.py`), `test_graph_store.py`,
`test_graph_build.py`, `test_graph_cli.py`, `test_graph_issue145.py` (new: the fixture workspace end to end, plus the
leak and hostile builds).

Fixture workspace `agentflow/tests/fixtures/graph/issue-145/` (Task 10):
- `provider/Api/XController.cs`: `[ApiController] [Route("v1/x")]` class with `[HttpGet("listbyids")] ListByIds()`.
  Plus `provider/Provider.csproj`.
- `consumer/Urls/ActionUrl.cs`: `public static class ActionUrl` with `public const string API_Product = "Product";` and
  `public const string Product_X_ListByIds = "/v1/x/listbyids?{0}";`.
- `consumer/Urls/UrlHelper.cs`: `public string GetFullLink(string api, string action, string args)`, which returns a
  string with no client call.
- `consumer/Http/ApiRequest.cs`: `CallAPIGetAsync(string pURI)` returning `await _client.GetAsync($"{_base}{pURI}")`.
- `consumer/Services/ProductService.cs`: `var url = _urls.GetFullLink(ActionUrl.API_Product, ActionUrl.Product_X_ListByIds, args); return await _apiRequest.CallAPIGetAsync(url);`
- `consumer/Consumer.csproj`.
- `frontend/src/config/url-api.ts`: `export const ConfigUrlApi = { Urls: { ListByIds: "/v1/x/listbyids" } } as const;`
- `frontend/src/services/base.service.ts`: imports `HttpClient` from `@angular/common/http`, and
  `get(url: string) { return this.http.get(this.baseUrl + url); }`.
- `frontend/src/services/product.service.ts`: `extends BaseService`, with
  `list() { return this.get(ConfigUrlApi.Urls.ListByIds); }` and no Angular import.
- `frontend/package.json`.
- `lib/Lib/ApiRequest.cs`: the same `CallAPIGetAsync` wrapper, plus `lib/Lib.csproj` (`<PackageId>Acme.Lib</PackageId>`).
- `bff/Services/ProductService.cs`: calls `_apiRequest.CallAPIGetAsync(ActionUrl.Product_X_ListByIds)`, with its own
  `bff/Urls/ActionUrl.cs`, plus `bff/Bff.csproj` with `<PackageReference Include="Acme.Lib" />`.

---

### Task 1: The records, caps and `check_facts`

**Files:**
- Modify: `agentflow/graph_model.py` (`EXTRACTOR_VERSIONS` :29, caps :68-80, `LATE_FIELDS` :78, `Facts` :233, `to_json` :469, `check_facts` :767)
- Test: `agentflow/tests/test_graph_model.py`, plus any test that pins an extractor version string (`grep -rn 'EXTRACTOR_VERSIONS\|"csharp": "5"' agentflow/tests`)

**Interfaces:**
- Consumes: `route_path_ok`, `_token_shaped`, `ROUTE_METHODS`, `_rows`, `_record`.
- Produces (all `@dataclass(frozen=True)`, in this field order):
  - `Part(kind: str, text: str)`; `PART_KINDS = ("text", "hole", "ref", "helper")`
  - `Arg(index: int, parts: tuple[Part, ...])`
  - `CallSite(name: str, client: str, args: tuple[Arg, ...], line: int)`
  - `Const(name: str, value: str, shape: str, line: int)`; `CONST_SHAPES = ("path", "url")`
  - `Wrapper(name: str, index: int, min_args: int, max_args: int, verb: str, line: int)`
  - `Facts.consts: tuple[Const, ...] = ()`, `Facts.wrappers: tuple[Wrapper, ...] = ()`,
    `Facts.sites: tuple[CallSite, ...] = ()` (the last three fields), all three in `LATE_FIELDS`
  - `SITE_TEXT = re.compile(r"[A-Za-z0-9._~@+/-]{1,200}")`, `CONST_NAME`, `WRAPPER_NAME`, the caps in Global Constraints
- `check_facts` refuses the whole reply on any miss:
  - **Const:** `CONST_NAME`, `shape in CONST_SHAPES`, and `route_path_ok(value)` with at least one literal segment
    and no segment `_token_shaped`.
  - **Wrapper:** `WRAPPER_NAME`, `0 <= min_args <= max_args <= SITE_ARGS_MAX`, `0 <= index < max_args`, and
    `verb in ROUTE_METHODS`.
  - **CallSite:**
    - `client in ("", *ROUTE_METHODS)`.
    - With `client != ""`, `name == ""` and exactly one `Arg` with `0 <= index < SITE_ARGS_MAX`.
    - With `client == ""`, `WRAPPER_NAME` matches `name`, and there are 1..`SITE_ARGS_MAX` args whose indexes are
      `0..n-1` in order. A site records every argument, and a non-path argument is the one part `Part("hole", "")`,
      so `len(args)` is the call's argument count.
  - **Each Arg:** 1..`ARG_PARTS_MAX` parts.
    - A `hole` part has text `""`.
    - A `text` part's text matches `SITE_TEXT` and no `/`-piece of it is `_token_shaped`.
    - A `ref` part's text matches `CONST_NAME`.
    - A `helper` part's text is 1..`SITE_ARGS_MAX` `CONST_NAME`s joined by `,`.
  - **Lines:** every line is in `1..lines`.
  - **Row caps:** `MAX_CONSTS`, `MAX_WRAPPERS` and `MAX_CALL_SITES` rows, through `_rows` like the others.

- [x] **Step 1: Write the failing tests**

```python
from agentflow.graph_model import Arg, CallSite, Const, Part, Wrapper

def test_issue145_versions_caps_and_late_fields():
    assert gm.EXTRACTOR_VERSIONS["csharp"] == "6"
    assert [gm.EXTRACTOR_VERSIONS[x] for x in ("typescript", "tsx", "javascript")] == ["7", "7", "7"]
    assert {"consts", "wrappers", "sites"} <= set(gm.LATE_FIELDS)
    assert (gm.MAX_CONSTS, gm.CONST_MEMBERS, gm.MAX_WRAPPERS, gm.MAX_CALL_SITES) == (2000, 2000, 256, 5000)

def _check(**rows):
    return gm.check_facts({"lang": "csharp", **{k: [dataclasses.asdict(r) for r in v] for k, v in rows.items()}}, "csharp", 100)

TOKEN = "0123456789abcdef0123456789abcdef01234567"

@pytest.mark.parametrize("const, ok", [
    (Const("ActionUrl.List", "/v1/x/listbyids", "path", 3), True),
    (Const("ActionUrl.Item", "/v1/x/:", "path", 3), True),
    (Const("A.B.C.D", "/v1/x", "url", 3), True),
    (Const("A.B.C.D.E", "/v1/x", "path", 3), False),
    (Const("A-B", "/v1/x", "path", 3), False),
    (Const("A.X", "/v1/x", "key", 3), False),
    (Const("A.X", "Product", "path", 3), False),
    (Const("A.X", "/:", "path", 3), False),
    (Const("A.X", f"/v1/{TOKEN}", "path", 3), False),
    (Const("A.X", "/v1/x", "path", 0), False),
])
def test_check_facts_consts(const, ok):
    assert (_check(consts=[const]) is not None) is ok

@pytest.mark.parametrize("w, ok", [
    (Wrapper("CallAPIGetAsync", 0, 1, 1, "GET", 3), True),
    (Wrapper("Post", 0, 1, 2, "POST", 3), True),
    (Wrapper("get", 0, 1, 1, "ANY", 3), True),
    (Wrapper("a.b", 0, 1, 1, "GET", 3), False),
    (Wrapper("w", 1, 1, 1, "GET", 3), False),
    (Wrapper("w", 0, 2, 1, "GET", 3), False),
    (Wrapper("w", 0, 1, 9, "GET", 3), False),
    (Wrapper("w", 0, 1, 1, "FETCH", 3), False),
])
def test_check_facts_wrappers(w, ok):
    assert (_check(wrappers=[w]) is not None) is ok

REF, HOLE = Part("ref", "ActionUrl.List"), Part("hole", "")

@pytest.mark.parametrize("site, ok", [
    (CallSite("", "GET", (Arg(0, (REF,)),), 3), True),
    (CallSite("CallAPIGetAsync", "", (Arg(0, (REF,)), Arg(1, (HOLE,))), 3), True),
    (CallSite("", "GET", (Arg(0, (Part("helper", "ActionUrl.Api,ActionUrl.List"),)),), 3), True),
    (CallSite("", "GET", (Arg(0, (Part("text", "/v1/x/"), HOLE)),), 3), True),
    (CallSite("x", "GET", (Arg(0, (REF,)),), 3), False),
    (CallSite("", "", (Arg(0, (REF,)),), 3), False),
    (CallSite("w", "", (Arg(1, (REF,)),), 3), False),
    (CallSite("w", "", tuple(Arg(i, (HOLE,)) for i in range(9)), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("text", "/v1/x?key=1"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("text", f"/v1/{TOKEN}"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("hole", "x"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("ref", "a b"),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (Part("helper", ",".join(["A.B"] * 9)),)),), 3), False),
    (CallSite("", "GET", (Arg(0, (HOLE,) * 34),), 3), False),
])
def test_check_facts_sites(site, ok):
    assert (_check(sites=[site]) is not None) is ok

def test_a_cached_row_without_the_new_fields_reads_as_none():
    f = gm.check_facts({"lang": "csharp"}, "csharp", 10, cached=True)
    assert (f.consts, f.wrappers, f.sites) == ((), (), ())
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py --import-mode=prepend -q`
Expected: FAIL with `ImportError: cannot import name 'Arg'`

- [x] **Step 3: Implement the records, constants, `to_json` and `check_facts` in `agentflow/graph_model.py`**

Follow the `_endpoint`/`_call` pattern: one `_const`, `_wrapper` and `_site` row checker, and `to_json` writes the
three lists (a site's args as `{"index", "parts": [{"kind", "text"}]}`). Bump the four version strings, each with a
version-history comment ("6: constants, wrappers, call sites" for C#; "7: …" for the JS languages). Update any test
that pins the old version strings to the new ones.

- [x] **Step 4: Run the model tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint and commit**

Run `uvx ruff@0.17.4 check .` and confirm it prints `All checks passed!`, then commit `graph_model.py` and its tests.

**Depends on:** none

---

### Task 2: Shared value and part helpers; `Found` keeps and cuts the new facts

**Files:**
- Modify: `agentflow/graph_http.py` (`Found` :285; new helpers after `call_template` :111)
- Test: `agentflow/tests/test_graph_http.py`

**Interfaces:**
- Consumes: `Const`, `Wrapper`, `CallSite`, `Part`, the caps (Task 1); `call_template`, `token_shaped`, `_SCHEME`.
- Produces:
  - `path_shape(raw: str) -> str`
    - `"path"` when `raw` starts with `/` or `~/`;
    - otherwise `"url"` when `"://"` is in `raw`;
    - otherwise `""`.
  - `const_value(raw: str) -> tuple[str, str] | None`
    - Returns `(shape, template)`.
    - `template = call_template([raw[1:] if raw.startswith("~/") else raw])`.
    - None when the shape is `""` or the template is None.
  - `clean_parts(parts: Sequence[Part]) -> tuple[Part, ...] | None`
    - The call-path rules, applied to stored parts in this order:
      1. A first `text` part that starts with a scheme loses `scheme://authority`, up to its first `/`, `?` or `#`
         (when none follows, the part is gone). A `://` in any other `text` part gives None.
      2. Everything from the first `?` or `#` of a `text` part is dropped, and so is every later part.
      3. A `{…}` inside a `text` part becomes a `hole` part.
      4. Each `/`-piece of a `text` part that is `token_shaped` becomes a `hole`.
      5. Adjacent holes merge, and empty texts are dropped.
    - None when a `text` part then fails `SITE_TEXT`, when more than `ARG_PARTS_MAX` parts remain, or when nothing
      remains.
    - `ref` and `helper` parts pass through unchanged.
  - `template_parts(template: str) -> tuple[Part, ...]`: a key template split at each `:` segment into `text` and
    `hole` parts (`"/v1/:/x"` → `(text "/v1/", hole, text "/x")`).
  - `Found.consts: list[Const]`, `Found.wrappers: list[Wrapper]`, `Found.sites: list[CallSite]` (default empty).
  - `Found.notes()` keeps its current notes and order, then:
    1. drops every `Const` whose name occurs more than once (all its definitions);
    2. cuts `consts` at `MAX_CONSTS`, `wrappers` at `MAX_WRAPPERS` and `sites` at `MAX_CALL_SITES`;
    3. appends `consts_cut: <n>` (the overflow plus `skipped["consts_cut"]`, which a reader adds for object members
       past `CONST_MEMBERS`), `wrappers_cut: <n>` and `call_sites_cut: <n>`, each only when not 0.
  - `skip_call` is unchanged.

- [x] **Step 1: Write the failing tests**

```python
from agentflow.graph_http import Found, clean_parts, const_value, path_shape, template_parts
from agentflow.graph_model import MAX_CONSTS, Const, Part

T, H = (lambda s: Part("text", s)), Part("hole", "")

@pytest.mark.parametrize("raw, want", [
    ("/v1/x/listbyids?{0}", ("path", "/v1/x/listbyids")),
    ("~/v1/x/{id}", ("path", "/v1/x/:")),
    ("https://u:p@h.example:8443/v1/x", ("url", "/v1/x")),
    ("Product", None), ("application/json", None), ("https://h.example", None),
    ("/v1/0123456789abcdef0123456789abcdef01234567", ("path", "/v1/:")),
])
def test_const_value(raw, want):
    assert const_value(raw) == want

def test_path_shape():
    assert [path_shape(s) for s in ("/a", "~/a", "x://h/a", "a/b", "")] == ["path", "path", "url", "", ""]

def test_clean_parts_drops_authority_query_and_tokens():
    assert clean_parts([T("https://bot:s3cret@h:8080/v1/x"), H]) == (T("/v1/x"), H)
    assert clean_parts([Part("ref", "A.Base"), T("/items?key=abc"), Part("ref", "A.Tail")]) == (Part("ref", "A.Base"), T("/items"))
    assert clean_parts([T("/v1/{0}/x")]) == (T("/v1/"), H, T("/x"))
    assert clean_parts([T("/v1/0123456789abcdef0123456789abcdef01234567/x")]) == (T("/v1/"), H, T("/x"))
    assert clean_parts([H, T("://h/v1")]) is None
    assert clean_parts([T("/v1/a b")]) is None
    assert clean_parts([T("?only")]) is None

def test_template_parts():
    assert template_parts("/v1/:/x") == (T("/v1/"), H, T("/x"))
    assert template_parts("/v1/x") == (T("/v1/x"),)

def test_found_drops_duplicate_constants_and_cuts_with_notes():
    found = Found()
    found.consts += [Const("A.X", "/a/x", "path", 1), Const("A.X", "/a/y", "path", 2)]
    found.consts += [Const(f"B.C{i}", f"/b/c{i}", "path", 3) for i in range(MAX_CONSTS + 5)]
    found.skipped["consts_cut"] = 2
    notes = found.notes()
    assert "consts_cut: 7" in notes and len(found.consts) == MAX_CONSTS
    assert all(c.name != "A.X" for c in found.consts)
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_http.py --import-mode=prepend -q`
Expected: FAIL with `ImportError: cannot import name 'clean_parts'`

- [x] **Step 3: Implement the helpers and the `Found` fields in `agentflow/graph_http.py`**

- [x] **Step 4: Run the tests (the existing `test_found_notes_count_and_cap` must still pass unchanged)**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_http.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint and commit**

**Depends on:** Task 1

---

### Task 3: C# constants, path arguments and call sites

**Parallel group:** readers-and-resolve

**Files:**
- Create: `agentflow/graph_paths_csharp.py`
- Modify: `agentflow/graph_http_csharp.py` (`read` :101, `_invocation` :685, `_creation` :711, `_add_call` :735)
- Modify: `agentflow/graph_syntax_csharp.py` (the `Facts(...)` at :220 gains `consts=`, `wrappers=`, `sites=` from `http`)
- Test: `agentflow/tests/test_graph_syntax_csharp.py` (uses `_http(exact, src, name)` :550, `N`, `LINEAR_S`)

**Interfaces:**
- Consumes: Task 2's `Found` fields, `clean_parts`, `const_value`, `path_shape`, `template_parts`, `call_template`.
- Produces (in `graph_paths_csharp.py`):
  - `constants(walk, root, found: Found) -> Consts`
    - One pass over the type declarations. A `field_declaration` with `const`, or with `static` and `readonly`,
      whose type is `string` and whose initializer is a literal is a constant.
    - A literal is `_string_parts`-style text with no hole: a string, a verbatim or raw string, or a `+` of at most
      `OPERANDS_MAX` of these.
    - Each is named `<innermost type>.<field>`, and `const_value` decides whether it is appended to `found.consts`.
    - `Consts.qualify(type_name: str, name: str) -> str | None` gives `f"{type_name}.{name}"` when this file
      declares such a field `name` in `type_name` (kept or not). Otherwise None.
  - `Scope.of(walk, method_node) -> Scope`, cached per node by the caller.
    - `params: dict[str, Param]`, where `Param(index: int, optional: bool, variadic: bool, receiver: bool)`.
      `optional` means a default value, `variadic` means `params`, and `receiver` means an extension method's `this`.
    - `locals: dict[str, node]`: locals declared once (`var x = …;` or `string x = …;`) and never the left side of
      an assignment, `++`/`--`, or an `out`/`ref` argument in the body.
  - `Ctx(consts: Consts, scope: Scope | None, type_name: str, helpers: set[int])`.
  - `Path(parts: tuple[Part, ...], pending: bool, forwards: int | None)`.
  - `argument(walk, expr, ctx: Ctx) -> Path | None`. Section 2 of the spec, read as follows:
    - A K3c expression (string, interpolation or `+`) keeps its parts. An operand that is a reference becomes a
      `ref` part. Any other operand is a hole.
    - A **reference** is an `identifier` or a `member_access_expression` chain of at most `CHAIN_MAX` identifiers.
      A chain's lookup name is its last two identifiers. A bare name is used as follows:
      - a parameter is a hole, and when it stands alone or after leading holes/refs, `forwards` is its index;
      - a local in `scope.locals` is replaced by its initializer, read once with locals disabled (a local of a
        local is a hole);
      - otherwise `ctx.consts.qualify(ctx.type_name, name)`, which gives a `ref` part or a hole.
    - A **helper**: an `invocation_expression` that is not a known client, with at most `SITE_ARGS_MAX` arguments,
      each a literal or a name/member chain.
      - Its part is `Part("helper", ",".join(lookup names of its chain arguments))`. Parameters and locals among them
        are left out.
      - With no chain argument, the argument has no template (counted, below).
      - Its node's `start_byte` is added to `ctx.helpers`.
    - `pending` is whether a `ref` or `helper` part remains.
    - None means unreadable: more than `OPERANDS_MAX` operands or `ARG_PARTS_MAX` parts.
- The hook in `graph_http_csharp.py`:
  - `read` builds `Consts` first.
  - The walk's stack carries the enclosing method node: a `method_declaration`, `constructor_declaration` or
    `local_function_statement`.
  - `_invocation` and `_creation` pass a `Ctx` into `_add_call`.
  - **Finished arguments** (not pending, built from a K3c expression) go through today's code unchanged: raw parts,
    then `call_template`, then `skip`/`skip_call`. So every K3c test passes as written.
  - **A pending client argument** becomes `CallSite("", method, (Arg(i, clean_parts(parts)),), line)`, where `i` is
    the path argument's index (0, or 1 for `HttpRequestMessage`). When `clean_parts` gives None, it counts
    `calls_skipped`.
  - **A name, member, call or other expression with no template and nothing pending** (a parameter, a local bound
    twice, an unknown bare name, an element access, a helper with no chain argument) counts `calls_unresolved` once.
  - **A non-client invocation** records `CallSite(name, "", args, line)`. This needs all of:
    - at most `SITE_ARGS_MAX` arguments, and no named (`name:`) argument;
    - at least one argument that is pending, or finished with a template whose written text has a `path_shape`.
    - Each such argument is stored as `clean_parts` (pending) or `template_parts(template)` (finished), and every
      other argument as `(Part("hole", ""),)`.
    - `name` is `_simple_name` of the invoked name.
  - After the walk, `read` drops every site whose invocation's `start_byte` is in `ctx.helpers` (Review Focus 1).

- [x] **Step 1: Write the failing tests**

```python
from agentflow.graph_model import Arg, CallSite, Part

REF = lambda n: Part("ref", n)
HOLE = Part("hole", "")

ACTION_URL = '''namespace Shop.Urls {
  public static class ActionUrl {
    public const string API_Product = "Product";
    public const string Product_X_ListByIds = "/v1/x/listbyids?{0}";
    public static readonly string Item = "/v1/x/" + "item/{0}";
    public const string Verbatim = @"/v1/x/verbatim";
    public const string Mime = "application/json";
    public const string Key = "0123456789abcdef0123456789abcdef01234567";
    public const string Base = "https://u:p@h.example/v1/x";
    public static class Nested { public const string Deep = "/v1/x/deep"; }
  }
  public static class A { public static class Inner { public const string X = "/a/x"; } }
  public static class B { public static class Inner { public const string X = "/b/x"; } }
}
'''

def test_csharp_constants(exact):
    f = _http(exact, ACTION_URL, "ActionUrl.cs")
    assert {(c.name, c.value, c.shape) for c in f.consts} == {
        ("ActionUrl.Product_X_ListByIds", "/v1/x/listbyids", "path"),
        ("ActionUrl.Item", "/v1/x/item/:", "path"),
        ("ActionUrl.Verbatim", "/v1/x/verbatim", "path"),
        ("ActionUrl.Base", "/v1/x", "url"),
        ("Nested.Deep", "/v1/x/deep", "path")}          # Inner.X is defined twice: nothing

SERVICE = '''using Shop.Urls;
public class ProductService {
  private readonly HttpClient _http; private readonly UrlHelper _urls;
  public async Task A() { await _http.GetAsync(ActionUrl.Product_X_ListByIds); }
  public async Task B() { var url = ActionUrl.Item; await _http.PostAsync(url, null); }
  public async Task C(string args) { var url = _urls.GetFullLink(ActionUrl.API_Product, ActionUrl.Product_X_ListByIds, args); await _http.GetAsync(url); }
  public async Task D(string id) { await _http.GetAsync($"{ActionUrl.Base}/items/{id}"); }
}
'''

def test_pending_client_calls_become_sites(exact):
    f = _http(exact, SERVICE, "ProductService.cs")
    assert f.calls == ()
    assert set(f.sites) == {
        CallSite("", "GET", (Arg(0, (REF("ActionUrl.Product_X_ListByIds"),)),), 4),
        CallSite("", "POST", (Arg(0, (REF("ActionUrl.Item"),)),), 5),
        CallSite("", "GET", (Arg(0, (Part("helper", "ActionUrl.API_Product,ActionUrl.Product_X_ListByIds"),)),), 6),
        CallSite("", "GET", (Arg(0, (REF("ActionUrl.Base"), Part("text", "/items/"), HOLE)),), 7)}

def test_a_helper_invocation_records_no_site_of_its_own(exact):
    f = _http(exact, SERVICE, "ProductService.cs")
    assert all(s.name != "GetFullLink" for s in f.sites)

CALLER = '''public class Caller {
  private readonly ApiRequest _api;
  public async Task A() { await _api.CallAPIGetAsync(ActionUrl.Product_X_ListByIds); }
  public async Task B() { await _api.CallAPIGetAsync("/v1/x/listbyids?id=1", 5); }
  public void C(string s) { Log(s); Log("hello"); Log(name: ActionUrl.Item); }
}
'''

def test_non_client_invocations_record_sites(exact):
    f = _http(exact, CALLER, "Caller.cs")
    assert set(f.sites) == {
        CallSite("CallAPIGetAsync", "", (Arg(0, (REF("ActionUrl.Product_X_ListByIds"),)),), 3),
        CallSite("CallAPIGetAsync", "", (Arg(0, (Part("text", "/v1/x/listbyids"),)), Arg(1, (HOLE,))), 4)}

PLAIN = '''public class P {
  private readonly HttpClient _http;
  public async Task A(string uri) { await _http.GetAsync(uri); }
  public async Task B() { var u = ActionUrl.Item; u = Other(); await _http.GetAsync(u); }
  public async Task C(string[] a) { await _http.GetAsync(a[0]); }
  public async Task D() { await _http.GetAsync(unknownName); }
}
'''

def test_a_plain_variable_now_counts_unresolved(exact):
    f = _http(exact, PLAIN, "P.cs")
    assert f.sites == () and f.calls == ()
    assert "calls_unresolved: 4" in f.notes and not any(n.startswith("calls_skipped") for n in f.notes)

def test_ten_thousand_constants_are_cut_with_a_note(exact):
    body = "".join(f'public const string C{i} = "/v1/c{i}";\n' for i in range(N))
    t0 = time.monotonic()
    f = _http(exact, "public static class K {\n" + body + "}\n", "K.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S
    assert len(f.consts) == gm.MAX_CONSTS and f"consts_cut: {N - gm.MAX_CONSTS}" in f.notes

def test_a_huge_argument_list_records_no_site(exact):
    src = "class H { void M() { F(" + ", ".join(["ActionUrl.Item"] * 100_000) + "); } }\n"
    t0 = time.monotonic()
    f = _http(exact, src, "H.cs")
    assert time.monotonic() - t0 < 5 * LINEAR_S and f.sites == ()
```

Also update `test_the_http_reader_imports_only_the_standard_library_and_the_graph_vocabulary` (:1032). Its asserted
list gains `"from agentflow.graph_paths_csharp import ("`, or the exact import line you write. Add the same kind of
test for `graph_paths_csharp.py`: its only `agentflow` imports are `graph_http` and `graph_model`, and no line holds
`yaml` or `tree_sitter`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py --import-mode=prepend -q`
Expected: FAIL. `f.consts` is `()`, and `graph_paths_csharp` does not exist.

- [x] **Step 3: Implement `graph_paths_csharp.py`, the hook in `graph_http_csharp.py`, and the three `Facts` fields in `graph_syntax_csharp.py`**

Never raise on a tree. Every loop over children is bounded by `SCAN` or by the caps above. The per-method `Scope`
cache is keyed by `start_byte` and dropped at the end of `read`.

- [x] **Step 4: Run the C# syntax tests; the K3c C# call tests must pass unchanged**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py agentflow/tests/test_graph_k9_csharp.py agentflow/tests/test_graph_msg_csharp.py --import-mode=prepend -q`
Expected: PASS. A K3c test may still assert that a plain-name argument gives no note; only such a test is changed,
to expect `calls_unresolved`, as the spec's Testing strategy allows.

- [x] **Step 5: Lint and commit**

**Depends on:** Task 2

---

### Task 4: C# wrappers

**Parallel group:** wrappers

**Files:**
- Modify: `agentflow/graph_paths_csharp.py`, `agentflow/graph_http_csharp.py`
- Test: `agentflow/tests/test_graph_syntax_csharp.py`

**Interfaces:**
- Consumes: Task 3's `Scope`, `Param`, `Path.forwards`, `Ctx`.
- Produces: `Wrapper` records in `found.wrappers`, by these rules:
  - **The forwarding call.** A known client call (`CLIENT_METHODS`, or `new HttpRequestMessage(HttpMethod.<Verb>, p)`)
    whose path argument `argument(...)` gives `forwards == i` (directly, or through a local bound once) makes its
    enclosing method a wrapper candidate `(name, i, verb)`. That call records no `Call`, no site and no count (Q7).
  - **Not a wrapper:** a method with a `variadic` or `receiver` parameter, or one whose candidates disagree on
    `(index, verb)`. Its forwarding calls still record nothing.
  - **The record:** `Wrapper(method name, i, min_args = parameters with no default, max_args = all parameters, verb,
    line of the method)`. A method with more than `SITE_ARGS_MAX` parameters gives none.
  - **The cap:** past `MAX_WRAPPERS`, `Found.notes` cuts them (`wrappers_cut`).

- [x] **Step 1: Write the failing tests**

```python
API_REQUEST = '''public class ApiRequest {
  private readonly HttpClient _client; private readonly string _base;
  public async Task<string> CallAPIGetAsync(string pURI) { var r = await _client.GetAsync(pURI); return await r.Content.ReadAsStringAsync(); }
  public Task CallAPIPostAsync(string pURI, object body = null) => _client.PostAsync($"{_base}{pURI}", body);
  public Task Suffix(string p) => _client.GetAsync(p + "/x");
  public Task Inner(string p) => _client.GetAsync(Encode(p));
  public Task Many(params string[] p) => _client.GetAsync(p[0]);
  public Task Local(string p) { var u = $"{_base}{p}"; return _client.DeleteAsync(u); }
  public Task Msg(string p) => _client.SendAsync(new HttpRequestMessage(HttpMethod.Put, p));
  public static Task Ext(this HttpClient c, string p) => c.GetAsync(p);
}
'''

def test_csharp_wrappers(exact):
    f = _http(exact, API_REQUEST, "ApiRequest.cs")
    assert {(w.name, w.index, w.min_args, w.max_args, w.verb) for w in f.wrappers} == {
        ("CallAPIGetAsync", 0, 1, 1, "GET"), ("CallAPIPostAsync", 0, 1, 2, "POST"),
        ("Local", 0, 1, 1, "DELETE"), ("Msg", 0, 1, 1, "PUT")}

def test_the_forwarding_call_is_neither_a_call_nor_a_count(exact):
    f = _http(exact, API_REQUEST, "ApiRequest.cs")
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/x")]   # Suffix: K3c's hole + text, as before
    assert f.sites == ()
    assert "calls_unresolved: 2" in f.notes   # Inner (a helper with no chain argument) and Many (an element access); Ext forwards, so it counts nothing

def test_wrappers_are_cut_with_a_note(exact):
    methods = "".join(f"Task W{i}(string p) => _c.GetAsync(p);\n" for i in range(gm.MAX_WRAPPERS + 3))
    f = _http(exact, "class W { HttpClient _c;\n" + methods + "}\n", "W.cs")
    assert len(f.wrappers) == gm.MAX_WRAPPERS and "wrappers_cut: 3" in f.notes
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py -k "wrapper or forwarding" --import-mode=prepend -q`
Expected: FAIL. `f.wrappers` is `()`.

- [x] **Step 3: Implement the wrapper rules in `graph_paths_csharp.py` and `graph_http_csharp._add_call`**

- [x] **Step 4: Run the C# syntax tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint and commit**

**Depends on:** Task 3

---

### Task 5: TypeScript and JavaScript constants, path arguments and call sites

**Parallel group:** readers-and-resolve

**Files:**
- Create: `agentflow/graph_paths_script.py`
- Modify: `agentflow/graph_http_script.py` (`read` :92, `_call` :689)
- Modify: `agentflow/graph_syntax.py` (the `Facts(...)` at :258 gains `consts=`, `wrappers=`, `sites=` from `http`)
- Test: `agentflow/tests/test_graph_syntax.py` (uses `_http(exact, lang, src, name)` :279, `N`, `LINEAR_S`, `_timed`)

**Interfaces:**
- Consumes: as Task 3, plus `Import` records (`alias`, `name`, `module`) and `receivers` (`RouterMap`).
- Produces (in `graph_paths_script.py`, the same names as Task 3):
  - `constants(walk, root, found: Found) -> Consts`. It reads these kinds of declaration:
    - Top-level `const X = <literal>`, named `X`. It may be exported or not, and may end in `as const`.
    - Top-level `const X = { … }` (also `as const`). Each member whose key is an identifier or a string matching
      the identifier grammar is read, down to 3 member levels below `X`, and named `X.a[.b[.c]]`. A literal value
      is a constant, and an object value is read one level deeper. Anything else (a computed key, a spread, a
      function) is skipped.
    - A class's `static readonly X = <literal>`, named `<Class>.X`.
    - A literal is a string, a template with no substitution, or a `+` of at most `OPERANDS_MAX` of these.
    - The reader walks with an explicit stack and stops at depth 3, so a 50-deep literal costs one pass. After
      `CONST_MEMBERS` members it reads no more, and each member it skips adds to `found.skipped["consts_cut"]`.
    - `Consts.names` is the set of top-level constant names of this file, kept or not.
  - `Scope.of(walk, fn_node)`. `fn_node` is a `function_declaration`, `method_definition`, `arrow_function` or
    `function_expression`.
    - `params` holds `required_parameter`/`optional_parameter` entries. `optional` means `?` or a default.
      `variadic` means a rest parameter. A destructured parameter takes an index but has no name.
    - `locals` holds the body's `const x = …` declarations.
  - `Ctx(consts, scope, class_name: str, aliases: dict[str, str], helpers: set[int])`. `aliases` maps a named
    import's local alias to its imported name.
  - `argument(walk, expr, ctx) -> Path | None`. A **reference** is a chain of at most `CHAIN_MAX` identifiers:
    `X`, `A.B.X`, `this.X` (inside a class, it becomes `<class_name>.X`) or `<Class>.X`. Its lookup name is the
    whole chain, with the first identifier un-aliased through `aliases`. A bare name is used as follows:
    - a parameter is a hole (`forwards` as in Task 3);
    - a local is replaced once by its initializer;
    - a name in `ctx.consts.names` or in `aliases` is a `ref`;
    - otherwise it is a hole.

    Template substitutions and `+` operands follow the same rule. Helpers are as in Task 3, on `call_expression`.
- The hook in `graph_http_script._call`:
  - A known client (`fetch` anywhere, or a `CALL_VERBS` member in a `calls_on` file) whose path argument is pending
    becomes `CallSite("", method, (Arg(0, clean_parts(...)),), line)`. For `fetch`, the method comes from
    `_fetch_method` as today. A known client call whose path is a literal is K3c's `Call`, unchanged.
  - The unresolved counting is as Task 3.
  - Any other `call_expression` records a site by Task 3's rules. Its name is the callee's last identifier
    (`property_identifier` or `identifier`). There are two exceptions:
    - a call whose receiver object is a name in `receivers` (a router: Review Focus 2) records none;
    - so does a call whose arguments node is not `arguments` (a tagged template).
  - After the walk, sites in `ctx.helpers` are dropped.

- [x] **Step 1: Write the failing tests**

```python
URL_API = '''export const ConfigUrlApi = {
  Urls: { ListByIds: "/v1/x/listbyids", Item: `/v1/x/item`, Deep: { A: { B: "/v1/too/deep" } } },
  Mime: "application/json",
} as const;
export const ROOT = "/v1/root";
export class Paths { static readonly Health = "/v1/x/health"; }
'''

def test_ts_constants(exact):
    f = _http(exact, "typescript", URL_API, "url-api.ts")
    assert {(c.name, c.value, c.shape) for c in f.consts} == {
        ("ConfigUrlApi.Urls.ListByIds", "/v1/x/listbyids", "path"), ("ConfigUrlApi.Urls.Item", "/v1/x/item", "path"),
        ("ROOT", "/v1/root", "path"), ("Paths.Health", "/v1/x/health", "path")}

PRODUCT = '''import { ConfigUrlApi as Api, ROOT } from "../config/url-api";
export class ProductService extends BaseService {
  static readonly Own = "/v1/x/own";
  list() { return this.get(Api.Urls.ListByIds); }
  add(body: unknown) { const u = Api.Urls.Item; return this.post(u, body); }
  item(id: string) { return this.get(`${ROOT}/items/${id}`); }
  own() { return fetch(this.Own); }
}
'''

def test_ts_sites(exact):
    f = _http(exact, "typescript", PRODUCT, "product.service.ts")
    assert set(f.sites) == {
        CallSite("get", "", (Arg(0, (REF("ConfigUrlApi.Urls.ListByIds"),)),), 4),
        CallSite("post", "", (Arg(0, (REF("ConfigUrlApi.Urls.Item"),)), Arg(1, (HOLE,))), 5),
        CallSite("get", "", (Arg(0, (REF("ROOT"), Part("text", "/items/"), HOLE)),), 6),
        CallSite("", "GET", (Arg(0, (REF("ProductService.Own"),)),), 7)}

def test_a_helper_invocation_records_no_site_of_its_own_ts(exact):
    src = 'import { U } from "./u";\nfunction a(x: string) { return fetch(link(U.Base, U.List, x)); }\n'
    f = _http(exact, "typescript", src, "a.ts")
    assert [s.name for s in f.sites] == [""] and f.sites[0].args[0].parts == (Part("helper", "U.Base,U.List"),)

def test_a_router_registration_is_never_a_site(exact):
    src = 'import express from "express";\nconst app = express();\napp.get("/v1/x/list", (req, res) => res.send());\n'
    f = _http(exact, "javascript", src, "app.js")
    assert f.sites == () and len(f.routes) == 1

def test_a_50_deep_object_literal_is_one_pass(exact):
    src = "export const O = " + "{ a: " * 50 + '"/v1/x"' + " }" * 50 + ";\n"
    f, took = _timed(exact, "typescript", src.encode())
    assert took < LINEAR_S and f.consts == ()

def test_ten_thousand_ts_constants_are_cut(exact):
    src = "".join(f'export const C{i} = "/v1/c{i}";\n' for i in range(N)).encode()
    f, took = _timed(exact, "typescript", src)
    assert took < 5 * LINEAR_S and len(f.consts) == gm.MAX_CONSTS and f"consts_cut: {N - gm.MAX_CONSTS}" in f.notes
```

Also update `test_the_http_reader_imports_only_the_standard_library_and_the_graph_vocabulary` (:493) for the new
import lines, and add the import test for `graph_paths_script.py`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py --import-mode=prepend -q`
Expected: FAIL. `f.consts` is `()`.

- [x] **Step 3: Implement `graph_paths_script.py`, the hook, and the `Facts` fields**

- [x] **Step 4: Run the TS/JS syntax tests and the K9 node tests unchanged**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py agentflow/tests/test_graph_k9_node.py agentflow/tests/test_graph_msg_script.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint and commit**

**Depends on:** Task 2

---

### Task 6: TypeScript and JavaScript wrappers

**Parallel group:** wrappers

**Files:**
- Modify: `agentflow/graph_paths_script.py`, `agentflow/graph_http_script.py`
- Test: `agentflow/tests/test_graph_syntax.py`

**Interfaces:**
- Consumes: Task 5's `Scope`, `Path.forwards`.
- Produces: Task 4's rules for TS/JS, with these differences:
  - A wrapper is a `function_declaration`, a class `method_definition`, or a top-level `const f = (…) => …` (or
    `= function (…) {…}`).
  - A rest parameter means it is no wrapper.
  - The verb is the client verb upper-cased, or `_fetch_method`'s answer (which may be `ANY`).
  - The leading operands before `p` may be holes or refs (`this.baseUrl + url`).

- [x] **Step 1: Write the failing tests**

```python
BASE = '''import { HttpClient } from "@angular/common/http";
export class BaseService {
  constructor(private http: HttpClient) {}
  baseUrl = "";
  get(url: string) { return this.http.get(this.baseUrl + url); }
  post(url: string, body?: unknown) { return this.http.post(url, body); }
  suffix(url: string) { return this.http.get(url + "/x"); }
  rest(...urls: string[]) { return this.http.get(urls[0]); }
}
export function load(path: string) { return fetch(path, { method: "DELETE" }); }
export const remove = (path: string, opts = {}) => fetch(path, { method: "PATCH" });
export const any = (path: string, init: RequestInit) => fetch(path, init);
'''

def test_ts_wrappers(exact):
    f = _http(exact, "typescript", BASE, "base.service.ts")
    assert {(w.name, w.index, w.min_args, w.max_args, w.verb) for w in f.wrappers} == {
        ("get", 0, 1, 1, "GET"), ("post", 0, 1, 2, "POST"), ("load", 0, 1, 1, "DELETE"),
        ("remove", 0, 1, 2, "PATCH"), ("any", 0, 2, 2, "ANY")}
    assert [(c.method, c.path) for c in f.calls] == [("GET", "/x")] and f.sites == ()

def test_a_planted_get_with_every_arity_stays_bounded(exact):
    src = "".join(f"export class G{n} {{ get(a: string{''.join(f', b{i}?: number' for i in range(n))}) {{ return fetch(a); }} }}\n" for n in range(9))
    f, took = _timed(exact, "typescript", src.encode())
    assert took < LINEAR_S and {(w.name, w.min_args, w.max_args) for w in f.wrappers} == {("get", 1, 1 + n) for n in range(8)}
```

(`get` with 9 parameters has more than `SITE_ARGS_MAX`, so it gives no wrapper.)

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py -k "wrapper or planted" --import-mode=prepend -q`
Expected: FAIL

- [x] **Step 3: Implement the wrapper rules**

- [x] **Step 4: Run the TS/JS syntax tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint and commit**

**Depends on:** Task 5

---

### Task 7: Resolution (`graph_resolve.py`)

**Parallel group:** readers-and-resolve

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided` :600, `wanted` :1018, `derived_keys` neighbourhood :432, `resolve` :2301)
- Create: `agentflow/tests/test_graph_resolve_consts.py` (imports `Idx` from `test_graph_resolve`)

**Interfaces:**
- Consumes: Task 1's records; `call_template`, `seg_keys`, `split_key`, `SEGMENT_LOOKUPS`, `MAX_SAME_NAME`, `MAX_CALLS`.
- Produces:
  - `CONST_LOOKUPS = 2000`
  - `@dataclass(frozen=True) class Resolved: calls: tuple[Call, ...]; unresolved: int; no_client: int = 0`
  - `resolved_calls(path: str, facts: Facts, index: Index) -> Resolved`: pure, and it never raises. It returns
    `Resolved((), 0, 0)` for a file with no sites or of another language. Its rules:
    - **Family:** `csharp`, or `js` for `JS_LANGS`. A site's lookups use its own file's family.
    - **Providers:** a key's providers include `path` itself (the same file).
    - **References:** a `ref` resolves when it has 1..`MAX_SAME_NAME` providers and each provider's facts hold one
      `Const` of that name, all with the same `(value, shape)` (Q1 = A). Otherwise it is a hole. A resolved ref
      gives `template_parts(value)`.
    - **Helpers:** a `helper` resolves each of its names the same way. A `path`-shaped result counts, and a
      `url`-shaped or unresolved one is ignored. Exactly one `path` result gives
      `(hole, *template_parts(value))`; any other number makes the argument fail.
    - **The site's verb and argument:**
      - With `client != ""`, the verb is `client` and the argument is `args[0]`.
      - Otherwise `wrap:<family>:<name>/<len(args)>` is looked up. With no provider, the site is no call; it adds 1
        to `no_client` when one of its arguments holds a ref or helper that resolved to a `path` constant and that
        argument gives a template (Q2 = A).
      - Otherwise each provider's matching `Wrapper` (same name, `min_args <= len(args) <= max_args`) must agree on
        `(index, verb)`, with at most `MAX_SAME_NAME` providers. When they agree, the argument is `args[index]` and
        the verb is the wrapper's.
      - When the providers disagree, when there are too many, or when the verb is `ANY` and the family is `csharp`,
        the site adds 1 to `unresolved`.
    - **The path:** `call_template([None if hole else text])` over the resolved parts. None adds 1 to `unresolved`.
      A template gives `Call(verb, template, site.line, "client")`.
    - **The lookup budget:** each distinct `const:`/`wrap:` key costs 1. Once `CONST_LOOKUPS` are spent, every site
      not yet resolved adds 1 to `unresolved`. Each provider's facts are read once (memoised).
    - Calls are cut so that `len(facts.calls) + len(calls) <= MAX_CALLS`.
  - `derived_wants(path: str, facts: Facts, index: Index, resolved: Resolved | None = None) -> frozenset[str]`
    gives, for each resolved call, `call:<M>:<t>` (when `split_key` accepts it) and `seg_keys(t, last=SEGMENT_LOOKUPS)`.
  - `provided` adds `const:<family>:<c.name>` for each const, and `wrap:<family>:<w.name>/<n>` for `n` in
    `min_args..max_args` for each wrapper.
  - `wanted` adds `const:<family>:<name>` for each `ref` text and each helper name, and
    `wrap:<family>:<name>/<len(args)>` for each site with `client == ""`.
  - `resolve(..., resolved: Resolved | None = None)`: when `facts.sites` is set and the facts are not coarse,
    `resolved` (computed when None) is merged as `replace(facts, calls=(*facts.calls, *resolved.calls))` before the
    HTTP edges (`_call_targets`). Nothing else in `resolve` changes.

- [x] **Step 1: Write the failing tests**

```python
from test_graph_resolve import Idx

from agentflow.graph_http import SEGMENT_LOOKUPS, seg_keys
from agentflow.graph_model import Arg, Call, CallSite, Const, Facts, Part, Route, Wrapper
from agentflow.graph_resolve import Resolved, derived_wants, provided, resolve, resolved_calls, wanted
import agentflow.graph_resolve as gr

H = Part("hole", "")
def ref(n): return Part("ref", n)
def site(name, client, *args, line=10): return CallSite(name, client, tuple(Arg(i, a) for i, a in enumerate(args)), line)
URLS = Facts(lang="csharp", consts=(Const("ActionUrl.List", "/v1/x/listbyids", "path", 3), Const("ActionUrl.Api", "/api", "url", 4)))
WRAP = Facts(lang="csharp", wrappers=(Wrapper("CallAPIGetAsync", 0, 1, 1, "GET", 5),))
GET_LIST = Call("GET", "/v1/x/listbyids", 10, "client")

def world(caller: Facts, **more: Facts) -> tuple[Idx, Facts]:
    return Idx({"Urls.cs": URLS, "Api.cs": WRAP, "Svc.cs": caller, **more}), caller

def test_keys_stay_inside_the_family():
    assert {"const:csharp:ActionUrl.List", "const:csharp:ActionUrl.Api"} <= provided("Urls.cs", URLS)
    assert "wrap:csharp:CallAPIGetAsync/1" in provided("Api.cs", WRAP)
    caller = Facts(lang="typescript", sites=(site("get", "", (ref("Api.Urls.List"),)),))
    assert {"const:js:Api.Urls.List", "wrap:js:get/1"} <= wanted("a.ts", caller)

def test_a_client_site_and_a_wrapper_site_resolve():
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),
                                                    site("CallAPIGetAsync", "", (ref("ActionUrl.List"),), line=11))))
    got = resolved_calls("Svc.cs", caller, idx)
    assert got == Resolved((GET_LIST, Call("GET", "/v1/x/listbyids", 11, "client")), 0, 0)
    assert derived_wants("Svc.cs", caller, idx) == frozenset({"call:GET:/v1/x/listbyids", *seg_keys("/v1/x/listbyids", last=SEGMENT_LOOKUPS)})

@pytest.mark.parametrize("names, want", [
    ("ActionUrl.Api,ActionUrl.List", Resolved((GET_LIST,), 0, 0)),
    ("ActionUrl.Api", Resolved((), 1, 0)),
    ("ActionUrl.List,ActionUrl.Two", Resolved((), 1, 0)),
])
def test_one_helper_needs_exactly_one_path_constant(names, want):
    two = Facts(lang="csharp", consts=(Const("ActionUrl.Two", "/v1/two/x", "path", 1),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (Part("helper", names),)),)), **{"Two.cs": two})
    assert resolved_calls("Svc.cs", caller, idx) == want

@pytest.mark.parametrize("value, want", [("/v1/x/listbyids", Resolved((GET_LIST,), 0, 0)), ("/v1/x/other", Resolved((), 1, 0))])
def test_a_constant_in_two_files_resolves_only_when_the_values_agree(value, want):  # Q1 = A
    copy = Facts(lang="csharp", consts=(Const("ActionUrl.List", value, "path", 1),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **{"Copy.cs": copy})
    assert resolved_calls("Svc.cs", caller, idx) == want

def test_more_than_max_same_name_providers_is_unresolved():
    copies = {f"C{i}.cs": URLS for i in range(gr.MAX_SAME_NAME)}
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **copies)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 1, 0)

def test_wrappers_that_disagree_give_no_call_and_one_count():
    post = Facts(lang="csharp", wrappers=(Wrapper("CallAPIGetAsync", 0, 1, 1, "POST", 2),))
    idx, caller = world(Facts(lang="csharp", sites=(site("CallAPIGetAsync", "", (ref("ActionUrl.List"),)),)), **{"Post.cs": post})
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 1, 0)

def test_an_any_wrapper_is_a_call_in_js_only():
    any_js = Facts(lang="typescript", wrappers=(Wrapper("send", 0, 1, 1, "ANY", 2),),
                   consts=(Const("U.List", "/v1/x/listbyids", "path", 1),))
    caller = Facts(lang="typescript", sites=(site("send", "", (ref("U.List"),)),))
    idx = Idx({"w.ts": any_js, "c.ts": caller})
    assert resolved_calls("c.ts", caller, idx).calls == (Call("ANY", "/v1/x/listbyids", 10, "client"),)

def test_no_wrapper_counts_no_client_only_for_a_path_constant():  # Q2 = A
    caller = Facts(lang="csharp", sites=(site("LibGet", "", (ref("ActionUrl.List"),)),
                                         site("LibGet", "", (Part("text", "/v1/x/listbyids"),), line=11)))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((), 0, 1)

def test_an_unresolved_ref_is_a_hole():
    caller = Facts(lang="csharp", sites=(site("", "GET", (ref("Nope.Base"), Part("text", "/v1/x/items"))),
                                         site("", "GET", (ref("Nope.Alone"),), line=11)))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx) == Resolved((Call("GET", "/v1/x/items", 10, "client"),), 1, 0)

def test_a_url_constant_in_an_interpolation_keeps_its_path():
    caller = Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.Api"), Part("text", "/items/"), H)),))
    idx, _ = world(caller)
    assert resolved_calls("Svc.cs", caller, idx).calls == (Call("GET", "/api/items/:", 10, "client"),)

def test_the_lookup_budget_counts_the_rest(monkeypatch):
    monkeypatch.setattr(gr, "CONST_LOOKUPS", 2)
    consts = tuple(Const(f"K.C{i}", f"/v1/k/c{i}", "path", 1) for i in range(3))
    caller = Facts(lang="csharp", sites=tuple(site("", "GET", (ref(f"K.C{i}"),), line=10 + i) for i in range(3)))
    idx = Idx({"K.cs": Facts(lang="csharp", consts=consts), "Svc.cs": caller})
    got = resolved_calls("Svc.cs", caller, idx)
    assert len(got.calls) == 2 and got.unresolved == 1

def test_a_constant_of_the_same_file_resolves():
    me = Facts(lang="csharp", consts=URLS.consts, sites=(site("", "GET", (ref("ActionUrl.List"),)),))
    assert resolved_calls("Svc.cs", me, Idx({"Svc.cs": me})).calls == (GET_LIST,)

def test_a_resolved_call_gets_the_references_edge_to_the_route():
    route = Facts(lang="csharp", routes=(Route("http", "GET", "/v1/x/listbyids", "XController.ListByIds", 7, "", "", ""),))
    idx, caller = world(Facts(lang="csharp", sites=(site("", "GET", (ref("ActionUrl.List"),)),)), **{"XController.cs": route})
    _, edges = resolve("r", "Svc.cs", caller, idx)
    assert any(e.kind == "references" and e.dst.endswith("http:GET:/v1/x/listbyids") for e in edges)
```

(Check `Route`'s field order at `graph_model.py:146` before you rely on the positional call above, and use keywords
if it differs.)

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_consts.py --import-mode=prepend -q`
Expected: FAIL with `ImportError: cannot import name 'Resolved'`

- [x] **Step 3: Implement the keys, `Resolved`, `resolved_calls`, `derived_wants` and the merge in `resolve`**

- [x] **Step 4: Run the new tests and the existing resolve tests unchanged**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve_consts.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_resolve_k9.py agentflow/tests/test_graph_resolve_node.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint and commit**

**Depends on:** Task 1

---

### Task 8: The store and the build

**Files:**
- Modify: `agentflow/graph_store.py` (write-open :357, `set_keys` :526, `drop_file` :776, `counts` :947, `calls_of` :1116, `_line` :1370, `_DUMPED` :1513)
- Modify: `agentflow/graph_build.py` (`_resolve_one` :644, `_derive` :660)
- Test: `agentflow/tests/test_graph_store.py`, `agentflow/tests/test_graph_build.py` (`make_repo`, `commit`, `read`, `_route_edges` :1199, `spy_on_resolve` :1068, `need_grammars`)

**Interfaces:**
- Consumes: Task 7's `resolved_calls`, `derived_wants`, `Resolved`, `resolve(..., resolved=)`; the readers (Tasks 3–6) for the build tests.
- Produces, in `graph_store.py`:
  - `RESOLVED_TABLE = "CREATE TABLE IF NOT EXISTS resolved_calls (path TEXT NOT NULL, method TEXT NOT NULL, template TEXT NOT NULL, line INTEGER NOT NULL)"`
    and `RESOLVED_INDEX` on `(path)`.
  - `COUNTS_TABLE = "CREATE TABLE IF NOT EXISTS resolve_counts (path TEXT NOT NULL, name TEXT NOT NULL, n INTEGER NOT NULL, PRIMARY KEY (path, name))"`.
  - All three are created on write-open, beside `ENDPOINTS_TABLE`.
  - `RESOLVE_COUNT_NAMES = ("calls_unresolved", "calls_no_client")`.
  - `set_resolved(conn, path: str, calls: Sequence[Call], counts: Mapping[str, int]) -> None` replaces the path's
    rows. It writes only names in `RESOLVE_COUNT_NAMES` with `n > 0`.
  - `resolved_of(conn, path: str, cap: int = MAX_CALLS) -> tuple[Call, ...]`. Each row is checked again:
    - `method` is in `ROUTE_METHODS`;
    - `_call_key(f"call:{method}:{template}")` is not None;
    - the line is an int in `1..LINE_MAX`.

    A row that fails a check is dropped. A store without the table gives `()`.
  - `set_wants(conn, path, wanted: Iterable[str])` and `set_provides(conn, path, provided: Iterable[str])` each
    replace one side of `set_keys`, which stays.
  - `calls_of` and `_line` merge `resolved_of(conn, path)` into `call_lines(found)`, keeping the lowest line per key.
    A file with no facts row still gives its resolved calls in `calls_of`.
  - `drop_file` deletes the path's rows from both tables, and `_DUMPED` gains both tables (with sorted columns).
  - `counts` adds `"calls_unresolved"`: the sum of every file note's `calls_unresolved: <n>` parts (split at `; `,
    at most nine digits, as `dropped` reads its notes) plus the `resolve_counts` rows of that name. It adds
    `"calls_no_client"` from `resolve_counts`. Each is added only when not 0, as `"calls"` is.
- Produces, in `graph_build.py`:
  - `_resolve_one` computes `resolved = resolved_calls(...)` once (or `Resolved((), 0, 0)` for coarse facts or
    facts with no sites), and passes it to `resolve(..., resolved=resolved)`. It then calls
    `set_resolved(conn, path, resolved.calls, {"calls_unresolved": resolved.unresolved, "calls_no_client": resolved.no_client})`
    and `set_wants(conn, path, wanted(path, facts) | derived_wants(path, facts, index, resolved))`.
  - A path whose facts are gone calls `set_resolved(conn, path, (), {})`.
  - `_derive` writes only provides (`set_provides`), so it never drops derived wants (Review Focus 4).

- [ ] **Step 1: Write the failing tests**

```python
# test_graph_store.py
def test_resolved_calls_round_trip_and_are_checked_on_read(tmp_path):
    conn, temp = graph_store.begin(tmp_path / "g.sqlite", fresh=True)
    graph_store.set_resolved(conn, "Svc.cs", [Call("GET", "/v1/x/listbyids", 4, "client")], {"calls_unresolved": 2, "calls_no_client": 1, "other": 9})
    conn.execute("INSERT INTO resolved_calls VALUES ('Svc.cs', 'FETCH', '/v1/x', 5), ('Svc.cs', 'GET', '/v1/x?k=1', 6), ('Svc.cs', 'GET', '/v1/y', 0)")
    assert graph_store.resolved_of(conn, "Svc.cs") == (Call("GET", "/v1/x/listbyids", 4, "client"),)
    counts = graph_store.counts(conn)
    assert (counts["calls_unresolved"], counts["calls_no_client"]) == (2, 1)
    graph_store.drop_file(conn, "Svc.cs")
    assert graph_store.resolved_of(conn, "Svc.cs") == () and "calls_unresolved" not in graph_store.counts(conn)

def test_a_store_without_the_tables_reads_as_none(tmp_path):
    conn = sqlite3.connect(":memory:")
    assert graph_store.resolved_of(conn, "Svc.cs") == ()

def test_const_and_wrap_keys_never_link():
    for key in ("const:csharp:ActionUrl.List", "wrap:js:get/1"):
        assert all(not graph_store.link_key_fits(key, grain) for grain in ("http", "module", "package", "proto"))
        assert graph_store._wanted_key(key) is None

# test_graph_build.py
URLS = b'public static class ActionUrl { public const string List = "/v1/x/listbyids?{0}"; }\n'
SVC = b'public class Svc { HttpClient _h; public Task A() => _h.GetAsync(ActionUrl.List); public Task B(string u) => _h.GetAsync(u); }\n'
CTRL = b'[ApiController]\n[Route("v1/x")]\npublic class XController : ControllerBase { [HttpGet("listbyids")] public IActionResult ListByIds() => Ok(); }\n'

def cs_repo(tmp_path):
    need_grammars()
    return make_repo(tmp_path, {"Urls/ActionUrl.cs": URLS, "Svc.cs": SVC, "Api/XController.cs": CTRL})

def test_a_cross_file_constant_gives_a_call_an_edge_and_a_count(tmp_path, cfg):
    repo = cs_repo(tmp_path)
    graph_build.build(repo, cfg)
    assert read(repo, graph_store.resolved_of, "Svc.cs") == (Call("GET", "/v1/x/listbyids", 1, "client"),)
    assert read(repo, graph_store.calls_of, "Svc.cs") == [("call:GET:/v1/x/listbyids", 1)]
    assert any("http:GET:/v1/x/listbyids" in e for e in _route_edges(repo, "Svc.cs"))
    assert read(repo, graph_store.counts)["calls_unresolved"] == 1   # B's plain parameter, from the worker's note

def test_a_changed_constant_re_resolves_its_users(tmp_path, cfg, monkeypatch):
    repo = cs_repo(tmp_path)
    graph_build.build(repo, cfg)
    resolved = spy_on_resolve(monkeypatch)
    commit(repo, {"Urls/ActionUrl.cs": URLS.replace(b"listbyids", b"other")})
    graph_build.build(repo, cfg)
    assert "Svc.cs" in resolved
    assert read(repo, graph_store.resolved_of, "Svc.cs") == (Call("GET", "/v1/x/other", 1, "client"),)

def test_a_controller_change_keeps_the_resolved_call_wants(tmp_path, cfg, monkeypatch):
    repo = cs_repo(tmp_path)
    graph_build.build(repo, cfg)
    resolved = spy_on_resolve(monkeypatch)
    commit(repo, {"Api/XController.cs": CTRL.replace(b'"listbyids"', b'"listbyids2"')})
    graph_build.build(repo, cfg)
    assert "Svc.cs" in resolved and not any("listbyids" in e for e in _route_edges(repo, "Svc.cs"))
    assert read(repo, lambda c: graph_store.wanting(c, {"call:GET:/v1/x/listbyids"})) == {"Svc.cs"}
```

The last assertion checks that the derived want survived `_derive`'s rewrite of the controller's keys and Svc.cs's
own re-resolution. Check `wanting`'s signature (`graph_store.py`) before relying on it. Also add `"delta equals full"`
coverage: extend `test_delta_equals_full`'s parametrised edits with `_change_constant` (the edit above, on a repo that
holds `cs_repo`'s three files). `dump` then compares `resolved_calls` and `resolve_counts` too.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_store.py agentflow/tests/test_graph_build.py -k "resolved or constant or const_and_wrap or controller_change or without_the_tables or delta_equals_full" --import-mode=prepend -q`
Expected: FAIL with `AttributeError: module 'agentflow.graph_store' has no attribute 'set_resolved'`

- [ ] **Step 3: Implement the store tables and readers, then the build changes**

- [ ] **Step 4: Run the store and build tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_store.py agentflow/tests/test_graph_build.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint and commit**

**Depends on:** Task 4, Task 6, Task 7

---

### Task 9: `graph status` and `graph show`

**Files:**
- Modify: `agentflow/graph_report.py` (`status_lines` :275, `status_json` :327)
- Test: `agentflow/tests/test_graph_cli.py`

**Interfaces:**
- Consumes: `counts["calls_unresolved"]`, `counts["calls_no_client"]` (Task 8); `calls_of` (Task 8).
- Produces:
  - **The counts line** of `status_lines` appends ` · calls_unresolved <n>` and then ` · calls_no_client <n>`,
    after ` · calls <n>` and before ` · endpoints <n>`, each only when not 0.
  - **`status_json`** always carries `"calls_unresolved": int` and `"calls_no_client": int`.
  - **`graph status --all`** shows them per repository with no change of its own, because it prints `status_lines`.
  - **`graph show <file>`** lists a resolved call as `calls GET /v1/x/listbyids (line N)`, through `calls_of` with
    no change of its own.

- [ ] **Step 1: Write the failing tests**

```python
def test_status_shows_the_unresolved_and_no_client_counts():
    meta = {"commit": "a" * 40}
    lines = graph_report.status_lines(meta, {"files": 3, "calls": 2, "calls_unresolved": 4, "calls_no_client": 1}, 0.0)
    assert "· calls 2 · calls_unresolved 4 · calls_no_client 1" in lines[1]
    assert "calls_unresolved" not in graph_report.status_lines(meta, {"files": 3}, 0.0)[1]
    data = graph_report.status_json(meta, {"files": 3}, 0.0)
    assert (data["calls_unresolved"], data["calls_no_client"]) == (0, 0)

def test_graph_show_and_status_list_a_resolved_call(tmp_path, capsys):
    # a repository with ActionUrl.cs, Svc.cs and XController.cs as in test_graph_build's cs_repo, graph.enabled on;
    # build it through the CLI as the other CLI tests do, then:
    #   `graph show Svc.cs` prints a line "calls GET /v1/x/listbyids (line 1)"
    #   `graph status --json` has "calls_unresolved": 1 and "calls": >= 1
```

Write the second test with the CLI helpers `test_graph_cli.py` already uses to build a repository and call
`flow.main`. Its assertions are the two comment lines.

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py -k "unresolved or resolved_call" --import-mode=prepend -q`
Expected: FAIL with `KeyError: 'calls_unresolved'`

- [ ] **Step 3: Implement the status text and JSON keys**

- [ ] **Step 4: Run the CLI tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py agentflow/tests/test_graph_view.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint and commit**

**Depends on:** Task 8

---

### Task 10: The fixture workspace end to end, the leak test and the hostile build

**Files:**
- Create: `agentflow/tests/fixtures/graph/issue-145/` (the five repositories in File Structure)
- Create: `agentflow/tests/test_graph_issue145.py` (built like `test_graph_k9d.py`: `git_repo`, `pack_text`, `write_user`, `build_all`, `relink`, `links`, `cli`)
- Test: the same file

**Interfaces:**
- Consumes: everything above; `graph_walk.NO_CALLS_MATCHED`; `graph_diagram.as_json`'s `grains` dict on a `repos` edge.
- Produces: no engine code.

The banner is global in `graph_walk.repos` (it shows only when no gated row exists at all). So the bff case is
checked in a world where `bff -> provider` is the only declared line. The banner rule and its text are unchanged
(spec §6).

- [ ] **Step 1: Write the fixture files and the failing tests**

```python
DECLARED = ("consumer -> provider", "frontend -> provider", "bff -> provider")
NAMES = ("provider", "consumer", "frontend", "lib", "bff")
KEY = "http:GET:/v1/x/listbyids"

def test_declared_pairs_get_http_rows(tmp_path):  # criteria 1, 2, 3, 6
    world = make_world(tmp_path, DECLARED)
    rows = {(r.consumer, r.provider, r.key) for r in links().rows if r.grain == "http"}
    assert (world.id("consumer"), world.id("provider"), KEY) in rows
    assert (world.id("frontend"), world.id("provider"), KEY) in rows
    assert not any(c == world.id("bff") for c, _, _ in rows)          # criterion 4: the shared library is not read

def test_the_repos_diagram_draws_the_http_edges(tmp_path, capsys):
    world = make_world(tmp_path, DECLARED)
    code, out = cli(capsys, world.repos["consumer"], "diagram", "repos", "--json")
    assert code == 0
    edges = {(e["src"], e["dst"]): e["grains"] for e in json.loads(out)["edges"]}
    assert edges[(f"repo:{world.id('consumer')}", f"repo:{world.id('provider')}")].get("http", 0) >= 1
    assert edges[(f"repo:{world.id('frontend')}", f"repo:{world.id('provider')}")].get("http", 0) >= 1

def test_the_shared_library_case_keeps_its_banner_and_is_counted(tmp_path, capsys):  # criterion 4, Q2 = A
    world = make_world(tmp_path, ("bff -> provider",))
    code, out = cli(capsys, world.repos["bff"], "diagram", "repos")
    assert graph_walk.NO_CALLS_MATCHED in out
    code, out = cli(capsys, world.repos["bff"], "status", "--json")
    assert json.loads(out)["calls_no_client"] == 1

def test_the_consumer_counts_nothing_lost(tmp_path, capsys):  # criterion 5
    world = make_world(tmp_path, DECLARED)
    code, out = cli(capsys, world.repos["consumer"], "status", "--json")
    data = json.loads(out)
    assert data["calls_unresolved"] == 0 and data["calls_no_client"] == 0 and data["calls"] >= 1

SECRETS = (b"s3cret", b"application/json", b"0123456789abcdef0123456789abcdef01234567", b"key=abc", b"h.example")

def test_no_secret_shaped_constant_reaches_the_store_or_the_links(tmp_path):  # criterion 7
    def plant(dirs):
        (dirs["consumer"] / "Urls" / "Secrets.cs").write_text(
            'public static class Secrets {\n'
            '  public const string Mime = "application/json";\n'
            '  public const string Key = "0123456789abcdef0123456789abcdef01234567";\n'
            '  public const string Base = "https://bot:s3cret@h.example:8443/v1/x/secured?key=abc";\n}\n')
    world = make_world(tmp_path, DECLARED, prepare=plant)
    for blob in (store_bytes(world.repos["consumer"]), links_bytes()):
        assert not any(s in blob for s in SECRETS)

def test_a_hostile_repository_builds_within_the_limits(tmp_path, capsys):  # criterion 7
    def plant(dirs):
        api = dirs["frontend"] / "src" / "hostile"
        api.mkdir()
        (api / "consts.ts").write_text("".join(f'export const C{i} = "/v1/c{i}";\n' for i in range(10_000)))
        (api / "deep.ts").write_text("export const O = " + "{ a: " * 50 + '"/v1/x"' + " }" * 50 + ";\n")
        (api / "args.ts").write_text("f(" + ", ".join(["C1"] * 100_000) + ");\n")
        (api / "get.ts").write_text("".join(f"export class G{n} {{ get(a: string{''.join(f', b{i}?: number' for i in range(n))}) {{ return fetch(a); }} }}\n" for n in range(9)))
        (api / "calls.ts").write_text('import { C1 } from "./consts";\n' + "".join(f"x.get(C1);\n" for _ in range(6000)))
    world = make_world(tmp_path, DECLARED, prepare=plant)
    code, out = cli(capsys, world.repos["frontend"], "status", "--json")
    assert code == 0 and json.loads(out)["calls"] >= 1
```

`make_world(tmp_path, calls, prepare=None)` is `test_graph_k9d.make_shop` with this fixture's `NAMES` and folder,
and it returns the same kind of `Shop`. `store_bytes(repo)` reads the repository's store file
(`graph_store.path_for(...)`, as `test_graph_k9d` finds it). `links_bytes()` reads the workspace's `links.sqlite`.
The hostile build must finish inside `graph.build_timeout_s` and the worker's limits. In the `calls.ts` file, the
sites past `MAX_CALL_SITES` are cut with `call_sites_cut`. Assert that note is on `src/hostile/calls.ts` through
`sql(repo, "SELECT note FROM files WHERE path = ?", "src/hostile/calls.ts")`.

- [ ] **Step 2: Run them and see them fail, then pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_issue145.py --import-mode=prepend -q`
Expected: PASS. Tasks 1–9 are built, so a failure here is a defect in them: fix it in the module that owns it, and
add the missing unit test there too.

- [ ] **Step 3: Run the portability and golden-file checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_graph_k9d.py agentflow/tests/test_graph_links_gateway.py --import-mode=prepend -q`
Expected: PASS. Then `git status --porcelain agentflow/tests/fixtures/explain` prints nothing.

- [ ] **Step 4: Lint and commit**

**Depends on:** Task 9

---

### Task 11: The docs, the changelog and the release

**Files:**
- Modify: `docs/agentflow-playbook.md`:
  - §18 "Routes in code and HTTP calls" (:1536): the new reading of constants, one local, one helper and
    same-repository wrappers. The "Known limits" constant line is replaced by the shared-library limit and what to
    do. `calls_unresolved` and `calls_no_client` are named, and `calls_no_client` is called the sign of a
    shared-library wrapper.
  - §17 "Keeping the indexes current" (:1251): the upgrade note, "run `agentflow graph build --all` once after
    upgrading: C#, TypeScript, TSX and JavaScript files are parsed again".
- Modify: `docs/specs/agentflow-knowledge-graph-k3c.md`: one line under its status line, "Amended by
  `docs/agentflow-issue-145-proposal.md` (constants, one local, one helper call and same-repository wrappers for C#
  and TypeScript/JavaScript)".
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION` :27)
- Modify: `CLAUDE.md` (the K3c paragraph): one sentence that names `graph_paths_csharp.py`/`graph_paths_script.py`,
  `resolved_calls` and the two store tables.
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:** none.

- [ ] **Step 1: Write the playbook, spec-pointer and `CLAUDE.md` lines above**

- [ ] **Step 2: Add the changelog lines under `## [Unreleased]`**

`Added`: "The knowledge graph reads C# and TypeScript/JavaScript calls whose path is a constant (in another file of the
same repository, through one local or one helper call) and calls through same-repository HTTP client wrappers;
`graph status` shows `calls_unresolved` and `calls_no_client`. Wrappers from a shared library are still not read
(#145)." `Changed`: "Run `agentflow graph build --all` once after upgrading: C#, TypeScript, TSX and JavaScript files
are parsed again."

- [ ] **Step 3: Bump the version**

`pyproject.toml` `[project] version` and `pack.ENGINE_VERSION` both become `"3.60"`. Rename `## [Unreleased]` to
`## [3.60] - 2026-12-09`, and add a fresh empty `## [Unreleased]` above it. If `main` has moved past 3.60 by then,
bump past it.

- [ ] **Step 4: Run the packaging test and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` prints `All checks passed!`.

- [ ] **Step 5: Commit**

**Depends on:** Task 10
