# Spec: GitLab L2: run on a GitLab repository up to a ready merge request — V1

Status: proposed

**Depends on:** issue-279

Module `issue-280`, from GitHub issue #280. It is slice **L2** of the approved
[`agentflow-gitlab.md`](agentflow-gitlab.md) ("the GitLab spec": §4, §6, §7, §8 and D8, D16, D17, D19, D21, D22). That
spec settles what is built. This one settles how L2 fits the code at `97aa470f`, where the line numbers come from.
D1–D4 are the answers to the four idea questions, D5–D11 were taken as settled with them, and D12–D27 are derived from
the issue, the GitLab spec and the code. D28 answers the question the API review left.

In short:

- A run on a GitLab repository pushes its branch, opens a draft merge request (MR), keeps the description up to date and
  marks the MR ready.
- It doesn't read GitLab's pipelines yet. The run records that, and the MR description tells the reviewer to check the
  pipeline.
- Every text agentflow sends to GitLab passes through one escaping function first, because GitLab executes a line such as
  `/merge` found in a description or a comment.
- CI (L3), merging (L4) and issues (L5) are refused with a fixed line. None of them reports a result it didn't read.

## Objective

**The problem.** L1 recognises a GitLab repository and checks its connection, then refuses every run on it.

**Who benefits:** a developer whose code is on `gitlab.com` or a self-managed GitLab, who can now hand a feature or a bug
to agentflow and get an MR to review. L3–L5 build on the forge, the write call and the git login added here.

**What "done" means:** with the switch, a connection and a token set up as in L1, `agentflow run feature …` ends with an
MR that is ready for review. On native Windows it does the same.

## Assumptions

1. L1 is merged, with the contracts C1–C10 of [`agentflow-issue-279.md`](agentflow-issue-279.md).
2. No run on a GitLab forge exists from an earlier version, so no old run log needs reading differently.
3. These GitLab facts were read in its public docs on 2026-12-24 and not tried on a server:
   - `Draft:`, `[Draft]` and `(Draft)` at the start of a title mark a draft;
   - the default merge commit message holds the MR title, and not its description;
   - `ci.skip` skips branch pipelines only, which is all a claim branch could start;
   - over HTTPS, git accepts any username with a token;
   - `has_conflicts` is `false` until GitLab has finished checking for conflicts.
4. These are not in the docs we could read. None has to be true for the code to be safe:

| Assumed | If it is wrong |
|---|---|
| Creating an MR for a branch that already has one answers 409 | the run stops as `blocked` with the client's fixed text, and opens no second MR |
| A title may hold 255 characters | GitLab refuses the request, and the run stops as `blocked` |
| A commit message runs no quick action | see "Checks by hand": the one action in question only creates a tag |

## What changes

| | Today (L1) | After L2 |
|---|---|---|
| `run`, `queue` and Start on a connected GitLab repository | refused: "GitLab runs are not available in this version yet." | the run starts |
| The parked and no-connection lines | end with that sentence | the sentence is gone; they still name the key in the user config until L6 |
| `doctor` | six GitLab rows, and an `integrations` warning | a seventh row, `gitlab git auth`; the warning is gone |
| `validate` on a GitLab forge | connection and vuln checks | five new errors (C8) |

Nothing changes for a repository on GitHub, GitHub Enterprise or Azure. Every `explain` golden file stays as it is.

**Every GitLab pack needs one extra line until L5:** `autonomy.residual_findings: human` or `carry`. The engine's default,
`issue`, files leftover findings as issues, which L5 builds (D2). A pack with a `backlog.yml` and claims on, which is the
default, also needs `backlog.claim_ref: branch` (D3).

## Contracts

### Contracts this module provides

**C1: `gitlab_text.py`** (pure):

```python
class Safe(str): ...                    # text that may be sent to GitLab; only this module creates one
TITLE_MAX = 255
DRAFT_PREFIX = "Draft: "

def safe(text: str) -> Safe: ...        # a description or a note
def title(text: str, *, draft: bool) -> Safe: ...
def strip_draft(text: str) -> str: ...  # without any leading draft prefix
```

None of the three raises for any `str`.

- `safe` puts a `\` before the `/` of every line that starts with optional whitespace, `/` and a letter, inside code
  blocks too. Design §2 has the exact rule. `safe(safe(x)) == safe(x)`.
- `title` returns one line of at most `TITLE_MAX` characters, prefix included. In this order it: turns every run of
  whitespace and line separators into one space, removes the other control characters, removes every leading draft prefix,
  applies the rule of `safe`, adds `DRAFT_PREFIX` when `draft` is true, and cuts the end.
- `strip_draft` removes `Draft:`, `[Draft]` and `(Draft)` from the start, in any letter case, with the whitespace around
  them, until none is left. It returns a plain `str`: a caller that sends the result passes it through `title`.
- Slicing, joining or formatting a `Safe` gives a plain `str`, which `send` refuses. The escape is always the last step.

**C2: `gitlab_http.send`**, the only function that writes:

```python
PLAIN_FIELDS = ("source_branch", "target_branch")

def send(conn: GitLabConnection, token: str, method: Literal["POST", "PUT"], path: Sequence[str],
         body: Mapping[str, object]) -> object: ...
