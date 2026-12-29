#!/usr/bin/env python3
"""CI policy checks: CLAUDE.md's hard rules that a test can't see, because they compare a pull
request with its base branch, or cover edits that skip Claude Code's hooks (Bash, Codex).

    python .github/scripts/policy_checks.py --base origin/main              # CI: the commits, every check
    python .github/scripts/policy_checks.py --base origin/main --worktree   # the pack's `policy` gate
    python .github/scripts/policy_checks.py --base origin/main --worktree --changelog   # the pack's `changelog` gate
    python .github/scripts/policy_checks.py --base origin/main --versions   # the Bash hook, before `gh pr create`

`--worktree` also checks uncommitted and untracked files and compares with the merge target while a merge is in
progress. `--changelog` runs one check, that a change to `agentflow/` has its `changelog.d/` file: only a branch's
last commit must pass it, so CI and the `changelog` gate run it and the `policy` gate doesn't. `--versions` runs that
one with the other two `changelog.d/` checks. CI runs everything. The version and presence checks apply once the base
has `changelog.d/README.md`.

Each check is a pure function over text; `main` does the git I/O. Stdlib only. Exit 1 on any failure.
The private-names check reads its terms from the PRIVATE_NAMES environment variable (a repository
secret), never from a file in the repository, and reports only file and line, never the term.
"""
import argparse
import os
import re
import shutil
import subprocess
import sys
import tempfile
import tomllib

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import changelog_files

MAX_LINES = 1000
CODE_EXT = {".py", ".js", ".mjs", ".ts", ".tsx", ".html", ".css", ".sh"}  # as .claude/hooks/check-loc.py
GOLDEN_DIR = "agentflow/tests/fixtures/explain/"
PACK_DIR = ".agentflow/"
PACK_EXT = (".yaml", ".yml", ".md")
PLAN_RE = re.compile(r"^docs/plans/[^/]+\.md$")


# ---- pure checks: each returns a list of failure lines ----

def check_version_untouched(changed, base, head, release, major):
    """`base` and `head` map the two version files to their text."""
    fails = []
    if release:
        return fails
    if "CHANGELOG.md" in changed:
        fails.append("CHANGELOG.md changed: add changelog.d/<name>.md instead, only a release edits it "
                     "(changelog.d/README.md)")
    for path, read in ((changelog_files.PYPROJECT, changelog_files.pyproject_version),
                       (changelog_files.PACK, changelog_files.pack_version)):
        before, after = read(base.get(path)), read(head.get(path))
        unreadable = after is None and path in head
        if (before != after or unreadable) and not major:
            fails.append(f"{path}: the version changed from {before} to {after}: only a release or a major bump "
                         "of both version files does that (changelog.d/README.md)")
    return fails


def check_changelog_entries(entries, base_has_readme):
    """`entries` maps each path under `changelog.d/` to (git mode, size, bytes or None when it wasn't read)."""
    fails = []
    if base_has_readme and changelog_files.README not in entries:
        fails.append(f"{changelog_files.README} is deleted: the version and changelog checks depend on it")
    for path, (mode, size, data) in sorted(entries.items()):
        if path == changelog_files.README:
            continue
        if not changelog_files.entry_name_ok(path):
            fails.append(f"{path}: a changelog file is changelog.d/<name>.md, with lowercase letters, digits and "
                         "hyphens, at most 80 characters")
        elif not mode.startswith("100"):
            fails.append(f"{path}: must be a regular file, not a symlink or a submodule")
        elif data is None:
            fails.append(f"{path}: {size} bytes is over {changelog_files.MAX_BYTES // 1024} KB")
        else:
            try:
                changelog_files.parse(data)
            except ValueError as exc:
                fails.append(f"{path}: {exc}")
    return fails


