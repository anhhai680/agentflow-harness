# Spec: Azure Boards sync on by default, a dashboard that reloads a changed config, and Boards fields in Settings — V1

Status: proposed

**Depends on:** none

Module `issue-190`, from GitHub issue #190 ("Dashboard: default Azure Boards to the current iteration, reload a changed
config.yaml, say when the sync is off, and add Azure Boards fields to Settings"). The issue is the design. This spec
records it as the module's contract, adds what the code shows, and records the four answers from the run's idea step
(`questions.md`, all answered as recommended: D1–D4). In short:

- `azure_boards.sync_tag` defaults to `"*"` and `azure_boards.iteration` to `"@CurrentIteration"`, so a Boards
  repository shows its current sprint's work items with no pack change.
- A dashboard, single-repository or workspace, loads a repository's config again when the pack file or the user file
  changed on disk. It checks on every API request that uses the repository and before every background round, and it
  keeps the old config (logged once) when the new one does not load.
- The Board says when the Boards sync is off, and says when a sync that is on found no work items. `doctor`'s
  `ado boards` row says when the sync is off.
- Settings gets an Azure Boards section with 11 fields. `azure_boards.project` and `azure_boards.in_progress_tag`
  stay protected.

## Objective

On an Azure Boards repository the Backlog stays empty, with no hint, even when `doctor` passes. The issue reports a
real case: `doctor` passed and the Board showed 0 cards. With `sync_tag: "*"` and `iteration: "@CurrentIteration"`,
`tracker_azure.read_cards` returned 20 work items. There are three causes:

1. **The sync is off by default.** `azure_boards.sync_tag` is `""` (`defaults/config.yaml:174`,
   `AzureBoardsPolicy.sync_tag` at `config.py:510`). `backlog._sync_boards` (`backlog.py:671`) then clears the cache and
   returns `""`. The Board's `issues_note` is shown only while `backlog.sync_on(cfg)` is true (`backlog.py:1402`), so
   nothing on the page says why it is empty. `doctor`'s `ado boards` row checks the sync query only when `sync_tag` is
   set (`doctor.py:709`, `:752`), and its detail says nothing when it is not.
2. **A running dashboard never reads a hand-edited `config.yaml` again.** `DashboardServer.rescan` returns at once on
   a single-repository server (`dashboard.py:619`). On a workspace server, `repo_context.reconcile` keeps a live
   context by identity (`repo_context.py:269`), so its `cfg` is never loaded again. Only a Settings save
   (`dashboard.py:1443`) and a Your settings save (`user_saved`, `dashboard.py:652`) load it again. The 60 s refresh
   loop (`_refresh`, `dashboard.py:814`) keeps syncing with the stale `cfg`.
3. **Settings can't change any `azure_boards.*` key.** All 13 keys are in `_PROTECTED_KEYS` (`config_edit.py:79-83`).
   The form has no field for them, and the YAML tab refuses a change to a protected key as well
   (`test_config_edit.py:376` `test_azure_boards_keys_are_protected`). So the only way to change one is to edit the file
   by hand, and that needs a restart (cause 2). The GitHub equivalent, `issues.sync_label`, is a form field
   (`config_edit.py:234`). Form fields for the Boards keys were deferred by issue-161 (its D15 and "Out of scope").

**Who benefits:** a developer on an Azure Boards repository. The Board shows the current sprint without any setup. To
get something else, they change a value in Settings, or in the file, then refresh the dashboard, and the new value is
in effect with no restart. A GitHub repository sees no change.

## Assumptions

1. "Refresh the dashboard" means any API request the page makes for the repository: a page load, the page's own
   polling, or a tab switch. No new button and no file watcher.
2. The digest that tells a changed file is the SHA-256 of the file's bytes: the pack's `config.yaml`
   (`Path(ctx.cfg.path)`, which is the `--config` file on a single-repository server started with one) and the user
   file (`layers.user_config_path()`, `""` when it does not exist). Engine defaults and the starter are not watched
   (issue "Out of scope").
3. The "sync is off" note and the empty-sync note are Board text, carried in the Backlog payload's existing
   `issues_note` field. The Board already renders that field, so no new JS is needed beyond what the plan finds.
4. An existing Boards pack that sets `sync_tag` or `iteration` keeps its value (layers merge: the pack wins over the
   engine). Only a pack that never set them changes behaviour.
5. With Azure DevOps off (`azure_devops.enabled: false`), a Boards repository is parked (proposal D24). It shows no
   Boards note and no Boards section, and nothing in this module makes a call for it.

## Design

### 1. New defaults

