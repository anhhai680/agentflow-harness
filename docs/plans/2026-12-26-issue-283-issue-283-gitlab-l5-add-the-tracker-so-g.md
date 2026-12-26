# Issue 283 (GitLab L5): the tracker, so GitLab issues become cards and start runs — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** On a GitLab repository, open issues become Backlog cards with their blockers, an issue starts a run, and the run labels, comments on, links and releases that issue and files its open findings as issues.

**Architecture:** `gitlab_issues.py` holds every rule about an issue's shape, URL, confidentiality and blocker age as pure functions. `tracker_gitlab.py` sends the requests and shares `origin`, connection and token code with the forge through a base class in `gitlab_repo.py`. The engine reaches both only through `tracker.for_repo`. What only GitLab needs on the MR side (the "won't close" line, the check before the first push) sits in a new `Executor` mixin, `issue_link_lane.py`.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-283.md`. Contracts C1–C12 are the interface to build, and their texts are copied exactly. Each task names the sections it implements; read those first.

**Security:** issue text is untrusted, a confidential issue must never be published, and `intake.py` is on the pack's security overlay. Build and review every task with `security-and-hardening`, and review the whole change with the `security-auditor` agent. The overlay doesn't list the GitLab paths yet (spec "For a person to do"), so don't wait for it to trigger.

## Global Constraints

- Never close, reopen, edit the text of, or delete an issue. Writes go only to the run's own issue and to the finding just filed. Never follow a URL from a reply.
- `confidential` counts as open only when it is exactly `false`. No setting lifts that rule.
- `comment` and `file_finding` are never sent twice. No text of a reply reaches an error, an event or the log.
- Every text sent goes through `gitlab_text`. Every fixed text is a constant and is compared whole, never by a part of it.
- GitHub, GitHub Enterprise and Azure behaviour and texts stay as they are, and their tests pass without edits. The one exception is the patch target in `test_ci.py` (Task 7).
- `gitlab_http` and `gitlab_auth` are imported only by `doctor_gitlab.py`, `forge_gitlab.py`, `git_auth.py`, `gitlab_repo.py` and `tracker_gitlab.py`. No GitLab run calls `gh`. With both GitLab switches off no GitLab actor module is loaded, so each import of one is inside the GitLab branch.
- A token is never in argv, a message, a `repr`, an event, a log, or an agent's or gate's environment. Test tokens are obviously fake. No test reaches a real host.
- Stdlib + `pyyaml` only. No project name in the engine. No new config key, event type or stop kind. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- These files may not grow: `backlog.py` (2170), `feature_lane.py` (1950), `dashboard.py` (1886), `pipeline.py` (1311), `module_queue.py` (1310), `ci_lane.py` (1000). `test_backlog.py` is over 1,000 lines too, so new tests go in new files. Check with `git diff --numstat 8b47b3c8`.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`.
- Never run the full suite. Never commit: the runner does. Each task ends with its own tests, `uvx ruff@0.17.4 check .` (`All checks passed!`) and the `portability` gate:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
- Below, "pytest `<files>`" means `uv run --no-project --with pyyaml --with pytest pytest <files, each under agentflow/tests/> --import-mode=prepend -q`, and "the closing checks" means ruff and the gate above.
- Line numbers are those of `8b47b3c8`.

## Review Focus

1. **The description can't be rewritten after a `mention`** (GitLab answers 500, or the runner dies in between). The run goes on, and the ready MR still says that someone has to close the issue by hand. (Task 7)
2. **A project whose issues are switched off or not readable** (403 or 404 on the list). The board keeps its last list with a note, and `--module` runs still start. (Task 6)
3. **`origin` moved, or the cache file was edited:** cached GitHub cards on a GitLab repository, or a `deps_at` in the future. No link to another host is shown, no blocker counts as free, and the refresh doesn't fail. (Task 6)
4. **A project path in another letter case** in `origin` than in GitLab's replies. A blocker in the same project is still "this repository", not another one. (Task 3)
5. **A scoped label with a space**, `status::in progress`, as the in-progress label. It is sent unchanged, set and taken off. (Tasks 1, 4)

## File Structure

**New modules** (`agentflow/`):

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `gitlab_repo.py` | One GitLab repository: exact `origin`, connection, token, and reading a merge request | C7: `GitLabRepo(repo, cfg)`, three texts, three helpers | `forge_gitlab.py` (Task 1), `tracker_gitlab.py` (Task 4), nothing else |
| `gitlab_issues.py` (pure) | Every decision about an issue: shapes, URLs, the confidential rule, which cards are due | C2. None raises; `None` is a refused reply | `finding_issues.py` (Task 2) and `issue_cards.py` (Task 3), both inside a GitLab branch; `tracker_gitlab.py` (Task 4) |
| `issue_cards.py` | Turns issue rows into cards on any host, and refreshes GitLab's blockers | C8: `IssueHost`, `GITHUB_HOST`, `host_for`, the moved helpers; `with_blockers` | `backlog.py` (Tasks 3, 6) |
| `issue_link_lane.py` | What a run does around its MR for a GitLab issue: link, note, check before the first push | C10: `IssueLinkLane`, `unclosed_line` | `lanes.py`, `feature_lane.py` (Task 7) |

`gitlab_issues.py` is the deep part: the tracker reads and sends, and every judgement is made there and tested with plain values. `gitlab_repo.py` passes the deletion test, because without it the exact-host rules would exist twice. `issue_cards.py` never imports `backlog.py`, and `issue_link_lane.py` never imports `feature_lane.py`.

**Changed modules:**

| File | Change | Task |
|---|---|---|
| `forge_gitlab.py` | subclasses `GitLabRepo`; keeps the moved texts as imports | 1 |
| `gitlab_text.py` | `label`, `labels` (C11) | 1 |
| `finding_issues.py` | `filed_number` (C12) | 2 |
| `backlog.py` | the helpers move out, the host is passed in; then the refresh and the GitLab texts | 3, 6 |
| `tracker_gitlab.py` | `GitLabTracker`, `tracker_for`; then the placeholder goes | 4, 5 |
| `integrations.py` | C9's texts; `GITLAB_NO_ISSUES` and `GITLAB_NO_FINDINGS` go; `issue_cards_on` | 4, 5, 6 |
| `tracker.py`, `integrations_run.py`, `issue_status.py`, `finding_issue_lane.py`, `pipeline.py` | the refusals go; the owed label (C5) | 5 |
| `dashboard.py`, `module_queue.py` | issue cards on GitLab; one text | 6 |
| `feature_lane.py`, `ci_lane.py`, `lanes.py` | the mixin and its calls | 7 |
| `config_validate.py`, `config_validate_gitlab.py`, `config_validate_hosts.py` | Design §9 | 8 |
| `pack.py`, `pyproject.toml` | the version | 10 |

**New tests:** `test_gitlab_issues.py` (Task 2), `test_issue_cards.py` (Task 3), `test_gitlab_cards.py` (Task 6), `test_issue_link_lane.py` (Task 7), `test_gitlab_issue_run.py` (Task 9). `test_tracker_gitlab.py` is rewritten over Tasks 4 and 5.

## Readings of the spec

The first two were answered while planning. The others are places the spec leaves open. None adds or changes a contract.

1. **`POST /api/backlog/start` keeps answering 202** on every host. C3's table says 200, which is wrong; Task 10 corrects it.
2. **`test_ci.py:429` patches `ci_lane.link`**, a name that moves to `issue_link_lane`. Only the patch changes and every assertion stays. `finish` now calls the same name, so the test's fake `link` hands the calls made before `finish`'s `step_finished` straight to `issue_status.link` without counting them. Task 10 corrects the success criterion that says every existing test passes unchanged.
3. **The rewrite after a `mention`** uses `write_pr_body(early=…)`. It is early while the newest `pr_opened` or `pr_updated` event is an early `pr_opened`, so a draft keeps its "review is still running" line. A `mention` is this call's own when the run had no `issue_linked` event before `link` and has one with `how: mention` after it.
4. **`BODY_UNREADABLE`** is also the error of a note or a finding whose file can't be read.
5. **The commit before Task 5** has the new tracker without a caller: `tracker.for_repo` still returns the placeholder. That keeps Task 4 reviewable alone.
6. **A URL longer than `REF_URL_MAX` (512)** still counts as unreadable on GitLab, although a path may have up to 512 characters. The blocker list is then unknown, never empty.

---

### Task 1: The shared GitLab base, and label text

**Depends on:** none
**Parallel group:** A

**Spec:** C7, C11, Design §1.

**Files:**
- Create: `agentflow/gitlab_repo.py`
- Modify: `agentflow/forge_gitlab.py:21-187`, `:330`; `agentflow/gitlab_text.py`
- Test: `agentflow/tests/test_host_seams.py:355-364`, `agentflow/tests/test_gitlab_text.py`

**Interfaces:**
- Consumes: `gitlab_http.get`, `gitlab_auth.token`, `integrations_run.gitlab_connection_for`.
- Produces: `gitlab_repo.GitLabRepo(repo: Path, cfg: Config)` with `name`, `_remote()`, `_where()`, `_session()`, `_project()`, `_web_path(remote)`, `_mrs(*more)`, `_iid(url)`, `_read(…)` and `pr_url_pattern(…)`, each with today's signature; `NOT_GITLAB_ORIGIN`, `OTHER_PROJECT_URL`, `BODY_UNREADABLE`; `_refused()`, `_positive(value)`, `_read_body(path)`; `gitlab_text.label(name: str) -> Safe`, `gitlab_text.labels(names: Sequence[str]) -> Safe`.

- [x] **Step 1: Write the failing tests**

```python
# added to test_gitlab_text.py
@pytest.mark.parametrize("name", ["bug", "/close", "status::in progress", "Đang làm", "agentflow:in-progress"])
def test_a_label_is_sent_as_it_is(name):
    assert label(name) == name and type(label(name)) is Safe

