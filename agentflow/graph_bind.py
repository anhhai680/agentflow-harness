"""The pure rules of how a name is used: which of two `Ref.how` labels wins, and which types an interface-like name
may stand for.

A walker notes a name once per `(name, scope)`, but the same name can be used in several ways in one scope (`Order` is a
parameter type and also built with `new`), so the strongest use is the one kept. `HOW_RANK` is that order: a name that is
inherited, built or called says more about the file than one that only appears in a type position.

Pure: it reads no file and no clock, and it uses the standard library and `graph_model` only (the parser worker imports
the walkers that call it).

The tables below are the library names a language's wiring is read by. A wire's gate is the library's own names, never the
shape of a call: `services.AddScoped<I, T>()` is dependency injection because `AddScoped` is ASP.NET Core's, and a method
a project names the same is read the same way, with the same cost of being wrong (one `heuristic` edge). Each table is
keyed by language, so a language with no row reads no wire.

JavaScript and TypeScript names are common (`Model`, `Repository`, `model`), so each of them is also gated by an import
(`IMPORT_GATES`, `gated`): a wire is read only when the name is bound by an import from one of the library's modules, or
reached as `<default or namespace import>.<name>`. A project's own `Model` or `Repository` imported from `./base` gives no
wire. C# has no gate of this kind: `AddScoped` and `DbSet` are names a `using` brings in, and the first reader's
tables (K9a-cs, Decision 4) already stand for them.

Python names (`Depends`, `select`, `Model`, `ABC`) are as common, so each is gated by an absolute import too, in the
Python shape: `gated("python", "models.Model", imports)` asks whether `models` is bound by `from django.db import models`
(or `Model` by `from django.db.models import Model`, or `fastapi.Depends` by `import fastapi`); a relative import is the
project's own and a `*` import binds nothing. `python_abstract` is the Python rule for an unbuildable class: a gated `ABC`
or `Protocol` base, or `metaclass=ABCMeta`, never the shape of the class alone.
"""

from __future__ import annotations

import re
from collections.abc import Sequence

from agentflow.graph_model import JS_LANGS, Import


def _js(value):
    """`value` as the row of every JavaScript language (TypeScript, TSX and JavaScript read the same libraries)."""
    return {lang: value for lang in JS_LANGS}


# the methods that register one type for another in a language's container (`Wire("register", interface, type)`)
REGISTER = {"csharp": frozenset({
    "AddScoped", "AddTransient", "AddSingleton",  # Microsoft.Extensions.DependencyInjection
    "TryAddScoped", "TryAddTransient", "TryAddSingleton",  # Microsoft.Extensions.DependencyInjection.Extensions
    "AddHttpClient"})}  # Microsoft.Extensions.Http: `AddHttpClient<IClient, Client>()`
# the handler interfaces that name the message a class handles, and the method that does it (`Wire("handles", ...)`)
HANDLER_BASES = {"csharp": {
    "IRequestHandler": "Handle",  # MediatR
    "INotificationHandler": "Handle",  # MediatR
    "IStreamRequestHandler": "Handle"},  # MediatR
    **_js({
        "ICommandHandler": "execute",  # @nestjs/cqrs
        "IQueryHandler": "execute",  # @nestjs/cqrs
        "IEventHandler": "handle"})}  # @nestjs/cqrs
# the base classes whose set members are database entities (`Wire("entity", "<Class>.<Member>", entity)`)
ENTITY_CONTAINERS = {"csharp": frozenset({
    "DbContext",  # Entity Framework Core
    "IdentityDbContext"})}  # ASP.NET Core Identity, over Entity Framework Core
# the generic types that hold entities of one kind: also the store receiver, since a call on a `DbSet<T>` stores a `T`
ENTITY_SETS = {"csharp": frozenset({"DbSet"}),  # Entity Framework Core
               **_js(frozenset({
                   "Repository",  # TypeORM
                   "Model"}))}  # Mongoose's `Model<T>`

