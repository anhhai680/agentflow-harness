# Spec Delta: settings coverage — every config key is on the Settings page, and CI fails the PR that forgets one

Status: approved (2026-12-25)

**Depends on:** none

Prototype: [agentflow-settings-coverage-prototype.html](agentflow-settings-coverage-prototype.html). Open it in a browser. It holds this repository's real pack and switches between *Proposed* and *Today*. The top bar can also simulate a forgotten key, a pack that does not load, and a repository on Azure DevOps or GitLab. Its values from a user file are invented. It uses the dashboard's own stylesheet and header, so *Today* looks like the running page.

Changes two shipped specs: `agentflow-dashboard-settings-proposal.md` (the menu groups, §4.5 search, §4.7 protected settings, §4.9 addresses, §4.13 contracts) and `agentflow-invariant-checks.md` (§B, check B2). Everything they say that is not named here stays.

## Objective

A developer who reads `.agentflow/config.yaml` and then opens Settings must find the same settings with the same values. Today they don't. Measured on `main` at 3.112, with `gates`, `conditions` and similar maps counted as one key each:

| This repository's pack states | Keys | What the page shows |
|---|---:|---|
| a form field | 63 | the value |
| a protected key | 47 | no value; its name, or only its parent block's name |
| neither | 5 | nothing, outside the YAML text |

The cause is that the form is a hand-written list (`_SECTIONS`), and its guard has three holes:

1. **Protected counts as shown.** B2 passes any key that `_protected_changes` reports. A new key under `project`, `verify`, `policy`, `guardrails` or `agents.<name>` passes with no field, no label and no mention on the page.
2. **B2 reads only `agentflow/defaults/config.yaml`.** A key with no default there is never checked. That is how `hitl.record_decisions` and `dashboard.backlog.new_task` were missed.
3. **`form_fields` drops a field whose parent block is absent.** This pack loses `route.mode`; a pack with only gates loses five `dashboard.agents.*` and `dashboard.backlog.*` fields.

Success is two guarantees:

- **On the page:** a key that has a value is visible, whether or not anyone remembered it.
- **In CI:** a pull request that adds a key without deciding how the page treats it fails, and the message names the key.

## Current behaviour

- `config_edit.form_fields` returns `sections[].fields`, plus `protected` (names) and `protected_sources`.
- The page lists protected names on their own page, with no values.
- `user_form_fields` returns only the allow-listed personal keys. `github.token`, `hitl.notify`, `agents.claude.user_settings`, `workspace.calls` and the four `gitlab*` keys are not mentioned.
- When the pack does not load, `_layers` falls back to the file alone. The engine defaults vanish from the page with no message.

## New behaviour

### 1. One decision per key

A new pure module, `agentflow/config_keys.py`, holds the decisions for keys that are not form fields:

```python
@dataclass(frozen=True)
class Locked:
    key: str       # dotted; `*` matches one segment: "agents.*.command", "gates.*"
    section: str   # the section that shows it
    label: str     # what a person reads
    why: str       # one sentence: why the form can't change it
    change: str = "git"   # "git" | "yaml" (the YAML tab may change it) | "user" (the user file, by hand)
    user_section: str = ""   # the section on Your settings, when it isn't `section`

LOCKED: tuple[Locked, ...] = (
    Locked("project.base_branch", "Project", "Base branch", "It is a ref the runner reads."),
    Locked("dashboard.backlog.new_task", "Backlog", "New task form fields, by lane",
           "The form has no control for this shape.", change="yaml"),
)
```

- A key is **decided** when it is a form field (or lies under one), or when a `Locked` entry matches it.
- A bare parent never decides its children: `Locked("verify", …)` is refused by a test. A map whose names the pack chooses is decided per entry (`gates.*`), and the entry is shown whole.
- `LOCKED` only describes. `_PROTECTED_KEYS` and `_protected_view` still decide what a save refuses. A test keeps the two in step: every `git` entry is protected, and no `yaml` entry is.

### 2. The catch-all

`agentflow/config_rows.py` builds the read-only rows. For the repository's page it walks the merged config and returns one row for every key that no form field covers:

| Case | Row |
|---|---|
| matched by `LOCKED` | in its section, below the fields: label, key, value, layer, why, how to change it |
| matched by nothing | in a last section, **Other settings**, marked **no form field yet** |
| in `LOCKED` with no `*`, and set by no layer | in its section, as *not set* |
| `azure_boards.*` while that section is off | a read-only Azure Boards section that says why it has no effect |

