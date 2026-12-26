"""The Settings page's read-only rows, the host groups and the load banner, under node with no DOM."""
from __future__ import annotations

import pytest
from conftest import ENGINE, NODE, js
from test_dashboard_js import GHEADS, KEYS, PAGE, SETTINGS_STUB, _repo_data

from agentflow.dashboard import UI_SCRIPTS

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not on PATH")

ROW_UI = [SETTINGS_STUB, "settings.js", "settings_rows.js", "settings_page.js"]
# The text of a node in reading order, its string children and its elements alike.
FLAT = "const flat = (n) => (typeof n === 'string' ? n : ((n.p && n.p.text) || '') + (n.c || []).map(flat).join(''));"
START = "settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};"
BY_CLASS = "const by = (root, c) => walkAll(root).filter((n) => n.p && n.p.class === c);"
SOURCES = {"set": "engine", "unset": "unset", "hidden": "user"}


def row(key, state="set", **over):
    return {"key": key.split("."), "label": "Label of " + key, "why": "why " + key, "state": state,
            "value": "v-" + key if state == "set" else None, "block": None, "entries": None, "present": False,
            "source": SOURCES[state], "help": "", "change": "git", "decided": True, **over}


def field(key, present=False, **over):
    return {"key": key.split("."), "label": key, "kind": "int", "value": 1, "present": present,
            "source": "project" if present else "engine", "target": "project", "help": "", **over}


def section(sid, group, title, fields=(), rows=()):
    return {"id": sid, "group": group, "title": title, "note": "", "fields": list(fields), "rows": list(rows)}


def data(groups, sections, **over):
    return {"path": "/r/.agentflow/config.yaml", "sha256": "a" * 64, "text": "version: 1\n", "load_error": None,
            "groups": groups, "sections": sections, **over}


def gates_data(**over):
    return data([{"id": "runs", "title": "Runs"}, {"id": "gates", "title": "Gates and guardrails"}], [
        section("project", "runs", "Project", [field("project.a", True), field("project.b", readonly="locked for a reason")],
                [row("project.base_branch", present=True, source="project"), row("project.spec_dir")]),
        section("gates-and-proof", "gates", "Gates and proof", rows=[row("gates.unit"), row("gates.build", "unset")]),
    ], **over)


def draw(rows, words="undefined"):
    return js(ROW_UI, BY_CLASS + FLAT + f"""args.map((r) => {{ const n = lockedRow(r, {words});
      const [left, ctl, side] = n.c; const val = ctl.c[0];
      return {{cls: n.p.class, lbl: flat(left.c[0]), why: flat(left.c[1]), key: flat(left.c[2]), valCls: val.p.class, val: flat(val),
        tag: val.tag, parts: val.c.map((k) => [k.tag, k.p.text]), chip: [side.c[0].p.class, side.c[0].p.text],
        how: side.c[1] ? side.c[1].p.text : null, tags: walkAll(n).map((k) => k.tag),
        html: walkAll(n).some((k) => 'innerHTML' in k.p)}}; }})""", rows)


def test_a_row_is_drawn_as_text():
    rows = [row("a.value", value="<img onerror=v>"), row("a.label", label="<img onerror=l>"),
            row("a.block", value=None, block="k: <img onerror=b>\n", entries=1)]
    for words in ("undefined", "['img']"):  # a search marks pieces of the text, still as text
        got = draw(rows, words)
        assert got[0]["val"] == "<img onerror=v>" and got[1]["lbl"] == "🔒 <img onerror=l>"
        assert got[2]["parts"] == [["summary", "1 entry"], ["pre", "k: <img onerror=b>\n"]]
        assert not any(g["html"] or "img" in g["tags"] for g in got)


