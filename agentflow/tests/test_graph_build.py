"""graph_build: the delta build parses only what changed, and a delta always equals a full build at the same commit."""

from __future__ import annotations

import dataclasses
import errno
import fcntl
import json
import os
import sqlite3
import subprocess
from pathlib import Path

import pytest
from conftest import PYTHON_CONFIG, run_git

from agentflow import graph_git, graph_index_version, graph_parse, graph_select, graph_store, pack
from agentflow.config import GraphPolicy, load_config
from agentflow.graph_build import TIMED_OUT, BuildError, build, doc_roots
from agentflow.graph_ignore import MAX_FILE_BYTES as IGNORE_MAX_BYTES
from agentflow.graph_ignore import MAX_LINES
from agentflow.graph_model import COARSE_VERSION, EXTRACTOR_VERSIONS, MAX_ROUTES, Call, is_coarse

REPO_A = {
    "pkg/slots.py": b"def lease():\n    return 1\n",
    "pkg/cap.py": b"from pkg.slots import lease\n\n\nclass RunCapHold:\n    def hold(self):\n        return lease()\n",
    "tests/test_cap.py": b"from pkg.cap import RunCapHold\n\n\ndef test_hold():\n    assert RunCapHold().hold()\n",
    "README.md": b"# Toy\n\nSee [the guide](docs/guide.md).\n",
    "docs/guide.md": b"# Guide\n\nCall `lease` first.\n",
    "pyproject.toml": b'[project]\nname = "toy"\nversion = "1.0"\ndependencies = ["pyyaml>=6"]\n',
    "LICENSE": b"MIT\n",
}


def commit(root: Path, files: dict[str, bytes | None], message: str = "c", force: bool = False) -> str:
    """Write (or, for None, delete) `files` and commit all of it; the new commit's id."""
    for path, data in files.items():
        target = root / path
        if data is None:
            target.unlink()
            continue
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
    run_git(root, "add", "-A", *(["-f", *files] if force else []))
    run_git(root, "commit", "-q", "--allow-empty", "-m", message)
    return run_git(root, "rev-parse", "HEAD").strip()


def make_repo(tmp_path: Path, files: dict[str, bytes], name: str = "repo", force: bool = False) -> Path:
    root = tmp_path / name
    root.mkdir()
    run_git(root, "init", "-q", "-b", "main")
    run_git(root, "config", "user.name", "Test")
    run_git(root, "config", "user.email", "test@example.com")
    run_git(root, "config", "commit.gpgsign", "false")
    commit(root, files, "initial", force=force)
    return root


@pytest.fixture(scope="module")
def base_cfg():
    return load_config(PYTHON_CONFIG)


@pytest.fixture
def cfg(base_cfg):
    return dataclasses.replace(base_cfg, graph=GraphPolicy(enabled=True))


@pytest.fixture
def repo_a(tmp_path):
    return make_repo(tmp_path, REPO_A)


def store_of(repo: Path) -> Path:
    return graph_store.path_for(pack.state_dir(repo))


def read(repo: Path, fn, *args):
    conn = graph_store.open_read(store_of(repo))
    try:
        return fn(conn, *args)
    finally:
        conn.close()


def graph_of(repo: Path) -> dict:
    """The store's dump without what depends on history: the `facts` cache, `meta.built_at` and `meta.languages`
    (ruling R3, amended)."""
    dumped = read(repo, graph_store.dump)
    dumped.pop("facts")
    dumped["meta"] = [row for row in dumped["meta"] if row[0] not in ("built_at", "languages")]
    return dumped


def spy_on_parser(monkeypatch) -> list[tuple[str, str]]:
    seen: list[tuple[str, str]] = []
    real = graph_parse.Parser.parse

    def parse(self, path, lang, data):
        seen.append((path, lang))
        return real(self, path, lang, data)

    monkeypatch.setattr(graph_parse.Parser, "parse", parse)
    return seen


def no_parser(monkeypatch) -> None:
    def refuse(*args, **kwargs):
        raise AssertionError("the parser was started")

    monkeypatch.setattr(graph_parse, "Parser", refuse)


def stdlib_only(monkeypatch) -> None:
    real = graph_parse.worker_argv
    monkeypatch.setattr(graph_parse, "worker_argv", lambda mode: real(mode) if mode == "stdlib" else None)


_GRAMMARS: list[bool] = []


def need_grammars() -> None:
    """Skip without the locked tree-sitter grammars in uv's cache; CI must have them."""
    if not _GRAMMARS:
        with graph_parse.Parser(download=bool(os.environ.get("CI"))) as p:
            _GRAMMARS.append(not is_coarse(p.languages.get("typescript", COARSE_VERSION)))  # every worker offers it
    if not _GRAMMARS[0]:
        if os.environ.get("CI"):
            pytest.fail("the locked grammars did not start in CI")
        pytest.skip("the tree-sitter grammars are not in uv's cache: run `agentflow graph build` once with network access")


def rows(repo: Path) -> dict[str, graph_store.FileRow]:
    return read(repo, graph_store.files)


# --- the delta ---


def test_first_build_then_no_change(repo_a, cfg, monkeypatch):
    first = build(repo_a, cfg, download=False)
    assert first.full and first.previous is None and first.parsed == 6
    assert first.commit == run_git(repo_a, "rev-parse", "HEAD").strip() and first.left_out == {}
    assert first.languages == {"python": "exact", "markdown": "exact", "manifest": "exact"}
    no_parser(monkeypatch)
    again = build(repo_a, cfg, download=False)
    assert (again.full, again.parsed, again.cached, again.resolved, again.removed) == (False, 0, 0, 0, 0)
    assert again.previous == first.commit and again.languages == first.languages


def test_a_one_file_commit_parses_one_blob(repo_a, cfg, monkeypatch):
    build(repo_a, cfg, download=False)
    seen = spy_on_parser(monkeypatch)
    commit(repo_a, {"pkg/slots.py": b"def lease(): ...\ndef free(): ...\n"})
    result = build(repo_a, cfg, download=False)
    assert seen == [("pkg/slots.py", "python")] and result.parsed == 1
    assert result.resolved >= 1  # pkg/cap.py imports it and is re-resolved, not re-parsed


def _add(repo, cfg):
    commit(repo, {"pkg/extra.py": b"from pkg.cap import RunCapHold\n\nRunCapHold().hold()\n"})


def _change_referenced(repo, cfg):
    commit(repo, {"pkg/slots.py": b"def lend():\n    return 2\n"})


def _delete_imported(repo, cfg):
    commit(repo, {"pkg/slots.py": None})


def _rename_imported(repo, cfg):
    run_git(repo, "mv", "pkg/slots.py", "pkg/leases.py")
    commit(repo, {})


def _revert(repo, cfg):
    commit(repo, {"pkg/slots.py": b"def lend():\n    return 2\n", "pkg/new.py": b"X = 1\n"})
    build(repo, cfg, download=False)
    run_git(repo, "revert", "--no-edit", "HEAD")


def _amend(repo, cfg):
    commit(repo, {"pkg/slots.py": b"def lend():\n    return 2\n"})
    build(repo, cfg, download=False)
    (repo / "pkg" / "slots.py").write_bytes(b"def lease():\n    return 3\n\ndef free():\n    return 0\n")
    run_git(repo, "commit", "-q", "-a", "--amend", "-m", "amended")


def _amend_and_prune(repo, cfg):
    _amend(repo, cfg)
    previous = dict(read(repo, graph_store.meta))["commit"]
    run_git(repo, "reflog", "expire", "--expire=now", "--all")
    run_git(repo, "gc", "-q", "--prune=now")
    assert not graph_git.is_commit(repo, previous)
    assert graph_git.changes(repo, previous, run_git(repo, "rev-parse", "HEAD").strip()) is None


def _change_constant(repo, cfg):
    need_grammars()
    commit(repo, {"Urls/ActionUrl.cs": URLS, "Svc.cs": SVC, "Api/XController.cs": CTRL})
    build(repo, cfg, download=False)
    commit(repo, {"Urls/ActionUrl.cs": URLS.replace(b"listbyids", b"other")})


@pytest.mark.parametrize("edit", [_add, _change_referenced, _delete_imported, _rename_imported, _revert, _amend,
                                  _amend_and_prune, _change_constant])
def test_delta_equals_full(repo_a, cfg, tmp_path, monkeypatch, edit):
    build(repo_a, cfg, download=False)
    edit(repo_a, cfg)
    delta = build(repo_a, cfg, download=False)
    assert not delta.full
    delta_graph = graph_of(repo_a)
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "elsewhere"))
    full = build(repo_a, cfg, download=False, full=True)
    assert full.full and full.commit == delta.commit
    assert graph_of(repo_a) == delta_graph


def test_a_rename_and_a_revert_parse_nothing(repo_a, cfg, monkeypatch):
    build(repo_a, cfg, download=False)
    seen = spy_on_parser(monkeypatch)
    _rename_imported(repo_a, cfg)
    renamed = build(repo_a, cfg, download=False)
    assert seen == [] and (renamed.parsed, renamed.cached, renamed.removed) == (0, 1, 1)
    commit(repo_a, {"pkg/leases.py": b"def lend():\n    return 2\n"})
    build(repo_a, cfg, download=False)
    seen.clear()
    run_git(repo_a, "revert", "--no-edit", "HEAD")
    reverted = build(repo_a, cfg, download=False)
    assert seen == [] and (reverted.parsed, reverted.cached) == (0, 1)


