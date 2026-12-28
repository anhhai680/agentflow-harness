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


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root = tmp_path / "repo"
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false")):
        run_git(root, "config", key, value)
    write(root, "pyproject.toml", '[project]\nversion = "1.0"\n')
    write(root, "small.py", "x = 1\n")
    commit_all(root, "initial")
    run_git(root, "checkout", "-q", "-b", "work")
    monkeypatch.chdir(root)
    monkeypatch.delenv("PRIVATE_NAMES", raising=False)
    return root


def run_checks(capsys, *extra: str) -> tuple[int, str]:
    code = policy.main(["--base", "main", *extra])
    return code, capsys.readouterr().out


def test_worktree_mode_leaves_out_the_version_check(repo, capsys):
    write(repo, "small.py", "x = 2\n")
    assert run_checks(capsys, "--worktree")[0] == 0
    code, out = run_checks(capsys)
    assert code == 1 and "FAIL: version bumped" in out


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
