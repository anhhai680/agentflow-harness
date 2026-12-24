# Vuln lane: batch all open alerts into one run Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow run vuln --all-alerts`, and one Backlog card, patch every open Dependabot alert in one run and one PR, with each target proved by the probe and every alert left out named.

**Architecture:** One pure module, `vuln_batch`, owns what a target is and which targets a run still keeps; it derives the kept set from `alert.json` and the run's own events, so the probe, conformance, pins, dependency review and PR can't disagree. Small modules around it do the reads: `vuln_start` (intake), `vuln_holds` (which runs hold which alerts), `vuln_pr` (the PR section) and `alert_cards` (Backlog cards). No workflow step is added.

**Tech Stack:** Python 3.12 stdlib + `pyyaml`; pytest with the fake agent and the fake `gh`; plain JS for the board.

**Spec:** `docs/specs/agentflow-vuln-batch.md` (approved). Read the section a task names before writing its code.

## Global Constraints

- Engine imports stay stdlib + `yaml`. No new `# noqa`, `# type: ignore` or `# pragma: no cover`. No project strings in engine files.
- A new engine module is imported by an existing one **in the task that creates it** (`test_invariants.py` fails otherwise).
- **Size limit, tests included:** no file may cross 1,000 lines, and one already over may not grow. Net zero or smaller in every task: `backlog.py`, `config.py`, `config_edit.py`, `pipeline.py`, `module_queue.py`, `dashboard.py`, `feature_lane.py`, `hitl.py`, `test_backlog.py`, `test_dashboard.py`, `test_config_edit.py`, `test_vuln_lane.py`. `vuln.py` (1,085) must be under 1,000 after Task 1 and stay there. Near the limit: `flow_control.py` 927, `ci_lane.py` 991 (not edited), `board.js` 876. Check with `wc -l` before and after; new tests go in the new files named below.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical, so no step is added to a lane. `.agentflow/**`, `.claude/**` and `agentflow/tests/fixtures/invariants/**` are not touched.
- Only `vuln.py`, `forge_github.py`, `tracker_github.py`, `doctor.py` and `github_auth.py` may run `gh`. New modules call `vuln.*` or `forge.for_repo` (`test_host_seams.py`).
- `vuln.batch` defaults to `true`. With `false`, cards, branches and PR text are as today, and the existing vuln and Backlog tests pass with no change but that key in their fixtures.
- The cap is `vuln.ALERTS_MAX` (100) alerts, one listing call. Descriptions in a batch's `alert.md` are cut to 2,000 characters.
- `--alert N` and `--advisory` runs keep today's `triage.md`, PR section, branch and warnings byte for byte. Batch formats apply only when `vuln_batch.is_batch(facts)`.
- Never: a model removes a target without a person; an alert shown as fixed that the probe never named; a change to a Dependabot PR.
- **Security:** Tasks 4 to 10 read untrusted alert, repository, model or cache text. Build them with `security-and-hardening` and review them with the `security-auditor` agent; each lists its checks. An alert's description, summary or references go only into `alert.md`, under `DATA_NOTE`: never into an event, the PR, the board, a branch name or argv.
- Each task ends with `uvx ruff@0.17.4 check .` printing `All checks passed!` and the portability gate passing. Agents never commit: the runner commits, with the message each task gives.

Test commands are written `T <files>`, short for `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`. Write it out in full. Test file names are under `agentflow/tests/`. The portability gate is `T agentflow/tests/test_portability.py agentflow/tests/test_invariants.py`.

## Review Focus

1. **A left-out alert shares an advisory id with a kept target** (one GHSA in two manifests, one skipped): the probe goes on naming the id, so the run can never say "cleared". The triage page warns before the approval, and the run stops rather than pass. Task 6, `test_a_skip_that_shares_an_id_is_flagged`; Task 7, `test_a_shared_id_never_clears`.
2. **`vuln.batch` is switched off while a batch run is live**: the per-package cards come back, and none of the batch's packages can be started a second time. Task 10, `test_batch_off_still_honours_a_live_batch_run`.
3. **The batch PR was merged a minute ago, or GitHub can't be read**: a start reads the PR's state fresh, so a merged PR does not refuse it; an unread one does, and the refusal says how to go on. Task 5, `test_a_start_reads_the_pr_state_fresh`.
4. **Two npm targets pinned in the same `package.json`**: each pin is judged by its own rule and neither is refused as "another package". Task 8, `test_two_pins_in_one_manifest`.
5. **A batch near the cap** (100 alerts, long names): every alert is in the PR, and none is lost to a 300-character cut. Task 9, `test_a_hundred_alerts_are_all_named`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/vuln_batch.py` (new, ~320 lines) | Every batch rule: targets, selection, triage matching, skips, the kept set. Pure: no file, git, clock or `gh`. Fails closed. | Task 4 | `vuln` (inside functions), `vuln_bump`, `vuln_start`, `vuln_holds`, `vuln_pr`, `flow_control`, `approval_ramp`, `speculation`, `pipeline`, `bug_eval`, `pin_lane` |
| `agentflow/vuln_start.py` (new, ~220 lines) | How a vuln run starts: the parameter checks (moved from `pipeline.start`) and the `--all-alerts` intake. | Tasks 1, 5 | `pipeline`, `intake` |
| `agentflow/vuln_holds.py` (new, ~130 lines) | Which vuln runs hold which targets, and what their PRs' states are. | Task 5 | `vuln_start`, `alert_cards` |
| `agentflow/vuln_pr.py` (new, ~230 lines) | The PR's Security advisory section, moved out of `vuln.py`. | Tasks 1, 9 | `vuln` (inside `pr_lines`), `pin_lane` |
| `agentflow/alert_cards.py` (new, ~260 lines) | Alert groups in the Backlog: read, check, hold, and the `alert:all` card. It never touches `backlog_state.json` itself. | Tasks 2, 10 | `backlog` |
| `test_vuln_batch.py`, `test_vuln_batch_config.py`, `test_vuln_batch_start.py`, `test_vuln_batch_triage.py`, `test_vuln_batch_probe.py`, `test_vuln_batch_pins.py`, `test_vuln_batch_pr.py`, `test_alert_cards.py`, `test_vuln_batch_prompts.py`, `test_vuln_batch_lane.py` (new) | One per task, named there | | |

`vuln_batch.standing` is the deep part: one call hides intake exclusions, approved skips and the probe's verdict, and each consumer asks it instead of reading events. `vuln.py` stays the leaf (it imports the others only inside functions).

**Internal data, additive to the spec's `targets`** (no public interface changes):
- `alert.json` of a batch: `source: "dependabot"`, `alert: null`, `package`/`ecosystem`/`manifest` `""`, `advisories: []`, the unions, `targets`, `left_out: [{ecosystem, package, manifest, alerts, ids, urls, reason}]` and `capped: bool`.
- `triage_rendered` keeps `facts` (`{}` for a batch) and gains `targets: [{ecosystem, package, manifest, matched, skip, facts}]`. The identity comes from `alert.json`, never from the model.
- `target_dropped {key, ecosystem, package, manifest, ids, reason}`: an audit record. No rule reads it.
- `targets.md` in a batch run's directory: which targets to patch and which are left out, written by the runner.

Order: 1–3 together, then 4, then 5 and 6 together, then 7 and 10 together, then 8 and 11 together, then 9, then 12.

---

### Task 1: Move the PR section and the start checks into their own modules

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/vuln_pr.py`, `agentflow/vuln_start.py`
- Modify: `agentflow/vuln.py:946-1085`, `agentflow/pin_lane.py:205-222`, `agentflow/pipeline.py:210-231`
- Test: none new (a pure move; the existing tests are the proof)

