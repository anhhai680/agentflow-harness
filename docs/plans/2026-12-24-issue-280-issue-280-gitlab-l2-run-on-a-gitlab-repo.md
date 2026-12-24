# Issue 280 (GitLab L2): run on a GitLab repository — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow run feature …` on a connected GitLab repository ends with a merge request (MR) that is ready for review, on `gitlab.com` and on a self-managed host.

**Architecture:** `forge_gitlab.py` is a `forge.Forge` for both GitLab switches. It talks to GitLab only through `gitlab_http.py`, which refuses any text that `gitlab_text.py` didn't escape. Git gets its token from `git_auth.env_for`, as on GitHub Enterprise. What later slices build (CI, merging, issues) answers with a fixed line, and never with `gh` or a made-up result.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-280.md`. Contracts C1–C8 are the interface to build, and the texts in C4, C6 and C8 are copied exactly. Each task names the sections it implements; read those first.

**Security:** this is the first slice that writes to GitLab, and it handles tokens. Build and review every task with `security-and-hardening`, and review the whole change with the `security-auditor` agent. The pack's security overlay doesn't list these paths yet (spec D4), so nothing triggers that by itself.

## Global Constraints

- Decide "off" before importing `forge_gitlab`, `tracker_gitlab`, `gitlab_auth` or `gitlab_http`, and import them only inside functions of the modules that need them, except from one GitLab module to another.
- GitHub, GitHub Enterprise and Azure behaviour stays as it is. New parameters come last and have a default.
- Every description, note and title goes through `gitlab_text` as the last step before `gitlab_http.send`.
- URLs are built from `origin` and an integer `iid`, never copied from a reply. A URL handed in is checked before a token is read.
- A token is never in argv, a message, a `repr`, an event, or a file other than its own. Never follow a redirect or turn certificate checks off.
- Never return a made-up result for something L3–L5 build. Never set auto-merge or call GitLab's rebase.
- `forge.py` and `tracker.py` import `integrations` only inside `for_repo`. `integrations_run.py` imports no host module.
- No `.py` file over 1,000 lines may grow and none may cross 1,000, tests included. Over the limit here: `feature_lane.py` (1971), `state.py` (1571), `pipeline.py` (1347), `test_git_auth.py`, `test_conditions.py`, `test_state.py`, `test_feature_lane.py`, `test_doctor.py`. Near it: `ci_lane.py` (991), `test_pr_sync.py` (999). Check with `git diff --numstat 97aa470f`.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`. No new `# noqa`, `# type: ignore` or `# pragma: no cover`, no new dependency, no new config key.
- Test tokens are obviously fake, with no real token prefix. No test reaches a real host.
- Never run the full suite. Never commit: the runner does. Each task ends with its own tests, `uvx ruff@0.17.4 check .` (`All checks passed!`) and the `portability` gate:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
- That gate fails for a module nothing imports, so each new module lands with its first importer.
- Line numbers are those of `97aa470f`.

## Review Focus

1. **`origin` written differently from the MR's URL:** upper-case letters, a trailing slash, no `.git`, or SSH. The run must recognise its own MR at every later step. (Task 4)
2. **A token that is replaced during a run.** After a 401 the next try reads the source again, so the person fixes the token and approves, without restarting the runner. (Task 4)
3. **A person closes the MR, the run stops, and they reopen it.** Approving the stop marks it ready, and `ci_not_watched` is still recorded once for that commit. (Task 7)
4. **The user file is broken when a claim is released or pushed.** The release is owed, and nothing is pushed: no claim reaches GitLab without `ci.skip`. (Tasks 8 and 9)
5. **A description that isn't plain ASCII.** Accents, emoji and CRLF line ends arrive at the server unchanged. (Task 1)

## File Structure

**New modules** (`agentflow/`):

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `gitlab_text.py` (pure) | Makes text safe to send: no line starts a quick action, a title is one line | C1 | `gitlab_http.py` for the type, `forge_gitlab.py` |
| `gitlab_checks.py` (pure) | Turns an MR reply into the engine's merge words | C3 | `forge_gitlab.py` |
| `forge_gitlab.py` (actor) | The forge of a GitLab repository | C4 | `forge.for_repo`, inside the function |
| `tracker_gitlab.py` | The tracker until L5; calls nothing | C5 | `tracker.for_repo`, inside the function |
| `ci_unwatched_lane.py` | The `ci` step on a host whose CI isn't read | mixin `CIUnwatchedLane._ci_unwatched(key, url) -> Outcome` | `ci_lane.py` |
| `pr_ci_lines.py` (pure) | The CI section of a PR's description | `ci_lines(events) -> list[str]` (C7) | `feature_lane.py` |

`CILane` inherits `CIUnwatchedLane`, so `lanes.py` doesn't change.

**Changed modules:**

| File | Change | Task |
|---|---|---|
| `gitlab_http.py` | `send` | 1 |
| `git_auth.py`, `gitlab_auth.py` | the GitLab header, its redaction and its error line; `source_name`; `host_facts` | 2, 6 |
| `config_validate_gitlab.py` | five errors | 3 |
| `forge.py`, `tracker.py` | `for_repo` returns the GitLab forge and tracker | 4, 5 |
| `integrations.py` | C6's texts; `GITLAB_NOT_AVAILABLE` goes | 4, 6 |
| `integrations_run.py` | `tracker_unbuilt`, `start_line(params)`, `gitlab_off`, owed writes | 5, 6, 8 |
| `issue_status.py`, `finding_issue_lane.py` | skip writes on an unbuilt tracker | 5 |
| `state.py`, `pipeline.py`, `doctor_integrations.py` | host facts, the start check, the `integrations` row | 6 |
| `ci_lane.py`, `feature_lane.py` | the GitLab branch of the `ci` step | 7 |
| `config_trust.py`, `host_lane.py`, `claim_sync.py` | a moved `origin`, holds, owed releases | 8 |
| `claims.py`, `conditions.py`, `pr_sync_run.py`, `worktree_cleanup_run.py`, `flow_control.py`, `pipeline.py` | the other commands | 9 |
| `doctor_gitlab.py` | the seventh row | 10 |

`flow_control.py` isn't in the spec's list of edited files. It prints the dry run's `finish` line, which Design §9 changes. No interface changes with it.

**New tests** (`agentflow/tests/`): the six files of the spec's Design §11, plus `test_gitlab_changes.py` (Task 8), `test_gitlab_commands.py` (Task 9) and the helper `gitlab_fixture.py` (Task 7). The extra files keep parallel tasks from sharing one.

---

### Task 1: Escaped text and the one call that writes

**Depends on:** none
**Parallel group:** A