def check_changelog_present(status, written, release):
    """`status` is (code, path) pairs of the diff; `written` the changelog files whose content is new."""
    engine = [p for _, p in status if p.startswith("agentflow/") and not p.startswith("agentflow/tests/")]
    if release or not engine or any(changelog_files.entry_name_ok(p) for p in written):
        return []
    return [f"{engine[0]} changed and no changelog file was added or edited: add changelog.d/<name>.md "
            "(changelog.d/README.md)"]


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


def check_ruff_pin(claude_md, ci_yml, pack_config):
    pins = ruff_pins(claude_md) | ruff_pins(ci_yml) | ruff_pins(pack_config)
    if len(pins) > 1:
        return [f"ruff pins differ between CLAUDE.md, .github/workflows/ci.yml and .agentflow/config.yaml: {sorted(pins)}"]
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


def check_new_file_names(added):
    return [f"{p}: a new file's name starts with `-`, which commands read as an option: remove or rename it"
            for p in added if p.rsplit("/", 1)[-1].startswith("-")]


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

def git(*args, env=None):
    return subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace",
                          check=True, env=env).stdout


def show(ref, path):
    try:
        return git("show", f"{ref}:{path}")
    except subprocess.CalledProcessError:
        return ""


def names(*args):
    """The NUL-separated fields a `-z` git command prints."""
    return [f for f in git(*args).split("\0") if f]


def tree_files(ref, folder):
    return names("ls-tree", "-r", "-z", "--name-only", ref, "--", folder)


def tree_entries(ref, folder):
    """{path: (mode, size, object id)} for the files `ref` holds under `folder`."""
    found = {}
    for row in names("ls-tree", "-r", "-l", "-z", ref, "--", folder):
        meta, path = row.split("\t", 1)
        mode, _, oid, size = meta.split()
        found[path] = (mode, int(size) if size.isdigit() else 0, oid)
    return found


def changelog_checks(mb, head, status):
    """The three `changelog.d/` checks, by name. Every file is read from a tree, and a git failure raises."""
    base_tree, head_tree = tree_entries(mb, changelog_files.DIR), tree_entries(head, changelog_files.DIR)
    entries = {}
    for path, (mode, size, oid) in head_tree.items():
        data = None
        if mode.startswith("100") and size <= changelog_files.MAX_BYTES:
            data = subprocess.run(["git", "cat-file", "blob", oid], capture_output=True, check=True).stdout
        entries[path] = (mode, size, data)
    enforced = changelog_files.README in base_tree
    files = (changelog_files.CHANGELOG, changelog_files.PYPROJECT, changelog_files.PACK)

    def texts(ref):
        present = set(names("ls-tree", "-z", "--name-only", ref, "--", *files))
        return {p: git("show", f"{ref}:{p}") for p in present}

    base, new = texts(mb), texts(head)
    changed = {p for _, p in status}
    before, after = ({p: oid for p, (_, _, oid) in tree.items() if p != changelog_files.README}
                     for tree in (base_tree, head_tree))
    release = not changelog_files.release_problems(changed, before, after, base, new)
    written = {p for p, oid in after.items() if before.get(p) != oid}
    # a repository that keeps something else in `changelog.d/` (the hook runs this there too) is not judged
    ours = enforced or changelog_files.README in head_tree
    checks = {
        "version and changelog untouched": check_version_untouched(
            changed, base, new, release, changelog_files.is_major_bump(base, new)) if enforced else None,
        "changelog files": check_changelog_entries(entries, enforced) if ours else None,
        "changelog file present": check_changelog_present(status, written, release) if enforced else None,
    }
    return checks


def worktree_tree():
    """A tree of the work tree as it stands, untracked files included and ignored ones left out. It is built in a
    copy of the index, so the real one is untouched; `copy2` keeps the mtime git compares files against."""
    with tempfile.TemporaryDirectory() as tmp:
        index = os.path.join(tmp, "index")
        shutil.copy2(git("rev-parse", "--git-path", "index").strip(), index)
        env = {**os.environ, "GIT_INDEX_FILE": index}
        git("add", "-A", env=env)
        return git("write-tree", env=env).strip()


