# Proposal: a knowledge graph of the workspace's code and a context graph of its decisions

Status: approved (2026-11-28; decisions settled by grilling the same day, see "Decisions")

Builds on `docs/specs/agentflow-workspace-proposal.md` (the workspace: `workspace.roots`, `repo_set.py`, one dashboard
for several repositories), `docs/agentflow-harness-proposal.md` §3.10 (memory tiers and the context hygiene rules) and
§1 ("the model proposes, the harness disposes"), and `docs/agentflow-doubt-review-proposal.md` (questions and findings
before a human approves). It changes no lane and no phase order. It amends one boundary of the workspace proposal
(a run may be *told facts* about another repository, section 5), and that amendment is opt-in.

## Objective

### The problem

agentflow can run in several repositories of a workspace, but it knows nothing about what is in them:

1. **Every session rediscovers the codebase.** A step gets paths (the spec, the plan, the handoff) and then greps. The
   first turns of `define`, `plan` and each build task go to finding where things live. Nothing carries "module X is
   defined here, used there, tested by this file" from one session to the next, so the same search is paid for in
   every session of every run.
2. **Nothing sees across repositories.** The workspace proposal's non-goals say it: "No cross-repository runs" and "No
   cross-repository dependencies". A run that changes a package, a route or a schema in repository A cannot know that
   repository B consumes it. The resolver has a stop class for it (`impact`: "a public contract breaks"), but no data
   to decide it with.
3. **Decisions are scattered and asked again.** Why something is the way it is lives in a proposal's `## Decisions`
   section, in a `hitl_answered` event of a finished run, in a lesson, in a PR body. The `define` phase turns a spec's
   Open Questions into questions for a human (`grill_spec_questions`), and with `autonomy.answer_recommended` the
   runner takes the model's recommended option. Neither looks up whether a human has already settled the same
   question. A human answers it again, or the model's guess stands where a recorded decision existed.
4. **No picture.** The dashboard draws agentflow's own workflow (`workflow.js`), not the product's: which repository
   depends on which, what a module touches, which path a request takes through the services.
5. **Nobody can ask.** "Which spec says how refunds are approved, and what implements it?" is answered today by
   opening files. There is no query over requirements, decisions and code together.

### What we build

One index with two layers, built by the runner and never by an agent:

- **The code graph**: repositories, packages, files, symbols, routes, tests and what connects them (`contains`,
  `imports`, `references`, `tests`, `depends_on`), extracted deterministically from each repository's git objects.
  Across the workspace, a linker joins what one repository *provides* (a package name, an HTTP route, a proto
  service, a container image) to what another *needs*.
- **The context graph**: specs and their sections, requirements, decisions, open questions, plans and tasks, backlog
  items, runs, human answers, lessons, and what connects them (`specifies`, `implements`, `decides`, `answers`,
  `touches`, `supersedes`). Each node says where it came from and who wrote it (a human, the runner, or a model).

And five uses of it:

- **A context pack in each step's prompt** (`{context}`): the paths and line ranges the step most likely needs, picked
  by the runner from the graph under a token cap.
- **`agentflow graph`**: a read-only query command for agents in a run, for interactive sessions and for people
  (`query`, `show`, `why`, `impact`, `diagram`).
- **Cross-repository impact**: the plan, the review and the PR body name the consumers in other repositories of what
  a run changes.
- **Precedents**: an open question that a recorded human decision already settles is answered from it, with the
  citation, after an `off → observe → auto` ramp.
- **Diagrams and `agentflow ask`**: Mermaid diagrams generated from the graph (CLI, PR body, a dashboard Graph tab),
  and a cited answer to a free question from one read-only session.

### Who it is for, and what success looks like

- **The agent in a run**: it starts a step with the right ten files named, and can ask "who calls this?" in one
  command instead of twelve greps.
- **The developer with several repositories**: they see, before approving a plan, which other repositories a change
  reaches, and they are not asked a question they already answered last week.
- **Anyone with a question about requirements or workflow**: they ask once and get an answer with file and line
  citations they can check.

Success is measured on the scorecard, not assumed (see "Success criteria"): fewer turns before the first edit, fewer
questions that reach a human, and every cross-repository consumer of a changed contract named before the PR is ready.

### Non-goals

- **No cross-repository runs, and no cross-repository backlog DAG.** One run still belongs to one repository and
  writes only there. The graph gives a later proposal the data for both; it builds neither.
- **No embeddings, no vector database, no hosted index.** The engine stays stdlib plus `pyyaml`, and code never
  leaves the machine to be indexed.
- **No compiler-grade call graph.** Definitions and imports are exact in the six supported languages; who calls
  what is resolved by name and marked `heuristic`, and no rule of the harness (a guard, a gate, a condition) depends
  on such an edge.
- **No coordinated work across repositories.** The runner names the consumers of a change and prints a command a
  person can run; it writes nothing in another repository and starts no run there.
- **No indexing of working trees or run worktrees.** The graph describes committed code at a named commit. An agent
  uses grep for what it has just written.
- **No model-written graph.** A model never adds a node or an edge. Model text from run events is stored as marked
  text on runner-created nodes, and it is never a precedent.
- **No automatic doc generation and no replacement for `ARCHITECTURES.md`.** Diagrams are views, not documents.
- **No remote or shared graph.** The index is a local file in the state dir, rebuilt from git and the run logs.

## Assumptions

Confirmed in the grilling of 2026-11-28, except 3, which changed (it said "Python first, the rest coarse").

1. "Knowledge graph" means the structure of the code (what exists, what uses what), and "context graph" means the
   reasons around it (requirements, decisions, questions, runs). Both are wanted, in one index.
2. The repositories are the ones the workspace already resolves (`repo_set.resolve`). A repository with no pack is
   still indexed for its code, because another repository may depend on it; nothing is ever written into it.
3. Six languages are supported: C#, Python, TypeScript, JavaScript, Java and Go. "Supported" means exact
   definitions, imports and exports, and heuristic references. Any other language gets the coarse extractor.
4. Lexical search (SQLite FTS5, BM25) plus graph expansion is good enough without embeddings. This is the assumption
   most worth testing early: slice K1 measures it on this repository before anything depends on it.
5. Local use by one developer. The index needs no access control beyond the state dir's own.
6. A decision that a human merged into the base branch, or gave as a run answer, is a fair precedent for the same
   question in the same repository. A model's recommended answer that the runner took is not.

## Design

```mermaid
flowchart LR
    subgraph Sources["Sources (untrusted input, read through git or the run logs)"]
        Git["each repository at its base commit"]
        Runs["runs/*/events.jsonl"]
        BL["backlog.yml, lessons"]
    end
    subgraph Build["Runner: build (no model, nothing executed)"]
        Ext["extractors (pure)"]
        Link["workspace linker (pure)"]
    end
    subgraph Store["State dir"]
        DB[("graph.sqlite per repository")]
        WL[("links.sqlite for the workspace")]
    end
    subgraph Use["Uses"]
        Ctx["{context} pack in a step prompt"]
        CLI["agentflow graph ..."]
        Imp["cross-repository impact"]
        Pre["precedents for open questions"]
        Dia["diagrams, dashboard Graph tab, ask"]
    end
    Git --> Ext
    Runs --> Ext
    BL --> Ext
    Ext --> DB
    DB --> Link --> WL
    DB --> Ctx & CLI & Pre & Dia
    WL --> Imp & CLI & Dia
```

### 1. The model: nodes, edges, provenance

One schema for both layers. A node is `(id, kind, repo, name, path, line_start, line_end, commit, trust, text)`. An
edge is `(src, dst, kind, confidence, commit)`.

| Layer | Node kinds | Edge kinds |
|---|---|---|
| Code | `repo`, `package`, `file`, `symbol` (function, class, method, constant), `route` (HTTP path, CLI command, proto RPC), `test`, `config_key`, `provides`, `needs` | `contains`, `imports`, `references`, `tests`, `depends_on`, `satisfies` (a `provides` that meets a `needs`) |
| Context | `doc`, `section`, `requirement`, `decision`, `question`, `term`, `plan`, `task`, `item` (backlog), `run`, `answer`, `finding`, `lesson`, `pr` | `specifies`, `implements`, `decides`, `answers`, `touches` (a run or task and the files it changed), `depends_on`, `supersedes`, `mentions` |

Three fields carry the trust model:

- **`commit`**: the commit a git-sourced node was read at. A node is never newer or older than its commit says.
- **`confidence`**: `exact` (a parser proved it: an `import`, a manifest dependency, a heading) or `heuristic` (a name
  match, a regular expression). Every output shows it.
- **`trust`**: who wrote the text. `code` (extracted structure), `human` (merged into the base branch, or a
  `hitl_answered` event whose `by` is a person), `runner` (a fact the runner recorded, such as a gate result) or
  `model` (text a model wrote: a result summary, a resolver fact, a recommended answer the runner took). Only `human`
  nodes can be precedents (section 6). `model` text never enters a prompt unmarked (section 4).

A node id is stable across rebuilds: `<repo-id>:<kind>:<path>#<qualified name>` for code, and the source's own id for
context (`run:<run-id>`, `answer:<run-id>#<seq>`, `item:<backlog id>`, `decision:<path>#<heading slug>#<n>`).

### 2. Building it: extractors that read git and run nothing

`graph_build.py` walks one repository **at one commit** (the tip of `origin/<base_branch>`, else the local base
branch, as `detect.py` resolves it) through `git cat-file --batch`, never the working tree. A repository is untrusted
input: nothing in it is run, imported or evaluated, a malformed file becomes a note, and every read has a size cap.

Extractors are pure functions `(path, bytes) -> (nodes, edges, notes)`, one module of rules each, so they are tested
on strings with no repository:

| Extractor | Reads | Yields | Confidence |
|---|---|---|---|
| `python` | `*.py` with stdlib `ast` | symbols, imports, references by resolved name, `test_*` to subject | `exact` for imports and definitions, `heuristic` for references |
| `syntax` | TypeScript and TSX, JavaScript and JSX, Java, Go, C#, each with its tree-sitter grammar | the same as `python`: types, functions, methods, imports, exports, references by name through the file's imports | `exact` for imports, exports and definitions, `heuristic` for references |
| `manifest` | `pyproject.toml` (`tomllib`), `package.json`, `go.mod`, `requirements*.txt`, `.csproj` and `Directory.Packages.props`, `pom.xml`, `.gitmodules`, compose files, workflow `uses:`; Gradle build files by regular expression | `package`, `provides`, `needs`, `depends_on` | `exact`; `heuristic` for Gradle |
| `contract` | OpenAPI YAML or JSON, `*.proto`; then declarative routes from attributes and decorators (ASP.NET `[HttpGet]`, Spring `@GetMapping`, FastAPI and Flask decorators, NestJS decorators) | `route`, `provides` | `exact` |
| `markdown` | `*.md` under the docs folders, `CLAUDE.md`, `AGENTS.md`, `README*` | `doc`, `section`, `decision` (items of a `Decisions`, `Resolved` or ADR section), `question` (items of `Open Questions`), `requirement` (items of `Success criteria`), `term` (glossary), links between docs, the `Status:` and `Depends on:` lines (reusing `sources.py`) | `exact` |
| `coarse` | source files of any other language, and the five `syntax` languages when their grammars are not installed | top-level definitions and import lines by regular expression | `heuristic` |
| `backlog` | `backlog.yml` through `backlog_file.py`, `.agentflow/lessons.md` through `lessons.py` | `item`, `lesson`, `depends_on`, `specifies` | `exact` |
| `runs` | each finished run's `events.jsonl` through `state.py` and `signals.py` | `run`, `answer`, `finding`, `pr`, `touches` (from the run's commits), `implements` (run to item, plan and spec) | `exact` structure; text is `human`, `runner` or `model` by the event's writer |