**Spec:** C1, C2, Design §2.

**Files:**
- Create: `agentflow/gitlab_text.py`, `agentflow/tests/test_gitlab_text.py`
- Modify: `agentflow/gitlab_http.py`, `agentflow/tests/fake_gitlab.py`, `agentflow/tests/test_gitlab_http.py`, `agentflow/tests/test_doctor_gitlab.py:226,336`

**Interfaces:**
- Consumes: `gitlab_http._call`, `host_http.exchange`.
- Produces: C1 (`Safe`, `TITLE_MAX`, `DRAFT_PREFIX`, `safe`, `title`, `strip_draft`) and C2 (`PLAIN_FIELDS`, `send`). In the fake, each entry of `FakeGitLab.requests` gains `body`: the parsed JSON, or None.

- [x] **Step 1: Write the failing text tests** in `test_gitlab_text.py`

```python
@pytest.mark.parametrize("text, wanted", [
    ("/merge", "\\/merge"), ("  \t/merge", "  \t\\/merge"), ("a\r\n/merge", "a\r\n\\/merge"), ("a\r/merge", "a\r\\/merge"),
    ("a\u2028/merge", "a\u2028\\/merge"), ("\u200b\ufeff/merge", "\u200b\ufeff\\/merge"),
    ("```\n/merge\n```", "```\n\\/merge\n```"), ("/usr/bin", "\\/usr/bin"),
    ("/\x00merge", "\\/merge"), ("\x0b/merge", "\\/merge"),   # controls go first, then the lines are looked at
    ("a /merge", "a /merge"), ("/ merge", "/ merge"), ("//merge", "//merge"), ("/1", "/1"), ("", ""),
])
def test_safe(text, wanted):
    assert gitlab_text.safe(text) == wanted
    assert gitlab_text.safe(gitlab_text.safe(text)) == wanted and type(gitlab_text.safe(text)) is gitlab_text.Safe

@pytest.mark.parametrize("text, draft, wanted", [
    ("Add x", True, "Draft: Add x"), ("Add x", False, "Add x"), ("draft: [Draft] (DRAFT)  Add x", True, "Draft: Add x"),
    ("Draft: Add x", False, "Add x"), ("Add\r\n/merge\u2028y", False, "Add /merge y"), ("/merge", True, "Draft: \\/merge"),
    ("Draft: /merge", False, "\\/merge"), ("a\x00b\x85c", False, "ab c"), ("Draft:", False, ""),
])
def test_title(text, draft, wanted): ...

def test_a_title_is_cut_with_its_prefix():
    assert gitlab_text.title("x" * 300, draft=True) == "Draft: " + "x" * 248
```

Also:
- `test_every_separator_starts_a_line`: for each separator of `str.splitlines` that isn't a removed control (`\n`, `\r`, `\r\n`, `\u2028`, `\u2029`), `safe(f"a{sep}/merge") == f"a{sep}\\/merge"`.
- `test_nothing_raises`: the three functions accept lone surrogates, NUL and a 1 MB string of `/a\n`.
- `test_a_slice_or_join_is_a_plain_str`: `type(safe("ab")[:1]) is str`, and the same for `"".join`, `+` and an f-string.
- `test_only_the_text_module_creates_safe_text`: an `ast` scan of the engine's modules. Only `gitlab_text.py` calls `Safe(...)` or subclasses it, and the modules that use `gitlab_http.send` are a subset of `{"forge_gitlab.py"}`. The scan must also see `from agentflow.gitlab_http import send` and `from agentflow.gitlab_text import Safe`; prove that on two source strings.

- [x] **Step 2: Write the failing client tests** in `test_gitlab_http.py`. Replace `test_there_is_no_way_to_write` with `test_send_is_the_only_way_to_write` (the same names stay absent, `send` exists).

```python
MRS = ["projects", "fabrikam/platform", "merge_requests"]

def test_send(fake):          # POST and PUT: method, path, body and token are recorded; the parsed reply comes back
def test_send_returns_none_for_an_empty_reply(fake):
def test_send_keeps_the_text(fake):   # safe("é 🎉\r\nb") and a plain "flow/é" as source_branch arrive unchanged

@pytest.mark.parametrize("value", ["raw", None, 1.5, {"a": 1}, ["x"], b"x"])
def test_send_refuses_other_values_before_any_request(fake, value):
    with pytest.raises(ValueError) as caught:
        gitlab_http.send(CONN, SENTINEL, "POST", MRS, {"description": value})
    assert "description" in str(caught.value) and repr(value) not in str(caught.value) and fake.requests == []
```

Also: a plain `source_branch` and `target_branch` are accepted, `bool` and `int` are accepted; `GET`, `DELETE` and `post` are a `ValueError` with no request; a 429 with `Retry-After` is sent again once with the same body; a 500 and a network fault are sent once only; a 409 is `conflict`; a redirect is never followed.

- [x] **Step 3: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_text.py agentflow/tests/test_gitlab_http.py --import-mode=prepend -q`
Expected: FAIL (`gitlab_text` can't be imported)

- [x] **Step 4: Implement `gitlab_text.py`** as in C1. `safe` removes `Cc` characters other than tab, LF and CR, then walks `str.splitlines(keepends=True)`. Look the characters up with `unicodedata.category`; don't write a list of them.

- [x] **Step 5: Implement `send`** with C2's signature. Give `_call` two keyword parameters, `method: str = "GET"` and `data: bytes | None = None`, and set `Content-Type: application/json` only with `data`. All checks run before `_call`. Update the docstring that says nothing here writes. The fake reads the request's body by its `Content-Length`.

- [x] **Step 6: Run them again.** The command of Step 3, then the constraint checks. Expected: PASS

---

### Task 2: Git sends the token of a GitLab connection

**Depends on:** none
**Parallel group:** A

**Spec:** C7 (git), Design §4.

**Files:**
- Modify: `agentflow/git_auth.py:83-382`, `agentflow/gitlab_auth.py`
- Create: `agentflow/tests/test_git_auth_gitlab.py`
- Test: `agentflow/tests/test_gitlab_auth.py`, `agentflow/tests/test_host_seams.py:353-363`

**Interfaces:**
- Consumes: `integrations_run._origin_url`, `enterprise_hosts()`, `gitlab_hosts()`; `integrations_gitlab`'s parsing and matching.
- Produces: `git_auth.gitlab_source(repo: Path) -> str | None`; `gitlab_auth.SOURCE_NAMES`, `gitlab_auth.source_name(source: str) -> str`; `git_auth.GITLAB_REJECTED_LINE`; the seam `AGENTFLOW_GITLAB_GIT_BASE`. For later tests: `test_git_auth_gitlab.write_gitlab_user(kind="gitlab", *, enabled=True, token="env:MY_GL", git_auth="token", path="fabrikam", hostname="gitlab.contoso.com", github=True)`, with `GL_SENTINEL` and `ORIGINS: dict[str, str]` (one HTTPS URL per kind).

- [x] **Step 1: Write the failing tests** in `test_git_auth_gitlab.py`, in the form of `test_git_auth_ghe.py`, each for both kinds where it applies

```python
def test_env_for_gives_the_three_variables(kind, origin):
    header = base64.b64encode(f"oauth2:{GL_SENTINEL}".encode()).decode()
    assert git_auth.env_for(REPO) == {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_VALUE_0": f"Authorization: Basic {header}",
                                      "GIT_CONFIG_KEY_0": f"http.https://{HOSTNAMES[kind]}/.extraheader"}
