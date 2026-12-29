"""`graph_index_version`: the hash of the modules that build the index, and that its two lists stay complete."""

from __future__ import annotations

import shutil

import pytest

from agentflow import graph_index_version as versions
from conftest import ROOT
from test_invariants import _imports, _sources

ENGINE = ROOT / "agentflow"


@pytest.fixture
def copy(tmp_path):
    for name in versions.HASHED:
        shutil.copyfile(ENGINE / name, tmp_path / name)
    return tmp_path


def test_an_edit_changes_it_and_line_endings_do_not(copy):
    before = versions.digest(copy)
    target = copy / "graph_resolve.py"
    data = target.read_bytes().replace(b"\r\n", b"\n")
    target.write_bytes(data.replace(b"\n", b"\r\n"))
    assert versions.digest(copy) == before
    target.write_bytes(data + b"# more\n")
    assert versions.digest(copy) != before


def test_a_missing_file_is_an_error_not_a_hash_of_the_rest(copy):
    (copy / "graph_yaml.py").unlink()
    with pytest.raises(OSError):
        versions.digest(copy)


def test_the_installed_version_is_the_packages():
    assert versions.index_version() == versions.digest(ENGINE)


def test_every_direct_import_of_a_hashed_module_is_listed():
    sources = _sources(ENGINE)
    found = {sibling for name in versions.HASHED for imp in _imports(sources[name], set(sources))
             for sibling in imp.siblings} - {"__init__.py"}
    listed = set(versions.HASHED) | set(versions.UNRELATED)
    assert sorted(found - listed) == [], "list each in graph_index_version.HASHED or UNRELATED"
    assert sorted(set(versions.UNRELATED) - found) == [], "no longer imported by a hashed module"
    assert not set(versions.HASHED) & set(versions.UNRELATED)