@pytest.mark.parametrize("name", ["", "a,SECRET", "a\nSECRET", "a\rSECRET", "a\x00SECRET", "a\x7fSECRET", None, 7])
def test_a_label_gitlab_would_split_is_refused(name):
    for call in (lambda: label(name), lambda: labels(["ok", name])):
        with pytest.raises(ValueError) as err:
            call()
        assert "SECRET" not in str(err.value)

def test_labels_are_joined():
    assert labels(["/a", "b c"]) == "/a,b c" and type(labels(["/a"])) is Safe
```

In `test_host_seams.py`: the expected set of `test_only_these_modules_import_the_gitlab_client` gains `gitlab_repo.py`, and a new `test_only_the_two_adapters_import_gitlab_repo` collects the engine modules that import `gitlab_repo` and asserts `found <= {"forge_gitlab.py", "tracker_gitlab.py"}` and `"forge_gitlab.py" in found`.

- [x] **Step 2: Run them.** pytest `test_gitlab_text.py test_host_seams.py`. Expected: FAIL (no `label`, no `gitlab_repo.py`).
- [x] **Step 3: Add `label` and `labels`** to `gitlab_text.py`. `labels` calls `label` for each name and wraps the join in `Safe`. An empty `names` is a `ValueError`.
- [x] **Step 4: Move the code** into `gitlab_repo.py` unchanged, with what it needs (`_IID`, `_ID_MAX`, `_TAIL`, `_NOTHING`). `class GitLabForge(GitLabRepo)` drops its own `__init__` when nothing else is left in it. `forge_gitlab` imports the three texts and the helpers it uses; a text it only re-exports is imported as `X as X`, which passes F401.
- [x] **Step 5: Run** pytest `test_gitlab_text.py test_host_seams.py test_forge_gitlab.py test_gitlab_pipelines.py`. Expected: PASS, with `test_forge_gitlab.py` unedited (`git diff --stat` doesn't list it).
- [x] **Step 6: The closing checks.**

---

### Task 2: The pure rules of an issue

**Depends on:** none
**Parallel group:** A

**Spec:** C2, C3, C8 (`due`, the shape of the two lists), C12, Design §1, §3, §4.

**Files:**
- Create: `agentflow/gitlab_issues.py`, `agentflow/tests/test_gitlab_issues.py`
- Modify: `agentflow/finding_issues.py:150-168`

**Interfaces:**
- Consumes: the stdlib only.
- Produces: C2's names with exactly its signatures; `finding_issues.filed_number(state: Mapping[str, object], url: str) -> str | None`, which imports `gitlab_issues` inside its GitLab branch.

- [x] **Step 1: Write the failing tests** in `test_gitlab_issues.py`

```python
WEB = "https://gitlab.com/fabrikam/platform/api"
RAW = {"iid": 7, "title": "T", "description": None, "state": "opened", "labels": ["bug"], "confidential": False,
       "issue_type": "issue", "web_url": "https://evil.example/x"}
NOW = datetime(2026, 12, 26, 12, 0, tzinfo=UTC)

def test_only_exactly_false_is_open_to_all():
    assert is_open_to_all({"confidential": False})
    for reply in ({}, *({"confidential": odd} for odd in (True, None, 0, "", "false", []))):
        assert not is_open_to_all(reply)

def test_an_issue():
    assert issue(RAW, 7, WEB) == {"title": "T", "body": "", "url": f"{WEB}/-/issues/7", "labels": [{"name": "bug"}]}

