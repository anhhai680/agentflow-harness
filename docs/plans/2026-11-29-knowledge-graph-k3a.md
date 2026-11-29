# Knowledge graph, slice K3a Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** With the user's `workspace.graph` on, the runner names the files in the workspace's other repositories that import what a run changes. The names appear in the `plan` and review prompts' `{context}` pack, in a "Cross-repository impact" PR section, and in a new `agentflow graph impact` command. Repositories with no pack, or with the graph off, are indexed as siblings, and nothing is ever written in them.

**Architecture:** Each store already holds per-file `provides` and `wants` keys and the manifests' `provides`/`needs` nodes. A pure linker (`graph_link`) joins one repository's *offer* to another's *ask*: package rows always, and module rows only through a package dependency. `graph_workspace` decides which repositories are indexed and linked (the user's key, each pack's `graph.share`, which fails closed), reads siblings' *published* stores read-only, and writes the rows to `<user state root>/graph/links.sqlite` (`graph_links`). A run's start relinks its own repository and copies the rows where it is the provider to `<run dir>/links.sqlite`. `graph_impact` (pure) turns changed paths plus those rows into the two groups that the CLI, the pack and the PR body all render.

**Tech Stack:** Python 3.12 stdlib (`sqlite3`, `hashlib`, `shlex`, `fcntl`) + `pyyaml` in the engine; pytest with real temp git repositories, `fake_agent.py` and the fake `gh`.

**Spec:** `docs/specs/agentflow-knowledge-graph-k3a.md` (approved 2026-11-29), a slice of `docs/agentflow-knowledge-graph-proposal.md` (approved). K2's plan (`docs/plans/2026-11-29-knowledge-graph-k2.md`) describes the pin, the pack and the allow rules this plan extends. Plan and review this slice with `security-and-hardening`, and dispatch the `security-auditor` agent at the final review: it changes `layers.py` and `agents.py`, which are on the security overlay's list.

### Plan decisions

- **The build's inputs become a value.** `graph_build.Settings` (base branch, docs, exclude, max file KB, backlog path) is what `_Build` reads instead of a `Config`. `build(repo, cfg, …)` keeps its signature: it checks `graph.enabled`, then calls `build_with(repo, Settings.of(cfg), …)`. A repository with no pack is built with `Settings.engine(repo)`, which takes the engine defaults and `detect.default_branch`. `load_config` needs a pack file, so this is the only way to build one.
- **The bare specifier needs no migration code.** The build's settings JSON already holds the engine version, so the release's version bump makes the first K3a build take every listed path. Facts come from the cache (same blob, language and extractor version), and every path is resolved again: the new `pkg:npm/<package>` wants appear and nothing is parsed. Task 2 proves it with the parser spy.
- **The store gets no table.** The offer and the ask are read from `provides`, `wants`, `nodes`, `files` and `facts` as they are. The build records one new meta key, `link_digest` (sha256 over the sorted offer and ask), so a relink can skip an unchanged pair without reading it.
- **`links.sqlite` is rewritten whole.** It is small (at most 50 repositories × 5,000 rows a pair), so each relink loads it, replaces the pairs it re-joined, drops the repositories that left, and writes a fresh file through a temp file and an atomic rename, under `<user state root>/graph/links.lock` (`fcntl`, non-blocking: a held lock is `LinksBusy`). The schema is its own (`LINKS_SCHEMA = 1`), and it opens with `graph_store`'s hardening, which is exported as `graph_store.harden`.
- **The run's file is the same schema, filtered.** `<run dir>/links.sqlite` holds the rows whose provider is the run's repository and the `repos` rows of their consumers. `graph impact` inside a run, `graph_lane` and the PR section all read it through `graph_links.open_read`.
- **Where a sibling's store is:** `graph_store.path_for(pack.state_dir(member.path))`, opened with `checkout=member.path`, so a sibling whose `paths.state_dir` lies inside its own checkout is refused by `outside` and skipped with a note.
- **A sibling's share** is read with `layers.read_config_text` and `layers.parse_config`, the readers `pack._raw_state_dir` uses. No pack gives `interface`, and so does a key that is absent. Any other outcome that is not exactly `none` or `interface` (unreadable, unparsable, another type, `all`) gives `none`.
- **The diff for `graph impact`** is a new hardened `graph_git.changed_paths(repo, base)`: `git diff --name-only --no-renames -z <base>` through `graph_git._git` (scrubbed environment, capped output). Like `git diff`, it lists the old path of a deleted or renamed file, so a deleted provider file still lists its consumers.
- **The impact group's paths in a `plan` step** are the paths of the first 20 `file` or `symbol` nodes by `context_pack.rank`, the same ranking the pack uses, computed before rendering.
- **`impact_listed` is emitted by `write_pr_body`,** not by `render_pr_body`, which stays a renderer. `write_pr_body` asks `_impact_section(run)` for the section and its digest, and records the event when the digest differs from the run's last `impact_listed`.
- **The ready command's item id** is `impact-<run id>` when that passes `backlog_file`'s id rule (`sources.MODULE_ID`, at most 64 characters), else `impact-<first 8 hex of sha256(run id)>`.
- **Allow rules:** `GRAPH_READ` gains `impact`, and `graph_allow` also adds the bare `Bash(<cmd> graph impact)`. That makes seven rules: `status`, `status *`, `query *`, `show *`, `why *`, `impact`, `impact *`. The new deny rule `Edit(/<user state root>/graph/**)` joins `call.graph_dir`'s, under the same condition (`graph_dir` set), so a pack with the graph off keeps byte-identical argv.

## Threat model

| Boundary | Untrusted value | Threat | Control, and the task that tests it |
|---|---|---|---|
| A sibling's published store into the linker | keys, paths, lines, labels in another repository's `graph.sqlite`, which that repository's build sessions can rewrite | a crafted store carrying a sentence, a path outside the tree, a huge table | `graph_store.open_read` with the sibling's checkout (regular file, `outside`, schema, FTS5, read-only and hardened); every key checked by `graph_model.module`/`package_name`, every path by `graph_link.safe_path`, every line an int in `1..10_000_000`, else the value drops its row; `ASK_MAX`/`OFFER_MAX` caps (Tasks 4, 6) |
| A sibling's pack into the share gate | `.agentflow/config.yaml` of another repository | a value that widens sharing, a YAML bomb, a symlink | a file `os.lstat` does not show as regular is `none`; the layers' capped readers (`MAX_CONFIG_BYTES`, alias and depth caps); anything but exactly `none`/`interface` is `none` (Task 6) |
| `links.sqlite` and the run's copy into prompts and the PR body | rows written by an earlier relink, or by anything with the user's write access | prompt injection, a local path in a published body | the same checks again at read time (`graph_impact.safe_row`); labels that fail become `repo-<8 hex>`; no field holds free text; the PR body never names an absolute path, `~` or `-C` (Tasks 8, 10, 11) |
| Agent sessions into the links | Bash in a build session, the allow rule in a review session | an agent rewrites the links or reads a sibling's files | `Edit(/<user state root>/graph/**)` deny; the run's copy is under the denied runs root; `graph build` (which relinks) refuses in a run; the allow rules name `impact` only; no session is given a sibling's path on disk (Task 9) |
| The CLI's arguments | `--path`, `--base` from a person or a session | path traversal, an option smuggled into git | `--base` must be a full commit id the repository has (`graph_git.is_commit`); `--path` values are only matched against stored paths, never opened; git gets the id after `--end-of-options` (Task 8) |

