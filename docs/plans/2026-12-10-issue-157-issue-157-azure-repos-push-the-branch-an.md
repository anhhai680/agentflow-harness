# Azure Repos (Azure DevOps A3): push the branch and open, update and ready the draft PR Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A feature or bug run on an Azure Repos repository with Azure DevOps on pushes its branch, opens a draft PR, keeps the description (cut to 4000 UTF-16 units) and one runner-owned full-body thread up to date, and marks the PR ready without watching CI; runner git calls to an HTTPS Azure origin carry the PAT only through scoped `GIT_CONFIG_*` variables when `git_auth: pat`.

**Architecture:** One pure rule module (`pr_fit.py`, the 4000-unit cut) and two actors: `forge_azure.py` (`AzureForge`, every request through A2's `ado_http`) and `git_auth.py` (`env_for(repo)`, merged last into the env of each runner-owned `push`/`fetch`/`pull`/`ls-remote` to `origin` in `gitops.py` and `claims.py`). `forge.for_repo` returns a new `AzureForge` for an `azure_repos` forge with Azure DevOps on; `feature_lane` records the thread id on `pr_opened`/`pr_updated` and passes `work_item`; `ci_lane.run_ci` skips the CI watch on Azure Repos and records `ci_not_watched`; `validate` refuses the keys A4/A5 and GitHub own.

**Tech Stack:** Python 3.12 stdlib (`re`, `json`, `base64`, `urllib.parse`, `http.server` and `git http-backend` in the tests), PyYAML, pytest with `fake_agent.py`, `tests/bin/gh` and A2's `tests/fake_ado.py`.

**Spec:** `docs/agentflow-issue-157-proposal.md` (approved). Sections 1–9, Contracts C1–C8 and Decisions D1–D16 are the source of every name, value and message below; read the section a task names before starting it (use `grep -n '^#'` and read only that section). Background only: `docs/specs/agentflow-azure-devops-proposal.md` §3, §5, §6; A2's `docs/agentflow-issue-156-proposal.md`.

## Global Constraints

- GitHub repositories are unchanged: no `gh` argv, event field, message or PR text changes; `pr_opened`/`pr_updated` on GitHub carry exactly today's fields (no `thread` key). Existing-test edits allowed only: `test_integrations.py`'s `NOT_YET_FORGE` lines and `not_yet` cases, `test_forge.py:441`, `test_pipeline.py:826-834`, `test_switches.py:274-275`, `test_dashboard.py:4852-4860` (the A2 tests that expect an Azure Repos run to be refused).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`git diff --exit-code main -- agentflow/tests/fixtures/explain/`).
- Engine dependencies stay stdlib + `pyyaml>=6`.
- `forge.py` stays pure (its AST test); `forge_azure` is imported only inside `forge.for_repo`; `git_auth` imports `ado_auth`/`ado_http` only inside `env_for`, after the switch check; `forge_azure` imports neither `subprocess` nor `forge_github`.
- The PAT is never in argv, `.git/config`, `os.environ`, an event, a log, a PR body, a prompt, a `HostError`/`GitError` text, or the env of an agent or gate (spec "Boundaries: Never"). No URL is ever taken from an Azure reply (D12). No `bypassPolicy`, no auto-complete.
- Messages are C6's texts, character for character.
- No new config key (spec §9). No edit to `.agentflow/**`.
- Every Azure test uses `fake_ado.FakeAdo` through `fake_ado.env(fake)` and `fake_ado.SENTINEL`; no test calls Azure or GitHub.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` at the end of every task; no `noqa`.
- Version `3.63` → `3.64` (or past whatever `main` holds) in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`; the pack's `engine:` range stays.
- Security overlay (D15): a human adds `agentflow/forge*.py`, `agentflow/tracker*.py`, `agentflow/ado_*.py` and `agentflow/git_auth.py` to `overlays.security.when_paths` in `.agentflow/config.yaml`; the run never edits it. This run's overlay already applies (it changes `agentflow/pack.py`). Plan and review Tasks 3–7 and 11 with `security-and-hardening`; the review uses the `security-auditor` agent.

Test command prefix used below: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q` (written `PYTEST <files>`).

## Review Focus

1. **A PR URL from an event that points at another organization, project or repository, or a hostile spelling of this one** (`…/_git/Repo/pullrequest/7` with different case, `%2F` in a segment, `..`, a trailing `/x`, the `DefaultCollection/` form). Expected: case-insensitive equal segments are accepted; everything else is `HostError(OTHER_REPO_URL)` with zero requests and no token read. Pinned by Task 3's `test_url_checks_before_any_token_or_request`.
2. **A retry after the PR was created but its thread post failed** (first `POST …/threads` answers 500). Expected: `finish` stops `blocked`; the retry's `POST …/pullrequests` gets 409, the PR is adopted under D9, exactly one thread exists afterwards and one PR. Pinned by Task 4's `test_conflict_adopts_own_draft_and_creates_the_missing_thread` and Task 11's `test_thread_failure_stops_finish_and_the_retry_completes_once`.
3. **A marker thread planted by someone else** (same `agentflow.prBody` property, another `author.id`). Expected: ignored; the runner creates or updates its own. Pinned by Task 4's `test_marker_thread_by_another_author_is_ignored`.
4. **A developer who already exports `GIT_CONFIG_COUNT=2` (or a junk value)**. Expected: the header lands at index 2 and the count becomes 3, the developer's two entries pass through; `abc`, `-1`, `1000` raise `GitError(GIT_CONFIG_COUNT_LINE)` before any token read. Pinned by Task 6's `test_env_for_appends_after_existing_git_config` and `test_env_for_refuses_a_bad_count`.
5. **A body with astral characters and a fence around the cut point** (emoji counted as 2 units; `## ` inside a ``` block). Expected: never more than 4000 units, never half a surrogate pair, the `## ` in the fence starts a section. Pinned by Task 1's `test_astral_characters_count_two_and_never_split` and `test_heading_inside_a_fence_starts_a_section`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/pr_fit.py` (new, pure: no file, clock, process, network) | The 4000-unit description cut (spec §3) | C3 exactly: `DESCRIPTION_MAX`, `POINTER`, `units`, `fit` | `forge_azure` |
| `agentflow/forge_azure.py` (new, actor; Azure-on only) | `AzureForge`: origin, connection and repository GUID resolution, URL checks and building, the PR calls, the runner thread, the unbuilt methods | C2 + C6 constants; `forge_for(repo, cfg) -> AzureForge` | `forge.for_repo` (inside the function only) |
| `agentflow/git_auth.py` (new, actor) | The scoped PAT header for runner-owned git calls to `origin` (spec §8) | C4: `GIT_CONFIG_COUNT_LINE`, `env_for(repo)`; plus `redact(text, env)` (below) | `gitops`, `claims` (inside functions) |
| `agentflow/tests/azure_fixture.py` (new, test helper) | One Azure Repos setup for flow tests: user file, patched origin, pack keys, token env | Task 2 | Tasks 8, 9, 11 tests |

Edited: `forge.py` (C1, `for_repo`), `forge_github.py` (`work_item`, `body_thread`), `ado_auth.py` (C5 `git_env` index), `ado_http.py` (C5 `redact`), `integrations.py` (`not_yet`, `NOT_YET_FORGE` removed, the six validate texts), `gitops.py`, `claims.py`, `feature_lane.py`, `ci_lane.py`, `config.py`, `state.py`, `tests/fake_ado.py`, docs.

