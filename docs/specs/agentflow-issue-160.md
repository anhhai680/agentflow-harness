# Spec: Azure Boards — start a run from a work item, claim the story and show progress on it (Azure DevOps A6) — V1

Status: proposed

**Depends on:** issue-159

Module `issue-160`, from GitHub issue #160 ("Azure Boards: start a run from a work item, claim the story and show
progress on it (Azure DevOps A6)"). It is slice **A6** of `docs/specs/agentflow-azure-devops-proposal.md` (approved
2026-12-09): §4c "`--issue N` (intake)", §4d "What a run does to its work item", §7 "Claims" and §7a "Claims on the
work item (D17–D20)", the pack keys of §2, "Security", "Boundaries" and the Rollout row "A6". That proposal is the
design; this spec settles what A6 builds of it.

It builds on A2 (`integrations.py`, `ado_http.py`, `ado_auth.py`, the switches and `host_write_pending`), A3
(`forge_azure.AzureForge`, `create_draft_pr(work_item=)`, `feature_lane.issue_line`/`work_item_for`), and A5
(`AzureForge.merge` and `_complete_body`, which sends `transitionWorkItems: false` today).

The run's idea step asked four questions (the run's `questions.md`), each answered as recommended. They are D1 to D4
under "Decisions"; the decisions this spec adds are D5 onwards. In short:

- `agentflow run <lane> --issue N` (alias `--work-item N`) on an `azure_boards` tracker reads work item `N` into the
  run's `issue.md`, as plain untrusted text.
- With `backlog.claims` on, the start **claims the work item**: one JSON Patch that begins with `test /rev`, adds
  `azure_boards.in_progress_tag` and moves a `Proposed`-category item to its in-progress state. A second Start racing
  it is refused and creates no run. The runner posts **one progress comment** and edits it in place at every phase.
- A tag a person removed stops the run as `claim_lost` at its next phase; an Azure or network error is
  `claim_sync_failed`, never a stop.
- The claim is released (tag removed, comment finalised) when the run fails, is cancelled or archived, or, for a
  `done` run, when its PR merges (D1). `agentflow backlog release --work-item N` frees one by hand (D4).
- The PR links the item (`workItemRefs` on Azure Repos, `Fixes AB#N`/`AB#N` on a GitHub forge), and an Azure Repos
  auto-merge completes linked work items when `azure_boards.complete_on_merge` says so.

## Objective

After A5, a repository whose tracker is Azure Boards can open, watch and complete PRs on Azure Repos, but
`agentflow run <lane> --issue N` is refused (`integrations.not_yet`, `NOT_YET_ISSUE`), every tracker write is a
no-op (`integrations.UnbuiltTracker`, recorded once as `tracker_unsupported`), and nothing stops two developers from
starting the same story: the git claim covers only `backlog.yml` items with a `module`, and nothing marks the story
on the board.

A6 makes one Azure Boards work item a run's input and its coordination point: the run reads it, claims it on the
item itself (no git ref, D17 of the proposal), shows its progress on the item where the team looks, moves it to an
in-progress state, links its PR and releases it at the end.

**User:** a developer whose team plans in Azure Boards (code in Azure Repos, or on GitHub with the Azure Boards
GitHub app) who starts a run from a story; their teammates, who see on the story that it is taken, by whom and how
far along; the maintainer of A7 (the Backlog), who reuses the claim reader and the progress comment for the cards.

**Success:**

- On the fake Azure server, a run from a user story claims it, moves it to Active, edits one progress comment at
  every phase, and links its PR.
- Two simultaneous Starts: exactly one run is created; the other is refused with the holder's name.
- Removing the tag mid-run stops the run as `claim_lost`; a 5xx while confirming is retried, never a stop.
- Release removes the tag and finalises the comment; `backlog release --work-item N` does the same by hand.
- A forged or malformed claim line never crashes and never becomes a path or argv.
- GitHub repositories and GitHub issues are unchanged: no `gh` argv changes, no GitHub event changes, explain golden
  files byte-identical.

## Assumptions