```

- It sends JSON and returns the parsed reply, or None for an empty 2xx. Path rules, limits, redirects, redaction and
  errors (`GitLabError`, the same `KINDS` and `MESSAGES`) are those of `get`.
- **It fails closed on text.** A value is a `gitlab_text.Safe`, a `bool`, an `int`, or a plain `str` whose key is in
  `PLAIN_FIELDS`. Anything else (another string, None, a float, a nested mapping or list) is a `ValueError` that names the
  key and never the value, raised before any request. So is a method other than the two.
- It retries once after a 429 with `Retry-After`, as `get` does, and never after any other error.
- **A write is not safe to repeat by itself.** After `network` or `server` nobody knows whether GitLab did it. A repeated
  create answers `conflict`, which Design §1 handles; a repeated `PUT` writes the same values; a repeated note would be a
  second note, so no caller retries `comment`.

**C3: `gitlab_checks.py`** (pure): `merge_state(mr: Mapping[str, object]) -> tuple[str, str]`, the `mergeable` and
`merge_state` words of `forge.MergeState` for one MR reply (Design §3). It reads only `has_conflicts`,
`detailed_merge_status` and `head_pipeline.status`, and never raises: a missing field or one of the wrong type counts as an
unknown value. L3 adds the job rules here.

**C4: `forge_gitlab.GitLabForge`**, a `forge.Forge` for both switches. `forge.for_repo` returns it for a GitLab pair, and
imports it only when that pair's switch is on; with the switch off it raises `HostOff(<pair>)`. `name` is `gitlab` or
`gitlab_enterprise`.

```python
NOT_GITLAB_ORIGIN = "origin is not a GitLab remote of this repository's host, so agentflow will not call GitLab for it."
OTHER_PROJECT_URL = "That merge request URL is not one of this repository's, so agentflow will not use it."
NOT_ON_GITLAB = "That call is for Azure Repos only, so agentflow does not make it on GitLab."
MR_NOT_OPEN = "That merge request is not open, so agentflow will not mark it ready."

def forge_for(repo: Path, cfg: Config) -> GitLabForge: ...   # reads nothing: no file, no `origin`, no token
```

| Method | In L2 |
|---|---|
| `create_draft_pr`, `update_pr_body`, `comment`, `mark_ready`, `pr_head`, `pr_merge_state`, `pr_mergeable`, `pr_url_pattern`, `pr_ref` | work (Design §1) |
| `body_thread` | `""`: a description is never cut, so there is no second copy |
| `policies` | `None`, as on GitHub |
| `requeue`, `publish_wip`, and `mark_ready` with a `title` | `HostError(NOT_ON_GITLAB)`, as on GitHub |
| `checks`, `failed_log`, `rerun` | `HostError(GITLAB_NO_CI)` |
| `checks_at` | never raises, by its protocol: both sides `None`, which means "couldn't be read" |
| `job_of` | `None` |
| `merge`, `merged_branches`, `branch_merged` | `HostError(GITLAB_NO_MERGE)` |

`create_draft_pr` ignores `work_item`, and `pr_merge_state` ignores `policies`, as GitHub's do. Every failure is a
`HostError`. In this order, the first that applies, and all before a token is read: `NOT_GITLAB_ORIGIN`, the pair's
`NO_GITLAB_CONNECTION_LINE`, `OTHER_PROJECT_URL`. Then a `GitLabAuthError` or a `GitLabError`, unchanged. A user file that
can't be read gives its own text.

The requests, all under `/api/v4/`. `<project>` is `origin`'s whole path as one quoted segment:

| For | Request | Body or query | Read from the reply |
|---|---|---|---|
| open the draft | `POST projects/<project>/merge_requests` | `source_branch`, `target_branch`, `title`, `description`, `remove_source_branch: false` | `iid`, `draft` |
| find an earlier draft | `GET projects/<project>/merge_requests` (`pages`) | `state=opened`, `source_branch`, `target_branch` | `iid`, `draft`, `author.id`, `source_project_id`, `target_project_id` |
| whose token it is | `GET user` | | `id` |
| description | `PUT projects/<project>/merge_requests/<iid>` | `description` | nothing |
| mark ready | `GET`, then `PUT`, on the same path | `title` | `state`, `draft`, `title`; then `draft` |
| head and merge state | `GET projects/<project>/merge_requests/<iid>` | | `iid`, `sha`, `title`, `state`, `draft`, `source_branch`, and C3's fields |
| `comment` | `POST projects/<project>/merge_requests/<iid>/notes` | `body` | nothing |

- A reply is untrusted: a field in the last column that is missing or has the wrong type is `GitLabError("refused")`,
  except C3's fields, which become `UNKNOWN`, and `pr_head`, which answers `""` for a missing `sha`. `iid` and the ids are
  positive integers, never booleans, and a read's `iid` must be the one asked for.
- While looking for an earlier draft, any error or unusable reply leaves the original `conflict` standing.
- `pr_ref` gives `PrRef(<iid>, url)`, with `url` as `""` when it doesn't match `pr_url_pattern`. It is None for text that
  doesn't end in `/-/merge_requests/<iid>`.
- `pr_url_pattern` and `pr_ref` never raise and read no token.

**C5: `tracker_gitlab.UnbuiltGitLabTracker`**, returned by `tracker.for_repo` for a GitLab pair whose switch is on. It
makes no request and imports neither the client nor `gh`. Its `name` is the pair's, its `finding_format` is `markdown` and
its `ref_prefix` is `#`. L5 replaces it.

