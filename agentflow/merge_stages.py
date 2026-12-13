"""Reading the index stages of a merge in progress, to tell what kind of conflict a path had (issue #196).

A path with unresolved entries (stages 1, 2 and 3) keeps them until someone runs `git add` on it, however the work
tree copy looks. A person who settled a file and stopped before `git add` leaves a markerless file with stages, which
is the same picture as a binary conflict. The stages tell them apart: only a text conflict is one a three-way text
merge of the stages reports.
"""

from __future__ import annotations

import subprocess
import tempfile
from pathlib import Path

from agentflow.guards import HARDENED


def _stage_blob(worktree: Path, stage: int, path: str) -> bytes | None:
    found = subprocess.run(["git", *HARDENED, "rev-parse", "--verify", "--quiet", f":{stage}:{path}"], cwd=worktree,
                           capture_output=True, text=True, encoding="utf-8", check=False)
    if found.returncode != 0:
        return None
    read = subprocess.run(["git", *HARDENED, "cat-file", "blob", found.stdout.strip()], cwd=worktree,
                          capture_output=True, check=False)
    return read.stdout if read.returncode == 0 else None


def had_text_conflict(worktree: Path, path: str) -> bool:
    """Whether the merge in progress left `path` unmerged because both sides changed its text, so git wrote conflict
    markers into it: the index holds the branch's (stage 2) and the target's (stage 3) version, and a three-way text
    merge of the stages (an absent base, as when both sides added the file, is empty) conflicts. A binary file, a
    side that deleted it, or a path with only a mode change never had markers, so a work-tree copy without markers
    says nothing about it. False when unsure."""
    worktree = Path(worktree)
    ours, theirs = _stage_blob(worktree, 2, path), _stage_blob(worktree, 3, path)
    if ours is None or theirs is None:
        return False
    base = _stage_blob(worktree, 1, path) or b""
    with tempfile.TemporaryDirectory(prefix="agentflow-merge-") as tmp:
        files = []
        for name, data in (("ours", ours), ("base", base), ("theirs", theirs)):  # the order `git merge-file` takes
            file = Path(tmp) / name
            file.write_bytes(data)
            files.append(str(file))
        proc = subprocess.run(["git", *HARDENED, "merge-file", "-p", *files], cwd=worktree, capture_output=True,
                              check=False)
    return 1 <= proc.returncode <= 127  # the number of conflicts; a binary file is an error (255), a clean merge 0
