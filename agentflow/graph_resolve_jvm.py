"""Java and C# resolution for the knowledge graph: namespace and type keys, the lookup order and the K9a code edges.

Java and C# (`NAMESPACE_LANGS`) resolve by namespace and type, not by path. A file provides `ns:<lang>:<package>` and
`type:<lang>:<package>.<Type>` for each type it defines (nested ones too), and wants the `type:` key of each named import,
the `ns:` key of each namespace import and of its own namespace (C#: and of each one enclosing it), so a change in a
namespace re-resolves the files that import it or live in it. A reference head the file does not define is looked up,
the first rule that applies deciding: an explicit single-type, alias or named static import that binds the head (it
shadows the rest even when it names no file of this repository); then the file's own namespace (C#: and each enclosing
one), the nearest that declares the head deciding even when more than `MAX_SAME_NAME` files do (then no edge); then the
namespace imports (`*`, `using`, a static `*`), of which only those some other file declares are looked in. An explicit
import gives an `imports` edge to each file it names, used or not; a namespace import gives one only to the files a
reference reached through it; the own namespace gives `references` edges and no `imports` edge. Up to `MAX_SAME_NAME`
files that define one name (a C# `partial` type) each get the edge; more give none. A test file gets a `tests` edge to
every non-test file it imports or references.

The references of one Java, C# or Go file make at most `MAX_LOOKUPS` distinct provider lookups (each import's own
lookups come first and are not counted): past it the rest of that file's references are not resolved, and the edges
already made stay. There is no notes channel here, so the cut is silent.
Code edges (K9a). `TypeScope` is the lookup order above, lifted out of the references pass: the type names one Java, C# or
Razor file can see, each lookup charged to the file's `MAX_LOOKUPS`. Five edge kinds are made on top of it (`handled_by` is described in `graph_resolve_routes`), each `exact`
for one target and `heuristic` for each of several (more than `MAX_SAME_NAME` makes none) unless a rule below says
otherwise, and a coarse file's stay `heuristic`:

- `inherits`, class to class, for each ref whose `how` is `inherit`.
- `calls`, symbol to symbol, in C# (TypeScript and JavaScript are in `graph_resolve_script`), for each ref whose `how` is `call` or `construct`. A `construct` is the class.
  `this.m` and a bare `m` look `<Type>.m` up in the file's own definitions, then in the other files that declare the type (a
  `partial`, through its `type:` key), then in its supertypes breadth-first, at most `INHERIT_DEPTH` levels and no type
  twice; `base.m` starts at the supertypes. `x.m`, `this.x.m` and `x.y.m` take `x` from a `Bind`, the nearest owner first
  (the scope, the definitions around it, its type, then the type's partial files and supertypes, so a base class's field
  is a receiver), resolve its type with `TypeScope` and look `m` up in that type and its supertypes, a `y` being a bind of the
  type before it. `T.m` with an upper-case `T` is the target the references pass reaches when its name is exactly `T.m`.
  Anything else makes no edge, and C# never falls back to the method's name. A ref made outside any definition makes no
  `calls` edge.

- `binds`, from the file's `Wire`s and from implementations. A `register` wire gives an edge from each type its `src` means
  to each type its `dst` means (`exact` for one pair, `heuristic` for several, none for a type onto itself); a `handles`
  wire gives `exact` edges from each type its `src` means to the file's own `dst`. An abstract type (an interface or an
  abstract class) gets a `heuristic` edge to each class that names it in a base list, when the class is in the type's
  namespace, imports it or writes it qualified, and at most `MAX_SAME_NAME` do (more give none); a registration's `exact`
  edge sits beside them, from another file's resolution. A C# file provides `impl:csharp:<short name>` for each base it
  names, and wants it for each abstract type it declares, so a change to a base list re-resolves the type's file (at most
  `MAX_IMPL_FILES` of the files that name it are read).
- `stores`, C# here (TypeScript and JavaScript are in `graph_resolve_script`), `heuristic`: a call `x.m` on a bind typed with an entity set (`DbSet<Order>`) stores the set's
  argument, and `x.Y.m` on a bind whose type has the `entity` wire `<Type>.Y` stores that wire's entity, each resolved in
  the scope of the file that wrote it (the accepted gap in `graph_resolve`).
A `calls` edge sits beside the `references` edge of the same pair, but a receiver call (`this`, `base`, or a bind visible
in the same file) is left out of the references pass and spends no lookup there; a `decorate` ref reads `<name>Attribute`
before `<name>`; every other ref is resolved as before.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from agentflow.graph_bind import ENTITY_SETS
from agentflow.graph_model import Bind, Def, Facts, Ref
from agentflow.graph_resolve_core import (MAX_IMPL_FILES, MAX_SAME_NAME, Index, _abstract_types, _climb, _defs_by_name, _FileEdges, _hit,
                                          _impl_key, _Lookups, _METHODS, _ns_key, _own_namespaces, _short, _Spent, enclosing_type)


NAMESPACE_LANGS = ("java", "csharp")  # resolved by namespace and type keys


def _type_key(lang: str, namespace: str, name: str) -> str:
    return f"type:{lang}:{namespace}.{name}" if namespace else f"type:{lang}:{name}"


def _namespace_wanted(facts: Facts) -> set[str]:
    lang = facts.lang
    keys = {_ns_key(lang, ns) for ns in _own_namespaces(lang, facts.package)}
    for imp in facts.imports:
        if not imp.module:
            continue
        if imp.level:
            keys.add(f"type:{lang}:{imp.module}")
        elif imp.name in ("", "*"):
            keys.add(_ns_key(lang, imp.module))
            if lang == "java":  # `import a.b.Outer.*;` takes Outer's nested types, which Outer's file provides
                keys.add(f"type:{lang}:{imp.module}")
        else:
            keys.add(_type_key(lang, imp.module, imp.name))
    return keys


def _declaring(lang: str, namespace: str, name: str, path: str, index: Index) -> list[str]:
    """The files other than `path` that provide `type:<lang>:<namespace>.<name>`, sorted, however many."""
    return sorted({p for p in index.providers(_type_key(lang, namespace, name)) if p != path})


def namespace_targets(lang: str, namespace: str, name: str, path: str, index: Index) -> list[str]:
    """The files other than `path` that provide `type:<lang>:<namespace>.<name>`, sorted; [] past `MAX_SAME_NAME`."""
    found = _declaring(lang, namespace, name, path, index)
    return found if len(found) <= MAX_SAME_NAME else []


class _Types:
    """The definitions of the files a type key names, looked up by the type's full dotted name."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.cache: dict[str, tuple[str, dict[str, Def]]] = {}

    def _load(self, file: str) -> tuple[str, dict[str, Def]]:
        if file not in self.cache:
            found = self.index.facts(file)
            self.cache[file] = (found.package, _defs_by_name(found.defs)) if found is not None else ("", {})
        return self.cache[file]

    def kind(self, file: str, name: str) -> str:
        """The kind of the definition `name` in `file`, or "" when it has none."""
        found = self._load(file)[1].get(name)
        return found.kind if found is not None else ""

    def member(self, file: str, full: str, rest: Sequence[str], least: int) -> str | None:
        """The longest `<type>.rest[:j]` (`j >= least`) `file` defines, `<type>` being `full` less the file's package."""
        package, defs = self._load(file)
        if package and not full.startswith(package + "."):
            return None
        return _hit(defs, full[len(package) + 1 :] if package else full, rest, least)


