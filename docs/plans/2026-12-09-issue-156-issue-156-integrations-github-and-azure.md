# Integrations (Azure DevOps A2): host switches, connections, tokens and doctor Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Two personal switches (`github.enabled`, `azure_devops.enabled`) decide which hosts the engine may touch; each repository resolves its forge and tracker, is parked or held when a host it needs is off, and Azure DevOps gets connections, token sources, one HTTPS client and `doctor` checks, with no Azure Repos or Boards run yet.

**Architecture:** Pure rules in `integrations.py` (switches, host pairs, verdicts, connection parsing and matching, the fixed lines, `UnbuiltTracker`); one actor beside them, `integrations_run.py` (reads the user file, `origin` and run logs). `config.load_config` fills `Config.switches` and `Config.hosts`; `forge.for_repo`/`tracker.for_repo` read them and raise `HostOff` before importing an off host. `ado_auth.py` and `ado_http.py` are imported only inside functions that run with Azure on. Runs are refused at start (`pipeline.start_refusal`), held before steps (`host_lane.py`), and record owed writes that a sweep settles.

**Tech Stack:** Python 3.12 stdlib (`dataclasses`, `urllib.request`, `ssl`, `http.server` for the fake, `subprocess`, `base64`), PyYAML, pytest with `tests/bin/gh`, `fake_agent.py` and the new `fake_ado.py`, `tests/bin/security`, `tests/bin/secret-tool`.

**Spec:** `docs/agentflow-issue-156-proposal.md` (approved). Sections 1–12, Contracts C1–C9 and Decisions D1–D21 are the source of every name, value and message below; read the section a task names before starting it. Background only: `docs/specs/agentflow-azure-devops-proposal.md` §0, §2, §5, §6, §8.

## Global Constraints

- With the default switches (`github: true`, `azure_devops: false`) GitHub behaviour is byte-identical: no `gh` argv, event, message or PR text changes; the only existing-test edits allowed are `test_host_seams.py` (the `gitops.py` exception and the two D8 re-export tests go), `test_autonomy.py`'s `MERGE_MODULES` (drops `gitops.py`) and a test that pins `run_started`'s exact field set.
- `agentflow/tests/fixtures/explain/*.txt` stay byte-identical (`git diff --exit-code main -- agentflow/tests/fixtures/explain/`).
- Engine dependencies stay stdlib + `pyyaml>=6`. No `az` CLI, no new package (spec "Ask first").
- `integrations.py`, `forge.py` and `tracker.py` stay pure: no file, clock, process, environment or network; `integrations.py` imports only `agentflow.forge.HostError` from the engine.
- A host that is off is absent: none of its modules in `sys.modules` (GitHub: `forge_github`, `tracker_github`; Azure: `ado_http`, `ado_auth`), no `gh` run, no request to an Azure origin, no keychain, token file or `env:` read.
- A token never reaches YAML, argv, `.git/config`, an event, a log line, a prompt, an error text, a route reply, or the env of an agent or gate. No redirect is followed with it; TLS verification is never turned off; no fallback between token sources.
- Azure DevOps calls in A2 are reads only (`GET _apis/connectionData`, `GET git/repositories[/{repo}]`, `GET build/builds?$top=1`, `POST wit/wiql` with the id-0 query). Any write to Azure DevOps is "Ask first".
- Messages are C8's constants, character for character, everywhere they appear (`validate`, `doctor`, `run`, `queue`, `init`, the dashboard).
- Every new key (`github.enabled`, `azure_devops.enabled`, `azure_devops.connections`, `forge.host`, `tracker.kind`, `azure_boards.project`) ships with its four obligations: a Settings field or `_PROTECTED_KEYS` entry, `validate` checks, a `test_config_edit.py` case, a playbook §14 line.
- No edit to `.agentflow/**` or to CLAUDE.md's security-overlay invariant line (D20; see "Human follow-up").
- Lint: `uvx ruff@0.17.4 check .` prints `All checks passed!` at the end of every task; no `noqa`.
- Version `3.62` → `3.63` (or past whatever `main` holds) in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION`; the pack's `engine:` range stays.

Test command prefix used below: `uv run --no-project --with pyyaml --with pytest pytest <files> --import-mode=prepend -q` (written `PYTEST <files>`).

## Review Focus

1. **The user file broken by hand while a run is held.** A person saves invalid YAML (or `github: {enabled: "no"}`) while a run waits in a `host_disabled` hold. Expected: `switches()` raises `LayerError`, the hold fails open (returns True, emits `run_hold_ended`), the run carries on and later refuses through `HostOff` if the host really is off; it never becomes a `runner_error`. Pinned by Task 12's `test_hold_fails_open_on_a_broken_user_file`.
2. **Project names that differ only in spelling between `origin` and a connection.** `origin` `https://dev.azure.com/Contoso/My%20Project/_git/r` against a connection `https://dev.azure.com/contoso/my%20project`. Expected: matched (organization lower-cased, project percent-decoded once and compared case-insensitively). Pinned by Task 3's `test_connection_for_matches_case_and_percent_spelling`.
3. **A token file written on Windows or by an editor.** `ado-<org>.token` holding `<pat>\r\n` or `<pat>\n\n`. Expected: `AdoAuthError("malformed")` whose fix says the file must hold the token on one line; never a silent strip of anything but one trailing `\n`, and never the value in the text. Pinned by Task 8's `test_file_source_refuses_crlf_and_blank_lines`.
4. **Remove while the user file changed under the page.** The panel's Remove runs with a stale `base_sha256`. Expected: 409, the user file is unchanged, and `forget` is not called (the token stays). Pinned by Task 17's `test_remove_with_a_stale_hash_forgets_nothing`.
5. **A `Retry-After` that is not a small whole number.** A 429 with `Retry-After: Wed, 21 Oct 2026 07:28:00 GMT`, `-1` or `3600`. Expected: an HTTP date or a negative value gives `throttled` at once with no retry; `3600` waits 60 s (the cap) once; never two retries. Pinned by Task 9's `test_retry_after_odd_values`.

---

## File Structure

| File | Responsibility | Interface | Imported by |
|---|---|---|---|
| `agentflow/integrations.py` (new, pure) | Switches, host pairs, needs, verdict, not-yet rules, connection parsing and matching, PAT shapes, owed-write reduction, the fixed lines, `UnbuiltTracker` | spec C2, exactly | `config`, `forge`, `tracker`, `integrations_run`, `host_lane`, `pipeline`, `doctor`, `config_edit`, `dashboard`, `integrations_view`, `ado_auth`, `ado_http`, `run_env`, `issue_status`, `claim_sync` |
| `agentflow/integrations_run.py` (new, actor) | The user file's switches each call, `origin` resolution (cached), the matching connection, the owed-write sweep | spec C3, plus `parked(cfg, repo)` and `pending_writes(repo)` (below) | `config` (inside `load_config`), `pipeline`, `host_lane`, `doctor`, `dashboard`, `module_queue`, `repo_context`, `init` (inside functions) |
| `agentflow/host_lane.py` (new, `Executor` mixin) | The `host_disabled` hold | `HostLane.hold_for_hosts(phase: str) -> bool` | `lanes.Executor`, `flow_control._dispatch`, `lanes._loop`, `pipeline._Loop` |
| `agentflow/ado_auth.py` (new, actor, Azure-on only) | Token sources, store, forget, git env | spec C4 | `doctor`, `integrations_view` (inside functions) |
| `agentflow/ado_http.py` (new, actor, Azure-on only) | The one HTTPS client | spec C5 | `doctor`, `integrations_view` (inside functions) |
| `agentflow/integrations_view.py` (new, dashboard helper) | `/api/user-config`'s `integrations` object, the three Azure routes' bodies and pass rule, `integrations.log` | below, Task 17 | `dashboard` |
| `agentflow/tests/fake_ado.py` (new) | Stdlib fake Azure DevOps server and the sentinel scan | Task 9 | Azure tests |
| `agentflow/tests/bin/security`, `agentflow/tests/bin/secret-tool` (new) | Fake keychain tools logging argv and whether stdin carried data | Task 8 | `test_ado_auth.py`, `test_switches.py` |

Edited: `layers.py`, `defaults/config.yaml`, `config.py`, `config_trust.py`, `config_edit.py`, `forge.py`, `tracker.py`, `state.py`, `run_env.py`, `pipeline.py`, `flow.py`, `flow_control.py`, `lanes.py`, `issue_status.py`, `intake.py`, `feature_lane.py`, `graph_build.py`, `graph_runs.py`, `claim_sync.py`, `run_control.py`, `module_queue.py`, `doctor.py`, `init.py`, `dashboard.py`, `repo_context.py`, `backlog.py`, `dashboard_ui/user_settings.js`, `dashboard_ui/repos.js`, `dashboard_ui/board.js`, `dashboard_ui/run.js`, `gitops.py`; docs.

## Interfaces (shared by all tasks)

Spec C2–C5 are exact and not repeated. Plan-level additions, none of them a route, model or public contract:

- `Config.switches: integrations.Switches` (default `DEFAULT_SWITCHES`) and `Config.hosts: integrations.Hosts` (default `GITHUB_ONLY`): dataclass fields with defaults, filled by `load_config`.
- `layers.UserSettings` gains `github: dict` and `azure_devops: dict` (the merged blocks, deep-copied; `{}` when absent), and `layers.switch_values(merged: dict) -> tuple[bool, bool]` (raises `LayerError("github.enabled" | "azure_devops.enabled", "must be true or false")`).
- `integrations_run.parked(cfg: Config, repo: Path) -> integrations.Parked | None`: `verdict(cfg.hosts, switches(), connection_for(repo, cfg))`, `None` for `Usable`. Fails closed: a `LayerError` from `switches()` propagates.
- `integrations_run.pending_writes(repo: Path) -> list[tuple[str, dict]]`: `(run_id, event)` for every not-done `host_write_pending` of every run in `runs_root(repo)` (archived ones included).
- `pipeline.StartRefused(Exception)` with `.line: str`, and `pipeline.start_refusal(cfg: Config, repo: Path, params: dict) -> str | None`: the parked line, else `not_yet(cfg.hosts, bool(params.get("issue")))`, else `None`.
- `state`: `_on_run_started` stores `state["forge"]`, `state["tracker"]` (defaults `"github"`); `config_trust.run_hosts(run: Run) -> Hosts` and `config_trust.pin_hosts(run: Run, cfg: Config) -> Config` (`dataclasses.replace(cfg, hosts=run_hosts(run))`).
- `doctor.gh_sign_in(repo: Path) -> str` (`"signed_in" | "signed_out" | "no_gh"`, one bounded `gh auth status`), `doctor.ado_needed_scopes(hosts: Hosts) -> tuple[str, ...]`, `doctor.ado_valid_row(conn, token) -> Check`, `doctor.ado_scope_rows(conn, token, scopes: Sequence[str], repo_name: str | None) -> list[Check]`. Scope names are `"Code"`, `"Build"`, `"Work Items"`.
- `fake_ado.SENTINEL: str` (an 84-character `AZDO` token) and `fake_ado.leaks(roots: Iterable[Path], texts: Iterable[str], token: str = SENTINEL) -> list[str]`.

---

### Task 1: Host rules and lines (`integrations.py`, part 1)

**Depends on:** none

**Files:**
- Create: `agentflow/integrations.py` (C2's `HOSTS`, `FORGES`, `TRACKERS`, `Switches`, `DEFAULT_SWITCHES`, `Hosts`, `GITHUB_ONLY`, `Usable`, `Parked`, `HostOff`, `resolve_hosts`, `needs`, `verdict`, `not_yet`, `UnbuiltTracker`, the C8 constants; `verdict` takes a `Connection | None`, so declare C2's `Connection` dataclass here too)
- Test: `agentflow/tests/test_integrations.py`

**Interfaces:**
- Consumes: `forge.HostError`.
- Produces: everything above, exactly as C2 and C8 write it.

- [x] **Step 1: Write the failing tests** in `test_integrations.py`:
  - `test_resolve_hosts_table` — parametrised over `forge_key` × `tracker_key` × `origin_host` (`"github"`, `"azure_repos"`, `None`): `("auto","auto","azure_repos") → Hosts("azure_repos","azure_boards")`; `("auto","auto",None) → GITHUB_ONLY`; `("auto","azure_boards","github") → Hosts("github","azure_boards")`; `("github","auto","azure_repos") → GITHUB_ONLY`; `("azure_repos","github",None) → Hosts("azure_repos","github")`; `resolve_hosts("gitlab","auto",None)` and `("auto","jira",None)` raise `ValueError`.
  - `test_needs` — `GITHUB_ONLY → {"github"}`, `Hosts("azure_repos","azure_boards") → {"azure_devops"}`, `Hosts("github","azure_boards") → {"github","azure_devops"}`, `Hosts("azure_repos","github") → {"github","azure_devops"}`.
  - `test_verdict_rows` — proposal §0's four rows: GitHub-only repo with `Switches(True, False)` → `Usable()`; with `Switches(False, True)` → `Parked("github", PARKED_LINE["github"])`; Azure repo with `Switches(True, False)` → `Parked("azure_devops", PARKED_LINE["azure_devops"])`; both needed and both off → GitHub's line first; Azure on and `connection=None` → `Parked("azure_devops", NO_CONNECTION_LINE)`; Azure on with a `Connection` → `Usable()`.
  - `test_not_yet` — `Hosts("azure_repos","azure_boards")` with `issue=False` → `NOT_YET_FORGE`; `Hosts("github","azure_boards")`, `issue=True` → `NOT_YET_ISSUE`, `issue=False` → `None`; `GITHUB_ONLY` → `None`.
  - `test_lines_are_the_spec_texts` — each C8 constant equals its table text exactly (copy the eight strings from C8 into the test).
  - `test_host_off_is_a_host_error` — `isinstance(HostOff("github"), HostError)`, `str(HostOff("azure_devops")) == PARKED_LINE["azure_devops"]`, `.host == "azure_devops"`.
  - `test_unbuilt_tracker` — `name == "azure_boards"`; `issue` raises `HostError` with `str == NOT_YET_ISSUE`; `create_issue` raises `HostError` with `NOT_YET_FINDINGS`; `issue_state → None`, `issue_status_facts → (None, False)`, `open_issues → ([], False)`, `add_label/remove_label/create_label/comment → None`, `link_pr → ""`, `closing_line("7", False) → ""`; with `subprocess.run` and `os.open` monkeypatched to raise, every write still returns.
  - `test_integrations_module_is_pure` — `ast` over `agentflow/integrations.py`: no import of `subprocess`, `os`, `socket`, `urllib.request`, `ssl`, `time`, `agentflow.forge_github`, `agentflow.tracker_github`, `agentflow.ado_http`, `agentflow.ado_auth`; the only `agentflow` import is `from agentflow.forge import HostError`.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_integrations.py`
Expected: FAIL, `ModuleNotFoundError: agentflow.integrations`.

- [x] **Step 3: Implement the module part** in `agentflow/integrations.py` with the module docstring stating the purity rule. `HostOff.__init__(self, host)` sets `.host` and passes `PARKED_LINE[host]` to `HostError`. `UnbuiltTracker` is a plain class whose methods take the `tracker.Tracker` protocol's parameters.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_integrations.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 2: Connections, PAT shapes and owed writes (`integrations.py`, part 2)

**Depends on:** Task 1

**Files:**
- Modify: `agentflow/integrations.py` (`Tie`, `parse_connections`, `match`, `match_project`, `pat_shaped`, `pending`, `MAX_CONNECTIONS = 32`)
- Test: `agentflow/tests/test_integrations.py`

**Interfaces:**
- Consumes: Task 1's `Connection`.
- Produces: C2's `parse_connections(raw) -> (list[Connection], list[tuple[path, message]])`, `match`, `match_project`, `Tie` (`.indexes`), `pat_shaped(data) -> list[str]`, `pending(events) -> list[dict]`.

Security: this parses the untrusted user file. Section 4's rules are the review checklist; a message never holds more than 80 printable characters of a value, and never a PAT-shaped value.

- [x] **Step 1: Write the failing tests:**
  - `test_parse_connections_valid_forms` — `https://dev.azure.com/Contoso` → `Connection(0, "contoso", None, "https://dev.azure.com", "keychain", "credential_manager")`; `https://dev.azure.com/contoso/My%20Project` → `project == "My Project"`; `https://contoso.visualstudio.com/Fabrikam/` (one trailing `/`) → `origin == "https://contoso.visualstudio.com"`, `project == "Fabrikam"`; `token: env:ADO_PAT`, `token: file`, `git_auth: pat` kept.
  - `test_parse_connections_hostile` — parametrised, each gives an error at `azure_devops.connections[0]` or `[0].url` and an empty list: userinfo (`https://u:p@dev.azure.com/c`), a port, a query, a fragment, `http://`, an extra segment (`/c/p/_git/r`), two trailing slashes, `..`, `%2F`, `%5C`, a backslash, `%0A`, a 51-character organization, an organization starting with `-`, a project of 65 characters, `dev.azure.com.evil.example`; non-string `url`; `token: env:lower`, `token: env:`, `token: vault`; `git_auth: ssh`; an unknown key `password`; a non-mapping entry.
  - `test_parse_connections_bounds` — a non-list → one error at `azure_devops.connections`; 33 entries → 32 read and one error; two entries with the same `(org, project)` up to case → one error at `azure_devops.connections[1]`.
  - `test_parse_connections_never_echoes_a_secret` — a `url` of 200 characters gives a message with at most 80 characters of it; a `token` value that is a classic PAT (`"a" * 52` in `[a-z2-7]`) gives a message that does not contain it.
  - `test_match_most_specific_and_tie` — org-only and org+project connections, `match(conns, "Contoso", "fabrikam")` returns the project one; `match(conns, "contoso", "other")` returns the org-only one; `match(conns, "nobody", None) is None`; two org-only connections for one org raise `Tie` with `indexes == (0, 1)`.
  - `test_match_project` — a connection without a project never matches; case-insensitive equality; two organizations with project `Shared` raise `Tie`.
  - `test_pat_shaped` — `{"a": {"b": [ "x", CLASSIC ]}, "c": NEW84}` → `["a.b[1]", "c"]` (sorted); near misses not flagged: 51 and 53 base32 characters, a 40-hex sha, a 64-hex digest, 84 alphanumerics without `AZDO`, a classic one with an upper-case letter.
  - `test_pending` — `[pending(github,claim_release,"x"), pending(github,issue_label_remove,"7"), done(github,claim_release,"x")]` → only the label one; a `host_write_failed` does not settle anything.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_integrations.py`
Expected: FAIL, `AttributeError` for `parse_connections`.

- [x] **Step 3: Implement** with `urllib.parse.urlsplit` plus explicit checks of the raw path segments before one `urllib.parse.unquote` (the same discipline as `forge._segment`); `pat_shaped` walks dicts and lists to `layers.MAX_DEPTH` only by value comparison (import the constant's value as a literal `64` to keep the module pure of `layers`, with a comment naming `layers.MAX_DEPTH`).

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_integrations.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 3: Switches and hosts on the config (`layers`, defaults, `integrations_run`)

**Depends on:** Task 2

**Files:**
- Modify: `agentflow/layers.py` (`USER_KEYS` gains `"github.enabled"`, `"azure_devops.enabled"`, `"azure_devops.connections"`; `UserSettings.github`, `UserSettings.azure_devops`; `switch_values`)
- Modify: `agentflow/defaults/config.yaml` (`github: {enabled: true}`, `azure_devops: {enabled: false, connections: []}`, `forge: {host: auto}`, `tracker: {kind: auto}`, `azure_boards: {project: ""}`)
- Create: `agentflow/integrations_run.py` (`switches`, `resolve`, `connection_for`, `parked`; `settle_pending` and `pending_writes` come in Task 13)
- Modify: `agentflow/config.py` (`Config.switches`, `Config.hosts`; `load_config` fills them)
- Test: `agentflow/tests/test_layers.py`, new `agentflow/tests/test_integrations_run.py`

**Interfaces:**
- Consumes: Task 1–2's C2 names; `forge.host_of`, `forge.Remote.parse`.
- Produces: C3's `switches()`, `resolve(repo, forge_key, tracker_key)`, `connection_for(repo, cfg)`; `parked(cfg, repo)`; `Config.switches`, `Config.hosts`; `layers.switch_values`.

- [x] **Step 1: Write the failing tests:**
  - `test_layers.py::test_user_file_accepts_the_integration_keys` — a user file with `github: {enabled: false}`, `azure_devops: {enabled: true, connections: [{url: ...}]}` passes `check_user`; `github: {token: x}` raises `LayerError` (not personal).
  - `test_layers.py::test_switch_values_shape` — `{"github": {"enabled": "no"}}` raises `LayerError` at `github.enabled`; absent blocks give `(True, False)`.
  - `test_integrations_run.py::test_switches_reads_the_file_each_call` — write the user file with Azure off, call `switches()`, rewrite it with Azure on, call again: `Switches(True, False)` then `Switches(True, True)`.
  - `test_switches_raises_on_a_broken_file` — invalid YAML → `layers.LayerError`.
  - `test_resolve_from_origin` — temp git repos with `origin` set to a GitHub URL, an Azure URL, `https://gitlab.example/x/y.git`, and no `origin`: `forge` is `github`, `azure_repos`, `github`, `github`; a second `resolve` of the same path runs no `git` (count calls by monkeypatching the module's git runner).
  - `test_load_config_fills_hosts_and_switches` — the `python` fixture pack in a temp repo: `cfg.hosts == GITHUB_ONLY`, `cfg.switches == DEFAULT_SWITCHES`; a pack `github: {enabled: false}` does not change `cfg.switches` (D4: only user and engine origins count); a user file with `azure_devops: {enabled: true}` does.
  - `test_connection_for_azure_repos` — `origin` `https://dev.azure.com/contoso/Fabrikam/_git/r` with connections `[org-only contoso, contoso/Fabrikam]` → the project one; tie → `None`; a `GITHUB_ONLY` repository → `None`.
  - `test_connection_for_matches_case_and_percent_spelling` (Review Focus 2) — `origin` `https://dev.azure.com/Contoso/My%20Project/_git/r`, connection `https://dev.azure.com/contoso/my%20project` → matched.
  - `test_connection_for_boards_on_github` — `tracker.kind: azure_boards`, `azure_boards.project: Shared` → the connection with project `shared`; `azure_boards.project: ""` → `None`.
  - `test_parked` — Azure Repos repository with Azure off → `Parked("azure_devops", PARKED_LINE["azure_devops"])`; with Azure on and no connection → `NO_CONNECTION_LINE`; GitHub repository by default → `None`.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_layers.py agentflow/tests/test_integrations_run.py`
Expected: FAIL (`ModuleNotFoundError: agentflow.integrations_run`, `LayerError` on the new keys).

- [x] **Step 3: Implement.**
  - `integrations_run.switches()`: `layers.load_user_settings()` then `layers.switch_values` over its two blocks; no cache.
  - `resolve`: `subprocess.run(["git", "remote", "get-url", "origin"], cwd=repo, env` with `GIT_TERMINAL_PROMPT=0`, `GIT_CONFIG_NOSYSTEM=1`, `timeout=10`, `capture_output=True)`; cache in a module dict keyed by `Path(repo).resolve()`; a non-zero exit, `OSError` or timeout is `origin_host=None`.
  - `load_config`: after `_build`, set `switches` from the merged `github`/`azure_devops` leaves whose `layer_origins` origin is `"user"` or the engine's (pack and starter values ignored), and `hosts = integrations_run.resolve(path.parent, forge.host, tracker.kind)` imported inside the function. A `forge.host`/`tracker.kind` value `resolve_hosts` refuses leaves `hosts = GITHUB_ONLY` (validate reports it, Task 6).

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_layers.py agentflow/tests/test_integrations_run.py agentflow/tests/test_config.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 4: `for_repo` behind the switches, and every caller passing its config

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/forge.py:148` and `agentflow/tracker.py:88` (`for_repo`)
- Modify: callers that pass no config today: `agentflow/issue_status.py:34,90,107,125`, `agentflow/intake.py:93`, `agentflow/feature_lane.py:1901`, `agentflow/graph_build.py:784`, `agentflow/graph_runs.py:87` (thread `cfg` through; `issue_status.release(run)` becomes `release(run, cfg=None)` and its callers pass theirs; `intake.gather` gains `cfg: Config | None = None`)
- Test: `agentflow/tests/test_host_seams.py` (new tests only), `agentflow/tests/test_forge.py`, `agentflow/tests/test_tracker.py`