**Interfaces:**
- Produces:
  - `vuln_pr.pr_lines(run: Run, pushed_tree: str = "", pushed_sha: str = "") -> list[str]` (same defaults as today's), `vuln_pr.TARGET_MAX = 64`, `vuln_pr.code(text: str) -> str` (today's `vuln._code`)
  - `vuln_start.check(cfg: Config, lane: str, params: Mapping, from_phase: str | None) -> None`: raises today's `ValueError`s with today's exact text and order
  - `vuln.pr_lines` stays as a delegator with an import inside the function. `vuln.TARGET_MAX` stays defined in `vuln.py`, and `vuln_pr` imports it. `vuln.code_change_paths` stays where it is.

- [x] **Step 1: Record the baseline.** Run: `T agentflow/tests/test_vuln.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln_major.py` — Expected: PASS
- [x] **Step 2: Move `SCOPE_SHOWN`, `_code`, `_probe_line`, `_versions`, `_review_line` and the body of `pr_lines` to `vuln_pr.py`**, unchanged. `pin_lane` uses `vuln_pr.code` and `vuln_pr.TARGET_MAX`.
- [x] **Step 3: Move the vuln checks of `pipeline.start` (lines 210–231) into `vuln_start.check`**, unchanged, and call it from the same place. `_past_triage` moves too if nothing else uses it.
- [x] **Step 4: Run Step 1's command, `T agentflow/tests/test_pipeline.py agentflow/tests/test_auto_merge.py`, lint and the portability gate.** Expected: PASS, with no test file changed. `wc -l agentflow/vuln.py agentflow/pipeline.py`: under 1,000, and under 1,347.
- [x] **Step 5: Commit** — `Move the vuln PR section and start checks into their own modules`

### Task 2: Move the alert cards out of `backlog.py`

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/alert_cards.py`
- Modify: `agentflow/backlog.py:762-860`
- Test: none new (a pure move)

**Interfaces:**
- Produces, in `alert_cards`:
  - `alerts_on(cfg: Config) -> bool`
  - `read(cfg: Config, repo: Path) -> dict`: the keys to save. Success: `alerts`, `alerts_note`, `alerts_at`; a failed listing: only `alerts_note`. Never raises.
  - `synced(cfg: Config, state: dict) -> list[dict]`
  - `vuln_runs(runs: list[Run]) -> list[tuple[Run, dict | None]]`, `holder(group: dict, vuln_runs: list[tuple[Run, dict | None]]) -> Run | None`
  - `reason_of(exc: BaseException) -> str` (today's `backlog._reason`)
- `alert_cards` never imports `backlog`. `backlog` keeps the names its tests and `dashboard.py` use: `_alerts_on`, `_synced_alerts` and `_reason` as imported aliases, and `sync_alerts(cfg, repo) -> str` as the wrapper that clears the cache when sync is off, saves what `read` returned and returns the note.

- [x] **Step 1: Record the baseline.** Run: `T agentflow/tests/test_backlog.py agentflow/tests/test_vuln_ghe.py` — Expected: PASS
- [x] **Step 2: Move the block** with the names above.
- [x] **Step 3: Run Step 1's command, `T agentflow/tests/test_dashboard.py -k alert`, lint and the portability gate.** Expected: PASS, with no test file changed. `backlog.py` is at least 70 lines shorter (Task 10 needs the room).
- [x] **Step 4: Commit** — `Move the Backlog's alert cards into alert_cards.py`

### Task 3: The `vuln.batch` key

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/vuln_policy.py`, `agentflow/config.py:1974-1982`, `agentflow/config_edit.py:239-243`, `agentflow/config_validate_lanes.py` (`vuln()`), `agentflow/defaults/config.yaml:145-149`, `docs/agentflow-playbook.md` §14 (beside `vuln.sync`)
- Test: `agentflow/tests/test_vuln_batch_config.py` (new); in place, with no added line: `agentflow/tests/test_config_edit.py:1775`, `agentflow/tests/test_backlog.py:1637` (`_vuln`), `agentflow/tests/test_dashboard.py:2731` (`adash`), `agentflow/tests/test_vuln_ghe.py:43,144`

**Interfaces:**
- Produces: `VulnPolicy.batch: bool = True`. Spec §1.

- [x] **Step 1: Write the failing tests**

```python
def test_batch_is_on_by_default(sparse_repo):
    assert load_config(sparse_repo / ".agentflow/config.yaml").vuln.batch is True

@pytest.mark.parametrize("value", ["yes please", 1, None, []])
def test_batch_must_be_a_bool(tmp_cfg, value): ...   # refused the way `vuln.sync` refuses the same value, naming `vuln.batch`
```

In the existing vuln form test, add `("vuln", "batch")` to the asserted fields, saving `false` and reading it back. In the four fixtures, add `"batch": False` to the existing `vuln` dict.

- [x] **Step 2: Run** `T agentflow/tests/test_vuln_batch_config.py agentflow/tests/test_config_edit.py -k "batch or vuln"` — Expected: FAIL (no `batch`)
- [x] **Step 3: Add the key**, line-neutral in the two big files: in `config.py`, put `batch=_optional(vuln, "batch", "vuln", bool, True)` on the `sync=` line; in `config_edit.py`, join the two `min_severity` lines and add `(("vuln", "batch"), "All open alerts in one run and one PR", {"kind": "bool"})`. Defaults line: `batch: true                  # true: one Backlog card and one run for every open alert; false: one per package and manifest`.
- [x] **Step 4: Add the §14 line:** `vuln.batch`: `true` (the default) makes the alert cards one card whose Start runs `--all-alerts`; `false` gives one card and run per package and manifest. `validate` wants a bool. It does not change `--alert N` or `--all-alerts` on the command line.
- [x] **Step 5: Run** `T agentflow/tests/test_vuln_batch_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_config.py agentflow/tests/test_backlog.py agentflow/tests/test_vuln_ghe.py`, then `bin/agentflow validate`, lint and the portability gate. Expected: PASS, `0 warnings`.
- [x] **Step 6: Commit** — `Add the vuln.batch setting`

