"""The pure diagram builder (K6 §1, §3, §4, §6, §7): the cleaner, the cap, the ids, the layout and the two renderers."""
from __future__ import annotations

import random
import re
from dataclasses import replace

import pytest

from agentflow.graph_diagram import (
    LINK_ATTRS,
    MAX_NODES,
    MAX_NODES_LIMIT,
    REPO_ATTRS,
    DIR_ATTRS,
    Diagram,
    as_json,
    build,
    clean,
    mermaid,
)
from agentflow.graph_model import NODE_KINDS
from agentflow.graph_walk import DEPTHS, HARD_STOP, VIEWS, DEdge, DNode, Indexed, Subgraph, Why


def node(key, kind="file", layer=0, group="", current=False, label="", path=""):
    return DNode(key, kind, label or f"{kind} {key}", layer, group, current, path)


def edge(src, dst, label="", heuristic=False, kind="imports", count=1):
    return DEdge(src, dst, kind, label, heuristic, count=count)


def sub(nodes, edges=(), view="flow", indexed=(), stopped=False, attrs=None, more=0, dropped=()):
    return Subgraph(view, tuple(nodes), tuple(edges), tuple(indexed), stopped, attrs=attrs or {}, more=more,
                    dropped=tuple(dropped))


def test_constants_are_the_spec_ones():
    assert VIEWS == ("repos", "module", "flow", "trace", "domain")
    assert DEPTHS == {"module": (1, 3), "flow": (4, 8)}
    assert HARD_STOP == 10
    assert (MAX_NODES, MAX_NODES_LIMIT) == (60, 300)


def test_clean_refuses_every_syntax_character():
    for ch in ['"', "#", "<", ">", "`", "{", "}", "[", "]", "|", "%", ";", "\n", "é", "‮"]:
        assert clean("a" + ch + "b") == "a_b", repr(ch)
    assert clean('a"]%%{init}%%b') == "a_init_b"
    assert clean("x" * 100) == "x" * 77 + "..."
    assert clean("ok/a.py:f(1) @x+y=z*w-v") == "ok/a.py:f(1) @x+y=z*w-v"
    assert clean("x" * 80) == "x" * 80
    assert clean("x" * 20, limit=10) == "x" * 7 + "..."


def test_build_keeps_roots_then_layer_kind_key():
    roots = [node(f"r{i}") for i in range(5)]
    mid = [node(f"m{i:02d}", layer=1) for i in range(30)]
    files = [node(f"f{i:02d}", layer=2) for i in range(20)]
    symbols = [node(f"s{i:02d}", "symbol", layer=2) for i in range(15)]
    everything = roots + mid + files + symbols
    edges = [edge("r0", "s14"), edge("r0", "s04"), edge("m00", "f19"), edge("s14", "s13"), edge("f00", "m29")]
    d = build(sub(everything, edges), 60)
    kept = [n.key for n in d.nodes]
    want = [f"r{i}" for i in range(5)] + [f"m{i:02d}" for i in range(30)] + [f"f{i:02d}" for i in range(20)]
    want += [f"s{i:02d}" for i in range(5)]
    assert kept == want
    assert len(kept) == 60
    assert d.more == 10 and d.more_plus is False
    assert d.ids["r0"] == "n0" and d.ids["s04"] == "n59"
    assert {(e.src, e.dst) for e in d.edges} == {("r0", "s04"), ("m00", "f19"), ("f00", "m29")}
    assert all(e.src in d.ids and e.dst in d.ids for e in d.edges)


def test_build_sorts_by_kind_order_of_node_kinds_then_repo_then_link():
    kinds = ["link", "repo", "route", "symbol", "file", "item"]
    d = build(sub([node(f"k:{k}", k) for k in kinds], view="repos"))
    order = NODE_KINDS + ("repo", "link")
    assert [n.kind for n in d.nodes] == sorted(kinds, key=order.index)
    assert [n.kind for n in d.nodes] == ["file", "symbol", "item", "route", "repo", "link"]


def test_build_keeps_every_root_past_the_cap():
    roots = [node(f"r{i}") for i in range(5)]
    others = [node(f"o{i}", layer=1) for i in range(4)]
    d = build(sub(roots + others), 3)
    assert [n.key for n in d.nodes] == [f"r{i}" for i in range(5)]
    assert d.more == 4


def test_build_keeps_the_trace_item_past_the_cap():
    depends = [node("item:d1", "item", layer=0), node("item:d2", "item", layer=0)]
    the_item = node("item:x", "item", layer=1)
    spec = node("spec.md", "doc", layer=2)
    d = build(sub(depends + [the_item, spec], view="trace"), 1)
    assert [n.key for n in d.nodes] == ["item:d1", "item:d2", "item:x"]
    assert d.more == 1


