# Platform support W3: `doctor`'s Windows guarantee report and the Windows docs (issue-238) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On native Windows, `agentflow doctor` prints a `platform` "Windows support: experimental" row and one row per platform guarantee (`full` → `ok`, `degraded` → `warn`, `unavailable` → `fail`), read from the same source as the run's `platform_degraded` event; the docs cover Windows (WSL recommended, native experimental).

**Architecture:** One new rule module, `agentflow/platform_report.py`: a pure `report(guarantees, sh, refusal)` over a `ROWS` table, and a thin `rows()` reader that is `[]` off Windows. `doctor.run_checks` gets one call that replaces the `keep awake` append on the same line, so `doctor.py` (1,340 lines) doesn't grow and POSIX output is byte-identical. The rest is docs, CI's windows list, the changelog and the version.

**Tech Stack:** Python 3.12 stdlib (`typing.NamedTuple`, `typing.Literal`, `collections.abc.Mapping`), pytest, GitHub Actions.

**Spec:** `docs/specs/agentflow-issue-238.md` (W3). It cites specs 208 and 237 (C1, C4, C5, D1–D26) as settled. Section numbers below (§2 and so on) are the 238 spec's; C6 is its contract.

## Global Constraints

- `platform_report` imports only `platform_run`, `platform_compat` and the stdlib; never `doctor` (cycle, D32). It imports on every platform.
- The levels are read only through `platform_run.guarantees()` at call time; never copy `DEGRADED` into the report (D27).
- No C1 name, config key, dashboard view or `platform_degraded` payload change. `platform_posix.py`, `platform_windows*.py`, `platform_run.py` are not edited.
- `doctor.py` stays at 1,340 lines or fewer (`wc -l agentflow/doctor.py`); no file over 1,000 lines grows (so no test goes into `test_doctor.py`).
- On macOS and Linux `doctor`'s output is byte-for-byte unchanged; the existing `test_doctor.py`, `test_doctor_ghe.py`, `test_switches.py`, `test_user_seed.py` pass unmodified.
- Engine deps stay stdlib + `pyyaml>=6`; no `noqa`, `type: ignore` or `pragma: no cover`; `uvx ruff@0.17.4 check .` prints `All checks passed!`.
- The golden `agentflow/tests/fixtures/explain/*.txt` are byte-identical. The feature map's `setup` id stays.
- Never offer the `bin/agentflow` symlink install on native Windows (D9). The "experimental" label wording is fixed (D8).

## Review Focus

