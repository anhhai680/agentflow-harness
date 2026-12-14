"""Turn one file's stored facts into the knowledge graph's nodes and edges, and name the keys that tie files together.

Everything here is pure string logic: no file is opened, no clock is read, and no module name is ever treated as a
filesystem path. A file *provides* keys (`path:<path>`, `py:<dotted module>`, `pkg:<ecosystem>/<name>`) and *wants* the
keys its imports and links could resolve to. A later delta build re-resolves exactly the files whose wanted keys a
change touched, so `wanted` must list every key `resolve` can look up: both are built from the same plan. (A Java or C#
`type:<lang>:<ns>.<Name>` lookup is covered by the `ns:<lang>:<ns>` key it wants, which a file of that namespace
provides; a Java `*` import also wants its module's `type:` key, for a type's nested types.)

`resolve` asks an `Index` (a lookup over the facts of the other files) who provides a key. One provider is taken. Several
are narrowed to the one that shares the longest leading directory with the importing file, and a tie gives no edge. A
target that is absolute, empty, or climbs past the repository root wants nothing.

Contract files (K3b) are keyed too. An OpenAPI file provides `http:<METHOD>:<template>` for each route. A `.proto` file
provides `protofile:<s>` for every suffix `s` of its path, and, when it has a package, `proto:<package>` and
`grpc:<path>` for each RPC; it wants `protofile:<module>` for each import (resolved like any import, with the same
narrowing) and `proto:<package>` for each type name it uses, which only another repository's link can answer, so it makes
no `references` edge. Every route is a `route` node named by its key (`http:<METHOD>:<template>`, or `grpc:<path>`).

Ids and values the caller can rely on:

- A parsed code or manifest file is a `file` node and a Markdown file is a `doc` node. Both have `line` 1 and `end` 1, so
  that `file_node` (a listed file that was not parsed) gives the same node as a parsed one with no text.
- An edge's target is a `doc` node for a Markdown path and a `file` node for any other path, decided by the path alone, so
  an edge never depends on whether the target was parsed.
- Two definitions with one name give one `symbol` node (the one with the lowest line). Two sections with the same kind
  and title each keep their own node: the later one's id carries `:<line>` after the title.
- A `needs` node is named by the `pkg:<ecosystem>/<name>` key of the dependency, as a `provides` node is, and keeps the
  dependency's version spec as its signature.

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

Go resolves by directory. A `go.mod` provides `pkg:go/<module>`; a non-test Go file provides `godir:<s>` for every suffix
`s` of its directory (a root file `godir:`) and `def:go:<dir>:<name>` for each top-level definition; a `_test.go` file
provides only its path, so no lookup lands on one. An import names a directory only inside a module of this repository
(`go_target`). An import binds its alias, or the last segment of its path with a trailing `/vN` dropped when that is a
plain name (`go_binding`, the walker's rule); a dot import binds unqualified names and a blank one nothing. A reference
head the file does not define is looked up in the own directory first, which decides even when it holds more than
`MAX_SAME_NAME` files defining the name (then no edge); then in the package an import binding the head names, or for an
unqualified head in each dot import's package; a head that more than `MAX_SAME_NAME` imports bind gives no edge. A
package import gives `imports` edges only to the files a reference reached. An import path of more than
`MAX_GO_SEGMENTS` segments names nothing and wants nothing. A Go file wants `pkg:go/<p>` for each segment prefix `p` of each import path, `godir:<s>` for each non-empty
segment suffix and `godir:`, and its own `godir:<dir>`; the root package of a nested module whose path does not end with
its directory's name is the accepted gap (a file added to it waits for `graph build --full`).

A manifest's links (a `.csproj` `ProjectReference`, a Gradle `project(":a:b")`) are paths relative to its folder: each
one with a provider is a `depends_on` edge from the manifest's package node (or its file node when it has none), `exact`.
Every edge from a file whose name starts with `build.gradle` is `heuristic`, its dependencies' edges included.

Constants and wrappers (issue 145). A C# or TypeScript/JavaScript file provides `const:<family>:<name>` for each path or URL
constant and `wrap:<family>:<name>/<n>` for each arity `n` of each wrapper (`family` is `csharp` or `js`), and wants the
`const:` key of each reference or helper name of its call sites and the `wrap:` key of each wrapper call. `resolved_calls`
turns the sites into calls: a reference is the constant that 1 to `MAX_SAME_NAME` files define, each once and all alike (else a
hole), and a wrapper call takes the verb and argument its providers agree on. At most `CONST_LOOKUPS` distinct keys are
looked up for one file; `resolve` merges the calls into the file's own before the `references` edges.

HTTP (K3c). An HTTP route, from code or an OpenAPI file, provides its `http:<METHOD>:<template>` key and an `httpseg:<s>`
key for each literal segment `s` of its template, lower-cased; a call wants its `call:<METHOD>:<template>` key (which no
file provides) and the `httpseg:` keys of its last `SEGMENT_LOOKUPS` literal segments. Only a key that passes
`graph_http.split_key` is made or matched. In any language, each distinct call looks its `httpseg:` keys up; the files
that provide them, `path` left out, are ranked by how many of those keys each provides (most first), then by path, and
cut to `HTTP_CANDIDATES`. Their routes are scored with `graph_http.match` (only those whose last segment can equal the
call's: the same lower-cased, or either `:`), ranked by segments compared (most first), then provider path, then key,
and the first `ROUTES_PER_CALL` each get a `references` edge, `heuristic`, from the file node to the route node. One
file's calls spend at most `MAX_HTTP_WORK` units (a provider path read, a candidate file visited, a route of a candidate
read into its table, a route scored): past it the rest of its calls are not matched, and the edges already made stay.
As with `MAX_LOOKUPS`, the cut is silent, and so are the candidate files past `HTTP_CANDIDATES`. Coarse facts make no
call edge.

Code edges (K9a). `TypeScope` is the lookup order above, lifted out of the references pass: the type names one Java, C# or
Razor file can see, each lookup charged to the file's `MAX_LOOKUPS`. Five edge kinds are made on top of it, each `exact`
for one target and `heuristic` for each of several (more than `MAX_SAME_NAME` makes none) unless a rule below says
otherwise, and a coarse file's stay `heuristic`:

- `handled_by`, route to symbol, for each `http` or `screen` route (an `rpc` route has none). A `Route.handler` that is an
  inline lambda's name is the file's own definition; a dotted name with an upper-case head is `Type.Method`, looked up
  through `TypeScope` and then the type's supertypes; a bare name is a method of the type enclosing the route's line, else
  the file's own top-level definition. With no handler, the innermost own method or function containing the route's line
  is the handler, and failing that the first one starting within `HANDLER_WINDOW` lines below it (`heuristic`).
- `inherits`, class to class, for each ref whose `how` is `inherit`.
- `calls`, symbol to symbol, in C# (TypeScript and JavaScript are read below), for each ref whose `how` is `call` or `construct`. A `construct` is the class.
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
- `stores`, C# here (TypeScript and JavaScript are read below), `heuristic`: a call `x.m` on a bind typed with an entity set (`DbSet<Order>`) stores the set's
  argument, and `x.Y.m` on a bind whose type has the `entity` wire `<Type>.Y` stores that wire's entity, each resolved in
  the scope of the file that wrote it (the accepted gap below).

MVC conventions (K9a-cs). A C# file with `Convention`s provides `conv:csharp`, and a file with `Action`s wants it. Each action
is expanded through each convention of the (at most `CONVENTION_FILES_MAX`, sorted; more give none) files that provide the
key and of its own file (`convention_routes`); every result is a `route` node in the controller's file, `contained`, with an
`exact` `handled_by` edge to the action's method, and `_route_table` tables it, so a call in this repository matches it as
it matches any route. The file provides the `http:` and `httpseg:` keys of those routes (`derived_keys`), which depend on
other files: `graph_build` stores them after the file is resolved, so `provided` does not name them.

Views and Razor (K9a-cs). A C# `View(...)` wire gives `renders`, `exact`, from its action to the file node of the first of
`view_files` (`view_paths` for the action's controller and area, the wire's name else the action's) that has a provider;
a C# file wants those `path:` keys. A `razor` file (`.cshtml`, `.razor`) provides its `path:` and `http:`/`httpseg:` keys (a
`screen:` key is never provided, so no call matches one), reads types in the scope of its own `@using`s and package plus the
`@using`s of every ancestor directory's `_ViewImports.cshtml` (`.cshtml`) or `_Imports.razor` (`.razor`), nearest last, and
wants those files' `path:` keys, its code-behind's (`<path>.cs`), its tag helpers' `controller_paths` and the `ns:csharp:` keys
of its own namespaces. Every edge it makes is `heuristic`: `references` for each `@model` and `@inject` type, `handled_by`
for a Razor Page's routes (the sibling's `<Model>.On<Verb>…` methods, `<Model>` the `@model` name's last segment, with a
`renders` edge from the model class to the page) and for a Blazor screen (its component), and `calls` for a tag helper
(the first `controller_paths` file with a provider that defines the action). A namespace only an ancestor's `@using` names is
the accepted gap's kind: a file first declared in it waits for the view's own change or `graph build --full`.

A `calls` edge sits beside the `references` edge of the same pair, but a receiver call (`this`, `base`, or a bind visible
in the same file) is left out of the references pass and spends no lookup there; a `decorate` ref reads `<name>Attribute`
before `<name>`; every other ref is resolved as before.

Code edges in TypeScript and JavaScript (K9a). `ScriptScope` is the import loop above lifted into a class (every language with an
import plan uses it for its `imports` and `tests` edges, unchanged): the file's own definitions, its import bindings
(`bound`) and one barrel hop. A name an import binds in a file that defines no such thing is followed through that file's own
`Import`s, at most `BARREL_DEPTH` hop and no file twice: an `export * from "./m"` (an import with name `*` and no alias) or an
`export { X } from "./m"` (name or alias `X`) with a relative module names the next file, which must define it; two barrels
that re-export each other give nothing. `ScriptScope.symbols` is the `(file, definition)` a dotted name means (none past
`MAX_SAME_NAME`). With `own_file=False` (a supertype's or a barrel's file) each provider lookup of its imports is charged to
the file's budget, as a `TypeScope`'s are. The edges, `exact` for one target and `heuristic` for each of several:

- `calls`, for each `call` or `construct` ref made inside a definition (`script_call_targets`). `construct X` is each class `X`
  means. `this.m` looks `<Class>.m` up in the enclosing class, then in its supertypes, breadth-first, at most `INHERIT_DEPTH`
  levels, no type twice (`super.m`: only the supertypes); a supertype is an `inherit` ref resolved in its own file's scope.
  `this.x.m` takes `x` from a `field` bind of the class, `x.m` from a `param` or `local` bind owned by the ref's scope or a
  dotted ancestor of it (innermost first) or by the top level, resolves the bind's type with `symbols` and looks `m` up in that
  class and its supertypes. A bare name never reaches a field. `X.m`, `ns.f` and `f` are what the references pass reaches,
  when that is a method or a function. Anything else makes no `calls` edge here.
- `inherits`, from each `inherit` ref's class to each class its name means.
- `renders`, from the definition a `render` ref is made in (the file, at top level) to each function or class its name means.
  A `render` ref makes no `references` edge.
- `handled_by`, for each `http` or `screen` route. An inline handler's name (`$handler_<n>`) is the file's own definition; any
  other handler is a call ref made at the route's line, inside the definition around it, and resolved as above (a screen's
  component may also be a class). With no handler, a screen has none and an HTTP route is handled by the own method or
  function named like `Route.name` (a decorator's route), else by the innermost one around its line, else the first one
  within `HANDLER_WINDOW` lines below it (`heuristic`).

Wiring in TypeScript and JavaScript (K9a). A `register` wire gives `binds` from each class its `src` means (`ScriptScope.classes`)
to each class its `dst` means (`exact` for one pair, `heuristic` for several, none for a type onto itself); a `handles` wire
gives `exact` edges from each class its `src` means to the file's own `dst`. An abstract type (an `interface` or an
`abstract class`, TypeScript and TSX only: a JavaScript base class is never abstract) gets a `heuristic` `binds` edge to each
class that names it in a base list, when the class is in the same file or the import that binds the head of its base name in
its own file names this file (a pure check of that import's keys, with no further lookup), and at most `MAX_SAME_NAME` do
(more give none; at most `MAX_IMPL_FILES` files are read). A TypeScript, TSX or JavaScript file provides `impl:js:<last
segment>` for each `inherit` ref and wants it for each abstract type it declares. `stores`, `heuristic`, from the definition
that makes the call: `this.x.m` or `x.m`, where the bind `x` has a type whose last segment is in `ENTITY_SETS` and imported
from the library that names it (`graph_bind.gated`), stores the classes its first type argument means; `X.m`, where the file
defining `X` holds an `entity` wire `X -> dst`, stores `dst` (`X` itself when `dst == X`, else `dst` resolved in that file's scope).

The name fallback (K9a, plain JavaScript only). Every TypeScript, TSX and JavaScript file provides `method:js:<m>` for each
`method` definition `C.m` (one segment after the class, never `constructor`), and a `javascript` file wants `method:js:<m>`
for each `fallback_name` of its refs (a `call` ref of two segments or more, its last segment, unless it is on
`NAME_STOPLIST`). A `calls` ref in a `javascript` file that `script_call_targets` left with no target asks `providers` for
that key (one charged lookup); more than `NAME_FALLBACK_MAX` providers give no edge, else the `method`s named `*.m` in them
are counted and, when there are 1 to `NAME_FALLBACK_MAX`, each gets a `heuristic` `calls` edge. The fallback makes no
`references` edge, and TypeScript, TSX, C#, Java and Go never use it.

The same fallback for Python (K9c-py), over `method:py:<m>` keys (a Python file provides one for each `method` `C.m`, never a
dunder). A `call` ref of two segments or more is a candidate when its head is `self`, `cls` or a name that no import or own
top-level definition binds, it is not `super.*`, and its last segment is no dunder and on neither `NAME_STOPLIST` nor
`PY_NAME_STOPLIST`. It falls back (`heuristic` `calls` edges, at most `NAME_FALLBACK_MAX` files and methods) only when
`python_call_targets` gave no target and the receiver's bind means no class (`_python_receiver_classes`): an annotated
receiver that resolves to a class never does, even when that class has no such method.

Code edges in Python (K9c-py). A Python file uses the same `ScriptScope` with `py:` keys and no barrel hop (`symbols` follows
no re-export), and every lookup past the file's own imports is charged. `ScriptScope.types(name)` is `classes(name)`, else, for
each function `name` means (a `Depends` provider), the classes its declared return type means in its own file (one hop);
`ScriptScope.field(file, cls, name)` is the first `field` bind `name` of `cls` or its supertypes. The edges are `exact` for one
target and `heuristic` for each of several (`python_call_targets`, `_python_handlers`):

- `calls`, for each `call` ref made inside a definition (a ref at module level makes none). `self.m` and `cls.m` look `<Class>.m`
  up in the enclosing class, then its supertypes (`super.m`: only theirs), as for TypeScript's `this.m`; `self.x.m` takes `x`
  from `field`; `x.m` takes `x` from a `param` or `local` bind owned by the ref's scope or a dotted ancestor, innermost first,
  and resolves the bind's type with `types`. Any other name is what `symbols` means when it is a method, a function or a class
  (a class is the construct case: the edge goes to it), unless the name's own prefix means the same definition (`Order.objects.get`
  is not a call of `Order`). A receiver ref makes no `references` edge and spends no lookup there.
- `inherits`, from each `inherit` ref's class to each class its name means.
- `handled_by`, for each `http` route: its handler as an own definition, a `Class.method` or what `symbols` means; `<X>.as_view`
  is each method named after an HTTP verb (`graph_bind.VIEW_VERBS`) that the classes `X` means define; no handler: the innermost
  own function or method around the route's line, else the first one just below it (`heuristic`).
- `binds`, from each `register` wire (a `Depends` provider written where the annotation's type would be): each class its `src`
  means (`classes`) to each class its `dst` means (`types`: a provider function stands for its return type), `exact` for one
  pair, `heuristic` for several, none onto itself. An abstract class (`graph_bind.python_abstract`: a gated `ABC` or `Protocol`
  base, or `metaclass=ABCMeta`; a project's own `ABC` is not one) gets the TypeScript rule's `heuristic` `binds` edge to each
  class that names it in a base list, when the class is in this file or the import that binds the head of its base name names
  this file (its `path:` or `py:` keys), and at most `MAX_SAME_NAME` do; a Python file provides `impl:py:<last segment>` for each
  `inherit` ref and wants it for each abstract class it declares.
- `stores`, `heuristic`, from the definition that makes the call: `X.m` or `X.<manager>.m` (`graph_bind.MANAGERS`), where `X`
  means a class whose file holds the `entity` wire `X -> X`, stores `X`; and, from each own definition, the classes the `dst` of
  each of its `query` wires means (`select(X)`, `get_object_or_404(X, ...)`, `session.get(X, ...)`, `session.add(x)`).

Messages and gRPC (K9d). A `msg` route is keyed `msg:<name>` and provided under that key; a `msg` or `grpc` call wants
`msgcall:<name>` or `grpcsvc:<path>` (`call_want`, the keys a link uses) and the lookup key `msg:<name>` or
`grpcm:<Service>/<method>` (the method's first letter lower-cased, as the generated Node client writes it), which never leave the
store. A proto route provides `grpcm:`, a code `rpc` route (a server's override or decorated method) wants it and, when no proto
route of the same service and method answers it, provides `grpc:<Service>/<Method>` and `grpcm:` as derived keys (`derived_keys`);
when one does, the code route has no node and no keys, and each proto route gets the `handled_by` edge to the server's handler
(`exact` for one route and one exact handler, else `heuristic`). A `msg` route is `handled_by` its handler, or `heuristic`ally by the
innermost method around its line. A `msg` or `grpc` call makes a `heuristic` `calls` edge from the method around its line
(else a `references` edge from the file) to each route of the repository that `index.providers` names for its key, at most
`ROUTES_PER_CALL`; a gRPC call keeps the routes whose service and method match (first letter folded) and, when the call names
a package, whose package is the same. These lookups go through `index.providers` once a key and are charged, with the facts they
read, to `MAX_HTTP_WORK`. Coarse facts make none of it.

The accepted gap (the plan's Decision 3). A supertype, and a field or member it declares, is named in another file, so it
is resolved in that file's scope, whose imports are not this file's wanted keys. Such an edge is refreshed when this file
or the named file changes, and may stay stale when only a third file changes, until `graph build --full`. The same holds
for a TypeScript or JavaScript barrel's own imports, and for the imports of a supertype's file (the barrel gap).

It imports only `graph_model`, `graph_bind`, `graph_http`, `graph_pages_csharp` and `graph_select`, and the parser worker does not import it.
"""

