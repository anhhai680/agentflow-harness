"""graph_bind: the pure rules of how a name is used, and the inline handler's name."""

from __future__ import annotations

from agentflow import graph_bind, graph_http


def test_merge_how_keeps_the_strongest():
    assert graph_bind.merge_how("type", "construct") == "construct"
    assert graph_bind.merge_how("construct", "type") == "construct"
    assert graph_bind.merge_how("call", "inherit") == "inherit"
    assert graph_bind.merge_how("", "decorate") == "decorate"
    assert graph_bind.merge_how("render", "") == "render"


def test_how_rank_orders_every_how_a_ref_may_carry():
    from agentflow import graph_model as gm

    assert set(graph_bind.HOW_RANK) == set(gm.REF_HOWS)


def test_is_abstract_type():
    assert graph_bind.is_abstract_type("csharp", "public interface IClock")
    assert graph_bind.is_abstract_type("csharp", "public abstract class Repo")
    assert not graph_bind.is_abstract_type("csharp", "public class InterfaceThing : IFoo")
    assert not graph_bind.is_abstract_type("csharp", "public sealed class Repo")
    assert not graph_bind.is_abstract_type("csharp", "")
    assert not graph_bind.is_abstract_type("go", "public interface IClock")


def test_inline_handler():
    assert graph_http.inline_handler("", 12) == "$handler_12"
    assert graph_http.inline_handler("Api", 7) == "Api.$handler_7"
    assert graph_http.inline_handler("A" * 199, 7) == ""
    assert graph_http.inline_handler("A" * 150, 7) == "A" * 150 + ".$handler_7"
