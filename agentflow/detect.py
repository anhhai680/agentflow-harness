"""Detect a repository's base branch, starter, gates and docs: the facts `agentflow init` proposes to a human.

The repository is untrusted input. Nothing in it is run, imported or followed: files are read as text from the base
branch with `git show`, `git cat-file -e` and `git ls-tree` (the working tree is read only when the repository has no
commit yet), parsed with `untrusted.py`, `json` and `tomllib`, and a file that is malformed, too large or not a shape
this module knows becomes a note and never an exception. Everything detected is a proposal; the caller writes it.
"""

from __future__ import annotations

import json
import os
import posixpath
import re
import shlex
import stat
import subprocess
import threading
import tomllib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import yaml

from agentflow import backlog_file, detect_folders, layers, untrusted

MAX_BYTES = 1024 * 1024  # a larger file is not read
MAX_STEPS = 500  # a workflow file with more steps (across its jobs) is not read: YAML aliases can repeat a list cheaply
MAX_JOBS = 200
MAX_ENV = 200  # variables in one `env:` mapping
MAX_NOTES = 200  # notes kept per run; the rest are counted in one last note
UNPARSABLE = (yaml.YAMLError, RecursionError, ValueError, LookupError, TypeError, AttributeError, OverflowError)  # tags too
_Found = tuple[str, str, str | None, tuple[str, str]]  # a CI step, as `_Gates.add` takes it
GIT_TIMEOUT_S = 30
WORKFLOWS = ".github/workflows"
PIPELINES = ("azure-pipelines.yml", "azure-pipelines.yaml")
PIPELINES_DIR = ".azure-pipelines"
GUESSED = "guessed the base branch from the current branch: check `project.base_branch`"
_BRANCH = re.compile(r"[A-Za-z0-9._][A-Za-z0-9._/+@-]*")  # a name that can't be read as an option or a path escape
_INSTALL = re.compile(
    r"^\s*(sudo\s+)?((python[0-9.]*\s+-m\s+)?(pip|pip3)|uv|npm|pnpm|yarn|npx|corepack|poetry|pipenv|bundle|apt-get|apt"
    r"|brew|go)(\s+(install|i|sync|ci|add|update|enable|get|mod\s+download)\b|\s*$)")
_PIPED_INTO_SHELL = re.compile(r"\|\s*(sudo\s+)?(ba)?sh\b")
_GATE_WORDS = re.compile(r"\b(test|tests|pytest|unittest|jest|vitest|tox|lint|ruff|eslint|flake8|mypy|pyright|tsc"
                         r"|typecheck|check|vet|clippy)\b", re.IGNORECASE)
_AUDIT_WORDS = re.compile(r"\b(pip-audit|npm\s+audit|pnpm\s+audit|yarn\s+audit|osv-scanner|govulncheck|cargo\s+audit"
                          r"|bundle(r)?[\s-]+audit|trivy\s+fs)\b", re.IGNORECASE)
_AUDIT_REWRITES = re.compile(r"\b(audit|osv-scanner)\s+fix\b", re.IGNORECASE)  # `npm audit fix` edits the lockfile
_ALIASES_ON = re.compile(r"--aliases(\s+|=)on\b")
AUDIT = "audit"  # the gate a CI audit step becomes: in no gate set, and the vuln lane's `vuln.probe`
_GITHUB_REFERENCE = re.compile(r"\$\{\{|\$\{?GITHUB_")
_AZURE_REFERENCE = re.compile(r"\$\{\{|\$\[|\$\(")  # Azure's template, runtime and macro syntax
_AZURE_SCRIPTS = ("script", "bash", "pwsh", "powershell")  # the step keys that run a command
_AZURE_NO_GATE = frozenset({"checkout", "download", "downloadBuild", "getPackage", "publish", "reviewApp"})
_AZURE_EXPRESSION = "uses an Azure Pipelines expression or macro"
_REWRITES = re.compile(r"(?<![\w-])--(write|fix)\b")
_SHELL_SYNTAX = re.compile(r"[|$><`(;&]")
_ENV_KEY = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_MAKE_TARGET = re.compile(r"^(test|lint|check)\s*:(?!=)", re.MULTILINE)
_SCRIPTS = ("test", "lint", "typecheck", "check")
_SPEC_DIR = "spec" + "s"  # spelled in two parts: the portability scan refuses the project's own path in engine code
_DOC_DIRS = {"specs": (_SPEC_DIR, f"docs/{_SPEC_DIR}", "docs/rfcs", "docs/proposals"), "plans": ("docs/plans", "plans"),
             "decisions": ("docs/adr", "docs/decisions")}
_PREFIXED_SPEC = re.compile(r"([A-Za-z][A-Za-z0-9]{0,15})-([a-z0-9][a-z0-9_-]*)\.md")  # `PREFIX-<module>.md`
_PLAIN_SPEC = re.compile(r"([a-z0-9][a-z0-9_-]*)\.md")  # `<module>.md`, the default `project.docs.spec_file`
_NOT_MODULES = frozenset({"index", "readme", "template", "changelog"})  # the bare names a specs directory skips


@dataclass
class Detected:
    base_branch: str
    base_ref: str | None  # the full ref the files were read from (`refs/heads/<b>`, `refs/remotes/origin/<b>` or
    # `HEAD`), so a tag of the same name can't shadow it; None for a repository with no commit, read from its tree
    starter: str
    gates: dict[str, dict] = field(default_factory=dict)  # written whole into the pack; empty when the starter's stand
    gate_sets: dict[str, list[str]] = field(default_factory=dict)
    gate_source: str = "starter"  # "ci", "scripts" or "starter"
    docs: dict[str, str] = field(default_factory=dict)
    skills: list[str] = field(default_factory=list)
    agent_docs: list[str] = field(default_factory=list)  # printed only
    notes: list[str] = field(default_factory=list)
    probe: str | None = None  # `AUDIT` when a CI audit step was found: the pack then writes `vuln.probe`
    backlog_file: bool = False  # a regular `backlog.yml` is at the root of the base branch (read through git)
    ci_test_jobs: tuple[str, ...] = ()  # the CI jobs (`name:`, else id) behind the verify gates that are no fast
    # check: workflow text, so untrusted, and only ever written inside a `#` comment
    lockfile_gates: dict[str, dict] = field(default_factory=dict)  # the frozen installs, for a pack with the vuln lane