The second case is the safety net. It needs no code change to show a key, so it also covers a misspelt key in a pack and a key from an engine newer than the running dashboard.

Rows are not fields. They are absent from `_field_index`, so `propose` refuses a change to one exactly as today.

**Response shape.** Each section of `GET /api/config` and `GET /api/user-config` gains `rows`:

```json
{"key": ["verify", "evidence"], "label": "Where the full suite runs", "state": "set", "value": "ci", "block": null,
 "entries": null, "present": true, "source": "project", "help": "", "why": "It is one of the fences around a run.",
 "change": "git", "decided": true}
```

Each field is defined in Contracts, C1.

- `state` is `set`, `unset` or `hidden`.
- A mapping, or a list that holds one, comes as `block`: YAML text, cut at 8 KB with a last line that says so. `value` is then null.
- A reference stays as written (`@overlays.security.when_paths`).
- `protected` and `protected_sources` leave the response; `rows` replaces them.

### 3. What is never shown

The repository's page already sends the pack's whole text to the browser, so showing the pack's, the starter's or the engine's values exposes nothing new. The user file is different: its text is never sent.

- A row whose value, or any part of it, comes from the **user file** has `state: "hidden"` and no `value` or `block`. The page says "set in your file; value not shown here".
- Your settings gets a row for every `USER_KEYS` entry with no field. A set one is always `hidden`, whatever the key.
- The user file's personal keys (`github`, `azure_devops`, `github_enterprise`, `gitlab`, `gitlab_enterprise`, `power`, `workspace`) are not rows on the repository's page.
- Values are drawn with `textContent`, never as markup.

### 4. A field is never dropped silently

- `form_fields` no longer skips a field whose parent is absent. It shows *not set*, and saving it writes the parent block, as `_put` and `_edit` already do for a new key.
- **Exception:** a pack that writes its own `phases:` gets none of the engine's `layers.WORKFLOW_KEYS` blocks. A field in such a block that the pack doesn't write is read-only and says so, because one key alone would make an incomplete block. In this pack that is `route.mode`.
- When the pack does not load, the response carries `load_error` and the page shows it in a banner, saying that only the file's own values are listed.

### 5. The page

- Read-only rows sit in the section they belong to, under a "Read-only here (n)" line, with a lock and a muted background.
- New sections: **Project** (Runs), **Gates and proof** and **Guardrails and policy** (a new group, Gates and guardrails), **Hosts** (Code host and CI, see §6), and **Other settings** when it has a row.
- The menu keeps today's behaviour: groups that collapse and expand, remembered per scope, with `set/total` counts and a dot for unsaved changes. The new sections join it as ordinary entries, and the theme's colours and components are unchanged.
- The separate Protected page goes. A **Read-only** filter beside *Set in this pack* lists the same keys, with values. The address `#/settings/repo/protected` opens that filter, so old links work.
- Search and *Set in this pack* cover rows. Section counts include them.
- The limit of 30 fields a group stays, and counts fields only.

For this repository the page goes from 124 fields to 126 fields and 107 read-only rows, 13 of them Azure Boards rows.

### 6. One group per host

Today the repository's *GitHub* group also holds Azure Boards and CI. Each host gets its own group, and what works on every host leaves the GitHub one:

| Group (id) | Sections |
|---|---|
| Code host and CI (`host`) | Hosts (`forge.host`, `tracker.kind`), CI |
| GitHub (`github`), Enterprise included | Issues, Vulnerabilities |
| Azure DevOps (`azure`) | Azure Boards |
| GitLab (`gitlab`) | Issues, on a GitLab repository |

- The three host groups are always in the menu. A host is *used* when the repository's forge or tracker is on it, so a GitHub repository with an Azure Boards tracker uses two. A host that isn't says **not used** in place of its count.
- The server says which: each host group in `groups` carries `used: true | false`, and the other groups have no such key.
- Each host section starts with one line: whether this repository uses the host, and a link to Your settings → Integrations, where its connection and token are.
- **Each key is listed once, under the tracker that reads it.** GitLab has no block of its own: it reads `issues.*`, so the Issues section moves to the GitLab group when the tracker is GitLab. Otherwise that group says why it is empty. `issues.comment` and `issues.sync_lane`, which Azure Boards reads too (the comment of a run that holds no claim, and the lane fallback), are in Azure Boards when that is the tracker, and in Issues otherwise.
- Only the place changes: no key is renamed, and section ids stay, so `#/settings/repo/ci` and the other addresses still work.
- A new host-specific key goes in its host's group, never in another host's.

