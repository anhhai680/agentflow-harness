# Issue 279 (GitLab L1): the two switches, connections, tokens, API client and doctor rows — Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A developer can switch on GitLab, add a connection and a token, and check them with `validate` and `doctor`, while every GitLab repository is refused before any host call.

**Architecture:** Pure rules decide what a repository is and which connection serves it (`forge.py`, `integrations.py`, `integrations_gitlab.py`). `integrations_run.py` reads the user file and `origin` for them. Two actors, reached only from `doctor_gitlab.py`, read a token (`gitlab_auth.py`) and call GitLab (`gitlab_http.py`). "Off" is always decided before either is imported.

**Tech Stack:** Python 3.12, stdlib + `pyyaml`, pytest via `uv`, ruff 0.17.4.

**Spec:** `docs/specs/agentflow-issue-279.md`. Contracts C1–C10 are the interface to build, and the texts in C4 and C6 are copied exactly. Each task names the sections it implements; read those first.

**Security:** this work reads tokens, sends them to a host and edits `layers.py`. Build and review it with `security-and-hardening`, and review it with the `security-auditor` agent.

## Global Constraints

- Decide "off" before importing `gitlab_auth` or `gitlab_http`. Import both inside functions of `doctor_gitlab.py` only.
- GitHub, GitHub Enterprise and Azure behaviour stays as it is. Every new parameter and field comes last and has a default.
- A token is never in argv, a message, a `repr`, an event or a file other than its own. Never raise inside an `except`: note the fault and raise after the block, so nothing is chained.
- Never follow a redirect, turn certificate checks off, fall back from one token source to another, write to GitLab, or add `glab` or a dependency.
- `integrations.py` imports only `forge.HostError` from the engine, not even another module for a type. `integrations_gitlab.py` imports only `integrations`. `forge.py` and `tracker.py` import `integrations` only inside `for_repo`.
- No `.py` or `.js` file over 1,000 lines may grow, and none may cross 1,000; CI checks **tests too**. Over the limit: `config.py`, `config_edit.py`, `pipeline.py`, `doctor.py`, `dashboard.py`, `test_config.py`, `test_config_edit.py`, `test_dashboard.py`, `test_dashboard_js.py`, `test_doctor.py`, `test_init.py`. Near it: `test_layers.py` (977). Change lines there in place. Check with `git diff --numstat 54e18775`.
- Never edit `.agentflow/**`, `.claude/**`, `agentflow/tests/fixtures/explain/**` or `agentflow/tests/fixtures/invariants/**`. No new `# noqa`, `# type: ignore` or `# pragma: no cover`.
- Test tokens are obviously fake and have no real token prefix, except in the test that a prefix is refused; build those as `"glpat-" + "x" * 20`.
- Never run the full suite. Never commit: the runner does. Each task ends with its tests, `uvx ruff@0.17.4 check .` (`All checks passed!`) and the `portability` gate:
  `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q`
- That gate fails for a module nothing imports, so each new module lands with its first importer. This sets the order of Tasks 4 and 7–9.
- Line numbers are those of `54e18775`.

## Review Focus

1. **A `gitlab.com` repository while the user file is broken** (`github.enabled: "yes"`). Today a load that can't read the user file falls back to GitHub-only, so `sync-prs` could reach `gh`. It must stay a GitLab repository. (Task 6)
2. **The same project written differently in `origin`:** upper case, a trailing slash, no `.git`, `ssh` with a port. Each finds the same connection. (Task 6)
3. **A group whose name is a number** (`path: 2024`, which YAML reads as an integer), or `connections` written as a mapping. A clear error, never a crash or a silent miss. (Task 4)
4. **A token file made by hand** with CRLF, a second line or spaces around the token. Refused as `malformed`, with a fix that names the file. (Task 8)
5. **A 200 reply with an unexpected shape:** a list, `scopes: null`, `permissions: null`, `expires_at: "soon"`, `access_level: true`. A row warns or fails; `doctor` never crashes. (Tasks 9 and 10)

## File Structure

**New modules** (`agentflow/`):

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `integrations_gitlab.py` (pure) | Which connections are valid, and which one serves a project | C3 | `config_validate_gitlab.py`, `integrations_run.py`, and `gitlab_auth.py`, `gitlab_http.py`, `doctor_gitlab.py` for the type |
| `config_validate_gitlab.py` | The GitLab checks of `validate`; reads no token | `_GitLabChecks.gitlab()` | `config_validate.py` |
| `doctor_integrations.py` | The `integrations` row, moved out of `doctor.py` | `integrations_check(cfg, repo) -> Check` | `doctor.run_checks`, inside the function |
| `doctor_gitlab.py` | The six GitLab rows | C10 | `doctor.run_checks`, only for a GitLab repository |
| `gitlab_auth.py` (actor) | Reads a connection's token from the one source it names | C5 | `doctor_gitlab.py` only |
| `gitlab_http.py` (actor) | One read-only GitLab call, its paging and its error kinds | C6 | `doctor_gitlab.py` only |

**Changed modules:**

| File | Change |
|---|---|
| `forge.py` | the two kinds, `gitlab_hosts`, the GitLab branch of `for_repo` |
| `integrations.py` | names, switches, texts, pair rule, `needs`, `verdict`, `hub_on` |
| `integrations_run.py` | five switches, `gitlab_hosts`, `gitlab_connection_for`, `start_line`, `resolve`, `parked` |
| `layers.py`, `defaults/config.yaml` | both settings blocks |
| `config.py` | line 24, `_loaded_switches`, `_loaded_hosts`; existing lines only |
| `config_edit.py`, `config_edit_user.py` | protected keys and switch keys; the two connection checks (:1447–:1462) move to `config_edit_user.connection_problem` and pay for them |
| `config_validate.py`, `config_validate_hosts.py` | the new mixin, all five switches off, where a parked line is reported |
| `run_env.py` | the token floor |
| `host_http.py`, `ado_http.py` | the `tls` kind, mapped back to `network` for Azure |
| `pipeline.py` | `start_refusal` asks `start_line`; existing lines only |
| `doctor.py` | loses `_integrations_check` (:286–:294), which pays for the two new calls |
| `tracker.py`, `repo_context.py`, `dashboard_ui/repos.js` | the GitLab branch of `for_repo`; two labels in each table |

**New tests** (`agentflow/tests/`): `fake_gitlab.py`, `test_integrations_gitlab.py`, `test_gitlab_auth.py`, `test_gitlab_http.py`, `test_validate_gitlab.py`, `test_doctor_gitlab.py` (spec §9), and `test_integrations_run_gitlab.py` for parking and refusing, beside `test_integrations_run_ghe.py`, because the larger files can't take more tests.

Two small helpers are internal, not contracts: `integrations.GITLAB_KINDS` and `config_edit_user.connection_problem`.

---

### Task 1: Recognise GitLab remotes

**Depends on:** none
**Parallel group:** A

Spec: C2, Design §2 (first three bullets).

**Files:**
- Modify: `agentflow/forge.py:311-394`
- Test: `agentflow/tests/test_forge.py`

**Interfaces:**
- Produces: `forge.GITLAB = "gitlab"`, `forge.GITLAB_ENTERPRISE = "gitlab_enterprise"`, `Remote.parse(url, enterprise_hosts=frozenset(), gitlab_hosts=frozenset())`, `host_of(url, enterprise_hosts=frozenset(), gitlab_hosts=frozenset())`. For a GitLab remote `owner` holds every segment but the last, joined with `/`.

- [x] **Step 1: Write the failing tests**

```python
GL = frozenset({"gitlab.contoso.com"})

@pytest.mark.parametrize("url, kind, hostname, owner, name", [
    ("https://gitlab.com/fabrikam/api.git", "gitlab", "gitlab.com", "fabrikam", "api"),
    ("https://GitLab.com/Fabrikam/Platform/API/", "gitlab", "gitlab.com", "Fabrikam/Platform", "API"),
    ("git@gitlab.com:fabrikam/platform/api.git", "gitlab", "gitlab.com", "fabrikam/platform", "api"),
    ("ssh://git@gitlab.contoso.com:2222/a/b/c/d.git", "gitlab_enterprise", "gitlab.contoso.com", "a/b/c", "d"),
    ("git@gitlab.contoso.com:a/b.git", "gitlab_enterprise", "gitlab.contoso.com", "a", "b"),
    ("https://user@gitlab.contoso.com/a/b", "gitlab_enterprise", "gitlab.contoso.com", "a", "b"),
])
def test_gitlab_remotes(url, kind, hostname, owner, name):
    got = Remote.parse(url, gitlab_hosts=GL)
    assert (got.host, got.hostname, got.owner, got.name) == (kind, hostname, owner, name)
    assert host_of(url, frozenset(), GL) == kind

@pytest.mark.parametrize("url", [
    "https://gitlab.com.evil.example/a/b", "https://evil-gitlab.com/a/b", "https://sub.gitlab.com/a/b",
    "https://gitlab.com/onlyone", "https://gitlab.com/a/-/b", "https://gitlab.com/a/b/-/tree/main",
    "https://gitlab.com/a/../b", "https://gitlab.com/a//b", "https://gitlab.com/a/%2e%2e/b", "https://gitlab.com/a/b%2Fc",
    "http://gitlab.com/a/b", "https://gitlab.com:8443/a/b", "https://gitlab.com/a/b?x=1", "https://gitlab.com/a/.git",
    "ssh://root@gitlab.com/a/b", "https://gitlab.other.com/a/b",
])
def test_not_a_gitlab_remote(url):
    assert Remote.parse(url, gitlab_hosts=GL) is None

def test_an_overlapping_host_is_github_enterprise():
    assert host_of("https://gitlab.contoso.com/a/b", GL, GL) == "github_enterprise"

def test_gitlab_com_is_never_an_enterprise_host():
    both = frozenset({"gitlab.com"})
    assert host_of("https://gitlab.com/a/b", both, both) == "gitlab"
    assert host_of("https://github.com/a/b", frozenset(), frozenset({"github.com"})) == "github"
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge.py --import-mode=prepend -q`
Expected: FAIL (`unexpected keyword argument 'gitlab_hosts'`)

