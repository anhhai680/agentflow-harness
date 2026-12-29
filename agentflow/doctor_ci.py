"""`doctor`'s rows that compare this machine and the pack with CI, and its row about slow gates. A row is only ever a
warning. CI files are read at the base branch through `detect`'s reader, and no command found in one is run; a tool's
version is asked of the program on the operator's PATH, never of one inside the repository."""

from __future__ import annotations

import os
import posixpath
import re
import shutil
import tempfile
from collections import Counter
from pathlib import Path

from agentflow import detect, doctor, gitops, metrics
from agentflow.ci_tools import differs, manager_pin, stated
from agentflow.config import Config
from agentflow.detect_folders import kinds, lockfiles
from agentflow.gate_select import LOCKFILES, matching
from agentflow.integrations import GITLAB_KINDS
from agentflow.state import runs_root

MAX_ROWS = 10  # steps named in the CI row, and lockfile rows
MAX_COMMAND = 80  # characters of a step's command shown in the CI row
_NUMBER = r"([0-9]+(?:\.[0-9]+){1,2})"
_ASK = {  # tool: (the programs of a gate that use it, the argument that asks its version, the answer)
    "node": (("node", "npm", "npx", "pnpm", "yarn"), "--version", rf"^v?{_NUMBER}$"),
    "python": (("python", "python3"), "--version", rf"^Python {_NUMBER}"),
    "go": (("go",), "version", rf"^go version go{_NUMBER}"),  # `go` has no `--version`
    "uv": (("uv", "uvx"), "--version", rf"^uv {_NUMBER}"),
    "pnpm": (("pnpm",), "--version", rf"^{_NUMBER}$"),
}


def _shown(text: str) -> str:
    """`text` from the repository, safe to print: no control character."""
    return "".join(c if c.isprintable() else "?" for c in text)[:200]


def _brief(command: str) -> str:
    """`command` on one line, cut to `MAX_COMMAND` characters: it stands for a step whose name doesn't identify it."""
    line = " ".join(command.split())
    return f"`{line if len(line) <= MAX_COMMAND else line[:MAX_COMMAND - 3] + '...'}`"


def _folder(cwd: str | None) -> str:
    folder = posixpath.normpath(cwd) if cwd else ""
    return "" if folder == "." else folder


def _gate_names(cfg: Config) -> list[str]:
    """The gates that run: the members of every gate set, and the vuln probe."""
    names = [name for members in cfg.gate_sets.values() for name in members] + [cfg.vuln.probe]
    return [name for name in dict.fromkeys(names) if name in cfg.gates]


def _programs(command: str, depth: int = 0) -> list[str]:
    """The programs a gate's command runs, also inside a `bash -c` script (`init` writes gates that way)."""
    try:
        commands = doctor.simple_commands(command)
    except ValueError:
        return []
    programs: list[str] = []
    for words in commands:
        programs.append(words[0])
        if words[0] in ("bash", "sh") and depth < 2:
            for flag, script in zip(words[1:], words[2:]):
                if re.fullmatch(r"-[a-z]*c", flag):
                    programs.extend(_programs(script, depth + 1))
                    break
    return programs


def _pinned(src, folder: str, manager: str) -> bool:
    """Whether a `packageManager` in `folder` or a folder above pins `manager`: the one on PATH then doesn't run. An
    absolute `folder` (`validate` refuses one) counts as pinned: no `package.json` of the repository is known to
    govern it."""
    if folder.startswith("/"):  # and `dirname("/")` is "/": climbing it would never end
        return True
    while True:
        if manager_pin(src.read(posixpath.join(folder, "package.json")), manager) is not None:
            return True
        if not folder:
            return False
        folder = posixpath.dirname(folder)


def _used(cfg: Config, src) -> dict[str, str]:
    """Each tool a gate runs, with the program to ask for its version."""
    used: dict[str, str] = {}
    for name in _gate_names(cfg):
        gate = cfg.gates[name]
        for program in _programs(gate.run):
            for tool, (programs, _, _) in _ASK.items():
                if program not in programs or (tool == "pnpm" and _pinned(src, _folder(gate.cwd), "pnpm")):
                    continue
                used.setdefault(tool, program if tool == "python" else tool)
    return used