from __future__ import annotations

import re
from collections import Counter
from collections.abc import Callable, Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass, replace
from functools import partial
from itertools import chain
from typing import Protocol

from agentflow.graph_bind import AS_VIEW, ENTITY_SETS, MANAGERS, VIEW_VERBS, gated, is_abstract_type, python_abstract
from agentflow.graph_http import (CALL, HTTP, MSG, HTTP_CANDIDATES, ROUTES_PER_CALL, SEGMENT_LOOKUPS, call_template, code_template,
                                  match, seg_keys, signature, split_key, template_parts)
from agentflow.graph_model import (JS_LANGS, MAX_CALLS, MSG_NAME, PRISMA_PREFIX, ROUTE_METHODS, SIGNATURE_MAX, Bind, Call, CallSite,
                                   Def, Edge, Endpoint, Facts, Import, Node, Part, Ref, Route, Wire, call_want, gw_key, module, node_id,
                                   proto_candidates, rpc_path_ok, text)
from agentflow.graph_pages_csharp import controller_paths, expand_convention, view_paths
from agentflow.graph_select import is_test, language

_JS_SUFFIXES = ("", ".ts", ".tsx", ".js", ".jsx", ".mjs", ".cjs", "/index.ts", "/index.tsx", "/index.js")
NAMESPACE_LANGS = ("java", "csharp")  # resolved by namespace and type keys
MAX_SAME_NAME = 8  # the most files that define one name and still get an edge for it
MAX_LOOKUPS = 50_000  # distinct provider lookups one Java, C# or Go file's references may make
MAX_GO_SEGMENTS = 32  # a Go import path with more segments names no directory and wants no key
CONST_LOOKUPS = 2000  # distinct `const:` and `wrap:` keys one file's call sites may look up
MAX_HTTP_WORK = 1_000_000  # provider paths read, candidate files visited, routes tabled and scored for one file's calls
HANDLER_WINDOW = 3  # a route's handler may start this many lines below it (an attribute or decorator sits above the method)
CONVENTION_FILES_MAX = 8  # the files that provide `conv:csharp` whose conventions an action is expanded through; more give none
CONVENTION_WORK_MAX = 50_000  # the expansions (actions x conventions) one file's conventional routes may cost; more give none
CONV_KEY = "conv:csharp"  # a file with MVC conventions provides it, a file with conventional actions wants it
INHERIT_DEPTH = 4  # the levels of supertypes a member is looked up in
BARREL_DEPTH = 1  # the files a TypeScript or JavaScript name is followed through when its import's file only re-exports it
MAX_IMPL_FILES = 1000  # the files that name one abstract type in a base list that are read for its implementations
NAME_FALLBACK_MAX = 3  # the most files, and then the most methods, a plain JavaScript call's name may mean and still get edges
# Python names too common to mean one method (the standard library's and the common ORMs' methods); one is split from a string
# because `test_nothing_in_agentflow_can_merge` bans that quoted word outside the modules that may use it
PY_NAME_STOPLIST = frozenset({
    "append", "extend", "insert", "items", "pop", "copy", "format", "strip", "lstrip", "rstrip", "encode", "decode", "lower",
    "upper", "startswith", "endswith", "count", "index", "sort", "setdefault", "discard", "commit", "rollback", "execute",
    "executemany", "fetchone", "fetchall", "fetchmany", "flush", *"refresh merge".split(), "query", "scalar", "scalars", "first",
    "all", "one", "exclude", "order_by", "exists", "readline", "readlines", "writelines", "seek", "tell", "dump", "dumps",
    "load", "loads", "warning", "exception", "critical", "group", "match", "search", "sub"})
NAME_STOPLIST = frozenset({
    "get", "set", "has", "add", "delete", "remove", "clear", "then", "catch", "finally", "map", "filter", "reduce",
    "forEach", "find", "some", "every", "push", "pop", "shift", "unshift", "slice", "splice", "concat", "join",
    "split", "replace", "includes", "indexOf", "keys", "values", "entries", "toString", "valueOf", "send", "save",
    "update", "create", "emit", "on", "off", "once", "log", "error", "warn", "info", "debug", "next", "json", "end",
    "write", "read", "call", "apply", "bind", "init", "run", "start", "stop", "close", "open", "constructor"})  # names too common to mean one method
_METHODS = ("method", "function")
RAZOR_IMPORTS = {".cshtml": "_ViewImports.cshtml", ".razor": "_Imports.razor"}  # the file a Razor file's ancestors share its `@using`s in
_PAGE_HANDLER = re.compile(r"On(?:Get|Post|Put|Delete|Patch)[A-Za-z0-9_]*")  # a Razor Page's handler method, as `<Model>.On<Verb>…`
_GO_PLAIN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")
_GO_VERSION = re.compile(r"v[0-9]+")


class Index(Protocol):
    """What `resolve` knows about the other files of the repository; `graph_build` backs it with the store."""

    def providers(self, key: str) -> Sequence[str]:
        """The paths that provide `key`, sorted."""
        ...

    def facts(self, path: str) -> Facts | None:
        """The stored facts of `path`, or None when it is listed and not parsed."""
        ...


@dataclass(frozen=True)
class _Cand:
    """One file an import may mean: the keys that name it, what is looked up in it and what a ref's head consumes."""

    keys: tuple[str, ...]  # in priority order; the first key with a provider decides
    name: str  # "" = the module itself; else a name looked up in the file
    consumed: tuple[str, ...]  # the leading parts of a ref that this binding takes; () binds nothing


@dataclass(frozen=True)
class _Plan:
    cands: tuple[_Cand, ...]  # most specific first
    first_only: bool  # only the first candidate with a provider counts (a from-import's submodule or its package)


# --- keys ---


def _normalise(parts: Sequence[str]) -> list[str] | None:
    """`parts` joined as a relative path with `.` and empty segments dropped and `..` applied, or None past the root."""
    out: list[str] = []
    for part in parts:
        if part in ("", "."):
            continue
        if part == "..":
            if not out:
                return None
            out.pop()
        else:
            out.append(part)
    return out


def _directories(path: str) -> list[str]:
    return path.split("/")[:-1]


def _plain(part: str) -> bool:
    return part.isascii() and part.isidentifier()


def _python_keys(path: str) -> set[str]:
    """`py:` keys: every dotted suffix of the file's module path that names importable segments only."""
    *directories, name = path.split("/")
    if not name.endswith(".py"):
        return set()
    stem = name[:-3]
    parts = directories if stem == "__init__" else [*directories, stem]
    keys: set[str] = set()
    for start in range(len(parts) - 1, -1, -1):
        if not _plain(parts[start]):
            break
        keys.add("py:" + ".".join(parts[start:]))
    return keys


def protofile_keys(path: str) -> frozenset[str]:
    """`protofile:` keys: every suffix of the path made of whole segments, as a proto import names a file."""
    parts = path.split("/")
    return frozenset("protofile:" + "/".join(parts[k:]) for k in range(len(parts)))


def _route_signature(route: Route) -> str:
    """A route node's signature: an HTTP operation's operationId in front of its own (`getUser: GET /users/{id}`), so
    `graph query` finds it by that name; an RPC's signature already starts with its method."""
    if route.kind == "http" and route.name:
        return text(f"{route.name}: {route.signature}", SIGNATURE_MAX)
    return route.signature


def route_key(route: Route) -> str:
    """The key a route is found by: `http:<METHOD>:<template>`, `grpc:<path>` for an RPC, `screen:<path>` for a screen,
    `msg:<name>` for a message consumer."""
    if route.kind == "screen":
        return f"screen:{route.path}"
    if route.kind == "msg":
        return f"msg:{route.path}"
    return f"http:{route.method}:{route.path}" if route.kind == "http" else f"grpc:{route.path}"


def _http_routes(facts: Facts) -> list[tuple[str, str, str]]:
    """`(key, method, template)` of each HTTP route of `facts` whose key passes `split_key`, in order."""
    out = []
    for route in facts.routes:
        if route.kind == "http":
            key = route_key(route)
            pair = split_key(key, HTTP)
            if pair is not None:
                out.append((key, *pair))
    return out


def convention_routes(path: str, facts: Facts, index: Index) -> list[tuple[Route, str]]:
    """`(route, the action's definition name)` of each conventional route the `Action`s of `facts` answer at, through
    each `Convention` of the files that provide `conv:csharp` (and of `path` itself): at most `CONVENTION_FILES_MAX`
    files, sorted, and none past it. A route is `http`, its path the written one's key template, deduplicated by method
    and path, in the order actions, conventions, variants. A file with no action never reads the index."""
    if not facts.actions:
        return []
    sources = {*index.providers(CONV_KEY)}
    if facts.conventions:
        sources.add(path)
    if len(sources) > CONVENTION_FILES_MAX:
        return []
    ordered = sorted(sources)
    cache = getattr(index, "conv_cache", None)  # the build's memo: a controller is expanded once, not once per caller
    cache_key = (path, tuple(ordered))
    if cache is not None:
        hit = cache.get(cache_key)
        if hit is not None and hit[0] is facts:
            return hit[1]
    pairs = []
    for source in ordered:
        other = facts if source == path else index.facts(source)
        pairs += other.conventions if other is not None else ()
    if len(pairs) * len(facts.actions) > CONVENTION_WORK_MAX:
        return []  # too many expansions for one file: none, like too many source files
    found: dict[tuple[str, str], tuple[Route, str]] = {}
    for convention in pairs:
        for action in facts.actions:
            for written in expand_convention(convention.template, action.area, action.controller, action.action,
                                             convention_area=convention.area):
                template = code_template(written)
                if template is not None and (action.method, template) not in found:
                    route = Route("http", action.method, template, "", action.line, signature(action.method, written), "")
                    found[(action.method, template)] = (route, f"{action.controller}.{action.action}")
    result = list(found.values())
    if cache is not None:
        if len(cache) >= 256:
            cache.clear()
        cache[cache_key] = (facts, result)
    return result


def derived_keys(path: str, facts: Facts, index: Index) -> frozenset[str]:
    """The `http:` key and the `httpseg:` keys of each of the file's `convention_routes`, and the `grpc:` and `grpcm:` keys of
    each code `rpc` route that no proto route answers (`_rpc_shadows`): provided by the file, but made from other files, so a
    build stores them after resolving the file (`graph_build`)."""
    keys: set[str] = set()
    for route_path, protos in _rpc_shadows(path, facts, index).items():
        if not protos:
            keys.update((f"grpc:{route_path}", _grpcm(route_path)))
    for route, _ in convention_routes(path, facts, index):
        key = route_key(route)
        pair = split_key(key, HTTP)
        if pair is not None:
            keys.add(key)
            keys.update(seg_keys(pair[1]))
    return frozenset(keys)


def _family(lang: str) -> str | None:
    """The language family whose constants and wrappers a file's call sites may use: C#, or TypeScript and JavaScript."""
    if lang == "csharp":
        return "csharp"
    return "js" if lang in JS_LANGS else None


def _const_key(family: str, name: str) -> str:
    return f"const:{family}:{name}"


def _wrap_key(family: str, name: str, arity: int) -> str:
    return f"wrap:{family}:{name}/{arity}"


