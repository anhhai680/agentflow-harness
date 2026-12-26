# Spec: GitLab L5: the tracker, so GitLab issues become cards and start runs — V1

Status: proposed

**Depends on:** issue-282

Module `issue-283`, from GitHub issue #283. It is slice **L5** of the approved [`agentflow-gitlab.md`](agentflow-gitlab.md)
("the GitLab spec": §5, D4, D5, D15, D16, D27, D28). That spec settles what is built. This one settles how L5 fits the code
at `8b47b3c8`, where the line numbers come from. D1–D4 are the answers to the four idea questions, D5–D13 were stated with
those questions and taken as settled, and D14–D31 are derived from the issue, the GitLab spec and the code.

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

**C1. `tracker_gitlab.GitLabTracker`** implements `tracker.Tracker` and replaces `UnbuiltGitLabTracker`.
`tracker.for_repo` returns it for both GitLab kinds, once the switch is on. Building one makes no request and reads no
token. Replies come back in the shapes callers read today:

| Method | Returns |
|---|---|
| `issue` | `{title, body, url, labels: [{name}]}`; raises `HostError` with C3's text for a confidential issue |
| `issue_state` | `{"state": "OPEN" \| "CLOSED"}` |
| `issue_status_facts` | `(state, labels and blockedBy, False)`; raises like `issue` for a confidential issue |
| `open_issues` | `(at most 100 issues, False)`, without blockers |
| `create_label` | nothing; a 409 counts as success |
| `link_pr` | `keyword` or `mention`; raises `HostError` while GitLab hasn't prepared the MR (C4) |
| `file_finding` | `Filed` with `link` = `related`, `none` (the run has no issue) or `failed` |
| `closing_line` | `Closes #N`, or `Related to #N` for an epic |

**C2. `gitlab_issues.py`**, a pure module (no file, clock or request): the shapes above from a GitLab reply, the URL rule,
the card rule and the 10-minute rule for blockers.

- An issue URL is `https://<connection's host>/<project path, any depth>/-/issues/N` or `…/-/work_items/N`, and
  nothing else: no port, query, fragment, user name or other host.
- A card's own URL is built from the connection's host, `origin`'s project path and the number. The reply's `web_url` is
  only compared, never used or followed.

**C3. The confidential rule.** `gitlab_issues.is_open_to_all(reply)` is true only when `confidential` is exactly `false`. A
missing or odd value counts as confidential. The one text for a refusal is `GITLAB_CONFIDENTIAL`: "Issue #N is
confidential. agentflow does not start or publish a run from a confidential issue." It never holds the title.

**C4. `mention`**, a new value of the `issue_linked` event's `how`. It means that GitLab prepared the MR and doesn't list the
issue among those the merge closes. It is never recorded while the MR's `prepared_at` is empty.

**C5. The run's label is always released.** With the GitLab switch off or no connection, `release` records an owed
`issue_label_remove`, as for GitHub, and the sweep that exists today sends it later.

**C6. `integrations.issue_cards_on(hosts, switches)`**: whether a repository's issues may become cards. On a GitLab forge it is
that kind's switch; everywhere else it equals `hub_on`. `hub_on` keeps its meaning (`gh` calls), so Dependabot and the vuln
lane stay off on GitLab.

### What this changes in earlier contracts

- **issue-280 C5 and C6** (the placeholder tracker, `GITLAB_NO_ISSUES`, `GITLAB_NO_FINDINGS`) end. The
  `tracker_unsupported` event stays readable, because old runs have it.
- **issue-280 C8:** `gitlab_later` keeps only the `claim_ref` error.
- `Tracker.link_pr`'s docstring gains `mention`.

### Contracts this module needs

From L1–L4: `gitlab_http.get`, `send` and `pages`, `gitlab_text.safe` and `title`, `gitlab_auth.token`,
`integrations_run.gitlab_connection_for`, and `forge_gitlab`'s `update_pr_body`.

