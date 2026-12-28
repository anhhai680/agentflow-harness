# Spec: assign versions at release (run friction 2/3) — V1

Status: approved

**Depends on:** issue-310 (on `main`, 3.123)

Issue #311. Change 2 of `docs/proposals/agentflow-run-friction-proposal.md` (approved), decisions D1 and D6 to D9.
Choices the proposal left open are marked **(here)**.

## Objective

Every PR edits `pyproject.toml`, `agentflow/pack.py` and `CHANGELOG.md`, so parallel runs claim the same number. It hit
11 of the 83 runs since 2026-12-11. The numbers don't mark releases either: the last tag is v3.0.

After this change a PR adds its own changelog file, `main` always carries the next, unreleased version, and the
maintainer assigns versions by cutting a release.

## Behaviour

### 1. Changelog files

- A PR that changes `agentflow/` outside `agentflow/tests/` adds or edits a `changelog.d/<name>.md`. Any other PR may.
- `<name>` is lowercase letters, digits and hyphens **(here: at most 80 characters)**. `changelog.d/README.md` is the
  one other file the folder holds. It describes the format and the release steps.
- **(here)** A file holds one or more of `### Added`, `### Changed`, `### Fixed` and `### Removed`, each followed by at
  least one `- ` bullet. A bullet may continue on indented lines. Nothing else is allowed: no other heading, no text
  before the first heading, no empty file.
- **(here)** The check refuses a file over 64 KB, one that is not UTF-8, and a symlink.

### 2. The policy checks (`.github/scripts/policy_checks.py`)

`check_version_bumped` goes. Three checks replace it:

| Check | Fails when | Runs in |
|---|---|---|
| version and changelog untouched | `CHANGELOG.md`, `[project] version` (read as TOML) or `ENGINE_VERSION` (bound exactly once) differs from the base, unless the diff is a release or a major bump | CI, the `policy` gate |
| changelog files well formed | a file in `changelog.d/` breaks section 1, or `changelog.d/README.md` is deleted | CI, the `policy` gate |
| changelog file present | `agentflow/` changed outside its tests and no `changelog.d/` file was added or edited, unless the diff is a release | CI, the `changelog` gate |

- **A release (here)** is recognised by what the diff does, never by a branch name or a label. All of these hold:
  - It changes only `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` and files in `changelog.d/`.
  - It deletes at least one changelog file, and adds or edits none. One may survive unchanged: a file merged to
    `main` after the release branch was cut, which the base of the PR then holds.
  - `CHANGELOG.md` gains one dated section for the base's version, and the other version sections are unchanged.
  - Both version files go to the base's next minor, and nothing else in them changes.
- **A major bump (here)** sets both version files to `<base major + 1>.0`. It may not edit `CHANGELOG.md`: it adds a
  changelog file like any other PR. This is stricter than the proposal, which exempted both.
- The `policy` gate (`--worktree`) now runs the first check too. D9 left the old check out of the gate because it failed
  every task before the last one. The new check doesn't, and it catches a session that bumps the version out of habit.
- **The `changelog` gate:** `policy_checks.py --base origin/main --worktree --changelog` runs only the third check. It
  is in `gate_sets.verify` and not in `build`, where it would fail every task until one writes the file.
- **Switch-over (here):** the first and third checks apply only when the base has `changelog.d/README.md`. So the PR
  that makes this change can move `main` to 3.124 and pass its own CI. Once it merges, every base has the file.
- `.claude/hooks/bash_guard.py`: `check_pr_version` is replaced. `gh pr create` is refused when HEAD changes `agentflow/`
  outside its tests with no changelog file, or edits the version or `CHANGELOG.md` without being a release or a major
  bump. The hook uses the functions of `policy_checks.py`, so the two can't disagree.

### 3. Versions and tests

- `main` carries the next, unreleased version. A `Retired` entry and a pack's `engine:` range name that number.
- A breaking PR raises both version files to the next major and widens `engine:` in `.agentflow/config.yaml` and the
  fixture packs. If `main` already carries an unreleased major, it leaves the version alone.
- This PR sets 3.124 and adds its own changelog file. 3.124 is the first release cut this way.
- `test_packaging.py`: the two version files stay equal. `CHANGELOG.md` no longer needs a section for the current
  version; instead no dated section is above it. `## [Unreleased]` stays, empty, as the place a release inserts below.

### 4. Releases (`.github/scripts/release.py`)

Stdlib only. It starts `git` with an argument list, never a shell, and writes UTF-8 with LF endings. It never pushes,
tags or opens a PR.

It refuses, changing nothing, when: the tree is not clean; HEAD is not `origin/main` after a fetch; there is no changelog
file, or one is malformed; the two version files disagree; `CHANGELOG.md` already has a section for the current version, or
its `## [Unreleased]` section is not empty; or the branch `release/<version>` or the tag `v<version>` exists.

Otherwise it creates `release/<version>` and makes two commits. A failure returns to where it started and deletes the
branch. The commits:

1. Collects the files into a `## [<version>] - <today>` section under `## [Unreleased]`, then deletes them. Headings are
   in the order Added, Changed, Fixed, Removed; within one heading, files are in name order. The version is unchanged.
2. Raises both version files to the next minor.