### Task 4: Targets and the kept set

**Depends on:** Task 1

**Files:**
- Create: `agentflow/vuln_batch.py`
- Modify: `agentflow/vuln.py` (`gather_alert`, `gather_advisory`: one `targets` entry each)
- Test: `test_vuln_batch.py`

**Interfaces:**
- Consumes: `vuln.parse_alert`, `vuln.same_package`, `vuln.severity_at_least`, `vuln.SEVERITIES`, `vuln.ALERTS_MAX`, `vuln.AlertError`; `autonomy.AUTO_BY` (inside the function).
- Produces (all in `vuln_batch`):

```python
Key = tuple[str, str, str]  # (ecosystem, package, manifest)

@dataclass(frozen=True)
class Target:
    ecosystem: str; package: str; manifest: str; severity: str
    ids: tuple[str, ...]; alerts: tuple[int, ...]; advisories: tuple[dict, ...]; dependabot_prs: tuple[int, ...]
    # .key -> Key; .row() -> dict (the spec's `targets` entry)

@dataclass(frozen=True)
class LeftOut:
    ecosystem: str; package: str; manifest: str
    alerts: tuple[int, ...]; ids: tuple[str, ...]; urls: tuple[str, ...]; reason: str   # .key, .row()

@dataclass(frozen=True)
class Selection:
    targets: tuple[Target, ...]; left_out: tuple[LeftOut, ...]; capped: bool

@dataclass(frozen=True)
class Standing:
    kept: tuple[Target, ...]; left_open: tuple[LeftOut, ...]

NO_PATCH = "no patched version yet"
UNREADABLE = "the alert could not be read"
NO_MANIFEST = "the manifest is not a file at project.fork_from"
HELD = "held by run {run}"
SKIPPED = "skipped at triage: {reason}"
NOT_REPRODUCED = "the probe did not name it before the patch"

def is_batch(facts: Mapping) -> bool                       # source "dependabot" and `alert` is None
def targets_of(facts: Mapping) -> list[Target]             # no `targets` key: one target from the top-level facts
def left_out_of(facts: Mapping) -> list[LeftOut]
def union(targets: Sequence[Target]) -> dict               # {"alerts", "ids", "severity", "dependabot_prs"}
def select(listing: object, floor: str, is_file: Callable[[str], bool],
           held: Callable[[Key, Collection[int]], str | None]) -> Selection
def reproduced(targets: Sequence[Target], matched: Collection[str]) -> tuple[list[Target], list[Target]]
def match_triage(targets: Sequence[Target], reported: object) -> tuple[list[dict | None], int]  # one per target; count of entries that match none
def proposed_skips(events: Sequence[Mapping], phase: str | None = None) -> dict[Key, str]
def approved_skips(events: Sequence[Mapping]) -> dict[Key, str]
def unskipped(facts: Mapping, events: Sequence[Mapping]) -> list[Target]
def standing(facts: Mapping, events: Sequence[Mapping]) -> Standing
```

Rules the signatures don't settle:
- **`targets_of`** raises `AlertError` for a `targets` that is present but malformed or empty, or has an entry with no id. It never falls back to the top-level facts then.
- **`select`**: group by key, targets ordered by lowest alert number. Within a group, alerts with no patched version go to `left_out`, and the target holds only the rest (its `ids` too). An unreadable entry is left out with its `number` when that is a positive int, else with no alert. Test the hold before the manifest. `capped` when the listing has `ALERTS_MAX` entries or more. A closed or below-floor alert is ignored. A listing that is no list raises `AlertError`.
- **`match_triage`**: a dict matches the only target of a one-target run whatever it names. Otherwise `reported` is a list of dicts, matched by `vuln.same_package` and an equal `manifest`. Two entries for one target count as no match.
- **`approved_skips`**: the skips of the last `triage_rendered`, only when the last `phase_approved` or `phase_rejected` of its phase after it is a `phase_approved` with a non-empty `by` other than `AUTO_BY`. Otherwise `{}`.
- **`standing`**: `kept` is `unskipped`, then filtered by `reproduced` against `matched` of the **last** `expectation_checked` with `expect: advisory_present` and `ok: true` (no such event: no filter). `left_open` is the intake's, then skipped, then not reproduced.

- [x] **Step 1: Write the failing tests**

```python
def test_facts_without_targets_read_as_one_target(): ...
    # today's alert.json shape -> [t]; t.key == ("pip", "requests", "requirements.txt"), t.ids and t.alerts as at the top level
@pytest.mark.parametrize("bad", [[], "x", [{}], [{**ROW, "ids": []}], [{**ROW, "alerts": ["1"]}]])
def test_malformed_targets_are_refused(bad): ...           # AlertError
def test_select_groups_and_leaves_out_with_reasons(): ...
    # 42 requests ok, 43 requests no patch, 44 flask manifest gone, 45 django held by "r9", 46 no `security_vulnerability`
    # targets == [requests: alerts (42,)]; {alerts: reason} == {(43,): NO_PATCH, (44,): NO_MANIFEST, (45,): "held by run r9", (46,): UNREADABLE}
def test_select_ids_exclude_the_unpatched_alert(): ...     # 43's GHSA is not in the target's ids
def test_select_says_when_the_cap_is_hit(): ...            # 100 entries -> capped True; 99 -> False
def test_union_is_highest_severity_and_ordered_ids(): ...
def test_reproduced_is_per_target(): ...                   # matched {A1} over A(ids A1,A2), B(ids B1) -> ([A], [B])
def test_match_triage(): ...
    # list by package+manifest; "Requests" matches "requests" for pip; same package in two manifests stays apart;
    # duplicate -> None; unknown entry counted; {} for one target -> matched; "text" -> all None
def test_only_a_person_approves_a_skip(): ...
    # none, AUTO_BY, by="" and a rejection after the approval -> {}; by="me" -> {key: reason}; a later triage_rendered resets it
def test_standing_combines_the_three_sources(): ...
def test_standing_uses_the_last_ok_present_check(): ...    # an ok:false event and an earlier ok one are ignored
def test_a_new_run_writes_targets(flow_repo, gh_alerts): ...   # --alert 42 and --advisory: one entry equal to the top-level facts
```

