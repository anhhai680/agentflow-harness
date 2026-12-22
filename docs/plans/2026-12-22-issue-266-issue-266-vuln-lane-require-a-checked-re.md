# Vuln lane: a checked `resolutions` pin for a transitive npm patch Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** In the vuln lane, the runner itself checks that a patch bump of a transitive npm-family package is pinned at the exact target version in the root `package.json` `resolutions`, and stops a run that lost the pin at `finish` and before every push after it.

**Architecture:** A pure rule module (`transitive_pin`) decides from text whether a pin is required and whether a manifest satisfies it. `pin_lane` does the reads and the stops, and writes one `pin_checked` event bound to a tree. The patch step, `advisory_green`, the audit at `finish` and each later push call it; an engine obligation reads the event. `sync-prs`, which has no alert to check against, skips vuln runs.

**Tech Stack:** Python 3.12 stdlib (`json`, `re`, `dataclasses`, `posixpath`) + `pyyaml`; pytest with the fake agent and the fake `gh`.

**Spec:** `docs/specs/agentflow-issue-266.md` (approved; its decisions D1–D24 and contracts C1–C9 are exact). Parent: `docs/specs/agentflow-vuln-transitive-pin-proposal.md`; where the two differ, the issue-266 spec wins. Read a contract in the spec before you write its code: this plan does not repeat them.

## Global Constraints

- Engine imports stay stdlib + `yaml`. No new `# noqa`, `# type: ignore` or `# pragma: no cover`. No project strings in engine files.
- A new engine module is imported by an existing one **in the task that creates it** (`test_invariants.py` fails otherwise).
- **Size limit, tests included:** no file may cross 1,000 lines, and one already over may not grow. Net zero or smaller: `config.py`, `config_edit.py`, `feature_lane.py`, `lanes.py`, `test_vuln_lane.py`, `test_config.py`, `test_config_edit.py`, `test_conformance.py`, `test_conditions.py`. `vuln.py`, `hitl.py` and `gitops.py` are not edited. `test_pr_sync.py` (930 lines) has room for 69. Check with `wc -l` before and after.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical. `.agentflow/**`, `.claude/**` and `agentflow/tests/fixtures/invariants/**` are not touched.
- `MANIFEST_MAX = 1 << 20` bytes. An exact version is `MAJOR.MINOR.PATCH` in ASCII digits, an optional pre-release and build part, at most 64 characters. Quoted values in a reason are `repr` text cut to 64 characters; a reason is one line.
- The way out in stops and docs is written `vuln.transitive_pin: "off"`, quoted (D21).
- No prompt, skill row or doc says that npm or pnpm 11 enforces `resolutions`: there the pin is a record.
- No waiver, new stop kind or new step; `pnpm-workspace.yaml` is never read. Direct or transitive, and a workspace's owner, are never decided from the work tree.
- The proposal's and the spec's `Status:` lines are left for a person.
- **Security:** Tasks 1, 5 and 6 read untrusted repository, alert and model text and decide an audit. Build and review them with `security-and-hardening` and the `security-auditor` agent; each lists its checks.
- Each task ends with `uvx ruff@0.17.4 check .` printing `All checks passed!` and the portability gate passing. Agents never commit: the runner commits, with the message each task gives.

Test commands below are written `T <files>`, short for `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`. Write it out in full when you run it. The portability gate is `T agentflow/tests/test_portability.py agentflow/tests/test_invariants.py`.

## Review Focus

1. **`workspaces` patterns the text matcher cannot judge** (`packages/{web,api}`, `[ab]*`, a very long pattern or one with many `*`): the folder counts as included, so the run stops for a person. It never passes silently and never hangs the runner. Task 1, `test_workspace_owner_fails_closed_on_a_pattern_it_cannot_judge`.
2. **A key with a range that holds `>` or `/`** (`lodash@>=4 <5`, `lodash@npm:@evil/x`): it is still an entry for `lodash`, so a redirect under it is refused. Task 1, `test_keys_that_name_the_package`.
3. **A `package.json` saved by a Windows editor** (UTF-8 BOM, CRLF): it is read as the package managers read it, not refused as malformed. Task 1, `test_a_bom_and_crlf_are_read`.
4. **An approval of an old `sync-prs` record of a vuln run**: the refused record stays `running` until someone cancels it, and it must not stop later passes for every other PR. Task 3, `test_a_refused_vuln_record_does_not_stop_the_pass_for_others`.
5. **A manifest folder that the work tree turned into a symlink** (`web` → a folder outside the repository): refused, and the file behind it is never read. Task 5, `test_a_symlinked_folder_is_refused`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/transitive_pin.py` (new, ~320 lines) | Every rule: what decides the pin, exact versions and their order, which keys name the package, comparing head with base, who owns a workspace. Pure; never raises on its inputs. | C1 | `conformance` (Task 1), `pin_lane` (Task 5) |
| `agentflow/pin_lane.py` (new, ~260 lines) | Reads the alert, triage, commits and work tree; writes `pin_checked`; raises the stops; the PR line. | C2 | `bug_eval`, `lanes`, `feature_lane`; `conditions` and `conformance` inside the function that needs it |
| `agentflow/vuln_policy.py` (new, ~50 lines) | The `vuln:` block's constants and dataclass, moved out of `config.py` to make room there, plus how `transitive_pin` loads. | `VULN_SOURCES`, `SHELL_FAILURE_EXITS`, `DEPENDENCY_FILES`, `VulnPolicy`, `PIN_MODES = ("required", "off")`, `pin_mode(value: object) -> str` | `config` (`VulnPolicy` and `DEPENDENCY_FILES` stay importable from it), `config_validate_lanes` |
| `agentflow/tests/test_transitive_pin.py` (new) | The rules through C1 | | |
| `agentflow/tests/test_vuln_pin_lane.py` (new) | The lane, end to end with the fake agent, on npm fixtures of its own | | |

`transitive_pin` is the deep module: four functions hide all parsing and comparison, and the tests cross only that interface. `pin_lane` is its only adapter to git, files and events, so no caller handles a manifest.

Changed files are named in each task. Order: Tasks 1–4 are independent; 5 needs 1 and 2; then 6, 7, 8.

---

### Task 1: The pure pin rules and the evidence that reads them

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/transitive_pin.py`
- Modify: `agentflow/conformance.py` (`_item`, a new `_transitive_pinned` beside `_advisory_cleared`)
- Test: `agentflow/tests/test_transitive_pin.py`

**Interfaces:**
- Consumes: `vuln_bump.assess(facts) -> Assessment`, `vuln_bump.parse_version(text) -> tuple[int, ...] | None`, `guards.path_matches(path, pattern) -> bool`.
- Produces: C1 exactly (`REQUIRED`, `OPTIONAL`, `SHAPE`, `OK`, `REFUSED`, `CANNOT_RUN`, `MANIFEST_MAX`, `PinRule`, `Verdict`, `rule_for`, `check`, `workspace_owner`, `last_passed`), and `conformance._transitive_pinned(events: list[dict], final_tree: str) -> _Item`, reached from `_item` for `Evidence("expect", "transitive_pinned")`.

