"""graph_links: the workspace's links file, written whole under a lock and read hardened."""

from __future__ import annotations

import os
import sqlite3
import stat

import pytest

from agentflow import graph_links as gl
from agentflow import graph_store as gs
from agentflow.graph_link import Row
from agentflow.graph_links import EMPTY, LinkSet, LinksBusy, Pair, RepoRow, load, locked, save, slice_for

ROW = Row("a", "src/a.py", "pyproject.toml", "py:a.core", "module", "b", "app/main.py", 3, "exact")


def sample() -> LinkSet:
    return LinkSet({"a": RepoRow("a", "lib", "c1", "1700000000", "d1")}, {("a", "b"): Pair("a", "b", "d1", "d2", "")}, (ROW,))


def test_save_then_load_round_trips(tmp_path):
    links = sample()
    save(tmp_path / "links.sqlite", links)
    assert load(tmp_path / "links.sqlite") == links
    assert stat.S_IMODE(os.stat(tmp_path / "links.sqlite").st_mode) == 0o600


def test_no_file_is_empty(tmp_path):
    assert load(tmp_path / "x.sqlite") == EMPTY
    assert EMPTY.rows_of("a") == ()


def test_links_path_lies_under_the_user_state_root(tmp_path, monkeypatch):
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path))
    assert gl.links_path() == tmp_path / "agentflow" / "graph" / gl.RUN_FILE == tmp_path / "agentflow" / "graph" / "links.sqlite"


def test_a_graph_store_is_not_a_links_file(tmp_path):
    path = gs.path_for(tmp_path / "state")
    conn, temp = gs.begin(path)
    gs.publish(conn, temp, path)
    with pytest.raises(gs.Unusable):
        load(path)


def test_a_file_that_is_not_sqlite_is_unusable(tmp_path):
    (tmp_path / "links.sqlite").write_bytes(b"not a database" * 100)
    with pytest.raises(gs.Unusable):
        load(tmp_path / "links.sqlite")


def test_another_schema_is_unusable(tmp_path):
    save(tmp_path / "links.sqlite", sample())
    with sqlite3.connect(tmp_path / "links.sqlite") as conn:
        conn.execute("UPDATE meta SET value = '99' WHERE key = 'schema'")
    with pytest.raises(gs.Unusable):
        load(tmp_path / "links.sqlite")


def test_a_symlink_is_refused(tmp_path):
    save(tmp_path / "real.sqlite", sample())
    (tmp_path / "links.sqlite").symlink_to(tmp_path / "real.sqlite")
    with pytest.raises(gs.Unusable):
        load(tmp_path / "links.sqlite")
    with pytest.raises(gs.Unusable):
        gl.open_read(tmp_path / "links.sqlite")


def test_a_symlinked_lock_is_refused(tmp_path):
    (tmp_path / "elsewhere").write_text("")
    (tmp_path / "links.lock").symlink_to(tmp_path / "elsewhere")
    with pytest.raises(gs.Unusable), locked(tmp_path):
        pass


def test_a_held_lock_is_busy(tmp_path):
    with locked(tmp_path):
        with pytest.raises(LinksBusy), locked(tmp_path):
            pass
    with locked(tmp_path):  # released on exit
        pass


def test_the_lock_is_released_when_the_body_raises(tmp_path):
    with pytest.raises(RuntimeError), locked(tmp_path):
        raise RuntimeError("boom")
    with locked(tmp_path):
        pass


def test_open_read_is_read_only(tmp_path):
    save(tmp_path / "links.sqlite", sample())
    conn = gl.open_read(tmp_path / "links.sqlite")
    with pytest.raises(sqlite3.OperationalError):
        conn.execute("DELETE FROM rows")
    assert conn.execute("PRAGMA trusted_schema").fetchone() == (0,)
    conn.close()


def test_slice_for_keeps_the_provider_rows_and_their_repos():
    other = Row("c", "x.py", "pyproject.toml", "py:c", "module", "a", "y.py", 1, "exact")
    to_d = Row("a", "src/a.py", "pyproject.toml", "py:a.core", "module", "d", "z.py", 2, "heuristic")
    repos = {r: RepoRow(r, r.upper(), "c", "1", "d") for r in "abcde"}
    pairs = {("a", "b"): Pair("a", "b", "d", "d", ""), ("a", "d"): Pair("a", "d", "d", "d", "cut"), ("c", "a"): Pair("c", "a", "d", "d", "")}
    links = LinkSet(repos, pairs, (ROW, to_d, other))
    got = slice_for(links, "a")
    assert got.rows == (ROW, to_d)
    assert got.rows_of("a") == (ROW, to_d) and got.rows_of("c") == ()
    assert set(got.repos) == {"a", "b", "d"}
    assert set(got.pairs) == {("a", "b"), ("a", "d")}
    assert slice_for(links, "e").rows == () and set(slice_for(links, "e").repos) == {"e"}
    assert slice_for(EMPTY, "a") == EMPTY


