"""Shared helpers for this repository's Claude Code hooks (stdlib only).

A hook blocks by printing to stderr and exiting 2. Every helper here fails open: a problem in
the hook itself (bad JSON, a missing file, a git error) must never block work.
"""
import json
import os
import re
import shlex
import subprocess
import sys

SEPARATORS = {"&&", "||", ";", "|", "&", "\n", "(", ")", ";;", "|&"}


def read_payload():
    try:
        return json.load(sys.stdin)
    except (json.JSONDecodeError, ValueError):
        return None


def in_agentflow_run():
    """An agentflow run sets AGENTFLOW_RUN in every agent's environment; its own guards apply there."""
    return "AGENTFLOW_RUN" in os.environ


def project_dir(payload=None):
    return os.environ.get("CLAUDE_PROJECT_DIR") or (payload or {}).get("cwd") or os.getcwd()


def block(message):
    print(message, file=sys.stderr)
    sys.exit(2)


def split_commands(command):
    """Split a shell command line into simple commands (token lists). None when it can't be parsed."""
    try:
        lex = shlex.shlex(command, posix=True, punctuation_chars="();<>|&\n")
        lex.whitespace_split = True
        lex.whitespace = " \t\r"
        tokens = list(lex)
    except ValueError:
        return None
    commands, current = [], []
    for tok in tokens:
        if tok in SEPARATORS:
            if current:
                commands.append(current)
            current = []
        else:
            current.append(tok)
    if current:
        commands.append(current)
    return [_strip_env(c) for c in commands if _strip_env(c)]


def _strip_env(tokens):
    """Drop leading VAR=value assignments and `env`/`command` wrappers."""
    i = 0
    while i < len(tokens) and (re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", tokens[i]) or tokens[i] in ("env", "command")):
        i += 1
    return tokens[i:]


def program(tokens):
    return os.path.basename(tokens[0]) if tokens else ""


def git(args, cwd, timeout=20):
    """Run git and return stdout, or None on any failure."""
    try:
        out = subprocess.run(["git", *args], cwd=cwd, capture_output=True, text=True, timeout=timeout)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def private_terms():
    """Terms that must never be written into the repository, from a file kept outside it.

    One term per line, matched case-insensitively; blank lines and `#` comments are skipped.
    The file lives outside the repository on purpose: a list inside it would publish the names.
    """
    path = os.environ.get("CLAUDE_PRIVATE_NAMES_FILE") or os.path.join(
        os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "claude-guards", "private-names.txt")
    try:
        with open(path, encoding="utf-8") as f:
            lines = f.read().splitlines()
    except OSError:
        return []
    return [t.strip() for t in lines if t.strip() and not t.strip().startswith("#")]


def find_private_term(text, terms):
    low = text.lower()
    return next((t for t in terms if t.lower() in low), None)