1. **No `sh` on Windows must still print the whole table.** `rows()` catches `PlatformUnsupported` and returns the ten rows with `gate shell` `fail`; `doctor` exits 1 with the install hint, never a traceback. Tests: Task 1 `test_rows_on_windows_without_sh_fails_the_gate_shell`, Task 1 Part B `test_cli_doctor_exits_1_and_names_git_for_windows`.
2. **POSIX output must not change, and `rows()` must not look up `sh` off Windows** (a lookup there runs `shutil.which` and could raise). Test: Task 1 `test_rows_is_empty_off_windows_and_makes_no_lookup` patches `shell_command` to raise `AssertionError`.
3. **A future `"unavailable"` in the event payload** must give a `fail` row that counts in the exit code. Test: Task 1 `test_unavailable_value_fails_the_row`.
4. **Unknown keys and values in `guarantees`** (a later C1 name, `"full"`) count for nothing; a `shell_command` key never changes `gate shell`. Test: Task 1 `test_unknown_keys_and_values_count_for_nothing`.
5. **An `sh` path with spaces** (`C:\Program Files\Git\usr\bin\sh.exe`) is shown verbatim, not quoted or cut. Test: Task 1 `test_gate_shell_ok_names_the_path`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/platform_report.py` (new, ~90 lines) | The Windows guarantee rows: `ROWS` (§2 as data), pure `report`, thin `rows` | C6: `Row`, `Guarantee`, `ROWS`, `report`, `rows` | `doctor.py` (one line), tests |
| `agentflow/doctor.py` (modify `:25`, `:1249-1250` docstring, `:1282`) | One call, before `keep awake` | unchanged | — |
| `agentflow/tests/test_platform_report.py` (new) | Mapping, one source, `report`, `rows`, doctor wiring; every platform | — | — |
| `agentflow/tests/test_windows_e2e.py` (modify) | One `win32`-only case on the real `rows()` | — | — |
| `.github/workflows/ci.yml` (modify `:73-83`) | Adds `test_platform_report.py` to the windows list | — | — |
| docs, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | §6 | — | — |

`platform_report.py` is the engine's rule-module convention (CLAUDE.md): `report` reads no file, clock, environment or process; `rows` is the only reader, and it reads `platform_run.ON_WINDOWS`, `platform_run.guarantees` and `platform_compat.shell_command` as module attributes at call time (`from agentflow import platform_compat, platform_run`; never `from ... import ON_WINDOWS`).

---

### Task 1: `platform_report.py`, the one call in `doctor`, their tests, and the windows CI list

Part A builds the module (Steps 1–5); Part B wires it into `doctor` (Steps 6–11). One task, one commit: see the note after Step 5.

**Depends on:** none

**Files:**
- Create: `agentflow/platform_report.py`
- Create: `agentflow/tests/test_platform_report.py`
- Modify: `.github/workflows/ci.yml` (windows job's pytest list, add `agentflow/tests/test_platform_report.py` after `test_platform_windows_acl.py`)
- Modify (Part B): `agentflow/doctor.py`, `agentflow/tests/test_windows_e2e.py`

**Interfaces:**
- Consumes: `platform_run.guarantees() -> dict[str, str]`, `platform_run.ON_WINDOWS: bool`, `platform_compat.shell_command(command: str) -> tuple[str | list[str], bool]`, `platform_compat.PlatformUnsupported`, `platform_compat.__all__`, `platform_windows_rules.DEGRADED` (tests only).
- Produces (C6):
  - `Row = tuple[str, Literal["ok", "warn", "fail"], str, str]` — `(name, status, detail, fix)`.
  - `class Guarantee(NamedTuple): name: str; c1: tuple[str, ...]; degraded: str; fix: str; full: str`.
  - `ROWS: tuple[Guarantee, ...]` — nine entries, §2's order.
  - `report(guarantees: Mapping[str, str], sh: str | None, refusal: str | None) -> list[Row]`.
  - `rows() -> list[Row]`.
  - Module constants the tests use: `LABEL: Row = ("platform", "warn", "Windows support: experimental", LABEL_FIX)`, `INSTALL_SH: str`.

**Exact copy** (§2, §3; the fix wording is the plan's, per §2). Constants:

- `LABEL_FIX = "WSL gives every guarantee in full; see playbook §12, Windows"`
- `WSL_FIX = "nothing to do: WSL gives this guarantee in full (playbook §12, Windows)"`
- `WEAKER = "weaker than on POSIX; the run's platform_degraded event names it"` (the degraded reason of a row that is `full` on Windows today; shown only if a later payload marks it)
- `INSTALL_SH = "install Git for Windows (https://gitforwindows.org) and keep `git` on PATH; runs are refused until then"`

`ROWS`, in order (`name` / `c1` / `degraded` / `fix` / `full`):

| name | c1 | degraded | fix | full |
|---|---|---|---|---|
| `locks` | `lock`, `unlock` | WEAKER | WSL_FIX | `` `msvcrt.locking` on byte 0 of each lock file `` |
| `process trees` | `spawn_options`, `track`, `terminate_tree`, `kill_tree`, `detach_options`, `pid_alive`, `rss_mb` | WEAKER | WSL_FIX | `each agent, gate and worker runs in a Job Object that ends as one` |
| `safe opens` | `open_nofollow`, `open_dir_nofollow`, `open_nonblock` | WEAKER | WSL_FIX | `reparse points, devices and pipes are refused in every path component` |
| `folder-relative files` | `create_new_in`, `unlink_in`, `open_in`, `open_dir_in`, `stat_in`, `replace_in` | `` no `dir_fd`: a parent folder swapped for a junction between the check and the write is not caught `` | WSL_FIX | `each file is opened relative to its pinned parent folder` |
| `directory fsync` | `fsync_dir` | `a no-op: NTFS journals metadata, but a crash may lose a name just created` | WSL_FIX | `each new name is synced to disk with its folder` |
| `owner-only files` | `owner_only`, `make_owner_only` | WEAKER | WSL_FIX | `the owner SID and a DACL that lets in only the owner, SYSTEM and Administrators` |
| `cancel identity` | `tree_check`, `process_info` | `` `cancel` checks job membership and the start time; the command line is not read `` | WSL_FIX | `` `cancel` checks the process's command line and start time `` |
| `hangup` | `hangup_signals` | `no SIGHUP: closing the console can end a foreground runner` | `` start long runs with `agentflow run --detach` (or `resume --detach`) `` | `the runner ignores SIGHUP, so closing the terminal does not end it` |
| `gate shell` | `shell_command` | `""` | INSTALL_SH | `runs gate and condition commands` |

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_platform_report.py` (module docstring: "`platform_report`: the Windows guarantee rows `doctor` prints (issue #238, C6)"). Imports: `pytest`, `from agentflow import platform_compat, platform_report, platform_run`, `from agentflow.platform_report import LABEL, ROWS, report, rows`, `from agentflow.platform_windows_rules import DEGRADED`. Constants: `SH = "C:\\Program Files\\Git\\usr\\bin\\sh.exe"`, `REFUSAL = "no sh.exe found next to git; install Git for Windows"`. Tests and their assertions:

