"""Tables and entities (K9e) for the knowledge graph: the `tbl:`, `tblmodel:` and `entname:` keys and their edges."""
from __future__ import annotations

import re
from collections.abc import Callable, Collection

from agentflow.graph_model import JS_LANGS, PRISMA_PREFIX, Facts, Node, node_id
from agentflow.graph_resolve_core import MAX_SAME_NAME, Index, _FileEdges, _Lookups, _short, _Spent

# --- tables and entities (K9e) ---


TABLE_KEY, MODEL_KEY, ENTITY_KEY = "tbl:", "tblmodel:", "entname:"  # internal index keys: never offered, asked or linked
ENTITY_LANGS = ("csharp", "python", *JS_LANGS)  # the languages whose files provide `entname:` for each class they define
_SNAKE = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")


def table_key(name: str) -> str:
    """The key a file provides for a table it defines and wants for a table it names; table names are case-insensitive."""
    return TABLE_KEY + name.lower()


def model_key(name: str) -> str:
    """The key a file provides for the model name one of its tables writes (Prisma `model X`, an EF Core entity type)."""
    return MODEL_KEY + name.lower()


def entity_key(name: str) -> str:
    """The key a file provides for each class it defines (a short name); a table's file wants its model's."""
    return ENTITY_KEY + name.lower()


def snake(name: str) -> str:
    """`OrderItem` as `order_item`, `HTTPLog` as `http_log`."""
    return _SNAKE.sub("_", name).lower()


def _convention_tables(name: str) -> list[str]:
    """The table names a class or a bare foreign key stem may mean: its snake_case form, bare or with `s` or `es` added."""
    stem = snake(name)
    return [stem, stem + "s", stem + "es"]


def _own_class(names: Collection[str], src: str) -> str | None:
    """The definition a wire's `src` names: itself, or a namespace-qualified spelling of one (`Ns.Class`)."""
    parts = src.split(".")
    for start in range(len(parts)):
        name = ".".join(parts[start:])
        if name in names:
            return name
    return None


def _entity_wires(facts: Facts) -> tuple[dict[str, str], list[str]]:
    """`(tabled, plain)`: the own definitions with a `table` wire (as `{definition: table}`) and the other entity
    classes the file's `entity` wires name (a member's wire, as C#'s `Context.Orders`, names none)."""
    names = {d.name for d in facts.defs}
    tabled: dict[str, str] = {}
    for wire in facts.wires:
        if wire.how == "table":
            cls = _own_class(names, wire.src)
            if cls is not None:
                tabled.setdefault(cls, wire.dst)
    plain = [src for src in dict.fromkeys(w.src for w in facts.wires if w.how == "entity" and "." not in w.src)
             if src in names and src not in tabled]
    return tabled, plain


def _own_tables(facts: Facts) -> list[tuple[str, int, str]]:
    """The file's tables as `(name, line, model)`, in line order, one per name whatever its case."""
    seen: set[str] = set()
    found = []
    for table in sorted(facts.tables, key=lambda t: t.line):
        if table.name.lower() not in seen:
            seen.add(table.name.lower())
            found.append((table.name, table.line, table.model))
    return found


def _domain_provided(facts: Facts) -> set[str]:
    keys = {table_key(t.name) for t in facts.tables}
    keys.update(model_key(t.model) for t in facts.tables if t.model)
    if facts.lang in ENTITY_LANGS:  # the languages whose entities the index reads: any class of one may be a table's model
        keys.update(entity_key(_short(d.name)) for d in facts.defs if d.kind == "class")
    keys.update(entity_key(w.src) for w in facts.wires if w.how == "entity" and "." not in w.src)
    return keys


def _domain_wanted(facts: Facts) -> set[str]:
    """The keys a file's tables, foreign keys, mappings and Prisma calls look up."""
    keys: set[str] = set()
    for table in facts.tables:
        keys.add(table_key(table.name))  # the first file to define a table owns its node: a change of owner moves it here
        if table.model:
            keys.add(entity_key(table.model))
    for fk in facts.fks:
        for end in (fk.src, fk.dst):
            keys.update((table_key(end), model_key(end), *(table_key(c) for c in _convention_tables(end))))
    tabled, plain = _entity_wires(facts)
    keys.update(table_key(table) for table in tabled.values())
    for cls in plain:
        keys.update((model_key(_short(cls)), *(table_key(c) for c in _convention_tables(_short(cls)))))
    keys.update(model_key(w.dst[len(PRISMA_PREFIX):]) for w in facts.wires if w.how == "query" and w.dst.startswith(PRISMA_PREFIX))
    return keys


