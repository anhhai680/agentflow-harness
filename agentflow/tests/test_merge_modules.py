"""Which engine modules may name a merge, and the flags none of them may build."""

from __future__ import annotations

import re
from pathlib import Path

from conftest import PYTHON_CONFIG

AGENTFLOW = Path(__file__).resolve().parents[1]

# The runner merges only for a lane in `ci.auto_merge` (off by default), and only through these modules: the argv
# builder, the ci step that calls it, the guarded `gh pr merge` wrapper, `doctor`'s read of the repository's
# merge-method settings, `azure_checks.py`'s pure table from `ci.merge_method` to Azure's completion strategy, and for
# GitLab `forge_gitlab.py`'s merge call, pinned to the pushed sha, with `gitlab_merge.py`'s pure rules for it.
# Nothing else in the engine, no prompt and no pack config may name a merge.
MERGE_MODULES = {
    "auto_merge.py", "azure_checks.py", "ci_lane.py", "doctor.py", "forge_github.py", "forge_gitlab.py", "gitlab_merge.py",
}


def test_nothing_in_agentflow_can_merge():
    merge = re.compile(r"""["']merge["']|pr\s+merge|--auto\b|--admin\b""")
    others = [p for p in AGENTFLOW.glob("*.py") if p.name not in MERGE_MODULES]
    for path in [*others, *AGENTFLOW.glob("prompts/*.md"), PYTHON_CONFIG]:
        assert not merge.search(path.read_text(encoding="utf-8")), path


def test_no_merge_module_builds_a_forbidden_flag():
    # `--admin`, `--auto` and `--delete-branch` are named only in `forge_github.pr_merge`, which refuses them.
    flag = re.compile(r"""["']--(admin|auto|delete-branch)["']""")
    for name in MERGE_MODULES - {"forge_github.py"}:
        assert not flag.search((AGENTFLOW / name).read_text(encoding="utf-8")), name