def test_each_row_state():
    rows = [row("a.set", value=["x", "y"], source="starter:python"),
            row("a.unset", "unset"),
            row("a.hidden", "hidden", change="user", value="smuggled", block="smuggled: 1"),
            row("Other.undecided", decided=False, label="Other.undecided", source="project", value=True),
            row("a.block", value=None, block="a: 1\nb: 2\nc: 3\nd: 4\n", entries=4, change="yaml"),
            row("a.empty", value="")]
    got = draw(rows)
    assert [g["cls"] for g in got] == ["frow locked"] * 3 + ["frow locked undecided"] + ["frow locked"] * 2
    assert got[0]["lbl"] == "🔒 Label of a.set" and got[0]["why"] == "why a.set" and got[0]["key"] == "a.set"
    assert [(g["val"], g["valCls"]) for g in got[:4]] == [
        ("x, y", "roval"), ("not set", "roval none"), ("set in your file; value not shown here", "roval none"), ("on", "roval")]
    assert [g["chip"] for g in got[:4]] == [["layer layer", "starter python"], ["layer layer", "not set"],
                                            ["layer user", "your config"], ["layer same", "no form field yet"]]
    assert got[3]["lbl"] == "⚠ Other.undecided"
    assert got[4]["tag"] == "details" and got[4]["parts"] == [["summary", "4 entries"], ["pre", "a: 1\nb: 2\nc: 3\nd: 4\n"]]
    assert got[5]["val"] == "(empty)"
    assert [got[i]["how"] for i in (0, 2, 4)] == ["edit config.yaml in git", "edit your user file by hand", "change it in the YAML tab"]
    copied = js(ROW_UI, "lockedRow(args).c[0].c[2].on.click(); toasts", rows[0])
    assert len(copied) == 1 and copied[0].endswith("a.set")


def test_the_read_only_filter_lists_only_rows(tmp_path):
    got = js(PAGE, START + BY_CLASS + FLAT + """openSettings({scope: 'repo', section: 'project', key: null, q: null, show: 'locked'});
      [KEYS_, GHEADS_.map((g) => g[2]), walkAll(nodes['set-body']).find((n) => n.p && n.p.class === 'muted').p.text,
       by(nodes['set-body'], 'rohead').map((n) => n.p.text), nodes['set-show-locked']['aria-pressed'],
       nodes['set-show-all']['aria-pressed'], by(nodes['set-nav'], 'n').map((n) => n.p.text)]"""
             .replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), gates_data())
    keys, heads, line, roheads, pressed, everything, _ = got
    assert keys == ["project.base_branch", "project.spec_dir", "gates.unit", "gates.build"]  # no field, a read-only one neither
    assert heads == ["2", "2"] and line == "4 settings read-only here."
    assert roheads == ["Read-only here (2)", "Read-only here (2)"] and pressed == "true" and everything == "false"

    listen = tmp_path / "listen.js"  # records what the page binds to its static buttons
    listen.write_text("var listened = {}; const find = $; $ = (id) => { const n = find(id); "
                      "n.addEventListener = (t, f) => { listened[id] = f; }; return n; };\n", encoding="utf-8")
    files = PAGE[:2] + [str(listen)] + PAGE[2:]
    click = START + "openSettings({scope: 'repo', section: 'project', key: null}); listened['set-show-locked'](); location.hash"
    assert js(files, click, gates_data()) == "#/settings/repo/project?show=locked"
    html = (ENGINE / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="set-show-locked" type="button" aria-pressed="false">Read-only</button>' in html
    assert js(["run.js"], "settingsRoute(['settings', 'repo'], 'show=locked', null).show", None) == "locked"
    assert UI_SCRIPTS.index("settings_rows.js") + 1 == UI_SCRIPTS.index("settings_page.js")


def test_search_finds_a_row_by_value_key_and_label():
    page = data([{"id": "runs", "title": "Runs"}], [section("sectionword", "runs", "Sectionword", rows=[
        row("gates.unit", value="needle-value", label="Unit gate", help="helpword"),
        row("gates.build", value=None, block="run: needle-block\n", entries=1),
        row("git.secret", "hidden", label="Private thing", why="whyword", value="smuggled", help="hidden-help")])])

    def find(q):
        return js(PAGE, START + FLAT + "openSettings({scope: 'repo', section: null, key: null, q: args.q, show: null}); KEYS_"
                  .replace("KEYS_", KEYS), {**page, "q": q})

    assert find("needle-value") == ["gates.unit"]
    assert find("needle-block") == ["gates.build"]
    assert find("gates.unit") == ["gates.unit"] and find("unit gate") == ["gates.unit"]
    assert find("helpword") == ["gates.unit"]
    assert find("git.secret") == ["git.secret"] and find("private thing") == ["git.secret"]
    assert find("sectionword") == ["gates.unit", "gates.build"]  # a hidden row is found by its key and label only
    for q in ("whyword", "smuggled", "hidden-help", "not shown"):
        assert find(q) == [], q


def test_the_old_protected_address_opens_the_filter():
    body = START + FLAT + """settingsPage.places.repo.section = 'gates-and-proof';
      openSettings(parseRoute('#/settings/repo/protected?q=gates'));
      [settingsPage.section, settingsPage.show, settingsPage.q, replaced, KEYS_]""".replace("KEYS_", KEYS)
    section_, show, q, replaced, keys = js(PAGE, body, gates_data())
    assert (section_, show, q) == ("gates-and-proof", "locked", "gates")
    assert replaced == ["#/settings/repo/gates-and-proof?q=gates&show=locked"] and keys == ["gates.unit", "gates.build"]
    cold = js(PAGE, """userSettings.data = null; openSettings(parseRoute('#/settings/repo/protected')); const before = replaced.length;
      settings.data = args; renderSettingsPage(); [before, replaced, settingsPage.show]""", gates_data())
    assert cold == [0, ["#/settings/repo/project?show=locked"], "locked"]  # nothing remembered: the first section
    nav = js(PAGE, START + "openSettings({scope: 'repo', section: null, key: null}); texts(nodes['set-nav'])", gates_data())
    assert "config.yaml as text" in nav and not any("Protected" in t for t in nav)


def test_counts_include_rows():
    got = js(PAGE, START + BY_CLASS + """openSettings({scope: 'repo', section: 'project', key: null});
      const links = walkAll(nodes['set-nav']).filter((n) => n.tag === 'a').map((n) => by(n, 'n').map((k) => k.p.text)[0]);
      [GHEADS_.map((g) => g[2]), links]""".replace("GHEADS_", GHEADS), gates_data())
    assert got == [["2/4", "0/2"], ["2/4", "0/2", ""]]  # the last link is the text editor
    shown = js(PAGE, START + FLAT + BY_CLASS + """openSettings({scope: 'repo', section: 'project', key: null, q: null, show: 'set'});
      [KEYS_, walkAll(nodes['set-body']).find((n) => n.p && n.p.class === 'muted').p.text, GHEADS_.map((g) => g[2])]"""
               .replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), gates_data())
    assert shown == [["project.a", "project.base_branch"], "2 settings set in this pack.", ["2", "0"]]
    none = js(PAGE, START + "openSettings({scope: 'repo', section: null, key: null, q: null, show: 'changed'}); texts(nodes['set-body'])",
              gates_data())
    assert none == ["No unsaved change.", "Show all"]  # a row is never an unsaved change


