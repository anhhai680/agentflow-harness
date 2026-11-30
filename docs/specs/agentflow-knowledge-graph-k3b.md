# Spec: knowledge graph slice K3b — contracts: OpenAPI and proto documents, and proto links

Status: approved (2026-11-29; decisions settled in the spec session and its grilling, see "Decisions"; built in 3.24, see "As built in K3b")

Slice K3b of `docs/agentflow-knowledge-graph-proposal.md` (status `approved`). That proposal is the design, and this
spec does not repeat it. The model, the worker, the delta build, the `.gitignore` rule and the store are K1's and K1b's.
The context layer, the pinned snapshot and `{context}` are K2's. The workspace, the offer and the ask, the linker,
`links.sqlite`, `graph impact`, the "Used outside this repository" group and the PR section are K3a's
(`docs/specs/agentflow-knowledge-graph-k3a.md`). They stay as built.

The proposal's K3b row ("the `contract` extractor (OpenAPI, proto, attribute and decorator routes)") is split in two
(decision 4):
- **K3b** (this spec) reads contract **documents**: OpenAPI and `*.proto`. It adds `route` nodes and their keys, and
  links proto consumers across repositories.
- **K3c** reads routes from code (ASP.NET, Spring, FastAPI, Flask and NestJS attributes and decorators), adds the
  consumer side of HTTP (client calls with a literal path, gated by a declared service dependency), and makes HTTP
  rows cross repositories.

This spec settles:
- which files are contract documents, and how each is read with nothing but the stdlib;
- what a `route` node is, and the grammar of the keys it provides;
- what a proto consumer asks for, and the rule that joins it to a provider;
- what the existing views (`graph query|show|impact`, the context pack, the K3a group, the PR section) show of it.

Where this spec differs from the proposal's text or from K3a's, the difference is listed under "Amendments".

## Objective