1. A5 is merged (engine `3.67`); this PR bumps to `3.68` (or past whatever `main` holds when it ships).
2. Azure DevOps REST API `7.1` is the contract. The calls A6 adds, all through `ado_http.request`:
   - `GET wit/workitems/{id}?$expand=relations` (intake, the claim read; `rev`, `fields`, `relations`, `url`);
   - `PATCH wit/workitems/{id}` with a JSON Patch body (`Content-Type: application/json-patch+json`), which
     `ado_http` does not send today: `request` gains a `patch: bool = False` keyword that sends that content type
     for a list body (the one change to `ado_http.py`);
   - `GET wit/workitemtypes/{type}/states` (each state's `name` and `category`);
   - the comments API: `POST wit/workItems/{id}/comments`, `PATCH wit/workItems/{id}/comments/{commentId}`,
     `GET wit/workItems/{id}/comments?$top=20&order=desc`. In 7.1 this API is a preview version
     (`7.1-preview.4`); `request` gains an `api_version: str | None = None` keyword that only these calls use. The plan
     confirms the version string, the `order` and `format` parameters and the shape of `text` (HTML or markdown)
     against Microsoft's reference and pins them in the fake server;
   - `GET _apis/connectionData` (A2's call: `authenticatedUser.providerDisplayName`, the display name).
3. A `test /rev` op that fails rejects the whole patch with a 4xx that `ado_http` maps to `conflict` (409/412). If
   Azure answers with another status (Azure has been seen to answer 400 with a `TF` code), the plan pins it and
   `tracker_azure` maps exactly that reply to a conflict.
4. `System.Tags` is one string of tags separated by `"; "`; a tag compares case-insensitively; a tag cannot hold `;`.
   Removing a tag is a `replace` of `/fields/System.Tags` with the remaining tags, under the revision test.
5. A comment can be edited only by its author, and a deleted comment reads as `isDeleted: true` or `not_found`.
   `createdBy.displayName` and `modifiedDate` are set by Azure, not by the comment's text.
6. Every reply is untrusted JSON (A2's caps, depth guard and redaction apply). Work item text is HTML.

## Design

### 1. Intake (`intake.py`, `tracker_azure.py`; proposal §4c)

`intake.gather` asks the tracker as today (`tracker.for_repo(repo, cfg).issue(repo, number)`). `AzureTracker.issue`
sends `GET wit/workitems/{N}?$expand=relations` and returns the dict `intake` already reads:

| Key | From |
|---|---|
| `title` | `System.Title`, cleaned to one printable line, at most 256 characters |
| `url` | the item's web URL, built by the engine from the connection and `N` (never the reply's `_links`) |
| `body` | the text below |
| `kind` | `System.WorkItemType`, cleaned |
| `labels` | `[]` (a work item has no labels; `is_epic` is not used for Boards) |

`body` is, in this order: one line each for `Type`, `State`, `Area`, `Iteration` and `Tags` (cleaned, each at most
256 characters), then `## Description` (`System.Description`), `## Acceptance criteria`
(`Microsoft.VSTS.Common.AcceptanceCriteria`) and, for a type that carries it, `## Repro steps`
(`Microsoft.VSTS.TCM.ReproSteps`); each section is converted by `ado_html.to_text` and a missing or empty one is
left out. `issue.md` keeps `intake`'s layout and `DATA_NOTE`; its heading reads `# Work item AB#N: <title>`.

- **Epic.** `params.issue_epic` is set when the type equals (NFC, case folded) an entry of `azure_boards.epic_types`;
  `is_epic` stays GitHub's rule.
- **The number.** `issue_number` keeps its grammar; on an `azure_boards` tracker it also accepts `AB#N`. A work
  item number must be `1` to `2147483647`. `--work-item N` is an alias of `--issue N` on `agentflow run` (same
  `params.issue`); giving both is an argument error.
- **Refusals.** `integrations.not_yet` and `NOT_YET_ISSUE` are removed with their assertions. An item that does not
  exist or that Azure refuses is a `ValueError` with a fixed text (`work item AB#N was not found in <project>`,
  `Azure Boards refused to read AB#N: <kind>`), raised before anything is created.

**`ado_html.py`** (pure, new) converts work item HTML to plain text with the stdlib `html.parser`: block tags
(`p`, `div`, `br`, `li`, headings, `tr`) become line breaks, `li` gets `- `, entities are decoded, `script`, `style`
and comments are dropped with their content, every other tag is dropped and its text kept, runs of blank lines
collapse to one. The output is capped at `TEXT_MAX` (16 000 characters per field) with a fixed `(cut)` line; the
parser's input is capped at `HTML_MAX` (1 MiB) before parsing; it never raises and never follows or keeps a URL
from an attribute.

### 2. Where a run's claim lives (`claim_sync.py`; proposal §7)

`claim_sync.target` becomes `claim_sync.place(cfg, repo, pipeline, params, new_module) -> Place | None`:

| Case | Place |
|---|---|
| tracker `azure_boards`, `backlog.claims` on, `params.issue` set (a `--issue` run, or a `backlog.yml` item with `issue:` started from the Backlog) | `Place("boards", item, work_item=N)`; `item` is `params.module` when set, else `ab-<N>` |
| otherwise, today's `target` rule | `Place("git", item)` |
| neither | None |

So a `backlog.yml` item backed by a work item claims on the work item and never also on a git ref (D17), and a
hand-written item keeps its git claim (D21). The Boards claim does not need a `backlog` pack or an `origin` remote:
`backlog.claims` alone switches it, whatever the work source kind (proposal §7).

`claim_sync`'s hook points stay where they are (`start`/`record`/`release_start` in `pipeline.start`, `sync` at each
phase and status change and at the end of a turn, `release_run`, `release_owed`, `release_merged`), and each
dispatches on the row's `where` to `claims` (git) or `claims_boards` (Boards). Every claim event gains
`where: "git" | "boards"`; a row or event without it reads as `git`, so every existing run and test is unchanged.

### 3. Taking the claim (`claims_boards.take`; proposal §7a, D17)

At `pipeline.start`, for the run id `Run.next_id` reserves, before any run, worktree or branch exists:

1. Read the item (`rev` R, `System.Tags`, `System.State`, `System.WorkItemType`).
2. If it carries `in_progress_tag`: read its newest 20 comments and find the **progress comment** (section 5's
   parser). The start is refused with no run created:
   - a progress comment that names a run: `AB#N is taken by <name>: run <run>, phase <phase>, updated <time>
     (agentflow backlog release --work-item N frees it)`;
   - no readable progress comment (the tag added by hand, the comment deleted, or a forged line): `AB#N is taken by
     unknown owner (no agentflow progress comment); agentflow backlog release --work-item N frees it` (D2).
3. Otherwise send one patch: `test /rev R`, `replace /fields/System.Tags` (the current tags plus the tag), and the
   state move of section 6 when it applies.
4. A conflict: read again once. Still untagged: send the patch again on the new revision. Now tagged: refuse as in
   step 2. A second conflict: refuse with `AB#N changed while agentflow claimed it; start again`.
5. Post the progress comment (section 5) and record its id. A comment that cannot be posted does not undo the claim:
   the run starts with `comment: ""`, records `claim_sync_failed` (`action: comment`), and the next confirm posts it.

`AdoError` `network`, `server` or `throttled` at steps 1–3 refuses the start with `could not reach Azure Boards to
claim AB#N: <kind>; start again when it is reachable, or set backlog.claims: false`; `auth` and `policy` refuse with
A2's fixed auth texts; `not_found` with intake's text. Nothing is left behind by a refusal. A start that fails after
the claim (the worktree, the branch) releases it (`release_start`, section 8).

The display name is read once per start from `connectionData` and recorded in `item_claimed` as `by`; it is cleaned
(printable, at most 100 characters), and a name that holds `@` is replaced by `agentflow user`, so no email address
is ever shown (D9).

### 4. Confirming the claim (`claim_sync.sync` → `claims_boards.confirm`; D18, D19)

At each phase or status change (`(phase, CLAIM_STATUS[status])` differs from the row, exactly the git rule, so a
`sync` with no change calls nothing):

| The item | What happens |
|---|---|
| carries the tag, and the progress comment the row names is this run's | edit it in place (section 5): the heartbeat; `claim_advanced` |
| carries the tag, and the recorded comment is deleted or gone | post a new one, record its id (`claim_comment_posted`, `reposted: true`), at most one post per confirm |
| carries the tag, and the newest progress comment names another run | `claim_lost` (`why: "AB#N is claimed by run <run>"`) |
| no longer carries the tag | `claim_lost` (`why: "the in-progress tag was removed from AB#N"`); the comment is edited to `stopped: claim removed` |
| any `AdoError` but `not_found` of the item, or `OSError` | `claim_sync_failed` (`action: confirm`), and the run goes on; the next `sync` tries again |
| the item is `not_found` (deleted) | `claim_lost` (`why: "AB#N no longer exists"`) |

`claim_lost` is the existing stop (`config.NEVER_RESOLVED`, `raise_hitl`, the `<phase>/claim` key). Its branch and
PR stay. After a person approves it, the next `sync` takes the claim again with section 3's rule (an untagged item
is claimed again and gets a new progress comment; a tagged one stops again, naming the holder), as `_claim_again`
does for git.

