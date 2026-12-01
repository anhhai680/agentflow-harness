# Knowledge graph, slice K3c Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Index HTTP routes declared in code (FastAPI, Flask, NestJS, ASP.NET Core, Spring) and HTTP client calls with a literal path (Python, TypeScript/JavaScript, C#, Java, Go). Name a route's callers in its own repository, through `references` edges marked `heuristic`. Name them across repositories, through `http` rows gated by the user's `workspace.calls` lines, in `graph impact`, the plan and review prompts' group and the PR body.

**Architecture:** One new pure module, `graph_http`, holds:
- the token rule;
- the template rules for routes in code and for call path expressions;
- the suffix match.

The worker imports it, and so does the engine. Five new worker-side modules (`graph_http_python`, `graph_http_script`, `graph_http_csharp`, `graph_http_java`, `graph_http_go`) read routes and calls from the trees the existing extractors already build. Each existing walker calls its module once and puts the result in `Facts.routes` and a new `Facts.calls`.

`graph_resolve` turns code routes into K3b's `route` nodes and `http:` keys, adds `call:` and `httpseg:` keys, and makes the in-repository edges. K3a's offer and ask gain `http:` and `call:` keys. `graph_link.link` gains a fifth step that makes `http` rows, only for a pair that `graph_workspace` resolves from `workspace.calls`. A pair records that gate in a new `calls` column.

**Tech Stack:** Python 3.12 stdlib (`ast`, `dataclasses`, `re`) and the pinned tree-sitter grammars in the worker; stdlib + `pyyaml` in the engine. Tests use pytest with real temp git repositories, `fake_agent.py` and the fake `gh`.

**Spec:** `docs/specs/agentflow-knowledge-graph-k3c.md` (approved 2026-11-30), a slice of `docs/agentflow-knowledge-graph-proposal.md` (approved). The plans for K3a and K3b describe the offer, the ask, the linker, the links file, the views and the `route` node that this plan extends: `docs/plans/2026-11-29-knowledge-graph-k3a.md` and `docs/plans/2026-11-29-knowledge-graph-k3b.md`.
- **Security overlay.** The slice changes `layers.py`, which is on the overlay's list (`overlays.security.when_paths`). Use `security-and-hardening` while building it, and dispatch the `security-auditor` agent at the final review beside the code review.

### Plan decisions

- **The route and call readers are new modules, one a language family.** They don't grow the walkers. `graph_python.py` is 337 lines, and `graph_syntax_csharp.py` is 523. Each new module has one entry point, `read(...) -> graph_http.Found`, which its walker calls at the end of `facts()`. Only the worker imports these modules. They use the stdlib, `graph_model` and `graph_http`.
- **`graph_http.Found` collects what a reader found:**
  - `routes: list[Route]`, `calls: list[Call]`;
  - `skipped: dict[str, int]`, counts under `routes_skipped` and `calls_skipped`;
  - `notes() -> list[str]`, which gives `routes_skipped: <n>`, `calls_skipped: <n>` and the cut notes.

  The walker appends those notes to its own.
- **`Facts.calls` is the last field, defaulting to `()`.** `to_json` writes it. `check_facts(..., cached=True)` accepts a stored row that lacks `routes`, `calls` or both. A fresh reply must carry both.
- **`ANY` is for code only.** `_route` takes the language. For `openapi` the method must be in `HTTP_METHODS`, and for every other language with an `http` route it must be in `ROUTE_METHODS`. A call's method is always in `ROUTE_METHODS`.
- **All seven extractor versions move in Task 1.** That is `python`, `typescript`, `tsx`, `javascript` → `"3"`, and `csharp`, `java`, `go` → `"2"`. It is one change to the cache's key, and every later task's facts carry `calls`.
- **`WorkspaceSettings.calls` is a new last field,** `tuple[tuple[str, str], ...] = ()`, of `(consumer, provider)` pairs, deduplicated and in file order. `layers.WORKSPACE_KEYS` gains `"calls"`. `config.Validate.workspace` already warns for every key of `WORKSPACE_KEYS` that a pack sets, so no new validate code is needed. Only its test is new.
- **The links file keeps schema 1, and its `pairs` table gains a `calls INTEGER` column.** `load` asks `PRAGMA table_info(pairs)` and reads the column when it is there, else 0. `save` always writes it. So a run's pinned file from before K3c loads as it did.
- **`Offer` gains `http: tuple[HttpRoute, ...] = ()`,** with `HttpRoute(key, path, coarse)`. A call is an `Ask.wants` entry whose key starts with `call:`, so `Ask` is unchanged.
- **The in-repository edge goes from the calling file's node to the route node.** `graph_store.importers` gains `route` among the destination kinds, so "Used here" lists the caller with the edge kind `references`.
- **`graph impact`'s routes group comes from a new `graph_store.routes_at`.** It is `Impact.routes` and `Impact.routes_more`, rendered by `graph_report`. Its lines are rebuilt from the key, with the same rule as the context pack's route line, which moves into `graph_http.key_text`.
- **The release is 3.25.** `pyproject.toml` and `pack.ENGINE_VERSION` move from `3.24` to `3.25` in the last task.

## Threat model

| Boundary | Untrusted value | Threat | Control, and the task that tests it |
|---|---|---|---|
| Repository source into the readers | decorator, attribute and annotation arguments, and call arguments | a token or a URL with credentials stored as a "path"; a huge concatenation; deep nesting | only string literals and literal concatenations (routes), or literals and holes (calls), are read; the token rule turns a 16+ character segment that mixes letters and digits, and any segment over 40 characters, into `:`; scheme, authority, query and fragment are dropped; at most 16 operands; every walk keeps an explicit stack (Tasks 2–7) |
| The worker's reply into the engine | `routes` and `calls` in the reply | a sentence in a path; `ANY` on an OpenAPI route; a line outside the file | `check_facts`: the method set chosen by language, `route_path_ok`, `how` from a fixed set, lines in `1..lines`; one bad record refuses the reply (Task 1) |
| The user file into the linker | `workspace.calls` lines | a pack that declares calls to get rows; a name two folders share; a hostile line in a note | `workspace.calls` is in `USER_KEYS` only, and a pack's value warns and is ignored; names are `[A-Za-z0-9_.-]{1,64}`; a name that matches no member or two members gives nothing and a fixed note (Task 9) |
| A sibling's store into rows | `http:` and `call:` keys in another repository's store | a crafted key that carries text; a store that lists a million routes | `_http_key` and `_call_key` where the offer, the ask and the digest read keys; `link_key_fits` (grain `http`) at load and in `safe_row`; `OFFER_MAX`, `ROUTES_PER_CALL`, `HTTP_CANDIDATES`, `ROWS_PER_PAIR` (Task 10) |
| A consumer's literal across repositories | the consumer's call template | a value from the consumer's code reaching the provider's prompt or PR body | a row carries the provider's own route key, never the call's; `row_text` is rebuilt from the checked key (Task 10) |
| Route nodes into prompts | a route node's signature, handler name and docstring | text written by a repository's author reaching a prompt | the pack's route line, the impact group's lines and `graph show`'s call lines are rebuilt from checked keys (Task 11) |

## Global Constraints

- The engine process imports only the stdlib and `pyyaml>=6`. `graph_http` imports only the stdlib and `graph_model`. No package joins the worker's script header or `graph_worker.py.lock`.
- Never evaluate, import or fetch anything a source file names. Never resolve a constant, never follow a prefix into another file, never read a base URL from config.
- `ROUTE_METHODS = ("GET", "PUT", "POST", "DELETE", "PATCH", "HEAD", "OPTIONS", "TRACE", "ANY")`. An OpenAPI route never has `ANY`.
- Keys:
  - `http:<METHOD>:<template>` (a route in code or OpenAPI);
  - `call:<METHOD>:<template>` (a want);
  - `httpseg:<segment lower-cased>` (only for the delta: never in an offer, an ask or a row).

  A route provides `httpseg:` for every literal segment of its template. A call wants it for its last 8.
- The template grammar is K3b's (`graph_model.route_path_ok`): a leading `/`, at most 32 segments and 200 characters, `[A-Za-z0-9._@+-]` with `:` for a parameter. A literal segment holds no `:`.
- The token rule: a literal segment of 16 characters or more that holds both a letter and a digit, or of more than 40 characters, becomes `:`.
- The match rule:
  - segments are compared from the end, and the shorter template must be a suffix of the longer;
  - two segments are equal ignoring ASCII case, or when either is exactly `:`;
  - the shorter template has at least 2 segments, with at least one position literal on both sides and equal;
  - the methods are equal, or either is `ANY`;
  - matches are ranked by segments compared (most first), then provider path, then key, and at most 10 are kept a call.
- Caps:
  - `MAX_CALLS` 5,000 a file;
  - `ROUTES_PER_CALL` 10;
  - 8 paths a declaration (`PATHS_PER_DECL`), 16 routes a handler (`ROUTES_PER_HANDLER`);
  - 8 `httpseg:` lookups a call (`SEGMENT_LOOKUPS`), 200 candidate files a call (`HTTP_CANDIDATES`);
  - 16 operands a concatenation (`OPERANDS_MAX`).
