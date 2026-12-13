"""The dashboard's GitHub Enterprise parts, run through node against the real page scripts."""
from __future__ import annotations

import pytest
from conftest import NODE, js

from agentflow import integrations

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not installed")

GHE = {"forge": "github_enterprise", "tracker": "github_enterprise"}


def test_ghe_badges():
    got = js(["repos.js"], """(() => {
      const on = hostBadges(args.ghe);
      setHostSwitches({integrations: {github: true, azure_devops: false, github_enterprise: false}});
      const off = hostBadges(args.ghe);
      const offAzureBoards = hostBadges({forge: "github_enterprise", tracker: "azure_boards"});
      setHostSwitches({integrations: {github: true, azure_devops: true, github_enterprise: true}});
      return [on, off, offAzureBoards, hostBadges({forge: "github_enterprise", tracker: "azure_boards"})];
    })()""", {"ghe": GHE})
    assert got == [["GitHub Enterprise"], [], ["Azure Boards"], ["GitHub Enterprise", "Azure Boards"]]


def test_ghe_badges_show_until_the_page_reads_the_switches():
    assert js(["repos.js"], "hostBadges(args)", GHE) == ["GitHub Enterprise"]


def test_ghe_parked_badges():
    lines = [integrations.PARKED_LINE["github_enterprise"], integrations.NO_GHE_CONNECTION_LINE,
             integrations.PARKED_LINE["github"], integrations.NO_CONNECTION_LINE]
    got = js(["repos.js"], "args.map(parkedBadge)", lines)
    assert got == ["needs GitHub Enterprise (off)", "needs a GitHub Enterprise connection", "needs GitHub (off)",
                   "needs an Azure DevOps connection"]