def _site_keys(family: str, facts: Facts) -> set[str]:
    """The `const:` key of each constant and the `wrap:` key of each arity of each wrapper that `facts` defines."""
    keys = {_const_key(family, c.name) for c in facts.consts}
    for w in facts.wrappers:
        keys.update(_wrap_key(family, w.name, n) for n in range(w.min_args, w.max_args + 1))
    return keys


def _site_wants(family: str, facts: Facts) -> set[str]:
    """The `const:` key of each constant a call site names (a reference, or a name of a helper) and the `wrap:` key of each
    wrapper call."""
    keys: set[str] = set()
    for site in facts.sites:
        if not site.client:
            keys.add(_wrap_key(family, site.name, len(site.args)))
        for arg in site.args:
            for part in arg.parts:
                if part.kind == "ref":
                    keys.add(_const_key(family, part.text))
                elif part.kind == "helper":
                    keys.update(_const_key(family, name) for name in part.text.split(","))
    return keys


@dataclass(frozen=True)
class Resolved:
    """The calls a file's call sites resolve to, and the sites that did not."""

    calls: tuple[Call, ...]
    unresolved: int  # a site that names a client or a wrapper and gives no call (counted as `calls_unresolved`)
    no_client: int = 0  # a site of no wrapper whose argument is a path constant (counted as `calls_no_client`)


def _texts(parts: Sequence[Part]) -> list[str | None]:
    return [None if p.kind == "hole" else p.text for p in parts]


class _Sites:
    """One file's call sites resolved against the other files' constants and wrappers. Every lookup is memoised, and each
    distinct key costs one of `CONST_LOOKUPS`."""

    def __init__(self, path: str, facts: Facts, index: Index, family: str) -> None:
        self.path = path
        self.facts = facts
        self.index = index
        self.family = family
        self.own = _site_keys(family, facts)  # the file's own keys: the index may not hold them yet
        self.keys: dict[str, list[str]] = {}
        self.files: dict[str, Facts | None] = {path: facts}
        self.consts: dict[str, tuple[str, str] | None] = {}

    def providers(self, key: str) -> list[str]:
        found = self.keys.get(key)
        if found is None:
            if len(self.keys) >= CONST_LOOKUPS:
                raise _Spent
            files = set(self.index.providers(key))
            if key in self.own:
                files.add(self.path)
            found = self.keys[key] = sorted(files)
        return found

    def facts_of(self, file: str) -> Facts | None:
        if file not in self.files:
            self.files[file] = self.index.facts(file)
        return self.files[file]

    def const(self, name: str) -> tuple[str, str] | None:
        """`(value, shape)` of the constant `name` when 1 to `MAX_SAME_NAME` files define it, each once, all alike."""
        if name in self.consts:
            return self.consts[name]
        found = self.providers(_const_key(self.family, name))
        values: set[tuple[str, str]] = set()
        if 0 < len(found) <= MAX_SAME_NAME:
            for file in found:
                other = self.facts_of(file)
                mine = [c for c in other.consts if c.name == name] if other is not None else []
                if len(mine) != 1:
                    values.clear()
                    break
                values.add((mine[0].value, mine[0].shape))
        self.consts[name] = next(iter(values)) if len(values) == 1 else None
        return self.consts[name]

    def argument(self, parts: Sequence[Part]) -> tuple[list[str | None], bool] | None:
        """The argument's parts as literal text (None for a hole), and whether a reference or helper stood for a `path`
        constant; None when a helper does not name exactly one `path` constant."""
        out: list[str | None] = []
        path_const = False
        for part in parts:
            if part.kind == "text":
                out.append(part.text)
            elif part.kind == "ref":
                got = self.const(part.text)
                if got is None:
                    out.append(None)
                else:
                    path_const = path_const or got[1] == "path"
                    out.extend(_texts(template_parts(got[0])))
            elif part.kind == "helper":
                paths = [got for got in (self.const(name) for name in part.text.split(",")) if got is not None and got[1] == "path"]
                if len(paths) != 1:
                    return None
                path_const = True
                out.append(None)
                out.extend(_texts(template_parts(paths[0][0])))
            else:
                out.append(None)
        return out, path_const

    def call(self, site: CallSite) -> Call | str | None:
        """The call of `site`; `"unresolved"` or `"no_client"` for a site that counts; None for one that is nothing."""
        if site.client:
            verb, arg = site.client, (site.args[0] if site.args else None)
        else:
            arity = len(site.args)
            found = self.providers(_wrap_key(self.family, site.name, arity))
            if not found:
                for each in site.args:  # a library's method: no call, but one that held a path constant is counted
                    got = self.argument(each.parts)
                    if got is not None and got[1] and call_template(got[0]) is not None:
                        return "no_client"
                return None
            picks: set[tuple[int, str]] = set()
            if len(found) <= MAX_SAME_NAME:
                for file in found:
                    other = self.facts_of(file)
                    picks.update((w.index, w.verb) for w in (other.wrappers if other is not None else ())
                                 if w.name == site.name and w.min_args <= arity <= w.max_args)
            if len(picks) != 1:
                return "unresolved"
            position, verb = next(iter(picks))
            arg = next((a for a in site.args if a.index == position), None)
        if arg is None or verb not in ROUTE_METHODS or (verb == "ANY" and self.family == "csharp"):
            return "unresolved"
        got = self.argument(arg.parts)
        template = call_template(got[0]) if got is not None else None
        return "unresolved" if template is None else Call(verb, template, site.line, "client")


def resolved_calls(path: str, facts: Facts, index: Index) -> Resolved:
    """The calls `facts`' call sites make once the constants and wrappers of the other files (and this one) are known: a
    client call's path with its references filled in, and a call of a wrapper as the wrapper's own client call. A reference
    no file defines once, alike, is a hole. Pure over `facts` and `index`; at most `CONST_LOOKUPS` distinct keys are looked
    up (the sites that need more count as unresolved) and the calls are cut at `MAX_CALLS` with the file's own."""
    family = _family(facts.lang)
    if family is None or not facts.sites:
        return Resolved((), 0, 0)
    sites = _Sites(path, facts, index, family)
    calls: list[Call] = []
    unresolved = no_client = 0
    for site in facts.sites:
        try:
            got = sites.call(site)
        except _Spent:
            got = "unresolved"
        if isinstance(got, Call):
            calls.append(got)
        elif got == "unresolved":
            unresolved += 1
        elif got == "no_client":
            no_client += 1
    return Resolved(tuple(calls[:max(MAX_CALLS - len(facts.calls), 0)]), unresolved, no_client)


def derived_wants(path: str, facts: Facts, index: Index, resolved: Resolved | None = None) -> frozenset[str]:
    """The `call:` key and the `httpseg:` keys of each call the file's call sites resolve to: wanted by the file, but made
    from other files, so a build stores them after resolving the file (`graph_build`)."""
    if resolved is None:
        resolved = resolved_calls(path, facts, index)
    keys: set[str] = set()
    for call in resolved.calls:
        key = f"{CALL}{call.method}:{call.path}"
        pair = split_key(key, CALL)
        if pair is not None:
            keys.add(key)
            keys.update(seg_keys(pair[1], last=SEGMENT_LOOKUPS))
    return frozenset(keys)


def _http_calls(facts: Facts) -> list[tuple[str, str, str]]:
    """`(key, method, template)` of each distinct call of `facts` whose `call:` key passes `split_key`, sorted."""
    out = set()
    for call in facts.calls:
        if call.kind != "http":
            continue
        key = f"{CALL}{call.method}:{call.path}"
        pair = split_key(key, CALL)
        if pair is not None:
            out.add((key, *pair))
    return sorted(out)


def _rpc_parts(path: str) -> tuple[str, str, str]:
    """`(package, service, method)` of a checked `[<package>.]<Service>/<Method>`."""
    owner, _, method = path.partition("/")
    package, _, service = owner.rpartition(".")
    return package, service, method


def _fold(method: str) -> str:
    """The method name with its first letter lower-cased, as the generated Node client writes it."""
    return method[:1].lower() + method[1:]


def _grpcm(path: str) -> str:
    """The lookup key of a gRPC method: `grpcm:<Service>/<method>`, with no package."""
    _, service, method = _rpc_parts(path)
    return f"grpcm:{service}/{_fold(method)}"


def _msg_calls(facts: Facts) -> list[Call]:
    """The message and gRPC calls of `facts` whose name still passes its grammar, in order."""
    return [c for c in facts.calls if (c.kind == "msg" and MSG_NAME.fullmatch(c.path)) or (c.kind == "grpc" and rpc_path_ok(c.path))]


def _code_rpc(facts: Facts) -> list[Route]:
    """The `rpc` routes a code file declares (a server's override or decorated method), never a proto file's."""
    return [r for r in facts.routes if r.kind == "rpc" and facts.lang != "proto" and rpc_path_ok(r.path)]


class _Routes:
    """The routes of other files that one file's messages, gRPC calls and servers look up, for one resolution. Every lookup
    is memoised, goes through `index.providers` once a key, and is charged with the facts it reads to `MAX_HTTP_WORK`
    (`_Spent` past it)."""

    def __init__(self, path: str, index: Index) -> None:
        self.path, self.index = path, index
        self.work = 0
        self.providers_of: dict[str, Sequence[str]] = {}
        self.facts_of: dict[str, Facts | None] = {}
        self.rpcs: dict[tuple[str, bool], list[tuple[str, str]]] = {}

    def spend(self, units: int) -> None:
        if self.work + units > MAX_HTTP_WORK:
            raise _Spent
        self.work += units

    def providers(self, key: str) -> Sequence[str]:
        found = self.providers_of.get(key)
        if found is None:
            found = self.providers_of[key] = self.index.providers(key)
            self.spend(len(found) + 1)
        return found

    def facts(self, file: str) -> Facts | None:
        if file not in self.facts_of:
            self.facts_of[file] = other = self.index.facts(file)
            self.spend(len(other.routes) + 1 if other is not None else 1)
        return self.facts_of[file]

    def messages(self, name: str) -> list[tuple[str, str]]:
        """`(file, key)` of the consumers of `name` in the repository, this file included: at most `ROUTES_PER_CALL`, by path."""
        key = f"{MSG}{name}"
        return [(file, key) for file in sorted(self.providers(key))[:ROUTES_PER_CALL]]

    def rpc(self, path: str, *, proto_only: bool) -> list[tuple[str, str]]:
        """`(file, route key)` of each `rpc` route of another file with the service and the method of `path` (the first letter
        folded), and its package when `path` names one: at most `ROUTES_PER_CALL`. A proto route answers before a code
        route does; `proto_only` keeps proto routes alone."""
        memo = (path, proto_only)
        if memo not in self.rpcs:
            package, service, method = _rpc_parts(path)
            found: list[tuple[str, str, bool]] = []
            for file in sorted(self.providers(_grpcm(path))):
                other = self.facts(file) if file != self.path else None
                for route in other.routes if other is not None else ():
                    if route.kind != "rpc" or not rpc_path_ok(route.path):
                        continue
                    there, name, called = _rpc_parts(route.path)
                    if name == service and _fold(called) == _fold(method) and (not package or there == package):
                        found.append((file, route_key(route), other.lang == "proto"))
            protos = [(file, key) for file, key, proto in found if proto]
            kept = protos if protos or proto_only else [(file, key) for file, key, _ in found]
            self.rpcs[memo] = list(dict.fromkeys(kept))[:ROUTES_PER_CALL]
        return self.rpcs[memo]


def _rpc_shadows(path: str, facts: Facts, index: Index, routes: _Routes | None = None) -> dict[str, list[tuple[str, str]]]:
    """For each distinct code `rpc` route path of `facts`, the proto routes `(file, key)` that answer it (the same service and
    method, first letter folded, any package): when there are some the code route has no node and no keys. A route the
    budget did not reach is left out, and has neither."""
    found: dict[str, list[tuple[str, str]]] = {}
    mine = _code_rpc(facts)
    if mine:
        routes = routes or _Routes(path, index)
        try:
            for route in mine:
                if route.path not in found:
                    found[route.path] = routes.rpc(route.path, proto_only=True)
        except _Spent:
            pass
    return found


def _method_key(name: str, family: str = "js") -> str:
    return f"method:{family}:{name}"


def _js_methods(facts: Facts) -> list[Def]:
    """The `method` definitions `C.m` of a file (one segment after the class), `constructor` left out."""
    return [d for d in facts.defs if d.kind == "method" and d.name.count(".") == 1 and not d.name.endswith(".constructor")]


def _dunder(name: str) -> bool:
    return len(name) > 4 and name.startswith("__") and name.endswith("__")


def _py_methods(facts: Facts) -> list[Def]:
    """The `method` definitions `C.m` of a Python file (one segment after the class), dunder methods left out."""
    return [d for d in facts.defs if d.kind == "method" and d.name.count(".") == 1 and not _dunder(d.name.rpartition(".")[2])]


def _bound_heads(facts: Facts) -> frozenset[str]:
    """The names a Python file's imports and own top-level definitions bind: a call headed by one is no untyped receiver."""
    return frozenset({i.alias for i in facts.imports if i.alias} | {d.name for d in facts.defs if "." not in d.name})


def fallback_name(ref: Ref, lang: str = "javascript", bound: Collection[str] = ()) -> str | None:
    """The method name a plain call ref falls back on: its last segment, when the ref has two segments or more, its `how` is
    `call` and the name is not on `NAME_STOPLIST`; else None. For `python` the head must be `self`, `cls` or a name not in
    `bound` (the file's `_bound_heads`), never `super`, and the name is neither a dunder nor on `PY_NAME_STOPLIST`."""
    parts = ref.name.split(".")
    if ref.how != "call" or len(parts) < 2 or parts[-1] in NAME_STOPLIST:
        return None
    if lang == "python" and (parts[0] == "super" or _dunder(parts[-1]) or parts[-1] in PY_NAME_STOPLIST
                             or parts[0] not in ("self", "cls") and parts[0] in bound):
        return None
    return parts[-1]


