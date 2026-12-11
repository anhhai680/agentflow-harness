# Spec: Azure DevOps — findings as work items, host badges and the playbook chapter (Azure DevOps A8) — V1

Status: proposed

**Depends on:** issue-161

Module `issue-162`, from GitHub issue #162 ("Azure DevOps: findings as work items, host badges and the playbook
chapter (Azure DevOps A8)"). It is slice **A8** of `docs/specs/agentflow-azure-devops-proposal.md` (approved
2026-12-09): §2 "Pack (`.agentflow/config.yaml`), new keys" (`azure_boards.finding_type`) and "Dashboard"
("Repository badge"), §4e "Residual findings", §8 "Doctor", §9 "Mixed workspaces", "Testing strategy" ("Mixed
workspace", "Switches"), "Boundaries" and the Rollout row "A8". That proposal is the design; this spec settles what A8
builds of it. A8 closes v1 of the Azure DevOps integration; A9 (Entra tokens) is the next slice and not part of it.

It builds on A2 (`integrations.py`, the switches, parking, `repo_context.parked_line`, `/api/repos`' `hosts` and
`parked` fields, `repos.js`' `parkedBadge`), A6 (`tracker_azure.AzureTracker`: `patch_item`, `read_item`, `web_url`,
`link_pr`, `_tag`, the `/rev` test) and A7 (`boards_sync.type_problem`/`path_problem`, `doctor._ado_boards_row` and its
`wit/workitemtypes` read, the Board's `AB#N` card label and "Work item ↗" link).

The run's idea step asked seven questions (the run's `questions.md`), each answered as recommended. They are D1 to D7
under "Decisions"; the decisions this spec adds are D8 onwards. In short:

- On an Azure Boards tracker, `autonomy.residual_findings: issue` files each owed `medium`/`high` finding as one work
  item of type `azure_boards.finding_type` (default `Task`), tagged `agentflow:review-finding` and `severity:<level>`,
  with an escaped HTML description, a `Hyperlink` to the PR, and a `Parent` link to the run's work item (a `Related`
  link when that item is an epic type or Azure refuses the parent). A failure to create it stops the run as
  `finding_untracked`, as on GitHub.
- The workspace picker, the Backlog and the run page show each repository's forge and tracker as badges (`GitHub`,
  `Azure Repos`, `Azure Boards`), next to A2's parked badge; a work item card's `AB#N` links to Boards.
- `status --all` and `doctor --all` print each repository's host under its header.
- The playbook gains §19 "Azure DevOps", and §14 a line for `azure_boards.finding_type` (and any A2–A7 key still
  missing one).
- An end-to-end test runs a workspace of one GitHub and one Azure repository under each switch combination.

## Objective

After A7, a team on Azure Boards can start runs from its work items and see them on the Board, but three things still
assume GitHub:

1. **Residual findings.** The engine's default `autonomy.residual_findings` is `issue`, and on an `azure_boards`
   tracker `validate` refuses it with `integrations.NOT_YET_FINDINGS` (`config.py`, `integrations`), so every Boards
   pack must choose `human` or `carry`; a run that somehow reaches `file_findings` gets
   `UnbuiltTracker.create_issue`'s `HostError` and stops as `finding_untracked`. A Boards team can't let a run go on
   and track what review left open in its own backlog.
2. **Which host is which.** `/api/repos` already returns each repository's `hosts` and `parked` line, and the picker
   shows a parked badge, but nothing shows whether a usable repository is GitHub or Azure. `status --all` and
   `doctor --all` print a header per repository with no host.
3. **Docs.** The Azure facts are spread over §8, §12, §13, §14 and §16 of the playbook; there is no one chapter a
   person setting up Azure DevOps reads from start to end.

A8 closes these, so v1 works for a workspace that mixes GitHub and Azure DevOps end to end.

**User:** a developer whose team plans in Azure Boards and lets runs go on past a review's leftover findings; anyone
with a workspace that mixes GitHub and Azure repositories who has to tell them apart on the dashboard and in the CLI;
the person turning Azure DevOps on for the first time.

**Success:**

- On the fake Azure server, a run with `autonomy.residual_findings: issue` on a Boards tracker files each owed finding
  as a work item, parented to the run's work item and linked to the PR, and the PR body links each as `AB#N`. A failed
  create stops as `finding_untracked`; `retry` files what is still owed; `approve` waives it.
- Badges render for GitHub, Azure and parked repositories; every label is set as text (no `innerHTML`).
- `status --all`, `doctor --all` and the dashboard's workspace routes show each repository with its own host, under
  every switch combination.
- Playbook §19 exists and §14 covers every key the Azure slices added.
- GitHub repositories are unchanged: the same `gh` argv, the same issue body, the same events (apart from the
  additive fields below), explain golden files byte-identical.

## Assumptions

1. A7 is merged (engine `3.69`); this PR bumps to `3.70` (or past whatever `main` holds when it ships).
2. Azure DevOps REST API `7.1` is the contract. The calls A8 adds, all through `ado_http.request`:
   - `POST {project}/_apis/wit/workitems/${type}` with a JSON Patch body (`application/json-patch+json`) to create a
     work item. `ado_http` encodes each path segment, so `$Task` goes as `%24Task`; the plan confirms Azure accepts the
     encoded form (or pins the one path segment that may carry a literal `$`, with the type name itself still checked
     by `boards_sync.type_problem`).
   - A6's `PATCH wit/workitems/{id}` (`patch_item`, under the `/rev` test) to add the parent or related link.
   - A6's `GET wit/workitems/{id}?$expand=relations` (`read_item`) for the run's work item (its type, rev and area).
