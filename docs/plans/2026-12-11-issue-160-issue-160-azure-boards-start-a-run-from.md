# Azure Boards: start a run from a work item, claim it and show progress on it (A6) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow run <lane> --issue N` (alias `--work-item N`) on an `azure_boards` tracker reads work item N, claims it on
the item (tag plus state move under a `test /rev` patch), keeps one progress comment current at every phase, links the PR,
completes the item on an Azure Repos auto-merge when allowed, and releases the claim at the run's end or its PR's merge.

**Architecture:** Two new actor modules over A2's `ado_http`: `tracker_azure.py` (the `Tracker` for Boards plus the item
primitives: read, revision-tested patch, tags, state move, comments) and `claims_boards.py` (the claim on a work item:
take, confirm, release, release by hand, and the pure progress-comment text and parser). `claim_sync` chooses the claim's
place per start (`Place`) and dispatches each existing hook on the row's `where`; git claims are untouched. `ado_html.py`
is a pure HTML-to-text reader for work item text and comments.

**Tech Stack:** Python 3.12 stdlib + PyYAML (engine); pytest, `fake_ado.FakeAdo`, `fake_agent.py` (tests).

**Spec:** `docs/specs/agentflow-issue-160.md` (sections 1–12, contracts C1–C10, decisions D1–D16). Read it with the plan.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`; no third-party import (`html.parser`, `html`, `re`, `unicodedata` only).
- Every Azure call goes through `ado_http.request`; only the calls of spec C9 are made; api-version `7.1`, and
  `7.1-preview.4` (`ado_http.COMMENTS_API_VERSION`) for the three comments calls only.
- Every work item write is one JSON Patch whose first op is `{"op": "test", "path": "/rev", "value": <rev>}`. Never write
  `System.AssignedTo`. Never post a second progress comment while the recorded one exists.
- Nothing parsed from Azure (work item text, a comment, a display name, a URL) becomes a path, argv element, URL the
  engine follows, WIQL or a query value. Work item text is untrusted data, capped, and marked with `intake.DATA_NOTE`.
- No email address is ever shown: a display name containing `@` becomes `agentflow user`; names are cut to 100 printable
  characters. No message carries a token, an email or a reply body; `error`/`why` texts pass `ado_http.redact` and
  `claim_sync._cut` (300 characters).
- GitHub unchanged: a git claim's events carry no `where` key and stay byte-identical; no `gh` argv changes;
  `agentflow/tests/fixtures/explain/*.txt` byte-identical.
- A tracker failure is an event, never a stop, except a refused start and `claim_lost`.
- `tracker_azure.py` and `claims_boards.py` import no GitHub module and run no `gh`; they join
  `AZURE_CLIENT_IMPORTERS` in `test_host_seams.py`.
- New config keys are exactly the four of spec §11, each a `_PROTECTED_KEYS` entry (D15), with `validate` checks only
  when the tracker is `azure_boards`, a `test_config_edit.py` case and a playbook §14 line.
- Version `3.68` in `pyproject.toml` and `pack.ENGINE_VERSION` (or past `main`), one `CHANGELOG.md` `Added` line.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` after every task.
- Security overlay: `intake.py` is on `overlays.security.when_paths`; Tasks 1, 4, 5, 6, 7 and 12 read hostile input.
  Review them with `security-and-hardening` and the `security-auditor` agent.

Commit steps: inside an agentflow run the runner makes each task's commit with the message given; an agent never
runs `git commit`. Only an interactive session runs the command shown.

Test command prefix used below: `uv run --no-project --with pyyaml --with pytest pytest` … `--import-mode=prepend -q`
(written `PYTEST <files>`).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/ado_html.py` (new, pure) | work item HTML → plain text, capped | `TEXT_MAX`, `HTML_MAX`, `to_text(html, limit=TEXT_MAX) -> str` | `tracker_azure`, `claims_boards` |
| `agentflow/tracker_azure.py` (new, actor) | the Boards `Tracker`; item read, revision-tested patch, tags op, state move, comments, display name, web URL | spec C2 (`for_config`, `Item`, `Move`, `AzureTracker`) | `tracker.for_repo` (lazily), `claims_boards`, `issue_status` (via `tracker.for_repo`) |
| `agentflow/claims_boards.py` (new, actor + pure helpers) | the claim on a work item; progress comment text and parser | spec C3 plus `pr_ref`, `final_line`, `position` (below) | `claim_sync`, `backlog` |
| `agentflow/claim_sync.py` | `place` replaces `target`; each hook dispatches on the row's `where` | spec C4 | `pipeline`, `ci_lane`, `backlog`, `integrations_run`, `run_control` (unchanged call sites) |
| `agentflow/ado_http.py` | `patch=` and `api_version=` on `request` | spec C6 | — |
| `agentflow/config.py` | `AzureBoardsPolicy`, `Config.azure_boards`, `validate` of the four keys | below | everything that reads `cfg.azure_boards` |
| `agentflow/integrations_run.py` | `boards_project`, `azure_off`, the owed `boards_claim_release`, `reason_for` for `AdoError` | below | `tracker_azure`, `claim_sync`, `intake` |
| `agentflow/integrations.py` | `not_yet`/`NOT_YET_ISSUE` removed; `UnbuiltTracker` keeps `issue_state`, `issue_status_facts`, `open_issues`, `create_issue` | — | `tracker_azure` (base class) |
| `agentflow/state.py` | spec C7 reducers and `REQUIRED` rows | — | — |
| `agentflow/tests/fake_ado.py` | `BoardsState`: work items, revision test, type states, comments, connectionData's display name, scripted failures, a race hook | below | Boards tests |

New internal names this plan fixes (not public routes or models; all spec-consistent):

```python
# config.py
@dataclass(frozen=True)
class AzureBoardsPolicy:
    in_progress_tag: str = "agentflow:in-progress"
    epic_types: tuple[str, ...] = ("Epic", "Feature")
    state_on_start: str = ""
    complete_on_merge: bool = True
# Config.azure_boards: AzureBoardsPolicy = field(default_factory=AzureBoardsPolicy)

# integrations_run.py
def boards_project(repo: Path, cfg: Config) -> str: ...       # origin's project on an azure_repos forge, else azure_boards.project; "" unknown
def azure_off(cfg: Config, run: Run | None = None) -> bool: ...  # tracker (run's recorded pair, else cfg's) is azure_boards and the azure_devops switch is off

# claims_boards.py (pure, never raise)
def pr_ref(url: object, forge_name: str) -> str | None: ...   # "!N" on azure_repos (from ".../pullrequest/N"), the URL on github, else None
def final_line(reason: str, pr: str | None) -> str: ...       # section 8's final line for a claim_released reason
def position(cfg, phase: str) -> tuple[int, int] | None: ...  # 1-based index in cfg.phases and the count

# auto_merge.py (pure)
def transition(tracker: str, complete_on_merge: bool, work_item: str | None, epic: bool) -> bool: ...  # D11
```

## Review Focus

1. **Tag spelled differently** (`AgentFlow:In-Progress`, extra spaces, NFC variants) on the item: it counts as the claim
   (start refused), and `tags_op` never adds a duplicate. Tests: Task 4 `test_tags_op_case_folds`, Task 7
   `test_take_refuses_tag_in_other_case`.
2. **Malformed Azure replies** (`fields` not an object, `System.Rev` a bool or string, 201 relations, a comment id
   `"12a"`): `AdoError("refused")`, never a crash or a wrong patch. Task 4 `test_read_item_refuses_odd_replies`.
3. **Deleted or forged comments in the newest 20**: an `isDeleted: true` progress comment never counts; a comment whose
   last lines hold a run id with `/`, `..` or markup reads as no progress. Task 6 `test_newest_progress_skips_deleted`.
4. **A person re-tags the item after `claim_lost`** and the stop is approved: the re-claim stops again naming
   `unknown owner`, never takes over. Task 9 `test_reclaim_after_lost_refused_when_tagged_by_hand`.
5. **The pack renames `in_progress_tag` mid-run**: the release removes the tag recorded at the claim (D12), and the new
   name is never removed. Task 9 `test_release_removes_recorded_tag_after_rename`.

---

### Task 1: `ado_html.to_text`

**Files:**
- Create: `agentflow/ado_html.py`
- Test: `agentflow/tests/test_ado_html.py`

**Interfaces:**
- Consumes: none.
- Produces: `TEXT_MAX = 16_000`, `HTML_MAX = 1_048_576`, `CUT_LINE = "(cut)"`, `to_text(html: object, limit: int = TEXT_MAX) -> str`.

- [x] **Step 1: Write the failing tests** (table-driven where possible)

```python
def test_blocks_become_lines():
    assert to_text("<p>a</p><div>b</div>c<br>d<h2>e</h2><table><tr><td>f</td></tr></table>") == "a\nb\nc\nd\ne\nf"
def test_list_items_get_dashes():
    assert to_text("<ul><li>one</li><li>two</li></ul>") == "- one\n- two"
def test_entities_decoded():  # &nbsp; is U+00A0, then whitespace runs inside a line collapse to one space
    assert to_text("a &amp; b &lt;c&gt; &#39;d&#39; &nbsp;e") == "a & b <c> 'd' e"
def test_script_style_comment_dropped_with_content():
    assert to_text("x<script>alert(1)</script><style>p{}</style><!-- hidden -->y") == "xy"
def test_attributes_and_urls_never_kept():
    out = to_text('<a href="https://evil.example/x">link</a><img src="file:///etc/passwd" alt="pic">')
    assert out == "link" and "evil" not in out and "passwd" not in out
def test_blank_lines_collapse():
    assert to_text("<p>a</p><p></p><p></p><p>b</p>") == "a\n\nb"
def test_unclosed_and_nested_markup():
    assert to_text("<div><p>a<b>b<i>c") == "abc"
def test_output_cut_with_fixed_line():
    out = to_text("x" * 20_000)
    assert len(out) <= TEXT_MAX + len("\n(cut)") and out.endswith("\n(cut)")
def test_input_capped_before_parsing():
    out = to_text("<p>" + "y" * (HTML_MAX + 10), limit=HTML_MAX * 2)
    assert out.count("y") <= HTML_MAX
def test_non_str_is_empty():
    for value in (None, 3, b"<p>x</p>", ["<p>"], {"a": 1}):
        assert to_text(value) == ""
def test_deep_nesting_bomb_never_raises():  # no recursion: a counter, never a stack per tag
    out = to_text("<div>" * 200_000 + "z")
    assert isinstance(out, str) and out.endswith("z") and len(out) <= TEXT_MAX + len("\n(cut)")
```

(`<p>` and `<div>` each start a new line, so `"<div><p>a<b>b<i>c"` is the one line `abc`: leading blank lines are stripped.)

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_ado_html.py` → FAIL (`ModuleNotFoundError: agentflow.ado_html`).

- [x] **Step 3: Implement `to_text` in `agentflow/ado_html.py`**

An `html.parser.HTMLParser` subclass with `convert_charrefs=True`; block tags `p div br li h1-h6 tr` emit `\n` (`li`
emits `\n- `); `script`/`style` set a skip depth (counter, never recursion); comments ignored; `handle_data` appends text
unless skipping. Input `html[:HTML_MAX]` before `feed`; wrap `feed`/`close` in `except Exception` returning what was
collected. Post-process: per line, collapse whitespace runs to one space and strip; collapse ≥2 blank lines to one; strip
the whole; cut to `limit` and append `"\n" + CUT_LINE` when cut. Module docstring states: pure, never raises, never keeps
an attribute.

- [x] **Step 4: Run to verify they pass** — same command → PASS. Then `uvx ruff@0.17.4 check .` → `All checks passed!`

- [x] **Step 5: Commit** — `git commit -m "Add the pure work item HTML reader"`

**Depends on:** none

---

### Task 2: `ado_http` JSON Patch and the comments api-version, and the fake Boards server

**Files:**
- Modify: `agentflow/ado_http.py:119-127` (`_url`), `:232-256` (`_call`), `:289-302` (`request`)
- Modify: `agentflow/tests/fake_ado.py` (new `BoardsState`, `FakeAdo.boards`, `DISPLAY_NAME`; `ReposState.handle`'s connectionData reply gains `providerDisplayName`)
- Test: `agentflow/tests/test_ado_http.py`, `agentflow/tests/test_fake_ado.py`

**Interfaces:**
- Consumes: none.
- Produces (engine): `ado_http.COMMENTS_API_VERSION = "7.1-preview.4"`, `API_VERSIONS = (API_VERSION, COMMENTS_API_VERSION)`,
  `request(conn, token, method, path, *, query=None, body=None, project=True, limit=REPLY_MAX, patch: bool = False, api_version: str | None = None) -> object`.
- Produces (tests): `fake_ado.DISPLAY_NAME = "Dana Lee"`; `FakeAdo.boards(org="contoso", project="Fabrikam") -> BoardsState`;
  `BoardsState.add_item(number: int, *, kind="User Story", state="New", tags="", title="Login with SSO", fields: dict | None = None, relations: list | None = None) -> dict`;
  `BoardsState.items: dict[int, dict]` (each with `rev`, `fields`, `relations`); `BoardsState.states: dict[str, list[tuple[str, str]]]`
  (type → `(name, category)`, default `User Story`/`Bug`: `New`/`Proposed`, `Active`/`InProgress`, `Resolved`/`Resolved`, `Closed`/`Completed`; `Epic`/`Feature` the same);
  `BoardsState.comments: dict[int, list[dict]]` (`id`, `text`, `createdBy.displayName`, `modifiedDate`, `isDeleted`);
  `BoardsState.patches: list[tuple[int, list]]` (each patch body sent); `BoardsState.posts: list[tuple[int, str]]`, `edits: list[tuple[int, int, str]]`;
  `BoardsState.before_patch: Callable[[int], None] | None` (called under no lock just before a patch is applied: the race hook);
  `BoardsState.conflict_status: int = 412` (the reply to a failed `test /rev`); `BoardsState.fail(method, route_prefix, status, times=1)` (5xx, 401, or `0` for a dropped connection);
  `BoardsState.delete_comment(number, comment_id)`; `BoardsState.remove_tag(number, tag)` (a person's edit: bumps `rev`).

- [x] **Step 1: Write the failing tests**

`test_ado_http.py`:
```python
def test_patch_sends_json_patch_content_type(fake, conn):
    request(conn, SENTINEL, "PATCH", ["wit", "workitems", "1"], body=[{"op": "test", "path": "/rev", "value": 1}], patch=True)
    assert fake.requests[-1]["headers"]["content-type"] == "application/json-patch+json"
def test_patch_needs_patch_method_and_list_body(conn):
    for method, body in (("POST", []), ("PATCH", {"a": 1}), ("PATCH", None)):
        with pytest.raises(ValueError): request(conn, SENTINEL, method, ["x"], body=body, patch=True)
def test_api_version_override_and_refusal(fake, conn):
    request(conn, SENTINEL, "GET", ["wit", "workItems", "1", "comments"], api_version=COMMENTS_API_VERSION,
            query={"api-version": "9.9"})
    assert "api-version=7.1-preview.4" in fake.requests[-1]["query"] and "9.9" not in fake.requests[-1]["query"]
    with pytest.raises(ValueError): request(conn, SENTINEL, "GET", ["x"], api_version="6.0")
def test_default_content_type_unchanged(fake, conn):  # A2–A5 requests byte-identical
    request(conn, SENTINEL, "POST", ["x"], body={"a": 1})
    assert fake.requests[-1]["headers"]["content-type"] == "application/json"
```
(Use the module's existing fake/connection fixtures; script `fake.reply` for each path.)

`test_fake_ado.py`: `test_boards_patch_with_stale_rev_conflicts` (a patch with `test /rev` of an old revision gets
`conflict_status`, the item is unchanged, `patches` records it); `test_boards_patch_applies_ops_and_bumps_rev`
(`replace /fields/System.Tags`, `add /fields/System.State`, `add /relations/-`); `test_boards_comments_newest_first_and_top`
(`$top=20&order=desc`, an `isDeleted` comment listed with the flag); `test_boards_edit_unknown_comment_is_404`;
`test_boards_connection_data_has_display_name`; `test_boards_before_patch_hook_runs`; `test_boards_fail_once`.

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_ado_http.py agentflow/tests/test_fake_ado.py` → FAIL.

- [x] **Step 3: Implement**

`ado_http`: `_url(..., api_version: str)` puts that value first; `request` checks `api_version in API_VERSIONS` (None →
`API_VERSION`) and `patch` (`method == "PATCH"` and `isinstance(body, list)`) before any call, and `_call` takes a
`content_type` argument (`application/json-patch+json` when `patch`). `pages` unchanged.

`fake_ado`: `BoardsState.handle(method, path, query, text) -> _Reply | None` serves the C9 routes under
`/<org>/<project>/_apis/wit/…` (path segments compared case-insensitively for `workItems`/`workitems`) and
`/<org>/_apis/connectionData` (`{"authenticatedUser": {"id": USER_ID, "providerDisplayName": DISPLAY_NAME}}`). Item
reply: `{"id", "rev", "fields": {...,"System.Rev": rev}, "relations": [...], "url": "…"}`. A patch whose `test /rev` value
differs from the item's rev answers `conflict_status` with `{"message": "TF26071: … changed …"}`. Post answers
`{"id": <next int from 1>, "text": …, "createdBy": {"displayName": DISPLAY_NAME}, "modifiedDate": "2026-12-11T14:20:00Z"}`.
`FakeAdo._serve` asks `_state.handle`, then `_boards.handle`. All under the existing lock except `before_patch`.

- [x] **Step 4: Run to verify they pass** — same command → PASS; also `PYTEST agentflow/tests/test_forge_azure.py agentflow/tests/test_azure_repos_run.py` → PASS (A3–A5 unchanged). Ruff → `All checks passed!`

- [x] **Step 5: Commit** — `git commit -m "Send JSON Patch and the comments api-version through ado_http, and serve work items in the fake"`

**Depends on:** none

---

### Task 3: The four `azure_boards` keys

**Files:**
- Modify: `agentflow/config.py` (`AzureBoardsPolicy` near `IssuePolicy` :491; `Config.azure_boards` field near :814; load near :1896; `validate` in `integrations()` :3872 → new method `boards_keys()`)
- Modify: `agentflow/defaults/config.yaml:163-164` (the `azure_boards:` block)
- Modify: `agentflow/config_edit.py:78` (`_PROTECTED_KEYS` gains the four), and the `backlog.claims` help text
- Modify: `docs/agentflow-playbook.md` §14 (four lines after `azure_boards.project` at :811; the `backlog.claims` line)
- Test: `agentflow/tests/test_config.py`, `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: none.
- Produces: `config.AzureBoardsPolicy` (fields above), `cfg.azure_boards`.

- [x] **Step 1: Write the failing tests**

`test_config.py` (use the existing `_validated(tmp_cfg, patch)` and `_integration_issues` helpers; a Boards tracker is
`{"tracker": {"kind": "azure_boards"}, "azure_boards": {"project": "Fabrikam"}}` merged into each patch):
```python
def test_boards_defaults_load():
    assert cfg.azure_boards == AzureBoardsPolicy("agentflow:in-progress", ("Epic", "Feature"), "", True)
@pytest.mark.parametrize("bad", ["a;b", " lead", "trail ", "x" * 101, "tab\there", 3])
def test_in_progress_tag_invalid(bad): ...  # one error on azure_boards.in_progress_tag
def test_empty_tag_is_an_error_with_claims_on_and_fine_with_claims_off(): ...
@pytest.mark.parametrize("bad", [["Epic"] * 2, ["epic", "EPIC"], [""], ["x" * 129], [f"t{i}" for i in range(21)], "Epic", [3]])
def test_epic_types_invalid(bad): ...
@pytest.mark.parametrize("bad", ["x" * 129, "a\nb", 5])
def test_state_on_start_invalid(bad): ...
def test_complete_on_merge_must_be_bool(): ...  # "yes" → one error
def test_boards_keys_not_checked_on_a_github_tracker(): ...  # every bad value above → no azure_boards.* issue
def test_bad_boards_value_loads_as_default(): ...  # complete_on_merge: "yes" → cfg.azure_boards.complete_on_merge is True
```
Exact messages (pin them in the tests):
- `in_progress_tag`: `must be text of at most 100 characters with no ';', no control character and no leading or trailing space`
- empty with claims: `must not be empty while backlog.claims is on: on Azure Boards the tag is the claim`
- `epic_types`: `must be a list of at most 20 distinct names, each 1 to 128 characters with no control character`
- `state_on_start`: `must be "" or 1 to 128 characters with no control character`
- `complete_on_merge`: `must be true or false`

`test_config_edit.py`: `test_azure_boards_keys_are_protected(shipped)` in the style of `test_dependency_review_is_protected`
(:360), one assertion per key; and `test_playbook_lists_the_azure_boards_keys` asserting each of the four key names
appears in playbook §14.

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_config.py agentflow/tests/test_config_edit.py -k "boards or azure"` → FAIL.

- [x] **Step 3: Implement**

Load leniently from `merged["azure_boards"]` (a wrong type keeps the default, so a GitHub pack never fails to load); the
`validate` method reads the raw merged values and runs only when `cfg.hosts.tracker == "azure_boards"`; case folding
for `epic_types` distinctness uses `unicodedata.normalize("NFC", s).casefold()`. `defaults/config.yaml` lines, each with
a trailing comment: `in_progress_tag: agentflow:in-progress`, `epic_types: [Epic, Feature]`, `state_on_start: ""`,
`complete_on_merge: true`. `backlog.claims` help/§14 text gains: "on an Azure Boards tracker, a run from a work item
claims it on the work item". `config_trust` needs no change (a resumed run's config is pinned whole).

- [x] **Step 4: Run to verify they pass** — same command → PASS; `bin/agentflow validate` → `0 warnings`. Ruff.

- [x] **Step 5: Commit** — `git commit -m "Add the four azure_boards keys with their checks"`

**Depends on:** none

---

### Task 4: `tracker_azure.AzureTracker` and `tracker.for_repo`

**Files:**
- Create: `agentflow/tracker_azure.py`
- Modify: `agentflow/tracker.py:88-107` (return `tracker_azure.for_config(repo, cfg)`; drop `_UNBUILT`)
- Modify: `agentflow/integrations.py:352-390` (`UnbuiltTracker` keeps only `name`, `issue_state`, `issue_status_facts`, `open_issues`, `create_issue`)
- Modify: `agentflow/integrations_run.py` (`boards_project`, `azure_off`)
- Modify: `agentflow/tests/test_host_seams.py:321-322` (`AZURE_CLIENT_IMPORTERS` and `AZURE_CLIENT_REQUIRED` gain `tracker_azure.py` and `claims_boards.py`; `claims_boards.py` joins `REQUIRED` in Task 7)
- Modify: `agentflow/tests/azure_fixture.py` (clear `tracker_azure`'s `_STATES` and `_NAMES` caches like `_CACHES`)
- Test: `agentflow/tests/test_tracker_azure.py` (new), `agentflow/tests/test_tracker.py`, `agentflow/tests/test_integrations.py`, `agentflow/tests/test_host_seams.py`

**Interfaces:**
- Consumes: Task 1 `ado_html.to_text`; Task 2 `ado_http.request(patch=, api_version=)`, `COMMENTS_API_VERSION`, `BoardsState`; Task 3 `cfg.azure_boards`.
- Produces: spec C2 exactly (`RELATIONS_MAX = 200`, `COMMENT_MAX = 64_000`, `for_config`, `Item`, `Move`, `AzureTracker` with every method listed), plus `integrations_run.boards_project` and `azure_off` (signatures above). `class AzureTracker(integrations.UnbuiltTracker)` inherits the four unbuilt methods.

- [x] **Step 1: Write the failing tests** (`test_tracker_azure.py`, every test against `FakeAdo().boards()` with `azure_fixture.setup`, then `assert_no_leaks`-style `fake_ado.leaks` over requests)

```python
def test_for_config_calls_nothing(ado, flow_repo, monkeypatch): ...  # no request recorded after for_config
def test_issue_builds_the_intake_dict(...):
    boards.add_item(42, kind="User Story", state="New", tags="ux; sso", fields={
        "System.Description": "<p>Hello <script>x()</script><a href='https://e.x'>there</a></p>",
        "Microsoft.VSTS.Common.AcceptanceCriteria": "<ul><li>one</li></ul>",
        "System.AreaPath": "Fabrikam\\Web", "System.IterationPath": "Fabrikam\\S1"})
    data = tracker.issue(repo, "42")
    assert data["url"] == f"{base}Fabrikam/_workitems/edit/42" and data["labels"] == [] and data["kind"] == "User Story"
    assert data["body"] == ("Type: User Story\nState: New\nArea: Fabrikam\\Web\nIteration: Fabrikam\\S1\nTags: ux; sso\n\n"
                            "## Description\n\nHello there\n\n## Acceptance criteria\n\n- one")
def test_issue_leaves_out_missing_sections_and_repro_for_bugs(...): ...
def test_title_cleaned_and_capped(...): ...  # "a\x00b\nc" * 200 → one printable line, len <= 256
def test_read_item_refuses_odd_replies(...):  # Review Focus 2
    # fields not a dict; System.Rev True / "3"; 201 relations; each → AdoError kind "refused"
def test_patch_item_prefixes_the_rev_test(...):
    tracker.patch_item("42", 1, [{"op": "add", "path": "/fields/System.State", "value": "Active"}])
    assert boards.patches[-1][1][0] == {"op": "test", "path": "/rev", "value": 1}
def test_patch_conflict_412_and_400_with_newer_rev(...): ...  # both → AdoError("conflict"); a 400 with the same rev → "refused"
def test_tags_op_case_folds(...):  # Review Focus 1
    item = Item("1", 3, "t", "User Story", "New", ("AgentFlow:In-Progress", "ux"), ())
    assert tracker.tags_op(item, add="agentflow:in-progress") is None
    assert tracker.tags_op(item, remove="agentflow:in-progress") == {"op": "replace", "path": "/fields/System.Tags", "value": "ux"}
@pytest.mark.parametrize("state,setting,expected", [
    ("New", "", ("Active", "")), ("Active", "", ("", "")), ("New", "Doing", ("", "unknown_state")),
    ("New", "Resolved", ("Resolved", ""))])
def test_move(...): ...  # Move.to_state / reason; ops == ({"op": "add", "path": "/fields/System.State", "value": to},) when moving
def test_move_no_in_progress_state(...): ...  # reason "no_in_progress_state"
def test_move_reads_states_once_per_process(...): ...  # two moves → one GET .../workitemtypes/User%20Story/states
def test_display_name(...):
    # "Dana Lee" → "Dana Lee"; "dana@contoso.com" → "agentflow user"; "‮evil\x07" * 50 → printable, <= 100; 500 → "agentflow user"
def test_comments_post_edit_use_preview_version_and_no_format(...):
    # GET has $top=20&order=desc; POST/PATCH bodies are {"text": ...}; every comments query has api-version=7.1-preview.4 and no "format"
def test_comment_id_must_be_digits(...): ...  # post reply id "12a" → AdoError("refused")
def test_closing_line(...):
    assert t(True).closing_line("42", False) == "Fixes AB#42"
    assert t(True).closing_line("42", True) == "AB#42" and t(False).closing_line("42", False) == "AB#42"
def test_link_pr_adds_one_hyperlink_then_present(...): ...  # "relation" then "present"; one patch with add /relations/-
def test_link_pr_sees_artifact_link_of_the_pr(...): ...  # vstfs:///Git/PullRequestId/p%2Fr%2F7 for .../pullrequest/7 → "present"
def test_add_and_remove_label_retry_once_on_conflict(...): ...
def test_plain_comment_is_escaped_and_cut(...): ...  # "<b>x</b>\nline" sent as "&lt;b&gt;x&lt;/b&gt;<br>line"; 70 000 chars → cut with "(cut)"
def test_create_label_is_a_noop(...): ...  # no request recorded
def test_inherited_unbuilt_replies(...): ...  # open_issues → ([], False); create_issue raises HostError(NOT_YET_FINDINGS)
```
`test_tracker.py`: replace the `UnbuiltTracker` assertions (:183, :237) with `isinstance(on, tracker_azure.AzureTracker)`;
the purity check stays. `test_integrations.py`: drop `test_not_yet`'s and `NOT_YET_ISSUE`'s Boards assertions only after
Task 5 (leave them here); assert `not hasattr(UnbuiltTracker, "add_label")`.

- [x] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_tracker_azure.py agentflow/tests/test_tracker.py agentflow/tests/test_host_seams.py` → FAIL.

- [x] **Step 3: Implement `agentflow/tracker_azure.py`**

- `_open()` (first call only): `integrations_run.connection_for(repo, cfg)` (None → `AdoError("auth")`), project
  `integrations_run.boards_project(repo, cfg)` (empty → `AdoError("auth")`), `dataclasses.replace(conn, project=project)`,
  `ado_auth.token(conn)`; the token stays a local of each call, never an attribute.
- Clean text: NFC, non-printable → dropped, whitespace runs → one space, cut (title 256, lines 256, names 100).
- `patch_item`: `request(..., "PATCH", ["wit", "workitems", n], body=[test, *ops], patch=True)`; `AdoError` `conflict`
  passes through; `AdoError("refused")` with `status == 400` is a conflict only when `read_item(n).rev != rev` (Azure has
  answered a failed `test` with 400 and a `TF` code; this rule needs no body parsing), else re-raised.
- `move`: epic types (NFC case folded against `cfg.azure_boards.epic_types`) → `Move((), "", "", "")`; states cached in
  `_STATES[(origin, org, project, kind)]`; only a `Proposed`-category current state moves.
- `link_pr`: a relation is to the PR when `rel == "Hyperlink"` and its URL equals the PR URL, or `rel == "ArtifactLink"`,
  its URL matches `^vstfs:///Git/PullRequestId/.+%2F<id>$` (case-insensitive) and the PR URL ends `/pullrequest/<id>`.
- `comment(repo, number, body_file)`: read the file, `html.escape(text, quote=True)`, `\n` → `<br>`, cut to `COMMENT_MAX`.
- `issue()` raises `AdoError` only; intake turns it into the fixed texts (Task 5).
- `integrations_run.boards_project`: on `azure_repos`, `forge.Remote.parse(_origin_url(repo)).project`; else
  `azure_boards.project` from `cfg.merged`; `""` otherwise. `azure_off` mirrors `github_off` (:113) for the tracker.

- [x] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_integrations.py agentflow/tests/test_issue_status.py agentflow/tests/test_switches.py` → PASS (the `tracker_unsupported` tests still pass until Task 10). Ruff.

- [x] **Step 5: Commit** — `git commit -m "Add the Azure Boards tracker"`

**Depends on:** Task 1, Task 2, Task 3

---

### Task 5: Intake from a work item, `--work-item`, and the end of `not_yet`

**Files:**
- Modify: `agentflow/intake.py:34-50` (`issue_number(ref, *, boards=False)`, `_issue_text`), `:92-99` (the Boards branch of `gather`)
- Modify: `agentflow/integrations.py` (remove `not_yet`, `NOT_YET_ISSUE`), `agentflow/pipeline.py:168-188` (`start_refusal` no longer calls `not_yet`; docstrings)
- Modify: `agentflow/flow.py:1423-1424` (`--issue`/`--work-item` mutually exclusive, `dest="issue"`)
- Modify tests that asserted the refusal: `test_integrations.py:17,90-110,140-145`, `test_pipeline.py:837-844,898-902`, `test_switches.py:32,310-313`, `test_dashboard.py:4852-4860`, `test_azure_lane.py:113-135` (drop the `not_yet` monkeypatch and the `Boards` stand-in; serve the item from `ado.boards()` and set `backlog.claims: false` in its patch so this A3 test claims nothing)
- Test: `agentflow/tests/test_tracker.py` (intake tests live here), `agentflow/tests/test_pipeline.py`

**Interfaces:**
- Consumes: Task 4 `AzureTracker.issue`, `integrations_run.boards_project`.
- Produces: `intake.issue_number(ref: object, *, boards: bool = False) -> str`; `params["issue"]` always the bare number.

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("ref,boards,out", [("42", True, "42"), ("#42", True, "42"), ("AB#42", True, "42"), ("ab#42", True, "42"),
                                            ("2147483647", True, "2147483647")])
def test_issue_number_boards(ref, boards, out): assert intake.issue_number(ref, boards=boards) == out
@pytest.mark.parametrize("ref", ["AB#0", "0", "2147483648", "AB#-1", "AB#1/2", "AB# 4", "../4"])
def test_issue_number_boards_refused(ref):
    with pytest.raises(ValueError, match=re.escape(f"--issue takes a work item number such as 42 or AB#42, not {ref!r}")): ...
def test_issue_number_github_refuses_ab():  # GitHub grammar and text unchanged
    with pytest.raises(ValueError, match=re.escape("--issue takes an issue number such as 42, not 'AB#4'")): ...
def test_gather_boards_writes_work_item_file(...):
    # issue.md starts "# Work item AB#42: Login with SSO\n\nURL: …/_workitems/edit/42\n\n" + DATA_NOTE; params issue "42",
    # slug "issue-42-login-with-sso"; hostile Description HTML appears as text only
def test_gather_boards_epic_type_sets_issue_epic(...): ...  # kind "Feature" → params["issue_epic"] is True; "User Story" → absent
def test_gather_boards_not_found_and_refused(...):
    # 404 → ValueError("work item AB#42 was not found in Fabrikam"); 500 → ValueError("Azure Boards refused to read AB#42: server")
def test_run_work_item_alias_and_exclusion(...):  # in test_pipeline.py via flow's parser
    # `run feature --work-item 42` → params issue "42"; `--issue 1 --work-item 2` → SystemExit(2)
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_tracker.py agentflow/tests/test_pipeline.py -k "issue_number or gather_boards or work_item"` → FAIL.

- [ ] **Step 3: Implement**

`gather` passes `boards = getattr(getattr(cfg, "hosts", None), "tracker", "") == "azure_boards"`; on Boards it catches
`ado_http.AdoError` around `.issue()` and raises the two fixed texts (`<project>` from `boards_project`; import `ado_http`
inside the branch, so a GitHub run never imports it), sets `issue_epic` from `data["kind"]` against
`cfg.azure_boards.epic_types` (NFC case folded), and writes the heading `# Work item AB#N: <title>`. Boards grammar:
`^(?:#|AB#)?([1-9][0-9]{0,9})$` case-insensitive on `AB`, then `int(n) <= 2147483647`.

- [ ] **Step 4: Run to verify they pass** — same command, then `PYTEST agentflow/tests/test_integrations.py agentflow/tests/test_switches.py agentflow/tests/test_azure_lane.py agentflow/tests/test_explain_golden.py` → PASS; the dashboard test: `PYTEST agentflow/tests/test_dashboard.py -k "parked or not_yet or refus"` → PASS. Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Read an Azure Boards work item as a run's issue"`

**Depends on:** Task 4

---

### Task 6: The progress comment (pure)

**Files:**
- Create: `agentflow/claims_boards.py` (pure part)
- Test: `agentflow/tests/test_claims_boards.py` (new)

**Interfaces:**
- Consumes: Task 1 `ado_html.to_text`.
- Produces: spec C3's `TEXT_READ_MAX = 4096`, `CLAIM_LINE`, `UNKNOWN = "unknown"`, `Progress`, `BoardsClaimed`,
  `parse_progress`, `progress_of`, `newest_progress`, `progress_text`; plus `pr_ref`, `final_line`, `position` (above) and
  `clean_name(text: object) -> str` (section 3's cleaning; `UNKNOWN` for a non-str or empty; `agentflow user` with `@`).
  `final_line` reasons → lines: `failed` → `stopped: failed`, `cancelled` → `cancelled`, `archived` → `stopped: archived`,
  `interrupted` → `stopped: the start failed`, `start` → `stopped: the start failed`, `merged` → `done: PR <pr> merged`,
  `closed` → `stopped: PR <pr> closed without merging`, `lost` → `stopped: claim removed`, `released:<name>` → `released by <name>`.

- [ ] **Step 1: Write the failing tests**

```python
RUN = "20261211-1138-feature-ab-123-login-sso"
@pytest.mark.parametrize("text,expected", [
    (f"x<br>agentflow-claim: v1 run={RUN} phase=build", (RUN, "build")),
    (f"agentflow-claim: v1 run={RUN}", (RUN, "")),
    (f"agentflow-claim: v1 run={RUN} phase=build<br>a<br>b<br>c", None),        # not in the last 3 non-empty lines
    ("agentflow-claim: v1 run=20261211-1138-a/b phase=x", None),
    ("agentflow-claim: v1 run=20261211-1138-.. phase=x", None),
    (f"agentflow-claim: v1 run={RUN} phase=Build", None),
    (f"agentflow-claim: v1 run={RUN}\nphase=x", (RUN, "")),
    ("agentflow-claim: v1 run=" + "a" * 200, None),
    ("agentflow‐claim: v1 run=" + RUN, None),                                    # U+2010 look-alike
    (f"<b>agentflow-claim: v1 run={RUN}</b>", (RUN, "")),                        # markup stripped by to_text
    ("", None), (None, None), (42, None)])
def test_parse_progress(text, expected): assert parse_progress(text) == expected
def test_progress_of_reads_azure_fields():
    c = {"id": 7, "text": f"agentflow-claim: v1 run={RUN} phase=plan", "createdBy": {"displayName": "Dana Lee"},
         "modifiedDate": "2026-12-11T14:20:31.5Z", "isDeleted": False}
    assert progress_of(c) == Progress(RUN, "plan", "Dana Lee", "2026-12-11 14:20 UTC", "7")
def test_progress_of_odd_fields(): ...  # no phase= → "unknown"; bad date → "unknown"; email name → "agentflow user"; id "7x" → None; non-dict → None
def test_newest_progress_skips_deleted():  # Review Focus 3
    ...  # [deleted progress of run B, plain comment, progress of run A] → run A
def test_progress_text_phase_and_pr():
    text = progress_text(by="Dana Lee", run=RUN, phase="build", position=(3, 6), when=datetime(2026, 12, 11, 14, 20, tzinfo=UTC), pr="!412", final=None)
    assert text == ("🤖 agentflow — Dana Lee · run " + RUN + " · phase build (3/6) · updated 2026-12-11 14:20 UTC · PR !412"
                    "<br>agentflow-claim: v1 run=" + RUN + " phase=build")
def test_progress_text_final_keeps_phase_on_fixed_line(): ...  # final="done: PR !412 merged" replaces "phase build (3/6)"
def test_progress_text_escapes_every_value():
    text = progress_text(by='<a href="x">E&co</a>', run=RUN, phase="build", position=None, when=..., pr="https://github.com/o/r/pull/1?a=<b>", final=None)
    assert "<a" not in text and "&lt;a href=&quot;x&quot;&gt;E&amp;co&lt;/a&gt;" in text and text.count("<br>") == 1
def test_progress_text_round_trips_through_the_parser(): ...  # parse_progress(progress_text(...)) == (RUN, "build")
def test_progress_text_drops_phase_outside_the_grammar(): ...  # phase "Build Step" → fixed line "agentflow-claim: v1 run=<RUN>"
def test_pr_ref():
    assert pr_ref("https://dev.azure.com/contoso/Fabrikam/_git/repo/pullrequest/412", "azure_repos") == "!412"
    assert pr_ref("https://github.com/o/r/pull/9", "github") == "https://github.com/o/r/pull/9"
    assert pr_ref("javascript:x", "azure_repos") is None and pr_ref(None, "github") is None
def test_final_line_table(): ...  # every reason above
def test_position(cfg): ...  # first phase → (1, n); unknown → None
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_claims_boards.py` → FAIL.

- [ ] **Step 3: Implement** the pure functions per spec §5 and C3. `CLAIM_LINE` is exactly
`^agentflow-claim: v1 run=(?P<run>[0-9]{8}-[0-9]{4}-[a-z0-9]+(?:-[a-z0-9]+)*)(?: phase=(?P<phase>[a-z][a-z0-9_-]{0,39}))?$`
(`re.ASCII`); the parser runs `ado_html.to_text(text)[:TEXT_READ_MAX]` and matches only the last 3 non-empty lines. The
progress lines are built first, then each line is `html.escape(line, quote=True)` and joined with `<br>`. `modifiedDate`
parsing: `datetime.fromisoformat` after `Z` → `+00:00`, converted to UTC; any failure → `UNKNOWN`. No module-level I/O.

- [ ] **Step 4: Run to verify they pass** — same command → PASS. Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Add the Boards progress comment text and its parser"`

**Depends on:** Task 1

---

### Task 7: Take, confirm and release a claim on a work item

**Files:**
- Modify: `agentflow/claims_boards.py` (actors)
- Modify: `agentflow/tests/test_host_seams.py` (`claims_boards.py` in `AZURE_CLIENT_REQUIRED`; no GitHub import in it)
- Test: `agentflow/tests/test_claims_boards.py`

**Interfaces:**
- Consumes: Task 4 `AzureTracker` (`read_item`, `patch_item`, `tags_op`, `move`, `display_name`, `comments`, `post_comment`, `edit_comment`), `tracker.for_repo`; Task 6 pure helpers.
- Produces: spec C3's `Taken`, `Confirmed`, `take`, `confirm`, `release`, `release_item` with those exact signatures. A
  `row` is a `state["claim"]` dict: `item`, `where`, `work_item`, `comment`, `tag`, `phase`, `status`. `release_item`
  removes `cfg.azure_boards.in_progress_tag` and edits the newest progress comment to `final_line("released:<caller name>")`.

- [ ] **Step 1: Write the failing tests** (FakeAdo boards; `cfg` from `flow_repo` with `azure_fixture.setup` and `tracker.kind: azure_boards`)

```python
def test_take_claims_untagged_item_in_one_patch(...):
    boards.add_item(42, state="New", tags="ux")
    taken = take(cfg, repo, "42", item_id="ab-42", run=RUN, phase="define", status="running")
    [(_, ops)] = boards.patches
    assert ops == [{"op": "test", "path": "/rev", "value": 1},
                   {"op": "replace", "path": "/fields/System.Tags", "value": "ux; agentflow:in-progress"},
                   {"op": "add", "path": "/fields/System.State", "value": "Active"}]
    assert taken.comment == "1" and taken.by == "Dana Lee" and taken.tag == "agentflow:in-progress" and taken.move.to_state == "Active"
    assert len(boards.posts) == 1 and "phase=define" in boards.posts[0][1]
def test_take_refuses_held_item_naming_holder(...):
    # tagged + progress of run X phase build by "Lee Dana" → BoardsClaimed with exactly
    # "AB#42 is taken by Lee Dana: run X, phase build, updated 2026-12-11 14:20 UTC (agentflow backlog release --work-item 42 frees it)"; no patch
def test_take_refuses_tag_in_other_case(...): ...  # Review Focus 1: tags "AGENTFLOW:IN-PROGRESS" → BoardsClaimed
def test_take_refuses_unknown_owner(...):  # tag, no/forged/deleted comment
    # "AB#42 is taken by unknown owner (no agentflow progress comment); agentflow backlog release --work-item 42 frees it"
def test_take_race_one_wins(...):
    # before_patch tags the item once (as a rival take) → our patch conflicts → re-read sees tag → BoardsClaimed
def test_take_race_untagged_retry_then_twice(...):
    # before_patch bumps rev without tagging → second patch succeeds; bumping twice → ValueError("AB#42 changed while agentflow claimed it; start again")
def test_take_unreachable_and_auth(...):
    # 500 on read → ValueError("could not reach Azure Boards to claim AB#42: server; start again when it is reachable, or set backlog.claims: false"), no patch
    # 401 → ValueError(ado_http.MESSAGES["auth"]); 404 → ValueError("work item AB#42 was not found in Fabrikam")
def test_take_comment_failure_keeps_claim(...): ...  # POST comments 500 → Taken.comment == "" and comment_error non-empty; the tag stays
def test_take_epic_tags_but_never_moves(...): ...
def test_two_threads_take_exactly_one(...):  # spec test (2) at unit level
    # two threading.Thread take() calls on one item → one Taken, one BoardsClaimed
@pytest.mark.parametrize("case,kind,why", [
    ("ours", "ok", ""), ("deleted", "reposted", ""), ("other_run", "lost", "AB#42 is claimed by run 20261211-1200-feature-x"),
    ("untagged", "lost", "the in-progress tag was removed from AB#42"), ("item_gone", "lost", "AB#42 no longer exists")])
def test_confirm_table(case, kind, why, ...): ...  # "ok" edits the recorded comment in place (edits grows, posts unchanged)
def test_confirm_untagged_edits_comment_to_claim_removed(...): ...  # best effort: "stopped: claim removed" on line 1
def test_confirm_5xx_raises_adoerror(...): ...
def test_confirm_posts_owed_comment_once(...): ...  # row comment "" → one post, kind "reposted"
def test_release_removes_recorded_tag_and_finalises(...):
    # row tag "agentflow:in-progress"; patch replaces tags without it after test /rev; comment edited with "done: PR !412 merged"
def test_release_conflict_retried_once_then_raises(...): ...
def test_release_untagged_item_still_edits_comment(...): ...
def test_release_comment_failure_returns_why(...): ...  # returns non-empty text, no raise
def test_release_item_lines(...):
    # held: ["AB#42: released the claim of Lee Dana (run X, build, updated 2026-12-11 14:20 UTC)"]
    # tag, no progress: ["AB#42: released a claim with no agentflow progress comment"]; untagged: ["no claim on AB#42"]
def test_forged_comment_never_reaches_argv_or_paths(...):  # spec test (7) at unit level
    # comment text "agentflow-claim: v1 run=../../etc phase=x<br><script>" → unknown-owner refusal; no request path or query contains "etc"
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_claims_boards.py` → FAIL on the new tests.

- [ ] **Step 3: Implement** per spec §3, §4, §8, §10 and C3/C8. Refusal texts are built only from the cleaned name, the
regex-checked run, phase and the parsed time. `take` posts the comment with `progress_text(by=display_name, run=run,
phase=phase, position=position(cfg, phase), when=now(UTC), pr=None, final=None)`. `confirm` checks in C3's order:
`not_found` → lost; tag (row's `tag`, case folded) gone → best-effort edit then lost; newest progress names another run →
lost; else edit the recorded comment (`not_found` on edit, or row comment `""` → one post, `"reposted"`). Every other
`AdoError` or `OSError` propagates.

- [ ] **Step 4: Run to verify they pass** — `PYTEST agentflow/tests/test_claims_boards.py agentflow/tests/test_host_seams.py` → PASS. Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Claim, confirm and release a work item on Azure Boards"`

**Depends on:** Task 4, Task 6

---

### Task 8: The claim's place at the start, its events and state

**Files:**
- Modify: `agentflow/claim_sync.py:49-150` (`Place`, `place` replacing `target`, `start`, `record`, `release_start`; `__all__`)
- Modify: `agentflow/state.py:974-1020` (`_on_item_claimed`, `_on_claim_advanced`, new `_on_claim_comment_posted`), `:1054-1057` (handler), `:1155-1165` (`REQUIRED` for `claim_comment_posted`, `work_item_moved`, `work_item_not_moved`)
- Modify: `agentflow/pipeline.py:197-261` (docstring; `_tell`'s advice is `agentflow backlog release --work-item N` for a `Taken`)
- Test: `agentflow/tests/test_state.py`, `agentflow/tests/test_claim_runs.py`, `agentflow/tests/test_azure_boards_run.py` (new)

**Interfaces:**
- Consumes: Task 7 `take`, `release`, `Taken`, `BoardsClaimed`; Task 5 bare `params["issue"]`.
- Produces: spec C4 (`Place`, `place`, `start`, `record`, `release_start`) and C7 for `item_claimed`,
  `claim_comment_posted`, `work_item_moved`, `work_item_not_moved`; `state["claim"]` gains `where`, `work_item`,
  `comment`, `tag`. Helper `_where(row: dict) -> dict` (`{"where": "boards"}` or `{}`) for every claim event emit.
  `test_azure_boards_run.py` helpers: `boards_ship(flow, params: dict, acts=None, on_start=None) -> tuple[Run, str]`
  (like `test_azure_repos_run.to_ship`, with the given params) and `boards_repo(flow_repo, ado, monkeypatch, patch=None) -> BoardsState`
  (`azure_fixture.setup` plus `ado.repos(...)` and `ado.boards()` with item 42 `New`).

- [ ] **Step 1: Write the failing tests**

```python
# test_state.py
def test_item_claimed_boards_row():
    ...  # event with where/work_item/comment/tag → state["claim"] has them; a git event → where "git", others ""
def test_claim_advanced_updates_comment_only_when_present(): ...
def test_claim_comment_posted_sets_comment(): ...
def test_new_events_required_fields(): ...  # claim_comment_posted needs item, comment; work_item_moved issue, to; work_item_not_moved issue, reason
# test_claim_runs.py
def test_git_claim_events_have_no_where_key(...): ...  # existing git start: item_claimed keys exactly as before
def test_place_table(...):  # boards+claims+issue → Place("boards","ab-42","42"); with module → Place("boards","demo","42");
                            # claims off → git rule; GitHub tracker → git rule; nothing → None
# test_azure_boards_run.py
def test_start_claims_story_and_records_events(flow_repo, ado, monkeypatch):  # spec test (1), start half
    boards = boards_repo(flow_repo, ado, monkeypatch)
    run = start(flow_repo.cfg, flow_repo.root, "feature", {"issue": "AB#42"}, RunOptions())
    [claimed] = kinds(run, "item_claimed")
    assert claimed["where"] == "boards" and claimed["ref"] == "AB#42" and claimed["sha"] == "" and claimed["comment"] == "1"
    assert kinds(run, "work_item_moved")[0] == {**kinds(run, "work_item_moved")[0], "issue": "42", "from": "New", "to": "Active"}
    assert not claims_on_origin(flow_repo)  # no git ref was made (D17)
def test_two_starts_in_threads_create_one_run(...):  # spec test (2)
    # exactly one run dir; the other raises ValueError starting "AB#42 is taken by Dana Lee: run "
def test_forged_comment_refuses_start_as_unknown_owner(...):  # spec test (7)
    # no run dir; the forged text appears in no request path/query, no file under the state dir, no fake agent argv
def test_start_failure_after_claim_releases_it(...):  # _set_up raises → tag removed, comment "stopped: the start failed"
def test_refused_start_leaves_nothing(...): ...  # 500 on read → no run, no branch, no patch
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_state.py agentflow/tests/test_claim_runs.py agentflow/tests/test_azure_boards_run.py` → FAIL.

- [ ] **Step 3: Implement** per spec §2–3 and C4/C7. `place` reads `cfg.hosts.tracker`, `cfg.backlog.claims` and
`params.get("issue")`; the git branch is today's `target` body unchanged. `record(cfg, run, Taken)` emits `item_claimed`
(C7 fields), then `work_item_moved` (`issue`, `from`, `to`) or `work_item_not_moved` (`issue`, `reason`), then
`claim_sync_failed` (`action: "comment"`) when `comment_error`. `release_start` with a `Taken` builds the row from it and
calls `claims_boards.release(..., final=final_line("start"))`, recording `claim_released`/`claim_release_failed` with
`where`. `item_claimed`'s existing `REQUIRED` row is unchanged.

- [ ] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_claims.py agentflow/tests/test_pipeline.py agentflow/tests/test_azure_lane.py` → PASS (git claims unchanged). Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Claim a run's work item at its start"`

**Depends on:** Task 5, Task 7

---

### Task 9: The claim follows the run: confirm, lose, claim again, release, merge, owe

**Files:**
- Modify: `agentflow/claim_sync.py:208-331` (`_lose` and `_sync` dispatch; `_sync_boards`, `_claim_again` Boards branch), `:340-388` (`release_run`, `release_owed`), `:430-478` (`release_merged`, `_release_merged(cfg, run, item, reason=None)`; `BOARDS_MERGE_READS_MAX = 10`)
- Modify: `agentflow/integrations_run.py:165-205` (`reason_for`: `AdoError` `network`/`server`/`throttled` → `REASON_UNREACHABLE`; `_do`: `boards_claim_release` → `claim_sync.release_owed`)
- Test: `agentflow/tests/test_azure_boards_run.py`, `agentflow/tests/test_integrations_run.py`

**Interfaces:**
- Consumes: Task 7 `confirm`, `release`, `Confirmed`; Task 6 `pr_ref`, `final_line`; Task 8 `_where`, the row fields; Task 4 `integrations_run.azure_off`; `forge.for_repo(repo, cfg).pr_merge_state(repo, url)`.
- Produces: spec C4's `release_merged` (returns Boards item ids too). `claim_released.reason` for a PR closed without
  merging is `closed` (no git trigger exists for it). `claim_comment_posted.reposted` is `bool(row["comment"])`.
  Re-claim stop text: `could not claim AB#N on Azure Boards again (<error>); approve once it is reachable to try again`.

- [ ] **Step 1: Write the failing tests** (end to end on `fake_agent.py` with `boards_ship`; each ends with `assert_no_leaks`)

```python
def test_one_comment_edited_at_every_phase(...):  # spec test (1), rest
    # status done; boards.posts has exactly 1; boards.edits >= number of phases, every edit on comment id 1;
    # the last edit carries "phase ship"; PR body has "AB#42" and the PR's workItemRefs == [{"id": "42"}]
def test_tag_removed_mid_run_stops_claim_lost_then_reclaims(...):  # spec test (3)
    # on_start hook: boards.remove_tag after define → next phase stops claim_lost (why "the in-progress tag was removed from AB#42"),
    # branch and PR kept, comment line 1 has "stopped: claim removed"; approve → item tagged again, a new comment posted, run goes on
def test_reclaim_after_lost_refused_when_tagged_by_hand(...):  # Review Focus 4
    # after the stop, a person re-adds the tag with no progress comment; approve → claim_lost again naming "unknown owner"
def test_5xx_on_confirm_is_claim_sync_failed_and_run_goes_on(...):  # spec test (4)
    # fail("GET", "wit/workitems/42", 500) once → claim_sync_failed action "confirm"; the next phase edits the comment
def test_cancel_and_fail_release_at_once(...):  # spec test (5a)
    # cancel → tag gone, comment "cancelled"; a failing run → "stopped: failed"; claim_released reason as git's
def test_done_run_keeps_tag_until_merge_then_releases(...):  # spec test (5b)
    # done → tag kept; release_merged with PR open → kept, returns []; fake completes PR → returns ["ab-42"], comment "done: PR !1 merged"
def test_abandoned_pr_releases_with_closed(...):  # D14: comment "stopped: PR !1 closed without merging", reason "closed"
def test_release_merged_reads_at_most_ten_prs(...): ...  # 12 done Boards runs → 10 pr reads in one pass
def test_release_removes_recorded_tag_after_rename(...):  # Review Focus 5
    # claim with the default tag; change azure_boards.in_progress_tag to "other" in the pack; cancel → default tag removed, "other" never sent
def test_archive_releases_with_stopped_archived(...): ...
def test_azure_off_cancel_owes_then_sweep_releases(...):  # spec "Switches"
    # turn azure_devops off in the user file; cancel → host_write_pending what "boards_claim_release", target "AB#42"; fake sees no request;
    # turn it on, integrations_run.settle_pending → tag removed, claim_released
def test_git_release_merged_unchanged(...): ...  # existing git claim tests pass untouched (run test_claim_runs.py)
```
`test_integrations_run.py`: `test_reason_for_ado_errors` (`network`/`server`/`throttled` → unreachable, `auth` → refused).

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_azure_boards_run.py agentflow/tests/test_integrations_run.py` → FAIL.

- [ ] **Step 3: Implement** per spec §4 and §8. In `_sync`, after the existing `RELEASED_BY`/archived, `lost` and
`released` handling and the `(phase, want)` check, a `where == "boards"` row calls `claims_boards.confirm(cfg, repo, row,
run=run.id, phase=phase, status=want, pr=<pr_ref of the last pr_opened>)`: `AdoError`/`OSError` → `claim_sync_failed`
(`action: "confirm"`, error redacted and cut), `True`; `lost` → `_lose`; `reposted` → `claim_comment_posted` then
`claim_advanced` (`sha: ""`, `comment`); `ok` → `claim_advanced`. `release_run` checks a Boards row before
`github_off`: `azure_off` → `owe(run, "azure_devops", "boards_claim_release", "AB#N", reason=reason)`; else
`claims_boards.release(..., final=final_line(reason, pr))`. `release_merged` splits candidates by `where`: the git branch
keeps its `backlog_path`/`github_off` guards; the Boards branch releases ended runs with their reason and, for `done` runs,
reads `pr_merge_state` (at most `BOARDS_MERGE_READS_MAX` per pass; a `HostError` skips the run this pass) and releases on
`MERGED` (`merged`) or `CLOSED` (`closed`). Every Boards event carries `where: "boards"`.

- [ ] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_claim_runs.py agentflow/tests/test_claims.py agentflow/tests/test_backlog_runs.py` → PASS. Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Keep a Boards claim with its run and release it at the end"`

**Depends on:** Task 8

---

### Task 10: `issue_status` on Azure Boards

**Files:**
- Modify: `agentflow/issue_status.py:32-166` (`_host` drops the `UnbuiltTracker` branch; Boards branches in `mark`, `release`, `link`)
- Modify tests: `agentflow/tests/test_issue_status.py:709-716` (`test_tracker_unsupported_once` becomes a Boards claims-off test), `agentflow/tests/test_switches.py:313` (no `tracker_unsupported`)
- Test: `agentflow/tests/test_issue_status.py`, `agentflow/tests/test_azure_boards_run.py`

**Interfaces:**
- Consumes: Task 4 `AzureTracker` (`add_label`, `remove_label`, `comment`, `link_pr`, `read_item`, `move`, `patch_item`); Task 8 `state["claim"]["where"]`; Task 3 `cfg.azure_boards.in_progress_tag`.
- Produces: `issue_marked` (`label` = the tag), `work_item_moved`/`work_item_not_moved` from `mark` with claims off, `issue_linked` (`how` = `relation`|`present`).

- [ ] **Step 1: Write the failing tests**

```python
def test_mark_claims_on_writes_nothing(...):  # row where boards → issue_marked(label=tag, commented=True); no new request
def test_release_claims_on_does_nothing(...): ...
def test_claims_off_marker_move_and_one_comment(...):  # spec test (9)
    # backlog.claims false: tag added (no refusal when present), state moved in its own patch with test /rev, one start comment
    # "The `agentflow:in-progress` tag comes off when the run ends." never edited; at the end the tag is removed
def test_claims_off_empty_tag(...): ...  # in_progress_tag "" → no tag, no comment; state moved; PR linked
def test_link_adds_relation_once_on_github_forge(...):  # spec test (8)
    # GitHub forge + Boards tracker: PR body has "Fixes AB#42"; one add /relations/- Hyperlink; a second link() adds none
def test_link_epic_on_boards_uses_relation(...): ...  # an epic still gets the relation (a relation never completes an item)
def test_boards_failures_are_issue_status_failed(...): ...  # 500 on every call → issue_status_failed events, run not stopped
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_issue_status.py agentflow/tests/test_azure_boards_run.py -k "mark or release or link or claims_off"` → FAIL.

- [ ] **Step 3: Implement** per spec §9. On Boards `mark` uses `cfg.azure_boards.in_progress_tag` (not
`issues.in_progress_label`); the start comment is the GitHub text with `tag` for `label`. The claims-off move: `read_item`,
`move`, `patch_item(n, item.rev, move.ops)` with one re-read on `conflict`, then `issue_status_failed`. `release` skips
when the run's claim row is `where: boards`. `link` on Boards always calls `link_pr`.

- [ ] **Step 4: Run to verify they pass** — same command, plus `PYTEST agentflow/tests/test_switches.py agentflow/tests/test_issue_status.py` → PASS. Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Mark, link and release a work item from issue_status"`

**Depends on:** Task 8

---

### Task 11: Complete linked work items on an Azure Repos auto-merge

**Files:**
- Modify: `agentflow/forge.py:155` (`merge(..., *, transition: bool = False)`), `agentflow/forge_github.py:334` (accept, ignore), `agentflow/forge_azure.py:800-807,859` (`_complete_body(..., transition)` sends `transitionWorkItems: transition`)
- Modify: `agentflow/auto_merge.py` (`transition`), `agentflow/ci_lane.py:656-657` (pass `transition=`)
- Test: `agentflow/tests/test_forge_azure.py`, `agentflow/tests/test_azure_merge_run.py`, `agentflow/tests/test_auto_merge.py` (the pure `transition` test)

**Interfaces:**
- Consumes: Task 3 `cfg.azure_boards.complete_on_merge`; `feature_lane.work_item_for(params, cfg)`.
- Produces: spec C5; `auto_merge.transition(tracker, complete_on_merge, work_item, epic) -> bool` (True only for
  `"azure_boards"`, `True`, a non-empty work item, not epic).

- [ ] **Step 1: Write the failing tests**

```python
def test_transition_rule():
    assert transition("azure_boards", True, "42", False) is True
    for args in (("github", True, "42", False), ("azure_boards", False, "42", False),
                 ("azure_boards", True, None, False), ("azure_boards", True, "42", True)):
        assert transition(*args) is False
def test_complete_body_sends_transition(...): ...  # forge_azure: transition=True → body["completionOptions"]["transitionWorkItems"] is True; default False
def test_github_merge_ignores_transition(...): ...  # merge_args unchanged with transition=True
def test_auto_merge_completes_work_items(...):  # spec test (10), in test_azure_merge_run.py with item 42 and backlog.claims false
    # state.completions[-1]["completionOptions"]["transitionWorkItems"] is True; with complete_on_merge false, or an epic: False
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_forge_azure.py agentflow/tests/test_azure_merge_run.py -k "transition or complete"` → FAIL.

- [ ] **Step 3: Implement**: `ci_lane` computes `transition(self.cfg.hosts.tracker, self.cfg.azure_boards.complete_on_merge,
work_item_for(params, self.cfg), bool(params.get("issue_epic")))` from the run's params and passes it by keyword.

- [ ] **Step 4: Run to verify they pass** — same command plus `PYTEST agentflow/tests/test_azure_merge_run.py agentflow/tests/test_forge.py` → PASS. Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Complete linked work items when an Azure Repos merge is allowed to"`

**Depends on:** Task 3

---

### Task 12: `agentflow backlog release --work-item N`

**Files:**
- Modify: `agentflow/backlog.py:1426-1460` (`release_item(cfg, repo, item_id, *, work_item=None)`)
- Modify: `agentflow/flow.py:983-984` (pass `work_item=args.work_item`), `:1502-1504` (a required mutually exclusive group: positional `id` with `nargs="?"` and `--work-item`)
- Test: `agentflow/tests/test_backlog_cli.py`, `agentflow/tests/test_azure_boards_run.py`

**Interfaces:**
- Consumes: Task 7 `claims_boards.release_item`; Task 5 `intake.issue_number(..., boards=True)`; Task 8 row fields.
- Produces: spec C10's `backlog.release_item(cfg, repo, item_id, *, work_item=None) -> list[str]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_release_work_item_needs_boards(...): ...  # GitHub tracker → Refused("--work-item needs an azure_boards tracker"), exit 1 "error: …"
def test_release_id_and_work_item_exclusive(...): ...  # both, or neither → SystemExit(2)
def test_release_work_item_lines(...): ...  # C8's held / no-progress / untagged lines; failure → "could not free the claim on AB#42: server"
def test_release_backlog_item_with_issue_on_boards(...): ...  # `release demo` where demo has issue: 42 → the work item path, no git ref call
def test_release_work_item_frees_held_item_and_run_stops(...):  # spec test (6)
    # during a run (on_start hook) release --work-item 42 → line "run <id> holds this claim here: its next change stops it with claim_lost";
    # the run stops claim_lost at its next phase
def test_release_work_item_without_backlog_pack(...): ...  # a `specs` work source still releases (whatever the kind)
```

- [ ] **Step 2: Run to verify they fail** — `PYTEST agentflow/tests/test_backlog_cli.py agentflow/tests/test_azure_boards_run.py -k release` → FAIL.

- [ ] **Step 3: Implement**: with `work_item`, or an `item_id` whose item has `issue:` on a Boards tracker, skip
`_backlog_path`, call `claims_boards.release_item`, turn `AdoError`/`ValueError` into `Refused(f"could not free the claim on
AB#{n}: {kind}")` (`kind` = `AdoError.kind`, or the `ValueError`'s text for a bad number), then append the existing local-run
lines for runs whose row is `where: boards`, `work_item == n`, unreleased and not lost.

- [ ] **Step 4: Run to verify they pass** — same command, plus `PYTEST agentflow/tests/test_backlog_cli.py` → PASS (git release unchanged). Ruff.

- [ ] **Step 5: Commit** — `git commit -m "Free a work item's claim by hand with backlog release --work-item"`

**Depends on:** Task 9

---

### Task 13: Docs, changelog and version

**Files:**
- Modify: `CLAUDE.md` (host-seams paragraph: A6 — `tracker_azure.py`, `claims_boards.py`, `ado_html.py`; `claim_sync.place`; the Azure client allow list), `ARCHITECTURES.md` (§5 tracker and claims rows), `docs/agentflow-playbook.md` (§7/§8 a run from a work item; §12 `claim_lost` and the start refusals on Boards; :709 drop "reading an Azure Boards work item with `--issue` is still refused"; §16 `backlog release --work-item`), `docs/specs/agentflow-azure-devops-proposal.md` (Rollout row A6 shipped; `backlog release --work-item N` moved from A7 to A6)
- Modify: `CHANGELOG.md` (`Added` under `[Unreleased]`, then the release rename), `pyproject.toml:7`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_packaging.py`, `agentflow/tests/test_portability.py`

**Interfaces:**
- Consumes: every earlier task.
- Produces: version `3.68` (or past `main`).

- [ ] **Step 1: Edit the docs** listed above. Changelog line: `- Azure Boards: \`agentflow run <lane> --issue N\` (or \`--work-item N\`) reads work item N, claims it on the item (the \`azure_boards.in_progress_tag\` tag and its in-progress state, under a revision test), keeps one progress comment current at every phase, links the PR, completes it on an Azure Repos auto-merge (\`azure_boards.complete_on_merge\`), and releases it at the end or at the PR's merge; \`agentflow backlog release --work-item N\` frees one by hand.`
- [ ] **Step 2: Bump the version**: `pyproject.toml` and `pack.ENGINE_VERSION` to `3.68`; rename `## [Unreleased]` to `## [3.68] - <today>` and add an empty `## [Unreleased]` above it. If `main` holds `3.68`, bump past it.
- [ ] **Step 3: Verify** — `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_explain_golden.py` → PASS; `bin/agentflow validate` → `0 warnings`; `uvx ruff@0.17.4 check .` → `All checks passed!`; then the full suite `PYTEST agentflow/tests` → PASS.
- [ ] **Step 4: Commit** — `git commit -m "Document Azure Boards runs and release 3.68"`

**Depends on:** Task 9, Task 10, Task 11, Task 12