def provided(path: str, facts: Facts | None) -> frozenset[str]:
    """The keys other files may resolve to: its path, its module or package names, and its route keys (an HTTP route's
    `http:` key and an `httpseg:` key for each of its literal segments, from code or a contract file)."""
    keys = {f"path:{path}"}
    if facts is None:
        return frozenset(keys)
    if facts.lang == "python":
        keys |= _python_keys(path)
        keys.update(_impl_key("py", _short(r.name)) for r in facts.refs if r.how == "inherit")
        keys.update(_method_key(d.name.rpartition(".")[2], "py") for d in _py_methods(facts))
    if facts.lang == "manifest" and facts.package:
        keys.add(_package_key(facts.ecosystem, facts.package))
    for key, _, template in _http_routes(facts):
        keys.add(key)
        keys.update(seg_keys(template))
    keys.update(route_key(r) for r in facts.routes if r.kind == "msg" and MSG_NAME.fullmatch(r.path))
    family = _family(facts.lang)
    if family is not None:
        keys |= _site_keys(family, facts)
    if facts.lang == "proto":
        keys |= protofile_keys(path)
        keys.update(_grpcm(r.path) for r in facts.routes if r.kind == "rpc" and rpc_path_ok(r.path))  # a server asks for it
        if facts.package:  # a package-less file has routes but no key a link could use
            keys.add(f"proto:{facts.package}")
            keys.update(route_key(r) for r in facts.routes if r.kind == "rpc")
    if facts.lang in NAMESPACE_LANGS:
        keys.add(_ns_key(facts.lang, facts.package))
        keys.update(_type_key(facts.lang, facts.package, d.name) for d in facts.defs if d.kind == "class")
    if facts.lang in JS_LANGS:
        keys.update(_method_key(d.name.rpartition(".")[2]) for d in _js_methods(facts))
        keys.update(_impl_key("js", _short(r.name)) for r in facts.refs if r.how == "inherit")
    if facts.lang == "csharp":
        keys.update(_impl_key(facts.lang, _short(r.name)) for r in facts.refs if r.how == "inherit")
        if facts.conventions:
            keys.add(CONV_KEY)
    if facts.lang == "go" and not _go_test(path):
        directories = _directories(path)
        keys.update(_godir_key(directories[k:]) for k in range(len(directories) or 1))  # a root file: `godir:`
        here = "/".join(directories)
        keys.update(_go_def_key(here, d.name) for d in facts.defs if d.name and "." not in d.name)
    keys |= _domain_provided(facts)
    return frozenset(keys)


# --- Go ---


def _go_test(path: str) -> bool:
    return path.endswith("_test.go")


def _godir_key(parts: Sequence[str]) -> str:
    return "godir:" + "/".join(parts)


def _go_def_key(directory: str, name: str) -> str:
    return f"def:go:{directory}:{name}"


def _go_segments(module: str) -> list[str] | None:
    """The segments of a Go import path, or None when it has an empty, `.` or `..` segment or more than
    `MAX_GO_SEGMENTS` segments (it names no directory)."""
    parts = module.split("/")
    if len(parts) > MAX_GO_SEGMENTS or any(part in ("", ".", "..") for part in parts):
        return None
    return parts


def go_binding(imp: Import) -> str:
    """The name a Go import binds as a qualifier: its alias, else its path's last plain segment (`/vN` dropped), or ""."""
    if imp.name == "*" or imp.alias == "_":
        return ""
    if imp.alias:
        return imp.alias
    parts = imp.module.split("/")
    if len(parts) > 1 and _GO_VERSION.fullmatch(parts[-1]):
        parts.pop()
    return parts[-1] if _GO_PLAIN.fullmatch(parts[-1]) else ""


def go_target(path: str, imp: Import, index: Index) -> str | None:
    """The directory a Go import names: below the `go.mod` whose module is the longest prefix of the import path.

    `""` is the repository root. None when no prefix is a module of this repository (the standard library, another
    module), when two `go.mod` files are equally near, or when the rest would climb past the root.
    """
    parts = _go_segments(imp.module)
    if parts is None:
        return None
    for k in range(len(parts), 0, -1):
        matched, gomod = _provider(path, (_package_key("go", "/".join(parts[:k])),), index)
        if not matched:
            continue
        if gomod is None:
            return None
        target = _normalise([*_directories(gomod), *parts[k:]])
        return None if target is None else "/".join(target)
    return None


def _go_wanted(path: str, facts: Facts) -> set[str]:
    keys = {_godir_key(_directories(path)), "godir:"}
    for imp in facts.imports:
        parts = _go_segments(imp.module)
        if parts is None or imp.alias == "_":
            continue
        keys.update(_package_key("go", "/".join(parts[:k])) for k in range(1, len(parts) + 1))
        keys.update(_godir_key(parts[k:]) for k in range(len(parts)))
    return keys


def _ns_key(lang: str, namespace: str) -> str:
    return f"ns:{lang}:{namespace}"


def _type_key(lang: str, namespace: str, name: str) -> str:
    return f"type:{lang}:{namespace}.{name}" if namespace else f"type:{lang}:{name}"


def _short(name: str) -> str:
    """The last segment of a dotted name."""
    return name.rpartition(".")[2]


def _impl_key(lang: str, short: str) -> str:
    """The key of a type name written in a base list: a file provides it for each base it names, and a file that declares
    an abstract type of that short name wants it, to find the types that implement it."""
    return f"impl:{lang}:{short}"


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


def _abstract_types(facts: Facts) -> list[Def]:
    """The type definitions of a C#, TypeScript, TSX or Python file that cannot be built themselves (an interface, an abstract
    class; in Python a class with a gated `ABC` or `Protocol` base or `ABCMeta` metaclass: `python_abstract`)."""
    if facts.lang == "python":
        inherited: dict[str, list[str]] = {}
        for ref in facts.refs:
            if ref.how == "inherit":
                inherited.setdefault(ref.scope, []).append(ref.name)
        return [d for d in facts.defs if d.kind == "class" and python_abstract(d.signature, inherited.get(d.name, ()), facts.imports)]
    return [d for d in facts.defs if d.kind == "class" and is_abstract_type(facts.lang, d.signature)]


def _own_namespaces(lang: str, package: str) -> list[str]:
    """The namespaces a reference may live in implicitly, nearest first: the package (C#: and each enclosing one)."""
    if lang != "csharp" or not package:
        return [package]
    parts = package.split(".")
    return [".".join(parts[:k]) for k in range(len(parts), 0, -1)]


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


def view_files(path: str, facts: Facts) -> list[tuple[Wire, list[str]]]:
    """`(wire, candidate paths)` of each `view` wire of a C# file: where the view its action returns may be, nearest first
    (`view_paths` for the controller of the action, the action's area and the wire's name, else the action's own)."""
    areas: dict[tuple[str, str], str] = {}
    for action in facts.actions:
        areas.setdefault((action.controller, action.action), action.area)
    out = []
    for wire in facts.wires:
        *owner, action = wire.src.split(".")
        if wire.how == "view" and owner and owner[-1].endswith("Controller") and owner[-1] != "Controller":
            area = areas.get((".".join(owner), action), "")
            out.append((wire, view_paths(path, owner[-1][: -len("Controller")], area, wire.dst or action)))
    return out


def _razor_area(path: str) -> str:
    """The area a Razor file lives in: the directory under the last `Areas` directory above it, else ""."""
    parts = path.split("/")[:-1]
    for i in range(len(parts) - 2, -1, -1):
        if parts[i] == "Areas":
            return parts[i + 1]
    return ""


def _tag_controller(name: str) -> str:
    """The controller (less its `Controller` suffix) of a tag helper's `<C>Controller.<Action>` call, or ""."""
    parts = name.split(".")
    if len(parts) == 2 and parts[0].endswith("Controller") and parts[0] != "Controller":
        return parts[0][: -len("Controller")]
    return ""


def _razor_imports(path: str) -> list[str]:
    """The paths of the shared imports files above a Razor file (`_ViewImports.cshtml` for a `.cshtml`, `_Imports.razor`
    for a `.razor`), in every ancestor directory, the root's first and the nearest last; the file itself is never one."""
    name = RAZOR_IMPORTS.get("." + _basename(path).rpartition(".")[2].lower())
    if name is None:
        return []
    directories = _directories(path)
    found = ["/".join([*directories[:k], name]) for k in range(len(directories) + 1)]
    return [p for p in found if p != path]


def _razor_wanted(path: str, facts: Facts) -> set[str]:
    """What a Razor file's resolution can ask: its ancestors' imports files, its code-behind, the controllers of its tag
    helpers, and the namespaces it reads types in (its own and each `@using`). A namespace only an ancestor's `@using`
    names is not here: a file first declared in it waits for the views' own change or `graph build --full`."""
    keys = {f"path:{p}" for p in _razor_imports(path)}
    keys.add(f"path:{path}.cs")
    area = _razor_area(path)
    for ref in facts.refs:
        controller = _tag_controller(ref.name) if ref.how == "call" else ""
        if controller:
            keys.update(f"path:{p}" for p in controller_paths(path, controller, area))
    keys.update(_ns_key("csharp", ns) for ns in _own_namespaces("csharp", facts.package))
    keys.update(_ns_key("csharp", imp.module) for imp in facts.imports if imp.module)
    return keys


def _package_key(ecosystem: str, name: str) -> str:
    return f"pkg:{ecosystem}/{name}"


def _path_keys(parts: Sequence[str]) -> tuple[str, ...]:
    """The keys of the Python module or package at the directory path `parts`: its `__init__.py`, then its `.py`."""
    joined = "/".join(parts)
    if not parts:
        return ("path:__init__.py",)
    return (f"path:{joined}/__init__.py", f"path:{joined}.py")


def _binding(alias: str) -> tuple[str, ...]:
    return (alias,) if alias else ()


def _python_plan(path: str, imp: Import) -> _Plan | None:
    named = imp.name not in ("", "*")
    if imp.level == 0:
        if named:
            return _Plan(
                (
                    _Cand((f"py:{imp.module}.{imp.name}",), "", _binding(imp.alias)),
                    _Cand((f"py:{imp.module}",), imp.name, _binding(imp.alias)),
                ),
                True,
            )
        parts = imp.module.split(".")
        if imp.alias and imp.name == "" and len(parts) > 1 and imp.alias == parts[0]:  # `import a.b.c` binds `a`
            ladder = tuple(_Cand((f"py:{'.'.join(parts[:k])}",), "", tuple(parts[:k])) for k in range(len(parts), 0, -1))
            return _Plan(ladder, False)
        return _Plan((_Cand((f"py:{imp.module}",), "", _binding(imp.alias)),), True)
    directories = _directories(path)
    up = imp.level - 1
    if up > len(directories):
        return None
    base = directories[: len(directories) - up]
    parts = imp.module.split(".") if imp.module else []
    if not all(_plain(part) for part in parts):
        return None
    module_keys = _path_keys([*base, *parts]) if parts else ("path:" + "/".join([*base, "__init__.py"]),)
    if named and _plain(imp.name):
        return _Plan(
            (
                _Cand(_path_keys([*base, *parts, imp.name]), "", _binding(imp.alias)),
                _Cand(module_keys, imp.name, _binding(imp.alias)),
            ),
            True,
        )
    return _Plan((_Cand(module_keys, imp.name if named else "", _binding(imp.alias)),), True)


def _script_plan(path: str, imp: Import) -> _Plan | None:
    segments = imp.module.split("/")
    if segments[0] not in (".", ".."):
        return None  # a bare specifier is a package, not a file of this repository
    target = _normalise([*_directories(path), *segments])
    if target is None:
        return None
    joined = "/".join(target)
    forms = [joined + suffix for suffix in _JS_SUFFIXES] if joined else [suffix.lstrip("/") for suffix in _JS_SUFFIXES[7:]]
    if joined.endswith(".js") and len(joined) > 3:
        forms += [joined[:-3] + ".ts", joined[:-3] + ".tsx"]
    keys = tuple(dict.fromkeys(f"path:{form}" for form in forms))
    if not imp.alias or imp.name == "default":
        return _Plan((_Cand(keys, "", ()),), True)
    name = "" if imp.name in ("", "*") else imp.name
    return _Plan((_Cand(keys, name, (imp.alias,)),), True)


def npm_package(specifier: str) -> str | None:
    """The npm package a bare JavaScript specifier names (`@scope/name` or the first segment), else None; never raises."""
    segments = specifier.split("/")
    head = segments[0]
    if head in ("", ".", "..") or specifier.startswith("node:"):
        return None
    if head.startswith("@"):
        if len(head) < 2 or len(segments) < 2 or segments[1] in ("", ".", ".."):
            return None
        head = f"{head}/{segments[1]}"
    return module(head)


def _plan(path: str, lang: str, imp: Import) -> _Plan | None:
    if lang == "python":
        return _python_plan(path, imp)
    if lang in JS_LANGS:
        return _script_plan(path, imp)
    if lang == "proto":
        return _Plan((_Cand((f"protofile:{imp.module}",), "", ()),), True)
    return None


def _link_key(path: str, target: str) -> str | None:
    parts = _normalise([*_directories(path), *target.split("/")])
    return f"path:{'/'.join(parts)}" if parts else None


def wanted(path: str, facts: Facts) -> frozenset[str]:
    """Every key this file's imports and links could resolve to; empty for a file with neither."""
    keys: set[str] = set()
    for imp in facts.imports:
        plan = _plan(path, facts.lang, imp)
        if plan is not None:
            for cand in plan.cands:
                keys.update(cand.keys)
        elif facts.lang in JS_LANGS:
            package = npm_package(imp.module)
            if package is not None:
                keys.add(_package_key("npm", package))
    if facts.lang == "markdown":
        for link in facts.links:
            key = _link_key(path, link.target)
            if key is not None:
                keys.add(key)
    if facts.lang == "manifest":
        for link in facts.links:
            key = _link_key(path, link.target)
            if key is not None:
                keys.add(key)
    if facts.lang in NAMESPACE_LANGS:
        keys |= _namespace_wanted(facts)
    if facts.lang == "csharp":
        keys.update(_impl_key(facts.lang, _short(d.name)) for d in _abstract_types(facts))
        if facts.actions:
            keys.add(CONV_KEY)
        for _, candidates in view_files(path, facts):
            keys.update(f"path:{p}" for p in candidates)
    if facts.lang == "razor":
        keys |= _razor_wanted(path, facts)
    if facts.lang in JS_LANGS:
        keys.update(_impl_key("js", _short(d.name)) for d in _abstract_types(facts))
    if facts.lang == "python":
        keys.update(_impl_key("py", _short(d.name)) for d in _abstract_types(facts))
        bound = _bound_heads(facts)
        keys.update(_method_key(name, "py") for name in (fallback_name(ref, "python", bound) for ref in facts.refs) if name is not None)
    if facts.lang == "javascript":
        keys.update(_method_key(name) for name in (fallback_name(ref) for ref in facts.refs) if name is not None)
    if facts.lang == "go":
        keys |= _go_wanted(path, facts)
    if facts.lang == "proto":
        for name in dict.fromkeys(ref.name for ref in facts.refs):  # once a type name, however often it is written
            keys.update(f"proto:{c}" for c in proto_candidates(name, facts.package))
    for key, _, template in _http_calls(facts):
        keys.add(key)
        keys.update(seg_keys(template, last=SEGMENT_LOOKUPS))
    family = _family(facts.lang)
    if family is not None:
        keys |= _site_wants(family, facts)
    for call in _msg_calls(facts):
        keys.add(call_want(call))
        keys.add(f"{MSG}{call.path}" if call.kind == "msg" else _grpcm(call.path))
    keys.update(_grpcm(route.path) for route in _code_rpc(facts))
    keys |= _domain_wanted(facts)
    return frozenset(keys)


# --- choosing a provider ---


def _shared(a: Sequence[str], b: Sequence[str]) -> int:
    count = 0
    for left, right in zip(a, b):
        if left != right:
            break
        count += 1
    return count


