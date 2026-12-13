# GitHub Enterprise E2 (the forge: PRs, CI and git over HTTPS on a GHE host) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Inside an agentflow run the runner commits after each task's gates. An agent never commits.

**Goal:** A repository whose `origin` matches a GitHub Enterprise connection runs the whole GitHub path (draft PR, CI checks and logs, the fix loop, mark ready, `ci.auto_merge`) through the existing `gh` code with a per-call GHE environment. The runner's own git calls over HTTPS carry the connection's token as a header scoped to `https://<hostname>/`. E1's "not shipped" refusals go away.

**Architecture:** `forge_github.GitHubForge` and `tracker_github.GitHubTracker` each hold a `GhHost`. `GhHost(None, None)` is github.com, and its calls stay byte-identical (no `host=` argument, `env=None`). A GHE host builds each call's env lazily: `ghe_auth.gh_env(conn, ghe_auth.token(conn), os.environ)`, plus `GH_REPO=<hostname>/<owner>/<name>` taken from the call directory's `origin`. `forge.for_repo` and `tracker.for_repo` resolve the connection (`integrations_run.ghe_connection_for`, which reads no token) after the switch check. `git_auth.env_for` gains a third branch. `run_started` records `ghe_host` and `ghe_git_auth` (C10). Resuming after `origin` has moved host is refused. Writes owed while GHE is off, or while it has no connection, wait as `host_write_pending` with host `github_enterprise`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`. pytest with `agentflow/tests/bin/gh` (the fake `gh`, which already logs `GH_HOST` and the names of the token variables to `$FAKE_GH_ENV_LOG`). Real git uses a loopback smart-HTTP server (`FakeAdo.serve_git`, as in `test_git_auth.py`).

**Spec:** `docs/specs/agentflow-github-enterprise-proposal.md` (approved). Read sections 1 (D24, D26, D11), 2 ("Until E2 ships"), 3, 5, 7 (`ghe git auth`), Contracts C2, C6 and C10, Security, Testing strategy, and Rollout row **E2**. E1 is merged: `integrations.GheConnection`, `match_ghe`, `parse_ghe_connections`, `NO_GHE_CONNECTION_LINE`, `integrations_run.enterprise_hosts`/`ghe_connection_for`, `ghe_auth` (C6) and the doctor `ghe` rows (C9) all exist.

## Global Constraints

- Engine imports stay stdlib + `yaml`, with no new dependency and no HTTP client (D5: `gh` is the client). No project names in engine files (`test_portability.py`).
- Every source file stays under 1,000 lines. `doctor.py` (1,336), `pipeline.py` (1,349), `state.py` (1,565) and `gitops.py` (1,783) are already over: add at most ~10 lines to each and put new logic in the modules this plan names.
- With default switches (`github: true`, `azure_devops: false`, `github_enterprise: false`) nothing changes. `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. Every github.com `gh` call keeps its argv and runs with `env=None`. Every existing test that patches a `forge_github`/`tracker_github` function with a fixed-arity lambda keeps passing, so github.com methods call the module functions with exactly today's arguments.
- `ghe_auth` is imported only after a GHE switch check: lazily, inside `forge_github.enterprise_host`, inside `git_auth`'s GHE branch, and inside the new doctor module. Never at module level in `forge_github`, `tracker_github`, `git_auth`, `pipeline`, `state` or `config_trust`.
- The token never appears in argv, `os.environ`, an event, a log, a `Check`, an exception text or `.git/config`. It reaches `gh` only through one subprocess's `env`, and `git` only through one subprocess's `GIT_CONFIG_*` env. Messages name the connection (`<hostname>/<organization>`) and the source label, never the value.
- A GHE `gh` call's env comes from `ghe_auth.gh_env` (all four `gh` token variables removed, then `GH_HOST` and `token_variable(hostname)` set, D9), plus `GH_REPO`. No GHE call runs without `GH_HOST`, and no github.com call carries one.
- The git header for GHE is scoped to exactly `https://<hostname>/` (or the test seam `AGENTFLOW_GHE_GIT_BASE` = `http://127.0.0.1:<port>/`, only under `AGENTFLOW_TESTING=1`). An SSH origin and `git_auth: credential_manager` get no header.
- Spec texts are copied verbatim: `NO_GHE_CONNECTION_LINE`, `PARKED_LINE["github_enterprise"]`. `forge.GHE_NOT_SHIPPED_LINE` is deleted (C2: "E1 only, E2 deletes it").
- No new config key, route or dashboard tab, so the four per-key obligations and `docs/feature-map.md` are untouched. E5 owns the feature-map entry, playbook §20 and `ARCHITECTURES.md`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!`. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- Outside this plan: adding `agentflow/ghe_auth.py`, `git_auth.py` and `forge_github.py` to `overlays.security.when_paths` edits `.agentflow/config.yaml`. That path is forbidden in a run, so a human does it.

## Review Focus

1. **A worktree that also has a github.com remote** (a fork's `upstream`), with a `*.ghe.com` connection. `gh` ranks `upstream` above `origin` when it infers a repository, and `GH_TOKEN` holds the GHE token for `*.ghe.com` (D9), so without a pin the token could go to github.com. Expected: every GHE call carries `GH_REPO=<hostname>/<owner>/<name>` from `origin`. A call whose `origin` is not on the connection's host is refused before any token is read. Pinned in Task 1.
2. **Existing tests and callers patch the module functions with two-argument lambdas** (`lambda wt, url: rows`). Expected: github.com methods pass no `host=`, so those patches still work and the github.com argv and env are unchanged. Pinned in Task 1.
3. **The token source fails mid-run** (keychain locked, the variable unset). Expected: a `GhError` (so every `except GhError` path keeps its meaning) whose text names the connection and the source, never a value. No `gh` runs. Pinned in Tasks 1 and 3.
4. **The connection is removed, or the user file breaks, between start and a step.** Expected: `for_repo` raises `HostError(NO_GHE_CONNECTION_LINE)` (or the layer error's text) and never falls back to the github.com forge. Resuming after `origin` moved to another host is refused like a changed config. Pinned in Tasks 3 and 5.
5. **A look-alike or redirected host.** Expected: an origin `https://github.contoso.com.evil.test/...` gets no header. The header key is exactly `http.https://github.contoso.com/.extraheader`, so a redirect to another host carries nothing. A PR URL or job link on another host is not rendered as a link and is not read. Pinned in Tasks 1 and 4.

