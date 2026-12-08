# Proposal: remove a finished run's git worktree once its pull request has merged

Status: proposed

**Depends on:** none

Source: GitHub issue #109, and the run's answers to six idea questions (q1–q6, each answered with the recommended
option, recorded under "Decided behaviour" below). This proposal is the spec. Every claim about today's code was
checked on the branch at `031f3a2`.

## Objective

Every lane run gets a git worktree under `worktrees_root` (by default `<state dir>/worktrees/<run id>`). Nothing ever
removes it, so disk use grows with every finished run. On a repository with `node_modules` or build output each tree
can be large. Even in this small repository, the finished `...-knowledge-graph-k9` run's tree is still on disk (27 MB).

This change removes a run's worktree once the run is `done` and its pull request is `MERGED`, provided nothing in the
tree is still needed. It covers both a merge the run made itself (`ci.auto_merge`) and a merge a person made on
GitHub. Only the directory and its git registration go. The branch, the run's `events.jsonl` and `state.json`, and
its shelf refs stay, so `status`, the dashboard and retros still read the run. A pack key,
`project.cleanup_worktree_on_merge` (default `true`), switches the feature off.

**User:** anyone who runs agentflow unattended or through `agentflow queue` and the Backlog, where many finished
worktrees pile up.

**The hard rules:** a tree with uncommitted or unpushed work, or one that a live runner holds, is never removed.
Neither is the main checkout, or a path other than the run's own recorded `worktree` under `worktrees_root`. A
cleanup never fails or stops a run: every outcome is an event, and the caller goes on.

### Today (checked on the branch)

1. `pipeline._set_up` (`pipeline.py:250`) makes the tree at `(worktrees_root(cfg, repo) / run.id).resolve()` with
   `gitops.add_worktree`, and records it with `run_updated(worktree=...)` in `state["worktree"]`.
   `config.worktrees_root` (`config.py:898`) returns `repo / project.worktrees_dir` when that key is set, and
   `<state dir>/worktrees` otherwise.
2. `gitops.remove_worktree` (`gitops.py:986`) runs `git worktree remove --force <path>`, then `git worktree prune`,
   and never raises. Its only callers are `ask_run.py:150` and the `pr_sync` record (`pr_sync_run.py:229`, reached
   from `run_control._drop_record_tree`). `init.py` has its own `_remove_worktree` for its baseline tree.
3. `run_control.archive` (`run_control.py:151`) drops shelf refs and a `pr_sync` record's tree. Its docstring for
   `_drop_record_tree` (`run_control.py:172`) says a lane run's tree "is left to `gc`", but there is no `gc` command.
4. A merge reaches the engine in three places. `CILane._after_merge` (`ci_lane.py:682`) records `pr_merged` (with the
   merged `sha`) after `gh pr merge --match-head-commit` succeeds. `CILane._auto_merge` (`ci_lane.py:568`) sees
   `state.state == "MERGED"` for a PR a person merged first. `pipeline._release_after_merge` (`pipeline.py:365`)
   runs at the end of a turn for a `done` run that merged its own PR (`auto_merge.merged_here`). All three free only
   the backlog claim.
5. `claim_sync.release_merged` (`claim_sync.py:400`) decides "merged" from the backlog file at `origin/<fork_from>`,
   not from GitHub, and only in a `backlog` pack. The default `ci.merge_method` is `squash`, so git ancestry cannot
   show a merge either. Only `gitops.pr_merge_state` (`gitops.py:210`, one `gh pr view`, which returns `state` and
   `headRefOid` as `MergeState.head`) can tell that a person merged a PR.
6. The passes that run outside any run are the dashboard's `_refresh` (`dashboard.py:751`, every `REFRESH_EVERY_S`
   for each usable repository: `backlog.refresh` or the issue and alert sync) and each tick of
   `module_queue.run_queue` (`module_queue.py:1154`, which already starts the `sync-prs` and graph refresh passes).
7. `pipeline.advance` holds the run's `RunLock` (`events.py:244`, a PID file, `acquire()` is non-blocking and
   reclaims a dead holder's lock) for the whole turn and releases it in its `finally`, after `_release_after_merge`.
   `events.lock_state(run_dir)` reads `live`, `stalled` or `idle`.
