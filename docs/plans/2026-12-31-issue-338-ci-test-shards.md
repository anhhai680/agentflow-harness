# CI Test Shards (issue #338) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: executing-plans, in an interactive session (not an agentflow run). Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** CI runs the test suite as 4 parallel shards, and a final job named `test` passes only if all four succeeded.

**Architecture:** `.github/scripts/shard_tests.py` prints one shard's test files. A matrix job, `test-shard`, runs pytest on them. The job `test` needs `test-shard` and checks its result. The engine and the pack don't change.

**Tech Stack:** GitHub Actions, Python 3.12 stdlib, pytest with pytest-xdist (already used in CI).

**Spec:** `docs/specs/agentflow-ship-fail-fast.md`, design §4 (slice S4, approved). #337 is merged, so this can start.

## Decisions to check

- **A file's tests are counted from its source** (`def test…`), without importing it. A broken test file then fails its own shard, not the sharing step of all four.
- **Expect to rebalance.** Splitting the full-run report of 3 Dec by test count gives a slowest/fastest ratio of 1.94, and the limit is 1.5. That report is old: 146 of today's 398 files, on a laptop. Correcting its 10 worst files brought the ratio to 1.2.
- **So the script has a small `SLOW` table** of corrected weights. It starts empty and is filled from the first PR's CI times. New files still need no entry.
- **Each shard uploads its JUnit report** (`actions/upload-artifact@v4`, kept 7 days). It is the only source of per-file times, and it keeps the log short for fix sessions.
- **Each shard's limit is 60 minutes**, not 120, so a hung shard fails before the runner's own `ci.timeout_min` (120).

## Global Constraints

- No new dependency: the script is stdlib only.
- `fail-fast: false`; 4 shards of whole files; the final job's name is exactly `test`.
- `verify.ci_checks: [test]` and the `windows`, `lint` and `policy` jobs stay as they are.
- Never run the full suite locally. Lint must print `All checks passed!`.
- No `changelog.d/` file (nothing in `agentflow/` outside its tests changes) and no config key, so no Settings page work.

## Review Focus

- The sharing script fails or finds no files: the job fails. An empty list makes pytest run everything it finds (tried with pytest 9.2.0), so the script must refuse it.
- A shard is cancelled, skipped or times out: `test` fails; it is never skipped or green.
- A new test file has a syntax error or no countable test: it is still assigned.
- A new test file sits in a subfolder of `agentflow/tests`: it is still assigned; `fixtures/` stays out.
- Someone changes the number of shards: the script follows the matrix, and no file is dropped.

---

### Task 1: The sharing script

**Files:**
- Create: `.github/scripts/shard_tests.py`, `agentflow/tests/test_ci_shards.py`
- Create: `docs/plans/2026-12-31-issue-338-ci-test-shards.md` (this plan)

**Interfaces — Produces:**
- `SLOW: dict[str, int]`: file name to corrected weight, empty for now
- `suite_files(root: Path) -> list[str]`: sorted POSIX paths relative to `root`
- `weigh(text: str) -> int`
- `split(weights: dict[str, int], shards: int) -> list[list[str]]`
- `main(argv: list[str] | None = None, root: Path = ROOT) -> int`: CLI `--shard K --of N`, K from 1

- [ ] **Step 1:** Create the branch `ci/issue-338-test-shards` from an up-to-date `main`, and copy this plan to `docs/plans/`.
- [ ] **Step 2: Write the failing tests.** Import the script as `test_changelog_files.py` does (`import shard_tests as shards`).

```python
def test_the_shards_hold_every_test_file_exactly_once():
    tests = ROOT / "agentflow" / "tests"
    want = sorted(p.relative_to(ROOT).as_posix() for pattern in ("test_*.py", "*_test.py")
                  for p in tests.rglob(pattern) if "fixtures" not in p.relative_to(tests).parts)
    got = [f for k in "1234" for f in printed("--shard", k, "--of", "4")]   # main()'s stdout lines, exit 0
    assert sorted(got) == want and len(want) > 300

def test_fixtures_are_what_pytest_leaves_out():
    assert conftest.collect_ignore_glob == ["fixtures/*"]   # suite_files must change with it

def test_split_is_even_and_stable():
    weights = {"a": 5, "b": 4, "c": 3, "d": 3, "e": 1}
    assert shards.split(weights, 2) == [["a", "d"], ["b", "c", "e"]]
    assert shards.split(dict(reversed(weights.items())), 2) == shards.split(weights, 2)

@pytest.mark.parametrize("text, count", [
    ("def test_a(): pass\nasync def test_b(): pass\nclass T:\n    def test_c(self): pass\n", 3),
    ("def helper(): pass\n", 1), ("", 1), ("def test_a(:\n", 1)])
def test_weigh(text, count): assert shards.weigh(text) == count

def test_slow_names_real_files():
    assert set(shards.SLOW) <= {Path(f).name for f in shards.suite_files(ROOT)}
```

