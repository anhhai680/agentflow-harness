# Spec: Azure Boards — user stories as Backlog cards, and import into backlog.yml (Azure DevOps A7) — V1

Status: proposed

**Depends on:** issue-160

Module `issue-161`, from GitHub issue #161 ("Azure Boards: user stories as Backlog cards, and import into backlog.yml
(Azure DevOps A7)"). It is slice **A7** of `docs/specs/agentflow-azure-devops-proposal.md` (approved 2026-12-09):
§2 "Pack (`.agentflow/config.yaml`), new keys", §4a "Which work items become Backlog cards", §4b "Importing into
`backlog.yml`", §7a "Reading claims for the Backlog" and "Stale", §7b "Git claims for hand-written items (D21)", §8
"Doctor", "Security", "Boundaries" and the Rollout row "A7". That proposal is the design; this spec settles what A7
builds of it.

It builds on A2 (`integrations.py`, `ado_http.py`, the switches, parking), A5 (`doctor._ado_configs` and
`_scope_holds`, the policy configuration read) and A6 (`tracker_azure.AzureTracker`, `claims_boards.Progress` and
`newest_progress`, `claim_sync.place`, the work item claim and its fixed texts, `backlog release --work-item N`).

The run's idea step asked eight questions (the run's `questions.md`), each answered as recommended. They are D1 to
D8 under "Decisions"; the decisions this spec adds are D9 onwards. In short:

- With `azure_boards.sync_tag` set, the Backlog's refresh runs **one engine-built WIQL query** and **one
  `workitemsbatch` read** (plus one more for predecessors outside the list) and writes the same `backlog_state.json`
  entries GitHub issues use, at most `backlog.ISSUES_MAX` (100) of them. The Board, its notes and Start are the
  existing ones.
- A card gets its lane (`tag_lanes`, then `type_lanes`, then `issues.sync_lane`), an epic flag (`epic_types`), its
  blockers (Predecessor links) and, for an item carrying `in_progress_tag`, "taken elsewhere" with the owner, phase
  and staleness read from A6's progress comment. Start of a taken card is refused.
- `agentflow backlog import --from azure-boards [--dry-run]` appends `ab-<n>` items to `backlog.yml` once; running it
  again adds nothing.
- On an Azure Repos forge, `init` proposes and `validate` requires `backlog.claim_ref: branch` for the git claims of
  hand-written items; `doctor` checks Create branch and that no branch policy covers the claim branches.
- `init` reads `azure-pipelines.yml` and `.azure-pipelines/*.yml` for gate proposals, as it reads GitHub workflows.

## Objective

After A6, one Azure Boards work item can start a run (`agentflow run <lane> --issue N`), and the run claims the item
and shows its progress there. But the Backlog shows no Boards work at all: `backlog.sync_issues` asks the tracker for
`open_issues`, which `integrations.UnbuiltTracker` answers with `[]`, and `validate` notes that GitHub issue cards are
not synced on a Boards tracker. A team that plans in Boards has to type work item numbers by hand, can't see on the
Board which stories a teammate's agentflow holds, and can't seed `backlog.yml` from its backlog. `init` in an Azure
Repos repository proposes no CI gates (it reads only `.github/workflows`) and leaves `backlog.claim_ref: refs`, which
Azure Repos is not known to keep over plain `git` (A0 check 2, still open).

A7 makes the team's Boards backlog the Board's live list, the way labelled GitHub issues are today, with a one-shot
import for teams that want committed items, and makes `init`, `validate` and `doctor` set an Azure Repos repository up
correctly.

**User:** a developer whose team plans in Azure Boards (code in Azure Repos, or on GitHub) who picks the next story
on the dashboard; their teammates, who see on their own Boards which stories are taken, by whom, how far along and
whether the claim went stale; the person setting agentflow up in an Azure Repos repository.

**Success:**

- On the fake Azure server, the stories that match the pack's filter appear as cards with the right lane, epic flag
  and blocked-by, and a card's Start runs A6's flow (claim, progress comment, PR link).
