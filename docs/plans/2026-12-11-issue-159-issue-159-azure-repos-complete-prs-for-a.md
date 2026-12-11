# Azure Repos: complete PRs for auto-merge lanes and keep ready PRs mergeable (Azure DevOps A5) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Let a lane in `ci.auto_merge` complete its ready Azure Repos PR once every policy passes on the pushed commit, and let `sync-prs`, the worktree cleanup and the merged-PR conditions work on Azure Repos.

**Architecture:** The pure rules (the derived merge state, the merge message, the strategy table, the merge-strategy settings) go in `azure_checks.py`. `forge_azure.AzureForge` gets the completion `PATCH`, its poll and its withdrawal, the derived `pr_merge_state(policies=True)` and the completed-PR searches. `ci_lane.CILane` polls a `PENDING` state, turns `FAILING`/`PENDING` into a `wait` that re-enters the CI watch, and records the three new events. `ci_queue_lane` requeues an expired build after publish for an auto-merge lane. GitHub's code paths, `gh` argv and events stay byte-identical.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`; pytest with `fake_ado.FakeAdo` (the `AGENTFLOW_ADO_BASE` seam) and `fake_agent.py`.

**Spec:** `docs/agentflow-issue-159-proposal.md` (sections 1–9, Contracts C1–C7, Testing strategy, Decisions D1–D17).

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no new import outside them.
- No project strings in the engine (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical.
- No config key is added or changed (spec §8), so no Settings, `test_config_edit.py` or playbook §14 change is owed.
- Azure DevOps REST API `7.1` (`ado_http.API_VERSION`); every Azure call goes through `ado_http.request`/`ado_http.pages`.
- Never send `bypassPolicy: true`, `autoCompleteSetBy`, `deleteSourceBranch: true` or `transitionWorkItems: true`; never complete without `lastMergeSourceCommit.commitId` = the pushed sha (lower-cased).
- No `HostError` text holds a token, a header or reply text; every Azure test ends with `fake_ado.leaks`/`assert_no_leaks` finding no sentinel.
- A GitHub call to `pr_merge_state` stays `pr_merge_state(wt, url)` with two arguments; `forge_github.pr_merge_state(worktree, url)` keeps its two parameters.
- Version `3.67` in `pyproject.toml` and `pack.ENGINE_VERSION` (or past `main` when it ships), with a `CHANGELOG.md` `Added` line.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Security overlay: `forge*.py` and `ado_*.py` changes are planned and reviewed with `security-and-hardening` and the `security-auditor` agent.

**Values this plan confirms (Assumptions 3 and 5).** Microsoft's 7.1 reference (Pull Requests – Update) documents `PullRequestStatus` `notSet|active|abandoned|completed`, `PullRequestAsyncStatus` (`mergeStatus`) `notSet|queued|conflicts|succeeded|rejectedByPolicy|failure`, and `GitPullRequestMergeStrategy` `noFastForward|squash|rebase|rebaseMerge`; `Status` and `CompletionOptions` are updatable. It states **no** limit for `mergeCommitMessage` (only "Description (up to 4000 characters)"), so `MERGE_MESSAGE_MAX = 4000`, measured in UTF-16 code units as `pr_fit` measures the description: the documented limit on the same resource's text, the safe choice. It does not document withdrawing a queued completion, so the cancel is `PATCH {"status": "active"}` and a refusal is `cancelled: False` (Assumption 4 as written). The merge-strategy policy type id is `fa4e907d-c16b-4a4c-9dfa-4916e5d171ab` ("Require a merge strategy"; the "Minimum number of reviewers" id the fake already uses is `…-4906e5d171dd`), and its settings keys are the camelCase forms of the Azure CLI's `--allow-no-fast-forward`, `--allow-squash`, `--allow-rebase`, `--allow-rebase-merge`, `--use-squash-merge`. The fake server pins each of these (Task 3), written out there rather than read from the engine.

## Review Focus

1. **A title with non-BMP characters near `MERGE_MESSAGE_MAX`** (emoji in a PR title): the cut must land on a code point, never split a surrogate pair, and count UTF-16 units — tested in Task 1 (`test_merge_message_cuts_at_a_code_point`).
2. **A runner that dies mid-poll after `merge_requested`, then resumes:** the re-read sees `MERGED` and the step ends as merged (the `closed` skip that `merged_here` counts), never a second `PATCH` — tested in Task 8 (`test_resume_after_completion_counts_as_merged`).
3. **A post-publish requeue refusal followed by a re-entered CI watch:** `queue_builds` must not take that refusal as the draft's `[WIP]` fallback and rename a ready PR — tested in Task 9 (`test_refused_requeue_after_ready_is_not_wip`).
4. **Hostile `sourceRefName` rows in a completed-PR list** (`refs/heads/../x`, `refs/heads/-x`, `refs/tags/v1`, a non-string, a 10 KB name): each is dropped, the rest kept — tested in Task 6 (`test_merged_branches_drops_hostile_refs`).
5. **A head in upper case in a poll reply, or a `pass` build whose `parameters` name another sha:** the head compare is lower-cased (no false `head moved`), and the build is `PENDING`, never `CLEAN` — tested in Task 4 (`test_policies_true_build_for_other_sha_is_pending`) and Task 5 (`test_merge_head_compare_is_case_blind`).

---

## File Structure

No new package. Changes by file:

| File | Responsibility in A5 | Interface added/changed | Imported by |
|---|---|---|---|
| `agentflow/azure_checks.py` | pure rules (C2) | `MERGE_STRATEGY_TYPE`, `STRATEGIES`, `MERGE_MESSAGE_MAX`, `merge_state`, `allowed_methods`, `merge_message` | `forge_azure`, `doctor`, `ci_queue_lane` |
| `agentflow/forge.py` | protocol (C1) | `MergeTimeout`, `Forge.pr_merge_state(..., *, policies=False)` | everything that asks a host |
| `agentflow/forge_github.py` | GitHub forge | `GitHubForge.pr_merge_state(wt, url, *, policies=False)` (ignored) | `forge.for_repo` |
| `agentflow/forge_azure.py` | Azure forge (C3) | `merge`, `merged_branches`, `branch_merged`, `pr_merge_state(policies=)`, `_build_read`, `_policies(..., head=None)`, `_branch_ok`; `NOT_YET_MERGE` removed | `forge.for_repo` |
| `agentflow/auto_merge.py` | pure pre-merge table (C4) | `WAIT_REASONS`, two `wait` rows | `ci_lane` |
| `agentflow/ci_lane.py` | the `ci` step (C5) | `_merge_state(url, *, policies=False)`, `_settled_state(key, url)`, `wait` branch, D8 guard, `merge_requested`, `MergeTimeout` branch | `lanes.Executor` |
| `agentflow/ci_queue_lane.py` | Azure build queueing | `requeue_expired(key, url, sha) -> None`; `queue_builds` ignores `ready` refusals | `lanes.Executor` |
| `agentflow/state.py` | event schema (C6) | three `REQUIRED` rows | — |
| `agentflow/config.py`, `agentflow/integrations.py` | validate (§8) | the two Azure errors and constants removed | — |
| `agentflow/doctor.py` | `ado merge method` row (§7) | `_ado_configs`, `_ado_merge_row`; `_ado_ci_row` takes the shared reads | `flow.py doctor` |
| `agentflow/tests/fake_ado.py` | fake Azure | completion/cancel `PATCH`, `$top`, `strategy` policy kind, `evaluate`, publish switches | Azure tests |

---

### Task 1: The pure merge rules in `azure_checks.py`

**Files:**
- Modify: `agentflow/azure_checks.py` (constants after `UNREAD`; three functions after `to_queue`; module docstring list)
- Test: `agentflow/tests/test_azure_checks.py`

**Interfaces:**
- Consumes: `forge.Policy` (fields `kind`, `state`, `blocking`, `build`), A4's buckets `pass|fail|pending|skipping`.
- Produces:
  - `MERGE_STRATEGY_TYPE = "fa4e907d-c16b-4a4c-9dfa-4916e5d171ab"`
  - `STRATEGIES = {"merge": "noFastForward", "squash": "squash", "rebase": "rebase"}`
  - `MERGE_MESSAGE_MAX = 4000` (UTF-16 code units)
  - `merge_state(policies: Sequence[forge.Policy], proven: Collection[int], mergeable: str) -> str` — `"FAILING" | "PENDING" | "BLOCKED" | "CLEAN" | "UNKNOWN"`
  - `allowed_methods(settings: object) -> frozenset[str] | None`
  - `merge_message(title: str, number: int, trailer: str, method: str) -> str | None`

- [x] **Step 1: Write the failing tests**

```python
def _p(kind, state, *, blocking=True, build=None):
    return forge.Policy(evaluation="e", kind=kind, name="n", state=state, blocking=blocking, build=build)

@pytest.mark.parametrize("policies, proven, mergeable, want", [
    ([_p("build", "fail", build=1)], {1}, "MERGEABLE", "FAILING"),
    ([_p("status", "fail", blocking=False)], set(), "MERGEABLE", "FAILING"),       # optional counts too (A4 D3)
    ([_p("build", "pending")], set(), "MERGEABLE", "PENDING"),
    ([_p("status", "pending")], set(), "MERGEABLE", "PENDING"),
    ([_p("build", "pass", build=1)], set(), "MERGEABLE", "PENDING"),                # not proven for the head (D7)
    ([_p("build", "pass", build=None)], set(), "MERGEABLE", "PENDING"),
    ([_p("other", "pending")], set(), "MERGEABLE", "BLOCKED"),
    ([_p("other", "pending", blocking=False)], set(), "MERGEABLE", "CLEAN"),
    ([_p("build", "skipping")], set(), "MERGEABLE", "CLEAN"),
    ([_p("status", "pass")], set(), "MERGEABLE", "CLEAN"),                          # a status pass counts as is
    ([_p("build", "pass", build=1)], {1}, "MERGEABLE", "CLEAN"),
    ([], set(), "MERGEABLE", "CLEAN"),
    ([], set(), "CONFLICTING", "UNKNOWN"),
    ([], set(), "UNKNOWN", "UNKNOWN"),
    ([_p("build", "fail", build=1), _p("build", "pending"), _p("other", "pending")], set(), "MERGEABLE", "FAILING"),
    ([_p("build", "pending"), _p("other", "pending")], set(), "MERGEABLE", "PENDING"),
])
def test_merge_state_rows(policies, proven, mergeable, want): ...

def test_merge_state_never_raises():  # None, a str, [object()], proven=None, mergeable=5 -> "UNKNOWN"

@pytest.mark.parametrize("settings, want", [
    ({"allowNoFastForward": True, "allowSquash": False, "allowRebase": True, "allowRebaseMerge": True},
     frozenset({"merge", "rebase"})),
    ({"allowSquash": True}, frozenset({"squash"})),
    ({"allowRebaseMerge": True}, frozenset()),        # names a key, maps to no ci.merge_method word
    ({"allowNoFastForward": False, "allowSquash": False, "allowRebase": False}, frozenset()),
    ({"useSquashMerge": True}, frozenset({"squash"})),
    ({"useSquashMerge": False}, frozenset({"merge"})),
    ({}, None), ({"allowSquash": "yes"}, None), ("x", None), (None, None), ([True], None),
])
def test_allowed_methods(settings, want): ...

def test_merge_message_shapes():
    assert merge_message("Add x", 7, "Co-Authored-By: A <a@b>", "squash") == "Add x (!7)\n\nCo-Authored-By: A <a@b>"
    assert merge_message("Add x", 7, "T", "merge") == "Add x (!7)\n\nT"
    assert merge_message("Add x", 7, "", "squash") == "Add x (!7)"
    assert merge_message("Add x", 7, "T", "rebase") is None
    assert merge_message("Add x", 7, "T", "octopus") is None
    assert "(#7)" not in merge_message("Add x", 7, "T", "squash")

def test_merge_message_cuts_the_title_keeps_suffix_and_trailer():
    out = merge_message("t" * 5000, 12, "TRAILER", "squash")
    assert out.endswith(" (!12)\n\nTRAILER") and _units(out) == MERGE_MESSAGE_MAX

def test_merge_message_cuts_at_a_code_point():   # Review Focus 1
    out = merge_message("\U0001F600" * 3000, 1, "T", "squash")   # 2 UTF-16 units each
    assert out.endswith(" (!1)\n\nT") and _units(out) <= MERGE_MESSAGE_MAX
    assert _units(out) >= MERGE_MESSAGE_MAX - 1                  # cut by whole code points only
    out.encode("utf-8")                                          # no lone surrogate: strict encoding succeeds

def test_merge_message_trailer_too_long_is_none():
    assert merge_message("t", 1, "x" * MERGE_MESSAGE_MAX, "squash") is None

def test_merge_message_never_raises():  # title=None, number="7", trailer=3 -> None
```

(`_units(s) = len(s.encode("utf-16-le")) // 2`, a test helper.)

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py --import-mode=prepend -q`
Expected: FAIL (`ImportError`/`AttributeError` on `merge_state`).

- [x] **Step 3: Implement the three functions and constants in `agentflow/azure_checks.py`**

Each is wrapped by `@_never_raises` (`merge_state` → `"UNKNOWN"`, the other two → `None`). `merge_state` walks section 1's table in row order (`kind in ("build", "status")` for rows 1–2; row 3 is `kind == "other" and blocking and state != "pass"`). `allowed_methods`: when any of `allowNoFastForward`/`allowSquash`/`allowRebase`/`allowRebaseMerge` is a `bool`, use those four (only `True` ones map: `merge`, `squash`, `rebase`, none); else a `bool` `useSquashMerge` gives `{"squash"}`/`{"merge"}`; else `None`. `merge_message` returns `None` unless `method in ("merge", "squash")`, `title`/`trailer` are `str` and `number` a positive non-bool `int`; the suffix is `f" (!{number})"`; the body is `"\n\n" + trailer` when `trailer` is non-empty; the title is cut, one code point at a time from the end, until the whole fits `MERGE_MESSAGE_MAX` UTF-16 units; `None` when even an empty title does not fit.

- [x] **Step 4: Run to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_checks.py --import-mode=prepend -q`
Expected: PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit** (the runner commits: "Add the Azure merge-state, merge-message and merge-strategy rules")

**Depends on:** none

---

### Task 2: The protocol, the pre-merge table and the event rows

**Files:**
- Modify: `agentflow/forge.py:43-60,137,143` (`MergeTimeout`, `MergeState.merge_state` comment, `pr_merge_state` keyword, `merge` docstring)
- Modify: `agentflow/forge_github.py:288` (`GitHubForge.pr_merge_state` gains and ignores `policies`)
- Modify: `agentflow/auto_merge.py:1-6,34-40,76-90` (docstring event list, `Action` docstring, `WAIT_REASONS`, two rows)
- Modify: `agentflow/state.py:1123-1210` (`REQUIRED` rows)
- Modify: `agentflow/tests/azure_ci_stub.py:37`, `agentflow/tests/test_azure_lane.py:175` (doubles gain `*, policies=False`)
- Test: `agentflow/tests/test_auto_merge.py`, `agentflow/tests/test_forge.py`, `agentflow/tests/test_state.py`

**Interfaces:**
- Produces:
  - `class MergeTimeout(HostError): __init__(self, message: str, cancelled: bool)`; attribute `cancelled: bool`.
  - `Forge.pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState`
  - `auto_merge.WAIT_REASONS = ("failing", "pending")`; `pre_merge` returns `Action("wait", "failing")` for `merge_state == "FAILING"` and `Action("wait", "pending")` for `"PENDING"`, after the two `sync` rows and before `BLOCKED`.
  - `state.REQUIRED["auto_merge_waiting"] = ("key", "sha", "reason")`, `["merge_requested"] = ("key", "sha")`, `["merge_cancelled"] = ("key", "sha", "cancelled")`.

- [x] **Step 1: Write the failing tests**

```python
# test_auto_merge.py
def test_pre_merge_wait_rows():
    assert pre_merge(_state(merge_state="FAILING"), True) == Action("wait", "failing")
    assert pre_merge(_state(merge_state="PENDING"), True) == Action("wait", "pending")
    assert WAIT_REASONS == ("failing", "pending")

def test_pre_merge_wait_rows_order():
    assert pre_merge(_state(merge_state="FAILING", mergeable="CONFLICTING"), True).kind == "sync"
    assert pre_merge(_state(merge_state="PENDING"), False) == Action("sync", "base_moved")
    assert pre_merge(_state(merge_state="FAILING", state="MERGED"), True).reason == "closed"

def test_skip_reasons_unchanged():
    assert "failing" not in SKIP_REASONS and "pending" not in SKIP_REASONS

# test_forge.py
def test_merge_timeout_is_a_host_error():
    err = MergeTimeout("late", cancelled=True)
    assert isinstance(err, HostError) and err.cancelled is True and str(err) == "late"

def test_github_pr_merge_state_ignores_policies(monkeypatch):
    # monkeypatch forge_github.pr_merge_state with a (worktree, url) double; GitHubForge().pr_merge_state(wt, url,
    # policies=True) calls it with exactly two positional arguments and returns its state

# test_state.py
@pytest.mark.parametrize("etype, fields", [
    ("auto_merge_waiting", ("key", "sha", "reason")),
    ("merge_requested", ("key", "sha")),
    ("merge_cancelled", ("key", "sha", "cancelled")),
])
def test_a5_required_rows(etype, fields):
    assert state.REQUIRED[etype] == fields
```

(`_state` is the existing `MergeState` builder in `test_auto_merge.py`; if none, build `MergeState("MERGEABLE", ms, "a"*40, "t", 1, "OPEN")` with keyword overrides.)

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py agentflow/tests/test_forge.py agentflow/tests/test_state.py --import-mode=prepend -q`
Expected: FAIL on the new tests only.

- [x] **Step 3: Implement the changes listed under Files**

`MergeTimeout.__init__` calls `super().__init__(message)` and sets `self.cancelled = bool(cancelled)`. `Forge.merge`'s docstring gains C1's sentence. The two test doubles accept and record nothing new (`def pr_merge_state(self, wt, url, *, policies=False)`).

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_lane.py agentflow/tests/test_ci_queue_lane.py --import-mode=prepend -q`
Expected: PASS (every existing case too). Then `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Add MergeTimeout, the policies keyword and the auto-merge wait rows")

**Depends on:** none

---

### Task 3: The fake Azure server completes, withdraws and lists completed pull requests

**Files:**
- Modify: `agentflow/tests/fake_ado.py` (`_POLICY_TYPES`, `ReposState.__init__`, `add_policy`, `_evaluations_of`, `_configuration`, `_search`, `_patch`, `_pulls`'s GET; new `evaluate`, `script_completion`)
- Test: `agentflow/tests/test_fake_ado.py`

**Interfaces:**
- Produces (test-only API the later tasks use):
  - `_POLICY_TYPES["strategy"] = ("fa4e907d-c16b-4a4c-9dfa-4916e5d171ab", "Require a merge strategy")`; a `strategy` evaluation starts `approved`.
  - `add_policy(..., settings: dict | None = None)`: merged into the configuration's `settings` (the configurations list).
  - `ReposState.evaluate(prefix: str, pr_id: int, status: str, *, expired: bool = False) -> None`: sets an evaluation's `status` (a reviewer approval flip, a `rejected` status policy) and, with `expired`, makes its row carry `context.isExpired: true` until the next requeue.
  - `ReposState.publish_rebuilds: bool = False`: publishing starts every build policy's build again (Azure's re-evaluation on publish); `ReposState.publish_expires: bool = False`: publishing marks each build evaluation expired and starts nothing.
  - `ReposState.script_completion(pr_id: int, *, reads: int = 1, end: str | None = "completed", refuse: int | None = None, cancel: int | None = None) -> None`: the next completion `PATCH` of `pr_id` is refused with HTTP `refuse` when set; else the PR stays `active` with `mergeStatus: "queued"` for `reads` GETs, then `end` applies (`completed` → `status: completed`; `conflicts`/`rejectedByPolicy`/`failure` → `mergeStatus` set, still `active`; `None` → queued forever). The cancel `PATCH` answers `cancel` (an HTTP status) when set, else 200 and `mergeStatus: "notSet"`.
  - Defaults with no script: a completion `PATCH` whose `lastMergeSourceCommit.commitId` (case-blind) is not the head → 409; with a blocking non-`approved`, non-`notApplicable` evaluation → 400; else completes after one read.
  - `ReposState.completions: list[dict]`: each completion body as sent.
  - `_search` honours `$top` and `searchCriteria.status=completed`.

- [x] **Step 1: Write the failing tests** in `test_fake_ado.py`

`test_completion_body_recorded_and_completes_after_reads`, `test_completion_wrong_head_is_409`, `test_completion_with_unapproved_blocking_policy_is_400`, `test_completion_scripted_end_words` (parametrized over `conflicts`, `rejectedByPolicy`, `failure`, `None`), `test_cancel_accepted_and_refused`, `test_search_completed_with_top`, `test_strategy_policy_configuration_settings_and_type_id` (asserts the literal GUID above), `test_evaluate_flips_a_reviewer`, `test_publish_rebuilds_and_publish_expires`. Each drives the fake with plain `urllib` requests as the existing `test_fake_ado.py` cases do.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_fake_ado.py --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement the fake's routes** as listed in Interfaces. In `_patch`, a body with `"status": "completed"` goes to a new `_complete(pr_id, sent)`, one with `"status": "active"` and no `completionOptions` to `_cancel(pr_id)`; the existing description/draft/title path is unchanged. The GET of a PR counts down a pending completion before replying.

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command, then `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_ci_run.py agentflow/tests/test_azure_repos_run.py --import-mode=prepend -q` (unchanged behaviour by default). Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Teach the fake Azure server completions, withdrawals and merge-strategy policies")

**Depends on:** none

---

### Task 4: The derived merge state in `forge_azure.py`

**Files:**
- Modify: `agentflow/forge_azure.py:297-299` (`pr_merge_state`), `:540-573` (`_policies`, `_build_result` → `_build_read`), `:575-593` (`policies`, `checks` callers)
- Test: `agentflow/tests/test_forge_azure.py`

**Interfaces:**
- Consumes: `azure_checks.merge_state`, `azure_checks.source_commit`, `azure_checks.policy` (Task 1, A4).
- Produces:
  - `AzureForge.pr_merge_state(self, wt: Path, url: str, *, policies: bool = False) -> MergeState`
  - `AzureForge._build_read(self, conn, token, number: int) -> tuple[str, str | None]` — the `result` word or `UNREAD`, and `azure_checks.source_commit(reply["parameters"])` or `None`.
  - `AzureForge._policies(self, conn, token, remote, pr_id: int, head: str | None = None) -> tuple[list[Policy], frozenset[int]]` — `proven` holds each build id whose source commit equals `head.lower()`; empty when `head` is None.
  - `policies()` and `checks()` take `[0]` of `_policies` and keep their replies.

- [x] **Step 1: Write the failing tests** (fake server, the existing `azure` fixture)

- `test_policies_false_is_one_request`: `pr_merge_state(wt, URL)` sends exactly one `GET` (the PR) and `merge_state == "UNKNOWN"`.
- `test_policies_true_derives_each_word` (parametrized): a passed proven build → `CLEAN`; a `rejected` build → `FAILING`; a `running` build → `PENDING`; a reviewer evaluation → `BLOCKED`; no policies and `mergeStatus: succeeded` → `CLEAN`; `mergeStatus: conflicts` with all passed → `UNKNOWN`.
- `test_policies_true_build_for_other_sha_is_pending` (Review Focus 5): the build's `parameters` name another sha → `PENDING`.
- `test_policies_true_reads_each_build_once`: one `GET build/builds/<id>` per ended build evaluation, none for a running one.
- `test_policies_true_failed_evaluations_read_is_unknown`: `ado.once("GET", <evaluations path>, 500)` → `merge_state == "UNKNOWN"`, no raise.
- `test_policies_true_draft_or_closed_reads_nothing_more`: a draft and a `completed` PR → one request each.
- `test_policies_and_checks_replies_unchanged`: `policies()` and `checks()` give the same values as before for a fixed fake state (assert the exact lists).

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement** as section 1 says. `pr_merge_state(policies=True)`: get the PR and `_merge_state_of` it (`base`, whose `head` is the PR's `lastMergeSourceCommit`); return that unless `state == "OPEN"` and not `draft`; then `try: found, proven = self._policies(conn, token, self._where()[0], pr_id, head)` `except HostError: return dataclasses.replace(base, merge_state="UNKNOWN")`; else `dataclasses.replace(base, merge_state=azure_checks.merge_state(found, proven, base.mergeable))`.

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command plus `agentflow/tests/test_azure_ci_run.py`. Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Derive Azure's merge state from the policy evaluations")

**Depends on:** Task 1, Task 2, Task 3

---

### Task 5: Completing the pull request (`AzureForge.merge`)

**Files:**
- Modify: `agentflow/forge_azure.py` (imports `time` and `auto_merge.MERGE_METHODS`; `merge`; new `_complete_body`, `_await_completion`, `_withdraw`; new fixed texts; `NOT_YET_MERGE` removed from `merge` only — the constant goes in Task 6)
- Test: `agentflow/tests/test_forge_azure.py` (replace `merge`'s line in `test_unbuilt_methods`)

**Interfaces:**
- Consumes: `azure_checks.STRATEGIES`, `azure_checks.merge_message` (Task 1); `forge.MergeTimeout` (Task 2); A3's `_open`, `_read_pr`, `_merge_state_of`, `_commit`.
- Produces:
  - `merge(self, wt, url, sha, method, title, number, trailer) -> None` — returns when Azure says `completed`.
  - `REFUSED_TO_COMPLETE = "Azure Repos refused to complete the pull request: {word}."` (C7), `word` in `conflicts`, `rejectedByPolicy`, `failure`, `abandoned`, `head moved`, `refused`.
  - `MergeTimeout` text: `"The pull request did not complete in time."` (the lane writes the stop text, C7).

- [x] **Step 1: Write the failing tests**

- `test_merge_sends_exactly_the_completion_body` (parametrized `merge`/`squash`/`rebase`): `ado_state.completions[-1] == {"status": "completed", "lastMergeSourceCommit": {"commitId": sha.lower()}, "completionOptions": {"mergeStrategy": STRATEGIES[m], "deleteSourceBranch": False, "bypassPolicy": False, "transitionWorkItems": False, **({"mergeCommitMessage": "t (!7)\n\ntrailer"} if m != "rebase" else {})}}`; no `autoCompleteSetBy` key anywhere.
- `test_merge_refuses_bad_input_before_any_request` (parametrized: method `"octopus"`, sha `"abc"`, number `0`/`True`/`"7"`, title `None`, trailer `3`): `ValueError`, `ado.requests == []`, `token_calls == 0`.
- `test_merge_other_repo_url_sends_nothing`: `HostError(OTHER_REPO_URL)`.
- `test_merge_returns_on_completed` (after 2 queued reads).
- `test_merge_raises_on_each_failure_word` (parametrized `conflicts`, `rejectedByPolicy`, `failure`; plus an `abandoned` status and a moved head): `str(exc) == REFUSED_TO_COMPLETE.format(word=...)`.
- `test_merge_head_compare_is_case_blind` (Review Focus 5): the fake's head upper-cased in replies; merge returns.
- `test_merge_refused_patch_is_host_error` (scripted `refuse=409`): text `…: refused.`
- `test_merge_timeout_withdraws` (parametrized cancel accepted/refused): `end=None`, `ci.poll_s` 0, `ci.timeout_min` 0.001 (or monkeypatch `forge_azure.time.monotonic`): the last request is `PATCH {"status": "active"}` with no `completionOptions`, `MergeTimeout.cancelled` is `True`/`False`.
- `test_merge_poll_read_failures_are_still_queued` (D17): `ado.once` 500, a dropped connection and a 401 on the PR GET after the `PATCH`, then `completed` → returns; reads failing until the end → the cancel and `MergeTimeout`.
- `test_merge_texts_hold_no_token_or_reply`: every raised text is one of the fixed ones; `fake_ado.leaks(str(exc))` is false.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement** section 3 and 4. Validation order: method, sha (`_SHA`), number (positive non-bool `int`), title/trailer (`str`) — all before `_open`. The `PATCH` path is `["git", "repositories", repo_id, "pullrequests", str(pr_id)]`; any `AdoError` → `HostError(REFUSED_TO_COMPLETE.format(word="refused"))`. Poll: `poll = float(self._cfg.ci.get("poll_s", 0) or 0)`, `limit = float(self._cfg.ci["timeout_min"]) * 60`, `start = time.monotonic()` after the accepted `PATCH`; each loop sleeps `poll` then reads (`AdoError` → continue); a reply that fails `_merge_state_of`'s checks raises as today (`AdoError("refused")`). Order of checks per section 3. The withdrawal catches `AdoError` and returns `False`.

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command. Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Complete Azure pull requests pinned to the pushed commit, and withdraw a late completion")

**Depends on:** Task 4

---

### Task 6: Merged pull requests on Azure Repos (`merged_branches`, `branch_merged`)

**Files:**
- Modify: `agentflow/forge_azure.py` (`merged_branches`, `branch_merged`, new `_branch_ok`, new `_completed`; remove `NOT_YET_MERGE`)
- Test: `agentflow/tests/test_forge_azure.py` (delete `test_unbuilt_methods`; drop `NOT_YET_MERGE` from `test_messages_are_the_spec_texts` and assert `not hasattr(forge_azure, "NOT_YET_MERGE")`)

**Interfaces:**
- Produces:
  - `merged_branches(self, wt: Path, limit: int) -> set[str]`; `branch_merged(self, wt: Path, branch: str) -> bool`.
  - `_branch_ok(name: object) -> bool` (module function, pure): `gitops.delete_remote_branch`'s push rule (non-empty, no leading `-`) plus git's ref-format rules as one regex: 1–250 chars of `[A-Za-z0-9._/-]`, no `..`, `//`, `@{`, leading or trailing `/` or `.`, no component starting with `.` or ending with `.lock`. No process runs.
  - Query: `searchCriteria.status=completed`, `searchCriteria.targetRefName=refs/heads/{fork_from}`, `$top=str(min(max(limit, 1), 200))`; `branch_merged` adds `searchCriteria.sourceRefName=refs/heads/{branch}` and `$top=1`. One `ado_http.request` `GET` (one page, no continuation).

- [x] **Step 1: Write the failing tests**

- `test_merged_branches_lists_completed_into_fork_from`: two completed PRs into `main`, one active, one completed into `dev` → `{"a", "b"}`.
- `test_merged_branches_caps_top` (parametrized `limit` 0 → `1`, 5 → `5`, 500 → `200`): the request's `$top`.
- `test_merged_branches_drops_hostile_refs` (Review Focus 4): rows with `refs/heads/../x`, `refs/heads/-x`, `refs/tags/v1`, `7`, `"refs/heads/" + "a" * 10000`, a non-dict row → dropped; a good row kept.
- `test_merged_branches_read_failure_raises` (500, and a `value` that is not a list): `HostError`.
- `test_branch_merged_true_false`; `test_branch_merged_bad_name_sends_nothing` (`"-x"`, `"a..b"`, `""`): `False`, `ado.requests == []`.
- `test_branch_merged_read_failure_raises`.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_azure.py --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement** section 5; `branch_merged` compares the reply's `sourceRefName` with `f"refs/heads/{branch}"` exactly.

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command. Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("List merged Azure pull requests for the conditions")

**Depends on:** Task 5

---

### Task 7: `validate` lets `ci.auto_merge` and `ci.keep_mergeable` in on Azure Repos

**Files:**
- Modify: `agentflow/config.py:3877-3881` (drop the two errors; keep the comment accurate), `agentflow/integrations.py:73-75` (remove `AZURE_AUTO_MERGE`, `AZURE_KEEP_MERGEABLE`)
- Test: `agentflow/tests/test_config.py:4331-4401`

**Interfaces:** none produced; Task 8–10's runs load a pack with `ci.auto_merge: [feature]` on Azure Repos.

- [x] **Step 1: Change the tests first**

Drop `_AZ_MERGE`/`_AZ_KEEP` from `_AZ_TEXTS`; `test_azure_repos_errors_with_github_off` expects no hits; `test_validate_azure_allows_evidence_ci`'s second half asserts `[i for i in owned if i.path in ("ci.auto_merge", "ci.keep_mergeable")] == []`; `test_texts_are_the_spec_texts` asserts `not hasattr(integrations, "AZURE_AUTO_MERGE")` and `not hasattr(integrations, "AZURE_KEEP_MERGEABLE")`. New `test_azure_auto_merge_validates_without_network`: monkeypatch `ado_http.request` and `ado_http.pages` to raise, validate the Azure pack with both keys → no message on either path.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py -k "azure or texts" --import-mode=prepend -q`
Expected: FAIL.

- [x] **Step 3: Remove the two `self.error` calls and the two constants.**

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command, then `bin/agentflow validate` → `0 warnings`. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Accept ci.auto_merge and ci.keep_mergeable on Azure Repos")

**Depends on:** none

---

### Task 8: The auto-merge on Azure Repos in `ci_lane.py`

**Files:**
- Modify: `agentflow/ci_lane.py:616-682` (`_auto_merge`, `_merge_refused`, `_merge_state`; new `_settled_state`, `_wait_guard`)
- Create: `agentflow/tests/test_azure_merge_run.py` (end to end on `fake_ado` with `azure_fixture.setup`, `test_azure_repos_run.to_ship`, `assert_no_leaks`; pack patch `{"ci": {"auto_merge": ["feature"], "merge_method": "squash", ...QUICK's poll and timeout}}`)
- Test: also `agentflow/tests/test_auto_merge.py` (GitHub unchanged)

**Interfaces:**
- Consumes: `pr_merge_state(..., policies=True)` (Task 4), `merge` and `MergeTimeout` (Tasks 2, 5), `pre_merge`'s `wait` rows (Task 2), fake scripts (Task 3).
- Produces:
  - `CILane._merge_state(self, url: str, *, policies: bool = False) -> MergeState` — passes `policies=True` only when `policies and self._on_azure()`; otherwise calls `pr_merge_state(self.worktree, url)` with two arguments.
  - `CILane._settled_state(self, key: str, url: str) -> MergeState | None` — on Azure re-reads every `ci.poll_s` while `state == "OPEN"` and `merge_state == "PENDING"`, up to `ci.timeout_min` (`time.monotonic` from the first read); then `_ci_stop(key, f"CI did not settle within {N} minutes: Azure's policies are still evaluating {sha[:12]}.")` and `None`. On GitHub it is one `_merge_state(url)` read. (Task 9 adds the requeue call inside this loop; Task 8 queues nothing.)
  - Events: `auto_merge_waiting(key, sha, reason)`, `merge_requested(key, url, sha, method)` (Azure only, just before `merge`), `merge_cancelled(key, url, sha, cancelled)`.
  - Stop texts (C7): D8 `blocked`: `f"Azure's policies say a check of {sha[:12]} failed or is still running, but the CI watch finds none."`; `merge_failed` for `MergeTimeout`: `f"{url} did not complete within {N} minutes; the completion was withdrawn."` or `f"{url} did not complete within {N} minutes, and the completion could not be withdrawn: Azure may still complete it."`; any other `HostError` keeps today's text.

- [x] **Step 1: Write the failing end-to-end tests** in `test_azure_merge_run.py` (one per acceptance criterion, spec Testing strategy)

1. `test_completes_after_policies_approve_for_pushed_sha`: `publish_rebuilds = True`; after `mark_ready` the run sees `PENDING`, then completes: `merge_requested` before `pr_merged`, `completions[-1]["lastMergeSourceCommit"]["commitId"] == pushed(run)`, the PR `completed`, the branch gone from the bare origin, no `auto_merge_waiting`.
2. `test_person_pushes_after_state_read`: wrap `AzureForge.merge` so it first pushes a new commit to the run's branch on the bare origin (the fake reads a live PR's head from it), then calls the real `merge`; the fake's default 409 for a stale `lastMergeSourceCommit` refuses it → `auto_merge_refused` and `auto_merge_skipped` `head_moved`, PR `active`, step `done`.
3. `test_rejected_reevaluation_fix_round_then_merge`: `publish_rebuilds`, results `("succeeded", "failed", "succeeded")` → `auto_merge_waiting` `failing`, a `ci_round` `fix`, then `pr_merged` for the fix's sha.
4. `test_unapproved_reviewer_is_blocked_skip`: a `reviewer` policy → `auto_merge_skipped` `blocked`, `completions == []`.
5. `test_rejected_by_policy_after_patch_is_merge_failed`: `script_completion(end="rejectedByPolicy")` → stop `merge_failed`, text contains `rejectedByPolicy`.
6. `test_never_completes_withdraws_then_approve_merges`: `end=None` → `merge_cancelled` `cancelled: True`, stop `merge_failed` with the withdrawn text; the fake then completes the PR; `approve` → `auto_merge_skipped` `closed`/`MERGED`, `auto_merge.merged_here(events)` true, claim released.
7. `test_loop_guard_stops_blocked`: a `status` policy whose evaluation the test sets `rejected` (no posted status, so the watch passes) → one `auto_merge_waiting` `failing`, then stop `blocked` with the D8 text and no second `auto_merge_waiting`; after an approve one more `auto_merge_waiting` is allowed.
8. `test_resume_after_completion_counts_as_merged` (Review Focus 2): wrap `AzureForge.merge` to send the real completion `PATCH` and then end the runner the way the suite's other crash-and-resume tests do (no `HostError`, so `_merge_refused` does not run); remove the wrap, let the fake complete the PR and resume → `auto_merge_skipped` `closed`/`MERGED`, `merged_here` true, exactly one completion `PATCH` in `completions`.
9. `test_pending_past_timeout_is_ci_failed`: a build that never ends after publish → stop `ci_failed` with the C7 text.