- [x] **Step 3: Implement**

Add `_gitlab(segments: list[str], kind: str, hostname: str) -> Remote | None`: at least two segments, none equal to `-`, the last without `.git` and not empty. In `parse`, add `gitlab.com` and `gitlab_hosts` to the SCP allow-list and test both after the built-in hosts and `enterprise`, in the `https` and `ssh` branches (`ssh` needs the user `git`). Update the docstrings and the comment on `hostname`.

- [x] **Step 4: Check that no caller changes.** Run `grep -rn "Remote.parse\|host_of(" agentflow --include="*.py"` and confirm that each caller outside `tests/` compares `remote.host` with the kind it wants. If one doesn't, stop and report it.

- [x] **Step 5: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_forge.py agentflow/tests/test_forge_ghe.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: PASS. Then lint and the `portability` gate.

---

### Task 2: A `tls` kind in the shared exchange

**Depends on:** none
**Parallel group:** A

Spec: C7, Design §7 (last paragraph), D17.

**Files:**
- Modify: `agentflow/host_http.py:20-128`, `agentflow/ado_http.py:182`
- Test: `agentflow/tests/test_host_seams.py` (beside `_exchange`, :411), `agentflow/tests/test_ado_http.py`

**Interfaces:**
- Produces: `host_http.exchange` calls `fail` with exactly one of `"refused"` (a followed redirect, and nothing else), `"network"` or `"tls"`.

- [x] **Step 1: Write the failing tests.** In both files, replace `host_http._opener` with a stand-in whose `open` raises the given exception.

```python
UNTRUSTED = ssl.SSLCertVerificationError(1, "certificate verify failed: secret")

@pytest.mark.parametrize("raised, kind", [
    (UNTRUSTED, "tls"),
    (urllib.error.URLError(UNTRUSTED), "tls"),
    (urllib.error.URLError(ssl.SSLError(1, "handshake failure")), "network"),
    (urllib.error.URLError("no route"), "network"),
    (TimeoutError(), "network"),
])
def test_exchange_names_an_untrusted_certificate(monkeypatch, raised, kind):
    # call host_http.exchange with `_fail`, which already asserts that it is called outside any `except`
    assert err.value.kind == kind
    assert err.value.__cause__ is None and err.value.__context__ is None

# test_ado_http.py
@pytest.mark.parametrize("raised", [UNTRUSTED, urllib.error.URLError(UNTRUSTED)])
def test_an_untrusted_certificate_is_still_network(monkeypatch, raised):
    assert (err.value.kind, str(err.value)) == ("network", ado_http.MESSAGES["network"])

def test_the_azure_kinds_have_no_tls():
    assert "tls" not in ado_http.KINDS and "tls" not in ado_http.MESSAGES
```

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_host_seams.py agentflow/tests/test_ado_http.py --import-mode=prepend -q`
Expected: FAIL (`network` instead of `tls`)

- [x] **Step 3: Implement.** In `host_http`, `_untrusted(exc: BaseException) -> bool` is true for an `ssl.SSLCertVerificationError` or an exception whose `reason` is one. The `except` block stores only the kind's name, never the exception. In `ado_http`, `_fail(kind: str) -> AdoError` maps `tls` to `network` and is passed to `exchange` in place of `AdoError`. Update the comment on `Fail` and the docstring of `exchange`.

- [x] **Step 4: Run the command of Step 2.** Expected: PASS, with no existing assertion changed. Then lint and the `portability` gate.

---

### Task 3: The switches and their settings

**Depends on:** none
**Parallel group:** A

Spec: C1, C2 (`Switches`, `UserSettings`, `switch_values`), C4 (`GITLAB_NOT_AVAILABLE`, `PARKED_LINE`), Design §4.

After this task a GitLab repository is still read as GitHub, as today. Task 6 changes that in one step.

**Files:**
- Modify: `agentflow/integrations.py` (`HOSTS`, `Switches`, texts), `agentflow/layers.py:25-34,449-476,598-611`, `agentflow/defaults/config.yaml:159-169`, `agentflow/config.py:24,1667`, `agentflow/integrations_run.py:30-36`, `agentflow/config_edit.py:74-83,1378-1462`, `agentflow/config_edit_user.py`, `docs/agentflow-playbook.md` §14 (after `github_enterprise.connections`)
- Test: `agentflow/tests/test_config_edit_user.py`, `agentflow/tests/test_layers.py:930-977`, `agentflow/tests/test_integrations.py:111`, `agentflow/tests/test_integrations_ghe.py:44`, `agentflow/tests/test_integrations_run.py`, `agentflow/tests/test_config_edit.py:2550,2746` (in place)

**Interfaces:**
- Produces:
  - `integrations.HOSTS = ("github", "azure_devops", "github_enterprise", "gitlab", "gitlab_enterprise")`, `integrations.GITLAB_KINDS = ("gitlab", "gitlab_enterprise")`
  - `Switches.gitlab: bool = False`, `Switches.gitlab_enterprise: bool = False`
  - `integrations.GITLAB_NOT_AVAILABLE: str`, `PARKED_LINE["gitlab"]`, `PARKED_LINE["gitlab_enterprise"]`
  - `UserSettings.gitlab: dict = {}`, `UserSettings.gitlab_enterprise: dict = {}`
  - `layers.switch_values(merged: dict) -> tuple[bool, ...]`, five values in the order of `HOSTS`
  - `config_edit_user.connection_problem(key: tuple[str, ...], value: object) -> str | None`: `"<path> <message>"` of the first problem in an Azure or GitHub Enterprise connections list, else None (also for any other key)

- [x] **Step 1: Write the failing tests**

```python
# test_config_edit_user.py
GITLAB_KEYS = ["gitlab.enabled", "gitlab.connections", "gitlab_enterprise.enabled", "gitlab_enterprise.connections"]

@pytest.mark.parametrize("key", GITLAB_KEYS)
def test_a_gitlab_key_is_protected_and_not_on_the_page(key):
    assert key in config_edit._PROTECTED_KEYS
    assert tuple(key.split(".")) not in config_edit.USER_FIELD_KEYS

@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_github_may_go_off_while_a_gitlab_switch_is_on(host):
    # user file: github on, <host> on, the others off
    _user_propose((["github", "enabled"], False))  # accepted

def test_the_last_switch_stays_on():
    # user file: github on, every other switch false
    with pytest.raises(config_edit.Refused) as caught:
        _user_propose((["github", "enabled"], False))
    assert str(caught.value) == integrations.BOTH_OFF

def test_connection_problem():
    bad = config_edit_user.connection_problem(("azure_devops", "connections"), "x")
    assert bad == "azure_devops.connections must be a list of connections"
    assert config_edit_user.connection_problem(("github_enterprise", "connections"), []) is None
    assert config_edit_user.connection_problem(("workspace", "roots"), "x") is None

# test_layers.py: extend test_switch_values_shape and the defaults test in place
assert layers.switch_values({}) == (True, False, False, False, False)
assert layers.switch_values({"gitlab": {"enabled": True}}) == (True, False, False, True, False)
assert layers.switch_values({"gitlab_enterprise": {"enabled": True}}) == (True, False, False, False, True)
# {"gitlab": ["x"]} is a LayerError at "gitlab"; {"gitlab_enterprise": {"enabled": "yes"}} at "gitlab_enterprise.enabled"
assert got.gitlab == {"enabled": False, "connections": []} == got.gitlab_enterprise

# test_integrations_run.py
def test_the_gitlab_switches_come_from_the_user_file_only(pack_repo_python):
    path = configure(pack_repo_python, gitlab={"enabled": True})
    assert load_config(path).switches == DEFAULT_SWITCHES
    write_user("gitlab:\n  enabled: true\n")
    want = Switches(True, False, False, True, False)
    assert load_config(path).switches == want == integrations_run.switches()

