# Safe parsing in one module, and no network in tests: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `agentflow/untrusted.py` becomes the only parser of YAML and dates in the engine, and a test that reaches for a real host fails and names it.

**Architecture:** `untrusted.py` is a leaf module (stdlib and `yaml`) that takes over the parser and the expansion limits of `layers.py`. Every caller passes its present byte limit and keeps its own answer to a bad value. A scan in `test_invariants.py` refuses any other way in. Separately, an audit hook that `conftest.py` installs refuses and records every non-local connection.

**Tech Stack:** Python 3.12 stdlib, PyYAML 6, pytest.

**Spec:** `docs/specs/agentflow-issue-312.md`. Read "Contracts" (C1 to C3) before Tasks 1 to 4, Design §2 before Task 5, and §3 and §4 before Task 6.

## Global Constraints

- Every file that loads today still loads. No config key is added. No limit is loosened or removed.
- Engine dependencies stay stdlib and `pyyaml>=6`. `untrusted.py` imports no other engine module. No module that `graph_worker.py` reaches may import it.
- Each caller passes the byte limit it has today, and each limit turned off has a test.
- Line limits (`wc -l`): `config_edit.py` ≤ 1540, `dashboard.py` ≤ 1886, `hitl.py` ≤ 1363, `retro.py` ≤ 1423, `detect.py` ≤ 1000, `test_invariants.py` ≤ 1000. `config.py` isn't edited.
- Never change `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`, and add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Ask first (stop with `needs_human`): a limit that refuses a file that loads today, a third exception to the rule, or letting a test reach a host. Never skip or delete a test because the block caught it.
- Never edit the version or `CHANGELOG.md`.
- In an agentflow run, the runner commits each task: leave the changes in the work tree. The message on each task's last line is for an interactive session.
- After a task's last edit, run its test command again, then `uvx ruff@0.17.4 check .` (expected: `All checks passed!`).
- Tests that check cost count work or read a result. They read no clock.
- `layers.py` and `detect.py` are on the pack's security paths. Tasks 1 to 4 are reviewed with `security-and-hardening` and the `security-auditor` agent.

## Review Focus

- A form save that pushes a pack just under 128 KiB over the limit: an `EditError` in the page, and the file is untouched (Task 2).
- A `backlog.yml` saved by a Windows editor (BOM and CRLF): loads as today (Task 2).
- A `!reference` tag allowed for `.gitlab-ci.yml`: still an unknown tag in the next call and in a pack (Task 1).
- A `.gitlab-ci.yml` that hides a merge-key chain inside a `!reference` tag: still refused, because the merge limit counts the tag's content (Task 1).
- A test module that reaches a host when it is imported, before any test runs: refused, and the first test to finish reports it (Task 6).

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/untrusted.py` (new) | Parse YAML and dates from outside the engine, with limits and two documented exceptions | the spec's "Contracts this module provides", exactly | `layers`, `config_edit`, `hitl`, `backlog_file`, `detect`, `ci_tools`, `detect_gitlab`, `workspace_pins`, `claims`, `claims_boards`, `lessons`, `retro`, `doctor_gitlab`, `events`, `gitlab_issues`, `views_cli`, `dashboard` |
| `agentflow/layers.py` | Config layers. Keeps its public names, bound to `untrusted`'s objects | unchanged | unchanged |
| `agentflow/tests/parse_scan.py` (new) | The rule's code. Reads no file | `parse_hits(trees) -> list[str]` | `test_invariants.py` |
| `agentflow/tests/network_block.py` (new) | The audit hook and its record of attempts | `Blocked`, `install()`, `take_attempts()` | `conftest.py`, `test_network_block.py` |
| `agentflow/tests/test_untrusted.py` (new) | The module's contract, "still loads" and each date caller | | |
| `agentflow/tests/test_network_block.py` (new) | The block, through child pytest runs | | |

Tasks 1 to 4 all add to `test_untrusted.py`, so none of them share a parallel group.

---

### Task 1: `untrusted.py`, behind `layers.py` and `detect_gitlab.py`

**Depends on:** none

**Files:**
- Create: `agentflow/untrusted.py`, `agentflow/tests/test_untrusted.py`
- Modify: `agentflow/layers.py` (lines 141-274: the limits, `_measure` to `parse_config`, and `_read`), `agentflow/detect_gitlab.py:32-61`, `agentflow/graph_index_version.py` (`HASHED`), `agentflow/tests/test_layers_bombs.py:16-24`
- Test: also `agentflow/tests/test_layers.py`

**Interfaces:**
- Consumes: nothing.
- Produces: `Refused`, `Unreadable`, `parse_yaml`, `compose_yaml`, `yaml_events`, `iso_date`, `iso_datetime`, `expanded_size`, `expansion_problem`, `MAX_DEPTH`, `MAX_EXPANDED_NODES`, `MAX_TIME_CHARS`, with the spec's signatures. In `layers.py`, `ConfigRefused = untrusted.Refused`, and the other moved public names are the same objects.

`detect_gitlab.py` is in this task because it uses `layers._merged_entries`, which moves.

**Failure modes, each with a test below:** malformed text, oversized text, expansion bombs, self-references, deep nesting, out-of-range dates, and an error swallowed or given the wrong type.

- [x] **Step 1: Write the failing tests in `test_untrusted.py`**

Import `merge_chain` and `nested_alias_bomb` from `test_layers`, as `test_layers_bombs.py` does.

```python
BAD_VALUES = [("a: 2001-99-99", ValueError), ("a: !!int zz", ValueError), ("a: !!bool x", KeyError),
              ("a: !!timestamp foo", AttributeError), ("a: !!int ''", IndexError)]