class _Tables:
    """The table nodes one file's resolution may point at. A table has one node, owned by the first file, in path order,
    whose facts define it (any case); the node is named by the spelling that file wrote. Every read goes through
    `lookups`, so it counts toward `MAX_LOOKUPS` like other resolution."""

    def __init__(self, repo_id: str, path: str, facts: Facts, lookups: _Lookups) -> None:
        self.repo_id = repo_id
        self.path = path
        self.facts = facts
        self.lookups = lookups
        self.nodes: dict[str, str | None] = {}
        self.spellings: dict[str, dict[str, str]] = {}

    def owner(self, name: str) -> str | None:
        """The file that owns the node of table `name` (None when no file's keys say so)."""
        found = self.lookups.providers(table_key(name))
        return found[0] if found else None

    def _written(self, file: str) -> list[tuple[str, int, str]]:
        other = self.facts if file == self.path else self.lookups.facts(file)
        return _own_tables(other) if other is not None else []

    def named(self, name: str) -> str | None:
        """The node id of table `name`, or None when no file defines it."""
        key = name.lower()
        if key not in self.nodes:
            file = self.owner(name)
            if file not in self.spellings and file is not None:
                self.spellings[file] = {t[0].lower(): t[0] for t in self._written(file)}
            spelled = self.spellings.get(file or "", {}).get(key)
            self.nodes[key] = node_id(self.repo_id, "table", file, spelled) if file is not None and spelled else None
        return self.nodes[key]

    def of_model(self, model: str, accept: Callable[[str], bool]) -> list[str] | None:
        """The node ids of the tables whose written model `accept`s, found through the files that write `model`; None when
        more than `MAX_SAME_NAME` files do."""
        files = self.lookups.providers(model_key(model))
        if len(files) > MAX_SAME_NAME:
            return None
        names: dict[str, str] = {}
        for file in files:
            for name, _, written in self._written(file):
                if written and accept(written):
                    names.setdefault(name.lower(), name)
        return list(dict.fromkeys(n for n in map(self.named, names.values()) if n is not None))

    def by_convention(self, name: str) -> str | None:
        """The one table `name`'s snake_case form (bare, with `s` or `es`) means; None for none or several."""
        found = list(dict.fromkeys(n for n in map(self.named, _convention_tables(name)) if n is not None))
        return found[0] if len(found) == 1 else None

    def end(self, name: str) -> tuple[str, bool] | None:
        """The table a foreign key's end names, with whether it is exact: by table name, else by one model name, else (a
        bare Laravel stem, so only in a `.php` migration) by the name rule, which is a guess. None when it means no table
        or several: a SQL or Prisma end that names nothing is a miss, never a guess."""
        node = self.named(name)
        if node is not None:
            return node, True
        models = self.of_model(name, lambda written: written.lower() == name.lower())
        if models is None or len(models) > 1:
            return None
        if models:
            return models[0], True
        node = self.by_convention(name) if self.path.endswith(".php") else None
        return (node, False) if node is not None else None


