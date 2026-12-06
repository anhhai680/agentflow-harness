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
"""

from __future__ import annotations

# the methods that register one type for another in a language's container (`Wire("register", interface, type)`)
REGISTER = {"csharp": frozenset({
    "AddScoped", "AddTransient", "AddSingleton",  # Microsoft.Extensions.DependencyInjection
    "TryAddScoped", "TryAddTransient", "TryAddSingleton",  # Microsoft.Extensions.DependencyInjection.Extensions
    "AddHttpClient"})}  # Microsoft.Extensions.Http: `AddHttpClient<IClient, Client>()`
# the handler interfaces that name the message a class handles, and the method that does it (`Wire("handles", ...)`)
HANDLER_BASES = {"csharp": {
    "IRequestHandler": "Handle",  # MediatR
    "INotificationHandler": "Handle",  # MediatR
    "IStreamRequestHandler": "Handle"}}  # MediatR
# the base classes whose set members are database entities (`Wire("entity", "<Class>.<Member>", entity)`)
ENTITY_CONTAINERS = {"csharp": frozenset({
    "DbContext",  # Entity Framework Core
    "IdentityDbContext"})}  # ASP.NET Core Identity, over Entity Framework Core
# the generic types that hold entities of one kind: also the store receiver, since a call on a `DbSet<T>` stores a `T`
ENTITY_SETS = {"csharp": frozenset({"DbSet"})}  # Entity Framework Core

HOW_RANK = {"inherit": 6, "construct": 5, "call": 4, "render": 3, "decorate": 2, "type": 1, "": 0}  # one per REF_HOWS


def merge_how(a: str, b: str) -> str:
    """The higher-ranked of two `how` labels (`a` when they rank alike); an unknown label ranks as unsaid."""
    return b if HOW_RANK.get(b, 0) > HOW_RANK.get(a, 0) else a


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