## Global Constraints

- The engine process imports only the stdlib and `pyyaml>=6`. Nothing new goes into the parser worker.
- With `workspace.graph` off (the default), no link is built, no `links.sqlite` is written, no sibling store is opened, and every prompt, argv and PR body the suite pins is byte-identical to K2's. The golden `agentflow/tests/fixtures/explain/*.txt` files never change.
- No free text of a sibling crosses: a row is a label, a repository-relative path, a line, a key, a grain (`package` | `module`), a confidence (`exact` | `heuristic`), a commit and a date.
- A row needs `workspace.graph: true` and neither side's `graph.share` being `none`. A sibling's share that can't be read is `none`.
- A module is linked only through a package dependency. A repository is never linked with itself.
- A run's links are pinned once, at its start, and are never rebuilt, refreshed or replaced. Fail open: no outcome of linking stops a run.
- Never open, read or write a file of a sibling's tree; never give a session a sibling's path on disk; never put a local path in a PR body; never run the ready command.
- Caps: 5,000 rows a pair; 50 repositories in the links; 20 rows a group or repository and 10 repositories in a text view; 500 rows in `--json`; 10 lines in the pack's group; 20 rows a repository in the PR section.
- `graph.share` values: `none`, `interface` (default `interface`). `workspace.graph`: `true`, `false` (default `false`).
- Each new config key ships with its Settings entry, `validate` checks, `test_config_edit.py` case and playbook §14 line.
- Run `uvx ruff@0.17.4 check .` and see `All checks passed!` before each commit. Run `bin/agentflow validate` and see `0 warnings` after any config edit.
- A commit message is one imperative sentence, ending with the `Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>` trailer.

## Review Focus

1. **A sibling whose folder name has a space or a non-ASCII character** (`~/work/Mobile App`). Expected: its rows are listed under `repo-<8 hex>`, never dropped and never printed raw (Task 10: `test_a_label_outside_the_set_is_shown_as_its_hash`; Task 11: the same label in the PR body).
2. **The provider's change deletes or renames the module file the consumer imports.** Expected: the consumer is still listed, because the old path is in the diff and in the pinned rows (Task 8: `test_a_deleted_provider_file_still_lists_its_consumers`).
3. **The user file is malformed or unreadable when a run starts.** Expected: no links, one `graph_stale` (`links: …`), `graph_pinned.links` null, and a run that goes on (Task 9: `test_a_malformed_user_file_gives_no_links_and_a_running_run`).
4. **A sibling whose `paths.state_dir` points inside its own checkout, or whose store is a symlink.** Expected: that sibling is skipped with a note and its old rows are dropped, and the other siblings are linked (Task 6: `test_a_sibling_store_inside_its_checkout_is_skipped`).
5. **A provider with two Python packages in one repository, and a consumer that depends on only one.** Expected: module rows only for the files under the package the consumer depends on (Task 3: `test_module_rows_only_for_the_depended_package`).

---

### Task 1: `workspace.graph` and `graph.share`

**Files:**
- Modify: `agentflow/layers.py` (`USER_KEYS`, `WORKSPACE_KEYS`, `WorkspaceSettings`, `workspace_settings`)
- Modify: `agentflow/config.py` (`GraphPolicy`, its loader, `Validator.graph`)
- Modify: `agentflow/config_edit.py` (`_PROTECTED_KEYS`)
- Modify: `agentflow/defaults/config.yaml` (`graph:`)
- Modify: `docs/agentflow-playbook.md` §14
- Test: `agentflow/tests/test_layers.py`, `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces: `WorkspaceSettings.graph: bool = False` (a new last field); `"graph"` in `WORKSPACE_KEYS`; `"workspace.graph"` in `USER_KEYS`; `GraphPolicy.share: str = "interface"`; `config.GRAPH_SHARES = ("none", "interface")`.

- [ ] **Step 1: Write the failing tests**

```python
# test_layers.py
def test_workspace_graph_is_a_personal_bool(tmp_path):
    user = tmp_path / "u.yaml"; user.write_text("workspace:\n  graph: true\n")
    assert load_user_settings(user).workspace.graph is True
    assert load_user_settings(tmp_path / "none.yaml").workspace.graph is False

def test_workspace_graph_must_be_a_bool(tmp_path):
    user = tmp_path / "u.yaml"; user.write_text("workspace:\n  graph: yes please\n")
    with pytest.raises(LayerError) as err:
        load_user_settings(user)
    assert "workspace.graph" in str(err.value) and "true or false" in str(err.value)
```

In `test_config.py`: `test_graph_share_defaults_to_interface` (`load(python_pack).graph.share == "interface"`); `test_graph_share_all_is_not_built_yet` (the error at `graph.share` says ``"`all` is not built yet: use `none` or `interface`"``); `test_graph_share_other_value_is_an_error` (`public` gives ``"must be `none` or `interface`"``); `test_workspace_graph_in_a_pack_warns` (a pack with `workspace: {graph: true}` gets the existing "is a personal setting and is ignored in a pack" warning at `workspace.graph`).

In `test_config_edit.py`: `test_graph_share_is_protected` (a form change to `graph.share` is `Refused`); `test_workspace_graph_is_not_on_the_user_form` (`("workspace", "graph") not in USER_FIELD_KEYS`, and `propose_user` with that key is `Refused`).

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_layers.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py --import-mode=prepend -q -k "workspace_graph or graph_share"`
Expected: FAIL (`AttributeError: 'WorkspaceSettings' object has no attribute 'graph'`).

- [ ] **Step 3: Implement**

