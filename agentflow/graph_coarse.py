"""Coarse facts: definitions by line pattern for any source language, and imports for the tree-sitter ones.

`extract` reads one file's bytes as strict UTF-8 and looks at one line at a time, never more than `LINE_MAX`
characters of it. It is what a worker offers for a language whose grammar is not installed (`SYNTAX_LANGS`: TypeScript,
TSX, JavaScript, C#, Java, Go), and the only reader of `COARSE_ONLY` languages (Kotlin, Rust, Ruby, PHP, Swift, Scala, C,
C++). Nothing is run, imported or evaluated, and it never raises: a file that does not decode gives one note.

What it keeps. A definition has a name, a kind and a line: `signature` and `doc` are "", `end` is `line`, and `exported`
is true only where the line says it (`export`, `public`, `pub`, an upper-case Go name; in Java and C# also a member of an
exported interface). Most languages read definitions at column 0 only. C# and Java also read a type at any indent
(they nest in a namespace or a class) and a method or constant at the first indent below its type, as `Type.name`.
Imports are read only for `SYNTAX_LANGS`, in the encoding the exact walkers use (`Import(module, name, alias, level,
line)`; `level` is 1 for a Java `import static` and a C# `using static`). `package` comes from a Go `package`, a Java
`package` and the first C# `namespace`. There are no references. A name that repeats keeps its first line.

Regex safety. Every pattern is anchored at the line's start, runs on a line cut to `LINE_MAX`, holds no quantified group
inside a quantified group and no alternatives that overlap. A run of modifiers is stripped by one anchored pattern
applied a bounded number of times, and a declaration head is split with `str.split`, so a hostile line costs linear
time. A record `graph_model.check_facts` would refuse (a name outside the name set, an odd module) is dropped and
counted in one note per kind, and a list over its cap is cut with a note, so the facts are always accepted.

The worker process imports this module, so it uses the standard library and `graph_model` only.
"""

from __future__ import annotations

import re

from agentflow.graph_model import (
    COARSE_VERSION,
    COARSE_ONLY,
    MAX_DEFS,
    MAX_IMPORTS,
    NAME_MAX,
    SYNTAX_LANGS,
    Def,
    Facts,
    Import,
    check_facts,
    empty,
    ident,
    module,
    specifier,
    to_json,
)

VERSION = COARSE_VERSION
LINE_MAX = 1_000
_NAME_SET = "[A-Za-z0-9_$.]"
_MODS_MAX = 8  # modifiers stripped from one line
_JS = ("typescript", "tsx", "javascript")
_NAME = r"(?P<name>[\w$]+)"


def extract(path: str, data: bytes, lang: str) -> Facts:
    """The coarse facts of the `lang` source `data`. Pure; never raises.

    `path` is only the file's name for the caller: it is not read. `lang` is one of `SYNTAX_LANGS` or `COARSE_ONLY`.
    """
    del path
    try:
        if lang not in SYNTAX_LANGS and lang not in COARSE_ONLY:
            return empty(lang, "no coarse reader for this language")
        try:
            source = data.decode("utf-8-sig")
        except UnicodeDecodeError:
            return empty(lang, "not UTF-8")
        facts = _Reader(lang).read(source.split("\n"))
        if check_facts(to_json(facts), lang, data.count(b"\n") + 1) is None:
            return empty(lang, "coarse facts failed the check")
        return facts
    except Exception as exc:  # the contract is "never raises": whatever a bug throws is one note
        return empty(lang, type(exc).__name__)


# --- the table: modifiers and declaration rows of the languages read at column 0 ---


def _rows(*rows: tuple[str, str]) -> tuple[tuple[re.Pattern[str], str], ...]:
    return tuple((re.compile(pattern), kind) for pattern, kind in rows)


