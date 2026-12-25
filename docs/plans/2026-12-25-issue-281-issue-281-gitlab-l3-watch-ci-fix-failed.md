# Issue 281 (GitLab L3): watch CI and fix a failed pipeline — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On a GitLab repository the `ci` step watches the merge request's (MR's) pipeline, fixes what fails, stops for a manual job that only a person may start, and marks the MR ready when CI passed on the pushed commit.

**Architecture:** `gitlab_checks.py` holds every rule as a pure function. `gitlab_pipelines.py` does the reading and the one write through four functions that `forge_gitlab.py` hands it, so it sees no token. The existing loop in `ci_lane.py` stays the only CI loop; what only GitLab has (manual jobs, allowed failures, a late pipeline) sits in the mixin `ci_gitlab_lane.py`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-281.md`. Contracts C1–C12 are the interface to build, and their texts are copied exactly. Each task names the sections it implements; read those first.

**Security:** this slice reads untrusted logs, sends a write that can start jobs, and decides when an MR is ready. Build and review every task with `security-and-hardening`, and review the whole change with the `security-auditor` agent. The pack's security overlay doesn't list these paths yet (spec "For a person to do"), so nothing triggers that by itself.

## Global Constraints

- GitHub, GitHub Enterprise and Azure behaviour and texts stay as they are. New parameters come last and have a default. The existing CI test files listed in Task 12 pass without edits.
- Never call a job's `play` or `retry` endpoint. The only new write is `POST pipelines/:id/retry` with `{}`.
- Nothing is read from a pipeline before it is tied to the pushed commit. An unknown status, a wrong shape or an unread reply is never a pass.
- URLs and links are built from `origin` and integer ids, never copied from a reply. A redirect or a URL from a reply is never followed.
- `gitlab_http` and `gitlab_auth` are imported only by `doctor_gitlab.py`, `forge_gitlab.py` and `git_auth.py` (`test_host_seams.py`, unchanged). Decide "off" before importing `forge_gitlab`, and import it only inside functions.
- A token is never in argv, a message, a `repr`, an event, a log, or an agent's or gate's environment.
- Stdlib + `pyyaml` only. No project name in the engine. No new config key. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- No `.py` file over 1,000 lines may grow and none may cross 1,000, tests included. Over the limit here: `config.py` (2061), `state.py` (1569), `hitl.py` (1368), `doctor.py` (1327), `test_hitl.py`, `test_state.py`, `test_autonomy.py`, `test_config.py`. Near it: `ci_lane.py` (989). Check with `git diff --numstat 5bffa4f8`.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`.
- Test tokens are obviously fake, with no real token prefix. No test reaches a real host.
- Never run the full suite. Never commit: the runner does. Each task ends with its own tests, `uvx ruff@0.17.4 check .` (`All checks passed!`) and the `portability` gate:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
- That gate fails for a module nothing imports, so each new module lands with its first importer.
- Below, "pytest `<files>`" means `uv run --no-project --with pyyaml --with pytest pytest <files, each under agentflow/tests/> --import-mode=prepend -q`.
- Line numbers are those of `5bffa4f8`.

## Review Focus

1. **A pipeline caught between two states.** It exists but has no jobs yet, or every job passed while the pipeline still says `running`. The run waits; it never marks the MR ready. (Task 5, Task 9)
2. **A person acts while the run is looking.** They start the manual job between the two polls that must agree: no stop is raised. They start it and approve while it is still running: the run waits for it. (Task 10)
3. **A second manual job later in the same pipeline.** After the first was started and approved, the next stop names only the job that waits now. (Task 10)
4. **Somebody cancels the pipeline.** It counts as failed; a fix session that changes nothing leads to one retry, not to a pass or an endless loop. (Task 10)
5. **A job name with odd characters:** a backtick, a line break, `/merge`, an emoji, 300 characters. It arrives as one line of inline code in the stop and the MR description, and the emoji survives. (Task 5, Task 9)

## File Structure

**New modules** (`agentflow/`):

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `gitlab_pipelines.py` (actor) | Reads one project's pipelines, jobs, children, statuses and logs, and sends the pipeline retry | C12: `Calls`, `checks`, `checks_at`, `failed_log`, `rerun`. It can't name another project or start a single job, because `Calls` has no function for either | `forge_gitlab.py` |
| `ci_gitlab_lane.py` (`Executor` mixin) | What the `ci` step does only on GitLab: records manual jobs and allowed failures, raises `ci_manual_job`, waits for a late pipeline | C12's five methods of `CIGitLabLane`, plus three pure helpers for texts (Task 9). On another host each method does nothing | `ci_lane.py`; `CILane` inherits it, so `lanes.py` doesn't change |

`gitlab_checks.py` stays pure and becomes the deep module of this slice: `gitlab_pipelines.py` reads, and every decision about what a reply means is made there, so it is tested with plain values. It imports `Check`, `ManualJob` and `HostError` from `forge.py` and is imported by `forge_gitlab.py` and `gitlab_pipelines.py`.

**Deleted:** `ci_unwatched_lane.py` (Task 9).

**Changed modules:**

| File | Change | Task |
|---|---|---|
| `forge.py` | `ManualJob`, three `Check` fields, `ChecksNotReady`, `ManualJobFailed`, the `rerun` keyword | 1 |
| `forge_github.py`, `forge_azure.py` | the ignored `rerun` keyword only | 1 |
| `host_http.py`, `gitlab_http.py` | `exchange_end`; `trace` | 2 |
| `ci_evidence.py` | the GitLab floor of `verify.ci_paths` | 3 |
| `config.py`, `state.py`, `hitl.py`, `vuln_policy.py`, `inbox_view.py` | the stop kind and the two events | 4 |
| `gitlab_checks.py` | the pure rules | 5 |
| `doctor_gitlab.py` | the row `gitlab ci config` | 6 |
| `forge_gitlab.py` | the L3 methods, over `gitlab_pipelines` | 1, 7, 8 |
| `integrations.py` | `GITLAB_NO_CI` goes | 8 |
| `ci_lane.py`, `pr_ci_lines.py` | GitLab takes the normal CI loop; the MR's CI lines | 9, 10 |
| `ci_queue_lane.py` | takes `_record_policies` from `ci_lane.py`, only if the line limit needs it | 9 |
| `config_validate_gitlab.py` | the `verify.evidence` error goes | 11 |

`vuln_policy.py` and `ci_queue_lane.py` aren't in the spec's list of edited files. Two texts move from `hitl.py` to the first, unchanged, to pay for the new way-on text (spec "Size limits").

**Reading of spec §9 on host names.** §9 says that texts with "GitHub" use the forge's label and that the GitHub texts stay exactly as they are, while the boundaries keep GitHub Enterprise and Azure as they are. So a GitLab forge gets its `HOST_LABELS` label, and every other forge keeps today's "GitHub".

---

### Task 1: The forge contract

**Depends on:** none
**Parallel group:** A

**Spec:** C1, C2, C5.

