"""Part of `config_validate`: the GitLab checks (issue-279, Design §5): the personal keys, the connections' shape, a
hostname GitHub Enterprise also has, the switch that needs a connection, the keychain tool, the vuln keys a GitLab
forge cannot have, the labels GitLab cannot take (issue-283, Design 9) and the settings a later slice builds
(issue-280, C8). Nothing here reads a token."""
from __future__ import annotations

from agentflow import integrations, integrations_gitlab, layers, work_source
from agentflow.config_validate_rules import _keychain_problem

NEEDS_ONE = {
    "gitlab": "GitLab is on, so it needs at least one connection (path, token).",
    "gitlab_enterprise": "GitLab Enterprise is on, so it needs at least one connection (hostname, path, token).",
}
IN_PACK = "is a personal setting a pack may never hold; put it in your user config"
SHARED_HOSTNAME = "is also a GitHub Enterprise connection's hostname; remove it from one of the two lists"
LATER_CLAIM_REF = ("must be branch on a GitLab forge: GitLab does not document that it keeps refs/agentflow/claims over "
                   "git")


class _GitLabChecks:
    def gitlab(self) -> None:
        """`gitlab.*` and `gitlab_enterprise.*`, whichever the switches say: the shape is always checked, the token
        source and the need for one connection only while the switch is on."""
        self.gitlab_vuln()
        self.gitlab_later()
        self.gitlab_labels()
        for kind in integrations.GITLAB_KINDS:
            for key in ("enabled", "connections"):
                origin = layers.origin_of(self.cfg.layer_origins, f"{kind}.{key}")
                if origin is not None and (origin == "project" or origin.startswith("starter")):
                    self.error(f"{kind}.{key}", IN_PACK)
        ghe = integrations.parse_ghe_connections(self._user_connections("github_enterprise"))[0]
        for kind in integrations.GITLAB_KINDS:
            raw = self._user_connections(kind)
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

    def _user_connections(self, block: str) -> object:
        """`<block>.connections` as the loaded config has it, not as the file on disk does: the Settings page validates
        a candidate user file this way."""
        found = self.cfg.merged.get(block)
        return found.get("connections") if isinstance(found, dict) else None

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
        if cfg.backlog.claims and work_source.kind(cfg) == "backlog" and cfg.backlog.claim_ref != "branch":
            self.error("backlog.claim_ref", LATER_CLAIM_REF)

    def gitlab_labels(self) -> None:
        """What GitLab cannot take as a label, beyond what `issue_policy` says on every host: a comma in an
        `epic_labels` entry, and a `sync_label` that its issue list reads as a filter."""
        if self.cfg.hosts.forge not in integrations.GITLAB_KINDS:
            return
        pol = self.cfg.issues
        for i, name in enumerate(pol.epic_labels):
            if "," in name:
                self.error("issues.epic_labels", f"entry {i} must hold no comma: GitLab reads it as two labels")
        if pol.sync_label.casefold() in ("none", "any"):
            self.error("issues.sync_label", "must not be `None` or `Any` on a GitLab forge: GitLab reads them as "
                       "no label and any label")