### 7. The stricter CI test

`test_every_config_key_is_editable_or_protected` is replaced in `agentflow/tests/test_invariants.py`. That file is in the pack's `portability` gate, so a run fails at build, before a PR exists, and CI's `test` job fails any other PR.

**Which keys it checks.** The union of five sources, each naming itself in the message:

1. `agentflow/defaults/config.yaml` and every starter;
2. the fixture packs and this repository's pack;
3. the `*_KEYS` tuples of `config.py`, through a table from tuple to block (`"CI_KEYS": "ci"`). A tuple in neither that table nor a short exempt list fails, so a new one can't be missed;
4. literal reads in `config.py`: `_optional(…, "<key>", "<block>", …)`;
5. literal `.get("<key>")` reads of `cfg.hitl` and `cfg.dashboard`, which are untyped blocks.

**What it asserts:**

| Test | Fails when |
|---|---|
| `test_every_config_key_has_a_settings_decision` | a key is neither a field nor matched by `LOCKED`. Protection alone does not pass. |
| `test_every_config_key_is_on_the_page` | a key set in a fixture pack is missing from `form_fields` output, as a field or a row |
| `test_locked_entries_match_protection` | a `git` entry is not protected, or a `yaml` entry is |
| `test_locked_entries_are_specific` | an entry names a bare parent block, matches no known key, or has an empty label or reason |

There is no allowlist. The tests stop reading `settings_gaps` in `baseline.json`; the file is a forbidden path, so a human may remove that list later.

The message:

```
config key `verify.retry_flaky` has no decision about the Settings page.
  found in: agentflow/defaults/config.yaml
  Being under the protected block `verify` is not a decision: the page needs this key's own label and reason.
Do one of these, as the spec's "Settings page" section says:
  - add a form field for it in agentflow/config_edit.py, or
  - add `Locked("verify.retry_flaky", section=..., label=..., why=...)` in agentflow/config_keys.py.
```

**What it can't see:** a key read in a way none of the five sources covers, such as `.get(name)` with a computed name. The catch-all still shows such a key as soon as a pack sets it.

## Contracts

The exact form of §1 to §6 (API review, 2026-12-26). Where the two differ, this section wins. It reuses the conventions of `agentflow-dashboard-settings-proposal.md` §4.13: `{"error": "<sentence>"}` with 400, 404 or 409, `base_sha256` instead of idempotency keys, bounded lists with no envelope or cursor, and separate response models for the two scopes. One change is not additive: `protected` and `protected_sources` are removed. The page and the server ship together, and a tab still open from before draws an empty Protected list until it is reloaded.

### Contracts this module provides

**C1 — `Row`**, a read-only key. Every key below is always present.

| Key | Type | Meaning |
|---|---|---|
| `key` | `[str]` | the path to the value; a segment that isn't text in the YAML is sent as text |
| `label`, `why` | `str` | from the `Locked` entry. For an undecided key: the dotted key, and "No form field yet: nobody has decided how the Settings page treats this key." |
| `state` | `"set"`, `"unset"`, `"hidden"` | `hidden` when the user file sets the key or any entry of it |
| `value` | a scalar, a list of scalars, or `null` | `null` unless `state` is `set` and `block` is `null`. A scalar JSON can't carry (a date, `.inf`) is sent as its YAML text. |
| `block` | `str` or `null` | a mapping (an empty one too), or a list that holds a mapping or a list, as YAML in the file's key order with aliases written out. At most `BLOCK_MAX` bytes of UTF-8 including the last line of a cut one, `# cut: the value is longer than 8 KB`. The cut is at a line end, or inside a line that is itself too long, and never inside a character. |
| `entries` | `int` or `null` | how many entries the whole mapping or list behind `block` has, for "4 entries"; `null` with no `block` |
| `present` | `bool` | the scope's own file states the key or an entry of it, as for a field. *Set in this pack* and the `set` half of a count use it. |
| `source` | `"engine"`, `"starter:<name>"`, `"project"`, `"user"`, `"unset"` | the highest layer that sets the key or an entry of it. `unset` exactly when `state` is `unset`, and `user` exactly when it is `hidden`. |
| `help` | `str` | the line comment in the engine's, the starter's or the pack's file, never the user file's; `""` on Your settings |
| `change` | `"git"`, `"yaml"`, `"user"` | the entry's; `git` for an undecided key. Always `user` when `source` is `user`, and on Your settings. |
| `decided` | `bool` | `false` only in Other settings |