def compare_from(base, worktree):
    """The commit the changes are counted from: the merge base with `base`, or, with `worktree` and a merge in
    progress, the commit being merged in, so what it brings doesn't count as the branch's."""
    if worktree:
        try:
            return git("rev-parse", "-q", "--verify", "MERGE_HEAD").strip()
        except subprocess.CalledProcessError:
            pass
    return git("merge-base", base, "HEAD").strip()


def main(argv=None):
    ap = argparse.ArgumentParser(description="CI policy checks for CLAUDE.md's hard rules")
    ap.add_argument("--base", required=True, help="the base branch ref, such as origin/main")
    ap.add_argument("--worktree", action="store_true", help="include uncommitted files")
    only = ap.add_mutually_exclusive_group()
    only.add_argument("--changelog", action="store_true", help="only check that the changelog file is there")
    only.add_argument("--versions", action="store_true", help="only the three changelog.d/ checks")
    args = ap.parse_args(argv)
    mb = compare_from(args.base, args.worktree)
    head = worktree_tree() if args.worktree else "HEAD"
    status = names("diff", "--name-status", "--no-renames", "-z", mb, head)
    status = list(zip(status[::2], status[1::2]))
    mine = changelog_checks(mb, head, status)
    present_check = "changelog file present"
    if args.changelog:
        return report({present_check: mine[present_check]})
    if args.versions:
        return report(mine)
    if args.worktree:
        del mine[present_check]  # every task before the last would fail it
    changed = {path for _, path in status}
    present = {path for code, path in status if not code.startswith("D")}

    def read(path):
        if not os.path.exists(path):
            return ""
        with open(path, encoding="utf-8", errors="replace") as f:
            return f.read()

    checks = {
        **mine,
        "pack schema version": check_pack_schema_version(show(mb, ".agentflow/config.yaml"), read(".agentflow/config.yaml")),
        "ruff not loosened": check_ruff_not_loosened(show(mb, "pyproject.toml"), read("pyproject.toml")),
        "golden explain files": check_golden_unchanged(changed),
        "retired prompt text": check_retired_entry(git("diff", mb, head, "--", "agentflow/prompts/"), changed),
        "feature ids kept": check_feature_ids_kept(show(mb, "docs/feature-map.md"), read("docs/feature-map.md")),
        "ruff pin": check_ruff_pin(read("CLAUDE.md"), read(".github/workflows/ci.yml"), read(".agentflow/config.yaml")),
        "file size": [f for p in sorted(present) for f in check_file_size(p, show(mb, p), read(p))],
        "new file names": check_new_file_names(sorted(path for code, path in status if code == "A")),
        "pack is config only": check_pack_config_only(tree_files(head, PACK_DIR)),
        "doubt skill not in agents": check_no_doubt_in_agents({p: read(p) for p in tree_files(head, ".claude/agents/")}),
        "plan header": [f for p in sorted(present - set(tree_files(mb, "docs/plans/")))
                        if PLAN_RE.match(p) for f in check_plan_header(p, read(p))],
    }
    terms = os.environ.get("PRIVATE_NAMES", "").splitlines()
    if terms:
        log = git("log", "--format=%H%x1f%B%x1e", f"{mb}..HEAD")
        messages = [tuple(e.strip().split("\x1f", 1)) for e in log.split("\x1e") if "\x1f" in e]
        checks["private names"] = check_private_names(terms, git("diff", mb, head), messages)
    else:
        print("skip: private names (no PRIVATE_NAMES secret)")

    return report(checks)


def report(checks):
    """Prints each check and returns the exit code. A check of `None` does not apply to this base."""
    failed = False
    for name, fails in checks.items():
        if fails is None:
            print(f"skip: {name} (the base has no {changelog_files.README})")
            continue
        print(f"{'FAIL' if fails else 'ok'}: {name}")
        for f in fails:
            print(f"  - {f}")
        failed = failed or bool(fails)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
