"""Which run `agentflow archive <text>` means: an exact run id, else the Board card's title, else a part of one id.

Archiving can't be undone, so it never guesses between two runs, and a text that is a run's title never goes on to a
different run whose id only contains it. The other commands keep `state.find_run`."""

from __future__ import annotations

from pathlib import Path

from agentflow.state import ASK_PIPELINE, TERMINAL, Run, RunNotFound, display_status, list_runs
from agentflow.views import _label


def find(repo: Path, text: str) -> Run:
    """The run to archive. The run it returns may still be live or already archived: `run_control.archive` refuses it
    with the reason. `RunNotFound` for an empty text, no match or more than one."""
    wanted = _words(text)
    if not wanted:
        raise RunNotFound("name the run to archive: its id, its card's title or a part of its id")
    runs = list_runs(repo, asks=True)  # ids are compared, never joined to a path: a long title is no file name
    for run in runs:
        if run.id == wanted:
            return run
    titled = [r for r in runs
              if r.state.get("pipeline") != ASK_PIPELINE and _words(_label(r.state, r.id)) == wanted]  # asks have no card
    if titled:
        return _titled(wanted, titled)
    part = [r for r in runs if wanted in r.id]
    if len(part) == 1:
        return part[0]
    if part:
        raise RunNotFound(f"{wanted!r} matches {len(part)} runs: {', '.join(r.id for r in part)}")
    raise RunNotFound(f"no run matches {wanted!r}")


def _words(text: str) -> str:
    """`text` as the page shows it: a card folds every run of spaces and newlines into one space."""
    return " ".join(text.split())


def _titled(title: str, runs: list[Run]) -> Run:
    """The one run of this title, or the only one of several that can still be archived."""
    if len(runs) == 1:
        return runs[0]
    can = [r for r in runs if r.state["status"] in TERMINAL and not r.state.get("archived")]
    if len(can) == 1:
        return can[0]
    listed = ", ".join(f"{r.id} ({display_status(r)}{', archived' if r.state.get('archived') else ''})"
                       for r in can or runs)
    why = "more than one can be archived; name one by its full id" if can else "none can be archived"
    raise RunNotFound(f"{title!r} is the title of {len(can or runs)} runs and {why}: {listed}")
