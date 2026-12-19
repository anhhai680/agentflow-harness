#!/usr/bin/env python3
"""PreToolUse hook for Bash: enforce CLAUDE.md's hard rules on git, gh and agentflow commands.

Blocks (exit 2, stderr goes to Claude):
- `git commit` whose message lacks a `Co-Authored-By:` trailer or carries `Constraints-Approved-By`
  (only a human adds that one), or when `ruff` fails; `git push` when `ruff` fails.
- A force push (`-f`, `--force*`, a `+refspec`) and `git reset --hard`, in any form the deny rules miss.
- `gh pr create` before the version bump is committed (HEAD's version must be above the base's).
- `gitleaks` without `--redact`.
- `git worktree add` into a folder of this repository that git doesn't ignore.
- `agentflow run feature --issue N` with no `--module` (it can't find its plan or write backlog.yml).
- A pytest run of the full suite (all of `agentflow/tests`, or a folder above it): CI runs it, never a local session.
- A commit, PR or issue whose text names a term from the private-names file (see hooklib).

Inside an agentflow run the runner's own guards apply, so this hook does nothing there.
"""
import os
import re
import subprocess

import hooklib

GIT_OPTS_WITH_VALUE = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path"}
PUBLISHING_GH = {("pr", "create"), ("pr", "edit"), ("pr", "comment"), ("pr", "review"),
                 ("issue", "create"), ("issue", "edit"), ("issue", "comment")}


def git_subcommand(tokens, cwd):
    """(subcommand, its args, the directory git runs in) for a git command line."""
    i, where = 1, cwd
    while i < len(tokens) and tokens[i].startswith("-"):
        if tokens[i] in GIT_OPTS_WITH_VALUE and i + 1 < len(tokens):
            if tokens[i] == "-C":
                where = os.path.join(where, tokens[i + 1])
            i += 2
        else:
            i += 1
    if i >= len(tokens):
        return None, [], where
    return tokens[i], tokens[i + 1:], where


def commit_message(args, cwd):
    """The message a `git commit` is given, or None when it opens an editor or reuses one."""
    parts, i = [], 0
    while i < len(args):
        a = args[i]
        if a in ("-m", "--message", "-F", "--file") and i + 1 < len(args):
            value = args[i + 1]
            parts.append(_read_message_file(value, cwd) if a in ("-F", "--file") else value)
            i += 2
            continue
        for prefix, is_file in (("--message=", False), ("--file=", True), ("-m", False), ("-F", True)):
            if a.startswith(prefix) and len(a) > len(prefix):
                value = a[len(prefix):]
                parts.append(_read_message_file(value, cwd) if is_file else value)
                break
        i += 1
    parts = [p for p in parts if p is not None]
    return "\n\n".join(parts) if parts else None


def _read_message_file(path, cwd):
    if path == "-":
        return None
    try:
        with open(os.path.join(cwd, path), encoding="utf-8") as f:
            return f.read()
    except OSError:
        return None


def check_commit_message(message, trailer_hint):
    if message is None:
        return None
    if re.search(r"constraints-approved-by", message, re.I):
        return ("Never add a Constraints-Approved-By trailer: only a human adds one "
                "(CLAUDE.md, Agent workflow). Remove it from the message.")
    if not re.search(r"^co-authored-by:", message, re.I | re.M):
        return f"The commit message must end with the trailer:\n{trailer_hint}"
    return None


def is_force_push(args):
    for a in args:
        if a.startswith("--force") or (re.match(r"^-[^-]", a) and "f" in a[1:] and not a.startswith("-o")):
            return True
        if a.startswith("+") and len(a) > 1:
            return True
    return False