---

## File Structure

| File | Change | Responsibility · interface · imported by |
|---|---|---|
| `agentflow/forge_github.py` | modify | `GhHost`, `GITHUB_COM`, `enterprise_host(conn)`, `enterprise_connection(repo, cfg)`, `forge_for_enterprise(conn)`, `GHE_ORIGIN_LINE`. `_gh`/`gh_json` and every function that runs `gh` take a keyword-only `host`. `GitHubForge(host)` gets host-aware PR, job-link and `pr_ref` patterns. Imported by `forge.for_repo`, `tracker_github`, `gitops` (re-exports). ~+90 lines. |
| `agentflow/tracker_github.py` | modify | `GitHubTracker(host)`, `tracker_for_enterprise(conn)`. Its functions take a keyword-only `host`. Imported by `tracker.for_repo`. ~+30 lines. |
| `agentflow/forge.py`, `agentflow/tracker.py` | modify | The GHE branch of `for_repo` returns the GHE forge/tracker. `GHE_NOT_SHIPPED_LINE` is deleted. |
| `agentflow/pipeline.py` | modify | `start_refusal` drops the D15 clause. `start` passes `ghe_host`/`ghe_git_auth` to `Run.create`. |
| `agentflow/git_auth.py` | modify | The GHE branch of `env_for`, `ghe_source(repo)`, the GHE part of `explain`, `GHE_REJECTED_LINE`, `_ghe_seam_scope()`. `redact` already scrubs an `x-access-token:` header and gets only a test. ~+90 lines (to ~330). |
| `agentflow/state.py` | modify | `Run.create(..., ghe_host=None, ghe_git_auth=None)`. The reducer copies `ghe_host` into state. |
| `agentflow/config_trust.py` | modify | `GHE_HOST_MOVED`, `ghe_host_moved(run) -> str | None`. `pin_hosts` raises `ConfigUntrusted` with it. |
| `agentflow/integrations_run.py`, `agentflow/claim_sync.py` | modify | `ghe_off(cfg, repo, run=None)`. Owed `claim_release` with host `github_enterprise`. `_settle` waits on a GHE write while no connection matches. |
| `agentflow/doctor_ghe.py` | **create** | `ghe_git_row(repo, conn) -> Check` and `GHE_GIT_FIX`: the `ghe git auth` row. An actor that runs `git ls-remote origin HEAD`. Imports `doctor` (`Check`, `run_bounded`, `_last_line`), `git_auth`, `git_network`, `gitops`. Imported lazily by `doctor._ghe_checks`. ~70 lines. |
| `agentflow/doctor.py` | modify | `_ghe_checks` appends `doctor_ghe.ghe_git_row` last. ~4 lines. |
| `agentflow/tests/test_forge_github_ghe.py`, `test_tracker_github_ghe.py`, `test_git_auth_ghe.py`, `test_ghe_run_record.py`, `test_ghe_owed.py`, `test_doctor_ghe_git.py`, `test_ghe_run.py` | **create** | One per task, below. |
| `agentflow/tests/test_forge_ghe.py`, `test_integrations_run_ghe.py` | modify | E1's "not shipped" tests become "ships" tests. |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | modify | Changelog line and version 3.80. |

---

