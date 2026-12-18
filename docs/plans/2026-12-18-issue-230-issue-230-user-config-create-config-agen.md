# User config seed (issue-230) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow init` (after it wrote the pack) and a single-repository `agentflow doctor` create the user config
once, when nothing is at `layers.user_config_path()`, with `workspace.roots` set to the main checkout's parent folder
(or a comments-only file when that folder is not a safe root).

**Architecture:** one new engine module, `agentflow/user_seed.py`: pure rules (`root_entry`, `render`) beside the one
function that touches disk (`seed`), and two thin reporters (`doctor_rows`, `report_init`). `flow.cmd_doctor` and
`init.init` each gain one call; `doctor.py`, `layers.py`, `safeio.py` and `platform_compat.py` don't change.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest (`fake_agent.py`, `tests/bin/gh`, per-test `XDG_CONFIG_HOME`).

**Spec:** `docs/specs/agentflow-issue-230.md` (sections 1–7, Contracts C1–C9, D1–D11). `init.py` is a security overlay
path: build and review with `security-and-hardening` and the `security-auditor` agent.

## Global Constraints

- Engine imports stay stdlib + `yaml`; `user_seed.py` imports only `layers`, `pack`, `safeio`, `platform_compat`,
  `doctor`, `yaml` and the stdlib. None of them imports `user_seed`.
- `user_seed.py` never calls `os.chmod`, `os.open`, `os.O_NOFOLLOW`, `dir_fd=`, `os.getuid`, and never reads
  `sys.platform`. It writes only through `safeio.write_new(path, text, mode=0o600)` then
  `platform_compat.make_owner_only(path, directory=False)`.
- `SEED_ERRORS = (OSError, RuntimeError, ValueError, platform_compat.PlatformUnsupported)`, caught in `seed` only.
- `flow.py` (2,387 lines) and `doctor.py` (1,340) do not grow; `init.py` stays under 1,000 lines; `user_seed.py` aims
  for under 300.
- Every printed path and reason goes through `doctor.printable` once, on the whole line or detail.
- No `noqa`, `type: ignore` or `pragma: no cover`; no project string (`test_portability.py`); no config key, prompt,
  command or tab; `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- No test-only switch in the seed. Tests that need a symlink or a POSIX mode carry
  `pytest.mark.skipif(sys.platform == "win32", reason="…")`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Plan decision q1 (answer A): the spec's W1 criterion "`init` and `doctor` run to their normal end under `win32`" is
  read as "the seed adds no failure of its own": the `win32` child test calls `seed`, `report_init` and `doctor_rows`
  directly. `init.py` beyond the one call and `doctor.py` don't change for the stub.

## Review Focus

1. A checkout under a folder whose name has spaces or non-ASCII (`~/código/my app/repo`): the root round-trips and
   prints unescaped (`json.dumps(..., ensure_ascii=False)`). Test in Task 1 (`test_root_entry_keeps_spaces_and_unicode`).
2. A parent path with a control character (`/srv/a\nb/repo`): no raw control character reaches the terminal, and the
   file is either a root that round-trips or comments-only. Test in Task 1 (`test_control_character_never_prints_raw`).
3. The user's `agentflow/` config folder exists but is not writable: `init` prints one `note:` line, exits 0, keeps the
   folder. Test in Task 2 (`test_init_notes_an_unwritable_config_folder`).
4. `init` from a linked worktree: the root is the **main** checkout's parent, not the worktree's. Test in Task 2
   (`test_init_from_a_linked_worktree_roots_the_main_checkout`).
5. A checkout reached through a symlinked folder: the root is the resolved parent. Test in Task 1
   (`test_seed_roots_the_resolved_parent`).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/user_seed.py` (new) | create the user file once and say so | C1–C7 below; private `_shown`, `_reason`, `_missing_parents`, `_remove_created`, `_init_line`, `_doctor_detail` | `flow.py` (`cmd_doctor`), `init.py` |