def _choose(path: str, found: Sequence[str]) -> str | None:
    """The one provider nearest `path`, or None when two are equally near."""
    if len(found) == 1:
        return found[0]
    here = _directories(path)
    scored = sorted(((_shared(here, _directories(p)), p) for p in found), reverse=True)
    if scored[0][0] == scored[1][0]:
        return None
    return scored[0][1]


def _provider(path: str, keys: Sequence[str], index: Index) -> tuple[bool, str | None]:
    """`(matched, file)`: whether any key had a provider other than `path`, and the one chosen (None when ambiguous)."""
    for key in keys:
        found = sorted({p for p in index.providers(key) if p != path})
        if found:
            return True, _choose(path, found)
    return False, None


class _Spent(Exception):
    """Raised when one file's references have made `MAX_LOOKUPS` distinct provider lookups."""


class _Lookups:
    """`Index` for one Java, C# or Go file's resolution: `providers` memoised, and once `charged` is set (the references'
    turn) each distinct key asked counts, `_Spent` being raised past `MAX_LOOKUPS`."""

    def __init__(self, index: Index) -> None:
        self.index = index
        self.memo: dict[str, Sequence[str]] = {}
        self.read: dict[str, Facts | None] = {}
        self.spent = 0
        self.charged = False

    def providers(self, key: str) -> Sequence[str]:
        found = self.memo.get(key)
        if found is None:
            if self.charged:
                if self.spent >= MAX_LOOKUPS:
                    raise _Spent
                self.spent += 1
            found = self.memo[key] = self.index.providers(key)
        return found

    def spend(self) -> None:
        """Charge one unit of work that is not a new key (one barrel import visited), like a new key."""
        if self.charged:
            if self.spent >= MAX_LOOKUPS:
                raise _Spent
            self.spent += 1

    def facts(self, path: str) -> Facts | None:
        """The facts of `path`, read from the index once per file's resolution."""
        if path not in self.read:
            self.read[path] = self.index.facts(path)
        return self.read[path]

    def others(self, key: str, path: str) -> bool:
        """Whether a file other than `path` provides `key`."""
        return any(p != path for p in self.providers(key))


class _FileEdges:
    """The edges and nodes one file's resolution makes, and the rules every edge follows: one edge per `(src, dst, kind)`
    (the first confidence stays), none onto itself, every one `heuristic` when `coarse`, a `link` only for at most
    `MAX_SAME_NAME` targets. `nodes` is the caller's dict, kept as given; `me` is the file's own node id."""

    def __init__(self, repo_id: str, path: str, own: Mapping[str, Def], coarse: bool, me: str,
                 nodes: dict[str, Node]) -> None:
        self.repo_id = repo_id
        self.path = path
        self.own = own
        self.coarse = coarse
        self.me = me
        self.nodes = nodes
        self.edges: dict[tuple[str, str, str], Edge] = {}

    def add(self, src: str, dst: str, kind: str, confidence: str) -> None:
        if src != dst:
            self.edges.setdefault((src, dst, kind),
                                  Edge(src, dst, kind, "heuristic" if self.coarse else confidence, self.path))

    def target(self, file: str) -> str:
        return node_id(self.repo_id, _kind_of(file), file)

    def scope(self, ref: Ref) -> str:
        return node_id(self.repo_id, "symbol", self.path, ref.scope) if ref.scope in self.own else self.me

    def symbol(self, file: str, name: str) -> str:
        return node_id(self.repo_id, "symbol", file, name)

    def state(self, name: str) -> str:
        return node_id(self.repo_id, "state", self.path, name)

    def link(self, src: str, kind: str, hits: Sequence[tuple[str, str]], confidence: str = "exact") -> None:
        found = list(dict.fromkeys(hits))
        if 0 < len(found) <= MAX_SAME_NAME:
            for file, name in found:
                self.add(src, self.symbol(file, name), kind, confidence if len(found) == 1 else "heuristic")

    def result(self) -> tuple[list[Node], list[Edge]]:
        return (sorted(self.nodes.values(), key=lambda n: n.id),
                sorted(self.edges.values(), key=lambda e: (e.src, e.dst, e.kind)))


def _run_passes(passes: Iterable[Callable[[], None]]) -> None:
    """Run each pass; one that spends the lookup budget stops itself, and the next still runs."""
    for p in passes:
        try:
            p()
        except _Spent:
            pass  # the edges so far stay; the rest of this file's code edges are not resolved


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


# --- nodes ---


def _kind_of(path: str, lang: str | None = None) -> str:
    return "doc" if (lang or language(path)) == "markdown" else "file"


def _basename(path: str) -> str:
    return path.rpartition("/")[2]


def file_node(repo_id: str, path: str, lang: str | None) -> Node:
    """The node of a path that is listed and not parsed: a `doc` for Markdown, else a `file`; line 1, end 1, no text."""
    kind = _kind_of(path, lang)
    return Node(node_id(repo_id, kind, path), kind, _basename(path), path, 1, 1, "human" if kind == "doc" else "code", "", "")


def _defs_by_name(defs: Sequence[Def]) -> dict[str, Def]:
    out: dict[str, Def] = {}
    for d in sorted(defs, key=lambda d: d.line):
        out.setdefault(d.name, d)
    return out


def _section_names(facts: Facts) -> list[str]:
    seen: set[tuple[str, str]] = set()
    names: list[str] = []
    for section in facts.sections:
        key = (section.kind, section.title)
        names.append(section.title if key not in seen else f"{section.title}:{section.line}")
        seen.add(key)
    return names


def _own_nodes(repo_id: str, path: str, facts: Facts, defs: dict[str, Def]) -> list[Node]:
    kind = _kind_of(path, facts.lang)
    trust = "human" if kind == "doc" else "code"
    status = f"Status: {facts.status}" if kind == "doc" and facts.status else ""  # a document's `Status:` line
    nodes = [Node(node_id(repo_id, kind, path), kind, _basename(path), path, 1, 1, trust, status, facts.doc)]
    for d in defs.values():
        nodes.append(Node(node_id(repo_id, "symbol", path, d.name), "symbol", d.name, path, d.line, d.end, "code", d.signature, d.doc))
    for section, name in zip(facts.sections, _section_names(facts)):
        nodes.append(Node(node_id(repo_id, section.kind, path, name), section.kind, section.title, path, section.line, section.end, "human", "", section.text))
    if facts.lang == "manifest":
        if facts.package:
            nodes.append(Node(node_id(repo_id, "package", path, facts.package), "package", facts.package, path, 1, 1, "code", "", ""))
            key = _package_key(facts.ecosystem, facts.package)
            nodes.append(Node(node_id(repo_id, "provides", path, key), "provides", key, path, 1, 1, "code", "", ""))
        for dep in facts.deps:
            key = _package_key(facts.ecosystem, dep.name)
            nodes.append(Node(node_id(repo_id, "needs", path, key), "needs", key, path, 1, 1, "code", dep.spec, ""))
    for route in facts.routes:
        key = route_key(route)
        nodes.append(Node(node_id(repo_id, "route", path, key), "route", key, path, route.line, route.line, "code",
                          _route_signature(route), route.doc))
    for endpoint in facts.endpoints:  # an Envoy file's routes: a gateway's public prefix, names only
        key = gw_key(endpoint.match, endpoint.prefix)
        nodes.append(Node(node_id(repo_id, "route", path, key), "route", key, path, endpoint.line, endpoint.line, "code",
                          endpoint_signature(endpoint), ""))
    return nodes


def endpoint_signature(endpoint: Endpoint) -> str:
    """`prefix /v1/b-x -> bff-service /v1/bff-x`: how the gateway matches, where it sends and what it rewrites to."""
    return f"{endpoint.match} {endpoint.prefix} -> {endpoint.cluster}" + (f" {endpoint.rewrite}" if endpoint.rewrite else "")


# --- edges ---


def _lookup(index: Index, cache: dict[str, dict[str, Def]], file: str) -> dict[str, Def]:
    if file not in cache:
        found = index.facts(file)
        cache[file] = _defs_by_name(found.defs) if found is not None else {}
    return cache[file]


def _hit(defs: dict[str, Def], name: str, rest: Sequence[str], least: int) -> str | None:
    """The longest `name.rest[:j]` (`j` from `len(rest)` down to `least`) that `defs` has."""
    for j in range(len(rest), least - 1, -1):
        wanted_name = ".".join([name, *rest[:j]]) if name else ".".join(rest[:j])
        if wanted_name and wanted_name in defs:
            return wanted_name
    return None


def _reference_target(
    ref_name: str, path: str, own: dict[str, Def], bound: dict[str, list[tuple[_Cand, str]]], index: Index, cache: dict[str, dict[str, Def]]
) -> tuple[str, str] | None:
    parts = ref_name.split(".")
    options = bound.get(parts[0])
    if options is None:
        for k in range(len(parts), 0, -1):
            name = ".".join(parts[:k])
            if name in own:
                return path, name
        return None
    for cand, file in options:
        if parts[: len(cand.consumed)] != list(cand.consumed):
            continue
        rest = parts[len(cand.consumed) :]
        found = _hit(_lookup(index, cache, file), cand.name, rest, 0 if cand.name else 1)
        if found is not None:
            return file, found
    return None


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


def enclosing_type(scope: str, own: Mapping[str, Def]) -> str:
    """The type that owns the definition `scope`: `scope` itself for a type, the nearest type among its dotted prefixes
    for a method or a function, and "" for a scope the file does not define or that no type owns."""
    found = own.get(scope)
    if found is None:
        return ""
    if found.kind == "class":
        return scope
    parts = scope.split(".")
    for k in range(len(parts) - 1, 0, -1):
        outer = own.get(".".join(parts[:k]))
        if outer is not None and outer.kind == "class":
            return outer.name
    return ""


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


def _climb(supers: Callable[[str, str], Sequence[tuple[str, str]]], groups: Sequence[Sequence[tuple[str, str]]],
           find: Callable[[Sequence[tuple[str, str]]], list], roots: Sequence[tuple[str, str]] | None = None) -> list:
    """What `find` returns for the first of `groups` it finds something in, else for the first level of supertypes (`supers`
    of `roots`, by default of every type of `groups`) it finds something in, breadth-first, up to `INHERIT_DEPTH` levels,
    no type twice."""
    seen: set[tuple[str, str]] = set()
    for group in groups:
        found = find(group)
        if found:
            return found
        seen.update(group)
    frontier = list(dict.fromkeys(roots if roots is not None else (t for group in groups for t in group)))
    seen.update(frontier)
    for _ in range(INHERIT_DEPTH):
        level = []
        for file, name in frontier:
            for above in supers(file, name):
                if above not in seen:
                    seen.add(above)
                    level.append(above)
        if not level:
            break
        found = find(level)
        if found:
            return found
        frontier = level
    return []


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


class ScriptScope:
    """The names one file can see through its imports: its own definitions, its import bindings and one barrel hop (the
    plan's Decision 10), with every lookup past the file's own imports charged to the file's budget (`lookups`).

    It is the import loop of `resolve`, for every language with `_plan`s (Python, TypeScript and JavaScript, proto). The
    imports' own provider lookups of the file `resolve` runs on are made when the scope is built, before `lookups.charged`
    is set, so they are free. With `own_file=False` (a supertype's or a barrel's file, whose imports are not this file's
    wanted keys: the accepted gap) each of them is charged. `imported` holds the file each import names, `bound` the
    import bindings.
    """

    def __init__(self, path: str, facts: Facts, index: Index, lookups: _Lookups, *, own_file: bool = True) -> None:
        self.path = path
        self.facts = facts
        self.lookups = lookups
        self.own = _defs_by_name(facts.defs)
        self.imported: list[str] = []
        self.bound: dict[str, list[tuple[_Cand, str]]] = {}
        self.fields: dict[tuple[str, str], Bind] = {}  # `(owner, name)` of the first field bind of each
        self.locals: dict[tuple[str, str], Bind] = {}  # the same for the parameters and local variables
        self._index = index
        self._files: list[tuple[Import, str]] = []  # each import, with the file it names
        self._cache: dict[str, dict[str, Def]] = {}
        self._scopes: dict[str, ScriptScope | None] = {path: self}
        self._supers: dict[tuple[str, str], list[tuple[str, str]]] = {}
        self._symbols: dict[str, list[tuple[str, str]]] = {}
        for bind in facts.binds:
            (self.fields if bind.how == "field" else self.locals).setdefault((bind.owner, bind.name), bind)
        charged = lookups.charged
        lookups.charged = charged or not own_file
        try:
            for imp in facts.imports:
                plan = _plan(path, facts.lang, imp)
                if plan is None:
                    continue
                chosen: list[tuple[_Cand, str]] = []
                for cand in plan.cands:
                    matched, file = _provider(path, cand.keys, lookups)
                    if matched and file is None:
                        break  # an ambiguous provider is no edge, and no weaker reading either
                    if file is not None:
                        chosen.append((cand, file))
                        if plan.first_only:
                            break
                if not chosen:
                    continue
                self.imported.append(chosen[0][1])
                self._files.append((imp, chosen[0][1]))
                for cand, file in chosen:
                    if cand.consumed:
                        self.bound.setdefault(cand.consumed[0], []).append((cand, file))
        finally:
            lookups.charged = charged

    def of(self, file: str) -> ScriptScope | None:
        """The scope of another `file` of this one's language family (Python, or TypeScript and JavaScript), read like this
        one but charged; None when it is not one."""
        if file not in self._scopes:
            found = self.lookups.facts(file)
            family = ("python",) if self.facts.lang == "python" else JS_LANGS
            if found is not None and found.lang in family:
                sub = ScriptScope(file, found, self._index, self.lookups, own_file=False)
                sub._scopes = self._scopes
                self._scopes[file] = sub
            else:
                self._scopes[file] = None
        return self._scopes[file]

    def kind(self, file: str, name: str) -> str:
        """The kind of the definition `name` of `file` ("" when it has none)."""
        found = (self.own if file == self.path else _lookup(self.lookups, self._cache, file)).get(name)
        return found.kind if found is not None else ""

    def _through(self, file: str, sought: Sequence[str], depth: int, seen: frozenset[str]) -> list[tuple[str, str]]:
        """The longest `sought` prefix `file` defines, else, with `depth` hops left, what the files `file` re-exports it from do."""
        found = _hit(_lookup(self.lookups, self._cache, file), sought[0], sought[1:], 0)
        if found is not None:
            return [(file, found)]
        barrel = self.of(file) if depth > 0 else None
        out: list[tuple[str, str]] = []
        for imp, target in barrel._files if barrel is not None else ():
            self.lookups.spend()
            if target in seen or not imp.module.startswith("."):
                continue
            if imp.name == "*" and not imp.alias:
                inner = list(sought)
            elif imp.name not in ("", "*", "default") and (imp.alias or imp.name) == sought[0]:
                inner = [imp.name, *sought[1:]]
            else:
                continue
            out.extend(self._through(target, inner, depth - 1, seen | {file, target}))
        return out

    def symbols(self, name: str) -> list[tuple[str, str]]:
        """The `(file, definition name)` a dotted `name` as written means: what the references pass reaches, else, for a name
        an import binds in a file that defines no such thing, what that file re-exports it from (at most `BARREL_DEPTH`
        hops, no file twice). [] past `MAX_SAME_NAME` targets."""
        if name in self._symbols:
            return self._symbols[name]
        self._symbols[name] = hits = self._symbols_of(name)
        return hits

    def _symbols_of(self, name: str) -> list[tuple[str, str]]:
        parts = name.split(".")
        found = _reference_target(name, self.path, self.own, self.bound, self.lookups, self._cache)
        hits: list[tuple[str, str]] = [found] if found is not None else []
        if found is None:
            for cand, file in self.bound.get(parts[0], ()):
                if parts[: len(cand.consumed)] == list(cand.consumed):
                    sought = [cand.name, *parts[len(cand.consumed) :]] if cand.name else parts[len(cand.consumed) :]
                    if sought:
                        depth = BARREL_DEPTH if self.facts.lang in JS_LANGS else 0  # Python follows no re-export
                        hits.extend(self._through(file, sought, depth, frozenset({self.path, file})))
        hits = list(dict.fromkeys(hits))
        return hits if len(hits) <= MAX_SAME_NAME else []

    def classes(self, name: str) -> list[tuple[str, str]]:
        """The classes among `symbols(name)`."""
        return [t for t in self.symbols(name) if self.kind(*t) == "class"]

    def types(self, name: str) -> list[tuple[str, str]]:
        """The classes a type `name` as written means: `classes(name)`, else, for each function among `symbols(name)` (a
        `Depends` provider written where its return type would be), the classes its declared return type means in its own
        file's scope (one hop)."""
        found = self.classes(name)
        if found:
            return found
        out: list[tuple[str, str]] = []
        for file, function in self.symbols(name):
            if self.kind(file, function) != "function":
                continue
            scope = self.of(file)
            bind = scope.locals.get((function, "return")) if scope is not None else None
            if bind is not None:
                out.extend(scope.classes(bind.type))
        return list(dict.fromkeys(out))

    def field(self, file: str, cls: str, name: str) -> tuple[str, Bind] | None:
        """The first `field` bind `name` of the class `cls` of `file`, else of its supertypes (`_climb` order), with the file
        declaring it; None when there is none."""
        def find(group: Sequence[tuple[str, str]]) -> list[tuple[str, Bind]]:
            for holder, owner in group:
                scope = self.of(holder)
                bind = scope.fields.get((owner, name)) if scope is not None else None
                if bind is not None:
                    return [(holder, bind)]
            return []

        found = _climb(self.supers, [[(file, cls)]], find)
        return found[0] if found else None

    def supers(self, file: str, name: str) -> list[tuple[str, str]]:
        """The classes the class `name` of `file` names in its `extends` and `implements`, resolved in `file`'s own scope."""
        if (file, name) not in self._supers:
            scope = self.of(file)
            found = [t for ref in scope.facts.refs if ref.how == "inherit" and ref.scope == name
                     for t in scope.classes(ref.name)] if scope is not None else []
            self._supers[(file, name)] = list(dict.fromkeys(found))
        return self._supers[(file, name)]