def _join(namespace: str, name: str) -> str:
    return f"{namespace}.{name}" if namespace else name


@dataclass(frozen=True)
class _Named:
    """A type one import names: its full dotted name, the files that declare it, and the member a static import binds."""

    full: str
    files: tuple[str, ...]
    member: tuple[str, ...]  # (m,) for a named static import, () for a type


class TypeScope:
    """The type names one Java, C# or Razor file can see, with every lookup charged to the file's budget (`lookups`).

    The order is the references' own: a definition of the file; an explicit single-type, alias or named static import
    that binds the head; the file's namespace (C#: and each enclosing one), the nearest that declares the head
    deciding even past `MAX_SAME_NAME`; then the namespace imports and the static `*` imports. The imports' own
    lookups are made when the scope is built, before `lookups.charged` is set, so an import of a namespace no file
    declares costs nothing per name. `lang` overrides the file's language as the key language (a Razor file reads as
    C#). `imported` holds the files the explicit imports name, and the references pass adds the files a namespace
    import reached (`reach`); `types` never adds to it.
    """

    def __init__(self, path: str, facts: Facts, index: Index, lookups: _Lookups, lang: str | None = None) -> None:
        self.path = path
        self.facts = facts
        self.lang = lang or facts.lang
        self.lookups = lookups
        self.own = _defs_by_name(facts.defs)
        self.imported: list[str] = []
        self._types = _Types(index)
        self._bound: dict[str, list[_Named]] = {}
        self._stars: list[str] = []  # the namespace imports some other file declares, each once
        self._statics: list[_Named] = []
        lang = self.lang
        seen: set[str] = set()
        for imp in facts.imports:
            if not imp.module:
                continue
            if imp.level == 0 and imp.name in ("", "*"):
                if imp.module not in seen and (lookups.others(_ns_key(lang, imp.module), path)
                                               or lang == "java" and lookups.others(f"type:{lang}:{imp.module}", path)):
                    self._stars.append(imp.module)  # a Java `*` may also take the nested types of a type
                seen.add(imp.module)
                continue
            if imp.level == 0:
                named = _Named(_join(imp.module, imp.name), tuple(namespace_targets(lang, imp.module, imp.name, path, lookups)), ())
            else:
                namespace, _, name = imp.module.rpartition(".")
                member = () if imp.name in ("", "*") else (imp.name,)
                named = _Named(imp.module, tuple(namespace_targets(lang, namespace, name, path, lookups)), member)
            self.imported.extend(named.files)
            if imp.level and not named.member:
                if named.files:
                    self._statics.append(named)
            elif imp.alias:
                self._bound.setdefault(imp.alias, []).append(named)
        self._mine = [ns for ns in _own_namespaces(lang, facts.package) if lookups.others(_ns_key(lang, ns), path)]

    def kind(self, file: str, name: str) -> str:
        """The kind of the definition `name` of `file` ("" when it has none)."""
        if file == self.path:
            found = self.own.get(name)
            return found.kind if found is not None else ""
        return self._types.kind(file, name)

    def _through(self, named: Sequence[_Named], rest: Sequence[str], whole: bool) -> list[tuple[str, str]]:
        out = []
        for n in named:
            tail = [*n.member, *rest]
            for file in n.files:
                found = self._types.member(file, n.full, tail, len(tail) if whole else len(n.member))
                if found is not None and (not whole or self._types.kind(file, found) == "class"):
                    out.append((file, found))
        return out

    def reach(self, name: str, whole: bool = False) -> tuple[list[tuple[str, str]], bool]:
        """`(hits, via_star)`: the `(file, definition name)` a dotted `name` as written means, and whether a namespace
        import (not an explicit one or the own namespaces) reached them. A hit is the longest defined `<type>.<rest>`
        (`whole`: only the whole name, and only a type). Never raises but `_Spent`."""
        parts = name.split(".")
        local = next((".".join(parts[:k]) for k in range(len(parts), 0, -1) if ".".join(parts[:k]) in self.own), None)
        if local is not None:
            return ([(self.path, local)] if not whole or local == name and self.own[local].kind == "class" else []), False
        head, rest = parts[0], parts[1:]
        if head in self._bound:
            return self._through(self._bound[head], rest, whole), False
        for namespace in self._mine:
            declared = _declaring(self.lang, namespace, head, self.path, self.lookups)
            if declared:  # the nearest own namespace that declares the head decides, even past the cap
                if len(declared) > MAX_SAME_NAME:
                    return [], False
                return self._through([_Named(_join(namespace, head), tuple(declared), ())], rest, whole), False
        named = []
        for star in self._stars:
            found = _declaring(self.lang, star, head, self.path, self.lookups)
            if len(found) > MAX_SAME_NAME:
                return [], False
            named.append(_Named(_join(star, head), tuple(found), ()))
        hits = self._through(named, rest, whole) + self._through([_Named(n.full, n.files, (head,)) for n in self._statics], rest, whole)
        if len({file for file, _ in hits}) > MAX_SAME_NAME:
            return [], False
        return hits, True

    def types(self, name: str) -> list[tuple[str, str]]:
        """The `(file, definition name)` of each type a dotted `name` as written means; [] past `MAX_SAME_NAME`."""
        found = list(dict.fromkeys(self.reach(name, True)[0]))
        return found if len(found) <= MAX_SAME_NAME else []


