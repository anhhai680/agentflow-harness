# Azure DevOps A8: findings as work items, host badges and the playbook chapter — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On an Azure Boards tracker, `autonomy.residual_findings: issue` files each owed finding as a work item, linked to the run's work item and the PR. The dashboard and `--all` show each repository's hosts, and the playbook gains §19 "Azure DevOps".

**Architecture:** The findings lane calls one host-neutral seam, `Tracker.file_finding(repo, Filing) -> Filed`. GitHub wraps its existing `create_issue`, and Azure Boards creates the item and then links it to its parent in a second write. The host words come from one table, `repo_context.HOST_LABELS`, which `repos.js` repeats. `/api/info` gains `hosts`, and `_run_all` prints one `host:` line per live repository.

**Tech Stack:** Python 3.12 stdlib plus `pyyaml` (engine), plain browser JS (`dashboard_ui/*.js`, tested under node), pytest, `fake_ado.FakeAdo`, and the fake `gh` in `tests/bin/gh`.

**Spec:** `docs/specs/agentflow-issue-162.md` (sections 1–10, contracts C1–C9, decisions D1–D17). Read it beside this plan. Background: `docs/specs/agentflow-azure-devops-proposal.md` §4e, §8 and §9.

## Global Constraints

- Engine imports stay stdlib + `yaml` (`test_invariants.py`). No new third-party import.
- No project strings in engine files (`test_portability.py`).
- `agentflow/tests/fixtures/explain/*.txt` must stay byte-identical.
- The full flag set of every pytest command: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- Lint: `uvx ruff@0.17.4 check .` must print `All checks passed!` before each commit. No new `# noqa` or `# type: ignore`.
- Azure DevOps REST API `7.1`. Every Azure call goes through `ado_http.request` (via `AzureTracker._call`/`patch_item`/`read_item`).
- GitHub stays unchanged: the same `gh` argv, the same issue body bytes, and the same events apart from the additive `link: ""`.
- No URL from a reply is followed or written. `Filed.url` is `AzureTracker.web_url(number)`, built from the connection and the checked number.
- Model text never becomes markup. It is escaped into runner-built HTML (`<ul>`, `<li>`, `<pre>` and one comment).
- Nothing is written to the run's own work item for a finding. Every link write is a `patch_item` on the **new** item.
- Every dashboard badge and label is set with `el(..., {text})`/`textContent`, never `innerHTML`.
- A single repository's CLI output is unchanged. The `host:` line is printed under `--all` only.
- Version `3.70` in `pyproject.toml` and `pack.ENGINE_VERSION`. If `main` has moved on, bump past it.
- Security overlay: `tracker*.py`, `ado_*.py` and `doctor.py` are touched. Implement with `security-and-hardening`, and review with the `security-auditor` agent.
- **Assumption 2 (confirmed):** the create path goes as `["wit", "workitems", "$" + finding_type]`, so `ado_http._segment` sends `%24<type>`. Azure's front end percent-decodes the path before it routes, and A7's `wit/workitemtypes/User%20Story/states` read already depends on that. No literal-`$` exemption is added to `ado_http`. If a live organization ever answers this route with a 404, the fallback is the spec's pin of that one segment (a follow-up, not built here).

## Review Focus

1. **Switching repository in the picker.** The Board and run page header badges must show the newly picked repository's hosts, not the previous one's. Task 8 re-reads `/api/info` on a switch, and a test pins that `ui.hosts` follows it.
2. **A `finding_type` with a space or non-ASCII letters** (`User Story`, `Tâche`) must stay one path segment (`%24User%20Story`) and must be the type Azure creates. Task 4 tests a spaced type.
3. **An epic parent written in another case** (`epic` vs `Epic` in `epic_types`) must still get `Related`, never a `Hierarchy-Reverse` that Azure refuses. Task 4 compares through `boards_sync.fold`, and a test pins it.
4. **An `AB#N` link on a Backlog card.** Clicking it opens Boards in a new tab and does nothing else (no drawer, no start). Task 8 makes the link's `onclick` stop propagation, and a test pins it.
5. **A run started before this release** (`finding_issue_opened` without `link`) must still reduce and render: `link` reads `""`, and the PR body's link is unchanged. Task 2 has a reducer test over an old event.

---

## File Structure

No new package. Every change extends an existing module.

| File | Responsibility (change) | Interface added | Imported by |
|---|---|---|---|
| `agentflow/tracker.py` | the pure records and protocol | `FindingFormat`, `FindingLink`, `Filing`, `Filed`, `Tracker.finding_format`, `Tracker.ref_prefix`, `Tracker.file_finding`; `create_issue` leaves the protocol | `finding_issue_lane`, `tracker_github`, `tracker_azure` |
| `agentflow/finding_issues.py` | pure rules of a filed finding | `html_body(finding, ctx) -> str`, `WORK_ITEM_URL` | `finding_issue_lane`, `feature_lane` |
| `agentflow/tracker_github.py` | GitHub tracker | `finding_format = "markdown"`, `ref_prefix = "#"`, `file_finding` | `tracker.for_repo` |
| `agentflow/tracker_azure.py` | Boards tracker | `Item.area`, `finding_format = "html"`, `ref_prefix = "AB#"`, `file_finding` | `tracker.for_repo` |
| `agentflow/integrations.py` | switches and `UnbuiltTracker` | removes `UnbuiltTracker.create_issue` and `NOT_YET_FINDINGS` | — |
| `agentflow/finding_issue_lane.py` | the step that files | calls `file_finding`, emits `link` and `finding_link_failed` | `lanes.Executor` |
| `agentflow/state.py` | reducer | `finding_issues[d]["link"]`, required fields of `finding_link_failed` | — |
| `agentflow/feature_lane.py` | PR body | `_issue_link` accepts `WORK_ITEM_URL` | — |
| `agentflow/config.py`, `defaults/config.yaml`, `config_edit.py` | the pack key | `AzureBoardsPolicy.finding_type`, `tag_lanes` default, the validate check, the protected key | — |
| `agentflow/doctor.py` | doctor | the `ado finding type` row | — |
| `agentflow/repo_context.py` | pure repo views | `HOST_LABELS`, `host_line(hosts, parked)` | `flow` |
| `agentflow/flow.py` | `--all` | the `host:` line in `_run_all` | — |
| `agentflow/dashboard.py` | `/api/info` | the `hosts` key | — |
| `agentflow/dashboard_ui/repos.js`, `board.js`, `run.js`, `main.js`, `dashboard.html` | badges | `HOST_LABELS`, `hostBadges`, `hostBadgeNodes`, `showHostBadges`, `ui.hosts` | — |
| `agentflow/tests/fake_ado.py` | fake server | the create route, `refuse_relation` | Azure tests |

