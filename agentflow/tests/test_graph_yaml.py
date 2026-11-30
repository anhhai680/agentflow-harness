"""graph_yaml: a one-pass, block-style YAML subset reader that follows no alias and keeps no tree."""

from __future__ import annotations

import time

from agentflow.graph_yaml import Item, scan


def want(path):
    return len(path) <= 4


def want_no_components(path):
    return len(path) <= 4 and path[0] != "components"


def want_no_components_or_info(path):
    return want_no_components(path) and path[0] != "info"


def want_all(path):
    return True


def pairs(result):
    return [(i.path, i.value) for i in result.items]


def test_mappings_sequences_and_the_three_scalar_styles():
    text = "openapi: 3.0.3\nservers:\n  - url: 'https://x/v1'\npaths:\n  /users/{id}:\n    get:\n      operationId: \"getUser\"\n"
    got = {(i.path, i.value, i.line) for i in scan(text, want, 100).items}
    assert (("openapi",), "3.0.3", 1) in got and (("servers", 0, "url"), "https://x/v1", 3) in got
    assert (("paths", "/users/{id}", "get"), None, 6) in got and (("paths", "/users/{id}", "get", "operationId"), "getUser", 7) in got


def test_crlf_bom_quoted_keys_and_comments_read_alike():  # Review Focus 1
    plain = "paths:\n  /a/{x}:\n    get:\n      summary: s\n"
    odd = "\ufeffpaths:\r\n  \"/a/{x}\":   # c\r\n    get: # list\r\n      summary: 's'\r\n"
    assert [(i.path, i.value) for i in scan(plain, want, 9).items] == [(i.path, i.value) for i in scan(odd, want, 9).items]


def test_sequences_report_each_entry_by_its_index():
    text = "servers:\n- url: a\n  description: first\n-   url: \"b\"\n- plain\n-\n  url: c\npaths: {}\n"
    result = scan(text, want, 100)
    assert pairs(result) == [
        (("servers",), None), (("servers", 0), None), (("servers", 0, "url"), "a"), (("servers", 0, "description"), "first"),
        (("servers", 1), None), (("servers", 1, "url"), "b"), (("servers", 2), "plain"),
        (("servers", 3), None), (("servers", 3, "url"), "c"), (("paths",), None)]
    assert result.notes == ("yaml_flow: 1",) and not result.malformed


def test_scalar_details():
    text = (
        "a: 'it''s'  # c\n"
        "b: \"q\\\"x\\\\y\\tz\"\n"
        "c: x#y # comment\n"
        "d: \"multi\n  line\"\n"
        "e: plain\n  continued\n"
        "\"k: v\" : 1\n"
        "f: http://h:1/p\n"
    )
    assert pairs(scan(text, want, 100)) == [
        (("a",), "it's"), (("b",), 'q"x\\y\tz'), (("c",), "x#y"), (("d",), "multi"), (("e",), "plain"),
        (("k: v",), "1"), (("f",), "http://h:1/p")]


def test_aliases_anchors_tags_and_flow_on_the_path_are_counted_and_skipped():
    text = (
        "paths:\n"
        "  /a:\n"
        "    get: &op {operationId: x}\n"
        "    post: *op\n"
        "    put: !!python/object x\n"
        "    patch: {operationId: y}\n"
        "    delete: &d\n"
        "      operationId: z\n"
        "    head:\n"
        "      operationId: h\n"
    )
    result = scan(text, want, 100)
    assert pairs(result) == [
        (("paths",), None), (("paths", "/a"), None), (("paths", "/a", "get"), None), (("paths", "/a", "post"), None),
        (("paths", "/a", "put"), None), (("paths", "/a", "patch"), None), (("paths", "/a", "delete"), None),
        (("paths", "/a", "head"), None), (("paths", "/a", "head", "operationId"), "h")]
    assert result.notes == ("yaml_anchor: 2", "yaml_alias: 1", "yaml_tag: 1", "yaml_flow: 1")
    assert not result.malformed


def test_a_complex_key_is_counted_and_skipped():
    text = "paths:\n  ? /a\n  : get: x\n  /b:\n    get: y\n"
    result = scan(text, want, 100)
    assert pairs(result) == [(("paths",), None), (("paths", "/b"), None), (("paths", "/b", "get"), "y")]
    assert result.notes == ("yaml_complex_key: 1",)


def test_the_same_constructs_off_the_path_change_nothing():
    body = "openapi: 3.0.3\npaths:\n  /a:\n    get:\n      operationId: a\n"
    components = (
        "components:\n"
        "  schemas:\n"
        "    Base: &base {type: object, required: [id]}\n"
        "# a comment at column 0 inside the skipped block\n"
        "    User:\n"
        "      <<: *base\n"
        "      tags: !!set {a, b}\n"
        "      ? complex\n"
        "      : key\n"
        "      title: \"never closed\n"
        "      \tx: a tab after the indent, inside the skipped block\n"
        "      description: |\n"
        "        a: b\n"
        "        - c\n"
    )
    plain = scan(body, want_no_components, 100)
    noisy = scan(body + components, want_no_components, 100)
    assert noisy.items == plain.items and noisy.notes == () and not noisy.malformed
    first = scan(components + body, want_no_components, 100)
    assert pairs(first) == pairs(plain) and first.notes == () and not first.malformed