BIG_ESCAPE = 'a: "\\UFFFFFFFF"'          # OverflowError on Python 3.12, ValueError on later ones: accept both
DEEP = "[" * 5000
READERS = {"parse": lambda t, n=10_000: untrusted.parse_yaml(t, n),
           "compose": lambda t, n=10_000: untrusted.compose_yaml(t, n),
           "events": lambda t, n=10_000: list(untrusted.yaml_events(t, n))}
```

| Test | Asserts |
|---|---|
| `test_a_bad_value_is_unreadable` (`BAD_VALUES`) | `parse_yaml` raises `Unreadable`; `type(e.__cause__)` is the listed type; `str(e) == str(e.__cause__)` |
| `test_a_huge_escape_is_unreadable` (each reader) | `Unreadable`, with a cause that is an `OverflowError` or a `ValueError` |
| `test_malformed_text_is_a_yaml_error` | `yaml.YAMLError` and not `Refused`. Every reader: `"a: \x00"`, `"a: \ud800"`, `"a: [b"`. `parse` and `compose`: `"a: *x"`, `"a: 1\n---\nb: 2"`. `parse` only: `"a: !nope x"` |
| `test_events_cover_every_document` | `yaml_events("a: 1\n---\nb: 2", 100)` holds two `DocumentStartEvent`s |
| `test_deep_text_is_refused` | `DEEP` through `parse` and `compose`: `Refused` with the text `is nested too deeply to read`. Through `events`: `Refused` or `yaml.YAMLError`, nothing else |
| `test_an_empty_text_is_none` | `""` and `"# only\n"` give `None` from `parse_yaml` and `compose_yaml` |
| `test_the_byte_limit_is_exact` (each reader) | `"k: éé"` (7 bytes) passes at 7. At 6 it is `Refused("is larger than 6 bytes")` |
| `test_a_lone_surrogate_counts_three_bytes` | `"\ud800"` at 2 is `Refused`; at 3 it is a `yaml.YAMLError` and not `Refused` |
| `test_the_refusals_word_for_word` | `merge_chain(16_000)`, `"a: &a {<<: *a, k: x}"`, `"a: &a [*a]"`, `"a: " + "[" * 64 + "x" + "]" * 64` and `nested_alias_bomb(6)` give, in that order, the five expansion texts of C2, compared with `==` |
| `test_64_levels_load` | `"a: " + "[" * 63 + "x" + "]" * 63` loads (the mapping is the 64th level) |
| `test_the_order_of_the_checks` | A broken text over the limit gives the byte text. `merge_chain(16_000) + "z: 2001-99-99\n"` gives the merge text. `"a: &a [*a]\nz: 2001-99-99"` is `Unreadable` |
| `test_each_limit_turns_off_alone` | With `merge_limit=False`, `merge_chain(16_000)` equals `yaml.safe_load` of it, and `nested_alias_bomb(6)` is still refused. With `value_limits=False`, the reverse |
| `test_a_merge_bomb_is_refused_before_it_is_built` | Patch `yaml.SafeLoader.construct_document` to raise `AssertionError`; `merge_chain(16_000)` is still `Refused` |
| `test_events_check_nothing_until_asked` | `yaml_events("xx", 1)` raises nothing; `next()` of it raises `Refused` |
| `test_a_callers_error_passes_through_the_events` | A `KeyError("mine")` raised in the caller's own loop arrives as that object |
| `test_an_error_not_about_the_text_passes` | Patch `yaml.SafeLoader.get_single_node` to raise `MemoryError`; `parse_yaml` raises `MemoryError` |
| `test_a_tag_holds_for_one_call` | With `tags={"!reference": Mark}`, `"a: !reference [x, y]"` gives a `Mark`. The next call without `tags` is a `yaml.YAMLError`, and `"!reference" not in yaml.SafeLoader.yaml_constructors` |
| `test_the_merge_limit_counts_inside_a_tag` | `merge_chain(16_000)` indented under `a: !reference` is `Refused` with the merge text, although `tags` allows the tag |
| `test_a_date_that_is_no_date` | `iso_date` for month 13, `2026-02-30` and `0000-01-01`, and `iso_datetime` for `T25:00` and `+24:00`, raise `ValueError` with `fromisoformat`'s own text |
| `test_the_date_length_is_exact` | `"2026-12-11T14:20:00." + "0" * 43 + "Z"` (64 characters) is read. With one more `0` the text is `a date is at most 64 characters`. `iso_date("2026-12-11", 10)` is read, and with a limit of 9 it is refused |
| `test_a_date_must_be_text` (`None`, `3`, `date(2026, 1, 1)`, `b"2026-01-01"`) | `ValueError("a date must be text")` from both functions |
| `test_a_naive_time_stays_naive` | `iso_datetime("2026-01-01T00:00").tzinfo is None` |
| `test_layers_shares_the_names` | `layers.ConfigRefused is untrusted.Refused`, and identity for the other four moved names |
| `test_parse_config_has_the_byte_limit` | `"#" * (layers.MAX_CONFIG_BYTES + 1)` is `ConfigRefused` |
| `test_a_bad_value_in_a_config_names_the_file` (`BAD_VALUES`, `BIG_ESCAPE`, `DEEP`) | `config.load_config(path)` raises `ConfigError` and `layers.load_user_settings(path)` raises `LayerError`, each with `str(path)` in its text |
| `test_gitlab_ci_keeps_its_limits` | `detect_gitlab.job_gates(src, notes, gates)`, with a stub `src` whose `read` returns the text. `nested_alias_bomb(6)` and 70 nested lists beside a good job still give that job's gate; `merge_chain(16_000)` and each of `BAD_VALUES` give the one existing "can't be read" note; a job with an ordinary anchor, `<<` and `!reference` reads as today |

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py --import-mode=prepend -q`
Expected: FAIL, `cannot import name 'untrusted'`.

