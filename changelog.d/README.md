# Changelog files and releases

A pull request never edits the version or `CHANGELOG.md`. CI refuses it.

## Add a changelog file

A PR that changes `agentflow/` outside `agentflow/tests/` adds or edits `changelog.d/<name>.md`. Any other PR may.
`<name>` is lowercase letters, digits and hyphens, at most 80 characters. The file holds one or more of these
headings, each once and each with at least one bullet:

```markdown
### Added
- What a user can now do.
  A bullet may continue on indented lines.

### Fixed
- What no longer goes wrong.
```

The headings are `Added`, `Changed`, `Fixed` and `Removed`. Nothing else goes in the file: at most 64 KB of UTF-8.

## Version numbers

`main` always carries the next, unreleased version, in `pyproject.toml` and `agentflow/pack.py`. A `Retired` entry and
a pack's `engine:` range name that number.

A breaking PR raises both files to the next major (`X.0`), widens `engine:` in `.agentflow/config.yaml` and the fixture
packs, and adds its changelog file. If `main` already carries an unreleased major, it leaves the version alone.

## Cut a release (maintainer)

1. On a clean checkout of `origin/main`, run `python3 .github/scripts/release.py`. It creates `release/<version>` with
   two commits: the first collects these files into `CHANGELOG.md`, the second moves to the next version.
2. Push the branch and open a pull request.
3. Merge it with a **merge commit**. Not a squash and not a rebase: the tag needs the first commit.
4. Tag the **first** commit `v<version>` and push the tag. The script prints the commands.

A changelog file merged to `main` after the branch was cut stays for the next release.