- A card claimed by another developer shows owner, phase and stale state, and its Start is refused.
- Hostile pack values (quotes, `]`, `\`, path tricks, newlines) can't change the WIQL's structure.
- `backlog import --from azure-boards` writes `backlog.yml` once; a second run adds nothing and leaves the file's
  bytes unchanged.
- `init` in a toy repository with `azure-pipelines.yml` proposes its gates.
- GitHub repositories and GitHub issue cards are unchanged: no `gh` argv changes, no GitHub card field changes,
  explain golden files byte-identical.

## Assumptions

1. A6 is merged (engine `3.68`); this PR bumps to `3.69` (or past whatever `main` holds when it ships).
2. Azure DevOps REST API `7.1` is the contract. The calls A7 adds, all through `ado_http.request` (C9 lists them):
   - `POST wit/wiql` with `{"query": <WIQL>}` and `$top` (project-scoped; with `azure_boards.team` set, the plan
     confirms whether the team must also be a path segment for `@CurrentIteration('[P]\T')` to resolve, and pins it);
   - `POST wit/workitemsbatch` with `{"ids": [...], "$expand": "Relations", "errorPolicy": "Omit"}`. Azure refuses
     `fields` together with `$expand` on the work item reads; the plan confirms that for the batch call and pins one
     of: `$expand` alone (all fields come back, so the reply cap is `SYNC_REPLY_MAX`), or `fields` plus a separate
     relations read. `errorPolicy: Omit` returns `null` for an item the token cannot read;
   - `GET wit/workitemtypes` (each type's `name`) and A6's `GET wit/workitemtypes/{type}/states`;
   - `POST _apis/security/permissionevaluationbatch` (organization-scoped) for doctor's Create branch row; the plan
     pins the namespace id (Git Repositories), the token form (`repoV2/<projectId>/<repoId>`), the bit (`CreateBranch`)
     and the reply a token without the right scope gets.
3. A WIQL string literal is `'...'` with `'` doubled; nothing else inside a literal is special to WIQL. `UNDER` on
   `[System.AreaPath]`/`[System.IterationPath]` takes a path literal; `[System.Tags] CONTAINS 'x'` matches the tag
   `x` (the batch reply's tags are checked again by the engine, so a looser match only costs a dropped entry).
4. Azure area, iteration, project and team names can't hold `\ / : * ? " ' < > ; # $ { } , + = [ ] |` or a control
   character, and a path is at most 14 levels (Azure's own limits). The grammar below is no looser than that.
5. Work item numbers are unique in the organization, so a Predecessor in another project is still `AB#M`, never a
   different item with the same number.
6. Every reply is untrusted JSON (A2's caps, depth guard and redaction apply). A predecessor relation's `url` is
   `https://<host>/.../_apis/wit/workItems/<M>`.

## Design

### 1. When the Boards sync runs (`backlog.py`; proposal §4a)

`backlog.sync_issues(cfg, repo)` keeps its signature and its "never raises" rule, and dispatches on the tracker:

- A GitHub tracker: exactly today's code, gated by `issues.sync_label`.
- An `azure_boards` tracker with Azure DevOps on: gated by `azure_boards.sync_tag` (`""` is off, `"*"` every matching
  item, else items carrying that tag). It calls `tracker_azure.sync(cfg, repo)` (C2), which returns the entries and
  the note, and writes them with `_save_state(repo, issues=..., issues_label=<fingerprint>, issues_note=...,
  issues_at=...)`.
- An `azure_boards` tracker with Azure off: the repository is parked (A2), so the dashboard never refreshes it; if it
  is reached anyway, it writes nothing and returns `""`.

`backlog.sync_on(cfg) -> bool` is the one gate (`issues.sync_label` on GitHub, `azure_boards.sync_tag` on Boards).
Every reader that checks `cfg.issues.sync_label` today (`_synced`, `_taken_now`, `snapshot`'s `issues_note`,
`dashboard.py`'s Backlog filtering) asks it instead, so a GitHub pack reads exactly the same key.

**The fingerprint.** `issues_label` holds, for Boards, the cache key: `fingerprint(wiql(policy, "project", ()))`, that
is `boards:` plus the first 16 hex digits of the sha-256 of the pack's filter written with a fixed project stand-in
(`"project"`) and no closed states (C1). It is not the fingerprint of the query that was sent, because that one needs
the project from `origin` and the closed states from a reply, which `_synced(cfg, state)` (no repository, no network)
cannot rebuild. `read_cards` returns this cache key, and `_synced` recomputes it from `cfg` alone and shows the cache
only while the two are equal, so a changed filter (types, area, iteration, team, tag) drops the old list at once, as a
changed `sync_label` does on GitHub.

A failure (an `AdoError`, `OSError`, `ValueError`, a refused grammar) keeps the last list and sets the note
`Azure Boards not updated: <reason>` (`<reason>` is an `AdoError` kind or C8's fixed text, never a reply body). It
never raises.

### 2. The query (`boards_sync.py`, pure; proposal §4a, Security "WIQL injection")

`boards_sync.wiql(policy, project, closed_states)` builds the query from a fixed template. Only `quote()`d values are
spliced into it, and each value passes its grammar first; a value that fails raises `ValueError` with C8's text and
no request is made:

```sql
SELECT [System.Id] FROM WorkItems
WHERE [System.TeamProject] = @project
  AND [System.WorkItemType] IN ('User Story', 'Bug')                -- azure_boards.types
  AND [System.State] NOT IN ('Closed', 'Done', 'Removed', 'Resolved') -- the closed states of those types (below)
  AND [System.AreaPath] UNDER 'Fabrikam\Platform'                   -- when area_path is set
  AND [System.IterationPath] = @CurrentIteration('[Fabrikam]\Platform Team')  -- iteration "@CurrentIteration" with a team
  AND [System.IterationPath] = @CurrentIteration                    -- iteration "@CurrentIteration", team ""
  AND [System.IterationPath] UNDER 'Fabrikam\Sprint 12'             -- iteration a path
  AND [System.Tags] CONTAINS 'agentflow'                            -- sync_tag a tag; no line for "*"
ORDER BY [Microsoft.VSTS.Common.StackRank], [System.Id]
```

- `quote(value)` is `"'" + value.replace("'", "''") + "'"`, applied only after the grammar (C1) refused control
  characters and line breaks.
- **Closed states (D10).** Before the query, the sync reads each type's states once (A6's per-process cache) and
  lists the names of those in category `Completed` or `Removed`. These names come from a reply, so each passes
  `type_problem` (a failing one is left out) before `quote()`. They go into `NOT IN (...)`, so the query's first
  100 ids are open items and the "only the first 100" note is true. With no closed state at all, the line is left
  out. The batch reply is filtered by category again (an item whose state is closed, or whose type's states can't be
  read, is dropped).
- `@project` resolves from the request's project segment (`azure_boards.project`, else the repository's own, A2's
  rule). For the `@CurrentIteration('[P]\T')` form, the project and team are checked against the name grammar (no `[`,
  `]`, `\` or `'` can appear) and joined into one literal.
- The query is sent with `$top` `ISSUES_MAX + 1`; more than `ISSUES_MAX` ids keeps the first `ISSUES_MAX` and sets the
  note `only the first 100 work items<words> are shown` (`<words>` is ` tagged ` and the tag's `repr`, or nothing for `*`), the
  wording GitHub's note uses.

### 3. The items and the cards (`tracker_azure.sync`, `boards_sync.entries`; proposal §4a)

One `POST wit/workitemsbatch` reads the ids (at most 100, D1). `boards_sync.entries` turns the reply into entries of
the shape `backlog._parse_issues` writes, plus two keys:

```
{number, title, lane, in_progress, url, blocked_by, blocks, deps_complete, deps_note, epic, claim}
```

- **number:** the reply's `id`, checked as A6's work item number (1 to 10 digits, no leading zero) and present in the
  WIQL ids; a `null` (omitted) item, a duplicate, or an id not asked for is dropped.
- **title:** `System.Title`, cleaned as `backlog._clean_title` does (printable, one line, `TITLE_MAX`).
- **lane:** the first `tag_lanes` entry whose tag the item carries (in the pack's order, tags compared NFC case
  folded), then `type_lanes[System.WorkItemType]` (folded), then `issues.sync_lane`. A target lane the pack lacks is
  skipped, as `issues.lane_labels` does; an item with no lane is left out.
- **epic:** `System.WorkItemType` is in `azure_boards.epic_types` (folded). An epic is still a card; starting it runs
  A6's epic rules (tagged and commented, never moved or completed).
- **in_progress:** it carries `azure_boards.in_progress_tag` (folded).
- **url:** `AzureTracker.web_url(number)` (A6's `<base_url>/<project>/_workitems/edit/<N>`), built from the
  connection, never from the reply.
- **blocked_by / blocks:** each `System.LinkTypes.Dependency-Reverse` (Predecessor) and `-Forward` (Successor)
  relation whose `url` matches `boards_sync.RELATION_URL` on the connection's host. Each becomes a ref
  `{"number": "M", "state": "open"|"closed", "repo": None}`, the exact shape `backlog._cached_refs` accepts. `state` is
  `closed` when M's state is in a `Completed` or `Removed` category. M's state comes from the same batch when M is in
  the list, else from **one** more `workitemsbatch` (`fields` `System.Id`, `System.WorkItemType`, `System.State`) of
  at most `PREDECESSORS_MAX` (200) such ids across all entries (`boards_sync.linked_outside`, C1). A relation that does not parse, an M the token can't
  read, a type whose states can't be read, more than `REFS_MAX` relations, or an M past the 200 cap makes that
  entry's list unknown (`deps_note` one of `backlog.UNKNOWN_REASONS`), exactly as an unreadable GitHub node does.
- **claim:** section 4; `None` when the item is not `in_progress`.

`backlog._synced` re-checks every cached entry as untrusted input, as today, and accepts a Boards `url` only when it
matches `boards_sync.WEB_URL` with the entry's own number (where GitHub's check uses `ISSUE_URL`), `epic` only as a
bool, and `claim` only through `boards_sync.cached_claim` (C1); a bad `claim` reads as the unknown owner.

`snapshot` makes the same `issue:<N>` cards it makes today. On a Boards tracker the label is `AB#N · <title>` (C8),
the card carries `epic` (bool) and, when taken, the claim fields below, and every text that names an issue
(`_issue_blocker`, `_refuse_*`, `add_issue_item`, `_taken_now`) says `AB#N` instead of `issue #N`
(`backlog.ref_text(cfg, number)`). GitHub cards and texts are unchanged.

`dashboard_ui/board.js` shows an `Epic` badge for `card.epic`, the owner, phase, update time and `stale` mark of a
taken Boards card, and links the card to its `url`. Every value is set as text.

### 4. Taken elsewhere (`tracker_azure.sync`, `claims_boards`; proposal §7a, D17–D20)

The rule is today's: a card is **taken** when its item carries `in_progress_tag` and no run on this machine has it
(`params.issue`, live). With `backlog.claims` on, the tag is A6's claim, so the sync reads the progress comment of
each tagged item (`AzureTracker.comments`, A6's newest 20) and keeps `claims_boards.newest_progress`:

- **A progress comment parses:** `claim` is `{by, run, phase, updated}` from `Progress`. The card shows
  `taken by <by>: run <run>, phase <phase>, updated <updated>` and, when `claims_boards.is_stale(updated,
  backlog.claim_stale_h, now)` (C3), `stale`. `age_s` and `stale` are computed in `snapshot` from `updated`, never cached.
- **None parses** (tag added by hand, comment deleted, a line that does not parse) **(D7):** `claim` is the unknown
  owner: `by` and `phase` `unknown`, `run` and `updated` `""`. The card is taken, its Start is refused, and it is
  **never** stale (there is no comment time). Freeing it stays `agentflow backlog release --work-item N`.
- **The comments read fails** for one item: that entry's claim is the unknown owner, the sync goes on, and the note
  gains `the progress of <k> taken work items could not be read`.
- **The comment names a run of this machine** that is no longer live (failed, cancelled or archived here): the item
  is shown taken as above, because the tag is still the claim; A6's release removes the tag.

With `backlog.claims` off, the tag is a plain marker (A6 D3): no comment is read, `claim` stays `None`, and the card
shows `TAKEN_BOARDS`, the Boards wording of today's `TAKEN` note (C4, C8).

Staleness is display only. Taking a stale item over stays a person's `backlog release --work-item N` (D20).

### 5. Starting a card (`backlog.begin_start`, `_taken_now`; A6's flow)

A Boards card starts as a GitHub issue card does: `begin_start` → `_issue_run_params` → `pipeline.start` with
`params.issue = N`, where A6's `claim_sync.place` claims the work item. What changes:

- `_refuse_taken` refuses a taken card with A6's start-refusal text for a held or an unknown-owner item (C8), from
  the cached claim.
- `_taken_now`, the fresh check at the moment of starting, asks the item itself on a Boards tracker
  (`AzureTracker.status(number)`, C2): a closed item (`Completed`/`Removed` category) is refused; a predecessor that
  is not done (`module_queue.issue_ref_done`) refuses it as blocked; a tagged item is left to A6's `take` with claims
  on (it refuses with the holder's name and races correctly), and refused with the marker text with claims off. A
  failed read returns `None`: the cached decision stands and the run's own intake reads the item again, as on GitHub.
- **The derived module (D11).** In the module lane, a Boards card's derived module is `ab-<N>` (`backlog.issue_module
  (cfg, number)`; GitHub keeps `issue-<N>`), with the responsibility text `Azure Boards work item AB#N`. So a card
  started from the Board and an item `backlog import` wrote have the same id, and `claim_sync.place`'s `ab-<N>`
  claim item matches. `module_queue.issue_of_module(module, boards=True)` reads `ab-<N>` back, so a closed work item
  is done evidence for its module as a closed issue is on GitHub (C4b).

### 6. `agentflow backlog import --from azure-boards [--dry-run]` (proposal §4b; D2, D3, D5, D6)

```
agentflow backlog import                                   # today's capability_map/specs import, unchanged
agentflow backlog import --from azure-boards [--dry-run]   # new
```

Refusals (printed as `error: …`, exit 1, nothing written): the tracker is not `azure_boards`; Azure DevOps is off
(A2's parked line); the work source kind is not `backlog`; `dashboard.backlog.module_lane` is not set;
`azure_boards.sync_tag` is `""` (D2: `set azure_boards.sync_tag to a tag, or "*", to choose what to import`).

It runs a **fresh** read with the card sync's own query, batch and predecessor read (`tracker_azure.read_cards`, C2;
no comment read, and `backlog_state.json` is not written). Then, for each entry in the query's order
(`boards_sync.import_plan`, pure, C1):

| Entry | What happens |
|---|---|
| an item of the file (any status) has `issue: N` | skipped: `AB#N is already item <id>` |
| its lane is not the module lane | skipped: `AB#N runs in <lane>: it stays a Backlog card` (D12) |
| an item has the id `ab-<N>` with another or no `issue:` | skipped: `ab-<N> is taken by an item for another work item` (D3) |
| otherwise | one item: `id: ab-<N>`, `title` (cleaned, cut to `backlog_file.TITLE_MAX`; empty is `Azure Boards work item AB#N`), `lane` (the module lane), `status: backlog`, `issue: N`, `depends_on` |

`depends_on` (D3): each predecessor M maps to the id of the file item that holds `issue: M`, whether it was there
before or is added by this import, whatever its id. A predecessor no item holds is left out and named:
`AB#N: its predecessor AB#M is not in backlog.yml, so depends_on leaves it out`. A dependency on an item that is
skipped above is left out the same way. Epic types are imported like any other entry.

**The write (D13, resolved Q1).** All new items are appended to the **work tree's** `backlog.yml` in one edit:
the file is read once, `backlog_file.append_item_text` adds each item, and the result is written only if the file's
sha-256 is still the one read (`backlog_file.Stale` otherwise, and nothing is written). With no file, it is created
with `backlog_file.render` through `safeio.write_new`. Nothing is committed and `.agentflow/config.yaml` is not
edited, as `backlog add` and today's import do.

Output (stdout): `wrote backlog.yml (<a> items added, <s> skipped; not committed)`, then the skip and depends_on
notes. With nothing to add: `nothing to add: every synced work item is already in backlog.yml or skipped`, the notes,
exit 0, and the file is not written (its bytes are unchanged). `--dry-run` prints the YAML of the items it would append
(stdout) and the notes (stderr), and writes nothing.

### 7. Hand-written items: branch claims on Azure Repos (proposal §7b; D4, D5)

A `backlog.yml` item with no `issue:` keeps its git claim (D21 of the proposal), and on Azure Repos that claim must be
a branch until A0 check 2 proves custom refs:

- **`validate`:** an error on `backlog.claim_ref` when all of these hold: the forge is `azure_repos`, Azure DevOps is
  on, `backlog.claims` is on, the work source kind is `backlog`, and `claim_ref` is not `branch` (D4). The text is
  C8's. Nothing else changes for `claim_ref`.
- **`init`:** for a repository whose `origin` resolves to `azure_repos` (`integrations_run.resolve(repo, "auto",
  "auto")`, as `_host_off` reads it), the sparse pack gains `backlog: {claim_ref: branch}` with a one-line comment,
  whatever the work source kind.
- The `CHANGELOG.md` line names the new error, and playbook §16 says to free held claims (`backlog release <id>`)
  before switching an existing pack from `refs` to `branch`, because the claims under `refs/agentflow/claims/` are
  not read after the switch.
- A0 check 2 stays open in the proposal (D5); a later change can only relax this rule.

### 8. Doctor (proposal §8, §7b; D6)

Three rows join `_ado_checks`, after the scope rows and only once the token is valid:

| Row | When | How | Result |
|---|---|---|---|
| `ado claims branch` | forge `azure_repos`, `backlog.claims` on, work source `backlog` | one read-only `POST permissionevaluationbatch` for Create branch on the repository | `ok`; `fail` when the evaluation says no (`claims will be refused: this account cannot create branches in <repo>`); `warn` `not checked: the token cannot read permissions` on an `auth` or `refused` reply (no fourth scope is asked for, D6) |
| `ado claims policy` | the same | the policy configurations `_ado_configs` already reads (one read shared with the CI and merge rows) | `fail` when an enabled configuration's scope on this repository covers a claim branch under `refs/heads/agentflow/claims/` (`_scope_touches`, C7); else `ok` |
| `ado boards` | tracker `azure_boards` | `GET wit/workitemtypes` once; for a set `state_on_start`, each non-epic type's states (A6's call); with `sync_tag` set, the sync's own WIQL with `$top` 1 | `fail` naming the first missing type, the first type without `state_on_start`, or the refused query's kind (a `not_found` on the types read is `project <project> not found`) |

The rows use A2's `_ado_refusal` for an `AdoError`. No row writes anything; the WIQL probe and the permission
evaluation are reads sent as `POST`, as the A2 Work Items scope probe is.

### 9. `init`/`detect`: Azure Pipelines gates (D8)

`detect._ci_gates` reads, after `.github/workflows/*.yml|yaml` and in this order, `azure-pipelines.yml`,
`azure-pipelines.yaml` and `.azure-pipelines/*.yml|yaml` (one level), from the base branch through `_Source`, as
untrusted text with the same `MAX_BYTES`, `MAX_JOBS` and `MAX_STEPS` caps. Nothing is run and no `template:` is
followed. `detect._pipeline_gates(name, text, notes, gates)` (new) reads:

- **Triggers.** A file counts unless both `trigger` and `pr` are `none` (a build validation pipeline on Azure Repos
  often has `trigger: none` and is started by the branch policy, so `trigger: none` alone still counts). A file with a
  top-level `extends:` is skipped with a note.
- **Jobs.** Top-level `steps:` (one implicit job), top-level `jobs:`, or `stages:` → `jobs:`. A `deployment` job, a job
  with `condition`, `container`, `services` or a `strategy` with `matrix`, and a `template:` job or stage are skipped
  with a note, as GitHub's `if`/`services`/`container`/matrix jobs are. `variables:` at any level are not read: a step
  that needs one is caught by the reference rule below.
- **Steps.** `script:` and `bash:` are read as a GitHub `run:` step (`_step_gate`, the same gate words, install
  stripping, `--write`/`--fix` refusal and audit handling). `pwsh:` and `powershell:` are read as a step with
  `shell: pwsh` and so are skipped with GitHub's shell note. `task:` is skipped with `it runs a task, which can't run as
  a gate`, and `template:` with `templates are not followed`. `checkout`, `download`, `downloadBuild`, `getPackage`,
  `publish` and `reviewApp` steps are no gate and give no note. A step with `condition` or `continueOnError` is
  skipped with a note. `workingDirectory` and `env` map to GitHub's `working-directory` and `env`.
- **References.** A step whose script, working directory or env uses `${{`, `$[` or `$(` (Azure's template,
  runtime and macro syntax; `$(` is also shell command substitution) is skipped with `uses an Azure Pipelines
  expression or macro`, as `_GITHUB_REFERENCE` does for GitHub. A mapping key that is a template expression skips its
  job or file with the same note.

Gates from both sources go into the one `_Gates` (`gate_source` `ci`), each job labelled `<file>/<job>`; a repeated
name gets `_Gates`' numeric suffix. A repository with no pipeline file detects exactly as today.

### 10. Pack keys and `validate`

| Key | Default | `validate` (only when the tracker is `azure_boards` and Azure DevOps is on, D16) |
|---|---|---|
| `azure_boards.area_path` | `""` | `""`, or C1's path grammar |
| `azure_boards.team` | `""` | `""`, or C1's name grammar (1 to 64 characters) |
| `azure_boards.iteration` | `""` | `""`, `"@CurrentIteration"`, or C1's path grammar |
| `azure_boards.types` | `["User Story", "Product Backlog Item", "Requirement", "Issue", "Bug"]` | a list of 1 to 20 distinct names (folded), each 1 to 128 characters with no control character |
| `azure_boards.sync_tag` | `""` | `""`, `"*"`, or a tag under `in_progress_tag`'s grammar; an error when it equals `in_progress_tag` (folded), or every synced item would be taken (GitHub's `sync_label` rule) |
| `azure_boards.type_lanes` | `{Bug: bug}` | a mapping of at most 50 type names (the `types` entry grammar) to lane names; a lane the pack lacks is a warning, as `issues.lane_labels` |
| `azure_boards.tag_lanes` | `{}` | a mapping of at most 50 tags (the tag grammar) to lane names; the same warning |

With `sync_tag` set, `issues.sync_lane` must be a lane of the pack, and the module-lane checks `issues.sync_label`
gets today (`dashboard.backlog.module_lane` unset is a warning; a synced lane in the module lane of a
`capability_map` pack is the same error) apply to the Boards lanes too. The `issues.sync_label` note on a Boards
tracker (`integrations.NOTE_NO_CARDS`) gains `; set azure_boards.sync_tag to sync work items`.

**D16.** `boards_keys` (A6's four keys and these seven) runs only with Azure DevOps on, as D24 of the proposal says a
host that is off has its keys left unchecked. That only removes messages for a pack whose Azure switch is off.

Each key ships its four obligations: a `_PROTECTED_KEYS` entry in `config_edit.py` (D15: edited in `config.yaml` by
hand, like A6's keys, until the form can hide an off host's fields), the checks above, a `test_config_edit.py` case,
and a playbook §14 line. `backlog.claim_ref`'s §14 line and Settings help text gain "must be `branch` on an Azure
Repos forge". `config.AzureBoardsPolicy` gains the seven fields, loaded leniently (a wrong-typed value keeps its
default). `validate` makes no network call.

### 11. Seams, docs, changelog, version

- `boards_sync.py` is pure: it imports no Azure client, no GitHub module and reads no file, clock or network.
  `tracker_azure.py` keeps being the only Boards module that calls `ado_http`; `backlog.py` imports `tracker_azure`
  inside the Boards branch only, so with Azure off no Azure module is loaded (`sys.modules` test). The list
  `test_only_these_modules_import_the_azure_client` allows is unchanged (`doctor.py` is already on it).
- `integrations.UnbuiltTracker`: `issue_state` moves to `AzureTracker` (C2). `open_issues` and `issue_status_facts`
  keep their empty replies, and no Boards caller reaches them (`sync_issues` and `_taken_now` branch first); the
  docstring says so, and `create_issue` stays A8's.
- `CHANGELOG.md` `Added` (cards, import, pipeline gates, doctor rows) and `Changed` (the `claim_ref` error on Azure
  Repos) lines; `pyproject.toml` and `pack.ENGINE_VERSION` to `3.69`.
- `CLAUDE.md` (the host-seams paragraph: A7, `boards_sync.py`), `ARCHITECTURES.md` (the tracker and Backlog rows),
  playbook §8 (Boards cards on the Board), §13 (`init` on Azure Repos: pipelines and `claim_ref`), §14 (the keys),
  §16 (`backlog import --from azure-boards`, `claim_ref` on Azure Repos), and the proposal: §4a's "200, the same
  `ISSUES_MAX`" corrected to 100 (D1), §4b's "through the same `backlog_writes` path" replaced by section 6's write,
  the Rollout row A7 marked shipped, and check 2 left open (D5).
- This repository's pack is unchanged (it is on GitHub).

## Contracts

### Contracts this module provides

**C1. `boards_sync.py`** (pure, new; never reads a file, the clock or the network):

```python
PREDECESSORS_MAX = 200          # ids read in the one batch of linked items outside the list (section 3)
LANES_MAX = 50                  # entries of type_lanes and tag_lanes
TYPES_MAX = 20
TYPE_MAX = 128                  # characters of a type or state name
PATH_LEVELS_MAX = 14
NAME_FORBIDDEN = frozenset('\\/:*?"\'<>;#${},+=[]|')   # plus control characters
WEB_URL: re.Pattern             # https://<host>/<path>/_workitems/edit/<N>, fullmatch
RELATION_URL: re.Pattern        # https://<host>/<path>/_apis/wit/workItems/<N>, fullmatch, workItems case-insensitive
UNKNOWN_CLAIM: Mapping[str, str]   # {"by": "unknown", "run": "", "phase": "unknown", "updated": ""} (D7), read-only

# grammars: None when fine, else the <why> of C8's "cannot be used in a query" text; never raise
def name_problem(value: object, *, limit: int = 64) -> str | None: ...   # a team or project name
def path_problem(value: object) -> str | None: ...                     # an area or iteration path (segments split on "\")
def tag_problem(value: object) -> str | None: ...                      # A6's in_progress_tag grammar, shared
def type_problem(value: object) -> str | None: ...                     # a type or state name: a str of 1 to TYPE_MAX characters, no control character

def quote(value: str) -> str: ...                                      # "'" + doubled "'" + "'"; ValueError on a control char
def wiql(policy: AzureBoardsPolicy, project: str, closed_states: Sequence[str]) -> str: ...
    # section 2's template; ValueError (C8's text) when a pack value fails its grammar. `closed_states` come from a
    # reply: a name that fails type_problem is left out of NOT IN (no error; the batch's category filter still drops
    # its items), the rest are deduplicated (folded) and kept in the order given
def fingerprint(query: str) -> str: ...                                # "boards:" + the first 16 hex digits of sha-256(query, UTF-8)
def cache_key(policy: AzureBoardsPolicy) -> str: ...                   # fingerprint(wiql(policy, "project", ())); cfg alone, no network; ValueError as wiql
def lane_of(policy, issues_policy, lanes: Sequence[str], kind: str, tags: Sequence[str]) -> str | None: ...
    # section 3's order: tag_lanes, then type_lanes, then issues.sync_lane; a target lane not in `lanes` is skipped
def linked_outside(reply: object, wanted: Sequence[str], host: str) -> list[str]: ...
    # the Predecessor and Successor numbers of the reply's items that are not in `wanted`: first-seen order,
    # deduplicated, uncut (the caller reads the first PREDECESSORS_MAX); never raises
def entries(policy, issues_policy, lanes, reply: object, wanted: Sequence[str], categories: Mapping[str, Mapping[str, str]],
            others: Mapping[str, str], host: str, web_url: Callable[[str], str]) -> list[dict]: ...
    # section 3, in `wanted`'s order (the query's), each with exactly section 3's eleven keys and `claim` None (the
    # sync fills it, section 4); `categories` maps a folded type to {folded state: category}, `others` maps a linked
    # number not in the list to "open" | "closed" (absent: unknown); never raises on a malformed reply (bad items are
    # dropped)
def cached_claim(value: object) -> dict: ...
    # a cached claim checked again: a dict with exactly the keys by, run, phase, updated, each a str that passes the
    # grammar claims_boards.progress_of applies (run "" and updated "" too); anything else is a copy of UNKNOWN_CLAIM
def import_plan(entries: Sequence[dict], items: Sequence[BacklogItem], module_lane: str) -> tuple[list[BacklogItem], list[str]]: ...
    # section 6: (the items to append, in entry order; the notes, in entry order). depends_on is read from each
    # entry's blocked_by; an entry whose deps_note is set gets no depends_on and the note
    # `AB#N: its predecessors could not be read, so depends_on is empty`
```

An entry's value types: `number` str (the bare number), `title` str, `lane` str, `in_progress` bool, `url` str (`""`
when `web_url` raised), `blocked_by`/`blocks` lists of `{"number": str, "state": "open"|"closed", "repo": None}`,
`deps_complete` bool, `deps_note` `""` or one of `backlog.UNKNOWN_REASONS`, `epic` bool, `claim` `None` or
`cached_claim`'s dict.

**C2. `tracker_azure.py`** (additions):

```python
SYNC_REPLY_MAX = 8 * 1024 * 1024    # bytes of a workitemsbatch reply

@dataclass(frozen=True)
class Status:                        # what a start asks of one item (section 5)
    closed: bool                     # its state is in a Completed or Removed category
    tags: tuple[str, ...]            # Item.tags
    blocked_by: tuple[dict, ...]     # refs as in section 3 (Predecessors only)
    deps_note: str                   # "" or one of backlog.UNKNOWN_REASONS

class AzureTracker:
    def issue_state(self, repo, number) -> dict: ...
        # {"state": "OPEN"|"CLOSED"} (CLOSED: a Completed or Removed category), for module_queue.issue_is_closed;
        # raises AdoError (a type whose states can't be read too)
    def status(self, number: str) -> Status: ...
        # read_item, the type's states (A6's cache) and, when the item has Predecessors, one linked-items batch
        # (C9) of at most backlog.REFS_MAX ids (more is deps_note UNKNOWN_TRUNCATED); raises AdoError for the item
        # or its states, while a failed linked-items batch is deps_note UNKNOWN_BAD
    def read_cards(self) -> tuple[list[dict], str, str]: ...
        # sections 2-3 without the comment read: (entries, cache_key(policy), note), every claim None; ValueError (C8's
        # grammar text, or D2's text when sync_tag is "") before any request; raises AdoError

def sync(cfg, repo) -> tuple[list[dict], str, str]: ...
    # (entries, fingerprint, note): read_cards plus section 4's comment reads (claims on only); raises AdoError,
    # OSError or ValueError for backlog.sync_issues to turn into its note; a failed comment read is never raised
```

A6's `Item` gains `predecessors: tuple[str, ...]` (the Predecessor numbers that match `RELATION_URL` on the
connection's host, in reply order, deduplicated) and `predecessor_bad: bool` (a Predecessor relation whose `url` does
not match, which `status` reports as `deps_note` `UNKNOWN_BAD`), both last and with the defaults `()` and `False`, so
A6's constructions are unchanged; `links` keeps only `ArtifactLink` and `Hyperlink` relations, and A6's
`RELATIONS_MAX` refusal still counts every relation.

**C3. `claims_boards.py`** (additions, pure):

```python
def age_s(updated: object, now: datetime) -> float | None: ...
    # seconds since a "YYYY-MM-DD HH:MM UTC" text (Progress.updated, or a cached claim's `updated`); None for any
    # other value (UNKNOWN, "", not a str); a naive `now` is read as UTC, as claims.age_s does
def is_stale(updated: object, stale_h: int, now: datetime) -> bool: ...   # age_s > stale_h * 3600; False when None
```

They take the `updated` text, not a `Progress`, because `snapshot` has only the cached claim dict.

**C4. `backlog.py`**:

```python
TAKEN_BOARDS = ("carries the in-progress tag, but no run on this machine is working on it: someone else may be. "
                "Remove the tag on Azure Boards to free it")         # TAKEN's Boards wording (claims off)
ISSUE_RESPONSIBILITY_BOARDS = "Azure Boards work item AB#{number}"  # ISSUE_RESPONSIBILITY's Boards wording

def sync_on(cfg) -> bool: ...
    # pure over cfg: cfg.issues.sync_label != "" unless cfg.hosts.tracker == "azure_boards", then
    # cfg.azure_boards.sync_tag != ""; the Azure switch is sync_issues' check, not this one's
def ref_text(cfg, number: str) -> str: ...          # "AB#N" when cfg.hosts.tracker == "azure_boards", else "issue #N"
def issue_module(cfg, number: str) -> str: ...      # "ab-N" there, else ISSUE_MODULE.format(number=N)
```

`sync_issues`, `_synced`, `_taken_now`, `_refuse_taken`, `_issue_blocker`, `_issue_run_params` and `snapshot` keep
their signatures. The helpers that take `pic` and no `cfg` (`_issue_blocker`, `_refuse_taken`) read two new keys of
`_picture(cfg, repo)`: `boards` (bool, `cfg.hosts.tracker == "azure_boards"`) and `claims` (bool,
`cfg.backlog.claims`). Every derived-module lookup that formats `ISSUE_MODULE` today (the card's `module`,
`add_issue_item`'s id, the module-to-issue reverse lookup) calls `issue_module` instead.

A Boards card is an `issue:<N>` card with the GitHub card's keys and values (its label `AB#N · <title>`) plus:

| Key | Type | When |
|---|---|---|
| `epic` | bool | always on a Boards card |
| `by`, `run`, `phase`, `updated` | str | a taken card whose entry has a `claim`: its four values |
| `age_s` | int or `None` | the same: `claims_boards.age_s(updated, now)`, rounded, as `_claim_fields` does |
| `stale` | bool | the same: `claims_boards.is_stale(updated, cfg.backlog.claim_stale_h, now)` |

The four claim keys, `age_s` and `stale` are the names and types the remote-claim card (`_claim_fields`) already uses,
so `board.js` reads one shape. A taken card's `status` is `taken` and its `note` is C8's text; a GitHub card gains no
key.

**C4b. `module_queue.py`**:

```python
def issue_of_module(module: str, *, boards: bool = False) -> str | None: ...
    # "ab-<N>" when boards, else "issue-<N>" (today's); the other form is None
def issue_is_closed(cfg, repo, number) -> tuple[bool | None, str]: ...   # signature unchanged
```

`done_reason` passes `boards=cfg.hosts.tracker == "azure_boards"`, so a module `ab-<N>` whose work item is
closed is `finished.ISSUE_CLOSED`, as `issue-<N>` is on GitHub; this is what `AzureTracker.issue_state` (C2) serves.
On Boards, `issue_is_closed`'s `(None, why)` text is `Azure Boards gave no state for AB#N`, and an `AdoError` is
`(None, <kind>)`.

**C5. `backlog_import.py`**:

```python
def run_boards(cfg, repo, dry_run: bool) -> tuple[list[str], list[str], int]: ...   # section 6: (stdout, stderr, exit)
```

Like `run`, it returns `(stdout lines, stderr lines, 0)` when it wrote, had nothing to add, or ran dry, and raises
for a refusal, which `flow.py`'s `backlog` handler prints as `error: …` with exit 1: section 6's refusals and the
grammar text are `ValueError`, a changed file is `backlog_file.Stale`, and an `AdoError` from the read is re-raised
as `ValueError("could not read Azure Boards: <kind>")` (`<kind>` from `ado_http.KINDS`, never the error's own text).
Nothing is written before the read and the plan both succeed.

**C6. `detect.py`**:

```python
PIPELINES = ("azure-pipelines.yml", "azure-pipelines.yaml")
PIPELINES_DIR = ".azure-pipelines"
def _pipeline_gates(name: str, text: str, notes: list[str], gates: _Gates) -> None: ...
```

`Detected` is unchanged. `init` gains the `backlog: {claim_ref: branch}` lines (section 7).

**C7. Doctor rows:** `ado claims branch`, `ado claims policy`, `ado boards` (section 8), each a `doctor.Check`
with those exact names. The claim prefix is `claims._PREFIX["branch"]` (`refs/heads/agentflow/claims/`).
`ado claims policy` fails when an enabled configuration has a scope on this repository (its `repositoryId` is the GUID
or unstated) that covers some claim branch: `_scope_holds(scopes, guid, prefix)` (a prefix scope above the claim
prefix), or a scope whose `refName` starts with the prefix (case-insensitive; an exact or prefix scope inside it),
through one new pure helper beside `_scope_holds`:

```python
def _scope_touches(scopes: object, guid: str | None, prefix: str) -> bool: ...   # never raises
```

**C8. Messages** (fixed texts; `<name>` cleaned as in A6):

| Where | Text |
|---|---|
| card label | `AB#N · <title>` |
| taken card, held | `taken by <by>: run <run>, phase <phase>, updated <updated>` (`, stale` appended when stale) |
| taken card, unknown owner | `taken by unknown owner (no agentflow progress comment)` |
| taken card, claims off (`note`) | `TAKEN_BOARDS` (C4) |
| Start refused, taken, claims on | A6's C8 "start refused, held" (from the cached `claim`; `<time>` is its `updated`) and "start refused, no comment" (`claim` is the unknown owner) texts |
| Start refused, taken, claims off | `AB#N ` + `TAKEN_BOARDS` |
| Start refused, closed | `AB#N is closed on Azure Boards` |
| Start refused, blocked | `AB#N is blocked: runs after AB#M (open)[, AB#K (open)]` |
| Start refused, dependencies unread | `AB#N: its dependencies could not be read: <note>` (`<note>` one of `backlog.UNKNOWN_REASONS`) |
| every other text of `backlog.py` that names an issue | today's text with `ref_text(cfg, N)` (or `pic["boards"]`'s) for `issue #N`, the rest unchanged |
| sync note, failed | `Azure Boards not updated: <reason>` |
| sync note, capped | `only the first 100 work items[ tagged <tag>] are shown` (`<tag>` as `repr`, as GitHub's `labelled <label>`) |
| sync note, comments | `the progress of <k> taken work items could not be read` |
| sync notes, joined | `"; "`-joined in this order: capped, comments (GitHub's join) |
| a refused grammar (sync note, `doctor`, import) | `azure_boards.<key> cannot be used in a query: <why>` |
| `module_queue.issue_is_closed`, no state | `Azure Boards gave no state for AB#N` |
| `validate`, `claim_ref` | `must be branch on an Azure Repos forge: Azure Repos is not known to keep refs/agentflow/claims over git (proposal §7b)` |
| import, read failed | `could not read Azure Boards: <kind>` (C5) |
| import, unreadable predecessors | `AB#N: its predecessors could not be read, so depends_on is empty` (C1 `import_plan`) |
| import refusals and other notes | section 6's texts |

`<reason>` is an `AdoError` kind (`ado_http.KINDS`) or a fixed text. No message carries a token, an email address,
a reply body or a WIQL string.

**C9. Azure REST calls** (all through `ado_http.request`, project-scoped unless marked):

| Purpose | Call | api-version | Body / query |
|---|---|---|---|
| the ids | `POST wit/wiql` | `7.1` | `{"query": <wiql>}`, `$top` |
| the items | `POST wit/workitemsbatch` | `7.1` | `{"ids", "$expand": "Relations", "errorPolicy": "Omit"}` (Assumption 2) |
| the linked items outside the list (sync, import; `status`'s predecessors) | `POST wit/workitemsbatch` | `7.1` | `{"ids", "fields": ["System.Id", "System.WorkItemType", "System.State"], "errorPolicy": "Omit"}`, at most `PREDECESSORS_MAX` ids (`REFS_MAX` for `status`) |
| a start's fresh check (`status`) | `GET wit/workitems/{N}` | `7.1` | A6's `read_item` |
| a type's states | `GET wit/workitemtypes/{type}/states` | `7.1` | A6's call and cache |
| the types (doctor) | `GET wit/workitemtypes` | `7.1` | — |
| a tagged item's progress | `GET wit/workItems/{N}/comments` | `7.1-preview.4` | A6's call |
| Create branch (doctor) | `POST _apis/security/permissionevaluationbatch` (organization, `project=False`) | `7.1` | Assumption 2 |
| claim branch policies (doctor) | `GET policy/configurations` | `7.1` | A5's read, shared |

Nothing parsed from a reply becomes a path, an argv element or a URL the engine follows. The one reply value that
enters a WIQL is a closed state name (section 2), and only after `type_problem` and `quote()` (C1 `wiql`); a work
item id from the WIQL reply enters only a batch's `ids` list, as an int checked by A6's number grammar.

**C10. Command line.**

| Command | Contract |
|---|---|
| `agentflow backlog import --from azure-boards [--dry-run]` | `--from` (`dest="source"`, default `None`) takes only `azure-boards` (argparse `choices`, exit 2 otherwise); without `--from`, today's import, unchanged; with it, `backlog_import.run_boards` (C5), its stderr lines printed to stderr as today's notes are |

No dashboard route is added: the cards come through the existing Backlog snapshot and Start.

**C11. `config.AzureBoardsPolicy`** (the seven fields after A6's four; a wrong-typed value loads as its default):

```python
area_path: str = ""
team: str = ""
iteration: str = ""                    # "", "@CurrentIteration" or a path
types: tuple[str, ...] = ("User Story", "Product Backlog Item", "Requirement", "Issue", "Bug")
sync_tag: str = ""                     # "" off, "*" every matching item, else a tag
type_lanes: dict[str, str] = field(default_factory=lambda: {"Bug": "bug"})   # as IssuePolicy.lane_labels
tag_lanes: dict[str, str] = field(default_factory=dict)
```

`validate` keeps section 10's rules, and names a key as `azure_boards.<key>`.

### Contracts this module needs

- A2's `ado_http.request`/`AdoError`/`redact`, `integrations_run.connection_for`/`resolve`, the switches and parking.
- A5's `doctor._ado_configs` and `_scope_holds`.
- A6's `AzureTracker` (`web_url`, `comments`, `_states`, `read_item`), `claims_boards.Progress`/`newest_progress`/
  `clean_name`, `claim_sync.place`, A6's C8 refusal texts.
- `backlog_file.append_item_text`/`render`/`Stale`, `safeio.write_new`, `module_queue.issue_ref_done`.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_boards_sync.py agentflow/tests/test_tracker_azure.py agentflow/tests/test_claims_boards.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py agentflow/tests/test_backlog_import.py agentflow/tests/test_detect.py agentflow/tests/test_init.py agentflow/tests/test_doctor.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_plug_and_play.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the exact existing test files; the names above stand for wherever the Backlog, import, detect, init
and doctor are tested today.)

## Project structure

```
agentflow/boards_sync.py           → C1 (new, pure)
agentflow/tracker_azure.py         → C2
agentflow/claims_boards.py         → C3
agentflow/backlog.py               → C4, sections 1, 3-5
agentflow/backlog_import.py, flow.py → C5, C10
agentflow/detect.py, init.py       → C6, section 7
agentflow/doctor.py                → C7
agentflow/integrations.py          → UnbuiltTracker trimmed, NOTE_NO_CARDS
agentflow/config.py, config_edit.py, defaults/config.yaml → section 10, the claim_ref error
agentflow/dashboard.py, dashboard_ui/board.js → sync_on, the Epic badge and claim lines
agentflow/tests/fake_ado.py        → WIQL (records the query), workitemsbatch, workitemtypes, permission evaluation
agentflow/tests/fixtures/repos/azure/ → a toy repository with azure-pipelines.yml and .azure-pipelines/ci.yml
agentflow/tests/test_*.py          → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md,
docs/specs/agentflow-azure-devops-proposal.md
```

## Testing strategy

No test calls Azure or GitHub. Every Azure test uses `fake_ado.FakeAdo` with the `AGENTFLOW_ADO_BASE` seam and the
sentinel token.

- **`fake_ado.py`** gains a WIQL route that records the query text and answers from scripted ids (honouring `$top`),
  `workitemsbatch` (fields, relations, `null` for an omitted id, the predecessor form), `workitemtypes`, the permission
  evaluation (allow, deny, 401), and a scripted failure per route.
- **`test_boards_sync.py`** (pure):
  - `wiql` for every combination of `area_path`, `iteration` (`""`, `@CurrentIteration` with and without a team, a
    path), `sync_tag` (`*`, a tag), closed states (none, several). Each result is checked by a small tokenizer: the
    tokens outside string literals equal the template's, whatever the values.
  - Hostile values: `'`, `''`, `']`, `\`, `..`, a leading or trailing `\`, an empty segment, 15 levels, a newline, NUL,
    `--`, `/*`, `@project`, `) OR 1=1`, unicode look-alikes. Each is refused by its grammar (no query) or appears only
    inside one literal.
  - `entries` over a table: lanes (`tag_lanes` order beats `type_lanes`, a missing lane skipped, the fallback, no
    lane → left out), epic types, the in-progress tag (folded), predecessors in and out of the list, an unparseable
    relation URL, a relation on another host, more than `REFS_MAX`, an M past the cap, a closed and a removed
    predecessor, a `null` item, a duplicate id, an id not asked for, a title with markup and control characters, a
    non-list reply.
  - `import_plan` over section 6's table, depends_on mapping to an existing item with another id and to a new one, a
    predecessor not in the file, a skipped predecessor, idempotence (the plan for a file that already holds every
    item is empty).
  - `cached_claim` and `_synced` over hostile cache entries (bad URL, URL of another number, a `claim` with a path, a
    long run id, a non-bool `epic`).
- **`test_claims_boards.py`**: `age_s`/`is_stale` at the boundary, with `UNKNOWN`, with a future time.
- **`test_backlog.py`** (fake server, one test per acceptance criterion): (1) matching stories become cards with the
  right lane, epic flag and blocked-by, labelled `AB#N`, and a card's Start creates a run whose claim lands on the
  work item (A6's flow); (2) a card held by another run shows owner, phase and updated, goes stale after
  `claim_stale_h`, and its Start is refused with A6's text; a tagged item with no progress comment shows the unknown
  owner, is never stale and is refused; (3) a failed WIQL or batch keeps the last list and sets the note; a changed
  filter drops the cached list; (4) `_taken_now` refuses a closed item and a blocked one, and leaves a tagged one to
  A6's take; (5) with Azure off, no request reaches the fake server and no Azure module is in `sys.modules`; (6) a
  GitHub pack's cards, notes and `gh` argv are unchanged.
- **`test_backlog_import.py`**: a first run appends the items and prints the counts; a second run prints `nothing to
  add` and the file's bytes are unchanged; `--dry-run` writes nothing; each refusal; a file changed between read and
  write is `Stale` and unwritten; no file → created.
- **`test_detect.py`**: a table of pipeline files (top-level steps, jobs, stages; `script`, `bash`, `pwsh`, `task`,
  `template`, `checkout`; `condition`, `continueOnError`, a matrix, a deployment job; `${{ }}`, `$[ ]`, `$(var)`;
  `trigger: none` alone and with `pr: none`; `extends:`; oversized files; YAML aliases) with the exact gates and notes.
- **`test_plug_and_play.py`**: `init` on the new `fixtures/repos/azure` toy repository proposes its pipeline gates,
  and, with an Azure Repos `origin`, the `claim_ref: branch` lines.
- **`test_doctor.py`**: each row's ok, fail and warn cases against the fake server; no row when its condition does not
  hold.
- **Validate and config edit:** each key's valid and invalid values; `sync_tag` equal to `in_progress_tag`; the
  `claim_ref` error in exactly D4's case; no Boards message with Azure off or on a GitHub tracker; a
  `test_config_edit.py` case per key; playbook §14 lines present.
- **Unchanged GitHub:** explain golden files byte-identical; every `gh` argv and GitHub card assertion unchanged.
  Assertion edits allowed: the tests asserting `UnbuiltTracker.issue_state` for Boards and `NOTE_NO_CARDS`'s text.
- **Secrets:** after each Azure test, `fake_ado.leaks` over the run dir, the state dir (`backlog_state.json`
  included), captured argv and the agent and gate env finds no sentinel.

## Boundaries

- **Always:** the engine builds the WIQL from checked, quoted values; every Azure call goes through `ado_http`; work
  item titles, tags, relations and comments are untrusted (checked, cleaned, capped, set as text in the page); a sync
  failure keeps the last list, sets the note and never raises; GitHub behaviour is unchanged; plan and review with
  `security-and-hardening` and the `security-auditor` agent (`detect.py` and `init.py` are in the overlay's paths, and
  the work builds a query from pack values and reads hostile replies).
- **Ask first:** writing anything to Boards from the Backlog other than A6's claim; any config key beyond section
  10's seven; a fourth PAT scope; following `template:` or reading `variables:` in a pipeline file; any change to the
  engine floor.
- **Never:** splice a pack value into WIQL unquoted or unchecked; let a reply's text become a path, argv, URL or WIQL
  value; take over a taken or stale item automatically; run anything `detect` reads; commit `backlog.yml` from
  `backlog import`; show an email address; let an agent or a gate call Azure DevOps; edit `.agentflow/**` in a run.

## Success criteria

- [ ] On the fake server, matching stories appear as cards with the right lane, epic flag and blocked-by, and a
      card's Start runs A6's flow.
- [ ] A card claimed by another developer shows owner, phase and stale state, and Start is refused; a tag with no
      progress comment shows the unknown owner and is refused.
- [ ] Hostile pack values (quotes, `]`, `\`, path tricks, newlines) can't change the WIQL's structure.
- [ ] `backlog import --from azure-boards` writes `backlog.yml` once; running it again adds nothing and leaves the
      file's bytes unchanged.
- [ ] `init` in a toy repository with `azure-pipelines.yml` proposes its gates; on an Azure Repos `origin` it
      proposes `backlog.claim_ref: branch`, and `validate` errors in D4's case.
- [ ] The three doctor rows behave as section 8 says.
- [ ] Four obligations per new key, version `3.69`, and a `CHANGELOG.md` line naming the `claim_ref` error; GitHub
      unchanged (golden files, argv, cards); the sentinel token appears nowhere; `uvx ruff@0.17.4 check .` passes.

## Out of scope (deferred)

- Writing anything to Boards from the Backlog except A6's claim (the issue's own boundary).
- A0 check 2 (custom refs over plain `git`): a by-hand probe; it can only relax D4 later (D5).
- `agentflow backlog list` showing Boards claims of `issue:`-backed items: the Board shows them; the list keeps git
  claims only.
- More than 100 cards (D1), paging the WIQL, or a per-pack cap.
- Mapping Azure Pipelines tasks (`DotNetCoreCLI@2`, `Npm@1`, …) to commands, following `template:`, reading
  `variables:` (D8).
- Residual findings as work items, repository badges, playbook §19: **A8**.
- Settings form fields for the Boards keys (D15).

## Decisions

| # | Decision |
|---|---|
| D1 | One sync reads at most the shared `backlog.ISSUES_MAX` (100) work items, so the "only the first N shown" note and the progress-comment read budget match GitHub's; the proposal's "200" is corrected. (idea q1) |
| D2 | `backlog import --from azure-boards` runs a fresh read with the card sync's own WIQL and filters, and refuses with a fix line while `sync_tag` is `""`. (idea q2) |
| D3 | Import maps a predecessor to whichever `backlog.yml` item holds its number (imported now or before, any id); a predecessor not in the file is dropped and named; an `ab-<n>` id used by an item for another or no work item skips that entry with a note. (idea q3) |
| D4 | `validate` requires `backlog.claim_ref: branch` only when the forge is `azure_repos`, Azure DevOps is on, `backlog.claims` is on and the work source is `backlog`; `init` proposes `branch` for every Azure Repos repository; the CHANGELOG names the new error. (idea q4) |
| D5 | A7 ships with D13 of the proposal (branch required); A0 check 2 stays open and can only relax the rule later. (idea q5) |
| D6 | Doctor's Create branch check is best effort through a read-only permission evaluation; a token whose scopes refuse it gets a `not checked` warning, and no fourth scope is asked for. The claim-branch policy check reads `policy/configurations` as the merge-method row does. (idea q6) |
| D7 | A tagged item with no readable progress comment is taken, owner and phase `unknown`, Start refused, never stale; freeing it stays `backlog release --work-item N`. (idea q7) |
| D8 | `detect` reads only script-family steps (`script`, `bash`, `pwsh`, `powershell`) of pipelines that can run for a PR or a push, like GitHub `run:` steps; tasks are not mapped; `template:` is never followed; a step using `${{ }}` or `$[ ]` (and `$(...)`, section 9) is skipped with a note. (idea q8) |
| D9 | The query builder, grammars, entry parsing and import plan live in a new pure module, `boards_sync.py`; `tracker_azure.py` stays the only Boards module that calls Azure. |
| D10 | The WIQL excludes the closed (`Completed`/`Removed` category) states of the synced types, read once per type, so its first 100 ids are open items; the batch reply is filtered by category again. |
| D11 | On a Boards tracker, a card's derived module is `ab-<N>` (GitHub keeps `issue-<N>`), so a Board start, `backlog import` and A6's claim item agree on the id. |
| D12 | Import adds only items in the module lane; other lanes stay Backlog cards, as `add_issue_item` (the Board's "Add to backlog") already refuses them, because a file item outside the module lane can't start from the Board. (Resolved Q2) |
| D13 | Import appends to the work tree's `backlog.yml` in one sha-checked edit and commits nothing, as `backlog add`, the Board's "Add to backlog" and today's import do; `backlog_writes` is the runner's in-run commit path and needs a run. (Resolved Q1) |
| D14 | `_taken_now` on Boards reads the item itself (`AzureTracker.status`); with claims on, a tagged item is left to A6's `take`, which refuses with the holder's name and handles a race. |
| D15 | The seven new keys are `_PROTECTED_KEYS` entries, edited by hand like A6's (A6 D15). |
| D16 | `boards_keys` runs only with Azure DevOps on (proposal D24), for A6's keys and the new ones alike. |
| D17 | The progress comments are read only with `backlog.claims` on; with claims off the tag is a marker and the card says so. |
| D18 | The Boards cache is keyed by `cache_key(policy)`, the fingerprint of the pack's WIQL filter with a fixed project stand-in and no closed states, so a changed filter drops the old list at the next read and `_synced` can recompute the key from `cfg` alone. (Resolved Q3) |

## Open Questions

None open.

**Resolved (2026-12-11, grilling, each as recommended)**

- **Q1 — Where `backlog import --from azure-boards` writes.** Append to the work tree's `backlog.yml` in one
  sha-checked edit and commit nothing, as `backlog add`, the Board's "Add to backlog" and today's import do. The
  proposal §4b's "through the same `backlog_writes` path" is corrected (section 6's write, D13, section 11);
  `backlog_writes` is the runner's in-run commit path and needs a run.
- **Q2 — Work items outside the module lane.** Import adds only module-lane items; the others stay Backlog cards and
  each is named in a skip note (section 6, D12), as the Board's "Add to backlog" already refuses them.

**Resolved (2026-12-11, human answer while planning, as recommended)**

- **Q3 — What the Boards cache key covers.** `cache_key(policy) = fingerprint(wiql(policy, "project", ()))`: the pack's
  filter with a fixed project stand-in and no closed states. `read_cards` returns it and `_synced` recomputes it from
  `cfg` alone (it has no repository and no network), so a changed type, area, iteration, team or tag still drops the
  list at once (section 1, C1, C2, D18). Reading the project from `origin` and caching the closed states was refused.

**Resolved (2026-12-11, API review)**

The API review added no question; the grilling's Q1 and Q2 are resolved above. It checked C1–C10 against the
design sections, A6's provided contracts (`docs/specs/agentflow-issue-160.md` C2–C9) and the code they name
(`backlog._parse_issues`/`_synced`/`_taken_now`/`_refuse_taken`/`_issue_blocker`/`_claim_fields`/`snapshot`,
`tracker_azure`, `claims_boards`, `module_queue.issue_of_module`/`issue_is_closed`, `doctor._scope_holds`,
`backlog_import.run` and `flow.py`'s `backlog` handler). No other spec names `issue-161` in its "Contracts this module
needs". No route is added, and the Backlog snapshot keeps its one audience. What it made exact, without changing a
decision:

1. A WIQL took reply values the old C9 sentence said it never takes: the closed state names. They now pass
   `boards_sync.type_problem` before `quote()` (C1, C9, section 2).
2. `boards_sync.predecessors(reply, host)` could not tell "outside the list" without the list, and the second batch
   also serves Successors. It is now `linked_outside(reply, wanted, host)` (C1, C9).
3. `entries`' order, keys and value types, `claim` filled by the sync, `cached_claim`'s shape and `UNKNOWN_CLAIM`
   (C1), and `import_plan`'s rule for an entry whose predecessors are unknown (C1, C8).
4. `read_cards` returns the fingerprint too, so `sync` and import build the WIQL once (C2). `status` names its
   reads and how they fail. `Item` gains `predecessors` and `predecessor_bad`, with defaults (C2).
5. `claims_boards.age_s`/`is_stale` take the `updated` text, because `snapshot` has only the cached claim (C3).
6. `sync_on` is pure over `cfg`; `_refuse_taken`/`_issue_blocker` keep their signatures and read
   `pic["boards"]`/`pic["claims"]`; `TAKEN_BOARDS` and `ISSUE_RESPONSIBILITY_BOARDS` are named. A Boards card's
   extra keys reuse `_claim_fields`' names and types (C4).
7. `AzureTracker.issue_state`'s only caller, `module_queue.issue_is_closed`, is reached through `issue_of_module`,
   which matches only `issue-<N>`. With D11's `ab-<N>` it gains `boards=` (C4b), so a closed work item is done
   evidence for its module, as on GitHub.
8. Import errors: `ValueError`/`Stale` raised for `flow.py`'s `error: …` exit 1, and an `AdoError` reduced to its
   kind (C5, C8). `--from` is `dest="source"` (C10).
9. `ado claims policy` also fails for a scope inside the claim prefix, which `_scope_holds` alone misses
   (`_scope_touches`, C7, section 8).
10. The start refusals for claims on and off, the unreadable-dependencies text, the capped note's `repr` and the
    note join order (C8). The seven `AzureBoardsPolicy` fields and their types (C11).

No decision record covers these contracts, and none is changed.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
The work touches the security overlay's paths (`detect.py`, `init.py`), builds a query from pack values and reads
hostile replies and pipeline files, so the plan adds `security-and-hardening` and the review uses the
`security-auditor` agent.
