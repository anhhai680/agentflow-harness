"""Make a pull request conflict, or its target move, at a chosen point of the `ci` step."""

from __future__ import annotations

from collections.abc import Callable

from conftest import land_on_origin

from agentflow import ci_lane
from agentflow.forge import MergeState

OURS = "fixed.txt"  # the file the bug run of `test_ci.to_ship` adds, so a target that gets it too conflicts


def once_before_ci(monkeypatch, act: Callable[[ci_lane.CILane, str], None]) -> None:
    """Call `act(lane, key)` the first time the `ci` step starts."""
    real = ci_lane.CILane.run_ci
    done = []

    def run_ci(lane, phase, step, key):
        if not done:
            done.append(key)
            act(lane, key)
        return real(lane, phase, step, key)

    monkeypatch.setattr(ci_lane.CILane, "run_ci", run_ci)


def during_checks(monkeypatch, forge_class: type, act: Callable[[], None]) -> list[int]:
    """Call `act()` inside the first `checks` read of the `ci` step (a `ci_watching` event exists); the returned list's
    one element counts the reads after it."""
    real_wait, real_checks = ci_lane.CILane._wait, forge_class.checks
    watching: list[str] = []
    acted: list[bool] = []
    after = [0]

    def wait(lane, key, url, **kwargs):
        watching.append(key)
        return real_wait(lane, key, url, **kwargs)

    def checks(self, wt, url):
        if acted:
            after[0] += 1
        found = real_checks(self, wt, url)
        if watching and not acted:
            acted.append(True)
            act()
        return found

    monkeypatch.setattr(ci_lane.CILane, "_wait", wait)
    monkeypatch.setattr(forge_class, "checks", checks)
    return after


def reads_at_sync(monkeypatch, reads: list[int]) -> list[int]:
    """What `reads`, the list `during_checks` returns, holds at each conflict sync of the `ci` step."""
    real = ci_lane.CILane._conflict_sync
    seen: list[int] = []

    def conflict_sync(lane, phase, key, url):
        seen.append(reads[0])
        return real(lane, phase, key, url)

    monkeypatch.setattr(ci_lane.CILane, "_conflict_sync", conflict_sync)
    return seen


class _Conflicting:
    """The run's forge, whose pull request conflicts at the commit the runner pushed."""

    def __init__(self, real, head: str) -> None:
        self._real, self._head = real, head

    def __getattr__(self, name: str):
        return getattr(self._real, name)

    def pr_merge_state(self, wt, url, *, policies: bool = False) -> MergeState:
        return MergeState(mergeable="CONFLICTING", merge_state="DIRTY", head=self._head, title="Fix it", number=42,
                          state="OPEN")


def host_conflicts(flow, run, tmp_path, monkeypatch, *, times: int) -> list[int]:
    """At each of the first `times` calls of `CILane._wait` the target gets a new file (git merges it cleanly), and the
    host calls the pull request `CONFLICTING` at the pushed head until the next sync. Set the returned list's element to
    0 to stop it."""
    real_wait, real_forge = ci_lane.CILane._wait, ci_lane.CILane._forge
    limit = [times]
    landed: list[int] = []  # for each landing, the syncs made before it

    def syncs() -> int:
        return len(flow.events(run, "ci_synced"))

    def wait(lane, key, url, **kwargs):
        if len(landed) < limit[0]:
            land_on_origin(flow, tmp_path, {f"docs/later{len(landed)}.md": f"later {len(landed)}\n"})
            landed.append(syncs())
        return real_wait(lane, key, url, **kwargs)

    def forge(lane):
        if limit[0] and landed and landed[-1] == syncs():
            return _Conflicting(real_forge(lane), lane._pushed_sha())
        return real_forge(lane)

    monkeypatch.setattr(ci_lane.CILane, "_wait", wait)
    monkeypatch.setattr(ci_lane.CILane, "_forge", forge)
    return limit
