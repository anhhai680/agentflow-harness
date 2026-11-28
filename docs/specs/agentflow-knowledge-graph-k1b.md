# Spec: knowledge graph slice K1b — C#, Java and Go, their manifests, and the coarse fallback

Status: approved (2026-11-28; the three Open Questions accepted as recommended)

Slice K1b of `docs/specs/agentflow-knowledge-graph-proposal.md` (status `approved`). That proposal is the design and
this spec does not repeat it: the model, the worker, the delta build, the `.gitignore` rule, the store and the CLI are
K1's and stay as built. This spec settles what the proposal leaves open for the three languages: which pins, which
definitions, how an import in a namespace language names a file, what each new manifest yields, and what `coarse`
extracts. Where it differs from the proposal's text, the difference is listed under "Amendments to the proposal".

## Objective

After K1 a C#, Java or Go file is a file node with no symbols, and a `.csproj`, `pom.xml`, Gradle file or `go.mod` is
a file node with no dependencies. A TypeScript or JavaScript file on a machine without its grammar is the same. K1b
closes both gaps, so that:

- **Six languages are exact** (success criterion 9 of the proposal): for a C#, Java or Go file, every definition,
  import and export is in the graph as `exact`, and references are `heuristic`, as for Python, TypeScript and
  JavaScript.
- **Their manifests are read**: the package each project declares and the packages it needs, in the `nuget`, `maven`
  and `go` ecosystems, which K3's linker joins across repositories. K3 depends on this slice ("no cross-repository
  result is shown until every language is in").
- **No language is blank**: when a grammar is missing (no network for the one download, no wheel for the platform),
  the five tree-sitter languages index as `coarse` instead of a bare file node, and `graph status` says so.

Who it is for: a developer whose workspace holds .NET, JVM or Go services, which agentflow can run in today but which
the graph cannot see.

Not in K1b: routes and contracts (K3's `contract` extractor, so ASP.NET and Spring attributes are not read here),
linking across repositories (K3), any prompt change (K2), any new config key.

## Assumptions

1. The three grammar packages join the worker's pinned set. The proposal already counts them ("tree-sitter and the
   six grammar packages"), so this is the approved scope and not the "Ask first" case of adding a package.
2. The pins are the newest releases that load under the pinned `tree-sitter` 0.27.0. Checked on 2026-11-28 (macOS
   arm64, Python 3.12): `tree-sitter-c-sharp` 0.24.0, `tree-sitter-java` 0.23.5 and `tree-sitter-go` 0.25.0 each
   parse a sample with no error, and `uv pip compile --only-binary :all:` finds prebuilt Python 3.12 wheels of all
   four packages for Linux x86-64 and arm64, Windows x86-64 and macOS x86-64. CI is the first real run on Linux.
3. "Exact" keeps K1's meaning: what the parser proves in one file (a declaration, an import statement, an export
   modifier). Which file an import names is decided by the resolver from the stored facts of the others; no type
   checker, no build of the project, no overload resolution.
4. Nothing new is configured: no config key, no Settings field, no `validate` check, no playbook §14 line.
5. A repository mixes languages freely, and one build uses one worker: the `uv` worker when any queued or candidate
   file is in one of the five tree-sitter languages, else the stdlib worker (K1 asked this of TypeScript and
   JavaScript only).

## Design

### 1. The worker and the languages

- `graph_worker.py`'s header and `graph_worker.py.lock` gain the three pins (`uv lock --script`, hashes for every
  wheel). The worker still runs `--locked --no-build --no-config` on the engine's interpreter.
- `graph_model.LANGUAGES` gains `csharp` (`.cs`), `java` (`.java`) and `go` (`.go`), each with extractor version `1`.
  `JS_LANGS` stays; a new `SYNTAX_LANGS` (the five) decides when the `uv` worker is tried.
- **A worker offers every source language it knows, each `exact` or `coarse`.** A language whose pinned grammar loads
  is offered as today (`<extractor>+<grammar>`). Otherwise the worker offers it at the coarse extractor's version
  (`coarse<n>`), the stdlib worker included. The version string says which it is, so nothing else needs a flag.
- **Coarse facts give way to exact ones without a full rebuild.** A coarse row is a parse candidate like K1's
  `no_grammar` row: a later build whose worker offers that language at an exact version extracts the row again (K1's
  "a grammar that came later may be offered now"). The facts cache is keyed by version already, so nothing else
  changes. A build with coarse rows tries the `uv` worker once, offline, as K1 does for a missing grammar.
