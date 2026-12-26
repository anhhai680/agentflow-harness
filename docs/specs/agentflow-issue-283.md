# Spec: GitLab L5: the tracker, so GitLab issues become cards and start runs — V1

Status: proposed

**Depends on:** issue-282

Module `issue-283`, from GitHub issue #283. It is slice **L5** of the approved [`agentflow-gitlab.md`](agentflow-gitlab.md)
("the GitLab spec": §5, D4, D5, D15, D16, D27, D28). That spec settles what is built. This one settles how L5 fits the code
at `8b47b3c8`, where the line numbers come from. D1–D4 are the answers to the four idea questions, D5–D13 were stated with
those questions and taken as settled, D14–D31 are derived from the issue, the GitLab spec and the code, and D32–D39 come from
the API review.

In short:

- An open GitLab issue shows as a Backlog card, and a card or `--issue N` starts a run from it.
- The run labels the issue, comments on it, links its merge request (MR) and takes the label off when it ends.
- Review findings that are left over are filed as GitLab issues.
- When merging the MR won't close the issue, the MR description says so. agentflow never closes it.
- A confidential issue is never a card and never starts a run. One that turns confidential during the run stops it before
  the run's branch is pushed.
- There is no new config key. `autonomy.residual_findings: issue`, the engine's default, becomes valid on GitLab.

## Objective

**The problem.** Since L4 a GitLab run goes from its start to a merged MR, but it can't begin from an issue: `--issue N` is
refused, the board shows no issue cards, and every pack must turn off filing findings as issues.

**Who benefits:** a developer whose code and issues are on `gitlab.com` or a self-managed GitLab, who gets what a GitHub
user already has.

**What "done" means:** on the fake server, for `gitlab.com` and for an Enterprise host, an issue card starts a run; the
issue gets its label and its MR link, and is released at the end.

## Assumptions

1. L4 is merged, with its contracts ([`agentflow-issue-282.md`](agentflow-issue-282.md)).
2. **Nothing here was tried on a real GitLab** (D12). See "Checks by hand".
3. These facts were read on 2026-12-26 in GitLab's public docs, or in its public source (`master`):
   - the issue list takes `state`, `labels` (comma-separated, all must match), `issue_type` and `confidential=false`; the
     words `None` and `Any` have a special meaning in `labels`;
   - `add_labels` creates a label that doesn't exist; `POST labels` needs a `name` and a `color`, and answers 409 "Label
     already exists" for one that does;
   - an issue takes at most 100 labels and a description of 1,048,576 characters;
   - a link's `link_type` is `relates_to`, `blocks` or `is_blocked_by`, and only links the token may see are returned;
   - quick actions run in notes sent through the API;
   - **`closes_issues` is filled in the background after an MR is created.** The same job sets the MR's `prepared_at`
     afterwards. The list is empty when the target isn't the default branch, and leaves out a project that turned off
     closing referenced issues.
4. These are not in the docs we could read. None has to be true for the code to be safe:

| Assumed | If it is wrong |
|---|---|
| `GET issues/:iid` returns incidents and tasks, and no epics | such an issue can't start a run: it reads as "not found" |
| Removing a label the issue doesn't have succeeds | `issue_status_failed` is recorded; nothing else changes |
| A confidential issue the token can't read answers 404 | the refusal has another text; no run starts either way |
| The `links` reply isn't paged | a card could miss a blocker; the client follows `X-Next-Page` if one is sent |
| `prepared_at` is set on every supported version (15.6 and later) | the link stays unrecorded, with a recorded failure; the run goes on |

## What changes

| On a GitLab forge | Today (L4) | After L5 |
|---|---|---|
| `--issue N` | refused (`GITLAB_NO_ISSUES`) | starts a run, unless the issue is confidential |
| `issues.sync_label` | ignored: the dashboard switches the sync off | open issues become cards, with blockers |
| The run's issue | nothing written | label, start comment, MR link, release |
| `autonomy.residual_findings: issue` | a `validate` error | files each finding as a GitLab issue; it is the default again |
| `issues.*` in `validate` | not checked at all | checked, including commas in `issues.epic_labels` |
| `issue-N` modules | never read as done from the issue | done when GitLab says the issue is closed |
| `backlog.claim_ref: refs` | a `validate` error | unchanged (D6) |

Nothing changes for GitHub, GitHub Enterprise, Azure Repos or Azure Boards. The `explain` golden files stay as they are.

## Contracts

### Contracts this module provides

**C1. `tracker_gitlab.GitLabTracker`**, a `tracker.Tracker` that replaces `UnbuiltGitLabTracker`.

```python
# tracker_gitlab.py
def tracker_for(repo: Path, cfg: Config) -> GitLabTracker: ...   # reads nothing: no file, no `origin`, no token
class GitLabTracker(gitlab_repo.GitLabRepo): ...                 # C7
```

`tracker.for_repo` returns it for both GitLab kinds once the pair's switch is on, and raises `HostOff(<pair>)` before any
import otherwise, as today. `name` is the pair's, `finding_format` is `markdown` and `ref_prefix` is `#`. The `repo` argument
of each method is ignored, because the tracker is bound to one repository. `number` is sent without leading zeros.

| Method | Returns |
|---|---|
| `issue` | `{"title": str, "body": str, "url": str, "labels": [{"name": str}]}`; a null description is `""` |
| `issue_state` | `{"state": "OPEN" \| "CLOSED"}`, for a confidential issue too: it is only a word |
| `issue_status_facts` | `({"state", "labels", "blockedBy"}, False)`. `blockedBy` is C8's shape, or None when the issue was read and its links weren't |
| `open_issues` | `(rows, False)`, newest first, at most `min(limit, 100)` rows of `{"number": int, "title", "url", "labels"}`. It reads one page and no blockers |
| `add_label`, `remove_label`, `create_label`, `comment` | None. `create_label` counts a 409 as success |
| `link_pr` | `keyword` or `mention` (C4) |
| `file_finding` | `Filed(number, url, link, error)`; `link` is `related`, `none` (the run has no issue) or `failed` |
| `closing_line` | `Closes #N`, or `Related to #N` for an epic. It calls nothing |
| `read_blockers` | C8. It isn't in the `Tracker` protocol: only the GitLab branch of the card sync calls it |