```

- `test_env_for_is_empty_and_reads_no_token`, for: the switch off, an SSH `origin`, an `http` one, `git_auth: credential_manager`, and **a repository in `fabrikam-labs` with a connection for `fabrikam`**.
- `test_env_for_with_every_other_switch_off` (today's early return at :94 must not hide GitLab).
- `test_env_for_appends_after_existing_git_config`, `…_token_failure_is_loud` (a `GitError` with the source's fix, without the token), `…_unreadable_user_file`, `…_never_writes_os_environ`.
- `test_the_seam`: `AGENTFLOW_GITLAB_GIT_BASE` counts only with `AGENTFLOW_TESTING=1` and the exact loopback form.
- `test_redact`: the token, `oauth2:<token>` and its base64 with and without padding become `[redacted]`, and `ado_http` isn't loaded (in a subprocess).
- `test_explain_names_the_row_and_drops_the_cache`: the line stands in front of git's text, `gitlab_auth.drop_cached` was called, and nothing changes for another host's header, for other text, or with a broken user file.
- `test_gitlab_source`: `keychain`, `file`, `env` for `env:MY_GL`, `credential_manager`, and None for each empty case above and a broken user file. It never reads a token.
- `test_a_token_reaches_a_remote_that_requires_it` and `test_a_wrong_token_is_explained_and_redacted`, on the `Served` HTTP remote as in `test_git_auth_ghe.py:320-390`.
- `test_nothing_of_gitlab_loads_when_off` (subprocess: neither `gitlab_auth` nor `gitlab_http` in `sys.modules`).

In `test_gitlab_auth.py`: `test_source_name`. In `test_host_seams.py`: rename the test to `test_only_these_modules_import_the_gitlab_client`, expecting `{"doctor_gitlab.py", "git_auth.py"}`.

- [x] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth_gitlab.py agentflow/tests/test_gitlab_auth.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: FAIL

- [x] **Step 3: Implement.** Follow the four GitHub Enterprise functions beside it. `_header_env` gets a last parameter `user: str = _GITHUB_USER`, and GitLab passes `"oauth2:"`. In `redact`, the plain branch at :285 accepts either user prefix. `explain` asks the GitHub Enterprise helper, then a GitLab one, then GitHub's; each returns None when the header isn't its own.

```python
GITLAB_REJECTED_LINE = (
    "GitLab ({who}) refused the token the runner sent; see the `gitlab token` row of `agentflow doctor`. "
    "No other source was tried."
)
```

- [x] **Step 4: Run them again**, with `agentflow/tests/test_git_auth.py agentflow/tests/test_git_auth_ghe.py` added. Expected: PASS

---

### Task 3: `validate` refuses what later slices build

**Depends on:** none
**Parallel group:** A

**Spec:** C8, D2, D3, D7.

**Files:**
- Modify: `agentflow/config_validate_gitlab.py`
- Test: `agentflow/tests/test_validate_gitlab.py`

**Interfaces:**
- Consumes: `self.error(path, message)`, `cfg.hosts.forge`, `work_source.kind(cfg)`.
- Produces: the method `gitlab_later()`, called by `gitlab()` right after `gitlab_vuln()`.

- [x] **Step 1: Write the failing tests**

```python
LATER = [("autonomy.residual_findings", {"autonomy": {"residual_findings": "issue"}}, "must be human or carry on …"), ...]
# the five rows of C8, each with the smallest pack patch that causes it and its whole message, copied from the spec

@pytest.mark.parametrize("path, patch, message", LATER)
@pytest.mark.parametrize("on", [True, False])
@pytest.mark.parametrize("kind", KINDS)
def test_what_a_later_slice_builds_is_an_error(flow_repo, kind, on, path, patch, message): ...

def test_the_same_settings_are_fine_on_github(flow_repo, path, patch, message): ...
def test_the_default_residual_findings_is_an_error(flow_repo): ...       # the key isn't in the pack
def test_a_gitlab_pack_with_the_two_lines_is_clean(flow_repo): ...       # carry + claim_ref: branch: no error of the five
def test_the_claim_rule_needs_claims_on_a_backlog_pack(flow_repo): ...   # claims off, or another work source: no error
```

- [x] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_validate_gitlab.py --import-mode=prepend -q`. Expected: FAIL

- [x] **Step 3: Implement `gitlab_later`.** It returns at once unless `cfg.hosts.forge in integrations.GITLAB_KINDS`, and it doesn't look at the switch. Each message is one module constant. The claim rule has the condition of `config_validate_hosts.py:558`.

- [x] **Step 4: Run them again**, with `agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_config_edit.py` added. Expected: PASS

---

### Task 4: The forge

**Depends on:** Task 1, Task 2

**Spec:** C3, C4, C6 (texts), Design §1 and §3.

**Files:**
- Create: `agentflow/gitlab_checks.py`, `agentflow/forge_gitlab.py`, `agentflow/tests/test_gitlab_checks.py`, `agentflow/tests/test_forge_gitlab.py`
- Modify: `agentflow/forge.py:245-248`, `agentflow/integrations.py:84`
- Test: `agentflow/tests/fake_gitlab.py`, `agentflow/tests/test_host_seams.py`, `agentflow/tests/test_gitlab_text.py`, `agentflow/tests/test_integrations_run_gitlab.py:241`

**Interfaces:**
- Consumes: Task 1's `safe`, `title`, `strip_draft`, `send`; `gitlab_http.get`, `pages`; `gitlab_auth.token`, `drop_cached`; `integrations_run.gitlab_connection_for(repo, cfg)`.
- Produces: `forge_gitlab.forge_for(repo: Path, cfg: Config) -> GitLabForge` and C4's four constants; `gitlab_checks.merge_state(mr) -> tuple[str, str]`; C6's seven constants in `integrations.py` (`GITLAB_NOT_AVAILABLE` stays until Task 6). For later tests:

```python
class FakeGitLab:
    mrs: list[dict]      # the MR store: iid, title, description, draft, state, source_branch, target_branch, author, sha, notes, …
    def serve(self, project: str, *, user_id: int = 7, project_id: int = 11) -> None: ...
```

`serve` makes the fake answer C4's request table for one project (`fabrikam/platform/api`). A scripted `reply` still wins. A create for a branch pair that already has an open MR is a 409. A `title` sets `draft` by its prefix. `detailed_merge_status` is `draft_status` for a draft, else `mergeable`.

- [x] **Step 1: Write the failing merge-state tests** in `test_gitlab_checks.py`: every row of Design §3's table, each `head_pipeline.status` of `ci_must_pass`, and `has_conflicts: True` with each status (always `("CONFLICTING", "DIRTY")`). Only the value `True` is a conflict. `{}`, `None`, a number or a list in any field, and an unknown status give `("UNKNOWN", "UNKNOWN")`, and nothing raises.

- [x] **Step 2: Write the failing forge tests** in `test_forge_gitlab.py`, for both kinds, with `integrations_run._origin_url` patched to a nested subgroup

*Opening and taking over:*
- `test_create`: one `POST` to `/api/v4/projects/fabrikam%2Fplatform%2Fapi/merge_requests`, whose body has exactly the five keys of C4, `Draft: ` once, `remove_source_branch: False`, and a description where `/merge` is escaped. The URL is built from `origin`, although the reply's `web_url` names another host. `work_item="5"` changes nothing.
- `test_an_unusable_create_reply_is_refused`: `iid` missing, `0`, `-1`, `True`, `"7"`; `draft` false or missing; a list.
- `test_an_earlier_draft_is_taken_over`: after a 409 the same MR's URL comes back, its description is the current one, and there is still one MR.
- `test_the_conflict_stands`: two open MRs, none, another author, a fork (`source_project_id` differs), not a draft, a 500 while listing, a 401 on `GET user`, an entry with `iid: True`. Each raises the original `conflict`, and nothing is written.

*Marking ready:*
- `test_mark_ready`: the title a person edited is kept without its prefix, and escaped.
- `test_mark_ready_writes_nothing_when_it_is_not_a_draft`.
- `test_mark_ready_refuses_an_mr_that_is_not_open`: `closed`, `merged`, `locked`, draft or not: `HostError(MR_NOT_OPEN)` and no `PUT`.
- `test_a_reply_that_is_still_a_draft_is_an_error`.

*Reading:*
- `test_merge_state`: all fields of `MergeState`, the title without a draft prefix; `opened` and `locked` are `OPEN`. Refused: another `state`, a `sha` that isn't 40 hex characters, another MR's `iid`, a `title` that is null.
- `test_mergeable_never_raises`; `test_pr_head`, with `""` for a missing `sha`.
- `test_comment_is_escaped` and `test_update_pr_body_is_escaped`.

*What isn't built, and what is refused:*
- `test_later_slices`: each method of C4's lower rows raises its exact text; `checks_at` is `CommitChecks(None, None)`, `job_of` and `policies` are None, `body_thread` is `""`. No request is sent.
- `test_errors_before_a_token_is_read`, in C4's order: an `origin` on GitHub, no connection (**`fabrikam` for a repository in `fabrikam-labs`**), then another project's URL, another host's, and one with a query. `gitlab_auth.token` isn't called and the fake has no request.

*URLs and tokens:*

```python
@pytest.mark.parametrize("origin", ["https://GITLAB.com/Fabrikam/Platform/API.git", "https://gitlab.com/fabrikam/platform/api/",
                                    "git@gitlab.com:fabrikam/platform/api.git"])
def test_the_run_recognises_its_own_url(origin, ...):   # Review Focus 1
    # create, then update_pr_body and mark_ready with the URL create returned, and with it in lower case

def test_a_replaced_token_is_read_again(...):           # Review Focus 2
    # a 401 raises `auth`; the variable gets a new value; the next call on the same forge works
```

- `test_pr_ref_and_pattern`: C4's rules; never raises, also for None and with no `origin`, where the pattern matches nothing.
- `test_forge_for_reads_nothing`: `_origin_url`, `load_user_settings` and `token` are patched to fail.

- [x] **Step 3: Update the seam tests.** `test_host_seams.py` expects exactly `{"doctor_gitlab.py", "forge_gitlab.py", "git_auth.py"}`. The scan in `test_gitlab_text.py` now expects exactly `{"forge_gitlab.py"}` as the user of `send`. In `test_for_repo_refuses_before_any_import`, the `forge` case returns the forge when on and still `["off", kind]` when off. Add `forge_gitlab` and `tracker_gitlab` to its `hosts` list, and check `loaded` after the "off" cases alone.

- [x] **Step 4: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_checks.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_host_seams.py agentflow/tests/test_gitlab_text.py agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_forge.py --import-mode=prepend -q`
Expected: FAIL

- [x] **Step 5: Implement.** Follow `forge_azure.AzureForge` (`create_draft_pr` and `_adopt` from :375). Resolve `origin` and the connection once, on first use. Read the token into a local for each call, and on an `auth` error call `drop_cached` before raising. Only a failed `POST` with kind `conflict` starts the search for an earlier draft; a failure to write the description afterwards raises its own error. Compile the URL pattern with `re.escape` and `re.IGNORECASE`.

- [x] **Step 6: Run them again.** The command of Step 4. Expected: PASS

---

### Task 5: The tracker that calls nothing

**Depends on:** Task 4

**Spec:** C5, Design §6, D5.

**Files:**
- Create: `agentflow/tracker_gitlab.py`, `agentflow/tests/test_tracker_gitlab.py`
- Modify: `agentflow/tracker.py:145-148`, `agentflow/integrations_run.py`, `agentflow/issue_status.py:45-175`, `agentflow/finding_issue_lane.py`
- Test: `agentflow/tests/test_integrations_run_gitlab.py:241`

**Interfaces:**
- Consumes: C6's `GITLAB_NO_ISSUES`, `GITLAB_NO_FINDINGS`, `GITLAB_NO_CONFIG` (Task 4).
- Produces: `tracker_gitlab.UnbuiltGitLabTracker(name: str)` with `unbuilt = True`; `integrations_run.tracker_unbuilt(run: Run, host: Tracker, what: str) -> bool`.

- [ ] **Step 1: Write the failing tests** in `test_tracker_gitlab.py`

- `test_every_method`: C5's table, for both kinds, with `name`, `finding_format` and `ref_prefix`.
- `test_no_client_and_no_gh`: in a subprocess, `tracker.for_repo` on a GitLab pair loads neither `gitlab_http`, `gitlab_auth` nor `tracker_github`.
- `test_tracker_unbuilt_records_once`: two calls with `add_label` and `comment` give one `tracker_unsupported` with `tracker="gitlab"` and `what="add_label"`, also after the run is loaded again. A GitHub tracker gives False and no event.
- `test_issue_status_writes_nothing`: with an issue forced into the run's `params`, `mark`, `link` and `release` record one `tracker_unsupported` and call neither `gh` nor the fake GitLab. No `issue_*` event claims a write.
- `test_a_run_without_a_config_sends_nothing`: `cfg=None` on a run whose recorded pair is GitLab gives `GITLAB_NO_CONFIG` and no `gh`.
- `test_labels_are_skipped_and_filing_stops`: `file_findings` with one queued finding skips `create_label`, then stops as `finding_untracked`, with the finding and `GITLAB_NO_FINDINGS` in the stop.
- `test_no_cards_and_no_closing_line`: `open_issues` is `([], False)`, and the run's description has no closing line.

In `test_integrations_run_gitlab.py`, the `tracker` case of `test_for_repo_refuses_before_any_import` returns the tracker when on.

- [ ] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_tracker_gitlab.py agentflow/tests/test_integrations_run_gitlab.py --import-mode=prepend -q`. Expected: FAIL

