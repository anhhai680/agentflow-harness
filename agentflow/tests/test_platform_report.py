"""`platform_report`: the Windows guarantee rows `doctor` prints (issue #238, C6)."""

from __future__ import annotations

import pytest
from conftest import run_git

from agentflow import doctor, flow, keepawake, platform_compat, platform_report, platform_run
from agentflow.config import load_config
from agentflow.platform_report import LABEL, ROWS, report, rows
from agentflow.platform_windows_rules import DEGRADED

SH = "C:\\Program Files\\Git\\usr\\bin\\sh.exe"
REFUSAL = "no sh.exe found next to git; install Git for Windows"


def _boom(command):
    raise AssertionError("looked up")


def _with_sh(command):
    return ([SH, "-c", command], False)


def _without_sh(command):
    raise platform_compat.PlatformUnsupported(REFUSAL)


def _os_error(command):
    raise OSError("disk on fire")


def _string_form(command):
    return ("", True)


def test_every_c1_name_is_in_exactly_one_row():
    names = [n for g in ROWS for n in g.c1]
    assert len(names) == len(set(names))
    assert set(names) == set(platform_compat.__all__) - {"PlatformUnsupported"}
    assert set(DEGRADED) <= set(names)


def test_one_source_the_warn_rows_are_the_event_payload():
    got = report(platform_run.guarantees(), SH, None)
    by_name = {g.name: g for g in ROWS}
    warn = {n for row in got[1:] if row[1] == "warn" for n in by_name[row[0]].c1}
    assert warn == set(platform_run.guarantees())
    quiet = {"folder-relative files", "directory fsync", "cancel identity", "hangup"}
    assert all(row[1] == "ok" for row in got[1:] if row[0] not in quiet)


def test_levels_are_read_not_copied(monkeypatch):
    monkeypatch.setattr(
        platform_run, "guarantees", lambda: {**dict.fromkeys(DEGRADED, "degraded"), "lock": "degraded"}
    )
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", _with_sh)
    locks = {r[0]: r for r in rows()}["locks"]
    assert locks[1] == "warn" and locks[2].startswith("degraded: ")


def test_unavailable_value_fails_the_row():
    row = {r[0]: r for r in report({"fsync_dir": "unavailable"}, SH, None)}["directory fsync"]
    assert row == (
        "directory fsync",
        "fail",
        "unavailable: a no-op: NTFS journals metadata, but a crash may lose a name just created",
        platform_report.WSL_FIX,
    )


def test_label_row_does_not_hide_failures():
    got = report({n: "unavailable" for g in ROWS for n in g.c1}, None, REFUSAL)
    assert got[0] == ("platform", "ok", "native Windows is supported", "")
    assert [r[1] for r in got[1:]] == ["fail"] * 9


def test_unknown_keys_and_values_count_for_nothing():
    got = report({"keychain": "degraded", "lock": "full", "shell_command": "unavailable"}, SH, None)
    assert [r[1] for r in got[1:]] == ["ok"] * 9


def test_label_first_then_nine_rows_in_order_each_detail_starting_with_its_level():
    got = report(platform_run.guarantees(), SH, None)
    assert len(got) == 10 and got[0] == LABEL
    assert LABEL == ("platform", "ok", "native Windows is supported", "")
    assert [r[0] for r in got[1:]] == [
        "locks", "process trees", "safe opens", "folder-relative files", "directory fsync",
        "owner-only files", "cancel identity", "hangup", "gate shell",
    ]
    assert all(r[2].split(": ", 1)[0] in {"full", "degraded", "unavailable"} for r in got[1:])
    assert all(r[3] == "" for r in got if r[1] == "ok")
    hangup = got[8]
    assert hangup[1] == "warn" and "--detach" in hangup[3]


def test_gate_shell_ok_names_the_path():
    assert report({}, SH, None)[-1] == ("gate shell", "ok", f"full: {SH} runs gate and condition commands", "")


def test_gate_shell_fails_with_the_refusal_whatever_sh_is():
    for sh in (None, SH):
        row = report({}, sh, REFUSAL)[-1]
        assert row[:3] == ("gate shell", "fail", f"unavailable: {REFUSAL}")
        assert "Git for Windows" in row[3] and "https://gitforwindows.org" in row[3]