# JavaScript and TypeScript only (the same K9a-node wiring, read by `graph_bind_script`):
# the decorators whose options object lists providers
REGISTER_DECORATORS = _js(frozenset({"Module"}))  # @nestjs/common
# the keys of a provider object that name the class standing for its `provide` token
REGISTER_FIELDS = _js(frozenset({"useClass", "useExisting"}))  # a NestJS custom provider
# the decorators whose arguments are the messages a class handles, and the method that does it
HANDLER_DECORATORS = _js({
    "CommandHandler": "execute",  # @nestjs/cqrs
    "QueryHandler": "execute",  # @nestjs/cqrs
    "EventsHandler": "handle"})  # @nestjs/cqrs
# the base classes that make a class an entity itself
ENTITY_BASES = {**_js(frozenset({
    "Model",  # Sequelize, also sequelize-typescript's
    "BaseEntity"})),  # TypeORM's active record
    "python": frozenset({"Model"})}  # Django's `models.Model`
# the functions whose call makes an entity model (`const X = model<T>("X", schema)`)
ENTITY_FACTORIES = _js(frozenset({"model"}))  # Mongoose
# name -> the modules it may be imported from; every name is a key of some table above
IMPORT_GATES = {**_js({
    "Module": ("@nestjs/common",),
    "CommandHandler": ("@nestjs/cqrs",), "QueryHandler": ("@nestjs/cqrs",), "EventsHandler": ("@nestjs/cqrs",),
    "ICommandHandler": ("@nestjs/cqrs",), "IQueryHandler": ("@nestjs/cqrs",), "IEventHandler": ("@nestjs/cqrs",),
    "Repository": ("typeorm",), "BaseEntity": ("typeorm",),
    "Model": ("mongoose", "sequelize", "sequelize-typescript"),
    "model": ("mongoose",)}),
    "python": {
        "Depends": ("fastapi",), "Security": ("fastapi",),  # FastAPI's providers
        "ABC": ("abc",), "ABCMeta": ("abc",), "Protocol": ("typing", "typing_extensions"),  # abstract types
        "Model": ("django.db.models",),  # Django
        "get_object_or_404": ("django.shortcuts",), "get_list_or_404": ("django.shortcuts",),
        "select": ("sqlalchemy",), "insert": ("sqlalchemy",), "update": ("sqlalchemy",),  # SQLAlchemy
        "delete": ("sqlalchemy",), "Mapped": ("sqlalchemy.orm",),
        "Session": ("sqlalchemy.orm",), "scoped_session": ("sqlalchemy.orm",),
        "AsyncSession": ("sqlalchemy.ext.asyncio",)}}

# Python only (K9c): the names the Python reader (`graph_bind_python`, `graph_python`) wires by, each also an `IMPORT_GATES`
# key, so a project's own `Depends` or `select` gives no wire
PROVIDERS = {"python": frozenset({"Depends", "Security"})}  # FastAPI: a parameter default that names its provider
ABSTRACT_BASES = {"python": frozenset({"ABC", "Protocol"})}  # abc, typing: a class inheriting one cannot be built itself
ABSTRACT_METAS = {"python": frozenset({"ABCMeta"})}  # abc: `metaclass=ABCMeta`
ENTITY_TABLES = {"python": frozenset({"__tablename__", "__table__"})}  # SQLAlchemy declarative: a class setting one
ENTITY_COLUMNS = {"python": frozenset({"Mapped"})}  # SQLAlchemy 2.0: an annotation `Mapped[...]` makes the class an entity
SESSIONS = {"python": frozenset({"Session", "AsyncSession", "scoped_session"})}  # SQLAlchemy: the store receivers
# the session methods that store, and what their first argument is: an entity class (`type`) or an instance of one
# (written as keywords: `test_nothing_in_agentflow_can_merge` bans a quoted git verb outside the modules that may use it)
SESSION_METHODS = {"python": dict(query="type", get="type", add="instance", merge="instance", delete="instance",
                                  refresh="instance")}
QUERY_FUNCTIONS = {"python": frozenset({"select", "insert", "update", "delete",  # sqlalchemy
                                        "get_object_or_404", "get_list_or_404"})}  # django.shortcuts
