# Spec: GitLab L3: watch CI, fix failed jobs and stop for manual jobs — V1

Status: proposed

**Depends on:** issue-280

Module `issue-281`, from GitHub issue #281. It is slice **L3** of the approved [`agentflow-gitlab.md`](agentflow-gitlab.md)
("the GitLab spec": §4 "CI", §8, "Checks by hand", and D9–D11, D13, D19, D26). That spec settles what is built. This one
settles how L3 fits the code at `3cd69f2f`, where the line numbers come from. D1–D6 are the answers to the six idea
questions, D7–D11 were taken as settled with them, and D12–D30 are derived from the issue, the GitLab spec and the code.
D31–D37 come from the API review, and D38–D39 are the developer's answers to the two questions it left open.

In short:

- A run on a GitLab repository now waits for the merge request's (MR's) pipeline. It fixes failed jobs, retries flaky ones,
  and marks the MR ready only when the pipeline passes.
- A pipeline counts only when the API proves that it tested the commit the runner pushed. Anything else is ignored.
- When only a required manual job is left, the run stops as `ci_manual_job` and names the job. agentflow never starts a
  manual job, and never retries a pipeline when that could start one again.
- `verify.evidence: ci` works on GitLab. Only a job of the MR's pipeline can meet a name, never a commit status (D38).
- A GitLab project with no CI used to end with a ready MR. It now stops as `ci_failed` (D2).
- Merging (L4) and issues (L5) are still refused.

## Objective

**The problem.** Since L2 a run opens a GitLab MR and marks it ready without looking at its pipeline. An MR can be "ready"
while its pipeline is failing, and the reviewer has to notice.

**Who benefits:** a developer whose code is on `gitlab.com` or a self-managed GitLab, who gets an MR whose pipeline has
passed. L4 builds on the evidence and on the proof that a pipeline belongs to a commit.

**What "done" means:** on the fake server, for `gitlab.com` and for an Enterprise host, a feature run whose first pipeline
has a failed job fixes it, pushes, sees the next pipeline pass and marks the MR ready.

## Assumptions

1. L2 is merged, with the contracts C1–C8 of [`agentflow-issue-280.md`](agentflow-issue-280.md).
2. A run that L2 already finished stays finished. A run that L2 started and that hasn't reached its `ci` step watches CI
   once it goes on with this version.
3. **The checks by hand on a real server were not run** (D1). L3 is built on the fallbacks, listed in "Checks by hand".
4. These GitLab facts were read in its public docs on 2026-12-25 and not tried on a server:
   - the job statuses are `canceled`, `canceling`, `created`, `failed`, `manual`, `pending`, `preparing`, `running`,
     `scheduled`, `skipped`, `success`, `waiting_for_callback` and `waiting_for_resource`;
   - a pipeline's job list leaves out jobs that were retried;
   - `trigger_jobs` replaces `bridges` from 19.2 on;
   - retrying a pipeline "retries failed or canceled jobs", and has no effect when there are none;
   - no field of a finished job says that it was manual.
5. These are not in the docs we could read. None has to be true for the code to be safe:

| Assumed | If it is wrong |
|---|---|
| A pipeline's job list leaves out its trigger jobs | rows are matched by id, so a job in both lists counts once |
| A pipeline that waits only for a required manual job has the status `manual` | the run waits until `ci.timeout_min`, then stops as `ci_failed` |
| Retrying a parent pipeline doesn't retry its child's jobs | the child is retried twice at most, inside one of the `ci.rerun_rounds` |
| Retrying a pipeline may start a manual job that failed earlier | D4 costs a stop that wasn't needed |
| The commit status list may hold CI jobs too | those rows are dropped by id |

## What changes

| On a GitLab forge | Today (L2) | After L3 |
|---|---|---|
| The `ci` step | records `ci_not_watched`, marks the MR ready | watches, fixes, retries, then marks the MR ready |
| A project with no pipeline | a ready MR | stops as `ci_failed` after `ci.appear_min`; the MR stays a draft |
| The MR description | "agentflow did not watch CI for …" | the CI rounds, and the failed jobs that were allowed to fail |
| `verify.evidence: ci` | a `validate` error | works |
| A change to `.gitlab-ci.yml` | not a CI path unless the pack says so | always runs the full local suite with `verify.evidence: ci` |
| `doctor` | seven GitLab rows | an eighth, `gitlab ci config` |

Nothing changes for a repository on GitHub, GitHub Enterprise or Azure. Every `explain` golden file stays as it is, and
there is no new config key.

## Contracts

### Contracts this module provides

**C1. `forge.Check` says why a check is waiting.** Three new fields, each with a default, so GitHub and Azure code and
every existing `Check(...)` call stay as they are:

```python
@dataclass(frozen=True)
class ManualJob:
    pipeline: int       # the pipeline that holds the job (the child's, for a job of a child)
    job: int
    name: str
    required: bool      # False when the job has `allow_failure`
    trigger: str = ""   # the trigger job's name, for a job of a child pipeline

# on Check
manual: tuple[ManualJob, ...] = ()  # manual jobs of this check that nobody has started
held: bool = False                  # pending, and nothing moves it until a person acts
allowed: bool = False               # it failed, and the pipeline allows that (its bucket is `skipping`)
```

`ManualJob` stands before `Check` in `forge.py`. A trigger job that is itself manual is a `ManualJob` of the parent
pipeline, with `trigger=""`. A trigger's check carries its blocked child's unstarted manual jobs, required or not. GitHub
and Azure never set the three fields.

**C2. `forge.ChecksNotReady(HostError)`.** `checks` raises it when there is no pipeline that counts yet and there is a
reason to give. The text is one line for a person, without a full stop. A plain `HostError` keeps its meaning: the host
couldn't be read, which says nothing about the code.

`_wait` catches it before `HostError` and treats it as "no checks yet":

- It runs on the `ci.appear_min` clock, and the stop is `<reason> after <n> minutes.`
- The conflict path still runs first. A conflicting MR may still show the pipeline of an older push, so the reason must not
  hide the conflict, as a stale head does today.
- During the `ci.watch_max_h` watch it is no verdict, and its text is the reason the last stop gives.

