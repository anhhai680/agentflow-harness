# Knowledge graph, slice K1b Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow graph build` indexes C#, Java and Go as exactly as Python, TypeScript and JavaScript, reads `go.mod`, `.csproj`, `Directory.Packages.props`, `pom.xml` and Gradle files, and gives every tree-sitter language (and eight others) a `coarse` index instead of a bare file node when no grammar is available.

**Architecture:** K1's pipeline is unchanged: select, extract in the worker, check, store facts by blob, resolve from stored facts. Three tree-sitter walkers join the JavaScript one behind a shared base; the manifest extractor gains a safe `expat` reader and two line readers; a new pure `graph_coarse` extractor is offered by every worker for any language it cannot parse exactly. The resolver learns namespace languages through new keys (`ns:`, `type:`, `godir:`, `def:go:`), so a delta still re-resolves only the files a change can affect and parses only changed blobs.

**Tech Stack:** Python 3.12 stdlib (`xml.parsers.expat`, `re`, `json`) + `pyyaml` in the engine; in the worker only, `tree-sitter` 0.27.0 with five grammar packages, hash-locked; pytest with real temp git repositories.

**Spec:** `docs/specs/agentflow-knowledge-graph-k1b.md` (approved 2026-11-28), which is a slice of `docs/specs/agentflow-knowledge-graph-proposal.md` (approved). K1's plan, `docs/plans/2026-11-28-knowledge-graph-k1.md`, describes the modules this plan extends.

### Plan decisions

- **Coarse is a version, not a flag.** `graph_model.COARSE_VERSION = "c1"`. A worker offers each source language either exactly (`"1+<grammar>"`) or at `"c1"`. The store, the cache and the `meta.languages` map need no new field, and no schema bump: a K1 store is upgraded by the engine-version rule (every path judged again), never rebuilt.
- **The resolver learns "coarse" from the build.** `resolve(..., coarse: bool = False)`; `graph_build` passes `is_coarse(<the row's version>)`. Every edge made from coarse facts is `heuristic`.
- **Import records reuse `graph_model.Import`.** `level` is 0, or 1 for a Java `import static` / C# `using static`. Exact encodings are in Task 6 to 8's Interfaces.
- **New resolver keys.** Java and C# files provide `ns:<lang>:<namespace>` and `type:<lang>:<namespace>.<Type>` for each class definition (nested ones too: `type:java:a.b.Outer.Inner`). A non-test Go file provides `godir:<s>` for every suffix `s` of its directory (a root file provides only `godir:`) and `def:go:<dir>:<name>` for each top-level definition. `go.mod` provides `pkg:go/<module>` through K1's manifest rule. Lookups use `type:` and `def:go:` keys directly; `ns:` and `godir:` keys are what a file *wants*, so a change in a namespace re-resolves its importers (K1's rule: a changed path's keys before and after).
- **Lookup order for a reference head that the file does not define:** an explicit single-type, alias or named static import; then the file's own namespace (C#: and each enclosing one; Go: its own directory); then namespace imports (`*`, `using`, Go package imports, a static `*`). The first rule that finds files wins. Up to `MAX_SAME_NAME = 8` files that define one name each get the edge; more give none.
- **Go binding.** An import with no alias binds the last segment of its path, with a trailing `/v<N>` dropped. A package whose clause name differs is not bound (a known gap; the spec is amended).
- **Go delta gap, accepted.** A Go import wants `pkg:go/<p>` for every prefix and `godir:<s>` for every non-empty suffix of its path, plus `godir:`. The root package of a nested module whose module path does not end with its directory's name is not re-resolved when a file is added to it; `graph build --full` repairs it. The spec is amended.
- **Walkers.** `graph_syntax_base.py` holds the helpers K1's `_Walk` has (text, line clamp, notes, cut, doc, the signature with spans written over); the JavaScript walker in `graph_syntax.py` subclasses it with its output unchanged (extractor version stays `2`); `graph_syntax_java.py`, `graph_syntax_csharp.py` and `graph_syntax_go.py` each define `Walk`. One module per language because the three grammars share no node names.
- **Project references are links.** A `ProjectReference` and a Gradle `project(":a:b")` are `graph_model.Link`s on the manifest's facts; the resolver makes them `depends_on` edges, `exact` for `.csproj`, `heuristic` for Gradle.
- **Manifest names may hold `:`.** `graph_model.package_name()` (`[A-Za-z0-9_@./:-]{1,200}`, no `..` segment) checks `Dep.name` and a manifest's `Facts.package`; `module()` and `specifier()` are unchanged.
- **No config key, prompt, event or lane changes.** `graph_select`'s fixed vendored list is unchanged (`bin`, `obj`, `target` and `build` are left to `.gitignore`).

## Threat model

| Boundary | Untrusted value | Threat | Control, and the task that tests it |
|---|---|---|---|
| Repository XML into `expat` | `.csproj`, `.props`, `pom.xml` bytes | entity expansion (billion laughs), external entity fetch, deep nesting, huge text | refuse at the `<!DOCTYPE` handler before any declaration; no external entity handler; param entity parsing off; depth 64, 20,000 elements, 1,000 characters of text per element (Task 2) |
| Gradle and coarse lines into `re` | any source line | catastrophic backtracking | anchored patterns with no nested quantifier and no overlapping alternatives, lines cut to 1,000 characters; a 512 KB hostile file finishes in under 1 s (Tasks 3, 4) |
| Repository bytes into three new C grammars | `.cs`, `.java`, `.go` bytes | crash, hang, memory, code execution through a grammar bug | K1's worker: child process, 10 s per file, memory limit, bounded restarts, `check_facts`. Code execution stays the stated residual risk (Task 6) |
| PyPI into the worker | three more packages | a tampered or swapped package | exact pins, hash lock regenerated and read, `--locked` always, download only on an explicit `graph build` (Task 6) |
| Literals in signatures and manifests | annotation arguments, defaults, constants, URLs | a secret reaches the store | annotations and attributes cut from signatures, defaults written `...`, constants with no signature, URL userinfo stripped (Tasks 2, 3, 6 to 8) |
| Build files that are programs | `build.gradle`, MSBuild targets, `//go:generate` | execution | nothing is run: extractors read bytes only; a planted-hooks build test (Task 11) |

## Global Constraints

- The engine process imports only the stdlib and `pyyaml>=6`. `tree_sitter*` is imported only in `graph_syntax.py`'s loader, in the worker process.
- The modules the worker imports (`graph_model`, `graph_python`, `graph_markdown`, `graph_manifest`, `graph_xml`, `graph_coarse`, `graph_syntax`, `graph_syntax_base`, `graph_syntax_java`, `graph_syntax_csharp`, `graph_syntax_go`) import nothing from the engine but each other and `graph_model`, and never `yaml`.
- Pins, exactly: `tree-sitter==0.27.0`, `tree-sitter-javascript==0.25.0`, `tree-sitter-typescript==0.23.2`, `tree-sitter-c-sharp==0.24.0`, `tree-sitter-java==0.23.5`, `tree-sitter-go==0.25.0`.
- No project strings in the engine: `test_portability.DENYLIST` matches `src/`, so the Java test-folder rule must not contain that text (compare path segments instead).
- Every extractor and walker never raises (a failure is one note), walks with an explicit stack, never asks a node for its parent, and drops a record `check_facts` would refuse with a counted note.
- A signature holds no annotation, attribute, default value or constant value. A constant has no signature.
- Nothing in an indexed repository is executed, imported, evaluated or expanded. XML with a DTD gives no facts.
- Past the first build, a build parses only blobs that changed. Existing extractors' versions do not change (`python`, `typescript`, `tsx`, `javascript` stay `"2"`; `markdown` and `manifest` stay `"1"`; manifests K1 already read give the same facts).
- The golden `explain` files stay byte-identical; with `graph.enabled: false` every existing test passes unchanged.
- `uvx ruff@0.17.4 check .` prints `All checks passed!` before every commit. Tests run with `uv run --no-project --with pyyaml --with pytest pytest <file> --import-mode=prepend -q`.
- A commit message is one imperative sentence ending with the pack's `project.commit_trailer`.