8. `gitops.dirty_paths` (`gitops.py:1710`) is `git status --porcelain`: staged, unstaged and untracked changes, with
   ignored files left out.
9. `run_control.attach` (`run_control.py:445`) runs `claude --resume` with `cwd=state["worktree"]` and falls back to
   the repository when that field is empty. `run_control.mark_done` already refuses a missing tree
   (`run_control.py:143`).
10. `project` is a `_PROTECTED_KEYS` entry as a whole (`config_edit.py:73`), so every `project.*` key is read-only
    on the Settings page.

### Decided behaviour (not up for change in this proposal)

From the idea answers:
- **q1, config:** the pack key `project.cleanup_worktree_on_merge`, a bool that defaults to `true`, as the issue
  proposes. It ships with the four obligations (Config, below).
- **q2, backfill:** no new command. The automatic pass covers every eligible `done` run, including runs that
  finished before this change. `run_control.py:172`'s mention of `gc` is reworded. No `docs/specs/` proposal is
  needed.
- **q3, detecting a hand merge:** a `gh` read (`gitops.pr_merge_state`), only for a `done` run that still has a
  worktree and a `pr_url`, and at most once per run per fixed interval (10 minutes), with the interval kept in the
  run's events. A `gh` failure is an event, and the next due pass tries again.
- **q4, "nothing unpushed":** the tree's `HEAD` equals the PR's final head (`headRefOid`) or is an ancestor of it,
  checked in the local repository. When that commit isn't known locally, the tree is kept and the reason recorded.
- **q5, "clean":** no tracked change and no untracked file that is not ignored (`git status --porcelain` without
  `--ignored`). Ignored files go with the tree.
- **q6, after removal:** a `worktree_removed` event (the path, the reason, and the bytes freed when that is cheap to
  measure) is reduced into state. `state.worktree` keeps its value for history. `attach`, and anything else that
  needs the tree, refuses with a clear message, and the dashboard and `status` show "worktree removed".

From the issue:
- **Triggers:** the run's own merge in the `ci` step, plus the passes that run outside a run (the dashboard refresh
  and the `queue` tick) for PRs merged by hand.
- **Checks before the `--force` removal:** the run is `done`, the PR is merged, the tree is clean and holds nothing
  unpushed, and no live runner holds the run. When any check fails, the tree stays and an event records why.
- **Kept:** the local and remote branch (the `--delete-branch` stance in `auto_merge.py` stays), `events.jsonl`,
  `state.json` and shelf refs.
- **Not covered:** a PR closed without merging (its tree stays for rework), and cancelled or failed runs.

### Acceptance criteria

1. After a run's `ci` step merges its PR, the run's worktree directory is gone by the time the runner's turn ends,
   `git worktree list` in the repository no longer shows it, and the run has a `worktree_removed` event.
2. A run whose PR a person merged on GitHub has its worktree removed by the first dashboard refresh or `queue` tick
   that finds it due: either it has no `worktree_kept` event yet, or its last one is at least 10 minutes old.
3. A tree with an uncommitted change, an untracked file that is not ignored, a `HEAD` that is neither the PR's head
   nor an ancestor of it, a PR head the local repository doesn't have, or a live runner lock is kept, and a
   `worktree_kept` event names the reason. A tree whose only extra files are ignored ones is removed.
4. A run whose PR is `OPEN` or `CLOSED` (not merged) keeps its tree, with `worktree_kept` reason `pr_open` or
   `pr_closed`.
5. After removal, the run's `state.json`, `events.jsonl`, local branch and shelf refs are unchanged apart from the
   new event. `status` and the dashboard still show the run, marked "worktree removed", and `attach` refuses with a
   message that names the removal.
6. With `project.cleanup_worktree_on_merge: false`, no path removes a tree, calls `gh`, or records a cleanup event,
   and `archive` leaves a lane run's tree as it does today. A non-bool value is a `validate` error. The key has a
   `test_config_edit.py` case and a playbook §14 line.
7. No path ever removes the main checkout, a path that differs from the run's recorded `worktree`, a recorded path
   outside `worktrees_root`, or a symlink. A cleanup error never changes a run's status, and never makes `advance`,
   `archive`, a refresh or a `queue` tick raise.