### 5. The progress comment (`claims_boards.py`; D18)

One runner-owned comment, posted at the claim and edited in place; never a second one while the recorded one exists.
Its text is built by the engine from checked values only (the display name of section 3, the run id, the phase name,
its position, a UTC time, the PR):

```
🤖 agentflow — Dana Lee · run 20261211-1138-feature-ab-123-login-sso · phase build (3/6) · updated 2026-12-11 14:20 UTC · PR !412
agentflow-claim: v1 run=20261211-1138-feature-ab-123-login-sso
```

- `(3/6)` is the phase's 1-based position in the pack's `phases` and their count.
- The PR part appears once `pr_opened` exists: `PR !<N>` on Azure Repos; on a GitHub forge the PR's URL (a `#N` in
  an Azure comment would mention work item N).
- Ended states replace the phase part with the final line (section 8): `done: PR !412 merged`, `cancelled`,
  `stopped: <reason>`, `released by <name>`. The fixed last line stays.
- The text is sent HTML-escaped (or as markdown, as the plan confirms), so no value can add markup or a link.
- **The parser** (`parse_progress(text) -> Progress | None`, pure): the comment's `text` goes through `ado_html.to_text`,
  is cut to 4 KiB, and each of its last 3 non-empty lines is matched against one anchored pattern
  `^agentflow-claim: v1 run=(?P<run>[0-9]{8}-[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*)(?: phase=(?P<phase>[a-z][a-z0-9_-]{0,39}))?$`
  (the run-id grammar `dashboard.RUN_ID` uses). The name and time a refusal shows come from Azure's own
  `createdBy.displayName` (cleaned as in section 3) and `modifiedDate` (parsed as ISO 8601, shown as
  `YYYY-MM-DD HH:MM UTC`, else `unknown`); the phase from the fixed line's `phase=` when present, else `unknown`.
  Nothing parsed is ever used as a path, an argv element, a URL or WIQL; a forged line can at worst make the item
  look taken, the power its author already has by adding the tag.
