# Spec: User config: create `~/.config/agentflow/config.yaml` on `init` and `doctor` — V1

Status: proposed

**Depends on:** none

Module `issue-230`, from GitHub issue #230 ("User config: create ~/.config/agentflow/config.yaml on init and doctor,
with workspace.roots set to the repo's parent folder"). This spec is built on the issue and on the five answers to the
run's idea questions (D1–D5). Line numbers are those at `f15efeff`. `init.py` is a security overlay path
(`overlays.security.when_paths`), so plan and review this work with `security-and-hardening` and the
`security-auditor` agent.

In short:

- A new module `agentflow/user_seed.py` creates the user file (`layers.user_config_path()`) when nothing is at that
  path. It is called from two places, one line each: `init` after the pack is written, and a single-repository
  `doctor`.
- The file holds a short comment header and `workspace.roots: ["<parent of the main checkout>"]`. When that folder is
  not a safe root, the file holds the header and a commented `workspace:` hint only.
- The file is created exclusively, mode `0o600`, through `safeio.write_new` and the platform seam. Nothing that is
  already at the path is read, followed, rewritten or merged. A failure never changes the command's result and never
  raises, and that includes `platform_compat.PlatformUnsupported` on the W1 `win32` stub.

## Objective

After `uv tool install`, no agentflow command creates the user file, so a new user has to write it by hand before
`--all` views, the workspace dashboard or the graph links work. `repo_set.from_user_config()` raises `NoWorkspace`
until the file names a root (`repo_set.py:259`).

**Who uses it:** a new operator who has just installed agentflow and runs `agentflow init` or `agentflow doctor` in a
repository.

**What success looks like:** with no user file, `agentflow init` in `~/code/work/app` prints
`wrote ~/.config/agentflow/config.yaml: workspace.roots is ["~/code/work"]`, and `agentflow status --all` then works
with no hand edit. A second `init` or `doctor` writes nothing and prints nothing about it.

## Assumptions

1. The path stays `layers.user_config_path()`: `$XDG_CONFIG_HOME/agentflow/config.yaml` when the variable is
   absolute, else `Path.home() / ".config/agentflow/config.yaml"`, on every OS (issue, "POSIX and Windows"). The seed
   never builds the path itself.
2. A comments-only file loads as an empty user layer: `layers.load_user_settings` reads it with `empty_ok=True`
   (`layers.py:597`) and `config.py:1643` treats an empty file as setting nothing. So `workspace list` still reports
   `no workspace` for it.
3. `conftest.py`'s autouse `_config_home` fixture (`conftest.py:96`) gives every test its own `XDG_CONFIG_HOME`, so
   no test can write the developer's real file. Tests that run `init` or `doctor` will now leave a user file in
   their own tmp dir.
4. No config key, prompt, command or dashboard tab is added. So `config_edit.py`, `pack_fix.py` and the explain golden
   files don't change. The `setup` entry of `docs/feature-map.md` changes because `init` and `doctor` gain a
   behaviour.

## Design

### 1. When the seed runs (D1)

| Caller | Seeds? |
|---|---|
| `init`, after `safeio.write_new` wrote the pack (`init.py:782`) | yes |
| `init` that refuses (pack already there, symlinked folder, host off, rendered pack does not load, …) | no |
| single-repository `doctor` (`-C <path>` and `--config <file>` included) once `doctor.load_checked` succeeded | yes, before `run_checks`, so the existing `workspace` row reads the new file |
| `doctor` that stops on a pack or config error (`flow.py:146`–`:152`) | no |
| `doctor --all` | no new code: `_run_all` stops with `no workspace` when there is no file, and when there is one, each repository's `cmd_doctor` finds the file present and writes nothing |
| `status`, `explain`, `run`, `dashboard` and every other command | never |

`init` calls `doctor.run_checks` itself (`init.py:766`) before the pack exists, so the seed is never inside
`run_checks`.

### 2. The default root

`checkout = pack.checkout_root(repo)` and `parent = checkout.parent`, compared with `home = Path.home()`. Both are
resolved `Path` objects, never strings, so drive roots and Windows case rules behave. The pure rule
`root_entry(parent, home)` takes `PurePath` objects (so tests can pass `PureWindowsPath`) and returns the entry, or no
entry with a reason:

| Case | Result |
|---|---|
| `parent == home` | no root: `the repository's folder is your home folder` |
| `parent == parent.parent` (a filesystem or drive root) | no root: `the repository's folder is a filesystem root` |
| `home.is_relative_to(parent)` (`parent` holds the home folder, for example `/Users`) (D9) | no root: `the repository's folder holds your home folder` |
| `parent` is under `home` | `"~/" + parent.relative_to(home).as_posix()` |
| `parent` is outside `home` and `parent.as_posix()` starts with `/` | `parent.as_posix()` |
| anything else (for example `D:\src` outside home) | no root: `workspace.roots can't name the repository's folder` |

Then the rendered file is checked once in-process: `yaml.safe_load(text)["workspace"]` must pass
`layers.workspace_settings` and give back exactly `(entry,)` as `roots`. If it does not (a control character in the
path, say), the file is the comments-only one with the last row's reason. No backslash or drive-letter entry is ever
written.

### 3. The file's content (D5)

- A fixed comment header: this is your agentflow user config (personal settings only); agentflow wrote it once and
  never rewrites it; see playbook §14 and §17 and `agentflow config show --effective`.
- With a root: a `workspace:` block with `roots:` holding the one entry, rendered by `yaml.safe_dump`, so any quoting
  is YAML's own.
- Without a root: the header and a commented hint, for example `# workspace:` / `#   roots: ["~/code"]`. The
  comments-only file is fixed text: it never contains a path taken from the repository or the environment, so no
  character in a path can break out of a comment.
- No other key, and no commented example of another key. Nothing in it is a token, command or gate.

### 4. How the file is written

- `safeio.write_new(path, text, mode=0o600)`: exclusive, `FileExistsError` for anything already at the path (file,
  folder, symlink, dangling symlink), `SymlinkRefused` for a symlinked `agentflow/` folder. Then
  `platform_compat.make_owner_only(path, directory=False)`, the seam W2 will back with an ACL. The module never calls
  `os.chmod`, `os.open`, `os.O_NOFOLLOW`, `dir_fd=` or `os.getuid`.
- The caught errors are one constant, `SEED_ERRORS = (OSError, RuntimeError, ValueError,
  platform_compat.PlatformUnsupported)`, so W2 needs no change here. `RuntimeError` covers `Path.home()` with no home
  folder.
- An error from `make_owner_only` after a successful write is caught and the outcome stays `wrote`: the file exists
  and was created `0o600` on POSIX.
- `safeio.write_new` runs `ensure_dir(path.parent)` (a `mkdir`) before it reaches the seam, so on the W1 stub it
  would leave an empty `agentflow/` folder (and `.config/` when missing). So `seed` records the missing parent folders
  before the write and, after any failure, removes the ones it created with `rmdir`, only when empty, deepest first;
  an `rmdir` error is ignored (D10). The module checks no `sys.platform`.

### 5. What each command prints (D3, D4)

| Outcome | `init` prints | `doctor` adds the row |
|---|---|---|
| wrote, with a root | `wrote <path>: workspace.roots is ["<entry>"]` | `ok  user config  created <path> (workspace.roots = ["<entry>"])` |
| wrote, comments only | `wrote <path>: no workspace.roots set (<reason>); add one to use --all views` | `ok  user config  created <path> (no workspace.roots: <reason>)` |
| something already at the path, or `PlatformUnsupported` | nothing | no row |
| any other caught error (`OSError`, no home, …) | `note: <path> was not written: <reason>` (as `_write_empty_backlog` does) | no row |

Every path and reason is printed through `doctor.printable`. `<path>` is shown as `~/…` when it is under the home
folder, else as it is. `init` prints its line right after `_write_empty_backlog` (`init.py:798`), next to the other
`wrote` lines. The `doctor:` section `init` prints afterwards was computed before the seed, so its `workspace` row does
not show the new file; `_workspace_note` still runs last and finds the repository inside the new root, so it prints
nothing.

The `doctor` row comes first in the list, and `doctor`'s exit code is unchanged. Once the root is written, the
existing `workspace` row may warn about sibling checkouts that have no pack (`not_set_up`); that is accepted as it is
(D2), and the docs point to `workspace.exclude` and `workspace.repos`.

### 6. The callers (one line each; no file over 1,000 lines grows)

