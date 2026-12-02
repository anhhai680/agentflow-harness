# Review findings filed as GitHub issues (issue-81) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Add `autonomy.residual_findings: issue`, the new engine default. With it, the `medium` and `high` code-review findings that are still open after the refine rounds are queued, the run goes on, and after `finish` opens the PR the runner files one GitHub issue per finding and links each issue from the PR body.

**Architecture:** A pure rule module (`finding_issues.py`: eligibility, digest, title, body, labels, argv, pending) sits beside a thin `Executor` mixin (`finding_issue_lane.py`: `file_findings()`) that runs `gh` through `gitops._gh`. This is the same split as `issue_status.py`. At the two places that raise a stop for a person today, `_Loop.settle` (the `verify` and `review` phases) and `feature_lane._review_task` (the per-task review), `autonomy.queues` decides whether to emit `findings_queued` and approve as the runner. `run_finish` files the queued findings once the PR exists. A filing failure becomes the new stop `finding_untracked`, which joins `NEVER_RESOLVED`.

**Tech Stack:** Python 3.12, stdlib plus `pyyaml`, `pytest` with the fake `gh` (`agentflow/tests/bin/gh`) and `fake_agent.py`.

**Spec:** `docs/agentflow-issue-81-proposal.md` (approved). Read it by heading: `grep -n '^#' docs/agentflow-issue-81-proposal.md`. Design > Filing, The issue, Events, and Conformance and auto-merge are the sections every task leans on.

## Global Constraints