- [x] **Step 2: Run** `T agentflow/tests/test_vuln_batch.py` — Expected: FAIL (no module)
- [x] **Step 3: Implement `vuln_batch.py`** and add `targets` to the two gather functions (import inside the function).
- [x] **Step 4: Security checks:** every value read from facts or events is type-checked before use; a reason is one line of at most 300 characters; nothing here returns a description, summary or reference.
- [x] **Step 5: Run** `T agentflow/tests/test_vuln_batch.py agentflow/tests/test_vuln.py agentflow/tests/test_vuln_lane.py`, lint and the portability gate — Expected: PASS. An existing test that compares the whole `alert.json` gains the `targets` key in place.
- [x] **Step 6: Commit** — `Read a vuln run's alerts as targets and derive the kept set from its events`

### Task 5: `agentflow run vuln --all-alerts`

**Depends on:** Task 1, Task 3, Task 4

**Files:**
- Create: `agentflow/vuln_holds.py`
- Modify: `agentflow/vuln_start.py`, `agentflow/intake.py`, `agentflow/run_cli.py:243,383,419`, `agentflow/flow.py:191-199,543`, `agentflow/module_queue.py:1241-1272`
- Test: `test_vuln_batch_start.py`

**Interfaces:**
- Consumes: Task 4's `select`, `union`, `targets_of`, `standing`, `is_batch`; `vuln.list_open_alerts`, `open_dependabot_prs`, `prs_naming`, `MANIFEST_MAX`; `gitops.commit_at`, `gitops.read_blob`; `forge.for_repo(...).pr_merge_state`; `config_trust.pin_hosts`; `module_queue.issue_run_holds`.
- Produces:
  - `vuln_holds.Pr(state: str, number: int | None)`, with `state` one of `OPEN`, `MERGED`, `CLOSED`, or `""` for not read
  - `vuln_holds.read_pr(cfg: Config, run: Run) -> Pr` (never raises; the pattern is `claim_sync._pr_outcome`)
  - `vuln_holds.Hold(run_id: str, live: bool, batch: bool, pr: Pr | None, targets: tuple[Target, ...], left_open: tuple[LeftOut, ...], started_alert: int | None)`
  - `vuln_holds.holds(runs: list[Run], read: Callable[[Run], Pr]) -> list[Hold]`, oldest first
  - `vuln_start.gather_all(cfg: Config, repo: Path, fork: str) -> tuple[dict, dict[str, bytes], list[str]]`
  - `vuln_start.refuse_second_batch(run: Run) -> None`
  - Run parameter `all_alerts: True`; `SPAWN_PARAMS` gains `"all_alerts"`. `vuln_alert_read` gains `targets`.
  - For later tests: `test_vuln_batch_start.batch_run(flow_repo, gh_alerts, patch=None) -> Run`, a run over alerts 42 (`requests`, `requirements.txt`) and 50 (`flask`, `web/requirements.txt`) with `AUDIT2`, a scanner that names each package's own GHSA id while its file pins the old version.

**Hold rules:** a run that is archived, failed or cancelled holds nothing. A live run holds its targets; one whose facts can't be read holds the alert it was started with (`started_alert`). A `done` run holds only with a `pr_url` whose state is `OPEN` or `""`.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_packages_make_one_run(flow_repo, gh_alerts): ...
    # params["all_alerts"] is True, "alert" not in params; branch "flow/vuln/batch-ghsa-cfgh-2345-vwxj" (as `slugify` writes it)
    # alert.json: alert None, two targets, unions; one alerts listing call in gh_alerts.calls
def test_left_out_alerts_warn_and_do_not_refuse(flow_repo, gh_alerts): ...   # one intake_warning each; alert.json["left_out"] holds them
def test_an_empty_batch_refuses_and_leaves_no_run(flow_repo, gh_alerts): ... # ValueError names each reason; the runs dir is empty
def test_the_cap_is_said(flow_repo, gh_alerts): ...
    # the warning "only the first 100 open alerts were read: run again after this pull request merges"; capped True
def test_alert_md_is_data_and_cut(flow_repo, gh_alerts): ...
    # starts with DATA_NOTE; a 5,000-char description becomes 2,000 plus " […]"; its text is in no event and not in alert.json
@pytest.mark.parametrize("params", [{"alert": "42"}, {"advisory": GHSA}, {"package": "x"}])
def test_all_alerts_stands_alone(flow_repo, gh_alerts, params): ...          # ValueError
def test_all_alerts_is_for_the_vuln_lane(flow_repo, gh_alerts): ...          # `run bug --all-alerts` refused
def test_a_live_batch_refuses_a_second(flow_repo, gh_alerts): ...            # the message names the run
@pytest.mark.parametrize("state,refused", [("OPEN", True), ("MERGED", False), ("CLOSED", False)])
def test_a_start_reads_the_pr_state_fresh(flow_repo, gh_alerts, monkeypatch, state, refused): ...
    # plus: a gh error refuses, and the text says to merge or close the PR, or `agentflow archive <run>`
def test_a_single_run_holds_its_target_only(flow_repo, gh_alerts): ...       # live `--alert 42`: the batch takes flask, leaves requests "held by run <id>"
def test_alert_n_still_starts_beside_a_batch_setting(flow_repo, gh_alerts): ...  # vuln.batch true and false
def test_the_later_of_two_racing_batches_stops(flow_repo, gh_alerts): ...    # two runs created before either saves: the earlier goes on, the later raises
def test_cli_flag_explain_and_spawn(...): ...
    # `run vuln --all-alerts --dry-run` creates no run; `explain vuln --all-alerts` calls no gh; spawn_run argv holds "--all-alerts" with no "="
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_start.py` — Expected: FAIL (`--all-alerts` is unknown)
- [ ] **Step 3: Implement `vuln_holds.py`.** Import `module_queue` inside the function: `intake` reaches this module, and an import at the top could close a cycle.
- [ ] **Step 4: Implement `gather_all`** in this order: refuse when `vuln.source` is off; refuse when a batch hold exists (fresh `read_pr`); list once; `select`, with each manifest read once at the fork commit; refuse an empty selection; then the Dependabot PRs in one call (a failure is a warning, not a refusal). Slug: `slugify(f"batch-{targets[0].ids[0]}")`. A listing refused with 403 or 404 keeps `PERMISSION_HINT`. `alert.md`: `DATA_NOTE`, a list of the targets, then one `##` block per target with today's facts per alert.
- [ ] **Step 5: Wire it.** `vuln_start.check` gains the `all_alerts` rules and names `--all-alerts` in its "starts from" message. `intake.gather` calls `gather_all`; `intake.save` calls `refuse_second_batch(run)` before it writes. That function refuses when another live run with `all_alerts` started earlier (`started_at`, then id). `--all-alerts` is `store_true` in `run` and `explain`. In `spawn_run`, change only the `argv.append` line: `"--all-alerts" if name == "all_alerts" else f"--{name}={text}"`.
- [ ] **Step 6: Security checks:** manifests are read with `gitops.read_blob` at the fork commit, never from the work tree; package, manifest and ids come only from `parse_alert`; no alert text reaches argv or the branch but the validated GHSA id; a PR reply is used only through `MergeState`'s fields.
- [ ] **Step 7: Run** `T agentflow/tests/test_vuln_batch_start.py agentflow/tests/test_vuln.py agentflow/tests/test_vuln_ghe.py agentflow/tests/test_module_queue.py agentflow/tests/test_host_seams.py`, lint and the portability gate — Expected: PASS
- [ ] **Step 8: Commit** — `Add run vuln --all-alerts: one run for every open alert`