| Reason | When |
|---|---|
| `GitLab's pipeline <id> did not test the pushed commit <12 characters of the sha>` | the pipeline isn't tied (Design §1) |
| `GitLab's pipeline <id> was skipped and has no jobs` | `[ci skip]` |

**C3. `Forge.checks(wt, url) -> list[Check] | None` on GitLab**, for the MR's head commit as this call's own MR read gives
it:

| The MR | Result |
|---|---|
| a tied head pipeline | one check per job, trigger job and commit status, then the `pipeline` check if Design §2 asks for it |
| no head pipeline, some commit statuses | the statuses' checks; passing ones pass only after `ci.appear_min` (D39) |
| neither | `None`; the stop is "GitLab reported no pipeline for `<url>` after `<n>` minutes. If the project has one, check that the token's role may see pipelines." |
| a pipeline that doesn't count | `ChecksNotReady` |
| anything that can't be read, or has the wrong shape | another `HostError` |

A name has its unprintable characters removed and is cut to 200 characters, as `ci_evidence` does. Every comparison of
names uses that form. A name that is empty after that is a wrong shape.

**C4. `Forge.checks_at(wt, sha, *, url="") -> CommitChecks` on GitLab** never raises. `statuses` is always `[]` or None,
and the commit statuses are not rows of `check_runs` either (D38, Design §8). `checks_at` doesn't read them.

| Case | Result |
|---|---|
| the MR's `sha` is `sha`, and its head pipeline is tied | `(rows, [])`: one row per job and trigger job |
| the MR's `sha` is `sha`, and there is no head pipeline | `([], [])` |
| the head pipeline isn't tied, or the MR's `sha` is another commit | `([], [], ("pipeline <id>",))` |
| the same, with no head pipeline | `([], [])` |
| `sha` or `url` isn't usable (nothing is requested), or any read fails | `(None, None)`, which `judge` reads as pending |

- **The MR's `sha` has to be `sha`.** The parent check alone isn't enough: a merged results commit also has the *target*
  branch's commit as a parent, so the MR's pipeline would count as the target's.
- A row is `{"id", "name", "status", "conclusion", "app", "url"}`. The `pipeline` check has no row here.
- `url` is the link of Design §3, or `""` when that is longer than 200 characters. `ci_evidence` cuts at 200, and a cut
  link could name another job.

**C5. `Forge.rerun(wt, checks, *, seen_manual: Sequence[ManualJob] = ()) -> None`.** GitHub and Azure accept and ignore
`seen_manual`. `ci_lane` passes it only when it holds a job, so the call for the other hosts doesn't change.

- On GitLab only the checks' links are read, because the evidence path rebuilds a check without its other fields. A link
  `job_of` doesn't know is skipped. With nothing to retry it returns without a request.
- When a seen job has failed or was cancelled in a pipeline that would be retried, it raises
  `ManualJobFailed` **before any POST**. So it does when the seen job is the trigger of a child that would be retried.
- The retries go out one per pipeline: children first, then by ascending id. If one fails, the earlier ones stay sent, the
  error is raised and none is repeated.

```python
class ManualJobFailed(HostError):       # forge.py
    def __init__(self, message: str, job: ManualJob) -> None: ...   # `message` is the stop's whole text (Design §7)
```

**C6. `job_of(check) -> str | None` and `failed_log(wt, check) -> str` on GitLab.** Neither raises.

- `job_of` makes no request and reads only `check.link`. It answers for exactly the links of Design §3 that agentflow
  builds for this repository, and None for any other:

| Link of | `job_of` | `failed_log` |
|---|---|---|
| a job | `<id>` | the end of its log |
| a trigger job | `trigger-<job id>` | the child's failed jobs (Design §6) |
| `pipeline` | `pipeline-<id>` | GitLab's YAML error, or `(GitLab gives no reason for this pipeline's status.)` |

- A log that can't be read is one line, `(GitLab could not give this log: <text>)`. The text is the client's own, or for a
  redirect `GitLab keeps this log in object storage, which agentflow does not read: <job link>`.
- A log whose end wasn't read starts with the line `(This log was cut: its end is missing.)`.

**C7. The stop kind `ci_manual_job`.** It joins `config.NEVER_RESOLVED`, **and is raised with `human_only=True`**.
`NEVER_RESOLVED` alone only makes `validate` refuse the kind in `autonomy.resolve_kinds`; the mark is what the runner reads.

- Its `key` is the `ci` step's. It has no questions, so `agentflow approve` clears it and starts the watch again with fresh
  rounds.
- Its text names each manual job, the trigger job for one in a child pipeline, and the link of each pipeline that waits
  (Design §4).
- The inbox title is "CI waits for a manual job".

**C8. Two events.** Both get a row in `state.REQUIRED` with all their fields, and no handler.

| Event | Fields | Written |
|---|---|---|
| `ci_manual_seen` | `key`, `pipeline` (int), `jobs`: a list of `{"id": int, "name": str, "required": bool, "trigger": str}` | when a poll shows an unstarted manual job the log doesn't hold yet: one event per pipeline, with the new jobs only |
| `ci_allowed_failures` | `key`, `sha`, `jobs`: sorted names, each once | when the checks pass and the names differ from the last event's; no event counts as an empty list |

- A seen job is known by `pipeline` and `name`. `pipeline` is the one that holds the job, so the child's for a child's job.
  The event is written before the poll's verdict, so every stop comes after it.
- `ci_allowed_failures` may hold an empty `jobs`: a later push or retry has no such failure any more. The MR description
  shows the last event only, and nothing when its list is empty. It is written before the description is.

**C9. The `verify.ci_paths` floor.** `ci_evidence.GITLAB_CI_PATHS_FLOOR = (".gitlab-ci*.yml", ".gitlab-ci/**",
".gitlab/ci/**")`. `effective_ci_paths(pack_paths, host)` keeps its signature and adds it after `CI_PATHS_FLOOR` when `host`
is `gitlab` or `gitlab_enterprise`. A pack can't remove it. `*` doesn't cross a `/`, so the first pattern matches in the
repository's root only.

**C10. `gitlab_http.trace`**, the only read that isn't JSON:

```python
TRACE_READ_MAX = 64 * 1024 * 1024
TRACE_KEEP = 1024 * 1024
TRACE_SECONDS = 120

