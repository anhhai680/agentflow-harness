"""What a person may accept as their own commits, and why not (`accept.py` reads git and the run, this decides).

Pure: it reads no file, clock or `gh`, only what its callers hand it."""

from __future__ import annotations

import shlex
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

from agentflow.config import Config, Step
from agentflow.hitl import clean_fact

__all__ = ["Commit", "Found", "command", "content_problem", "escaped", "listing", "open_wave", "person_name",
           "person_problem", "pr_lines", "shelf_lines", "stale_steps"]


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
    branch: str = ""  # the target branch
    back: str = ""  # the last head the runner recorded that holds none of the commits
    buried: bool = False  # a commit of the runner's sits on top of one of them


def escaped(text: str) -> str:
    """`text` with every unprintable character as a backslash escape, so git data cannot drive the terminal."""
    return "".join(ch if ch.isprintable() else ch.encode("unicode_escape").decode("ascii") for ch in text)


def _quoted(text: str) -> str:
    """`text` as one shell word on one line; an unprintable character needs the `$'...'` of bash and zsh."""
    if text.isprintable():
        return shlex.quote(text)
    inner = text.replace("\\", "\\\\").replace("'", "\\'")
    return f"$'{escaped(inner)}'"


def listing(found: Found) -> list[str]:
    """What a person reads before they accept: each commit with its files, the target's part, the forbidden files."""
    lines = ["Commits in the work tree that the runner did not make:"] if found.commits else []
    for commit in found.commits:
        mark = " (an agent may have made this)" if commit.in_session else ""
        lines.append(f"  {commit.sha[:12]} {escaped(commit.author)}: {escaped(commit.subject)}{mark}")
        lines += [f"    {escaped(path)}" for path in commit.paths]
    if found.target:
        lines.append(f"From origin/{escaped(found.branch)}: up to {found.target[:12]}")
    if found.forbidden:
        lines.append(f"Forbidden files, which agents may not touch: {', '.join(map(escaped, found.forbidden))}")
    return lines


def command(run_id: str, action: str, found: Found, rest: Sequence[str] = ()) -> str:
    """The command that does `action` and accepts what `found` lists; `rest` is what goes after the run id."""
    words = ["agentflow", action, run_id, *map(_quoted, rest), "--accept-commits", found.head]
    for path in found.unasked:
        words += ["--accept-forbidden", _quoted(path)]
    return " ".join(words)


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


def _every(steps: Sequence[Step]) -> list[Step]:
    return [found for step in steps for found in (step, *_every(step.steps))]


def stale_steps(cfg: Config, steps: Mapping[str, Mapping], events: Sequence[Mapping]) -> list[str]:
    """The keys of `steps` (the run's step rows), in the run's order, that the last acceptance made stale: done or
    unchanged, last answered before it and not retried since. Only a `finish` step and a verify or review step some obligation needs
    count, and of the latter only the run's last key, as in `conformance.missing_steps`; a planning or build step named
    by a `step:` item is never rerun (a `red_then_green` proof's step is). A needed review step that was skipped before
    the acceptance counts too, so its condition is decided again."""
    accepted = max((e["seq"] for e in events if e["type"] == "commits_accepted"), default=0)
    if not accepted:
        return []
    configured = _every([step for phase in cfg.phases.values() for step in phase.steps])
    reviews = {step.id for step in configured if step.role == "review"}
    needed = set()
    for item in (item for obligation in cfg.policy.obligations.values() for item in obligation.require):
        if item.kind == "step":
            if item.arg in reviews or item.arg == "verify":
                needed.add(item.arg)
        elif (item.kind, item.arg) == ("proof", "verify"):
            needed.add("verify")
        elif (item.kind, item.arg) == ("expect", "red_then_green"):
            needed.update(step.id for step in configured if step.expect == "green")
    finishes = {step.id for step in configured if step.type == "finish"}
    last = {key.split("/")[-1]: key for key in steps}
    wanted = {key for step_id, key in last.items() if step_id in needed}
    wanted |= {key for key in steps if key.split("/")[-1] in finishes}
    answered = {e.get("key") or e.get("step"): e["seq"] for e in events
                if e["type"] in ("step_finished", "step_unchanged")}
    retried = {e.get("key") for e in events if e["type"] == "step_retry" and e["seq"] > accepted}
    skipped = {e.get("key") or e.get("step"): e["seq"] for e in events if e["type"] == "step_skipped"}

    def stale(key: str, status: object) -> bool:
        if status in ("done", "unchanged"):
            return answered.get(key, accepted) < accepted
        return status == "skipped" and key.split("/")[-1] in reviews and skipped.get(key, accepted) < accepted

    return [key for key, row in steps.items() if key in wanted and key not in retried and stale(key, row.get("status"))]


def _shown(path: object) -> str:
    """`path` on one line of markdown: no newline to start a line with, no backtick to close its code span."""
    return clean_fact(str(path)).replace("`", "'")


def pr_lines(events: list[dict]) -> list[str]:
    """The pull request's "Commits a person accepted": one line per commit, then the forbidden files among them."""
    lines = []
    for event in events:
        if event["type"] != "commits_accepted":
            continue
        by = clean_fact(str(event.get("by") or ""))
        lines += [f"- `{_shown(sha)[:12]}` accepted by {by}" for sha in event.get("commits") or []]
        if forbidden := event.get("forbidden"):
            lines.append(f"- Forbidden files in them: {', '.join(f'`{_shown(p)}`' for p in forbidden)}")
    return lines


def shelf_lines(events: Sequence[Mapping]) -> list[str]:
    """What an acceptance says of each parked task whose shelf is still open: the committed work can meet it."""
    shelves: dict[str, str] = {}
    for event in events:
        if event["type"] == "step_parked" and event.get("shelf"):
            shelves[str(event["shelf"])] = str(event.get("key")).rpartition("/")[0]
        elif event["type"] == "unit_unparked":
            shelves.pop(str(event.get("shelf")), None)
    return [f"{task} still has shelved work (commit {shelf[:12]}). If you committed that work, the task may stop once "
            "more at its `unshelve` step: approve that stop too." for shelf, task in shelves.items()]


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