- `flow.py` (2,387 lines) and `doctor.py` (1,340) must not grow. `cmd_doctor` changes in place, net zero lines:
  `from agentflow import doctor` becomes `from agentflow import doctor, user_seed` (`flow.py:138`), and
  `checks = [*extra, ...]` becomes `checks = [*user_seed.doctor_rows(repo), *extra, *doctor.run_checks(cfg, repo)]`
  (`flow.py:153`). List items are evaluated left to right, so the seed runs before `run_checks`. `doctor.py` doesn't
  change.
- `init.py` (831 lines) gets the import and one call, `user_seed.report_init(repo, out)`, after
  `_write_empty_backlog(repo, found, out)`.

### 7. Docs, changelog, version

- Playbook §14 `workspace.roots` (`agentflow-playbook.md:904`) and §17 (`:1293`, `:1312`) say that `init` and
  `doctor` create the file once, when it is missing, with the repository's parent folder as the root (or comments
  only, and why), and never touch an existing file.
- `SETUP.md` §4.7 (`:223`) and the step list (`:125`) say the file exists after `init` and the key is added to it,
  keeping what is there, instead of creating it.
- `docs/feature-map.md` `setup` entry: the **Files** line adds the user file, and **See it work** says `doctor` may
  create it once and then shows a `user config` row. The feature id stays `setup`.
- `ARCHITECTURES.md` §5.1 module reference gets a row for `user_seed.py`.
- `CHANGELOG.md` gets one `Added` line under `## [Unreleased]`. Then the version goes to the next minor (`3.88` →
  `3.89`, or past whatever `main` holds then) in `pyproject.toml` and `pack.ENGINE_VERSION`, per CLAUDE.md. No
  `pack_fix.py` `Retired` entry, since no engine prompt changes.

## Contracts

### Contracts this module provides

There is no route, message or pack key. The contracts are Python names in `agentflow/user_seed.py` and one file on
disk.

- **C1 `SEED_ERRORS`**: `tuple[type[BaseException], ...]`, exactly `(OSError, RuntimeError, ValueError,
  platform_compat.PlatformUnsupported)`.
- **C2 `Seeded`**: a frozen dataclass `(outcome: Literal["wrote", "present", "failed"], path: Path | None, root: str |
  None, reason: str)`. Its fields, by outcome:

  | `outcome` | When | `path` | `root` | `reason` |
  |---|---|---|---|---|
  | `wrote` | `safeio.write_new` succeeded (an error from `make_owner_only` afterwards included) | the file | the entry, or None for a comments-only file | `""` with a root, else C3's no-root reason |
  | `present` | `FileExistsError`, `SymlinkRefused` or `PlatformUnsupported` | the path | None | `""` |
  | `failed` | any other member of `SEED_ERRORS` (D6) | the path, or None when `layers.user_config_path()` itself raised | None | `printable`-ready text of the error (`str(exc)`, or the class name when that is empty) |

  `present` prints nothing anywhere (D4).