# test_integrations.py
assert PARKED_LINE["gitlab"] == ("This repository uses GitLab (off). Set gitlab.enabled: true in your user config. "
                                 "GitLab runs are not available in this version yet.")
# the same for gitlab_enterprise, and: each line ends with GITLAB_NOT_AVAILABLE
```

In `test_config_edit.py` change lines in place: `:2550` compares with `(False, True, False, False, False)`, and `test_github_token_is_protected` asserts that `github.token` and the four new keys are all protected.

- [x] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config_edit_user.py agentflow/tests/test_config_edit.py agentflow/tests/test_layers.py agentflow/tests/test_integrations.py agentflow/tests/test_integrations_ghe.py agentflow/tests/test_integrations_run.py --import-mode=prepend -q`
Expected: FAIL (missing keys, three values instead of five)

- [x] **Step 3: Implement.** Points the tests don't fix:
  - `config.py`: import `HOSTS` on line 24 and loop over it at :1667. Leave `FORGES`, `TRACKERS` and `_loaded_hosts` for Task 6.
  - `config_edit.py`: build `_SWITCH_KEYS` as `frozenset((host, "enabled") for host in integrations.HOSTS)`. Replace the two `_refuse_bad_…` calls and functions with one `connection_problem` call that raises `Refused`. The file must end shorter than 1636 lines.
  - `defaults/config.yaml`: both blocks with `enabled: false` and `connections: []`, commented like `github_enterprise`.
  - Playbook §14: one line for each of the four keys, in the form of the `github_enterprise` lines: values and default, user file only (a pack that sets it is a `validate` error), what off means, that runs aren't available yet, and "Protected. Not on the Settings page: write it in the user file." The `connections` lines name each field, the limit of 32, the longest-path rule, and that a `gitlab.com` repository is parked unless the pack says `forge.host: github`.

- [x] **Step 4: Run the command of Step 2.** Expected: PASS. Then lint, the `portability` gate, and `git diff --numstat 54e18775` (no file over 1,000 lines grew).

---

### Task 4: Connections: parsing, matching and `validate`

**Depends on:** Task 3
**Parallel group:** B

Spec: C3, Design §1, and Design §5 rows 1–5 and 8 (the pair, the parked line and the vuln checks come in Task 6).

**Files:**
- Create: `agentflow/integrations_gitlab.py`, `agentflow/config_validate_gitlab.py`
- Modify: `agentflow/config_validate.py:16` (add the mixin), `agentflow/config_validate_hosts.py:479,492`
- Test: `agentflow/tests/test_integrations_gitlab.py`, `agentflow/tests/test_validate_gitlab.py`

**Interfaces:**
- Consumes: `integrations.HOSTS`, `GITLAB_KINDS`, `MAX_CONNECTIONS`, `GheConnection`, `parse_ghe_connections`; `UserSettings.gitlab` and `.gitlab_enterprise`; `config_validate_rules._keychain_problem(use: str) -> str`.
- Produces: C3 exactly (`GITLAB_COM`, `GitLabConnection`, `parse_connections`, `match_path`, `shared_hostnames`), and `_GitLabChecks.gitlab(self) -> None`.

- [ ] **Step 1: Write the failing tests for the pure rules**

```python
SHAPED = "looks like a token; store it in the keychain, a file or a variable"
GOOD = {"path": "fabrikam", "token": "keychain"}

def test_parse_both_kinds():
    conns, errors = parse_connections("gitlab", [{"path": "Fabrikam/Platform", "token": "env:GL_PAT"}])
    assert errors == []
    assert conns == [GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam/platform", "env:GL_PAT", "token")]
    conns, _ = parse_connections("gitlab_enterprise", [{"hostname": "GitLab.Contoso.com", "path": "a", "token": "file",
                                                        "git_auth": "credential_manager"}])
    assert (conns[0].hostname, conns[0].git_auth) == ("gitlab.contoso.com", "credential_manager")

@pytest.mark.parametrize("raw", [None, "x", 7, {"path": "a"}])
def test_a_list_problem_is_reported_at_the_list(raw):
    conns, errors = parse_connections("gitlab", raw)
    assert conns == [] and [at for at, _ in errors] == ["gitlab.connections"]

@pytest.mark.parametrize("entry, where", [
    ("x", "[0]"), ({"path": "a"}, "[0].token"), ({"token": "file"}, "[0].path"), (dict(GOOD, path=2024), "[0].path"),
    (dict(GOOD, token="env:lower"), "[0].token"), (dict(GOOD, git_auth="pat"), "[0].git_auth"),
    (dict(GOOD, hostname="gitlab.com"), "[0]"), (dict(GOOD, extra=1), "[0]"), ({**GOOD, 5: "x"}, "[0]"),
])
def test_one_problem_and_where(entry, where):
    conns, errors = parse_connections("gitlab", [entry, {"path": "ok", "token": "file"}])
    assert [at for at, _ in errors] == [f"gitlab.connections{where}"]
    assert [c.index for c in conns] == [1]  # the bad entry keeps its place

@pytest.mark.parametrize("path", ["", "/a", "a/", "a//b", ".", "a/..", "a/-/b", "-a", "a/b.git", "a/b.atom", "a b", "ä",
                                  "a\n", "a%2Fb", "/".join(["a"] * 21), "a" * 513])
def test_bad_paths(path):
    assert parse_connections("gitlab", [dict(GOOD, path=path)])[1][0][0] == "gitlab.connections[0].path"

@pytest.mark.parametrize("path", ["a", "A_b.c-d/_x", "/".join(["a"] * 20), "a" * 512])
def test_good_paths(path):
    assert parse_connections("gitlab", [dict(GOOD, path=path)])[1] == []

@pytest.mark.parametrize("hostname", ["https://gitlab.contoso.com", "gitlab.contoso.com:8443", "u@gitlab.contoso.com",
                                      "gitlab.contoso.com/x", "", "gitlab.contoso.com\n", "a" * 254])
def test_bad_hostnames(hostname):
    _, errors = parse_connections("gitlab_enterprise", [dict(GOOD, hostname=hostname)])
    assert [at for at, _ in errors] == ["gitlab_enterprise.connections[0].hostname"]

@pytest.mark.parametrize("hostname", ["gitlab.com", "GitLab.com", "x.gitlab.com"])
def test_gitlab_com_is_not_an_enterprise_host(hostname):
    _, errors = parse_connections("gitlab_enterprise", [dict(GOOD, hostname=hostname)])
    assert "use the GitLab integration (gitlab.connections) for gitlab.com" in errors[0][1]

PREFIXES = ("glpat-", "gloas-", "gldt-", "glrt-", "glrtr-", "glcbt-", "gljsrt-", "glptt-", "glft-", "glimt-", "glagent-",
            "glwt-", "glsoat-", "glffct-", "glhcat-")

@pytest.mark.parametrize("prefix", PREFIXES)
@pytest.mark.parametrize("field", ["path", "token", "git_auth", "note"])
def test_a_token_in_any_key_is_refused_and_not_repeated(prefix, field):
    secret = prefix + "x" * 20
    _, errors = parse_connections("gitlab", [{**GOOD, field: secret}])
    assert any(message == SHAPED for _, message in errors)
    assert secret not in repr(errors)

def test_unknown_key_names():
    _, errors = parse_connections("gitlab", [{**GOOD, "k" * 60: 1, "glpat-" + "x" * 20: 1}])
    assert "k" * 40 in errors[0][1] and "k" * 41 not in errors[0][1]
    assert "<hidden>" in errors[1][1] and "glpat-" not in repr(errors)

def test_a_repeated_pair_is_an_error_at_the_later_entry():
    conns, errors = parse_connections("gitlab", [GOOD, dict(GOOD, path="FABRIKAM", token="file")])
    assert [at for at, _ in errors] == ["gitlab.connections[1]"] and [c.index for c in conns] == [0]

def test_at_most_32():
    conns, errors = parse_connections("gitlab", [dict(GOOD, path=f"g{i}") for i in range(33)])
    assert len(conns) == 32 and [at for at, _ in errors] == ["gitlab.connections"]

@pytest.mark.parametrize("project, want", [
    ("fabrikam/api", "fabrikam"), ("Fabrikam/Platform/api", "fabrikam/platform"),
    ("fabrikam/platform/one", "fabrikam/platform/one"), ("fabrikam/platform-x/api", "fabrikam"),
    ("fabrikam-labs/api", None), ("other/fabrikam/api", None),
])
def test_match_path(project, want):
    # connections for fabrikam, fabrikam/platform and fabrikam/platform/one, tried in every order (itertools.permutations)
    found = match_path(conns, "GITLAB.com", project)
    assert (found.path if found else None) == want
    assert match_path(conns, "gitlab.contoso.com", project) is None

def test_shared_hostnames():
    # a GheConnection on gitlab.contoso.com; GitLab Enterprise connections on it and on another host: only the first

def test_the_module_is_pure():
    # an AST scan like test_integrations.py:144: of the engine it imports `integrations` only; no os, subprocess, urllib
```

