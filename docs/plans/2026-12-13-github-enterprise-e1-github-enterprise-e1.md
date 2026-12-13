# GitHub Enterprise E1 (switch, connections, tokens, doctor) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking. Inside an agentflow run the runner commits after each task's gates; an agent never commits.

**Goal:** Add the `github_enterprise` switch and its required connections, recognise a configured GHE `origin`, park or refuse such a repository (E1 never calls `gh` for it), add `ghe_auth.py`, the `run_env` floor, the `validate` rules and the doctor `ghe` rows.

**Architecture:** The pure rules (`integrations.py`, `forge.Remote.parse`, the new `ghe_checks.py`) take values and return verdicts; the actors (`integrations_run.py`, `ghe_auth.py`, `doctor.py`) read the user file, `origin`, the token source and `gh`. GHE follows the Azure DevOps switch design (off means absent; `ghe_auth` is imported only after a switch check). Until E2 ships the forge, both `for_repo`s and `pipeline.start_refusal` refuse a GHE pair with `GHE_NOT_SHIPPED_LINE` (D15).

**Tech Stack:** Python 3.12, stdlib + `pyyaml`; pytest with `agentflow/tests/bin/gh` (fake `gh`); dashboard JS tested by `test_dashboard_js.py`.

**Spec:** `docs/specs/agentflow-github-enterprise-proposal.md` (approved). Read sections 1, 2, 4, 6, 7, Contracts C1–C9 and Security. Rollout row **E1** is this plan.

## Global Constraints

- Engine imports stay stdlib + `yaml`; no new dependency. No project names in engine files (`test_portability.py`).
- Every source file stays under 1,000 lines; new modules aim for 300–500. `doctor.py` (1,191) and `config_validate_hosts.py` (786) are already large: put new logic in the new modules named below and keep additions there small.
- With default switches (`github: true`, `azure_devops: false`, `github_enterprise: false`) nothing changes: `agentflow/tests/fixtures/explain/*.txt` stay byte-identical, and a GHE-looking origin with no connection resolves to `github`.
- `ghe_auth` is imported only after a GHE switch check, and in E1 only by `doctor.py`. Never by `run_env`, `state`, `pipeline`, `integrations`, `integrations_run`, `config_validate*` or `config_edit`.
- A GHE token never appears in YAML, argv, `os.environ`, an event, a log line, a `Check` detail or fix, or an error message. Messages name the source and the connection, never the value (C6).
- `validate` stays offline: it never reads a token and never runs `gh`.
- Every `gh` call for GHE runs with `env=ghe_auth.gh_env(conn, token, parent)` and `--hostname <hostname>`. All four `gh` token variables are removed first, then only `token_variable(hostname)` is set (D9).
- Exact texts: `PARKED_LINE["github_enterprise"]`, `NO_GHE_CONNECTION_LINE`, `GHE_VULN_*`, `GHE_NOT_SHIPPED_LINE` and the C8 validate texts are copied verbatim from the spec's Contracts.
- Each new config key ships with a Settings field or a protected key, `validate` checks, a `test_config_edit.py` case and a playbook §14 line.
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!`. Add no `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Test command form: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q`.
- Outside this plan: the spec's request to add `agentflow/ghe_auth.py`, `git_auth.py` and `forge_github.py` to `overlays.security.when_paths` edits `.agentflow/config.yaml`. That path is forbidden in a run, so a human makes the change. E5 owns the playbook §20 and `ARCHITECTURES.md` updates.

## Review Focus

1. **A user file `validate` would reject now breaks config load.** `config._loaded_hosts` calls `integrations_run.resolve`, which reads the user file through `enterprise_hosts()`. A file with `github_enterprise.enabled: "yes"` raises `LayerError`, and before E1 nothing on that path read the user file. Expected: `load_config` still returns, and `validate` reports the bad key. Pinned in Task 4.
2. **A look-alike or built-in host claims to be GHE.** Expected: `github.contoso.com.evil.test`, an encoded slash, a port on `https`, `root@` over ssh, and `github.com` listed as an enterprise host all parse as today (None, or `github`). Pinned in Task 2.
3. **A token-shaped value in any connection key** (`hostname: ghp_…`, or an unknown key whose value or name is a token). Expected: an error at that key whose text never contains the value, from `validate` and from the Settings save. Pinned in Tasks 1, 6 and 7.
4. **A connection that is invalid elsewhere still names `env:NAME`.** Expected: `NAME` is still dropped from agent and gate env, even with GHE off, because the floor reads the raw entries. Pinned in Task 3.
5. **A hold that changes cause partway.** A run is held for `no_connection`, then the switch goes off (or the reverse). Expected: one `run_held` and one `run_hold_ended`, no exception, and the run resumes only when the switch is on and a connection matches. Pinned in Task 5.

---

## File Structure

| File | Change | Responsibility · interface · imported by |
|---|---|---|
| `agentflow/integrations.py` | modify | Pure host rules (C1): `HOSTS`/`FORGES`/`TRACKERS`, `Switches.github_enterprise`, `GheConnection`, the new lines, `resolve_hosts` (D14 pairs), `needs`, `verdict(…, ghe_connection=None)`, `parse_ghe_connections`, `match_ghe`. Imported by everything that imports it today. |
| `agentflow/forge.py` | modify | `GITHUB_ENTERPRISE`, `GHE_NOT_SHIPPED_LINE`, `Remote.hostname`, `Remote.parse(url, enterprise_hosts)`, `host_of(url, enterprise_hosts)`, and the GHE branch of `for_repo` (C2). |
| `agentflow/tracker.py` | modify | GHE branch of `for_repo`, the mirror of `forge.for_repo`'s. |
| `agentflow/layers.py` | modify | C5: `USER_KEYS`, `UserSettings.github_enterprise`, `switch_values` → 3-tuple. |
| `agentflow/config.py` | modify | `_loaded_switches` reads three switches. `_loaded_hosts` survives a `LayerError`. |
| `agentflow/defaults/config.yaml` | modify | `github_enterprise: {enabled: false, connections: []}`; the `forge.host`/`tracker.kind` comments name `github_enterprise`. |
| `agentflow/run_env.py` | modify | C7: `TOKEN_FLOOR` gains 2 names; `_ghe_env_names(settings)` joins `_load_connection_env_names`. |
| `agentflow/integrations_run.py` | modify | C3: `switches()` (3 switches), `enterprise_hosts()`, `resolve`, `ghe_connection_for`, `parked`. |
| `agentflow/pipeline.py` | modify | `start_refusal` returns `forge.GHE_NOT_SHIPPED_LINE` for a usable GHE pair (D15); `run`, `queue`, `explain` and the dashboard already call it. |
| `agentflow/host_lane.py`, `agentflow/state.py` | modify | C4: the `no_connection` hold and the reducer copying `cause`. |
| `agentflow/config_validate_ghe.py` | **create** | `_GheChecks` mixin, one entry point `ghe(self) -> None`: pack-held GHE keys, user connections, the empty-list rule, keychain tool, D14 pair error. Uses `self.cfg`, `self.repo`, `self.error`, `self.add` like `_HostChecks`. Imported by `config_validate.py` (added to `_Validator`'s bases). ~150 lines. |
| `agentflow/config_validate_hosts.py`, `config_validate_lanes.py`, `config_validate.py` | modify | Call `self.ghe()`; `BOTH_OFF` covers three switches; GHE parked lines; `GHE_VULN_*`. |
| `agentflow/config_edit.py`, `agentflow/dashboard_ui/settings.js` | modify | The two user fields (hidden until E4's panel), `_SWITCH_KEYS`, a GHE connections check, and refusing GHE on from the page (see Task 7). |
| `agentflow/ghe_auth.py` | **create** | C6 token actor: `token`, `drop_cached`, `gh_env`, `token_variable`, `account`, `token_file`, `source_name`, `source_label`, `GhEnterpriseAuthError`. A copy of `github_auth.py`'s keychain and file rules, keyed by connection. Imports `forge`, `pack`, `safeio`, `layers`, `integrations` (types only). Imported only by `doctor.py` in E1. ~300 lines. |
| `agentflow/ghe_checks.py` | **create** | Pure doctor rules (no file, clock, process or network): `SERVER_FLOOR`, `oauth_scopes`, `missing_scopes`, `version_below`, `refusal_kind`, `has_workflows`. Imported by `doctor.py`. ~100 lines. |
| `agentflow/doctor.py` | modify | C9 rows: `ghe_valid_row`, `ghe_org_row`, `ghe_scope_rows`, `ghe_version_row` (public, reused by E4), `_ghe_checks`, and a call from `run_checks`. Keep the addition to about 130 lines; the reasoning lives in `ghe_checks.py`. |
| `agentflow/tests/bin/gh` | modify | `$FAKE_GH_ENV_LOG` plus GHE replies (Task 9). |
| `docs/agentflow-playbook.md` §14, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | modify | Key lines, changelog, version 3.78. |

---

### Task 1: Pure GHE rules in `integrations.py`

**Depends on:** none

**Files:**
- Modify: `agentflow/integrations.py:18-120` (names, `Switches`, lines, `resolve_hosts`, `needs`, `verdict`); add `parse_ghe_connections` and `match_ghe` after `match_project` (`:297`)
- Modify: `agentflow/tests/test_integrations.py:93-114` (`PARKED_LINE` gains its third key; `HOSTS`/`FORGES`/`TRACKERS` get their third member)
- Test: create `agentflow/tests/test_integrations_ghe.py`

**Interfaces:**
- Produces (C1, verbatim names): `HOSTS = ("github", "azure_devops", "github_enterprise")`, `FORGES = ("github", "azure_repos", "github_enterprise")`, `TRACKERS = ("github", "azure_boards", "github_enterprise")`; `Switches(github: bool, azure_devops: bool, github_enterprise: bool = False)`; `GheConnection(index: int, hostname: str, organization: str, token: str, git_auth: str)` (frozen); `PARKED_LINE["github_enterprise"]`, `NO_GHE_CONNECTION_LINE`, `GHE_VULN_LANE`, `GHE_VULN_SYNC`, `GHE_VULN_REVIEW`; `resolve_hosts(forge_key, tracker_key, origin_host) -> Hosts`; `needs(hosts) -> frozenset[str]`; `verdict(hosts, switches, connection, ghe_connection: GheConnection | None = None) -> Usable | Parked`; `parse_ghe_connections(raw: object) -> tuple[list[GheConnection], list[tuple[str, str]]]`; `match_ghe(conns: Sequence[GheConnection], hostname: str, owner: str) -> GheConnection | None`.
- Also produced: `PAIR_NEEDS_GHE_FORGE = "GitHub Enterprise issues need a GitHub Enterprise forge"` and `PAIR_GHE_FORGE_TRACKER = "a GitHub Enterprise forge takes a GitHub Enterprise or Azure Boards tracker"`. These are the C8 texts as module constants; `resolve_hosts` raises `ValueError` with exactly one of them, and Task 6 reports `str(exc)`.

- [x] **Step 1: Write the failing tests** in `test_integrations_ghe.py`:

```python
SERVER = GheConnection(0, "github.contoso.com", "fabrikam", "keychain", "token")
GHE = Hosts("github_enterprise", "github_enterprise")

