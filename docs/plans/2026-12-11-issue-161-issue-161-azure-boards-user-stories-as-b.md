# Azure Boards: user stories as Backlog cards, and import into backlog.yml (A7) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On an `azure_boards` tracker with `azure_boards.sync_tag` set, the Backlog's refresh shows the team's open
Boards work items as `issue:<N>` cards (lane, epic, blocked-by, taken elsewhere with owner/phase/stale), `agentflow
backlog import --from azure-boards` appends them to `backlog.yml` once, and `init`/`validate`/`doctor` set an Azure Repos
repository up (pipeline gates, `claim_ref: branch`, three doctor rows).

**Architecture:** A new pure module, `boards_sync.py`, holds every rule: the grammars, `quote`, the WIQL template, the
entry parser, the cached-claim check and the import plan. `tracker_azure.py` stays the only Boards module that calls
Azure (`read_cards`, `sync`, `status`, `issue_state`). `backlog.py` dispatches its existing sync, cache, card and start
code on the tracker, importing `tracker_azure` only inside the Boards branch. `detect.py` gains an Azure Pipelines
reader beside the GitHub workflow reader; `doctor.py` gains three rows.

**Tech Stack:** Python 3.12 stdlib + PyYAML (engine); pytest, `fake_ado.FakeAdo`, `fake_agent.py`; `board.js` (vanilla).

**Spec:** `docs/specs/agentflow-issue-161.md` (sections 1–11, contracts C1–C11, decisions D1–D18). Read it with the plan.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; `boards_sync.py` imports only the stdlib (`hashlib`, `re`,
  `unicodedata`, `dataclasses`, `typing`) and `agentflow.backlog_file` for `BacklogItem` (which imports no Azure,
  GitHub or `backlog` module). It never imports `config`, `backlog`, `tracker_azure` or `ado_http`.
- Every Azure call goes through `ado_http.request` and is one of spec C9's; api-version `7.1` (comments
  `7.1-preview.4`). Only `tracker_azure.py` and `doctor.py` make them; `test_only_these_modules_import_the_azure_client`'s
  list is unchanged.
- WIQL: only `quote()`d values are spliced, each after its grammar; a closed state name from a reply passes
  `type_problem` first. Never splice a pack value unquoted or unchecked.
- Nothing parsed from a reply becomes a path, argv element, URL the engine follows, or a WIQL value (except a checked,
  quoted closed state name). A work item id from the WIQL reply enters only a batch's `ids` list as an `int`.
- Messages (spec C8) carry no token, email address, reply body or WIQL string; `<reason>`/`<kind>` is an
  `ado_http.KINDS` word or a fixed text.
- A Boards sync failure keeps the last list, sets `Azure Boards not updated: <reason>` and never raises.
- GitHub unchanged: no `gh` argv change, no GitHub card key or text change, `agentflow/tests/fixtures/explain/*.txt`
  byte-identical. With Azure DevOps off, no Azure module is imported (`sys.modules`).
- New config keys are exactly the seven of spec §10, each a `_PROTECTED_KEYS` entry (D15), checked by `validate` only
  for an `azure_boards` tracker with Azure DevOps on (D16), with a `test_config_edit.py` case and a playbook §14 line.
- Version: the next minor past `main` (`3.69` expected) in `pyproject.toml` and `pack.ENGINE_VERSION`; `CHANGELOG.md`
  `Added` and `Changed` lines, the `Changed` one naming the `claim_ref` error.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task; no new `# noqa`/`# type: ignore`.
- Security overlay: `detect.py` and `init.py` are on `overlays.security.when_paths`, and Tasks 1, 3, 4, 6, 7, 11, 12 and
  14 build a query from pack values or read hostile replies and files. Plan and review them with
  `security-and-hardening` and the `security-auditor` agent.

Commit steps: inside an agentflow run the runner makes each task's commit with the message given; an agent never runs
`git commit`.

Test command prefix below: `uv run --no-project --with pyyaml --with pytest pytest` … `--import-mode=prepend -q`
(written `PYTEST <files>`).

## Decisions this plan pins (spec Assumption 2 and internal names)

- **REST pins (Assumption 2).** (a) The WIQL call is project-scoped with no team path segment: the
  `@CurrentIteration('[P]\T')` macro carries the team, and bare `@CurrentIteration` (team `""`) resolves to the
  project's default team. (b) Azure refuses `fields` together with `$expand` on the batch read too, so the items read
  sends `$expand: "Relations"` alone (all fields come back; cap `SYNC_REPLY_MAX`), and the linked-items read sends
  `fields` alone. (c) Create branch: `POST {org}/_apis/security/permissionevaluationbatch` (`project=False`), body
  `{"alwaysAllowAdministrators": false, "evaluations": [{"securityNamespaceId": "2e9eb7ed-3c0a-47d4-87c1-0ffdd275fd87",
  "token": "repoV2/<projectId>/<repoId>", "permissions": 16}]}` (Git Repositories namespace, `CreateBranch` = 16); the
  reply is `{"evaluations": [{"value": true|false}]}`; a token without the right scope gets 401 or 403 (`auth` or
  `policy`/`refused` kinds), which the row reads as `warn`. The fake encodes (b) (400 on `fields` + `$expand`) and (c).
- **The cache key (q2, answered A).** `_synced(cfg, state)` has no repository and no network, so it can't rebuild
  the query that was sent (its `@CurrentIteration('[P]\T')` project comes from `origin`, its closed states from a
  reply). The fingerprint therefore covers the pack's filter: `boards_sync.cache_key(policy)` =
  `fingerprint(wiql(policy, KEY_PROJECT, ()))` with `KEY_PROJECT = "project"`. `read_cards` returns it, and `_synced`
  computes it from `cfg.azure_boards`. A changed type, area, iteration, team or tag still drops the list at once (D18).
- **Doctor's types (q1, answered A).** With `azure_boards.types` left at its default (five names from three
  process templates, which no one project has all of), `ado boards` fails only when none of them is a type of the
  project; when the pack sets `types`, it fails naming the first missing one. The sync itself is unchanged: an unknown
  type's states read is `not_found`, so its items are dropped.
- **`pic["claims_on"]`.** Spec C4 names the new `_picture` bool `claims`, but `pic["claims"]` already holds the cached
  git claims (`_cached_claims`). The bool is `pic["claims_on"]` (`cfg.backlog.claims`); `pic["boards"]` is as specified.
- **Mirrored constants.** `boards_sync` can't import `backlog` (cycle through `config`), so it keeps
  `ISSUES_MAX = 100`, `REFS_MAX = 100`, `TITLE_MAX = 200`, `UNKNOWN_TRUNCATED` and `UNKNOWN_BAD` as copies; a test holds
  each equal to `backlog`'s.