```python
def test_every_c1_name_is_in_exactly_one_row():
    names = [n for g in ROWS for n in g.c1]
    assert len(names) == len(set(names))
    assert set(names) == set(platform_compat.__all__) - {"PlatformUnsupported"}
    assert set(DEGRADED) <= set(names)

def test_one_source_the_warn_rows_are_the_event_payload():
    got = report(platform_run.guarantees(), SH, None)
    by_name = {g.name: g for g in ROWS}
    warn = {n for row in got[1:] if row[1] == "warn" for n in by_name[row[0]].c1}
    assert warn == set(platform_run.guarantees())
    assert all(row[1] == "ok" for row in got[1:] if row[0] not in {"folder-relative files", "directory fsync", "cancel identity", "hangup"})

def test_levels_are_read_not_copied(monkeypatch):
    monkeypatch.setattr(platform_run, "guarantees", lambda: {**dict.fromkeys(DEGRADED, "degraded"), "lock": "degraded"})
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", lambda c: ([SH, "-c", c], False))
    locks = dict((r[0], r) for r in rows())["locks"]
    assert locks[1] == "warn" and locks[2].startswith("degraded: ")

def test_unavailable_value_fails_the_row():
    row = dict((r[0], r) for r in report({"fsync_dir": "unavailable"}, SH, None))["directory fsync"]
    assert row == ("directory fsync", "fail", "unavailable: a no-op: NTFS journals metadata, but a crash may lose a name just created", platform_report.WSL_FIX)

def test_unknown_keys_and_values_count_for_nothing():
    got = report({"keychain": "degraded", "lock": "full", "shell_command": "unavailable"}, SH, None)
    assert [r[1] for r in got[1:]] == ["ok"] * 9

def test_label_first_then_nine_rows_in_order_each_detail_starting_with_its_level():
    got = report(platform_run.guarantees(), SH, None)
    assert len(got) == 10 and got[0] == LABEL
    assert LABEL[:3] == ("platform", "warn", "Windows support: experimental")
    assert [r[0] for r in got[1:]] == ["locks", "process trees", "safe opens", "folder-relative files", "directory fsync", "owner-only files", "cancel identity", "hangup", "gate shell"]
    assert all(r[2].split(": ", 1)[0] in {"full", "degraded", "unavailable"} for r in got[1:])
    assert all(r[3] == "" for r in got if r[1] == "ok")
    hangup = got[8]
    assert hangup[1] == "warn" and "--detach" in hangup[3]

def test_gate_shell_ok_names_the_path():
    assert report({}, SH, None)[-1] == ("gate shell", "ok", f"full: {SH} runs gate and condition commands", "")

def test_gate_shell_fails_with_the_refusal_whatever_sh_is():
    for sh in (None, SH):
        row = report({}, sh, REFUSAL)[-1]
        assert row[:3] == ("gate shell", "fail", f"unavailable: {REFUSAL}")
        assert "Git for Windows" in row[3] and "https://gitforwindows.org" in row[3]

def test_report_without_sh_or_refusal_is_a_caller_bug():
    with pytest.raises(ValueError):
        report({}, None, None)

def test_rows_is_empty_off_windows_and_makes_no_lookup(monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", False)
    monkeypatch.setattr(platform_compat, "shell_command", _boom)   # _boom raises AssertionError("looked up")
    assert rows() == []

def test_rows_on_windows_with_sh(monkeypatch): ...            # ON_WINDOWS True, shell_command -> ([SH, "-c", c], False)
    # rows() == report(platform_run.guarantees(), SH, None)

def test_rows_on_windows_without_sh_fails_the_gate_shell(monkeypatch): ...
    # shell_command raises platform_compat.PlatformUnsupported(REFUSAL)
    # got = rows(); len(got) == 10; got[-1][:3] == ("gate shell", "fail", f"unavailable: {REFUSAL}")

def test_rows_lets_any_other_error_through(monkeypatch): ...   # shell_command raises OSError -> pytest.raises(OSError)

def test_rows_with_a_string_shell_form_is_a_caller_bug(monkeypatch): ...  # returns ("", True) -> pytest.raises(ValueError)
```