def test_names_lines_and_defaults():
    assert integrations.HOSTS == ("github", "azure_devops", "github_enterprise")
    assert Switches(True, False).github_enterprise is False
    assert integrations.DEFAULT_SWITCHES == Switches(True, False, False)
    assert PARKED_LINE["github_enterprise"] == ("This repository uses GitHub Enterprise (off). Turn it on in Your "
                                                "settings → Integrations.")
    assert NO_GHE_CONNECTION_LINE == ("GitHub Enterprise is on, but no connection matches this repository's host and "
                                      "organization. Add one in Your settings → Integrations.")
    # and GHE_VULN_LANE / GHE_VULN_SYNC / GHE_VULN_REVIEW equal C1's texts

@pytest.mark.parametrize("forge_key, tracker_key, origin, want", [
    ("auto", "auto", "github_enterprise", GHE),
    ("auto", "auto", None, Hosts("github", "github")),          # GHE-looking origin, no connection: as today
    ("github_enterprise", "auto", None, GHE),
    ("github_enterprise", "azure_boards", None, Hosts("github_enterprise", "azure_boards")),
    ("auto", "github_enterprise", "github_enterprise", GHE),
])
def test_resolve_hosts_ghe(forge_key, tracker_key, origin, want): ...

@pytest.mark.parametrize("forge_key, tracker_key, origin, text", [
    ("github", "github_enterprise", None, PAIR_NEEDS_GHE_FORGE),
    ("azure_repos", "github_enterprise", None, PAIR_NEEDS_GHE_FORGE),
    ("auto", "github_enterprise", "github", PAIR_NEEDS_GHE_FORGE),
    ("github_enterprise", "github", None, PAIR_GHE_FORGE_TRACKER),
    ("auto", "github", "github_enterprise", PAIR_GHE_FORGE_TRACKER),
])
def test_resolve_hosts_refuses_other_ghe_pairs(...):  # pytest.raises(ValueError) and str(exc) == text

def test_needs_ghe():  # GHE -> {"github_enterprise"}; (GHE, azure_boards) -> {"github_enterprise", "azure_devops"}

@pytest.mark.parametrize("on", list(itertools.product([False, True], repeat=3)))
def test_verdict_every_switch_combination(on):
    switches = Switches(*on)
    got = verdict(GHE, switches, None, SERVER)
    assert got == (Usable() if on[2] else Parked("github_enterprise", PARKED_LINE["github_enterprise"]))
    if on[2]:
        assert verdict(GHE, switches, None, None) == Parked("github_enterprise", NO_GHE_CONNECTION_LINE)
    assert verdict(GITHUB_ONLY, switches, None) == (Usable() if on[0] else Parked("github", PARKED_LINE["github"]))
