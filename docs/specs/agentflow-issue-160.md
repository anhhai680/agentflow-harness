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
dispatches on the row's `where` to `claims` (git) or `claims_boards` (Boards). A Boards claim's events carry
`where: "boards"`; a git claim's events are written as today, with no `where`, and a row or event without it reads
as `git`, so every existing run and test is unchanged (C7).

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
agentflow-claim: v1 run=20261211-1138-feature-ab-123-login-sso phase=build
```

The two lines are sent as HTML joined by `<br>` (D16); the block above is how they read.

- `(3/6)` is the phase's 1-based position in the pack's `phases` and their count.
- The PR part appears once `pr_opened` exists: `PR !<N>` on Azure Repos; on a GitHub forge the PR's URL (a `#N` in
  an Azure comment would mention work item N).
- Ended states replace the phase part with the final line (section 8): `done: PR !412 merged`, `cancelled`,
  `stopped: <reason>`, `released by <name>`. The fixed last line stays.
- **Format (D16).** The text is sent as HTML with no `format` query (Azure's default): the two lines joined by `<br>`,
  every value `html.escape(value, quote=True)`d, and no other markup (no bold, code or link), so no value can add
  markup or a link and the PR shows as text. Post and edit send the same format (a comment keeps its format for
  life). C9 holds the calls.
- **The parser** (`parse_progress(text) -> (run, phase) | None` on a comment's text, and `progress_of(comment) ->
  Progress | None` on one comment object of Azure's reply; both pure, C3): the comment's `text` goes through `ado_html.to_text`,
  is cut to 4 KiB, and each of its last 3 non-empty lines is matched against one anchored pattern
  `^agentflow-claim: v1 run=(?P<run>[0-9]{8}-[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*)(?: phase=(?P<phase>[a-z][a-z0-9_-]{0,39}))?$`
  (the run-id grammar `dashboard.RUN_ID` uses). The name and time a refusal shows come from Azure's own
  `createdBy.displayName` (cleaned as in section 3) and `modifiedDate` (parsed as ISO 8601, shown as
  `YYYY-MM-DD HH:MM UTC`, else `unknown`); the phase from the fixed line's `phase=` when present, else `unknown`.
  Nothing parsed is ever used as a path, an argv element, a URL or WIQL; a forged line can at worst make the item
  look taken, the power its author already has by adding the tag.
- The runner writes the fixed line as `agentflow-claim: v1 run=<id> phase=<phase>` (D13). The phase sits on the
  machine-checked line the parser already trusts, under the strict grammar above; the human first line (a display
  name and free text) is never parsed. A hand-written or older line without `phase=` still parses and reads as
  phase `unknown`. An ended comment's fixed line keeps its last phase.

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
| a `done` run's PR closed without merging | `stopped: PR !N closed without merging` (GitHub forge: `stopped: PR <url> closed without merging`) | `release_merged` (D14) |
| `backlog release --work-item N` | `released by <name>` | section 10 |

A `done` run keeps its tag while its PR is in review (D1). `release_merged` gains a Boards branch that does not need
a backlog file: for each local `done` run whose row is `where: boards` and unreleased, it asks the forge
(`forge.for_repo(...).pr_merge_state(repo, url)` of the run's last `pr_opened`) and releases on `MERGED` and on
`CLOSED` (D14: the PR was abandoned, so the item must not stay blocked for other people and machines; the same read
serves both, `OPEN` keeps the tag). This differs from the git claim, which frees a `done` run only when its backlog
item is `done` at `origin/<fork_from>`. At most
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
name). Output: the lines of C8, in the git release's shape (`AB#N: released the claim of <by> (run <run>, <phase>,
updated <updated>)`, `no claim on AB#N`, plus the git release's line for a local run that held it), or `error: …`
with exit 1. A local run that held it sees the tag gone at its next phase and stops as `claim_lost`, as with a git
release.

### 11. Pack keys and `validate`

| Key | Default | `validate` (only when the tracker is `azure_boards`, D24 of the proposal) |
|---|---|---|
| `azure_boards.in_progress_tag` | `agentflow:in-progress` | text, at most 100 characters, no `;`, no control character, no leading or trailing space; `""` is an error while `backlog.claims` is on (the tag is the claim) |
| `azure_boards.epic_types` | `["Epic", "Feature"]` | a list of at most 20 distinct names (case folded), each 1 to 128 characters with no control character |
| `azure_boards.state_on_start` | `""` | `""`, or 1 to 128 characters with no control character |
| `azure_boards.complete_on_merge` | `true` | true or false |

`azure_boards.project` is A2's key and is unchanged. The proposal's `azure_boards.comment` was never built, so nothing
is retired. Each new key ships its four obligations: a `_PROTECTED_KEYS` entry in `config_edit.py` (D15),
the `validate` checks above, a `test_config_edit.py` case, a playbook §14 line. All four are `_PROTECTED_KEYS`
entries (D15: edited in `config.yaml` by hand, like `azure_boards.project`; the form has no rule yet for hiding an
off host's fields, and renaming `in_progress_tag` while other machines hold claims would orphan them, since D12
protects only the run's own release); Settings form fields can come with that rule. `backlog.claims`'s §14 line and
Settings help text gain "on an Azure Boards tracker, a run from a work item claims it on the work item". `validate`
makes no network call. `config_trust` treats the four keys as config a resumed run keeps from its start.

### 12. Seams, docs, changelog, version

- `tracker.for_repo` returns `tracker_azure.for_config(repo, cfg)` (an `AzureTracker` holding the connection and the
  Boards keys, C2) for an `azure_boards` tracker whose switch is on; it still imports nothing before the switch check.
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

**C2. `tracker_azure.py`** (actor, new). Every `number` is the bare work item number (`"123"`, never `"AB#123"`);
every Azure call is one of C9's.

```python
RELATIONS_MAX = 200        # relations of an item kept in Item.links; more is AdoError("refused")
COMMENT_MAX = 64_000       # characters of a plain comment (`comment`) sent; a longer body is cut with "(cut)"

def for_config(repo: Path, cfg: Config) -> AzureTracker: ...
    # reads nothing and calls nothing (tracker.for_repo's rule); the connection (integrations_run.connection_for)
    # and the token (ado_auth.token) are resolved at the first call, and a missing one is AdoError("auth")

@dataclass(frozen=True)
class Item:
    number: str                          # "123"
    rev: int                             # System.Rev
    title: str                           # cleaned as in section 1
    kind: str                            # System.WorkItemType, cleaned
    state: str                           # System.State, cleaned
    tags: tuple[str, ...]                # System.Tags split on ";", each stripped, empty ones dropped, Azure's order
    links: tuple[tuple[str, str], ...]   # (rel, url) of each ArtifactLink and Hyperlink relation

@dataclass(frozen=True)
class Move:
    ops: tuple[dict, ...]    # the JSON Patch ops of the state move, () when nothing moves
    from_state: str          # "" when nothing moves
    to_state: str            # "" when nothing moves
    reason: str              # "" | "unknown_state" | "no_in_progress_state": a work_item_not_moved is due

class AzureTracker:          # implements tracker.Tracker
    name = "azure_boards"
    # tracker.Tracker, same signatures:
    def issue(self, repo, number) -> dict: ...          # section 1's dict; raises AdoError
    def closing_line(self, number, epic) -> str: ...    # section 7; calls nothing
    def link_pr(self, repo, number, url) -> str: ...    # section 7: "relation" | "present"; AdoError or ValueError
    def comment(self, repo, number, body_file) -> None: ...  # one plain comment (D3's start comment), never edited
    def add_label(self, repo, number, label) -> None: ...    # the tag under the revision test, no refusal when present
    def remove_label(self, repo, number, label) -> None: ... # the tag under the revision test; absent is no error
    def create_label(self, repo, label, description=None) -> None: ...  # a no-op: an Azure tag needs no creation
    # open_issues, issue_state, issue_status_facts: UnbuiltTracker's replies (A7);
    # create_issue: raises HostError(integrations.NOT_YET_FINDINGS) (A8)
    # Boards only:
    def read_item(self, number: str) -> Item: ...       # raises AdoError
    def patch_item(self, number: str, rev: int, ops: Sequence[dict]) -> Item: ...
        # sends [{"op": "test", "path": "/rev", "value": rev}, *ops]; a failed test is AdoError("conflict")
    def tags_op(self, item: Item, *, add: str = "", remove: str = "") -> dict | None: ...
        # the `replace /fields/System.Tags` op ("; ".join), or None when nothing changes; tags compare NFC case folded
    def move(self, item: Item) -> Move: ...             # section 6; the type's states read once per process
    def display_name(self) -> str: ...                  # section 3's cleaned name; "agentflow user" when unreadable
    def comments(self, number: str) -> list[dict]: ...  # the newest 20 comment objects, newest first; raises AdoError
    def post_comment(self, number: str, text: str) -> str: ...        # the new comment's id; raises AdoError
    def edit_comment(self, number: str, comment: str, text: str) -> None: ...  # raises AdoError
    def web_url(self, number: str) -> str: ...          # section 1's URL, built from the connection
```

`add_label` and `remove_label` re-read once on a conflict and then raise `AdoError("conflict")`. A comment id is
1 to 10 digits; any other id in a reply is `AdoError("refused")`. `display_name` never raises: the claim does not
depend on the name.

**C3. `claims_boards.py`** (actor, new):

```python
TEXT_READ_MAX = 4096       # a comment's text is cut to this after ado_html.to_text, before parsing
CLAIM_LINE: re.Pattern     # section 5's one anchored pattern
UNKNOWN = "unknown"

@dataclass(frozen=True)
class Progress:            # one progress comment as read back (A7 reuses it for the Backlog cards)
    run: str               # matched by the run-id grammar
    phase: str             # the fixed line's phase=, else UNKNOWN
    by: str                # createdBy.displayName, cleaned as in section 3, else UNKNOWN
    updated: str           # modifiedDate as "YYYY-MM-DD HH:MM UTC", else UNKNOWN
    comment: str           # the comment's id

class BoardsClaimed(ValueError): ...   # str(exc) is one of C8's "start refused" texts

# pure, never raise
def parse_progress(text: object) -> tuple[str, str] | None: ...  # (run, phase or "") from a comment's text
def progress_of(comment: object) -> Progress | None: ...         # one comment object of C9's comments reply
def newest_progress(comments: object) -> Progress | None: ...    # the first that parses of a newest-first list
def progress_text(*, by: str, run: str, phase: str, position: tuple[int, int] | None, when: datetime,
                  pr: str | None, final: str | None) -> str: ...
    # the comment's text as sent (section 5; D16): HTML, the two lines joined by "<br>", every value html.escape'd
    # (quote=True), no other markup; `position` None drops "(i/n)", `final` replaces the phase part (the fixed
    # line keeps `phase=`, D13), `pr` is "!N" on Azure Repos and the PR URL on a GitHub forge (D10)

@dataclass(frozen=True)
class Taken:
    item: str              # the claim's item id (Place.item)
    work_item: str         # "N"
    rev: int               # the item's revision after the claim's patch
    comment: str           # the progress comment's id, "" when it could not be posted
    comment_error: str     # "" or why not (recorded as claim_sync_failed, action "comment")
    by: str; tag: str; phase: str; status: str
    move: Move             # C2's record: work_item_moved when to_state, work_item_not_moved when reason

@dataclass(frozen=True)
class Confirmed:
    kind: str              # "ok" | "reposted" | "lost"
    why: str               # section 4's claim_lost why when "lost", else ""
    comment: str           # the progress comment's id after the confirm, "" when none

def take(cfg, repo, number: str, *, item_id: str, run: str, phase: str, status: str) -> Taken: ...
    # section 3; raises BoardsClaimed (held, unknown owner, raced twice) or ValueError (C8's other start refusals)
def confirm(cfg, repo, row: dict, *, run: str, phase: str, status: str, pr: str | None) -> Confirmed: ...
    # section 4, checked in this order: item not_found, tag gone, newest progress comment names another run
    # (each "lost"; the comment edit to "stopped: claim removed" is best effort), then edit ("ok") or post
    # ("reposted"); any other AdoError, or OSError, is raised for claim_sync_failed (action "confirm")
def release(cfg, repo, row: dict, *, final: str) -> str: ...
    # section 8: raises AdoError or OSError when the tag can't be removed (claim_release_failed); returns "" or why
    # the comment edit failed (claim_sync_failed, action "comment"); `final` is one of section 8's final lines
def release_item(cfg, repo, number: str) -> list[str]: ...
    # section 10: C8's lines; raises AdoError or ValueError, which backlog.release_item turns into Refused
```

The phase position `(i, n)` comes from `cfg.phases`; a phase it does not hold gives `None`.

**C4. `claim_sync.py`** (`__all__` swaps `target` for `place`; the other hooks keep their signatures and dispatch on
the row's `where`):

```python
@dataclass(frozen=True)
class Place:
    where: str             # "git" | "boards"
    item: str              # the claim's item id: the backlog item, or "ab-<N>" (section 2)
    work_item: str = ""    # "N" when where is "boards", else ""

def place(cfg, repo, pipeline: str, params: dict, new_module: dict | None) -> Place | None: ...
def start(cfg, repo, pipeline, params, opts, new_module) -> tuple[str, claims.Claim | claims_boards.Taken] | None: ...
    # refusals stay ValueError (BoardsClaimed is one); nothing is left behind by a refusal
def record(cfg, run, held: claims.Claim | claims_boards.Taken) -> None: ...
    # item_claimed; from a Taken also work_item_moved or work_item_not_moved, and claim_sync_failed
    # (action "comment") when comment_error is set
def release_start(cfg, repo, run, held: claims.Claim | claims_boards.Taken, reason: str = "failed") -> str: ...
```

`release_merged(cfg, repo, fetch=False) -> list[str]` keeps its signature; the ids it returns include the Boards
claims it released (`MergeState.state` `MERGED` or `CLOSED`, D14).

**C5. `forge.Forge.merge`**:

```python
def merge(self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str,
          *, transition: bool = False) -> None: ...
```

`GitHubForge.merge` accepts and ignores `transition`; `AzureForge.merge` passes it to
`_complete_body(..., transition)`, which sends `transitionWorkItems: transition`. Every existing caller is
unchanged (the default is A5's `false`).

**C6. `ado_http`**:

```python
COMMENTS_API_VERSION = "7.1-preview.4"           # the work item comments API (C9)
API_VERSIONS = (API_VERSION, COMMENTS_API_VERSION)
def request(conn, token, method, path, *, query=None, body=None, project=True, limit=REPLY_MAX,
            patch: bool = False, api_version: str | None = None) -> object: ...
```

`patch=True` sends `Content-Type: application/json-patch+json` and needs `method == "PATCH"` and a list `body`;
otherwise it is a `ValueError` before any call. `api_version` `None` is `API_VERSION`; a value outside
`API_VERSIONS` is a `ValueError`; an `api-version` key in `query` is still dropped. `pages` is unchanged.

**C7. Events** (`state.py`). A git claim's events are written exactly as today, with no `where` key, so a GitHub
run's events are byte-identical; a Boards claim's events carry `where: "boards"`, and a missing `where` reads as
`git`. Every `REQUIRED` row of an existing event is unchanged.

| Event | Boards fields |
|---|---|
| `item_claimed` | `item`, `where`, `work_item` (`"N"`), `ref: "AB#N"`, `sha: ""`, `phase`, `status`, `rev` (int), `comment` (id or `""`), `by`, `tag` |
| `claim_advanced` | `item`, `where`, `sha: ""`, `phase`, `status`, `comment` |
| `claim_released` | `item`, `where`, `reason` (the git claim's values for the same trigger) |
| `claim_lost` | `item`, `where`, `why` (section 4), `key` |
| `claim_release_failed` | `item`, `where`, `error` |
| `claim_sync_failed` | `item`, `where`, `action` (`confirm`, `comment`, `claim`, `sync`), `error` |
| `claim_comment_posted` (new) | `item`, `where`, `comment`, `reposted` (bool: `false` for the post the claim owed, `true` for a deleted comment); `REQUIRED`: `("item", "comment")` |
| `work_item_moved` (new) | `issue` (`"N"`), `from`, `to`; `REQUIRED`: `("issue", "to")`; from `record` (claims on) or `issue_status.mark` (claims off) |
| `work_item_not_moved` (new) | `issue`, `reason` (`unknown_state`, `no_in_progress_state`); `REQUIRED`: `("issue", "reason")` |
| `issue_marked` | unchanged fields; on Boards `label` is the tag (`""` when none) |
| `issue_linked` | unchanged fields; on Boards `how` is `relation` or `present` |
| `host_write_pending` | `what: "boards_claim_release"`, `target: "AB#N"`, `reason` (A2's fields) |

`state["claim"]` gains `where` (`"git"` when the event has none), `work_item`, `comment` and `tag` (each `""` when
absent). `claim_advanced` updates `comment` when the event carries one, and `claim_comment_posted` sets it.

`error` and `why` texts pass `ado_http.redact` and `claim_sync._cut` (300 characters), as today.

**C8. Messages** (fixed texts; `<name>` cleaned as in section 3):

| Where | Text |
|---|---|
| start refused, held | `AB#N is taken by <name>: run <run>, phase <phase>, updated <time> (agentflow backlog release --work-item N frees it)` |
| start refused, no comment | `AB#N is taken by unknown owner (no agentflow progress comment); agentflow backlog release --work-item N frees it` |
| start refused, raced twice | `AB#N changed while agentflow claimed it; start again` |
| start refused, unreachable | `could not reach Azure Boards to claim AB#N: <kind>; start again when it is reachable, or set backlog.claims: false` |
| start refused, `auth` or `policy` | A2's fixed auth texts, unchanged |
| intake, `not_found` (and a start's claim read) | `work item AB#N was not found in <project>` |
| intake, any other `AdoError` | `Azure Boards refused to read AB#N: <kind>` |
| a bad number on a Boards tracker | `--issue takes a work item number such as 42 or AB#42, not '<ref>'` (`<ref>` as `repr`, as today) |
| `claim_lost` whys | section 4's table |
| `backlog release`, held | `AB#N: released the claim of <by> (run <run>, <phase>, updated <updated>)` |
| `backlog release`, tag but no readable progress comment | `AB#N: released a claim with no agentflow progress comment` |
| `backlog release`, untagged | `no claim on AB#N` |
| `backlog release`, a local run held it | the git release's two lines (`run <id> holds this claim here: …`), unchanged |
| `backlog release`, failed | `could not free the claim on AB#N: <kind>` (printed as `error: …`, exit 1) |
| `backlog release --work-item N`, not a Boards tracker | `--work-item needs an azure_boards tracker` (`error: …`, exit 1) |
| progress comment final lines | section 8's table, and `stopped: claim removed` (section 4) |

`<kind>` is an `AdoError` kind (`ado_http.KINDS`); `<project>` is `azure_boards.project`. No message carries a
token, an email address or a reply body.

**C9. Azure REST calls** (all through `ado_http.request`, project-scoped unless marked; `{type}` and every id are
path segments `ado_http` quotes):

| Purpose | Call | api-version | Body / query |
|---|---|---|---|
| read an item | `GET wit/workitems/{N}` | `7.1` | `$expand=relations` |
| claim, release, tag, move, relation | `PATCH wit/workitems/{N}` | `7.1` | JSON Patch (`patch=True`), first op `test /rev` |
| a type's states | `GET wit/workitemtypes/{type}/states` | `7.1` | — (`name`, `category` of each) |
| newest comments | `GET wit/workItems/{N}/comments` | `7.1-preview.4` | `$top=20`, `order=desc` |
| post a comment | `POST wit/workItems/{N}/comments` | `7.1-preview.4` | `{"text": …}` (HTML, no `format` query, D16) |
| edit a comment | `PATCH wit/workItems/{N}/comments/{id}` | `7.1-preview.4` | `{"text": …}` |
| display name | `GET connectionData` (organization, `project=False`) | `7.1-preview.1` (preview only; plain `7.1` is a 400, issue 186) | — (`authenticatedUser.providerDisplayName`) |

The relation op is `add /relations/-` with `{"rel": "Hyperlink", "url": <PR URL>}`. The web URL is
`<base_url>/<project>/_workitems/edit/<N>`. Nothing else is called; nothing parsed from a reply becomes a path, a
query value, an argv element or a URL the engine follows.

**C10. Command line.** No dashboard route is added or changed: a Backlog Start of an item with `issue:` reaches
`pipeline.start` as today and shows its refusal as today.

| Command | Contract |
|---|---|
| `agentflow run <lane> --issue N` | on an `azure_boards` tracker `N` may be `N`, `#N` or `AB#N` (`intake.issue_number(ref, *, boards=False)`); `params.issue` is always the bare number |
| `agentflow run <lane> --work-item N` | the same option (`dest="issue"`); `--issue` with `--work-item` is argparse's mutual-exclusion error, exit 2 |
| `agentflow backlog release (<id> \| --work-item N)` | exactly one (argparse's mutual-exclusion error, exit 2, otherwise); `backlog.release_item(cfg, repo, item_id, *, work_item=None) -> list[str]`; the lines of C8 |

### Contracts this module needs

- A2's `ado_http.request`/`AdoError`/`redact`, `ado_auth.token`, `integrations_run.connection_for`, `owe` and
  `settle_pending`, the switches and `HostOff`.
- A3's `create_draft_pr(work_item=)`, `feature_lane.issue_line`, `work_item_for`, `_work_item`, `forge.pr_url_pattern`.
- A5's `AzureForge.merge` and `_complete_body` (`transitionWorkItems`), `pr_merge_state`'s `MERGED`.
- `claim_sync`'s hook points and `raise_hitl`'s `claim_lost` stop; `claims` (git) unchanged.

A7 will need `claims_boards.newest_progress`, `Progress` and `AzureTracker.comments` for the Backlog cards, and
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
  phase and final state (the fixed line carries `phase=`), a name with `@`, markup, quotes and `&` in a name
  escaped (no `<`, `>` or link survives), no `format` key sent; `take` (untagged → claimed with exact patch ops;
  tagged with a progress comment → refusal naming the holder; tagged with none → the unknown-owner refusal; the race:
  exactly one of two takes wins and the other is refused; a 5xx → the unreachable refusal and no patch);
  `confirm` (each row of section 4's table); `release` (tag removed with the revision test, one conflict retried, a
  second → raises; the comment's final line; an untagged item).
- **`test_tracker_azure.py`**: `issue` builds the exact `issue.md` body (hostile HTML, missing fields, an epic type),
  `closing_line` for each `complete_on_merge`/epic pair, `link_pr` adds a relation once and never doubles one,
  `move` for each state category, a named state, an unknown state, an epic.
- **End to end** (`fake_agent.py` on the A3–A5 Azure fixture repository, one test per acceptance criterion):
  (1) `run feature --work-item N` claims the story (tag and `Active` in one patch), posts one comment, edits that
  same comment at every phase (one comment id across the run, the fake sees no second post), and the PR carries
  `workItemRefs` and `AB#N`; (2) two starts in two threads against one item: exactly one run directory, the other
  refused naming the holder; (3) the fake removes the tag mid-run: the next phase stops `claim_lost`, branch and PR
  kept, comment says `stopped: claim removed`; an approve with the item untagged claims it again; (4) a 5xx on
  confirm: `claim_sync_failed`, the run goes on, the next phase edits the comment; (5) a cancelled run and a failed
  run release at once; a `done` run keeps the tag until the fake marks its PR completed, then `release_merged`
  removes it with `done: PR !N merged`, and one whose PR the fake marks abandoned releases with `stopped: PR !N
  closed without merging` while an open PR keeps the tag; (6) `backlog release --work-item N` frees a held item and the holding run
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
| D1 | A `done` run keeps its tag until its PR merges, as the git claim waits for `release_merged`; the merge releases it with `done: PR !N merged`. A failed, cancelled or archived run releases at once; a PR closed without merging releases too (D14). (idea q1) |
| D2 | A tagged item with no readable progress comment refuses the start ("taken by unknown owner …"); the tag alone is the claim. (idea q2) |
| D3 | With `backlog.claims: false`, a Boards run mirrors the GitHub label path: the tag as a plain marker (no refusal, removed at the end), the state move, one start comment never edited, the PR link; `in_progress_tag: ""` adds no tag and no comment. (idea q3) |
| D4 | `agentflow backlog release --work-item N` is built in A6 (moved from A7's Rollout row). (idea q4) |
| D5 | The claim's place is chosen per start by `claim_sync.place`: on a Boards tracker with claims on, any run with `params.issue` claims on the work item, never also on a git ref; everything else keeps today's git rule. |
| D6 | The claim events keep their names (`item_claimed`, `claim_advanced`, `claim_released`, `claim_lost`); a Boards claim's events carry `where: "boards"`, a git claim's carry none (byte-identical, C7); the proposal's `claim_taken`/`claim_synced` names are the existing ones. A row with no `where` is `git`. |
| D7 | The confirm runs only when `(phase, status)` changes, as the git `sync` does, so the comment edit is the heartbeat and a turn with no change calls nothing. |
| D8 | A comment that cannot be posted at the claim does not undo the claim: the next confirm posts it; a deleted comment is posted again at most once per confirm. |
| D9 | The name shown is Azure's display name, cleaned; one holding `@` is shown as `agentflow user`, so no email address appears. |
| D10 | The PR in a progress comment is `PR !N` on Azure Repos and the PR's URL on a GitHub forge (`#N` would mention a work item). |
| D11 | `transitionWorkItems` is `true` only for a Boards tracker, `complete_on_merge: true`, a work item and no epic. |
| D12 | The tag removed at release is the one recorded at the claim, never the pack's current value. |
| D13 | The fixed claim line is `agentflow-claim: v1 run=<id> phase=<phase>` (`phase` under `[a-z][a-z0-9_-]{0,39}`); the one anchored pattern accepts it with or without `phase=`, and a line without reads as phase `unknown`. The human first line is never parsed. (Q1; section 5, C3) |
| D14 | `release_merged`'s Boards branch releases a `done` run's claim on `CLOSED` as well as `MERGED`, with the final line `stopped: PR !N closed without merging` (GitHub forge: the PR URL), from the same `pr_merge_state` read. This differs from the git claim, which waits for the backlog item to be `done`. (Q3; sections 8, C4, test 5) |
| D15 | The four new keys (`in_progress_tag`, `epic_types`, `state_on_start`, `complete_on_merge`) are `_PROTECTED_KEYS` entries, edited by hand like `azure_boards.project`; Settings form fields wait for a rule that hides an off host's fields. (Q2; section 11) |
| D16 | The progress comment is HTML with no `format` query: the two lines joined by `<br>`, every value `html.escape(quote=True)`d, no other markup; post and edit use the same format. The parser (`ado_html.to_text`) is unchanged. (Q4, API review; section 5, C3, C9) |

## Open Questions

None.

### Resolved

**Resolved (2026-12-11, grill, each as recommended)**

- **Q1 — The phase in the fixed claim line.** The fixed line is `agentflow-claim: v1 run=<id> phase=<phase>`; the one
  pattern accepts it with or without `phase=` (D13; sections 5, C3).
- **Q2 — Settings page for the four new keys.** All four are `_PROTECTED_KEYS` entries, edited by hand (D15; section 11).
- **Q3 — A `done` run whose PR is closed without merging.** `release_merged` releases it on `CLOSED` with `stopped: PR
  !N closed without merging` (D14; sections 8, C4, test 5).

**Resolved (2026-12-11, API review, each as recommended)**

- **Q4 — The progress comment's format.** HTML with no `format` query, values `html.escape`d, no other markup (D16;
  sections 5, C3, C9).

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
The work touches the security overlay's paths (`intake.py`) and reads hostile HTML and comments from Azure, so the
plan adds `security-and-hardening` and the review uses the `security-auditor` agent.