| Method | Result |
|---|---|
| `issue`, `issue_state`, `issue_status_facts` | `HostError(GITLAB_NO_ISSUES)` |
| `open_issues` | `([], False)`: no cards |
| `add_label`, `remove_label`, `create_label`, `comment` | nothing |
| `link_pr`, `closing_line` | `""` |
| `file_finding` | `HostError(GITLAB_NO_FINDINGS)`, which leads to the existing `finding_untracked` stop |

A caller that would write asks this first, and skips the call when it is true:

```python
# integrations_run.py
def tracker_unbuilt(run: Run, host: Tracker, what: str) -> bool: ...
```

- It is true for a tracker whose class sets `unbuilt = True`, as only `UnbuiltGitLabTracker` does. It reads that attribute
  with a default of False, so `integrations_run` imports no host module and the `Tracker` protocol doesn't change.
- When true it records `tracker_unsupported` once per run, whatever is skipped later: `tracker` is the tracker's `name`,
  and `what` the first skipped method (`add_label`, `remove_label`, `create_label`, `comment` or `link_pr`), as
  `agentflow-issue-156-proposal.md` C6 defines the event.
- Its callers are `issue_status.py` and the labels step of `finding_issue_lane.py`. `file_finding` is called and raises.

**C6: fixed texts**, constants in `integrations.py`, shown whole and never matched by a part of the text:

| Name | Text |
|---|---|
| `GITLAB_NO_CI` | Reading GitLab pipelines is not available in this version yet. |
| `GITLAB_NO_MERGE` | Reading merged GitLab merge requests, and merging one, is not available in this version yet. |
| `GITLAB_NO_SYNC` | Keeping GitLab merge requests mergeable is not available in this version yet. |
| `GITLAB_NO_ISSUES` | GitLab issues are not available in this version yet; start the run with --task or --module. |
| `GITLAB_NO_FINDINGS` | Filing findings as GitLab issues is not available in this version yet; use `human` or `carry`. |
| `GITLAB_HOST_MOVED` | {run} started on GitLab host {host}, and origin is not on that host now; a run never changes host. Put origin back, or cancel the run and start a new one. |
| `GITLAB_NO_CONFIG` | This run's config could not be loaded, so its GitLab connection is unknown; nothing was sent. |

`GITLAB_HOST_MOVED` is a template with the two fields shown. `GITLAB_NOT_AVAILABLE` is deleted. The four parked and
no-connection lines keep their other sentences word for word, and `doctor`'s `integrations` row is `ok` where it warned.

| Where a line appears | How |
|---|---|
| `run`, `run --dry-run` and `explain` with `--issue` | `GITLAB_NO_ISSUES` on stderr, exit 2 |
| `POST /api/backlog/start` with an issue | 409 `{"error": GITLAB_NO_ISSUES}`, the body every refused start has |
| `sync-prs` with `ci.keep_mergeable` set, `--dry-run` and `--json` too | `GITLAB_NO_SYNC` on stderr, exit 2, as for its other refusal |
| the two "is it merged?" conditions | the answer is unknown and its reason is `GITLAB_NO_MERGE` alone, with no `gh failed:` before it |

**C7: git and run state:**

```python
# git_auth.py
def gitlab_source(repo: Path) -> str | None: ...           # never raises, reads no token
# gitlab_auth.py, as in ghe_auth.py
SOURCE_NAMES = ("keychain", "file", "env")
def source_name(source: str) -> str: ...
# config_trust.py
def gitlab_host_moved(run: Run) -> str | None: ...
# integrations_run.py
def gitlab_off(cfg: Config, repo: Path, run: Run | None = None) -> bool: ...
def start_line(cfg: Config, repo: Path, params: Mapping[str, object] | None = None) -> str | None: ...
# state.py: `host_facts` replaces github_git_auth, ghe_host and ghe_git_auth
Run.create(cfg, repo, pipeline, params, *, engine_pipeline=False, run_id=None,
           host_facts: Mapping[str, str] | None = None) -> Run
# pr_ci_lines.py (pure), moved out of feature_lane.py
def ci_lines(events: Sequence[dict]) -> list[str]: ...
# doctor_gitlab.py
def gitlab_git_row(repo: Path, conn: GitLabConnection) -> Check: ...    # the row `gitlab git auth`
```

- **Git.** `env_for` keeps its signature and answers a GitLab HTTPS `origin` (Design §4). `gitlab_source` returns
  `credential_manager`, one of `SOURCE_NAMES`, or None when no header applies, as `ghe_source` does. `env:NAME` is
  reported as `env`.
- **`run_started`** may carry `gitlab_host` (the connection's lower-case hostname) and `gitlab_git_auth` (what
  `gitlab_source` returned). They are absent on every other host, and never hold a token. `state.py` keeps `gitlab_host` in
  the run's state, as it keeps `ghe_host`.
- **`host_facts`** may hold only `github_git_auth`, `ghe_host`, `ghe_git_auth`, `gitlab_host` and `gitlab_git_auth`. Another
  key is a `ValueError`, so nothing can overwrite an event field. The event's existing fields don't change.
- **`gitlab_host_moved`** is the twin of `ghe_host_moved`, checked in `pin_hosts`. It returns `GITLAB_HOST_MOVED`, the text
  of a user file that can't be read, or None. It counts the recorded hostname itself as a GitLab host, so removing the
  connection holds the run (Design §8) and is not reported as a moved `origin`.
