#!/usr/bin/env python3
"""Prepare a release branch from `changelog.d/` (issue-311; the steps are in `changelog.d/README.md`).

    python3 .github/scripts/release.py

It creates `release/<version>` with two commits: the first collects the changelog files into `CHANGELOG.md` under the
version `main` carries, the second moves both version files to the next one. It never pushes, tags or opens a pull
request, and it changes nothing when it refuses. Stdlib only, and no shell.
"""
import argparse
import datetime
import os
import subprocess
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import changelog_files


class Refusal(Exception):
    pass


def git(*args):
    proc = subprocess.run(["git", *args], capture_output=True, text=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        why = (proc.stderr.strip() or proc.stdout.strip() or f"exit {proc.returncode}")
        raise Refusal(f"git {' '.join(args[:2])} failed: {why}")
    return proc.stdout


def read(path):
    with open(path, "rb") as f:
        return f.read().decode("utf-8").replace("\r\n", "\n")  # a checkout may convert endings; we write LF


def write(path, text):
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(text)


def entries():
    """{path: parsed} for the tracked changelog files, in name order."""
    found = {}
    for row in git("ls-files", "-s", "-z", "--", changelog_files.DIR).split("\0"):
        if not row:
            continue
        meta, path = row.split("\t", 1)
        if path == changelog_files.README:
            continue
        if not changelog_files.entry_name_ok(path) or not meta.startswith("100"):
            raise Refusal(f"{path} is not a changelog file (changelog.d/README.md)")
        with open(path, "rb") as f:
            data = f.read(changelog_files.MAX_BYTES + 1)
        try:
            found[path] = changelog_files.parse(data)
        except ValueError as exc:
            raise Refusal(f"{path}: {exc}") from exc
    if not found:
        raise Refusal("there is no changelog file to release")
    return dict(sorted(found.items()))


def plan(date):
    """Every check, before anything changes: (version, next version, parsed files, new CHANGELOG.md)."""
    if git("status", "--porcelain").strip():
        raise Refusal("the work tree is not clean")
    git("fetch", "--tags", "origin")
    if git("rev-parse", "HEAD") != git("rev-parse", "origin/main"):
        raise Refusal("HEAD is not origin/main: check it out first")
    version = changelog_files.pyproject_version(read(changelog_files.PYPROJECT))
    following = changelog_files.next_minor(version)
    if following is None or changelog_files.pack_version(read(changelog_files.PACK)) != version:
        raise Refusal("pyproject.toml and agentflow/pack.py must carry one X.Y version")
    log = read(changelog_files.CHANGELOG)
    if version in changelog_files.sections(log):
        raise Refusal(f"CHANGELOG.md already has a section for {version}")
    if (git("for-each-ref", f"refs/heads/release/{version}", f"refs/remotes/origin/release/{version}")
            or git("for-each-ref", f"refs/tags/v{version}")):
        raise Refusal(f"release/{version} or the tag v{version} already exists")
    if changelog_files.sections(log).get("Unreleased", "") != "## [Unreleased]":
        raise Refusal("CHANGELOG.md has no empty `## [Unreleased]` section: move what it holds to changelog.d/")
    project = changelog_files.set_version(changelog_files.PYPROJECT, read(changelog_files.PYPROJECT), following)
    if changelog_files.pyproject_version(project) != following:
        raise Refusal("pyproject.toml: the first `version =` line must be the one under [project]")
    found = entries()
    try:
        section = changelog_files.render(version, date, list(found.values()))
        new_log = changelog_files.insert(log, section)
    except ValueError as exc:
        raise Refusal(str(exc)) from exc
    return version, following, found, new_log


def release(date):
    os.chdir(git("rev-parse", "--show-toplevel").strip())
    version, following, found, new_log = plan(date)
    branch = f"release/{version}"
    start = git("rev-parse", "--abbrev-ref", "HEAD").strip()
    start = git("rev-parse", "HEAD").strip() if start == "HEAD" else start
    git("checkout", "-q", "-b", branch)
    try:
        first = commits(version, following, found, new_log)
    except BaseException:
        git("checkout", "-q", "-f", start)  # the tree was clean, so this drops only what the script wrote
        git("branch", "-q", "-D", branch)
        raise
    print(f"{branch} is ready. Next:\n"
          f"  git push -u origin {branch}\n"
          f"  gh pr create --base main --title \"Release {version}\"\n"
          "Merge it with a merge commit, not a squash or a rebase. Then:\n"
          f"  git tag v{version} {first}\n"
          f"  git push origin v{version}")


def commits(version, following, found, new_log):
    """Makes the two commits and returns the first one's id."""
    write(changelog_files.CHANGELOG, new_log)
    git("rm", "-q", "--", *found)
    git("add", "--", changelog_files.CHANGELOG)
    git("commit", "-q", "-m", f"Release {version}")
    first = git("rev-parse", "HEAD").strip()
    for path in (changelog_files.PYPROJECT, changelog_files.PACK):
        write(path, changelog_files.set_version(path, read(path), following))
        git("add", "--", path)
    git("commit", "-q", "-m", f"Start {following}")
    return first


def main(argv=None):
    ap = argparse.ArgumentParser(description="Prepare a release branch from changelog.d/")
    ap.add_argument("--date", default=datetime.date.today().isoformat(), help="the release date, YYYY-MM-DD")
    args = ap.parse_args(argv)
    cwd = os.getcwd()
    try:
        try:
            date = datetime.date.fromisoformat(args.date).isoformat()
        except ValueError as exc:
            raise Refusal(f"--date {args.date!r} is not YYYY-MM-DD") from exc
        release(date)
    except (Refusal, OSError, UnicodeDecodeError) as exc:
        print(f"release: {exc}", file=sys.stderr)
        return 1
    finally:
        os.chdir(cwd)
    return 0


if __name__ == "__main__":
    sys.exit(main())