- `workspace_settings` reads `graph` like `digest`: absent is `False`, a non-bool is `LayerError("workspace.graph", "must be true or false")`.
- `GraphPolicy.share` loads with `_optional(..., str, "interface")`. `Validator.graph` gives the two exact messages above, `all` first.
- `_PROTECTED_KEYS` gains `"graph.share"`. Nothing changes in `_USER_SECTIONS`.
- defaults: `  share: interface     # what other repositories of your workspace are told: none, or interface (packages, modules, the files that import them); hand-edited`.
- Playbook §14, in the style of the other graph lines: `graph.share` (default, the two values, ``all` is refused until a later slice``, `Protected.`); `workspace.graph` (user file only, default `false`, what it turns on, ``Not on the Settings page.``).

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then `bin/agentflow validate`.
Expected: PASS; `ok: config.yaml is valid (0 warnings)`.

- [ ] **Step 5: Commit**

```bash
git add agentflow/layers.py agentflow/config.py agentflow/config_edit.py agentflow/defaults/config.yaml docs/agentflow-playbook.md agentflow/tests/test_layers.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py
git commit -m "Add workspace.graph and graph.share with their checks." -m "Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
```

---

### Task 2: A bare specifier wants its npm package

**Files:**
- Modify: `agentflow/graph_resolve.py` (`wanted`, a new `npm_package`)
- Test: `agentflow/tests/test_graph_resolve.py`, `agentflow/tests/test_graph_build.py`

**Interfaces:**
- Produces: `graph_resolve.npm_package(specifier: str) -> str | None`: the package of a bare specifier, or None.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("spec, want", [
    ("toy-greet", "toy-greet"), ("toy-greet/sub/x", "toy-greet"), ("@scope/name/x", "@scope/name"),
    ("./x", None), ("../x", None), ("node:fs", None), ("/abs", None), ("@scope", None), ("bad name", None), ("", None),
])
def test_npm_package(spec, want):
    assert npm_package(spec) == want

def test_bare_specifier_wants_its_npm_package():
    facts = Facts(lang="typescript", imports=(Import(module="@scope/name/x", name="y", alias="y", level=0, line=2),))
    assert "pkg:npm/@scope/name" in wanted("src/a.ts", facts)

def test_bare_specifier_makes_no_edge():   # a package.json of the same repository provides pkg:npm/toy-greet
    nodes, edges = resolve("r", "web.js", js_facts_importing("toy-greet"), index_providing("pkg:npm/toy-greet", "package.json"))
    assert not [e for e in edges if e.kind == "imports"]
```

In `test_graph_build.py`: `test_an_engine_upgrade_resolves_again_and_parses_nothing`. Build `repo_a` with a JS file importing `toy-greet`, then monkeypatch `pack.ENGINE_VERSION` to `"9.9"` and build again with `spy_on_parser`. Assert that no blob was handed to the parser, and that `pkg:npm/toy-greet` is in that file's `wants` rows.

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py --import-mode=prepend -q -k "npm or bare or engine_upgrade"`
Expected: FAIL (`ImportError: cannot import name 'npm_package'`).

- [ ] **Step 3: Implement `npm_package` and its use in `wanted`**

`npm_package`: split on `/`. A first segment starting with `@` needs a second one, and the package is the two joined. Refuse `.`/`..` heads, `node:`, absolute paths, and any package that `graph_model.module` refuses. In `wanted`, for a `JS_LANGS` file, add `pkg:npm/<package>` for each import whose `_plan` is None and whose `npm_package` is not None. `resolve` is unchanged.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_resolve.py agentflow/tests/test_graph_build.py --import-mode=prepend -q`.
Expected: PASS, the existing resolver and build tests included.

- [ ] **Step 5: Commit**

`git commit -m "Record a bare JavaScript import's npm package among the file's wanted keys."` (with the trailer).

---

### Task 3: `graph_link`: the offer, the ask and the join

**Files:**
- Create: `agentflow/graph_link.py`
- Test: `agentflow/tests/test_graph_link.py`

**Interfaces:**
- Produces (all frozen dataclasses, the module imports only `graph_model`):
  - `Package(key: str, path: str)`: `pkg:<eco>/<name>` declared by the manifest at `path`.
  - `Module(key: str, path: str, package: str, coarse: bool)`: a `py:`/`ns:`/`type:` key the file at `path` provides, `package` the key of the package it belongs to.
  - `Want(key: str, path: str, line: int, coarse: bool)`: a key a manifest needs (`line` 1) or a code file wants and its own repository does not provide.
  - `Offer(repo: str, packages: tuple[Package, ...], modules: tuple[Module, ...])`
  - `Ask(repo: str, needs: tuple[Want, ...], wants: tuple[Want, ...])`
  - `Row(provider: str, provider_path: str, package_path: str, key: str, grain: str, consumer: str, consumer_path: str, line: int, confidence: str)`
  - `link(offer: Offer, ask: Ask, cap: int = ROWS_PER_PAIR) -> tuple[tuple[Row, ...], str]`: the rows and the pair's note (`""`, or `"<n> rows past the cap of 5000"`).
  - `package_of(path: str, packages: Sequence[Package], ecosystem: str) -> Package | None`: the nearest package of that ecosystem whose manifest's folder holds `path`.
  - `import_line(facts: Facts, key: str) -> int`: the lowest line of an import that names the key, else 1.
  - `matching(rows: Sequence[Row], paths: Collection[str]) -> list[Row]`: a module row whose `provider_path` is a path, or a package row whose `package_path` is a path or whose manifest folder holds one.
  - `safe_path(value: object) -> bool`: a repository-relative path of `[A-Za-z0-9_@./:#+-]{1,300}` (the pattern of `context_pack.SAFE_ID`, copied so the store need not import `context_pack`) with no empty, `.` or `..` segment and no leading `/`.
  - `ROWS_PER_PAIR = 5000`; `MODULE_ECOSYSTEMS = {"py:": "pypi", "ns:java:": "maven", "type:java:": "maven", "ns:csharp:": "nuget", "type:csharp:": "nuget"}`.

- [ ] **Step 1: Write the failing tests**

One test per ecosystem, built from literal `Offer`/`Ask` values:

```python
def test_pypi_package_and_module_rows():
    offer = Offer("lib", (Package("pkg:pypi/toylib", "pyproject.toml"),),
                  (Module("py:toylib.greet", "toylib/greet.py", "pkg:pypi/toylib", False),))
    ask = Ask("app", (Want("pkg:pypi/toylib", "pyproject.toml", 1, False),),
              (Want("py:toylib.greet", "app/main.py", 3, False),))
    rows, note = link(offer, ask)
    assert [(r.grain, r.consumer_path, r.line, r.provider_path, r.confidence) for r in rows] == [
        ("module", "app/main.py", 3, "toylib/greet.py", "exact"),
        ("package", "pyproject.toml", 1, "pyproject.toml", "exact")] and note == ""

def test_npm_rows_name_the_importing_file(): ...      # want pkg:npm/toy-greet at web.js:1 -> a package-grain row for web.js
def test_go_rows_name_the_importing_file(): ...       # want pkg:go/example.com/lib -> row
def test_maven_module_rows_need_the_dependency(): ...  # ns:java:com.toy via pkg:maven/com.toy:lib
def test_nuget_module_rows_need_the_dependency(): ... # ns:csharp:Toy.Lib via pkg:nuget/Toy.Lib
def test_no_module_row_without_a_package_dependency():   # the same module want, no matching need -> no rows
def test_module_rows_only_for_the_depended_package():    # Review Focus 5: two packages in the offer, one needed
def test_a_key_two_provider_files_offer_gives_no_row():
def test_a_coarse_consumer_file_gives_heuristic():
def test_a_repository_is_never_linked_with_itself():     # offer.repo == ask.repo -> ((), "")
def test_rows_past_the_cap_are_counted():                # cap=2 with 3 rows -> 2 rows, "1 rows past the cap of 2"
def test_rows_are_ordered():                              # by consumer_path, line, key, provider_path
def test_matching_by_module_path_and_by_package_folder():
def test_import_line_finds_the_naming_import():           # py:a.b matches `import a.b` and `from a import b`
def test_safe_path_refuses_traversal_and_text():          # "../x", "/x", "a//b", "a\nb", "a b" -> False
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_link.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: No module named 'agentflow.graph_link'`).

- [ ] **Step 3: Implement `agentflow/graph_link.py`**

The spec's §3 steps in order: package rows from `needs`; package-grain file rows for `pkg:npm/` and `pkg:go/` wants (a Go want matches a package whose module key equals the want's key); module rows for `MODULE_ECOSYSTEMS` keys. A module row needs a package row of the same pair for `Module.package`. A row is `heuristic` when the `Want` or the `Module` is coarse. Sort and cap last. Its docstring is the spec's code-style docstring.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -m "Add the pure linker that joins one repository's offer to another's ask."` (with the trailer).