def test_cap_imports_slots_and_references_lease(repo_a, cfg):
    build(repo_a, cfg, download=False)
    rid = pack.repo_id(repo_a)
    edges = {(e[0], e[1], e[2]) for e in read(repo_a, graph_store.dump)["edges"]}
    assert (f"{rid}:file:pkg/cap.py#", f"{rid}:file:pkg/slots.py#", "imports") in edges
    assert (f"{rid}:symbol:pkg/cap.py#RunCapHold.hold", f"{rid}:symbol:pkg/slots.py#lease", "references") in edges
    _change_referenced(repo_a, cfg)
    build(repo_a, cfg, download=False)
    edges = {(e[0], e[1], e[2]) for e in read(repo_a, graph_store.dump)["edges"]}
    assert not any(kind == "references" and dst.endswith("#lease") for _, dst, kind in edges)


# --- what is read: .gitignore, secrets, the pack's exclude ---


IGNORED = {
    ".gitignore": b"generated/\n",
    "pkg/a.py": b"A = 1\n",
    "a.snap": b"snapshot\n",
    "generated/api.py": b"API = 1\n",
    ".env": b"TOKEN=secret\n",
}


def test_gitignore_and_secrets_are_never_read(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, IGNORED, force=True)
    asked: list[str] = []
    real = graph_git.read_blobs
    monkeypatch.setattr(graph_git, "read_blobs", lambda r, blobs, limit: asked.extend(blobs) or real(r, blobs, limit))
    result = build(repo, cfg, download=False)
    blob = {path: run_git(repo, "rev-parse", f"HEAD:{path}").strip() for path in ("generated/api.py", ".env")}
    assert not set(blob.values()) & set(asked)
    assert result.left_out == {"ignored": 1, "secret": 1}
    assert read(repo, graph_store.nodes_at, "generated/api.py") == [] and read(repo, graph_store.nodes_at, ".env") == []
    states = {path: row.state for path, row in rows(repo).items()}
    assert states == {".gitignore": "unparsed", "pkg/a.py": "indexed", "a.snap": "unparsed",
                      "generated/api.py": "ignored", ".env": "secret"}


def test_a_gitignore_commit_judges_every_path_again(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, IGNORED, force=True)
    build(repo, cfg, download=False)
    assert read(repo, graph_store.nodes_at, "a.snap")
    seen = spy_on_parser(monkeypatch)
    commit(repo, {".gitignore": b"generated/\n*.snap\n"})
    added = build(repo, cfg, download=False)
    assert read(repo, graph_store.nodes_at, "a.snap") == [] and rows(repo)["a.snap"].state == "ignored"
    assert seen == [] and added.removed == 1 and added.left_out == {"ignored": 2, "secret": 1}
    commit(repo, {".gitignore": b"generated/\n"})
    build(repo, cfg, download=False)
    assert read(repo, graph_store.nodes_at, "a.snap") and seen == []
    commit(repo, {".gitignore": b"generated/\n*_snap.py\n", "x_snap.py": b"S = 1\n"}, force=True)
    build(repo, cfg, download=False)
    assert seen == [] and rows(repo)["x_snap.py"].state == "ignored"
    commit(repo, {".gitignore": b"generated/\n"})
    removed = build(repo, cfg, download=False)
    assert seen == [("x_snap.py", "python")] and removed.parsed == 1


def test_uncommitted_edits_and_local_excludes_change_nothing(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, IGNORED, force=True)
    build(repo, cfg, download=False)
    before = graph_of(repo)
    (repo / ".gitignore").write_bytes(b"pkg/\n")
    (repo / "pkg" / "a.py").write_bytes(b"def changed(): ...\n")
    (repo / ".git" / "info").mkdir(exist_ok=True)
    (repo / ".git" / "info" / "exclude").write_text("pkg/\n*.snap\n")
    excludes = tmp_path / "global-excludes"
    excludes.write_text("*.py\n")
    run_git(repo, "config", "core.excludesFile", str(excludes))
    again = build(repo, cfg, download=False)
    assert (again.parsed, again.cached, again.resolved, again.removed) == (0, 0, 0, 0) and graph_of(repo) == before
    monkeypatch.setenv("XDG_STATE_HOME", str(tmp_path / "elsewhere"))
    build(repo, cfg, download=False, full=True)
    assert graph_of(repo) == before


def full_graph_of(repo: Path, cfg, monkeypatch, where: Path) -> dict:
    """The graph a full build in another state dir gives at the same commit; the state dir is put back after."""
    home = os.environ["XDG_STATE_HOME"]
    monkeypatch.setenv("XDG_STATE_HOME", str(where))
    try:
        build(repo, cfg, download=False, full=True)
        return graph_of(repo)
    finally:
        monkeypatch.setenv("XDG_STATE_HOME", home)


def test_an_ignore_file_inside_an_ignored_folder_is_never_read(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {".gitignore": b"generated/\n", "generated/.gitignore": b"!keep.py\n# inner\n",
                                "generated/keep.py": b"K = 1\n", "a.py": b"A = 1\n"}, force=True)
    inner = run_git(repo, "rev-parse", "HEAD:generated/.gitignore").strip()
    asked: list[str] = []
    real = graph_git.read_blobs
    monkeypatch.setattr(graph_git, "read_blobs", lambda r, blobs, limit: asked.extend(blobs) or real(r, blobs, limit))
    build(repo, cfg, download=False)
    assert git_ignores(repo, "generated/keep.py")
    assert inner not in asked and read(repo, graph_store.ignore_files) == {"": "generated/\n"}
    assert rows(repo)["generated/keep.py"].state == "ignored"
    commit(repo, {".gitignore": b"*.log\n"})  # the folder is no longer ignored: its own file is loaded now
    build(repo, cfg, download=False)
    assert inner in asked and read(repo, graph_store.ignore_files)["generated"] == "!keep.py\n# inner\n"
    assert rows(repo)["generated/keep.py"].state == "indexed"
    delta = graph_of(repo)
    assert full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere") == delta


def git_ignores(repo: Path, path: str) -> bool:
    """`git check-ignore --no-index` on `path`, with no excludes file of this machine."""
    out = subprocess.run(["git", "-c", "core.excludesFile=/dev/null", "check-ignore", "--no-index", "-q", path],
                         cwd=repo, capture_output=True)
    assert out.returncode in (0, 1), out.stderr
    return out.returncode == 0


@pytest.mark.parametrize("root", [b".*\n", b"*.gitignore\n", b".gitignore\n"])
def test_an_ignore_file_that_a_pattern_matches_still_applies(tmp_path, cfg, monkeypatch, root):
    repo = make_repo(tmp_path, {".gitignore": root, "pkg/.gitignore": b"secret.txt\n", "pkg/secret.txt": b"s\n",
                                "pkg/a.py": b"A = 1\n"}, force=True)
    assert git_ignores(repo, "pkg/.gitignore") and git_ignores(repo, "pkg/secret.txt")
    assert not git_ignores(repo, "pkg/a.py")
    secret = run_git(repo, "rev-parse", "HEAD:pkg/secret.txt").strip()
    asked: list[str] = []
    real = graph_git.read_blobs
    monkeypatch.setattr(graph_git, "read_blobs", lambda r, blobs, limit: asked.extend(blobs) or real(r, blobs, limit))
    build(repo, cfg, download=False)
    found = rows(repo)
    assert secret not in asked and found["pkg/secret.txt"].state == "ignored"
    assert found["pkg/.gitignore"].state == "ignored" and found["pkg/a.py"].state == "indexed"
    assert read(repo, graph_store.ignore_files)["pkg"] == "secret.txt\n"


def _spy_reads(monkeypatch) -> list[str]:
    asked: list[str] = []
    real = graph_git.read_blobs
    monkeypatch.setattr(graph_git, "read_blobs", lambda r, blobs, limit: asked.extend(blobs) or real(r, blobs, limit))
    return asked


OVER_BYTES = b"*.log\n" + b"#" * (IGNORE_MAX_BYTES + 10) + b"\n"
OVER_LINES = b"*.log\n" * (MAX_LINES + 1)


@pytest.mark.parametrize("big", [OVER_BYTES, OVER_LINES], ids=["over the byte cap", "over the line cap"])
def test_a_nested_ignore_file_over_a_cap_leaves_its_folder_ignored_and_unread(tmp_path, cfg, monkeypatch, big):
    repo = make_repo(tmp_path, {"pkg/.gitignore": big, "pkg/canary.py": b"CANARY = 1\n", "pkg/sub/b.py": b"B = 1\n",
                                "a.py": b"A = 1\n"}, force=True)
    canary = run_git(repo, "rev-parse", "HEAD:pkg/canary.py").strip()
    asked = _spy_reads(monkeypatch)
    result = build(repo, cfg, download=False)
    found = rows(repo)
    assert canary not in asked
    assert (found["pkg/canary.py"].state, found["pkg/sub/b.py"].state, found["a.py"].state) == ("ignored", "ignored",
                                                                                                "indexed")
    assert any(note.startswith("pkg/.gitignore: over ") and "pkg/ is judged ignored (the safe side)" in note
               for note in result.notes)
    assert "CANARY" not in repr(read(repo, graph_store.dump))
    again = build(repo, cfg, download=False)  # unchanged: the stored verdict holds, and nothing is read
    assert rows(repo)["pkg/canary.py"].state == "ignored" and canary not in asked and again.parsed == 0
    delta = graph_of(repo)
    assert full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere") == delta


