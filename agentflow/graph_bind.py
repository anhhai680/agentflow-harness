"""The pure rules of how a name is used: which of two `Ref.how` labels wins, and which types an interface-like name
may stand for.

A walker notes a name once per `(name, scope)`, but the same name can be used in several ways in one scope (`Order` is a
parameter type and also built with `new`), so the strongest use is the one kept. `HOW_RANK` is that order: a name that is
inherited, built or called says more about the file than one that only appears in a type position.

Pure: it reads no file and no clock, and it uses the standard library and `graph_model` only (the parser worker imports
the walkers that call it). Task 6 of the K9a-cs plan adds the binder's tables here.
"""

from __future__ import annotations

HOW_RANK = {"inherit": 6, "construct": 5, "call": 4, "render": 3, "decorate": 2, "type": 1, "": 0}  # one per REF_HOWS


def merge_how(a: str, b: str) -> str:
    """The higher-ranked of two `how` labels (`a` when they rank alike); an unknown label ranks as unsaid."""
    return b if HOW_RANK.get(b, 0) > HOW_RANK.get(a, 0) else a


def is_abstract_type(lang: str, signature: str) -> bool:
    """Whether a type definition's `signature` declares something that cannot be built itself: for C#, an `interface` or
    an `abstract` class. Any other language says no until it has a rule."""
    if lang != "csharp":
        return False
    words = signature.split("(", 1)[0].split(":", 1)[0].replace("<", " <").split()
    if "interface" in words:
        return True
    return "abstract" in words and "class" in words
