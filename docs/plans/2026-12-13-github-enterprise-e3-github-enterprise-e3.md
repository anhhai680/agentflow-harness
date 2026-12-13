# GitHub Enterprise E3 (the tracker: issue intake, status, cards and findings on a GHE host) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Inside an agentflow run the runner commits after each task's gates. An agent never commits.

**Goal:** On a repository whose `origin` matches a GitHub Enterprise connection, an issue card from the Backlog starts a run, the issue gets its label, its PR link and its release, and residual review findings are filed as issues on that host. Everything goes through `tracker.for_repo`, and nothing falls back to github.com.

**Architecture:** E2 already gave `tracker_github.GitHubTracker` a `GhHost` and made `tracker.for_repo` return `tracker_for_enterprise(conn)` for a GHE pair. So intake (`intake.gather`), Backlog sync (`backlog.sync_issues`), the start checks (`issue_status_facts`), `module_queue` and `issue_status.mark/link` already reach the GHE host. E3 closes the four places that still assume github.com:
1. A filed finding's URL is accepted only on `https://github.com/` (`finding_issues.ISSUE_URL`). This breaks `GitHubTracker.file_finding` and the PR body's finding link on GHE.
2. `issue_status.release` doesn't owe a GHE label removal while GHE is off or has no connection (D26, D11). It records a failure instead.
3. The owed-write sweep (`integrations_run._do`) always removes an owed label through the github.com tracker.
4. `issue_status._host(run, None)` (when a run's config can't load) hands out the github.com tracker even for a GHE run. Its `gh` would then infer the GHE host from `origin` and use ambient credentials (D2, D24).

The plan finishes with one end-to-end test file for the rollout row's "done when".