Each ends with `assert_no_leaks(flow_repo, ado)`. Add to `test_auto_merge.py`: `test_github_run_events_unchanged_by_a5` — a GitHub auto-merge run's event types contain none of `auto_merge_waiting`, `merge_requested`, `merge_cancelled`, and the `pr_merge_state` double is called with exactly `(wt, url)`.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_merge_run.py --import-mode=prepend -q`
Expected: FAIL (the run stops on today's `merge` or skips `unknown`).

- [x] **Step 3: Implement C5** as sections 2–4 say. `_auto_merge` reads `state = self._settled_state(key, url)` (`None` → `"stopped"`) inside the existing `HostError` handler; after `pre_merge`, the `closed` skip and the head check as today, a `wait` action runs `_wait_guard(key, sha)` (events since the last `hitl_approved` of `key`: the latest `auto_merge_waiting` with this `sha` and no later `ci_round` of `key` → the D8 `blocked` stop, `"stopped"`), else records `auto_merge_waiting` and returns `"wait"`. `merge_requested` is emitted only when `self._on_azure()`. `_merge_refused` checks `isinstance(error, MergeTimeout)` first and emits `merge_cancelled`, then the existing head re-read; the `merge_failed` text follows C7.

- [x] **Step 4: Run to verify they pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_merge_run.py agentflow/tests/test_auto_merge.py agentflow/tests/test_azure_ci_run.py agentflow/tests/test_pr_sync.py --import-mode=prepend -q`
Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Complete Azure pull requests for auto-merge lanes once their policies pass")

**Depends on:** Task 2, Task 3, Task 4, Task 5, Task 7

---

### Task 9: Requeue an expired build after publish for an auto-merge lane (D14)

**Files:**
- Modify: `agentflow/ci_queue_lane.py:36-52,85-107` (`queue_builds` filter; new `requeue_expired`)
- Modify: `agentflow/ci_lane.py` (`_settled_state` calls `self.requeue_expired(key, url, sha)` after each `PENDING` read)
- Test: `agentflow/tests/test_azure_merge_run.py`, `agentflow/tests/test_ci_queue_lane.py`

**Interfaces:**
- Consumes: `azure_checks.to_queue`, `QUEUE_MAX`; `CIQueueLane._queued_for`; `Forge.policies`, `Forge.requeue`.
- Produces:
  - `CIQueueLane.requeue_expired(self, key: str, url: str, sha: str) -> None` — never raises `HostError` and never stops: `listed = host.policies(...)` (a `HostError` returns), `due = [p for p in to_queue(listed or [], self._queued_for(key, sha), sha) if p.expired and p.blocking]`; each `queued` → `ci_queued(key, sha, evaluation, name, why="expired")`; each `refused` → `ci_queue_refused(key, sha, evaluation, name, status, ready=True)` and no `_publish`; a `retry` records nothing; a `HostError` from `requeue` returns (the next state read fails the same way and is `_auto_merge`'s `unknown` skip).
  - `queue_builds`'s refusal list excludes events with `ready` (as it excludes `early`).

- [x] **Step 1: Write the failing tests**

In `test_azure_merge_run.py`:
- `test_expired_after_publish_requeued_then_merged`: `publish_expires = True` → `ci_queued` `why: expired` for the pushed sha, at most `QUEUE_MAX` per sha (`evaluate(..., expired=True)` again after each requeue makes the cap bite: exactly `QUEUE_MAX` `ci_queued` events for the pushed sha in all — the draft's own `why: draft` one counts, since `_queued_for` reads every key — then the `ci_failed` timeout stop), and with one requeue that builds → `pr_merged`.
- `test_lane_not_in_auto_merge_queues_nothing_after_publish`: `ci.auto_merge: []` → no `ci_queued` after `pr_marked_ready`.
- `test_refused_requeue_after_ready_is_not_wip` (Review Focus 3): `refuse(prefix, 403)` after publish → `ci_queue_refused` with `ready: True`, no `ci_wip_published`, no `[WIP]` title in any `PATCH`, and a later `wait` re-entering the watch does not publish.

In `test_ci_queue_lane.py` (stub forge): `test_queue_builds_ignores_ready_refusals`.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_merge_run.py agentflow/tests/test_ci_queue_lane.py --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement** the Interfaces above. The `ready: True` field is the one addition to the existing `ci_queue_refused` event (its `REQUIRED` row is unchanged); it is what keeps `queue_builds` from treating a post-publish refusal as the draft's `[WIP]` fallback.

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command plus `agentflow/tests/test_azure_ci_run.py` (A4's draft queueing unchanged). Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Requeue an expired build after publish for an Azure auto-merge lane")

**Depends on:** Task 8

---

### Task 10: `sync-prs`, the worktree cleanup and the conditions on Azure Repos

**Files:**
- Create: `agentflow/tests/test_azure_pr_sync_run.py`
- (No engine change expected, spec D11; a failure here that needs one is fixed in the module it names and stated in the commit.)

**Interfaces:**
- Consumes: Tasks 3, 4, 6, 7; `pr_sync_run.run_pass(cfg, repo)`, `worktree_cleanup_run.sweep(cfg, repo, now)`, `run_control.archive`, `conditions` `modules_done`/`branch_merged`.

- [x] **Step 1: Write the tests**

- `test_sync_prs_syncs_conflicting_ready_azure_pr`: a finished Azure run (`ci.keep_mergeable: [feature]`) whose ready PR the fake marks `mergeStatus: conflicts` → one `pr_sync` record that syncs, pushes and watches the build Azure starts; no `ci_queued` (A4 D7).
- `test_sync_prs_skips_draft_moved_head_unknown` (parametrized): `draft`, `head_moved`, `UNKNOWN` verdict rows, no record.
- `test_cleanup_removes_tree_of_completed_azure_pr`: the fake completes the PR → `sweep` removes the tree (`worktree_removed`); a second run via `archive`; an `active` PR → `worktree_kept`.
- `test_conditions_read_completed_azure_prs`: `modules_done` true for a dependency whose branch has a completed PR into `main`, false otherwise; `branch_merged` likewise.
- Each ends with `assert_no_leaks`.

- [x] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_azure_pr_sync_run.py --import-mode=prepend -q`
Expected: PASS (D11). If one fails, fix the engine module it names, rerun, and run that module's own test file too.

- [x] **Step 3: Lint** `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 4: Commit** ("Test sync-prs, the worktree cleanup and the merged conditions on Azure Repos")

**Depends on:** Task 6, Task 7

---

### Task 11: `doctor`'s `ado merge method` row

**Files:**
- Modify: `agentflow/doctor.py:402-517` (`_ado_checks`, `_ado_ci_row`; new `_ado_configs`, `_ado_merge_row`, `_MERGE_NAME = "ado merge method"`)
- Test: `agentflow/tests/test_doctor.py` (beside the `ado ci` tests, ~line 1139)

**Interfaces:**
- Consumes: `azure_checks.MERGE_STRATEGY_TYPE`, `allowed_methods` (Task 1); `auto_merge.method`; `fake_ado` `strategy` policies (Task 3).
- Produces:
  - `_ado_configs(conn, token, remote) -> tuple[str | None, list[object]]` — the repository GUID and the `policy/configurations` list, read once when either row is due; raises `AdoError`.
  - `_ado_ci_row(cfg, conn, token, guid, configs) -> Check | None` (the definition reads stay inside it).
  - `_ado_merge_row(cfg, guid, configs) -> Check | None` — pure over the reply; absent unless the forge is `azure_repos` and `ci.auto_merge` is non-empty. A policy counts when `isEnabled is True`, `isBlocking is True`, `type.id.lower() == MERGE_STRATEGY_TYPE`, and a scope with `repositoryId` in `(guid, None)` and a `refName` equal to `refs/heads/{fork_from}` (`matchKind` `exact`, case-blind, or missing) or a prefix of it (`matchKind` `prefix`).
  - Texts (section 7): `ok` `f"no merge strategy policy on {fork_from}: every method is allowed"` or `f"{name} allows {method}"`; `warn` `f"{name} on {fork_from} allows only {', '.join(sorted(allowed)) or 'none'}, so completing with ci.merge_method {method} would be refused"`, fix `f"set ci.merge_method to one of them, or allow {method} in the branch policy"`; a policy whose `allowed_methods` is `None` → `warn` `f"{name} on {fork_from} could not be read"`; a failed read → `_ado_refusal(_MERGE_NAME, exc)`. `name` is `ci_evidence._text(settings.get("displayName")) or _text(type.displayName) or "Require a merge strategy"`.

- [x] **Step 1: Write the failing tests**

`test_ado_merge_row_ok_without_policy`, `test_ado_merge_row_ok_when_allowed`, `test_ado_merge_row_warns_naming_policy_and_methods`, `test_ado_merge_row_ignores_other_branch_repo_disabled_nonblocking` (parametrized), `test_ado_merge_row_prefix_scope_matches`, `test_ado_merge_row_absent_without_auto_merge`, `test_ado_merge_row_failed_read_warns`, `test_ado_merge_row_cleans_hostile_name` (a name with `\x1b[31m` and a newline), `test_ado_rows_share_one_configurations_read` (with `verify.evidence: ci` and `ci.auto_merge` both set, exactly one `GET policy/configurations`), and the existing `ado ci` tests unchanged.

- [x] **Step 2: Run to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py -k ado --import-mode=prepend -q`
Expected: FAIL on the new tests.

- [x] **Step 3: Implement** the Interfaces above; `_ado_checks` calls `_ado_configs` only when at least one of the two rows is due, and on `AdoError` appends `_ado_refusal(name, exc)` for each due row.

- [x] **Step 4: Run to verify they pass**

Run: the Step 2 command. Expected: PASS. `uvx ruff@0.17.4 check .`.

- [x] **Step 5: Commit** ("Warn in doctor when Azure's merge strategy policy forbids ci.merge_method")

**Depends on:** Task 1, Task 3

---

### Task 12: Docs, changelog and version

**Files:**
- Modify: `CHANGELOG.md` (`Added` under `[Unreleased]`, then the release rename), `pyproject.toml:7`, `agentflow/pack.py:27` (`3.67`), `CLAUDE.md` (host-seams paragraph: A5's merge, the derived merge state, the two keys no longer refused on Azure), `ARCHITECTURES.md` (the forge row), `docs/agentflow-playbook.md` §8 (auto-merge and `sync-prs` on Azure Repos, `FAILING`/`PENDING`, the withdrawal) and §12 (`merge_failed` on Azure), `docs/specs/agentflow-azure-devops-proposal.md` (Rollout row A5 shipped; D13 in §3)
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

- [x] **Step 1: Edit the docs and bump** to `3.67` (past `main` if it moved), renaming `## [Unreleased]` to `## [3.67] - <date>` with a fresh `## [Unreleased]` above.

- [x] **Step 2: Verify**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q` → PASS; `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 3: Commit** ("Document Azure Repos auto-merge and release 3.67")

**Depends on:** Task 8, Task 9, Task 10, Task 11

---

## Before the PR

`uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q` (the runner's verify gate), and `git diff --stat main -- agentflow/tests/fixtures/explain` is empty.
