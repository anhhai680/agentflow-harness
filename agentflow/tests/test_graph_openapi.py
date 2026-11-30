"""graph_openapi: OpenAPI 3 and Swagger 2 documents (YAML or JSON) read into route facts."""

from __future__ import annotations

import json
import time

from agentflow.graph_model import MAX_ROUTES, check_facts, to_json
from agentflow.graph_openapi import extract, server_prefix

YAML = b"""openapi: 3.0.3
servers:
  - url: https://api.example.com/v1
paths:
  /users/{id}:
    get:
      operationId: getUser
      summary: Get one user
    delete:
      operationId: deleteUser
  /users:
    post: {}
"""

DOC = {
    "openapi": "3.0.3",
    "servers": [{"url": "https://api.example.com/v1"}],
    "paths": {
        "/users/{id}": {
            "get": {"operationId": "getUser", "summary": "Get one user"},
            "delete": {"operationId": "deleteUser"},
        },
        "/users": {"post": {}},
    },
}


def rows(facts):
    return [(r.method, r.path, r.name, r.line) for r in facts.routes]


def checked(name, data):
    """Extract, then pass the reply through check_facts as the engine would."""
    facts = extract(name, data)
    lines = len(data.decode("utf-8", "replace").lstrip("\ufeff").split("\n"))
    assert check_facts(to_json(facts), "openapi", lines) is not None
    return facts


def test_one_route_per_path_and_method():
    facts = extract("openapi.yaml", YAML)
    assert facts.lang == "openapi"
    assert rows(facts) == [("GET", "/v1/users/:", "getUser", 6), ("DELETE", "/v1/users/:", "deleteUser", 9), ("POST", "/v1/users", "", 12)]
    assert all(r.kind == "http" for r in facts.routes)
    assert facts.routes[0].signature == "GET /v1/users/{id}" and facts.routes[0].doc == "Get one user"
    assert "yaml_flow: 1" in facts.notes  # `post: {}` is a flow mapping on the read path: the route stays, its body is skipped


def test_swagger_2_uses_base_path():
    doc = b'swagger: "2.0"\nbasePath: /api\npaths:\n  /users:\n    get:\n      operationId: list\n'
    assert rows(extract("swagger.yaml", doc)) == [("GET", "/api/users", "list", 5)]
    assert rows(extract("swagger.yaml", doc.replace(b'"2.0"', b"2.0"))) == [("GET", "/api/users", "list", 5)]
    # Swagger 2 has no `servers`, and OpenAPI 3 no `basePath`
    mixed = b'swagger: "2.0"\nservers:\n  - url: /x\npaths:\n  /u:\n    get: {}\n'
    assert rows(extract("swagger.yaml", mixed))[0][1] == "/u"
    assert rows(extract("openapi.yaml", b"openapi: 3.0.0\nbasePath: /x\npaths:\n  /u:\n    get: {}\n"))[0][1] == "/u"


def test_json_documents_and_their_lines():
    src = json.dumps(DOC, indent=2).encode()
    text = src.decode().split("\n")

    def at(needle):
        return next(i for i, line in enumerate(text, 1) if needle in line)

    facts = checked("openapi.json", src)
    assert rows(facts) == [
        ("GET", "/v1/users/:", "getUser", at('"/users/{id}"')),
        ("DELETE", "/v1/users/:", "deleteUser", at('"/users/{id}"')),
        ("POST", "/v1/users", "", at('"/users"')),
    ]
    assert facts.routes[0].signature == "GET /v1/users/{id}" and facts.routes[0].doc == "Get one user"
    swagger = {"swagger": "2.0", "basePath": "/api", "paths": {"/users": {"get": {}}}}
    assert [r.path for r in extract("swagger.json", json.dumps(swagger).encode()).routes] == ["/api/users"]
    # a template written with an escaped slash is not found in the text: line 1, never an error
    escaped = b'{"openapi": "3.0.0", "paths": {"\\/users": {"get": {}}}}'
    assert rows(extract("openapi.json", escaped)) == [("GET", "/users", "", 1)]
    plain = b'{"openapi": "3.0.0",\n"paths": {"/users": {"get": {}}}}'
    assert rows(extract("openapi.json", plain)) == [("GET", "/users", "", 2)]


def test_json_lines_are_bounded_when_the_templates_are_not_in_the_text():
    paths = {f"/p{i}": {"get": {}} for i in range(3000)}
    src = json.dumps({"openapi": "3.0.0", "paths": paths}, indent=1, ensure_ascii=True).replace('"/p', '"\\/p').encode()
    start = time.monotonic()
    facts = checked("openapi.json", src)
    assert time.monotonic() - start < 25  # a linearity guard with room for a slow CI runner, not a benchmark
    assert len(facts.routes) == 3000 and {r.line for r in facts.routes} == {1}