- [x] **Step 3: Write `agentflow/untrusted.py`**

Move `_measure`, `expanded_size`, `expansion_problem`, `_MERGE_TAG`, `_merged_entries` and the two limits from `layers.py`. Only the exception's name changes. The choices that the tests don't fix:

- One private context manager maps the exceptions for all three YAML functions. It must also cover the loader's construction, because PyYAML's reader checks characters there. Order matters, because `Refused` is a `ValueError`: let `Refused` and `yaml.YAMLError` pass, then turn `RecursionError` into `Refused`, then turn `ValueError`, `LookupError`, `TypeError`, `AttributeError` and `OverflowError` into `Unreadable(str(exc)) from exc`.
- Count bytes with `text.encode("utf-8", "surrogatepass")`.
- Always parse with `yaml.SafeLoader` itself. Put `tags` on the loader instance (`loader.yaml_constructors = {**loader.yaml_constructors, ...}`), so nothing is registered on a class. Dispose of the loader in a `finally`.
- The docstring says what each exception means and that only `Refused` is safe to show.

- [x] **Step 4: Move `layers.py` and `detect_gitlab.py` onto it**

- `layers.py`: bind the public names to `untrusted`'s objects, make `parse_config(text)` return `untrusted.parse_yaml(text, MAX_CONFIG_BYTES)`, and drop the `except RecursionError` of `_read`.
- `detect_gitlab.py`: delete `_Loader`. `job_gates` calls `untrusted.parse_yaml(text, detect.MAX_BYTES, value_limits=False, tags={"!reference": _Reference})` and catches `(untrusted.Refused, yaml.YAMLError)` for the same note. Correct the module's docstring.
- `test_layers_bombs.py`: patch `untrusted._measure`.
- `graph_index_version.py`: add `"untrusted.py"` at the end of `HASHED`.

- [x] **Step 5: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_layers.py agentflow/tests/test_layers_bombs.py agentflow/tests/test_detect_gitlab.py agentflow/tests/test_graph_index_version.py agentflow/tests/test_pack.py --import-mode=prepend -q`
Expected: PASS.

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: PASS (the engine and the parser worker still reach only what they may).

- [x] **Step 6: Finish.** Message: `Add untrusted.py as the one YAML and date parser`

### Task 2: The engine's own files: Settings, the digest and the backlog

**Depends on:** Task 1
**Parallel group:** A

**Files:**
- Modify: `agentflow/config_edit.py` (`_layers` 381, `form_fields` 516, `_apply_changes` 841, `_set_deep` 899, `_edit` 984, `_comments` 1082, `_parse_user` 1175, `_prune_empty` 1259, `_propose_user` 1341), `agentflow/hitl.py:27,514`, `agentflow/backlog_file.py:161-171,265-269`
- Test: `agentflow/tests/test_untrusted.py`, `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_config_edit_user.py`, `agentflow/tests/test_backlog_file.py`

**Interfaces:**
- Consumes: `untrusted.parse_yaml(text, max_bytes, *, merge_limit, value_limits)`, `untrusted.compose_yaml(text, max_bytes)`, `untrusted.Refused`.
- Produces: nothing new for other tasks. Inside `config_edit.py`:
  `_limited(text: str, read: Callable[[str, int], Any] = untrusted.parse_yaml, what: str = "the file with this change", fix: str = "make a smaller change") -> Any`. It returns `read(text, MAX_TEXT)` and turns a `Refused` into `EditError(f"{what} {refused}; {fix}")`. A `yaml.YAMLError` passes.

**Failure modes, each with a test below:** a bad value in the page's text, a limit passed part-way through an edit, a refused backlog reported as broken YAML, and a limit added by accident where there is none today.

- [x] **Step 1: Write the failing tests**

`test_config_edit.py`:

- `test_a_bad_value_in_the_yaml_tab_is_an_error_of_the_file`, over the texts `a: 2001-99-99`, `a: !!bool x`, `a: !!timestamp foo`, `a: !!int ''` and `a: "\UFFFFFFFF"`: `propose(path, sha, text=...)` returns one error issue whose message starts with `not valid YAML: `. With that text on disk, `form_fields(path)["load_error"]` is a non-empty string.
- `test_a_form_change_that_passes_the_byte_limit_is_an_edit_error`: pad a pack with a comment to exactly `MAX_TEXT` bytes, then change an existing one-digit `defaults.fix_attempts` to `10`. `propose(..., changes=...)` raises `EditError` with `is larger than 131072 bytes; make a smaller change`, and the file's bytes are unchanged.
- `test_comments_of_a_refused_text_are_empty`: `_comments("[" * 5000) == {}`, and the same for a text over `MAX_TEXT`.

`test_config_edit_user.py`:

- `test_a_bad_value_in_the_user_file_is_shown_not_raised`: with `a: !!bool x` on disk, `user_form_fields(path)` has `editable` False and an `error` that names the file.
- With `"[" * 5000` on disk, `error` ends with `is nested too deeply to read; fix it by hand`, as today.

`test_backlog_file.py`:

- `test_a_backlog_over_the_limit_says_so`: `parse("#" * (FILE_MAX + 1))` gives one problem at `FILE` with exactly `is larger than 1000000 bytes`. `"[" * 5000` gives exactly `is nested too deeply to read`.
- `test_a_bad_value_is_a_problem_not_a_crash`: `a: !!bool x`, `a: !!timestamp foo` and `a: !!int ''` each give one problem that starts with `is not valid YAML: `.
- `test_a_windows_backlog_loads`: a valid file with a BOM and CRLF line ends gives the same items as without them. A text of exactly `FILE_MAX` bytes after the BOM is read.

`test_untrusted.py`, "still loads" **(q1)**, over `EXTRA = [merge_chain(16_000), nested_alias_bomb(6), "deep: " + "[" * 70 + "]" * 70 + "\n"]`:

- `test_the_backlog_has_no_expansion_limit`: `version: 1` and one item, followed by the extra text, gives that item and no problem.
- `test_the_digest_has_no_expansion_limit`: `hitl._uses_default_state(repo)` is True for a `.agentflow/config.yaml` that holds the extra text and no `paths`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_config_edit.py agentflow/tests/test_config_edit_user.py agentflow/tests/test_backlog_file.py --import-mode=prepend -q`
Expected: FAIL in the new tests for bad values, byte limits and refusal texts. The "still loads" tests pass already: they guard Step 3.