_TS_MODS = re.compile(r"(?:export|default|declare|abstract|async)[ \t]+")
_TS_ROWS = _rows(
    (rf"class[ \t]+{_NAME}", "class"),
    (rf"interface[ \t]+{_NAME}", "class"),
    (rf"type[ \t]+{_NAME}[ \t]*[<=]", "class"),
    (rf"(?:const[ \t]+)?enum[ \t]+{_NAME}", "class"),
    (rf"function(?:\*[ \t]*|[ \t]+){_NAME}", "function"),
    (rf"(?P<kw>const|let)[ \t]+{_NAME}", "value"),  # a function or a constant: decided from the rest of the line
)
_GO_ROWS = _rows(
    (r"func[ \t]*\((?P<recv>[^)]*)\)[ \t]*" + _NAME, "method"),
    (rf"func[ \t]+{_NAME}", "function"),
    (rf"type[ \t]+{_NAME}", "class"),
    (rf"(?:const|var)[ \t]+{_NAME}", "constant"),
)
_GO_RECEIVER = re.compile(r"(?:\w+[ \t]+)?\*?[ \t]*(?P<type>\w+)")
_GO_GROUP = re.compile(r"(?P<kw>const|var|type)[ \t]*\([ \t]*(?://.*)?$")
_GO_ENTRY = re.compile(r"[ \t]+(?P<name>[A-Za-z_]\w*)")
_RUST_MODS = re.compile(r'(?:pub(?:\([^)]{0,20}\))?|unsafe|async|const|default|extern(?:[ \t]+"[^"]{0,12}")?)[ \t]+')
_RUST_ROWS = _rows(
    (rf"fn[ \t]+{_NAME}", "function"),
    (rf"(?:struct|enum|trait|union|type)[ \t]+{_NAME}", "class"),
)
_RUST_IMPL = re.compile(r"impl(?:<[^>]*>)?[ \t]+(?P<rest>.*)")
_RUST_PATH = re.compile(r"[&*]?(?:mut[ \t]+|dyn[ \t]+)?(?P<path>[\w:]+)")
_KOTLIN_MODS = re.compile(
    r"(?:public|private|internal|protected|open|abstract|sealed|data|enum|annotation|inner|override|suspend|inline|"
    r"tailrec|operator|infix|const|lateinit|final|expect|actual|value)[ \t]+")
_KOTLIN_ROWS = _rows(
    (rf"(?:class|object|interface)[ \t]+{_NAME}", "class"),
    (r"fun[ \t]+(?:<[^>]*>[ \t]*)?(?:[\w$<>?]+\.)?" + _NAME + r"[ \t]*\(", "function"),
)
_RUBY_ROWS = _rows(
    (r"(?:class|module)[ \t]+(?P<name>[\w:]+)", "class"),
    (r"def[ \t]+(?:self\.)?(?P<name>\w+)", "function"),
)
_PHP_MODS = re.compile(r"(?:abstract|final|readonly)[ \t]+")
_PHP_ROWS = _rows(
    (rf"(?:class|interface|trait|enum)[ \t]+{_NAME}", "class"),
    (rf"function[ \t]+&?[ \t]*{_NAME}[ \t]*\(", "function"),
)
_SWIFT_MODS = re.compile(
    r"(?:public|open|private|fileprivate|internal|final|indirect|static|mutating|override|convenience|required|"
    r"@[A-Za-z_]\w*)[ \t]+")
_SWIFT_ROWS = _rows(
    (rf"(?:class|struct|enum|protocol|actor)[ \t]+{_NAME}", "class"),
    (rf"func[ \t]+{_NAME}", "function"),
)
_SCALA_MODS = re.compile(r"(?:private|protected|final|sealed|abstract|case|implicit|override|lazy)[ \t]+")
_SCALA_ROWS = _rows(
    (rf"(?:class|object|trait|enum)[ \t]+{_NAME}", "class"),
    (rf"def[ \t]+{_NAME}", "function"),
)
_C_TYPE = re.compile(r"(?:typedef[ \t]+)?(?:enum[ \t]+(?:class[ \t]+|struct[ \t]+)?|struct[ \t]+|class[ \t]+|union[ \t]+)" + _NAME)

_TABLE = {  # lang -> (modifier pattern, rows, the modifiers that show a definition is exported)
    "typescript": (_TS_MODS, _TS_ROWS, ("export",)),
    "tsx": (_TS_MODS, _TS_ROWS, ("export",)),
    "javascript": (_TS_MODS, _TS_ROWS, ("export",)),
    "rust": (_RUST_MODS, _RUST_ROWS, ("pub",)),
    "kotlin": (_KOTLIN_MODS, _KOTLIN_ROWS, ("public",)),
    "ruby": (None, _RUBY_ROWS, ()),
    "php": (_PHP_MODS, _PHP_ROWS, ()),
    "swift": (_SWIFT_MODS, _SWIFT_ROWS, ("public", "open")),
    "scala": (_SCALA_MODS, _SCALA_ROWS, ()),
}