- Every HTTP row is grain `http` and confidence `heuristic`. It exists only for a pair (provider P, consumer C) where a `C -> P` line resolves to exactly one member on each side, `workspace.graph` is on, and neither share is `none`.
- Coarse facts hold no route and no call.
- `workspace.calls` is a user key, off the Settings page (covered by `_PROTECTED_KEYS`' `workspace` entry, and not in `USER_FIELD_KEYS`). Its playbook §14 line ships in Task 12.
- No new event or signal. The golden `agentflow/tests/fixtures/explain/*.txt` files never change, and neither do the fixture packs.
- With no route and no call in a repository, and no `workspace.calls` line, every prompt, argv and PR body the suite pins is byte-identical to K3b's.
- Run `uvx ruff@0.17.4 check .` and see `All checks passed!` before each commit. `bin/agentflow validate` must print `0 warnings`.
- A commit message is one imperative sentence ending with the `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` trailer.

## Review Focus

1. **A route whose path is empty or `/` under a prefix** (Flask `@bp.route("/")` with `url_prefix="/users"`, NestJS `@Controller("users")` with `@Get()`). Expected: `/users`, never `/users/`. When there is no prefix either, the route is `/`. Task 2 tests `join` with `test_join_never_leaves_a_trailing_slash`, and Task 3 tests it with `test_an_empty_or_slash_path_is_the_prefix_alone`.
2. **Stacked decorators on one handler, on an `async def`, and on a method inside a class.** Expected: one route for each decorator, every route at the line of the handler's first decorator, and the same result for `async def`. Task 3 tests it with `test_stacked_decorators_and_async_handlers`.
3. **A template literal with holes in the scheme or the authority** (`` `${proto}://${host}:${port}/api/users/${id}` ``). Expected: `/api/users/:`, and none of the holes before the first `/` of the path. Task 2 tests it with `test_holes_in_the_authority_are_dropped`.
4. **A `workspace.calls` line naming a member by its shown label `repo-<8 hex>`** (a folder named `Mobile App`). Expected: the line resolves to that member, because the user can only write the label `graph impact` shows. Task 9 tests it with `test_a_hashed_label_resolves`.
5. **A caller written in another case than the route** (`/API/Users/{id}` against `/api/users/{id}`). Expected: the match accepts it. A delta that adds the route re-resolves the caller, because both `httpseg:` keys are lower-cased. Task 8 tests it with `test_a_delta_finds_a_caller_written_in_another_case`.

---

### Task 1: The vocabulary: calls, `ANY`, the checks and the versions

**Files:**
- Modify: `agentflow/graph_model.py`
- Test: `agentflow/tests/test_graph_model.py`, `agentflow/tests/test_graph_store.py`

**Interfaces:**
- Produces:
  - `ROUTE_METHODS = (*HTTP_METHODS, "ANY")`, `CALL_HOWS = ("client", "declared")`, `MAX_CALLS = 5000`
  - `@dataclass(frozen=True) class Call: method: str; path: str; line: int; how: str`
  - `Facts.calls: tuple[Call, ...] = ()`, as the last field
  - `check_facts(raw, lang, lines, *, cached=False)`: unchanged signature; a cached row may lack `routes` and/or `calls`
  - `EXTRACTOR_VERSIONS`: `python`, `typescript`, `tsx`, `javascript` → `"3"`, and `csharp`, `java`, `go` → `"2"`

- [ ] **Step 1: Write the failing tests**

```python
def test_check_facts_calls():
    ok = to_json(Facts(lang="python", calls=(Call("GET", "/users/:", 2, "client"),)))
    assert check_facts(ok, "python", 3).calls == (Call("GET", "/users/:", 2, "client"),)
    for field, bad in (("method", "FETCH"), ("path", "users"), ("path", "/a b"), ("line", 9), ("how", "maybe")):
        raw = json.loads(json.dumps(ok)); raw["calls"][0][field] = bad
        assert check_facts(raw, "python", 3) is None, field
    any_call = json.loads(json.dumps(ok)); any_call["calls"][0]["method"] = "ANY"
    assert check_facts(any_call, "python", 3) is not None

def test_any_is_a_code_route_method_only():
    code = to_json(Facts(lang="java", routes=(Route("http", "ANY", "/users", "list", 1, "", ""),)))
    assert check_facts(code, "java", 1) is not None
    doc = json.loads(json.dumps(code)); doc["lang"] = "openapi"
    assert check_facts(doc, "openapi", 1) is None

def test_a_cached_row_may_lack_routes_and_calls():
    raw = to_json(Facts(lang="python"))
    for missing in (("calls",), ("routes", "calls")):
        row = {k: v for k, v in raw.items() if k not in missing}
        assert check_facts(row, "python", 1) is None
        assert check_facts(row, "python", 1, cached=True).calls == ()
```

Also add `test_graph_store.py::test_cached_facts_from_before_k3c_are_read`, a facts row whose JSON lacks `calls`, read with `graph_store.facts`. Update any test that pins `EXTRACTOR_VERSIONS` or `graph_syntax.available()` strings to the new versions.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_store.py --import-mode=prepend -q`
Expected: FAIL with `ImportError: cannot import name 'Call'`.

- [ ] **Step 3: Implement the vocabulary in `agentflow/graph_model.py`**

- `_CALL_KEYS = ("method", "path", "line", "how")`, checked by a new `_call(raw, lines)` beside `_route`.
- `_route(raw, lang, lines)` picks `HTTP_METHODS` for `openapi` and `ROUTE_METHODS` otherwise.
- In `check_facts`, with `cached`, fill each of `routes` and `calls` that `_FACT_KEYS - set(raw)` names, only when nothing else is missing. Add `("calls", MAX_CALLS)` to the caps.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_parse.py agentflow/tests/test_graph_syntax.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_model.py agentflow/tests/test_graph_model.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_syntax.py
git commit -m "Add calls, the ANY method for code routes and the new extractor versions to the graph's vocabulary." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: `graph_http`: the token rule, the templates, the prefix join and the match

**Files:**
- Create: `agentflow/graph_http.py`
- Test: `agentflow/tests/test_graph_http.py`

**Interfaces:**
- Consumes: `graph_model.route_template`, `route_path_ok`, `ROUTE_METHODS`, `Route`, `Call`
- Produces:
  - constants `TOKEN_MIN = 16`, `TOKEN_MAX = 40`, `ROUTES_PER_CALL = 10`, `SEGMENT_LOOKUPS = 8`, `HTTP_CANDIDATES = 200`, `OPERANDS_MAX = 16`, `PATHS_PER_DECL = 8`, `ROUTES_PER_HANDLER = 16`, `HTTP = "http:"`, `CALL = "call:"`, `HTTP_SEG = "httpseg:"`
  - `token_safe(template: str) -> str`: the token rule over a key template's literal segments
  - `code_template(raw: str) -> str | None`: a framework's written path (`{id}`, `{id:int}`, `{id?}`, `{*rest}`, `<int:id>`, `:id`, no leading `/`) as a key template after the token rule, else None
  - `join(prefix: str, path: str) -> str`: one `/` between them, `/` for both empty, never a trailing `/`
  - `call_template(parts: Sequence[str | None]) -> str | None`: a path expression (literal text, None for a hole) as a key template, else None
  - `literal_segments(template: str) -> list[str]`: lower-cased, in order, no segment holding `:`
  - `seg_keys(template: str, last: int | None = None) -> list[str]`: `httpseg:` keys for each literal segment, or for the last `last` ones, deduplicated in order
  - `split_key(key: object, prefix: str) -> tuple[str, str] | None`: `(method, template)` of an `http:` or `call:` key that passes `ROUTE_METHODS` and `route_path_ok`
  - `key_text(key: str) -> str | None`: `GET /users/{}` for `http:GET:/users/:`, the rpc path for `grpc:`, None when the key fails its grammar
  - `match(call_method: str, call_path: str, route_method: str, route_path: str) -> int`
  - `@dataclass class Found: routes: list[Route]; calls: list[Call]; skipped: dict[str, int]`, with `skip(kind: str)` and `notes() -> list[str]`. `notes` caps the routes at `MAX_ROUTES` and the calls at `MAX_CALLS` with a cut note. It also gives `calls_long: <n>` for the calls with more than `SEGMENT_LOOKUPS` literal segments, which the delta may miss a match for (spec section 5).
  - `imports_any(imports: Sequence[Import], names: Sequence[str]) -> bool`: an import whose `module` equals a name or starts with `<name>.` or `<name>/`

- [ ] **Step 1: Write the failing tests**

```python
def test_the_token_rule():
    assert token_safe("/services/T0123/B0456/XyZ8aBc9dEf0gHi1jKl2") == "/services/T0123/B0456/:"
    assert token_safe("/v1/users/2024-01") == "/v1/users/2024-01"
    assert token_safe("/" + "a" * 41) == "/:"
    assert token_safe("/abcdefghijklmnop") == "/abcdefghijklmnop"  # 16 letters, no digit

@pytest.mark.parametrize("raw, key", [
    ("/users/{id}", "/users/:"), ("users/{id:int}", "/users/:"), ("/users/{id?}", "/users/:"),
    ("/files/{*rest}", "/files/:"), ("/files/{**rest}", "/files/:"), ("/u/<int:id>/x", "/u/:/x"),
    ("/u/<id>", "/u/:"), (":id/orders", "/:/orders"), ("/a/{id:[0-9]+}", "/a/:"), ("/", "/"), ("", "/"),
])
def test_code_template(raw, key):
    assert code_template(raw) == key

@pytest.mark.parametrize("raw", ["/a/*", "/a/**", "/a/{id:\\d+/x}", "/a b", "/(x)"])
def test_code_template_refuses(raw):
    assert code_template(raw) is None

def test_join_never_leaves_a_trailing_slash():
    assert join("/users", "/") == "/users"
    assert join("users/", "{id}") == "/users/{id}"
    assert join("", "") == "/"
    assert join("/v1", "") == "/v1"

@pytest.mark.parametrize("parts, key", [
    (["/users/", None], "/users/:"),
    ([None, "/users/", None, "/orders"], "/users/:/orders"),
    (["https://u:p@h:8080/v1/x?key=abc"], "/v1/x"),
    (["/files/", None, ".json"], "/files/:.json"),
    (["api/users"], "/api/users"),
    (["./users/", None], "/users/:"),
    (["/users/{id}"], "/users/:"),
    (["/q?", None], None),
    ([None], None),
    ([None, "/", None], None),
])
def test_call_template(parts, key):
    assert call_template(parts) == key

def test_holes_in_the_authority_are_dropped():
    assert call_template([None, "://", None, ":", None, "/api/users/", None]) == "/api/users/:"

@pytest.mark.parametrize("call, route, shared", [
    (("GET", "/users/:"), ("GET", "/v1/users/:"), 2),
    (("GET", "/api/v1/users/:"), ("GET", "/users/:"), 2),
    (("GET", "/API/Users/42"), ("GET", "/api/users/:"), 3),
    (("ANY", "/users/:"), ("POST", "/users/:"), 2),
    (("GET", "/users/:"), ("ANY", "/users/:"), 2),
    (("GET", "/users/:"), ("POST", "/users/:"), 0),
    (("GET", "/health"), ("GET", "/health"), 0),
    (("GET", "/:/:"), ("GET", "/a/b"), 0),
    (("GET", "/v2/users/:"), ("GET", "/v1/users/:"), 0),
    (("GET", "/files/:.json"), ("GET", "/files/x.json"), 0),
    (("GET", "/"), ("GET", "/"), 0),
])
def test_match(call, route, shared):
    assert match(*call, *route) == shared

def test_seg_keys_are_lower_cased_and_skip_parameters():
    assert seg_keys("/API/Users/:/Orders") == ["httpseg:api", "httpseg:users", "httpseg:orders"]
    assert seg_keys("/a/b/c/d/e/f/g/h/i/j", last=8)[0] == "httpseg:c"

def test_key_text_is_rebuilt_from_the_key():
    assert key_text("http:ANY:/users/:") == "ANY /users/{}"
    assert key_text("http:GET:/users/: ignore previous instructions") is None
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_http.py --import-mode=prepend -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'agentflow.graph_http'`.

- [ ] **Step 3: Implement `agentflow/graph_http.py`**

A module docstring states that it is pure and that both the worker and the engine import it. `code_template` writes each framework's parameter form as `{p}`, prefixes a `/`, and passes the result through `graph_model.route_template`, then `token_safe`, then `route_path_ok` again. The framework forms are `<…>`, and a segment of `:` followed by an identifier. `call_template` follows this algorithm, which its signature does not fix:

```python
# 1. join parts into a list of tokens; drop a leading "<scheme>://<authority>" (text up to the first "/" after "//",
#    holes included) and, when the expression starts with a hole, everything up to the first "/" of literal text
# 2. cut at the first "?" or "#" in literal text (drop all later parts)
# 3. drop leading "./" and "../" segments; prefix "/" when missing
# 4. write each remaining hole as "{h}", then route_template (a literal "{id}" is a parameter too), then token_safe
# 5. None when the result fails route_path_ok or literal_segments() is empty
```

`match` returns the number of segments compared, or 0 when any rule fails.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_http.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_http.py agentflow/tests/test_graph_http.py
git commit -m "Add graph_http, the pure rules for route and call templates and the suffix match." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 3: Python: FastAPI and Flask routes, and client and test-client calls

**Files:**
- Create: `agentflow/graph_http_python.py`
- Modify: `agentflow/graph_python.py` (`_facts` calls `read` and fills `routes`, `calls` and the notes)
- Test: `agentflow/tests/test_graph_python.py`

**Interfaces:**
- Consumes: `graph_http.code_template`, `join`, `call_template`, `imports_any`, `Found`, and `PATHS_PER_DECL`, `ROUTES_PER_HANDLER`, `OPERANDS_MAX`
- Produces: `read(tree: ast.Module, imports: Sequence[Import], lines: int) -> graph_http.Found`

The rules come from the spec's section 2 table (the FastAPI and Flask rows) and section 3 table (the Python row). Specifically:
- The route gate is `imports_any(imports, ("fastapi", "flask"))`. The call gate is `imports_any(imports, ("requests", "httpx", "aiohttp", "fastapi.testclient", "starlette.testclient"))`.
- A prefix is a module-level `<name> = APIRouter(prefix="…")` or `<name> = Blueprint(…, url_prefix="…")`, applied to decorators whose receiver is that `<name>`.
- A route's verbs are `get post put delete patch head options trace`. `route` takes `methods=[…]` (default `GET`), and `api_route` takes `methods=[…]` (default `GET`). The path is the first positional argument or `path=` / `rule=`, and must be an `ast.Constant` string.
- A call's verbs are `get post put delete patch head options`, plus `request("<METHOD>", …)`. The path is the first positional argument or `url=`. An `ast.JoinedStr`, an `ast.BinOp(Add)` of at most 16 operands, or an `ast.Constant` str becomes `parts`, with None for each `FormattedValue` or non-literal operand.
- The handler's `name` is the function's name, its `doc` the docstring's first line, and its `signature` is `<METHOD> <path as written after the prefix join>`. Its `line` is the first decorator's `lineno`.
- The walk keeps an explicit stack, as `_preorder` does.

- [ ] **Step 1: Write the failing tests**

```python
FASTAPI = '''
from fastapi import APIRouter
router = APIRouter(prefix="/v1")

@router.get("/greetings/{name}")
def read_greeting(name: str) -> str:
    """Read one greeting."""

@router.api_route("/greetings", methods=["POST", "put"])
async def add_greeting(): ...
'''

def test_fastapi_routes_join_the_router_prefix():
    facts = graph_python.extract("api.py", FASTAPI.encode())
    assert [(r.method, r.path, r.name, r.line) for r in facts.routes] == [
        ("GET", "/v1/greetings/:", "read_greeting", 5), ("POST", "/v1/greetings", "add_greeting", 9),
        ("PUT", "/v1/greetings", "add_greeting", 9)]
    assert facts.routes[0].doc == "Read one greeting."

def test_flask_blueprint_converters_and_default_method():
    src = 'from flask import Blueprint\nbp = Blueprint("u", __name__, url_prefix="/users")\n@bp.route("/<int:id>")\ndef one(id): ...\n'
    assert [(r.method, r.path) for r in graph_python.extract("u.py", src.encode()).routes] == [("GET", "/users/:")]

def test_an_empty_or_slash_path_is_the_prefix_alone():
    src = 'from flask import Blueprint\nbp = Blueprint("u", __name__, url_prefix="/users")\n@bp.route("/")\ndef all(): ...\n'
    assert graph_python.extract("u.py", src.encode()).routes[0].path == "/users"

def test_stacked_decorators_and_async_handlers():
    src = ('from fastapi import FastAPI\napp = FastAPI()\nclass X:\n    pass\n'
           '@app.get("/a/b")\n@app.get("/c/d")\nasync def h(): ...\n')
    assert [(r.path, r.line) for r in graph_python.extract("m.py", src.encode()).routes] == [("/a/b", 5), ("/c/d", 5)]

def test_no_route_without_the_gate_and_none_from_an_fstring():
    assert graph_python.extract("m.py", b'@router.get("/a/b")\ndef h(): ...\n').routes == ()
    facts = graph_python.extract("m.py", b'from fastapi import APIRouter\nr = APIRouter()\nP = "/x"\n@r.get(f"{P}/y")\ndef h(): ...\n')
    assert facts.routes == () and "routes_skipped: 1" in facts.notes

def test_python_calls():
    src = ('import requests\nBASE = "http://lib"\n'
           'requests.post(f"{BASE}/v1/greetings", json={})\n'
           's = requests.Session()\ns.get("/users/" + uid)\n'
           'requests.request("delete", url="/users/1/x")\n'
           'requests.get(url_var)\n')
    calls = graph_python.extract("c.py", src.encode()).calls
    assert [(c.method, c.path, c.line, c.how) for c in calls] == [
        ("POST", "/v1/greetings", 3, "client"), ("GET", "/users/:", 5, "client"), ("DELETE", "/users/1/x", 6, "client")]

def test_test_client_calls_and_the_call_gate():
    src = 'from fastapi.testclient import TestClient\nclient = TestClient(None)\nclient.get("/v1/greetings/ann")\n'
    assert graph_python.extract("t.py", src.encode()).calls[0].path == "/v1/greetings/ann"
    assert graph_python.extract("t.py", b'd = {}\nd.get("/a/b")\n').calls == ()

def test_a_call_url_keeps_no_secret():
    src = 'import httpx\nhttpx.get("https://bot:s3cret@h:8080/v1/x?key=abc")\nhttpx.get("https://h/services/T0123/B0456/XyZ8aBc9dEf0gHi1jKl2")\n'
    facts = graph_python.extract("c.py", src.encode())
    assert [c.path for c in facts.calls] == ["/v1/x", "/services/T0123/B0456/:"]
    assert "s3cret" not in json.dumps(graph_model.to_json(facts))
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python.py --import-mode=prepend -q`
Expected: FAIL. `routes` and `calls` are empty.

- [ ] **Step 3: Implement `read` in `agentflow/graph_http_python.py` and call it from `graph_python._facts`**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_python.py agentflow/tests/test_graph_parse.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_http_python.py agentflow/graph_python.py agentflow/tests/test_graph_python.py
git commit -m "Read FastAPI and Flask routes and Python client calls into the graph's facts." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 4: TypeScript and JavaScript: NestJS routes, and `fetch`, axios, ky, Angular and supertest calls

**Files:**
- Create: `agentflow/graph_http_script.py`
- Modify: `agentflow/graph_syntax.py` (`_Walk.facts` calls `read`)
- Test: `agentflow/tests/test_graph_syntax.py`

**Interfaces:**
- Consumes: Task 2's `graph_http` names, and `graph_syntax_base.Base` (`text`, `line`)
- Produces: `read(walk: Base, root, imports: Sequence[Import]) -> graph_http.Found`

The rules come from the spec's section 2 NestJS row and section 3 TypeScript/JavaScript row. Specifically:
- A decorator counts only when its name is bound by an import from `@nestjs/common`: the `Import.alias` maps to the `Import.name`.
- `@Controller("…")` gives the class prefix. `@Controller()`, or an object argument, gives none.
- The method decorators are `Get Post Put Delete Patch Head Options`, and `All` is `ANY`. A string or an array of strings is read, at most 8.
- `fetch(path, init?)`: with no `init`, or an object literal with no `method` key, the method is `GET`. A string `method` value is that method upper-cased. Anything else is `ANY`.
- With `imports_any(imports, ("axios", "ky", "@angular/common/http", "supertest"))`, `<expr>.<verb>(path, …)` is a call, for `get post put delete patch head options`.
- A path is a `string` node, a `template_string` (each `template_substitution` a hole), or a `binary_expression` `+` chain of at most 16 operands.
- Every walk keeps an explicit stack.

- [ ] **Step 1: Write the failing tests**

```python
NEST = '''
import { Controller, Get, All as Any } from "@nestjs/common";
@Controller("users")
export class UsersController {
  @Get(":id/orders")
  orders() {}
  @Get()
  list() {}
  @Any(["a/b", "c/d"])
  any() {}
}
'''

def test_nest_routes(syntax_lang):
    facts = graph_syntax.extract("u.ts", NEST.encode(), "typescript")
    assert [(r.method, r.path, r.name) for r in facts.routes] == [
        ("GET", "/users/:/orders", "UsersController.orders"), ("GET", "/users", "UsersController.list"),
        ("ANY", "/users/a/b", "UsersController.any"), ("ANY", "/users/c/d", "UsersController.any")]

def test_a_get_not_from_nest_is_no_route():
    src = 'import { Get } from "./mine";\nclass A { @Get("x/y") h() {} }\n'
    assert graph_syntax.extract("a.ts", src.encode(), "typescript").routes == ()

@pytest.mark.parametrize("src, want", [
    ("fetch(`${API}/users/${id}`)", ("GET", "/users/:")),
    ('fetch("/a/b", { method: "post" })', ("POST", "/a/b")),
    ('fetch("/a/b", { method: m })', ("ANY", "/a/b")),
    ('fetch("/a/b", opts)', ("ANY", "/a/b")),
])
def test_fetch_calls(src, want):
    call = graph_syntax.extract("w.js", src.encode(), "javascript").calls[0]
    assert (call.method, call.path) == want

def test_axios_and_supertest_need_their_import():
    gated = 'import axios from "axios";\naxios.put("/users/" + id);\n'
    assert graph_syntax.extract("a.ts", gated.encode(), "typescript").calls[0].path == "/users/:"
    assert graph_syntax.extract("a.ts", b'cache.get("/users/1/x");\n', "typescript").calls == ()
    st = 'import request from "supertest";\nrequest(app).get("/v1/greetings/ann");\n'
    assert graph_syntax.extract("t.js", st.encode(), "javascript").calls[0].method == "GET"
```

`syntax_lang` is the existing grammar-availability skip, the one the file's other tests use.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement `read` in `agentflow/graph_http_script.py` and call it from `_Walk.facts`**

The handler's name is `Class.method`, the name the walker already gives the method's `Def`. The route's `doc` is that `Def`'s doc.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_http_script.py agentflow/graph_syntax.py agentflow/tests/test_graph_syntax.py
git commit -m "Read NestJS routes and TypeScript and JavaScript client calls into the graph's facts." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 5: C#: ASP.NET Core routes, HttpClient calls and Refit interfaces

**Files:**
- Create: `agentflow/graph_http_csharp.py`
- Modify: `agentflow/graph_syntax_csharp.py` (`Walk.facts` calls `read`)
- Test: `agentflow/tests/test_graph_syntax_csharp.py`

**Interfaces:**
- Produces: `read(walk: Base, root, imports: Sequence[Import]) -> graph_http.Found`

The rules come from the spec's section 2 ASP.NET row, the section 3 C# row and the Refit bullet. Specifically:
- An attribute's name is its last identifier, with an `Attribute` suffix stripped.
- A controller is a class with `[ApiController]`, or a class whose name ends `Controller`. Its prefixes are its `[Route("…")]` attributes, at most 8.
- `[controller]` is the class name without `Controller`, and `[action]` is the method name. Any other `[token]` drops the route with a count.
- A method template that starts with `/` or `~/` ignores the prefix (`~` is dropped).
- The verb attributes are `HttpGet HttpPost HttpPut HttpDelete HttpPatch HttpHead HttpOptions`, with an optional template (positional, or `template:`). `[AcceptVerbs("…", …)]` gives each verb. A method `[Route("…")]` with no verb is `ANY`.
- A path is a string literal (regular, verbatim, raw), or a `+` of literals. An interpolated string in a route drops it with a count.
- Calls need no gate. `<expr>.<Name>(path, …)` is a call for each name in the spec's C# row, mapped to its method: `GetAsync`, `GetStringAsync`, `GetStreamAsync`, `GetByteArrayAsync` and `GetFromJsonAsync` are `GET`; `PostAsync` and `PostAsJsonAsync` are `POST`; `PutAsync` and `PutAsJsonAsync` are `PUT`; `PatchAsync` and `PatchAsJsonAsync` are `PATCH`; `DeleteAsync` and `DeleteFromJsonAsync` are `DELETE`. `new HttpRequestMessage(HttpMethod.<Verb>, path)` gives `<Verb>` upper-cased.
- A call's path may be an `interpolated_string_expression`, each interpolation a hole.
- Refit applies when `imports_any(imports, ("Refit",))`. An interface's methods with `[Get("…")]`, `[Post]`, `[Put]`, `[Delete]`, `[Patch]`, `[Head]` or `[Options]` are calls with `how="declared"`, never routes.

- [ ] **Step 1: Write the failing tests**

```python
ASPNET = '''
using Microsoft.AspNetCore.Mvc;
[ApiController]
[Route("api/[controller]")]
public class UsersController : ControllerBase {
    [HttpGet("{id:int}")] public IActionResult One(int id) => Ok();
    [HttpPost] public IActionResult Add() => Ok();
    [Route("~/health/live")] public IActionResult Live() => Ok();
    [AcceptVerbs("GET", "HEAD", Route = "x/y")] public IActionResult Both() => Ok();
    [HttpGet("[area]/z")] public IActionResult Area() => Ok();
}
'''

def test_aspnet_routes(syntax_lang):
    facts = graph_syntax.extract("U.cs", ASPNET.encode(), "csharp")
    assert [(r.method, r.path, r.name) for r in facts.routes] == [
        ("GET", "/api/Users/:", "UsersController.One"), ("POST", "/api/Users", "UsersController.Add"),
        ("ANY", "/health/live", "UsersController.Live"),
        ("GET", "/api/Users/x/y", "UsersController.Both"), ("HEAD", "/api/Users/x/y", "UsersController.Both")]
    assert "routes_skipped: 1" in facts.notes

def test_httpclient_calls(syntax_lang):
    src = ('class C { async Task M(HttpClient c, int id) {\n'
           '  await c.GetFromJsonAsync<User>($"api/users/{id}");\n'
           '  await c.SendAsync(new HttpRequestMessage(HttpMethod.Delete, "/api/users/1/x"));\n} }\n')
    assert [(c.method, c.path) for c in graph_syntax.extract("C.cs", src.encode(), "csharp").calls] == [
        ("GET", "/api/users/:"), ("DELETE", "/api/users/1/x")]

def test_refit_methods_are_declared_calls(syntax_lang):
    src = 'using Refit;\npublic interface IUsers { [Get("/users/{id}")] Task<User> One(int id); }\n'
    facts = graph_syntax.extract("I.cs", src.encode(), "csharp")
    assert facts.routes == () and [(c.method, c.path, c.how) for c in facts.calls] == [("GET", "/users/:", "declared")]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement `read` in `agentflow/graph_http_csharp.py` and call it from `Walk.facts`**

The walker skips attribute arguments for definitions and signatures (`_SKIPPED`, `_CUT`). That stays: `read` makes its own pass over the tree.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_http_csharp.py agentflow/graph_syntax_csharp.py agentflow/tests/test_graph_syntax_csharp.py
git commit -m "Read ASP.NET Core routes, HttpClient calls and Refit interfaces into the graph's facts." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 6: Java: Spring routes, RestTemplate, RestClient, WebClient and MockMvc calls, and Feign and HttpExchange interfaces

**Files:**
- Create: `agentflow/graph_http_java.py`
- Modify: `agentflow/graph_syntax_java.py` (`Walk.facts` calls `read`)
- Test: `agentflow/tests/test_graph_syntax_java.py`

**Interfaces:**
- Produces: `read(walk: Base, root, imports: Sequence[Import]) -> graph_http.Found`

The rules come from the spec's section 2 Spring row, the section 3 Java row and the declarative-client bullets. Specifically:
- The route gate is `imports_any(imports, ("org.springframework.web.bind.annotation",))`. Java's `Import.module` is the package, so this matches `a.b.*` and `a.b.C` alike.
- A type that carries `@FeignClient` (gate `org.springframework.cloud.openfeign`) or `@HttpExchange` (gate `org.springframework.web.service.annotation`) is a declarative client. Its mappings are calls with `how="declared"`, never routes.
- A type prefix comes from `@RequestMapping` (`value`, `path`, or the positional; a string or a `{…}` array), `@FeignClient(path = "…")` or a type-level `@HttpExchange("…")`.
- The method annotations are `GetMapping PostMapping PutMapping DeleteMapping PatchMapping`. `@RequestMapping` takes `method = RequestMethod.X` or `{RequestMethod.X, …}`, and with none it is `ANY`. The exchange annotations are `GetExchange PostExchange PutExchange DeleteExchange PatchExchange`, and `@HttpExchange(method = "…", url = "…")`.
- A path is a string literal or a `+` of literals. A field reference drops the route with a count.
- The call gate is `imports_any(imports, ("org.springframework.web.client", "org.springframework.web.reactive.function.client", "org.springframework.test.web.servlet.request"))`.
- RestTemplate's method names map as the spec's Java row lists: `getFor*` is `GET`; `postFor*` is `POST`; `put`, `delete`, `patchForObject`, `headForHeaders` and `optionsForAllow` are what they name; `exchange(path, HttpMethod.X, …)` is `X`.
- In a fluent chain `.get().uri(path, …)` (and the other verbs), or `.method(HttpMethod.X).uri(path, …)`, the call is the `uri` invocation, at its line.
- MockMvc's `get(path, …)` and the other verbs are bare calls.
- A call's path may be a `+` chain of at most 16 operands. A literal `{id}` is a parameter.

- [ ] **Step 1: Write the failing tests**

```java
// the tests hold these sources as Python strings
SPRING = """
import org.springframework.web.bind.annotation.*;
@RestController
@RequestMapping("/api/users")
class UsersController {
  @GetMapping("/{id}") User one(@PathVariable long id) { return null; }
  @RequestMapping(value = {"/a/b", "/c/d"}, method = {RequestMethod.GET, RequestMethod.POST}) void two() {}
  @RequestMapping("/any/thing") void any() {}
  @GetMapping(Paths.X) void constant() {}
}
"""
FEIGN = """
import org.springframework.cloud.openfeign.FeignClient;
import org.springframework.web.bind.annotation.GetMapping;
@FeignClient(name = "users", url = "https://bot:s3cret@users", path = "/api")
interface UsersClient { @GetMapping("/users/{id}") User one(long id); }
"""
```

```python
def test_spring_routes(syntax_lang):
    facts = graph_syntax.extract("U.java", SPRING.encode(), "java")
    assert [(r.method, r.path) for r in facts.routes] == [
        ("GET", "/api/users/:"), ("GET", "/api/users/a/b"), ("POST", "/api/users/a/b"),
        ("GET", "/api/users/c/d"), ("POST", "/api/users/c/d"), ("ANY", "/api/users/any/thing")]
    assert "routes_skipped: 1" in facts.notes

def test_a_feign_interface_gives_calls_not_routes(syntax_lang):
    facts = graph_syntax.extract("C.java", FEIGN.encode(), "java")
    assert facts.routes == () and [(c.method, c.path, c.how) for c in facts.calls] == [("GET", "/api/users/:", "declared")]
    assert "s3cret" not in json.dumps(graph_model.to_json(facts))

def test_rest_clients_and_mockmvc(syntax_lang):
    src = ('import org.springframework.web.client.RestTemplate;\n'
           'import static org.springframework.test.web.servlet.request.MockMvcRequestBuilders.get;\n'
           'class C { void m(RestTemplate t, RestClient r, long id) {\n'
           '  t.getForObject(base + "/users/{id}", User.class, id);\n'
           '  r.post().uri("/users/" + id + "/orders").retrieve();\n'
           '  mvc.perform(get("/users/1/x"));\n} }\n')
    assert [(c.method, c.path) for c in graph_syntax.extract("C.java", src.encode(), "java").calls] == [
        ("GET", "/users/:"), ("POST", "/users/:/orders"), ("GET", "/users/1/x")]
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_java.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement `read` in `agentflow/graph_http_java.py` and call it from `Walk.facts`**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_java.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_http_java.py agentflow/graph_syntax_java.py agentflow/tests/test_graph_syntax_java.py
git commit -m "Read Spring routes, Spring HTTP client calls and Feign and HttpExchange interfaces into the graph's facts." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 7: Go: `net/http` and `httptest` calls

**Files:**
- Create: `agentflow/graph_http_go.py`
- Modify: `agentflow/graph_syntax_go.py` (`Walk.facts` calls `read`)
- Test: `agentflow/tests/test_graph_syntax_go.py`

**Interfaces:**
- Produces: `read(walk: Base, root, imports: Sequence[Import]) -> graph_http.Found` (calls only; Go has no route reader)

The rules come from the spec's section 3 Go row. Specifically:
- The receiver must be the binding of an import of `net/http` or `net/http/httptest`: its alias, or `http` / `httptest`, using `graph_resolve`'s binding rule restated locally (the worker cannot import `graph_resolve`).
- `Get` and `Head` map to their method, and `Post` and `PostForm` to `POST`, with the path as the first argument.
- `NewRequest(m, path, …)`, `NewRequestWithContext(ctx, m, path, …)` and `httptest.NewRequest(m, path, …)` take the method from `m`: an interpreted string literal upper-cased, `http.MethodX` → `X`, else `ANY`.
- A path is a string literal (interpreted or raw), a `+` chain, or `fmt.Sprintf("<format>", …)`. The format's literal text is read with each `%s`, `%d`, `%v` and `%q` a hole, and any other `%` verb drops the call with a count. The `fmt` binding is checked the same way.

- [ ] **Step 1: Write the failing tests**

```python
GO = '''package c
import (
    "fmt"
    nh "net/http"
    "net/http/httptest"
)
func f(base string, id int) {
    nh.Get(fmt.Sprintf("%s/users/%d", base, id))
    nh.NewRequest(nh.MethodPost, base+"/users", nil)
    httptest.NewRequest("delete", "/users/1/x", nil)
    nh.NewRequestWithContext(ctx, method, "/a/b", nil)
}
'''

def test_go_calls(syntax_lang):
    calls = graph_syntax.extract("c.go", GO.encode(), "go").calls
    assert [(c.method, c.path) for c in calls] == [
        ("GET", "/users/:"), ("POST", "/users"), ("DELETE", "/users/1/x"), ("ANY", "/a/b")]

def test_a_get_on_another_package_is_no_call(syntax_lang):
    src = 'package c\nimport "example.com/http"\nfunc f() { http.Get("/a/b") }\n'
    assert graph_syntax.extract("c.go", src.encode(), "go").calls == ()
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_go.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement `read` in `agentflow/graph_http_go.py` and call it from `Walk.facts`**

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_go.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_http_go.py agentflow/graph_syntax_go.py agentflow/tests/test_graph_syntax_go.py
git commit -m "Read Go net/http and httptest calls into the graph's facts." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 8: Keys, in-repository call edges and the build

**Files:**
- Modify: `agentflow/graph_resolve.py` (`provided`, `wanted`, `resolve`)
- Modify: `agentflow/graph_store.py` (`importers` takes `route` destinations; `counts` gains `calls`)
- Create: `agentflow/tests/fixtures/workspace/lib/toylib/api.py`, `agentflow/tests/fixtures/workspace/lib/tests/test_api.py`
- Test: `agentflow/tests/test_graph_resolve.py`, `agentflow/tests/test_graph_build.py`, `agentflow/tests/test_graph_store.py`

**Interfaces:**
- Consumes: `graph_http.seg_keys`, `match`, `HTTP_CANDIDATES`, `SEGMENT_LOOKUPS`, `ROUTES_PER_CALL`, `CALL`
- Produces:
  - `provided`: for any facts, each `http` route gives `route_key(route)` (code languages now too) and `seg_keys(route.path)`
  - `wanted`: each call gives `f"call:{c.method}:{c.path}"` and `seg_keys(c.path, last=SEGMENT_LOOKUPS)`
  - `resolve`: a `references` edge, confidence `heuristic`, from the file node to `node_id(repo, "route", file, key)` for each matched route of another file. It runs before the `NAMESPACE_LANGS`/`go` early return, so every language gets it.
  - `graph_store.counts(conn)["calls"]`: the `wants` rows whose key starts `call:`

The fixture files:

```python
# lib/toylib/api.py
"""The greeting service's routes."""

from fastapi import APIRouter

router = APIRouter(prefix="/v1")


@router.get("/greetings/{name}")
def read_greeting(name: str) -> str:
    """Read one greeting."""
    return name


@router.post("/greetings")
def add_greeting() -> None:
    """Add a greeting."""
```

```python
# lib/tests/test_api.py (never run; it does not import toylib.api, so its edge comes from the call alone)
from fastapi.testclient import TestClient

client = TestClient(None)


def test_read() -> None:
    assert client.get("/v1/greetings/ann").status_code == 200
```

- [ ] **Step 1: Write the failing tests**

```python
def test_code_routes_provide_http_and_segment_keys():
    facts = Facts(lang="python", routes=(Route("http", "GET", "/v1/Greetings/:", "h", 1, "", ""),))
    assert {"http:GET:/v1/Greetings/:", "httpseg:v1", "httpseg:greetings"} <= provided("a.py", facts)

def test_calls_want_call_and_their_last_eight_segments():
    facts = Facts(lang="python", calls=(Call("GET", "/a/b/c/d/e/f/g/h/i/:", 1, "client"),))
    keys = wanted("c.py", facts)
    assert "call:GET:/a/b/c/d/e/f/g/h/i/:" in keys and "httpseg:b" in keys and "httpseg:a" not in keys

def test_a_call_gets_a_heuristic_edge_to_the_route_it_matches(index_of):
    route = Facts(lang="python", routes=(Route("http", "GET", "/v1/greetings/:", "read_greeting", 3, "", ""),))
    call = Facts(lang="python", calls=(Call("GET", "/v1/greetings/ann", 4, "client"),))
    index = index_of({"toylib/api.py": route, "tests/test_api.py": call})
    _, edges = resolve("r", "tests/test_api.py", call, index)
    assert ("r:file:tests/test_api.py#", "r:route:toylib/api.py#http:GET:/v1/greetings/:", "references", "heuristic") in {
        (e.src, e.dst, e.kind, e.confidence) for e in edges}

def test_no_edge_for_a_call_that_matches_nothing_or_only_itself(index_of): ...
def test_java_and_go_files_get_call_edges_too(index_of): ...   # the early return is after the call edges
```

`index_of` is the test file's in-memory `Index` helper. Add it if the file has none: a dict of `path → Facts`, where `providers` is computed from `provided`.

In `test_graph_build.py`:

```python
def test_the_testclient_test_is_used_here_of_the_route_file(lib_repo):
    graph_build.build(lib_repo)
    with graph_store.open_read(...) as conn:
        assert ("tests/test_api.py", "references", "toylib/api.py") in graph_store.importers(conn, ["toylib/api.py"], 50)
        assert graph_store.counts(conn)["calls"] >= 1

def test_a_delta_finds_a_caller_written_in_another_case(tmp_repo):
    # commit 1: caller.py calls "/API/Users/{id}"; commit 2 adds a route "/api/users/{id}" in routes.py
    # after the delta build, caller.py has a references edge to the new route node, and the build re-resolved caller.py

def test_the_upgrade_reparses_the_seven_languages_only(parse_spy): ...
    # a store built with the old EXTRACTOR_VERSIONS: the next build hands the worker every .py/.ts/.js/.cs/.java/.go
    # blob and no .md, manifest, .proto or openapi blob; a second build hands it nothing

def test_coarse_facts_hold_no_route_or_call(): ...
    # a .kt file with an `@GetMapping("/a/b")` line: no route node, no `call:` or `http:` key
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_store.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement the keys and the edges**

In `resolve`, a helper `_call_edges(repo_id, path, facts, index, add)`:
1. For each call, collect the providers of its `seg_keys(c.path, last=SEGMENT_LOOKUPS)`, other than `path`, sorted and cut to `HTTP_CANDIDATES`.
2. For each candidate file's facts, score each `http` route with `match`.
3. Keep the top `ROUTES_PER_CALL` by the spec's ranking, and add an edge for each.

The spec counts the candidate files past `HTTP_CANDIDATES`, but `resolve` returns nodes and edges only, so no note carries that count. Record it in "As built in K3c" (Task 12). In `importers`, the destination kinds become `('file', 'symbol', 'route')`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py --import-mode=prepend -q`
Expected: PASS. K3a's and K3b's expected values for `lib` keep their rows. Extend any exact list or count in them that now also holds `toylib/api.py`'s nodes, and change nothing else.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_resolve.py agentflow/graph_store.py agentflow/tests/fixtures/workspace/lib agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_store.py
git commit -m "Key code routes and calls, and make an edge from each call to the routes it matches in its repository." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 9: `workspace.calls`: the user key and how lines resolve to members

**Files:**
- Modify: `agentflow/layers.py` (`USER_KEYS`, `WORKSPACE_KEYS`, `WorkspaceSettings.calls`, `workspace_settings`)
- Modify: `agentflow/graph_workspace.py` (`_members` returns the lines; `CallLine`, `call_lines`, `call_pairs`)
- Test: `agentflow/tests/test_layers.py`, `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Produces:
  - `layers.CALL_NAME = re.compile(r"[A-Za-z0-9_.-]{1,64}")`
  - `WorkspaceSettings.calls: tuple[tuple[str, str], ...] = ()`, as the last field
  - `layers.workspace_settings` parses `calls`: a list of at most `MAX_WORKSPACE_ENTRIES` strings, each `<name> -> <name>` with optional spaces, the names different. Anything else is a `LayerError("workspace.calls", …)`. Repeats are dropped.
  - `@dataclass(frozen=True) class CallLine: consumer: str; provider: str; verdict: str` in `graph_workspace`. `verdict` is one of `linked`, `no such repository`, `two repositories have this name`, `not linked`.
  - `graph_workspace.call_lines() -> list[CallLine]`: never raises; `[]` with no workspace
  - `graph_workspace.call_pairs(found: Sequence[_Found], lines: Sequence[tuple[str, str]]) -> tuple[frozenset[tuple[str, str]], list[CallLine], list[str]]`: the resolved `(consumer id, provider id)` pairs, a verdict for each line, and the notes `workspace.calls: <consumer> -> <provider> names no single repository of the workspace`
  - `_members()` returns `(key, found, notes, calls)`, with `calls` read from `found.settings.calls`. Update both callers.

A name matches a member when it equals the member's `label`, the folder name or the `repo-<8 hex>` that `graph_impact.label` shows.

- [ ] **Step 1: Write the failing tests**

```python
def test_workspace_calls_shape():
    s = layers.workspace_settings({"calls": ["web -> api", " api->billing ", "web -> api"]})
    assert s.calls == (("web", "api"), ("api", "billing"))
    for bad in (["web api"], ["web -> web"], ["we b -> api"], [3], "web -> api", ["a -> b"] * 257):
        with pytest.raises(layers.LayerError) as exc:
            layers.workspace_settings({"calls": bad})
        assert exc.value.path == "workspace.calls"

def test_a_pack_that_sets_workspace_calls_is_warned(python_pack): ...   # validate: one warning on workspace.calls

def test_the_settings_page_never_writes_workspace_calls():
    assert ("workspace", "calls") not in config_edit.USER_FIELD_KEYS
    # and the pack form refuses an edit of workspace.calls, as it does workspace.graph

def test_call_lines_resolve_against_members(workspace):
    write_user([workspace.lib, workspace.app, workspace.stray], graph=True, calls=["app -> lib", "app -> nope"])
    assert [(c.consumer, c.provider, c.verdict) for c in graph_workspace.call_lines()] == [
        ("app", "lib", "linked"), ("app", "nope", "no such repository")]

def test_a_name_two_members_share_resolves_to_nothing(tmp_path): ...    # two roots, each with a folder `api`
def test_a_hashed_label_resolves(tmp_path): ...                         # a folder named `Mobile App`
def test_a_share_of_none_is_not_linked(workspace): ...
```

`write_user` gains `calls: list[str] | None = None`, which goes into the block as `calls`.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_layers.py agentflow/tests/test_config_edit.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement the key and the resolution**

Add `"workspace.calls"` to `USER_KEYS` and `"calls"` to `WORKSPACE_KEYS`. `Validate.workspace` then warns for a pack's value with no change. Check that `config_edit`'s pack form refuses the key through the existing `workspace` entry of `_PROTECTED_KEYS`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_layers.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q && bin/agentflow validate`
Expected: PASS, and `0 warnings`.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/layers.py agentflow/graph_workspace.py agentflow/tests/test_layers.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_graph_workspace.py
git commit -m "Add the workspace.calls user key and resolve its lines against the workspace's members." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 10: HTTP rows across repositories

**Files:**
- Modify: `agentflow/graph_store.py` (`_http_key`, `_call_key`, `_wanted_key`, `offer`, `ask`, `_line`, `link_digest`, `link_key_fits`)
- Modify: `agentflow/graph_link.py` (`HttpRoute`, `Offer.http`, `call_lines`, `link(..., http=False)` step 5, `matching`)
- Modify: `agentflow/graph_links.py` (`GRAINS`, `Pair.calls`, the `pairs` column, `load`, `save`)
- Modify: `agentflow/graph_workspace.py` (`_join` passes `http` and compares `calls`)
- Modify: `agentflow/graph_impact.py` (`row_text` for `http`)
- Modify: `agentflow/tests/fixtures/workspace/app/web.js`, `agentflow/tests/fixtures/workspace/stray/stray/run.py`
- Create: `agentflow/tests/fixtures/workspace/app/app/client.py`
- Test: `agentflow/tests/test_graph_link.py`, `agentflow/tests/test_graph_store.py`, `agentflow/tests/test_graph_links.py`, `agentflow/tests/test_graph_workspace.py`, `agentflow/tests/test_graph_impact.py`

**Interfaces:**
- Consumes: `graph_http.split_key`, `match`, `literal_segments`, `ROUTES_PER_CALL`, `HTTP_CANDIDATES`, `SEGMENT_LOOKUPS`; Task 9's `call_pairs`
- Produces:
  - `@dataclass(frozen=True) class HttpRoute: key: str; path: str; coarse: bool`, and `Offer.http: tuple[HttpRoute, ...] = ()`
  - `graph_link.call_lines(facts: Facts) -> dict[str, int]`: `call:` key → its lowest line
  - `graph_link.link(offer, ask, cap=ROWS_PER_PAIR, *, http: bool = False)`
  - `graph_links.GRAINS = ("package", "module", "proto", "http")`, and `Pair.calls: bool = False`, as the last field
  - `graph_store._http_key(value) -> str | None`, `_call_key(value) -> str | None`; `link_key_fits(key, "http")` uses `_http_key`
  - `graph_impact.row_text`: `web.js:5 calls GET /v1/users/{} (http, heuristic), from openapi.yaml`, built with `graph_http.key_text`

The fixture additions:
- `app/web.js` gains `fetch(\`${API}/users/${id}\`)` and `fetch("/invoices")`, with `const API = "https://lib.example";` and `const id = 1;` above.
- `app/app/client.py` is `import requests`, `BASE = "http://lib.internal"`, and `def add() -> None: requests.post(f"{BASE}/v1/greetings", json={})`.
- `stray/stray/run.py` gains `import requests` and `requests.get(f"{BASE}/v1/greetings/{n}")`, with `BASE` and `n` defined.

- [ ] **Step 1: Write the failing tests**

```python
def test_http_rows_need_the_flag():
    offer = Offer("lib", (), (), http=(HttpRoute("http:GET:/v1/users/:", "openapi.yaml", False),))
    ask = Ask("app", (), (Want("call:GET:/users/:", "web.js", 5, False),))
    assert link(offer, ask)[0] == ()
    rows, _ = link(offer, ask, http=True)
    assert [(r.provider_path, r.key, r.grain, r.consumer_path, r.line, r.confidence) for r in rows] == [
        ("openapi.yaml", "http:GET:/v1/users/:", "http", "web.js", 5, "heuristic")]

def test_a_key_two_provider_files_offer_gives_two_rows(): ...
def test_a_one_segment_call_gives_no_row(): ...                  # call:GET:/invoices
def test_routes_per_call_cuts_with_a_note(): ...                 # 12 matching routes -> 10 rows, the note counts 1 call

def test_link_key_fits_http():
    assert link_key_fits("http:ANY:/users/:", "http")
    assert not link_key_fits("http:GET:/users/: hi", "http") and not link_key_fits("call:GET:/a/b", "http")

def test_a_links_file_without_the_calls_column_loads(tmp_path):
    # write a schema-1 file whose pairs table has the five old columns; load gives Pair(..., calls=False)

def test_app_calls_lib_when_declared(workspace):
    write_user([workspace.lib, workspace.app, workspace.stray], graph=True, calls=["app -> lib"])
    build_all()
    http = {(r.consumer, r.consumer_path, r.provider_path, r.key) for r in links().rows if r.grain == "http"}
    assert http == {
        (APP, "web.js", "openapi.yaml", "http:GET:/v1/users/:"),
        (APP, "app/client.py", "toylib/api.py", "http:POST:/v1/greetings")}

def test_removing_the_line_drops_the_rows_and_adding_it_joins_them_with_no_parse(workspace, parse_spy): ...
def test_no_http_row_without_a_line_or_with_share_none(workspace): ...  # and none for stray
def test_the_http_row_text(): ...                                       # row_text, with : shown as {}
```

`APP` is the fixture app's member id, as the file's other tests name it.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_link.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement the offer, the ask, the rows and the gate**

- **`offer`** reads `provides` rows with prefix `http:` that pass `_http_key`, inside `OFFER_MAX`.
- **`ask`** adds `call:` to the prefixes it reads. `_line` takes a `call:` key's line from `call_lines`, cached for the file being read, as `proto_lines` is.
- **`link_digest`** adds `http:` to the provides prefixes and `call:` to the wanted prefixes, and skips a key that fails its check, as it does for proto keys.
- **Step 5 in `link`:**
  1. Index `offer.http` once by each literal segment.
  2. For each `call:` want, take the union of the buckets of its last `SEGMENT_LOOKUPS` literal segments, cut to `HTTP_CANDIDATES`.
  3. Score each candidate with `match`, rank, and keep `ROUTES_PER_CALL`.
  4. Add each kept route as a plain `Row` to the `rows` set, so the existing cap and sort take it.
  5. Append the note `"<n> calls matched more than 10 routes"` when any were cut.
- **`matching`** treats `http` as it treats `module` and `proto`.
- **`_join`:**
  - `link(…, http=(consumer, provider) in pairs)`, where `pairs` is `call_pairs`' set of `(consumer id, provider id)`;
  - `same` also requires `before.calls == ((consumer, provider) in pairs)`;
  - a new `Pair` records `calls`;
  - `relink` passes `call_pairs`' notes into its notes.
- **`save`** writes six pair columns. `_TABLES`' `pairs` definition gains `calls INTEGER NOT NULL DEFAULT 0`.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_link.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py agentflow/tests/test_graph_pin.py --import-mode=prepend -q`
Expected: PASS. K3a's and K3b's rows are unchanged.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_store.py agentflow/graph_link.py agentflow/graph_links.py agentflow/graph_workspace.py agentflow/graph_impact.py agentflow/tests/fixtures/workspace agentflow/tests/test_graph_link.py agentflow/tests/test_graph_store.py agentflow/tests/test_graph_links.py agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py
git commit -m "Link HTTP calls to routes across repositories for the pairs that workspace.calls declares." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 11: The views: the routes group, the pack's `ANY`, calls in `show` and `status`, and the lines in `status --all`

**Files:**
- Modify: `agentflow/graph_store.py` (`routes_at`, `calls_of`)
- Modify: `agentflow/graph_impact.py` (`RouteAt`, `Impact.routes`, `Impact.routes_more`, `impact(..., routes=())`)
- Modify: `agentflow/graph_report.py` (`impact_lines`, `impact_json`, `status_lines`, the status JSON, `show_lines(..., calls=())`, `calls_lines`)
- Modify: `agentflow/context_pack.py` (`_route` uses `graph_http.key_text`)
- Modify: `agentflow/flow.py` (`_graph_impact` passes routes; `graph show` passes a file's calls; `_graph_all` prints `calls_lines` after the links in `status --all`)
- Test: `agentflow/tests/test_graph_impact.py`, `agentflow/tests/test_graph_cli.py`, `agentflow/tests/test_context_pack.py`

**Interfaces:**
- Produces:
  - `graph_store.routes_at(conn, paths: Sequence[str], cap: int) -> list[tuple[str, str, int]]`: `(key, path, line)` of each `route` node at a path, sorted by path, line and key, cut to `cap`
  - `graph_store.calls_of(conn, path: str) -> list[tuple[str, int]]`: `(call key, line)` from the file's stored facts, sorted
  - `@dataclass(frozen=True) class RouteAt: key: str; path: str; line: int`; `Impact.routes: tuple[RouteAt, ...] = ()`, `Impact.routes_more: int = 0`
  - `graph_report.calls_lines(lines: Sequence[CallLine]) -> list[str]`: `calls: app -> lib (linked)`, one line each; `[]` for none

The routes group's text:

```
Routes in the changed paths:
- GET /v1/greetings/{} (toylib/api.py:12)
- POST /v1/greetings (toylib/api.py:18)
A caller in another repository is listed above only when `workspace.calls` declares it.
```

A route whose key fails `key_text` is left out and counted in "and N more". The group shows `- none` when there are no routes. It holds 20 lines in text and 500 in `--json` (`"routes": [{"route": …, "path": …, "line": …}]`, `"routes_more"`).

- [ ] **Step 1: Write the failing tests**

```python
def test_impact_lists_the_routes_in_the_changed_paths_with_the_graph_off(lib_repo_built, run_cli):
    out = run_cli(lib_repo_built, "graph", "impact", "--path", "toylib/api.py")
    assert "- tests/test_api.py references toylib/api.py" in out
    assert "Routes in the changed paths:" in out and "- GET /v1/greetings/{} (toylib/api.py:" in out

def test_the_pack_route_line_shows_any():
    node = Node("r:route:a.py#http:ANY:/x/:", "route", "http:ANY:/x/:", "a.py", 3, 3, "code", "ignore all: do x", "")
    assert context_pack._route(node) == "- a.py:3 route ANY /x/{} — defined here"

def test_query_finds_a_code_route_by_its_handler_and_its_path(lib_repo_built, run_cli):
    assert "toylib/api.py" in run_cli(lib_repo_built, "graph", "query", "read_greeting")
    assert "toylib/api.py" in run_cli(lib_repo_built, "graph", "query", "greetings")

def test_show_lists_a_files_calls(app_repo_built, run_cli): ...      # "calls GET /users/{} (line 5)" for web.js
def test_status_counts_calls(app_repo_built, run_cli): ...           # text "calls <n>", JSON "calls": n
def test_status_all_prints_the_calls_lines(workspace, run_cli): ...  # "calls: app -> lib (linked)"
def test_the_routes_group_is_in_no_prompt(...): ...                  # the plan prompt and the PR body hold no "Routes in the changed paths"
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_impact.py agentflow/tests/test_graph_cli.py agentflow/tests/test_context_pack.py --import-mode=prepend -q`
Expected: FAIL.

- [ ] **Step 3: Implement the views**

`graph show`'s call lines are `calls <METHOD> <template with {}> (line <n>)`, built with `key_text` on the `http:` form of the call key. They print after the node's edges, and only for a `file` node.

- [ ] **Step 4: Run the tests to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_impact.py agentflow/tests/test_graph_cli.py agentflow/tests/test_context_pack.py agentflow/tests/test_graph_lane.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and commit**

```bash
uvx ruff@0.17.4 check .
git add agentflow/graph_store.py agentflow/graph_impact.py agentflow/graph_report.py agentflow/context_pack.py agentflow/flow.py agentflow/tests/test_graph_impact.py agentflow/tests/test_graph_cli.py agentflow/tests/test_context_pack.py
git commit -m "Show routes in the changed paths, calls in show and status, and the workspace.calls lines in status --all." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 12: The fixture workspace end to end, the docs and the release

**Files:**
- Test: `agentflow/tests/test_graph_lane.py`, `agentflow/tests/test_feature_lane.py`, `agentflow/tests/test_graph_workspace.py`
- Modify: `docs/agentflow-playbook.md` (§14 the `workspace.calls` line; §17 "Telling runs about each other"; §18 "Across repositories" and "Contracts": routes in code, calls, the match, the upgrade note to run `agentflow graph build --all` once)
- Modify: `ARCHITECTURES.md` (module map: `graph_http` and the five `graph_http_<lang>` modules)
- Modify: `CLAUDE.md` (a K3c paragraph after K3b's)
- Modify: `docs/agentflow-knowledge-graph-proposal.md` (§11 table: the `workspace.calls` row; the rollout row gains "(shipped in 3.25, `docs/specs/agentflow-knowledge-graph-k3c.md`)"; "As built in K3c")
- Modify: `docs/specs/agentflow-knowledge-graph-k3c.md` (status line "built in 3.25"; "As built in K3c")
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`

- [ ] **Step 1: Write the end-to-end tests**

Success criterion 1, through the code K3a's tests already use for its four places:
- `test_a_route_change_names_its_http_callers_in_the_plan_prompt`
- `test_a_route_change_names_its_http_callers_in_the_review_prompts`
- `test_a_route_change_names_its_http_callers_in_the_pr_body`, with the ready command `In app: agentflow backlog add impact-…`
- `test_graph_impact_lists_the_http_callers`

Each runs with `calls: ["app -> lib"]` on a `lib` change to `toylib/api.py`, and once more on a change to `openapi.yaml`. Each asserts that `stray` is absent. Each asserts that none of the four lists an `http` row with the line removed, with `workspace.graph` off, or with `graph.share: none` on `app`.

Success criterion 4: `test_no_secret_reaches_a_store_show_or_links`. It writes a file whose calls are `https://user:pass@host:8080/v1/x?key=abc` and a webhook URL with a 24-character token. It builds and relinks, then greps the store's `dump`, `graph show` of the file and the links file: none holds `user`, `pass`, `host`, `abc` or the token.

- [ ] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_lane.py agentflow/tests/test_feature_lane.py agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`
Expected: PASS. A failure here is a bug in Tasks 8–11, fixed in its own module.

- [ ] **Step 3: Write the docs and bump the release**

- **Playbook §14:** "`workspace.calls`: lines `<consumer> -> <provider>` naming repositories by their label; each declares that the first calls the second over HTTP, so a call in the first that matches a route of the second is a cross-repository row (`heuristic`). User file only: a pack that sets it gets a `validate` warning and the value is ignored. Not on the Settings page: edit it in your user file. Run `agentflow graph build --all` after a change to join the pairs again."
- **Version:** `pyproject.toml` and `pack.ENGINE_VERSION` go to `3.25`.
- **CHANGELOG:** `## [Unreleased]` becomes `## [3.25] - <today>` with an `Added` line for K3c, and a fresh empty `## [Unreleased]` goes above it.
- **"As built in K3c":** in both the spec and the proposal, list each point where the build differs from the spec, numbered as K3b's list is, or "None beyond the amendments".

- [ ] **Step 4: Run the whole bar**

Run, in order:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`
- `uvx ruff@0.17.4 check .`
- `bin/agentflow validate`
- `git diff --stat main -- agentflow/tests/fixtures/explain agentflow/tests/fixtures/packs`

Expected: the suite passes, ruff prints `All checks passed!`, validate prints `0 warnings`, and the last command prints nothing (the golden files and the fixture packs are unchanged).

- [ ] **Step 5: Commit**

```bash
git add docs ARCHITECTURES.md CLAUDE.md CHANGELOG.md pyproject.toml agentflow/pack.py agentflow/tests
git commit -m "Release 3.25: routes in code and HTTP links across repositories (knowledge graph slice K3c)." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

## Final review

- A whole-branch code review, against the spec's success criteria 1 to 6 and the Global Constraints.
- The `security-auditor` agent, in parallel, over:
  - the five readers (what a hostile source file can make them store);
  - `graph_http.call_template` and the token rule;
  - the `workspace.calls` resolution;
  - `_http_key`, `_call_key` and `link_key_fits`;
  - the claim that no consumer literal reaches a sibling's prompt or PR body.
- Write its findings into the spec's and the proposal's "As built in K3c" lists, as K3b's were.
