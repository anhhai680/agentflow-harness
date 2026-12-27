"""Integrations' "Repositories that need a connection" list and the links that open it (connect-hosts H1)."""
from __future__ import annotations

from pathlib import Path

from conftest import js

from agentflow import integrations

STUB = str(Path(__file__).parent / "fixtures" / "js" / "_settings_stub.js")
VIEWS_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_views_stub.js")
PAGE = [VIEWS_STUB, STUB, "repos.js", "run.js", "folder_picker.js", "settings.js", "user_settings.js",
        "connect.js", "settings_rows.js", "settings_page.js", "board.js"]
TITLE = "Repositories that need a connection"
EMPTY = "✓ No repository in your workspace needs a connection."
LINK_LINE = integrations.PARKED_LINE["github_enterprise"]


def row(kind="github_enterprise", state="off", hostname="github.contoso.com", organization="fabrikam", repos=("api",)):
    return {"kind": kind, "hostname": hostname, "organization": organization, "repos": list(repos), "state": state}


def reply(*rows) -> dict:
    return {"integrations": {"setup": list(rows)}}


def draw(data):
    return js(PAGE, "setupNode(args)", data)


def elements(node) -> list[dict]:
    """The node and every element below it; a plain string child is no element."""
    return [node, *(found for child in node["c"] if isinstance(child, dict) for found in elements(child))]


def rows_of(node) -> list[dict]:
    return [n for n in elements(node) if str(n["p"].get("class", "")).startswith("frow")]


def texts(node) -> list[str]:
    return [n["p"]["text"] for n in elements(node) if "text" in n["p"]]


def anchors(node) -> list[dict]:
    return [n["p"] for n in elements(node) if n["tag"] == "a"]


def test_rows_for_each_state():
    node = draw(reply(
        row(repos=("api", "billing", "web")),
        row("azure_devops", "no_connection", "dev.azure.com", ""),
        row("github_enterprise", "unknown_host", "github.example.org", "acme"),
        row("gitlab_enterprise", "unknown_host", "gitlab.example.org", "team/sub"),
        row(None, "unknown_host", "git.example.org", "acme"),
        row("gitlab", "off", "gitlab.com", "team"),
        row("azure_devops", "off", "", "")))
    head = texts(node)[:2]
    assert head == [TITLE, "Found from your repositories' origin. No host is contacted."]
    got = [texts(r)[:3] for r in rows_of(node)]
    assert got == [
        ["github.contoso.com / fabrikam", "3 repositories: api, billing, web", "GitHub Enterprise is off"],
        ["dev.azure.com", "1 repository: api", "No connection for this organization"],
        ["github.example.org / acme", "1 repository: api", "Looks like GitHub Enterprise"],
        ["gitlab.example.org / team/sub", "1 repository: api", "Looks like GitLab Enterprise"],
        ["git.example.org / acme", "1 repository: api", "agentflow doesn't know this host"],
        ["gitlab.com / team", "1 repository: api", "GitLab is off"],
        ["Azure DevOps", "1 repository: api", "Azure DevOps is off"]]


def buttons(node) -> list[dict]:
    return [n["p"] for n in elements(node) if n["tag"] == "button"]


def test_connect_is_offered_for_every_host():
    for entry in (row(), row(state="no_connection"), row(state="unknown_host"),
                  row("azure_devops", "off"), row("azure_devops", "no_connection"),
                  row("gitlab", "off"), row("gitlab", "no_connection"),
                  row("gitlab_enterprise", "off"), row("gitlab_enterprise", "no_connection"),
                  row("gitlab_enterprise", "unknown_host"), row(None, "unknown_host")):
        node = draw(reply(entry))
        assert [(b["text"], b["aria-label"], b["class"]) for b in buttons(node)] == \
            [("Connect", "Connect github.contoso.com / fabrikam", "primary")], entry
        assert anchors(node) == [], entry
    opened = js(PAGE, """var got = []; var openConnect = (r) => got.push(r);
      walkAll(setupNode(args)).find((n) => n.tag === 'button').on.click(); got""", reply(row()))
    assert opened == [row()]


def test_the_empty_state():
    node = draw(reply())
    assert texts(node)[0] == TITLE and EMPTY in texts(node)
    assert anchors(node) == []