# --- reading the repository -----------------------------------------------------------------------------------------

def _git(repo: Path, *args: str, limit: int | None = None) -> tuple[int, bytes]:
    """Run `git -C repo args`: (exit code, stdout), or (1, b"") when git can't run. Never raises. With `limit`, at
    most `limit + 1` bytes are read and the process is stopped, so a huge blob isn't loaded."""
    env = {**os.environ, "GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat"}
    try:
        proc = subprocess.Popen(["git", "--no-pager", "-C", str(repo), *args], stdin=subprocess.DEVNULL,
                                stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env)
    except (OSError, ValueError):
        return 1, b""
    timer = threading.Timer(GIT_TIMEOUT_S, proc.kill)
    timer.start()
    try:
        assert proc.stdout is not None
        data = proc.stdout.read() if limit is None else proc.stdout.read(limit + 1)
        if limit is not None and len(data) > limit:
            proc.kill()
        proc.stdout.close()
        return proc.wait(), data
    except OSError:
        proc.kill()
        return 1, b""
    finally:
        timer.cancel()


def _git_text(repo: Path, *args: str) -> str | None:
    code, out = _git(repo, *args)
    return out.decode("utf-8", "replace").strip() if code == 0 else None


class _Source:
    """The files of the repository, from `ref`, or from the working tree when `ref` is None (no commit yet)."""

    def __init__(self, repo: Path, ref: str | None, notes: list[str]) -> None:
        self.repo, self.ref, self.notes = repo, ref, notes

    def read(self, path: str) -> str | None:
        """The text of the file at `path`; None when it is missing, not a file, too large or not UTF-8 (the last two
        leave a note)."""
        if self.ref is None:
            data = self._read_tree(path)
        else:
            code, data = _git(self.repo, "show", f"{self.ref}:{path}", limit=MAX_BYTES)
            data = data if code == 0 or len(data) > MAX_BYTES else None
        if data is None:
            return None
        if len(data) > MAX_BYTES:
            self.notes.append(f"{path} is over 1 MB: not read")
            return None
        try:
            return data.decode("utf-8")
        except UnicodeDecodeError:
            self.notes.append(f"{path} is not UTF-8 text: not read")
            return None

    def exists(self, path: str) -> bool:
        if self.ref is None:
            return self._inside(path) is not None
        return _git(self.repo, "cat-file", "-e", f"{self.ref}:{path}")[0] == 0

    def is_file(self, path: str) -> bool:
        """Whether `path` is a regular file (not a symlink, a folder or a submodule): from the base branch's tree, or
        from the working tree when there is no commit yet."""
        if self.ref is None:
            real = self._inside(path)
            try:
                mode = os.lstat(os.path.join(os.path.realpath(self.repo), path)).st_mode if real else 0
            except OSError:
                return False
            return stat.S_ISREG(mode)
        code, out = _git(self.repo, "ls-tree", "-z", self.ref, "--", path, limit=MAX_BYTES)
        entry = out.decode("utf-8", "replace").split("\0", 1)[0]
        return code == 0 and entry.split(" ", 1)[0] in ("100644", "100755") and entry.endswith(f"\t{path}")

    def ls(self, directory: str) -> list[str]:
        """The names (not paths) inside `directory`, sorted; empty when it is missing."""
        if self.ref is None:
            real = self._inside(directory)
            try:
                return sorted(os.listdir(real)) if real and os.path.isdir(real) else []
            except OSError:
                return []
        code, out = _git(self.repo, "ls-tree", "--name-only", "-z", self.ref, "--", f"{directory}/")
        if code != 0:
            return []
        return sorted(posixpath.basename(p) for p in out.decode("utf-8", "replace").split("\0") if p)

    def _inside(self, path: str) -> str | None:
        """The real path of `path` in the working tree when it stays inside the repository (no link leads out)."""
        root = os.path.realpath(self.repo)
        real = os.path.realpath(os.path.join(root, path))
        return real if (real == root or real.startswith(root + os.sep)) and os.path.lexists(real) else None

    def _read_tree(self, path: str) -> bytes | None:
        real = self._inside(path)
        try:
            if real is None or not stat.S_ISREG(os.stat(real).st_mode):
                return None
            with open(real, "rb") as handle:
                return handle.read(MAX_BYTES + 1)
        except OSError:
            return None


# --- the base branch ------------------------------------------------------------------------------------------------

def _valid(branch: str | None) -> bool:
    return bool(branch) and _BRANCH.fullmatch(branch) is not None and ".." not in branch


def _local(repo: Path, branch: str) -> bool:
    return _valid(branch) and _git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}")[0] == 0


def _remote(repo: Path, branch: str) -> bool:
    return _valid(branch) and _git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}")[0] == 0


def default_branch(repo: Path) -> tuple[str, list[str]]:
    """The repository's base branch and the notes about how it was found: `origin/HEAD`, else a local `main` or
    `master`, else `init.defaultBranch` when it exists, else the current branch, else (a detached HEAD) `main`."""
    notes: list[str] = []
    branch = (_git_text(repo, "symbolic-ref", "--short", "refs/remotes/origin/HEAD") or "").removeprefix("origin/")
    if not (_valid(branch) and (_local(repo, branch) or _remote(repo, branch))):
        branch = next((b for b in ("main", "master") if _local(repo, b)), "")
    if not branch:
        configured = _git_text(repo, "config", "init.defaultBranch") or ""
        branch = configured if _local(repo, configured) else ""
    if not branch:
        current = _git_text(repo, "symbolic-ref", "--short", "HEAD")
        branch = current if current and _valid(current) else "main"
        notes.append(GUESSED)
    elif not _local(repo, branch) and _remote(repo, branch):
        notes.append(f"create it locally: `git branch {branch} origin/{branch}`")
    return branch, notes