**Errors.** Every failure is a `HostError` with a fixed text. In this order, the first that applies, and all before a token is
read: `NOT_GITLAB_ORIGIN`, the pair's `NO_GITLAB_CONNECTION_LINE`, `OTHER_PROJECT_URL` (`link_pr` only), and
`GITLAB_BAD_LABEL` for a label `gitlab_text.label` refuses. Then a `GitLabAuthError` or `GitLabError`, unchanged, except:

| From | When | Text |
|---|---|---|
| `issue`, `issue_status_facts` | the issue isn't open to all (C3) | `GITLAB_CONFIDENTIAL` |
| `issue`, `issue_status_facts` | GitLab answers 404 | `GITLAB_ISSUE_NOT_FOUND` |
| `link_pr` | the MR has no `prepared_at` after the last try | `GITLAB_MR_PREPARING` |

- A label method never raises a `ValueError`: `issue_status` doesn't catch one there, so it would end the run.
- No other method's text may hold the words "not found": `issue_status._add_label` reads them as "the label doesn't exist".

**Which writes may be repeated.** `add_label`, `remove_label` and `create_label` may. `comment` and `file_finding` may not:
after `network` or `server` nobody knows whether GitLab did it, so the tracker never sends them twice.

**C2. `gitlab_issues.py`**, pure (no file, clock or request). It imports no engine module that makes a request:

```python
BLOCKERS_EVERY_S = 600
PROJECT = re.compile(...)      # a project's path: two or more names of [A-Za-z0-9_.-], joined by `/`
PROJECT_MAX = 512

def is_open_to_all(reply: Mapping[str, object]) -> bool: ...                                 # C3
def own_url(hostname: str, project: str) -> re.Pattern[str]: ...    # this project's issues; group 1 is the number
def any_url(hostname: str) -> re.Pattern[str]: ...                  # any project's; group 1 the path, group 2 the number
def issue(reply: object, number: int, web_url: str) -> dict | None: ...                      # `issue`'s dict
def state(reply: object, number: int) -> Literal["OPEN", "CLOSED"] | None: ...
def card_rows(reply: object, label: str | None, web_url: str) -> list[dict] | None: ...      # `open_issues`' rows
def blockers(links: object, hostname: str) -> dict[str, dict] | None: ...                    # C8's two lists
def closes(entries: object, number: int, project_id: int) -> bool | None: ...
def due(cards: Sequence[dict], cached: Sequence[dict], now: datetime) -> list[str]: ...      # C8
```

- None of them raises. `None` means "a reply agentflow refuses", and the tracker raises `GitLabError("refused")` for it.
- `web_url` is `https://<connection's host>/<origin's project path>`, from C7. Every URL handed back is
  `<web_url>/-/issues/<N>`, or the same form for another project of a link. A reply's `web_url` is only matched.
- `own_url` and `any_url` match exactly `https://<hostname>/<path>/-/issues/N` or `…/-/work_items/N`, with `fullmatch`, letter
  case ignored and ASCII only. A port, query, fragment, user name or other host doesn't match. `N` has 1 to 10 digits and no
  leading zero, the bound `intake.issue_number` has.
- **One issue:** `iid` must be the number asked for, `title` a string, `description` a string or null, `state` `opened` or
  `closed`, and `labels` a list of strings. Anything else is refused.
- **`card_rows`:** a reply that is no list is refused. A row is left out, without an error, when a field above is odd, its
  `state` isn't `opened`, its `issue_type` isn't `issue`, it isn't open to all, or it lacks `label` (compared as
  `backlog._fold` does; `None` asks for no label).

**C3. The confidential rule.** `is_open_to_all(reply)` is true only when `confidential` is exactly `false`. A missing or odd
value counts as confidential. The one text for a refusal is `GITLAB_CONFIDENTIAL` (C9), which never holds the title.

Where a person sees a refused start:

| Start | Shown |
|---|---|
| `run --issue N`, or a module whose backlog item has `issue: N` | `error: <text>` and exit 1, as for any `HostError` at a start. No run, branch or claim exists |
| `POST /api/backlog/start` for a card | 202, as for every accepted start. The start then fails, and the card shows the text as its failure |
| `explain`, `run --dry-run` | nothing: they make no request on any host, so they can't tell |

**C4. `mention`**, a new value of the `issue_linked` event's `how`, next to `keyword`, `api` and `comment`. It means that GitLab
prepared the MR and doesn't list the issue among those the merge closes. It is never recorded while the MR's `prepared_at` is
empty. The event's fields stay `issue`, `pr` and `how`. An entry of `closes_issues` counts only when its `iid` is the issue's
number and its `project_id` is the MR's own `project_id`.

**C5. The run's label is always released.** When `integrations_run.gitlab_off(cfg, run.repo, run)` is true (the switch is off, no
connection serves the repository, or `cfg` is None), `release` calls `integrations_run.owe(run, <the run's kind>,
"issue_label_remove", N, label=<label>)`. The sweep that exists today sends it later and writes `issue_released`. A removal
that GitLab refuses is `issue_status_failed`, as on GitHub, and isn't owed.

**C6. `integrations.issue_cards_on(hosts: Hosts, switches: Switches) -> bool`**: whether a repository's issues may become cards.
On a GitLab forge it is that kind's switch; everywhere else it equals `hub_on`. `hub_on` keeps its meaning (`gh` calls), so
Dependabot and the vuln lane stay off on GitLab.