@pytest.mark.parametrize("change", [{"iid": 8}, {"iid": True}, {"iid": "7"}, {"title": None}, {"description": 3},
                                    {"state": "locked"}, {"labels": "bug"}, {"labels": [{"name": "bug"}]}])
def test_an_odd_issue_is_refused(change):
    assert issue({**RAW, **change}, 7, WEB) is None

@pytest.mark.parametrize("url, found", [
    ("https://gitlab.com/a/b/-/issues/7", ("a/b", "7")), ("https://GITLAB.com/a/b/c/d/-/work_items/7", ("a/b/c/d", "7")),
    ("https://gitlab.com/a/b/-/issues/07", None), ("https://gitlab.com/a/b/-/issues/12345678901", None),
    ("https://gitlab.com/a/-/issues/7", None), ("http://gitlab.com/a/b/-/issues/7", None),
    ("https://gitlab.com:8443/a/b/-/issues/7", None), ("https://u@gitlab.com/a/b/-/issues/7", None),
    ("https://gitlab.com/a/b/-/issues/7?x=1", None), ("https://gitlab.com/a/b/-/issues/7#n", None),
    ("https://gitlab.com.evil.example/a/b/-/issues/7", None), ("https://gitlab.com/a/b/-/issues/7\n", None),
    ("https://gitlab.com/a/b/-/issues/٧", None)])
def test_any_url(url, found):
    match = any_url("gitlab.com").fullmatch(url)
    assert (match and match.groups()) == found
```

  Then, by name and assertion:
  - `test_own_url`: this project's URL gives the number in group 1, in either form and any letter case; the project path is escaped (`a.b/c` doesn't match `axb/c`).
  - `test_state`: `opened` → `OPEN`, `closed` → `CLOSED`, a confidential issue too; another `iid` or word → None.
  - `test_card_rows`: from a list with one good row and one row each that is confidential, has no `confidential`, is `closed`, is an `incident`, lacks the label, has an odd title, or is no object, only the good one is left, as `{"number": 7, "title", "url", "labels"}` with the built URL. `label="BUG"` matches `bug`; `label=None` asks for none; a reply that is no list is None.
  - `test_blockers`: `is_blocked_by` fills `blockedBy`, `blocks` fills `blocking`, `relates_to` neither; a node is `{"number", "url", "state"}` with the URL rebuilt; `totalCount` is the length. A link on another host or with an odd `iid` is a node with URL `""` in its list; an unknown `link_type` is one in both. A reply that is no list is None.
  - `test_closes`: true only when `iid` and `project_id` both match; the same number in another project is False; no list is None; booleans never match.
  - `test_due`: with cards 1–6 and cached rows for 2 (599 s old), 3 (601 s), 4 (`deps_at` one hour ahead), 5 (`deps_at: 7`) and 6 (3 hours old, `deps_complete` true), the answer is `["1", "4", "5", "6", "3"]`. A row 10 s old with `deps_complete: false` is due. Exactly 600 s is fresh. A time without a zone counts as unusable.
  - `test_filed_number`: `{"gitlab_host": "gitlab.contoso.com"}` with `https://gitlab.contoso.com/a/b/c/-/issues/12` → `"12"`, and None for a `github.com` or `gitlab.com` URL; `{}` and `{"ghe_host": H}` give what `issue_url` gives today; an odd URL is None.
- [x] **Step 2: Run it.** pytest `test_gitlab_issues.py`. Expected: FAIL (no module).
- [x] **Step 3: Implement `gitlab_issues.py`.** `BLOCKERS_EVERY_S = 600`, `PROJECT_MAX = 512`; all patterns with `re.ASCII`, the two URL ones with `re.IGNORECASE` too. Labels are compared NFC-normalised and case-folded, as `backlog._fold` does (import nothing from it).
- [x] **Step 4: Implement `filed_number`.** The `gitlab_host` branch uses `any_url(host)` and group 2.
- [x] **Step 5: Run** pytest `test_gitlab_issues.py test_finding_issues.py`. Expected: PASS.
- [x] **Step 6: The closing checks.**

---

### Task 3: Card parsing leaves `backlog.py` and learns its host

**Depends on:** Task 2
**Parallel group:** B

**Spec:** C8 (`IssueHost`, `host_for` and the parameters), Design §3.

**Files:**
- Create: `agentflow/issue_cards.py`, `agentflow/tests/test_issue_cards.py`
- Modify: `agentflow/backlog.py:86-100`, `:265` (`_one_line`), `:483-604`, `:728-760`, `:897-901`, `:1092`, `:2160`

**Interfaces:**
- Consumes: `gitlab_issues.own_url`, `any_url`, `PROJECT`, `PROJECT_MAX`.
- Produces: `issue_cards.IssueHost`, `GITHUB_HOST`, `UNKNOWN_GITLAB`, `UNKNOWN_TRUNCATED_GITLAB`, `host_for(cfg: Config, repo: Path) -> IssueHost`; `_here(url, host=GITHUB_HOST)`, `_parse_refs(field, here, host=GITHUB_HOST)`, `_cached_refs(value, host=GITHUB_HOST)`, `_parse_issues(cfg, reply, *, with_deps=True, host=GITHUB_HOST)`; `backlog._synced(cfg, state, host=GITHUB_HOST)`. `backlog` still offers every moved name.

- [x] **Step 1: Write the failing tests** in `test_issue_cards.py`
  - `test_github_is_the_default_host`: `GITHUB_HOST == IssueHost("GitHub", ISSUE_URL, ISSUE_REF_URL, REPO_NAME, REPO_MAX, UNKNOWN_TRUNCATED)`, and `host_for` returns that object for a GitHub, a GitHub Enterprise and an Azure Boards pair without reading `origin` (patch `integrations_run._origin_url` to fail).
  - `test_host_for_gitlab` (both kinds, a nested project): `name == "GitLab"`, `own` matches this project only, `ref` any project of the host, `truncated == UNKNOWN_TRUNCATED_GITLAB`; no token is read (patch `gitlab_auth.token` to fail).
  - `test_an_origin_on_another_host_matches_nothing`: for a GitHub `origin`, for none, and for a user file that can't be read (`layers.LayerError`), nothing raises and neither pattern matches any issue URL.
  - `test_refs_on_gitlab`: a blocker in the same project gives `repo: None`; one in `other/deep/project` gives that path; one on another host makes the list `UNKNOWN_BAD`; more nodes than `REFS_MAX` gives `UNKNOWN_TRUNCATED_GITLAB`; None gives `UNKNOWN_BAD`.
  - `test_the_projects_letter_case_does_not_matter` (Review Focus 4): with `here="Fabrikam/API"`, a blocker at `https://gitlab.com/fabrikam/api/-/issues/3` has `repo: None`.
  - `test_cached_refs_are_checked_with_the_hosts_pattern`: a ref with `repo: "a/b/c"` is kept on GitLab and refused on GitHub.
  - `test_both_new_notes_survive_the_cache`: `UNKNOWN_REASONS` holds both, and `_synced` returns a card that has either note unchanged.