**Interfaces:**
- Consumes: `Config.switches`, `Config.hosts`, `HostOff`, `UnbuiltTracker`, `NOT_YET_FORGE`.
- Produces: `forge.for_repo(repo, cfg)`: `cfg is None` → GitHub with default switches; `cfg.hosts.forge == "github"` and GitHub off → `HostOff("github")`; `azure_repos` with Azure off → `HostOff("azure_devops")`; `azure_repos` with Azure on → `HostError(NOT_YET_FORGE)` (A3 builds it). `tracker.for_repo`: `github` tracker → as above; `azure_boards` with Azure off → `HostOff("azure_devops")`, on → a module-level `UnbuiltTracker()` instance. Each raise happens before any import.

- [x] **Step 1: Write the failing tests:**
  - `test_host_seams.py::test_for_repo_with_github_off_imports_nothing` — in a subprocess (`sys.executable -c`), build a `Config` stand-in with `switches=Switches(False, True)`, `hosts=GITHUB_ONLY`, call `forge.for_repo` and `tracker.for_repo` catching `HostOff`, then print `"agentflow.forge_github" in sys.modules or "agentflow.tracker_github" in sys.modules`: prints `False`.
  - `test_tracker.py::test_for_repo_azure_boards` — Azure on → `isinstance(t, integrations.UnbuiltTracker)`; Azure off → `HostOff` with `.host == "azure_devops"`.
  - `test_forge.py::test_for_repo_azure_repos_not_yet` — Azure on → `HostError` with `str == NOT_YET_FORGE`; off → `HostOff`.
  - `test_forge.py::test_for_repo_default_is_github` — `for_repo(repo)` and `for_repo(repo, cfg_default)` return `forge_github.FORGE`.
  - `test_host_seams.py::test_for_repo_stays_pure` — the existing purity scan still passes over `forge.py`/`tracker.py` (no new top-level import beyond `agentflow.integrations`).

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_host_seams.py agentflow/tests/test_forge.py agentflow/tests/test_tracker.py`
Expected: FAIL.

- [x] **Step 3: Implement** the two `for_repo` bodies (import `integrations` at module level in `forge.py`/`tracker.py` only if no cycle arises — `integrations` imports `forge.HostError`, so import it inside `for_repo`), then pass `cfg` at each listed caller. `graph_runs`/`graph_build` treat `HostError` from `for_repo` as "no PR pattern" (no `pr` nodes), never a failed build.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_host_seams.py agentflow/tests/test_forge.py agentflow/tests/test_tracker.py agentflow/tests/test_issue_status.py agentflow/tests/test_feature_lane.py agentflow/tests/test_graph_context.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 5: Remove `gitops`' re-exports (section 11)

**Depends on:** none

**Files:**
- Modify: `agentflow/gitops.py:21` (drop the re-export block A1 left)
- Modify: `agentflow/tests/test_host_seams.py` (drop the `gitops.py` exception at `:52-58` and the two D8 tests from `:266`), `agentflow/tests/test_autonomy.py:100` (`MERGE_MODULES` drops `"gitops.py"`; the `- {"gitops.py", ...}` at `:113` drops it too)

**Interfaces:**
- Consumes: nothing.
- Produces: `gitops` exports no forge name (spec success criterion 8).

- [x] **Step 1: Write the failing test** `test_host_seams.py::test_gitops_reexports_nothing_from_the_forge_modules` — `ast` over `gitops.py`: no `ImportFrom` of `agentflow.forge_github` or `agentflow.forge` at module level.

- [x] **Step 2: Run it and see it fail**

Run: `PYTEST agentflow/tests/test_host_seams.py`
Expected: FAIL on the new test.

- [x] **Step 3: Remove the block, the exception and the two D8 tests; edit `MERGE_MODULES`.** Grep `agentflow/` (tests included) for `gitops\.(GhError|gh_json|_gh|pr_|check_runs_at|statuses_at|job_log|rerun_failed|create_draft_pr|update_pr_body|mark_pr_ready|MergeState)` and point any hit at `forge_github`/`forge`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_host_seams.py agentflow/tests/test_autonomy.py agentflow/tests/test_gitops.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 6: `validate` for the integrations

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/config.py` (`_Validator.integrations()`, called from `validate` after `v.workspace()`; `_Validator.add` accepts `"note"`; `v.issue_policy()`, `v.vuln()`, `v.vuln_lane()` are skipped when `cfg.switches.github` is false)
- Test: `agentflow/tests/test_config.py`

**Interfaces:**
- Consumes: `cfg.switches`, `cfg.hosts`, `parse_connections`, `match`/`match_project`/`Tie`, `pat_shaped`, `integrations_run.parked`, the C8 lines.
- Produces: the checks below, all through `Issue(level, path, message)`.

