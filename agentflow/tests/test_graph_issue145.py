"""Issue 145 end to end: constants and wrappers read across files give `http` rows on the declared pairs, the shared
library case is counted and links nothing, and neither a secret-shaped constant nor a hostile file gets past the worker.
The five repositories are `fixtures/graph/issue-145/`, indexed and joined as `test_graph_k9d.py` does for its shop."""

from __future__ import annotations

import dataclasses
import json
import shutil
from pathlib import Path

import pytest
from conftest import ENGINE
from test_graph_build import need_grammars, read
from test_graph_workspace import build_all, git_repo, links, pack_text, write_user

from agentflow import flow as flow_cli
from agentflow import graph_links, graph_pin, graph_store, graph_walk, pack
from agentflow.graph_workspace import member_id, relink

FIXTURES = ENGINE / "tests" / "fixtures" / "graph" / "issue-145"
DECLARED = ("consumer -> provider", "frontend -> provider", "bff -> provider")
NAMES = ("provider", "consumer", "frontend", "lib", "bff")
KEY = "http:GET:/v1/x/listbyids"


@dataclasses.dataclass
class World:
    repos: dict[str, Path]

    def id(self, name: str) -> str:
        return member_id(self.repos[name])


def make_world(tmp_path: Path, calls=DECLARED, prepare=None) -> World:
    """The fixture repositories (each changed by `prepare(dirs)` first, when it is given), indexed and joined."""
    root = tmp_path / "world"
    sources = tmp_path / "sources"
    dirs = {name: sources / name for name in NAMES}
    for name, path in dirs.items():
        shutil.copytree(FIXTURES / name, path)
    if prepare is not None:
        prepare(dirs)
    root.mkdir()
    repos = {name: git_repo(path, root / name, pack_text({"enabled": True})) for name, path in dirs.items()}
    write_user(list(repos.values()), graph=True, calls=list(calls))
    build_all()
    relink()
    return World(repos)


@pytest.fixture(autouse=True)
def outside_a_run(monkeypatch):
    """The suite may itself run inside an agentflow session: a build would refuse and a read use that run's snapshot."""
    monkeypatch.delenv("AGENTFLOW_RUN", raising=False)
    monkeypatch.delenv(graph_pin.ENV, raising=False)
    need_grammars()


def cli(capsys, repo: Path, *argv: str) -> tuple[int, str]:
    code = flow_cli.main(["-C", str(repo), "graph", *argv])
    return code, capsys.readouterr().out


def sql(repo: Path, query: str, *args) -> list[tuple]:
    return read(repo, lambda conn: [tuple(row) for row in conn.execute(query, args)])


def store_bytes(repo: Path) -> bytes:
    store = graph_store.path_for(pack.state_dir(repo))
    return b"".join(path.read_bytes() for path in (store, store.with_name(store.name + "-wal")) if path.exists())


def links_bytes() -> bytes:
    path = graph_links.links_path()
    return b"".join(p.read_bytes() for p in (path, path.with_name(path.name + "-wal")) if p.exists())


def test_declared_pairs_get_http_rows(tmp_path):  # criteria 1, 2, 3, 6
    world = make_world(tmp_path)
    rows = {(r.consumer, r.provider, r.key) for r in links().rows if r.grain == "http"}
    assert (world.id("consumer"), world.id("provider"), KEY) in rows
    assert (world.id("frontend"), world.id("provider"), KEY) in rows
    assert not any(consumer == world.id("bff") for consumer, _, _ in rows)  # criterion 4: the shared library is not read


def test_the_repos_diagram_draws_the_http_edges(tmp_path, capsys):
    world = make_world(tmp_path)
    code, out = cli(capsys, world.repos["consumer"], "diagram", "repos", "--json")
    assert code == 0
    reply = json.loads(out)
    label = {n["id"]: n["label"] for n in reply["nodes"]}
    edges = {(label[e["src"]], label[e["dst"]]): e["grains"] for e in reply["edges"]}
    assert edges[("repo consumer", "repo provider")].get("http", 0) >= 1
    assert edges[("repo frontend", "repo provider")].get("http", 0) >= 1
    assert not any(src == "repo bff" for src, _ in edges)  # the shared library case draws nothing


def test_the_shared_library_case_keeps_its_banner_and_is_counted(tmp_path, capsys):  # criterion 4, Q2 = A
    world = make_world(tmp_path, ("bff -> provider",))
    code, out = cli(capsys, world.repos["bff"], "diagram", "repos")
    assert code == 0 and graph_walk.NO_CALLS_MATCHED in out
    code, out = cli(capsys, world.repos["bff"], "status", "--json")
    assert code == 0 and json.loads(out)["calls_no_client"] == 1


def test_the_consumer_counts_nothing_lost(tmp_path, capsys):  # criterion 5
    world = make_world(tmp_path)
    code, out = cli(capsys, world.repos["consumer"], "status", "--json")
    data = json.loads(out)
    assert code == 0 and data["calls_unresolved"] == 0 and data["calls_no_client"] == 0 and data["calls"] >= 1


SECRETS = (b"s3cret", b"application/json", b"0123456789abcdef0123456789abcdef01234567", b"key=abc", b"h.example")


def test_no_secret_shaped_constant_reaches_the_store_or_the_links(tmp_path):  # criterion 7
    def plant(dirs):
        (dirs["consumer"] / "Urls" / "Secrets.cs").write_text(
            'public static class Secrets {\n'
            '  public const string Mime = "application/json";\n'
            '  public const string Key = "0123456789abcdef0123456789abcdef01234567";\n'
            '  public const string Base = "https://bot:s3cret@h.example:8443/v1/x/secured?key=abc";\n}\n')
    world = make_world(tmp_path, DECLARED, prepare=plant)
    store = store_bytes(world.repos["consumer"])
    assert b"/v1/x/secured" in store  # the URL's path is kept: the check below reads a store that holds the constants
    for blob in (store, links_bytes()):
        assert not any(secret in blob for secret in SECRETS)


def test_a_hostile_repository_builds_within_the_limits(tmp_path, capsys):  # criterion 7
    def plant(dirs):
        api = dirs["frontend"] / "src" / "hostile"
        api.mkdir()
        (api / "consts.ts").write_text("".join(f'export const C{i} = "/v1/c{i}";\n' for i in range(10_000)))
        (api / "deep.ts").write_text("export const O = " + "{ a: " * 50 + '"/v1/x"' + " }" * 50 + ";\n")
        (api / "args.ts").write_text("f(" + ", ".join(["C1"] * 100_000) + ");\n")
        (api / "get.ts").write_text("".join(
            f"export class G{n} {{ get(a: string{''.join(f', b{i}?: number' for i in range(n))}) {{ return fetch(a); }} }}\n"
            for n in range(9)))
        (api / "calls.ts").write_text('import { C1 } from "./consts";\n' + "x.get(C1);\n" * 6000)
    world = make_world(tmp_path, DECLARED, prepare=plant)
    code, out = cli(capsys, world.repos["frontend"], "status", "--json")
    assert code == 0 and json.loads(out)["calls"] >= 1
    [(note,)] = sql(world.repos["frontend"], "SELECT note FROM files WHERE path = ?", "src/hostile/calls.ts")
    assert "call_sites_cut" in note