- [ ] **Step 1: Write the failing tests for the rule**

```python
FACTS = {"bump": "patch", "current_version": "4.17.20", "target_version": "4.17.21"}
FORK = '{"dependencies": {"parent-lib": "^1.0.0"}}'

def rule(**facts):
    return rule_for("npm", {**FACTS, **facts}, FORK, "lodash", ["4.17.21"])

@pytest.mark.parametrize("facts,mode", [
    ({}, "required"),
    ({"bump": "minor"}, "required"),                                      # the versions say patch
    ({"bump": "patch", "target_version": "4.18.0"}, "required"),          # D10
    ({"bump": "", "target_version": "4.18.0"}, "required"),
    ({"bump": "minor", "current_version": "unknown"}, "required"),
    ({"bump": "minor", "target_version": "4.18.0"}, "optional"),
    ({"bump": "major", "target_version": "5.0.0"}, "shape"),
    ({"bump": "patch", "target_version": "5.0.0"}, "shape"),
    ({"bump": "patch", "current_version": "0.0.3", "target_version": "0.0.4"}, "shape"),
    ({"bump": "", "current_version": "", "target_version": ""}, "shape"),  # assess: nothing usable is major
])
def test_the_mode(facts, mode):
    assert rule(**facts).mode == mode
```

Also, one test each:
- `test_only_npm_has_a_rule`: `rule_for("pip", ...) is None`.
- `test_a_direct_package_has_no_rule`: None for the package in each of `dependencies`, `devDependencies`, `optionalDependencies`, `peerDependencies`; a fact `relationship: direct` alone still gives a rule, and `relationship: transitive` with the package listed gives None.
- `test_an_unreadable_fork_manifest_lists_nothing`: a rule for `None`, `"["`, `'{"dependencies": ["lodash"]}'`.
- `test_the_target_is_cleaned`: ``" `v4.17.21` "`` → `"4.17.21"`; `latest`, `^4.17.21`, `4.17`, `4.17.21` with Arabic-Indic digits, and a 65-character version → `""`.
- `test_the_floor` (D14): patched `["3.10.2", "4.17.21"]` gives `3.10.2` for target `3.10.2`, `4.17.21` for `4.17.20`, `3.10.2` for `5.0.0`; `["none", ""]` gives `""`.

- [ ] **Step 2: Write the failing tests for `check`**

```python
RULE = PinRule("lodash", "4.17.21", "4.17.21", REQUIRED)

def man(**fields):
    return json.dumps({"name": "app", **fields})

@pytest.mark.parametrize("key", ["lodash", "**/lodash"])
def test_a_pin_passes(key):
    got = check(RULE, man(resolutions={key: "4.17.21"}), man())
    assert (got.status, got.reason, got.fields, got.version) == (OK, "", (f'resolutions["{key}"]',), "4.17.21")

@pytest.mark.parametrize("value", ["^4.17.21", "latest", "git+https://x/y", "file:../x", "npm:other@1.0.0",
                                   "workspace:*", "4.17.21-rc.1", "4.17.20", "4.17.22", 4, None, {}, "$lodash"])
def test_a_wrong_value_is_refused(value):
    got = check(RULE, man(resolutions={"lodash": value}), man())
    assert got.status == REFUSED and 'resolutions["lodash"]' in got.reason and "\n" not in got.reason

@pytest.mark.parametrize("fields", [
    {"resolutions": {"parent>lodash": "^4.17.21"}}, {"resolutions": {"parent/lodash": "^4.17.21"}},
    {"resolutions": {"parent@1.0.0/lodash": "^4.17.21"}}, {"resolutions": {"lodash@^4": "^4.17.21"}},
    {"resolutions": {"lodash@>=4 <5": "^4.17.21"}}, {"resolutions": {"lodash@npm:@evil/x": "^4.17.21"}},
    {"pnpm": {"overrides": {"lodash": "^4.17.21"}}}, {"overrides": {"parent": {"lodash": "^4.17.21"}}},
    {"overrides": {"lodash": {".": "^4.17.21"}}}])
def test_keys_that_name_the_package(fields):
    fields = {**fields, "resolutions": {"**/lodash": "4.17.21", **fields.get("resolutions", {})}}
    got = check(RULE, man(**fields), man())
    assert got.status == REFUSED and "not an exact version" in got.reason
```

`check(rule, head, base)`, one test per row (names in brackets where a later section cites them):

| Head / base | Expected |
|---|---|
| no entry; `overrides: {lodash: 4.17.21}` only; only `parent/lodash` or `lodash@^4` at `4.17.21` | refused, reason has `resolutions has no entry for 'lodash'` |
| `resolutions` plus `overrides` and `pnpm.overrides`, all `4.17.21` | ok; `fields[0]` is the `resolutions` entry |
| `@types/lodash` or `lodash>minimist` added at an exact version | refused as another package's entry |
| another package's entry added, changed or removed, in each of the three fields | refused, reason names the field |
| the same foreign entry in head and base, whatever its value | ok |
| entry `4.17.22` in both | ok; the same entry lowered to `4.17.21` is refused (D4) |
| entry `4.17.20` in both | refused: below the target |
| entry `4.17.20` in base, `4.17.21` in head | ok |
| the package's `overrides` entry in base, gone in head | refused: removed |
| target `3.10.2`, floor `3.10.2`; target `4.17.20`, floor `4.17.21` | ok; refused: below the patched version |
| target `4.17.21-rc.2`, floor `4.17.21-rc.1`, new entry `4.17.21-rc.2` | refused: not ordered (D13) |
| `OPTIONAL`: no entry; a URL entry; a new entry at `4.17.22` | ok with `fields == ()`; refused; refused |
| `SHAPE`: no entry; `^4.17.0`; exact `4.17.0`; another package's entry added | ok; refused; ok; ok |

Unusable text (each asserts the status and that nothing raises):
- Head `None`, `"["`, `"[]"`, a duplicate key, `resolutions`/`overrides`/`pnpm`/`pnpm.overrides` that is a list, and `'{"a":' * 100_000` → `refused` in all three modes.
- The same texts as base → `cannot_run` in all three modes, also when the head is unusable.
- `REQUIRED` with `target=""` → `cannot_run`, before the head is read. `OPTIONAL` with `target=""`: a new entry `refused`, an unchanged one `cannot_run`.
- `first_patched=""` with a new entry at the target → `cannot_run`; with no entry → `refused` (`has no entry`).
- `test_a_bom_and_crlf_are_read`: a leading `\ufeff` and `\r\n` line ends in both texts → ok.
- `test_a_reason_is_short_and_one_line`: a 10,000-character value with newlines → no newline, at most 64 characters of the value.

