# Spec: Platform support W3: `doctor` reports each Windows guarantee as full, degraded or unavailable, and the docs cover Windows — V1

Status: proposed

**Depends on:** issue-237

Module `issue-238`, from GitHub issue #238. The issue is the design input. It is the third slice (W3) of the Windows
work that `docs/specs/agentflow-issue-208.md` designs (§7, D8). W2 (`docs/specs/agentflow-issue-237.md`, PR #242)
built the backend it reports on. **Specs 208 and 237 stay the source of truth for what they settle**: the guarantee
table (208 §5), the mechanisms (237 §3), the `platform_degraded` event (C4), the `DEGRADED` tuple (C5) and decisions
D1–D26. This spec cites them and records only what W3 adds: decisions D27–D33. The five idea questions were answered
by a human (each as recommended); they are D27–D31.

In short:

- On native Windows, `agentflow doctor` prints a `platform` row, "native Windows is supported" (`ok`), then one
  row per platform guarantee with its level: `full` (`ok`), `degraded` (`warn`) or `unavailable` (`fail`).
- The levels come from the one tuple the run's `platform_degraded` event uses (`platform_windows_rules.DEGRADED`, read
  through `platform_run.guarantees()`), so the report and the event can't disagree (D27).
- With no Git for Windows `sh`, the `gate shell` row is `fail`, names what to install, and `doctor` exits 1.
- On macOS and Linux nothing in `doctor`'s output changes, and `doctor.py` doesn't grow.
- The playbook, `SETUP.md`, the feature map and spec 163 cover Windows: native Windows is supported, and WSL is for
  people who already work in it (D34 and D37 of `agentflow-issue-342.md`).

## Objective

After W2, agentflow runs on native Windows, but some guarantees are weaker there than on POSIX (208 §5, 237 §3).
A run records them in its `platform_degraded` event, but nothing tells the operator **before** a run, and the docs
name only macOS and Linux.

**Who benefits:** a developer on Windows deciding whether to run agentflow natively or under WSL, and an operator
reading `doctor` to see why a run on Windows behaves differently.

What the code and docs have today (checked at `fce0fb5d`):

- `agentflow/doctor.py` is 1,340 lines (over the 1,000-line limit, so it must not grow). `Check(name, status,
  detail, fix)` is at `:45`. `run_checks` (`:1248-1286`) has no platform row; it appends `_keepawake_check()` at
  `:1282`. `render` is at `:1326`. `flow.py:152` (`cmd_doctor`) and `init.py:767` call `run_checks`; `cmd_doctor`
  exits 1 on any `fail`.