- The engine version moves, so the first build after upgrading judges every path again (K1's settings rule): K1's
  unparsed `.cs`, `.java` and `.go` files, and the manifests K1 did not read, are extracted then. Nothing else is
  parsed again, because no existing extractor's output changes.

### 2. Definitions

The shared rules are K1's: a definition is `function`, `class`, `method` or `constant`; a method is `Type.method`; a
nested type is `Outer.Inner`; overloads share one name and keep the lowest line; `signature` is the declaration's
first line up to its body; `doc` is the first line of the doc comment directly above (at most 200 characters); a
constant has no signature. Two rules are new and hold in all three languages:

- **A signature holds no annotation or attribute.** `@GetMapping("/x")` and `[HttpGet("x")]` are left out of it,
  because an argument can be any literal (K3 reads routes on its own). A C# optional parameter's value is written
  `= ...`, as K1 does for Python and TypeScript.
- **A name the store refuses is dropped and counted in a note.** A C# verbatim identifier (`@class`) and generic
  parameters are not part of the name: `Repo<T>` is `Repo`.

| | C# | Java | Go |
|---|---|---|---|
| `class` | `class`, `struct`, `interface`, `record`, `enum`, `delegate` | `class`, `interface`, `enum`, `record`, `@interface` | `type` declarations (struct, interface, alias, other) |
| `function` | — (C# has no free functions; top-level statements define nothing) | — | `func F` |
| `method` | methods and operators (`T.M`); constructors and properties are not definitions | methods (`T.m`); constructors are not definitions | `func (r *T) M` is `T.M`; a generic receiver `T[K]` is `T` |
| `constant` | `const` and `static readonly` fields (`T.NAME`) | `static final` fields (`T.NAME`) | top-level `const` and `var` names |
| `exported` | `public` or `protected`, with every enclosing type exported; interface members are public | `public` or `protected`, with every enclosing type exported; interface members are public | the name starts with an upper-case letter, and for a method its type's name too |
| `doc` | `///` lines: the first line of `<summary>`, tags removed | `/** ... */`: its first line | the `//` lines directly above: the first one |
| `package` (the `Facts` field) | the namespace (block or file-scoped; nested blocks join with `.`) | the `package` declaration | the `package` clause's name |

A C# file that declares types in more than one namespace keeps them all as definitions, but only its first namespace
provides them to other files, with a note. Most code has one namespace per file.

### 3. Imports and how they name files

An import is `exact` (the statement is in the file). Which file it names is the resolver's, from the other files'
stored facts, and is never a guess: no file, or two files where one is required, gives no edge.

| Statement | Records | Names |
|---|---|---|
| Java `import a.b.C;` | the type `a.b.C`, bound as `C` | the file that declares type `C` in package `a.b` |
| Java `import static a.b.C.m;` / `.*;` | the type `a.b.C`; `m` or every member | that file; a reference to `m` looks `C.m` up in it |
| Java `import a.b.*;` | the package `a.b` | a **namespace import** (below) |
| C# `using A.B;` | the namespace `A.B` | a namespace import |
| C# `using X = A.B.C;` | the type `A.B.C`, bound as `X` | the file that declares `C` in `A.B` |
| C# `using static A.B.C;` | the type `A.B.C`, every member | that file |
| Go `import "m/x/y"`, `import z "m/x/y"` | the package path, bound as the alias or the package's own name | a namespace import over the package's directory |
| Go `import . "m/x"` / `import _ "m/x"` | the package; names used unqualified / nothing bound | a namespace import / no file (nothing is used) |

- **A namespace import names the files that define what the file uses.** For each reference whose head the import
  can bind (`y.Fetch`, `Invoice.create`, an unqualified name under `import .`), the resolver finds the file of that
  namespace or package that defines the name, and the importing file gets one `imports` edge (`exact`) to it and one
  `references` edge (`heuristic`) to the symbol. A namespace with 300 files gives edges to the few the file uses, not
  to all 300. When several files define the name (a C# `partial` type, a Go file per build tag), each gets the edge.
- **The file's own namespace is an implicit import.** A reference not bound by an import and not defined in the file
  is looked up in the file's own Java package, Go package (its directory), or C# namespace and the namespaces that
  enclose it. That gives a `references` edge and no `imports` edge, since there is no statement.
- **A Go import names a file only inside a module of this repository.** The import path must start with the module
  path of a `go.mod` in the repository; the rest of the path is a directory below that `go.mod`. Anything else (the
  standard library, another module) names no file, and the `go.mod`'s `require` lines carry it as a `needs` node for
  K3.
- **An import of a namespace the repository does not declare** (`using System.Linq;`, `import java.util.*;`) names
  no file and costs nothing at resolution.
- **Re-resolution stays a delta.** A file wants the keys of the namespaces and types it imports, its own namespace
  and, for Go, the module paths its imports could start with, all derived from its own facts. A change to a file's
  definitions re-resolves the files that import its namespace or type, and no others. Nothing is parsed again.
- **Known gaps, recorded and not closed:** a C# `global using` and the project's implicit usings (`<Using>` in a
  `.csproj`, `ImplicitUsings`) apply to the file that declares them only, so a file that relies on them alone does
  not resolve; a Go import with no alias binds the last segment of its path (a trailing `/vN` dropped), so a package
  whose clause name differs is not bound; the root package of a nested Go module whose module path does not end
  with its folder's name does not see a file added to it until its importer changes or `graph build --full` runs
  (both settled in planning, `docs/plans/2026-11-28-knowledge-graph-k1b.md`); Go `vendor/` and `replace`
  directives are not followed.

### 4. Tests

`graph_select.is_test` also names `*_test.go`; Java files under a `src/test/` folder or named `*Test.java`,
`*Tests.java` or `*IT.java`; and C# files named `*Test.cs` or `*Tests.cs`, or under a folder whose name ends in
`.Tests` or `.UnitTests`. A test file gets K1's `tests` edges (`heuristic`) to the non-test files it imports, and also
to the non-test files of its own package or namespace that it references, which is how a Go test in the same package
or a Java test in the same package reaches its subject.

### 5. Manifests

| File | Ecosystem | `package` (what it provides) | `deps` (what it needs) |
|---|---|---|---|
| `go.mod` | `go` | the `module` path | each `require` (single or block), `// indirect` as `optional`; `replace`, `exclude`, `retract` and `toolchain` are ignored |
| `*.csproj` | `nuget` | `PackageId`, else `AssemblyName`, else the file's stem | each `PackageReference` (`Include`, `Version` attribute or element; `PrivateAssets="all"` as `dev`); each `ProjectReference` is a `depends_on` edge to that `.csproj` (`exact`, by path) |
| `Directory.Packages.props` | `nuget` | none | each `PackageVersion` as `runtime`, each `GlobalPackageReference` as `dev` |
| `pom.xml` | `maven` | `groupId:artifactId` (the `groupId` from `<parent>` when the project has none) | each `<dependencies>/<dependency>`, `test` scope as `dev`, `provided` and `<optional>true` as `optional`; `<dependencyManagement>` is not a dependency |
| `build.gradle`, `build.gradle.kts` | `maven` | none | each `"group:name:version"` string in a dependency configuration (`implementation`, `api`, `compileOnly`, `runtimeOnly`, `testImplementation`, …; `test*` as `dev`, `compileOnly` as `optional`); each `project(":a:b")` is a `depends_on` edge to `a/b/build.gradle(.kts)`. Every edge from a Gradle file is `heuristic` |

- **Versions are kept as written.** `${revision}`, `$(Version)` and a Gradle variable stay unexpanded: a property is
  defined in another file or computed, and nothing is evaluated. A URL's credentials are stripped, as in K1.
- **A Maven coordinate is `group:artifact`.** The manifest's name character set gains `:`, for manifest names only:
  an import specifier still refuses it.
- **XML is read with stdlib `expat`, and a document with a DTD gives no facts.** A `<!DOCTYPE` (internal subset or
  external) stops the parse at once with the note `xml declares a DTD`, so no entity is declared, let alone expanded,
  and no external resource is named. Element names are matched by local name, so a default namespace (Maven's) does
  not matter. The element depth and the number of elements are capped; a file over either cap, or malformed, is a
  note. `Condition` attributes are not evaluated: a conditional reference counts.
- **Gradle is code and is never run.** It is matched line by line with patterns that cannot backtrack without bound,
  on lines cut to a fixed length. A dependency built from variables, a version catalog (`libs.x.y`) or a plugin block
  is not read; a note counts the lines that looked like dependencies but did not match.

### 6. The coarse extractor

`graph_coarse.py`: pure, stdlib, regular expressions over one line at a time, run in the worker like every other
extractor.

- **For the five tree-sitter languages when their grammar is missing**: top-level definitions (with the same kinds and
  names as section 2 where a line can show them: `class`, `interface`, `func`, `function`, `export`, `public`) and
  import lines, read by a pattern for each language. Its facts resolve with that language's rules above, and **every
  edge made from coarse facts is `heuristic`**, its `contains` edges included.
- **For other languages, definitions only**: Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++ by extension, top-level
  `class`/`struct`/`fun`/`fn`/`def`/`function` lines. Their imports are not read, since no resolver could use them; a
  language joins this table with one row and a version bump.
- No body, no value: a coarse definition has a name, a kind and a line, and no signature or doc.
- Each pattern is anchored at the line's start, uses no nested quantifier, and runs on a line cut to a fixed length,
  so a hostile line costs linear time.

### 7. What the user sees

- `graph status` and `doctor` name each language `exact`, `coarse (no grammar)` or `not parsed`; `--json` gives the
  same states. `doctor` says how to get the grammars (`agentflow graph build` once with network access).
- `graph show` on a definition or edge from coarse facts shows `heuristic`.
- No change to any run: no prompt, no event, no lane. With `graph.enabled: false` nothing here runs.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_syntax.py agentflow/tests/test_graph_coarse.py agentflow/tests/test_graph_manifest.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py agentflow/tests/test_graph_parse.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # before the PR
uv lock --script agentflow/graph_worker.py                                                          # after changing the pins
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Project structure

```
agentflow/graph_worker.py, graph_worker.py.lock   three more pins; offers every language exact or coarse
agentflow/graph_syntax.py        the loader and the shared walk helpers; TypeScript and JavaScript as today
agentflow/graph_syntax_base.py   the helpers every walker shares (node text, notes, doc comments, the signature)
agentflow/graph_syntax_java.py   the Java walker
agentflow/graph_syntax_csharp.py the C# walker
agentflow/graph_syntax_go.py     the Go walker
agentflow/graph_coarse.py        the coarse extractor (new)
agentflow/graph_xml.py           expat with the DTD refusal and the caps, shared by the three XML manifests (new)
agentflow/graph_manifest.py      go.mod, .csproj, Directory.Packages.props, pom.xml, Gradle
agentflow/graph_model.py         the languages, ecosystems, SYNTAX_LANGS, the manifest name character set
agentflow/graph_select.py        the new extensions and manifest names, is_test
agentflow/graph_resolve.py       Java, C# and Go plans, namespace imports, coarse edges as heuristic
agentflow/graph_build.py, graph_parse.py, graph_report.py, doctor.py   the uv trigger, the exact/coarse states
agentflow/tests/fixtures/graph/{csharp,java,go}/  a small multi-file repository per language, with its expected list
docs/agentflow-playbook.md §18, ARCHITECTURES.md, CHANGELOG.md, the proposal's "As built" list
```

Each new walker is imported by the worker only, like `graph_syntax.py`, and imports the standard library and
`graph_model` only.

## Code style

The repository's: stdlib plus `pyyaml` in the engine process, type hints, a one-line imperative docstring that states
the rule, an explicit stack in every tree walk (never recursion, never a node's parent), and "never raises" for every
extractor, a failure being one note.

```python
def namespace_targets(name: str, namespace: str, index: Index) -> list[str]:
    """The files of `namespace` that define `name`, sorted: one for most names, each part of a partial type, none
    when the namespace is not declared in this repository."""
```

## Testing strategy

No test calls a model or GitHub. The tree-sitter tests run in CI always and skip locally, with K1's reason, when the
packages are not cached.

- **Extractors**: per language, a fixture whose hand-written expected list of definitions (name, kind, line,
  exported), imports and the namespace matches exactly; a signature with an annotation, an attribute and a C# default
  carries none of their text; a constant has no signature; a file with a syntax error still gives what it found and
  the note; a non-UTF-8 file is one note.
- **Resolution**, on each fixture repository: a Java single-type import, a static import, a wildcard import and a
  same-package reference; a C# `using`, an alias, a file-scoped and a nested namespace, a partial type in two files
  and an enclosing-namespace reference; a Go import inside the module, an aliased one, a dot import, a blank import,
  one of the standard library and one of another module (no edge), and a same-package `_test.go`. A namespace with
  many files gives edges only to the ones used. A change to one file's definitions re-resolves only its importers,
  and parses one blob.
- **Manifests**: each kind on a sample; the `<parent>` group; `PrivateAssets`; test and optional scopes; property
  placeholders kept as written; credentials stripped; a `ProjectReference` and a Gradle `project(...)` become edges.
  An XML file with an internal DTD (a billion-laughs document), one with an external DTD, and a malformed one are each
  one note and no dependency, and finish at once.
- **Coarse**: with the stdlib worker only, each of the five languages indexes as `coarse` with its definitions and
  heuristic edges, `graph status` names it, and a later build with the grammars extracts those rows again as `exact`
  with no full rebuild. A hostile 512 KB line costs linear time in the coarse and Gradle patterns.
- **Nothing runs**: a repository planting a `build.gradle` task, a `Directory.Build.props` and `.targets`, a
  `//go:generate` line and an MSBuild `Exec` indexes with none of them run.
- **Upgrade**: a store built by K1 over a repository with C#, Java and Go files gets their facts at the first K1b
  build, and its Python, TypeScript and JavaScript rows are not parsed again.

## Boundaries

- **Always:** the proposal's Boundaries; pin the three grammars exactly and lock them with hashes; refuse every XML
  DTD; keep every coarse and Gradle edge `heuristic`; bump the version and the changelog in the PR.
- **Ask first:** any grammar or package beyond these three; evaluating a property, a version catalog or a variable;
  following `replace`, `vendor/` or a Maven parent outside the repository; reading routes or attributes (K3's).
- **Never:** run Gradle, MSBuild, Maven or the Go toolchain; expand an XML entity or fetch an external one; put an
  annotation's, attribute's, default's or constant's value in the store; parse a file whose blob did not change
  (outside the proposal's full-rebuild cases); change the golden `explain` files.

## Success criteria

1. **Criterion 9 for C#, Java and Go.** Each fixture's expected definitions, imports and exports are in the graph as
   `exact`.
2. **Imports name the right files.** Every resolution case listed under "Testing strategy" gives exactly the expected
   `imports` and `references` edges, and no edge where none is expected.
3. **Manifests.** Each manifest kind gives its expected `package` and `needs` nodes; Gradle edges are `heuristic`; a
   document with a DTD gives a note and no node, with no entity expanded.
4. **Coarse.** With the grammars absent, the same fixtures index as `coarse`, `graph status` and `doctor` name the
   languages affected, and no run stops. With them present again, the next build makes them `exact` and parses only
   those files.
5. **Still a delta.** After a one-file commit in a fixture repository, the build parses exactly one blob. The first
   build of this repository still finishes in under 20 s, and a repository with no file in the five languages still
   starts only the stdlib worker.
6. **Off means unchanged.** The full suite passes, the golden `explain` files are byte-identical, `ruff`,
   `validate` (0 warnings), `test_portability.py` and `test_packaging.py` pass.

## Amendments to the proposal (recorded in its "As built in K1b" list)

1. **The coarse extractor reads definitions only for languages outside the six.** The proposal says "top-level
   definitions and import lines" for any other language; without a resolver for those languages their imports would
   be stored and never used.
2. **A namespace import names the files that define what is used,** not every file of the namespace.
3. **Every edge from coarse facts is `heuristic`, `contains` included.**

## As built in K1b (2026-11-29)

Where slice K1b, as built (release 3.20), differs from or adds to the text above. The design is unchanged; these are
details that planning, implementation and review settled.

1. **The Go binding rule.** An import with no alias binds the last segment of its path, with a trailing `/vN` dropped,
   and only when that is a plain identifier (`gopkg.in/yaml.v3` binds nothing). An alias binds; `.` and `_` bind
   nothing. A package whose clause name differs from its folder is not bound (the gap listed in section 3). The walker
   (`graph_syntax_go`) and the resolver (`go_binding`, copied there because the resolver may import only `graph_model`
   and `graph_select`) apply the same rule, and a test pins that they agree. A blank `_` import adds no key to a file's
   `wanted`, since it can never resolve.
2. **The accepted nested-module delta gap.** A Go import wants `pkg:go/<p>` for every prefix and `godir:<s>` for every
   non-empty suffix of its path, plus `godir:`. The root package of a nested module whose module path does not end
   with its folder's name is not re-resolved when a file is added to it; `graph build --full` repairs it.
3. **An explicit import that binds a name shadows the later rules, even when it names no repository file.** The lookup
   order is: the file's own definition, then an explicit single-type, alias or named static import that binds the
   head, then the own namespace, then the namespace imports. The first tier that binds decides, so `import
   java.util.List;` beside a local `List` gives no edge to the local one, as in Java and C#. This departs from the
   plan's "the first rule that finds files wins", which holds only from the own namespace on. A Go package head that is
   bound but has no repository target shadows everything and gives nothing.
4. **A capped own namespace stops the lookup.** The own namespace, or for Go the own directory, decides when it has any
   provider: up to 8 files give `references` edges and more give none, and a capped lookup never falls through to the
   namespace imports. For C# the nearest enclosing namespace that has a provider decides the same way.
5. **`language_states` keeps a language `exact` while every stored row of it is exact,** even when this machine's
   parser offers it only coarse (Review Focus 5): a machine that lost its grammars keeps exact facts and says `exact`
   until a file changes, when that row turns `coarse` and the language reads `coarse`. A language with a mix of exact
   and coarse rows reads `coarse`. A rule shared by `build`, `status` and `doctor` (`graph_report.language_states`).
6. **Exact facts never give way to coarse ones.** A candidate row is extracted again when its versions differ, except
   that an exact row is not replaced by a coarse extraction. A `locked` or `offline` worker that offers no
   tree-sitter language exactly is dropped for the stdlib worker, and a repository whose only languages are coarse
   (Kotlin, say) never starts `uv`.
7. **Operators in C# are named by their compiler names** (`Money.op_Addition`), because the store refuses `+` in a
   name; an operator outside the table is dropped with the counted note.
8. **Coarse C# keeps only the outermost namespace as the package,** where the exact walker joins nested block
   namespaces with `.`. Coarse reads one line at a time and cannot match braces.
9. **A Gradle file's every edge is heuristic,** its dependency edges (`needs`) as well as its project links, as the
   manifest table says. The first resolver build made the dependency edges `exact`; Task 11's end-to-end test found it
   and fixed it.
10. **Java: type parameters and annotation names are not references, and enum constants and `@interface` elements
    are not definitions.** C#: a plain call is a reference only in a file with a `using static`, and only when it starts
    with an upper-case letter (so a `using static` has a name to bind).
11. **A static `*` import (`import static a.b.C.*`, `using static A.B.C`) always gives an `imports` edge** to the one
    type's file, and a Java `*` import also wants `type:java:<module>` so that `import a.b.Outer.*;` is re-resolved
    when `Outer`'s file changes.
12. **Test files by name.** A Go `_test.go` file provides only its `path:` key and is never a lookup target by
    suffix, while a `tests` edge uses `is_test`, as for the other languages, so a Go file under a `tests/` folder is
    still a package.
13. **Two K1 tests changed, and why (Task 5).** The stdlib worker now offers every source language, so a test that
    asked "is `typescript` offered?" asks "is it offered exactly?" (`need_grammars` and the syntax `exact` fixture), and
    the tests that relied on the stdlib worker having no TypeScript use a custom worker that offers only `python`
    (`test_a_language_without_a_grammar_is_a_note`) or a stand-in that offers TypeScript exactly
    (`fixtures/graph/exact_worker.py`, for the group-kill test). The two handshake tests state the stdlib worker's full
    language map, coarse included. The K1 build test "a missing grammar is unparsed" is now "is coarse and parsed
    exactly once present": a stdlib-only first build stores TypeScript at the coarse version with symbol nodes. The
    behaviour change is the spec's: a missing grammar is coarse, not a bare file node.
14. **The new modules,** each one concern, as every engine module is: `graph_xml.py`, `graph_coarse.py`,
    `graph_syntax_base.py`, `graph_syntax_java.py`, `graph_syntax_csharp.py` and `graph_syntax_go.py`. `Walk.note` and
    the chains helper moved into the base so all four walkers share them (output of the JavaScript walker unchanged,
    extractor version still `2`).
15. **Manifest names may hold `:`** for a manifest's package and dependency names only (`graph_model.package_name`,
    `[A-Za-z0-9_@./:-]{1,200}`, no `..` segment); an import specifier still refuses it. A Maven coordinate that still
    holds a `${...}` placeholder is dropped with a note rather than refuse the whole fact set.
16. **Line counts use `\n`.** The `go.mod` and Gradle readers split on `\n` only, because `check_facts` counts lines
    that way; `splitlines` dropped a whole file that used `\r` alone and let U+2028 forge a `require`.
17. **`doctor` does not warn for a language no grammar exists for.** It is `ok` when every language is `exact` or is
    one of Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++ (`COARSE_ONLY`) read `coarse`, and warns while a tree-sitter
    language (`SYNTAX_LANGS`) is `coarse` or anything is `not parsed`, since `agentflow graph build` can fix only
    those. `graph status` prints a `COARSE_ONLY` language as plain `coarse` and keeps `coarse (no grammar)` for a
    `SYNTAX_LANGS` one; `--json` still says `exact`, `coarse` or `not parsed`. This departs from section 7's wording, which named every
    coarse language `coarse (no grammar)` and had `doctor` say how to get grammars that do not exist for these.
18. **What coarse imports link.** Coarse facts hold no references, and a namespace import draws edges only through a
    reference. So coarse files still link through an import that names a file by itself (a TypeScript or JavaScript
    import, a Java single-type or static import, a C# alias or `using static`), and give no edge for a Go import (any),
    a C# `using A.B;` or a Java `import a.b.*;`.
19. **The resolver's cost is bounded in the engine process.** A Java or C# namespace import (`*`, `using`), and each
    own or enclosing namespace, is looked in only when some other file declares it: one lookup per import, before the
    references, so an import of a namespace the repository does not declare costs nothing per reference (section 3).
    The references of one Java, C# or Go file then make at most `MAX_LOOKUPS` (50,000) distinct provider lookups,
    memoised per file; past it the rest are not resolved and the edges made stay (the resolver has no notes channel, so
    the cut is silent). A Go head that more than `MAX_SAME_NAME` imports bind gives no edge and is not looked up, and a
    Go import path of more than `MAX_GO_SEGMENTS` (32) segments names nothing and wants no key. A build's provider
    cache (`graph_build.PROVIDERS_CACHE_MAX`, 100,000 keys) starts again empty when full.
20. **XML lines count `\n` and manifest facts check themselves.** `graph_xml` counts an element's line from the bytes
    before it, `\n` only, as `check_facts` does (expat also counts a lone `\r`), and `graph_manifest.extract` passes
    its facts through `check_facts` and gives an empty fact with a note instead of facts the parent would refuse. A
    dependency name holding `://`, and a Gradle coordinate with a `/` in its group or name, are dropped and counted,
    so a URL's credentials never reach the store. A C# primary constructor's base call (`: Base("...")`), a Java
    comment and a Go string or rune literal never reach a signature.
21. **Known gaps.** A C# file in namespace `A.B` never looks in the global namespace. `using X = A.B;` (an alias of a
    namespace) is read as an alias of a type and resolves nothing. A Java `import static a.b.C.*` gives the `imports`
    edge but no `references` edge for a plain call. A named static import binds its name before a same-named method
    of the file.
22. **The first build** of this repository (375 files parsed, all six grammars cached by `uv`) took 2.9 s under the
    `graph_build` timer and 3.0 s wall time, against the 20 s target.

## Open Questions

Each has a recommendation, which this spec already follows; approving the spec accepts them.

1. **Which languages get `coarse` beyond the five?** Recommended: Kotlin, Rust, Ruby, PHP, Swift, Scala, C and C++,
   definitions only. The alternative is none in K1b (the five fallbacks only), which shrinks the slice but leaves a
   Kotlin module of a Gradle build blank.
2. **What `Directory.Packages.props` yields.** Recommended: each `PackageVersion` as a `needs` node of the props file,
   since central package management lists what the solution uses. The alternative is to read it only for the
   versions the `.csproj` files leave out, which joins two files and so breaks "an extractor reads one file".
3. **Project references inside the repository** (`ProjectReference`, Gradle `project(...)`). Recommended: in K1b, as
   `depends_on` edges by path (`exact` for .NET, `heuristic` for Gradle's convention). The alternative is to leave
   them to K3 with the rest of the linking. Maven modules depend on each other by coordinates, which K3's linker
   matches, so they need nothing here.

## Next step

Once approved: `writing-plans` for `docs/plans/<date>-knowledge-graph-k1b.md`, with `security-and-hardening` (three new
third-party packages in the worker, and XML and Gradle files are hostile input), although no path on the security
overlay's list changes.
