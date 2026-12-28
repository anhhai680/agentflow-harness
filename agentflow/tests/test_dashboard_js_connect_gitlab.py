"""What only GitLab has in the Connect form (issue-284, section 1), run through node against the real page scripts."""
from __future__ import annotations

from pathlib import Path

import pytest
from conftest import NODE, js, js_async
from test_dashboard_js_connect_form import PAGE, PRELUDE

from agentflow import integrations

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

PURE = ["connect_form.js", "connect_gitlab.js"]
TOKEN = "glpat-SENTINEL"
URL = "https://gitlab.com/team/backend/api.git"
PERSONAL = "https://gitlab.com/-/user_settings/personal_access_tokens?name=agentflow&scopes=api"
LINE = ("The token needs the api scope and the Developer role. A token made for the group or project reaches less than "
        "your personal one, so prefer it where your plan offers it.")
OPTIONS = "const options = () => walkAll(field('This token covers')).filter((n) => n.tag === 'option');\n"
OK = {"ok": True, "connected": ["gitlab.com/team/backend"], "ready": ["api"], "diff": "+gitlab:\n"}
FAILED = {"ok": False, "checks": []}


def row(organization="team/backend", kind="gitlab", state="off", hostname="gitlab.com", repos=("api",),
        projects=None):
    projects = [f"{organization}/{name}" for name in repos] if projects is None else projects
    return {"kind": kind, "hostname": hostname, "organization": organization, "repos": list(repos), "state": state,
            "project": None, "projects": projects}


def data(*rows, keychain=True) -> dict:
    field = {"key": ["workspace", "roots"], "label": "Roots", "kind": "paths", "target": "user", "present": False,
             "value": None, "optional": True, "help": ""}
    return {"sha256": "a" * 64, "editable": True, "sections": [{"id": "integrations", "fields": [field]}],
            "integrations": {"github": {"enabled": True}, "azure_devops": {"enabled": False, "connections": []},
                             "github_enterprise": {"enabled": False, "connections": []},
                             "gitlab": {"enabled": False, "connections": []},
                             "gitlab_enterprise": {"enabled": False, "connections": []},
                             "keychain": keychain, "setup": list(rows)}}


def run(script: str, **args):
    """The value the async body `script` returns, on a page holding `args`."""
    args.setdefault("data", data())
    args.setdefault("url", URL)
    args.setdefault("token", TOKEN)
    return js_async(PAGE, PRELUDE + OPTIONS + "(async () => {" + script + "})()", args)


# ---- the pure helpers