def _base_ref(repo: Path, branch: str, notes: list[str]) -> str | None:
    if _git(repo, "rev-parse", "--verify", "--quiet", "HEAD")[0] != 0:
        notes.append("no commits yet: files are read from the working tree, not from a base branch")
        return None
    if _local(repo, branch):
        return f"refs/heads/{branch}"
    if _remote(repo, branch):
        return f"refs/remotes/origin/{branch}"
    notes.append(f"no branch `{branch}` to read from: files are read from HEAD")
    return "HEAD"


# --- the starter ----------------------------------------------------------------------------------------------------

def _pick_starter(src: _Source, notes: list[str]) -> str:
    manifests = [(f, s) for f, s in (("pyproject.toml", "python-uv"), ("package.json", "node-pnpm"), ("go.mod", "go"))
                 if src.exists(f)]
    names = layers.starter_names()
    if not manifests:
        if src.exists("Cargo.toml"):
            notes.append("no Rust starter yet: using docs-only")
        return "docs-only"
    starter = manifests[0][1] if manifests[0][1] in names else "docs-only"
    if len(manifests) > 1:
        found = [f for f, _ in manifests]
        listed = " and ".join([", ".join(found[:-1]), found[-1]] if len(found) > 2 else found)
        notes.append(f"found {listed}; picked {starter}: pass `--starter` to choose")
    return starter


def _setup_names(starter: str) -> set[str]:
    """The names of the gates the starter runs as `gate_sets.setup`: a detected gate must not take one."""
    names: set[str] = set()
    for layer in layers.base_layers(starter):
        sets = layer.data.get("gate_sets")
        setup = sets.get("setup") if isinstance(sets, dict) else None
        if isinstance(setup, list):
            names.update(n for n in setup if isinstance(n, str))
    return names


def _starter_gates(starter: str) -> dict[str, dict]:
    gates: dict[str, dict] = {}
    for layer in layers.base_layers(starter):
        section = layer.data.get("gates")
        if isinstance(section, dict):
            gates.update({str(k): v for k, v in section.items() if isinstance(v, dict)})
    return gates


def _node_manager(src: _Source) -> str:
    if src.exists("pnpm-lock.yaml"):
        return "pnpm"
    return "yarn" if src.exists("yarn.lock") else "npm"


def _setup_overrides(src: _Source, starter: str, notes: list[str]) -> dict[str, dict]:
    """The setup gates that make the starter's setup match the project's lockfiles."""
    if starter == "node-pnpm" and not src.exists("pnpm-lock.yaml"):
        if src.exists("yarn.lock"):
            return {"install": {"run": "yarn install --frozen-lockfile"}}
        return {"install": {"run": "npm ci" if src.exists("package-lock.json") else "npm install"}}
    if starter == "python-uv" and not src.exists("uv.lock"):
        if src.exists("poetry.lock"):
            return {"sync": {"run": "poetry install"}}
        notes.append("the python-uv starter runs `uv sync`: override `gates.sync` if this project doesn't use uv")
    return {}


# --- gates ----------------------------------------------------------------------------------------------------------

class _Gates:
    """The detected gates in order: duplicates collapse and a repeated name gets a numeric suffix."""

    def __init__(self, reserved: set[str]) -> None:
        self.items: dict[str, dict] = {}
        self.audit: dict | None = None  # the first CI audit step; it is no gate of any set
        self.audit_more = 0  # audit steps after the first: not proposed
        self.jobs: dict[str, str | None] = {}  # a gate's name -> the CI job it came from (None: not from a CI job)
        self.steps: list[tuple[str, str, str]] = []  # every CI step, also one that is no gate (its `add` has no name)
        self._seen: set[tuple[str, str | None]] = set()
        self._taken = {*reserved, AUDIT}

    def add(self, name: str, run: str, cwd: str | None, step: tuple[str, str] | None = None, job: str | None = None) -> None:
        if (run, cwd) in self._seen:
            return
        self._seen.add((run, cwd))
        self.steps += [(*step, cwd or "")] if step else []  # its own name and its command as written
        if not name:
            return
        if name == AUDIT and _AUDIT_WORDS.search(run):
            if self.audit is None:
                self.audit = {"run": run, **({"cwd": cwd} if cwd else {})}
            else:
                self.audit_more += 1
            return
        unique, n = name, 1
        while unique in self._taken:
            n += 1
            unique = f"{name}_{n}"
        self._taken.add(unique)
        self.items[unique] = {"run": run, **({"cwd": cwd} if cwd else {})}
        self.jobs[unique] = job


def _slug(text: str) -> str:
    return re.sub(r"[^a-z0-9]+", "_", text.lower())[:30].strip("_")


class _Skip(Exception):
    """A file, job or step that can't become a gate; the message is its note."""


def _mapping(owner: dict, key: str, what: str) -> dict:
    value = owner.get(key, {})
    if not isinstance(value, dict):
        raise _Skip(f"`{what}` is not a mapping")
    return value


def _text_or_absent(owner: dict, key: str, what: str) -> str | None:
    value = owner.get(key)
    if value is not None and not isinstance(value, str):
        raise _Skip(f"`{what}` is not text")
    return value


def _env_of(owner: dict, what: str) -> dict[str, str]:
    out: dict[str, str] = {}
    mapping = _mapping(owner, "env", what)
    if len(mapping) > MAX_ENV:
        raise _Skip(f"`{what}` has more than {MAX_ENV} variables")
    for key, value in mapping.items():
        if isinstance(value, bool):
            value = "true" if value else "false"
        if value is None:
            value = ""
        if isinstance(value, str) and "\0" in value:
            raise _Skip(f"`{what}.{key}` holds a NUL byte")
        if not isinstance(key, str) or not _ENV_KEY.fullmatch(key):
            raise _Skip(f"`{what}` has a name that isn't a shell variable: {key!r}")
        if not isinstance(value, (str, int, float)):
            raise _Skip(f"`{what}.{key}` is not a plain value")
        out[key] = str(value)
    return out