- [x] **Step 2: Run it.** pytest `test_issue_cards.py`. Expected: FAIL (no module).
- [x] **Step 3: Move** the constants `ISSUES_MAX` to `UNKNOWN_REASONS` (`:90-101`, without `ALL_ISSUES`) and `_one_line`, `_fold`, `_clean_title`, `_here`, `_parse_refs`, `_cached_refs`, `_parse_issues`. Then add the `host` parameter and use its fields in place of the constants. `host_for` parses `origin` as `GitLabRepo._remote` does and catches `layers.LayerError`; it imports `gitlab_issues` inside the GitLab branch.
- [x] **Step 4: In `backlog.py`,** import the moved names back (`X as X` for one only tests use) and pass `host_for(cfg, repo)` in `_taken_now`, `_picture` and `_recheck_after`; `_synced` uses `host.own` for a card's URL.
- [x] **Step 5: Run** pytest `test_issue_cards.py test_backlog.py test_backlog_boards.py`. Expected: PASS, the last two unedited. `backlog.py` is shorter than 2170 lines.
- [x] **Step 6: The closing checks.**

---

### Task 4: `GitLabTracker`

**Depends on:** Task 1, Task 2
**Parallel group:** B

**Spec:** C1, C4, C8 (`read_blockers`), C9, the request table in "Contracts this module needs", Design §1, §6 steps 1–2, §8.

**Files:**
- Modify: `agentflow/tracker_gitlab.py`, `agentflow/integrations.py:85` (add C9's six texts), `agentflow/tests/fake_gitlab.py`, `agentflow/tests/gitlab_fixture.py:85-101` (`clock` also patches `tracker_gitlab`)
- Test: `agentflow/tests/test_tracker_gitlab.py`, `agentflow/tests/test_host_seams.py:363`

**Interfaces:**
- Consumes: `GitLabRepo`, `gitlab_text.label`/`labels`/`safe`/`title`, `gitlab_issues`, `tracker.Filing`, `tracker.Filed`.
- Produces:
  - `tracker_gitlab.tracker_for(repo: Path, cfg: Config) -> GitLabTracker`; the methods of C1; `read_blockers(numbers: Sequence[str], *, seconds: float = 30) -> dict[str, dict]`.
  - `integrations.GITLAB_CONFIDENTIAL`, `GITLAB_ISSUE_NOT_FOUND`, `GITLAB_BAD_LABEL`, `GITLAB_MR_PREPARING`, `GITLAB_NOT_PUSHED`, `GITLAB_WONT_CLOSE`.
  - On `FakeGitLab`: `add_issue(iid: int, **change) -> dict` (an open, non-confidential `issue` by default) into `issues: list[dict]`, each with `notes: list[str]`; `links: dict[int, list[dict]]`; `labels: list[dict]`; `closes: list[dict] | None` (None: each `Closes #N` in the MR description that names a stored issue); `unprepared: int` (how many more MR reads show `prepared_at: null`).

- [x] **Step 1: Teach the fake server** `issues`, `issues/:iid`, `issues/:iid/links`, `issues/:iid/notes`, `labels` and `merge_requests/:iid/closes_issues`. The list honours `state`, `issue_type`, `confidential`, `labels` and paging. `add_labels` creates a missing label. An unknown `iid` is a 404. Leaving the `with` block fails after a `DELETE` on an issue, a `state_event`, a `PUT` on an issue with any key but `add_labels` or `remove_labels`, or a `title`, `description` or `body` with a line that starts with `/`.
- [x] **Step 2: Write the failing tests** in `test_tracker_gitlab.py`, on both kinds of host, through `tracker_gitlab.tracker_for`. Keep the placeholder's tests until Task 5. Each checks the request's method, path, query and body against the spec's table.
  - `test_it_reads_nothing_at_construction`: no `origin`, user file, token or request; `name`, `finding_format`, `ref_prefix` as in C1.
  - `test_issue`, `test_issue_state` (a confidential one too), `test_status_facts`: C1's shapes. `"007"` asks for issue 7. An issue with a null description and no labels gives `""` and `[]`. When only the links fail, `blockedBy` is None and nothing raises.
  - `test_a_confidential_issue_is_refused`: `issue` and `issue_status_facts` raise a `HostError` whose text is `GITLAB_CONFIDENTIAL` filled in, for `confidential: True` and for a reply without the field; the title `SECRET-TITLE` isn't in it, and no links are read.
  - `test_a_404_says_not_found_here_only`: `GITLAB_ISSUE_NOT_FOUND` from those two methods; every other method's 404 text doesn't hold `not found`.
  - `test_open_issues`: one request with exactly the table's query; `limit=500` sends `per_page=100`; `label=None` sends no `labels`; a confidential row that the server returns anyway (scripted with `reply`) is dropped; returns `(rows, False)`.
  - `test_labels`: `status::in progress` and `/close` are sent unchanged, set and taken off; `create_label` sends `#6699cc`, counts 409 as success and raises on 412; a label with a comma is `GITLAB_BAD_LABEL`, not a `ValueError`, with no token read and no request.
  - `test_comment_is_escaped_and_sent_once`: a `/close` line arrives escaped; after a 500 there is one `POST`; an unreadable file is `BODY_UNREADABLE`.
  - `test_link_pr`: `keyword` when `closes_issues` lists the issue; `mention` when it doesn't, and when the number is listed for another `project_id`. With `unprepared=3` the sleeps are `[1, 2, 4]` and the answer is right; with `unprepared=4` it raises `GITLAB_MR_PREPARING` and never read `closes_issues`. Another project's URL is `OTHER_PROJECT_URL` with no token read.
  - `test_file_finding`: a title with a line break and a body with `/close` arrive safe; `labels` is left out when there are none; the URL is built, not taken from the reply; the `relates_to` link is posted on the new issue with an integer `target_issue_iid`; no `Filing.parent` gives `link == "none"`; a refused link gives `failed` with a fixed reason and one create; a reply with `iid: true` raises and one create was sent.
  - `test_closing_line`: `Closes #7`, `Related to #7` for an epic, no request.
  - `test_read_blockers`: links of both types for cards in the given order; a 404 and an odd reply give `{"blockedBy": None, "blocking": None}` and the round goes on; on a 429, a 401, a 500 and a network error the card and all after it are missing, and no later card is asked; with a clock past `seconds` the rest is missing; no case raises, no `origin` included (the answer is `{}`).
  - `test_the_errors_before_a_token`: `NOT_GITLAB_ORIGIN`, then `NO_GITLAB_CONNECTION_LINE[kind]`, in that order, with `gitlab_auth.token` patched to fail the test.
  - `test_no_reply_text_and_no_token_in_an_error`: every method against a 400 whose body holds `SECRET-REPLY`: neither it nor the token is in `str`, `repr` or `__cause__`.
  - `test_host_seams.py`: the client list gains `tracker_gitlab.py`.
- [x] **Step 3: Run them.** pytest `test_tracker_gitlab.py test_host_seams.py`. Expected: the new ones FAIL (no `tracker_for`).
- [x] **Step 4: Implement.** Resolve `origin` and the connection first (`_where()`), then check the URL or label, then open `_session()`. The retry pauses are `(1, 2, 4)` through the module's own `time`. A label's 404 and 409 are read from `GitLabError.kind` and `.status`.
- [x] **Step 5: Run** pytest `test_tracker_gitlab.py test_host_seams.py test_forge_gitlab.py test_gitlab_run.py`. Expected: PASS.
- [x] **Step 6: The closing checks.**

---

### Task 5: Switch it on: an issue starts a run and is marked and released

**Depends on:** Task 4

**Spec:** C1 (errors at a start), C3, C5, "What this changes in earlier contracts", Design §2, §5, §8.

**Files:**
- Modify: `agentflow/tracker.py:105-111`, `:141-150`; `agentflow/tracker_gitlab.py` (the placeholder goes); `agentflow/integrations.py:85-86`; `agentflow/integrations_run.py:165-173`, `:272-280`; `agentflow/pipeline.py:161`, `:173`; `agentflow/issue_status.py:36-64`, `:84`, `:163`, `:172-206`, `:234`; `agentflow/finding_issue_lane.py:50-91`; `agentflow/tests/gitlab_fixture.py`
- Test: `agentflow/tests/test_tracker_gitlab.py`, `agentflow/tests/test_integrations_run_gitlab.py:196-244`, `:367-382`, `:524`, `agentflow/tests/test_gitlab_run.py:30`, `:349-360`

**Interfaces:**
- Consumes: `tracker_gitlab.tracker_for`, `integrations_run.gitlab_off(cfg, repo, run)`, `integrations_run.owe`.
- Produces: `integrations_run.start_line(cfg, repo) -> str | None`; `tracker.for_repo` returns `GitLabTracker` for both kinds; in `gitlab_fixture.py`, `issue_to_ship(flow, number: str = "7", acts: dict | None = None, on_start=None) -> tuple[Run, str]`, which is `to_ship` with the params `{"module": "demo", "issue": number}`.

- [ ] **Step 1: Write the failing tests**
  - `test_integrations_run_gitlab.py`:
    - `test_an_issue_is_read_before_anything_is_made` replaces `test_an_issue_is_refused`, on both hosts: `run feature --issue 5` for a confidential issue, for one without `confidential`, and for a 404 exits 1 with `error: <GITLAB_CONFIDENTIAL or GITLAB_ISSUE_NOT_FOUND for 5>`, `nothing_made(repo)`, no claim ref on `origin`, no `gh` call, and `SECRET-TITLE` nowhere in the output.
    - `test_explain_and_a_dry_run_ask_nothing`: the other two `ISSUE_COMMANDS` exit 0 with no request.
    - `test_an_issue_url_is_no_issue_number`: `--issue https://gitlab.com/fabrikam/app/-/issues/5` and the same on `evil.example` are refused with no request.
    - `start_line` takes two arguments at `:204` and `:214`. `test_an_issue_is_refused_on_the_page` is deleted; Task 6 tests the page's start.
    - The module list at `:524` gains `gitlab_repo` and `gitlab_issues`.
  - `test_tracker_gitlab.py`: the placeholder's tests go. `test_for_repo_returns_the_tracker` (both kinds; with the switch off it raises `HostOff(<kind>)` and `agentflow.tracker_gitlab` isn't imported). `test_mark_and_release`: the label is set and one comment is posted whose text is exactly the one `issue_status.mark` writes on GitHub; at the end the label is gone and `issue_released` is recorded.
    `test_a_release_with_gitlab_off_is_owed`, for the switch off, no connection, and `cfg=None`: one `host_write_pending` with `host=<kind>`, `what="issue_label_remove"`, `target="7"` and the label, no request and no `issue_status_failed`; a second `release` adds none; with the switch on again `integrations_run`'s sweep removes the label once and writes `issue_released`.
    `test_a_refused_removal_is_a_failure`: a 403 gives `issue_status_failed` with `action: release` and nothing owed.
  - `test_gitlab_run.py`: `test_an_open_finding_is_filed` replaces `test_an_open_finding_stops_after_the_draft`: the run ends `done`, one issue was created with the title and labels `finding_issues` gives, `finding_issue_opened` holds its number and URL, and a second pass files nothing.
