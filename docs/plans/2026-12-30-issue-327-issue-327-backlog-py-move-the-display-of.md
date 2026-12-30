# Move the display of other machines' claims into `claim_cards.py`: Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** the code that decides which claims of other machines are shown, and how each looks, lives in `agentflow/claim_cards.py`, and nothing a user sees changes.

**Architecture:** one move of `NOTE_MAX` and eight functions out of `backlog.py`. The new module computes only from its arguments. `backlog.py` calls it as `claim_cards.<name>` and stays the only reader and writer of `backlog_state.json`.

**Tech Stack:** Python 3.12 stdlib, pytest.

**Spec:** `docs/specs/agentflow-issue-327.md`. §Design 1–4 are the source of truth.

## Global Constraints

- Bodies, docstrings and comments move word for word, apart from the new names and one docstring addition in `shown_claims`. Arguments and their order do not change.
- No shown claim, message, command, flag, config key or key of `backlog_state.json` changes.
- `claim_cards.py` never imports `backlog`, runs no git, and reads no file, clock or network: `now` is an argument.
- Callers use `claim_cards.<name>`. `backlog.py` keeps no alias of a moved name. Its existing `X as X` aliases of `issue_cards` stay.
- Moving code that §Design 1 does not name is "ask first": stop with `needs_human`.
- `backlog.py` (1765 lines) and `tests/test_backlog.py` (2747) are over 1,000 lines and may not grow.
- Do not edit `claims.py`, `claim_sync.py`, `claims_boards.py`, the version, `CHANGELOG.md`, the `explain` goldens or the invariants baseline. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Line numbers are from `d959e9a3`. Find each place again by name before editing: #325 or #326 may have merged first.

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/claim_cards.py` (new, about 120 lines) | Which cached claims decide their item's state, and the read-only card, fields and wording of each | `NOTE_MAX` and seven functions (Task 1, Produces) | `backlog.py`, `test_claim_cards.py` |
| `agentflow/backlog.py` | Everything it does today, without the claims section | unchanged | unchanged |
| `agentflow/tests/test_claim_cards.py` (new) | The four "not shown" rules and the import rule, nothing more (D3) | none | none |

`claim_cards.py` imports `claims`, `module_queue`, `sources` and `work_source`, none of which imports `backlog`, so there is no cycle.

## Review Focus

Existing tests already cover these through `backlog`, so none needs a new one (D3 limits the new tests). They must pass unedited:

- A hostile or damaged claims cache never raises and shows at most one capped line: `test_a_hostile_cache_is_checked_again_and_never_raises`.
- A bad `origin_done` hides nothing: `test_a_claim_on_an_item_done_on_origin_is_not_shown`.
- A run here that failed, was cancelled or was archived gives its item up, so another machine's claim is shown: `test_d5_precedence_table`.
- A run's own claim is never shown as a remote one: `test_a_teammates_board_shows_my_runs_phase_and_status`.
- A stale or unreadable claim keeps its card and wording: `test_stale_and_unreadable_claims`.

---

### Task 1: Move the claims section into `claim_cards.py`

**Depends on:** none

One task, because the docs quote the final line count and a reviewer could not accept one half alone.

**Files:**
- Create: `agentflow/claim_cards.py`, `changelog.d/issue-327.md`
- Modify: `agentflow/backlog.py` (`:46`, `:58`, `:539`–`:651`, and the callers in Step 5), `agentflow/tests/test_backlog.py:1157`, `agentflow/tests/test_boards_sync.py:454`, `docs/large-files.md`, `ARCHITECTURES.md` (`:211`, after `:352`, `:384`), `docs/feature-map.md:236`
- Test: `agentflow/tests/test_claim_cards.py` (new)

**Interfaces:**
- Consumes: `claims.Claim`, `claims.restore`, `claims.one_line`, `claims.age_s`, `claims.is_stale`, `claims.OFF`, `claims.LIST_MAX`; `module_queue.issue_run_holds(run)`; `sources.MODULE_ID`; `work_source.kind(cfg)`; `issue_cards.TITLE_MAX`, `issue_cards._one_line`.
- Produces, in `agentflow/claim_cards.py`:

```python
NOTE_MAX = 300
def cached_claims(cfg: Config, state: dict) -> dict[str, claims.Claim]
def claims_note(cfg: Config, state: dict) -> str
def own_claim(item_id: str, held: claims.Claim, runs: list[Run]) -> bool
def _origin_done(state: dict) -> set[str]
def shown_claims(pic: dict, held: dict[str, claims.Claim]) -> dict[str, claims.Claim]
def claim_fields(cfg: Config, held: claims.Claim, now: datetime) -> dict
def remote_card(cfg: Config, item_id: str, held: claims.Claim, pic: dict, lane: str | None, now: datetime) -> dict
def claim_detail(fields: dict) -> str
```

- [ ] **Step 1: Write `agentflow/tests/test_claim_cards.py`**

```python
"""`claim_cards`: which claims of other machines are shown, tested on the function itself."""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from agentflow import claim_cards
from agentflow.claims import Claim