- [ ] **Step 3: Write the failing tests for `workspace_owner`, `last_passed` and the evidence**

```python
@pytest.mark.parametrize("folder,manifests,pnpm,owner", [
    ("", {}, [""], ""),                                                     # only folders strictly above count
    ("web", {}, ["web"], ""),
    ("apps/web", {}, [""], "pnpm-workspace.yaml"),
    ("apps/web", {"package.json": '{"workspaces": ["apps/*"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": {"packages": ["./apps/**/"]}}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": ["packages/*"]}'}, [], ""),
    ("apps/web", {"package.json": '{"workspaces": ["apps/*", "!apps/web"]}'}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": {"nohoist": []}}'}, [], ""),
    ("apps/web", {"package.json": None}, [], "package.json"),
    ("apps/web", {"package.json": '{"workspaces": 3}'}, [], "package.json"),
    ("a/b/c", {"package.json": '{"workspaces": ["a/b/c"]}', "a/package.json": '{"workspaces": ["b/*"]}'}, [], "a/package.json"),
])
def test_workspace_owner(folder, manifests, pnpm, owner):
    assert workspace_owner(folder, manifests, pnpm) == owner

@pytest.mark.parametrize("pattern", ["packages/{web,api}", "[ab]*", "+(a|b)", "x" * 257, "*a" * 40 + "b"])
def test_workspace_owner_fails_closed_on_a_pattern_it_cannot_judge(pattern):
    assert workspace_owner("packages/web", {"package.json": json.dumps({"workspaces": [pattern]})}, []) == "package.json"
```

- `test_last_passed`: events pass then refusal on tree `t` → None (D20); refusal then pass → the pass; tree `""` → None even for an event with tree `""`; events on another tree are ignored.
- `test_the_evidence_wants_a_required_pass`: `conformance._item(cfg, events, Evidence("expect", "transitive_pinned"), "t", [])` is met, with the event's seq as evidence, for a pass with `mode="required"`; not met for `optional`, for another tree, for a pass then a refusal on `t`, and with no event. `phase` is None in each. `cfg` may be `None` here: the branch does not read it.

- [ ] **Step 4: Run and see them fail**

Run: `T agentflow/tests/test_transitive_pin.py`
Expected: FAIL, `No module named 'agentflow.transitive_pin'`.

- [ ] **Step 5: Implement `agentflow/transitive_pin.py`**

Signatures from C1. What the tests do not determine:
- **Parsing.** One private reader for every text: drop one leading `\ufeff`; `json.loads` with an `object_pairs_hook` that only refuses a duplicate key; catch `ValueError` and `RecursionError`. Then check the types of `resolutions`, `overrides`, `pnpm`, `pnpm.overrides`.
- **Entries.** Flatten the three fields into `label -> (names, value)`, label like `resolutions["lodash"]` or `overrides["parent"]["lodash"]` (keys as JSON strings). `overrides` is walked with an explicit stack; `"."` is an entry for its enclosing key. The label is what head and base are compared by.
- **Which package a key names.** Cut parents at the last `>` whose previous character is not a space, `|` or `@` (else it is part of a range). In what is left, take the last `/` segment, joined with the segment before it when that starts with `@`, then cut a range at the first `@` past position 0. Read the key twice, once whole and once cut at the first `@<protocol>:`, and keep both names; the entry is the package's when either equals it. Any other entry is another package's and must equal the base's, so a key read wrongly can't hide a **changed** redirect. Write that property in the docstring.
- **Order of `check`:** base unusable; `REQUIRED` with no target; head unusable; each of the package's entries exact; `SHAPE` ends here; each entry against the base, the target and the floor; removed entries; other packages' entries; the `REQUIRED` entry itself. The first that fails is the verdict.
- **Order of versions (D13):** `parse_version` padded with zeros, then a pre-release is below none; two different pre-releases have no order and fail; build parts are ignored for order.
- **Workspace patterns.** Strip `./` and a trailing `/`, skip `!` patterns, match relative to the ancestor's folder. A pattern over 256 characters, with more than 3 runs of `*`, or with any of `{ [ (` counts as including the folder.
- `Verdict.fields` holds at most 20 labels, each cut to 256 characters.

- [ ] **Step 6: Add `_transitive_pinned` to `conformance.py`** and its branch in `_item`, from `transitive_pin.last_passed` with `mode == REQUIRED`. Its missing note: `no passing transitive_pinned check on the final tree`.

- [ ] **Step 7: Security check.** No input reaches `eval`, a path, a command or a regex as a pattern except `path_matches` under the bounds above; no function raises (the unusable-text tests); every string in a reason is bounded.

- [ ] **Step 8: Run and see them pass**

Run: `T agentflow/tests/test_transitive_pin.py agentflow/tests/test_conformance.py`, then the portability gate and ruff.
Expected: all pass.

Commit message: `Add the pure rules of the transitive pin check`

---

### Task 2: The `vuln.transitive_pin` key and the wider dependency globs

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/vuln_policy.py`
- Modify: `agentflow/config.py:519-537` (move out), `:1992-2001` (load), `agentflow/config_validate_lanes.py:16-17` (imports), `:566` (`vuln`), `agentflow/config_edit.py` (the `_PROTECTED_KEYS` line that holds `"vuln.source"`), `agentflow/defaults/config.yaml:145-154`, `docs/agentflow-playbook.md:976-982` (§14)
- Test: `agentflow/tests/test_config_validate.py`, `agentflow/tests/test_config_edit.py:1815-1826` (in place)

**Interfaces:**
- Produces: `VulnPolicy.transitive_pin: str = "required"`; `vuln_policy.PIN_MODES`, `vuln_policy.pin_mode(value: object) -> str`. Callers treat every value but `"off"` as `required`.

- [ ] **Step 1: Write the failing tests** in `test_config_validate.py`, with `tmp_cfg` and an edit that sets `data["vuln"] = {"transitive_pin": value}` on a pack with the vuln lane (`conftest.add_vuln_lane`):

```python
@pytest.mark.parametrize("value,loads,level,text", [
    ("required", "required", None, ""), ("off", "off", None, ""), (None, "required", None, ""),
    (False, "off", "warning", '"off"'), ("never", "never", "error", 'must be `required` or `"off"`'),
    (True, "True", "error", 'must be `required` or `"off"`')])
def test_transitive_pin_values(tmp_cfg, value, loads, level, text): ...
    # cfg.vuln.transitive_pin == loads; the issues at path "vuln.transitive_pin" are [] or one of `level` holding `text`