---

### Task 1: The pure HTML body and the work item URL in the PR body

**Depends on:** none

**Files:**
- Modify: `agentflow/finding_issues.py` (add `WORK_ITEM_URL`, `html_body`, `_marker_id`)
- Modify: `agentflow/feature_lane.py:1716-1726` (`_issue_link`)
- Test: `agentflow/tests/test_finding_issues.py`, `agentflow/tests/test_feature_lane.py`

**Interfaces:**
- Produces: `finding_issues.WORK_ITEM_URL: re.Pattern` (spec section 4, verbatim, `fullmatch` only, group 1 the number).
- Produces: `finding_issues.html_body(finding: dict, ctx: dict) -> str`. Its `ctx` keys are those of `body()`: `run_id`, `pr_url`, `source`, `attempts`. It never raises for any `finding` dict.

- [x] **Step 1: Write the failing tests** in `test_finding_issues.py`:
  - `test_html_body_holds_only_runner_tags`: parametrize over hostile texts (`<script>alert(1)</script>`, `</pre><img src=x onerror=1>`, `--><b>x</b><!--`, `a & b "q" 'q'`, `javascript:alert(1)`, `@alice`, `https://evil.example/x`, `"a\x00b\x07c"`, `"x" * 10_000`) and the same strings as the `ctx` values `run_id`, `pr_url` and `source`, and as the finding's `file` and `key`. Assert that `re.findall(r"<[^>]*>", out)` minus the one marker comment is a subset of `{"<ul>", "</ul>", "<li>", "</li>", "<pre>", "</pre>"}`, and that `out.count("<pre>") == 1`. For each value, assert that `"<a" not in out.lower()`, that `"<script" not in out.lower()`, and that `"onerror=" not in out`, `"style=" not in out` and `"javascript:" not in` any tag.
  - `test_html_body_marker_cannot_be_closed`: with `run_id = "r--> <b>"`, exactly one `<!--` and one `-->` appear, the `-->` is the last one, and the text between them matches `r"<!-- agentflow-finding: [A-Za-z0-9_.:-]+ [A-Za-z0-9_.:-]+ -->"` with no `--` inside the ids.
  - `test_html_body_cut_note_only_when_cut`: a text of `TEXT_CAP` characters has no `(cut at` note, and a text of `TEXT_CAP + 1` characters has `(cut at 4000 characters)` once.
  - `test_html_body_lists_the_same_facts_as_body`: `<li>Severity: medium</li>`, `<li>Source: AB#42</li>` (with `ctx["source"] = "AB#42"`), and `<li>Fix attempts: 2</li>`.
  - `test_work_item_url`: `fullmatch` gives group 1 `"7"` for `https://dev.azure.com/contoso/Fabrikam%20Fiber/_workitems/edit/7` and `https://contoso.visualstudio.com/P/_workitems/edit/7`. It returns None for each of these:
    - `http://dev.azure.com/contoso/P/_workitems/edit/7`
    - `http://127.0.0.1:8080/contoso/P/_workitems/edit/7`
    - `https://evil.com/contoso/P/_workitems/edit/7`
    - `https://dev.azure.com.evil.com/contoso/P/_workitems/edit/7`
    - `https://u:p@dev.azure.com/contoso/P/_workitems/edit/7`
    - `https://dev.azure.com/contoso/a/b/_workitems/edit/7` (two project segments)
    - `…/edit/7?x=1`, `…/edit/7#x`, `…/edit/7/more`, `…/edit/07`, `…/edit/0`

    The approved grammar keeps `..` and `%2F` as project text, so `https://dev.azure.com/contoso/../_workitems/edit/7` and `https://dev.azure.com/contoso/P%2Fx/_workitems/edit/7` match. Assert that both keep the `dev.azure.com` host: `urlsplit(url).hostname == "dev.azure.com"`.
  - `test_work_item_url_org_grammars_match`: the organization alternatives in `WORK_ITEM_URL.pattern` equal `integrations._ORG.pattern` (the `dev.azure.com/` part) and `ado_http._ORIGINS[1].pattern` without its `https://` (the `visualstudio.com` part).

  In `test_feature_lane.py`, `test_issue_link_writes_filed_as_for_a_work_item_url`: a state whose `finding_issues[digest]["url"]` is `https://dev.azure.com/contoso/P/_workitems/edit/9` gives ` (filed as [AB#9](https://dev.azure.com/contoso/P/_workitems/edit/9))`. A GitHub issue URL still gives ` ([#5](url))`. The test-seam `http://127.0.0.1:…/_workitems/edit/9` gives `""`.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issues.py agentflow/tests/test_feature_lane.py -k "html_body or work_item_url or issue_link" --import-mode=prepend -q`
  Expected: FAIL (`html_body`/`WORK_ITEM_URL` are not defined).

- [x] **Step 3: Implement** `WORK_ITEM_URL` (the spec's regex, verbatim) and `html_body`. Write the `<li>` lines that `body()` writes, in the same order, each value `html.escape(_inline(...), quote=True)`. The pull request goes through `_inline` like every other value, never an `<a>`. The text gets `@` → `@`+`_ZWSP` as in `body()`, is cut at `TEXT_CAP`, and is escaped inside one `<pre>…</pre>`. The cut note follows in its own line. The marker is `<!-- agentflow-finding: {id(run_id)} {id(digest)} -->`, where `_marker_id(value: str) -> str` replaces each character outside `[A-Za-z0-9_.:-]` with `_`, collapses each run of `-` to one and strips `-` from both ends (an empty result is `_`). In `_issue_link`, try `ISSUE_URL` first, then `WORK_ITEM_URL` → `f" (filed as [AB#{m.group(1)}]({url}))"`, else `""`. Update its docstring.

- [x] **Step 4: Run the tests and see them pass** (the same command). Expected: PASS.

- [x] **Step 5: Lint and commit**
  Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
  ```bash
  git add agentflow/finding_issues.py agentflow/feature_lane.py agentflow/tests/test_finding_issues.py agentflow/tests/test_feature_lane.py
  git commit -m "Add the escaped HTML body and the work item link of a filed finding"
  ```

---

### Task 2: The tracker seam, GitHub's `file_finding` and the lane

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/tracker.py` (records and protocol, C1; keep the AST purity rule: `dataclass`, `Literal` and `Path` only)
- Modify: `agentflow/tracker_github.py:153` area (`finding_format`, `ref_prefix`, `file_finding`)
- Modify: `agentflow/finding_issue_lane.py` (the module docstring loses "GitHub"; `_file`; both summaries)
- Modify: `agentflow/state.py:965-967` (reducer `link`), `:1230` (add `"finding_link_failed": ("digest",)`)
- Test: `agentflow/tests/test_tracker.py`, `agentflow/tests/test_finding_issue_lane.py`, `agentflow/tests/test_state.py`, `agentflow/tests/test_host_seams.py`