- `agentflow/platform_run.py:31` `guarantees() -> dict[str, str]` returns `{name: "degraded" for name in DEGRADED}`
  (the event's payload); `ON_WINDOWS` (`:21`) is the flag tests patch; `sh_refusal()` (`:43`) gives the no-`sh`
  message on `win32`.
- `agentflow/platform_windows_rules.py:17` `DEGRADED`: `create_new_in`, `unlink_in`, `open_in`, `open_dir_in`,
  `stat_in`, `replace_in`, `fsync_dir`, `tree_check`, `process_info`, `hangup_signals`. Its docstring already says
  `doctor` reads it.
- `platform_compat.__all__` (`:76-81`): `PlatformUnsupported` and 25 C1 functions.
- `keepawake.describe("win32")` returns `"SetThreadExecutionState"`, so the existing `keep awake` row is already `ok`
  on Windows.
- Docs: `SETUP.md:37` detects the OS with `uname -s` and offers macOS (`brew`) and Linux paths only (`:147-148`);
  `bin/agentflow` is a `#!/bin/sh` script (`readlink -f`) that doesn't run on native Windows. Playbook §8
  (`docs/agentflow-playbook.md:431`) and §12's `doctor` row (`:698`) name only `caffeinate` and `systemd-inhibit`;
  §12 (`:694`) and §13 (`:786`) name no platform. `docs/specs/agentflow-issue-163.md:491` says "the engine's
  platforms are macOS and Linux". The feature map's `setup` entry (`docs/feature-map.md:7-12`) has no platform
  report.
- CI's `windows` job (`.github/workflows/ci.yml:49-83`) runs a named list of test files.

## Assumptions

1. 208 §5, 237 §3–§5, C4, C5 and D1–D26 are settled and shipped (PR #242). This spec doesn't reopen them.
2. `platform_compat.shell_command("")` on `win32` returns `([<sh path>, "-c", ""], False)` or raises
   `PlatformUnsupported` with the install hint (237 §3, D25), and its lookup is cached per process, so calling it from
   `doctor` costs one `shutil.which("git")` at most.
3. The only guarantee that can be `unavailable` today is the gate shell: every other guarantee has a substitute on
   Windows (208 §5, D1). C4 already allows an `"unavailable"` value in the future.

## Design

### 1. One source for the levels (D27)

No C1 name is added. The report reads `platform_run.guarantees()` at call time, which is built from
`platform_windows_rules.DEGRADED`, the same payload the `platform_degraded` event writes. A row's level is:

- `unavailable` when any of its C1 names has the value `"unavailable"` in `guarantees()` (none today; C4 allows it),
- else `degraded` when any of its C1 names is in `guarantees()` with `"degraded"`,
- else `full`.

The gate-shell row is the one exception: its level comes from the `sh` lookup (section 3), because a run with no
`sh` is refused before it exists and so never writes an event.

### 2. The rows (D28, D29)

One row per operator-facing guarantee of 208 §5, in this order. Each of the 25 C1 functions belongs to exactly one
row (a test checks it). Keep-awake is the existing `keep awake` row, unchanged (D29).

| Row name | C1 names | Level on Windows today | Detail after the level (`"<level>: <reason>"`) |
|---|---|---|---|
| `locks` | `lock`, `unlock` | full | `msvcrt.locking` on byte 0 of each lock file |
| `process trees` | `spawn_options`, `track`, `terminate_tree`, `kill_tree`, `detach_options`, `pid_alive`, `rss_mb` | full | each agent, gate and worker runs in a Job Object that ends as one |
| `safe opens` | `open_nofollow`, `open_dir_nofollow`, `open_nonblock` | full | reparse points, devices and pipes are refused in every path component |
| `folder-relative files` | `create_new_in`, `unlink_in`, `open_in`, `open_dir_in`, `stat_in`, `replace_in` | degraded | no `dir_fd`: a parent folder swapped for a junction between the check and the write is not caught |
| `directory fsync` | `fsync_dir` | degraded | a no-op: NTFS journals metadata, but a crash may lose a name just created |
| `owner-only files` | `owner_only`, `make_owner_only` | full | the owner SID and a DACL that lets in only the owner, SYSTEM and Administrators |
| `cancel identity` | `tree_check`, `process_info` | degraded | `cancel` checks job membership and the start time; the command line is not read |
| `hangup` | `hangup_signals` | degraded | no SIGHUP: closing the console can end a foreground runner |
| `gate shell` | `shell_command` | full, or unavailable | the `sh` path, which runs gate and condition commands; or the refusal (section 3) |

Status by level: `full` → `ok` (no fix shown, as today), `degraded` → `warn`, `unavailable` → `fail`. The fix of a
degraded row says what the operator can do: `hangup` → "start long runs with `--detach`"; the others → "nothing to
do: WSL gives this guarantee in full (playbook §12, Windows)". The exact wording is the plan's, within these meanings.

Before the rows comes the label row (D34 and D40 of `agentflow-issue-342.md`, which replace D8): name `platform`,
status `ok`, detail `native Windows is supported`, and an empty fix.

### 3. The gate shell

On `win32`, the report calls `platform_compat.shell_command("")`:

- It returns `([sh, "-c", ""], False)`: the row is `ok`, and its detail is "full:", the `sh` path, then "runs gate
  and condition commands" (D3: `doctor` names the shell).
- It raises `PlatformUnsupported`: the row is `fail`, the detail is `unavailable: ` plus the exception's text (the
  same text `platform_run.sh_refusal()` gives a refused run), and the fix names what to install: "install Git for
  Windows (https://gitforwindows.org) and keep `git` on PATH; runs are refused until then". `cmd_doctor` then exits 1,
  as it does for any `fail`.

### 4. The new module: `agentflow/platform_report.py` (D30, D32)

A pure rule part and one small reader, after the engine's rule-module convention:

- `ROWS`: the table of section 2 as data (row name, C1 names, degraded reason, degraded fix, full reason).
- `report(guarantees: Mapping[str, str], sh: str | None, refusal: str | None) -> list[Row]`: pure. The label row,
  then the nine rows of section 2. Reads no file, clock, environment or process.
- `rows() -> list[Row]`: `[]` unless `platform_run.ON_WINDOWS` (read at call time, so tests patch the one flag W2
  already has). On Windows: `report(platform_run.guarantees(), sh, refusal)`, with `sh`/`refusal` from section 3.

`Row` is `tuple[str, Literal["ok", "warn", "fail"], str, str]`: `doctor.Check`'s fields in order. The module never
imports `doctor` (that would be an import cycle); `doctor` wraps each row in `Check(*row)` (D32). It imports only
`platform_run`, `platform_compat` and the stdlib.

### 5. The one call in `doctor` (D30)

`run_checks` gets one call, immediately before the `keep awake` row, so all the machine-level platform rows sit
together. Line `:1282` becomes one line of the form
`checks.extend([*(Check(*row) for row in platform_report.rows()), _keepawake_check()])`; `platform_report` joins the
existing one-line `from agentflow import …` at `:25`, and the run_checks docstring names the rows within its existing
lines. `doctor.py`'s line count stays at 1,340 or below. On POSIX `rows()` is `[]`, so every row, its order and the
summary line are unchanged; `init`'s doctor table gets the same rows on Windows through the same call.

### 6. Docs (D31)

Native Windows is documented as supported, with its weaker guarantees named. WSL works too: it is Linux, so every
guarantee is `full` there and the Linux path applies (D34 and D37 of `agentflow-issue-342.md`).

- **Playbook §8** (`:431`): keep-awake names `SetThreadExecutionState` on Windows.
- **Playbook §12**: the `doctor` row (`:698`) adds the Windows rows (`platform`, then each guarantee with its level;
  the `gate shell` `fail` without Git for Windows' `sh`), and its `keep awake` text names `SetThreadExecutionState`.
  A new `### Windows` subsection: native Windows is supported, and WSL works too; native needs Git for Windows, whose
  `sh` runs gate and condition commands, and a run is refused without it; what each degraded guarantee means for the
  operator (the reasons of section 2) and that every native run records them in `platform_degraded`; `--detach` for
  long runs; the entry point is the `uv tool install` console script (no `bin/agentflow`, D9).
- **Playbook §13**: the supported platforms: macOS, Linux, native Windows and Windows under WSL; native Windows
  installs with `uv tool install` only, and four guarantees are weaker there.
- **`SETUP.md`**: Step 1 recognises Windows (`uname -s` prints `MINGW*`, `MSYS*` or `CYGWIN*` in Git Bash; inside
  WSL it prints `Linux` and the Linux path applies unchanged). On native Windows the script asks whether to set up
  natively (first, recommended) or in WSL. The native path installs `uv`, `gh` and Git for Windows
  from their official installers, installs agentflow only as a `uv` tool (the symlink option to `bin/agentflow` is
  not offered), and the verify step expects the `platform` and guarantee rows in `doctor`. The macOS and Linux paths
  don't change.
- **`docs/feature-map.md`**: the `setup` entry (id unchanged) describes the guarantee report in its **See it work**
  line and lists `platform_report.py` under **Code**.
- **`docs/specs/agentflow-issue-163.md:491`**: the parenthesis says the engine runs on macOS, Linux and Windows
  not "macOS and Linux".
- **`docs/specs/agentflow-issue-208.md`**: one pointer line under "Success criteria (W2 and W3)" to this spec, as W2
  did (D18).
- **`ARCHITECTURES.md` §5.1**: a row for `platform_report.py` next to `platform_run.py`.
- **`CHANGELOG.md`**: `Added`: "`doctor` on native Windows reports each platform guarantee as full, degraded or
  unavailable, under a 'Windows support: experimental' row; the docs cover Windows (WSL recommended)". The version is
  bumped in `pyproject.toml` and `pack.ENGINE_VERSION` (3.92 today; the next minor past `main` when the PR is made).

No config key, so no Settings field and no playbook §14 line.

## Contracts

### Contracts this module provides

- **C6: `platform_report`** (imports `platform_run`, `platform_compat` and the stdlib only; imports on every
  platform). Its public names are `Row`, `Guarantee`, `ROWS`, `report` and `rows`; nothing else is read outside it.
  - `Row = tuple[str, Literal["ok", "warn", "fail"], str, str]`: `(name, status, detail, fix)`, `doctor.Check`'s
    field order, so `doctor.Check(*row)` builds the check. `fix` is `""` on every `ok` row (`Check`'s default;
    `render` shows no fix for `ok` anyway).
  - `Guarantee(NamedTuple)`: `name: str`, `c1: tuple[str, ...]`, `degraded: str`, `fix: str`, `full: str`, in that
    order (section 4's fields): the row name, its C1 names, the reason shown when it is weaker, the fix shown then,
    and the reason shown when it is `full`. For `gate shell`, `degraded` is `""` (its weaker text is the refusal),
    `fix` is section 3's install hint and `full` is "runs gate and condition commands".
  - `ROWS: tuple[Guarantee, ...]`: the nine rows of section 2, in its order. The union of their `c1` is
    `set(platform_compat.__all__) - {"PlatformUnsupported"}` with no name in two rows (a test checks it).
  - `report(guarantees: Mapping[str, str], sh: str | None, refusal: str | None) -> list[Row]`: pure. Exactly ten
    rows: the label row `("platform", "ok", "native Windows is supported", "")`, then one
    row per `ROWS` entry in order. Every guarantee row's detail is `f"{level}: {reason}"` with `level` one of
    `full`, `degraded`, `unavailable`.
    - A guarantee row other than `gate shell` takes its level from `guarantees` by section 1: a name whose value is
      neither `"degraded"` nor `"unavailable"`, and a key that is in no row's `c1`, count for nothing. The reason is
      `full` (status `ok`, fix `""`) or `degraded` (status `warn` for `degraded`, `fail` for `unavailable`, fix
      `Guarantee.fix` in both cases).
    - `gate shell` ignores `guarantees` (its `shell_command` key included). `refusal` not None: `("gate shell",
      "fail", f"unavailable: {refusal}", <install hint>)`, whatever `sh` is. Else `sh` not None: `("gate shell",
      "ok", f"full: {sh} runs gate and condition commands", "")`. Both None: `ValueError` (a caller bug; `rows()`
      never passes it).
  - `rows() -> list[Row]`: `[]` when `platform_run.ON_WINDOWS` is False, with no lookup made. Else it calls
    `platform_compat.shell_command("")`; a returned list gives `sh = argv[0]`, and `PlatformUnsupported` gives
    `refusal = str(exc)` (the text `platform_run.sh_refusal()` gives a refused run). Then `report(
    platform_run.guarantees(), sh, refusal)`. `ON_WINDOWS`, `guarantees` and `shell_command` are read as module
    attributes at call time (`platform_run.ON_WINDOWS`, `platform_compat.shell_command`), never bound at import,
    so a test patches each in one place. It catches `PlatformUnsupported` only: so `doctor` always prints its table
    when `sh` is missing, and any other error is a bug that propagates.
- **`doctor` output.** On `win32`, the ten rows of `rows()`, each as `Check(*row)`, sit immediately before `keep
  awake`, in `cmd_doctor`'s table and in `init`'s doctor table alike (both through `run_checks`). Their `fail` rows
  count in `render`'s summary line and in `cmd_doctor`'s exit 1 like any other. On POSIX `rows()` is `[]` and the
  output is byte-for-byte what it is today. `doctor` has no JSON form, so the rendered text is the whole surface.

### Contracts this module needs

- `platform_run.guarantees() -> dict[str, str]` and `platform_run.ON_WINDOWS`, unchanged (237 C4).
- `platform_windows_rules.DEGRADED`, unchanged (237 C5).
- `platform_compat.shell_command(command: str) -> tuple[str | list[str], bool]` and `PlatformUnsupported`,
  unchanged (208 C1, 237 D25). On `win32` it returns `([<sh path>, "-c", command], False)` or raises
  `PlatformUnsupported(platform_windows.NO_SH)`; the report relies only on the list form and the exception.
- `doctor.Check`, `doctor.run_checks`, `doctor.render` and `flow.cmd_doctor`'s exit rule, unchanged.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_platform_report.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate                     # must print "0 warnings"
wc -l agentflow/doctor.py                  # 1340 or fewer
```

## Project structure

```
agentflow/platform_report.py                → the Windows guarantee rows (new, section 4)
agentflow/doctor.py                         → one call before `keep awake`; no net line growth
agentflow/tests/test_platform_report.py     → every platform (new); also in the windows CI subset
agentflow/tests/test_windows_e2e.py         → one win32-only doctor case
.github/workflows/ci.yml                    → test_platform_report.py added to the windows job's list
docs/agentflow-playbook.md (§8, §12, §13), SETUP.md, docs/feature-map.md, docs/specs/agentflow-issue-163.md,
docs/specs/agentflow-issue-208.md, ARCHITECTURES.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py
```

No other engine file changes. No file over 1,000 lines grows.

## Testing strategy

- **`test_platform_report.py`, every platform** (`ubuntu-latest` and the `windows` job):
  - Mapping: every name in `platform_compat.__all__` except `PlatformUnsupported` is in exactly one row of `ROWS`, and
    every name in `DEGRADED` is in exactly one row.
  - **One source:** with `report(platform_run.guarantees(), "C:\\Git\\usr\\bin\\sh.exe", None)`, the union of the C1
    names of the `warn` guarantee rows equals `set(platform_run.guarantees())`, and every other guarantee row but
    `gate shell` is `ok`. With `platform_run.guarantees` monkeypatched to add `"lock": "degraded"`, the `locks` row is
    `warn` (the levels are read, not copied). With `"fsync_dir": "unavailable"`, `directory fsync` is `fail`.
  - The label row is first: `("platform", "ok", "native Windows is supported", "")`. There are ten rows in
    section 2's order, and each detail starts with its level.
  - `gate shell`: `ok` and naming the path when `sh` is given; `fail`, with the refusal text in the detail and
    "Git for Windows" in the fix, when `refusal` is given.
  - `rows()` is `[]` with `platform_run.ON_WINDOWS` False. With it True and `platform_compat.shell_command`
    monkeypatched (returning an argv, then raising `PlatformUnsupported`), `rows()` gives the block with the gate
    shell `ok`, then `fail`.
  - `doctor`: with `ON_WINDOWS` True and the lookup faked, `run_checks` places the ten rows immediately before
    `keep awake`; with the lookup raising, `agentflow doctor` exits 1 and prints the install hint.
- **`test_windows_e2e.py`, `win32` only:** real `rows()`: the label row, nine guarantee rows, the `gate shell` row
  `ok` with a path that exists, and the levels equal to `platform_run.guarantees()` through the row map.
- **Unchanged on POSIX:** the existing `test_doctor.py`, `test_doctor_ghe.py`, `test_switches.py` and
  `test_user_seed.py` pass unmodified; `test_feature_map.py`, `test_portability.py`, `test_invariants.py` and
  `test_packaging.py` pass; the golden `fixtures/explain/*.txt` are byte-identical.

## Boundaries

- **Always:** read the levels only through `platform_run.guarantees()`; keep `doctor.py` at 1,340 lines or fewer;
  stdlib only; run lint and the touched tests; bump the version and add the changelog line; keep the feature map's
  `setup` id.
- **Ask first:** changing `DEGRADED`, the `platform_degraded` payload or any guarantee's level or mechanism (W2's);
  adding a C1 name; adding a config key or a dashboard view of the report; lifting or rewording the "experimental"
  label (D8; D8 is superseded by D34 of `agentflow-issue-342.md`); changing `doctor`'s output on macOS or Linux.
- **Never:** import `doctor` from `platform_report`; copy the degraded list into the report; grow `doctor.py` or any
  other file over 1,000 lines; change `platform_posix.py` or the golden `explain` files; add a third-party import or a
  `noqa`, `type: ignore` or `pragma: no cover`; offer the `bin/agentflow` symlink install on native Windows (D9).

No security-overlay path (`overlays.security.when_paths`) is touched.

## Success criteria

- [ ] On native Windows, `agentflow doctor` prints `platform` / "native Windows is supported" (`ok`) and one row
      per guarantee of section 2, each `full`, `degraded` or `unavailable`, immediately before `keep awake`.
- [ ] With no Git for Windows `sh` found, the `gate shell` row is `fail`, names Git for Windows, and `doctor` exits 1.
- [ ] The levels `doctor` shows equal those in a run's `platform_degraded` event, and a test checks they come from
      `platform_run.guarantees()` (one source).
- [ ] Every C1 function maps to exactly one row, checked by a test.
- [ ] On macOS and Linux, `doctor`'s output is unchanged, and the existing `doctor` tests pass unmodified.
- [ ] `doctor.py` doesn't grow (1,340 lines or fewer), and no file over 1,000 lines grows.
- [ ] Playbook §8, §12 and §13, `SETUP.md`, `docs/feature-map.md` and `docs/specs/agentflow-issue-163.md` describe
      Windows support (native Windows supported, WSL for people who already work in it), and `test_feature_map.py`
      passes.
- [ ] `test_platform_report.py` and the new `test_windows_e2e.py` case run in the `windows` CI job.
- [ ] `ARCHITECTURES.md` §5.1, `CHANGELOG.md` and the version are updated, and spec 208 points here.
- [ ] `uvx ruff@0.17.4 check .` passes and `validate` prints "0 warnings".

## Out of scope (deferred)

- Changing any guarantee's mechanism or level, or the `platform_degraded` payload: W2 (#237).
- An `unavailable` entry in the `platform_degraded` event for the gate shell: a run without `sh` is refused before it
  exists, so there is no run to record it in.
- The full suite on `windows-latest`, and lifting the experimental label (D7, D8; D8 is superseded by D34 of
  `agentflow-issue-342.md`).
- A Credential Manager `keychain` source, a `bin/agentflow.cmd` shim, installers or MSI (D5, D9).
- A new config key, or a dashboard tab or view for the report.
- A `doctor --all` (workspace) change beyond what the shared `run_checks` call gives.

## Decisions

D1–D17 are in `docs/specs/agentflow-issue-208.md#Decisions` and D18–D26 in
`docs/specs/agentflow-issue-237.md#Decisions`; they hold here unchanged, except D8, which D34 of
`agentflow-issue-342.md` supersedes.

| # | Decision |
|---|---|
| D27 | The report reads `platform_windows_rules.DEGRADED` through `platform_run.guarantees()`, so the levels have one source and no C1 name is added (the issue's per-backend `guarantees()` seam is not built). A test checks the doctor levels against the event payload. (idea q1, answer A) |
| D28 | One row per operator-facing guarantee of 208 §5, each with a short reason, from a fixed C1-name-to-row map that a test checks against `DEGRADED` and `platform_compat.__all__`. `rss_mb`, `pid_alive` and `detach_options` go in `process trees`. (idea q2, answer A) |
| D29 | The existing `keep awake` row is §5's keep-awake guarantee, unchanged on every platform; the report adds no second one. (idea q3, answer A) |
| D30 | The Windows block (label row, then the guarantee rows) sits immediately before `keep awake`, from the one call `run_checks` gets; that call replaces the `keep awake` append on the same line, so `doctor.py` doesn't grow. (idea q4, answer A) |
| D31 | The docs recommend WSL on Windows (full guarantees, the Linux path) and document native Windows as experimental, with its own install path (`uv tool install`, Git for Windows) and what each degraded guarantee means. (idea q5, answer A) **Superseded in part** by D34 and D37 of `agentflow-issue-342.md`: native Windows is supported and comes first, and WSL is for people who already work in it. The install path stays. |
| D32 | `platform_report` returns plain `(name, status, detail, fix)` tuples and never imports `doctor`, which wraps them in `Check`: `doctor` imports the report, so the reverse import would be a cycle. The rows are built by a pure `report(...)` with a thin `rows()` reader, after the rule-module convention. Derived from D30 and CLAUDE.md's convention. |
| D33 | Level to status: `full` → `ok`, `degraded` → `warn`, `unavailable` → `fail`. The gate shell's level comes from the `sh` lookup (`unavailable` when it raises `PlatformUnsupported`), because a refused run writes no event. The label row is `warn`. Derived from D1, D3, D8 and D25. **Replaced in part** by D40 of `agentflow-issue-342.md`: the label row is `ok`. The rest stays. |

## Open Questions

None. The five idea questions were answered by a human, each as recommended (D27–D31).

**Resolved (2026-12-20, API review)**

- Checked: this module has no route, message or data model; its one interface is C6. Its needs are checked against
  237's C4 and C5 and against the code at `fce0fb5d` (`platform_run.guarantees`/`ON_WINDOWS`,
  `platform_windows.shell_command` and `NO_SH`, `platform_compat.__all__`, `doctor.Check`/`render`,
  `flow.cmd_doctor`; `--detach` exists on `run` and `resume`). No other spec's "Contracts this module needs" names
  `issue-238`, so no consumer expectation constrains C6. No error-body, list, cursor, permission or idempotency
  convention applies (no route, nothing persisted). No question needed asking.
- Made exact, with no new decision: `ROWS` and its `Guarantee` shape are public (the mapping test reads them);
  every row's detail is `"<level>: <reason>"` and an `ok` row's fix is `""`; an `unavailable` row other than `gate
  shell` reuses its degraded reason and fix with status `fail`; unknown values and keys in `guarantees` count for
  nothing, and `gate shell` ignores `guarantees`; `report` raises `ValueError` when `sh` and `refusal` are both None;
  `rows()` makes no lookup off Windows, reads its three seams at call time and catches `PlatformUnsupported` only;
  the rows also reach `init`'s doctor table and count in `render`'s summary.
- Corrected: `platform_compat.shell_command` returns `tuple[str | list[str], bool]` (C1's type), not
  `tuple[list[str], bool]`; the report uses only the `win32` list form. No decision record changes.

## Next step

A human approves this spec (`Status: proposed` → `approved`). Then `writing-plans`. No security-overlay path is
touched, so the plan needs no `security-and-hardening` pass.