- `agentflow/defaults/config.yaml`: `sync_tag: "*"` and `iteration: "@CurrentIteration"`, with their line comments
  updated (`"*"`, the default: every item of these types; `""` turns the sync off; `""` for iteration: every iteration).
- `agentflow/config.py` `AzureBoardsPolicy`: `iteration: str = "@CurrentIteration"` (use
  `boards_sync.CURRENT_ITERATION` only if `config.py` can import it without a cycle; otherwise the literal) and
  `sync_tag: str = "*"`. `team` stays `""` (the project's default team).
- `config show --effective azure_boards` shows both with the layer `engine`.

A GitHub repository is unaffected: `backlog._boards(cfg)` is false, so `sync_on` reads `issues.sync_label`, and
`validate` reads the `azure_boards` block only when `hosts.tracker == "azure_boards"` (`config_validate_hosts.py:482`).
The `explain` golden files don't show `azure_boards`, and the fixture packs are GitHub packs, so the files stay
byte-identical.

### 2. `validate` with the sync on by default (D2)

`boards_sync_lanes` (`config_validate_hosts.py:600`) warns "`dashboard.backlog.module_lane` is not set" (`:619`) whenever
`sync_tag` is set. With the new default, that would fire for every Boards pack without a `module_lane` and break the
"0 warnings" bar. The warning is skipped when `layers.origin_of(cfg.layer_origins, "azure_boards.sync_tag") == "engine"`.
A pack that sets `sync_tag` itself, `"*"` included, keeps the warning as today. The GitHub `issues.sync_label` warning
(`config_validate_lanes.py:630`) is unchanged.

The other two checks in `boards_sync_lanes` follow D9:

- The `issues.sync_lane` error (`:605`) stays as it is. The engine default `feature` is not a lane of a Boards pack
  whose `lanes` lack it, and synced cards would start in a lane that does not exist, so the new default may add this
  error to such a pack. That is meant, and the `CHANGELOG.md` `Changed` line names it.
- The per-entry warning for a `type_lanes` / `tag_lanes` lane that is not a lane of the pack (`:613`) is skipped for an
  entry when `layers.origin_of(cfg.layer_origins, "azure_boards.sync_tag") == "engine"` and
  `layers.origin_of(cfg.layer_origins, f"azure_boards.{key}.{name}") == "engine"`. The engine defaults map `Bug` and
  `agentflow:review-finding` to `bug`. A pack that sets `sync_tag`, or sets that map entry itself, keeps the warning.
  The skipped entry still doesn't add its lane to `targets`, as today.

### 3. The dashboard loads a changed config again

A context remembers the stamp its `cfg` was loaded from. Every place that uses a context checks the stamp first:

- **Stamp.** `repo_context.config_stamp(config: Path) -> tuple[str, str]`: `(pack, user)`, the SHA-256 hex digests of
  the bytes of `config` (the pack file the context's `cfg` was loaded from, `Path(ctx.cfg.path)`) and of
  `layers.user_config_path()`. Each file is read as `layers.read_config_text` opens it (the same path, so a symlink is
  followed exactly when the loader follows it), at most `layers.MAX_CONFIG_BYTES + 1` bytes, and those bytes are
  hashed. A file that does not exist or raises `OSError` gives `""`. It reads nothing else, parses nothing, and never
  raises.
- **State on the context.** `RepoContext` gains `stamp: tuple[str, str] | None = None` (the stamp of the files `cfg`
  was loaded from; `None` is "not known") and `failed_stamp: tuple[str, str] | None = None` (the last stamp whose load
  failed). The stamp is always computed **before** the `load_config` call it belongs to, so a write that lands during a
  load leaves a stamp that differs from the files and is loaded again on the next check, never missed.
  `load_context`, the Settings save (`dashboard.py:1441-1452`), `user_saved` (`dashboard.py:652`) and `fresh` set
  `stamp` this way when they load `cfg`. `single_context(repo, cfg, config)` keeps its signature and leaves
  `stamp=None`, because its `cfg` was loaded by its caller: the first `fresh` on it loads the config once.
- **The check.** `DashboardServer.fresh(ctx: RepoContext) -> None`. It does nothing unless `ctx.state == "live"` and
  `ctx.cfg is not None`. It computes `config_stamp(Path(ctx.cfg.path))`. When the stamp equals `ctx.stamp`, it returns
  and the `cfg` object is kept. When the stamp equals `ctx.failed_stamp`, it also returns (the failure was already
  logged). Otherwise it takes `_scan_lock`, compares the stamp with `ctx.stamp` and `ctx.failed_stamp` again (another
  thread may have loaded it meanwhile), and only then loads:
  - The load is `load_config(Path(ctx.cfg.path))`. For a workspace context (`ctx.runs is not None`) it first applies
    `load_context`'s rule: when `ctx.repo / pack.PACK_DIR` is a symlink, the load fails with `load_context`'s reason
    and the pack it leads to is not read.
  - On success it stores the new `cfg` and `stamp` on `ctx`, and on the current snapshot's context for the same id
    when that is another live object, as the Settings save does (`dashboard.py:1447-1452`). It clears `failed_stamp`.
  - On any exception it keeps `cfg` and `stamp`, sets `failed_stamp`, and writes one stderr line,
    `dashboard: <name>: could not reload its config: <reason>` (both through `doctor.printable`), in the form
    `user_saved` uses (`dashboard.py:654`). The next failure is logged only after the files change again.
  It never raises. It never changes `ctx.state`, `ctx.error` or `ctx.runs`: a pack that no longer loads keeps serving
  its last good config, and `fresh` never moves a context to `error`.
- **Callers.**
  - The request handler, after a request passes the refusal check and before `route(...)` (`dashboard.py:1093`): for
    a repository route (`/api/repos/<id>/...` or the default context) it calls `fresh(ctx)`; for a workspace route
    (`dashboard.py:1084`) it calls `fresh` on every usable context of the snapshot. `/api/info` is included. The
    user-file routes (`USER_ROUTES`, handled before this point at `dashboard.py:1067`) are not: `user_saved` already
    handles their saves. A refused request (404, 409, …) loads nothing.
  - `refresh_once(server, ctx)` and `refresh_round(server)` (`dashboard.py:836`, `:847`) call `server.fresh(ctx)`
    right before each `_refresh(snap, ctx)`, so a background round never syncs with a stale `cfg`.
    `_refresh(snap, ctx)` keeps its signature.
- **No new route, field or status code.** The check changes no response shape. A request that triggered a reload is
  answered from the new `cfg`; one that triggered a failed load is answered from the kept `cfg`, with the same status
  it would have had before.
- **Single-repository servers too.** `rescan` keeps returning at once on a single-repository server. The new check is
  separate from it and runs for both kinds.
- **What is not reloaded:** engine defaults, the starter, a pack's prompts or skills (they are read per run already),
  and the snapshot's `user` settings, which `rescan` and `user_saved` own.

A Settings save already loads the context again, so a value saved from the form is in effect at once. The stamp set
on that save keeps the next request from loading it a second time.

### 4. The Board says when the sync is off, or found nothing (D4)

- **Sync off.** In the Backlog payload (`backlog.py:1402`), when `_boards(cfg)`, Azure DevOps is on
  (`not integrations_run.azure_off(cfg)`), and `cfg.azure_boards.sync_tag == ""`, `issues_note` is the constant
  `backlog.BOARDS_SYNC_OFF`:
  `Azure Boards sync is off: set azure_boards.sync_tag in Settings ("*" for every work item).`
  A GitHub repository never gets it. Neither does a Boards repository with Azure DevOps off (D24). The field keeps
  its type (`str`, `""` for no note); the rule is evaluated from `cfg` on every payload, so it is not stored in
  `backlog_state.json`. The Backlog refresh action's reply (`backlog.py:2240`, `"issues_note"`, what `sync_issues`
  returns) is unchanged: it stays `""` while the sync is off, and the Board shows the payload's note.
- **Empty sync.** In `_sync_boards` (`backlog.py:683`), when `tracker_azure.sync` returns `entries == []`, the note
  stored and returned is `"; ".join(part for part in (boards_sync.empty_note(cfg.azure_boards), note) if part)`, where
  `note` is the one `sync` returned. A sync that raises keeps today's `Azure Boards not updated: …` note and gets no
  empty note. The wording follows the settings, with no extra call to Azure (`read_cards` is unchanged, issue
  "Out of scope"):

  | `iteration` | Note |
  |---|---|
  | `@CurrentIteration`, `team` set | `no work items in the current iteration of team '<team>'` |
  | `@CurrentIteration`, `team` `""` | `no work items in the current iteration of the project's default team` |
  | a path | `no work items in iteration '<path>'` |
  | `""` | `no work items in any iteration` |

  When `sync_tag` is a tag rather than `boards_sync.ALL_ITEMS` (`"*"`), "work items" becomes
  `work items tagged '<tag>'`. The `iteration` row is chosen by `iteration == boards_sync.CURRENT_ITERATION`, then
  `iteration == ""`, else "a path". The values are pack values that `validate` and `boards_sync.wiql` already
  grammar-check. Each is formatted with `{!r}`, as `leaves_text` does (`backlog.py:648`), so the quoting is Python's
  `repr`. `empty_note` returns the note only; the caller decides that the sync is on and found nothing.
- The Board renders `issues_note` as it does today. The plan checks `board.js` shows it with no synced cards, and
  adds that if it doesn't. Text is set as text, never `innerHTML`.

### 5. `doctor`'s `ado boards` row

In `_ado_boards_row` (`doctor.py:698`), when `policy.sync_tag == ""` the row's status is unchanged (`ok` when the
other checks pass) and its detail ends with `; the Backlog sync is off (azure_boards.sync_tag is "")`. The row is
written only for an Azure Boards tracker with Azure DevOps on, as today, so a GitHub repository never shows it. With
the new default, the row's existing `$top 1` sync query (`doctor.py:752-763`) now runs for every Boards pack that does
not set `sync_tag`. It reads only.