**Files:**
- Modify: `agentflow/forge.py` (before `Check`, and `rerun` near :201), `agentflow/forge_github.py:397`, `agentflow/forge_azure.py:805`, `agentflow/forge_gitlab.py:338`
- Test: `agentflow/tests/test_forge.py`

**Interfaces:**
- Produces: `forge.ManualJob`, `Check.manual`, `Check.held`, `Check.allowed`, `forge.ChecksNotReady(HostError)`, `forge.ManualJobFailed(message: str, job: ManualJob)` with the attribute `job`, and `Forge.rerun(wt, checks, *, seen_manual: Sequence[ManualJob] = ()) -> None`.

- [x] **Step 1: Write the failing tests**

```python
def test_a_check_has_no_manual_job_by_default():
    check = forge.Check("a", "pass")
    assert (check.manual, check.held, check.allowed) == ((), False, False)

def test_manual_job_defaults_to_the_parent_pipeline():
    assert forge.ManualJob(1, 2, "deploy", True).trigger == ""

def test_the_new_errors_are_host_errors():
    job = forge.ManualJob(1, 2, "deploy", True)
    error = forge.ManualJobFailed("text", job)
    assert isinstance(error, forge.HostError) and str(error) == "text" and error.job is job
    assert issubclass(forge.ChecksNotReady, forge.HostError)

@pytest.mark.parametrize("module, name", [("forge_github", "GitHubForge"), ("forge_azure", "AzureForge"), ("forge_gitlab", "GitLabForge")])
def test_rerun_takes_seen_manual_as_a_keyword(module, name): ...   # inspect.signature: KEYWORD_ONLY, default ()
```

Use the classes' real names. Also `test_github_ignores_seen_manual`: `rerun` with a `ManualJob` runs the same `gh` calls as without it.

- [x] **Step 2: Run them.** pytest `test_forge.py`. Expected: FAIL (`ManualJob` is missing)
- [x] **Step 3: Implement** the two dataclasses exactly as in C1, the two errors, and the keyword in the protocol and the three forges. GitHub and Azure ignore it, and their docstrings say so. GitLab's `rerun` still raises `GITLAB_NO_CI` here.
- [x] **Step 4: Run them again,** with `test_forge_github_ghe.py`, `test_forge_gitlab.py` and `test_host_seams.py`, then the constraint checks. Expected: PASS

---

### Task 2: Reading the end of a job log

**Depends on:** none
**Parallel group:** A

**Spec:** C10, Design §6 ("A job"), "Security".

**Files:**
- Modify: `agentflow/host_http.py` (after `exchange`, :107), `agentflow/gitlab_http.py`, `agentflow/tests/fake_gitlab.py`
- Test: `agentflow/tests/test_gitlab_http.py`

**Interfaces:**
- Produces: `host_http.exchange_end(...)`, and `gitlab_http.trace(conn, token, path) -> tuple[str, bool]` with `TRACE_READ_MAX`, `TRACE_KEEP` and `TRACE_SECONDS`, as in C10. In the fake, a scripted `bytes` body can be sent in pieces: `reply(..., pause_s: float = 0)` sleeps that long between 16-byte pieces.

- [x] **Step 1: Write the failing tests** in `test_gitlab_http.py`

```python
TRACE = ["projects", "fabrikam/platform", "jobs", "7", "trace"]

@pytest.mark.parametrize("body, wanted", [
    (b"", ("", True)), (b"plain\n", ("plain\n", True)), (b"a\xffb", ("a\ufffdb", True)),
])
def test_trace(fake, body, wanted): ...

def test_a_long_trace_keeps_its_end(fake, monkeypatch):   # TRACE_KEEP = 100, a body of 1,000 bytes
    text, ended = gitlab_http.trace(CONN, SENTINEL, TRACE)
    assert ended and text == body[-100:].decode()

def test_a_trace_over_the_read_limit_says_its_end_is_missing(fake, monkeypatch):   # TRACE_READ_MAX = 500: (…, False)
def test_a_slow_trace_stops_at_the_time_limit(fake, monkeypatch):   # TRACE_SECONDS = 0.3, pause_s=0.05: (…, False), under 3 s
```

Also:
- `test_no_part_of_the_token_is_left_at_the_edge`: with `TRACE_KEEP = 100`, put the token so that the kept part starts at each of its characters in turn, once with a second token later in the log. No suffix of the token longer than 3 characters is at the start of the text, and no whole token anywhere.
- `test_a_redirected_trace_is_moved`: a 302 to a second local server raises `GitLabError` of kind `moved`, and the second server gets no request.
- `test_trace_keeps_the_rules_of_get`: a refused host and a bare string path make no request; 401, 403, 404 and 500 have `get`'s kinds; a 429 with `Retry-After` is read again once.
- `test_a_dropped_trace_is_a_network_error`: the server promises more bytes in `Content-Length` than it sends.

- [x] **Step 2: Run them.** pytest `test_gitlab_http.py`. Expected: FAIL (`trace` is missing)
- [x] **Step 3: Implement `exchange_end`.** It shares the opening part and the error rules with `exchange` through one private helper. It reads with `read1`, so a slow sender can't hold one call past the limit, checks the byte count and the clock after each piece, and holds no more than `keep` bytes plus one piece. The last item of its result is True only when the reply ended by itself.
- [x] **Step 4: Implement `trace`.** `_call` and `trace` share the checks and the 429 loop. The cut at the front needs care, because the kept part may begin inside a token and redaction may change the length:
  1. ask `exchange_end` for `TRACE_KEEP + len(token)` bytes;
  2. redact whole tokens;
  3. if the front was cut, remove the longest suffix of the token that the text starts with;
  4. keep the last `TRACE_KEEP` bytes, then decode with `errors="replace"`.

  An error reply is read only to `ERROR_BODY_MAX`.
- [x] **Step 5: Run them again,** with `test_ado_http.py`, whose client uses `exchange` too, then the constraint checks. Expected: PASS

---

### Task 3: The CI files a run can't change and then trust

**Depends on:** none
**Parallel group:** A

**Spec:** C9.

**Files:**
- Modify: `agentflow/ci_evidence.py:35`
- Test: `agentflow/tests/test_ci_evidence.py`

**Interfaces:**
- Produces: `ci_evidence.GITLAB_CI_PATHS_FLOOR`; `effective_ci_paths(pack_paths, host)` for `gitlab` and `gitlab_enterprise`.

- [x] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_effective_ci_paths_gitlab_floor(host):
    floor = [".github/workflows/**", ".gitlab-ci*.yml", ".gitlab-ci/**", ".gitlab/ci/**"]
    assert effective_ci_paths(["ci/**"], host) == [*floor, "ci/**"]
    assert effective_ci_paths(["ci/**", ".gitlab/ci/**"], host) == [*floor, "ci/**"]
    assert effective_ci_paths(None, host) == effective_ci_paths([], host) == floor