8. The existing suite passes, the golden `explain` files are byte-identical, and `ruff`, `validate` (0 warnings) and
   `test_portability.py` pass. Every case above has a test that uses the fake `tests/bin/gh`.

## Tech Stack

Python 3.12+, stdlib plus `pyyaml>=6`, with no new dependency. `git` and the `gh` CLI are called by the runner only,
through `gitops`. Tests use `fake_agent.py` and the fake `tests/bin/gh`.

## Commands

```bash
# while working: the files this change touches
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_worktree_cleanup.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_auto_merge.py agentflow/tests/test_config_edit.py agentflow/tests/test_run_control.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_packaging.py --import-mode=prepend -q

# before finishing
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q   # 25-60 min
uvx ruff@0.17.4 check .                       # must print "All checks passed!"
bin/agentflow validate                        # must print "0 warnings"
git diff --exit-code agentflow/tests/fixtures/explain/   # the golden files are untouched
```

The plan confirms the existing test file names (`test_auto_merge.py`, `test_run_control.py`).

## Project Structure

| File | Change |
|---|---|
| `agentflow/worktree_cleanup.py` (new) | The pure rule module, which reads no file, no clock and no `gh`. `CHECK_EVERY_S = 600`. The reason constants (Design, "Reasons"). `due(events, now) -> bool`: the run has no `worktree_kept` event, or its last one is at least `CHECK_EVERY_S` old. `known_merge(events) -> tuple[str, str] \| None`: the merge state and head the run's own events already prove (a `pr_merged` event's `sha`, or the last `worktree_kept` event whose `pr_state` is `MERGED`). `verdict(facts) -> Verdict`: `remove`, or `keep` with a reason, from one `Facts` record holding the status, the recorded path and the expected path, the PR state and head, the dirty paths, the ancestry answer and the lock answer. |
| `agentflow/worktree_cleanup_run.py` (new) | Acts on the rules. `clean(cfg, repo, run, trigger, read_gh) -> str` checks one run and removes its tree or records why not, returning the outcome. It never raises. `after_turn(cfg, run)` is the end-of-turn call. `sweep(cfg, repo) -> list[str]` is the pass over this repository's due runs. It holds a repository-wide pass lock and makes at most `SWEEP_GH_MAX = 5` `gh` reads per pass. It never raises. |
| `agentflow/gitops.py` | `is_ancestor(repo, a, b) -> bool \| None` (`git merge-base --is-ancestor`: `True`, `False`, or `None` when an object is unknown), `worktree_paths(repo) -> set[str]` (`git worktree list --porcelain`), and `tree_bytes(path, max_entries) -> int \| None` (an `os.scandir` walk that never follows a symlink, and returns `None` past the bound). `remove_worktree` is unchanged. |
| `agentflow/pipeline.py` | `advance`'s `finally` calls `worktree_cleanup_run.after_turn(cfg, run)` last, after `lock.release()` and `release(run)`, so the issue and claim releases still have their tree and the cleanup can take the run lock itself. |
| `agentflow/run_control.py` | `archive` calls `clean(..., trigger="archived", read_gh=True)` for a `done` lane run, last. `_drop_record_tree`'s docstring no longer mentions `gc`. `attach` (and any other command the plan finds that needs the tree) refuses a run with `state["worktree_removed"]`. |
| `agentflow/dashboard.py`, `agentflow/module_queue.py` | `dashboard._refresh` (both branches) and each `run_queue` tick call `worktree_cleanup_run.sweep(cfg, repo)`, which never raises. |
| `agentflow/state.py` | Reducers for `worktree_removed` (`state["worktree_removed"] = {at, reason, trigger, freed_bytes}`) and `worktree_kept` (`state["worktree_kept"] = {at, reason, trigger}`, the latest one). Both default to `None`. `state["worktree"]` is never cleared. |
| `agentflow/views.py`, `dashboard_ui/*.js` | `status` and the run card show "worktree removed" (with the freed size when known). The run page shows the last kept reason. |
| `agentflow/config.py` | `Project.cleanup_worktree_on_merge: bool = True`, read with `_optional(..., bool, True)`, and its `validate` check. |
| `agentflow/config_edit.py` | No code change: the key is protected through the existing `project` entry. `test_config_edit.py` gets a case that refuses a change to it. |
| `agentflow/defaults/config.yaml` | `project.cleanup_worktree_on_merge: true`, stated with a comment. |
| `agentflow/tests/test_worktree_cleanup.py` (new) | Unit tests for the rules and end-to-end cases (Testing Strategy). |
| Docs | `CLAUDE.md` (an engine-architecture line for the two new modules, and the `run_control.archive` wording), `ARCHITECTURES.md` (§5.1 module rows, §6.5 Ship, §8.2 the state dir), playbook §8 (a "Worktree cleanup after merge" subsection after "Keeping ready PRs mergeable"), §12 (a troubleshooting line: "my run's worktree is gone" and "a merged run's worktree stays"), §14 (the key), and `CHANGELOG.md`. |

