"""Part of `config_validate`: the GitLab checks (issue-279, Design §5): the personal keys, the connections' shape, a
hostname GitHub Enterprise also has, the switch that needs a connection, the keychain tool, the vuln keys a GitLab
forge cannot have and the settings a later slice builds (issue-280, C8). Nothing here reads a token."""
from __future__ import annotations

from agentflow import integrations, integrations_gitlab, layers, work_source
from agentflow.config_validate_rules import _keychain_problem

NEEDS_ONE = {
    "gitlab": "GitLab is on, so it needs at least one connection (path, token).",
    "gitlab_enterprise": "GitLab Enterprise is on, so it needs at least one connection (hostname, path, token).",
}
IN_PACK = "is a personal setting a pack may never hold; put it in your user config"
SHARED_HOSTNAME = "is also a GitHub Enterprise connection's hostname; remove it from one of the two lists"
LATER_RESIDUAL = ("must be human or carry on a GitLab forge: filing findings as GitLab issues is not available in this "
                  "version yet")
LATER_EVIDENCE = "must be local on a GitLab forge: reading GitLab pipelines is not available in this version yet"
LATER_AUTO_MERGE = "must be empty on a GitLab forge: merging a GitLab merge request is not available in this version yet"
LATER_KEEP_MERGEABLE = ("must be empty on a GitLab forge: keeping GitLab merge requests mergeable is not available in "
                        "this version yet")
LATER_CLAIM_REF = ("must be branch on a GitLab forge: GitLab does not document that it keeps refs/agentflow/claims over "
                   "git")


class _GitLabChecks:
    def gitlab(self) -> None:
        """`gitlab.*` and `gitlab_enterprise.*`, whichever the switches say: the shape is always checked, the token
        source and the need for one connection only while the switch is on."""
        self.gitlab_vuln()
        self.gitlab_later()
        for kind in integrations.GITLAB_KINDS:
            for key in ("enabled", "connections"):
                origin = layers.origin_of(self.cfg.layer_origins, f"{kind}.{key}")
                if origin is not None and (origin == "project" or origin.startswith("starter")):
                    self.error(f"{kind}.{key}", IN_PACK)
        try:
            user = layers.load_user_settings()
        except layers.LayerError:  # reported by the config load and by `integrations`
            return
        ghe = integrations.parse_ghe_connections(user.github_enterprise.get("connections"))[0]
        for kind, block in zip(integrations.GITLAB_KINDS, (user.gitlab, user.gitlab_enterprise)):
            raw = block.get("connections")
            conns, errors = integrations_gitlab.parse_connections(kind, [] if raw is None else raw)
            for path, message in errors:
                self.error(path, message)
            for conn in integrations_gitlab.shared_hostnames(ghe, conns):
                self.error(f"{kind}.connections[{conn.index}].hostname", SHARED_HOSTNAME)
            if not getattr(self.cfg.switches, kind):
                continue
            if raw is None or raw == []:
                self.error(f"{kind}.connections", NEEDS_ONE[kind])
            problem = _keychain_problem("env:NAME or file")
            if problem:
                for conn in conns:
                    if conn.token == "keychain":
                        self.error(f"{kind}.connections[{conn.index}].token", f"token: {problem}")

    def gitlab_vuln(self) -> None:
        """D8: the vuln lane and the two `vuln.*` keys on a GitLab forge. They are checked here because
        `config_validate` skips its own vuln checks there (`integrations.hub_on` is False)."""
        if self.cfg.hosts.forge not in integrations.GITLAB_KINDS:
            return
        for path, wanted, azure_text in (
            ("lanes", "vuln" in self.cfg.lanes, integrations.AZURE_VULN_LANE),
            ("vuln.sync", self.cfg.vuln.sync, integrations.AZURE_VULN_SYNC),
            ("vuln.dependency_review", self.cfg.vuln.dependency_review, integrations.AZURE_VULN_REVIEW),
        ):
            if wanted:
                self.error(path, azure_text.replace("Azure Repos", "a GitLab forge"))

    def gitlab_later(self) -> None:
        """C8: the settings on a GitLab forge that a later slice builds, whichever the switches say."""
        cfg = self.cfg
        if cfg.hosts.forge not in integrations.GITLAB_KINDS:
            return
        for path, wanted, message in (
            ("autonomy.residual_findings", cfg.autonomy.get("residual_findings") == "issue", LATER_RESIDUAL),
            ("verify.evidence", cfg.verify.evidence == "ci", LATER_EVIDENCE),
            ("ci.auto_merge", cfg.ci.get("auto_merge"), LATER_AUTO_MERGE),
            ("ci.keep_mergeable", cfg.ci.get("keep_mergeable"), LATER_KEEP_MERGEABLE),
            ("backlog.claim_ref", cfg.backlog.claims and work_source.kind(cfg) == "backlog"
             and cfg.backlog.claim_ref != "branch", LATER_CLAIM_REF),
        ):
            if wanted:
                self.error(path, message)