def trace(conn: GitLabConnection, token: str, path: Sequence[str]) -> tuple[str, bool]: ...
# host_http.py: the same round trip as `exchange`, but it keeps the end of the reply
def exchange_end(request, keep: int, read_max: int, seconds: float, fail: Fail, *, direct: bool = False
                 ) -> tuple[int, http.client.HTTPMessage, bytes, bool]: ...
```

- It returns the last `TRACE_KEEP` bytes of the log as text, and whether its end was reached. The end wasn't reached when
  `TRACE_READ_MAX` or `TRACE_SECONDS` ran out first; that is no error. An empty log is `("", True)`.
- Bytes that aren't UTF-8 are replaced. The token is redacted before the text is cut to `TRACE_KEEP`.
- Path rules, the host check, the single retry on a 429 and the errors are those of `get`. No kind is added.
- A redirect is `GitLabError("moved")`, as for any project read, and is never followed. Only `failed_log` reads that as
  object storage: a project that really moved has already failed the MR read before it.

**C11. The doctor row `gitlab ci config`**: `doctor_gitlab.gitlab_ci_row(cfg: Config, conn: GitLabConnection, token: str,
project: str) -> Check`, after `gitlab git auth`. It never fails, only `ok` or `warn` (Design §10).

**C12. Inside the module.** `gitlab_pipelines.py` gets four functions, all bound to this repository's project:

```python
class Calls(NamedTuple):
    get: Callable[[Sequence[str]], object]            # a path below projects/<project>
    pages: Callable[[Sequence[str]], list[object]]
    trace: Callable[[int], tuple[str, bool]]          # a job id
    retry: Callable[[int], None]                      # a pipeline id; the only write

def checks(calls: Calls, project_url: str, iid: int) -> list[Check] | None: ...
def checks_at(calls: Calls, project_url: str, iid: int, sha: str) -> CommitChecks: ...    # raises; the forge catches
def failed_log(calls: Calls, project_url: str, handle: str, link: str, lines: int) -> str: ...
def rerun(calls: Calls, project_url: str, checks: Sequence[Check], seen: Sequence[ManualJob]) -> None: ...
```

- So it can't name another project, and there is no function through which it could start a single job.
- It doesn't import `gitlab_http`, not even for types: the seam test counts such an import too. It tells a 404 by the
  error's `kind`, read with a default.
- `project_url` is the forge's own `https://<host>/<path>`, built from `origin`. `lines` is `context.gate_output_lines`.

`ci_gitlab_lane.CIGitLabLane` is a mixin of `CILane`. On another host each method does nothing and answers with its empty
value:

| Method | Does |
|---|---|
| `_note_manual(key, checks) -> None` | writes `ci_manual_seen` |
| `_seen_manual() -> tuple[ManualJob, ...]` | every job of the run's `ci_manual_seen` events |
| `_manual_wait(key, url, checks) -> Literal["no", "again", "stopped"]` | cases 2 and 3 of Design §4: `again` on the first poll that shows one, `stopped` once the stop is raised |
| `_note_allowed(key, checks) -> None` | writes `ci_allowed_failures` |
| `_awaits_pipeline(checks, waited_min) -> bool` | D39: True when `job_of` knows none of the checks and `waited_min` is below `ci.appear_min`; `_wait` then doesn't pass yet |

**What this changes in L2's contracts** (`agentflow-issue-280.md`):

| L2 | Now |
|---|---|
| C4's rows for `checks`, `checks_at`, `job_of`, `failed_log` and `rerun` | C3–C6 here |
| C6's `GITLAB_NO_CI` | deleted; the other texts stay |
| C7's `ci_lines` | keeps its signature; adds the allowed failures, and drops the "did not watch" line after a later `ci_watching` |
| C8's error for `verify.evidence` | gone; the other four stay |

No other spec's "Contracts this module needs" names `issue-281` (checked 2026-12-25). L4–L7 have no spec yet.

### Contracts this module needs

- From L2: `forge_gitlab`'s URL check, project path and MR read; `gitlab_http.get`, `send` and `pages`; `pr_head`,
  `mark_ready` and `pr_mergeable`.
- From the CI code: `ci_lane`'s watch, fix and evidence loop; `ci_evidence.judge`; `hitl.raise_hitl`.
- From GitLab, REST v4 on the run's own project. Lists are read with `pages`:

| Request | For | Read from the reply |
|---|---|---|
| `GET merge_requests/:iid` | the head commit and the head pipeline | `iid`, `sha`, `head_pipeline` (null, or its `id`, `sha`, `status`) |
| `GET repository/commits/:sha` | the parents, when the pipeline's commit isn't the pushed one | `parent_ids` |
| `GET pipelines/:id` | the YAML error, and whether a child is in this project | `id`, `status`, `yaml_errors` |
| `GET pipelines/:id/jobs` | the jobs | `id`, `name`, `status`, `allow_failure` |
| `GET pipelines/:id/trigger_jobs`, or `bridges` after a 404 | the trigger jobs and their children | the same, and `downstream_pipeline` (null, or its `id`) |
| `GET repository/commits/:sha/statuses` | results that outside tools posted | `id`, `name`, `status`, `allow_failure`, `target_url` |
| `GET jobs/:id` | the pipeline a job is in, for a retry | `id`, `pipeline.id` |
| `GET jobs/:id/trace` | the log | text (C10) |
| `POST pipelines/:id/retry`, with `{}` | the retry; the only write L3 adds | nothing |
| `GET projects/:id`, by `doctor` only | the CI file's path | `ci_config_path` |

A field that is missing or has the wrong type is a wrong shape, with these exceptions. An `allow_failure` that isn't `true`
counts as false, so the job is required. A `yaml_errors` or `target_url` that isn't usable text counts as absent. An `id` is
a positive integer, never a boolean, a `sha` is 40 hex characters, and an object asked for by id must carry that id.

## Design

### 1. Which pipeline counts

Only the MR's `head_pipeline` is looked at (D9). It counts when both of these hold:

1. **The MR's head is the commit the runner pushed last.** `ci_lane._stale_head` checks this today only for an early draft
   or a synced PR. On GitLab it always checks. `_adopt_head` keeps its rule: a merge of the target alone is accepted, and
   any other commit by someone else isn't, so the run stops as `ci_failed` with that reason instead of judging it.
