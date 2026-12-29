"""The Settings page on a text it can't read: a bad value, or a limit passed. Apart from test_config_edit.py, which is
at its size limit."""

from __future__ import annotations

import pytest
from agentflow import config_edit
from agentflow.config_edit import EditError
from test_config_edit import REPO, SHIPPED, form, shipped as shipped  # `shipped` is a fixture these tests share


@pytest.mark.parametrize("bad", ["a: 2001-99-99", "a: !!bool x", "a: !!timestamp foo", "a: !!int ''",
                                 'a: "\\UFFFFFFFF"'], ids=["date", "bool", "timestamp", "empty-int", "escape"])
def test_a_bad_value_in_the_yaml_tab_is_an_error_of_the_file(shipped, bad):
    _, sha = config_edit.read(shipped)
    issues = config_edit.propose(shipped, sha, text=bad, repo=REPO).errors
    assert len(issues) == 1 and issues[0].message.startswith("not valid YAML: "), issues
    shipped.write_text(bad, encoding="utf-8")
    load_error = config_edit.form_fields(shipped)["load_error"]
    assert isinstance(load_error, str) and load_error


def test_a_form_change_that_passes_the_byte_limit_is_an_edit_error(shipped):
    pad = config_edit.MAX_TEXT - len(SHIPPED.encode("utf-8")) - len("#\n")
    shipped.write_text(SHIPPED + "#" + "x" * pad + "\n", encoding="utf-8")
    before = shipped.read_bytes()
    assert len(before) == config_edit.MAX_TEXT
    with pytest.raises(EditError, match="is larger than 131072 bytes; make a smaller change"):
        form(shipped, (["defaults", "fix_attempts"], 10))
    assert shipped.read_bytes() == before


@pytest.mark.parametrize("text", ["[" * 5000, "a: 1  # one\n" + "#" * config_edit.MAX_TEXT], ids=["deep", "large"])
def test_comments_of_a_refused_text_are_empty(text):
    assert config_edit._comments(text) == {}