- **`gitlab_off`** is the twin of `ghe_off`: true when the run's (else `cfg`'s) GitLab switch is off, when no connection
  serves `origin`, or when the user file can't be read. False for any other forge.
- **Owed writes and holds.** The `host` of `host_write_pending`, `host_write_done`, `host_write_failed` and `run_held` is
  the run's own kind, `gitlab` or `gitlab_enterprise`. A claim's release is owed as `claim_release`, as today.
- **`start_line`** returns the parked line, else `GITLAB_NO_ISSUES` for a GitLab pair whose `params` name an `issue`, else
  None. `params` has a default, so `doctor`'s call stays valid.
- **`ci_not_watched`** keeps its fields (`key`, `sha`, `reason`). Its `reason` is now the forge's name.
- **`ci_lines`** returns the `ci_round` lines of today, then the line of Design §5 for the last `ci_not_watched` event, and
  only when its `reason` is a GitLab kind. An old Azure Repos run's description doesn't change.

**C8: `validate` errors on a GitLab forge**, all in `config_validate_gitlab.py`:

| Key | Error when | Until |
|---|---|---|
| `autonomy.residual_findings` | it is `issue`, set or by default | L5 |
| `verify.evidence` | it is `ci` | L3 |
| `ci.auto_merge` | it lists a lane | L4 |
| `ci.keep_mergeable` | it lists a lane | L4 |
| `backlog.claim_ref` | claims are on for a `backlog.yml` pack and it isn't `branch` | custom refs pass their check by hand |

The errors don't depend on the switch, as the vuln errors there don't. No config key is added. The messages:

| Key | Message |
|---|---|
| `autonomy.residual_findings` | must be human or carry on a GitLab forge: filing findings as GitLab issues is not available in this version yet |
| `verify.evidence` | must be local on a GitLab forge: reading GitLab pipelines is not available in this version yet |
| `ci.auto_merge` | must be empty on a GitLab forge: merging a GitLab merge request is not available in this version yet |
| `ci.keep_mergeable` | must be empty on a GitLab forge: keeping GitLab merge requests mergeable is not available in this version yet |
| `backlog.claim_ref` | must be branch on a GitLab forge: GitLab does not document that it keeps refs/agentflow/claims over git |

### Contracts this module needs

`agentflow-issue-279.md` C1–C10 as they are, except that C4's sentence and C8's refusal go, as planned there. Also
`forge.Forge`, `forge.MergeState`, `forge.PrRef` and `forge.CommitChecks`, `tracker.Tracker`, `git_network.network_args`,
`integrations_run.owe`, `doctor.run_bounded` and the fields of the `ci_not_watched`, `tracker_unsupported`,
`host_write_*` and `run_held` events, none of them changed.

L3–L7 have no spec of their own yet. What they need from this one is in the GitLab spec, §4–§6 and §8. No other spec's
"Contracts this module needs" names `issue-280` (checked 2026-12-24).

## Design

### 1. The forge

`GitLabForge` follows `forge_azure.AzureForge`. It does nothing when constructed. On first use it resolves `origin` and
the connection once (`integrations_run.gitlab_connection_for`), and it reads the token into a local variable for each
call. A 401 drops the cached token, so the next call reads it again.

**URLs are never taken from a reply.** An MR's URL is built from `origin` and the `iid` the reply gives:
`https://<hostname>/<group…>/<project>/-/merge_requests/<iid>`. A URL handed to a method must match this repository's own
host and project (letter case ignored), before any token is read. `pr_url_pattern` is the same pattern. When `origin`
isn't a GitLab remote it is a pattern that matches nothing, because a view must not fail on it.

**Opening the draft.** `POST projects/<project>/merge_requests` with the two branches, `title(…, draft=True)`,
`safe(description)` and `remove_source_branch: false`. The description isn't cut. The reply must hold a positive integer
`iid` and `draft: true`, else `HostError`.

**Taking over an earlier draft.** The runner can die after GitLab created the MR and before the run recorded it. The next
try then gets a `conflict`. The forge lists the open MRs with the same two branches, and uses the one it finds only when:

- it is the only one, and it comes from the project itself, not a fork;
- it is a draft;
- its author is the token's own user (`GET /user`).

It then writes the current description to it. In any other case the original conflict stands and the run stops.

**Marking ready.** The forge reads the MR. Only an MR whose `state` is `opened` is marked ready. Any other state (closed,
merged or locked) is `HostError(MR_NOT_OPEN)` before anything is written, also when the MR is no longer a draft, and the
run stops as `blocked`, as on GitHub. For an open MR: if `draft` is already `false`, it writes nothing. Else it sends
`title(current title, draft=False)`, so an edit a person made to the title is kept. The reply must say `draft: false`,
else `HostError`.

### 2. Escaping

Rule for `safe`, in this order:

1. Remove control characters (Unicode category `Cc`) other than tab, line feed and carriage return.
2. Treat every separator that Python's `str.splitlines` knows as the start of a new line. CRLF, a lone CR and U+2028 all
   count.