- Engine dependencies stay stdlib + `pyyaml>=6`. No new import from outside the stdlib.
- No project strings in any engine file (`test_portability.py` `DENYLIST`).
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. `explain` prints no residual mode.
- `human` and `carry` behave byte-for-byte as today.
- Never edit `.agentflow/**` in this run. This repository's pack stays on `carry`; moving it to `issue`, and raising its `engine:` range, are a person's edits outside the run.
- No issue is ever filed for a `vuln` lane run or a security-overlay run (`overlays.security_path(cfg, ctx)`); those behave as `human`.
- Only `medium` and `high` are filed (`FILED_SEVERITIES = ("medium", "high")`). A `critical`, unknown or empty severity stops for a person.
- Only code findings are filed: the per-task review, plus the `verify` and `review` phase settle. The doubt reviews (`spec_review`, `plan_review`, reconcile) are unchanged.
- A finding's text never enters an argv, a title link or a mention. It goes only into the body file, inside a fence, capped at 4,000 characters (`TEXT_CAP = 4000`), with each `@` replaced by `@​`, and with any backtick run long enough to close the fence shortened. The title is capped at 80 characters (`TITLE_CAP = 80`) and has a single-line excerpt.
- Every `gh` call goes through `gitops._gh` with an argv list. The body goes in `--body-file`, written with `safeio.write_text` to `<run dir>/finding-issues/<digest>.md`. Every GitHub failure is an event, and errors are capped at 300 characters.
- The issue URL must match `https://github.com/<owner>/<repo>/issues/<n>`. Anything else is a failure.
- Labels: `agentflow:review-finding` (`LABEL`) and `severity:<level>`. They are created with `gh label create`, and "already exists" counts as success. A label failure emits `finding_label_failed`, and the issue is still filed without that label.
- Frozen names (spec Resolved Q3): events `findings_queued`, `finding_issue_opened`, `finding_issue_failed`, `finding_label_failed`; stop kind `finding_untracked`; signal `findings_filed`; auto-merge skip reason `findings_filed`; modules `finding_issues.py`, `finding_issue_lane.py`.
- The conformance audit is unchanged (Resolved Q1). Under `block`, the order is audit, push, PR, filing (Resolved Q4).
- Every changed config key ships with a Settings field, `validate`, a `test_config_edit.py` case and a playbook §14 line.
- A missing or broken `residual_findings` value still means `human`, as `residual_mode` does today. `issue` is the default only through `defaults/config.yaml`. A pack that writes its own `autonomy:` block (a `WORKFLOW_KEY`, so it replaces the engine's block whole) and leaves the key out stays on `human`. The fixture pack is one of these.
- Run `uvx ruff@0.17.4 check .` and get `All checks passed!` before each commit. Run only the touched test files.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/<file> --import-mode=prepend -q`.

## Review Focus

1. **Finding text that tries to break out:** a finding whose text holds ```` ``` ```` (or a longer backtick run), `@org/team`, `<!--`, newlines and 10,000 characters. Expected: the body stays one fenced block, there is no live mention, the text is capped at 4,000, and the title is one line of 80 characters or fewer. This is pinned in Task 1 by `test_body_keeps_hostile_text_inside_its_fence` and `test_title_is_one_capped_line`.
2. **Approve vs retry of `finding_untracked`:** approve must go on with the findings as PR text and file nothing; retry must file only what is still pending, and never file the same issue twice. This is pinned in Task 1 by `test_pending_drops_findings_a_person_approved_and_retry_restores_them`, and in Task 6 by `test_approving_finding_untracked_ships_them_as_text` and `test_retry_files_only_the_rest`.
3. **`gh issue create` printing something that is not an issue URL** (a PR URL, a URL with a query string, an empty line, another host). Expected: `finding_issue_failed` and a `finding_untracked` stop, never a link to that text. This is pinned in Task 6 by `test_a_reply_that_is_no_issue_url_is_a_failure`.
4. **The security overlay turning on after the findings were queued** (a later task touches a security path). Expected: nothing is filed, and `finding_untracked` lists every pending finding. This is pinned in Task 6 by `test_a_security_run_at_filing_files_nothing`.
5. **A finding with no file or line, or the same finding twice** (two reviews report identical text at the same place). Expected: the title reads `<path>:<line>` with what exists, and one digest means one issue. This is pinned in Task 1 by `test_title_without_a_place` and `test_pending_dedupes_by_digest`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/finding_issues.py` (new) | Pure rules: which finding is filed, its digest, title, body, labels and `gh` argv, and which findings are still pending. Reads no file and no clock. | `FILED_SEVERITIES`, `LABEL`, `TEXT_CAP`, `TITLE_CAP`, `MARKER`, `ISSUE_URL`; `eligible(lane: str, security: bool, finding: dict) -> bool`; `digest(run_id: str, finding: dict) -> str`; `title(finding: dict) -> str`; `body(finding: dict, ctx: dict) -> str`; `labels(finding: dict) -> list[str]`; `create_argv(title: str, body_path: str, labels: list[str]) -> list[str]`; `issue_number(url: str) -> int`; `pending(events: list[dict]) -> list[dict]` | `autonomy.py`, `pipeline.py`, `feature_lane.py`, `finding_issue_lane.py` |
| `agentflow/finding_issue_lane.py` (new) | The `Executor` mixin that files the pending findings after the PR is open: it ensures the labels, writes the body files, runs `gh issue create`, emits the events, rewrites the PR body, and raises `finding_untracked`. | `class FindingIssueLane: def file_findings(self, key: str) -> str` (returns `"done"` or `"stopped"`) | `lanes.py` (the `Executor` bases) |
| `agentflow/autonomy.py` | Adds `queues`, the mode check beside `carries`. | `queues(cfg: Config, lane: str, security: bool, blocking: list[dict]) -> bool` | `pipeline.py`, `feature_lane.py` |
| `agentflow/config.py` | `RESIDUAL_MODES` gains `issue`; `NEVER_RESOLVED` gains `finding_untracked`. | constants | (existing importers) |
| `agentflow/state.py` | Reduces `findings_queued` into `state["queued_findings"]` and `finding_issue_opened` into `state["finding_issues"]`. Adds the `REQUIRED` fields of the four events. | state keys `queued_findings: list[dict]`, `finding_issues: dict[str, dict]` (digest → `{issue, url, key, severity}`) | `feature_lane.py` (`_open_findings`) |
| `agentflow/signals.py` | The `findings_filed` count signal. | `FAMILIES["findings_filed"]` | (existing) |
| `agentflow/auto_merge.py` | The `findings_filed` skip reason. | `SKIP_REASONS` entry | (existing) |
| `agentflow/hitl.py` | The way-on text of `finding_untracked`. | `_way_on` branch | (existing) |
| `agentflow/tests/bin/gh` | The fake `gh`: `issue create` prints an issue URL, and `label create` can say "already exists". | env `FAKE_GH_ISSUE_BASE`, `FAKE_GH_ISSUE_REPLY`, `FAKE_GH_LABEL_EXISTS` | tests |

---

### Task 1: The pure rules (`finding_issues.py`)

**Depends on:** none

**Files:**
- Create: `agentflow/finding_issues.py`
- Test: `agentflow/tests/test_finding_issues.py` (new)

**Interfaces:**
- Consumes: `autonomy.finding_text(finding) -> str` and `autonomy.finding_line(finding) -> str` (`autonomy.py:100-182`). `autonomy` imports this module in Task 2, so import `autonomy` inside the functions that need it, never at module level, to avoid an import cycle.
- Produces:
  - `FILED_SEVERITIES = ("medium", "high")`, `LABEL = "agentflow:review-finding"`, `TEXT_CAP = 4000`, `TITLE_CAP = 80`.
  - `MARKER = "<!-- agentflow-finding: {run_id} {digest} -->"`.
  - `ISSUE_URL = re.compile(r"https://github\.com/[A-Za-z0-9-]+/[A-Za-z0-9._-]+/issues/([1-9][0-9]*)")`, used with `fullmatch` on the stripped stdout.
  - `eligible(lane: str, security: bool, finding: dict) -> bool`: the spec's Code Style body. Project Structure writes `eligible(cfg, lane, security, finding)`, but Code Style gives the signature without `cfg`. This plan follows Code Style, so the pure module reads no config, and the mode check lives in `autonomy.queues` (Task 2).
  - `digest(run_id: str, finding: dict) -> str`: the first 16 hex characters of the sha256 of a JSON list `[run_id, key, severity lowercased, file, line, finding_text(finding)]`, where the step key is `finding["key"]`.
  - `title(finding: dict) -> str`: `[agentflow] <severity> finding: <file>:<line> <excerpt>`, with the excerpt being the first line of `finding_text`, all on one line and cut to `TITLE_CAP` characters (ending in `…` when cut). With no file it leaves the place out; with a file but no line it writes `<file>`.
  - `body(finding: dict, ctx: dict) -> str`: `ctx` keys are `run_id`, `pr_url`, `source` (`#N` or `Backlog item <id>` or `""`) and `attempts` (int). The engine lines are `- Severity:`, `- Place:`, `- Step:`, `- Run:`, `- Pull request:`, `- Source:` and `- Fix attempts:`. Then the text is fenced, then `MARKER`.
  - `labels(finding: dict) -> list[str]`: `[LABEL, f"severity:{severity}"]`.
  - `create_argv(title: str, body_path: str, labels: list[str]) -> list[str]`: `["issue", "create", "--title", title, "--body-file", body_path, *("--label", l for each)]`.
  - `issue_number(url: str) -> int`: raises `ValueError` unless `ISSUE_URL.fullmatch(url.strip())`.
  - `pending(events: list[dict]) -> list[dict]`: see Step 3.

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_finding_issues.py`.

```python
MEDIUM = {"severity": "medium", "file": "src/a.py", "line": 3, "text": "leaks the handle", "key": "review/branch_review"}

@pytest.mark.parametrize(("lane", "security", "severity", "ok"), [
    ("feature", False, "medium", True), ("bug", False, "high", True), ("feature", False, "HIGH", True),
    ("feature", False, "critical", False), ("feature", False, "", False), ("feature", False, "minor", False),
    ("vuln", False, "medium", False), ("feature", True, "high", False)])
def test_eligible(lane, security, severity, ok): ...

def test_digest_is_stable_and_names_its_parts():
    # same input → same digest; changing the run id, key, severity, file, line or text changes it;
    # whitespace-only changes in the text do not; len == 16, all hex

def test_title_is_one_capped_line():
    t = finding_issues.title({**MEDIUM, "text": "first\nsecond " + "x" * 200})
    assert t.startswith("[agentflow] medium finding: src/a.py:3 first") and "\n" not in t and len(t) <= 80

def test_title_without_a_place():  # Review Focus 5
    assert finding_issues.title({"severity": "high", "text": "t", "key": "k"}) == "[agentflow] high finding: t"

def test_body_carries_the_run_step_pr_and_source():
    b = finding_issues.body(MEDIUM, {"run_id": "R1", "pr_url": "https://github.com/o/r/pull/7",
                                     "source": "#81", "attempts": 2})
    for line in ("- Severity: medium", "- Place: src/a.py:3", "- Step: review/branch_review", "- Run: R1",
                 "- Pull request: https://github.com/o/r/pull/7", "- Source: #81", "- Fix attempts: 2"):
        assert line in b
    assert f"<!-- agentflow-finding: R1 {finding_issues.digest('R1', MEDIUM)} -->" in b

def test_body_keeps_hostile_text_inside_its_fence():  # Review Focus 1
    text = "see @org/team ````` end\n<!-- x -->\n" + "y" * 10_000
    b = finding_issues.body({**MEDIUM, "text": text}, CTX)
    # the text has "@​org/team" and no bare "@org"; the fenced block is opened and closed exactly once
    # (parse: the opening fence line, its length, the first later line made only of that many backticks
    # closes it, and that is the last fence); the quoted text is ≤ TEXT_CAP characters

def test_labels_and_argv():
    assert finding_issues.labels(MEDIUM) == ["agentflow:review-finding", "severity:medium"]
    argv = finding_issues.create_argv("T", "/r/finding-issues/d.md", ["a", "b"])
    assert argv == ["issue", "create", "--title", "T", "--body-file", "/r/finding-issues/d.md",
                    "--label", "a", "--label", "b"]

@pytest.mark.parametrize("reply", ["https://github.com/o/r/pull/3", "https://github.com/o/r/issues/3?x=1",
                                   "", "https://evil.example/o/r/issues/3", "https://github.com/o/r/issues/0"])
def test_issue_number_refuses_anything_but_an_issue_url(reply): ...  # pytest.raises(ValueError)

def test_pending_skips_a_filed_digest(): ...
def test_pending_dedupes_by_digest(): ...  # two findings_queued events carrying one digest → one pending; Review Focus 5
def test_pending_drops_findings_a_person_approved_and_retry_restores_them(): ...  # Review Focus 2
```

- [x] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issues.py --import-mode=prepend -q`
Expected: FAIL with `ModuleNotFoundError: No module named 'agentflow.finding_issues'`

- [x] **Step 3: Implement `agentflow/finding_issues.py`** with the interfaces above, following the spec's Code Style.

`pending(events)` is the one algorithm the signatures leave open:

```
queued = {}      # digest -> finding, first seen wins, in event order
for e in events:
    findings_queued      -> for f in e["findings"]: queued.setdefault(f["digest"], f)
    finding_issue_opened -> filed.add(e["digest"])
    hitl_approved with kind == "finding_untracked" -> waived = set(queued) - filed; waived_key = e["key"]
    step_retry with key == waived_key              -> waived = set()
return [f for d, f in queued.items() if d not in filed and d not in waived]
```

In the body, fence the text with one more backtick than the longest backtick run left after shortening. Shorten every run of 3 or more backticks to 2 (`` ` `` × 2), so the fence is always ```` ``` ````. Replace `@` with `@​`. Cut to `TEXT_CAP`, and add the line `(cut at 4000 characters)` outside the fence when cut. No line of the body is a link built from the text.

- [x] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issues.py --import-mode=prepend -q`
Expected: PASS

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

- [x] **Step 5: Lint, then commit** (the runner commits in a run)

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "Add the pure rules for filing review findings as issues"

---

### Task 2: The `issue` mode in config and autonomy

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/config.py:66` (`RESIDUAL_MODES`), `agentflow/config.py:231` (`NEVER_RESOLVED`), `agentflow/config.py:3444-3446` (the validate message follows the tuple)
- Modify: `agentflow/autonomy.py:27` (module docstring), `:158-175` (add `queues` beside `carries`; the `residual_mode` docstring names three modes)
- Modify: `agentflow/defaults/config.yaml:229` (`residual_findings: issue  # human | carry | issue: ...`), `:134` (`lane_labels: {bug: bug, "agentflow:review-finding": bug}`)
- Modify: `agentflow/config_edit.py:236-237` (the label becomes "Medium and high findings left after the rounds"; options come from `RESIDUAL_MODES`)
- Modify: `docs/agentflow-playbook.md` §14 (the `autonomy.residual_findings` line, about line 750, lists `issue` and its default; the `issues.lane_labels` line names the new default label)
- Test: `agentflow/tests/test_autonomy.py:348-359`, `agentflow/tests/test_config_edit.py:807-817`

**Interfaces:**
- Consumes: `finding_issues.eligible(lane, security, finding)` (Task 1).
- Produces: `autonomy.queues(cfg: Config, lane: str, security: bool, blocking: list[dict]) -> bool`, which is `residual_mode(cfg) == "issue" and bool(blocking) and all(finding_issues.eligible(lane, security, f) for f in blocking)`. Also `config.RESIDUAL_MODES == ("human", "carry", "issue")`, and `"finding_untracked" in config.NEVER_RESOLVED`.

- [x] **Step 1: Write the failing tests**

In `test_autonomy.py`:
- Rename the parametrized test to `test_residual_findings_must_be_a_mode` and add `("issue", True)` and `("Issue", False)`.
- Keep `test_residual_findings_default_to_a_human(auto)`, because the fixture pack's own `autonomy:` block has no key, and add `assert not autonomy.queues(auto.cfg, "feature", False, [MEDIUM])`.
- Add:

```python
def test_the_engine_default_is_issue():
    data = yaml.safe_load(layers.ENGINE_DEFAULTS.read_text(encoding="utf-8"))
    assert data["autonomy"]["residual_findings"] == "issue"
    assert data["issues"]["lane_labels"]["agentflow:review-finding"] == "bug"

@pytest.mark.parametrize(("lane", "security", "blocking", "ok"), [
    ("feature", False, [MEDIUM], True), ("bug", False, [MEDIUM, {**MEDIUM, "severity": "high"}], True),
    ("feature", False, [], False), ("feature", False, [MEDIUM, {**MEDIUM, "severity": "critical"}], False),
    ("feature", False, [{"text": "no severity"}], False), ("vuln", False, [MEDIUM], False),
    ("feature", True, [MEDIUM], False)])
def test_queues(tmp_cfg, lane, security, blocking, ok):  # cfg with residual_findings: issue
    ...

def test_finding_untracked_is_never_resolved_by_the_runner():
    assert "finding_untracked" in config.NEVER_RESOLVED
```

In `test_config_edit.py:807-817`, the residual field's label is "Medium and high findings left after the rounds", its options are `["human", "carry", "issue"]`, and its help starts with `"human | carry | issue"`. Add a case that saving `issue` through the form writes `residual_findings: issue` and passes `validate`.

- [x] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_autonomy.py agentflow/tests/test_config_edit.py --import-mode=prepend -q`
Expected: FAIL (`AttributeError: ... 'queues'`, `"issue"` refused by validate, the label is different)

- [x] **Step 3: Implement** the constants, `queues`, the defaults lines, the Settings label and the playbook §14 lines listed above. The `residual_mode` fallback for a missing or broken value stays `"human"`.

- [x] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_autonomy.py agentflow/tests/test_config_edit.py agentflow/tests/test_approval_ramp.py --import-mode=prepend -q`
Expected: PASS

Run: `bin/agentflow validate`
Expected: `0 warnings`

- [x] **Step 5: Lint, then commit**

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "Add the issue mode of autonomy.residual_findings and make it the engine default"

---

### Task 3: State, signal and auto-merge skip for queued findings

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/state.py:60-97` (`initial_state`: `queued_findings: []`, `finding_issues: {}`), `HANDLERS` (two handlers), `:1081-1158` (`REQUIRED`)
- Modify: `agentflow/signals.py:106-175` (`FAMILIES`, `COUNT_FAMILIES`), the `plain` counters around `:600-617`
- Modify: `agentflow/auto_merge.py:17-28` (`SKIP_REASONS`), `:54-73` (`eligibility`)
- Test: `agentflow/tests/test_state.py`, `agentflow/tests/test_signals.py`, `agentflow/tests/test_auto_merge.py`. Add to the existing files; run `grep -n "^def test_" <file> | head` to find the nearest neighbour test to copy.

**Interfaces:**
- Consumes: the event shapes of the spec's Events table.
- Produces:
  - `state["queued_findings"]`: the list of every queued finding, each with `digest`, in event order.
  - `state["finding_issues"]`: `{digest: {"issue": int, "url": str, "key": str, "severity": str}}`.
  - `REQUIRED`: `"findings_queued": ("findings",)`, `"finding_issue_opened": ("digest", "url")`, `"finding_issue_failed": ("digest",)`, `"finding_label_failed": ("label",)`.
  - Signal `findings_filed`: `("lower", False)` in `FAMILIES`, listed in `COUNT_FAMILIES`. It counts `finding_issue_opened` events and is present only when greater than 0, as `auto_merged` is.
  - `auto_merge.SKIP_REASONS` gains `"findings_filed"`. `eligibility` returns it first, before the conformance check, whenever the events hold a `findings_queued`.

- [ ] **Step 1: Write the failing tests**

```python
def test_queued_findings_and_filed_issues_reduce_into_state(): ...
    # emit findings_queued(phase="review", findings=[f1, f2]) and finding_issue_opened(digest=f1["digest"], issue=101,
    # url=".../issues/101", key="review/branch_review", severity="medium") → state["queued_findings"] == [f1, f2],
    # state["finding_issues"] == {f1["digest"]: {"issue": 101, "url": ..., "key": ..., "severity": "medium"}}

def test_a_finding_issue_event_without_its_fields_is_refused(): ...  # finding_issue_opened without url → REQUIRED error

def test_findings_filed_counts_opened_issues_and_is_absent_at_zero(): ...

def test_a_run_with_queued_findings_never_auto_merges():
    # events with findings_queued and a passing conformance_checked → eligibility(...) == (False, "findings_filed")
```

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_state.py agentflow/tests/test_signals.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q`
Expected: FAIL (a `KeyError` on `queued_findings`, an unknown signal, the eligibility reason is not `findings_filed`)

- [ ] **Step 3: Implement** the state keys, the handlers (`_on_findings_queued`, `_on_finding_issue_opened`, modelled on `_on_pr_opened`), the `REQUIRED` entries, the signal and the skip reason.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_state.py agentflow/tests/test_signals.py agentflow/tests/test_auto_merge.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint, then commit**

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "Record queued and filed review findings in state, signals and the auto-merge rules"

---

### Task 4: Queue the leftover findings at phase settle

**Depends on:** Task 2, Task 3

**Files:**
- Modify: `agentflow/pipeline.py:607-658` (`_Loop.settle`, after the `carries` branch and before `raise_phase_approval`)
- Test: `agentflow/tests/test_autonomy.py` (beside the carry tests at `:302-346`)

**Interfaces:**
- Consumes: `autonomy.queues(cfg, lane, security, blocking)`, `finding_issues.digest(run_id, finding)`, `overlays.security_path(cfg, executor.ctx)`.
- Produces: the event `findings_queued(phase=name, findings=[{**f, "digest": digest(run.id, f)}])` (each `f` already has its `key` from `phase_findings`), then `phase_approved(by=AUTO_BY, phase=name, sha=head(worktree), queued=len(blocking))`, then `notify_run(cfg, run, f"queued {n} finding(s) of {name} to file as issues")`, then `hand_off(names, index, executor)`.

- [ ] **Step 1: Write the failing tests**

```python
def issuing(flow) -> None:
    flow.configure({**PIPE, "autonomy": {"residual_findings": "issue"}}, autopilot=True)

def test_medium_and_high_findings_left_after_the_rounds_are_queued(flow_repo, notified):
    issuing(flow_repo)
    flow_repo.script({RED: [GOOD_TEST], "build/fix": [FIXED],
                      "review/branch_review": [done("still open", findings=[MEDIUM, HIGH, MINOR])] * 3})
    run = begin_bug(flow_repo)
    assert go(flow_repo, run) == "done"   # no human stop (the fixture pack has no `finish` gh step to fail here)
    assert len(flow_repo.events(run, "phase_rejected")) == 2
    (queued,) = flow_repo.events(run, "findings_queued")
    assert queued["phase"] == "review" and [f["severity"] for f in queued["findings"]] == ["medium", "high"]
    assert all(len(f["digest"]) == 16 and f["key"] == "review/branch_review" for f in queued["findings"])
    approved = [e for e in flow_repo.events(run, "phase_approved") if e["phase"] == "review"]
    assert [(e["by"], e.get("queued")) for e in approved] == [("runner", 2)]
    assert not flow_repo.events(run, "findings_carried")

@pytest.mark.parametrize("finding", [{**MEDIUM, "severity": "critical"}, {**MEDIUM, "severity": ""}, {"text": "no severity"}])
def test_a_critical_or_unknown_finding_still_stops_for_a_person(flow_repo, finding): ...
    # → "awaiting_approval", waiting phase "review", no findings_queued

def test_a_security_overlay_run_is_never_queued(flow_repo, monkeypatch): ...
    # monkeypatch overlays.security_path → True; → "awaiting_approval", no findings_queued

def test_issue_mode_still_runs_every_refine_round_first(flow_repo): ...   # fixed in round 1 → no findings_queued
```

`HIGH = {**MEDIUM, "severity": "high", "text": "<another text>"}`. If `begin_bug`'s run reaches `finish` and the fake `gh` is not on `PATH`, add the `gh` fixture pattern of `test_feature_lane.py:1011-1017` to this file. Under that, the filing of Task 6 runs too, and the assertions above still hold.

A `vuln` run's settle is covered by the `queues` unit test of Task 2; there is no `vuln` pipeline in `PIPE`.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_autonomy.py --import-mode=prepend -q`
Expected: FAIL (`awaiting_approval` instead of `done`; no `findings_queued`)

- [ ] **Step 3: Implement** the settle branch. `lane = self.run.state["pipeline"]` and `security = overlays.security_path(self.cfg, executor.ctx)`. The `carries` branch is untouched and comes first, so `carry` stays byte-for-byte as today.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_autonomy.py agentflow/tests/test_pipeline.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint, then commit**

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "Queue medium and high findings left after the refine rounds instead of stopping"

---

### Task 5: Queue the leftover findings of a per-task review

**Depends on:** Task 2, Task 3

**Files:**
- Modify: `agentflow/feature_lane.py:955-992` (`_review_task`: both `_raise_unresolved` sites)
- Test: `agentflow/tests/test_feature_lane.py` (beside `test_review_findings_back_once_then_hitl`, `:215-251`)

**Interfaces:**
- Consumes: `autonomy.queues(cfg, lane, security, findings)`, `autonomy.blocking_of(cfg, findings)`, `finding_issues.digest`, `overlays.security_path(self.cfg, self.ctx)`.
- Produces: at each place where `_review_task` would call `_raise_unresolved(review_key, tkey, findings)` (round 2 with no approver, and round 3 after a runner approval), when `queues(cfg, run.state["pipeline"], security, blocking)` holds, it emits `findings_queued(key=review_key, findings=[{**f, "key": review_key, "digest": digest(run.id, {**f, "key": review_key})}])` and returns `"done", findings`. The existing `_commit_task` → `_task_message` then lists them in the commit body. The digest key of a per-task finding is `review_key` (`<tkey>/review`).

- [ ] **Step 1: Write the failing tests**

```python
def test_issue_mode_queues_a_tasks_unresolved_findings_and_commits(flow_repo, git):
    # flow_repo.configure with residual_findings: issue (merge into the lane fixture's config the way SMALL/PIPE do)
    run = begin_build(lane, plan_text(count=1))
    review_key = REVIEW.format(n=1)
    lane.script({review_key: [review(MEDIUM_F), review(MEDIUM_F)]})
    assert build(lane, run) == ("done", True)
    (queued,) = lane.events(run, "findings_queued")
    assert queued["key"] == review_key and queued["findings"][0]["text"] == MEDIUM_F["text"]
    assert not [e for e in lane.events(run, "hitl_raised") if e.get("kind") == "review_unresolved"]
    body = git(lane.root, "log", "-1", "--format=%B", commit_of(git, lane.root, "Task 1: First thing"))
    assert MEDIUM_F["text"] in body

def test_issue_mode_still_stops_a_task_on_a_critical(...): ...   # waiting kind == "review_unresolved"
def test_human_mode_task_review_is_unchanged(lane, git): ...      # the existing test_review_findings_back_once_then_hitl covers it; keep it green
```

`MEDIUM_F = {"severity": "medium", "file": "src/one.py", "line": 3, "text": "<text>"}`. Copy `FINDING`'s shape at the top of the file.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py -k "issue_mode or review_findings_back" --import-mode=prepend -q`
Expected: FAIL (`("stopped", True)`, no `findings_queued`)

- [ ] **Step 3: Implement** the two branches in `_review_task`. Do not change `_raise_unresolved` or `_unresolved_approver`. `_task_message` (`feature_lane.py:1247-1259`) hardcodes the heading "Open review findings accepted by a human:", which would be false for a queued finding. When the run's events hold a `findings_queued` with `key == f"{tkey}/review"`, write the heading "Open review findings to be filed as issues:" instead. In every other case the message stays byte-identical. This is a private method, so the change adds no interface. Add the assertion `"Open review findings to be filed as issues:" in body` to the first test of Step 1.

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_feature_lane.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint, then commit**

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "Queue a task review's unresolved medium and high findings in issue mode"

---

### Task 6: File the queued findings after the PR opens

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5

**Files:**
- Create: `agentflow/finding_issue_lane.py`
- Modify: `agentflow/lanes.py` (add `FindingIssueLane` to the `Executor` bases, beside `sync_lane`/`ci_lane`)
- Modify: `agentflow/feature_lane.py:1341-1412` (`run_finish`: call `file_findings(key)` after `link`/`confirm_mergeable` and in the re-entry branch after `link`, before each `step_finished`; return `"stopped"` when it stopped), `:1646` (`_open_findings`), `:1843` (pass `run.id`)
- Modify: `agentflow/hitl.py:853-856` (the `finding_untracked` way-on, beside `review_unresolved`)
- Modify: `agentflow/tests/bin/gh` (the `issue create` and `label create` replies, plus the module docstring)
- Test: `agentflow/tests/test_finding_issue_lane.py` (new), `agentflow/tests/test_feature_lane.py` (the finish section, `:1008+`)

**Interfaces:**
- Consumes:
  - From Task 1: `finding_issues.pending`, `title`, `body`, `labels`, `create_argv`, `issue_number`.
  - From Task 2: `autonomy.finding_line`.
  - From Task 3: `state["finding_issues"]`.
  - `gitops._gh` and `GhError`, `safeio.write_text`, `hitl.raise_hitl(cfg, run, "finding_untracked", key, summary, extra=...)`, `overlays.security_path(cfg, self.ctx)`, `self.write_pr_body()`, `gitops.update_pr_body(worktree, url, body)`.
- Produces:
  - `FindingIssueLane.file_findings(self, key: str) -> str`:
    1. Take `pending(events)`. If it is empty, return `"done"`.
    2. If `run.state["pipeline"] == "vuln"` or the security overlay is on, raise `finding_untracked` with them all and return `"stopped"`.
    3. Create each label not yet created in this run (`gh label create <name>`). "already exists" in the `GhError` text counts as success. A failure emits `finding_label_failed(label, error[:300])` and the label is dropped from the argv.
    4. For each finding: `safeio.write_text(run.dir / "finding-issues" / f"{digest}.md", body)`, then `_gh(create_argv(...))`, then `issue_number(stdout)`, then emit `finding_issue_opened(digest, issue, url, key, severity)`. Catch only `GhError`, `OSError` and `ValueError`, and emit `finding_issue_failed(digest, error[:300])`.
    5. When at least one was opened in this call, write the PR body again (`update_pr_body`). A `GhError` there becomes `raise_hitl(..., "blocked", key, ...)` as in `run_finish`.
    6. If any finding is left, raise `finding_untracked` with each `finding_line`, and return `"stopped"`.
  - `ctx` for `body`: `run_id=run.id`, `pr_url=run.state["pr_url"]`, `source` is `#<params.issue>` or `Backlog item <params.module>` or `""`, and `attempts` is the number of `phase_rejected` events whose `phase` is the finding's phase (a queued event with `phase`), or `1` for a per-task finding (a queued event with `key`: one fix round runs before round 2).
  - `_open_findings(state, events, run_id: str = "")`: each line gains ` ([#N](url))` when `digest(run_id, {**f, "key": key})` is in `state["finding_issues"]`. The URL is the regex-checked one, never the finding's text.
  - Fake `gh`: `issue create` prints `${FAKE_GH_ISSUE_BASE:-https://github.com/acme/repo/issues/}<n>`, with `n` read from and bumped in `$FAKE_GH_LOG.issues` (starting at 101). `$FAKE_GH_ISSUE_REPLY`, when set, is printed instead. `$FAKE_GH_LABEL_EXISTS` makes `label create` write `label "<name>" already exists` to stderr and exit 1.

- [ ] **Step 1: Write the failing tests** in `test_finding_issue_lane.py`. They use the `gh` fixture and `begin_finish` of `test_feature_lane.py:1011-1033`. Move both to `conftest.py` only if a second file needs them; otherwise import them from there. Each test emits a `findings_queued` event on the run (two findings: one `medium`, one `high`, with `key` and `digest`) before `advance`.

```python
def test_finish_files_one_issue_per_queued_finding_and_links_it(flow_repo, gh):
    run = begin_finish(flow_repo); queue(run, [MEDIUM, HIGH])
    assert advance(run, flow_repo.cfg, RunOptions()) == "done"
    issues = [c for c in gh_calls(gh) if c[:2] == ["issue", "create"]]
    assert len(issues) == 2 and all("--body-file" in c and MEDIUM["text"] not in " ".join(c) for c in issues)
    assert [e["issue"] for e in flow_repo.events(run, "finding_issue_opened")] == [101, 102]
    assert ("--label", "agentflow:review-finding") in pairs(issues[0]) and ("--label", "severity:medium") in pairs(issues[0])
    body = (run.dir / "pr.md").read_text(encoding="utf-8")
    assert "[#101](https://github.com/acme/repo/issues/101)" in body
    assert (run.dir / "finding-issues" / f"{MEDIUM_DIGEST}.md").exists()

def test_a_re_entry_files_nothing_new(flow_repo, gh): ...           # retry/resume of finish → still 2 issue create calls
def test_an_issue_create_failure_stops_as_finding_untracked(flow_repo, gh, monkeypatch):
    # FAKE_GH_FAIL_ONCE="issue create" → 1 finding_issue_failed, 1 finding_issue_opened, waiting kind "finding_untracked",
    # the inbox lists the unfiled finding's finding_line; the resolver never takes it (NEVER_RESOLVED)
def test_approving_finding_untracked_ships_them_as_text(flow_repo, gh, monkeypatch): ...  # approve → "done", no new issue create
def test_retry_files_only_the_rest(flow_repo, gh, monkeypatch): ...  # run_control.retry → "done", 3 issue create calls total, 2 opened
def test_a_label_failure_is_an_event_and_the_issue_is_still_filed(flow_repo, gh, monkeypatch):
    # FAKE_GH_FAIL_ON="label create" → finding_label_failed per label, issues filed with no --label
def test_an_existing_label_is_no_failure(flow_repo, gh, monkeypatch): ...  # FAKE_GH_LABEL_EXISTS=1 → no finding_label_failed
def test_a_reply_that_is_no_issue_url_is_a_failure(flow_repo, gh, monkeypatch):  # Review Focus 3
    # FAKE_GH_ISSUE_REPLY="https://github.com/acme/repo/pull/9" → finding_issue_failed, finding_untracked, no link in pr.md
def test_a_security_run_at_filing_files_nothing(flow_repo, gh, monkeypatch):  # Review Focus 4
    # monkeypatch overlays.security_path → True → no issue create, finding_untracked lists both
def test_no_queued_findings_files_nothing(flow_repo, gh): ...  # the existing gh_calls sequence of test_finish_pushes_and_opens_draft_pr holds
```

In `test_feature_lane.py`, add one end-to-end test, the spec's Success Criterion: in `issue` mode a fixture run with a leftover `medium` finding ends `"done"` with a PR whose "Findings left open" links an issue the fake `gh` recorded, and no human stop.

- [ ] **Step 2: Run the tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issue_lane.py --import-mode=prepend -q`
Expected: FAIL (no `issue create` call; `ModuleNotFoundError: agentflow.finding_issue_lane`)

- [ ] **Step 3: Implement** the fake `gh` replies, `finding_issue_lane.py`, the `lanes.py` base, the `run_finish` calls, `_open_findings` links, and the `hitl._way_on` text. The text for `finding_untracked`: "Some findings could not be filed as GitHub issues. `approve` ships them as text in the pull request; `retry` files the ones still unfiled."

- [ ] **Step 4: Run the tests and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_finding_issue_lane.py agentflow/tests/test_feature_lane.py agentflow/tests/test_hitl.py --import-mode=prepend -q`
Expected: PASS

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 5: Lint, then commit**

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "File queued review findings as GitHub issues after finish opens the pull request"

---

### Task 7: Docs, changelog and version

**Depends on:** Task 6

**Files:**
- Modify: `docs/agentflow-playbook.md` §8 (the `issue` mode; the `finding_untracked` stop and its way on; under `block` the order is audit, push, PR, filing; a filed finding is runner-approved, so conformance reports it missed and auto-merge skips with `findings_filed`)
- Modify: `CLAUDE.md` and `ARCHITECTURES.md` (one module-map line each for `finding_issues.py` + `finding_issue_lane.py`)
- Modify: `CHANGELOG.md` (one `Added` line under `## [Unreleased]`, then the release rename), `pyproject.toml:7` and `agentflow/pack.py` `ENGINE_VERSION` (`3.28` → `3.29`, or past whatever `main` holds then)
- Test: `agentflow/tests/test_packaging.py`

**Interfaces:**
- Consumes: the names frozen in Global Constraints.
- Produces: none.

- [ ] **Step 1: Write the doc lines and the changelog entry**, then rename `## [Unreleased]` to `## [3.29] - <today>` and open a fresh empty `## [Unreleased]` above it. Bump both version strings to the same value.

- [ ] **Step 2: Run the packaging and portability tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py --import-mode=prepend -q`
Expected: PASS

Run: `bin/agentflow validate`
Expected: `0 warnings`

Run: `git diff --stat main -- agentflow/tests/fixtures/explain .agentflow`
Expected: no output (the goldens and the pack are untouched)

- [ ] **Step 3: Lint, then commit**

Run: `uvx ruff@0.17.4 check .`, which must print `All checks passed!`.
Commit message: "Document review findings filed as issues and release 3.29"
