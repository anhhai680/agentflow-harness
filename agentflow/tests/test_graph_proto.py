"""graph_proto: .proto files (proto2, proto3, editions) read into package, imports, defs, type refs and RPC routes."""

from __future__ import annotations

import time

from agentflow.graph_model import MAX_DEFS, MAX_IMPORTS, MAX_REFS, MAX_ROUTES, check_facts, empty, to_json
from agentflow.graph_proto import DEPTH_MAX, TOKENS_MAX, extract

GREET = b"""syntax = "proto3";
package toylib.greet.v1;
import "google/protobuf/timestamp.proto";
import public "toylib/common/v1/common.proto";
message HelloRequest { string name = 1; toylib.common.v1.Locale locale = 2; message Inner {} }
service Greeter {
  rpc SayHello (HelloRequest) returns (stream HelloReply) { option deprecated = true; }
}
"""


def checked(facts, data: bytes):
    """`facts` after a round trip through `check_facts`, which must accept it as it is."""
    again = check_facts(to_json(facts), "proto", data.count(b"\n") + 1)
    assert again == facts
    return again


def route_rows(facts):
    return [(r.kind, r.method, r.path, r.name, r.line, r.signature, r.doc) for r in facts.routes]


def test_package_imports_defs_refs_and_routes():
    f = extract("proto/toylib/greet/v1/greet.proto", GREET)
    assert f.lang == "proto"
    assert f.package == "toylib.greet.v1"
    assert [i.module for i in f.imports] == ["google/protobuf/timestamp.proto", "toylib/common/v1/common.proto"]
    assert [(i.name, i.alias, i.level, i.line) for i in f.imports] == [("", "", 0, 3), ("", "", 0, 4)]
    assert [(d.name, d.signature) for d in f.defs] == [
        ("HelloRequest", "message HelloRequest"),
        ("HelloRequest.Inner", "message Inner"),
        ("Greeter", "service Greeter"),
    ]
    assert [(d.kind, d.line, d.end, d.doc, d.exported) for d in f.defs] == [
        ("class", 5, 5, "", True),
        ("class", 5, 5, "", True),
        ("class", 6, 8, "", True),
    ]
    assert [(r.name, r.line, r.scope) for r in f.refs] == [("toylib.common.v1.Locale", 5, "")]
    assert [(r.path, r.signature, r.line) for r in f.routes] == [("toylib.greet.v1.Greeter/SayHello", "SayHello(HelloRequest) returns (stream HelloReply)", 7)]
    assert route_rows(f) == [("rpc", "SayHello", "toylib.greet.v1.Greeter/SayHello", "SayHello", 7, "SayHello(HelloRequest) returns (stream HelloReply)", "")]
    assert f.notes == ()
    checked(f, GREET)


def test_package_order_and_a_missing_package():
    late = b'import "a/b.proto";\nservice Greeter { rpc SayHello (A) returns (B); }\npackage toylib.greet.v1;\n'
    f = extract("late.proto", late)
    assert f.package == "toylib.greet.v1"
    assert [i.module for i in f.imports] == ["a/b.proto"]
    assert [r.path for r in f.routes] == ["toylib.greet.v1.Greeter/SayHello"]  # the package counts wherever it is written

    after = b'syntax = "proto3";\nimport "a/b.proto";\npackage toylib.greet.v1;\nservice Greeter { rpc SayHello (A) returns (B); }\n'
    g = extract("after.proto", after)
    assert g.package == "toylib.greet.v1"
    assert [r.path for r in g.routes] == ["toylib.greet.v1.Greeter/SayHello"]

    bare = b'syntax = "proto3";\nimport "a/b.proto";\nservice Greeter {\n  rpc SayHello (A) returns (B);\n}\n'
    h = extract("bare.proto", bare)
    assert h.package == ""
    assert [i.module for i in h.imports] == ["a/b.proto"]  # its imports still give edges
    assert route_rows(h) == [("rpc", "SayHello", "Greeter/SayHello", "SayHello", 4, "SayHello(A) returns (B)", "")]
    checked(h, bare)


