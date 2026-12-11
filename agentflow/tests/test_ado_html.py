"""Tests for ado_html.to_text: the pure work item HTML reader."""

from agentflow.ado_html import HTML_MAX, TEXT_MAX, to_text

CUT = "\n(cut)"


def test_blocks_become_lines():
    html = "<p>a</p><div>b</div>c<br>d<h2>e</h2><table><tr><td>f</td></tr></table>"
    assert to_text(html) == "a\nb\nc\nd\ne\nf"


def test_list_items_get_dashes():
    assert to_text("<ul><li>one</li><li>two</li></ul>") == "- one\n- two"


def test_entities_decoded():
    assert to_text("a &amp; b &lt;c&gt; &#39;d&#39; &nbsp;e") == "a & b <c> 'd' e"


def test_script_style_comment_dropped_with_content():
    assert to_text("x<script>alert(1)</script><style>p{}</style><!-- hidden -->y") == "xy"


def test_attributes_and_urls_never_kept():
    out = to_text('<a href="https://evil.example/x">link</a><img src="file:///etc/passwd" alt="pic">')
    assert out == "link" and "evil" not in out and "passwd" not in out


def test_unterminated_trailing_construct_is_dropped():
    tails = (
        '<a href="https://evil.example/x',
        '<a href="https://evil.example/x<y',
        "<!-- hidden",
        "<!-- a <b>x</b> > href=evil",
        "<img src=file:///etc/passwd",
        "<",
    )
    for tail in tails:
        out = to_text("ok" + tail)
        assert out == "ok", (tail, out)


def test_many_unterminated_comments_never_recurse():
    out = to_text("ok" + "<!--" * 200_000)
    assert out == "ok"


def test_input_cut_mid_tag_by_the_cap_keeps_no_attribute():
    out = to_text("a" * (HTML_MAX - 20) + '<a href="https://evil.example/xxxxxxxxxx">t</a>')
    assert "evil" not in out and "href" not in out


def test_blank_lines_collapse():
    assert to_text("<p>a</p><p></p><p></p><p>b</p>") == "a\n\nb"


def test_unclosed_and_nested_markup():
    assert to_text("<div><p>a<b>b<i>c") == "abc"


def test_output_cut_with_fixed_line():
    out = to_text("x" * 20_000)
    assert len(out) <= TEXT_MAX + len(CUT) and out.endswith(CUT)


def test_input_capped_before_parsing():
    out = to_text("<p>" + "y" * (HTML_MAX + 10), limit=HTML_MAX * 2)
    assert out.count("y") <= HTML_MAX


def test_non_str_is_empty():
    for value in (None, 3, b"<p>x</p>", ["<p>"], {"a": 1}):
        assert to_text(value) == ""


def test_deep_nesting_bomb_never_raises():
    out = to_text("<div>" * 200_000 + "z")
    assert isinstance(out, str) and out.endswith("z") and len(out) <= TEXT_MAX + len(CUT)