def version_tuple(text):
    m = re.search(r'^version\s*=\s*"([0-9.]+)"', text or "", re.M)
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def check_pr_version(args, repo):
    """`gh pr create` only after the bump: HEAD's version is above the base branch's, and both files agree."""
    base = "main"
    for i, a in enumerate(args):
        if a in ("--base", "-B") and i + 1 < len(args):
            base = args[i + 1]
        elif a.startswith("--base="):
            base = a.split("=", 1)[1]
    head = version_tuple(hooklib.git(["show", "HEAD:pyproject.toml"], repo))
    base_v = version_tuple(hooklib.git(["show", f"origin/{base}:pyproject.toml"], repo))
    pack = hooklib.git(["show", "HEAD:agentflow/pack.py"], repo) or ""
    if head is None or base_v is None:
        return None
    shown = ".".join(map(str, head))
    if head <= base_v:
        return (f"Bump the version before creating the PR: HEAD has {shown}, origin/{base} has "
                f"{'.'.join(map(str, base_v))}. Raise it in pyproject.toml and agentflow/pack.py, rename "
                "## [Unreleased] in CHANGELOG.md, and commit (CLAUDE.md, Changelog and versions).")
    m = re.search(r'^ENGINE_VERSION\s*=\s*"([0-9.]+)"', pack, re.M)
    if m and m.group(1) != shown:
        return f"pyproject.toml says {shown} but agentflow/pack.py's ENGINE_VERSION says {m.group(1)}: make them equal."
    return None


def worktree_target(args):
    """The path of `git worktree add [options] <path> [<commit>]`."""
    if not args or args[0] != "add":
        return None
    i = 1
    while i < len(args):
        a = args[i]
        if a in ("-b", "-B", "--reason"):
            i += 2
        elif a.startswith("-"):
            i += 1
        else:
            return a
    return None


def check_worktree(args, cwd):
    target = worktree_target(args)
    top = hooklib.git(["rev-parse", "--show-toplevel"], cwd)
    if not target or not top:
        return None
    top = os.path.realpath(top.strip())
    path = os.path.realpath(os.path.join(cwd, os.path.expanduser(target)))
    if os.path.commonpath([top, path]) != top or path == top:
        return None
    rel = os.path.relpath(path, top)
    try:
        ignored = subprocess.run(["git", "check-ignore", "-q", rel + "/"], cwd=top, timeout=10).returncode == 0
    except (OSError, subprocess.SubprocessError):
        return None
    if not ignored:
        return f"`{rel}` is inside the repository and git doesn't ignore it: add it to .gitignore before creating the worktree."
    return None


def check_agentflow_run(tokens):
    args, i = tokens[1:], 0
    while i < len(args) and args[i].startswith("-"):
        i += 2 if args[i] == "-C" else 1
    rest = args[i:]
    if rest[:2] != ["run", "feature"] or "--dry-run" in rest:
        return None
    has = {a.split("=", 1)[0] for a in rest}
    if has & {"--issue", "--work-item"} and not has & {"--module", "--new-module"}:
        return ("Don't start a feature run with --issue alone: it can't find its plan and never writes backlog.yml. "
                "Start it with --module issue-N.")
    return None


PYTEST_OPTS_WITH_VALUE = {"-k", "-m", "-p", "-n", "-c", "-o", "-W", "--rootdir", "--junitxml", "--deselect",
                          "--ignore", "--basetemp", "--import-mode", "--maxfail", "--durations", "--confcutdir"}


def pytest_targets(tokens):
    """The paths a pytest command line names, or None when it isn't pytest."""
    runner = hooklib.program(tokens)
    launched = runner in ("pytest", "py.test", "uv", "uvx", "pipx") or runner.startswith("python")
    start = next((i for i, t in enumerate(tokens) if os.path.basename(t) in ("pytest", "py.test")
                  and (i == 0 or tokens[i - 1] != "--with")), None)
    if start is None or not launched or (runner.startswith("python") and tokens[start - 1] != "-m"):
        return None
    targets, i = [], start + 1
    while i < len(tokens):
        a = tokens[i]
        if a in PYTEST_OPTS_WITH_VALUE:
            i += 2
            continue
        if not a.startswith("-"):
            targets.append(a.split("::", 1)[0])
        i += 1
    return targets


