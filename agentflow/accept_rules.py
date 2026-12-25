"""What a person may accept as their own commits, and why not (`accept.py` reads git and the run, this decides).

Pure: it reads no file, clock or `gh`, only what its callers hand it."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agentflow.hitl import clean_fact

__all__ = ["Commit", "Found", "content_problem", "open_wave", "person_name", "person_problem"]


@dataclass(frozen=True)
class Commit:
    sha: str
    author: str
    subject: str
    message: str
    paths: tuple[str, ...]  # what this commit changed itself
    in_session: bool  # its commit date is inside an agent session of the run


@dataclass(frozen=True)
class Found:
    head: str
    known: str  # runner_head
    commits: tuple[Commit, ...]  # oldest first, none of the target's
    target: str | None  # target-branch tip a merge or fast-forward brought in
    forbidden: tuple[str, ...]  # forbidden paths among the commits' own paths
    unasked: tuple[str, ...]  # those no open plan task names


def person_name(by: str) -> str:
    """The name an acceptance records for `by`."""
    return clean_fact(str(by or ""))[:100]


def person_problem(by: str, env: Mapping[str, str]) -> str:
    """Why `by`, in a process with `env`, may not accept commits; "" when it is a person at their own terminal."""
    from agentflow.autonomy import MACHINE_BY  # autonomy imports hitl, which may import this module

    name = person_name(by)
    if name.casefold() in MACHINE_BY:
        return "only a person accepts commits, and this name is the runner's own: give yours with --by"
    if "AGENTFLOW_STEP" in env or "AGENTFLOW_RUN" in env:  # set for every agent session, even empty
        return "commits cannot be accepted from inside an agent session: run this from your own terminal"
    if not name:
        return "accepting commits needs the name of the person who does it (--by)"
    return ""


def open_wave(events: Sequence[Mapping]) -> str | None:
    """The key of a wave that was started and has neither finished nor dissolved, or None."""
    opened: dict[str, None] = {}
    for event in events:
        if event["type"] == "wave_started":
            opened[str(event.get("key"))] = None
        elif event["type"] in ("wave_finished", "wave_dissolved"):
            opened.pop(str(event.get("key")), None)
    return next(iter(opened), None)


def content_problem(found: Found, rejected: Mapping[str, str], scanner: Sequence[str]) -> str:
    """Why the commits `found` lists cannot be accepted; "" when they can. `rejected` is `{sha: trailers}` for each
    commit whose message carries a `guardrails.reject_trailers` trailer, `scanner` the scanner ignore files they
    change in a vuln run."""
    if rejected:
        lines = "; ".join(f"{sha[:12]} carries {trailers}" for sha, trailers in rejected.items())
        return (f"a rejected trailer is never accepted ({lines}): reword the commit without it and accept again. A "
                "constraint is lifted only by `approve --constraint`")
    if scanner:
        return (f"a vuln run takes no change to a scanner ignore file, which could hide the advisory it must fix: "
                f"take the change to {', '.join(scanner)} out of your commits and accept again")
    return ""