def _local_version(tool: str, program: str, repo: Path) -> str | None:
    """The version `program` states, run in an empty temporary folder; None when it is not found outside the
    repository, fails, runs out of time or prints no version."""
    root = os.path.realpath(repo)

    def inside(path: str) -> bool:
        real = os.path.realpath(path)
        return real == root or real.startswith(root + os.sep)

    path = os.environ.get("PATH", os.defpath)
    hit = shutil.which(program, path=path)
    if hit is None or inside(hit) or inside(os.path.dirname(os.path.abspath(hit))):
        return None
    # the program may be a script that looks up its interpreter: on a PATH with nothing of the repository's
    clean = os.pathsep.join(d for d in path.split(os.pathsep) if os.path.isabs(d) and not inside(d))
    _, argument, answer = _ASK[tool]
    with tempfile.TemporaryDirectory() as empty:
        code, output = doctor.run_bounded([os.path.abspath(hit), argument], Path(empty), {**os.environ, "PATH": clean})
    found = re.search(answer, output, re.MULTILINE) if code == 0 else None
    return found.group(1) if found else None


def _version_rows(cfg: Config, src) -> list[doctor.Check]:
    workflows = {}
    for name in src.ls(detect.WORKFLOWS):
        path = f"{detect.WORKFLOWS}/{name}"
        if name.endswith((".yml", ".yaml")) and (text := src.read(path)) is not None:
            workflows[path] = text
    versions = stated(workflows, src.read)
    rows: list[doctor.Check] = []
    for tool, program in _used(cfg, src).items():
        of_tool = [v for v in versions if v.tool == tool]
        if not of_tool or (local := _local_version(tool, program, src.repo)) is None:
            continue
        if (other := differs(local, of_tool)) is not None:
            rows.append(doctor.Check(f"version:{tool}", "warn",
                                     f"{tool} {local} here, CI uses {other.version} ({_shown(other.file)})",
                                     f"use {tool} {other.version} here"))
    return rows


def _gap_rows(cfg: Config, steps: list[tuple[str, str, str]]) -> list[doctor.Check]:
    """One row for the CI steps no gate of the same folder covers: every kind the step is, a gate there is too."""
    covered: dict[str, set[str]] = {}
    for name in _gate_names(cfg):
        covered.setdefault(_folder(cfg.gates[name].cwd), set()).update(kinds(name, cfg.gates[name].run))
    gaps: dict[tuple[str, str], str] = {}  # (command, folder): the step's own name
    for name, run, folder in steps:
        found = kinds(name or " ".join(run.split()[:2]), run)
        if found and not found <= covered.get(_folder(folder), set()):
            gaps.setdefault((run, folder), name)
    if not gaps:
        return []
    named = Counter((name, folder) for (_, folder), name in gaps.items())
    shown = [_shown((name if name and named[name, folder] == 1 else _brief(run)) + (f" ({folder})" if folder else ""))
             for (run, folder), name in gaps.items()]
    more = f" and {len(gaps) - MAX_ROWS} more" if len(gaps) > MAX_ROWS else ""
    return [doctor.Check("ci checks", "warn", f"CI runs these with no gate here: {', '.join(shown[:MAX_ROWS])}{more}",
                         "add a gate for each to `gates` and a gate set")]


def _lockfile_rows(cfg: Config, src) -> list[doctor.Check]:
    """A row for each lockfile at the base branch that no frozen install reads (the vuln lane only)."""
    if "vuln" not in cfg.lanes or src.ref is None:
        return []
    gates = [cfg.gates[name] for name in cfg.gate_sets.get(LOCKFILES, []) if name in cfg.gates]
    paths = gitops.tree_paths(src.repo, src.ref) or []
    missing = [lock for lock in lockfiles(paths) if not any(matching(gate, [lock.path]) for gate in gates)]
    return [doctor.Check(f"lockfile:{_shown(lock.path)}", "warn",
                         f"no gate of `gate_sets.{LOCKFILES}` names it in `inputs`, so no frozen install checks it",
                         f"add a frozen {lock.manager} install to `gate_sets.{LOCKFILES}`")
            for lock in missing[:MAX_ROWS]]


def checks(cfg: Config, repo: Path) -> list[doctor.Check]:
    """The tool versions CI states that differ here, the CI checks with no gate, and the lockfiles with no frozen
    install. A repository that can't be read gives no row."""
    try:
        steps, src = detect.ci_steps(repo, gitlab=cfg.hosts.forge in GITLAB_KINDS)
    except (OSError, *detect.UNPARSABLE):  # the files are untrusted
        return []
    return [*_version_rows(cfg, src), *_gap_rows(cfg, steps), *_lockfile_rows(cfg, src)]


def gate_time_checks(cfg: Config, repo: Path, names: list[str]) -> list[doctor.Check]:
    """A `gate_time:<name>` warning for each gate whose median passing duration is above 70 % of its timeout (from
    this repository's runs; a gate with fewer than three passing runs, or unreadable runs, gives none)."""
    try:
        slow = metrics.slow_gates_of(cfg, runs_root(repo), names)
    except OSError:
        return []
    return [doctor.Check(f"gate_time:{row['gate']}", "warn", metrics.slow_gate_text(row),
                         f"set `gates.{row['gate']}.timeout_min` higher") for row in slow]