def _members(scope: ScriptScope, member: str) -> Callable[[Sequence[tuple[str, str]]], list[tuple[str, str]]]:
    def find(group: Sequence[tuple[str, str]]) -> list[tuple[str, str]]:
        return [(file, f"{name}.{member}") for file, name in group if scope.kind(file, f"{name}.{member}") in _METHODS]

    return find


def _through_bind(scope: ScriptScope, bind: Bind, member: str) -> list[tuple[str, str]]:
    """The method `member` of the type `bind` of this file is declared with, or of that type's supertypes."""
    group = scope.classes(bind.type)
    return _climb(scope.supers, [group], _members(scope, member)) if group else []


def script_call_targets(scope: ScriptScope, ref: Ref, facts: Facts, own: Mapping[str, Def]) -> list[tuple[str, str]]:
    """`(file, definition name)` of each function, method or class one `call` or `construct` ref of a TypeScript or
    JavaScript file means. `construct X`: the classes `X` means. `this.m`: the enclosing class's `m`, else its supertypes'
    (`super.m`: only theirs). `this.x.m`: `x` a field of the class; `x.m`: `x` a parameter or local variable visible in the
    ref's scope (the innermost owner first): `m` is looked up in the bind's type and its supertypes. `X.m`, `ns.f` and `f`:
    what the references pass reaches, when it is a method or a function. A bare name never reaches a field, and anything
    else makes no target."""
    parts = ref.name.split(".")
    head = parts[0]
    if ref.how == "construct":
        return scope.classes(ref.name)
    enclosing = enclosing_type(ref.scope, own)
    if head == "super":
        if len(parts) != 2 or not enclosing:
            return []
        return _climb(scope.supers, [], _members(scope, parts[1]), roots=[(scope.path, enclosing)])
    if head == "this":
        if not enclosing or len(parts) not in (2, 3):
            return []
        if len(parts) == 2:
            return _climb(scope.supers, [[(scope.path, enclosing)]], _members(scope, parts[1]))
        field = scope.fields.get((enclosing, parts[1]))
        return _through_bind(scope, field, parts[2]) if field is not None else []
    pieces = ref.scope.split(".") if ref.scope else []
    for owner in (*(".".join(pieces[:k]) for k in range(len(pieces), 0, -1)), ""):
        local = scope.locals.get((owner, head))
        if local is not None:
            return _through_bind(scope, local, parts[1]) if len(parts) == 2 else []
    return [t for t in scope.symbols(ref.name) if scope.kind(*t) in _METHODS]


def _script_receiver(scope: ScriptScope, ref: Ref, own: Mapping[str, Def]) -> Bind | None:
    """The bind a `call` ref's receiver names: `this.x.m` takes `x` from a field of the enclosing class, `x.m` from a
    parameter or local variable owned by the ref's scope, a dotted ancestor of it, or the top level (innermost first)."""
    parts = ref.name.split(".")
    if ref.how != "call":
        return None
    if parts[0] == "this":
        enclosing = enclosing_type(ref.scope, own)
        return scope.fields.get((enclosing, parts[1])) if len(parts) == 3 and enclosing else None
    if len(parts) != 2:
        return None
    pieces = ref.scope.split(".") if ref.scope else []
    for owner in (*(".".join(pieces[:k]) for k in range(len(pieces), 0, -1)), ""):
        found = scope.locals.get((owner, parts[0]))
        if found is not None:
            return found
    return None


def _script_stores(scope: ScriptScope, ref: Ref, own: Mapping[str, Def]) -> list[tuple[str, str]]:
    """The entity types a `call` ref of a TypeScript or JavaScript file reads or writes. `this.x.m` or `x.m`, where `x` is a
    bind typed with an entity set (`Repository<Order>`, imported from the library that names it): the set's argument.
    `X.m`, where `X` is an entity model (the file defining it holds an `entity` wire `X -> dst`): `dst`, resolved in that
    file's scope (`X` itself when `dst == X`)."""
    facts = scope.facts
    bind = _script_receiver(scope, ref, own)
    if bind is not None:
        short = _short(bind.type)
        if bind.args and short in ENTITY_SETS.get(facts.lang, ()) and gated(facts.lang, short, facts.imports):
            return scope.classes(bind.args[0])
        return []
    parts = ref.name.split(".")
    if ref.how != "call" or len(parts) != 2 or parts[0] in ("this", "super"):
        return []
    found: list[tuple[str, str]] = []
    for file, name in scope.symbols(parts[0]):
        other = facts if file == scope.path else scope.lookups.facts(file)
        for wire in other.wires if other is not None else ():
            if wire.how == "entity" and wire.src == name:
                if wire.dst == name:
                    found.append((file, name))
                else:
                    reading = scope.of(file)
                    found.extend(reading.classes(wire.dst) if reading is not None else [])
    return found


def _python_stores(scope: ScriptScope, ref: Ref) -> list[tuple[str, str]]:
    """The entity classes a `call` ref of a Python file reads or writes: `X.m` or `X.<manager>.m` (`MANAGERS`), where `X`
    means a class whose file holds the `entity` wire `X -> X` (a Django model, a SQLAlchemy declarative class)."""
    parts = ref.name.split(".")
    if ref.how != "call" or parts[0] in ("self", "cls", "super"):
        return []
    if not (len(parts) == 2 or len(parts) == 3 and parts[1] in MANAGERS["python"]):
        return []
    found: list[tuple[str, str]] = []
    for file, name in scope.classes(parts[0]):
        other = scope.facts if file == scope.path else scope.lookups.facts(file)
        if other is not None and any(w.how == "entity" and w.src == name and w.dst == name for w in other.wires):
            found.append((file, name))
    return found


def _python_receiver_classes(scope: ScriptScope, ref: Ref, own: Mapping[str, Def]) -> list[tuple[str, str]]:
    """The classes the receiver of a `call` ref means: `self.x.m` takes `x` from a field of the enclosing class or a supertype,
    `x.m` from a parameter or local variable of the ref's scope or a dotted ancestor (innermost first), and the bind's type is
    read in the scope of the file that declares it (`types`). [] when the receiver has no bind or its type means no class."""
    parts = ref.name.split(".")
    holder, bind = scope.path, None
    if parts[0] in ("self", "cls"):
        enclosing = enclosing_type(ref.scope, own)
        held = scope.field(scope.path, enclosing, parts[1]) if enclosing and len(parts) == 3 else None
        if held is not None:
            holder, bind = held
    else:
        pieces = ref.scope.split(".") if ref.scope else []
        for owner in (*(".".join(pieces[:k]) for k in range(len(pieces), 0, -1)), ""):
            bind = scope.locals.get((owner, parts[0]))
            if bind is not None:
                break
    if bind is None:
        return []
    reading = scope if holder == scope.path else scope.of(holder)
    return reading.types(bind.type) if reading is not None else []


def _python_through(scope: ScriptScope, holder: str, bind: Bind, member: str) -> list[tuple[str, str]]:
    """The method `member` of the class `bind` (declared in `holder`, whose scope reads its type) is typed with, or of that
    class's supertypes."""
    reading = scope if holder == scope.path else scope.of(holder)
    group = reading.types(bind.type) if reading is not None else []
    return _climb(scope.supers, [group], _members(scope, member)) if group else []


def python_call_targets(scope: ScriptScope, ref: Ref, own: Mapping[str, Def]) -> list[tuple[str, str]]:
    """`(file, definition name)` of each method, function or class one `call` or `construct` ref of a Python file means.
    `construct X`: the classes `X` means. `self.m` and `cls.m`: the enclosing class's `m`, else its supertypes' (`super.m`:
    only theirs). `self.x.m`: `x` a field of the class or a supertype, `m` looked up in the field's type (`types`) and its
    supertypes. `x.m`: `x` a parameter or local variable of the ref's scope or a dotted ancestor of it (innermost first).
    Any other name: what `symbols` means when it is a method, a function or a class (the construct case), unless the name
    minus its last segment means the same definition (`Order.objects.get`: the last segment is an attribute of what was
    found). Anything else makes no target."""
    parts = ref.name.split(".")
    head = parts[0]
    if ref.how == "construct":
        return scope.classes(ref.name)
    if head in ("self", "cls", "super"):
        enclosing = enclosing_type(ref.scope, own)
        if not enclosing or len(parts) not in (2, 3) or head == "super" and len(parts) != 2:
            return []
        if head == "super":
            return _climb(scope.supers, [], _members(scope, parts[1]), roots=[(scope.path, enclosing)])
        if len(parts) == 2:
            return _climb(scope.supers, [[(scope.path, enclosing)]], _members(scope, parts[1]))
        held = scope.field(scope.path, enclosing, parts[1])
        return _python_through(scope, held[0], held[1], parts[2]) if held is not None else []
    pieces = ref.scope.split(".") if ref.scope else []
    for owner in (*(".".join(pieces[:k]) for k in range(len(pieces), 0, -1)), ""):
        local = scope.locals.get((owner, head))
        if local is not None:
            return _python_through(scope, scope.path, local, parts[1]) if len(parts) == 2 else []
    found = [t for t in scope.symbols(ref.name) if scope.kind(*t) in (*_METHODS, "class")]
    if found and len(parts) > 1:
        prefix = scope.symbols(".".join(parts[:-1]))
        found = [t for t in found if t not in prefix]
    return found


def _python_handlers(route: Route, path: str, own: Mapping[str, Def], names: ScriptScope) -> tuple[list[tuple[str, str]], str]:
    """`(targets, confidence)` of the function or method a Python HTTP route is handled by. A handler is an own definition
    (a function, or `Class.method`) or what `symbols` means when it is a method or a function (`views.order_detail`); a
    `<X>.as_view` handler is left to `resolve`. With no handler: `_handlers`' innermost and window rules."""
    given = route.handler
    if not given:
        return _handlers(route, path, own, None)
    if given.rpartition(".")[2] == AS_VIEW:
        return [], "exact"
    found = own.get(given)
    if found is not None:
        return ([(path, given)] if found.kind in _METHODS else []), "exact"
    return [t for t in names.symbols(given) if names.kind(*t) in _METHODS], "exact"


def _imports_here(path: str, provider: str, facts: Facts, name: str) -> bool:
    """Whether the import that binds the head of `name` in `provider` (read as `facts`) names `path`: through its `path:` key
    or, for a Python file, one of the file's `py:` keys. Pure: no lookup."""
    head = name.split(".")[0]
    here = {f"path:{path}", *_python_keys(path)}
    for imp in facts.imports:
        if imp.alias == head:
            plan = _plan(provider, facts.lang, imp)
            if plan is not None and any(here.intersection(cand.keys) for cand in plan.cands):
                return True
    return False


def _methods_named(path: str, facts: Facts, lookups: _Lookups, name: str, family: str = "js") -> list[tuple[str, str]]:
    """The `(file, C.name)` methods named `name` in the files that provide `method:<family>:<name>` (one charged lookup):
    [] when more than `NAME_FALLBACK_MAX` files provide it, or when more than that many methods are named so."""
    files = sorted(lookups.providers(_method_key(name, family)))
    if len(files) > NAME_FALLBACK_MAX:
        return []
    methods = _py_methods if family == "py" else _js_methods
    found: list[tuple[str, str]] = []
    for file in files:
        other = facts if file == path else lookups.facts(file)
        found.extend((file, d.name) for d in (methods(other) if other is not None else ()) if d.name.endswith("." + name))
    return found if len(found) <= NAME_FALLBACK_MAX else []


def _innermost(own: Mapping[str, Def], line: int, kinds: tuple[str, ...] | None) -> Def | None:
    """The definition of `own` (of one of `kinds`, when given) that contains `line` and starts latest, ending earliest."""
    best: Def | None = None
    for d in own.values():
        if (kinds is None or d.kind in kinds) and d.line <= line <= d.end:
            if best is None or (d.line, -d.end) > (best.line, -best.end):
                best = d
    return best


