"""graph_bind: the pure rules of how a name is used, and the inline handler's name."""

from __future__ import annotations

import pytest

from agentflow import graph_bind, graph_http
from agentflow.graph_model import Import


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


def test_is_abstract_type_for_typescript():
    assert graph_bind.is_abstract_type("typescript", "export interface IClock")
    assert graph_bind.is_abstract_type("tsx", "export abstract class Repo")
    assert graph_bind.is_abstract_type("typescript", "export interface IRepo<T> extends IBase")
    assert not graph_bind.is_abstract_type("typescript", "export class InterfaceThing implements IFoo")
    assert not graph_bind.is_abstract_type("typescript", "export class Repo extends abstract")
    assert not graph_bind.is_abstract_type("typescript", "export type Clock")
    assert not graph_bind.is_abstract_type("javascript", "class Repo")
    assert not graph_bind.is_abstract_type("javascript", "interface IClock")


def test_tables_are_language_keyed():
    from agentflow import graph_model as gm

    tables = (graph_bind.REGISTER, graph_bind.HANDLER_BASES, graph_bind.ENTITY_CONTAINERS, graph_bind.ENTITY_SETS)
    for table in tables:
        assert table and set(table) <= set(gm.LANGUAGES)
        for names in table.values():
            keys = names.items() if isinstance(names, dict) else [(n, "") for n in names]
            for key, value in keys:
                assert gm.ident(key) == key
                assert value == "" or gm.ident(value) == value
    assert graph_bind.HANDLER_BASES["csharp"]["IRequestHandler"] == "Handle"
    assert "AddScoped" in graph_bind.REGISTER["csharp"] and "DbContext" in graph_bind.ENTITY_CONTAINERS["csharp"]
    assert graph_bind.ENTITY_SETS["csharp"] == frozenset({"DbSet"})
    # the JavaScript rows: one per language, and every gated name is read by some table of that language
    from agentflow import graph_model as gm

    for lang in gm.JS_LANGS:
        assert graph_bind.HANDLER_BASES[lang]["ICommandHandler"] == "execute"
        assert graph_bind.HANDLER_DECORATORS[lang]["EventsHandler"] == "handle"
        assert graph_bind.ENTITY_SETS[lang] == frozenset({"Repository", "Model"})
        assert graph_bind.REGISTER_FIELDS[lang] == frozenset({"useClass", "useExisting"})
        read = set()
        for table in (graph_bind.REGISTER_DECORATORS, graph_bind.REGISTER_FIELDS, graph_bind.HANDLER_BASES,
                      graph_bind.HANDLER_DECORATORS, graph_bind.ENTITY_BASES, graph_bind.ENTITY_FACTORIES,
                      graph_bind.ENTITY_SETS):
            read |= set(table[lang])
        assert set(graph_bind.IMPORT_GATES[lang]) <= read
        for name, modules in graph_bind.IMPORT_GATES[lang].items():
            assert gm.ident(name) == name and modules and all(gm.specifier(m) == m for m in modules)
    assert "csharp" not in graph_bind.IMPORT_GATES


def _imp(module: str, name: str, alias: str | None = None):
    from agentflow import graph_model as gm

    return gm.Import(module, name, name if alias is None else alias, 0, 1)


def test_gated():
    assert graph_bind.gated("typescript", "Repository", [_imp("typeorm", "Repository")])
    assert graph_bind.gated("typescript", "Repository", [_imp("typeorm", "Repository", "Repo")])
    assert not graph_bind.gated("typescript", "Repository", [_imp("./repo", "Repository")])
    assert not graph_bind.gated("typescript", "Repository", [])
    assert not graph_bind.gated("typescript", "Repository", [_imp("typeorm", "Other")])
    assert graph_bind.gated("typescript", "model", [_imp("mongoose", "default", "mongoose")])  # `mongoose.model`
    assert graph_bind.gated("javascript", "model", [_imp("mongoose", "*", "m")])
    assert not graph_bind.gated("typescript", "model", [_imp("./mongoose", "default", "mongoose")])
    assert graph_bind.gated("typescript", "Repository", [_imp("typeorm", "*", "orm")])  # `orm.Repository`
    assert not graph_bind.gated("typescript", "Unknown", [_imp("typeorm", "Unknown")])
    assert graph_bind.gated("csharp", "DbSet", ())
    assert not graph_bind.gated("go", "DbSet", ())
    assert not graph_bind.gated("typescript", "models.Model", [_imp("django.db", "models")])  # a Python shape, in TS


@pytest.mark.parametrize("written, imports, want", [
    ("Depends", [Import("fastapi", "Depends", "Depends", 0, 1)], True),
    ("fastapi.Depends", [Import("fastapi", "", "fastapi", 0, 1)], True),
    ("models.Model", [Import("django.db", "models", "models", 0, 1)], True),
    ("Model", [Import("django.db.models", "Model", "Model", 0, 1)], True),
    ("sqlalchemy.orm.Session", [Import("sqlalchemy.orm", "", "sqlalchemy", 0, 1)], True),
    ("Depends", [Import("fastapi.params", "Depends", "Depends", 0, 1)], True),  # a submodule of a listed module
    ("Model", [Import("models", "Model", "Model", 1, 1)], False),  # relative: the project's own
    ("Model", [Import("django.db.models", "*", "", 0, 1)], False),  # a star import binds nothing
    ("Model", [], False),
    ("select", [Import("myapp.sql", "select", "select", 0, 1)], False),
    ("Thing", [Import("fastapi", "Thing", "Thing", 0, 1)], False),  # not a row
])
def test_gated_python_shapes(written, imports, want):
    assert graph_bind.gated("python", written, imports) is want


@pytest.mark.parametrize("signature, bases, imports, want", [
    ("class S(ABC)", ["ABC"], [Import("abc", "ABC", "ABC", 0, 1)], True),
    ("class S(abc.ABC)", ["abc.ABC"], [Import("abc", "", "abc", 0, 1)], True),
    ("class P(Protocol)", ["Protocol"], [Import("typing_extensions", "Protocol", "Protocol", 0, 1)], True),
    ("class S(metaclass=ABCMeta)", [], [Import("abc", "ABCMeta", "ABCMeta", 0, 1)], True),
    ("class S(metaclass=abc.ABCMeta)", [], [Import("abc", "", "abc", 0, 1)], True),
    ("class S(ABC)", ["ABC"], [], False),  # a project's own ABC
    ("class S(Base)", ["Base"], [Import("abc", "ABC", "ABC", 0, 1)], False),
    ("class S(metaclass=ABCMeta)", [], [], False),
])
def test_python_abstract(signature, bases, imports, want):
    assert graph_bind.python_abstract(signature, bases, imports) is want


def test_is_abstract_type_still_says_no_for_python():
    assert graph_bind.is_abstract_type("python", "class S(ABC)") is False


def test_inline_handler():
    assert graph_http.inline_handler("", 12) == "$handler_12"
    assert graph_http.inline_handler("Api", 7) == "Api.$handler_7"
    assert graph_http.inline_handler("A" * 199, 7) == ""
    assert graph_http.inline_handler("A" * 150, 7) == "A" * 150 + ".$handler_7"
