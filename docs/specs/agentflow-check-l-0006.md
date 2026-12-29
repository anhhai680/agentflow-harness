# Spec Delta: the whole-engine scans run in the `portability` gate — V1

Status: proposed

**Depends on:** none

Module `check-l-0006`, from lesson L-0006. It extends [`agentflow-invariant-checks.md`](agentflow-invariant-checks.md)
("the original spec"), which owns `test_invariants.py` and the gate. What this spec doesn't mention stays as that spec
says. Line numbers are from `7b4e3478`.

In short:

- Eight tests move into `test_invariants.py`, which the `portability` gate already runs. Seven scan the whole engine; the
  eighth checks the modules on the merge list.
- Their rule code moves into two helper modules beside it. The tests that prove each rule works stay where they are.
- No rule changes: what is forbidden, which files are read and which modules are exempt stay the same.
- CLAUDE.md says where the next whole-engine scan belongs.

## Objective

**The problem.** Some tests read every engine module, so a new module or host call can break them even when the change
never touches the test. The `portability` gate runs only three test files, and these scans are in others. An agent
learns of the break late:

- In the issue-282 run, the no-merge scan failed in CI, after the push.
- In the issue-283 run, a reviewer caught the GitLab sender set.

Lesson L-0006 asks agents to find and run such scans by hand. A gate does it every time.

**Who it is for.** Agents that build and fix this engine in a run, and the developer who pays for a late fix round.

**Success** is that a change that breaks one of these scans fails the step that made it, in `build` or `verify`, with a
message that says what to do.

## Decided

The answers to the idea questions (2026-12-28):

- **D1. Scope:** the two scans the backlog item names, plus the host-seam scans over engine modules in
  `test_host_seams.py`.
- **D2. Route:** the tests move into `test_invariants.py`, and their rule code goes into non-test helper modules beside it,
  as `config_key_scan.py` does. The pack isn't edited.
- **D3. Later scans:** one sentence in CLAUDE.md's invariants. No test enforces it.

Settled from the repository:

- **D4.** `test_no_merge_module_builds_a_forbidden_flag` moves too. It reads the same `MERGE_MODULES` list, and a module
  that joins the list is exactly what it checks.
- **D5.** The tests that feed a rule a small source stay in their files and import the rule from its helper. They change only
  when a rule changes, and `test_invariants.py` has room for only 141 more lines.
- **D6.** The moved tests keep their names. `CLAUDE.md`, `ARCHITECTURES.md`, `graph_bind.py` and `graph_resolve_script.py`
  refer to two of them by name.
- **D7.** The moved tests report failures as the original spec's Boundaries require: every hit at once, each with what,
  where, the rule and the fix. Today some stop at the first file or print two sets.
- **D8.** Lesson L-0006 isn't edited here. `.agentflow/**` is forbidden in a run, and a later retro expires the lesson once
  this item is done.

## Current behaviour

The `portability` gate runs `test_portability.py`, `test_invariants.py` and `test_feature_map.py`
(`.agentflow/config.yaml:92`), in `setup`, `build` and `verify`. These tests are outside it:

| Test | Today in | Files it reads | Allowed |
|---|---|---|---|
| `test_nothing_in_agentflow_can_merge` | `test_merge_modules.py:22` | `agentflow/*.py`, `agentflow/prompts/*.md`, the python fixture pack's config | `MERGE_MODULES` |
| `test_no_merge_module_builds_a_forbidden_flag` | `test_merge_modules.py:29` | `MERGE_MODULES` | `forge_github.py` |
| `test_only_the_text_module_creates_safe_text` | `test_gitlab_text.py:139` | every `.py` under `agentflow/` except `tests/` | makes `Safe`: exactly `gitlab_text.py`; uses `send`: exactly `SENDERS` |
| `test_no_engine_module_runs_gh_outside_the_host_modules` | `test_host_seams.py:101` | `agentflow/*.py` except `__init__.py` | `ALLOWED`, and `for_repo` in `forge.py` and `tracker.py` |
| `test_only_these_modules_import_the_gitlab_client` | `test_host_seams.py:357` | the same | exactly the seven listed, beside the client itself |
| `test_only_the_two_adapters_import_gitlab_repo` | `test_host_seams.py:368` | the same | at most the two adapters; `forge_gitlab.py` must |
| `test_only_these_modules_import_the_azure_client` | `test_host_seams.py:374` | the same | at most `AZURE_CLIENT_IMPORTERS`, at least `AZURE_CLIENT_REQUIRED`, beside the client itself |
| `test_only_the_token_modules_name_the_linux_keychain_tool` | `test_host_seams.py:423` | the same | exactly `token_store.py` and `github_auth.py` |

