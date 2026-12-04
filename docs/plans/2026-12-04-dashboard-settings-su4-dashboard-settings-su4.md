# Dashboard Settings SU4: the workspace picker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In Your settings › Workspace, roots, repos and exclude become path lists that you fill by browsing your home folder in a server-served folder browser, each entry saying what it finds. The default becomes a select of the workspace's repositories, and a save's Review names the repositories it adds and drops.

**Architecture:**
- **Server.** A new `folders.py` checks a `~/…` path and walks it one name at a time from `Path.home()` with `lstat`. It lists folder names only and counts repositories with `repo_set`'s own walk, which now takes a shared `Budget`.
- **Routes.** `dashboard.py` serves it as `GET /api/user-config/folders`, a user route. `GET /api/user-config` gains `repos` (D17), and the user preview gains `repos_added`/`repos_dropped` from `repo_set.resolve` on the current and proposed files.
- **Page.** A new `dashboard_ui/folder_picker.js` holds the pure helpers, the path-list widget, the default select and the browser dialog. `settings.js`'s `fieldInput` hands the four workspace fields to it.

**Tech Stack:** Python 3.12 stdlib (`os.lstat`, `os.scandir`, `stat`), plain JS with no build step, pytest + node (`conftest.js`/`js_async`).

**Spec:** `docs/specs/agentflow-dashboard-settings-proposal.md` (approved):
- §4.12, and §4.13's `GET /api/user-config` (with `repos`, D17), `POST /api/user-config/preview` and `GET /api/user-config/folders` (with D18).
- §5's amended security rule, §7's SU4 lines, §8's SU4 row, §9, §10's folder rows, D13 and D15–D18, Verification SU4.
- The prototype's picker: `docs/specs/agentflow-dashboard-settings-prototype.html`, from `openBrowser` (around line 484) to the browser dialog (around line 537).

**Builds on SU2**, which is on `main` (`settings_page.js`, the field row, `_settings_stub.js`, and `USER_UI`/`ROW_UI`/`USER_FORM`/`PAGE` in `test_dashboard_js.py`). SU4 does not depend on SU3.

This run's copy of the approved plan `docs/plans/2026-12-04-agentflow-harness-settings-su4-workspace-picker.md`. It has been checked against `main` after SU2 merged: every name it uses exists (`repo_set._children`/`MAX_FOLDERS`/`MAX_CHILDREN`/`_excluded_folder`, `dashboard.home_path` at `dashboard.py:645`, `USER_ROUTES`, `UI_SCRIPTS`, `layers.WORKSPACE_SCAN`/`MAX_WORKSPACE_DEPTH`, `repo_context.saved_default`, `config_edit.Proposal`/`propose_user`/`_parse_user`/`_check_user_text`, and `settings.js`'s `keyId`/`valueOf`/`setEdit`/`fieldInput`/`refreshRow`). Compared with the approved plan, it adds a Depends-on line to each task, loads `folder_picker.js` in every JS test list that loads `settings.js`, gives each verification command on its own line (a run step runs one command per call), and drops the `CLAUDE.md` overlay edit from Task 5 because `main` already has it.

## Global Constraints

- **The folder listing's rules** (§5, §9) are never relaxed:
  - It lists only under the server's own `Path.home()`.
  - It never takes an absolute path from the client and never follows a symlink.
  - It never opens or reads a file, and never returns a file name.
  - `home` is never taken from the request, and no answer carries the home folder's path.
- **Fixed refusal texts.** Error texts never echo a client value:
  - 400: `path must be ~ or start with ~/`.
  - 404: `no such folder`, the same whatever failed and wherever.
- **Limits:**
  - At most 32 names, and 255 UTF-8 bytes a name.
  - `repo_set.MAX_CHILDREN` names are examined per folder, and one `repo_set.MAX_FOLDERS` budget is shared by all of a request's counts.
  - `depth` is 1 to `layers.MAX_WORKSPACE_DEPTH`.
- **No new config key**, so the four-companion rule doesn't apply. No new dependency, no build step, no inline script, and `textContent` for every name, path and status.
- **No project strings** in the engine (`test_portability.py`). The golden `fixtures/explain/*.txt` stay byte-identical.
- **Exact page texts** (§4.12):
  - Buttons: `📁 Choose a folder…`, `⎇ Choose a repository…`, `Add`, and `×` (its `aria-label` is `Remove <path>`).
  - The typed input's placeholder: `or type a path` (exclude: `or type a path or a folder name`).
  - Row statuses: `finds N repositories (D levels)`, `not a folder on this machine`, `a repository, not a folder of them: add it under Single repositories`, `repository`, `repository · agentflow pack`, `not a repository (no .git)`, `an absolute path: not checked` and `a folder name: left out wherever it appears`.
  - Dialog titles: `Choose a folder that holds repositories`, `Choose a repository` and `Choose a folder to leave out`.
  - Dialog note: `Folder names under your home folder only, as the workspace sees them: hidden folders and symlinks are left out, nothing in a folder is read.`
  - Primary buttons: `Add <folder>`, `Add <repository>` and `Leave out <folder>`.
  - Row marks: `repository`, `agentflow pack`, `N repositories inside`, `not counted` and `added`.
  - The default select's empty option is `the one you start it in`, and a stale value shows as `<value> (not in the workspace)`.
  - Review headings: `Repositories this adds` and `Repositories this drops`.