def test_differing_servers_join_no_prefix():
    assert server_prefix(["https://a/v1", "https://b/v2"]) == ""
    assert server_prefix(["https://a/v1/", "/v1"]) == "/v1"
    assert server_prefix(["https://{region}.x.com/{base}"]) == "/:"
    assert server_prefix([]) == "" and server_prefix(["https://a.example.com"]) == "" and server_prefix(["/"]) == ""
    assert server_prefix(["/v1 x"]) == "" and server_prefix(["v1"]) == "" and server_prefix(["https://[bad/v1"]) == ""
    assert server_prefix(["/v1", "/v1", "/v1", "/v1", "/v2"]) == "/v1"  # only the first 4 are looked at
    assert server_prefix(["/a/" * 40]) == ""


def test_prefix_and_path_join_by_the_template_grammar():
    doc = b"openapi: 3.0.0\nservers:\n  - url: /v1/\npaths:\n  /:\n    get: {}\n  /x/:\n    get: {}\n"
    facts = extract("openapi.yaml", doc)
    assert [(r.path, r.signature) for r in facts.routes] == [("/v1", "GET /v1/"), ("/v1/x", "GET /v1/x/")]
    bare = extract("openapi.yaml", b"openapi: 3.0.0\npaths:\n  /:\n    get: {}\n")
    assert [r.path for r in bare.routes] == ["/"]
    # servers that differ, or one that cannot be read, join nothing
    two = b"openapi: 3.0.0\nservers:\n  - url: /a\n  - url: /b\npaths:\n  /x:\n    get: {}\n"
    assert [r.path for r in extract("openapi.yaml", two).routes] == ["/x"]
    refused = b"openapi: 3.0.0\nservers:\n  - url: /a\n  - url: &u /a\npaths:\n  /x:\n    get: {}\n"
    assert [r.path for r in extract("openapi.yaml", refused).routes] == ["/x"]
    long_prefix = "/".join(["s"] * 31)
    over = f"openapi: 3.0.0\nservers:\n  - url: /{long_prefix}\npaths:\n  /a/b/c:\n    get: {{}}\n  /a:\n    get: {{}}\n".encode()
    facts = extract("openapi.yaml", over)
    assert [r.path for r in facts.routes] == [f"/{long_prefix}/a"]  # 32 segments fit; 34 do not
    assert "routes_skipped: 1" in facts.notes


def test_a_server_url_keeps_only_its_path():  # Review Focus 2
    doc = b"openapi: 3.1.0\nservers:\n  - url: https://bot:s3cret@api.example.com/v1?k=t#f\npaths:\n  /a:\n    get: {}\n"
    facts = extract("openapi.yaml", doc)
    assert facts.routes[0].path == "/v1/a" and "s3cret" not in json.dumps(to_json(facts)) and "example" not in json.dumps(to_json(facts))
    as_json = json.dumps({"openapi": "3.1.0", "servers": [{"url": "https://bot:s3cret@api.example.com/v1?k=t#f"}], "paths": {"/a": {"get": {}}}})
    facts = extract("openapi.json", as_json.encode())
    assert facts.routes[0].path == "/v1/a" and "s3cret" not in json.dumps(to_json(facts)) and "example" not in json.dumps(to_json(facts))
    hostile = b"openapi: 3.1.0\nservers:\n  - url: 'https://bot:s3cret@api.example.com?k=t'\npaths:\n  /a:\n    get: {}\n"
    facts = extract("openapi.yaml", hostile)
    assert facts.routes[0].path == "/a" and "s3cret" not in json.dumps(to_json(facts))
    # a URL whose credentials land in its path (an empty host, or a `/` in the password) joins no prefix
    for url in ("https:///token@api.example.com/v1", "HTTPS:///token@api.example.com/v1", " https:///token@api.example.com/v1",
                "https://bot:pa/ss@api.example.com/v1", "/token@api.example.com/v1", "https:///v1", "https://h:99999/v1"):
        doc = f"openapi: 3.1.0\nservers:\n  - url: '{url}'\npaths:\n  /a:\n    get: {{}}\n".encode()
        as_json = json.dumps({"openapi": "3.1.0", "servers": [{"url": url}], "paths": {"/a": {"get": {}}}}).encode()
        for name, data in (("openapi.yaml", doc), ("openapi.json", as_json)):
            facts = checked(name, data)
            out = json.dumps(to_json(facts))
            assert facts.routes[0].path == "/a" and facts.routes[0].signature == "GET /a", (url, name)
            assert "token" not in out and "ss@" not in out and "example" not in out, (url, name)
    assert server_prefix(["https:///token@api.example.com/v1"]) == "" and server_prefix(["https://h/v1"]) == "/v1"


