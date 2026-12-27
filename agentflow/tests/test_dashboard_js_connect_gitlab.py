"""What only GitLab has in the Connect form (issue-284, section 1), run through node against the real page scripts."""
from __future__ import annotations

import pytest
from conftest import NODE, js, js_async
from test_dashboard_js_connect_form import PAGE, PRELUDE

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