def test_proto2_editions_maps_oneofs_extend_and_leading_dots():
    proto2 = b"""syntax = "proto2";
package acme.legacy;
import weak "other/old.proto";
message Old {
  required string id = 1;
  optional a.b.Thing thing = 2 [default = FOO, (acme.opt) = { x: 1 y: { z: [1, 2] } }];
  repeated .root.Pkg.Item items = 3;
  extensions 100 to 199;
  extensions 200 to max [declaration = { number: 200 full_name: ".a.b" type: ".c.D" }];
  reserved 4, 5 to 9;
  reserved "old_name", "other";
  map<string, .a.b.V> values = 10;
  map<string, string> plain = 11;
  map<int32, Local> locals = 12;
  oneof choice {
    string name = 13;
    x.y.Pick pick = 14;
    group Inner = 15 { optional int32 deep = 1; optional z.W deeper = 2; }
  }
  enum Mode { option allow_alias = true; A = 0; B = 1 [deprecated = true]; reserved 2; }
  optional group Extra = 16 { optional int32 v = 1; }
}
extend a.b.M { optional int32 ext = 100; optional c.d.Y yy = 101; }
extend .root.Base { optional int32 more = 200; }
enum Color { RED = 0; GREEN = 1; }
"""
    f = extract("old.proto", proto2)
    assert f.notes == ()
    assert f.package == "acme.legacy"
    assert [i.module for i in f.imports] == ["other/old.proto"]
    assert [d.name for d in f.defs] == ["Old", "Old.Mode", "Color"]
    assert [d.signature for d in f.defs] == ["message Old", "enum Mode", "enum Color"]
    old = f.defs[0]
    assert (old.line, old.end) == (4, 22)
    assert [r.name for r in f.refs] == [
        "a.b.Thing",
        ".root.Pkg.Item",
        ".a.b.V",
        "x.y.Pick",
        "z.W",
        "a.b.M",
        "c.d.Y",
        ".root.Base",
    ]
    assert not f.routes
    checked(f, proto2)

    edition = b"""edition = "2023";
package acme.next.v2;
import option "acme/opts.proto";
option features.field_presence = IMPLICIT;
export message Exported { string a = 1 [features.(acme.f).x = true]; acme.shared.v1.Thing t = 2; }
local enum Hidden { H = 0; }
service Svc {
  option (acme.svc) = { a: [ { b: 1 } ] };
  rpc Both (stream .acme.shared.v1.Req) returns (stream acme.shared.v1.Resp);
  rpc Plain (Req) returns (Resp) {}
  rpc Opt (Req) returns (Resp) { option idempotency_level = NO_SIDE_EFFECTS; };
}
"""
    g = extract("next.proto", edition)
    assert g.notes == ()
    assert g.package == "acme.next.v2"
    assert [i.module for i in g.imports] == ["acme/opts.proto"]
    assert [(d.name, d.signature) for d in g.defs] == [("Exported", "message Exported"), ("Hidden", "enum Hidden"), ("Svc", "service Svc")]
    assert [r.name for r in g.refs] == ["acme.shared.v1.Thing", ".acme.shared.v1.Req", "acme.shared.v1.Resp"]
    assert [(r.method, r.path, r.signature) for r in g.routes] == [
        ("Both", "acme.next.v2.Svc/Both", "Both(stream .acme.shared.v1.Req) returns (stream acme.shared.v1.Resp)"),
        ("Plain", "acme.next.v2.Svc/Plain", "Plain(Req) returns (Resp)"),
        ("Opt", "acme.next.v2.Svc/Opt", "Opt(Req) returns (Resp)"),
    ]
    assert [r.line for r in g.routes] == [9, 10, 11]
    checked(g, edition)


def test_nested_names_and_def_ends():
    src = b"""package p;
message A {
  message B {
    enum E { X = 0; }
    message C {
    }
  }
  oneof o { string s = 1; }
  message D {}
}
"""
    f = extract("n.proto", src)
    assert [(d.name, d.line, d.end) for d in f.defs] == [
        ("A", 2, 10),
        ("A.B", 3, 7),
        ("A.B.E", 4, 4),
        ("A.B.C", 5, 6),
        ("A.D", 9, 9),
    ]
    checked(f, src)


def test_comments_and_strings_change_nothing():
    plain = b"""package p;
message A { string a = 1; }
service S { rpc Y (A) returns (A); }
"""
    noisy = b"""package p; /* } service X { */
// message Nope { rpc Z (A) returns (A);
message A { string a = 1; option x = "}{"; option y = '{{{'; // rpc Y (A) returns (A) {
}
/* a multi-line
   comment with } and { and "
*/ service S { // rpc W (A) returns (A);
  option (s) = "a \\" } \\" b";
  rpc Y (A) returns (A); /* rpc V (A) returns (A); */ }
// trailing } comment with no newline"""
    a = extract("a.proto", plain)
    b = extract("b.proto", noisy)
    assert [d.name for d in b.defs] == [d.name for d in a.defs] == ["A", "S"]
    assert [(r.path, r.method) for r in b.routes] == [(r.path, r.method) for r in a.routes] == [("p.S/Y", "Y")]
    assert b.notes == ()
    # a comment keeps the line count: the service starts on the line where its keyword is
    assert [(d.name, d.line, d.end) for d in b.defs] == [("A", 3, 4), ("S", 7, 9)]
    assert b.routes[0].line == 9
    checked(b, noisy)


