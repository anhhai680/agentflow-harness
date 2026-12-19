"""`user_seed` seen from the commands: what `init` prints and writes, what never seeds, and the win32 stub (issue #230)."""

from __future__ import annotations

import io
import json
import os
import subprocess
import sys
import threading
import urllib.error
import urllib.request
from pathlib import Path

import pytest
import yaml

from agentflow import dashboard, doctor, flow, layers, platform_compat, safeio, user_seed
from conftest import run_git
from test_init import fakebin as fakebin, run_init, toy_repo as toy_repo  # fixtures these tests share

REPO_ROOT = Path(__file__).resolve().parents[2]
POSIX_ONLY = pytest.mark.skipif(sys.platform == "win32", reason="POSIX file modes")


def _user_roots() -> list[str]:
    return yaml.safe_load(layers.user_config_path().read_text(encoding="utf-8"))["workspace"]["roots"]


def _seed_lines(output: str) -> list[str]:
    """The lines of `init`'s output about the user config: a `wrote` line or a `note:` that it was not written."""
    shown = user_seed._shown(layers.user_config_path())
    return [line for line in output.splitlines()
            if (line.startswith("wrote ") and shown in line) or (line.startswith("note:") and "was not written" in line)]


# --- report_init ------------------------------------------------------------------------------------------------


def _report(monkeypatch, seeded: user_seed.Seeded) -> str:
    monkeypatch.setattr(user_seed, "seed", lambda repo: seeded)
    out = io.StringIO()
    user_seed.report_init(Path("."), out)
    return out.getvalue()


def test_report_init_texts(monkeypatch):
    path = Path("/x/y/config.yaml")
    shown = user_seed._shown(path)
    assert _report(monkeypatch, user_seed.Seeded("wrote", path, "~/código", "")) == (
        f'wrote {shown}: workspace.roots is {json.dumps(["~/código"], ensure_ascii=False)}\n')
    reason = "the repository's folder is a filesystem root"
    assert _report(monkeypatch, user_seed.Seeded("wrote", path, None, reason)) == (
        f"wrote {shown}: no workspace.roots set ({reason}); add one to use --all views\n")
    assert _report(monkeypatch, user_seed.Seeded("failed", path, None, "denied")) == (
        f"note: {shown} was not written: denied\n")
    assert _report(monkeypatch, user_seed.Seeded("failed", None, None, "no home folder")) == (
        "note: the user config was not written: no home folder\n")
    assert _report(monkeypatch, user_seed.Seeded("present", path, None, "")) == ""


def test_report_init_escapes_control_characters(monkeypatch):
    text = _report(monkeypatch, user_seed.Seeded("failed", None, None, "bad\x1b[31m\nname"))
    assert text == doctor.printable("note: the user config was not written: bad\x1b[31m\nname") + "\n"
    assert "\x1b" not in text and text.count("\n") == 1


# --- init -------------------------------------------------------------------------------------------------------


def test_init_prints_one_wrote_line_and_writes_the_root(toy_repo):
    code, out = run_init(toy_repo)
    assert code == 0
    root = user_seed.root_entry(toy_repo.parent, Path.home().resolve())[0]
    assert root is not None and _user_roots() == [root]
    assert _seed_lines(out) == [f'wrote {user_seed._shown(layers.user_config_path())}: workspace.roots is ["{root}"]']
    (toy_repo / ".agentflow" / "config.yaml").unlink()
    code, again = run_init(toy_repo)
    assert code == 0 and _seed_lines(again) == []


def test_init_comments_only_when_the_parent_is_home(toy_repo, monkeypatch):
    monkeypatch.setattr(Path, "home", classmethod(lambda cls: toy_repo.parent))
    code, out = run_init(toy_repo)
    assert code == 0
    assert _seed_lines(out) == [
        "wrote ~/xdg-config/agentflow/config.yaml: no workspace.roots set "
        "(the repository's folder is your home folder); add one to use --all views"]
    assert layers.user_config_path().read_text(encoding="utf-8") == user_seed.render(None)


def _fail_write_for_the_user_file(monkeypatch, exc: BaseException) -> None:
    real = safeio.write_new

    def wrapped(path, text, mode=0o644):
        if Path(path) == layers.user_config_path():
            raise exc
        return real(path, text, mode)

    monkeypatch.setattr(safeio, "write_new", wrapped)


@pytest.mark.parametrize("exc, printed", [
    (PermissionError(13, "Permission denied"), True),
    (RuntimeError(), True),
    (platform_compat.PlatformUnsupported("stub"), False),
    (FileExistsError(), False),
])
def test_init_reports_a_failed_seed_and_still_exits_0(toy_repo, monkeypatch, exc, printed):
    _fail_write_for_the_user_file(monkeypatch, exc)
    code, out = run_init(toy_repo)
    assert code == 0 and "Traceback" not in out
    assert not layers.user_config_path().exists()
    notes = _seed_lines(out)
    if printed:
        reason = str(exc) or type(exc).__name__
        assert notes == [f"note: {user_seed._shown(layers.user_config_path())} was not written: {reason}"]
    else:
        assert notes == []