## Design

### Config (the key ships with all four obligations)

| Key | Default | Settings | `validate` | Notes |
|---|---|---|---|---|
| `project.cleanup_worktree_on_merge` | `true` | Protected through the existing `project` entry in `_PROTECTED_KEYS`, as every `project.*` key is, so Settings shows it read-only and a person turns it off by editing `config.yaml` outside a run (Resolved, o1). Never a `USER_KEYS` entry. | A value that is not a bool is an error. | `false`: no path removes a tree, calls `gh` for this feature, or records a cleanup event. |

The fixture packs and this repository's pack need no edit: the key defaults on, and `explain` doesn't print it, so
the golden files don't change. The plan confirms the second point.

### One check (`clean`)

`clean(cfg, repo, run, trigger, read_gh)` runs these steps in order, and stops at the first one that keeps the tree.
Every step below "lock" emits exactly one event: `worktree_removed`, or `worktree_kept` with a reason.

1. **Off or not a candidate (no event):** the key is `false`, or the run is an engine pipeline (`retro`, `ask`,
   `pr_sync`), or its status isn't `done`, or it has no `pr_url`, or no `worktree`, or it already has
   `worktree_removed`. An archived run counts only when its status is `done` (o2).
2. **Lock:** take the run's `RunLock` with `acquire()`, which doesn't block, and hold it until the end of the
   check. When it can't be taken, the result is `worktree_kept(reason="runner_live")`, emitted only when the last
   kept reason differs, so a live runner doesn't flood the log. A live runner's own turn ends in `after_turn` anyway.
3. **Path:** the recorded `state["worktree"]` must equal `str((worktrees_root(cfg, repo) / run.id).resolve())`. It
   must not resolve to the repository's main checkout, must not be a symlink, and, when it exists, must be in
   `gitops.worktree_paths(repo)`. Otherwise the reason is `path_mismatch` (for example, after `project.worktrees_dir`
   changed). Only the recorded value is ever used: never one from a browser, an argument or another event's payload.
4. **Already gone:** when the directory no longer exists, run `git worktree prune` and record
   `worktree_removed(reason="missing", freed_bytes=0)`.