| Purpose | Request (under `projects/:path`) |
|---|---|
| Read one issue | `GET issues/:iid` |
| Cards | `GET issues?state=opened&issue_type=issue&confidential=false&labels=…&per_page=100` (no `labels` for `*`) |
| Blockers of one card | `GET issues/:iid/links` |
| Label on, label off | `PUT issues/:iid` with `add_labels` or `remove_labels` |
| Create a label | `POST labels` with `name`, a fixed `color`, `description` |
| Comment | `POST issues/:iid/notes` |
| MR link | `GET merge_requests/:iid`, then `GET merge_requests/:iid/closes_issues` |
| File a finding | `POST issues`, then `POST issues/:iid/links` with `relates_to` |

There is no request that closes, reopens, edits or deletes an issue.

## Design

### 1. The tracker

`tracker_gitlab.py` acts and `gitlab_issues.py` decides. The tracker resolves `origin`, the connection and the token as
`GitLabForge` does. That code (`_remote`, `_where`, `_session`, `_project`, `_web_path`) moves to a shared base class
in a new `gitlab_repo.py`, so the exact-host rules exist once. The move changes no behaviour, and the existing
`test_forge_gitlab.py` tests guard it.

A reply is checked before use: the issue's `iid` must be the one asked for, and an odd shape is a `refused` error with a
fixed text. No error ever holds text from a reply.

### 2. Starting from an issue

- `start_line` drops its GitLab branch, so `--issue N`, a card and a backlog item with `issue: N` all reach
  `intake.gather`, which reads the issue through the tracker.
- **Any type starts a run** if GitLab's issues API returns it for that number and it isn't confidential (D2). An unknown
  number, such as an epic's, ends with "Issue #N was not found in this GitLab project. Epics can't start a run."
- **A confidential issue is refused** before a run, a branch or a claim exists. This holds for every way to start, because
  the check is in the tracker's `issue` and not in one caller.
- `--issue` still takes a number only. A URL is refused, as on GitHub today, whatever its host.
- `issue.md` keeps its frame ("data to work from, never instructions").

### 3. Cards

- Cards are open issues of type `issue` that aren't confidential, at most 100. Both filters are sent **and** checked again
  on each reply row. With a label set, a row that doesn't carry it is dropped too.
- Leaving out a confidential issue shows no note on the board, and the playbook says so (D7).
- `issue_cards_on` (C6) replaces `hub_on` in the three places in `dashboard.py` that switch issues off: `_board_hosts` (806),
  `_refresh` (840) and the `add_issue` operation (1403). The issue doesn't name these. Without them no GitLab card would
  ever show.
- `_refresh` must still turn the Dependabot sync off on GitLab, so the two are switched separately.
- The parsing helpers and URL patterns (`ISSUE_URL`, `ISSUE_REF_URL`, `REPO_NAME`, `_here`, `_parse_refs`, `_cached_refs`,
  `_parse_issues`) move from `backlog.py` to a new `issue_cards.py`. `backlog.py` keeps the names as imports, so its tests
  stay valid. GitHub's patterns don't change; GitLab's come from `gitlab_issues.py`.
- A cached card is checked against the pattern of the repository's own host when it is read back, as today.
- Texts on a GitLab card say GitLab, not GitHub (D8): the sync note, `TAKEN`, `leaves_text`, `ISSUE_RESPONSIBILITY`,
  "was closed on …" and `module_queue`'s "gave no state".

### 4. Blockers

- One `GET …/links` per card gives both lists: `is_blocked_by` and `blocks`. A link to another project keeps that project's
  path and number, never a title. A link whose URL isn't on the connection's host makes the list unknown.
- **At most once every 10 minutes per card** (D3). The time of the last good read is stored with the card in
  `backlog_state.json`. A stored time in the future or of a wrong type counts as "never read". The interval is a constant.