```

Parse tests: one `_parse(*entries)` helper, as in `test_integrations.py:176`.
- `test_parse_ghe_valid`: `{"hostname": "GitHub.Contoso.com", "organization": "Fabrikam", "token": "keychain"}` gives `GheConnection(0, "github.contoso.com", "fabrikam", "keychain", "token")`. `env:GHE_PAT`, `file`, `git_auth: credential_manager` and `contoso.ghe.com` are each accepted.
- `test_parse_ghe_errors` (parametrized; each row is the exact `(path, message)`, with `P = "github_enterprise.connections"`):
  - A missing or non-string `hostname`, `organization` or `token` gives `(f"{P}[0].<key>", "is required and must be a string")`.
  - The hostnames `https://h.example`, `h.example:8443`, `h.example/x`, `u@h.example`, `localhost` and `-bad.example` give `"must be a DNS name with no scheme, port, path or userinfo"`.
  - `github.com`, `api.github.com` and `GITHUB.COM` give `"names GitHub itself; use the GitHub integration"`.
  - The organizations `"a"*40`, `-x` and `a_b` give `"must be a GitHub owner name (letters, digits and -, 1 to 39)"`.
  - The tokens `gh`, `env:lower` and `keychain ` give `"must be keychain, file, or env:NAME with NAME in capitals, digits and _"`.
  - `git_auth: pat` gives `"must be token or credential_manager"`.
  - An unknown key `url` gives `(f"{P}[0]", "has an unknown key 'url'")`.
  - A non-mapping entry gives `(f"{P}[0]", "must be a mapping with hostname, organization, token and git_auth keys")`.
  - A `raw` that is not a list gives `(P, "must be a list of connections")`.
- `test_parse_ghe_token_shaped_values_never_echoed`: the values `"ghp_" + "a"*36`, `"github_pat_" + "x"*30`, `"gho_" + "b"*36`, `"ghs_" + "c"*36` and 40 hex characters are placed in `token`, `hostname`, `organization` and an unknown key. Each gives `"looks like a token; store it in the keychain, a file or a variable"` at that key's path. The value appears in no message, and an unknown key whose *name* is token-shaped is shown as `'<hidden>'`.
- `test_parse_ghe_repeats_and_bounds`:
  - Two entries with the same pair in different case: the second gives `(f"{P}[1]", "repeats the hostname and organization of an earlier connection")`, and only one connection is returned.
  - 33 entries: `(P, "holds more than 32 connections; the rest are not read")`, and 32 are parsed.
  - A bad entry keeps its index: if entry 1 is bad, entry 2's `index` is 2.
- `test_match_ghe`: an exact, case-insensitive match is found; `github.contoso.com.evil.test` gives None; another owner gives None; a personal-account owner matches.

- [x] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_ghe.py agentflow/tests/test_integrations.py --import-mode=prepend -q`
Expected: FAIL (ImportError on `GheConnection`).

- [x] **Step 3: Implement** in `integrations.py`:
- `parse_ghe_connections` mirrors `parse_connections` (`:224`) and takes section 6's rules:
  - lower-case the hostname, then require the DNS regex and `len <= 253`;
  - lower-case the organization after `^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$`;
  - the token is `keychain|file|env:[A-Z_][A-Z0-9_]{0,63}` (reuse `_TOKEN_ENV`);
  - `git_auth` defaults to `token`.
- A private `_ghe_token_shaped(value: object) -> bool` (prefixes `ghp_`, `github_pat_`, `gho_`, `ghs_`, or `fullmatch [0-9a-fA-F]{40}`) runs before each key's own rule. `_clip` also hides a GHE token shape.
- `verdict` keeps its order: an off switch in `HOSTS` order, then Azure's connection, then `ghe_connection`.
- The module stays pure: `test_integrations_module_is_pure` must still pass.

- [x] **Step 4: Run the tests and see them pass** (same command). Expected: PASS.

---

### Task 2: `Remote.parse(enterprise_hosts)` and the GHE branch of both `for_repo`s

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/forge.py:26-33` (constants), `:216-237` (`for_repo`), `:303-371` (`Remote`, `parse`, `host_of`)
- Modify: `agentflow/tracker.py:120-141`
- Test: create `agentflow/tests/test_forge_ghe.py`

**Interfaces:**
- Consumes: `integrations.HostOff("github_enterprise")`, `Switches.github_enterprise`.
- Produces: `forge.GITHUB_ENTERPRISE = "github_enterprise"`; `forge.GHE_NOT_SHIPPED_LINE` (C2 text); `Remote.hostname: str = ""` (lower-cased, set only for GHE); `Remote.parse(url: object, enterprise_hosts: frozenset[str] = frozenset()) -> Remote | None`; `host_of(url: object, enterprise_hosts: frozenset[str] = frozenset()) -> str | None`.

- [ ] **Step 1: Write the failing tests** (`E = frozenset({"github.contoso.com"})`):
- `test_ghe_forms` (parametrized): `https://github.contoso.com/fabrikam/app.git`, `https://GitHub.Contoso.com/fabrikam/app`, `ssh://git@github.contoso.com:2222/fabrikam/app` and `git@github.contoso.com:fabrikam/app.git` each give `Remote(host="github_enterprise", owner="fabrikam", name="app", hostname="github.contoso.com")`.
- `test_ghe_hostile_forms_are_none` (parametrized, with `E`): `https://github.contoso.com.evil.test/f/a`, `https://evil.test/github.contoso.com/f/a`, `https://github.contoso.com:443/f/a`, `https://github.contoso.com/f/a/b`, `https://github.contoso.com/f%2fa/b`, `https://github.contoso.com/../a`, `ssh://root@github.contoso.com/f/a`, `git@github.contoso.com:f/a?x` and `"https://github.contoso.com/f/a\n"`.
- `test_no_enterprise_hosts_is_today`: `Remote.parse("https://github.contoso.com/f/a") is None` and `host_of(...) is None`.
- `test_builtin_host_is_never_ghe`: `Remote.parse("https://github.com/o/r", frozenset({"github.com"}))` has host `"github"` and hostname `""`. The same holds for `dev.azure.com`.
- `test_host_of_enterprise`: `host_of(url, E) == "github_enterprise"`.
- `test_ghe_off_raises_host_off_and_imports_nothing`: runs in a subprocess, the way `test_forge.py:537` does. The cfg is `SimpleNamespace(switches=Switches(True, False, False), hosts=Hosts("github_enterprise", "github_enterprise"))`. `forge.for_repo` and `tracker.for_repo` raise `HostOff` with `.host == "github_enterprise"`. Afterwards `agentflow.forge_github`, `agentflow.tracker_github` and `agentflow.ghe_auth` are not in `sys.modules`.
- `test_ghe_on_is_not_shipped`: with `Switches(False, False, True)`, both raise a `HostError` that is not a `HostOff`, with `str(exc) == forge.GHE_NOT_SHIPPED_LINE`. The same modules stay unimported.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge_ghe.py --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement.**
- In `parse`, the scp prefilter (`:323`) also admits a host in `enterprise_hosts`.
- After the built-in branches, a host in `{h.lower() for h in enterprise_hosts}` gives `replace(_github(segments), host=GITHUB_ENTERPRISE, hostname=host)`. Over `https` this uses the `github.com` userinfo rule as written. Over ssh it needs `userinfo == "git" and at`.
- `for_repo`: check `hosts.forge == "github_enterprise"` before the GitHub fallback. If the switch is off, raise `HostOff`. If it is on, raise `HostError(GHE_NOT_SHIPPED_LINE)`. `tracker.for_repo` checks `hosts.tracker` the same way.