A row never carries `kind`, `target`, `inherited` or `pack_value`, so a page can't take it for a field.

**C2 — `GET /api/config`** (`config_edit.form_fields`), changes only:

```
{path, sha256, text,                                    # unchanged; protected and protected_sources are gone
 load_error: str | null,                                # NEW
 groups:   [{id, title, used?: bool}],                  # NEW used: on github, azure and gitlab only, always there
 sections: [{title, note, fields, id, group, layout?,   # unchanged; fields may be []
             rows: [Row]}]}                             # NEW: [] when there is none
```

- **One place per key.** A key is a field, or in one row, or (a personal block of §3, whichever layer sets it) in neither. A field wins over a `Locked` entry. A row is keyed by the part of the path its entry matches (`gates.unit`, not `gates.unit.run`). An undecided key gets one row per leaf, as `layers.leaf_keys` walks it.
- **Order.** Rows follow the order of `LOCKED`, and the names a `*` matches follow the merged config. Undecided rows follow the merged config. A section with no field and no row is left out, except as C4 says.
- **Fields.** `PackField` keeps its shape. A field whose parent block no layer sets is now sent, with `value: null`, `present: false` and `source: "unset"`, a new value the page shows as *not set*. An unset field whose parent is there keeps `source: "project"`.
- **Incomplete blocks.** The exception of §4 applies when the pack owns its workflow, doesn't write the top-level block, and the field's key has two or more segments. Its `readonly` is "this pack writes its own phases and has no `<block>` block; add one in config.yaml". `checkpoints` is a whole block, so it stays editable.
- **Azure Boards off** (`boards` false). Each field of that section becomes one row with the field's label and `change: "yaml"`. Its `why` is "This repository's tracker is not Azure Boards, so it has no effect here.", or "Azure DevOps is switched off, so it has no effect here." when the tracker is Azure Boards. Entries of `LOCKED` keep their own reason.
- **`load_error`** is `null` when the pack loads, with the user file or without it. Otherwise it is the message of the load **without** the user file, so it can't quote a personal value. `fields` and `rows` then hold only what the file states: no unset field, no unset row. A file that isn't YAML, or that `layers.parse_config` refuses, is a 200 too, with its `text` and no field or row, so the YAML tab can repair it. What `config_edit.read` refuses fails as today.

**C3 — `GET /api/user-config`** (`config_edit.user_form_fields`): each section gains `rows: [Row]`, and nothing else changes. `load_error` and `used` are never added to it; `error` stays.

- One row per `USER_KEYS` entry that no field covers: `hidden` when the file sets it, else `unset`. `value`, `block` and `entries` are always `null`, and `present` is true exactly when `state` is `hidden`. An entry with a `*` gives one row for each key the file sets under it that no field covers, and none otherwise.
- A row is in the entry's `user_section`, or its `section` when that is empty. `hitl.notify` is the one entry shown in both scopes: `section="Human in the loop"`, `user_section="Reminders"`.
- A file the page can't read (`editable: false`) gives `unset` rows, as its fields already read *not set*, beside the `error` that says why.

**C4 — Groups.** In order, for the repository: `runs` (Project first), `gates` (Gates and proof; Guardrails and policy), `agents`, `approvals`, `hitl`, `throughput`, `memory`, `host`, `github`, `azure`, `gitlab`, `dashboard`, `other` (title "Other"; Other settings). `other` is also last on Your settings.

- `used` compares `Hosts.forge` and `Hosts.tracker`: `github` and `github_enterprise` are `github`; `azure_repos` and `azure_boards` are `azure`; `gitlab` and `gitlab_enterprise` are `gitlab`. The machine's switches don't count. The page names the hosts in use from the titles of the groups with `used: true`; there is no separate `hosts` key.
- A host group left with no section gets one, with the group's title, `note: ""`, `fields: []` and `rows: []`. So the GitLab group holds the section `gitlab` until the tracker is GitLab, and `issues` from then on, with a note that names GitLab.
- `issues.comment` and `issues.sync_lane` are the last fields of Azure Boards when the tracker is `azure_boards`, whatever the switch says.
- Section ids follow the slug rule of §4.13 (`project`, `gates-and-proof`, `guardrails-and-policy`, `hosts`, `other-settings`). `protected` and `yaml` stay reserved.

