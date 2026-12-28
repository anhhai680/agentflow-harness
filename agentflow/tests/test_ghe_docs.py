"""The GitHub Enterprise documentation (playbook chapter 20) is pinned to the engine's own lines."""

from __future__ import annotations

import re
from pathlib import Path

import test_host_seams
from agentflow import ghe_auth, integrations

REPO = Path(__file__).resolve().parents[2]
PLAYBOOK = REPO / "docs" / "agentflow-playbook.md"


def _between(text: str, start: str, end: str | None) -> str:
    """The text from the first `start` up to the next `end` after it (or to the end when `end` is None)."""
    begin = text.index(start)
    if end is None:
        return text[begin:]
    return text[begin : text.index(end, begin + len(start))]


def _chapter() -> str:
    return _between(PLAYBOOK.read_text(encoding="utf-8"), "## 20. GitHub Enterprise", "\n## 21. GitLab")


def test_playbook_has_the_host_chapters_in_order():
    text = PLAYBOOK.read_text(encoding="utf-8")
    found = [text.index(f"\n## {name}") for name in ("19. Azure DevOps", "20. GitHub Enterprise", "21. GitLab")]
    assert found == sorted(found)
    assert "\n## " not in _chapter().split("\n", 1)[1]  # nothing between it and the GitLab chapter


def test_ghe_chapter_has_its_parts_in_order():
    parts = [
        "### 1. Turning it on",
        "### 2. The token",
        "### 3. Connections and token sources",
        "### 4. `git_auth`",
        "### 5. Pack keys",
        "### 6. Issues, claims and findings",
        "### 7. The vuln lane",
        "### 8. A mixed workspace",
        "### 9. Troubleshooting with `doctor`",
    ]
    chapter = _chapter()
    assert [chapter.index(p) for p in parts] == sorted(chapter.index(p) for p in parts)


def test_ghe_chapter_quotes_the_engine_lines():
    chapter = _chapter()
    for line in (
        integrations.PARKED_LINE["github_enterprise"],
        integrations.NO_GHE_CONNECTION_LINE,
        integrations.BOTH_OFF,
        "Connect a host first: press Connect in Your settings → Integrations",
        "Turn GitHub Enterprise off first, or add another connection.",
    ):
        assert line in chapter, line


def test_ghe_chapter_names_every_doctor_row_in_order():
    rows = [
        "ghe connection",
        "ghe token",
        "ghe token valid",
        "ghe organization",
        "ghe scopes",
        "ghe version",
        "ghe git auth",
    ]
    part = _between(_chapter(), "### 9.", None)
    assert [part.index(f"| `{r}` |") for r in rows] == sorted(part.index(f"| `{r}` |") for r in rows)


def test_ghe_chapter_names_the_token_rules():
    chapter = _chapter()
    for fact in (
        ghe_auth.KEYCHAIN_SERVICE,
        "ghe-<hostname>-<organization>.token",
        "`0600`",
        "`GH_ENTERPRISE_TOKEN`",
        "`GH_TOKEN`",
        "`*.ghe.com`",
        "`GITHUB_ENTERPRISE_TOKEN`",
        "3.14",
        "`ghe_host`",
        "`ghe_git_auth`",
    ):
        assert fact in chapter, fact


def test_ghe_chapter_never_shows_a_token():
    chapter = _chapter()
    assert not re.search(r"gh[pousr]_[A-Za-z0-9]|github_pat_[A-Za-z0-9]|\b[0-9a-f]{40}\b", chapter)
    assert not re.search(r"-w +[^\s`]", chapter)  # `security ... -w` prompts; never `-w <token>`


def test_ghe_mixed_workspace_table_has_every_combination():
    part = _between(_chapter(), "### 8.", "### 9.")
    rows = [line for line in part.splitlines() if re.match(r"^\| (on|off) \|", line)]
    switches = {tuple(c.strip().split(" ")[0] for c in r.strip("|").split("|")[:3]) for r in rows}
    assert len(rows) == 8 and len(switches) == 8
    assert "| off | off | off | refused | refused | refused | refused |" in part
    assert "| off | on | on | parked | works | works | works |" in part
    assert "| on | off | on | works | parked | works | parked |" in part


def test_pack_reference_ghe_lines_describe_the_panel():
    section = _between(PLAYBOOK.read_text(encoding="utf-8"), "## 14.", "## 15.")
    for key in ("github_enterprise.enabled", "github_enterprise.connections"):
        line = next(x for x in section.splitlines() if x.startswith(f"- `{key}`:"))
        assert "until the GitHub Enterprise panel ships" not in line
        assert "Your settings → Integrations" in line


def test_feature_map_has_the_github_enterprise_entry():
    text = (REPO / "docs" / "feature-map.md").read_text(encoding="utf-8")
    hosts = _between(text, "## Hosts and lanes", "## Learning")
    entry = _between(hosts, "### `github-enterprise`: Run on GitHub Enterprise", "### ")
    for link in (
        "ghe_auth.py",
        "forge_github.py",
        "tracker_github.py",
        "git_auth.py",
        "doctor_ghe.py",
        "ghe_status.py",
        "dashboard_ui/connect.js",
    ):
        assert f"(../agentflow/{link})" in entry, link
        assert (REPO / "agentflow" / link).is_file(), link
    for row in ("ghe connection", "ghe git auth"):
        assert f"`{row}`" in entry
    assert "tab:" not in entry
    badges = _between(text, "### `host-badges`", "## ")
    assert "`GitHub Enterprise`" in badges


def test_architecture_names_every_ghe_module():
    section = _between((REPO / "ARCHITECTURES.md").read_text(encoding="utf-8"), "## 5. Module map", "## 6.")
    for name in (
        "ghe_auth.py",
        "doctor_ghe.py",
        "config_validate_ghe.py",
        "ghe_status.py",
        "connect.js",
        "forge_for_enterprise",
        "`github_enterprise.enabled`",
        "/api/user-config/ghe/",
    ):
        assert name in section, name


def test_architecture_ghe_names_match_the_code():
    section = _between((REPO / "ARCHITECTURES.md").read_text(encoding="utf-8"), "## 5. Module map", "## 6.")
    for func in ("parse_ghe_connections", "match_ghe"):
        assert callable(getattr(integrations, func)), func
        assert f"`{func}`" in section, func
    assert "`match_connection`" not in section
    row = next(line for line in section.splitlines() if line.startswith("| | `ghe_auth.py`"))
    importers = {
        path.name
        for path in (REPO / "agentflow").glob("*.py")
        if re.search(r"^\s*(from agentflow import .*\bghe_auth\b|import .*\bghe_auth\b)", path.read_text("utf-8"), re.M)
    }
    claimed = _between(row, "imported only after", "(`config_validate_ghe.py`")
    assert importers == {name for name in importers if f"`{name}`" in claimed}
    for name in ("config_validate_ghe.py", "run_env.py"):
        assert name not in importers


def test_claude_md_seam_lines_match_the_seam_test():
    text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    seams = _between(text, "**Seam rules", "- Repository bytes")
    for name in test_host_seams.ALLOWED:
        assert f"`{name}`" in seams, name
    assert "`ghe_auth.py`" in seams and "never runs `gh`" in seams
    assert "`github_enterprise.enabled`" in seams
    assert "§20 GitHub Enterprise" in text