```

- `test_transitive_pin_without_the_vuln_lane_warns_only_when_set` (D22): a pack without `vuln` in `lanes` has no issue at that path; setting `required` in the pack gives one warning that names `lanes`.
- `test_dependency_files_cover_nuget_and_shrinkwrap`: the loaded default of `cfg.vuln.dependency_files` equals `vuln_policy.DEPENDENCY_FILES` and holds `**/Directory.Packages.props`, `**/Directory.Build.props`, `**/*.csproj`, `**/*.fsproj`, `**/*.vbproj`, `**/packages.lock.json`, `**/npm-shrinkwrap.json`.
- In `test_vuln_source_probe_and_forbid_are_protected`, add `vuln.transitive_pin` inline to its three tuples: the key, `(["vuln", "transitive_pin"], "off")`, and `"vuln: {transitive_pin: 'off'}\n"`. The line count stays the same.

- [ ] **Step 2: Run and see them fail**

Run: `T agentflow/tests/test_config_validate.py agentflow/tests/test_config_edit.py`
Expected: FAIL, `VulnPolicy` has no `transitive_pin`; the key is not in `PROTECTED`.

- [ ] **Step 3: Create `vuln_policy.py`** with the four names moved unchanged, the new field, `PIN_MODES` and `pin_mode` (None → `required`, `False` → `off`, a string as given, anything else `str(value)`; the pattern is `config._governor`). `config.py` imports `DEPENDENCY_FILES`, `VulnPolicy` and `pin_mode`; `config_validate_lanes.py` imports `VULN_SOURCES`, `SHELL_FAILURE_EXITS` and `PIN_MODES` from the new module.

- [ ] **Step 4: Add the checks to `_LaneChecks.vuln()`** (no new method: `test_config_validate.METHODS` lists them all). The raw value `False` warns, as `usage.governor` does; the layer comes from `layers.origin_of(self.cfg.layer_origins, "vuln.transitive_pin")`.

- [ ] **Step 5: Add the defaults and the docs.** In `defaults/config.yaml`: `transitive_pin: required   # required | "off": a patch bump of a transitive npm package must have its exact version in the root package.json resolutions`, and the seven globs. In playbook §14, a `vuln.transitive_pin` line: what it checks, C6's values, that it is Protected, npm family only, and that with npm and pnpm 11 the pin records the version and does not enforce it. Name the new globs in the `vuln.dependency_files` line.

- [ ] **Step 6: Run and see them pass**

Run: `T agentflow/tests/test_config_validate.py agentflow/tests/test_config_edit.py agentflow/tests/test_config.py agentflow/tests/test_pack.py`, the portability gate, ruff, and `bin/agentflow validate`.
Expected: all pass; `0 warnings`; `config.py` is shorter and `config_edit.py` no longer than before.

Commit message: `Add the vuln.transitive_pin key and the NuGet dependency globs`

---

### Task 3: `sync-prs` leaves vuln runs alone

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/pr_sync.py:22`, `agentflow/pr_sync_run.py:1-17` (docstring), `:142` (`_pass`), `:405` (`resume_record`), `agentflow/config_validate_hosts.py:236`
- Test: `agentflow/tests/test_pr_sync.py` (at most 69 more lines)

**Interfaces:**
- Produces: `"vuln"` in `pr_sync.SKIP_REASONS`; `resume_record` raises `hitl.NotWaiting` for a record of a vuln run. `pr_sync.candidates` is unchanged.

- [ ] **Step 1: Write the failing tests.** One helper, `vuln_source(flow_repo)`: `flow_repo.configure(patch={"ci": {"keep_mergeable": ["vuln", "bug"]}}, edit=add_vuln_lane)`, then `Run.create(flow_repo.cfg, flow_repo.root, "vuln", {"module": "crm"})` with `pr_opened` (a `https://github.com/…/pull/7` url), `pr_marked_ready` and `run_finished` emitted.

```python
@pytest.mark.parametrize("dry_run", [True, False])
def test_a_vuln_runs_pr_is_skipped_before_github_is_read(flow_repo, gh, monkeypatch, dry_run):
    run = vuln_source(flow_repo)
    monkeypatch.setattr(forge_github, "pr_merge_state", lambda *_: pytest.fail("GitHub was read"))
    pushes = spy_pushes(monkeypatch)
    code, out = sync_prs(flow_repo, dry_run=dry_run, as_json=True)
    [row] = json.loads(out)["prs"]
    assert (code, row["run"], row["verdict"], row["reason"], row["record"]) == (0, run.id, "skip", "vuln", None)
    assert records(flow_repo) == [] and pushes == [] and "vuln" in pr_sync.SKIP_REASONS
```

- `test_a_record_of_a_vuln_run_is_never_continued`, parametrized on `approve` and `retry`: create the record with `Run.create(cfg, root, "pr_sync", {"source_run": run.id, "url": …}, engine_pipeline=True)`, raise a `blocked` stop on `ship/ci`, run `main([verb, record.id, "ship/ci", "--config", …])`. The exit code is 1, the output holds `resolve the conflict by hand` and `agentflow cancel <record id>`, `slots.acquire` (monkeypatched to fail the test) is not called, and nothing is pushed.
- `test_a_refused_vuln_record_does_not_stop_the_pass_for_others`: after that refusal the record is `running`; a `sync_prs(dry_run=True)` still prints a row for a second candidate, and no `is still running` line.
- `test_validate_warns_when_keep_mergeable_lists_vuln` (`tmp_cfg`): one warning at `ci.keep_mergeable` that says `sync-prs` skips its PRs; none when the pack lacks the lane beyond the existing "not a lane" one.

- [ ] **Step 2: Run and see them fail**

Run: `T agentflow/tests/test_pr_sync.py`
Expected: the new tests FAIL (GitHub was read; the record is continued).

- [ ] **Step 3: Implement.** In `_pass`, the skip is the first thing in the loop: `Verdict("skip", "vuln", "sync-prs cannot check a vuln run's fix: resolve its conflict by hand")`. The `live` record it looks for leaves out records whose `source_run` is a run of the `vuln` pipeline. In `resume_record`, load `source` and refuse right after `_refuse_unsettled(run)`, before `slots.acquire`; the lock is released by the existing `except`. In `keep_mergeable()`, add the warning for a listed `vuln` the pack has. Correct the docstring that says the vuln probe runs on these pushes.

- [ ] **Step 4: Run and see them pass**

Run: `T agentflow/tests/test_pr_sync.py agentflow/tests/test_azure_pr_sync_run.py`, the portability gate and ruff.
Expected: all pass; `test_pr_sync.py` stays under 1,000 lines.

Commit message: `Make sync-prs skip the pull requests of vuln runs`

---

### Task 4: Triage facts, prompts and the patch skill

**Depends on:** none
**Parallel group:** A