- **The security overlay already covers `agentflow/folders.py`.** It was added to `.agentflow/config.yaml` with this plan, because a run may not edit `.agentflow/**`. Review the slice with `security-and-hardening` and the `security-auditor` agent.
- **In a run, the runner commits.** Each task ends with its tests and `uvx ruff@0.17.4 check .` printing `All checks passed!`, and its last step is a commit point.

## File Structure

| File | Responsibility | Interface added or changed |
|---|---|---|
| `agentflow/repo_set.py` | The workspace walk | `Budget`, `_children(..., budget=None)`, `home_path` (moved from `dashboard.py`) |
| `agentflow/folders.py` (new) | Parse a `~/…` path, walk it safely, list folder names, count repositories | `BadPath`, `NotFound`, `MAX_NAMES`, `MAX_NAME_BYTES`, `parse`, `listing`, `stat` |
| `agentflow/config_edit.py` | The user preview's repository lists | `Proposal.repos`, `_repo_changes` |
| `agentflow/dashboard.py` | The folders route, `repos` on `/api/user-config`, script list | `USER_ROUTES` gains `/api/user-config/folders`; `_user_folders`, `user_repos`; `home_path = repo_set.home_path`; `UI_SCRIPTS` gains `folder_picker.js` before `settings.js` |
| `agentflow/dashboard_ui/folder_picker.js` (new) | The path list, the default select, the browser | below, Tasks 3–4 |
| `agentflow/dashboard_ui/settings.js` | `fieldInput` hands off the four workspace fields | — |
| `agentflow/dashboard_ui/user_settings.js` | The Review's two lines; the stat cache is cleared on load | — |
| `agentflow/dashboard.html` | `<dialog id="folder-dlg">` and its CSS under `#folder-dlg` and `#settings-view .plist` | — |
| `agentflow/tests/test_folders.py` (new), `test_repo_set.py`, `test_config_edit.py`, `test_dashboard.py`, `test_dashboard_js.py` | Tests | per task |
| `docs/agentflow-playbook.md`, `CLAUDE.md`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Docs and release | Task 5 |

## Review Focus

1. **Percent-encoded escapes.** `~/%2E%2E/etc`, `~/a%00b`, `~/%FF` (not UTF-8) and `~/code/` (a trailing slash) each answer the same 404 `no such folder`, and nothing outside home is listed. The query is decoded with `errors="surrogateescape"`, so a non-UTF-8 byte reaches `parse` as a surrogate and fails its UTF-8 rule, rather than becoming U+FFFD and naming a real folder. Pinned in Task 2.
2. **A symlinked home folder still lists.** `HOME` itself may be a symlink (it is taken as it is), while a symlink below it is refused. Pinned in Task 1.
3. **An unreadable folder.** A request naming one answers 404. One met while counting is just not searched, as the scan does, and the request never answers 500. Pinned in Task 1 (skipped when the tests run as root).
4. **A trailing slash in a saved or typed entry.** `~/code/` would 404 and read as "not a folder" although it is one. The page drops trailing slashes before it asks or compares, so `~/code/` and `~/code` are one entry for "added" and for the status. Pinned in Task 3.
5. **A late answer never overwrites a newer one.** In the browser, opening `a` and then `b` quickly shows `b` even when `a`'s listing arrives last. Pinned in Task 4.

---

### Task 1: `repo_set.Budget`, `home_path` and `folders.py`

**Depends on:** none

**Files:**
- Modify: `agentflow/repo_set.py` (`_children`, new `Budget`, `home_path`)
- Modify: `agentflow/dashboard.py:645` (`home_path` becomes `home_path = repo_set.home_path`, so its callers and name stay)
- Create: `agentflow/folders.py`
- Test: `agentflow/tests/test_folders.py` (new), `agentflow/tests/test_repo_set.py`

**Interfaces:**
- Produces:
  - `repo_set.Budget(left: int)`, a mutable class with the attribute `left`.
  - `repo_set._children(root, skipped, entry, depth=..., exclude=(), budget: Budget | None = None) -> list[Path]`. It spends one unit per folder listed below the root and stops listing at `left == 0`. With `None` it makes `Budget(MAX_FOLDERS)` at call time (reading the module global, so a monkeypatched `MAX_FOLDERS` applies) and keeps today's `Skipped` note when it runs out.
  - `repo_set.home_path(path: Path) -> str`, today's `dashboard.home_path` body unchanged.
  - `folders.BadPath(ValueError)` (400) and `folders.NotFound(LookupError)` (404).
  - `folders.MAX_NAMES = 32` and `folders.MAX_NAME_BYTES = 255`.
  - `folders.parse(text: str) -> tuple[str, ...]`.
  - `folders.listing(home: Path, names: tuple[str, ...], depth: int, exclude: tuple[str, ...]) -> dict`, which answers `{path, parent, found, entries: [{name, repo, pack, inside}], truncated}`.
  - `folders.stat(home, names, depth, exclude) -> dict`, which answers `{found, repo, pack}`.

- [x] **Step 1: Write the failing tests**

In `test_folders.py`, add a `tree(tmp_path)` fixture that builds the Verification tree under `home = tmp_path / "home"`:
- `code/a` and `code/b` are git repos (`make_repo` from `test_repo_set`; `a` with a pack, `b` without).
- `code/c/d` is a git repo.
- `.hidden/e` is a git repo.
- There is a symlink `link -> code` and a file `notes.txt`.