5. **Merge state:** use `known_merge(events)` when it proves `MERGED` (the run's own `pr_merged`, or an earlier
   check's). Otherwise, when `read_gh` is set, call `gitops.pr_merge_state(repo, pr_url)`, with the repository as
   the working directory and never the tree. `OPEN` keeps the tree as `pr_open`, `CLOSED` as `pr_closed`, and a
   `GhError` as `gh_failed` (one line of the error, cut to the event limit). Without `read_gh`, the check ends here
   with no event.
6. **Clean:** `gitops.dirty_paths(tree)` (q5). Any path keeps the tree as `dirty`, and the event records the count
   but no names. A failing git command keeps it as `git_failed`.
7. **Pushed:** the tree's `HEAD` (`rev-parse`) equals the PR head, or `gitops.is_ancestor(repo, HEAD, head)` is
   `True` (q4). `False` keeps the tree as `unpushed`, and `None` keeps it as `head_unknown`. Nothing is fetched to
   make the head known.
8. **Remove:** measure `tree_bytes` (best effort, `None` past the bound), call `gitops.remove_worktree(repo,
   path)`, then confirm that the directory is gone and that the path is no longer in `worktree_paths`. Confirmed:
   `worktree_removed(path, reason="merged", trigger, freed_bytes)`. Not confirmed: `worktree_kept(reason=
   "remove_failed")`.

Every `worktree_kept` event from steps 5–8 carries `pr_state` and `head` when they are known, so a later check can
skip the `gh` read (step 5). The whole check is wrapped so that no exception leaves it. One that does escape is
recorded as `worktree_kept(reason="error")` when the log can be written, and dropped when it can't.

### The triggers

- **The run's own merge (`after_turn`):** at the end of `pipeline.advance`, when the run is `done` and
  `auto_merge.merged_here(events)` holds, call `clean(..., trigger="after_merge", read_gh=False)`. The `pr_merged` event's
  `sha` is the PR's final head, because the merge was pinned to it with `--match-head-commit`. This path is never
  throttled. When the tree is kept, the sweep tries again later.
- **The sweep (`sweep`):** the dashboard's `_refresh` and each `queue` tick call it. It takes a repository-wide,
  non-blocking pass lock (`runs/worktree_cleanup.lock`, `flock`), and returns at once when another process holds it,
  so the dashboard and the queue never check the same run twice at once. The candidates are this repository's `done`
  lane runs that have a `pr_url` and a `worktree`, no `worktree_removed`, and `due(events, now)`, taken oldest check
  first. A candidate whose merge is already known (step 5) costs no `gh` read. At most `SWEEP_GH_MAX` candidates per
  pass make a `gh` read, and the rest wait for the next pass.
- **Archive:** a person's `archive` of a `done` lane run calls `clean(..., trigger="archived", read_gh=True)` as its
  last action, after `link` and `release`, with no throttle. A `pr_sync` record's tree keeps its own path.

Each `gh` read writes one `worktree_kept` event (or ends in `worktree_removed`), and that event is the throttle's
record (q3). A PR that waits weeks for review therefore adds about 144 small events a day to its run's log. That is
accepted as decided. The plan measures the reduce cost on a run with a few thousand such events.

A `pr_closed` result is no exception (o3): the sweep keeps reading a closed PR at the same interval and under the same
`SWEEP_GH_MAX` cap, so a PR that is reopened and merged later is still cleaned up. The tree is never removed while the
PR stays closed.

### Reasons

`merged` and `missing` (removed); `runner_live`, `path_mismatch`, `pr_open`, `pr_closed`, `gh_failed`, `dirty`,
`git_failed`, `unpushed`, `head_unknown`, `remove_failed` and `error` (kept). The playbook §12 line explains each
kept reason and what a person does about it: commit or discard the change, push or drop the commit, fetch the head,
or wait.

### After removal

- `state["worktree"]` keeps the path, and `state["worktree_removed"]` says when, why, which trigger and how much was
  freed.
- `attach` refuses with "`<run>`'s worktree was removed after its pull request merged (`<at>`); its branch
  `<branch>` is kept". The plan lists every other command or dashboard route that opens the tree, and each one
  refuses the same way instead of falling back to the main checkout.
- `status` (`views.py`) and the run card show "worktree removed" (and the freed size when known). Retros, `lessons`,
  `scorecard` and the graph read only the run's log and commits, so they are unaffected.

## Code Style

The style follows the existing pure-rule and actor pairs (`auto_merge.py` with `ci_lane.py`, `pr_sync.py` with
`pr_sync_run.py`): frozen dataclasses, docstrings that state what the function never does, and `never raises` on every
caller-facing entry point.

```python
@dataclass(frozen=True)
class Verdict:
    action: Literal["remove", "keep"]
    reason: str  # one of REASONS


def verdict(facts: Facts) -> Verdict:
    """Whether a `done` run's tree may go: the first failing check names the reason. Reads no file, no clock, no gh."""
    if facts.recorded != facts.expected or facts.symlink or facts.main_checkout:
        return Verdict("keep", PATH_MISMATCH)
    if facts.pr_state != "MERGED":
        return Verdict("keep", PR_OPEN if facts.pr_state == "OPEN" else PR_CLOSED)
    ...
```

## Testing Strategy

pytest, in `agentflow/tests/test_worktree_cleanup.py`, on the `python` fixture pack, with the fake `tests/bin/gh`.

- **Unit tests (rules):** `due` at the boundary (9:59 against 10:00), `known_merge` from `pr_merged` and from a kept
  event with `MERGED`, and `verdict` for each reason, in the check order (a dirty tree on an `OPEN` PR is `pr_open`).
- **End-to-end:**
  - An auto-merge run (`ci.auto_merge: [feature]` in the test's pack) ends `done`, its tree directory is gone,
    `git worktree list` doesn't show it, and the branch and shelf refs exist.
  - A `done` run whose PR the fake `gh` reports `MERGED` is removed by `sweep`. A second `sweep` within 10 minutes
    makes no `gh` call (the fake `gh` logs its calls).
  - Kept, one test each: a modified tracked file, an untracked file that isn't ignored, a local commit past the PR
    head, a PR head the repository doesn't have, a live lock held by another process, an `OPEN` PR, a `CLOSED` PR, a
    `gh` failure, and a recorded `worktree` that differs from the expected path. Each asserts the reason in the
    event and that the directory still exists.
  - An ignored file (a `node_modules/` entry under a `.gitignore` line) doesn't keep the tree.
  - `project.cleanup_worktree_on_merge: false`: no removal, no `gh` call, no event, from all three triggers.
  - `archive` of a merged `done` run removes the tree. `archive` of a `failed` run whose PR is merged leaves it.
  - `attach` on a removed run refuses with the message. `status` shows "worktree removed".
  - A cleanup that raises inside (a monkeypatched `remove_worktree`) leaves the run's status unchanged, and
    `advance` and `sweep` still return normally.
- **Existing tests:** auto-merge tests that read the tree after the merge may need to turn the key off in their
  pack. The plan lists them. Golden `explain` files must stay byte-identical.
- **Config:** a `validate` error for a non-bool value, and a `test_config_edit.py` case that refuses a Settings
  change to the key.

## Boundaries

- **Always:** run the checks before `remove_worktree` (it uses `--force`). Use only the run's own recorded
  `worktree`. Hold the run lock while checking and removing. Emit one event per check. Leave branches, logs, state
  and shelf refs alone.
- **Ask first:** deleting any branch, local or remote. Cleaning trees of `failed` or `cancelled` runs. Adding a
  `gc` command. Making the interval or the per-pass cap a config key.
- **Never:** remove the main checkout or any path outside `worktrees_root`. Remove a tree that is dirty, holds
  unpushed work or is held by a live runner. Fetch from `origin` to make a check pass. Let a cleanup failure stop or
  fail a run. Take a path from a browser, an argument or an event payload.

## Success Criteria

The eight acceptance criteria above, each with a passing test. A finished, merged run in this repository's state dir
loses its tree on the first due refresh after the change ships, and `git worktree list` in the main checkout shows
only live runs and trees that were kept for a recorded reason.

## Out of Scope (Deferred)

- Deleting the remote or local branch: the `--delete-branch` stance in `auto_merge.py` stays.
- Pruning run directories (`runs/`), the graph store or workspaces. This change is about worktrees only.
- Trees of cancelled or failed runs, and of PRs closed without merging: they stay for rework.
- An `agentflow gc [--dry-run]` command (q2: the automatic pass covers the backfill).
- A back-off for long-open PRs instead of the fixed 10-minute interval (q3 fixed it).

## Open Questions

None.

## Resolved

**Resolved (2026-12-08, each as recommended)**

- **o1 — Settings.** (A) `project.cleanup_worktree_on_merge` stays protected through the existing `project` entry in
  `_PROTECTED_KEYS`: Settings shows it read-only, and a person turns it off by editing `config.yaml` outside a run.
  That meets the "form field or `_PROTECTED_KEYS` entry" obligation, adds no `config_edit.py` code, and keeps the rule
  that `project.*` is never edited from a browser (Config table, Project Structure).
- **o2 — Archived runs.** (A) Only a run whose status is `done` qualifies, archived or not. Cancelled and failed
  trees stay for rework, because `archive` already deletes the run's shelf refs and the tree may be the last copy of
  a failed run's work (check step 1, Boundaries, Out of Scope).
- **o3 — Closed PRs.** (A) After `worktree_kept(reason="pr_closed")` the sweep keeps reading the PR at the same
  10-minute interval and under the same `SWEEP_GH_MAX` cap, so a reopen-and-merge is still cleaned up. The tree is
  never removed while the PR stays closed (The triggers).