- **Relation and web URLs.** `RELATION_URL` matches `https://<host>/…` and the caller passes
  `host = urlsplit(conn.origin).hostname` (never the test seam), so the fake writes relation URLs as
  `https://dev.azure.com/contoso/<project id>/_apis/wit/workItems/<M>`. `WEB_URL` also accepts the test seam's
  `http://127.0.0.1:<port>/` base (the form `ado_http.base_url` builds under `AGENTFLOW_TESTING=1`), so a cached card URL
  built under the seam survives `_synced`.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/boards_sync.py` (new, pure) | grammars, `quote`, WIQL, cache key, lanes, entries, cached claim, import plan | spec C1 plus `KEY_PROJECT`, `cache_key`, `ALL_ITEMS`, `WIQL_TOP`, the mirrored constants | `config` (grammars), `tracker_azure`, `backlog`, `backlog_import`, `doctor` |
| `agentflow/tracker_azure.py` | Boards reads: cards, sync with claims, a start's status, issue state | spec C2; `Item.predecessors`/`predecessor_bad`; `_call(..., limit=)` | `backlog` (lazily), `backlog_import` (lazily), `module_queue` via `tracker.for_repo` |
| `agentflow/claims_boards.py` | `age_s`, `is_stale`, `held_text` (pure) | spec C3; `held_text(number, claim) -> str` | `backlog`, its own `_held_text` |
| `agentflow/backlog.py` | sync dispatch, Boards cache check, cards, start refusals, `ab-<N>` | spec C4; `pic["boards"]`, `pic["claims_on"]` | `dashboard`, `flow` |
| `agentflow/module_queue.py` | `issue_of_module(boards=)`, Boards `issue_is_closed` texts | spec C4b | `backlog`, `queue` |
| `agentflow/backlog_import.py`, `flow.py` | `run_boards`, `--from azure-boards` | spec C5, C10 | `flow` |
| `agentflow/backlog_file.py` | `append_items` (one sha-checked edit of several items) | `append_items(path, items, expect_sha) -> str` | `backlog_import` |
| `agentflow/detect.py` | Azure Pipelines gates | spec C6 | `init` |
| `agentflow/init.py` | `backlog: {claim_ref: branch}` on Azure Repos | `pack_data(..., azure_repos=False)`, `render_pack(..., azure_repos=False)` | `flow` |
| `agentflow/doctor.py` | three rows | spec C7; `_ado_configs` returns `(guid, project_id, configs)` | `flow`, `init` |
| `agentflow/config.py`, `config_edit.py`, `defaults/config.yaml`, `integrations.py` | seven keys, D16, D4 error, `NOTE_NO_CARDS`, `UnbuiltTracker` trim | spec C11 | — |
| `agentflow/dashboard.py`, `dashboard_ui/board.js` | `sync_on`, Boards cards kept with GitHub off, Epic badge, claim lines | — | — |
| `agentflow/tests/fake_ado.py` | WIQL, `workitemsbatch`, `workitemtypes`, permission evaluation | below | Boards tests |

## Review Focus

1. **Boards cards with GitHub switched off.** A team on Azure Repos + Boards often has `github.enabled: false`; today
   `dashboard._board_hosts` drops every `issue` card and the issues note when GitHub is off. Boards cards must stay.
   Task 7 `test_boards_cards_shown_with_github_off`.
2. **An existing Azure pack trips the new `claim_ref` error** (claims on, `backlog` kind, `refs` default): runs and
   tests of A3–A6 must not break. Task 2 runs `test_azure_*_run.py`; `azure_fixture.setup`'s pack gains
   `backlog: {claim_ref: branch}` only if one of them fails on the new error.
3. **A work item reply where `fields` is not an object, `id` is a bool or a string, `relations` holds 201 rows, or the
   batch repeats an id**: dropped entry or `UNKNOWN_BAD`, never a crash or a wrong card. Task 4
   `test_entries_odd_replies_dropped`.
4. **A cached `backlog_state.json` edited by hand** (a Boards URL of another host path, `epic: "yes"`, a `claim` whose
   `run` is `../../x`, a `by` with an email): `_synced` repairs each to a safe value. Task 7
   `test_synced_boards_hostile_cache`.
5. **The tag changes case or spacing between the pack and the item** (`AgentFlow:In-Progress`): the card is taken and
   `_taken_now` refuses with claims off. Task 4 `test_entries_in_progress_tag_folded`, Task 8
   `test_taken_now_tag_folded_claims_off`.

---

### Task 1: `boards_sync` grammars and `quote`

**Files:**
- Create: `agentflow/boards_sync.py`
- Test: `agentflow/tests/test_boards_sync.py`

**Interfaces:**
- Consumes: none.
- Produces: `PREDECESSORS_MAX = 200`, `LANES_MAX = 50`, `TYPES_MAX = 20`, `TYPE_MAX = 128`, `PATH_LEVELS_MAX = 14`,
  `NAME_MAX = 64`, `SEGMENT_MAX = 255`, `TAG_MAX = 100`, `NAME_FORBIDDEN`, `ALL_ITEMS = "*"`,
  `name_problem(value, *, limit=NAME_MAX) -> str | None`, `path_problem(value) -> str | None`,
  `tag_problem(value) -> str | None`, `type_problem(value) -> str | None`, `quote(value: str) -> str`,
  `query_error(key: str, why: str) -> ValueError` (C8's `azure_boards.<key> cannot be used in a query: <why>`).

The `<why>` texts (pin them in the tests): `is not text`; `must be 1 to {limit} characters`; `holds a control
character`; `holds {char!r}, which Azure does not allow in a name`; `is '.' or '..', or starts or ends with a space`;
`has an empty level`; `has more than 14 levels`; for a tag, `must be text of at most 100 characters with no ';', no
control character and no leading or trailing space` (A6's text).

- [x] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("bad, why", [
    (3, "is not text"), ("", "must be 1 to 64 characters"), ("x" * 65, "must be 1 to 64 characters"),
    ("a\nb", "holds a control character"), ("a\x00", "holds a control character"),
    ("Team'", "holds \"'\", which Azure does not allow in a name"), ("T]", "holds ']', which Azure does not allow in a name"),
    ("a\\b", "holds '\\\\', which Azure does not allow in a name"), ("..", "is '.' or '..', or starts or ends with a space"),
    (" T", "is '.' or '..', or starts or ends with a space")])
def test_name_problem(bad, why): assert name_problem(bad) == why
def test_name_ok(): assert name_problem("Platform Team") is None and name_problem("Ünïcode-ok_1") is None
@pytest.mark.parametrize("bad, why", [("\\Fabrikam", "has an empty level"), ("Fabrikam\\", "has an empty level"),
    ("A\\\\B", "has an empty level"), ("\\".join(["a"] * 15), "has more than 14 levels"),
    ("Fab\\..", "is '.' or '..', or starts or ends with a space"), ("Fab\\x'y", "holds \"'\", which Azure does not allow in a name")])
def test_path_problem(bad, why): assert path_problem(bad) == why
def test_path_ok(): assert path_problem("Fabrikam\\Platform\\Sprint 12") is None
def test_tag_problem_shares_a6_grammar():
    for ok in ("", "agentflow", "team: x"): assert tag_problem(ok) is None
    for bad in ("a;b", " lead", "x" * 101, "t\tab", 3): assert tag_problem(bad) is not None
def test_type_problem():
    assert type_problem("User Story") is None and type_problem("It's") is None  # quote handles "'"
    for bad in ("", "x" * 129, "a\rb", None): assert type_problem(bad) is not None
def test_quote_doubles_single_quotes(): assert quote("O'Brien''s") == "'O''Brien''''s'"
def test_quote_refuses_control(): 
    for bad in ("a\nb", "a\x00", "a b"): pytest.raises(ValueError, quote, bad)
def test_query_error_text(): assert str(query_error("team", "has an empty level")) == "azure_boards.team cannot be used in a query: has an empty level"
def test_config_tag_ok_uses_tag_problem():  # one grammar: config.boards_tag_ok(v) == (tag_problem(v) is None)
    for v in ("", "agentflow", "a;b", " x", 5): assert config.boards_tag_ok(v) == (tag_problem(v) is None)
```

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_boards_sync.py` → FAIL (`ModuleNotFoundError`).

- [x] **Step 3: Implement in `agentflow/boards_sync.py`**

Module docstring: pure; reads no file, clock or network; never raises except `quote`/`wiql`'s `ValueError`. A control
character is any `unicodedata.category(c)` starting with `C` or a ` `/` ` line separator. `name_problem` checks
in the order of the `<why>` list above. `path_problem` splits on `\`, checks the level count, then each segment with
`name_problem(segment, limit=SEGMENT_MAX)` (an empty segment is `has an empty level`). `tag_problem` moves A6's rule
from `config.boards_tag_ok` (which becomes `return boards_sync.tag_problem(value) is None`, keeping its name and callers).

- [x] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_config.py -k boards` → PASS. Ruff.

- [x] **Step 5: Commit** — `git commit -m "Add the pure Azure Boards query grammars"`

**Depends on:** none

---

### Task 2: The seven `azure_boards` keys, D16, the `claim_ref` error and the Boards note

**Files:**
- Modify: `agentflow/config.py` (`AzureBoardsPolicy` :502, `_boards_policy` :1847, `integrations` :3903, `boards_keys` :3954)
- Modify: `agentflow/defaults/config.yaml:163-164`, `agentflow/config_edit.py:78-80` (`_PROTECTED_KEYS`) and the `backlog.claim_ref` help text (:293)
- Modify: `agentflow/integrations.py:75` (`NOTE_NO_CARDS`)
- Modify: `docs/agentflow-playbook.md` §14 (seven lines after the `azure_boards.complete_on_merge` line; the `backlog.claim_ref` line)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_integrations.py`

**Interfaces:**
- Consumes: Task 1's grammars.
- Produces: spec C11's seven `AzureBoardsPolicy` fields; `cfg.azure_boards.sync_tag` etc.

Exact `validate` texts (key → message; each only with tracker `azure_boards` and `cfg.switches.azure_devops`):
- `azure_boards.area_path`, `.team`, `.iteration`: `cannot be used in a query: <why>` (iteration: `"@CurrentIteration"` passes).
- `azure_boards.types`: `must be a list of 1 to 20 distinct names, each 1 to 128 characters with no control character`.
- `azure_boards.sync_tag`: `must be "", "*" or a tag: text of at most 100 characters with no ';', no control character
  and no leading or trailing space`; equal to `in_progress_tag` (folded): `must differ from azure_boards.in_progress_tag,
  or every synced work item would read as taken`.
- `azure_boards.type_lanes` / `.tag_lanes` (not a mapping, more than 50, or a non-str lane): `must be a mapping of at most
  50 work item type names to lane names` / `… tags to lane names`; a bad key: error on `azure_boards.type_lanes.<name>`
  `a work item type name of 1 to 128 characters with no control character` / `azure_boards.tag_lanes.<name>` the tag
  text; with `sync_tag` set, a lane the pack lacks: warning `'<lane>' is not a lane of this pack, so work items of type
  '<name>' use issues.sync_lane` / `… so work items tagged '<name>' use issues.sync_lane`.
- With `sync_tag` set: `issues.sync_lane` not a lane → today's `issue_sync` error text; no `module_lane` → warning on
  `azure_boards.sync_tag`: `dashboard.backlog.module_lane is not set, so a synced work item starts a plain --issue run; a
  lane that needs a module will not work`; a target lane equal to the module lane in a `capability_map` pack without
  `module_row` → error on `azure_boards.sync_tag`: `a synced work item in the module_lane '<lane>' adds a row to the
  capability map, which needs dashboard.backlog.module_row`.
- `backlog.claim_ref` (D4: forge `azure_repos`, Azure DevOps on, `backlog.claims`, `work_source.kind(cfg) == "backlog"`,
  `claim_ref != "branch"`): `must be branch on an Azure Repos forge: Azure Repos is not known to keep
  refs/agentflow/claims over git (proposal §7b)`.
- `NOTE_NO_CARDS` = `GitHub issue cards are not synced here: this repository's tracker is Azure Boards; set
  azure_boards.sync_tag to sync work items.`

- [x] **Step 1: Write the failing tests** (use the existing `_validated(tmp_cfg, patch)`/`_integration_issues` helpers;
  a Boards tracker is `{"tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam"}}` with the Azure
  switch on, as A6's `boards` tests set it)

```python
def test_boards_new_defaults_load():
    p = cfg.azure_boards
    assert (p.area_path, p.team, p.iteration, p.sync_tag) == ("", "", "", "")
    assert p.types == ("User Story", "Product Backlog Item", "Requirement", "Issue", "Bug")
    assert p.type_lanes == {"Bug": "bug"} and p.tag_lanes == {}