It then prints the maintainer's steps, which `changelog.d/README.md` also holds: push the branch, open the PR, merge it
with a **merge commit** (not a squash or a rebase), then tag the **first** commit `v<version>` and push the tag. The
tagged tree carries the version it is tagged with. A changelog file merged to `main` after the branch was cut stays for
the next release, and is not in the tagged tree.

### 5. The graph index's own version

Today the index follows `ENGINE_VERSION`, in `graph_build.py` (the settings digest, the store's `meta` and `_known`) and
`graph_refresh_run.py` (the stale mark).

- **(here)** A new module computes the index version: a hash of the source of the modules that build the index, read
  from the installed package. It replaces the engine version in all four places.
- The module names the hashed files, `graph_build.py` and `graph_worker.py` among them. Every engine module a hashed
  file imports directly is either hashed too or in a second list of modules that don't affect what is indexed. A test
  fails on a module in neither, so a new module can't be forgotten. The check stops at the second list: `graph_build.py`
  reaches nearly the whole engine through it. `pack.py` is in it, because it holds the engine version.
- A file that can't be read is an error, not a hash of the rest.
- Any edit to a hashed file rebuilds the index, a comment included. Line endings are normalised to LF first.
- `EXTRACTOR_VERSIONS` still decides when cached facts are extracted again. It is unchanged.
- The stale mark and playbook §18 say "another index version" instead of "another engine version".
- The upgrade to this change rebuilds each index once.

### 6. Text that states the old rule

| File | New text says |
|---|---|
| `CLAUDE.md`, "Changelog and versions" | add a changelog file; never edit the version or `CHANGELOG.md`; the major-bump case |
| `CLAUDE.md`, Commands | the pack's gates include `changelog` in `verify` |
| `ARCHITECTURES.md` §15 | the "change user-visible behaviour" and "release" rows |
| `.github/workflows/ci.yml` | the comment on the `policy` job |
| `.agentflow/prompts/parallel_eval.md` | drop `CHANGELOG.md`, `pyproject.toml` and `pack.py`'s version from the shared hot files |
| `.claude/skills/VENDORED.md` | "add a `CHANGELOG.md` line" |
| `CHANGELOG.md` header | where entries come from |
| `SETUP.md`, "Updating an existing install" | the `diff` of the installed files is the only test of a current install; the version row no longer compares |

## Settings page

No config key is added, renamed or removed. The pack gains one entry in `gates` and in `gate_sets.verify`, which are
existing keys.

## Commands

```bash
python3 .github/scripts/policy_checks.py --base origin/main --worktree              # the `policy` gate
python3 .github/scripts/policy_checks.py --base origin/main --worktree --changelog  # the `changelog` gate
python3 .github/scripts/release.py                                                  # prepare a release branch
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_policy_checks.py agentflow/tests/test_dev_guards.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate   # 0 warnings
```

## Testing

Each rule is a pure function where it can be, tested without git; the diff-level behaviour and the script are tested on
throwaway repositories.

- **Changelog file parsing:** every rule of section 1, with malformed, oversized, non-UTF-8 and symlinked input.
- **Release and major-bump recognition:** each condition broken one at a time is refused.
- **Switch-over:** a base without `changelog.d/README.md` passes; one with it enforces.
- **Modes:** `--worktree` sees an uncommitted and an untracked changelog file, and `--changelog` runs one check.
- **A failing git call** fails the check and the script. It is never read as "no changes".
- **Release script:** the two commits' content, each refusal leaving the repository untouched, LF endings, and that the
  script's own output is recognised as a release by section 2.
- **Index version:** an edit to a hashed module changes it, the closure test, and an unreadable file raising.
- The new test files join CI's `windows` job.

## Boundaries

- **Always:** the policy and release scripts stay stdlib only; a check that can't run fails.
- **Never:** push to `main` automatically; let a branch name or label skip a check; change the golden `explain` files or
  the pack's `version:` key.
- **This change** is built in an interactive session: it edits `.agentflow/**` and `.claude/**`, which a run can't. It
  merges only when no run is open (running, waiting or paused) and no pull request is open, because an older branch
  carries a version bump that the new check refuses.

## Success criteria

1. Two PRs that each change `agentflow/` and add their own changelog file merge one after the other with no conflict in
   the version or the changelog, and neither needs a new commit for it.
2. CI fails a PR that edits the version or `CHANGELOG.md` and is neither a release nor a major bump, and a PR that
   changes `agentflow/` outside its tests with no changelog file.
3. A run whose change touches `agentflow/` with no changelog file fails the `changelog` gate at verify, and passes once
   the file is written.
4. `release.py` on a throwaway repository produces two commits that pass the policy checks, with the first carrying the
   released version.
5. A version bump alone no longer rebuilds a graph index; an edit to a hashed module does.
6. The fixture packs validate with 0 warnings, the golden files don't change, and CI's `windows` job passes.

## Out of Scope (Deferred)

- The runner bumping the version at `finish`: rejected by the proposal, as it needs a protected key that runs a command.
- Repairing the old, out-of-order `CHANGELOG.md` entries.
- Creating tags or GitHub releases from CI.
- Computing `EXTRACTOR_VERSIONS` the same way: two PRs can still raise one to the same number, as today.

## Open Questions

None.