- [ ] **Step 4: Run** Task 2's file plus `agentflow/tests/test_forge.py agentflow/tests/test_tracker.py agentflow/tests/test_host_seams.py`. Expected: PASS.

---

### Task 3: Three switches in `layers`/`config`, the defaults block, and the `run_env` floor

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/layers.py:26-33` (`USER_KEYS`), `:448-472` (`UserSettings`, `switch_values`), `:603-606` (`load_user_settings` return)
- Modify: `agentflow/config.py:1699-1712` (`_loaded_switches` loops over the three names and returns `Switches(*values)`)
- Modify: `agentflow/integrations_run.py:31-36` (`switches()` passes the three blocks)
- Modify: `agentflow/defaults/config.yaml:155-163`. Add a `github_enterprise:` block after `azure_devops:` with `enabled: false` and `connections: []` and one-line comments in the existing style. Add `github_enterprise` to the `forge.host` and `tracker.kind` comments.
- Modify: `agentflow/run_env.py:36` (`TOKEN_FLOOR`) and `:83-88` (add `_ghe_env_names`)
- Test: `agentflow/tests/test_layers.py:967-978` (now 3-tuples, plus new cases), `agentflow/tests/test_config_edit.py:2556` (3-tuple), new cases in `agentflow/tests/test_run_env.py` and `agentflow/tests/test_config.py`

**Interfaces:**
- Produces: `layers.switch_values(merged) -> tuple[bool, bool, bool]`; `UserSettings.github_enterprise: dict = {}`; `USER_KEYS` gains `"github_enterprise.enabled", "github_enterprise.connections"`; `run_env.TOKEN_FLOOR == frozenset({"AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN", "GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN"})`.
- `config_edit._both_off` needs no edit: `Switches(*three) == Switches(False, False)` already compares all three. Task 7 tests it.

- [ ] **Step 1: Write the failing tests.**
- `test_layers.py`:
  - `switch_values({}) == (True, False, False)`;
  - `switch_values({"github_enterprise": {"enabled": True}}) == (True, False, True)`;
  - `{"github_enterprise": ["x"]}` raises `LayerError` with `path == "github_enterprise"`;
  - `{"github_enterprise": {"enabled": "yes"}}` raises with `path == "github_enterprise.enabled"`;
  - a user file holding a `github_enterprise` block gives `load_user_settings().github_enterprise` equal to it;
  - a user file with `github_enterprise: {foo: 1}` is refused by `check_user`.
- `test_config.py`: `load_config(...).switches.github_enterprise` is True only when the user file sets it. A pack setting `github_enterprise: {enabled: true}` leaves it False.
- `test_run_env.py::test_ghe_token_names_are_always_dropped`:
  - With GHE off and a user file whose only entry is `{hostname: "bad host", token: "env:MY_GHE_PAT"}`, `floor_names({"GH_ENTERPRISE_TOKEN": "x", "GITHUB_ENTERPRISE_TOKEN": "x", "MY_GHE_PAT": "x", "GH_TOKEN": "x"}) == {"GH_ENTERPRISE_TOKEN", "GITHUB_ENTERPRISE_TOKEN", "MY_GHE_PAT"}`.
  - Afterwards `"agentflow.ghe_auth" not in sys.modules`.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_layers.py agentflow/tests/test_run_env.py agentflow/tests/test_config.py agentflow/tests/test_config_edit.py --import-mode=prepend -q`. Expected: the new cases FAIL.

- [ ] **Step 3: Implement.** `_ghe_env_names(settings)` reads the raw `settings.github_enterprise.get("connections")`. For each dict entry whose `token` is a str that fullmatches `env:[A-Z_][A-Z0-9_]{0,63}`, it collects `NAME`, whatever the switch and whether or not the entry is otherwise valid. It does not import `ghe_auth`.

- [ ] **Step 4: Run** the same command plus `agentflow/tests/test_integrations_run.py agentflow/tests/test_switches.py agentflow/tests/test_explain.py`. Expected: PASS. The golden files are unchanged; a test that prints the engine defaults may need the new block added to its expectation.

---

### Task 4: `integrations_run` reads the GHE connections; parking and the D15 start refusal

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `agentflow/integrations_run.py:59-108` (`resolve`, new `enterprise_hosts`, `ghe_connection_for`, `parked`)
- Modify: `agentflow/config.py:1715-1729`. `_loaded_hosts` catches `(ValueError, layers.LayerError)` and returns `GITHUB_ONLY`; the docstring says a user file `validate` rejects gives A1's pair.
- Modify: `agentflow/pipeline.py:176-187`. When `found is None` and `"github_enterprise" in integrations.needs(cfg.hosts)`, `start_refusal` returns `forge.GHE_NOT_SHIPPED_LINE`. Update the `StartRefusal` docstring.
- Test: create `agentflow/tests/test_integrations_run_ghe.py`; add one case to `agentflow/tests/test_init.py`

**Interfaces:**
- Consumes: `parse_ghe_connections`, `match_ghe`, `Remote.parse(url, enterprise_hosts)`, `layers.load_user_settings().github_enterprise`.
- Produces (C3): `enterprise_hosts() -> frozenset[str]`; `resolve(repo, forge_key, tracker_key) -> Hosts`; `ghe_connection_for(repo: Path, cfg: Config) -> GheConnection | None`; `parked(cfg, repo) -> Parked | None`. Each reads no token and runs no `gh`.