def test_a_failed_save_leaves_the_old_file(tmp_path, monkeypatch):
    path = tmp_path / "links.sqlite"
    save(path, sample())
    before = path.read_bytes()

    def boom(src, dst):
        raise OSError("no rename")

    monkeypatch.setattr(os, "replace", boom)
    with pytest.raises(OSError):
        save(path, LinkSet({}, {}, ()))
    monkeypatch.undo()
    assert path.read_bytes() == before and load(path) == sample()
    assert sorted(p.name for p in tmp_path.iterdir() if p.name.startswith("links")) == ["links.sqlite"]


def test_a_save_replaces_the_old_content_whole(tmp_path):
    path = tmp_path / "links.sqlite"
    save(path, sample())
    save(path, LinkSet({}, {}, ()))
    assert load(path) == LinkSet({}, {}, ())


def test_save_refuses_to_write_through_a_symlinked_folder(tmp_path):
    (tmp_path / "real").mkdir()
    (tmp_path / "dir").symlink_to(tmp_path / "real")
    with pytest.raises(gs.Unusable):
        save(tmp_path / "dir" / "links.sqlite", sample())
    assert list((tmp_path / "real").iterdir()) == []


def _plant(path, sql, args=()):
    with sqlite3.connect(path) as conn:
        conn.execute(sql, args)


def test_a_row_of_the_wrong_type_drops_out(tmp_path):
    path = tmp_path / "links.sqlite"
    save(path, sample())
    _plant(path, "INSERT INTO rows VALUES ('a', 'p', 'm', 'k', 'module', 'b', 'q', 'not-a-line', 'exact')")
    _plant(path, "INSERT INTO rows VALUES ('a', 'p', 'm', 'k', 'module', 'b', 'q', 4, 'certain')")  # a confidence it never writes
    _plant(path, "INSERT INTO rows VALUES ('a', 'p', 'm', 'k', 'stuff', 'b', 'q', 4, 'exact')")  # a grain it never writes
    _plant(path, "INSERT INTO rows VALUES ('a', X'00ff', 'm', 'k', 'module', 'b', 'q', 4, 'exact')")  # a blob
    _plant(path, "INSERT INTO rows VALUES ('a', 'p\nq', 'm', 'k', 'module', 'b', 'q', 4, 'exact')")  # a newline
    _plant(path, "INSERT INTO rows VALUES ('a', 'p', 'm', 'k', 'module', 'a', 'q', 4, 'exact')")  # a repo linked to itself
    _plant(path, "INSERT INTO rows VALUES ('a', 'p', 'm', 'k', 'module', 'b', 'q', -1, 'exact')")  # a negative line
    _plant(path, "INSERT INTO rows VALUES ('a', 'p', 'm', 'k', 'module', 'b', 'q', 9, 'heuristic')")  # sound
    got = load(path)
    assert [r.provider_path for r in got.rows] == ["src/a.py", "p"] and got.rows[1].line == 9


def test_a_repo_or_pair_of_the_wrong_type_drops_out(tmp_path):
    path = tmp_path / "links.sqlite"
    save(path, sample())
    _plant(path, "INSERT INTO repos VALUES ('z', X'00', 'c', '1', 'd')")
    _plant(path, "INSERT INTO repos VALUES (X'0102', 'l', 'c', '1', 'd')")
    _plant(path, "INSERT INTO pairs VALUES ('a', 'z', 'd', X'00', '')")
    got = load(path)
    assert set(got.repos) == {"a"} and set(got.pairs) == {("a", "b")}


def test_the_reads_are_capped(tmp_path, monkeypatch):
    path = tmp_path / "links.sqlite"
    repos = {f"r{i}": RepoRow(f"r{i}", "l", "c", "1", "d") for i in range(gl.MAX_REPOS + 5)}
    save(path, LinkSet(repos, {}, ()))
    assert len(load(path).repos) == gl.MAX_REPOS
    monkeypatch.setattr(gl, "ROWS_PER_PAIR", 2)
    monkeypatch.setattr(gl, "MAX_ROWS", 3)
    rows = tuple(Row("a", f"p{i}", "m", "k", "module", "b", "q", i, "exact") for i in range(6))
    rows += tuple(Row("a", f"p{i}", "m", "k", "module", "c", "q", i, "exact") for i in range(6))
    save(path, LinkSet({}, {}, rows))
    got = load(path)
    assert len(got.rows) == 3
    assert max(sum(1 for r in got.rows if r.consumer == c) for c in "bc") <= 2


def test_a_planted_view_cannot_run_a_function(tmp_path):
    path = tmp_path / "links.sqlite"
    save(path, sample())
    with sqlite3.connect(path) as conn:
        conn.execute("DROP TABLE pairs")
        conn.execute("CREATE VIEW pairs AS SELECT load_extension('x') AS provider, 1 AS consumer, 1 AS provider_digest, 1 AS consumer_digest, 1 AS note")
    with pytest.raises(gs.Unusable):
        load(path)