## New behaviour

### A. The tests

All eight tests are in `test_invariants.py`, in its "the real tree" part, and in no other file. The table above still
holds for each: the same files read, the same allowed modules, and the same `exactly`, `at most` and `at least`.

- **Shared parsing.** The scans that need a syntax tree share one parse of each engine file. Six of the moved tests parse
  the whole engine today, about 5.4 s together in one local run, and most of that is parsing the same files again.
- **No empty pass.** The no-merge scan and the `gh` scan would pass if they read no files. Each also asserts that `lanes.py`
  is among the files it read, as `test_the_engine_process_imports_only_the_stdlib_and_yaml` does.

### B. The helper modules

| New file in `agentflow/tests/` | Holds | Moved from |
|---|---|---|
| `merge_word_scan.py` | `MERGE_MODULES` with its comment, the two patterns, and the function that finds hits | `test_merge_modules.py` |
| `host_seam_scan.py` | The `gh` rule (`ALLOWED`, `violations` and what they use), the client-import and engine-import readers, the allowed sets, and the GitLab `Safe` and `send` rules with `SENDERS` | `test_host_seams.py`, `test_gitlab_text.py` |

- Each rule lives in one place: moved, not copied.
- The functions take file names and sources or trees as arguments, so a test can pass a small made-up source. Only
  `test_invariants.py` passes the real engine.
- The helpers aren't named `test_*`, so pytest doesn't collect them.

### C. The files the tests leave

- `test_host_seams.py` keeps its controls (`test_each_rule_fires`, the lookalikes, the exceptions), its checks of single
  modules, the stale-patch scan (it reads tests, not the engine) and the `host_http` tests. It imports what it needs from
  `host_seam_scan.py`. `test_host_seams.ALLOWED` still resolves, because `test_ghe_docs.py` reads it.
- `test_gitlab_text.py` keeps the text tests and the two `test_the_scan_sees_…` controls.
- `test_merge_modules.py` has no control today. It keeps its name and gets them: each merge word is found, a lookalike isn't,
  an allowed module is skipped, and each forbidden flag is found.

### D. Messages

A failure lists every hit. Each hit names the file (and the line, where the rule finds a node), the rule and the fix. For
example:

```
agentflow/new_lane.py:41: the constant "gh". Only doctor.py, forge_github.py, github_auth.py, tracker_github.py and
vuln.py may run `gh` (CLAUDE.md, "Seam rules"): call it through forge.for_repo or tracker.for_repo.
```

Where a list must match exactly, or a module is required, a listed module that no longer matches is a hit too. Its message
says to take the module off the list. A message never tells an agent to add a module to a list just to make the test pass:
it names the seam to use first.

### E. Documents

- **CLAUDE.md, "Invariants that changes must keep":** one new bullet: "**A test that scans every engine module goes in
  `test_invariants.py`**, with its rule code in a helper module beside it, so the `portability` gate runs it."
- **CLAUDE.md, "Seam rules":** the `gh` rule names `test_invariants.py` instead of `test_host_seams.py`.
- **`ARCHITECTURES.md`:** the same change on lines 337 and 341. The "Portability" bullet of §14 gains `test_invariants.py` and
  what it scans.
- **`agentflow/integrations_view.py:113`:** the comment that names `test_host_seams` names `test_invariants` instead. This is the
  only engine file that changes, and no code in it does.
- **The original spec, section E:** one line that points here.
- **`CHANGELOG.md`:** one line under `Changed`, with the version bump that CLAUDE.md asks of every PR.
- `docs/feature-map.md` doesn't change: no command, tab or operator-facing behaviour does. Older specs, proposals and plans
  that name `test_host_seams.py` are records and stay as they are.

## Settings page

No config key is added, renamed or removed, so there is no field and no `Locked` entry.

## Commands

```bash
# the gate, as the pack runs it
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
# the files the scans leave, and the test that reads ALLOWED
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_host_seams.py agentflow/tests/test_gitlab_text.py agentflow/tests/test_merge_modules.py agentflow/tests/test_ghe_docs.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
python3 .github/scripts/policy_checks.py --base origin/main --worktree
```