def test_a_root_ignore_file_over_the_byte_cap_leaves_the_whole_repository_ignored(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {".gitignore": OVER_BYTES, "a.py": b"A = 1\n", "pkg/.gitignore": b"!*.py\n",
                                "pkg/b.py": b"B = 1\n"}, force=True)
    asked = _spy_reads(monkeypatch)
    result = build(repo, cfg, download=False)
    assert asked == [run_git(repo, "rev-parse", "HEAD:.gitignore").strip()]  # sized only: no blob is read
    assert {row.state for row in rows(repo).values()} == {"ignored"} and result.parsed == 0
    assert f".gitignore: over {IGNORE_MAX_BYTES} bytes, so the whole repository is judged ignored (the safe side)" \
        in result.notes
    commit(repo, {".gitignore": b"*.log\n"})  # back under the cap: every path is judged again
    build(repo, cfg, download=False)
    assert rows(repo)["a.py"].state == "indexed" and rows(repo)["pkg/b.py"].state == "indexed"


def test_a_failed_ignore_read_is_a_build_error_and_keeps_the_snapshot(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, IGNORED, force=True)
    first = build(repo, cfg, download=False)
    commit(repo, {".gitignore": b"generated/\n*.snap\n"})

    def failed(*args):
        raise graph_git.ReadFailed("git cat-file --batch-check failed")

    with pytest.MonkeyPatch.context() as patch, pytest.raises(BuildError, match="batch-check failed"):
        patch.setattr(graph_git, "_sizes", failed)
        build(repo, cfg, download=False)
    assert read(repo, graph_store.meta)["commit"] == first.commit
    assert read(repo, graph_store.ignore_files) == {"": "generated/\n"}
    assert sorted(p.name for p in store_of(repo).parent.iterdir()) == ["build.lock", "graph.sqlite"]
    build(repo, cfg, download=False)
    assert rows(repo)["a.snap"].state == "ignored" and rows(repo)["generated/api.py"].state == "ignored"
    delta = graph_of(repo)
    assert full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere") == delta


def test_a_failed_blob_read_is_a_build_error_never_a_verdict(repo_a, cfg, tmp_path, monkeypatch):
    first = build(repo_a, cfg, download=False)
    commit(repo_a, {"pkg/slots.py": b"def lend(): ...\n"})

    def failed(*args):
        raise graph_git.ReadFailed("git cat-file --batch failed")

    with pytest.MonkeyPatch.context() as patch, pytest.raises(BuildError, match="batch failed"):
        patch.setattr(graph_git, "_batch", failed)
        build(repo_a, cfg, download=False)
    assert read(repo_a, graph_store.meta)["commit"] == first.commit and rows(repo_a)["pkg/slots.py"].state == "indexed"
    seen = spy_on_parser(monkeypatch)
    again = build(repo_a, cfg, download=False)
    assert seen == [("pkg/slots.py", "python")] and again.previous == first.commit
    assert rows(repo_a)["pkg/slots.py"].state == "indexed"
    delta = graph_of(repo_a)
    assert full_graph_of(repo_a, cfg, monkeypatch, tmp_path / "elsewhere") == delta


def test_a_new_engine_version_alone_rebuilds_nothing(repo_a, cfg, monkeypatch):
    build(repo_a, cfg, download=False)
    monkeypatch.setattr(pack, "ENGINE_VERSION", "99.0")
    assert not build(repo_a, cfg, download=False).full


def test_a_new_index_version_judges_every_path_again(repo_a, cfg, monkeypatch):
    first = build(repo_a, cfg, download=False)
    monkeypatch.setattr(graph_index_version, "index_version", lambda: "99.0")
    seen = spy_on_parser(monkeypatch)
    upgraded = build(repo_a, cfg, download=False)
    assert upgraded.full and upgraded.previous == first.commit and seen == [] and upgraded.cached == 6
    assert json.loads(read(repo_a, graph_store.meta)["settings"])["index"] == "99.0"


def test_an_engine_upgrade_resolves_again_and_parses_nothing(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"web/a.js": b'import greet from "toy-greet";\nexport const a = greet;\n'})
    need_grammars()
    build(repo, cfg, download=False)
    conn = sqlite3.connect(store_of(repo))  # a store an older engine built holds no npm key
    conn.execute("DELETE FROM wants WHERE key LIKE 'pkg:npm/%'")
    conn.commit()
    conn.close()
    assert not [r for r in read(repo, graph_store.dump)["wants"] if r[0].startswith("pkg:npm/")]
    monkeypatch.setattr(graph_index_version, "index_version", lambda: "9.9")
    seen = spy_on_parser(monkeypatch)
    upgraded = build(repo, cfg, download=False)
    assert upgraded.full and seen == []
    assert ("pkg:npm/toy-greet", "web/a.js") in [tuple(r) for r in read(repo, graph_store.dump)["wants"]]


def test_a_nested_gitignore_applies_below_its_folder_only(tmp_path, cfg):
    repo = make_repo(tmp_path, {"pkg/.gitignore": b"gen_*.py\n", "pkg/gen_a.py": b"A = 1\n", "gen_b.py": b"B = 1\n",
                                "pkg/sub/gen_c.py": b"C = 1\n"}, force=True)
    build(repo, cfg, download=False)
    states = {path: row.state for path, row in rows(repo).items()}
    assert (states["pkg/gen_a.py"], states["pkg/sub/gen_c.py"], states["gen_b.py"]) == ("ignored", "ignored", "indexed")


def test_graph_exclude_gives_excluded(tmp_path, cfg):
    repo = make_repo(tmp_path, {"docs/drafts/x.md": b"# X\n", "docs/y.md": b"# Y\n"})
    excluding = dataclasses.replace(cfg, graph=GraphPolicy(enabled=True, exclude=("docs/drafts/",)))
    result = build(repo, excluding, download=False)
    assert rows(repo)["docs/drafts/x.md"].state == "excluded" and rows(repo)["docs/y.md"].state == "indexed"
    assert result.left_out == {"excluded": 1}
    back = build(repo, cfg, download=False)  # the setting changed: every path is judged again
    assert back.full and back.previous == result.commit and rows(repo)["docs/drafts/x.md"].state == "indexed"


def test_nothing_in_the_repository_runs(tmp_path, cfg):
    markers = tmp_path / "markers"
    markers.mkdir()
    py = "open({!r}, 'w').write('ran')\n"
    repo = make_repo(tmp_path, {
        "conftest.py": py.format(str(markers / "conftest")).encode(),
        "setup.py": py.format(str(markers / "setup")).encode(),
        "sitecustomize.py": py.format(str(markers / "sitecustomize")).encode(),
        "package.json": json.dumps({"name": "x", "scripts": {"install": f"touch {markers / 'npm'}",
                                                             "preinstall": f"touch {markers / 'npm-pre'}"}}).encode(),
    })
    result = build(repo, cfg, download=False)
    assert result.parsed == 4 and list(markers.iterdir()) == []


def test_large_and_binary_files_are_unparsed_with_a_file_node(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"big.py": b"x = 1\n" * 400, "nul.py": b"x = 1\n\0\n", "ok.py": b"Y = 2\n"})
    seen = spy_on_parser(monkeypatch)
    small = dataclasses.replace(cfg, graph=GraphPolicy(enabled=True, max_file_kb=1))
    build(repo, small, download=False)
    assert seen == [("ok.py", "python")]
    found = rows(repo)
    assert (found["big.py"].state, found["big.py"].note) == ("unparsed", "over_max_file_kb")
    assert (found["nul.py"].state, found["nul.py"].note) == ("unparsed", "binary")
    for path in ("big.py", "nul.py"):
        assert [n.kind for n in read(repo, graph_store.nodes_at, path)] == ["file"]


def test_notes_are_cut_to_fifty_with_a_count(tmp_path, cfg):
    repo = make_repo(tmp_path, {f"bin{n:02}.py": b"\0" for n in range(60)})
    notes = build(repo, cfg, download=False).notes
    assert len(notes) == 50 and notes[0] == "bin00.py: binary" and notes[-1] == "11 more note(s)"


def test_doc_roots_are_the_folders_project_docs_names(cfg):
    assert doc_roots(cfg.project.docs) == ("docs", "docs/decisions", "docs/plans", "docs/specs")
    assert doc_roots({"a": "./notes/", "b": "/abs/x.md", "c": "../up", "d": "README.md", "spec_file": "x/{module}.md"}) == (
        "abs", "notes")


# --- refusals and interruptions ---


