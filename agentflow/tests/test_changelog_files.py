"""The changelog rules of `.github/scripts/changelog_files.py`: a `changelog.d/` file, a release and a major bump."""

from __future__ import annotations

import sys

import pytest

from conftest import ROOT

sys.path.insert(0, str(ROOT / ".github" / "scripts"))

import changelog_files as files


def test_a_file_parses_by_heading():
    data = b"### Fixed\n- one\n  and more\n\n### Added\n- two\n"
    assert files.parse(data) == {"Fixed": ["- one\n  and more"], "Added": ["- two"]}


def test_windows_line_endings_parse():
    assert files.parse(b"### Added\r\n- one\r\n") == {"Added": ["- one"]}


@pytest.mark.parametrize("data", [
    b"", b"\n\n", b"- no heading\n", b"### Added\n", b"### Added\n\n### Fixed\n- x\n", b"### Other\n- x\n",
    b"## Added\n- x\n", b"### Added\ntext\n", b"### Added\n  indented first\n", b"### Added\n- x\n### Added\n- y\n",
    b"### Added\n- \n", b"\xef\xbb\xbf### Added\n- x\n", b"### Added\n- \xff\n",
    b"### Added\n- " + b"x" * files.MAX_BYTES,
])
def test_a_malformed_file_is_refused(data):
    with pytest.raises(ValueError):
        files.parse(data)


@pytest.mark.parametrize("path, ok", [
    ("changelog.d/fix-1.md", True), ("changelog.d/" + "a" * 80 + ".md", True),
    ("changelog.d/" + "a" * 81 + ".md", False), ("changelog.d/Fix.md", False), ("changelog.d/a_b.md", False),
    ("changelog.d/a.txt", False), ("changelog.d/sub/a.md", False), ("changelog.d/README.md", False),
    ("other/a.md", False), ("changelog.d/a.md\n", False),
])
def test_entry_names(path, ok):
    assert files.entry_name_ok(path) is ok


def test_render_orders_headings_and_keeps_file_order():
    entries = [{"Fixed": ["- b"]}, {"Added": ["- a"], "Fixed": ["- c"]}]
    assert files.render("3.124", "2027-01-02", entries) == (
        "## [3.124] - 2027-01-02\n\n### Added\n- a\n\n### Fixed\n- b\n- c\n")


LOG = "# Changelog\n\n## [Unreleased]\n\n## [3.123] - 2026-12-28\n\n### Added\n- old\n"
SECTION = "## [3.124] - 2027-01-02\n\n### Added\n- new\n"


def test_insert_goes_below_unreleased():
    out = files.insert(LOG, SECTION)
    assert out == "# Changelog\n\n## [Unreleased]\n\n" + SECTION + "\n## [3.123] - 2026-12-28\n\n### Added\n- old\n"
    with pytest.raises(ValueError):
        files.insert("# Changelog\n", SECTION)


def version_files(version):
    return {"pyproject.toml": f'[project]\nname = "x"\nversion = "{version}"  # c\n',
            "agentflow/pack.py": f'A = 1\nENGINE_VERSION = "{version}"  # c\n'}


def release(**over):
    base = {**version_files("3.124"), "CHANGELOG.md": LOG}
    head = {**version_files("3.125"), "CHANGELOG.md": files.insert(LOG, SECTION)}
    args = {"changed": {"CHANGELOG.md", "pyproject.toml", "agentflow/pack.py", "changelog.d/a.md"},
            "base_entries": {"changelog.d/a.md"}, "head_entries": set(), "base": base, "head": head, **over}
    return files.release_problems(**args)


def test_a_release_is_recognised():
    assert release() == []


@pytest.mark.parametrize("over", [
    {"changed": {"CHANGELOG.md", "pyproject.toml", "agentflow/pack.py", "changelog.d/a.md", "x.py"}},
    {"base_entries": set()},
    {"head_entries": {"changelog.d/b.md"}},
    {"head": {**version_files("3.125"), "CHANGELOG.md": LOG}},
    {"head": {**version_files("3.125"), "CHANGELOG.md": files.insert(LOG, SECTION).replace("- old", "- edited")}},
    {"head": {**version_files("3.125"), "CHANGELOG.md": files.insert(LOG, SECTION.replace("3.124", "3.130"))}},
    {"head": {**version_files("3.125"), "CHANGELOG.md": files.insert(LOG, "## [3.124]\n\n- x\n")}},
    {"head": {**version_files("3.126"), "CHANGELOG.md": files.insert(LOG, SECTION)}},
    {"head": {**version_files("3.125"), "agentflow/pack.py": 'ENGINE_VERSION = "3.125"\n',
              "CHANGELOG.md": files.insert(LOG, SECTION)}},
])
def test_each_release_condition_is_needed(over):
    assert release(**over)


@pytest.mark.parametrize("head, ok", [("4.0", True), ("4.1", False), ("5.0", False), ("3.125", False), ("x", False)])
def test_a_major_bump(head, ok):
    assert files.is_major_bump(version_files("3.124"), version_files(head)) is ok


def test_a_major_bump_needs_both_files():
    head = {**version_files("4.0"), "agentflow/pack.py": 'ENGINE_VERSION = "3.124"\n'}
    assert not files.is_major_bump(version_files("3.124"), head)
