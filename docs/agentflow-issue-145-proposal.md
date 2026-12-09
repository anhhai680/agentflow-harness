# Spec: knowledge graph, amending K3c — C# and TypeScript calls whose path is a constant, and same-repository HTTP client wrappers

Status: proposed

**Depends on:** none (K3c, K9a-cs, K9a-node and K9d-flow have shipped. The `calls_unresolved` count and the
`NO_CALLS_MATCHED` banner shipped in 3.56.)

This spec is GitHub issue #145, which carries on #143. It amends the approved K3c spec
(`docs/specs/agentflow-knowledge-graph-k3c.md`), and does not repeat it. K3c's sections 1 to 7, Security, Boundaries
and Decisions 1 to 12 hold as written, except where this spec says otherwise. It lifts these lines of K3c:

- the "Not in K3c" line "a path that is not written in the call: … a constant of another file … A constant declared in
  the same file is not followed either" (k3c.md, Objective);
- section 3's last line, "A call with no path argument, or whose argument is a plain variable, is not a call";
- the Security line "no constant is resolved".

The cancelled bug run that came before this one found that the gap is behaviour K3c intends:
- a client call's path is read only when it is a literal written at the call (`graph_http_csharp._add_call`,
  `graph_http_script._call`);
- `graph_http_csharp.CLIENT_METHODS` knows no wrapper.

So the fix is a spec change, not a bug fix.

**Settled before this spec** (`task.md`, the human's answer q2 = A of the bug run): only wrappers defined **in the same
repository** are read, no config key is added, and this spec records why wrappers from a shared library are left out
("Not in" below).

**The human's answers to the idea questions** (2026-12-09, `questions.md` of run
`20261209-1522-feature-issue-145-graph-index-c-and-typescript-c`) are all as recommended:

- **Q1 = A. Wrapper languages.** C#, and TypeScript/TSX/JavaScript. Python, Java and Go get no wrappers.
- **Q2 = A. Wrapper bodies.** A wrapper forwards its parameter alone, or after leading holes only (a base URL, which
  K3c's rule 1 already drops). Text after the parameter, or the parameter inside another call, is not a wrapper.
- **Q3 = A. Matching a call to a wrapper.** By method name and argument count, on any receiver. The call is kept only
  when its argument at the wrapper's parameter index resolves to a path under K3c's rules. A name that two wrappers
  define with a different verb or index gives no call, and is counted.
- **Q4 = A. One helper call.** A method call whose arguments hold exactly one path constant is read as a leading hole
  (the base URL, dropped) followed by that constant's path. Zero, or several, is counted as unresolved.
- **Q5 = A. Which constant values are stored.** Only values that are path- or URL-shaped where they are defined
  (starting with `/` or `~/`, or holding `scheme://`). Each passes K3c's call-path rules before it is stored, and no
  other string constant is stored.
- **Q6 = A. `static readonly` fields.** A C# or TypeScript `static readonly` field with a literal initializer is read
  as a const is.
- **Q7 = A. What is counted.** Every client or wrapper call whose path argument does not resolve is counted as
  `calls_unresolved`. The forwarding call inside a wrapper is the exception: it becomes the wrapper and is not counted.
- **Q8 = A. Closing #145.** This spec records why the shared-library case stays unread. The PR closes #145, and its
  body says plainly that the shared-library case stays unread.

## Objective

On the workspace in #145 (17 repositories, 21 declared `workspace.calls` pairs), `links.sqlite` holds **0** `http`
rows. The providers are indexed (hundreds of `http:` route keys), but the consumers write their paths in a way K3c does
not read:

- **C#:** `public const string Product_X_ListByIds = "/v1/x/listbyids?{0}";` in a static `ActionUrl` class. A helper
  call builds the URL (`var url = _urls.GetFullLink(ActionUrl.API_Product, ActionUrl.Product_X_ListByIds, args);`),
  and a wrapper passes it to `HttpClient` (`await _apiRequest.CallAPIGetAsync(url);`).
- **TypeScript:** an exported const object holds the URLs, and a base-class method forwards to the HTTP client
  (`this.get(ConfigUrlApi.Urls.X)`). There are about 506 such call sites in one repository, and the index read 4 calls.

The loss is also invisible: an early return counts nothing, so `graph status` cannot show it.

After this change:

- **A constant path is read.** The path argument of a client call may be a constant:
  - a C# `const string` or `static readonly string` field with a literal initializer;
  - a TypeScript or JavaScript module-level `const` string, a member of a module-level `const` object literal, or a
    class's `static readonly` field.

  The constant may sit in another file of the same repository. A path may also come through one local variable, or
  through one helper call that is given the constant.
- **A same-repository wrapper is a client.** A C# method, or a TypeScript/JavaScript function or method, that forwards
  its string parameter to a known client call becomes a client method for its callers in the same repository. A call
  to it records the caller's resolved path, with the inner client call's verb.
- **Every loss is counted.** A client or wrapper call whose path does not resolve is counted as `calls_unresolved`, and
  `graph status` shows the repository's total.
- **Rows follow.** A resolved call is a call like any other, so K3c's in-repository edges and the gated `http` rows
  (and so `graph impact`, `graph flow`, the context pack, the PR body's cross-repository section and the Workspace map)
  pick it up with no change of their own.

Who it is for: the developer whose C# or TypeScript services keep their endpoint paths in constants and call them
through an in-house client class, which is the usual shape of a service-to-service codebase.

Not in this change:

- **Wrappers defined in a shared library** (another repository that the consumer has a `package` link to). This is the
  issue's own BFF, so after this change its calls through the library's `CallAPIGetAsync` still give no `http` row.
  There are two reasons:
  1. *No new config key* (`task.md`). A library's wrapper list would have to cross repositories, and K3a's links
     carry only eight checked values a row. The other way is a user key naming wrapper methods, and that is the new
     key the human ruled out.
  2. *A sibling's code would decide what counts as a call here.* A wrapper read from another repository's store would
     let that repository's bytes turn this repository's method calls into rows that reach a third repository's prompts
     and PR body. That widens K3c's channel, which today has one rule: only the user's own `workspace.calls` line
     opens it.

  What the user can do today:
  - write the call through `HttpClient` directly, or through a wrapper defined in the consumer's own repository (a
    thin same-repository wrapper over the library's client is read);
  - or wait for a later slice, which needs its own spec and a human's decision on a key.

  The PR body says this plainly (Q8).
- Python, Java and Go constants and wrappers. Nothing here falls out for them for free, because each language's
  reader would need its own constant reader.
- The gateway hop (K9d-topology has shipped it), base URLs from runtime configuration (`appsettings.json`, `.env`,
  axios `baseURL`), builder chains, and OpenAPI-generated clients.
- A wrapper of a wrapper (two hops), a local assigned from another local (two steps), and a helper call nested in
  another helper call.
- Any change to the match rule, `ROUTES_PER_CALL`, `CROSS_LITERALS`, the `workspace.calls` gate or the token rule, and
  any new event, signal, config key, prompt text or PR body section.

## Assumptions

1. **Off means unchanged.** With `graph.enabled` off, nothing of this runs. A repository whose calls are all literals
   at the call gets the same calls, edges and rows as before.
2. **Names, not types.** A constant is found by its written name, and a wrapper by its method name and argument count.
   Neither is found through type or namespace resolution. A name that means two things gives nothing, and the miss is
   counted. Every call stays `heuristic` (K3c Decision 8), so a wrong name match is a lead, never a rule input.
3. **The worker still reads one file at a time.** The worker reads each file's constants, wrappers and candidate call
   sites. `graph_resolve.py` joins them across the repository's files under a lookup cap. Nothing is evaluated.
4. **The first build after upgrading parses every C#, TypeScript, TSX and JavaScript file again.** Their extractor
   versions move (`csharp` 5 → 6, `typescript`, `tsx` and `javascript` 6 → 7), so the playbook says to run
   `agentflow graph build --all` once after upgrading, as K3c's Assumption 5 does.
5. **Coarse facts hold no constant, wrapper or call site** (K3c Assumption 6).

## Design

### 1. Constants (in the worker)

A **constant** is a name bound once to a literal:

| Language | Read | Its name (the key's suffix) |
|---|---|---|
| C# | a `const string` field, or a `static readonly string` field, with a literal initializer | `<Type>.<Field>`, where `<Type>` is the innermost declaring type |
| TypeScript, TSX, JavaScript | a module-level `const X = <literal>` | `X` |
| | a member of a module-level `const X = { … }` object literal (an `as const` too), at most 4 levels deep | `X.<member>[.<member>…]` |
| | a class's `static readonly X = <literal>` | `<Class>.X` |

- **A literal** here is a string literal (verbatim and raw in C#), a TypeScript template literal with no substitution,
  or a `+` concatenation of these (at most `OPERANDS_MAX` operands).
- **Shape (Q5).** A value is kept only when, as written, it starts with `/` or `~/` (shape `path`; `~` is dropped) or
  holds `scheme://` (shape `url`). It must then pass K3c's call-path rules (`graph_http.call_template` of the value as
  one literal):
  - the scheme, authority, query and fragment are dropped;
  - a `{0}` or `{name}` placeholder is `:`;
  - the token rule applies;
  - the result passes K3b's grammar with a literal segment.

  Any other constant (`"Product"`, `"application/json"`, a key) is never stored, under any name.
- **Same name twice in one file** gives no constant for that name, and nothing is stored for it.
- **Caps.** At most `MAX_CONSTS` (2,000) constants a file, with the rest counted as `consts_cut: <n>`. At most
  `CONST_MEMBERS` (2,000) object members are read a file.

A file that defines constants **provides** `const:<family>:<name>`, where `<family>` is `csharp` or `js` (TypeScript,
TSX and JavaScript share one family). The worker never stores the value of a constant it does not keep.

### 2. Path arguments (in the worker)

K3c's path expressions (section 3) are widened. A **path argument** is now one of:

1. a K3c path expression. Each operand of a concatenation or interpolation that is a **reference** (below) is kept as
   a reference, where it was a hole before. A reference operand that does not resolve **is a hole again** in section 5,
   as K3c read it (Decision 11), so no call K3c makes today is lost;
2. a **reference**: a name or member chain of at most 4 identifiers:
   - C#: `X` or `A.B.X`;
   - TypeScript: `X`, `A.B.X`, or `this.X` or `<Class>.X` for a `static readonly` field.

   Its lookup name is:
   - C#: its last two identifiers (`Ns.ActionUrl.X` is `ActionUrl.X`). A bare `X` is qualified with the enclosing
     type's name when the same file defines `X` in that type, and is otherwise unresolved.
   - TypeScript: its whole chain. The first identifier is un-aliased through the file's named imports, and `this.X`
     inside a class is `<Class>.X`;
3. **a local**. This is a name bound once in the enclosing method or function body that is not assigned again in that
   body: C# `var url = …;` or `string url = …;`, TypeScript `const url = …;`. It is replaced by its initializer, which
   must itself be form 1, 2 or 4. This is one step: a local bound to another local is unresolved;
4. **a helper call (Q4)**: any method or function call that is not a known client or wrapper, with at most 8
   arguments, each a literal or a reference. Its path is a leading hole followed by its one argument that resolves to a
   `path`-shaped constant. With zero such arguments, or more than one, it is unresolved. A `url`-shaped constant
   argument (a base URL) is ignored in the count.

A path argument that holds a reference, a local or a helper call is **pending**: the worker cannot finish it, because
the constant may sit in another file. A path argument with neither is finished in the worker, as before.

### 3. Wrappers (in the worker, Q1 to Q3)

A **wrapper** is a method or function with a parameter `p` at index `i`, whose body holds a known client call whose
path argument is `p` (or a local bound once to it, as in section 2):

- `p` alone, or after leading holes only (`$"{_base}{p}"`, `this.baseUrl + p`; Q2);
- with no literal text and no other operand after `p`;
- not inside another call.

Known client calls are:
- C#: K3c's `CLIENT_METHODS`, and `new HttpRequestMessage(HttpMethod.<Verb>, p)`;
- TypeScript and JavaScript: `fetch(p, …)`, and `<x>.get(p, …)` and the other verbs, in a file that passes K3c's
  client gate.

The wrapper's **verb** is the inner call's method (for `fetch`, read from its options as K3c reads it).

The worker records `(name, index, min_args, max_args, verb)` for each wrapper:
- `min_args` counts the parameters with no default value, and `max_args` counts all of them;
- a C# `params` or a TypeScript rest parameter makes the method no wrapper;
- a method whose path parameter `p` has a default value (`Get<T>(string url = "/health")`, `get(url = '/health')`) is
  **no wrapper** (Decision 13): the wrapper's `index` is always below `min_args`, so a call never lacks the path
  argument, and the method's own forwarding call is read as any client call is (K3c's rules);
- the name is a C# method's name, or a TypeScript function declaration's, class method's or module-level
  `const f = (…) => …` arrow's.

The forwarding call itself is neither a call nor a count (Q7). A file keeps at most `MAX_WRAPPERS` (256) wrappers, and
counts the rest as `wrappers_cut: <n>`. A file with wrappers **provides** `wrap:<family>:<name>/<n>` for each `n` from
`min_args` to `max_args`.

### 4. Call sites (in the worker)

The worker records a **call site** when:
- a known client call has a pending path argument. It is a call site with that call's verb, and with no wrapper
  lookup;
- or an invocation that is not a known client call has at most 8 arguments, at least one of which is a path argument
  whose literal text (after section 2) is `path`- or `url`-shaped, or is pending. Its name is the invoked method's
  last identifier (any receiver, Q3), and it records each such argument by its index. The finished ones are kept as
  K3c call templates only, after the call-path rules.

**Named and spread arguments (Decision 12).** An invocation with a C# named argument (`GetAsync(requestUri: X)`) or a
TypeScript/JavaScript spread (`get(...args)`) has no position the wrapper's `index` can be compared with, so it records
**no call site**. A known client call among them whose path argument is not a K3c literal is counted
`calls_unresolved` in the worker (`skip_call`); any other such invocation is neither a call nor counted. A site's
`argc` is therefore always a plain count, and `wrap:` has one key form.

The worker records nothing else of an argument. Call sites are capped at `MAX_CALL_SITES` (5,000) a file, with the rest
counted as `call_sites_cut: <n>`. A file with call sites **wants**:
- the `const:` key of each reference it holds;
- `wrap:<family>:<name>/<argc>` for each call site that is not a known client call.

A call to a known client in a TypeScript file whose path is a literal stays K3c's call, as today. Only calls that K3c
did not read are new.

### 5. Resolution (`graph_resolve.py`)

For each file with call sites:

1. **References.** A reference resolves when every file of the repository that provides its `const:` key defines the
   name once, and every stored value is **identical** (Decision 10: copied constant classes are common in
   multi-project repositories, and an identical value leaves no doubt about the path). It does not resolve when there
   is no provider, when the providers' values differ, or when there are more than `MAX_SAME_NAME` providers (only that
   many are read). A resolved reference is the constant's stored template. Its `:` segments are holes when it is
   joined into a concatenation, and its text is literal.

   **An unresolved reference inside a concatenation or interpolation is a hole** (Decision 11), as K3c read it. Only a
   path argument that is a reference, a local or a helper call **as a whole** and does not resolve gives no path, and
   is counted `calls_unresolved` (section 5, item 3).
2. **Wrappers.** A call site that is not a known client call looks up `wrap:<family>:<name>/<argc>`. With no provider
   it is not a call and is not a `calls_unresolved`; if one of its arguments resolves to a path constant it is counted
   `calls_no_client` instead (Decision 14, section 6). When every provider's wrapper agrees on `index`
   and `verb`, it is a call with that verb, whose path is its argument at `index`. When they disagree, it gives no
   call and counts `calls_unresolved` (Q3). A wrapper's verb `ANY` makes a call only where the language's direct calls
   accept `ANY` (TypeScript yes, C# no, as K3c's readers do).
3. **The path.** The argument is turned into parts (literal text, holes) and given to `graph_http.call_template`. A
   template is a **resolved call** `(method, template, line)`. A client or wrapper call whose argument gives no
   template counts `calls_unresolved` (Q7).
4. **Bounds.** A file makes at most `CONST_LOOKUPS` (2,000) distinct `const:` and `wrap:` lookups, each charged to
   its `MAX_LOOKUPS` as well. Past that cap, its remaining call sites are counted `calls_unresolved` and none is
   resolved. Resolved calls are capped with the file's own calls at `MAX_CALLS`.

A resolved call is used wherever a file's calls are used:
- the in-repository `references` edges (K3c section 5);
- `graph show`'s calls;
- `graph_store.calls_of` and the flow's call nodes (K9b, K9d-flow);
- the `ask` (`call:` wants at their lowest line), and so the gated `http` rows (K3c section 6).

Its keys are **derived wants**: `call:<METHOD>:<template>`, and `httpseg:` for its last 8 literal segments. The build
stores them after it resolves the file, beside the `wants` that facts give, as `derived_keys` already does for
provides. So:
- a change to a constant's or a wrapper's file re-resolves its users (they want its `const:` or `wrap:` key);
- a change to a route re-resolves the files whose resolved calls may match it (they want its `httpseg:` key);

both by K1's rule, with no new wave. Each resolved call, and each file's resolve-time `calls_unresolved` count, is
kept in the store (Contracts), never in the cached facts. That is because both depend on other files.

### 6. What the views show

- `graph status` prints `calls_unresolved <n>` when `n` is not 0, and `--json` always carries `"calls_unresolved"`.
  The count is the repository's sum of the worker's `calls_unresolved` notes and the resolve-time counts. `graph
  status --all` shows it for each repository. Its `calls <n>` line counts resolved calls too.
- `graph status` also prints `calls_no_client <n>` when `n` is not 0, and `--json` always carries
  `"calls_no_client"` (Decision 14). It counts the call sites whose argument resolves to a path constant but whose
  method is no known client and no same-repository wrapper: the sign of a **shared-library wrapper** (the issue's BFF
  calling `CallAPIGetAsync`). It is a status counter only, with no prompt text, row or edge, and the playbook names it
  so in its known limits. Decision 5 (shared-library wrappers are not read) is unchanged.
- `graph show <file>` lists a resolved call as it lists any call (`calls GET /v1/x/listbyids (line 25)`, rebuilt from
  the checked key).
- With a `workspace.calls` line, the `NO_CALLS_MATCHED` banner goes away for a pair that now has a row. Its text is
  unchanged.
- No prompt, PR body section, dashboard view or MCP tool changes shape. They show more rows and edges.

## Security

This change reads more of the bytes the worker already parses. It stores one new kind of literal (a constant's path)
and three new kinds of name. The rules, each tested:

- **Nothing is evaluated, imported or followed.** The worker reads literals and names. `graph_resolve.py` joins stored
  names to stored values. No string is executed, no file is opened by a name a repository writes, and no URL is
  fetched. This replaces K3c's "no constant is resolved".
- **Only path-shaped values are stored (Q5)**, and only after the call-path rules: no scheme, host, port, credential,
  query or fragment, the token rule applied, and K3b's grammar passed. A constant whose value is a key, a token, a
  password or a connection string is not path-shaped and is never stored. One that sits in a path segment becomes
  `:`. A call site's finished argument is stored under the same rule.
- **Names are checked.** A constant's name, a reference's lookup name and a wrapper's name each pass an identifier
  grammar (dotted, at most 4 parts, each `[A-Za-z_$][A-Za-z0-9_$]{0,99}`). `check_facts` refuses a whole reply on a
  miss, as it does for routes. A name never reaches a prompt: the prompt sees only the call's checked `call:` key, and
  the provider sees only its own route key (K3c).
- **Same repository only.** No `const:` or `wrap:` key enters an offer, an ask, a row or a links file. A sibling's
  store is never asked for one. The `workspace.calls` gate, `CROSS_LITERALS` and `ROUTES_PER_CALL` are unchanged, so
  an HTTP row still needs the user's own line.
- **Fails closed.** An ambiguous name, a name defined twice, an ambiguous wrapper or a cap reached gives no call and a
  count. Nothing makes a guess.
- **Bounded work.**
  - Constants, wrappers and call sites are capped a file (section 1, 3, 4), with chains of 4 identifiers and 8
    arguments.
  - Lookups are capped a file (`CONST_LOOKUPS`, and `MAX_LOOKUPS`).
  - One local step, one helper, one wrapper hop.
  - The worker's time and memory limits are unchanged.
  - A hostile file (10,000 constants, a 50-deep object literal, a 100,000-argument call, a planted wrapper named `get`
    with every arity) finishes within them, with notes.
- **Touched security paths:** none of `overlays.security.when_paths` is expected to change. Should the plan touch one,
  the plan and the review use `security-and-hardening` and the `security-auditor` agent. The reader of untrusted
  bytes is widened, so the review checks the hostile-input tests whatever the overlay says.

## Commands

```bash
# What this change adds or changes
bin/agentflow graph build --all            # after upgrading: reparses C#, TS, TSX, JS once
bin/agentflow graph status [--json]        # calls_unresolved <n>, calls_no_client <n>
bin/agentflow graph show <file>            # resolved calls listed as calls
bin/agentflow graph diagram repos          # the fixture workspace draws an http edge

# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_http.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax_csharp.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py --import-mode=prepend -q

# Before the PR
uvx ruff@0.17.4 check .
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
```

## Contracts

The names below are what the plan builds. A plan may rename a private helper, but not a record field, a key prefix, a
note name or a JSON key.

```text
# graph_model.py
Const(name: str, value: str, shape: str, line: int)        # shape in CONST_SHAPES = ("path", "url");
                                                           # value a checked key template (route_path_ok, a literal segment)
Wrapper(name: str, index: int, min_args: int, max_args: int, verb: str, line: int)
                                                           # 0 <= min_args <= max_args <= 8, 0 <= index < max_args (check_facts
                                                           # accepts index < max_args; the walkers keep a method whose path
                                                           # parameter has a default out of the wrappers, Decision 13, and a
                                                           # missing Arg gives "unresolved" in the resolver); verb in ROUTE_METHODS
CallSite(name: str, client: str, args: tuple[Arg, ...], line: int)
                                                           # name "" when client != ""; client a verb in ROUTE_METHODS for a
                                                           # known client call with a pending path, else "";
                                                           # no argc field: the <argc> of a wrap: want is len(args); a wrapper
                                                           # call's args are every argument, indexed 0..n-1, n <= 8;
                                                           # an invocation with a named or spread argument has no CallSite
                                                           # (Decision 12), so len(args) is always a plain count
Arg(index: int, parts: tuple[Part, ...])                   # at most 8 a site; at most ARG_PARTS_MAX parts an Arg
Part(kind: str, text: str)                                 # kind in PART_KINDS = ("text", "hole", "ref", "helper");
                                                           # text: literal text (checked as the call-path rules leave it),
                                                           # "" for a hole, a lookup name for a ref (a ref that does not
                                                           # resolve is a hole, Decision 11),
                                                           # lookup names joined by "," for a helper's arguments (1 to 8;
                                                           # a helper's literal arguments are not recorded)
Facts gains consts, wrappers, sites (tuples, default ()); LATE_FIELDS gains all three; to_json writes them as
  lists of objects keyed by the field names above (Arg and Part nested), and a cached row without them reads as ()
MAX_CONSTS = 2000, MAX_WRAPPERS = 256, MAX_CALL_SITES = 5000, CONST_MEMBERS = 2000
ARG_PARTS_MAX = 33                                         # 2 * graph_http.OPERANDS_MAX + 1 (a test pins it; graph_model
                                                           # does not import graph_http)
CONST_FAMILIES = {"csharp": "csharp", "typescript": "js", "tsx": "js", "javascript": "js"}  # language -> key family
EXTRACTOR_VERSIONS: csharp "6"; typescript, tsx, javascript "7"
check_facts checks each field (the name grammar, the shapes, the template, the bounds, and Wrapper.index < max_args)
  and refuses the whole reply on a miss; a fact of a language not in CONST_FAMILIES that holds any of the three fields is a miss

# keys (graph_resolve.provided / wanted; derived_wants new)
provides  const:<family>:<name>            family in ("csharp", "js")
provides  wrap:<family>:<name>/<n>         for n in min_args..max_args
wants     const:<family>:<lookup name>     for each ref and each helper argument of a site
wants     wrap:<family>:<name>/<argc>      for each site with client == ""
derived wants (stored after resolving): call:<METHOD>:<template>, and httpseg: of its last SEGMENT_LOOKUPS (8)
  literal segments, of each resolved call (the keys wanted() gives a fact's call)
no const:, wrap: key is a link key: graph_store.link_key_fits, ask() (its prefixes) and link_digest() (its prefixes)
  already pass over them, unchanged; offer() reads provides only by its own prefixes, so neither reaches it

# graph_resolve.py
resolved_calls(path, facts, index) -> Resolved              # pure over the index; never raises; reads only facts.sites
                                                            # of `path` and the consts/wrappers of the files
                                                            # index.providers() names for its const:/wrap: wants
Resolved(calls: tuple[Call, ...], unresolved: int, no_client: int = 0)
                                                            # calls with how "client", kind "http", sorted by
                                                            # (line, method, path), distinct; unresolved >= 0;
                                                            # no_client >= 0: the sites with no known client and no
                                                            # wrapper provider whose argument resolves to a path
                                                            # constant (Decision 14)
                                                            # Resolved((), 0, 0) for a file with no sites
const resolution: every definition of a const:<family>:<name> key is read (at most MAX_SAME_NAME); the reference
  resolves only when all stored values are identical (Decision 10), else it is unresolved; a ref Part that does not
  resolve is a hole (Decision 11), a whole-argument ref, local or helper that does not resolve counts 1 unresolved
derived_wants(path, facts, index) -> frozenset[str]         # the call: and httpseg: keys of resolved_calls(...).calls
resolve(repo_id, path, facts, index, *, coarse=False, notes=None, calls: Sequence[Call] = ())
                                                            # new keyword: the file's resolved calls, matched to the
                                                            # repository's routes (references edges) exactly as
                                                            # facts.calls are; () gives today's result byte for byte
wrapper lookup: every Wrapper record of every provider of wrap:<family>:<name>/<argc> with
  min_args <= argc <= max_args takes part; more than MAX_SAME_NAME providers gives no call and counts 1
CONST_LOOKUPS = 2000

# graph_store.py (tables created on write-open, no schema bump; a store without them reads as none)
table resolved_calls (path TEXT NOT NULL, method TEXT NOT NULL, template TEXT NOT NULL, line INTEGER NOT NULL)
                                                            # checked on read like a fact's Call (_call_key of
                                                            # call:<method>:<template>, line in 1..LINE_MAX); a row
                                                            # that fails is skipped
table resolve_counts (path TEXT NOT NULL, name TEXT NOT NULL, n INTEGER NOT NULL)
                                                            # name in ("calls_unresolved", "calls_no_client"); a row with
                                                            # n == 0 is not written
set_resolved(conn, path, calls: Sequence[Call], unresolved: int, no_client: int = 0) -> None
                                                            # replaces the path's rows in both tables (graph_store does
                                                            # not import graph_resolve)
resolved_of(conn, path) -> tuple[Call, ...]                 # the checked rows, how "client", kind "http"
drop_file(conn, path) also deletes the path's rows in both tables
calls_of(conn, path, cap) and ask()'s line lookup (_line) take each key's lowest line over
  graph_link.call_lines(facts) and resolved_of(conn, path); graph_link.call_lines stays pure over Facts, unchanged
counts(conn) gains "calls_unresolved" when it is not 0: the sum over files of their notes' `calls_unresolved: <n>`
  parts (untrusted text: at most nine digits, a part spelled any other way counts nothing, as envoy_dropped reads)
  plus resolve_counts' n
counts(conn) gains "calls_no_client" when it is not 0: the sum of resolve_counts' "calls_no_client" rows only (the
  worker writes no such note)
counts(conn)["calls"] counts resolved calls already: their call: keys are wants rows

# graph_report.py
status_json(...) always carries "calls_unresolved": int and "calls_no_client": int (0 when counts has none)
status_lines(...) prints "calls_unresolved <n>" and "calls_no_client <n>" after the calls line when n is not 0

# graph_build.py
_resolve_one(path, index): r = resolved_calls(...); resolve(..., calls=r.calls);
  set_resolved(conn, path, r.calls, r.unresolved, r.no_client); the path's wants become wanted(path, facts) | derived_wants(...)
_derive's set_keys keeps the path's derived wants (it no longer writes wanted() alone)
a file whose facts are None, or of a language not in CONST_FAMILIES, gets set_resolved(conn, path, (), 0)

# graph_http.py
Found.skip_call unchanged; new worker notes, each `<name>: <n>` as Found.notes writes them: consts_cut,
  wrappers_cut, call_sites_cut; a known client call whose path argument is unresolved in the worker (no pending
  part) still counts calls_unresolved through skip_call, and so does a known client call with a named or spread
  argument whose path is not a K3c literal (Decision 12)
```

## Project structure

- `agentflow/graph_model.py`: the records, caps, versions and `check_facts`.
- `agentflow/graph_http_csharp.py`, `agentflow/graph_http_script.py`: constants, wrappers, call sites, and the widened
  path argument. A shared pure helper for path parts may go in `agentflow/graph_http.py`.
- `agentflow/graph_resolve.py`: `resolved_calls`, `derived_wants`, the `const:`/`wrap:` keys, and the use of resolved
  calls in the HTTP edges.
- `agentflow/graph_build.py`: stores the derived wants, `resolved_calls` and `resolve_counts` after resolving a file.
- `agentflow/graph_store.py`, `agentflow/graph_report.py`: the tables, the readers and `graph status`.
- `agentflow/tests/fixtures/graph/issue-145/`: the fixture workspace (Testing strategy).
- `docs/agentflow-playbook.md` §18 "Routes in code and HTTP calls" (the new reading, the "Known limits" line on
  constants replaced, the shared-library limit and what to do) and §17 (the upgrade note), and `CHANGELOG.md`.

## Testing strategy

Pytest, in the existing graph test files, through the worker (`exact_worker.py` where the suite already uses it) and the
fake `gh`. No test calls a real model.

- **Constants (unit, per language):**
  - a C# `const string` and a `static readonly string`, nested types, a verbatim string, and a `+` of literals;
  - a TypeScript `export const` string, a const object 3 levels deep, `as const`, and a class `static readonly`;
  - non-path values never stored (`"Product"`, `"application/json"`, a token-shaped value);
  - `?{0}` dropped and `{0}` as `:`;
  - a name defined twice in a file gives nothing;
  - the caps and their notes.
- **Path arguments:**
  - a reference;
  - `this.X`;
  - an aliased import;
  - a local bound once, and one bound twice (unresolved);
  - a helper with exactly one path constant (`GetFullLink(ActionUrl.API_Product, ActionUrl.Product_X_ListByIds, args)`
    gives `GET /v1/x/listbyids`), with none, and with two;
  - a reference in an interpolation, and an unresolved reference operand (`$"{_baseUrl}/v1/orders"`,
    `this.baseUrl + '/v1/orders'`) that stays a hole, so the call is still made as K3c makes it;
  - a whole-argument reference that does not resolve (counted `calls_unresolved`);
  - a named argument (`GetAsync(requestUri: X)`) and a spread (`get(...args)`): no call site, a known client call
    among them with a non-literal path counted `calls_unresolved`, anything else not counted.
- **Wrappers:**
  - `CallAPIGetAsync(string pURI)` forwarding to `GetAsync(pURI)`, and to `GetAsync($"{_base}{pURI}")`;
  - not a wrapper: text after the parameter, the parameter inside another call, a `params` parameter;
  - a TypeScript base class `get(url)` over `this.http.get(this.baseUrl + url)` in an `@angular/common/http` file;
  - `fetch(url)` with a literal `method`;
  - optional parameters after the path parameter (arity range), and a method whose path parameter has a default
    (`Get<T>(string url = "/health")`, `get(url = '/health')`) that is no wrapper (the walkers leave it out;
    `check_facts` refuses only a `Wrapper` whose `index >= max_args`);
  - two wrappers of one name with different verbs give no call and one count;
  - the forwarding call is never counted.
- **Resolution (build):**
  - cross-file constants in the same repository;
  - a constant defined in two files with the same value (resolves) and with different values (unresolved, counted);
  - a missing provider;
  - a shared-library call (an argument resolving to a path constant, no known client, no wrapper) counted
    `calls_no_client`, in `graph status` text and `--json`, and no row, edge or prompt text;
  - `CONST_LOOKUPS` reached;
  - a changed constant file re-resolves its users;
  - a changed route re-resolves a file whose resolved call matches it, by derived `httpseg:` wants;
  - a resolved call's in-repository `references` edge;
  - `graph show` and `graph status` (`calls_unresolved`, text and `--json`).
- **Fixture workspace** `issue-145/`:
  - `provider` (a C# controller with `GET /v1/x/listbyids`);
  - `consumer` (the issue's C# shape with a same-repository `ApiRequest.CallAPIGetAsync` wrapper);
  - `frontend` (a TypeScript base-class wrapper and an exported const object);
  - `lib` plus `bff` (the shared-library shape).

  With `consumer -> provider` and `frontend -> provider` declared:
  - `graph build --all` gives `http` rows on both pairs;
  - `graph diagram repos` draws the `http` edges;
  - `bff -> provider` gives no row, and keeps its banner.
- **Hostile input:**
  - secret-shaped constant values never stored (a leak test over the store's bytes);
  - 10,000 constants;
  - a 50-deep object literal;
  - a huge argument list;
  - a wrapper named `get` with every arity;
  - a constant whose value is a URL with credentials (`https://u:p@h/v1/x` is stored as `/v1/x`);
  - a cyclic local (`const a = b; const b = a;`);
  - each within the worker's limits.
- **Unchanged:** the K3c call tests pass as written, apart from tests that assert a plain variable gives no count
  (now `calls_unresolved`). The `agentflow/tests/fixtures/explain/*.txt` golden files are byte-identical.

## Boundaries

- **Always:**
  - treat every byte as hostile, and store only path-shaped values after the call-path rules;
  - fail closed on any ambiguity, with a count;
  - keep `const:` and `wrap:` keys inside the repository;
  - run `uvx ruff@0.17.4 check .`;
  - bump the version and add the changelog line.
- **Ask first:**
  - reading wrappers or constants from another repository;
  - any config key;
  - more than one wrapper hop, local step or helper level;
  - adding Python, Java or Go.
- **Never:**
  - store a constant that is not path- or URL-shaped;
  - put a name or a constant's value into a prompt, a PR body or a links file;
  - evaluate or execute repository code;
  - add a third-party import;
  - change the golden files.

## Success criteria

1. **C# constants.** A `const string` path gives a call: directly as a client call's argument, through one local, and
   through one helper call. It also gives one cross-file in the same repository (#143 criterion 2).
2. **TypeScript constants.** An exported const-object member (`ConfigUrlApi.Urls.X`) gives a call, directly and
   through a same-repository base-class wrapper (#143 criterion 3).
3. **Same-repository wrappers.** A wrapper that forwards its string parameter to `GetAsync`/`PostAsync`/… (or to an
   axios/Angular/ky verb or `fetch`) records a call at each caller, with the resolved path and the inner method's verb
   (#145 criterion 2).
4. **Shared library.** A wrapper in another repository gives no call. This spec's "Not in" records why and what the
   user does instead, and the PR body says so (#145 criterion 3). `graph status` shows the loss as
   `calls_no_client <n>`, and the playbook names it as the sign of a shared-library wrapper.
5. **Counted.** A client or wrapper call whose path does not resolve is counted as `calls_unresolved`, and `graph
   status` (text and `--json`) shows the repository's total. A plain-variable argument to `GetAsync` is no longer
   silent (#143 criterion 4, #145 criterion 4).
6. **Rows and the map.** The fixture workspace has `http` rows for the declared pairs, and `graph diagram repos` draws
   the `http` edge (#143 criterion 5, #145 criterion 5).
7. **Hostile input.** The hostile tests pass within the worker's limits, and no non-path constant value is in the
   store (#143 criterion 6).
8. **Unchanged.** The golden files are unchanged. Playbook §18 "Routes in code and HTTP calls" describes the new
   reading and the shared-library limit (#145 criterion 6).

## Out of scope (deferred)

- Wrappers (and their constants) from a shared library with a `package` link. A later spec decides whether a key or a
  checked cross-repository wrapper list carries them (Not in).
- Python, Java and Go constants and wrappers.
- Base URLs from runtime configuration, builder chains, OpenAPI-generated clients.
- Two wrapper hops, two local steps, nested helpers, string-format helpers (`string.Format("/v1/{0}", id)`), and a
  string literal (rather than a constant) as a helper's path argument (Q4 names constants only).
- Type- or namespace-aware lookup of constants and wrappers (Assumption 2).

## Amendments

- **K3c, "Not in K3c":** the line on paths not written in the call keeps "a URL from a config value, a builder chain,
  an OpenAPI-generated client's methods", and drops "a constant of another file" and "A constant declared in the same
  file is not followed either" for C# and TypeScript/JavaScript (this spec).
- **K3c §3:** "A call with no path argument, or whose argument is a plain variable, is not a call" becomes: a plain
  variable is a reference or a local (section 2), and an unresolved one is counted as `calls_unresolved`.
- **K3c Security:** "no constant is resolved" becomes this spec's first Security rule.
- **K3c Decision 9** ("A call's [path] may hold holes") gains: and references, one local and one helper call, resolved
  in the same repository.
- **K3c, the playbook's "Known limits":** the constant line is replaced by the shared-library limit (with
  `calls_no_client` named as its sign in `graph status`) and this spec's bounds.

## Open Questions

None.

**Resolved (2026-12-09, each as recommended)**

- **Q1 — A constant defined in two files.** A constant (`Type.Name`) defined in several files resolves when every
  definition's stored value is identical; differing values give no path and are counted `calls_unresolved`, and
  `MAX_SAME_NAME` still bounds the providers read (Decision 10; section 5 item 1, Contracts).
- **Q2 — Showing the shared-library loss.** A call site whose argument resolves to a path constant, with no known
  client and no same-repository wrapper, is counted `calls_no_client` in `graph status` only (no prompt text, row or
  edge), and the playbook names it as the sign of a shared-library wrapper (Decision 14; section 5 item 2, section 6,
  Contracts).
- **Q3 — A reference that does not resolve inside a concatenation.** An unresolved `ref` part is a hole, as K3c read
  it, so no call K3c makes today is lost; only a path argument that is a reference, a local or a helper call as a
  whole is unresolved and counted (Decision 11; section 2 item 1, section 5 item 1, Contracts `Part`).
- **Q4 — Named and spread arguments.** An invocation with a named or spread argument records no call site; a known
  client call among them with a non-literal path is counted `calls_unresolved` in the worker (`skip_call`), anything
  else is neither a call nor counted (Decision 12; section 4, Contracts).
- **Q5 — A wrapper whose path parameter has a default value.** Such a method is no wrapper (the walkers emit no `Wrapper`
  whose `index >= min_args`; `check_facts` bounds `index < max_args`), and its forwarding call is read as any client
  call is (Decision 13; section 3, Contracts).

## Decisions

These amend K3c's Decisions 1 to 12, which hold as written. They are numbered here from 1.

| # | Decision | Where |
|---|---|---|
| 1 | Constants are C# `const`/`static readonly` strings and TypeScript/JavaScript module-level `const` strings, const-object members (4 levels) and `static readonly` fields, found by written name (C#: the last two identifiers). | §1, §2 |
| 2 | Only `path`- or `url`-shaped constant values are stored, after the call-path rules (Q5). | §1, Security |
| 3 | A path argument may be a reference, one local bound once, or one helper call with exactly one `path` constant (Q4). | §2 |
| 4 | A same-repository wrapper forwards its parameter alone or after leading holes, one hop, keyed by name and argument count on any receiver, with the inner verb (Q1 to Q3). | §3, §5 |
| 5 | Wrappers from a shared library are not read: no config key, and no sibling's code decides what counts as a call here. | Not in |
| 6 | Resolution is in `graph_resolve.py`. A resolved call's `call:` and `httpseg:` keys are derived wants, and resolved calls and their counts live in two store tables created on write-open (no schema bump). | §5, Contracts |
| 7 | Every client or wrapper call whose path does not resolve counts `calls_unresolved`, except a wrapper's own forwarding call (Q7), and `graph status` shows the total (Decision 14 adds `calls_no_client`). | §5, §6 |
| 8 | No config key, event, signal, prompt text or PR body section. Every call stays `heuristic`, and the gate and the match are unchanged. | Objective |
| 9 | The numbers are starting values: 2,000 constants, 2,000 object members, 256 wrappers, 5,000 call sites a file, 2,000 lookups a file, 4 identifiers a chain, 8 arguments a site. | §1 to §5 |
| 10 | A constant defined in several files resolves only when every definition's stored value is identical. Differing values give no path and count `calls_unresolved`. | §5, Contracts |
| 11 | A `ref` part of a concatenation or interpolation that does not resolve is a hole, as K3c read it, so no call K3c makes today is lost. Only a whole-argument reference, local or helper that does not resolve is unresolved and counted. | §2, §5, Contracts |
| 12 | An invocation with a C# named argument or a TypeScript/JavaScript spread records no call site. A known client call among them with a non-literal path counts `calls_unresolved` in the worker; any other is not counted. `wrap:` keeps one key form. | §4, Contracts |
| 13 | A method whose path parameter has a default value is no wrapper (the walkers emit no `Wrapper` whose `index >= min_args`; `check_facts` bounds `index < max_args`); its forwarding call is read as any client call is. | §3, Contracts |
| 14 | A call site whose argument resolves to a path constant, with no known client and no wrapper provider, counts `calls_no_client`, shown in `graph status` text and `--json` only. It adds no prompt text, row or edge, and Decision 5 stands. | §5, §6, Contracts |

## Next step

Approve this spec by changing `Status: proposed` to `Status: approved`, then `writing-plans` (lane: feature). The plan
widens the worker's readers of untrusted bytes, so its review checks the hostile-input tests with
`security-and-hardening`, even though no path on the security overlay's list is expected to change.