def _namespace_reach(scope: TypeScope, skip: Callable[[Ref], bool]) -> tuple[list[str], list[tuple[Ref, str, str]]]:
    """For a Java or C# file: the files its explicit imports name, and each reference's `(ref, file, name)` reached.

    A reference reached through a namespace import also puts its file in the first list, so it gets an `imports` edge;
    one reached through the own namespace does not. A reference `skip` says is answered elsewhere (a receiver call)
    spends no lookup. A `decorate` reference tries `<name>Attribute` first.

    Only the namespaces some other file declares are looked in (one lookup each, before the references), so an import
    of a namespace the repository does not declare costs nothing per reference. The first own (C#: or enclosing)
    namespace that declares the head decides, even past `MAX_SAME_NAME` (then no edge). The references stop, keeping
    what they reached, once they have made `MAX_LOOKUPS` distinct lookups.
    """
    imported = list(scope.imported)
    reached: list[tuple[Ref, str, str]] = []
    scope.lookups.charged = True
    try:
        for ref in scope.facts.refs:
            if skip(ref):
                continue
            for name in (ref.name + "Attribute", ref.name) if ref.how == "decorate" else (ref.name,):
                hits, via_star = scope.reach(name)
                if hits:
                    break
            for file, found in hits:
                if via_star:
                    imported.append(file)
                reached.append((ref, file, found))
    except _Spent:
        pass  # the references so far keep their edges; the rest of this file's are not resolved
    return imported, reached


