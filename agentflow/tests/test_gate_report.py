"""`gate_report.failed_paths`: the failed files of a gate, read from its test report or its output tail."""
from __future__ import annotations

from agentflow.config import Affected, Gate
from agentflow.gate_report import REPORT_MAX_BYTES, failed_paths
from agentflow.gates import MAX_AFFECTED_PATHS, run_gates
from test_gates import cfg_with

TRACKED = {"tests/test_a.py", "tests/pkg/test_b.py", "src/a.py"}
PATTERNS = ["tests/**"]


def test_junit_file_attribute():
    report = (b'<testsuite><testcase file="tests/test_a.py" name="t"><failure/></testcase>'
              b'<testcase file="tests/pkg/test_b.py" name="u"/></testsuite>')
    assert failed_paths(report, "", TRACKED, PATTERNS) == ["tests/test_a.py"]


def test_junit_classname_longest_tracked_prefix():
    report = b'<testsuite><testcase classname="tests.pkg.test_b.TestX" name="t"><error/></testcase></testsuite>'
    assert failed_paths(report, "", TRACKED, PATTERNS) == ["tests/pkg/test_b.py"]


def test_refuses_doctype_and_entity():
    tail = "FAILED tests/test_a.py::t - assert 1"
    bad_file = b'<testsuite><testcase file="tests/pkg/test_b.py"><failure/></testcase></testsuite>'
    for prefix in (b"<!DOCTYPE x>", b'<!doctype x [<!ENTITY e "v">]>', b"<!EnTiTy e 'v'>"):
        assert failed_paths(prefix + bad_file, tail, TRACKED, PATTERNS) == ["tests/test_a.py"]


def test_refuses_doctype_in_utf16_report():
    tail = "FAILED tests/test_a.py::t - assert 1"
    text = ('<?xml version="1.0" encoding="utf-16"?><!DOCTYPE x [<!ENTITY e "v">]>'
            '<testsuite><testcase file="tests/pkg/test_b.py"><failure/></testcase></testsuite>')
    for encoding in ("utf-16", "utf-32"):
        assert failed_paths(text.encode(encoding), tail, TRACKED, PATTERNS) == ["tests/test_a.py"]


def test_malformed_or_oversized_report_falls_back_to_tail():
    tail = "FAILED tests/test_a.py::t - assert 1"
    assert failed_paths(b"<testsuite><testcase", tail, TRACKED, PATTERNS) == ["tests/test_a.py"]
    big = b"<testsuite>" + b" " * REPORT_MAX_BYTES + b"</testsuite>"
    assert len(big) > REPORT_MAX_BYTES
    assert failed_paths(big, tail, TRACKED, PATTERNS) == ["tests/test_a.py"]


def test_output_scanner_tracked_only():
    tail = "tests/test_a.py:12 boom\n/etc/passwd\n../x.py\ntests/missing.py\nsrc/a.py:3"
    assert failed_paths(None, tail, TRACKED, PATTERNS) == ["tests/test_a.py"]


def test_report_wins_over_tail():
    report = b'<testsuite><testcase file="tests/pkg/test_b.py" name="u"><failure/></testcase></testsuite>'
    assert failed_paths(report, "FAILED tests/test_a.py::t", TRACKED, PATTERNS) == ["tests/pkg/test_b.py"]


def test_capped():
    tracked = {f"tests/test_{i}.py" for i in range(500)}
    cases = "".join(f'<testcase file="tests/test_{i}.py"><failure/></testcase>' for i in range(500))
    report = f"<testsuite>{cases}</testsuite>".encode()
    found = failed_paths(report, "", tracked, PATTERNS)
    assert len(found) == MAX_AFFECTED_PATHS
    assert found == [f"tests/test_{i}.py" for i in range(MAX_AFFECTED_PATHS)]


def test_never_raises():
    assert failed_paths(b"\xff\xfe<", "\x00", set(), []) == []


# --------------------------------------------------------------------------- the report a gate leaves behind


def report_cfg(run: str, report: str = "report.xml"):
    return cfg_with({"t": Gate("t", run, report=report, affected=Affected(run="true {paths}", paths=["**"]))})


def test_report_read_and_removed(tmp_git, tmp_path):
    junit = '<testsuite><testcase file="tests/test_a.py" name="t"><failure/></testcase></testsuite>'
    cfg = report_cfg(f"printf '%s' '{junit}' > report.xml; exit 1")
    (result,) = run_gates(cfg, ["t"], tmp_git, tmp_path / "logs")
    assert result.report == junit.encode() and not result.passed
    assert not (tmp_git / "report.xml").exists()  # the file is gone once it has been read
    assert "report=" not in repr(result)  # the bytes never reach a log line


def test_a_gate_without_a_report_setting_reads_none(tmp_git, tmp_path):
    cfg = cfg_with({"t": Gate("t", "echo x > report.xml")})
    (result,) = run_gates(cfg, ["t"], tmp_git, tmp_path / "logs")
    assert result.report is None and (tmp_git / "report.xml").exists()


def test_report_symlink_fifo_and_stale_file_give_no_paths(tmp_git, tmp_path):
    outside = tmp_path / "outside.xml"
    outside.write_text("<testsuite/>", encoding="utf-8")
    # a stale report from an earlier run is removed before the gate runs, so a gate that writes none reports none
    (tmp_git / "report.xml").write_text("<testsuite>stale</testsuite>", encoding="utf-8")
    (result,) = run_gates(report_cfg("exit 1"), ["t"], tmp_git, tmp_path / "logs")
    assert result.report is None and not (tmp_git / "report.xml").exists()
    # a symlink the gate plants is never followed, and the file it points at is left alone
    (result,) = run_gates(report_cfg(f"ln -s {outside} report.xml; exit 1"), ["t"], tmp_git, tmp_path / "logs")
    assert result.report is None and outside.read_text(encoding="utf-8") == "<testsuite/>"
    assert not (tmp_git / "report.xml").is_symlink()
    # a FIFO nobody writes to is refused, not waited on
    (result,) = run_gates(report_cfg("mkfifo report.xml; exit 1"), ["t"], tmp_git, tmp_path / "logs")
    assert result.report is None and not (tmp_git / "report.xml").exists()
    # a directory, too
    (result,) = run_gates(report_cfg("mkdir report.xml; exit 1"), ["t"], tmp_git, tmp_path / "logs")
    assert result.report is None and not (tmp_git / "report.xml").exists()


def test_a_report_path_outside_the_gate_directory_is_neither_read_nor_removed(tmp_git, tmp_path):
    victim = tmp_git.parent / "victim.xml"
    victim.write_text("<testsuite>mine</testsuite>", encoding="utf-8")
    cfg = report_cfg("exit 1", report="../victim.xml")  # `validate` refuses this path; built here by hand
    (result,) = run_gates(cfg, ["t"], tmp_git, tmp_path / "logs")
    assert result.report is None
    assert victim.read_text(encoding="utf-8") == "<testsuite>mine</testsuite>"