def test_refusals(tmp_path, repo_a, base_cfg, cfg):
    with pytest.raises(BuildError, match=r"graph\.enabled"):
        build(repo_a, base_cfg, download=False)
    empty = tmp_path / "empty"
    empty.mkdir()
    run_git(empty, "init", "-q", "-b", "main")
    with pytest.raises(BuildError):
        build(empty, cfg, download=False)
    with pytest.raises(BuildError):
        build(repo_a, cfg, download=False, commit="HEAD")
    assert not store_of(repo_a).parent.exists()


def test_a_blobless_partial_clone_is_a_build_error_and_fetches_nothing(repo_a, cfg, tmp_path):
    """R17: a blob the object store does not hold is a `BuildError`; git never asks the promisor remote for it."""
    run_git(repo_a, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "clone"
    subprocess.run(["git", "clone", "-q", "--no-checkout", "--filter=blob:none", f"file://{repo_a}", str(clone)],
                   check=True, capture_output=True)
    blob = run_git(repo_a, "rev-parse", "HEAD:pkg/slots.py").strip()
    with pytest.raises(BuildError, match="not in the object store"):
        build(clone, cfg, download=False)
    missing = subprocess.run(["git", "-C", str(clone), "cat-file", "-e", blob], capture_output=True,
                             env={**os.environ, "GIT_NO_LAZY_FETCH": "1"})
    assert missing.returncode != 0  # the blob was never fetched
    assert not store_of(clone).exists()


def test_a_second_build_is_refused_while_one_holds_the_lock(repo_a, cfg):
    build(repo_a, cfg, download=False)
    stale = store_of(repo_a).with_name("graph.sqlite.tmp-1-live")
    stale.write_bytes(b"a live builder's temp file")
    fd = os.open(store_of(repo_a).parent / "build.lock", os.O_RDWR)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        with pytest.raises(BuildError) as refused:
            build(repo_a, cfg, download=False)
        assert str(refused.value) == "another build is running" and stale.exists()
    finally:
        os.close(fd)
    build(repo_a, cfg, download=False)
    assert not stale.exists()


def test_an_interrupted_publish_keeps_the_old_snapshot(repo_a, cfg, monkeypatch):
    first = build(repo_a, cfg, download=False)
    commit(repo_a, {"pkg/slots.py": b"def lend(): ...\n"})

    def interrupt(*args):
        raise KeyboardInterrupt

    with pytest.MonkeyPatch.context() as patch, pytest.raises(KeyboardInterrupt):
        patch.setattr(graph_store, "publish", interrupt)
        build(repo_a, cfg, download=False)
    assert read(repo_a, graph_store.meta)["commit"] == first.commit
    killed = store_of(repo_a).with_name("graph.sqlite.tmp-99-killed")
    killed.write_bytes(b"left by a killed build")
    again = build(repo_a, cfg, download=False)
    assert again.previous == first.commit and again.parsed == 1
    assert sorted(p.name for p in store_of(repo_a).parent.iterdir()) == ["build.lock", "graph.sqlite"]


def test_a_full_disk_is_a_build_error_and_keeps_the_snapshot(repo_a, cfg):
    first = build(repo_a, cfg, download=False)
    commit(repo_a, {"pkg/slots.py": b"def lend(): ...\n"})

    def full_disk(*args):
        raise sqlite3.OperationalError("database or disk is full")

    for target in ("prune_facts", "publish"):  # during the build, and at the `COMMIT` of the publish
        with pytest.MonkeyPatch.context() as patch, pytest.raises(BuildError, match="disk is full"):
            patch.setattr(graph_store, target, full_disk)
            build(repo_a, cfg, download=False)
        assert read(repo_a, graph_store.meta)["commit"] == first.commit
        assert sorted(p.name for p in store_of(repo_a).parent.iterdir()) == ["build.lock", "graph.sqlite"]
    assert build(repo_a, cfg, download=False).previous == first.commit  # the lock was released


def test_a_filesystem_that_cannot_lock_is_a_build_error(repo_a, cfg):
    def no_locks(fd, operation):
        raise OSError(errno.ENOLCK, "No locks available")

    with pytest.MonkeyPatch.context() as patch, pytest.raises(BuildError, match="No locks available"):
        patch.setattr(fcntl, "flock", no_locks)
        build(repo_a, cfg, download=False)
    assert not store_of(repo_a).exists()
    assert build(repo_a, cfg, download=False).full


def test_a_directory_at_the_store_path_is_a_build_error(repo_a, cfg):
    store_of(repo_a).mkdir(parents=True)
    with pytest.raises(BuildError):
        build(repo_a, cfg, download=False)
    assert sorted(p.name for p in store_of(repo_a).parent.iterdir()) == ["build.lock", "graph.sqlite"]


def _zero_the_nodes_pages(store: Path) -> None:
    """Zero the pages from the `nodes` table's root on, as a disk fault might; the header and schema stay intact."""
    conn = sqlite3.connect(store)
    root = conn.execute("SELECT rootpage FROM sqlite_master WHERE name = 'nodes'").fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    conn.close()
    data = bytearray(store.read_bytes())
    assert root > 2 and len(data) >= root * size
    data[(root - 1) * size : root * size] = bytes(size)
    store.write_bytes(bytes(data))


def test_a_store_damaged_in_the_middle_is_rebuilt_fresh(repo_a, cfg):
    first = build(repo_a, cfg, download=False)
    _zero_the_nodes_pages(store_of(repo_a))
    commit(repo_a, {"pkg/slots.py": b"def lend(): ...\n"})
    again = build(repo_a, cfg, download=False)
    assert again.full and again.previous is None and again.commit != first.commit
    conn = sqlite3.connect(store_of(repo_a))
    try:
        assert conn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    finally:
        conn.close()
    assert read(repo_a, graph_store.nodes_at, "pkg/slots.py")
    assert build(repo_a, cfg, download=False).parsed == 0  # the next build is a delta over the sound store


def test_a_damaged_page_met_during_a_build_is_a_build_error(repo_a, cfg, monkeypatch):
    first = build(repo_a, cfg, download=False)
    commit(repo_a, {"pkg/slots.py": b"def lend(): ...\n"})

    def damaged(*args):
        raise sqlite3.DatabaseError("database disk image is malformed")

    with pytest.MonkeyPatch.context() as patch, pytest.raises(BuildError, match="malformed"):
        patch.setattr(graph_store, "prune_facts", damaged)
        build(repo_a, cfg, download=False)
    assert read(repo_a, graph_store.meta)["commit"] == first.commit


CANARY = b"zqxcanary7731"


def test_a_path_that_becomes_ignored_keeps_none_of_its_text(tmp_path, cfg):
    repo = make_repo(tmp_path, {"keep.py": b"K = 1\n",
                                "notes.py": b'def tell():\n    """' + CANARY + b' is said here."""\n'})
    build(repo, cfg, download=False)
    assert CANARY.decode() in repr(read(repo, graph_store.dump))
    commit(repo, {".gitignore": b"notes.py\n"})
    build(repo, cfg, download=False)
    assert rows(repo)["notes.py"].state == "ignored"
    assert CANARY.decode() not in repr(read(repo, graph_store.dump))
    assert CANARY not in store_of(repo).read_bytes()  # `secure_delete`: no free page keeps the dropped text either


def test_a_python_only_repository_never_starts_uv(repo_a, cfg, monkeypatch):
    modes: list[str] = []
    real = graph_parse.worker_argv
    monkeypatch.setattr(graph_parse, "worker_argv", lambda mode: modes.append(mode) or real(mode))
    started: list[str] = []
    real_init = graph_parse.Parser.__init__

    def init(self, **kw):
        real_init(self, **kw)
        started.append(self.mode)

    monkeypatch.setattr(graph_parse.Parser, "__init__", init)
    build(repo_a, cfg, download=True)
    commit(repo_a, {"pkg/slots.py": b"def lend(): ...\n"})
    build(repo_a, cfg, download=True)
    assert started == ["stdlib", "stdlib"] and set(modes) == {"stdlib"}
    commit(repo_a, {"web/a.ts": b"export const a = 1;\n"})  # a TypeScript blob to parse: the uv modes are tried
    modes.clear()
    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(graph_parse, "HANDSHAKE_S", {**graph_parse.HANDSHAKE_S, "locked": 0.01})
        build(repo_a, cfg, download=True)
    assert modes[0] == "locked"


# --- versions and grammars ---


def test_a_stored_version_that_differs_is_extracted_again(repo_a, cfg, monkeypatch):
    build(repo_a, cfg, download=False)
    conn = sqlite3.connect(store_of(repo_a))
    conn.execute("UPDATE files SET version = '0' WHERE lang = 'python'")  # as an older extractor would have left it
    conn.execute("UPDATE facts SET version = '0' WHERE lang = 'python'")
    conn.commit()
    conn.close()
    seen = spy_on_parser(monkeypatch)
    result = build(repo_a, cfg, download=False)
    assert sorted(seen) == [("pkg/cap.py", "python"), ("pkg/slots.py", "python"), ("tests/test_cap.py", "python")]
    assert result.parsed == 3 and {row.version for row in rows(repo_a).values() if row.lang == "python"} == {EXTRACTOR_VERSIONS["python"]}


TS = {"web/a.ts": b'import { b } from "./b";\nexport const a = b;\n', "web/b.ts": b"export const b = 1;\n",
      "app.py": b"A = 1\n"}


def test_a_missing_grammar_is_coarse_and_parsed_exactly_once_present(tmp_path, cfg, monkeypatch):
    # K1 stored `no_grammar` here; K1b's stdlib worker offers TypeScript coarse, so the first build has coarse facts
    repo = make_repo(tmp_path, TS)
    need_grammars()  # before stdlib_only, which it would otherwise see
    with pytest.MonkeyPatch.context() as patch:
        stdlib_only(patch)
        first = build(repo, cfg, download=False)
    found = rows(repo)
    assert (found["web/a.ts"].state, found["web/a.ts"].version) == ("indexed", COARSE_VERSION)
    assert first.languages == {"python": "exact", "typescript": "coarse"}
    assert "symbol" in [n.kind for n in read(repo, graph_store.nodes_at, "web/a.ts")]
    seen = spy_on_parser(monkeypatch)
    later = build(repo, cfg, download=False)  # no new commit: the stored version differed from the parser's
    assert sorted(seen) == [("web/a.ts", "typescript"), ("web/b.ts", "typescript")]
    assert rows(repo)["web/a.ts"].state == "indexed" and later.languages["typescript"] == "exact"
    kept = graph_of(repo)
    stdlib_only(monkeypatch)
    commit(repo, {"app.py": b"A = 2\n"})  # the parser starts and offers TypeScript only coarse: the stored facts stay
    build(repo, cfg, download=False)
    assert rows(repo)["web/a.ts"].state == "indexed"
    assert [n for n in graph_of(repo)["nodes"] if n[3].startswith("web/")] == [n for n in kept["nodes"] if n[3].startswith("web/")]


def test_coarse_rows_become_exact_when_the_grammars_arrive(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"a/b.ts": b"export function f() {}\n",
                                "a/c.ts": b'import { f } from "./b";\nexport function g() { f(); }\n'})
    need_grammars()  # before stdlib_only, which it would otherwise see
    with pytest.MonkeyPatch.context() as patch:  # not `monkeypatch.undo()`: it would undo conftest's state dir too
        stdlib_only(patch)
        first = build(repo, cfg)
    assert first.languages == {"typescript": "coarse"}
    calls = spy_on_parser(monkeypatch)
    second = build(repo, cfg)
    assert second.languages == {"typescript": "exact"} and sorted(p for p, _ in calls) == ["a/b.ts", "a/c.ts"]
    assert second.full is False
    assert {row.version for row in rows(repo).values()} == {second_version(repo)}