| `agentflow/flow.py` | `cmd_doctor`: two lines changed in place | — | — |
| `agentflow/init.py` | one import, one call after `_write_empty_backlog` | — | — |
| `agentflow/tests/test_user_seed.py` (new) | pure rules, `seed` on disk, failures, cleanup, doctor command, seam AST check | — | — |
| `agentflow/tests/test_user_seed_commands.py` (new) | `init` texts, commands that never seed, W1 stub child | — | — |
| `agentflow/tests/test_init.py` | update `test_init_has_no_workspace_note_inside_the_workspace_or_without_one` | — | — |
| docs, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | spec section 7 | — | — |

### Existing tests checked (spec "Existing tests")

- **Changes:** `test_init.py::test_init_has_no_workspace_note_inside_the_workspace_or_without_one` (Task 2).
- **Checked, expected unchanged:** `test_init.py` tests at `:812`, `:834`, `:928`, `:944` write the user file before
  `init` (seed is `present`, prints nothing; `:819`'s `len(notes) == 1` holds); `test_init_creates_an_empty_backlog_file`
  and the backlog tests use `in`; `test_doctor.py::test_a_broken_user_file_is_a_failed_check_not_a_crash` (file there);
  `test_doctor.py::test_cli_doctor_exits_1_on_any_failure_and_0_otherwise` (seeds a root = `tmp_path`; the `workspace`
  row can only `warn`, so exit 0 holds); `test_plug_and_play.py` `init`/`doctor` runs (user file is in the tmp
  `XDG_CONFIG_HOME`, outside the repo, so `git_status == INIT_WRITES` holds; `validate` reads no `workspace.roots`).
- If one of these fails because of the seed, write a user file first in that test (as `_workspace_file` does) or update
  the expectation; never add a switch to the seed.

---

### Task 1: `user_seed` core and the `doctor` row

**Depends on:** none

**Files:**
- Create: `agentflow/user_seed.py`
- Modify: `agentflow/flow.py:138`, `agentflow/flow.py:153`
- Test: `agentflow/tests/test_user_seed.py`

**Interfaces:**
- Consumes: `layers.user_config_path() -> Path`, `layers.workspace_settings(block) -> WorkspaceSettings` (`.roots`),
  `layers.LayerError`, `pack.checkout_root(repo) -> Path`, `safeio.write_new(path, text, mode)`,
  `safeio.SymlinkRefused`, `platform_compat.make_owner_only(path, *, directory)`, `platform_compat.PlatformUnsupported`,
  `doctor.Check(name, status, detail, fix="")`, `doctor.printable(text) -> str`.
- Produces: `SEED_ERRORS`; `@dataclass(frozen=True) Seeded(outcome: Literal["wrote", "present", "failed"],
  path: Path | None, root: str | None, reason: str)`; `root_entry(parent: PurePath, home: PurePath) -> tuple[str | None,
  str]`; `render(root: str | None) -> str`; `seed(repo: Path) -> Seeded`; `doctor_rows(repo: Path) -> list[doctor.Check]`;
  private `_shown(path: Path) -> str` (C8 `<path>`) used by Task 2.

- [ ] **Step 1: Write the failing tests** in `agentflow/tests/test_user_seed.py`

Pure rules (no fixture needed):
```python
HOME = PurePosixPath("/Users/me")
@pytest.mark.parametrize("parent, expected", [
    (HOME, (None, "the repository's folder is your home folder")),
    (PurePosixPath("/"), (None, "the repository's folder is a filesystem root")),
    (PurePosixPath("/Users"), (None, "the repository's folder holds your home folder")),
    (PurePosixPath("/Users/me/code/work"), ("~/code/work", "")),
    (PurePosixPath("/srv/src"), ("/srv/src", "")),
    (PureWindowsPath(r"C:\Users\me\src"), ("~/src", "")),       # with home PureWindowsPath(r"C:\Users\me")
    (PureWindowsPath(r"D:\src"), (None, "workspace.roots can't name the repository's folder")),
])
def test_root_entry_follows_the_table(parent, expected): ...
def test_root_entry_keeps_spaces_and_unicode():   # Review Focus 1: "~/código/my app"
def test_control_character_never_prints_raw():   # Review Focus 2: root_entry(PurePosixPath("/srv/a\nb"), HOME) is
    # either (None, the last reason) or an entry e with workspace_settings(...).roots == (e,); and the doctor detail
    # for it (via _doctor_detail / doctor_rows with seed patched) contains no "\n"
def test_render_round_trips_a_root():  # yaml.safe_load(render("~/code"))["workspace"] -> workspace_settings().roots == ("~/code",)
def test_render_without_a_root_is_fixed_comments():  # yaml.safe_load(render(None)) is None; render(None) == render(None);
    # every line starts with "#"; text ends with exactly one "\n"
def test_seed_errors_is_exact():  # SEED_ERRORS == (OSError, RuntimeError, ValueError, platform_compat.PlatformUnsupported)
```

On disk (`toy`-style git repo under `tmp_path`, built with `run_git` from conftest; per-test `XDG_CONFIG_HOME`):
```python
def test_seed_writes_the_parent_as_root(repo):       # outcome "wrote", path == layers.user_config_path(),
    # root == root_entry(checkout.parent, Path.home().resolve())[0], file mode & 0o777 == 0o600 (skipif win32),
    # yaml.safe_load(file) == {"workspace": {"roots": [root]}}; layers.load_user_settings() reads it
def test_a_second_seed_is_present_and_writes_nothing(repo):   # bytes and mtime unchanged; Seeded("present", path, None, "")
@pytest.mark.parametrize("kind", ["file", "folder", "symlink", "dangling", "symlinked-dir"])
def test_seed_leaves_what_is_there(repo, tmp_path, kind):   # outcome "present"; target bytes / link target unchanged;
    # for "symlinked-dir" (agentflow/ -> elsewhere) nothing is created in elsewhere (skipif win32)
def test_seed_roots_the_resolved_parent(repo, tmp_path):     # Review Focus 5: seed(link_to_repo) root == str(real parent)
def test_parent_is_home_gives_comments_only(repo, monkeypatch, capsys):  # monkeypatch Path.home -> checkout.parent;
    # outcome "wrote", root None, reason "the repository's folder is your home folder", file == render(None);
    # flow.main(["workspace", "list"]) output contains "no workspace"
```

Failures and cleanup (D6, D10), patching `user_seed.safeio.write_new` with a fake:
```python
@pytest.mark.parametrize("exc, outcome", [
    (FileExistsError(), "present"), (safeio.SymlinkRefused(40, "x"), "present"),
    (platform_compat.PlatformUnsupported("stub"), "present"),
    (PermissionError(13, "Permission denied"), "failed"), (RuntimeError(), "failed"), (ValueError("bad"), "failed"),
])
def test_seed_never_raises_a_seed_error(repo, monkeypatch, exc, outcome):  # no file; failed.reason == str(exc) or
    # type(exc).__name__ ("RuntimeError" for the empty one); present.reason == ""
def test_seed_without_a_config_path_is_failed_with_no_path(repo, monkeypatch):  # user_config_path raises RuntimeError
    # -> Seeded("failed", None, None, <text>)
def test_seed_removes_only_the_folders_it_created(repo, monkeypatch):  # XDG_CONFIG_HOME=tmp/new/cfg (missing);
    # fake write_new runs safeio.ensure_dir(path.parent) then raises PlatformUnsupported -> tmp/new is gone again
def test_seed_keeps_a_folder_that_was_there(...)          # XDG folder pre-made -> still there, agentflow/ removed
def test_seed_keeps_a_created_folder_that_is_not_empty(...)  # fake drops a file into agentflow/ before raising
def test_seed_ignores_an_rmdir_error(...)                 # Path.rmdir patched to raise OSError -> still returns
def test_a_make_owner_only_error_keeps_wrote(...)         # make_owner_only raises PlatformUnsupported -> "wrote"
def test_seed_lets_keyboard_interrupt_through(...)        # fake raises KeyboardInterrupt -> pytest.raises
```

Doctor rows and command:
```python
def test_doctor_rows_for_each_outcome(monkeypatch):   # patch user_seed.seed: wrote+root ->
    # [Check("user config", "ok", printable(f"created {_shown(p)} (workspace.roots = {json.dumps([r], ensure_ascii=False)})"), "")];
    # wrote+None -> detail f"created {shown} (no workspace.roots: {reason})"; present / failed -> []
def test_cli_doctor_seeds_once_and_keeps_its_exit_code(tmp_cfg, repo, monkeypatch, capsys):
    # chdir(repo); first = flow.main(["doctor", "--config", str(tmp_cfg())]); out1 has a line with "user config" and
    # "created "; the user config row is the first row; second = same call; out2 has no "created "; first == second
def test_doctor_that_fails_to_load_writes_nothing(repo, monkeypatch, tmp_path):  # --config to a broken pack -> 1, no file
```

Seam rule:
```python
def test_user_seed_uses_no_raw_os_call():  # ast over agentflow/user_seed.py: no Attribute os.{chmod,open,O_NOFOLLOW,
    # getuid}, no keyword dir_fd, no Attribute sys.platform; agentflow imports ⊆ {layers, pack, safeio,
    # platform_compat, doctor}
```

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_user_seed.py --import-mode=prepend -q`
Expected: FAIL at collection, `ModuleNotFoundError: No module named 'agentflow.user_seed'`.

- [ ] **Step 3: Implement `agentflow/user_seed.py`**

- `root_entry`: the section 2 table in order (home, filesystem root, `home.is_relative_to(parent)`, under home →
  `"~/" + parent.relative_to(home).as_posix()`, `parent.as_posix().startswith("/")` → `parent.as_posix()`, else the last
  reason). Then the round trip: `layers.workspace_settings(yaml.safe_load(render(entry))["workspace"]).roots == (entry,)`;
  a `layers.LayerError`, a `yaml.YAMLError` or a mismatch gives `(None, "workspace.roots can't name the repository's folder")`.
- `render`: `HEADER + yaml.safe_dump({"workspace": {"roots": [root]}}, default_flow_style=False, allow_unicode=True)`
  with a root, else `HEADER + HINT`. Exact copy (the text is fixed; split a literal to fit the line length):

```python
HEADER = ("# agentflow user config: your personal settings, for every repository on this machine.\n"
          "# agentflow wrote this file once because there was none; it never rewrites it, so edit it as you like.\n"
          "# Keys: playbook §14 (Pack reference) and §17 (Workspace); `agentflow config show --effective` shows what applies.\n")
HINT = ("# No workspace.roots is set. To use --all views, add the folder that holds your repositories, for example:\n"
        "# workspace:\n"
        '#   roots: ["~/code"]\n')
```

- `seed(repo)`, in order: `path = layers.user_config_path()` (a `SEED_ERRORS` error → `failed`, `path=None`);
  `os.path.lexists(path)` → `present` (nothing read or followed); `home = Path.home().resolve()`,
  `parent = pack.checkout_root(repo).resolve().parent`, `root, reason = root_entry(parent, home)`;
  `created = _missing_parents(path)` (from `path.parent` upward while `not os.path.lexists(p)`, deepest first);
  `safeio.write_new(path, render(root), mode=0o600)`; on `(FileExistsError, safeio.SymlinkRefused,
  platform_compat.PlatformUnsupported)` → `_remove_created(created)` and `present`; on any other `SEED_ERRORS` →
  `_remove_created(created)` and `failed` with `_reason(exc)`; after success,
  `platform_compat.make_owner_only(path, directory=False)` inside `try/except SEED_ERRORS: pass`, then `wrote`.
  The `except` for the "present" classes must come before the `OSError` one (`FileExistsError` and `SymlinkRefused` are
  `OSError`s). `_remove_created`: `p.rmdir()` for each, `except OSError: pass`. `_reason(exc) = str(exc) or
  type(exc).__name__`.
- `_shown(path)`: `"~/" + path.relative_to(home).as_posix()` when `path.is_relative_to(Path.home())`, else `str(path)`;
  a `RuntimeError` from `Path.home()` gives `str(path)`.
- `doctor_rows(repo)`: `seed` once; `wrote` → `[doctor.Check("user config", "ok", doctor.printable(_doctor_detail(s)), "")]`,
  else `[]`.

- [ ] **Step 4: Wire `cmd_doctor`, net zero lines**

`flow.py:138` `from agentflow import doctor` → `from agentflow import doctor, user_seed`;
`flow.py:153` → `checks = [*user_seed.doctor_rows(repo), *extra, *doctor.run_checks(cfg, repo)]`.

- [ ] **Step 5: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_user_seed.py agentflow/tests/test_doctor.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: all pass. Then `git diff --numstat -- agentflow/flow.py agentflow/doctor.py` shows `2	2	agentflow/flow.py`
only, and `uvx ruff@0.17.4 check .` prints `All checks passed!`.

- [ ] **Step 6: Commit** (the runner commits): `Add user_seed and seed the user config from doctor`

### Task 2: `init`'s line, commands that never seed, the W1 stub

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/user_seed.py` (add `report_init`, `_init_line`)
- Modify: `agentflow/init.py:38-39` (add `user_seed` to the `from agentflow import (…)` list), `agentflow/init.py:798`
  (one call after `_write_empty_backlog(repo, found, out)`)
- Modify: `agentflow/tests/test_init.py:825-831`
- Create: `agentflow/tests/test_user_seed_commands.py`

**Interfaces:**
- Consumes: Task 1's `seed`, `Seeded`, `_shown`, `render`, `root_entry`.
- Produces: `report_init(repo: Path, out: TextIO) -> None`.

- [ ] **Step 1: Write the failing tests**

In `test_user_seed_commands.py` (reuse `test_init.py`'s `toy_repo` shape: copy the fixture or import `run_init`/`toy_repo`
from `test_init`, whichever the suite already does elsewhere):
```python
def test_report_init_texts(monkeypatch):   # patch user_seed.seed:
    # wrote+root  -> f"wrote {_shown(p)}: workspace.roots is {json.dumps([r], ensure_ascii=False)}\n"
    # wrote+None  -> f"wrote {_shown(p)}: no workspace.roots set ({reason}); add one to use --all views\n"
    # failed+path -> f"note: {_shown(p)} was not written: {reason}\n"
    # failed+None -> f"note: the user config was not written: {reason}\n"          (D11)
    # present     -> ""            ; each line == doctor.printable(line) of the unescaped text
def test_init_prints_one_wrote_line_and_writes_the_root(toy_repo):  # exactly one line starting "wrote " that names
    # _shown(layers.user_config_path()); file roots == [root_entry(toy_repo.parent, home)[0]]; second init (pack removed)
    # prints no line naming the user config
def test_init_comments_only_when_the_parent_is_home(toy_repo, monkeypatch):  # Path.home -> toy_repo.parent; the
    # comments-only text with "the repository's folder is your home folder"
@pytest.mark.parametrize("exc, printed", [(PermissionError(13, "Permission denied"), True), (RuntimeError(), True),
    (platform_compat.PlatformUnsupported("stub"), False), (FileExistsError(), False)])
def test_init_reports_a_failed_seed_and_still_exits_0(toy_repo, monkeypatch, exc, printed):
    # wrap safeio.write_new: raise exc only when path == layers.user_config_path(), else call the real one;
    # code == 0; "Traceback" not in out; no user file; a "note: … was not written: …" line iff printed
def test_init_with_open_dir_nofollow_unsupported_for_the_config_folder(toy_repo, monkeypatch):
    # wrap platform_compat.open_dir_nofollow likewise (raise only for the user config's folder) -> code 0, no note, no
    # file, and no agentflow/ folder left behind
def test_init_notes_an_unwritable_config_folder(toy_repo):   # Review Focus 3; skipif win32 or os.geteuid() == 0:
    # mkdir agentflow/ config folder, chmod 0o500 -> code 0, one "note:" line naming it, folder kept (restore mode after)
def test_init_from_a_linked_worktree_roots_the_main_checkout(toy_repo, tmp_path, monkeypatch):  # Review Focus 4:
    # worktree at tmp_path/"wt"/"linked"; chdir there; flow.main(["init"]) == 0; roots == [entry for toy_repo.parent]
def test_init_that_refuses_writes_no_user_config(toy_repo):   # pre-made .agentflow/config.yaml -> code 1, no user file
@pytest.mark.parametrize("argv", [["status"], ["explain", "feature", "--module", "crm"],
                                  ["run", "feature", "--module", "crm", "--dry-run"]])
def test_read_only_commands_never_seed(flow_repo, monkeypatch, argv):   # chdir(flow_repo.root) (install_pack() first
    # if the command needs the pack in .agentflow/); flow.main(argv); not layers.user_config_path().exists()
def test_the_dashboard_never_seeds(flow_repo):   # dashboard.make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0,
    # "k" * 40) served on a daemon thread; urllib GET "/" (any status); server.close(); no user file
```

W1 stub (plan question q1, answer A: only the seed's part is tested under the stub; `init` and `doctor` themselves
raise `PlatformUnsupported` there before or after the seed, at `init.py:761` and `doctor.py:93`, which stays with
#208 W2): a child built like `test_platform_compat._WIN32_CHILD`
(stdlib imports first, `sys.modules["fcntl"] = None`, `sys.platform = "win32"`), run with
`subprocess.run([sys.executable, "-I", "-c", code], env={**os.environ, "XDG_CONFIG_HOME": str(cfg)}, …)`, that calls
`user_seed.seed(repo)` (asserts `outcome == "present"`), `user_seed.report_init(repo, buf)` (asserts `buf.getvalue() ==
""`) and `user_seed.doctor_rows(repo) == []`, then prints `ok`:
```python
def test_w1_stub_writes_nothing_and_leaves_no_folder(toy_repo, tmp_path):  # cfg = tmp_path/"new"/"cfg" (missing):
    # child prints "ok"; not (tmp_path/"new").exists()
def test_w1_stub_keeps_a_folder_that_was_there(toy_repo, tmp_path):  # cfg pre-made: cfg exists, cfg/"agentflow" doesn't
```

In `test_init.py`, the first half of `test_init_has_no_workspace_note_inside_the_workspace_or_without_one` asserts the
`wrote` line: one line of `plain` starts with `f"wrote {user_seed._shown(layers.user_config_path())}: workspace.roots is "`,
and `"workspace" not in plain.split("next steps:")[1]` stays.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_user_seed_commands.py agentflow/tests/test_init.py --import-mode=prepend -q`
Expected: FAIL with `AttributeError: module 'agentflow.user_seed' has no attribute 'report_init'` and the missing
`wrote` line.

- [ ] **Step 3: Implement `report_init(repo, out)`** in `user_seed.py`: `seed` once; `line = _init_line(s)`; when not
  None, `print(doctor.printable(line), file=out)`. `_init_line` returns the four C8 texts above, None for `present`.
  Then add the import and the call `user_seed.report_init(repo, out)` right after `init.py:798`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_user_seed.py agentflow/tests/test_user_seed_commands.py agentflow/tests/test_init.py agentflow/tests/test_plug_and_play.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_platform_compat.py --import-mode=prepend -q`
Expected: all pass. `wc -l agentflow/init.py` is under 1000; `uvx ruff@0.17.4 check .` prints `All checks passed!`.

- [ ] **Step 5: Commit** (the runner commits): `Seed the user config from init and print what was written`

### Task 3: Docs, changelog and version

**Depends on:** Task 2

**Files:**
- Modify: `docs/agentflow-playbook.md` (§14 `workspace.roots` near `:904`; §17 near `:1293` and `:1312`)
- Modify: `SETUP.md` (§4.7 near `:223`; the step list near `:125`)
- Modify: `docs/feature-map.md` (`setup` entry: **Files** adds the user file; **See it work** says `doctor` may create
  it once and then shows a `user config` row; the id stays `setup`)
- Modify: `ARCHITECTURES.md` (§5.1 module reference: a `user_seed.py` row)
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`

- [ ] **Step 1: Edit the docs** as spec section 7 says: `init` and `doctor` create the file once when nothing is at the
  path, with the checkout's parent as the root (or comments only, and the three reasons); they never touch an existing
  file; the sibling `not set up` warnings are expected and `workspace.exclude` / `workspace.repos` narrow them (D2).
  `SETUP.md` says the file exists after `init` and the key is added to it, keeping what is there.
- [ ] **Step 2: Changelog and version.** One `Added` line under `## [Unreleased]`; then rename it to
  `## [3.89] - <today>` (or the next minor past `main`'s) with a fresh empty `## [Unreleased]` above; set
  `pyproject.toml` `version` and `pack.ENGINE_VERSION` to the same number. No `pack_fix.py` entry (no prompt changed).
- [ ] **Step 3: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: all pass. Then `bin/agentflow validate` prints `0 warnings`, `git diff --exit-code -- agentflow/tests/fixtures/explain/`
exits 0, and `uvx ruff@0.17.4 check .` prints `All checks passed!`.

- [ ] **Step 4: Commit** (the runner commits): `Document the user config seed and bump the version to 3.89`