def test_a_block_scalar_keeps_its_first_line():
    text = (
        "paths:\n"
        "  /a:\n"
        "    get:\n"
        "      summary: |-\n"
        "\n"
        "        First line\n"
        "        second: line\n"
        "        # not a comment\n"
        "      operationId: op\n"
        "    put:\n"
        "      summary: >2\n"
        "          # hash first\n"
        "    post:\n"
        "      summary: |\n"
        "    delete:\n"
        "      summary: >\n"
    )
    result = scan(text, want, 100)
    assert [(i.path, i.value, i.line, i.folded) for i in result.items] == [
        (("paths",), None, 1, False), (("paths", "/a"), None, 2, False), (("paths", "/a", "get"), None, 3, False),
        (("paths", "/a", "get", "summary"), "First line", 4, True), (("paths", "/a", "get", "operationId"), "op", 9, False),
        (("paths", "/a", "put"), None, 10, False), (("paths", "/a", "put", "summary"), "# hash first", 11, True),
        (("paths", "/a", "post"), None, 13, False), (("paths", "/a", "post", "summary"), "", 14, True),
        (("paths", "/a", "delete"), None, 15, False), (("paths", "/a", "delete", "summary"), "", 16, True)]
    assert result.notes == ("yaml_block: 4",) and not result.malformed


def test_a_block_scalar_identifier_is_folded_and_counted():
    result = scan("operationId: |\n  getA\n  more\n", want, 9)
    assert result.items == (Item(("operationId",), "getA", 1, True),) and result.notes == ("yaml_block: 1",)


def test_a_scalar_over_several_lines_is_folded():
    text = (
        "a: one line  # c\n"
        "b: \"one line\"\n"
        "c: plain\n  continued\n"
        "d: \"get\n  User\"\n"
        "e: 'x\n\n  y'\n"
        "f: plain\n  # a comment, not a continuation\n"
        "g:\n- entry\n  continued\n"
    )
    result = scan(text, want, 100)
    assert [(i.path, i.value, i.folded) for i in result.items] == [
        (("a",), "one line", False), (("b",), "one line", False), (("c",), "plain", True), (("d",), "get", True),
        (("e",), "x", True), (("f",), "plain", False), (("g",), None, False), (("g", 0), "entry", True)]
    assert result.notes == () and not result.malformed


def test_a_scalar_may_start_on_the_next_line():
    text = (
        "paths:\n"
        "  /a:\n"
        "    get:\n"
        "      summary:\n"
        "        Get a user\n"
        "      operationId:\n"
        "        \"getA\"  # c\n"
        "      description:\n"
        "        Two\n"
        "        lines\n"
        "    put:\n"
        "      summary:\n"
        "        |\n"
        "          Block\n"
        "      operationId:\n"
        "        'put\n"
        "         A'\n"
        "      tags:\n"
        "      -\n"
        "        x\n"
    )
    result = scan(text, want_all, 100)
    assert [(i.path[2:], i.value, i.line, i.folded) for i in result.items[2:]] == [
        (("get",), None, 3, False), (("get", "summary"), "Get a user", 4, False),
        (("get", "operationId"), "getA", 6, False), (("get", "description"), "Two", 8, True),
        (("put",), None, 11, False), (("put", "summary"), "Block", 12, True), (("put", "operationId"), "put", 15, True),
        (("put", "tags"), None, 18, False), (("put", "tags", 0), "x", 19, False)]
    assert result.notes == ("yaml_block: 1",) and not result.malformed


def test_a_tab_indent_or_a_bad_dedent_is_malformed():
    for text in (
        "paths:\n\t/x:\n",                                  # a tab in an indent
        "paths:\n  \t/x:\n",                                # a tab after spaces
        "a:\n    b: 1\n  c: 2\n",                          # a dedent to a column no open block has
        "  a: 1\nb: 2\n",                                   # a dedent past the root
        "paths:\n  /x:\n    get:\n      summary: \"abc\n",  # an unterminated quoted scalar on a wanted path
        "a: \"abc\nb: 1\n",                                 # closed only after the scalar's lines end
        "\"a: 1\n",                                         # an unterminated quoted key
        "a: 'x' y\n",                                       # text after a closed quoted scalar
        "a: 1\n- b\n",                                      # a sequence entry in a mapping
        "- a\nb: 1\n",                                      # a key in a sequence
        "just a scalar\n",                                  # a line no block can take
    ):
        result = scan(text, want, 100)
        assert result.malformed and result.items == () and result.notes == (), text