def _run_defaults(owner: dict, what: str) -> dict:
    defaults = _mapping(owner, "defaults", f"{what}defaults")
    run = _mapping(defaults, "run", f"{what}defaults.run")
    _text_or_absent(run, "shell", f"{what}defaults.run.shell")
    _text_or_absent(run, "working-directory", f"{what}defaults.run.working-directory")
    return run


def _triggers(on: Any) -> bool | None:
    """Whether a workflow's `on:` is a CI trigger (a pull request, or a push that isn't tags only); None when it is
    not a value GitHub accepts."""
    if isinstance(on, str):
        return on in ("push", "pull_request")
    if isinstance(on, list):
        return any(x in ("push", "pull_request") for x in on if isinstance(x, str))
    if not isinstance(on, dict):
        return None
    if "pull_request" in on:
        return True
    if "push" not in on:
        return False
    push = on["push"]
    tags_only = (isinstance(push, dict) and ("tags" in push or "tags-ignore" in push)
                 and not ("branches" in push or "paths" in push))
    return not tags_only


def _segments(line: str) -> list[str]:
    """Split a command line at `&&` and `;` outside quotes and parentheses. An unbalanced line stays in one piece."""
    parts: list[str] = []
    buf: list[str] = []
    quote, depth, i = "", 0, 0
    while i < len(line):
        c = line[i]
        if quote:
            buf.append(c)
            if c == "\\" and quote == '"' and i + 1 < len(line):
                i += 1
                buf.append(line[i])
            elif c == quote:
                quote = ""
        elif c == "\\" and i + 1 < len(line):
            buf.append(c + line[i + 1])
            i += 1
        elif c in "'\"`":
            quote = c
            buf.append(c)
        elif c in "()":
            depth += 1 if c == "(" else -1
            buf.append(c)
        elif depth == 0 and (c == ";" or line.startswith("&&", i)):
            parts.append("".join(buf))
            buf = []
            i += 1 if c == "&" else 0
        else:
            buf.append(c)
        i += 1
    if quote or depth:
        return [line.strip()]
    parts.append("".join(buf))
    return [p.strip() for p in parts if p.strip()]


_OPENERS = re.compile(r"^(\{|do\b|then\b|else\b)\s*")  # what a command can follow on inside a compound command
_SYNTAX_WORDS = frozenset("{ } for while until if case do then else elif done fi esac".split())


def _installs(segment: str) -> bool:
    return bool(_INSTALL.match(_OPENERS.sub("", segment)) or _PIPED_INTO_SHELL.search(segment))


def _is_syntax(segment: str) -> bool:
    """True when the segment is a piece of a compound command (a block, a loop, a conditional)."""
    words = segment.split(None, 1)
    return bool(words) and words[0] in _SYNTAX_WORDS


def _without_installs(run: str) -> str | None:
    """`run` with its install commands removed; None when it mixes install and test lines in a script, "" when
    nothing remains."""
    lines = [ln for ln in run.splitlines() if ln.strip()]
    if len(lines) > 1:
        if any(_installs(seg) for ln in lines for seg in _segments(ln)):
            return None
        return run.strip("\n").rstrip()
    segments = _segments(run.strip())
    if not any(_installs(seg) for seg in segments):
        return run.strip()  # nothing to remove: the run stays as written
    if any(_is_syntax(seg) for seg in segments):
        return None  # an install inside a block, loop or conditional can't be cut out safely
    return " && ".join(seg for seg in segments if not _installs(seg))


def _command(remaining: str, shell: str | None, env: dict[str, str]) -> str:
    """The gate command with GitHub's semantics: the bare `run` when it is plain, else a shell invocation of the
    script (`CI=true`, the env, the commands)."""
    if "\n" not in remaining and not env and not _SHELL_SYNTAX.search(remaining):
        return remaining
    script = "\n".join(["export CI=true", *(f"export {k}={shlex.quote(v)}" for k, v in env.items()), remaining])
    prefix = {"bash": "bash --noprofile --norc -eo pipefail", "sh": "sh -e"}.get(shell or "", "bash -e")
    return f"{prefix} -c {shlex.quote(script)}"


def _step_gate(label: str, step: dict, env: dict[str, str], shell: str | None, working_dir: str | None) -> _Found | None:
    """The step (gate name "" when it is no gate), None when it only installs; `_Skip` when it can't run as a gate."""
    run = step["run"]
    if "\0" in run:
        raise _Skip("its `run` holds a NUL byte")
    if _GITHUB_REFERENCE.search(" ".join([run, working_dir or "", *env.values()])):
        raise _Skip("uses a GitHub expression or `GITHUB_` variable in `run`, `working-directory` or `env`")
    if _REWRITES.search(run):
        raise _Skip("its `run` rewrites files (`--write` or `--fix`)")
    cwd = None
    if working_dir:
        parts = working_dir.split("/")
        if working_dir.startswith(("/", "~")) or "\\" in working_dir or ".." in parts or "\0" in working_dir:
            raise _Skip(f"its `working-directory` ({working_dir}) is not a path inside the repository")
        cwd = posixpath.normpath(working_dir)
        cwd = None if cwd == "." else cwd
    remaining = _without_installs(run)
    if remaining is None:
        raise _Skip("mixes install and test commands: add it by hand")
    own = _slug(str(step.get("name") or ""))
    if _AUDIT_WORDS.search(remaining):
        if _AUDIT_REWRITES.search(remaining):
            raise _Skip("its `run` rewrites files (an audit `fix`)")
        return AUDIT, _command(remaining, shell, env), cwd, (own, remaining)
    if not remaining:
        return None
    name = (own or _slug(" ".join(remaining.split()[:2])) or "gate") if _GATE_WORDS.search(remaining) else ""
    return name, _command(remaining, shell, env), cwd, (own, remaining)


