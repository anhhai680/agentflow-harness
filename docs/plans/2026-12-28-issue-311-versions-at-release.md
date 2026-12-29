# Assign versions at release Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: executing-plans, in the interactive session that wrote this plan. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** a PR adds a `changelog.d/` file instead of bumping the version, and a release script assigns versions.

**Architecture:** pure rules in `.github/scripts/changelog_files.py`, used by `policy_checks.py` and `release.py`; the Bash hook runs `policy_checks.py` itself. The graph index gets a source-hash version.

**Tech Stack:** Python 3.12 stdlib, git, pytest.

**Spec:** `docs/specs/agentflow-issue-311.md`

## Global Constraints

- Scripts are stdlib only, start `git` with an argument list, and write UTF-8 with LF endings.
- Changelog files: `changelog.d/[a-z0-9-]{1,80}.md`, at most 64 KB, UTF-8, no symlink; headings `Added`, `Changed`, `Fixed`, `Removed` only.
- A check that can't run fails. No branch name or label skips a check. Nothing pushes or tags.
- Switch-over: the version and presence checks apply only when the base has `changelog.d/README.md`.
- Never touch `agentflow/tests/fixtures/explain/**` or the pack's `version:` key.

## Review Focus

- A changelog file with CRLF endings or a BOM (a Windows editor): CRLF parses; a BOM is refused with a clear message.
- A `changelog.d/` subfolder or non-`.md` file: refused.
- `release.py` run from a subfolder: works on the repository root.
- A release PR that also edits an old `CHANGELOG.md` section: refused.
- An installed engine without a hashed source file: the build fails with a message, never a partial hash.

---

### Task 1: Changelog file rules

**Files:** Create `.github/scripts/changelog_files.py`, `changelog.d/README.md`; Test `agentflow/tests/test_changelog_files.py`

**Interfaces — Produces:** `DIR`, `README`, `HEADINGS`, `MAX_BYTES`, `entry_name_ok(path) -> bool`, `parse(data: bytes) -> dict[str, list[str]]` (raises `ValueError`), `render(version, date, entries) -> str`, `insert(changelog, section) -> str`, `sections(changelog) -> dict[str, str]`, `pyproject_version(text)`, `pack_version(text) -> str | None`, `release_problems(changed, base_entries, head_entries, base, head) -> list[str]` and `is_major_bump(base, head) -> bool`, where `base`/`head` map a path to its text.

- [ ] Write failing tests for each rule of spec §1 and each release and major-bump condition of §2.
- [ ] Implement; run `test_changelog_files.py`; commit.

### Task 2: Policy checks

**Files:** Modify `.github/scripts/policy_checks.py`; Test `agentflow/tests/test_policy_checks.py`, `agentflow/tests/test_dev_guards.py`

**Interfaces — Consumes:** Task 1. **Produces:** flags `--changelog` (presence check only) and `--versions` (the three changelog checks only, on HEAD); each failing check prints `FAIL: <name>`.

- [ ] Failing tests on throwaway repos: uncommitted and untracked files, base without README, deleted README, symlink, release, major bump, failing git call.
- [ ] Replace `check_version_bumped`; run both test files; commit.

### Task 3: Release script

**Files:** Create `.github/scripts/release.py`; Test `agentflow/tests/test_release.py`

**Interfaces — Consumes:** Task 1. **Produces:** `main(argv) -> int`, option `--date YYYY-MM-DD`.

- [ ] Failing tests: the two commits, each refusal of spec §4 leaving HEAD and the tree untouched, LF endings, `policy_checks.py --versions` passes on the result.
- [ ] Implement; run; commit.

### Task 4: Graph index version

**Files:** Create `agentflow/graph_index_version.py`; Modify `graph_build.py`, `graph_refresh_run.py`, playbook §18, `ARCHITECTURES.md`; Test `agentflow/tests/test_graph_index_version.py` and the engine-version tests in `test_graph_build.py`, `test_graph_languages.py`, `test_graph_refresh_run.py`

**Interfaces — Produces:** `HASHED`, `UNRELATED: tuple[str, ...]`, `index_version() -> str`, `digest(root: Path) -> str` (raises `OSError`). Meta and settings key `index` replaces `engine`.

- [ ] Failing tests: an edit changes the digest, CRLF doesn't, a missing file raises, direct imports of hashed files are listed, an engine version bump alone rebuilds nothing.
- [ ] Implement; run the graph test files; commit.

### Task 5: Gate, hook and the old rule's text

**Files:** Modify `.agentflow/config.yaml`, `.agentflow/prompts/parallel_eval.md`, `.claude/hooks/bash_guard.py`, `.claude/skills/VENDORED.md`, `CLAUDE.md`, `ARCHITECTURES.md`, `.github/workflows/ci.yml`, `SETUP.md`; Test `agentflow/tests/test_dev_guards.py`

**Interfaces — Consumes:** Task 2's `--versions`.

- [ ] Failing hook tests: `gh pr create` refused without a changelog file and with a version edit; allowed for a release and before switch-over.
- [ ] Replace `check_pr_version`; add the `changelog` gate; edit the text of spec §6; add the new tests to CI's `windows` job; `validate` shows 0 warnings; commit.

### Task 6: Switch-over

**Files:** Modify `pyproject.toml`, `agentflow/pack.py`, `CHANGELOG.md` header, `agentflow/tests/test_packaging.py`, `.claude/hooks` docs if needed; Create `changelog.d/assign-versions-at-release.md`

- [ ] Change `test_changelog_has_an_entry_for_the_current_version` to "no dated section above the current version"; set 3.124; add the file.
- [ ] Run the touched tests, the `portability` gate, both gate modes, `ruff`, `validate`; commit; `security-auditor` review of the policy, release and hook changes.