- [ ] **Step 3: Implement.** `tracker_unbuilt` reads `getattr(host, "unbuilt", False)` and looks for an earlier `tracker_unsupported` in the run's events. In `issue_status.py`, ask it before each write, the direct `tracker.for_repo(...).comment` at :158 included. `_host` raises `HostError(GITLAB_NO_CONFIG)` beside its GitHub Enterprise case, before any fallback to GitHub.

- [ ] **Step 4: Run them again**, with `agentflow/tests/test_issue_status.py agentflow/tests/test_ghe_issue_status.py agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_host_seams.py` added. Expected: PASS

---

### Task 6: Let runs start

**Depends on:** Task 3, Task 5

**Spec:** C6, C7 (`start_line`, `Run.create`, `run_started`), Design §6, "Size limits".

**Files:**
- Modify: `agentflow/integrations.py:84-107`, `agentflow/integrations_run.py:163-169`, `agentflow/pipeline.py:167-250`, `agentflow/state.py:223,1364-1402`, `agentflow/git_auth.py`, `agentflow/doctor_integrations.py:25-38`
- Test: `agentflow/tests/test_integrations.py:120-176`, `agentflow/tests/test_integrations_run_gitlab.py`, `agentflow/tests/test_doctor_gitlab.py`, `agentflow/tests/test_state.py:1497`

**Interfaces:**
- Consumes: Tasks 4 and 5, so that a started run has a forge and a tracker.
- Produces: `integrations_run.start_line(cfg, repo, params=None) -> str | None`; `Run.create(..., host_facts=None)`; `git_auth.host_facts(cfg: Config, repo: Path) -> dict[str, str]`, the one helper outside `pipeline.py` that the spec asks for; `run.state["gitlab_host"]`.

- [ ] **Step 1: Write the failing tests**

```python
# test_integrations.py: the four lines, whole
"This repository uses GitLab (off). Set gitlab.enabled: true in your user config."
"GitLab is on, but no connection matches this repository. Add one under gitlab.connections in your user config."
# … and the two gitlab_enterprise lines, each without its last sentence; GITLAB_NOT_AVAILABLE is gone

# test_state.py, in place of the three keyword arguments
Run.create(cfg, repo, "feature", {"module": "crm"}, host_facts={"github_git_auth": "gh"})
with pytest.raises(ValueError): Run.create(..., host_facts={"forge": "github"})     # and no run directory is left
```

In `test_integrations_run_gitlab.py`:
- `case()` keeps `off` and `no_match`; `match` becomes `test_a_connected_repository_may_start` (`start_refusal(...) is None`).
- `test_an_issue_is_refused`: `run --issue 5`, `run --issue 5 --dry-run` and `explain --issue 5` print `GITLAB_NO_ISSUES` on stderr and exit 2. `POST /api/backlog/start` with an issue is a 409 `{"error": GITLAB_NO_ISSUES}`. No run, branch or worktree exists, the fake has no request, and `gh` wasn't called.
- `test_a_parked_repository_with_an_issue_shows_the_parked_line`.
- `test_run_started_names_the_host`: `gitlab_host` and `gitlab_git_auth` for both kinds and each token source; an SSH `origin` has `gitlab_host` alone; a GitHub run has neither. `state["gitlab_host"]` is set. No token is read at the start.

In `test_doctor_gitlab.py`, `integrations_row == Check("integrations", "ok", f"forge {host}, tracker {host}")`, and `NOT_YET_FIX` goes.

- [ ] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_state.py::test_run_started_github_git_auth_is_optional --import-mode=prepend -q`
Expected: FAIL

- [ ] **Step 3: Implement.** `start_line` refuses an issue only when `params` holds a non-empty `issue`. `start_refusal` passes `params` on. `host_facts` returns the GitHub, GitHub Enterprise and GitLab facts that exist, and leaves out each None. `Run.create` checks the keys before it makes a directory. `pipeline.py` and `state.py` must not be longer than before. Remove `pipeline.py`'s imports that nothing uses any more.

- [ ] **Step 4: Run them again**, with `agentflow/tests/test_ghe_run_record.py agentflow/tests/test_github_https_run.py agentflow/tests/test_pipeline.py agentflow/tests/test_doctor.py` added. Expected: PASS. `grep -rn GITLAB_NOT_AVAILABLE agentflow` prints nothing.

---

### Task 7: The `ci` step, and the first run that ends with a ready MR

**Depends on:** Task 6
**Parallel group:** B

**Spec:** Design §5, C7 (`ci_not_watched`, `ci_lines`), D1, D25, D26, D28.

**Files:**
- Create: `agentflow/ci_unwatched_lane.py`, `agentflow/pr_ci_lines.py`, `agentflow/tests/gitlab_fixture.py`, `agentflow/tests/test_gitlab_run.py`
- Modify: `agentflow/ci_lane.py:103-171,628-647`, `agentflow/feature_lane.py:1712-1714`

**Interfaces:**
- Consumes: `FakeGitLab.serve` (Task 4), `write_gitlab_user` (Task 2), `to_ship` of `test_azure_repos_run.py`.
- Produces: `pr_ci_lines.ci_lines(events: Sequence[dict]) -> list[str]`; `ci_unwatched_lane.CIUnwatchedLane`; for Task 11:

```python
# gitlab_fixture.py, the counterpart of azure_fixture.py
def setup(flow, monkeypatch, fake, *, kind="gitlab", token="env", git_auth="token",
          project="fabrikam/platform/api", patch: dict | None = None) -> None: ...