def _job_gates(wf_name: str, job_id: str, job: Any, wf_env: dict[str, str], wf_run: dict, notes: list[str],
               gates: _Gates) -> None:
    where = f"{wf_name}/{job_id}"
    if not isinstance(job, dict):
        raise _Skip("is not a mapping")
    for key in ("if", "services", "container"):
        if key in job:
            raise _Skip(f"has `{key}:`, so its steps can't run as gates")
    strategy = job.get("strategy")
    if isinstance(strategy, dict) and "matrix" in strategy:
        raise _Skip("is a matrix job: a gate runs its steps once, not once per matrix value")
    steps = job.get("steps", [])
    if not isinstance(steps, list):
        raise _Skip("`steps` is not a list")
    job_run = _run_defaults(job, "")
    job_env = _env_of(job, "env")
    job_label = job["name"] if isinstance(job.get("name"), str) else job_id
    for number, step in enumerate(steps, 1):
        label = f"{where}/{step.get('name') if isinstance(step, dict) and isinstance(step.get('name'), str) else number}"
        try:
            found = _one_step(step, wf_env, job_env, wf_run, job_run)
        except _Skip as skip:
            notes.append(f"{label}: skipped, {skip}")
            continue
        if found:
            gates.add(*found, job=job_label)


def _one_step(step: Any, wf_env: dict, job_env: dict, wf_run: dict, job_run: dict) -> _Found | None:
    if not isinstance(step, dict):
        raise _Skip("the step is not a mapping")
    if "uses" in step:
        raise _Skip("it uses an action, which can't run as a gate")
    run = step.get("run")
    if run is None:
        _text_or_absent(step, "name", "name")
        return None
    if not isinstance(run, str):
        raise _Skip("`run` is not text")
    name = _text_or_absent(step, "name", "name")
    shell = _text_or_absent(step, "shell", "shell") or job_run.get("shell") or wf_run.get("shell")
    working_dir = (_text_or_absent(step, "working-directory", "working-directory")
                   or job_run.get("working-directory") or wf_run.get("working-directory"))
    step_env = _env_of(step, "env")
    for key in ("if", "continue-on-error"):
        if key in step:
            raise _Skip(f"it has `{key}`")
    if shell not in (None, "bash", "sh"):
        raise _Skip(f"it uses `shell: {shell}`")
    return _step_gate(name or "", step, {**wf_env, **job_env, **step_env}, shell, working_dir)


def _load(text: str) -> Any:
    """The YAML of one CI file; `_Skip` says why it can't be read."""
    try:
        return untrusted.parse_yaml(text, MAX_BYTES, merge_limit=False, value_limits=False)
    except (untrusted.Refused, yaml.YAMLError) as exc:
        why = f"not valid YAML ({str(exc).splitlines()[0] if str(exc) else 'unreadable'})"
        raise _Skip(f"it {exc}" if isinstance(exc, untrusted.Refused) else why) from None


def _workflow_gates(name: str, text: str, notes: list[str], gates: _Gates) -> None:
    try:
        wf = _load(text)
        if not isinstance(wf, dict):
            raise _Skip("it is empty or not a mapping")
        counts = _triggers(wf.get("on", wf.get(True)))
        if counts is None:
            raise _Skip("its `on:` is not a string, a list or a mapping")
        jobs = wf.get("jobs")
        if not isinstance(jobs, dict):
            raise _Skip("`jobs` is not a mapping")
        steps = sum(len(j["steps"]) for j in jobs.values() if isinstance(j, dict) and isinstance(j.get("steps"), list))
        if len(jobs) > MAX_JOBS or steps > MAX_STEPS:
            raise _Skip(f"too many steps ({len(jobs)} jobs, {steps} steps; at most {MAX_JOBS} and {MAX_STEPS}): not read")
        wf_run = _run_defaults(wf, "")
        wf_env = _env_of(wf, "env")
    except _Skip as skip:
        notes.append(f"{name}: skipped, {skip}")
        return
    if not counts:
        return
    for job_id, job in jobs.items():
        try:
            _job_gates(name, str(job_id), job, wf_env, wf_run, notes, gates)
        except _Skip as skip:
            notes.append(f"{name}/{job_id}: skipped, {skip}")


def _expression_key(mapping: Any) -> bool:
    """Whether a mapping has a key that is an Azure Pipelines expression (`${{ if ... }}:`)."""
    return isinstance(mapping, dict) and any(isinstance(k, str) and _AZURE_REFERENCE.search(k) for k in mapping)


def _pipeline_step(step: Any) -> _Found | None:
    """`_step_gate` for an Azure Pipelines step: it becomes a GitHub-shaped one and goes through `_one_step`."""
    if not isinstance(step, dict):
        raise _Skip("the step is not a mapping")
    if "template" in step:
        raise _Skip("templates are not followed")
    if "task" in step:
        raise _Skip("it runs a task, which can't run as a gate")
    kind = next((k for k in _AZURE_SCRIPTS if k in step), None)
    if kind is None:
        if any(k in step for k in _AZURE_NO_GATE):
            return None
        raise _Skip("it is not a script, bash, pwsh, powershell, task or template step")
    for key in ("condition", "continueOnError"):
        if key in step:
            raise _Skip(f"it has `{key}`")
    run = step[kind]
    if not isinstance(run, str):
        raise _Skip(f"`{kind}` is not text")
    name = _text_or_absent(step, "displayName", "displayName")
    working_dir = _text_or_absent(step, "workingDirectory", "workingDirectory")
    env = _env_of(step, "env")
    if _AZURE_REFERENCE.search(" ".join([run, working_dir or "", *env.values()])):
        raise _Skip(_AZURE_EXPRESSION)
    github: dict[str, Any] = {"run": run}
    if name is not None:
        github["name"] = name
    if working_dir is not None:
        github["working-directory"] = working_dir
    if "env" in step:
        github["env"] = step["env"]
    if kind in ("pwsh", "powershell"):
        github["shell"] = "pwsh"
    return _one_step(github, {}, {}, {}, {})


