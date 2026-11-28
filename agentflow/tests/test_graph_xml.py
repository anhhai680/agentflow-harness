"""graph_xml: a safe, capped XML reader. A DTD is refused before any entity is declared, let alone expanded."""

from __future__ import annotations

import time

import pytest

from agentflow import graph_xml

LAUGHS = b'<?xml version="1.0"?><!DOCTYPE lolz [<!ENTITY lol "lol"><!ENTITY lol2 "&lol;&lol;&lol;&lol;">]><Project>&lol2;</Project>'
EXTERNAL = b'<?xml version="1.0"?><!DOCTYPE p SYSTEM "http://127.0.0.1:9/x.dtd"><Project/>'
PARAM = b'<?xml version="1.0"?><!DOCTYPE p [<!ENTITY % e SYSTEM "file:///etc/passwd">%e;]><Project/>'


@pytest.mark.parametrize("doc", [LAUGHS, EXTERNAL, PARAM])
def test_a_dtd_is_refused_before_any_entity(doc):
    started = time.monotonic()
    assert graph_xml.parse(doc) == "xml declares a DTD"
    assert time.monotonic() - started < 0.5


def test_a_deep_billion_laughs_with_ten_levels_finishes_at_once():
    entities = '<!ENTITY a0 "lol">' + "".join(f'<!ENTITY a{i} "{"&a%d;" % (i - 1) * 10}">' for i in range(1, 10))
    doc = f'<?xml version="1.0"?><!DOCTYPE z [{entities}]><z>&a9;</z>'.encode()
    started = time.monotonic()
    assert graph_xml.parse(doc) == "xml declares a DTD"
    assert time.monotonic() - started < 0.5


def test_depth_and_count_caps():
    assert graph_xml.parse(b"<a>" * 64 + b"</a>" * 64) != "xml nests deeper than 64"
    assert graph_xml.parse(b"<a>" * 65 + b"</a>" * 65) == "xml nests deeper than 64"
    assert graph_xml.parse(b"<a>" + b"<b/>" * 20_001 + b"</a>") == "xml has more than 20000 elements"
    assert not isinstance(graph_xml.parse(b"<a>" + b"<b/>" * 19_999 + b"</a>"), str)


def test_the_tree_keeps_local_names_attributes_text_and_lines():
    root = graph_xml.parse(b'<p xmlns="urn:x" xmlns:q="urn:q">\n  <a q:k="1" j="2">  hi  </a>\n  <b/>\n</p>')
    assert isinstance(root, graph_xml.Element)
    assert root.name == "p" and root.line == 1
    a, b = root.children
    assert (a.name, a.attrs, a.text, a.line) == ("a", {"k": "1", "j": "2"}, "hi", 2)
    assert (b.name, b.line, b.children) == ("b", 3, ())


def test_text_is_cut_and_a_bom_is_read():
    root = graph_xml.parse(b"\xef\xbb\xbf<a>" + b"x" * 5000 + b"</a>")
    assert isinstance(root, graph_xml.Element)
    assert len(root.text) == graph_xml.TEXT_MAX


def test_malformed_and_odd_input_is_a_note_never_a_raise():
    assert graph_xml.parse(b"<a>\n<b>\n</a>") == "xml is not well formed (line 3)"
    assert graph_xml.parse(b"") == "xml is not well formed (line 1)"
    assert graph_xml.parse(b"\xff\xfe\x00garbage") .startswith("xml is not well formed")
    assert graph_xml.parse(b"<a/><b/>").startswith("xml is not well formed")


def test_an_entity_reference_to_an_undeclared_entity_is_malformed_not_fetched():
    assert graph_xml.parse(b"<a>&nope;</a>").startswith("xml is not well formed")