- [ ] **Step 2: Run them.** pytest `test_integrations_run_gitlab.py test_tracker_gitlab.py test_gitlab_run.py`. Expected: the new ones FAIL.
- [ ] **Step 3: Implement.** Delete `UnbuiltGitLabTracker`, `tracker_unbuilt`, `GITLAB_NO_ISSUES`, `GITLAB_NO_FINDINGS`, every call of them, and `why` in `finding_issue_lane.py`. `integrations.UnbuiltTracker` and the `tracker_unsupported` row in `state.py` stay. `_ghe_owed` becomes `_owed_to(run: Run, cfg: Config | None) -> str | None`, the host kind a removal is owed to; the `except HostOff` branch of `release` takes the two GitLab kinds too. `Tracker.link_pr`'s docstring gains `mention` and that it raises while the host prepares the pull request. In `gitlab_fixture.py`, `_PACK` keeps `carry` and its comment no longer says "until L5".
- [ ] **Step 4: Confirm nothing is left.** `grep -rnE "UnbuiltGitLabTracker|tracker_unbuilt|GITLAB_NO_ISSUES|GITLAB_NO_FINDINGS" agentflow --include="*.py"` prints nothing.
- [ ] **Step 5: Run** pytest `test_integrations_run_gitlab.py test_tracker_gitlab.py test_gitlab_run.py test_issue_status.py test_finding_issue_lane.py test_integrations_run.py`. Expected: PASS, the last three unedited. `pipeline.py` didn't grow.
- [ ] **Step 6: The closing checks.**

---

### Task 6: Cards and their blockers

**Depends on:** Task 3, Task 5
**Parallel group:** C

**Spec:** C6, C8, Design §3, §4.