3. The relation types are `System.LinkTypes.Hierarchy-Reverse` (the new item's parent), `System.LinkTypes.Related` and
   `Hyperlink`; a work item relation's `url` is `<base_url>_apis/wit/workItems/<N>`, built from the connection and the
   checked number. A work item can have at most one parent: Azure refuses a second, and refuses a parent link its
   process's hierarchy rules forbid (both as a 400).
4. A `Hyperlink` relation to a PR does not make the item one of the PR's "linked work items", so Azure Repos'
   `transitionWorkItems` (A5's completion with `complete_on_merge`) never completes a finding. Only `workItemRefs` or an
   `ArtifactLink` would.
5. `System.Description` is an HTML field present on every work item type of the four inherited processes (Basic,
   Agile, Scrum, CMMI); `System.Tags` takes `; `-separated tags; `System.AreaPath` takes a path under the project.
6. Every reply is untrusted JSON (A2's caps, depth guard and redaction apply), and every finding text is a model's
   (untrusted), as on GitHub.

## Design

### 1. Filing a finding through the tracker seam (`tracker.py`, `finding_issue_lane.py`; proposal §4e)

`finding_issue_lane.FindingIssueLane.file_findings` keeps its flow (owed findings, the vuln/security refusal,
`_attempts`, `_labels`, one filing per finding, the PR body rewrite, `finding_untracked` for what is unfiled). What
changes is the one host call:

- The `Tracker` protocol replaces `create_issue(repo, title, body_file, labels) -> str` with
  `file_finding(repo, filing) -> Filed` and two class attributes, `finding_format: Literal["markdown", "html"]` and
  `ref_prefix: Literal["#", "AB#"]` (how a person writes one of the tracker's item numbers). `create_issue` has no
  caller outside the lane and the tests, so it leaves the protocol; `tracker_github.GitHubTracker.create_issue` stays
  as the method GitHub's `file_finding` wraps. `UnbuiltTracker.create_issue` and `integrations.NOT_YET_FINDINGS` are
  removed (and the `AzureTracker` docstring's line about them).
- The lane writes the body with the renderer the tracker's `finding_format` names (`"markdown"`: `finding_issues.body`
  to `run.dir / "finding-issues" / f"{digest}.md"`; `"html"`: the new `finding_issues.html_body`, section 2, to
  `… / f"{digest}.html"`) through `safeio.write_text`, and passes a `Filing` (C1): the title, the body file, the
  labels (those `_labels` made usable, in `finding_issues.labels` order, as a tuple), the parent and the PR URL
  (`state["pr_url"]`, or `""`).
- **The lane never names a host (D8).** The parent is `str(params["issue"])` when the run's `params.issue` is set,
  else `""`, on every tracker: GitHub's `file_finding` ignores it, and on Boards an `issue` that is not a work item
  number is refused by `read_item` (section 3, step 1: `link: "failed"`). The body's `ctx["source"]` is
  `f"{host.ref_prefix}{params['issue']}"` when `params.issue` is set, else `f"Backlog item {params['module']}"` when
  `params.module` is set, else `""` (GitHub's text is unchanged: `#N`).
- `Filed` carries the item's `number` (an `int`, so `finding_issue_opened.issue` keeps its type), its `url` (the issue
  URL, or `AzureTracker.web_url`, never a URL from a reply), `link` (`""` on GitHub; on Boards `parent`, `related`,
  `none` or `failed`, section 3) and `error` (`""` unless `link == "failed"`: `str()` of the `AdoError` or `ValueError`
  that failed the link, whose text `ado_http` has already redacted).
- The lane emits `finding_issue_opened` with its fields as today (`digest`, `issue`, `url`, `key`, `severity`) plus
  `link`, and, when `link == "failed"`, one `finding_link_failed` event (`digest`, `error[:ERROR_CAP]`) after it.
  Neither stops the run (D3).
- `finding_issue_failed` and the `finding_untracked` stop are unchanged; the stop's summary loses "GitHub":
  `f"{n} finding(s) could not be filed as issues or work items."`, and the security/vuln summary reads "…they are not
  filed as issues or work items here." Neither names a host.
- `finding_issues.issue_number(url)` is no longer called by the lane (it reads `Filed.number`); `GitHubTracker
  .file_finding` calls it on the URL `gh` printed, so anything but an `ISSUE_URL` stays a `ValueError` (a failed
  filing).

`GitHubTracker.file_finding` ignores the parent and the PR URL (the PR body links the issue, as today), so GitHub's
`gh` argv, body bytes and events are unchanged apart from the additive `link: ""` field.

### 2. What a Boards finding holds (`finding_issues.py`, pure; D1, D2, D4)

- **Title.** `finding_issues.title(finding)` as on GitHub: one line, at most `TITLE_CAP` (80) characters, made by
  `_inline` (Azure's 255 limit is never reached). `System.Title` is plain text.
- **Tags.** `labels(finding)`: `agentflow:review-finding` and `severity:<level>`, the GitHub label names, written as
  one `System.Tags` value joined by `; ` (each checked by A6's `_tag`: one non-empty name with no `;`). No process
  field (Severity, Priority) is written (D2).
- **Description.** The new pure `html_body(finding, ctx) -> str` renders the same facts as `body`, as HTML whose every
  tag is runner-written and every value escaped (D1):
  - a `<ul>` of `<li>Severity: …</li>`, Place, Step, Run, Pull request, Source and Fix attempts, each value through
    `html.escape(..., quote=True)` after `_inline`; the pull request is text, never an `<a>` built from a value;
  - the finding's text in one `<pre>`, escaped, cut at `TEXT_CAP`, with the `(cut at … characters)` note when cut;
  - the marker as an HTML comment whose run id and digest pass a fixed allow-list (`[A-Za-z0-9_.:-]`, every other
    character replaced by `_`, each run of `-` cut to one and no `-` at either end), so no value can hold `--` or
    close it. Nothing in the engine reads the marker;
    events are the record.
  - `ctx["source"]` is `AB#N` on a Boards tracker (`#N` on GitHub, `Backlog item <id>`, or none), set by the lane.
  The result has no `<a`, `<script`, `<img`, `style=` or `on…=` and no unescaped `<`, `>`, `&` or `"` from a value; a
  test checks this over hostile texts.
- **Area Path.** The run's work item's `Item.area` when it is not `""` and `boards_sync.path_problem` finds nothing,
  else `azure_boards.area_path` when not `""`, else no `/fields/System.AreaPath` op (the project default). With no
  parent, or a parent whose read failed, the parent's value is `""`. The parent's value is reply text, so it is
  checked before it is sent and never used in a query, path or URL (D4).
- **Iteration.** Never written (D4).
- **Type.** `azure_boards.finding_type` (D6).

### 3. Creating it and linking it (`tracker_azure.py`; D3, D9, D10, D11)

`AzureTracker.file_finding(repo, filing)`:

1. **The parent's facts.** With a parent, `read_item(parent)` once (type, area path; `Item` gains `area: str = ""`,
   the last field, read by `_item` as `_clean(fields.get("System.AreaPath"), _LINE_MAX)`). A failed read (`AdoError`,
   including `_number`'s `refused` for a parent that is not a work item number) is not a failed filing: the item is
   created with no parent link and returns `link: "failed"` with that error.
2. **Create.** `self._call("POST", ["wit", "workitems", "$" + finding_type], body=ops, patch=True)` (the type is one
   segment, so `$` is sent as `%24` and no `/` or `?` of a type name can start another part of the URL), where `ops` is
   `add` ops for `/fields/System.Title`, `/fields/System.Description` (the HTML file's text through `_cut`),
   `/fields/System.Tags` (`"; ".join(_tag(label) for label in filing.labels)`, the op left out when there is no
   label), `/fields/System.AreaPath` when section 2 gives one, and one `/relations/-` op
   `{"rel": "Hyperlink", "url": pr_url}` when `filing.pr_url` passes `_LINK_URL` (none otherwise). Any `AdoError`
   here is a failed filing: the lane emits `finding_issue_failed`, and the run stops as `finding_untracked` (D3: only
   the create decides that). The new item's number is the reply's `id`: an `id` that is not an `int` (a `bool` is not)
   is `ValueError`, and `_number(str(id))` refuses one out of range with its `AdoError("refused")`; either is a failed
   filing. The reply is then read with `_item(number, reply, host)`, whose `rev` is the link's `/rev` test.
3. **Link.** The relation's `url` is the parent's API URL, `f"{ado_http.base_url(conn)}_apis/wit/workItems/{N}"`
   (`N` the parent's checked number; the form `boards_sync.RELATION_URL` reads). With a parent whose type is in
   `azure_boards.epic_types`, add `{"rel": "System.LinkTypes.Related", "url": …}` (`link: related`). Otherwise add
   `{"rel": "System.LinkTypes.Hierarchy-Reverse", "url": …}` (the parent becomes the finding's parent; `link:
   parent`). A `conflict` on either write re-reads the new item once and retries with its `rev`, as `link_pr` does.
   If the `Hierarchy-Reverse` write still fails with `AdoError` `refused` or `conflict`, add the `Related` relation
   instead (`link: related`); any other `AdoError` (`auth`, `network`, `throttled`, …) or a `ValueError`, or a failed
   `Related` write, is `link: failed` with its error, and no further write is tried. Every write goes through
   `patch_item` on the **new** item; nothing is written to the run's work item (proposal Boundaries: only the run's
   own item and its findings are written). With no parent, `link: none` and no link write.
4. **Return** `Filed(int(number), self.web_url(number), link, error)`.

The PR is linked by `Hyperlink`, never `ArtifactLink` or `workItemRefs`, so completing the PR (A5) never completes a
finding (Assumption 4, D10). `create_label` stays a no-op on Boards (a tag needs no creation), so
`finding_label_failed` never happens there.

A finding is filed once per digest by the events, as on GitHub: a create whose reply is lost may leave an item the
run does not know about, and `retry` files it again (the same accepted risk as `gh issue create`).

### 4. The PR body's link (`feature_lane._issue_link`, `finding_issues.py`)

`_issue_link` writes ` ([#N](url))` for a URL matching `ISSUE_URL` today. It also accepts the new
`finding_issues.WORK_ITEM_URL` and writes ` (filed as [AB#N](url))` for it, `N` its group 1. "filed as" keeps a
`Fixes` written by a model just before the link from forming a GitHub-forge closing keyword next to `AB#N` (D12). Any
other URL writes nothing, as today. `WORK_ITEM_URL` is used with `fullmatch` only:

```python
WORK_ITEM_URL = re.compile(
    r"https://(?:dev\.azure\.com/[A-Za-z0-9][A-Za-z0-9-]{0,49}|[a-z0-9][a-z0-9-]{0,49}\.visualstudio\.com)"
    r"/[A-Za-z0-9._~%-]{1,768}/_workitems/edit/([1-9][0-9]{0,9})")
```

The organization parts are `ado_http._ORIGINS`' and `integrations._ORG`'s grammars (a test holds them equal); the
project is the segment `web_url` writes (`quote(project, safe="")`, so no `/`, `?`, `#` or space). It is deliberately
narrower than `boards_sync.WEB_URL`: no other host and no `http://127.0.0.1` test-seam URL is written into a PR body,
so a test of the link passes an `https` URL to `_issue_link` directly.

### 5. `azure_boards.finding_type` and `validate` (D6, D13, D16)

- New pack key `azure_boards.finding_type`, default `Task`, in `defaults/config.yaml`'s `azure_boards` block and in
  `AzureBoardsPolicy` (a value that is not a non-empty string loads as `"Task"`, like the other Boards keys). The raw
  value from the merged layers must be a non-empty string that `boards_sync.type_problem` accepts, else the
  `validate` error `azure_boards.finding_type: must be a work item type name of 1 to 128 characters with no control
  character`. It is checked only with an `azure_boards` tracker and Azure DevOps on, in the
  `cfg.switches.azure_devops` branch beside `boards_sync_keys` (A7 D16), whatever `autonomy.residual_findings` is. It is a
  `_PROTECTED_KEYS` entry, edited in YAML like A6's and A7's Boards keys (A7 D15), with a `test_config_edit.py` case
  and a §14 line.
- The `integrations.NOT_YET_FINDINGS` error on `autonomy.residual_findings: issue` with an `azure_boards` tracker is
  removed: `issue` is valid there now (D16). The `github.enabled: false` note keeps its wording about GitHub issues.
- The engine's default `azure_boards.tag_lanes` becomes `{"agentflow:review-finding": bug}` (D5), so a finding that
  the Board syncs becomes a `bug` card, as `issues.lane_labels` does on GitHub. Both the YAML default and
  `AzureBoardsPolicy.tag_lanes`' default factory change. The layers merge a mapping by key, so a pack's own
  `tag_lanes` entries sit beside the engine's, and a pack drops it with `agentflow:review-finding: null`; a pack whose
  lanes have no `bug` gets A7's existing warning for it (only with `sync_tag` set). `types` is unchanged: to see findings
  as cards a pack adds its `finding_type` to `azure_boards.types` (and the sync tag); the playbook says so.
- The finding's HTML goes to `System.Description` for every type, `Bug` included (D17). The Bug form of the Agile,
  Scrum and CMMI processes shows `Microsoft.VSTS.TCM.ReproSteps` instead, so a `Bug` finding looks empty on its form
  (the text is still on the item, in its history and the API); the default `Task` shows Description on every process.
  `validate` and `doctor` say nothing about this; the playbook's §19 does (section 9, item 8).

### 6. Doctor (proposal §8; D6)

A new `ado finding type` row, only when the tracker is `azure_boards`, Azure DevOps is on and
`autonomy.residual_findings` is `issue`: it reuses the `wit/workitemtypes` reply `_ado_boards_row` already reads (no
second request; the plan shares the read) and **warns** when `azure_boards.finding_type` is not one of its names
("findings would stop as finding_untracked: add the type or set azure_boards.finding_type"). A failed read is the
Boards row's failure, not a second one. No write is probed.

### 7. Host badges (`repos.js`, `board.js`, `run.js`, `dashboard.py`; proposal §2 "Dashboard", §9)

- **Labels.** One pure JS function, `hostBadges(hosts)`, turns `{forge, tracker}` into the badge texts: forge
  `github` → `GitHub`, `azure_repos` → `Azure Repos`; tracker `github` → `GitHub` (dropped when the forge badge is
  already `GitHub`), `azure_boards` → `Azure Boards`. Unknown or missing values give no badge. So: a GitHub repository
  shows `GitHub`; GitHub code with Boards shows `GitHub` `Azure Boards`; Azure Repos with Boards shows `Azure Repos`
  `Azure Boards`.
- **Picker.** Each row of `chipModel` gains `hosts: hostBadges(r.hosts)`, drawn beside the name; A2's `parked` badge
  ("needs Azure DevOps (off)", "needs GitHub (off)", "needs an Azure DevOps connection") is unchanged and shown after
  them.
- **Backlog and run page.** `/api/info` and its scoped `/api/repos/<id>/info` form gain `hosts`: the serving
  context's `{"forge": cfg.hosts.forge, "tracker": cfg.hosts.tracker}` (values from `integrations.FORGES` and
  `TRACKERS`), the same object `/api/repos` gives a live row, or `null` when the request has no context or its context
  has no `cfg` (the user-settings answer). Every other `/api/info` key is unchanged. The Board's header and
  the run page's header draw `hostBadges(info.hosts)`; the Board keeps A2's parked note. The plan pins the two header
  elements.
- **Work item cards.** A Boards issue card's `AB#N` (A7's label) is drawn as a link to the card's `url` when it is a
  `https://` URL (the server already builds it from the connection, never from a reply); the drawer's "Work item ↗"
  stays.
- **Text only.** Every badge and label is set with `el(..., {text: ...})`/`textContent`; `test_dashboard_js.py` gains
  the cases and its existing scan for `innerHTML` and the like covers the new code.

### 8. The host in `--all` (`flow._run_all`, `repo_context.py`; proposal §9; D14)

`_run_all` prints, under each live repository's `== name (-C path) ==` header and before the command's own output,
one line `host: <forge label> · <tracker label>` (the badge words; ` · <tracker label>` dropped when it repeats the
forge's), followed on the same line by ` (parked: <A2's parked line>)` when the repository is parked. It comes from the
pure `repo_context.host_line(hosts, parked)` (C6): `hosts` is the repository's loaded `cfg.hosts` and `parked` is
`repo_context.parked_line(cfg, repo)`; a pack that fails to load prints no host line (the command's own run prints
its error, as today). The labels are `repo_context.HOST_LABELS` (`github` → `GitHub`, `azure_repos` → `Azure Repos`,
`azure_boards` → `Azure Boards`), and a test holds `repos.js`' `hostBadges` table equal to it. A repository that is
not set up keeps its line. This applies to every `--all` command
(`status`, `inbox`, `agents`, `next`, `doctor`); a single repository's output is unchanged. `/api/repos` already
returns `hosts` and `parked` per row (A2) and is unchanged.

### 9. Playbook §19 "Azure DevOps" and §14 (D7)

A new chapter after §18, `## 19. Azure DevOps`, end to end for a workspace that mixes GitHub and Azure DevOps:

1. **Turning the integrations on**: `github.enabled`, `azure_devops.enabled`, both-off refused, what "off" means,
   parking and its badges, a host switched off mid-run (`host_disabled`, `host_write_pending`).
2. **The PAT**: organization-scoped (never "All accessible organizations"), only Code (Read & Write), Work Items (Read
   & Write) and Build (Read & Execute), the shortest expiry the team accepts, and what `doctor` says when a policy
   refuses PATs.
3. **Connections and token sources**: `azure_devops.connections` (`url`, `token: keychain | env:NAME | file`), which
   connection a repository uses, Your settings' write-only PAT field and Test connection.
4. **`git_auth`**: `credential_manager` (default) and `pat`, and when `doctor` suggests `pat`.
5. **Pack keys**: `forge.host`, `tracker.kind`, the `azure_boards.*` block, pointing to §14 for each line.
6. **Claims on work items**: the tag, the progress comment, `claim_lost`, `backlog release --work-item N`, and
   `claim_ref: branch` for hand-written items on Azure Repos.
7. **CI on drafts**: the runner queues build validation, `ci_queue_refused` and the `[WIP]` fallback,
   `verify.evidence: ci` on Azure.
8. **Findings as work items**: section 3's behaviour, `finding_type` (recommend `Task`; say that the finding's text is
   written to Description only, so the Bug form of Agile, Scrum and CMMI, which shows Repro Steps, looks empty while
   the text is on the item, in its history and the API; D17), parent and related links, the tags and how to see
   findings as Backlog cards.
9. **The vuln lane is GitHub-only**: the `validate` errors on an Azure Repos forge.
10. **A mixed workspace**: the badges, the `host:` lines of `--all`, each switch combination.
11. **Troubleshooting with `doctor`**: each Azure row and its fix, and pointers to §12's two Azure subsections, which
    stay where they are (D7).

§8 "Review findings filed as issues" gains one paragraph for Boards that points to §19. §14 gains the
`azure_boards.finding_type` line, and the plan lists every key the A2–A7 changelog entries name and adds a line for
any that lacks one (`test_invariants.py` already checks the field-or-protected keys). §14's
`autonomy.residual_findings` line and the defaults comment lose "GitHub" ("one issue or work item per finding").

### 10. Seams, docs, changelog, version

- `test_host_seams.py`: `finding_issue_lane.py` still runs no `gh` and imports no Azure module; `tracker_azure.py`
  stays the only Boards caller.
- `state.py`: `finding_link_failed` gains its required-fields entry (`("digest",)`); `finding_issue_opened`'s required
  fields stay `("digest", "url")`, and its reducer's `state["finding_issues"][digest]` gains `"link": ev.get("link",
  "")` (an event written before this release reads as `""`).
- `docs/feature-map.md`: the residual findings entry covers Boards; a "Host badges" entry for the picker, Board and
  run page; the `--all` entry mentions the host line.
- `CLAUDE.md`, `ARCHITECTURES.md`: the A8 sentences (the `file_findings` seam, the badges, §19).
- `docs/specs/agentflow-azure-devops-proposal.md`: Rollout row A8 "(shipped, 3.70)".
- `CHANGELOG.md`: `Added` (findings as work items, badges, the host line, §19) and `Changed` (the Boards
  `tag_lanes` default, `residual_findings: issue` no longer refused on Boards).
- Version: `pyproject.toml` and `pack.ENGINE_VERSION` to `3.70`.
- No prompt text changes, so no `pack_fix.Retired` entry.

## Contracts

### Contracts this module provides

```python
# C1 — tracker.py (pure records; the protocol change)
FindingFormat = Literal["markdown", "html"]
FindingLink = Literal["", "parent", "related", "none", "failed"]

@dataclass(frozen=True)
class Filing:
    title: str              # finding_issues.title(...): one line, at most TITLE_CAP characters
    body_file: Path         # run.dir / "finding-issues" / f"{digest}.md|.html", in the tracker's finding_format
    labels: tuple[str, ...] # the usable labels, in finding_issues.labels order
    parent: str = ""        # str(params["issue"]) when set, else "" (every tracker; GitHub ignores it)
    pr_url: str = ""        # state["pr_url"] or ""; Boards links it only when it passes _LINK_URL

@dataclass(frozen=True)
class Filed:
    number: int             # the item's number (finding_issue_opened.issue stays an int)
    url: str                # an ISSUE_URL (GitHub) or AzureTracker.web_url(number) (Boards): never reply text
    link: FindingLink = ""  # "" on GitHub; on Boards "parent" | "related" | "none" | "failed"
    error: str = ""         # "" unless link == "failed": str() of the redacted AdoError/ValueError; the lane cuts it

class Tracker(Protocol):
    name: str                          # unchanged: "github" | "azure_boards"
    finding_format: FindingFormat      # new: the body renderer the lane uses
    ref_prefix: Literal["#", "AB#"]    # new: how a person writes an item number (ctx["source"])
    def file_finding(self, repo: Path, filing: Filing) -> Filed:
        """Create one item for a finding. Raises HostError (an AdoError on Boards), OSError or ValueError when the
        item was not created; a failed link after the create is never raised (Filed.link == "failed")."""
    # create_issue(repo, title, body_file, labels) -> str leaves the protocol; every other member is unchanged

# C2 — finding_issues.py (pure; reads no file, calls nothing)
WORK_ITEM_URL: re.Pattern    # section 4's pattern, used with fullmatch; group 1 the number
def html_body(finding: dict, ctx: dict) -> str: ...
    # section 2; ctx keys as body(): run_id, pr_url, source, attempts. Never raises for any finding dict.
# unchanged: LABEL, TITLE_CAP, TEXT_CAP, ISSUE_URL, title, body, labels, issue_number, pending, digest

# C3 — tracker_azure.py
@dataclass(frozen=True)
class Item:
    ...                      # every existing field, in order, unchanged
    area: str = ""           # new, last: _clean(fields["System.AreaPath"], _LINE_MAX), "" when absent

class AzureTracker(integrations.UnbuiltTracker):
    finding_format = "html"
    ref_prefix = "AB#"
    def file_finding(self, repo: Path, filing: Filing) -> Filed: ...   # section 3; `repo` is unused, as in link_pr

# C4 — tracker_github.py
class GitHubTracker:
    finding_format = "markdown"
    ref_prefix = "#"
    def file_finding(self, repo: Path, filing: Filing) -> Filed: ...
        # url = self.create_issue(repo, filing.title, filing.body_file, filing.labels) (argv as today);
        # Filed(finding_issues.issue_number(url), url): a URL that is not an ISSUE_URL is ValueError

# integrations.py: UnbuiltTracker.create_issue and NOT_YET_FINDINGS are removed; UnbuiltTracker gains neither
# attribute (AzureTracker sets both)

# C5 — config.py / defaults
AzureBoardsPolicy.finding_type: str = "Task"
AzureBoardsPolicy.tag_lanes default: {"agentflow:review-finding": "bug"}
# defaults/config.yaml azure_boards: finding_type: Task; tag_lanes: {agentflow:review-finding: bug}
# validate: azure_boards.finding_type error (section 5); the autonomy.residual_findings NOT_YET_FINDINGS error is gone

# C6 — repo_context.py (pure; reads no file)
HOST_LABELS: Mapping[str, str]  # {"github": "GitHub", "azure_repos": "Azure Repos", "azure_boards": "Azure Boards"}
def host_line(hosts: integrations.Hosts, parked: str | None) -> str: ...
    # "host: GitHub" | "host: GitHub · Azure Boards" | "host: Azure Repos · Azure Boards", then
    # f" (parked: {parked})" when parked; a value missing from HOST_LABELS is printed as itself (cannot happen for
    # a loaded cfg); _run_all passes the line through doctor.printable, as it does the header

# C7 — GET /api/info and GET /api/repos/<id>/info: one key added
#   "hosts": {"forge": "github" | "azure_repos", "tracker": "github" | "azure_boards"} | null
#   (null when the request has no context or its context has no cfg); every other key unchanged

# C8 — events (events.jsonl; state.py required fields)
# finding_issue_opened: digest, issue (int), url, key, severity, + link (FindingLink)   required: ("digest", "url")
# finding_link_failed:  digest, error (<= ERROR_CAP)                                    required: ("digest",)
# state["finding_issues"][digest] gains "link" (ev.get("link", ""))

# C9 — dashboard_ui (plain scripts, no modules)
// repos.js: hostBadges(hosts: {forge, tracker} | null | undefined) -> string[]  (pure; section 7's rules, the
//   HOST_LABELS words; [] for null, a non-object or unknown values)
// chipModel(view, selected) rows gain `hosts: hostBadges(r.hosts)`; every other row key unchanged
// board.js and run.js headers draw hostBadges(info.hosts) as text only
```

### Contracts this module needs

- A2's `ado_http.request`/`base_url`/`AdoError` (its `KINDS`)/`redact`, `ado_http._ORIGINS` and `integrations._ORG`
  (the grammars `WORK_ITEM_URL` repeats), `integrations.Hosts`/`FORGES`/`TRACKERS`, `integrations_run.parked`,
  `repo_context.parked_line`/`repos_view` (whose row `hosts` object C7 repeats), `repos.js`' `parkedBadge` and
  `chipModel`, the switches.
- A6's `AzureTracker._call`/`patch_item(number: str, rev: int, ops) -> Item`/`read_item(number: str) -> Item`/
  `web_url(number: str) -> str`/`link_pr` (the one-re-read conflict pattern), and `_item`/`_clean`/`_LINE_MAX`/`_tag`/
  `_number` (takes a `str`, raises `AdoError("refused")`)/`_cut`/`_LINK_URL`, `Item`.
- A7's `boards_sync.type_problem`/`path_problem` (each `str | None`)/`RELATION_URL`, `doctor._ado_boards_row`/
  `_type_names`, `config_edit`'s Boards `_PROTECTED_KEYS`, `backlog.py`'s Boards card `url`.
- `finding_issues.title`/`body`/`labels`/`issue_number`/`pending`/`digest`, `feature_lane._issue_link`,
  `finding_issue_lane.ERROR_CAP`, `tracker.Tracker.name`, `doctor.printable`, `layers`' merge (a mapping merges by
  key; `null` deletes one).

No other spec's "Contracts this module needs" names issue-162 (checked over `docs/specs/` and `docs/`).

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issues.py agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_tracker_azure.py agentflow/tests/test_tracker.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_switches.py agentflow/tests/test_doctor.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_workspace_view.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_integrations.py agentflow/tests/test_host_seams.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the exact existing test files; the names above stand for wherever the findings lane, the trackers,
the switches, doctor, the dashboard JS and the workspace commands are tested today.)

## Project structure

```
agentflow/tracker.py               → C1 (Filing, Filed, the protocol)
agentflow/finding_issues.py        → C2
agentflow/finding_issue_lane.py    → section 1
agentflow/tracker_azure.py         → C3, section 3
agentflow/tracker_github.py        → C4
agentflow/integrations.py          → UnbuiltTracker.create_issue and NOT_YET_FINDINGS removed
agentflow/feature_lane.py          → section 4 (_issue_link)
agentflow/config.py, config_edit.py, defaults/config.yaml → C5, section 5
agentflow/doctor.py                → section 6
agentflow/repo_context.py, flow.py → C6, section 8
agentflow/dashboard.py, dashboard_ui/repos.js, board.js, run.js → C7, C9, section 7
agentflow/state.py                 → C8
agentflow/tests/fake_ado.py        → the create route (records the JSON Patch), relation refusals, the parent's reply
agentflow/tests/test_*.py          → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md,
docs/feature-map.md, docs/specs/agentflow-azure-devops-proposal.md
```

## Testing strategy

No test calls Azure or GitHub. Every Azure test uses `fake_ado.FakeAdo` with the `AGENTFLOW_ADO_BASE` seam and the
sentinel token; every GitHub test uses `tests/bin/gh`.

- **`fake_ado.py`** gains `POST wit/workitems/$<type>` (records the JSON Patch, answers a new id, or a scripted 400,
  401 or 5xx), and per-relation refusals on the `PATCH` route (refuse `Hierarchy-Reverse`, refuse both).
- **`test_finding_issues.py`** (pure): `html_body` over hostile finding texts (`<script>`, `</pre>`, `-->`, `&`, `"`,
  `'`, `javascript:`, `@mentions`, URLs, NUL and control characters, 10 000 characters) and hostile `ctx` values: the
  output's tags are exactly the runner's fixed set, no value appears unescaped, the marker comment cannot be closed
  early, the cut note appears exactly when cut. `WORK_ITEM_URL` over both forms and hostile URLs (other hosts,
  userinfo, `..`, encoded slashes, a query, a trailing path).
- **`test_tracker_azure.py`**: `file_finding` with a parent (Parent link, area copied), an epic-type parent (Related),
  a refused parent (Related, `link: related`), both refused (`link: failed`, item still returned), an unreadable
  parent (no link, `link: failed`), a parent that is not a work item number (no read, no link, `link: failed`), no
  parent (`link: none`, the pack's or no area path), a parent area that fails `path_problem` (the pack's area path), a
  failed create (raises), a reply without an int id or with a `bool` id (`ValueError`), no PR URL (no Hyperlink op), a
  `network` error on the parent link (`link: failed`, no `Related` try). The recorded create URL's last segment is
  `%24<type>`, and each relation's `rel` and `url` are section 3's.
- **Contracts**: `HOST_LABELS` equals `hostBadges`' table; `host_line` over each `Hosts` pair, with and without a
  parked line; `/api/info` and `/api/repos/<id>/info` carry `hosts` (and `null` with no config); `WORK_ITEM_URL`'s
  organization parts equal `ado_http._ORIGINS`' and `integrations._ORG`'s; GitHub's `ctx["source"]` stays `#N`. The recorded create body has no Iteration op, no process severity field, and only the run's new
  item is ever patched.
- **Findings lane (fake server, one test per acceptance criterion)**: (1) a feature run with
  `residual_findings: issue` on a Boards tracker, started with `--issue N`, files each owed finding as a work item
  parented to N and linked to the PR, the PR body's "Findings left open" carries `filed as [AB#M](url)`, and `ci.auto_merge`
  still skips with `findings_filed`; (2) a failed create stops as `finding_untracked`, `retry` files only what is
  still owed, `approve` waives it; (3) a refused parent link is `finding_link_failed` or a `related` link and the run
  goes on; (4) a security-path or vuln run files nothing, as on GitHub.
- **GitHub parity**: the existing GitHub findings tests pass with only the added `link: ""` field; `gh` argv and body
  bytes are unchanged.
- **Validate and config edit**: `finding_type` valid and invalid values (A7's type grammar table); no
  `NOT_YET_FINDINGS` error on Boards any more; no Boards check with Azure off; the default `tag_lanes`; a
  `test_config_edit.py` case; the §14 line present.
- **`test_doctor.py`**: the `ado finding type` row's ok and warn cases; no row with `residual_findings` not `issue`, on
  a GitHub tracker, or with Azure off; one `wit/workitemtypes` request in total.
- **`test_dashboard_js.py`**: `hostBadges` for each forge and tracker pair, unknown and missing values; `chipModel`
  rows carry `hosts` and `parked`; the Board and run page headers render the badges; a Boards card's `AB#N` link only
  for an `https://` URL; the `innerHTML` scan passes.
- **Mixed workspace, end to end** (`test_workspace_cli.py` and `test_workspace_view.py`, or a new
  `test_mixed_workspace.py`): two temp repositories,
  one with a `github.com` origin and fake `gh`, one with a `dev.azure.com` origin and the fake server, under each
  switch combination:
  - **both on**: `status --all` and `doctor --all` print `host: GitHub` and `host: Azure Repos · Azure Boards`, and
    `/api/repos` returns each row's `hosts` with `parked: null`;
  - **GitHub only**: the Azure repository's host line carries its parked line, its picker row the "needs Azure DevOps
    (off)" badge, and the fake server's request log is empty;
  - **Azure only**: the reverse, with the fake `gh` call log empty;
  - **both off**: refused by `validate`, as A2 tests.
  A single repository's `status` output is byte-identical to before.
- **Secrets**: after each Azure test, `fake_ado.leaks` over the run dir (`finding-issues/*.html` included), the state
  dir, captured argv and the agent and gate env finds no sentinel.
- **Unchanged**: explain golden files byte-identical.

## Boundaries

- **Always:** the runner is the only writer to Azure; every Azure call goes through `ado_http`; model text is escaped
  into runner-built HTML and never becomes markup, a URL, a path or a query value; reply text (the parent's area
  path) is checked before it is sent; a link failure after the create is an event, never a stop; GitHub behaviour is
  unchanged; every badge is set as text; plan and review with `security-and-hardening` and the `security-auditor`
  agent (`tracker*.py` and `ado_*.py` are in the overlay's paths, and the work writes model text to a third-party HTML
  field).
- **Ask first:** writing to any work item other than the run's new finding items (no comment, tag or link on the run's
  own item for a finding); setting Iteration, Assigned To or a process field on a finding; linking a finding to the PR
  by `ArtifactLink` or `workItemRefs`; a config key beyond `azure_boards.finding_type`; any change to the engine floor.
- **Never:** pass model text to Azure as HTML; follow a URL from a reply; let an agent or a gate call Azure DevOps;
  let completing a PR complete a finding; file a finding of a vuln run or a security-path run; change a single
  repository's CLI output; edit `.agentflow/**` in a run.

## Success criteria

- [ ] On the fake server, a run with `autonomy.residual_findings: issue` on a Boards tracker files its findings as work
      items of `azure_boards.finding_type`, tagged, parented (or related) and linked to the PR, and the PR body links
      each as `AB#N`. A failed filing stops as `finding_untracked`; `retry` and `approve` behave as on GitHub.
- [ ] `html_body` holds no markup from a finding's text for any hostile input in the test table.
- [ ] Badges render for GitHub, Azure and parked repositories in the picker, the Board header and the run page, and
      labels are set as text (no `innerHTML`).
- [ ] `status --all`, `doctor --all` and the dashboard's workspace routes show each repository with its own host, for
      every switch combination; the off host sees no request or `gh` call.
- [ ] The `ado finding type` doctor row warns for a missing type.
- [ ] Playbook §19 exists with the eleven parts of section 9, and §14 covers every key the Azure slices added.
- [ ] Four obligations for `azure_boards.finding_type`; version `3.70` and `CHANGELOG.md` lines; GitHub unchanged
      (golden files, argv, issue bodies); the sentinel token appears nowhere; `uvx ruff@0.17.4 check .` passes.

## Out of scope (deferred)

- The vuln lane on Azure (GitHub Advanced Security for Azure DevOps) and Azure DevOps Server (on-premises): the
  issue's own out of scope.
- Entra tokens (`token: az_cli`): **A9**.
- A comment on the run's own work item listing its findings (proposal Boundaries: ask first).
- Writing the finding into a process field (Severity, Priority, Repro Steps) or the Iteration (D2, D4, D17), and
  reading a type's fields to decide where the text goes.
- Deduplicating a finding whose create reply was lost (same accepted risk as GitHub).
- A Settings form field for `azure_boards.finding_type` (protected, like A6's and A7's Boards keys).
- Host badges on each Board card or Inbox row (the picker, the Board header and the run page carry them).

## Decisions

| # | Decision |
|---|---|
| D1 | A Boards finding's Description is runner-built HTML (`<ul>`, `<li>`, `<pre>`) with every value and the finding's text HTML-escaped; no model text is passed through as markup. (idea q1) |
| D2 | Severity is the tag `severity:<level>` beside `agentflow:review-finding`, the GitHub label names; no process field is written. (idea q2) |
| D3 | With an epic-type parent, or a parent link Azure refuses, the finding gets a `Related` link and an event; the filing counts as done. Only a failed create is `finding_untracked`. (idea q3) |
| D4 | Area Path from the parent work item, else `azure_boards.area_path`, else the project default; Iteration is never set. (idea q4) |
| D5 | The engine's default `azure_boards.tag_lanes` gains `agentflow:review-finding: bug`; `types` is unchanged, and the playbook says how to see findings as cards. (idea q5) |
| D6 | `azure_boards.finding_type` is any name passing `boards_sync.type_problem`; `validate` stays offline; `doctor` warns when the type does not exist. (idea q6) |
| D7 | §12's two Azure troubleshooting subsections stay; §19's troubleshooting part points to them and to `doctor`. (idea q7) |
| D8 | The tracker seam gets `file_finding(repo, Filing) -> Filed`, `finding_format` and `ref_prefix`; `create_issue` leaves the protocol, and the lane never names a host. |
| D9 | A finding is created first (fields and the PR `Hyperlink` in one request), then linked to its parent in a second write on the new item, so a refused link can fall back to `Related` without risking a lost or doubled item. |
| D10 | The PR is linked by `Hyperlink`, never `ArtifactLink`/`workItemRefs`, so completing the PR never completes a finding. |
| D11 | Epic types are `azure_boards.epic_types`, as for a run's own item (A6). |
| D12 | The PR body links a Boards finding as ` (filed as [AB#N](url))`, only for a URL matching `WORK_ITEM_URL`. |
| D13 | `azure_boards.finding_type` is a `_PROTECTED_KEYS` entry, like A6's and A7's Boards keys (A7 D15). |
| D14 | The host is printed under each repository's header in `--all` only; a single repository's output is unchanged. |
| D15 | The Board and the run page get the serving repository's hosts from `/api/info`'s new `hosts` field; the picker uses `/api/repos`' existing one. |
| D16 | `residual_findings: issue` is no longer a `validate` error on an `azure_boards` tracker; `NOT_YET_FINDINGS` is removed. |
| D17 | A finding's HTML is written to `System.Description` only, for every `finding_type`; no `ReproSteps` write, no retry branch and no field read. The playbook's §19 says that the Bug form of Agile, Scrum and CMMI does not show Description and recommends `Task` (the default). (Q1, option A) |

## Open Questions

None open.

**Resolved (2026-12-11, grill, each as recommended)**

- **Q1 — `finding_type: Bug` and Repro Steps.** Option A: write `System.Description` only, for every type (D17;
  section 5, section 9 item 8, Out of scope). Playbook §19 says that the Bug form of Agile, Scrum and CMMI shows
  Repro Steps, so a `Bug` finding looks empty there (the text is on the item, in its history and the API), and it
  recommends `Task`, the default. No ReproSteps write, no retry branch, no field read.

**Resolved (2026-12-11, API review)**

- Checked every interface section 1 to 10 names against the code it extends (`tracker.Tracker`,
  `finding_issue_lane`, `tracker_azure` `Item`/`_item`/`_number`/`patch_item`/`link_pr`/`web_url`, `ado_http`
  `base_url`/`_segment`/`KINDS`, `boards_sync`, `state.py`'s reducer, `config.py`'s Boards checks, `layers`' merge,
  `dashboard.py`'s `/api/info`, `repo_context.repos_view`, `flow._run_all`). This module has no new route; `/api/info`
  and `/api/repos/<id>/info` gain one additive key whose object is the one `/api/repos` rows already carry. No other
  spec names a contract it needs from issue-162. No decision record is changed. What was made exact, with no new
  decision for a human:
  - C6 had `host_line(hosts, parked)` while section 8 had `host_line(cfg, parked)`: it is
    `host_line(hosts: Hosts, parked: str | None) -> str` with `HOST_LABELS`, the line's exact form, and the caller
    giving `cfg.hosts` and `parked_line(cfg, repo)`.
  - Section 1 had the lane choose the parent and `AB#N` "on a Boards tracker", which D8 forbids it to know: the parent
    is `params.issue` on every tracker (GitHub ignores it), and the tracker gains `ref_prefix` (`#`, `AB#`) for
    `ctx["source"]`. D8's row now names `ref_prefix`.
  - Section 3 named a `ValueError` for a bad reply id that `_number` reports as `AdoError("refused")`, and left the
    create's path segment, the relation `rel` names and URL, the `rev` of the link write and the non-refusal link
    errors open: all are now stated (any non-`refused`/`conflict` link error is `link: failed` with no `Related` try).
  - `Filed.error`, the `Literal` types, `finding_issue_opened`'s fields and required fields, and the reducer's `link`
    are stated; `WORK_ITEM_URL` is written out, narrower than `boards_sync.WEB_URL` on purpose.
  - `azure_boards.finding_type`'s check is placed beside `boards_sync_keys` (Azure DevOps on), with its message and
    load default; `tag_lanes`' default merges by key with a pack's (`null` drops it).

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
The work touches the security overlay's paths (`tracker*.py`, `ado_*.py`) and writes model text into a third-party
HTML field, so the plan adds `security-and-hardening` and the review uses the `security-auditor` agent.
