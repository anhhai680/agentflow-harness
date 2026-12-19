"""`user_seed`: the user config that `init` and `doctor` create once, when there is none (issue #230)."""

from __future__ import annotations

import ast
import os
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath

import pytest
import yaml

from agentflow import doctor, flow, layers, pack, platform_compat, safeio, user_seed
from conftest import run_git

HOME = PurePosixPath("/Users/me")
WIN_HOME = PureWindowsPath(r"C:\Users\me")
NO_ROOT = "workspace.roots can't name the repository's folder"
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes and symlinks")


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    """A git repo at tmp/work/proj, so its parent folder (tmp/work) is the default root."""
    root = tmp_path / "work" / "proj"
    root.mkdir(parents=True)
    run_git(root, "init", "-q", "-b", "main")
    return root.resolve()


# --- the pure rules ---------------------------------------------------------------------------------------------


@pytest.mark.parametrize("parent, home, expected", [
    (HOME, HOME, (None, "the repository's folder is your home folder")),
    (PurePosixPath("/"), HOME, (None, "the repository's folder is a filesystem root")),
    (PurePosixPath("/Users"), HOME, (None, "the repository's folder holds your home folder")),
    (PurePosixPath("/Users/me/code/work"), HOME, ("~/code/work", "")),
    (PurePosixPath("/srv/src"), HOME, ("/srv/src", "")),
    (PureWindowsPath(r"C:\Users\me\src"), WIN_HOME, ("~/src", "")),
    (PureWindowsPath(r"D:\src"), WIN_HOME, (None, NO_ROOT)),
])
def test_root_entry_follows_the_table(parent, home, expected):
    assert user_seed.root_entry(parent, home) == expected


def test_root_entry_keeps_spaces_and_unicode():
    parent = PurePosixPath("/Users/me/código/my app")
    assert user_seed.root_entry(parent, HOME) == ("~/código/my app", "")


def test_control_character_never_prints_raw(monkeypatch):
    entry, reason = user_seed.root_entry(PurePosixPath("/srv/a\nb"), HOME)
    if entry is None:
        assert reason == NO_ROOT
    else:
        assert layers.workspace_settings({"roots": [entry]}).roots == (entry,)
    row = _doctor_row(monkeypatch, user_seed.Seeded("wrote", Path("/srv/a\nb/config.yaml"), "/srv/a\nb", ""))
    assert "\n" not in row.detail


def test_render_round_trips_a_root():
    loaded = yaml.safe_load(user_seed.render("~/code"))
    assert loaded == {"workspace": {"roots": ["~/code"]}}
    assert layers.workspace_settings(loaded["workspace"]).roots == ("~/code",)


def test_render_without_a_root_is_fixed_comments():
    text = user_seed.render(None)
    assert yaml.safe_load(text) is None
    assert text == user_seed.render(None)
    assert all(line.startswith("#") for line in text.splitlines())
    assert text.endswith("\n") and not text.endswith("\n\n")


def test_seed_errors_is_exact():
    assert user_seed.SEED_ERRORS == (OSError, RuntimeError, ValueError, platform_compat.PlatformUnsupported)


def test_shown_uses_a_tilde_under_the_home_folder_only(tmp_path, monkeypatch):
    home = tmp_path / "h"
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: home))
    assert user_seed._shown(home / ".config" / "agentflow" / "config.yaml") == "~/.config/agentflow/config.yaml"
    assert user_seed._shown(tmp_path / "elsewhere" / "config.yaml") == str(tmp_path / "elsewhere" / "config.yaml")


# --- on disk ----------------------------------------------------------------------------------------------------


@POSIX_ONLY
def test_seed_writes_the_parent_as_root(repo):
    result = user_seed.seed(repo)
    path = layers.user_config_path()
    expected_root = user_seed.root_entry(pack.checkout_root(repo).parent, Path.home().resolve())[0]
    assert (result.outcome, result.path, result.root, result.reason) == ("wrote", path, expected_root, "")
    assert expected_root is not None
    assert path.stat().st_mode & 0o777 == 0o600
    assert yaml.safe_load(path.read_text(encoding="utf-8")) == {"workspace": {"roots": [expected_root]}}
    assert layers.load_user_settings().workspace.roots == (expected_root,)


def test_a_second_seed_is_present_and_writes_nothing(repo):
    user_seed.seed(repo)
    path = layers.user_config_path()
    before = (path.read_bytes(), path.stat().st_mtime_ns)
    again = user_seed.seed(repo)
    assert again == user_seed.Seeded("present", path, None, "")
    assert (path.read_bytes(), path.stat().st_mtime_ns) == before