**Files:**
- Modify: `agentflow/flow_control.py:87`, `agentflow/prompts/vuln_triage.md`, `agentflow/prompts/vuln_patch.md`, `agentflow/prompts/vuln_review.md`, `agentflow/skills/agentflow-patch/SKILL.md`, `agentflow/pack_fix.py` (`RETIRED`)
- Test: `agentflow/tests/test_pack_fix.py`, `agentflow/tests/test_vuln_lane.py` (in place, net zero)

**Interfaces:**
- Produces: `facts["parent"]` and `facts["locked_versions"]` on `triage_rendered`, `""` when absent (C7).

- [ ] **Step 1: Write the failing tests**
- In `test_vuln_lane.py`, `test_a_triage_result_cannot_forge_the_approval_page` counts the rows: `1 + 1 + 8` becomes `1 + 1 + 10`, and its comment says so. Add `"parent": "none"` to `TRIAGE_RESULT`'s facts on an existing line, and `"Parent: none", "Locked versions: (not given)"` to the tuple in `test_a_triage_result_reaches_the_run_dir_and_the_approval_page`.
- In `test_pack_fix.py`, `test_the_vuln_triage_entries_are_retired`: both entries below are for `vuln_triage.md` and `3.98`; an override holding the engine's text with `new` replaced by `old` is one fixable issue, and the fix gives the engine's text.
- In `test_pack_fix.py`, `test_the_vuln_prompts_ask_for_the_pin`: `vuln_triage.md` holds `"parent":`, `"locked_versions":` and `more than one major`; `vuln_patch.md` and `SKILL.md` hold `resolutions` and `exact target version`; `vuln_review.md` holds `.npmrc`, `.yarnrc.yml` and `resolutions`; none of the four holds `no parent upgrade can reach`.

- [ ] **Step 2: Run and see them fail**

Run: `T agentflow/tests/test_pack_fix.py agentflow/tests/test_vuln_lane.py`
Expected: the new assertions FAIL.

- [ ] **Step 3: Add the two `TRIAGE_FIELDS`** after `method`, as in C7.

- [ ] **Step 4: Edit `vuln_triage.md`**
- Item 1 gains: `Name the parent, and list every version of the package the lockfile holds.`
- Item 4: `(an override or resolution, only for a transitive dependency no parent upgrade can reach)` becomes `(an override or resolution that forces the version, for a transitive dependency whose parents' ranges do not allow the target)`. After the item: `A transitive package of the npm family (npm, pnpm, Yarn) also gets its exact target version in the root package.json's resolutions, whatever the method, unless the bump is clearly minor or major. The runner checks it.`
- In the facts, after `"method"`: `"parent": "<the package that pulls it in, or none>", "locked_versions": "<every version of the package in the lockfile, separated by ', '>",`
- The stop list gains: `- the package needs that pin and the lockfile holds versions of it in more than one major line: one resolutions entry forces every copy to one version (kind boundary).`

- [ ] **Step 5: Add the two `Retired` entries** (`retired_in="3.98"`): `vuln_triage-override-reach` (the parenthesis above, old and new) and `vuln_triage-parent-facts` (old `"method": "bump|override|replace", "release_date"`; new, the same with the two facts between). `test_register_matches_the_engine_prompts` checks them.

- [ ] **Step 6: Edit `vuln_patch.md`, `SKILL.md` and `vuln_review.md`**
- `vuln_patch.md`, a paragraph under method step 1 (the numbers stay): a transitive npm-family package whose bump is not clearly minor or major needs its exact target version from `triage.md` in `resolutions` of the `package.json` in the alert's folder, under the bare name or `**/<name>`, with no range, tag, URL or alias; write it there, then let the package manager rewrite the lockfile. Add no entry for another package and do not lower or remove one. Yarn and pnpm 9–10 apply it. npm and pnpm 11 only record it, so there the parent upgrade, the lockfile refresh or the manager's own override at the same version clears the audit.
- `SKILL.md` step 3: replace the "Use an override or resolution only for…" sentence with the same rule in two sentences. In the table, the Node rows become pnpm 9–10 and Yarn (`resolutions`, then install), pnpm 11 (`resolutions` as a record, plus the parent upgrade or `overrides` in `pnpm-workspace.yaml`) and npm (`resolutions` as a record, plus the parent upgrade or `overrides` at the same version). Add NuGet (`dotnet add package <pkg> --version <version>`; transitive: a `PackageVersion` in `Directory.Packages.props` with transitive pinning on, then `dotnet restore`), Maven (the `<version>`; transitive: `<dependencyManagement>`) and Gradle (the version; transitive: a `constraints` entry, then the lockfile update).
- `vuln_review.md`, item 7: the pin names the alert's package at the triage's target version and is the only manifest change besides a parent upgrade the triage named; an override added in `pnpm-workspace.yaml` is at the same version, since the runner does not read that file; `.npmrc`, `.yarnrc.yml` and any release-age setting are untouched. Anything else is a finding.

- [ ] **Step 7: Run and see them pass**

Run: `T agentflow/tests/test_pack_fix.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py`, the portability gate, ruff and `bin/agentflow validate`.
Expected: all pass; `0 warnings`; `test_vuln_lane.py` has the line count it had.

Commit message: `Ask the vuln sessions for the pin, the parent and the locked versions`

---

### Task 5: The runner's check at `patch` and `advisory_green`

**Depends on:** Task 1, Task 2

