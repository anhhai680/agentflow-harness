# Settings coverage — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Every config key is on the Settings page with its value, and CI fails a pull request that adds a key without deciding how the page shows it.

**Architecture:** `config_keys.py` (pure) records a decision for each key that is not a form field. `config_rows.py` (pure) turns the merged layers into read-only rows, with a catch-all for undecided keys. `config_groups.py` arranges the menu, one group per host. `config_edit.py` attaches the result to the two config routes, and `dashboard_ui/settings_rows.js` draws it.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, plain JS, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-settings-coverage.md`. Prototype: `docs/specs/agentflow-settings-coverage-prototype.html`.

**Security:** the dashboard sends more than it does today. Build with `security-and-hardening`; review the branch with the `security-auditor` agent before the PR.

## Global Constraints

- No protected key becomes editable. `_PROTECTED_KEYS`, `_protected_view` and `_protected_changes` don't change.
- No value, and no comment, from the user file reaches a read-only row. The page draws every value as text.
- No allowlist in the new tests. Never edit `.agentflow/**` or the `explain` and `invariants` fixtures. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- No file may cross 1,000 lines, and one already over may not grow, tests included: `config_edit.py` (1,615), `config.py`, `feature_lane.py`, `dashboard.py` (1,887), `test_config_edit.py`, `test_dashboard_js.py`. New tests go in new files. In the over-limit test files, only change assertions this work makes wrong.
- No dependency, and no project name in the engine.
- Never run the full suite. Each task ends with its own tests, the portability gate (`test_portability.py`, `test_invariants.py`) and `uvx ruff@0.17.4 check .` (`All checks passed!`). Below, `PYTEST` is `uv run --no-project --with pyyaml --with pytest pytest --import-mode=prepend -q`, and test files are under `agentflow/tests/`.
- Work on a new branch, `feat/settings-coverage`, cut from `main` once the spec is there. A commit message is one imperative sentence and ends with the attribution trailer.

## Decisions this plan makes

1. **Comments are personal too.** `_Layers.comments` also holds the user file's comments. A row's `help` uses only the engine's, the starter's and the pack's.
2. **Groups say whether they are used.** Each host group in `groups` gains `used: true | false`; other groups have no such key. The spec's "not used" text needs it. Task 4 adds it to the spec.
3. **`hitl.notify` is decided once,** as a `git` entry. A row on Your settings always says `change: "user"`, whatever the entry says, and takes its label and reason from the same entry.
4. **What counts as a bare parent.** A `LOCKED` entry is refused when the scan's code sources (the defaults, starters, key tuples and literal reads) know a key below it. A map only a pack fills, such as `dashboard.backlog.new_task`, is one key.
5. **`connect-hosts-h1` also edits `settings_page.js`, `dashboard.html` and the `UI_SCRIPTS` line.** Whichever merges second takes `main` in and keeps both.

## Review Focus

1. **A secret in the user file,** as a value or in a comment on the same line. It is in neither response. (Task 3)
2. **A pack that doesn't load.** The page shows the file's own values and the reason, not an empty or shortened form. (Tasks 3, 5)
3. **A misspelt key in a pack,** such as `ci.pol_s`. It shows under Other settings. (Task 3)
4. **A GitHub repository with an Azure Boards tracker.** Both groups are used, and no key is listed twice. (Task 4)
5. **A reply from an older server, with no `rows`.** The page draws the fields as today. (Task 5)

## File Structure

| File | Responsibility |
|---|---|
| Create `agentflow/config_keys.py` | Pure: `Locked`, `LOCKED`, `decision` |
| Create `agentflow/config_rows.py` | Pure: the rows of both pages |
| Create `agentflow/config_groups.py` | Pure: the group tables and `arrange`, moved from `config_edit.py`; the host groups |
| Modify `agentflow/config_edit.py` | Attaches rows and `load_error`; stops dropping fields; shrinks |
| Modify `agentflow/feature_lane.py`, `defaults/config.yaml`, `config_validate_hosts.py` | The `hitl.record_decisions` default and check |
| Create `agentflow/dashboard_ui/settings_rows.js` | A row, the load banner, the host line |
| Modify `settings_page.js`, `dashboard.html`, `dashboard.py` | The filter, the menu, the script list |
| Create `config_key_scan.py` under `agentflow/tests/` | The five-source key scan (a helper, not a test) |
| Modify `test_invariants.py` | The four CI tests |
| Create `test_record_decisions.py`, `test_config_keys.py`, `test_config_rows.py`, `test_config_groups.py`, `test_dashboard_js_rows.py` | One per layer |

---

### Task 1: `hitl.record_decisions` is a form field

**Files:** Modify `agentflow/defaults/config.yaml`, `agentflow/feature_lane.py`, `agentflow/config_validate_hosts.py`, `agentflow/config_edit.py`, `docs/agentflow-playbook.md` (§14). Create `agentflow/tests/test_record_decisions.py`.

**Interfaces — produces:** the default map `hitl.record_decisions` in `defaults/config.yaml`, with the entries `DEFAULT_RECORD` has today. The field in Human in the loop: label "Where each kind of answer is recorded", `{"kind": "map", "value_kind": "enum", "options": ["record_step", "commit_body"]}`. `DEFAULT_RECORD` goes, and its reader uses the merged config.

- [ ] **Step 1: Write the failing tests:**
  - `test_the_default_is_what_it_was`: a pack without the key gives `spec_gap: record_step`, and `commit_body` for `ambiguity`, `review_dispute` and every other entry of the old constant.
  - `test_a_pack_entry_changes_only_itself`: `{ambiguity: record_step}` keeps the other defaults.
  - `test_validate_warns_about_another_value`: `{ambiguity: nowhere}` gives one `warning` at `hitl.record_decisions.ambiguity` that names both allowed values; the two allowed values give none.
  - `test_the_form_has_the_field`: also for a pack that writes no `hitl` block; saving one entry writes a file that loads.
- [ ] **Step 2: Run them.** Expected: FAIL, the key is not in the defaults or the form.
- [ ] **Step 3: Implement.** Neither `feature_lane.py` nor `config_edit.py` may be longer than before.
- [ ] **Step 4: Run** `PYTEST` on the new file, `test_config_edit.py`, `test_config_validate.py`, the test files that name `record_decisions` (`grep -l`), then the gate and ruff. Expected: PASS, and `git diff --stat agentflow/tests/fixtures/explain` is empty.
- [ ] **Step 5: Commit** "Make hitl.record_decisions a form field".

### Task 2: One decision per key, checked in CI

**Files:** Create `agentflow/config_keys.py`, `agentflow/tests/config_key_scan.py`, `agentflow/tests/test_config_keys.py`. Modify `agentflow/config_edit.py` (one import, so an entry point reaches the module), `agentflow/tests/test_invariants.py`.

**Interfaces — produces:**

```python
# config_keys.py
@dataclass(frozen=True)
class Locked:
    key: str             # dotted; `*` matches exactly one segment
    section: str         # the title of the section that shows it
    label: str
    why: str             # one sentence
    change: str = "git"  # "git" | "yaml" | "user"

LOCKED: tuple[Locked, ...]
def decision(key: tuple[str, ...]) -> Locked | None: ...  # the entry that matches `key` or a parent of it; the longest wins

# tests/config_key_scan.py
def known_keys(repo: Path) -> dict[tuple[str, ...], list[str]]: ...  # key -> the sources that name it
```

`LOCKED` covers every key protected today, by its own entry:

| Section | Keys |
|---|---|
| Project | `project.*`, `version`, `engine`, `starter`, `work_source`, `paths.*` |
| Run defaults, Context | `defaults.env`, `defaults.env_inherit.*`; `context.autocompact_env`, `context.progress_file` |
| Gates and proof | `gates.*`, `gate_sets.*`, `gates_confirmed`, `verify.*` |
| Guardrails and policy | `guardrails.*`, `policy.*`, `overlays.*`, `conditions.*` |
| Phases | `lanes`, `record_step`, `resolve_step`, `phase_approval`, `skills.*`, and `phases.*.<key>` for each protected `PHASE_KEYS` entry |
| Agent: `<name>` | `agents.*.<key>` for every agent key outside `AGENT_FREE_KEYS` |
| Hosts, Azure Boards | `forge.host`, `tracker.kind`; `azure_boards.project`, `azure_boards.in_progress_tag` |
| Their own block's section | the protected keys of `route`, `autonomy`, `ci`, `vuln`, `graph`, `hitl`, `dashboard`, and `retro_step` (Memory) |

The table names families. Where the scan knows the names below one (`project`, `verify`, `guardrails`, `policy`), write one entry per key; `*` is only for names the pack chooses. `change="yaml"`: `dashboard.backlog.new_task`, `dashboard.backlog.module_row`, `phases.*.agent`. `change="user"`: each `USER_KEYS` entry with no field (`github.token`, `workspace.calls`, `agents.claude.user_settings` and the four `gitlab*` keys). Labels and reasons say what this key does; the prototype's generic sentences are placeholders.

`known_keys` joins the spec's five sources (§7). The tuple table is `BACKLOG_KEYS: dashboard.backlog`, `BACKLOG_POLICY_KEYS: backlog`, `PHASE_KEYS` and `APPROVAL_PHASE_KEYS: phases.*`, `PHASE_APPROVAL_KEYS: phase_approval`, `AUTONOMY_KEYS: autonomy`, `CI_KEYS: ci`, `PARALLEL_KEYS: parallel`, `SLOTS_KEYS: slots`, `QUEUE_KEYS: queue`, `USAGE_KEYS: usage`, `CONSTRAINT_KEYS: guardrails.constraint_override`, `SKILLS_MAP_KEYS: skills.map`. For `PREFLIGHT_KEYS`, `WATCHDOG_KEYS`, `AFFECTED_KEYS` and `CARRY_KEYS`, take the block from the error path their check prints. Exempt, because their keys sit inside one shown value: `STEP_KEYS`, `PRICE_KEYS`, `ROUTE_PROFILE_KEYS`. Entries of an `OPEN_MAPS` map count as one key, as today.

- [ ] **Step 1: Write the failing tests.** In `test_invariants.py`, `test_every_config_key_has_a_settings_decision`, `test_locked_entries_match_protection` and `test_locked_entries_are_specific` replace `test_every_config_key_is_editable_or_protected`, its helpers and the `settings_gaps` read, with the assertions and the message in the spec's §7. In `test_config_keys.py`:
  - `test_decision_matches_one_segment`: `agents.*.command` matches `agents.x.command`, not `agents.x.y.command`; a key below an entry takes that entry; the longest entry wins.
  - `test_the_guard_bites`: a made-up key under each of `project`, `verify`, `policy`, `guardrails`, `agents.claude`, `ci` and `hitl` is reported.
  - `test_an_unlisted_key_tuple_is_reported`: a source text with `NEW_KEYS = ("a",)` fails, naming the tuple.
  - `test_each_source_is_read`: one known key from each of the five sources, with its source's name.
  - `test_the_message_says_what_to_do`: the exact text for `verify.retry_flaky`.
- [ ] **Step 2: Run them.** Expected: FAIL, no module `config_keys`.
- [ ] **Step 3: Implement** the scan, then fill `LOCKED` until the decision test passes. A key that could safely be a field is still `Locked` here: making it editable needs its own spec.
- [ ] **Step 4: Run** `PYTEST` on `test_config_keys.py`, then the gate and ruff. Expected: PASS, and `test_invariants.py` stays under 1,000 lines.
- [ ] **Step 5: Commit** "Require a Settings decision for every config key".

### Task 3: The server sends every key

**Files:** Create `agentflow/config_rows.py`, `agentflow/tests/test_config_rows.py`. Modify `agentflow/config_edit.py`, `agentflow/tests/test_invariants.py`.

**Interfaces — consumes:** `config_keys.decision`, `LOCKED`.

**Interfaces — produces:**

```python
BLOCK_MAX = 8 * 1024  # bytes of YAML text in one `block`

def repo_rows(merged: dict, origins: dict[tuple[str, ...], str], comments: dict[tuple[str, ...], str],
              fields: Collection[tuple[str, ...]]) -> dict[str, list[dict]]: ...   # section title -> rows
def user_rows(data: dict, fields: Collection[tuple[str, ...]]) -> dict[str, list[dict]]: ...
```

A row has the shape in the spec's §2, with `source` one of `engine`, `starter:<name>`, `project`, `user` or `unset`. `comments` never holds the user file's (Decision 1). `form_fields` and `user_form_fields` put the rows in their sections as `rows`, adding a section that only has rows, and `form_fields` returns `load_error` (`str | None`). `_layers` keeps the `ConfigError` of the load without the user file, so the message can't quote a personal value. `protected` and `protected_sources` stay until Task 5.

`form_fields` keeps a field whose parent is absent: `value` is `None` and `source` is `unset`. When the pack owns its workflow and doesn't write the field's `WORKFLOW_KEYS` block, `_field_index` marks it `readonly` ("this pack writes its own phases and has no `<block>` block; add one in config.yaml"), so `propose` refuses it as well.

- [ ] **Step 1: Write the failing tests** in `test_config_rows.py`:
  - `test_every_effective_key_is_a_field_or_a_row`: for both fixture packs and a pack with only gates, every leaf of the merged config outside the personal blocks. The same check on the fixture packs is `test_every_config_key_is_on_the_page` in `test_invariants.py`.
  - `test_an_undecided_key_is_in_other_settings` (Review Focus 3): `ci.pol_s` is there with `decided: False`, and that section is last.
  - `test_an_unset_locked_key_has_a_row`: `state` is `unset`; an entry with `*` gives none.
  - `test_no_personal_value_or_comment_is_sent` (Review Focus 1): sentinels in `hitl.notify`, `github.token`, a GitLab connection and a comment on each line are absent from the JSON of both responses; each key's row has `state: "hidden"` and no `value` or `block`.
  - `test_a_map_partly_from_the_user_file_is_hidden`, `test_a_reference_stays_as_written`.
  - `test_a_long_block_is_cut`: at most `BLOCK_MAX` bytes, and the last line says it was cut.
  - `test_a_pack_that_does_not_load_says_why` (Review Focus 2): `load_error` is set, and the file's own values are fields and rows.
  - `test_absent_parents_keep_their_fields`: the five `dashboard.agents.*` and `dashboard.backlog.*` fields of a pack with only gates; saving `dashboard.agents.idle_warn_min` writes a file that loads.
  - `test_route_mode_is_read_only_without_its_block`: with the exact reason, and `propose` raises `Refused`.
  - `test_no_row_can_be_saved`: `propose` raises `Refused` for every row key of the `python` fixture pack.
- [ ] **Step 2: Run them.** Expected: FAIL, no module `config_rows`.
- [ ] **Step 3: Implement.** `config_edit.py` may end this task longer only if Task 4's move is done first; otherwise move the group code now.
- [ ] **Step 4: Run** `PYTEST` on the new file and every `test_config_edit*.py`, then the gate and ruff. Expected: PASS.
- [ ] **Step 5: Commit** "Send every config key to the Settings page".

### Task 4: One group per host

**Files:** Create `agentflow/config_groups.py`, `agentflow/tests/test_config_groups.py`. Modify `agentflow/config_edit.py`, `agentflow/dashboard.py` (the `form_fields` call, same line count), `docs/specs/agentflow-settings-coverage.md` (Decision 2), the group assertions of `test_config_edit.py`.

**Interfaces — produces:** `GROUPS`, `USER_GROUPS`, `RESERVED_IDS`, `section_id`, `group_of` and `arrange`, moved from `config_edit.py` without the leading underscore, and:

```python
def by_host(sections: list[dict], hosts: Hosts) -> list[dict]: ...      # moves Issues and `issues.sync_lane`
def used(hosts: Hosts) -> frozenset[str]: ...                           # of "github", "azure", "gitlab"
```

`form_fields(path, *, boards=False, hosts=GITHUB_ONLY)`. Group ids in order: `host` (Hosts, CI), `github` (Issues, Vulnerabilities), `azure` (Azure Boards), `gitlab` (Issues), between `memory` and `dashboard`. `github_enterprise` counts as `github`, and `gitlab_enterprise` as `gitlab`. The three host groups are always returned; an empty one has a section with no fields or rows, so the page has somewhere to say why. The new sections of Task 2's table join their groups: Project in Runs, and Gates and proof with Guardrails and policy in a new group, `gates` ("Gates and guardrails"), after Runs.

- [ ] **Step 1: Write the failing tests** in `test_config_groups.py`, over GitHub, Azure DevOps, GitLab and GitHub with Azure Boards (Review Focus 4):
  - `test_no_key_is_listed_twice_or_lost`: the same set of keys for all four.
  - `test_each_host_has_its_own_group`: no `azure_boards.*` key outside `azure`; no `ci.*`, `forge.*` or `tracker.*` key in a host's group.
  - `test_issues_follow_the_tracker`: Issues is in `gitlab` on GitLab, else in `github`; `issues.sync_lane` is in Azure Boards when that is the tracker.
  - `test_used_groups`: `{github}`, `{azure}`, `{gitlab}`, `{github, azure}`, and both Enterprise kinds.
  - `test_section_ids_are_unchanged`: `ci`, `issues`, `vulnerabilities`, `azure-boards`.
  - `test_a_group_holds_at_most_30_fields`: for all four.
- [ ] **Step 2: Run them.** Expected: FAIL, no module `config_groups`.
- [ ] **Step 3: Move and extend.** Check `wc -l`: `config_edit.py` at most 1,615, `dashboard.py` at most 1,887.
- [ ] **Step 4: Run** `PYTEST` on the new file, every `test_config_edit*.py`, `test_config_rows.py` and `test_dashboard.py -k config`, then the gate and ruff. Expected: PASS.
- [ ] **Step 5: Commit** "Give each host its own Settings group".

### Task 5: The page

**Files:** Create `agentflow/dashboard_ui/settings_rows.js`, `agentflow/tests/test_dashboard_js_rows.py`. Modify `settings_page.js`, `dashboard.html` (the filter button and styles), `UI_SCRIPTS` in `dashboard.py` (before `settings_page.js`, on the same line), `config_edit.py`, and the Protected-page assertions of existing tests.

**Interfaces — produces:**
- `sectionRows(section)`: its valid rows, `[]` for anything else.
- `lockedRow(row)`: the node, as the prototype draws it: 🔒, label, reason, key, value or folded block, source, how to change it.
- `hostLine(group, hosts)`: the used or not-used sentence with its link to `#/settings/you/integrations`.
- `loadBanner(data)`: a node with `role="alert"`, or `null`.

What changes: rows sit under "Read-only here (n)". Search, *Set in this pack* and the counts include them. The **Read-only** filter joins the others. A group with `used: false` says "not used" in place of its count. `#/settings/repo/protected` opens the filter. `protectedRows` and `protectedNode` go, with `protected`, `protected_sources` and `PROTECTED` on the server. Copy follows the prototype word for word.

- [ ] **Step 1: Write the failing tests:** `test_a_row_is_drawn_as_text` (`<img onerror>` in a value, a label and a block), `test_each_row_state` (set, unset, hidden, undecided), `test_the_read_only_filter_lists_only_rows`, `test_search_finds_a_row_by_value_key_and_label` with hidden rows found by key and label only, `test_the_old_protected_address_opens_the_filter`, `test_counts_include_rows`, `test_an_unused_host_says_so`, `test_the_load_error_banner`, `test_a_reply_without_rows_still_draws` (Review Focus 5), `test_groups_still_collapse`.
- [ ] **Step 2: Run them.** Expected: FAIL, `settings_rows.js` is missing.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run** `PYTEST` on the new file, `test_dashboard_js.py -k settings`, `test_dashboard_js_ghe.py`, `test_config_rows.py` and every `test_config_edit*.py`, then the gate and ruff. Expected: PASS.
- [ ] **Step 5: Look at it.** Run `bin/agentflow dashboard` from the branch on a spare port and compare it with the prototype in light, dark and at 600 px. Stop only that process.
- [ ] **Step 6: Commit** "Show every config key on the Settings page".

### Task 6: Docs, review and version

**Files:** Modify `CLAUDE.md`, `ARCHITECTURES.md`, `docs/agentflow-playbook.md` (§14, §17), `docs/feature-map.md`, `docs/large-files.md` (recount), `docs/specs/agentflow-dashboard-settings-proposal.md` and `agentflow-invariant-checks.md` (fold the outcome in), `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`.

- [ ] **Step 1: Docs.** The `CLAUDE.md` rule names a `LOCKED` entry instead of a bare `_PROTECTED_KEYS` one, and drops the three gaps that no longer exist (protection passes silently, only the defaults are read, a field with no parent is dropped).
- [ ] **Step 2: Check the success criteria** of the spec one by one. For the first, compare `bin/agentflow config show --effective` with both responses for this repository.
- [ ] **Step 3: Review** the whole branch with the `security-auditor` agent, on what the two routes send and what `propose` accepts. Fix findings with a failing test first.
- [ ] **Step 4: Version.** Take the next number not on `main`, in `pyproject.toml` and `pack.py`, with its changelog entry.
- [ ] **Step 5: Run** `PYTEST` on `test_packaging.py`, `test_feature_map.py`, `test_dev_guards.py`, the gate, ruff and `bin/agentflow validate`. Expected: PASS, `0 warnings`.
- [ ] **Step 6: Commit** "Document settings coverage". Open the PR only when asked; CI runs the full suite.
