"""`policy_checks.py` run over a real repository: the `--worktree` mode the pack's `policy` gate uses, which sees
uncommitted files and a merge in progress, and the names it refuses. The pure checks are in `test_dev_guards.py`."""
import importlib.util
from pathlib import Path

import pytest
from conftest import run_git

SCRIPT = Path(__file__).resolve().parents[2] / ".github" / "scripts" / "policy_checks.py"


def _load():
    spec = importlib.util.spec_from_file_location("policy_checks_over_git", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


policy = _load()


def write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


def commit_all(root: Path, message: str) -> None:
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", message)


LOG = "# Changelog\n\n## [Unreleased]\n\n## [0.9] - 2026-01-01\n\n### Added\n- old\n"
ENTRY = "### Added\n- new\n"


def bump(root: Path, version: str) -> None:
    write(root, "pyproject.toml", f'[project]\nversion = "{version}"\n')
    write(root, "agentflow/pack.py", f'ENGINE_VERSION = "{version}"\n')


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        run_git(root, "config", key, value)
    write(root, "pyproject.toml", '[project]\nversion = "1.0"\n')
    write(root, "agentflow/pack.py", 'ENGINE_VERSION = "1.0"\n')
    write(root, "CHANGELOG.md", LOG)
    write(root, "changelog.d/README.md", "how\n")
    write(root, "small.py", "x = 1\n")
    commit_all(root, "initial")
    run_git(root, "checkout", "-q", "-b", "work")
    monkeypatch.chdir(root)
    monkeypatch.delenv("PRIVATE_NAMES", raising=False)
    return root


def run_checks(capsys, *extra: str) -> tuple[int, str]:
    code = policy.main(["--base", "main", *extra])
    return code, capsys.readouterr().out


def test_worktree_mode_leaves_out_the_presence_check(repo, capsys):
    write(repo, "agentflow/new.py", "x = 2\n")
    assert run_checks(capsys, "--worktree")[0] == 0
    code, out = run_checks(capsys, "--worktree", "--changelog")
    assert code == 1 and "FAIL: changelog file present" in out
    write(repo, "changelog.d/new.md", ENTRY)  # untracked counts
    assert run_checks(capsys, "--worktree", "--changelog")[0] == 0
    commit_all(repo, "add it")
    assert run_checks(capsys)[0] == 0


def test_a_mode_change_is_not_a_changelog_file(repo, capsys):
    write(repo, "changelog.d/old.md", ENTRY)
    commit_all(repo, "an earlier change")
    run_git(repo, "branch", "-f", "main", "work")
    write(repo, "agentflow/new.py", "x = 2\n")
    run_git(repo, "add", "-A")
    run_git(repo, "update-index", "--chmod=+x", "changelog.d/old.md")
    run_git(repo, "commit", "-q", "-m", "chmod")
    assert run_checks(capsys, "--changelog")[0] == 1


def test_a_version_hidden_behind_a_decoy_is_refused(repo, capsys):
    write(repo, "pyproject.toml", '[tool.decoy]\nversion = "1.0"\n[project]\nversion = "99.0"\n')
    write(repo, "agentflow/pack.py", 'ENGINE_VERSION = "1.0"\nENGINE_VERSION = "99.0"\n')
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and "pyproject.toml: the version changed" in out and "pack.py: the version changed" in out


def test_an_unreadable_version_is_refused_even_when_the_base_was_too(repo, capsys):
    write(repo, "agentflow/pack.py", "x = 1\n")
    commit_all(repo, "no version")
    run_git(repo, "branch", "-f", "main", "work")
    write(repo, "agentflow/pack.py", "x = 2\n")
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and "pack.py: the version changed" in out


def test_another_use_of_changelog_d_is_not_judged(repo, capsys):
    run_git(repo, "rm", "-q", "changelog.d/README.md")
    write(repo, "changelog.d/12.bugfix", "towncrier\n")
    commit_all(repo, "theirs")
    run_git(repo, "branch", "-f", "main", "work")
    assert run_checks(capsys, "--versions")[0] == 0


def test_engine_tests_and_other_files_need_no_changelog_file(repo, capsys):
    write(repo, "agentflow/tests/test_x.py", "x = 2\n")
    write(repo, "docs/a.md", "a\n")
    assert run_checks(capsys, "--worktree", "--changelog")[0] == 0


@pytest.mark.parametrize("path, text", [
    ("CHANGELOG.md", LOG + "- more\n"),
    ("pyproject.toml", '[project]\nversion = "1.1"\n'),
    ("agentflow/pack.py", 'ENGINE_VERSION = "1.1"\n'),
])
def test_a_version_or_changelog_edit_is_refused(repo, capsys, path, text):
    write(repo, path, text)
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and "FAIL: version and changelog untouched" in out


def test_a_major_bump_may_set_the_version_but_not_the_changelog(repo, capsys):
    bump(repo, "2.0")
    write(repo, "changelog.d/breaking.md", ENTRY)
    commit_all(repo, "break")
    assert run_checks(capsys)[0] == 0
    write(repo, "CHANGELOG.md", LOG + "- more\n")
    assert run_checks(capsys, "--worktree")[0] == 1


def test_a_release_passes(repo, capsys):
    write(repo, "changelog.d/a.md", ENTRY)
    commit_all(repo, "a change")
    run_git(repo, "branch", "-f", "main", "work")
    (repo / "changelog.d" / "a.md").unlink()
    write(repo, "CHANGELOG.md", LOG.replace("## [0.9]", "## [1.0] - 2026-02-02\n\n### Added\n- new\n\n## [0.9]"))
    commit_all(repo, "collect")
    bump(repo, "1.1")
    commit_all(repo, "next")
    code, out = run_checks(capsys, "--versions")
    assert code == 0, out
    assert run_checks(capsys)[0] == 0


def test_the_checks_wait_for_the_base_to_have_the_readme(repo, capsys):
    run_git(repo, "checkout", "-q", "main")
    (repo / "changelog.d" / "README.md").unlink()
    commit_all(repo, "before the switch")
    run_git(repo, "checkout", "-q", "-B", "work", "main")
    bump(repo, "1.1")
    write(repo, "changelog.d/README.md", "how\n")
    commit_all(repo, "switch over")
    code, out = run_checks(capsys)
    assert code == 0 and "skip: version and changelog untouched" in out


def test_a_bad_changelog_file_and_a_deleted_readme_are_refused(repo, capsys):
    write(repo, "changelog.d/Bad_Name.md", ENTRY)
    write(repo, "changelog.d/empty.md", "")
    write(repo, "changelog.d/sub/x.md", ENTRY)
    write(repo, "changelog.d/big.md", "### Added\n- " + "x" * 70000)
    (repo / "changelog.d" / "README.md").unlink()
    code, out = run_checks(capsys, "--worktree")
    assert code == 1
    for part in ("Bad_Name.md", "empty.md", "sub/x.md", "over 64 KB", "README.md is deleted"):
        assert part in out


def test_a_symlinked_changelog_file_is_refused(repo, capsys):
    run_git(repo, "config", "core.symlinks", "true")  # git on Windows may otherwise store a plain file
    try:
        (repo / "changelog.d" / "link.md").symlink_to("README.md")
    except OSError:
        pytest.skip("symlinks are not available")
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and "not a symlink" in out


def test_a_failing_git_call_is_not_read_as_no_change(repo):
    with pytest.raises(policy.subprocess.CalledProcessError):
        policy.main(["--base", "no-such-branch"])


@pytest.mark.parametrize("staged", [False, True])
def test_worktree_mode_sees_uncommitted_and_untracked_files(repo, capsys, staged):
    write(repo, "big.py", "x = 1\n" * 1001)
    if staged:
        run_git(repo, "add", "big.py")
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and "big.py has 1001 lines" in out


def test_worktree_mode_leaves_the_index_alone(repo, capsys):
    write(repo, "new.py", "x = 1\n")
    write(repo, "small.py", "x = 2\n")
    before = run_git(repo, "status", "--porcelain")
    run_checks(capsys, "--worktree")
    assert run_git(repo, "status", "--porcelain") == before


def test_ignored_files_are_not_checked(repo, capsys):
    write(repo, ".gitignore", "scratch/\n")
    write(repo, "scratch/-junk", "")
    assert run_checks(capsys, "--worktree")[0] == 0


@pytest.mark.parametrize("name", ["-i", "docs/-notes.md"])
def test_a_new_file_named_with_a_dash_is_refused(repo, capsys, name):
    write(repo, name, "")
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and name in out
    commit_all(repo, "add it")
    code, out = run_checks(capsys)
    assert code == 1 and "starts with `-`" in out


def test_a_merge_in_progress_is_compared_with_its_target(repo, capsys):
    write(repo, "small.py", "x = 2\n")
    commit_all(repo, "the run's change")
    run_git(repo, "checkout", "-q", "main")
    write(repo, "big.py", "x = 1\n" * 1001)  # what main did is not the run's
    commit_all(repo, "a big file on main")
    run_git(repo, "checkout", "-q", "work")
    run_git(repo, "merge", "--no-commit", "--no-ff", "main")
    assert run_checks(capsys, "--worktree")[0] == 0
    write(repo, "mine.py", "x = 1\n" * 1001)
    code, out = run_checks(capsys, "--worktree")
    assert code == 1 and "mine.py" in out and "big.py" not in out


def test_git_output_is_read_as_utf8(repo, capsys, monkeypatch):
    write(repo, "docs/feature-map.md", "### `café`\n")
    commit_all(repo, "add a feature")
    run_git(repo, "branch", "-f", "main", "work")
    monkeypatch.setattr("locale.getpreferredencoding", lambda do_setlocale=True: "cp1252")
    assert policy.show("main", "docs/feature-map.md") == "### `café`\n"
