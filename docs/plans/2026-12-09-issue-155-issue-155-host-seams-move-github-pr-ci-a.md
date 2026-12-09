# Host seams (Azure DevOps A1): forge and tracker Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Move every `gh` call the engine makes behind two pure seams, `forge` (PRs, CI, merges) and `tracker` (issues), with GitHub-only host modules, and change no observable behaviour.

**Architecture:** `forge.py` and `tracker.py` are pure: records, `typing.Protocol`s, a remote-URL parser, and `for_repo`, which imports its host module only inside the call. `forge_github.py` and `tracker_github.py` receive the moved `gh` functions with bodies unchanged, plus thin `GitHubForge`/`GitHubTracker` classes that look each function up by its module-level name at call time (so a test patching `forge_github.<name>` reaches it). Callers get a host from `for_repo(...)` and call protocol methods; `gitops` keeps re-exports of the moved names until A2.

**Tech Stack:** Python 3.12 stdlib (`typing.Protocol`, `dataclasses`, `urllib.parse`, `ast`), PyYAML, pytest with `tests/bin/gh` (the fake `gh`).

**Spec:** `docs/agentflow-issue-155-proposal.md` (approved). Its §1–§4, Contracts C1–C7 and Decisions D1–D17 are the source of every name and rule below; read the section a task names before starting it.

## Global Constraints