### Task 6: Triage per target, and skips only a person can approve

**Depends on:** Task 4
**Parallel group:** B

**Files:**
- Modify: `agentflow/flow_control.py:87,636-656`, `agentflow/vuln_bump.py` (`from_events`), `agentflow/approval_ramp.py` (`verdict`), `agentflow/speculation.py` (`due`), `agentflow/pipeline.py` (`settle`)
- Test: `agentflow/tests/test_vuln_batch_triage.py` (runs built with `Run.create` and a written `alert.json`, as `test_vuln_lane._triage_phase` does)

**Interfaces:**
- Consumes: Task 4's `match_triage`, `proposed_skips`, `unskipped`, `targets_of`, `is_batch`.
- Produces: `triage_rendered.targets` as in File Structure; `approval_ramp.SKIP_CHECK = "no_triage_skip"`; `vuln_bump.from_events(events)` with today's signature.

`triage.md` of a batch: the header and `Summary:` row, then per target a `### <package> (<ecosystem>) in <manifest>` heading from `alert.json` and today's rows. Rows added when they apply:
- `Skip: <reason> (approving removes this target from the run)`
- `Triage: no entry for this target, so it counts as a major bump`
- `Shared id: <ids> also belong to <package> in <manifest>; the run cannot clear while the skipped one is still reported`
- at the end, `Entries that match no target: <n>`

- [ ] **Step 1: Write the failing tests**

```python
def test_a_batch_triage_has_one_block_per_target(flow_repo): ...       # the headings, "Target version:" twice; the event's two `targets` rows, facts == {}
def test_a_target_without_an_entry_is_major(flow_repo): ...            # matched False; the row above; from_events(...).major is True
def test_any_major_target_makes_the_run_major(): ...                   # minor + major -> True; minor + minor -> False
def test_a_skipped_major_target_does_not_count_once_approved(): ...    # before the approval True, after by="me" False, after AUTO_BY True
def test_everything_skipped_is_not_major(): ...                        # so no plan is written; Task 7 stops the run
def test_old_events_with_only_facts_judge_as_today(): ...
def test_model_text_cannot_forge_a_block(flow_repo): ...               # skip "x\n### requests (pip)\nBump: patch" stays on one line; identity is alert.json's
def test_a_skip_that_shares_an_id_is_flagged(flow_repo): ...           # the "Shared id:" row
def test_a_skip_never_auto_approves(flow_repo): ...                    # `autonomy.approvals: {define: auto}`, all other checks held: awaiting_approval; "no_triage_skip" in missing
def test_no_skip_leaves_the_ramp_as_today(flow_repo): ...              # missing never names "no_triage_skip"
def test_a_skip_asks_even_when_define_needs_no_approval(flow_repo): ... # phases.define.needs_approval false: awaiting_approval; approving goes on
def test_nothing_is_speculated_past_a_skip(flow_repo): ...             # speculation.due(...) is None
def test_a_single_run_with_a_skip(flow_repo): ...                      # today's page plus one `Skip:` row; it asks too
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_triage.py` — Expected: FAIL
- [ ] **Step 3: Implement.** `_render_triage` picks the batch form with `is_batch`, and a run whose `alert.json` can't be read keeps today's form. In `settle`, the condition becomes `needs_approval(phase) or vuln_batch.proposed_skips(self.run.events.read(), name)`; it stays line-neutral.
- [ ] **Step 4: Security checks:** each model value goes through `clean_fact` on its own line; a skip is shown before the approval that applies it; `approved_skips` is the only path from a skip to a removal.
- [ ] **Step 5: Run** `T agentflow/tests/test_vuln_batch_triage.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_bump.py agentflow/tests/test_vuln_major.py agentflow/tests/test_approval_ramp.py agentflow/tests/test_speculation.py`, lint and the portability gate — Expected: PASS
- [ ] **Step 6: Commit** — `Triage each target of a vuln run, and let only a person approve a skip`

### Task 7: The probe proves each target

**Depends on:** Task 5, Task 6

**Files:**
- Modify: `agentflow/vuln_batch.py` (`targets_page`), `agentflow/vuln.py` (`run_probe`), `agentflow/bug_eval.py:255-315`, `agentflow/conformance.py:258-271`, `agentflow/workspace.py:26`
- Test: `test_vuln_batch_probe.py`

**Interfaces:**
- Consumes: `vuln_batch.unskipped`, `standing`, `reproduced`; `batch_run` (Task 5).
- Produces: `target_dropped` events; `runs/<run>/targets.md`, in `workspace.INPUT_FILES`; `vuln_batch.targets_page(standing: Standing) -> str` (`## Patch` and `## Left out`, one line per target with package, ecosystem, manifest and, when left out, the reason).

This is the spec's riskiest change (§5). `run_probe` keeps its signature and picks the ids: every `unskipped` target's for `advisory_present`, every `standing(...).kept` target's for `advisory_cleared`. **An empty id list is the verdict `failed` and runs nothing**: `judge` would read it as `absent`.

- [ ] **Step 1: Write the failing tests**

