"""The config stamp of a `RepoContext` and the rule that loads a changed pack or user file again
(`repo_context.config_stamp`, `load_stamped`, `reload_changed`)."""

from __future__ import annotations

import hashlib
import threading
from pathlib import Path

import pytest
import yaml

from agentflow import layers, pack, repo_context
from agentflow.repo_context import RepoContext, config_stamp, reload_changed
from agentflow.tests.test_repo_context import ctx_of, ref_of, write_pack
from agentflow.tests.test_workspace_cli import make_repo


@pytest.fixture(autouse=True)
def user_dir(tmp_path, monkeypatch) -> Path:
    home = tmp_path / "xdg-user"
    home.mkdir()
    monkeypatch.setenv("XDG_CONFIG_HOME", str(home))
    return home


def write_user(**dashboard) -> None:
    path = layers.user_config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(yaml.safe_dump({"dashboard": dashboard}), encoding="utf-8")


def shown(ctx: RepoContext):
    """The value the tests edit: `dashboard.done_shown`, a key a pack or the user file may state."""
    assert ctx.cfg is not None
    return ctx.cfg.dashboard.get("done_shown")


def never_current() -> None:
    return None


def check(ctx: RepoContext, lock: threading.Lock | None = None, current=never_current) -> str | None:
    return reload_changed(ctx, lock or threading.Lock(), current)


def live(tmp_path, **extra) -> tuple[Path, RepoContext]:
    repo = make_repo(tmp_path, "alpha")
    write_pack(repo, **extra)
    return repo, ctx_of(repo)


def test_config_stamp_hashes_both_files_and_is_empty_for_a_missing_one(tmp_path):
    target = tmp_path / "pack.yaml"
    target.write_bytes(b"a")
    assert config_stamp(target) == (hashlib.sha256(b"a").hexdigest(), "")
    write_user(done_shown=3)
    user_bytes = layers.user_config_path().read_bytes()
    assert config_stamp(target)[1] == hashlib.sha256(user_bytes).hexdigest()
    folder = tmp_path / "dir"
    folder.mkdir()
    assert config_stamp(folder)[0] == ""  # a read that raises OSError is an empty digest, never an exception


def test_config_stamp_reads_at_most_max_config_bytes_plus_one(tmp_path):
    head = b"x" * (layers.MAX_CONFIG_BYTES + 1)
    one, two = tmp_path / "one.yaml", tmp_path / "two.yaml"
    one.write_bytes(head + b"first")
    two.write_bytes(head + b"second")
    assert config_stamp(one) == config_stamp(two)


def test_load_context_records_the_stamp(tmp_path):
    repo, ctx = live(tmp_path)
    assert ctx.stamp == config_stamp(pack.pack_config(repo.resolve())) and ctx.failed_stamp is None


