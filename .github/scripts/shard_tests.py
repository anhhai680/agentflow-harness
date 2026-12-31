#!/usr/bin/env python3
"""Share the test files out over CI's parallel `test-shard` jobs (.github/workflows/ci.yml).

    python .github/scripts/shard_tests.py --shard 1 --of 4    # prints shard 1's test files, one per line

Every shard works out the same split from the files alone, so a new test file is assigned by itself. A file weighs as
many tests as its text defines, or what `SLOW` says. The text is only searched, never imported or parsed: a broken test
file fails in its own shard, not in every one. Stdlib only. Exit 1, printing no file, when the shard would be empty:
pytest given no file runs everything it finds.
"""
import argparse
import re
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TESTS = "agentflow/tests"
# What pytest collects there: its default file names, without `conftest.py`'s `collect_ignore_glob`.
PATTERNS = ("test_*.py", "*_test.py")
IGNORED = "fixtures"
TEST_DEF = re.compile(r"^[ \t]*(?:async[ \t]+)?def test", re.MULTILINE)

# Test files (by name) whose time is far from what their number of tests suggests, with the weight to use instead:
# the file's seconds divided by the average seconds per test, from the `test-times-*` reports of a CI run. Update it
# when the slowest shard takes more than 1.5 times as long as the fastest.
SLOW: dict[str, int] = {  # measured on 2026-12-31 (PR #350)
    "test_config.py": 908,
    "test_dashboard_js.py": 22,
    "test_doctor_gitlab.py": 255,
    "test_feature_lane.py": 329,
    "test_gitlab_ci_run.py": 757,
    "test_gitlab_merge_run.py": 300,
    "test_gitlab_run.py": 206,
    "test_graph_workspace.py": 280,
}


def suite_files(root: Path) -> list[str]:
    """Every test file of the suite, as sorted POSIX paths relative to `root`."""
    tests = root / TESTS
    found = {path for pattern in PATTERNS for path in tests.rglob(pattern)
             if path.relative_to(tests).parts[0] != IGNORED}
    return sorted(path.relative_to(root).as_posix() for path in found)


def weigh(text: str) -> int:
    """How many tests a file's text defines, at least 1."""
    return max(1, len(TEST_DEF.findall(text)))


def split(weights: dict[str, int], shards: int) -> list[list[str]]:
    """The files of each shard: the heaviest file first, each to the shard that is lightest so far."""
    out: list[list[str]] = [[] for _ in range(shards)]
    load = [0] * shards
    for name in sorted(weights, key=lambda name: (-weights[name], name)):
        lightest = load.index(min(load))
        out[lightest].append(name)
        load[lightest] += weights[name]
    return out


def main(argv: list[str] | None = None, root: Path = ROOT) -> int:
    parser = argparse.ArgumentParser(description="Print one CI shard's test files, one per line.")
    parser.add_argument("--shard", type=int, required=True, help="which shard, from 1")
    parser.add_argument("--of", type=int, required=True, help="how many shards there are")
    args = parser.parse_args(argv)
    if not 1 <= args.shard <= args.of:
        parser.error(f"--shard must be from 1 to --of, not {args.shard} of {args.of}")
    weights = {}
    for name in suite_files(root):
        path = root / name
        weights[name] = SLOW.get(path.name) or weigh(path.read_text(encoding="utf-8", errors="replace"))
    files = split(weights, args.of)[args.shard - 1]
    if not files:
        print(f"shard {args.shard} of {args.of} has no test files ({len(weights)} found in {TESTS})", file=sys.stderr)
        return 1
    print("\n".join(files))
    return 0


if __name__ == "__main__":
    sys.exit(main())