## Review Focus

1. **A C# file with two namespaces, or a Java file with no `package`**: the first namespace provides (with a note), the default package is `ns:java:` and still resolves within itself (Tasks 7, 9).
2. **Generated or very large sources** (a 5 MB generated `.cs`, a `.pb.go`): the definition cap and its note apply, and the file costs one parse (Task 7).
3. **A `pom.xml` with a default namespace and a `<parent>`, and a `.csproj` with `Condition`s and MSBuild properties**: the namespace does not matter, versions stay as written, conditional references count (Task 2).
4. **A Gradle Kotlin DSL file and a version catalog** (`implementation(libs.foo)`): the catalog line is counted in the "did not match" note, not read (Task 3).
5. **A machine that loses the grammars after a build with them** (a cleared uv cache): exact rows keep their facts, nothing turns coarse until the blob changes, and `graph status` says `exact` for them (Task 5).

---

### Task 1: The vocabulary: languages, ecosystems, coarse versions, manifest names, selection and tests

**Depends on:** none

**Files:**
- Modify: `agentflow/graph_model.py`, `agentflow/graph_select.py`
- Test: `agentflow/tests/test_graph_model.py`, `agentflow/tests/test_graph_select.py`

**Interfaces:**
- Produces (`graph_model`):
  ```python
  SYNTAX_LANGS = ("typescript", "tsx", "javascript", "csharp", "java", "go")   # JS_LANGS stays
  COARSE_ONLY = ("kotlin", "rust", "ruby", "php", "swift", "scala", "c", "cpp")
  LANGUAGES = (*K1's six, "csharp", "java", "go", *COARSE_ONLY)
  EXTRACTOR_VERSIONS: K1's entries + {"csharp": "1", "java": "1", "go": "1"}   # COARSE_ONLY have none
  COARSE_VERSION = "c1"
  ECOSYSTEMS = ("", "pypi", "npm", "nuget", "maven", "go")
  def is_coarse(version: str) -> bool                     # version == COARSE_VERSION
  def package_name(text: object) -> str | None             # [A-Za-z0-9_@./:-]{1,200}, no ".." segment
  ```
  `check_facts` uses `package_name` for `Dep.name` and, when `lang == "manifest"`, for `Facts.package`; `_import_module_ok` keeps `module()` for the new languages.
- Produces (`graph_select`): `language(path)` returns `"manifest"` also for `go.mod`, `*.csproj`, `Directory.Packages.props`, `pom.xml`, `build.gradle`, `build.gradle.kts` (by name, before extensions); `.cs` → `csharp`, `.java` → `java`, `.go` → `go`, `.kt`/`.kts` → `kotlin`, `.rs` → `rust`, `.rb` → `ruby`, `.php` → `php`, `.swift` → `swift`, `.scala` → `scala`, `.c`/`.h` → `c`, `.cc`/`.cpp`/`.cxx`/`.hpp`/`.hh` → `cpp`. `is_test(path)` adds `*_test.go`; `*Test.java`, `*Tests.java`, `*IT.java` and any `.java` under the segments `"src"` then `"test"`; `*Test.cs`, `*Tests.cs`, and any `.cs` under a segment ending in `.Tests` or `.UnitTests`.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("path,lang", [
    ("svc/go.mod", "manifest"), ("App/App.csproj", "manifest"), ("Directory.Packages.props", "manifest"),
    ("pom.xml", "manifest"), ("lib/build.gradle.kts", "manifest"), ("a/b.go", "go"), ("A/B.cs", "csharp"),
    ("x/Y.java", "java"), ("m/Main.kt", "kotlin"), ("scripts/x.kts", "kotlin"), ("c/x.h", "c"), ("c/x.hpp", "cpp"),
    ("Foo.csproj.user", None)])
def test_new_languages(path, lang):
    assert language(path) == lang

@pytest.mark.parametrize("path", ["x/a_test.go", "core/src/test/java/a/B.java", "a/FooTest.java", "a/FooIT.java",
                                  "Tests/FooTests.cs", "App.UnitTests/Foo.cs"])
def test_new_test_names(path):
    assert is_test(path)

@pytest.mark.parametrize("path", ["x/attest.go", "a/Testing.java", "src/main/java/Test/A.java", "App/Test.cs.txt"])
def test_not_tests(path):
    assert not is_test(path)

def test_manifest_names_may_hold_a_colon_and_imports_may_not():
    assert package_name("org.acme:billing") == "org.acme:billing" and package_name("a/../b") is None
    assert module("org.acme:billing") is None
    raw = to_json(Facts(lang="manifest", package="org.acme:billing", ecosystem="maven",
                        deps=(Dep("junit:junit", "4.13", "dev"),)))
    assert check_facts(raw, "manifest", 1).package == "org.acme:billing"
    assert check_facts({**raw, "ecosystem": "cargo"}, "manifest", 1) is None
```

Plus: `is_coarse("c1")` and not `is_coarse("1+0.23.5")`; `set(SYNTAX_LANGS) | set(COARSE_ONLY) <= set(LANGUAGES)`; and an existing K1 manifest fixture still passes `check_facts` unchanged.

- [ ] **Step 2: Run them and see them fail** — `test_graph_model.py`, `test_graph_select.py`: FAIL on the missing names.
- [ ] **Step 3: Implement the constants and functions above.** No engine file may contain the text `src/` (`test_portability`).
- [ ] **Step 4: Run `test_graph_model.py`, `test_graph_select.py`, `test_graph_build.py`, `test_portability.py` and ruff; all pass.** `test_graph_build.py` passes unchanged: a `.go` file now gets the language `go` and, with no worker offering it yet, the K1 `no_grammar` row.
- [ ] **Step 5: Commit** — `Name the C#, Java, Go and coarse-only languages, the nuget, maven and go ecosystems, and their test files.`

---

### Task 2: `graph_xml.py` and the three XML manifests

**Depends on:** Task 1

**Files:**
- Create: `agentflow/graph_xml.py`, `agentflow/tests/test_graph_xml.py`
- Modify: `agentflow/graph_manifest.py`
- Test: `agentflow/tests/test_graph_manifest.py`

**Interfaces:**
- Produces:
  ```python
  # graph_xml.py — stdlib only; imported by graph_manifest in the worker
  MAX_DEPTH, MAX_ELEMENTS, TEXT_MAX = 64, 20_000, 1_000
  @dataclass(frozen=True)
  class Element:
      name: str                      # local name: the part after any namespace
      attrs: dict[str, str]          # local names; values as written
      text: str                      # stripped, at most TEXT_MAX
      line: int
      children: tuple["Element", ...]
  def parse(data: bytes) -> Element | str     # the root, or a one-line note; never raises
  ```
  Notes, exactly: `xml declares a DTD`, `xml is not well formed (line N)`, `xml nests deeper than 64`, `xml has more than 20000 elements`.