# --- imports ---

_GO_PACKAGE = re.compile(r"package[ \t]+(?P<p>\w+)")
_GO_IMPORT_ONE = re.compile(r'import[ \t]+(?:(?P<alias>[\w.]+)[ \t]+)?"(?P<path>[^"]+)"')
_GO_IMPORT_OPEN = re.compile(r"import[ \t]*\([ \t]*(?://.*)?$")
_GO_IMPORT_ROW = re.compile(r'[ \t]*(?:(?P<alias>[\w.]+)[ \t]+)?"(?P<path>[^"]+)"')
_JAVA_PACKAGE = re.compile(r"package[ \t]+(?P<p>[\w$.]+)[ \t]*;")
_JAVA_IMPORT = re.compile(r"[ \t]*import[ \t]+(?P<static>static[ \t]+)?(?P<path>[\w$.*]+)[ \t]*;")
_CS_NAMESPACE = re.compile(r"[ \t]*namespace[ \t]+(?P<p>[\w.]+)")
_CS_USING = re.compile(
    r"[ \t]*(?:global[ \t]+)?using[ \t]+(?P<static>static[ \t]+)?(?:(?P<alias>[\w$]+)[ \t]*=[ \t]*)?(?P<path>[\w.]+)[ \t]*;")
_JS_IMPORT_OPEN = re.compile(r"import[ \t]+(?:type[ \t]+)?(?:[\w$]+[ \t]*,[ \t]*)?\{[^}]*$")
_JS_EXPORT_OPEN = re.compile(r"export[ \t]+(?:type[ \t]+)?\{[^}]*$")
_JS_REQUIRE_ONE = re.compile(r"(?:const|let|var)[ \t]+(?P<n>[\w$]+)[ \t]*=[ \t]*require[ \t]*\(")
_JS_REQUIRE_MANY = re.compile(r"(?:const|let|var)[ \t]+\{(?P<b>[^}]*)\}[ \t]*=[ \t]*require[ \t]*\(")
_JS_REQUIRE_BARE = re.compile(r"require[ \t]*\(")
_JS_EQ_REQUIRE = re.compile(r"(?:type[ \t]+)?(?P<n>[\w$]+)[ \t]*=[ \t]*require[ \t]*\(")
_JS_PENDING_MAX = 100  # lines a multi-line import is followed over

# --- Java and C# ---

_JAVA_KINDS = ("class", "interface", "enum", "record", "@interface")
_CS_KINDS = ("class", "struct", "interface", "record", "enum", "delegate")
_JC_MODS = frozenset((
    "public", "private", "protected", "internal", "static", "abstract", "final", "sealed", "partial", "readonly", "ref",
    "unsafe", "new", "file", "strictfp", "non-sealed", "volatile", "transient", "native", "synchronized", "default",
    "async", "virtual", "override", "extern", "required"))
_STATEMENTS = frozenset((
    "return", "throw", "await", "else", "if", "for", "foreach", "while", "switch", "catch", "lock", "using", "yield",
    "case", "do", "try", "finally", "goto", "break", "continue", "var", "new", "assert"))
_JAVA_ANNOTATION = re.compile(r"@[\w.]+(?:\([^)]*\))?[ \t]*")
_CS_ATTRIBUTE = re.compile(r"\[[^\]]*\][ \t]*")
_TOKEN_NAME = re.compile(r"[\w$]+")
_C_STATEMENTS = frozenset(("if", "else", "for", "while", "switch", "return", "do", "case", "sizeof", "typedef", "define", "defined"))
_C_NAME = re.compile(r"[*&~]*(?P<name>[\w$]+(?:::[\w$]+)?)$")


class _Type:
    """A type a Java or C# line opened: where it sits, what it is called and whether it is visible."""

    def __init__(self, indent: int, name: str, exported: bool, interface: bool) -> None:
        self.indent = indent
        self.name = name
        self.exported = exported
        self.interface = interface
        self.members: int | None = None  # the indent of its first method or constant


