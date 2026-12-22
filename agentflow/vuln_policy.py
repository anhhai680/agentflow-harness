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


@dataclass
class VulnPolicy:
    source: str = "dependabot"  # `dependabot`, or "" (no alert intake: the lane refuses `--alert`)
    min_severity: str = "low"  # alerts below it are refused at intake and not synced
    probe: str = ""  # the gate whose output must name the advisory before the patch and not after; "" refuses the lane
    sync: bool = False  # true: open alerts become Backlog cards
    dependency_files: tuple[str, ...] = DEPENDENCY_FILES  # globs counted as dependency files; the PR names changes outside them
    forbid: tuple[str, ...] = ()  # added to `vuln.ENGINE_FORBID`, never in place of it
    dependency_review: bool = False  # true: GitHub's dependency review of the pushed head must pass before CI marks the PR ready
    transitive_pin: str = "required"  # one of PIN_MODES; every value but "off" counts as "required"


def pin_mode(value: object) -> str:
    """`vuln.transitive_pin`: a bare YAML `off` (false) is the word; anything else loads as given and `validate`
    refuses what is not a mode."""
    if value is None:
        return "required"
    if value is False:
        return "off"
    return value if isinstance(value, str) else str(value)
