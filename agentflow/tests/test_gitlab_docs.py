"""The GitLab documentation (playbook chapter 21) is pinned to the engine's own lines."""

from __future__ import annotations

import re
from pathlib import Path

import pytest

from agentflow import integrations

REPO = Path(__file__).resolve().parents[2]
DOCS = REPO / "docs"
PLAYBOOK = DOCS / "agentflow-playbook.md"

PARTS = ["### Connect with the form", "### 1. Turning it on", "### 2. The token",
         "### 3. Connections and where the token is kept", "### 4. Git over HTTPS", "### 5. Private certificates",
         "### 6. The pack", "### 7. Issues, claims and findings", "### 8. CI, manual jobs and merging",
         "### 9. Troubleshooting with `doctor`", "### 10. Limits"]
ROWS = {"gitlab connection", "gitlab token", "gitlab token valid", "gitlab scopes", "gitlab project",
        "gitlab version", "gitlab git auth", "gitlab merge settings", "gitlab ci config"}


def _between(text: str, start: str, end: str | None) -> str:
    """The text from the first `start` up to the next `end` after it (or to the end when `end` is None)."""
    begin = text.index(start)
    if end is None:
        return text[begin:]
    return text[begin : text.index(end, begin + len(start))]


def _chapter() -> str:
    return _between(PLAYBOOK.read_text(encoding="utf-8"), "\n## 21. GitLab", None)[1:]


def test_gitlab_chapter_is_the_last_and_has_its_parts_in_order():
    chapter = _chapter()
    assert "\n## " not in chapter.split("\n", 1)[1]  # no chapter after it
    assert [line for line in chapter.splitlines() if line.startswith("### ")] == PARTS


def test_gitlab_chapter_has_a_row_for_every_doctor_check():
    source = (REPO / "agentflow" / "doctor_gitlab.py").read_text(encoding="utf-8")
    names = set(re.findall(r'"(gitlab [a-z ]+)"', source))
    assert ROWS <= names
    part = _between(_chapter(), "### 9.", "### 10.")
    for name in names:
        assert f"| `{name}` |" in part, name


def test_gitlab_chapter_holds_the_engine_lines_and_the_key_facts():
    chapter = _chapter()
    for kind in integrations.GITLAB_KINDS:
        assert integrations.PARKED_LINE[kind] in chapter, kind
        assert integrations.NO_GITLAB_CONNECTION_LINE[kind] in chapter, kind
    for fact in ("claim_ref: branch", "lanes: [feature, bug]", "ci_manual_job", "SSL_CERT_FILE",
                 "not tried on a real GitLab"):
        assert fact in chapter, fact


def test_gitlab_chapter_never_shows_a_token_or_turns_off_certificate_checks():
    chapter = _chapter()
    for banned in ("glpat-", "http.sslVerify", "GIT_SSL_NO_VERIFY", "PRIVATE-TOKEN:", "--token "):
        assert banned not in chapter, banned
    assert not re.search(r"-w +[^\s`)]", chapter)  # `security ... -w` prompts; never `-w <token>`
    assert not re.search(r"oauth2:[^@\s]+@", chapter)


def test_pack_reference_gitlab_lines_point_to_section_21():
    section = _between(PLAYBOOK.read_text(encoding="utf-8"), "\n## 14.", "\n## 15.")
    for key in ("gitlab.enabled", "gitlab.connections", "gitlab_enterprise.enabled", "gitlab_enterprise.connections"):
        line = next(x for x in section.splitlines() if x.startswith(f"- `{key}`:"))
        assert "section 21" in line.lower(), key
    assert "Storing a GitLab token by hand" not in section
    assert "Storing a GitLab token by hand" in _chapter()


@pytest.mark.parametrize("name", ["README.md", "SETUP.md"])
def test_entry_docs_name_gitlab_and_the_host_chapters(name):
    text = (REPO / name).read_text(encoding="utf-8")
    for fact in ("GitLab", "§21", "§19", "§20"):
        assert fact in text, fact


def test_setup_guide_looks_for_the_gitlab_ci_file():
    assert ".gitlab-ci.yml" in (REPO / "SETUP.md").read_text(encoding="utf-8")


def test_setup_guide_says_init_cannot_tell_an_unconnected_self_managed_host():
    part = _between((REPO / "SETUP.md").read_text(encoding="utf-8"), "**On GitLab, connect before `init`.**", "```bash")
    assert "`init` refuses a GitLab repository while GitLab is switched off" not in part
    for fact in ("gitlab.com", "self-managed host that no connection names", "taken for GitHub", "GitHub pack"):
        assert fact in part, fact


@pytest.mark.parametrize("name", ["ARCHITECTURES.md", "CLAUDE.md"])
def test_contributor_docs_name_the_gitlab_reader(name):
    assert "detect_gitlab.py" in (REPO / name).read_text(encoding="utf-8")


@pytest.mark.parametrize("feature", ["setup", "gitlab"])
def test_feature_map_entry_names_the_gitlab_reader(feature):
    text = (DOCS / "feature-map.md").read_text(encoding="utf-8")
    entry = text.split(f"\n### `{feature}`:", 1)[1].split("\n##", 1)[0]
    assert "detect_gitlab.py" in entry


def test_no_line_sends_a_reader_to_section_14_for_the_gitlab_setup():
    files = [PLAYBOOK, DOCS / "feature-map.md", REPO / "README.md", REPO / "SETUP.md",
             *sorted((REPO / "agentflow").glob("*.py"))]
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
            assert not ("GitLab" in line and "playbook §14" in line), f"{path.name}:{number}"
            assert "GitLab (section 14)" not in line, f"{path.name}:{number}"