**Interfaces:**
- Consumes: `finding_issues.html_body`, from Task 1.
- Produces (C1, exact):
  ```python
  FindingFormat = Literal["markdown", "html"]
  FindingLink = Literal["", "parent", "related", "none", "failed"]
  @dataclass(frozen=True)
  class Filing: title: str; body_file: Path; labels: tuple[str, ...]; parent: str = ""; pr_url: str = ""
  @dataclass(frozen=True)
  class Filed: number: int; url: str; link: FindingLink = ""; error: str = ""
  # Tracker gains: finding_format: FindingFormat; ref_prefix: Literal["#", "AB#"];
  #   def file_finding(self, repo: Path, filing: Filing) -> Filed  (docstring from C1); create_issue is removed from it
  ```
  Add `Filing`, `Filed`, `FindingFormat` and `FindingLink` to `__all__`.
- Produces: `GitHubTracker.file_finding(repo, filing) -> Filed`: `url = self.create_issue(repo, filing.title, filing.body_file, filing.labels)`, then `Filed(finding_issues.issue_number(url), url)`.
- Produces: the event fields `finding_issue_opened.link` and `finding_link_failed{digest, error}` (C8).

- [x] **Step 1: Write the failing tests**
  - `test_tracker.py::test_file_finding_wraps_create_issue`: with the fake `gh`, `TRACKER.file_finding(tmp_path, Filing("T", body, ("a",), parent="42", pr_url="https://x"))` returns `Filed(101, url)` with `link == ""`. The recorded argv equals what `create_issue(tmp_path, "T", body, ["a"])` records, so `parent` and `pr_url` never reach `gh`. Also `TRACKER.finding_format == "markdown"` and `TRACKER.ref_prefix == "#"`.
  - `test_tracker.py::test_file_finding_refuses_a_non_issue_url`: a `gh` that prints `https://example.com/x` raises `ValueError`.
  - `test_tracker.py::test_tracker_module_stays_pure`: the existing AST check passes after the change, so no new forbidden import.
  - `test_finding_issue_lane.py::test_finish_files_one_issue_per_queued_finding_and_links_it`: extend it so each `finding_issue_opened` has `link == ""` and no `finding_link_failed` event exists. The argv and the body file bytes are as before.
  - `test_finding_issue_lane.py::test_a_link_failure_is_an_event_not_a_stop`: monkeypatch `tracker.for_repo` to a stub with `finding_format = "html"`, `ref_prefix = "AB#"`, a no-op `create_label`, and a `file_finding` that records its `Filing` and returns `Filed(7, "https://dev.azure.com/c/P/_workitems/edit/7", "failed", "x" * 500)`. Run with `params.issue = "42"`. `advance` returns `"done"`. There is one `finding_link_failed` with `error == "x" * ERROR_CAP` after its `finding_issue_opened` (`link == "failed"`). The recorded `Filing.body_file` ends in `.html`, `parent == "42"`, `pr_url == run.state["pr_url"]`, and `labels == ("agentflow:review-finding", "severity:medium")`. The body file's text has `Source: AB#42`.
  - `test_finding_issue_lane.py::test_untracked_summary_names_no_host`: the inbox summary of a failed filing is `"1 finding(s) could not be filed as issues or work items."`, and the security-path summary ends `"they are not filed as issues or work items here."`.
  - `test_state.py::test_finding_issue_opened_link_defaults_for_an_old_event`: an event without `link` reduces to `"link": ""`, and one with `link: "parent"` reduces to `"parent"`. `finding_link_failed` without `digest` is refused like the other required-field cases in that file.
  - `test_host_seams.py`: assert that `finding_issue_lane.py` has no `"gh"` argv and imports no `ado_http`, `ado_auth`, `tracker_azure` or `tracker_github`, if the file does not already cover it.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_tracker.py agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_state.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
  Expected: FAIL (`Filing` is not defined; `link` is missing).

- [x] **Step 3: Implement** the records and protocol, GitHub's attributes and `file_finding`, and in the lane:
  - `host = tracker.for_repo(...)`, resolved once per `file_findings` call and passed into `_file`.
  - `source`: `f"{host.ref_prefix}{params['issue']}"` when `params.issue` is set, else `f"Backlog item {params['module']}"`, else `""`.
  - The body is `finding_issues.html_body` to `f"{digest}.html"` when `host.finding_format == "html"`, else `body` to `f"{digest}.md"`.
  - `Filing(title, path, tuple(labels), str(params["issue"]) if params.get("issue") else "", str(run.state.get("pr_url") or ""))`.
  - Emit `finding_issue_opened(..., link=filed.link)` with `issue=filed.number` and `url=filed.url`, then `finding_link_failed(digest=…, error=filed.error[:ERROR_CAP])` when `filed.link == "failed"`.
  - Both summaries use the spec's exact wording. The lane no longer calls `issue_number`.

  Leave `UnbuiltTracker.create_issue` and `NOT_YET_FINDINGS` in place until Task 4, because `validate` still refuses `issue` on Boards.

- [x] **Step 4: Run the tests and see them pass** (the same command). Expected: PASS.