### Task 1: `GhHost` and the GitHub Enterprise forge in `forge_github.py`

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/forge_github.py`
- Test: `agentflow/tests/test_forge_github_ghe.py` (create)

**Interfaces:**
- Consumes: `integrations.GheConnection(index, hostname, organization, token, git_auth)`, `ghe_auth.token(conn) -> str`, `ghe_auth.gh_env(conn, token, parent) -> dict`, `ghe_auth.GhEnterpriseAuthError` (`.fix`), `integrations_run._origin_url(repo) -> str | None`, `forge.Remote.parse(url, enterprise_hosts)`, `forge.GITHUB_ENTERPRISE`.
- Produces:
  - `@dataclass(frozen=True) class GhHost: hostname: str | None; token_env: Callable[[], dict[str, str]] | None`
  - `GITHUB_COM = GhHost(None, None)`
  - `enterprise_host(connection: GheConnection) -> GhHost`: `hostname=connection.hostname`. `token_env` runs `ghe_auth.gh_env(connection, ghe_auth.token(connection), os.environ)` when called, never earlier. `ghe_auth` is imported inside this function.
  - `forge_for_enterprise(connection: GheConnection) -> GitHubForge`: `GitHubForge(enterprise_host(connection))`.
  - `GHE_ORIGIN_LINE = "This GitHub Enterprise call is for {host}, but the repository's origin is not on that host; nothing was sent."`
  - `gh_json(args, cwd=None, *, host: GhHost = GITHUB_COM)` and `_gh(args, cwd, timeout=120, *, host: GhHost = GITHUB_COM)`. Every function that runs `gh` (`pr_checks`, `_commit_rows`, `check_runs_at`, `statuses_at`, `job_log`, `rerun_failed`, `update_pr_body`, `pr_head`, `pr_merge_state`, `pr_mergeable`, `pr_merge`, `pr_comment`, `mark_pr_ready`, `create_draft_pr`, `merged_heads`, `branch_merged`) gains `*, host: GhHost = GITHUB_COM` and passes it on.
  - `class GitHubForge: def __init__(self, host: GhHost = GITHUB_COM)`, with attribute `host`. `name` is `"github"` for `GITHUB_COM` and `forge.GITHUB_ENTERPRISE` for any other host. `FORGE = GitHubForge(GITHUB_COM)`.

- [x] **Step 1: Write the failing tests** in `test_forge_github_ghe.py`. Fixtures: the conftest `gh` fixture (fake `gh` first on PATH), `FAKE_GH_ENV_LOG` set to a tmp file, a recorder that wraps `forge_github.subprocess.run` and keeps each call's `env` kwarg, `integrations_run._origin_url` patched to `lambda repo: ORIGIN`, `ORIGIN = "https://github.contoso.com/fabrikam/app.git"`, `CONN = GheConnection(0, "github.contoso.com", "fabrikam", "env:MY_GHE", "token")`, `MY_GHE=SENTINEL` (`"ghe_sentinel_0123456789"`), and in the parent env `GH_TOKEN=parent_gh`, `GITHUB_TOKEN=parent_github`, `GH_ENTERPRISE_TOKEN=parent_ent`, `GH_HOST=github.com`.
  - `test_github_com_forge_is_unchanged`: `forge_github.FORGE.host == GhHost(None, None)`, `FORGE.name == "github"`. `FORGE.mark_ready(tmp, URL)` runs `["gh", "pr", "ready", URL]` with `env=None`.
  - `test_github_com_methods_call_module_functions_with_todays_arguments`: patch `forge_github.pr_checks` with `lambda wt, url: []` and `forge_github.mark_pr_ready` with `lambda wt, url: None`. `FORGE.checks(...)` and `FORGE.mark_ready(...)` do not raise.
  - `test_ghe_call_env` (parametrized `("github.contoso.com", "GH_ENTERPRISE_TOKEN")`, `("contoso.ghe.com", "GH_TOKEN")`, with `ORIGIN` on that host): `forge_for_enterprise(conn).mark_ready(tmp, pr_url)`. The recorded env has `GH_HOST == hostname`, `env[var] == SENTINEL`, none of the other three token variables, and `GH_REPO == f"{hostname}/fabrikam/app"`. The fake's env log shows `GH_HOST == hostname` and `tokens == [var]`. `os.environ` is unchanged (no `GH_REPO`, `GH_TOKEN` still `parent_gh`).
  - `test_ghe_reads_no_token_until_a_call`: patch `ghe_auth.token` with a recorder. Building `forge_for_enterprise(CONN)` records nothing. One call records `[CONN]`.
  - `test_ghe_token_error_is_a_gh_error_and_runs_nothing`: `MY_GHE` unset. `pytest.raises(GhError)` whose text contains `github.contoso.com/fabrikam` and `MY_GHE`. No `gh` call was logged.
  - `test_ghe_origin_on_another_host_is_refused_before_the_token`: `_origin_url` returns `https://github.com/fabrikam/app.git`. `GhError(GHE_ORIGIN_LINE.format(host="github.contoso.com"))`. `ghe_auth.token` was never called and no `gh` ran.
  - `test_ghe_pr_url_pattern`: `fullmatch` accepts `https://github.contoso.com/fabrikam/app/pull/7`. It rejects `https://github.com/fabrikam/app/pull/7`, `https://github.contoso.com.evil.test/f/a/pull/7`, `http://github.contoso.com/f/a/pull/7` and `https://github.contoso.com/f/a/pull/1234567890`. `FORGE.pr_url_pattern()` is still `forge_github.PR_URL`.
  - `test_ghe_pr_ref`: `pr_ref("https://github.contoso.com/f/a/pull/7") == PrRef("7", that url)`, and `pr_ref("https://evil.test/f/a/pull/7") == PrRef("7", "")`.
  - `test_ghe_job_of_and_rerun_read_only_the_hosts_links`: `job_of(Check("b", "fail", "https://github.contoso.com/f/a/actions/runs/11/job/22")) == "22"`. The same link on `github.com` or `evil.test` gives None. `rerun` over both links runs `run rerun 11 --failed` once and nothing for the other host.
  - `test_ghe_draft_pr_and_merge_use_the_host_env`: `create_draft_pr` and `merge(...)` (fake `gh`) each log `GH_HOST == "github.contoso.com"`.

- [x] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_github_ghe.py --import-mode=prepend -q`
Expected: FAIL (`ImportError: cannot import name 'GhHost'`).

- [x] **Step 3: Implement in `agentflow/forge_github.py`**
  - `_call_env(host: GhHost, cwd: Path | None) -> dict[str, str] | None`: None for `host.hostname is None`. For GHE, in this order: `cwd` None → `GhError`. `Remote.parse(integrations_run._origin_url(cwd), frozenset({host.hostname}))` must be a `GITHUB_ENTERPRISE` remote with `hostname == host.hostname`, else `GhError(GHE_ORIGIN_LINE…)`. Then `env = host.token_env()` (a `GhEnterpriseAuthError` becomes `GhError(f"{exc} {exc.fix}")`). Then `env["GH_REPO"] = f"{host.hostname}/{remote.owner}/{remote.name}"`.
  - `_gh` and `gh_json` pass `env=_call_env(host, cwd)` to `subprocess.run`. `create_draft_pr` goes through `_gh` (same argv and timeout).
  - In `GitHubForge`, each method calls the module function with `**self._kw`, where `_kw = {} if host.hostname is None else {"host": host}`. For GHE, `pr_url_pattern()` returns `re.compile(rf"^https://{re.escape(h)}/[\w.-]+/[\w.-]+/pull/\d{{1,9}}$")`, and the job link is `re.compile(rf"^https://{re.escape(h)}/[\w.-]+/[\w.-]+/actions/runs/(\d+)/job/(\d+)")`. `pr_ref` keeps the URL only when the host's PR pattern fullmatches it. github.com keeps `PR_URL`, `JOB_LINK` and `PR_URL_ANY_HOST` as they are.
  - Import `integrations_run` at module level only if that makes no cycle (it imports `forge`, `integrations`, `layers`, `events`). Otherwise import it inside `_call_env`.

- [x] **Step 4: Run the new tests and the github.com forge and CI tests, and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_github_ghe.py agentflow/tests/test_forge.py agentflow/tests/test_host_seams.py agentflow/tests/test_ci.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint and hand off.** `uvx ruff@0.17.4 check .` prints `All checks passed!`. The runner commits.

---

### Task 2: The GitHub Enterprise tracker in `tracker_github.py`

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/tracker_github.py`
- Test: `agentflow/tests/test_tracker_github_ghe.py` (create)