- No behaviour change: every `gh` argv, timeout, retry, parse rule, error message, event, stop reason, PR body and dashboard answer stays byte for byte (spec "Boundaries: Always").
- Engine dependencies stay stdlib + `pyyaml>=6`; no third-party import.
- `forge.py` and `tracker.py` read no file, clock, environment or network, run no process, and import no host module at top level.
- `for_repo(repo, cfg=None)` ignores both arguments in A1, returns one shared host instance, runs no process and reads no file.
- `forge_github.py` imports nothing from `gitops` (so `gitops`' re-exports make no cycle). `tracker_github.py` imports `GhError`, `gh_json`, `_gh` from `forge_github`.
- Existing tests change only their imports and monkeypatch targets (D15), plus `test_autonomy.py`'s `MERGE_MODULES` list (D17). No assertion, fixture or fake is edited.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical to `ca5759b`; `test_portability.py` passes.
- No config key, event, prompt text or PR text is added; no playbook §14 line.
- Ask first (stop with `needs_human`): changing any `gh` argv or reply parsing, any test assertion, any protocol method beyond C1/C2, `vuln.py`'s or `doctor.py`'s own `gh` calls, anything Azure.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` before each commit.
- Version: `3.59` → `3.60` (or past whatever `main` holds) in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`.

Test command prefix used below: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q` (written `PYTEST <files>`).

## Review Focus

1. **A stale monkeypatch target.** A test that patches a moved name on its old module (`ci_lane.pr_merge`, patched with `raising=False` in `test_claim_runs.py`) silently stops reaching the code and passes for the wrong reason. Expected: every such patch names the module that now defines the name. Pinned by Task 7's `test_no_test_patches_a_moved_name_where_it_no_longer_lives`.
2. **Import order and cycles.** `gitops` → `forge_github` → `forge`, `auto_merge` must import cleanly whichever module a process imports first. Expected: a fresh interpreter importing `agentflow.gitops`, `agentflow.forge_github` or `agentflow.tracker_github` first succeeds. Pinned by Task 2's `test_host_modules_import_first_in_a_fresh_interpreter`.
3. **Odd check rows from `gh`.** A row with no `name`, a `None` bucket or no `link` must give the messages and verdicts it gives today (`None` as the name, treated as failed, "no link"). Pinned by Task 3's `test_checks_keeps_todays_reads_of_odd_rows`.
4. **Remote URLs that look right but are not.** Query strings or fragments, an explicit `:443` port on `https://github.com`, a homograph host (Cyrillic `і` in `github.com`), a GitHub path whose name is only `.git`. Expected: `None` for each (the spec's "everything else is `None`"). Pinned by Task 1's hostile table.
5. **An unvalidated issue number reaching `gh`.** Moving intake's call must not move or weaken `intake.issue_number`'s check, which runs before the tracker call. Expected: `gather({"issue": "7 --repo x"}, ...)` raises `ValueError` and `gh.jsonl` stays empty. Pinned by Task 5's `test_gather_refuses_a_bad_issue_number_before_the_tracker`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/forge.py` (new, pure) | Host-neutral forge vocabulary and the URL parser | `HostError`, `MergeState`, `Check`, `CommitChecks`, `PrRef`, `Remote`, `host_of`, `Forge`, `for_repo` | every forge caller, `tracker.py`, `forge_github.py`, `auto_merge`/`pr_sync` (TYPE_CHECKING `MergeState`) |
| `agentflow/tracker.py` (new, pure) | Host-neutral tracker vocabulary | `WorkItem`, `Tracker`, `for_repo` | tracker callers |
| `agentflow/forge_github.py` (new, actor) | Every PR/CI/merge `gh` call and GitHub URL shape | moved functions (spec §3) + `GitHubForge`, `FORGE` (the shared instance) | `forge.for_repo` (lazily), `tracker_github`, `gitops` (re-export block), `vuln`, `doctor` (inside functions) |
| `agentflow/tracker_github.py` (new, actor) | Every issue/label/comment/link `gh` call and the closing line | moved functions (spec §3) + `GitHubTracker`, `TRACKER` | `tracker.for_repo` (lazily) |
| `agentflow/gitops.py` | git helpers; one re-export block `from agentflow.forge_github import (...)` and `from agentflow.forge import MergeState` | unchanged names | as today |
| `agentflow/tests/test_forge.py`, `test_tracker.py`, `test_host_seams.py` (new) | spec "Testing strategy" | — | — |

## Interfaces (shared by all tasks)

Exact signatures are spec C1 (Forge) and C2 (Tracker); they are not repeated here. Plan-level additions, none of them public contracts:

- `forge_github.FORGE: GitHubForge` and `tracker_github.TRACKER: GitHubTracker`: the one shared instance `for_repo` returns.
- `forge_github.merged_heads(wt: Path, limit: int) -> set[str]`, `forge_github.branch_merged(wt: Path, branch: str) -> bool`: the moved `conditions` calls.
- `views._pr_link(state: dict, host: Forge) -> str | None`: callers pass `forge.for_repo(run.repo, cfg)` (`_card`, `run_detail`) or `forge.for_repo(repo, cfg)` (`metrics_view`).
- `graph_runs.run_graph(run_id, events, *, touched, item_docs, host: Forge | None = None)`: `None` means `forge.for_repo(Path())`; `graph_build` passes `forge.for_repo(self.repo, …)`. Optional so its existing test calls stay unchanged.
- `feature_lane.issue_line(params: dict, tracker: Tracker) -> str | None` (spec C2).

---

### Task 1: The remote URL parser

**Depends on:** none

**Files:**
- Create: `agentflow/forge.py` (only `Remote` and `host_of` in this task, plus the module docstring stating the purity rule)
- Test: `agentflow/tests/test_forge.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `forge.Remote` (frozen dataclass: `host`, `org`, `project`, `repo`, `owner`, `name`, unused fields `""`), `Remote.parse(url: object) -> Remote | None` (staticmethod), `forge.host_of(url: object) -> str | None`.

Security: this is new untrusted-input handling. Spec §4's hostile list is the review checklist; the parser answers `None`, never a normalised `Remote`.

- [x] **Step 1: Write the failing table tests** in `test_forge.py`:
  - `test_remote_parses_every_recognised_form` — parametrised over spec §4's table, each with and without `.git` (GitHub), with a trailing `/`, with userinfo (`https://user:secret@github.com/o/r.git`, `https://org@dev.azure.com/org/p/_git/r`), with a port (`ssh://git@github.com:22/o/r`), and with an upper-case host. Examples of the expected values:
    - `https://github.com/acme/repo.git` → `Remote(host="github", owner="acme", name="repo", org="", project="", repo="")`
    - `git@ssh.dev.azure.com:v3/org/My%20Project/r` → `Remote(host="azure_repos", org="org", project="My Project", repo="r", owner="", name="")`
    - `https://org.visualstudio.com/DefaultCollection/p/_git/r` and without `DefaultCollection/` → `azure_repos`, `org="org"`, `project="p"`, `repo="r"`
    - `org@vs-ssh.visualstudio.com:v3/org/p/r` and `ssh://org@vs-ssh.visualstudio.com/v3/org/p/r` → `azure_repos`
  - `test_remote_keeps_no_userinfo` — no field of any parsed `Remote` contains `user`, `secret` or `@`.
  - `test_remote_refuses_hostile_forms` — parametrised, each `Remote.parse(x) is None and host_of(x) is None`: `github.com.evil.example`, `evilgithub.com`, `github.com.` (trailing dot), `a.b.visualstudio.com`, `dev.azure.com.evil.example`, `https://github.com@evil.example/o/r`, `https://evil.example\@github.com/o/r`, segments `..`, `.`, empty (`https://github.com//r`), `%2F`, `%2f`, `%5C`, `%5c`, a literal `\`, a control character (`%0A`, `\x00`), a segment decoding to `..` (`%2E%2E`), one or three GitHub segments, an Azure HTTPS path without `_git`, an SSH Azure path without `v3`, an extra trailing segment, `file:///tmp/r`, `/tmp/r`, `http://`, `""`; and Review Focus 4: `https://github.com/o/r?x=1`, `https://github.com/o/r#y`, `https://github.com:443/o/r`, `https://gіthub.com/o/r` (Cyrillic `і`), `https://github.com/o/.git`.
  - `test_remote_refuses_non_strings` — `None`, `b"https://github.com/o/r"`, `42`, `["x"]` → `None`, no raise.
  - `test_host_of_agrees_with_parse` — over every row of both tables, `host_of(x) == (Remote.parse(x).host if Remote.parse(x) else None)`.
  - `test_forge_module_is_pure` — `ast` over `agentflow/forge.py`: no top-level import of `subprocess`, `os`, `socket`, `agentflow.forge_github`, `agentflow.tracker_github`.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge.py`
Expected: FAIL, `ModuleNotFoundError: agentflow.forge` (or `ImportError`).

- [x] **Step 3: Implement `Remote`, `Remote.parse` and `host_of` in `agentflow/forge.py`**

Approach: reject non-`str` first; turn the scp forms (`git@github.com:`, `git@ssh.dev.azure.com:`, `<org>@vs-ssh.visualstudio.com:`) into `ssh://` URLs; `urllib.parse.urlsplit`; take `hostname` (after userinfo) and compare lower-cased against the exact host set; refuse a query, a fragment, or a port except on `ssh://`; split the path on `/`, check every raw segment (empty, `.`, `..`, `\`, `%2F`/`%5C` any case, control characters) before and after one `urllib.parse.unquote`; then match the host's fixed segment shape. Never strip, join or rewrite a hostile segment. Catch `ValueError` from `urlsplit`/port parsing and answer `None`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/forge.py agentflow/tests/test_forge.py
git commit -m "Add the forge module's remote URL parser"
```

---

### Task 2: The forge core and `forge_github` moved out of `gitops`

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/forge.py` (add `HostError`, `MergeState`, `Check`, `CommitChecks`, `PrRef`, `Forge`, `for_repo` per spec §1/C1/C3)
- Create: `agentflow/forge_github.py`
- Modify: `agentflow/gitops.py:58-283` and `:1964-end` (remove `GhError`, `MergeState`, `gh_json`, `_gh`, `pr_checks`, the first `_FULL_SHA` (`:136`; the one at `:1285` stays for `read_blob`), `_commit_rows`, `check_runs_at`, `statuses_at`, `job_log`, `rerun_failed`, `update_pr_body`, `pr_head`, `_PR_STATES`, `_HEAD_SHA`, `pr_merge_state`, `pr_mergeable`, `_MERGE_FORBIDDEN`, `pr_merge`, `pr_comment`, `mark_pr_ready`, `create_draft_pr`; add the re-export block), module docstring
- Modify: `agentflow/auto_merge.py:15`, `agentflow/pr_sync.py:20` (TYPE_CHECKING `MergeState` from `agentflow.forge`)
- Test: `agentflow/tests/test_forge.py`; modify imports only in `agentflow/tests/test_gitops.py` (`gitops.<moved>` → `forge_github.<moved>`, `gitops.MergeState` → `forge.MergeState`), `test_autonomy.py:100,113` (D17)

**Interfaces:**
- Consumes: `forge.Remote` (Task 1, untouched).
- Produces: `forge.HostError`; `forge.MergeState` (moved unchanged); `forge.Check(name: str, bucket: str, link: str = "", detail: str = "")` frozen; `forge.CommitChecks(check_runs, statuses)` NamedTuple; `forge.PrRef(number: str, url: str)` frozen; `forge.Forge` Protocol (all 17 C1 methods declared); `forge.for_repo(repo, cfg=None) -> Forge`. `forge_github.GhError(HostError)` and every moved function under its old name; `forge_github.GitHubForge` with, in this task, `name = "github"`, `create_draft_pr`, `update_pr_body`, `pr_head`, `pr_merge_state`, `pr_mergeable`, `comment` (→ `pr_comment`), `mark_ready` (→ `mark_pr_ready`), `checks`, `checks_at`; `forge_github.FORGE`. Tasks 3 and 4 add the remaining methods.

Callers are not switched here: they keep importing from `gitops`, whose re-exports bind the same objects, so every existing `ci_lane.<name>` patch still works until Task 3.

- [x] **Step 1: Write the failing tests** in `test_forge.py`:
  - `test_for_repo_returns_one_github_forge` — `forge.for_repo(tmp_path) is forge.for_repo("nowhere", cfg=object()) is forge.for_repo(Path("."))`, `.name == "github"`; with `subprocess.run` and `subprocess.Popen` monkeypatched to raise, it still returns.
  - `test_importing_the_pure_modules_loads_no_host` — `subprocess.run([sys.executable, "-I", "-c", "import sys, agentflow.forge, agentflow.tracker; print(any(m in sys.modules for m in ('agentflow.forge_github', 'agentflow.tracker_github')))"], cwd=<repo root>)` prints `False`. `tracker.py` does not exist until Task 5, so in this task the child imports only `agentflow.forge`; Task 5 adds `agentflow.tracker` to the import line.
  - `test_host_modules_import_first_in_a_fresh_interpreter` (Review Focus 2) — for each of `agentflow.gitops`, `agentflow.forge_github`, `agentflow.auto_merge`: a fresh `-I` interpreter importing it alone exits 0.
  - `test_gh_error_is_a_host_error` — `issubclass(forge_github.GhError, forge.HostError)`, `gitops.GhError is forge_github.GhError`, `gitops.MergeState is forge.MergeState`.
  - `test_github_forge_runs_todays_argv` — with the `gh` fixture, call each method listed under Produces and assert the logged argv equals today's, e.g. `checks(wt, URL)` → `["pr", "checks", URL, "--json", "name,state,bucket,link"]`; `comment(wt, URL, "hi")` → `["pr", "comment", URL, "--body=hi"]`; `mark_ready` → `["pr", "ready", URL]`; `update_pr_body(wt, URL, f)` → `["pr", "edit", URL, "--body-file", str(f)]`; `checks_at(wt, sha)` logs the two `api --paginate …/commits/<sha>/check-runs` then `…/status` calls in that order.
  - `test_checks_maps_rows_to_checks` — `forge_github.pr_checks` monkeypatched to return `[{"name": "lint", "state": "FAILURE", "bucket": "fail", "link": "https://x/actions/runs/1/job/2"}]` → `[Check("lint", "fail", "https://x/actions/runs/1/job/2", "")]`; returning `None` → `None`.
  - `test_github_forge_reaches_a_patched_function` (D15) — patch `forge_github.pr_merge_state` with a fake; `forge.for_repo(tmp_path).pr_merge_state(tmp_path, URL)` returns the fake's value.
  - `test_pr_mergeable_never_raises` — `forge_github.pr_merge_state` patched to raise `GhError` → `"UNKNOWN"`.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge.py`
Expected: FAIL (`AttributeError: module 'agentflow.forge' has no attribute 'for_repo'`, missing `forge_github`).

- [x] **Step 3: Implement**
  - `forge.py`: the records and the Protocol exactly as spec §1 and C1; `for_repo` does `from agentflow import forge_github` inside the body and returns `forge_github.FORGE`. `Config` only under `TYPE_CHECKING`.
  - `forge_github.py`: move the listed bodies unchanged (byte-identical apart from `GhError` now subclassing `forge.HostError`); import `MergeState` from `forge`. `GitHubForge` methods are one-line calls of the module-level names (`return pr_head(wt, url)`), `checks` builds `Check(str(row.get("name")), str(row.get("bucket") or ""), str(row.get("link") or ""))` per row in gh's order (an attribute error on a non-dict row is left uncaught), `checks_at` is `CommitChecks(check_runs_at(wt, sha), statuses_at(wt, sha))`. Docstrings must not quote `merge` or any forbidden flag outside `pr_merge`/`_MERGE_FORBIDDEN` (C7).
  - `gitops.py`: a single re-export block near the top, `from agentflow.forge import MergeState` and `from agentflow.forge_github import (GhError, _gh, check_runs_at, create_draft_pr, gh_json, job_log, mark_pr_ready, pr_checks, pr_comment, pr_head, pr_merge, pr_merge_state, pr_mergeable, rerun_failed, statuses_at, update_pr_body)` with a comment `# re-exports for code outside this repository; A2 removes them`. Write each as `name as name` (the explicit re-export form ruff accepts without F401); no `noqa`.
  - `test_autonomy.py`: `MERGE_MODULES = {"auto_merge.py", "ci_lane.py", "doctor.py", "forge_github.py", "gitops.py"}` and `MERGE_MODULES - {"gitops.py", "forge_github.py"}`; nothing else.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge.py agentflow/tests/test_gitops.py agentflow/tests/test_autonomy.py agentflow/tests/test_ci.py agentflow/tests/test_pr_sync.py agentflow/tests/test_auto_merge.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

- [x] **Step 5: Commit**

```bash
git add agentflow/forge.py agentflow/forge_github.py agentflow/gitops.py agentflow/auto_merge.py agentflow/pr_sync.py agentflow/tests/test_forge.py agentflow/tests/test_gitops.py agentflow/tests/test_autonomy.py
git commit -m "Move gitops' GitHub calls into forge_github behind the Forge protocol"
```

---

### Task 3: `ci_lane` on the forge

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/forge_github.py` (gain `JOB_LINK` from `ci_lane.py:96`, `merge_args` from `auto_merge.py:96` with `from agentflow.auto_merge import MERGE_METHODS`; `GitHubForge.job_of`, `failed_log`, `rerun`, `merge`)
- Modify: `agentflow/auto_merge.py` (drop `merge_args`; keep `MERGE_METHODS`, `method`)
- Modify: `agentflow/ci_lane.py` (imports `:61-81`, `failed_checks`/`_failed_names` `:101-107`, `_stale_head` `:236`, `_wait` `:262-332`, `_ci_evidence` `:368`, `_evidence` rows `:394-406`, `_report` `:434-459`, `_rerun` `:519-530`, `_ready` `:536-537`, `_auto_merge` `:581-585`, `_merge_refused`/`_merge_state` `:590-617`, `_after_merge` `:694`; every `except GhError` → `except HostError`; type hints `list[dict]` → `list[Check]`)
- Test: `agentflow/tests/test_forge.py`; patch targets only in `test_ci.py` (`agentflow.ci_lane.pr_checks|mark_pr_ready` → `agentflow.forge_github.…`; `GhError` import from `forge_github`), `test_ci_evidence_lane.py` (`ci_lane.check_runs_at|job_log` → `forge_github.…`), `test_auto_merge.py` (`auto_merge.merge_args` → `forge_github.merge_args`, `ci_lane.pr_merge_state` → `forge_github.pr_merge_state`), `test_claim_runs.py:772` (`ci_lane.pr_merge` → `forge_github.pr_merge`), `test_pr_sync.py:355-356` (`ci_lane.pr_merge_state|pr_head` → `forge_github.…`), `test_vuln_lane.py` if it patches a moved `ci_lane` name.

**Interfaces:**
- Consumes: Task 2's `forge.Check`, `forge.CommitChecks`, `forge.HostError`, `forge.for_repo`, `GitHubForge`.
- Produces: `GitHubForge.job_of(check: Check) -> str | None`, `failed_log(wt, check) -> str`, `rerun(wt, checks: Sequence[Check]) -> None`, `merge(wt, url, sha, method, title, number, trailer) -> None` (spec C1 rules); `ci_lane.failed_checks(checks: list[Check]) -> list[Check]`.

`ci_lane` gets its host once per call site as `host = forge.for_repo(self.run.repo, self.cfg)` (a small `_forge()` helper method is fine). Events and texts stay identical: `_report` keeps "Not a GitHub Actions job, so no log: …", the name dedupe, the `### name (job N)` headings and `ci-<job>.log`; evidence rows become `Check(n, "fail", url, "" if host.job_of(Check(n, "fail", url)) is not None else f"{n} did not pass on {sha[:12]}")`; local-failure rows become `Check(r.name, "fail", "", failure_report([r]))`; `_ci_evidence` calls `judge(*host.checks_at(self.worktree, sha), names)`; `_auto_merge` keeps letting `ValueError` propagate and catches `HostError` around `host.merge(...)`.

- [ ] **Step 1: Write the failing tests** in `test_forge.py`:
  - `test_job_of_reads_the_actions_job` — `job_of(Check("a", "fail", "https://github.com/o/r/actions/runs/11/job/22")) == "22"`; a non-Actions link and `""` → `None`; no `gh` call logged.
  - `test_failed_log_refuses_a_check_with_no_job` — `pytest.raises(ValueError)` and `gh.jsonl` absent/empty; with a job link, argv `["run", "view", "--job", "22", "--log-failed"]`.
  - `test_rerun_dedupes_and_sorts_runs` — checks with links for runs `30`, `4`, `30`, and one with no run link → argv log `[["run","rerun","30","--failed"], ["run","rerun","4","--failed"]]` (string sort, as today's `sorted` of strings); with the fake failing on the first call, `HostError` is raised and only one call is logged.
  - `test_merge_refuses_before_any_call` — a bad method, a 39-hex sha and (via `forge_github.merge_args` monkeypatched to add `--admin`) a forbidden flag each raise `ValueError` with `gh.jsonl` empty.
  - `test_merge_runs_todays_argv` — `merge(wt, URL, "a"*40, "squash", "T", 7, "Co-Authored-By: x")` logs exactly what `merge_args("squash", URL, "a"*40, "T", 7, "Co-Authored-By: x")` returns.
  - `test_checks_keeps_todays_reads_of_odd_rows` (Review Focus 3) — `forge_github.pr_checks` returning `[{"bucket": None}, {"name": "x", "bucket": "pass"}]` → `[Check("None", "", ""), Check("x", "pass", "")]`, and `ci_lane.failed_checks` of that list is the first only; `_failed_names` gives `["None"]`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge.py`
Expected: FAIL (`AttributeError: 'GitHubForge' object has no attribute 'job_of'`).

- [ ] **Step 3: Implement** the four `GitHubForge` methods per spec C1 (`rerun` iterates `sorted({m.group(1) for c in checks if (m := JOB_LINK.search(c.link))})`), move `JOB_LINK` and `merge_args`, then switch `ci_lane` as described above. `ci_lane` no longer imports `JOB_LINK`, `merge_args` or any moved `gitops` name; it imports `Check`, `HostError`, `MergeState` and the module `forge` from `agentflow.forge`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge.py agentflow/tests/test_ci.py agentflow/tests/test_ci_evidence_lane.py agentflow/tests/test_auto_merge.py agentflow/tests/test_claim_runs.py agentflow/tests/test_pr_sync.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_autonomy.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/forge_github.py agentflow/auto_merge.py agentflow/ci_lane.py agentflow/tests/
git commit -m "Run the ci step's GitHub calls through the forge"
```

---

### Task 4: The other forge callers

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/forge_github.py` (gain `PR_URL` from `views.py:51`, `PR_NUMBER` and `PR_URL_ANY_HOST` from `graph_runs.py:40-41`, `merged_heads(wt, limit)` from `conditions._merged_heads`, `branch_merged(wt, branch)` from `conditions._branch_merged`'s call; `GitHubForge.merged_branches`, `branch_merged`, `pr_url_pattern`, `pr_ref`)
- Modify: `agentflow/feature_lane.py:114-130,1427-1474` (`create_draft_pr`, `update_pr_body` through the forge; `GhError` → `HostError`), `agentflow/retro.py:61-62,1219-1220`, `agentflow/pr_sync_run.py:32-41,186,332,379`, `agentflow/worktree_cleanup_run.py:22-32,129`, `agentflow/sync_lane.py:42-56,348`, `agentflow/conditions.py:22,285-287,318-321,347-359`, `agentflow/views.py:51,348-351,476,900,1015`, `agentflow/graph_runs.py:40-41,82-93,155-166`, `agentflow/graph_build.py:776`, `agentflow/flow.py:258-266`
- Test: `agentflow/tests/test_forge.py`; imports/patch targets only in `test_pr_sync.py:19,354,617` (`pr_sync_run.pr_merge_state` → `forge_github.pr_merge_state`, `MergeState` from `forge`), `test_conditions.py:17` (`GhError`, `gh_json` from `forge_github`), `test_feature_lane.py:17`, `test_retro.py`, `test_sync.py`, `test_wave_lane.py`, `test_backlog_runs.py`, `test_sizing_lane.py`, `test_next_queue.py` wherever they import or patch a moved name.

**Interfaces:**
- Consumes: Task 2/3's `forge.for_repo`, `HostError`, `MergeState`, `PrRef`.
- Produces: `GitHubForge.merged_branches(wt, limit) -> set[str]`, `branch_merged(wt, branch) -> bool`, `pr_url_pattern() -> re.Pattern[str]`, `pr_ref(url) -> PrRef | None`; `views._pr_link(state, host)`; `graph_runs.run_graph(..., host=None)` (see "Interfaces (shared by all tasks)").

Each caller keeps its messages (`conditions`' `"gh failed: {exc}"`, `"no branch to look for"`, both `_branch_merged` replies), events and catch tuples with `HostError` in place of `GhError`. `conditions._merged_heads(ctx)` becomes `forge.for_repo(ctx.repo, ctx.cfg).merged_branches(ctx.repo, 200)`. `sync_lane` calls `host.pr_mergeable(...)`. `graph_runs` keeps every other rule; only the `_PULL`/`_PR_URL` reads become `host.pr_ref(url)` (`ref.number`, `ref.url`).

- [ ] **Step 1: Write the failing tests** in `test_forge.py`:
  - `test_merged_branches_runs_todays_argv` — logs `["pr", "list", "--state", "merged", "--json", "headRefName", "--limit", "200"]` and returns the set of `headRefName` strings (a row with none gives `""`).
  - `test_branch_merged_runs_todays_argv` — logs `["pr", "list", "--head", "b", "--state", "merged", "--json", "number,mergedAt", "--limit", "1"]`; `[]` → `False`, one row → `True`.
  - `test_pr_url_pattern_is_views_old_pattern` — `.pattern == r"https://github\.com/[\w.-]+/[\w.-]+/pull/\d+"`.
  - `test_pr_ref_matches_graph_runs` — `https://github.com/o/r/pull/7` → `PrRef("7", that url)`; `https://ghe.example.com/o/r/pull/7` → `PrRef("7", that url)`; `javascript:alert(1)/pull/3` → `PrRef("3", "")`; `https://github.com/o/r/issues/7` → `None`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge.py`
Expected: FAIL (`AttributeError: … 'merged_branches'`).

- [ ] **Step 3: Implement** the moves and the four methods, then switch every caller in the Files list; remove `PR_URL`, `_PULL`, `_PR_URL` and the two `gh_json` calls from their old modules.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge.py agentflow/tests/test_conditions.py agentflow/tests/test_pr_sync.py agentflow/tests/test_feature_lane.py agentflow/tests/test_retro.py agentflow/tests/test_sync.py agentflow/tests/test_graph_context.py agentflow/tests/test_ask_cli.py agentflow/tests/test_dashboard.py agentflow/tests/test_worktree_cleanup.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/ agentflow/tests/
git commit -m "Route the remaining PR, merge-state and PR-URL reads through the forge"
```

---

### Task 5: The tracker and its callers

**Depends on:** Task 4

**Files:**
- Create: `agentflow/tracker.py`, `agentflow/tracker_github.py`
- Modify: `agentflow/intake.py:25,35,95-97`, `agentflow/module_queue.py:163-164`, `agentflow/backlog.py:48,72-73 (ISSUE_LIST_FIELDS*),583-616,808-825`, `agentflow/issue_status.py:20,30-46,58-162,180`, `agentflow/finding_issue_lane.py:17,56,64-65,80-113`, `agentflow/finding_issues.py:106-110` (drop `create_argv`), `agentflow/feature_lane.py:1862-1866,1900`
- Test: `agentflow/tests/test_tracker.py` (new); `test_forge.py`'s `test_importing_the_pure_modules_loads_no_host` widened to import `agentflow.tracker` too; imports/patch targets only in `test_issue_status.py:14,541,550` (`ISSUE_FIELDS` from `tracker_github`; `issue_status._gh_out` → `tracker_github._gh_out`; `issue_status.LINK_MUTATION` → `tracker_github.LINK_MUTATION`), `test_backlog.py:1074` (`backlog.ISSUE_LIST_FIELDS*` → `tracker_github.…`), `test_finding_issues.py:108` (`finding_issues.create_argv` → `tracker_github.create_argv`), `test_next_queue.py`, `test_backlog_runs.py` wherever they import or patch a moved name.

**Interfaces:**
- Consumes: `forge.HostError`, `forge_github.GhError`, `gh_json`, `_gh`.
- Produces: `tracker.WorkItem` (frozen; fields `id`, `title`, `kind`, `state`, `tags`, `parent`, `predecessors`, `url`, `text`), `tracker.Tracker` (spec C2), `tracker.for_repo(repo, cfg=None) -> Tracker`; `tracker_github.ISSUE_FIELDS`, `ISSUE_LIST_FIELDS`, `ISSUE_LIST_FIELDS_OLD`, `LINK_MUTATION`, `NODE_ID`, `NOT_LISTED`, `_gh_out`, `_json`, `_node_id`, `_closes`, `_api_link`, `_old_gh`, `create_argv`, `GitHubTracker`, `TRACKER`; `feature_lane.issue_line(params, tracker)`.

Caller rules stay in the callers (spec C2 per method): `intake` keeps `issue_number`, `nfc`, `is_epic` and the file text; `module_queue.issue_is_closed` keeps its `(None, why)` texts; `backlog` keeps `ALL_ISSUES` → `None`, `ISSUES_MAX`, `_parse_issues`, notes and catch tuples; `issue_status` keeps `LABEL_DESCRIPTION`, the "not found" retry, `_failed`, every event, and `_comment_link` (which now calls `tracker.comment`); `finding_issue_lane` keeps the "already exists" rule on the raised text, `finding_issues.issue_number`, every event. `render_pr_body` passes `tracker.for_repo(run.repo)`.

Security (`intake.py` is a security-overlay path): the issue number is validated by `intake.issue_number` before `tracker.issue` is called, as today; `NODE_ID` still gates both node ids before the GraphQL argv; no argv gains a value it did not carry.

- [ ] **Step 1: Write the failing tests** in `test_tracker.py` (all with the `gh` fixture, asserting the logged argv):
  - `test_for_repo_returns_one_github_tracker` — as Task 2's forge test, `.name == "github"`.
  - `test_work_item_is_frozen` — construct one with every field; assigning raises `FrozenInstanceError`.
  - `test_issue_runs_intakes_argv` — `["issue", "view", "7", "--json", "title,body,url,labels"]`; a non-dict reply raises `GhError("gh issue view 7 printed no issue")`.
  - `test_issue_state_runs_module_queues_argv` — `["issue", "view", "7", "--json", "state"]`, reply returned raw.
  - `test_open_issues_retries_an_old_gh` — first call fails with `unknown JSON field "blockedBy"` → second argv uses `ISSUE_LIST_FIELDS_OLD`, result `(reply, True)`; `label=None` gives no `--label`; `label="x"` gives `--label x`; `--limit` is `str(limit)`; any other first failure raises with one call logged.
  - `test_issue_status_facts_retries_an_old_gh` — `state,labels,blockedBy` then `state,labels`.
  - `test_labels_and_comment_run_todays_argv` — `add_label` → `["issue", "edit", "7", "--add-label", "x"]`; `remove_label` → `--remove-label`; `create_label(repo, "x")` → `["label", "create", "x"]`; `create_label(repo, "x", "d")` → `["label", "create", "x", "--description", "d"]`; `comment(repo, "7", f)` → `["issue", "comment", "7", "--body-file", str(f)]`; a failing `create_label` raises `GhError` carrying gh's stderr.
  - `test_create_issue_returns_the_url` — argv equals `create_argv("T", str(f), ["a"])`, returns `stdout.strip()`.
  - `test_closing_line` — `closing_line("7", False) == "Closes #7"`, `closing_line("7", True) == "Refs #7"`, no call logged.
  - `test_issue_line_uses_the_tracker` — `feature_lane.issue_line({}, TRACKER) is None`; `issue_line({"issue": 7, "issue_epic": True}, TRACKER) == "Refs #7"`.
  - `test_gather_refuses_a_bad_issue_number_before_the_tracker` (Review Focus 5) — `intake.gather({"issue": "7 --repo x"}, tmp_path)` raises `ValueError`; `gh.jsonl` does not exist.
  - `test_tracker_module_is_pure` — as Task 1's `ast` check, for `tracker.py`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_tracker.py`
Expected: FAIL (`ModuleNotFoundError: agentflow.tracker`).

- [ ] **Step 3: Implement** `tracker.py` (pure, `HostError` imported from `forge`, lazy `for_repo`), `tracker_github.py` (moved bodies unchanged; `GitHubTracker` methods are one-line calls of module-level names, `open_issues`/`issue_status_facts` hold the moved try/retry exactly, `link_pr` is `_api_link`), then switch each caller and drop the moved names from it.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_tracker.py agentflow/tests/test_forge.py agentflow/tests/test_issue_status.py agentflow/tests/test_backlog.py agentflow/tests/test_backlog_runs.py agentflow/tests/test_finding_issues.py agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_next_queue.py agentflow/tests/test_ci.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/ agentflow/tests/
git commit -m "Move the engine's issue calls behind the Tracker protocol"
```

---

### Task 6: `vuln` owns the Dependabot listing calls

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/vuln.py` (two new functions for `backlog.sync_alerts`' calls; every `from agentflow.gitops import GhError, gh_json` inside a function → `from agentflow.forge_github import …`, keeping `commit_at` from `gitops` at `:878`), `agentflow/backlog.py:660-680` (`sync_alerts` calls them; its catch tuples and notes unchanged). `doctor.py` imports neither `GhError` nor `gh_json` today, so it is not edited.
- Test: `agentflow/tests/test_vuln.py:13` import only; `agentflow/tests/test_vuln.py` new tests below

**Interfaces:**
- Consumes: `forge_github.GhError`, `gh_json`.
- Produces: `vuln.list_open_alerts(repo: Path, floor: str) -> Any` (the `gh api {ALERTS_API}?state=open&severity=…` reply, argv exactly `backlog.py:668`'s) and `vuln.open_dependabot_prs(repo: Path) -> Any` (argv exactly `backlog.py:677`'s). Names are plan-level, not spec contracts.

Security (`vuln.py` is a security-overlay path): the argv strings are copied unchanged; `severity_query(floor)` stays the only value interpolated; no new process or network call.

- [ ] **Step 1: Write the failing tests** in `test_vuln.py`: `test_list_open_alerts_runs_backlogs_argv` and `test_open_dependabot_prs_runs_backlogs_argv` — with the `gh_alerts` fixture (`conftest.py:768`; its `log` holds every argv), the logged argv equals what `backlog.sync_alerts` logged before (copy the literal from `backlog.py:668-678`).

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_vuln.py -k "runs_backlogs_argv"`
Expected: FAIL (`AttributeError: module 'agentflow.vuln' has no attribute 'list_open_alerts'`).

- [ ] **Step 3: Implement** the two functions and switch `sync_alerts`; switch `vuln`'s in-function imports.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_vuln.py agentflow/tests/test_backlog.py agentflow/tests/test_dashboard.py agentflow/tests/test_doctor.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/vuln.py agentflow/backlog.py agentflow/tests/test_vuln.py
git commit -m "Move backlog's Dependabot listing calls into vuln"
```

---

### Task 7: The seam rule (C6) as a test

**Depends on:** Task 6

**Files:**
- Create: `agentflow/tests/test_host_seams.py`
- Modify: any engine module the scan flags (expected: none)

**Interfaces:**
- Consumes: the final module layout of Tasks 2–6.
- Produces: `ALLOWED = {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py"}`, `violations(path: Path, source: str) -> list[str]` (an `ast` walk; used by the tests only).

Rules (spec C6), each an `ast` check over `agentflow/*.py` (not `tests/`), skipping `ALLOWED`:
1. a `Constant` equal to `"gh"`;
2. a `Name`, `Attribute.attr` or imported alias equal to `gh_json`, `_gh` or `_gh_out`, except inside `gitops.py`'s `ImportFrom` of `agentflow.forge_github`;
3. a `List`/`Tuple` whose first element is the constant `"api"`, or is `"pr"`, `"issue"`, `"run"` or `"label"` with a second constant element in `{"create", "edit", "view", "list", "checks", "comment", "ready", "merge", "rerun"}`;
4. an `Import`/`ImportFrom` of `agentflow.forge_github` or `agentflow.tracker_github` (or `from agentflow import forge_github`), except inside the body of `for_repo` in `forge.py`/`tracker.py` and `gitops.py`'s re-export block.

- [ ] **Step 1: Write the tests**
  - `test_no_engine_module_runs_gh_outside_the_host_modules` — `violations` is empty for every engine module.
  - `test_allowed_modules_are_exactly_these` — `ALLOWED == {"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py"}`.
  - `test_each_rule_fires` — parametrised synthetic sources, each giving one violation: `x = "gh"`; `from agentflow.gitops import gh_json`; `argv = ["pr", "view", url]`; `argv = ("api", path)`; `import agentflow.forge_github`; `def f():\n    from agentflow import tracker_github`.
  - `test_rules_do_not_fire_on_lookalikes` — `["issue", "task", "after"]` (as in `init.py`), `except GhError:`, `except HostError:`, `["run", "--x"]` → no violation.
  - `test_no_test_patches_a_moved_name_where_it_no_longer_lives` (Review Focus 1) — `ast` over `agentflow/tests/*.py`: for every `monkeypatch.setattr(<module>, "<attr>", …)` (the module named by the test's `from agentflow import <module>` / `import agentflow.<module> as …`) and `monkeypatch.setattr("agentflow.<mod>.<attr>", …)` whose `<attr>` is in `MOVED` (a literal set in the test: the names spec §3 moves, e.g. `pr_checks`, `pr_merge_state`, `pr_merge`, `pr_head`, `job_log`, `check_runs_at`, `mark_pr_ready`, `merge_args`, `JOB_LINK`, `PR_URL`, `gh_json`, `_gh`, `_gh_out`, `_api_link`, `create_argv`, `ISSUE_FIELDS`, `ISSUE_LIST_FIELDS`, `LINK_MUTATION`), the target module has that attribute, and when it is a function its `__module__` is the target module's name. Today's `ci_lane.pr_merge` with `raising=False` is exactly what this catches.
  - `test_nothing_uses_gitops_reexports` (D8) — no `agentflow/*.py` other than `gitops.py`, and no `agentflow/tests/*.py`, imports a name of the re-export block from `agentflow.gitops` or reads it as `gitops.<name>`.

- [ ] **Step 2: Run them**

Run: `PYTEST agentflow/tests/test_host_seams.py`
Expected: PASS. If a rule flags a real module, move that call to the host module (same argv) and run again; if the fix would change an argv, stop with `needs_human`.

- [ ] **Step 3: Check the positive controls really guard**: temporarily add `x = "gh"` to `agentflow/views.py`, run `PYTEST agentflow/tests/test_host_seams.py::test_no_engine_module_runs_gh_outside_the_host_modules`, expect FAIL naming `views.py`, then remove the line and see it pass.

- [ ] **Step 4: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [ ] **Step 5: Commit**

```bash
git add agentflow/tests/test_host_seams.py
git commit -m "Pin the host seam rule with an AST scan"
```

---

### Task 8: Docs, changelog and version

**Depends on:** Task 7

**Files:**
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` (`ENGINE_VERSION`), `ARCHITECTURES.md` §5 and §5.1, `CLAUDE.md` "Engine architecture"
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py` (unchanged files)

**Interfaces:** none.

- [ ] **Step 1: Write the docs** (spec §5):
  - `CHANGELOG.md` under `## [Unreleased]` → `### Changed`: one line: the engine's GitHub calls now go through the `forge` and `tracker` modules (`forge_github`, `tracker_github`); nothing behaves differently; `gitops`' re-exports of the moved names are removed in A2.
  - `ARCHITECTURES.md` §5 module map and §5.1 reference: rows for `forge.py`, `tracker.py`, `forge_github.py`, `tracker_github.py`; `gitops`, `auto_merge`, `issue_status`, `ci_lane`, `views`, `graph_runs`, `conditions`, `intake`, `backlog`, `finding_issues` rows no longer name a moved function.
  - `CLAUDE.md` "Engine architecture": one paragraph on the seams (`forge`/`tracker`, `for_repo`, the two GitHub modules, the `vuln`/`doctor` exception, the A2 removal of the re-exports), and the lines naming `gitops.pr_merge`, `auto_merge`'s `gh pr merge` argv and `issue_status`' functions point at `forge_github`/`tracker_github`.
- [ ] **Step 2: Bump the version**: `pyproject.toml` `[project] version` and `pack.ENGINE_VERSION` to `3.60` (check `git show origin/main:agentflow/pack.py | grep ENGINE_VERSION` first and go past it if `main` moved); rename `## [Unreleased]` to `## [3.60] - <today>` and add an empty `## [Unreleased]` above it.
- [ ] **Step 3: Run the checks**

Run: `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py`, then `git diff --exit-code ca5759b -- agentflow/tests/fixtures/explain/`, then `uvx ruff@0.17.4 check .`
Expected: PASS; no diff; `All checks passed!`

- [ ] **Step 4: Commit**

```bash
git add CHANGELOG.md pyproject.toml agentflow/pack.py ARCHITECTURES.md CLAUDE.md
git commit -m "Document the host seams and release 3.60"
```

The full suite (`PYTEST agentflow/tests`, 25–60 min) runs in the run's verify gate (`engine_tests`), not inside a task.