- [x] **Step 5: Lint and commit**
  ```bash
  git add agentflow/tracker.py agentflow/tracker_github.py agentflow/finding_issue_lane.py agentflow/state.py agentflow/tests/test_tracker.py agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_state.py agentflow/tests/test_host_seams.py
  git commit -m "File findings through the host-neutral Tracker.file_finding seam"
  ```

---

### Task 3: `azure_boards.finding_type`, the `tag_lanes` default and `validate`

**Depends on:** none

**Files:**
- Modify: `agentflow/defaults/config.yaml:163-175` (the `azure_boards` block: `finding_type: Task` with a comment; `tag_lanes: {agentflow:review-finding: bug}`; the `autonomy.residual_findings` comment says "one issue or work item per finding")
- Modify: `agentflow/config.py:502-516` (`AzureBoardsPolicy.finding_type: str = "Task"`; the `tag_lanes` default factory `lambda: {"agentflow:review-finding": "bug"}`), `:1874-1895` (load `finding_type` with the other text keys: a value that is not a non-empty string loads `"Task"`), `:3995-3996` (call the new `self.boards_finding_type()` inside `if cfg.switches.azure_devops:`)
- Modify: `agentflow/config_edit.py:79-81` (`"azure_boards.finding_type"` in `_PROTECTED_KEYS`)
- Modify: `docs/agentflow-playbook.md` §14 (a line for `azure_boards.finding_type` beside the other `azure_boards.*` lines; the `autonomy.residual_findings` line says "one issue or work item per finding" and loses "GitHub"; the `azure_boards.tag_lanes` line names its default)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Produces: `AzureBoardsPolicy.finding_type: str`. `_Validator.boards_finding_type() -> None` reads `cfg.merged["azure_boards"]["finding_type"]` raw. When it is present and is not a non-empty `str`, or `boards_sync.type_problem(value)` is not None, it calls `self.error("azure_boards.finding_type", "must be a work item type name of 1 to 128 characters with no control character")`.

- [x] **Step 1: Write the failing tests**
  - `test_config.py::test_boards_finding_type_default_and_load`: a Boards pack loads `finding_type == "Task"`, the pack's `finding_type: Bug` loads `"Bug"`, and `finding_type: 3` loads `"Task"`.
  - `test_config.py::test_boards_finding_type_validate`: parametrize over A7's type grammar table, the same values `test_boards_sync.py` uses for `type_problem`. Add `""`, `3`, `"a\x07"` and `"x" * 129`, each giving exactly the spec's error once, and `"User Story"`, `"Tâche"` giving none. With `azure_devops.enabled: false`, there is no `finding_type` error for a bad value.
  - `test_config.py::test_boards_tag_lanes_default_maps_findings_to_bug`: the default policy's `tag_lanes == {"agentflow:review-finding": "bug"}`. A pack's `tag_lanes: {ops: feature}` gives both entries, and `tag_lanes: {agentflow:review-finding: null}` drops the engine's.
  - Change the existing test at `test_config.py:4236`: on a Boards tracker with `residual_findings: issue`, validate gives no `autonomy.residual_findings` error. Keep the `NOTE_NO_CARDS` assertion. The `NOT_YET_FINDINGS` import goes in Task 4, so for now only assert that the issue is absent.
  - `test_config_edit.py::test_finding_type_is_protected`: the Settings save of `azure_boards.finding_type` is refused as protected, the same way as the existing `azure_boards.types` case.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py -k "finding_type or tag_lanes or residual" --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement** the default, the load, `boards_finding_type`, the protected key and the §14 lines. In the same step, delete the `NOT_YET_FINDINGS` error branch at `config.py:3990-3991`: Boards with `issue` becomes valid now (D16). The constant goes in Task 4.

- [x] **Step 4: Run the tests and see them pass**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
  Expected: PASS. `test_invariants` finds the §14 line and the protected key.
  Run: `bin/agentflow validate` → `0 warnings`.

- [x] **Step 5: Lint and commit**
  ```bash
  git add agentflow/defaults/config.yaml agentflow/config.py agentflow/config_edit.py docs/agentflow-playbook.md agentflow/tests/test_config.py agentflow/tests/test_config_edit.py
  git commit -m "Add azure_boards.finding_type and route synced findings to the bug lane"
  ```

---

### Task 4: `AzureTracker.file_finding` on the fake server

**Depends on:** Task 2, Task 3

**Files:**
- Modify: `agentflow/tests/fake_ado.py` (`BoardsState`: the create route, `refuse_relation`, and a `created` list)
- Modify: `agentflow/tracker_azure.py` (`Item.area`, `_item`, `finding_format`, `ref_prefix`, `file_finding`; the `AzureTracker` docstring loses the `create_issue`/`NOT_YET_FINDINGS` sentence)
- Modify: `agentflow/integrations.py:71`, `:360-361` (remove `NOT_YET_FINDINGS` and `UnbuiltTracker.create_issue`)
- Test: `agentflow/tests/test_tracker_azure.py`, `agentflow/tests/test_fake_ado.py`, `agentflow/tests/test_integrations.py` (`:103` and `:136` assertions removed), `agentflow/tests/test_config.py` (drop the `NOT_YET_FINDINGS` import)

**Interfaces:**
- Consumes: `tracker.Filing`/`Filed` (Task 2) and `AzureBoardsPolicy.finding_type` (Task 3). Also, as named in the spec's "needs": `_call`, `read_item`, `patch_item`, `web_url`, `_item`, `_clean`, `_LINE_MAX`, `_tag`, `_number`, `_cut`, `_LINK_URL`, `ado_http.base_url`, `boards_sync.path_problem`, `boards_sync.fold`.
- Produces: `Item.area: str = ""` (the last field). `AzureTracker.finding_format = "html"`, `AzureTracker.ref_prefix = "AB#"`, and `AzureTracker.file_finding(repo: Path, filing: Filing) -> Filed`. `repo` is unused.
- Produces (fake): `BoardsState.refuse_relation(rel: str, status: int = 400, times: int = 1)`. It answers the next `times` item `PATCH`es whose `/relations/-` op has that `rel` with `status`. `POST wit/workitems/$<type>` records `(type, ops)` in `BoardsState.created`, adds the item under the next free number from 1000 up (at `rev` 1, the fields from the `add /fields/*` ops plus `System.WorkItemType` and `System.State` `New`, and the relations from `add /relations/-`), and answers `_reply_for(number)`. `BoardsState.fail("POST", "wit/workitems/$", status)` scripts a failure. `create_reply: Callable[[dict], object] | None` lets a test replace the reply, for example an `id` that is `"7"` or `True`.