```

Also `test_the_gitlab_floor_matches`, through `ci_paths_changed` or the matcher it uses: `.gitlab-ci.yml`, `.gitlab-ci-extra.yml`, `.gitlab-ci/a/b.yml` and `.gitlab/ci/test.yml` match; `docs/.gitlab-ci.yml`, `.gitlab/CODEOWNERS` and `src/.gitlab/ci/x.yml` don't. The parametrised list of other hosts stays `["", "github", "bitbucket"]`: it names no GitLab host today, so it needs no edit.

- [x] **Step 2: Run them.** pytest `test_ci_evidence.py`. Expected: FAIL
- [x] **Step 3: Implement** the constant and the branch beside the Azure one.
- [x] **Step 4: Run them again,** with `test_auto_merge.py`, then the constraint checks. Expected: PASS

---

### Task 4: The stop kind and the two events

**Depends on:** none
**Parallel group:** B

**Spec:** C7, C8, "Size limits".

**Files:**
- Create: `agentflow/tests/test_ci_manual_stop.py`
- Modify: `agentflow/config.py:237`, `agentflow/state.py:1139-1251`, `agentflow/hitl.py:892-902`, `agentflow/vuln_policy.py`, `agentflow/inbox_view.py:40`, `agentflow/tests/test_inbox_view.py`

**Interfaces:**
- Produces: `"ci_manual_job"` in `config.NEVER_RESOLVED`; `state.REQUIRED["ci_manual_seen"] == ("key", "pipeline", "jobs")` and `state.REQUIRED["ci_allowed_failures"] == ("key", "sha", "jobs")`; `vuln_policy.NEW_ADVISORY_WAY_ON` and `vuln_policy.REVIEW_FAILED_WAY_ON`, format strings with `{run}` and `{key}`.

- [x] **Step 1: Write the failing tests** in `test_ci_manual_stop.py`

- `test_the_events_need_their_fields`: each event with one field missing is refused, and with all of them it is written.
- `test_the_way_on`: `_way_on(run, "ci_manual_job", "ship/ci", False, cfg)` names `agentflow approve <run> ship/ci` and `agentflow cancel <run>`, says to start the job in GitLab first, and doesn't offer `retry` as a way around the job.
- `test_the_vuln_texts_did_not_change`: the two moved texts, compared with literals copied from the current `hitl.py`. Write this one first; it passes before and after the move.
- `test_the_runner_never_settles_it`: a stop raised with `human_only=True` in a `resolve: true` phase. `autonomy.runner_settles` is False with `answer_recommended: true` and with `resolve_kinds: {ci_manual_job: 2, blocked: 2}`, set on the loaded config so `validate` isn't asked.
- `test_validate_refuses_it_in_resolve_kinds`: the existing error for a `NEVER_RESOLVED` kind.

In `test_inbox_view.py`: the title of a `ci_manual_job` stop is "CI waits for a manual job".

- [x] **Step 2: Run them.** pytest `test_ci_manual_stop.py test_inbox_view.py`. Expected: FAIL, except the unchanged vuln texts
- [x] **Step 3: Implement.** The kind goes on an existing line of `NEVER_RESOLVED`. The two event rows are paid for by joining two pairs of short neighbouring rows of `REQUIRED`, as `"phase_ready"` and `"run_marked_done"` already share a line. The moved texts pay for the new branch in `_way_on`.
- [x] **Step 4: Run them again,** with `test_vuln_lane.py`, then the constraint checks. `git diff --numstat 5bffa4f8 -- agentflow/config.py agentflow/state.py agentflow/hitl.py` shows no more added than deleted lines. Expected: PASS

---

### Task 5: The pure rules

**Depends on:** Task 1
**Parallel group:** B

**Spec:** Design §1–§4, §6 (cleaning), §7 step 2, §8; C3 (names), C4 (rows), C6 (`job_of`).

**Files:**
- Modify: `agentflow/gitlab_checks.py`
- Test: `agentflow/tests/test_gitlab_checks.py`

**Interfaces:**
- Consumes: `forge.Check`, `forge.ManualJob`, `forge.HostError`.
- Produces, all pure. The `parse_*` functions raise `HostError` for a wrong shape; nothing else here raises:

```python
class Pipeline(NamedTuple):
    id: int; sha: str; status: str
class Row(NamedTuple):          # a job, a trigger job or a commit status
    id: int; name: str; status: str; allow_failure: bool; link: str; child: int | None = None; trigger: bool = False
class Child(NamedTuple):        # a child pipeline that was found in this project
    id: int; status: str; jobs: tuple[Row, ...]

def clean_name(value: object) -> str: ...
def parse_pipeline(reply: object, *, wanted: int | None = None) -> Pipeline: ...     # `wanted`: the id asked for
def parse_jobs(replies: Sequence[object], project_url: str, *, triggers_of: int | None = None) -> list[Row]: ...
def parse_statuses(replies: Sequence[object], project_url: str, known: Collection[int]) -> list[Row]: ...
def bucket(status: object, allow_failure: bool) -> str: ...
def tied(mr_sha: str, pipeline_sha: str, parents: Collection[str] | None) -> bool: ...
def children_to_read(rows: Sequence[Row], statuses: Sequence[Row]) -> list[Row]: ...  # at most CHILDREN_MAX = 20
def job_checks(project_url: str, pipeline: Pipeline, rows: Sequence[Row], statuses: Sequence[Row],
               children: Mapping[int, Child]) -> list[Check]: ...                     # `children` by trigger job id
def status_checks(statuses: Sequence[Row]) -> list[Check]: ...
def evidence_rows(rows: Sequence[Row]) -> list[dict]: ...
def pipeline_link(project_url: str, pipeline: int) -> str: ...
def handle(project_url: str, link: str) -> str | None: ...                            # `job_of`'s answer
def clean_log(text: str) -> str: ...
def seen_failure(seen: Sequence[ManualJob], pipeline: int, rows: Sequence[Row]) -> tuple[ManualJob, str] | None: ...
```

- [x] **Step 1: Write the failing table tests**

```python
P = "https://gitlab.com/fabrikam/platform/api"

@pytest.mark.parametrize("status, hard, soft", [
    ("success", "pass", "pass"), ("failed", "fail", "skipping"), ("canceled", "cancel", "cancel"),
    ("skipped", "skipping", "skipping"), ("manual", "pending", "skipping"),
    *[(s, "pending", "pending") for s in ("created", "pending", "running", "preparing", "scheduled",
                                          "waiting_for_resource", "canceling", "new-word", "", None, 3, ["success"])],
])
def test_bucket(status, hard, soft):
    assert (gitlab_checks.bucket(status, False), gitlab_checks.bucket(status, True)) == (hard, soft)

@pytest.mark.parametrize("pipeline_sha, parents, wanted", [
    (A, None, True), (B, [A, C], True), (B, [C], False), (B, [], False), (B, None, False),
])
def test_tied(pipeline_sha, parents, wanted): ...

