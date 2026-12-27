"""Part of `config_validate`: the GitHub Enterprise checks (C8): the personal keys, the connections' shape, the switch
that needs one, the keychain tool and the forge and tracker pair. Nothing here reads a token or imports `ghe_auth`."""
from __future__ import annotations

from agentflow import integrations, integrations_run, layers
from agentflow.config_validate_rules import _keychain_problem

NEEDS_ONE = "GitHub Enterprise is on, so it needs at least one connection (hostname, organization, token)."
IN_PACK = "is a personal setting a pack may never hold; put it in Your settings (your user config)"


class _GheChecks:
    def ghe(self) -> None:
        """`github_enterprise.*` and the pair of `forge.host` and `tracker.kind`, whichever the switch says: the shape
        is always checked, the token source and the need for one connection only while the switch is on."""
        on = self.cfg.switches.github_enterprise
        for key in ("enabled", "connections"):
            origin = layers.origin_of(self.cfg.layer_origins, f"github_enterprise.{key}")
            if origin is not None and (origin == "project" or origin.startswith("starter")):
                self.error(f"github_enterprise.{key}", IN_PACK)
        self.ghe_pair()
        # from the loaded config, not the file on disk: the Settings page validates a candidate user file this way
        block = self.cfg.merged.get("github_enterprise")
        raw = block.get("connections") if isinstance(block, dict) else None
        conns, errors = integrations.parse_ghe_connections([] if raw is None else raw)
        for path, message in errors:
            self.error(path, message)
        if not on:
            return
        if raw is None or raw == []:
            self.error("github_enterprise.connections", NEEDS_ONE)
        problem = _keychain_problem("env:NAME or file")
        if problem:
            for conn in conns:
                if conn.token == "keychain":
                    self.error(f"github_enterprise.connections[{conn.index}].token", f"token: {problem}")

    def ghe_pair(self) -> None:
        """D14: a `forge.host` and `tracker.kind` pair that names GitHub Enterprise and is not one it supports."""
        keys = []
        for block, name, allowed in (("forge", "host", integrations.FORGES), ("tracker", "kind", integrations.TRACKERS)):
            found = self.cfg.merged.get(block)
            value = found.get(name, "auto") if isinstance(found, dict) else "auto"
            if value != "auto" and value not in allowed:  # `host_keys` reports an unknown or non-text value
                return
            keys.append(value)
        try:
            integrations_run.resolve(self.repo, keys[0], keys[1])
        except ValueError as exc:
            self.error("tracker.kind", str(exc))
        except layers.LayerError:  # reported by the config load
            return