- [x] **Step 1: Write the failing tests** in `test_tracker_azure.py`. Use the module's existing rig with work item 42 (`User Story`, `System.AreaPath: "P\\Team A"`), `finding_type` default `Task`, and a body file whose text is `"<ul><li>x</li></ul>"`. Each test asserts the spec section 3 values:
  - `test_file_finding_with_a_parent`: returns `Filed(1000, web_url("1000"), "parent", "")`. The create request's raw path ends with `/wit/workitems/%24Task` (read from `ado.requests`). The create ops are `add` ops for `/fields/System.Title`, `/fields/System.Description` (the file text), `/fields/System.Tags` (`"agentflow:review-finding; severity:medium"`) and `/fields/System.AreaPath` (`"P\\Team A"`), plus `/relations/-` `{"rel": "Hyperlink", "url": pr_url}`. No op path contains `Iteration`, `Severity`, `Priority` or `ReproSteps`. The one link `PATCH` targets 1000 (never 42) with ops `[test /rev 1, add /relations/- {"rel": "System.LinkTypes.Hierarchy-Reverse", "url": f"{base_url}_apis/wit/workItems/42"}]`. `BoardsState.patches` has no entry for 42.
  - `test_file_finding_with_an_epic_parent_is_related`: the parent has kind `"epic"` (lower case, while `epic_types` holds `Epic`), so there is one `Related` write and `link == "related"`.
  - `test_file_finding_refused_parent_falls_back_to_related`: `refuse_relation("System.LinkTypes.Hierarchy-Reverse")` gives a `Related` write after it and `link == "related"`.
  - `test_file_finding_both_refused_is_failed`: refusing both gives `link == "failed"`, a non-empty `error`, and `number == 1000`.
  - `test_file_finding_network_error_on_the_parent_link_is_failed`: `fail("PATCH", "wit/workitems/1000", 503)` gives `link == "failed"` and no `Related` write.
  - `test_file_finding_conflict_is_reread_once`: `before_patch` bumps 1000's rev once, so the second write succeeds and `link == "parent"`.
  - `test_file_finding_unreadable_parent`: parent `"77"` (not on the fake) gives an item created with no AreaPath from the parent, no link write, and `link == "failed"`.
  - `test_file_finding_parent_not_a_number`: parent `"AB#42"` sends no GET for it, makes no link write, and gives `link == "failed"` and `error == str(AdoError("refused"))`, with the item still created.
  - `test_file_finding_no_parent`: gives `link == "none"` and no link write. The pack's `area_path: "P\\Pack"` is sent. With no pack area, there is no AreaPath op.
  - `test_file_finding_parent_area_that_fails_path_problem`: a parent area holding a control character, or one past `path_problem`'s limit, sends the pack's `area_path`.
  - `test_file_finding_failed_create_raises`: `fail("POST", "wit/workitems/$", 500)` raises `AdoError`. A `create_reply` with `id` `"7"` or `True` raises `ValueError`, and an id of `2**31` raises `AdoError("refused")`.
  - `test_file_finding_no_pr_url_no_hyperlink`: with `pr_url=""` or `"javascript:x"`, no `/relations/-` op is in the create.
  - `test_file_finding_spaced_type`: `finding_type: "User Story"` gives a raw path ending `/workitems/%24User%20Story`, and the created item's type is `User Story`.
  - `test_item_reads_area`: `read_item("42").area == "P\\Team A"`, and an item without the field reads `""`.
  - `test_no_sentinel_leaks`: after a filing, `fake_ado.leaks` over `tmp_path`, `XDG_STATE_HOME` and the recorded request bodies finds no token.
  - Remove `test_tracker_azure.py:~400-407`, which checks `create_issue` raising `NOT_YET_FINDINGS`, and the matching tests at `test_integrations.py:103` and `:136`. Add `test_integrations.py::test_unbuilt_tracker_has_no_create_issue`: `not hasattr(integrations.UnbuiltTracker, "create_issue")` and `not hasattr(integrations, "NOT_YET_FINDINGS")`.
  - `test_fake_ado.py`: the create route records `(type, ops)` and answers a new id, and `refuse_relation` answers its status once.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_tracker_azure.py agentflow/tests/test_fake_ado.py agentflow/tests/test_integrations.py agentflow/tests/test_config.py --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement** the fake routes, then `file_finding` exactly as spec section 3, steps 1–4.
  - The parent's area is used only when `area and boards_sync.path_problem(area) is None`. Otherwise use `self._policy().area_path` when not `""`.
  - Epic is decided by `boards_sync.fold(parent.kind) in {boards_sync.fold(k) for k in self._policy().epic_types}`.
  - Write a private `_relate(number: str, rel: str, url: str) -> None` for the one-re-read-on-`conflict` pattern of `link_pr`: `read_item` of the new item, `patch_item` with its `rev`.
  - The description is `_cut(text)`, where the text is read with `open(..., encoding="utf-8", errors="replace").read(COMMENT_MAX * 4)` as `comment` does.
  - Catch `AdoError` and `ValueError` only around the parent read and the link writes. The create raises.

  Remove `NOT_YET_FINDINGS` and `UnbuiltTracker.create_issue`.

- [x] **Step 4: Run the tests and see them pass** (the same command, plus `agentflow/tests/test_host_seams.py`). Expected: PASS.

- [x] **Step 5: Lint and commit**
  ```bash
  git add agentflow/tracker_azure.py agentflow/integrations.py agentflow/tests/fake_ado.py agentflow/tests/test_tracker_azure.py agentflow/tests/test_fake_ado.py agentflow/tests/test_integrations.py agentflow/tests/test_config.py
  git commit -m "File review findings as Azure Boards work items linked to their parent"
  ```

---