After K3a a run is told which sibling repositories import its packages and modules. It is told nothing about its
contracts. A change to a `.proto` service that another repository's `.proto` imports is planned, reviewed and opened as
a pull request with no one told about that consumer. An OpenAPI document's operations cannot be found with `graph
query` at all, because the file is not parsed. K3b changes both:

- **Proto consumers are named.** A sibling `.proto` file that imports one of this repository's proto files, or uses a
  type of one of its proto packages, is a row. It appears in `graph impact`, in the plan and review steps' "Used outside
  this repository" group and in the PR body's "Cross-repository impact" section, through K3a's code, with one new grain.
- **Contracts are indexed.** Each OpenAPI operation and each proto RPC is a `route` node: `graph query`, `graph show`
  and the context pack can find it, and `graph impact`'s "Used here" lists the proto files that import a changed one.
- **K3c needs no re-parse.** Every route's key is stored when its document is first read, so K3c's HTTP join reads keys
  that are already in the store.

Who it is for: the developer whose repositories share proto contracts, and anyone who wants an API's operations
in the index.

Not in K3b:
- routes declared in code by attributes or decorators, client calls, the `workspace.calls` gate and every HTTP row
  across repositories (K3c);
- `google.api.http` options on an RPC (gRPC transcoding), AsyncAPI, GraphQL schemas, and `buf.yaml` or `buf.lock`
  dependencies. A later slice can add them if a real workspace needs them;
- following a `$ref`, whether to another file, a URL or inside the document. A path item that is a `$ref` is a note;
- a contract file under a vendored folder (`third_party/`, `vendor/`, …): it stays left out, as every vendored file is;
- any new config key, event or signal.

## Assumptions

1. **Off means unchanged.** With `graph.enabled` off and `workspace.graph` off, nothing of K3b runs. With the graph on
   in a repository that has no `.proto` and no OpenAPI file, every store, prompt and PR body is the same as K3a's,
   except that the store's facts may carry an empty `routes` list.
2. **A contract document is found by its name.** `graph_select` decides a path's language from its name alone (pure:
   no file is opened). A `.proto` file is `proto`. An OpenAPI document is a `.yaml`, `.yml` or `.json` file whose
   lower-cased basename starts with `openapi` or `swagger` or holds `.openapi.` or `.swagger.` (`openapi.yaml`,
   `swagger.json`, `openapi-v2.yml`, `billing.openapi.yaml`). A document named otherwise is not read, and the playbook
   says how to name one. The worker then checks what is inside the file (section 2).
3. **The worker stays stdlib.** Both readers are new stdlib modules that the worker imports, beside `graph_markdown`
   and `graph_xml`. No package joins the worker's header or its lock, and the engine process parses neither format.
4. **A proto import is a declared dependency.** To use a type of another file, protoc needs an `import` of that file.
   So a consumer's import of a provider's proto path is the dependency that K3a's decision 2 demands for a module
   link, written in the contract itself. A copied proto (the consumer holds its own file of the same package and
   path) is the consumer's own, so it gives no row, as a key a consumer provides itself gives none in K3a.
5. **The first build after upgrading parses the contract files only.** A build whose engine version moved already takes
   every listed path (`graph_build`, step 1), and a path's facts come from the cache by blob id, language and
   extractor version. A path whose language changes from none to `proto` or `openapi` has no cached facts, so it is
   parsed. No other blob is parsed again: cached facts that lack the new `routes` field read as having no routes, and
   no existing extractor's version moves.

## Design

### 1. Facts, nodes and keys

`graph_model` gains:

- the languages `proto` and `openapi`, with `EXTRACTOR_VERSIONS` `"1"` each. Both are read by the stdlib worker and are
  never `coarse`;
- a `Route` record, `(kind, method, path, name, line, signature, doc)`, and a `routes` field on `Facts` (at most `MAX_ROUTES`,
  5,000). `check_facts` accepts a cached record with no `routes` key as `()`. For a new reply, `routes` is required, as
  every other field is. Each route is checked:
  - `kind` is `http` or `rpc`;
  - for `http`, `method` is one of `GET PUT POST DELETE PATCH HEAD OPTIONS TRACE` and `path` passes the template
    grammar below;
  - for `rpc`, `method` is an identifier and `path` is `<package>.<Service>/<Method>` of identifiers;
  - `name` (an operationId) is an identifier or empty, `line` lies in the file, `signature` is cleaned free text of
    at most `SIGNATURE_MAX` characters, and `doc` is cleaned free text of at most `DOC_MAX` characters;
- the node kind `route`.

**The template grammar.** A route's path is written as its key holds it. It starts with `/`, has at most 32
segments and at most 200 characters, and drops a trailing `/` (except for `/` itself). Each parameter (`{id}`,
`{name}` inside a segment) is written `:`, so `/users/{id}/orders` is `/users/:/orders` and `/files/{name}.json` is
`/files/:.json`. Every other character is one of `[A-Za-z0-9._@+-]`. A template that cannot be written this way is
dropped, and the file gets a counted note (`routes_skipped: <n>`). With `:` as the parameter mark, every key passes
K2's `SAFE_ID` as it is, so K3c's rows need no new character set.

**Keys** (what `graph_resolve.provided` and `wanted` add; the `provides` and `wants` tables are unchanged):

| Source | Provides | Wants |
|---|---|---|
| an OpenAPI operation | `http:<METHOD>:<template>` | nothing |
| a `.proto` file with a `package` | `proto:<package>`, and `grpc:<package>.<Service>/<Method>` for each RPC | |
| every `.proto` file | `protofile:<s>` for each suffix `s` of its path (`a/b/c.proto` gives `c.proto`, `b/c.proto`, `a/b/c.proto`) | `protofile:<import path>` for each `import`, and `proto:<p>` for each candidate package `p` of each qualified type it names (section 3) |

`http:` and `grpc:` keys link nothing in K3b. They are stored so that K3c can read them with no re-parse.

**Nodes.** A document's `route` nodes:
- `kind` `route`, id `<repo>:route:<path>#<key>`, name the key, the route's line and the document's commit, trust `code`;
- signature `<METHOD> <template as written>` (`GET /users/{id}`), or for an RPC
  `<Method>(<Request>) returns (<Response>)` with `stream` where the document says it;
- text: the operation's `summary` (its first line, at most 200 characters), as a symbol's docstring line is kept.

Each node gets a `contains` edge from its file. A proto file's `message`, `enum` and `service` declarations are
`symbol` nodes of kind `class` (nested messages too, named `Outer.Inner`). An RPC is a `route` node, not a symbol.

### 2. Reading OpenAPI

`graph_openapi.py` (worker side, stdlib) reads one document. `graph_yaml.py` (pure, stdlib) is a reader for the block
style of YAML only, and reads no more of the document than OpenAPI's path list needs.