3. On each line, skip whitespace (`str.isspace`) and invisible format characters (category `Cf`) such as U+200B and
   U+FEFF. If a `/` and an ASCII letter follow, put a `\` before the `/`.

Nothing else in the text changes, line endings included. Markdown shows `\/` as `/`. In a code block the `\` stays
visible, which D16 accepts.

A path such as `/usr/bin` at the start of a line is escaped as well. The rule doesn't keep a list of GitLab's commands,
because a new GitLab version may add one.

**What enforces it.** Three things, so that a later slice can't post raw text by mistake:

- `gitlab_http.send` refuses text that isn't `Safe` (C2);
- a test scans the engine's source: only `gitlab_text.py` creates a `Safe`, and only `forge_gitlab.py` calls `send`
  (L5 adds the tracker);
- the forge escapes at the last moment, so a retro's MR is covered without its caller knowing about GitLab.

### 3. Merge state

`has_conflicts` is read first, then `detailed_merge_status`:

| GitLab says | `mergeable` / `merge_state` |
|---|---|
| `has_conflicts: true`, or `conflict` | `CONFLICTING` / `DIRTY` |
| `mergeable` | `MERGEABLE` / `CLEAN` |
| `need_rebase` | `MERGEABLE` / `BEHIND` |
| `draft_status` | `MERGEABLE` / `DRAFT` |
| `ci_still_running` | `MERGEABLE` / `PENDING` |
| `ci_must_pass` | `MERGEABLE` / by the status in the reply's `head_pipeline`: `PENDING` for `created`, `waiting_for_resource`, `preparing`, `pending`, `running` or `scheduled`; `FAILING` for `failed`; `BLOCKED` for any other or none |
| `not_approved`, `discussions_not_resolved`, `requested_changes`, `merge_request_blocked`, `status_checks_must_pass`, `commits_status`, `jira_association_missing`, `merge_time`, `security_policy_pipeline_check`, `security_policy_violations`, `locked_paths`, `locked_lfs_files`, `title_regex` | `MERGEABLE` / `BLOCKED` |
| `checking`, `unchecked`, `preparing`, `approvals_syncing`, `not_open`, a missing field, any other value | `UNKNOWN` / `UNKNOWN` |

- The MR's own `state` maps to `OPEN` (`opened`, `locked`), `CLOSED` or `MERGED`. Another value is refused.
- The title in `MergeState` has no draft prefix, because the merge commit will use it.
- `head` must be a 40-character hex sha, else the reply is refused.
- `pr_mergeable` never raises; a failed read is `UNKNOWN`. `UNKNOWN` right after a push is normal and polled as today.

### 4. Git login

For an HTTPS `origin` that a connection with `git_auth: token` serves, `env_for` adds one header to that one `git`
process: `Authorization: Basic base64("oauth2:" + token)`, scoped to `https://<hostname>/`. An SSH `origin`,
`git_auth: credential_manager`, a switched-off host and a repository no connection serves all get nothing, and no token
is read for them.

- `git_auth.redact` recognises the `oauth2:` form and removes the token and its base64 forms, without loading the Azure
  client as an unknown form does today.
- When GitLab rejects the token, `git_auth.explain` adds one fixed line that names the `gitlab token` doctor row, and
  drops the cached token.
- Tests use a seam, `AGENTFLOW_GITLAB_GIT_BASE`, with the same limits as `AGENTFLOW_GHE_GIT_BASE`.

### 5. The `ci` step until L3

On a GitLab forge `run_ci` calls the existing `_ci_unwatched` instead of `watch_ci` (D1). It:

1. records `ci_not_watched` once for the pushed commit;
2. refreshes the description, which now holds the line below;
3. marks the MR ready and finishes the step.

> agentflow did not watch CI for `<12 characters of the sha>`: it can't read GitLab pipelines yet. Check the pipeline
> before you merge.

The step does this whether or not the project has pipelines, so **an MR can be marked ready while its pipeline is
failing**. It never merges, whatever `ci.auto_merge` says. If `verify.evidence` is `ci` because nobody ran `validate`, the
step stops with today's "no CI evidence" text and the MR stays a draft.

When marking ready fails for a run whose CI wasn't watched, the stop reads "<url> could not be marked ready: <error>",
without today's "CI passed, but".

### 6. Issues and findings until L5

- `run --issue N` is refused with `GITLAB_NO_ISSUES` before anything is created or read (exit code 2). The dashboard's
  Start, `queue` and `run --dry-run` use the same check.
- No issue cards sync, and the description has no closing line.
- `validate` refuses `residual_findings: issue` (D2). `run` doesn't run `validate`, so a run that still has the setting
  opens its draft MR, then stops as `finding_untracked` with the findings listed. No finding is lost. The labels step
  before it does nothing on this tracker.
- A GitLab run whose config can't be loaded sends nothing (`GITLAB_NO_CONFIG`). It never falls back to GitHub.

### 7. Claims

A claim is a branch on `origin`. A push to a GitLab `origin`, deletes included, adds `--push-option=ci.skip` (the long
form of `-o`), so a claim starts no pipeline. The runner's pushes of the run's own branch don't carry it. The rule looks
at `origin` itself, not at the pack, and no other host gets the option.

### 8. When something changes during a run

| What happens | Result |
|---|---|
| The switch goes off | the run is held (`run_held`, `host_disabled`) and goes on when it is on again |
| The connection is removed, or no longer covers the project | held in the same way, with `cause: no_connection` |
| A claim must be released while either holds | recorded as owed and done by a later sweep, tried only once a connection serves the repository |
| `origin` moves to another host | resume is refused with `GITLAB_HOST_MOVED` |
| `origin` moves to another project on the same host | the run's MR URL no longer matches, so every MR call is refused and the run stops |
| The user file can't be read | an owed write counts as "off"; a resume fails closed |
| A person closes or merges the MR | marking it ready raises `MR_NOT_OPEN` and the run stops as `blocked` (Design §1) |