def test_single_context_has_no_stamp_and_the_first_check_loads_once(tmp_path, monkeypatch):
    repo, loaded = live(tmp_path)
    ctx = repo_context.single_context(repo, loaded.cfg)
    assert ctx.stamp is None
    calls = []
    real = repo_context.load_config
    monkeypatch.setattr(repo_context, "load_config", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert check(ctx) is None and check(ctx) is None
    assert len(calls) == 1 and ctx.stamp == config_stamp(Path(loaded.cfg.path))


def test_unchanged_files_keep_the_same_cfg_object(tmp_path):
    _, ctx = live(tmp_path)
    before = ctx.cfg
    assert check(ctx) is None
    assert ctx.cfg is before


def test_a_pack_edit_loads_the_new_cfg_and_stamp(tmp_path):
    repo, ctx = live(tmp_path)
    write_pack(repo, dashboard={"done_shown": 7})
    assert check(ctx) is None
    assert shown(ctx) == 7 and ctx.stamp == config_stamp(pack.pack_config(repo.resolve()))


def test_a_user_file_edit_loads_the_new_cfg(tmp_path):
    _, ctx = live(tmp_path)
    write_user(done_shown=11)
    assert check(ctx) is None
    assert shown(ctx) == 11


def test_a_broken_edit_keeps_the_cfg_and_reports_once(tmp_path):
    repo, ctx = live(tmp_path, dashboard={"done_shown": 5})
    kept = ctx.cfg
    path = pack.pack_config(repo.resolve())
    path.write_text("gates: [unclosed\n", encoding="utf-8")
    reason = check(ctx)
    assert reason and "\n" not in reason
    assert check(ctx) is None
    assert ctx.cfg is kept and ctx.state == "live"
    path.write_text("gates: {unclosed\n", encoding="utf-8")  # a different broken edit is a new stamp
    assert check(ctx)
    write_pack(repo, dashboard={"done_shown": 9})
    assert check(ctx) is None
    assert shown(ctx) == 9 and ctx.failed_stamp is None


def test_a_deleted_pack_keeps_the_old_cfg_and_logs_once(tmp_path):
    repo, ctx = live(tmp_path, dashboard={"done_shown": 5})
    kept = ctx.cfg
    pack.pack_config(repo.resolve()).unlink()
    assert check(ctx)
    assert check(ctx) is None
    assert ctx.cfg is kept and ctx.state == "live"


def test_an_edit_during_the_load_is_loaded_on_the_next_check(tmp_path, monkeypatch):
    repo, ctx = live(tmp_path)
    write_pack(repo, dashboard={"done_shown": 7})
    real = repo_context.load_config
    state = {"once": True}

    def racing(path, *args, **kwargs):
        if state["once"]:
            state["once"] = False
            write_pack(repo, dashboard={"done_shown": 8})  # the file changes after the stamp was taken
        return real(path, *args, **kwargs)

    monkeypatch.setattr(repo_context, "load_config", racing)
    assert check(ctx) is None
    assert ctx.stamp != config_stamp(pack.pack_config(repo.resolve()))  # the stamp is the one taken before the load
    assert check(ctx) is None
    assert shown(ctx) == 8 and ctx.stamp == config_stamp(pack.pack_config(repo.resolve()))


def test_a_stamp_is_loaded_once_when_another_thread_loaded_it_first(tmp_path, monkeypatch):
    repo, ctx = live(tmp_path)
    other = repo_context.replace(ctx)  # a second live object for the same repository, as a snapshot's own context
    write_pack(repo, dashboard={"done_shown": 7})
    calls = []
    real = repo_context.load_config
    monkeypatch.setattr(repo_context, "load_config", lambda *a, **k: calls.append(a) or real(*a, **k))
    assert check(ctx, current=lambda: other) is None
    assert check(ctx, current=lambda: other) is None
    assert len(calls) == 1
    assert shown(ctx) == 7 and shown(other) == 7 and other.stamp == ctx.stamp and other.failed_stamp is None


def test_a_symlinked_agentflow_is_refused_on_reload_for_a_workspace_context(tmp_path, monkeypatch):
    repo, ctx = live(tmp_path, dashboard={"done_shown": 5})
    assert ctx.runs is not None
    kept = ctx.cfg
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    write_pack(elsewhere, dashboard={"done_shown": 99})
    (repo / ".agentflow" / "config.yaml").unlink()
    (repo / ".agentflow").rmdir()
    (repo / ".agentflow").symlink_to(elsewhere / ".agentflow", target_is_directory=True)

    def refuse(*args, **kwargs):
        raise AssertionError("the other pack was opened")

    monkeypatch.setattr(repo_context, "load_config", refuse)
    reason = check(ctx)
    assert reason and "is a symlink" in reason
    assert check(ctx) is None
    assert ctx.cfg is kept


def test_reload_changed_never_touches_state_error_or_runs(tmp_path):
    repo, ctx = live(tmp_path)
    runs = ctx.runs
    write_pack(repo, dashboard={"done_shown": 7})
    assert check(ctx) is None
    assert (ctx.state, ctx.error, ctx.runs) == ("live", None, runs)
    pack.pack_config(repo.resolve()).write_text("gates: [unclosed\n", encoding="utf-8")
    assert check(ctx)
    assert (ctx.state, ctx.error, ctx.runs) == ("live", None, runs)


def test_a_context_that_is_not_live_or_has_no_cfg_loads_nothing(tmp_path, monkeypatch):
    repo, ctx = live(tmp_path)
    monkeypatch.setattr(repo_context, "load_config", lambda *a, **k: pytest.fail("loaded"))
    write_pack(repo, dashboard={"done_shown": 7})
    ctx.state = "error"
    assert check(ctx) is None
    ctx.state, ctx.cfg = "live", None
    assert check(ctx) is None
    ctx.state, ctx.cfg = "not_set_up", None
    assert check(RepoContext(ref_of(repo).id, "alpha", repo)) is None


def test_a_context_never_raises_whatever_the_stamp_does(tmp_path, monkeypatch):
    _, ctx = live(tmp_path)

    def boom(path):
        raise RuntimeError("stamp failed")

    monkeypatch.setattr(repo_context, "config_stamp", boom)
    assert check(ctx) is None