- [ ] **Step 2: Write the failing `validate` tests**, with `user`, `issues` and `at` as in `test_validate_ghe.py`

```python
def test_a_pack_may_not_hold_a_personal_key(flow_repo): ...       # each of the four keys: one error at that key
def test_shapes_are_checked_with_the_switch_off(flow_repo): ...   # a bad path: error at gitlab.connections[0].path
def test_a_number_as_a_path_is_an_error(flow_repo): ...           # path: 2024 in the YAML text: error at ….path
def test_on_with_no_connection(flow_repo): ...
    # gitlab: "GitLab is on, so it needs at least one connection (path, token)."
    # gitlab_enterprise: "GitLab Enterprise is on, so it needs at least one connection (hostname, path, token)."
def test_a_hostname_github_enterprise_also_has(flow_repo): ...    # both switches off: error at gitlab_enterprise.connections[0].hostname
def test_keychain_without_a_tool(flow_repo, monkeypatch): ...
    # token_store.platform_name patched to "win32": error at gitlab.connections[0].token that names `file` and `env:NAME`;
    # with the switch off: none; with token file: none
def test_all_five_off(flow_repo): ...                             # one error at github.enabled with integrations.BOTH_OFF
def test_only_a_gitlab_switch_on_is_not_all_off(flow_repo): ...   # no BOTH_OFF
```

- [ ] **Step 3: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_gitlab.py agentflow/tests/test_validate_gitlab.py --import-mode=prepend -q`
Expected: FAIL (`No module named 'agentflow.integrations_gitlab'`)

- [ ] **Step 4: Implement `integrations_gitlab.py`**, following `integrations.parse_ghe_connections` (:352) with Design §1's rules. Messages are fixed texts and never hold a value. Use `fullmatch`, so a trailing newline never passes. `match_path` is the function in `docs/specs/agentflow-gitlab.md` "Code style".

- [ ] **Step 5: Implement `config_validate_gitlab.py`** like `config_validate_ghe.py`, looping over `GITLAB_KINDS`. The pack message is "is a personal setting a pack may never hold; put it in your user config", because the Settings page has no field for it yet. Call `self.gitlab()` after `self.ghe()`, and make the all-off check at `config_validate_hosts.py:479` count every name in `HOSTS`.

- [ ] **Step 6: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_gitlab.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_validate_ghe.py --import-mode=prepend -q`
Expected: PASS. Then lint and the `portability` gate.

---

### Task 5: No agent or gate inherits a GitLab token

**Depends on:** Task 3
**Parallel group:** B

Spec: Design §6 (last bullet).

**Files:**
- Modify: `agentflow/run_env.py:36,83-103`
- Test: `agentflow/tests/test_run_env.py`

**Interfaces:**
- Consumes: `UserSettings.gitlab`, `UserSettings.gitlab_enterprise`.
- Produces: five more names in `run_env.TOKEN_FLOOR`; `floor_names` also covers the `env:NAME` of both lists.

- [ ] **Step 1: Write the failing tests**

```python
GITLAB_NAMES = ["GITLAB_TOKEN", "GITLAB_ACCESS_TOKEN", "GITLAB_PRIVATE_TOKEN", "GL_TOKEN", "CI_JOB_TOKEN"]

def test_gitlab_token_names_are_always_dropped(main, make):
    # default switches, no user file; `make` with each name set and KEEP=1
    assert run_env.floor_names({**dict.fromkeys(GITLAB_NAMES, "x"), "KEEP": "1"}) == set(GITLAB_NAMES)
    # and run_env.base holds KEEP and none of the five, also with every one of them in defaults.env_inherit

@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_a_gitlab_connections_variable_is_dropped(host):
    # switch off; one entry that is otherwise invalid: {token: env:MY_GL_PAT, path: "bad path"}
    assert run_env.floor_names({"MY_GL_PAT": "x", "KEEP": "1"}) == {"MY_GL_PAT"}

@pytest.mark.parametrize("connections", ["x", [7], [{"token": 7}], [{"token": "env:lower"}], {"token": "env:A"}])
def test_a_malformed_gitlab_list_drops_only_the_floor(connections):
    assert run_env.floor_names({"GITLAB_TOKEN": "x", "KEEP": "1"}) == {"GITLAB_TOKEN"}

def test_a_gitlab_token_named_path_keeps_path():
    # token: env:PATH
    assert run_env.floor_names({"PATH": "x"}) == set()
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_run_env.py --import-mode=prepend -q`
Expected: FAIL (an empty set)

- [ ] **Step 3: Implement.** Turn `_ghe_env_names(settings)` into `_listed_env_names(block: dict) -> frozenset[str]`, which reads one raw `connections` list, and join it over the three blocks in `_load_connection_env_names`.

- [ ] **Step 4: Run the command of Step 2.** Expected: PASS, the GitHub Enterprise cases unchanged. Then lint and the `portability` gate.

---

### Task 6: Park and refuse GitLab repositories

**Depends on:** Task 1, Task 3, Task 4

Spec: C2 (pairs, `needs`, `verdict`), C4, C8, C9, Design §2 (last three bullets), §3, and §5 rows 6, 7 and 9.

This is one task on purpose. As soon as a pair can be GitLab, `verdict`, `hub_on` and both `for_repo`s must refuse it, or a GitLab repository reaches `gh`.

**Files:**
- Modify: `agentflow/integrations.py:43-155`, `agentflow/integrations_run.py:58-131`, `agentflow/forge.py:217`, `agentflow/tracker.py:118`, `agentflow/config.py:1678-1696`, `agentflow/pipeline.py:176-186`, `agentflow/config_validate_hosts.py:660-690`, `agentflow/config_validate_gitlab.py`, `agentflow/repo_context.py:385`, `agentflow/dashboard_ui/repos.js:60`, `agentflow/defaults/config.yaml:170-173` (comments), `docs/agentflow-playbook.md` §14 (`forge.host`, `tracker.kind`)
- Create: `agentflow/tests/test_integrations_run_gitlab.py`
- Test: `agentflow/tests/test_integrations.py`, `agentflow/tests/test_validate_gitlab.py`, and in place, `gitlab` → `bitbucket` as the unknown value: `test_integrations.py:56`, `test_claims_boards.py:244`, `test_ci_evidence.py:18`, `test_config.py:4359`, `test_dashboard_js.py:4138-4139`, `test_integrations_run.py:106,159`, `test_repo_context.py:769`

**Interfaces:**
- Consumes: Task 1's `Remote.parse`, `host_of`, `GITLAB`, `GITLAB_ENTERPRISE`; Task 3's names and texts; Task 4's `parse_connections`, `match_path`.
- Produces: `FORGES` and `TRACKERS` with both kinds; `integrations.GitLabPairError` with `.hosts`; `PAIR_GITLAB`; `NO_GITLAB_CONNECTION_LINE`; `verdict(hosts, switches, connection, ghe_connection=None, gitlab_connection: object | None = None)`; `integrations_run.gitlab_hosts()`, `gitlab_connection_for(repo, cfg)`, `start_line(cfg, repo)`.

- [ ] **Step 1: Write the failing tests for the pure rules** in `test_integrations.py`

```python
G, E = "gitlab", "gitlab_enterprise"

@pytest.mark.parametrize("forge_key, tracker_key, origin, want", [
    ("auto", "auto", G, Hosts(G, G)), ("auto", "auto", E, Hosts(E, E)), (G, "auto", None, Hosts(G, G)),
    (E, E, "github", Hosts(E, E)), ("auto", G, G, Hosts(G, G)), ("github", "auto", G, Hosts("github", "github")),
])
def test_resolve_gitlab(forge_key, tracker_key, origin, want): ...

@pytest.mark.parametrize("forge_key, tracker_key, origin, loads", [
    (G, E, None, G), (E, G, None, E), (G, "github", None, G), ("github", G, None, G), ("auto", G, "github", G),
    ("auto", "github", G, G), ("azure_repos", E, None, E), ("github_enterprise", G, None, G),
    (G, "azure_boards", None, G), (E, "github_enterprise", None, E),
])
def test_a_wrong_gitlab_pair(forge_key, tracker_key, origin, loads):
    with pytest.raises(GitLabPairError) as err:
        resolve_hosts(forge_key, tracker_key, origin)
    assert str(err.value) == PAIR_GITLAB and err.value.hosts == Hosts(loads, loads)

def test_an_unknown_key_is_reported_before_the_pair():
    with pytest.raises(ValueError) as err:
        resolve_hosts("gitlab", "jira", None)
    assert not isinstance(err.value, GitLabPairError)

@pytest.mark.parametrize("kind", [G, E])
def test_gitlab_verdict(kind):
    pair, on = Hosts(kind, kind), Switches(False, False, **{kind: True})
    assert needs(pair) == frozenset({kind})
    assert verdict(pair, Switches(True, True, True), None) == Parked(kind, PARKED_LINE[kind])
    assert verdict(pair, on, None) == Parked(kind, NO_GITLAB_CONNECTION_LINE[kind])
    assert verdict(pair, on, None, None, object()) == Usable()
    assert hub_on(pair, Switches(True, True, True, True, True)) is False
```

