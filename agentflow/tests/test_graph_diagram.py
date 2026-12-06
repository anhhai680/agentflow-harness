"""The pure diagram builder (K6 §1, §3, §4, §6, §7): the cleaner, the cap, the ids, the layout and the two renderers."""
from __future__ import annotations

import random
import re
from dataclasses import replace

from agentflow.graph_diagram import MAX_NODES, MAX_NODES_LIMIT, Diagram, as_json, build, clean, mermaid
from agentflow.graph_model import NODE_KINDS
from agentflow.graph_walk import DEPTHS, HARD_STOP, VIEWS, DEdge, DNode, Indexed, Subgraph


def node(key, kind="file", layer=0, group="", current=False, label=""):
    return DNode(key, kind, label or f"{kind} {key}", layer, group, current)


def edge(src, dst, label="", heuristic=False, kind="imports"):
    return DEdge(src, dst, kind, label, heuristic)


def sub(nodes, edges=(), view="flow", indexed=(), stopped=False):
    return Subgraph(view, tuple(nodes), tuple(edges), tuple(indexed), stopped)


def test_constants_are_the_spec_ones():
    assert VIEWS == ("repos", "module", "flow", "trace")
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


def test_as_json_direction_and_node_keys():
    nodes = [node("file:a.py", layer=0), node("symbol:a.f", "symbol", 1)]
    edges = [edge("file:a.py", "symbol:a.f")]
    for direction in ("out", "in"):
        out = as_json(build(replace(sub(nodes, edges, view="flow"), direction=direction)))
        assert out["direction"] == direction
        assert all(set(n) == K6_NODE_KEYS | {"leaves", "branches", "cut", "repo"} for n in out["nodes"])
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
    assert list(out) == ["view", "direction", "indexed", "nodes", "groups", "edges", "more", "more_plus", "mermaid"]
    assert out["view"] == "module"
    assert out["indexed"] == [{"repo": "", "commit": "1a2b3c4d", "indexed_on": "2026-12-02"}]
    assert out["more"] == 1 and out["more_plus"] is False
    assert out["mermaid"] == mermaid(d)
    assert out["groups"] == [{"id": "s0", "label": "module pkg"}]
    assert len(out["nodes"]) == 10
    assert all(set(n) == K6_NODE_KEYS | {"leaves", "branches", "cut", "repo"} for n in out["nodes"])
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
    assert out["edges"] == [{"src": "n0", "dst": "n1", "label": "imports", "dashed": False},
                            {"src": "n1", "dst": "n9", "label": "", "dashed": True}]