def test_a_user_file_that_does_not_load_gets_no_empty_state():
    """The server answers `setup: []` then, and the page shows the load error: nothing was looked up."""
    assert draw({**reply(), "error": "config.yaml: not YAML"}) is None
    assert rows_of(draw({**reply(row()), "error": "config.yaml: unknown key"})) != []


def test_a_reply_without_setup_draws_nothing():
    for data in (None, {}, {"integrations": None}, {"integrations": "x"}, {"integrations": {}},
                 {"integrations": {"setup": None}}, {"integrations": {"setup": {"kind": "gitlab"}}},
                 {"integrations": {"setup": "off"}}):
        assert draw(data) is None, data
        assert js(PAGE, "setupRows(args)", data) == [], data


def test_malformed_entries_are_left_out():
    bad = [None, 7, "x", [], {}, {**row(), "state": "gone"}, {**row(), "kind": "bitbucket"}, {**row(), "kind": "toString"},
           {**row(), "kind": None}, {**row(), "hostname": None}, {**row(), "organization": 3}, {**row(), "repos": []},
           {**row(), "repos": "api"}, {**row(), "repos": [""]}, {**row(), "repos": [{"name": "api"}]},
           {k: v for k, v in row().items() if k != "kind"}]
    assert js(PAGE, "setupRows(args)", reply(*bad, row())) == [row()]
    assert len(rows_of(draw(reply(*bad, row())))) == 1
    assert draw(reply(*bad)) is None  # nothing readable: the page must not claim that nothing needs a connection


def test_markup_in_a_name_is_text():
    mark = "<img src=x onerror=alert(1)>"
    node, clean = js(PAGE, "const n = setupNode(args); [n, walkAll(n).every((k) => !('innerHTML' in k))]",
                     reply(row(hostname=mark, organization=mark, repos=(mark,))))
    assert clean is True
    assert f"{mark} / {mark}" in texts(node) and f"1 repository: {mark}" in texts(node)
    assert not [n for n in elements(node) if n["tag"] == "img"]


def _you(rows) -> dict:
    field = {"key": ["github_enterprise", "enabled"], "label": "GitHub Enterprise", "kind": "bool", "target": "user",
             "present": False, "value": None, "optional": True, "help": ""}
    return {"sha256": "a" * 64, "editable": True, "groups": [{"id": "integrations", "title": "Integrations"}],
            "sections": [{"id": "integrations", "group": "integrations", "title": "Integrations", "note": "", "fields": [field]}],
            "integrations": {"setup": rows} if rows is not None else {}}


BODY = "nodes['set-body'].c.map((n) => n.p.id)"


def test_the_list_is_hidden_while_searching():
    """Without a search or a filter it sits above the Integrations section."""
    got = js(PAGE, f"""settings.data = {{sections: [], groups: []}}; userSettings.data = args;
      const open = (extra) => {{ openSettings({{scope: 'you', section: 'integrations', key: null, ...extra}}); return {BODY}; }};
      [open({{}}), open({{q: 'github'}}), open({{show: 'set'}}), open({{show: 'changed'}}), open({{}})]""", _you([row()]))
    shown = ["set-sec-you-setup", "set-sec-you-integrations"]
    assert got[0] == shown and got[4] == shown
    for filtered in got[1:4]:
        assert "set-sec-you-setup" not in filtered
    absent = js(PAGE, f"""settings.data = {{sections: [], groups: []}}; userSettings.data = args;
      openSettings({{scope: 'you', section: 'integrations', key: null}}); {BODY}""", _you(None))
    assert absent == ["set-sec-you-integrations"]


def test_the_banner_links_to_integrations():
    banner = js(PAGE, "settingsPage.q = 'budget'; parkedNote(args)", LINK_LINE)
    assert banner["p"]["class"] == "muted parked-note" and banner["p"]["text"] == LINK_LINE
    assert [(a["href"], a["text"]) for a in anchors(banner)] == [("#/settings/you/integrations", "Open Integrations")]
    scoped = js(PAGE, "ui.repo = 'a'; parkedNote(args)", LINK_LINE)
    assert anchors(scoped)[0]["href"] == "#/repo/a/settings/you/integrations"


