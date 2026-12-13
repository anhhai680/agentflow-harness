# GitHub Enterprise E5 (docs) Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use subagent-driven-development (recommended) or executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Document GitHub Enterprise (E1–E4, already merged) for operators and contributors: a playbook §20, a `github-enterprise` feature-map entry, the GHE modules in `ARCHITECTURES.md` §5/§6.2, the `CLAUDE.md` seam and switch lines, the changelog and the version bump.

**Architecture:** Docs only, plus one new test file, `agentflow/tests/test_ghe_docs.py`, that pins the docs to the engine: it imports the engine's own message constants (`integrations.*`, `ghe_auth.KEYCHAIN_SERVICE`) and the seam test's `ALLOWED` set, so a later wording change in code fails the docs test instead of leaving the docs stale. No engine module, prompt, skill or config key changes.

**Tech Stack:** Markdown; Python 3.12 + pytest for the docs tests (stdlib only in the test: `re`, `pathlib`).

**Spec:** `docs/specs/agentflow-github-enterprise-proposal.md` (approved). Sections used: Design §1–§7, Contracts C6/C8/C9/C11, Testing strategy, Rollout row E5, Boundaries, Out of scope, Decisions D1–D17.

## Global Constraints

- Rollout E5, done when: "`test_feature_map.py` passes; playbook covers a mixed workspace".
- Docs carry: "playbook §14 lines, a new playbook §20 "GitHub Enterprise", a `github-enterprise` feature-map entry, `CHANGELOG.md`, `ARCHITECTURES.md` §5 module map".
- A feature's id never changes once it is on `main`: the new id is exactly `github-enterprise`.
- A feature map **See it work:** line must be safe to run unattended (no git/GitHub write, no run, no model).
- Boundaries, Never: "store a GHE token in YAML, argv, `.git/config`, an event, a log or a prompt". The docs never show a token value or a command line that carries one.
- No engine code change: `agentflow/*.py`, `agentflow/prompts/*`, `agentflow/skills/*`, `agentflow/dashboard_ui/*` and `agentflow/defaults/*` stay untouched (so no `pack_fix.py` `Retired` entry and no new config key obligations).
- `agentflow/tests/fixtures/explain/*.txt` and `.agentflow/**` are never touched.
- Every source file under 1,000 lines; `uvx ruff@0.17.4 check .` prints `All checks passed!`; no new `# noqa`.
- Version: `3.82` → `3.83` in `pyproject.toml` and `agentflow/pack.py` `ENGINE_VERSION` (bump past `main` again if `main` moved on).
- Every fact written in the docs is checked against the code at this branch's base (E1–E4 are merged); where this plan and the code disagree, the code wins and the docs describe the code.

### Decision taken in this plan (a spec conflict, settled by the contract)

Rollout row E5 says "`CLAUDE.md` seam line (`ghe_auth.py` may run `gh`)". Contract C6 says `ghe_auth.token` "Never falls back, never runs gh", D2 says "no `gh` source and no fallback to `gh auth token`", and the merged code agrees: `ghe_auth.py` runs only the keychain tool, and `test_host_seams.ALLOWED` is `{"forge_github.py", "tracker_github.py", "vuln.py", "doctor.py", "github_auth.py"}`. The approved contract and decision win over the rollout parenthetical: `CLAUDE.md` states that `ghe_auth.py` never runs `gh` and builds the GHE call's environment (`gh_env`). `ALLOWED` is not changed. The same edit fixes the stale sentence "Only `vuln.py` and `doctor.py` may also run `gh`", which omits `github_auth.py`.

## File Structure

No new package: E5 is the docs slice of an existing module, so there is nothing to design with `codebase-design`.