- `graph_manifest.extract` dispatches by name: `*.csproj` → `_csproj`, `Directory.Packages.props` → `_packages_props`, `pom.xml` → `_pom`. Rules: the spec's §5 table. `.csproj`: `package` = `PackageId`, else `AssemblyName`, else the file's stem; `PackageReference` with `Include` and the `Version` attribute or child element (else spec `""`); `PrivateAssets` equal to `all` (any case) is `dev`; `ProjectReference Include` becomes a `Link` with `\` turned to `/` (a target `specifier()` refuses is dropped with a note). `Directory.Packages.props`: `PackageVersion` → `runtime`, `GlobalPackageReference` → `dev`, no `package`. `pom.xml`: `package` = `groupId:artifactId` (the `<parent>`'s `groupId` when the project has none); dependencies only from `project/dependencies/dependency` (never under `dependencyManagement` or `build/plugins`); scope `test` → `dev`, `provided` or `<optional>true</optional>` → `optional`; `spec` the `<version>` text as written. Ecosystem `nuget` or `maven`.

- [ ] **Step 1: Write the failing tests**

```python
LAUGHS = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]><Project>&lol2;</Project>'
EXTERNAL = b'<?xml version="1.0"?><!DOCTYPE p SYSTEM "http://127.0.0.1:9/x.dtd"><Project/>'

@pytest.mark.parametrize("doc", [LAUGHS, EXTERNAL])
def test_a_dtd_is_refused_before_any_entity(doc):
    started = time.monotonic()
    assert graph_xml.parse(doc) == "xml declares a DTD"
    assert time.monotonic() - started < 0.5

def test_depth_and_count_caps():
    assert graph_xml.parse(b"<a>" * 65 + b"</a>" * 65) == "xml nests deeper than 64"
    assert graph_xml.parse(b"<a>" + b"<b/>" * 20_001 + b"</a>") == "xml has more than 20000 elements"

CSPROJ = b'''<Project Sdk="Microsoft.NET.Sdk">
  <PropertyGroup><PackageId>Acme.Billing</PackageId></PropertyGroup>
  <ItemGroup Condition="'$(Configuration)'=='Debug'">
    <PackageReference Include="Serilog" Version="$(SerilogVersion)" />
    <PackageReference Include="StyleCop.Analyzers" PrivateAssets="All"><Version>1.1.118</Version></PackageReference>
    <ProjectReference Include="..\\Acme.Core\\Acme.Core.csproj" />
  </ItemGroup>
</Project>'''

def test_csproj():
    f = extract("src2/Acme.Billing/Acme.Billing.csproj", CSPROJ)
    assert (f.package, f.ecosystem) == ("Acme.Billing", "nuget")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("Serilog", "$(SerilogVersion)", "runtime"), ("StyleCop.Analyzers", "1.1.118", "dev")]
    assert [link.target for link in f.links] == ["../Acme.Core/Acme.Core.csproj"]

POM = b'''<project xmlns="http://maven.apache.org/POM/4.0.0">
  <parent><groupId>org.acme</groupId><artifactId>parent</artifactId><version>1</version></parent>
  <artifactId>billing</artifactId>
  <dependencyManagement><dependencies><dependency><groupId>x</groupId><artifactId>managed</artifactId></dependency></dependencies></dependencyManagement>
  <dependencies>
    <dependency><groupId>org.acme</groupId><artifactId>core</artifactId><version>${project.version}</version></dependency>
    <dependency><groupId>junit</groupId><artifactId>junit</artifactId><version>4.13.2</version><scope>test</scope></dependency>
    <dependency><groupId>javax.servlet</groupId><artifactId>servlet-api</artifactId><scope>provided</scope></dependency>
  </dependencies>
</project>'''

def test_pom():
    f = extract("billing/pom.xml", POM)
    assert (f.package, f.ecosystem) == ("org.acme:billing", "maven")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("org.acme:core", "${project.version}", "runtime"), ("junit:junit", "4.13.2", "dev"),
        ("javax.servlet:servlet-api", "", "optional")]