- `GET /api/backlog` keeps its shape. `POST /api/backlog/file` with `op: add_issue` answers 404 only when
  `issue_cards_on` is false. `POST /api/backlog/start` no longer answers 409 because the card is a GitLab issue.

**C7. `gitlab_repo.GitLabRepo`**, the base class of `GitLabForge` and `GitLabTracker`. It holds what moves out of `forge_gitlab.py`,
with the same names and behaviour: `_remote`, `_where`, `_session`, `_project`, `_web_path`, `_mrs`, `_iid`, `_read` and
`pr_url_pattern`, the texts `NOT_GITLAB_ORIGIN`, `OTHER_PROJECT_URL` and `BODY_UNREADABLE`, and the helpers `_refused`,
`_positive` and `_read_body`. `__init__(repo, cfg)` reads nothing. `forge_gitlab` keeps the texts as imports, so
`forge_gitlab.NOT_GITLAB_ORIGIN` stays valid. No module but the two that subclass it imports it.

**C8. Blockers.** One shape on every host, the one GitHub's reply has:
`{"nodes": [{"number": int, "url": str, "state": "OPEN" | "CLOSED"}], "totalCount": int}`.

```python
# on GitLabTracker
def read_blockers(self, numbers: Sequence[str], *, seconds: float = 30) -> dict[str, dict]: ...
```

- It returns `{number: {"blockedBy": …, "blocking": …}}` for the cards it read or failed to read, in the order given, and
  never raises a `HostError`. `is_blocked_by` fills `blockedBy`, `blocks` fills `blocking`, and `relates_to` is left out.
  A card whose own read failed has `{"blockedBy": None, "blocking": None}`. Only the cards the round didn't reach are
  left out (D40).
- A link that can't be used (an odd field, an unknown `link_type`, or a URL that doesn't match `any_url`) becomes a node with
  the URL `""`, in both lists when its type is unknown. `_parse_refs` then marks the list as not known, as for GitHub.
- `not_found` and `refused` fail that one card's read and the round goes on. Any other error ends the round, and the card
  it happened on counts as not reached. So do `seconds`,
  checked before each card. The client may still wait for one `Retry-After` (at most 60 seconds) inside a read.

A cached card in `backlog_state.json` keeps its fields and gains one, for GitLab cards only:

| Field | Value |
|---|---|
| `deps_at` | the UTC time of the last good read, ISO 8601 in whole seconds, as `issues_at`; absent when there was none |

- A read is good when both lists are complete. A card is **fresh** when `deps_complete` is true and `deps_at` parses and
  lies between 0 and `BLOCKERS_EVERY_S` seconds before now. A fresh card keeps its lists, and every other one is due.
- `due` returns the due numbers: those without a usable `deps_at` first, in board order, then the oldest `deps_at` first.
- A due card that wasn't read has empty lists, `deps_complete: false`, its old `deps_at` and a `deps_note`:
  `UNKNOWN_GITLAB` when the round ended before it (it is missing from the reply), `UNKNOWN_BAD` when its own read failed
  (its lists are None in the reply, which `_parse_refs` already reads as `UNKNOWN_BAD`). The board's `issues_note` holds
  `UNKNOWN_GITLAB` once when any card has it. `deps_at` never reaches the page.

```python
# issue_cards.py
class IssueHost(NamedTuple):
    name: str                  # "GitHub" or "GitLab", for the texts
    own: re.Pattern[str]       # a card's own URL; group 1 is the number
    ref: re.Pattern[str]       # an issue's URL in any repository; group 1 its path, group 2 the number
    repo: re.Pattern[str]      # a repository's path, as a cached ref holds it
    repo_max: int
    truncated: str             # the `deps_note` of a list that is too long

GITHUB_HOST: IssueHost         # today's ISSUE_URL, ISSUE_REF_URL, REPO_NAME, REPO_MAX and UNKNOWN_TRUNCATED
UNKNOWN_GITLAB = "GitLab did not answer for every card; it is asked again at the next refresh"
UNKNOWN_TRUNCATED_GITLAB = "the list is longer than agentflow reads"

def host_for(cfg: Config, repo: Path) -> IssueHost: ...
```

- `_here`, `_parse_refs`, `_cached_refs`, `_parse_issues` and `backlog._synced` gain a last parameter `host: IssueHost =
  GITHUB_HOST`, so today's calls and tests stay valid. Every call in `backlog.py` passes `host_for(cfg, repo)`.
- `host_for` returns `GITHUB_HOST` for every tracker but GitLab's. For GitLab it reads `origin`, no token, and never raises: when
  `origin` isn't on the pair's host, its patterns match nothing. It imports `gitlab_issues` inside that branch.
- Both new notes join `UNKNOWN_REASONS`, the only words a cached `deps_note` may hold.

**C9. Fixed texts**, constants in `integrations.py`, shown whole and never matched by a part of the text:

| Name | Text |
|---|---|
| `GITLAB_CONFIDENTIAL` | Issue #{number} is confidential. agentflow does not start or publish a run from a confidential issue. |
| `GITLAB_ISSUE_NOT_FOUND` | Issue #{number} was not found in this GitLab project. Epics can't start a run. |
| `GITLAB_BAD_LABEL` | That label can't be sent to GitLab: a label is one line without a comma. |
| `GITLAB_MR_PREPARING` | GitLab is still preparing the merge request. |
| `GITLAB_NOT_PUSHED` | The run's branch was not pushed: {reason} |
| `GITLAB_WONT_CLOSE` | Merging this merge request won't close issue #{number}. Someone has to close it by hand. |

`backlog.py` gains `TAKEN_GITLAB` and `ISSUE_RESPONSIBILITY_GITLAB` ("GitLab issue #{number}") beside their GitHub and Boards forms.

**C10. `issue_link_lane.IssueLinkLane`**, an `Executor` mixin, and one pure function:

```python
def link_issue(self) -> None: ...               # `issue_status.link`, then the description after a new `mention`
def issue_refusal(self) -> str | None: ...      # None: the branch may be pushed; else GITLAB_NOT_PUSHED, filled in
def stopped_by_issue(self, key: str) -> bool: ...    # `issue_refusal`, raised as the stop; True when it stopped

def unclosed_line(events: Sequence[dict]) -> str | None: ...    # GITLAB_WONT_CLOSE for a `mention`, else None
```

- `link_issue` never raises. On another host it calls `link` and nothing else. When this call recorded a `mention`, it writes
  the description again; a failure is an `issue_status_failed` event with the `action` `close_note`.
- `issue_refusal` reads the issue through the tracker's `issue`. It makes that request only when the run's recorded forge is
  GitLab, `params.issue` is set and the run has no `pr_opened` event. Otherwise it is None. `{reason}` is the text of the tracker's `HostError`, whatever it is.
- `stopped_by_issue` raises the stop with the kind `blocked`, the step's `key`, no questions and `human_only=True`. After
  `agentflow approve`, `finish` runs again and checks again. `open_early_pr` calls `issue_refusal` and puts its text in the
  `reason` of `early_pr_failed`.
- No event type, stop kind or `state.REQUIRED` row is new.

**C11. `gitlab_text`** gains two functions. Each returns a `Safe` and raises `ValueError` for a name that is empty, holds a comma
or a control character (a line break is one), or isn't a `str`. The message never holds the name:

```python
def label(name: str) -> Safe: ...                 # one label, unchanged
def labels(names: Sequence[str]) -> Safe: ...     # several, joined with `,`; a plain join would lose the `Safe`
```

**C12. `finding_issues.filed_number(state: Mapping[str, object], url: str) -> str | None`**: the number of a finding filed as an issue
on the run's own host, or None. It picks the pattern from `state`: `any_url` for a `gitlab_host`, else `issue_url` with the
run's `ghe_host` or None. `feature_lane._issue_link` calls it instead of `issue_url`. `issue_url` and `issue_number` don't change.

### What this changes in earlier contracts

| Earlier | Now |
|---|---|
| issue-280 C5: `UnbuiltGitLabTracker` and `integrations_run.tracker_unbuilt` | deleted, with the calls in `issue_status.py` and `finding_issue_lane.py`. `integrations.UnbuiltTracker` (Azure) stays. The `tracker_unsupported` event stays readable, because old runs have it |
| issue-280 C6: `GITLAB_NO_ISSUES`, `GITLAB_NO_FINDINGS` | deleted, with the two rows that say where `GITLAB_NO_ISSUES` appears |
| issue-280 C7: `start_line(cfg, repo, params=None)` | `start_line(cfg, repo)`: the parked line or None. `pipeline.start_refusal` keeps its signature |
| issue-280 C8: `gitlab_later` | keeps only the `claim_ref` error |
| issue-280 C1 and C4: `gitlab_text`, `GitLabForge` | two more functions (C11); the shared part moves (C7) and no result changes |
| `Tracker.link_pr`'s docstring | gains `mention`, and that it raises while the host prepares the pull request |

No other spec's "Contracts this module needs" names `issue-283` (checked 2026-12-26). L6 and L7 have no spec yet.

### Contracts this module needs

- From L1–L4, as they are: `gitlab_http.get`, `send` and `pages`; `gitlab_text.safe` and `title`; `gitlab_auth.token`;
  `integrations_run.gitlab_connection_for`, `gitlab_off` and `owe`; `forge_gitlab`'s `update_pr_body`; the run's `gitlab_host`.
- From the engine: `issue_status.link`, `hitl.raise_hitl`, `FeatureLane.write_pr_body`, `module_queue.issue_ref_done`.
- From GitLab, REST v4 under `projects/<origin's path>`:

| Purpose | Request | Sent | Read from the reply |
|---|---|---|---|
| Read one issue | `GET issues/:iid` | | `iid`, `title`, `description`, `state`, `labels`, `confidential` |
| Cards | `GET issues` (`get`, one page) | `state=opened`, `issue_type=issue`, `confidential=false`, `order_by=created_at`, `sort=desc`, `per_page`; `labels` unless it is `*` | the same, and `issue_type` |
| Blockers of one card | `GET issues/:iid/links` (`pages`) | | `iid`, `state`, `web_url`, `link_type` |
| Label on, label off | `PUT issues/:iid` | `add_labels` or `remove_labels` | nothing |
| Create a label | `POST labels` | `name`, `color` (always `#6699cc`), `description` when there is one | nothing |
| Comment | `POST issues/:iid/notes` | `body` | nothing |
| MR link | `GET merge_requests/:iid` | | `iid`, `project_id`, `prepared_at` |
| | `GET merge_requests/:iid/closes_issues` (`pages`) | | `iid`, `project_id` |
| File a finding | `POST issues` | `title`, `description`, `labels` when there are any | `iid` |
| Link a finding | `POST issues/:iid/links`, on the new issue | `target_project_id` (`origin`'s path), `target_issue_iid` (int), `link_type=relates_to` | nothing |

- `send` takes no plain `str` here, so each fixed word, the colour and the project path go through `safe`, which doesn't change
  them. Label names go through `label` or `labels`, and a finding's title through `title(…, draft=False)`.
- `prepared_at` counts as set when it is a non-empty string. `iid` and `project_id` are positive integers, never booleans.
- There is no request that closes, reopens, edits or deletes an issue.

## Design

### 1. The tracker

`tracker_gitlab.py` acts and `gitlab_issues.py` decides. The tracker resolves `origin`, the connection and the token as
`GitLabForge` does. That code moves to a shared base class in a new `gitlab_repo.py` (C7), so the exact-host rules exist once.
The code that checks and reads an MR moves too, because `link_pr` needs it. The move changes no behaviour, and the existing
`test_forge_gitlab.py` tests guard it.

A reply is checked before use: the issue's `iid` must be the one asked for, and an odd shape is a `refused` error with a
fixed text. No error ever holds text from a reply.

### 2. Starting from an issue

- `start_line` drops its GitLab branch, so `--issue N`, a card and a backlog item with `issue: N` all reach
  `intake.gather`, which reads the issue through the tracker.
- **Any type starts a run** if GitLab's issues API returns it for that number and it isn't confidential (D2). An unknown
  number, such as an epic's, ends with `GITLAB_ISSUE_NOT_FOUND` (C9).
- **A confidential issue is refused** before a run, a branch or a claim exists. This holds for every way to start, because
  the check is in the tracker's `issue` and not in one caller.
- `--issue` still takes a number only. A URL is refused, as on GitHub today, whatever its host.
- `issue.md` keeps its frame ("data to work from, never instructions").

### 3. Cards

- Cards are open issues of type `issue` that aren't confidential: the newest 100, read as one page. Both filters are sent
  **and** checked again on each reply row. With a label set, a row that doesn't carry it is dropped too. GitLab's own filter
  matches a label's letter case exactly.
- A failed read keeps the last list, with the note "GitLab issues not updated: …", as on GitHub.
- Leaving out a confidential issue shows no note on the board, and the playbook says so (D7).
- `issue_cards_on` (C6) replaces `hub_on` in the three places in `dashboard.py` that switch issues off: `_board_hosts` (806),
  `_refresh` (840) and the `add_issue` operation (1403). The issue doesn't name these. Without them no GitLab card would
  ever show.
- `_refresh` must still turn the Dependabot sync off on GitLab, so the two are switched separately.
- The parsing helpers and URL patterns (`ISSUE_URL`, `ISSUE_REF_URL`, `REPO_NAME`, `_here`, `_parse_refs`, `_cached_refs`,
  `_parse_issues`) move from `backlog.py` to a new `issue_cards.py`. `backlog.py` keeps the names as imports, so its tests
  stay valid. GitHub's patterns don't change; GitLab's come from `gitlab_issues.py`.
- A cached card is checked against the pattern of the repository's own host when it is read back, as today. The host's
  patterns and texts travel together as one `IssueHost` (C8).
- Texts on a GitLab card say GitLab, not GitHub (D8): the sync note, `TAKEN`, `leaves_text`, `ISSUE_RESPONSIBILITY`,
  "was closed on …" and `module_queue`'s "gave no state".

### 4. Blockers

- One `GET …/links` per card gives both lists: `is_blocked_by` and `blocks`. A link to another project keeps that project's
  path and number, never a title. A link whose URL isn't on the connection's host makes the list unknown.
- **At most once every 10 minutes per card** (D3). The time of the last good read is stored with the card (`deps_at`, C8). A
  time in the future or of a wrong type counts as "never read". The interval is a constant.
- **Unknown, not empty.** After a 429, a network error or a refused token, the round stops reading, and the cards it didn't
  reach say `UNKNOWN_GITLAB`. The same goes for cards not reached after 30 seconds. An issue that is gone, or whose links are
  odd, leaves only its own card unknown (D32). A card read less than 10 minutes ago keeps its list.
- An unknown card is due again at the next refresh. Cards that were never read go first, then those that waited longest.
- **The refresh in order:** `open_issues`, then `due`, then `read_blockers`, then the merge into the cached cards, in
  `issue_cards.py`. `backlog.sync_issues` calls it for a GitLab tracker only.
- **A start always asks GitLab now** (`_taken_now`): state, label and blockers of that one issue. If the issue can't be read,
  or is confidential, intake reads it again and refuses the start, as today. If only its links can't be read, `_taken_now`
  refuses the start itself, because intake doesn't read links (D33).

### 5. Label, comment and release

- `mark` adds `issues.in_progress_label` and posts the start comment. The comment holds the run id, lane, branch and label
  only, as on GitHub.
- `add_labels` creates a missing label, so `mark` needs no `create_label` on GitLab. `_add_label` creates one only when an
  error says "not found", and no label error of this tracker does (C1).
- A label's name is sent exactly as the pack has it. `gitlab_text.safe` would change a name that starts with `/`, so
  `gitlab_text` gains `label` and `labels` (C11). A label field never runs quick actions.
- `release` owes the removal when GitLab is off (C5). Today that path records a failure and the label would stay for good.
- `run_control.archive` also calls `link` and `release`, with no `Executor`. It may record a `mention`, but it doesn't write
  the description again (D34).

### 6. The MR link

1. `link_pr` reads the MR. While `prepared_at` is empty it tries again after 1, 2 and 4 seconds, then raises
   `GITLAB_MR_PREPARING`. `link` records the failure, and `ci` tries again on each round, as it does today.
2. When the MR is prepared, it reads `closes_issues`. An entry counts only when its number **and** its project match. Listed
   is `keyword`, else `mention`.
3. After a `mention`, the MR description gets one more line under `Closes #N` (D1): `GITLAB_WONT_CLOSE` (C9).
4. The line is rendered from the `issue_linked` event, so every later description has it. To show it on a draft too, the
   description is sent once more right after the event. If that fails it is recorded, and marking the MR ready sends it again.
5. Nothing extra is posted on the issue. An epic keeps today's comment and gets no such line.

The new steps live in `issue_link_lane.py`, an `Executor` mixin, as `link_issue` (C10). It replaces the `link(...)`
calls in `feature_lane.py` and `ci_lane.py` line for line. On other hosts it calls `link` and nothing else.

### 7. The confidential check before the first push

An issue can turn confidential while a run works on it. So a GitLab run with an issue reads it once more right before its
branch is first pushed (D4), which means while the run has no `pr_opened` event.

| Where | Confidential | GitLab can't be read |
|---|---|---|
| `finish`, first push | stops as `blocked`, nothing is pushed | stops as `blocked`; a retry checks again |
| the early draft MR (`ci.early_pr_after`) | nothing is pushed, `early_pr_failed` is recorded | the same |

- The early draft MR never stops a run by contract (`feature_lane.open_early_pr`). So the run goes on without it, and `finish`
  checks again and stops.
- The stop is `human_only`: the runner's resolver never takes it, because no session may decide to publish.
- There is no check after the first push: the title and the changes are public by then.
- A claim branch pushed at the start holds the run id, and so words from the title. They were public at that moment.

The check is `issue_refusal` in `issue_link_lane.py` (C10). The early draft calls it directly, and `finish` through
`stopped_by_issue`, because the stop `finish` raises for a failed push isn't `human_only`.

### 8. Findings

- `file_finding` sends the title through `gitlab_text.title` and the body through `gitlab_text.safe`, so a `/close` line
  arrives escaped.
- The new issue's number is read from the reply and checked. Its URL is built by the runner (C2).
- When the run has an issue, a `relates_to` link follows. Any failure of it is `Filed.link == "failed"` with a fixed reason.
  The issue exists, so it is never filed again.
- A label that can't be created is left off, as today.
- A create whose reply has no usable number is a failure, and is never sent again: the issue may exist.
- The PR text's list of findings links to the new issue through `finding_issues.filed_number` (C12), which picks the pattern
  from the run's recorded host. Without this the number would show with no link.

### 9. Settings and `validate`

`config_validate.py` calls `issue_policy` only when `hub_on` is true, so on GitLab no `issues.*` key is checked today. It will
use `issue_cards_on` or "is a GitLab forge", whichever the switches say, like the other GitLab checks.

| On a GitLab forge | Result |
|---|---|
| A comma in `in_progress_label`, `sync_label`, a `lane_labels` name or an `epic_labels` entry | error (D5) |
| `sync_label` is `None` or `Any`, in any letter case | error: GitLab reads them as "no label" and "any label" |
| `autonomy.residual_findings: issue` | valid |
| `backlog.claim_ref: refs` | error, as today |

- `issues.epic_labels` has no comma check on any host today. The new one is for GitLab only.
- The note "GitHub is off … `issues.*` … not checked" (`config_validate_hosts.py:481`) no longer names `issues.*` or findings on
  a GitLab forge.

**Settings page.** No key is added, renamed or removed, so the page has no new field. `autonomy.residual_findings` and the
`issues.*` keys keep their fields, and saving `issue` on a GitLab pack stops failing.

### 10. Tests

- `fake_gitlab.py` learns issues, links, labels, notes on issues, `closes_issues` and `prepared_at`. It fails the test on any
  request that closes, reopens or deletes an issue, and on unescaped quick actions in text.
- **Pure rules** (`test_gitlab_issues.py`): shapes and odd shapes, both URL forms at any depth, wrong hosts, the confidential
  rule with a missing value, and `due` with a clock the test gives: a future, missing or odd `deps_at`, and the order.
- **The tracker** (`test_tracker_gitlab.py`, rewritten): each request in the table above, a 429 in the middle of a board,
  409 and 412 on a label, a failed link, and a label that starts with `/` or holds a comma.
- **Whole runs** (`test_gitlab_issue_run.py`): the success criteria that name a run, on both kinds of host.
- **Seams:** `tracker_gitlab.py` and `gitlab_repo.py` join the list in `test_host_seams.py`. The switched-off check in
  `test_integrations_run_gitlab.py` gains the new modules.
- **Tests that expect the placeholder change:** `test_integrations_run_gitlab.py:240` and `:380`, `test_gitlab_run.py:356` and
  the `residual_findings` case in `test_validate_gitlab.py`.
- `test_integrations_run_gitlab.py:204` and `:214` pass `params` to `start_line`, which no longer takes it.
- The claim rules shipped in L2. Their tests are only confirmed (`test_gitlab_commands.py:128`).

### 11. Docs and version

- The playbook: §8 (issues and findings on GitLab, the line in the MR description), §12 (confidential stops and
  unknown blockers; "GitLab runs: the pack lines" loses its `residual_findings` line) and §14 (`issues.*`,
  `autonomy.residual_findings`).
- `docs/feature-map.md`: the `gitlab` entry. Its id stays.
- `ARCHITECTURES.md`: the module map. `CLAUDE.md`: the seam-rules sentence that says `tracker_gitlab.py` calls nothing until L5,
  and the modules that may import the client.
- `CHANGELOG.md`, and the next minor version in both places.

## Size limits

Files over 1,000 lines may not grow, and `ci_lane.py` may not cross 1,000. The plan pays for each added line in the same
change.

| File | Lines | How |
|---|---|---|
| `backlog.py` | 2170 | shrinks: the parsing helpers move to `issue_cards.py` |
| `feature_lane.py` | 1950 | the `link` calls are replaced one for one; the check before a push is paid for there |
| `dashboard.py` | 1886 | three conditions change in place |
| `pipeline.py` | 1311 | only docstrings that name `GITLAB_NO_ISSUES` |
| `module_queue.py` | 1310 | one text changes in place |
| `ci_lane.py` | 1000 | two `link` calls are replaced one for one |

## Security

`intake.py` is on the security overlay's list. The plan and the review use `security-and-hardening` and the
`security-auditor` agent for the whole slice.

| Threat | Mitigation |
|---|---|
| A confidential issue's text becomes public | refused by the tracker's own read, filtered out of cards twice, checked again before the first push; a missing field counts as confidential |
| A message leaks a confidential title | the refusal text holds the number only |
| Issue text tells the agent what to do | `issue.md` keeps its frame; guards, gates and the runner-only push still bind the session |
| Text from an issue or a finding runs a quick action | everything goes through `gitlab_text.safe`; the client refuses other text |
| A reply points agentflow at another host | URLs are built, not followed; a reply's URL is only matched against the connection's host |
| A token reaches another project | the shared base keeps L1's exact matching; the project path comes from `origin` only |
| An edited cache file changes the board | every cached field is checked again as it is read |
| Many cards exhaust GitLab's rate limit | one read per card per 10 minutes, and a round stops at the first 429 |
| The runner writes to issues that aren't its own | writes take only the run's issue number or the number of the finding just filed |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_issues.py agentflow/tests/test_tracker_gitlab.py agentflow/tests/test_gitlab_issue_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

The full suite runs in CI only.

## Project structure

```
agentflow/tracker_gitlab.py      the tracker (replaces the placeholder)
agentflow/gitlab_issues.py       new, pure: shapes, URLs, confidential rule, 10-minute rule
agentflow/gitlab_repo.py         new: origin, connection, token and reading an MR, shared with forge_gitlab.py
agentflow/issue_cards.py         new: the card parsing that leaves backlog.py, IssueHost, and GitLab's blocker refresh
agentflow/issue_link_lane.py     new, Executor mixin: the link, its note, and the check before the first push
agentflow/tests/                 test_gitlab_issues.py, test_gitlab_issue_run.py, test_tracker_gitlab.py, fake_gitlab.py
```

## Code style

```python
def is_open_to_all(reply: dict) -> bool:
    """Whether everyone who sees the project may see this issue. A missing or odd `confidential` counts as confidential."""
    return reply.get("confidential") is False
```

Pure rules take values and return values. A docstring says what holds, in one or two sentences.

## Boundaries

- **Always:** escape every text sent to GitLab; check a reply before using it; keep GitHub's and Azure's behaviour as it is.
- **Ask first:** a new config key; a write to any issue other than the run's own and its findings; the work items API or
  GraphQL.
- **Never:** close or reopen an issue; start or publish a run from a confidential issue; follow a URL from a reply; call `gh`
  for a GitLab repository; add a setting that lifts the confidential rule.

## Success criteria

On the fake server, for `gitlab.com` and for an Enterprise host unless a line says otherwise:

- [ ] An issue card starts a run. The issue gets its label, its comment and its MR link, and loses the label at the end.
- [ ] `--issue N` works for a project in a nested subgroup.
- [ ] A confidential issue is no card, and `--issue N`, a card start and a backlog item with `issue: N` all refuse it. No run,
      branch or claim exists afterwards.
- [ ] An issue without a `confidential` field is treated as confidential.
- [ ] An issue that turns confidential during the run stops it as `blocked` at `finish`, and the server never saw the run's
      branch, with and without `ci.early_pr_after`. An unreadable GitLab does the same, and a retry goes on once it answers.
- [ ] `--issue N` starts a run from an incident. A number GitLab doesn't return gives the "not found" text.
- [ ] An issue URL on another host is refused, in a reply and as the value of `--issue`.
- [ ] An issue the MR doesn't close is recorded as `mention` and stays open, and the MR description says that someone has to
      close it. An MR that isn't prepared yet is never recorded as `mention`.
- [ ] A finding with a `/close` line reaches the server escaped. A failed link still files the issue, once.
- [ ] A second refresh within 10 minutes reads no blockers. After a 429 in the middle of a board the other cards are unknown,
      not free, and the next refresh reads them.
- [ ] With the GitLab switch turned off before the run ends, the label's removal is owed, and is sent once it is on again.
- [ ] On a GitLab forge a comma in any `issues.*` label is a `validate` error, `residual_findings: issue` is valid and
      `claim_ref: refs` is an error. A claim push carries `ci.skip`.
- [ ] A run on a GitLab repository calls no `gh`, and with both switches off no GitLab module is loaded.
- [ ] The existing GitHub, GitHub Enterprise and Azure tests pass unchanged, but for one patch target in `test_ci.py`: the
      link is made through `issue_link_lane.link`, which `finish` calls too, so
      `test_a_link_that_failed_at_finish_is_tried_again_each_ci_round_until_it_holds` patches that name and counts only the
      `ci` step's tries. Every assertion stays.
- [ ] The `explain` golden files are byte-identical, `CHANGELOG.md` has the entry and the version is bumped.

## Checks by hand

None was run, and none blocks this slice (D12). When a scratch project exists:

1. Does `GET issues/:iid` return an incident and a task, and what does it answer for an epic's number?
2. What does it answer for a confidential issue the token may not read?
3. Is `prepared_at` empty right after an MR is created, and is `closes_issues` complete once it is set?
4. With "auto-close referenced issues" off, is the issue left out of `closes_issues`?
5. Does removing a label the issue doesn't have succeed?
6. Which role does a token need to create a label, and to add a link?
7. The GitLab spec's check 2: do custom claim refs work?

## For a person to do

**The security paths are still missing from the pack.** `overlays.security.when_paths` in `.agentflow/config.yaml` holds
none of the GitLab paths (GitLab spec, D25), and a run can't edit that file. The list is in
[`agentflow-issue-281.md`](agentflow-issue-281.md), "For a person to do", and its `gitlab_*.py` covers this slice's
`gitlab_issues.py` and `gitlab_repo.py`. This doesn't block L5, because `intake.py` triggers the overlay.

**Existing GitLab packs** set `residual_findings` to `human` or `carry` because they had to. They keep that value. A pack that
wants findings filed as issues removes the line or sets `issue`.

## Out of scope (deferred)

| What | Why |
|---|---|
| GitLab code with Azure Boards | refused in V1 (GitLab spec, D5) |
| Epics, iterations, weights, the work items API | issues cover V1 |
| Custom claim refs | hand check 2 was not run (D6) |
| The vuln lane | its API is Ultimate-only |
| Dashboard panels and badges | L6 |
| `init`, `detect.py`, playbook §21 | L7 |
| `--issue` with a URL | no host accepts one today |
| A setting for the 10 minutes | D3 |
| Closing the issue after a merge | GitLab spec, D15 |

## Decisions

**Answers to the idea questions** (2026-12-26). They are also D45–D48 of the GitLab spec.

| # | Decision |
|---|---|
| D1 | When merging won't close the issue, one line in the MR description says so and that someone has to close it by hand. Nothing extra is posted on the issue. |
| D2 | `--issue N` accepts any type GitLab's issues API returns for that number, unless it is confidential. A number it doesn't return gets a clear "not found" error. Cards are type `issue` only. |
| D3 | A card's blockers are read at most once every 10 minutes. An unknown card is tried again at the next refresh, and a start checks the current state. The interval is fixed. |
| D4 | Confidentiality is checked once more right before the run's branch is first pushed. A confidential issue, or a GitLab that can't be read, stops the run as `blocked` with nothing pushed. There is no later check. |

**Taken as settled** with those questions:

| # | Decision |
|---|---|
| D5 | The comma error covers every `issues.*` key that holds a label name. |
| D6 | Claims stay on branches, because hand check 2 was not run. |
| D7 | Confidential issues are left out of the board without a note. The playbook says so. |
| D8 | Messages about a GitLab issue say GitLab. Badges wait for L6. |
| D9 | `autonomy.residual_findings: issue` is valid on GitLab and the default again. A pack with `human` or `carry` keeps it. |
| D10 | Both claim rules shipped in L2. Only their tests are confirmed here. |
| D11 | No new config key. |
| D12 | L5 ships on the fake server's tests, with its checks by hand listed as not run. |
| D13 | Confidential issues have no override (GitLab spec, D4). |

**Derived** from the issue, the GitLab spec and the code:

| # | Decision | Why |
|---|---|---|
| D14 | The confidential check is inside the tracker's `issue` and `issue_status_facts`. | Every way to start goes through them, so no caller can forget it. |
| D15 | A missing `confidential` counts as confidential. | The safe side of D13. |
| D16 | The early draft MR is skipped, not a stop, when D4's check fails. | That method never stops a run, and `finish` stops it with nothing pushed. |
| D17 | D4's stop is `human_only`. | A resolver session must not decide to publish. |
| D18 | `mention` is recorded only when `prepared_at` is set. | `closes_issues` is filled in the background; an early read is empty for every issue. |
| D19 | The description is sent once more after a `mention`. | GitLab answers only after the MR exists. |
| D20 | `Closes #N` stays in the description next to D1's line. | The issue asks for that closing line. |
| D21 | `issue_cards_on` is a new function; `hub_on` keeps its meaning. | `hub_on` also guards Dependabot and the vuln lane. |
| D22 | A round of blocker reads stops at a 429, a network or token error, or after 30 seconds. | One slow GitLab must not hold up the board's refresh for other repositories. |
| D23 | A label sent to GitLab uses `gitlab_text.label`. | Escaping a leading `/` would name another label. |
| D24 | `sync_label` may not be `None` or `Any` on GitLab. | GitLab gives those words a special meaning. |
| D25 | The label's removal is owed when GitLab is off. | Otherwise the issue would read as taken for good. |
| D26 | URLs are built by the runner, and a reply's URL is only compared. | No URL from a reply is followed. |
| D27 | `origin`, connection and token code moves to `gitlab_repo.py`. | A second copy of the exact-host rules could drift. |
| D28 | A filed finding is linked in the MR text on GitLab too. | The pattern knows only GitHub hosts today. |
| D29 | `--issue` takes no URL. | It takes none on GitHub, and the issue asks only for URL forms and hosts to be checked. |
| D30 | `issues.*` is checked by `validate` on a GitLab forge, whatever the switches say. | The other GitLab checks work that way, and today these keys are skipped. |
| D31 | On GitLab a 409 for a new label is success. | The callers look for the words `gh` prints. |

**From the API review** (2026-12-26):

| # | Decision | Why |
|---|---|---|
| D32 | A blocker read that fails for one card only (`not_found`, `refused`) leaves that card unknown, and the round goes on. | One odd issue would otherwise keep every card after it unknown at each refresh. |
| D33 | At a start, an issue that was read while its links weren't refuses the start. | Intake doesn't read links, so the run would start with its blockers unknown. |
| D34 | `archive` records a `mention` but doesn't write the MR description again. | It has no `Executor`. The event is recorded, so the line is missing only when the first record of the link comes from `archive`. |
| D35 | `issue_state` answers for a confidential issue. | It returns `OPEN` or `CLOSED` only, and an `issue-N` module must still become done. |
| D36 | `comment` and `file_finding` are never sent again after an error whose outcome is unknown. | GitLab has no idempotency key here, so a repeat could post twice. |
| D37 | `read_blockers` stays out of the `Tracker` protocol. | The other hosts send blockers with their cards. |
| D38 | A 412 for a new label is a failure, though the client gives it the same kind as a 409. | Only a 409 says that the label exists. |
| D39 | Every fixed text is a constant in `integrations.py` (C9). | issue-280 C6 put them there, and callers must not match parts of a text. |

**From planning** (2026-12-26, answered by a person):

| # | Decision | Why |
|---|---|---|
| D40 | `read_blockers` keeps a card whose own read failed in its reply, with both lists None, and leaves out only the cards the round didn't reach. The signature stays. | The caller gets only the reply, and the two cases show different notes (C8). |

## Open Questions

None.

**Resolved (2026-12-26, API review)**

- **C1–C12 were checked against the code and issue-280's contracts, and made exact. No question was left for a person.** The
  draft had no interface for the blocker reads, the cached time, the per-host card patterns, the check before the first push or
  a finding's link, so C7–C12 were added. D32–D39 record what followed from the settled decisions. None of D1–D31 changed.

## Next step

The API review of C1–C12 was done on 2026-12-26. After a person's approval of this spec: `writing-plans` with
`security-and-hardening` (lane: feature).