Security: `pat_shaped` runs on the pack file's mapping and the user file's mapping whatever the switches say (D10); the error names `<dotted key>` only, message `looks like an Azure DevOps personal access token; a token never goes in a config file (use token: keychain, env:NAME or file)`.

- [x] **Step 1: Write the failing tests** (each builds a temp repo with the `python` fixture pack, a user file under the test's `XDG_CONFIG_HOME`/home as `test_layers.py` does, and `origin` as needed):
  - `test_validate_pack_switch_is_personal` — pack `github: {enabled: false}` → one `warning` at `github.enabled` containing `is a personal setting`; likewise `azure_devops.connections`.
  - `test_validate_both_off` — user file with both off → `error` whose message is `BOTH_OFF`.
  - `test_validate_bad_host_keys` — `forge.host: gitlab` → error at `forge.host` listing `auto, github, azure_repos`; `tracker.kind: jira` likewise; `azure_boards.project` of 65 characters → error.
  - `test_validate_connections_shape_even_with_azure_off` — a bad `url` gives the `parse_connections` error with Azure off.
  - `test_validate_parked` — Azure Repos `origin`, Azure off → one error with `PARKED_LINE["azure_devops"]`; Azure on, no connection → `NO_CONNECTION_LINE`; two equally specific connections → an error naming `azure_devops.connections[0]` and `[1]`.
  - `test_validate_azure_repos_usable_passes` — Azure on and a matching connection → no error (D1: `validate` passes).
  - `test_validate_boards_on_github` — `tracker.kind: azure_boards` with both on: unset `azure_boards.project` → error at `azure_boards.project`; `autonomy.residual_findings` default (`issue`) → error `NOT_YET_FINDINGS` at `autonomy.residual_findings`; with `carry` → none; `issues.sync_label: agentflow` → one `note` `NOTE_NO_CARDS`, and the warning count is unchanged.
  - `test_validate_keychain_tool_missing` — Azure on, `token: keychain`, `PATH` holding neither `security` nor `secret-tool` → error at `azure_devops.connections[0].token` suggesting `env:NAME` or `file`; with Azure off → no such error.
  - `test_validate_pat_shaped_values` — a PAT-shaped string under `project.name` in the pack → error at `project.name` whose message does not contain the string; one under `azure_devops.connections[0].token` in the user file likewise.
  - `test_validate_github_off_skips_github_features` — GitHub off, Azure on: no error from `issues.*`/`vuln.*`, and one `note` saying the vuln lane, issue cards, the Dependabot sync and residual findings as GitHub issues are off.
  - `test_validate_this_repository_still_clean` — `bin/agentflow validate` equivalent over the repository's own pack (via `config.validate(load_config(...), repo)` on a copy) has 0 warnings.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_config.py -k "validate_pack_switch or both_off or bad_host or connections_shape or parked or usable_passes or boards_on_github or keychain or pat_shaped or github_off or still_clean"`
Expected: FAIL.

- [x] **Step 3: Implement `_Validator.integrations()`**, using the `workspace()` pattern at `config.py:3773` for the personal-key warning. The `flow.py` `validate` command already prints notes beside issues (`deprecation_notes`); route the new note through the same printing and keep it out of the warning count.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_config.py` then `bin/agentflow validate` (expect `0 warnings`) then `uvx ruff@0.17.4 check .`
Expected: PASS; `0 warnings`; `All checks passed!`

---

### Task 7: The `run_env` token floor (section 8)

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/run_env.py` (`TOKEN_FLOOR = frozenset({"AZURE_DEVOPS_EXT_PAT", "SYSTEM_ACCESSTOKEN"})`, `TOKEN_PREFIX = "AGENTFLOW_ADO_"`; `_scan` lists each floor name first, reason `a host token (never inherited)`, before `_protected` and `env_inherit`; `dropped` lists floor rows even when `defaults.env` names them)
- Test: `agentflow/tests/test_run_env.py`

**Interfaces:**
- Consumes: `layers.load_user_settings().azure_devops["connections"]` through `parse_connections` (well-formed entries only; a `LayerError` reading the user file drops nothing extra and never raises out of `base`).
- Produces: `run_env.floor_names(environ: Mapping[str, str]) -> set[str]`.

Security: dropping a variable reads no secret (D15), so the floor applies with Azure off.

- [x] **Step 1: Write the failing tests:**
  - `test_floor_drops_token_variables` — environ with `AZURE_DEVOPS_EXT_PAT`, `SYSTEM_ACCESSTOKEN`, `AGENTFLOW_ADO_X`, `MY_PAT` (named by a user connection `token: env:MY_PAT`, Azure off) and `KEEP=1`; `base(cfg, environ)` keeps only `KEEP` and the non-token names; `dropped` lists all four.
  - `test_floor_ignores_env_inherit` — a pack whose `defaults.env_inherit` drops nothing still drops the four.
  - `test_never_dropped_is_disjoint_from_the_floor` — `NEVER_DROPPED.isdisjoint(TOKEN_FLOOR)` and no `NEVER_DROPPED` name starts with `TOKEN_PREFIX`.
  - `test_floor_with_a_broken_user_file` — invalid user YAML: `base` still drops the three fixed names and does not raise.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_run_env.py`
Expected: FAIL.

- [x] **Step 3: Implement** in `_scan` and `dropped`.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_run_env.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 8: Tokens (`ado_auth.py`) and the fake keychain tools

**Depends on:** Task 2

**Files:**
- Create: `agentflow/ado_auth.py` (C4), `agentflow/tests/bin/security`, `agentflow/tests/bin/secret-tool` (executable Python scripts like `tests/bin/gh`)
- Test: `agentflow/tests/test_ado_auth.py`

**Interfaces:**
- Consumes: `integrations.Connection`, `forge.HostError`, `safeio.read_bytes/write_new/replace_file/remove/ensure_dir`, `pack.user_state_root()`.
- Produces: C4 exactly; `token_file(org)` is `pack.user_state_root() / "secrets" / f"ado-{org}.token"`; `_platform() -> str` (returns `sys.platform`; tests patch it).

Security (spec section 5 is the checklist): the tool is found with `shutil.which` on `PATH` only and run with `timeout=10`, `stdin` closed for reads, and a minimal env (`PATH`, `HOME`, plus `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` for `secret-tool` when set); the token is read from stdout (one trailing `\n` stripped) and written only on stdin (`security -i` line `add-generic-password -U -s agentflow-ado -a <org> -w <pat>\n`; `secret-tool store` with the PAT as stdin). `store` validates `^[A-Za-z0-9]{20,256}$` before any process or file. A token must be ASCII letters and digits only. The file source: `secrets/` created with `ensure_dir` then `os.chmod(0o700)`; the file must be a regular file (no symlink), owned by `os.getuid()`, mode exactly `0600`, at most 4096 bytes, one line. `AdoAuthError` text and `fix` name the source and the organization, never a value, a length or a prefix.

The fake tools: `security` and `secret-tool` append `{"argv": [...], "stdin": bool}` (whether stdin carried any bytes; never the bytes) as one JSON line to `$HOME/.fake-keychain/calls.jsonl`, and keep stored secrets in `$HOME/.fake-keychain/<service>-<account>` so `find-generic-password -w`/`lookup` print them and `delete-generic-password`/`clear` remove them. A missing entry exits 44 (`security`) / 1 (`secret-tool`).

- [x] **Step 1: Write the failing tests** (`HOME` monkeypatched to `tmp_path`, `PATH` to `tests/bin` plus `/usr/bin:/bin`, `fake_ado.SENTINEL`-shaped tokens written inline until Task 9 exists — use the literal 84-character `AZDO` string):
  - `test_keychain_round_trip_macos` / `test_keychain_round_trip_linux` — `store` then `token` return the PAT; `calls.jsonl` holds no argv item containing the PAT and the `store` call has `stdin: true`.
  - `test_env_source` — `env:ADO_PAT` set → its value; unset → `AdoAuthError(kind="missing")`; `store` on an env connection → `kind="env_source"` and no process ran.
  - `test_store_refuses_bad_pats` — `"short"`, `"a" * 257`, `"abc\nadd-generic-password ..."` padded to 30, a PAT with `-` or space → `kind="malformed"`, `calls.jsonl` absent.
  - `test_file_source` — `store` on a `file` connection writes mode `0600` under a `0700` `secrets/`; `token` reads it back; a second `store` replaces it and the mode stays `0600`.
  - `test_file_source_refuses` — a symlink, mode `0644`, an empty file, a 5000-byte file, a two-line file → `AdoAuthError` (`refused_file`, `empty` or `malformed`); another owner is simulated by monkeypatching `os.getuid` to return `uid + 1`.
  - `test_file_source_refuses_crlf_and_blank_lines` (Review Focus 3) — `<pat>\r\n` and `<pat>\n\n` → `kind="malformed"`, the text holds neither the PAT nor `\r`.
  - `test_no_fallback_between_sources` — a `file` connection with no file and `AZURE_DEVOPS_EXT_PAT` set raises `missing`; a keychain connection with no entry and a token file present raises `missing`.
  - `test_missing_tool` — `PATH` without the tools → `kind="no_tool"`.
  - `test_forget` — two connections of one org with `keychain`: `forget(a, remaining=[b])` → `False`, entry still there; `forget(a, remaining=[])` → `True`, entry gone; an env connection → `False` and no process.
  - `test_git_env` — `git_env(conn, "tok")` equals `{"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "http.https://dev.azure.com/contoso/.extraheader", "GIT_CONFIG_VALUE_0": "Authorization: Basic " + base64(":tok")}`; a `visualstudio.com` connection keys `http.https://contoso.visualstudio.com/.extraheader`.
  - `test_errors_hold_no_token` — for every raised `AdoAuthError` above, `str(e)`, `e.fix`, `repr(e)` and `e.args` hold no PAT.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_ado_auth.py`
Expected: FAIL, `ModuleNotFoundError: agentflow.ado_auth`.

- [x] **Step 3: Implement `ado_auth.py` and the two fake tools.**

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_ado_auth.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 9: The HTTP client (`ado_http.py`) and the fake server

**Depends on:** Task 2

**Files:**
- Create: `agentflow/ado_http.py` (C5), `agentflow/tests/fake_ado.py`
- Test: `agentflow/tests/test_ado_http.py`

**Interfaces:**
- Consumes: `integrations.Connection`, `forge.HostError`.
- Produces: C5 exactly. `fake_ado.FakeAdo` (context manager: `.url` is `http://127.0.0.1:<port>/`, `.reply(method, path, status, body=None, headers=None)` scripts one reply per `(method, path)`, `.requests` lists `{"method", "path", "query", "body", "auth": bool}`), `fake_ado.env(fake) -> dict` (`AGENTFLOW_ADO_BASE`, `AGENTFLOW_TESTING=1`), `SENTINEL`, `leaks(...)`.

Security (section 6 is the checklist): fixed origin; each path segment `quote(safe="")`; a custom `HTTPRedirectHandler` that raises `AdoError("refused")` on any 3xx; `ssl.create_default_context()`; the `Authorization` header added inside `request`; every exception text replaced by `MESSAGES[kind]`; a reply body scanned for the token and its base64 form and redacted to `[redacted]` before any of it is used in text; `raise ... from None` so no chained exception carries a header or body.

`POLICY_PATTERNS` (spec Assumption 5): case-insensitive patterns matched against a 401/403 reply's JSON `typeKey` and `message` only (never the raw body), taken from the Microsoft Learn page "Manage personal access tokens using policies" (organization and tenant PAT policies: global PATs, full-scoped PATs, maximum lifespan, leaked-token revocation). Record that page's title and URL in a comment beside the tuple, one pattern per documented refusal. A plain 401 with no such match stays `auth`. The fake replays one pattern's reply.

`Retry-After`: a whole number of seconds 0–60 waits that long; above 60 waits 60; anything else (an HTTP date, a negative, text) does not retry. One retry at most.

- [x] **Step 1: Write the failing tests:**
  - `test_url_layout` — a request to `["git", "repositories", "r"]` with `query={"x": "1"}` reaches the fake at `/contoso/Fabrikam/_apis/git/repositories/r` with `api-version=7.1&x=1`; `project=False` drops `/Fabrikam`.
  - `test_hostile_project_is_one_segment` — project `a/../b`-free but with `?`, `#`, space and `%` (allowed by `parse_connections`), and a path segment `../x`: the fake sees each as one percent-encoded segment.
  - `test_redirect_is_refused` — a 302 to a second fake → `AdoError(kind="refused", status=None)` and the second fake logged no request.
  - `test_status_kinds` — 401 → `auth`, 403 with a `POLICY_PATTERNS` body → `policy`, 404 → `not_found`, 409/412 → `conflict`, 500 → `server`; a closed port → `network`.
  - `test_retry_after_once` — 429 with `Retry-After: 0` then 200 → the 200's JSON; 429 twice → `throttled` (two requests logged, not three).
  - `test_retry_after_odd_values` (Review Focus 5) — HTTP date and `-1` → `throttled` after one request; `3600` → one sleep of 60 (monkeypatch `time.sleep` to record).
  - `test_reply_cap_and_depth` — `limit=100` with a 101-byte reply → `refused`; JSON nested 65 deep → `refused`; non-JSON → `refused`; empty 2xx → `None`.
  - `test_pages` — ten pages via `x-ms-continuationtoken` → concatenated `value`s; an eleventh continuation → `refused`; a page whose `value` is a dict → `refused`.
  - `test_errors_hold_no_token` — the fake echoes the `Authorization` header and the token in a 401 body: `str(e)`, `repr(e)`, `e.args`, `e.message` hold neither `SENTINEL` nor its base64.
  - `test_seam_rules` — `AGENTFLOW_ADO_BASE` of `http://localhost:1/`, `https://127.0.0.1:1/`, `http://10.0.0.1:1/`, `http://127.0.0.1:0/`, `http://127.0.0.1:1/x`, or any value without `AGENTFLOW_TESTING=1` → ignored (`base_url` is `https://dev.azure.com/<org>/`) and `seam_ignored()` true; the exact form with testing on → `http://127.0.0.1:<port>/<org>/`, `seam_ignored()` false; unset → false.
  - `test_body_is_json_for_post_only` — `POST` with `body={"query": "..."}` arrives with `Content-Type: application/json`; `GET` with `body` raises `ValueError` before any request.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_ado_http.py`
Expected: FAIL, `ModuleNotFoundError`.

- [x] **Step 3: Implement `fake_ado.py`, then `ado_http.py`.** The depth guard is a recursive walk after `json.loads` plus the `RecursionError` catch `backlog.py` uses.

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_ado_http.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 10: Each run records its host pair (D6, D7)

**Depends on:** Task 3

**Files:**
- Modify: `agentflow/state.py:1352` (`run_started` gains `forge=cfg.hosts.forge, tracker=cfg.hosts.tracker`), `agentflow/state.py:208` (`_on_run_started` stores `state["forge"]`, `state["tracker"]`, defaulting `"github"`), the state defaults near `:73`
- Modify: `agentflow/config_trust.py` (`run_hosts`, `pin_hosts`; `__all__`)
- Modify: the run-config load paths: `flow.py:587` (`_run_cfg`-style loader), `run_control.run_config`, `pipeline._Loop.reload` — each wraps its loaded config in `config_trust.pin_hosts(run, cfg)`
- Test: `agentflow/tests/test_pipeline.py`, `agentflow/tests/test_state.py` (whichever pins `run_started`'s fields; update only that assertion)

**Interfaces:**
- Consumes: `Config.hosts`.
- Produces: `state["forge"]`, `state["tracker"]`; `config_trust.run_hosts(run) -> Hosts` (`GITHUB_ONLY` when the event has neither field); `config_trust.pin_hosts(run, cfg) -> Config`.

- [x] **Step 1: Write the failing tests:**
  - `test_run_started_records_the_pair` — a new run of the `python` fixture pack: the `run_started` event has `forge == "github"`, `tracker == "github"`; `run.state["forge"] == "github"`.
  - `test_old_run_counts_as_github` — an `events.jsonl` whose `run_started` lacks both → `run_hosts(run) == GITHUB_ONLY`.
  - `test_resume_keeps_the_recorded_pair` — a run started with `GITHUB_ONLY`, then the pack sets `tracker.kind: azure_boards`: the config the resume path loads has `hosts == GITHUB_ONLY`.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_pipeline.py -k "pair or counts_as_github or recorded_pair"`
Expected: FAIL.

- [x] **Step 3: Implement.** Add `"forge"`, `"tracker"` to nothing in the required-fields table (old runs lack them).

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_pipeline.py agentflow/tests/test_state.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 11: Refusals at start (`run`, `explain`, `--dry-run`, `queue`, `--issue`, `init`)

**Depends on:** Task 4, Task 10

**Files:**
- Modify: `agentflow/pipeline.py` (`StartRefused`, `start_refusal`; `start` calls it first, before `_check_range`; `dry_run` prints the line and raises `StartRefused`)
- Modify: `agentflow/flow.py` (`cmd_run` and `cmd_explain`: `StartRefused` → line on stderr, exit 2; `cmd_queue` passes nothing new)
- Modify: `agentflow/module_queue.py:1183-1197` (each tick: `start_refusal(cfg, repo, {})`; when set, `say(line)` once per tick and skip `fetch_remote_branch`, `_pr_sync_if_due`, `_graph_refresh_if_due` and `queue_tick`; the worktree sweep and Task 13's sweep still run)
- Modify: `agentflow/init.py:700` (before writing anything: resolve `origin` as `integrations_run.resolve` does with `forge.host`/`tracker.kind` `auto`, and when a needed host is off print its `PARKED_LINE` and return 1)
- Test: `agentflow/tests/test_pipeline.py`, `agentflow/tests/test_module_queue.py`, `agentflow/tests/test_init.py`

**Interfaces:**
- Consumes: `integrations_run.parked`, `integrations.not_yet`, `cfg.hosts`.
- Produces: `pipeline.StartRefused(line)`, `pipeline.start_refusal(cfg, repo, params) -> str | None`.

- [x] **Step 1: Write the failing tests:**
  - `test_start_refuses_a_parked_repository` — Azure Repos `origin`, Azure off: `start` raises `StartRefused` with `.line == PARKED_LINE["azure_devops"]`; no run dir, branch, worktree or claim exists afterwards.
  - `test_start_refuses_azure_repos_with_not_yet` — Azure on and a matching connection: `.line == NOT_YET_FORGE`, nothing created.
  - `test_start_refuses_issue_on_boards` — `tracker.kind: azure_boards`, both on, `--issue 7`: `.line == NOT_YET_ISSUE`, and the fake `gh` log is empty.
  - `test_cmd_run_exit_2` — `flow.main(["run", "feature", "--module", "x"])` in the parked repo returns 2 with the line on stderr; `--dry-run` and `explain feature --module x` likewise.
  - `test_explain_unchanged_for_github` — explain on the fixture pack with default switches equals the golden file (existing test, re-run).
  - `test_queue_tick_skips_a_parked_repository` — `run_queue(..., once=True)` with GitHub off on a GitHub repository: the log holds the parked line once, `start` was never called, `fetch_remote_branch` was never called.
  - `test_init_stops_when_the_host_is_off` — `init` in a repository with an Azure `origin` and Azure off prints `PARKED_LINE["azure_devops"]`, returns 1 and writes no `.agentflow/`.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_pipeline.py agentflow/tests/test_module_queue.py agentflow/tests/test_init.py -k "refuse or exit_2 or parked or host_is_off"`
Expected: FAIL.

- [x] **Step 3: Implement.**

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_pipeline.py agentflow/tests/test_module_queue.py agentflow/tests/test_init.py agentflow/tests/test_explain_golden.py` then `git diff --exit-code main -- agentflow/tests/fixtures/explain/` then `uvx ruff@0.17.4 check .`
Expected: PASS; no diff; `All checks passed!`

---

### Task 12: The `host_disabled` hold (`host_lane.py`)

**Depends on:** Task 10

**Files:**
- Create: `agentflow/host_lane.py` (`HostLane`)
- Modify: `agentflow/lanes.py:722` (`Executor` gains `HostLane`), `agentflow/lanes.py:1010` (before `self.govern`, same condition: `if not self.hold_for_hosts(sr.phase.name): return "stopped"`), `agentflow/flow_control.py:246` (`_dispatch`: for `step.type in ("agent", "gate", "finish", "ci")`, `if not self.hold_for_hosts(phase.name): return "stopped", False` before the handler), `agentflow/pipeline.py:490` (before the triage `govern`)
- Modify: `agentflow/state.py:1154` (no new required field: `run_held` keeps `("key", "reason", "until")`; the reducer keeps `host`)
- Test: new `agentflow/tests/test_host_lane.py`

**Interfaces:**
- Consumes: `config_trust.run_hosts(run)`, `integrations.needs`, `integrations_run.switches`, `governor.POLL_S`, `GovernorLane._governor_sleep`.
- Produces: `HostLane.hold_for_hosts(phase: str) -> bool` — True to go on; False only when paused or cancelled while held. Never raises. Emits `run_held(key=f"{phase}/host", reason="host_disabled", host=<first off host in HOSTS order>, until=<ISO now>)` once per hold and `run_hold_ended(key=...)` in `finally`. Notifies once with `notify_run(cfg, run, f"{key} is held: {line}; it carries on by itself.")` using the host's `PARKED_LINE`.

- [x] **Step 1: Write the failing tests** (a minimal executor stand-in with `run`, `cfg`; `governor.POLL_S` monkeypatched to `0.01`; `integrations_run.switches` monkeypatched to a sequence):
  - `test_no_hold_when_the_hosts_are_on` — returns True, no event.
  - `test_hold_until_the_host_is_back` — switches `[off, off, on]`: one `run_held` with `reason == "host_disabled"`, `host == "github"`, `key == "build/host"`, then one `run_hold_ended`, returns True.
  - `test_hold_takes_no_run_cap_slot` — `run_cap.working` monkeypatched to record entries: none while held (the hold sits before `lanes._loop`'s `run_cap.working`).
  - `test_hold_ends_on_cancel` — the run is cancelled during the hold → False, `run_hold_ended` recorded.
  - `test_hold_fails_open_on_a_broken_user_file` (Review Focus 1) — `switches` raises `layers.LayerError` → True, no `runner_error`, and if a hold had begun, `run_hold_ended` is recorded.
  - `test_old_run_needs_github_only` — a run with no pair is held only for GitHub.

- [x] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_host_lane.py`
Expected: FAIL, `ModuleNotFoundError`.

- [x] **Step 3: Implement `HostLane` and wire the three call sites.**

- [x] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_host_lane.py agentflow/tests/test_pipeline.py agentflow/tests/test_governor.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 13: Owed writes, `tracker_unsupported` and the sweep

**Depends on:** Task 4, Task 10

**Files:**
- Modify: `agentflow/claim_sync.py:334` (`release_run`: run forge `github` and GitHub off → `host_write_pending(host="github", what="claim_release", target=item)`, no push; `release_merged` with GitHub off does nothing)
- Modify: `agentflow/issue_status.py` (`release(run, cfg)`: GitHub tracker and GitHub off → `host_write_pending(host="github", what="issue_label_remove", target=number)`; `mark`/`link`/`release` with an `UnbuiltTracker` → one `tracker_unsupported(tracker="azure_boards", what=<method>)` per run, no call)
- Modify: `agentflow/integrations_run.py` (`settle_pending(cfg, repo)`, `pending_writes(repo)`)
- Modify: `agentflow/state.py:1154` (required fields: `host_write_pending`, `host_write_done`: `("host", "what", "target")`; `host_write_failed`: `("host", "what", "target", "reason")`; `tracker_unsupported`: `("tracker", "what")`)
- Modify: `agentflow/module_queue.py` (a `_settle_owed(cfg, repo, say)` beside `_sweep_worktrees`, called every tick), `agentflow/dashboard.py:752` (`_refresh` calls `integrations_run.settle_pending` in its own `try`)
- Test: `agentflow/tests/test_issue_status.py`, `agentflow/tests/test_integrations_run.py`

**Interfaces:**
- Consumes: `integrations.pending`, `integrations_run.switches`, `config_trust.run_hosts`, `claims.release`, `tracker.for_repo`, `state.list_runs`.
- Produces: `settle_pending(cfg, repo) -> None` (never raises): takes `runs/host_writes.lock` non-blocking (skip the pass when held), and for each pending write whose host is on, does it (`claim_release` through `claims.release`; `issue_label_remove` through `tracker.for_repo(repo, cfg).remove_label`) and records `host_write_done`, or `host_write_failed(reason=<fixed text per exception class>)` at most once per hour per `(host, what, target)`. `pending_writes(repo) -> list[(run_id, event)]`.

- [ ] **Step 1: Write the failing tests:**
  - `test_cancel_with_github_off_owes_the_claim_release` — a backlog run holding a claim, GitHub turned off, `run_control.cancel`: `host_write_pending(host="github", what="claim_release", target=<item>)`, the claim ref still on the bare `origin`, fake `gh` log empty.
  - `test_release_label_owed` — a run with `issue_marked`, ended with GitHub off: `host_write_pending(what="issue_label_remove", target="7")`, no `gh` call.
  - `test_sweep_settles_after_switch_on` — GitHub back on, `settle_pending`: the claim ref is gone, the fake `gh` logged one `issue edit 7 --remove-label`, two `host_write_done`; a second sweep does nothing.
  - `test_sweep_failure_is_recorded_hourly` — the fake `gh` fails: one `host_write_failed`; a second sweep within the hour adds none; past an hour (monkeypatched clock) adds one.
  - `test_sweep_lock_is_non_blocking` — with `host_writes.lock` held by another holder, `settle_pending` returns at once and records nothing.
  - `test_tracker_unsupported_once` — a run on `Hosts("github","azure_boards")` with `--issue 7`-free params but an `issue` param injected: `mark` then `link` record exactly one `tracker_unsupported(what="add_label")` and the fake `gh` logged nothing.
  - `test_pending_writes_lists_archived_runs` — an archived run's pending write is listed.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_issue_status.py agentflow/tests/test_integrations_run.py -k "owe or owed or sweep or unsupported or pending_writes"`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_issue_status.py agentflow/tests/test_integrations_run.py agentflow/tests/test_claim_runs.py agentflow/tests/test_module_queue.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 14: `doctor` (section 9)

**Depends on:** Task 8, Task 9, Task 13

**Files:**
- Modify: `agentflow/doctor.py:469` (`run_checks`), new functions `_integrations_check`, `gh_sign_in`, `ado_needed_scopes`, `ado_valid_row`, `ado_scope_rows`, `_ado_checks`, `_owed_checks`
- Test: `agentflow/tests/test_doctor.py`

**Interfaces:**
- Consumes: `integrations_run.parked`, `connection_for`, `pending_writes`, `switches`; `ado_auth.token/git_env`; `ado_http.request/seam_ignored/AdoError`; `fake_ado`.
- Produces: the shared interfaces listed above. `run_checks` order: `integrations` first (`ok` with `forge github, tracker github`, or `fail` with the parked line as detail); the GitHub checks (`_gh_check`, `_gh_fields_check`, `_dependabot_check`, `_dependency_review_check`, `_merge_method_check`) only when GitHub is on and `"github" in needs(cfg.hosts)`; `_ado_checks` only when Azure is on and `"azure_devops"` is needed (imports `ado_auth`/`ado_http` inside); then one `warn` per pending owed write (`owed write`, detail e.g. `issue #12 is still labelled as taken`, fix `turn GitHub on to release it`); then everything else unchanged. `ado test seam` is a `warn` whenever `ado_http.seam_ignored()` with Azure on.

Rows (names exact): `ado connection`, `ado token`, `ado token valid` (`GET _apis/connectionData`, `project=False`; a `policy` `AdoError` → `fail` naming the organization's PAT policy), `ado scopes` (one row per needed scope: Code `GET git/repositories/{repo}` with `origin`'s repository, Build `GET build/builds` with `$top=1`, Work Items `POST wit/wiql` `{"query": "SELECT [System.Id] FROM WorkItems WHERE [System.Id] = 0"}`; `auth` → `fail` "missing the <scope> scope"), `ado git auth` (`git ls-remote origin HEAD` through `run_bounded` with `GIT_TERMINAL_PROMPT=0`, plus `ado_auth.git_env` for `git_auth: pat`; failure with `credential_manager` → fix suggests `git_auth: pat`). A failed earlier row skips the later ones (no token → no request).

Security: no row's detail or fix holds a token; the `ls-remote` argv never holds it (env only).

- [ ] **Step 1: Write the failing tests** (Azure tests use `fake_ado.FakeAdo`, an `env:` connection carrying `SENTINEL`, and an Azure `origin` whose `ls-remote` is served by a local bare repo through `url.<fake>.insteadOf` in the test repo's config):
  - `test_doctor_green_against_the_fake` — every `ado *` row `ok`; the fake logged `connectionData`, `git/repositories/r`, `build/builds`; `integrations` row `ok` with `forge azure_repos, tracker azure_boards`.
  - `test_doctor_names_a_missing_scope` — parametrised Code/Build/Work Items each answered 401 → that row `fail` naming the scope.
  - `test_doctor_names_a_policy_refusal` — `connectionData` 403 with a `POLICY_PATTERNS` body → `ado token valid` `fail` whose detail names a policy.
  - `test_doctor_git_auth_pat_by_env_only` — `git_auth: pat`: the `ls-remote` subprocess's argv (patched `run_bounded` recording) holds no token and its env holds `GIT_CONFIG_VALUE_0`.
  - `test_doctor_skips_gh_when_github_is_off_or_unneeded` — GitHub off: no `gh` row and the fake `gh` log empty; GitHub on with an Azure-only repository: likewise.
  - `test_doctor_parked_row` — Azure Repos repository, Azure off → `integrations` `fail` with `PARKED_LINE["azure_devops"]`; no `ado *` row and `ado_http` not imported (subprocess check).
  - `test_doctor_seam_ignored_warning` — `AGENTFLOW_ADO_BASE=http://localhost:1/` → `ado test seam` `warn`.
  - `test_doctor_lists_owed_writes` — one pending `issue_label_remove` → one `warn` whose fix says to turn GitHub on.
  - `test_doctor_default_rows_unchanged` — with default switches on the `python` fixture pack, the check names after `integrations` equal today's list.
  - `test_doctor_never_prints_the_token` — `fake_ado.leaks([], [doctor.render(checks)])` is empty.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_doctor.py`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_doctor.py agentflow/tests/test_host_seams.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 15: Settings: the Integrations section, the connections field, protected keys

**Depends on:** Task 6

**Files:**
- Modify: `agentflow/config_edit.py:72` (`_PROTECTED_KEYS` gains `"forge.host"`, `"tracker.kind"`, `"azure_boards.project"`), `:1102` (`_USER_SECTIONS` gains `("Integrations", "Which hosts this machine uses; a change takes effect at the next command, with no restart.", [(("github","enabled"), "GitHub", {"kind": "bool"}), (("azure_devops","enabled"), "Azure DevOps", {"kind": "bool"}), (("azure_devops","connections"), "Azure DevOps connections", {"kind": "records", "fields": ["url", "token", "git_auth"], "max": 32})])`), `propose_user:1329` (a `records` value must be a list of mappings with only those keys, checked by `parse_connections`; a `BOTH_OFF` candidate raises `Refused(BOTH_OFF)`; a PAT-shaped value anywhere in the candidate raises `Refused` naming the key)
- Test: `agentflow/tests/test_config_edit.py`

**Interfaces:**
- Consumes: `parse_connections`, `pat_shaped`, `BOTH_OFF`, `layers.switch_values`.
- Produces: `USER_FIELD_KEYS` holding the three keys; the `records` field kind in `user_form_fields()`'s catalog.

- [ ] **Step 1: Write the failing tests:**
  - `test_user_toggle_github_and_azure` — `propose_user` with `github.enabled: false` (Azure on) writes the key; `azure_devops.enabled: true` likewise.
  - `test_user_both_off_refused` — a change turning the last host off raises `Refused` whose text is `BOTH_OFF`; the file is unchanged.
  - `test_user_connections_field` — a valid list saves; an invalid `url` raises `Refused` naming `azure_devops.connections[0].url` and not echoing past 80 characters; 33 entries refused; an extra key `pat` refused; a PAT-shaped `token` refused without the value in the text.
  - `test_pack_form_refuses_host_keys` — the pack form's propose with `forge.host`, `tracker.kind` or `azure_boards.project` raises `Refused` (protected).

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_config_edit.py -k "toggle or both_off or connections_field or host_keys"`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_config_edit.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 16: Dashboard read side, hidden GitHub parts and the Start refusal

**Depends on:** Task 11, Task 13, Task 14, Task 15

**Files:**
- Modify: `agentflow/dashboard.py` (`/api/info` at `:1075` adds `"integrations": {"github": bool, "azure_devops": bool}` from `integrations_run.switches()` per request — on a `LayerError`, the engine defaults; `GET /api/user-config` at `:1002` adds `integrations_view.user_status(...)`; `/api/backlog` adds `"parked"` and, with GitHub off, drops the cards `backlog.sync_issues` made; `/api/backlog/file` op `add_issue` with GitHub off → 404 `not found`; `/api/backlog/start` → 409 `{"error": line}` when `pipeline.start_refusal(ctx.cfg, ctx.repo, params)` is set, before `begin_start`; `_refresh` with GitHub off calls neither `sync_issues` nor `sync_alerts` nor `backlog.refresh`'s issue part)
- Modify: `agentflow/repo_context.py:293` (`repos_view` rows add `"parked": str | None`, `"hosts": {"forge", "tracker"} | None` for a repository that is not live)
- Create: `agentflow/integrations_view.py` (part 1: `user_status(switches, connections, log_lines, gh) -> dict` builds C7's `integrations` object; `log_path()`, `read_log() -> list[dict]` skipping unparsable lines)
- Test: `agentflow/tests/test_dashboard.py`, `agentflow/tests/test_repo_context.py`

**Interfaces:**
- Consumes: `integrations_run.switches/parked`, `pipeline.start_refusal`, `doctor.gh_sign_in`, `parse_connections`.
- Produces: C7's read answers; `integrations_view.user_status`, `log_path`, `read_log`.

- [ ] **Step 1: Write the failing tests:**
  - `test_info_carries_integrations` — `GET /api/info` → `"integrations": {"github": true, "azure_devops": false}`; after the user file turns Azure on, the next request says `true` with no restart.
  - `test_repos_rows_parked_and_hosts` — an Azure Repos repository with Azure off → `parked == PARKED_LINE["azure_devops"]`, `hosts == {"forge": "azure_repos", "tracker": "azure_boards"}`; a GitHub one → `parked is None`.
  - `test_backlog_parked` — `/api/backlog` → `"parked"` equals the same value.
  - `test_start_refused_409` — Start on a parked repository → 409 `{"error": PARKED_LINE[...]}` and no run; on a usable Azure Repos one → 409 `NOT_YET_FORGE`.
  - `test_user_config_integrations_object` — GitHub on: `integrations.github.gh` is one of `signed_in | signed_out | no_gh`; GitHub off: `null` and the fake `gh` logged nothing; Azure off: `connections == []`; Azure on: one `ConnectionStatus` per connection, `stored`/`checked_at`/`scopes` from the newest `integrations.log` line of that organization, never a keychain read (fake keychain `calls.jsonl` absent).
  - `test_github_off_hides_github_parts` — GitHub off: `_refresh` logs no `gh` call; `/api/backlog` holds no issue card; `add_issue` → 404.
  - `test_refresh_with_github_off_imports_no_github_module` — in a subprocess: load the dashboard server for a repository with GitHub off, run `refresh_once`, `status`, `/api/info`: `forge_github`/`tracker_github` not in `sys.modules`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_dashboard.py agentflow/tests/test_repo_context.py -k "integrations or parked or start_refused or github_off"`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_dashboard.py agentflow/tests/test_repo_context.py agentflow/tests/test_workspace_view.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 17: The three Azure routes and `integrations.log`

**Depends on:** Task 16

**Files:**
- Modify: `agentflow/dashboard.py:220` (`USER_ROUTES` gains `/api/user-config/azure/test`, `/api/user-config/azure/token`, `/api/user-config/azure/remove`; `POST` only; each answers 404 `not found` with Azure off, read per request, before reading the body; a `GET` is 404)
- Modify: `agentflow/integrations_view.py` (part 2: `parse_body(raw: bytes, keys: dict[str, type], required: set[str]) -> dict` — at most 4096 bytes, a JSON object, only the listed keys with their types, else `BadRequest` with a fixed text; `azure_test(body) -> (int, dict)`; `azure_token(body, repos) -> (int, dict)`; `azure_remove(body, save) -> (int, dict)`; `append_log(event: str, org: str, **fields)` through `safeio.open_append`)
- Test: `agentflow/tests/test_dashboard.py`

**Interfaces:**
- Consumes: `ado_auth.token/store/forget/AdoAuthError`, `doctor.ado_valid_row/ado_scope_rows/ado_needed_scopes`, `integrations_run.connection_for`, `config_edit.propose_user/save_user` (through the dashboard's existing user-save path, so `base_sha256`, validation and the rescan answer apply).
- Produces: C7's three routes, exactly (bodies, answers, status codes). The pass rule of `/token`: `connectionData` ok and no failed scope row among the scopes a live workspace repository matched to this connection needs (`ado_needed_scopes(ctx.cfg.hosts)` over `snap.repos` whose `connection_for` gives this connection's `(org, project)`); an organization-only connection: `connectionData` alone, with one `warn` `ado scopes` row `checked per repository by doctor`. A test of the stored token appends `ado_connection_tested` (`ok`, `scopes`); a pasted PAT's test appends nothing; a store appends `ado_token_replaced` (`scopes`); a remove appends `ado_token_removed`.

Security: the routes keep the dashboard token and same-site check (`_allowed`), never log a request body, never answer a token, its length or prefix; a `url` is matched by `parse_connections`' `(org, project)`, never joined to a path; a pasted PAT lives only in the handler's locals.

- [ ] **Step 1: Write the failing tests** (`FakeAdo`, fake keychain, `SENTINEL` as the PAT):
  - `test_azure_routes_need_the_token_and_same_site` — no `X-Agentflow-Token` → 403; a foreign `Origin` → 403.
  - `test_azure_routes_404_with_azure_off` — each route → 404 `not found`; `GET` → 404.
  - `test_body_limits` — 4097 bytes, a non-object, an unknown key, `pat: 5` → 400 with a fixed text not containing the value.
  - `test_test_route_rows` — a project connection with a pasted PAT → `ok: true`, rows `ado token valid` + three `ado scopes`; an org-only one → one `warn` row `checked per repository by doctor`; no row and no log line holds `SENTINEL`; no `integrations.log` line for a pasted PAT; a stored-token test appends `ado_connection_tested`.
  - `test_token_stored_only_after_a_pass` — Code answered 401 for a connection a live Azure Repos repository matches → 400 `the token did not pass; nothing was stored` with `checks`, keychain untouched; all green → 200 `stored: true`, keychain holds it, `ado_token_replaced` appended.
  - `test_token_route_tool_errors` — an `env:` connection → 409 with the `env_source` fix; no tool → 409 `no_tool`.
  - `test_remove_needs_confirm` — no `confirm: true` → 400; unknown URL → 400; with both → 200, connection gone from the user file, `token_forgotten: true`, `ado_token_removed` appended.
  - `test_remove_with_a_stale_hash_forgets_nothing` (Review Focus 4) — a stale `base_sha256` → 409, user file unchanged, the fake keychain entry still present.
  - `test_remove_forget_failure_still_saves` — `forget` raising `tool_failed` → 200, `token_forgotten: false`, `error` holding the fix.
  - `test_no_route_leaks` — `fake_ado.leaks([state_root], [all reply bodies, dashboard stderr])` is empty.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_dashboard.py -k "azure or remove or token_stored or body_limits"`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_dashboard.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 18: The page: Integrations toggles, the Azure panel, badges, hidden links

**Depends on:** Task 17

**Files:**
- Modify: `agentflow/dashboard_ui/user_settings.js` (the Integrations section renders the two toggles; turning Azure on for the first time opens the connection form; the Azure DevOps panel, shown only when `/api/info`'s `integrations.azure_devops`: the connections list from `integrations.azure_devops.connections` with "a token is stored, last checked <date>, scopes OK", Add/Edit through the `records` field, Test, Save token, Remove with a confirm dialog; the PAT `<input type="password" autocomplete="off">` is never set from a reply and is cleared after each request)
- Modify: `agentflow/dashboard_ui/repos.js` (a `needs … (off)` badge from `/api/repos`' `parked`), `agentflow/dashboard_ui/board.js` (the Backlog's parked banner from `/api/backlog`'s `parked`; Start disabled with the line as its title), `agentflow/dashboard_ui/run.js` (a run's PR URL drawn as text, not a link, when `integrations.github` is false)
- Test: `agentflow/tests/test_dashboard_js.py`

**Interfaces:**
- Consumes: C7's answers.
- Produces: no new route or key.

- [ ] **Step 1: Write the failing tests** in `test_dashboard_js.py` (its existing node/static style):
  - `test_pat_field_is_write_only` — no assignment to the PAT input's `value` from any response object; the field is cleared after `fetch` resolves; the page never logs the field.
  - `test_panel_hidden_with_azure_off` — with `integrations.azure_devops: false` the panel is not rendered.
  - `test_labels_are_text` — the new code sets text with `textContent` only (the file scan for `innerHTML` and the like passes).
  - `test_pr_link_text_when_github_off` — with `integrations.github: false` the PR URL renders inside a text node, no `<a>`.
  - `test_parked_badge` — a row with `parked` set shows the badge text `needs Azure DevOps (off)` / `needs GitHub (off)`.

- [ ] **Step 2: Run them and see them fail**

Run: `PYTEST agentflow/tests/test_dashboard_js.py`
Expected: FAIL.

- [ ] **Step 3: Implement.**

- [ ] **Step 4: Run the tests and see them pass**

Run: `PYTEST agentflow/tests/test_dashboard_js.py` then `uvx ruff@0.17.4 check .`
Expected: PASS; `All checks passed!`

---

### Task 19: The four rows of the switch table, mid-run, and the sentinel (`test_switches.py`)

**Depends on:** Task 12, Task 14, Task 17

**Files:**
- Create: `agentflow/tests/test_switches.py`
- Fix only what these tests find, in the module that owns it.

**Interfaces:**
- Consumes: everything above; `fake_agent.py`, `tests/bin/gh`, `fake_ado.FakeAdo`, `fake_ado.leaks`.
- Produces: the spec's acceptance tests (success criteria 1–5).

- [ ] **Step 1: Write the tests** (spec "Testing strategy: test_switches.py"):
  - `test_github_on_azure_off_full_lane` — a full `feature` lane on the `python` fixture pack with `fake_agent.py` and the fake `gh`, run in a subprocess that prints `sorted(m for m in sys.modules if m in ("agentflow.ado_http", "agentflow.ado_auth"))` at the end: `[]`; a `FakeAdo` started for the test logged no request.
  - `test_github_on_azure_off_parks_azure_repos` — one `validate` error, one failing `doctor` row, and `run`, `queue` (once) and dashboard Start refuse with `PARKED_LINE["azure_devops"]`.
  - `test_github_off_azure_on` — a GitHub repository is parked; an Azure Repos repository passes `validate` and `doctor` against `FakeAdo`, and its start is refused with `NOT_YET_FORGE`; across `validate`, `doctor`, `status`, a `queue` tick, a dashboard refresh and that refused start (one subprocess), the fake `gh` log is empty and `forge_github`/`tracker_github` are not in `sys.modules`.
  - `test_both_on_boards_tracker` — a GitHub repository with `tracker.kind: azure_boards`, `azure_boards.project` matching a connection and `autonomy.residual_findings: carry` runs a full feature lane on the fake `gh`, records `tracker_unsupported` once (with an issue number in its params), has no `Closes`/`Refs` line in its PR body, and `--issue 7` is refused with `NOT_YET_ISSUE`.
  - `test_both_off_refused` — `validate` reports `BOTH_OFF`; `propose_user` refuses the save.
  - `test_mid_run_hold_and_resume` — GitHub turned off before the `build` phase's first step: `run_held(reason="host_disabled")`, no run-cap slot; turned on: `run_hold_ended`, the run finishes.
  - `test_cancel_while_off_then_sweep` — cancel with GitHub off → `host_write_pending(claim_release)`; GitHub on and `settle_pending` → `host_write_done`.
  - `test_sentinel_never_leaks` — after the Azure tests above, `fake_ado.leaks([run dir, state dir], [every recorded argv from gh.jsonl and calls.jsonl, the env `fake_agent.py` recorded, a gate's env dump])` is empty (the gate is a `python -c` that writes `os.environ` to a file in the run's workspace).

- [ ] **Step 2: Run them**

Run: `PYTEST agentflow/tests/test_switches.py`
Expected: PASS (fix the owning module for any failure, re-running that module's tests too).

- [ ] **Step 3: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

---

### Task 20: Docs, changelog and version

**Depends on:** Task 19

**Files:**
- Modify: `ARCHITECTURES.md` (module map and reference table: `integrations.py`, `integrations_run.py`, `host_lane.py`, `ado_auth.py`, `ado_http.py`, `integrations_view.py`; the switches, parking and the `host_disabled` hold in the run lifecycle)
- Modify: `CLAUDE.md` (engine architecture: one paragraph naming the same modules, the switches and parking; the host-seams paragraph says `gitops.py` no longer re-exports; **do not touch** the security-overlay invariant line)
- Modify: `docs/agentflow-playbook.md` §14 (one line per key: `github.enabled`, `azure_devops.enabled`, `azure_devops.connections`, `forge.host`, `tracker.kind`, `azure_boards.project`), §12 (parked repository, `host_disabled` hold, owed writes), §13 (turning Azure DevOps on: switch, connection, token, `doctor`)
- Modify: `CHANGELOG.md` (under a new `## [3.63] - <today>`: one `Added` line (switches, connections, tokens, the HTTP client, doctor's Azure checks), one `Changed` line (`run_started` carries `forge` and `tracker`), one `Removed` line (`gitops`' re-exports of the forge modules); then a fresh empty `## [Unreleased]`)
- Modify: `pyproject.toml` `version = "3.63"`, `agentflow/pack.py:27` `ENGINE_VERSION = "3.63"` (past `main` if it moved)

- [ ] **Step 1: Make the edits.**

- [ ] **Step 2: Verify**

Run: `PYTEST agentflow/tests/test_packaging.py agentflow/tests/test_portability.py`, then `git diff --exit-code main -- agentflow/tests/fixtures/explain/`, then `bin/agentflow validate` (expect `0 warnings`), then `uvx ruff@0.17.4 check .`
Expected: PASS; no diff; `0 warnings`; `All checks passed!`

---

## Human follow-up (D20)

A human adds, by hand on `main` or on this branch before the PR merges, to `.agentflow/config.yaml` `overlays.security.when_paths`:

```yaml
      - agentflow/forge*.py
      - agentflow/tracker*.py
      - agentflow/ado_*.py
      - agentflow/integrations*.py
```

and adds the same four globs to CLAUDE.md's invariant that lists the security overlay's paths. No task of this plan edits either; the PR body lists these lines.

## Spec coverage

| Spec | Task |
|---|---|
| §1 switches, D4, proposal D22–D25 | 3, 6, 15 |
| §2 hosts, needs, verdict, `for_repo`, D6, D7 | 1, 3, 4, 10 |
| §3 D1, D2, D8, D19 | 1, 4, 6, 11, 13, 19 |
| §4 connections, D9, D10, D18 | 2, 3, 6 |
| §5 `ado_auth`, D11, D12 | 8 |
| §6 `ado_http` | 9 |
| §7 start, `init`, hold (D13), owed writes (D14), absence (proposal D24) | 11, 12, 13, 16, 19 |
| §8 `run_env` floor, D15 | 7 |
| §9 doctor, D16 | 14 |
| §10 dashboard, D3, D21, C7 | 15, 16, 17, 18 |
| §11 `gitops` re-exports | 5 |
| §12 docs, changelog, version, D20 | 20, Human follow-up |
| C6 events | 10, 12, 13 |
| C9 test seams | 9 |