```

Plus: `Directory.Packages.props` with one `PackageVersion` and one `GlobalPackageReference` gives `runtime` and `dev`, no package; a `.csproj` whose `Version` is `https://u:tok@feed/x` keeps `https://feed/x`; a malformed `pom.xml` is `empty("manifest", "xml is not well formed (line 3)")`; a `.csproj` with no `PackageId` or `AssemblyName` takes its stem; every result passes `check_facts`.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement `graph_xml.parse`.** `expat.ParserCreate(namespace_separator=" ")`; `SetParamEntityParsing(expat.XML_PARAM_ENTITY_PARSING_NEVER)`; `StartDoctypeDeclHandler` and `EntityDeclHandler` raise a private exception that becomes the DTD note; no `ExternalEntityRefHandler` is set; start and end handlers keep an explicit stack of builders and enforce the caps as they go; `Parse(data, True)` once; `expat.ExpatError` becomes the malformed note with `err.lineno`.
- [ ] **Step 4: Implement the three manifest readers in `graph_manifest.py`** on top of `graph_xml.parse`, reusing `_Deps` (so names, caps and the credential strip are K1's).
- [ ] **Step 5: Run `test_graph_xml.py`, `test_graph_manifest.py`, `test_graph_parse.py` and ruff; all pass.**
- [ ] **Step 6: Commit** — `Read .csproj, Directory.Packages.props and pom.xml with expat, refusing any document that declares a DTD.`

---

### Task 3: `go.mod` and Gradle

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/graph_manifest.py`
- Test: `agentflow/tests/test_graph_manifest.py`

**Interfaces:**
- `go.mod`: `package` = the `module` path, ecosystem `go`; each `require` line (single or inside `require ( ... )`) is a `Dep(path, version, group)` with group `optional` when the line ends in `// indirect`, else `runtime`; `replace`, `exclude`, `retract`, `toolchain`, `go` and comments are ignored; a path `module()` refuses is dropped with K1's note.
- Gradle (`build.gradle`, `build.gradle.kts`): ecosystem `maven`, no `package`. Configurations read: `implementation`, `api`, `compileOnly`, `runtimeOnly`, `annotationProcessor`, `kapt`, `testImplementation`, `testCompileOnly`, `testRuntimeOnly`; `test*` → `dev`, `compileOnly` → `optional`, others `runtime`. A string `"group:name"` or `"group:name:version"` (single or double quotes, with or without parentheses) gives `Dep("group:name", version or "", group)`. `project(":a:b")` (also `project(path: ":a:b")`) gives two `Link`s from the file's folder to `<root>/a/b/build.gradle` and `<root>/a/b/build.gradle.kts`, written as `../` steps up to the repository root. A line that starts with a configuration name and matches neither form is counted: note `N dependency lines not read (variables, catalogs or plugins)`.
- Patterns: one compiled pattern per form, anchored at the line start, on a line cut to 1,000 characters; each segment is a negated class that excludes its own delimiter (`[^"'\s:]+`), so no two quantifiers can claim the same character.

- [ ] **Step 1: Write the failing tests**

```python
GOMOD = b'''module example.com/acme/billing

go 1.22

require github.com/google/uuid v1.6.0
require (
\tgolang.org/x/sync v0.7.0 // indirect
\texample.com/acme/core v0.0.0-00010101000000-000000000000
)
replace example.com/acme/core => ../core
'''

def test_go_mod():
    f = extract("billing/go.mod", GOMOD)
    assert (f.package, f.ecosystem) == ("example.com/acme/billing", "go")
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("github.com/google/uuid", "v1.6.0", "runtime"), ("golang.org/x/sync", "v0.7.0", "optional"),
        ("example.com/acme/core", "v0.0.0-00010101000000-000000000000", "runtime")]

GRADLE = b'''dependencies {
    implementation("org.acme:core:1.2.0")
    testImplementation 'junit:junit:4.13.2'
    compileOnly "org.projectlombok:lombok"
    implementation(project(":libs:money"))
    implementation(libs.jackson.databind)
}
'''

def test_gradle():
    f = extract("services/billing/build.gradle.kts", GRADLE)
    assert f.ecosystem == "maven" and f.package == ""
    assert [(d.name, d.spec, d.group) for d in f.deps] == [
        ("org.acme:core", "1.2.0", "runtime"), ("junit:junit", "4.13.2", "dev"), ("org.projectlombok:lombok", "", "optional")]
    assert [link.target for link in f.links] == ["../../libs/money/build.gradle", "../../libs/money/build.gradle.kts"]
    assert "1 dependency lines not read (variables, catalogs or plugins)" in f.notes

def test_hostile_lines_cost_linear_time():
    started = time.monotonic()
    extract("build.gradle", b"implementation '" + b"a:" * 250_000 + b"\n")
    extract("go.mod", b"require " + b"a" * 500_000 + b"\n")
    assert time.monotonic() - started < 1.0
```

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement `_go_mod` and `_gradle` in `graph_manifest.py`.**
- [ ] **Step 4: Run `test_graph_manifest.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Read go.mod and Gradle dependencies line by line, with Gradle's project references as links.`

---

### Task 4: `graph_coarse.py`, the coarse extractor

**Depends on:** Task 1

**Files:**
- Create: `agentflow/graph_coarse.py`, `agentflow/tests/test_graph_coarse.py`

**Interfaces:**
- Produces:
  ```python
  VERSION = COARSE_VERSION          # re-exported from graph_model
  LINE_MAX = 1_000
  def extract(path: str, data: bytes, lang: str) -> Facts   # pure, never raises; lang in SYNTAX_LANGS or COARSE_ONLY
  ```
- Output rules: definitions only from lines at column 0 (C#'s and Java's type lines may be indented by namespace or class, so for those two a type line at any indent and a method line at the indent of one level below its type); kinds and names as the spec's §2 table where a line shows them; `signature` and `doc` always `""`; `end == line`; `exported` per the language's rule where the line shows it (`export`, `public`, an upper-case Go name), else `False`. Imports for `SYNTAX_LANGS` only, in the same `Import` encoding as the exact walkers (Tasks 6 to 8; TypeScript and JavaScript as K1's); `package` from `package x` / `package a.b;` / `namespace A.B` lines. Refs: none. `COARSE_ONLY` languages give definitions only: Kotlin `class|object|interface|fun`, Rust `fn|struct|enum|trait|impl`… (`pub` sets `exported`), Ruby `class|module|def`, PHP `class|interface|trait|function`, Swift `class|struct|enum|protocol|func`, Scala `class|object|trait|def`, C and C++ a line `name(` after a return type with no `;` at its end, and `struct|class|enum` names.
- Every pattern is anchored at the line start, each line cut to `LINE_MAX` first, and no pattern has a quantified group inside another quantified group.

- [ ] **Step 1: Write the failing tests**

```python
GO = b'package billing\n\nimport (\n\t"fmt"\n\tm "example.com/acme/money"\n)\n\nfunc Charge(a int) error {\n\treturn nil\n}\nfunc (s *Service) Refund() {}\ntype Service struct{}\nconst Limit = 5\n'

def test_go_coarse():
    f = extract("billing/charge.go", GO, "go")
    assert f.package == "billing" and f.lang == "go"
    assert [(d.name, d.kind, d.exported, d.signature) for d in f.defs] == [
        ("Charge", "function", True, ""), ("Service.Refund", "method", True, ""), ("Service", "class", True, ""),
        ("Limit", "constant", True, "")]
    assert [(i.module, i.name, i.alias) for i in f.imports] == [("fmt", "", ""), ("example.com/acme/money", "", "m")]

def test_rust_gives_definitions_only():
    f = extract("src2/lib.rs", b"use crate::x;\npub fn run() {}\nstruct Inner;\n", "rust")
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [("run", "function", True), ("Inner", "class", False)]
    assert f.imports == () and f.refs == ()

@pytest.mark.parametrize("lang", [*SYNTAX_LANGS, *COARSE_ONLY])
def test_a_hostile_file_costs_linear_time_and_passes_the_check(lang):
    data = (b"class " + b"A" * 2_000 + b"(" * 5_000 + b"\n") * 100
    started = time.monotonic()
    f = extract("x", data, lang)
    assert time.monotonic() - started < 1.0
    assert check_facts(to_json(f), lang, data.count(b"\n") + 1) == f
```

Plus, per language in `SYNTAX_LANGS`, one short sample whose expected definitions and imports are listed (Java: `package a.b;`, `import a.c.D;`, `import static a.c.E.f;`, `public class X {`, `  public void m() {`; C#: `namespace A.B;`, `using A.C;`, `using X = A.C.D;`, `public class C`, `    public void M()`); a non-UTF-8 file is one note; a definition name outside the name set is dropped with a note.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement `graph_coarse.extract`** as one table of `(lang, compiled pattern, kind)` rows plus one import reader per `SYNTAX_LANGS` language.
- [ ] **Step 4: Run `test_graph_coarse.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Add the coarse extractor: definitions by line pattern for any source language, and imports for the tree-sitter ones.`

---

### Task 5: Offer coarse in every worker, and say exact or coarse

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/graph_worker.py`, `agentflow/graph_parse.py`, `agentflow/graph_build.py`, `agentflow/graph_resolve.py`, `agentflow/graph_report.py`, `agentflow/doctor.py`
- Test: `agentflow/tests/test_graph_parse.py`, `agentflow/tests/test_graph_build.py`, `agentflow/tests/test_graph_resolve.py`, `agentflow/tests/test_graph_cli.py`, `agentflow/tests/test_doctor.py`

**Interfaces:**
- Consumes: `graph_coarse.extract`, `COARSE_VERSION`, `is_coarse`, `SYNTAX_LANGS`, `COARSE_ONLY` (Tasks 1, 4).
- Worker: after `graph_syntax.available()`, every language in `SYNTAX_LANGS + COARSE_ONLY` that is not offered exactly is offered as `functools.partial(graph_coarse.extract, lang=lang)` at `COARSE_VERSION`.
- `graph_parse.Parser`: a `locked` or `offline` worker that offers no `SYNTAX_LANGS` language at an exact version is dropped and the stdlib worker started (the K1 "no language" rule, widened).
- `graph_build`: the uv trigger uses `SYNTAX_LANGS` instead of `JS_LANGS`; the parser also starts when a candidate row is in `SYNTAX_LANGS` with `is_coarse(row.version)`; `_known` accepts a version equal to `COARSE_VERSION` for a language in `LANGUAGES`; `_Index.coarse(path) -> bool` from the version this build recorded for the path, else the stored row's; `_resolve` calls `resolve(..., coarse=index.coarse(path))`. `Result.languages` values: `"exact"`, `"coarse"` or `"not parsed"`.
- `graph_resolve.resolve(repo_id, path, facts, index, *, coarse: bool = False)`: with `coarse`, every edge's confidence is `heuristic`.
- `graph_report.language_states(rows, offered)` → `"coarse"` when `is_coarse(offered[lang])`; `languages_line` prints `go coarse (no grammar)`; `--json` carries the same strings. `doctor`'s graph line is `ok` only when every language is `exact`; otherwise `warn` with the fix `agentflow graph build` (unchanged text).

- [ ] **Step 1: Write the failing tests**

```python
def test_the_stdlib_worker_offers_the_tree_sitter_languages_coarse(parser):      # test_graph_parse.py, stdlib parser
    for lang in (*SYNTAX_LANGS, *COARSE_ONLY):
        assert parser.languages[lang] == COARSE_VERSION
    f = parser.parse("a/b.go", "go", b"package a\nfunc F() {}\n")
    assert [d.name for d in f.defs] == ["F"]

def test_coarse_rows_become_exact_when_the_grammars_arrive(tmp_path, cfg, monkeypatch):   # test_graph_build.py
    repo = make_repo(tmp_path, {"a/b.go": b"package a\nfunc F() {}\n", "a/c.go": b"package a\nfunc G() { F() }\n"})
    need_grammars()                      # before stdlib_only, which it would otherwise see
    stdlib_only(monkeypatch)
    first = build(repo, cfg)
    assert first.languages == {"go": "coarse"}
    monkeypatch.undo()
    calls = spy_on_parser(monkeypatch)
    second = build(repo, cfg)
    assert second.languages == {"go": "exact"} and sorted(p for p, _ in calls) == ["a/b.go", "a/c.go"]
    assert second.full is False

def test_every_edge_from_coarse_facts_is_heuristic():                               # test_graph_resolve.py
    facts = _ts(imports=[Import("./b", "f", "f", 0, 1)], defs=[_def("g")], refs=[Ref("f", 1, "g")])
    _, edges = resolve("r", "web/a.ts", facts, Idx({"web/b.ts": _ts(defs=[_def("f")])}), coarse=True)
    assert edges and {e.confidence for e in edges} == {"heuristic"}
```

Plus: `graph status` on a coarse build prints `languages: go coarse (no grammar)` and `--json` gives `{"go": "coarse"}`; `doctor` warns on it; Review Focus 5: after an exact build, a build whose parser offers `go` only coarse keeps the exact rows' facts and `languages == {"go": "exact"}` until a `.go` blob changes.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement the worker, parser, build, resolve, report and doctor changes above.**
- [ ] **Step 4: Fix the K1 tests that ask "are the grammars here?" by presence.** The stdlib worker now offers `typescript` (coarse), so `"typescript" in p.languages` is always true. In `test_graph_build.need_grammars` and `test_graph_syntax`'s `exact` fixture, test `not is_coarse(p.languages.get("typescript", COARSE_VERSION))` instead. K1's `test_a_language_without_a_grammar_is_a_note` changes meaning too: point it at a custom `argv` worker that offers no syntax language, and say so in the PR notes.
- [ ] **Step 5: Run every `test_graph_*.py`, `test_doctor.py` and ruff; all pass.**
- [ ] **Step 6: Commit** — `Offer every source language coarse when no grammar parses it, mark its edges heuristic, and show exact or coarse.`

---

### Task 6: Three more grammars, the shared walker base, and Java

**Depends on:** Task 5

**Files:**
- Create: `agentflow/graph_syntax_base.py`, `agentflow/graph_syntax_java.py`
- Modify: `agentflow/graph_syntax.py` (the JS walker subclasses the base; the loader and dispatch take the new grammars), `agentflow/graph_worker.py` (header, docstring), `agentflow/graph_worker.py.lock` (regenerated)
- Test: `agentflow/tests/test_graph_syntax.py`, `agentflow/tests/test_graph_syntax_java.py`

**Interfaces:**
- Worker header, exact text:
  ```python
  # /// script
  # requires-python = ">=3.12"
  # dependencies = ["tree-sitter==0.27.0", "tree-sitter-c-sharp==0.24.0", "tree-sitter-go==0.25.0", "tree-sitter-java==0.23.5", "tree-sitter-javascript==0.25.0", "tree-sitter-typescript==0.23.2"]
  # ///
  ```
- `graph_syntax.PINS` gains the three; `_GRAMMARS` gains `"csharp": ("tree-sitter-c-sharp", "tree_sitter_c_sharp", "language")`, `"java": ("tree-sitter-java", "tree_sitter_java", "language")`, `"go": ("tree-sitter-go", "tree_sitter_go", "language")`; `extract(path, data, lang)` picks the walker from `_WALKERS = {"typescript"|"tsx"|"javascript": graph_syntax._Walk, "java": graph_syntax_java.Walk, "csharp": graph_syntax_csharp.Walk, "go": graph_syntax_go.Walk}` (a walker not yet written is absent, and its language falls back to coarse in the worker because `available()` only lists languages with a walker). `available()` → e.g. `{"java": "1+0.23.5", ...}`.
- `graph_syntax_base.Base(body: bytes, lang: str, lines: int)` holds `text(node)`, `line(row)`, `notes(root)`, `drops`, `clamped`, `doc_block(outer)` (a `/** */` comment directly above), `signature(outer, body, *, cut: frozenset[str], elide: Mapping[str, str])` (the text from `outer` up to `body`, with each node whose type is in `cut` removed together with the white space after it and the field `elide[type]` of each such node written `...`; then its first non-empty line, with K1's trailing `=>`, `=` or `{` stripped), and `cut_rows(rows, cap, kind, notes)`. K1's `_Walk` keeps its behaviour exactly.
- Java (`graph_syntax_java.Walk(Base).facts(root) -> Facts`): the spec's §2 table. Imports: `import a.b.C;` → `Import("a.b", "C", "C", 0, line)`; `import a.b.*;` → `Import("a.b", "*", "", 0, line)`; `import static a.b.C.m;` → `Import("a.b.C", "m", "m", 1, line)`; `import static a.b.C.*;` → `Import("a.b.C", "*", "", 1, line)`. Refs, scoped to the enclosing definition, once per `(name, scope)`: a type name used in a declaration, a parameter, a generic argument, `extends`/`implements`, a cast or `new`; a call or field chain whose head starts with an upper-case letter (`Money.of`, `Status.OPEN`); and a plain call whose name a named static import binds (`require(...)`). Signature: annotations (`marker_annotation`, `annotation`) cut, so an annotation on the line above leaves the modifiers' line as the first line.

- [ ] **Step 1: Write the failing tests** (through the worker, with K1's `exact` fixture asking for `"java"`)

```python
JAVA = b'''package org.acme.billing;

import org.acme.money.Money;
import org.acme.core.*;
import static org.acme.core.Checks.require;

/** Bills one customer. */
@Service
public class Biller extends Base implements Charger {
    public static final int LIMIT = 5;
    private final Ledger ledger = null;
    @GetMapping("/bills/{id}")
    public Money bill(@PathVariable("id") String id, Invoice invoice) {
        require(id != null);
        return Money.of(invoice.total());
    }
    private void audit() {}
    static class Line {}
}
class Hidden {}
'''

def test_java(exact):
    f = exact.parse("billing/Biller.java", "java", JAVA)
    assert f.package == "org.acme.billing"
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Biller", "class", True), ("Biller.LIMIT", "constant", True), ("Biller.bill", "method", True),
        ("Biller.audit", "method", False), ("Biller.Line", "class", False), ("Hidden", "class", False)]
    biller, bill = f.defs[0], f.defs[2]
    assert biller.doc == "Bills one customer." and "@Service" not in biller.signature
    assert bill.signature == "public Money bill(String id, Invoice invoice)"
    assert f.defs[1].signature == ""
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("org.acme.money", "Money", "Money", 0), ("org.acme.core", "*", "", 0), ("org.acme.core.Checks", "require", "require", 1)]
    assert {(r.name, r.scope) for r in f.refs} >= {
        ("Money.of", "Biller.bill"), ("Invoice", "Biller.bill"), ("Ledger", "Biller"), ("require", "Biller.bill"), ("Base", "Biller")}
    assert exact.languages["java"] == "1+0.23.5"
```

Plus: K1's TypeScript, TSX and JavaScript tests pass unchanged (the base refactor changes no output); a file with a syntax error gives the note `syntax_error` and the definitions before it; a file with no `package` gives `package == ""`; a nested-generics line 5,000 levels deep is one note or a result, never a dead build (`test_deep_nesting_costs_a_note_and_the_next_parse_still_works` with Java bytes).

- [ ] **Step 2: Run them and see them fail (or skip without the cache).**
- [ ] **Step 3: Move the shared helpers into `graph_syntax_base.py`, keeping K1's tests green before writing any Java.**
- [ ] **Step 4: Change the header and regenerate the lock.**
  Run: `uv lock --script agentflow/graph_worker.py`
  Expected: the lock lists exactly the six packages, every one from `files.pythonhosted.org`, and `grep -c 'hash = ' agentflow/graph_worker.py.lock` is above the K1 count. Read the diff of the lock: only the three new packages are added, the three K1 entries are unchanged.
- [ ] **Step 5: Check the lock is enforced** with K1 Task 7 Step 5's command (change one new pin in the header, run `uv run --locked --script`, expect the `--locked` refusal and `exit=1`, restore). Record the output for the PR.
- [ ] **Step 6: Implement `graph_syntax_java.Walk` and the loader and dispatch changes.**
- [ ] **Step 7: Run `test_graph_syntax.py`, `test_graph_syntax_java.py`, `test_graph_parse.py`, `test_packaging.py`, `test_portability.py` and ruff; all pass** (`test_packaging.py` unchanged: the wheel still holds the worker and its lock, `pyproject.toml` still declares only `pyyaml`).
- [ ] **Step 8: Commit** — `Pin the C#, Java and Go grammars in the locked worker, share the walker helpers, and parse Java.`

---

### Task 7: C#

**Depends on:** Task 6

**Files:**
- Create: `agentflow/graph_syntax_csharp.py`, `agentflow/tests/test_graph_syntax_csharp.py`
- Modify: `agentflow/graph_syntax.py` (`_WALKERS`)

**Interfaces:**
- `graph_syntax_csharp.Walk(Base).facts(root) -> Facts`, the spec's §2 table. Namespaces: block and file-scoped, nested blocks joined with `.`; `package` is the first namespace; a type in a later, different namespace adds the note `types in more than one namespace: only <first> provides them`. Imports: `using A.B;` and `global using A.B;` → `Import("A.B", "*", "", 0, line)`; `using X = A.B.C;` → `Import("A.B", "C", "X", 0, line)`; `using static A.B.C;` → `Import("A.B.C", "*", "", 1, line)`; a `using` inside a namespace block counts the same. Refs: as Java (type names in declarations, parameters, generic arguments, base lists, casts, `new`, `typeof`; upper-case-headed call or member chains). Signature: `attribute_list` cut; a parameter's `equals_value_clause` written `= ...`. `doc`: the first line of text inside `<summary>` of the `///` lines directly above, tags removed. Constructors, properties, events and indexers are not definitions; `const` and `static readonly` fields are `constant`; a `partial` type in two files is simply defined in both.

- [ ] **Step 1: Write the failing tests**

```python
CS = b'''using System;
using Acme.Money;
using Clock = Acme.Core.SystemClock;
using static Acme.Core.Guard;

namespace Acme.Billing;

/// <summary>Bills one customer.</summary>
[ApiController]
public partial class Biller : BaseBiller, ICharger
{
    public const int Limit = 5;
    internal static readonly string Key = "secret";
    public Biller(Ledger ledger) {}
    [HttpGet("bills/{id}")]
    public Money Bill(string id, int retries = 3) { NotNull(id); return Money.Of(Clock.Now()); }
    private void Audit() {}
    public string Name { get; set; }
}
internal record Line(decimal Amount);
'''

def test_csharp(exact):
    f = exact.parse("Billing/Biller.cs", "csharp", CS)
    assert f.package == "Acme.Billing"
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Biller", "class", True), ("Biller.Limit", "constant", True), ("Biller.Key", "constant", False),
        ("Biller.Bill", "method", True), ("Biller.Audit", "method", False), ("Line", "class", False)]
    assert f.defs[0].doc == "Bills one customer." and "ApiController" not in f.defs[0].signature
    assert f.defs[3].signature == "public Money Bill(string id, int retries = ...)"
    assert f.defs[2].signature == ""
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [
        ("System", "*", "", 0), ("Acme.Money", "*", "", 0), ("Acme.Core", "SystemClock", "Clock", 0), ("Acme.Core.Guard", "*", "", 1)]
    assert {(r.name, r.scope) for r in f.refs} >= {
        ("Money.Of", "Biller.Bill"), ("Clock.Now", "Biller.Bill"), ("Ledger", "Biller"), ("BaseBiller", "Biller")}
```

Plus: a block-namespace file with `namespace A { namespace B { class C {} } }` gives `package == "A.B"`; two namespaces in one file give the note above; `@class` as a name is dropped with a note; Review Focus 2: a generated 5 MB file of 20,000 methods is one parse, gives `MAX_DEFS` definitions and the note `cut definitions from 20001 to 5000`.

- [ ] **Step 2: Run them and see them fail (or skip without the cache).**
- [ ] **Step 3: Implement `graph_syntax_csharp.Walk` and register it.**
- [ ] **Step 4: Run `test_graph_syntax*.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Parse C# with tree-sitter: types, members, namespaces, usings and references.`

---

### Task 8: Go

**Depends on:** Task 6

**Files:**
- Create: `agentflow/graph_syntax_go.py`, `agentflow/tests/test_graph_syntax_go.py`
- Modify: `agentflow/graph_syntax.py` (`_WALKERS`)

**Interfaces:**
- `graph_syntax_go.Walk(Base).facts(root) -> Facts`, the spec's §2 table; `package` is the package clause's name. Imports: `import "p"` → `Import("p", "", "", 0, line)`; `import z "p"` → `Import("p", "", "z", 0, line)`; `import . "p"` → `Import("p", "*", "", 0, line)`; `import _ "p"` → `Import("p", "", "_", 0, line)`. Refs: a selector chain whose head is an import binding (`m.Parse`, `m.Rate.Add`), and a call, composite literal or type use of a plain identifier (`F()`, `T{}`, `var x T`). Doc: the first `//` line of the comment block that ends on the line directly above. `//go:` directive lines are not doc.

- [ ] **Step 1: Write the failing tests**

```python
GO = b'''package billing

import (
\t"fmt"
\tm "example.com/acme/money"
\t. "example.com/acme/checks"
\t_ "example.com/acme/drivers"
)

// Charge bills a customer.
//go:noinline
func Charge(id string, amount m.Amount) error {
\tRequire(id != "")
\treturn fmt.Errorf("%v", m.Parse(id))
}

type Service struct{ ledger Ledger }

func (s *Service) Refund() {}
func (s Service) audit() {}

const Limit = 5
var defaultRate = m.Rate{}
'''

def test_go(exact):
    f = exact.parse("billing/charge.go", "go", GO)
    assert f.package == "billing"
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("Charge", "function", True), ("Service", "class", True), ("Service.Refund", "method", True),
        ("Service.audit", "method", False), ("Limit", "constant", True), ("defaultRate", "constant", False)]
    assert f.defs[0].doc == "Charge bills a customer." and f.defs[4].signature == ""
    assert [(i.module, i.name, i.alias) for i in f.imports] == [
        ("fmt", "", ""), ("example.com/acme/money", "", "m"), ("example.com/acme/checks", "*", ""), ("example.com/acme/drivers", "", "_")]
    assert {(r.name, r.scope) for r in f.refs} >= {
        ("m.Parse", "Charge"), ("m.Amount", "Charge"), ("Require", "Charge"), ("fmt.Errorf", "Charge"), ("Ledger", "Service")}
```

Plus: a generic receiver `func (s *Set[K]) Add()` is `Set.Add`; a method on an unexported type with an exported name is not exported; a syntax error gives `syntax_error` and the definitions before it.

- [ ] **Step 2: Run them and see them fail (or skip without the cache).**
- [ ] **Step 3: Implement `graph_syntax_go.Walk` and register it.**
- [ ] **Step 4: Run `test_graph_syntax*.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Parse Go with tree-sitter: functions, types, methods, imports and references.`

---

### Task 9: Resolve Java and C#

**Depends on:** Tasks 1, 5 (the Facts encodings of Tasks 6 and 7 are fixed above; this task builds Facts by hand and needs no grammar)

**Files:**
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_jvm.py` (new; reuses `Idx` from `test_graph_resolve.py` by import)

**Interfaces:**
- Produces in `graph_resolve`:
  ```python
  MAX_SAME_NAME = 8
  def namespace_targets(lang: str, namespace: str, name: str, path: str, index: Index) -> list[str]
      # the files other than `path` that provide `type:<lang>:<namespace>.<name>`, sorted; [] past MAX_SAME_NAME
  ```
  `provided` adds, for `csharp` and `java` facts, `ns:<lang>:<facts.package>` and `type:<lang>:<facts.package>.<def.name>` for each `class` definition (`type:<lang>:<def.name>` when the package is ""). `wanted` adds: a named level-0 import → `type:<lang>:<module>.<name>`; a level-0 `*` → `ns:<lang>:<module>`; a level-1 import → `type:<lang>:<module>`; and the file's own `ns:<lang>:<package>`, for C# also `ns:csharp:<prefix>` for each enclosing prefix (`A.B.C` → `A.B`, `A`).
- Edges, per the plan decision's lookup order: an explicit import that names files gives one `imports` edge (`exact`, or `heuristic` with `coarse`) to each; a namespace import gives `imports` edges only to the files a reference reached through it; the implicit own namespace gives `references` edges and no `imports` edge. A reference edge goes to the symbol K1's `_hit` finds in the target file, with the target's own definition name (`type` key minus `<namespace>.`). A test file gets `tests` edges (`heuristic`) to every non-test file it has an `imports` or `references` edge to.

- [ ] **Step 1: Write the failing tests**

```python
def _java(package, imports=(), defs=(), refs=()):
    return Facts(lang="java", package=package, imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))

def _cls(name, line=1): return Def(name, "class", line, line, "", "", True)
def _meth(name, line=2): return Def(name, "method", line, line, "", "", True)

JAVA = {
    "money/Money.java": _java("org.acme.money", defs=[_cls("Money"), _meth("Money.of")]),
    "core/Checks.java": _java("org.acme.core", defs=[_cls("Checks"), _meth("Checks.require")]),
    "core/Ledger.java": _java("org.acme.core", defs=[_cls("Ledger")]),
    "core/Unused.java": _java("org.acme.core", defs=[_cls("Unused")]),
    "billing/Tax.java": _java("org.acme.billing", defs=[_cls("Tax")]),
    "billing/Biller.java": _java("org.acme.billing",
        imports=[Import("org.acme.money", "Money", "Money", 0, 1), Import("org.acme.core", "*", "", 0, 2),
                 Import("org.acme.core.Checks", "require", "require", 1, 3), Import("java.util", "*", "", 0, 4)],
        defs=[_cls("Biller", 5), _meth("Biller.bill", 6)],
        refs=[Ref("Money.of", 6, "Biller.bill"), Ref("Ledger", 5, "Biller"), Ref("require", 7, "Biller.bill"),
              Ref("Tax", 8, "Biller.bill"), Ref("List", 9, "Biller.bill")]),
}

def test_java_imports_name_the_files_used():
    idx = Idx(JAVA)
    got = _edges("billing/Biller.java", JAVA["billing/Biller.java"], idx)
    assert {(k, s, d) for k, s, d, _ in got if k == "imports"} == {
        ("imports", "billing/Biller.java#", "money/Money.java#"), ("imports", "billing/Biller.java#", "core/Ledger.java#"),
        ("imports", "billing/Biller.java#", "core/Checks.java#")}          # never core/Unused.java, never java.util
    assert ("references", "billing/Biller.java#Biller.bill", "billing/Tax.java#Tax", "heuristic") in got
    assert ("references", "billing/Biller.java#Biller.bill", "core/Checks.java#Checks.require", "heuristic") in got
    assert not any(d.startswith("billing/Tax.java") for k, _, d, _ in got if k == "imports")
```

Plus: C# with `using Acme.Money;`, an alias, `using static`, a file-scoped namespace `Acme.Billing.Api` reaching a type in `Acme.Billing` (enclosing), and a `partial class Biller` defined in two files (both get the edge); nine files defining one name give no edge; Review Focus 1: two Java files with no `package` resolve each other through `ns:java:` and `type:java:<Name>`; a delta check: `wanted` of the importer contains `ns:java:org.acme.core`, so a change to `core/Unused.java` re-resolves it (assert the key, the build test is Task 11); `coarse=True` makes every edge `heuristic`; a test file `core/LedgerTest.java` in `org.acme.core` that refers to `Ledger` gets a `tests` edge with no import.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement the keys, `namespace_targets` and the Java and C# plans in `graph_resolve.py`.** Keep Python and TypeScript resolution byte-identical: `test_graph_resolve.py` passes unchanged.
- [ ] **Step 4: Run `test_graph_resolve*.py`, `test_graph_build.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Resolve Java and C# imports by namespace and type, naming only the files a file uses.`

---

### Task 10: Resolve Go, and project references

**Depends on:** Task 9

**Files:**
- Modify: `agentflow/graph_resolve.py`
- Test: `agentflow/tests/test_graph_resolve_go.py` (new; imports `Idx`, `_edges`, `_def` from `test_graph_resolve.py` and `_cls`, `_meth` from `test_graph_resolve_jvm.py`), `agentflow/tests/test_graph_resolve.py` (project links)

**Interfaces:**
- `provided` for a non-test `go` file: `godir:<s>` for every suffix `s` of its directory's segments (`a/b/c.go` → `godir:b`, `godir:a/b`; a root file → `godir:`), and `def:go:<dir>:<name>` for each definition with no `.` in its name (`<dir>` is `""` at the root). A `_test.go` file provides only `path:`.
- `wanted` for a `go` file: per import `p`, `pkg:go/<prefix>` for each segment prefix, `godir:<s>` for each non-empty segment suffix, and `godir:`; and the file's own `godir:<dir>` (`godir:` at the root).
- `go_target(path: str, imp: Import, index: Index) -> str | None`: the longest prefix `M` of `imp.module` whose `pkg:go/M` has a provider (`_choose` among several), and then `posixpath.join(dirname(<that go.mod>), <the rest>)`, normalised; `None` when no prefix has one (standard library, another module).
- Binding: `imp.alias` when it is not `""` or `"_"`; `""` → the last segment, a trailing `v<digits>` segment dropped; `"*"` (dot import) binds unqualified heads; `"_"` binds nothing. Lookups use `def:go:<target dir>:<head>`, skipping `_test.go` files; the own package uses `def:go:<own dir>:<head>`. Edges as Task 9 (a package import names the files a reference reached; own package gives `references` only; `tests` edges as Task 9).
- Manifest links: `wanted` adds the link keys of a `manifest` file's `links`; `resolve` makes a `depends_on` edge from the manifest's `package` node (or its file node when it has none) to each link target that has a provider, `exact`, or `heuristic` when the manifest's name starts with `build.gradle`.

- [ ] **Step 1: Write the failing tests**

```python
def _go(package, imports=(), defs=(), refs=()):
    return Facts(lang="go", package=package, imports=tuple(imports), defs=tuple(defs), refs=tuple(refs))

GO = {
    "go.mod": Facts(lang="manifest", package="example.com/acme", ecosystem="go"),
    "money/parse.go": _go("money", defs=[_def("Parse")]),
    "money/rate.go": _go("money", defs=[_cls("Rate"), _meth("Rate.Add")]),
    "money/unused.go": _go("money", defs=[_def("Unused")]),
    "billing/helpers.go": _go("billing", defs=[_def("helper")]),
    "billing/charge.go": _go("billing",
        imports=[Import("example.com/acme/money", "", "", 0, 1), Import("fmt", "", "", 0, 2),
                 Import("github.com/other/money", "", "om", 0, 3)],
        defs=[_def("Charge", 4)],
        refs=[Ref("money.Parse", 5, "Charge"), Ref("money.Rate.Add", 6, "Charge"), Ref("helper", 7, "Charge"),
              Ref("fmt.Errorf", 8, "Charge"), Ref("om.Parse", 9, "Charge")]),
    "billing/charge_test.go": _go("billing", defs=[_def("TestCharge")], refs=[Ref("Charge", 2, "TestCharge")]),
}

def test_go_imports_inside_the_module_only():
    idx = Idx(GO)
    got = _edges("billing/charge.go", GO["billing/charge.go"], idx)
    assert {d for k, _, d, _ in got if k == "imports"} == {"money/parse.go#", "money/rate.go#"}
    assert ("references", "billing/charge.go#Charge", "money/rate.go#Rate.Add", "heuristic") in got
    assert ("references", "billing/charge.go#Charge", "billing/helpers.go#helper", "heuristic") in got
    test = _edges("billing/charge_test.go", GO["billing/charge_test.go"], idx)
    assert ("tests", "billing/charge_test.go#", "billing/charge.go#", "heuristic") in test
```

Plus: a nested module (`svc/go.mod` with `module example.com/acme/svc`) resolves `example.com/acme/svc/x` to `svc/x/`; a `/v2` import with no alias binds the segment before it; a dot import resolves an unqualified `Parse`; a blank import gives no edge; `wanted` of `billing/charge.go` holds `godir:money` and `pkg:go/example.com/acme`; a `.csproj` with a `ProjectReference` link gets an `exact` `depends_on` edge to the referenced `.csproj` and a Gradle `project(":libs:money")` a `heuristic` one to whichever of the two build files exists.

- [ ] **Step 2: Run them and see them fail.**
- [ ] **Step 3: Implement the Go keys, `go_target`, the Go plan and the manifest links.**
- [ ] **Step 4: Run `test_graph_resolve*.py`, `test_graph_build.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Resolve Go imports through the repository's go.mod modules, and project references as dependency edges.`

---

### Task 11: Build on real fixture repositories

**Depends on:** Tasks 2, 3, 7, 8, 10

**Files:**
- Create: `agentflow/tests/fixtures/graph/java/**`, `agentflow/tests/fixtures/graph/csharp/**`, `agentflow/tests/fixtures/graph/go/**` (each a small multi-file repository with its manifests: `pom.xml` + `build.gradle`, two `.csproj` + `Directory.Packages.props`, `go.mod`), and `agentflow/tests/fixtures/graph/<lang>/expected.yaml` (the hand-written list of definitions, imports and exports success criterion 1 checks)
- Create: `agentflow/tests/test_graph_languages.py`

**Interfaces:** Consumes `build`, `graph_of`, `make_repo`, `spy_on_parser`, `stdlib_only`, `need_grammars` from `test_graph_build.py` (import them; move them to a shared helper module if import cycles force it).

- [ ] **Step 1: Write the fixtures and `expected.yaml` before running anything.** Each fixture exercises every resolution case of its language listed in the spec's Testing strategy; keep each under 15 files.
- [ ] **Step 2: Write the tests**
  - `test_every_expected_fact_is_exact[java|csharp|go]`: after a build with the grammars, each expected definition, import and export is a node or edge with confidence `exact` (spec success criterion 1).
  - `test_the_expected_edges[...]`: the `imports`, `references`, `tests` and `depends_on` edges equal the list in `expected.yaml` (criterion 2).
  - `test_the_same_repository_indexes_coarse_without_grammars[...]`: under `stdlib_only`, every expected definition is present, every edge is `heuristic`, `languages` names the language `coarse` (criterion 4).
  - `test_a_one_file_commit_parses_one_blob[...]` and `test_a_definition_change_re_resolves_its_importers_only[...]`: `spy_on_parser` sees one path; `Result.resolved` equals the changed file plus its importers in the fixture (criterion 5).
  - `test_a_k1_store_upgrades_without_parsing_old_languages` (needs the grammars): build a repository holding `a.py`, `w.ts` and `b.go` with `pack.ENGINE_VERSION` monkeypatched to `"3.19"` and `graph_select.language` monkeypatched to return `None` for `.go` (K1's table); then build again unpatched: the parser sees `b.go` only, and `a.py` and `w.ts` come from the cache.
  - `test_nothing_in_the_repository_runs`: a repository with a `build.gradle` whose task writes a marker file, a `Directory.Build.props` and `.targets` with an `Exec` that writes one, a `//go:generate touch marker` line and a `.csproj` `<Target>`; after a build no marker exists anywhere under `tmp_path`.
  - `test_a_dtd_manifest_gives_a_note_and_no_node`: a committed `pom.xml` with the billion-laughs DTD gives the file node, no `package` or `needs` node, and the note in `Result.notes`.
- [ ] **Step 3: Run `test_graph_languages.py`; fix what fails in the module that owns it** (a failure here is a bug in Tasks 2 to 10, not a reason to change `expected.yaml`).
- [ ] **Step 4: Run every `test_graph_*.py` and ruff; all pass.**
- [ ] **Step 5: Commit** — `Index C#, Java and Go fixture repositories end to end, exact and coarse.`

---

### Task 12: The docs and the 3.20 release

**Depends on:** Task 11

**Files:**
- Modify: `docs/agentflow-playbook.md` (§18), `ARCHITECTURES.md` (§5 module map and §5.1 rows for `graph_xml`, `graph_coarse`, `graph_syntax_base`, `graph_syntax_java`, `graph_syntax_csharp`, `graph_syntax_go`), `CLAUDE.md` (the knowledge-graph paragraph: six languages, coarse, the new manifests; the invariant's "three pinned tree-sitter packages" becomes six), `docs/specs/agentflow-knowledge-graph-k1b.md` (an "As built" list), `docs/specs/agentflow-knowledge-graph-proposal.md` (its "As built" list gains the spec's three amendments and a pointer to the K1b spec), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`

- [ ] **Step 1: Write the docs.** Playbook §18: which languages are exact, which coarse and why, the manifests read and what is never evaluated (properties, catalogs, Gradle code, DTDs), the known gaps (C# global and implicit usings, Go clause names that differ from the folder, nested-module root packages until `--full`, `replace` and `vendor/`), and that the one-time download is now six packages. In the K1b spec's "As built" list: the Go binding rule and the nested-module delta gap from this plan's decisions, and anything building changed.
- [ ] **Step 2: Release 3.20.** `version = "3.20"` in `pyproject.toml`, `ENGINE_VERSION = "3.20"` in `agentflow/pack.py`; rename `## [Unreleased]` to `## [3.20] - <today>` with a fresh empty `## [Unreleased]` above. If `main` holds 3.20 already, take the next free number. Entries: `### Added` — C#, Java and Go (exact), the coarse extractor and its languages, `go.mod`, `.csproj`, `Directory.Packages.props`, `pom.xml` and Gradle; `### Changed` — the worker pins six packages, a TypeScript or JavaScript file without its grammar is now indexed coarse instead of a file node, and `graph status`/`doctor` say `exact`, `coarse` or `not parsed`.
- [ ] **Step 3: Run everything.** `test_packaging.py`, `test_portability.py`, `test_explain_golden.py`, every `test_graph_*.py`, the full suite (`uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`), `uvx ruff@0.17.4 check .` (`All checks passed!`), `bin/agentflow validate` (`0 warnings`). Time a first `agentflow graph build` of this repository with a pack copy that sets `graph.enabled: true` (target: under 20 s) and record it.
- [ ] **Step 4: Commit** — `Document C#, Java, Go and the coarse extractor, and release 3.20.`

---

## After the last task

- Review with the `security-auditor` agent beside the branch review. Point it at Tasks 2 (XML), 3 and 4 (patterns), 6 (pins and lock) and the threat model.
- The pull request body carries: the lock-refusal output (Task 6 Step 5), the first-build timing (Task 12), whether CI ran the tree-sitter tests (they must not skip there; this is the first run of the three new grammars on Linux), and the test changed in Task 5 Step 4 with the reason.
