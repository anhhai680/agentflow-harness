#!/usr/bin/env python3
"""CI policy checks: CLAUDE.md's hard rules that a test can't see, because they compare a pull
request with its base branch, or cover edits that skip Claude Code's hooks (Bash, Codex).

    python .github/scripts/policy_checks.py --base origin/main

Each check is a pure function over text; `main` does the git I/O. Stdlib only. Exit 1 on any failure.
The private-names check reads its terms from the PRIVATE_NAMES environment variable (a repository
secret), never from a file in the repository, and reports only file and line, never the term.
"""
import argparse
import os
import re
import subprocess
import sys
import tomllib

MAX_LINES = 1000
CODE_EXT = {".py", ".js", ".mjs", ".ts", ".tsx", ".html", ".css", ".sh"}  # as .claude/hooks/check-loc.py
GOLDEN_DIR = "agentflow/tests/fixtures/explain/"
PACK_DIR = ".agentflow/"
PACK_EXT = (".yaml", ".yml", ".md")
PLAN_RE = re.compile(r"^docs/plans/[^/]+\.md$")


# ---- pure checks: each returns a list of failure lines ----

def version(pyproject_text):
    m = re.search(r'^version\s*=\s*"([0-9.]+)"', pyproject_text or "", re.M)
    return tuple(int(p) for p in m.group(1).split(".")) if m else None


def check_version_bumped(base_pyproject, head_pyproject, changed):
    base, head = version(base_pyproject), version(head_pyproject)
    fails = []
    if base and head and head <= base:
        fails.append(f"version {'.'.join(map(str, head))} is not above the base's {'.'.join(map(str, base))}: "
                     "every PR bumps it (CLAUDE.md, Changelog and versions)")
    if "CHANGELOG.md" not in changed:
        fails.append("CHANGELOG.md is unchanged: the bump renames ## [Unreleased] to the new version")
    return fails


def pack_schema_version(config_text):
    m = re.search(r"^version:\s*(\S+)", config_text or "", re.M)
    return m.group(1) if m else None


def check_pack_schema_version(base_config, head_config):
    base, head = pack_schema_version(base_config), pack_schema_version(head_config)
    if base != head:
        return [f".agentflow/config.yaml `version:` changed from {base} to {head}: it is the pack schema version, leave it alone"]
    return []


def _ruff_tables(pyproject_text):
    try:
        tool = tomllib.loads(pyproject_text or "").get("tool", {}).get("ruff", {})
    except tomllib.TOMLDecodeError:
        return {}, {}
    return tool, tool.get("lint", {})


def check_ruff_not_loosened(base_pyproject, head_pyproject):
    fails = []
    for base, head, where in zip(_ruff_tables(base_pyproject), _ruff_tables(head_pyproject), ("tool.ruff", "tool.ruff.lint")):
        for key in ("select", "extend-select"):
            lost = set(base.get(key, [])) - set(head.get(key, []))
            if lost:
                fails.append(f"{where}.{key} dropped {sorted(lost)}")
        for key in ("ignore", "extend-ignore", "exclude", "extend-exclude"):
            added = set(head.get(key, [])) - set(base.get(key, []))
            if added:
                fails.append(f"{where}.{key} added {sorted(added)}")
        base_pfi, head_pfi = base.get("per-file-ignores", {}), head.get("per-file-ignores", {})
        for pattern, codes in head_pfi.items():
            added = set(codes) - set(base_pfi.get(pattern, []))
            if added:
                fails.append(f"{where}.per-file-ignores[{pattern!r}] added {sorted(added)}")
    return [f"ruff config loosened: {f} (fix the code instead, CLAUDE.md Lint)" for f in fails]


def check_golden_unchanged(changed):
    return [f"{p} changed: the golden explain files never change" for p in changed if p.startswith(GOLDEN_DIR)]


def removed_prompt_lines(diff_text):
    """Non-blank lines a diff of agentflow/prompts/*.md removes and doesn't add back elsewhere (a move)."""
    removed, added = [], set()
    for line in diff_text.splitlines():
        if line.startswith("---") or line.startswith("+++"):
            continue
        if line.startswith("-") and line[1:].strip():
            removed.append(line[1:].strip())
        elif line.startswith("+") and line[1:].strip():
            added.add(line[1:].strip())
    return [r for r in removed if r not in added]


def check_retired_entry(prompts_diff, changed):
    if removed_prompt_lines(prompts_diff) and "agentflow/pack_fix.py" not in changed:
        return ["agentflow/prompts/*.md drops or rewords text but agentflow/pack_fix.py is unchanged: add a "
                "Retired entry so `validate --fix` can repair old overrides (CLAUDE.md, Changelog and versions)"]
    return []


def feature_ids(feature_map_text):
    return set(re.findall(r"^### `([^`]+)`", feature_map_text or "", re.M))


def check_feature_ids_kept(base_map, head_map):
    gone = feature_ids(base_map) - feature_ids(head_map)
    return [f"docs/feature-map.md lost feature id `{i}`: an id never changes once it is on main" for i in sorted(gone)]


def ruff_pins(text):
    return set(re.findall(r"ruff@([0-9][0-9.]*[0-9])", text or ""))


def check_ruff_pin(claude_md, ci_yml):
    pins = ruff_pins(claude_md) | ruff_pins(ci_yml)
    if len(pins) > 1:
        return [f"ruff pins differ between CLAUDE.md and .github/workflows/ci.yml: {sorted(pins)}"]
    return []