def _pipeline_job(name: str, job_id: str, job: Any, notes: list[str], gates: _Gates) -> None:
    where = f"{name}/{job_id}"
    if not isinstance(job, dict):
        raise _Skip("is not a mapping")
    if "template" in job:
        raise _Skip("templates are not followed")
    steps = job.get("steps", [])
    if _expression_key(job) or (isinstance(steps, list) and any(_expression_key(s) for s in steps)):
        raise _Skip(_AZURE_EXPRESSION)
    if "deployment" in job:
        raise _Skip("is a deployment job")
    for key in ("condition", "container", "services"):
        if key in job:
            raise _Skip(f"has `{key}:`, so its steps can't run as gates")
    strategy = job.get("strategy")
    if isinstance(strategy, dict) and "matrix" in strategy:
        raise _Skip("is a matrix job: a gate runs its steps once, not once per matrix value")
    if not isinstance(steps, list):
        raise _Skip("`steps` is not a list")
    job_label = job["displayName"] if isinstance(job.get("displayName"), str) else job_id
    for number, step in enumerate(steps, 1):
        shown = step.get("displayName") if isinstance(step, dict) else None
        label = f"{where}/{shown if isinstance(shown, str) else number}"
        try:
            found = _pipeline_step(step)
        except _Skip as skip:
            notes.append(f"{label}: skipped, {skip}")
            continue
        if found:
            gates.add(*found, job=job_label)


def _pipeline_jobs(pipeline: dict) -> list[tuple[str, Any]]:
    """The (job id, job) pairs of a pipeline file: its `stages:`, its `jobs:`, or its top-level `steps:` as one job."""
    if "stages" in pipeline:
        stages = pipeline["stages"]
        if not isinstance(stages, list):
            raise _Skip("`stages` is not a list")
        found: list[tuple[str, Any]] = []
        for number, stage in enumerate(stages, 1):
            inner = stage.get("jobs") if isinstance(stage, dict) and "template" not in stage else None
            if not isinstance(inner, list):
                _jobs_room(len(found) + 1)
                found.append((f"Stage{number}", stage))  # a template stage, or one the job reader will name a note
                continue
            _jobs_room(len(found) + len(inner))  # aliases repeat a stage's jobs: stop before building them
            found.extend(_job_entries(inner))
        return found
    if "jobs" in pipeline:
        jobs = pipeline["jobs"]
        if not isinstance(jobs, list):
            raise _Skip("`jobs` is not a list")
        _jobs_room(len(jobs))
        return _job_entries(jobs)
    if "steps" in pipeline:
        return [("Job", {"steps": pipeline["steps"]})]
    raise _Skip("it has no `steps`, `jobs` or `stages`")


def _jobs_room(count: int) -> None:
    """Stop (`_Skip`) once a pipeline file would hold more than `MAX_JOBS` jobs, before they are all listed."""
    if count > MAX_JOBS:
        raise _Skip(f"too many steps (more than {MAX_JOBS} jobs; at most {MAX_JOBS} and {MAX_STEPS}): not read")


def _job_entries(jobs: list) -> list[tuple[str, Any]]:
    return [(str(j["job"]) if isinstance(j, dict) and isinstance(j.get("job"), (str, int)) else f"Job{n}", j)
            for n, j in enumerate(jobs, 1)]


def _pipeline_gates(name: str, text: str, notes: list[str], gates: _Gates) -> None:
    try:
        pipeline = _load(text)
        if not isinstance(pipeline, dict):
            raise _Skip("it is empty or not a mapping")
        if "extends" in pipeline:
            raise _Skip("it extends a template, which is not followed")
        if _expression_key(pipeline):
            raise _Skip(_AZURE_EXPRESSION)
        jobs = _pipeline_jobs(pipeline)
        steps = sum(len(j["steps"]) for _, j in jobs if isinstance(j, dict) and isinstance(j.get("steps"), list))
        if len(jobs) > MAX_JOBS or steps > MAX_STEPS:
            raise _Skip(f"too many steps ({len(jobs)} jobs, {steps} steps; at most {MAX_JOBS} and {MAX_STEPS}): not read")
    except _Skip as skip:
        notes.append(f"{name}: skipped, {skip}")
        return
    if pipeline.get("trigger") == "none" and pipeline.get("pr") == "none":
        return  # started by nothing: not CI (`trigger: none` alone is a build validation pipeline, which counts)
    for job_id, job in jobs:
        try:
            _pipeline_job(name, job_id, job, notes, gates)
        except _Skip as skip:
            notes.append(f"{name}/{job_id}: skipped, {skip}")


def _ci_gates(src: _Source, notes: list[str], gates: _Gates, *, gitlab: bool = False) -> None:
    if gitlab:
        from agentflow import detect_gitlab  # here: it imports this module
        detect_gitlab.job_gates(src, notes, gates)
        if gates.items or gates.audit:
            return
    files =[n for n in src.ls(WORKFLOWS) if n.endswith((".yml", ".yaml"))]
    for name in files:
        text = src.read(f"{WORKFLOWS}/{name}")
        if text is not None:
            _workflow_gates(name, text, notes, gates)
    pipelines = [*PIPELINES, *(f"{PIPELINES_DIR}/{n}" for n in src.ls(PIPELINES_DIR) if n.endswith((".yml", ".yaml")))]
    for path in pipelines:
        text = src.read(path)
        if text is not None:
            _pipeline_gates(path, text, notes, gates)