### Task 5: The `ado finding type` doctor row

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/doctor.py:465` (the caller), `:611-676` (`_ado_boards_row`)
- Test: `agentflow/tests/test_doctor.py`

**Interfaces:**
- Produces: `_ado_boards_row(cfg, conn, token, repo) -> tuple[Check, list[str] | None]`, whose second value is the type names read (`None` when the `workitemtypes` read failed or was never made). `_FINDING_TYPE_NAME = "ado finding type"`. `_ado_finding_type_row(cfg: Config, names: list[str] | None) -> Check | None` returns None unless `cfg.hosts.tracker == "azure_boards"`, Azure DevOps is on, `cfg.autonomy.get("residual_findings") == "issue"` and `names is not None`. It returns `Check(_FINDING_TYPE_NAME, "ok", f"type '{t}' exists")` when `boards_sync.fold(finding_type)` is in the folded names, else `Check(_FINDING_TYPE_NAME, "warn", f"project {shown} has no work item type '{t}'", "findings would stop as finding_untracked: add the type or set azure_boards.finding_type")`. Each value goes through `ci_evidence._text`.

- [x] **Step 1: Write the failing tests** in `test_doctor.py`, next to the existing `ado boards` cases:
  - `test_ado_finding_type_ok`: the fake types include `Task` (add it to `BoardsState.states` in the test), so the row is `ok`.
  - `test_ado_finding_type_warns_when_missing`: `finding_type: Chore` gives `warn` with the exact fix text above.
  - `test_ado_finding_type_absent`: no row with `residual_findings: carry`, with a GitHub tracker, with Azure DevOps off, or when the `workitemtypes` read fails. In the last case the `ado boards` row is the one failure.
  - `test_ado_finding_type_reads_types_once`: exactly one `GET …/wit/workitemtypes` request in `ado.requests`.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py -k "ado_finding_type or ado_boards" --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement** the tuple return (every early `return Check(...)` before the read returns `(check, None)`; after the read, `(check, found)`), the new row, and the caller at `:465`, which appends the finding row after the Boards row when it is not None.

- [x] **Step 4: Run the tests and see them pass** (the same command, without `-k`). Expected: PASS.

- [x] **Step 5: Lint and commit**
  ```bash
  git add agentflow/doctor.py agentflow/tests/test_doctor.py
  git commit -m "Warn in doctor when the finding work item type is missing"
  ```

---

### Task 6: The Boards findings run, end to end

**Depends on:** Task 4

**Files:**
- Create: `agentflow/tests/test_finding_boards_run.py`
- Test: that file, plus `agentflow/tests/test_finding_issue_lane.py` (GitHub parity, unchanged)

**Interfaces:**
- Consumes: `test_azure_boards_run.boards_repo`, `boards_ship` and `kinds`; `test_finding_issue_lane.queue`, `MEDIUM` and `HIGH`; `test_azure_repos_run.assert_no_leaks`; `BoardsState.created` and `refuse_relation` (Task 4).

- [x] **Step 1: Write the tests.** Each one uses `boards_repo(flow_repo, ado, monkeypatch, patch={"autonomy": {"residual_findings": "issue"}})` and `boards_ship(flow, {"issue": "42", ...}, on_start=lambda run: queue(run, MEDIUM, HIGH))`, which starts with `--issue 42`. If the findings have to be queued after `review` instead, queue them in the review act of `script(...)`, as `test_finding_issue_lane` does through `begin_finish`.
  1. `test_boards_findings_are_filed_parented_and_linked`: two `created` entries of type `Task`, each with the `Hyperlink` to `run.state["pr_url"]` and a `Hierarchy-Reverse` write to 42. `finding_issue_opened` has `link == "parent"`. Under the seam, `web_url` is `http://127.0.0.1:…`, which `WORK_ITEM_URL` refuses (spec §4). So this test monkeypatches `tracker_azure.AzureTracker.web_url` to return `f"https://dev.azure.com/contoso/P/_workitems/edit/{number}"`; the requests still go to the seam. `pr.md`'s "Findings left open" then has ` (filed as [AB#1000](https://dev.azure.com/contoso/P/_workitems/edit/1000))` and the same line for 1001. A second test, `test_boards_seam_url_is_never_linked`, runs without the patch and checks that `pr.md` has no `filed as` and no `127.0.0.1`. With `ci.auto_merge: [feature]`, the merge is skipped with `findings_filed`.
  2. `test_boards_failed_create_stops_retry_and_approve`: `fail("POST", "wit/workitems/$", 500)` once gives a stop of kind `finding_untracked`. `run_control.retry` files only the unfiled finding (`len(created) == 2` in total). In a second run, `approve` waives it with no new create.
  3. `test_boards_refused_parent_link_goes_on`: `refuse_relation("System.LinkTypes.Hierarchy-Reverse", times=2)` gives `link == "related"` and the run is `done`. Refusing both gives one `finding_link_failed` per finding and the run is `done`.
  4. `test_boards_security_or_vuln_run_files_nothing`: with `overlays.security_path` patched to True, nothing is created and the stop is `finding_untracked` with the security summary.
  5. After each test, `assert_no_leaks` covers the run dir (with `finding-issues/*.html`), the state dir and the recorded argv/env.