class _Flow:
    """The `calls` and `inherits` targets of one Java-like file, found through its `TypeScope`.

    Another file's facts (a `partial` declaration, a supertype) are read in that file's own scope, with its own
    `TypeScope` built on the same `lookups`, so what it looks up is charged to this file's budget.
    """

    def __init__(self, scope: TypeScope) -> None:
        self.scope = scope
        self.path = scope.path
        self.own = scope.own
        self.lookups = scope.lookups
        self._scopes: dict[str, TypeScope | None] = {scope.path: scope}
        self._binds: dict[str, dict[tuple[str, str], Bind]] = {}
        self._bases: dict[str, dict[str, list[str]]] = {}
        self._supers: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self._receivers: dict[tuple[str, str], tuple[str, Bind] | None] = {}

    def scope_of(self, file: str) -> TypeScope | None:
        """The scope of `file`'s own facts, or None when it is not parsed or is not read like this file."""
        if file not in self._scopes:
            found = self.lookups.facts(file)
            usable = found is not None and found.lang == self.scope.lang
            self._scopes[file] = TypeScope(file, found, self.lookups.index, self.lookups, self.scope.lang) if usable else None
        return self._scopes[file]

    def _defs(self, file: str) -> dict[str, Def]:
        scope = self.scope_of(file)
        return scope.own if scope is not None else {}

    def _binds_of(self, file: str) -> dict[tuple[str, str], Bind]:
        if file not in self._binds:
            scope = self.scope_of(file)
            table: dict[tuple[str, str], Bind] = {}
            for bind in scope.facts.binds if scope is not None else ():
                table.setdefault((bind.owner, bind.name), bind)
            self._binds[file] = table
        return self._binds[file]

    def groups(self, owner: str) -> list[list[tuple[str, str]]]:
        """The declarations of the type `owner` of this file: this file's, then (a `partial` type) each other file's that
        declares it, found by its `type:` key; the others are dropped past `MAX_SAME_NAME`."""
        key = _type_key(self.scope.lang, self.scope.facts.package, owner)
        others = sorted({p for p in self.lookups.providers(key) if p != self.path})
        return [[(self.path, owner)], *([[(p, owner) for p in others]] if 0 < len(others) <= MAX_SAME_NAME else [])]

    def supers(self, file: str, name: str) -> list[tuple[str, str]]:
        """The types the type `name` of `file` names in its base list, resolved in `file`'s scope."""
        if (file, name) not in self._supers:
            scope = self.scope_of(file)
            if file not in self._bases:
                bases: dict[str, list[str]] = {}
                for ref in scope.facts.refs if scope is not None else ():
                    if ref.how == "inherit":
                        bases.setdefault(ref.scope, []).append(ref.name)
                self._bases[file] = bases
            found = [t for base in self._bases[file].get(name, ()) for t in scope.types(base)] if scope is not None else []
            self._supers[(file, name)] = list(dict.fromkeys(found))
        return self._supers[(file, name)]

    def search(self, groups: Sequence[Sequence[tuple[str, str]]], find: Callable[[Sequence[tuple[str, str]]], list],
               roots: Sequence[tuple[str, str]] | None = None) -> list:
        """What `find` returns for the first of `groups` it finds something in, else for the first level of supertypes
        (of `roots`, by default every type of `groups`), breadth-first, up to `INHERIT_DEPTH` levels, no type twice."""
        return _climb(self.supers, groups, find, roots)

    def _method(self, member: str) -> Callable[[Sequence[tuple[str, str]]], list]:
        def find(group: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
            out = []
            for file, name in group:
                found = self._defs(file).get(f"{name}.{member}")
                if found is not None and found.kind in _METHODS:
                    out.append((file, found.name))
            return out

        return find

    def _field(self, name: str) -> Callable[[Sequence[tuple[str, str]]], list]:
        def find(group: Sequence[tuple[str, str]]) -> list[tuple[str, Bind]]:
            return [(file, bind) for file, owner in group if (bind := self._binds_of(file).get((owner, name))) is not None]

        return find

    def _owners(self, scope: str, enclosing: str) -> list[str]:
        """The owners whose binds a reference in `scope` sees in this file, innermost first; "" (the top-level statements)
        only outside every type."""
        parts = scope.split(".") if scope else []
        owners = [".".join(parts[:k]) for k in range(len(parts), 0, -1)]
        if enclosing:
            return owners if enclosing in owners else [*owners, enclosing]
        return [*owners, ""]

    def visible(self, ref: Ref, name: str) -> bool:
        """Whether this file has a bind `name` in the scope of `ref` (no lookup)."""
        binds = self._binds_of(self.path)
        return any((owner, name) in binds for owner in self._owners(ref.scope, enclosing_type(ref.scope, self.own)))

    def skip(self, ref: Ref) -> bool:
        """Whether the references pass leaves `ref` to the calls: a call on `this` or `base`, or on a visible bind."""
        parts = ref.name.split(".")
        return ref.how == "call" and len(parts) >= 2 and (parts[0] in ("this", "base") or self.visible(ref, parts[0]))

    def _receiver(self, ref: Ref, name: str) -> tuple[str, Bind] | None:
        """The bind `name` a call in `ref`'s scope means: the scope's, its enclosing definitions' and its type's in this
        file, innermost first, the first owner that has `name` deciding, then the type's partial declarations and its
        supertypes' (a field the base class declares)."""
        if (ref.scope, name) not in self._receivers:
            enclosing = enclosing_type(ref.scope, self.own)
            binds = self._binds_of(self.path)
            found = next(((self.path, binds[(o, name)]) for o in self._owners(ref.scope, enclosing) if (o, name) in binds), None)
            if found is None and enclosing:
                hits = self.search(self.groups(enclosing), self._field(name))
                found = hits[0] if hits else None
            self._receivers[(ref.scope, name)] = found
        return self._receivers[(ref.scope, name)]

    def _type_of(self, file: str, bind: Bind) -> list[tuple[str, str]]:
        scope = self.scope_of(file)
        return scope.types(bind.type) if scope is not None else []

    def targets(self, ref: Ref) -> list[tuple[str, str]] | None:
        """The `(file, definition)` a `call` ref means, or None for what is not a member call (`T.m` of a type `T`, which
        the references pass resolves, or a name no rule reads). `this.m`, a bare `m`: the type's own definitions, then its
        other `partial` files', then its supertypes'. `base.m`: the supertypes. `x.m`, `this.x.m`, `x.y.m`: `x` is a bind
        (its type's members, each `y` a bind of the type before it), looked up in the type and then its supertypes."""
        parts = ref.name.split(".")
        enclosing = enclosing_type(ref.scope, self.own)
        if parts[0] == "base":
            if len(parts) != 2 or not enclosing:
                return []
            return self.search([], self._method(parts[1]), roots=[t for group in self.groups(enclosing) for t in group])
        this = parts[0] == "this"
        if this:
            parts = parts[1:]
        if len(parts) <= 1:
            return self.search(self.groups(enclosing), self._method(parts[0])) if parts and enclosing else []
        found = self._receiver(ref, parts[0])
        if found is None:
            return [] if this else None
        file, bind = found
        group = self._type_of(file, bind)
        for name in parts[1:-1]:
            hits = self.search([group], self._field(name))
            if len(hits) != 1:
                return []
            file, bind = hits[0]
            group = self._type_of(file, bind)
        return self.search([group], self._method(parts[-1]))

    def qualified(self, name: str) -> list[tuple[str, str]]:
        """The method a route's dotted `Type.Method` handler names: the longest type prefix that resolves, then its member
        (and its supertypes')."""
        parts = name.split(".")
        for k in range(len(parts) - 1, 0, -1):
            group = self.scope.types(".".join(parts[:k]))
            if group:
                return self.search([group], self._method(".".join(parts[k:])))
        return []


    def stores(self, ref: Ref) -> list[tuple[str, str]]:
        """The entity types a `call` ref reads or writes. `x.m`, where `x` is a bind typed with an entity set
        (`DbSet<Order>`): the set's argument. `x.Y.m`, where `x` is a bind whose type has an `entity` wire `<Type>.Y`: that
        wire's entity. Either is resolved in the scope of the file that wrote it (the bind's, the wire's: Decision 3)."""
        parts = ref.name.split(".")
        if parts[0] == "this":
            parts = parts[1:]
        if len(parts) not in (2, 3):
            return []
        found = self._receiver(ref, parts[0])
        if found is None:
            return []
        file, bind = found
        if len(parts) == 2:
            scope = self.scope_of(file)
            if scope is None or not bind.args or _short(bind.type) not in ENTITY_SETS.get(self.scope.lang, ()):
                return []
            return scope.types(bind.args[0])
        out: list[tuple[str, str]] = []
        for holder, name in self._type_of(file, bind):
            scope = self.scope_of(holder)
            for wire in scope.facts.wires if scope is not None else ():
                if wire.how == "entity" and wire.src == f"{name}.{parts[1]}":
                    out.extend(scope.types(wire.dst))
        return list(dict.fromkeys(out))


def _namespace_inherits_calls_edges(b: _FileEdges, facts: Facts, flow: _Flow,
                                    reached: Sequence[tuple[Ref, str, str]]) -> None:
    """`inherits` and, in C#, `calls`, from the refs that say how a name is used (a ref with no `how` makes neither)."""
    statics: dict[Ref, list[tuple[str, str]]] = {}
    for ref, file, name in reached:
        statics.setdefault(ref, []).append((file, name))
    for ref in facts.refs:
        if ref.scope not in b.own or ref.how not in ("inherit", "construct", "call"):
            continue
        src = b.symbol(b.path, ref.scope)
        if ref.how == "inherit":
            b.link(src, "inherits", flow.scope.types(ref.name))
        elif facts.lang != "csharp":
            continue
        elif ref.how == "construct":
            b.link(src, "calls", flow.scope.types(ref.name))
        else:
            hits = flow.targets(ref)
            if hits is None:  # `T.m` of a type `T`: the one the references pass reached, when it is that method
                parts = ref.name.split(".")
                hits = [(file, name) for file, name in statics.get(ref, ())
                        if name == ref.name and parts[0][:1].isupper() and flow.scope.kind(file, name) in _METHODS]
            b.link(src, "calls", hits)
            b.link(src, "stores", flow.stores(ref), "heuristic")


def _namespace_binds_edges(b: _FileEdges, facts: Facts, flow: _Flow) -> None:
    """`binds` from the file's registrations (`exact`, `heuristic` among several pairs) and mediator handlers."""
    for wire in facts.wires:
        if wire.how == "register":
            pairs = [(x, y) for x in flow.scope.types(wire.src) for y in flow.scope.types(wire.dst) if x != y]
            for x, y in pairs:
                b.add(b.symbol(*x), b.symbol(*y), "binds", "exact" if len(pairs) == 1 else "heuristic")
        elif wire.how == "handles" and wire.dst in b.own:
            for x in flow.scope.types(wire.src):
                b.add(b.symbol(*x), b.symbol(b.path, wire.dst), "binds", "exact")


def _namespace_implementation_binds_edges(b: _FileEdges, facts: Facts, flow: _Flow) -> None:
    """`binds` from each abstract type of the file to the classes that name it in a base list, `heuristic`, when the
    class is in the type's namespace, imports it or writes it qualified, and there are at most `MAX_SAME_NAME`."""
    path = b.path
    abstracts = _abstract_types(facts)
    if not abstracts:
        return
    by_short: dict[str, list[Def]] = {}
    for abstract in abstracts:
        by_short.setdefault(_short(abstract.name), []).append(abstract)
    names = {path}
    for short in by_short:
        names.update(flow.lookups.providers(_impl_key(facts.lang, short)))
    found: dict[str, dict[tuple[str, str], None]] = {a.name: {} for a in abstracts}
    for file in sorted(names)[:MAX_IMPL_FILES]:  # each file is read once, whatever the number of abstract types
        other = facts if file == path else flow.lookups.facts(file)
        if other is None:
            continue
        classes = {d.name for d in other.defs if d.kind == "class"}
        near = other.package == facts.package or any(i.level == 0 and i.module == facts.package for i in other.imports)
        for ref in other.refs:
            if ref.how != "inherit" or ref.scope not in classes:
                continue
            for abstract in by_short.get(_short(ref.name), ()):
                if (file, ref.scope) != (path, abstract.name) and (near or ref.name == _join(facts.package, abstract.name)):
                    found[abstract.name][(file, ref.scope)] = None
        if all(len(hits) > MAX_SAME_NAME for hits in found.values()):
            break
    for abstract in abstracts:
        if len(found[abstract.name]) <= MAX_SAME_NAME:
            for file, name in found[abstract.name]:
                b.add(b.symbol(path, abstract.name), b.symbol(file, name), "binds", "heuristic")