def test_an_unused_host_says_so():
    groups = [{"id": "host", "title": "Code host and CI"}, {"id": "github", "title": "GitHub", "used": False},
              {"id": "azure", "title": "Azure DevOps", "used": True}, {"id": "gitlab", "title": "GitLab", "used": False}]
    sections = [section("ci", "host", "CI", [field("ci.a")]), section("github", "github", "GitHub"),
                section("azure-boards", "azure", "Azure Boards", [field("azure_boards.a", True)]),
                section("gitlab", "gitlab", "GitLab")]

    def lines(sid, groups_=groups):
        return js(PAGE, START + FLAT + """openSettings({scope: 'repo', section: args.sid, key: null});
          const head = walkAll(nodes['set-body']).find((n) => n.p && n.p.class === 'sh');
          [head.c.filter((k) => k.tag === 'p').map(flat), walkAll(head).filter((n) => n.tag === 'a').map((n) => n.p.href),
           GHEADS_.map((g) => g[2])]""".replace("GHEADS_", GHEADS), {**data(groups_, sections), "sid": sid})

    said, links, heads = lines("github")
    assert said == ["Not used: this repository is on Azure DevOps. These settings have no effect here. "
                    "To connect GitHub, open Your settings → Integrations."]
    assert links == ["#/settings/you/integrations"] and heads == ["0/1", "not used", "1/1", "not used"]
    assert lines("gitlab")[0] == ["Not used: this repository is on Azure DevOps. GitLab has no settings of its own: on a GitLab "
                                  "repository, Issues is listed here. To connect GitLab, open Your settings → Integrations."]
    assert lines("azure-boards")[0] == ["This repository uses Azure DevOps. Its sign-in is in Your settings → Integrations."]
    assert lines("ci")[:2] == [[], []]  # not a host's group
    both = [dict(g, used=True) if g["id"] == "github" else g for g in groups]
    assert lines("gitlab", both)[0][0].startswith("Not used: this repository is on GitHub and Azure DevOps. ")


