"""CI's test shards: `.github/scripts/shard_tests.py`, which shares the test files out, and the jobs of `ci.yml` that
run them."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import conftest
import pytest
import yaml
from conftest import ROOT

sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import shard_tests as shards


def printed(capsys, *argv: str, root: Path = ROOT) -> list[str]:
    """The files the script prints for `argv`, which must succeed."""
    assert shards.main(list(argv), root) == 0
    return capsys.readouterr().out.splitlines()


def suite(tmp_path: Path, files: dict[str, bytes]) -> Path:
    """A repository root whose `agentflow/tests` holds `files`."""
    for name, data in files.items():
        path = tmp_path / "agentflow" / "tests" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)
    return tmp_path


# ---- this repository's suite ----

def test_the_shards_hold_every_test_file_exactly_once(capsys):
    tests = ROOT / "agentflow" / "tests"
    want = sorted(p.relative_to(ROOT).as_posix() for pattern in ("test_*.py", "*_test.py")
                  for p in tests.rglob(pattern) if "fixtures" not in p.relative_to(tests).parts)
    got = [f for k in "1234" for f in printed(capsys, "--shard", k, "--of", "4")]
    assert sorted(got) == want
    assert len(want) > 300


def test_fixtures_are_what_pytest_leaves_out():
    """`suite_files` leaves out what `conftest.py` tells pytest to ignore: change both together."""
    assert conftest.collect_ignore_glob == ["fixtures/*"]


def test_slow_names_real_files():
    assert set(shards.SLOW) <= {Path(f).name for f in shards.suite_files(ROOT)}


# ---- the rules ----

def test_split_is_even_and_stable():
    weights = {"a": 5, "b": 4, "c": 3, "d": 3, "e": 1}
    assert shards.split(weights, 2) == [["a", "d"], ["b", "c", "e"]]
    assert shards.split(dict(reversed(weights.items())), 2) == [["a", "d"], ["b", "c", "e"]]


@pytest.mark.parametrize("text, count", [
    ("def test_a(): pass\nasync def test_b(): pass\nclass T:\n    def test_c(self): pass\n", 3),
    ("def helper(): pass\n# def test_no\n", 1),
    ("", 1),
    ("def test_a(:\n", 1),
])
def test_weigh_counts_test_functions_and_is_never_zero(text, count):
    assert shards.weigh(text) == count


def test_odd_test_files_are_still_assigned(tmp_path, capsys):
    root = suite(tmp_path, {"test_ok.py": b"def test_a(): pass\n", "sub/test_deep.py": b"def test_a(): pass\n",
                            "test_broken.py": b"def test_a(:\n", "test_bytes.py": b"\xff\xfe def test_a", "old_test.py": b"",
                            "fixtures/repo/test_toy.py": b"def test_a(): pass\n", "helper.py": b"def test_a(): pass\n"})
    got = [f for k in "12" for f in printed(capsys, "--shard", k, "--of", "2", root=root)]
    assert sorted(got) == ["agentflow/tests/old_test.py", "agentflow/tests/sub/test_deep.py",
                           "agentflow/tests/test_broken.py", "agentflow/tests/test_bytes.py", "agentflow/tests/test_ok.py"]


def test_a_slow_file_weighs_what_the_table_says(tmp_path, capsys, monkeypatch):
    root = suite(tmp_path, {"test_a.py": b"def test_1(): pass\n", "test_b.py": b"def test_1(): pass\n" * 3,
                            "test_c.py": b"def test_1(): pass\n" * 2})
    assert printed(capsys, "--shard", "1", "--of", "2", root=root) == ["agentflow/tests/test_b.py"]
    monkeypatch.setitem(shards.SLOW, "test_a.py", 9)
    assert printed(capsys, "--shard", "1", "--of", "2", root=root) == ["agentflow/tests/test_a.py"]


# ---- failures ----

@pytest.mark.parametrize("files, shard, of", [({}, "1", "4"), ({"helper.py": b""}, "1", "1"), ({"test_a.py": b""}, "2", "2")])
def test_a_shard_with_no_files_fails(tmp_path, capsys, files, shard, of):
    """pytest runs everything it finds when it is given no file, so an empty list must never reach it."""
    assert shards.main(["--shard", shard, "--of", of], suite(tmp_path, files)) == 1
    out, err = capsys.readouterr()
    assert out == ""
    assert "no test files" in err


@pytest.mark.parametrize("shard, of", [("0", "4"), ("5", "4"), ("-1", "4"), ("1", "0"), ("x", "4"), ("", "4")])
def test_a_shard_out_of_range_is_refused(capsys, shard, of):
    with pytest.raises(SystemExit) as stop:
        shards.main([f"--shard={shard}", f"--of={of}"])
    assert stop.value.code == 2
    assert capsys.readouterr().out == ""


# ---- the jobs of ci.yml ----

JOBS = yaml.safe_load((ROOT / ".github" / "workflows" / "ci.yml").read_text(encoding="utf-8"))["jobs"]


def test_every_shard_of_the_split_has_a_job():
    """A shard the matrix leaves out, or a number of shards that isn't the matrix's, would drop its files silently."""
    strategy = JOBS["test-shard"]["strategy"]
    matrix = strategy["matrix"]
    assert list(matrix) == ["shard"]
    assert matrix["shard"] == list(range(1, len(matrix["shard"]) + 1))
    assert strategy["fail-fast"] is False
    [pick] = [s["run"] for s in JOBS["test-shard"]["steps"] if "shard_tests.py" in s.get("run", "")]
    assert "--shard ${{ matrix.shard }} --of ${{ strategy.job-total }}" in pick


def test_only_a_failed_report_upload_is_ignored():
    """The report is for balancing the shards: an artifact service error says nothing about the code."""
    parts = [part for job in (JOBS["test-shard"], JOBS["test"]) for part in (job, *job["steps"])]
    ignored = [part for part in parts if "continue-on-error" in part]
    assert [(part.get("uses", "").split("@")[0], part["continue-on-error"]) for part in ignored] == [
        ("actions/upload-artifact", True)]


def test_the_test_check_waits_for_every_shard_and_always_reports():
    """The pack waits for a check named `test`; a `name` or a matrix would rename it, and a skipped job is no failure."""
    job = JOBS["test"]
    assert (job["needs"], job["if"]) == ("test-shard", "always()")
    assert not {"name", "strategy"} & set(job)


@pytest.mark.parametrize("result, passes", [
    ("success", True), ("failure", False), ("cancelled", False), ("skipped", False), ("", False)])
def test_the_test_check_passes_only_when_the_shards_succeeded(result, passes):
    [step] = JOBS["test"]["steps"]
    assert step["env"] == {"RESULT": "${{ needs.test-shard.result }}"}
    done = subprocess.run(["bash", "-e", "-c", step["run"]], env={**os.environ, "RESULT": result}, check=False)
    assert (done.returncode == 0) is passes