def test_boards_wrong_types_load_as_defaults(): ...   # area_path: 3, types: "Bug", type_lanes: [1] -> defaults
@pytest.mark.parametrize("key, value", [("area_path", "Fab\\"), ("team", "T]"), ("iteration", "a'\\b"),
    ("types", []), ("types", ["Bug", "bug"]), ("types", [f"t{i}" for i in range(21)]), ("sync_tag", "a;b"),
    ("type_lanes", {"x" * 129: "bug"}), ("tag_lanes", {f"t{i}": "bug" for i in range(51)})])
def test_boards_key_invalid(key, value): ...           # exactly one error naming azure_boards.<key>[.<name>], text above
def test_sync_tag_equal_to_in_progress_tag_folded(): ... # "AgentFlow:In-Progress" -> the "must differ" error
def test_sync_tag_set_checks_lanes_and_module_lane(): ... # missing lane warning, module_lane warning, sync_lane error
def test_boards_keys_unchecked_with_azure_off(): ...    # every bad value above, switch off -> no azure_boards.* issue (D16)
def test_boards_keys_unchecked_on_github_tracker(): ...
def test_claim_ref_error_only_in_d4_case(): ...         # each of the five conditions false in turn -> no error
def test_note_no_cards_names_sync_tag(): ...            # issues.sync_label set on Boards -> the new NOTE_NO_CARDS
```

`test_config_edit.py`: extend `test_azure_boards_keys_are_protected` with the seven keys, and
`test_playbook_lists_the_azure_boards_keys` with their names. `test_integrations.py`: the asserted `NOTE_NO_CARDS`
text (an allowed assertion edit).

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_integrations.py -k "boards or azure or claim_ref or note"` → FAIL.

- [x] **Step 3: Implement**

`AzureBoardsPolicy` gains C11's fields (`types` a tuple; `type_lanes`/`tag_lanes` dicts via `field(default_factory=…)`;
the dataclass stays frozen, so it needs `eq=True, frozen=True` with `dict` fields excluded from hashing:
`field(default_factory=..., hash=False)`). `_boards_policy` loads each leniently (wrong type → default; a mapping whose
keys or values are not all `str` → default). `boards_keys` reads the raw merged block and is called from
`integrations()` only when `cfg.switches.azure_devops` (D16); the D4 check sits in `integrations()` beside it
(`from agentflow import work_source` inside the method). `defaults/config.yaml` lines with comments: `area_path: ""`,
`team: ""`, `iteration: ""`, `types: [User Story, Product Backlog Item, Requirement, Issue, Bug]`, `sync_tag: ""`,
`type_lanes: {Bug: bug}`, `tag_lanes: {}`. `backlog.claim_ref`'s help text and §14 line gain "must be `branch` on an
Azure Repos forge". `validate` makes no network call.

- [x] **Step 4: Run to verify they pass** — same command → PASS; then `PYTEST agentflow/tests/test_azure_repos_run.py agentflow/tests/test_azure_boards_run.py agentflow/tests/test_azure_merge_run.py` → PASS (Review Focus 2); `bin/agentflow validate` → `0 warnings`. Ruff.

- [x] **Step 5: Commit** — `git commit -m "Add the seven azure_boards sync keys and the claim_ref check on Azure Repos"`

**Depends on:** Task 1

---

### Task 3: The WIQL, its cache key and the lane rule

**Files:**
- Modify: `agentflow/boards_sync.py`
- Test: `agentflow/tests/test_boards_sync.py`

**Interfaces:**
- Consumes: Task 1, Task 2's `AzureBoardsPolicy`.
- Produces: `wiql(policy, project: str, closed_states: Sequence[str]) -> str`, `fingerprint(query: str) -> str`,
  `KEY_PROJECT = "project"`, `cache_key(policy) -> str` (= `fingerprint(wiql(policy, KEY_PROJECT, ()))`; `""` when
  `wiql` raises), `WIQL_TOP = 101` (`ISSUES_MAX + 1`), `lane_of(policy, issues_policy, lanes: Sequence[str], kind: str,
  tags: Sequence[str]) -> str | None`, `fold(text) -> str` (NFC casefold).

- [x] **Step 1: Write the failing tests**

A test-local tokenizer: split the query on string literals (`'…'` with `''` inside) and whitespace; the tokens
outside literals must equal the template's for that option set, whatever the values.