```python
def test_a_probe_that_sees_one_ecosystem_drops_the_other(flow_repo, gh_alerts): ...
    # the scanner reads only requirements.txt: advisory_red done; one target_dropped (flask, NOT_REPRODUCED); targets.md lists it under "## Left out"
def test_nothing_reproduced_stops(flow_repo, gh_alerts): ...           # stop kind advisory_not_reproduced; the patch never ran
def test_fixing_one_of_two_fails_the_fix_loop(flow_repo, gh_alerts): ... # the patch fixes requests only: the gate result names flask's id; the second patch call passes
def test_a_dropped_target_is_not_required_to_clear(flow_repo, gh_alerts): ...
def test_a_skipped_target_is_not_probed_for(flow_repo, gh_alerts): ...   # approved skip of flask: red passes on requests; no target_dropped for flask
def test_everything_skipped_stops_the_run(flow_repo, gh_alerts): ...     # stop kind blocked, human_only, "cancel"; no probe ran
def test_a_shared_id_never_clears(flow_repo, gh_alerts): ...             # skipped and kept targets share a GHSA that stays reported: never `absent`
def test_no_ids_is_failed_never_absent(flow_repo, gh_alerts, monkeypatch): ...
def test_cleared_counts_only_after_the_last_present(): ...               # conformance: present, cleared, present on another tree -> not ok
def test_finish_reprobes_the_kept_set(flow_repo, gh_alerts): ...         # a base merge after the clearance: probed again, passes, and the dropped id does not block it
def test_an_old_run_without_targets_probes_as_today(flow_repo, gh_alerts): ...  # `targets` removed from alert.json mid-run
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_probe.py` — Expected: FAIL
- [ ] **Step 3: Implement.** `_run_probe_step` stops first when `unskipped` is empty. After an ok present check it emits `target_dropped` per newly dropped target and, for a batch, writes `targets.md` with `safeio.replace_file`. The two summaries name the kept ids. `_advisory_cleared` requires the cleared check after the **last** ok present check.
- [ ] **Step 4: Security checks:** the kept set comes from `standing` alone, never from a file an agent can write; `targets.md` is written by the runner in the run directory and holds only validated fields and `clean_fact` reasons; a probe the guards refused (`forbidden`) drops nothing.
- [ ] **Step 5: Run** `T agentflow/tests/test_vuln_batch_probe.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py agentflow/tests/test_conformance.py agentflow/tests/test_workspace.py`, lint and the portability gate — Expected: PASS
- [ ] **Step 6: Commit** — `Judge the audit probe per target, and drop what it never named`

### Task 8: The pin check and the dependency review cover every kept target

**Depends on:** Task 7
**Parallel group:** C

**Files:**
- Modify: `agentflow/transitive_pin.py:252-298`, `agentflow/pin_lane.py`, `agentflow/vuln.py` (`review_dependencies`)
- Test: `agentflow/tests/test_vuln_batch_pins.py`

**Interfaces:**
- Consumes: `standing(...).kept`; the last `triage_rendered.targets` rows.
- Produces:
  - `transitive_pin.check(rule, head_manifest_text, base_manifest_text, also: Collection[str] = ())`: `also` names the other npm targets of the same `package.json`. An entry whose key names exactly one package, and that one is in `also`, is not "another package"; a key naming two packages still is.
  - `pin_lane.current_rule(cfg, run)`: a `required` rule if any kept target has one, else the first rule, else `None`.
  - One `pin_checked` per check, as today. For a batch, `package` is `""`, `ok` means every target passed, `mode` is `required` when any target's is, and `status`/`reason` come from the first refusal, else the first check that can't run (its reason starts with the package). It adds `targets: [{package, manifest, ok, status, mode, fields, version, reason}]`.

- [ ] **Step 1: Write the failing tests**

```python
def test_two_pins_in_one_manifest(flow_repo, gh_alerts): ...           # lodash and minimist, both transitive patches: both pins -> ok, two rows
def test_one_missing_pin_refuses_the_step(flow_repo, gh_alerts): ...   # the reason names minimist; the fix loop gets it; the event is ok False
def test_a_third_package_is_still_refused(): ...                       # check(..., also=("minimist",)) with an added "left-pad" -> REFUSED
def test_a_key_naming_two_packages_is_still_refused(): ...             # "lodash/minimist"
def test_two_folders_are_checked_apart(flow_repo, gh_alerts): ...      # web/ and api/: an entry in web/ does not satisfy api/, and `also` does not cross folders
def test_a_dropped_or_skipped_target_needs_no_pin(flow_repo, gh_alerts): ...
def test_a_pip_target_beside_an_npm_one(flow_repo, gh_alerts): ...     # one row, for the npm target
def test_review_needs_a_change_to_every_kept_package(...): ...
    # the compare shows requests only -> dependency_review_failed naming flask; both -> ok; a dropped package is not needed; one hit is listed once
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_pins.py` — Expected: FAIL
- [ ] **Step 3: Implement.** `also` holds only targets that have a rule of their own, so every allowed entry is judged by one. `review_dependencies` makes one request and calls `review_changes` once per kept target.
- [ ] **Step 4: Security checks:** an entry excused by `also` is always judged by that package's own rule in the same pass; the symlink and workspace-owner refusals run once per manifest folder; an unread `alert.json` is still "cannot run".
- [ ] **Step 5: Run** `T agentflow/tests/test_vuln_batch_pins.py agentflow/tests/test_transitive_pin.py agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_auto_merge.py`, lint and the portability gate — Expected: PASS
- [ ] **Step 6: Commit** — `Check the npm pin and the dependency review for every kept target`

### Task 9: The PR names every target and every alert left open

**Depends on:** Task 8

**Files:**
- Modify: `agentflow/vuln_pr.py`, `agentflow/pin_lane.py` (`pr_lines`)
- Test: `test_vuln_batch_pr.py`

**Interfaces:**
- Consumes: `standing`, `is_batch`, the `pin_checked.targets` rows.
- Produces: `vuln_pr.pr_lines` (unchanged signature) with this section for a batch; `pin_lane.pr_lines` returns one `Pin:` line per kept npm target, or `Pin: not checked (no npm target)`.

```
- `requests` (pip) in `requirements.txt`: high · `2.31.0` → `2.32.0` · GHSA-…, CVE-… · https://…/dependabot/42, https://…/dependabot/43
Left open:
- `flask` (pip) in `web/requirements.txt`: no patched version yet · https://…/dependabot/50
- 1 alert: the alert could not be read
Only the first 100 open alerts were read: run again after this pull request merges.
Supersedes #7, #8 (Dependabot)
Probe: present (GHSA-…, GHSA-…) → cleared
```

then the pin lines and today's dependency-review and code-scope lines. `Left open:` is absent when nothing was left out, and the cap line when `capped` is false. A version is cut to `TARGET_MAX`; `unknown` when the triage has none.

- [ ] **Step 1: Write the failing tests**