def _handlers(route: Route, path: str, own: Mapping[str, Def], flow: _Flow | None) -> tuple[list[tuple[str, str]], str]:
    """`(targets, confidence)` of the method or function an HTTP or screen route is handled by; `flow` is None where the
    file's language has no type scope (a dotted handler is then left unresolved). The confidence is that of one target:
    several are `heuristic` whatever it says."""
    given = route.handler
    if given:
        if given.rpartition(".")[2].startswith("$handler_"):
            return ([(path, given)] if given in own else []), "exact"
        if "." in given:
            return (flow.qualified(given) if flow is not None and given[:1].isupper() else []), "exact"
        inner = _innermost(own, route.line, None)
        outer = enclosing_type(inner.name, own) if inner is not None else ""
        for name in (f"{outer}.{given}" if outer else "", given):
            found = own.get(name) if name else None
            if found is not None and found.kind in _METHODS:
                return [(path, name)], "exact"
        return [], "exact"
    inner = _innermost(own, route.line, _METHODS)
    if inner is not None:
        return [(path, inner.name)], "exact"
    below = [d for d in own.values() if d.kind in _METHODS and route.line < d.line <= route.line + HANDLER_WINDOW]
    return ([(path, min(below, key=lambda d: (d.line, d.name)).name)] if below else []), "heuristic"


def _script_handlers(route: Route, path: str, own: Mapping[str, Def], names: ScriptScope) -> tuple[list[tuple[str, str]], str]:
    """`(targets, confidence)` of the function or method a TypeScript or JavaScript HTTP or screen route is handled by.

    A handler that is an inline function's name is the file's own definition; any other is a call ref made at the route's
    line and resolved like one (`script_call_targets`). A screen's component may also be a class, and a screen with no
    handler has none. An HTTP route with no handler is handled by the method or function its `name` is (a decorator's
    route), else by the K9a-cs rules (the innermost definition at its line, then the first one just below it)."""
    given = route.handler
    if given:
        if given.rpartition(".")[2].startswith("$handler_"):
            return ([(path, given)] if given in own else []), "exact"
        inner = _innermost(own, route.line, None)
        hits = script_call_targets(names, Ref(given, route.line, inner.name if inner is not None else "", "call"), names.facts, own)
        return (hits + names.classes(given) if route.kind == "screen" else hits), "exact"
    if route.kind == "screen":
        return [], "exact"
    named = own.get(route.name) if route.name else None
    if named is not None and named.kind in _METHODS:
        return [(path, named.name)], "exact"
    return _handlers(replace(route, handler=""), path, own, None)


def _go_reach(path: str, facts: Facts, own: dict[str, Def], index: Index) -> tuple[list[str], list[tuple[Ref, str, str]]]:
    """For a Go file: the files its imports name (only those a reference reached), and each `(ref, file, name)` reached.

    A reference reached through an import puts its file in the first list; one reached in the own directory does not.
    A head that more than `MAX_SAME_NAME` imports bind gives no edge and is not looked up. The references stop, keeping
    what they reached, once they have made `MAX_LOOKUPS` distinct lookups.
    """
    index = _Lookups(index)
    here = "/".join(_directories(path))
    cache: dict[str, dict[str, Def]] = {}
    bound: dict[str, list[str | None]] = {}
    dots: list[str] = []
    for imp in facts.imports:
        if imp.alias == "_":
            continue
        target = go_target(path, imp, index)
        if imp.name == "*":
            if target is not None:
                dots.append(target)
            continue
        name = go_binding(imp)
        if name:
            bound.setdefault(name, []).append(target)

    def defining(directory: str, name: str) -> list[str]:
        return sorted({p for p in index.providers(_go_def_key(directory, name)) if p != path and not _go_test(p)})

    def through(files: Sequence[str], rest: Sequence[str]) -> list[tuple[str, str]]:
        hits = ((file, _hit(_lookup(index, cache, file), "", rest, 1)) for file in files)
        return [(file, name) for file, name in hits if name is not None]

    imported: list[str] = []
    reached: list[tuple[Ref, str, str]] = []
    index.charged = True
    try:
        for ref in facts.refs:
            parts = ref.name.split(".")
            local = next((".".join(parts[:k]) for k in range(len(parts), 0, -1) if ".".join(parts[:k]) in own), None)
            if local is not None:
                reached.append((ref, path, local))
                continue
            head = parts[0]
            mine = defining(here, head)
            if mine:  # the own directory decides, even past the cap
                if len(mine) <= MAX_SAME_NAME:
                    reached.extend((ref, file, name) for file, name in through(mine, parts))
                continue
            if head in bound:
                if len(parts) < 2 or len(bound[head]) > MAX_SAME_NAME:
                    continue
                targets = sorted({target for target in bound[head] if target is not None})
                files = sorted({f for target in targets for f in defining(target, parts[1])})
                rest = parts[1:]
            else:
                files = sorted({f for target in dots for f in defining(target, head)})
                rest = parts
            if len(files) > MAX_SAME_NAME:
                continue
            for file, name in through(files, rest):
                imported.append(file)
                reached.append((ref, file, name))
    except _Spent:
        pass  # the references so far keep their edges; the rest of this file's are not resolved
    return imported, reached


def _last(template: str) -> str:
    """The bucket of a template's last segment: `:` for a parameter, else the segment lower-cased."""
    last = template.rpartition("/")[2]
    return last if last == ":" else last.lower()


def _route_table(path: str, facts: Facts | None, index: Index) -> dict[str, list[tuple[str, str, str]]]:
    """A file's checked HTTP routes `(key, method, template)`, its conventional ones too, by the bucket of their last
    segment (`_last`)."""
    table: dict[str, list[tuple[str, str, str]]] = {}
    if facts is None:
        return table
    found = _http_routes(facts)
    for route, _ in convention_routes(path, facts, index):
        key = route_key(route)
        pair = split_key(key, HTTP)
        if pair is not None and (key, *pair) not in found:
            found.append((key, *pair))
    for route in found:
        table.setdefault(_last(route[2]), []).append(route)
    return table


def _call_targets(path: str, facts: Facts, index: Index) -> list[tuple[str, str]]:
    """`(file, route key)` of each route of another file that a call of `facts` reaches, at most `ROUTES_PER_CALL` a
    distinct call, ranked by segments compared, then file, then key. Bounded by `MAX_HTTP_WORK` (module docstring)."""
    work = 0

    def spend(units: int) -> None:
        nonlocal work
        if work + units > MAX_HTTP_WORK:
            raise _Spent
        work += units

    memo: dict[str, Sequence[str]] = {}
    tables: dict[str, dict[str, list[tuple[str, str, str]]]] = {}
    found: list[tuple[str, str]] = []
    try:
        for _, method, template in _http_calls(facts):
            shared: Counter[str] = Counter()  # each other file, and how many of the call's segment keys it provides
            for key in seg_keys(template, last=SEGMENT_LOOKUPS):
                providers = memo.get(key)
                if providers is None:
                    providers = memo[key] = index.providers(key)
                spend(len(providers))
                shared.update(p for p in providers if p != path)
            files = sorted(shared, key=lambda p: (-shared[p], p))[:HTTP_CANDIDATES]
            spend(len(files))
            last = _last(template)
            scored: list[tuple[int, str, str]] = []
            for file in files:
                if file not in tables:
                    other = index.facts(file)
                    spend(len(other.routes) + len(other.actions) if other is not None else 0)  # each route (or action) read, once a file
                    tables[file] = _route_table(file, other, index)
                table = tables[file]
                routes = list(chain.from_iterable(table.values())) if last == ":" else [*table.get(last, ()), *table.get(":", ())]
                spend(len(routes))
                for key, route_method, route_template in routes:
                    compared = match(method, template, route_method, route_template)
                    if compared:
                        scored.append((-compared, file, key))
            found.extend((file, key) for _, file, key in sorted(scored)[:ROUTES_PER_CALL])
    except _Spent:
        pass  # the calls so far keep their edges; the rest of this file's are not matched
    return found


def _contains_edges(b: _FileEdges, facts: Facts, conventional: Sequence[tuple[Route, str]]) -> None:
    """`contains` from the file to its definitions, sections and routes (a conventional route gets its node here too)."""
    for d in b.own.values():
        b.add(b.me, b.symbol(b.path, d.name), "contains", "exact")
    for section, name in zip(facts.sections, _section_names(facts)):
        b.add(b.me, node_id(b.repo_id, section.kind, b.path, name), "contains", "exact")
    for route in facts.routes:
        b.add(b.me, node_id(b.repo_id, "route", b.path, route_key(route)), "contains", "exact")
    for route, _ in conventional:
        key = route_key(route)
        route_id = node_id(b.repo_id, "route", b.path, key)
        b.nodes.setdefault(route_id, Node(route_id, "route", key, b.path, route.line, route.line, "code", route.signature, ""))
        b.add(b.me, route_id, "contains", "exact")


def _manifest_depends_on_edges(b: _FileEdges, facts: Facts) -> None:
    """`depends_on` from a manifest's package to each dependency it declares."""
    gradle = _basename(b.path).startswith("build.gradle")  # Gradle is code matched by line: every edge from it is a guess
    if facts.lang == "manifest":
        owner = node_id(b.repo_id, "package", b.path, facts.package) if facts.package else b.me
        for dep in facts.deps:
            b.add(owner, node_id(b.repo_id, "needs", b.path, _package_key(facts.ecosystem, dep.name)), "depends_on",
                  "heuristic" if gradle else "exact")


def _mentions_edges(b: _FileEdges, facts: Facts, index: Index) -> None:
    """`mentions` from a markdown file to each file its links name."""
    for link in facts.links if facts.lang == "markdown" else ():
        key = _link_key(b.path, link.target)
        matched, file = _provider(b.path, (key,), index) if key else (False, None)
        if matched and file is not None:
            b.add(b.me, b.target(file), "mentions", "exact")


def _manifest_link_depends_on_edges(b: _FileEdges, facts: Facts, index: Index) -> None:
    """`depends_on` from a manifest's package to each file its links name."""
    gradle = _basename(b.path).startswith("build.gradle")
    if facts.lang == "manifest" and facts.links:
        owner = node_id(b.repo_id, "package", b.path, facts.package) if facts.package else b.me
        confidence = "heuristic" if gradle else "exact"
        for link in facts.links:
            key = _link_key(b.path, link.target)
            matched, file = _provider(b.path, (key,), index) if key else (False, None)
            if matched and file is not None:
                b.add(owner, b.target(file), "depends_on", confidence)


def _call_references_edges(b: _FileEdges, facts: Facts, index: Index, resolved: Resolved | None) -> None:
    """`references` from the file to each route its calls (and the calls its call sites resolve to) reach."""
    with_sites = facts
    if facts.sites and not b.coarse:
        if resolved is None:
            resolved = resolved_calls(b.path, facts, index)
        with_sites = replace(facts, calls=(*facts.calls, *resolved.calls))
    for file, key in _call_targets(b.path, with_sites, index) if with_sites.calls and not b.coarse else ():  # every language, Go too
        b.add(b.me, node_id(b.repo_id, "route", file, key), "references", "heuristic")


def _keyed_call_edges(b: _FileEdges, facts: Facts, routes: _Routes) -> None:
    """A `heuristic` `calls` edge from the method around each message or gRPC call (else a `references` edge from the
    file) to each route it reaches in the repository."""
    try:
        for call in _msg_calls(facts):
            inner = _innermost(b.own, call.line, _METHODS)
            found = routes.messages(call.path) if call.kind == "msg" else routes.rpc(call.path, proto_only=False)
            for file, key in found:
                dst = node_id(b.repo_id, "route", file, key)
                if inner is not None:
                    b.add(b.symbol(b.path, inner.name), dst, "calls", "heuristic")
                else:
                    b.add(b.me, dst, "references", "heuristic")
    except _Spent:
        pass  # the calls so far keep their edges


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


def _state_contains_edges(b: _FileEdges, facts: Facts) -> None:
    """A client store is a node of its own beside its `symbol`: `contains` from the file to each."""
    for state in facts.states:
        b.nodes.setdefault(b.state(state.name), Node(b.state(state.name), "state", state.name, b.path, state.line, state.line, "code", "", ""))
        b.add(b.me, b.state(state.name), "contains", "exact")


def _handled_by_edges(b: _FileEdges, facts: Facts, pick: Callable[[Route], tuple[list[tuple[str, str]], str]],
                      conventional: Sequence[tuple[Route, str]], declared: Sequence[Route],
                      shadows: Mapping[str, list[tuple[str, str]]]) -> None:
    """`handled_by` from each route to the methods `pick` names for it, from a conventional route to its action's own
    method, and from a server's override to the route (or each proto route) that it answers."""
    for route in facts.routes:
        if route.kind in ("http", "screen") or (route.kind == "msg" and not b.coarse):
            hits, confidence = pick(route)
            if route.kind == "msg" and not route.handler:  # a lambda: the method around it, which is a guess
                confidence = "heuristic"
            b.link(node_id(b.repo_id, "route", b.path, route_key(route)), "handled_by", hits, confidence)
    for route, name in conventional:  # the action's own method, whatever the file's other routes say
        b.link(node_id(b.repo_id, "route", b.path, route_key(route)), "handled_by", [(b.path, name)] if name in b.own else [])
    for route in declared:  # a server's override: the route, or each proto route that answers it, is handled by it
        protos = shadows.get(route.path) if route.kind == "rpc" and route.handler else None
        if protos is None:
            continue
        hits, confidence = pick(route)
        if not protos:
            b.link(node_id(b.repo_id, "route", b.path, route_key(route)), "handled_by", hits, confidence)
        for file, key in protos:
            b.link(node_id(b.repo_id, "route", file, key), "handled_by", hits,
                   "exact" if len(protos) == 1 and confidence == "exact" else "heuristic")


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


def _view_renders_edges(b: _FileEdges, facts: Facts, flow: _Flow) -> None:
    """`renders`, `exact`, from an action to the first file its `View(...)` wire may mean that has a provider."""
    for wire, candidates in view_files(b.path, facts):
        if wire.src in b.own:
            matched, file = _provider(b.path, [f"path:{c}" for c in candidates], flow.lookups)
            if matched and file is not None:
                b.add(b.symbol(b.path, wire.src), b.target(file), "renders", "exact")


