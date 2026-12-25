"""The command line of accepting a person's commits: the flags an action takes, and what it settles before it acts."""

from __future__ import annotations

import argparse

from agentflow.cli_context import _by


def add_flags(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--accept-commits", metavar="SHA",
                        help="accept the commits you made in the run's work tree as yours; SHA is its HEAD, in full")
    parser.add_argument("--accept-forbidden", action="append", default=[], metavar="PATH",
                        help="with --accept-commits: also accept this forbidden file that no stop asked for; repeat "
                             "for more")


def settle(run, args: argparse.Namespace, cfg=None) -> bool:
    """Record the acceptance `args` asks for, before the action's own event; True to go on with the action. A refused
    one raises `accept.Refused`."""
    if args.accept_commits is None:
        return True
    from agentflow.accept import accept
    from agentflow.run_cli import _run_cfg  # it imports this module

    event = accept(run, cfg or _run_cfg(run, args), args.accept_commits, _by(args), args.accept_forbidden)
    print(f"accepted {len(event['commits'])} commit(s) at {event['sha'][:12]} as {event['by']}'s.")
    return True