@POSIX_ONLY
@pytest.mark.parametrize("kind", ["file", "folder", "symlink", "dangling", "symlinked-dir"])
def test_seed_leaves_what_is_there(repo, tmp_path, kind):
    home = Path(os.environ["XDG_CONFIG_HOME"])
    path = layers.user_config_path()
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    if kind == "symlinked-dir":
        home.mkdir(parents=True)
        path.parent.symlink_to(elsewhere, target_is_directory=True)
    else:
        path.parent.mkdir(parents=True)
    target = elsewhere / "target.yaml"
    if kind == "file":
        path.write_text("keep: me\n", encoding="utf-8")
    elif kind == "folder":
        path.mkdir()
    elif kind == "symlink":
        target.write_text("keep: me\n", encoding="utf-8")
        path.symlink_to(target)
    elif kind == "dangling":
        path.symlink_to(target)
    result = user_seed.seed(repo)
    assert result == user_seed.Seeded("present", path, None, "")
    if kind == "file":
        assert path.read_text(encoding="utf-8") == "keep: me\n"
    elif kind == "folder":
        assert path.is_dir() and not any(path.iterdir())
    elif kind == "symlink":
        assert path.is_symlink() and target.read_text(encoding="utf-8") == "keep: me\n"
    elif kind == "dangling":
        assert path.is_symlink() and not target.exists()
    else:
        assert list(elsewhere.iterdir()) == []


@POSIX_ONLY
def test_seed_roots_the_resolved_parent(repo, tmp_path):
    link = tmp_path / "link"
    link.symlink_to(repo, target_is_directory=True)
    home = Path.home().resolve()
    result = user_seed.seed(link)
    assert result.root == user_seed.root_entry(repo.parent, home)[0]
    assert result.root != user_seed.root_entry(tmp_path.resolve(), home)[0]


def test_parent_is_home_gives_comments_only(repo, monkeypatch, capsys):
    parent = pack.checkout_root(repo).parent
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: parent))
    result = user_seed.seed(repo)
    assert result == user_seed.Seeded("wrote", layers.user_config_path(), None,
                                      "the repository's folder is your home folder")
    assert layers.user_config_path().read_text(encoding="utf-8") == user_seed.render(None)
    flow.main(["workspace", "list"])
    assert "no workspace" in capsys.readouterr().out


# --- failures and cleanup ---------------------------------------------------------------------------------------


def _failing_write(monkeypatch, exc, *, drop: str | None = None):
    """A `write_new` that makes the folder as the real one does, then fails with `exc`."""
    def fake(path, text, mode=0o644):
        safeio.ensure_dir(Path(path).parent)
        if drop:
            (Path(path).parent / drop).write_text("x", encoding="utf-8")
        raise exc

    monkeypatch.setattr(user_seed.safeio, "write_new", fake)


@pytest.mark.parametrize("exc, outcome", [
    (FileExistsError(), "present"),
    (safeio.SymlinkRefused(40, "x"), "present"),
    (platform_compat.PlatformUnsupported("stub"), "present"),
    (PermissionError(13, "Permission denied"), "failed"),
    (RuntimeError(), "failed"),
    (ValueError("bad"), "failed"),
])
def test_seed_never_raises_a_seed_error(repo, monkeypatch, exc, outcome):
    _failing_write(monkeypatch, exc)
    result = user_seed.seed(repo)
    assert result.outcome == outcome
    assert result.path == layers.user_config_path() and result.root is None
    assert not result.path.exists()
    if outcome == "present":
        assert result.reason == ""
    else:
        assert result.reason == (str(exc) or type(exc).__name__)


def test_seed_without_a_config_path_is_failed_with_no_path(repo, monkeypatch):
    def no_home():
        raise RuntimeError("no home folder")

    monkeypatch.setattr(user_seed.layers, "user_config_path", no_home)
    assert user_seed.seed(repo) == user_seed.Seeded("failed", None, None, "no home folder")


def test_seed_removes_only_the_folders_it_created(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "new" / "cfg"))
    _failing_write(monkeypatch, platform_compat.PlatformUnsupported("stub"))
    assert user_seed.seed(repo).outcome == "present"
    assert not (tmp_path / "new").exists()


def test_seed_keeps_a_folder_that_was_there(repo, tmp_path, monkeypatch):
    cfg = tmp_path / "there"
    cfg.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(cfg))
    _failing_write(monkeypatch, PermissionError(13, "denied"))
    assert user_seed.seed(repo).outcome == "failed"
    assert cfg.is_dir() and not (cfg / "agentflow").exists()