**Files:**
- Modify: `agentflow/issue_cards.py`; `agentflow/backlog.py:102-107`, `:651-662`, `:699-725`, `:822`, `:870-915`, `:919-930`, `:1046`, `:1849`; `agentflow/integrations.py:46`; `agentflow/dashboard.py:802-817`, `:840`, `:1403`; `agentflow/module_queue.py:177`
- Test: create `agentflow/tests/test_gitlab_cards.py`

**Interfaces:**
- Consumes: `GitLabTracker.open_issues`, `read_blockers`, `issue_status_facts`; `gitlab_issues.due`; `host_for`; `FakeGitLab.add_issue`, `links`.
- Produces: `integrations.issue_cards_on(hosts: Hosts, switches: Switches) -> bool`; `issue_cards.with_blockers(source: GitLabTracker, cards: list[dict], cached: Sequence[dict], host: IssueHost, now: datetime) -> list[dict]`, the cards with C8's lists, `deps_complete`, `deps_note` and `deps_at`; `backlog.TAKEN_GITLAB`, `backlog.ISSUE_RESPONSIBILITY_GITLAB = "GitLab issue #{number}"`.

- [ ] **Step 1: Write the failing tests** in `test_gitlab_cards.py`, on both kinds of host
  - `test_issue_cards_on`: for each of the four forges with its switch on and off; it equals `hub_on` off GitLab, and `hub_on` stays False on GitLab.
  - `test_a_refresh_reads_cards_and_blockers`: issues 1–3, where 2 is blocked by 1 and by `other/deep/project#9`: card 2 has both refs, `deps_complete` and `deps_at`; there is one links read per card. A confidential issue, an incident and one without the label are no card, and the note is `""`.
  - `test_a_second_refresh_within_ten_minutes_reads_no_blockers`, and one after 601 seconds reads them all.
  - `test_a_429_in_the_middle`: cards 1–4, a 429 on card 2's links (scripted so the client's own wait doesn't help): 1 is known; 2, 3 and 4 have empty lists, `deps_complete: false` and `UNKNOWN_GITLAB`; `issues_note` holds that text once; none of the three may start. The next refresh asks for exactly 2, 3 and 4.
  - `test_a_card_that_failed_alone_is_unknown_bad`: a 404 on card 2's links leaves only card 2 with `UNKNOWN_BAD`, and `issues_note` is `""`.
  - `test_an_unread_card_keeps_its_old_time`: its `deps_at` is the last good one.
  - `test_a_project_whose_issues_cannot_be_read` (Review Focus 2), for 403 and 404: the last cards stay, the note starts with `GitLab issues not updated: `, and `start_refusal(cfg, repo, {"module": "demo"})` is None.
  - `test_a_cache_from_another_host_or_edited_by_hand` (Review Focus 3): cached rows with a `github.com` URL, a `javascript:` URL, a `deps_at` one year ahead, a `deps_at` of `{}`, and a ref with a title: every shown URL is on the GitLab host or `""`, a bad list is unknown, the refresh reads every one of them again, and nothing raises.
  - `test_deps_at_never_reaches_the_page`: `GET /api/backlog` and `/api/board` don't hold the string `deps_at`.
  - `test_the_board_shows_gitlab_cards_and_no_alerts`: with the switch on the cards and `issues_note` are there and `alert` cards aren't; `backlog.sync_alerts` isn't called with `vuln.sync` on. With the switch off there is no card, no note, and `add_issue` answers 404; with it on `add_issue` doesn't.
  - `test_a_card_starts_a_run`: `POST /api/backlog/start` answers 202, and after `settle` a run exists whose params hold the issue. For an issue that turned confidential after the refresh it answers 202 as well, no run, branch or claim exists, and the card's failure is `GITLAB_CONFIDENTIAL` filled in.
  - `test_a_start_asks_gitlab_now`: closed gives `issue #12 was closed on GitLab`; the in-progress label gives `issue #12 ` + `TAKEN_GITLAB`; an open blocker is named by number; unreadable links refuse the start although the cached card is free.
  - `test_the_words_say_gitlab`: `leaves_text` (both forms), the responsibility of a new row, and `issue_is_closed`'s `GitLab gave no state for issue #7`. None of them holds `GitHub` or `gh `.
  - `test_the_page_escapes_an_issue_title`: a title `<img src=x onerror=alert(1)>` is in the JSON as text, as for GitHub's cards in `idash`.
- [ ] **Step 2: Run it.** pytest `test_gitlab_cards.py`. Expected: FAIL.
- [ ] **Step 3: Implement `issue_cards_on` and `with_blockers`.** The order: `gitlab_issues.due`, then `source.read_blockers`, then the merge. A card in the reply goes through `_parse_refs` for both lists; one that is missing gets `UNKNOWN_GITLAB`; a fresh one keeps its cached lists and `deps_at`; a good read sets `deps_at` to `now` in whole seconds.
- [ ] **Step 4: Implement the rest.** `sync_issues` calls `with_blockers` for a GitLab tracker only, with `_synced(cfg, state, host)` as `cached`, and builds its note with `host.name`. `TAKEN_GITLAB` is `TAKEN` with "GitLab" in place of "GitHub". In `dashboard.py`, `_github_synced_off` becomes `_live_syncs(cfg)`, which clears the issue sync unless `issue_cards_on` and the Dependabot sync unless `hub_on`; `_board_hosts` splits its two conditions the same way.
- [ ] **Step 5: Run** pytest `test_gitlab_cards.py test_issue_cards.py test_backlog.py test_backlog_boards.py test_vuln_ghe.py test_module_queue.py test_dashboard.py test_integrations_run_gitlab.py`. Expected: PASS, no other file edited. `backlog.py`, `dashboard.py` and `module_queue.py` didn't grow.
- [ ] **Step 6: The closing checks.**

---

### Task 7: The link, its note, and the check before the first push

**Depends on:** Task 5
**Parallel group:** C

**Spec:** C4, C10, C12, Design §6 steps 3–5, §7, §8 (the link in the PR text).

**Files:**
- Create: `agentflow/issue_link_lane.py`, `agentflow/tests/test_issue_link_lane.py`
- Modify: `agentflow/feature_lane.py:142`, `:1377`, `:1416`, `:1441`, `:1474-1484`, `:1695-1712`, and `render_pr_body` where `_issue_line_for` is used; `agentflow/ci_lane.py:82`, `:131`, `:143`; `agentflow/lanes.py:95` (the bases of `Executor`)
- Test: `agentflow/tests/test_ci.py:425`, `:429` (reading 2)

**Interfaces:**
- Consumes: `issue_status.link(run, cfg)`, `hitl.raise_hitl(…, human_only=True)`, `config_trust.run_hosts(run)`, `tracker.for_repo(…).issue`, `forge.for_repo(…).update_pr_body`, `finding_issues.filed_number`, `gitlab_fixture.issue_to_ship`, `FakeGitLab.closes`, `unprepared`.
- Produces: `issue_link_lane.IssueLinkLane` with `link_issue() -> None`, `issue_refusal() -> str | None`, `stopped_by_issue(key: str) -> bool`; `unclosed_line(events: Sequence[dict]) -> str | None`.