- **Which document.** The root must hold `openapi: 3.<n>…` or `swagger: "2.0"`. Otherwise the facts are empty with the
  note `not_openapi`, and the file keeps its file node. A JSON document is read with `json.loads`. A `RecursionError`,
  a `ValueError` or a root that is not an object is the note `malformed`.
- **What is read.**
  - The root's `paths`: each key that starts with `/` is a template, and each of the eight method keys under it is an
    operation, with its `operationId` and `summary`.
  - The prefix: OpenAPI 3's `servers[].url` (the path part of each URL; a relative URL is its own path; a
    `{variable}` becomes `:`), or Swagger 2's `basePath`. When every server gives the same prefix, the prefix is
    joined to each template. Otherwise no prefix is joined, and K3c's suffix join does not need one.

  Nothing else is read: no `components`, no `parameters`, no `x-` keys, no `webhooks`.
- **The YAML subset.** `graph_yaml` walks the lines once and keeps a stack of indents, never a tree of the document.
  It knows block mappings, block sequences, plain, single-quoted and double-quoted scalars, comments, and a leading
  `---`. The first document of a stream is the only one read.
  - On the path it reads (the root keys, `paths`, a template, a method, `operationId`, `summary`, `servers`, `url`,
    `basePath`), it refuses each of these with a note, and skips the part they start: an anchor (`&`), an alias (`*`),
    a tag (`!`), a flow collection (`{…}`, `[…]`), a complex key (`? `) and a block scalar (`|`, `>`). A `summary`
    written as a block scalar keeps its first line.
  - Off that path it reads nothing, so an alias or a flow collection under `components` costs nothing and has no
    effect.
  - A tab in an indent, or a line indented less than the stack's base but more than the parent's, is the note
    `malformed` for the whole file.

  No alias is ever followed, so no input can grow the reader's work past one pass over its lines (the file is already
  capped by `graph.max_file_kb`).
- **Lines.** A YAML operation's line is its method key's line. In JSON it is the line of the first `"<template>"` key
  after `"paths"`, found by a bounded text scan, or 1.
- **Caps.** At most `MAX_ROUTES` operations (past the cap, the note `routes_cut: <n>`) and at most 4 distinct server
  prefixes are looked at.
- **A `$ref` path item** (`/users: {$ref: …}`) is the counted note `refs_skipped: <n>`. Nothing is followed.

### 3. Reading proto

`graph_proto.py` (worker side, stdlib) is a tokenizer and a one-pass reader for `proto2`, `proto3` and editions files.

- **Tokens.** Identifiers, numbers, string literals (with escapes; an unterminated one is `malformed`), `//` and
  `/* */` comments (an unterminated one is `malformed`) and punctuation. At most 2,000,000 tokens per file, and at
  most 64 open braces. Past either cap the file is `malformed`.
- **What is read.**
  - `package`;
  - each `import`, `import public` and `import weak` (an `Import` whose `module` is the path, checked by
    `graph_model.specifier`);
  - `message`, `enum` and `service` declarations, with their nesting;
  - each `rpc Name (stream? Type) returns (stream? Type)`;
  - the type of each field, map value, `extend` target and RPC argument, as a `Ref` when it is written with a dot.

  `option` statements and their values are skipped. `go_package` and `java_package` are not read, because generated
  code already links through K3a's package rows.
- **Candidate packages of a qualified type.** A type written with a leading dot (`.acme.greet.v1.HelloRequest`) names
  its package exactly: every prefix of its name but the last segment, of 2 segments or more, is a candidate (there
  are several only when nested types hide where the package ends). A type written without a leading dot
  (`greet.v1.HelloRequest`) is looked up the way protoc looks it up: each scope from the file's own package outward
  (`acme.app.v1`, `acme.app`, `acme`, the root) is joined in front of each such prefix. The candidates are at most 16
  per type, and each has 2 segments or more. Each is a want. The linker keeps only the ones a sibling offers.
- **In the repository.**
  - An import gets an `imports` edge to the file that provides `protofile:<import path>`. Several providers are
    narrowed by K1's longest-shared-directory rule, and a tie gives no edge.
  - A qualified type gets no `references` edge in K3b, because the import already gives its file. "Used here" in
    `graph impact` lists the proto files that import a changed one, through K3a's existing `imports` edge.

### 4. The proto link