Also compare `PAIR_GITLAB` and both `NO_GITLAB_CONNECTION_LINE` texts with literal copies of C4.

- [ ] **Step 2: Write the failing tests for the repository** in `test_integrations_run_gitlab.py` (fixtures as in `test_integrations_run_ghe.py`; clear `_ORIGINS` before each test)

```python
@pytest.mark.parametrize("url", ["https://gitlab.com/fabrikam/platform/api.git", "https://GITLAB.com/Fabrikam/Platform/API/",
                                 "git@gitlab.com:fabrikam/platform/api", "ssh://git@gitlab.com:22/fabrikam/platform/api.git"])
def test_every_form_of_origin_finds_the_same_connection(pack_repo_python, url):
    # connections: fabrikam, fabrikam/platform
    assert integrations_run.gitlab_connection_for(repo, cfg).path == "fabrikam/platform"

def test_a_neighbouring_group_gets_no_connection(...): ...        # origin fabrikam-labs/api, connection fabrikam: None
def test_gitlab_hosts_ignores_the_switch(...): ...                # switch off: {"gitlab.contoso.com"}; no user file: empty
def test_a_self_managed_host_without_a_connection_is_github(...): ...   # D6
def test_a_host_in_both_lists_is_github_enterprise(...): ...      # also with forge.host: gitlab_enterprise: connection None
def test_an_explicit_gitlab_forge_on_another_origin_gets_no_connection(...): ...  # origin github.com, forge.host gitlab
def test_forge_host_github_keeps_a_gitlab_com_repository_on_github(...): ...      # cfg.hosts == GITHUB_ONLY, start_line None
def test_a_github_repository_is_not_refused(...): ...             # start_line None

@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_the_three_cases(host, pack_repo_python):
    # switch off:              parked line, start_line == start_refusal == PARKED_LINE[host]
    # on, no match:            NO_GITLAB_CONNECTION_LINE[host] in all three
    # on, matching connection: parked() is None, start_line == start_refusal == GITLAB_NOT_AVAILABLE

def test_a_broken_user_file_keeps_gitlab_com_on_gitlab(pack_repo_python):
    # origin on gitlab.com, user file `github:\n  enabled: "yes"\n`
    assert load_config(path).hosts == Hosts("gitlab", "gitlab")
    # the same with forge.host: gitlab_enterprise and an origin on gitlab.contoso.com: Hosts of gitlab_enterprise
    # start_refusal returns the user file's error, and forge.for_repo raises HostOff

def test_a_refused_pair_loads_as_gitlab(pack_repo_python):
    # origin on gitlab.com, tracker.kind: github
    assert load_config(path).hosts == Hosts("gitlab", "gitlab")

@pytest.mark.parametrize("module", [forge, tracker])
def test_for_repo_refuses_before_any_import(module, ...):
    # off: HostOff with .host == kind; on: HostError whose text is GITLAB_NOT_AVAILABLE. Run in a subprocess, as
    # test_host_seams.py:281 does: forge_github, tracker_github and forge_azure are not in sys.modules afterwards

@pytest.mark.parametrize("args", [["run", "feature", "--module", "demo"], ["run", "feature", "--module", "demo", "--dry-run"],
                                  ["explain", "feature", "--module", "demo"]])
def test_the_cli_refuses(args, ...):   # each of the three cases, and a refused pair: exit 2, the line on stderr, no run folder
def test_the_queue_says_it_once_and_starts_nothing(...): ...      # as test_module_queue.py:133
def test_start_on_the_page_is_a_409_with_the_line(...): ...       # as test_switches.py:224
def test_the_page_shows_the_pair_and_no_new_switch(...): ...
    # /api/info: hosts is {"forge": "gitlab", "tracker": "gitlab"}; integrations has exactly github, azure_devops, github_enterprise
    # GET /api/user-config: the keys of its integrations object are as before; /api/repos: `parked` holds the parked line
def test_init_prints_the_parked_line_and_writes_nothing(...): ... # as test_init.py:915, for gitlab.com: exit 1, no .agentflow
@pytest.mark.parametrize("pair", [{}, {"tracker": {"kind": "github"}}])
def test_no_gh_call(pair, ...):
    # FAKE_GH_LOG recording, GitHub on, issues.sync_label and vuln.sync set; `run`, `sync-prs`, one dashboard refresh,
    # doctor.run_checks and `queue --once`, each with the GitLab switch off and then on with a connection: the log is empty
```

`git ls-remote` in `doctor` must read a local bare repository, never GitLab: replace `doctor.run_bounded` as `PROBE` in `test_switches.py:165` does. Reuse fixtures of other test files the way `test_switches.py` reuses `idash`.

- [ ] **Step 3: Write the failing `validate` tests** in `test_validate_gitlab.py`

```python
def test_a_parked_repository(flow_repo): ...     # off: error at gitlab.enabled; on without a match: at gitlab.connections; C4's lines
def test_a_wrong_pair_is_reported_once(flow_repo): ...   # exactly one error at tracker.kind, PAIR_GITLAB
def test_a_right_pair_is_no_error(flow_repo): ...        # nothing at forge.host or tracker.kind
def test_the_vuln_lane_is_refused(flow_repo): ...        # GitHub on, forge gitlab; exact texts, each one error:
    # lanes: "the vuln lane needs GitHub (Dependabot and its advisories); remove vuln from lanes on a GitLab forge."
    # vuln.sync: "vuln.sync needs GitHub's Dependabot alerts; set it to false on a GitLab forge."
    # vuln.dependency_review: "vuln.dependency_review needs GitHub's dependency review; set it to false on a GitLab forge."
```

- [ ] **Step 4: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_validate_gitlab.py --import-mode=prepend -q`
Expected: FAIL (`cannot import name 'GitLabPairError'`)

- [ ] **Step 5: Implement the pure rules.** In `resolve_hosts`, the order is: unknown values, `auto`, the GitLab pair, then the GitHub Enterprise pair rules. `hub_on` returns `False` for a GitLab forge.

- [ ] **Step 6: Implement the actor side.** What the tests don't determine:
  - `resolve` reads the user file only when it is needed to tell the host. When `forge.host_of(url)` is already `gitlab`, or `forge_key` is a GitLab kind, it asks neither `enterprise_hosts()` nor `gitlab_hosts()`. Every other repository takes today's path, errors included.
  - `gitlab_connection_for` parses `origin` with both host sets and returns a connection only when `remote.host == cfg.hosts.forge`, matching `f"{remote.owner}/{remote.name}"`.
  - `config._loaded_hosts`: `except (ValueError, layers.LayerError) as exc: return getattr(exc, "hosts", GITHUB_ONLY)`. Reword the docstring in the same number of lines.
  - `start_refusal`: `line = integrations_run.start_line(cfg, repo)` inside the `try`, then `return line if line is not None else platform_run.sh_refusal()`. No line is added.
  - Both `for_repo`s: the GitLab branch comes before the fall-through to GitHub, and imports no host module.
  - `config_validate_hosts.connection_for_repo`: a line of `NO_GITLAB_CONNECTION_LINE` is reported at `<host>.connections`. The vuln checks go in `_GitLabChecks`, because `config_validate.py:79` skips its own when `hub_on` is `False`.
  - Labels `GitLab` and `GitLab Enterprise` in both tables. Add the two values to the `forge.host` and `tracker.kind` comments and playbook lines, with the pair rule.

- [ ] **Step 7: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_integrations_run.py agentflow/tests/test_integrations_run_ghe.py agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_validate_ghe.py agentflow/tests/test_switches.py agentflow/tests/test_repo_context.py agentflow/tests/test_claims_boards.py agentflow/tests/test_ci_evidence.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_dashboard_js.py -k "host or label or bad_host_keys" --import-mode=prepend -q`
Expected: PASS. Then lint, the `portability` gate, and `git diff --numstat 54e18775` (no file over 1,000 lines grew).

---

### Task 7: The `integrations` and `gitlab connection` rows

**Depends on:** Task 6

Spec: C10, Design §8 (first table row, "With the switch off", "The `integrations` row"), D19.

**Files:**
- Create: `agentflow/doctor_integrations.py`, `agentflow/doctor_gitlab.py`
- Modify: `agentflow/doctor.py:286-294,1248-1270`
- Test: `agentflow/tests/test_doctor_gitlab.py`