2. **The pipeline tested that commit.** Its `sha` equals the MR's `sha`, or the commit it names has the MR's `sha` in its
   `parent_ids`. The second case is a merged results pipeline (Premium).

If the second can't be shown, because the parents don't match or the commit answers 404, `checks` raises `ChecksNotReady`
with a reason such as "GitLab's pipeline 4711 did not test the pushed commit 1a2b3c4d5e6f". The run keeps polling, and after
`ci.appear_min` stops as `ci_failed` with that reason. This holds for `verify.evidence: local` and `ci` alike (D3). A
network error while reading the commit stays a plain `HostError`.

`checks_at` applies the same rule to the `sha` it is given, and that `sha` has to be the MR's own (C4).

**No pipeline.** When `head_pipeline` is null, the commit's statuses are read. If there are none either, `checks` returns
`None`, and after `ci.appear_min` the run stops with "GitLab reported no pipeline for" and the MR's URL (D2). A pipeline with the status
`skipped` and no jobs, which `[ci skip]` causes, is the same, with that as its reason. GitLab hides `head_pipeline` from a
token that can't view pipelines, so the stop also says to check the token's role.

**Statuses but no pipeline** (D39). The statuses are then the checks. A failed one is acted on at once. Passing ones count
as not settled until `ci.appear_min`, measured from the start of each wait, so a pipeline that appears late is still
watched. A project that uses only outside tools waits that long on each push, and then passes. `ci_lane` tells this case
without a new `Check` field: `job_of` knows none of the checks (C12).

An MR that conflicts with its target may get no pipeline, or may still show the pipeline of an older push. The existing
conflict path of `_wait` handles both: `ChecksNotReady` doesn't skip it (C2).

### 2. From jobs to checks

One check per job, named like the job, in the GitLab spec's buckets:

| Job status | Bucket |
|---|---|
| `success` | `pass` |
| `failed` | `fail`; with `allow_failure`, `skipping` and `allowed` |
| `canceled` | `cancel` |
| `skipped` | `skipping` |
| `manual` | `pending`; with `allow_failure`, `skipping`. Both carry `manual` |
| anything else, known or not | `pending` |

- **Trigger jobs** follow the same table with their own status. A trigger that doesn't wait for its child is `success` at
  once, so the child's result doesn't count, as in GitLab itself. A trigger with the status `manual` that already has a
  child isn't an unstarted job: it shows its child's status, and Design §4 looks into the child.
- **Commit statuses** of the pushed commit follow the same table. A row whose id is a known job is dropped. So is a row
  whose status is none of `pending`, `running`, `success`, `failed`, `canceled` and `skipped`. Next to a head
  pipeline, a status left from another pipeline of the same commit can only hold the MR back in `checks`, never pass it. A
  status never meets a name in `verify.ci_checks` (D38). Without a head pipeline, passing statuses pass only after
  `ci.appear_min` (D39).
- **Same name twice:** each row counts. All must pass.
- **The `pipeline` check.** The pipeline's own status is a second opinion. If every row is good but the pipeline is neither
  `success` nor `skipped`, one more check named `pipeline` carries the pipeline's bucket. A pipeline with no rows at all
  has only this check. If it failed, its report is GitLab's YAML error.