- [x] **Step 2: Run the tests.** They should pass on top of Task 4. If one fails, the defect is in Task 2–4 code: fix it there, not in the test.
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_boards_run.py agentflow/tests/test_finding_issue_lane.py --import-mode=prepend -q`
  Expected: PASS.

- [x] **Step 3: Lint and commit**
  ```bash
  git add agentflow/tests/test_finding_boards_run.py
  git commit -m "Test filing findings on Azure Boards end to end"
  ```

---

### Task 7: The host line of `--all` and `/api/info`'s `hosts`

**Depends on:** none

**Files:**
- Modify: `agentflow/repo_context.py` (add `HOST_LABELS` and `host_line` near `parked_line`, `:293`)
- Modify: `agentflow/flow.py:1752-1767` (`_run_all`)
- Modify: `agentflow/dashboard.py:1141-1152` (`/api/info`)
- Test: `agentflow/tests/test_repo_context.py`, `agentflow/tests/test_workspace_cli.py`, `agentflow/tests/test_workspace_view.py`

**Interfaces:**
- Produces (C6): `HOST_LABELS: Mapping[str, str] = MappingProxyType({"github": "GitHub", "azure_repos": "Azure Repos", "azure_boards": "Azure Boards"})`. `host_line(hosts: integrations.Hosts, parked: str | None) -> str` returns `"host: " + forge_label`, plus `" · " + tracker_label` when that differs from the forge label, plus `f" (parked: {parked})"` when `parked`. A missing label prints the raw value.
- Produces (C7): `/api/info` → `"hosts": {"forge": cfg.hosts.forge, "tracker": cfg.hosts.tracker}` or `None`.
- Produces: `flow._host_line(path: Path) -> str | None`. It loads `load_config(pack.pack_config(path))` and returns `host_line(cfg.hosts, parked_line(cfg, path))`, or None on any `Exception`.

- [x] **Step 1: Write the failing tests**
  - `test_repo_context.py::test_host_line`: `Hosts("github", "github")` gives `"host: GitHub"`. `("github", "azure_boards")` gives `"host: GitHub · Azure Boards"`. `("azure_repos", "azure_boards")` with parked `"needs Azure DevOps (off)"` gives `"host: Azure Repos · Azure Boards (parked: needs Azure DevOps (off))"`.
  - `test_workspace_cli.py::test_all_prints_the_host_line_under_each_header`: the line directly after each live `== … ==` header is `host: GitHub` (the `ws` fixture repos have GitHub origins). A not-set-up repository keeps only its "not set up" line. A broken pack prints no host line, and its error as before. `status` without `--all` prints no `host:` line.
  - `test_workspace_view.py::test_api_info_carries_hosts`: on both `/api/info` and `/api/repos/<id>/info`, `hosts == {"forge": "github", "tracker": "github"}`. A served start with no config gives `hosts is None`. Every other key is unchanged.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_repo_context.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_workspace_view.py --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement.** In `_run_all`, after `os.chdir(repo.path)` and before `args.func(...)`, print `printable(line)` when `_host_line(repo.path)` gives one, inside the existing `try`.

- [x] **Step 4: Run the tests and see them pass** (the same command). Expected: PASS.

- [x] **Step 5: Lint and commit**
  ```bash
  git add agentflow/repo_context.py agentflow/flow.py agentflow/dashboard.py agentflow/tests/test_repo_context.py agentflow/tests/test_workspace_cli.py agentflow/tests/test_workspace_view.py
  git commit -m "Print each repository's host under --all and serve it in /api/info"
  ```

---

### Task 8: Host badges in the picker, the Board header and the run page

**Depends on:** Task 7

**Files:**
- Modify: `agentflow/dashboard_ui/repos.js` (`HOST_LABELS`, `hostBadges`, `hostBadgeNodes`; `chipModel` rows gain `hosts`; `repoOptionNode` draws them after the name and before the parked note; the repository switch near `:215-228`, which ends in `renderAllChips(); boardRefresh();`, also calls `loadInfo()`)
- Modify: `agentflow/dashboard_ui/main.js:227-244` (`loadInfo` sets `ui.hosts` and calls `showHostBadges(ui.hosts)`)
- Modify: `agentflow/dashboard.html:609` (the first child of `#board-view`: `<div id="board-hosts" class="host-badges" aria-label="Hosts" hidden></div>`, plus a `.host-badges` / `.badge.host` style next to the existing badge styles)
- Modify: `agentflow/dashboard_ui/board.js` (`showHostBadges(hosts)`; the Boards item card at `:322-333` draws its label as a link)
- Modify: `agentflow/dashboard_ui/run.js:253` (`runHeadNodes(detail)` appends `hostBadgeNodes(ui.hosts)` into its `run-title` element)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: `/api/info`'s `hosts` and `repo_context.HOST_LABELS` (Task 7).
- Produces (C9):
  - `const HOST_LABELS = { github: "GitHub", azure_repos: "Azure Repos", azure_boards: "Azure Boards" }`.
  - `hostBadges(hosts) -> string[]`: `[]` for null or a non-object; the forge label if known; the tracker label if known and different from the forge label.
  - `hostBadgeNodes(hosts) -> Node[]`: `el("span", { class: "badge host", text })` each.
  - `showHostBadges(hosts)`: replaces `#board-hosts`' children with them and hides it when there are none.
  - `boardsLink(item) -> string | null`: `item.url` when the item is a Boards card (`"epic" in item`) and `String(item.url).startsWith("https://")`, else null.

- [x] **Step 1: Write the failing tests** in `test_dashboard_js.py`, through the `js([...], expr, args)` loader:
  - `test_host_badges`: `{forge: "github", tracker: "github"}` gives `["GitHub"]`. `github`/`azure_boards` gives `["GitHub", "Azure Boards"]`. `azure_repos`/`azure_boards` gives `["Azure Repos", "Azure Boards"]`. `{forge: "gitlab"}`, `null`, `"x"` and `{}` give `[]`.
  - `test_host_labels_equal_the_python_table`: `js(["repos.js"], "HOST_LABELS", None) == dict(repo_context.HOST_LABELS)`.
  - `test_chip_rows_carry_hosts_and_parked`: a view with one GitHub row and one parked Azure row gives `hosts` `["GitHub"]` and `["Azure Repos", "Azure Boards"]`. `parked` is `"needs Azure DevOps (off)"` on the second row, and the other keys are unchanged. `repoOptionNode` draws the host spans with `text` only, before the parked note.
  - `test_run_head_draws_host_badges`: with `ui.hosts = {forge: "azure_repos", tracker: "azure_boards"}`, `runHeadNodes(detail)` holds two `span.badge.host` nodes with those texts.
  - `test_host_badges_follow_the_picked_repository`: stub `api` to answer `/api/info` with different `hosts` per repository. After a switch from repository `a` to `b`, `ui.hosts` equals b's.
  - `test_boards_card_label_links_only_https`: `boardsLink` returns the URL for `{epic: false, url: "https://dev.azure.com/c/P/_workitems/edit/4"}`, and null for `http://127.0.0.1/…`, `javascript:x` and a GitHub issue card (no `epic` key). The drawn label node is an `a` with `target: "_blank"` and `rel: "noopener noreferrer"`, and its `onclick` calls `stopPropagation` on the event it gets.
  - The existing `innerHTML` scan passes over the changed files.

- [x] **Step 2: Run the tests and see them fail**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py -k "host or chip or run_head or boards_card" --import-mode=prepend -q`
  Expected: FAIL.

- [x] **Step 3: Implement** the functions above. Build the card label link with `linkNode(url, item.label)` and add a click handler that stops propagation, keeping the title class.

- [x] **Step 4: Run the tests and see them pass**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard_js.py --import-mode=prepend -q`
  Expected: PASS.

