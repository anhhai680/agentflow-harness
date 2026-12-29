"""`state.json` on Windows, where a file another program holds open can't be replaced (`WinError 5`).

`state.json` is a view of the log, so a run that did not change is not rewritten, a held file is waited for, and one
that stays held costs neither the board nor a live run. The held file is simulated, and on Windows also real."""

from __future__ import annotations

import json
import os
import sys

import pytest

from agentflow import views, winpaths
from agentflow.state import Run, list_runs, replay


def state_json(run: Run) -> dict:
    return json.loads(run.state_path.read_text(encoding="utf-8"))


def leftovers(run: Run) -> list[str]:
    return [p.name for p in run.dir.glob("state.*.tmp")]


@pytest.fixture
def replaces(monkeypatch):
    """Every `os.replace` onto a `state.json`; the first `held` of them are refused, as Windows refuses them."""
    class Replaces:
        calls = 0
        held = 0

    real = os.replace

    def replace(src, dst, **kwargs):
        if os.path.basename(dst) == "state.json":
            Replaces.calls += 1
            if Replaces.calls <= Replaces.held:
                raise PermissionError(13, "Access is denied")
        real(src, dst, **kwargs)

    monkeypatch.setattr(os, "replace", replace)
    return Replaces


@pytest.fixture
def windows(monkeypatch):
    monkeypatch.setattr(winpaths, "is_windows", lambda: True)
    monkeypatch.setattr(winpaths, "REPLACE_PAUSE_S", 0)


def test_loading_an_unchanged_run_writes_nothing(run, repo, cfg, replaces):
    for _ in range(3):
        assert Run.load(repo, run.id).state == run.state
    views.board(repo, cfg, None)
    assert replaces.calls == 0


def test_a_state_json_that_differs_is_rewritten_once(run, repo, replaces):
    run.state_path.write_text("{}", encoding="utf-8")
    Run.load(repo, run.id)
    Run.load(repo, run.id)
    assert replaces.calls == 1 and state_json(run) == replay(run.events.read())


def test_a_briefly_held_state_json_is_waited_for(run, replaces, windows):
    replaces.held = 3
    run.emit("phase_started", phase="plan", start_sha="a")
    assert replaces.calls == 4 and state_json(run) == run.state and leftovers(run) == []


def test_a_held_state_json_fails_neither_the_board_nor_a_live_run(run, repo, cfg, replaces, windows):
    replaces.held = sys.maxsize
    event = run.emit("phase_started", phase="plan", start_sha="a")
    assert run.events.read()[-1] == event and run.state["phase"] == "plan"  # logged once, and the run goes on
    assert [r.state["phase"] for r in list_runs(repo)] == ["plan"]
    views.board(repo, cfg, None)
    assert state_json(run)["phase"] != "plan" and leftovers(run) == []
    replaces.held = 0
    Run.load(repo, run.id)  # the next load after the file is free puts it right
    assert state_json(run) == replay(run.events.read())


def test_off_windows_a_refused_write_is_still_an_error(run, replaces, monkeypatch):
    monkeypatch.setattr(winpaths, "is_windows", lambda: False)
    replaces.held = sys.maxsize
    with pytest.raises(PermissionError):
        run.emit("phase_started", phase="plan", start_sha="a")
    assert replaces.calls == 1 and leftovers(run) == []


def test_on_windows_another_error_is_still_an_error(run, windows, monkeypatch):
    def full(src, dst, **kwargs):
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(os, "replace", full)
    with pytest.raises(OSError, match="No space"):
        run.emit("phase_started", phase="plan", start_sha="a")
    assert leftovers(run) == []


@pytest.mark.skipif(sys.platform != "win32", reason="only Windows refuses to replace an open file")
def test_a_state_json_really_held_open(run, repo, cfg):
    with run.state_path.open("rb"):
        with pytest.raises(PermissionError):  # the hold is real: this is the reported error
            probe = run.dir / "probe.tmp"
            probe.write_text("{}", encoding="utf-8")
            os.replace(probe, run.state_path)
        run.emit("phase_started", phase="plan", start_sha="a")
        assert [r.state["phase"] for r in list_runs(repo)] == ["plan"]
        views.board(repo, cfg, None)
    Run.load(repo, run.id)
    assert state_json(run) == replay(run.events.read())