def _razor_edges(b: _FileEdges, facts: Facts, index: Index) -> None:
    """A Razor file's edges, all `heuristic`: its `@model` and `@inject` types are `references`; a Razor Page's routes
    are `handled_by` the `On<Verb>…` methods of its code-behind's model class, which `renders` the page; a Blazor
    screen is `handled_by` its component; a tag helper `calls` the action in the first controller file defining it."""
    path = b.path
    lookups = _Lookups(index)
    imports: list[Import] = []
    for shared in _razor_imports(path):  # the root's first, the nearest last
        found = lookups.facts(shared)
        if found is not None and found.lang == "razor":
            imports.extend(found.imports)
    scope = TypeScope(path, replace(facts, imports=(*imports, *facts.imports)), index, lookups, "csharp")
    sibling = f"{path}.cs"
    behind = lookups.facts(sibling)
    behind = behind if behind is not None and behind.lang == "csharp" else None
    injected = {bind.line for bind in facts.binds}  # `@inject` adds a type ref beside its bind; `@model` only the ref
    model = next((ref.name for ref in facts.refs if ref.how == "type" and ref.line not in injected), "").rpartition(".")[2]
    handlers = [d.name for d in sorted(behind.defs, key=lambda d: (d.line, d.name))
                if d.kind in _METHODS and d.name.startswith(model + ".") and _PAGE_HANDLER.fullmatch(d.name[len(model) + 1:])
                ] if behind is not None and model else []
    page = False
    for route in facts.routes:
        route_id = node_id(b.repo_id, "route", path, route_key(route))
        if route.kind == "http":
            page = True
            for name in handlers:
                b.add(route_id, b.symbol(sibling, name), "handled_by", "heuristic")
        elif route.kind == "screen":
            for d in facts.defs:
                if d.kind == "class":
                    b.add(route_id, b.symbol(path, d.name), "handled_by", "heuristic")
    if page and behind is not None and any(d.kind == "class" and d.name == model for d in behind.defs):
        b.add(b.symbol(sibling, model), b.me, "renders", "heuristic")
    lookups.charged = True
    area = _razor_area(path)
    try:
        for ref in facts.refs:
            if ref.how == "type":
                b.link(b.me, "references", scope.types(ref.name), "heuristic")
                continue
            controller = _tag_controller(ref.name) if ref.how == "call" else ""
            for candidate in controller_paths(path, controller, area) if controller else ():
                other = lookups.facts(candidate) if lookups.others(f"path:{candidate}", path) else None
                if other is not None and any(d.name == ref.name and d.kind in _METHODS for d in other.defs):
                    b.add(b.me, b.symbol(candidate, ref.name), "calls", "heuristic")
                    break
    except _Spent:
        pass  # the edges so far stay


def _reach_edges(b: _FileEdges, imported: Sequence[str], reached: Sequence[tuple[Ref, str, str]]) -> None:
    """`imports` to each file imported, `references` from each reached name's scope, and (in a test file) `tests`."""
    for file in imported:
        b.add(b.me, b.target(file), "imports", "exact")
    for ref, file, name in reached:
        b.add(b.scope(ref), b.symbol(file, name), "references", "heuristic")
    if is_test(b.path):
        for file in dict.fromkeys([*imported, *(file for _, file, _ in reached)]):
            if file != b.path and not is_test(file):
                b.add(b.me, b.target(file), "tests", "heuristic")


def _script_import_edges(b: _FileEdges, names: ScriptScope) -> None:
    """`imports` to each file the script imports, and (in a test file) `tests` to each one that is not a test."""
    for file in names.imported:
        b.add(b.me, b.target(file), "imports", "exact")
    if is_test(b.path):
        for file in names.imported:
            if not is_test(file):
                b.add(b.me, b.target(file), "tests", "heuristic")


def _state_has_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`has` from each client store to the classes its state is made of (one edge per type name that resolves)."""
    for state in facts.states:
        for type_name in state.types:
            b.link(b.state(state.name), "has", names.classes(type_name))


def _script_inherits_renders_calls_edges(b: _FileEdges, facts: Facts, names: ScriptScope, lookups: _Lookups) -> None:
    """`inherits`, `renders` and `calls` of a TypeScript or JavaScript file, from the refs that say how a name is used."""
    path, own = b.path, b.own
    for ref in facts.refs:
        if ref.how == "render":
            b.link(b.scope(ref), "renders", [t for t in names.symbols(ref.name) if names.kind(*t) in ("function", "class")])
        elif ref.scope not in own:
            continue
        elif ref.how == "inherit":
            b.link(b.symbol(path, ref.scope), "inherits", names.classes(ref.name))
        elif ref.how in ("call", "construct"):
            hits = script_call_targets(names, ref, facts, own)
            name = fallback_name(ref) if facts.lang == "javascript" and not hits else None
            if name is not None:  # an untyped call in plain JavaScript: a narrow match on the method's name
                b.link(b.symbol(path, ref.scope), "calls", _methods_named(path, facts, lookups, name), "heuristic")
            else:
                b.link(b.symbol(path, ref.scope), "calls", hits)


def _script_stores_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`stores`, `heuristic`, from each call on an entity set or an entity model."""
    for ref in facts.refs:
        if ref.how == "call" and ref.scope in b.own:
            b.link(b.symbol(b.path, ref.scope), "stores", _script_stores(names, ref, b.own), "heuristic")


def _script_binds_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`binds` from the file's registrations (`exact`, `heuristic` among several pairs) and CQRS handlers."""
    for wire in facts.wires:
        if wire.how == "register":
            pairs = [(x, y) for x in names.classes(wire.src) for y in names.classes(wire.dst) if x != y]
            for x, y in pairs:
                b.add(b.symbol(*x), b.symbol(*y), "binds", "exact" if len(pairs) == 1 else "heuristic")
        elif wire.how == "handles" and wire.dst in b.own:
            for x in names.classes(wire.src):
                b.add(b.symbol(*x), b.symbol(b.path, wire.dst), "binds", "exact")


def _script_implementation_binds_edges(b: _FileEdges, facts: Facts, lookups: _Lookups, family: str = "js") -> None:
    """`binds` from each abstract type of the file to the classes that name it in a base list, `heuristic`, when the
    class is in this file or its file imports this one for that name, and there are at most `MAX_SAME_NAME`. `family`
    is the `impl:` key family of the file's language (`js`, or `py` for Python)."""
    path = b.path
    abstracts = _abstract_types(facts)
    if not abstracts:
        return
    by_short: dict[str, list[Def]] = {}
    for abstract in abstracts:
        by_short.setdefault(_short(abstract.name), []).append(abstract)
    files = {path}
    for short in by_short:
        files.update(lookups.providers(_impl_key(family, short)))
    found: dict[str, dict[tuple[str, str], None]] = {a.name: {} for a in abstracts}
    for file in sorted(files)[:MAX_IMPL_FILES]:  # each file is read once, whatever the number of abstract types
        other = facts if file == path else lookups.facts(file)
        if other is None:
            continue
        classes = {d.name for d in other.defs if d.kind == "class"}
        for ref in other.refs:
            if ref.how != "inherit" or ref.scope not in classes:
                continue
            for abstract in by_short.get(_short(ref.name), ()):
                if (file, ref.scope) != (path, abstract.name) and (file == path or _imports_here(path, file, other, ref.name)):
                    found[abstract.name][(file, ref.scope)] = None
        if all(len(hits) > MAX_SAME_NAME for hits in found.values()):
            break
    for abstract in abstracts:
        if len(found[abstract.name]) <= MAX_SAME_NAME:
            for file, name in found[abstract.name]:
                b.add(b.symbol(path, abstract.name), b.symbol(file, name), "binds", "heuristic")


def _py_handled_by_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`handled_by` of a Python file's HTTP routes; `<X>.as_view` is each verb method of the classes `X` means."""
    for route in facts.routes:
        if route.kind != "http":
            continue
        route_id = node_id(b.repo_id, "route", b.path, route_key(route))
        view, _, last = route.handler.rpartition(".")
        if route.handler and last == AS_VIEW:
            classes = names.classes(view) if view else []
            if len(classes) <= MAX_SAME_NAME:
                for file, cls in classes:
                    for verb in VIEW_VERBS["python"]:
                        if names.kind(file, f"{cls}.{verb}") in _METHODS:
                            b.add(route_id, b.symbol(file, f"{cls}.{verb}"), "handled_by", "exact" if len(classes) == 1 else "heuristic")
        else:
            hits, confidence = _python_handlers(route, b.path, b.own, names)
            b.link(route_id, "handled_by", hits, confidence)


def _py_inherits_calls_edges(b: _FileEdges, facts: Facts, names: ScriptScope, lookups: _Lookups) -> None:
    """`inherits` and `calls` of a Python file, from the refs made inside one of its own definitions. A `call` that has no
    target and whose receiver means no class falls back on its method name (`heuristic`, `_methods_named`)."""
    path, own = b.path, b.own
    bound = _bound_heads(facts)
    for ref in facts.refs:
        if ref.scope not in own:
            continue
        if ref.how == "inherit":
            b.link(b.symbol(path, ref.scope), "inherits", names.classes(ref.name))
        elif ref.how in ("call", "construct"):
            hits = python_call_targets(names, ref, own)
            name = fallback_name(ref, "python", bound) if not hits else None
            if name is not None and not _python_receiver_classes(names, ref, own):
                b.link(b.symbol(path, ref.scope), "calls", _methods_named(path, facts, lookups, name, "py"), "heuristic")
            else:
                b.link(b.symbol(path, ref.scope), "calls", hits)


def _py_binds_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`binds` from each `Depends` registration: from each class its abstract type means to each class the provider
    or class it names means (`exact` for one pair, `heuristic` among several, none onto itself)."""
    for wire in facts.wires:
        if wire.how == "register":
            pairs = [(x, y) for x in names.classes(wire.src) for y in names.types(wire.dst) if x != y]
            for x, y in pairs:
                b.add(b.symbol(*x), b.symbol(*y), "binds", "exact" if len(pairs) == 1 else "heuristic")


def _py_stores_edges(b: _FileEdges, facts: Facts, names: ScriptScope) -> None:
    """`stores`, `heuristic`, from each call on an entity class or its manager and each query wire of an own definition."""
    for ref in facts.refs:
        if ref.how == "call" and ref.scope in b.own:
            b.link(b.symbol(b.path, ref.scope), "stores", _python_stores(names, ref), "heuristic")
    for wire in facts.wires:
        if wire.how == "query" and wire.src in b.own:
            b.link(b.symbol(b.path, wire.src), "stores", names.classes(wire.dst), "heuristic")


def _reference_edges(b: _FileEdges, facts: Facts, names: ScriptScope, lookups: _Lookups) -> None:
    """`references`, `heuristic`, from each ref's scope to the symbol its name means in another file."""
    for ref in facts.refs if facts.lang != "proto" else ():  # a proto type is answered by a link, never by a file here
        if ref.how == "render":  # a component is a `renders` edge (the plan's Decision 2), not also a reference
            continue
        found = _reference_target(ref.name, b.path, b.own, names.bound, lookups, names._cache)
        if found is None:
            continue
        file, name = found
        b.add(b.scope(ref), b.symbol(file, name), "references", "heuristic")


def resolve(repo_id: str, path: str, facts: Facts, index: Index, *,
            coarse: bool = False, notes: list[str] | None = None,
            resolved: Resolved | None = None) -> tuple[list[Node], list[Edge]]:
    """The nodes and edges `facts` (the facts of `path`) make, looking other files up in `index`; both sorted.

    Every edge has `origin == path`. A node id appears once and an edge is kept once per `(src, dst, kind)`. With
    `coarse` (the facts came from the coarse extractor, by line pattern) every edge is `heuristic`. A note the
    resolution has for the file (the foreign keys that matched no table) is appended to `notes` when it is given. The calls
    the file's call sites resolve to (`resolved`, computed when it is not given) are matched to routes like its own calls.
    """
    own = _defs_by_name(facts.defs)
    routes = _Routes(path, index)
    declared = list(facts.routes)  # a code `rpc` route that a proto route answers has no node, but still names its handler
    shadows = _rpc_shadows(path, facts, index, routes) if not coarse else {}
    code_rpc = set() if coarse else set(_code_rpc(facts))
    if any(shadows.get(r.path) or r.path not in shadows for r in code_rpc):
        # a code route a proto route answers, or that the lookup budget did not reach, has no node and no keys
        facts = replace(facts, routes=tuple(r for r in facts.routes if r not in code_rpc or (r.path in shadows and not shadows[r.path])))
    nodes = {n.id: n for n in reversed(_own_nodes(repo_id, path, facts, own))}
    me = node_id(repo_id, _kind_of(path, facts.lang), path)
    eb = _FileEdges(repo_id, path, own, coarse, me, nodes)

    conventional = convention_routes(path, facts, index)
    _contains_edges(eb, facts, conventional)
    _manifest_depends_on_edges(eb, facts)
    _mentions_edges(eb, facts, index)
    _manifest_link_depends_on_edges(eb, facts, index)
    _call_references_edges(eb, facts, index, resolved)

    if not coarse:
        _keyed_call_edges(eb, facts, routes)
        _table_edges(eb, facts, index, notes)
        _state_contains_edges(eb, facts)

    if facts.lang in NAMESPACE_LANGS:
        flow = _Flow(TypeScope(path, facts, index, _Lookups(index)))
        imported, reached = _namespace_reach(flow.scope, flow.skip)
        passes = [partial(_namespace_inherits_calls_edges, eb, facts, flow, reached),
                  partial(_handled_by_edges, eb, facts, partial(_handlers, path=path, own=own, flow=flow),
                          conventional, declared, shadows),
                  partial(_namespace_binds_edges, eb, facts, flow),
                  partial(_namespace_implementation_binds_edges, eb, facts, flow),
                  partial(_view_renders_edges, eb, facts, flow)]
        if facts.lang in ENTITY_LANGS:
            passes.append(partial(_entity_has_edges, eb, facts, flow.scope.types, flow.lookups))
        _run_passes(passes)
    elif facts.lang == "razor":
        _razor_edges(eb, facts, index)
        return eb.result()
    elif facts.lang not in (*JS_LANGS, "python"):
        _handled_by_edges(eb, facts, partial(_handlers, path=path, own=own, flow=None), conventional, declared, shadows)
    if facts.lang in (*NAMESPACE_LANGS, "go"):
        if facts.lang == "go":
            imported, reached = _go_reach(path, facts, own, index)
        _reach_edges(eb, imported, reached)
        return eb.result()

    lookups = _Lookups(index)
    names = ScriptScope(path, facts, index, lookups)
    _script_import_edges(eb, names)
    if facts.lang == "python":
        lookups.charged = True  # what is looked up from here on, in another file's scope, is charged
        _run_passes([partial(_py_handled_by_edges, eb, facts, names),
                     partial(_py_inherits_calls_edges, eb, facts, names, lookups),
                     partial(_py_binds_edges, eb, facts, names),
                     partial(_script_implementation_binds_edges, eb, facts, lookups, "py"),
                     partial(_py_stores_edges, eb, facts, names),
                     partial(_entity_has_edges, eb, facts, names.types, lookups)])
    if facts.lang in JS_LANGS:
        lookups.charged = True  # what is looked up from here on, in another file's scope, is charged
        _run_passes([partial(_handled_by_edges, eb, facts, partial(_script_handlers, path=path, own=own, names=names),
                             conventional, declared, shadows),
                     partial(_script_inherits_renders_calls_edges, eb, facts, names, lookups),
                     partial(_script_stores_edges, eb, facts, names),
                     partial(_script_binds_edges, eb, facts, names),
                     partial(_script_implementation_binds_edges, eb, facts, lookups),
                     partial(_state_has_edges, eb, facts, names),
                     partial(_entity_has_edges, eb, facts, names.types, lookups)])
    _reference_edges(eb, facts, names, lookups)
    return eb.result()