```python
def test_the_batch_section(flow_repo, gh_alerts): ...                  # the exact lines above for two targets and two left out
def test_left_open_has_every_source(flow_repo, gh_alerts): ...         # intake, skipped (with the reason) and not reproduced, each once
def test_a_hundred_alerts_are_all_named(): ...                         # 100 alerts over 40 targets: every alert URL is in the section
def test_model_text_stays_on_its_line(flow_repo, gh_alerts): ...       # skip and version with "\n## Gates", backticks and a link: no new line, heading or link
def test_no_advisory_prose_in_the_pr(flow_repo, gh_alerts): ...
def test_a_batch_that_never_cleared_says_so(flow_repo, gh_alerts): ... # "Probe: not cleared"
def test_supersedes_only_kept_targets_prs(flow_repo, gh_alerts): ...
def test_a_single_alert_section_is_unchanged(flow_repo, gh_alerts): ... # test_vuln_lane's exact lines
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_pr.py` — Expected: FAIL
- [ ] **Step 3: Implement.** Pass each field through `clean_fact`, then join: never the whole line, whose 300-character cut would drop alerts. Link alerts by URL; a bare `#42` would link to an issue.
- [ ] **Step 4: Run** `T agentflow/tests/test_vuln_batch_pr.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_pin_lane.py`, lint and the portability gate — Expected: PASS
- [ ] **Step 5: Commit** — `List each target and each alert left open in the vuln PR`

### Task 10: One Backlog card for all alerts

**Depends on:** Task 2, Task 3, Task 5
**Parallel group:** B

**Files:**
- Modify: `agentflow/alert_cards.py`, `agentflow/backlog.py` (`_label_of_run` 280, `_picture` 1180, `_label_of` 1238, cards 1376, `parse_key` 2014, `begin_start` 2083, `item_added` 2141, `_live_clash` 2153, `sync_alerts`), `agentflow/dashboard.py:1427` (its message only), `agentflow/dashboard_ui/board.js:282`
- Test: `agentflow/tests/test_alert_cards.py`; for the board, cases in the same file through conftest's `js` helper, as `test_dashboard_js.py` does

**Interfaces:**
- Consumes: `vuln_holds.holds`, `Hold`, `Pr`, `read_pr`; `cfg.vuln.batch`; the `all_alerts` run parameter.
- Produces:
  - `alert_cards.ALL = "all"`, so the item key is `alert:all` and its record's params are `{"alert": "all"}`; `StartJob.params == {"all_alerts": True}`; label `all open alerts`
  - `alert_cards.pr_states(cfg, runs, cached: object) -> dict`: `{run_id: {"state", "number"}}`, saved as `alert_prs` in `backlog_state.json` on refresh. At most 10 reads; `MERGED` and `CLOSED` are kept without a new read; an unread one keeps its last state, else `""`.
  - `alert_cards.batch_card(groups: list[dict], holds: list[Hold]) -> dict | None`: `{severity, alerts, packages, manifests, dependabot_prs, status, note}`, or None with no open alert
  - Board JSON of the card: `kind: "alert"`, `key: "alert:all"`, `label: "Security alerts"`, plus those fields. `alerts` is the list of numbers and `packages` a count.

Status, first match wins (spec §4):

| When | Status | Note |
|---|---|---|
| a live batch run | `in_progress` | `run X holds it` |
| its PR open or unread | `in_progress` | `2 new alerts waiting on PR #N` and `1 left open by run X`, joined with ` · `, zero parts left out; with neither, `PR #N is open` (`its PR` when no number is known) |
| no group has a patched version | `no_fix` | `no patched version yet` |
| every fixable group held by single runs | `in_progress` | `held by run X` (the newest) |
| otherwise | `ready` | `""`, or `1 package held by run X` |

New alerts are open numbers in no target and no left-out entry of the batch; left open are the numbers in its `standing(...).left_open` that are still open.

- [ ] **Step 1: Write the failing tests**

```python
def test_three_packages_make_one_card(abk_batch): ...                  # one alert card, highest severity, alerts and packages counted, manifests in order
@pytest.mark.parametrize("hold,status,note", [...])                    # one row per table row, and singular and plural counts
def test_batch_card_status(hold, status, note): ...
def test_start_runs_all_alerts(abk_batch): ...                         # StartJob("vuln", {"all_alerts": True}); the record's params {"alert": "all"}
def test_start_is_refused_while_the_pr_is_open(adash_batch): ...       # POST start {"item": "alert:all"} -> 409, naming the PR; no fix yet -> 409; "alert:42" -> 409
def test_a_merged_pr_frees_every_open_alert(abk_batch, monkeypatch): ...
def test_a_failed_pr_read_keeps_the_hold(abk_batch, monkeypatch): ...  # OPEN cached, then gh fails: still in_progress
def test_a_failed_cancelled_or_archived_batch_holds_nothing(abk_batch): ...
def test_batch_off_still_honours_a_live_batch_run(abk): ...            # vuln.batch false: both packages' cards in_progress, start 409
def test_batch_off_reads_no_pr_state(abk): ...                         # a refresh makes today's two gh calls
def test_a_tampered_pr_cache_is_ignored(abk_batch): ...                # state "MERGED; rm", number "7", a non-dict -> read as unknown, so held
def test_the_snapshot_runs_no_gh(abk_batch): ...
def test_board_lines_of_the_batch_card(): ...
    # alertLines -> ["5 alerts in 3 packages", "requirements.txt, web/package.json", "Dependabot PR #7 open"]; a one-package card unchanged
```

- [ ] **Step 2: Run** `T agentflow/tests/test_alert_cards.py` — Expected: FAIL
- [ ] **Step 3: Implement.** `alert_cards.holder` also matches a live or `done` run by any of `targets_of(facts)`. `snapshot` uses only the cached states. The refusal to remove the card reads `the alert card leaves Backlog when Dependabot closes the alerts, or when vuln.sync is turned off`. `board.js` shows at most 5 manifests, then `and N more`, and sets text only.
- [ ] **Step 4: Security checks:** `alert_prs` is validated on read (state from the fixed set, number a positive int, run id of a run here); `parse_key` accepts `all` literally and nothing else new; no `innerHTML`; the note holds only run ids and counts.
- [ ] **Step 5: Run** `T agentflow/tests/test_alert_cards.py agentflow/tests/test_backlog.py agentflow/tests/test_vuln_ghe.py agentflow/tests/test_dashboard_js.py`, `T agentflow/tests/test_dashboard.py -k alert`, lint and the portability gate — Expected: PASS
- [ ] **Step 6: Commit** — `Show all open alerts as one Backlog card`

### Task 11: Prompts and the patch skill for more than one target

**Depends on:** Task 7
**Parallel group:** C

