# Spec Delta: settings coverage — every config key is on the Settings page, and CI fails the PR that forgets one

Status: approved (2026-12-25)

**Depends on:** none

Prototype: [agentflow-settings-coverage-prototype.html](agentflow-settings-coverage-prototype.html). Open it in a browser. It holds this repository's real pack and switches between *Proposed* and *Today*. The top bar can also simulate a forgotten key, a pack that does not load, and a repository on Azure DevOps or GitLab. Its values from a user file are invented. It uses the dashboard's own stylesheet and header, so *Today* looks like the running page.

Changes two shipped specs: `agentflow-dashboard-settings-proposal.md` (the menu groups, §4.5 search, §4.7 protected settings) and `agentflow-invariant-checks.md` (§B, check B2). Everything they say that is not named here stays.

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
 "source": "project", "help": "", "why": "It is one of the fences around a run.", "change": "git", "decided": true}
```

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
- Each host section starts with one line: whether this repository uses the host, and a link to Your settings → Integrations, where its connection and token are.
- **Each key is listed once, under the tracker that reads it.** GitLab has no block of its own: it reads `issues.*`, so the Issues section moves to the GitLab group when the tracker is GitLab. Otherwise that group says why it is empty. `issues.sync_lane`, which Azure Boards also falls back to, is in Azure Boards when that is the tracker, and in Issues otherwise.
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
| `agentflow/config_edit.py` | attaches `rows` and `load_error`, stops dropping fields, and has the new groups. It is on the large-files list, so it must not grow: the protected-name output moves out. |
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