def count_lines(text):
    if not text:
        return 0
    return text.count("\n") + (0 if text.endswith("\n") else 1)


def check_file_size(path, base_text, head_text):
    if os.path.splitext(path)[1] not in CODE_EXT:
        return []
    new, old = count_lines(head_text), count_lines(base_text)
    if new > MAX_LINES and new > old:
        return [f"{path} has {new} lines (was {old}): no file may cross {MAX_LINES} lines or grow past it "
                "(CLAUDE.md, Code Structure); put new code in a new module"]
    return []


def check_pack_config_only(pack_files):
    return [f"{p}: a pack is config only (.yaml, .md), never code" for p in pack_files if not p.endswith(PACK_EXT)]


def frontmatter(text):
    m = re.match(r"^---\n(.*?)\n---\n", text or "", re.S)
    return m.group(1) if m else ""


def check_no_doubt_in_agents(agent_files):
    return [f"{p}: never add doubt-driven-development to an agent's skills (it would spawn another persona)"
            for p, text in agent_files.items() if "doubt-driven-development" in frontmatter(text)]


def check_plan_header(path, text):
    lines = [ln for ln in (text or "").splitlines() if ln.strip()]
    if not lines or not lines[0].startswith("# ") or "Implementation Plan" not in lines[0]:
        return [f"{path}: a plan's first line is `# <Feature> Implementation Plan` (writing-plans, Plan Document Header)"]
    if not any(ln.startswith("> **For agentic workers:**") for ln in lines[1:4]):
        return [f"{path}: a plan starts with the `> **For agentic workers:**` line (writing-plans, Plan Document Header)"]
    return []


def added_lines(diff_text):
    """(path, line number, text) for each line a unified diff adds."""
    path, num = None, 0
    for line in diff_text.splitlines():
        if line.startswith("+++ "):
            path = line[6:] if line.startswith("+++ b/") else None
        elif line.startswith("@@"):
            m = re.search(r"\+(\d+)", line)
            num = int(m.group(1)) if m else 0
        elif line.startswith("+") and path:
            yield path, num, line[1:]
            num += 1
        elif not line.startswith("-"):
            num += 1


def check_private_names(terms, diff_text, commit_messages):
    terms = [t.lower() for t in terms if t.strip()]
    if not terms:
        return []
    fails = [f"{p}:{n} names a private term (see the PRIVATE_NAMES secret): use a placeholder"
             for p, n, text in added_lines(diff_text) if any(t in text.lower() for t in terms)]
    fails += [f"commit {sha[:10]}'s message names a private term: use a placeholder"
              for sha, msg in commit_messages if any(t in msg.lower() for t in terms)]
    return fails


# ---- git I/O ----

def git(*args):
    return subprocess.run(["git", *args], capture_output=True, text=True, check=True).stdout


def show(ref, path):
    try:
        return git("show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return ""


def main(argv=None):
    ap = argparse.ArgumentParser(description="CI policy checks for CLAUDE.md's hard rules")
    ap.add_argument("--base", required=True, help="the base branch ref, such as origin/main")
    base = ap.parse_args(argv).base
    mb = git("merge-base", base, "HEAD").strip()
    status = [ln.split("\t") for ln in git("diff", "--name-status", "--no-renames", mb, "HEAD").splitlines()]
    changed = {cols[-1] for cols in status}
    present = {cols[-1] for cols in status if not cols[0].startswith("D")}

    def read(path):
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    checks = {
        "version bumped": check_version_bumped(show(mb, "pyproject.toml"), read("pyproject.toml"), changed),
        "pack schema version": check_pack_schema_version(show(mb, ".agentflow/config.yaml"), read(".agentflow/config.yaml")),
        "ruff not loosened": check_ruff_not_loosened(show(mb, "pyproject.toml"), read("pyproject.toml")),
        "golden explain files": check_golden_unchanged(changed),
        "retired prompt text": check_retired_entry(git("diff", mb, "HEAD", "--", "agentflow/prompts/"), changed),
        "feature ids kept": check_feature_ids_kept(show(mb, "docs/feature-map.md"), read("docs/feature-map.md")),
        "ruff pin": check_ruff_pin(read("CLAUDE.md"), read(".github/workflows/ci.yml")),
        "file size": [f for p in sorted(present) for f in check_file_size(p, show(mb, p), read(p))],
        "pack is config only": check_pack_config_only(git("ls-files", PACK_DIR).split()),
        "doubt skill not in agents": check_no_doubt_in_agents(
            {p: read(p) for p in git("ls-files", ".claude/agents/").split()}),
        "plan header": [f for p in sorted(present - set(git("ls-tree", "-r", "--name-only", mb, "docs/plans/").split()))
                        if PLAN_RE.match(p) for f in check_plan_header(p, read(p))],
    }
    terms = os.environ.get("PRIVATE_NAMES", "").splitlines()
    if terms:
        log = git("log", "--format=%H%x1f%B%x1e", f"{mb}..HEAD")
        messages = [tuple(e.strip().split("\x1f", 1)) for e in log.split("\x1e") if "\x1f" in e]
        checks["private names"] = check_private_names(terms, git("diff", mb, "HEAD"), messages)
    else:
        print("skip: private names (no PRIVATE_NAMES secret)")

    failed = False
    for name, fails in checks.items():
        print(f"{'FAIL' if fails else 'ok'}: {name}")
        for f in fails:
            print(f"  - {f}")
        failed = failed or bool(fails)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