- [ ] Also test, on a `tmp_path` root:
  - a file in a subfolder, one with a syntax error and one that isn't UTF-8 are all assigned
  - an entry in `SLOW` (monkeypatched) replaces the counted weight
  - no test files, or more shards than files: exit 1, a message on stderr, nothing on stdout
  - `--shard 0`, `--shard 5 --of 4` and `--of 0`: argparse's exit 2
- [ ] **Step 3:** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ci_shards.py --import-mode=prepend -q`. Expected: FAIL, no module `shard_tests`.
- [ ] **Step 4: Implement.**
  - `split`: heaviest file first (ties by path), each to the lightest shard so far (ties to the lowest number).
  - `weigh`: a multiline regex on the text, at least 1. Read files as UTF-8 with `errors="replace"`.
- [ ] **Step 5:** Run the tests (PASS) and lint, then commit: `Add a script that shares the test files out over CI shards`.

### Task 2: The workflow

**Files:**
- Modify: `.github/workflows/ci.yml` (the `test` job), `CLAUDE.md` (the "full suite" paragraph under Commands)
- Test: `agentflow/tests/test_ci_shards.py`

**Interfaces — Consumes:** `shard_tests.py --shard K --of N`, one path per line on stdout.

- [ ] **Step 1: Write the failing tests** on the parsed `ci.yml`:
  - `test-shard`: `fail-fast` is `False`, `matrix.shard == [1, 2, 3, 4]`, and no job or step has `continue-on-error`
  - its sharing step contains `--of ${{ strategy.job-total }}`, so the matrix alone sets the number of shards
  - `test`: `needs` is `test-shard`, `if` is `always()`, and it has no `name` or `strategy` (either would rename the check)
  - run the `test` job's own `run` text with `bash -e` and `RESULT` set: exit 0 for `success`; non-zero for `failure`, `cancelled`, `skipped` and an empty value
- [ ] **Step 2:** Run the file. Expected: FAIL, no `test-shard` job.
- [ ] **Step 3: Replace the `test` job.** `test-shard` keeps its runner and its checkout, uv, Python and git identity steps:

```yaml
  test-shard:
    timeout-minutes: 60
    strategy:
      fail-fast: false
      matrix:
        shard: [1, 2, 3, 4]
    # …the four setup steps of today's `test` job, then:
      - name: Pick this shard's test files
        run: python .github/scripts/shard_tests.py --shard ${{ matrix.shard }} --of ${{ strategy.job-total }} > "$RUNNER_TEMP/shard.txt"
      - name: pytest
        run: uv run --no-project --python 3.12 --with pyyaml --with pytest --with pytest-xdist pytest "@$RUNNER_TEMP/shard.txt" --import-mode=prepend -q -n auto --junitxml="$RUNNER_TEMP/times.xml"
      - uses: actions/upload-artifact@v4   # per-file times, to rebalance SLOW in shard_tests.py
        if: ${{ !cancelled() }}
        with: {name: "test-times-${{ matrix.shard }}", path: "${{ runner.temp }}/times.xml", retention-days: 7}

  # The one check the pack waits for (`verify.ci_checks`). `always()`: a skipped job could pass for a green one.
  test:
    needs: test-shard
    if: always()
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - name: every shard succeeded
        env:
          RESULT: ${{ needs.test-shard.result }}
        run: test "$RESULT" = success
```

- [ ] **Step 4:** In `CLAUDE.md`, say that CI runs the suite in 4 shards (`test-shard`), and that `test` passes only if all of them do.
- [ ] **Step 5:** Run `test_ci_shards.py`, `test_dev_guards.py`, the `portability` gate, the `policy` gate and lint. All pass. Commit: `Split CI's test job into 4 parallel shards`.

### Task 3: Measure on the PR, and rebalance

**Files:** Modify `.github/scripts/shard_tests.py` (`SLOW`) and `docs/specs/agentflow-ship-fail-fast.md` (§4, the measured times).

- [ ] **Step 1:** With your go-ahead, push and open the PR (`Closes #338`).
- [ ] **Step 2:** While the shards run, note whether `gh pr checks` lists `test`. If it doesn't, that is fine: the runner counts a check that hasn't reported as pending for `ci.appear_min` (5 minutes) after the others pass.
- [ ] **Step 3:** When CI ends, read the job times (`gh run view <id> --json jobs`) and the four reports (`gh run download <id>`). Check that:
  - `test` and the four shards are green
  - passed plus skipped over the four shards equals the last single-job total plus the tests `main` and this branch added since (21,760 on 31 Dec)
  - the slowest shard takes at most 1.5 times as long as the fastest
- [ ] **Step 4: If the ratio is above 1.5**, fill `SLOW`:
  - a file's weight is its seconds divided by the average seconds per counted test, rounded, at least 1
  - add the files that are furthest off first, and stop at a simulated ratio of 1.25 or at 25 entries
  - run `test_ci_shards.py` and lint, commit `Balance the CI shards by measured times`, push and measure again
- [ ] **Step 5:** Replace "The expected time is 20 to 30 minutes…" in spec §4 with the measured times. Commit and push.
- [ ] **Step 6:** Give you the shard times, the ratio and the PR link. You merge it.