def test_crlf_and_a_bom_read_like_the_plain_file():
    crlf = GREET.replace(b"\n", b"\r\n")
    assert extract("a.proto", b"\xef\xbb\xbf" + crlf) == extract("a.proto", GREET)


def test_unterminated_comment_or_string_is_malformed():
    bad = (
        b'package p;\n/* never closed\nmessage A {}\n',
        b'package p;\nmessage A { option x = "open; }\n',
        b"package p;\nmessage A { option x = 'open; }\n",
        b'package p;\nmessage A { option x = "open\\',
        b'import "a.proto',
        b"/*",
        b"/*/",
    )
    for data in bad:
        assert extract("a.proto", data).notes == ("malformed",), data
        assert extract("a.proto", data) == empty("proto", "malformed")


def test_malformed_shapes_give_nothing_but_the_note():
    bad = (
        b"message A {",  # a body never closed
        b"message A { } }",  # a stray close
        b"message { }",  # no name
        b"message a.b { }",  # a dotted name
        b"message A",  # no body
        b"service S { rpc X A returns (B); }",  # no parenthesis
        b"service S { rpc X (A) (B); }",  # no returns
        b"service S { rpc X (A) returns (B)",  # cut short
        b'import foo;',  # no path
        b'import "a.proto"',  # cut short
        b"package a.b; package c;",  # two packages
        b"package;",
        b"package .a;",
        b"message A { string a = 1 }",  # a statement closed by a brace
        b"message A { int32 a = 1 [(x) = { b: 1 ; }",  # braces never balanced
        b"service S { option (a) = { b: 1 }; rpc X (A) returns (B) { ",
        b"\xff\xfe",  # not UTF-8
    )
    for data in bad:
        f = extract("a.proto", data)
        assert f.notes == ("malformed",), data
        assert not (f.defs or f.imports or f.refs or f.routes or f.package)


def test_an_empty_or_a_blank_file_is_just_empty():
    for data in (b"", b"\n\n  \n", b"// nothing\n", b'syntax = "proto3";\n'):
        f = extract("a.proto", data)
        assert f.lang == "proto" and f.notes == () and not (f.defs or f.imports or f.refs or f.routes)


def test_too_deep_or_too_many_tokens_is_malformed():
    assert extract("a.proto", b"message A {" * 65 + b"}" * 65).notes == ("malformed",)
    assert extract("a.proto", b"message A {" * 100000).notes == ("malformed",)
    start = time.perf_counter()
    assert extract("a.proto", b"; " * 2_000_001).notes == ("malformed",)
    assert time.perf_counter() - start < 30  # a linearity guard with room for a slow CI runner, not a benchmark


def test_the_caps_are_exact():
    assert (TOKENS_MAX, DEPTH_MAX) == (2_000_000, 64)
    at_depth = extract("a.proto", b"message A {" * 64 + b"}" * 64)
    assert at_depth.notes == () and len(at_depth.defs) == 64
    assert extract("a.proto", b"; " * 2_000_000).notes == ()
    options = b"option o = " + b"{ a: " * 64 + b"1" + b" }" * 64 + b";"
    assert extract("a.proto", options).notes == ()
    assert extract("a.proto", b"option o = " + b"{ a: " * 65 + b"1" + b" }" * 65 + b";").notes == ("malformed",)
    # the open messages and an option body count together
    deep = b"message A {" * 63 + b"option o = { a: { b: 1 } };" + b"}" * 63
    assert extract("a.proto", deep).notes == ("malformed",)
    # a flood of comments and blank lines is no token flood
    assert extract("a.proto", b"//\n" * 50000).notes == ()


def test_a_bad_import_path_is_dropped_with_a_note():
    src = b"""package p;
import "/etc/x.proto";
import "../x.proto";
import "./x.proto";
import "ok/x.proto";
import "not_a_proto.txt";
import "a b/c.proto";
import "a\\\\b.proto";
import "";
"""
    f = extract("a.proto", src)
    assert [i.module for i in f.imports] == ["ok/x.proto"]
    assert f.notes == ("imports_skipped: 7",)
    checked(f, src)
    two = extract("a.proto", b'import "/etc/x.proto";\nimport "../x.proto";\n')
    assert two.imports == () and two.notes == ("imports_skipped: 2",)


def test_an_import_path_with_a_dot_or_empty_segment_is_dropped():
    src = b'import "a/./b.proto";\nimport "a//b.proto";\nimport "a/../b.proto";\nimport "a/b/c/d/e/f/g.proto";\n'
    f = extract("a.proto", src)
    assert [i.module for i in f.imports] == ["a/b/c/d/e/f/g.proto"]
    assert f.notes == ("imports_skipped: 3",)
    checked(f, src)