@pytest.mark.parametrize("link, wanted", [
    (f"{P}/-/jobs/7", "7"), (f"{P}/-/pipelines/3#trigger-9", "trigger-9"), (f"{P}/-/pipelines/3", "pipeline-3"),
    ("", None), (f"{P}/-/jobs/7/", None), (f"{P}/-/jobs/07", None), (f"{P}/-/jobs/0", None), (f"{P}/-/jobs/7?x=1", None),
    (f"{P}-2/-/jobs/7", None), ("https://ci.example/-/jobs/7", None), (f"{P}/-/pipelines/3#trigger-", None),
    (f"{P}/-/jobs/٧", None),
])
def test_handle(link, wanted): ...
```

- [x] **Step 2: Write the failing tests of the composed rules**

- **Shapes:** `test_parse_wrong_shapes`: an id that is missing, `True`, `0`, `-1` or `"7"`; no name; a name with only control characters; a non-object row; another id than the one asked for; a sha that isn't 40 hex characters. Each is a `HostError`. `test_parse_tolerates`: `allow_failure` of `None`, `1` or `"true"` is False; an unusable `target_url` is no link.
- **Names** (Review Focus 5): `clean_name("a\nb`c/merge\u200b🎉")` has no line break or other unprintable character and keeps the backtick and the emoji; 300 characters become 200.
- **Status rows:** one with a known job's id is dropped, and so is one with the status `new-word`. The link of one is kept only when it is plain `https`, printable, at most 500 characters and unknown to `handle`.
- **The `pipeline` check** (Review Focus 1): all jobs `success` and the pipeline `running` gives one more check, `pipeline`, `pending`; the same with `failed` gives `fail`; with `success` or `skipped` none. A `created` pipeline with no rows gives only `pipeline`, `pending`. A failed row and a failed pipeline give no `pipeline` check. A name that appears twice gives two checks.
- **`held`:** true for a required `manual` job with later `created` jobs and the pipeline status `manual`. False when a job is `running`, `pending` or `scheduled`, when a commit status is unfinished, when the only manual job is optional, and when the pipeline says `running` with no blocked child. A failed job beside it doesn't change `held` of the pending ones.
- **Manual jobs:** a required one is `pending` and an optional one `skipping`, each carrying its own `ManualJob` with `trigger=""`. A started job carries none. An unstarted manual trigger is a `ManualJob` of the parent.
- **Children:** `children_to_read` gives an unfinished trigger only when nothing else is active, gives a `manual` trigger that has a child always, never one without a child, and at most 20. A blocked child makes the trigger's check `held` with the child's unstarted manual jobs, required or not, their `trigger` set to the trigger's name. A child with a `running` job doesn't. A started manual trigger shows its child's status; when its child isn't in `children`, it is `pending`, or `skipping` with `allow_failure`, carries no manual job and is never `held`.
- **Evidence rows:** the table of Design §8, app `gitlab-ci`, `conclusion` None while pending, a failed `allow_failure` job has the conclusion `failed`, and a link of 201 characters becomes `""`.
- **`seen_failure`:** matches by pipeline and name with a new job id; `failed` and `canceled` give the job and the word `failed` or `was cancelled`; `success`, `manual` and `running` give None, and so does the same name in another pipeline. When a name appears twice, one failed row is enough.
- **`clean_log`:** colour and cursor codes, OSC titles, `section_start:1700000000:build[collapsed=true]\r\x1b[0K` markers and other control characters go; `10%\r50%\r100%\n` is `100%\n`; `a\r\nb` keeps both lines; tabs and emoji stay. `test_clean_log_is_linear`: 1 MiB of `\x1b[`, of `\r`, of `section_start:` and of one plain line each finish in under 2 seconds.

- [x] **Step 3: Run them.** pytest `test_gitlab_checks.py`. Expected: FAIL
- [x] **Step 4: Implement.** Update the module's docstring: `merge_state` still never raises. Ids in `handle` are ASCII digits with no leading zero. `clean_log` is one pass over the text with a pattern that has no nested repetition. For the failed-word rule of `seen_failure`, return the exact words `failed` and `was cancelled`, which Task 8 puts into the message.
- [x] **Step 5: Run them again,** then the constraint checks. Expected: PASS

---

### Task 6: The doctor row for the CI file

**Depends on:** Task 3
**Parallel group:** B

**Spec:** C11, Design §10.

**Files:**
- Modify: `agentflow/doctor_gitlab.py`
- Test: `agentflow/tests/test_doctor_gitlab.py` (`NAMES` at :319 gets an eighth name)

**Interfaces:**
- Consumes: `effective_ci_paths(cfg.verify.ci_paths, cfg.hosts.forge)`, `gitlab_http.get`.
- Produces: `gitlab_ci_row(cfg: Config, conn: GitLabConnection, token: str, project: str) -> Check`, named `gitlab ci config`.

- [x] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("reply, status, text", [
    ({"ci_config_path": None}, "ok", ".gitlab-ci.yml"), ({"ci_config_path": ""}, "ok", ".gitlab-ci.yml"),
    ({"ci_config_path": ".gitlab/ci/main.yml"}, "ok", ".gitlab/ci/main.yml"),
    ({"ci_config_path": "build/ci.yml"}, "warn", "add it to `verify.ci_paths`"),
    ({"ci_config_path": "ci.yml@fabrikam/shared"}, "ok", "outside this repository"),
    ({"ci_config_path": "https://ci.example/a.yml"}, "ok", "outside this repository"),
    ({}, "warn", "couldn't read the CI file setting"), ({"ci_config_path": 3}, "warn", "couldn't read the CI file setting"),
    ([], "warn", "couldn't read the CI file setting"),
])
def test_gitlab_ci_row(fake, reply, status, text): ...
```

Also: a path the pack's own `verify.ci_paths` covers is ok; a 403 warns with the client's text; a path with a line break, an escape code and 500 characters is printed as one short line; the sentinel token is in no row; the row is the last GitLab row and is missing on a repository whose forge isn't GitLab. No reply makes it `fail`.

- [x] **Step 2: Run them.** pytest `test_doctor_gitlab.py`. Expected: FAIL
- [x] **Step 3: Implement** the row and add it after `gitlab_git_row` in `gitlab_checks`. When an earlier row already stopped the list, this one isn't added either. `doctor.py` doesn't change.
- [x] **Step 4: Run them again,** then the constraint checks. Expected: PASS

---

### Task 7: Reading a pipeline

**Depends on:** Task 1, Task 2, Task 5

**Spec:** Design §1–§4, §8; C2–C4, C12; "Contracts this module needs".

**Files:**
- Create: `agentflow/gitlab_pipelines.py`, `agentflow/tests/test_gitlab_pipelines.py`
- Modify: `agentflow/forge_gitlab.py:324-333`, `agentflow/tests/fake_gitlab.py`, `agentflow/tests/test_forge_gitlab.py` (`LATER`, the test world)

**Interfaces:**
- Consumes: Task 5's functions; `forge.ChecksNotReady`; `gitlab_http.get`, `pages`, `trace`, `send`.
- Produces: `gitlab_pipelines.Calls`, `checks`, `checks_at` (C12); `GitLabForge.checks` and `checks_at` (C3, C4); a private `GitLabForge._calls(wt) -> tuple[Calls, str]` that gives the four functions bound to the project of `origin`, and its URL.
- Produces, in the fake, for this and every later task:

```python
def job(name: str, status: str = "success", *, allow: bool = False, log: str | bytes = "", child: dict | None = None) -> dict
def state(*jobs: dict, status: str = "", statuses: Sequence[dict] = (), sha: str = "", parents: Sequence[str] = (),
          yaml_errors: str | None = None) -> dict      # one moment of a pipeline; `status=""` follows from the jobs
class FakeGitLab:
    head_of: Callable[[str], str] | None = None        # branch -> sha; an MR's `sha` follows it. None: "a" * 40, no pipeline
    def plan(self, *states: dict | None) -> None       # the next pushed sha's pipeline; None is "no pipeline"
    def after_retry(self, *states: dict) -> None       # what the retried pipeline does next
    def tick(self) -> None                             # each pipeline goes to its next state; the last one stays
    retried: list[int]
```

  A job with `child` is a trigger job. With `head_of` set and no plan left, a new sha gets one passing job named `test`. A job keeps its id across states and gets a new one after a retry. `GET pipelines/:id/jobs` and `trigger_jobs` give pages of 100. Any request to `jobs/:id/play` or `jobs/:id/retry` is recorded, and leaving the `with` block then fails the test.

- [x] **Step 1: Extend the fake server,** with a few tests of it in `test_gitlab_pipelines.py`, among them that a request to `play` fails the block. `_create` gives an MR `"head_pipeline": None`. The other users of the fake must pass unedited: `test_gitlab_commands.py`, `test_gitlab_changes.py`, `test_integrations_run_gitlab.py`, `test_tracker_gitlab.py`, `test_gitlab_run.py`.
- [x] **Step 2: Write the failing tests of `checks`,** calling the forge over the fake

```python
def test_checks_of_a_tied_pipeline(world):       # job, trigger job and outside status, with the links of Design §3
def test_no_pipeline_and_no_status_is_none(world):
def test_statuses_without_a_pipeline_are_the_checks(world):
def test_a_merged_results_pipeline_counts(world):        # its sha is another, parents (target, pushed)
@pytest.mark.parametrize("parents", [["c" * 40], [], None])      # None: the commit answers 404
def test_an_untied_pipeline_is_not_ready(world, parents):
    with pytest.raises(forge.ChecksNotReady, match="did not test the pushed commit a{12}$"): ...
def test_a_skipped_pipeline_is_not_ready(world):         # also when the commit has a passing status
```

Also: a 500 while reading the commit is a plain `HostError`, not `ChecksNotReady`; an untied pipeline's jobs are never requested; `trigger_jobs` answering 404 falls back to `bridges`, and any other error doesn't; 101 jobs over two pages; more than 1,000 jobs raise; each wrong shape of the request table raises; a pipeline with the wrong id raises; a child that answers 404 is not in this project, and its jobs are never requested; at most 20 children per call; no path outside `projects/<project>/` is requested, whatever ids or URLs a reply holds.

- [x] **Step 3: Write the failing tests of `checks_at`:** one test per row of C4's table. Among them:
  - the target branch's sha, which is a parent of the merged results commit, gives `([], [], ("pipeline <id>",))`;
  - an empty or wrong `sha` or `url` makes no request and gives `(None, None)`;
  - each read that fails, a missing connection and a missing token give `(None, None)`, never an exception;
  - commit statuses are never requested, and there is no `pipeline` row.
- [x] **Step 4: Run them.** pytest `test_gitlab_pipelines.py test_forge_gitlab.py`. Expected: FAIL
- [x] **Step 5: Implement `gitlab_pipelines.py`.** The order of reads: the MR; with no head pipeline, the statuses of its `sha`; otherwise the tie, then the jobs and trigger jobs, then `ChecksNotReady` for `skipped` with no rows, then the statuses, then the children of `children_to_read`. A child's jobs are read only after `GET pipelines/<child>` answered with that id. A 404 is told by `getattr(error, "kind", "") == "not_found"`. The module imports no client, not even for types.
- [x] **Step 6: Wire the forge.** `checks` and `checks_at` check `url` before a token is read, as L2's methods do. `Calls.retry` sends `POST pipelines/<id>/retry` with `{}`. Remove `checks` from `LATER`.
- [x] **Step 7: Run them again,** with `test_host_seams.py` and the fake's other users from Step 1, then the constraint checks. Expected: PASS

---

### Task 8: Logs and the retry

**Depends on:** Task 7

**Spec:** C5, C6, Design §6, §7.

**Files:**
- Modify: `agentflow/gitlab_pipelines.py`, `agentflow/forge_gitlab.py:332-339`, `agentflow/integrations.py:85`, `agentflow/tests/test_gitlab_pipelines.py`, `agentflow/tests/test_forge_gitlab.py`

**Interfaces:**
- Consumes: `gitlab_checks.handle`, `clean_log`, `seen_failure`; `Calls.trace`, `Calls.retry`; `forge.ManualJobFailed`.
- Produces: `gitlab_pipelines.failed_log` and `rerun` (C12); `GitLabForge.job_of`, `failed_log` and `rerun` (C5, C6). `integrations.GITLAB_NO_CI` no longer exists. The forge reads `lines` from `cfg.context.gate_output_lines`, so the world in `test_forge_gitlab.py` gets that value.

- [x] **Step 1: Write the failing log tests**

- `test_a_job_log`: the cleaned end of the trace. With a cut trace, the first line is `(This log was cut: its end is missing.)`.
- `test_a_redirected_trace_gives_the_fixed_line`: `(GitLab could not give this log: GitLab keeps this log in object storage, which agentflow does not read: <job link>)`, and the redirect's target gets no request.
- `test_a_child_pipelines_failed_logs`: two failed jobs, an allowed failure and a passing one give two `## <name>` headings; with `lines=10`, each job gives at most its even share, headings included, so the whole text has at most 10 lines. Twelve failed jobs give ten headings. One child job whose log can't be read has its fixed line, and the others stay.
- `test_a_child_elsewhere_gives_a_link`: a child that answers 404, and a trigger with no child, give one line with the parent pipeline's link and no other request.
- `test_the_pipeline_check_gives_the_yaml_error`, and `(GitLab gives no reason for this pipeline's status.)` when there is none.
- `test_failed_log_never_raises`: 401, 500, a missing connection, a wrong shape and an unknown link each give one line. The token is in none.
- `test_job_of_makes_no_request`: it answers without a token or connection, for a check rebuilt from its name and link alone.

- [x] **Step 2: Write the failing retry tests**

```python
def test_rerun_retries_each_pipeline_once_children_first(world):   # two failed jobs and a failed trigger, child id 9 > parent 3
    assert world.fake.retried == [9, 3]

@pytest.mark.parametrize("status, word", [("failed", "failed"), ("canceled", "was cancelled")])
def test_a_seen_manual_job_that_failed_stops_the_retry(world, status, word):
    with pytest.raises(forge.ManualJobFailed) as caught: ...
    assert str(caught.value) == (f"The manual job `deploy-review` {word} after a person started it. Retrying the pipeline "
                                 "could start it again, so agentflow did not.")
    assert caught.value.job.name == "deploy-review" and world.fake.retried == []
```

Also:
- the seen job has a new id; it is in the child; it is the trigger of a child that would be retried. No POST in any of them, also for the other pipelines of the call.
- A seen job that passed, or one in a pipeline that isn't retried, doesn't stop the retry.
- A failed trigger whose child is elsewhere retries the parent.
- Only links are read: checks rebuilt with `Check(name, "fail", link)` give the same requests.
- A `pipeline` check, a commit status and an unknown link make no request at all.
- The jobs are read again in this call, before the first POST.
- When the second POST fails, the first stays sent, the error is raised and nothing is sent twice.

- [x] **Step 3: Run them.** pytest `test_gitlab_pipelines.py test_forge_gitlab.py`. Expected: FAIL
- [x] **Step 4: Implement.** `gitlab_pipelines.failed_log` turns the error of one job into its line, and the forge does the same for an error before any job (session, URL). A job's pipeline comes from `GET jobs/:id`, which must carry that id. All pipelines are read and checked before the first POST. Delete `GITLAB_NO_CI`, and the last L3 rows of `LATER`.
- [x] **Step 5: Run them again,** with `test_host_seams.py`, then the constraint checks. `grep -rn GITLAB_NO_CI agentflow` finds nothing. Expected: PASS

---

### Task 9: The `ci` step watches GitLab

**Depends on:** Task 4, Task 8

**Spec:** Design §1, §5, §9; C2, C3, C8 (`ci_allowed_failures`), C12 (`_note_allowed`, `_awaits_pipeline`); "What this changes in L2's contracts" (C7).

**Files:**
- Create: `agentflow/ci_gitlab_lane.py`, `agentflow/tests/test_gitlab_ci_run.py`
- Delete: `agentflow/ci_unwatched_lane.py`
- Modify: `agentflow/ci_lane.py` (:48, :66, :109, :131-153, :236, :289-362, :488, :623-638, :823), `agentflow/pr_ci_lines.py`, `agentflow/ci_queue_lane.py` (only if needed, Step 6), `agentflow/tests/gitlab_fixture.py`, `agentflow/tests/test_gitlab_run.py`
- Modify, for the deleted file only: `docs/feature-map.md:265`, `ARCHITECTURES.md:332`

**Interfaces:**
- Consumes: `forge.ChecksNotReady`; the fake's `plan`, `tick`, `head_of`.
- Produces, in `ci_gitlab_lane.py`: `class CIGitLabLane` with `_note_allowed` and `_awaits_pipeline`; the pure helpers `host_name(forge: str) -> str` (the `HOST_LABELS` label of a GitLab forge, else `GitHub`), `none_yet(forge: str, url: str) -> tuple[str, str]` (what was missing, and the sentence after the minutes, `""` elsewhere) and `job_word(forge: str) -> str` (`a GitLab job`, `an Azure Pipelines build`, `a GitHub Actions job`).
- Produces, in `gitlab_fixture.py`: `setup` sets `fake.head_of` from the bare `origin`; `clock(monkeypatch, fake) -> None` replaces `ci_lane.time` as `test_ci.clock` does, but `sleep(s)` moves both clocks by `s` and calls `fake.tick()`, and reading them moves nothing. So one poll sees one state.

- [x] **Step 1: Write the failing whole runs** in `test_gitlab_ci_run.py`, with `poll_s: 30`, `appear_min: 2`, `timeout_min: 30` and `clock`

- `test_a_failed_job_is_fixed_and_the_mr_is_ready`, for both kinds of host: the first pipeline has a failed job. One `ci_round` with `action: fix`; the fix session's prompt holds the job's log; two pushed shas; the MR is ready; no `/merge` request.
- `test_no_pipeline_stops_the_run`: kind `ci_failed`, the MR stays a draft, and the text is C3's sentence with the MR's URL and the hint about the token's role.
- `test_an_untied_pipeline_never_makes_it_ready`: a passing pipeline of another sha. `ci_failed` with `GitLab's pipeline <id> did not test the pushed commit <12> after 2 minutes.`
- `test_a_pipeline_of_an_older_push_is_not_judged`: the MR still shows the old sha for two polls, then the new one with a passing pipeline: `done`.
- `test_a_commit_by_somebody_else_stops_the_run`: `ci_failed`, and the text says "GitLab still shows", not "GitHub".
- `test_a_conflicting_mr_takes_the_conflict_path`: an old, untied pipeline and `has_conflicts`: a `ci_synced` event and no `ci_failed` stop.
- `test_statuses_alone_wait_for_a_pipeline`: passing statuses make the MR ready only at 2 minutes; a pipeline that appears at 1 minute and fails is fixed; a failed status starts a fix round at the first poll.
- `test_a_pipeline_between_two_states` (Review Focus 1): no jobs and `created`, then all jobs passed and `running`, then `success`. Ready only after the third state.
- `test_a_yaml_error_reaches_the_fix_session`: one failed check, `pipeline`, with GitLab's text in the prompt.
- `test_an_allowed_failure_is_named`: no `ci_round`; one `ci_allowed_failures` event with sorted unique names; the MR description has "Allowed to fail, and failed: `audit`, `lint-docs`". A later push where nothing fails writes an empty list, and the line goes.
- `test_a_job_name_can_do_no_harm` (Review Focus 5): an allowed failure named with a backtick, a line break, `/merge` and an emoji is one inline-code span; no line of any text the fake received starts a quick action.
- `test_a_child_pipelines_logs_reach_the_fix_session`; for a child elsewhere the prompt has the link.
- `test_a_run_started_under_l2_goes_on`: a log that holds `ci_not_watched` and no `pr_marked_ready` is watched now, and the description no longer says "did not watch CI".
- `test_a_network_error_is_no_verdict`: one 500 between two good polls: `done`.
- `test_never_merges_even_when_listed`: `ci.auto_merge: [feature]` without `validate`: ready, no `pr_merged`, no `auto_merge_skipped`; `forge_github` isn't in `sys.modules` of a child process that ran the step, also with `vuln.dependency_review: true`.

- [x] **Step 2: Change the L2 tests that expected no watching** in `test_gitlab_run.py`:
  - `test_a_feature_run_ends_with_a_ready_mr`: no `ci_not_watched`, one `ci_watching`.
  - `test_a_closed_mr_stops_the_run`: the stop may now say "CI passed, but".
  - `test_a_reopened_mr_goes_on`: ends `done`, without the count of `ci_not_watched`.
  - `test_ci_evidence_without_validate`: names the default job `test`, and ends `done` with one `ci_evidence` event.
  - `test_ci_lines`: a later `ci_watching` drops the "did not watch" line, and only the last `ci_allowed_failures` counts. The Azure row stays.
- [x] **Step 3: Run them.** pytest `test_gitlab_ci_run.py test_gitlab_run.py`. Expected: FAIL
- [x] **Step 4: Implement the mixin and `ci_lane.py`.** `CILane` inherits `CIGitLabLane`.
  - `run_ci`: the unwatched branch goes. Merging needs a forge outside `integrations.GITLAB_KINDS` and `auto_merge.listed`, in both places that ask. The dependency review is `off` on Azure and on GitLab.
  - `_stale_head`: on a GitLab forge it always checks.
  - `_wait`: `ChecksNotReady` is caught before `HostError` and leaves `error` empty. Its text is kept per poll and used where `stale` is used for the stop's text, in the `appear_min` stop and in the watch's last reason, but not where `stale` skips the conflict path. Before a pass, `_awaits_pipeline(checks, waited)` sends it to the next poll. `_note_allowed` is called just before `pass` is returned.
  - `_ready` goes back to always saying "CI passed, but ". Texts that name GitHub use the three helpers.
- [x] **Step 5: Implement `pr_ci_lines.py`.** The names lose their backticks and go into inline code; an empty last list gives no line.
- [x] **Step 6: Run them again,** with `test_ci.py`, `test_ci_evidence_lane.py`, `test_ci_queue_lane.py`, `test_azure_lane.py`, `test_azure_ci_run.py`, `test_auto_merge.py`, `test_pr_sync.py`, `test_gitlab_changes.py`, `test_gitlab_commands.py` and `test_feature_map.py`, then the constraint checks. `wc -l agentflow/ci_lane.py` is at most 985, which leaves room for Task 10. If it is more, move the Azure-only `_record_policies` unchanged to `CIQueueLane` in `ci_queue_lane.py`, which holds the other Azure polls. Expected: PASS

---

### Task 10: Manual jobs and the retry, in whole runs

**Depends on:** Task 9

**Spec:** Design §4, §7; C5, C7, C8 (`ci_manual_seen`), C12 (`_note_manual`, `_seen_manual`, `_manual_wait`).

**Files:**
- Modify: `agentflow/ci_gitlab_lane.py`, `agentflow/ci_lane.py` (`_wait`, `_rerun`), `agentflow/tests/test_gitlab_ci_run.py`

**Interfaces:**
- Consumes: `forge.ManualJob`, `forge.ManualJobFailed`, `Check.held`, `Check.manual`; `hitl.raise_hitl(..., human_only=True)`; `ci_lane._needs_evidence`, `_end_hold`.
- Produces: the three remaining methods of `CIGitLabLane`.

- [x] **Step 1: Write the failing whole runs**

- `test_a_manual_job_stops_the_run`: `deploy-review` is required and unstarted. Kind `ci_manual_job`, key `ship/ci`, no questions, and the text "The pipeline waits for the manual job `deploy-review`, which agentflow never starts. Start it in GitLab, then approve this stop." with the pipeline's link. The MR is a draft. `ci_manual_seen` is in the log before the stop, once.
- `test_a_person_starts_it_and_approves`: the run goes on to a ready MR. Approving without starting it stops again, and writes no second `ci_manual_seen`.
- `test_a_person_acts_between_two_polls` (Review Focus 2): the job is `manual` in one poll and `running` in the next: no stop, `done`. Approving while the job runs waits for it.
- `test_a_second_manual_job_later` (Review Focus 3): the second stop names only the second job.
- `test_the_runner_never_settles_it`: with every `autonomy` setting that settles a `blocked` stop, and `resolve_kinds: {ci_manual_job: 2}` unvalidated: the stop waits for a person, and no resolver session starts.
- `test_a_manual_job_in_a_child`: the text names the job and the trigger, with the child pipeline's link. An unstarted optional job of that child isn't asked for.
- `test_an_optional_manual_job_named_as_evidence`: `verify.evidence: ci` with the optional job in `ci_checks`: the same stop. With `evidence: local`, or when the job isn't named: ready, no stop.
- `test_a_failure_is_fixed_before_a_manual_job`: a failed job and a waiting manual job: a fix round and no `ci_manual_job` stop for that commit.
- `test_a_stop_during_the_watch_ends_the_hold`: `timeout_min` passed before the pipeline blocks: one `run_held`, one `run_hold_ended`, and it comes before the stop.
- `test_a_flake_is_retried_once_per_pipeline`: the fix session changes nothing: `retried` has one id, one `ci_round` with `action: rerun`, then `done`. The same for a pipeline somebody cancelled (Review Focus 4), which without `after_retry` ends in a `ci_failed` stop after `ci.rerun_rounds`.
- `test_a_started_manual_job_that_failed_is_not_retried`, for `failed` and `canceled`, in the parent and in a child: the kind is `ci_failed`, the text is Task 8's, `retried` is empty and there is no `rerun` round. Once more after the runner was replaced: build the run and executor again from the state directory between the stop for the manual job and the failure.
- `test_a_retry_that_gitlab_refuses`: a 403 gives the existing `blocked` stop.
- `test_nothing_to_retry_still_uses_a_round`: a failed commit status alone: no POST, the round is recorded, and the run ends in a stop.

Each test runs under the fake's rule that no single job is ever started.

- [x] **Step 2: Run them.** pytest `test_gitlab_ci_run.py`. Expected: FAIL
- [x] **Step 3: Implement `_note_manual` and `_seen_manual`.** A job is known by `pipeline` and `name`. A malformed row in an old event is skipped.
- [x] **Step 4: Implement `_manual_wait`.** It answers `no` when a check failed or a pending one isn't `held`. "Two polls agree" means the same set of `(pipeline, name)` as in the poll just before, so `_wait` calls it on every poll, with `[]` when nothing was read, and any `no` forgets the last set. Before it raises the stop it ends an open hold (`run.state["hold"]`) and forgets the set. A child's job reads "the manual job `x` in the child pipeline of `trigger`"; several jobs are joined in one sentence. Names lose their backticks, as in the description.
- [x] **Step 5: Change `_wait` and `_rerun`.** `_wait` calls `_note_manual` and then `_manual_wait` right after the read and before its first verdict: `again` goes to the next poll, `stopped` returns the stopped verdict with `held = False`. A failure whose only pending checks are `held` is a `fail`. `_rerun` passes `seen_manual` only when it holds a job, and turns `ManualJobFailed`, caught before `HostError`, into `_ci_stop` with its text.
- [x] **Step 6: Run them again,** with `test_ci.py`, `test_ci_queue_lane.py` and `test_ci_manual_stop.py`, then the constraint checks. `wc -l agentflow/ci_lane.py` is at most 1,000. Expected: PASS

---

### Task 11: CI as the verify evidence

**Depends on:** Task 3, Task 10

**Spec:** Design §5, §8, §10 (`validate`); C4, C9.

**Files:**
- Modify: `agentflow/config_validate_gitlab.py:77` (`LATER_EVIDENCE` and its row), `agentflow/tests/test_validate_gitlab.py`, `agentflow/tests/test_gitlab_ci_run.py`

**Interfaces:**
- Consumes: `ci_evidence.judge`, `effective_ci_paths`, `GitLabForge.checks_at`.
- Produces: `verify.evidence: ci` is accepted on both GitLab forges.

- [x] **Step 1: Write the failing tests**

In `test_validate_gitlab.py`: `evidence: ci` with a non-empty `ci_checks` gives no error on both kinds; with an empty `ci_checks` the general error stays; the other four L2 errors stay.

In `test_gitlab_ci_run.py`, all with `verify.evidence: ci`:
- `test_a_named_job_is_the_evidence`: `ci_checks: ["test 1/2", "test 2/2"]`: one `ci_evidence` for the pushed sha, app `gitlab-ci`, and no full local verify.
- `test_an_untied_pipeline_is_never_evidence`: a pipeline that is tied for `checks` and untied when `checks_at` reads it gives `ci_evidence_missing` with `unproven: ["pipeline <id>"]`, and the full local run stands in.
- `test_an_outside_status_is_never_evidence`: `ci_checks` names a passing commit status: `ci_evidence_missing` and the full local run (D38).
- `test_an_allowed_failure_does_not_meet_the_evidence`: a failed `allow_failure` job named in `ci_checks` starts a fix round with its log.
- `test_a_change_to_the_ci_files_runs_the_full_suite`, for both kinds of host: the build changes `.gitlab/ci/test.yml`; the local verify runs at the full tier, and the audit doesn't leave it to CI.
- `test_a_fix_can_not_edit_the_ci_files`: a fix session that writes `.gitlab-ci.yml` is refused as a forbidden path, and nothing is pushed.

- [x] **Step 2: Run them.** pytest `test_validate_gitlab.py test_gitlab_ci_run.py`. Expected: FAIL (`validate` refuses the setting; the runs may pass already, because they skip `validate`)
- [x] **Step 3: Implement:** delete `LATER_EVIDENCE` and its row. A run that fails here is a bug in Task 7, 9 or 10: fix it there and add the missing test beside that task's tests.
- [x] **Step 4: Run them again,** with `test_ci_evidence.py` and `test_ci_evidence_lane.py`, then the constraint checks. If `test_gitlab_ci_run.py` nears 1,000 lines, move this task's runs to `test_gitlab_ci_evidence_run.py`. Expected: PASS

---

### Task 12: Full-run proofs, docs and version

**Depends on:** Task 6, Task 11

**Spec:** "Success criteria", Design §12 and §13, "Security".

**Files:**
- Modify: `agentflow/tests/test_gitlab_ci_run.py`, `agentflow/tests/test_gitlab_run.py`, `agentflow/tests/test_windows_e2e.py:97`, `agentflow/tests/test_integrations_run_gitlab.py:522`
- Modify: `docs/feature-map.md:257-265`, `docs/agentflow-playbook.md`, `ARCHITECTURES.md:331-332`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py:27`

**Interfaces:**
- Consumes: everything above. Produces nothing new.

- [x] **Step 1: Write the proofs**

- `test_a_ci_run_leaks_no_token`: extend `test_a_run_leaks_no_token`'s checks to a run with a failed job whose log prints the token, a fix, and a retry. The sentinel is in no log file, event, argv, prompt, request path or body, nor in the environment of the fake agent or a gate.
- `test_a_ci_run_calls_no_gh`: the same run, with the recording `gh`.
- `test_a_ci_run_stays_in_its_project`: every request path is `/api/v4/user` or below this project, though replies carry `web_url`, `target_url` and a child elsewhere.
- `test_absent_when_off` also expects `gitlab_pipelines` not to be loaded.
- `test_windows_e2e.py`: the GitLab run ends `done` after a passing pipeline, with one `ci_watching`. It is skipped here, so only CI's `windows` job proves it; say so in the step's result.

- [x] **Step 2: Run them.** pytest `test_gitlab_ci_run.py test_gitlab_run.py test_integrations_run_gitlab.py test_windows_e2e.py`. Expected: PASS, the Windows tests skipped. A failure is a bug in an earlier task: fix it there.
- [x] **Step 3: Update the docs**
  - **Feature map**, entry `gitlab` (the id stays): the run watches the pipeline, fixes failures, stops for a manual job, and never merges; the eighth doctor row; code links to `gitlab_pipelines.py` and `ci_gitlab_lane.py`.
  - **Playbook §12:** remove the "did not watch CI" row (:733), and "leave `verify.evidence` at `local`" (:732). New rows: `ci_manual_job` and what to do; "no pipeline" with the token's role; a pipeline that isn't tied; passing outside statuses that wait for `ci.appear_min`; an object-storage log. The retry's two gaps: a manual job started before the run first saw it, and one that fails just before the retry. Line :745 says that merging and issues come later.
  - **Playbook §14:** `verify.evidence` and `verify.ci_checks` on GitLab (a job's exact name, such as `test 1/3`; never an outside status), the GitLab floor of `verify.ci_paths`, and what `ci.appear_min` means there. Correct :966 and :968 where they say CI isn't read.
  - **`ARCHITECTURES.md`:** the two new modules, and the CI step on GitLab. `CLAUDE.md` doesn't change: no seam rule does.
  - **`docs/large-files.md`:** the counts of files this change made shorter.
  - `docs/plans/` and the specs of issues 279 and 280 are records: leave them.
- [x] **Step 4: Changelog and version.** Under `## [Unreleased]`:
  - Added: CI on GitLab: a run watches the merge request's pipeline, fixes failed jobs and marks the MR ready when CI passed on the pushed commit. The stop `ci_manual_job`. `verify.evidence: ci` on GitLab. `doctor`'s `gitlab ci config` row.
  - Changed: a GitLab project with no CI now stops as `ci_failed` after `ci.appear_min`.

  Then follow `CLAUDE.md` "Changelog and versions": the next free number, at least **3.111**, in `pyproject.toml` and `pack.py`. Check `git show origin/main:pyproject.toml` first.
- [x] **Step 5: Run the final checks.** These existing files must pass and have no edit: `git diff --stat 5bffa4f8 --` with the files of the third line prints nothing.

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_checks.py agentflow/tests/test_gitlab_pipelines.py agentflow/tests/test_gitlab_ci_run.py agentflow/tests/test_gitlab_run.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_gitlab_http.py agentflow/tests/test_ci_manual_stop.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_evidence.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_host_seams.py agentflow/tests/test_windows_e2e.py agentflow/tests/test_forge.py agentflow/tests/test_inbox_view.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_ci_queue_lane.py agentflow/tests/test_azure_ci_run.py agentflow/tests/test_azure_lane.py agentflow/tests/test_azure_merge_run.py agentflow/tests/test_azure_pr_sync_run.py agentflow/tests/test_azure_repos_run.py agentflow/tests/test_auto_merge.py agentflow/tests/test_merge_stages.py agentflow/tests/test_pr_sync.py agentflow/tests/test_sync.py agentflow/tests/test_forge_github_ghe.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .                               # All checks passed!
bin/agentflow validate                                # 0 warnings
git diff --stat 5bffa4f8 -- agentflow/tests/fixtures  # empty
git diff --numstat 5bffa4f8                           # no file over 1,000 lines grew, none crossed it
```

- [x] **Step 6: Name what is left for a person** in the step's result summary, for the MR's description: the security paths for `overlays.security.when_paths` (spec "For a person to do"), and that none of the checks by hand was run, so each fallback is in use.