`_boom` is a module-level `def _boom(command): raise AssertionError("looked up")` (no assigned lambda: E731).

- [x] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py --import-mode=prepend -q`
Expected: collection error, `ImportError: cannot import name 'platform_report'`.

- [x] **Step 3: Implement `agentflow/platform_report.py`**

Module docstring: what it is (issue #238, C6, D27–D33), that it is pure but for `rows()`, and that it never imports `doctor`. The constants and `ROWS` above, verbatim. `report`: the per-row rule is C6's — for a row other than `gate shell`, `values = {guarantees.get(n) for n in g.c1}`; `"unavailable"` in values → `(name, "fail", f"unavailable: {g.degraded}", g.fix)`, elif `"degraded"` → `(name, "warn", f"degraded: {g.degraded}", g.fix)`, else `(name, "ok", f"full: {g.full}", "")`. `gate shell` (matched by `g.name == "gate shell"`): `refusal` first, then `sh` (`f"full: {sh} {g.full}"`), both None → `ValueError("report needs sh or refusal")`. `rows()`: `if not platform_run.ON_WINDOWS: return []`; call `platform_compat.shell_command("")` in a `try` that catches only `platform_compat.PlatformUnsupported` (`refusal = str(exc)`, `sh = None`); on return, `sh = argv[0] if isinstance(argv, list) else None` (a `str` form is impossible on `win32`, so `report` raises `ValueError` for it); then `return report(platform_run.guarantees(), sh, refusal)`.

- [x] **Step 4: Add `agentflow/tests/test_platform_report.py` to the windows job's list** in `.github/workflows/ci.yml` (one line, after `agentflow/tests/test_platform_windows_acl.py`).

- [x] **Step 5: Run the module's tests and lint**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py --import-mode=prepend -q`
Expected: all pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

`test_invariants.py`'s rule 2 (`test_every_engine_module_is_reached_by_an_entry`) fails for a module `flow.py` doesn't reach, so the `portability` gate passes only once `doctor` imports `platform_report`: that is why the doctor call (Part B) is in this same task, not a task of its own.

#### Part B: the one call in `doctor`, its tests, and the Windows end-to-end case