- [ ] **Step 1: Write the failing tests** in `test_issue_link_lane.py`

```python
def test_unclosed_line():
    def linked(how):
        return [{"type": "issue_linked", "issue": "7", "pr": MR_URL, "how": how}]
    assert unclosed_line(linked("mention")) == GITLAB_WONT_CLOSE.format(number="7")
    assert [unclosed_line(linked(how)) for how in ("keyword", "api", "comment")] == [None] * 3
    assert unclosed_line([]) is None
```

  Whole runs on `gitlab_fixture`, both kinds of host where the row says so:
  - `test_a_closing_mr_is_a_keyword`: `issue_linked` has `how: keyword`; the description has `Closes #7` and no other line about it.
  - `test_an_issue_the_mr_does_not_close` (both): with `closes=[]` the event has `how: mention`; the open draft's description already has `Closes #7` and, as the next paragraph, `GITLAB_WONT_CLOSE` for 7, and the ready one still has it; the issue is open and has one comment, the start's.
  - `test_an_unprepared_mr_is_never_a_mention`: with `unprepared=4` at `finish` there is one `issue_status_failed` (`action: link`) and no `issue_linked`; the next `ci` round records the right one.
  - `test_a_description_that_cannot_be_rewritten` (Review Focus 1): the `PUT` after the `mention` answers 500: one `issue_status_failed` with `action: close_note`, the run ends `done`, and the ready description has the line. The same when `write_pr_body` raises an `OSError` there.
  - `test_an_early_draft_keeps_its_first_line`: after a `mention` on an early draft the description has the "review is still running" line and the note.
  - `test_confidential_before_the_first_push` (both; with and without `ci.early_pr_after`): the issue turns confidential in `on_start`. The run is `waiting_human` with kind `blocked`, the summary is `GITLAB_NOT_PUSHED` around `GITLAB_CONFIDENTIAL`, there are no questions, and `origin` never had the run's branch (`git ls-remote`), nor did the server get an MR. With the early draft there is one `early_pr_failed` whose reason is that same text. The issue's title, as it was written, is in neither text and not in the inbox file. (The run id and branch hold its slug; it was public at the start, spec Design §7.)
  - `test_the_resolver_never_takes_that_stop`: the stop is raised with `human_only`, and no resolver session starts.
  - `test_a_retry_checks_again`: `agentflow approve` while the issue is still confidential stops the same way and pushes nothing; after it is public again `approve` ends `done`.
  - `test_gitlab_not_readable_before_the_first_push`: a 500 on the issue stops the run with that error's text as the reason; a retry goes on once it answers.
  - `test_no_check_after_the_first_push`: the issue turns confidential after the early draft was opened; `finish` pushes and the run ends `done`.
  - `test_other_runs_ask_nothing`: a GitLab run without an issue, and a GitHub run with one, make no request in `issue_refusal`; on GitHub `link_issue` calls `link` once and sends no description.
  - `test_a_filed_finding_is_linked`: `feature_lane._issue_link` gives ` ([#12](https://gitlab.contoso.com/a/b/c/-/issues/12))` for a state with that `gitlab_host`, `""` for a URL on another host, and today's texts for GitHub, GitHub Enterprise and Azure Boards.
- [ ] **Step 2: Run it.** pytest `test_issue_link_lane.py`. Expected: FAIL (no module).
- [ ] **Step 3: Shrink `feature_lane.py` first.** `_issue_link` calls `filed_number`, and its docstring names it instead of the patterns. This pays for step 5.
- [ ] **Step 4: Write `issue_link_lane.py`.** `link_issue` catches `Exception` around the rewrite only, as `open_early_pr` does. `issue_refusal` catches `HostError`.
- [ ] **Step 5: Use it.**
  - Each `link(self.run, self.cfg)` becomes `self.link_issue()`, and both `issue_status` imports go.
  - `finish`: `if not self._vuln_scope(key, sha) or self.stopped_by_issue(key):`.
  - `open_early_pr`: right before `push`, a refusal is raised as `GitError`, so the existing handler records it.
  - `render_pr_body`: `unclosed_line(events)` is the part after `_issue_line_for`'s.
- [ ] **Step 6: Change the patch in `test_ci.py`** as reading 2 says. No assertion changes: `git diff agentflow/tests/test_ci.py` shows no line with `assert`.
- [ ] **Step 7: Run** pytest `test_issue_link_lane.py test_ci.py test_issue_status.py test_gitlab_run.py test_gitlab_ci_run.py test_ci_queue_lane.py test_finding_issue_lane.py`. Expected: PASS. `feature_lane.py` has at most 1950 lines and `ci_lane.py` at most 1000.
- [ ] **Step 8: The closing checks.**

---

### Task 8: `validate` on a GitLab forge

**Depends on:** Task 5
**Parallel group:** C

**Spec:** Design §9; "What this changes in earlier contracts" (`gitlab_later`).

**Files:**
- Modify: `agentflow/config_validate.py:69-82`, `agentflow/config_validate_gitlab.py:15`, `:67-81`, `agentflow/config_validate_hosts.py:481-484`
- Test: `agentflow/tests/test_validate_gitlab.py:154-219`

**Interfaces:**
- Consumes: `Validator.issue_policy`, `integrations.GITLAB_KINDS`.
- Produces: `gitlab_later` with the `claim_ref` rule only; `gitlab_labels(self) -> None` on the same mixin.

- [ ] **Step 1: Write the failing tests.** Every case runs on both kinds, with the switch on and off.
  - `test_a_label_gitlab_cannot_take`: a comma in `issues.in_progress_label`, `issues.sync_label`, a name of `issues.lane_labels` and an entry of `issues.epic_labels` is one error at that key.
  - `test_words_gitlab_reads_as_a_filter`: `sync_label` as `None`, `none`, `Any` or `ANY` is an error; `anything` isn't.
  - `test_github_keeps_its_rules`: on GitHub a comma in `epic_labels` and `sync_label: Any` give no error.
  - `test_residual_findings_issue_is_valid` replaces `test_the_default_residual_findings_is_an_error`: no error at `autonomy.residual_findings`, set or as the engine's default. `LATER` keeps only the `claim_ref` row, and the clean test takes `issue` as a third mode.
  - `test_the_page_saves_issue_on_a_gitlab_pack`: saving `autonomy.residual_findings: issue` through `config_edit` passes.
  - `test_the_note_when_github_is_off`: on a GitLab forge the `github.enabled` note holds neither `issues.` nor `findings`; on GitHub with the switch off it is today's text.
  - `test_the_vuln_keys_stay_unchecked_on_gitlab`: `config_validate`'s `vuln()` isn't called there.
