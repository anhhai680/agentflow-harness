"""graph_python: definitions, imports and references from `ast`, and facts `check_facts` always accepts."""

from __future__ import annotations

import json

from agentflow import graph_python
from agentflow import graph_model as gm
from agentflow.graph_python import extract

SRC = b'''"""Run cap: hold a run until a slot frees.

More text."""
import os.path
import a.b as ab
from . import sibling
from ..pkg.mod import helper as h, Other
LIMIT = 64
_private = 1

class Cap(Base):
    """Holds one slot."""
    def hold(self, run: "Run", *, wait: float = 1.0) -> bool:
        return h(run) and ab.go(os.path.join("a"))
    def _free(self): ...

async def main(argv: list[str] | None = None) -> int:
    def inner(): return Other()
    return Cap().hold(None)
'''


def _roundtrip(data: bytes) -> gm.Facts:
    """The facts for `data`, proven to pass `check_facts` unchanged."""
    facts = extract("pkg/mod.py", data)
    checked = gm.check_facts(gm.to_json(facts), "python", data.count(b"\n") + 1)
    assert checked == facts
    return facts


def test_definitions():
    f = extract("pkg/run_cap.py", SRC)
    assert f.doc == "Run cap: hold a run until a slot frees."
    assert [(d.name, d.kind, d.exported) for d in f.defs] == [
        ("LIMIT", "constant", True),
        ("Cap", "class", True),
        ("Cap.hold", "method", True),
        ("Cap._free", "method", False),
        ("main", "function", True),
    ]
    hold = f.defs[2]
    assert hold.signature == "def hold(self, run: 'Run', *, wait: float=...) -> bool"  # R22: no default's value
    assert (hold.line, hold.end) == (13, 14) and f.defs[1].doc == "Holds one slot."
    assert f.defs[1].signature == "class Cap(Base)"
    assert f.defs[4].signature == "async def main(argv: list[str] | None=...) -> int"
    assert f.defs[4].doc == ""


CANARY = "zqxcanary7731"


def test_no_default_or_class_keyword_value_reaches_a_signature():
    """A default can hold a secret, as a constant's value can (R13): every one is written `...`."""
    src = f'''class Conf(Base, metaclass=Meta, token="{CANARY}", **extra):
    def connect(self, url="https://u:{CANARY}@h", /, port=5432, *args, key=b"{CANARY}", retries, **kw) -> None:
        ...
def call(fn=lambda: "{CANARY}", data={{"k": "{CANARY}"}}): ...
async def later(*, wait: float = len("{CANARY}")): ...
class Inline(**{{"token": "{CANARY}"}}): ...
'''.encode()
    defs = {d.name: d.signature for d in _roundtrip(src).defs}
    assert CANARY not in repr(defs)
    assert defs == {
        "Conf": "class Conf(Base, metaclass=Meta, token=..., **extra)",  # a `metaclass` name is kept, its value is not
        "Conf.connect": "def connect(self, url=..., /, port=..., *args, key=..., retries, **kw) -> None",
        "call": "def call(fn=..., data=...)",
        "later": "async def later(*, wait: float=...)",
        "Inline": "class Inline(**...)",
    }


def test_imports():
    assert [(i.module, i.name, i.alias, i.level) for i in extract("pkg/run_cap.py", SRC).imports] == [
        ("os.path", "", "os", 0),
        ("a.b", "", "ab", 0),
        ("", "sibling", "sibling", 1),
        ("pkg.mod", "helper", "h", 2),
        ("pkg.mod", "Other", "Other", 2),
    ]


def test_references():
    refs = {(r.name, r.scope) for r in extract("pkg/run_cap.py", SRC).refs}
    assert refs == {
        ("h", "Cap.hold"),
        ("ab.go", "Cap.hold"),
        ("os.path.join", "Cap.hold"),
        ("Other", "main"),
        ("Cap", "main"),
    }  # `Base` is neither imported nor defined here: no Ref


def test_ref_keeps_the_first_line_once_per_name_and_scope():
    src = b"import os\n\ndef f():\n    pass\n\ndef g():\n    x = 1\n    os.getcwd()\n    return os.getcwd()\n"
    refs = extract("m.py", src).refs
    assert [(r.name, r.scope, r.line) for r in refs] == [("os.getcwd", "g", 8)]


def test_a_store_or_a_call_base_still_reaches_the_import():
    src = b"import ab\nimport cd\nab.x = 1\ncd.make().go()\n"
    assert {r.name for r in extract("m.py", src).refs} == {"ab", "cd.make"}


def test_star_import_and_plain_dotted_import():
    f = extract("m.py", b"from x.y import *\nimport p.q\n")
    assert [(i.module, i.name, i.alias, i.level) for i in f.imports] == [("x.y", "*", "", 0), ("p.q", "", "p", 0)]