**C5 — Addresses.** `show` takes a third value, `locked`, for the *Read-only* filter, in both scopes. It lists rows only, never a read-only field. `#/settings/repo/protected` is read as the remembered section with `show=locked` and rewritten to that; its `q` is kept.

**C6 — Saving.** The bodies, answers, codes and order of checks of `POST /api/config/preview|save` and `POST /api/user-config/preview|save` are unchanged. A change to a row's key is the 400 an unknown key gets today; a change to an incomplete block's field is the 400 a `readonly` field gets.

**C7 — Python interfaces.**

```python
# config_keys.py: pure
LOCKED: tuple[Locked, ...]
def decision(key: tuple[str, ...]) -> Locked | None: ...

# config_rows.py: pure, reads no file
BLOCK_MAX = 8 * 1024
def repo_rows(project: dict, merged: dict, origins: dict[tuple[str, ...], str], comments: dict[tuple[str, ...], str],
              fields: Collection[tuple[str, ...]], *, extra: Sequence[Locked] = (), unset: bool = True) -> dict[str, list[dict]]: ...
def user_rows(data: dict, fields: Collection[tuple[str, ...]]) -> dict[str, list[dict]]: ...

# config_groups.py: pure; the group tables, section_id and arrange move here from config_edit.py
def by_host(sections: list[dict], hosts: Hosts) -> list[dict]: ...
def used(hosts: Hosts) -> frozenset[str]: ...                  # of "github", "azure", "gitlab"

# config_edit.py
def form_fields(path: Path, *, boards: bool = False, hosts: Hosts = GITHUB_ONLY) -> dict: ...
```

- `decision` returns the entry that matches `key` or a parent of it. The one with the most segments wins, then the one with the fewest `*`. No two entries have the same `key`.
- In a `Locked`'s `section` and `label`, `<name>` stands for the segment its first `*` matched: `Locked("agents.*.command", "Agent: <name>", …)`.
- `repo_rows` and `user_rows` return section title → rows. `comments` never holds the user file's. `extra` holds decisions for this repository only, tried after `LOCKED` (the Azure Boards rows of C2). `unset=False` leaves out unset rows (`load_error`).
- `propose` takes no `hosts`: a group changes where a key is listed, never whether it can be saved. `config_edit.PROTECTED` goes; `_PROTECTED_KEYS`, `_protected_view` and `_protected_changes` don't change.

### Contracts this module needs

- `integrations.Hosts` and `GITHUB_ONLY`, `config_edit.boards_section_on`, `layers.USER_KEYS`, `WORKFLOW_KEYS`, `owns_workflow`, `leaf_keys` and `parse_config`: all as they are.
- `connect-hosts` calls none of the above. It changes `integrations` in `GET /api/user-config`, a key this spec doesn't touch.

## Settings page

No config key is added. Decisions for the keys that have none today:

| Key | Decision |
|---|---|
| `hitl.record_decisions` | **form field** in Human in the loop: "Where each kind of answer is recorded", a map with values `record_step` or `commit_body`. Belongs to the pack. Its default moves from `feature_lane.DEFAULT_RECORD` to `defaults/config.yaml`, unchanged. `validate` warns about any other value, which today is ignored silently. |
| `dashboard.backlog.new_task`, `dashboard.backlog.module_row` | `Locked`, `change="yaml"`: the form has no control for these shapes |
| `phases.*.agent` | `Locked`, `change="yaml"`: a fourth column in the Phases table would take Approvals and autonomy (27 fields here) past the 30-field limit |
| every key protected today | `Locked`, `change="git"`, with its own label and reason. **None becomes editable.** |

## Project structure