class _Reader:
    def __init__(self, lang: str) -> None:
        self.lang = lang
        self.defs: list[Def] = []
        self.imports: list[Import] = []
        self.seen: set[str] = set()
        self.package = ""
        self.drops = {"definitions": 0, "imports": 0}
        self.go_block = ""  # the `const`, `var` or `type` group a Go line is inside, or "import"
        self.go_indent: str | None = None
        self.types: list[_Type] = []
        self.pending: tuple[int, str, int] | None = None  # a multi-line JS import: its line, text so far, lines taken

    # --- the one pass ---

    def read(self, lines: list[str]) -> Facts:
        lang = self.lang
        for number, raw in enumerate(lines, 1):
            line = raw[:LINE_MAX].rstrip("\r\t ")
            if not line:
                continue
            if self.pending is not None:  # the lines of a multi-line JavaScript import
                self.js_imports(number, line)
            elif lang in ("java", "csharp"):
                self.nominal(number, line)
            elif lang == "go":
                self.go(number, line)
            elif line[0] not in " \t":
                self.column_zero(number, line)
        notes = [f"dropped {n} {kind} with names outside {_NAME_SET}" for kind, n in self.drops.items() if n]
        defs, imports = self.defs, self.imports
        if len(defs) > MAX_DEFS:
            notes.append(f"cut definitions from {len(defs)} to {MAX_DEFS}")
            defs = defs[:MAX_DEFS]
        if len(imports) > MAX_IMPORTS:
            notes.append(f"cut imports from {len(imports)} to {MAX_IMPORTS}")
            imports = imports[:MAX_IMPORTS]
        return Facts(lang=lang, defs=tuple(defs), imports=tuple(imports), package=self.package, notes=tuple(notes))

    # --- records ---

    def add(self, name: str, kind: str, line: int, exported: bool) -> None:
        if ident(name) is None:
            self.drops["definitions"] += 1
        elif name not in self.seen:
            self.seen.add(name)
            self.defs.append(Def(name, kind, line, line, "", "", exported))

    def bind(self, mod: str, name: str, alias: str, level: int, line: int) -> None:
        """One import record, dropped (and counted) when `check_facts` would refuse it."""
        js = self.lang in _JS
        if (specifier(mod) if js else module(mod)) is None or (name not in ("", "*") and ident(name) is None):
            self.drops["imports"] += 1
        elif alias != "" and ident(alias) is None:
            self.drops["imports"] += 1
        else:
            self.imports.append(Import(mod, name, alias, level, line))

    def set_package(self, name: str) -> None:
        if not self.package and module(name) is not None:
            self.package = name

    # --- languages read at column 0 ---

    def column_zero(self, number: int, line: str) -> None:
        lang = self.lang
        if lang in _JS:  # the imports on the way
            self.js_imports(number, line)
        if lang in ("c", "cpp"):
            self.c_line(number, line)
            return
        mods_pattern, rows, export_mods = _TABLE[lang]
        rest, mods = _strip(mods_pattern, line)
        exported = any(m.startswith(export_mods) for m in mods) if export_mods else False
        if lang == "rust":
            self.rust_impl(number, rest, exported)
        for pattern, kind in rows:
            m = pattern.match(rest)
            if m is None:
                continue
            name = m.group("name")
            if lang == "ruby":
                name = name.replace("::", ".")
            if kind == "value":
                self.js_value(number, rest, m, exported)
            elif name not in ("extends", "implements"):
                self.add(name, kind, number, exported)
            return

    def js_value(self, number: int, rest: str, m: re.Match[str], exported: bool) -> None:
        tail = rest[m.end():].lstrip()
        value = tail.split("=", 1)[1].lstrip() if "=" in tail else ""
        if _JS_FUNCTION_VALUE.match(value) or (_JS_ARROW_HEAD.match(value) and "=>" in value):
            self.add(m.group("name"), "function", number, exported)
        elif m.group("kw") == "const" and not _JS_REQUIRE_CALL.match(value):
            self.add(m.group("name"), "constant", number, exported)

    def rust_impl(self, number: int, rest: str, exported: bool) -> None:
        m = _RUST_IMPL.match(rest)
        if m is None:
            return
        target = m.group("rest")
        if " for " in target:
            target = target.split(" for ", 1)[1]
        p = _RUST_PATH.match(target.lstrip())
        if p is not None:
            self.add(p.group("path").rsplit("::", 1)[-1], "class", number, exported)

    def c_line(self, number: int, line: str) -> None:
        if line[0] in "#/*}{)":
            return
        if "(" not in line:
            m = _C_TYPE.match(line)
            use = line.endswith(";") and "{" not in line  # `struct stat st;` or `class W;`: not a definition
            if m is not None and not use:
                self.add(m.group("name"), "class", number, False)
            return
        if line.endswith(";"):
            return
        head = line.split("(", 1)[0]
        if any(ch in head for ch in "=;{}\"'"):
            return
        tokens = head.split()
        if len(tokens) < 2 or tokens[0] in _C_STATEMENTS:
            return
        m = _C_NAME.match(tokens[-1]) if "<" not in tokens[-1] else None
        if m is not None and m.group("name") not in _C_STATEMENTS:
            self.add(m.group("name").replace("::", "."), "function", number, False)

    # --- JavaScript family imports ---

    def js_imports(self, number: int, line: str) -> None:
        if self.pending is not None:
            start, text, taken = self.pending
            text = f"{text} {line.strip()}"
            if "}" in line or taken >= _JS_PENDING_MAX:
                self.pending = None
                self.js_statement(start, text)
            else:
                self.pending = (start, text, taken + 1)
            return
        if _JS_IMPORT_OPEN.match(line) or _JS_EXPORT_OPEN.match(line):
            self.pending = (number, line, 1)
            return
        if line.startswith(("import", "export", "const", "let", "var", "require")):
            self.js_statement(number, line)

    def js_statement(self, number: int, line: str) -> None:
        cut = min((i for i in (line.find('"'), line.find("'")) if i >= 0), default=-1)
        if cut < 0:
            return
        quote = line[cut]
        end = line.find(quote, cut + 1)
        if end < 0:
            return
        mod, clause, after = line[cut + 1:end], line[:cut].strip(), line[end + 1:].lstrip()
        if clause.startswith(("import", "export")):
            self.js_from(number, clause, mod)
            return
        if not after.startswith(")"):
            return
        m = _JS_REQUIRE_ONE.fullmatch(clause)
        if m is not None:
            self.bind(mod, "default", m.group("n"), 0, number)
            return
        m = _JS_REQUIRE_MANY.fullmatch(clause)
        if m is not None:
            for entry in m.group("b").split(","):
                names = [p.strip() for p in entry.split(":")]
                if len(names) == 1 and names[0]:
                    self.bind(mod, names[0], names[0], 0, number)
                elif len(names) == 2 and names[0] and names[1]:
                    self.bind(mod, names[0], names[1], 0, number)
                elif entry.strip():
                    self.drops["imports"] += 1
            return
        if _JS_REQUIRE_BARE.fullmatch(clause):
            self.bind(mod, "", "", 0, number)

    def js_from(self, number: int, clause: str, mod: str) -> None:
        keyword = clause.split(None, 1)[0] if clause.split() else ""
        body = clause[len(keyword):].strip()
        if keyword == "import" and not body:
            self.bind(mod, "", "", 0, number)
            return
        if keyword == "import":
            m = _JS_EQ_REQUIRE.fullmatch(body)
            if m is not None:
                self.bind(mod, "default", m.group("n"), 0, number)
                return
        if not body.endswith("from"):
            return
        body = body[:-4].strip()
        if body.startswith("type ") or body.startswith("type{"):
            body = body[4:].strip()
        if "{" in body:
            before, _, inner = body.partition("{")
            before = before.strip().rstrip(",").strip()
            if before and keyword == "import":
                self.bind(mod, "default", before, 0, number)
            for entry in inner.split("}", 1)[0].split(","):
                self.js_specifier(mod, entry, number)
            return
        for part in body.split(","):
            words = part.split()
            if not words:
                continue
            if words[0] == "*":
                if len(words) == 1:
                    self.bind(mod, "*", "", 0, number)
                elif len(words) == 3 and words[1] == "as":
                    self.bind(mod, "*", words[2], 0, number)
                else:
                    self.drops["imports"] += 1
            elif len(words) == 1 and keyword == "import":
                self.bind(mod, "default", words[0], 0, number)
            else:
                self.drops["imports"] += 1

    def js_specifier(self, mod: str, entry: str, number: int) -> None:
        words = entry.split()
        if words and words[0] == "type" and len(words) in (2, 4):
            words = words[1:]
        if len(words) == 1:
            self.bind(mod, words[0], words[0], 0, number)
        elif len(words) == 3 and words[1] == "as":
            self.bind(mod, words[0], words[2], 0, number)
        elif words:
            self.drops["imports"] += 1

    # --- Go ---

    def go(self, number: int, line: str) -> None:
        if self.go_block:
            if self.go_entry(number, line):
                return
        if line[0] in " \t":
            return
        if line.startswith("package") and not self.package:
            m = _GO_PACKAGE.match(line)
            if m is not None:
                self.set_package(m.group("p"))
            return
        if line.startswith("import"):
            if _GO_IMPORT_OPEN.match(line):
                self.go_block, self.go_indent = "import", None
                return
            m = _GO_IMPORT_ONE.match(line)
            if m is not None:
                self.go_import(m, number)
            return
        m = _GO_GROUP.match(line)
        if m is not None:
            self.go_block, self.go_indent = m.group("kw"), None
            return
        for pattern, kind in _GO_ROWS:
            m = pattern.match(line)
            if m is None:
                continue
            name = m.group("name")
            if kind == "method":
                r = _GO_RECEIVER.match(m.group("recv").strip())
                if r is None:
                    return
                owner = r.group("type")
                self.add(f"{owner}.{name}", "method", number, _upper(name) and _upper(owner))
            elif name != "_":
                self.add(name, kind, number, _upper(name))
            return

    def go_entry(self, number: int, line: str) -> bool:
        """Read `line` inside a grouped block; whether it was one (a `)` or a line at column 0 ends the block)."""
        if line[0] not in " \t":
            self.go_block = ""
            return False
        if self.go_block == "import":
            m = _GO_IMPORT_ROW.match(line)
            if m is not None:
                self.go_import(m, number)
            return True
        indent = line[: len(line) - len(line.lstrip(" \t"))]
        m = _GO_ENTRY.match(line)
        if m is not None and self.go_indent in (None, indent) and m.group("name") != "_":
            self.go_indent = indent
            name = m.group("name")
            self.add(name, "class" if self.go_block == "type" else "constant", number, _upper(name))
        return True

    def go_import(self, m: re.Match[str], number: int) -> None:
        path, alias = m.group("path"), m.group("alias") or ""
        if alias == ".":
            self.bind(path, "*", "", 0, number)
        else:
            self.bind(path, "", alias, 0, number)

    # --- Java and C# ---

    def nominal(self, number: int, line: str) -> None:
        java = self.lang == "java"
        body = line.lstrip(" \t")
        indent = len(line) - len(body)
        if body.startswith("{") or body.startswith(("//", "/*", "*")):
            return
        while self.types and self.types[-1].indent >= indent:
            self.types.pop()
        if java:
            m = _JAVA_PACKAGE.match(line)
            if m is not None:
                self.set_package(m.group("p"))
                return
            m = _JAVA_IMPORT.match(line)
            if m is not None:
                self.java_import(m, number)
                return
        else:
            m = _CS_NAMESPACE.match(line)
            if m is not None:
                self.set_package(m.group("p"))
                return
            m = _CS_USING.match(line)
            if m is not None:
                self.cs_using(m, number)
                return
        body = _strip_annotations(body, java)
        tokens = body.split(None, 16)
        if self.type_line(number, indent, body, tokens, java):
            return
        if self.types:
            self.member(number, indent, body, java)

    def java_import(self, m: re.Match[str], number: int) -> None:
        path, level = m.group("path"), 1 if m.group("static") else 0
        head, _, last = path.rpartition(".")
        if not head or not last:
            self.drops["imports"] += 1
        elif last == "*":
            self.bind(head, "*", "", level, number)
        else:
            self.bind(head, last, last, level, number)

    def cs_using(self, m: re.Match[str], number: int) -> None:
        path, alias = m.group("path"), m.group("alias") or ""
        if m.group("static"):
            self.bind(path, "*", "", 1, number)
        elif alias:
            head, _, last = path.rpartition(".")
            if not head or not last:
                self.drops["imports"] += 1
            else:
                self.bind(head, last, alias, 0, number)
        else:
            self.bind(path, "*", "", 0, number)

    def type_line(self, number: int, indent: int, body: str, tokens: list[str], java: bool) -> bool:
        kinds = _JAVA_KINDS if java else _CS_KINDS
        mods: set[str] = set()
        for i, token in enumerate(tokens):
            if token in kinds:
                name = self.type_name(body, tokens, i)
                if name is None:
                    return False
                parent = self.types[-1] if self.types else None
                interface = token in ("interface", "@interface")
                exported = ("public" in mods or "protected" in mods or (parent is not None and parent.interface))
                exported = exported and (parent is None or parent.exported)
                qualified = f"{parent.name}.{name}"[: NAME_MAX + 1] if parent is not None else name  # past NAME_MAX it is refused anyway
                self.add(qualified, "class", number, exported)
                if token != "delegate":
                    self.types.append(_Type(indent, qualified, exported, interface))
                return True
            if token not in _JC_MODS:
                return False
            mods.add(token)
        return False

    def type_name(self, body: str, tokens: list[str], i: int) -> str | None:
        if tokens[i] == "delegate":
            head = body.split("(", 1)[0].split()
            tail = head[-1] if len(head) > i + 1 else ""
            m = _TOKEN_NAME.match(tail.split("<", 1)[0])
            return m.group(0) if m is not None else None
        j = i + 1
        if tokens[i] == "record" and j < len(tokens) and tokens[j] in ("class", "struct"):
            j += 1
        if j >= len(tokens):
            return None
        m = _TOKEN_NAME.match(tokens[j])
        return m.group(0) if m is not None else None

    def member(self, number: int, indent: int, body: str, java: bool) -> None:
        owner = self.types[-1]
        if indent <= owner.indent or (owner.members is not None and indent != owner.members):
            return
        paren = body.find("(")
        stop = min((i for i in (body.find("="), body.find(";")) if i >= 0), default=-1)
        if paren >= 0 and (stop < 0 or paren < stop):
            made = self.method_parts(body[:paren], owner, indent)
            kind = "method"
        elif stop >= 0:
            made = self.constant_parts(body[:stop], java)
            kind = "constant"
        else:
            return
        if made is None:
            return
        name, tokens = made
        owner.members = indent
        exported = owner.exported and ("public" in tokens or "protected" in tokens or owner.interface)
        self.add(f"{owner.name}.{name}", kind, number, exported)

    def method_parts(self, head: str, owner: _Type, indent: int) -> tuple[str, list[str]] | None:
        if any(ch in head for ch in "=;{}\"'"):
            return None
        if head.rstrip().endswith(">"):  # a generic method: `M<T, U>` is `M`
            head = head[: head.rfind("<")] if "<" in head else head
        tokens = head.split()
        if len(tokens) < 2 or tokens[0] in _STATEMENTS or not _TOKEN_NAME.fullmatch(tokens[-1]):
            return None
        name = tokens[-1]
        if name in _STATEMENTS:
            return None
        if name == owner.name.rsplit(".", 1)[-1]:  # a constructor is not a definition, but it fixes the member indent
            if owner.members is None:
                owner.members = indent
            return None
        return name, tokens[:-1]

    def constant_parts(self, head: str, java: bool) -> tuple[str, list[str]] | None:
        if any(ch in head for ch in "{}\"'()") or head.rstrip().endswith(">"):
            return None
        tokens = head.split()
        if len(tokens) < 3 or not _TOKEN_NAME.fullmatch(tokens[-1]) or tokens[0] in _STATEMENTS:
            return None
        found = set(tokens)
        constant = {"static", "final"} <= found if java else ("const" in found or {"static", "readonly"} <= found)
        return (tokens[-1], tokens[:-1]) if constant else None


