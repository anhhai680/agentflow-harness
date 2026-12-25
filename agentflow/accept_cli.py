"""The command line of accepting a person's commits: the flags an action takes, and what it settles before it acts."""

from __future__ import annotations

import argparse
import sys

from agentflow.cli_context import _by


def add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--accept-commits", metavar="SHA",
                        help="accept the commits you made in the run's work tree as yours; SHA is its HEAD, in full")
    parser.add_argument("--accept-forbidden", action="append", default=[], metavar="PATH",
                        help="with --accept-commits: also accept this forbidden file that no stop asked for; repeat "
                             "for more")


def settle(run, args: argparse.Namespace, cfg=None) -> bool:
    """Before the action's own event: record the acceptance `args` asks for, or offer one when the run holds commits no
    one has accepted and no runner is on it. True to go on with the action, False when the person did not accept. A
    refused acceptance raises `accept.Refused`."""
    from agentflow.accept import accept, holds_any, offer
    from agentflow.accept_rules import listing, shelf_lines
    from agentflow.events import lock_state
    from agentflow.run_cli import _run_cfg  # it imports this module

    sha, forbidden = args.accept_commits, args.accept_forbidden
    named = sha is not None  # the flag: nothing has been listed yet
    if sha is None:
        if not holds_any(run) or lock_state(run.dir) != "idle":
            return True
        cfg = cfg or _run_cfg(run, args)
        found = offer(run, cfg)
        if found is None:
            return True
        if not _confirmed(found):
            _declined(run, args, found)
            return False
        sha, forbidden = found.head, found.unasked

    def show(found) -> None:
        print("\n".join(listing(found)))

    event = accept(run, cfg or _run_cfg(run, args), sha, _by(args), forbidden, show if named else None)
    print(f"accepted {len(event['commits'])} commit(s) at {event['sha'][:12]} as {event['by']}'s.")
    for line in shelf_lines(run.events.read()):
        print(line)
    return True


def _confirmed(found) -> bool:
    """List what `found` holds and ask for it, then for each forbidden file no stop asked for. No is the default, and
    without a terminal nothing is asked."""
    from agentflow.accept_rules import escaped, listing

    print("\n".join(listing(found)))
    if sys.stdin is None or not sys.stdin.isatty() or not _yes("Accept these commits as yours? [y/N] "):
        return False
    return all(_yes(f"No stop asked for a change to {escaped(path)}, which agents may not touch. Did you make it? "
                    "[y/N] ") for path in found.unasked)


def _yes(prompt: str) -> bool:
    try:
        return input(prompt).strip().lower() in ("y", "yes")
    except EOFError:
        return False


def _declined(run, args: argparse.Namespace, found) -> None:
    """Both ways on: accept them, or take them out."""
    from agentflow.accept_rules import command

    print(f"Nothing was changed. To accept them: {command(run.id, args.command, found, _rest(args))}")
    if found.buried:
        print("They sit under the runner's own commits, so taking them out means reverting them yourself.")
    else:
        print(f"To take them out instead, put the branch back to {found.back} yourself, then run the command again.")


def _rest(args: argparse.Namespace) -> list[str]:
    """What the command line said after the run id, so the command printed does all of what was asked."""
    words = []
    if args.command in ("approve", "reject"):
        words.append(args.target)
    if args.command == "retry" and args.key:
        words.append(args.key)
    if args.command == "answer" and args.key:
        words += ["--key", args.key]
    for pair in getattr(args, "set", []):
        words += ["--set", pair]
    for name in ("note", "reason", "budget", "by", "config"):
        value = getattr(args, name, None)
        if value is not None:
            words += [f"--{name}", str(value)]
    for name in ("record", "constraint", "mark_done", "no_continue", "detach"):
        if getattr(args, name, False):
            words.append("--" + name.replace("_", "-"))
    return words