K3a's offer and ask gain proto keys. `graph_store.offer` reads each `proto:` and `protofile:` key a file provides,
and `ask` reads each such key a file wants that no file of the same repository provides (K3a's rule). `link_digest`
covers them. `graph_link.link` gains a fourth step, after K3a's three:

4. **Proto rows** (grain `proto`). For each want of C that is a `protofile:<import path>` key with 2 segments or more,
   or a `proto:<package>` key, and that P provides:
   - one row per file of P that provides it, with consumer C's file and the line of the import or the first type
     that names it, and provider P's file. At most 20 provider files a key; past that, the pair's note counts the
     rest;
   - a `proto:` row is dropped when a `protofile:` row already joins the same consumer file to the same provider
     file, so a consumer that imports a file and uses its types gets one row, not two;
   - a one-segment import (`import "greet.proto";`) never links across repositories.

   Rows are `exact`. The proto reader has no coarse form.

The `proto` grain needs no package dependency (amendment 3). Its gate is the qualification: an import path of 2
segments or more, or a package name of 2 segments or more, matched whole. The share gates, the caps, the relink and
the pinning are K3a's, unchanged.

The other K3a code takes the new grain with one rule each:
- `graph_links.GRAINS` gains `proto`;
- `graph_store.link_key_fits` checks a `proto` row's key: `protofile:` and a `specifier` path ending `.proto`, or
  `proto:` and a dotted identifier, each of 2 segments or more;
- `graph_link.matching` treats a `proto` row as a module row: a changed path matches it when it is the row's
  provider path;
- `graph_impact.row_text` writes `app/proto/app.proto:3 imports toylib/greet/v1/greet.proto (proto, exact), from
  proto/toylib/greet/v1/greet.proto`, or `app/proto/app.proto:12 uses toylib.greet.v1 (proto, exact), from
  proto/toylib/greet/v1/greet.proto`.

The prompt group, the PR section, its ready command and `impact_listed` take those rows with no other change.

### 5. What the views show

- **`graph query`** finds a route by the words of its key, its signature and its summary (`graph query users`,
  `graph query SayHello`).
- **`graph show <path>`** of a document lists its routes. `graph show` of a route node prints its key, signature,
  line and summary. The summary is text a repository author wrote, so it is printed as a doc section's text is (K1),
  never across repositories.
- **`graph status`** counts `route` nodes, and lists `proto` and `openapi` among the languages, both `exact`.
- **The context pack** (K2) gains a route line, between symbols and files in `KIND_ORDER`:
  `- api/openapi.yaml:14 route GET /users/{} — defined here`. The text is rebuilt from the checked key (its method
  from the fixed set, and each `:` parameter shown as `{}`), never from the stored signature, so only the key's
  characters reach the prompt. A route reaches the pack only as a neighbour of a seed, as a symbol does.
- **Across repositories** only proto rows cross, as rows (section 4). No route node, signature or summary of a
  sibling is read for a row: K3a's Assumption 4 holds as written.

## K3c, sketched (its own spec)

K3c adds routes declared in code: ASP.NET `[Route]`, `[HttpGet]` and the rest, with the `[controller]` token; Spring
`@RequestMapping` and `@GetMapping` and the rest; FastAPI and Flask decorators; NestJS `@Controller` and `@Get`. A
class-level prefix is joined within the file, and an imperative prefix (`include_router`, `url_prefix`,
`setGlobalPrefix`) is not seen. These routes give the same `http:` keys as section 1. K3c also adds the consumer side:
- client calls whose first argument is a literal path or a template literal (`fetch`, `axios`, `requests`, `httpx`,
  `HttpClient`, `RestTemplate` and `WebClient`, `http.Get`), each a `heuristic` want;
- a join by segment suffix against a provider's route key of 2 segments or more;
- a link only to a provider the consumer names as a service dependency in a new user key (`workspace.calls`), which
  keeps K3a's rule that nothing links without a declared dependency.

It bumps the extractor versions of `python`, `csharp`, `java`, `typescript`, `tsx` and `javascript`, which re-extracts
those languages once.

## Security

K3b adds two parsers of hostile bytes. It adds no new channel between repositories: a proto row is a K3a row, with
K3a's two gates, the fail-closed share and the checked values. The rules, each tested:

- **Both readers run in the worker, stdlib only**, under its time and memory limits, and their replies go through
  `check_facts`. Nothing is imported, evaluated or followed: no YAML alias, tag or merge key, no `$ref`, no URL, no
  proto `import` read as a file. The worker is handed bytes, never a path.
- **Linear work.** The YAML reader makes one pass over the lines with an indent stack. The proto reader makes one pass
  over at most 2,000,000 tokens, with at most 64 open braces. A JSON document's depth is bounded by `RecursionError`,
  which is caught. Every output list is capped. A file over a cap is a note, never a hung or dead worker. The
  parent's limits remain the backstop.
- **Names are checked, text is cleaned.** A route's method and template pass fixed grammars, and a proto name passes
  `ident` or `specifier`. A value that fails drops its record with a counted note. A summary is free text: cleaned of
  control characters, cut to 200 characters, and never read across repositories.
- **The prompt sees only key characters.** The pack's route line is rebuilt from the checked key, and a proto row
  passes K3a's `safe_row` and `link_key_fits`, which gain the `proto` grammar.
- **Secrets stay out.** A contract document is selected by its name, after K1's secret, `.gitignore`, vendored and
  `graph.exclude` checks. Server URLs are reduced to their path part, so no host and no credential is stored.
- **Touched security paths:** none on the overlay's list (`overlays.security.when_paths`). The plan still uses
  `security-and-hardening`, as K1's did, because the slice adds parsers of untrusted bytes.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_yaml.py agentflow/tests/test_graph_openapi.py agentflow/tests/test_graph_proto.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_model.py agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_link.py agentflow/tests/test_graph_impact.py agentflow/tests/test_context_pack.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_pin.py agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # before the PR
uvx ruff@0.17.4 check .
bin/agentflow validate
agentflow graph build --all && agentflow graph impact --path proto/toylib/greet/v1/greet.proto   # by hand, with workspace.graph on
```

## Project structure

```
agentflow/graph_yaml.py        the block-style YAML subset reader: one pass, an indent stack, no alias (pure, new)
agentflow/graph_openapi.py     OpenAPI 3 and Swagger 2 documents into routes (worker side, new)
agentflow/graph_proto.py       the proto tokenizer and reader into defs, imports, refs and routes (worker side, new)
agentflow/graph_model.py       Route, Facts.routes, the route kind, proto and openapi, the template grammar, check_facts
agentflow/graph_select.py      the proto and OpenAPI names
agentflow/graph_worker.py      the two extractors registered
agentflow/graph_resolve.py     the route nodes, the proto and http keys, proto import edges, candidate packages
agentflow/graph_store.py       proto keys in the offer, the ask, the digest and link_key_fits
agentflow/graph_link.py        the proto rows
agentflow/graph_links.py       the proto grain
agentflow/graph_impact.py      the proto row text
agentflow/context_pack.py      the route line
agentflow/graph_report.py      routes in show and status
agentflow/tests/fixtures/workspace/   lib gains a proto package and an OpenAPI document; app a proto that imports
                               lib's; stray a copy of lib's proto (no row)
agentflow/tests/test_graph_yaml.py, test_graph_openapi.py, test_graph_proto.py   (new)
docs/agentflow-playbook.md §17, §18; ARCHITECTURES.md; CLAUDE.md; CHANGELOG.md; the proposal's rollout row and "As built" list
```

The fixture additions extend K3a's tests' expected rows and leave their existing rows as they are. The fixture packs and
the golden `explain` files do not change.

## Code style

The repository's own: stdlib plus `pyyaml` in the engine, stdlib only in the worker, type hints, a one-line imperative
docstring that states the rule, and a pure rule module beside the code that acts on it.

```python
def candidates(type_name: str, package: str, cap: int = 16) -> tuple[str, ...]:
    """The proto packages a qualified type may belong to, as protoc looks it up: a leading dot names it from the root,
    else each scope from `package` outward is tried in front of it. Only names of 2 segments or more, at most `cap`.
    Pure: the same name and package give the same candidates."""
```

## Testing strategy

No test calls a model or GitHub. The reader tests are strings in, facts out. The workspace tests copy
`fixtures/workspace/` into temp git repositories, as K3a's do.

- **YAML subset**: a table of documents with the values the reader gives:
  - block mappings and sequences, the three scalar styles, comments and `---`;
  - an anchor, an alias, a tag, a flow collection and a block scalar on the read path, each a note with its part
    skipped;
  - the same constructs off the path, which change nothing;
  - a tab indent, which is `malformed`;
  - a 100,000-line document, read in one pass with no node past the cap;
  - a "billion laughs" alias document, which yields no route and finishes in linear time.
- **OpenAPI**:
  - 3.0, 3.1 and Swagger 2.0 documents in YAML and JSON give one route per path and method, with operationId,
    summary and line;
  - one shared server prefix is joined, and differing prefixes are not;
  - `{id}` is written `:`, a template outside the grammar is skipped and counted, and a `$ref` path item is counted;
  - a file named `openapi.yaml` that is not OpenAPI is `not_openapi`;
  - deep JSON nesting is `malformed`, and the worker survives it.
- **Proto**:
  - proto2, proto3 and an editions file give package, imports (`public`, `weak`), nested messages, enums,
    services and RPCs with `stream`;
  - comments and strings that hold braces or keywords change nothing;
  - an unterminated comment or string, too many tokens and too deep a nesting are each `malformed`;
  - candidate packages follow protoc's scope order, with the leading-dot form, the cap and the 2-segment floor.
- **Model**: `check_facts` refuses a route of an unknown kind or method, a bad template, or a line outside the file. It
  reads cached facts with no `routes` key as `()`. `routes` is required in a fresh reply.
- **Build**:
  - the first build after upgrading parses only the `.proto` and OpenAPI files, and hands the worker no other blob;
  - a second build parses nothing;
  - a delta that changes one `.proto` re-resolves its importers only;
  - a vendored `.proto` and a `.gitignore`d `openapi.yaml` are never handed to the worker.
- **Linker**:
  - an import of 2 or more segments gives a row, and a one-segment import does not;
  - a qualified type gives a `proto:` row, and that row is dropped beside a `protofile:` row of the same pair of
    files;
  - a package that P's 25 files declare gives 20 rows and a note;
  - a key C provides itself (the copied proto in `stray`) gives no row;
  - the `http:` and `grpc:` keys give no row;
  - `link_key_fits` refuses a planted `proto` row whose key is not of the grammar.
- **Views**:
  - the route line in the pack is rebuilt from the key, and a planted signature with a sentence in it never reaches
    the prompt;
  - `graph show` and `graph query` find a route;
  - the proto row text appears in `graph impact`, in the plan and review group, and in the PR section with its ready
    command.
- **Unchanged**: with no contract file in a repository, K3a's prompts and PR bodies that the suite pins are
  byte-identical. The golden `explain` files do not change, and `test_portability.py` passes.

## Boundaries

- **Always:** the proposal's, K2's and K3a's Boundaries. Read contract documents in the worker with the stdlib. Store
  every route's key when its file is read. Rebuild prompt text from checked keys. Cap every list, and make every
  over-cap file a note. Bump the version and the changelog in the PR.
- **Ask first:**
  - following a `$ref` or an `import` to read another file;
  - selecting contract documents by content or by a new config key, rather than by name;
  - adding a YAML package to the worker;
  - linking an HTTP route across repositories before K3c's gate exists;
  - letting a route's summary or signature cross repositories.
- **Never:**
  - evaluate, import or fetch anything a document names (a `$ref` URL, a server URL, an `import`);
  - expand a YAML alias;
  - parse a contract document in the engine process;
  - store a server's host or credentials;
  - change an existing extractor's version in K3b;
  - change the golden `explain` files.

## Success criteria

1. **Proto consumers are named.** In the fixture workspace, a run in `lib` that changes
   `proto/toylib/greet/v1/greet.proto` lists `app`'s importing `.proto` file and line in four places: its `plan`
   prompt's pack, its review prompts' pack, its PR body and `graph impact`. `stray`, which holds a copy of the same
   proto, gets no row. With `workspace.graph` off, or `graph.share: none` on either side, none of the four lists
   anything.
2. **Contracts are indexed.** `lib`'s OpenAPI documents (one YAML, one JSON) give one `route` node per path and method,
   with the shared server prefix and its line. `graph query` finds each by a word of its path and by its operationId,
   and `graph show` prints its signature and summary.
3. **Hostile documents cost a note.** An alias bomb, a 100,000-line YAML, a flow-style `paths`, a 10,000-deep JSON, a
   proto with an unterminated comment and a proto with 100,000 nested braces each give a note, and the build finishes.
4. **The upgrade parses contracts only.** The first build after upgrading this repository parses exactly its contract
   files (the `graph_built` counts show them), and a second build parses nothing.
5. **No HTTP row crosses.** No row of grain other than `package`, `module` and `proto` is in any `links.sqlite`.
6. **Off means unchanged.** The full suite passes, the golden `explain` files are byte-identical, and `ruff`,
   `validate` (0 warnings), `test_portability.py` and `test_packaging.py` pass.

## Amendments (to the proposal and to K3a; recorded in the proposal's "As built in K3b" list when built)

1. **The proposal's K3b row is split** (decision 4). K3b reads contract documents and links proto. K3c reads routes
   from attributes and decorators and links HTTP. The proposal's rollout table gains the K3c row.
2. **OpenAPI YAML is read by a stdlib subset reader in the worker** (decision 2). The proposal names no reader, and the
   worker never imports `yaml`.
3. **Proto rows link without a package dependency** (decision 3), as an exception to K3a's decision 2. Their gate is a
   whole match on an import path or a package name of 2 segments or more (Assumption 4).
4. **An HTTP route is a consumer's want only from K3c on** (decision 1). The proposal's "a client call to a literal
   path" is K3c's, gated by a declared service dependency.
5. **A parameter in a route key is written `:`**, so that every key passes K2's `SAFE_ID`.
6. **Proto `option` statements, `google.api.http`, `buf` dependencies, AsyncAPI and GraphQL are out** (Objective,
   "Not in K3b").

## Decisions (asked 2026-11-29, in the spec session)

1. **The consumer of an HTTP route is a literal client call, gated** by a declared service dependency (a user key,
   such as `workspace.calls`), joined by template suffix and marked `heuristic`. It is built in K3c.
2. **OpenAPI YAML is read by a stdlib subset reader** in the worker. JSON uses `json`. No package is added.
3. **A proto consumer is a `.proto` file that imports a provider's proto path or names a qualified type of its
   package.** Generated code links through K3a's package rows. A copied proto gives no row.
4. **K3b and K3c are separate slices**, each about K1b's size, and K3b is useful on its own to proto workspaces.

Settled in the grilling (2026-11-29), each as recommended:

5. **No list of unlinked contracts.** `graph impact` and the PR section do not list the contracts a change touches
   when no consumer links them. A route already reaches the plan through the pack. K3c takes the question up.
6. **Documents are selected by name** (Assumption 2), with no content check and no config key.
7. **Swagger 2.0 is read** beside OpenAPI 3.x.
8. **A server prefix is joined only when every server gives the same one.**
9. **`:` marks a parameter in a route key** (amendment 5). The context pack shows it as `{}`.
10. **`http:` and `grpc:` keys are stored now** for K3c (section 1).
11. **A `proto:<package>` want gives one row per providing file**, at most 20 (section 4).
12. **A proto link needs an import path or a package name of 2 segments or more** (section 4).
13. **A type written without a leading dot is looked up along protoc's scope chain**, at most 16 candidates (section 3).
14. **Proto gets `imports` edges only in the repository**, no `references` edges (section 3).
15. **A route keeps its summary as its text, and the context pack gets a route line** rebuilt from the checked key
    (sections 1 and 5).
16. **The numbers are starting values**, like the proposal's decision 18: 5,000 routes a file, 20 provider files a
    key, 16 candidate packages a type, 64 open braces and 2,000,000 tokens a proto file, 4 server prefixes.

No new config key, event or signal.

## Open Questions

None open.

## As built in K3b (2026-11-30)

Where slice K3b, as built (release 3.24), differs from or adds to the text above. Items 1 to 6 are the amendments
above, as built; the rest are details that planning and implementation settled. The proposal's "As built in K3b" list
carries the same items.

1. **K3b is split from K3c** (amendment 1): K3b reads contract documents and links proto; K3c reads routes from attributes and decorators and links HTTP. The proposal's rollout table has the K3c row.
2. **OpenAPI YAML is read by a stdlib subset reader in the worker** (amendment 2): `graph_yaml.py`, one pass over the lines with an indent stack. The worker never imports `yaml`, and no package joined its header or lock.
3. **Proto rows link without a package dependency** (amendment 3), as an exception to K3a's decision 2. Their gate is a whole match on an import path or a package name of 2 segments or more, applied where the offer and the ask read their keys (`graph_store._proto_key`), so a one-segment key never enters an offer, an ask, a row or the digest.
4. **An HTTP route is a consumer's want only from K3c on** (amendment 4): `http:` and `grpc:` keys are stored and link nothing.
5. **A parameter in a route key is written `:`** (amendment 5), and the context pack shows it as `{}`.
6. **Proto `option` statements, `google.api.http`, `buf` dependencies, AsyncAPI and GraphQL are out** (amendment 6).
7. **A route node's signature carries its operationId, and a route is searched by its signature's words.** An operation's node signature is `<operationId>: <METHOD> <template as written>` (`getUser: GET /v1/users/{id}`), or the plain form when it has no operationId; the `Route` record's own signature is section 1's. The search index adds a route node's signature words to its name's, so `graph query` finds an operation by its operationId and by its template as written (success criterion 2). Section 1 had given the node no place for the operationId.
8. **A value over several YAML lines is `folded`.** A block scalar (`|`, `>`) on a read path counts `yaml_block: <n>`, and it or a plain or quoted scalar that runs onto later lines keeps its first line with a `folded` mark. The OpenAPI reader keeps such a value only for `summary`, and treats a folded `operationId`, `url`, `openapi`, `swagger` or `basePath` as absent.
9. **The YAML reader stops descending past 64 levels** (`MAX_DEPTH`), which keeps the pass linear on lines of nested `- - -`. A key's scalar may start on the next, deeper line.
10. **A YAML path item written as a flow mapping is `yaml_flow`.** `/x: {$ref: …}` counts under `yaml_flow`, since the reader never reads a flow body; the block form (`/x:` then `$ref: …`) and a JSON path item holding `"$ref"` count under `refs_skipped`.
11. **A proto file with no `package` keeps its RPC routes** (`Service/Method`, a node named `grpc:Service/Method`), its `protofile:` keys and its import edges, but provides no `proto:` and no `grpc:` key.
12. **The proto reader counts what it drops and refuses what it cannot read.** An import whose path has a `.`, `..` or empty segment is `imports_skipped: <n>`, beside `defs_skipped`, `refs_skipped` and `routes_skipped`. A `package`, `import` or `rpc` statement that is cut short, a second `package`, or bytes that are not UTF-8 make the file `malformed`.
13. **A JSON template's line is found by a bounded forward search.** After 16 templates it cannot find (escaped `\/` keys, say), every later one is line 1.
14. **A copied proto in a sibling is a provider too.** `stray`'s copy of `lib`'s `greet.proto` provides the same keys, so `app`'s import gives a row with `stray` as its provider as well as one with `lib`. Only a repository's own keys leave its ask, so `stray` as a consumer gets no row (success criterion 1).
15. **`graph status --json` always carries `"routes"`** (0 when there is none), and the text line shows `routes <n>` only above 0, so a repository with no contract prints what it printed before.
16. **A sequence at its key's own column is read as that key's block.** PyYAML and go-yaml write `tags:` then `- users` at one column. Under a key the reader reads, it is the key's sequence; under a key it skips with no inline value, the `- ` entries at that key's column are skipped with it, up to the first line at or left of that column that isn't one. An unwanted key with an inline value, or a skipped sequence entry, still skips only deeper lines.
17. **A proto type name's candidates stop at the cap.** `proto_candidates` returns as soon as it has `PROTO_CANDIDATES_MAX` (16) names, with the same names in the same order as the full scope chain cut to 16; `wanted` asks once a distinct type name; the ask reads a proto file's `{package: lowest line}` map once (`graph_link.proto_lines`) for all of its `proto:` wants; and a build checks its deadline before each changed path's keys are set, as it does before each path is resolved.
18. **A server URL that may hide credentials joins no prefix.** One with an empty host (`https:///token@host/v1`), a port that isn't a number in range, or an `@` left in its path part (`https://u:p/w@host/v1`) gives no prefix, so no route of that document has one.
19. **A lone surrogate is a space.** `graph_model.text` replaces U+D800 to U+DFFF as it does a control character, so a JSON `"\ud800"` in a summary or a Python docstring is stored as a space and never stops a build. No extractor's version moved: only inputs that held a surrogate read differently.
20. **The proto row join builds only the rows it keeps.** Past `ROWS_PER_PAIR` it counts the rest per want for the pair's note and never makes them, so a pair of a million proto rows holds about `cap` rows in memory. Below the cap the rows and the note are what they were; rows equal in the whole sort key (two wants that differ only in `coarse`, which a store's ask never gives) keep an order that was the set's before and is the input's now.
21. **The proto reader's lists stop at their caps as they grow**, `rpc` too (`routes_skipped: <n>`), and `check_facts` refuses a proto import with an empty, `.` or `..` segment, the extractor's own rule.

## Next step

`writing-plans` for `docs/plans/<date>-knowledge-graph-k3b.md`, with `security-and-hardening`. The slice touches no
path on the security overlay's list, but it adds two parsers of untrusted bytes to the worker.