```

It writes the user file and the token, sets the fake's environment, patches `integrations_run._origin_url` to the project's URL while git keeps the local bare `origin`, sets `receive.advertisePushOptions` to `true` on that bare repository, and configures the pack with `autonomy.residual_findings: carry` and `backlog.claim_ref: branch` on autopilot. The `gh` first on `PATH` fails the test when it is called.

- [ ] **Step 1: Write the failing tests** in `test_gitlab_run.py`

```python
@pytest.mark.parametrize("kind", KINDS)
def test_a_feature_run_ends_with_a_ready_mr(flow_repo, monkeypatch, fake, kind):
    gitlab_fixture.setup(flow_repo, monkeypatch, fake, kind=kind)
    run, status = to_ship(flow_repo)
    assert status == "done", run.state["waiting"]
    [mr] = fake.mrs
    assert mr["draft"] is False and not mr["title"].startswith("Draft:") and mr["state"] == "opened"
    [event] = flow_repo.events(run, "ci_not_watched")
    assert event["reason"] == kind and event["sha"] == run_git(flow_repo.origin, "rev-parse", mr["source_branch"]).strip()
    assert f"agentflow did not watch CI for `{event['sha'][:12]}`: it can't read GitLab pipelines yet." in mr["description"]
    assert flow_repo.events(run, "pr_marked_ready") and not flow_repo.events(run, "ci_watching")
```

- `test_a_closed_mr_stops_the_run`: the MR is `closed`, then `merged`, before the `ci` step. The run stops as `blocked`, the stop reads `<url> could not be marked ready: <MR_NOT_OPEN>` with no "CI passed", and no title was written.
- `test_a_reopened_mr_goes_on` (Review Focus 3): the MR is opened again and the stop approved. The run ends `done` with one `ci_not_watched`.
- `test_a_reply_that_is_still_a_draft_stops_the_run`.
- `test_never_merges`: with `ci.auto_merge: [feature]` the run ends `done` and no `merge` request was sent. A second pass over the finished step does nothing.
- `test_ci_evidence_without_validate`: `verify.evidence: ci` stops with today's "no CI evidence" text and the MR stays a draft.
- `test_the_merge_state_may_stay_unknown`: `detailed_merge_status: checking` throughout doesn't stop the run.
- `test_ci_lines`, on plain events: `ci_round` lines as today; then the GitLab line for the last `ci_not_watched` only; nothing for a reason of `azure_repos`.

- [ ] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_run.py --import-mode=prepend -q`. Expected: FAIL (the `ci` step stops with `GITLAB_NO_CI`)

- [ ] **Step 3: Implement**
  - Move `_ci_unwatched` to `CIUnwatchedLane`, with `reason=self.cfg.hosts.forge` and a docstring that says GitLab takes it until L3. `CILane` inherits the mixin.
  - In `run_ci`, on a GitLab forge: a run that already has `pr_marked_ready` finishes at once, whatever `ci.auto_merge` says; otherwise return `_ci_unwatched(key, url)` before the `while` loop.
  - In `_ready`, leave out "CI passed, but " when the pushed sha has a `ci_not_watched` event.
  - Move `_ci_lines` to `pr_ci_lines.ci_lines`. The new line is a list item (`- agentflow did not watch …`), like the lines beside it, with Design §5's text.
  - `ci_lane.py` stays under 1,000 lines and `feature_lane.py` gets shorter.

- [ ] **Step 4: Run them again**, with `agentflow/tests/test_ci.py agentflow/tests/test_azure_lane.py agentflow/tests/test_azure_repos_run.py` added. Expected: PASS

---

### Task 8: When the host changes during a run

**Depends on:** Task 6

**Spec:** Design §8, C7 (`gitlab_host_moved`, `gitlab_off`, owed writes and holds), D8, D20.

**Files:**
- Modify: `agentflow/config_trust.py:125-153`, `agentflow/integrations_run.py:213-345`, `agentflow/host_lane.py:37-60`, `agentflow/claim_sync.py:453-475,580-600`
- Create: `agentflow/tests/test_gitlab_changes.py`
- Test: `agentflow/tests/test_host_lane.py`

**Interfaces:**
- Consumes: `run.state["gitlab_host"]` (Task 6), `write_gitlab_user` (Task 2), the `cflow` fixture and helpers of `test_integrations_run.py`.
- Produces: `config_trust.gitlab_host_moved(run) -> str | None`; `integrations_run.gitlab_off(cfg, repo, run=None) -> bool`.

- [ ] **Step 1: Write the failing tests**, one for each row of Design §8 that isn't Task 7's

In `test_gitlab_changes.py`, in the form of `test_ghe_owed.py` and `test_ghe_run_record.py`, for both kinds:
- `test_cancel_owes_the_claim_release`, with the switch off, **no matching connection**, and **a user file that can't be read** (Review Focus 4): one `host_write_pending` with the run's own kind, `claim_release` and `cancelled`, and no push to `origin`.
- `test_the_sweep_waits_for_a_connection`, then `test_the_sweep_releases_the_claim`: no attempt and no `host_write_failed` while either is missing; then `host_write_done`, and the claim is gone from `origin`.
- `test_release_merged_pushes_nothing_while_off`.
- `test_an_owed_label_never_reaches_gh`: a `host_write_pending` for `issue_label_remove` with `host: gitlab` is done on the run's own pair.
- `test_resume_on_another_host_is_refused`: `GITLAB_HOST_MOVED` with the run and the recorded host, for an `origin` on another GitLab host and on GitHub.
- `test_a_removed_connection_is_not_a_moved_origin`: `gitlab_host_moved(run) is None`, for the self-managed host too.
- `test_another_project_on_the_same_host`: resume is allowed, and the next MR call raises `OTHER_PROJECT_URL` with no request.
- `test_a_broken_user_file_refuses_the_resume`.
- `test_gitlab_off`: False for a GitHub, Azure or GitHub Enterprise pair; the run's pair wins over the pack's.

In `test_host_lane.py`: a GitLab run is held with `host_disabled` and its own kind while the switch is off; it is held with `cause: no_connection` and `NO_GITLAB_CONNECTION_LINE[kind]` in the notification while no connection matches; it goes on when either is back.