- [x] **Step 5: Lint and commit**
  ```bash
  git add agentflow/dashboard_ui/repos.js agentflow/dashboard_ui/main.js agentflow/dashboard_ui/board.js agentflow/dashboard_ui/run.js agentflow/dashboard.html agentflow/tests/test_dashboard_js.py
  git commit -m "Show each repository's forge and tracker as badges on the dashboard"
  ```

---

### Task 9: A mixed workspace under each switch combination

**Depends on:** Task 7

**Files:**
- Create: `agentflow/tests/test_mixed_workspace.py`

**Interfaces:**
- Consumes: `test_workspace_cli.make_repo`, `write_user_file`, `cli` and `served`; `azure_fixture.setup`; `fake_ado.FakeAdo` and `env`; the fake `gh` log; `repo_context.host_line` (Task 7).

- [x] **Step 1: Write the tests.** There are two repositories under one workspace root. `gh-repo` has origin `https://github.com/acme/gh-repo.git`. `az-repo` has origin `https://dev.azure.com/contoso/P/_git/az-repo`, `tracker.kind: azure_boards`, and a connection to the fake. The switches are set in the user file.
  - `test_both_on`: `status --all` and `doctor --all` print `host: GitHub` under gh-repo's header and `host: Azure Repos · Azure Boards` under az-repo's. `/api/repos` rows have those `hosts`, and `parked` is null.
  - `test_github_only`: az-repo's line is `host: Azure Repos · Azure Boards (parked: …)`, its picker row's `parked` holds `Azure DevOps (off)`, and `ado.requests == []`.
  - `test_azure_only`: the reverse, and the fake `gh` call log is empty.
  - `test_both_off`: `validate` is refused, as A2's test does.
  - `test_single_repository_status_unchanged`: `status` in gh-repo without `--all` prints exactly what it did before. Compare with the output captured with the workspace unset.

- [x] **Step 2: Run the tests.** Expected: PASS on top of Task 7. If one fails, fix the code from Task 7.
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_mixed_workspace.py --import-mode=prepend -q`

- [x] **Step 3: Lint and commit**
  ```bash
  git add agentflow/tests/test_mixed_workspace.py
  git commit -m "Test a mixed GitHub and Azure DevOps workspace under each switch"
  ```

---

### Task 10: Playbook §19, docs, changelog and version 3.70

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9

**Files:**
- Modify: `docs/agentflow-playbook.md`: a new `## 19. Azure DevOps` after §18 with the eleven parts of spec section 9, in its order and with its facts (part 8 states D17's Description-only rule and recommends `Task`; part 11 points to §12's two Azure subsections, which stay). One paragraph in §8 "Review findings filed as issues" points to §19. §14 needs no other line: every key the A2–A7 changelog entries name (`github.enabled`, `azure_devops.enabled`, `azure_devops.connections` with `git_auth`, `forge.host`, `tracker.kind`, `backlog.claim_ref`, and `azure_boards.project`, `in_progress_tag`, `epic_types`, `state_on_start`, `complete_on_merge`, `area_path`, `team`, `iteration`, `types`, `sync_tag`, `type_lanes`, `tag_lanes`) already has one, and Task 3 added `finding_type`.
- Modify: `docs/feature-map.md`: the residual findings entry covers Boards, a new "Host badges" entry (picker, Board header, run page; code `repos.js`, `board.js`, `run.js`, `dashboard.py`), and the `--all` entry mentions the `host:` line.
- Modify: `CLAUDE.md` and `ARCHITECTURES.md`: the A8 sentences (`Tracker.file_finding`/`Filing`/`Filed`, `finding_format`/`ref_prefix`, `AzureTracker.file_finding`'s create-then-link, `finding_link_failed`, `HOST_LABELS`/`host_line`, `/api/info` `hosts`, the badges, §19). Remove the CLAUDE.md wording that says filing opens "one GitHub issue each".
- Modify: `docs/specs/agentflow-azure-devops-proposal.md`: Rollout row A8 "(shipped, 3.70)".
- Modify: `CHANGELOG.md`: under `## [Unreleased]`, `Added` (findings as Boards work items, `azure_boards.finding_type`, the `ado finding type` doctor row, host badges, the `host:` line of `--all`, `/api/info` `hosts`, playbook §19) and `Changed` (the Boards `tag_lanes` default, `residual_findings: issue` no longer refused on Boards, the `finding_untracked` summary wording). Then rename it `## [3.70] - <today>` and open a fresh empty `## [Unreleased]`.
- Modify: `pyproject.toml` and `agentflow/pack.py` (`ENGINE_VERSION`) to `3.70`, or past `main`'s version.
- Test: `agentflow/tests/test_packaging.py`, `test_feature_map.py`, `test_invariants.py`, `test_portability.py`

- [ ] **Step 1: Write the docs and the version bump** listed above.
- [ ] **Step 2: Run the doc and packaging checks**
  Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_feature_map.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py --import-mode=prepend -q`
  Expected: PASS.
  Run: `bin/agentflow validate` → `0 warnings`. Run: `uvx ruff@0.17.4 check .` → `All checks passed!`
- [ ] **Step 3: Commit**
  ```bash
  git add docs/agentflow-playbook.md docs/feature-map.md CLAUDE.md ARCHITECTURES.md docs/specs/agentflow-azure-devops-proposal.md CHANGELOG.md pyproject.toml agentflow/pack.py
  git commit -m "Add playbook chapter 19 on Azure DevOps and release 3.70"
  ```

---

## Spec coverage

| Spec | Task |
|---|---|
| §1 seam, lane, events, summaries | 2 |
| §2 HTML body, tags, area, type | 1, 4 |
| §3 create and link | 4 |
| §4 PR body link | 1 |
| §5 `finding_type`, validate, `tag_lanes`, D16 | 3, 4 |
| §6 doctor | 5 |
| §7 badges, `/api/info`, AB#N link | 7, 8 |
| §8 `--all` host line | 7, 9 |
| §9 playbook §19, §8, §14 | 3, 10 |
| §10 seams, state, docs, changelog, version | 2, 10 |
| Testing: findings lane acceptance (1)–(4), secrets | 6 |
| Testing: mixed workspace | 9 |