def second_version(repo: Path) -> str:
    version = json.loads(read(repo, graph_store.meta)["languages"])["typescript"]
    assert not is_coarse(version)
    return version


def test_exact_rows_keep_their_facts_when_the_grammars_go(tmp_path, cfg, monkeypatch):
    # Review Focus 5: a cleared uv cache after an exact build turns nothing coarse until the blob changes
    need_grammars()
    repo = make_repo(tmp_path, TS)
    build(repo, cfg, download=False)
    exact = {path: row.version for path, row in rows(repo).items() if path.startswith("web/")}
    kept = graph_of(repo)
    stdlib_only(monkeypatch)
    commit(repo, {"app.py": b"A = 2\n"})  # the parser starts, and offers TypeScript only coarse
    later = build(repo, cfg, download=False)
    assert later.languages == {"python": "exact", "typescript": "exact"} and later.parsed == 1
    assert {path: row.version for path, row in rows(repo).items() if path.startswith("web/")} == exact
    assert [n for n in graph_of(repo)["nodes"] if n[3].startswith("web/")] == [n for n in kept["nodes"] if n[3].startswith("web/")]
    assert build(repo, cfg, download=False).languages["typescript"] == "exact"  # and the next build too
    commit(repo, {"web/b.ts": b"export const b = 2;\n"})
    changed = build(repo, cfg, download=False)
    assert rows(repo)["web/b.ts"].version == COARSE_VERSION and rows(repo)["web/a.ts"].version == exact["web/a.ts"]
    assert changed.languages["typescript"] == "coarse"


GO = {"a/b.go": b"package a\n\nfunc F() {}\n", "a/c.go": b"package a\n\nfunc G() { F() }\n"}


def test_the_stdlib_worker_gives_coarse_go_facts_whose_edges_are_heuristic(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, GO)
    stdlib_only(monkeypatch)
    result = build(repo, cfg)
    assert result.languages == {"go": "coarse"}
    assert {row.version for row in rows(repo).values()} == {COARSE_VERSION}
    edges = read(repo, graph_store.dump)["edges"]
    from_go = [e for e in edges if e[4].endswith(".go")]
    assert from_go and {e[3] for e in from_go} == {"heuristic"}


def test_a_coarse_only_repository_does_not_start_the_parser_again(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"a/b.kt": b"package a\n\nfun f() {}\n"})
    stdlib_only(monkeypatch)
    assert build(repo, cfg).languages == {"kotlin": "coarse"}
    no_parser(monkeypatch)  # kotlin has no grammar to wait for: the last build's coarse version is trusted
    assert build(repo, cfg).languages == {"kotlin": "coarse"}


def test_typescript_end_to_end(tmp_path, cfg):
    need_grammars()
    repo = make_repo(tmp_path, TS)
    build(repo, cfg, download=False)
    rid = pack.repo_id(repo)
    edges = {(e[0], e[1], e[2]) for e in read(repo, graph_store.dump)["edges"]}
    assert (f"{rid}:file:web/a.ts#", f"{rid}:file:web/b.ts#", "imports") in edges


def test_the_provider_cache_of_one_build_is_bounded(monkeypatch):
    from agentflow import graph_build

    asked: list[str] = []
    monkeypatch.setattr(graph_store, "providers", lambda conn, key: asked.append(key) or [f"p/{key}"])
    idx = graph_build._Index(None, {}, {}, {})
    for i in range(graph_build.PROVIDERS_CACHE_MAX + 10):
        assert idx.providers(f"k{i}") == [f"p/k{i}"]
        assert len(idx._providers) <= graph_build.PROVIDERS_CACHE_MAX
    assert idx.providers("k0") == ["p/k0"]  # a key dropped from the cache is asked of the store again
    assert len(asked) == graph_build.PROVIDERS_CACHE_MAX + 11


# --- the offer, the ask, the link digest and a build with no pack ---

TWO_PACKAGES = {
    "pyproject.toml": b'[project]\nname = "toylib"\ndependencies = ["requests"]\n',
    "toylib/greet.py": b"import requests\n\ndef hello():\n    return 1\n",
    "package.json": b'{"name": "toy-greet"}',
    "index.js": b'\nimport x from "left-pad";\n',
    "README.md": b"# Toy\n",
}


def test_offer_and_ask_of_a_two_package_repo(tmp_path, cfg):
    repo = make_repo(tmp_path, TWO_PACKAGES)
    build(repo, cfg)
    off, ask = read(repo, graph_store.offer, "r"), read(repo, graph_store.ask, "r")
    assert off.repo == ask.repo == "r"
    assert {p.key for p in off.packages} == {"pkg:pypi/toylib", "pkg:npm/toy-greet"}
    assert ("py:toylib.greet", "toylib/greet.py", "pkg:pypi/toylib") in {(m.key, m.path, m.package) for m in off.modules}
    assert ("pkg:pypi/requests", "pyproject.toml", 1) in {(w.key, w.path, w.line) for w in ask.needs}
    assert ("pkg:npm/left-pad", "index.js", 2) in {(w.key, w.path, w.line) for w in ask.wants}
    assert ("py:requests", "toylib/greet.py", 1) in {(w.key, w.path, w.line) for w in ask.wants}
    assert not any(w.key.startswith("path:") for w in ask.wants)


def test_ask_leaves_out_keys_the_repo_provides(tmp_path, cfg):
    repo = make_repo(tmp_path, {**TWO_PACKAGES, "toylib/cli.py": b"import toylib.greet\n"})
    build(repo, cfg)
    wants = {(w.key, w.path) for w in read(repo, graph_store.ask, "r").wants}
    assert ("py:toylib.greet", "toylib/cli.py") not in wants  # toylib/greet.py provides it
    assert ("py:toylib", "toylib/cli.py") in wants  # a folder with no `__init__.py` provides no `py:toylib`


def test_link_digest_moves_only_with_offer_or_ask(tmp_path, cfg):
    repo = make_repo(tmp_path, TWO_PACKAGES)
    build(repo, cfg)
    first = read(repo, graph_store.meta)["link_digest"]
    assert len(first) == 16 and int(first, 16) >= 0
    assert first == read(repo, graph_store.link_digest)
    commit(repo, {"README.md": b"# Toy\n\nMore words.\n"})
    build(repo, cfg)
    assert read(repo, graph_store.meta)["link_digest"] == first
    commit(repo, {"index.js": b"\n// a comment\nimport x from \"left-pad\";\n"})  # only the import's line moves
    build(repo, cfg)
    moved = read(repo, graph_store.meta)["link_digest"]
    assert moved != first and ("pkg:npm/left-pad", "index.js", 3) in {
        (w.key, w.path, w.line) for w in read(repo, graph_store.ask, "r").wants}
    commit(repo, {"README.md": b"# Toy\n\nEven more words.\n"})
    build(repo, cfg)
    assert read(repo, graph_store.meta)["link_digest"] == moved
    commit(repo, {"toylib/greet.py": b"import requests\nimport numpy\n\ndef hello():\n    return 1\n"})
    build(repo, cfg)
    assert read(repo, graph_store.meta)["link_digest"] != moved