- **Too many.** More than 1,000 jobs is a client error, so the run waits until the time limit and stops with that text.
- A reply with the wrong shape (no integer id, no name, a list that isn't one) is a `HostError`, never a pass.

### 3. Links

Every link is built from `origin` and integer ids:

| Check | Link |
|---|---|
| a job | `<project>/-/jobs/<id>` |
| a trigger job | `<project>/-/pipelines/<parent id>#trigger-<job id>` |
| `pipeline` | `<project>/-/pipelines/<id>` |
| a commit status | its `target_url`, only if it is plain `https`, printable, at most 500 characters and not a link `job_of` reads |

The evidence path rebuilds a `Check` from its name and link alone, so the link has to say which log to read. `ci_evidence`
cuts a link at 200 characters, and a cut link could name another job. So `checks_at` leaves a longer link out, and the
report then gives the job's name without its log. A commit status is never something `job_of` recognises, and its link is shown but never requested.

### 4. Manual jobs

**When only a person can go on.** A pure rule in `gitlab_checks.py` marks pending checks as `held`. It does so when all of
these are true:

- at least one required manual job is unstarted, or a trigger's child is blocked (below);
- every other unfinished row is `created`, so it is waiting for an earlier stage;
- the pipeline's own status is `manual`, or a blocked trigger keeps it running.

**A blocked child** (D5). When a trigger job is unfinished and nothing else is active, its child is read: the pipeline and
its jobs, one level deep, in the same project, at most 20 children per poll. The child is blocked when its status is
`manual`, it has an unstarted required manual job, and its other unfinished jobs are `created`. The trigger's check then
carries the child's manual jobs. A child in another project, or a blocked grandchild, isn't recognised, and the run waits
until its time limit.

**What `_wait` does**, in this order, once every pending check is `held`:

1. A check failed: the verdict is `fail`, as if nothing were pending. A fix brings a new pipeline anyway, so nobody is
   asked to start a job on a commit that is already broken.
2. A required manual job is left, or a trigger with a blocked child: stop as `ci_manual_job`.
3. Nothing is pending, `verify.evidence: ci` still needs its evidence, and an unstarted optional manual job is named in
   `verify.ci_checks`: the same stop (D6). Without this the evidence loop would wait for it until the time limit.

Two polls in a row must agree before the stop. GitLab updates a pipeline's status a moment after its jobs, and one extra
`ci.poll_s` is cheaper than a stop nobody needed.

**The stop** reads, for example: "The pipeline waits for the manual job `deploy-review`, which agentflow never starts.
Start it in GitLab, then approve this stop." It carries the pipeline's link. `hitl.py` gets matching text for the ways on.
Approving without starting the job stops the run again. The runner never settles the stop, whatever `autonomy` says,
because it is raised with `human_only=True` (C7).

### 5. The fix loop

`watch_ci`, `_fix` and `_push` don't change. Two things are new around them:

- `_report` names the host's job through one label instead of an Azure or GitHub text chosen in place.
- With `verify.evidence: ci`, a fix session may not edit the paths of C9, because `_fix` already forbids
  `effective_ci_paths`. A broken `.gitlab-ci.yml` then ends in a stop, as a broken workflow does on GitHub.

A failed `allow_failure` job is never a failed check, so it uses no fix round (D7). There is one exception: a job named in
`verify.ci_checks` with `verify.evidence: ci` has to succeed, so its failure is a failed evidence check and is fixed like
any other.

### 6. Logs

**A job.** `GET jobs/:id/trace` returns plain text. The client reads it to its end or to 64 MiB, whichever comes first,
and keeps the last 1 MiB, because the failure is at the end. The whole read has a limit of 120 seconds, because the client's own limit covers only a single wait. When either limit is
reached before the log's end, the report says that the end is missing (C6). The token is redacted before the
text is cut, so no part of it is left at the edge. A pure function then cleans it in one pass: it removes colour and cursor
codes, GitLab's `section_start` and `section_end` markers, text overwritten by a carriage return, and other control
characters.

**A failed trigger** (D7). The report holds the logs of the child's failed jobs, without the allowed ones:

- one level deep, and only if `GET pipelines/<child>` on this project answers, which proves the child is in it;
- at most 10 jobs, each under its own `## <name>` heading;
- the jobs share `context.gate_output_lines` evenly, because `_report` keeps only the last lines of the whole text;
- for a child in another project, or a trigger with no child: one line with the parent pipeline's link.

**Object storage** (D1, check 4). If the trace call answers with a redirect, the report is C6's fixed line with the job's
link. The redirect isn't followed, with or without the
token.

A log is written by the repository's own code, so it is untrusted. It reaches the fix session in the same place and with the
same framing as a GitHub log, and nothing in it is parsed for decisions beyond what `failed_paths` does today.

### 7. Retrying

When a fix session changes nothing, `_rerun` retries, within `ci.rerun_rounds`:

1. Work out the pipelines to retry from the failed checks: the head pipeline if one of its own jobs failed or was
   cancelled, and a failed trigger's child if it is in this project. A trigger with no such child counts for the parent.
2. Read the jobs of those pipelines again. If a job in `seen_manual` has now failed or been cancelled in one of them, raise
   `ManualJobFailed` and send nothing. Jobs match by pipeline and name, because a retry by a person gives a job a new id.
   A trigger job seen as `manual` is covered too, and its child isn't retried either.
3. `POST pipelines/:id/retry` once per pipeline, children first.

`ManualJobFailed` becomes a `ci_failed` stop (D4): "The manual job `deploy-review` failed after a person started it.
Retrying the pipeline could start it again, so agentflow did not." For a cancelled job the text says "was cancelled". Any other error is the existing `blocked` stop.

The seen jobs come from the `ci_manual_seen` events, so they outlive a restart of the runner. Two gaps remain, and both are
documented in the playbook. A manual job started before the run first saw it can't be recognised. And a manual job that
fails between step 2 and step 3 is retried.

A `pipeline` check and a commit status have nothing to retry, so no request is sent for them. The round is still recorded,
so the loop ends.

### 8. Evidence from CI

`checks_at` returns one row per job and trigger job for `ci_evidence.judge`, which stays as it is:

| GitLab status | `status` | `conclusion` |
|---|---|---|
| `success` | `completed` | `success` |
| `failed`, `canceled`, `skipped` | `completed` | the same word, which never passes |
| anything else | the same word | none, so it is pending |

- The app is `gitlab-ci`.
- Commit statuses are not rows (D38): only a job or trigger job of the head pipeline can meet a name. Statuses still have
  to pass before the MR is ready. A pack that names an outside tool's check gets `ci_evidence_missing`, and the full local
  run stands in for it. This differs from GitHub and Azure, and can be loosened after check 3.
- A pack names a job exactly as GitLab shows it, so a parallel job is `test 1/3`.
- A failed job with `allow_failure` is `failed` here, so it never meets the evidence (D7).
- An untied pipeline ends as `ci_evidence_missing` with its number in `unproven`. The existing full local run then stands
  in for it, as on Azure.
- `ci_target.target_red_note` asks for checks of the target branch's commit. That is never the MR's own `sha`, so on GitLab
  the note is empty, for a merged results pipeline too (C4).

### 9. Ready, and never merged

- `run_ci` ends at "ready" on GitLab, even for a pack that lists the lane in `ci.auto_merge` and was never validated.
- GitHub's dependency review isn't called, as on Azure. Today the call would import `forge_github`.
- **The MR description.** The CI section lists the rounds, then a line such as "Allowed to fail, and failed: `lint-docs`,
  `audit`" (D7). Names are shown as inline code with backticks removed, and pass through `gitlab_text` like the rest.
- The line "agentflow did not watch CI" is left out when a `ci_watching` event follows the `ci_not_watched` one, so a run
  that started under L2 doesn't keep it.
- Texts in the watch that say "GitHub" use the forge's label from `repo_context.HOST_LABELS`. The GitHub texts stay
  exactly as they are.

### 10. Settings and doctor

- `validate` drops its error for `verify.evidence`. The other four errors of L2's C8 stay, and so do the general checks on
  `verify.ci_checks`.
- **`gitlab ci config`** is the last GitLab row, on a GitLab forge only. It reads the project's CI file path and compares it
  with the effective `verify.ci_paths`:

| The project's setting | Row |
|---|---|
| empty | ok: `.gitlab-ci.yml` is covered |
| a path the patterns cover | ok |
| another path in this repository | warns: "add it to `verify.ci_paths`" |
| a file in another project, or a URL | ok, with "outside this repository": no change here can alter it |
| can't be read, or the reply has no such field | warns, with the client's text or "couldn't read the CI file setting" |

"Empty" is null or `""`. A path with an `@` is in another project, and one that starts with `http://` or `https://` is a
URL. The path is repository text, so it is cleaned and cut before it is printed.

### 11. Modules

- `gitlab_checks.py` (pure) gains the bucket table, the tie rule, the `held` rule, the evidence rows, the links, the log
  cleaning and the "seen manual" match.
- `gitlab_pipelines.py` (new, an actor) reads pipelines, jobs, children, statuses and logs, and sends the retry.
  `forge_gitlab.py` hands it its read and send functions, so it sees no token and doesn't import `gitlab_http`. The list of
  modules that may, in `test_host_seams.py`, stays as it is.
- `ci_gitlab_lane.py` (new, an `Executor` mixin) records seen manual jobs and allowed failures and raises the manual stop.
- `ci_unwatched_lane.py` and `integrations.GITLAB_NO_CI` are deleted. The `ci_not_watched` event stays readable, because old
  runs have it.

### 12. Tests

- `fake_gitlab.py` learns pipelines, jobs, trigger jobs, children, traces, statuses, commits and retries. The MR's `sha`
  follows the pushed branch. A script says what each new pipeline does.
- **Pure rules** (`test_gitlab_checks.py`): every job status and an unknown one, with and without `allow_failure`; the tie
  rule; the `held` rule, including the cases where it must not hold; the log cleaner, including one 1 MiB line.
- **The actor** (`test_gitlab_pipelines.py`): paging, the `bridges` fallback, wrong shapes, a redirected trace, a child in
  another project, and that `ManualJobFailed` comes before any POST.
- **Whole runs** (`test_gitlab_ci_run.py`): each success criterion below that names a run, on both kinds of host.
- **Never start a manual job:** the fake server fails the test on any request to a job's `play` or `retry` endpoint.
- **Existing tests that expect L2's behaviour change:** those in `test_gitlab_run.py` that end in `ci_not_watched`,
  `test_forge_gitlab.py::test_later_slices`, `test_validate_gitlab.py`, and the GitLab run in `test_windows_e2e.py`, which
  now has a passing pipeline.

### 13. Docs and version

- `docs/feature-map.md`: the `gitlab` entry. Its id stays.
- The playbook: §12 (the "did not watch CI" row goes; `ci_manual_job`, "no pipeline", a pipeline that isn't tied and the
  retry's two gaps come in) and §14 (`verify.evidence`, `verify.ci_paths`, `ci.appear_min`).
- `ARCHITECTURES.md`: the module map and the CI step. `CLAUDE.md` only if a seam rule changes.
- `CHANGELOG.md`: CI on GitLab, the new stop, and, as its own `Changed` line, that a GitLab project with no CI now stops as
  `ci_failed`.
- The version goes up to the next minor in both places.

## Size limits

Files over 1,000 lines may not grow, and `ci_lane.py` may not cross 1,000. The plan pays for each added line in the same
change.

| File | Lines | How |
|---|---|---|
| `ci_lane.py` | 989 | the unwatched branch and its wording go; the new behaviour lives in `ci_gitlab_lane.py` |
| `config.py` | 2061 | `ci_manual_job` goes on an existing line of `NEVER_RESOLVED` |
| `state.py` | 1569 | two rows in the event table, paid for there |
| `hitl.py` | 1368 | the way-on text for `ci_manual_job`; an equal number of lines moves out |
| `doctor.py` | 1327 | nothing should be needed |

## Security

The plan and the review use `security-and-hardening` and the `security-auditor` agent **whether or not the overlay's paths
are in the pack yet**.

| Threat | Mitigation |
|---|---|
| agentflow starts a deployment | no call to `play`, and none to a single job's `retry`; the reader has no function for either (C12); no pipeline retry after a seen manual job failed; the stop is raised for a person only (C7) |
| The result of an older push passes the MR | the head and the pipeline are both tied to the pushed commit, in both evidence modes |
| A job log tells the fix session what to do | it is framed as untrusted output, as today; guards, gates and the forbidden CI paths still bind the session |
| A log is huge, sent very slowly, or built to make cleaning slow | 64 MiB read, 1 MiB kept, a limit on the whole read, one linear pass |
| A log or a reply names a URL to fetch | links come from `origin` and integer ids; a redirect is an error; `target_url` is only shown |
| A job prints a token agentflow uses | the client redacts its own token before it cuts the text or returns it |
| A run weakens its own CI and then takes it as evidence | the floor forces the full local suite, and a fix can't edit those paths |
| A job name carries Markdown or a quick action into the MR | inline code with backticks removed, one line, then `gitlab_text` |
| A pipeline in another project is read or retried | every path starts with this project; a child has to be found in it first |
| An odd or cut reply reads as "passed" | unknown statuses are `pending`, wrong shapes are errors, and the pipeline's own status must agree |
| A result from another pipeline, or from an outside tool, is taken as evidence | only jobs and trigger jobs of the head pipeline meet a name (D38) |
| A quick outside status readies the MR before its pipeline shows | passing statuses without a head pipeline wait for `ci.appear_min` (D39) |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_checks.py agentflow/tests/test_gitlab_pipelines.py agentflow/tests/test_gitlab_ci_run.py agentflow/tests/test_gitlab_run.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_gitlab_http.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_evidence.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_host_seams.py agentflow/tests/test_windows_e2e.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .          # must print "All checks passed!"
bin/agentflow validate           # must print "0 warnings"
```

The plan adds the existing test files of the CI step, which must pass without edits: they show that GitHub and Azure didn't
change. The full suite runs in CI only.

## Project structure

- **New, code** (in `agentflow/`): `gitlab_pipelines.py`, `ci_gitlab_lane.py`.
- **New, tests** (in `agentflow/tests/`): `test_gitlab_pipelines.py`, `test_gitlab_ci_run.py`.
- **Deleted:** `ci_unwatched_lane.py`.
- **Edited, code:** `forge.py`, `forge_gitlab.py`, `forge_github.py` and `forge_azure.py` (the ignored keyword only),
  `gitlab_checks.py`, `gitlab_http.py`, `host_http.py` (`exchange_end`, C10), `ci_lane.py`,
  `ci_evidence.py`, `pr_ci_lines.py`, `config.py`, `config_validate_gitlab.py`, `integrations.py`, `doctor_gitlab.py`,
  `hitl.py`, `inbox_view.py`, `state.py`, and `pack.py` (the version only).
- **Edited, other:** `pyproject.toml`, the tests in Design §12 and the docs in Design §13.

## Code style

As in the engine: pure rules take and return values, an actor module does the reading, and each message is one constant.

```python
def bucket(status: object, allow_failure: bool) -> str:
    """The check bucket of a job. A status we don't know is `pending`: it can hold the MR back, never pass it."""
    if status in ("failed", "manual") and allow_failure:
        return "skipping"
    return _BUCKETS.get(status, "pending") if isinstance(status, str) else "pending"
```

## Boundaries

- **Always:** tie a pipeline to the pushed commit before reading anything from it; build links from `origin`; read the jobs
  again just before a retry; keep GitHub, GitHub Enterprise and Azure behaviour as it is.
- **Ask first:** any new write to GitLab besides the pipeline retry; loosening a fallback without a recorded check by hand;
  a new dependency, GraphQL or `glab`; a change to the engine floor beyond C9.
- **Never:** start a manual job; let the runner settle `ci_manual_job`; follow a redirect or a URL from a reply; count an
  unknown status or an unread reply as a pass; merge a GitLab MR; edit `.agentflow/**`, the `explain` goldens or the
  invariants baseline.

## Success criteria

- [ ] On the fake server, for `gitlab.com` and for an Enterprise host, a feature run whose first pipeline has a failed job
      fixes it, pushes and marks the MR ready.
- [ ] Every job status in Design §2, and an unknown one, maps as written.
- [ ] A failed `allow_failure` job doesn't fail CI, uses no fix round and is named in the MR description. Named in
      `verify.ci_checks`, it doesn't meet the evidence.
- [ ] A pipeline that can't be tied to the pushed commit never satisfies `verify.evidence: ci`, and never makes an MR ready
      with `verify.evidence: local`. The stop gives the reason.
- [ ] A merged results pipeline whose commit has the pushed commit as a parent counts for that commit, and gives no rows for
      the target branch's commit, which is a parent too.
- [ ] An MR that conflicts and still shows an older push's pipeline takes the conflict path, not a `ci_failed` stop.
- [ ] An MR with no pipeline and no commit status stops the run as `ci_failed` after `ci.appear_min` and stays a draft.
- [ ] An MR with passing commit statuses and no head pipeline is marked ready only after `ci.appear_min`, and a pipeline
      that appears before then is watched. A failed status is acted on at once.
- [ ] With `verify.evidence: ci`, a commit status never meets a name in `verify.ci_checks`: a pack that names only an
      outside tool's check gets `ci_evidence_missing` and the full local run.
- [ ] A pipeline that failed with no jobs gives one failed check, `pipeline`, whose report is GitLab's YAML error.
- [ ] A pipeline waiting only for a required manual job stops the run as `ci_manual_job` and names the job. The runner
      never settles it, with every `autonomy` setting that would settle a `blocked` stop, even when the pack lists the kind
      in `autonomy.resolve_kinds` and was never validated.
- [ ] After a person starts that job and approves the stop, the run goes on to a ready MR.
- [ ] The same stop is raised for a required manual job in a child pipeline, naming both jobs, and for an optional manual
      job named in `verify.ci_checks` with `verify.evidence: ci`.
- [ ] With a failed job and a waiting manual job, the run fixes the failure first.
- [ ] A fix session that changes nothing leads to one retry per pipeline. When a manual job the run saw waiting has since
      failed or been cancelled, no retry is sent and the run stops as `ci_failed` naming it, also after a runner restart.
- [ ] No test makes the fake server see a request that starts a single job.
- [ ] A failed child pipeline's job logs reach the fix session. A child in another project gives a link.
- [ ] A redirected trace gives the fixed line, and the redirect's target gets no request.
- [ ] With `verify.evidence: ci`, a change under `.gitlab/ci/**` runs the full local suite on `gitlab.com` and Enterprise,
      and no fix session can edit such a file.
- [ ] `gitlab ci config` gives each row of Design §10.
- [ ] No GitLab run calls `gh`, imports `forge_github` or merges, even with `ci.auto_merge` set and `validate` skipped.
- [ ] A sentinel token appears in no log, event, argv, or agent or gate environment.
- [ ] The GitLab spec records that the checks by hand weren't run and which fallbacks L3 uses.
- [ ] The existing GitHub, GitHub Enterprise and Azure CI tests pass without edits, except the list of other hosts in
      `test_ci_evidence.py`.
- [ ] `agentflow/tests/fixtures/explain/*.txt` is byte-identical, `CHANGELOG.md` has its entries, the version is bumped, no
      file over 1,000 lines has grown, `ci_lane.py` is at most 1,000 lines, and `uvx ruff@0.17.4 check .` prints
      `All checks passed!`.

## Checks by hand

None was run before this slice (D1), so L3 uses each fallback. A later check can only loosen one, in its own change.

| Check in the GitLab spec | What L3 does |
|---|---|
| 1. Merged results: which sha, and are `parent_ids` readable? | decides at run time: it counts only when the API shows the pushed commit as a parent |
| 2. Custom refs for claims | nothing; claim branches stay (L5) |
| 3. Does the status list hold CI jobs? | drops each row whose id is a known job, and never takes a status as evidence (D38) |
| 4. Does the trace call redirect? | says the log couldn't be read, and links the job |

## For a person to do

**The security paths are still missing from the pack.** On 2026-12-25 `overlays.security.when_paths` in
`.agentflow/config.yaml` held none of the GitLab paths (GitLab spec, D25). A run can't edit that file. Please add these,
which also cover the new `gitlab_pipelines.py`:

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

This doesn't block L3. Without them, only this spec asks for the security review.

**When a scratch project exists,** run checks 1, 3 and 4 there, and three more: does retrying a pipeline start a manual job
that failed earlier, does a pipeline blocked by a required manual job have the status `manual`, and what status does its
trigger job have when the blocked pipeline is a child?

## Out of scope (deferred)

| What | Where |
|---|---|
| Merging, `ci.auto_merge`, merge trains, `auto_merge_skipped`, `sync-prs`, worktree cleanup, the `gitlab merge settings` row | L4 |
| Issues, cards, labels, filed findings | L5 |
| Dashboard panels, routes and badges | L6 |
| `init`, `detect.py`, playbook §21 | L7 |
| Logs or manual jobs deeper than one child, or in another project | not planned: the GitLab spec links to them |
| Reading logs from object storage | after check 4, if servers do redirect |

## Decisions

**Answers to the idea questions** (developer, 2026-12-25)

| # | Decision |
|---|---|
| D1 | L3 is built on the safe fallbacks, and the specs record that the checks by hand weren't run. A merged results pipeline still counts when the API shows, at run time, that its commit has the pushed commit as a parent. |
| D2 | An MR with no pipeline and no commit status within `ci.appear_min` stops the run as `ci_failed` and stays a draft. The changelog says that this changes L2 for projects without CI. |
| D3 | A pipeline that can't be tied to the pushed commit is ignored with `verify.evidence: local` too. The run keeps waiting, then stops as `ci_failed` with the reason. |
| D4 | The pipeline retry stays, except when a job the run saw waiting as `manual` in that pipeline has since failed or been cancelled. Then the run stops as `ci_failed` naming the job. |
| D5 | A child pipeline blocked by a required manual job is looked into, one level deep and in the same project. The stop names the trigger job and the manual job. |
| D6 | With `verify.evidence: ci`, an optional manual job named in `verify.ci_checks` counts as required. |

**Taken as settled with them** (from the GitLab spec)

| # | Decision |
|---|---|
| D7 | A failed `allow_failure` job is listed, not fixed, and never evidence. A failed child's logs are read one level deep in the same project (its D10, D11). |
| D8 | A required manual job stops the run with its own kind, which only a person can clear. agentflow never starts one (its D9, D13). |
| D9 | Only the head pipeline counts. |
| D10 | The job table and the three floor patterns are as written there. |
| D11 | Merging, `sync-prs` and worktree cleanup are L4; issues L5; the dashboard L6; setup L7. |

**Derived**

| # | Decision | Why |
|---|---|---|
| D12 | On GitLab the MR's head is always compared with the pushed commit, not only for early drafts. | D3 can't hold without it. |
| D13 | "Not tied yet" is its own error class and runs on the `ci.appear_min` clock. | A plain error runs on the longer `ci.timeout_min` clock, and `None` can't carry a reason. |
| D14 | The pipeline's own status has to agree before CI passes. | It catches a job list that was cut or read too early. |
| D15 | A child's pipeline is read only when its trigger is all that's left. | It keeps a poll to a few requests. |
| D16 | A failure is fixed before anyone is asked to start a manual job. | The fix replaces the pipeline, so the manual job would run for nothing. |
| D17 | The manual stop needs two polls in a row. | GitLab updates a pipeline a moment after its jobs. |
| D18 | Seen manual jobs are an event, matched by pipeline and name. | They have to survive a restart, and a retry changes a job's id. |
| D19 | The check for a failed manual job sits in `rerun`, right before the POST. | A check in the lane would leave a longer gap. |
| D20 | A retry names pipelines, never single jobs. | It is the GitLab spec's `rerun` row, and a single job's endpoint could start a manual one. |
| D21 | A failed trigger job retries its child, and the parent only for its own failed jobs. | The docs don't say that a parent's retry reaches the child. |
| D22 | A log keeps its end, not its start. | The failure is at the end, and the client keeps the start today. |
| D23 | A child's jobs share the report's lines. | The report keeps the last lines only, so one job would hide the others. |
| D24 | A redirected log is not fetched even without the token. | It is a URL from a reply, and the issue rules that out. |
| D25 | The new reader gets functions, not the client. | Fewer modules can reach a token, and the seam test stays as it is. |
| D26 | `Check` gains three fields with defaults instead of a new type for GitLab. | The watch loop stays one loop for every host. |
| D27 | Allowed failures are an event and one line in the MR. | The GitLab spec asks for them in the CI summary, which is built from events. |
| D28 | `run_ci` never merges on GitLab until L4, whatever the pack says. | `validate` can be skipped. |
| D29 | A CI file outside the repository is `ok` in `doctor`. | No path in `verify.ci_paths` could cover it, so a warning could never be cleared. |
| D30 | A pipeline skipped by `[ci skip]` counts as no pipeline. | Nothing was tested. |

**From the API review** (2026-12-25). These follow from the decisions above and the code; none changes one of them.

| # | Decision | Why |
|---|---|---|
| D31 | The `ci_manual_job` stop is raised with `human_only=True`, besides joining `NEVER_RESOLVED`. | Only `validate` reads `NEVER_RESOLVED`. A pack that lists the kind and skips `validate` would let the runner settle the stop (D8). |
| D32 | `checks_at` answers only for the MR's own `sha`. | A merged results commit has the target's commit as a parent too, so the target would get the MR's results. |
| D33 | A pipeline that isn't tied doesn't hide a conflict. | A conflicting MR may keep showing the pipeline of an older push. |
| D34 | `ci_allowed_failures` is written when the list changes, and may be empty. | Written once per `sha`, it would keep naming a job that has passed since. |
| D35 | A link over 200 characters is left out of the evidence. | A cut job id is the id of another job. |
| D36 | The reader gets one function to retry a pipeline, not a general write, and paths below this project only. | It then can't start a job or reach another project (D8, D20). |
| D37 | A log that runs into a limit gives what was read, and says that its end is missing. | Part of a log is more use than an error. |

**Answers to the API review's questions** (developer, 2026-12-25). Both come from the same gap: check 3 wasn't run, so
agentflow can't tell a commit status that an outside tool posted from a job of another pipeline for the same commit.

| # | Decision | Why |
|---|---|---|
| D38 | On GitLab a commit status never meets a name in `verify.ci_checks`. Only a job or trigger job of the head pipeline does. Statuses still have to pass before the MR is ready. | Otherwise a result from the wrong pipeline could be taken as evidence (D9). The cost is one full local run when a pack names an outside tool's check. It can be loosened after check 3. |
| D39 | An MR with commit statuses but no head pipeline passes only after `ci.appear_min`. A failed status is acted on at once. | A passing status can arrive before GitLab shows the pipeline. A project with only outside tools can still finish. |

## Open Questions

None. The checks by hand and the security paths are tasks for a person, not open decisions.

**Resolved (2026-12-25, API review, each as recommended)**

- **Q1 — Commit statuses as evidence.** No status meets a name in `verify.ci_checks`; only jobs and trigger jobs of the head pipeline do (D38; C4, Design §2 and §8).
- **Q2 — Statuses without a head pipeline.** Passing statuses pass only after `ci.appear_min`; a failed one is acted on at once (D39; C3, C12, Design §1 and §2).

## Next step

After a person's approval of this spec: `writing-plans` with `security-and-hardening` (lane: feature).