- The runner writes the fixed line as `agentflow-claim: v1 run=<id> phase=<phase>` (Open Question 1).

### 6. The state move (`tracker_azure.py`; proposal §4d, D3 of the proposal)

At the claim (or at `mark` with claims off, section 9), when the item's type is not an epic type:

- Read the type's states once (`wit/workitemtypes/{type}/states`; cached for the process).
- Move **only** an item whose current state is in category `Proposed`.
- The target is `azure_boards.state_on_start` when it is set and is a state of the type; else, when it is `""`, the
  first state of category `InProgress`. A set name the type lacks, or a type with no `InProgress` state, moves
  nothing and records `work_item_not_moved` (`issue`, `reason`: `unknown_state` | `no_in_progress_state`).
- The move rides in the claim's patch (one revision); with claims off it is its own patch under the revision test.
- An epic type is tagged and commented, never moved. **Assigned To is never written** (D3 of the proposal).

### 7. The PR link and the completion (`issue_status.link`, `feature_lane`, `forge_azure`; D15 of the proposal)

- **Azure Repos.** `create_draft_pr(work_item=N)` already sends `workItemRefs` (A3), and the body says `AB#N`.
- **GitHub forge.** `AzureTracker.closing_line(N, epic)` is `Fixes AB#N` when `complete_on_merge` is true and the
  item is not an epic, else `AB#N`; `feature_lane.issue_line` sends a GitHub forge with a Boards tracker there, as today.
- **`issue_status.link`** on Boards adds a `Hyperlink` relation to the PR URL **only** when the item has no
  `ArtifactLink` or `Hyperlink` relation to it yet (read from `$expand=relations`), under the revision test (one
  re-read on a conflict, then `issue_status_failed`). `issue_linked`'s `how` is `relation` or `present`.
- **Completion.** `Forge.merge` gains `transition: bool = False` (keyword). `AzureForge._complete_body` sends
  `transitionWorkItems: transition`; `GitHubForge.merge` takes and ignores it. `ci_lane` passes `True` only when the
  tracker is `azure_boards`, `complete_on_merge` is true, the run has a work item and it is not an epic.

### 8. Releasing the claim (`claims_boards.release`; D1, D19)

| When | Final line | Trigger |
|---|---|---|
| the run fails | `stopped: failed` | `sync` (as for git, `RELEASED_BY`) |
| the run is cancelled | `cancelled` | `sync` |
| the run is archived | `stopped: archived` (a `done` run archived before its merge too) | `sync`, `run_control.archive` |
| a start fails after the claim | `stopped: the start failed` | `release_start` |
| a `done` run's PR merged | `done: PR !N merged` (GitHub forge: `done: PR <url> merged`) | `release_merged` (D1) |
| `backlog release --work-item N` | `released by <name>` | section 10 |

A `done` run keeps its tag while its PR is in review (D1). `release_merged` gains a Boards branch that does not need
a backlog file: for each local `done` run whose row is `where: boards` and unreleased, it asks the forge
(`forge.for_repo(...).pr_merge_state(repo, url)` of the run's last `pr_opened`) and releases on `MERGED`, at most
`BOARDS_MERGE_READS_MAX` (10) forge reads per pass. Its triggers are today's (the end of a turn of a run that merged
itself, the CI watch, the dashboard refresh, `archive`).

The release reads the item, and when it carries the tag sends `test /rev`, `replace /fields/System.Tags` without
it; one conflict is re-read and tried again; a second conflict or any error is `claim_release_failed`, tried again by
`release_merged` as today. Then it edits the recorded comment to its final line (a failure there is
`claim_sync_failed`, never a stop). An item that no longer carries the tag is released with nothing to remove. The
tag recorded in `item_claimed` is the one removed, so a pack that renamed `in_progress_tag` mid-run never strands it.

With Azure DevOps switched off, the release is owed (`integrations_run.owe(run, "azure_devops",
"boards_claim_release", "AB#N", reason=...)`, D26 of the proposal) and the sweep (`settle_pending`) does it once the
switch is on.

### 9. `issue_status` on Azure Boards (proposal §4d; D3)

`issue_status._host` no longer special-cases `UnbuiltTracker` for Boards writes (the class keeps only the parts A6
does not build: `open_issues` and the status facts (A7), `create_issue` (A8)).

- **Claims on:** the claim did the tag, the state move and the comment. `mark` records `issue_marked` (`label` = the
  tag, `commented: true` when the progress comment was posted) and writes nothing; `release` does nothing (the claim
  release did it).
- **Claims off** (D3): `mark` adds `in_progress_tag` as a plain marker under the revision test (no refusal when it is
  already there), moves the state (section 6) and, when `issues.comment` is true, posts one plain start comment that
  is never edited (the GitHub text with `tag` for `label`, no fixed claim line). `release` removes the tag at any
  terminal status, as the GitHub label is. With `in_progress_tag: ""` no tag is added and no comment posted; the state
  move and the PR link still happen.