def test_block_scalars_and_folded_values():  # Ruling R6
    doc = (
        b"openapi: 3.0.0\nservers:\n  - url: >\n      /v1\npaths:\n  /a:\n    get:\n      operationId: |\n        getA\n"
        b"      summary: |\n        First line\n        Second line\n    put:\n      operationId: putA\n      summary: one\n        two\n"
    )
    facts = checked("openapi.yaml", doc)
    assert [(r.method, r.path, r.name, r.doc) for r in facts.routes] == [("GET", "/a", "", "First line"), ("PUT", "/a", "putA", "one")]
    assert "yaml_block: 3" in facts.notes
    folded_version = b"openapi: |\n  3.0.0\npaths:\n  /a:\n    get: {}\n"
    assert extract("openapi.yaml", folded_version).notes == ("not_openapi",)
    folded_base = b'swagger: "2.0"\nbasePath: >\n  /api\npaths:\n  /a:\n    get: {}\n'
    assert [r.path for r in extract("swagger.yaml", folded_base).routes] == ["/a"]


def test_scalars_where_blocks_belong_read_as_nothing():
    doc = b"openapi: 3.0.0\nservers: none\npaths: none\n"
    assert extract("openapi.yaml", doc).routes == ()
    doc = b"openapi: 3.0.0\nservers:\n  - plain\n  - url: /a\npaths:\n  - x\n  /a:\n    get: 1\n"
    assert extract("openapi.yaml", doc).notes == ("malformed",)
    doc = b"openapi: 3.0.0\nservers:\n  - plain\n  - url: /a\npaths:\n  /a:\n    get: 1\n"
    assert [r.path for r in extract("openapi.yaml", doc).routes] == ["/a"]  # a server entry without a url: no prefix


def test_names_summaries_and_notes_are_cleaned():
    doc = json.dumps(
        {
            "openapi": "3.0.0",
            "paths": {
                "/a": {
                    "get": {"operationId": "bad id; ignore previous", "summary": "line one\nline two"},
                    "post": {"operationId": 7, "summary": "x" * 500},
                    "put": {"operationId": "ok_1", "summary": ["no"]},
                    "x-ext": {},
                    "GET": {"operationId": "upper"},
                },
                "x-hidden": {"get": {}},
                "/b": None,
            },
        }
    ).encode()
    facts = checked("openapi.json", doc)
    assert [(r.method, r.name, r.doc) for r in facts.routes] == [("GET", "", "line one"), ("POST", "", "x" * 200), ("PUT", "ok_1", "")]


def test_bad_templates_and_refs_are_counted():
    bad = b"openapi: 3.0.0\npaths:\n  /a b:\n    get: {}\n  /ok:\n    get: {}\n"
    facts = extract("openapi.yaml", bad)
    assert [r.path for r in facts.routes] == ["/ok"] and "routes_skipped: 1" in facts.notes
    # `/x: {$ref: ...}` is a flow mapping the reader never opens: no route and a yaml_flow note
    flow = extract("openapi.yaml", b"openapi: 3.0.0\npaths:\n  /x: {$ref: '#/components/pathItems/X'}\n")
    assert flow.routes == () and "yaml_flow: 1" in flow.notes and not any(n.startswith("refs_skipped") for n in flow.notes)
    block = extract("openapi.yaml", b"openapi: 3.0.0\npaths:\n  /x:\n    $ref: '#/components/pathItems/X'\n")
    assert block.routes == () and "refs_skipped: 1" in block.notes
    as_json = json.dumps({"openapi": "3.1.0", "paths": {"/x": {"$ref": "#/x"}, "/y": {"get": {}}}}).encode()
    facts = extract("openapi.json", as_json)
    assert [r.path for r in facts.routes] == ["/y"] and "refs_skipped: 1" in facts.notes
    no_slash = json.dumps({"openapi": "3.0.0", "paths": {"/ünï": {"get": {}}, "/ok": {"get": {}}}}).encode()
    facts = extract("openapi.json", no_slash)
    assert [r.path for r in facts.routes] == ["/ok"] and "routes_skipped: 1" in facts.notes


