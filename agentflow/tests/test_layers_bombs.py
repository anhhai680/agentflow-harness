"""A config file that is small on disk but huge once built is refused cheaply (`layers.parse_config`).

Both tests count work instead of reading a clock: a loaded machine can't fail them, and a guard that is lost fails
at once instead of running for minutes."""

import pytest
import yaml
from test_layers import _write, merge_chain, nested_alias_bomb

from agentflow import layers, untrusted
from agentflow.layers import LayerError


def test_a_pack_of_nested_aliases_is_refused_quickly(tmp_path, monkeypatch):
    """Quickly means each shared node is measured once (about a hundred steps here), not once per use (9 ** 9); a
    walk that loses its memo fails at the cap."""
    measure, steps = untrusted._measure, []

    def counted(*args, **kwargs):
        steps.append(1)
        assert len(steps) < 1000, "the alias bomb is being walked once per use, not once per node"
        return measure(*args, **kwargs)

    monkeypatch.setattr(untrusted, "_measure", counted)
    path = _write(tmp_path, nested_alias_bomb())
    with pytest.raises(LayerError) as err:
        layers._read(path)
    assert str(path) in str(err.value) and "nested aliases" in str(err.value)


def test_a_merge_key_chain_is_refused_before_it_is_built(tmp_path, monkeypatch):
    """The file is under the byte cap; its merges would build millions of entries. It is refused from the composed
    node graph, which costs one pass, before PyYAML's constructor flattens a single merge."""

    def built(*args, **kwargs):
        raise AssertionError("the merge key chain was handed to the constructor")

    monkeypatch.setattr(yaml.SafeLoader, "construct_document", built)
    with pytest.raises(LayerError, match="merge keys"):
        layers._read(_write(tmp_path, merge_chain()))
