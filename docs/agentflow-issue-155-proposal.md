# Spec: host seams — GitHub's PR, CI and issue calls behind a forge and a tracker (Azure DevOps A1) — V1

Status: proposed

**Depends on:** none

Module `issue-155`, from GitHub issue #155 ("Host seams: move GitHub PR, CI and issue calls behind forge and tracker
modules (Azure DevOps A1)"). It is slice **A1** of `docs/specs/agentflow-azure-devops-proposal.md` (approved
2026-12-09): §1 "The two seams: forge and tracker", §0 "What "off" guarantees (D24)" for the lazy imports, and the
Rollout row "A1 the seams, GitHub only". That proposal is the design; this spec settles what A1 builds of it and where
A1's code differs from §1's sketch so that behaviour does not change.

The run's define step settled nine questions (the run's `questions.md`, each answered as recommended). They are recorded
under "Decisions" (D1 to D9); the decisions this spec adds to keep behaviour unchanged are D10 to D16. In short:

- Every `gh` call the engine makes moves into `forge_github.py` (PRs, CI, merged branches) or `tracker_github.py`
  (issues, labels, issue comments, the PR-to-issue link), with its argv, its parsing and its error text unchanged.
  The only modules still running `gh` themselves are `vuln.py` and `doctor.py`.
- Callers get a host object from `forge.for_repo(...)` or `tracker.for_repo(...)` and call the protocol's methods. In
  A1 both always return GitHub, read nothing (no `origin`, no config) and import the host module only inside the call.
- `forge.py` and `tracker.py` are pure. `forge.py` also parses a remote URL into a `Remote` (GitHub and Azure forms,
  string parsing only), which nothing calls in A1 except its table tests; A2's `forge.host: auto` is its first user.
- No config key, no event, no prompt text, no PR text and no dashboard change. The explain golden files stay
  byte-identical, and existing tests change only the modules they import from or patch, plus `test_autonomy.py`'s
  merge allow-list (D17).

## Objective

Today `gh` argv is built in `gitops`, `conditions`, `backlog`, `intake`, `issue_status`, `module_queue`,
`finding_issue_lane`, `finding_issues` and `auto_merge` (plus the exempt `vuln` and `doctor`), `gitops`' PR and CI
functions are called from seven more modules, and `views`, `graph_runs` and `feature_lane` hard-code GitHub URL or
keyword shapes. A second host has nowhere to plug in: every one of
those places would need an `if azure:` branch.

A1 gives the engine two seams and moves every GitHub call behind them:

- a **forge** (branches, pull requests, CI checks, merges), and
- a **tracker** (issues or work items: reading, labelling, commenting, linking a PR, filing a finding).

After A1, adding Azure Repos (A3–A5) means writing `forge_azure.py` and one line in `forge.for_repo`, and adding Azure
Boards (A6–A7) means `tracker_azure.py` and one line in `tracker.for_repo`. No caller changes again.

**User:** the agentflow maintainer building the Azure slices; nobody running agentflow sees any difference.

**Success** is a refactor with no observable change: every `gh` argv, every event, every stop reason, every message,
every PR body and every dashboard answer is the same as before, the full suite passes with test edits limited to
imports and patch targets, and a test fails if `gh` argv appears outside the four allowed modules again.

## Assumptions

1. The `gh` call sites are the ones listed under "Design §3" (found by grepping `gh_json`, `_gh`, `_gh_out` and argv
   lists that start with a `gh` subcommand, at `ca5759b`). A call site the plan finds beyond them follows the same rule
   (it moves; its argv stays).