**Files (Part B):**
- Modify: `agentflow/doctor.py:25` (add `platform_report` after `platform_compat` in the one-line `from agentflow import …`), `:1249-1250` (`run_checks` docstring: "…the workspace (when the user's settings name one), keeping the machine awake…" becomes "…the workspace (when the user's settings name one), the Windows platform rows (on `win32`), keeping the machine awake…", same two lines), `:1282`.
- Modify: `agentflow/tests/test_platform_report.py` (append the doctor tests)
- Modify: `agentflow/tests/test_windows_e2e.py` (append one test)

**Interfaces (Part B):**
- Consumes: `platform_report.rows() -> list[Row]`, `platform_report.ROWS`, `doctor.Check`, `doctor.run_checks(cfg, repo) -> list[Check]`, `flow.main(argv) -> int`, conftest's `tmp_cfg` and `run_git(cwd, *args)`.
- Produces: `doctor` output per C6's "doctor output" bullet.

- [x] **Step 6: Write the failing doctor tests** (append to `test_platform_report.py`; also import `keepawake`, `doctor`, `flow`, `from agentflow.config import load_config`, `from conftest import run_git`). A fixture keeps them platform-independent and free of real tools:

```python
@pytest.fixture
def doctor_repo(tmp_cfg, tmp_path, monkeypatch):
    """tmp_path as a repo with origin; no agent or gh row runs a real program; keep-awake fixed."""
    run_git(tmp_path, "init", "-q", "-b", "main")
    run_git(tmp_path, "remote", "add", "origin", "https://example.invalid/r.git")
    monkeypatch.setattr(doctor, "_agent_checks", _no_agents)            # def _no_agents(cfg, repo): return []
    monkeypatch.setattr(doctor, "_gh_check", _gh_ok)                    # def _gh_ok(repo): return doctor.Check("gh", "ok", "faked")
    monkeypatch.setattr(keepawake, "describe", _caffeinate)             # def _caffeinate(platform=None): return "caffeinate"
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    return tmp_path, tmp_cfg({})        # tests unpack: repo, path = doctor_repo
```

The fail-count and exit-code tests compare against each other rather than assume an all-`ok` table, so a gate program missing on the machine (or on `windows-latest`) can't break them.

Tests:
- `test_doctor_places_the_windows_rows_before_keep_awake(doctor_repo, monkeypatch)`: `shell_command` → `([SH, "-c", c], False)`; `names = [c.name for c in doctor.run_checks(load_config(path), repo)]`; `i = names.index("keep awake")`; `assert names[i - 10:i] == ["platform", *(g.name for g in ROWS)]`; and every one of those checks `isinstance(c, doctor.Check)`.
- `test_doctor_has_no_platform_rows_off_windows(doctor_repo, monkeypatch)`: `ON_WINDOWS` False, `shell_command` → `_boom`; `names` has none of `"platform"` or any `ROWS` name.
- `test_a_missing_sh_adds_exactly_one_failure(doctor_repo, monkeypatch)`: count `status == "fail"` with `shell_command` returning, then raising `PlatformUnsupported(REFUSAL)`; `assert missing == found + 1`, and the `gate shell` check is the new `fail`.
- `test_cli_doctor_exits_1_and_names_git_for_windows(doctor_repo, monkeypatch, capsys)`: `monkeypatch.chdir(repo)`, `shell_command` raising; `assert flow.main(["doctor", "--config", str(path)]) == 1`; `out = capsys.readouterr().out`; `"https://gitforwindows.org" in out`, `REFUSAL in out`, `"Windows support: experimental" in out`.