def test_build_hard_stop_shows_n_plus():
    nodes = [node(f"n{i:02d}", layer=i // 35) for i in range(70)]
    d = build(sub(nodes, stopped=True), 60)
    assert d.more == 10 and d.more_plus is True
    assert '  more["and 10+ more"]' in mermaid(d).splitlines()
    plain = mermaid(build(sub(nodes), 60)).splitlines()
    assert '  more["and 10 more"]' in plain


def test_no_more_node_when_nothing_is_cut():
    d = build(sub([node("a"), node("b")]))
    assert d.more == 0
    assert "more[" not in mermaid(d)


def test_ids_and_edge_order_stable_under_shuffle():
    nodes = [node(f"a{i}", layer=i % 3, group="module g" if i % 2 else "") for i in range(12)]
    nodes += [node("p", "package", layer=1), node("q", "symbol", layer=2)]
    edges = [edge(f"a{i}", f"a{(i * 5 + 1) % 12}", label=("x" if i % 2 else ""), heuristic=bool(i % 3 == 0)) for i in range(12)]
    edges += [edge("p", "q"), edge("q", "p", "refs", True)]
    want = mermaid(build(sub(nodes, edges)))
    rng = random.Random(1)
    for _ in range(5):
        n2, e2 = list(nodes), list(edges)
        rng.shuffle(n2)
        rng.shuffle(e2)
        assert mermaid(build(sub(n2, e2))) == want


def test_edges_sorted_by_source_target_label():
    nodes = [node("a"), node("b"), node("c")]
    edges = [edge("c", "a"), edge("a", "c", "z"), edge("a", "c", "b"), edge("a", "b")]
    lines = mermaid(build(sub(nodes, edges))).splitlines()[6:]
    assert lines == ['  n0 --> n1', '  n0 -->|"b"| n2', '  n0 -->|"z"| n2', '  n2 --> n0']


def test_dashed_only_for_heuristic():
    nodes = [node("a"), node("b")]
    lines = mermaid(build(sub(nodes, [edge("a", "b", "x"), edge("b", "a", "y", True)]))).splitlines()
    assert '  n0 -->|"x"| n1' in lines
    assert '  n1 -.->|"y"| n0' in lines
    plain = mermaid(build(sub(nodes, [edge("a", "b", heuristic=True)]))).splitlines()
    assert "  n0 -.-> n1" in plain


def test_layout_layers_and_orders():
    nodes = [node("a"), node("b"), node("c", layer=1), node("d", layer=1), node("e", layer=2), node("f", layer=2)]
    edges = [edge("b", "c"), edge("a", "d"), edge("c", "e"), edge("d", "f")]
    d = build(sub(nodes, edges))
    assert dict(d.layout) == {"a": (0, 0), "b": (0, 1), "d": (1, 0), "c": (1, 1), "f": (2, 0), "e": (2, 1)}


def test_layout_gives_a_node_with_no_upper_neighbour_a_stable_place():
    nodes = [node("a"), node("b", layer=1), node("c", layer=1)]
    d = build(sub(nodes, [edge("a", "c")]))
    assert d.layout["b"][0] == 1 and d.layout["c"][0] == 1
    assert sorted(d.layout[k][1] for k in ("b", "c")) == [0, 1]


def test_module_group_is_a_subgraph():
    nodes = [node("a", group="module pkg"), node("b", group="module pkg"), node("c")]
    d = build(sub(nodes, [edge("a", "c")], view="module"))
    assert d.groups == (("s0", "module pkg"),)
    assert mermaid(d).splitlines()[3:] == [
        '  subgraph s0["module pkg"]',
        '    n0["file a"]',
        '    n1["file b"]',
        "  end",
        '  n2["file c"]',
        "  n0 --> n2",
    ]


def test_groups_are_numbered_in_label_order():
    nodes = [node("a", group="module z"), node("b", group="module a")]
    d = build(sub(nodes, view="module"))
    assert d.groups == (("s0", "module a"), ("s1", "module z"))
    lines = mermaid(d).splitlines()
    assert '  subgraph s0["module a"]' in lines and '  subgraph s1["module z"]' in lines
    assert as_json(d)["nodes"][0]["group"] == "s1"


def literal_diagram(target, indexed, view="module"):
    nodes = (
        DNode("file:pkg/a.py", "file", "file pkg/a.py", 0, "module pkg"),
        DNode("file:pkg/b.py", "file", "file pkg/b.py", 1, "module pkg"),
        DNode("symbol:a.f", "symbol", "symbol a.f", 1),
    )
    ids = {"file:pkg/a.py": "n0", "file:pkg/b.py": "n1", "symbol:a.f": "n2"}
    edges = (DEdge("file:pkg/a.py", "file:pkg/b.py", "imports", "imports", False),
             DEdge("symbol:a.f", "file:pkg/a.py", "references", "references", True))
    layout = {"file:pkg/a.py": (0, 0), "file:pkg/b.py": (1, 0), "symbol:a.f": (1, 1)}
    return Diagram(view, nodes, ids, (("s0", "module pkg"),), edges, layout, 2, False, indexed, target)


def test_mermaid_literal():
    d = literal_diagram("pkg/a.py", (Indexed("", "1a2b3c4d", "2026-12-02"),))
    assert mermaid(d) == (
        "%% agentflow graph diagram module pkg/a.py\n"
        "%% indexed: 1a2b3c4d 2026-12-02\n"
        "flowchart LR\n"
        '  subgraph s0["module pkg"]\n'
        '    n0["file pkg/a.py"]\n'
        '    n1["file pkg/b.py"]\n'
        "  end\n"
        '  n2["symbol a.f"]\n'
        '  more["and 2 more"]\n'
        '  n0 -->|"imports"| n1\n'
        '  n2 -.->|"references"| n0\n'
    )


def test_mermaid_header_without_a_target_has_no_trailing_space():
    d = literal_diagram("", (Indexed("", "1a2b3c4d", "2026-12-02"),), view="repos")
    assert mermaid(d).splitlines()[0] == "%% agentflow graph diagram repos"


def test_mermaid_trace_is_top_down():
    d = literal_diagram("item:x", (Indexed("", "", "date unknown"),), view="trace")
    lines = mermaid(d).splitlines()
    assert lines[1] == "%% indexed: unknown date unknown"
    assert lines[2] == "flowchart TD"


def test_mermaid_several_repositories_are_labelled_and_sorted():
    d = literal_diagram("", (Indexed("lib", "", "2026-12-01"), Indexed("app", "1a2b3c4d", "2026-12-02")), view="repos")
    assert mermaid(d).splitlines()[1] == "%% indexed: app 1a2b3c4d 2026-12-02, lib unknown 2026-12-01"


def test_mermaid_of_hostile_labels_is_inert():
    hostile = ['"]', '%%{init: {"theme":"dark"}}%%', "<img src=x onerror=alert(1)>", "`tick`", "a|b", "a\nb",
               'click n0 href "javascript:x"']
    nodes = [node(f"k{i}", layer=i % 2, label=text, group=text if i % 2 else "") for i, text in enumerate(hostile)]
    edges = [edge(f"k{i}", f"k{(i + 1) % len(hostile)}", label=text, heuristic=bool(i % 2)) for i, text in enumerate(hostile)]
    d = build(sub(nodes, edges, view="module"), 60, target="\"]\n%%{init: {}}%%\nclick n0 href")
    text = mermaid(d)
    lines = text.splitlines()
    assert len(lines) == 3 + len(nodes) + len(edges) + len(d.groups) * 2
    assert "%%{" not in text and "<" not in text and "`" not in text and "|" not in re.sub(r'\|"[^"|]*"\|', "", text)
    for line in lines:
        assert not line.strip().startswith(("click", "classDef", "style"))
        for m in re.finditer(r'\["(.*)"\]', line):
            assert '"' not in m.group(1)
        for m in re.finditer(r'\|"(.*)"\|', line):
            assert '"' not in m.group(1)
    assert lines[0].startswith("%% agentflow graph diagram module ")
    assert "\n" not in lines[0]


K6_NODE_KEYS = {"id", "key", "kind", "label", "layer", "order", "group", "current"}
K9_NODE_KEYS = {"leaves", "branches", "cut", "repo", "degree", "cluster", "seed", "attrs", "source", "uses", "why"}


def test_as_json_direction_and_node_keys():
    nodes = [node("file:a.py", layer=0), node("symbol:a.f", "symbol", 1)]
    edges = [edge("file:a.py", "symbol:a.f")]
    for direction in ("out", "in"):
        out = as_json(build(replace(sub(nodes, edges, view="flow"), direction=direction)))
        assert out["direction"] == direction
        assert all(set(n) == K6_NODE_KEYS | K9_NODE_KEYS for n in out["nodes"])
        assert all(n["repo"] == "" for n in out["nodes"])
        assert all(n["leaves"] is False and n["branches"] == 0 and n["cut"] == 0 for n in out["nodes"])
    for view in ("module", "trace", "repos"):
        out = as_json(build(sub(nodes, edges, view=view)))
        assert out["direction"] == ""
    assert K6_NODE_KEYS <= set(as_json(build(sub(nodes, edges, view="module")))["nodes"][0])
    out = as_json(build(replace(sub([replace(node("call:x", "call"), leaves=True, branches=3, cut=2)], view="flow"))))
    n = out["nodes"][0]
    assert (n["leaves"], n["branches"], n["cut"]) == (True, 3, 2)


def test_as_json_sibling_node_has_repo_and_no_key():
    here = node("r:route:a.cs#msg:x", "route", 0, label="here route")
    theirs = [replace(node(f"backend|r:{kind}:b.cs#x", kind, 1, label=f"their {kind}"), repo="backend")
              for kind in ("route", "symbol", "file")]
    out = as_json(build(sub([here, *theirs], [edge(here.key, theirs[0].key)])))
    by_label = {n["label"]: n for n in out["nodes"]}
    assert by_label[here.label]["key"] == here.key and by_label[here.label]["repo"] == ""
    for n in theirs:  # a clickable kind too: its store key means nothing in this repository's index
        assert (by_label[n.label]["key"], by_label[n.label]["repo"]) == ("", "backend")


def test_branch_and_leave_labels():
    nodes = [replace(node("symbol:a.f", "symbol", 0, label="f"), branches=3),
             replace(node("call:g", "call", 1, label="GET /x"), leaves=True),
             replace(node("symbol:b.h", "symbol", 1, label="h"), branches=1),
             replace(node("symbol:c.k", "symbol", 1, label="k"), branches=2, leaves=True)]
    edges = [edge("symbol:a.f", "call:g", heuristic=True), edge("symbol:a.f", "symbol:b.h"),
             edge("symbol:a.f", "symbol:c.k", heuristic=True)]
    d = build(sub(nodes, edges, view="flow"))
    text = mermaid(d)
    assert '["f (3 bindings)"]' in text
    assert '["GET /x (leaves)"]' in text
    assert '["h"]' in text  # one binding adds nothing
    assert '["k (2 bindings) (leaves)"]' in text
    assert text.count("-.->") == 2 and text.count(" --> ") == 1
    assert {n["label"] for n in as_json(d)["nodes"]} == {
        "f (3 bindings)", "GET /x (leaves)", "h", "k (2 bindings) (leaves)"}


def test_build_counts_sub_more():
    nodes = [node(f"file:{i}.py", layer=0) for i in range(3)]
    assert build(replace(sub(nodes, view="flow"), more=4), 10).more == 4
    assert build(replace(sub(nodes, view="flow"), more=4), 1).more == 4  # roots past the cap are kept, so no node is cut
    many = [node(f"file:{i}.py", layer=1) for i in range(5)] + [node("file:r.py", layer=0)]
    assert build(replace(sub(many, view="flow"), more=4), 2).more == 4 + 4
    assert build(sub(many, view="flow"), 2).more == 4


def test_as_json_shape():
    long_key = "file:" + "x" * 600
    nodes = [node("file:a.py", layer=0, group="module pkg", current=True), node("symbol:a.f", "symbol", 1),
             node("repo:app", "repo", 1), node("link:lib:b.py:k", "link", 1), node("http:GET:/u", "route", 1),
             node("item:x", "item", 1), node("doc.md", "doc", 1), node("pkg", "package", 1),
             node("run:r1", "run", 2), node(long_key, "file", 2, label="file long"), node("zz", "file", 9)]
    edges = [edge("file:a.py", "symbol:a.f", "imports"), edge("symbol:a.f", "run:r1", "", True),
             edge("zz", "file:a.py")]
    d = build(sub(nodes, edges, view="module", indexed=[Indexed("", "1a2b3c4d", "2026-12-02")]), 10)
    out = as_json(d)
    assert list(out) == ["view", "direction", "indexed", "nodes", "groups", "edges", "more", "more_plus", "mermaid",
                         "clusters", "tests", "tests_total", "note"]
    assert out["note"] == ""
    assert out["view"] == "module"
    assert out["indexed"] == [{"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-02"}]
    assert out["more"] == 1 and out["more_plus"] is False
    assert out["mermaid"] == mermaid(d)
    assert out["groups"] == [{"id": "s0", "label": "module pkg"}]
    assert len(out["nodes"]) == 10
    assert all(set(n) == K6_NODE_KEYS | K9_NODE_KEYS for n in out["nodes"])
    assert [n["id"] for n in out["nodes"]] == [f"n{i}" for i in range(10)]
    by_label = {n["label"]: n for n in out["nodes"]}
    assert by_label["file file:a.py"]["key"] == "file:a.py"
    assert by_label["file file:a.py"]["group"] == "s0" and by_label["file file:a.py"]["current"] is True
    assert by_label["symbol symbol:a.f"]["key"] == "symbol:a.f"
    for label in ("repo repo:app", "link link:lib:b.py:k", "run run:r1"):
        assert by_label[label]["key"] == ""
    assert by_label["file long"]["key"] == ""
    assert by_label["route http:GET:/u"]["key"] == "http:GET:/u"
    assert by_label["item item:x"]["key"] == "item:x"
    assert by_label["doc doc.md"]["key"] == "doc.md" and by_label["package pkg"]["key"] == "pkg"
    assert not any(n["id"] == "more" for n in out["nodes"])
    first = by_label["file file:a.py"]
    assert (first["layer"], first["order"]) == (0, 0)
    assert out["edges"] == [
        {"src": "n0", "dst": "n1", "label": "imports", "dashed": False, "kind": "imports", "count": 1,
         "grains": {}, "cycle": False, "proposed": False},
        {"src": "n1", "dst": "n9", "label": "", "dashed": True, "kind": "imports", "count": 1,
         "grains": {}, "cycle": False, "proposed": False}]


def test_degree_is_the_summed_count():
    d = build(sub([node("a"), node("b"), node("c")], [edge("a", "b", count=3), edge("b", "c")]))
    assert dict(d.degree) == {"a": 3, "b": 4, "c": 1}
    assert as_json(d)["nodes"][0]["degree"] == 3
    assert dict(build(sub([node("a")])).degree) == {"a": 0}


def test_dir_clusters_cut_at_two_segments_and_drop_singletons():
    nodes = [node("a", path="x/y/z/a.py"), node("b", path="x/y/b.py"), node("c", path="q/c.py"), node("r", kind="repo")]
    d = build(sub(nodes, view="module"))
    assert d.clusters == (("c0", "x/y", 0),)
    assert d.cluster == {"a": "c0", "b": "c0"}  # c alone in q is not listed; r has no path, so no cluster


def test_a_root_level_file_clusters_under_dot_and_clusters_are_numbered_by_size():
    nodes = [node("a", path="a.py"), node("b", path="b.py"), node("c", path="p/q/c.py"), node("d", path="p/q/d.py"),
             node("e", path="p/q/e.py")]
    d = build(sub(nodes, view="module"))
    assert d.clusters == (("c0", "p/q", 0), ("c1", ".", 0))
    assert d.cluster == {"a": "c1", "b": "c1", "c": "c0", "d": "c0", "e": "c0"}


def test_at_most_clusters_max_clusters_are_listed():
    nodes = [node(f"{i}{j}", path=f"d{i:02d}/f{j}.py") for i in range(30) for j in range(2)]
    d = build(sub(nodes, view="module"), 100)
    assert len(d.clusters) == 24 and len(d.cluster) == 48
    assert [c[0] for c in d.clusters] == [f"c{i}" for i in range(24)]


def test_links_clusters_are_stable_under_reorder():
    nodes = [node(k) for k in "abcdef"]
    edges = [edge("a", "b"), edge("b", "c"), edge("c", "a"), edge("d", "e"), edge("e", "f"), edge("f", "d")]
    one = build(sub(nodes, edges, view="module"), cluster="links")
    two = build(sub(list(reversed(nodes)), list(reversed(edges)), view="module"), cluster="links")
    assert one.clusters == two.clusters and one.cluster == two.cluster and len(one.clusters) == 2
    assert sorted(one.cluster) == list("abcdef")
    assert one.cluster["a"] == one.cluster["b"] == one.cluster["c"] != one.cluster["d"] == one.cluster["e"]


def test_links_cluster_label_is_that_of_the_highest_degree_node():
    nodes = [node("a", label="alpha"), node("b", label="bravo"), node("c", label="charlie")]
    edges = [edge("a", "b", count=5), edge("b", "c")]
    d = build(sub(nodes, edges, view="module"), cluster="links")
    assert len(d.clusters) == 1 and d.clusters[0][1] == "bravo"


def test_cycles_mark_imports_not_references():
    nodes = [node(k) for k in "abcxyz"]
    edges = [edge("a", "b"), edge("b", "c"), edge("c", "a"),
             edge("x", "y", kind="references"), edge("y", "z", kind="references"), edge("z", "x", kind="references")]
    d = build(sub(nodes, edges, view="module"))
    assert d.cycles == {("a", "b"), ("b", "c"), ("c", "a")}
    marked = {(e["src"], e["dst"]) for e in as_json(d)["edges"] if e["cycle"]}
    assert len(marked) == 3
    assert all(not e["cycle"] for e in as_json(d)["edges"] if e["kind"] == "references")


def test_a_chain_is_no_cycle_and_a_long_chain_does_not_recurse():
    nodes = [node(f"n{i:05d}") for i in range(3000)]
    edges = [edge(f"n{i:05d}", f"n{i + 1:05d}") for i in range(2999)]
    assert build(sub(nodes, edges, view="module"), 3000).cycles == frozenset()
    closed = edges + [edge("n02999", "n00000")]
    assert len(build(sub(nodes, closed, view="module"), 3000).cycles) == 3000


def test_a_references_edge_inside_an_imports_cycle_is_not_marked():
    nodes = [node("a"), node("b")]
    edges = [edge("a", "b"), edge("b", "a"), edge("a", "b", kind="references", heuristic=True)]
    body = as_json(build(sub(nodes, edges, view="module")))
    assert sorted((e["kind"], e["cycle"]) for e in body["edges"]) == [("imports", True), ("imports", True),
                                                                      ("references", False)]


def test_seed_is_stable_and_unmoved_by_an_unrelated_node():
    nodes = [node("a", path="p/a.py"), node("b", path="p/b.py")]
    first = build(sub(nodes, view="module")).seed
    again = build(sub(nodes + [node("r", kind="repo")], view="module")).seed  # no path: joins no cluster
    assert first == build(sub(nodes, view="module")).seed
    assert first["a"] == again["a"] and all(isinstance(v, int) for xy in first.values() for v in xy)
    assert set(first) == {"a", "b"} and first["a"] != first["b"]
    assert set(again) == {"a", "b", "r"}


def test_seed_of_a_clusterless_node_is_within_the_spread_of_the_centre():
    d = build(sub([node("a"), node("b"), node("c")], view="module"))
    assert all(x * x + y * y <= (12 * 17**0.5 + 1.5) ** 2 for x, y in d.seed.values())


def test_unknown_cluster_raises():
    with pytest.raises(ValueError, match="cluster must be one of dir, links"):
        build(sub([node("a")]), cluster="x")


def test_as_json_additive_keys_on_every_view():
    for view in VIEWS:
        body = as_json(build(sub([node("a"), node("b")], [edge("a", "b")], view=view)))
        assert body["clusters"] == [] or all(set(c) == {"id", "label", "more"} for c in body["clusters"])
        assert body["tests"] == [] and body["tests_total"] == 0
        assert {"degree", "cluster", "seed", "attrs"} <= set(body["nodes"][0])
        assert body["edges"][0] == {"src": "n0", "dst": "n1", "label": "", "dashed": False,
                                    "kind": "imports", "count": 1, "grains": {}, "cycle": False, "proposed": False}


def test_as_json_edge_grains_only_known_names_and_positive_ints():
    one = DEdge("a", "b", "link", "x", False, count=405,
                grains=(("bogus", 3), ("http", 0), ("module", 400), ("package", True), ("proto", 2)))
    body = as_json(build(sub([node("a"), node("b")], [one], view="repos")))
    (edge_json,) = body["edges"]
    assert edge_json["grains"] == {"module": 400, "proto": 2}
    assert list(edge_json) == ["src", "dst", "label", "dashed", "kind", "count", "grains", "cycle", "proposed"]


def test_as_json_grains_empty_outside_repos():
    nodes = [node("a"), node("b")]
    body = as_json(build(sub(nodes, [edge("a", "b")], view="module")))
    assert [e["grains"] for e in body["edges"]] == [{}]


def test_repos_label_cut_at_80_while_grains_exact():
    grains = tuple((g, 10000 + i) for i, g in enumerate(("grpc", "http", "message", "module", "package", "proto")))
    label = ", ".join(f"{g} x{n}" for g, n in grains)
    assert len(label) > 80
    one = DEdge("a", "b", "link", label, False, count=sum(n for _, n in grains), grains=grains)
    (edge_json,) = as_json(build(sub([node("a"), node("b")], [one], view="repos")))["edges"]
    assert len(edge_json["label"]) <= 80
    assert edge_json["grains"] == dict(grains) and len(edge_json["grains"]) == 6


def test_repo_attrs_role_is_cleaned_string():
    d = build(sub([node("repo:a", kind="repo")], view="repos"))

    def role(value):
        return as_json(d, {"repo:a": {"role": value}})["nodes"][0]["attrs"]["role"]

    assert REPO_ATTRS[-1] == "role"
    assert role("service") == "service" and role(7) == ""
    assert as_json(d, {"repo:a": {}})["nodes"][0]["attrs"]["role"] == ""
    assert len(role("x" * 200)) == 80


def test_as_json_dashed_is_heuristic_or_proposed():
    nodes = [node("a"), node("b")]
    one = DEdge("a", "b", "imports", "", False, True)
    body = as_json(build(sub(nodes, [one])))
    assert body["edges"][0]["dashed"] is True and body["edges"][0]["proposed"] is True


def test_as_json_tests_and_clusters_come_from_the_walk():
    nodes = [node("a", path="x/a.py"), node("b", path="x/b.py")]
    walk = replace(sub(nodes, view="flow"), tests=("t/test_a.py:3",), tests_total=7)
    body = as_json(build(walk))
    assert body["tests"] == ["t/test_a.py:3"] and body["tests_total"] == 7
    assert body["clusters"] == [{"id": "c0", "label": "x", "more": 0}]
    assert [n["cluster"] for n in body["nodes"]] == ["c0", "c0"]


def test_as_json_attrs_are_flat_and_fixed_per_kind():
    repo = node("repo:r1", kind="repo")
    d = build(sub([repo, node("link:p:a.py:k", kind="link")], view="repos"))
    body = as_json(d, {"repo:r1": {"id": "r1", "files": 3, "language": "<b>" + "x" * 200, "evil": {"a": 1}}})
    attrs = {n["kind"]: n["attrs"] for n in body["nodes"]}
    assert list(attrs["repo"]) == list(REPO_ATTRS) and attrs["repo"]["files"] == 3 and attrs["repo"]["routes"] == 0
    assert attrs["repo"]["has_pack"] is False and len(attrs["repo"]["language"]) <= 80 and "<" not in attrs["repo"]["language"]
    assert attrs["repo"]["id"] == "r1" and "evil" not in attrs["repo"]
    assert list(attrs["link"]) == list(LINK_ATTRS)
    assert as_json(build(sub([node("a")])))["nodes"][0]["attrs"] == {}


def test_as_json_attrs_of_the_wrong_type_fall_back_to_the_default():
    d = build(sub([node("repo:r1", kind="repo")], view="repos"))
    given = {"id": 5, "files": True, "routes": "9", "language": ["x"], "has_pack": 1, "commit": "abc",
             "links_http": 4, "indexed_on": "2026-12-05"}
    got = as_json(d, {"repo:r1": given})["nodes"][0]["attrs"]
    assert (got["id"], got["files"], got["routes"], got["language"], got["has_pack"]) == ("", 0, 0, "", False)
    assert (got["commit"], got["links_http"], got["indexed_on"]) == ("abc", 4, "2026-12-05")
    assert as_json(d, {"repo:r1": {"has_pack": True}})["nodes"][0]["attrs"]["has_pack"] is True
    link = build(sub([node("link:p:a.py:k", kind="link")], view="repos"))
    attrs = as_json(link, {"link:p:a.py:k": {"line": 12, "rows": 2, "grain": "http", "key": "k"}})["nodes"][0]["attrs"]
    assert (attrs["line"], attrs["rows"], attrs["grain"], attrs["key"]) == (12, 2, "http", "k")


def test_k6_keys_and_mermaid_unchanged_by_the_new_fields():
    d = literal_diagram("pkg/a.py", (Indexed("", "1a2b3c4d", "2026-12-05"),))
    body = as_json(d)
    assert mermaid(d) == body["mermaid"]
    assert body["view"] == "module" and body["direction"] == ""
    assert body["indexed"] == [{"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-05"}]
    assert body["groups"] == [{"id": "s0", "label": "module pkg"}]
    assert (body["more"], body["more_plus"]) == (2, False)
    assert body["mermaid"] == (
        "%% agentflow graph diagram module pkg/a.py\n%% indexed: 1a2b3c4d 2026-12-05\nflowchart LR\n"
        '  subgraph s0["module pkg"]\n    n0["file pkg/a.py"]\n    n1["file pkg/b.py"]\n  end\n'
        '  n2["symbol a.f"]\n  more["and 2 more"]\n  n0 -->|"imports"| n1\n  n2 -.->|"references"| n0\n')
    want = [
        {"branches": 0, "current": False, "cut": 0, "group": "s0", "id": "n0", "key": "file:pkg/a.py", "kind": "file",
         "label": "file pkg/a.py", "layer": 0, "leaves": False, "order": 0},
        {"branches": 0, "current": False, "cut": 0, "group": "s0", "id": "n1", "key": "file:pkg/b.py", "kind": "file",
         "label": "file pkg/b.py", "layer": 1, "leaves": False, "order": 0},
        {"branches": 0, "current": False, "cut": 0, "group": "", "id": "n2", "key": "symbol:a.f", "kind": "symbol",
         "label": "symbol a.f", "layer": 1, "leaves": False, "order": 1},
    ]
    old = set(want[0])
    assert [{k: v for k, v in n.items() if k in old} for n in body["nodes"]] == want
    assert [(e["src"], e["dst"], e["label"], e["dashed"]) for e in body["edges"]] == [
        ("n0", "n1", "imports", False), ("n2", "n0", "references", True)]


def test_source_and_why_on_every_node_and_dir_attrs():
    body = as_json(build(sub([node("a"), DNode("dir:s", "dir", "s", path="s")], view="module",
                             attrs={"dir:s": {"path": "s/", "files": 2, "dirs": 0}})))
    assert all(n["source"] == "" and n["why"] == [] for n in body["nodes"])
    assert {n["kind"]: n["attrs"] for n in body["nodes"]}["dir"] == {"path": "s/", "files": 2, "dirs": 0}
    assert {n["kind"]: n["key"] for n in body["nodes"]}["dir"] == ""
    assert DIR_ATTRS == ("path", "files", "dirs")


def test_source_and_why_are_read_from_the_walk_node():
    why = (Why("specifies", "docs/a.md:3"), Why("decision", "decision:x"))
    walked = DNode("symbol:a.f", "symbol", "symbol a.f", source="http:GET:/a", why=why)
    body = as_json(build(sub([walked], view="flow")))
    assert body["nodes"][0]["source"] == "http:GET:/a"
    assert body["nodes"][0]["why"] == [{"kind": "specifies", "ref": "docs/a.md:3"},
                                       {"kind": "decision", "ref": "decision:x"}]


def test_a_dir_attrs_path_is_cleaned_to_the_card_path_limit_not_80():
    long = "d/" * 60 + "<x>"  # 123 characters: past 80, within the card's limit
    body = as_json(build(sub([DNode("dir:d", "dir", "d", path="d")], view="module",
                             attrs={"dir:d": {"path": long, "files": 1, "dirs": 0}})))
    assert body["nodes"][0]["attrs"]["path"] == "d/" * 60 + "_x_"
    over = as_json(build(sub([DNode("dir:d", "dir", "d", path="d")], view="module",
                             attrs={"dir:d": {"path": "p" * 300, "files": 1, "dirs": 0}})))
    assert over["nodes"][0]["attrs"]["path"] == "p" * 197 + "..."


def test_the_attrs_argument_wins_over_the_diagrams_own():
    d = build(sub([DNode("dir:s", "dir", "s", path="s")], view="module",
                  attrs={"dir:s": {"path": "s/", "files": 2, "dirs": 0}}))
    body = as_json(d, {"dir:s": {"path": "t/", "files": 9, "dirs": 1}})
    assert body["nodes"][0]["attrs"] == {"path": "t/", "files": 9, "dirs": 1}


KEPT = [node("a", path="p0/q/a.py"), node("b", path="p0/q/b.py"), node("c", path="p1/q/c.py"),
        node("d", path="p1/q/d.py")]


def test_cluster_more_sums_to_at_most_more():
    d = build(sub(KEPT, view="module", more=7, dropped=(("p0/q", 3), ("p9/q", 4))), cluster="dir")
    body = as_json(d)
    assert sum(c["more"] for c in body["clusters"]) <= body["more"] == 7
    by = {c["label"]: c["more"] for c in body["clusters"]}
    assert by == {"p0/q": 3, "p1/q": 0, "p9/q": 4}
    assert body["clusters"][-1] == {"id": body["clusters"][-1]["id"], "label": "p9/q", "more": 4}
    assert [n["cluster"] for n in body["nodes"]] == ["c0", "c0", "c1", "c1"]  # an all-cut label has no member
    links = as_json(build(sub(KEPT, view="module", more=7, dropped=(("p0/q", 3),)), cluster="links"))
    assert all(c["more"] == 0 for c in links["clusters"]) and links["more"] == 7


def test_all_cut_labels_are_ordered_by_count_then_label_and_bounded():
    from agentflow.graph_diagram import CLUSTERS_MAX

    gone = tuple((f"z{i:02d}/q", 1 + (i == 5)) for i in range(CLUSTERS_MAX + 6))
    body = as_json(build(sub(KEPT, view="module", more=99, dropped=gone), cluster="dir"))
    assert len(body["clusters"]) == CLUSTERS_MAX
    extras = [c["label"] for c in body["clusters"][2:]]
    assert extras == ["z05/q"] + [f"z{i:02d}/q" for i in range(CLUSTERS_MAX + 6) if i != 5][: CLUSTERS_MAX - 3]
    assert body["clusters"][2]["more"] == 2


def test_dropped_does_not_move_the_seeds():
    plain = build(sub(KEPT, view="module"), cluster="dir")
    with_cut = build(sub(KEPT, view="module", more=3, dropped=(("zz/q", 3),)), cluster="dir")
    assert plain.seed == with_cut.seed


def test_k9v_answers_are_unchanged_but_for_source_and_why():
    nodes = [node("file:pkg/a.py", path="pkg/a.py", layer=0), node("file:pkg/b.py", path="pkg/b.py", layer=1),
             node("symbol:a.f", "symbol", 1)]
    edges = [edge("file:pkg/a.py", "file:pkg/b.py", "imports"), edge("symbol:a.f", "file:pkg/a.py", "references", True)]
    body = as_json(build(sub(nodes, edges, view="module")))
    assert [{k: v for k, v in n.items() if k not in ("source", "why")} | {"source": "", "why": []}
            for n in body["nodes"]] == body["nodes"]
    assert body["clusters"] == [{"id": "c0", "label": "pkg", "more": 0}]
    assert body["more"] == 0


# --- proposed edges of the repos view (K9d-topology, Task 10) ---


def _linkset(proposals=(), rows=(), ids=("web", "gw", "bff"), labels=None):
    from agentflow import graph_links, graph_topology

    labels = labels or {}
    repos = {rid: graph_links.RepoRow(rid, labels.get(rid, rid), "a" * 40, "2026-12-05T00:00:00Z", "d") for rid in ids}
    return graph_links.LinkSet(repos, {}, tuple(rows), graph_topology.Proposals(tuple(proposals), 0, (), 0))


def _http_row(consumer, provider):
    from agentflow.graph_link import Row

    return Row(provider, f"{provider}/openapi.yaml", f"{provider}/openapi.yaml", "http:GET:/orders", "http", consumer,
               f"{consumer}/api.ts", 3, "heuristic")


def _prop(consumer, provider, evidence=None, more=0):
    from agentflow import graph_topology

    lines = evidence or (graph_topology.Evidence("name", "bff", "gw", "envoy.yaml", 12),)
    return graph_topology.Proposal(graph_topology.proposal_id(consumer, provider), consumer, provider, tuple(lines), more)


def test_a_proposed_edge_sends_its_proposal_and_a_declared_one_none():
    from agentflow import graph_walk

    links = _linkset(rows=[_http_row("web", "gw")], proposals=[_prop("gw", "bff")])
    reply = as_json(build(graph_walk.repos(links, frozenset())))
    proposed = [e for e in reply["edges"] if e["proposed"]]
    assert len(proposed) == 1 and proposed[0]["dashed"] is True and proposed[0]["label"] == "proposed"
    got = proposed[0]["proposal"]
    assert got["command"] == f"agentflow graph links confirm {got['n']}" and got["n"] == _prop("gw", "bff").n
    assert set(got) == {"n", "line", "evidence", "evidence_more", "command"}
    assert got["line"] == "gw -> bff" and got["evidence_more"] == 0
    assert got["evidence"] == [{"kind": "name", "ref": "bff", "repo": "gw", "path": "envoy.yaml", "line": 12}]
    assert {e["label"] for e in reply["edges"] if not e["proposed"]} == {"http x1"}
    assert all("proposal" not in e for e in reply["edges"] if not e["proposed"])


def test_a_proposed_edge_is_drawn_beside_a_declared_edge_of_another_pair_only():
    from agentflow import graph_walk

    links = _linkset(rows=[_http_row("web", "gw")], proposals=[_prop("gw", "bff")])
    sub = graph_walk.repos(links, {("web", "gw")})
    assert {(e.src, e.dst, e.proposed) for e in sub.edges} == {("repo:web", "repo:gw", False),
                                                                 ("repo:gw", "repo:bff", True)}
    assert all(e.proposal is None for e in sub.edges if not e.proposed)
    assert next(e for e in sub.edges if e.proposed).proposal == _prop("gw", "bff")


def test_a_declared_proposal_is_not_drawn():
    from agentflow import graph_walk

    links = _linkset(proposals=[_prop("gw", "bff")])
    assert [e for e in graph_walk.repos(links, {("gw", "bff")}).edges if e.proposed] == []
    assert len([e for e in graph_walk.repos(links, frozenset()).edges if e.proposed]) == 1


def test_a_proposal_naming_a_shared_label_is_not_drawn():
    from agentflow import graph_walk

    shared = _linkset(proposals=[_prop("gw", "bff")], ids=("web", "gw", "bff", "bff2"), labels={"bff2": "bff"})
    assert [e for e in graph_walk.repos(shared).edges if e.proposed] == []
    missing = _linkset(proposals=[_prop("gw", "ghost")])
    assert [e for e in graph_walk.repos(missing).edges if e.proposed] == []
    self_edge = _linkset(proposals=[_prop("gw", "gw")])
    assert [e for e in graph_walk.repos(self_edge).edges if e.proposed] == []


def test_a_proposal_cleans_every_string_and_keeps_its_evidence_more():
    from agentflow import graph_topology, graph_walk

    evil = graph_topology.Evidence("name", "<img onerror=x>", "gw", "a>b\"c.yaml", 4)
    links = _linkset(proposals=[_prop("gw", "bff", (evil,), more=3)])
    got = [e for e in as_json(build(graph_walk.repos(links)))["edges"] if e["proposed"]][0]["proposal"]
    assert got["evidence_more"] == 3
    for value in (got["evidence"][0]["ref"], got["evidence"][0]["path"]):
        assert not set("<>\"") & set(value)
    assert got["evidence"][0]["line"] == 4


def test_the_cap_keeps_a_proposed_edge_between_two_kept_repositories():
    from agentflow import graph_walk

    links = _linkset(proposals=[_prop("gw", "bff")])
    body = as_json(build(graph_walk.repos(links), 3))
    assert len([e for e in body["edges"] if e["proposed"]]) == 1


def test_mermaid_draws_a_proposed_edge_dashed_and_a_declared_one_solid():
    from agentflow import graph_walk

    exact = replace(_http_row("web", "gw"), confidence="exact")  # a heuristic row would be dashed too
    links = _linkset(rows=[exact], proposals=[_prop("gw", "bff")])
    d = build(graph_walk.repos(links, frozenset()))
    arrows = {(d.ids[e.src], d.ids[e.dst]): ("-.->" if e.proposed else "-->") for e in d.edges}
    lines = mermaid(d).splitlines()
    for e in d.edges:
        want = f"  {d.ids[e.src]} {arrows[(d.ids[e.src], d.ids[e.dst])]}|\"{e.label}\"| {d.ids[e.dst]}"
        assert want in lines, (want, lines)
    assert sum("-.->" in line for line in lines) == 1 and sum("-->" in line for line in lines) == 1


def test_a_domain_entity_carries_uses_and_its_label_stays_the_name():
    nodes = [DNode("t:1", "table", "orders", source="schema", uses=3), DNode("s:1", "state", "cart", source="state")]
    body = as_json(build(sub(nodes, [], view="domain")))
    assert {n["key"]: (n["label"], n["source"], n["uses"]) for n in body["nodes"]} == {
        "t:1": ("orders", "schema", 3), "s:1": ("cart", "state", 0)}
    assert '["orders (used in 3 places)"]' in body["mermaid"] and '["cart"]' in body["mermaid"]


def test_the_mermaid_mark_is_singular_for_one_and_cuts_a_long_name():
    one = mermaid(build(sub([DNode("t:1", "table", "orders", source="schema", uses=1)], [], view="domain")))
    assert '["orders (used in 1 place)"]' in one
    long = mermaid(build(sub([DNode("t:1", "table", "x" * 120, source="schema", uses=12)], [], view="domain")))
    quoted = next(line for line in long.splitlines() if "used in" in line).split('["', 1)[1].rsplit('"]', 1)[0]
    assert len(quoted) <= 80 and quoted.endswith(" (used in 12 places)")


def test_a_sibling_node_and_a_non_domain_node_carry_uses_zero():
    here = node("r:route:a.cs#msg:x", "route", 0, label="here route")
    theirs = replace(node("backend|r:symbol:b.cs#x", "symbol", 1, label="their symbol"), repo="backend")
    out = as_json(build(sub([here, theirs], [edge(here.key, theirs.key)])))
    assert [n["uses"] for n in out["nodes"]] == [0, 0]
    assert "used in" not in out["mermaid"]