**Interfaces:**
- Consumes: `integrations_run.start_line`, `parked`, `gitlab_connection_for`; `integrations.GITLAB_KINDS`, `GITLAB_NOT_AVAILABLE`, `NO_GITLAB_CONNECTION_LINE`; `doctor.Check(name, status, detail, fix)`.
- Produces: `doctor_integrations.integrations_check(cfg: Config, repo: Path) -> Check`; `doctor_gitlab.gitlab_checks(cfg: Config, repo: Path, on: Switches) -> list[Check]`.

- [ ] **Step 1: Write the failing tests** (fixtures and helpers as in `test_doctor_ghe.py`)

```python
@pytest.mark.parametrize("host", ["gitlab", "gitlab_enterprise"])
def test_switched_off(host, ...):
    # run_checks: one row whose name starts with "gitlab "
    assert (row.name, row.status, row.detail) == ("gitlab connection", "fail", PARKED_LINE[host])
    assert f"{host}.enabled: true" in row.fix
    assert integrations_row.status == "fail" and f"{host}.enabled: true" in integrations_row.fix
    assert "Your settings" not in integrations_row.fix

def test_no_connection(...): ...   # NO_GITLAB_CONNECTION_LINE[host]; both fixes name `<host>.connections`; the list ends

def test_connected(...):
    assert rows["gitlab connection"].detail == "gitlab.com/fabrikam (gitlab.connections[0])"
    assert (integrations_row.status, integrations_row.detail) == ("warn", GITLAB_NOT_AVAILABLE)

def test_a_user_file_that_cannot_be_read(...): ...     # gitlab_checks returns one failing row and raises nothing
def test_another_hosts_parked_row_is_as_before(...): ...  # GitHub off: the fix still opens Your settings → Integrations
def test_a_github_repository_imports_no_gitlab_module(...): ...
    # subprocess: after run_checks, doctor_gitlab, gitlab_auth and gitlab_http are not in sys.modules
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q`
Expected: FAIL (no `gitlab connection` row)

- [ ] **Step 3: Implement.** Move `_integrations_check` out and extend it: a parked GitLab repository gets a fix that names the user config key, and `start_line == GITLAB_NOT_AVAILABLE` gives the warning, with the fix "you can set up and check the connection now; runs come in a later version". Both new modules import `doctor` at the top, and `run_checks` imports them inside the function, as `doctor_ghe.py` does. Add the GitLab rows after the GitHub Enterprise ones, under `if needs(cfg.hosts) & set(GITLAB_KINDS)`. `doctor.py` must not grow past 1340 lines.

- [ ] **Step 4: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_doctor.py agentflow/tests/test_doctor_ghe.py agentflow/tests/test_switches.py --import-mode=prepend -q`
Expected: PASS. Then lint and the `portability` gate.

---

### Task 8: Read a connection's token

**Depends on:** Task 7

Spec: C5, Design §6, D2, D20, D21, D24. Template: `ghe_auth.py`.

**Files:**
- Create: `agentflow/gitlab_auth.py`
- Modify: `agentflow/doctor_gitlab.py`
- Test: `agentflow/tests/test_gitlab_auth.py`, `agentflow/tests/test_doctor_gitlab.py`, `agentflow/tests/test_host_seams.py`

**Interfaces:**
- Consumes: `token_store.KeychainItem`, `read_keychain(item, fail)`, `read_file(path, fail)`, `platform_name()`, `keychain_tool()`; `pack.user_state_root()`; `GitLabConnection`.
- Produces: C5 exactly. No `store` and no `forget`.

- [ ] **Step 1: Write the failing tests**

```python
CONN = GitLabConnection(0, "gitlab", "gitlab.com", "fabrikam", "file", "token")
SENTINEL = "GITLAB-SENTINEL.token_9f3a7c"

def test_the_storage_names_never_change():
    assert gitlab_auth.token_file(CONN).name == "gitlab-5d1b7f29fa2a6b29842ed74748cad548.token"
    assert gitlab_auth.token_file(CONN).parent == pack.user_state_root() / "secrets"
    assert gitlab_auth.KEYCHAIN_SERVICE == "agentflow-gitlab" and gitlab_auth.account(CONN) == "gitlab.com/fabrikam"
    # with a recording fake tool: `security` is asked for service agentflow-gitlab, account gitlab.com/fabrikam;
    # `secret-tool lookup service agentflow-gitlab host gitlab.com path fabrikam`

def test_each_source_is_read(...): ...             # keychain on darwin and linux, file, env:NAME; one trailing "\n" is dropped
def test_no_source_falls_back_to_another(...): ... # nothing stored in the named source, a token in the other two: `missing`

@pytest.mark.parametrize("raw, kind", [
    (b"", "empty"), (b"\n", "empty"), (b"tok\r\n", "malformed"), (b"tok\nmore\n", "malformed"), (b" tok\n", "malformed"),
    (b"tok \n", "malformed"), (b"\xff\xfe", "malformed"), (b"a" * 513, "malformed"), (b"a" * 5000, "refused_file"),
])
def test_a_token_file_made_by_hand(raw, kind):     # an owner-only file with these bytes
    assert err.value.kind == kind
    assert str(gitlab_auth.token_file(CONN)) in err.value.fix

def test_a_file_that_others_can_read_is_refused(...): ...  # chmod 0644, and icacls on Windows as test_token_store.py:294: `refused_file`
def test_a_symlink_is_refused(...): ...                     # POSIX only
def test_a_written_file_is_read_back(...): ...              # token_store.write_file, then token(); runs on every platform

@pytest.mark.parametrize("platform, parts", [
    ("darwin", ["agentflow-gitlab", "gitlab.com/fabrikam"]),
    ("linux", ["service agentflow-gitlab", "host gitlab.com", "path fabrikam"]),
    ("win32", ["file", "env:NAME"]),
])
def test_the_keychain_fix_names_the_item(platform, parts): ...   # source keychain, token_store.platform_name patched
def test_the_windows_fix_for_a_refused_file(...): ...            # names the file, "only you", and env:NAME as the simpler choice

def test_a_miss_is_not_cached_and_a_hit_is(...): ...   # missing, then stored: found; the file removed: still found;
                                                       # drop_cached or a new mtime of the user file: read again
def test_drop_cached_never_raises(): ...               # nothing cached; no home directory
def test_source_label_repeats_no_bad_value():
    assert "secret" not in gitlab_auth.source_label("secret value")
def test_no_error_holds_or_chains_a_token(...): ...    # every kind × source: SENTINEL is in none of str, repr, fix, args;
                                                       # __cause__ and __context__ are None; the error is a forge.HostError
def test_l1_stores_nothing():
    assert not hasattr(gitlab_auth, "store") and not hasattr(gitlab_auth, "forget")

# test_doctor_gitlab.py
def test_the_token_row(...): ...
    # missing file: fail, and the fix holds str(token_file(conn)); a token written there by hand turns the row ok, with the source's label
# test_host_seams.py: a second name set for the scan of `_imports_azure_client`
def test_only_doctor_gitlab_imports_the_gitlab_client():
    assert found == {"doctor_gitlab.py"}   # modules other than gitlab_auth.py and gitlab_http.py that import either one
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_auth.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: FAIL (`No module named 'agentflow.gitlab_auth'`)

- [ ] **Step 3: Implement `gitlab_auth.py`** in the shape of `ghe_auth.py`: `_CACHE` keyed on hostname, path, source and the user file's mtime, a lock, `_checked`, and `_error(kind, conn)`. The token pattern is `[A-Za-z0-9_.-]{1,512}`. Hash the UTF-8 text `account(conn)`. The fix for `file` gives the full path; the fix for `keychain` names the item as the tests say. `source_label` and the row's detail stay short; only the fix holds a path.

- [ ] **Step 4: Add the `gitlab token` row** to `gitlab_checks`, importing `gitlab_auth` inside the function and after the connection is found. A failure ends the list.

- [ ] **Step 5: Run the command of Step 2.** Expected: PASS. Then lint and the `portability` gate.

---

### Task 9: The read-only client and the `gitlab token valid` row

**Depends on:** Task 2, Task 8

Spec: C6, Design §7, and §8 row 3 with "The `tls` fix". Template: `ado_http.py`.

**Files:**
- Create: `agentflow/gitlab_http.py`, `agentflow/tests/fake_gitlab.py`
- Modify: `agentflow/doctor_gitlab.py`
- Test: `agentflow/tests/test_gitlab_http.py`, `agentflow/tests/test_doctor_gitlab.py`

**Interfaces:**
- Consumes: `host_http.segment`, `redact`, `parse_json`, `retry_after`, `exchange`; `gitlab_auth.drop_cached`.
- Produces:
  - C6 exactly: `KINDS`, `MESSAGES`, `REPLY_MAX`, `PAGES_MAX`, `PER_PAGE`, `GitLabError`, `get`, `pages`, `redact`.
  - `fake_gitlab.FakeGitLab`, a context manager with `.url`, `.reply(method, path, status, body=None, headers=None)` and `.requests`: a list of `{"method", "path", "query", "token"}`, where `token` is a bool and its value is never kept. `fake_gitlab.env(fake) -> dict[str, str]` is `AGENTFLOW_TESTING=1` and `AGENTFLOW_GITLAB_BASE=<url>`.