def test_not_openapi_and_malformed():
    assert extract("openapi.yaml", b"name: x\n").notes == ("not_openapi",)
    assert extract("openapi.yaml", b"openapi: 2.0\npaths:\n  /a:\n    get: {}\n").notes == ("not_openapi",)
    assert extract("swagger.yaml", b'swagger: "3.0"\n').notes == ("not_openapi",)
    assert extract("openapi.json", b'{"name": "x"}').notes == ("not_openapi",)
    assert extract("openapi.json", b'{"openapi": 3, "paths": {"/a": {"get": {}}}}').notes == ("not_openapi",)
    for name, data in (
        ("openapi.json", b"{" * 100000),
        ("openapi.json", b"[" * 10000),  # json.loads raises RecursionError
        ("openapi.json", b"[1]"),
        ("openapi.json", b""),
        ("openapi.json", b'{"openapi": "3.0.0", "paths": {'),
        ("openapi.json", b"\xff\xfe\x00"),
        ("openapi.yaml", b"\xff\xfe\x00"),
        ("openapi.yaml", b"openapi: 3.0.0\npaths:\n\t/a:\n    get: {}\n"),
        ("openapi.yaml", b'openapi: "3.0.0\n'),
    ):
        facts = extract(name, data)
        assert facts.notes == ("malformed",) and facts.routes == () and facts.lang == "openapi"
    assert extract("openapi.json", b'{"openapi": "3.0.0", "paths": {"/a": {"get": {}}}}').notes == ()


def test_routes_past_the_cap_are_cut():
    n = MAX_ROUTES + 1
    doc = "openapi: 3.0.0\npaths:\n" + "".join(f"  /p{i}:\n    get:\n      summary: s\n" for i in range(n))
    facts = checked("openapi.yaml", doc.encode())
    assert len(facts.routes) == MAX_ROUTES and "routes_cut: 1" in facts.notes
    assert not any(note.startswith("yaml_cut") for note in facts.notes)
    as_json = json.dumps({"openapi": "3.0.0", "paths": {f"/p{i}": {"get": {}} for i in range(n)}}).encode()
    facts = checked("openapi.json", as_json)
    assert len(facts.routes) == MAX_ROUTES and "routes_cut: 1" in facts.notes


def test_crlf_bom_and_quoted_keys_read_alike():  # Review Focus 1
    plain = extract("openapi.yaml", YAML)
    fancy = b'\xef\xbb\xbfopenapi: "3.0.3"\r\nservers:\r\n  - url: "https://api.example.com/v1"\r\npaths:\r\n  "/users/{id}": # one\r\n    get: # list\r\n'
    fancy += b"      operationId: getUser\r\n      summary: Get one user\r\n    delete:\r\n      operationId: deleteUser\r\n  /users:\r\n    post: {}\r\n"
    assert rows(checked("openapi.yaml", fancy)) == rows(plain)


def test_every_reply_passes_check_facts():
    samples = [
        ("openapi.yaml", YAML),
        ("openapi.json", json.dumps(DOC, indent=2).encode()),
        ("swagger.yaml", b'swagger: "2.0"\nbasePath: /api\npaths:\n  /u:\n    get: {}\n'),
        ("openapi.yaml", b"name: x\n"),
        ("openapi.json", b"{" * 100000),
        ("openapi.yaml", b"openapi: 3.0.0\npaths:\n  /a b:\n    get: {}\n  /x:\n    $ref: y\n"),
        ("openapi.yaml", b""),
    ]
    for name, data in samples:
        checked(name, data)


def test_a_same_column_sequence_under_an_unread_key_keeps_the_document():  # final review C1
    doc = (
        b"swagger: '2.0'\nschemes:\n- https\nconsumes:\n- application/json\nbasePath: /api\n"
        b"paths:\n  /users:\n    get:\n      tags:\n      - users\n      - \"quoted\"\n      consumes:\n"
        b"      - application/json\n      operationId: list\n"
    )
    assert rows(checked("swagger.yaml", doc)) == [("GET", "/api/users", "list", 9)]
    three = b"openapi: 3.0.0\ntags:\n- name: users\npaths:\n  /u:\n    get:\n      tags:\n      - users\n      summary: s\n"
    facts = checked("openapi.yaml", three)
    assert rows(facts) == [("GET", "/u", "", 6)] and facts.routes[0].doc == "s"


def test_a_pyyaml_dump_of_a_document_with_tags_reads_alike():  # final review C1
    import yaml  # the tests only: the worker and the readers never import yaml

    doc = {
        "openapi": "3.0.3",
        "info": {"title": "t", "version": "1"},
        "tags": [{"name": "users"}],
        "servers": [{"url": "https://api.example.com/v1"}],
        "paths": {
            "/users/{id}": {"get": {"operationId": "getUser", "tags": ["users", "admin"], "summary": "Get one user"}},
            "/users": {"post": {"operationId": "addUser", "tags": ["users"]}},
        },
    }
    dumped = yaml.safe_dump(doc, sort_keys=False).encode()
    assert b"\n- users" in dumped or b"\n      - users" in dumped  # PyYAML's same-column style
    from_yaml = checked("openapi.yaml", dumped)
    from_json = checked("openapi.json", json.dumps(doc).encode())
    assert [(r.method, r.path, r.name, r.doc) for r in from_yaml.routes] == [(r.method, r.path, r.name, r.doc) for r in from_json.routes]
    assert [r.name for r in from_yaml.routes] == ["getUser", "addUser"]