def test_lists_are_cut_to_their_caps_with_a_note():
    imports = b"".join(b'import "a/f%d.proto";\n' % i for i in range(MAX_IMPORTS + 3))
    f = extract("a.proto", imports)
    assert len(f.imports) == MAX_IMPORTS and f.notes == ("imports_skipped: 3",)
    checked(f, imports)

    defs = b"".join(b"message M%d {}\n" % i for i in range(MAX_DEFS + 2))
    g = extract("a.proto", defs)
    assert len(g.defs) == MAX_DEFS and g.notes == ("defs_skipped: 2",)
    checked(g, defs)

    fields = b"message A {" + b"".join(b"x.Y f%d = %d;\n" % (i, i + 1) for i in range(MAX_REFS + 5)) + b"}"
    h = extract("a.proto", fields)
    assert len(h.refs) == MAX_REFS and h.notes == ("refs_skipped: 5",)
    checked(h, fields)

    rpcs = b"service S {" + b"".join(b"rpc R%d (A) returns (B);\n" % i for i in range(MAX_ROUTES + 4)) + b"}"
    r = extract("a.proto", rpcs)
    assert len(r.routes) == MAX_ROUTES and r.notes == ("routes_skipped: 4",)
    checked(r, rpcs)


def test_a_record_check_facts_would_refuse_is_dropped_and_counted():
    long = b"A" * 201
    src = b"message " + long + b" {}\nmessage Ok { x.Y y = 1; " + long + b".Z z = 2; }\nservice S { rpc " + long + b" (A) returns (B); rpc Fine (A) returns (B); }\n"
    f = extract("a.proto", src)
    assert [d.name for d in f.defs] == ["Ok", "S"]
    assert [r.name for r in f.refs] == ["x.Y"]
    assert [r.method for r in f.routes] == ["Fine"]
    assert f.notes == ("defs_skipped: 1", "refs_skipped: 1", "routes_skipped: 1")
    checked(f, src)


def test_a_rpc_whose_method_is_dotted_is_dropped():
    src = b"package p;\nservice S { rpc a.b (A) returns (B); rpc Good (A) returns (B); }\n"
    f = extract("a.proto", src)
    assert [r.method for r in f.routes] == ["Good"]
    assert f.notes == ("routes_skipped: 1",)
    checked(f, src)


def test_a_field_may_be_named_like_a_keyword():
    src = b"""message A {
  string message = 1;
  string option = 2;
  string import = 3;
  string package = 4;
  string service = 5;
  string optional = 6;
  string map = 7;
  x.Y rpc = 8;
}
service S { rpc stream (A) returns (A); rpc Other (stream A) returns (A); }
"""
    f = extract("a.proto", src)
    assert f.notes == ()
    assert [d.name for d in f.defs] == ["A", "S"]
    assert [r.name for r in f.refs] == ["x.Y"]
    assert [r.method for r in f.routes] == ["stream", "Other"]
    assert f.package == "" and f.imports == ()


def test_numbers_and_signs_in_options_do_not_confuse_the_reader():
    src = b"""message A {
  float f = 1 [default = -1.5e-3];
  int32 g = 2 [default = 0x1F, (a.b) = .5];
  string s = 3 [default = "x;y"];
  x.Y y = 4;
}
"""
    f = extract("a.proto", src)
    assert f.notes == ()
    assert [r.name for r in f.refs] == ["x.Y"]
    assert [(d.name, d.end) for d in f.defs] == [("A", 6)]


def test_every_reply_passes_check_facts():
    samples = [
        GREET,
        b"",
        b"message A {",
        b'import "/x.proto";\nmessage B { .a.b.C c = 1; map<string, .d.E> m = 2; }\nservice S { rpc R (stream .a.b.C) returns (.d.E); }\n',
        b"service S { rpc R (A) returns (B); }",
        b"package p.q;\nenum E { A = 0; }\nextend p.q.M { optional x.Y y = 1; }\n",
    ]
    for data in samples:
        f = extract("a.proto", data)
        assert check_facts(to_json(f), "proto", data.count(b"\n") + 1) == f, data
    # the line numbers hold on a file with no trailing newline, too
    tail = b"package p;\nservice S { rpc R (A) returns (B); }"
    f = extract("a.proto", tail)
    assert f.routes[0].line == 2
    assert check_facts(to_json(f), "proto", 2) == f


def test_the_rpc_list_stops_growing_at_the_cap():  # final review, security info
    from agentflow import graph_proto

    rpcs = b"service S {" + b"".join(b"rpc R%d (A) returns (B);\n" % i for i in range(MAX_ROUTES + 40)) + b"}"
    reader = graph_proto._Reader(graph_proto._tokens(rpcs.decode()))
    facts = reader.read()
    assert len(reader.rpcs) == MAX_ROUTES
    assert len(facts.routes) == MAX_ROUTES and facts.notes == ("routes_skipped: 40",)
    assert facts.routes[-1].method == f"R{MAX_ROUTES - 1}"