- [ ] **Step 1: Write the failing tests.**
- Fixture: a pack repo whose `origin` is set by `git remote set-url origin https://github.contoso.com/fabrikam/app.git`. Clear `integrations_run._ORIGINS` between tests. The user file is written under `layers.user_config_path()` (conftest's `XDG_*`).
- `test_enterprise_hosts_whatever_the_switch`: GHE off, with one valid and one invalid entry, gives `frozenset({"github.contoso.com"})`.
- `test_resolve_ghe_origin`: with a connection, `Hosts("github_enterprise", "github_enterprise")`; with none, `Hosts("github", "github")`.
- `test_ghe_connection_for`:
  - it returns the matching `GheConnection`;
  - an origin owner `other` gives None;
  - a `github` pair gives None.
- `test_parked_ghe`:
  - switch off gives `Parked("github_enterprise", PARKED_LINE["github_enterprise"])`;
  - on with no match gives `Parked("github_enterprise", NO_GHE_CONNECTION_LINE)`;
  - on with a match gives None.
- `test_start_refusal_ghe`:
  - on with a match gives `forge.GHE_NOT_SHIPPED_LINE`;
  - off gives the parked line;
  - a `github.com` repository with GHE on gives None.
- `test_run_dry_run_is_refused_on_ghe`: the CLI (`flow.py` `run feature --module demo --dry-run`, as `test_pipeline.py:862`'s neighbours drive it) exits 2 and prints `GHE_NOT_SHIPPED_LINE` on stderr. No run directory is created.
- `test_a_bad_ghe_switch_does_not_break_config_load`: a user file `github_enterprise: {enabled: "yes"}` makes `load_config(...)` return. `validate` then has an error at `github_enterprise.enabled`.
- `test_init.py::test_init_parks_a_ghe_origin_while_off`: mirror the existing Azure parked case. `init` prints `PARKED_LINE["github_enterprise"]` and writes no `.agentflow/`.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_run_ghe.py agentflow/tests/test_init.py --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement** to C3.
- `ghe_connection_for` returns None unless `"github_enterprise" in needs(cfg.hosts)` and `cfg.hosts.forge == "github_enterprise"`. It then parses `_origin_url(repo)` with `enterprise_hosts()` and calls `match_ghe(conns, remote.hostname, remote.owner)`.
- `parked` passes `ghe_connection_for(repo, cfg)` as the fourth `verdict` argument.

- [ ] **Step 4: Run** the same command plus `agentflow/tests/test_integrations_run.py agentflow/tests/test_pipeline.py agentflow/tests/test_switches.py agentflow/tests/test_repo_context.py`. Expected: PASS.

---

### Task 5: The `no_connection` hold (C4)

**Depends on:** Task 4

**Files:**
- Modify: `agentflow/host_lane.py:34-61`
- Modify: `agentflow/state.py:357-360` (`_on_run_held` copies `cause` when present)
- Test: `agentflow/tests/test_host_lane.py` (new cases)

**Interfaces:**
- Consumes: `integrations_run.ghe_connection_for(Path(run.repo), self.cfg)`, `NO_GHE_CONNECTION_LINE`.
- Produces: `run_held {key, reason: "host_disabled", host: "github_enterprise", cause: "no_connection", until}`; `state["hold"]["cause"]`.

- [ ] **Step 1: Write the failing tests** (use `FakeRun` and `sequence`; `ON3 = Switches(True, True, True)`; monkeypatch `integrations_run.ghe_connection_for` to answer from a list):
- `test_a_ghe_run_is_held_without_a_connection`: the run is `FakeRun({"forge": "github_enterprise", "tracker": "github_enterprise"})`, the switches are `ON3`, and connections answer `None, None, CONN`.
  - The result is True, and `run.kinds() == ["run_held", "run_hold_ended"]`.
  - The held fields minus `until` are `{"key": "build/host", "reason": "host_disabled", "host": "github_enterprise", "cause": "no_connection"}`.
  - `notes == [f"build/host is held: {NO_GHE_CONNECTION_LINE}; it carries on by itself."]`.
- `test_a_ghe_switch_off_hold_has_no_cause`: with `Switches(True, True, False)` then `ON3` and a connection, the `run_held` keys are exactly `{"key", "reason", "host", "until"}`.
- `test_cause_changes_keep_one_hold` (Review Focus 5): the switch is on with no connection, then off, then on with a connection. There is one `run_held`, one `run_hold_ended`, and the result is True.
- `test_a_connection_lookup_error_fails_open`: `ghe_connection_for` raises `LayerError`. The result is True and no events are emitted.
- `test_the_reducer_keeps_the_cause`: extend `test_the_reducer_keeps_the_host_of_a_hold` (`:253`). With `cause` present, `state["hold"]["cause"] == "no_connection"`; with it absent, there is no `cause` key.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_host_lane.py --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement.**
- After `off is None`, if `"github_enterprise" in wanted` and `ghe_connection_for(...)` is None, the run is held with cause `no_connection`.
- The first emitted `run_held` stands for the whole wait, and the loop ends only when no needed switch is off and, for GHE, a connection matches.
- A switch-off `run_held` stays byte-identical (no `cause` key).

- [ ] **Step 4: Run** the same command. Expected: PASS.

---

### Task 6: `validate` rules (C8)

**Depends on:** Task 1, Task 3, Task 4

**Files:**
- Create: `agentflow/config_validate_ghe.py` (`class _GheChecks` with `ghe(self) -> None` and small private helpers)
- Modify: `agentflow/config_validate.py:13` (`_Validator(_StepChecks, _LaneChecks, _HostChecks, _GheChecks)`)
- Modify: `agentflow/config_validate_hosts.py`:
  - `:458` keeps calling `personal_in_pack` for the Azure and GitHub keys only;
  - `:464` becomes `BOTH_OFF` when all three switches are off;
  - `:476` is followed by `self.ghe()`;
  - in `connection_for_repo` (`:653-669`), a `NO_GHE_CONNECTION_LINE` park errors at `"github_enterprise.connections"`, and `PARKED_LINE["github_enterprise"]` keeps the `f"{parked.host}.enabled"` path.
- Modify: `agentflow/config_validate_lanes.py:131-132, 573-577` (`GHE_VULN_LANE`, `GHE_VULN_SYNC`, `GHE_VULN_REVIEW` when `cfg.hosts.forge == "github_enterprise"`)
- Test: create `agentflow/tests/test_validate_ghe.py`

**Interfaces:**
- Consumes: `parse_ghe_connections`, `PAIR_*` texts via `resolve_hosts`' `ValueError`, `layers.origin_of`, `layers.load_user_settings`.
- `ghe()` does, in order:
  1. A pack or starter that sets `github_enterprise.enabled` or `.connections` gets an error at that path: `"is a personal setting a pack may never hold; put it in Your settings (your user config)"`.
  2. The user file's `parse_ghe_connections` errors are reported as errors, switch on or off.
  3. With the switch on and the raw list empty or absent, an error at `github_enterprise.connections` with C8's "needs at least one connection" text.
  4. With the switch on, a `keychain` connection when `security` or `secret-tool` is not on `PATH` gets an error at `[i].token`, the way `keychain_tool` (`config_validate_hosts.py:671`) does it.
  5. For the D14 pair: when both raw keys are known values and `integrations_run.resolve(self.repo, forge_key, tracker_key)` raises `ValueError`, report `str(exc)` at `tracker.kind`. A `LayerError` there is already reported elsewhere.
- No step reads a token or imports `ghe_auth`.

- [ ] **Step 1: Write the failing tests** (`flow_repo`; the user file is written directly). Each asserts `(level, path, message)`:
- `test_on_with_no_connection`: the error at `github_enterprise.connections` with C8's text.
- `test_missing_keys_and_bad_values`: a missing hostname, organization or token, a `github.com` hostname, and a duplicate pair are each errors with Task 1's paths and texts.
- `test_token_shaped_value_is_an_error_without_the_value`: `token: "ghp_" + "a"*36` gives the "looks like a token" error. The value is in no issue message.
- `test_a_complete_connection_is_clean`: GHE on with `{hostname: github.contoso.com, organization: fabrikam, token: env:GHE_PAT}` on a `github.com` repository. No issue has a path starting with `github_enterprise`, and the warning count equals the same pack's count with GHE off.
- `test_off_checks_shape_only`: GHE off with a malformed entry is still an error. GHE off with an empty list is not. `"agentflow.ghe_auth" not in sys.modules`.
- `test_pack_may_not_hold_ghe_keys`: a pack with `github_enterprise: {enabled: true}` gets an error at `github_enterprise.enabled` (an error, not a warning).
- `test_all_three_off`: `BOTH_OFF` is an error. With GitHub and Azure off and GHE on (with a connection), there is no `BOTH_OFF`.
- `test_pairs`:
  - a pack `tracker.kind: github_enterprise` on a `github.com` origin errors at `tracker.kind` with `PAIR_NEEDS_GHE_FORGE`;
  - `forge.host: github_enterprise` with `tracker.kind: github` errors with `PAIR_GHE_FORGE_TRACKER`;
  - `forge.host: github_enterprise` with `tracker.kind: azure_boards` has no pair error.
- `test_vuln_on_a_ghe_forge`: a pack with `forge.host: github_enterprise` and `vuln` in `lanes` gets `GHE_VULN_LANE` at `lanes`. With `vuln.sync: true` it gets `GHE_VULN_SYNC`, and with `vuln.dependency_review: true` it gets `GHE_VULN_REVIEW`.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_validate_ghe.py --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement** as listed under Interfaces. `config_validate_hosts.py` grows by less than 15 lines.

- [ ] **Step 4: Run** the same command plus `agentflow/tests/test_switches.py agentflow/tests/test_config.py agentflow/tests/test_invariants.py`, then `bin/agentflow validate` (it must print `0 warnings`). Expected: PASS.

---

### Task 7: Your settings fields, the save checks, and playbook §14

**Depends on:** Task 1, Task 3

> **Decided (plan question q1, answer A).** E4 owns the GHE panel and the test-before-save rule (C11). The existing `records` renderer (`user_settings.js:264`) draws only the Azure panel. So in E1 both GHE fields are sent with `"hidden": true` and the page does not draw them. A user save that sets `github_enterprise.enabled` to `true` is refused with `"Add a connection and pass Test connection first"`; E4 replaces that refusal with C11's log-line condition. Until then, a user turns GHE on by editing the user file, which `validate` checks.

**Files:**
- Modify: `agentflow/config_edit.py`:
  - `:1182-1187`: two Integrations rows, `(("github_enterprise", "enabled"), "GitHub Enterprise", {"kind": "bool"})` and `(("github_enterprise", "connections"), "GitHub Enterprise connections", {"kind": "records", "fields": ["hostname", "organization", "token", "git_auth"], "max": integrations.MAX_CONNECTIONS})`;
  - `_user_catalog` (`:1194`) adds `"hidden": True` to a field whose key is in a new `_HIDDEN_UNTIL_PANEL` frozenset (these two keys);
  - `:1410`: `_GHE_CONNECTIONS_KEY` values go through `_refuse_bad_ghe_connections`, which raises `Refused` with the first `parse_ghe_connections` error as `f"{where} {message}"`;
  - `:1441`: `_SWITCH_KEYS` gains `("github_enterprise", "enabled")`;
  - the enable refusal sits before `_apply_changes`.
- Modify: `agentflow/dashboard_ui/settings.js`. `fieldRow` (`:450`) draws nothing for `field.hidden`, and its callers skip that empty result.
- Modify: `docs/agentflow-playbook.md` §14. Add lines for `github_enterprise.enabled` and `github_enterprise.connections` after `azure_devops.connections` (`:883`), in the style of that line: default, user file only, a pack that sets it is a `validate` **error`, not on the Settings page until the GHE panel ships, and the token sources. Add `github_enterprise` to the `forge.host` (`:884`) and `tracker.kind` (`:885`) lines, with D14's pair rule.
- Test: `agentflow/tests/test_config_edit.py`, `agentflow/tests/test_dashboard_js.py`

- [ ] **Step 1: Write the failing tests.**
- `test_ghe_keys_are_hidden_user_fields`: both keys are in `USER_FIELD_KEYS`, and their catalog fields have `hidden is True`.
- `test_ghe_connections_save_refuses_a_bad_entry`: `propose_user` with `[{"hostname": "github.com", "organization": "f", "token": "keychain"}]` raises `Refused` with `"github_enterprise.connections[0].hostname names GitHub itself; use the GitHub integration"`. A token-shaped organization is refused, and the value is not in the message.
- `test_ghe_connections_save_accepts_a_complete_entry`: a complete entry gives a `Proposal` whose `new_text` holds the hostname.
- `test_turning_ghe_on_from_the_page_is_refused`: the change `["github_enterprise", "enabled"] = True` raises `Refused("Add a connection and pass Test connection first")`, and the user file is unchanged.
- `test_ghe_counts_for_both_off`: the user file (written by hand) has GitHub off, Azure off and GHE on. Setting `github_enterprise.enabled` to `False` raises `Refused(BOTH_OFF)`. Setting `azure_devops.enabled` to `False` there is accepted.
- `test_dashboard_js.py::test_hidden_user_fields_are_not_drawn`: an Integrations section with a hidden bool field and a hidden records field draws neither row, and still draws the visible `github.enabled` row.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard_js.py -k "ghe or hidden" --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement** as listed under Files.

- [ ] **Step 4: Run** `agentflow/tests/test_config_edit.py agentflow/tests/test_dashboard_js.py agentflow/tests/test_invariants.py agentflow/tests/test_switches.py`. `test_invariants` checks the §14 lines and the fields. Expected: PASS.

---

### Task 8: `ghe_auth.py`, the GHE token sources (C6)

**Depends on:** Task 1

**Files:**
- Create: `agentflow/ghe_auth.py`
- Test: create `agentflow/tests/test_ghe_auth.py`

**Interfaces:**
- Consumes: `integrations.GheConnection`, `forge.HostError`, `pack.user_state_root()`, `safeio`'s regular-file read (as `github_auth._read_file` uses it), `layers.user_config_path()` for the cache key's mtime.
- Produces, with C6's names and constants verbatim:
  - constants: `KEYCHAIN_SERVICE`, `TOOL_TIMEOUT_S`, `FILE_MAX_BYTES`, `TOKEN`, `SOURCE`, `SOURCE_NAMES`, `GH_TOKEN_VARIABLES`;
  - `GhEnterpriseAuthError(kind, fix, message)` with `kind` in `missing|empty|malformed|refused_file|no_tool|tool_failed`;
  - `account(conn) -> str`, `token_file(conn) -> Path`, `source_name(source) -> str`, `source_label(source) -> str`;
  - `token(conn) -> str`, `drop_cached(conn) -> None`, `token_variable(hostname) -> str`;
  - `gh_env(conn, token, parent: Mapping[str, str]) -> dict[str, str]`;
  - private `_platform()` and `_tool_name()`, so the tests can choose the platform.
- `store` and `forget` are E4's and are not built here.

- [ ] **Step 1: Write the failing tests** (`SERVER` and `DOTCOM = GheConnection(0, "contoso.ghe.com", "fabrikam", ...)`; the sentinel is `"SENTINELghe0123456789"`):
- `test_token_variable`: `contoso.ghe.com` gives `GH_TOKEN`; `github.contoso.com` and `ghe.com.evil.test` give `GH_ENTERPRISE_TOKEN`.
- `test_gh_env`:
  - `parent = {"GH_TOKEN": "a", "GITHUB_TOKEN": "b", "GH_ENTERPRISE_TOKEN": "c", "GITHUB_ENTERPRISE_TOKEN": "d", "GH_HOST": "github.com", "PATH": "/bin"}`;
  - `gh_env(SERVER_env, SENTINEL, parent) == {"PATH": "/bin", "GH_HOST": "github.contoso.com", "GH_ENTERPRISE_TOKEN": SENTINEL}`;
  - for `DOTCOM` the only token variable is `GH_TOKEN`;
  - `parent` and `os.environ` are unchanged.
- `test_names_and_labels`:
  - `account(SERVER) == "github.contoso.com/fabrikam"`;
  - `token_file(SERVER) == pack.user_state_root() / "secrets" / "ghe-github.contoso.com-fabrikam.token"`;
  - `source_name("env:X") == "env"`;
  - `source_label` gives `"the keychain (agentflow-ghe)"`, `"the token file ghe-github.contoso.com-fabrikam.token"` and `"the environment variable X"`. Since `source_label` takes only `source`, the file label is built in the error path from `token_file(conn).name`.
- `test_env_source`:
  - a set variable gives its value, and one trailing `"\n"` is dropped;
  - unset raises kind `missing`, with `str(err) == "GitHub Enterprise token for github.contoso.com/fabrikam (the environment variable MY_PAT): " + reason + "."`, and `err.fix` names `MY_PAT`;
  - `""` raises `empty`; `"bad token!"` raises `malformed`.
- `test_file_source`:
  - a 0600 regular file gives its value;
  - 0644, a symlink and more than 4096 bytes raise `refused_file`;
  - an absent file raises `missing`.
- `test_keychain_argv` (monkeypatch `subprocess.run`, record argv, env and input):
  - on macOS the argv is `["security", "find-generic-password", "-s", "agentflow-ghe", "-a", "github.contoso.com/fabrikam", "-w"]`;
  - on Linux it is `["secret-tool", "lookup", "service", "agentflow-ghe", "host", "github.contoso.com", "org", "fabrikam"]`;
  - the env holds only `PATH`, `HOME` and the bus variables;
  - exit 44 on macOS raises `missing`, no tool raises `no_tool`, and a timeout raises `tool_failed`.
- `test_cache`:
  - a found token is read once;
  - touching the user file (`mtime_ns`) reads it again;
  - a missing token is not cached;
  - `drop_cached` forces a new read and never raises.
- `test_no_value_in_errors`: for every failure kind with the sentinel in the source, the sentinel is not in `str(err)` or `err.fix`.
- `test_never_imported_with_ghe_off`: runs in a subprocess. Import `agentflow.flow`, call `run_env.floor_names(os.environ)`, and call `integrations_run.parked` on a GHE-off pair. Afterwards `"agentflow.ghe_auth" not in sys.modules`.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_auth.py --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement.** Copy `github_auth.py`'s `_keychain_get`, `_read_file`, `_checked`, `_decoded`, `_REASONS` and `_fix` shapes (`:42-254`), keyed by connection. Rules:
  - the cache is a dict under a `threading.Lock`, keyed by `(hostname, organization, conn.token, user file mtime_ns)`;
  - each `fix` is one line naming the source and `account(conn)`;
  - nothing writes `os.environ`, and nothing runs `gh`.

- [ ] **Step 4: Run** the same command plus `agentflow/tests/test_host_seams.py agentflow/tests/test_invariants.py`. Expected: PASS. `ghe_auth.py` is reached from `flow.py` through `doctor.py` once Task 9 lands. Until then, if `test_invariants` complains, add the lazy import in Task 9 first.

---

### Task 9: Doctor `ghe` rows (C9) with pure `ghe_checks.py`, and the fake `gh`

**Depends on:** Task 4, Task 8

**Files:**
- Create: `agentflow/ghe_checks.py`
- Modify: `agentflow/doctor.py`:
  - `:281` `_HOST_NAMES` gains `"github_enterprise": "GitHub Enterprise"`;
  - new rows after `_github_git_auth_row` (`:424`);
  - in `run_checks` (`:1119`), `if "github_enterprise" in integrations.needs(cfg.hosts): checks.extend(_ghe_checks(cfg, repo, on))`.
- Modify: `agentflow/tests/bin/gh`:
  - `$FAKE_GH_ENV_LOG`: every call appends `{"argv": args, "GH_HOST": os.environ.get("GH_HOST", ""), "tokens": sorted(names of the four token variables that are set)}`, never a value;
  - when `args[:2] == ["api", "--hostname"]`, the call is answered by path:
    - `/user` prints `{"login": "dev"}`; with `--include`, a header block first: `HTTP/2.0 200 OK`, `X-Oauth-Scopes: $FAKE_GH_SCOPES` when that is set, then a blank line;
    - `orgs/<o>` and `users/<o>` print `{"login": "<o>"}`;
    - `meta` prints `{"installed_version": "${FAKE_GH_GHE_VERSION:-3.15.0}"}`;
    - `repos/...` prints `{}`;
    - `$FAKE_GH_GHE_FAIL` (a space-separated list of paths) makes a listed path print `gh: Bad credentials (HTTP 401)` on stderr and exit 1.
  - Update the docstring.
- Test: create `agentflow/tests/test_doctor_ghe.py`

**Interfaces:**
- Consumes: `integrations_run.ghe_connection_for`, `ghe_auth.token/gh_env/drop_cached/source_label`, `doctor.run_bounded`, `doctor._scrubbed`, `gitops.commit_at`, `gitops.verified_tree_paths`.
- `ghe_checks` (pure; imports only stdlib):
  - `SERVER_FLOOR = (3, 14)`;
  - `oauth_scopes(head: str) -> list[str] | None` parses the `X-OAuth-Scopes:` header case-insensitively from the text before the first blank line. It returns None when the header is absent (a fine-grained token).
  - `missing_scopes(scopes: Sequence[str], needs_workflow: bool) -> list[str]` checks, in order, `repo` and then `workflow`.
  - `version_below(installed: object, floor: tuple[int, int] = SERVER_FLOOR) -> bool | None`: None unless `^\d+\.\d+(\.\d+)?$`.
  - `refusal_kind(output: str) -> str` returns `"tls"` for `x509` or `certificate`, `"auth"` for `HTTP 401` or `Bad credentials`, `"not_found"` for `HTTP 404`, else `"other"`.
  - `has_workflows(paths: Iterable[str]) -> bool` checks for any path under `.github/workflows/`.
- `doctor` (C9 signatures):
  - `ghe_valid_row(conn, token) -> Check`;
  - `ghe_org_row(conn, token) -> Check`;
  - `ghe_scope_rows(conn, token, repo: Path | None) -> list[Check]`;
  - `ghe_version_row(conn, token) -> Check | None`;
  - private `_ghe_gh(conn, token, args: list[str], cwd: Path) -> tuple[int | None, str]`, which runs `run_bounded(["gh", "api", "--hostname", conn.hostname, *args], cwd, ghe_auth.gh_env(conn, token, os.environ))` and returns output scrubbed of the token;
  - private `_ghe_checks(cfg, repo, on: Switches) -> list[Check]`.
- `gh` argv, exactly:
  - valid: `/user`;
  - scopes: `--include /user`;
  - organization: `orgs/<org>`, falling back to `users/<org>`;
  - fine-grained probes: `repos/<owner>/<name>`, `repos/<owner>/<name>/pulls?per_page=1`, `repos/<owner>/<name>/issues?per_page=1` (`owner`/`name` from `origin` parsed with `enterprise_hosts()`);
  - version: `meta`.
- Workflow need: `sha = gitops.commit_at(repo, "origin/HEAD") or gitops.commit_at(repo, "HEAD")`, then `has_workflows(gitops.verified_tree_paths(repo, sha) or [])`. This reads git only, never the working tree.
- Rows and fixes (each failure has exactly one fix line):
  - `ghe connection`, off: fail, detail `PARKED_LINE["github_enterprise"]`, fix `"set github_enterprise.enabled: true in your user config"`. This ends the list and does not import `ghe_auth`.
  - `ghe connection`, no match: fail, `NO_GHE_CONNECTION_LINE`, fix `"add a connection for this host and owner under github_enterprise.connections in your user config"`. This ends the list.
  - `ghe connection`, matched: ok, `f"{hostname}/{organization} (github_enterprise.connections[{index}])"`.
  - `ghe token`: fail with `str(err)` and `err.fix`, which ends the list; or ok, `f"from {source_label}"`.
  - `ghe token valid`, fail with `drop_cached`, which ends the list:
    - `tls`: `"the host's TLS certificate is not trusted"` / `"add the host's CA certificate to the system trust store; agentflow has no switch to skip verification"`;
    - `auth`: `"the host refused the token (expired, revoked or made for another host)"` / `f"make a new token on {hostname} and store it again"`;
    - otherwise the scrubbed last line / `"check the network and the hostname, then run doctor again"`.
  - `ghe organization`: fail `f"the token cannot see {org} on {hostname}"` / `"give the token access to that organization or user, or correct the connection's organization"`.
  - `ghe scopes`:
    - classic: fail `f"missing the {scope} scope"` / `"make a classic token with the repo scope (and workflow, for a repository with .github/workflows) and store it again"`;
    - fine-grained: a failed probe gives `f"the token cannot read the repository's {what}"` (`what` is `contents`, `pull requests` or `issues`) / `"give the fine-grained token read and write access to contents, pull requests, issues and checks"`;
    - with `repo` None: warn `"checked per repository by doctor"`.
  - `ghe version`: absent for `*.ghe.com`; warn below 3.14, `f"GitHub Enterprise Server {v} is below 3.14"` / `"ask your administrator to upgrade; runs still start"`; warn when unreadable.

- [ ] **Step 1: Write the failing tests.** Fake `gh` is first on `PATH`, as `test_doctor.py` arranges. The user file holds `{hostname: github.contoso.com, organization: fabrikam, token: env:GHE_PAT}`, and `GHE_PAT` is the sentinel.
- `test_ghe_checks_tables`: parametrized rows for `oauth_scopes` (`"X-OAuth-Scopes: repo, workflow"` gives `["repo", "workflow"]`; no header gives None), `missing_scopes`, `version_below` (`"3.13.9"` is True, `"3.14.0"` is False, `"x"` is None), `refusal_kind` and `has_workflows`.
- `test_ghe_off_one_row`: the `ghe*` rows are exactly `[("ghe connection", "fail", PARKED_LINE["github_enterprise"])]`, and `ghe_auth` is not imported (checked in a subprocess).
- `test_no_connection_ends_the_list`, `test_missing_token_ends_the_list`.
- `test_all_green_on_a_server`:
  - with `FAKE_GH_SCOPES="repo, workflow"`, the names are `["ghe connection", "ghe token", "ghe token valid", "ghe organization", "ghe scopes", "ghe version"]`, all `ok`;
  - every `FAKE_GH_ENV_LOG` entry has `GH_HOST == "github.contoso.com"` and `tokens == ["GH_ENTERPRISE_TOKEN"]`;
  - no logged call lacks `--hostname`.
- `test_ghe_com`: there is no `ghe version` row, and `tokens == ["GH_TOKEN"]`.
- `test_rejected_token_ends_the_list_and_drops_the_cache`: `FAKE_GH_GHE_FAIL="/user"` makes `ghe token valid` fail with the `auth` texts, and a spy sees `drop_cached` called once.
- `test_org_falls_back_to_users`: `FAKE_GH_GHE_FAIL="orgs/fabrikam"` leaves `ghe organization` ok.
- `test_old_server_warns`: `FAKE_GH_GHE_VERSION=3.13.2` gives a warn.
- `test_missing_repo_scope`: `FAKE_GH_SCOPES="read:org"` gives `ghe scopes` fail, `"missing the repo scope"`.
- `test_sentinel_never_shown`: the sentinel is in no `Check` field, no `FAKE_GH_LOG` or `FAKE_GH_ENV_LOG` line, and not in `render(checks)`.
- `test_a_github_repo_gets_no_ghe_rows`: with GHE on, a `github.com` repository has no `ghe*` rows.

- [ ] **Step 2: Run and see them fail**
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_ghe.py --import-mode=prepend -q`. Expected: FAIL.

- [ ] **Step 3: Implement** as listed under Interfaces. `import ghe_auth` happens inside `_ghe_checks` and the row functions, after the switch check. `ghe_checks` is imported at the top of `doctor.py`.

- [ ] **Step 4: Run** the same command plus `agentflow/tests/test_doctor.py agentflow/tests/test_host_seams.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py`. Expected: PASS. `doctor.py` is already in the seam's `ALLOWED`, so no seam rule changes.

---

### Task 10: Version, changelog, final gates

**Depends on:** Task 1, Task 2, Task 3, Task 4, Task 5, Task 6, Task 7, Task 8, Task 9

**Files:**
- Modify: `pyproject.toml:7` and `agentflow/pack.py:27` → `3.78`, or past `main`'s version if `main` moved.
- Modify: `CHANGELOG.md`:
  - under `## [Unreleased]` → `Added`: "GitHub Enterprise switch (`github_enterprise.enabled`, user file, default off), `github_enterprise.connections`, `validate` rules, the `run_env` token floor, parking, and doctor `ghe` rows. GHE runs are refused until the forge slice ships.";
  - then rename it to `## [3.78] - <date>` with a fresh empty `## [Unreleased]` above it.

- [ ] **Step 1:** Make the bump and the changelog entry.
- [ ] **Step 2:** Run `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`. Expected: PASS.
- [ ] **Step 3:** Run `uvx ruff@0.17.4 check .` (expect `All checks passed!`) and `bin/agentflow validate` (expect `0 warnings`). Confirm that `git diff --stat agentflow/tests/fixtures/explain/` is empty.