```python
def test_home_lists_its_real_folders_only(tree):
    got = folders.listing(tree, (), 3, ())
    assert got == {"path": "~", "parent": None, "found": 3, "truncated": False,
                   "entries": [{"name": "code", "repo": False, "pack": False, "inside": 3}]}

def test_a_folder_lists_repositories_and_counts_inside_plain_folders(tree):
    got = folders.listing(tree, ("code",), 3, ())
    assert got["path"] == "~/code" and got["parent"] == "~" and got["found"] == 3
    assert got["entries"] == [{"name": "a", "repo": True, "pack": True, "inside": None},   # D18: no walk in a repository
                              {"name": "b", "repo": True, "pack": False, "inside": None},
                              {"name": "c", "repo": False, "pack": False, "inside": 1}]

@pytest.mark.parametrize("text", ["/etc", "code", "~root", "", "~~", "./~"])
def test_a_path_not_under_tilde_is_a_bad_path(text):
    with pytest.raises(folders.BadPath, match="^path must be ~ or start with ~/$"):
        folders.parse(text)

@pytest.mark.parametrize("text", ["~/", "~/a//b", "~/.", "~/..", "~/code/../..", "~/.hidden", "~/a\0b",
                                  "~/\udcff", "~/" + "/".join(["a"] * 33), "~/" + "x" * 256])
def test_a_bad_name_is_not_found_with_one_message(text):
    with pytest.raises(folders.NotFound, match="^no such folder$"):
        folders.parse(text)
```

The same file also gets:
- `test_a_symlink_a_file_or_a_missing_name_is_not_found`: `listing` and `stat` raise `NotFound("no such folder")` for `("link",)`, `("notes.txt",)` and `("nope",)`.
- `test_a_symlink_inside_is_never_listed_or_entered`: `link` is absent from `~`'s entries, and a symlink to a folder outside home placed in `code` is absent from `~/code`'s.
- `test_no_file_name_is_ever_returned`: `json.dumps(listing(...))` for `~` and `~/code` holds neither `notes.txt` nor `.git`.
- `test_a_symlinked_home_still_lists`: `listing(home_link, (), 3, ())["entries"]` equals the real home's.
- `test_counts_match_what_resolve_finds`: for `~/code` at depths 1, 2 and 3, `found` equals `len(repo_set.resolve(WorkspaceSettings((str(code),), (), (), depth)).repos)`.
- `test_counts_apply_exclude`: `exclude=("d",)` gives `found == 2` for `~/code` and `inside == 0` for `c`.
- `test_the_shared_budget_turns_later_counts_into_null`: with `monkeypatch.setattr(repo_set, "MAX_FOLDERS", 2)` and `code/c/x/y` added, `found` for `~` is `None` and every `inside` after the budget ran out is `None`.
- `test_more_than_max_children_sets_truncated`: with `MAX_CHILDREN` patched to 2 and three folders, `truncated` is true and two names are examined.
- `test_an_unreadable_folder_is_not_found_and_an_unreadable_child_is_not_searched`: `chmod 000` on `code/c`. `listing` of `("code", "c")` raises `NotFound`, and `~/code` answers with `c`'s `inside == 0`. Skipped when `os.geteuid() == 0`.
- `test_stat_answers_for_the_folder_itself`: `stat(tree, ("code",), 3, ())` returns `{"found": 3, "repo": False, "pack": False}`, and `stat(tree, ("code", "a"), 3, ())` returns `{"found": None, "repo": True, "pack": True}` (D18: a repository is never walked, so its own `found` is null too).