def test_build_with_engine_settings_needs_no_pack(tmp_path):
    from agentflow import graph_build

    repo = make_repo(tmp_path, {"a.py": b"x = 1\n", "docs/guide.md": b"# Guide\n"})
    settings = graph_build.Settings.engine(repo)
    assert settings.base_branch == "main" and settings.backlog_path == ""
    assert settings.max_file_kb == 512 and settings.exclude == ()
    assert graph_build.doc_roots(settings.docs) == ("docs", "docs/plans")
    result = graph_build.build_with(repo, settings)
    assert result.commit == run_git(repo, "rev-parse", "HEAD").strip()
    assert not (repo / ".agentflow").exists() and run_git(repo, "status", "--porcelain", "--ignored") == ""
    assert store_of(repo).is_file() and not store_of(repo).resolve().is_relative_to(repo.resolve())


def test_settings_of_a_config_carry_what_the_build_reads(cfg):
    from agentflow import graph_build

    settings = graph_build.Settings.of(cfg)
    assert settings.base_branch == cfg.project.base_branch and settings.docs == cfg.project.docs
    assert settings.exclude == tuple(cfg.graph.exclude) and settings.max_file_kb == cfg.graph.max_file_kb
    source = cfg.work_source
    assert settings.backlog_path == (source.path if source is not None and source.kind == "backlog" else "")


def test_build_and_build_with_of_settings_give_the_same_graph(tmp_path, cfg, monkeypatch):
    from agentflow import graph_build

    for name in ("GIT_AUTHOR_DATE", "GIT_COMMITTER_DATE"):  # the two commits get one id, even across a second
        monkeypatch.setenv(name, "2026-01-01T00:00:00Z")
    a, b = make_repo(tmp_path, REPO_A, "a"), make_repo(tmp_path, REPO_A, "b")
    assert run_git(a, "rev-parse", "HEAD") == run_git(b, "rev-parse", "HEAD")
    build(a, cfg)
    graph_build.build_with(b, graph_build.Settings.of(cfg))

    def strip(repo: Path) -> dict:
        rid = pack.repo_id(repo)
        return {table: sorted(tuple(str(v).replace(rid, "R") for v in r) for r in found)
                for table, found in graph_of(repo).items()}

    assert strip(a) == strip(b)


# --- contract files: OpenAPI and proto (K3b) ---

CONTRACTS = {
    "proto/toylib/greet/v1/greet.proto": b'syntax = "proto3";\npackage toylib.greet.v1;\nmessage Hello {}\n',
    "proto/app/v1/app.proto": b'syntax = "proto3";\nimport "toylib/greet/v1/greet.proto";\npackage app.v1;\nmessage App {}\n',
    "api/openapi.yaml": b"openapi: 3.0.0\npaths:\n  /a:\n    get: {}\n",
}


def test_the_upgrade_parses_only_the_contract_files(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"a.py": b"A = 1\n", "proto/x/v1/x.proto": b'syntax = "proto3";\npackage x.v1;\n',
                                "openapi.yaml": b"openapi: 3.0.0\npaths:\n  /a:\n    get: {}\n"})
    real = graph_select.language
    monkeypatch.setattr(graph_select, "language", lambda p: None if p.endswith((".proto", ".yaml")) else real(p))
    build(repo, cfg, download=False)  # as an engine before K3b saw them: no language
    monkeypatch.setattr(graph_select, "language", real)
    monkeypatch.setattr(graph_index_version, "index_version", lambda: "99.0")
    seen = spy_on_parser(monkeypatch)
    upgraded = build(repo, cfg, download=False)
    assert sorted(seen) == [("openapi.yaml", "openapi"), ("proto/x/v1/x.proto", "proto")] and upgraded.cached == 1
    assert build(repo, cfg, download=False).parsed == 0


def test_a_proto_change_re_resolves_its_importers_only(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {**CONTRACTS, "a.py": b"A = 1\n"})
    first = build(repo, cfg, download=False)
    assert first.resolved == 4
    commit(repo, {"proto/toylib/greet/v1/greet.proto": CONTRACTS["proto/toylib/greet/v1/greet.proto"] + b"message Bye {}\n"})
    seen = spy_on_parser(monkeypatch)
    result = build(repo, cfg, download=False)
    assert seen == [("proto/toylib/greet/v1/greet.proto", "proto")] and result.resolved == 2
    edges = read(repo, graph_store.dump)["edges"]
    assert [e for e in edges if e[2] == "imports" and "app.proto" in e[0] and "greet.proto" in e[1]]


def test_a_vendored_proto_and_an_ignored_openapi_are_never_handed_over(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"third_party/x.proto": b'syntax = "proto3";\npackage x.v1;\n', "gen/openapi.yaml": b"openapi: 3.0.0\n",
                                ".gitignore": b"gen/\n", "ok/y.proto": b'syntax = "proto3";\npackage y.v1;\n'}, force=True)
    seen = spy_on_parser(monkeypatch)
    result = build(repo, cfg, download=False)
    assert seen == [("ok/y.proto", "proto")] and result.left_out == {"ignored": 1, "vendored": 1}
    assert read(repo, graph_store.nodes_at, "third_party/x.proto") == [] and read(repo, graph_store.nodes_at, "gen/openapi.yaml") == []


def test_hostile_contract_documents_cost_a_note(tmp_path, cfg, monkeypatch):
    stdlib_only(monkeypatch)
    paths = b"".join(b"  /p%d:\n    get:\n" % i for i in range(50_000))  # 100,000 lines, far past MAX_ROUTES
    hostile = {
        "bomb/openapi.yaml": b"openapi: 3.0.0\npaths:\n  /a: &a\n    get:\n" + b"".join(b"  /b%d: *a\n" % i for i in range(300)),
        "long/openapi.yaml": b"openapi: 3.0.0\npaths:\n" + paths,
        "flow/openapi.yaml": b"openapi: 3.0.0\npaths: {/a: {get: {}}}\n",
        "deep/openapi.json": b"[" * 10_000 + b"]" * 10_000,
        "open/x.proto": b'syntax = "proto3";\n/* never closed\nmessage A {}\n',
        "braces/x.proto": b'syntax = "proto3";\nmessage A ' + b"{" * 100_000 + b"}" * 100_000 + b"\n",
    }
    repo = make_repo(tmp_path, hostile)
    result = build(repo, dataclasses.replace(cfg, graph=GraphPolicy(enabled=True, max_file_kb=4096)), download=False)
    assert result.parsed == len(hostile)
    stored = rows(repo)
    for path in hostile:
        assert stored[path].note, path
    long_routes = [n for n in read(repo, graph_store.dump)["nodes"] if n[1] == "route" and n[3] == "long/openapi.yaml"]
    assert len(long_routes) == MAX_ROUTES and "routes_cut" in stored["long/openapi.yaml"].note


# --- the final review's fixes ---


def test_the_deadline_is_checked_while_the_keys_are_set(tmp_path, cfg, monkeypatch):  # final review C2
    import time

    from agentflow import graph_build

    repo = make_repo(tmp_path, {f"m{i}.py": b"import os\n" for i in range(5)})
    builds = []
    real_init = graph_build._Build.__init__

    def init(self, *args, **kwargs):
        real_init(self, *args, **kwargs)
        builds.append(self)

    calls = []
    real_wanted = graph_build.wanted

    def wanted(path, facts):
        calls.append(path)
        builds[-1].deadline = time.monotonic() - 1  # the deadline passes while the first path's keys are set
        return real_wanted(path, facts)

    monkeypatch.setattr(graph_build._Build, "__init__", init)
    monkeypatch.setattr(graph_build, "wanted", wanted)
    with pytest.raises(BuildError, match=graph_build.TIMED_OUT):
        build(repo, cfg, download=False, deadline=time.monotonic() + 600)
    assert calls == ["m0.py"]


