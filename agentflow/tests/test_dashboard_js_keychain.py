"""The connections where agentflow has no keychain (native Windows): it is not offered for a new connection of Azure
DevOps or GitHub Enterprise, and a saved connection that still names it says so."""
from __future__ import annotations

import pytest
from conftest import NODE, js
from test_dashboard_js_connect_azure import OK, ROWS, lines, run, status
from test_dashboard_js_connect_azure import data as azure_data
from test_dashboard_js_connect_azure import texts as azure_texts
from test_dashboard_js_ghe import EL, GHE_FIELD, SAVED, UI, ghe_data, texts

from agentflow import integrations, integrations_view, token_store

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")


def on(data: dict, keychain: bool | None) -> dict:
    """`data` as a server with (`True`), without (`False`) or not reporting (`None`) a keychain sends it."""
    if keychain is not None:
        data["integrations"]["keychain"] = keychain
    return data


def ghe(keychain, enabled=True, field=GHE_FIELD):
    return js(UI, EL + "userSettings.data = args.data; gheLinesInput(args.field, 'f')",
              {"data": on(ghe_data(enabled), keychain), "field": field})


@pytest.mark.parametrize(("platform", "tool"), [("darwin", "security"), ("linux", "secret-tool"), ("win32", None)])
def test_the_server_says_whether_there_is_a_keychain(platform, tool):
    assert token_store.keychain_tool(platform) == tool
    switches = integrations.Switches(github=True, azure_devops=False)
    assert integrations_view.user_status(switches, None, [], None, keychain=tool is not None)["keychain"] is (tool is not None)


@pytest.mark.parametrize("enabled", [True, False])
def test_a_saved_azure_connection_on_the_keychain_says_it_does_not_work(enabled):
    def said(keychain, token="keychain"):
        node = lines([status(token=token)], enabled=enabled, keychain=keychain)
        return [t for t in azure_texts(node) if "no keychain" in t]

    assert not said(True) and not said(None)
    (line,) = said(False)
    assert "press Replace token" in line
    assert not said(False, "file")


@pytest.mark.parametrize(("keychain", "store"), [(True, "keychain"), (False, "file")])
def test_the_azure_form_keeps_a_new_token_where_it_works(keychain, store):
    got = run("""
      openConnect(args.data.integrations.setup[0]);
      choose(args.pat);
      field('Token').value = args.token;
      await press();
      return connects().map((b) => b.store);""", data=azure_data(*ROWS, keychain=keychain), answers=[OK])
    assert got == [store]


@pytest.mark.parametrize("enabled", [True, False])
def test_a_saved_ghe_connection_on_the_keychain_says_it_does_not_work(enabled):
    assert not [t for t in texts(ghe(True, enabled)) if "no keychain" in t]
    assert not [t for t in texts(ghe(None, enabled)) if "no keychain" in t]
    (line,) = [t for t in texts(ghe(False, enabled)) if "no keychain" in t]
    assert "press Replace token" in line
    assert not [t for t in texts(ghe(False, enabled, {**GHE_FIELD, "value": [{**SAVED[0], "token": "file"}]})) if "no keychain" in t]