@pytest.mark.parametrize("address, paths, chosen", [
    ("https://gitlab.com/team/backend/api.git", ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("git@gitlab.example.org:team/api.git", ["team/api", "team"], "team"),
    ("https://gitlab.com/groups/team/backend/-/issues", ["team/backend", "team"], "team/backend"),
    ("https://gitlab.com/team", ["team"], "team"),
    # copied from the address bar
    ("https://GitLab.com/team/backend/api/-/merge_requests/3?tab=diffs#note_1",
     ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("https://gitlab.com/team/backend/api/-/blob/main/a%20b.py", ["team/backend/api", "team/backend", "team"],
     "team/backend"),
    ("https://gitlab.com/team/backend/api/", ["team/backend/api", "team/backend", "team"], "team/backend"),
    ("ssh://git@gitlab.example.org:2222/team/api.git", ["team/api", "team"], "team"),
])
def test_the_paths_of_an_address(address, paths, chosen):
    got = js(PURE, "gitlabPaths(args)", address)
    assert (got["paths"], got["chosen"]) == (paths, chosen)
    assert got["project"] == (None if paths[0] == chosen else paths[0])
    assert got["hostname"] == ("gitlab.example.org" if "example.org" in address else "gitlab.com")


@pytest.mark.parametrize("address", [
    "https://altssh.gitlab.com/team/api", "https://gitlab.com/", "https://gitlab.com/../x",
    "https://user:p@ss@gitlab.com/team/api", "junk", "https://gitlab.com/team/-x", "https://gitlab.com/team/a.atom/b",
    "https://gitlab.com/-/profile", "https://gitlab.com/" + "a/" * 20 + "b",
])
def test_an_address_that_offers_nothing(address):
    assert js(PURE, "gitlabPaths(args)", address) is None
    got = run("openConnect(null); type('Repository URL', args.url); return [go().disabled, "
              "field('This token covers') === undefined, field('Token') === undefined];", url=address)
    assert got == [True, True, True]


def test_a_setup_row_offers_its_projects_its_group_and_the_groups_above():
    entry = row(repos=("api", "web"))
    paths = ["team/backend/api", "team/backend/web", "team/backend", "team"]
    assert js(PURE, "gitlabPaths(args)", entry) == {
        "hostname": "gitlab.com", "paths": paths, "chosen": "team/backend", "project": None}
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      const select = field('This token covers');
      field('Token').value = args.token;
      await press();
      return [select.value, options().map((o) => o.p.value), field('Token') !== undefined, connects()[0]];""",
              data=data(entry), answers=[FAILED])
    assert got[:3] == ["team/backend", paths, True]
    assert got[3]["organizations"] == ["team/backend"] and "check_project" not in got[3]


def test_the_options_say_what_they_cover():
    got = run("""
      openConnect(null);
      return args.urls.map((u) => { type('Repository URL', u); return options().map((o) => o.p.text); });""",
              urls=[URL, "https://gitlab.com/groups/team/backend/-/issues"])
    assert got == [["Only team/backend/api", "team/backend and everything under it", "team and everything under it"],
                   ["team/backend and everything under it", "team and everything under it"]]


def test_the_two_token_links():
    got = run("""
      fill();
      const seen = ['team/backend', 'team/backend/api', 'team'].map((p) => { type('This token covers', p); return links(); });
      return [seen, said()];""")
    seen, said = got

    def pages(path, page):
        return [{"href": PERSONAL, "target": "_blank", "rel": "noopener noreferrer",
                 "text": "Create a personal token on gitlab.com ↗"},
                {"href": f"https://gitlab.com/{page}/-/settings/access_tokens", "target": "_blank",
                 "rel": "noopener noreferrer", "text": f"Create a token for {path} only ↗"}]

    assert seen == [pages("team/backend", "groups/team/backend"), pages("team/backend/api", "team/backend/api"),
                    pages("team", "groups/team")]
    assert said.index(LINE) < said.index("Create a personal token on gitlab.com ↗")


def test_a_token_page_needs_names_a_url_can_hold():
    got = js(PURE, "args.map(([h, p, o]) => gitlabTokenPages(h, p, o))", [
        ["evil.example/x?", "team", None], ["gitlab.com", "a?b", None], ["gitlab.com", "../x", None],
        ["altssh.gitlab.com", "team", None], ["gitlab.com", "", None]])
    assert got == [[]] * 5


def test_an_unknown_host_reads_the_path_after_the_kind_is_picked():
    got = run("""
      openConnect(null);
      type('Repository URL', 'git@git.northwind.example:tools/scripts/run.git');
      const unknown = [field('This token covers') === undefined, go().disabled];
      type('Kind of host', 'github_enterprise');
      const ghe = [field('This token covers') === undefined, go().disabled];
      type('Kind of host', 'gitlab_enterprise');
      const gitlab = [options().map((o) => o.p.value), field('This token covers').value, go().disabled];
      type('Kind of host', 'github_enterprise');
      const back = field('This token covers') === undefined;
      field('Token').value = args.token;
      await press();
      return [unknown, ghe, gitlab, back, connects()[0]];""", answers=[FAILED])
    unknown, ghe, gitlab, back, body = got
    assert unknown == [True, True] and ghe == [True, False] and back is True
    assert gitlab == [["tools/scripts/run", "tools/scripts", "tools"], "tools/scripts", False]
    assert body["organizations"] == ["tools"] and "check_project" not in body


def test_the_request():
    got = run("""
      openConnect(null);
      type('Repository URL', args.url);
      field('Token').value = ' ' + args.token + '\\n';
      await press();
      return connects();""", answers=[FAILED])
    assert got == [{"base_sha256": "a" * 64, "kind": "gitlab", "hostname": "gitlab.com",
                    "organizations": ["team/backend"], "check_project": "team/backend/api", "sign_in": "token",
                    "token": TOKEN, "store": "keychain", "git_auth": "token"}]


@pytest.mark.parametrize("url, path", [("https://gitlab.com/groups/team/backend/-/issues", "team/backend"),
                                       ("https://gitlab.com/team", "team")])
def test_a_group_address_sends_no_check_project(url, path):
    got = run("fill(); await press(); return connects()[0];", url=url, answers=[FAILED])
    assert got["organizations"] == [path] and "check_project" not in got


def test_check_project_is_never_sent_for_another_host():
    got = run("""
      fill();
      type('Repository URL', 'https://github.contoso.com/fabrikam/api');
      field('Token').value = args.token;
      await press();
      return connects()[0];""", answers=[FAILED])
    assert got["kind"] == "github_enterprise" and got["organizations"] == ["fabrikam"]
    assert "check_project" not in got


def test_other_paths_start_unticked_and_covered_ones_are_not_offered():
    rows = (row(), row("team/backend/sub"), row("ops", repos=("a", "b")), row("OPS", state="no_connection", repos=("a",)),
            row("elsewhere", kind="gitlab_enterprise", hostname="gitlab.example.org"))
    got = run("""
      fill();
      const boxes = all().filter((n) => n.p.type === 'checkbox');
      const before = [boxes.map((b) => b.checked), said().filter((t) => t.includes('Also connect'))];
      await press();
      boxes[0].checked = true;
      await press();
      return [before, connects().map((b) => b.organizations)];""", data=data(*rows), answers=[FAILED, FAILED])
    assert got == [[[False], [" Also connect ops (2)"]], [["team/backend"], ["team/backend", "ops"]]]


def test_an_unknown_hosts_rows_are_offered_to_gitlab_enterprise():
    host = "git.northwind.example"
    rows = [row("tools", kind=None, state="unknown_host", hostname=host),
            row("ops", kind="gitlab_enterprise", state="no_connection", hostname=host),
            row("a b", kind=None, state="unknown_host", hostname=host),
            row("", kind=None, state="unknown_host", hostname=host)]
    got = js(PAGE,
             "gitlabOtherPaths(args.data, 'gitlab_enterprise', args.host, 'mine')",
             {"data": data(*rows), "host": host.upper()})
    assert got == [{"organization": "tools", "count": 1}, {"organization": "ops", "count": 1}]


def test_changing_the_path_redraws_the_links_and_the_boxes_and_keeps_the_token():
    got = run("""
      fill();
      await press();
      const look = () => [links()[1].href, said().filter((t) => t.includes('Also connect')),
        said().includes('Nothing was saved.')];
      const before = look();
      type('This token covers', 'team');
      return [before, look(), field('Token').value, field('This token covers').value];""",
              data=data(row("ops"), row("team/web")), answers=[FAILED])
    before, after, token, value = got
    assert before == ["https://gitlab.com/groups/team/backend/-/settings/access_tokens",
                      [" Also connect ops (1)", " Also connect team/web (1)"], True]
    assert after == ["https://gitlab.com/groups/team/-/settings/access_tokens", [" Also connect ops (1)"], False]
    assert (token, value) == (TOKEN, "team")


def test_replace_token_fixes_kind_host_and_path():
    host = "git.northwind.example"  # a name that says nothing: the kind is the connection's own
    conn = {"kind": "gitlab_enterprise", "index": 0, "hostname": host, "path": "team/backend", "token": "file",
            "git_auth": "credential_manager", "stored": True, "checked_at": None, "scopes": None, "repos": ["api"]}
    got = run("""
      openConnect(args.conn);
      const fixed = [field('Repository URL').disabled, field('Repository URL').value, nodes['connect-title'].textContent,
        field('This token covers') === undefined, field('Kind of host') === undefined,
        all().filter((n) => n.p.type === 'checkbox').length, links().map((l) => l.href)];
      field('Token').value = args.token;
      await press();
      return [fixed, connects()[0]];""", data=data(row("ops", hostname=host, kind="gitlab_enterprise")), conn=conn,
              answers=[FAILED])
    assert got[0] == [True, f"https://{host}/team/backend", "Replace the token", True, True, 0, [
        f"https://{host}/-/user_settings/personal_access_tokens?name=agentflow&scopes=api",
        f"https://{host}/groups/team/backend/-/settings/access_tokens"]]
    assert got[1] == {"base_sha256": "a" * 64, "kind": "gitlab_enterprise", "hostname": host,
                      "organizations": ["team/backend"], "sign_in": "token", "token": TOKEN, "store": "file",
                      "git_auth": "credential_manager"}


def test_the_token_page_button_of_a_failed_check_opens_the_personal_page():
    check = {"organization": "team/backend", "name": "gitlab project", "status": "fail", "detail": "d", "fix": "f",
             "action": "open_token_page"}
    got = run("""
      fill();
      await press();
      const list = all().find((n) => n.tag === 'ul');
      return walkAll(list).filter((n) => n.tag === 'a').map((n) => n.p.href);""",
              answers=[{"ok": False, "checks": [check]}])
    assert got == [PERSONAL]


def test_the_notes_are_shown_after_a_connect():
    mark = "<img src=x onerror=alert(1)>"
    note = {"organization": "team/backend", "name": "gitlab git auth", "status": "warn", "detail": mark, "fix": "f1"}
    clean = "walkAll(nodes['connect-body']).slice(1).every((n) => !('innerHTML' in n) && !('innerHTML' in n.p) && n.tag !== 'img')"
    got = run(f"fill(); await press(); return [said(), {clean}];", answers=[{**OK, "notes": [note, None]}])
    said, ok = got
    assert ok and "✓ Connected gitlab.com / team/backend." in said
    shown = f"! team/backend · gitlab git auth: {mark}"
    assert said.index("Ready to run: api.") < said.index(shown) < said.index("f1")


def test_no_keychain_is_offered_without_one():
    got = run("""
      fill();
      const store = field('Keep the token in');
      return [walkAll(store).filter((n) => n.tag === 'option').map((n) => n.p.value), store.value];""",
              data=data(keychain=False))
    assert got == [["file", "env"], "file"]


def test_the_token_field_is_empty_after_success_and_after_closing():
    got = run("""
      fill();
      const first = field('Token');
      await press();
      const afterSuccess = first.value;
      fill();
      const second = field('Token');
      nodes.connect.close();
      return [afterSuccess, second.value];""", answers=[OK])
    assert got == ["", ""]


# ---- the saved connections: one line each (section 5)

KINDS = ["gitlab", "gitlab_enterprise"]
LABELS = {"gitlab": "GitLab", "gitlab_enterprise": "GitLab Enterprise"}
HOSTS = {"gitlab": "gitlab.com", "gitlab_enterprise": "gitlab.example.org"}
PATH = "fabrikam/team"
ROUTES = "/api/user-config/gitlab/"
ADD = "+ Connect another host"
HAND = "agentflow can't read this: edit your user file by hand."
# `draw` renders the field as the page does; `click` presses a button by its text and lets what it started finish.
LINES = """
var draw = () => fieldInput(args.field, 'f', userSettings, 'Connections');
var rowsOf = (n) => walkAll(n).filter((x) => x.p.class === 'conn-row');
var buttonsOf = (n) => walkAll(n).filter((x) => x.tag === 'button');
var labels = (n) => buttonsOf(n).map((x) => x.p.text);
var click = async (n, text) => { await buttonsOf(n).find((x) => x.p.text === text).on.click(); await tick(); };
var posted = () => sent.filter((s) => s[1] !== null);
var saves = 0; afterUserSave = async () => { saves++; };
var conflicts = []; conflictDialog = (who, message) => { conflicts.push([who, message]); };
"""


def conn(kind, **over) -> dict:
    """A status object of P3."""
    return {"kind": kind, "index": 0, "hostname": HOSTS[kind], "path": PATH, "token": "keychain", "git_auth": "token",
            "stored": True, "checked_at": "2026-12-09T10:00:00+00:00", "scopes": ["api"], "repos": ["api", "web"],
            **over}


def record(kind, path=PATH, **over) -> dict:
    """The entry of the user file."""
    host = {"hostname": HOSTS[kind]} if kind == "gitlab_enterprise" else {}
    return {**host, "path": path, "token": "keychain", **over}


def saved(kind, *records, **over) -> dict:
    return {"key": [kind, "connections"], "label": f"{LABELS[kind]} connections", "kind": "records", "target": "user",
            "fields": ["hostname", "path", "token", "git_auth"], "max": 32, "present": True, "source": "user",
            "value": list(records) if records else [record(kind)], "optional": True, "help": "", **over}


def listed(kind, *conns, enabled=True, **over) -> dict:
    found = data(**over)
    found["integrations"][kind] = {"enabled": enabled, "connections": list(conns) if conns else [conn(kind)]}
    return found


def lines(kind, script, state=None, field=None, **args):
    """`run` on a page whose user file holds `field`, with `state` as what the server says of it."""
    return run(LINES + script, data=state or listed(kind), field=field or saved(kind), kind=kind, **args)


@pytest.mark.parametrize("kind", KINDS)
def test_a_line_shows_the_connection(kind):
    got = lines(kind, "return rowsOf(draw()).map(texts);")
    (row_texts,) = got
    assert row_texts[:3] == [f"{HOSTS[kind]} / {PATH}", "Serves api, web",
                             "a token is stored in the keychain, last checked 2026-12-09, api scope OK"]


@pytest.mark.parametrize("over, line", [
    ({"token": "file", "checked_at": None, "scopes": None}, "a token is stored in an owner-only file"),
    ({"token": "env:MY_PAT", "stored": False, "checked_at": None, "scopes": None},
     "the token is read from the environment variable MY_PAT"),
    ({"token": "env:MY_PAT", "stored": False, "scopes": []},
     "the token is read from the environment variable MY_PAT, last checked 2026-12-09, missing the api scope"),
    ({"stored": False, "checked_at": None, "scopes": None}, "no token stored"),
])
def test_where_the_token_is_kept(over, line):
    got = lines("gitlab", "return rowsOf(draw()).map(texts);", state=listed("gitlab", conn("gitlab", **over)))
    assert line in got[0]


def test_a_keychain_token_without_a_keychain_says_what_to_do():
    got = lines("gitlab", "return rowsOf(draw()).map(texts);", state=listed("gitlab", keychain=False))
    assert [t for t in got[0] if "no keychain on this computer" in t]


@pytest.mark.parametrize("kind", KINDS)
def test_the_actions_of_a_line(kind):
    script = "const node = draw(); return [labels(rowsOf(node)[0]), labels(node).slice(-1)[0]];"
    assert lines(kind, script) == [["Check again", "Replace token", "Remove"], ADD]
    assert lines(kind, script, state=listed(kind, enabled=False)) == [["Replace token", "Remove"], ADD]
    env = lines(kind, script, state=listed(kind, conn(kind, token="env:MY_PAT")),
                field=saved(kind, record(kind, token="env:MY_PAT")))
    assert env == [["Check again", "Remove"], ADD]
    shut = lines(kind, "return buttonsOf(draw()).map((b) => [b.p.text, !!b.p.disabled]);",
                 field=saved(kind, readonly=True))
    assert shut == [["Check again", False], ["Replace token", True], ["Remove", True], [ADD, True]]


@pytest.mark.parametrize("kind", KINDS)
def test_replace_token_and_connect_another_open_the_form(kind):
    got = lines(kind, """
      const node = draw();
      await click(node, 'Replace token');
      const replace = [nodes['connect-title'].textContent, field('Repository URL').value, field('Repository URL').disabled];
      await click(node, args.add);
      return [replace, nodes['connect-title'].textContent, field('Repository URL').value];""", add=ADD)
    assert got == [["Replace the token", f"https://{HOSTS[kind]}/{PATH}", True], "Connect a host", ""]


@pytest.mark.parametrize("kind", KINDS)
def test_a_refused_entry_has_no_action(kind):
    # the server lists only the first; the last is a repeat of it
    field_ = saved(kind, record(kind), record(kind, path="a b"), "not a mapping", record(kind, path=PATH.upper()))
    got = lines(kind, "const node = draw(); return [rowsOf(node).map(texts), rowsOf(node).map(labels)];", field=field_)
    shown, actions = got
    assert actions[0] and actions[1:] == [[], [], []]
    assert shown[1:] == [[f"{HOSTS[kind]} / a b", HAND], ["Entry 3", HAND],
                         [f"{HOSTS[kind]} / {PATH.upper()}", HAND]]


def test_a_value_that_is_no_list_is_shown_for_gitlab():
    got = lines("gitlab", "return texts(draw());", field=saved("gitlab", value="oops"))
    assert HAND in got


@pytest.mark.parametrize("kind", KINDS)
def test_check_again_posts_the_pair_and_shows_the_rows(kind):
    got = lines(kind, """
      api = async (path, body) => { sent.push([path, body === undefined ? null : body]);
        return body === undefined ? args.data
          : {ok: true, checks: [{name: 'gitlab token valid', status: 'ok', detail: '<b>x</b>', fix: ''}]}; };
      const node = draw();
      await click(node, 'Check again');
      return [sent.map((s) => s), texts(node), texts(draw()), toasts];""")
    requests, now, again, toasts = got
    assert requests == [[ROUTES + "test", {"kind": kind, "hostname": HOSTS[kind], "path": PATH}],
                        ["/api/user-config", None]]  # and the status is read again
    assert "gitlab token valid: <b>x</b>" in now and "gitlab token valid: <b>x</b>" in again  # kept across a redraw
    assert toasts == ["The connection passed"]


def test_a_check_that_fails_shows_the_409_text():
    text = "GitLab is off; press Connect to check the connection"
    got = lines("gitlab", """
      api = async () => { const e = new Error(args.text); e.status = 409; throw e; };
      const node = draw();
      await click(node, 'Check again');
      return [texts(node), texts(draw())];""", text=text)
    assert text in got[0] and text in got[1]


@pytest.mark.parametrize("kind", KINDS)
def test_remove_asks_first(kind):
    got = lines(kind, """
      var answer = {ok: true, token_forgotten: true};
      api = async (path, body) => { sent.push([path, body]);
        if (answer.fail) { const e = new Error(answer.fail); e.status = 409; throw e; } return answer; };
      await click(draw(), 'Remove');
      const asked = [posted().length, saves, dialogs[0].title, dialogs[0].okText];
      const done = await dialogs[0].onOk();
      const after = [done, saves, toasts.slice()];
      answer = {fail: 'the file changed'};
      const stale = await dialogs[0].onOk();
      return [asked, after, posted()[0], stale, conflicts, saves];""")
    asked, after, first, stale, conflicts, saves = got
    assert asked == [0, 0, "Remove this connection?", "Remove"]
    assert after == [True, 1, ["Connection removed"]]
    assert first == [ROUTES + "remove", {"base_sha256": "a" * 64, "kind": kind, "hostname": HOSTS[kind], "path": PATH,
                                         "confirm": True}]
    assert stale is False and conflicts == [["you", "the file changed"]] and saves == 1


@pytest.mark.parametrize("kind", KINDS)
def test_the_last_connection_text_is_a_message(kind):
    text = f"Turn {LABELS[kind]} off first, or add another connection."
    got = lines(kind, """
      api = async (path, body) => { sent.push([path, body === undefined ? null : body]);
        const e = new Error(args.text); e.status = 409; throw e; };
      await click(draw(), 'Remove');
      const done = await dialogs[0].onOk();
      return [done, conflicts, saves, toasts, sent.length];""", text=text)
    assert got == [False, [], 0, [f"Not removed: {text}"], 1]  # the settings are not read again


def test_a_token_left_behind_is_shown():
    got = lines("gitlab", """
      api = async () => ({ok: true, token_forgotten: false, error: 'delete it in your keychain'});
      await click(draw(), 'Remove');
      await dialogs[0].onOk();
      return toasts;""")
    assert got == ["Connection removed; its token could not be forgotten: delete it in your keychain"]


def _note(name, organization=PATH) -> dict:
    return {"organization": organization, "name": name, "status": "warn", "detail": f"{name} detail",
            "fix": f"{name} fix"}


@pytest.mark.parametrize("kind", KINDS)
def test_the_notes_stay_on_the_line(kind):
    other = conn(kind, index=1, path="fabrikam/other", repos=[])
    notes = [_note("gitlab version", ""), _note("gitlab git auth"), _note("gitlab project", "ops")]
    done = {"ok": True, "connected": [f"{HOSTS[kind]}/{PATH}"], "ready": [], "diff": ""}
    got = lines(kind, """
      const notesOn = () => rowsOf(draw()).map((r) => texts(r).filter((t) => t.startsWith('gitlab ') || t.startsWith('Fix:')));
      const before = notesOn();
      openConnect(null);
      type('Repository URL', args.address);
      field('Token').value = args.token;
      await press();
      const after = notesOn();
      const redrawn = notesOn();
      openConnect(null);
      type('Repository URL', args.address);
      field('Token').value = args.token;
      await press();
      return [before, after, redrawn, notesOn()];""",
                state=listed(kind, conn(kind, path="Fabrikam/Team"), other),
                field=saved(kind, record(kind, path="Fabrikam/Team"), record(kind, path="fabrikam/other")),
                address=f"https://{HOSTS[kind]}/{PATH}/api", answers=[{**done, "notes": notes}, done])
    before, after, redrawn, cleared = got
    shown = ["gitlab version: gitlab version detail", "Fix: gitlab version fix",
             "gitlab git auth: gitlab git auth detail", "Fix: gitlab git auth fix"]
    assert before == [[], []]
    assert after == redrawn == [shown, []]  # the host's own rows and this path's, for that connection only
    assert cleared == [[], []]  # a later connect without notes replaces them


def test_a_removed_connection_keeps_no_notes():
    got = lines("gitlab", """
      keepGitlabNotes(['gitlab.com/' + args.path], [args.note]);
      api = async () => ({ok: true, token_forgotten: true});
      const before = texts(draw()).includes('gitlab git auth: gitlab git auth detail');
      await click(draw(), 'Remove');
      await dialogs[0].onOk();
      return [before, texts(draw()).includes('gitlab git auth: gitlab git auth detail')];""",
                path=PATH, note=_note("gitlab git auth"))
    assert got == [True, False]


@pytest.mark.parametrize("kind", KINDS)
def test_a_hostile_path_is_text(kind):
    path = "<img src=x>"
    state = listed(kind, conn(kind, path=path, repos=["<b>r</b>"]))
    for field_ in (saved(kind, record(kind, path=path)), saved(kind, record(kind, path=path + "!"))):  # listed, refused
        got = lines(kind, """
          keepGitlabNotes([args.host + '/' + args.path], [{organization: '', name: '<i>n</i>', detail: '<u>', fix: ''}]);
          const node = draw();
          return [texts(node), walkAll(node).every((n) => !['img', 'b<', 'i', 'u'].includes(n.tag)
            && !('innerHTML' in n) && !('innerHTML' in n.p))];""",
                    state=state, field=field_, host=HOSTS[kind], path=path)
        shown, clean = got
        assert clean and [t for t in shown if t.startswith(f"{HOSTS[kind]} / {path}")]


# ---- badges, merge request links and words (section 6)

FIXTURES = Path(__file__).parent / "fixtures" / "js"
VIEWS_STUB, DOM_STUB = str(FIXTURES / "_views_stub.js"), str(FIXTURES / "_dom_stub.js")
PAGE_STUB = str(FIXTURES / "_page_stub.js")
FAKE_EL = ("el = (tag, p, ...c) => ({tag, p: p || {}, c: c.flat().filter((x) => x), addEventListener() {}});"
           "globalThis.Node = Object;\n")
TEXTS = "const texts = (n) => (typeof n === 'string' ? [n] : [n.p.text, ...n.c.flatMap(texts)].filter(Boolean));\n"


@pytest.mark.parametrize("line, badge", [
    (integrations.PARKED_LINE["gitlab"], "needs GitLab (off)"),
    (integrations.PARKED_LINE["gitlab_enterprise"], "needs GitLab Enterprise (off)"),
    (integrations.NO_GITLAB_CONNECTION_LINE["gitlab"], "needs a GitLab connection"),
    (integrations.NO_GITLAB_CONNECTION_LINE["gitlab_enterprise"], "needs a GitLab Enterprise connection"),
])
def test_a_parked_gitlab_repository_says_what_it_needs_and_opens_the_form(line, badge):
    assert js(["repos.js"], "parkedBadge(args)", line) == badge
    got = run("""var got = []; connectRepo = (name) => got.push(name); ui.repo = 'a'; ui.repos = {repos: [{id: 'a', name: 'a', state: 'live'}]};
      const link = walkAll(parkedNote(args.line)).find((n) => n.tag === 'a'); link.on.click({preventDefault() {}});
      picker.active = null; closePicker = () => {}; pickFromList = () => got.push('picked');
      const item = repoOptionNode(chipModel({repos: [{id: 'b', name: 'b', state: 'live', parked: args.line}]}, null)[0]);
      const note = item.c.find((n) => n.p.class === 'repo-note'); note.p.onclick({stopPropagation() {}});
      return [link.p.text, note.p.text, got];""", line=line)
    assert got == ["Connect", badge, ["a", "b"]]


def test_the_info_switches_include_gitlab():
    got = js(["repos.js"], "setHostSwitches({integrations: args}); hostSwitches",
             {"gitlab": False, "gitlab_enterprise": False})
    assert (got["gitlab"], got["gitlab_enterprise"]) == (False, False)


def test_the_run_link_follows_pr_link_only():
    files = [VIEWS_STUB, DOM_STUB, "repos.js", "run.js"]
    url = "https://github.com/acme/app/pull/7"
    off = "setHostSwitches({integrations: {github: false}}); "
    for forge, text in (("gitlab", "MR ↗"), ("azure_repos", "PR ↗")):
        link = js(files, FAKE_EL + off + "var ui = {hosts: {forge: args.forge}}; runPrNode(args.url, args.url)",
                  {"forge": forge, "url": url})
        assert link["tag"] == "a" and link["p"] == {"href": url, "target": "_blank", "rel": "noopener noreferrer", "text": text}
    for before in ("", off):
        text = js(files, FAKE_EL + before + "var ui = {hosts: {forge: 'gitlab'}}; runPrNode(null, args)", url)
        assert text["tag"] == "span" and text["p"] == {"text": "MR " + url}


def test_the_run_header_shows_a_url_without_a_link_as_text():
    url = "https://host.example/pr/7"

    def header(link, stored):
        return js([VIEWS_STUB, DOM_STUB, "repos.js", "run.js"], FAKE_EL + """
          var ui = {hosts: {forge: 'gitlab'}}; var money = () => '', limits = () => '', workLabel = (x) => x;
          var STATUS_CLASS = {};
          runHeadNodes({label: 'L', lane: 'bug', status: 'done', metrics: null, facts: args})[1].c""",
                  {"pr_link": link, "pr_url": stored})

    assert header(None, url) == [" · ", {"tag": "span", "p": {"text": "MR " + url}, "c": []}]  # no href
    assert header(None, None) == []


def words_of_each_place(forge):
    """What each place of section 6's table says for `forge`; None is a page that knows no host."""
    hosts = None if forge is None else {"forge": forge, "tracker": forge}
    url = "https://host.example/pr/7"
    board = js([VIEWS_STUB, DOM_STUB, "repos.js", "board.js", "run.js"], FAKE_EL + TEXTS + """
      var ui = {hosts: args.hosts, board: null}, said = []; var confirm = (t) => { said.push(t); return false; };
      var act = () => {}; var dialog = (title, body) => said.push(texts(body[0]).join(''));
      var money = () => ''; var limits = () => ''; var dur = () => ''; var workLabel = (x) => x; var STATUS_CLASS = {};
      markDone({module: 'crm', ready: {skips: ['review']}});
      ACTION_BUTTONS.done.run({run_id: 'r', label: 'crm'});
      const head = runHeadNodes({label: 'L', lane: 'bug', status: 'done', metrics: null,
                                 facts: {pr_link: args.url, pr_url: args.url}});
      const form = taskFormParts({new_task: {feature: ['issue', 'new_module']}, lane_phases: {feature: []},
                                  modules: [], work_source_kind: 'specs'}, 'feature', {});
      [texts(prNode({pr_link: args.url}))[0], said[0], said[1], texts(head[1]).pop(), texts(form[0])[0]]""",
               {"hosts": hosts, "url": url})
    toast = js([PAGE_STUB, "core.js", "repos.js"], "ui.hosts = args; actionToast('done', {resumed: true})", hosts)
    drawer = js_async(["repos.js", "drawer.js"], FAKE_EL + """
      var ui = {peek: 'r', hosts: args}; var $ = () => ({}); var rows = null;
      var runPath = (id) => id, workLabel = (x) => x, money = () => '', limits = () => '', decisionData = () => ({actions: []});
      var DECISION_ACTIONS = [], entryKey = null, entryNode = null, entry = (key, data) => ({key, data});
      var patchChildren = (parent, items) => { rows = items.find((i) => i.key === 'facts').data; };
      var api = async () => ({status: 'done', actions: [], facts: {pr_url: 'u'}});
      (async () => { await loadPeek('r'); return rows.find((r) => r[1] === 'u')[0]; })();""", hosts)
    heading = js(["repos.js", "files.js"], FAKE_EL + TEXTS + """
      var ui = {hosts: args}; var routeHash = () => '';
      texts(listNode({runId: 'r', name: null, groups: groupFiles([{group: 'pull request', name: 'p', size: 1}])}))[0]""",
                 hosts)
    return [*board, toast, drawer, heading]


@pytest.mark.parametrize("forge", ["gitlab", "gitlab_enterprise", "github", None])
def test_the_words_of_each_place(forge):
    short, long, host = ("MR", "merge request", "GitLab") if str(forge).startswith("gitlab") else (
        "PR", "pull request", "GitHub")
    draft = "PR" if short == "PR" else long
    assert words_of_each_place(forge) == [
        f"{short} ↗",
        f"Mark crm done and open a draft {draft}?\n\nThese phases will not run: review. The {draft} says so.",
        f"Mark crm done and open a draft {draft}?",
        f"{short} ↗",
        f"Fill in the issue number, a new module, or both: an issue marks it on {host} and links the {long}.",
        f"Marked done: the draft {draft} opens in the background",
        long,
        long,
    ]


def test_the_files_key_stays():
    got = js(["files.js"], "[GROUP_ORDER, groupFiles([{group: 'pull request', name: 'p'}])[0].group]", None)
    assert "pull request" in got[0] and got[1] == "pull request"