## Interfaces (shared by all tasks)

C1–C8 are exact and not repeated. Plan-level additions, none a route, model or cross-slice contract:

- `git_auth.redact(text: str, env: Mapping[str, str]) -> str`: when `env` holds the header `env_for` added (a `GIT_CONFIG_VALUE_<n>` starting `Authorization: Basic `), decodes the token from it and returns `ado_http.redact(text, token)`; else `text` unchanged. Never raises. It is how spec §8's "Redaction" reaches `gitops`/`claims`, which never hold the token.
- `git_auth` test seam (spec §8 "Testing strategy" leaves it to the plan): when `ado_http._seam_port()` is not None (only with `AGENTFLOW_TESTING=1` and a valid `AGENTFLOW_ADO_BASE`), the key becomes `http.<ado_http.base_url(conn) without its trailing "/">/.extraheader` (`http://127.0.0.1:<port>/<org>/.extraheader`) instead of `git_env`'s production scope. Outside the seam nothing changes.
- `integrations.py` constants for the six `validate` texts of C6: `AZURE_NO_CI_EVIDENCE`, `AZURE_NO_AUTO_MERGE`, `AZURE_NO_KEEP_MERGEABLE`, `AZURE_NO_VULN_LANE`, `AZURE_NO_VULN_SYNC`, `AZURE_NO_DEPENDENCY_REVIEW`.
- `feature_lane.work_item_for(params: dict, cfg: Config | None) -> str | None`: `str(params["issue"])` when `cfg.hosts.tracker == "azure_boards"` and it fully matches `[1-9][0-9]{0,9}`, else None.
- `fake_ado.FakeAdo.repos(...) -> fake_ado.ReposState`, `FakeAdo.once(...)`, `FakeAdo.serve_git(...)` (Task 2, Task 6).

---

### Task 1: The 4000-unit cut (`pr_fit.py`)

**Depends on:** none

**Files:**
- Create: `agentflow/pr_fit.py`
- Test: `agentflow/tests/test_pr_fit.py`

**Interfaces:**
- Consumes: nothing.
- Produces: C3 exactly. `units(text) = len(text.encode("utf-16-le")) // 2`.

- [ ] **Step 1: Write the failing tests** in `test_pr_fit.py` (a small helper `body(preamble, *sections)` joins `"## S<i>\n" + text` blocks):
  - `test_pointer_and_limit_are_the_spec_values` — `DESCRIPTION_MAX == 4000`; `POINTER == "Full description in the first comment."`.
  - `test_units_counts_utf16` — `units("abc") == 3`, `units("é") == 1`, `units("😀") == 2`, `units("") == 0`.
  - `test_a_body_that_fits_is_unchanged` — `fit(b, 4000) == (b, False)` for a 4000-unit body and for `""`.
  - `test_cut_at_each_section_boundary` — preamble `"P\n"` and sections of 30 units each; for `limit` stepping 1 by 1 from `units(POINTER)+2` to the full length minus 1: `cut is True`, the text ends with `"\n\n" + POINTER`, `units(text) <= limit`, and the text minus the pointer suffix equals the preamble plus a whole-section prefix (never a partial section).
  - `test_pointer_is_reserved` — a body whose preamble plus first section is exactly `limit` units: the first section is dropped (no room for the pointer).
  - `test_stops_at_first_section_that_does_not_fit` — sections of 10, 500, 10 units with room for 10 + 10 but not 500: only the first is kept.
  - `test_preamble_alone_cut_at_last_whole_line` — a 3-line preamble that does not fit: the result holds the whole lines that fit, then the pointer.
  - `test_single_line_longer_than_room` — one 5000-character line: cut to the room, `units(text) <= limit`.
  - `test_astral_characters_count_two_and_never_split` — a line of 3000 `"😀"`: `units(text) <= 4000` and `text.encode("utf-16-le")` decodes back without error (no lone surrogate), for `limit` 4000 and 3999.
  - `test_heading_inside_a_fence_starts_a_section` — "```\n## inside\n```" counts as a section boundary.
  - `test_small_limit_raises` — `fit("x" * 100, units(POINTER) + 1)` raises `ValueError`; `units(POINTER) + 2` does not.
  - `test_never_exceeds_the_limit_property` — `random.Random(157)`, 500 generated bodies (random preambles, 0–20 sections, ASCII, `é` and `😀`, lines of 0–300 chars), limits from `units(POINTER)+2` to 5000: `units(fit(b, n)[0]) <= n` and `cut == (text != b)`.
  - `test_module_is_pure` — `ast` over `pr_fit.py`: no import of `os`, `subprocess`, `socket`, `time`, `pathlib`, `urllib`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_pr_fit.py`
Expected: FAIL, `ModuleNotFoundError: agentflow.pr_fit`.

- [ ] **Step 3: Implement `pr_fit.py`** with spec §3's rule. Split by lines (`splitlines(keepends=True)`): the preamble is every line before the first line starting `## `; a section runs from one such line to the next. `room = limit - units("\n\n" + POINTER)`. Keep the preamble whole if it fits in `room` (else its whole lines that fit; if not even its first line fits, that line cut char by char while the units fit, which never splits a surrogate pair), then whole sections while the next fits, stopping at the first that does not. Return `kept.rstrip("\n") + "\n\n" + POINTER, True`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_pr_fit.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 2: The fake's Azure Repos state and the flow fixture

**Depends on:** none

**Files:**
- Modify: `agentflow/tests/fake_ado.py`
- Create: `agentflow/tests/azure_fixture.py`
- Test: `agentflow/tests/test_fake_ado.py` (new)