- [ ] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_changes.py agentflow/tests/test_host_lane.py --import-mode=prepend -q`. Expected: FAIL

- [ ] **Step 3: Implement**, each beside its GitHub Enterprise case.
  - `gitlab_host_moved` parses `origin` with `gitlab_hosts() | {recorded host}`, and `pin_hosts` raises for either answer.
  - `_settle` skips a GitLab write while `gitlab_off(live, run.repo, run)`. `_do` uses the run's own pair for a GitLab event, never `GITHUB_ONLY`.
  - `release_run` and `release_merged` ask `gitlab_off`, and owe the write under `run_hosts(run).forge`.

- [ ] **Step 4: Run them again**, with `agentflow/tests/test_integrations_run.py agentflow/tests/test_ghe_owed.py agentflow/tests/test_ghe_run_record.py agentflow/tests/test_claim_runs.py` added. Expected: PASS

---

### Task 9: Claims and the other commands

**Depends on:** Task 6
**Parallel group:** B

**Spec:** Design §7 and §9, C6 (where each line appears), D3, D21, D23, D24.

**Files:**
- Modify: `agentflow/claims.py:334-339`, `agentflow/conditions.py:320-357`, `agentflow/pr_sync_run.py:126-137`, `agentflow/worktree_cleanup_run.py:53-63`, `agentflow/flow_control.py:884-889`, `agentflow/pipeline.py:1344-1345`
- Create: `agentflow/tests/test_gitlab_commands.py`

**Interfaces:**
- Consumes: C6's `GITLAB_NO_MERGE` and `GITLAB_NO_SYNC` (Task 4); `forge.host_of(url, enterprise_hosts, gitlab_hosts)`.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the failing tests** in `test_gitlab_commands.py`

- `test_a_claim_push_skips_ci`: create, advance and release on a GitLab `origin` each push with `--push-option=ci.skip` before `origin`, for both kinds and with `forge.host: github` in the pack. Set `receive.advertisePushOptions` to `true` on the bare repository.
- `test_no_other_host_gets_the_option`: GitHub, GitHub Enterprise and Azure origins push the argv of today.
- `test_a_broken_user_file_pushes_nothing`: a claim push raises the error `_origin_env` gives today, and no `push` argv was run (Review Focus 4).
- `test_the_run_branch_is_pushed_without_it`: `gitops.push`'s argv has no push option.
- `test_is_it_merged_is_unknown`: `modules_done` and `branch_merged` give `(None, GITLAB_NO_MERGE)`, with no `gh failed:`. A dependency that `backlog.yml` marks `done` is still done. On GitHub the text keeps `gh failed:`.
- `test_sync_prs_refuses`: with `ci.keep_mergeable: [feature]`, plain, `--dry-run` and `--json` print `GITLAB_NO_SYNC` on stderr and exit 2, with no request, lock or record. With an empty list the line and exit 0 of today.
- `test_cleanup_leaves_the_worktree`: a `done` GitLab run whose MR is merged keeps its folder, with no request and no `worktree_*` event, whether the pair comes from the run or from the pack.
- `test_dry_run_names_a_merge_request`: the output says `open a draft merge request into <base>` at `finish` and `open a draft merge request` for an early one, and never `gh pr create`. On GitHub both lines are the same bytes as before.

- [ ] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_commands.py --import-mode=prepend -q`. Expected: FAIL

- [ ] **Step 3: Implement.** `claims._push` asks a private helper, after `_origin_env`, whether `origin` itself is a GitLab remote. If the user file can't be read by then, the helper raises the same error as `_origin_env`, so nothing is pushed without the option. In `conditions.py` one helper builds the reason for both conditions. In `run_pass` the check comes after the empty-list check and before `_pass_lock`. `pipeline.py` changes line 1345 in place.

- [ ] **Step 4: Run them again**, with `agentflow/tests/test_claims.py agentflow/tests/test_conditions.py agentflow/tests/test_pr_sync.py agentflow/tests/test_worktree_cleanup.py agentflow/tests/test_plug_and_play.py` and `agentflow/tests/test_ci.py` added. Expected: PASS, and `git diff --stat 97aa470f -- agentflow/tests/fixtures` is empty.

---

### Task 10: `doctor` checks git's own login

**Depends on:** Task 6
**Parallel group:** B

**Spec:** Design §10, C7 (`gitlab_git_row`).

**Files:**
- Modify: `agentflow/doctor_gitlab.py`
- Test: `agentflow/tests/test_doctor_gitlab.py`

**Interfaces:**
- Consumes: `git_auth.gitlab_source`, `redact`, `explain` (Task 2); `gitops._origin_env`, `git_network.network_args`, `doctor.run_bounded`.
- Produces: `gitlab_git_row(repo: Path, conn: GitLabConnection) -> Check`, the row `gitlab git auth`, last in `gitlab_checks`.

- [ ] **Step 1: Write the failing tests**

- `test_git_auth_ok_is_the_last_row`: detail `git reads origin (env)`; with `credential_manager` and with an SSH `origin` git runs without the header and the detail says so.
- `test_git_auth_fails`, for a rejected token (the detail is `GITLAB_REJECTED_LINE`), a host that can't be reached, and git's `SSL certificate problem: unable to get local issuer certificate`. Replace `run_bounded`'s result for the last one.
- `test_the_certificate_fix`: names `http.sslCAInfo` on macOS and Linux, and `http.sslBackend` `schannel` on Windows (`token_store.platform_name` patched). No fix suggests turning checks off.
- `test_git_auth_never_shows_the_token`: git's output echoes the token, `oauth2:<token>` and its base64; the row and the rendered report hold none of them.
- `test_git_auth_never_prompts`: the environment has `GIT_TERMINAL_PROMPT=0`.
- The existing tests that list the six rows expect seven when all is green; the row is absent when an earlier row ends the list.

- [ ] **Step 2: Run them.** `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q`. Expected: FAIL

- [ ] **Step 3: Implement** as `doctor_ghe.ghe_git_row` (:31) does, with these fixes:

```python
GITLAB_GIT_FIX = "check `token` and `git_auth` of {kind}.connections[{index}] in your user config, and that git can reach {hostname}"
GIT_CA_FIX = "; for the certificate, point git's http.sslCAInfo at a file that holds the public CAs and your company's CA"
GIT_CA_FIX_WINDOWS = "; for the certificate, set git's http.sslBackend to schannel, or point http.sslCAInfo at your company's CA"
```

The certificate part is added when git's text has "certificate" or `SEC_E_`, in any letter case.

- [ ] **Step 4: Run them again**, with `agentflow/tests/test_doctor_ghe_git.py agentflow/tests/test_host_seams.py` added. Expected: PASS

---

### Task 11: Full-run proofs, Windows, docs and version

