"""Whether a red pull request is red because its target branch is (issue #197).

When `ci` stops on failing checks, the stop says so if `origin/<target>` fails the same checks itself: a person then
knows the branch is not the whole cause. The read is best effort: an unreadable target never changes a stop.
"""

from __future__ import annotations

import subprocess
from collections.abc import Sequence
from pathlib import Path

from agentflow.ci_evidence import judge
from agentflow.forge import Check, Forge, HostError
from agentflow.guards import HARDENED


def _target_sha(worktree: Path, target: str) -> str:
    if not target or target.startswith("-"):
        return ""
    proc = subprocess.run(["git", *HARDENED, "rev-parse", "-q", "--verify", f"origin/{target}^{{commit}}"],
                          cwd=worktree, capture_output=True, text=True, encoding="utf-8", errors="replace", check=False)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def target_red_note(host: Forge, worktree: Path, target: str, checks: Sequence[Check], url: str = "") -> str:
    """A sentence naming `origin/<target>` when it fails the PR's failing checks too; "" when it does not, or when it
    cannot be read."""
    names = [c.name for c in checks if c.bucket == "fail"]
    sha = _target_sha(worktree, target)
    if not names or not sha:
        return ""
    try:
        found = host.checks_at(worktree, sha, url=url)
    except (HostError, OSError, ValueError):
        return ""
    judged = judge(found.check_runs, found.statuses, names)
    if judged.state != "failed" or not judged.failed:
        return ""
    return (f" origin/{target} (`{sha[:12]}`) fails the same checks itself: {', '.join(judged.failed)}; "
            "the red may be the target's own.")
