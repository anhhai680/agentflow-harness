"""The `validate` issues of this repository's pack and backlog that the branch under test added (issue 345).

A run may not edit `backlog.yml` or `.agentflow/**`, so a problem its branch inherited from `main` must not fail
it: the tree's issues are compared with those of the `main` commit the branch last took in, both judged by the
branch's own engine. On `main` itself, and when no such commit is found, every issue counts.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from collections import Counter
from pathlib import Path

from agentflow.config import ConfigError, Issue, load_config
from agentflow.config_validate import validate

MAIN = "main"
_POSITION = re.compile(r"items\[\d+\]")  # an item's place in `backlog.yml` moves when another is added above it


def added_issues(repo: Path) -> list[Issue]:
    """The issues of the pack in the work tree at `repo`, minus those its base already has."""
    repo = Path(repo)
    found = _issues(repo)
    if not found:
        return []
    inherited: Counter = Counter()
    for base in _bases(repo):
        inherited |= _base_issues(repo, base)  # the most any one base has of each
    added = []
    for issue in found:
        key = _key(issue, repo)
        if inherited[key] > 0:
            inherited[key] -= 1
        else:
            added.append(issue)
    return added


def _git(repo: Path, *args: str) -> str:
    """git's output, or "" when it fails (a missing ref, no common commit)."""
    proc = subprocess.run(["git", *args], cwd=repo, capture_output=True, text=True, encoding="utf-8", check=False)
    return proc.stdout.strip() if proc.returncode == 0 else ""


def _bases(repo: Path) -> list[str]:
    """The newest commit of `main` (on origin or here: a run can be cut from an unpushed one) that HEAD holds, and
    while a merge is in progress the commit being merged. Empty on `main`, or when neither ref shares a commit."""
    if _git(repo, "symbolic-ref", "-q", "--short", "HEAD") == MAIN:
        return []
    refs = [ref for ref in (f"refs/remotes/origin/{MAIN}", f"refs/heads/{MAIN}")
            if _git(repo, "rev-parse", "-q", "--verify", ref)]
    bases = _git(repo, "merge-base", "--all", "HEAD", *refs).split() if refs else []
    merging = _git(repo, "rev-parse", "-q", "--verify", "MERGE_HEAD")
    return [*bases, merging] if bases and merging else bases


def _issues(root: Path) -> list[Issue]:
    try:
        return validate(load_config(root / ".agentflow" / "config.yaml"), root)
    except ConfigError as exc:  # a pack that does not load is one issue, inherited like any other
        return [Issue("error", exc.path, exc.message)]


def _base_issues(repo: Path, sha: str) -> Counter:
    """The issues of commit `sha`, checked out in a throwaway work tree (no hook of the repository runs for it)."""
    with tempfile.TemporaryDirectory() as tmp:
        tree = Path(tmp).resolve() / "base"
        subprocess.run(["git", "-c", f"core.hooksPath={os.devnull}", "worktree", "add", "-q", "--detach", str(tree), sha],
                       cwd=repo, check=True, capture_output=True)
        try:
            return Counter(_key(issue, tree) for issue in _issues(tree))
        finally:
            subprocess.run(["git", "worktree", "remove", "--force", str(tree)], cwd=repo, check=True,
                           capture_output=True)


def _key(issue: Issue, root: Path) -> tuple[str, str, str]:
    message = issue.message
    for spelling in (str(root.resolve()), str(root)):
        message = message.replace(spelling, "<repo>")
    return issue.level, _POSITION.sub("items[]", issue.path), _POSITION.sub("items[]", message)