**Tech Stack:** Python 3.12, stdlib + `pyyaml`. pytest with `agentflow/tests/bin/gh`, the fake `gh`. It already supports `FAKE_GH_ISSUE_BASE` (the `issue create` URL), `FAKE_GH_ISSUE_LIST`, `FAKE_GH_ISSUE`, `FAKE_GH_CLOSING` and `FAKE_GH_ENV_LOG` (each call's `GH_HOST` and token-variable names, never their values), so it needs no change.

**Spec:** `docs/specs/agentflow-github-enterprise-proposal.md` (approved). Read section 1 ("Turning it off in flight (D26)" and "Removing or changing a connection (D11)"), section 3 (`issues.*` keep their meaning; no `ghe_issues.*`), Security, Testing strategy, Rollout row **E3**, and decisions D2, D11, D14, D24 and D26. E1 and E2 are merged. These already exist: `GheConnection`, `integrations.GHE`, `PARKED_LINE["github_enterprise"]`, `NO_GHE_CONNECTION_LINE`, `integrations_run.ghe_off(cfg, repo, run=None)`, `integrations_run.owe`, `config_trust.run_hosts`, `run.state["ghe_host"]` (C10), `forge_github.GhHost`/`GITHUB_COM`/`enterprise_host`, `tracker_github.tracker_for_enterprise`.

## Global Constraints

- Engine imports stay stdlib + `yaml`. Add no dependency and no HTTP client (D5: `gh` is the client). Engine files hold no project names (`test_portability.py`).
- Every source file stays under 1,000 lines. `feature_lane.py` (1,969) and `backlog.py` (2,289) are already over. This plan changes at most 3 lines of `feature_lane.py` and none of `backlog.py`.
- With the default switches (`github: true`, `azure_devops: false`, `github_enterprise: false`) nothing changes. `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. Every github.com `gh` call keeps its argv and runs with `env=None`. A github.com owed label removal stays `host: github` and goes through `GITHUB_ONLY`.
- `ghe_auth` is imported only after a GHE switch check, and never at module level in `issue_status`, `integrations_run`, `finding_issues` or `tracker_github`.
- The token never appears in argv, `os.environ`, an event (`issue_status_failed.error`, `finding_issue_failed.error`, `host_write_failed`), a run file (`issue-comment.md`, `issue-link.md`, `finding-issues/*`, `pr.md`, `issue.md`) or a log. Messages name the connection and source, never the value.
- No GHE issue call runs without `GH_HOST=<hostname>`, and no github.com issue call carries one. A GHE run never uses the github.com tracker: not for a config that can't load, not for an owed write.
- An issue URL is accepted, or written as a link, only if it is on the run's own host: `https://<ghe_host>/` for a GHE run, `https://github.com/` otherwise. Match with `fullmatch` and `re.escape(hostname)`, never by suffix.
- No new config key, route, dashboard tab or command, so the four per-key obligations and `docs/feature-map.md` stay as they are. E5 owns playbook §20, the feature-map entry and `ARCHITECTURES.md`.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!`. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- A test module that reuses another's fixtures binds them by assignment (`gh = test_ci.gh`), as `test_ghe_owed.py` does.

## Review Focus

1. **`gh issue create` prints an issue URL on another host** (github.com, a look-alike such as `github.contoso.com.evil.test`, `http://`). Expected: on a GHE tracker that is a `ValueError`, so it becomes `finding_issue_failed` and then `finding_untracked`. The PR body never links it. Pinned in Task 1.
2. **A GHE run's config can't load at cancel or archive** (`cfg is None` in `issue_status`). Expected: no `gh` call at all. The label removal is owed to `github_enterprise`, and the link is a recorded failure with `GHE_NO_CONFIG_LINE`. Pinned in Task 2.
3. **GHE is turned off, or its connection removed, before a run releases its issue.** Expected: `host_write_pending {host: github_enterprise, what: issue_label_remove}`, no `gh` call, and no `issue_status_failed`. The sweep does the removal through the GHE tracker (`GH_HOST` set) once a connection matches, and waits while none does. Pinned in Task 2.
4. **github.com is unchanged.** Expected: `issue_number(url)` with no hostname, `ISSUE_URL`, the github.com owed label (host `github`, through `GITHUB_ONLY`) and `_issue_link` for a run with no `ghe_host` all behave as today. Pinned in Tasks 1 and 2.
5. **A `*.ghe.com` host, and GHE off on the Backlog.** Expected: the issue flow on `contoso.ghe.com` passes the token as `GH_TOKEN` only. With GHE off, a Backlog sync of a GHE repository runs no `gh` and reads no token source. Pinned in Task 3.

---

## File Structure

| File | Change | Responsibility · interface · imported by |
|---|---|---|
| `agentflow/finding_issues.py` | modify | `issue_url(hostname: str \| None = None) -> re.Pattern[str]`, `issue_number(url: str, hostname: str \| None = None) -> int`. Still pure. Imported by `tracker_github`, `feature_lane`, `finding_issue_lane`, `autonomy`, `pipeline`. ~+12 lines. |
| `agentflow/tracker_github.py` | modify | `GitHubTracker.file_finding` checks the URL against its own host. 1 line. |
| `agentflow/feature_lane.py` | modify | `_issue_link` matches against the run's host (`state["ghe_host"]`). ≤3 lines. |
| `agentflow/issue_status.py` | modify | `GHE_NO_CONFIG_LINE`. `_host` refuses a GHE run with no config. `release` owes a GHE label removal (`_ghe_owed`). ~+20 lines (to ~225). |
| `agentflow/integrations_run.py` | modify | `_do("issue_label_remove")` goes through the run's recorded pair for host `github_enterprise`. ~+3 lines. |
| `agentflow/tests/test_ghe_findings.py` | **create** | Task 1. |
| `agentflow/tests/test_ghe_issue_status.py` | **create** | Task 2. |
| `agentflow/tests/test_ghe_issues.py` | **create** | Task 3, end to end. |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | modify | Task 4: changelog and version 3.82. |

---

### Task 1: Findings filed as issues on a GHE host

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/finding_issues.py` (beside `ISSUE_URL` at line 21, and `issue_number` at line 149), `agentflow/tracker_github.py` (`file_finding`, line 177), `agentflow/feature_lane.py` (`_issue_link`, line 1726)
- Test: `agentflow/tests/test_ghe_findings.py` (create)

**Interfaces:**
- Consumes: `tracker_github.tracker_for_enterprise(conn)`, `GitHubTracker.host.hostname` (`str | None`; None for github.com), `run.state["ghe_host"]` (present only for a GHE pair, C10), and from `test_tracker_github_ghe` the `CONN`, `HOSTNAME`, `ghe_world` and `env_log` fixtures.
- Produces:
  - `finding_issues.issue_url(hostname: str | None = None) -> re.Pattern[str]`. None returns the existing `ISSUE_URL` object unchanged. A hostname returns `re.compile(r"https://" + re.escape(hostname) + r"/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/issues/([1-9][0-9]*)")`. It is used with `fullmatch` only; caching it is optional.
  - `finding_issues.issue_number(url: str, hostname: str | None = None) -> int`. Same contract and `ValueError` text as today, checked against `issue_url(hostname)`.
  - `GitHubTracker.file_finding` returns `Filed(finding_issues.issue_number(url, self.host.hostname), url)`.
  - `feature_lane._issue_link` matches with `finding_issues.issue_url(host)`, where `host` is `state.get("ghe_host")` if that is a non-empty `str`, else None. The `WORK_ITEM_URL` branch is unchanged (a GHE forge with an Azure Boards tracker files work items).

- [x] **Step 1: Write the failing tests** in `test_ghe_findings.py`:
  - `test_issue_url_for_github_com_is_unchanged`: `issue_url() is finding_issues.ISSUE_URL`, and `issue_number("https://github.com/acme/repo/issues/3") == 3`.
  - `test_issue_number_on_a_ghe_host`: `issue_number("https://github.contoso.com/fabrikam/app/issues/12\n", "github.contoso.com") == 12`, and `issue_number("https://contoso.ghe.com/fabrikam/app/issues/5", "contoso.ghe.com") == 5`.
  - `test_a_ghe_issue_url_on_another_host_is_refused`: parametrize the url over `https://github.com/fabrikam/app/issues/12`, `https://github.contoso.com.evil.test/fabrikam/app/issues/12`, `https://githubXcontoso.com/fabrikam/app/issues/12`, `https://evil.test/github.contoso.com/app/issues/12`, `http://github.contoso.com/fabrikam/app/issues/12`, `https://github.contoso.com/fabrikam/app/issues/0` and `https://github.contoso.com/fabrikam/app/pull/12`. `pytest.raises(ValueError, match="not an issue URL")` with hostname `"github.contoso.com"`.
  - `test_ghe_tracker_files_a_finding_on_its_host`: with `FAKE_GH_ISSUE_BASE=https://github.contoso.com/fabrikam/app/issues/`, call `tracker_for_enterprise(CONN).file_finding(tmp_path, Filing("t", body, ("x",)))`. It equals `Filed(1, "https://github.contoso.com/fabrikam/app/issues/1")`, and every env-log row has `GH_HOST == HOSTNAME`.
  - `test_ghe_tracker_refuses_a_github_com_issue_url`: the default `FAKE_GH_ISSUE_BASE` (github.com) makes `file_finding` raise `ValueError`.
  - `test_pr_body_links_a_ghe_finding_only_on_its_host`: build `state = {"ghe_host": "github.contoso.com", "finding_issues": {finding_issues.digest("r1", {**F, "key": "review/review"}): {"url": U}}}`. With `U = "https://github.contoso.com/fabrikam/app/issues/12"`, `feature_lane._issue_link(state, "r1", "review/review", F) == " ([#12](https://github.contoso.com/fabrikam/app/issues/12))"`. With `U` on github.com it is `""`. Without `ghe_host`, a github.com `U` still gives today's link.

- [x] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_findings.py --import-mode=prepend -q`
Expected: FAIL (`AttributeError: module 'agentflow.finding_issues' has no attribute 'issue_url'`).

- [x] **Step 3: Implement** the interfaces above. Update `ISSUE_URL`'s comment to say it is github.com's pattern and that `issue_url(hostname)` gives a GHE host's.

- [x] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_findings.py agentflow/tests/test_finding_issues.py agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_tracker_github_ghe.py --import-mode=prepend -q`
Expected: PASS.

- [x] **Step 5: Lint and hand off.** `uvx ruff@0.17.4 check .` prints `All checks passed!`.

---

### Task 2: Issue status on GHE: owed label removal, the sweep, and no config

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/issue_status.py` (`_host` line 32, `release` line 144), `agentflow/integrations_run.py` (`_do`, line 270)
- Test: `agentflow/tests/test_ghe_issue_status.py` (create)

**Interfaces:**
- Consumes: `integrations_run.ghe_off(cfg, repo, run)`, which reads the run's recorded pair, is true when the switch is off or no connection matches, and is also true for `cfg=None`. It also consumes `integrations_run.owe(run, host, what, target, **extra)`, `config_trust.run_hosts(run) -> Hosts`, `integrations.GHE` and `integrations.GITHUB_ONLY`, plus from `test_ghe_owed` the `cflow`, `gh`, `on_ghe`, `ghe_cfg`, `pending`, `GHE_PAIR` and `OTHER_OWNER` helpers and `test_git_auth_ghe.write_ghe_user`/`GHE_ORIGIN`.
- Produces:
  - `issue_status.GHE_NO_CONFIG_LINE = "This run's config could not be loaded, so its GitHub Enterprise connection is unknown; nothing was sent."`
  - `issue_status._ghe_owed(run: Run, cfg: Config | None) -> bool`: `config_trust.run_hosts(run).tracker == integrations.GHE and integrations_run.ghe_off(cfg, run.repo, run)`. Import `config_trust` inside the function, because `config` imports `integrations_run`.
  - `_host(run, cfg)`: when `cfg is None` and `integrations.GHE` is the recorded forge or tracker, it raises `HostError(GHE_NO_CONFIG_LINE)` before any other check. Otherwise it behaves as today.
  - `release(run, cfg)`: after `number, label` are known and before `_host`, if `_ghe_owed(run, cfg)` it calls `integrations_run.owe(run, integrations.GHE, "issue_label_remove", number, label=label)` and returns. Its `except integrations.HostOff` owes for `exc.host in ("github", integrations.GHE)` (using `exc.host`) and records a failure otherwise.
  - `integrations_run._do`, `issue_label_remove`: the copy's `hosts` is `config_trust.run_hosts(run)` when `event["host"] == integrations.GHE`, and `GITHUB_ONLY` otherwise.

- [ ] **Step 1: Write the failing tests** in `test_ghe_issue_status.py`. Setup: `on_ghe(monkeypatch)` and `FAKE_GH_ENV_LOG`. A run comes from `start(cflow.cfg, root, "feature", {"module": "b", "issue": "7"}, RunOptions())`; its mark goes through the github.com cfg, so empty the gh log after `start`.
  - `test_cancel_with_ghe_off_owes_the_label_removal`: `run_control.cancel(run, "me", cfg=ghe_cfg(cfg, enabled=False), grace_s=0)`. Then `("github_enterprise", "issue_label_remove", "7")` is among the pending `(host, what, target)`, its `label == "agentflow:in-progress"`, there is no `issue_status_failed` and no `issue_released`, and the gh log has no call.
  - `test_cancel_with_no_connection_owes_the_label_removal` (D11): `write_ghe_user()`, with `_origin_url` patched to `OTHER_OWNER` and `enabled=True`. The result is the same as the previous test.
  - `test_sweep_removes_the_label_through_the_ghe_host`: after the off-cancel, `write_ghe_user()` and patch `_origin_url` to `GHE_ORIGIN`. Then `settle_pending(cfg, root) == 2` (claim and label). `["issue", "edit", "7", "--remove-label", "agentflow:in-progress"]` was called, and every env-log row has `GH_HOST == "github.contoso.com"`. `host_write_done` has `host == "github_enterprise"` for `issue_label_remove`, and `issue_released` is recorded once.
  - `test_sweep_waits_for_a_connection_before_removing_the_label`: with `OTHER_OWNER`, `settle_pending == 0`, there is no `host_write_failed`, and there is no gh call.
  - `test_no_config_on_a_ghe_run_runs_no_gh`: `issue_status.link(run, None)` after `run.emit("pr_opened", url="https://github.contoso.com/fabrikam/app/pull/1", key="ship/finish")` records `issue_status_failed` with `error == GHE_NO_CONFIG_LINE`. After `run.emit("run_cancelled")`, `issue_status.release(run, None)` owes `issue_label_remove` to `github_enterprise`. The gh log is empty.
  - `test_github_com_label_owed_is_unchanged`: without `on_ghe`, `test_issue_status.test_release_label_owed`'s scenario still owes host `github`. Its sweep removes the label with an env-log row whose `GH_HOST == ""`.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_issue_status.py --import-mode=prepend -q`
Expected: FAIL (no `issue_label_remove` is pending for `github_enterprise`; `GHE_NO_CONFIG_LINE` is undefined).

- [ ] **Step 3: Implement** the interfaces above. Update `release`'s and `_host`'s docstrings to say a GHE label removal is owed like GitHub's, and that a GHE run with no config sends nothing.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_issue_status.py agentflow/tests/test_issue_status.py agentflow/tests/test_ghe_owed.py agentflow/tests/test_integrations_run.py agentflow/tests/test_switches.py --import-mode=prepend -q`
Expected: PASS.

- [ ] **Step 5: Lint and hand off.** `uvx ruff@0.17.4 check .` prints `All checks passed!`.

---

### Task 3: An issue card on GitHub Enterprise, end to end

**Depends on:** Task 1, Task 2

**Files:**
- Test: `agentflow/tests/test_ghe_issues.py` (create). Change engine code only for a defect these tests find, with a regression test in Task 1's or Task 2's test file, and name each defect in the hand-off.

**Interfaces:**
- Consumes:
  - `backlog.refresh`, `backlog.snapshot`, `backlog.begin_start(cfg, repo, "issue:<n>")` and `backlog.run_start(cfg, repo, job, spawn=...)`, with the spawn signature `(repo, lane, params, **kw) -> run_id`.
  - `pipeline.start` and `pipeline.advance`, and `test_issue_status`'s `SMALL`, `CLOSING_QUERY` and `begin_ship` shape (a run that starts at `ship`).
  - From `test_backlog`: `Merges`, `write`, `MAP`, `SYNC`, `ISSUE_FORM`, `_issue` and `_list_issues`. From `test_ghe_run`: `world`, `HOSTS`, `SENTINEL` and `_clean_env`. Also `test_git_auth_ghe.write_ghe_user(hostname=...)` and `test_finding_issue_lane`'s `queue`/`finish` shapes.

- [ ] **Step 1: Write the tests.** Setup:
  - Write a GHE user file for `host` (`env:MY_GHE`, `MY_GHE=SENTINEL`) and call `world(...)`, which gives the fake `gh`, `_origin_url` → `https://<host>/fabrikam/app.git` and the env log. Configure `{**SMALL, **SYNC, **ISSUE_FORM}`.
  - Set `FAKE_GH_ISSUE_LIST` to `_issue(12, labels=("agentflow",), url=f"https://{host}/fabrikam/app/issues/12")`.
  - Set `FAKE_GH_ISSUE` to `{"title": "Login breaks", "body": "b", "url": f"https://{host}/fabrikam/app/issues/12"}`, and set `FAKE_GH_CLOSING=12`.
  - The spawn calls `start(cfg, repo, lane, params, RunOptions(from_phase="ship"))` and returns the run's id.
  - Parametrize `(host, var)` over `HOSTS`, which are `github.contoso.com`/`GH_ENTERPRISE_TOKEN` and `contoso.ghe.com`/`GH_TOKEN`.
  - `test_ghe_issue_sync_shows_the_hosts_issue_card`: after `backlog.refresh`, the `issue:12` card's `url` is `https://<host>/fabrikam/app/issues/12`. Every env-log row has `GH_HOST == host` and `tokens == [var]`.
  - `test_ghe_issue_card_starts_a_run_that_is_labelled_linked_and_released`:
    - `begin_start` + `run_start` gives a run, and `pipeline.advance(run, cfg, RunOptions()) == "done"`.
    - `run.dir / "issue.md"` holds `URL: https://<host>/fabrikam/app/issues/12`.
    - `issue_marked` has `issue == "12"`, `issue_linked` has `how == "keyword"` and the GHE PR URL, and `issue_released` has `issue == "12"`.
    - The gh log has `["issue", "edit", "12", "--add-label", "agentflow:in-progress"]` and `[..., "--remove-label", "agentflow:in-progress"]`.
    - `pr.md`'s second paragraph is `Closes #12`. `run_started.tracker == "github_enterprise"`.
    - Every env-log row has `GH_HOST == host` and `tokens == [var]`.
  - `test_ghe_finding_is_filed_on_the_host_and_linked_in_the_pr_body`:
    - Use `FAKE_GH_ISSUE_BASE=https://<host>/fabrikam/app/issues/` and a run queued with one medium finding (`test_finding_issue_lane.queue`), driven to done as `test_finding_issue_lane.finish` does.
    - `finding_issue_opened.url` is on `host`, `pr.md` holds ` ([#1](https://<host>/fabrikam/app/issues/1))`, and no `finding_untracked` is waiting.
  - `test_ghe_off_issue_sync_runs_no_gh`: with the user file's `github_enterprise.enabled: false` and the same origin, `backlog.refresh(...)["issues_note"]` contains `PARKED_LINE["github_enterprise"]`. The env log and gh log are empty, and `ghe_auth.token` was never called (patch it to raise).
  - `test_ghe_issue_run_leaks_no_token`: after the card run, `SENTINEL` is in no file under `XDG_STATE_HOME`, not in `issue.md`, `issue-comment.md` or `pr.md`, and not in any recorded gh argv.

- [ ] **Step 2: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_issues.py --import-mode=prepend -q`
Expected: PASS once Tasks 1 and 2 are in. A failure is a defect in engine code: fix it there, as **Files** says.

- [ ] **Step 3: Lint and hand off.** `uvx ruff@0.17.4 check .` prints `All checks passed!`.

---

### Task 4: Version, changelog, final gates

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `pyproject.toml` (`version = "3.82"`), `agentflow/pack.py` (`ENGINE_VERSION = "3.82"`), `CHANGELOG.md`

- [ ] **Step 1:** Under `## [Unreleased]`, add these lines:
  - `Added`: "GitHub Enterprise tracker: issue cards, `--issue N` intake, issue label/link/release and residual findings filed as issues work on a GHE repository through its connection."
  - `Fixed`: "A GitHub Enterprise run's issue label removal is owed while GHE is off or has no connection, and the sweep makes it on the GHE host; a GHE run whose config can't load sends no `gh` call."

  Then rename `[Unreleased]` to `## [3.82] - <today>` and add a fresh, empty `## [Unreleased]`. If `main` already has 3.82, bump past it.
- [ ] **Step 2:** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 3:** Run `uvx ruff@0.17.4 check .` and expect `All checks passed!`. Run `bin/agentflow validate` and expect `0 warnings`. Run `git diff --stat main -- agentflow/tests/fixtures/explain` and expect no output.