`host_lane.py`, `integrations_run._settle`, `claim_sync.py` and `config_trust.py` each have a GitHub Enterprise case
today, and gain a GitLab one beside it.

### 9. Other commands on a GitLab repository

| Command or feature | In L2 |
|---|---|
| `sync-prs` | does nothing, as for any pack with an empty `ci.keep_mergeable`. If the key is set anyway, it refuses with `GITLAB_NO_SYNC` (exit 2) before any request |
| Worktree cleanup after a merge | **off until L4**: the worktree stays, and `git worktree remove` works by hand. The sweep would otherwise delete folders on facts this slice hasn't tested |
| Conditions and the queue asking "is this branch merged?" | "unknown", with `GITLAB_NO_MERGE` as the reason and no mention of `gh`. A dependency that `backlog.yml` marks `done` still counts |
| Retro | opens its draft MR through the same forge |
| Dashboard | a run's MR shows as a link; panels and badges are L6 |
| `run --dry-run` | says it would open a draft merge request, instead of `gh pr create` |

### 10. Doctor

`gitlab git auth` comes after `gitlab version` and follows `doctor_ghe.ghe_git_row`: `git ls-remote origin HEAD` with
prompts off and the header the runner would use. It fails when git can't read `origin`. An SSH remote and
`credential_manager` are tested with the user's own git setup. Output is redacted before it is shown. The fix names the
connection's entry in the user config and, for a certificate error, git's own trust setting for the platform (D21 of the
GitLab spec). It only reads.

### 11. Tests

- **New:** `test_gitlab_text.py`, `test_gitlab_checks.py`, `test_forge_gitlab.py`, `test_tracker_gitlab.py`,
  `test_git_auth_gitlab.py` and `test_gitlab_run.py` (full runs with the fake agent).
- **`fake_gitlab.py`** gains the body of each request and a small MR store that answers create, read, update, list and
  notes. It still records only *whether* a token came.
- **Extended:** `test_host_seams.py` (importers: `doctor_gitlab.py`, `forge_gitlab.py` and `git_auth.py`, exactly),
  `test_validate_gitlab.py`, `test_doctor_gitlab.py`, `test_integrations_run_gitlab.py`, and the claim, issue-status,
  config-trust and host-hold tests.
- **`test_windows_e2e.py`:** one feature run against `fake_gitlab.py` with `token: file`, up to a ready MR. CI's `windows`
  job already runs this file, so the workflow needs no change.
- In the full runs, `origin` reads as a GitLab URL while git talks to a local bare repository that accepts push options.
  The plan picks the mechanism; the engine gets no switch for it beyond the seam in §4.
- A sentinel token is searched for in every file under the run and the repository, every argv, every event, and the
  environment of the fake agent and a gate.

### 12. Docs and version

- `docs/feature-map.md`: the `gitlab` entry says what a run does now. Its id stays.
- The playbook: §14's GitLab lines, §12 (parked lines) and a note on the extra pack line.
- `ARCHITECTURES.md` §5, and `CLAUDE.md`'s seam rule, which says GitLab has no forge.
- `CHANGELOG.md`: runs on GitLab, the pack line, and that CI isn't watched yet.
- The version goes up to the next minor in both places.

## Size limits

Files over 1,000 lines may not grow. The plan pays for each added line in the same change.

| File | Lines | How |
|---|---|---|
| `feature_lane.py` | 1971 | `_ci_lines` moves to a new module, `pr_ci_lines.py`, which adds the line of §5 |
| `state.py` | 1571 | `Run.create` takes one mapping of host facts instead of three separate arguments |
| `pipeline.py` | 1347 | the host facts at the start come from one helper outside it; `start_refusal` passes `params` on |
| `views.py`, `doctor.py`, `backlog.py`, `config.py`, `retro.py`, `module_queue.py`, `gitops.py` | | nothing should be needed |
| `ci_lane.py` | 991 | `_ci_unwatched` moves to its own mixin, `ci_unwatched_lane.py`, to stay clear of 1,000 |

## Security

This is the first slice that writes to GitLab. The plan and the review use `security-and-hardening` and the
`security-auditor` agent **whether or not the overlay's paths are in the pack yet** (D4).