The full suite runs in CI only.

## Project structure

```
agentflow/tests/merge_word_scan.py       new: the merge-word rule
agentflow/tests/host_seam_scan.py        new: the gh, client-import, keychain and GitLab-sender rules
agentflow/tests/test_invariants.py       the eight tests, under 1,000 lines
agentflow/tests/test_merge_modules.py    controls only
agentflow/tests/test_host_seams.py       five scans and their rule code removed
agentflow/tests/test_gitlab_text.py      one scan and its rule code removed
agentflow/integrations_view.py           one comment
CLAUDE.md, ARCHITECTURES.md, CHANGELOG.md, docs/specs/agentflow-invariant-checks.md   as section E says
pyproject.toml, agentflow/pack.py        the version
```

## Code style

As in the original spec: module-level helpers, plain `assert`, one test per rule, and all hits in one failure. A moved test
is a few lines, because the rule and its message are in the helper (names other than the test's are illustrative):

```python
def test_no_engine_module_runs_gh_outside_the_host_modules():
    trees = _engine_trees()
    assert "lanes.py" in trees
    hits = [hit for name, tree in trees.items() for hit in host_seam_scan.violations(name, tree)]
    assert not hits, "\n\n".join(hits)
```

## Testing strategy

- **The move loses nothing.** Every test of the three files before the change exists once after it, in one of the four.
- **Each moved rule has a control:** a made-up source that breaks it gives one hit with the file name and the fix, and a
  lookalike gives none. Rules that have controls keep them; the merge words, the `gitlab_repo` importers and the keychain
  tool get theirs.
- **Lists are checked in both directions:** for each `exactly` and `at least` rule, a control shows that a listed module which no
  longer matches is a hit.
- **The gate catches it.** While building, each moved scan is broken once by a temporary edit to an engine module, the gate
  command is seen to fail, and the edit is undone. The result file records this; no test does it.
- No test calls a model, `gh` or the network.

## Boundaries

Only what differs from the original spec:

- **Always:** move a rule and its tests in the same task, so no commit has the rule twice or not at all.
- **Ask first:** changing what a scan forbids, which files it reads or which modules it allows. If a moved scan finds a real
  break on `main`, stop and report it.
- **Never:** edit `.agentflow/**` (the gate's command and the lesson included). Add a `noqa`. Move other code out of
  `test_invariants.py` to make room.

## Success criteria

- [ ] The gate's command, unchanged in `.agentflow/config.yaml`, collects all eight tests, and they pass.
- [ ] None of the eight is defined in another test file, and each rule and each allowed list is defined once.
- [ ] A new engine module that holds `["pr", "merge"]`, imports `gitlab_http.send`, names `"gh"`, imports `ado_http` or
  `gitlab_repo`, or names `"secret-tool"` fails the gate. The message names the file, the rule and the fix.
- [ ] The allowed sets hold the same modules as at `7b4e3478`.
- [ ] `test_host_seams.py`, `test_gitlab_text.py`, `test_merge_modules.py` and `test_ghe_docs.py` pass.
- [ ] `test_invariants.py` is under 1,000 lines, and the suppression baseline is unchanged.
- [ ] The eight tests add less than 5 s to the gate, measured on one machine before and after with `--durations`.
- [ ] CLAUDE.md has the sentence of section E, and no line of CLAUDE.md or `ARCHITECTURES.md` says that `test_host_seams.py`
  enforces a scan that moved.
- [ ] `uvx ruff@0.17.4 check .` prints `All checks passed!`, and `bin/agentflow validate` prints `0 warnings`.

## Out of scope (deferred)

- **Three other engine-wide scans:** module names that shadow the stdlib (`test_next_queue.py`), page functions declared
  twice (`test_dashboard_js.py`) and the `ghe_auth` importers named in `ARCHITECTURES.md` (`test_ghe_docs.py`). D1 leaves
  them in CI. Until they move, a change that breaks one is still found late.
- **A test that finds whole-engine scans outside the gate.** D3 chose the sentence alone. If a scan lands elsewhere again, a
  retro can raise it.
- **Expiring L-0006.** A later retro does it (D8). Until then the lesson still tells agents to run these scans by hand, which
  costs a little time and does no harm.

## Open Questions

None.