| File | Change | Responsibility |
|---|---|---|
| `agentflow/tests/test_ghe_docs.py` | Create (Task 1; Tasks 2 and 3 add tests) | Pins the four docs to the engine's constants and seam set. Imports `agentflow.integrations`, `agentflow.ghe_auth` (only its constant) and `test_host_seams` (the `ALLOWED` set). Imported by nothing. About 150 lines. |
| `docs/agentflow-playbook.md` | Modify: new `## 20. GitHub Enterprise` at the end (after §19, currently the last chapter, line 2191); the two §14 lines `github_enterprise.enabled` (line 889) and `github_enterprise.connections` (line 890); one pointer sentence in §19 part 10 (line 2274) | Operator guide |
| `docs/feature-map.md` | Modify: new `### \`github-enterprise\`` in `## Hosts and lanes` after `github-https` (line 225–230); `host-badges` (line 161–166) names the `GitHub Enterprise` label | Feature index |
| `ARCHITECTURES.md` | Modify: §5.1 rows at lines 304 (`forge.py`), 307 (`integrations.py`), 311 (`integrations_view.py`), a new GHE row after line 308 (`github_auth.py`); §6.2 line 459 | Contributor map |
| `CLAUDE.md` | Modify: "Where to read more" playbook line (§ list), "Seam rules" bullets (lines 86–87) | Agent rules |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | Modify (Task 4) | Release record and version |

Shared test helper (Task 1 defines it, Tasks 2–3 reuse it):

```python
REPO = Path(__file__).resolve().parents[2]
def _between(text: str, start: str, end: str | None) -> str:
    """The text from the line that starts with `start` up to (not including) the next line that starts with `end`
    (to the end of `text` when `end` is None). Fails the test with `start` in the message when `start` is absent."""
```

## Review Focus

1. **A documented fact the code does not have** (a keychain flag, a row name, a fine-grained permission list, a fix line). Expect every command, row and message in §20 to match the merged code; the tests import the engine's constants for the message lines and row names, and the implementer reads `ghe_auth.store`/`_keychain_get` and `doctor.py`'s `ghe` rows before writing those parts (Task 1).
2. **A keychain command that puts the token on the command line** (shell history, `ps`). Expect the store commands to prompt for the token; Task 1's `test_ghe_chapter_never_shows_a_token` refuses token-shaped strings and a `-w <value>` form.
3. **The mixed-workspace table wrong for a combination**, especially GHE code + Azure Boards (needs both `github_enterprise` and `azure_devops` on) and all-off (refused). Expect the exact 8-row table in Task 1; `test_ghe_mixed_workspace_table_has_every_combination` pins it.
4. **A feature-map Dashboard line that names `tab:settings`**, which `settings` already owns, making the tab owned twice. Expect no tab token on the new entry's Dashboard line; `test_feature_map.py` (Task 2) catches it.
5. **A §14 edit that drops a key's backticked name or the `Protected.` marker**, breaking `test_invariants.py`'s pack-reference check. Expect both lines to keep their `- \`github_enterprise.…\`:` prefix and closing marker; Task 1 runs `test_invariants.py`.

---

### Task 1: Playbook §20 "GitHub Enterprise" and the current §14 lines

**Depends on:** none

**Files:**
- Create: `agentflow/tests/test_ghe_docs.py`
- Modify: `docs/agentflow-playbook.md` (§14 lines 889–890; §19 part 10 at line 2274; append `## 20. GitHub Enterprise`)

**Interfaces:**
- Consumes: `integrations.PARKED_LINE["github_enterprise"]`, `integrations.NO_GHE_CONNECTION_LINE`, `integrations.BOTH_OFF`, `integrations.GHE_VULN_LANE`, `ghe_auth.KEYCHAIN_SERVICE` (`"agentflow-ghe"`).
- Produces: `test_ghe_docs.py` with `REPO`, `PLAYBOOK = REPO / "docs" / "agentflow-playbook.md"` and `_between(text, start, end)`; the playbook anchor `## 20. GitHub Enterprise` that Task 3's `CLAUDE.md` line points to.

The chapter mirrors §19's shape. Its parts, in this order, with what each must say (verify every fact in the code named):