def _claim(item: str) -> Claim:
    return Claim(item, f"run-elsewhere-{item}", "feature", "build", "running", "Other", "2026-12-30T08:00:00Z",
                 "2026-12-30T08:00:00Z")


def _pic(*, file_status="ready", entry_status="backlog", run_id=None, runs=(), state=None) -> dict:
    """What `shown_claims` reads of `backlog._picture`'s dict, for the items `b` and `free`."""
    return {
        "file_items": {"b": SimpleNamespace(status=file_status), "free": SimpleNamespace(status="ready")},
        "entries": [{"id": "b", "status": entry_status, "run_id": run_id},
                    {"id": "free", "status": "backlog", "run_id": None}],
        "runs": list(runs), "state": state or {}}


LIVE_RUN = SimpleNamespace(id="run-here", state={"status": "running", "params": {"module": "b"}})


@pytest.mark.parametrize("pic", [
    pytest.param(_pic(file_status="dropped"), id="dropped"),
    pytest.param(_pic(file_status="done"), id="done in the file"),
    pytest.param(_pic(entry_status="done"), id="done in the entries"),
    pytest.param(_pic(state={"origin_done": ["b"]}), id="done on origin"),
    pytest.param(_pic(run_id="run-here", runs=[LIVE_RUN]), id="held by a run here"),
])
def test_a_claim_that_does_not_decide_its_items_state_is_not_shown(pic):
    held = {"b": _claim("b"), "free": _claim("free")}
    assert claim_cards.shown_claims(pic, held) == {"free": held["free"]}


def test_the_module_does_not_load_the_backlog():
    probe = "import sys, agentflow.claim_cards; sys.exit(1 if 'agentflow.backlog' in sys.modules else 0)"
    root = Path(__file__).resolve().parents[2]
    done = subprocess.run([sys.executable, "-c", probe], capture_output=True, text=True, check=False, cwd=root)
    assert done.returncode == 0, done.stdout + done.stderr
```

- [ ] **Step 2: Point the two existing tests at `issue_cards`.** `backlog.TITLE_MAX` becomes `issue_cards.TITLE_MAX` at `test_backlog.py:1157` and `test_boards_sync.py:454`. Both files already import `issue_cards`. Leave `backlog_file.TITLE_MAX` and every other name alone.

- [ ] **Step 3: Run the new tests and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_claim_cards.py --import-mode=prepend -q`
Expected: a collection error, `ImportError: cannot import name 'claim_cards' from 'agentflow'`.

- [ ] **Step 4: Create `agentflow/claim_cards.py`**
  - Module docstring: what the module does; that it compares claims with the runs here, which `claims.py` knows nothing of; that `now` is an argument and nothing here runs git or reads a file; that it never imports `backlog`.
  - Imports: `from agentflow import claims, module_queue, sources, work_source` and `from agentflow.issue_cards import TITLE_MAX, _one_line`. `datetime`, `Config` and `Run` go under `if TYPE_CHECKING:`.
  - Move `NOTE_MAX` (`:539`) and the eight functions (`:557`–`:651`) in today's order, with the names under Produces. Calls between them use the new names.
  - The `shown_claims` docstring gains one sentence: `pic` is the dict `backlog._picture` builds, and the function reads its `entries`, `runs`, `state` and `file_items`.