```python
def test_wiql_minimal():
    q = wiql(policy(types=("User Story", "Bug"), sync_tag="*"), "Fabrikam", ())
    assert q == ("SELECT [System.Id] FROM WorkItems WHERE [System.TeamProject] = @project "
                 "AND [System.WorkItemType] IN ('User Story', 'Bug') "
                 "ORDER BY [Microsoft.VSTS.Common.StackRank], [System.Id]")
def test_wiql_every_line():  # area, iteration path, tag, closed states: section 2's lines in its order, one space-joined line
    q = wiql(policy(area_path="Fabrikam\\Platform", iteration="Fabrikam\\Sprint 12", sync_tag="agentflow"), "Fabrikam", ["Closed", "Removed"])
    assert "AND [System.State] NOT IN ('Closed', 'Removed') AND [System.AreaPath] UNDER 'Fabrikam\\Platform' AND [System.IterationPath] UNDER 'Fabrikam\\Sprint 12' AND [System.Tags] CONTAINS 'agentflow' ORDER BY" in q
def test_wiql_current_iteration_with_and_without_team():
    assert "[System.IterationPath] = @CurrentIteration('[Fabrikam]\\Platform Team')" in wiql(policy(iteration="@CurrentIteration", team="Platform Team"), "Fabrikam", ())
    assert "[System.IterationPath] = @CurrentIteration ORDER" in wiql(policy(iteration="@CurrentIteration"), "Fabrikam", ())
@pytest.mark.parametrize("closed, line", [((), None), (["Done", "done", "Bad\n", "x" * 129, "It's"], "NOT IN ('Done', 'It''s')")])
def test_wiql_closed_states_checked_deduped(closed, line): ...
@pytest.mark.parametrize("field, value", [("area_path", "a'\\b"), ("area_path", "a\nb"), ("iteration", "x]"), ("team", "T'"),
    ("team", "--"), ("sync_tag", "a;b"), ("types", ("Bug\n",))])
def test_wiql_hostile_pack_values_refused(field, value):  # ValueError, C8 text naming azure_boards.<field>; nothing built
    with pytest.raises(ValueError, match=rf"^azure_boards\.{field} cannot be used in a query: "): wiql(policy(**{field: value}), "Fabrikam", ())
@pytest.mark.parametrize("value", ["') OR 1=1 --", "x'' OR ''='", "/* c */", "@project", "Ａ＇Ｂ", "x' ORDER BY [System.Id]"])
def test_wiql_values_stay_inside_one_literal(value):  # as a type and as the tag (where its grammar allows): tokens unchanged
    ...
def test_wiql_project_checked_for_team_form(): pytest.raises(ValueError, wiql, policy(iteration="@CurrentIteration", team="T"), "Fab]", ())
def test_fingerprint(): assert fingerprint("q") == "boards:" + hashlib.sha256(b"q").hexdigest()[:16]
def test_cache_key_follows_filter_not_project():
    assert cache_key(policy(sync_tag="a")) != cache_key(policy(sync_tag="b")) and cache_key(policy(team="T", iteration="@CurrentIteration")) != ""
def test_lane_of_order():  # tag_lanes (pack order, folded) > type_lanes (folded) > issues.sync_lane; missing lanes skipped
    p = policy(tag_lanes={"ui": "design", "hotfix": "bug"}, type_lanes={"Bug": "bug"})
    assert lane_of(p, issues(sync_lane="feature"), ["feature", "bug"], "user story", ["HotFix"]) == "bug"
    assert lane_of(p, issues(sync_lane="feature"), ["feature", "bug"], "BUG", []) == "bug"
    assert lane_of(p, issues(sync_lane="feature"), ["feature"], "Bug", ["ui"]) == "feature"
    assert lane_of(p, issues(sync_lane="gone"), ["feature"], "Task", []) is None
```

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_boards_sync.py` → FAIL.

- [x] **Step 3: Implement** `wiql` per spec section 2 (lines joined with one space; checks in the order types, area_path,
  iteration, team (only for the team form, plus `name_problem(project)` there), sync_tag; each failure
  `query_error(<key>, why)`; `type_problem`-failing or duplicate (folded) closed states silently dropped, the rest in the
  given order); `quote` on every spliced value.

- [x] **Step 4: Run to verify they pass** — same command → PASS. Ruff.

- [x] **Step 5: Commit** — `git commit -m "Build the Azure Boards WIQL from checked, quoted pack values"`

**Depends on:** Task 1, Task 2

---

### Task 4: Entries, linked items, URLs and the cached claim

**Files:**
- Modify: `agentflow/boards_sync.py`
- Test: `agentflow/tests/test_boards_sync.py`

**Interfaces:**
- Consumes: Task 3's `lane_of`, `fold`.
- Produces: `WEB_URL`, `RELATION_URL`, `UNKNOWN_CLAIM`, `ISSUES_MAX`, `REFS_MAX`, `TITLE_MAX`, `UNKNOWN_TRUNCATED`,
  `UNKNOWN_BAD` (mirrors), `PREDECESSOR = "System.LinkTypes.Dependency-Reverse"`, `SUCCESSOR =
  "System.LinkTypes.Dependency-Forward"`, `CLOSED_CATEGORIES = ("Completed", "Removed")`,
  `relation_number(url: object, host: str) -> str | None`, `linked_outside(reply, wanted, host) -> list[str]`,
  `entries(policy, issues_policy, lanes, reply, wanted, categories, others, host, web_url) -> list[dict]`,
  `cached_claim(value: object) -> dict` — all as spec C1.

`WEB_URL = re.compile(r"(?:https://[A-Za-z0-9.-]{1,253}|http://127\.0\.0\.1:[0-9]{1,5})/(?:[^/\s?#]{1,255}/){1,2}_workitems/edit/([1-9][0-9]{0,9})")`;
`RELATION_URL = re.compile(r"https://([A-Za-z0-9.-]{1,253})/(?:[^/\s?#]{1,255}/){0,3}_apis/wit/(?i:workitems)/([1-9][0-9]{0,9})")`
(fullmatch; the host group compared case-insensitively to `host`).

Rules the tests pin: `reply` is `{"value": [item | None, …]}`; an item needs `id` an `int` (not bool) whose `str` is in
`wanted` and not seen before, and `fields` a dict; its type's folded name must be in `categories` and its state's
category not in `CLOSED_CATEGORIES`, else it is dropped. Relations: a `PREDECESSOR`/`SUCCESSOR` row whose `url` fails
`relation_number` makes that entry `UNKNOWN_BAD`; more than `REFS_MAX` dependency rows is `UNKNOWN_TRUNCATED` (the first
`REFS_MAX` kept); a linked number in the list takes its state from that item's category, else from `others`, else the
entry is `UNKNOWN_BAD`. `deps_complete` is `deps_note == ""`. `url` is `web_url(number)`, `""` when it raises.

- [x] **Step 1: Write the failing tests** (a helper `item(n, kind="User Story", state="New", tags="", title="T", rel=())`
  builds one reply row; `CATS = {"user story": {"new": "Proposed", "closed": "Completed", "removed": "Removed"}, "bug": {...}, "epic": {...}}`)

```python
def test_entries_shape_and_order():
    got = entries(P, I, ["feature", "bug"], {"value": [item(7), item(5, kind="Bug")]}, ["5", "7"], CATS, {}, HOST, lambda n: f"https://x/p/_workitems/edit/{n}")
    assert [e["number"] for e in got] == ["5", "7"] and set(got[0]) == {"number", "title", "lane", "in_progress", "url",
        "blocked_by", "blocks", "deps_complete", "deps_note", "epic", "claim"} and got[0]["lane"] == "bug" and got[1]["claim"] is None
def test_entries_odd_replies_dropped():  # None item, id True, id "5", duplicate, id not wanted, fields not a dict, non-list value
    ...
def test_entries_closed_or_unknown_type_dropped(): ...
def test_entries_in_progress_tag_folded(): ...   # tags "Other; AgentFlow:In-Progress" -> in_progress True
def test_entries_epic_types_folded(): ...         # kind "epic" -> epic True, still a card
def test_entries_predecessor_in_list_and_outside():
    # 5 <- 7 (in the list, state New -> open); 5 <- 9 (others {"9": "closed"}) -> blocked_by [{7 open}, {9 closed}], deps_complete
def test_entries_relation_other_host_is_unknown_bad(): ...
def test_entries_unparseable_relation_is_unknown_bad(): ...
def test_entries_more_than_refs_max_is_truncated(): ...
def test_entries_linked_past_cap_is_unknown_bad(): ...  # M not in list and not in others
def test_entries_title_cleaned(): ...             # "<b>x</b>\n\x07y" + 300 chars -> printable, one line, 200 chars
def test_entries_url_empty_when_web_url_raises(): ...
def test_linked_outside_first_seen_dedup_uncut(): ...  # 250 distinct -> 250, in reply order, none of `wanted`
def test_cached_claim():
    ok = {"by": "Dana Lee", "run": "20261211-1624-feature-x", "phase": "build", "updated": "2026-12-11 14:20 UTC"}
    assert cached_claim(ok) == ok and cached_claim(dict(UNKNOWN_CLAIM)) == UNKNOWN_CLAIM
    for bad in (None, [], {**ok, "run": "../../x"}, {**ok, "by": "a@b.c"}, {**ok, "extra": 1}, {**ok, "phase": "Build!"}, {**ok, "updated": "yesterday"}):
        assert cached_claim(bad) == UNKNOWN_CLAIM and cached_claim(bad) is not UNKNOWN_CLAIM
def test_mirrored_constants_match_backlog():
    assert (ISSUES_MAX, REFS_MAX, TITLE_MAX, UNKNOWN_TRUNCATED, UNKNOWN_BAD) == (backlog.ISSUES_MAX, backlog.REFS_MAX, backlog.TITLE_MAX, backlog.UNKNOWN_TRUNCATED, backlog.UNKNOWN_BAD)
```

`cached_claim`'s grammar: `run` `""` or `claims_boards.CLAIM_LINE`'s run group (repeat the pattern here as `_RUN`; a test
holds them equal); `phase` `unknown` or `[a-z][a-z0-9_-]{0,39}`; `updated` `""`, `unknown` or `\d{4}-\d{2}-\d{2}
\d{2}:\d{2} UTC`; `by` 1 to 100 printable characters with no `@`, or `unknown`.

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_boards_sync.py` → FAIL.

- [x] **Step 3: Implement** per spec section 3 and the rules above; never raise (every reply access guarded by type checks).

- [x] **Step 4: Run to verify they pass** — same command → PASS. Ruff.

- [x] **Step 5: Commit** — `git commit -m "Parse Azure Boards work items into Backlog entries"`

**Depends on:** Task 3

---

### Task 5: `claims_boards.age_s`, `is_stale` and `held_text`

**Files:**
- Modify: `agentflow/claims_boards.py` (beside `position`, :206; `_held_text` :288 calls `held_text`)
- Test: `agentflow/tests/test_claims_boards.py`

**Interfaces:**
- Consumes: none.
- Produces: spec C3's `age_s(updated, now) -> float | None`, `is_stale(updated, stale_h, now) -> bool`;
  `held_text(number: str, claim: Mapping[str, str]) -> str` — A6's two start-refusal texts from a claim dict
  (`by == "unknown"` and `run == ""` → the unknown-owner text, else the held text with `by`, `run`, `phase`, `updated`).

- [x] **Step 1: Write the failing tests**