In `test_repo_set.py`:
- `test_a_shared_budget_stops_the_walk_and_resolve_keeps_its_note`:
  - `_children(root, [], "r", 3, (), Budget(1))` on a root with two nested plain folders lists one folder and leaves `left == 0`.
  - `resolve` with `MAX_FOLDERS` patched to 3 still adds `more than 3 folders searched; the rest are ignored`.
  - The existing MAX_FOLDERS test still passes unchanged.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_folders.py agentflow/tests/test_repo_set.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.folders`, `AttributeError: Budget`)

- [x] **Step 3: Implement**

`repo_set`:
- `Budget` replaces `_children`'s `listed` counter. A folder below the root is listed only when `budget.left > 0`, which then drops by one.
- The `Skipped` note is added once, on the first refusal, and only for a budget `_children` made itself.
- Move `home_path`.

`folders`:
- `parse`:
  - `"~"` gives `()`.
  - Text not starting `"~/"` raises `BadPath`.
  - Split the rest on `/`. More than `MAX_NAMES` parts raises `NotFound`.
  - Each part raises `NotFound` when it is empty, starts with `.` (which covers `.` and `..`), holds `\0`, fails `part.encode("utf-8")` (a surrogate), or is longer than `MAX_NAME_BYTES` bytes.
- `_walk(home, names) -> Path`: the home folder is taken as it is. Each name must `os.lstat` as `S_ISDIR`, and any `OSError` raises `NotFound`.
- Marks (an `OSError` from either `lstat` is a no):
  - `repo`: `lstat(folder/".git")` is `S_ISDIR` or `S_ISREG`.
  - `pack`: `lstat(folder/".agentflow")` is `S_ISDIR` and `lstat(folder/".agentflow"/"config.yaml")` is `S_ISREG`.
- `_count(folder, depth, exclude, budget) -> int | None`:
  - It is `None` when `budget.left == 0` before or after the walk.
  - Otherwise it counts `repo_set._children(folder, [], "", depth, exclude, budget)` without the paths `repo_set._excluded_folder` names.
- `listing`:
  - One `os.scandir` of the folder (`OSError` raises `NotFound`), sorted by name.
  - `truncated` is true when there are more than `MAX_CHILDREN` names, and only the first `MAX_CHILDREN` are examined.
  - An entry must not start with `.`, must be `not is_symlink()` and `is_dir(follow_symlinks=False)`, and its name must encode as UTF-8.
  - `found` is counted first, then each non-repository entry's `inside`, in order. A repository gets `inside: None` and spends nothing, and a listed folder that is itself a repository gets `found: None` the same way.
  - `path` and `parent` are written `"~"` / `"~/" + "/".join(names)`.
- `stat`: `found` plus the two marks of the folder itself; `found` is `None`, with no walk, when the folder is a repository.

The TOCTOU window between `lstat` and `scandir` is accepted: using it needs write access to the home folder.

- [x] **Step 4: Run them and see them pass**, plus the `dashboard.home_path` callers

Run, one command at a time:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_folders.py agentflow/tests/test_repo_set.py --import-mode=prepend -q`
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "home_path or default or repos" --import-mode=prepend -q`
- `uvx ruff@0.17.4 check .`

Expected: PASS; `All checks passed!`

- [x] **Step 5: Commit point** — `Add the folder listing and a shared budget for the workspace walk`

---

### Task 2: The folders route, `repos` on `/api/user-config`, and the preview's repository lists

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/dashboard.py` (`USER_ROUTES`, the user-route branch of the dispatcher, `_user_config_post`, new `_user_folders` and `user_repos`, the module docstring's route list)
- Modify: `agentflow/config_edit.py` (`Proposal.repos`, `as_dict`, `propose_user`, new `_repo_changes`)
- Test: `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: Task 1's `folders.*`, `repo_set.home_path` and `repo_set.resolve`.
- Produces:
  - `GET /api/user-config/folders?path=…[&stat=1][&depth=N]`, with the answers of §4.13.
  - `GET /api/user-config` gains `repos: [{id, name, path, saved}]` (D17).
  - `POST /api/user-config/preview` gains `repos_added: [str]` and `repos_dropped: [str]`.
  - `config_edit.Proposal.repos: tuple[list[str], list[str]] | None = None`.
  - `config_edit._repo_changes(before: dict, after: dict, changes: list, issues: list[Issue]) -> tuple[list[str], list[str]]`.
  - `dashboard.user_repos(snap: Snapshot) -> list[dict]`.

- [x] **Step 1: Write the failing tests**

In `test_dashboard.py`, add a `home_tree(monkeypatch, tmp_path)` fixture. It builds Task 1's tree (with `git init` repos) and points `HOME` at it.

```python
def test_the_folders_route_lists_under_home_only(dash, home_tree):
    status, _, body = dash.get("/api/user-config/folders?path=~")
    assert status == 200 and [e["name"] for e in payload(body)["entries"]] == ["code"]
    data = payload(dash.get("/api/user-config/folders?path=~/code")[2])
    assert [(e["name"], e["repo"], e["inside"]) for e in data["entries"]] == [("a", True, None), ("b", True, None), ("c", False, 1)]
    for bad in ("~/link", "~/.hidden", "~/../etc", "~/notes.txt", "~/code/", "~/%2E%2E", "~/a%00b", "~/%FF", "~/nope"):
        status, _, body = dash.get("/api/user-config/folders?path=" + bad)
        assert (status, payload(body)) == (404, {"error": "no such folder"}), bad
    for bad in ("/etc", "%2Fetc", "~root", "code"):
        status, _, body = dash.get("/api/user-config/folders?path=" + bad)
        assert (status, payload(body)) == (400, {"error": "path must be ~ or start with ~/"}), bad
    for query in ("", "path=~&path=~", "path=~&stat=2", "path=~&depth=0", "path=~&depth=5", "path=~&depth=x"):
        assert dash.get("/api/user-config/folders?" + query)[0] == 400, query
    assert payload(dash.get("/api/user-config/folders?path=~/code/a&stat=1")[2]) == {"found": None, "repo": True, "pack": True}
    assert payload(dash.get("/api/user-config/folders?path=~/code&depth=1")[2])["found"] == 2
```

`test_dashboard.py` also gets:
- `test_the_folders_route_keeps_the_refusal_matrix`:
  - No token is 403. `Host: evil.example` is 403. `Origin: https://evil.example` is 403.
  - A POST is 404 `not found`.
  - `two.dash.get(f"/api/repos/{a}/user-config/folders?path=~")` is 404.
  - No answer body holds `str(home_tree)`.
- `test_folder_counts_apply_the_saved_exclude`: after saving `workspace.exclude: ["d"]`, `~/code`'s `found` is 2 (D15).
- `test_the_user_config_lists_the_workspace_repositories_with_their_paths`:
  - On `two`, every row of `user_get(...)["repos"]` has exactly the keys `{id, name, path, saved}`, and no `saved` is true.
  - After `POST /api/user-config/default {repo: a}`, exactly A's row has `saved: true`, and its `path` is `home_path(two.a.repo)`.
  - `/api/repos` still carries no `path`.
- `test_the_user_preview_names_the_repositories_a_root_adds_and_drops`:
  - With `home_tree`, a preview of `workspace.roots: ["~/code"]` answers `repos_added == ["~/code/a", "~/code/b", "~/code/c/d"]` and `repos_dropped == []`.
  - After saving it, a preview of `workspace.roots: None` answers the reverse.

In `test_config_edit.py`:
- `test_the_repository_lists_stay_empty_unless_a_scan_key_changes`:
  - A user preview of `dashboard.port` has `repos_added == repos_dropped == []`.
  - A preview of `workspace.depth` with a candidate error (a pack that fails with it, or a monkeypatched `_check_user_text` returning an error `Issue`) has both lists empty.
- `test_the_pack_form_answer_has_no_repository_lists`: `"repos_added" not in form(shipped, ...).as_dict()`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py agentflow/tests/test_config_edit.py -k "folders or repositor or repo_lists or repository_lists" --import-mode=prepend -q`
Expected: FAIL (404 for the folders route, `KeyError: 'repos'`)

- [x] **Step 3: Implement**

`dashboard.py`:
- `/api/user-config/folders` joins `USER_ROUTES`.
- In the user-route branch, a GET of it calls `_user_folders(parse_qs(parts.query, keep_blank_values=True, errors="surrogateescape"))`. A POST to it is 404 `not found` with `close_connection`, so `_user_config_post` never sees it.
- `_user_folders`:
  - The query checks come first, in this order:
    - `path` must appear exactly once, else 400 `send path once`.
    - `stat` must be absent or `["1"]`, else 400 `stat must be 1`.
    - `depth` must be absent or one string of digits from 1 to `layers.MAX_WORKSPACE_DEPTH`, else 400 `depth must be a whole number from 1 to <max>`.
  - The saved settings come from `layers.load_user_settings().workspace`. On `LayerError`, depth is `DEFAULT_WORKSPACE_DEPTH` and exclude is `()`.
  - `home = Path.home()`. A `RuntimeError` there answers 404 `no such folder`.
  - `folders.BadPath` maps to 400 and `folders.NotFound` to 404, each with the exception's own fixed text.
- `user_repos(snap)`: one row per context of `snap.repos.values()`: `{"id": ctx.id, "name": ctx.name, "path": home_path(ctx.repo), "saved": ctx.id == repo_context.saved_default(snap.repos.values(), snap.user.workspace.default)}`. Merge it into the `GET /api/user-config` answer next to `rescans`.

`config_edit.py`:
- `as_dict` writes `repos_added`/`repos_dropped` only when `repos is not None`.
- `propose_user` sets `repos=_repo_changes(data, _parse_user(new_text, path), changes, issues)`.
- `_repo_changes`:
  - It returns `([], [])` unless a change's key is `("workspace", k)` with `k in layers.WORKSPACE_SCAN` and no issue is an error.
  - Otherwise each side's repositories are `{r.path for r in repo_set.resolve(layers.workspace_settings(side.get("workspace"))).repos}`. The set is empty when the side names no root and no repo, or when `workspace_settings` raises `LayerError` (a current file that doesn't load).
  - Each path is written with `repo_set.home_path`, and both lists are sorted.

- [x] **Step 4: Run them and see them pass**, with both files' existing user tests

Run, one command at a time:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py agentflow/tests/test_config_edit.py agentflow/tests/test_folders.py --import-mode=prepend -q`
- `uvx ruff@0.17.4 check .`

Expected: PASS; `All checks passed!`

- [x] **Step 5: Commit point** — `Serve the folder listing, the workspace's repository paths and the preview's repository lists`

---

### Task 3: The path lists, the typed input, the default select and the Review's repository lines

**Depends on:** Task 2

It needs Task 2's answer shapes, and both tasks edit `dashboard.py`.

**Files:**
- Create: `agentflow/dashboard_ui/folder_picker.js` (the pure helpers, `pathListInput`, `defaultSelect`, `folderStat`)
- Modify: `agentflow/dashboard_ui/settings.js` (`fieldInput`: first line hands off, see Step 3)
- Modify: `agentflow/dashboard_ui/user_settings.js` (`loadUserSettings` clears `folderStats` and `folderAnswers`; `reviewUserSettings` renders `repoChanges(result)` after the verdict)
- Modify: `agentflow/dashboard.py` (`UI_SCRIPTS`: `folder_picker.js` before `settings.js`), `agentflow/dashboard.html` (`.plist` CSS under `#settings-view`)
- Test: `agentflow/tests/test_dashboard_js.py`, `agentflow/tests/test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings` (the script order)

**Interfaces:**
- Consumes:
  - Task 2's routes.
  - SU2's `setEdit`, `valueOf`, `keyId`, `refreshRow` and `userSettings`.
  - `api(path, body, repo)`, which throws an `Error` whose `status` is set.
- Produces (in `folder_picker.js`):
  - Pure:
    - `pickerOf(field) -> "roots"|"repos"|"exclude"|"default"|null`. It returns a value only for `target === "user"` and `key[0] === "workspace"`.
    - `entryKind(entry) -> "home"|"absolute"|"name"`.
    - `trimPath(entry) -> string`, which drops trailing `/` from a home or absolute entry and leaves `/` and `~` whole.
    - `folderQuery(path, stat: boolean, depth: number|null) -> string`.
    - `entryStatus(picker, entry, answer, depth) -> {text, bad}`. `answer` is `undefined` while unasked, `"missing"` for a 404, `"failed"` for any other error, or `{found, repo, pack}`.
    - `typedEntry(picker, text, listed: string[]) -> {value: string|null, error: string|null}`.
    - `defaultOptions(repos: {name, path, saved}[], saved: string|null, current: string|null) -> {value, text}[]`.
    - `repoChanges(result) -> {title, paths}[]`.
    - `pickerDepth(scope) -> number|null`: the pending `workspace.depth` edit, else `null`.
  - DOM: `folderStats` (a `Map` from `trimPath(entry) + "\n" + depth` to a promise), `folderAnswers` (a `Map` from `trimPath(entry)` to its settled answer), `folderStat(entry, depth) -> Promise<answer>`, `pathListInput(field, id, scope, picker) -> Element` and `defaultSelect(field, id, scope) -> Element`.

- [x] **Step 1: Write the failing tests**

Add `folder_picker.js` before `settings.js` in every list that loads `settings.js` (`PAGE`, `USER_UI`, `ROW_UI` and `USER_FORM`; `fieldInput` calls `pickerOf`, so a list without it fails with a `ReferenceError`), and define `FP = [SETTINGS_STUB, "folder_picker.js"]`. Change the two SU2 lines-textarea tests (`test_a_lines_field_is_a_textarea_…`, `test_a_cleared_user_field_…`) to a non-workspace key, `["notes", "lines"]`, with the id assertion `ucfg-notes-lines`. No field uses the generic lines textarea after this slice, but it stays.

```python
def test_a_path_lists_statuses_read_each_answer():
    cases = [  # [picker, entry, answer, depth] -> [text, bad]
        (["roots", "~/code", {"found": 3, "repo": False, "pack": False}, 3], ["finds 3 repositories (3 levels)", False]),
        (["roots", "~/code", {"found": 1, "repo": False, "pack": False}, 1], ["finds 1 repository (1 level)", False]),
        (["roots", "~/code", {"found": None, "repo": False, "pack": False}, 3], ["not counted: too many folders", False]),
        (["roots", "~/code/a", {"found": None, "repo": True, "pack": True}, 3], ["a repository, not a folder of them: add it under Single repositories", True]),
        (["roots", "~/gone", "missing", 3], ["not a folder on this machine", True]),
        (["roots", "/Volumes/x", None, 3], ["an absolute path: not checked", False]),
        (["repos", "~/code/a", {"found": None, "repo": True, "pack": True}, 3], ["repository · agentflow pack", False]),
        (["repos", "~/code/b", {"found": None, "repo": True, "pack": False}, 3], ["repository", False]),
        (["repos", "~/code/c", {"found": 1, "repo": False, "pack": False}, 3], ["not a repository (no .git)", True]),
        (["exclude", "node_modules", None, 3], ["a folder name: left out wherever it appears", False]),
        (["exclude", "~/gone", "missing", 3], ["not a folder on this machine", False]),
        (["roots", "~/code", "failed", 3], ["could not be checked", False]),
        (["roots", "~/code", None, 3], ["checking…", False]),
    ]
    for (picker, entry, answer, depth), want in cases:
        got = js(FP, "(({text, bad}) => [text, bad])(entryStatus(...args))", [picker, entry, answer, depth])
        assert got == want, (picker, entry, answer)

def test_the_typed_input_takes_a_path_and_a_bare_name_only_for_exclude():
    t = lambda *a: js(FP, "typedEntry(...args)", list(a))  # noqa: E731
    assert t("roots", " ~/code/ ", []) == {"value": "~/code", "error": None}
    assert t("roots", "code", [])["error"] == "an absolute path, or one that starts with ~/"
    assert t("roots", "~root/x", [])["error"] == "an absolute path, or one that starts with ~/"
    assert t("exclude", "node_modules", []) == {"value": "node_modules", "error": None}
    assert t("roots", "~/code", ["~/code/"])["error"] == "already in the list"
    assert t("repos", "  ", [])["error"] == "type a path"
```

`test_dashboard_js.py` also gets:
- `test_the_folder_query_drops_a_trailing_slash_and_names_the_edited_depth`:
  - `folderQuery("~/my code/", true, 2) == "/api/user-config/folders?path=~%2Fmy%20code&stat=1&depth=2"`.
  - `folderQuery("~", false, null) == "/api/user-config/folders?path=~"`.
  - `pickerDepth` gives 2 with a pending depth edit of 2, and `null` with none or with a pending `null`.
- `test_the_default_select_keeps_a_value_no_longer_in_the_workspace`:
  - `defaultOptions([{name:"a", path:"~/c/a", saved:true}, {name:"b", path:"~/c/b", saved:false}], "/Users/x/c/a", "/Users/x/c/a")` is `[{"value": "", "text": "the one you start it in"}, {"value": "/Users/x/c/a", "text": "a · ~/c/a"}, {"value": "~/c/b", "text": "b · ~/c/b"}]`. The saved repository's option carries the value as written, so leaving it selected is no edit.
  - With `saved: false` everywhere and `current="~/old"`, the last option is `{"value": "~/old", "text": "~/old (not in the workspace)"}`.
- `test_the_review_lists_the_repositories_a_save_adds_and_drops`:
  - `repoChanges({"repos_added": ["~/c/a"], "repos_dropped": []}) == [{"title": "Repositories this adds", "paths": ["~/c/a"]}]`.
  - `repoChanges({})` is `[]`.
- `test_a_path_list_adds_removes_and_checks_its_entries` (DOM, `USER_UI` + `REC_EL`):
  - Set `api` to answer `{found: 3, repo: false, pack: false}` and record the paths it was asked.
  - Render `workspace.roots` with value `["~/code", "/Volumes/x"]`.
  - Expected:
    - The `Choose a folder…` button carries the id `ucfg-workspace-roots`.
    - Once the promises settle, the rows' statuses are `finds 3 repositories (3 levels)` and `an absolute path: not checked`.
    - Exactly one URL was asked, `/api/user-config/folders?path=~%2Fcode&stat=1`.
    - Typing `~/w` into `ucfg-workspace-roots-typed` and clicking `Add` records the edit `["~/code", "/Volumes/x", "~/w"]`.
    - Clicking `×` on `~/code` records `["/Volumes/x", "~/w"]`.
    - Removing every entry records `null` (the field is optional).
  - Run with `js_async`.
- `test_a_default_field_is_a_select_of_the_workspace_repositories`: with `userSettings.data.repos` set, the `workspace.default` row's control is a `select` with the options above, and choosing `""` records `null`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "path_list or typed_input or folder_query or default_select or default_field or review_lists or lines_field or cleared_user or empty_start" --import-mode=prepend -q`
Expected: FAIL (`folder_picker.js` missing)

- [x] **Step 3: Implement**

The hand-off: `fieldInput`'s first line is `const picker = pickerOf(field);`. With `picker === "default"` it returns `defaultSelect(field, id, scope)`, and with any other picker it returns `pathListInput(field, id, scope, picker)`.

`pathListInput` renders a `div.plist`:
- One `div.prow` per entry of `valueOf(field, scope) || []`, holding `span.ppath` (the entry), `span.pstat` (with `st-bad` when `bad`) and the `×` button.
- Then the choose button (id `id`, disabled when `field.readonly`). It calls `openFolderBrowser(field, scope, picker)` from Task 4, which until then is a function that does nothing.
- Then the typed input (id `id + "-typed"`) and an `Add` button (class `padd`). The typed input's `error` is shown in a `span.pstat.st-bad` under it, and nothing is added.
- Each change calls `setEdit(field, list.length || !field.optional ? list : null, scope)` and then `refreshRow(field, scope, true)`.
- Statuses:
  - A `home` entry fills its `pstat` from `folderStat(trimPath(entry), pickerDepth(scope))`.
  - A 404 becomes `"missing"` and any other error becomes `"failed"`.
  - The status is written into the row's own node only if that node is still in the row, because a redraw replaces it.

`folderStat` caches its promise in `folderStats` and, once it settles, the answer in `folderAnswers`; `loadUserSettings` clears both. `"listed"` comparisons go through `trimPath`.

In `reviewUserSettings`, after the verdict paragraph, each `repoChanges(result)` entry becomes a `p > b` holding its title and a `ul` of its paths.

The CSS of `.plist`/`.prow`/`.pstat` comes from the prototype's path-list rules, prefixed with `#settings-view`.

- [x] **Step 4: Run the JS tests and the page shell test**

Run, one command at a time:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py "agentflow/tests/test_dashboard.py::test_the_page_shell_loads_user_settings_after_settings" agentflow/tests/test_portability.py --import-mode=prepend -q`
- `uvx ruff@0.17.4 check .`

Expected: PASS; `All checks passed!`

- [x] **Step 5: Commit point** — `Turn the workspace lists into path lists and the default into a select`

---

### Task 4: The folder browser dialog

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/dashboard_ui/folder_picker.js` (pure: `parentOf`, `childOf`, `crumbsOf`, `startOf`, `primaryOf`, `rowMarks`, `filterEntries`; DOM: `openFolderBrowser`, `browseTo`, `renderBrowser`)
- Modify: `agentflow/dashboard.html` (a second `<dialog id="folder-dlg">` with the ids below; CSS under `#folder-dlg` from the prototype's browser rules)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 3's `pathListInput`, `trimPath`, `pickerDepth`, `folderQuery` and `setEdit`/`refreshRow`.
- Produces:
  - Pure:
    - `parentOf(path) -> string|null`, `childOf(path, name) -> string` and `crumbsOf(path) -> {name, path}[]`.
    - `startOf(entries: string[], answers: Map<string, answer>) -> string`: the parent of the last `home` entry whose answer is an object, else `"~"`.
    - `primaryOf(picker, here: {path, found, repo}, selected: {path, repo}|null, listed: string[]) -> {text, value, disabled, note}`.
    - `rowMarks(entry: {repo, pack, inside}, added: boolean) -> string[]`.
    - `filterEntries(entries, text) -> entries`, matching the name case-insensitively.
  - DOM: `openFolderBrowser(field, scope, picker)`.
  - The dialog's ids: `folder-dlg`, `folder-title`, `folder-crumbs`, `folder-filter`, `folder-note-top`, `folder-rows`, `folder-note`, `folder-cancel` and `folder-add`.

- [x] **Step 1: Write the failing tests**

```python
def test_the_primary_button_per_field():
    p = lambda *a: js(FP, "(({text, value, disabled}) => [text, value, disabled])(primaryOf(...args))", list(a))  # noqa: E731
    here = {"path": "~/code", "found": 3, "repo": False}
    assert p("roots", here, None, []) == ["Add ~/code", "~/code", False]
    assert p("roots", here, {"path": "~/code/a", "repo": True}, [])[2] is True   # a repository belongs under Single repositories
    assert p("roots", here, None, ["~/code/"]) == ["Add ~/code", "~/code", True]  # already added
    assert p("repos", here, None, []) == ["Add a repository", None, True]       # needs a selection
    assert p("repos", here, {"path": "~/code/a", "repo": True}, []) == ["Add ~/code/a", "~/code/a", False]
    assert p("exclude", here, None, []) == ["Leave out ~/code", "~/code", False]
    assert p("exclude", {"path": "~", "found": 3, "repo": False}, None, [])[2] is True
    notes = [js(FP, "primaryOf(...args).note", list(a)) for a in (("roots", here, None, []), ("roots", {**here, "found": None}, None, []))]
    assert notes == ["finds 3 repositories", "not counted"]
```

`test_dashboard_js.py` also gets:
- `test_crumbs_parent_and_child_paths`:
  - `crumbsOf("~/a/b")` is `[{name:"~", path:"~"}, {name:"a", path:"~/a"}, {name:"b", path:"~/a/b"}]`.
  - `parentOf` gives `"~/a"`, `"~"` and `null` for `~/a/b`, `~/a` and `~`.
  - `childOf("~", "x") == "~/x"`.
- `test_the_browser_starts_at_the_parent_of_the_last_path_that_exists`:
  - Entries `["~/p/a", "/abs", "~/q/b", "~/gone/c"]` with answers `{~/p/a: {...}, ~/q/b: {...}, ~/gone/c: "missing"}` give `"~/q"`.
  - No answered entry gives `"~"`.
- `test_row_marks_and_the_filter`:
  - `rowMarks` gives `["repository", "agentflow pack"]`, `["2 repositories inside"]`, `["1 repository inside"]` and `["not counted"]`, plus `"added"` when `added`.
  - `filterEntries` on `["Alpha", "beta"]` with `"AL"` gives `["Alpha"]`.
- `test_the_browser_opens_a_folder_selects_a_repository_and_adds_the_folder` (DOM, `js_async`):
  - Set `api` to answer `~` and `~/code` from Verification SU4's tree, and record the URLs.
  - `openFolderBrowser(rootsField, scope, "roots")` asks `?path=~`.
  - Clicking the `code` row (a `button.brow`) asks `?path=~%2Fcode`. `folder-crumbs` then reads `~ / code` and `folder-note` reads `finds 3 repositories`.
  - Clicking `Add ~/code` records the edit `["~/code"]` and calls `close()` on `folder-dlg`.
  - The test sets `showModal`/`close` on `$("folder-dlg")` first.
- `test_a_late_listing_never_replaces_the_folder_opened_after_it`:
  - `api` resolves `~/a` after `~/b`. The test opens `a`, then `b`, then lets `a` resolve.
  - The rows are `b`'s and the crumbs end in `b`.
- `test_a_folder_that_cannot_be_listed_keeps_the_last_listing`: a 404 for the clicked folder leaves the rows as they were and sets `folder-note` to `no such folder`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "primary_button or crumbs or starts_at or row_marks or browser or late_listing or cannot_be_listed" --import-mode=prepend -q`
Expected: FAIL

- [x] **Step 3: Implement**

`openFolderBrowser`:
- Sets the title by picker and the fixed note.
- Starts at `startOf(list.map(trimPath), folderAnswers)`.
- Opens the dialog with `showModal()`.

`browseTo(path)`:
- Bumps a request counter and drops any answer that isn't the latest.
- Asks `folderQuery(path, false, pickerDepth(scope))`.
- On success it sets `here` from `{path, found}`, clears the selection and re-renders. On failure it writes `no such folder` (404) or the error's message into `folder-note`, and keeps the listing.

`renderBrowser`:
- Crumbs are buttons that call `browseTo`.
- The filter `input` filters on every keystroke.
- One `button.brow` per filtered entry, `⎇` for a repository and `📁` for a folder, with `rowMarks` as `span` tags. A folder's row ends with `›`.
- Clicking a plain folder opens it. Clicking a repository selects it (a second click deselects), and in `roots` mode the primary then disables with the note `a repository: add it under Single repositories`.
- `folder-add` shows `primaryOf(...)`. Its click appends `value` to the field's list (`setEdit`, `refreshRow(field, scope, true)`) and closes the dialog.
- `folder-cancel` closes it. Esc is the dialog's own.

Every name is set with `textContent` or `text:`.

- [x] **Step 4: Run the JS tests and portability**

Run, one command at a time:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py agentflow/tests/test_portability.py --import-mode=prepend -q`
- `uvx ruff@0.17.4 check .`

Expected: PASS; `All checks passed!`

- [x] **Step 5: Commit point** — `Add the folder browser dialog to the workspace path lists`

---

### Task 5: Docs, changelog and the release

**Depends on:** Task 1, Task 2, Task 3, Task 4

**Files:**
- Modify: `docs/agentflow-playbook.md`:
  - The Settings paragraph (around line 1148, "**Settings.**", and the "What it writes" bullet): roots, repos and exclude are path lists with Choose a folder…/Choose a repository… and a typed path, browsing is confined to your home folder, the default is a select, and Review names the repositories a save adds and drops.
  - §5-style note: the folder listing reads folder names only.
- Modify: `CLAUDE.md`: the "Safety and the UI" dashboard bullet names `folders.py` (the folder listing under home) and `dashboard_ui/folder_picker.js`. The security-overlay invariant already lists `folders.py` on `main`, so leave it.
- Modify: `ARCHITECTURES.md` §5's module reference table: one row each for `folders.py` and `folder_picker.js`.
- Modify: `CHANGELOG.md` `[Unreleased]`, `Added`: `Settings: Your settings › Workspace chooses folders and repositories in a folder browser confined to your home folder, each entry says what it finds, the default is a select of the workspace's repositories, and a save's Review names the repositories it adds and drops (dashboard settings SU4).`
- Modify: `pyproject.toml`, `agentflow/pack.py` (the version bump).

- [x] **Step 1: Write the docs and the changelog line**

- [x] **Step 2: Bump the version.** Use the next minor past `main`'s `pack.ENGINE_VERSION` at this point, in both files. Rename `[Unreleased]` to `[<version>] - <today>` and open a fresh `[Unreleased]`.

- [x] **Step 3: Verify**

Run, one command at a time:
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`
- `bin/agentflow validate`
- `uvx ruff@0.17.4 check .`

Expected: PASS, `0 warnings`, `All checks passed!`. The full suite is the `engine_tests` verify gate, which the runner runs after the build; in an interactive session, run it once here: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q`.

- [x] **Step 4: Commit point** — `Document the workspace picker and release it`