def test_a_proto_of_100_segment_names_builds_within_its_deadline(tmp_path, cfg, monkeypatch):  # final review C2
    import time

    stdlib_only(monkeypatch)
    package = ".".join(["a"] * 100)
    fields = b"".join(b"  %s f%d = %d;\n" % (".".join(["x"] * 98 + [chr(97 + i // 26), chr(97 + i % 26)]).encode(), i, i + 1)
                      for i in range(150))
    repo = make_repo(tmp_path, {"p.proto": b'syntax = "proto3";\npackage %s;\nmessage M {\n%s}\n' % (package.encode(), fields)})
    started = time.monotonic()
    try:
        build(repo, cfg, download=False, deadline=started + 2)
    except BuildError as error:
        assert str(error) == TIMED_OUT
    took = time.monotonic() - started
    assert took < 2 + 8, took  # once ~27 s of candidates past a 2 s deadline


def test_a_lone_surrogate_in_a_summary_or_a_docstring_builds(tmp_path, cfg, monkeypatch):  # final review, security low
    stdlib_only(monkeypatch)
    repo = make_repo(tmp_path, {
        "openapi.json": b'{"openapi": "3.0.0", "paths": {"/x": {"get": {"summary": "s\\ud800t"}}}}\n',
        "m.py": b'def f():\n    "a\\ud800b"\n',
    })
    result = build(repo, cfg, download=False)
    assert result.parsed == 2
    texts = {(n[1], n[3]): n for n in read(repo, graph_store.dump)["nodes"]}
    dumped = json.dumps(read(repo, graph_store.dump), ensure_ascii=False)
    assert "\ud800" not in dumped and "s t" in dumped
    assert ("route", "openapi.json") in texts


# --- K3c: routes in code and the calls that reach them ---

LIB = Path(__file__).parent / "fixtures" / "workspace" / "lib"


@pytest.fixture
def lib_repo(tmp_path):
    files = {p.relative_to(LIB).as_posix(): p.read_bytes() for p in sorted(LIB.rglob("*"))
             if p.is_file() and "__pycache__" not in p.parts}
    return make_repo(tmp_path, files, "lib")


def spy_on_resolve(monkeypatch) -> list[str]:
    from agentflow import graph_build

    seen: list[str] = []
    real = graph_build.resolve

    def resolve(repo_id, path, facts, index, **kwargs):
        seen.append(path)
        return real(repo_id, path, facts, index, **kwargs)

    monkeypatch.setattr(graph_build, "resolve", resolve)
    return seen


def test_the_testclient_test_is_used_here_of_the_route_file(lib_repo, cfg):
    build(lib_repo, cfg, download=False)
    rid = pack.repo_id(lib_repo)
    used = read(lib_repo, graph_store.importers, ["toylib/api.py"], 50)
    assert used == [("tests/test_api.py", "references", "toylib/api.py")]
    assert read(lib_repo, graph_store.counts)["calls"] == 1
    edges = {(e[0], e[1], e[2], e[3]) for e in read(lib_repo, graph_store.dump)["edges"] if e[4] == "tests/test_api.py"}
    assert (f"{rid}:file:tests/test_api.py#", f"{rid}:route:toylib/api.py#http:GET:/v1/greetings/:", "references",
            "heuristic") in edges
    assert not [e for e in edges if "http:POST:" in e[1]]  # the POST route is another method


CALLER = b'import requests\n\n\ndef load(i):\n    return requests.get(f"/API/Users/{i}")\n'
UNRELATED = b'import requests\n\n\ndef bill():\n    return requests.get("/billing/invoices")\n'
ROUTES = (b'from fastapi import APIRouter\n\nrouter = APIRouter()\n\n\n@router.get("/api/users/{id}")\ndef user(id):\n'
          b'    return id\n')


def test_a_delta_finds_a_caller_written_in_another_case(tmp_path, cfg, monkeypatch):
    repo = make_repo(tmp_path, {"caller.py": CALLER, "billing.py": UNRELATED, "a.py": b"A = 1\n"})
    build(repo, cfg, download=False)
    rid = pack.repo_id(repo)
    assert read(repo, graph_store.importers, ["caller.py", "billing.py"], 50) == []
    commit(repo, {"routes.py": ROUTES})
    resolved = spy_on_resolve(monkeypatch)
    result = build(repo, cfg, download=False)
    assert sorted(resolved) == ["caller.py", "routes.py"] and result.resolved == 2  # billing.py shares no segment
    route = f"{rid}:route:routes.py#http:GET:/api/users/:"
    assert (f"{rid}:file:caller.py#", route, "references", "heuristic") in {
        tuple(e[:4]) for e in read(repo, graph_store.dump)["edges"]}
    assert read(repo, graph_store.importers, ["routes.py"], 50) == [("caller.py", "references", "routes.py")]
    full = full_graph_of(repo, cfg, monkeypatch, tmp_path / "full")
    assert graph_of(repo)["edges"] == full["edges"]  # the delta equals a full build


SEVEN = {
    "a.py": b'import requests\n\nrequests.get("/v1/a/b")\n',
    "web/a.ts": b'export const a = fetch("/v1/a/b");\n',
    "web/b.tsx": b"export const B = () => null;\n",
    "web/c.js": b"export const c = 1;\n",
    "src/A.cs": b"namespace A { public class B {} }\n",
    "src/A.java": b"package a;\npublic class A {}\n",
    "go/a.go": b"package a\n\nfunc F() {}\n",
    "README.md": b"# Toy\n",
    "pyproject.toml": b'[project]\nname = "toy"\nversion = "1.0"\n',
    "proto/x/v1/x.proto": b'syntax = "proto3";\npackage x.v1;\n',
    "openapi.yaml": b"openapi: 3.0.0\npaths:\n  /v1/a/{id}:\n    get: {}\n",
}
BEFORE_K3C = {"python": "2", "typescript": "2", "tsx": "2", "javascript": "2", "csharp": "1", "java": "1", "go": "1"}


def test_the_upgrade_reparses_the_seven_languages_only(tmp_path, cfg, monkeypatch):
    need_grammars()
    repo = make_repo(tmp_path, SEVEN)
    build(repo, cfg, download=False)
    rid = pack.repo_id(repo)
    route = f"{rid}:route:openapi.yaml#http:GET:/v1/a/:"
    callers = {(f"{rid}:file:{p}#", route, "references") for p in ("a.py", "web/a.ts")}
    assert callers <= {tuple(e[:3]) for e in read(repo, graph_store.dump)["edges"]}  # what a full build gives
    # as the engine before K3c left it: its extractor versions, its index version (in `meta.index` and in `meta.settings`),
    # no HTTP key of K3c's and no call edge
    conn = sqlite3.connect(store_of(repo))
    for lang, old in BEFORE_K3C.items():
        for table in ("files", "facts"):
            conn.execute(f"UPDATE {table} SET version = ? || substr(version, instr(version || '+', '+')) WHERE lang = ?",
                         (old, lang))
    conn.execute("UPDATE meta SET value = '0.0' WHERE key = 'index'")
    settings = json.loads(conn.execute("SELECT value FROM meta WHERE key = 'settings'").fetchone()[0])
    conn.execute("UPDATE meta SET value = ? WHERE key = 'settings'", (json.dumps({**settings, "index": "0.0"}, sort_keys=True),))
    for table in ("provides", "wants"):
        conn.execute(f"DELETE FROM {table} WHERE key LIKE 'httpseg:%' OR key LIKE 'call:%'")
    conn.execute("DELETE FROM edges WHERE dst LIKE ? AND kind = 'references'", (f"{rid}:route:%",))
    conn.commit()
    conn.close()
    assert {row.version.split("+")[0] for row in rows(repo).values() if row.lang in BEFORE_K3C} == {"1", "2"}
    assert not [k for k, p in read(repo, graph_store.dump)["provides"] if p == "openapi.yaml" and k.startswith("httpseg:")]
    seen = spy_on_parser(monkeypatch)
    upgraded = build(repo, cfg, download=False)
    assert sorted(seen) == [("a.py", "python"), ("go/a.go", "go"), ("src/A.cs", "csharp"), ("src/A.java", "java"),
                            ("web/a.ts", "typescript"), ("web/b.tsx", "tsx"), ("web/c.js", "javascript")]
    assert upgraded.parsed == 7
    assert {row.lang: row.version.split("+")[0] for row in rows(repo).values() if row.lang in BEFORE_K3C} == {
        lang: EXTRACTOR_VERSIONS[lang] for lang in BEFORE_K3C}
    assert read(repo, graph_store.counts)["calls"] == 2  # the Python and the TypeScript call, read by the new extractors
    dumped = read(repo, graph_store.dump)
    assert upgraded.full is True  # the settings name the engine: an upgrade resolves every path again
    assert {k for k, p in dumped["provides"] if p == "openapi.yaml" and k.startswith("httpseg:")} == {"httpseg:v1", "httpseg:a"}
    assert callers <= {tuple(e[:3]) for e in dumped["edges"]}  # an unparsed OpenAPI file's route is reached as in a full build
    seen.clear()
    assert build(repo, cfg, download=False).parsed == 0 and seen == []


def test_coarse_facts_hold_no_route_or_call(tmp_path, cfg, monkeypatch):
    stdlib_only(monkeypatch)
    kt = (b'package a\n\nimport org.springframework.web.bind.annotation.GetMapping\n\nclass C {\n'
          b'    @GetMapping("/a/b")\n    fun f() = client.get("/a/b")\n}\n')
    repo = make_repo(tmp_path, {"a/C.kt": kt, "a/D.java": b'package a;\nclass D { void g() { rest.getForObject("/a/b", String.class); } }\n'})
    result = build(repo, cfg, download=False)
    assert result.languages == {"java": "coarse", "kotlin": "coarse"}
    dumped = read(repo, graph_store.dump)
    assert [n for n in dumped["nodes"] if n[1] == "route"] == []
    keys = [k for k, _ in (*dumped["provides"], *dumped["wants"]) if k.startswith(("http:", "call:", "httpseg:"))]
    assert keys == [] and "calls" not in read(repo, graph_store.counts)


# --- MVC convention routes (K9a-cs) ---

MVC = {
    "Program.cs": b'var app = WebApplication.Create();\napp.MapControllerRoute("default", "{controller=Home}/{action=Index}/{id?}");\n',
    "HomeController.cs": (b"using Microsoft.AspNetCore.Mvc;\nnamespace Shop;\npublic class HomeController : Controller {\n"
                          b"    public IActionResult Index() => View();\n}\n"),
    "Caller.cs": b'namespace Shop.Client;\nclass Caller { async System.Threading.Tasks.Task Run(System.Net.Http.HttpClient c) {\n'
                 b'  await c.GetAsync("/Home/Index");\n} }\n',
}
SITE = b'var app = WebApplication.Create();\napp.MapControllerRoute("site", "site/{controller}/{action}");\n'


def _route_edges(repo: Path, src: str) -> list[str]:
    return sorted(e[1] for e in graph_of(repo)["edges"] if e[0].endswith(f"{src}#") and e[2] == "references")


def test_a_template_change_reaches_the_calls(tmp_path, cfg, monkeypatch):
    need_grammars()
    repo = make_repo(tmp_path, MVC)
    build(repo, cfg)
    before = _route_edges(repo, "Caller.cs")
    assert before and all(dst.endswith("#http:GET:/Home/Index") for dst in before)
    resolved: list[str] = []
    real = graph_store.replace_graph
    monkeypatch.setattr(graph_store, "replace_graph", lambda conn, path, *rest: (resolved.append(path), real(conn, path, *rest))[1])
    commit(repo, {"Program.cs": SITE})
    build(repo, cfg)
    assert {"Program.cs", "HomeController.cs", "Caller.cs"} <= set(resolved)
    assert resolved.count("Caller.cs") == 1  # one wave, no more
    after = _route_edges(repo, "Caller.cs")  # a call matches a route it is the tail of: `/Home/Index` ends `/site/Home/Index`
    assert [dst.split("#", 1)[1] for dst in after] == ["http:GET:/site/Home/Index"]
    assert read(repo, graph_store.providers, "http:GET:/site/Home/Index") == ["HomeController.cs"]
    assert read(repo, graph_store.providers, "http:GET:/Home/Index") == []


def test_the_offer_carries_convention_routes(tmp_path, cfg):
    need_grammars()
    repo = make_repo(tmp_path, {**MVC, "Program.cs": SITE})
    build(repo, cfg)
    offered = read(repo, graph_store.offer, "r")
    assert "http:GET:/site/Home/Index" in {r.key for r in offered.http}


def test_a_delta_of_a_convention_change_equals_a_full_build(tmp_path, cfg, monkeypatch):
    need_grammars()
    repo = make_repo(tmp_path, MVC)
    build(repo, cfg)
    commit(repo, {"Program.cs": SITE})
    build(repo, cfg)
    assert graph_of(repo) == full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere")


def test_a_build_with_nothing_changed_resolves_no_convention_file_again(tmp_path, cfg):
    need_grammars()
    repo = make_repo(tmp_path, MVC)
    build(repo, cfg)
    assert build(repo, cfg).resolved == 0
    commit(repo, {"Caller.cs": MVC["Caller.cs"] + b"// a comment\n"})
    assert build(repo, cfg).resolved == 1  # the caller only: the controller's keys did not move


NODE_RPC = {
    "server.ts": (b'import { Controller } from "@nestjs/common";\nimport { GrpcMethod } from "@nestjs/microservices";\n\n'
                  b'@Controller()\nexport class OrdersController {\n  @GrpcMethod("Orders", "Reserve")\n'
                  b'  reserve(data: unknown) {\n    return data;\n  }\n}\n'),
    "client.ts": (b'import { ClientGrpc } from "@nestjs/microservices";\n'
                  b'export function run(client: ClientGrpc) {\n  const svc = client.getService<Orders>("Orders");\n'
                  b'  svc.reserve(1);\n}\n'),
}


def test_a_node_grpc_server_with_no_proto_stores_and_offers_its_key(tmp_path, cfg, monkeypatch):
    need_grammars()
    repo = make_repo(tmp_path, NODE_RPC)
    build(repo, cfg)
    assert read(repo, graph_store.providers, "grpc:Orders/Reserve") == ["server.ts"]
    assert "grpc:Orders/Reserve" in {r.key for r in read(repo, graph_store.offer, "r").grpc}
    commit(repo, {"server.ts": NODE_RPC["server.ts"].replace(b'"Reserve"', b'"Place"')})
    build(repo, cfg)
    assert read(repo, graph_store.providers, "grpc:Orders/Reserve") == []
    assert read(repo, graph_store.providers, "grpc:Orders/Place") == ["server.ts"]
    assert graph_of(repo) == full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere")


def test_a_body_only_edit_of_a_controller_keeps_the_calls_that_sort_before_it(tmp_path, cfg, monkeypatch):
    need_grammars()
    repo = make_repo(tmp_path, MVC)
    build(repo, cfg)
    before = _route_edges(repo, "Caller.cs")
    assert before
    commit(repo, {"HomeController.cs": MVC["HomeController.cs"].replace(b"View()", b"View(null)")})
    build(repo, cfg)
    assert _route_edges(repo, "Caller.cs") == before  # `Caller.cs` is resolved before `HomeController.cs`
    assert graph_of(repo) == full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere")


# --- K9f: constants and wrappers across files ---

URLS = b'public static class ActionUrl { public const string List = "/v1/x/listbyids?{0}"; }\n'
# B changes its local, so the worker cannot read its path (a forwarded parameter would be a wrapper, which counts nothing)
SVC = (b'public class Svc { HttpClient _h; public Task A() => _h.GetAsync(ActionUrl.List);'
       b' public Task B() { var u = ActionUrl.List; u += "x"; return _h.GetAsync(u); } }\n')
CTRL = (b'[ApiController]\n[Route("v1/x")]\npublic class XController : ControllerBase '
        b'{ [HttpGet("listbyids")] public IActionResult ListByIds() => Ok(); }\n')


def cs_repo(tmp_path):
    need_grammars()
    return make_repo(tmp_path, {"Urls/ActionUrl.cs": URLS, "Svc.cs": SVC, "Api/XController.cs": CTRL})


def test_a_cross_file_constant_gives_a_call_an_edge_and_a_count(tmp_path, cfg):
    repo = cs_repo(tmp_path)
    build(repo, cfg)
    assert read(repo, graph_store.resolved_of, "Svc.cs") == (Call("GET", "/v1/x/listbyids", 1, "client"),)
    assert read(repo, graph_store.calls_of, "Svc.cs") == [("call:GET:/v1/x/listbyids", 1)]
    assert any("http:GET:/v1/x/listbyids" in e for e in _route_edges(repo, "Svc.cs"))
    assert read(repo, graph_store.counts)["calls_unresolved"] == 1  # B's plain parameter, from the worker's note


def test_a_changed_constant_re_resolves_its_users(tmp_path, cfg, monkeypatch):
    repo = cs_repo(tmp_path)
    build(repo, cfg)
    resolved = spy_on_resolve(monkeypatch)
    commit(repo, {"Urls/ActionUrl.cs": URLS.replace(b"listbyids", b"other")})
    build(repo, cfg)
    assert "Svc.cs" in resolved
    assert read(repo, graph_store.resolved_of, "Svc.cs") == (Call("GET", "/v1/x/other", 1, "client"),)


def test_a_controller_change_keeps_the_resolved_call_wants(tmp_path, cfg, monkeypatch):
    repo = cs_repo(tmp_path)
    build(repo, cfg)
    resolved = spy_on_resolve(monkeypatch)
    commit(repo, {"Api/XController.cs": CTRL.replace(b'"listbyids"', b'"listbyids2"')})
    build(repo, cfg)
    assert "Svc.cs" in resolved and not any("listbyids" in e for e in _route_edges(repo, "Svc.cs"))
    assert read(repo, lambda c: graph_store.wanting(c, {"call:GET:/v1/x/listbyids"})) == {"Svc.cs"}


def test_a_deleted_user_of_a_constant_leaves_no_resolved_rows(tmp_path, cfg):
    repo = cs_repo(tmp_path)
    build(repo, cfg)
    commit(repo, {"Svc.cs": None})
    build(repo, cfg)
    assert read(repo, graph_store.resolved_of, "Svc.cs") == ()
    assert "calls_unresolved" not in read(repo, graph_store.counts)


def test_a_delta_of_a_constant_change_equals_a_full_build(tmp_path, cfg, monkeypatch):
    repo = cs_repo(tmp_path)
    build(repo, cfg)
    commit(repo, {"Urls/ActionUrl.cs": URLS.replace(b"listbyids", b"other")})
    build(repo, cfg)
    delta_graph = graph_of(repo)
    assert delta_graph["resolved_calls"] == [(1, "GET", "Svc.cs", "/v1/x/other")]
    assert delta_graph["resolve_counts"] == []
    assert delta_graph == full_graph_of(repo, cfg, monkeypatch, tmp_path / "elsewhere")
