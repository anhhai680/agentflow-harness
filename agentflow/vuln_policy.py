"""The pack's `vuln` block: the values it takes and their defaults."""
from __future__ import annotations

from dataclasses import dataclass

VULN_SOURCES = ("dependabot", "")
SHELL_FAILURE_EXITS = (126, 127)  # the shell's "found but cannot run" and "not found": never a scanner's own answer
DEPENDENCY_FILES = (
    "**/pyproject.toml", "**/uv.lock", "**/requirements*.txt", "**/package.json", "**/pnpm-lock.yaml",
    "**/package-lock.json", "**/npm-shrinkwrap.json", "**/yarn.lock", "**/go.mod", "**/go.sum", "**/Cargo.toml",
    "**/Cargo.lock", "**/Gemfile", "**/Gemfile.lock", "**/Directory.Packages.props", "**/Directory.Build.props",
    "**/*.csproj", "**/*.fsproj", "**/*.vbproj", "**/packages.lock.json")
PIN_MODES = ("required", "off")
MAJOR_PATHS = ("by_risk", "full")
# MSBuild files can run commands in a build, so no list in a pack lets a change to one merge without a person.
MERGE_CODE_GLOBS = ("**/*.csproj", "**/*.fsproj", "**/*.vbproj", "**/*.props", "**/*.targets")
# The ways on from the two stops of the dependency review (`hitl._way_on` fills `{run}` and `{key}`).
NEW_ADVISORY_WAY_ON = (
    "The pushed head adds a dependency with an advisory at or above `vuln.min_severity`. "
    "`agentflow approve {run} {key}` accepts this head and marks the PR ready (its body names the "
    "advisories), `agentflow cancel {run}` ends the run so the dependency can be fixed by hand, or "
    "`agentflow retry {run} {key}` asks GitHub again about the same head.")
REVIEW_FAILED_WAY_ON = (
    "GitHub's dependency review could not be read for the pushed head (a 403 is a private repository "
    "without GitHub Advanced Security, or a fork; an empty or partial compare means the dependency graph "
    "has not caught up). `agentflow retry {run} {key}` asks GitHub again about the same head, "
    "`agentflow approve {run} {key}` accepts this head unchecked and marks the PR ready, or set "
    "`vuln.dependency_review: false`.")


@dataclass
class VulnPolicy:
    source: str = "dependabot"  # `dependabot`, or "" (no alert intake: the lane refuses `--alert`)
    min_severity: str = "low"  # alerts below it are refused at intake and not synced
    probe: str = ""  # the gate whose output must name the advisory before the patch and not after; "" refuses the lane
    sync: bool = False  # true: open alerts become Backlog cards
    batch: bool = True  # true: one Backlog card and one run for every open alert
    # Globs counted as dependency files; the PR names changes outside them. A patch may make such changes, but they,
    # and any MSBuild project, props or targets file (`MERGE_CODE_GLOBS`), keep `ci.auto_merge` from merging.
    dependency_files: tuple[str, ...] = DEPENDENCY_FILES
    forbid: tuple[str, ...] = ()  # added to `vuln.ENGINE_FORBID`, never in place of it
    dependency_review: bool = False  # true: GitHub's dependency review of the pushed head must pass before CI marks the PR ready
    transitive_pin: str = "required"  # one of PIN_MODES; every value but "off" counts as "required"
    major_path: str = "by_risk"  # one of MAJOR_PATHS: which major bumps need the full path


def merge_code_paths(changed: list[str], code_paths: list[str]) -> list[str]:
    """What the auto-merge door counts as a code change: the paths of `changed`, in order, that are in `code_paths`
    or match a `MERGE_CODE_GLOBS` glob in any letter case."""
    from agentflow.guards import path_matches  # guards imports config, which imports this module

    return [path for path in changed
            if path in code_paths or any(path_matches(path.lower(), glob) for glob in MERGE_CODE_GLOBS)]


def pin_mode(value: object) -> str:
    """`vuln.transitive_pin`: a bare YAML `off` (false) is the word; anything else loads as given and `validate`
    refuses what is not a mode."""
    if value is None:
        return "required"
    if value is False:
        return "off"
    return value if isinstance(value, str) else str(value)


def major_path(value: object) -> str:
    """`vuln.major_path`: unset is `by_risk`; anything else loads as its text and `validate` refuses what is not a
    path."""
    return "by_risk" if value is None else str(value)