- [x] **Step 7: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py --import-mode=prepend -q`
Expected: the four doctor tests FAIL (`ValueError: 'platform' is not in list` / no `gate shell` row / exit without the hint); Part A's tests pass.

- [x] **Step 8: Edit `doctor.py`**: `:1282` becomes exactly `    checks.extend([*(Check(*row) for row in platform_report.rows()), _keepawake_check()])`; the import and docstring edits above, each within its existing line(s).

- [x] **Step 9: Run the tests, the unchanged doctor tests, invariants and the line count**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py agentflow/tests/test_doctor.py agentflow/tests/test_doctor_ghe.py agentflow/tests/test_switches.py agentflow/tests/test_user_seed.py --import-mode=prepend -q`
Expected: all pass, with `test_doctor.py` etc. unmodified.
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q` → pass.
Run: `wc -l agentflow/doctor.py` → `1340` or fewer.

- [x] **Step 10: Add the `win32` case** to `agentflow/tests/test_windows_e2e.py` (the file's `pytestmark` already skips off `win32`; add `platform_report, platform_run` to its `from agentflow import …`):

```python
def test_doctor_reports_the_real_windows_guarantees():
    got = platform_report.rows()
    assert platform_run.ON_WINDOWS and len(got) == 10
    assert got[0][:3] == ("platform", "warn", "Windows support: experimental")
    name, status, detail, _ = got[-1]
    assert (name, status) == ("gate shell", "ok")
    assert Path(detail.removeprefix("full: ").removesuffix(" runs gate and condition commands")).is_file()
    payload = set(platform_run.guarantees())
    for g, row in zip(platform_report.ROWS[:-1], got[1:-1]):
        assert row[2].startswith(("degraded: " if payload & set(g.c1) else "full: "))
```

It runs only in the windows CI job (it is skipped locally on macOS/Linux; confirm with `-rs` that it is collected and skipped).

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_windows_e2e.py --import-mode=prepend -q -rs` → all skipped (not errors).
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 11: Commit** (the runner commits): "Add platform_report and show the Windows guarantee rows in doctor".

---

### Task 2: The Windows docs

**Depends on:** Task 1

**Files:**
- Modify: `docs/agentflow-playbook.md` (§8 `:431`, §12 `:694-729` and a new `### Windows` subsection at the end of §12, before `## 13.`, §13 `:786`)
- Modify: `SETUP.md` (Step 1 table `:37`, Step 2 install questions `:78-81`, Step 3 plan `:117`, 4.1 `:147-148`, 4.2 `:153-165`, Step 5 verify `:234`)
- Modify: `docs/feature-map.md:7-12` (`setup` entry), `docs/specs/agentflow-issue-163.md:491`, `docs/specs/agentflow-issue-208.md:441`, `ARCHITECTURES.md:328`

**Interfaces:**
- Consumes: the row names, levels and reasons of Task 1's `ROWS` table, `LABEL`, `INSTALL_SH` (copy them; don't paraphrase the row names).

- [ ] **Step 1: Playbook.** §8: the keep-awake sentence names `SetThreadExecutionState` on Windows beside `caffeinate` and `systemd-inhibit`. §12's `doctor` row: on native Windows, a `platform` row ("Windows support: experimental", `warn`), then `locks`, `process trees`, `safe opens`, `folder-relative files`, `directory fsync`, `owner-only files`, `cancel identity`, `hangup`, `gate shell`, each `full`/`degraded`/`unavailable`; `gate shell` is `fail` without Git for Windows' `sh` and `doctor` exits 1; its `keep awake` text names `SetThreadExecutionState`. New `### Windows` (end of §12): WSL is recommended (it is Linux: every guarantee `full`, follow the Linux path); native is experimental; native needs Git for Windows, whose `sh` runs gate and condition commands, and a run is refused without it; one line per degraded guarantee with Task 1's reason (`folder-relative files`, `directory fsync`, `cancel identity`, `hangup`), and that every native run records them in its `platform_degraded` event; `--detach` for long runs; the entry point is the `uv tool install` console script (no `bin/agentflow`, D9). §13: supported platforms are macOS, Linux and Windows under WSL (full), and native Windows (experimental, `uv tool install` only).

