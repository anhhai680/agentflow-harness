"""Which engine modules may name a merge, and the flags none of them may build. The rules read no file."""

from __future__ import annotations

import re
from collections.abc import Mapping

# The runner merges only for a lane in `ci.auto_merge` (off by default), and only through these modules: the argv
# builder, the ci step that calls it, the guarded `gh pr merge` wrapper, `doctor`'s read of the repository's
# merge-method settings, `azure_checks.py`'s pure table from `ci.merge_method` to Azure's completion strategy, and for
# GitLab `forge_gitlab.py`'s merge call, pinned to the pushed sha, with `gitlab_merge.py`'s pure rules for it.
# Nothing else in the engine, no prompt and no pack config may name a merge.
MERGE_MODULES = {
    "auto_merge.py", "azure_checks.py", "ci_lane.py", "doctor.py", "forge_github.py", "forge_gitlab.py", "gitlab_merge.py",
}

_MERGE = re.compile(r"""["']merge["']|pr\s+merge|--auto\b|--admin\b""")
# `--admin`, `--auto` and `--delete-branch` are named only in `forge_github.pr_merge`, which refuses them.
_FLAG = re.compile(r"""["']--(admin|auto|delete-branch)["']""")


def _line(text: str, match: re.Match[str]) -> int:
    return text.count("\n", 0, match.start()) + 1


def merge_hits(files: Mapping[str, str]) -> list[str]:
    """`files` maps a path relative to the repository to its text."""
    allowed = {f"agentflow/{name}" for name in MERGE_MODULES}
    modules = ", ".join(sorted(MERGE_MODULES))
    return [
        f"{path}:{_line(text, match)}: names a merge ({match[0]}). Only {modules} may (CLAUDE.md, \"Engine "
        "architecture\"): the `ci` step merges, through forge.for_repo(...).merge. For another meaning of the word, "
        "use a keyword (`dict(merge=...)`) or reword it."
        for path, text in files.items() if path not in allowed
        for match in _MERGE.finditer(text)
    ]


def flag_hits(files: Mapping[str, str]) -> list[str]:
    """The forbidden flags in the merge modules, and each listed module that `files` doesn't hold."""
    hits = []
    for name in sorted(MERGE_MODULES):
        path = f"agentflow/{name}"
        if path not in files:
            hits.append(f"{path}: is on MERGE_MODULES, but there is no such file. Take it off the list in "
                        "agentflow/tests/merge_word_scan.py.")
        elif name != "forge_github.py":
            hits += [f"{path}:{_line(files[path], match)}: builds the flag {match[0]}. No module may; "
                     "forge_github.pr_merge names it only to refuse it: remove it."
                     for match in _FLAG.finditer(files[path])]
    return hits