- [ ] **Step 1: Write the failing client tests**

```python
def test_a_call(fake):   # get(CONN, SENTINEL, ["projects", "fabrikam/platform"], query={"a": "b c"})
    assert fake.requests == [{"method": "GET", "path": "/api/v4/projects/fabrikam%2Fplatform", "query": "a=b%20c", "token": True}]

def test_the_real_url_and_headers(monkeypatch): ...
    # host_http.exchange recorded, no seam: https://gitlab.contoso.com/api/v4/version, direct=False, and exactly the headers
    # PRIVATE-TOKEN, Accept: application/json, User-Agent: agentflow (compare names without case: urllib rewrites them)

@pytest.mark.parametrize("kind, hostname", [("gitlab", "evil.example"), ("gitlab_enterprise", "a.example/x"),
    ("gitlab_enterprise", "a.example:8443"), ("gitlab_enterprise", "a@b.example"), ("gitlab_enterprise", "gitlab.com")])
def test_a_bad_hostname_is_refused_before_any_request(kind, hostname): ...   # `refused`; exchange is not called

@pytest.mark.parametrize("status, body, kind", [
    (401, {}, "auth"), (403, {"error": "insufficient_scope"}, "scope"), (403, {"message": "403 Forbidden"}, "forbidden"),
    (403, b"<html>", "forbidden"), (403, ["insufficient_scope"], "forbidden"), (404, {}, "not_found"), (409, {}, "conflict"),
    (412, {}, "conflict"), (500, {}, "server"), (503, b"", "server"), (400, {}, "refused"), (418, {}, "refused"),
])
def test_status_kinds(fake, status, body, kind):
    assert (err.value.kind, err.value.status, err.value.message) == (kind, status, gitlab_http.MESSAGES[kind])

@pytest.mark.parametrize("path, kind", [(["projects", "a/b"], "moved"), (["version"], "refused")])
@pytest.mark.parametrize("status", [301, 302, 303, 307, 308])
@pytest.mark.parametrize("location", [True, False])
def test_a_redirect(...):   # Location: a second fake server, which must see no request; status is None

def test_304_of_a_project_call_is_refused(fake): ...
def test_tls_and_network(monkeypatch): ...           # exchange's opener patched as in Task 2; status None
def test_a_reply_over_a_limit_or_not_json(fake): ... # limit + 1 bytes, depth 65, b"x": `refused`, status None; an empty 200 is None
def test_429(fake, monkeypatch): ...                 # sleep recorded: Retry-After 2 then 200 is one sleep of 2; 429 twice is
    # `throttled` with "GitLab is throttling requests. Retry after 2 seconds."; no or a bad header: no retry
def test_pages(fake): ...                            # x-next-page "2", then "": joined; per_page=100 and page=1, 2 are sent
@pytest.mark.parametrize("value", ["1", "0", "-2", "2x", "https://x", "²"])
def test_a_bad_next_page_is_refused(fake, value): ...
def test_an_eleventh_page_is_refused(fake): ...      # and exactly 10 requests were made
def test_an_error_on_a_later_page_raises(fake): ...
def test_a_page_that_is_not_a_list_is_refused(fake): ...
def test_link_is_never_read(fake): ...
@pytest.mark.parametrize("path", ["version", [""], []])
def test_a_bad_path_is_a_value_error(fake, path): ...   # no request; for pages also a query that holds page or per_page
@pytest.mark.parametrize("base", ["http://127.0.0.1:1", "http://localhost:80/", "https://127.0.0.1:80/", "http://127.0.0.1:80/x",
                                  "http://127.0.0.1:99999/", "http://evil.example/"])
def test_the_seam_takes_one_form_only(monkeypatch, base): ...   # and never without AGENTFLOW_TESTING=1
def test_no_error_or_reply_holds_the_token(fake): ...   # the server echoes it in a body, for each status: not in str, repr or args;
                                                        # nothing chained; a 200 that echoes it comes back as [redacted]
def test_there_is_no_way_to_write():
    assert not {"post", "put", "patch", "delete", "request"} & {name.lower() for name in vars(gitlab_http)}
```

- [ ] **Step 2: Write the failing doctor tests.** Patch `doctor_gitlab._today() -> date` to 2026-12-24. The reply to `personal_access_tokens/self` is `{"id": 1, "user_id": 7, "scopes": ["api"], "active": true, "revoked": false, "expires_at": null}` with the change shown.

```python
@pytest.mark.parametrize("change, status, part", [
    ({}, "ok", ""), ({"expires_at": "2027-06-01"}, "ok", "2027-06-01"), ({"expires_at": "2027-01-01"}, "ok", "2027-01-01"),
    ({"expires_at": "2026-12-31"}, "warn", "2026-12-31"), ({"expires_at": "soon"}, "ok", ""), ({"expires_at": 5}, "ok", ""),
    ({"revoked": True}, "fail", ""), ({"active": False}, "fail", ""),
])
def test_token_valid(change, status, part): ...      # "soon" is never shown

@pytest.mark.parametrize("code, status", [(401, "fail"), (404, "warn"), (429, "warn"), (503, "warn"), (418, "fail")])
def test_token_valid_errors(code, status): ...       # after a 401, gitlab_auth reads its source again
def test_a_scope_error_proves_the_token(...): ...    # 403 insufficient_scope: this row is ok
def test_a_reply_that_is_not_an_object(...): ...     # [], null and "x" on a 200: fail, with the text of `refused`

@pytest.mark.parametrize("platform, parts, absent", [
    ("darwin", ["SSL_CERT_FILE", "Keychain"], []), ("linux", ["SSL_CERT_FILE"], ["Keychain"]),
    ("win32", ["Windows certificate store"], ["SSL_CERT_FILE"]),
])
def test_the_tls_fix(platform, parts, absent): ...
def test_a_failing_row_ends_the_list(...): ...
```

- [ ] **Step 3: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_http.py agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q`
Expected: FAIL (`No module named 'agentflow.gitlab_http'`)

- [ ] **Step 4: Implement `gitlab_http.py`.** `exchange` calls `fail("refused")` only for a followed redirect, so the client's own `fail` turns it into `moved` when `path[0] == "projects"`. A redirect that `exchange` returns as a status (301, 302, 303, 307 or 308 without a usable `Location`) is judged the same way. Read at most 64 KiB of an error body, and only to look for `insufficient_scope`. Parse `x-next-page` with an ASCII `[0-9]{1,9}` `fullmatch`.

- [ ] **Step 5: Implement the row.** Put the mapping of a `GitLabError` to a status and a fix in one function, because Task 10 uses it too: `_problem_row(name: str, error: GitLabError, conn: GitLabConnection, warn: frozenset[str]) -> Check`. It drops the cached token for `auth` and picks the `tls` fix from `token_store.platform_name()`. `_valid_row(conn, token) -> tuple[Check, dict | None, str | None]` returns the row, the reply and the error's kind, so the scopes and project rows make no second call.

- [ ] **Step 6: Run and see them pass**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_http.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_host_seams.py agentflow/tests/test_ado_http.py --import-mode=prepend -q`
Expected: PASS. Then lint and the `portability` gate.

---

### Task 10: The scopes, project and version rows

**Depends on:** Task 9

Spec: Design §8 rows 4–6 and the bullets below the table, D9, D25.

**Files:**
- Modify: `agentflow/doctor_gitlab.py`
- Test: `agentflow/tests/test_doctor_gitlab.py`

**Interfaces:**
- Consumes: `gitlab_http.get`, `_problem_row`, `_valid_row`, `fake_gitlab.FakeGitLab`.
- Produces: all six rows, in C10's order.

- [ ] **Step 1: Write the failing tests**