| Threat | Mitigation |
|---|---|
| Model or repository text runs a quick action, such as `/merge` | `gitlab_text.safe` on every line, a client that refuses other text, a source scan |
| A title reaches a merge commit message with a second line or a command in it | one line, control characters removed, the same escape |
| A token is sent for a repository its connection doesn't cover | the connection is matched by whole path segments, and the MR URL is checked before the token is read |
| A token reaches another host through git | the header is scoped to the exact `https://<hostname>/` and lives in one process's environment |
| A token leaks through git's error text | redacted in all its forms before it reaches a stop, an event or a log |
| A hostile reply names another MR or URL | only the integer `iid` is used, and URLs are built from `origin` |
| Another person's MR is taken over | only the token user's own single draft, from the same project |
| A GitLab run falls through to `gh` | its own tracker, no fallback without a config, `gh` absent in the tests |
| A reviewer takes "ready" to mean "CI passed" | the line in the description, and the recorded event |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_text.py agentflow/tests/test_gitlab_checks.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_tracker_gitlab.py agentflow/tests/test_git_auth_gitlab.py agentflow/tests/test_gitlab_run.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_http.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_host_seams.py agentflow/tests/test_windows_e2e.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .          # must print "All checks passed!"
bin/agentflow validate           # must print "0 warnings"
```

The full suite runs in CI only.

## Project structure

- **New, code** (in `agentflow/`): `gitlab_text.py`, `gitlab_checks.py`, `forge_gitlab.py`, `tracker_gitlab.py`,
  `ci_unwatched_lane.py`, `pr_ci_lines.py`.
- **New, tests** (in `agentflow/tests/`): the six files in Design §11.
- **Edited, code:** `forge.py`, `tracker.py`, `gitlab_http.py`, `git_auth.py`, `integrations.py`, `integrations_run.py`,
  `config_trust.py`, `host_lane.py`, `claims.py`, `claim_sync.py`, `issue_status.py`, `finding_issue_lane.py`,
  `worktree_cleanup_run.py`, `pr_sync_run.py`, `conditions.py`, `config_validate_gitlab.py`, `doctor_gitlab.py`,
  `doctor_integrations.py`, `ci_lane.py`, `feature_lane.py`, `pipeline.py`, `state.py`, and `pack.py` (the version
  only).
- **Edited, other:** `pyproject.toml`, the tests in §11 and the docs in §12.

## Code style

As in the engine: pure rules take and return values, an actor module does the reading, and each message is one constant.

```python
def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None:
    iid = self._iid(url)  # refuses another repository's URL before any token is read
    self._send("PUT", ["merge_requests", iid], {"description": gitlab_text.safe(_read_body(body_file))})
