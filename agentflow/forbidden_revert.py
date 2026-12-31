"""Putting a step's forbidden change back: the paths to restore, the copy kept of the change (for
`autonomy.Resolver._revert`), and the baseline the step is checked against afterwards (`step_output_lane._baseline`)."""

from __future__ import annotations

import os
import subprocess
import tempfile
from pathlib import Path

from agentflow.gitops import GitError, shelf_ref, shelve
from agentflow.guards import HARDENED, changed_paths
from agentflow.park import named_paths


def paths_to_put_back(worktree: Path, violations: list[dict], tree: str, sha: str) -> list[str] | None:
    """The paths to restore for a trip's `forbidden_path` violations, or None when one of them names no file: it carries
    no `paths` and its `detail` is no path that differs between `sha` and `tree` (the work tree as it is now). Such a
    detail is a message (a refused commit, in an older log), which is never used as a path."""
    changed = set(changed_paths(worktree, f"{sha}^{{tree}}", tree))
    found: list[str] = []
    for violation in violations:
        if not violation.get("paths") and str(violation.get("detail")) not in changed:
            return None
        found.extend(named_paths(violation))
    return list(dict.fromkeys(found))


def keep_change(worktree: Path, run_id: str, key: str, tree: str, seq: int) -> str | None:
    """Keep `tree` in a shelf ref of its own before paths are restored, and return the ref; None when git cannot, and
    then nothing may be restored. `seq` (the last event's) makes the ref unique: the attempt count restarts once a
    human acts."""
    try:
        ref = shelf_ref(run_id, f"{key}/revert-{seq}")
        shelve(worktree, tree, ref, f"Forbidden change of {key}, before it was put back")
    except (GitError, ValueError, OSError):
        return None
    return ref


def baseline_after_reverts(worktree: Path, tree: str, since: list[dict], key: str, after: int) -> str:
    """`tree` (a step's start tree) with each path the runner put back for `key` after event `after` set to what it was
    put back to, so the restore is no change of the step's. Every other path stays as it was. When git cannot tell, the
    tree stays unchanged: the guard then names the paths again and a human looks."""
    for event in since:
        if (event["type"] == "forbidden_reverted" and event.get("key") == key and event["seq"] > after
                and event.get("at")):
            try:
                tree = _with_paths(worktree, tree, event["paths"], event["at"])
            except subprocess.CalledProcessError:
                continue
    return tree


def _with_paths(worktree: Path, tree: str, paths: list[str], sha: str) -> str:
    """The tree `tree` with `paths` as `sha` has them (absent where `sha` lacks them); the real index is untouched."""
    with tempfile.TemporaryDirectory(prefix="agentflow-index-") as tmp:
        env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}

        def git(*args: str) -> bytes:
            return subprocess.run(["git", *HARDENED, "--literal-pathspecs", *args], cwd=worktree, env=env,
                                  capture_output=True, check=True).stdout

        git("read-tree", tree)
        for path in paths:
            listed = git("ls-tree", "-r", "-z", sha, "--", path)
            git("update-index", "--force-remove", "--", path)
            for entry in filter(None, listed.split(b"\0")):
                meta, name = entry.split(b"\t", 1)
                mode, _, blob = meta.decode().split()
                git("update-index", "--add", "--replace", "--cacheinfo", f"{mode},{blob},{os.fsdecode(name)}")
        return git("write-tree").decode().strip()