- Every failure is `issue_status_failed`, never a stop, as today.

### 10. `agentflow backlog release --work-item N` (D4)

`agentflow backlog release` takes either `<id>` or `--work-item N` (exactly one). `--work-item N` works on an
`azure_boards` tracker whatever the work source kind; `<id>` of a `backlog.yml` item with `issue:` on a Boards
tracker releases that work item's claim. It reads the item, removes the tag under the revision test (one re-read on a
conflict), and edits the newest progress comment (section 5's parser) to `released by <name>` (the caller's display
name). Output: `released AB#N (was run <run>, phase <phase>)`, `AB#N carries no claim`, or the error. A local run that
held it sees the tag gone at its next phase and stops as `claim_lost`, as with a git release.

### 11. Pack keys and `validate`

| Key | Default | `validate` (only when the tracker is `azure_boards`, D24 of the proposal) |
|---|---|---|
| `azure_boards.in_progress_tag` | `agentflow:in-progress` | text, at most 100 characters, no `;`, no control character, no leading or trailing space; `""` is an error while `backlog.claims` is on (the tag is the claim) |
| `azure_boards.epic_types` | `["Epic", "Feature"]` | a list of at most 20 distinct names (case folded), each 1 to 128 characters with no control character |
| `azure_boards.state_on_start` | `""` | `""`, or 1 to 128 characters with no control character |
| `azure_boards.complete_on_merge` | `true` | true or false |

`azure_boards.project` is A2's key and is unchanged. The proposal's `azure_boards.comment` was never built, so nothing
is retired. Each new key ships its four obligations: a `_PROTECTED_KEYS` entry in `config_edit.py` (Open Question 2),
the `validate` checks above, a `test_config_edit.py` case, a playbook §14 line. `backlog.claims`'s §14 line and
Settings help text gain "on an Azure Boards tracker, a run from a work item claims it on the work item". `validate`
makes no network call. `config_trust` treats the four keys as config a resumed run keeps from its start.

### 12. Seams, docs, changelog, version

- `tracker.for_repo` returns `tracker_azure.TRACKER_FOR(cfg)` (an `AzureTracker` holding the connection and the
  Boards keys) for an `azure_boards` tracker whose switch is on; it still imports nothing before the switch check.
- `tracker_azure.py` and `claims_boards.py` join the modules `test_only_these_modules_import_the_azure_client` allows;
  neither runs `gh` (`test_host_seams.py`). `claims_boards.py` imports no GitHub module.
- `CHANGELOG.md` `Added` line; `pyproject.toml` and `pack.ENGINE_VERSION` to `3.68`.
- `CLAUDE.md` (the host-seams paragraph: A6), `ARCHITECTURES.md` (the tracker and claims rows), playbook §7/§8 (a
  run from a work item), §12 (`claim_lost` and refusals on Boards), §14 (the keys), §16 (`backlog release
  --work-item`), and the proposal's Rollout row A6 marked shipped, with `backlog release --work-item N` moved from A7
  to A6 (D4).
- This repository's pack is unchanged (it is on GitHub).

## Contracts

### Contracts this module provides

**C1. `ado_html.py`** (pure, new):

```python
TEXT_MAX = 16_000
HTML_MAX = 1_048_576
def to_text(html: object, limit: int = TEXT_MAX) -> str: ...   # never raises; "" for a non-str
```