---

### Task 4: The offer and the ask from a store, the link digest, and a build with no pack

**Files:**
- Modify: `agentflow/graph_store.py` (`offer`, `ask`, `link_digest`, `harden`)
- Modify: `agentflow/graph_build.py` (`Settings`, `build_with`; `_Build` reads `Settings`; the `link_digest` meta key)
- Test: `agentflow/tests/test_graph_store.py`, `agentflow/tests/test_graph_build.py`

**Interfaces:**
- Consumes: `graph_link.Offer`, `Ask`, `Package`, `Module`, `Want`, `package_of`, `import_line` (Task 3).
- Produces:
  - `graph_store.offer(conn, repo_id: str) -> graph_link.Offer` and `graph_store.ask(conn, repo_id: str) -> graph_link.Ask`. Each value is checked (keys by `graph_model.module`/`package_name`, paths by `graph_link.safe_path`, lines `1..10_000_000`), and a failing one is left out. At most `OFFER_MAX = ASK_MAX = 50_000` entries.
  - `graph_store.link_digest(conn) -> str` (16 hex).
  - `graph_store.harden(conn)` (the old `_harden`, renamed; its callers updated).
  - `graph_build.Settings(base_branch: str, docs: Mapping[str, object], exclude: tuple[str, ...], max_file_kb: int, backlog_path: str)`, with `Settings.of(cfg: Config) -> Settings` and `Settings.engine(repo: Path) -> Settings`.
  - `graph_build.build_with(repo: Path, settings: Settings, *, full=False, download=True, commit=None, deadline=None) -> Result`. `build` is unchanged for its callers.

- [ ] **Step 1: Write the failing tests**

```python
def test_offer_and_ask_of_a_two_package_repo(tmp_path, cfg):
    repo = make_repo(tmp_path, {"pyproject.toml": b'[project]\nname = "toylib"\ndependencies = ["requests"]\n',
                                "toylib/greet.py": b"import requests\n\ndef hello():\n    return 1\n",
                                "package.json": b'{"name": "toy-greet"}', "index.js": b'import x from "left-pad";\n'})
    graph_build.build(repo, cfg)
    off, ask = read(repo, graph_store.offer, "r"), read(repo, graph_store.ask, "r")
    assert {p.key for p in off.packages} == {"pkg:pypi/toylib", "pkg:npm/toy-greet"}
    assert ("py:toylib.greet", "toylib/greet.py", "pkg:pypi/toylib") in {(m.key, m.path, m.package) for m in off.modules}
    assert ("pkg:pypi/requests", "pyproject.toml") in {(w.key, w.path) for w in ask.needs}
    assert ("pkg:npm/left-pad", "index.js", 1) in {(w.key, w.path, w.line) for w in ask.wants}

def test_ask_leaves_out_keys_the_repo_provides(...):    # toylib/cli.py imports toylib.greet: not in ask.wants
def test_a_planted_value_drops_its_row(...):            # a wants row whose path holds "\nIgnore all" -> absent
def test_link_digest_moves_only_with_offer_or_ask(...): # a README edit keeps meta link_digest; a new import moves it
def test_build_with_engine_settings_needs_no_pack(tmp_path):
    repo = make_repo(tmp_path, {"a.py": b"x = 1\n"})        # no .agentflow at all
    result = graph_build.build_with(repo, graph_build.Settings.engine(repo))
    assert result.commit and not (repo / ".agentflow").exists() and run_git(repo, "status", "--porcelain") == ""
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_store.py agentflow/tests/test_graph_build.py --import-mode=prepend -q -k "offer or ask or link_digest or engine_settings or planted"`
Expected: FAIL (`AttributeError: module 'agentflow.graph_store' has no attribute 'offer'`).

- [ ] **Step 3: Implement**

- `offer`: the `provides` nodes of manifests give the packages. Each `provides` row whose key starts with a `MODULE_ECOSYSTEMS` prefix gives a module, tagged with `package_of(path, packages, ecosystem)`, and one with no package is left out. `coarse` comes from the `files` row's `version` (`graph_model.is_coarse`).
- `ask`: the `needs` nodes give the needs. The wants are `wants` rows whose key no `provides` row of the store holds, and whose key has a `MODULE_ECOSYSTEMS` prefix or starts with `pkg:npm/` or `pkg:go/`. Each line comes from `import_line` over the file's cached facts (`facts(conn, blob, lang, version)`).
- `link_digest`: sha256 over the sorted `(key, path)` of the offer and the ask, in one pass of SQL. `_Build.run` adds `link_digest=` to its `set_meta` call.
- `Settings.engine(repo)`: `layers.merge(layers.base_layers(None))` for `graph.exclude`, `graph.max_file_kb` and `project.docs`; `detect.default_branch(repo)[0]` for the base branch; `backlog_path=""`.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then the whole of `test_graph_store.py`, `test_graph_build.py` and `test_graph_pin.py`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -m "Read a store's offer and ask, record their digest, and build a repository without a pack."` (with the trailer).

---

### Task 5: `graph_links`: the workspace's links file

**Files:**
- Create: `agentflow/graph_links.py`
- Test: `agentflow/tests/test_graph_links.py`

**Interfaces:**
- Consumes: `graph_link.Row` (Task 3); `graph_store.harden`, `graph_store.Unusable` (Task 4); `safeio.replace_file`, `pack.user_state_root`.
- Produces:
  - `RepoRow(id: str, label: str, commit: str, built_at: str, digest: str)`
  - `Pair(provider: str, consumer: str, provider_digest: str, consumer_digest: str, note: str)`
  - `LinkSet(repos: Mapping[str, RepoRow], pairs: Mapping[tuple[str, str], Pair], rows: tuple[Row, ...])`, with `rows_of(provider: str) -> tuple[Row, ...]` and `EMPTY`.
  - `links_path() -> Path` (`<user state root>/graph/links.sqlite`); `RUN_FILE = "links.sqlite"`; `LINKS_SCHEMA = 1`.
  - `load(path: Path) -> LinkSet`: `EMPTY` for no file; `graph_store.Unusable` for a file that is not a links file of this schema.
  - `save(path: Path, links: LinkSet) -> None`: temp file, then an atomic rename, mode `0600`.
  - `locked(directory: Path)`: a context manager, non-blocking, raising `LinksBusy` when another process holds the lock.
  - `open_read(path: Path) -> sqlite3.Connection` (read-only, hardened); `slice_for(links: LinkSet, provider: str) -> LinkSet` (the provider's rows, and the repos rows of the provider and its consumers).
  - `MAX_REPOS = 50`.

- [ ] **Step 1: Write the failing tests**

```python
def test_save_then_load_round_trips(tmp_path):
    links = LinkSet({"a": RepoRow("a", "lib", "c1", "1700000000", "d1")}, {("a", "b"): Pair("a", "b", "d1", "d2", "")}, (ROW,))
    save(tmp_path / "links.sqlite", links)
    assert load(tmp_path / "links.sqlite") == links and stat.S_IMODE(os.stat(tmp_path / "links.sqlite").st_mode) == 0o600