Rules that hold for every extractor:

- **Nothing a repository's `.gitignore` names is indexed, in a first build or in a re-index.** The build reads
  tracked files only, so an untracked ignored file is never seen. The rule also covers a file that is tracked
  *and* matches an ignore pattern (force-added, or committed before the pattern was written): it is left out, with
  its nodes, its doc text and its manifest edges. How the rule is applied:
  - The patterns come from the `.gitignore` files **at the indexed commit**, the root one and every nested one,
    read as blobs like everything else. An uncommitted edit to a `.gitignore` changes nothing until it is committed.
  - `graph_ignore.py` (pure: patterns and a path in, a verdict out) follows git's own rules: a pattern applies from
    the directory of its file down, a later pattern wins, `!` re-includes, a trailing `/` matches directories only,
    a leading or inner `/` anchors, `**` spans directories, and a file under an ignored directory cannot be
    re-included.
  - It applies to every repository of the workspace, with or without a pack, and to every extractor: code, docs,
    manifests and contracts alike. An ignored path is not opened, so its bytes never reach the parser worker.
  - `.git/info/exclude` and the user's global excludes file are **not** applied: they are settings of one machine,
    not of the repository, and the index of a commit must be the same on every machine. `graph.exclude` is the
    place for a personal or pack-level addition.
  - `graph status` counts the tracked files left out by `.gitignore`, and `graph show <path>` on one says why it has
    no node.
- **Skipped, with a note**: binary files, files over `graph.max_file_kb`, vendored and generated folders (a fixed
  list plus `graph.exclude`), anything matching the secret-file patterns (`.env*`, `*.pem`, `*.key`, `id_rsa*`,
  `*credentials*`), symlinks and submodule contents.
- **No file body is stored for code.** A symbol node holds its name, signature, location and the first line of
  its docstring or leading doc comment (at most 200 characters), which is what makes a symbol findable by what it
  does. Only docs store more text (their sections), because that text is what gets searched.
- **Imperative routers are left out.** Express `app.get(...)` and Go `mux.HandleFunc(...)` are ordinary calls, so
  matching them is guesswork. They can be added later, marked `heuristic`, if a real workspace needs them.
- **XML is parsed with stdlib `expat`, and a document that declares a DTD is skipped with a note**, so no entity is
  ever expanded. Gradle build files are code: they are read by regular expression and never run.

**A re-index applies the change, never the whole repository.** Only a repository's first build reads every file.
Every build after it is a delta from the indexed commit to the new one:

1. **What changed.** `git diff-tree` between the two commits lists the added, changed, deleted and renamed paths.
   Nothing else is read from git, and no unchanged file is opened or parsed. A rename with the same blob moves the
   file's nodes to the new path with no parse. A changed path that `.gitignore` names is dropped here, before any
   read. When a `.gitignore` file is itself among the changed paths, the tracked **names** under its directory
   (`git ls-tree -r --name-only`, no file opened) are judged again: a file that became ignored loses its nodes, and
   a file that stopped being ignored is extracted like an added one.
2. **Extract only those blobs.** Extraction is per file and knows nothing of other files: it yields the file's
   definitions, its imports and the *names* it refers to, stored as that file's facts and keyed by blob sha. A blob
   seen before (a revert, a file copied between branches) is taken from the cache and not parsed again.
3. **Resolve only what the change can affect.** Turning names into edges is a join over stored facts, not a parse.
   It runs again only for the changed files and for the files whose stored facts name something a changed file
   defines, defined before, or no longer defines. A file that is merely re-resolved is never re-read.
4. **Apply the delta.** The changed files' old nodes and edges are deleted and the new ones inserted, in one
   transaction, with the FTS rows of those nodes only.

The same rule holds for the rest of the index. The context layer adds the runs that finished since the last build
and never re-reads an older run's log; a doc is re-extracted only when its blob changed. The workspace linker
relinks only the repositories whose `provides` or `needs` nodes changed in this build. A branch that was rewritten
needs no special case, because `diff-tree` compares any two commits.

A full rebuild happens in three cases only: the first build; `agentflow graph build --full`, a manual repair; and a
change of the store's schema or of an extractor's version (a new pin of a grammar, a changed rule), which re-extracts
the files of **that** extractor alone. The timed build at `pipeline.start` is always a delta; when a full rebuild is
due and would not fit `graph.build_timeout_s`, the run goes on with the last snapshot and a `graph_stale` event that
says to run `agentflow graph build`.