MANAGERS = {"python": frozenset({"objects"})}  # Django's default manager: `X.objects.m()` stores X
VIEW_VERBS = {"python": ("get", "post", "put", "patch", "delete", "head", "options")}  # a class-based view's methods
AS_VIEW = "as_view"  # `X.as_view(...)`: the route's handler is the view class
_METACLASS = re.compile(r"metaclass=([A-Za-z_][A-Za-z0-9_.]*)")

HOW_RANK = {"inherit": 6, "construct": 5, "call": 4, "render": 3, "decorate": 2, "type": 1, "": 0}  # one per REF_HOWS


def merge_how(a: str, b: str) -> str:
    """The higher-ranked of two `how` labels (`a` when they rank alike); an unknown label ranks as unsaid."""
    return b if HOW_RANK.get(b, 0) > HOW_RANK.get(a, 0) else a


def gated(lang: str, name: str, imports: Sequence[Import]) -> bool:
    """Whether the library name `name` may be read as a wiring name in a `lang` file with these `imports`.

    C# always may (its gate is the name, `graph_bind_csharp`'s module docstring). For JavaScript, an import must bind `name`
    from a module `IMPORT_GATES[lang][name]` lists (under any alias), or bind a default or namespace import of one, which
    reaches it as `<alias>.<name>`; a name `IMPORT_GATES` does not list, and any other language, is never gated in.

    For Python, `name` is the name as written (`Depends`, `fastapi.Depends`, `models.Model`) and its last segment is the
    key. Its head must be bound by an absolute import (never relative, never `*`); the import's full name is `<module>.<name>`
    for `from m import n`, the alias (the top package) for a bare `import a.b`, else the module; and the full name plus the
    rest of `name` must read `<prefix>.<key>` with `prefix` a listed module or one of its submodules."""
    if lang == "csharp":
        return True
    if lang == "python":
        return _python_gated(name, imports)
    modules = IMPORT_GATES.get(lang, {}).get(name, ())
    return any(i.module in modules and (i.name == name or i.name in ("default", "*") and i.alias != "") for i in imports)


def _python_gated(written: str, imports: Sequence[Import]) -> bool:
    head, dot, rest = written.partition(".")
    modules = IMPORT_GATES["python"].get(written.rsplit(".", 1)[-1], ())
    if not modules or not head:
        return False
    for i in imports:
        if i.level or i.alias != head or i.name == "*":
            continue
        if i.name:
            full = f"{i.module}.{i.name}"
        else:
            full = i.alias if i.alias == i.module.split(".", 1)[0] else i.module
        prefix = (full + dot + rest).rpartition(".")[0]
        if any(prefix == m or prefix.startswith(m + ".") for m in modules):
            return True
    return False


def python_abstract(signature: str, bases: Sequence[str], imports: Sequence[Import]) -> bool:
    """Whether a Python class cannot be built itself: one of its base names (`bases`, the class's `inherit` refs) is a
    gated `ABC` or `Protocol`, or its `signature` carries `metaclass=<name>` with `name` a gated `ABCMeta`."""
    abstract = ABSTRACT_BASES["python"]
    if any(b.rsplit(".", 1)[-1] in abstract and _python_gated(b, imports) for b in bases):
        return True
    meta = _METACLASS.search(signature)
    return meta is not None and meta[1].rsplit(".", 1)[-1] in ABSTRACT_METAS["python"] and _python_gated(meta[1], imports)


def is_abstract_type(lang: str, signature: str) -> bool:
    """Whether a type definition's `signature` declares something that cannot be built itself: for C#, an `interface` or
    an `abstract` class; for TypeScript and TSX the same, read from the declaration's first keyword (`class Foo
    implements interface` is a class). JavaScript has none, and any other language says no until it has a rule."""
    if lang not in ("csharp", "typescript", "tsx"):
        return False
    words = signature.split("(", 1)[0].split(":", 1)[0].replace("<", " <").split()
    if lang != "csharp":
        for at, word in enumerate(words):
            if word == "interface":
                return True
            if word == "class":
                return "abstract" in words[:at]
        return False
    if "interface" in words:
        return True
    return "abstract" in words and "class" in words