- Intro paragraph: GitHub Enterprise Server and GHE.com (`*.ghe.com`) as a third integration, beside GitHub and Azure DevOps; Enterprise Cloud on `github.com` (SAML SSO included) is the GitHub integration, not this one; points to §14 for keys and §19 for Azure.
- `### 1. Turning it on`: `github_enterprise.enabled` (user file only, default `false`); the all-off rule quoting `BOTH_OFF`; parking, quoting `PARKED_LINE["github_enterprise"]` and `NO_GHE_CONNECTION_LINE`; what "off" means (spec §1: no `gh` call with an enterprise `GH_HOST`, no token source read, no git to the hostname); `github.enabled: false` with GHE on still runs `gh`, always with `GH_HOST`; the dashboard's save needs a connection that passed Test connection (quote `"Add a connection and pass Test connection first"`); turning off in flight holds runs as `host_disabled` and owed writes as `host_write_pending`; removing a connection in flight holds with `cause: no_connection` (D11, C4) and resumes when a matching one is back.
- `### 2. The token`: a PAT per (hostname, organization) (D1); a classic token needs `repo`, plus `workflow` when the repository has `.github/workflows`; a fine-grained token is probed read-only (repository, pulls, issues) by `doctor` — list only what `doctor.py`'s `ghe scopes` row checks; shortest expiry; Enterprise Server below 3.14 is a `doctor` warning only (D3).
- `### 3. Connections and token sources`: the YAML block of spec §1 (hostname `github.contoso.com`, organization `fabrikam`, `token: keychain`, `git_auth: token`); hostname rules (DNS name, never `github.com`/`*.github.com`); `organization` is the URL's owner, organization or personal account (D10), case-insensitive, and another owner on the same host is parked (D4); sources `keychain` (service `agentflow-ghe`, account `<hostname>/<organization>`), `file` (`<user state root>/secrets/ghe-<hostname>-<organization>.token`, regular file you own, mode `0600`), `env:NAME`; no `gh` source and no `gh auth token` fallback (D2); the macOS and Linux commands to store a token by hand, using the same service/account/attributes `ghe_auth._keychain_get` reads, with the token typed at the prompt (macOS: `security add-generic-password -s agentflow-ghe -a <hostname>/<organization> -w` with `-w` last and no value; Linux: `secret-tool store --label=… service agentflow-ghe host <hostname> org <organization>`, which reads stdin) — check both against `ghe_auth.py` lines 209–333 first; Your settings → Integrations: hostname and organization read-only once saved (D12), write-only token field, Test connection, Save token, Remove, and the last-connection refusal quoting `"Turn GitHub Enterprise off first, or add another connection."` (D13); token variables: `gh` gets the token as `GH_TOKEN` for a `*.ghe.com` host and as `GH_ENTERPRISE_TOKEN` otherwise, in that one call's environment, after all four `gh` token variables are removed (D9); agents and gates never see it (`GH_ENTERPRISE_TOKEN`, `GITHUB_ENTERPRISE_TOKEN` and every `env:NAME` a connection names are dropped, D8).
- `### 4. \`git_auth\``: `token` (default): the runner's own git calls to an HTTPS `origin` send `Authorization: Basic` as a `GIT_CONFIG_*` header scoped to `https://<hostname>/`, that subprocess only; `credential_manager` adds nothing; SSH gets nothing; `run_started` records `ghe_host` and `ghe_git_auth` (the source's name, never a value).
- `### 5. Pack keys`: `forge.host` and `tracker.kind` accept `github_enterprise`; `auto` resolves a configured hostname to it; accepted pairs per D14 (GHE tracker only with GHE forge; GHE forge with GHE or `azure_boards` tracker; any other pair a `validate` error); `issues.*` keys and claims (git refs on `origin`) keep their meaning; both keys protected.
- `### 6. Issues, claims and findings`: issue cards, `--issue N` intake, label/link/release and residual findings work as on GitHub through the connection (E3 changelog line, `tracker_github.py`).
- `### 7. The vuln lane is GitHub-only`: quote `GHE_VULN_LANE`; `vuln.sync` and `vuln.dependency_review` must be `false`.
- `### 8. A mixed workspace`: badges (`GitHub Enterprise` label alone, no hostname, Q8) and the `--all` `host:` line (`host: GitHub Enterprise`); then exactly this table, then one sentence that "works" for a GHE repository also needs a matching connection:

```markdown
| `github.enabled` | `azure_devops.enabled` | `github_enterprise.enabled` | GitHub only | Azure only | GitHub Enterprise only | GitHub Enterprise code + Azure Boards |
|---|---|---|---|---|---|---|
| on | off | off (default) | works | parked | parked | parked |
| off | on | off | parked | works | parked | parked |
| off | off | on | parked | parked | works | parked |
| on | on | off | works | works | parked | parked |
| on | off | on | works | parked | works | parked |
| off | on | on | parked | works | works | works |
| on | on | on | works | works | works | works |
| off | off | off | refused | refused | refused | refused |
```