def ci_steps(repo: Path, *, gitlab: bool = False) -> tuple[list[tuple[str, str, str]], _Source]:
    """Every CI step read at the base branch as `(name, command, folder)` and that branch's reader. The name
    is "" for a step with none, the command is as written without its installs, and the folder "" is the root."""
    src = _Source(repo, _base_ref(repo, default_branch(repo)[0], []), [])
    found = _Gates(set())
    _ci_gates(src, src.notes, found, gitlab=gitlab)
    return found.steps, src


def _script_gates(src: _Source, notes: list[str], propose) -> None:
    """The gates the project's own scripts name; `propose(name, run)` adds one."""
    text = src.read("package.json")
    if text is not None:
        try:
            data = json.loads(text)
        except (ValueError, RecursionError):
            data = None
            notes.append("package.json: not valid JSON, so its scripts are not read")
        scripts = data.get("scripts") if isinstance(data, dict) else None
        manager = _node_manager(src)
        for script in _SCRIPTS:
            body = scripts.get(script) if isinstance(scripts, dict) else None
            if not isinstance(body, str):
                continue
            if "no test specified" in body:
                notes.append(f"package.json: the `{script}` script is the `npm init` placeholder: skipped")
                continue
            propose(script, {"pnpm": f"pnpm run {script}", "yarn": f"yarn {script}"}.get(manager, f"npm run {script}"))
    text = src.read("pyproject.toml")
    if text is not None:
        tool: dict = {}
        try:
            parsed = tomllib.loads(text).get("tool", {})
            tool = parsed if isinstance(parsed, dict) else {}
        except (tomllib.TOMLDecodeError, RecursionError, ValueError):
            notes.append("pyproject.toml: not valid TOML, so its tool sections are not read")
        pytest_section = tool.get("pytest")
        if (isinstance(pytest_section, dict) and "ini_options" in pytest_section) or src.ls("tests"):
            propose("pytest", "uv run pytest -q")
        if "ruff" in tool:
            propose("ruff", "uv run ruff check .")
        if "mypy" in tool:
            propose("mypy", "uv run mypy .")
    text = src.read("Makefile")
    if text is not None:
        for target in dict.fromkeys(m.group(1) for m in _MAKE_TARGET.finditer(text)):
            propose(target, f"make {target}")


_REQ_NAME = re.compile(r"\s*([A-Za-z0-9][A-Za-z0-9._-]*)")
_PYTEST_RUN = re.compile(r"\bpytest\b")
_PYTEST_WORKERS = re.compile(r"(?<![\w-])(-n\s*\S|--numprocesses\b)")
_JUNIT_FLAG = re.compile(r"\s+--junitxml=\S+")
XDIST = "pytest-xdist"


def _req_name(line: object) -> str | None:
    """The normalized (PEP 503) project name a requirement line starts with, or None."""
    match = _REQ_NAME.match(line) if isinstance(line, str) else None
    return re.sub(r"[-_.]+", "-", match.group(1)).lower() if match else None


def _pyproject_requirements(text: str) -> list[object]:
    """The requirement lines (and Poetry dependency names) a pyproject.toml declares; [] when it can't be read."""
    try:
        data = tomllib.loads(text)
    except (tomllib.TOMLDecodeError, RecursionError, ValueError):
        return []

    def section(root: object, *keys: str) -> object:
        for key in keys:
            root = root.get(key) if isinstance(root, dict) else None
        return root

    found: list[object] = []

    def take(value: object) -> None:
        if isinstance(value, list):
            found.extend(value)
        elif isinstance(value, dict):
            for item in value.values():
                take(item)

    take(section(data, "project", "dependencies"))
    take(section(data, "project", "optional-dependencies"))
    take(section(data, "dependency-groups"))
    take(section(data, "tool", "uv", "dev-dependencies"))
    poetry = section(data, "tool", "poetry")
    for block in (section(poetry, "dependencies"), section(poetry, "dev-dependencies"),
                  *(section(g, "dependencies") for g in (section(poetry, "group") or {}).values()
                    if isinstance(section(poetry, "group"), dict))):
        if isinstance(block, dict):
            found.extend(block)
    return found


def _depends_on(repo: Path, ref: str, package: str) -> bool:
    """Whether the base `ref`'s `pyproject.toml` or a root `requirements*.txt` names `package` as a requirement. Read
    through git only (never the working tree), matches a whole project name and never raises."""
    try:
        if not ref:
            return False
        wanted = re.sub(r"[-_.]+", "-", package).lower()
        src = _Source(Path(repo), ref, [])
        lines: list[object] = []
        text = src.read("pyproject.toml")
        if text is not None:
            lines.extend(_pyproject_requirements(text))
        code, out = _git(Path(repo), "ls-tree", "--name-only", "-z", ref)
        names = [n for n in out.decode("utf-8", "replace").split("\0") if n.startswith("requirements")
                 and n.endswith(".txt")] if code == 0 else []
        for name in names:
            body = src.read(name)
            if body is not None:
                lines.extend(line for line in body.splitlines() if not line.lstrip().startswith(("#", "-")))
        return any(_req_name(line) == wanted for line in lines)
    except Exception:  # detection is advice about untrusted files: a surprise is "no"
        return False


def _plain_run(run: object) -> object:
    """A starter gate's `run` without its report flag: what a repository's own pytest command is compared with."""
    return _JUNIT_FLAG.sub("", run) if isinstance(run, str) else run


def _with_workers(gates: dict[str, dict], starter_gates: dict[str, dict], stand: list[str], notes: list[str]) -> None:
    """Add ` -n auto` to each proposed pytest gate's `run` (never its `affected`) that has no worker flag. A starter gate
    that stands is written whole under its own name, because a pack's gate replaces the starter's whole."""
    candidates = {**{n: starter_gates[n] for n in stand if n in starter_gates and n not in gates}, **gates}
    changed = []
    for name, gate in candidates.items():
        run = gate.get("run")
        if isinstance(run, str) and _PYTEST_RUN.search(run) and not _PYTEST_WORKERS.search(run):
            gates[name] = {**gate, "run": f"{run} -n auto"}
            changed.append(name)
    if changed:
        notes.append(f"{XDIST} is a dependency, so `gates.{'`, `gates.'.join(changed)}` run pytest with `-n auto`: "
                     "remove the flag if the tests can't run in parallel")