- [x] **Step 3: Move the callers**

- `config_edit.py`: the three `yaml.safe_load(text)` become `_limited(text)`, and `_edit` uses `_limited(text, untrusted.compose_yaml)`. `_layers` uses `_limited(text, what=path.name, fix="fix it in git")` and `_parse_user` uses `_limited(text, what=str(path), fix="fix it by hand")`, so today's messages stay. `_comments` calls `compose_yaml` itself and returns `{}` for `(untrusted.Refused, yaml.YAMLError)`. `_check` and `_written_changes` keep `layers.parse_config`.
- Line budget for `config_edit.py`: `_limited` costs about 8 lines and the import 1. `_layers` gives back 3 and `_parse_user` 4. The size check in `_propose_user` gives back 2, because `_apply_changes` has by then read the finished text through `_limited`.
- `hitl.py`: `untrusted.parse_yaml(data.decode("utf-8"), layers.MAX_CONFIG_BYTES, merge_limit=False, value_limits=False)`. Remove `import yaml`, which nothing else there uses.
- `backlog_file.py`: both calls pass `FILE_MAX, merge_limit=False, value_limits=False`, on the text without its BOM. `parse_indexed` reports `str(refused)` for a `Refused` and keeps `is not valid YAML: ...` for a `yaml.YAMLError`. `_reads_back` is False for either.

- [x] **Step 4: Run the tests**

Run: the command of Step 2. Expected: PASS.
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit_boards.py agentflow/tests/test_config_edit_codex.py agentflow/tests/test_hitl.py agentflow/tests/test_graph_index_version.py --import-mode=prepend -q`
Expected: PASS.
Run: `wc -l agentflow/config_edit.py agentflow/hitl.py`
Expected: at most 1540 and 1363.

- [x] **Step 5: Finish.** Message: `Read the settings, digest and backlog files through untrusted.py`

### Task 3: The files of a repository: CI workflows, pipelines and pnpm

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/detect.py:5,28,561-566,705-709`, `agentflow/ci_tools.py:15-17,107-112`, `agentflow/workspace_pins.py:13,38-56`
- Test: `agentflow/tests/test_untrusted.py`, `agentflow/tests/test_workspace_pins.py`

**Interfaces:**
- Consumes: `untrusted.parse_yaml`, `untrusted.yaml_events(text, max_bytes)`, `untrusted.Refused`.
- Produces: `detect._load(text: str) -> Any`, private to `detect.py`. `detect.UNPARSABLE` stays, for the JSON and TOML readers and `doctor_ci.py`.

**Failure modes, each with a test below:** a hostile CI file, a file that stops loading, and a refusal that quotes the file.

- [x] **Step 1: Write the tests**

`test_untrusted.py`. Call `detect._workflow_gates` and `detect._pipeline_gates` directly with `(name, text, notes, detect._Gates(set()))`, so no git repository is needed:

- `test_ci_files_have_no_expansion_limit`, over `EXTRA` from Task 2 (define it here if Task 2 hasn't): a workflow with one `pytest` step, and an Azure pipeline with one `script: pytest`, each followed by the extra text, give the same gates and notes as without it. `ci_tools.stated({".github/workflows/ci.yml": ...}, {}.get)` still finds the `setup-node` version.
- `test_a_hostile_ci_file_is_one_note`, over the bad values of Task 1, `"[" * 5000` and a text over `detect.MAX_BYTES`: one note that starts with `<name>: skipped, `, and no gate. For the deep text the note is `<name>: skipped, it is nested too deeply to read`. For `a: 2001-99-99` it is still `<name>: skipped, not valid YAML (...)`. `ci_tools.stated` gives `[]` for each.

`test_workspace_pins.py`:

- `test_a_huge_escape_is_not_valid_yaml`: `b'a: "\\UFFFFFFFF"'` gives `WorkspaceFileError("is not valid YAML")`, and the error's text doesn't hold the file's text.
- Assert that the file's present cases for aliases, anchors, tags, merge keys, two documents, and 1 MiB plus one byte are still there. Add any that is missing.

- [x] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_workspace_pins.py --import-mode=prepend -q`
Expected: FAIL for the deep and the oversized CI file. The others guard Step 3.

- [x] **Step 3: Move the callers**

- `detect.py`: `_load(text)` returns `untrusted.parse_yaml(text, MAX_BYTES, merge_limit=False, value_limits=False)`. It raises `_Skip(f"it {refused}")` for a `Refused`, and `_Skip` with today's `not valid YAML (<first line, or unreadable>)` for a `yaml.YAMLError`. Both readers call it inside the `try` that already turns a `_Skip` into the note. That replaces their own `except UNPARSABLE` blocks and nets about 2 lines. Correct line 5 of the docstring.
- `ci_tools.py`: the same call with `detect.MAX_BYTES`; `(untrusted.Refused, yaml.YAMLError)` gives `[]`. `UNPARSABLE` stays for its JSON and TOML.
- `workspace_pins.py`: `_walk(untrusted.yaml_events(text, MAX_BYTES))` inside the `try`, because nothing is checked before the first event. `Refused` becomes `WorkspaceFileError(str(refused)) from None`, and `yaml.YAMLError` stays `is not valid YAML`. `UnicodeDecodeError` is caught first, because it is a `ValueError` too. Its own rules don't change.

- [x] **Step 4: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_workspace_pins.py agentflow/tests/test_vuln_workspace_pins.py agentflow/tests/test_detect.py agentflow/tests/test_detect_gitlab.py agentflow/tests/test_ci_tools.py --import-mode=prepend -q`
Expected: PASS.
Run: `wc -l agentflow/detect.py`
Expected: at most 1000.

- [x] **Step 5: Finish.** Message: `Read CI and pnpm files through untrusted.py`

### Task 4: Dates

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/claims.py:213-223`, `agentflow/claims_boards.py:107-116`, `agentflow/lessons.py:178-183`, `agentflow/retro.py:890-893`, `agentflow/doctor_gitlab.py:59-66`, `agentflow/events.py:44-52`, `agentflow/gitlab_issues.py:149-157`, `agentflow/views_cli.py:248-303`, `agentflow/dashboard.py:1306-1333`
- Test: `agentflow/tests/test_untrusted.py`, `agentflow/tests/test_retro.py`

**Interfaces:**
- Consumes: `untrusted.iso_date(text, max_chars=64) -> date`, `untrusted.iso_datetime(text, max_chars=64) -> datetime`. Both raise only `ValueError`.
- Produces: nothing new. Every function keeps its name and its answer to a bad value.

**Failure modes, each with a test below:** an over-long, malformed or out-of-range date from a claim, a host's reply, an event, a query string or the command line.

- [x] **Step 1: Write the failing tests in `test_untrusted.py`**

```python
T64 = "2026-12-11T14:20:00." + "0" * 43 + "Z"   # 64 characters, a valid time
T65 = "2026-12-11T14:20:00." + "0" * 44 + "Z"   # 65 characters: `fromisoformat` alone reads it
```

| Test | Asserts |
|---|---|
| `test_event_and_deps_times_have_the_limit` | `events.parse_iso` and `gitlab_issues._read_at(value, now)` read `T64` and give `None` for `T65`, `""`, `None`, `3` and `"2026-13-01T00:00:00Z"`. `parse_iso` still reads a naive time as UTC |
| `test_a_claim_time_keeps_its_rules` | `claims._when` reads a valid 40-character time and gives `None` for 41 characters, a naive time, `"2026-12-11\n14:20:00Z"`, a non-ASCII digit and `""` |
| `test_a_boards_time_is_cut_as_today` | `claims_boards._utc(T64) == "2026-12-11 14:20 UTC"` (its `Z` becomes `+00:00`, 69 characters). `UNKNOWN` for `T65`, `"Z" * 64` and `"0001-01-01T00:00:00+05:00"` |
| `test_a_day_is_ten_characters` | `doctor_gitlab._expiry` reads `"2026-12-11"` and gives `None` for `"2026-12-11" + " " * 55` and `"2026-02-30"`. `lessons.parse` reports `is not a date (YYYY-MM-DD)` for a `review_by` of 65 characters and for `2026-02-30` |
| `test_a_long_date_in_a_query_is_a_400` | `dashboard._Handler._metrics` and `._scorecard`, called with a stub `self` that records `_error`: `from` or `to` of `T65` gives `(400, "bad date range: a date is at most 64 characters")`, and `2026-13-01` a 400 that starts with `bad date range: ` |
| `test_a_long_date_on_the_command_line_is_an_error` | `views_cli.cmd_metrics` and `cmd_scorecard`, with `_find_repo` and `_load_cfg` patched, return 1 and print `error: a date is at most 64 characters` |

In `test_retro.py`, beside `test_apply_expires_and_renews_only_existing_pack_lessons`: a renewal whose `review_by` has 65 characters, and one of `2026-02-30`, are dropped with `review_by is not a date (YYYY-MM-DD)`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_retro.py --import-mode=prepend -q`
Expected: FAIL for `T65` in `events`, `gitlab_issues`, `dashboard` and `views_cli`. The others guard Step 3.

- [x] **Step 3: Move the callers**

Replace each `fromisoformat` call, with these limits: `claims.py` `_TIME_MAX` (its printable and ASCII checks and its zone rule stay); `claims_boards.py` 69, after its cut at 64, still catching `OverflowError` for the conversion; `lessons.py`, `retro.py` and `doctor_gitlab.py` 10, after their own patterns; the other four the default. Remove imports that become unused. In `dashboard.py`, put `untrusted` on the line of `worktree_cleanup_run` in the import list; in `retro.py`, on an existing import line.

- [x] **Step 4: Run the tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_untrusted.py agentflow/tests/test_retro.py agentflow/tests/test_events.py agentflow/tests/test_claims.py agentflow/tests/test_claims_boards.py agentflow/tests/test_lessons.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_gitlab_issues.py agentflow/tests/test_metrics.py agentflow/tests/test_scorecard.py agentflow/tests/test_graph_index_version.py --import-mode=prepend -q`
Expected: PASS.
Run: `wc -l agentflow/dashboard.py agentflow/retro.py`
Expected: at most 1886 and 1423.

- [x] **Step 5: Finish.** Message: `Read dates through untrusted.py with a length limit`

### Task 5: The rule, and the documents for parsing

**Depends on:** Task 2, Task 3, Task 4

**Files:**
- Create: `agentflow/tests/parse_scan.py`, `changelog.d/issue-312.md`
- Modify: `agentflow/tests/test_invariants.py` (after line 656), `ARCHITECTURES.md` (§5.1 module table, §14 "Portability"), `CLAUDE.md` (seam rules), `.github/workflows/ci.yml` (the `windows` job's list)

**Interfaces:**
- Consumes: the fixture `engine_trees` of `test_invariants.py`, which maps `"lanes.py"` to its parsed tree.
- Produces: `parse_hits(trees: Mapping[str, ast.AST]) -> list[str]`. Each line reads `agentflow/<file>:<line>: <what>: use untrusted.<function>`.

**Failure modes, each with a test below:** a way in that the scan misses, recorded as a pass, and an exception that covers more than its one call.

- [x] **Step 1: Write the failing tests in `test_invariants.py`**

Parse small sources with `ast.parse`, and keep the file at 1,000 lines or fewer.

- `test_yaml_and_dates_are_parsed_only_in_untrusted(engine_trees)`: `"lanes.py"` and `"untrusted.py"` are in the trees, and `parse_hits` gives nothing.
- `test_the_parse_rule_fires_on(src)` gives at least one hit that starts with `agentflow/x.py:` for each of:

```python
"import yaml\nyaml.safe_load(t)",
"import yaml as y\ny.load(t)",
"import yaml\nyaml.compose(t)",
"import yaml\nyaml.parse(t)",
"import yaml\nyaml.scan(t)",
"import yaml\nclass L(yaml.SafeLoader): pass",
"import yaml\ngetattr(yaml, name)",
"import yaml\nload = yaml",
"import yaml\nyaml.constructor.ConstructorError",
"from yaml import safe_load",
"from yaml import *",
"from yaml.constructor import SafeConstructor",
"import yaml.reader",
"def f():\n    import yaml\n    yaml.safe_load(t)",
"import importlib\nimportlib.import_module('yaml')",
"from agentflow import layers\nlayers.yaml.safe_load(t)",
"from datetime import date\ndate.fromisoformat(t)",
"import datetime as d\nd.datetime.fromisoformat(t)",
"from datetime import date\nf = date.fromisoformat",
"untrusted.parse_yaml(t, 9, merge_limit=False)",
"untrusted.parse_yaml(t, 9, value_limits=off)",
"untrusted.parse_yaml(t, 9, **options)",
"from agentflow.untrusted import parse_yaml as p\np(t, 9, **options)",
"functools.partial(untrusted.parse_yaml, merge_limit=False)",
```

- `test_the_parse_rule_names_the_replacement`: the hits for `safe_load`, `compose`, `parse` and `fromisoformat` name `untrusted.parse_yaml`, `untrusted.compose_yaml`, `untrusted.yaml_events`, and `untrusted.iso_date or untrusted.iso_datetime`.
- `test_the_parse_rule_allows(src)` gives no hit for `yaml.YAMLError`, `yaml.dump`, `yaml.safe_dump`, `class D(yaml.SafeDumper)`, `yaml.MappingNode`, `yaml.AliasEvent`, `from yaml.nodes import MappingNode, Node`, `untrusted.parse_yaml(t, 9)`, `untrusted.parse_yaml(t, 9, merge_limit=True)` and `json.loads(t)`.
- `test_the_parse_rule_exceptions_are_one_call_each`: one `yaml.safe_load(t)` passes as `config.py` and as `user_seed.py`. Two in either file give a hit, and one `yaml.load(t)` in `config.py` gives a hit.
- `test_the_parse_rule_limits_off_by_file`: both limits off pass in `hitl.py`, `backlog_file.py`, `detect.py` and `ci_tools.py`. `detect_gitlab.py` passes with `value_limits=False` and fails with `merge_limit=False`.
- `test_the_parse_rule_skips_only_untrusted`: the same `yaml.safe_load` source passes as `untrusted.py` and fails as `layers.py`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_invariants.py --import-mode=prepend -q`
Expected: FAIL, `No module named 'parse_scan'`.

- [x] **Step 3: Write `parse_scan.py`**

Follow `host_seam_scan.py`: pure functions over trees, with the allowed names and the per-file exceptions as constants at the top.

- Only names without a `/` are scanned, and `untrusted.py` is skipped.
- Collect the aliases of `yaml` over the whole tree, function bodies included. A `Name` that is such an alias and isn't the base of an `Attribute` is a hit.
- An attribute called `yaml` on anything is a hit, which covers `layers.yaml`.
- Check the keywords `merge_limit` and `value_limits` on every call, whatever it calls. That covers `partial` and wrappers. Check `**` only on a call to `parse_yaml` or an alias of it.

- [x] **Step 4: Run the tests**

Run: the command of Step 2, with `agentflow/tests/test_portability.py` added. Expected: PASS. A hit in the engine means that Task 1 to 4 missed a caller: fix the caller, never the rule.
Run: `wc -l agentflow/tests/test_invariants.py`
Expected: at most 1000.

- [x] **Step 5: Write the documents and the Windows list**

- `ARCHITECTURES.md` §5.1: a row for `untrusted.py`: parses YAML and dates from outside the engine, with a byte or character limit and limits on expansion; `Refused` is safe to show, a `yaml.YAMLError` may quote the file. §14 "Portability": add YAML and dates parsed outside `untrusted.py` to what `test_invariants.py` scans for, and `parse_scan.py` to the rule files.
- `CLAUDE.md`, a bullet in the seam rules: "YAML and dates from outside the engine are parsed only through `untrusted.py` (`parse_yaml`, `compose_yaml`, `yaml_events`, `iso_date`, `iso_datetime`), each caller with its own byte limit. The two exceptions and the files that turn a limit off are in `agentflow/tests/parse_scan.py`." Leave the list of security paths alone: see "For a person, after the merge".
- `changelog.d/issue-312.md`:

```markdown
### Changed
- A date longer than 64 characters is refused, in `agentflow metrics` and `scorecard` and in the dashboard's date
  range.

### Fixed
- A config file with a value YAML can't build, such as `a: 2001-99-99`, now gives an error that names the file
  instead of a traceback, on the command line and in the Settings page.
```

- `.github/workflows/ci.yml`, `windows` job: add `agentflow/tests/test_untrusted.py` and each new `test_invariants.py` test as `agentflow/tests/test_invariants.py::<name>`.

- [x] **Step 6: Check the whole change so far**

Run each; expected: PASS or exit 0.
- `python3 .github/scripts/policy_checks.py --base origin/main --worktree`
- `python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog`
- `bin/agentflow validate` (it must print `0 warnings`)
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_changelog_files.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`

- [x] **Step 7: Finish.** Message: `Refuse YAML and date parsing outside untrusted.py`

### Task 6: No network in tests

**Depends on:** none
**Parallel group:** A

**Files:**
- Create: `agentflow/tests/network_block.py`, `agentflow/tests/test_network_block.py`
- Modify: `agentflow/tests/conftest.py` (after line 45, and one hook), `agentflow/tests/test_switches.py:308-333`, `ARCHITECTURES.md` (§14), `CLAUDE.md` ("Tests"), `.github/workflows/ci.yml` (the `windows` job's list)

**Interfaces:**
- Consumes: `FakeAdo`, `scripted_ado(fake)` and `seam(fake, monkeypatch)`, already in `test_switches.py`. `FakeAdo.requests` is a list of dicts with `method` and `path`.
- Produces: `class Blocked(OSError)`, `install() -> None`, `take_attempts() -> list[str]`.

**Failure modes, each with a test below:** an attempt that the engine swallows, recorded as a pass; an attempt outside any test; a local address refused by mistake.

- [x] **Step 1: Write the failing tests in `test_network_block.py`**

A helper writes a small test file to `tmp_path` and runs it with the real `conftest.py` as a plugin (checked on 2026-12-29: this loads its hooks and fixtures):

```python
[sys.executable, "-m", "pytest", "-p", "conftest", "-p", "no:cacheprovider", "--rootdir", str(tmp_path), "-q", "-rE", str(file)]
# cwd=tmp_path, timeout=120, env={**os.environ, "PYTHONPATH": <agentflow/tests>}
```

Put many small tests in each child file, so that few child runs are needed. Use only `host.invalid` and `192.0.2.1`.

- `test_a_swallowed_attempt_still_fails_its_test`: in the child, each call is wrapped in `contextlib.suppress(OSError)`. The calls are `socket.socket().connect(("192.0.2.1", 80))`, `connect_ex` of the same, `create_connection(("host.invalid", 443), 1)`, `getaddrinfo("host.invalid", 443)`, `gethostbyname("host.invalid")`, `gethostbyaddr("192.0.2.1")`, an IPv6 `connect(("2001:db8::1", 80))`, a UDP `sendto(b"x", ("192.0.2.1", 9))`, and `sendmsg` to the same address where the platform has it. The child exits 1, every test has an `ERROR` line at teardown, and the output names each host.
- `test_an_unhandled_attempt_names_the_host`: without `suppress`, the error is `Blocked`, an `OSError`, and names the host.
- `test_local_addresses_pass`: in the child, TCP and UDP to a listener on `127.0.0.1`, a connection to `localhost`, lookups of `""`, `None`, `LOCALHOST` and `::1`, a UDP `connect` to `127.0.0.2` (it sends nothing), and a Unix socket (skipped on Windows; bind it in a short folder from `tempfile.mkdtemp`, because macOS limits the path's length). The child exits 0.
- `test_an_attempt_at_import_is_reported_by_the_first_test`: the child file calls `getaddrinfo("host.invalid", 1)` under `suppress` at module level and holds two empty tests. Exactly the first one errors.
- `test_a_failed_attempt_does_not_fail_the_next_test`: one test reaches out and the next doesn't. One error, on the first.
- `test_take_attempts_forgets`, in this process: after `install()` is called again, one lookup of `host.invalid` raises `Blocked`; `take_attempts() == ["host.invalid"]`, then `[]`.
- `test_git_refuses_https_and_ssh`: `git ls-remote https://host.invalid/x.git` and `ssh://host.invalid/x.git`, with `LC_ALL=C`, exit non-zero, and stderr holds `not allowed`.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_network_block.py --import-mode=prepend -q`
Expected: FAIL, `No module named 'network_block'`.

- [x] **Step 3: Write `network_block.py`**

- The hook returns at once for any event that isn't in a frozen set, because it sees every audit event of the process: `socket.connect`, `socket.sendto`, `socket.sendmsg`, `socket.getaddrinfo`, `socket.gethostbyname`, `socket.gethostbyaddr`.
- For the first three, a socket whose family isn't `AF_INET` or `AF_INET6` is local, and so is a `sendmsg` with no address, because its `connect` was already checked.
- A host may be `None`, text or bytes. Local means what the spec lists: `127.0.0.0/8` and `::1` through `ipaddress`, `localhost` in any case, and an empty host.
- Record the host in a `collections.deque` before raising. `take_attempts` empties it with `popleft`, so a thread can add to it at the same time.
- The docstring states what isn't covered, from the spec's §3.

- [x] **Step 4: Turn it on in `conftest.py`**

Right after the isolation block, before any fixture: `network_block.install()` and `os.environ["GIT_ALLOW_PROTOCOL"] = "file:http"`.

Report through a hook, not a fixture, so that it runs after every fixture of the test is torn down: `@pytest.hookimpl(wrapper=True) def pytest_runtest_teardown(item)`. It yields, and then, also when the teardown itself failed, calls `take_attempts()`. When there are any, it calls `pytest.fail` with `pytrace=False` and a text that names each host and says to use a local stand-in.

- [x] **Step 5: Give `test_both_on_boards_tracker` the fake server**

Run its body inside `with FakeAdo() as azure:`, after `scripted_ado(azure)` and `seam(azure, monkeypatch)`, as `test_switches.py:262` does. Keep every present assertion. Add that at least one of `azure.requests` has `/_apis/wit/` in its `path`, and that every request has `auth`. Correct the comment that says no server answers.

- [x] **Step 6: Run the tests, and look for other tests the block catches**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_network_block.py agentflow/tests/test_switches.py --import-mode=prepend -q`
Expected: PASS.

Then run these three groups at the same time, as separate calls. They are the files most likely to reach a host; the rest meet the block in CI.

- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ado_http.py agentflow/tests/test_ado_auth.py agentflow/tests/test_azure_boards_run.py agentflow/tests/test_azure_repos_run.py agentflow/tests/test_connect_azure_checks.py agentflow/tests/test_mixed_workspace.py --import-mode=prepend -q`
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_http.py agentflow/tests/test_connect_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_gitlab_run.py agentflow/tests/test_git_auth.py agentflow/tests/test_git_network.py --import-mode=prepend -q`
- `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor.py agentflow/tests/test_plug_and_play.py agentflow/tests/test_ghe_run.py agentflow/tests/test_host_seams.py agentflow/tests/test_dashboard_connect.py --import-mode=prepend -q`

Expected: PASS. A test that the block catches here, or later in CI, gets a local stand-in in this change, with an assertion that the stand-in was reached.

- [x] **Step 7: Write the documents and the Windows list**

- `ARCHITECTURES.md` §14, a bullet "No network": `network_block.py` refuses every connection, send and lookup that isn't local, and the test that tried fails in teardown with the host's name; git may use only `file` and `http`; child processes other than git aren't covered.
- `CLAUDE.md` "Tests": after "no test calls a real model or GitHub", add that no test reaches a real host: `network_block.py` fails a test that tries, so use a stand-in on `127.0.0.1`.
- `.github/workflows/ci.yml`, `windows` job: add `agentflow/tests/test_network_block.py`.

Run: `python3 .github/scripts/policy_checks.py --base origin/main --worktree`
Expected: exit 0.

- [x] **Step 8: Finish.** Message: `Fail a test that reaches for a real host`

---

## For a person, after the merge

No task needs these, so none of them waits for a pack edit.

- Add `agentflow/untrusted.py` to `overlays.security.when_paths` in `.agentflow/config.yaml`, and `untrusted.py` to the matching sentence in `CLAUDE.md` ("Changes to `guards.py`, ..."), in an interactive session. Until then, a change to `untrusted.py` alone gets no security review.
- Open an issue for the merge-key gap if it should be closed (spec, "Security").

## Where each success criterion is checked

| Criterion | Task |
|---|---|
| 1. One parser, and a test that says so | 5 |
| 2. A config error that names the file | 1, 2 |
| 3. Every file still loads | 1, 2, 3; `validate` in 5; the golden files in CI |
| 4. A test that reaches out fails and names the host | 6 |
| 5. `test_both_on_boards_tracker` on the local server | 6 |
| 6. CI's `test` and `windows` jobs | 5 and 6 add the tests; CI runs them on the PR |
| 7. File sizes | the `wc -l` steps of 2 to 5 |