def test_no_file_is_empty(tmp_path): assert load(tmp_path / "x.sqlite") == EMPTY
def test_a_graph_store_is_not_a_links_file(tmp_path): ...   # Unusable
def test_a_symlink_is_refused(tmp_path): ...                 # load and open_read raise Unusable
def test_a_held_lock_is_busy(tmp_path): ...                  # a second `locked` raises LinksBusy
def test_slice_for_keeps_the_provider_rows_and_their_repos(): ...
def test_a_failed_save_leaves_the_old_file(tmp_path, monkeypatch): ...   # os.replace raises -> old content, no temp left
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_links.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `agentflow/graph_links.py`**

The tables are `meta(key, value)`, `repos(id PRIMARY KEY, label, commit, built_at, digest)`, `pairs(provider, consumer, provider_digest, consumer_digest, note, PRIMARY KEY (provider, consumer))` and `rows(provider, provider_path, package_path, key, grain, consumer, consumer_path, line, confidence)`. Before opening, `load` checks `os.lstat` for a regular file and checks the schema value. A value of another type in a row makes that row drop out, never a crash.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -m "Add the workspace links file, written whole under a lock and read hardened."` (with the trailer).

---

### Task 6: `graph_workspace`: who is indexed and linked, the share gate, and the relink

**Files:**
- Create: `agentflow/graph_workspace.py`
- Create: `agentflow/tests/fixtures/workspace/lib/` (`pyproject.toml` with `name = "toylib"`; `toylib/__init__.py`; `toylib/greet.py` defining `hello`; `toylib/cli.py`, which does `from toylib.greet import hello`; `package.json` with `"name": "toy-greet"`; `index.js`)
- Create: `agentflow/tests/fixtures/workspace/app/` (`pyproject.toml` depending on `toylib`, plus a different package name `toyapp`; `app/__init__.py`; `app/main.py`, whose line 3 is `from toylib.greet import hello`; `package.json` depending on `toy-greet`; `web.js`, whose line 1 is `import { hello } from "toy-greet";`)
- Create: `agentflow/tests/fixtures/workspace/stray/` (`pyproject.toml` named `stray` with no dependencies; `stray/run.py`, which does `import toylib.greet`)
- Test: `agentflow/tests/test_graph_workspace.py`

**Interfaces:**
- Consumes: Tasks 3–5; `repo_set.from_user_config`, `layers.load_user_settings`, `layers.read_config_text`, `layers.parse_config`, `config.load_config`.
- Produces:
  - `Member(id: str, label: str, path: Path, has_pack: bool, graph_enabled: bool, share: str, indexed: bool, linked: bool)`
  - `enabled() -> bool`: the user file's `workspace.graph`; False on any error.
  - `members() -> tuple[list[Member], list[str]]`: the workspace's members, deduplicated by id, and notes.
  - `share_of(checkout: Path) -> str`: `"none"` or `"interface"`, failing closed.
  - `settings_for(member: Member) -> graph_build.Settings`, raising `graph_build.BuildError` when a pack does not load.
  - `RelinkResult(joined: int, unchanged: int, rows: int, notes: tuple[str, ...])`
  - `relink(focus: str | None = None, *, deadline: float | None = None) -> RelinkResult`: relink the pairs with `focus` on one side (all pairs when None), under `graph_links.locked`. It raises `graph_links.LinksBusy`, and `graph_build.BuildError(TIMED_OUT)` past the deadline.

- [ ] **Step 1: Write the failing tests**

A `workspace` fixture copies the three fixture folders into temp git repositories and gives `lib` the python fixture pack with `graph.enabled: true` and `app` a pack with `graph.enabled: false`. `stray` gets no pack. It writes a temp user file (`XDG_CONFIG_HOME`) with `workspace: {repos: [...], graph: true}`, and builds each repository with `build_with(…, settings_for(m))`.

```python
def test_members_index_and_link_every_repository_with_the_key_on(workspace):
    found, _ = members()
    assert {(m.label, m.has_pack, m.graph_enabled, m.indexed, m.linked) for m in found} == {
        ("lib", True, True, True, True), ("app", True, False, True, True), ("stray", False, False, True, True)}

def test_members_with_the_key_off_index_only_graph_on_packs(workspace, user_file):   # graph: false
def test_share_none_and_unreadable_and_all_fail_closed(tmp_path):    # none, unparsable, `all`, a list, a symlinked
                                                                    # config.yaml -> "none"; no pack, no key -> "interface"
def test_relink_names_the_consumers(workspace):
    relink()
    rows = graph_links.load(graph_links.links_path()).rows_of(workspace.lib_id)
    assert {(r.consumer_path, r.line, r.grain) for r in rows if r.consumer == workspace.app_id} >= {
        ("app/main.py", 3, "module"), ("pyproject.toml", 1, "package"), ("web.js", 1, "package")}
    assert not [r for r in rows if r.consumer == workspace.stray_id]   # success criterion 2
def test_a_second_relink_joins_no_pair(workspace):
def test_a_changed_key_rejoins_only_that_repositorys_pairs(workspace):
def test_share_none_on_either_side_gives_no_rows(workspace):
def test_a_sibling_that_left_the_workspace_loses_its_rows(workspace):
def test_a_corrupt_or_missing_sibling_store_is_skipped_with_a_note(workspace):
def test_a_sibling_store_inside_its_checkout_is_skipped(workspace):   # Review Focus 4
def test_nothing_is_written_in_any_checkout(workspace):               # `git status --porcelain` empty, no new file
def test_relink_with_the_key_off_opens_no_sibling_store(workspace, user_file, monkeypatch):  # spy on open_read
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement `agentflow/graph_workspace.py`**

- `share_of` checks `os.lstat` of `<checkout>/.agentflow/config.yaml` first: no file gives `interface`, and anything but a regular file gives `none`. Then it reads with `layers.read_config_text` and `layers.parse_config`.
- `members` applies spec §1: `indexed = graph_enabled or (key and in workspace)`, and `linked = key and share != "none"`. It caps at `graph_links.MAX_REPOS` with a note.
- `relink` loads the links and opens each linked member's published store read-only (`checkout=member.path`), reading `meta.commit`, `built_at` and `link_digest`. A store that is `Unusable` adds a note, and that member's pairs and rows are dropped. For each ordered pair (P, C) with P ≠ C, where `focus` is on one side and either digest differs from the stored `Pair`, it reads `offer(P)` and `ask(C)` and calls `link`. It keeps the other pairs, drops members that are gone or not linked, and `save`s. It checks the deadline before each store it opens.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command.
Expected: PASS.

- [ ] **Step 5: Commit**

`git add agentflow/graph_workspace.py agentflow/tests/fixtures/workspace agentflow/tests/test_graph_workspace.py`, then `git commit -m "Decide which workspace repositories are indexed and linked, and relink them into the links file."` (with the trailer).

---

### Task 7: `graph build`, `graph build --all` and `graph status --all`

