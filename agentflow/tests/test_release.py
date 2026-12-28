"""`.github/scripts/release.py` run over a real repository with a real remote."""

from __future__ import annotations

import importlib.util
from pathlib import Path

import pytest

from conftest import run_git

SCRIPTS = Path(__file__).resolve().parents[2] / ".github" / "scripts"


def _load(name):
    spec = importlib.util.spec_from_file_location(f"{name}_under_test", SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


release = _load("release")
policy = _load("policy_checks")

LOG = "# Changelog\n\n## [Unreleased]\n\n## [3.1] - 2026-01-01\n\n### Added\n- old\n"


def write(root: Path, path: str, text: str) -> None:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(text.encode("utf-8"))


def commit_all(root: Path, message: str) -> None:
    run_git(root, "add", "-A")
    run_git(root, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    root, remote = tmp_path / "repo", tmp_path / "remote.git"
    root.mkdir()
    run_git(tmp_path, "init", "-q", "--bare", "-b", "main", str(remote))
    run_git(root, "init", "-q", "-b", "main")
    for key, value in (("user.name", "Test"), ("user.email", "test@example.com"), ("commit.gpgsign", "false"),
                       ("core.autocrlf", "false")):
        run_git(root, "config", key, value)
    write(root, "pyproject.toml", '[project]\nversion = "3.2"  # c\n')
    write(root, "agentflow/pack.py", 'ENGINE_VERSION = "3.2"  # c\n')
    write(root, "CHANGELOG.md", LOG)
    write(root, "changelog.d/README.md", "how\n")
    write(root, "changelog.d/b.md", "### Fixed\n- from b\n")
    write(root, "changelog.d/a.md", "### Added\n- from a\n\n### Fixed\n- first fix\n")
    commit_all(root, "initial")
    run_git(root, "remote", "add", "origin", str(remote))
    run_git(root, "push", "-q", "origin", "main")
    run_git(root, "fetch", "-q", "origin")  # a newer git adds origin/HEAD on the first fetch
    monkeypatch.chdir(root)
    return root


def state(root: Path) -> tuple[str, ...]:
    return tuple(run_git(root, *args) for args in (("rev-parse", "HEAD"), ("status", "--porcelain"), ("branch", "-a")))


def test_two_commits(repo, capsys):
    assert release.main(["--date", "2027-01-02"]) == 0
    out = capsys.readouterr().out
    assert run_git(repo, "branch", "--show-current").strip() == "release/3.2"
    first = run_git(repo, "rev-parse", "HEAD~1").strip()
    assert f"git tag v3.2 {first}" in out and "merge commit" in out
    log = run_git(repo, "show", f"{first}:CHANGELOG.md")
    assert ("## [Unreleased]\n\n## [3.2] - 2027-01-02\n\n### Added\n- from a\n\n### Fixed\n- first fix\n- from b\n"
            "\n## [3.1]") in log
    assert 'version = "3.2"' in run_git(repo, "show", f"{first}:pyproject.toml")
    assert (repo / "pyproject.toml").read_bytes() == b'[project]\nversion = "3.3"  # c\n'
    assert (repo / "agentflow" / "pack.py").read_bytes() == b'ENGINE_VERSION = "3.3"  # c\n'
    assert b"\r" not in (repo / "CHANGELOG.md").read_bytes()
    assert sorted(p.name for p in (repo / "changelog.d").iterdir()) == ["README.md"]
    assert policy.main(["--base", "origin/main", "--versions"]) == 0, capsys.readouterr().out


def test_a_checkout_with_windows_endings_is_released_with_lf(repo):
    run_git(repo, "config", "core.autocrlf", "true")
    (repo / "CHANGELOG.md").unlink()
    run_git(repo, "checkout", "-q", "--", "CHANGELOG.md")
    assert b"\r\n" in (repo / "CHANGELOG.md").read_bytes()
    assert release.main([]) == 0
    assert b"\r" not in (repo / "CHANGELOG.md").read_bytes()


def test_it_runs_from_a_subfolder(repo, monkeypatch):
    monkeypatch.chdir(repo / "changelog.d")
    assert release.main([]) == 0


def dirty(root):
    write(root, "loose.txt", "x\n")


def not_origin_main(root):
    run_git(root, "commit", "-q", "--allow-empty", "-m", "local only")


def no_files(root):
    run_git(root, "rm", "-q", "changelog.d/a.md", "changelog.d/b.md")
    push(root)


def push(root):
    commit_all(root, "change")
    run_git(root, "push", "-q", "origin", "main")


def malformed(root):
    write(root, "changelog.d/bad.md", "nope\n")
    push(root)


def disagree(root):
    write(root, "agentflow/pack.py", 'ENGINE_VERSION = "3.9"\n')
    push(root)


def has_section(root):
    write(root, "CHANGELOG.md", LOG.replace("[3.1]", "[3.2]"))
    push(root)


def branch_exists(root):
    run_git(root, "branch", "release/3.2")


def remote_branch_exists(root):
    run_git(root, "push", "-q", "origin", "main:release/3.2")


def unreleased_has_text(root):
    write(root, "CHANGELOG.md", LOG.replace("## [Unreleased]\n", "## [Unreleased]\n\n### Fixed\n- x\n"))
    push(root)


def decoy_version(root):
    write(root, "pyproject.toml", '[tool.x]\nversion = "3.2"\n[project]\nversion = "3.2"\n')
    push(root)


def tag_exists(root):
    run_git(root, "tag", "v3.2")


@pytest.mark.parametrize("break_it", [dirty, not_origin_main, no_files, malformed, disagree, has_section,
                                      branch_exists, remote_branch_exists, tag_exists, unreleased_has_text,
                                      decoy_version])
def test_a_refusal_changes_nothing(repo, capsys, break_it):
    break_it(repo)
    before = state(repo)
    assert release.main([]) == 1
    assert capsys.readouterr().err.startswith("release: ")
    assert state(repo) == before


@pytest.mark.parametrize("failing", [1, 2])
def test_a_failed_commit_leaves_nothing_behind(repo, monkeypatch, capsys, failing):
    real, seen = release.git, []

    def git(*args):
        if args[0] == "commit":
            seen.append(args)
            if len(seen) == failing:
                raise release.Refusal("git commit failed: hook")
        return real(*args)

    monkeypatch.setattr(release, "git", git)
    before = state(repo)
    assert release.main([]) == 1 and "hook" in capsys.readouterr().err
    assert state(repo) == before
    assert run_git(repo, "branch", "--show-current").strip() == "main"


def test_a_file_merged_after_the_cut_does_not_fail_the_release(repo, capsys):
    assert release.main([]) == 0
    run_git(repo, "checkout", "-q", "main")
    write(repo, "changelog.d/later.md", "### Added\n- later\n")
    push(repo)
    run_git(repo, "checkout", "-q", "-b", "merge-ref")
    run_git(repo, "merge", "-q", "--no-ff", "-m", "merge", "release/3.2")
    capsys.readouterr()
    assert policy.main(["--base", "origin/main", "--versions"]) == 0, capsys.readouterr().out


def test_a_bad_date_is_refused(repo):
    before = state(repo)
    assert release.main(["--date", "tomorrow"]) == 1
    assert state(repo) == before


def test_a_failing_git_call_stops_it(repo, capsys):
    run_git(repo, "remote", "set-url", "origin", str(repo / "nowhere"))
    assert release.main([]) == 1 and "git fetch" in capsys.readouterr().err