def test_nothing_nested_deeper_is_a_definition():
    src = b"class A:\n    class B:\n        def deep(self): ...\n    x = 1\n    X = 2\n\nif True:\n    def cond(): ...\n"
    assert [d.name for d in extract("m.py", src).defs] == ["A"]


def test_a_decorated_function_starts_at_its_def_line():
    f = extract("m.py", b"@dec\n@other\ndef f(x):\n    return x\n")
    assert (f.defs[0].line, f.defs[0].end) == (3, 4)


def test_syntax_error_gives_an_empty_facts_with_a_note():
    assert extract("m.py", b"def f(:\n") == gm.empty("python", "SyntaxError")


def test_deep_nesting_gives_a_note_and_no_exception():
    f = _roundtrip(b"x = " + b"(" * 3000 + b")" * 3000 + b"\n")
    assert f.notes and not f.defs


def test_a_deep_operator_chain_does_not_crash():
    f = _roundtrip(b"X = " + b"-" * 4000 + b"1\n")
    assert f.lang == "python"


def test_bytes_that_are_not_utf8_give_a_note():
    f = _roundtrip(b"# \xff\xfe\ndef f(): ...\n")
    assert f.notes and not f.defs


def test_a_null_byte_gives_a_note():
    assert _roundtrip(b"x = 1\x00\n").notes


def test_a_name_outside_ascii_is_dropped_and_counted_once():
    f = _roundtrip("def café(): ...\ndef ok(): ...\ndef naïve(): ...\n".encode())
    assert [d.name for d in f.defs] == ["ok"]
    assert len(f.notes) == 1 and "2" in f.notes[0]


def test_non_ascii_imports_and_references_are_dropped():
    src = "import café\nimport os\nfrom os import é\nos.pâth\nx = os.sep\n".encode()
    f = _roundtrip(src)
    assert [(i.module, i.alias) for i in f.imports] == [("os", "os")]
    assert {r.name for r in f.refs} == {"os.sep"}
    assert len(f.notes) >= 2


def test_6000_functions_are_cut_to_max_defs_with_a_note():
    src = b"".join(b"def f%d(): ...\n" % i for i in range(6000))
    f = _roundtrip(src)
    assert len(f.defs) == gm.MAX_DEFS and f.defs[0].name == "f0"
    assert any("definitions" in n for n in f.notes)


def test_imports_and_refs_are_cut_to_their_caps_with_a_note():
    imports = b"".join(b"import m%d\n" % i for i in range(gm.MAX_IMPORTS + 5))
    f = _roundtrip(imports)
    assert len(f.imports) == gm.MAX_IMPORTS and any("imports" in n for n in f.notes)
    refs = b"import os\ndef f():\n" + b"".join(b"    os.a%d\n" % i for i in range(gm.MAX_REFS + 5))
    g = _roundtrip(refs)
    assert len(g.refs) == gm.MAX_REFS and any("references" in n for n in g.notes)


def test_a_very_long_name_is_dropped():
    long = b"x" * 300
    f = _roundtrip(b"def " + long + b"(): ...\ndef ok(): ...\n")
    assert [d.name for d in f.defs] == ["ok"] and f.notes


def test_cr_only_line_endings_stay_inside_the_files_line_count():
    f = _roundtrip(b"def f():\r    return 1\rdef g():\r    return 2\r")
    assert all(1 <= d.line <= d.end for d in f.defs)


def test_the_source_is_never_executed():
    f = _roundtrip(b"import sys\nraise SystemExit(3)\n1 / 0\ndef f(): ...\n")
    assert [d.name for d in f.defs] == ["f"]


def test_free_text_is_clean_and_short():
    src = b'def f(a="x\\ny"):\n    """first\\x0bline\n    second"""\n'
    f = _roundtrip(src)
    assert "\n" not in f.defs[0].signature and len(f.defs[0].signature) <= gm.SIGNATURE_MAX
    assert f.defs[0].doc == "first line"


def test_every_edge_case_and_the_brief_source_round_trip():
    _roundtrip(SRC)
    _roundtrip(b"")
    _roundtrip(b"def f(:\n")
    _roundtrip(b"\n\n\n")
    _roundtrip(b'"""only a docstring"""')
    _roundtrip(b"X: int = 3\nclass C(metaclass=M, k=1): ...\nasync def a(): ...\n")