**Interfaces:**
- Consumes: `forge_github.GhHost`, `GITHUB_COM`, `enterprise_host(conn)`, and `_gh`/`gh_json` with `host=` (Task 1).
- Produces: `class GitHubTracker: def __init__(self, host: GhHost = GITHUB_COM)`. `name` is `"github"` for github.com and `"github_enterprise"` otherwise. `finding_format` and `ref_prefix` are unchanged. `TRACKER = GitHubTracker(GITHUB_COM)`. `tracker_for_enterprise(connection: GheConnection) -> GitHubTracker`. `issue`, `issue_state`, `issue_status_facts`, `open_issues`, `_gh_out`, `_json` and `_api_link` gain `*, host: GhHost = GITHUB_COM`.

- [ ] **Step 1: Write the failing tests** (the same fixtures as Task 1: fake `gh`, env log, `_origin_url` patched, `MY_GHE`).
  - `test_github_com_tracker_is_unchanged`: `TRACKER.name == "github"`. `TRACKER.add_label(repo, "5", "x")` runs with `env=None` and today's argv.
  - `test_ghe_tracker_calls_carry_the_host` (parametrized over `issue`, `issue_state`, `open_issues`, `add_label`, `remove_label`, `create_label`, `comment`, `create_issue`, `link_pr`): every logged call has `GH_HOST == "github.contoso.com"` and `tokens == ["GH_ENTERPRISE_TOKEN"]`, and every recorded env has `GH_REPO == "github.contoso.com/fabrikam/app"`.
  - `test_ghe_tracker_name_and_format`: `tracker_for_enterprise(CONN).name == "github_enterprise"`, `ref_prefix == "#"`, `finding_format == "markdown"`.
  - `test_ghe_tracker_token_error_is_a_gh_error`: `MY_GHE` unset makes `add_label` raise a `GhError` that names the connection, and runs nothing.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_tracker_github_ghe.py --import-mode=prepend -q`
Expected: FAIL (`ImportError: cannot import name 'tracker_for_enterprise'`).

- [ ] **Step 3: Implement** `GitHubTracker.__init__`, `**self._kw` forwarding as in Task 1, and `tracker_for_enterprise(conn) = GitHubTracker(forge_github.enterprise_host(conn))`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_tracker_github_ghe.py agentflow/tests/test_tracker.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: PASS. If `test_tracker.py` does not exist, run the tests that import `tracker_github` instead (`grep -l tracker_github agentflow/tests/*.py`).

- [ ] **Step 5: Lint and hand off.**

---

### Task 3: `for_repo` returns the GHE forge and tracker, and E1's refusals go

**Depends on:** Task 1, Task 2

**Files:**
- Modify: `agentflow/forge.py` (the GHE branch of `for_repo`, delete `GHE_NOT_SHIPPED_LINE`), `agentflow/tracker.py` (the branch and its import), `agentflow/forge_github.py` (`enterprise_connection`), `agentflow/pipeline.py` (`start_refusal`, the `StartRefused` docstring)
- Test: `agentflow/tests/test_forge_ghe.py`, `agentflow/tests/test_integrations_run_ghe.py` (modify)

**Interfaces:**
- Consumes: `integrations_run.ghe_connection_for(repo, cfg) -> GheConnection | None`, `integrations.NO_GHE_CONNECTION_LINE`, `layers.LayerError`, `forge_for_enterprise`, `tracker_for_enterprise`.
- Produces: `forge_github.enterprise_connection(repo: Path, cfg: Config) -> GheConnection`. It raises `HostError(str(exc))` for a `LayerError` and `HostError(integrations.NO_GHE_CONNECTION_LINE)` for None. It reads `origin` and the user file, and no token. `forge.for_repo` GHE branch: switch off → `HostOff("github_enterprise")` before any import; switch on → `forge_github.forge_for_enterprise(forge_github.enterprise_connection(Path(repo), cfg))`. `tracker.for_repo` does the same with `tracker_github.tracker_for_enterprise`. Neither needs `switches.github`.

- [ ] **Step 1: Change the E1 tests to what E2 promises**
  - In `test_forge_ghe.py`, replace `test_ghe_on_is_not_shipped` with `test_ghe_on_returns_the_enterprise_forge_and_tracker`. In the fresh interpreter (`_run`), give `repo` a git `origin` of `https://github.contoso.com/fabrikam/app.git` (`git init` and `git remote add` in a temp dir), write a user file with one connection (`XDG_CONFIG_HOME` pointed at a temp dir), and set `cfg(True)`. Then `forge.for_repo(...).name == "github_enterprise"` and `tracker.for_repo(...).name == "github_enterprise"`, and the loaded set is `['agentflow.forge_github', 'agentflow.tracker_github']`, so `ghe_auth` is not imported before a call.
  - Add `test_ghe_on_with_no_matching_connection_raises_the_line`: the origin owner is `other`. Both `for_repo`s raise `HostError` whose text equals `NO_GHE_CONNECTION_LINE`, and nothing is a `GitHubForge` for github.com.
  - Add `test_ghe_on_with_an_unreadable_user_file_raises_host_error`: the user file is `github_enterprise: [x`. Both raise `HostError`, not `LayerError`.
  - Replace `test_not_shipped_line_is_the_spec_text` with `test_not_shipped_line_is_gone`: `not hasattr(forge, "GHE_NOT_SHIPPED_LINE")`.
  - Add `test_github_off_and_ghe_on_still_gives_the_ghe_forge`: `Switches(False, False, True)` returns the GHE forge.
  - Add `test_default_switches_on_github_load_no_ghe_auth`: in a fresh interpreter with GHE off and a github.com origin, `forge.for_repo` and `git_auth.env_for` leave `agentflow.ghe_auth` out of `sys.modules`.
  - In `test_integrations_run_ghe.py`: `test_start_refusal_ghe` asserts `start_refusal(...) is None` with the switch on, and keeps `PARKED_LINE["github_enterprise"]` with it off. `test_run_dry_run_is_refused_on_ghe` becomes `test_run_dry_run_on_ghe`: exit 0, `"dry run:"` in stdout, no run directory created.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_ghe.py agentflow/tests/test_integrations_run_ghe.py --import-mode=prepend -q`
Expected: FAIL (the HostError is still `GHE_NOT_SHIPPED_LINE`, and the dry run is refused).

- [ ] **Step 3: Implement** the two branches, `enterprise_connection`, the deletion of `GHE_NOT_SHIPPED_LINE` (and its import in `tracker.py`), and `start_refusal` without the D15 clause. Update `for_repo`'s docstring: "the GHE branch reads `origin` and the user file, never a token". Run `grep -rn GHE_NOT_SHIPPED agentflow` and expect no hit.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_ghe.py agentflow/tests/test_integrations_run_ghe.py agentflow/tests/test_forge.py agentflow/tests/test_host_seams.py agentflow/tests/test_switches.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and hand off.**

---

### Task 4: Git over HTTPS for GHE in `git_auth.py`

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/git_auth.py`
- Test: `agentflow/tests/test_git_auth_ghe.py` (create; `test_git_auth.py` is already 1,077 lines)

**Interfaces:**
- Consumes: `integrations_run.switches()`, `integrations_run._origin_url`, `integrations_run.enterprise_hosts()`, `integrations.parse_ghe_connections`, `integrations.match_ghe`, `layers.load_user_settings().github_enterprise`, `ghe_auth.token`, `ghe_auth.source_name`, `ghe_auth.source_label`, `ghe_auth.account`, `ghe_auth.drop_cached`, `ghe_auth.GhEnterpriseAuthError`.
- Produces:
  - `env_for(repo)` gains its third branch. It applies when GHE is on, `origin` is `https`, `Remote.parse(url, enterprise_hosts())` is a `GITHUB_ENTERPRISE` remote, `match_ghe` finds a connection, and that connection's `git_auth == "token"`. Each check runs only if the earlier ones passed, and `ghe_auth` is imported only after all of them. Then `{"GIT_CONFIG_COUNT": str(i+1), f"GIT_CONFIG_KEY_{i}": f"http.{scope}.extraheader", f"GIT_CONFIG_VALUE_{i}": "Authorization: Basic " + b64("x-access-token:" + token)}`, with `i = _next_index()` and `scope = _ghe_seam_scope() or f"https://{conn.hostname}/"`. A `GhEnterpriseAuthError` becomes `GitError(f"{exc} {exc.fix}")`. A `LayerError` becomes `GitError(str(exc))`. The early return becomes `if not (switches.azure_devops or switches.github or switches.github_enterprise)`.
  - `_ghe_seam_scope() -> str | None`: `http://127.0.0.1:<port>/` when `AGENTFLOW_TESTING == "1"` and `AGENTFLOW_GHE_GIT_BASE` fullmatches that form with port 1..65535. Otherwise None. It mirrors `github_auth.seam_scope`, and `github_auth` is not imported.
  - `ghe_source(repo: Path) -> str | None`: None unless GHE is on and `origin` is an HTTPS GHE remote matching a connection. Then `"credential_manager"` for that `git_auth`, else `ghe_auth.source_name(conn.token)`. Reads no token and never raises (a `LayerError` gives None).
  - `GHE_REJECTED_LINE = "GitHub Enterprise ({who}) refused the token the runner sent; replace it (github_enterprise.connections) or check that it may read this repository. No other source was tried."`
  - `explain(text, env)` checks GHE first. When `env` holds a `GIT_CONFIG_KEY_*` value `http.<scope>.extraheader` whose scope is neither `https://github.com/` nor the GitHub seam, and `text` holds `_FAILED + scope` or `_NO_USER + scope.rstrip('/') + "'"`, it puts `GHE_REJECTED_LINE` in front of `text`. `who` is `ghe_auth.account(conn)` when exactly one valid connection has that scope's hostname (for the seam scope: all valid connections), else the hostname (the seam's `127.0.0.1:<port>`). Each of those connections gets `ghe_auth.drop_cached`. Otherwise the GitHub logic runs as today. A call whose env has no GHE header imports nothing of GHE. It never raises.

- [ ] **Step 1: Write the failing tests** in `test_git_auth_ghe.py`. Reuse `GH_SENTINEL`, `_recording`, `gh_leaks`, `git`, `_http_backend` and `Served` from `test_git_auth`, and `FakeAdo` from `fake_ado`. Add `write_ghe_user(enabled=True, token="env:MY_GHE", git_auth="token", hostname="github.contoso.com")` and `GHE_ORIGIN = "https://github.contoso.com/fabrikam/app.git"`.
  - `test_env_for_ghe_gives_the_three_variables`: the key is `http.https://github.contoso.com/.extraheader`, and the value decodes to `x-access-token:` + sentinel.
  - `test_env_for_ghe_is_empty` (parametrized): GHE off (and then `ghe_auth` is not in a fresh interpreter's `sys.modules`); an ssh origin `git@github.contoso.com:fabrikam/app.git`; `credential_manager`; another owner; `https://github.contoso.com.evil.test/fabrikam/app.git`; no connections. In each case, a recorder on `ghe_auth.token` stays empty.
  - `test_env_for_ghe_with_github_off`: `github: false`, GHE on gives the header.
  - `test_env_for_ghe_appends_after_existing_git_config`: with `GIT_CONFIG_COUNT=2`, the entry is index 2 and the count is 3.
  - `test_env_for_ghe_token_failure_is_loud`: `MY_GHE` unset raises a `GitError` naming `github.contoso.com/fabrikam`, never a value.
  - `test_env_for_ghe_never_writes_os_environ`.
  - `test_ghe_seam_scope`: only `http://127.0.0.1:<1..65535>/` under `AGENTFLOW_TESTING=1`. `http://localhost:1/`, port 0 and port 70000 give None.
  - `test_redact_scrubs_the_ghe_header`: the sentinel, its base64 form and the base64 form without padding all become `[redacted]`.
  - `test_explain_ghe_rejected_names_the_connection_and_drops_the_cache`: `"fatal: Authentication failed for 'https://github.contoso.com/fabrikam/app.git/'"` with the GHE env gives `GHE_REJECTED_LINE.format(who="github.contoso.com/fabrikam")` followed by the text, and `drop_cached` was called once with that connection. With two connections on the host, `who == "github.contoso.com"`.
  - `test_explain_ghe_leaves_other_text_and_github_alone`: other failures come back unchanged. The GitHub `REJECTED_TEXT` with a GitHub env still gets `GITHUB_REJECTED_LINE`.
  - `test_ghe_source` (parametrized): `keychain`, `file` and `env:MY_GHE` give `keychain`, `file` and `env`; `credential_manager` gives `credential_manager`; GHE off, ssh or no match gives None; an unreadable user file gives None.
  - Real git (a `ghe_served` fixture copied from `gh_served`, with `AGENTFLOW_GHE_GIT_BASE` instead of `AGENTFLOW_GITHUB_GIT_BASE`, `_origin_url` patched to `GHE_ORIGIN`, and the server requiring `Basic base64("x-access-token:" + sentinel)`): `test_ghe_token_reaches_a_remote_that_requires_the_header`. `git ls-remote origin` fails without `env_for` and passes with it. `gitops.push`, `gitops.sync_branch` and `claims._ls_remote` succeed. The sentinel is in no recorded argv, no `.git/config` and no `os.environ` value.
  - `test_ghe_wrong_token_is_explained`: `MY_GHE=wrongtoken0123`. `gitops.sync_branch` returns a line starting with `GitHub Enterprise (github.contoso.com/fabrikam) refused the token`.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth_ghe.py --import-mode=prepend -q`
Expected: FAIL (`env_for` returns `{}`, and `ghe_source` is undefined).

- [ ] **Step 3: Implement** the branch, `_ghe_seam_scope`, `ghe_source`, `GHE_REJECTED_LINE` and the GHE part of `explain`, as given under Interfaces. Build the header triple in a private `_header_env(token, index, scope)` inside `git_auth.py`. Do not import `github_auth` for it.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_git_auth_ghe.py agentflow/tests/test_git_auth.py agentflow/tests/test_github_https_run.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and hand off.**

---

### Task 5: `run_started` records the GHE host, and a moved host is refused on resume (C10)

**Depends on:** Task 3, Task 4
**Parallel group:** B

**Files:**
- Modify: `agentflow/state.py` (`Run.create`, the `run_started` reducer), `agentflow/pipeline.py` (`start`), `agentflow/config_trust.py`
- Test: `agentflow/tests/test_ghe_run_record.py` (create)

**Interfaces:**
- Consumes: `git_auth.ghe_source(repo)` (Task 4), `integrations_run.ghe_connection_for`, `integrations_run.enterprise_hosts`, `integrations_run._origin_url`, `forge.Remote.parse`.
- Produces:
  - `Run.create(..., github_git_auth=None, ghe_host: str | None = None, ghe_git_auth: str | None = None)`. Each one that is not None becomes a key of `run_started`. The reducer copies a non-empty str `ghe_host` into `state["ghe_host"]`. A run without it has no such key, so the default state shape is unchanged.
  - In `pipeline.start`, when `integrations.GHE in integrations.needs(cfg.hosts)`, `ghe_host = integrations_run.ghe_connection_for(repo, cfg).hostname` and `ghe_git_auth = git_auth.ghe_source(repo)`. Both are None for any other pair.
  - `config_trust.GHE_HOST_MOVED = "{run} started on GitHub Enterprise host {host}, and origin is not on that host now; a run never changes host. Put origin back, or cancel the run and start a new one."`
  - `config_trust.ghe_host_moved(run: Run) -> str | None`: None when `run.state` has no `ghe_host`. Otherwise it parses `origin` with `enterprise_hosts()` and returns the formatted line unless the result is a GHE remote whose `hostname` equals `ghe_host`. A `LayerError` returns its text (fails closed). `pin_hosts(run, cfg)` raises `ConfigUntrusted("", line)` when this returns a line.

- [ ] **Step 1: Write the failing tests.** Use `flow_repo` with `_origin_url` patched to the GHE origin, a GHE user file with `env:MY_GHE`, and `ghe_auth.token` patched with a recorder.
  - `test_run_started_records_ghe_host_and_source` (parametrized `env:MY_GHE` → `env`, `keychain` → `keychain`, `credential_manager` → `credential_manager`): `ghe_host == "github.contoso.com"` and `ghe_git_auth` is as given. No token was read, and the sentinel is not in the event.
  - `test_run_started_has_no_ghe_keys_on_github_com`: a github.com origin gives neither key, and `state` has no `ghe_host`.
  - `test_ssh_ghe_origin_records_host_only`: `git@github.contoso.com:fabrikam/app.git` gives `ghe_host` and no `ghe_git_auth`.
  - `test_resume_with_origin_on_another_host_is_refused`: start a run, then patch `_origin_url` to `https://github.other.com/fabrikam/app.git` (also a configured connection). `config_trust.pin_hosts(run, cfg)` raises `ConfigUntrusted` whose message equals `GHE_HOST_MOVED.format(run=run.id, host="github.contoso.com")`. `flow.main(["resume", run.id])` exits non-zero and prints that line.
  - `test_resume_on_the_same_host_is_allowed`: `pin_hosts` returns a config whose hosts are the GHE pair.
  - `test_config_trust_run_hosts_accepts_ghe`: `run_hosts` gives `Hosts("github_enterprise", "github_enterprise")`.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_run_record.py --import-mode=prepend -q`
Expected: FAIL (`run_started` has no `ghe_host`).

- [ ] **Step 3: Implement** as given under Interfaces. Import `integrations_run` inside `ghe_host_moved` (config imports it).

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_run_record.py agentflow/tests/test_github_https_run.py agentflow/tests/test_config_trust.py --import-mode=prepend -q`
Expected: PASS. If `test_config_trust.py` does not exist, run the files `grep -l config_trust agentflow/tests/*.py` lists.

- [ ] **Step 5: Lint and hand off.**

---

### Task 6: Writes owed to GitHub Enterprise (D26, D11)

**Depends on:** Task 3
**Parallel group:** B

**Files:**
- Modify: `agentflow/integrations_run.py` (`ghe_off`, `_settle`), `agentflow/claim_sync.py` (`release` near line 467, `release_merged` near line 593)
- Test: `agentflow/tests/test_ghe_owed.py` (create)

**Interfaces:**
- Consumes: `config_trust.run_hosts`, `ghe_connection_for`, `owe`, `integrations.pending`.
- Produces: `integrations_run.ghe_off(cfg: Config, repo: Path, run: Run | None = None) -> bool`. It is true when the forge (the run's recorded pair, else `cfg.hosts`) is `github_enterprise` and either `cfg.switches.github_enterprise` is off or `ghe_connection_for(repo, cfg with that pair)` is None. A `LayerError` counts as off. `claim_sync.release` owes `("github_enterprise", "claim_release", item)` with `reason` when `ghe_off(cfg, run.repo, run)`. `release_merged` pushes nothing while `ghe_off(cfg, repo)`. `_settle` keeps a `github_enterprise` write owed (no attempt, no `host_write_failed`) while `ghe_off(live, run.repo, run)`.

- [ ] **Step 1: Write the failing tests.** Mirror `test_switches.py`'s GitHub owed-claim test (around line 400) and `test_integrations_run.py::test_cancel_with_github_off_owes_the_claim_release`, on a GHE pair.
  - `test_cancel_with_ghe_off_owes_the_claim_release`: one `host_write_pending` with `host == "github_enterprise"` and `what == "claim_release"`, and no git process reached `origin` (record `claims` git argv).
  - `test_cancel_with_no_connection_owes_the_claim_release` (D11): the switch is on and the connection names another owner.
  - `test_sweep_does_the_owed_write_once_ghe_is_on_with_a_connection`: turn it on and add the connection, then `settle_pending` returns 1 and `host_write_done` has `host == "github_enterprise"`.
  - `test_sweep_waits_while_no_connection_matches`: switch on, no match. `settle_pending` returns 0, there is no `host_write_failed`, and the write is still pending.
  - `test_github_com_owed_writes_unchanged`: the existing GitHub case still owes host `github`.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_owed.py --import-mode=prepend -q`
Expected: FAIL (no pending write is recorded).

- [ ] **Step 3: Implement** as given under Interfaces.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_owed.py agentflow/tests/test_switches.py agentflow/tests/test_integrations_run.py agentflow/tests/test_host_lane.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and hand off.**

---

### Task 7: Doctor `ghe git auth` row

**Depends on:** Task 4
**Parallel group:** B

**Files:**
- Create: `agentflow/doctor_ghe.py`
- Modify: `agentflow/doctor.py` (`_ghe_checks`: append the row last, after `ghe version`)
- Test: `agentflow/tests/test_doctor_ghe_git.py` (create)

**Interfaces:**
- Consumes: `doctor.Check`, `doctor.run_bounded`, `doctor._last_line`, `gitops._origin_env`, `git_network.network_args`, `git_auth.redact`, `git_auth.explain`, `git_auth.ghe_source`.
- Produces:
  - `doctor_ghe.GHE_GIT_FIX = "replace the token of github_enterprise.connections[{index}] with one that may read this repository, or check origin"`
  - `doctor_ghe.ghe_git_row(repo: Path, conn: GheConnection) -> Check`: name `"ghe git auth"`. It runs `git ls-remote origin HEAD` with `gitops._origin_env(repo, {**os.environ, "GIT_TERMINAL_PROMPT": "0"})`. ok gives `"git reads origin (token from <ghe_source>)"`, `"git reads origin (credential manager)"` or `"git reads origin (ssh)"`. A `GitError` from the env (its cause a `GhEnterpriseAuthError`) is a fail with that error's text and `.fix`. A failed `ls-remote` is a fail with `"git could not read origin: <first line of explain, else the last line>"` and `GHE_GIT_FIX.format(index=conn.index)`. Output is redacted first.

- [ ] **Step 1: Write the failing tests**, using the `ghe_served` fixture from `test_git_auth_ghe` and the `write_user`/`ghe_rows` helpers from `test_doctor_ghe`.
  - `test_ghe_git_auth_ok_is_the_last_ghe_row`: the row names are `[..., "ghe version", "ghe git auth"]` and the last is `ok` with `token from env`.
  - `test_ghe_git_auth_wrong_token_fails_with_one_fix`: the detail starts `git could not read origin: GitHub Enterprise (github.contoso.com/fabrikam) refused`, and `fix == GHE_GIT_FIX.format(index=0)`.
  - `test_ghe_git_auth_absent_when_an_earlier_row_ends_the_list`: with the token missing there is no `ghe git auth` row.
  - `test_ghe_git_auth_never_shows_the_token`: the sentinel is in no detail or fix.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_ghe_git.py --import-mode=prepend -q`
Expected: FAIL (`ModuleNotFoundError: agentflow.doctor_ghe`).

- [ ] **Step 3: Implement** `doctor_ghe.py`. In `doctor._ghe_checks`, import it lazily (it imports `doctor`) and append its row after the version row.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_ghe_git.py agentflow/tests/test_doctor_ghe.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS (`test_invariants` reaches the new module from `flow.py`).

- [ ] **Step 5: Lint and hand off.**

---

### Task 8: A feature run on GitHub Enterprise, end to end

**Depends on:** Task 3, Task 4, Task 5

**Files:**
- Test: `agentflow/tests/test_ghe_run.py` (create). Engine code changes only for a defect these tests find. Name each one in the hand-off.

**Interfaces:**
- Consumes: everything above. `to_ship` from `test_azure_repos_run`, `PIPE`/`PASS`/`FAIL` shapes from `test_ci`, `views._pr_link(state, repo, cfg)`.

- [ ] **Step 1: Write the tests.** Setup: `flow_repo`, the `gh` fixture, `_origin_url` patched to `https://<host>/fabrikam/app.git`, a GHE user file (`env:MY_GHE`, `MY_GHE=SENTINEL`), `FAKE_GH_URL=https://<host>/fabrikam/app/pull/1`, `FAKE_GH_ENV_LOG`, and the checks file `[FAIL, PASS]`, where each check `link` is `https://<host>/fabrikam/app/actions/runs/11/job/22`. Configure `ci: {auto_merge: [feature]}` and autopilot. Record each `git_auth.env_for` result's `GIT_CONFIG_KEY_*` values. Parametrize `("github.contoso.com", "GH_ENTERPRISE_TOKEN")` and `("contoso.ghe.com", "GH_TOKEN")`.
  - `test_feature_run_on_ghe_ships`: status `done`. Events hold `pr_opened` (or the repository's PR-open event) with the GHE URL, a CI fix round, the PR marked ready, and a merge. `run_started.forge == "github_enterprise"` and `ghe_host == host`. Every env-log entry has `GH_HOST == host` and `tokens == [var]`. A push carried `http.https://<host>/.extraheader`. `views._pr_link(run.state, flow_repo.root, cfg) == the PR URL`.
  - `test_feature_run_on_ghe_with_github_off`: the user file has `github.enabled: false`. Status `done`, and no env-log entry has an empty `GH_HOST`.
  - `test_feature_run_on_ghe_leaks_no_token`: with a gate that runs `env`, the sentinel is in no file under `XDG_STATE_HOME`, not in the fake agent's argv or env, not in any recorded subprocess argv, not in `.git/config`, and not in the gate log. No `GIT_CONFIG_*` or `MY_GHE` reaches an agent or gate env.
  - `test_same_events_as_github_com`: the same scenario on `https://github.com/fabrikam/app.git` (GHE off) gives the same list of event types. Its env log has `GH_HOST == ""` for every call, and its github.com `gh` argv list equals the GHE run's with the host-specific URLs replaced.
  - `test_ghe_off_parks_and_runs_no_gh`: GHE off with the same origin. `start` raises `StartRefused(PARKED_LINE["github_enterprise"])`, and the env log is empty.

- [ ] **Step 2: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_run.py --import-mode=prepend -q`
Expected: PASS once Tasks 1–5 are in. A failure here is a defect in an earlier task's code: fix it there, with a regression test in that task's test file.

- [ ] **Step 3: Lint and hand off.**

---

### Task 9: Version, changelog, final gates

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8

**Files:**
- Modify: `pyproject.toml` (`version = "3.80"`), `agentflow/pack.py` (`ENGINE_VERSION = "3.80"`), `CHANGELOG.md`

- [ ] **Step 1:** Under `## [Unreleased]`, add an `Added` line: "GitHub Enterprise forge: runs on a GHE `origin` open, fix, mark ready and merge pull requests through `gh` with a per-call host environment; the runner's git over HTTPS sends the connection's token as a header scoped to its host; doctor's `ghe git auth` row; `run_started` records `ghe_host` and `ghe_git_auth`." Add a `Removed` line: "The GitHub Enterprise \"not available in this version\" refusal." Then rename `[Unreleased]` to `## [3.80] - <today>` and add a fresh empty `## [Unreleased]`. If `main` already has 3.80, bump past it.
- [ ] **Step 2:** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 3:** Run `uvx ruff@0.17.4 check .` and expect `All checks passed!`. Run `bin/agentflow validate` and expect `0 warnings`. Run `git diff --stat main -- agentflow/tests/fixtures/explain` and expect no output.