def test_the_load_error_banner():
    for none in (None, {}, {"load_error": None}, {"load_error": ""}, {"load_error": 3}):
        assert js(ROW_UI, "loadBanner(args)", none) is None, none
    node = js(ROW_UI, "const n = loadBanner(args); [n.tag, n.p]", {"load_error": "bad <key>."})
    assert node == ["p", {"class": "set-prompt bad", "role": "alert", "text":
                          "This pack does not load: bad <key>. Only what the file itself states is listed; the engine's defaults "
                          "come back once it loads. Fix it in config.yaml as text."}]
    for q, show in ((None, None), ("unit", None), (None, "locked")):
        got = js(PAGE, START + "openSettings({scope: 'repo', section: null, key: null, q: args.q, show: args.show}); "
                 "nodes['set-body'].c[0].p.role", {**gates_data(load_error="broken"), "q": q, "show": show})
        assert got == "alert", (q, show)
    mine = js(PAGE, START + "openSettings({scope: 'you', section: null, key: null}); texts(nodes['set-body'])",
              gates_data(load_error="broken"))
    assert not any("does not load" in t for t in mine)


def test_a_reply_without_rows_still_draws():
    bad = [None, 3, "x", {"key": "a.b", "label": "l", "state": "set"}, {"key": [], "label": "l", "state": "set"},
           {"key": ["a", 1], "label": "l", "state": "set"}, {"key": ["a"], "state": "set"}, {"key": ["a"], "label": "l", "state": "odd"}]
    assert js(ROW_UI, "[sectionRows(null), sectionRows({}), sectionRows({rows: 'x'}), sectionRows({rows: args})]", bad) == [[], [], [], []]
    for rows in (None, "x", bad):
        page = _repo_data()
        for s in page["sections"]:
            if rows is not None:
                s["rows"] = rows
        got = js(PAGE, START + FLAT + "openSettings({scope: null, section: null, key: null}); [KEYS_, GHEADS_.map((g) => g[2]), "
                 "walkAll(nodes['set-body']).filter((n) => n.p && n.p.class === 'rohead').length]"
                 .replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), page)
        assert got == [["defaults.a", "defaults.b", "recovery.c"], ["1/3", "0/1", "1/2"], 0], rows


def test_groups_still_collapse():
    got = js(PAGE, START + """openSettings({scope: 'repo', section: 'project', key: null});
      const state = () => [GHEADS_.map((g) => g[0]), JSON.parse(localStorage.getItem('agentflow-settings')).repo.open,
        walkAll(nodes['set-nav']).filter((n) => n.p && n.p.class === 'gl').map((n) => n.hidden)];
      const click = (title) => walkAll(nodes['set-nav']).find((n) => n.p && n.p.class === 'gh' && n.c.includes(title)).p.onclick();
      const first = state(); click('Gates and guardrails'); const both = state(); click('Runs'); [first, both, state()]"""
             .replace("GHEADS_", GHEADS), gates_data())
    assert got == [[["true", "false"], ["runs"], [False, True]], [["true", "true"], ["runs", "gates"], [False, False]],
                   [["false", "true"], ["gates"], [True, False]]]


def test_a_field_no_layer_sets_reads_not_set():
    fields = [field("dashboard.a", source="unset", value=None), field("dashboard.b", source="project", value=None),
              field("dashboard.c", source="unset", value=None, readonly="its block is missing")]
    got = js(ROW_UI, "args.map((f) => { const g = layerOf(f); return [g.chip, g.text, g.action]; })", fields)
    assert got == [["unset", "not set", None], ["builtin", "built-in default", None], ["note", "read only", None]]