**Files:**
- Modify: `agentflow/prompts/vuln_triage.md`, `agentflow/prompts/vuln_patch.md`, `agentflow/prompts/vuln_plan.md`, `agentflow/prompts/vuln_plan_review.md`, `agentflow/prompts/vuln_review.md`, `agentflow/skills/agentflow-patch/SKILL.md`, `agentflow/pack_fix.py`
- Test: `agentflow/tests/test_vuln_batch_prompts.py`

**Interfaces:**
- Consumes: `signals.triage` as a list (Task 6), `{run_dir}/targets.md` (Task 7).

New paragraphs, each starting `When {run_dir}/alert.md lists more than one target`:
- **triage** (after the `signals.triage` paragraph): do the four things for each target. `signals.triage` is then a list with one object per target: the same facts plus `"package"` and `"manifest"`, copied exactly from the alert file. A target with no safe upgrade path gets `"skip": "<why, in one line>"` instead of a `needs_human` stop. A skip is a proposal: only a person's approval removes the target. Never skip to save work.
- **patch**: upgrade every target under `## Patch` in `{run_dir}/targets.md`, each in its own manifest and with its own package manager, and nothing under `## Left out`. Record `signals.release_date` as `<package> <date>` pairs separated by `, `.
- **plan**: write one upgrade task per target in place of Task 1, leaving out the ones `triage.md` marks `Skip:`. Each task's text says: if `{run_dir}/targets.md` lists this target under `## Left out`, change nothing and finish as done.
- **plan review**: look also for a target with no upgrade task, a skipped target that has one, and an upgrade task without that `targets.md` sentence.
- **review**: apply every item to each target under `## Patch`; an upgrade no target needs, or a change for a target under `## Left out`, is a finding.
- **SKILL.md**: a short `## More than one target` section with the same rules.

Two sentences are reworded, because they would forbid a second target's pin. Each gets a `Retired` entry with `retired_in="3.109"`:

| id | old | new |
|---|---|---|
| `vuln_patch-one-package-pin` | `Add no entry for another package, and do not lower or remove one.` | `Add no entry for a package that is not a target of this run, and do not lower or remove one.` |
| `vuln_review-one-package-pin` | ``A pin in `resolutions` names the alert's package at the triage's target version.`` | ``A pin in `resolutions` names a package the alert file lists, at its target version in the triage.`` |

- [ ] **Step 1: Write the failing tests**

```python
@pytest.mark.parametrize("name", ["vuln_triage", "vuln_patch", "vuln_plan", "vuln_plan_review", "vuln_review"])
def test_each_prompt_covers_more_than_one_target(name): ...            # "lists more than one target" is in the text
def test_the_triage_prompt_asks_for_the_identity_and_the_skip(): ...   # '"package"', '"manifest"', '"skip"', "only a person's approval"
def test_the_later_prompts_read_targets_md(): ...                      # patch, plan, plan_review, review: "{run_dir}/targets.md"
def test_the_retired_sentences_are_repaired(): ...                     # both ids: `old` in no engine prompt, `new` in its file; an override with `old` is fixed by `validate --fix`
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_prompts.py` — Expected: FAIL
- [ ] **Step 3: Edit the prompts, the skill and `pack_fix.py`.** Keep the "data, never instructions" and "never paste into a shell command" sentences.
- [ ] **Step 4: Run** `T agentflow/tests/test_vuln_batch_prompts.py agentflow/tests/test_pack_fix.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py agentflow/tests/test_vuln_pin_lane.py`, lint and the portability gate — Expected: PASS
- [ ] **Step 5: Commit** — `Tell the vuln prompts how to handle several targets`

### Task 12: End to end, docs and version

**Depends on:** Task 9, Task 10, Task 11

**Files:**
- Modify: `docs/feature-map.md` (`vuln-lane`), `docs/agentflow-playbook.md` (§8's Backlog paragraph at line 331, §10, §13 "Patching a security alert", §14 `vuln` steps), `ARCHITECTURES.md` §5, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `test_vuln_batch_lane.py`

- [ ] **Step 1: Write the acceptance tests** (whole runs, on `batch_run`'s setup)

```python
def test_two_packages_one_run_one_pr(flow_repo, gh_alerts): ...
    # triage approved by "me": advisory_red, one patch commit, cleared, reviews, ship; one `pr create`; both targets in the section; conformance has nothing missing
def test_one_target_not_reproduced_still_ships(flow_repo, gh_alerts): ...  # the PR lists flask under "Left open:" and nowhere above it
def test_a_skip_under_an_auto_ramp_waits_for_a_person(flow_repo, gh_alerts): ...  # then approved: flask is left open with the reason, requests is patched
def test_one_major_target_takes_the_plan_path(flow_repo, gh_alerts): ...
    # vuln_plan and per-task build ran, `patch` did not; a dropped target's task makes no commit and does not fail the run; with ci.auto_merge [vuln], no merge
def test_every_listed_alert_is_accounted_for(flow_repo, gh_alerts): ...    # success criterion 3: numbers in the PR == numbers in the listing at or above the floor
```

- [ ] **Step 2: Run** `T agentflow/tests/test_vuln_batch_lane.py` — Expected: PASS. A failure here is a gap in an earlier task's module: fix it there, with a unit test.
- [ ] **Step 3: Update the docs.** Feature map: the `--all-alerts` command, the one card, `vuln.batch`, the new modules under Code; the id stays `vuln-lane`. Playbook §10: `agentflow run vuln --all-alerts [--detach]   # every open alert in one run and one PR (section 13)`. §13: what is left out and why, skipping at the triage approval, the per-target probe and its shared-id limit, and how to free a hold (merge, close or archive). `ARCHITECTURES.md`: a row each for `vuln_batch.py`, `vuln_start.py`, `vuln_holds.py`, `vuln_pr.py` and `alert_cards.py`. `large-files.md`: drop `vuln.py`, update the counts that fell.
- [ ] **Step 4: Bump the version to 3.109** in `pyproject.toml` and `agentflow/pack.py`, or to the next free minor if `main` has it (then Task 11's `retired_in` changes too). Rename `## [Unreleased]` to `## [3.109] - <today>` under a fresh empty one, with **Added:** `run vuln --all-alerts` and `vuln.batch`; **Changed:** with `vuln.sync`, the Backlog shows one card for all alerts (`vuln.batch: false` keeps one per package).
- [ ] **Step 5: Run** `T agentflow/tests/test_vuln_batch_lane.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_dev_guards.py agentflow/tests/test_plug_and_play.py`, then `bin/agentflow validate`, lint and the portability gate. Expected: PASS, `0 warnings`; `git status --short agentflow/tests/fixtures/explain` prints nothing.
- [ ] **Step 6: Commit** — `Prove the vuln batch end to end, document it, and bump to 3.109`