**Files:**
- Create: `agentflow/pin_lane.py`
- Modify: `agentflow/bug_eval.py:260` (`_check_cleared`), `:292` (`_run_cleared_step`), `agentflow/lanes.py:36` and `:592` (add `pin_lane` to the import and `pin_lane.PinLane` to `Executor`'s bases, on existing lines), `agentflow/activity.py:37` (`"pin_checked"` in `gates`)
- Test: `agentflow/tests/test_vuln_pin_lane.py`

**Interfaces:**
- Consumes: C1; `cfg.vuln.transitive_pin`; `vuln.read_alert(run.dir)`, `vuln.ECOSYSTEMS`; `gitops.read_blob(repo, sha, path, limit)`, `gitops.verified_tree_paths(repo, sha)`; `safeio.read_bytes(path, limit)`; `guards.snapshot(worktree)`; `hitl.raise_hitl(..., human_only=True)`.
- Produces: `current_rule`, `run_check`, `recheck`, `PinLane._check_pinned` (C2) and the `pin_checked` event (C3). `pr_lines` comes in Task 7.

- [ ] **Step 1: Write the npm fixtures** in the test file. They reuse `test_vuln_lane` as `vl`.
- `MANIFEST` (a dict): `name`, eight `scripts` lines (so a merge that edits the top and one that edits the end do not conflict), `dependencies: {"parent-lib": "^1.0.0"}`. `lock(version)` is a `package-lock.json` text with `node_modules/lodash` at that version. `pinned(value="4.17.21", **fields)` is the manifest with `resolutions` last.
- `NPM_AUDIT`: the script for `audit.py`; it reads `package-lock.json` under the folder and prints `vl.GHSA` and exits 1 while lodash is below 4.17.21.
- `npm_alert(folder="", patched="4.17.21")`: a deep copy of `conftest.VULN_ALERT` with ecosystem `npm`, package `lodash`, `manifest_path` `<folder>/package-lock.json`, range `< 4.17.21`.
- `npm_run(flow_repo, gh_alerts, *, folder="", files=None, facts=FACTS, patch=None, autopilot=False, alert=None)`: commit the manifest, lockfile, `audit.py` and `files`; `gh_alerts.write([alert])`; configure as `vl._vuln_run` does; start; then emit `triage_rendered` with `facts` (none when `facts` is None).
- `green(flow_repo, run, files)`: as `test_vuln_major._green`, writing `files`.

- [ ] **Step 2: Write the failing tests for the patch step**

```python
def test_a_patch_without_the_pin_goes_to_the_fix_loop_and_then_passes(flow_repo, gh_alerts):
    run = npm_run(flow_repo, gh_alerts)
    flow_repo.script({vl.PATCH: [{"write": {"package-lock.json": lock("4.17.21")}, **vl._done("refreshed")},
                                 {"write": {"package.json": pinned()}, **vl._done("pinned")}]})
    assert vl._build(flow_repo, run) == "done"
    first, second = flow_repo.events(run, "pin_checked")
    assert (first["key"], first["ok"], first["status"], first["mode"]) == (vl.PATCH, False, "refused", "required")
    assert (second["ok"], second["fields"], second["version"], second["package"]) == (
        True, ['resolutions["lodash"]'], "4.17.21", "lodash")
    [fix] = flow_repo.events(run, "fix_attempt")
    assert fix["gates"] == ["transitive_pinned"]
    assert "resolutions has no entry for 'lodash'" in vl._patch_calls(flow_repo)[1]["argv"][-1]
    assert second["tree"] == flow_repo.events(run, "expectation_checked")[-1]["tree"]
```

- `test_the_loop_runs_out`: no session pins → a `fix_attempts_exhausted` stop on `build/patch`.
- `test_nothing_is_checked`: for a pip alert, `vuln.transitive_pin: "off"`, and a lodash listed in `devDependencies` at the fork commit, the patch passes and there is no `pin_checked` event. A direct package in a workspace member is also not checked.
- `test_a_dependency_the_session_adds_does_not_make_it_direct`: the patch adds lodash to `dependencies` and no pin → refused.
- `test_a_minor_bump_needs_no_pin`: passes with mode `optional`; with `resolutions: {"lodash": "https://x/y.tgz"}` it is refused.
- `test_an_unusable_work_tree_manifest_is_refused`: malformed, over 1 MiB, deleted, a symlink → status `refused`, no crash, the fix loop runs.
- `test_a_symlinked_folder_is_refused`: alert in `web/`; the work tree's `web` is a symlink to a folder outside with a valid pinned manifest → `refused`, and `safeio.read_bytes` was not called on it.

- [ ] **Step 3: Write the failing tests for a check that cannot run**

`test_a_check_that_cannot_run_stops_for_a_person`, parametrized. Each asserts: a stop of kind `blocked` on `build/patch` with `human_only` true, no `resolve_started` and no `fix_attempt` event, a `pin_checked` event with status `cannot_run`, and a summary that holds the named file, `vuln.transitive_pin: "off"` and `start a new run`.

| Case | Named in the summary |
|---|---|
| no `package.json` in the alert's folder at the fork commit | `package.json` |
| alert in `apps/web`, root `package.json` with `workspaces: ["apps/*"]` | `package.json` |
| the same with an unparseable root `package.json` | `package.json` |
| alert in `apps/web`, a `pnpm-workspace.yaml` at the root | `pnpm-workspace.yaml` |
| the fork commit's `package.json` is not JSON | `package.json` |
| no `triage_rendered` event (`mode` is `""`) | `triage` |
| target `latest`, bump `patch` | `target` |
| patched version `none` in `alert.json`, a pin added | `patched` |
| `gitops.verified_tree_paths` returns None | `package.json` |
| `guards.snapshot` raises `GitError` (`tree` is `""`) | `git` |

- `test_a_pnpm_workspace_beside_the_root_manifest_passes`.
- `test_the_major_path_checks_only_the_shape`: facts with target `5.0.0`; `green` with no entry → `done`, an event with mode `shape`; with `^4.17.0` or a URL → `stopped`, `blocked`, `human_only`, no `step_finished` for the step.
- `test_approving_only_checks_again`: a cannot-run stop at `advisory_green`, `hitl.approve`, `green` again → stopped again with two `pin_checked` events.
- `test_the_base_moves_with_a_sync` (D5): `run_check` in a run whose last `base_synced` event has `target` X compares with X's manifest: a foreign pin present in X and in the work tree passes, and is refused without the event.

- [ ] **Step 4: Run and see them fail**

Run: `T agentflow/tests/test_vuln_pin_lane.py`
Expected: FAIL, no `pin_checked` event.

- [ ] **Step 5: Implement `pin_lane.py`** (`current_rule`, `run_check`, `recheck`, `PinLane`). `run_check` goes in this order, and the first that applies decides:
1. lane is not `vuln`, or the key is `off` → None.
2. The alert: unreadable, or an ecosystem not in `vuln.ECOSYSTEMS`, a package or a manifest path that is not a clean relative path → cannot run. Ecosystem not `npm` → None.
3. The last `triage_rendered` facts are not a mapping, or there are none → cannot run.
4. `rule_for` on the manifest at `state.base_sha` → None for a direct package.
5. The listing at `state.base_sha`: unreadable, no manifest in the alert's folder, or a `workspace_owner` → cannot run.
6. `guards.snapshot`, then the head text (first refuse a folder of the path that is a symlink, then `safeio.read_bytes`), then the base text at the comparison commit (the spec's "Where it runs"), then `check`.

`GitError`, `subprocess.CalledProcessError` and `OSError` from git are cannot run; `ValueError`, `SymlinkRefused` and `OSError` from the work tree's file are an unusable head. Exactly one event is written for a verdict. `current_rule` shares steps 1–4 and gives None where they cannot decide.

The ways out, one constant used by each cannot-run stop: `Approving this only runs the check again. Fix it by hand in the work tree and approve, or set vuln.transitive_pin: "off" in the pack and start a new run.`

- [ ] **Step 6: Call it.** `_check_cleared` returns `self._check_pinned(sr)` where the probe's verdict is `absent`. `_run_cleared_step` calls `pin_lane.run_check` after the same verdict and before `step_finished`, and raises C2's stop for `refused` and `cannot_run`.

- [ ] **Step 7: Security check.** No work-tree file is opened through a symlink; no path comes from the alert without the relative-path check; the model's triage can add the requirement but not remove it (`rule_for` tests); no summary holds text that is not a bounded reason; the check writes to no file of the repository.

- [ ] **Step 8: Run and see them pass**

Run: `T agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py agentflow/tests/test_bug_eval_security.py agentflow/tests/test_activity.py`, the portability gate and ruff.
Expected: all pass; `lanes.py` has the line count it had.

Commit message: `Check the transitive pin after the vuln probe`

---

### Task 6: The obligation, the audit and every later push

**Depends on:** Task 5

**Files:**
- Modify: `agentflow/conditions.py:410-452`, `agentflow/config.py:33` (`BUILTIN_CHECKS`), `:543` (`EXPECT_EVIDENCE`), `agentflow/conformance.py:578` (`audit`), `:656` (`probe_before_push`), `agentflow/defaults/config.yaml:183-194`, `agentflow/config_validate_lanes.py` (the evidence message in `policy()`), `docs/agentflow-playbook.md:985-995` (§14: the obligation and its evidence row)
- Test: `agentflow/tests/test_vuln_pin_lane.py`, `agentflow/tests/test_config.py:2126` (in place)

**Interfaces:**
- Consumes: `pin_lane.current_rule`, `pin_lane.recheck`, `transitive_pin.last_passed`, `conformance._transitive_pinned`.
- Produces: check `vuln_transitive_pin`, built-in condition `transitive_pin`, obligation `transitive_pinned` (C4, C5).

- [ ] **Step 1: Write the failing tests.** Helper `npm_at_ship(flow_repo, gh_alerts, patch=None, autopilot=False)`: `npm_run`, then as `vl._at_ship`, with a patch that writes the pinned manifest and the new lockfile.

```python
def test_a_pin_lost_in_a_review_fix_is_never_pushed(flow_repo, gh_alerts):
    run = npm_at_ship(flow_repo, gh_alerts, patch={"policy": {"enforce": "report"}})
    vl._review_fix(run, {"package.json": json.dumps(MANIFEST, indent=2) + "\n"})
    assert pipeline.advance(run, flow_repo.cfg, pipeline.RunOptions()) == "waiting_human"
    stop = vl._stop(flow_repo, run)
    assert (stop["kind"], stop["key"]) == ("gate_failed", vl.FINISH) and "resolutions" in stop["summary"]
    assert not vl._pushed(flow_repo, run) and vl._created(gh_alerts) == []
```

- `test_finish_checks_a_changed_tree_again`: `enforce: block`, `_review_fix` with `notes.md` → `done`; the `pin_checked` keys are `[build/patch, ship/finish]`, the last on the pushed tree, and `_audit(...)["transitive_pinned"] == "satisfied"`.
- `test_a_fresh_check_is_not_run_again`: no review fix → one event.
- `test_a_pin_lost_in_a_ci_fix_is_never_pushed`: as `vl.test_a_ci_fix_that_pins_the_package_back_is_never_pushed`, with `enforce: report` and a fix that drops `resolutions` only: `gate_failed` on `ship/ci`, origin's head unchanged, no `pr_marked_ready`.
- `test_a_pin_lost_in_a_merge_of_the_base_is_never_pushed`: as `vl.test_a_re_sync_that_takes_the_vulnerable_lockfile_is_never_pushed`, with a sync session that resolves `package.json` without the pin.
- `test_another_packages_pin_from_the_base_passes`: the target gains `pnpm.overrides.minimist` at the top of the manifest; `finish` merges it and the run is `done`.
- `test_a_range_added_after_finish_stops_a_major_run` (D18): shape mode, a CI fix that adds `lodash: ^5.0.0` → `gate_failed`.
- `test_a_recheck_that_cannot_run_is_a_persons`: `verified_tree_paths` returns None at `finish` → `blocked`, `human_only`.
- `test_the_obligation_applies_only_to_a_required_pin`: `not_applicable` for pip, a direct package, `"off"`, a minor and a major bump.
- `test_a_looser_pass_does_not_cover_a_required_pin` (D20): on the tree to push, a last pass with mode `optional` while the rule says `required` → `missing`, and `enforce: block` stops with `conformance_failed`.
- `test_the_condition_without_conditions_in_the_pack` (D19): a pack with its own `phases:` whose `conditions` lack `transitive_pin`, on a pip alert → `not_applicable`. `conditions.explain` with no run shows no error.
- `test_a_run_of_an_older_engine_is_checked_once_at_finish`: a run whose events hold no `pin_checked` (built with the key `"off"`, then reconfigured to `required`) → one check, on `ship/finish`.
- `test_config.py:2126`: `"transitive_pinned"` ends the `disabled` tuple, on the existing last line.

- [ ] **Step 2: Run and see them fail**

Run: `T agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_config.py`
Expected: the new tests FAIL; the lost pin is pushed.

- [ ] **Step 3: Add the condition and the evidence.** `_vuln_transitive_pin(spec: dict, ctx: Ctx) -> tuple[bool | None, str]` follows `_vuln_major_bump`: `None` with no run or no triage, else `current_rule(ctx.cfg, ctx.run)` has mode `required`; it imports `pin_lane` inside. Add C4's names and C5's obligation, the last of the defaults' `obligations`. The evidence message in `policy()` gains `expect:transitive_pinned`.

- [ ] **Step 4: Add the re-check.** In `audit`, after the `_needs_probe` block: in the `vuln` lane, when `transitive_pin.last_passed(run.events.read(), tree)` is None, call `pin_lane.recheck(cfg, run, worktree, key)`; return False when it stops, else read `findings = check()` again. In `probe_before_push`: `clean_tree(...) and _reprobe(...) and pin_lane.recheck(...)`. `conformance` has a different `recheck` of its own, so keep the module name on the call.

- [ ] **Step 5: Security check.** Both `enforce` modes stop on a lost pin; `grep -nw push agentflow/ci_lane.py agentflow/sync_lane.py agentflow/feature_lane.py` and account for each push of a vuln run: `finish` pushes only what `audit` passed, `ci_lane` and `sync_lane` go through `probe_before_push`, and the early draft (`open_early_pr`) is by design unaudited, as it is for the probe, so it stays as it is; a mark-done does not waive the item.

- [ ] **Step 6: Run and see them pass**

Run: `T agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_config.py agentflow/tests/test_conformance.py agentflow/tests/test_conditions.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_vuln_major.py agentflow/tests/test_auto_merge.py agentflow/tests/test_ci.py`, the portability gate, ruff and `bin/agentflow validate`.
Expected: all pass; `0 warnings`; `config.py` still shorter than before Task 2; the golden `explain` files unchanged in `git status`.

Commit message: `Hold a vuln run to its transitive pin on every pushed tree`

---

### Task 7: The `Pin:` line of the pull request

**Depends on:** Task 4, Task 6

**Files:**
- Modify: `agentflow/pin_lane.py` (`pr_lines`), `agentflow/feature_lane.py:1861-1875` (`_security_advisory` and its one caller in `render_pr_body`, the import line)
- Test: `agentflow/tests/test_vuln_pin_lane.py`, `agentflow/tests/test_vuln_lane.py:667` (in place, net zero)

**Interfaces:**
- Consumes: `current_rule`, `last_passed`, the `parent` fact, `vuln._code`, `vuln.TARGET_MAX`, `hitl.clean_fact`.
- Produces: `pin_lane.pr_lines(cfg: Config | None, run: Run, pushed_tree: str) -> list[str]` (C8).

- [ ] **Step 1: Write the failing tests**

`test_the_pin_line`, parametrized over C8's rows, on a run with hand-emitted `triage_rendered` and `pin_checked` events and tree `"t1"`; the exact lines:

```python
"Pin: not checked (pip)"
"Pin: not checked (switched off)"
"Pin: not required (direct dependency)"
"Pin: not re-checked on the pushed head"     # no event on t1; a pass then a refusal on t1; a pass whose mode is not the rule's; tree ""
"Pin: not required (minor bump)"
"Pin: not required (major bump)"
'Pin: `resolutions["lodash"] = 4.17.21` (not listed in the root package.json; via `parent-lib`, from the triage)'
'Pin: `resolutions["lodash"] = 4.17.21` (not listed in the root package.json)'   # parent "" and "none"
```

- `test_the_pin_line_shows_names_only_as_code` (D23): package `@babel/core`, parent `` `@evil` [x](http://y) `` plus 200 characters → one line, no `@` outside a code span, the parent cut to `vuln.TARGET_MAX`.
- `test_no_alert_has_no_pin_line`: `[]`. With `cfg=None` and a pip alert, the pip line.
- `test_the_pull_request_ends_its_advisory_section_with_the_pin`: `npm_at_ship`, advance to `done`; the last line of `vl._section(pr.md)` is the full line.
- In `test_pr_body_security_section`, add `"Pin: not checked (pip)"` as the last expected line, and join two of the list's lines so the file does not grow.

- [ ] **Step 2: Run and see them fail**

Run: `T agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln_lane.py`
Expected: FAIL, no `Pin:` line.

- [ ] **Step 3: Implement `pr_lines`**, then in `feature_lane.py` pass `cfg` to `_security_advisory(run, cfg)` and append `pin_lane.pr_lines(cfg, run, tree)` to its lines. The dispatch follows C8's order; the field and version come from the event, never from the triage.

- [ ] **Step 4: Run and see them pass**

Run: `T agentflow/tests/test_vuln_pin_lane.py agentflow/tests/test_vuln_lane.py agentflow/tests/test_feature_lane.py`, the portability gate and ruff.
Expected: all pass; `feature_lane.py` and `test_vuln_lane.py` have the line counts they had.

Commit message: `Show the transitive pin in the vuln pull request`

---

### Task 8: Docs, changelog and version

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7

**Files:**
- Modify: `docs/feature-map.md` (`pr-sync`, `vuln-lane`), `ARCHITECTURES.md` (§5 table, near `vuln_bump.py`, and line 297), `docs/agentflow-playbook.md` (§8, §10, §13, §14), `docs/specs/agentflow-vuln-transitive-pin-proposal.md`, `docs/large-files.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`
- Test: `agentflow/tests/test_feature_map.py`, `agentflow/tests/test_packaging.py` (run, not changed)

**Interfaces:** none.

- [ ] **Step 1: Feature map and architecture.** `vuln-lane`: the runner checks the pin of a transitive npm patch, the PR's `Pin:` line shows it, and Code links `transitive_pin.py` and `pin_lane.py`. `pr-sync`: it skips the PRs of vuln runs. The ids stay. `ARCHITECTURES.md` §5: rows for `transitive_pin.py`, `pin_lane.py` and `vuln_policy.py`, `pin_lane` in the mixin list at line 174, and the `vuln` skip reason at lines 297 and 603.

- [ ] **Step 2: Playbook.**
- §13 "Patching a security alert", a bullet **The pin**: when it is required, the exact entry, that Yarn and pnpm 9–10 apply it while npm and pnpm 11 only record it, that it is checked again at `finish` and before each later push in both `policy.enforce` modes, the reasons a check cannot run with the two ways out (D9), and that a pin can linger after a later parent upgrade, so remove it by hand then.
- §10, the `run vuln --alert` comment: name the pin.
- §8 "Keeping ready PRs mergeable" and §14 `ci.keep_mergeable`: `sync-prs` skips vuln runs, a person resolves their conflicts, and `validate` warns.

- [ ] **Step 3: The proposal.** Add a section `## Changes made by issue 266` that points to `docs/specs/agentflow-issue-266.md` for D2–D24. Split the wrong Testing row: `bump: patch` with versions that say minor → pin required (D10); `bump: minor` and versions agree → not required. Leave the `Status:` line.

- [ ] **Step 4: Counts.** In `docs/large-files.md`, recount with `wc -l` the listed files this change edited (`config.py`, `config_edit.py`, `feature_lane.py`, `lanes.py`) and add one sentence on the move to `vuln_policy.py`.

- [ ] **Step 5: Version and changelog.** Set `3.98` in `pyproject.toml` and `ENGINE_VERSION` (if `main` already has it, the next free minor, and the same number in Task 4's `retired_in` and its test). Rename `## [Unreleased]` to `## [3.98] - <today>` under a fresh empty one, with: Added, the pin check, `vuln.transitive_pin`, the obligation and the PR line; Changed, `sync-prs` skips vuln runs, two triage facts, the wider `vuln.dependency_files` default.

- [ ] **Step 6: Run the checks**

Run: `T agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py agentflow/tests/test_pack_fix.py agentflow/tests/test_ghe_docs.py`, the portability gate, ruff, `bin/agentflow validate`, `git status --short agentflow/tests/fixtures/explain`.
Expected: all pass; `All checks passed!`; `0 warnings`; the last command prints nothing.

Commit message: `Document the transitive pin check and bump to 3.98`

---

## Spec coverage

| Spec | Task |
|---|---|
| What decides the pin; C1; D3's rule side, D4, D10, D12–D16, D20 | 1 |
| C6, D21, D22 | 2 |
| C9, D24 | 3 |
| C7, D3, prompts and skill | 4 |
| When the check cannot run; C2, C3; D2, D5, D7–D9, D17 | 5 |
| C4, C5; D6, D11, D18, D19 | 6 |
| C8, D23 | 7 |
| Docs list; success criteria on docs | 8 (key lines in 2 and 6) |

Two corrections to the spec's text, neither a change of behaviour: its Commands name `test_pr_sync_run.py`, which does not exist (those tests live in `test_pr_sync.py`), and `vuln_policy.py` is the "make room" move its Size limit section asks the plan to make.