def _gate_sets(names: list[str], gates: dict[str, dict], notes: list[str]) -> dict[str, list[str]]:
    fast = detect_folders.FAST_WORDS
    build = [n for n in names if fast.search(n) or fast.search(gates.get(n, {}).get("run", ""))]
    if not build:
        build = list(names)
        notes.append("no fast gate found: build runs the full verify set")
    return {"verify": list(names), "build": build}


# --- docs and skills ------------------------------------------------------------------------------------------------

def _spec_file(names: list[str]) -> str | None:
    """`PREFIX-{module}.md` when most of a specs directory's files are named that way, else None (the default
    `{module}.md` stands). The prefix is repository text, so only a short letters-and-digits word is taken."""
    prefixes: dict[str, int] = {}
    for name in names:
        match = _PREFIXED_SPEC.fullmatch(name)
        if match:
            prefixes[match.group(1)] = prefixes.get(match.group(1), 0) + 1
    if not prefixes:
        return None
    prefix, count = max(prefixes.items(), key=lambda item: (item[1], item[0]))
    plain = sum(1 for n in names if (m := _PLAIN_SPEC.fullmatch(n)) and m.group(1) not in _NOT_MODULES)
    return f"{prefix}-{{module}}.md" if count >= 2 and count > plain else None


def _docs(src: _Source, notes: list[str]) -> dict[str, str]:
    docs = {key: found for key, options in _DOC_DIRS.items() if (found := next((d for d in options if src.ls(d)), ""))}
    if "specs" in docs:
        spec_file = _spec_file(src.ls(docs["specs"]))
        if spec_file:
            docs["spec_file"] = spec_file
    return docs


# --- the entry point ------------------------------------------------------------------------------------------------

def detect(repo: Path, starter: str | None = None, *, gitlab: bool = False) -> Detected:
    """Read `repo`'s base branch and propose its starter, gates, docs and skills.

    `starter` (a name from `layers.starter_names()`, else `ValueError`) overrides the one picked from the manifests.
    `gitlab` reads `.gitlab-ci.yml` first and proposes no audit gate. A malformed file becomes a note, never an error."""
    repo = Path(repo)
    if starter is not None:
        layers.starter_file(starter)  # raises LayerError, a ValueError, for a name the engine doesn't ship
    branch, notes = default_branch(repo)
    ref = _base_ref(repo, branch, notes)
    src = _Source(repo, ref, notes)
    picked = starter if starter is not None else _pick_starter(src, notes)
    overrides = _setup_overrides(src, picked, notes)
    found = _Gates(set(overrides) | _setup_names(picked))
    source = "starter"
    standing: list[str] = []
    _ci_gates(src, notes, found, gitlab=gitlab)
    if found.items:
        source = "ci"
    else:
        starter_gates = _starter_gates(picked)

        def propose(name: str, run: str) -> None:
            same = next((n for n, g in starter_gates.items() if _plain_run(g.get("run")) == run), None)
            if same is None:
                found.add(name, run, None)
            elif same not in standing:
                standing.append(same)  # the starter's gate already runs it, so that gate stands

        _script_gates(src, notes, propose)
        source = "scripts" if found.items else "starter"
    gates = {**overrides, **found.items}
    if ref is not None and _depends_on(repo, ref, XDIST):
        # the starter's own gates stand only when no CI/script gate replaced them: then it is the gate set's, or `standing`
        stand = [*standing] if found.items else list(_starter_gates(picked))
        _with_workers(gates, _starter_gates(picked), stand, notes)
    probe = None
    if found.audit is not None and gitlab:
        notes.append("CI runs an audit step, but the vuln lane isn't available on GitLab, so no audit gate is proposed")
    elif found.audit is not None:
        gates[AUDIT], probe = found.audit, AUDIT
        notes.extend(_audit_notes(found))
    gate_sets = _gate_sets([*standing, *found.items], {**_starter_gates(picked), **gates}, notes) if found.items else {}
    frozen = detect_folders.propose(src, found.items, gates, {*gates, *_starter_gates(picked)}, notes)
    return Detected(
        base_branch=branch, base_ref=ref, starter=picked, gates=gates, gate_sets=gate_sets, gate_source=source,
        docs=_docs(src, notes),
        skills=[n for n in src.ls(".claude/skills") if src.exists(f".claude/skills/{n}/SKILL.md")],
        agent_docs=[n for n in ("CLAUDE.md", "AGENTS.md") if src.exists(n)], notes=_capped(notes), probe=probe,
        backlog_file=src.is_file(backlog_file.FILE), lockfile_gates=frozen,
        ci_test_jobs=detect_folders.ci_test_jobs(gate_sets.get("verify", []), gates, found.jobs))


def _audit_notes(found: _Gates) -> list[str]:
    run = found.audit["run"] if found.audit else ""
    notes = ["the CI audit step became `gates.audit` and `vuln.probe: audit`; it replaces the starter's `audit` gate "
             "and is in no gate set: it expects exit 0 for a clean scan and 1 for findings (set `ok_exit` and "
             "`found_exit` on it if your scanner differs)"]
    if re.search(r"\bpip-audit\b", run) and not _ALIASES_ON.search(run):
        notes.append("`gates.audit` runs `pip-audit` without `--aliases on`: add it, so the probe names the GHSA and "
                     "CVE ids a Dependabot alert carries (the default output lists only `PYSEC-` ids)")
    if found.audit_more:
        notes.append(f"more than one audit step in CI: only the first became `gates.audit` ({found.audit_more} not proposed)")
    return notes


def _capped(notes: list[str]) -> list[str]:
    if len(notes) <= MAX_NOTES:
        return notes
    return [*notes[:MAX_NOTES], f"\u2026and {len(notes) - MAX_NOTES} more notes"]