def test_init_with_open_dir_nofollow_unsupported_for_the_config_folder(toy_repo, monkeypatch):
    folder = layers.user_config_path().parent
    real = platform_compat.open_dir_nofollow

    def wrapped(path):
        if Path(path) == folder:
            raise platform_compat.PlatformUnsupported("stub")
        return real(path)

    monkeypatch.setattr(platform_compat, "open_dir_nofollow", wrapped)
    code, out = run_init(toy_repo)
    assert code == 0 and _seed_lines(out) == []
    assert not layers.user_config_path().exists() and not folder.exists()


@POSIX_ONLY
@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores folder modes")
def test_init_notes_an_unwritable_config_folder(toy_repo):
    folder = layers.user_config_path().parent
    folder.mkdir(parents=True)
    folder.chmod(0o500)
    try:
        code, out = run_init(toy_repo)
    finally:
        folder.chmod(0o700)
    assert code == 0
    (note,) = _seed_lines(out)
    assert note.startswith(f"note: {user_seed._shown(layers.user_config_path())} was not written: ")
    assert folder.is_dir() and not layers.user_config_path().exists()


def test_init_from_a_linked_worktree_roots_the_main_checkout(toy_repo, tmp_path, monkeypatch, capsys):
    linked = tmp_path / "wt" / "linked"
    linked.parent.mkdir()
    run_git(toy_repo, "worktree", "add", "-q", "-b", "linked-branch", str(linked))
    monkeypatch.chdir(linked)
    assert flow.main(["init"]) == 0
    capsys.readouterr()
    home = Path.home().resolve()
    assert _user_roots() == [user_seed.root_entry(toy_repo.parent, home)[0]]
    assert _user_roots() != [user_seed.root_entry(linked.parent.resolve(), home)[0]]


def test_init_that_refuses_writes_no_user_config(toy_repo):
    pack_file = toy_repo / ".agentflow" / "config.yaml"
    pack_file.parent.mkdir()
    pack_file.write_text("version: 1\n", encoding="utf-8")
    code, _ = run_init(toy_repo)
    assert code == 1
    assert not layers.user_config_path().exists()


# --- what never seeds -------------------------------------------------------------------------------------------


@pytest.mark.parametrize("argv", [
    ["status"],
    ["explain", "feature", "--module", "crm"],
    ["run", "feature", "--module", "crm", "--dry-run"],
])
def test_read_only_commands_never_seed(flow_repo, monkeypatch, capsys, argv):
    flow_repo.install_pack()
    monkeypatch.chdir(flow_repo.root)
    assert flow.main(argv) == 0
    capsys.readouterr()
    assert not layers.user_config_path().exists()


def test_the_dashboard_never_seeds(flow_repo):
    server = dashboard.make_server(flow_repo.root, flow_repo.cfg, "127.0.0.1", 0, "k" * 40)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        try:
            urllib.request.urlopen(f"http://127.0.0.1:{server.server_address[1]}/", timeout=10).read()
        except urllib.error.HTTPError:
            pass  # any status: the point is that serving the page writes no user file
    finally:
        server.close()
        thread.join(timeout=5)
    assert not layers.user_config_path().exists()


# --- the win32 stub (issue #208 W1) -----------------------------------------------------------------------------
# Under the stub `init` and `doctor` themselves raise PlatformUnsupported (init.py's provisional write, doctor's
# spawn), which stays with W2; so only the seed's part is run here.

_WIN32_CHILD = """
import io, json, os, subprocess, sys, tempfile, threading  # stdlib modules that look at sys.platform
from pathlib import Path
import yaml
sys.path.insert(0, {root!r})
sys.modules["fcntl"] = None
sys.platform = "win32"
from agentflow import user_seed
repo = Path({repo!r})
assert user_seed.seed(repo).outcome == "present"
buf = io.StringIO()
user_seed.report_init(repo, buf)
assert buf.getvalue() == "", buf.getvalue()
assert user_seed.doctor_rows(repo) == []
print("ok")
"""


def _run_stub_child(repo: Path, config_home: Path) -> None:
    code = _WIN32_CHILD.format(root=str(REPO_ROOT), repo=str(repo))
    done = subprocess.run([sys.executable, "-I", "-c", code], capture_output=True, text=True, cwd=REPO_ROOT,
                          timeout=60, check=False, env={**os.environ, "XDG_CONFIG_HOME": str(config_home)})
    assert done.returncode == 0, done.stderr
    assert done.stdout.strip() == "ok"


def test_w1_stub_writes_nothing_and_leaves_no_folder(toy_repo, tmp_path):
    _run_stub_child(toy_repo, tmp_path / "new" / "cfg")
    assert not (tmp_path / "new").exists()


def test_w1_stub_keeps_a_folder_that_was_there(toy_repo, tmp_path):
    cfg = tmp_path / "cfgdir"
    cfg.mkdir()
    _run_stub_child(toy_repo, cfg)
    assert cfg.is_dir() and not (cfg / "agentflow").exists()