def test_report_without_sh_or_refusal_is_a_caller_bug():
    with pytest.raises(ValueError):
        report({}, None, None)


def test_rows_is_empty_off_windows_and_makes_no_lookup(monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", False)
    monkeypatch.setattr(platform_compat, "shell_command", _boom)
    assert rows() == []


def test_rows_on_windows_with_sh(monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", _with_sh)
    assert rows() == report(platform_run.guarantees(), SH, None)


def test_rows_on_windows_without_sh_fails_the_gate_shell(monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", _without_sh)
    got = rows()
    assert len(got) == 10
    assert got[-1][:3] == ("gate shell", "fail", f"unavailable: {REFUSAL}")


def test_rows_lets_any_other_error_through(monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", _os_error)
    with pytest.raises(OSError):
        rows()


def test_rows_with_a_string_shell_form_is_a_caller_bug(monkeypatch):
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    monkeypatch.setattr(platform_compat, "shell_command", _string_form)
    with pytest.raises(ValueError):
        rows()


# --- doctor wiring (Part B) ---


def _no_agents(cfg, repo):
    return []


def _gh_ok(repo):
    return doctor.Check("gh", "ok", "faked")


def _fails(checks):
    return sum(c.status == "fail" for c in checks)


def _caffeinate(platform=None):
    return "caffeinate"


@pytest.fixture
def doctor_repo(tmp_cfg, tmp_path, monkeypatch):
    """tmp_path as a repo with origin; no agent or gh row runs a real program; keep-awake fixed."""
    run_git(tmp_path, "init", "-q", "-b", "main")
    run_git(tmp_path, "remote", "add", "origin", "https://example.invalid/r.git")
    monkeypatch.setattr(doctor, "_agent_checks", _no_agents)
    monkeypatch.setattr(doctor, "_gh_check", _gh_ok)
    monkeypatch.setattr(keepawake, "describe", _caffeinate)
    monkeypatch.setattr(platform_run, "ON_WINDOWS", True)
    return tmp_path, tmp_cfg({})


def test_doctor_places_the_windows_rows_before_keep_awake(doctor_repo, monkeypatch):
    repo, path = doctor_repo
    monkeypatch.setattr(platform_compat, "shell_command", _with_sh)
    checks = doctor.run_checks(load_config(path), repo)
    names = [c.name for c in checks]
    i = names.index("keep awake")
    assert names[i - 10:i] == ["platform", *(g.name for g in ROWS)]
    assert all(isinstance(c, doctor.Check) for c in checks[i - 10:i])


def test_doctor_has_no_platform_rows_off_windows(doctor_repo, monkeypatch):
    repo, path = doctor_repo
    monkeypatch.setattr(platform_run, "ON_WINDOWS", False)
    monkeypatch.setattr(platform_compat, "shell_command", _boom)
    names = {c.name for c in doctor.run_checks(load_config(path), repo)}
    assert not names & {"platform", *(g.name for g in ROWS)}


def test_a_missing_sh_adds_exactly_one_failure(doctor_repo, monkeypatch):
    repo, path = doctor_repo
    monkeypatch.setattr(platform_compat, "shell_command", _with_sh)
    found = doctor.run_checks(load_config(path), repo)
    monkeypatch.setattr(platform_compat, "shell_command", _without_sh)
    missing = doctor.run_checks(load_config(path), repo)
    assert _fails(missing) == _fails(found) + 1
    gate = next(c for c in missing if c.name == "gate shell")
    assert gate.status == "fail"


def test_cli_doctor_exits_1_and_names_git_for_windows(doctor_repo, monkeypatch, capsys):
    repo, path = doctor_repo
    monkeypatch.chdir(repo)
    monkeypatch.setattr(platform_compat, "shell_command", _without_sh)
    assert flow.main(["doctor", "--config", str(path)]) == 1
    out = capsys.readouterr().out
    assert "https://gitforwindows.org" in out
    assert REFUSAL in out
    assert "ok platform native Windows is supported" in [" ".join(line.split()) for line in out.splitlines()]
    assert "experimental" not in out.lower()
