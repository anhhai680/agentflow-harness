# Spec: knowledge graph slice K3a — across repositories: links, impact and the PR section

Status: approved (2026-11-29; decisions settled in the spec session, see "Decisions"; built in 3.22, see "As built in K3a")

Slice K3a of `docs/agentflow-knowledge-graph-proposal.md` (status `approved`). That proposal is the design and this
spec does not repeat it. The model, the worker, the delta build, the `.gitignore` rule, the store and the CLI are K1's
and K1b's; the context layer, the pinned snapshot, `{context}`, `{graph_cmd}` and the read-only allow rule are K2's.
They stay as built. The proposal's slice K3 is split in two (decision 1): K3a, this spec, links the workspace's
repositories over what the index already holds, and K3b adds the `contract` extractor (OpenAPI, proto, attribute and
decorator routes) that feeds more keys into K3a's linker. This spec settles what the proposal leaves open for K3a:
- which repositories are indexed and linked, and under which settings;
- what one repository offers, what another asks for, and the rule that joins them;
- how a run is told the consumers of what it changes, and what it is never told;
- what `graph impact` prints, and where else the same rows appear (the plan and review block, the PR body);
- what `--all` does for `graph build` and `graph status`.

Where this spec differs from the proposal's text, the difference is listed under "Amendments to the proposal".

## Objective

After K2 a run knows its own repository well and nothing about the others. A change to a package that a sibling
repository imports is planned, reviewed and opened as a pull request with no one told that the sibling uses it. K3a
makes the runner name those consumers:

- **The plan and the review name the consumers.** The `{context}` pack of the `plan` steps and of the review steps
  gets a "Used outside this repository" group: each consuming repository, file and line, with how it is linked and
  how old that repository's index is.
- **The pull request names them too.** The runner writes a "Cross-repository impact" section in the PR body, with one
  ready `agentflow backlog add` command per consuming repository, for a person to run there.