def test_the_module_imports_only_the_standard_library_and_graph_model():
    import agentflow.graph_python as gp

    with open(gp.__file__, encoding="utf-8") as fh:
        lines = fh.read().splitlines()
    assert not any("yaml" in line for line in lines)
    engine = [line for line in lines if line.startswith(("from agentflow", "import agentflow"))]
    assert engine == [
        "from agentflow.graph_bind import merge_how",
        "from agentflow.graph_bind_python import annotated_name, collection_of, dotted",
        "from agentflow.graph_bind_python import read as read_wiring",
        "from agentflow.graph_http_python import read as read_http",
        "from agentflow.graph_model import (",
    ]
    import agentflow.graph_bind_python as bp

    with open(bp.__file__, encoding="utf-8") as fh:
        bind_lines = fh.read().splitlines()
    assert not any("yaml" in line for line in bind_lines)
    assert [line for line in bind_lines if line.startswith(("from agentflow", "import agentflow"))] == [
        "from agentflow.graph_bind import (",
        "from agentflow.graph_model import TABLE_NAME, Bind, Import, Ref, Wire, ident"]
    import agentflow.graph_http_python as hp

    with open(hp.__file__, encoding="utf-8") as fh:
        http_lines = fh.read().splitlines()
    assert not any("yaml" in line for line in http_lines)
    assert [line for line in http_lines if line.startswith(("from agentflow", "import agentflow"))] == [
        "from agentflow.graph_bind import AS_VIEW",
        "from agentflow.graph_http import (",
        "from agentflow.graph_model import DOC_MAX, MAX_ROUTES, ROUTE_METHODS, Call, Import, Route, ident, text"]


FASTAPI = '''
from fastapi import APIRouter
router = APIRouter(prefix="/v1")

@router.get("/greetings/{name}")
def read_greeting(name: str) -> str:
    """Read one greeting."""

@router.api_route("/greetings", methods=["POST", "put"])
async def add_greeting(): ...
'''


def test_fastapi_routes_join_the_router_prefix():
    facts = graph_python.extract("api.py", FASTAPI.encode())
    assert [(r.method, r.path, r.name, r.line) for r in facts.routes] == [
        ("GET", "/v1/greetings/:", "read_greeting", 5), ("POST", "/v1/greetings", "add_greeting", 9),
        ("PUT", "/v1/greetings", "add_greeting", 9)]
    assert facts.routes[0].doc == "Read one greeting."
    assert facts.routes[0].signature == "GET /v1/greetings/{name}"


def test_a_token_in_a_written_path_reaches_neither_the_key_nor_the_signature():  # final audit L1, L2
    src = ('from fastapi import APIRouter\nr = APIRouter(prefix="/hooks")\n'
           '@r.post("/{team}xoxb4711a1b2c3d4e5f6a7b8c9d0e1f2")\ndef hook(team): ...\n'
           '@r.get("/plain/ghp0123456789abcdefABCDEF0123")\ndef plain(): ...\n')
    facts = graph_python.extract("h.py", src.encode())
    assert [(r.method, r.path, r.signature) for r in facts.routes] == [
        ("POST", "/hooks/:", "POST /hooks/{}"), ("GET", "/hooks/plain/:", "GET /hooks/plain/{}")]
    dumped = json.dumps(gm.to_json(facts))
    assert "xoxb4711" not in dumped and "ghp0123456789" not in dumped


def test_flask_blueprint_converters_and_default_method():
    src = 'from flask import Blueprint\nbp = Blueprint("u", __name__, url_prefix="/users")\n@bp.route("/<int:id>")\ndef one(id): ...\n'
    assert [(r.method, r.path) for r in graph_python.extract("u.py", src.encode()).routes] == [("GET", "/users/:")]


def test_an_empty_or_slash_path_is_the_prefix_alone():
    src = 'from flask import Blueprint\nbp = Blueprint("u", __name__, url_prefix="/users")\n@bp.route("/")\ndef all(): ...\n'
    assert graph_python.extract("u.py", src.encode()).routes[0].path == "/users"


def test_stacked_decorators_and_async_handlers():
    src = ('from fastapi import FastAPI\napp = FastAPI()\nclass X:\n    pass\n'
           '@app.get("/a/b")\n@app.get("/c/d")\nasync def h(): ...\n')
    assert [(r.path, r.line) for r in graph_python.extract("m.py", src.encode()).routes] == [("/a/b", 5), ("/c/d", 5)]


def test_no_route_without_the_gate_and_none_from_an_fstring():
    assert graph_python.extract("m.py", b'@router.get("/a/b")\ndef h(): ...\n').routes == ()
    facts = graph_python.extract("m.py", b'from fastapi import APIRouter\nr = APIRouter()\nP = "/x"\n@r.get(f"{P}/y")\ndef h(): ...\n')
    assert facts.routes == () and "routes_skipped: 1" in facts.notes