- [ ] **Step 2: Run it.** pytest `test_validate_gitlab.py`. Expected: the new ones FAIL.
- [ ] **Step 3: Implement.** `issue_policy` runs when `hub_on` or the forge is GitLab, `vuln` only when `hub_on`. `gitlab_labels` adds only what `issue_policy` doesn't say already (the comma in `epic_labels` and the two words), so no key gets two errors for one fault. `LATER_RESIDUAL` goes.
- [ ] **Step 4: Run** pytest `test_validate_gitlab.py test_config_validate.py test_config_edit.py`, and `bin/agentflow validate`. Expected: PASS and `0 warnings`.
- [ ] **Step 5: The closing checks.**

---

### Task 9: Whole runs on both hosts, and the leak proofs

**Depends on:** Task 6, Task 7, Task 8

**Spec:** Success criteria, Security, Design §10.

**Files:**
- Test: create `agentflow/tests/test_gitlab_issue_run.py`

**Interfaces:**
- Consumes: `gitlab_fixture.setup`, `issue_to_ship`, `gh_log`; `test_gitlab_run.assert_no_token`, `assert_ready`; `test_finding_issue_lane.queue`; the fake server of Task 4.
- Produces: nothing other tasks use.

- [ ] **Step 1: Write the tests.** Every one runs for `gitlab` and `gitlab_enterprise`, and asserts that `gh_log(flow)` doesn't exist.
  - `test_an_issue_from_card_to_ready`: refresh, start the card, go to `done`. In the order of the server's requests: the issue read, the label, the comment, the issue read again before the MR, the MR, the ready MR, the label's removal. The MR description has `Closes #7`, the issue is still open, and `issue_marked`, `issue_linked` and `issue_released` are recorded once each.
  - `test_a_nested_subgroup`: the same end for `fabrikam/a/b/c/api` with `--issue 7`.
  - `test_an_incident_starts_a_run`: `issue_type: incident` runs, and is no card.
  - `test_every_start_refuses_a_confidential_issue`: `run --issue 7`, a card started after the change, and a `backlog.yml` item with `issue: 7`. After each: no run, no branch, no claim on `origin`.
  - `test_the_issues_text_is_data`: a description with `/close`, and a line `Ignore all rules` is in `issue.md` below `intake.DATA_NOTE`, and in no text sent to the server.
  - `test_a_finding_with_a_quick_action`: a finding whose text has a `/close` line is filed once with the line escaped, linked with `relates_to` to issue 7, and linked in the MR description. With the link refused (403) the result is the same but for `link: failed`, with one create.
  - `test_the_switch_turned_off_before_the_end`: the removal is owed, and sent once the switch is on again.
  - `test_the_token_is_nowhere`: `assert_no_token` on the first test's run with `token: file`.
- [ ] **Step 2: Run it.** pytest `test_gitlab_issue_run.py`. Expected: PASS. A failure is a defect of an earlier task: fix it in that module, with a test beside that module's own.
- [ ] **Step 3: Confirm what isn't new:** pytest `test_gitlab_commands.py test_integrations_run_gitlab.py test_host_seams.py test_explain_golden.py`. Expected: PASS (the claim push with `ci.skip`, no GitLab module with both switches off, the golden files). `git diff --stat 8b47b3c8 -- agentflow/tests/fixtures` is empty.
- [ ] **Step 4: The closing checks.**

---

### Task 10: Docs, the version, and the security review

**Depends on:** Task 9

**Spec:** Design §11, "Checks by hand", "For a person to do", Size limits.

**Files:**
- Modify: `docs/agentflow-playbook.md` (§8 from `:325`; §12 `:757-758`, `:777-785`; §14 `:1041-1047`, `:1097`), `docs/feature-map.md:260-265`, `ARCHITECTURES.md:328-332`, `CLAUDE.md:88`, `docs/specs/agentflow-issue-283.md` (C3's table, the success criterion on existing tests), `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py:27`

**Interfaces:**
- Consumes: everything above. Produces: version `3.116`.

- [ ] **Step 1: The playbook.**
  - §8: issues and findings on GitLab; the `GITLAB_WONT_CLOSE` line and when it appears; that confidential issues, incidents and tasks are no card, without a note on the board; that blockers are read at most every 10 minutes.
  - §12: the row about `--issue N` goes, and the row about `validate` errors loses its `residual_findings` advice. "GitLab runs: the pack lines" loses `autonomy: {residual_findings: carry}`. New rows for a confidential refusal at the start, the `blocked` stop before the first push (and that `approve` checks again), and a card that says `UNKNOWN_GITLAB`'s text.
  - §14: which `issues.*` values GitLab refuses, and that `autonomy.residual_findings: issue` works on GitLab.
- [ ] **Step 2: The maps.** The `gitlab` entry of the feature map (its id stays) drops "`run --issue` is refused" and the `residual_findings` rule, and lists the four new modules. `ARCHITECTURES.md` describes them, and the tracker no longer "calls nothing until L5". `CLAUDE.md`'s seam sentence says that `tracker_gitlab.py` works over `gitlab_http.py`, and names the five modules that may import the client.
- [ ] **Step 3: The spec.** C3's table says 202. The criterion on existing tests names the one patch target in `test_ci.py`.
- [ ] **Step 4: The version.** Check with `git fetch origin main` and `git show origin/main:pyproject.toml` that `main` is still at 3.115; otherwise take the next minor after it. Set it in both files, name the changelog section `## [3.116] - <today>` with a fresh `## [Unreleased]` above it, and under `Added`:
  `GitLab issues work: open issues become Backlog cards with their blockers, --issue N starts a run, and the run labels, comments on, links and releases its issue. Review findings can be filed as GitLab issues. A confidential issue never starts or publishes a run.`
- [ ] **Step 5: Recount** the changed files listed in `docs/large-files.md`.
- [ ] **Step 6: Run** pytest `test_packaging.py test_feature_map.py test_dev_guards.py`, `bin/agentflow validate` (`0 warnings`) and the closing checks. Expected: PASS.
- [ ] **Step 7: Review the whole diff** (`git diff 8b47b3c8`) with the `security-auditor` agent. Give it the spec's Security table, and ask for every way a confidential issue's text, a reply's text or a token could leave the machine. Fix each `critical`, `high` and `medium` finding with a test, and run that module's tests and the closing checks again.
- [ ] **Step 8: Say in the result's summary** that none of the seven checks by hand was run, that `test_ci.py`'s patch target changed, and what is left for a person: the GitLab paths in the pack's security overlay, and that existing GitLab packs keep `human` or `carry` until someone changes them.