**Interfaces:**
- Consumes: `ado_http.request`/`pages` (only to drive the fake in its own tests).
- Produces:
  - `fake_ado.REPO_ID = "6f1c0d6e-0b7a-4d8e-9a3b-2c1f5e7d9a10"`, `fake_ado.USER_ID = "3b2a1c0d-4e5f-4a6b-8c7d-9e0f1a2b3c4d"`, `fake_ado.OTHER_USER = "9d8c7b6a-5f4e-4d3c-8b2a-1f0e9d8c7b6a"`.
  - `FakeAdo.repos(org="contoso", project="Fabrikam", name="repo", *, head: Callable[[str], str] = lambda branch: "a" * 40) -> ReposState`: installs a stateful handler consulted only when no scripted reply matches (scripted replies keep priority).
  - `FakeAdo.once(method: str, path: str, status: int, body: object = None) -> None`: a reply served exactly once, then the path falls through to the state handler.
  - `ReposState` fields: `prs: dict[int, dict]`, `threads: dict[int, list[dict]]` (per PR id). Routes, paths as sent under the seam (`/<org>/<project>/_apis/git/repositories/…`, connectionData at `/<org>/_apis/connectionData`):
    - `GET …/repositories/{name}` → `{"id": REPO_ID, "name": name}`.
    - `POST …/repositories/{REPO_ID}/pullrequests` → 400 when `units(description) > 4000` (counted as `pr_fit.units` does, inline in the fake); 409 when an active PR has the same `sourceRefName` and `targetRefName`; else 201 with the stored PR: `pullRequestId` (1, 2, …), `status: "active"`, `isDraft`, `title`, `description`, `sourceRefName`, `targetRefName`, `lastMergeSourceCommit: {"commitId": head(branch)}`, `mergeStatus: "succeeded"`, `createdBy: {"id": USER_ID}`, `workItemRefs` as sent.
    - `GET …/pullrequests` with `searchCriteria.sourceRefName`, `.targetRefName`, `.status` → `{"value": [matches], "count": n}`.
    - `GET`/`PATCH …/pullrequests/{id}` → the PR; `PATCH` applies `description` (400 over 4000 units), `isDraft`, `title`.
    - `GET …/pullrequests/{id}/threads` → `{"value": threads}`; `POST` → stores `{"id": 10, 11, …, "status", "properties" (as sent), "comments": [{"id": 1, "parentCommentId": 0, "commentType": 1, "content", "author": {"id": USER_ID}}]}` and returns it.
    - `PATCH …/threads/{tid}/comments/{cid}` → updates `content`.
    - `GET /<org>/_apis/connectionData` → `{"authenticatedUser": {"id": USER_ID}}`.
  - `azure_fixture.AZURE_ORIGIN = "https://dev.azure.com/contoso/Fabrikam/_git/repo"`, `azure_fixture.TOKEN_ENV = "AGENTFLOW_ADO_TEST_PAT"` (dropped from agents and gates by `run_env.TOKEN_PREFIX`), and `azure_fixture.setup(flow, monkeypatch, fake, *, github: bool = True, git_auth: str = "credential_manager", patch: dict | None = None) -> None`: writes the user file (`github.enabled`, `azure_devops.enabled: true`, one connection `url: https://dev.azure.com/contoso/Fabrikam`, `token: env:AGENTFLOW_ADO_TEST_PAT`, `git_auth`), sets the token env var to `SENTINEL` and `fake_ado.env(fake)`, monkeypatches `integrations_run._origin_url` to return `AZURE_ORIGIN` for any path (the real `origin` stays the fixture's bare repo or a `serve_git` URL), clears `forge_azure`'s caches when the module is loaded, and `flow.configure({"forge": {"host": "azure_repos"}, **(patch or {})}, autopilot=True)`.

- [ ] **Step 1: Write the failing tests** in `test_fake_ado.py`:
  - `test_repos_create_then_search_and_conflict` — through `ado_http.request` with the sentinel connection: create a PR, search finds it, a second create with the same refs is `AdoError` kind `conflict`.
  - `test_repos_refuses_a_description_over_4000_units` — `"😀" * 2001` is refused (`refused` kind, 400), `"😀" * 2000` is accepted.
  - `test_threads_post_find_patch` — POST a thread with properties; GET lists it with the properties echoed; PATCH its comment changes `content`.
  - `test_once_fails_one_call_then_falls_through` — `once("POST", <threads path>, 500)`: the first POST is `server`, the second creates.
  - `test_scripted_reply_beats_the_state` — a `reply("GET", <repo path>, 404)` wins over `repos()`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_fake_ado.py`
Expected: FAIL, `AttributeError: 'FakeAdo' object has no attribute 'repos'`.

- [ ] **Step 3: Implement** `FakeAdo.repos`, `FakeAdo.once` and `ReposState` in `fake_ado.py` (the handler's `_serve` asks `_take` first, then the one-shot list, then the state handler, then 404), and `azure_fixture.py`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_fake_ado.py agentflow/tests/test_ado_http.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 3: `AzureForge` — resolution, URLs, links, reads and the unbuilt methods

**Depends on:** Task 2

**Files:**
- Create: `agentflow/forge_azure.py`
- Test: `agentflow/tests/test_forge_azure.py` (new)

**Interfaces:**
- Consumes: `forge.Remote.parse`, `forge.MergeState`, `forge.PrRef`, `forge.CommitChecks`, `forge.HostError`, `forge.AZURE_REPOS`; `integrations_run._origin_url(repo)`, `integrations_run.connection_for(repo, cfg)`; `integrations.NO_CONNECTION_LINE`; `ado_auth.token(conn)`; `ado_http.request(conn, token, method, path, *, query=None, body=None, project=True)`, `ado_http.AdoError`.
- Produces:
  - C2's four C6 constants, `forge_for(repo: Path, cfg: Config) -> AzureForge`, `class AzureForge` with `name = "azure_repos"`, `__init__(self, repo: Path, cfg: Config)` (stores only), and the methods `pr_head`, `pr_merge_state`, `pr_mergeable`, `mark_ready`, `comment`, `pr_url_pattern`, `pr_ref`, `checks`, `checks_at`, `job_of`, `failed_log`, `rerun`, `merge`, `merged_branches`, `branch_merged` with `forge.Forge`'s signatures.
  - Module caches `_REPO_IDS: dict[tuple[str, str, str, str], str]` (key `(origin url, org, project, repo name)`) and `_USER_IDS: dict[tuple[str, str], str]` (key `(conn.origin, conn.org)`); tests reset them with `monkeypatch.setattr`.
  - Private helpers later tasks use: `_where(self) -> tuple[Remote, Connection]` (origin then connection; `HostError(NOT_AZURE_ORIGIN)` / `HostError(integrations.NO_CONNECTION_LINE)`; a `layers.LayerError` becomes `HostError(str(exc))`), `_pr_id(self, url: str) -> int` (URL check, `HostError(OTHER_REPO_URL)`), `_repo_id(self, conn, token, remote) -> str`, `_user_id(self, conn, token) -> str`, `_url(self, remote, pr_id: int) -> str`, `_get_pr(self, url) -> tuple[Connection, str, str, int, dict]` (conn, token, repo id, PR id, reply).

- [ ] **Step 1: Write the failing tests** in `test_forge_azure.py` (fixture `azure(fake, tmp_path, monkeypatch)`: a `pack_repo`-style git repo whose `integrations_run._origin_url` returns `AZURE_ORIGIN`, a `cfg` stand-in with `hosts.forge == "azure_repos"` and Azure on, the user file with the sentinel connection, `fake.repos()`; after each test `assert not fake_ado.leaks(<every HostError text raised>, <tmp_path files>)`):
  - `test_forge_for_does_nothing_at_construction` — with `subprocess.run`, `ado_auth.token` and `ado_http.request` monkeypatched to raise, `forge_for(repo, cfg)` returns an `AzureForge`, and `pr_url_pattern()`/`pr_ref(url)` still answer.
  - `test_pr_url_pattern_accepts_both_forms` — `https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7`, `https://contoso.visualstudio.com/Fabrikam/_git/repo/pullrequest/7`, `https://contoso.visualstudio.com/DefaultCollection/Fabrikam/_git/repo/pullrequest/7`, `My%20Project` segment: `fullmatch`.
  - `test_pr_url_pattern_refuses_hostile_urls` — parametrised: `http://`, another host, `..` and `.` segments, `%2f`/`%2F`/`%5c` in a segment, a trailing `/x`, `pullrequest/0`, `pullrequest/1234567890`, an upper-case visualstudio org, a 129-char segment: no `fullmatch`.
  - `test_pr_ref_mirrors_github` — full match → `PrRef("7", url)`; `https://evil.example/x/pullrequest/7` → `PrRef("7", "")`; no `/pullrequest/<id>` tail → `None`.
  - `test_url_checks_before_any_token_or_request` — parametrised over another org/project/repo, `%2F` in a segment and a non-matching URL: every URL-taking method (`pr_head`, `pr_merge_state`, `mark_ready`, `comment`) raises `HostError` with `str == OTHER_REPO_URL`; `fake.requests == []`; the patched `ado_auth.token` was never called. The same URL with `CONTOSO`/`fabrikam`/`REPO` casing is accepted.
  - `test_not_an_azure_origin` — `_origin_url` returning a GitHub URL → `HostError(NOT_AZURE_ORIGIN)`, no request.
  - `test_no_connection` — an empty connections list → `HostError(integrations.NO_CONNECTION_LINE)`.
  - `test_repo_guid_is_cached_and_checked` — two calls make one `GET …/repositories/repo`; a reply `{"id": "not-a-guid"}` → `HostError` (`refused`).
  - `test_pr_head` — `lastMergeSourceCommit.commitId` of 40 hex → that sha; missing or 39 chars → `""`.
  - `test_pr_merge_state_mapping` — parametrised over spec §2's table: `status` `active/completed/abandoned` → `OPEN/MERGED/CLOSED`; `mergeStatus` `succeeded/conflicts/notSet/queued/rejectedByPolicy/failure/missing` → `MERGEABLE/CONFLICTING/UNKNOWN×5`; `merge_state == "UNKNOWN"` always; `draft` from `isDraft` (missing → False); `branch` `refs/heads/flow/x` → `flow/x`, `refs/pull/1` → `""`.
  - `test_pr_merge_state_strict_checks` — each refused: `pullRequestId` `True`, `"7"`, or another id; `status: "weird"`; `mergeStatus: "odd"`; `title: 5`; `isDraft: "yes"`; head of 39 chars → `HostError`.
  - `test_pr_mergeable_never_raises` — a 500 reply, a refused reply and a URL of another repository all return `"UNKNOWN"`.
  - `test_mark_ready_patches_is_draft_false` — the request log holds one `PATCH …/pullrequests/7` with body `{"isDraft": false}`.
  - `test_comment_posts_a_plain_thread` — one `POST …/threads`, its body has one comment with `content` and no `properties` key.
  - `test_unbuilt_methods` — `checks`, `failed_log`, `rerun` raise `HostError(NOT_YET_CI)`; `merge`, `merged_branches`, `branch_merged` raise `HostError(NOT_YET_MERGE)`; `checks_at(wt, "a"*40) == CommitChecks(None, None)`; `job_of(Check("x", "fail")) is None`; zero requests, token never read.
  - `test_messages_are_the_spec_texts` — the four C6 constants equal their texts exactly.
  - `test_reply_text_never_reaches_an_error` — a 500 whose body holds `SENTINEL` and `"secret reply"`: the `HostError` text is `ado_http.MESSAGES["server"]` only.
  - `test_module_imports` — `ast` over `forge_azure.py`: no `subprocess`, `forge_github`, `tracker_github` import.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge_azure.py`
Expected: FAIL, `ModuleNotFoundError: agentflow.forge_azure`.

- [ ] **Step 3: Implement** per spec §1–§2 and §6. The pattern (compile once, module level):

```python
_SEG = r"(?!\.\.?/)(?![^/]*(?i:%(?:2f|5c)))[A-Za-z0-9._~%-]{1,128}"
_ID = r"(?P<id>[1-9][0-9]{0,8})"
PR_URL = re.compile(
    rf"https://dev\.azure\.com/(?P<org>{_SEG})/(?P<project>{_SEG})/_git/(?P<repo>{_SEG})/pullrequest/{_ID}"
    rf"|https://(?P<vorg>[a-z0-9][a-z0-9-]{{0,49}})\.visualstudio\.com/(?:DefaultCollection/)?"
    rf"(?P<vproject>{_SEG})/_git/(?P<vrepo>{_SEG})/pullrequest/(?P<vid>[1-9][0-9]{{0,8}})")
```

The URL check compares `urllib.parse.unquote(segment).casefold()` with the origin `Remote`'s fields `.casefold()`, and the host form with the origin's. The built URL quotes each segment with `urllib.parse.quote(seg, safe="")`. Token: `ado_auth.token(conn)` right after the URL check, a local only. Every `ado_http` call uses `project=True` except `connectionData` (`project=False`, path `["connectionData"]`). Repository GUID check: `[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}`; the user id from `connectionData` uses the same check.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge_azure.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 4: `AzureForge` — draft PR, description, the runner thread, `body_thread` and C1

**Depends on:** Task 1, Task 3

**Files:**
- Modify: `agentflow/forge_azure.py`, `agentflow/forge.py` (the `Forge` protocol only), `agentflow/forge_github.py` (`GitHubForge`)
- Test: `agentflow/tests/test_forge_azure.py`, `agentflow/tests/test_forge.py`

**Interfaces:**
- Consumes: `pr_fit.fit`; Task 3's helpers.
- Produces: C1 (`create_draft_pr(..., *, work_item: str | None = None) -> str`, `body_thread(wt, url) -> str` on the protocol, `GitHubForge` and `AzureForge`); `AzureForge.update_pr_body`. Private: `_ensure_thread(self, conn, token, repo_id, pr_id, url, body, *, fresh: bool) -> None` (fresh PR: POST without a find; else find → equal: nothing, found: PATCH the first comment, none: POST), `_find_thread(self, conn, token, repo_id, pr_id) -> tuple[int, int, str] | None` (thread id, first comment id, content), `self._threads: dict[str, str]` (url → thread id).

- [ ] **Step 1: Write the failing tests**
  - In `test_forge.py`: `test_github_forge_takes_and_ignores_work_item` — with the fake `gh`, `FORGE.create_draft_pr(..., work_item="12")` records the same argv as without it; `test_github_body_thread_is_empty` — `FORGE.body_thread(wt, url) == ""` and no `gh` call.
  - In `test_forge_azure.py`:
    - `test_create_draft_pr_request_body` — the POST body has `sourceRefName: "refs/heads/flow/x"`, `targetRefName: "refs/heads/main"`, `title`, `isDraft: true`, `description` equal to the file's text, and no `workItemRefs`; the return value is `https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/1`.
    - `test_work_item_refs_only_for_a_valid_number` — `"12"` → `workItemRefs: [{"id": "12"}]`; `"0"`, `"012"`, `"12345678901"`, `"12a"`, `""` → no `workItemRefs`, no error.
    - `test_returned_url_is_built_not_taken` — the fake's reply carries `"url": "https://evil.example/x"` and `_links`; the return value is still the built URL.
    - `test_thread_is_created_once_with_the_marker` — after create, exactly one `POST …/pullrequests/1/threads`, its body: `status: "closed"`, `properties == {"agentflow.prBody": {"$type": "System.String", "$value": "1"}}`, one comment `{"parentCommentId": 0, "commentType": 1, "content": <whole body>}`; no `GET …/threads` (a fresh PR needs no find).
    - `test_long_body_is_cut_and_full_in_thread` — a 9000-character body: the description equals `pr_fit.fit(body)[0]` (ends with the pointer), the thread content equals the body.
    - `test_update_pr_body_patches_description_and_thread` — after create, `update_pr_body` with a new body sends `PATCH …/pullrequests/1` (`description`) and `PATCH …/threads/10/comments/1` (`content`).
    - `test_update_with_unchanged_content_sends_no_thread_patch` — the same body again: no `PATCH …/comments/…`.
    - `test_update_creates_a_missing_thread` — a PR with no thread: `update_pr_body` POSTs one with the marker.
    - `test_marker_thread_by_another_author_is_ignored` — a pre-seeded thread with the marker and `author.id == OTHER_USER`: it is not patched; a new runner thread is POSTed.
    - `test_marker_shapes` — `properties["agentflow.prBody"]` as `"1"`, `{"$value": 1}`, `{"$value": "2"}` is no marker.
    - `test_two_runner_threads_lowest_id_wins` — threads 12 and 11 both qualify: 11 is patched, 12 untouched.
    - `test_conflict_adopts_own_draft_and_creates_the_missing_thread` — an active draft PR from the branch by `USER_ID` exists with no thread: `create_draft_pr` returns its built URL, PATCHes its description, POSTs one thread; the fake holds one PR.
    - `test_conflict_not_adopted` — parametrised: two matching PRs; not a draft; `createdBy.id == OTHER_USER`: raises the `HostError` (`conflict`), no PATCH, no thread POST.
    - `test_thread_failure_is_a_host_error` — `once("POST", <threads path>, 500)`: `create_draft_pr` raises `HostError`; the same for `update_pr_body` with `once` on the comment PATCH.
    - `test_body_thread_answers_without_a_request` — after create on the same object, `body_thread(wt, url) == "10"` and the request count is unchanged.
    - `test_body_thread_on_a_new_object_finds_once` — a new `forge_for(...)` object: one `GET …/threads`, answer `"10"`; no thread → `""`; a 500 → `""` (never raises); a URL of another repository → `""`.
    - `test_body_file_is_read_as_utf8` — a body with `đăng nhập` and `😀` arrives unchanged in the thread.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge_azure.py agentflow/tests/test_forge.py`
Expected: FAIL (`create_draft_pr` missing on `AzureForge`; `GitHubForge` has no `body_thread`).

- [ ] **Step 3: Implement** C1 in `forge.py` (protocol only; `for_repo` is Task 5), `GitHubForge.create_draft_pr(..., *, work_item=None)` (ignored) and `body_thread → ""`, and spec §2's two rows plus §4 in `forge_azure.py`. D9's adoption: `ado_http.pages(conn, token, ["git", "repositories", repo_id, "pullrequests"], query={"searchCriteria.sourceRefName": …, "searchCriteria.targetRefName": …, "searchCriteria.status": "active"})`; adopt only for exactly one entry with `isDraft is True` and `createdBy.id == _user_id(...)`, else re-raise the original `AdoError`. `body_thread` catches `HostError`, `ValueError` and `OSError` and answers `""`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge_azure.py agentflow/tests/test_forge.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 5: `for_repo` returns the Azure forge; links in views; the seam tests

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/forge.py` (`for_repo` and its docstring), `agentflow/integrations.py` (`not_yet`, drop `NOT_YET_FORGE`), `agentflow/pipeline.py:170` (docstring)
- Test: `agentflow/tests/test_forge.py`, `agentflow/tests/test_integrations.py`, `agentflow/tests/test_pipeline.py`, `agentflow/tests/test_switches.py`, `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_host_seams.py`, `agentflow/tests/test_views.py` (or the file that holds `_pr_link`'s tests: `grep -ln "_pr_link" agentflow/tests`), `agentflow/tests/test_graph_runs.py` (likewise)

**Interfaces:**
- Consumes: `forge_azure.forge_for`.
- Produces: `forge.for_repo(repo, cfg)` → `forge_azure.forge_for(Path(repo), cfg)` for `azure_repos` with Azure on (a new object per call); `integrations.not_yet(hosts, issue)` → `NOT_YET_ISSUE` for an `azure_boards` tracker with `issue`, else None.

- [ ] **Step 1: Write and edit the tests**
  - `test_forge.py`: replace the `NOT_YET_FORGE` assertion (line 441) with `test_for_repo_returns_a_new_azure_forge` — two calls give two `AzureForge` objects with `name == "azure_repos"`; with Azure off still `HostOff`; `test_for_repo_with_azure_off_imports_nothing` — `forge_azure`, `ado_http`, `ado_auth` not in `sys.modules` after a `HostOff`.
  - `test_integrations.py`: drop the `NOT_YET_FORGE` import and lines 94–95, 110; `not_yet(Hosts("azure_repos","azure_boards"), issue=False) is None`, `issue=True → NOT_YET_ISSUE`; `not hasattr(integrations, "NOT_YET_FORGE")`.
  - `test_pipeline.py:826-834` → `test_start_accepts_azure_repos_with_a_connection`: the run starts (no `StartRefused`); `test_switches.py:274-275` and `test_dashboard.py:4852-4860`: the start is no longer refused with that line (assert the queue/start/dashboard path accepts it, or refuses only with `NOT_YET_ISSUE` where an `--issue` is given — read each test and keep its other assertions).
  - `_pr_link` tests: `test_pr_link_azure_both_forms` — an Azure Repos `cfg` (Azure on, `forge.host: azure_repos`) and state `pr_url` in each form → the URL; `test_pr_link_azure_hostile` — another host, `..`, `%2F`, a trailing `/x` → `None`.
  - `graph_runs` test: `test_azure_pr_node_keeps_its_url` — a run log with an Azure `pr_opened` URL builds a `pr` node whose url is kept (both forms), a hostile one is `""`.
  - `test_host_seams.py`: `test_only_these_modules_import_the_azure_client` — `ast` scan of engine modules importing `ado_http` or `ado_auth` (top level or inside a function) equals `{"doctor.py", "integrations_view.py", "forge_azure.py", "git_auth.py"}` (plus the two modules themselves if they import each other); `forge_azure.py` runs no `gh` (it is not in `ALLOWED` and the existing gh scan passes).

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_forge.py agentflow/tests/test_integrations.py agentflow/tests/test_host_seams.py`
Expected: FAIL (`for_repo` still raises `NOT_YET_FORGE`).

- [ ] **Step 3: Implement** spec §1: in `for_repo`, after the `HostOff` check, `from agentflow import forge_azure` and `return forge_azure.forge_for(Path(repo), cfg)`; remove `NOT_YET_FORGE` and its branch in `not_yet`; update the two docstrings. `views.py` and `graph_runs.py` need no change.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_forge.py agentflow/tests/test_integrations.py agentflow/tests/test_host_seams.py agentflow/tests/test_pipeline.py agentflow/tests/test_switches.py <the _pr_link and graph_runs test files>` then `PYTEST agentflow/tests/test_dashboard.py -k "start or azure"` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 6: `git_auth.env_for`, C5, and the header-checking git remote

**Depends on:** Task 2

**Files:**
- Create: `agentflow/git_auth.py`
- Modify: `agentflow/ado_auth.py` (`git_env` gains `index`), `agentflow/ado_http.py` (`redact`), `agentflow/tests/fake_ado.py` (`serve_git`)
- Test: `agentflow/tests/test_git_auth.py` (new), `agentflow/tests/test_ado_auth.py`, `agentflow/tests/test_ado_http.py`

**Interfaces:**
- Consumes: `integrations_run.switches()`, `integrations_run._origin_url(repo)`, `layers.load_user_settings().azure_devops`, `integrations.parse_connections`, `integrations.match`, `integrations.Tie`, `forge.Remote.parse`, `ado_auth.token`, `ado_auth.git_env`, `ado_http._seam_port`, `ado_http.base_url`, `gitops.GitError`.
- Produces:
  - C4: `GIT_CONFIG_COUNT_LINE`, `env_for(repo: Path) -> dict[str, str]`; plus `redact(text: str, env: Mapping[str, str]) -> str` (Interfaces above).
  - C5: `ado_auth.git_env(conn, token, index: int = 0)`; `ado_http.redact(text: str, token: str) -> str` (`_redact = redact` kept).
  - `FakeAdo.serve_git(bare: Path, *, auth: str | None) -> str`: serves `/<org>/<project>/_git/<name>/…` (`info/refs`, `git-upload-pack`, `git-receive-pack`) by running `git http-backend` as CGI (`GIT_PROJECT_ROOT=bare.parent`, `PATH_INFO=/<bare.name>/<rest>`, `GIT_HTTP_EXPORT_ALL=1`, `REMOTE_USER=agentflow` so receive-pack is on); a request whose `Authorization` header is not exactly `auth` (when `auth` is set) gets 401 with no body; returns the remote URL `http://127.0.0.1:<port>/contoso/Fabrikam/_git/repo`. Requests are recorded like REST ones.

- [ ] **Step 1: Write the failing tests**
  - `test_ado_auth.py`: `test_git_env_index_zero_is_unchanged` — `git_env(conn, t) == git_env(conn, t, 0)` and equals A2's three keys byte for byte; `test_git_env_index` — `index=2` → `GIT_CONFIG_COUNT == "3"`, `GIT_CONFIG_KEY_2`, `GIT_CONFIG_VALUE_2`, no `_0` keys.
  - `test_ado_http.py`: `test_redact_is_public` — `ado_http.redact(f"x {SENTINEL} y", SENTINEL) == "x [redacted] y"`; `ado_http._redact is ado_http.redact`.
  - `test_git_auth.py` (unit; `token` monkeypatched to a recorder returning `SENTINEL`):
    - `test_env_for_is_empty_when_azure_is_off` — no token read, `ado_auth` and `ado_http` not in `sys.modules` (run in a subprocess with `-c`, or pop them from `sys.modules` first and check after).
    - `test_env_for_is_empty_for_ssh_github_or_no_origin` — `git@ssh.dev.azure.com:v3/contoso/Fabrikam/repo`, `https://github.com/a/b`, `None`: `{}`, no token read.
    - `test_env_for_is_empty_for_credential_manager_tie_or_no_match` — `git_auth: credential_manager`; two equal connections (`Tie`); a connection for another org: `{}`, no token read.
    - `test_env_for_pat_gives_the_three_variables` — exactly `{"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader", "GIT_CONFIG_VALUE_0": "Authorization: Basic " + b64(":" + SENTINEL)}` with the seam off.
    - `test_env_for_appends_after_existing_git_config` — `GIT_CONFIG_COUNT=2` in the env → keys `_2`, count `"3"`, nothing else returned.
    - `test_env_for_refuses_a_bad_count` — `abc`, `-1`, `1000`, `""`: `GitError` with `str == GIT_CONFIG_COUNT_LINE`, token never read.
    - `test_env_for_unreadable_user_file` — a user file of invalid YAML: `GitError` with the `LayerError` text, token never read.
    - `test_env_for_token_failure_is_loud` — `ado_auth.token` raising `AdoAuthError`: `GitError` whose text is the `AdoAuthError` text (holds no sentinel).
    - `test_env_for_never_writes_os_environ` — `os.environ` is equal before and after.
    - `test_seam_scope` — with `fake_ado.env(fake)` set, the key is `http.http://127.0.0.1:<port>/contoso/.extraheader`; with `AGENTFLOW_TESTING` unset, the production key.
    - `test_redact_scrubs_the_header_token` — `redact(f"fatal: {SENTINEL} {b64}", env_for(...))` holds no sentinel form (`fake_ado.leaks` is False); `redact(text, {})` is `text`.
    - `test_lines_are_the_spec_texts` — `GIT_CONFIG_COUNT_LINE` equals C6.
    - `test_git_auth_imports_azure_only_inside_env_for` — `ast`: no module-level import of `ado_auth` or `ado_http`.
  - `test_git_auth.py`, **the push acceptance test** `test_push_with_pat_reaches_a_remote_that_requires_the_header` (skip when `git http-backend` is not found under `git --exec-path`): a bare repo served by `fake.serve_git(bare, auth="Basic " + b64(":" + SENTINEL))`; a clone-like work repo whose real `origin` is that URL, `credential.helper` set to `""` locally, `GIT_TERMINAL_PROMPT=0`; `_origin_url` patched to `AZURE_ORIGIN`; user file with `git_auth: pat`. Without the header (`git push` run directly) the push fails; `gitops.push(repo, "main")` succeeds and the bare repo has the commit. `subprocess.run`/`subprocess.Popen` wrapped to record every argv: no recorded argv leaks; `.git/config` of the work repo and the bare repo do not leak; `os.environ` holds no `GIT_CONFIG_*`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_git_auth.py agentflow/tests/test_ado_auth.py agentflow/tests/test_ado_http.py`
Expected: FAIL, `ModuleNotFoundError: agentflow.git_auth` (and the C5 cases).

- [ ] **Step 3: Implement** C5, `git_auth.py` per spec §8 (checks in the order: switch, origin parse and `urlsplit(url).scheme == "https"`, connection match, `git_auth == "pat"`, `GIT_CONFIG_COUNT` from `os.environ` matching `(0|[1-9][0-9]{0,2})`, then the token), the seam key rewrite, `redact`, and `FakeAdo.serve_git`. `gitops.push` already uses no env; until Task 7 the acceptance test reaches `env_for` only through Task 7's wiring, so write it now and mark it `@pytest.mark.xfail(strict=True, reason="wired in Task 7")`; Task 7 removes the mark.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_git_auth.py agentflow/tests/test_ado_auth.py agentflow/tests/test_ado_http.py agentflow/tests/test_doctor.py` then `uvx ruff@0.17.4 check .`
Expected: PASS (the acceptance test XFAIL); `All checks passed!`

---

### Task 7: Every runner-owned origin call takes `git_auth.env_for`

**Depends on:** Task 6

**Files:**
- Modify: `agentflow/gitops.py` (`_git`, `_git_or_raise` gain `env: Mapping[str, str] | None = None`; `push`, `delete_remote_branch`, `pull_base`, `sync_branch`, `fetch_remote_branch`; `base_contained` goes through `fetch_remote_branch`), `agentflow/claims.py` (`_push`, `_ls_remote`, `_fetch`, `_detail`)
- Test: `agentflow/tests/test_git_auth.py`

**Interfaces:**
- Consumes: `git_auth.env_for`, `git_auth.redact`.
- Produces: no new name. `gitops._origin_env(repo: Path, base: Mapping[str, str]) -> dict[str, str]` (private: `{**base, **git_auth.env_for(repo)}`, imports `git_auth` inside the function) and `claims._origin_env(repo) -> dict[str, str]` (private: `git_auth.env_for(repo)`, a `GitError` becomes `Unreachable(f"could not reach origin: {exc}")`).

- [ ] **Step 1: Write the failing tests** in `test_git_auth.py`:
  - `test_every_origin_call_takes_env_for` — `git_auth.env_for` monkeypatched to return `{"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "agentflow.test", "GIT_CONFIG_VALUE_0": "1"}` and record its `repo`; `subprocess.run` wrapped to record `(argv, env)`; call each of `gitops.push` (both forms), `delete_remote_branch`, `pull_base`, `sync_branch` (checked-out and not), `fetch_remote_branch`, `base_contained`, `claims._push`, `claims._ls_remote`, `claims._fetch` against the `flow_repo` origin: every recorded argv that holds `push`, `fetch`, `pull` or `ls-remote` has the marker trio in its env and the developer's own env otherwise intact.
  - `test_origin_calls_are_listed` — `ast` over `gitops.py` and `claims.py`: the functions whose body holds a string literal `"push"`, `"fetch"`, `"pull"` or `"ls-remote"` are exactly `{"push", "delete_remote_branch", "pull_base", "sync_branch", "fetch_remote_branch"}` and `{"_push", "_ls_remote", "_fetch"}` (a new origin call fails here until it is wired and listed).
  - `test_env_for_failure_keeps_each_contract` — `env_for` raising `GitError("x")`: `push`/`pull_base`/`delete_remote_branch` raise `GitError`; `sync_branch` returns a line starting `could not update`; `fetch_remote_branch` and `base_contained` return False; `claims._ls_remote` raises `Unreachable`; no git process started.
  - `test_git_error_text_is_redacted` — a `git push` that fails with stderr echoing the sentinel (a `pre-receive`-free trick: `subprocess.run` wrapper returning a `CalledProcessError` whose stderr holds `SENTINEL`) → the `GitError` text does not leak; the same for `claims._detail`.
  - Remove the `xfail` mark from `test_push_with_pat_reaches_a_remote_that_requires_the_header`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_git_auth.py`
Expected: FAIL (no env carries the marker).

- [ ] **Step 3: Implement** spec §8 "Which calls": each call's `env` is `{**<the env it uses today, or os.environ>, **git_auth.env_for(repo)}` (merged last); each `GitError`/line built from git's output passes through `git_auth.redact(text, env)`. `os.environ` is never written; `doctor` is unchanged.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_git_auth.py agentflow/tests/test_gitops.py agentflow/tests/test_claims.py agentflow/tests/test_sync.py` (use `ls agentflow/tests | grep -E "gitops|claims|sync"` for the exact names) then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 8: `finish` and the early PR: `AB#N`, `work_item` and the thread on events

**Depends on:** Task 2, Task 5

**Files:**
- Modify: `agentflow/feature_lane.py` (`issue_line`, `_issue_line_for`, new `work_item_for`, `finish` around lines 1420–1437, `open_early_pr` around 1470–1478)
- Test: `agentflow/tests/test_tracker.py` (issue_line), `agentflow/tests/test_azure_lane.py` (new)

**Interfaces:**
- Consumes: C1 (`work_item`, `body_thread`), `forge.AZURE_REPOS`, `azure_fixture.setup`.
- Produces: C8 `issue_line(params, host, *, forge_name=forge.GITHUB)`; `work_item_for(params, cfg)`; `pr_opened` and `finish`'s `pr_updated` carry `thread` only when `body_thread` gave a non-empty id.

- [ ] **Step 1: Write the failing tests**
  - `test_tracker.py`: `test_issue_line_azure_repos_with_boards` — `issue_line({"issue": "12"}, UnbuiltTracker(), forge_name="azure_repos") == "AB#12"`; with `issue_epic: True` also `"AB#12"`; `"012"`, `"0"`, `"12345678901"`, `"x"` → `None`; the existing two-argument cases unchanged; GitHub forge + `UnbuiltTracker` → what it returns today (`""`/None as A2 pinned).
  - `test_azure_lane.py` (with `flow_repo`, `fake = FakeAdo()`, `azure_fixture.setup(...)`, and `forge.for_repo` monkeypatched to return a `StubForge` recording calls: `create_draft_pr` returns `https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/7`, `body_thread → "10"`, `pr_mergeable → "MERGEABLE"`, `update_pr_body`/`mark_ready` record):
    - `test_finish_records_the_thread_on_pr_opened` — a bug run (as `test_ci.to_ship`) driven to the `ci` step: `pr_opened` has `thread == "10"`, `body_thread` called once with the returned URL on the same object `create_draft_pr` ran on.
    - `test_finish_passes_work_item_for_a_boards_item` — `tracker: {kind: azure_boards}` and run params with `issue: "12"` (set through `run.emit("run_updated", params=…)` or the start params a backlog item gives; read `pipeline.start` for the field): `create_draft_pr` got `work_item="12"` and the body file holds the `AB#12` line and no `Fixes`/`Closes`.
    - `test_no_thread_field_when_body_thread_is_empty` — `body_thread → ""`: `pr_opened` has no `thread` key.
    - `test_early_pr_and_finish_update_record_the_thread` — `ci.early_pr_after: verify`: the early `pr_opened` and `finish`'s `pr_updated` both carry `thread`.
    - `test_github_events_unchanged` — a GitHub run (fake `gh`) ends with `pr_opened` keys exactly `{"type", "seq", "ts", "url", "key", "sha"}` (use the event-envelope keys the log really has) and `create_draft_pr` argv unchanged.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_tracker.py agentflow/tests/test_azure_lane.py`
Expected: FAIL (`issue_line` has no `forge_name`; no `thread` on `pr_opened`).

- [ ] **Step 3: Implement** spec §5 and §4's recording: one `host = forge.for_repo(self.run.repo, self.cfg)` per call site, then `host.create_draft_pr(..., work_item=work_item_for(params, self.cfg))` (or `host.update_pr_body(...)`), then `thread = host.body_thread(self.worktree, url)`, and `self.run.emit("pr_opened", ..., **({"thread": thread} if thread else {}))`. `_issue_line_for` passes `forge_name=getattr(getattr(cfg, "hosts", None), "forge", forge.GITHUB)`. `retro.py` is unchanged (passes no `work_item`).

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_tracker.py agentflow/tests/test_azure_lane.py agentflow/tests/test_ci.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 9: The `ci` step on Azure Repos (`ci_not_watched`)

**Depends on:** Task 8

**Files:**
- Modify: `agentflow/ci_lane.py` (`run_ci`, a new private `_ci_unwatched(self, key: str, url: str) -> Outcome`), `agentflow/state.py` (`REQUIRED["ci_not_watched"] = ("key", "sha", "reason")`)
- Test: `agentflow/tests/test_azure_lane.py`, `agentflow/tests/test_state.py` (the file that pins `REQUIRED`; `grep -ln "REQUIRED" agentflow/tests`)

**Interfaces:**
- Consumes: `self._pushed_sha()`, `self._ready(key, url)`, `self.cfg.hosts.forge`.
- Produces: event `ci_not_watched(key, sha, reason="azure_repos")`, once per pushed sha.

- [ ] **Step 1: Write the failing tests** in `test_azure_lane.py` (same `StubForge`):
  - `test_ci_marks_ready_without_watching` — the run ends `done`; events in order: `pr_opened`, `ci_not_watched` (`reason == "azure_repos"`, `sha` == the `pr_opened` sha), `pr_marked_ready`; `StubForge.checks` never called; `update_pr_body` then `mark_ready` called; `step_finished` summary `ready for review: <url>`; no `ci_watching` event.
  - `test_ci_not_watched_once_per_sha` — stop the run after `ci_not_watched` (make `mark_ready` raise `HostError` once): the step stops `blocked` with `could not be marked ready`; after `retry`, the run ends `done` with exactly one `ci_not_watched`.
  - `test_state_requires_ci_not_watched_fields` — an event missing `sha` is rejected/flagged the way `REQUIRED` rows are (mirror an existing `REQUIRED` test).
  - `test_github_ci_unchanged` — `test_ci.py` passes untouched (run it in Step 4).

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_azure_lane.py`
Expected: FAIL (the step calls `watch_ci` and stops on no checks).

- [ ] **Step 3: Implement** spec §7's first two bullets: in `run_ci`, after the `ready` early return and before the `while` loop, `if self.cfg.hosts.forge == forge.AZURE_REPOS: return self._ci_unwatched(key, url)`; `_ci_unwatched` emits `ci_not_watched` unless one exists for `self._pushed_sha()`, then `_ready`, then `step_finished` as the GitHub path does. No `review_dependencies`, no requeue.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_azure_lane.py agentflow/tests/test_ci.py agentflow/tests/test_state.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 10: `validate` refuses what A4, A5 and GitHub own on Azure Repos

**Depends on:** none

**Files:**
- Modify: `agentflow/integrations.py` (the six constants), `agentflow/config.py` (`_Validator.integrations` for the first three; `vuln_lane` for `lanes`; `vuln` for `vuln.sync` and `vuln.dependency_review`)
- Test: `agentflow/tests/test_config.py`

**Interfaces:**
- Consumes: `cfg.hosts.forge`, `cfg.switches.github`, `self.error(path, message)`.
- Produces: the six constants (C6 texts).

- [ ] **Step 1: Write the failing tests** in `test_config.py` (an Azure Repos pack: `forge.host: azure_repos`, Azure on with a connection, as the existing A2 validate tests set it up):
  - `test_azure_repos_errors_with_github_on` — `verify.evidence: ci`, `ci.auto_merge: [feature]`, `ci.keep_mergeable: [feature]`, `lanes` with `vuln`, `vuln.sync: true`, `vuln.dependency_review: true`: exactly six errors at paths `verify.evidence`, `ci.auto_merge`, `ci.keep_mergeable`, `lanes`, `vuln.sync`, `vuln.dependency_review`, each with its C6 text (copy the six texts into the test); none is a warning.
  - `test_azure_repos_errors_with_github_off` — the same pack with `github.enabled: false`: only the first three errors, plus A2's `github.enabled` note.
  - `test_github_repo_gets_none_of_them` — the same keys on a GitHub repository: none of the six texts appears.
  - `test_merge_method_is_fine_on_azure` — `ci.merge_method: squash` gives no issue.
  - `test_texts_are_the_spec_texts` — each constant equals C6.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_config.py -k azure`
Expected: FAIL.

- [ ] **Step 3: Implement** spec §7's last three bullets. Each check runs only when `cfg.hosts.forge == "azure_repos"`; `ci.auto_merge`/`ci.keep_mergeable` error when non-empty; `verify.evidence` when it is `ci`.

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_config.py` then `bin/agentflow validate` then `uvx ruff@0.17.4 check .`
Expected: PASS; validate prints `0 warnings`; `All checks passed!`

---

### Task 11: A full run on Azure Repos against the fake server

**Depends on:** Task 5, Task 7, Task 9, Task 10

**Files:**
- Test: `agentflow/tests/test_azure_repos_run.py` (new)

**Interfaces:**
- Consumes: `azure_fixture.setup`, `FakeAdo.repos`, `FakeAdo.once`, `FakeAdo.serve_git`, `fake_ado.leaks`; `test_ci`'s pattern for a feature run (`test_only_define_and_plan_ask_and_the_run_ends_with_a_ready_pr`).
- Produces: nothing.

- [ ] **Step 1: Write the tests** (real `forge_azure`, no stub; `fake.repos(head=<the bare origin's rev-parse of the branch>)`; after each test `assert not fake_ado.leaks(*<every file under the run dir and the state dir>, *<recorded argv>, <the fake agent's recorded env>)`):
  - `test_feature_run_opens_updates_and_readies_a_draft` — a feature run (define, plan approved by `approve`) ends `done`: `pr_opened` with `thread`, `ci_not_watched`, `pr_marked_ready`; the fake holds one PR with `isDraft False`, its description equal to the final body (or its fit), and exactly one runner thread; the request log has exactly one `POST …/threads` and the PR `PATCH`es.
  - `test_long_body_is_cut_and_full_in_the_thread` — a plan or summary long enough that `render_pr_body` passes 4000 units: the stored description ends with `POINTER`, `pr_fit.units(description) <= 4000`, the thread content holds the whole body, and the fake never answered 400.
  - `test_thread_failure_stops_finish_and_the_retry_completes_once` — `fake.once("POST", <threads path for PR 1>, 500)`: `finish` stops `blocked` with `Could not push … or open the pull request`; `retry` then advance ends `done`; the fake holds one PR and one runner thread.
  - `test_github_off_full_lane` — `setup(..., github=False)`: the run ends `done`; `forge_github` and `tracker_github` are not in `sys.modules` (pop them before the run); the fake `gh` log is empty.
  - `test_git_auth_pat_run` — the run's `origin` is `fake.serve_git(<bare>, auth=<the expected Basic header>)` and `setup(..., git_auth="pat")`; `AGENTFLOW_FAKE_ENV=GIT_CONFIG_COUNT,GIT_CONFIG_KEY_0,GIT_CONFIG_VALUE_0`, a gate that prints `env`: the run ends `done`, the bare repo holds the branch, the fake agent's recorded env has none of the three names, the gate log has no `GIT_CONFIG_` line, and no file under the run or state dir leaks.

- [ ] **Step 2: Run them**

Run: `PYTEST agentflow/tests/test_azure_repos_run.py`
Expected: PASS. A failure here is a bug in Tasks 3–10: fix it in the module that owns it and re-run that task's tests too.

- [ ] **Step 3: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

---

### Task 12: Docs, changelog and version

**Depends on:** Task 11

**Files:**
- Modify: `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`, `CLAUDE.md`, `ARCHITECTURES.md` (§5), `docs/agentflow-playbook.md` (§14 and §17 or §12)
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:** none.

- [ ] **Step 1: Edit the docs** per spec §9: an `Added` line under `## [Unreleased]`; playbook §14's `verify.evidence`, `ci.auto_merge`, `ci.keep_mergeable`, `lanes` (vuln), `vuln.sync` and `vuln.dependency_review` lines note the Azure Repos error; a playbook subsection "Azure Repos runs: the PR, the 4000-character cut and the thread, `git_auth: pat`"; `CLAUDE.md` and `ARCHITECTURES.md` §5 name `forge_azure.py`, `pr_fit.py`, `git_auth.py` and the seam rule's Azure module list (Task 5's `test_only_these_modules_import_the_azure_client`).

- [ ] **Step 2: Bump the version** to `3.64` (or past `main`'s) in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`; rename `## [Unreleased]` to `## [3.64] - <today>` and open a fresh empty `## [Unreleased]` above it.

- [ ] **Step 3: Verify**

Run: `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py` then `git diff --exit-code main -- agentflow/tests/fixtures/explain/` then `bin/agentflow validate` then `uvx ruff@0.17.4 check .`
Expected: PASS; no diff; `0 warnings`; `All checks passed!`

---

## Self-review notes

- Spec coverage: §1 → Tasks 3, 5; §2 → Tasks 3, 4; §3 → Tasks 1, 4; §4 → Tasks 4, 8, 11; §5 → Task 8; §6 → Tasks 3, 5; §7 → Tasks 9, 10; §8 → Tasks 6, 7, 11; §9 → Task 12. C1 → 4, C2 → 3–4, C3 → 1, C4 → 6, C5 → 6, C6 → 3, 6, 10, C7 → 8, 9, C8 → 8. Every success criterion has a test in Task 11 or its owning task.
- Out of scope, not built: CI watch, requeue, merge, `sync-prs` on Azure, work item writes, Entra tokens (spec "Out of scope").