# A banner box that behaves as the DOM does for what `showParkedNote` touches: its text is its children's.
BOX = """var box = null; const make = el;
  el = (tag, p, ...c) => { const n = make(tag, p, ...c);
    Object.defineProperty(n, 'textContent', {get: () => (n.p.text || '') + n.c.map((k) => (typeof k === 'string' ? k : k.p.text || '')).join('')});
    Object.defineProperty(n, 'childNodes', {get: () => [...(n.p.text ? [n.p.text] : []), ...n.c]});
    n.getAttribute = (k) => (n.p[k] === undefined ? null : n.p[k]);
    n.setAttribute = (k, v) => { n.p[k] = v; };
    n.removeAttribute = (k) => { delete n.p[k]; };
    n.replaceChildren = (...k) => { n.c = k; delete n.p.text; };
    return n; };
  var drawn = 0;
  $ = (id) => (id === 'parked-note' ? box : {before: (n) => { box = n; drawn++; }});
"""


def test_a_board_refresh_keeps_the_banner_link():
    got = js(PAGE, BOX + """showParkedNote(args.a); const link = box.c[box.c.length - 1];
      showParkedNote(args.a); const same = box.c[box.c.length - 1] === link;
      ui.repo = 'r2'; showParkedNote(args.a); const moved = box.c[box.c.length - 1].p.href;
      showParkedNote(args.b); const plain = [box.textContent, box.c.filter((k) => k.tag === 'a').length];
      [drawn, same, moved, plain]""", {"a": LINK_LINE, "b": "a line with no settings page"})
    assert got == [1, True, "#/repo/r2/settings/you/integrations", ["a line with no settings page", 0]]


def test_a_gitlab_banner_links_to_integrations():
    lines = [integrations.PARKED_LINE[k] for k in ("gitlab", "gitlab_enterprise")]
    lines += list(integrations.NO_GITLAB_CONNECTION_LINE.values())
    for line in lines:
        banner = js(PAGE, "var connectRepo = () => {}; parkedNote(args)", line)  # PAGE loads no connect_form.js
        assert banner["p"]["text"] == line, line
        assert [(a["href"], a["text"]) for a in anchors(banner)] == [
            ("#/settings/you/integrations", "Connect")], line


PICK = """var picked = []; pickFromList = (id) => picked.push(id);
  var closed = 0; closePicker = () => { closed++; }; picker.active = null;
  const item = repoOptionNode(chipModel(args, null)[0]);
  const note = item.c.find((n) => n.p.class === 'repo-note');
  var stopped = false;
  if (note.p.onclick) note.p.onclick({stopPropagation() { stopped = true; }});
  if (!stopped) item.p.onclick();  // the click bubbles to the row
  [location.hash, picked, closed, note.p.text]"""


def test_the_picker_badge_does_not_pick_the_repository():
    view = {"repos": [{"id": "a", "name": "a", "state": "live", "parked": LINK_LINE}]}
    assert js(PAGE, PICK, view) == ["#/settings/you/integrations", [], 1, "needs GitHub Enterprise (off)"]
    gitlab = {"repos": [{"id": "a", "name": "a", "state": "live", "parked": integrations.PARKED_LINE["gitlab"]}]}
    assert js(PAGE, PICK, gitlab) == ["#/settings/you/integrations", [], 1, "needs GitLab (off)"]


def test_a_connections_field_draws_the_lines_of_its_own_host():
    entries = {"github_enterprise": {"hostname": "ghe.contoso.com", "organization": "fabrikam", "token": "file"},
               "azure_devops": {"url": "written-by-hand", "token": "file"},
               "gitlab": {"path": "fabrikam/team", "token": "file"},
               "gitlab_enterprise": {"hostname": "git.contoso.com", "path": "tools", "token": "file"}}
    fields = [{"key": [kind, "connections"], "kind": "records", "target": "user", "value": [entry], "present": True}
              for kind, entry in entries.items()]
    got = js(PAGE[:-4] + ["connect_gitlab.js", "connect.js"],
             "args.map((f) => texts(fieldInput(f, 'f', userSettings, 'a'))[0])", fields)
    assert got == ["ghe.contoso.com / fabrikam", "written-by-hand", "gitlab.com / fabrikam/team",
                   "git.contoso.com / tools"]
