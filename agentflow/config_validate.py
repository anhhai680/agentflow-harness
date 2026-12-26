"""Check a loaded config against its checkout: `validate`, `validate_usage` and `deprecation_notes`. The checks live in the `config_validate_*` modules this one joins."""
from __future__ import annotations

from pathlib import Path
from typing import Literal

from agentflow import integrations
from agentflow.config import Config, Issue
from agentflow.config_validate_ghe import _GheChecks
from agentflow.config_validate_gitlab import _GitLabChecks
from agentflow.config_validate_hosts import _HostChecks
from agentflow.config_validate_lanes import _LaneChecks
from agentflow.config_validate_step_agents import _StepAgentChecks
from agentflow.config_validate_steps import _StepChecks


class _Validator(_StepChecks, _StepAgentChecks, _LaneChecks, _HostChecks, _GheChecks, _GitLabChecks):
    def __init__(self, cfg: Config, repo: Path) -> None:
        self.cfg = cfg
        self.repo = repo
        self.issues: list[Issue] = []
        self.roles = {role for agent in cfg.agents.values() for role in agent.models}

    def add(self, level: Literal["error", "warning", "note"], path: str, message: str, fixable: bool = False) -> None:
        issue = Issue(level, path, message, fixable)
        if issue not in self.issues:
            self.issues.append(issue)

    def error(self, path: str, message: str) -> None:
        self.add("error", path, message)


def validate_usage(cfg: Config) -> list[Issue]:
    """Only the problems under `usage`: it needs no repository, so the governor can re-check a reloaded config cheaply."""
    v = _Validator(cfg, Path("."))
    v.usage()
    return v.issues


WORK_SOURCE_DEPRECATED = (
    "the `{kind}` work source is deprecated and 4.0 removes it; run `agentflow backlog import --dry-run` to see "
    "the `backlog` file that would replace it (playbook §16)"
)


def deprecation_notes(cfg: Config) -> list[Issue]:
    """The notes `validate` prints beside its issues: a `capability_map` or `specs` work source is deprecated. A note
    is not a warning, so it never changes the `0 warnings` figure."""
    ws = cfg.work_source
    if ws is None or ws.kind not in ("capability_map", "specs"):
        return []
    return [Issue("note", "work_source", WORK_SOURCE_DEPRECATED.format(kind=ws.kind))]


def validate(cfg: Config, repo: Path) -> list[Issue]:
    """Return every problem found in `cfg`, checked against the checkout at `repo`."""
    v = _Validator(cfg, Path(repo))
    v.removed_defaults()
    v.project()
    v.paths()
    v.work_source()
    v.backlog_source()
    v.backlog_policy()
    v.skills_map()
    v.agents()
    v.step_agents()
    v.gate_definitions()
    v.bug_lane()
    hub_on = integrations.hub_on(cfg.hosts, cfg.switches)  # GitHub's switch, or GitHub Enterprise's on its forge
    if hub_on:
        v.vuln_lane()
    v.lanes()
    v.conditions()
    v.phases()
    v.effort()
    v.context()
    v.memory()
    v.graph()
    v.verify()
    if hub_on or cfg.hosts.forge in integrations.GITLAB_KINDS:  # GitLab's issues are cards, whatever the switches say
        v.issue_policy()
    if hub_on:  # off: no Dependabot sync, no vuln lane (`integrations` notes it)
        v.vuln()
    v.preflight()
    v.watchdog()
    v.parallel()
    v.slots()
    v.guardrails()
    v.usage()
    v.policy()
    v.approval()
    v.autonomy()
    v.hitl()
    v.route()
    v.overlays()
    v.dashboard()
    v.power()
    v.workspace()
    v.integrations()
    v.templates()
    v.brief_overrides()
    v.prompt_drift()
    return v.issues