- [ ] **Step 2: `SETUP.md`.** Step 1: `uname -s` printing `MINGW*`, `MSYS*` or `CYGWIN*` (Git Bash) is native Windows; inside WSL it prints `Linux` and the Linux path applies unchanged. On native Windows, Step 2 first asks: "1) Use WSL (recommended: every guarantee in full), 2) Native Windows (experimental)"; choosing WSL tells the user to open their WSL shell and start this guide there. The native path: install `uv`, `gh` and Git for Windows from their official installers (https://docs.astral.sh/uv/, https://cli.github.com, https://gitforwindows.org), install agentflow only as a `uv` tool (the install question and Step 3's plan do not offer the symlink to `bin/agentflow`), and Step 5 expects the `platform` row and the nine guarantee rows in `doctor`, with `gate shell` `ok`. macOS and Linux text unchanged.

- [ ] **Step 3: Feature map, specs, architecture.** `docs/feature-map.md` `setup` (id unchanged): append to **See it work** "on native Windows it also prints a `platform` row (`Windows support: experimental`) and one row per platform guarantee, `full`, `degraded` or `unavailable`, and a missing Git for Windows `sh` makes `gate shell` fail"; add `[platform_report.py](../agentflow/platform_report.py)` to **Code**. Spec 163 `:491`: "(the engine's platforms are macOS, Linux and Windows; native Windows is experimental)". Spec 208, after `:441`: "W3's own spec, the `doctor` guarantee report and the Windows docs, is `docs/specs/agentflow-issue-238.md`." `ARCHITECTURES.md` §5.1, a row after `platform_run.py`: `| | `platform_report.py` | The Windows guarantee rows `doctor` prints before `keep awake`: a `platform` "experimental" row, then each guarantee full, degraded or unavailable, with levels read from `platform_run.guarantees()`; `[]` off Windows. |`

- [ ] **Step 4: Run the doc checks**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_map.py agentflow/tests/test_portability.py --import-mode=prepend -q` → pass.
Run: `bin/agentflow validate` → `0 warnings`.

- [ ] **Step 5: Commit** (the runner commits): "Document Windows support: WSL recommended, native experimental".

---

### Task 3: Changelog and version

**Depends on:** Task 2

**Files:**
- Modify: `CHANGELOG.md`, `pyproject.toml:7`, `agentflow/pack.py:27`

- [ ] **Step 1: Changelog.** Under `## [Unreleased]` → `### Added`: "`doctor` on native Windows reports each platform guarantee as full, degraded or unavailable, under a 'Windows support: experimental' row; the docs cover Windows (WSL recommended)." Then rename `## [Unreleased]` to `## [3.93] - <today>` with a fresh empty `## [Unreleased]` above it.
- [ ] **Step 2: Version.** `3.92` → `3.93` in `pyproject.toml` (`[project] version`) and `ENGINE_VERSION` in `agentflow/pack.py`. If `main` already has `3.93` or later (`git show origin/main:agentflow/pack.py | grep ENGINE_VERSION`), use the next minor past it in both files and the heading. Leave `.agentflow/config.yaml` `version:` alone.
- [ ] **Step 3: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q` → pass.
Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
Run: `wc -l agentflow/doctor.py` → `1340` or fewer.

- [ ] **Step 4: Commit** (the runner commits): "Bump the version to 3.93 for the Windows doctor report".

---

## Coverage check (spec → task)

| Spec | Task |
|---|---|
| §1 one source, levels (D27) | 1 (`test_one_source_…`, `test_levels_are_read_not_copied`, `test_unavailable_value_fails_the_row`) |
| §2 rows, map, label, fixes (D28, D29, D33) | 1 (`ROWS`, mapping test, label test) |
| §3 gate shell | 1 (`report`/`rows` sh tests; Part B CLI exit 1) |
| §4 module, C6 (D30, D32) | 1 |
| §5 one call, no growth, `init` gets the rows | 1 Part B (`init` reaches the rows through the same `run_checks`) |
| §6 docs | 2; changelog/version 3 |
| Testing: windows CI list, e2e case | 1 (Step 4 ci.yml, Step 10 e2e) |
| POSIX unchanged | 1 Step 9 (existing doctor tests unmodified) |