def test_python_calls():
    src = ('import requests\nBASE = "http://lib"\n'
           'requests.post(f"{BASE}/v1/greetings", json={})\n'
           's = requests.Session()\ns.get("/users/" + uid)\n'
           'requests.request("delete", url="/users/1/x")\n'
           'requests.get(url_var)\n')
    calls = graph_python.extract("c.py", src.encode()).calls
    assert [(c.method, c.path, c.line, c.how) for c in calls] == [
        ("POST", "/v1/greetings", 3, "client"), ("GET", "/users/:", 5, "client"), ("DELETE", "/users/1/x", 6, "client")]


def test_test_client_calls_and_the_call_gate():
    src = 'from fastapi.testclient import TestClient\nclient = TestClient(None)\nclient.get("/v1/greetings/ann")\n'
    assert graph_python.extract("t.py", src.encode()).calls[0].path == "/v1/greetings/ann"
    assert graph_python.extract("t.py", b'd = {}\nd.get("/a/b")\n').calls == ()


def test_a_call_url_keeps_no_secret():
    src = 'import httpx\nhttpx.get("https://bot:s3cret@h:8080/v1/x?key=abc")\nhttpx.get("https://h/services/T0123/B0456/XyZ8aBc9dEf0gHi1jKl2")\n'
    facts = graph_python.extract("c.py", src.encode())
    assert [c.path for c in facts.calls] == ["/v1/x", "/services/T0123/B0456/:"]
    assert "s3cret" not in json.dumps(gm.to_json(facts))


def test_route_and_call_facts_pass_check_facts_and_a_route_decorator_is_not_a_call():
    src = (FASTAPI + "from fastapi.testclient import TestClient\nc = TestClient(None)\nc.get('/v1/greetings/x')\n").encode()
    facts = _roundtrip(src)
    assert len(facts.routes) == 3
    assert [c.path for c in facts.calls] == ["/v1/greetings/x"]  # the decorators' `.get(...)` are routes only


def test_hostile_http_shapes_never_raise_and_stay_bounded():
    chain = "+".join(['"/a"'] * 40)
    src = f'import requests\nfrom flask import Flask\napp = Flask(__name__)\nrequests.get({chain})\n@app.route(methods=["GET"])\ndef h(): ...\n'
    facts = _roundtrip(src.encode())
    assert facts.calls == () and "calls_skipped: 1" in facts.notes and "routes_skipped: 1" in facts.notes


def test_a_long_concatenation_chain_parses_and_is_skipped_not_walked_deep():
    chain = "+".join(['"/a"'] * 500)
    facts = _roundtrip(f"import requests\nrequests.get({chain})\n".encode())
    assert facts.lang == "python" and facts.calls == () and "calls_skipped: 1" in facts.notes


def test_the_operand_boundary_is_sixteen():
    def calls(n: int):
        chain = "+".join(['"/a"'] + ['"/b"'] * (n - 1))
        return _roundtrip(f"import requests\nrequests.get({chain})\n".encode())
    assert [c.path for c in calls(16).calls] == ["/a/b/b/b/b/b/b/b/b/b/b/b/b/b/b/b"]
    over = calls(17)
    assert over.calls == () and "calls_skipped: 1" in over.notes


def test_a_huge_methods_list_is_cut_fast_and_counts_one_skip():
    import time

    methods = ", ".join(f'"M{n}"' for n in range(20000))
    src = f'from flask import Flask\napp = Flask(__name__)\n@app.route("/a/b", methods=[{methods}])\ndef h(): ...\n'
    start = time.monotonic()
    facts = _roundtrip(src.encode())
    assert time.monotonic() - start < 3
    assert facts.routes == () and "routes_skipped: 1" in facts.notes


def test_a_handler_gives_at_most_sixteen_routes():
    decos = "".join(f'@app.get("/a/p{n}")\n' for n in range(20))
    facts = _roundtrip(f"from fastapi import FastAPI\napp = FastAPI()\n{decos}def h(): ...\n".encode())
    assert len(facts.routes) == 16 and "routes_skipped: 4" in facts.notes


def test_an_empty_methods_list_and_a_pathless_call_are_counted():
    empty = b'from flask import Flask\napp = Flask(__name__)\n@app.route("/a/b", methods=[])\ndef h(): ...\n'
    facts = _roundtrip(empty)
    assert facts.routes == () and "routes_skipped: 1" in facts.notes
    src = b'import requests\nrequests.get(f"{x}")\nrequests.get(a + b)\nrequests.get(url)\nrequests.get(obj.url)\nrequests.get(build())\n'
    facts = _roundtrip(src)
    assert facts.calls == () and "calls_skipped: 2" in facts.notes