- `### 9. Troubleshooting with \`doctor\``: a `Row | Fails or warns when | Fix` table with `ghe connection`, `ghe token`, `ghe token valid`, `ghe organization`, `ghe scopes`, `ghe version` (warn; skipped for `*.ghe.com`), `ghe git auth`, in that order; a failed `ghe connection`, `ghe token` or `ghe token valid` ends the list; with GHE off the one row is `ghe connection` with the parked line. Fix texts come from `doctor.py` / `doctor_ghe.py`.

§14 edits (keep each line's leading `` - `github_enterprise.…`: `` and its closing `Protected.` or field wording):
- `github_enterprise.enabled`: replace "Not drawn on the Settings page until the GitHub Enterprise panel ships, and a save from the page that turns it on is refused ("Add a connection and pass Test connection first"): turn it on by editing your user file, which `validate` checks." with "The GitHub Enterprise toggle of Your settings → Integrations sets it; a save that turns it on is refused ("Add a connection and pass Test connection first") until a connection's token has passed Test connection (§20)."
- `github_enterprise.connections`: replace "Not on the Settings page until the GitHub Enterprise panel ships (a hidden field there)." with "Edited in the GitHub Enterprise panel of Your settings → Integrations (§20 part 3)."

§19 part 10: append to its first paragraph "With GitHub Enterprise as well, §20 part 8 has the table for all three switches."

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_ghe_docs.py`

```python
def _chapter() -> str:
    return _between(PLAYBOOK.read_text(encoding="utf-8"), "## 20. GitHub Enterprise", None)

def test_playbook_ends_with_the_github_enterprise_chapter():
    text = PLAYBOOK.read_text(encoding="utf-8")
    assert text.index("\n## 19. Azure DevOps") < text.index("\n## 20. GitHub Enterprise")
    assert "\n## " not in _chapter().split("\n", 1)[1]   # no chapter after it

def test_ghe_chapter_has_its_parts_in_order():
    parts = ["### 1. Turning it on", "### 2. The token", "### 3. Connections and token sources",
             "### 4. `git_auth`", "### 5. Pack keys", "### 6. Issues, claims and findings",
             "### 7. The vuln lane is GitHub-only", "### 8. A mixed workspace", "### 9. Troubleshooting with `doctor`"]
    chapter = _chapter()
    assert [chapter.index(p) for p in parts] == sorted(chapter.index(p) for p in parts)

def test_ghe_chapter_quotes_the_engine_lines():
    chapter = _chapter()
    for line in (integrations.PARKED_LINE["github_enterprise"], integrations.NO_GHE_CONNECTION_LINE,
                 integrations.BOTH_OFF, integrations.GHE_VULN_LANE,
                 "Add a connection and pass Test connection first",
                 "Turn GitHub Enterprise off first, or add another connection."):
        assert line in chapter, line

def test_ghe_chapter_names_every_doctor_row_in_order():
    rows = ["ghe connection", "ghe token", "ghe token valid", "ghe organization", "ghe scopes", "ghe version",
            "ghe git auth"]
    part = _between(_chapter(), "### 9.", None)
    assert [part.index(f"| `{r}` |") for r in rows] == sorted(part.index(f"| `{r}` |") for r in rows)

def test_ghe_chapter_names_the_token_rules():
    chapter = _chapter()
    for fact in (ghe_auth.KEYCHAIN_SERVICE, "ghe-<hostname>-<organization>.token", "`0600`", "`GH_ENTERPRISE_TOKEN`",
                 "`GH_TOKEN`", "`*.ghe.com`", "`GITHUB_ENTERPRISE_TOKEN`", "3.14", "`ghe_host`", "`ghe_git_auth`"):
        assert fact in chapter, fact

def test_ghe_chapter_never_shows_a_token():
    chapter = _chapter()
    assert not re.search(r"gh[pousr]_[A-Za-z0-9]|github_pat_[A-Za-z0-9]|\b[0-9a-f]{40}\b", chapter)
    assert not re.search(r"-w +[^\s`]", chapter)      # `security ... -w` prompts; never `-w <token>`

def test_ghe_mixed_workspace_table_has_every_combination():
    part = _between(_chapter(), "### 8.", "### 9.")
    rows = [line for line in part.splitlines() if re.match(r"^\| (on|off) \|", line)]
    switches = {tuple(c.strip().split(" ")[0] for c in r.strip("|").split("|")[:3]) for r in rows}
    assert len(rows) == 8 and len(switches) == 8
    assert "| off | off | off | refused | refused | refused | refused |" in part
    assert "| off | on | on | parked | works | works | works |" in part
    assert "| on | off | on | works | parked | works | parked |" in part

def test_pack_reference_ghe_lines_describe_the_panel():
    section = _between(PLAYBOOK.read_text(encoding="utf-8"), "## 14.", "## 15.")
    for key in ("github_enterprise.enabled", "github_enterprise.connections"):
        line = next(x for x in section.splitlines() if x.startswith(f"- `{key}`:"))
        assert "until the GitHub Enterprise panel ships" not in line
        assert "Your settings → Integrations" in line
```

- [x] **Step 2: Run the tests to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py --import-mode=prepend -q`
Expected: FAIL (no `## 20. GitHub Enterprise`; §14 lines still say "until the GitHub Enterprise panel ships").

- [x] **Step 3: Write §20, the two §14 lines and the §19 pointer** as specified above, after reading `ghe_auth.py` (store and read argv), `doctor.py` (`ghe` rows and fixes) and `doctor_ghe.py`.

- [x] **Step 4: Run the tests and the pack-reference invariant**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py agentflow/tests/test_invariants.py agentflow/tests/test_config_edit.py::test_playbook_lists_the_azure_boards_keys --import-mode=prepend -q`
Expected: all pass.

- [x] **Step 5: Lint**

Run: `uvx ruff@0.17.4 check .`
Expected: `All checks passed!`

- [x] **Step 6: Commit** (the runner commits in a run): `Add playbook chapter 20 on GitHub Enterprise and pin it to the engine's lines`

---

### Task 2: The `github-enterprise` feature-map entry

**Depends on:** Task 1

**Files:**
- Modify: `docs/feature-map.md` (after `github-https`, line 230; `host-badges` line 162)
- Test: `agentflow/tests/test_ghe_docs.py`

**Interfaces:**
- Consumes: `_between`, `REPO` from Task 1.
- Produces: feature id `github-enterprise` (permanent once on `main`).

The entry, exactly (verify each Code link exists; keep the Dashboard line free of any `tab:`/`run-tab:` token):

```markdown
### `github-enterprise`: Run on GitHub Enterprise
With GitHub Enterprise switched on and a connection for the repository's host and owner, runs on a GitHub Enterprise Server or `*.ghe.com` `origin` open, fix, mark ready and merge their PR and work with its issues through `gh`, with the connection's token only in each call's own environment.
- **Files:** the user config's `github_enterprise` switch and connections (a connection's `token` is `keychain`, `file` or `env:NAME`, and its `git_auth` is `token` or `credential_manager`); a pack that sets either key is a `validate` error
- **Dashboard:** Your settings → Integrations: the GitHub Enterprise toggle and connections panel, with Test connection, Save token and Remove; the `GitHub Enterprise` host badge
- **GitHub:** the PR, its checks, issues, labels and claims live on the Enterprise host; the token reaches only `https://<hostname>/` and is never in argv, `.git/config`, an event, a log or an agent's or gate's environment
- **See it work:** `bin/agentflow doctor` in a repository with a GitHub Enterprise `origin` prints the `ghe connection`, `ghe token`, `ghe token valid`, `ghe organization`, `ghe scopes`, `ghe version` and `ghe git auth` rows (playbook §20); a run's `run_started` event carries `ghe_host` and `ghe_git_auth`, the token source's name.
- **Code:** [ghe_auth.py](../agentflow/ghe_auth.py), [forge_github.py](../agentflow/forge_github.py), [tracker_github.py](../agentflow/tracker_github.py), [git_auth.py](../agentflow/git_auth.py), [doctor_ghe.py](../agentflow/doctor_ghe.py), [ghe_status.py](../agentflow/ghe_status.py), [ghe_settings.js](../agentflow/dashboard_ui/ghe_settings.js)
```

`host-badges`: its first line's list becomes "(`GitHub`, `GitHub Enterprise`, `Azure Repos`, `Azure Boards`)".

- [x] **Step 1: Write the failing test** in `agentflow/tests/test_ghe_docs.py`

```python
def test_feature_map_has_the_github_enterprise_entry():
    text = (REPO / "docs" / "feature-map.md").read_text(encoding="utf-8")
    hosts = _between(text, "## Hosts and lanes", "## Learning")
    entry = _between(hosts, "### `github-enterprise`: Run on GitHub Enterprise", "### ")
    for link in ("ghe_auth.py", "forge_github.py", "tracker_github.py", "git_auth.py", "doctor_ghe.py",
                 "ghe_status.py", "dashboard_ui/ghe_settings.js"):
        assert f"(../agentflow/{link})" in entry, link
    for row in ("ghe connection", "ghe git auth"):
        assert f"`{row}`" in entry
    assert "tab:" not in entry
    badges = _between(text, "### `host-badges`", "## ")
    assert "`GitHub Enterprise`" in badges
```

(`_between(hosts, heading, "### ")` must start its search for `end` after the `start` line, so the entry's own heading does not end it; Task 1's helper is written that way.)

- [x] **Step 2: Run it to verify it fails**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py::test_feature_map_has_the_github_enterprise_entry --import-mode=prepend -q`
Expected: FAIL (`### \`github-enterprise\`` absent).

- [x] **Step 3: Add the entry and the `host-badges` label** as above.

- [x] **Step 4: Run the docs and feature-map tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py agentflow/tests/test_feature_map.py --import-mode=prepend -q`
Expected: all pass (`test_every_feature_is_whole`, `test_every_tab_has_exactly_one_owner` included).

- [x] **Step 5: Lint** — `uvx ruff@0.17.4 check .` prints `All checks passed!`

- [x] **Step 6: Commit**: `Add the github-enterprise entry to the feature map`

---

### Task 3: `ARCHITECTURES.md` module map and `CLAUDE.md` seam lines

**Depends on:** Task 1

**Files:**
- Modify: `ARCHITECTURES.md` (§5.1 rows at lines 304, 307, 308, 311; §6.2 line 459), `CLAUDE.md` (playbook pointer in "Where to read more"; "Seam rules" bullets, lines 86–87)
- Test: `agentflow/tests/test_ghe_docs.py`

**Interfaces:**
- Consumes: `_between`, `REPO` (Task 1); `test_host_seams.ALLOWED` (`set[str]`).
- Produces: nothing later tasks use.

`ARCHITECTURES.md` (read each module's docstring and `grep -n 'ghe_auth' agentflow/*.py` for the real importers before writing):
- `forge.py` row: `Remote.parse(url, enterprise_hosts)` gives `host="github_enterprise"` with `hostname` for a configured host; `for_repo`'s `github_enterprise` branch returns `forge_github.forge_for_enterprise(connection)` after the switch check; `forge_github.GhHost` carries the host, `github.com` calls keep `env=None`.
- `integrations.py` row: three switches (`github_enterprise.enabled` too; GHE off by default); `parse_ghe_connections`, `match_connection`, `NO_GHE_CONNECTION_LINE`; `host_lane`'s `run_held` gains `cause: no_connection`.
- New row after `github_auth.py`: `ghe_auth.py`, `git_auth.py` (GHE branch), `doctor_ghe.py`, `config_validate_ghe.py`, `ghe_status.py` — GitHub Enterprise (spec `agentflow-github-enterprise-proposal.md`, E1–E4): `ghe_auth.py` is an actor keyed by connection (`keychain`/`file`/`env:NAME`, no `gh` source, never runs `gh`; `gh_env` builds each GHE `gh` call's env; `store`/`forget`), imported only after a GHE switch check by the modules grep shows; `git_auth`'s header scoped to `https://<hostname>/` (`AGENTFLOW_GHE_GIT_BASE` test seam); `doctor_ghe.py` the `ghe git auth` row; `config_validate_ghe.py` the C8 checks without reading a token; `ghe_status.py` pure, the panel's status object and the turn-on rule.
- `integrations_view.py` row: the three GHE routes `POST /api/user-config/ghe/test|token|remove` (answer whether GHE is on or off, D16) and the panel `dashboard_ui/ghe_settings.js`.
- §6.2: "needs an Azure connection it lacks" → "needs an Azure DevOps or GitHub Enterprise connection it lacks"; the hold sentence names `cause: no_connection` for a GHE run whose connection was removed.

`CLAUDE.md`:
- "Where to read more", playbook line: append `§20 GitHub Enterprise` after `§19 Azure DevOps`.
- Seam bullet 1: replace "Only `vuln.py` and `doctor.py` may also run `gh` (`test_host_seams.py`)." with "Only `vuln.py`, `doctor.py` and `github_auth.py` may also run `gh` (`test_host_seams.py`). GitHub Enterprise reuses `forge_github.py` and `tracker_github.py` with a per-call `GH_HOST` and token environment that `ghe_auth.gh_env` builds; `ghe_auth.py` reads a connection's token and never runs `gh`."
- Seam bullet 2: "(`github.enabled`, `azure_devops.enabled`)" → "(`github.enabled`, `azure_devops.enabled`, `github_enterprise.enabled`)".

- [x] **Step 1: Write the failing tests** in `agentflow/tests/test_ghe_docs.py`

```python
import test_host_seams

def test_architecture_names_every_ghe_module():
    section = _between((REPO / "ARCHITECTURES.md").read_text(encoding="utf-8"), "## 5. Module map", "## 6.")
    for name in ("ghe_auth.py", "doctor_ghe.py", "config_validate_ghe.py", "ghe_status.py", "ghe_settings.js",
                 "forge_for_enterprise", "`github_enterprise.enabled`", "/api/user-config/ghe/"):
        assert name in section, name

def test_claude_md_seam_lines_match_the_seam_test():
    text = (REPO / "CLAUDE.md").read_text(encoding="utf-8")
    seams = _between(text, "**Seam rules", "- Repository bytes")
    for name in test_host_seams.ALLOWED:
        assert f"`{name}`" in seams, name
    assert "`ghe_auth.py`" in seams and "never runs `gh`" in seams
    assert "`github_enterprise.enabled`" in seams
    assert "§20 GitHub Enterprise" in text
```

- [x] **Step 2: Run them to verify they fail**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py --import-mode=prepend -q`
Expected: FAIL on both new tests (no `ghe_auth.py` in §5; `github_auth.py` absent from the seam bullet).

- [x] **Step 3: Edit `ARCHITECTURES.md` and `CLAUDE.md`** as above.

- [x] **Step 4: Run the docs and seam tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_ghe_docs.py agentflow/tests/test_host_seams.py --import-mode=prepend -q`
Expected: all pass.

- [x] **Step 5: Lint** — `uvx ruff@0.17.4 check .` prints `All checks passed!`

- [x] **Step 6: Commit**: `Name the GitHub Enterprise modules in the architecture map and the agent rules`

---

### Task 4: Changelog and version 3.83

**Depends on:** Task 1, Task 2, Task 3

**Files:**
- Modify: `CHANGELOG.md`, `pyproject.toml` (`[project] version`), `agentflow/pack.py` (`ENGINE_VERSION`, line 27)

**Interfaces:**
- Consumes: nothing.
- Produces: version `3.83` (or the next free minor past `main`'s; check `git show origin/main:agentflow/pack.py | grep ENGINE_VERSION` first).

- [x] **Step 1: Add the changelog lines under `## [Unreleased]`**

```markdown
### Added

- Playbook §20 "GitHub Enterprise": turning it on, the token, connections and token sources, `git_auth`, pack keys, issues, the vuln lane, a mixed workspace with all three switches, and the `doctor` rows; a `github-enterprise` feature-map entry; `ARCHITECTURES.md` and `CLAUDE.md` name the GitHub Enterprise modules and switch.

### Changed

- Playbook §14: the `github_enterprise.enabled` and `github_enterprise.connections` lines describe the Integrations panel that now ships.
```

- [x] **Step 2: Bump the version**: `3.83` in `pyproject.toml` and `ENGINE_VERSION` in `agentflow/pack.py`; rename `## [Unreleased]` to `## [3.83] - 2026-12-13` and add a fresh empty `## [Unreleased]` above it. Leave `.agentflow/config.yaml`'s `version:` alone.

- [x] **Step 3: Run the packaging test and the docs tests**

Run: `uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_ghe_docs.py --import-mode=prepend -q`
Expected: all pass.

- [x] **Step 4: Lint and validate**

Run: `uvx ruff@0.17.4 check .` → `All checks passed!`; `bin/agentflow validate` → `0 warnings`.

- [x] **Step 5: Commit**: `Record the GitHub Enterprise docs in the changelog and bump the version to 3.83`