**C2. `tracker_azure.py`** (actor, new): `class AzureTracker` implementing `tracker.Tracker` (`name = "azure_boards"`):
`issue` (section 1), `closing_line` (section 7), `link_pr` (section 7's relation; returns `relation` or `present`),
`comment` (a plain comment), `add_label`/`remove_label` (the tag under the revision test, section 9),
`create_label` (a no-op: Azure tags need no creation); `open_issues`, `issue_state`, `issue_status_facts` keep
`UnbuiltTracker`'s replies (A7), `create_issue` raises `HostError(NOT_YET_FINDINGS)` (A8). Plus:

```python
def read_item(self, number: str) -> Item: ...            # rev, tags, state, kind, relations; raises AdoError
def patch_item(self, number: str, rev: int, ops: list[dict]) -> Item: ...  # prepends test /rev; raises AdoError
def move_ops(self, item: Item) -> tuple[list[dict], str]: ...  # section 6; ([], reason) when nothing moves
def display_name(self) -> str: ...                       # connectionData, cleaned (section 3)
```

**C3. `claims_boards.py`** (actor, new):

```python
@dataclass(frozen=True)
class Progress: run: str; phase: str; by: str; updated: str; comment: str   # comment: the comment id
class BoardsClaimed(ValueError): ...    # its text is the refusal of section 3
def parse_progress(text: object) -> tuple[str, str] | None: ...   # (run, phase or ""); pure, never raises
def progress_text(*, by: str, run: str, phase: str, position: tuple[int, int], when: datetime,
                  pr: str | None, final: str | None) -> str: ...  # pure
def take(cfg, repo, number: str, *, item_id: str, run: str, phase: str) -> Taken: ...  # section 3
def confirm(cfg, repo, row: dict, *, run: str, phase: str, status: str, pr: str | None) -> Confirmed: ...  # section 4
def release(cfg, repo, row: dict, *, final: str) -> None: ...   # section 8; raises AdoError on a failure
def release_item(cfg, repo, number: str) -> str: ...            # section 10; the output line
```

`Taken` holds `rev`, `comment` (id or `""`), `by`, `tag`, `moved` (`from`, `to` or empty); `Confirmed` is
`kind: "ok" | "reposted" | "lost"` with `why` and `comment`.

**C4. `claim_sync.py`**: `place(...) -> Place | None` replaces `target` (section 2); `start` returns
`(run_id, Claim | Taken)`; `record`, `release_start`, `sync`, `release_run`, `release_owed`, `release_merged`
dispatch on `where`. `__all__` swaps `target` for `place`.

**C5. `forge.Forge.merge`** gains `transition: bool = False`; `GitHubForge` ignores it; `AzureForge._complete_body`
takes it.

**C6. `ado_http.request`** gains `patch: bool = False` (JSON Patch content type, list body only; `ValueError`
otherwise) and `api_version: str | None = None` (an allow-listed preview version for the comments API only).

**C7. Events** (`state.py`; a GitHub run's events are byte-identical):

| Event | Change |
|---|---|
| `item_claimed` | gains `where` (default `git`); Boards adds `work_item`, `rev`, `comment`, `by`, `tag`, and records `ref: "AB#N"`, `sha: ""`; `REQUIRED` unchanged |
| `claim_advanced` | gains `where`; Boards adds `comment`, `sha: ""` |
| `claim_released`, `claim_lost`, `claim_release_failed`, `claim_sync_failed` | gain `where` |
| `claim_comment_posted` (new) | `item`, `comment`, `reposted` (bool); `REQUIRED`: `("item", "comment")`; updates the row's `comment` |
| `work_item_moved` (new) | `issue`, `from`, `to`; `REQUIRED`: `("issue", "to")` |
| `work_item_not_moved` (new) | `issue`, `reason`; `REQUIRED`: `("issue", "reason")` |

`state["claim"]` gains `where`, `work_item`, `comment` and `tag` (absent: `git`).

**C8. Messages** (fixed texts; `<name>` cleaned as in section 3):

| Where | Text |
|---|---|
| start refused, held | `AB#N is taken by <name>: run <run>, phase <phase>, updated <time> (agentflow backlog release --work-item N frees it)` |
| start refused, no comment | `AB#N is taken by unknown owner (no agentflow progress comment); agentflow backlog release --work-item N frees it` |
| start refused, raced twice | `AB#N changed while agentflow claimed it; start again` |
| start refused, unreachable | `could not reach Azure Boards to claim AB#N: <kind>; start again when it is reachable, or set backlog.claims: false` |
| `claim_lost` whys | section 4's table |
| `backlog release` | section 10's three lines |

### Contracts this module needs

- A2's `ado_http.request`/`AdoError`/`redact`, `ado_auth.token`, `integrations_run.connection_for`, `owe` and
  `settle_pending`, the switches and `HostOff`.
- A3's `create_draft_pr(work_item=)`, `feature_lane.issue_line`, `work_item_for`, `_work_item`, `forge.pr_url_pattern`.
- A5's `AzureForge.merge` and `_complete_body` (`transitionWorkItems`), `pr_merge_state`'s `MERGED`.
- `claim_sync`'s hook points and `raise_hitl`'s `claim_lost` stop; `claims` (git) unchanged.

A7 will need `claims_boards.parse_progress`, `Progress` and the comments read for the Backlog cards, and
`backlog.claim_stale_h` applied to `Progress.updated`.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_html.py agentflow/tests/test_claims_boards.py agentflow/tests/test_tracker_azure.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_claim_sync.py agentflow/tests/test_issue_status.py agentflow/tests/test_intake.py agentflow/tests/test_config_edit.py agentflow/tests/test_config.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the exact existing test files; the names above stand for wherever claims, issue status and intake
are tested today.)

## Project structure

```
agentflow/ado_html.py            → C1 (new, pure)
agentflow/tracker_azure.py       → C2 (new)
agentflow/claims_boards.py       → C3 (new)
agentflow/claim_sync.py          → C4
agentflow/tracker.py             → for_repo returns AzureTracker
agentflow/integrations.py        → not_yet / NOT_YET_ISSUE removed; UnbuiltTracker trimmed
agentflow/intake.py, flow.py     → section 1 (--work-item, AB#N), section 10 (backlog release --work-item)
agentflow/issue_status.py        → section 9
agentflow/feature_lane.py, ci_lane.py, forge.py, forge_github.py, forge_azure.py → section 7, C5
agentflow/ado_http.py            → C6
agentflow/state.py               → C7
agentflow/pipeline.py            → the start's claim place
agentflow/backlog.py             → release by work item
agentflow/config.py, config_edit.py, defaults/config.yaml → section 11
agentflow/tests/fake_ado.py      → work items, states, comments, connectionData, the revision test
agentflow/tests/test_*.py        → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md,
docs/specs/agentflow-azure-devops-proposal.md
```

## Testing strategy

No test calls Azure or GitHub. Every Azure test uses `fake_ado.FakeAdo` with the `AGENTFLOW_ADO_BASE` seam and the
sentinel token.

- **`fake_ado.py`** gains work items (fields, `rev`, relations, tags), the JSON Patch update with a real revision
  test (a stale `rev` gives the pinned conflict reply), work item type states with categories, comments (post, edit
  by id, list newest first, delete, `isDeleted`), a scripted failure per route (5xx, network, 401), and a hook that
  edits an item between a test's read and its patch (the race). It records each patch body.
- **`test_ado_html.py`** (pure): block tags, lists, entities, `script`/`style` dropped, attributes and URLs never
  kept, nested and unclosed markup, the input and output caps, non-str input, a deep-nesting bomb.
- **`test_claims_boards.py`**: `parse_progress` over a table (the good line, with and without `phase=`, a line in the
  middle of the text, a run id with `/`, `..`, spaces, a newline, 200 characters, unicode look-alikes, markup around
  it, an empty and a non-str text: each `None` or the exact run, never an exception); `progress_text` for every
  phase and final state, a name with `@`, markup in a name escaped; `take` (untagged → claimed with exact patch ops;
  tagged with a progress comment → refusal naming the holder; tagged with none → the unknown-owner refusal; the race:
  exactly one of two takes wins and the other is refused; a 5xx → the unreachable refusal and no patch);
  `confirm` (each row of section 4's table); `release` (tag removed with the revision test, one conflict retried, a
  second → raises; the comment's final line; an untagged item).
- **`test_tracker_azure.py`**: `issue` builds the exact `issue.md` body (hostile HTML, missing fields, an epic type),
  `closing_line` for each `complete_on_merge`/epic pair, `link_pr` adds a relation once and never doubles one,
  `move_ops` for each state category, a named state, an unknown state, an epic.
- **End to end** (`fake_agent.py` on the A3–A5 Azure fixture repository, one test per acceptance criterion):
  (1) `run feature --work-item N` claims the story (tag and `Active` in one patch), posts one comment, edits that
  same comment at every phase (one comment id across the run, the fake sees no second post), and the PR carries
  `workItemRefs` and `AB#N`; (2) two starts in two threads against one item: exactly one run directory, the other
  refused naming the holder; (3) the fake removes the tag mid-run: the next phase stops `claim_lost`, branch and PR
  kept, comment says `stopped: claim removed`; an approve with the item untagged claims it again; (4) a 5xx on
  confirm: `claim_sync_failed`, the run goes on, the next phase edits the comment; (5) a cancelled run and a failed
  run release at once; a `done` run keeps the tag until the fake marks its PR completed, then `release_merged`
  removes it with `done: PR !N merged`; (6) `backlog release --work-item N` frees a held item and the holding run
  stops `claim_lost` at its next phase; (7) a forged progress comment (bad run id, markup, a path) refuses a start
  as unknown owner and never appears in argv, a path or an event beyond its cut text; (8) a GitHub-forge repository
  with a Boards tracker: `Fixes AB#N` in the body, a `Hyperlink` relation added once; (9) `backlog.claims: false`:
  the tag as a marker, the state moved, one start comment never edited, the tag removed at the end; with
  `in_progress_tag: ""` neither; (10) an auto-merge lane completes with `transitionWorkItems: true`, and with
  `complete_on_merge: false` or an epic, `false`.
- **Switches:** Azure off mid-run → a cancel owes `boards_claim_release`, done by the sweep once on; with Azure off
  the fake server sees no request.
- **Validate and config edit:** each key's valid and invalid values, `in_progress_tag: ""` with claims on, no message
  when the tracker is GitHub; a `test_config_edit.py` case per key; playbook §14 lines present.
- **Unchanged GitHub:** explain golden files byte-identical; every `gh` argv and GitHub event assertion unchanged;
  the git claim tests unchanged. Assertion edits allowed: the tests asserting `NOT_YET_ISSUE`, `not_yet` and
  `tracker_unsupported` for Boards writes.
- **Secrets:** after each Azure test, `fake_ado.leaks` over the run dir, the state dir, captured argv and the agent
  and gate env finds no sentinel.

## Boundaries

- **Always:** the runner is the only writer to the work item; every write carries `test /rev`; every Azure call goes
  through `ado_http`; work item text and comments are untrusted (plain text, capped, marked as data in the prompt);
  a tracker failure is an event, never a stop, except the refused start and `claim_lost`; GitHub behaviour is
  unchanged; plan and review with `security-and-hardening` and the `security-auditor` agent (`intake.py` is in the
  overlay's paths, and the work reads hostile HTML).
- **Ask first:** writing to any work item other than the run's own; any new config key beyond section 11's four; any
  change to the engine floor or to `claim_lost` being a person's stop.
- **Never:** write Assigned To; overwrite a person's concurrent edit (a patch without `test /rev`); post a second
  progress comment while the recorded one exists; show an email address; use a comment's or a work item's text as a
  path, argv, URL or WIQL; take over a tagged item automatically; let an agent or a gate call Azure DevOps; edit
  `.agentflow/**` in a run.

## Success criteria

- [ ] On the fake server, a run from a user story claims it, moves it to Active, edits one progress comment at every
      phase, and links the PR.
- [ ] Two simultaneous Starts: exactly one run is created, and the other is refused with the holder's name.
- [ ] Removing the tag mid-run stops it as `claim_lost`; a 5xx while confirming is retried, not a stop.
- [ ] Release removes the tag and finalises the comment (at fail, cancel, archive, and at the merge of a `done`
      run's PR); `backlog release --work-item N` works.
- [ ] A forged or malformed claim line never crashes and never becomes a path or argv.
- [ ] `backlog.claims: false` behaves as section 9 says; `complete_on_merge` drives `transitionWorkItems`.
- [ ] Four obligations per new key, version `3.68`, and a `CHANGELOG.md` line; GitHub unchanged (golden files, argv,
      events); the sentinel token appears nowhere; `uvx ruff@0.17.4 check .` passes.

## Out of scope (deferred)

- Backlog cards from Boards, "taken elsewhere" with owner/phase/stale on a card, `backlog.claim_stale_h` on Boards,
  `backlog import --from azure-boards`: **A7**.
- The `doctor` "Boards" row (project, types, `state_on_start` per type): **A7**, with `azure_boards.types`.
- Residual findings as work items (`finding_type`): **A8**.
- Assigning the story (D3 of the proposal): never.
- Moving an item at merge on a GitHub forge: the Azure Boards GitHub app does it from `Fixes AB#N`.
- A key to turn off the state move.

## Decisions

| # | Decision |
|---|---|
| D1 | A `done` run keeps its tag until its PR merges, as the git claim waits for `release_merged`; the merge releases it with `done: PR !N merged`. A failed, cancelled or archived run releases at once. (idea q1) |
| D2 | A tagged item with no readable progress comment refuses the start ("taken by unknown owner …"); the tag alone is the claim. (idea q2) |
| D3 | With `backlog.claims: false`, a Boards run mirrors the GitHub label path: the tag as a plain marker (no refusal, removed at the end), the state move, one start comment never edited, the PR link; `in_progress_tag: ""` adds no tag and no comment. (idea q3) |
| D4 | `agentflow backlog release --work-item N` is built in A6 (moved from A7's Rollout row). (idea q4) |
| D5 | The claim's place is chosen per start by `claim_sync.place`: on a Boards tracker with claims on, any run with `params.issue` claims on the work item, never also on a git ref; everything else keeps today's git rule. |
| D6 | The claim events keep their names (`item_claimed`, `claim_advanced`, `claim_released`, `claim_lost`) and gain `where`; the proposal's `claim_taken`/`claim_synced` names are the existing ones. A row with no `where` is `git`. |
| D7 | The confirm runs only when `(phase, status)` changes, as the git `sync` does, so the comment edit is the heartbeat and a turn with no change calls nothing. |
| D8 | A comment that cannot be posted at the claim does not undo the claim: the next confirm posts it; a deleted comment is posted again at most once per confirm. |
| D9 | The name shown is Azure's display name, cleaned; one holding `@` is shown as `agentflow user`, so no email address appears. |
| D10 | The PR in a progress comment is `PR !N` on Azure Repos and the PR's URL on a GitHub forge (`#N` would mention a work item). |
| D11 | `transitionWorkItems` is `true` only for a Boards tracker, `complete_on_merge: true`, a work item and no epic. |
| D12 | The tag removed at release is the one recorded at the claim, never the pack's current value. |

## Open Questions

1. **The phase in the fixed claim line.** The refusal must show the holder's phase, but the documented fixed line
   (`agentflow-claim: v1 run=<id>`) carries none, and the comment is parsed with one anchored pattern.
   - A (recommended): write `agentflow-claim: v1 run=<id> phase=<phase>`; the one pattern accepts the line with or
     without `phase=` (a hand-written or older line reads as phase `unknown`).
   - B: keep the documented line and read the phase from the first, human line with a second anchored pattern.
   - C: keep the documented line and show `phase unknown` in every refusal.
2. **Settings page for the four new keys.** The Settings form has no rule yet that hides an off host's fields (D24
   of the proposal), and changing `in_progress_tag` while claims are held orphans them on other machines.
   - A (recommended): make all four `_PROTECTED_KEYS` (edited in `config.yaml` by hand), like `azure_boards.project`.
   - B: Settings form fields (text, list, text, bool), shown whatever the switches say.
3. **A `done` run whose PR is abandoned or closed without merging.** D1 releases on the merge only; such a run
   would keep its tag until archived.
   - A (recommended): `release_merged` releases it too, with the final line `stopped: PR !N closed without merging`.
   - B: keep the tag until a person archives the run or runs `backlog release --work-item N`.

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
The work touches the security overlay's paths (`intake.py`) and reads hostile HTML and comments from Azure, so the
plan adds `security-and-hardening` and the review uses the `security-auditor` agent.