```python
NAMES = ["gitlab connection", "gitlab token", "gitlab token valid", "gitlab scopes", "gitlab project", "gitlab version"]

@pytest.mark.parametrize("host, path", [("gitlab", "fabrikam/api"), ("gitlab_enterprise", "fabrikam/platform/tools/api")])
def test_all_green(host, path):
    assert [(r.name, r.status) for r in rows] == [(name, "ok") for name in NAMES]
    # requests: personal_access_tokens/self, projects/<path quoted whole>, version; each a GET with a token

@pytest.mark.parametrize("scopes, status", [(["api"], "ok"), (["read_api"], "fail"), ([], "fail"), (None, "warn"), ("api", "warn")])
def test_scopes(scopes, status): ...
def test_scopes_after_a_scope_error_fail(...): ...
def test_scopes_when_the_token_could_not_be_described(...): ...   # 404, 429 or 503 before: warn, and the list goes on

def access(project=None, group=None):
    return {"permissions": {"project_access": project and {"access_level": project}, "group_access": group and {"access_level": group}}}

@pytest.mark.parametrize("body, member, status", [
    (access(30), None, "ok"), (access(10, 40), None, "ok"),
    (access(20), (200, {"access_level": 30}), "ok"), (access(20), (200, {"access_level": 20}), "fail"),
    (access(), (404, {}), "fail"), ({"permissions": None}, (200, {"access_level": 50}), "ok"),
    ({}, (500, {}), "warn"), (access(), (200, {"access_level": True}), "warn"), (access(), (200, []), "warn"),
    ({**access(40), "merge_requests_access_level": "disabled"}, None, "fail"),
    ({**access(40), "issues_access_level": "disabled"}, None, "fail"),
    ({**access(40), "merge_requests_enabled": False}, None, "fail"), ({**access(40), "issues_enabled": False}, None, "fail"),
    ({**access(40), "issues_access_level": "enabled", "issues_enabled": False}, None, "ok"),  # the newer field decides
])
def test_project(body, member, status): ...   # members/all/7 is asked only when `member` is given

def test_project_with_no_user_id(...): ...    # user_id absent, "7", True or 0, and a low role: warn, no members call
@pytest.mark.parametrize("code, status, kind", [(404, "fail", "not_found"), (301, "fail", "moved"), (401, "fail", "auth"),
                                                (403, "fail", "forbidden"), (429, "warn", "throttled"), (502, "warn", "server")])
def test_project_errors(code, status, kind): ...   # the detail holds MESSAGES[kind]; the version row still follows
def test_a_project_reply_that_is_not_an_object(...): ...   # fail, with the text of `refused`

@pytest.mark.parametrize("version, status", [("15.6.0", "ok"), ("17.5.1-ee", "ok"), ("15.5.9", "warn"), ("9.0", "warn"),
    ("x", "warn"), (None, "warn"), ("17.5\nevil", "warn"), ("17.5 <b>", "warn"), ("1" * 500, "warn")])
def test_version(version, status): ...        # an unreadable version is never shown
@pytest.mark.parametrize("code", [401, 403, 404, 429, 500])
def test_every_version_error_warns(code): ...

def test_nothing_from_a_reply_is_shown(...): ...  # a marker in every string field of all replies is in no row
```

- [ ] **Step 2: Run them and see them fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q`
Expected: FAIL (three rows instead of six)

- [ ] **Step 3: Implement.** `project` is `<owner>/<name>` of `origin`, not the connection's path. A level counts only when it is an `int` and not a `bool`. Judge in this order: the project is visible, merge requests and issues are enabled, then the role. The highest level under `permissions` decides when it is 30 or more; otherwise `members/all/<user id>` does: 404 means "not a member" and fails, and any other error or an odd reply means the role couldn't be read. The version pattern is ASCII, `fullmatch` and bounded in length. Each fix says what to change: a token with the `api` scope, the Developer role, the project's merge request or issue setting, or `origin`.

- [ ] **Step 4: Run the command of Step 2.** Expected: PASS. Then lint and the `portability` gate.

---

### Task 11: End-to-end proof, Windows CI, docs and version

**Depends on:** Task 5, Task 10

Spec: Design §9 ("Absent when off", "Secrets", "Platforms"), §10, "Success criteria".

**Files:**
- Modify: `.github/workflows/ci.yml:92`, `docs/agentflow-playbook.md` §14, `docs/feature-map.md`, `ARCHITECTURES.md` §5, `CLAUDE.md`, `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py:27`
- Test: `agentflow/tests/test_doctor_gitlab.py`, `agentflow/tests/test_integrations_run_gitlab.py`

**Interfaces:** Consumes everything above. Produces nothing new.

- [ ] **Step 1: Write the end-to-end tests.** They cover finished code, so they may pass at once. For each, break the rule it guards (for example, take `GITLAB_TOKEN` out of `TOKEN_FLOOR`), see it fail, and restore the code.

```python
# test_integrations_run_gitlab.py
@pytest.mark.parametrize("origin", ["https://gitlab.com/fabrikam/api.git", "https://github.com/acme/app.git"])
def test_absent_when_off(origin, ...):
    # one subprocess, both switches off, the seam pointing at a FakeGitLab: `run --dry-run`, validate and doctor.run_checks
    # sys.modules holds neither agentflow.gitlab_auth nor agentflow.gitlab_http, and the fake saw no request

def test_a_github_run_never_shows_a_gitlab_token(flow_repo, ...):
    # as test_switches.py:test_sentinel_never_leaks: a GitHub run with the GitLab switch on, `token: env:MY_GL_PAT`, and the
    # sentinel in MY_GL_PAT and in the five floor names: none of the names is in an agent's or a gate's environment, and the
    # sentinel is in no recorded argv, event, run file or state file

# test_doctor_gitlab.py
@pytest.mark.parametrize("source", ["keychain", "file", "env:MY_GL_PAT"])
def test_a_sentinel_stays_in_its_source(source, ...):
    # doctor with all six rows green, then again with a 401 whose body echoes the token: the sentinel is in no row, rendered
    # output, argv of the fake keychain tool, or file under the state and config roots other than the token file
```

- [ ] **Step 2: Run them**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_run_gitlab.py agentflow/tests/test_doctor_gitlab.py --import-mode=prepend -q`
Expected: PASS

- [ ] **Step 3: Add the Windows tests.** In the `windows` job of `ci.yml`, add `agentflow/tests/test_gitlab_auth.py agentflow/tests/test_gitlab_http.py` after `test_token_store.py`. Read both files once for POSIX-only steps (`chmod`, symlinks, `/bin` paths): give each a Windows branch or a `skipif`, but keep "an owner-only file is written and read" and "a file others can read is refused" running there.

- [ ] **Step 4: Update the docs**
  - **Playbook §14**, below the new keys, "Storing a GitLab token by hand": the three sources; the file's folder, and that the exact path is in the fix of `doctor`'s `gitlab token` row; and both commands, which prompt for the token, so it is never typed on a command line:
    `security add-generic-password -U -s agentflow-gitlab -a <hostname>/<path> -w` (`-w` last, with no value) and
    `secret-tool store --label "agentflow GitLab" service agentflow-gitlab host <hostname> path <path>`.
    Say that host and path are lower-case, and that the five `GITLAB_*`, `GL_TOKEN` and `CI_JOB_TOKEN` names never reach an agent or a gate.
  - **`docs/feature-map.md`**: `### gitlab: Check a GitLab connection`, after `github-enterprise` and in its form (heading id in backticks). It says that runs aren't available yet, that `doctor` prints the six rows by name, and that nothing is on the Settings page.
  - **`ARCHITECTURES.md` §5**: a row for the new modules; five switches in the `integrations.py` row; `doctor_integrations.py`.
  - **`CLAUDE.md`**, seam rules: `gitlab.enabled` and `gitlab_enterprise.enabled` in the list of switches that make a host absent, and "only `doctor_gitlab.py` imports `gitlab_auth` or `gitlab_http`".

- [ ] **Step 5: Changelog and version.** Under `## [Unreleased]`:
  - Added: the two switches, connections and token sources, with `validate` checks and the six `doctor` rows; GitLab runs aren't available yet.
  - Changed: a repository on `gitlab.com` is parked instead of being taken for GitHub; `forge.host: github` in the pack keeps the old behaviour. `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, `GITLAB_PRIVATE_TOKEN`, `GL_TOKEN` and `CI_JOB_TOKEN` no longer reach agents and gates; a gate that needs one must use another variable name.

  Then follow `CLAUDE.md` "Changelog and versions". `main` already holds 3.108, so use the next free number, at least **3.109**; check with `git show origin/main:pyproject.toml`. Raise it in `pyproject.toml` and `pack.py`, and rename the section.

- [ ] **Step 6: Run the final checks**

Run each command and expect what is shown:

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations_gitlab.py agentflow/tests/test_gitlab_auth.py agentflow/tests/test_gitlab_http.py agentflow/tests/test_validate_gitlab.py agentflow/tests/test_doctor_gitlab.py agentflow/tests/test_integrations_run_gitlab.py --import-mode=prepend -q   # PASS
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_integrations.py agentflow/tests/test_integrations_run.py agentflow/tests/test_host_seams.py agentflow/tests/test_ado_http.py agentflow/tests/test_config_edit.py agentflow/tests/test_run_env.py agentflow/tests/test_ghe_docs.py --import-mode=prepend -q   # PASS
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q   # PASS
uvx ruff@0.17.4 check .                               # All checks passed!
bin/agentflow validate                                # 0 warnings
git diff --stat 54e18775 -- agentflow/tests/fixtures  # empty
git diff --numstat 54e18775                           # no file over 1,000 lines grew
```

- [ ] **Step 7: Name the follow-up for a person.** In the step's result summary, list the paths of the spec's "For a person to do", for the PR body: a person adds them to `overlays.security.when_paths` before L2 starts. The run may not edit `.agentflow/**`.