def test_seed_keeps_a_created_folder_that_is_not_empty(repo, tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "new" / "cfg"))
    _failing_write(monkeypatch, PermissionError(13, "denied"), drop="other.txt")
    assert user_seed.seed(repo).outcome == "failed"
    assert (tmp_path / "new" / "cfg" / "agentflow" / "other.txt").is_file()


def test_seed_ignores_an_rmdir_error(repo, monkeypatch):
    def boom(self):
        raise OSError("busy")

    _failing_write(monkeypatch, PermissionError(13, "denied"))
    monkeypatch.setattr(Path, "rmdir", boom)
    assert user_seed.seed(repo).outcome == "failed"


@POSIX_ONLY
def test_a_make_owner_only_error_keeps_wrote(repo, monkeypatch):
    def boom(path, *, directory):
        raise platform_compat.PlatformUnsupported("stub")

    monkeypatch.setattr(user_seed.platform_compat, "make_owner_only", boom)
    result = user_seed.seed(repo)
    assert result.outcome == "wrote" and result.path.is_file()


def test_seed_lets_keyboard_interrupt_through(repo, monkeypatch):
    _failing_write(monkeypatch, KeyboardInterrupt())
    with pytest.raises(KeyboardInterrupt):
        user_seed.seed(repo)


# --- the doctor row and the command ----------------------------------------------------------------------------


def _doctor_row(monkeypatch, seeded: user_seed.Seeded) -> doctor.Check:
    monkeypatch.setattr(user_seed, "seed", lambda repo: seeded)
    (row,) = user_seed.doctor_rows(Path("."))
    return row


def test_doctor_rows_for_each_outcome(monkeypatch):
    path = Path("/x/y/config.yaml")
    shown = user_seed._shown(path)
    with_root = _doctor_row(monkeypatch, user_seed.Seeded("wrote", path, "~/código", ""))
    assert with_root == doctor.Check("user config", "ok", f'created {shown} (workspace.roots = ["~/código"])', "")
    reason = "the repository's folder is your home folder"
    plain = _doctor_row(monkeypatch, user_seed.Seeded("wrote", path, None, reason))
    assert plain == doctor.Check("user config", "ok", f"created {shown} (no workspace.roots: {reason})", "")
    for seeded in (user_seed.Seeded("present", path, None, ""), user_seed.Seeded("failed", path, None, "denied"),
                   user_seed.Seeded("failed", None, None, "no home folder")):
        monkeypatch.setattr(user_seed, "seed", lambda repo, seeded=seeded: seeded)
        assert user_seed.doctor_rows(Path(".")) == []


def test_cli_doctor_seeds_once_and_keeps_its_exit_code(tmp_cfg, repo, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    monkeypatch.setattr(doctor, "run_checks", lambda cfg, repo_: [doctor.Check("later row", "ok", "fine")])
    config = str(tmp_cfg())
    first = flow.main(["doctor", "--config", config])
    out1 = capsys.readouterr().out
    rows = [line for line in out1.splitlines() if "user config" in line or "later row" in line]
    assert "created " in rows[0] and "later row" in rows[1]
    assert layers.user_config_path().is_file()
    second = flow.main(["doctor", "--config", config])
    out2 = capsys.readouterr().out
    assert "created " not in out2 and "later row" in out2
    assert first == second


def test_doctor_that_fails_to_load_writes_nothing(repo, tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(repo)
    broken = tmp_path / "broken.yaml"
    broken.write_text("defaults: [not, a, mapping\n", encoding="utf-8")
    assert flow.main(["doctor", "--config", str(broken)]) == 1
    assert not layers.user_config_path().exists()
    assert "created " not in capsys.readouterr().out


# --- the seam rule -----------------------------------------------------------------------------------------------


def test_user_seed_uses_no_raw_os_call():
    tree = ast.parse(Path(user_seed.__file__).read_text(encoding="utf-8"))
    banned = {"chmod", "open", "O_NOFOLLOW", "getuid"}
    allowed = {"layers", "pack", "safeio", "platform_compat", "doctor"}
    seen: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name):
            assert not (node.value.id == "os" and node.attr in banned), f"os.{node.attr}"
            assert not (node.value.id == "sys" and node.attr == "platform")
        if isinstance(node, ast.keyword):
            assert node.arg != "dir_fd"
        if isinstance(node, ast.ImportFrom) and node.module == "agentflow":
            seen.update(alias.name for alias in node.names)
        if isinstance(node, ast.Import):
            seen.update(alias.name.removeprefix("agentflow.") for alias in node.names if alias.name.startswith("agentflow"))
    assert seen <= allowed and seen