def check_full_suite(tokens, cwd, project):
    """The full suite runs in CI only: refuse a pytest run of all of agentflow/tests (or above it)."""
    targets = pytest_targets(tokens)
    if targets is None:
        return None
    project = os.path.realpath(project)
    whole = {project, os.path.join(project, "agentflow"), os.path.join(project, "agentflow", "tests")}
    paths = [os.path.realpath(os.path.join(cwd, t)) for t in targets] or [os.path.realpath(cwd)]
    if any(p in whole for p in paths):
        return ("The full suite runs in CI only, never locally (CLAUDE.md, Commands): run the test files your "
                "change touches and the portability gate instead. If the user wants it run anyway, they can "
                "type it themselves with `!`.")
    return None


def run_ruff(repo):
    """None when ruff passes or can't run; the failure text otherwise."""
    try:
        with open(os.path.join(repo, ".github", "workflows", "ci.yml"), encoding="utf-8") as f:
            pin = re.search(r"uvx ruff@([0-9.]+) check", f.read())
    except OSError:
        return None
    if not pin:
        return None
    try:
        out = subprocess.run(["uvx", f"ruff@{pin.group(1)}", "check", "."], cwd=repo,
                             capture_output=True, text=True, timeout=120)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 1:  # 0 is clean; anything but 1 (violations) is ruff itself failing: fail open
        return None
    tail = "\n".join((out.stdout + out.stderr).strip().splitlines()[-30:])
    return f"Lint fails (CI runs `uvx ruff@{pin.group(1)} check .`). Fix the code, not with a noqa:\n{tail}"


def trailer_hint(repo):
    try:
        with open(os.path.join(repo, ".agentflow", "config.yaml"), encoding="utf-8") as f:
            m = re.search(r'commit_trailer:\s*"([^"]+)"', f.read())
    except OSError:
        m = None
    return m.group(1) if m else "Co-Authored-By: <name> <email>"


def check_command(tokens, cwd, terms):
    prog = hooklib.program(tokens)
    if prog == "git":
        sub, args, where = git_subcommand(tokens, cwd)
        if sub == "commit":
            message = commit_message(args, where)
            term = hooklib.find_private_term(message or "", terms)
            if term:
                return "The commit message names a private term from your private-names file: use a placeholder."
            problem = check_commit_message(message, trailer_hint(where))
            return problem or run_ruff(where)
        if sub == "push":
            if is_force_push(args):
                return "Force pushes are refused here (CLAUDE.md deny rules). Push without --force, or ask the user to do it."
            return run_ruff(where)
        if sub == "reset" and "--hard" in args:
            return "`git reset --hard` is refused here (deny rule). Use `git stash` or ask the user."
        if sub == "worktree":
            return check_worktree(args, where)
    elif prog == "gh" and len(tokens) >= 3:
        if (tokens[1], tokens[2]) in PUBLISHING_GH and hooklib.find_private_term(" ".join(tokens), terms):
            return "This text names a private term from your private-names file: use a placeholder (contoso, Fabrikam)."
        if (tokens[1], tokens[2]) == ("pr", "create"):
            return check_pr_version(tokens[3:], cwd)
    elif prog.startswith("gitleaks") and len(tokens) > 1 and tokens[1] not in ("version", "help", "--help", "-h"):
        if not any(a.startswith("--redact") for a in tokens):
            return "Run gitleaks with --redact, so a matched secret never lands in the transcript; report the location, never the value."
    elif prog == "agentflow":
        return check_agentflow_run(tokens)
    return check_full_suite(tokens, cwd, hooklib.project_dir())


def main():
    payload = hooklib.read_payload()
    if not payload or payload.get("tool_name") != "Bash" or hooklib.in_agentflow_run():
        return
    command = (payload.get("tool_input") or {}).get("command") or ""
    commands = hooklib.split_commands(command)
    if not commands:
        return
    cwd = payload.get("cwd") or hooklib.project_dir(payload)
    terms = hooklib.private_terms()
    for tokens in commands:
        if tokens[0] == "cd" and len(tokens) > 1:
            cwd = os.path.join(cwd, os.path.expanduser(tokens[1]))
            continue
        problem = check_command(tokens, cwd, terms)
        if problem:
            hooklib.block(problem)


if __name__ == "__main__":
    main()