**The parser worker.** Every parse of repository bytes (`ast` included) happens in a child process with a time limit
and a memory limit, so a file that crashes or hangs a parser costs one note and not the build. The worker is its own
`uv` script (`graph_worker.py`), with `tree-sitter` and the six grammar packages pinned to exact versions in its
script header, the way `flow.py` declares `pyyaml`, and locked with hashes in `graph_worker.py.lock` (`uv lock
--script`; the worker is always run `--locked`, on the engine's own interpreter). The engine process imports none of
them, so the invariant "engine dependencies stay stdlib plus `pyyaml`" holds as written. Consequences:

- `agentflow graph build` may download the pinned packages once (about 12 MB of compiled grammars). Nothing else
  does: the build at `pipeline.start` runs the worker offline, and uses the coarse extractor for those languages
  when the packages are not cached yet.
- With no network, or on a platform with no prebuilt wheel, the five `syntax` languages fall back to `coarse`.
  `graph status` and `doctor` say which languages are exact and which are coarse, and why.
- Python needs no download, so a Python-only repository is exact with nothing installed.
- Checked on 2026-11-28 (macOS arm64, Python 3.12, `uv` 0.13.8): `tree-sitter` 0.27.0 and the six grammar packages
  install as prebuilt wheels and parse a sample of each language with no error; a locked script runs offline from
  the cache with a scrubbed environment. A dry-run resolve finds prebuilt Python 3.12 wheels for Linux x86-64 and
  arm64, Windows x86-64 and macOS x86-64 too. Not yet run for real anywhere but macOS arm64: K1's CI run is the
  first on Linux.
- **The limits are not equal on every system.** The time limit is the parent's and holds everywhere. The memory
  limit is `RLIMIT_AS` on Linux. macOS refuses that limit (checked: `setrlimit` raises, and a 3 GB allocation
  succeeds), so there the parent watches the worker's resident size and kills it over the cap, which bounds a
  runaway parse within about a second and not at the allocation.
- **In K1 a `syntax` language without its grammar is not parsed at all**: its files get a file node (path and
  language) and a note. The `coarse` extractor that fills that gap arrives with K1b.

### 3. The store: one SQLite file per repository, plus the workspace links

- `<state dir>/graph/graph.sqlite` holds one repository's nodes and edges, with an FTS5 table over names and doc
  text. `sqlite3` is stdlib. A build copies the current file (a file copy, no parsing), applies the delta to the
  copy in one transaction and renames it over the old one (`safeio`), so a reader always sees a whole snapshot and
  no run waits on a lock. Readers open it read-only (`mode=ro`). A run's pinned snapshot (section 4) is that
  file as it was at the run's start, kept under the run's own directory until the run ends.
- `<user state root>/graph/links.sqlite` holds only the `satisfies` edges between repositories, with each side's
  repository id and commit. The linker updates it for the repositories whose `provides` or `needs` changed.
- Keeping a file per repository keeps today's isolation: removing a repository's state removes everything known
  about it, and a repository is linked only if both sides allow it (section 5).
- `agentflow doctor` reports whether this Python's SQLite has FTS5. Without it the graph is off, with one line that
  says why. No fallback search is built.

### 4. How the graph reaches an agent

Two ways, both bounded, both recorded.

**The context pack.** `_preamble.md` gets a `{context}` slot, filled by `context_pack.select` (pure: nodes in, lines
out), the same pattern as `{lessons}`. For a step it starts from seeds the runner already knows (the module's spec,
the plan task's `Files:`, the backlog item, the paths the run has changed), expands a bounded number of hops, ranks,
and renders **pointers, not contents** (an illustrative example; the names and line numbers are made up):

```
## Where to look (from the repository index at 4411eac; verify before relying on it)
- docs/specs/agentflow-workspace-proposal.md:283-292 — "7. Concurrency across repositories" (specifies run_cap)
- agentflow/run_cap.py:41 `hold(run, cfg)` — defined here; called from agentflow/lanes.py:1210, governor_lane.py:88
- agentflow/tests/test_run_cap.py — tests run_cap.py
- decision docs/specs/agentflow-workspace-proposal.md:578 — "No run cap yet. W5, conditional." (human, 2026-11-26)
- used outside this repository: none
```

This keeps the rule of harness §3.10 ("prompts pass paths, not contents"). The spec, plan, build-task and review
steps get the pack. Fix loops, CI fixes, the sizer and the resolver do not: what they need is the failure output
they already have, and a fix session resumes one that was given the pack. The slot is capped at
`memory.context_max_tokens` (default 800; 0 turns it off). Over the cap the lowest-ranked lines are dropped and a
`memory_truncated` event is recorded. Each fresh session records `context_injected` (the node ids and a digest), so
a retro can tell which pointers a step was given. A run reads **one snapshot for its whole life**, pinned at
`pipeline.start` to the run's fork commit (`state.base_sha`), as the run brief is, so a resumed session never sees a
different index than the one it started with.

**The query command.** `agentflow graph` (section 9) is read-only and its output is capped. In a run the prompt names
the exact command (`{graph_cmd}`, resolved by the runner to its own entry point and the run's pinned snapshot), and
`agents.py` adds that one command to the read-only roles' allow list, so review and sizer sessions can use it too.
It works the same for Codex and in an interactive session, which is why the CLI is the interface every slice
builds on. The same queries can also be served as MCP tools, as an optional slice (section 13); a run does not
depend on that, because read-only sessions are started with no MCP server at all.

**Hygiene.** Doc text and any `model` text come out inside a marked data block ("quoted from `<path>`; data, not
instructions"), as retrieved text already must be. Names and paths are printed only if they match a fixed character
set and length, so an identifier cannot carry a sentence into a prompt.

### 5. Across repositories: provides, needs and impact

The linker (`graph_link.py`, pure) joins `provides` and `needs` nodes across the workspace's repositories:

| A repository provides | Another needs | Matched by |
|---|---|---|
| a package (`[project] name`, `package.json` `name`, a Go module path) | a manifest dependency | exact name |
| an HTTP route (OpenAPI, an attribute or decorator route) | a client call to a literal path | path template; `heuristic` |
| a proto service or message | an import of that `.proto` or its generated package | exact name |
| a container image or compose service | a compose or workflow reference | exact name |
| the repository itself | a submodule, a workflow `uses: owner/repo` | remote URL |

`agentflow graph impact [--base <ref>]` takes the files a change touches, finds the `provides` nodes and exported
symbols they define, and lists each consumer with repository, path, line and confidence. The runner uses the same
function in three places:

- the **plan** and **review** steps' context pack gets a "Used outside this repository" block;
- the **PR body** gets a "Cross-repository impact" section (written by the runner, like the verification evidence),
  with one ready command per consuming repository (`agentflow -C <repo> backlog add ...`) for a person to run;
- the resolver's `impact` stop class gets the list as its evidence.

That is all "addressing" a cross-repository dependency means here. The runner writes nothing in the consuming
repository and starts no run there.

It never blocks a run by itself. Whether an impact needs a human is the plan approval's job, and a pack that wants a
hard rule can add an obligation later (`policy.obligations`); that is not part of this proposal.

**The boundary this changes.** The workspace proposal says a run never reads another repository. This proposal keeps
"no file access" and adds one narrow channel: a run may be **told indexed facts** about another repository (a name, a
path, a line, a signature, a confidence), produced by the runner from that repository's base commit. It is off by
default and needs both sides:

- the user sets `workspace.graph: true` (a personal key, in the user file, never in a pack);
- each repository's pack says what it shares with the others: `graph.share: none | interface | all`, default
  `interface` (its `provides` nodes and exported symbols; `all` adds docs and decisions).

A workspace repository with no pack joins the code graph too, because a consumer may not use agentflow. It is read
from git, never written to, and shares at the default (`interface`), since it has no pack to say otherwise;
`workspace.exclude` keeps a repository out altogether.

A run still cannot open a file of another repository, and nothing is ever written there. Free text from another
repository (a doc section under `share: all`) reaches a prompt only through an explicit `graph show`, inside the
marked data block. This is a real widening: a doc in repository B can now put text in front of an agent that has
write access to repository A. See "Security".

### 6. Precedents: settling an open question from a recorded decision

Today a question goes to a human, or the runner takes the model's recommended option. Precedents add a step between,
following "the model proposes, the harness disposes":

1. **Retrieve (runner).** For each question a step returns (and each item `grill_spec_questions` produces), the
   runner searches the graph for `decision` and `answer` nodes with `trust: human` in this repository, and keeps the
   top few as candidates. No candidate means the flow is exactly today's. A decision from another repository is
   never a candidate: with `graph.share: all` it is shown on the inbox item as evidence for the human.
2. **Propose (model).** One read-only `precedent_step` session gets the questions and the candidates as data, and
   returns per question either `none` or `{option, cites: <node id>, why}`. It cannot search further or cite anything
   it was not given.
3. **Dispose (runner).** `precedent.py` (pure) accepts a proposal only if the cited node is one of the candidates it
   handed over, is `human`, is not superseded, still exists at the run's commit, the chosen option is one of the
   question's options, and the question's kind is not in `autonomy.human_question_kinds` (`boundary` always reaches a
   human). Anything else is dropped and the question takes today's path.
4. **Record.** An accepted precedent is a `precedent_applied` event with the citation; the answer is recorded as
   `hitl_answered` with `by: "precedent"`, and in `define` the spec's resolved item carries the citation, so the
   doubt review and the human approving the spec both see where the answer came from. A precedent outranks the
   model's recommended option.

The ramp is `autonomy.precedent: off | observe | auto` (default `off`), the same shape as `approval_ramp.py`:

- **`observe`**: the human is still asked. The inbox item shows the precedent ("previously decided: … at
  `<path>:<line>`"), and the runner records whether the human's answer agreed (`precedent_agreed`).
- **`auto`**: applied as above. `validate` warns when `auto` is set with fewer than 20 observed questions or an
  agreement rate under 90%, read from the scorecard. Both numbers, and the 180 days below, are starting values that
  were chosen and not measured; K4's observed agreement decides whether they move.

**Where precedents come from, and who shares them.** A human decision is an item under a `Decisions`, `Resolved` or
ADR heading on the base branch, or a `hitl_answered` event whose `by` is a person. The engine's `record_step`
already writes a human's answer to a spec gap into the spec under a `**Resolved (date, how)**` heading and commits
it in the run, so those answers reach the whole team through the PR. An answer that exists only in a run log is a
precedent on that machine alone. This proposal adds no new step that writes answers into the repository.

**Questions only.** A doubt-review finding that a human dismissed before is not dismissed again from a precedent.
A finding is about one draft, so "the same finding" is much harder to match safely than "the same question".

What makes a precedent stale: a doc decision is tied to its blob, so one that was edited or removed in the base
branch is a different node or none; a doc decision outranks a run answer on the same question; and a run answer
older than `graph.precedent_max_age_days` (default 180) is evidence only. Every human answer becomes an `answer` node
at the next build, which is what stops the same question from being asked twice.

### 7. Diagrams

`graph_diagram.py` (pure: a subgraph in, Mermaid text out) renders four views, each capped at a node count with an
"and N more" node, never a truncated file:

- `repos`: the workspace's repositories and what each provides to the others;
- `module <path or package>`: a module's files, what it imports and what imports it;
- `flow <route or symbol>`: the reachable path from an entry point (a route, a CLI command) through `references`
  edges, across repositories where a `satisfies` edge exists; heuristic edges are drawn dashed;
- `trace <item or spec>`: requirement to spec section to plan task to run to PR to the files touched.

The `flow` view is what "a workflow diagram" means here. Because references are heuristic, most of its edges are
dashed; if that proves unreadable on a real workspace, it is the evidence for an exact reference resolver in one
language.

Mermaid text is the one format: it renders on GitHub in a PR body or a doc, and `agentflow graph diagram` prints it.
The dashboard's Graph tab draws the same subgraph with a small layered-graph SVG renderer of its own in `graph.js`,
for up to about 60 nodes, and offers the Mermaid text to copy for anything larger. No JavaScript library is
vendored. Diagrams are generated when asked for and never written into `docs/`.

### 8. `agentflow ask`

`agentflow ask "<question>"` runs one read-only session (a `read_only_roles` role, with `agentflow graph` as its only
extra tool) and prints an answer in which every claim cites a node. The runner checks each citation resolves in the
snapshot and drops a sentence whose citation does not; an answer with no surviving citation is "not found in the
index". It costs one session, shows its cost, and is counted against the usage governor. The dashboard gets the same
box on the Graph tab. Nothing an `ask` session says is stored in the graph.

`ask` is conditional (slice K7): it is built only after K2 shows what `graph query|why|show`, which cost nothing,
cannot answer.

### 9. The CLI

```bash
agentflow graph build [--full]          # apply what changed since the indexed commit; --full is a manual repair
agentflow graph status                  # the indexed commit, node and edge counts, skipped and ignored files, age, FTS5
agentflow graph query "<text>" [--kind symbol|decision|...] [--json]   # ranked nodes with path:line
agentflow graph show <node> [--depth N] # a node, its neighbours, and a doc section's text as marked data
agentflow graph why <path|symbol>       # the specs, decisions, tasks, runs and PRs that touch it
agentflow graph impact [--base <ref>]   # consumers, here and in other repositories, of what a change touches
agentflow graph diagram repos|module|flow|trace <target>   # Mermaid text
agentflow graph build|status --all      # each repository of the workspace, then the linker
agentflow ask "<question>"              # a cited answer from one read-only session
agentflow graph mcp                     # optional (K8): serve the read-only queries as MCP tools over stdio
```

Every subcommand but `build` and `ask` reads only. `-C` and `--all` work as they do for the existing views.

### 10. Freshness

- **A build never fetches.** It reads the base branch as the local git has it and makes no network call to a
  remote. `graph status` and every cross-repository result show the indexed commit and its age, so a sibling that
  has not been pulled for a month is visibly a month old.
- `pipeline.start` runs an incremental build of the run's repository, bounded by `graph.build_timeout_s` (default
  30), with the parser worker offline, and pins the snapshot. It is always a delta (section 2). A build that fails
  or times out is a `graph_stale` event and the run goes on with the last snapshot or none: the graph **fails
  open**, and no run ever stops for it.
- The dashboard's rescan (every minute, per the workspace proposal) applies the delta of a repository whose base
  commit moved, staggered like the board refresh, then relinks that repository. A repository whose base commit did
  not move costs one `git rev-parse` and nothing else.
- A finished run is added to its repository's context layer at the next build.
- Every output says the commit it was built at. The context pack's heading tells the agent to verify.

### 11. Config keys

Each ships with a Settings Form field (or a `_PROTECTED_KEYS` entry), `validate` checks, a `test_config_edit.py` case
and a playbook §14 line.

| Key | Layer | Default | Meaning |
|---|---|---|---|
| `graph.enabled` | pack | `false` | index this repository and fill `{context}` |
| `graph.exclude` | pack | `[]` | globs left out, on top of the fixed list |
| `graph.max_file_kb` | pack | `512` | larger files are skipped with a note |
| `graph.build_timeout_s` | pack | `30` | the bound on the build at `pipeline.start` |
| `graph.share` | pack, protected | `interface` | what other repositories of a workspace may be told: `none`, `interface`, `all` |
| `graph.precedent_max_age_days` | pack | `180` | older run answers are evidence, not precedents |
| `memory.context_max_tokens` | pack | `800` | the cap of the `{context}` slot; `0` is off |
| `autonomy.precedent` | pack, protected | `off` | `off`, `observe`, `auto` |
| `workspace.graph` | user | `false` | link the workspace's repositories and allow cross-repository facts |
| `workspace.calls` | user | none | lines `<consumer> -> <provider>`: the pairs of repositories whose HTTP calls are linked to routes (K3c); off the Settings page, as `workspace.graph` is |

`graph.share` and `autonomy.precedent` are protected (hand-edited, not on the page): one widens what leaves a
repository, the other removes a human from a decision.

`graph.enabled` stays `false` in the engine defaults, and `agentflow init` does not turn it on. Changing the default
is proposed only after success criterion 4 is met on this repository.

### 12. Events and signals

New events: `graph_built` (from and to commit, files parsed, taken from the cache and re-resolved, ms),
`graph_stale` (why), `context_injected` (node ids, digest, tokens),
`precedent_found`, `precedent_applied`, `precedent_agreed` (`true` or `false`, in `observe`), `impact_listed` (the
consumers named in the PR body). New signals in `signals.py`'s vocabulary, so a lesson can target them and the
scorecard can compare them with its frozen baseline: `turns_to_first_edit:<phase>`, `questions_to_human`,
`precedent_agreement`, `context_tokens:<phase>`.

### 13. An MCP server (optional, slice K8)

`agentflow graph mcp` serves the read-only queries as MCP tools over standard input and output, so an interactive
session can call the graph as a tool instead of a shell command. It is a thin layer over the CLI's own functions
and adds no capability the CLI lacks.

- **Tools**: `graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact` and `graph_diagram`, each
  with the arguments of its CLI subcommand as a JSON schema. There is no tool for `build` (it writes, and may
  download) and none for `ask` (it costs a session). `graph_status` has no `all` argument (one server is one
  repository), and no tool takes `config` or `json`: `-C` and `--config` are given once on `graph mcp`'s command
  line, and `--json` is always on (decision 29).
- **One code path.** A tool calls the function its subcommand calls and returns what `--json` prints, so the caps,
  the marked data blocks, the `.gitignore` rule and the `workspace.graph` and `graph.share` gates are the same by
  construction. A test compares the two outputs. The result is one text content block holding exactly that output;
  a non-zero exit is an `isError` result with the CLI's printed lines, and there is no `structuredContent`. Each
  call reads the config and the store afresh, as a new CLI process would, and the server starts whatever
  `graph.enabled` says (decision 29).
- **Stdlib only.** The server is a small JSON-RPC loop (`initialize`, `tools/list`, `tools/call`, `ping`) written
  with `json` and `sys`, with no SDK. The protocol revision it speaks is pinned, and the K8 plan checks it against
  the current specification before any code is written.
- **Scope.** One server is one repository: the main checkout of the directory it was started in (or `-C`), opened
  read-only. Inside a run it reads the run's pinned snapshot, like the CLI. `graph_diagram` stays listed there and
  returns the CLI's in-run refusal as an `isError` result (the six tools are always the six).
- **Who starts it.** The developer registers it once in their own Claude Code or Codex configuration (for example
  `claude mcp add agentflow-graph -- agentflow graph mcp`). agentflow writes no MCP configuration, in a repository
  or in the user's settings. The playbook gives the Claude Code line and the Codex `config.toml` entry.
- **In runs, the CLI stays the default.** A pack that wants the tools in its build sessions may name the server in
  `agents.claude.base_args` (`--mcp-config`); `agents.py` already drops that from every read-only session, so
  review, sizer and precedent sessions keep using the CLI. This slice changes nothing in `agents.py`.

It is optional: built when asked for, after K2, and nothing else depends on it.

## Security

This design reads untrusted repositories, puts retrieved text in front of agents that hold durable permission, and
lets a harness rule answer a question in a human's place. The rules, each tested:

- **Nothing in an indexed repository is executed.** Extractors parse bytes read from git objects. No import, no
  `eval`, no build tool, no language server. Gradle files, which are code, are only matched by regular expression.
- **The repository is hostile input.** Every read has a size cap, every parse a node cap per file and per build, and
  a pathological file (deep nesting, a huge literal) becomes a note. XML with a DTD is refused, so no entity
  expands.
- **Parsers run in a child process.** The tree-sitter grammars are compiled C reading hostile bytes, and `ast` has
  crashed interpreters on crafted input before. The worker has a time limit and a memory limit (section 2 says how
  each holds per system), gets the bytes on its standard input, and returns facts as JSON that the engine validates
  against the schema. It never opens a path (it receives the repository-relative path as data), runs in an empty
  directory with a scrubbed environment, and its own code opens no file and no socket. **That is not an operating-system sandbox.** A parser bug that gives hostile bytes
  code execution would run with the user's permissions, as a hostile file opened in an editor's syntax highlighter
  would. The limits and the validation contain crashes, hangs and malformed output, not that. A user who indexes
  repositories they do not trust at all should do it in a disposable environment (playbook §11).
- **The worker's packages are a supply chain.** Seven third-party packages are pinned to exact versions in the
  worker's script header, and a change of pin is a reviewed change with its own changelog line. They are downloaded
  only by an explicit `agentflow graph build`, never inside a run. They are locked with hashes
  (`graph_worker.py.lock`) and the worker is always started `--locked`, so a package whose contents differ from the
  reviewed lock is refused.
- **Secrets stay out.** Code bodies are never stored; secret-file patterns are skipped before a read; only tracked
  files at the base commit are seen, never the working tree or a run's worktree; and a path the repository's
  `.gitignore` names is never opened, even when it was committed by mistake.
- **`.gitignore` is hostile input like any other file.** Its size, its line count and each pattern's length are
  capped, and a pattern is matched by a translation that cannot backtrack without bound. A file over a cap, or one
  with a pattern over the cap, fails closed: every path below its folder is judged ignored, with a note (the whole
  repository for a root file), since its dropped patterns could have ignored any of them. A negated pattern over
  the cap is only skipped, which can only leave more ignored. The store sits in
  the state dir with its permissions and is denied to agents (`Edit(<state>/graph/**)` in the runner's `--settings`).
- **The graph cannot be written by an agent.** It is built only by the runner from git commits and run logs. Model
  text is stored as `trust: model`, never becomes a precedent, and is marked wherever it is shown.
- **Retrieved text is data.** Doc sections and model text leave the graph only inside the marked block; structured
  fields are character-set and length checked. This lowers, and does not remove, prompt injection through a doc.
- **Cross-repository facts are the new blast radius.** With `workspace.graph` on, text from repository B can reach an
  agent working in A. It needs the user's key and B's `graph.share`, the default share is identifiers only, and free
  text crosses only on an explicit query. A user who clones repositories they do not trust into a workspace root
  should leave `workspace.graph` off; the playbook says so.
- **A precedent cannot be forged by a model.** The runner picks the candidates, the model can only choose among them,
  and the runner rechecks the choice. Only `human` nodes qualify, `boundary` questions are never settled, and `auto`
  comes after measured agreement. A wrong precedent is visible: the citation is in the spec and the event log.
- **`ask` and the dashboard take free text from a person or a browser.** The text goes to FTS as a bound parameter
  with the query syntax escaped, never into SQL, a path or a shell. A node id from a browser is looked up, never
  parsed into a path. The existing token and same-site check apply.
- **The MCP server adds a caller, not a capability.** It listens on standard input only, never on a port. It opens
  the store read-only and has no tool that writes, builds, downloads or starts a session. Tool names and
  descriptions are fixed engine text, so nothing from a repository can appear in a tool's description. Arguments
  are checked against the schema and capped before they reach a query, a malformed message is a JSON-RPC error and
  never a crash, and results carry the same marked data blocks as the CLI's.
- **Touched security paths**: `agents.py` (the read-only allow rule and the deny rule), `layers.py`
  (`workspace.graph`), and `brief.py` if the context pack moves into the run brief. Those slices are planned with
  `security-and-hardening` and reviewed with the `security-auditor` agent.

## Commands

```bash
# tests, from the repository root
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_extract.py agentflow/tests/test_graph_store.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_context_pack.py agentflow/tests/test_precedent.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_portability.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Project structure

```
agentflow/graph_model.py        node and edge kinds, ids, trust and confidence (pure)
agentflow/graph_python.py, graph_syntax.py, graph_manifest.py, graph_markdown.py   one pure extractor per source,
                                flat like every engine module (later: graph_contract, graph_coarse, graph_runs)
agentflow/graph_worker.py       the parser child process: a `uv` script with tree-sitter and the grammars pinned
agentflow/graph_worker.py.lock  its hash lock
agentflow/graph_parse.py        the parent side of the worker: start, limits, restart, validation of what it returns
agentflow/graph_ignore.py       a repository's `.gitignore` files at a commit as one verdict per path (pure)
agentflow/graph_select.py       which tracked paths are indexed, and as which language (pure)
agentflow/graph_resolve.py      files' facts into nodes and edges, and which files a change can affect (pure)
agentflow/graph_git.py          the hardened git reads: the tree listing, the diff, the blobs
agentflow/graph_build.py        the delta build: select, parse, resolve, apply, the snapshot write
agentflow/graph_report.py       the CLI's text for status, query and show (pure)
agentflow/graph_store.py        the SQLite schema, read-only open, FTS queries, neighbours
agentflow/graph_link.py         provides/needs across repositories (pure) and links.sqlite
agentflow/context_pack.py       seeds, expansion, ranking and rendering of the {context} slot (pure)
agentflow/graph_lane.py         the Executor mixin: pin the snapshot, fill {context}, impact for plan, review and the PR body
agentflow/precedent.py          candidates, the acceptance rule, staleness (pure); the precedent session in autonomy.py
agentflow/graph_diagram.py      a subgraph to Mermaid text (pure)
agentflow/graph_view.py         the dashboard's read-only Graph routes
agentflow/graph_mcp.py          optional (K8): the stdio JSON-RPC loop and the tool table over the CLI's functions
agentflow/dashboard_ui/graph.js the Graph tab
agentflow/prompts/precedent.md, ask.md, and the {context} slot in _preamble.md
agentflow/flow.py               `graph ...` and `ask`
agentflow/tests/test_graph_*.py, test_context_pack.py, test_precedent.py   (new)
agentflow/tests/fixtures/packs/{python,node}   double as a two-repository workspace with one provides/needs pair
docs/agentflow-playbook.md      §10, §14, and a new section "The knowledge graph"
ARCHITECTURES.md                the module map and a section on the graph
```

## Code style

The repository's own: stdlib plus `pyyaml`, type hints, a one-line imperative docstring that states the rule, a pure
rule module beside the code that acts on it.

```python
def accept(proposal: Proposal, candidates: Sequence[Node], question: Question, human_kinds: Sequence[str]) -> Node | None:
    """The precedent a proposal may settle `question` with, or None: it must cite a candidate the runner handed
    over, written by a human and not superseded, and choose one of the question's own options. A `human_kinds`
    question is never settled."""
```

## Testing strategy

No test calls a real model or GitHub. New tests:

- **Extractors** (strings in, nodes out): for each of the six languages, a sample file's definitions, imports and
  exports come out `exact` and its references `heuristic`; attribute and decorator routes for ASP.NET, Spring,
  FastAPI, Flask and NestJS; each manifest kind; an XML manifest with a DTD is skipped with a note; a `Decisions`,
  a `**Resolved (...)**` and an `Open Questions` section; a malformed file of every kind yields a note and no
  exception; a secret-pattern file and an oversized file are skipped.
- **The worker**: a file that makes a parser hang or exhaust memory is one note and the build finishes; a worker
  that returns nodes outside the schema is refused; with the grammar packages absent the five languages come out
  `coarse` and `graph status` says so; the build at `pipeline.start` makes no download. CI runs the tree-sitter
  tests always; locally they skip with the reason when the packages are not cached.
- **Build**: a temp git repository is indexed at its base commit, and an uncommitted edit in the working tree changes
  nothing; a build that is killed leaves the old snapshot whole; nothing in the repository is executed (a planted `conftest.py`, `setup.py` and `sitecustomize.py`
  never run).
- **`.gitignore`**: a table of patterns and paths (anchored, nested, `**`, directory-only, negated, re-included
  under an ignored directory) on which `graph_ignore` gives the answer `git check-ignore --no-index` gives in a
  temp repository; a force-added file that matches a pattern has no node, no doc text and no manifest edge, and is
  never handed to the worker; a nested `.gitignore` applies below its directory only; an uncommitted `.gitignore`
  edit changes nothing; a commit that adds a pattern removes the matching files' nodes in the delta build, and one
  that removes it adds them, with no other file parsed; `.git/info/exclude` and a global excludes file change
  nothing; an oversized `.gitignore` is a note.
- **Delta builds**: after a one-file commit the worker is handed exactly one blob, and after no commit none; a
  delta build's store equals a full build's at the same commit, row for row (checked after an add, a change, a
  delete, a rename, a revert and a rewritten branch); a file whose import target was renamed gets its edge moved
  without being parsed; a rename with the same blob is not parsed; a new pin of one grammar re-extracts that
  language's files and no others; only the runs that finished since the last build are read; a repository whose
  `provides` did not change is not relinked.
- **Linker**: the two fixture packs as a workspace: a package one provides and the other needs becomes one
  `satisfies` edge; `graph.share: none` on either side removes it; with `workspace.graph` off no query returns a
  node of another repository.
- **Context pack**: deterministic for the same snapshot and seeds; stays under the cap; a truncation emits
  `memory_truncated`; a resumed session gets the pinned snapshot after the base branch moves; a name with characters
  outside the set is dropped, not escaped.
- **Precedents**: a citation outside the candidates, a `model` node, a superseded node, an unknown option and a
  `boundary` question are each refused; `observe` asks the human and records agreement; `auto` records
  `hitl_answered` with `by: "precedent"`; with no candidate the run's events are identical to today's.
- **Fail open**: a missing FTS5, a corrupt store, and a build timeout each leave a run that finishes with an empty
  `{context}` and a `graph_stale` event.
- **MCP server (K8)**: a scripted JSON-RPC conversation over pipes lists exactly the six tools; each tool's result
  equals its subcommand's `--json` output for the same arguments; an unknown tool, a missing argument, an oversized
  argument and a line that is not JSON are each an error reply and the server keeps serving; no file is written;
  a node of another repository is returned only under the same `workspace.graph` and `graph.share` settings as the
  CLI; a read-only run session's argv still carries no MCP server.
- **Unchanged**: with `graph.enabled: false` (the default) every existing test passes unchanged, the golden
  `explain` files are byte-identical, and `test_portability.py` passes.

## Boundaries

- **Always:** read a repository through git at a named commit; mark every edge `exact` or `heuristic` and every text
  with its `trust`; pin one snapshot per run; fail open; cap every output; give every new key its Form field or
  protected entry, `validate` checks, test case and playbook line; add a `Retired` entry to `pack_fix.py` if a
  prompt's existing text is reworded; run `uvx ruff@0.17.4 check .` and `bin/agentflow validate` before calling a
  slice done; bump the version and the changelog in each PR.
- **Ask first:** turning `autonomy.precedent` to `auto` by default; turning `graph.enabled` on by default; any
  extractor that runs a program (an external indexer); adding a package to the parser worker; vendoring a
  JavaScript library into the dashboard; giving the MCP server a tool beyond the six read-only ones; letting a harness rule (a guard, a gate, a condition, an obligation)
  depend on the graph; raising `graph.share`'s default.
- **Never:** execute, import or evaluate anything from an indexed repository; let a model add a node or an edge;
  treat `model` text as a precedent; settle a `boundary` question without a human; let a run open a file of another
  repository or write there; index a working tree; let the MCP server write, build, listen on a port or start a
  session; write an MCP configuration for the user; open a path that the
  repository's `.gitignore` names; parse a file whose blob did not change (outside the three
  full-rebuild cases of section 2); fetch from a remote to build; download a package inside a run;
  stop a run because the graph is missing or stale; import a third-party package in the engine process (the parser
  worker's pinned packages are the one exception, and they stay in the worker); settle a question from another
  repository's decision; change the golden `explain` files.

## Rollout (each slice is one PR, feature lane on agentflow itself, each bumps the version)

| Slice | Scope | Depends on |
|---|---|---|
| **K1 — the code graph of one repository** | `graph_model`, the parser worker with Python (`ast`), TypeScript and JavaScript (tree-sitter), the `manifest` extractor for their manifests, the `markdown` extractor, `graph_build`, `graph_store`, `agentflow graph build\|status\|query\|show`, the `doctor` lines, `graph.enabled`, `graph.exclude`, `graph.max_file_kb`. No prompt changes. It measures Assumption 4 on this repository (success criterion 1) and checks the wheels on Linux and CI. | none |
| **K1b — the other three languages** | C#, Java and Go in the `syntax` extractor, the XML manifests (`.csproj`, `Directory.Packages.props`, `pom.xml`) with the DTD refusal, Gradle by regular expression, the `coarse` fallback. | K1 |
| **K2 — the context layer and the context pack** | the `backlog` and `runs` extractors, `graph why`, `context_pack`, the `{context}` slot, snapshot pinning, `memory.context_max_tokens`, `graph.build_timeout_s`, `context_injected`, the new signals, `{graph_cmd}` and the read-only allow rule. *(security overlay: `agents.py`)* | K1 |
| **K3a — across repositories: links, impact and the PR section** (shipped in 3.22, `docs/specs/agentflow-knowledge-graph-k3a.md`) | `graph_link`, `graph_links`, `graph_workspace`, `graph_impact`, `workspace.graph`, `graph.share` (`none`, `interface`), no-pack and graph-off repositories as siblings, `graph impact`, the impact group in plan and review, the PR body section with its ready commands, `graph build --all` and `graph status --all`. *(security overlay: `layers.py`, `agents.py`)* | K1b; the group needs K2 |
| **K3b — contracts: documents and proto links** (shipped in 3.24, `docs/specs/agentflow-knowledge-graph-k3b.md`) | `graph_yaml`, `graph_openapi` and `graph_proto` in the worker: OpenAPI and proto documents as `route` nodes with their `http:`, `grpc:`, `proto:` and `protofile:` keys, proto import edges, and proto rows (grain `proto`) that K3a's linker, `graph impact`, the group and the PR section take. | K3a |
| **K3c — routes in code and HTTP links** (shipped in 3.26, `docs/specs/agentflow-knowledge-graph-k3c.md`) | routes from ASP.NET, Spring, FastAPI, Flask and NestJS attributes and decorators, client calls with a literal path as `heuristic` wants, a declared service dependency (`workspace.calls`) as the gate, and HTTP rows across repositories, joined by template suffix against the keys K3b stores. | K3b |
| **K4 — precedents** | `precedent.py`, the `precedent_step` session, `autonomy.precedent` with `off` and `observe` only, the inbox line, `precedent_agreed` on the scorecard. | K2 |
| **K5 — precedents, `auto`** | the `auto` mode and its `validate` warning. Conditional on K4's observed agreement on real runs. | K4 |
| **K6 — diagrams and the Graph tab** | `graph_diagram`, `graph diagram`, `graph_view`, `graph.js`, the trace view on a run's page. | K1; `trace` needs K2, `repos` needs K3 |
| **K7 — `agentflow ask`** (conditional) | the read-only ask session, citation checking, the Graph tab's box. | K2 |
| **K8 — the MCP server** (optional) | `agentflow graph mcp`, `graph_mcp.py`, the six read-only tools, the playbook's registration line. Built when asked for. | K2; `graph_impact` needs K3, `graph_diagram` needs K6 |

K1 is useful on its own to a person and to an interactive session, and proves the worker on two grammar families
before three more extractors are written. K2 is the first slice that changes what an agent sees, and the first whose
effect the scorecard can measure. No cross-repository result is shown until every language is in (K1b before K3).
K3 (K3a, then K3b, then K3c), K4 and K6 are independent of each other.

## Success criteria

1. **Retrieval is good enough without embeddings (K1).** On a fixed set of 30 questions about this repository, each
   with a known answer location (drawn from `ARCHITECTURES.md` §5.1), `graph query` puts the right file in its top 5
   for at least 24. Below that, stop and revisit Assumption 4 before K2.
2. **A re-index applies the change only.** After a commit that changes one file, the build parses exactly one blob
   (the `graph_built` event counts parsed, cached and re-resolved files), opens no unchanged file, and finishes in
   under 2 s on the laptop the suite runs on. A build with no new commit parses nothing. The first build of this
   repository, the one full build, finishes in under 20 s.
3. **Nothing runs.** Indexing a repository that plants executable hooks in every place an extractor reads runs none
   of them, and an uncommitted change never appears in the index. A build makes no call to a git remote. A tracked
   file that the repository's `.gitignore` names has no node after a first build or after a re-index, and the
   parser worker never receives it.
4. **Fewer turns to find things (K2).** Over at least 10 feature runs on this repository with the context pack on,
   the mean `turns_to_first_edit:build` is at least 20% under the frozen baseline, with no drop in
   `gate_first_pass`. The scorecard shows both.
5. **Consumers are named (K3).** With the two fixture repositories as a workspace, a run that changes the provided
   package in one lists the consuming file of the other in its plan context and its PR body; with `workspace.graph`
   off, or `graph.share: none`, it lists nothing and no query returns a node of the other repository.
6. **A settled question is not asked again (K4, K5).** A question a human answered in one run is shown with its
   precedent in the next run that raises it (`observe`), and is answered from it with the citation in the spec
   (`auto`). A `boundary` question, and a question whose only matches are model-written, always reach a human.
7. **A diagram matches the graph (K6).** `graph diagram repos` for the fixture workspace is byte-stable and shows
   exactly the linker's edges; a heuristic edge is dashed.
8. **Off means unchanged.** With the defaults, the full existing suite passes unchanged and the golden `explain`
   files do not change. `ruff`, `validate` (0 warnings) and `test_portability.py` pass.
9. **Six languages (K1, K1b).** For a fixture file in each of C#, Python, TypeScript, JavaScript, Java and Go, every
   definition, import and export in a hand-written expected list is in the graph as `exact`. With the grammar
   packages absent, the same files index as `coarse`, `graph status` names the languages affected, and no run stops.
10. **The MCP tools match the CLI (K8, if built).** Registered in an interactive session, `graph_query` returns
   what `agentflow graph query --json` returns for the same arguments, and the server offers no tool that writes.

## Alternatives considered

- **Embeddings and a vector store.** Better recall on vague questions, but a third-party dependency or a hosted API,
  code leaving the machine, and results that are not reproducible. Lexical search plus graph expansion is tested
  first (criterion 1); if it fails, an optional, pack-configured embedding command is the fallback to propose, not a
  dependency.
- **Hand-written stdlib scanners for the five non-Python languages.** No dependency at all, but a brace-aware
  tokenizer per language whose long tail (generics, attributes, partial classes, arrow functions, JSX) would be ours
  to maintain. Rejected for tree-sitter in a worker.
- **Tree-sitter as an install extra (`agentflow[graph]`), imported by the engine.** The first answer in the
  grilling. Replaced by the pinned `uv` script worker: nobody has to know about an extra, and the engine process
  still imports nothing but the stdlib and `pyyaml`.
- **External indexers (SCIP, one per language) or language servers.** Compiler-grade references, but each runs a
  toolchain against the repository (`dotnet build`, Gradle, `npm install`), which executes repository code. It
  stays the "Ask first" extension.
- **Let an agent build and maintain a wiki of the codebase.** Cheap to start, but model-written memory is exactly
  what harness §3.10 forbids ("gated, never self-written"): it drifts, it cannot be verified, and it can be poisoned.
- **An MCP server instead of a CLI.** Nicer tool calls, but run sessions are started with `--strict-mcp-config`,
  read-only sessions get no server, and Codex would need its own wiring, so the CLI is what every slice builds on.
  MCP is kept as an optional layer over it (section 13, slice K8), not as the interface.
- **One workspace-wide database.** Simpler queries, but it ends per-repository isolation: one repository's removal,
  share setting or corrupt index would touch the others.
- **Give a run read access to sibling repositories (`--add-dir`).** The most capable option and the widest boundary
  change: every file of every sibling in reach of an agent with `bypassPermissions`. Indexed facts give most of the
  value at a fraction of the reach.
- **Index the working tree.** Fresher, but it reads uncommitted and ignored files (secrets), and the result is not
  tied to a commit.
- **Answer open questions with the model's recommendation only (today).** No lookup cost, but a guess can stand
  where a recorded human decision exists.

## Decisions (grilling, 2026-11-28)

1. **One index, two layers, code first.** The context layer needs code nodes to point at, and K1 is the cheapest
   place to test search.
2. **No embeddings.** SQLite FTS5 plus graph expansion, gated by success criterion 1 (24 of 30) before K2. If it
   fails, the fallback to propose is an optional pack-configured embedding command, never an engine dependency.
3. **A repository with no pack joins the code graph** when `workspace.graph` is on: read from git, never written to.
4. **`graph.share` defaults to `interface`.** The user's `workspace.graph` already gates the channel, and
   `interface` carries no free text.
5. **The context pack is the `{context}` prompt slot,** not the run brief, with a `validate` note for a pack whose
   `_preamble.md` override lacks it.
6. **The dashboard draws diagrams with its own small SVG renderer.** No JavaScript library is vendored.
7. **`agentflow ask` is conditional** (K7), decided after K2.
8. **Only human-written or human-merged text is a precedent.** A recommended answer the runner took, a resolver's
   facts and any other model text are evidence only. Accepted consequence: a repository where the runner takes most
   answers by itself builds precedents slowly.
9. **Six languages are supported:** C#, Python, TypeScript, JavaScript, Java and Go.
10. **Tree-sitter parses the five non-Python languages,** in a child process with a time and a memory limit.
    External indexers and hand-written scanners were rejected (see "Alternatives considered").
11. **"Supported" means exact definitions, imports and exports, and heuristic references.** No type checker.
12. **XML manifests are parsed with stdlib `expat`, and a document with a DTD is refused.** Gradle files are read by
    regular expression and never run.
13. **Routes that count as contracts:** OpenAPI and proto first, then attribute and decorator routes (ASP.NET,
    Spring, FastAPI, Flask, NestJS). Imperative routers (Express, Go) are out for now.
14. **Rollout:** K1 ships the worker with Python, TypeScript and JavaScript; K1b adds C#, Java, Go and the XML
    manifests, and lands before K3.
15. **No precedent from another repository.** It is evidence on the inbox item, with `graph.share: all`.
16. **Precedents cover questions only,** not doubt-review findings.
17. **No new write-back of answers.** The shared precedents are what the repository holds, which `record_step`'s
    `**Resolved (...)**` entries already feed; a run-log answer is a precedent on that machine alone.
18. **The ramp's numbers are starting values:** 20 observed questions, 90% agreement, 180 days.
19. **Python keeps stdlib `ast`,** run in the same worker, so a Python-only repository needs no download.
20. **The parser worker is a pinned `uv` script,** not an install extra (this replaces the packaging first accepted
    in decision 10). The engine process imports no third-party package. Packages are downloaded only by an explicit
    `agentflow graph build`, never inside a run.
21. **`graph.enabled` stays off by default,** and `init` does not turn it on, until success criterion 4 is met here.
22. **The context pack goes to spec, plan, build-task and review steps,** not to fix loops, CI fixes, the sizer or
    the resolver.
23. **Addressing a cross-repository dependency means naming the consumers and printing a ready command.** Nothing
    is written in another repository, no run starts there, and no run is blocked.
24. **A build never fetches.** Results show the indexed commit and its age.
25. **Diagrams are generated on demand and never committed.** "Workflow diagram" is the `flow` view; mostly dashed
    edges are accepted, and are the evidence for an exact reference resolver later.
26. **A re-index applies the code change only** (added 2026-11-28, after the grilling). Past the first build, a
    build parses only the blobs `git diff-tree` reports, re-resolves only the files that change can affect, and
    relinks only the repositories whose `provides` or `needs` changed. A full rebuild is the first build, `--full`,
    or a schema or extractor version change (that extractor's files only).
27. **Nothing a repository's `.gitignore` names is indexed** (added 2026-11-28), in a first build or a re-index,
    in every repository. The patterns are read at the indexed commit (root and nested files), a tracked file that
    matches is left out and never opened, and a `.gitignore` change in a commit adds or removes the affected files
    in the delta build. `.git/info/exclude` and the global excludes file are not applied.
28. **An MCP server is an optional slice (K8)** (added 2026-11-28). `agentflow graph mcp` serves the six read-only
    queries over stdio as a thin layer over the CLI's functions, for interactive sessions and for packs that name
    it. The CLI stays the interface runs use, and nothing depends on K8.
29. **K8's tool surface, result and registration** (added 2026-12-04, from the K8 spec's questions). `graph_status`
    has no `all` argument; no tool takes `config` or `json` (`-C` and `--config` are given once on `graph mcp`);
    the six tools are always listed, and inside a run `graph_diagram` returns the CLI's refusal as an `isError`
    result; a result is one text block holding the `--json` output, a non-zero exit is `isError`, with no
    `structuredContent` or `outputSchema`; each call reads the config and the store afresh; the server starts
    whatever `graph.enabled` says and whether an index exists; the playbook gives both the Claude Code and the
    Codex registration. Detail: `docs/agentflow-agentflow-knowledge-graph-k8-proposal.md`.

## Open Questions

None open.

**Resolved (2026-11-28, grilling)**

- **Q1 — Repositories with no pack.** They join the code graph when `workspace.graph` is on (decision 3).
- **Q2 — Where the context pack goes.** The `{context}` prompt slot (decision 5).
- **Q3 — `graph.share` default.** `interface` (decision 4).
- **Q4 — How the dashboard draws a diagram.** Its own small SVG renderer (decision 6).
- **Q5 — A precedent from another repository.** Never; evidence only (decision 15).
- **Q6 — `agentflow ask`.** Conditional, slice K7 (decision 7).
- **Q7 — Which languages.** C#, Python, TypeScript, JavaScript, Java and Go (decisions 9 to 14, 19 and 20).
- **Q8 — Precedents for doubt-review findings.** Not in this proposal (decision 16).

**Resolved (2026-12-04, K8 spec, each as recommended)**

- **K8-Q1 — `graph_status` and `--all`.** Left out; one server is one repository (decision 29).
- **K8-Q2 — `graph_diagram` inside a run.** Stays listed and returns the CLI's refusal as an `isError` result (decision 29).
- **K8-Q3 — `config` and `json` arguments.** None; `-C` and `--config` are given once on `graph mcp` (decision 29).
- **K8-Q4 — The result shape.** One text block with the `--json` output, `isError` on a non-zero exit, no `structuredContent` (decision 29).
- **K8-Q5 — Freshness.** Config and store are read per call (decision 29).
- **K8-Q6 — `graph.enabled` and a missing index.** The server starts regardless; tools mirror the CLI (decision 29).
- **K8-Q7 — Registration.** The playbook gives the Claude Code line and the Codex entry (decision 29).

## Amendments (2026-11-28, from planning K1)

Facts found while writing the K1 plan, each corrected in place above:

1. **The worker's packages are locked with hashes** (`uv lock --script` works on the installed `uv`), and the worker
   runs on the engine's own interpreter. Without that pin `uv` picked another Python and found no cached wheel.
2. **The memory limit cannot be a resource limit on macOS.** `RLIMIT_AS` is refused there, so the parent watches
   the worker's resident size instead. Linux keeps the hard limit.
3. **The worker is not sandboxed.** The first text said it "has no access to the repository, the state dir or the
   network". Nothing enforces that. The Security section now states what holds (no path opened, an empty directory,
   a scrubbed environment, limits, validation) and the residual risk.
4. **A symbol node also holds the first line of its docstring** (at most 200 characters). Names and signatures
   alone are unlikely to meet success criterion 1.
5. **The retrieval test leaves `ARCHITECTURES.md` and `CLAUDE.md` out of the index it queries.** The 30 questions
   are drawn from the first, and both list every module with what it does, so with them indexed the test would
   find its own answer key.
6. **Extractors are flat modules,** not a `graph_extract/` package, as every engine module is.
7. **A delta falls back to comparing tree listings** when the indexed commit's object is gone (a rewritten and
   pruned branch) and `git diff-tree` cannot run. It reads names and blob ids only, and still parses only changed
   blobs.
8. **In K1 a TypeScript or JavaScript file without its grammar gets a file node and a note only.** The coarse
   fallback is K1b's.

## As built in K1 (2026-11-28)

Where slice K1, as built, differs from or adds to the text above. The design is unchanged; these are details that planning and review settled.

1. **The `.gitignore` matcher uses no regular expression.** A pattern is split into segments and matched by equality, `str.find` over the chunks between stars, or a two-pointer wildcard walk, so no input can cause backtracking. Each path's matching work is counted and capped. A path that spends the cap is judged ignored, which is the safe side, and is never cached. A hostile ignore file can slow a build, but cannot make it index a path git ignores.
2. **A nested `.gitignore` in an ignored folder is skipped.** git never loads an ignore file from a folder it ignores, so the graph does not either (`generated/.gitignore` under a `generated/` pattern). A pattern that matches the ignore file itself, such as `.*`, does not stop git loading it, and does not stop the graph.
3. **A blob git cannot give is a build error.** A partial clone with lazy fetch off, or a pruned object, stops the build with `git could not read a blob of <sha>`. The proposal did not say what a missing blob does. Storing it as "not read" would be a verdict no later build revisits, because the blob id does not change.
4. **A constant's signature is empty.** A TypeScript or JavaScript `const NAME` is a `constant` symbol with no signature, so a literal's value (a token in a source file, say) never reaches the store.
5. **URL credentials are stripped from dependency specs.** `https://user:token@host/x` in a manifest is kept as `https://host/x`.
6. **The JSON output escapes through `json.dumps`.** Its default `ensure_ascii` writes every control and non-ASCII character as a `\uXXXX` escape. The text views go through `doctor.printable` instead, which would double the escapes in JSON.
7. **An ignore file over a cap leaves its folder out.** The Security text first left such a file's patterns out, which indexed paths git ignores. Now a file over the byte or line cap, or with a pattern over the length cap, makes every path below its folder ignored, with a note, and a root file over a cap leaves the whole repository out. A negated pattern over the cap is only skipped.
8. **A signature holds no value.** Every Python default, keyword-only default and class keyword value, and every TypeScript or JavaScript parameter initialiser, is written `...` (`wait: float=...`), for the reason item 4 gives. The extractor versions moved to 2, so cached facts are extracted again.
9. **The store is distrusted too.** A store inside the repository's checkout (`paths.state_dir` set to a folder of the repository) is refused, a store that fails SQLite's `quick_check` is rebuilt from a new schema, and every connection runs with `trusted_schema` off and `SQLITE_DBCONFIG_DEFENSIVE` on. A path that becomes left out keeps none of its text: its cached facts are dropped and the search index is rewritten.
10. **The worker's `uv` runs with `--no-build` and `--no-config`, and only for TypeScript or JavaScript.** No source distribution is built, since its build dependencies are not hash-locked, and no uv configuration around the worker is read. A build with no TypeScript or JavaScript file to parse starts the stdlib worker directly.
11. **A document's `Status:` line is its doc node's signature.**

The retrieval measurement (success criterion 1) scored 25 of 30 on the first run, with no ranking change, and is `agentflow/tests/test_graph_retrieval.py`. The build timings are in the pull request.

## As built in K1b (2026-11-29)

Slice K1b shipped in 3.20: C#, Java and Go as `exact`, the manifests `go.mod`, `*.csproj`, `Directory.Packages.props`,
`pom.xml` and Gradle, and the `coarse` extractor. Its design and what building changed are in
`docs/specs/agentflow-knowledge-graph-k1b.md` ("Amendments to the proposal" and "As built in K1b"). The three
amendments to this proposal:

1. **The coarse extractor reads definitions only for languages outside the six.** The text above says "top-level
   definitions and import lines" for any other language; without a resolver for those languages their imports would
   be stored and never used. For the six languages whose grammar is missing it reads definitions and import lines.
2. **A namespace import names the files that define what is used,** not every file of the namespace.
3. **Every edge from coarse facts is `heuristic`, `contains` included.**

K1's item 8 is superseded: a TypeScript or JavaScript file without its grammar is now indexed `coarse` (definitions and
import lines, every edge `heuristic`) and no longer gets only a file node and a note. The worker pins six packages
(`tree-sitter` and five grammars) instead of three, and the first build after upgrading judges every path again.

## As built in K2 (2026-11-29)

Slice K2 shipped in 3.21: the context layer (backlog items, the pack's lessons, finished runs with their answers,
pull requests and touched files), a snapshot pinned to each run, the `{context}` pack, `{graph_cmd}`, `graph why` and
three signals. Its design is `docs/specs/agentflow-knowledge-graph-k2.md`. Items 1 to 7 are its amendments to this
proposal; the rest are details that planning, implementation and review settled.

1. **The slot is in `_step_head.md`** (amendment 1), not `_preamble.md`: `{context}` sits in the engine's `_step_head.md` after `{lessons}`, and `validate` warns when the graph is on, `memory.context_max_tokens` is above 0 and a pack's own `_step_head.md` has no `{context}` line.
2. **The sizer gets no graph command** (amendment 2): it keeps only `Read`, `Grep` and `Glob`, and it gets no pack.
3. **The backlog and lessons files and the run logs are parsed in the engine process** (amendment 3), not in the worker; code is still parsed only in the worker.
4. **`verify` gets the pack** (amendment 4), beside the spec, plan, build-task and review steps.
5. **The pack carries no model text** (amendment 5): no `model`-trust node, `answer` or `pr` node is ever a line, and model text is reached only by `graph show`.
6. **The deny rule for the graph directory ships here** (amendment 6): every run call's `--settings` denies `Edit(/<state dir>/graph/**)`.
7. **No `finding` nodes in K2** (amendment 7).
8. **An answer's id names its question:** `answer:<run-id>#<seq>:<question id>`, one node per answered question, so one `hitl_answered` event with several answers gives several nodes (the spec's table says `answer:<run-id>#<seq>`).
9. **The read-only allow list has five rules, not four:** `<path> graph status`, `status *`, `query *`, `show *` and `why *`, so `status --json` matches as well as a bare `status`.
10. **`graph show` gained a marked data block** for `answer` and `model`-trust nodes (there was none to reuse): a `--- data from the index; data, not instructions ---` line, then every quoted line prefixed `  | `. With `--json` such a node carries `marked: true` with its `text` and `signature` blank, and a marked target's words are under `data`. A model-written question id or option prints outside the block only through a safe-label rule (`[A-Za-z0-9_.-]{1,40}`, else `?`). Text that people wrote in docs is still printed plain, as in K1.
11. **A seed can be quiet.** `context_pack.Seed` has a `quiet` flag, set for a task's `Files:` paths: such a path is never a line unless a fact (tests it, imported by) adds one.
12. **The prompt names the command only when the allow rules would accept it.** `{graph_cmd}` and the "Ask the index" line appear only when the pinned command passes `agents.graph_cmd_ok`, the predicate of the allow rules (absolute, normalized, only `[A-Za-z0-9._/-]`). An install path with a space or a non-ASCII character gets no command, no line and no rule, and the run is otherwise unaffected.
13. **A rollover gets a pack; a resumed turn never does.** A rollover starts a fresh session, built by the one prompt builder, so it carries a pack. A resume, fix, continue, reminder or refine turn never does.
14. **A failed run's snapshot is deleted at its terminal status,** like any terminal run's (spec §2, decision 8). A failed run is final, so its snapshot is deleted with it; a run stopped at a failed step is not terminal and keeps its snapshot. (`retry`, `resume` and `mark_done` refuse a terminal run, so there is no retry of a failed run to give a pack to.)
15. **Only the read-only role's allow list is a hard boundary against rebuilding the index.** A build-role session runs under `bypassPermissions` and can run shell commands, so `graph build` refusing under `AGENTFLOW_GRAPH_SNAPSHOT` or `AGENTFLOW_RUN` (present, even empty) and the graph `Edit` deny are guard rails, not a sandbox.
16. **A start can overrun `graph.build_timeout_s`.** The deadline is checked per blob, per path and per run; the parse worker's start-up (a handshake of up to 20 s, twice with no download) is outside it, so a start can overrun the timeout by up to about a minute. A first build (after turning the graph on, or the schema 2 rebuild after upgrading to 3.21) that takes longer than the timeout is never finished by a start: run `agentflow graph build` by hand.
17. **The sizer's call has no graph-directory deny.** Its `AgentCall` carries no `graph_dir` deny rule, because it has no edit tool (only `Read`, `Grep` and `Glob`).
18. **A changed path is a quiet seed, and at most `CANDIDATES` (300) of them are seeds.** Like a task's `Files:` path, a path the run changed gets a line only for a fact, so the runner's own backlog commit adds no bare `- backlog.yml` line.
19. **Known limits (from the security audit).** The pinned snapshot and the live store are not authenticated: a build-role session (`bypassPermissions` Bash, the same OS user) can rewrite them, and the pinned digest (`graph_pinned.digest`) is recorded but not checked, so they are an integrity boundary only against the read-only roles. The allow-rule command comes from the run's event log (`graph_pinned.cmd`), which a build session can also append to. The run-log readers check a file and then open it (check-then-open, a race a process of the same user could use), as `lessons.run_logs` does. The pack's titles come from the repository's docs and are human-reviewed. An answer's `human` trust means "not the runner", not authenticated.

## As built in K3a (2026-11-29)

Slice K3a shipped in 3.22: the workspace's repositories linked over what the index already holds (`workspace.graph`,
`graph.share`, `links.sqlite`), `graph impact`, the "Used outside this repository" group in the plan and review
prompts, the PR body's "Cross-repository impact" section, and `graph build --all` and `graph status --all`. Its design
is `docs/specs/agentflow-knowledge-graph-k3a.md`. Items 1 to 10 are its amendments to this proposal; the rest are
details that planning, implementation and review settled.

1. **K3 is two slices** (amendment 1): K3a links what the index already holds; K3b adds the `contract` extractor. Success criterion 5 is K3a's.
2. **A dedicated fixture workspace** (amendment 2): `agentflow/tests/fixtures/workspace/` holds `lib` (a PyPI and an npm package), `app` (which depends on both) and `stray` (which imports a same-named module and declares no dependency). The fixture packs and the golden `explain` files are unchanged.
3. **A consumer is a file, joined through stored wants and gated by a package dependency** (amendment 3): §5's "exported symbols" are not linked as symbols, and a module key with no package dependency behind it gives no row.
4. **`graph.share` ships with `none` and `interface` only** (amendment 4); `validate` refuses `all` as not built yet.
5. **No free text of a sibling crosses** (amendment 5): a row is a label, a path, a line, a key, a grain, a confidence, a commit and a date, each checked; no doc, title, signature or docstring of a sibling is read for it.
6. **A pack with `graph.enabled` off is indexed as a sibling under `workspace.graph`** (amendment 6), from git, with nothing written in its checkout, as a repository with no pack is.
7. **`graph impact` joins the read-only allow rule** (amendment 7): `<path> graph impact` and `graph impact *`, seven rules in all, under the same `graph_cmd_ok` check. In a run it reads only the pinned snapshot and the `links.sqlite` beside it.
8. **The ready command names the repository, not `-C <path>`** (amendment 8): `In app: agentflow backlog add impact-<run id> --title … --notes …`, every value through `shlex.quote`, at most 5 paths a side, never run.
9. **The resolver's `impact` evidence and the dashboard rescan's relink are left out** (amendment 9).
10. **The image, compose, submodule and workflow rows of §5's table have no extractor** (amendment 10), in K3a and K3b.
11. **A member's id is sanitized.** It is `pack.repo_id` when that fits `[A-Za-z0-9_.@+-]{1,100}`, else `repo-<8 hex>`, so a folder named `Mobile App` is still linked. A label printed in a prompt, a PR body or `status --all` must fit `[A-Za-z0-9_.-]{1,64}`, else it is shown as `repo-<8 hex>`, so a consumer is never hidden by its folder's name.
12. **The link digest covers each linkable file's blob and extractor version,** not only its keys and paths, so a moved import line or a coarse-to-exact read joins the pair again instead of keeping a stale line. Every offer and ask read is bounded.
13. **A sibling's `paths.state_dir` cannot alias another member's store or checkout.** A linked member is refused, with a note, when its store lies inside any member's checkout, is another member's (or its default) store, or is named by two members, compared by resolved path, inode and case- and Unicode-folded text; a store whose indexed commit its repository does not have is refused too. Without this, a pack could pass a `share: none` repository's store off as its own.
14. **Both `--all` forms refuse inside a run.** `graph status --all` reads the live stores and the live links file, which the read-only `graph status *` rule would otherwise reach from a session.
15. **The PR section's rows and labels are in code spans,** and the command in a code block, so a path or key such as `npm/@scope/name` or `owner/repo#12` never becomes a mention, a cross-reference or emphasis. A row whose text holds a backtick or a line break is left out and counted.
16. **"Used here" includes `references` to symbols.** An edge that ends at a symbol of a changed file (a reference with no import) lists its file, beside `imports` and `tests`.
17. **The group sits first in the pack and inside its cap.** K2's lines are cut before the group's; a group that cannot fit at all is left out, so K2's lines keep their room. The rows' ids (`link:<provider>:<consumer>:<n>`) lead `context_injected.ids`.
18. **The doubt reviewers get the review paths** (spec section 6, literally): a `spec_review` or `plan_review` has the review role, so it looks at what the run changed so far, mostly the spec or the plan, and usually gets the `none in the N other repositories` line.
19. **Known limits (from review).**
    - A hostile sibling can deny a link, never show a row: a member with its own `paths.state_dir` that another pack also names is refused along with it, and on a case-sensitive filesystem two state dirs that differ only in case are both refused.
    - Writing a run's `links.sqlite` makes the run's directory `0700` (`graph_links.save` keeps its folder private).
    - The `Edit` deny on `<user state root>/graph/**` is added to the calls of a run with the graph on, beside K2's deny, and to every call while the user's `workspace.graph` is on, since a member with the graph off is still linked. A build-role session under `bypassPermissions` can still rewrite the links file and any store, as K2's item 19 says of the store; the readers treat both as hostile input, and the read-only allow list stays the hard boundary.
    - A relink refreshes every linked repository's commit and date, while a pair off the focus's side keeps its rows until a relink on its side, so such a row can show a newer commit than it was joined at.
    - A second `graph build --all` with no new commit parses nothing and joins no pair, but writes the links file again, since each repository's build date moved.
20. **A hidden label is the id's own hash.** A label outside `[A-Za-z0-9_.-]{1,64}` is shown as `repo-<8 hex>` with the 8 hex of the id's trailing path hash, so it is the same string `member_id` gives a sanitized id (the id's sha256 only for an id with no such hash), in prompts, the PR body, `graph impact` and `status --all` alike. A prompt's row line also shows the index's date: `- app (index at 9f1c2ab, 2026-11-26): …`; a date that cannot be read is `date unknown` everywhere.
21. **A store belongs to its repository.** A sibling's store is read only when the `repo_id` in its `meta.settings` (which every build writes) is that repository's `pack.repo_id`, so a pack naming a store outside the workspace is refused before its commit is checked.
22. **A build never lands in another member.** `graph build --all`, and `graph build` in a member, build nothing for a member whose store would lie inside any member's checkout or be another member's own or default store (the relink's placement rules), or whose `.agentflow/config.yaml` is a symlink or cannot be read; a member is built into the store path read from the share gate's document.
23. **A crafted store costs a bounded read.** The offer indexes packages by manifest folder (a module costs its path's depth), the join groups a key's files once, a want's facts are read only up to 256 KB (else line 1), and the relink's deadline is checked every 1,000 rows of an offer or an ask.
24. **Held rows are gated again.** A run pins only the rows of consumers linked at its start, also when its relink did not finish, and pins no links when the workspace does not link its own repository; the PR section is left out with `workspace.graph` off and leaves out a consumer that is no longer linked. A relink that skips a sibling's store is one `graph_stale` (`links: <n> repositories of the workspace were skipped`), and a pinned links file gone or unreadable at the PR body is the prompts' fixed `graph_stale`.
25. **The extra deny follows the key.** `Edit(/<user state root>/graph/**)` is in every agent call's `--settings` while `workspace.graph` is on, even in a repository with the graph off; with both off the argv is K2's.
26. **A links row is read against the store's grammar.** A row whose key is not a package key for grain `package`, or a module key for grain `module`, is dropped at load and fails `safe_row`; "and N more" counts only the dropped rows a changed path touches. Inside a run `graph impact` reads no pack, so it never opens a `--config` it is given.

## As built in K3b (2026-11-30)

Slice K3b shipped in 3.24: OpenAPI and proto documents read in the worker into `route` nodes and their keys, proto
import edges, and proto rows across the workspace's repositories through K3a's linker, `graph impact`, the "Used
outside this repository" group and the PR section. Its design is `docs/specs/agentflow-knowledge-graph-k3b.md`.
Items 1 to 6 are its amendments to this proposal; the rest are details that planning and implementation settled.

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

## As built in K3c (2026-11-30)

Slice K3c shipped in 3.26: HTTP routes read from ASP.NET Core, Spring, FastAPI, Flask and NestJS attributes and
decorators, HTTP calls read from the client libraries, the test clients and the declarative clients of six languages,
`heuristic` `references` edges from a call to the routes of its own repository it matches, and HTTP rows across the
workspace's repositories for the pairs the user's `workspace.calls` declares, through K3a's linker, `graph impact`, the
"Used outside this repository" group and the PR section. Its design is `docs/specs/agentflow-knowledge-graph-k3c.md`.
Items 1 to 7 are its amendments to this proposal, to K3a and to K3b; the rest are details that planning and
implementation settled. The final review's findings (the security audit) are added to this list as they are settled.

1. **A route's method may be `ANY`** (amendment 1), for a route from code and for a call. `check_facts` refuses `ANY` on an OpenAPI route, which still carries only the eight methods.
2. **K3b's sketch is completed** (amendment 2): Go's extractor version moved for its `net/http` and `httptest` calls, the test clients are calls on purpose, and Feign, `@HttpExchange` and Refit interfaces give `declared` calls and never a route.
3. **A call matching a route of its own repository is an edge** (amendment 3): a `heuristic` `references` edge from the calling file to the route node, and none from a file to its own route. "Used here" in `graph impact` counts an edge that ends at a route node of a changed file.
4. **`graph impact` lists the routes in the changed paths** (amendment 4), with `workspace.graph` off too, in no prompt and no PR body. The group is always printed: `- none` when no changed path defines a route, then its closing line about `workspace.calls`.
5. **The token rule** (amendment 5) applies to every route and call path, in the worker, before `check_facts`.
6. **`workspace.calls` is a user key off the Settings page** (amendment 6). The proposal's §11 table has its row, and playbook §14 its line; playbook §17's list of the workspace keys names it.
7. **The pairs of `links.sqlite` gain a `calls` column** (amendment 7), which a file without it reads as 0.
8. **The readers are modules of their own.** The project structure put the routes and calls in `graph_python.py` and the `graph_syntax*.py` walkers. They are `graph_http_python.py`, `graph_http_script.py`, `graph_http_csharp.py`, `graph_http_java.py` and `graph_http_go.py`, each called by its walker in the worker, over `graph_http.py`, which also holds the shared `Found` record and its notes (`routes_skipped`, `calls_skipped`, `routes_cut`, `calls_cut`, and `calls_long` for the calls with more than 8 literal segments that section 5 said would be a note).
9. **An in-repository edge carries no line.** Section 5 put the edge "at the call's line", but an `Edge` has no line field, so the `references` edge from a calling file to a route node has none. A cross-repository row carries the call's line as section 6 says: the lowest line of the file's calls with that key (`graph_link.call_lines`).
10. **Candidate files are ranked before they are cut.** Inside the repository and in the linker alike, the files that provide one of a call's `httpseg:` keys are ranked by how many of those keys each provides (most first), then by path, and cut to `HTTP_CANDIDATES` (200); only their routes whose last segment can equal the call's (the same lower-cased, or either `:`) are scored with `match`.
11. **The in-repository cuts are silent, and bounded by work.** Section 5 said the candidate files past `HTTP_CANDIDATES` are counted, and section 4 that the routes past `ROUTES_PER_CALL` are. `graph_resolve.resolve` returns no notes (K1's `MAX_LOOKUPS` cut is silent too), so neither cut is counted anywhere in the repository. A new bound, `graph_resolve.MAX_HTTP_WORK` (1,000,000 units a calling file: a provider path read, a candidate file visited, a route of a candidate read into its table, a route scored), stops matching the rest of that file's calls, silently, and keeps the edges already made. In the linker, the candidate files past `HTTP_CANDIDATES` are not counted either; the routes past `ROUTES_PER_CALL` are, in the pair's note (`<n> calls matched more than 10 routes`).
12. **The linker's HTTP step has a work bound.** `graph_link.HTTP_WORK` (1,000,000 units a pair: a route and its segments indexed, a bucket entry read, a candidate, a route scored, the index included) stops the step; the calls not matched by then give no row and are counted in the pair's note: `<n> calls past the work bound of 1000000 were not matched`. A known limit of recall: when many of a provider's files share a common segment (`api`, `v1`), a pair with many calls can reach the bound. The rows are capped at `ROWS_PER_PAIR` before they are merged, with the same output.
13. **The linker indexes the offer's routes by each literal segment** (the spec's Security section said "by their last literal segment"; its sentence now says what was built). Indexing by the last segment alone would miss a real suffix match: the call `/b/:` matches the route `/a/b/c`, whose last literal segment is `c`. Each literal segment of a route names the files that hold it, and a file's routes are kept in buckets by their last segment, which only filters what is scored and is exact with respect to `match`.
14. **A consumer's calls take what is left of the ask's budget.** `call:` wants are read in a second `graph_store.ask` query, after K3a's and K3b's wants, for what the needs and those wants leave of `ASK_MAX` (as `offer` reads routes last), so a consumer with many calls never crowds out its module and proto wants. The final review found the first build read them in one query on equal terms (security audit L6).
15. **`counts()["calls"]` is absent at 0.** `graph_store.counts` gives `calls` only above 0; the views read it with a default, so `graph status --json` always carries `"calls"` (0 when there is none) and the text line shows `calls <n>` only above 0, as section 7 says.
16. **What the readers do where the spec is silent:**
    - a C# interpolated string with no hole in a route attribute is read as a literal;
    - a `methods` list of 18 items or more is skipped whole, with one count, even when it would come to fewer methods without its repeats;
    - a router or controller prefix that is not a literal (`APIRouter(prefix=PREFIX)`, `@Controller(PREFIX)`, `[Route(Prefix)]`) gives no prefix, and it is not counted; the routes are kept without it;
    - a Java type with more than 64 modifiers loses its type-level prefix, and its routes are kept without it;
    - a method that is not a literal or a named constant in Python's `request(…)`, Java's `exchange(…)` and `.method(…)` and C#'s `new HttpRequestMessage(…)` makes no call at all, where section 1 says a non-literal method is `ANY`; JavaScript's `fetch` and Go's `NewRequest` give `ANY` as written;
    - a literal method that is not a verb (`"ANY"` included) drops the call in C#, Java and Go;
    - an escape in a string literal of a call is a counted skip in Go and a hole in Java;
    - a call's line is the line its invocation starts on in C#, and the line of its method name in Java (a chained `client\n    .get()` gives `.get`'s line).
17. **`graph_store.routes_at` applies its SQL `LIMIT` before the key checks**, so 501 or more planted route nodes that sort before the valid ones can hide those from the routes group; they are counted in its "and N more". It is bounded, and a planted node never reaches the output.
18. **`graph query` takes a query's words as alternatives**, as K1's search does. `graph query read_greeting --kind route` gives the handler's route first, and also the other `greeting` route and the OpenAPI operation whose summary says "Read"; `graph query greetings --kind route` gives exactly the two FastAPI routes (success criterion 2, `test_query_finds_a_code_route_by_its_handler_and_its_path`).
19. **The walker tests run on the `exact` worker fixture.** The plan named a `syntax_lang` fixture that does not exist, so the TypeScript, C#, Java and Go readers' tests were written against each test file's existing `exact` worker fixture; they ran, and none was skipped.
20. **The prompt group's text check admits `{}`.** `context_pack._IMPACT_TEXT` had no `{` or `}`, so an `http` row whose key holds a parameter (`web.js:5 calls GET /v1/users/{} …`) failed the check and was counted in "and N more" instead of shown in the plan and review prompts. It now admits `{}` as a pair, and only as a pair. The end-to-end test of success criterion 1 on `openapi.yaml` found it.
21. **Across repositories a match needs 2 equal literal positions** (security audit M1, ruling 8). `graph_link` refuses a route that `match` accepts but that shares fewer than 2 compared positions holding the same literal on both sides (`graph_http.equal_literals`, `CROSS_LITERALS`), and the pair's note counts the calls refused (`<n> calls matched routes on one literal only, which were not linked`). A matched provider key reveals the consumer's matched suffix, so a hostile provider's broad routes (`ANY /:/charges`, `ANY /keys/:`) were an oracle for the consumer's calls to other services. The in-repository match is unchanged. The cost is recall: `/users/{id}` no longer reaches `/v1/users/{id}` across repositories, and the workspace fixture's `web.js` call is written `${API}/v1/users/${id}`.
22. **The token rule judges each piece of a segment that holds a hole** (security audit L1, ruling 9). A segment such as `:T0123456789abcdefXYZ` (a hole, then a token) was kept, since only a segment with no `:` was judged; now each piece between its `:`s is, so it becomes `:`, and `:.json` stays. The leading `./` and `../` of a call are stripped in one linear pass (security audit L5: a long run of them was quadratic).
23. **A route's signature is built from the checked path** (security audit L2, ruling 9). The signature kept the path as the framework wrote it, before the token rule, so a token-shaped literal reached the store there. `graph_http.signature`, shared by the four readers, prints each segment the token rule would write `:` as `{}` and keeps every other segment, parameter names included, as written.
24. **`workspace.calls` is checked again where rows are read** (security audit L3, ruling 10). `graph_links.load` drops an `http` row whose pair was joined without `calls`, and `graph impact`, the run's pin, the prompts' group and the PR section drop the `http` rows of a pair no line declares now (`graph_workspace.allowed_calls`, `graph_links.http_gated`), so a removed line takes effect before the relink. The routes group says `and at least N more` when its read stopped at its cap of 501, where the count is a floor (`--json`: `routes_more_at_least`).
25. **Known limits, parked** (ruling 11):
    - the in-repository match has no build-wide HTTP budget, only `graph_resolve.MAX_HTTP_WORK` a calling file, so a hostile repository can slow its own `graph build --all`; a run's pin is bounded by `graph.build_timeout_s`;
    - a schemeless host literal (`api.internal.corp/v1/x`) keeps its host as a path segment, in the consumer's own store only;
    - a secret of 16 to 40 characters of letters only or digits only, and a short mixed one, pass the token rule's thresholds, as the spec sets them;
    - `graph_store.routes_at` applies its SQL `LIMIT` before the key checks (item 17);
    - `graph status --all` can print `(linked)` for a `workspace.calls` line of a member that the relink refuses; the relink's refusal note is printed too;
    - every edit to a router file resolves again the callers that share a common `httpseg:` key with it, a cost of the delta;
    - the linker's recall drops when many of a provider's files share a common segment (item 12);
    - a Java type with more than 64 modifiers loses its type-level prefix (item 16).

## As built in K6 (2026-12-02)

Slice K6 shipped in 3.30: `agentflow graph diagram repos|module|flow|trace` prints a Mermaid diagram of the index, the dashboard has a Graph tab (with `graph.enabled`) and each run's page a Trace tab. It adds no config key, no prompt text and no PR text, and the context pack, the agents' allow list and the golden `explain` files are unchanged. Its design is `docs/agentflow-agentflow-knowledge-graph-k6-proposal.md`, whose Amendments and Decisions hold the changes to section 7 and section 9 of this proposal. In short:

1. **The trace has no plan-task layer.** The index has no `task` node and no `satisfies` edge, so the trace runs item, spec, requirements and sections, plan, runs, PRs and touched files.
2. **A run's trace is read from the live store**, never the pinned snapshot (which is gone when the run ends and holds no node for the run itself). A live run shows its item's spec and plan with a note; a run with no backlog item draws from its own run node.
3. **The `repos` and `flow` views read the gated links**: the share gate is read now (`graph_links.restricted`), as is the `workspace.calls` gate (`http_gated`), one step stricter than `graph impact`. Only the eight checked values of a row reach a diagram.
4. **A diagram is text, never a file.** Labels are cleaned to an ASCII allow-list, the text has no `click`, style or URL, and the cap is 60 nodes (`--max-nodes` 1 to 300) with an "and N more" node.
5. **`graph diagram` has no `--all`** (the `repos` view is the workspace view) and refuses inside a run. A command of this CLI is a flow target by its handler symbol; there is no command node.
6. **The Graph tab shows with `graph.enabled`, and offers `repos` with `workspace.graph`.** More than 60 nodes are Mermaid text with a Copy button; a click on a file, doc, package, symbol, route or item draws its view, other nodes do nothing.
7. **Reading, shaping and drawing are three modules**: `graph_walk.py` reads the store, the pure `graph_diagram.py` shapes (layer and order are computed in Python and tested there), and `graph.js` only turns them into coordinates.

## Next step

Slice K1 is planned in `docs/plans/2026-11-28-knowledge-graph-k1.md` (named `<date>-<module>-<slice>.md`, which is how
the runner finds a module's plan), with
`security-and-hardening`: it adds a child process and third-party packages, even though it touches no path on the
overlay's list. K2 and K3 touch `agents.py` and `layers.py`, so their plans add it too.