def _table_edges(b: _FileEdges, facts: Facts, index: Index, notes: list[str] | None) -> None:
    """`table` nodes (the file's own, when it is the first to define the name), `has` between tables from foreign keys,
    `maps` from entity classes to tables, and `stores` from Prisma client calls to the tables of the model they name."""
    path = b.path
    tabled, plain = _entity_wires(facts)
    if not (facts.tables or facts.fks or tabled or plain or any(w.how == "query" for w in facts.wires)):
        return
    reads = _Lookups(index)
    reads.charged = True
    tables = _Tables(b.repo_id, path, facts, reads)
    unmatched = 0
    try:
        written = _own_tables(facts)
        for name, line, model in written:
            if tables.owner(name) in (None, path):
                table_id = node_id(b.repo_id, "table", path, name)
                b.nodes.setdefault(table_id, Node(table_id, "table", f"table:{name}", path, line, line, "code",
                                                  f"model {model}" if model else "", ""))
                b.add(b.me, table_id, "contains", "exact")
        for fk in facts.fks:
            src, dst = tables.end(fk.src), tables.end(fk.dst)
            if src is None or dst is None:
                unmatched += 1
            else:
                b.add(src[0], dst[0], "has", "exact" if src[1] and dst[1] else "heuristic")
        for cls, table in tabled.items():  # a written mapping: the class's `table` wire
            table_id = tables.named(table)
            if table_id is not None:
                b.add(b.symbol(path, cls), table_id, "maps", "exact")
        for name, _, model in written:  # a written mapping: the model name a table writes, when one class has it
            table_id = tables.named(name) if model else None
            files = reads.providers(entity_key(model)) if table_id is not None else ()
            other = (facts if files[0] == path else reads.facts(files[0])) if len(files) == 1 else None
            if table_id is None or other is None:
                continue
            other_tabled, other_plain = _entity_wires(other)
            wired = {*other_tabled, *other_plain}
            classes = list(dict.fromkeys(d.name for d in other.defs
                                         if _short(d.name) == model and (d.kind == "class" or d.name in wired)))
            if len(classes) == 1 and classes[0] not in other_tabled:
                b.add(b.symbol(files[0], classes[0]), table_id, "maps", "exact")
        for cls in plain:  # the convention, for an entity class nothing writes a mapping for
            if not reads.providers(model_key(_short(cls))):
                table_id = tables.by_convention(_short(cls))
                if table_id is not None:
                    b.add(b.symbol(path, cls), table_id, "maps", "heuristic")
        for wire in facts.wires:
            if wire.how == "query" and wire.dst.startswith(PRISMA_PREFIX) and wire.src in b.own:
                client = wire.dst[len(PRISMA_PREFIX):]
                hits = tables.of_model(client, lambda model, client=client: model[:1].lower() + model[1:] == client) or []
                for table_id in hits if len(hits) <= MAX_SAME_NAME else ():
                    b.add(b.symbol(path, wire.src), table_id, "stores", "exact" if len(hits) == 1 else "heuristic")
    except _Spent:
        pass  # the edges so far stay; the rest of this file's tables are not resolved
    if unmatched and notes is not None:
        notes.append(f"schema: {unmatched} foreign keys matched no table")


def _is_entity(classes: dict[str, set[str]], reads: _Lookups, file: str, name: str) -> bool:
    """Whether `name` is an entity class of `file`; the file's entity classes are read once and kept in `classes`."""
    if file not in classes:
        other = reads.facts(file)
        classes[file] = {*_entity_wires(other)[0], *_entity_wires(other)[1]} if other is not None else set()
    return name in classes[file]


def _entity_targets(classes: dict[str, set[str]], reads: _Lookups, types: Callable[[str], list[tuple[str, str]]],
                    path: str, type_name: str, owner: str) -> list[tuple[str, str]]:
    """The entity classes `type_name` means, but the `owner` class itself."""
    return [t for t in types(type_name) if t != (path, owner) and _is_entity(classes, reads, *t)]


def _entity_has_edges(b: _FileEdges, facts: Facts, types: Callable[[str], list[tuple[str, str]]],
                      reads: _Lookups) -> None:
    """`has` from each entity class of the file to the entity classes its fields are typed with (or, for a collection,
    its single type argument): `exact` for one class, `heuristic` among several. A field of another type, a value
    object, gives nothing."""
    tabled, plain = _entity_wires(facts)
    mine = {*tabled, *plain}
    if not mine:
        return
    classes: dict[str, set[str]] = {b.path: mine}  # the entity classes of each file looked at
    for bind in facts.binds:
        if bind.how == "field" and bind.owner in mine:
            found = _entity_targets(classes, reads, types, b.path, bind.type, bind.owner) or (
                _entity_targets(classes, reads, types, b.path, bind.args[0], bind.owner) if len(bind.args) == 1 else [])
            b.link(b.symbol(b.path, bind.owner), "has", found)