- **C3 `root_entry(parent: PurePath, home: PurePath) -> tuple[str | None, str]`**: pure (no file, clock, env or
  subprocess). Applies the section 2 table, then the round-trip check of section 2 (`yaml.safe_load(render(entry))`
  through `layers.workspace_settings`, whose `.roots` must equal `(entry,)`; a `LayerError` or a mismatch gives the
  table's last reason). Returns `(entry, "")` or `(None, reason)`, where `reason` is one of the section 2 reasons
  verbatim (lower case, no final full stop). The round trip lives here, not in `seed`, so a unit test of C3 covers it.
- **C4 `render(root: str | None) -> str`**: pure. The file text of section 3, ending in one newline. With a root, its
  YAML loads as `{"workspace": {"roots": [root]}}`. Without one, it loads as None, and the text is the same for every
  call.
- **C5 `seed(repo: Path) -> Seeded`**: the only function that touches the file system, `Path.home()` or the
  environment. Never raises any of `SEED_ERRORS` (and doesn't catch a `KeyboardInterrupt` or any other exception).
  Writes at most one file, only where nothing was. Leaves an existing file, folder or symlink at the path untouched.
  Before the write it records which of the file's parent folders do not exist; after any failure of the write it
  removes only those it created, only when empty, deepest first, with `rmdir` (never a recursive delete), and ignores
  an `rmdir` error (D10). After a successful write it removes nothing.
- **C6 `report_init(repo: Path, out: TextIO) -> None`**: calls `seed` once and writes `init`'s line from section 5 to
  `out` (one line, ending in a newline), or nothing for `present`.
- **C7 `doctor_rows(repo: Path) -> list[doctor.Check]`**: calls `seed` once and returns, for `wrote`, exactly
  `[Check(name="user config", status="ok", detail=<section 5 detail>, fix="")]`, else `[]`.
- **C8 the printed texts**: `<path>` is the path as `~/<rest>` when it is under `Path.home()`, else `str(path)`;
  `["<entry>"]` is `json.dumps([entry], ensure_ascii=False)`; each whole line or detail goes through
  `doctor.printable` once. So the four texts are exactly:
  - `init`, root: `wrote <path>: workspace.roots is <json>`
  - `init`, comments only: `wrote <path>: no workspace.roots set (<reason>); add one to use --all views`
  - `init`, failed: `note: <path or "the user config"> was not written: <reason>` (`the user config` when `path` is
    None, D11)
  - `doctor` detail: `created <path> (workspace.roots = <json>)` or `created <path> (no workspace.roots: <reason>)`
- **C9 the file**: at `layers.user_config_path()`, mode `0o600` on POSIX, holding only `workspace.roots` or comments,
  and valid for `layers.load_user_settings`.

`user_seed.py` imports `layers`, `pack`, `safeio`, `platform_compat`, `doctor` and `yaml`; none of them imports
`user_seed`, so there is no cycle. Every name above other than the C1–C7 ones is private to the module.

### Contracts this module needs

- `layers.user_config_path`, `layers.workspace_settings`, `layers.LayerError`, `pack.checkout_root`,
  `safeio.write_new`, `safeio.SymlinkRefused`, `platform_compat.make_owner_only`,
  `platform_compat.PlatformUnsupported`, `doctor.Check` and `doctor.printable`, as they are on `main`. `yaml` is
  already an engine dependency. No new dependency.
- No other spec lists a contract it needs from `issue-230` (checked with grep over `docs/specs/`).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_user_seed.py agentflow/tests/test_init.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_platform_compat.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
git diff --exit-code -- agentflow/tests/fixtures/explain/
```

## Project structure

```
agentflow/user_seed.py               → new: SEED_ERRORS, Seeded, root_entry, render, seed, report_init, doctor_rows
agentflow/init.py                    → import and one call after _write_empty_backlog
agentflow/flow.py                    → cmd_doctor: two lines changed in place, net zero
agentflow/tests/test_user_seed.py    → new
agentflow/tests/test_init.py         → the workspace-note test asserts the new `wrote` line
docs/agentflow-playbook.md, SETUP.md, docs/feature-map.md, ARCHITECTURES.md → section 7
CHANGELOG.md, pyproject.toml, agentflow/pack.py → changelog line and version
```

## Code style

A pure rule beside the code that touches disk, as the repository's mixins and rule modules do:

```python
SEED_ERRORS = (OSError, RuntimeError, ValueError, platform_compat.PlatformUnsupported)


def root_entry(parent: PurePath, home: PurePath) -> tuple[str | None, str]:
    """The `workspace.roots` entry for `parent`, or None and why there is none. Pure: no file, env or clock."""
    if parent == home:
        return None, "the repository's folder is your home folder"
    if parent == parent.parent:
        return None, "the repository's folder is a filesystem root"
    ...
```

## Testing strategy

`agentflow/tests/test_user_seed.py`, using pytest and the existing fixtures (`toy_repo`, the per-test
`XDG_CONFIG_HOME`):

- **Pure rules:** `root_entry` for each row of the section 2 table, with `PurePosixPath` and `PureWindowsPath`
  (`C:\Users\me\src\app` under home gives `~/src` with forward slashes; `D:\src\app` gives no root). `render` round
  trips through `yaml.safe_load` and `layers.workspace_settings`. The comments-only text contains no path.
- **Seed on disk:** writes the file with the parent as root, mode `0o600`. A second call is `present` and writes
  nothing. An existing file (bytes unchanged), a symlink at the path, a dangling symlink and a symlinked `agentflow/`
  folder are left as they are. A repository whose parent is the home folder (a monkeypatched `Path.home`) gets the
  comments-only file, and `workspace list` still reports `no workspace`.
- **Failures:** `safeio.write_new` patched to raise each member of `SEED_ERRORS` (`PlatformUnsupported` included):
  `seed`, `init` and `doctor` return their normal code, print no traceback and write no file. `init` prints the
  `note:` line for `OSError` and nothing for `PlatformUnsupported` or `FileExistsError`.
- **Commands:** `init` prints exactly one `wrote <user file>` line; `doctor` shows one `user config` row and none on
  the second run; `status`, `explain`, `run --dry-run` and `dashboard` (the route that serves the page, not a server
  left running) create no file.
- **W1 stub:** in a subprocess with `sys.platform = "win32"`, as `test_platform_compat.py` does, `init` and `doctor`
  run to their normal end and write no file and leave no new folder. A folder that existed before is kept, a non-empty
  one the seed created is kept, and an `rmdir` error is ignored (D10).
- **Seam rules:** an AST check that `user_seed.py` uses no name rule 5 lists and no `os.chmod`. `test_invariants.py`
  shows the module is reached from `flow.py` and adds no suppression marker.
- Tests that need a symlink or a POSIX mode carry `skipif(sys.platform == "win32", reason=...)`.
- **Existing tests:** `test_init.py::test_init_has_no_workspace_note_inside_the_workspace_or_without_one` is updated
  to assert the `wrote` line. The plan lists the existing tests that run `init` or `doctor` and then assume no user
  file or an exact list of doctor rows, and updates their expectations (or writes a user file first). The seed itself
  never gets a test-only switch.

## Boundaries

- **Always:** go through `safeio.write_new` and `platform_compat`. Catch `SEED_ERRORS` in one place. Print paths and
  reasons through `doctor.printable`. Run the touched tests, `validate` and `uvx ruff@0.17.4 check .`. Bump the
  version with a changelog line.
- **Ask first:** seeding any key besides `workspace.roots`. Seeding from any command other than `init` and a
  single-repository `doctor`. Any change to `doctor.py`, `layers.py`, `safeio.py` or `platform_compat.py`. A new
  config key or environment switch to turn the seed off.
- **Never:** read, rewrite, merge or follow anything already at the path. Write a backslash, drive-letter, relative or
  `~user` entry. Put a repository-derived path in a comment. Let any of `SEED_ERRORS` escape into `init` or `doctor`,
  or change their exit codes. Grow `flow.py` or `doctor.py`. Change the explain golden files. Add a third-party
  import, a project string, a `noqa`, a `type: ignore` or a `pragma: no cover`.

## Success criteria

- [ ] With no user file, `agentflow init` in `~/code/work/app` writes the user file with
      `workspace.roots: ["~/code/work"]`, mode `0o600`, and prints one `wrote …` line.
- [ ] `agentflow doctor` does the same and shows a `user config` row; a second run writes nothing and shows no row.
- [ ] A repository directly in the home folder, or at a filesystem root, gets a comments-only file, `init` and
      `doctor` print the section 5 comments-only text with the reason, and `workspace list` reports `no workspace`.
- [ ] An existing file, a symlink at the path and a symlinked `agentflow/` folder are left as they are, nothing is
      printed about them, and the command exits as it did before.
- [ ] `status`, `explain`, `run --dry-run` and `dashboard` never create the file.
- [ ] With `safeio.write_new` (or `platform_compat.open_dir_nofollow`) raising `PlatformUnsupported`, `user_seed.seed`,
      `init` and `doctor` return their normal result, print no traceback and write no file.
- [ ] Under `sys.platform == "win32"` (subprocess), `init` and `doctor` run to their normal end and write no file
      and leave no empty `agentflow/` folder (or `.config/` folder the seed made) behind.
- [ ] A repository whose parent holds the home folder (`/Users/shared-app`) gets a comments-only file with the reason
      `the repository's folder holds your home folder`.
- [ ] `D:\src\app` outside home gives a comments-only file; a path under home gives `~/…` with forward slashes.
- [ ] `user_seed.py` contains no rule 5 form and no `os.chmod`.
- [ ] Symlink and mode tests carry a `skipif` with a reason on Windows.
- [ ] `flow.py` and `doctor.py` do not grow; `init.py` stays under 1,000 lines.
- [ ] `bin/agentflow validate` prints "0 warnings", `uvx ruff@0.17.4 check .` passes, and
      `agentflow/tests/fixtures/explain/*.txt` are unchanged.
- [ ] Playbook §14/§17, `SETUP.md`, the feature map's `setup` entry, `ARCHITECTURES.md` §5.1 and `CHANGELOG.md`
      are updated, and the version is bumped in both places (`test_packaging.py` passes).

## Out of scope (deferred)

- The Windows backend, `platform_degraded`, the `doctor` guarantee report and the `windows-latest` CI job (#208 W2,
  W3).
- Moving the Windows default path to `%APPDATA%`.
- Creating the file from `status`, `run`, `dashboard` or any read-only command, or from `doctor --all` (D1).
- Seeding keys other than `workspace.roots` (budgets, notifications, `workspace.graph`) (D5).
- Migrating an existing file, or changing the roots of a file the user already has.
- Quieting `doctor`'s `workspace` row about `not_set_up` siblings (D2).

## Decisions

| # | Decision |
|---|---|
| D1 | Only `init` after it wrote the pack, and a single-repository `doctor` that loaded its config, seed the file; `doctor` seeds in `cmd_doctor` before `run_checks`. `doctor --all` and a `doctor` that stops on a pack or config error write nothing. (idea q1, answer A) |
| D2 | The sibling `not_set_up` warnings in `doctor`'s `workspace` row after the seed are accepted as they are; the docs point to `workspace.exclude` and `workspace.repos`. (idea q2, answer A) |
| D3 | A comments-only file is reported with its reason: `init` prints `wrote <path>: no workspace.roots set (<reason>); add one to use --all views`, `doctor` adds an `ok` row `user config: created <path> (no workspace.roots: <reason>)`. (idea q3, answer A) |
| D4 | `PlatformUnsupported` or anything already at the path: nothing printed. Any other caught error: `init` prints one `note: <path> was not written: <reason>` line, `doctor` shows no row. (idea q4, answer A) |
| D5 | The file holds a short comment header and `workspace.roots`, or only the commented `workspace:` hint; no other keys and no commented examples. (idea q5, answer A) |
| D6 | "Any other caught error" in D4 covers every member of `SEED_ERRORS` except `PlatformUnsupported` and the "already there" errors (`FileExistsError`, `SymlinkRefused`), so no home folder (`RuntimeError`) prints the note too. Derived from D4 and the idea question's list of failures, which names "no home folder". |
| D7 | `cmd_doctor` changes in place with net zero lines and the doctor row is built in `user_seed.py`, so neither `flow.py` nor `doctor.py` grows. Derived from the issue's "no file over 1,000 lines grows" and CLAUDE.md's size rule. |
| D8 | The comments-only text never holds a path, and a root is written only after the rendered YAML round-trips through `layers.workspace_settings`. Derived from the issue's "a path that `workspace_settings` would reject" and the rule that repository bytes are untrusted. |
| D9 | A parent folder that holds the home folder (`home.is_relative_to(parent)`, for example `/Users` or `/home`) is not a safe root: the file is comments-only with the reason `the repository's folder holds your home folder`, and the operator adds a root by hand. It widens the issue's two unsafe cases (home folder, filesystem root) by one, because such a root makes every `--all` view and the workspace scan walk into every folder of home. (Q1, answer A) |
| D10 | `seed` records which of the file's parent folders are missing before the write. After any failure it removes only those it created, only when empty, deepest first, with `rmdir` (never a recursive delete); an `rmdir` error is ignored. This keeps the issue's "write nothing" on the W1 `win32` stub, where `safeio.write_new` runs `ensure_dir` before `PlatformUnsupported`, with no platform check in `user_seed.py` and no change for W2. (Q2, answer A) |
| D11 | When `layers.user_config_path()` itself fails (no home folder), `init` prints `note: the user config was not written: <reason>`: D4's note line with a fixed name in place of the path. `doctor` shows no row. (Q3, answer A) |

## Open Questions

None.

**Resolved (2026-12-18, each as recommended)**

- **Q1 — A parent folder that holds the home folder.** A parent with `home.is_relative_to(parent)` is not a safe root:
  C3 returns no root with the reason `the repository's folder holds your home folder` (D9; section 2 table, C3).
- **Q2 — The empty `agentflow/` folder on the W1 `win32` stub.** `seed` records the file's missing parent folders
  before the write and, after any failure, removes only those it created, only when empty, deepest first, with
  `rmdir`; an `rmdir` error is ignored (D10; section 4, C5, success criteria).
- **Q3 — `init`'s note when there is no path to name.** `init` prints `note: the user config was not written:
  <reason>` when `path` is None (D11; C8).

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`,
with `security-and-hardening` (the change touches `init.py`).