| File | Change |
|---|---|
| `agentflow/config_keys.py` (new) | `Locked`, `LOCKED`, pattern matching. Pure. |
| `agentflow/config_rows.py` (new) | the rows of both pages. Pure: it takes the layers, reads no file. |
| `agentflow/config_groups.py` (new) | the group tables and their arrangement, moved from `config_edit.py`, and the host groups. Pure. |
| `agentflow/config_edit.py` | attaches `rows` and `load_error`, and stops dropping fields. It is on the large-files list, so it must not grow: the groups and the protected-name output move out. |
| `agentflow/dashboard_ui/settings_rows.js` (new) | draws a row; the filter and the search use it |
| `agentflow/dashboard_ui/settings_page.js` | the Protected page goes, the filter and banner come |
| `agentflow/feature_lane.py`, `defaults/config.yaml`, `config_validate*.py` | the `hitl.record_decisions` default and check |
| `agentflow/tests/` | `test_invariants.py`, `test_config_edit.py`, `test_dashboard_js.py`, and a new `test_config_rows.py` |
| `CLAUDE.md`, `ARCHITECTURES.md`, playbook §14 and §17, `docs/feature-map.md`, `CHANGELOG.md` | the rule names `LOCKED` instead of a bare `_PROTECTED_KEYS` entry; the page's description |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_rows.py agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard_js.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

## Testing strategy

Tests come first. Besides the four tests of §7:

- **The guard bites.** Adding a made-up key under each of `project`, `verify`, `policy`, `guardrails`, `agents.claude`, `ci` and `hitl` fails the decision test. Five of those seven pass today.
- **Catch-all:** an undecided key in a pack is returned with `decided: false`, in Other settings.
- **Secrecy:** a user file with sentinel strings in `hitl.notify`, `github.token` and a GitLab connection; no sentinel appears anywhere in either response.
- **Writes:** `propose` refuses a change to every row key, with the same refusals as today.
- **Absent parents:** a pack with only gates returns all `_SECTIONS` fields, and saving `dashboard.agents.idle_warn_min` there writes a file that loads.
- **Host groups:** for a GitHub, Azure DevOps, GitLab and GitHub-with-Azure-Boards repository, no key is listed twice, none is lost, no `azure_boards.*` key is outside the Azure DevOps group, and the right groups say *not used*.
- **Page:** markup in a value is drawn as text; the old Protected address opens the filter.

## Success criteria

1. Every key in `bin/agentflow config show --effective` is on the Settings page as a field or a row, personal keys under Your settings.
2. The *Read-only* filter shows a value, *not set* or *value not shown* for each key, and never a bare name.
3. A pull request that adds a key without a decision fails CI with the message above.
4. No value from the user file appears that did not before.
5. The set of keys a save accepts changes only by `hitl.record_decisions` and by fields that were dropped before.
6. The GitHub group holds no Azure DevOps, GitLab or host-neutral setting.
7. The golden `explain` files are byte-identical, and `validate` prints `0 warnings`.

## Boundaries

- **Always:** plan and review this with `security-and-hardening`, because it widens what the dashboard sends.
- **Ask first:** making any protected key editable; showing any value from the user file.
- **Never:** change `_PROTECTED_KEYS` to make a test pass; add an allowlist to the new tests; edit `baseline.json`.

## Decisions

Confirmed with the approval of this spec (2026-12-25):

1. **Gate commands and guardrails become visible, read-only.** The YAML text already shows the pack's own; this puts them in a form.
2. **The Protected page is replaced by a filter,** instead of existing next to it.
3. **Personal values without a form field stay hidden,** even though you are the only reader.

## Out of scope (deferred)

- A warning when the running dashboard is older than the installed engine or the checkout. It is a separate cause of missing settings and needs its own rule for finding the newer version.
- Form fields for the GitLab switches and connections: they need a panel with a token test, as GitHub Enterprise has.
- Generating the whole form from a schema. It would replace `_SECTIONS`, labels and validation at once; the two guarantees above don't need it.
- A `validate` warning for an unknown key in `hitl` or `dashboard`.

## Open Questions

None.

**Resolved (2026-12-26, API review)**

- The two `GET` routes, the row, the groups, the addresses and the Python interfaces were checked against the code, the prototype and the conventions of `agentflow-dashboard-settings-proposal.md` §4.13, and are exact in "Contracts". No decision was left open and none of the three under "Decisions" changed. Made precise there: a row also carries `present` and `entries`, `Locked` also has `user_section`, `show=locked` is the filter's address, and a pack that isn't YAML answers with `load_error` instead of today's 500.
- `docs/plans/2026-12-25-settings-coverage.md` was written before this review. Where its interfaces differ (`repo_rows`, `Locked`), "Contracts" wins.