```python
NOW = datetime(2026, 12, 11, 15, 20, tzinfo=UTC)
def test_age_s(): assert age_s("2026-12-11 14:20 UTC", NOW) == 3600.0
def test_age_s_naive_now_is_utc(): assert age_s("2026-12-11 14:20 UTC", NOW.replace(tzinfo=None)) == 3600.0
@pytest.mark.parametrize("bad", [UNKNOWN, "", None, 5, "2026-12-11T14:20Z", "2026-13-40 99:99 UTC"])
def test_age_s_none(bad): assert age_s(bad, NOW) is None
def test_is_stale_boundary():
    assert not is_stale("2026-12-11 14:20 UTC", 1, NOW) and is_stale("2026-12-11 14:19 UTC", 1, NOW)
    assert not is_stale(UNKNOWN, 0, NOW) and not is_stale("2026-12-12 14:20 UTC", 1, NOW)  # future: negative age
def test_held_text_matches_take_refusal():  # the same text take() raises for the same comment
    ...
```

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_claims_boards.py` → FAIL.
- [x] **Step 3: Implement** (pure; `datetime.strptime(updated, "%Y-%m-%d %H:%M UTC")` in a `try`; `_held_text(tr, number)` becomes `held_text(number, {...})` from the `Progress`, or `UNKNOWN_CLAIM`-shaped dict when none).
- [x] **Step 4: Run to verify they pass** — same command, plus `PYTEST agentflow/tests/test_azure_boards_run.py -k refuse` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Read a Boards claim's age and staleness from its updated text"`

**Depends on:** none

---

### Task 6: `tracker_azure` card reads, the sync, a start's status and the issue state

**Files:**
- Modify: `agentflow/tracker_azure.py` (`Item` :56, `_item` :141, `_call` :196, new methods after `comments` :379, `sync` after `for_config` :467)
- Modify: `agentflow/integrations.py:343-362` (`UnbuiltTracker`: `issue_state` removed, docstring says A7 implements the
  reads and no Boards caller reaches `open_issues`/`issue_status_facts`)
- Modify: `agentflow/tests/fake_ado.py` (`BoardsState`: WIQL and batch routes)
- Test: `agentflow/tests/test_tracker_azure.py`, `agentflow/tests/test_fake_ado.py`, `agentflow/tests/test_integrations.py` (:131-141, `issue_state` joins the `gone` list)

**Interfaces:**
- Consumes: Task 4 (`entries`, `linked_outside`, `relation_number`, `cached_claim`, `UNKNOWN_CLAIM`), Task 5, Task 3
  (`wiql`, `cache_key`, `WIQL_TOP`).
- Produces: spec C2: `SYNC_REPLY_MAX`, `Status`, `AzureTracker.issue_state(repo, number) -> dict`,
  `AzureTracker.status(number) -> Status`, `AzureTracker.read_cards() -> tuple[list[dict], str, str]`,
  `sync(cfg, repo) -> tuple[list[dict], str, str]`; `Item.predecessors: tuple[str, ...] = ()`,
  `Item.predecessor_bad: bool = False`; `AzureTracker._call(..., limit: int = ado_http.REPLY_MAX)`.
- Produces (tests): `BoardsState.wiql_ids: list[int] | None = None` (None: every item in insertion order),
  `BoardsState.queries: list[str]` (each WIQL text), `BoardsState.batches: list[dict]` (each batch body); routes
  `POST wit/wiql` (honours `$top`; reply `{"workItems": [{"id": n}]}`) and `POST wit/workitemsbatch` (400 when both
  `fields` and `$expand` are sent; `null` for an unknown id; with `fields`, only those fields), and the relation
  helper `fake_ado.relation(rel: str, number: int) -> dict` (`https://dev.azure.com/contoso/<PROJECT_ID>/_apis/wit/workItems/<n>`).

Rules: `read_cards` raises `ValueError` (D2's `set azure_boards.sync_tag to a tag, or "*", to choose what to import`)
when `sync_tag == ""`, then calls `wiql(policy, project, ())` once to check the grammar before any request, then reads
each type's states (`_states`; an `AdoError` of kind `not_found`/`refused` leaves the type out, any other kind
raises), then sends the real query with `$top` `WIQL_TOP`, keeps the first `ISSUES_MAX` checked, distinct ids, reads
the batch (`limit=SYNC_REPLY_MAX`), reads at most `PREDECESSORS_MAX` linked ids outside the list in one batch (their
types' states through `_states` too; a failed batch leaves `others` empty) and returns `(entries, cache_key(policy),
note)`. `host` is `urlsplit(conn.origin).hostname`. `sync` adds section 4's claims (claims on only; comments of the
`in_progress` entries; a failed read → `dict(UNKNOWN_CLAIM)` and counted) and joins the notes `"; "` (capped, comments).
`status` follows C2 (`blocked_by` from `Item.predecessors`, `REFS_MAX` read, `UNKNOWN_TRUNCATED`/`UNKNOWN_BAD`).
`issue_state` is `{"state": "CLOSED"|"OPEN"}`; a type whose states can't be read raises `AdoError("refused")`.

- [x] **Step 1: Write the failing tests** (the existing `test_tracker_azure.py` fixtures: a `FakeAdo`, `azure_fixture.setup`, a Boards pack with `sync_tag: "*"`)

```python
def test_read_cards_one_query_one_batch(tr, boards):
    boards.add_item(5, kind="Bug"); boards.add_item(7)
    cards, key, note = tr.read_cards()
    assert [c["number"] for c in cards] == ["5", "7"] and key.startswith("boards:") and note == ""
    assert len(boards.queries) == 1 and boards.batches[0] == {"ids": [5, 7], "$expand": "Relations", "errorPolicy": "Omit"}
def test_read_cards_caps_at_100_with_note(tr, boards): ...  # 101 ids -> 100 entries, "only the first 100 work items are shown"; tagged: " tagged 'agentflow'"
def test_read_cards_query_holds_closed_states(tr, boards): ...  # "NOT IN ('Resolved', 'Closed')" absent Resolved? -> only Completed/Removed: "('Closed')"
def test_read_cards_refuses_bad_grammar_before_any_request(tr, ado): ...  # team "T]" -> ValueError C8 text, ado.requests == []
def test_read_cards_refuses_empty_sync_tag(tr, ado): ...
def test_read_cards_linked_outside_in_one_fields_batch(tr, boards): ...  # 5 <- 9 (not synced, Closed) -> second batch has "fields", blocked_by [{9 closed}]
def test_read_cards_linked_batch_fails_is_unknown_bad(tr, boards): ...
def test_read_cards_unknown_type_dropped(tr, boards): ...   # an item of type "Task" (no states route) dropped, no raise
def test_read_cards_5xx_raises(tr, boards): ...             # boards.fail("POST", "wit/wiql", 503) -> AdoError("server")
def test_sync_reads_progress_claims(flow, boards): ...      # tagged item with a progress comment -> claim {by, run, phase, updated}
def test_sync_unknown_owner_and_failed_comment(flow, boards): ...  # no comment -> UNKNOWN_CLAIM; comments 503 -> UNKNOWN_CLAIM + "the progress of 1 taken work items could not be read"
def test_sync_claims_off_reads_no_comment(flow, boards): ...
def test_status_closed_tags_and_predecessors(tr, boards): ...
def test_status_more_than_refs_max_truncated(tr, boards): ...
def test_status_bad_predecessor_url(tr, boards): ...        # predecessor_bad -> UNKNOWN_BAD
def test_item_predecessors_parsed_with_defaults(): ...      # Item(...) with A6's seven args still builds
def test_issue_state_open_closed(tr, boards): ...
def test_no_sentinel_in_state_after_sync(flow, boards): ... # fake_ado.leaks over the state dir is False
```

`test_fake_ado.py`: `test_wiql_records_query_and_honours_top`, `test_batch_refuses_fields_with_expand`,
`test_batch_null_for_unknown_id`, `test_batch_fields_only`.

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_tracker_azure.py agentflow/tests/test_fake_ado.py agentflow/tests/test_integrations.py` → FAIL.
- [x] **Step 3: Implement** per the rules above; `boards_sync` is imported at module top (pure). No new Azure call beyond C9.
- [x] **Step 4: Run to verify they pass** — same command, plus `PYTEST agentflow/tests/test_azure_boards_run.py agentflow/tests/test_host_seams.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Read Azure Boards work items for the Backlog and a start's fresh check"`

**Depends on:** Task 4, Task 5

---

### Task 7: The Backlog's Boards sync, cache and cards