**Depends on:** Task 7, Task 8, Task 9, Task 10

**Spec:** "Success criteria", Design §11 and §12, "Security".

**Files:**
- Modify: `agentflow/tests/test_gitlab_run.py`, `agentflow/tests/gitlab_fixture.py`, `agentflow/tests/test_windows_e2e.py`, `agentflow/tests/test_integrations_run_gitlab.py`
- Modify: `docs/feature-map.md:260-265`, `docs/agentflow-playbook.md` (§12, :942-955), `ARCHITECTURES.md:328-331,506`, `CLAUDE.md:88-89`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`

**Interfaces:**
- Consumes: everything above.
- Produces: `gitlab_fixture.file_token_run(flow, monkeypatch, fake) -> tuple[Run, str]`: a feature run with `token: file`, used by the POSIX and the Windows test.

- [ ] **Step 1: Write the end-to-end tests** in `test_gitlab_run.py`

- `test_a_run_leaks_no_token`, for `env`, `file` and `git_auth: token` over the seam of Task 2, as `test_ghe_run.test_feature_run_on_ghe_leaks_no_token`. The sentinel and its base64 form are in no file under the state directory or the repository but the token's own, and in no argv, event, request path, query or body. The fake agent and the `env` gate see neither the token's variable nor a `GIT_CONFIG_*` one.
- `test_a_run_calls_no_gh`: with a `gh` that records and fails, the log is empty at the end.
- `test_quick_actions_never_arrive`: the plan's title and the agent's summary carry `/merge` plain, after CRLF and after U+200B. No line of any `description`, `title` or note the fake received starts a quick action, tested with a pattern written in the test and not taken from `gitlab_text`.
- `test_a_crash_after_create_uses_the_same_mr`: the reply to the create reaches the fake but the run dies before `pr_opened`. After resume there is one MR and it is ready.
- `test_an_open_finding_stops_after_the_draft`: with `residual_findings: issue` the run stops as `finding_untracked`, one draft MR exists, and the stop lists the finding.
- `test_an_ssh_origin_needs_no_header`: the run ends `done`, git got no header, and the MR's URL is the `https` one.
- `test_a_neighbouring_group_is_never_called`: a connection for `fabrikam` and a repository in `fabrikam-labs` is refused at the start, with no request and no token read.
- `test_a_retro_opens_a_draft_mr`: `run_retro`, set up as in `test_retro.py`, opens a draft with an escaped description.
- `test_a_file_token_run`: `file_token_run` ends `done` with a ready MR.

In `test_integrations_run_gitlab.py`, `test_absent_when_off` also expects `gitlab_text`, `gitlab_checks`, `forge_gitlab` and `tracker_gitlab` not to be loaded.

- [ ] **Step 2: Add the Windows run.** `test_a_gitlab_run_with_a_file_token_finishes(flow_repo, monkeypatch)` in `test_windows_e2e.py` calls `file_token_run` and asserts `done` and one ready MR. Write the token file the way `test_gitlab_auth.py` does, so its access rules are right on Windows. `gitlab_fixture.py` and what it imports must not need POSIX at import time. The workflow file doesn't change (D27). It is skipped here, so only CI's `windows` job proves it; say so in the step's result.

- [ ] **Step 3: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_run.py agentflow/tests/test_windows_e2e.py agentflow/tests/test_integrations_run_gitlab.py --import-mode=prepend -q`
Expected: PASS, the Windows tests skipped. A failure here is a bug in an earlier task: fix it there and add the missing test beside that task's tests.

- [ ] **Step 4: Update the docs**
  - **`docs/feature-map.md`**, entry `gitlab` (the id stays; the title becomes "Run on a GitLab repository"): what a run does, the two pack lines it needs, the seventh row, that an MR can be ready while its pipeline fails, and that CI, merging and issues come later.
  - **Playbook §14**: remove "GitLab runs are not available in this version yet" from the GitLab lines, and say what `git_auth` does now. On the lines of the five keys of C8, name the GitLab limit. **§12**: the parked and no-connection lines, `GITLAB_HOST_MOVED`, the "did not watch CI" line and the refusal of `--issue`. Add the pack lines as an example:

    ```yaml
    autonomy: {residual_findings: carry}   # or human
    backlog: {claim_ref: branch}           # with a backlog.yml and claims on
    ```
  - **`ARCHITECTURES.md` §5**: the six new modules, and the GitLab rows and the paragraph at :506 without the refusal.
  - **`CLAUDE.md`**, seam rules: GitLab's forge is `forge_gitlab.py` over `gitlab_http.py`, its tracker calls nothing until L5, only `doctor_gitlab.py`, `forge_gitlab.py` and `git_auth.py` import the client or its tokens, and every text sent goes through `gitlab_text`.
  - **`docs/large-files.md`**: the counts of the files this change made shorter.
  - `docs/plans/` and `docs/specs/agentflow-issue-279.md` are records: leave them.

- [ ] **Step 5: Changelog and version.** Under `## [Unreleased]`:
  - Added: runs on GitLab, from start to a merge request that is ready for review; the pack needs `autonomy.residual_findings: human` or `carry`, and `backlog.claim_ref: branch` with claims on. CI isn't watched yet, so check the pipeline before you merge. `doctor`'s `gitlab git auth` row. Five `validate` errors for settings GitLab doesn't support yet.
  - Changed: a parked GitLab repository's line no longer says that runs aren't available.

  Then follow `CLAUDE.md` "Changelog and versions": the next free number, at least **3.110**, in `pyproject.toml` and `pack.py`. Check `git show origin/main:pyproject.toml` first.

- [ ] **Step 6: Run the final checks**

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_text.py agentflow/tests/test_gitlab_checks.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_tracker_gitlab.py agentflow/tests/test_git_auth_gitlab.py agentflow/tests/test_gitlab_run.py agentflow/tests/test_gitlab_changes.py agentflow/tests/test_gitlab_commands.py --import-mode=prepend -q   # PASS
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_http.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_host_seams.py agentflow/tests/test_ghe_docs.py agentflow/tests/test_windows_e2e.py --import-mode=prepend -q   # PASS
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q   # PASS
uvx ruff@0.17.4 check .                               # All checks passed!
bin/agentflow validate                                # 0 warnings
git diff --stat 97aa470f -- agentflow/tests/fixtures  # empty
git diff --numstat 97aa470f                           # no file over 1,000 lines grew, none crossed it
```

- [ ] **Step 7: Name what is left for a person** in the step's result summary, for the PR's description: the security paths for `overlays.security.when_paths`, and the checks by hand before L3 (both in the spec's "For a person to do").