- [ ] **Step 5: Update `agentflow/backlog.py`**
  - Delete the moved names and the heading "other machines' claims (D5)". `_file_note`, `NOT_STARTABLE` and `_startable` stay.
  - Add `claim_cards` to the existing `from agentflow import (...)`, before `claim_sync`. Remove `TITLE_MAX` from the `issue_cards` import.
  - Change the callers:

    | Caller | Now calls |
    |---|---|
    | `_file_note` (`:547`) | `claim_cards.NOTE_MAX` |
    | `_picture` (`:687`) | `claim_cards.cached_claims` |
    | `snapshot` (`:796`, `:905`, `:906`) | `claim_cards.shown_claims`, `.remote_card`, `.claims_note` |
    | `backlog_view` (`:984`, `:998`, `:999`, `:1010`, `:1012`) | `claim_cards.shown_claims`, `.claim_fields`, `.claim_detail` |
    | `add_issue_item` (`:1440`) | `claim_cards.shown_claims` |
    | `begin_start` (`:1605`, `:1606`) | `claim_cards.own_claim`, `.NOTE_MAX` |
    | `refresh` (`:1704`) | `claim_cards.cached_claims` |

  - The `snapshot` docstring (`:788`) says `claim_cards.shown_claims` and `claim_cards.remote_card`. The comment in `backlog_view` (`:997`) says `shown_claims`.
  - The local variable `claims_note` in `refresh` and the state key `claims_note` keep their names.

- [ ] **Step 6: Run the behaviour tests**

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_claim_cards.py agentflow/tests/test_boards_sync.py agentflow/tests/test_backlog_cli.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_backlog.py --import-mode=prepend -q
```

Expected: all pass.

- [ ] **Step 7: Check the move**

Run: `grep -nE "_cached_claims|_claims_note|_own_claim|_origin_done|_shown_claims|_claim_fields|_remote_card|_claim_detail|^NOTE_MAX" agentflow/backlog.py`
Expected: no output.

Run: `grep -nE "import|open\(|read_text|subprocess|\.now\(|_run\(" agentflow/claim_cards.py`
Expected: only the import lines of Step 4 and docstring text.

Run: `wc -l agentflow/backlog.py agentflow/claim_cards.py`
Expected: `backlog.py` about 100 lines shorter than 1765 (an estimate, D7). Use its real count in Step 8.

- [ ] **Step 8: Docs and changelog**
  - `docs/large-files.md`: put the real count in the `backlog.py` row. The row moves, with the `#` column renumbered, only if its place by size changes (`graph_store.py` is next, 1626). Append to the header paragraph: `` `backlog.py` recounted again on <today>, after issue 327 moved the display of other machines' claims into `claim_cards.py` (<count> lines). `` Change no other count.
  - `ARCHITECTURES.md`: name `claim_cards.py` after `synced_issues.py` in the `work[...]` diagram node (`:211`) and in the **Work intake** row (`:384`), and add this row after the `synced_issues.py` row (`:352`):

```markdown
| | `claim_cards.py` | Other machines' claims as the Board and `backlog list` show them, moved out of `backlog.py`: which cached claims decide their item's state, the read-only card and the wording. It runs no git and reads no file. |
```

  - `docs/feature-map.md`: add `[claim_cards.py](../agentflow/claim_cards.py)` at the end of the **Code** line of `claims` (`:236`). The `board` entry does not change (D2).
  - `changelog.d/issue-327.md`:

```markdown
### Changed
- The code that shows other machines' claims moved from `backlog.py` into `claim_cards.py`. Commands and messages do
  not change.
```

- [ ] **Step 9: Run the checks**

`policy_checks.py` needs Python 3.12+. On a machine whose `python3` is older it fails with `No module named 'tomllib'`, so run it through `uv`:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
uv run --no-project --python 3.12 python .github/scripts/policy_checks.py --base origin/main --worktree --changelog
uvx ruff@0.17.4 check .
git diff --stat origin/main -- agentflow/tests/fixtures CHANGELOG.md pyproject.toml agentflow/pack.py agentflow/claims.py agentflow/claim_sync.py agentflow/claims_boards.py
```

Expected: the tests pass, the policy check reports no failure, `All checks passed!`, and the last command prints nothing.

If a file changes after its check ran, run that check again.

- [ ] **Step 10: Commit** (`Move the display of other machines' claims into claim_cards.py`). In an agentflow run the runner commits: leave the changes in the work tree.

**Failure modes and their tests:**
- the state file on disk holds malformed, oversized or forged claims: `test_a_hostile_cache_is_checked_again_and_never_raises`, `test_a_deeply_nested_state_file_never_raises` (`test_backlog.py`);
- `origin_done` holds something other than module ids: `test_a_claim_on_an_item_done_on_origin_is_not_shown` (`test_backlog.py`);
- `origin` can't be read, which must be noted and not shown as "no claims": `test_refresh_keeps_old_claims_when_origin_is_unreachable` (`test_backlog.py`);
- a start ignores a cached claim: `test_begin_start_refuses_a_cached_claim` (`test_backlog.py`);
- a filter that returns nothing passes as a correct one: every case of `test_a_claim_that_does_not_decide_its_items_state_is_not_shown` also needs the free item's claim.