**Files:**
- Modify: `agentflow/backlog.py` (constants near :80-:99; `sync_issues` :599; `_synced` :625; `_picture` :970; `_issue_blocker` :753; `_module_issue` :1021; `snapshot`'s issue loop :1171 and `issues_note` :1227)
- Modify: `agentflow/dashboard.py` (`_refresh` :814, `_board_hosts` :786, the issue-card remove refusal :1390)
- Test: `agentflow/tests/test_backlog_boards.py` (new), `agentflow/tests/test_backlog.py` (GitHub unchanged)

**Interfaces:**
- Consumes: Task 6 (`tracker_azure.sync`), Task 4 (`WEB_URL`, `cached_claim`), Task 3 (`cache_key`), Task 5 (`age_s`, `is_stale`).
- Produces: spec C4: `TAKEN_BOARDS`, `ISSUE_RESPONSIBILITY_BOARDS`, `sync_on(cfg) -> bool`, `ref_text(cfg, number) -> str`,
  `issue_module(cfg, number) -> str`; `pic["boards"]`, `pic["claims_on"]`; private `_ref(number, pic) -> str` and
  `_module_of(number, pic) -> str` (the `pic` forms of `ref_text`/`issue_module`).

Card rules: a Boards card's label is `AB#N · <title>` (`AB#N` when the title is empty), `blocks` labels `AB#M`, keys as
today; it carries `epic`; when taken with claims on, `by`, `run`, `phase`, `updated`, `age_s` (rounded) and `stale`,
`status` `taken` and `note` C8's held text (`taken by <by>: run <run>, phase <phase>, updated <updated>` + `, stale`) or
unknown-owner text; with claims off, `note` `TAKEN_BOARDS`. `issues_note` is shown when `sync_on(cfg)`. In
`dashboard.py`: `_refresh` asks `sync_on`; `_board_hosts` drops `issue` cards and `issues_note` with GitHub off only when
`cfg.hosts.tracker != "azure_boards"`; the remove refusal on Boards reads `AB#N leaves Backlog when it is closed on
Azure Boards` (`*`) or `AB#N leaves Backlog when it is closed or loses the '<tag>' tag on Azure Boards`.

- [x] **Step 1: Write the failing tests** (`test_backlog_boards.py`: reuse `test_azure_boards_run.boards_repo`; a pack
  patch `{"azure_boards": {"sync_tag": "*", "epic_types": ["Epic"]}}`, the fake's `add_item` and `relation`)

```python
def test_stories_become_cards_with_lane_epic_and_blocked_by(flow_repo, ado, monkeypatch):  # acceptance 1
    # items 5 (Bug), 7 (User Story, predecessor 5), 9 (Epic); sync_issues -> "", snapshot cards issue:5/7/9
    # lanes bug/feature/feature, labels "AB#7 · Login with SSO", card 9 epic True, card 7 deps ["issue:5"]
def test_taken_card_shows_owner_phase_and_stale(flow_repo, ado, monkeypatch):  # acceptance 2
    # item 7 tagged, progress comment of another run at 2026-12-11T14:20Z; snapshot(now=14:30) -> not stale;
    # now = 14:20 + claim_stale_h + 1 min -> stale True and note ends ", stale"
def test_tagged_without_comment_is_unknown_owner_never_stale(flow_repo, ado, monkeypatch): ...
def test_claims_off_taken_note(flow_repo, ado, monkeypatch): ...        # note == TAKEN_BOARDS, no comment read
def test_failed_wiql_keeps_last_list_and_sets_note(flow_repo, ado, monkeypatch): ...  # "Azure Boards not updated: server"
def test_grammar_refusal_note(flow_repo, ado, monkeypatch): ...         # "Azure Boards not updated: azure_boards.team cannot be used in a query: …"
def test_changed_filter_drops_cached_list(flow_repo, ado, monkeypatch): ...  # sync, then sync_tag "*" -> "x": snapshot shows no card before the next sync
def test_synced_boards_hostile_cache(flow_repo, ado, monkeypatch): ...  # Review Focus 4: bad url -> "", epic "yes" -> False, bad claim -> UNKNOWN
def test_azure_off_no_request_no_module(flow_repo, ado, monkeypatch): ...  # acceptance 5: switch off -> sync_issues "" , ado.requests == [], no agentflow.tracker_azure/ado_http in sys.modules (subprocess import check, as A2's test does)
def test_boards_cards_shown_with_github_off(flow_repo, ado, monkeypatch): ...  # Review Focus 1, through dashboard._board_hosts
def test_sync_on_and_ref_text(): ...                                    # GitHub: sync_label; Boards: sync_tag; "AB#5" / "issue #5"
def test_no_sentinel_after_sync(flow_repo, ado, monkeypatch): ...
```

`test_backlog.py`: no edit; it must pass unchanged (acceptance 6).

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_backlog_boards.py` → FAIL.
- [x] **Step 3: Implement** spec sections 1, 3 and 4 with the rules above. `sync_issues`' Boards branch: `if
  integrations_run.azure_off(cfg): return ""`; `if not cfg.azure_boards.sync_tag:` clear as today; else
  `from agentflow import tracker_azure` and `tracker_azure.sync(cfg, repo)`; an `HostError`, `OSError`, `ValueError`,
  `TypeError` or `RecursionError` keeps the list with `Azure Boards not updated: <reason>` (`<reason>`: an `AdoError`'s
  `kind`, a `ValueError`'s own text only when it starts with `azure_boards.`, else `refused`). `_synced` on Boards
  compares `issues_label` to `boards_sync.cache_key(cfg.azure_boards)` and checks `url` with `WEB_URL` (group 1 equal
  to the number), `epic` (`is True`), `claim` (`cached_claim` when not None).
- [x] **Step 4: Run to verify they pass** — `PYTEST agentflow/tests/test_backlog_boards.py agentflow/tests/test_backlog.py agentflow/tests/test_dashboard.py agentflow/tests/test_explain_golden.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Show Azure Boards work items as Backlog cards"`

**Depends on:** Task 6

---

### Task 8: Starting a Boards card, `ab-<N>` and closed work items as done evidence

**Files:**
- Modify: `agentflow/backlog.py` (`_issue_run_params` :777, `_refuse_starting_issue` :795, `_taken_now` :802, `_refuse_taken` :843, `add_issue_item` :1728, `begin_start` :1840-:1950 texts and derived module, `_label_of` :1047, `_label_of_run` :262)
- Modify: `agentflow/module_queue.py` (`issue_of_module` :155, `issue_is_closed` :161, `done_reason` :479-:523)
- Test: `agentflow/tests/test_backlog_boards.py`, `agentflow/tests/test_module_queue.py`

**Interfaces:**
- Consumes: Task 7's helpers and `pic` keys, Task 6's `status`/`issue_state`, Task 5's `held_text`.
- Produces: spec C4b `issue_of_module(module, *, boards=False)`; `issue_is_closed` Boards texts.

Rules: every `issue #N` text in `backlog.py` becomes `ref_text(cfg, N)` (or `_ref(N, pic)`), the rest unchanged (the
sync label in `begin_start`'s "not open with the … label" text reads `sync_tag` on Boards). `_refuse_taken` on Boards:
claims on → `held_text(N, entry["claim"] or UNKNOWN_CLAIM)`; claims off → `AB#N ` + `TAKEN_BOARDS`. `_taken_now` on
Boards (D14): `tracker_azure.for_config(repo, cfg).status(N)` (any `HostError`/`OSError`/`ValueError` → `None`); closed →
`AB#N is closed on Azure Boards`; tagged (folded) with claims off → `AB#N ` + `TAKEN_BOARDS`, with claims on → left to
A6's `take`; `deps_note` → `AB#N: its dependencies could not be read: <note>`; open predecessors
(`module_queue.issue_ref_done`) → `AB#N is blocked: runs after AB#M (open)[, AB#K (open)]`. Derived module `ab-<N>` and
responsibility `ISSUE_RESPONSIBILITY_BOARDS` on Boards everywhere `ISSUE_MODULE` was formatted.

- [x] **Step 1: Write the failing tests**

```python
def test_card_start_runs_a6_flow(flow_repo, ado, monkeypatch):  # acceptance 1: begin_start("issue:7") + run_start -> run params {"issue": "7", "module": "ab-7"}, item 7 tagged, one progress comment
def test_taken_card_start_refused_with_a6_text(flow_repo, ado, monkeypatch): ...  # "AB#7 is taken by Dana Lee: run …"
def test_unknown_owner_start_refused(flow_repo, ado, monkeypatch): ...            # "AB#7 is taken by unknown owner (no agentflow progress comment); …"
def test_taken_now_refuses_closed_and_blocked(flow_repo, ado, monkeypatch): ...   # acceptance 4
def test_taken_now_leaves_tagged_to_take_with_claims_on(flow_repo, ado, monkeypatch): ...
def test_taken_now_tag_folded_claims_off(flow_repo, ado, monkeypatch): ...        # Review Focus 5
def test_taken_now_failed_read_is_none(flow_repo, ado, monkeypatch): ...
def test_add_issue_item_writes_ab_id(flow_repo, ado, monkeypatch): ...            # module lane: backlog.yml gains "id: ab-7", "issue: 7"
def test_issue_blocker_texts_say_ab(flow_repo, ado, monkeypatch): ...
```

`test_module_queue.py`:
```python
def test_issue_of_module_boards():
    assert issue_of_module("ab-12", boards=True) == "12" and issue_of_module("issue-12", boards=True) is None
    assert issue_of_module("ab-12") is None and issue_of_module("issue-12") == "12"
def test_done_reason_closed_work_item(...): ...    # Boards pack, module ab-42, item 42 Closed -> finished.ISSUE_CLOSED
def test_issue_is_closed_boards_texts(...): ...    # odd reply -> (None, "Azure Boards gave no state for AB#42"); 503 -> (None, "server")
```

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_backlog_boards.py agentflow/tests/test_module_queue.py` → FAIL.
- [x] **Step 3: Implement** the rules above; `tracker_azure` imported only inside the Boards branches.
- [x] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_backlog.py agentflow/tests/test_next_queue.py agentflow/tests/test_claim_runs.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Start Azure Boards cards through A6's claim, on module ab-N"`

**Depends on:** Task 7

---

### Task 9: The Board shows the Epic badge and a taken card's claim

**Files:**
- Modify: `agentflow/dashboard_ui/board.js` (`backlogNode` :308-:338)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: Task 7's card keys (`epic`, `by`, `run`, `phase`, `updated`, `age_s`, `stale`).
- Produces: none.

- [x] **Step 1: Write the failing tests** (the module's node harness): a card with `epic: true` has a badge with text
  `Epic`; a taken card with `stale: true` has the `stale-mark` badge and the `stale` class; a card with `epic` in it
  links its `url` as `Work item ↗` (GitHub cards keep `Issue ↗`); a `by` of `<img src=x onerror=…>` appears as text (no
  element created); a card without `epic` renders byte-identical markup to today's.
- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_dashboard_js.py -k "epic or boards"` → FAIL.
- [x] **Step 3: Implement** with `el(...)` text nodes only (no `innerHTML`); the age reuses `claimAge(item.age_s)` in a `sub` line after the note when `item.by` is set.
- [x] **Step 4: Run to verify they pass** — `PYTEST agentflow/tests/test_dashboard_js.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Show the Epic badge and a taken work item's claim on the Board"`

**Depends on:** Task 7

---

### Task 10: The import plan (pure)

**Files:**
- Modify: `agentflow/boards_sync.py`
- Test: `agentflow/tests/test_boards_sync.py`

**Interfaces:**
- Consumes: Task 4's entry shape.
- Produces: spec C1 `import_plan(entries, items, module_lane) -> tuple[list[BacklogItem], list[str]]`;
  `IMPORT_TITLE = "Azure Boards work item AB#{number}"`.

Notes (exact, in entry order): `AB#N is already item <id>`; `AB#N runs in <lane>: it stays a Backlog card`;
`ab-<N> is taken by an item for another work item`; `AB#N: its predecessor AB#M is not in backlog.yml, so depends_on
leaves it out`; `AB#N: its predecessors could not be read, so depends_on is empty`.

- [x] **Step 1: Write the failing tests** (section 6's table, one test per row, plus):

```python
def test_depends_on_maps_to_existing_item_with_other_id(): ...  # file item "login" issue 5; entry 7 <- 5 -> depends_on ["login"]
def test_depends_on_maps_to_new_item(): ...                     # 5 and 7 both new -> 7.depends_on ["ab-5"]
def test_predecessor_not_in_file_named(): ...
def test_skipped_predecessor_left_out(): ...                    # 5 in another lane -> note for 7
def test_unknown_deps_get_empty_depends_on(): ...
def test_title_cleaned_and_empty_fallback(): ...                # "" -> "Azure Boards work item AB#7"; 300 chars -> 200
def test_epic_imported_like_any_entry(): ...
def test_idempotent(): items, _ = import_plan(E, [], "feature"); assert import_plan(E, items, "feature")[0] == []
```

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_boards_sync.py -k import` → FAIL.
- [x] **Step 3: Implement** (two passes: first decide each entry's item id or skip, then map `blocked_by` numbers to the ids of items holding `issue: M`; `status="backlog"`, `lane=module_lane`, `issue=int(N)`).
- [x] **Step 4: Run to verify they pass** — same command → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Plan the backlog.yml items an Azure Boards import adds"`

**Depends on:** Task 4

---

### Task 11: `agentflow backlog import --from azure-boards`

**Files:**
- Modify: `agentflow/backlog_import.py` (`run_boards` after `run` :374), `agentflow/backlog_file.py` (`append_items` after `append_item` :487)
- Modify: `agentflow/flow.py` (parser :1497 `--from`; handler :977)
- Test: `agentflow/tests/test_backlog_import.py`, `agentflow/tests/test_backlog_file.py`

**Interfaces:**
- Consumes: Task 6's `read_cards`, Task 10's `import_plan`.
- Produces: spec C5 `run_boards(cfg, repo, dry_run) -> tuple[list[str], list[str], int]`, C10's `--from`
  (`dest="source"`, `choices=["azure-boards"]`); `backlog_file.append_items(path, items, expect_sha) -> str` (reads with
  `_load(path, expect_sha)`, applies `append_item_text` per item, `_store`s once; `Stale`/`EditRefused` as `append_item`).

Refusal texts (`ValueError`, before any request): `backlog import --from azure-boards needs tracker.kind azure_boards`;
the A2 parked line (`integrations.PARKED_LINE["azure_devops"]`) when Azure DevOps is off; `NEEDS_BACKLOG`'s text;
`set dashboard.backlog.module_lane to the lane imported items run in`; D2's sync_tag text. Read failure:
`could not read Azure Boards: <kind>`. Output per spec section 6.

- [x] **Step 1: Write the failing tests**

```python
def test_first_run_appends_and_counts(boards_flow): ...   # stdout[0] == "wrote backlog.yml (2 items added, 1 skipped; not committed)"; git status shows backlog.yml modified, no commit
def test_second_run_adds_nothing_bytes_unchanged(boards_flow): ...  # "nothing to add: every synced work item is already in backlog.yml or skipped"
def test_dry_run_writes_nothing(boards_flow): ...         # YAML on stdout, notes on stderr, file sha unchanged
@pytest.mark.parametrize("patch, text", [...])            # each refusal: ValueError text, ado.requests == []
def test_refusals(boards_flow, patch, text): ...
def test_changed_between_read_and_write_is_stale(boards_flow, monkeypatch): ...  # file edited inside the read -> backlog_file.Stale, file as edited
def test_no_file_creates_it(boards_flow): ...
def test_read_failure_is_kind_only(boards_flow): ...      # 503 -> "could not read Azure Boards: server", no reply text
def test_cli_from_choices(flow_cli): ...                  # `backlog import --from jira` exits 2; without --from, today's import runs
```

`test_backlog_file.py`: `test_append_items_one_write_sha_checked`.

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_backlog_import.py agentflow/tests/test_backlog_file.py` → FAIL.
- [x] **Step 3: Implement**; `tracker_azure` imported inside `run_boards`; an `AdoError` re-raised as `ValueError(f"could not read Azure Boards: {exc.kind}")`; no write before the read and the plan succeed; with no file, `safeio.write_new(path, backlog_file.render(items))`.
- [x] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_backlog_cli.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Import Azure Boards work items into backlog.yml"`

**Depends on:** Task 6, Task 10

---

### Task 12: Azure Pipelines gates in `detect`

**Files:**
- Modify: `agentflow/detect.py` (constants near :34; `_pipeline_gates` after `_workflow_gates` :549; `_ci_gates` :581)
- Test: `agentflow/tests/test_detect.py`

**Interfaces:**
- Consumes: none.
- Produces: spec C6 `PIPELINES`, `PIPELINES_DIR`, `_pipeline_gates(name, text, notes, gates)`; `_AZURE_REFERENCE =
  re.compile(r"\$\{\{|\$\[|\$\(")`.

Reading rules (spec section 9): a script/bash step becomes a GitHub-shaped dict (`run`, `name` ← `displayName`,
`working-directory` ← `workingDirectory`, `env`) passed through `_one_step`; pwsh/powershell set `shell: pwsh`. Notes
(exact): `<file>: skipped, it extends a template, which is not followed`; `<file>/<job>: skipped, is a deployment job`;
`… has \`condition:\`, so its steps can't run as gates` (and `container`, `services`); the matrix note; `templates are
not followed`; `<label>: skipped, it runs a task, which can't run as a gate`; `… it has \`condition\`` /
`\`continueOnError\``; `… uses an Azure Pipelines expression or macro`; `… it is not a script, bash, pwsh, powershell,
task or template step`. Job ids: `job:` value, else `Job<n>` (1-based); top-level `steps:` is job `Job`; label
`<file>/<job>`. Counts: unless `trigger` and `pr` are both `none`. Caps as workflows.

- [x] **Step 1: Write the failing tests** — one table test `test_pipeline_gates(text, gates, notes)` over: top-level
  steps; `jobs:`; `stages:`→`jobs:`; `script`, `bash`, `pwsh`, `task`, `template`, `checkout`; `condition`,
  `continueOnError`, matrix, deployment job; `${{ }}`, `$[ ]`, `$(var)` in script, workingDirectory and env, and a
  `${{ if … }}:` mapping key; `trigger: none` alone (gates kept) and with `pr: none` (nothing, no note); `extends:`;
  501 steps; an alias bomb (anchors of anchors: the step cap stops it); invalid YAML; plus
  `test_ci_gates_reads_both_sources_in_order` (a workflow and `azure-pipelines.yml` and `.azure-pipelines/ci.yml`, one
  `_Gates`, `gate_source == "ci"`, a repeated name suffixed) and `test_no_pipeline_file_unchanged`.
- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_detect.py -k pipeline` → FAIL.
- [x] **Step 3: Implement**; nothing read is run; `template:` never followed; `variables:` never read.
- [x] **Step 4: Run to verify they pass** — `PYTEST agentflow/tests/test_detect.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Propose gates from Azure Pipelines files"`

**Depends on:** none

---

### Task 13: `init` on Azure Repos: `claim_ref: branch`, and the toy repository

**Files:**
- Modify: `agentflow/init.py` (`pack_data` :185, `render_pack` :218, `init` :714)
- Create: `agentflow/tests/fixtures/repos/azure/` (`azure-pipelines.yml` with a `pytest` script step and a `ruff check .` step, `.azure-pipelines/ci.yml` with one `bash` test step, `pyproject.toml`, `README.md`)
- Test: `agentflow/tests/test_init.py`, `agentflow/tests/test_plug_and_play.py`

**Interfaces:**
- Consumes: Task 12.
- Produces: `pack_data(d, *, base, red=frozenset(), azure_repos: bool = False)`,
  `render_pack(d, *, base, red=frozenset(), azure_repos: bool = False)`; `_azure_repos(repo) -> bool`
  (`integrations_run.resolve(repo, "auto", "auto").forge == "azure_repos"`; `ValueError`/`LayerError` → False).

The block, after the work source block: `# Azure Repos is not known to keep refs/agentflow/claims over git, so a
hand-written item's claim is a branch\n` + `backlog:\n  claim_ref: branch\n`.

- [x] **Step 1: Write the failing tests** — `test_init.py`: `test_render_pack_azure_repos_claim_ref` (exact block),
  `test_render_pack_github_unchanged` (`azure_repos=False` output byte-identical to today's, captured before the change).
  `test_plug_and_play.py`: `test_init_azure_toy_repo_proposes_pipeline_gates` (copy `fixtures/repos/azure`, `init` →
  the pack's `gates` hold the pipeline's test and lint commands; `validate` passes) and
  `test_init_azure_origin_proposes_claim_ref_branch` (origin `https://dev.azure.com/contoso/Fabrikam/_git/repo`, Azure
  switch on in the user file, a connection; the pack has `claim_ref: branch`; `validate` gives no `backlog.claim_ref` error).
- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_init.py agentflow/tests/test_plug_and_play.py -k "azure"` → FAIL.
- [x] **Step 3: Implement.**
- [x] **Step 4: Run to verify they pass** — `PYTEST agentflow/tests/test_init.py agentflow/tests/test_plug_and_play.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Propose claim_ref branch and pipeline gates when init meets Azure Repos"`

**Depends on:** Task 12

---

### Task 14: Doctor's three rows

**Files:**
- Modify: `agentflow/doctor.py` (`_ado_checks` :402-:456, `_ado_configs` :472, `_scope_touches` after `_scope_holds` :482, new `_ado_claims_rows`, `_ado_boards_row`)
- Modify: `agentflow/tests/fake_ado.py` (`GET wit/workitemtypes` on `BoardsState`; `POST _apis/security/permissionevaluationbatch` with `BoardsState.create_branch: bool | int = True` — an `int` is the status to answer — and `permission_checks: list[dict]`; the repository `GET` reply already has `project.id`)
- Test: `agentflow/tests/test_doctor.py`, `agentflow/tests/test_fake_ado.py`

**Interfaces:**
- Consumes: Task 3 (`wiql`), Task 2 (keys).
- Produces: spec C7 rows; `_scope_touches(scopes, guid, prefix) -> bool`; `_ado_configs(...) -> tuple[str | None, str | None, list[object]]` (guid, project id, configurations).

Row texts: `ado claims branch` ok `this account can create branches in <repo>`, fail `claims will be refused: this
account cannot create branches in <repo>` (fix `ask a project administrator for Create branch on <repo>, or set
backlog.claims: false`), warn `not checked: the token cannot read permissions` (an `AdoError` of kind `auth`, `policy`
or `refused`, a reply without a bool `evaluations[0].value`, or no project/repository id). `ado claims policy` ok `no
branch policy covers refs/heads/agentflow/claims/`, fail `a branch policy covers refs/heads/agentflow/claims/, so a
claim push is refused` (fix `exclude refs/heads/agentflow/claims/ from the policy's scope, or set backlog.claims:
false`). `ado boards` ok `<n> work item types read` (+ `; the sync query runs` with `sync_tag`), fail `project
<project> not found`, `azure_boards.types names '<type>', which project <project> does not have` (q1: a pack-set
`types` names its first missing type; the default list fails only when none exists, naming the first), `type '<type>'
has no state '<state>' (azure_boards.state_on_start)`, `the sync query was refused: <kind>`, or C8's grammar text. Any
other `AdoError` goes through `_ado_refusal`. Rows only after `ado token valid` is ok, in the order claims branch,
claims policy, boards.

- [x] **Step 1: Write the failing tests**

```python
def test_claims_rows_ok(azure_doctor): ...                # both ok, one permission check body equal to the pinned body
def test_claims_branch_denied_fails(azure_doctor): ...
@pytest.mark.parametrize("status", [401, 403])
def test_claims_branch_unreadable_warns(azure_doctor, status): ...
@pytest.mark.parametrize("scope", [{"refName": "refs/heads/", "matchKind": "Prefix"}, {"refName": "refs/heads/agentflow/claims/x", "matchKind": "Exact"},
    {"refName": "refs/heads/agentflow/claims/", "matchKind": "Prefix"}, {"refName": "REFS/HEADS/AGENTFLOW/CLAIMS/a", "matchKind": "prefix"}])
def test_claims_policy_covering_scope_fails(azure_doctor, scope): ...
def test_claims_policy_other_repo_or_disabled_ok(azure_doctor): ...
def test_no_claims_rows_when_claims_off_or_not_backlog_or_github(azure_doctor): ...
def test_boards_row_ok_and_query_probe_top_1(azure_doctor): ...  # boards.queries[-1] is the sync's query, $top 1
def test_boards_row_missing_type_set_by_pack_fails(azure_doctor): ...
def test_boards_row_default_types_partly_missing_ok(azure_doctor): ...  # q1
def test_boards_row_state_on_start_missing(azure_doctor): ...
def test_boards_row_project_not_found(azure_doctor): ...
def test_no_rows_writes_anything(azure_doctor): ...       # every request is GET or one of the two read POSTs
def test_scope_touches_pure(): ...                         # None/str/list of junk -> False; the four scopes above -> True
```

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_doctor.py agentflow/tests/test_fake_ado.py -k "claims or boards or permission or workitemtypes"` → FAIL.
- [x] **Step 3: Implement**; the boards row builds its own `Connection` with `project=integrations_run.boards_project(repo, cfg)`, reads types and states through `ado_http.request` (as the other rows do), and probes `wiql(cfg.azure_boards, project, closed)` with `$top` `1`.
- [x] **Step 4: Run to verify they pass** — `PYTEST agentflow/tests/test_doctor.py agentflow/tests/test_fake_ado.py agentflow/tests/test_host_seams.py` → PASS. Ruff.
- [x] **Step 5: Commit** — `git commit -m "Check claim branches and the Boards setup in doctor"`

**Depends on:** Task 3, Task 6

---

### Task 15: Docs, changelog and version

**Files:**
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`), `CLAUDE.md` (host-seams paragraph:
  A7, `boards_sync.py`), `ARCHITECTURES.md` (tracker and Backlog rows), `docs/agentflow-playbook.md` (§8 Boards cards
  on the Board; §13 `init` on Azure Repos: pipelines and `claim_ref`; §16 `backlog import --from azure-boards`, and
  free held claims with `backlog release <id>` before switching `refs` → `branch`), `docs/specs/agentflow-azure-devops-proposal.md`
  (§4a "200, the same `ISSUES_MAX`" → 100; §4b's `backlog_writes` sentence → section 6's work-tree write; Rollout row
  A7 shipped; check 2 left open)
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`, `agentflow/tests/test_invariants.py`

**Interfaces:** none.

- [x] **Step 1:** `CHANGELOG.md` `## [Unreleased]`: `Added` — Azure Boards work items as Backlog cards
  (`azure_boards.sync_tag` and six more keys), `backlog import --from azure-boards`, Azure Pipelines gate proposals,
  the `ado claims branch`/`ado claims policy`/`ado boards` doctor rows; `Changed` — `validate` errors when
  `backlog.claim_ref` is not `branch` on an Azure Repos forge with claims on and a `backlog` work source.
- [x] **Step 2:** Bump `pyproject.toml` and `pack.ENGINE_VERSION` to the next minor past `main`, rename `[Unreleased]` to `## [<version>] - <today>` and open a fresh `## [Unreleased]`.
- [x] **Step 3: Run** — `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_explain_golden.py` → PASS; `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`
- [x] **Step 4: Commit** — `git commit -m "Document Azure Boards cards and import, and release them"`

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9, Task 10, Task 11, Task 12, Task 13, Task 14