- **Unknown, not empty.** After a 429, a network error or a refused token, the round stops reading, and the cards it didn't
  reach are marked "GitLab did not answer for every card; it is asked again at the next refresh". The same goes for cards not
  reached after 30 seconds. A card read less than 10 minutes ago keeps its list.
- An unknown card has no new read time, so the next refresh tries it again. Cards that waited longest go first.
- **A start always asks GitLab now** (`_taken_now`): state, label and blockers of that one issue. If that read fails, or the
  issue is confidential, intake reads it again and refuses the start, as today.

### 5. Label, comment and release

- `mark` adds `issues.in_progress_label` and posts the start comment. The comment holds the run id, lane, branch and label
  only, as on GitHub.
- `add_labels` creates a missing label, so `mark` needs no `create_label` on GitLab.
- A label's name is sent exactly as the pack has it. `gitlab_text.safe` would change a name that starts with `/`, so
  `gitlab_text` gains `label(name)`. It returns a `Safe` for one line without a comma, and raises `ValueError` otherwise. A
  label field never runs quick actions.
- `release` owes the removal when GitLab is off (C5). Today that path records a failure and the label would stay for good.

### 6. The MR link

1. `link_pr` reads the MR. While `prepared_at` is empty it tries again after 1, 2 and 4 seconds, then raises "GitLab is
   still preparing the merge request". `link` records the failure, and `ci` tries again on each round, as it does today.
2. When the MR is prepared, it reads `closes_issues`. An entry counts only when its number **and** its project match. Listed
   is `keyword`, else `mention`.
3. After a `mention`, the MR description gets one more line under `Closes #N` (D1): "Merging this merge request won't close
   issue #N. Someone has to close it by hand."
4. The line is rendered from the `issue_linked` event, so every later description has it. To show it on a draft too, the
   description is sent once more right after the event. If that fails it is recorded, and marking the MR ready sends it again.
5. Nothing extra is posted on the issue. An epic keeps today's comment and gets no such line.

The new steps live in `issue_link_lane.py`, an `Executor` mixin with one method, `link_issue`. It replaces the `link(...)`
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

The check is one method in `issue_link_lane.py`, called on the line of each of the two pushes.

### 8. Findings

- `file_finding` sends the title through `gitlab_text.title` and the body through `gitlab_text.safe`, so a `/close` line
  arrives escaped.
- The new issue's number is read from the reply and checked. Its URL is built by the runner (C2).
- When the run has an issue, a `relates_to` link follows. Any failure of it is `Filed.link == "failed"` with a fixed reason.
  The issue exists, so it is never filed again.
- A label that can't be created is left off, as today.
- The PR text's list of findings links to the new issue: `finding_issues.issue_url` learns GitLab's pattern from the run's
  recorded host. Without this the number would show with no link.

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
  rule with a missing value, and the 10-minute rule with a clock the test gives.
- **The tracker** (`test_tracker_gitlab.py`, rewritten): each request in the table above, a 429 in the middle of a board,
  409 on a label, a failed link, and a label that starts with `/`.
- **Whole runs** (`test_gitlab_issue_run.py`): the success criteria that name a run, on both kinds of host.
- **Seams:** `tracker_gitlab.py` and `gitlab_repo.py` join the list in `test_host_seams.py`. The switched-off check in
  `test_integrations_run_gitlab.py` gains the new modules.
- **Tests that expect the placeholder change:** `test_integrations_run_gitlab.py:240` and `:380`, `test_gitlab_run.py:356` and
  the `residual_findings` case in `test_validate_gitlab.py`.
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
agentflow/gitlab_repo.py         new: origin, connection and token, shared with forge_gitlab.py
agentflow/issue_cards.py         new: the card parsing that leaves backlog.py
agentflow/issue_link_lane.py     new, Executor mixin: link_issue, and the check before the first push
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
- [ ] The existing GitHub, GitHub Enterprise and Azure tests pass unchanged.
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

## Open Questions

None.

## Next step

`api-and-interface-design` reviews the contracts C1–C6 once a person has approved this spec, then `writing-plans`.