- **Anyone can ask.** `agentflow graph impact` lists the consumers of a change, here and in the other repositories,
  for a person, an interactive session, and (against the run's pinned rows) every session of a run.
- **Every repository of the workspace can be a consumer.** With the user's `workspace.graph` on, a repository with no
  pack, or with a pack that keeps `graph.enabled` off, is indexed from git as a sibling. Nothing is ever written in it.

Who it is for: the developer with several repositories, who wants to know, before approving a plan or merging a PR,
which other repositories the change reaches.

Not in K3a:
- the `contract` extractor, `route` nodes, and HTTP or proto links (K3b);
- container images, compose services, submodules and workflow `uses:` links. K1's manifest extractor reads none of
  them, so they have no extractor; a later slice adds them if a real workspace needs them;
- `graph.share: all` and any doc or decision text of another repository (the first slice that reads it, K4's
  evidence, adds `all`);
- the resolver's `impact` stop evidence (proposal §5). The proposal's rollout row for K3 does not list it, and nothing
  in K3a needs it;
- the dashboard rescan's build and relink (proposal §10), as in K2. Links move with `graph build`, `graph build --all`
  and a run's start only;
- a symbol-level consumer ("B calls `greet()`"). A consumer is a file that imports a module or a package;
- any run in another repository, any write there, any block on a run (proposal decision 23).

## Assumptions

1. **Off means unchanged.** With `workspace.graph` off (the default), no link is built, no `links.sqlite` is written,
   no sibling store is opened, the context pack and the PR body are byte-identical to K2's, and `graph impact` prints
   only the "Used here" group. With `graph.enabled` off too, nothing of K3a runs at all.
2. **The index already holds what a link needs.** Every store keeps, per file, the keys it *provides* (`py:<module>`,
   `pkg:<ecosystem>/<name>`, `ns:<lang>:<namespace>`, `type:<lang>:<ns>.<Type>`) and the keys it *wants* (its imports'
   lookups), and the manifests' `provides` and `needs` nodes. A want with no provider in its own repository is an
   import of something outside it. The one gap is JavaScript and TypeScript: a bare specifier (`import x from
   "toy-greet"`) wants nothing today (`graph_resolve_script._script_plan`), so K3a makes it want `pkg:npm/<package>`.
3. **Sibling facts are as fresh as the sibling's last build.** A build never fetches (proposal decision 24), and a
   run's start builds only its own repository. Every cross-repository row shows the sibling's indexed commit and the
   date it was indexed, so a sibling that was not built for a month is visibly a month old.
4. **No free text crosses.** A row from another repository carries a repository label, a repository-relative path, a
   line, a key, a grain, a confidence, a commit and a date. Each passes a fixed character set and length. No doc
   text, signature, docstring or title of a sibling is read for K3a, so nothing a sibling's author wrote in prose can
   reach a prompt or a PR body.
5. **A link is one-directional and needs both sides.** The provider is the repository whose run asks; the consumer is
   the sibling that imports from it. A row exists only when the user's `workspace.graph` is on and neither side's
   `graph.share` is `none`.
6. **The fixture packs cannot be the fixture workspace.** The proposal says `fixtures/packs/{python,node}` double as a
   two-repository workspace, but `toy` is a PyPI package and `greet` an npm one, and a link joins within one
   ecosystem. K3a adds `fixtures/workspace/` instead, and leaves the fixture packs (and the golden `explain` files) as
   they are.

## Design

### 1. Which repositories are indexed and linked

The workspace is `repo_set.from_user_config()`: its `live` repositories (with a pack) and its `not_set_up` ones
(without). A repository is **indexed** when either holds:

- its pack has `graph.enabled: true` (K1's rule, unchanged); or
- the user's `workspace.graph` is `true` and the repository is in the workspace, whatever its pack says (decision 3).

A repository is **linked** when the user's `workspace.graph` is `true`, it is in the workspace, and its `graph.share`
is not `none`. `graph.enabled` decides only what the repository's own runs do (pin, `{context}`, impact, the PR
section); it does not decide whether other repositories' runs can see it.

**A repository with no pack** is built with the engine defaults: no starter, no pack layer, the user layer. Its base
branch is `detect.default_branch`, its docs roots and `graph.*` values are the engine's, and it has no backlog, no
lessons and no runs, so its context layer is empty. Its store lives at `pack.state_dir`'s default
(`<user state root>/<repo-id>/graph/graph.sqlite`). Nothing is written inside its checkout. Its share is `interface`.

**A sibling's `graph.share`** is read from its main checkout's `.agentflow/config.yaml` by a raw reader like
`pack._raw_state_dir` (no config load, size-capped, no symlink followed). A value that is missing gives the default,
`interface`. A value that cannot be read, or is not `none` or `interface`, gives `none`: the share gate fails closed.

### 2. What a repository offers and what it asks for

From one store, the linker reads two sets, never a file of the repository:

- **The offer**: each `provides` node of a manifest (`pkg:<ecosystem>/<name>`, at the manifest's path), and each
  module key (`py:`, `ns:`, `type:`) a code file provides, tagged with the package it belongs to. A file belongs to the
  package of the nearest manifest at or above its folder that declares one of the same ecosystem (`pyproject.toml` for
  `py:`, `pom.xml` or a Gradle file for Java's keys, a `.csproj` for C#'s).
- **The ask**: each `needs` node (a manifest dependency), and each key a code file wants that no file of the same
  repository provides, with the line of the import that names it, read from the file's stored facts.

| Ecosystem | Package link (consumer's manifest `needs` = provider's `provides`) | Module link (consumer's file wants a key the provider's package offers) | A consumer file is found by |
|---|---|---|---|
| `pypi` | `pkg:pypi/<name>` | `py:<dotted module>` | an absolute `import` or `from … import` |
| `npm` | `pkg:npm/<name>` | none: the package is the module | a bare specifier, which now wants `pkg:npm/<name>` |
| `go` | `pkg:go/<module>` | none: the import path names the module | an import path, which already wants `pkg:go/<prefix>` |
| `maven` | `pkg:maven/<group:artifact>` | `ns:java:<package>`, `type:java:<package>.<Type>` | a Java import |
| `nuget` | `pkg:nuget/<name>` | `ns:csharp:<namespace>`, `type:csharp:<ns>.<Type>` | a C# `using` |

**The bare specifier.** A JavaScript or TypeScript import whose first segment is not `.` or `..` wants
`pkg:npm/<package>`. The package is the specifier's first segment, or the first two for a scoped one (`@scope/name`).
A `node:` specifier, an absolute specifier, and a specifier whose package fails `graph_model`'s package check want
nothing. No in-repository resolution changes: `resolve` still makes no edge from a bare specifier. The JavaScript and
TypeScript files are resolved again once after the upgrade, from their cached facts, and no blob is parsed again for it.

The store records a digest of its offer and its ask in its meta, so the linker can tell whether either changed since
it last linked that repository.

### 3. The linker

`graph_link.py` is pure: the offer of one repository and the ask of another go in, rows come out. For a provider P and
a consumer C (C ≠ P):

1. **Package rows.** For each `needs` node of C whose key P offers as a package, one row: grain `package`, consumer
   C's manifest path, provider P's manifest path.
2. **File rows for a package-is-module ecosystem** (`npm`, `go`). For each file of C that wants a package key P offers,
   one row per file: grain `package`, consumer the file and its import's line.
3. **Module rows** (`pypi`, `maven`, `nuget`). For each file of C that wants a module key, C does not provide that key
   itself, and P offers it from a package that C depends on (a package row of step 1 exists for that package): one
   row with grain `module`, consumer the file and its import's line, provider the file that offers the key. A module
   key that two of P's files offer gives no row (the in-repository tie rule). A module key with no package dependency
   behind it gives no row at all (decision 2), so a common name (`config`, `utils`, `tests`) never links two
   repositories that do not depend on each other.

A row is `exact` when both sides' facts came from a parser, and `heuristic` when the consumer's file was read `coarse`
(K1b's rule: every edge from coarse facts is `heuristic`). A row is `(provider repo, provider path, key, grain,
consumer repo, consumer path, consumer line, confidence)`, plus each side's indexed commit and the date it was indexed.

**Caps.** At most 5,000 rows per pair of repositories and 50 repositories in a workspace's links; past a cap, the rest
are counted in the pair's note.

**`links.sqlite`.** `<user state root>/graph/links.sqlite` holds the rows of every linked pair, the repositories it
linked (id, label, indexed commit, indexed date, offer and ask digests) and one note per pair. It is written like a
store: under its own lock, to a copy, published by an atomic rename (`safeio`), `0600`, read `mode=ro`, with K1's
hardening (`trusted_schema` off, defensive mode, `quick_check`). A relink of P re-joins only the pairs where P is one
side and P's or the other side's digest changed since the pair was last joined. A repository that left the workspace,
or whose share became `none`, has its rows dropped at the next relink.

A relink happens after every build of a linked repository: `graph build`, each repository of `graph build --all`, and
the build at a run's start. It reads the other side's **published** store read-only and never builds it. A sibling
store that is missing, unusable, or of another schema version is skipped with a note, and its old rows are dropped.

### 4. A run's links

`graph_pin` gains one step after K2's copy, when `graph.enabled` and `workspace.graph` are both on and this
repository's share is not `none`:

4. **Link.** Relink this repository (section 3), under the same deadline as the build. Then copy the rows where this
   repository is the provider, and the consumers' repository rows, into `<run dir>/links.sqlite`. That file is the
   run's links for its whole life: never rebuilt, refreshed or replaced, and deleted with the snapshot at a terminal
   status.

`graph_pinned` gains `links`: the number of rows and of consuming repositories, or `null` when the step did not run
(the setting off, or this repository's share `none`). A relink that fails or times out records `graph_stale` with
`links: <reason>`, and the run copies the rows `links.sqlite` already held for this repository, or none. No outcome
stops the run.

A run that started before K3a has no `links` in its `graph_pinned`, and never gets them on resume.

### 5. `graph impact`

```bash
agentflow graph impact [--base <commit>] [--path <path> ...] [--json]
```

- **What it takes.** The changed paths are `--path` values when given, else the tracked paths `git diff --name-only
  <base>` reports in the current checkout or worktree (read through `graph_git`'s hardened calls, names only). `--base`
  defaults to the commit the store was indexed at; it must be a full commit id the repository has.
- **What it reads.** Outside a run, the live store and the live `links.sqlite`. Inside a run
  (`AGENTFLOW_GRAPH_SNAPSHOT` set), the pinned snapshot and the `links.sqlite` beside it. It never falls back to the
  live files there, and it refuses a snapshot path K2's check refuses.
- **What it prints.** Two groups, each with the commit it was read at:
  - *Used here*: the files of this repository with an `imports`, `references` or `tests` edge into a changed path
    (in-repository, from the store; shown with `workspace.graph` off too).
  - *Used outside this repository*: for each consuming repository, its label, its indexed commit and date, then its
    rows. A changed path matches a module row when it is the row's provider path, and a package row when it lies in
    the row's package (at or below its manifest's folder, or the manifest itself).
- **Caps.** At most 20 rows per group or per repository and 10 repositories, each with "and N more". `--json` gives the
  same rows, uncut up to 500.
- **Off.** With `workspace.graph` off, or no `links.sqlite` (outside a run) or none pinned (inside one), the second
  group is one line saying why. Exit code 0 either way: impact is information, never a verdict.

```
Impact of 2 changed paths (index at 4411eac)

Used here:
- toylib/cli.py imports toylib/greet.py

Used outside this repository (each repository as it was last indexed; nothing there was changed):
- app (index at 9f1c2ab, 2026-11-26)
  - app/main.py:3 imports toylib.greet (module, exact), from toylib/greet.py
  - pyproject.toml depends on pypi/toylib (package, exact)
```

**The allow rule** (decision 4). For a `read_only_roles` call that already gets K2's rules, `agents.py` adds
`Bash(<path> graph impact)` and `Bash(<path> graph impact *)`, with the same `<path>` and the same `graph_cmd_ok`
check. That makes seven rules. In a run the command reads only the pinned files, which hold no row the impact group
of the pack could not show.

### 6. The block in the plan and review steps

A prompt that carries K2's pack also carries a "Used outside this repository" group when its run pinned links, and
either its phase is `plan` or its step's role is `review`. Under the default workflow those are `plan`, the per-task
`review`, `branch_review`, `vuln_review` and the two doubt reviewers.

- **Which paths.** In a review step: the paths the run changed since `base_sha`, and the task's `Files:` paths for a
  per-task review. In a `plan` step, where nothing is changed yet: the paths of the pack's own file and symbol lines,
  so the planner sees who uses the files it is pointed at.
- **Lines.** One line per row, the same text as `graph impact`'s, grouped by repository with its indexed commit. At
  most 10 lines, then "and N more: `{graph_cmd} impact`". With links pinned and no row, one line: "none in the N other
  repositories of the workspace (as last indexed)".
- **The cap.** The group is rendered first in the pack and counts toward `memory.context_max_tokens`. K2's lines are
  dropped from the bottom before any impact line is; past the cap, impact lines are dropped from the bottom too, with
  `memory_truncated`. The node ids in `context_injected` gain the rows' ids (`link:<provider repo>:<consumer repo>:<n>`).
- **The check.** Every value of a row passes the proposal's character set and length before it is rendered (K2's
  `SAFE_ID` and its path rule). A row with a value that fails is dropped and counted in the "and N more" line, never
  escaped. A repository label that fails is shown as its id's hash part (`repo-<8 hex>`), so a consumer is never
  hidden by its folder's name.

### 7. The PR body section

`render_pr_body` gains a "Cross-repository impact" section after Conformance, for a run that pinned links. It is
computed from the run's `links.sqlite` and the paths changed since `base_sha` when the body is written, so the early
draft and the final body can differ, and both come from the rows pinned at the start.

- **Content** (decision 5). One line saying where the rows come from ("From the workspace index on the machine that
  ran this run; each repository as it was last indexed. Nothing was changed in those repositories."). Then, per
  consuming repository: its label, its indexed commit and date, its rows (as in `graph impact`, at most 20, then
  "and N more"), and one command to run there:

  ```
  In app: agentflow backlog add impact-20261129-1012 --title "Check toylib's change (agentflow run 20261129-1012)" --notes "app/main.py, pyproject.toml use toylib/greet.py"
  ```

- **No local path.** The section names no absolute or `~` path, no `-C`, and no file of this machine outside the two
  repositories' trees. The repository is named by its label, which is its folder name.
- **Quoting.** Every value in the command passes the safe sets, and the command is built with `shlex.quote`. The
  runner never runs it.
- **None.** With links pinned and no row: "No consumer in the N other repositories of the workspace (as last
  indexed)." With no links pinned, there is no section.
- **The record.** `impact_listed` (repositories, rows, paths, the rows' digest), recorded when a body with the section
  is written and its digest differs from the last `impact_listed` of the run.

Publishing the section puts a sibling's label, paths and lines in this repository's pull request, whatever the two
repositories' visibility on GitHub. A repository stays out of every other repository's PR body with `graph.share:
none`. The playbook says so in §17 and §18.

### 8. `--all`

`graph build --all` and `graph status --all` run over the workspace's repositories, the way `_run_all` does for the
other views, with two differences: they include `not_set_up` repositories when `workspace.graph` is on, and they end
with the links.

- **`graph build --all`** builds each indexed repository (section 1) in turn, printing one block each, then prints the
  relink's summary (pairs joined, pairs unchanged, rows, notes). It refuses inside a run, as `graph build` does. It may
  download the worker's pinned packages, as `graph build` may. A repository that fails is one error line and does not
  stop the others.
- **`graph status --all`** prints each indexed repository's status, then the links': each pair's rows and notes, each
  repository's indexed commit and date, and the oldest one.
- **`graph build`** in one repository builds it when it is indexed (section 1) and relinks it when it is linked. In a
  repository with no pack it works only when `workspace.graph` is on and the workspace holds it; otherwise it says
  why. In a pack with `graph.enabled` off and `workspace.graph` on, it builds (it printed `graph_report.OFF` before).

`query`, `show`, `why` and `impact` take no `--all`.

### 9. Config keys

Each ships with its Settings entry, `validate` checks, a `test_config_edit.py` case and a playbook §14 line.

| Key | Layer | Default | Values | Settings |
|---|---|---|---|---|
| `workspace.graph` | user | `false` | `true`, `false` | hand-edited only: not in `USER_FIELD_KEYS` (it widens what crosses repositories, as `hitl.notify` widens what runs), and covered by the pack page's protected `workspace` block |
| `graph.share` | pack | `interface` | `none`, `interface` | `_PROTECTED_KEYS` (proposal §11: it widens what leaves a repository) |

`workspace.graph` joins `layers.USER_KEYS` and `WORKSPACE_KEYS`, so a pack that sets it gets the same refusal as a
pack that sets `workspace.roots`. `validate` refuses a `graph.share` value other than the two, and says that `all`
is not built yet when a pack writes `all`.

### 10. Events

- `graph_pinned.links` (section 4).
- `graph_stale` with reason `links: <reason>` (section 4).
- `impact_listed` (section 7), the proposal's event.
- `context_injected.ids` holds the impact rows' ids (section 6).

No new signal. The proposal's criterion 5 is a test, not a scorecard metric.

## K3b, sketched (its own spec)

K3b adds the `contract` extractor: OpenAPI 3 documents (YAML or JSON) and `*.proto` files, then attribute and
decorator routes (ASP.NET, Spring, FastAPI, Flask, NestJS), as `route` nodes and `provides` keys (an HTTP method and
path template, a proto package and service). It runs in the worker like every other parse. It feeds the offer of
section 2, and K3a's linker, its rows, `graph impact`, the block and the PR section take its keys with no change but
a table row. Its spec settles what asks for a route on the consumer side: the proposal names "a client call to a
literal path" as `heuristic`, and imperative calls are what its decision 13 leaves out, so that is K3b's first open
question.

## Security

K3a opens the channel the proposal's §5 describes: a run in repository A is told indexed facts about repository B.
The rules, each tested:

- **Two gates and a fail-closed share.** Nothing crosses unless the user's `workspace.graph` is on and neither side's
  `graph.share` is `none`. A sibling's share that cannot be read, or holds an unknown value, is `none`.
- **No free text crosses** (Assumption 4). A row holds a label, a path, a line, a key, a grain, a confidence, a commit
  and a date, each checked against a fixed set and length. A sibling's doc text, titles, signatures and docstrings are
  never read for a row.
- **A sibling store is hostile input.** It may have been rewritten by a build-role session of the sibling's own runs
  (K2's known limit 19) or by anything else that can write the user's state dir. It is opened read-only with K1's
  hardening, a value that fails its check drops its row, and every read is capped. The same holds for
  `links.sqlite`.
- **No file access to the sibling.** A run gets no path on disk of another repository: no absolute path, no `-C`, no
  `--add-dir`. The runner reads the sibling's published store and its pack's `graph.share` line, and never a file of
  its tree. (A build-role session under `bypassPermissions` could already read any file the user can; K3a gives it
  no new reach.)
- **The PR body is published.** The section carries no local path, its values pass the safe sets, the command is
  quoted and never run. Its rows reach GitHub in A's pull request, and the playbook says what `graph.share: none` is
  for.
- **The new files are denied to agents.** Every run call's `--settings` gains `Edit(<user state root>/graph/**)`
  beside K2's `Edit(<state dir>/graph/**)`. The run's `links.sqlite` lies under the runs root, which is already
  denied.
- **Touched security paths:** `layers.py` (`workspace.graph` in `USER_KEYS`) and `agents.py` (the two allow rules and
  the deny rule). The plan uses `security-and-hardening`, and the change is reviewed with the `security-auditor` agent.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_link.py agentflow/tests/test_graph_workspace.py agentflow/tests/test_graph_impact.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_pin.py agentflow/tests/test_context_pack.py agentflow/tests/test_agents.py agentflow/tests/test_graph_build.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_layers.py agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # before the PR
uvx ruff@0.17.4 check .
bin/agentflow validate
agentflow graph build --all && agentflow graph impact --path agentflow/graph_model.py   # by hand, with workspace.graph on
```

## Project structure

```
agentflow/graph_link.py        the offer, the ask and the join (pure, new)
agentflow/graph_workspace.py   which repositories are indexed and linked, the share reader, sibling stores, links.sqlite, the relink (new)
agentflow/graph_impact.py      changed paths and rows into the two groups (pure, new)
agentflow/graph_resolve.py     the bare specifier's `pkg:npm/<package>` want
agentflow/graph_store.py       the offer and ask reads, the digests in meta
agentflow/graph_build.py       a repository with no pack; the relink after a build
agentflow/graph_pin.py         the run's links.sqlite; removed with the snapshot
agentflow/graph_lane.py        the impact group for plan and review prompts
agentflow/context_pack.py      the group rendered first, inside the cap
agentflow/graph_report.py      impact's text and JSON, status --all, build --all
agentflow/feature_lane.py      the PR section and impact_listed
agentflow/agents.py            the two allow rules, the links deny rule (security overlay)
agentflow/layers.py            workspace.graph (security overlay)
agentflow/config.py, config_edit.py, defaults/config.yaml   graph.share, workspace.graph, validate
agentflow/flow.py              graph impact; graph build|status --all; build with no pack
agentflow/tests/fixtures/workspace/   toy repositories: a provider, a consumer of its PyPI and npm packages, and a
                               repository that imports a same-named module with no dependency (new)
agentflow/tests/test_graph_link.py, test_graph_workspace.py, test_graph_impact.py   (new)
docs/agentflow-playbook.md §14, §17, §18; ARCHITECTURES.md; CLAUDE.md; CHANGELOG.md; the proposal's "As built" list
```

## Code style

The repository's own: stdlib plus `pyyaml`, type hints, a one-line imperative docstring that states the rule, a pure
rule module beside the code that acts on it, and "never raises" on a fail-open path.

```python
def link(provider: Offer, consumer: Ask) -> list[Row]:
    """The rows that join what `consumer` asks for to what `provider` offers: a package row for each dependency on a
    package the provider declares, and a file row for each import of that package's modules that the consumer cannot
    resolve itself. A module is linked only through a package dependency. Pure: the same sets give the same rows."""
```

## Testing strategy

No test calls a model or GitHub. The workspace tests copy `fixtures/workspace/` into temp git repositories and point
a temp user file's `workspace.repos` at them.

- **Linker** (sets in, rows out): for each of the five ecosystems, a package row and the file or module rows; a
  module key with no package dependency gives none; a key the consumer provides itself gives none; a key two provider
  files offer gives none; a coarse consumer file gives `heuristic`; the caps cut and count.
- **The bare specifier**: `toy-greet`, `toy-greet/sub`, `@scope/name/x` want their package key; `./x`, `node:fs`,
  `/abs` and a malformed name want nothing; in-repository edges are unchanged; the upgrade re-resolves the JavaScript
  and TypeScript files and hands the worker no blob.
- **Which repositories**: with `workspace.graph` on, a no-pack repository and a `graph.enabled: false` pack are built
  and linked, and nothing is written in either checkout; with it off, neither is, and no sibling store is opened. A
  share of `none` on either side, an unreadable sibling pack, and `share: all` each give no rows.
- **Relink**: a build with no change to the offer or the ask joins no pair; a changed key re-joins only the pairs of
  that repository; a sibling that left the workspace loses its rows; a missing, corrupt or old-schema sibling store
  is skipped with a note.
- **Pin**: a run in the provider records `graph_pinned.links` and has `links.sqlite` in its directory; after the
  consumer is changed and rebuilt, the run's rows are unchanged through a resume; a held links lock, a past deadline
  and a corrupt sibling each give `graph_stale` (`links: …`) and a run that reaches `done`; the terminal status
  removes the file.
- **Impact**: `--path`, the default diff, `--base`; the two groups and their caps; `--json` has the same rows; inside a
  run it reads the pinned files only; with the setting off the second group says why.
- **Block**: the plan and review prompts carry the group and the other K2 pack prompts do not; the group survives the
  cap before K2's lines; a planted sibling value with a sentence in it never reaches a prompt; a label that fails the
  set is shown as `repo-<hash>`.
- **PR body**: the section's rows and command; no absolute path, `~` or `-C` in the body (checked against the temp
  repositories' paths); no section without pinned links; `impact_listed` once per distinct digest.
- **Rules**: a read-only role's `--settings` holds the seven allow rules and both graph deny rules; with the graph off,
  an empty `{graph_cmd}` or an unsafe path, it holds K2's rules exactly.
- **Config**: both keys' `validate` errors, `workspace.graph` refused in a pack and absent from the Your settings form,
  `graph.share` refused by the pack page, the `test_config_edit.py` cases.
- **Unchanged**: with `workspace.graph` off, every K2 prompt and PR body the suite pins is byte-identical, the golden
  `explain` files do not change, and `test_portability.py` passes.

## Boundaries

- **Always:** the proposal's and K2's Boundaries; read a sibling only through its published store and its pack's
  share line; check every sibling value against the safe sets; show each sibling's indexed commit and date; pin the
  run's links once and never refresh them; fail open with an event; fail closed on an unreadable share; give each new
  key its four companions; bump the version and the changelog in the PR.
- **Ask first:** letting any text of a sibling (a doc, a title, a signature) reach a prompt or a PR body; `graph.share:
  all`; linking a module without a package dependency; building a sibling at a run's start; adding `--all` to
  `query`, `show`, `why` or `impact`; putting `workspace.graph` on the Your settings form; letting a condition, a guard,
  a gate or an obligation read the links.
- **Never:** open, read or write a file of a sibling's tree; give a run a sibling's path on disk; put a local path in a
  PR body; run the ready command; start a run in another repository or block one on impact; fetch from a remote to
  build or link; let an agent build or write the links; change the golden `explain` files.

## Success criteria

1. **Consumers are named** (the proposal's criterion 5). In the fixture workspace, a run in the provider that changes
   `toylib/greet.py` lists the consumer's importing file and line, and its `pyproject.toml`, in its `plan` prompt's
   pack, its review prompts' pack and its PR body; a change to the npm package's file lists the consumer's JavaScript
   file. With `workspace.graph` off, or `graph.share: none` on either side, none of the three lists anything, and no
   `graph impact` row names the other repository.
2. **No link without a dependency.** The fixture repository that imports a same-named module but declares no
   dependency on the provider gets no row.
3. **A run sees one set of links.** After the consumer changes and is rebuilt, the run's every impact group and its PR
   section still come from the rows pinned at its start, through a resume.
4. **Fail open, fail closed.** A corrupt sibling store, a held links lock, a past deadline and a missing
   `links.sqlite` each leave a run that reaches `done` with a `graph_stale` event; an unreadable sibling share gives no
   row of that sibling.
5. **Nothing of a sibling's prose crosses, and no local path leaves the machine.** Across the fixture runs, every
   value from a sibling in a prompt or a PR body is a label, path, line, key, grain, confidence, commit or date, and the
   PR body holds no path of the machine.
6. **The workspace is indexed.** With `workspace.graph` on, `graph build --all` builds the no-pack and the graph-off
   repositories and links them, writing nothing in their checkouts; a second `graph build --all` with no new commit
   parses nothing and joins no pair.
7. **A reviewer can ask.** A read-only role's argv allows `graph impact` with the pinned path, and the command reads the
   run's pinned rows.
8. **Off means unchanged.** The full suite passes, the golden `explain` files are byte-identical, and `ruff`, `validate`
   (0 warnings), `test_portability.py` and `test_packaging.py` pass.

## Amendments to the proposal (recorded in its "As built in K3a" list)

1. **K3 is two slices.** K3a (this spec) links what the index already holds; K3b adds the `contract` extractor.
   Proposal criterion 5 is K3a's.
2. **A dedicated fixture workspace** (Assumption 6), not the two fixture packs.
3. **A consumer is a file, joined through stored wants and gated by a package dependency** (decision 2). Proposal §5's
   "exported symbols" are not linked as symbols: a row names the file that imports the module or package.
4. **`graph.share` ships with `none` and `interface` only.** `all` comes with the first slice that reads a sibling's
   docs (K4's evidence). A pack that writes `all` gets a `validate` error, so no pack relies on a value with no effect.
5. **No free text of a sibling crosses** (Assumption 4). The proposal lets docs cross under `all` through an explicit
   `graph show`; K3a has no such path.
6. **A pack with `graph.enabled` off is indexed as a sibling under `workspace.graph`** (decision 3). Proposal §5 and
   decision 3 speak only of repositories with no pack.
7. **`graph impact` joins the read-only allow rule** (decision 4), which K2's spec listed under "Ask first".
8. **The PR's ready command names the repository instead of `-C <path>`** (decision 5), so no local path is
   published.
9. **The resolver's `impact` evidence and the dashboard rescan's relink are left out** (Objective, "Not in K3a").
10. **The image, compose, submodule and workflow rows of proposal §5's table have no extractor,** since K1's manifest
    extractor reads none of them; they are out of K3a and K3b.

## Decisions (asked 2026-11-29, in the spec session)

1. **Split K3 into K3a and K3b.** The contract extractor is about K1b's size (new walkers in four languages), and
   linking over packages and imports is useful and testable without it.
2. **A consumer is named by file, and only through a package dependency.** File rows come from stored wants; a module
   is linked only when the consumer's manifest depends on the provider's package. No ungated name matches.
3. **Under `workspace.graph`, a pack with `graph.enabled` off is indexed as a sibling.** `graph.enabled` decides only
   what that repository's own runs do; `graph.share: none` is the opt-out.
4. **Read-only sessions may run `graph impact`,** against the run's pinned files only.
5. **The PR section has the full rows and no local path.** The ready command names the repository to run it in.

Settled in this spec without a question, for review: no sibling free text (Assumption 4); `share: all` deferred
(amendment 4); a run's start relinks its own repository but builds no sibling (section 4); the share gate fails
closed (section 1); the resolver evidence and the rescan's relink are out (amendment 9).

## Open Questions

None open. The numbers (5,000 rows a pair, 50 repositories, 20 rows and 10 repositories in a view, 10 lines in the
block) are starting values, like the proposal's decision 18.

## As built in K3a (2026-11-29)

Where slice K3a, as built (release 3.22), differs from or adds to the text above. Items 1 to 10 are the amendments
above, as built; the rest are details that planning, implementation and review settled. The proposal's "As built
in K3a" list carries the same items.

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

## Next step

`writing-plans` for `docs/plans/<date>-knowledge-graph-k3a.md`, with `security-and-hardening`. It changes `layers.py`
(`workspace.graph`) and `agents.py` (the allow and deny rules), which are on the security overlay's list, and it puts
another repository's facts in front of a run's sessions and in a published PR body.