def test_an_unterminated_quote_off_the_path_is_not_malformed():
    result = scan("info:\n  title: \"abc\npaths:\n  /a: x\n", want_no_components_or_info, 100)
    assert pairs(result) == [(("paths",), None), (("paths", "/a"), "x")] and not result.malformed


def test_only_the_first_document_is_read():
    assert pairs(scan("openapi: 3.0.3\n---\npaths: x\n", want, 100)) == [(("openapi",), "3.0.3")]
    assert pairs(scan("%YAML 1.2\n# head\n---\na: 1\n...\nb: 2\n", want, 100)) == [(("a",), "1")]
    assert pairs(scan("--- # first\na: 1\n--- \nb: 2\n", want, 100)) == [(("a",), "1")]
    assert pairs(scan("---\n---\na: 1\n", want, 100)) == []
    assert pairs(scan("a:\n  b: |\n    ---\n  c: 2\n", want, 100)) == [
        (("a",), None), (("a", "b"), "---"), (("a", "c"), "2")]


def test_a_billion_laughs_document_finishes_and_yields_nothing():
    lines = ["a: &a [x, x, x, x, x, x, x, x, x]"] + [f"{chr(98 + i)}: &{chr(98 + i)} [*{chr(97 + i)}] " for i in range(8)]
    result = scan("\n".join(lines) + "\npaths:\n  /x: *i\n", want, 100)
    assert [i.path for i in result.items] == [("a",), *[(chr(98 + i),) for i in range(8)], ("paths",), ("paths", "/x")]
    assert all(i.value is None for i in result.items)
    assert result.notes == ("yaml_anchor: 9", "yaml_alias: 1")


def test_a_100000_line_document_is_one_pass_and_cut():
    text = "paths:\n" + "".join(f"  /r{n}:\n    get:\n      summary: s\n" for n in range(34000))
    started = time.monotonic()
    result = scan(text, want, 5000)
    assert len(result.items) == 5000 and "yaml_cut: 1" in result.notes
    full = scan(text, want, 200_000)
    assert len(full.items) == 1 + 3 * 34000 and full.notes == ()
    assert time.monotonic() - started < 10  # a linearity guard with room for a slow CI runner, not a benchmark


def test_exactly_max_items_is_not_cut():
    result = scan("a: 1\nb: 2\n", want, 2)
    assert len(result.items) == 2 and result.notes == ()


def test_deep_nesting_is_a_loop_not_recursion():
    deep = "".join(" " * n + f"k{n}:\n" for n in range(3000))
    result = scan(deep, want_all, 10_000)
    assert not result.malformed and len(result.items) == 64
    compact = "- " * 50_000 + "x\n"
    result = scan(compact, want_all, 100_000)
    assert not result.malformed and len(result.items) == 64


def test_items_are_frozen_records():
    item = scan("a: 1\n", want, 9).items[0]
    assert item == Item(("a",), "1", 1)


def want_no_tags(path):
    return len(path) <= 4 and "tags" not in path and "consumes" not in path and "schemes" not in path


def test_a_same_column_sequence_under_an_unwanted_key_is_skipped_as_a_block():  # final review C1
    text = (
        "swagger: '2.0'\nschemes:\n- https\nconsumes:\n- application/json\n- \"quoted\"\n"
        "paths:\n  /u:\n    get:\n      tags:\n      - users\n      - name: a\n        x: 1\n      - 'q'\n"
        "      # a comment between\n      operationId: listUsers\n"
    )
    result = scan(text, want_no_tags, 100)
    assert not result.malformed
    assert pairs(result) == [
        (("swagger",), "2.0"), (("paths",), None), (("paths", "/u"), None), (("paths", "/u", "get"), None),
        (("paths", "/u", "get", "operationId"), "listUsers")]


def test_a_same_column_sequence_under_a_wanted_key_is_still_read():
    text = "tags:\n- a\n- \"b\"\nnext: 1\n"
    assert pairs(scan(text, want, 100)) == [(("tags",), None), (("tags", 0), "a"), (("tags", 1), "b"), (("next",), "1")]


def test_the_same_column_skip_ends_at_the_first_line_that_is_not_an_entry():
    # an unwanted key with an inline value still makes a following same-column entry malformed, as before
    assert scan("tags: x\n- a\n", want_no_tags, 100).malformed
    # an unwanted entry's skip never swallows its siblings
    text = "servers:\n- url: a\n- url: b\n"
    assert pairs(scan(text, lambda p: p != ("servers", 0), 100)) == [
        (("servers",), None), (("servers", 1), None), (("servers", 1, "url"), "b")]
    # left of the key's column, the walk reads again
    text = "a:\n  tags:\n  - x\n  b: 1\nc: 2\n"
    assert pairs(scan(text, want_no_tags, 100)) == [(("a",), None), (("a", "b"), "1"), (("c",), "2")]