### 6. The Azure Boards section in Settings (D3)

`azure_boards.sync_tag`, `iteration`, `area_path`, `team`, `types`, `type_lanes`, `tag_lanes`, `state_on_start`,
`complete_on_merge`, `epic_types` and `finding_type` leave `_PROTECTED_KEYS`. `azure_boards.project` and
`azure_boards.in_progress_tag` stay in it. A new section, after "Issues":

| Key | Label (draft) | Kind |
|---|---|---|
| `sync_tag` | Sync work items with this tag to Backlog (* = every item of the types below, empty = off) | `text`, `allow_empty` |
| `iteration` | Iteration (@CurrentIteration = the team's current sprint, empty = every iteration) | `text`, `allow_empty` |
| `team` | Team (empty = the project's default team) | `text`, `allow_empty` |
| `area_path` | Area path (empty = the whole project) | `text`, `allow_empty` |
| `types` | Work item types the Backlog shows | `list` |
| `type_lanes` | Lane by work item type | `map`, `value_kind: text` |
| `tag_lanes` | Lane by work item tag (beats the type's) | `map`, `value_kind: text` |
| `epic_types` | Epic types (these get a mention, never a close) | `list` |
| `state_on_start` | State a work item moves to when a run starts (empty = leave it) | `text`, `allow_empty` |
| `complete_on_merge` | A merged PR completes the work item | `bool` |
| `finding_type` | Work item type a residual review finding is filed as | `text` |

Section note: "Which Azure Boards work items the Backlog shows, and what a run does to its work item."

- **When it shows (D3):** only when Azure DevOps is on and this repository's tracker resolves to `azure_boards`
  (the loaded `Config`'s `switches.azure_devops` and `hosts.tracker`). Otherwise the section is absent, and a form
  change to one of these keys is refused like any key that is not a field (`Refused`, with today's message
  `… is not a setting this page can change; use the YAML tab`, and today's status for `Refused`).
- **The interface (additive, keyword-only, default off):**
  - `config_edit.boards_section_on(cfg: Config) -> bool`: pure, `cfg.switches.azure_devops and
    cfg.hosts.tracker == "azure_boards"`.
  - `config_edit.form_fields(path: Path, *, boards: bool = False) -> dict` and
    `config_edit.propose(path, base_sha256, *, changes=None, text=None, repo=None, boards: bool = False) -> Proposal`.
    `boards` reaches `_catalog(raw, *, boards: bool = False)` through `_field_index(lay, *, boards: bool = False)` and
    `_apply_form`, so the section, the field index and the form's allowed keys agree. With `boards=False` (every
    existing caller, the CLI and the tests) the result is byte-for-byte today's, minus the 11 keys in `protected` and
    `protected_sources`.
  - The dashboard's two callers (`dashboard.py:1170` for the form, `:1425` for a preview or save) pass
    `boards=config_edit.boards_section_on(ctx.cfg)`, from the context's loaded `Config` at the time of the request
    (after `fresh`), never from the text being saved.
- **`@CurrentIteration` is a value, not a reference, in the form.** The form treats a string starting with `@` as a
  reference to another key: it marks the field read-only (`config_edit.py:542`) and refuses a change to it (`:842`).
  Both checks skip a value that `config._LITERAL_AT` lists for that key (today only `azure_boards.iteration` →
  `@CurrentIteration`), as the loader does (`config.py:995`). So the Iteration field shows the new default, is
  editable, and can be set to `@CurrentIteration`, a path or `""`. Any other `@…` value keeps today's behaviour.
- **Validation:** a save runs the same `load_config` + `validate` as every save (`config_edit.py` docstring). The
  values are grammar-checked by `boards_sync_keys` and quoted in `boards_sync.wiql`. `finding_type` and
  `state_on_start` are checked by the existing `boards_finding_type` and `boards_keys`.
- **YAML tab:** these 11 keys are no longer protected, so the YAML tab can change them too, as it can any other
  unprotected key.
- Each key's line in playbook §14 drops "Protected: edit it in YAML." and keeps its meaning.

### 7. Docs, changelog, version

- `docs/feature-map.md`: the `settings` entry names the Azure Boards section. The `issue-cards` entry (or `board`,
  whichever describes synced work items) says a Boards repository syncs the current iteration by default, and names the
  "sync is off" and empty-iteration notes. The `workspace` or `settings` entry says a hand edit takes effect on the
  next refresh. Feature ids don't change.
- `docs/agentflow-playbook.md`: §8 (`:302`, the Boards sync paragraph: on by default, the two notes); §13 (`:776`,
  the `ado boards` row "when `azure_boards.sync_tag` is set"); §14 (`:886-898`: the new defaults, and "Protected"
  only on `project` and `in_progress_tag`); `:2239` (which keys stay protected); §12 troubleshooting (an empty Board
  on Azure Boards: check the note, `sync_tag`, `iteration`, `team`); and wherever the playbook says a dashboard needs a
  restart after a hand edit.
- `ARCHITECTURES.md`: the dashboard and workspace text (§5 module rows for `dashboard.py` and `repo_context.py`)
  says a context's config is loaded again when its stamp changes.
- `CHANGELOG.md` under `## [Unreleased]`: `Changed`: the Boards sync defaults (a behaviour change for existing Boards
  packs that never set them; the line names the new `validate` error a pack whose `lanes` lack `feature` can get, D9), and a dashboard that loads a changed config again. `Added`: the Azure Boards Settings
  section and the two Board notes.
- Version: the next minor in `pyproject.toml` and `pack.ENGINE_VERSION`, with the changelog section renamed, per
  CLAUDE.md. A default change doesn't break pack loading, so it isn't a major bump.
- No engine prompt text changes, so `pack_fix.py` gets no `Retired` entry.

## Contracts

### Contracts this module provides

- **C1 — defaults.** `AzureBoardsPolicy().sync_tag == "*"` and `AzureBoardsPolicy().iteration == "@CurrentIteration"`;
  the engine layer of `defaults/config.yaml` holds the same values. Every other `azure_boards` default is unchanged.
- **C2 — `repo_context.config_stamp(config: Path) -> tuple[str, str]`**: `(pack, user)`, the SHA-256 hex digests of
  the bytes of `config` and of `layers.user_config_path()`, each read as `layers.read_config_text` opens it and capped
  at `layers.MAX_CONFIG_BYTES + 1` bytes; `""` for a file that is missing or raises `OSError`. Pure over those two
  files, parses nothing, never raises.
- **C3 — `RepoContext.stamp` and `RepoContext.failed_stamp`** (both `tuple[str, str] | None`, default `None`;
  `None` = not known). Every code path that sets `ctx.cfg` from `load_config` computes the stamp before that call and
  stores it with the result. `single_context` keeps its signature and sets no stamp. Both fields are new and
  defaulted, so every existing `RepoContext(...)` and `replace(...)` call is unchanged.
- **C4 — `DashboardServer.fresh(ctx: RepoContext) -> None`**: as in Design §3. It acts only on a live context with a
  `cfg`; keeps the `cfg` object when the stamp is unchanged; loads at most once per new stamp (the stamp is compared
  again under `_scan_lock`); for a workspace context refuses a symlinked `.agentflow` as `load_context` does; logs a
  failed load once per stamp as `dashboard: <name>: could not reload its config: <reason>`; never changes `state`,
  `error` or `runs`; never raises. It runs before `route(...)` for every request past the refusal check other than
  `USER_ROUTES` (on every usable context for a workspace route), and in `refresh_once` / `refresh_round` before each
  `_refresh(snap, ctx)`. No route, response field or status code changes.
- **C5 — `backlog.BOARDS_SYNC_OFF: str`** = `Azure Boards sync is off: set azure_boards.sync_tag in Settings ("*" for
  every work item).` The Backlog payload's `issues_note` (`str`) is `BOARDS_SYNC_OFF` exactly when
  `_boards(cfg) and not integrations_run.azure_off(cfg) and cfg.azure_boards.sync_tag == ""`; otherwise it is computed
  as today. It is never stored in `backlog_state.json`. The refresh action's reply `issues_note` is unchanged.
- **C6 — `boards_sync.empty_note(policy: AzureBoardsPolicy) -> str`**: pure, never empty, the wording table in
  Design §4 (rows chosen by `CURRENT_ITERATION`, `""`, else a path; tag wording when `sync_tag != ALL_ITEMS`; values
  formatted with `{!r}`). `_sync_boards` stores and returns
  `"; ".join(p for p in (empty_note(cfg.azure_boards), note) if p)` when `sync` returns no entries.
- **C7 — Settings.** `config_edit.PROTECTED` and `_PROTECTED_KEYS` hold `azure_boards.project` and
  `azure_boards.in_progress_tag` and no other `azure_boards.*` key. `config_edit.boards_section_on(cfg: Config) ->
  bool` is `cfg.switches.azure_devops and cfg.hosts.tracker == "azure_boards"`. `form_fields(path, *, boards=False)`
  and `propose(..., *, boards=False)` include the Azure Boards section and accept its 11 keys exactly when
  `boards=True`; the dashboard passes `boards_section_on(ctx.cfg)`. The form's `@`-reference checks
  (`config_edit.py:542`, `:842`) skip a value `config._LITERAL_AT` lists for its key, so `azure_boards.iteration`
  `@CurrentIteration` is shown and changed as plain text.
- **C8 — `validate`** no longer emits the `azure_boards.sync_tag` "`module_lane` is not set" warning when
  `layers.origin_of(cfg.layer_origins, "azure_boards.sync_tag") == "engine"`, and no longer emits a `type_lanes` /
  `tag_lanes` "is not a lane of this pack" warning for an entry whose layer is `engine` while `sync_tag`'s is too (D9).
  The `issues.sync_lane` error stays. Every other issue is unchanged.
- **C9 — `doctor`'s `ado boards` row**: when `policy.sync_tag == ""`, its status is what it would be otherwise and its
  detail ends with `; the Backlog sync is off (azure_boards.sync_tag is "")`. The row is written in the same cases
  as today.

### Contracts this module needs

- `config.load_config`, `Config.layer_origins`, `Config.switches.azure_devops`, `Config.hosts.tracker`,
  `config._LITERAL_AT`, `layers.origin_of`, `layers.user_config_path`, `layers.read_config_text`,
  `layers.MAX_CONFIG_BYTES`, `boards_sync.ALL_ITEMS`, `boards_sync.CURRENT_ITERATION`, `pack.PACK_DIR`,
  `integrations_run.azure_off`, `doctor.printable`: unchanged.
- `tracker_azure.sync` and `read_cards`: unchanged (issue "Out of scope").
- `config_edit`'s form machinery (`_SECTIONS`, `_catalog`, `_field_index`, `_GROUPS`, the `map`, `list`, `text` and
  `bool` kinds).

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py agentflow/tests/test_repo_context.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate                                   # must print "0 warnings"
bin/agentflow config show --effective azure_boards       # sync_tag "*" and iteration "@CurrentIteration", layer engine
```

The plan names the exact test files for the Boards sync, `doctor` and validate cases. The ones above are the files
this spec knows exist or expects.

## Project structure

```
agentflow/defaults/config.yaml      → the two new defaults and their comments
agentflow/config.py                 → AzureBoardsPolicy defaults
agentflow/config_validate_hosts.py  → the module_lane warning's and the lane-map warnings' engine-layer skips (D2, D9)
agentflow/repo_context.py           → config_stamp, RepoContext.stamp / failed_stamp, stamps set on load
agentflow/dashboard.py              → DashboardServer.fresh and its callers; stamps on the two save paths
agentflow/backlog.py                → BOARDS_SYNC_OFF, the issues_note rule, the empty-sync note in _sync_boards
agentflow/boards_sync.py            → empty_note (pure)
agentflow/doctor.py                 → the sync-off detail on ado boards
agentflow/config_edit.py            → _PROTECTED_KEYS, the Azure Boards section and when it shows
agentflow/dashboard_ui/board.js     → only if issues_note isn't shown with no synced cards
docs/…, CHANGELOG.md, pyproject.toml, agentflow/pack.py → Design §7
```

`dashboard.py` is already over 1,000 lines. New logic goes in `repo_context.py` (or a small new module beside it)
where it can, and `dashboard.py` gets only the calls. Every file this module touches must not grow past the limit
that `.claude/hooks/check-loc.py` enforces.

## Testing strategy

Unit tests use the fixture packs and the fake `gh`/Azure servers the suite already has. No real network.

- **Defaults.** `AzureBoardsPolicy()` values. With a Boards tracker and no `azure_boards` keys in the pack,
  `config show --effective` rows give both keys the layer `engine`. A pack that sets `sync_tag: ""` and
  `iteration: ""` keeps them, and `sync_on` is false.
- **validate.** A Boards pack with no `module_lane`: no warning when `sync_tag` is the engine's, and the warning
  when the pack sets `sync_tag: "*"`. A Boards pack whose `lanes` lack `bug` and set neither lane map: no
  `type_lanes` / `tag_lanes` warning; the same pack with `sync_tag: "*"` or its own `type_lanes` entry to a missing
  lane: the warning. A pack whose `lanes` lack `feature`: the `issues.sync_lane` error. The fixture packs still
  validate with 0 warnings.
- **Reload (`test_dashboard.py` / `test_repo_context.py`).** Single-repository and workspace servers:
  1. An unchanged file keeps the same `cfg` object across requests and rounds.
  2. A hand edit to `config.yaml`, then an API request, gives the new `cfg`, and so does a background round.
  3. A user-file edit does the same.
  4. An edit that doesn't load keeps the old `cfg` and writes exactly one stderr line over several requests and
     rounds; a second, different broken edit logs again; a fixed edit loads.
  5. A Settings save sets the stamp, so the next request doesn't load again.
- **Board notes.** On a Boards tracker with Azure DevOps on: `sync_tag: ""` gives `BOARDS_SYNC_OFF` in `issues_note`.
  The same with Azure DevOps off, and any GitHub repository, give no such note. A sync with 0 entries stores the
  `empty_note` text, and `empty_note` has one case per row of the table plus a tagged `sync_tag`.
- **doctor.** `ado boards` with `sync_tag: ""` is `ok` with the sync-off detail. With the default, the sync query runs
  against the fake server.
- **Settings (`test_config_edit.py`).** `test_azure_boards_keys_are_protected` is parametrized over exactly
  `project` and `in_progress_tag`. `test_finding_type_is_protected` is replaced by a field case. There is one form
  case per new field: it saves, writes the pack, and a bad value is refused by `validate`. The section is absent for
  a GitHub tracker and with Azure DevOps off, and a change to one of its keys is then `Refused`.
  `test_invariants.py`'s field-or-protected and §14 checks pass.
- **Unchanged.** The `explain` golden files are byte-identical. Existing tests that build a Boards config and assume the
  sync is off set `sync_tag: ""` explicitly, so each such test keeps its meaning.
- **JS.** If `board.js` changes, `test_dashboard_js.py` covers the note shown with an empty synced list.

## Boundaries

- **Always:** keep GitHub repositories byte-for-byte unaffected; keep a pack's own `sync_tag`/`iteration`; load a
  config only through `load_config` and only under `_scan_lock`; set Board text as text; run `uvx ruff@0.17.4 check .`
  and the touched test files; bump the version with a changelog entry; update the feature map and §14.
- **Ask first:** changing how `read_cards` queries Azure or adding any Azure call (for example to resolve the default
  team's name, D4); un-protecting `azure_boards.project` or `in_progress_tag`; showing the Boards section when the
  tracker isn't Azure Boards; reloading engine defaults or starters; adding a file watcher or a new thread; changing
  a `validate` rule beyond C8 (D2, D9).
- **Never:** change `agentflow/tests/fixtures/explain/*.txt` or `.claude/**`; edit `.agentflow/**` in a run; add a
  third-party import; add a `noqa`, `type: ignore` or `pragma: no cover`; read a host token or make a call for a host
  that is off (D24); edit completed plans or specs.

Moving `state_on_start` and `complete_on_merge` onto the form lets a dashboard token change what runs write to the
external tracker. The issue settles that. The save keeps the same token, CSRF, base-SHA and `validate` path as every
other field. None of the touched files is on the security overlay's `when_paths`.

## Success criteria

- [ ] A Boards repository whose pack sets neither `azure_boards.sync_tag` nor `iteration` syncs the current
      iteration's work items, and `config show --effective` shows both defaults with the layer `engine`.
- [ ] `sync_tag: ""`, in the pack or saved from Settings, turns the sync off. `iteration: ""` syncs every iteration.
- [ ] A value saved from Settings, or a hand edit to `.agentflow/config.yaml` or the user file followed by a refresh,
      is used by the next sync with no restart, on a workspace and on a single-repository server.
- [ ] An edit that no longer loads leaves the old config in place and logs once per change, not every round.
- [ ] On a Boards repository with Azure DevOps on and `sync_tag: ""`, the Board shows the "sync is off" note and
      `doctor`'s `ado boards` row says so. A GitHub repository shows neither.
- [ ] A sync that is on and finds no work items shows the empty note (Design §4), not a silent empty Board.
- [ ] Settings has an Azure Boards section with the 11 fields, only on a Boards repository with Azure DevOps on.
      Saving `sync_tag` and `iteration` from it validates, writes the pack, and the next refresh syncs with it.
- [ ] `azure_boards.project` and `azure_boards.in_progress_tag` stay protected, `test_azure_boards_keys_are_protected`
      covers exactly those two, and `test_config_edit.py` has a case for each new field.
- [ ] A Boards pack with its own `sync_tag` and `iteration` behaves as before, and `bin/agentflow validate` prints
      "0 warnings" here and for the shipped fixture packs.
- [ ] The `explain` golden files are unchanged.
- [ ] `docs/feature-map.md`, the playbook (§8, §12, §13, §14), `ARCHITECTURES.md` and `CHANGELOG.md` are updated,
      the version is bumped, and `test_feature_map.py`, `test_invariants.py`, `test_portability.py` and
      `test_packaging.py` pass.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## Out of scope (deferred)

- Reloading the engine defaults or a starter while the dashboard runs. Only the pack file and the user file are
  checked (issue).
- Any change to how `read_cards` queries Azure, including a call to name the default team or its sprint (issue, D4).
- A per-user default for the sync keys. They stay pack keys (issue).
- Settings fields for `azure_boards.project` and `in_progress_tag`.
- A file watcher, or a push to the page when a file changes. A refresh is the trigger.
- Reloading a context that is in `error` or `not_set_up` on a request. `rescan` still owns those on a workspace
  server.

## Decisions

| # | Decision |
|---|---|
| D1 | `azure_boards.sync_tag` defaults to `"*"`: every work item of `azure_boards.types` in the current iteration. (idea q1, answer A) |
| D2 | The `module_lane` warning is skipped when `sync_tag` comes from the engine layer; a pack that sets `sync_tag` keeps it. (idea q2, answer A) |
| D3 | The Azure Boards Settings section shows only when Azure DevOps is on and the repository's tracker resolves to `azure_boards`. (idea q3, answer A; proposal D24) |
| D4 | The empty-sync note makes no extra call: it names the team when set, else "the project's default team", shows whenever a sync that is on returns 0 entries, and is worded by the iteration setting. (idea q4, answer A) |
| D5 | A changed config is detected by the SHA-256 of the pack file and the user file, checked before every repository-scoped API route and every background refresh; a failed load is remembered by its stamp so it logs once. Derived from the issue's Proposal 2 ("re-reads … when their digest changed", "logs the reason, as `user_saved` does"). |
| D6 | `doctor`'s sync-off line is detail on the existing `ado boards` row, with its status unchanged. (issue Proposal 3: "a detail line, not a failure") |
| D7 | The "sync is off" note shows only with Azure DevOps on, because a host that is off has no UI (proposal D24). |
| D8 | `type_lanes` and `tag_lanes` are `map` fields with text values, like `issues.lane_labels`. `validate` names a lane that does not exist. |
| D9 | With `sync_tag` defaulting to `"*"`, `validate` skips the per-entry `type_lanes` / `tag_lanes` "not a lane" warning when both `sync_tag` and that entry come from the engine layer; the `issues.sync_lane` error stays, and the CHANGELOG names it. (OQ1, answer A) |

## Open Questions

None.

**Resolved (2026-12-13, grilling, as recommended)**

- **OQ1 — The other lane checks once the sync is on by default.** Option A (D9, Design §2, C8): the `type_lanes` / `tag_lanes` warning is skipped for an entry when both `sync_tag` and that entry come from the engine layer; the `issues.sync_lane` error stays, and the `CHANGELOG.md` `Changed` line names the new error a pack whose `lanes` lack `feature` can get.

**Resolved (2026-12-13, API review)**

- The API review checked every contract against the code it names (`config_edit.form_fields`/`propose`/`_catalog`/
  `_field_index`/`_apply_changes`, `config._LITERAL_AT`, `layers.read_config_text`, the dashboard's request dispatch
  and `refresh_once`/`refresh_round`, `backlog._sync_boards` and the payload's `issues_note`, `RepoContext`). No module
  depends on `issue-190`, and no route, response field or status code is added. It made the contracts exact without
  a new decision, each change following a rule the code or the docs already state: the stamp is computed before its
  load, and `single_context` leaves it `None` (C2, C3); `fresh` compares the stamp again under `_scan_lock`, keeps
  `load_context`'s symlinked-`.agentflow` refusal for a workspace context, and has fixed callers and a fixed log line
  (C4); the "sync is off" note is computed per payload, and the refresh reply is unchanged (C5); the empty note's join
  is spelled out (C6); the Settings section's visibility is a keyword-only `boards=False` flag on `form_fields` and
  `propose`, set from the loaded `Config` (C7); and the form treats `@CurrentIteration` as a value, as the loader
  does. Without that last change the new default would make the Iteration field read-only (C7). `doctor`'s row is a
  contract (C9). No new question. (OQ1 was open then; see the grilling resolution above.)

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`. None of the
touched files is on the security overlay's paths, so the plan needs no `security-and-hardening` step. It should still
review the Settings save path for the two run-affecting fields (`state_on_start`, `complete_on_merge`).