2. `tests/bin/gh` (the fake `gh`) is unchanged and keeps recording every argv, so argv parity is observable.
3. `vuln.py` and `doctor.py` stay GitHub-only and keep running `gh` themselves until A2 (issue #155, "Rules").
4. Python `typing.Protocol` and `dataclasses` are stdlib, so the engine's dependency rule holds.
5. The current engine version is `3.59`; this PR bumps it to `3.60` (or past whatever `main` holds when it ships).

## Design

### 1. `forge.py` (pure)

Reads no file, clock, environment or network, runs no process, and imports no host module at top level.

- **`HostError(Exception)`**: what a forge or tracker raises when the host call fails. Callers catch `HostError`
  wherever they catch `GhError` today. `forge_github.GhError` subclasses it, so every raised object and every message is
  unchanged.
- **`MergeState`**: moved from `gitops.py` unchanged (fields, defaults, order, docstring meaning). Its values stay
  GitHub's words; proposal §1's "mapping tables from Azure values" are A3's.
- **`Check(name: str, bucket: str, link: str = "", detail: str = "")`**, frozen: one CI check of a PR. `bucket` is gh's
  bucket word (`pass`, `fail`, `pending`, `skipping`, `cancel`); `detail` is set only on a check the runner judged
  itself (today's `"detail"` key, ci_lane's evidence and gate rows).
- **`CommitChecks(check_runs: list[dict] | None, statuses: list[dict] | None)`**, a NamedTuple: the checks of one
  commit, as the row shapes `ci_evidence.judge` documents today (D12).
- **`PrRef(number: str, url: str)`**, frozen: a PR named by an event's URL; `url` is `""` when the URL is not one the
  index may keep (D13).
- **`Remote`** and **`host_of(url) -> str | None`** (section 4).
- **`Forge`**, a `typing.Protocol` (Contracts, C1).
- **`for_repo(repo: Path | str, cfg: Config | None = None) -> Forge`**: in A1 it ignores both arguments, imports
  `agentflow.forge_github` inside the function and returns its one shared `GitHubForge` instance. It runs no process
  and reads no file (D6).

### 2. `tracker.py` (pure)

Same purity rules as `forge.py`. It imports `HostError` from `forge.py`.

- **`WorkItem`**, frozen: `id`, `title`, `kind`, `state` (the state category), `tags`, `parent`, `predecessors`, `url`,
  `text`, as proposal §1 lists. A1 declares it and tests its construction; no A1 caller uses it, because the issue code
  moves with its parsing unchanged (D4). A6/A7 move callers onto it.
- **`Tracker`**, a `typing.Protocol` (Contracts, C2).
- **`for_repo(repo: Path | str, cfg: Config | None = None) -> Tracker`**: as `forge.for_repo`, returning
  `tracker_github`'s one shared `GitHubTracker`.

### 3. The host modules and their callers

**`forge_github.py`** (actor). Holds, moved from `gitops.py` with bodies unchanged: `GhError` (now a `HostError`),
`gh_json`, `_gh`, `pr_checks`, `_FULL_SHA`, `_commit_rows`, `check_runs_at`, `statuses_at`, `job_log`, `rerun_failed`,
`update_pr_body`, `pr_head`, `_PR_STATES`, `_HEAD_SHA`, `pr_merge_state`, `pr_mergeable`, `_MERGE_FORBIDDEN`,
`pr_merge`, `pr_comment`, `mark_pr_ready` and `create_draft_pr`. It also gains, moved unchanged:

- `merge_args` from `auto_merge.py` (it imports `MERGE_METHODS` from `auto_merge`, which keeps its pure rules,
  `MERGE_METHODS` and `method(cfg)`);
- `JOB_LINK` from `ci_lane.py` (the Actions job link pattern);
- `views.PR_URL` as `PR_URL`, and `graph_runs._PULL` and `_PR_URL` as `PR_NUMBER` and `PR_URL_ANY_HOST`;
- the two `gh pr list` calls of `conditions.py` (`_merged_heads` at `:286`, `_branch_merged` at `:352`) as
  `merged_heads(wt, limit)` and `branch_merged(wt, branch)`.

`GitHubForge` implements `Forge` as thin methods over these functions. Each method looks the function up in the
module when it runs (a plain call of the module-level name), so a test that patches `forge_github.<name>` reaches it
(D15). `forge_github` imports nothing from `gitops` (so `gitops`' re-exports make no import cycle).

**`tracker_github.py`** (actor). Holds, argv, parsing and error text unchanged:

- from `intake.py:95`: `issue view N --json ISSUE_FIELDS` and its "printed no issue" check;
- from `module_queue.py:163`: `issue view N --json state`;
- from `backlog.py`: `sync_issues`' two `issue list` calls with the older-gh retry, `_taken_now`'s two `issue view`
  calls with the same retry, and `_old_gh` (D2);
- from `issue_status.py`: `_gh_out`, `issue edit` (add and remove a label), `label create`, `issue comment`, and
  `_json`, `_node_id`, `_closes` and `_api_link` (the PR-to-issue link with its GraphQL mutation, `LINK_MUTATION`,
  `NODE_ID`, `NOT_LISTED`);
- from `finding_issue_lane.py` and `finding_issues.py`: `label create <label>` and `create_argv` with its call (D5);
- the closing line (`Closes #N`, `Refs #N`) from `feature_lane.issue_line` (D9).

It imports `GhError`, `gh_json` and `_gh` from `forge_github` (one host, one runner of `gh`). `GitHubTracker`
implements `Tracker` the same way `GitHubForge` does.

**The callers.** Each keeps its rules, events and messages, gets its host from `for_repo` and calls a protocol method
where it ran `gh` (D3, D4). Exception handlers catch `HostError` instead of `GhError`.

| Caller | What it calls now |
|---|---|
| `ci_lane.py` (`watch_ci`, the evidence check, the failure report, rerun, ready, merge, the merge comment, `_sync_for`) | `checks`, `checks_at`, `job_of`, `failed_log`, `rerun`, `pr_head`, `update_pr_body`, `mark_ready`, `pr_merge_state`, `merge`, `comment`; it reads `Check` attributes instead of dict keys |
| `feature_lane.py` | `create_draft_pr`, `update_pr_body`; the PR body's issue line from the tracker's `closing_line` |
| `retro.py` | `create_draft_pr` |
| `pr_sync_run.py`, `worktree_cleanup_run.py` | `pr_merge_state` |
| `sync_lane.py` | `pr_mergeable` |
| `finding_issue_lane.py` | `update_pr_body` (forge); `create_label`, `create_issue` (tracker) |
| `conditions.py` | `merged_branches`, `branch_merged` |
| `views.py` | `pr_url_pattern` for `_pr_link` |
| `graph_runs.py` | `pr_ref` for the `pr` nodes |
| `intake.py` | `issue` |
| `issue_status.py` | `add_label`, `remove_label`, `create_label`, `comment`, `link_pr` |
| `backlog.py` | `open_issues`, `issue_status_facts` (tracker); `sync_alerts` calls `vuln.py` (D1) |
| `module_queue.py` | `issue_state` |
| `flow.py` | catches `HostError` in its error tuple |

**`gitops.py`** keeps thin re-exports of every moved public name, plus `MergeState`, `GhError`, `gh_json` and `_gh`
(D8). Nothing in the engine or the tests uses them; they exist only for code outside this repository, and A2 removes
them.

**`vuln.py`** gains the two `gh` calls of `backlog.sync_alerts` (the alerts list and the open Dependabot PRs), argv
unchanged, as functions `sync_alerts` calls (D1). `vuln.py` and `doctor.py` import `GhError` and `gh_json` from
`forge_github` (inside functions, as `vuln.py` does from `gitops` today), so A2 can drop the re-exports without
touching them.

### 4. Parsing a remote URL (`forge.Remote`, `forge.host_of`)

`Remote` is frozen: `host` (`"github"` or `"azure_repos"`), `org`, `project`, `repo` (Azure), `owner`, `name`
(GitHub); the fields a host doesn't use are `""`. `Remote.parse(url) -> Remote | None` and `host_of(url) -> str | None`
(`Remote.parse(url).host` or None). Parsing is string handling only (`urllib.parse.urlsplit` and fixed rules), never a
lookup, a resolver or a network call. Nothing in A1 calls it outside its tests (D6).

Recognised forms (host names compared case-insensitively; a trailing `.git` dropped from a GitHub `name`; a trailing
`/` allowed):

| Form | Host |
|---|---|
| `https://github.com/<owner>/<name>[.git]`, also with userinfo (`https://<user>[:<secret>]@github.com/...`) | github |
| `git@github.com:<owner>/<name>[.git]` (scp form) | github |
| `ssh://git@github.com[:<port>]/<owner>/<name>[.git]` | github |
| `https://dev.azure.com/<org>/<project>/_git/<repo>`, also with userinfo (`https://<org>@dev.azure.com/...`) | azure_repos |
| `https://<org>.visualstudio.com/[DefaultCollection/]<project>/_git/<repo>` | azure_repos |
| `git@ssh.dev.azure.com:v3/<org>/<project>/<repo>` and `ssh://git@ssh.dev.azure.com/v3/<org>/<project>/<repo>` | azure_repos |
| `<org>@vs-ssh.visualstudio.com:v3/<org>/<project>/<repo>` and its `ssh://` form | azure_repos |

Everything else is `None`, including (D7):

- any other host, and look-alikes: `github.com.evil.example`, `evilgithub.com`, `github.com.` (trailing dot),
  `a.b.visualstudio.com`, `dev.azure.com.evil.example`;
- userinfo tricks: the host is judged after the userinfo, never from it, so `https://github.com@evil.example/o/r` and
  `https://evil.example\@github.com/o/r` are `None`; userinfo is never kept in a `Remote`;
- a path segment that is empty, `.` or `..`, holds a `\`, an encoded slash or backslash (`%2F`, `%5C`, any case), or a
  control character, or that decodes to any of those; other percent escapes are decoded once (`My%20Project` gives the
  project `My Project`);
- a GitHub path with fewer or more than two segments, an Azure path without `_git` (HTTPS) or `v3` (SSH) in its place,
  or with extra segments;
- `file://`, local paths, `http://` with no host, and the empty string.

The parser never normalises a hostile form into a valid one: it answers `None`. The "anything else is GitHub" rule of
proposal §1 (GitHub Enterprise hosts) belongs to A2's `for_repo`, not to the parser.

### 5. Docs, changelog and version

- `CHANGELOG.md`, under `## [Unreleased]` → `Changed`: one line saying the engine's GitHub calls now go through the
  forge and tracker modules, nothing behaves differently, and `gitops`' re-exports of the moved names go in A2.
- `ARCHITECTURES.md` §5 (module map and §5.1 reference): the four new modules and the moved names.
- `CLAUDE.md` "Engine architecture": one paragraph on the seams (`forge`/`tracker`, `for_repo`, the two GitHub
  modules, the `vuln`/`doctor` exception), and the `gitops`/`auto_merge`/`issue_status` lines updated where they name
  a moved function.
- Version `3.59` → `3.60` in `pyproject.toml` and `pack.ENGINE_VERSION`, with the `CHANGELOG.md` section rename, as
  CLAUDE.md "Changelog" requires.
- No playbook §14 line: no config key is added.

## Contracts

This module adds no route, event, stop reason, config key, prompt text or PR text. Its contracts are the module
interfaces below; A2–A8 build on them.

### Contracts this module provides

**C1. `forge.Forge`** (`wt` is the working directory `gh` runs in today: a worktree or the repository):

```python
class Forge(Protocol):
    name: str                                                     # "github"
    def create_draft_pr(self, wt: Path, base: str, branch: str, title: str, body_file: Path) -> str: ...  # the URL
    def update_pr_body(self, wt: Path, url: str, body_file: Path) -> None: ...
    def pr_head(self, wt: Path, url: str) -> str: ...
    def pr_merge_state(self, wt: Path, url: str) -> MergeState: ...
    def pr_mergeable(self, wt: Path, url: str) -> str: ...       # MERGEABLE | CONFLICTING | UNKNOWN, never raises
    def merge(self, wt: Path, url: str, sha: str, method: str, title: str, number: int, trailer: str) -> None: ...
    def comment(self, wt: Path, url: str, body: str) -> None: ...
    def mark_ready(self, wt: Path, url: str) -> None: ...
    def checks(self, wt: Path, url: str) -> list[Check] | None: ...   # None: none reported yet
    def checks_at(self, wt: Path, sha: str) -> CommitChecks: ...
    def job_of(self, check: Check) -> str | None: ...                # the log handle; None: no log to fetch
    def failed_log(self, wt: Path, check: Check) -> str: ...
    def rerun(self, wt: Path, checks: Sequence[Check]) -> None: ...  # each distinct run once, in sorted order
    def merged_branches(self, wt: Path, limit: int) -> set[str]: ...  # the head branch names
    def branch_merged(self, wt: Path, branch: str) -> bool: ...
    def pr_url_pattern(self) -> re.Pattern[str]: ...                 # a PR URL safe to render as a link
    def pr_ref(self, url: str) -> PrRef | None: ...                  # None: the URL names no PR
```

For `GitHubForge`, each method runs exactly the argv the moved function ran, in the same order and number, with the
same timeout, and raises the same `GhError` text (a `HostError`):

- Failures: every method raises `HostError` (for GitHub, a `GhError` with today's text) when the host call fails,
  except where a line below says otherwise. No method catches `OSError` or `ValueError` it does not catch today.
- `merge` is `pr_merge(wt, merge_args(method, url, sha, title, number, trailer))`: it raises `ValueError` before any
  call for a bad method or sha (`merge_args`' rules) and for an argv holding `--admin`, `--auto` or
  `--delete-branch` (`pr_merge`'s rule, `forge_github._MERGE_FORBIDDEN`, private). A caller catches `HostError`
  around it and lets `ValueError` propagate, as `ci_lane` lets `merge_args`' `ValueError` propagate today.
- `pr_mergeable` never raises: a failed call is `UNKNOWN`.
- `checks` returns `pr_checks`' rows as `Check(str(row.get("name")), str(row.get("bucket") or ""),
  str(row.get("link") or ""))`, the reads `ci_lane` makes today (a row with no name is named `None`, as in today's
  messages), in gh's order; any other row key (`state`) is not kept; `None` when gh reports no checks. A row that is
  not an object raises the `AttributeError` that `ci_lane`'s reads raise today, uncaught (no new handling).
- `checks_at` is `CommitChecks(check_runs_at(wt, sha), statuses_at(wt, sha))`, the two calls in that order. It never
  raises: an unreadable side is `None`, as today.
- `job_of` is pure (no call): `JOB_LINK.search(check.link).group(2)`, or `None` when the link has no job. A caller that
  only needs to know whether a link has a log (ci_lane's evidence rows, which set `detail` when it has none) asks
  `job_of(Check(name, "fail", link)) is None` instead of matching `JOB_LINK` itself.
- `failed_log` is `job_log(wt, job_of(check))`: a failed fetch is the returned line `(gh could not fetch this log:
  ...)`, never a raise; it raises `HostError` only when gh cannot run. It is called only for a check whose `job_of` is
  not `None`; for any other check it raises `ValueError` before any call.
- `rerun` filters on no `bucket`: the caller passes the checks to rerun (`ci_lane` passes `failed_checks(checks)`).
  It calls `rerun_failed` once per distinct `JOB_LINK` run group of their links, in sorted order, and the first
  failure raises; checks with no run group run nothing.
- `merged_branches(wt, 200)` is today's `_merged_heads` set (`gh pr list --state merged --json headRefName --limit
  200`, one `str(pr.get("headRefName", ""))` per row), and `branch_merged` is today's `_branch_merged` reply, as a
  bool (`bool(prs)`); the caller keeps the "no branch to look for" check and both messages.
- `pr_url_pattern` is today's `views.PR_URL`, character for character.
- `pr_ref` is `PrRef(number, url if PR_URL_ANY_HOST.fullmatch(url) else "")` when `PR_NUMBER` finds a number, else
  None: exactly what `graph_runs` does today.

**C2. `tracker.Tracker`** (`repo` is the directory `gh` runs in today):

```python
class Tracker(Protocol):
    name: str                                                                 # "github"
    def issue(self, repo: Path, number: str) -> dict: ...                    # intake's reply; raises when no object
    def issue_state(self, repo: Path, number: str) -> Any: ...               # module_queue's raw reply
    def issue_status_facts(self, repo: Path, number: str) -> tuple[Any, bool]: ...  # (reply, older gh) for _taken_now
    def open_issues(self, repo: Path, label: str | None, limit: int) -> tuple[Any, bool]: ...  # None: every open issue
    def add_label(self, repo: Path, number: str, label: str) -> None: ...
    def remove_label(self, repo: Path, number: str, label: str) -> None: ...
    def create_label(self, repo: Path, label: str, description: str | None = None) -> None: ...
    def comment(self, repo: Path, number: str, body_file: Path) -> None: ...
    def link_pr(self, repo: Path, number: str, url: str) -> str: ...         # "keyword" | "api"
    def create_issue(self, repo: Path, title: str, body_file: Path, labels: Sequence[str]) -> str: ...  # the URL
    def closing_line(self, number: str, epic: bool) -> str: ...             # "Refs #N" | "Closes #N"
```

For `GitHubTracker`, argv, retries, parsing and error text are today's. `create_label` with no description is
`finding_issue_lane`'s `label create <label>`; with one it is `issue_status`'s `--description` form; a non-zero exit
raises with gh's message, so `finding_issue_lane` keeps its "already exists" rule by reading the error text it reads
today. `create_issue` returns `stdout.strip()`; `finding_issues.issue_number(url)` stays in `finding_issues` (D5).

Exactly, per method (every failure is a `HostError` with today's text unless a line says otherwise):

- `issue` returns `gh_json`'s reply as is (intake's `nfc`, `is_epic` and file text stay in `intake`); a reply that is
  not a dict raises `GhError(f"gh issue view {number} printed no issue")`.
- `issue_state` returns the raw reply; `module_queue.issue_is_closed` keeps reading `state` from it and both its
  `(None, why)` texts.
- `open_issues(repo, label, limit)`: `label` is `None` for every open issue (`backlog` maps its `ALL_ISSUES` to `None`)
  and `limit` is `backlog.ISSUES_MAX`. It returns `(reply, old_gh)`, `old_gh` being `True` only when the first call
  failed with gh's "unknown json field" error and `reply` came from the retry without the relationship fields; any
  other first failure, or a failed retry, raises. `issue_status_facts` follows the same rule for `_taken_now`'s two
  `issue view` calls. The callers keep parsing, notes and their catch tuples (`HostError` in place of `GhError`).
- `add_label` and `remove_label` are `issue edit <number> --add-label|--remove-label <label>`; `issue_status` keeps
  the "not found" rule (create the label, then add again) by reading the raised text, as today.
- `comment` is `issue comment <number> --body-file <body_file>`; the caller writes the file.
- `link_pr` is `_api_link`: it returns `"keyword"` or `"api"` and raises `HostError`, `ValueError` (invalid JSON, a
  reply that is no object, a bad node id, `NOT_LISTED`) or `RecursionError`, which `issue_status.link` catches as
  today. An epic's comment (`_comment_link`) stays in `issue_status` and calls `comment`.
- `closing_line(number, epic)` returns `f"{'Refs' if epic else 'Closes'} #{number}"` and calls nothing.
  `feature_lane.issue_line` becomes `issue_line(params: dict, tracker: Tracker) -> str | None` (its one caller,
  `render_pr_body`, passes `tracker.for_repo(run.repo, ...)` with the run's config when it has one): `None` when `params` has no `issue`, else
  `tracker.closing_line(str(params["issue"]), bool(params.get("issue_epic")))`.

The gh field lists move with the argv that uses them, so `tracker_github` holds `ISSUE_FIELDS` (from `intake`),
`ISSUE_LIST_FIELDS` and `ISSUE_LIST_FIELDS_OLD` (from `backlog`), and `LINK_MUTATION`, `NODE_ID` and `NOT_LISTED`
(from `issue_status`); tests that import them change their import (D15). `LABEL_DESCRIPTION`, `ISSUES_MAX`,
`UNKNOWN_OLD_GH` and every message a caller emits stay in the caller.

**C3. `forge.for_repo` / `tracker.for_repo`**: `(repo: Path | str, cfg: Config | None = None)`; in A1, always the
GitHub host object, the same instance on each call, no process, no file, and the host module imported only inside the
function. Callers pass `cfg` where they have it, so A2 adds the switch without touching them.

**C4. `forge.Remote.parse` / `forge.host_of`**: section 4's table; `None` for everything else; never raises on any
`str`; a non-`str` argument is `None`.

**C5. `forge.HostError`**: the base every host failure raises. `GhError` stays its subclass and keeps its name.

**C6. The seam rule** (the acceptance test, D5): outside `forge_github.py`, `tracker_github.py`, `vuln.py` and
`doctor.py`, no engine module

- holds the string constant `"gh"`;
- names `gh_json`, `_gh` or `_gh_out` (gitops' re-export block is the one listed exception, until A2);
- holds a list or tuple literal that begins with a `gh` command: `"api"` followed by anything, or `"pr"`, `"issue"`,
  `"run"` or `"label"` followed by one of `gh`'s verbs for it (`create`, `edit`, `view`, `list`, `checks`, `comment`,
  `ready`, `merge`, `rerun`); or
- imports `forge_github` or `tracker_github`, except `forge.py` and `tracker.py` inside `for_repo` and `gitops.py`'s
  re-export block (and `vuln.py`, `doctor.py`, `tracker_github.py` as allowed above).

Catching `GhError` or `HostError` is allowed everywhere.

**C7. The merge rule stays where it is.** `test_autonomy.py`'s `MERGE_MODULES` (`auto_merge.py`, `ci_lane.py`,
`doctor.py`, `gitops.py`) are the only engine files whose text may name a merge (`"merge"` quoted, `pr merge`,
`--auto`, `--admin`), and of them only `gitops.py` may quote a forbidden flag. A1 moves `merge_args`' argv and
`pr_merge`'s flag check into `forge_github.py`, which then holds that text, so both checks fail unless
`forge_github.py` joins `MERGE_MODULES` and is excluded from the flag check beside `gitops.py` (D17):
`MERGE_MODULES - {"gitops.py", "forge_github.py"}`. `gitops.py` stays listed until A2 drops its re-exports. That edit
to `test_autonomy.py` changes a module list only, not an assertion. `forge.py`, `tracker.py` and `tracker_github.py`
never hold it: the protocol's method is `merge` (an unquoted name), and their docstrings and comments name no flag.

### Contracts this module needs

None: it depends on no other module of this run.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge.py agentflow/tests/test_tracker.py agentflow/tests/test_host_seams.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitops.py agentflow/tests/test_ci.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
git diff --exit-code ca5759b -- agentflow/tests/fixtures/explain/
```

## Project structure

```
agentflow/forge.py               new, pure: HostError, MergeState, Check, CommitChecks, PrRef, Remote, host_of, Forge, for_repo
agentflow/tracker.py             new, pure: WorkItem, Tracker, for_repo
agentflow/forge_github.py        new, actor: gitops' gh functions, merge_args, JOB_LINK, the PR URL patterns, GitHubForge
agentflow/tracker_github.py      new, actor: the issue gh calls, the closing line, GitHubTracker
agentflow/gitops.py              gh functions removed; thin re-exports (removed in A2)
agentflow/{ci_lane,feature_lane,retro,pr_sync_run,worktree_cleanup_run,sync_lane,finding_issue_lane,conditions,
           views,graph_runs,intake,issue_status,backlog,module_queue,auto_merge,finding_issues,vuln,flow}.py   callers
agentflow/tests/test_forge.py         new: Remote table tests, records, for_repo, GitHubForge's methods
agentflow/tests/test_tracker.py       new: WorkItem, for_repo, GitHubTracker's methods, closing_line
agentflow/tests/test_host_seams.py    new: the C6 AST scan, with a positive control per rule
agentflow/tests/*                     imports and patch targets only
ARCHITECTURES.md, CLAUDE.md, CHANGELOG.md, pyproject.toml, agentflow/pack.py   docs and version
```

## Testing strategy

pytest, in `agentflow/tests/`, with `tests/bin/gh` and no real `gh` or network.

- **`test_forge.py`**
  - `Remote.parse` table tests: every row of section 4's table (with and without `.git`, trailing `/`, userinfo, port,
    upper-case host), and every hostile form listed there (other hosts and look-alikes, userinfo tricks, `..`, `.`,
    empty segments, `%2F`/`%2f`/`%5C`, backslash, control characters, too few or too many segments, `file://`, local
    paths, `""`, non-`str`). `host_of` agrees with `parse` on every row.
  - `for_repo` returns the same `GitHubForge` for any path and any `cfg`, starts no process (`subprocess.run` patched to
    fail), and a fresh interpreter that imports only `agentflow.forge` and `agentflow.tracker` has neither host module
    in `sys.modules` (a subprocess check).
  - `GitHubForge`: each method's argv as `tests/bin/gh` records it equals the moved function's; `rerun` dedupes and
    sorts run ids and stops at the first failure; `job_of` and `failed_log` on a non-Actions link; `merge` refuses a
    forbidden flag, a bad method and a short sha before any call; `pr_url_pattern().pattern` equals the old
    `views.PR_URL` text; `pr_ref` on GitHub, GitHub Enterprise and non-PR URLs gives what `graph_runs` gave.
- **`test_tracker.py`**: `GitHubTracker`'s argv per method (including the older-gh retries of `open_issues` and
  `issue_status_facts`, and both `create_label` forms); `closing_line` gives `Closes #7` and `Refs #7`; `WorkItem`
  construction; `for_repo` as for the forge.
- **`test_host_seams.py`**: the C6 scan over every `agentflow/*.py` (not `tests/`), with each rule shown to fire on a
  small synthetic module, and the list of allowed modules asserted exactly, so a new exception needs a test edit.
- **Existing tests** change only what they import or patch: `gitops.pr_merge_state` → `forge_github.pr_merge_state`,
  `ci_lane.check_runs_at` → `forge_github.check_runs_at`, `issue_status._gh_out` → `tracker_github._gh_out`,
  `auto_merge.merge_args` → `forge_github.merge_args`, and so on. A test's assertions, fixtures and fakes are not
  edited (D15). The one other edit is `test_autonomy.py`'s merge allow-list: `forge_github.py` joins `MERGE_MODULES`
  and the flag check's exclusion (C7, D17). The `explain` golden files are byte-identical.
- The full suite runs before the PR, as CLAUDE.md requires.

## Boundaries

- **Always:** keep every `gh` argv, timeout, retry, parse rule, error message, event, stop reason and output byte for
  byte; keep `forge.py` and `tracker.py` pure; import a host module only inside `for_repo`; keep a tracker failure an
  event, never a stop (proposal "Boundaries"); run `uvx ruff@0.17.4 check .`.
- **Ask first:** changing any `gh` argv or reply parsing; changing any test's assertions; adding a method to a protocol
  beyond C1/C2; moving `vuln.py`'s or `doctor.py`'s own `gh` calls; anything Azure.
- **Never:** add a config key, an event or a dependency; read `origin` or the network in `for_repo`; normalise a
  hostile remote URL into a valid one; edit the explain golden files.
- **Security overlay:** the change touches `intake.py` and `vuln.py`, so the plan and the review use
  `security-and-hardening` and the `security-auditor` agent (CLAUDE.md "Invariants"). The URL parser is new untrusted
  input handling: section 4's hostile forms are its review checklist.

## Success criteria

1. `forge.py`, `tracker.py`, `forge_github.py` and `tracker_github.py` exist with the contents of sections 1–3, and
   every caller in section 3's table goes through `forge.for_repo` or `tracker.for_repo`.
2. `test_host_seams.py` passes, and fails when any rule of C6 is broken in a module outside the four allowed ones.
3. `test_forge.py`'s table covers every GitHub and Azure form and every hostile form of section 4.
4. Importing `agentflow.forge` and `agentflow.tracker` alone loads neither host module.
5. The full suite passes with existing tests edited only in imports, patch targets and the module names of
   `test_autonomy.py`'s merge allow-list (D17); `tests/bin/gh` records the same argv for the same scenarios.
6. `agentflow/tests/fixtures/explain/*.txt` are byte-identical to `ca5759b`; `test_portability.py` passes.
7. `uvx ruff@0.17.4 check .` prints `All checks passed!`.
8. The version is bumped in both places, `CHANGELOG.md` has the `Changed` line, and `test_packaging.py` passes.
9. `ARCHITECTURES.md` and `CLAUDE.md` name the new modules and no longer place the moved functions in `gitops`.

## Out of scope (deferred)

- Any Azure code (`forge_azure`, `tracker_azure`, `ado_*`, `claims_boards`): A3–A8.
- `github.enabled`, `azure_devops.enabled`, `forge.host`, `tracker.kind`, parking, `host_disabled`, recording the host
  in `run_started`, and the `sys.modules` test of a full lane with a host off: A2.
- Removing `gitops`' re-exports: A2.
- `create_draft_pr`'s `links` argument and the PR body's 4000-character cap: A3 (proposal §3).
- Callers reading `WorkItem` instead of gh's reply dicts, and `AB#N` closing lines: A6–A7.
- `finding_issues.issue_number`'s GitHub issue URL shape and residual findings as work items: A8.
- `ci_lane`'s "Not a GitHub Actions job, so no log" wording, which stays as it is: a host-neutral wording is A4's,
  with the Azure failure log.
- Moving `vuln.py`'s and `doctor.py`'s `gh` calls behind a seam: they stay GitHub-only (proposal §0, D24).

## Decisions

D1–D9 are the run's `questions.md` answers (each the recommended option). D10–D16 follow from the issue's rule "no
behaviour change; existing tests change only their imports" where proposal §1's sketch would have changed behaviour;
the grilling round (2026-12-09) confirmed D11–D14 and D16. D17 is that round's answer on the merge allow-list.

| # | Decision |
|---|---|
| D1 | `backlog.sync_alerts`' two `gh` calls (Dependabot alerts, Dependabot PRs) move into `vuln.py`, argv unchanged; `sync_alerts` stays in `backlog.py` and calls them. |
| D2 | `conditions._branch_merged` becomes `Forge.branch_merged`; `backlog._taken_now`'s `issue view` becomes `Tracker.issue_status_facts`. Both keep their argv and the older-gh fallback. |
| D3 | `GitHubForge` implements the protocol as thin methods over the moved functions; `ci_lane`, `feature_lane`, `pr_sync_run`, `retro` and `worktree_cleanup_run` call the protocol and read `Check` records. Events and CI text stay byte-identical. |
| D4 | `issue_status`, `backlog`, `intake` and `module_queue` keep their rules and events; `tracker_github` holds only the `gh`-calling functions with argv and parsing unchanged. A tracker failure stays an event in the caller. |
| D5 | `finding_issues.create_argv` and `finding_issue_lane`'s `label create` move into `tracker_github`; `finding_issues` keeps the title, body and labels. The acceptance test is C6's AST scan; catching `GhError` stays allowed. |
| D6 | `for_repo` reads no `origin` in A1: no subprocess, no new failure mode. `Remote` and `host_of` are pure, table-tested, and first used by A2. |
| D7 | `Remote.parse`/`host_of` answer `None` for anything but `github.com` and the Azure forms; the host is judged after userinfo; a segment with `..`, an encoded slash or backslash, or an empty segment is rejected, never normalised. The GitHub fallback is A2's `for_repo`. |
| D8 | `gitops` re-exports every moved public name plus `MergeState`, `GhError`, `gh_json` and `_gh`; existing tests import from the new modules, so nothing uses the re-exports; A2 removes them, and the CHANGELOG line says so. |
| D9 | The closing line lives on the tracker (`closing_line(number, epic)`), returning today's exact text; `feature_lane` keeps the "no issue, no line" rule. A6 adds the forge-dependent `AB#N` forms. |
| D10 | `HostError` (in `forge.py`) is the neutral exception; `GhError` subclasses it, so callers can catch failures without importing a host module, and every raised object and message is unchanged. |
| D11 | `merge` takes `title`, `number` and `trailer` besides proposal §1's `(url, sha, method)`, because `gh pr merge`'s subject and body use them today. |
| D12 | `checks_at` returns `CommitChecks(check_runs, statuses)` in the row shapes `ci_evidence.judge` reads today, not `list[Check]`: `judge`'s signature and its tests stay unchanged. A4 maps Azure builds into those rows. |
| D13 | `graph_runs` uses `pr_ref(url)`, not `pr_url_pattern()`: its two patterns (any host `/pull/N`) differ from `views.PR_URL` (`github.com` only), and one pattern for both would change which `pr` nodes keep a URL. `pr_url_pattern()` serves `views._pr_link`. |
| D14 | `rerun` takes the failed checks, not one check, and reruns each distinct run once in sorted order, as `_rerun` does today; `job_of` gives the log handle before the fetch, so the report's name dedupe, headings and `ci-<job>.log` file names stay as they are. |
| D15 | A test's monkeypatch target moves with the name it patches (`ci_lane.pr_merge_state` → `forge_github.pr_merge_state`) and counts as an import change. The host classes call the module-level functions by name at call time, so those patches reach them and the fakes keep their signatures. |
| D16 | `Forge.pr_mergeable` stays a protocol method (`sync_lane` uses it; it never raises), rather than `sync_lane` deriving it from `pr_merge_state`, so `sync_lane`'s code and tests don't change beyond the call. |
| D17 | `forge_github.py` joins `test_autonomy.py`'s `MERGE_MODULES` and is excluded from the flag check beside `gitops.py` (`MERGE_MODULES - {"gitops.py", "forge_github.py"}`); `gitops.py` stays listed until A2 drops its re-exports. Success criterion 5 and the Testing strategy allow this module-name edit besides imports and patch targets. The rule the tests guard is unchanged; only the file holding the merge text moves. |

## Open Questions

None.

The API review (2026-12-09) made C1 and C2 exact without changing a decision: it dropped `Forge.merge_forbidden` (no
caller reads it, and a flag list is GitHub argv, which Azure has none of; the list stays private in `forge_github`),
typed `merged_branches` as the `set[str]` its caller uses, and wrote down each method's failures, the `Check` row
reads, where the gh field lists live and `issue_line`'s new parameter.

**Resolved (2026-12-09, grilling, each as recommended)**
- **Q1 — `test_autonomy.py`'s merge allow-list (C7).** A: `forge_github.py` joins `MERGE_MODULES` and is excluded
  from the flag check beside `gitops.py`; `gitops.py` stays listed until A2; criterion 5 and the Testing strategy allow
  the module-name edit (D17; C7, Testing strategy, Success criteria 5). B (leave `merge_args` and `pr_merge` where they
  are for A1) was rejected because it breaks C6's own scan until A3.
- **Q2 — Deviations from proposal §1's sketch.** A: keep D11–D14 and D16 as written; the sketch's shapes are revisited
  in A2–A4 when Azure needs them (D11–D14, D16). B (follow the sketch now) was rejected because it would change events,
  CI text, `ci_evidence.judge`'s signature and `sync_lane`'s tests.

## Next step

Approve this spec (`Status: approved`), then `writing-plans` (lane: feature). It touches security paths (`intake.py`,
`vuln.py`), so the plan adds `security-and-hardening`.