_JS_FUNCTION_VALUE = re.compile(r"(?:async[ \t]*\(|async[ \t]+function|async[ \t]+[\w$]+[ \t]*=>|function\b)")
_JS_ARROW_HEAD = re.compile(r"(?:\(|[\w$]+[ \t]*=>)")
_JS_REQUIRE_CALL = re.compile(r"require[ \t]*\(")


def _upper(name: str) -> bool:
    return name[:1].isupper()


def _strip(pattern: re.Pattern[str] | None, line: str) -> tuple[str, list[str]]:
    """`line` without its leading modifiers (at most `_MODS_MAX` of them), and the modifiers."""
    mods: list[str] = []
    while pattern is not None and len(mods) < _MODS_MAX:
        m = pattern.match(line)
        if m is None:
            break
        mods.append(m.group(0).strip())
        line = line[m.end():]
    return line, mods


def _strip_annotations(body: str, java: bool) -> str:
    """`body` without leading Java annotations (never `@interface`) or C# attributes, at most four."""
    for _ in range(4):
        if java and body.startswith("@") and not body.startswith("@interface"):
            m = _JAVA_ANNOTATION.match(body)
        elif not java and body.startswith("["):
            m = _CS_ATTRIBUTE.match(body)
        else:
            break
        if m is None:
            break
        body = body[m.end():]
    return body