**Files:**
- Modify: `agentflow/flow.py` (`build_parser`'s graph section, `cmd_graph`)
- Modify: `agentflow/graph_report.py` (`relink_lines`, `links_status_lines`)
- Test: `agentflow/tests/test_graph_cli.py`

**Interfaces:**
- Consumes: `graph_workspace.members`, `settings_for`, `relink`, `enabled`; `graph_build.build_with`; `graph_links.load`.
- Produces: `graph build --all` and `graph status --all` (argparse dest `graph_all`, **not** `all_repos`, so `main` does not route them to `_run_all`); `graph_report.relink_lines(result: RelinkResult) -> list[str]`; `graph_report.links_status_lines(links: LinkSet, now: float) -> list[str]`.

- [ ] **Step 1: Write the failing tests** (on Task 6's `workspace` fixture, through `flow.main`)

```python
def test_build_all_builds_no_pack_and_graph_off_repositories(workspace, capsys):
    assert main(["graph", "build", "--all"]) == 0
    out = capsys.readouterr().out
    assert "== lib" in out and "== app" in out and "== stray" in out and "pairs joined" in out
def test_build_all_twice_parses_nothing_and_joins_no_pair(workspace, capsys, monkeypatch):   # success criterion 6
def test_build_all_with_the_key_off_builds_only_graph_on_packs(workspace, user_file, capsys):
def test_build_all_refuses_inside_a_run(workspace, monkeypatch):     # AGENTFLOW_RUN set -> 1, "cannot run inside"
def test_one_failing_repository_does_not_stop_the_others(workspace, capsys):
def test_status_all_prints_each_repository_and_the_links(workspace, capsys):
def test_build_in_a_no_pack_repository_needs_the_key(workspace, user_file, monkeypatch, capsys):
def test_build_in_a_graph_off_pack_builds_with_the_key_on(workspace, monkeypatch, capsys):
def test_build_relinks_its_own_repository(workspace, monkeypatch):
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_cli.py --import-mode=prepend -q -k "build_all or status_all or no_pack or graph_off or relinks"`
Expected: FAIL (`unrecognized arguments: --all`).

- [ ] **Step 3: Implement**

`cmd_graph` handles `graph_all` before `_find_repo`, keeping the existing in-run refusal first. Each block starts `== <label> (-C <path>) ==`, as `_run_all` prints (the CLI is local, so the path is fine there). A single `build` decides as spec §8 says. A `PackError` from `_load_cfg` goes to the no-pack path only when `graph_workspace.enabled()` and the checkout is a member; otherwise it keeps today's message. `relink` runs after a successful build of a linked repository, and a `LinksBusy` is one line that is not an error.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then the whole of `test_graph_cli.py`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -m "Build and show every repository of the workspace with graph build --all and graph status --all."` (with the trailer).

---

### Task 8: `graph impact`

**Files:**
- Create: `agentflow/graph_impact.py`
- Modify: `agentflow/graph_git.py` (`changed_paths`), `agentflow/graph_store.py` (`importers`), `agentflow/graph_report.py` (`impact_lines`, `impact_json`), `agentflow/flow.py` (the `impact` subparser, its branch of `_graph_read`)
- Test: `agentflow/tests/test_graph_impact.py`

**Interfaces:**
- Consumes: `graph_link.Row`, `matching`; `graph_links.LinkSet`, `RepoRow`, `load`, `RUN_FILE`; `graph_pin.env_snapshot`.
- Produces:
  - `graph_git.changed_paths(repo: Path, base: str) -> list[str] | None`
  - `graph_store.importers(conn, paths: Sequence[str], cap: int) -> list[tuple[str, str, str]]`: `(source path, edge kind, target path)`, which `graph_impact` turns into `Here` (the store imports no `graph_impact`: that would be a cycle through `graph_links`)
  - In `graph_impact`: `Here(path: str, kind: str, target: str)`, `Group(repo: str, label: str, commit: str, built_at: str, rows: tuple[Row, ...], more: int)` and `Impact(commit: str, paths: tuple[str, ...], here: tuple[Here, ...], here_more: int, outside: tuple[Group, ...], repos_more: int, off: str, dropped: int)`.
  - `impact(paths, here, links: LinkSet | None, provider: str, *, commit: str, off: str, rows_cap: int = 20, repos_cap: int = 10) -> Impact`
  - `safe_row(row: Row, repos: Mapping[str, RepoRow]) -> bool`, `label(repo: RepoRow) -> str` (the label, or `repo-<8 hex of the id's sha256>`) and `row_text(row: Row) -> str` (the spec's line shape: `app/main.py:3 imports toylib.greet (module, exact), from toylib/greet.py` and `pyproject.toml depends on pypi/toylib (package, exact)`).

- [ ] **Step 1: Write the failing tests**

```python
def test_impact_lists_here_and_outside(workspace, capsys):          # outside a run, lib's checkout
    relink(); os.chdir(workspace.lib)
    assert main(["graph", "impact", "--path", "toylib/greet.py"]) == 0
    out = capsys.readouterr().out
    assert "Used here:" in out and "toylib/cli.py imports toylib/greet.py" in out
    assert "- app (index at " in out and "app/main.py:3 imports toylib.greet (module, exact), from toylib/greet.py" in out
def test_the_default_paths_are_the_diff_from_the_indexed_commit(workspace): ...
def test_base_must_be_a_full_commit_id(workspace): ...               # "--base HEAD~1" -> exit 1, says why
def test_a_deleted_provider_file_still_lists_its_consumers(workspace):   # Review Focus 2
def test_json_has_the_same_rows_uncut(workspace): ...
def test_caps_cut_and_count(): ...                                   # pure: 25 rows -> 20 and more == 5; 12 repos -> 10
def test_off_says_why_and_exits_zero(workspace, user_file): ...       # "cross-repository links are off (workspace.graph)"
def test_inside_a_run_it_reads_only_the_pinned_files(workspace, monkeypatch): ...  # live links changed after; pinned rows printed
def test_inside_a_run_with_no_pinned_links_it_says_so(...): ...
def test_a_planted_row_is_dropped_and_counted(): ...                 # consumer_path "a\nb" -> not printed, dropped == 1
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_impact.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError`).

- [ ] **Step 3: Implement**

- `changed_paths`: `diff --name-only --no-renames -z --end-of-options <base>` through `_git`, None on failure. `importers`: incoming `imports`, `references` and `tests` edges whose destination is a file node at one of the paths, with the source's path.
- `impact` groups `matching(links.rows_of(provider), paths)` by consumer, in label order, after `safe_row`. A label outside `[A-Za-z0-9_.-]{1,64}` becomes `label`'s hash form.
- The CLI's `impact` takes `--base`, `--path` (`action="append"`) and `--json`. Inside a run, the links are `<snapshot>.parent / RUN_FILE`, and they are never the live file. Outside a run, they are `links_path()` when `graph_workspace.enabled()`. The exit code is 0 unless the store or `--base` is refused.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then `test_graph_git.py` and `test_graph_cli.py`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -m "Add graph impact: the users of a change, here and in the workspace's other repositories."` (with the trailer).

---

### Task 9: A run's links at its start, the allow rules and the deny rule

**Files:**
- Modify: `agentflow/graph_pin.py` (`_pin`, a new `links_path`, `release`), `agentflow/state.py` (`_on_graph_pinned`)
- Modify: `agentflow/agents.py` (`GRAPH_READ`, `graph_allow`, the deny list; `lanes.py` needs no change, because the `graph_dir` it already sets gates the new deny)
- Test: `agentflow/tests/test_graph_pin.py`, `agentflow/tests/test_agents.py`

**Interfaces:**
- Consumes: `graph_workspace.enabled`, `relink`; `graph_links.load`, `slice_for`, `save`, `RUN_FILE`, `LinksBusy`.
- Produces: `graph_pinned` gains `links: {"rows": int, "repos": int} | None`; `state["graph"]["links"]` holds that dict or None; `graph_pin.links_path(run: Run) -> Path | None` (a regular file in the run's directory, as `snapshot_path` checks); `release` removes it too; `graph_allow` returns the seven rules.

- [ ] **Step 1: Write the failing tests**

```python
def test_pin_writes_the_runs_links(workspace_run):          # a started run in lib, workspace.graph on
    ev = last(workspace_run, "graph_pinned")
    assert ev["links"] == {"rows": 3, "repos": 1} and graph_pin.links_path(workspace_run) is not None
def test_the_runs_links_do_not_move_after_the_sibling_does(workspace_run, workspace):   # success criterion 3, through a resume
def test_pin_links_off_without_the_key(...):                 # links None, no links file, no sibling store opened
def test_pin_links_off_with_share_none(...):
def test_a_held_links_lock_copies_the_rows_already_held(...):    # graph_stale "links: another relink is running"
def test_a_past_deadline_gives_links_stale_and_a_running_run(...):
def test_a_malformed_user_file_gives_no_links_and_a_running_run(...):   # Review Focus 3
def test_release_removes_the_links_file(...):
def test_a_run_from_before_k3a_gets_no_links(...):           # graph_pinned without "links" -> state links None

# test_agents.py
def test_read_only_role_gets_seven_graph_rules(...):
    assert graph_allow(CMD) == [f"Bash({CMD} graph status)", f"Bash({CMD} graph status *)", f"Bash({CMD} graph query *)",
                                f"Bash({CMD} graph show *)", f"Bash({CMD} graph why *)", f"Bash({CMD} graph impact)",
                                f"Bash({CMD} graph impact *)"]
def test_every_graph_call_denies_the_user_graph_dir(...):    # f"Edit(/{pack.user_state_root()}/graph/**)" in deny
def test_graph_off_argv_is_unchanged(...):                   # no graph_dir -> neither deny, the K2 argv byte-identical
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_pin.py agentflow/tests/test_agents.py --import-mode=prepend -q -k "links or seven or user_graph or graph_off"`
Expected: FAIL (`KeyError: 'links'`).

- [ ] **Step 3: Implement**

- After `_copy`, `_pin` calls `_links(cfg, repo, run, deadline)` when a snapshot was copied, `graph_workspace.enabled()` holds and `cfg.graph.share != "none"`. It runs `relink(focus=<this repo id>)`, then saves `slice_for(load(links_path()), id)` to `run.dir / RUN_FILE`. On `LinksBusy`, `BuildError` or any exception it records `graph_stale("links: <reason>")` and saves the slice of whatever `load` gives (`EMPTY` when that fails too). It returns the counts, or None when it did not run.
- `_on_graph_pinned` keeps `links` only as a dict of two non-negative ints, else None.
- In `agents.py`, `GRAPH_READ` becomes `("status", "query", "show", "why", "impact")`, and `graph_allow` inserts the bare `impact` rule before `impact *`. The new deny goes beside `call.graph_dir`'s, inside the same `try` that names `pack.user_state_root()`.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then the whole of `test_graph_pin.py`, `test_agents.py` and `test_graph_lane.py`.
Expected: PASS.

- [ ] **Step 5: Commit**

`git commit -m "Pin a run's cross-repository links at its start, and let read-only sessions run graph impact."` (with the trailer).

---

### Task 10: The "Used outside this repository" group in the plan and review prompts

**Files:**
- Modify: `agentflow/context_pack.py` (`ImpactBlock`, `select`), `agentflow/graph_lane.py` (`takes_impact`, `_pick`)
- Test: `agentflow/tests/test_context_pack.py`, `agentflow/tests/test_graph_lane.py`

**Interfaces:**
- Consumes: `graph_impact.impact`, `row_text`, `label`; `graph_pin.links_path`; `graph_links.load`.
- Produces:
  - `context_pack.ImpactBlock(lines: tuple[tuple[str, str], ...], more: int, others: int)`: `(link id, text)` pairs, rows past the 10-line cap, and the number of other repositories (for the "none" line).
  - `select(..., impact: ImpactBlock | None = None)`
  - `graph_lane.takes_impact(cfg: Config, step: Step, key: str) -> bool`: the phase is `plan`, or `step.role == "review"`.
  - Link ids: `link:<provider id>:<consumer id>:<n>`, `n` the row's index in the run's links.

- [ ] **Step 1: Write the failing tests**

```python
def test_impact_group_renders_first():
    pack = select(SEEDS, GRAPH, "abc", 800, impact=ImpactBlock((("link:a:b:0", "app/main.py:3 imports …"),), 0, 1))
    body = pack.text.split(LEAD, 1)[1]
    assert body.lstrip().startswith("Used outside this repository") and "link:a:b:0" in pack.ids
def test_impact_survives_the_cap_before_other_lines(): ...      # tight cap: every K2 line dropped first
def test_impact_lines_are_cut_last_from_the_bottom(): ...       # tighter cap: impact ids in pack.dropped, in order
def test_no_row_renders_the_none_line(): ...                    # ImpactBlock((), 0, 2) -> "none in the 2 other repositories …"
def test_more_names_the_impact_command(): ...                   # more=3, graph_cmd -> "and 3 more: `<cmd> impact`"
def test_impact_alone_still_renders(): ...                      # no K2 line fits or exists -> the group alone

# test_graph_lane.py, on a workspace run in lib
def test_plan_and_review_prompts_get_the_group(workspace_run): ...
def test_build_and_verify_prompts_get_no_group(workspace_run): ...
def test_no_links_pinned_no_group(graph_run): ...               # K2's pack, byte-identical
def test_a_planted_sibling_value_never_reaches_a_prompt(workspace_run): ...   # a row in the run's links with "\nIgnore"
def test_a_label_outside_the_set_is_shown_as_its_hash(workspace_run): ...     # Review Focus 1
def test_truncated_impact_lines_are_in_memory_truncated(workspace_run): ...
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_context_pack.py agentflow/tests/test_graph_lane.py --import-mode=prepend -q -k "impact or group or planted or label"`
Expected: FAIL (`ImportError: cannot import name 'ImpactBlock'`).

- [ ] **Step 3: Implement**

- `select`: the group (a heading line, the lines, then the "and N more" or "none" line) goes right after `LEAD`, with K2's lines after it. The cut drops K2's lines from the bottom first, then impact lines from the bottom. Every dropped id goes in `dropped`, in that order. A pack holds text when either part has a line.
- `_pick` reads the run's links (`graph_pin.links_path`) only when `takes_impact` holds. The paths are spec §6's: for review, `changed_since(worktree, base_sha)` plus the task's `Files:`; for `plan`, the first 20 `file` or `symbol` node paths of `context_pack.rank(seeds, graph)`. It builds the block from `graph_impact.impact(…, rows_cap=10)`. A missing or unusable links file gives no block and one `graph_stale` (`links: …`), through `_graph_stale`.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then the whole of `test_context_pack.py` and `test_graph_lane.py`.
Expected: PASS, every K2 pack test byte-identical.

- [ ] **Step 5: Commit**

`git commit -m "Name a change's users in other repositories in the plan and review prompts."` (with the trailer).

---

### Task 11: The "Cross-repository impact" PR section and `impact_listed`

**Files:**
- Modify: `agentflow/graph_impact.py` (`ready_command`), `agentflow/feature_lane.py` (`_impact_section`, `render_pr_body`, `write_pr_body`)
- Test: `agentflow/tests/test_feature_lane.py`

**Interfaces:**
- Consumes: Task 8's `impact`, `row_text`, `label`; `graph_pin.links_path`; `gitops.changed_since`.
- Produces:
  - `graph_impact.ready_command(consumer_label: str, provider_label: str, run_id: str, consumer_paths: Sequence[str], provider_paths: Sequence[str]) -> str`: `In <label>: agentflow backlog add <id> --title … --notes …`, each value through `shlex.quote`, at most 5 paths on each side.
  - `feature_lane._impact_section(run: Run) -> tuple[str | None, dict | None]`: the section's text and the `impact_listed` payload (`repos`, `rows`, `paths`, `digest`).

- [ ] **Step 1: Write the failing tests**

```python
def test_pr_body_has_the_cross_repository_section(workspace_run_after_build):
    body = render_pr_body(workspace_run_after_build)
    section = body.split("## Cross-repository impact", 1)[1]
    assert "From the workspace index on the machine that ran this run" in section
    assert "app/main.py:3 imports toylib.greet (module, exact)" in section
    assert "In app: agentflow backlog add impact-" in section
def test_pr_body_names_no_local_path(workspace_run_after_build, workspace):   # success criterion 5
    body = render_pr_body(workspace_run_after_build)
    for root in (workspace.lib, workspace.app, workspace.stray, Path.home()):
        assert str(root) not in body
    assert "~/" not in body and " -C " not in body
def test_pr_body_without_pinned_links_has_no_section(graph_run): ...
def test_pr_body_with_no_row_says_none(...): ...
def test_impact_listed_once_per_distinct_digest(...): ...     # two write_pr_body calls with the same rows -> one event
def test_ready_command_quotes_and_falls_back_to_a_hash_id(): ...   # run id failing MODULE_ID -> impact-<8 hex>
```

- [ ] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q -k "cross_repository or local_path or impact_listed or ready_command or no_row"`
Expected: FAIL (no such section).

- [ ] **Step 3: Implement**

`_impact_section` runs only when `graph_pin.links_path(run)` is not None. Its paths are `changed_since(worktree, base_sha)`, and it uses `impact(…, rows_cap=20)`. Its first line is the spec's exact sentence. Each repository's block holds the label, `index at <commit[:7]>, <date>`, the rows, "and N more", and `ready_command`. `render_pr_body` places it after `_conformance`, and `write_pr_body` records `impact_listed` as the plan decisions say.

- [ ] **Step 4: Run them to verify they pass**

Run the Step 2 command, then the whole of `test_feature_lane.py`, `test_ci.py` and `test_issue_status.py`.
Expected: PASS, every existing PR-body assertion unchanged.

- [ ] **Step 5: Commit**

`git commit -m "Write the cross-repository impact section in the pull request body."` (with the trailer).

---

### Task 12: The run end to end, the docs and the release

**Files:**
- Test: `agentflow/tests/test_graph_workspace.py` (`test_a_feature_run_names_the_consumers_end_to_end`, `test_with_the_key_off_the_run_is_k2s`)
- Modify: `docs/agentflow-playbook.md` (§10, §17, §18), `ARCHITECTURES.md` (§5 module map and reference table, the graph section), `CLAUDE.md` (the knowledge graph paragraph: one K3a sentence and the new modules), `CHANGELOG.md`, `docs/agentflow-knowledge-graph-proposal.md` (the rollout table's K3 row split into K3a and K3b, and a new "As built in K3a" list), `docs/specs/agentflow-knowledge-graph-k3a.md` (`Status:` and its "As built" list)
- Modify: `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`)

**Interfaces:**
- Consumes: everything above.

- [ ] **Step 1: Write the end-to-end tests**

```python
def test_a_feature_run_names_the_consumers_end_to_end(workspace):    # success criterion 1
    assert main(["graph", "build", "--all"]) == 0
    run = start_and_advance(workspace.lib, script_that_edits("toylib/greet.py"))
    assert run.state["status"] == "done"
    for key in ("plan/plan", "review/branch_review"):
        prompt = first_prompt(run, key)
        assert "Used outside this repository" in prompt and "app/main.py:3" in prompt and "stray" not in prompt
    body = (run.dir / "pr.md").read_text()
    assert "## Cross-repository impact" in body and "app/main.py:3" in body and str(workspace.app) not in body
    assert not (run.dir / "links.sqlite").exists()                    # released at the end

def test_with_the_key_off_the_run_is_k2s(workspace, user_file):      # success criterion 1's off half, and 8
    # the same run with workspace.graph false: no group, no section, graph_pinned.links None, no links.sqlite anywhere
```

- [ ] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_graph_workspace.py -k "end_to_end or k2s" --import-mode=prepend -q`
Expected: PASS. A failure here means a seam between tasks: fix it in the module that owns it.

- [ ] **Step 3: Write the docs**

- **Playbook §17:** a subsection "Telling runs about each other": `workspace.graph`, `graph.share`, what crosses (the eight fields, never prose), and the public/private warning (a sibling's paths appear in this repository's PR body; `graph.share: none` keeps a repository out).
- **Playbook §18:** `graph build --all`, `graph status --all`, `graph impact`, where the links live, the pinned links of a run, and which steps get the group.
- **Playbook §10:** `graph impact` and `graph build --all`.
- **`ARCHITECTURES.md`:** `graph_link`, `graph_links`, `graph_workspace` and `graph_impact`.
- **`CLAUDE.md`:** in the knowledge graph paragraph, one sentence for K3a naming those four modules.
- **The proposal:** split the rollout table's K3 row into K3a and K3b, and add "As built in K3a" with the spec's ten amendments, plus anything implementation settled.
- **The spec:** add its "As built in K3a" list.
- **CHANGELOG `Added`:** one line.

- [ ] **Step 4: Bump the version and run the whole gate**

- Raise `pyproject.toml` `version` and `pack.ENGINE_VERSION` to `3.22`, or past whatever `main` holds by then.
- Rename `## [Unreleased]` to `## [3.22] - <today>`, with a fresh, empty `## [Unreleased]` above it.

Run, in order:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q` (25–60 min)
- `uvx ruff@0.17.4 check .`
- `bin/agentflow validate`
- `git diff --exit-code agentflow/tests/fixtures/explain/`
- By hand, with `workspace.graph: true` in your user file and this repository plus one sibling in the workspace: `agentflow graph build --all && agentflow graph status --all && agentflow graph impact --path agentflow/graph_model.py`

Expected: every test passes; `All checks passed!`; `0 warnings`; no diff in the golden files; `status --all` lists every repository and the links, and `impact` prints both groups.

- [ ] **Step 5: Commit**

`git commit -m "Document cross-repository links and impact, and release 3.22."` (with the trailer).