```

## Boundaries

- **Always:** build a description, a note or a title with `gitlab_text`; decide "off" before importing a GitLab module;
  keep GitHub, GitHub Enterprise and Azure behaviour as it is.
- **Ask first:** a new dependency, GraphQL or `glab`; writing to an MR or issue that isn't the run's own; a change to the
  engine floor.
- **Never:** return a made-up result for something L3–L5 build; set auto-merge or call GitLab's rebase; follow a redirect
  with the token; turn certificate checks off; let an agent or a gate see a token; edit `.agentflow/**`, the `explain`
  goldens or the invariants baseline.

## Success criteria

- [ ] On the fake server, a feature run in a nested subgroup with no CI ends with a ready MR, for `gitlab.com` and for an
      Enterprise host.
- [ ] CI's `windows` job passes a feature run with `token: file` up to a ready MR.
- [ ] A `/merge` line in a description or a note reaches the server escaped: plain, indented, after CRLF, a lone CR or
      U+2028, after an invisible character, and inside a code block.
- [ ] A title reaches the server on one line, escaped, with exactly one `Draft: ` prefix while it is a draft.
- [ ] `gitlab_http.send` refuses raw text before any request, and a test fails when another module creates a `Safe` or
      calls `send`.
- [ ] Every `detailed_merge_status` value in Design §3, and an unknown one, maps as written. `has_conflicts` wins over
      each of them.
- [ ] After a create that GitLab accepted and the run didn't record, the next try uses the same MR. An MR by another
      author, from a fork, or no longer a draft is left alone.
- [ ] A reply to "mark ready" that still says `draft: true` stops the run.
- [ ] "Mark ready" on a closed, merged or locked MR, draft or not, writes no title and stops the run as `blocked`.
- [ ] The run records `ci_not_watched` once per pushed commit, and the ready MR's description says that CI wasn't watched.
- [ ] Each method in C4 that a later slice owns raises its fixed line, or answers "couldn't be read" where it may not
      raise.
- [ ] A GitLab run, from start to ready MR, calls no `gh`. `run --issue N` is refused before any request and creates
      nothing.
- [ ] Each of the five settings in C8 is a `validate` error on a GitLab forge and accepted on GitHub.
- [ ] With `residual_findings: issue` and an open finding, the run stops as `finding_untracked` after opening the draft MR.
- [ ] A claim push to GitLab, and its delete, carries `ci.skip`; a push to any other host doesn't.
- [ ] Each row of Design §8 has a test.
- [ ] A token for `fabrikam` is never sent for a repository in `fabrikam-labs`, over the API or over git.
- [ ] A sentinel token appears in no file but its own, and in no argv, event, or agent or gate environment. Git's error
      text is redacted.
- [ ] `gitlab git auth` passes, and fails on a rejected token, an untrusted certificate and an unreachable host.
- [ ] With both GitLab switches off, none of the new GitLab modules is loaded.
- [ ] `agentflow/tests/fixtures/explain/*.txt` is byte-identical, `CHANGELOG.md` has its entry, the version is bumped, no
      file over 1,000 lines has grown, and `uvx ruff@0.17.4 check .` prints `All checks passed!`.

## For a person to do

**Before the plan starts: the security paths are still missing.** The answer to the fourth idea question was to add them
first, but on 2026-12-24 the main checkout's `.agentflow/config.yaml` still held only its 14 older paths. A run can't edit
that file. Please add these to `overlays.security.when_paths`:

```yaml
- agentflow/forge_gitlab.py
- agentflow/tracker_gitlab.py
- agentflow/gitlab_*.py
- agentflow/integrations_gitlab.py
- agentflow/git_auth.py
- agentflow/run_env.py
- agentflow/ado_http.py
- agentflow/ado_auth.py
- agentflow/ghe_auth.py
- agentflow/host_http.py
- agentflow/token_store.py
```

Without them the pack doesn't treat this change as security work by itself; only this spec asks for it.

**Checks by hand, before L3** (D11). They need the scratch project of the GitLab spec's D19 and don't block L2. Besides
the four checks listed there:

1. Does creating an MR for a branch that already has one answer 409?
2. Does a `/tag` line in a pushed commit message create a tag? If it does, commit messages need the escape too.
3. Do an escaped `/merge` line in a description, and one in a note, really do nothing?

## Out of scope (deferred)

| What | Where |
|---|---|
| Pipelines, jobs, logs, retry, `ci_manual_job`, the `ci_paths` floor, `verify.evidence: ci` | L3 |
| Merging, `ci.auto_merge`, `sync-prs`, worktree cleanup, merged branches, the merge-settings row | L4 |
| Issues, `--issue N`, cards, labels, closing lines, filed findings, custom claim refs | L5 |
| Dashboard panels, routes and badges; lines that point at Your settings | L6 |
| `init`, `detect.py`, playbook §21 | L7 |

## Decisions

**Answers to the idea questions** (developer, 2026-12-24)

| # | Decision |
|---|---|
| D1 | Until L3 the `ci` step doesn't watch CI on GitLab. It marks the MR ready, records `ci_not_watched`, and the description tells the reviewer to check the pipeline. An MR can be ready while its pipeline fails. |
| D2 | Until L5 `autonomy.residual_findings: issue` is a `validate` error on a GitLab forge. A run that still has it stops as `finding_untracked` after the draft MR is open. |
| D3 | Both claim rules move from L5 to L2: `backlog.claim_ref: branch` is required, and claim pushes carry `ci.skip`. |
| D4 | A person adds the security paths before L2 is built. They weren't there when this was drafted, so the plan asks for the security skill and review in any case. |

**Taken as settled with them**

| # | Decision |
|---|---|
| D5 | Until L5 GitLab has its own placeholder tracker that calls nothing, and never `gh`. A skipped write is recorded once per run. |
| D6 | `--issue N` is refused before any host call. No cards, no closing line. |
| D7 | What L3 and L4 build is a `validate` error where a setting asks for it, and a fixed error where the engine does. |
| D8 | L2 adds the live-run cases L1 left out: a switch or connection that goes away, owed writes, a moved `origin`, a run with no config. |
| D9 | The "not available" sentence and refusal go. The parked lines name the user config until L6. |
| D10 | The escape covers every line, code blocks included, and the title. |
| D11 | The checks by hand come before L3 and don't block L2. |

**Derived**

| # | Decision | Why |
|---|---|---|
| D12 | Safe text is a type, and the client refuses anything else. | A source scan alone misses text that is built in steps. |
| D13 | `send` lists the plain string fields it accepts, not the text fields it checks. | A field a later slice adds is refused until someone thinks about it. |
| D14 | Any separator Python knows starts a new line, and invisible characters are skipped. | We don't know exactly how GitLab splits lines; escaping too much is harmless. |
| D15 | A title gets the same escape instead of an error. | A run shouldn't stop at its last step because of a module's name. |
| D16 | An earlier draft is taken over under the same three conditions as on Azure Repos. | A crash must not leave a second MR or a stuck run. |
| D17 | Marking ready starts from the MR's current title. | A person may have edited it. |
| D18 | `not_open` is `UNKNOWN`. | The MR's `state` already says whether it is closed or merged. |
| D19 | The placeholder is `tracker_gitlab.py`, not Azure's `UnbuiltTracker`. | That class is named for Azure Boards and `AzureTracker` inherits it. L5 fills the same file. |
| D20 | A run records its GitLab hostname, not its project. | A renamed project is legitimate, and the MR URL check already catches another project. |
| D21 | Worktree cleanup is off on GitLab until L4. | It deletes files, and the issue leaves it to L4. |
| D22 | `checks_at` answers "couldn't be read" instead of raising. | Its protocol says it never raises. |
| D23 | The long push option, `--push-option`. | Git before 2.18 has only that form. |
| D24 | The claim push looks at `origin`, not at `forge.host`. | The pipeline would start on the real host, whatever the pack says. |
| D25 | `ci_not_watched` is reused, with the forge's name as its reason. | The event exists, and its readers don't depend on the reason. |
| D26 | The "CI wasn't watched" line is the last such event only. | A description that lists older commits would confuse a reviewer. |
| D27 | No change to the CI workflow. | The `windows` job already runs `test_windows_e2e.py`. |

**From the API review** (2026-12-24)

| # | Decision | Why |
|---|---|---|
| D28 | Only an `opened` MR is marked ready. Any other state raises `MR_NOT_OPEN` before a write, draft or not. | GitLab accepts a title edit on a closed MR, so a run could end as ready for review on an MR nobody can review. GitHub refuses the same call. |

## Open Questions

None. The missing security paths are a task for a person, not an open decision (D4).

**Resolved (2026-12-24, API review, each as recommended)**

- **Q1 — Marking ready an MR a person closed or merged.** Only an `opened` MR is marked ready; any other state stops the
  run as `blocked` before a write, as on GitHub (D28; Design §1 and §8, C4, success criteria).

## Next step

The API review of C1–C8 was done on 2026-12-24, and its one question is resolved. After a person's approval of this
spec: `writing-plans` with `security-and-hardening` (lane: feature).
