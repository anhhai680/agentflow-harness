# Spec: GitHub HTTPS: give the runner's git calls to origin a token from user settings (G1, engine) — V1

Status: proposed

**Depends on:** none

Module `issue-177`, from GitHub issue #177 ("GitHub HTTPS: give the runner's git calls to origin a token from user
settings"). The issue is the design: its decisions were settled in a grilling session (its Q1–Q23), and this spec
writes them down as the module's contract. The issue says no separate proposal file is needed; this file is not one.
It is the module spec the pack's define phase writes for every backlog item (`project.docs.spec_file`), and it builds
on the issue rather than on a proposal in `docs/specs/agentflow-*-proposal.md`.

The run's idea step asked five questions (the run's `questions.md`), each answered as recommended. They are D1 to D5
under "Decisions"; the decisions this spec adds are D6 onwards. In short:

- This run builds **G1 (the engine)** only; G2 (the dashboard's write-only token field with Test, Store and Remove)
  is a later run from its own backlog item (D1).
- A new user-only key `github.token` names a token *source* (`keychain`, `file`, `env:NAME`, `gh` or `none`), never a
  token. Unset, the runner tries `gh auth token --hostname github.com` by itself.
- `git_auth.env_for` gains a GitHub branch: for a `github.com` HTTPS `origin` with GitHub on, it gives the one git
  subprocess an `Authorization: Basic base64("x-access-token:<token>")` header scoped to `https://github.com/`, as
  `GIT_CONFIG_*` variables, exactly as the Azure branch does for its PAT.
- `redact` scrubs it, a new `explain` turns GitHub's authentication failures into one clear line, `run_env` drops the
  variable `env:NAME` names, `run_started` records the source name, `validate` refuses the key in a pack, `doctor`
  gains a `github git auth` row, and playbook §12 and §14 say how to set it up.

## Objective

A private GitHub repository whose `origin` is an HTTPS URL fails in agentflow with
`could not read Username for 'https://github.com': terminal prompts disabled`. The cause is deliberate hardening:

- `gitops.NETWORK` (`agentflow/gitops.py:32`) adds `-c credential.helper=` to every git call that talks to `origin`,
  and those calls set `GIT_TERMINAL_PROMPT=0` with stdin closed. `claims.py` uses the same flags (`claims._NET`).
- `git_auth.env_for` (`agentflow/git_auth.py:36`) is the only credential source those calls have, and it returns `{}`
  for anything but an Azure Repos HTTPS remote with a `git_auth: pat` connection.

So a private GitHub HTTPS remote has no credential at all. It works only when the process happens to inherit
`GIT_ASKPASS` (a VS Code terminal, for example), which makes the same repository work in one shell and fail in the
dashboard, `agentflow queue` or a launchd job. Both visible messages come from this: `sync_branch`'s
"could not update <branch> from origin: …" (shown as "Base branch not updated: …") and `claims.read`'s
"could not read claims on origin: …".

G1 gives those calls a GitHub token the developer chooses, through the same scoped mechanism the Azure PAT uses, and
never re-enables the credential helper.

**User:** a developer whose repository is a private GitHub repository cloned over HTTPS, who runs agentflow from the
dashboard, `queue` or a background job; anyone who sees "could not read Username" and needs to know why and what to
set.

**Success:**

- With a private GitHub HTTPS `origin`, no `GIT_ASKPASS`, and a token from `gh`, the keychain, the token file or
  `env:NAME`, `sync_branch` and `claims.read` succeed, and every other runner-owned `origin` call (fetch, pull, push,
  `ls-remote`, the claim pushes) carries the header.
- The token never appears in argv, `.git/config`, an event, a log, a stop reason, a `GitError` text, or an agent's or
  gate's environment, raw or base64-encoded.
- With no usable token, the failure says what to set (`github.token`, or `gh auth login`) and keeps git's text as
  detail; with a rejected token, one line names the source that gave it.
- SSH remotes, Azure Repos, GitHub switched off and `github.token: none` behave exactly as today.

## Assumptions

1. The engine on `main` is `3.70`; this PR bumps to `3.71` (or past whatever `main` holds when it ships).
2. GitHub accepts HTTPS git requests with `Authorization: Basic base64("x-access-token:<token>")` for a classic PAT, a
   fine-grained PAT, a `gh` OAuth token (`gho_…`) and an app installation token; each is made of ASCII letters,
   digits, `_` and `-`, at most 255 characters.
3. git applies `http.<url>.extraheader` only to requests whose URL matches `<url>` (git's URL matching for `http.*`
   keys), so a header scoped to `https://github.com/` never goes to another host, to an `http://` URL, or to a
   `pushurl` on another host.
4. git reads `GIT_CONFIG_COUNT`, `GIT_CONFIG_KEY_<n>` and `GIT_CONFIG_VALUE_<n>` (git ≥ 2.31), as the Azure path
   already relies on (`ado_auth.git_env`).
5. `gh auth token --hostname github.com` prints the stored token for that host on stdout and exits 0, and exits
   non-zero when no account is logged in. With `GH_TOKEN` or `GITHUB_TOKEN` in its environment it prints that instead,
   which is why the runner calls it with a minimal environment.
6. git's messages for the two failures are, on their last line: `fatal: could not read Username for
   'https://github.com': terminal prompts disabled` and `fatal: Authentication failed for 'https://github.com/…'`.
   Which one git prints does not tell the two causes apart: after a 401 to a request that carried the extraheader,
   a real git also prints `could not read Username` (it cannot prompt). So the runner decides by whether the env it
   gave git carried the `http.<scope>.extraheader` key: header sent plus either text means GitHub refused the token;
   no header plus either text means no token was found. The plan pins both texts from a real git in a test.

## Design

### 1. The user key `github.token` (`layers.py`, `config.py`, `config_edit.py`)

- `layers.USER_KEYS` gains `github.token`, so the user file may hold it. It is read only from the user file
  (`layers.load_user_settings().github["token"]`), never from the merged config, like `azure_devops.connections`.
- Its value is a source, one of exactly: `keychain`, `file`, `gh`, `none`, or `env:NAME` with `NAME` matching
  `[A-Z_][A-Z0-9_]{0,63}` (Azure's `_ENV_NAME`). Unset means "try `gh`, quietly" (section 2).
- `validate`:
  - any `github.token` that comes from the pack or a starter (`layers.origin_of` is `project` or `starter…`) is an
    **error** at `github.token`: "is a personal setting a pack may never hold; put it in Your settings (your user
    config)". This is an error, not `personal_in_pack`'s warning, because the key is the one way a token could end up
    in a committed file (D7);
  - a user-file value that fails the grammar is an error at `github.token` that lists the allowed forms;
  - `github.token: keychain` with GitHub on and no keychain tool on `PATH` (`security` on macOS, `secret-tool` on
    Linux, none elsewhere) is an error, as for an Azure connection's `token: keychain`;
  - no message ever echoes the value (it may be a pasted token).
- `config_edit._PROTECTED_KEYS` gains `github.token`, so the pack's Settings page never writes it. It is not added to
  `USER_FIELD_KEYS` in G1 (the Your settings field is G2), and saving Your settings keeps a `github.token` line the
  user wrote by hand.
- The engine defaults (`defaults/config.yaml`) do not set it: unset is a meaningful state.

### 2. Finding the token (`github_auth.py`, new; a GitHub copy of `ado_auth.py`)

An actor module, imported only by `git_auth.py` (inside its GitHub branch), `config.py` (the keychain-tool check) and
`doctor.py`. It never writes `os.environ`, never logs, and never writes the token anywhere.

- `configured() -> str | None`: the user file's `github.token` as one of `keychain`, `file`, `gh`, `none`,
  `env:NAME`, or `None` when unset. A value that fails the grammar raises `GitHubAuthError("malformed", …)` naming the
  key, never the value. A user file that cannot be read raises `layers.LayerError` (the caller turns it into
  `GitError`, as the Azure branch does).
- `token(source: str | None) -> str | None`: the token from exactly that source. No source falls back to another
  (the issue's "one source, no fallback"; the unset case's `gh` is a default, not a fallback).
  - `None` (unset): run `gh` (below). No `gh` on `PATH`, `gh` exiting non-zero, or `gh` printing nothing returns
    `None` quietly. A `gh` that times out or prints a malformed value also returns `None` (the unset case is never
    an error).
  - `gh`: the same call, but each of those outcomes raises `GitHubAuthError` (`no_gh`, `missing`, `tool_failed`,
    `malformed`) naming `gh auth token`.
  - `keychain`: macOS `security find-generic-password -s agentflow-github -a github.com -w`; Linux
    `secret-tool lookup service agentflow-github host github.com` (D5). Same `_run` rules as `ado_auth._run`: the tool
    found as an absolute path on `PATH`, `TOOL_TIMEOUT_S` (10 s), stdin closed, a minimal environment (`PATH`, `HOME`,
    and `DBUS_SESSION_BUS_ADDRESS`/`XDG_RUNTIME_DIR` for `secret-tool`). A missing item is `missing`.
  - `file`: `<user state root>/secrets/github.token` (`pack.user_state_root()`), read with `ado_auth._read_file`'s
    rules: `lstat` first, a regular file (never a symlink) owned by the user, mode exactly `0600`, at most
    `FILE_MAX_BYTES` (4096) bytes, read through `safeio.read_bytes`, and refused if its identity changed between the
    check and the read.
  - `env:NAME`: `os.environ[NAME]`; absent is `missing`.
  - `none`: returns `None` and runs nothing.
- The `gh` call: `gh auth token --hostname github.com`, the `gh` found as an absolute path on `PATH`, a 5 s timeout
  (`GH_TIMEOUT_S`), stdin closed, stdout read once and never logged. Its environment is built from nothing: `PATH`,
  `HOME`, and, when set, `GH_CONFIG_DIR`, `XDG_CONFIG_HOME`, `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` (where
  `gh` keeps its login and reaches the keyring); never `GH_TOKEN`, `GITHUB_TOKEN`, `GH_ENTERPRISE_TOKEN`,
  `GITHUB_ENTERPRISE_TOKEN` or `GH_HOST` (D8).
- Format: one trailing `\n` is dropped, then the value must match `[A-Za-z0-9_-]{1,255}` in full (ASCII only;
  `[0-9]`, never `\d`). An empty value is `empty`; anything else is `malformed`. This holds for every source.
- `GitHubAuthError(HostError)` carries `kind` (`missing`, `empty`, `malformed`, `refused_file`, `no_tool`,
  `tool_failed`, `no_gh`) and `fix` (one line); its message is "GitHub token for git over HTTPS (<label>): <reason>."
  The labels are `the keychain (agentflow-github)`, `the token file github.token`, `the environment variable NAME`
  and `gh auth token`; a message never carries a value, a length or a prefix.
- Cache (D2): a module-level map from `(source, user file mtime_ns)` to a token, behind a lock (the dashboard is
  threaded). Only a token that was found is kept; a miss or an error is never cached. `forget()` empties it, and
  `git_auth.explain` calls it when GitHub rejects the token (section 4), so the next call reads the source again. The
  cache lives in memory for the process only.
- `source_name(source: str | None) -> str`: what an event or a doctor row may print: `keychain`, `file`, `env`, `gh`
  (also for unset) or `none`. Pure.

### 3. The header (`git_auth.env_for`, GitHub branch)

`env_for(repo)` keeps its Azure branch unchanged and gains a GitHub branch, taken only when `origin` parses as a
GitHub remote (`forge.Remote.parse(url).host == forge.GITHUB`). The checks run in this order, each only if the
earlier passed; any failed check returns `{}` and reads nothing further:

1. GitHub is on (`integrations_run.switches().github`); with it off, nothing of `github_auth` loads, `gh` is not run
   and no source is read.
2. The URL's scheme is `https` and its host is exactly `github.com` (any case); SSH, `http://`, `ssh://` and
   GitHub Enterprise hosts return `{}`.
3. `github_auth.configured()` is not `none`.
4. The runner's own `GIT_CONFIG_COUNT`, if set, passes `_COUNT` (else `GitError(GIT_CONFIG_COUNT_LINE)`), and becomes
   the index of our entry, so ours goes after any inherited `GIT_CONFIG_*` entries. `GIT_ASKPASS` is left alone.
5. `github_auth.token(source)`: `None` returns `{}`; `GitHubAuthError` raises `GitError` with its message and fix.

The result is exactly three variables:

```
GIT_CONFIG_COUNT     = <index + 1>
GIT_CONFIG_KEY_<i>   = http.https://github.com/.extraheader
GIT_CONFIG_VALUE_<i> = Authorization: Basic <base64("x-access-token:" + token)>
```

Test seam (D9): when `AGENTFLOW_TESTING=1` and `AGENTFLOW_GITHUB_GIT_BASE` is exactly `http://127.0.0.1:<port>/`
(port ≤ 65535), the key's scope is that URL instead, as `ado_http._seam_port` does for Azure. Any other value is
ignored.

`env_for` never writes `os.environ`; every caller merges its result into the env of the one subprocess it starts.

Redirects (D14): the variables set no `http.followRedirects`, so git's default (`initial`: it follows a redirect on a
call's first request) applies, as on the Azure path. GitHub redirects a renamed repository within `github.com`, so the
header goes to the same host; the playbook (section 9) tells the user to update `origin` after a rename.

### 4. Redaction and the error text (`git_auth.redact`, `git_auth.explain`)

- `redact(text, env)` scrubs, for each `GIT_CONFIG_VALUE_<n>` that starts with `Authorization: Basic `, the base64
  value, its decoded form and the secret after the decoded form's first `:` (so both `:<pat>` and
  `x-access-token:<token>`). For a GitHub-scoped entry it does this with plain replacement and **imports no `ado_*`
  module**; the Azure entry keeps `ado_http.redact`. With GitHub's token alphabet, URL-encoding a token changes
  nothing, so no encoded form is missed.
- `explain(text: str, env: Mapping[str, str]) -> str`, new, called after `redact` wherever a `GitError` text, an
  `Unreachable` text or `sync_branch`'s line is built from an `origin` call's output (`gitops._scrubbed`,
  `claims._run`/`_detail`, `sync_branch`, the doctor row):
  - **rejected:** `env` carries the GitHub-scoped key (section 3, the header was sent) and `text` holds either
    `Authentication failed for 'https://github.com/` (or the seam's URL) or `could not read Username for
    'https://github.com'`: the result is one line, "GitHub refused the token from <label>
    (github.token: <source name>); replace it there or check that it may read this repository. No other source was
    tried.", then git's text as detail. It calls `github_auth.forget()`.
  - **no token:** `env` carries no GitHub-scoped key (no header was sent) and `text` holds `could not read Username for
    'https://github.com'` or `Authentication failed for 'https://github.com/`: the result is one line, "No GitHub token
    for git over HTTPS (github.token: <source name, or unset>): set `github.token` in your user config, or run
    `gh auth login`.", then git's text as detail (D10).
  - otherwise `text` unchanged. `explain` reads only the configured source name (`configured()`, no token lookup); a
    user file that cannot be read names the source as `unknown`.
- Every `GitError` built from an `origin` call already passes through `_scrubbed`; G1 keeps that, makes `claims._run`
  redact whenever its `env` carries `GIT_CONFIG_COUNT` (unchanged rule) and run `explain` on every `origin` call's
  output, and adds the same pair to the doctor row.

### 5. Every `origin` call gets it (`gitops.py`, `claims.py`)

No call site changes: every runner-owned `origin` call already goes through `gitops._origin_env` or
`claims._origin_env`, which call `git_auth.env_for` (`push`, `delete_remote_branch`, `pull_base`, `sync_branch`,
`fetch_remote_branch`, `base_contained`, `claims._push`, `claims._ls_remote`, `claims._fetch`). The existing
`test_every_origin_call_takes_env_for` and `test_origin_calls_are_listed` (`agentflow/tests/test_git_auth.py`) are the
"a test fails when a new `origin` call skips `_origin_env`" criterion; G1 keeps them, and the new doctor row is the only
new `origin` call (section 8). `detect.py` and `graph_git.py` read local objects only and are unchanged. The `gh`
calls (PRs, CI, issues) are untouched: `GH_TOKEN` is never set for them (out of scope).

### 6. Agents and gates never see it (`run_env.py`)

- The `GIT_CONFIG_*` entries from `env_for` never enter `os.environ`, so `run_env.base` never carries them; a test pins
  that.
- `run_env.floor_names` also drops the variable `github.token: env:NAME` names, the same way it drops an Azure
  connection's `env:NAME` (`_connection_env_names`, cached on the user file's path and digest). `GH_TOKEN` and
  `GITHUB_TOKEN` are not added to `TOKEN_FLOOR`: they are dropped only when `github.token` names them (D3). A name in
  `NEVER_DROPPED` still stays.

### 7. `run_started` records the source name (`state.py`, `pipeline.py`)

`run_started` gains one additive field, `github_git_auth`: `github_auth.source_name(configured())` (`keychain`, `file`,
`env`, `gh` or `none`; unset reads as `gh`), written only when GitHub is on and `origin` is a `github.com` HTTPS remote;
otherwise the field is absent (D11). `pipeline.start` computes it with `git_auth.github_source(repo)` and passes it
to `Run.create`'s new keyword `github_git_auth` (C2, C4). It is computed without reading a token or running `gh`. When the user file cannot
be read (`layers.LayerError`) or its `github.token` is malformed (`configured()` raises), the run still starts as today
and `github_source` returns `"unknown"` (`git_auth.SOURCE_UNKNOWN`, joined to the event's allowed values only, never
`source_name`'s result; D15), so the log says the source could not be read; the run's first `origin` call then stops
with the `GitError` that names the key (section 3, C2). It never carries the token, its length, a prefix or an `env:`
variable's name. `state.py`'s required fields for `run_started` are
unchanged, and the reducer ignores the field.

### 8. Doctor: the `github git auth` row (`doctor.py`)

One row, only when GitHub is on and `origin` is a `github.com` HTTPS remote, after the `remote` row:

- the source in use (`source_name`), then the runner's own call: `git <NETWORK> ls-remote origin HEAD`, through
  `doctor.run_bounded`, with `GIT_TERMINAL_PROMPT=0`, stdin closed, the helper blanked, and the env from
  `gitops._origin_env` (so it takes exactly the runner's path);
- `ok`: "git reads origin (token from <source name>)", or "(no token)" when the source gave none and the read still
  worked (a public repository);
- `fail`: "git could not read origin: <redacted, explained last line>", with a fix naming `github.token` and
  `gh auth login`, or, for a source error (`GitHubAuthError` through `GitError`), that error's message and fix;
- "timed out" for a timeout, as the Azure row.

No row for SSH, Azure Repos, a non-`github.com` host or GitHub off. The `claims` row is unchanged (it is a separate
probe that uses the user's own git setup).

### 9. Docs, changelog, version

- Playbook §12 gains "Could not read Username for 'https://github.com'": the cause (the runner blanks the credential
  helper and turns prompts off), the fix (`github.token` in the user config: each source with an example; or
  `gh auth login` with the key unset), the SSH workaround (`git remote set-url origin git@github.com:OWNER/REPO.git`),
  the `~/.gitconfig` `url.<https>.insteadOf git@github.com:` rewrite that silently turns SSH back into HTTPS, a note
  that a renamed repository should have its `origin` updated (git follows GitHub's redirect; D14), and how
  to store a token by hand (D4): `security add-generic-password -U -s agentflow-github -a github.com -w` (macOS, which
  prompts for the value), `secret-tool store --label "agentflow GitHub token" service agentflow-github host github.com`
  (Linux, which reads it from the prompt), or the `0600` file `<user state root>/secrets/github.token` created with
  `umask 077`. Each command keeps the token out of argv and shell history.
- Playbook §14 gains the `github.token` line (user-only; sources; what unset does).
- `CHANGELOG.md`: an `Added` line (GitHub HTTPS token for the runner's git calls, `doctor` row) and a `Fixed` line
  ("could not read Username" on private GitHub HTTPS remotes). Version `3.71` in `pyproject.toml` and
  `pack.ENGINE_VERSION`, with the changelog section renamed and a fresh `[Unreleased]`.
- `CLAUDE.md` and `ARCHITECTURES.md`: `git_auth.py`'s GitHub branch, `github_auth.py`, and `github_auth.py` added to
  the list of modules allowed to run `gh` (D6).
- `docs/feature-map.md` (D13): a `github-https` entry ("Reach a private GitHub repository over HTTPS") under "Hosts
  and lanes", beside `azure-repos`, naming the user key `github.token`, the `github git auth` doctor row and the code
  (`github_auth.py`, `git_auth.py`); G2 extends the same entry with the Settings field (the id never changes).
  `test_feature_map.py` stays green.

## Contracts

### Contracts this module provides

```python
# C1 — github_auth.py (actor; new). Imported only by git_auth.py (after its GitHub switch check), config.py and
#      doctor.py (section 2); never by run_env.py, state.py or pipeline.py. Writes no file and no os.environ.
KEYCHAIN_SERVICE = "agentflow-github"
KEYCHAIN_ACCOUNT = "github.com"          # macOS account; Linux attribute `host github.com`
TOOL_TIMEOUT_S = 10                      # keychain tool
GH_TIMEOUT_S = 5                         # gh auth token
FILE_MAX_BYTES = 4096
TOKEN = re.compile(r"[A-Za-z0-9_-]{1,255}")    # fullmatch, after one trailing "\n" is dropped
SOURCE = re.compile(r"keychain|file|gh|none|env:[A-Z_][A-Z0-9_]{0,63}")   # fullmatch; config.py's validate uses it
SOURCE_NAMES = ("keychain", "file", "env", "gh", "none")   # every value source_name can return
GH_ENV_PASS = ("PATH", "HOME", "GH_CONFIG_DIR", "XDG_CONFIG_HOME", "DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR")
DEFAULT_SCOPE = "https://github.com/"

class GitHubAuthError(forge.HostError):              # the shape of ado_auth.AdoAuthError
    def __init__(self, kind: str, fix: str, message: str) -> None: ...
    kind: str   # missing | empty | malformed | refused_file | no_tool | tool_failed | no_gh
    fix: str    # one line; names the source, never a value
    # str(err) == "GitHub token for git over HTTPS (<source_label>): <reason>."

def token_file() -> Path: ...                         # <user state root>/secrets/github.token
def configured() -> str | None: ...
    # The user file's github.token, a SOURCE fullmatch, or None when unset. Raises GitHubAuthError("malformed")
    # naming the key (never the value) for any other value, and layers.LayerError for an unreadable user file.
def token(source: str | None) -> str | None: ...
    # `source` is a configured() result. Returns the token, or None for `none` and for unset when `gh` gives
    # nothing for any reason (no gh, non-zero exit, timeout, empty or malformed output). Raises GitHubAuthError for
    # an explicit source (`keychain`, `file`, `gh`, `env:NAME`) that gives no valid token. Never falls back.
def source_label(source: str | None) -> str: ...      # pure: "the keychain (agentflow-github)" | "the token file
    # github.token" | "the environment variable NAME" | "gh auth token" (gh and unset) | "no source" (none)
def source_name(source: str | None) -> str: ...       # pure: a SOURCE_NAMES member; unset is "gh", env:NAME is "env"
def forget() -> None: ...                             # empty the in-memory cache (D2); never raises
def seam_scope() -> str | None: ...
    # "http://127.0.0.1:<port>/" when AGENTFLOW_TESTING == "1" and AGENTFLOW_GITHUB_GIT_BASE is exactly that form
    # with a port 1..65535 (D9); None otherwise. Reads os.environ only.
def git_env(token: str, index: int = 0, scope: str = DEFAULT_SCOPE) -> dict[str, str]: ...   # pure; exactly:
    # {"GIT_CONFIG_COUNT": str(index + 1),
    #  f"GIT_CONFIG_KEY_{index}": f"http.{scope}.extraheader",
    #  f"GIT_CONFIG_VALUE_{index}": "Authorization: Basic " + b64encode(f"x-access-token:{token}")}

# C2 — git_auth.py
def env_for(repo: Path) -> dict[str, str]: ...
    # Azure branch first, unchanged; the GitHub branch only when Remote.parse(origin).host == forge.GITHUB
    # (section 3), with scope seam_scope() or DEFAULT_SCOPE. Raises gitops.GitError, chained from the cause
    # (`raise … from exc`), for: an unreadable user file (LayerError; the text is the error's), a malformed
    # github.token (configured()), a bad GIT_CONFIG_COUNT (GIT_CONFIG_COUNT_LINE), and a GitHubAuthError from
    # token(); for the last two GitHub ones the text is f"{exc} {exc.fix}".
def redact(text: str, env: Mapping[str, str]) -> str: ...
    # + GitHub entries: a GIT_CONFIG_VALUE_<n> starting "Authorization: Basic " whose base64 decodes to
    # "x-access-token:<secret>"; scrubs the base64, the decoded form and <secret> with plain replacement, and imports
    # no ado_* module for them. An entry that decodes to ":<pat>" keeps the Azure path (ado_http.redact).
def explain(text: str, env: Mapping[str, str]) -> str: ...
    # New (section 4). Never raises. GitHub off, or the switches unreadable: `text` unchanged and github_auth is not
    # imported. Otherwise, when a section 4 case matches: f"{line}\n{text}", where line is GITHUB_REJECTED_LINE or
    # GITHUB_NO_TOKEN_LINE filled in; else `text` unchanged. "Carries the GitHub-scoped key" means a
    # GIT_CONFIG_KEY_<n> equal to f"http.{DEFAULT_SCOPE}.extraheader" or f"http.{seam_scope()}.extraheader".
    # The rejected case calls github_auth.forget().
def github_source(repo: Path) -> str | None: ...
    # For run_started (C4): None when GitHub is off, the switches are unreadable, or origin is not a github.com
    # HTTPS remote; else github_auth.source_name(github_auth.configured()). Reads no token, runs no gh. Never
    # raises: a user file that cannot be read (LayerError) or a malformed value gives SOURCE_UNKNOWN (D15).
SOURCE_UNKNOWN = "unknown"   # for run_started.github_git_auth only; not in github_auth.SOURCE_NAMES, never source_name's result
GITHUB_REJECTED_LINE = ("GitHub refused the token from {label} (github.token: {source}); replace it there or check "
                        "that it may read this repository. No other source was tried.")
GITHUB_NO_TOKEN_LINE = ("No GitHub token for git over HTTPS (github.token: {source}): set `github.token` in your user "
                        "config, or run `gh auth login`.")
    # {label} = source_label(configured()); {source} = source_name(configured()) in the rejected line, and in the
    # no-token line source_name, or "unset" when configured() is None; "unknown" when the user file cannot be read
    # or the value is malformed.

# Callers of C2 (no new call site; section 5):
#   gitops._scrubbed(text, env) == git_auth.explain(git_auth.redact(text, env or {}), env or {}); explain runs even
#   when env is empty or None.
#   claims._run: redact as today when env carries GIT_CONFIG_COUNT, then explain, on every call whose env came from
#   claims._origin_env.

# C3 — layers.USER_KEYS gains "github.token"; config_edit._PROTECTED_KEYS gains "github.token"; not in
#      USER_FIELD_KEYS (G2). validate (section 1) reports at the path "github.token"; no message echoes the value.
#      The keychain-tool error reuses _Validator.keychain_tool's rule (`security` on darwin, else `secret-tool`).

# C4 — events: run_started gains `github_git_auth`, a SOURCE_NAMES member or git_auth.SOURCE_UNKNOWN ("unknown",
#      the source could not be read; D15), optional (absent when github_source is None); required fields unchanged; the reducer ignores it.
#      state.Run.create(..., *, github_git_auth: str | None = None): emitted only when not None. Only pipeline.start
#      passes it (git_auth.github_source(repo)); the retro, ask and pr_sync records pass nothing, so state.py never
#      imports git_auth.

# C5 — doctor: _github_git_auth_row(repo: Path) -> Check | None, appended by run_checks right after the "remote"
#      row; None (no row) unless GitHub is on and origin is a github.com HTTPS remote. Check name "github git auth":
#        ok:   "git reads origin (token from <source_name>)" | "git reads origin (no token)"
#        fail: "git could not read origin: <detail>" where <detail> is explain's line when explain added one, else
#              _last_line of the redacted output; fix names github.token and `gh auth login`.
#              A GitError whose __cause__ is a GitHubAuthError: detail str(cause), fix cause.fix.
#        fail: "git could not read origin: timed out" for a timeout, as the Azure row.

# C6 — run_env._load_connection_env_names also returns NAME when the user file's raw github.token fullmatches
#      "env:[A-Z_][A-Z0-9_]{0,63}", whatever the GitHub switch (as Azure's connection names ignore the Azure switch),
#      without importing github_auth; so floor_names drops it. TOKEN_FLOOR is unchanged (D3).
```

### Contracts this module needs

- `forge.Remote.parse`, `forge.GITHUB`; `integrations_run.switches()` (`Switches.github`) and
  `integrations_run._origin_url`; `layers.load_user_settings()` (`.github`, `.path`), `layers.LayerError`,
  `layers.origin_of`; `pack.user_state_root()`; `safeio.read_bytes`; `forge.HostError` (the base of
  `AdoAuthError`).
- `git_auth.GIT_CONFIG_COUNT_LINE`, `_COUNT`, `_VALUE`; `gitops.NETWORK`, `_origin_env`, `_scrubbed`, `GitError`;
  `claims._run`, `_origin_env`, `_detail`, `Unreachable`.
- `ado_auth._read_file`'s and `_run`'s rules (copied, not imported: with Azure off nothing of Azure DevOps loads).
- `doctor.run_bounded`, `doctor.Check`, `doctor._last_line`, `doctor.run_checks`, `doctor._remote_check`;
  `run_env._load_connection_env_names`/`_connection_env_names`/`floor_names`; `state.Run.create`'s `run_started`
  emit; `pipeline.start`; `config._Validator.keychain_tool`'s platform rule.

No other spec's "Contracts this module needs" names issue-177.

## Commands

```bash
# While working (the files a task touched)
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_github_auth.py agentflow/tests/test_git_auth.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_run_env.py agentflow/tests/test_doctor.py agentflow/tests/test_layers.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_config.py agentflow/tests/test_config_edit.py agentflow/tests/test_host_seams.py agentflow/tests/test_claim_runs.py --import-mode=prepend -q
uvx ruff@0.17.4 check .

# Before the PR
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_packaging.py agentflow/tests/test_invariants.py agentflow/tests/test_portability.py agentflow/tests/test_feature_map.py --import-mode=prepend -q
bin/agentflow validate
```

(The plan names the exact existing test files; the names above stand for wherever the user layer, `run_env`, doctor
and the config checks are tested today.)

## Project structure

```
agentflow/github_auth.py           → C1, section 2 (new)
agentflow/git_auth.py              → C2, sections 3 and 4
agentflow/gitops.py, claims.py     → section 4 (explain on origin-call output); no call site added
agentflow/layers.py                → C3 (USER_KEYS)
agentflow/config.py                → section 1 (validate)
agentflow/config_edit.py           → C3 (_PROTECTED_KEYS)
agentflow/run_env.py               → C6, section 6
agentflow/state.py, pipeline.py    → C4, section 7
agentflow/doctor.py                → C5, section 8
agentflow/tests/bin/gh             → `auth token --hostname github.com` (scripted token, logged out, slow)
agentflow/tests/test_github_auth.py → new
agentflow/tests/test_*.py          → see Testing strategy
CHANGELOG.md, pyproject.toml, agentflow/pack.py, CLAUDE.md, ARCHITECTURES.md, docs/agentflow-playbook.md
docs/feature-map.md                → `github-https` entry (D13)
```

## Testing strategy

No test calls GitHub, a real keychain or a real `gh`: `gh` is `tests/bin/gh`, the keychain tool is a fake on `PATH`
(or `_run` replaced), and every token is a sentinel such as `ghp_SENTINELsentinel0123456789`.

- **`test_github_auth.py`**: `configured` over every grammar case and hostile values (a pasted token, `env:lower`,
  `env:`, a 65-character name, a list, a number), never echoing the value; `token` for each source: found, missing,
  empty, malformed (spaces, a second line, a CR, non-ASCII, 256 characters, a NUL), refused file (symlink, mode
  `0644`, another owner, too large, swapped between check and read), no keychain tool, tool failure; `gh` unset vs
  explicit: missing `gh`, logged out, timeout, malformed output (quiet `None` unset, `GitHubAuthError` explicit);
  the `gh` call's argv is exactly `[<abs gh>, "auth", "token", "--hostname", "github.com"]`, its env holds only
  `GH_ENV_PASS` names (with `GH_TOKEN`/`GITHUB_TOKEN` set in the parent), stdin is closed and the timeout is 5 s;
  cache: a hit is reused, a miss is not cached, a changed user-file mtime or source reads again, `forget` reads
  again; `source_name` table; `git_env` output.
- **`test_git_auth.py`**: `env_for`'s GitHub branch: the three variables for a `github.com` HTTPS origin; `{}` (and
  no source read, no `gh` run) for SSH, `ssh://`, `http://`, a GitHub Enterprise host, an Azure origin, no origin,
  GitHub off, and `none`; appending after an inherited `GIT_CONFIG_COUNT`; a bad count; an explicit source failure
  raising `GitError` with the fix; the seam (only with `AGENTFLOW_TESTING=1` and the exact loopback form). The
  GitHub branch imports no `ado_*` module (extends `test_git_auth_imports_azure_only_inside_env_for`). `redact`
  scrubs the raw token, `x-access-token:<token>` and its base64 form. `explain` for the rejected and no-token texts
  (and `forget` called only for the rejected one), and unchanged text otherwise.
- **Real git through the variables** (the `served` fixture's pattern, `git http-backend` behind a loopback server
  that answers 401 without exactly `Basic base64("x-access-token:<sentinel>")`): `ls-remote`, `sync_branch`,
  `claims.read` and `gitops.push` succeed with the token from `gh` (fake), the keychain (fake tool), the file and
  `env:NAME`; with the key unset and no `gh`, `sync_branch` fails and its line names `github.token` and
  `gh auth login`; with a wrong token the line names the source and `gh` is never called (no fallback).
- **Every origin call**: `test_every_origin_call_takes_env_for` and `test_origin_calls_are_listed` stay green; a
  GitHub variant of the first runs each call with the GitHub `env_for` result and checks the variables reach git.
- **Leaks**: after the real-git tests and a fake-agent run on a GitHub HTTPS origin, the sentinel (raw and base64)
  appears in no recorded argv, `.git/config` (work and bare), `events.jsonl`, run log, gate log, `GitError` or
  `Unreachable` text, `run_env.base` output, or agent or gate environment; `os.environ` holds no `GIT_CONFIG_*` after.
- **`run_env`**: `github.token: env:MY_GH` drops `MY_GH` from `base`; `GH_TOKEN`/`GITHUB_TOKEN` stay unless named; a
  `NEVER_DROPPED` name stays.
- **`run_started`**: the field for each source on a GitHub HTTPS origin; `"unknown"` (and the run still starts) for an
  unreadable user file or a malformed `github.token`, with the first `origin` call then raising the `GitError` that
  names the key; absent for SSH, Azure and GitHub off; never the token.
- **Redirects**: `env_for`'s three variables hold no `followRedirects` entry (D14).
- **Feature map**: `test_feature_map.py` passes with the `github-https` entry (D13).
- **Validate and config**: `github.token` in the pack is an error and the message holds no part of the value; each
  invalid user value is an error without the value; `keychain` with no tool; the `USER_KEYS` acceptance in
  `test_layers`; a `test_config_edit.py` case (the key is protected on the pack page, and saving Your settings keeps
  a hand-written `github.token`); the §14 line (`test_invariants.py`).
- **Doctor**: the row's ok (token, and no token on a readable origin), fail with a source error, fail with git's
  text explained, timeout; no row for SSH, Azure, another host or GitHub off; the probe's argv carries `NETWORK`'s
  flags and no token.
- **Seams**: `test_host_seams.py` allows `github_auth.py` to run `gh` and nothing else new.
- **Unchanged**: explain golden files byte-identical; Azure `env_for` tests unchanged.

## Boundaries

- **Always:** the token reaches only the runner's own git subprocess, through `GIT_CONFIG_*` variables scoped to
  `https://github.com/`, and only with GitHub on and a `github.com` HTTPS `origin`; every message from an `origin`
  call is redacted before it reaches an event, a stop, a log or the terminal; one source per lookup; a value that
  fails a grammar is never echoed; plan and review with `security-and-hardening` and the `security-auditor` agent
  (`layers.py` is in the overlay's paths, and the work handles a credential).
- **Ask first:** caching a token anywhere but process memory; passing any `GH_*`/`GITHUB_*` token variable to `gh`;
  re-enabling a credential helper or `GIT_ASKPASS` in a hardened call; setting `GH_TOKEN` for the runner's `gh`
  calls; a source beyond the five; GitHub Enterprise hosts or per-owner tokens; a CLI command to store a token.
- **Never:** put the token in argv, `.git/config`, a file the runner writes, an event, a log, a stop reason, a
  dashboard response, or an agent's or gate's environment; send the header to another host or over `http://`
  (outside the loopback test seam); let an agent or a gate run `gh auth token`; let a pack set `github.token`;
  change `detect.py` or `graph_git.py`; edit `.agentflow/**` in a run.

## Success criteria

- [ ] With a private GitHub HTTPS `origin`, no `GIT_ASKPASS` and a token from `gh`, `keychain`, `file` or `env:NAME`,
      `sync_branch` and `claims.read` succeed (real git against the loopback server).
- [ ] Unset key and no `gh`: the run behaves as today, and the failure message names `github.token` and
      `gh auth login`, with git's text as detail.
- [ ] `github.token: gh` with no usable `gh` is an error that names the source.
- [ ] A rejected token gives one line naming the source, the cached token is dropped, and no other source is tried.
- [ ] A `github.token` in the pack `config.yaml` is refused by `validate` without echoing the value.
- [ ] A real `ls-remote` works through the variables against a local HTTP server that accepts only the right header.
- [ ] No token, raw or base64, in argv, events, logs, `GitError` text or agent/gate environments.
- [ ] SSH, Azure, GitHub switched off and `none` get no variables from the new path.
- [ ] `test_every_origin_call_takes_env_for` and `test_origin_calls_are_listed` still pass, with a GitHub variant.
- [ ] `doctor` shows the `github git auth` row; `run_started` records the source name only.
- [ ] The four obligations for `github.token` (protected key, `validate`, `test_config_edit.py` case, §14 line);
      playbook §12; the `github-https` feature-map entry; changelog and version `3.71`; `uvx ruff@0.17.4 check .`
      passes.

## Out of scope (deferred)

- **G2:** the Your settings → Integrations write-only token field with Test, Store and Remove, its routes and JS, and
  the second version bump (a later run from its own backlog item; D1).
- SSH remotes (they already work), OAuth or device-flow login, `GH_TOKEN` for the runner's `gh` calls, GitHub
  Enterprise hosts, per-owner tokens, other forges, Azure DevOps changes, and re-enabling the credential helper
  (the issue's own out of scope).
- A CLI command to store or remove a token (D4).
- A hint for a token that GitHub accepts but that cannot see the repository (`Repository not found`): git's text is
  kept as is.

## Decisions

| # | Decision |
|---|---|
| D1 | This run builds G1 only; G2 is a later run from its own backlog item. (idea q1) |
| D2 | Only a found token is cached (per process, keyed on the source and the user file's mtime); a miss is never cached, and a rejected token is dropped so the next call reads the source again. The rejected call still fails with its one line, with no retry and no other source. (idea q2) |
| D3 | `run_env` drops the variable `github.token: env:NAME` names; `GH_TOKEN` and `GITHUB_TOKEN` are not added to `TOKEN_FLOOR`. The `GIT_CONFIG_*` entries never enter `os.environ`. (idea q3) |
| D4 | G1 adds no store command: playbook §12 gives the keychain commands and the `0600` file steps. (idea q4) |
| D5 | The keychain item is service `agentflow-github`, account `github.com` (Linux: attribute `host github.com`). (idea q5) |
| D6 | The token lookup lives in a new `github_auth.py` (the GitHub copy of `ado_auth.py`), which runs `gh auth token` itself with a minimal environment; `test_host_seams.py` and `CLAUDE.md` add it to the modules allowed to run `gh`. The forge seam's `gh` runner is not reused, because it passes the parent environment (with `GH_TOKEN`). |
| D7 | A pack's `github.token` is a `validate` error, not `personal_in_pack`'s warning: it is the one key through which a token could be committed. |
| D8 | The `gh` call's environment is `PATH`, `HOME` and, when set, `GH_CONFIG_DIR`, `XDG_CONFIG_HOME`, `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR`: what `gh` needs to find its own login, and no token variable. |
| D9 | The real-git tests reach a loopback server through a test-only seam, `AGENTFLOW_GITHUB_GIT_BASE` under `AGENTFLOW_TESTING=1`, accepted only as `http://127.0.0.1:<port>/`, as Azure's `AGENTFLOW_ADO_BASE` is. |
| D10 | In G1 the no-token line says "set `github.token` in your user config, or run `gh auth login`"; G2 may change it to name Your settings → Integrations once that field exists. |
| D11 | `run_started.github_git_auth` is the *configured* source's name (unset reads as `gh`), computed without a lookup, and only for a `github.com` HTTPS `origin` with GitHub on. |
| D12 | `explain` reads git's text and the env, never the repository, and needs no token lookup: the GitHub-scoped key in the env says a token was sent, and git's own URL in the text says the remote was GitHub. |
| D13 | G1 adds the `github-https` feature-map entry ("Reach a private GitHub repository over HTTPS") under "Hosts and lanes"; G2 extends it with the Settings field. The repository invariant outranks the issue's rollout, which put the entry in G2. (grill OQ1) |
| D14 | The GitHub variables do not touch `http.followRedirects`: git's default applies, as on the Azure path, and the playbook says to update `origin` after a rename. (grill OQ2) |
| D15 | When the user file cannot be read or `github.token` is malformed, the run still starts and `git_auth.github_source` returns `"unknown"` (`SOURCE_UNKNOWN`, valid for `run_started.github_git_auth` only, never `source_name`'s result); the first `origin` call stops the run with the `GitError` naming the key. No new start-refusal kind. (grill OQ3) |

## Open Questions

None open.

**Resolved (2026-12-12, grilling, each as recommended)**

- **OQ1 — The feature-map entry in G1.** A: G1 adds the `github-https` entry under "Hosts and lanes", because the
  repository's "feature map stays current" invariant binds and `test_feature_map.py` checks it; G2 extends the same
  entry (D13; section 9, Testing strategy, Success criteria).
- **OQ2 — Redirects.** A: keep git's default `http.followRedirects`, as the Azure path does; renamed repositories keep
  working and the playbook says to update `origin` (D14; section 3).

**Resolved (2026-12-12, API review, each as recommended)**

- **OQ3 — `run_started` when `github.token` cannot be read.** The run starts as today and `github_source` returns
  `"unknown"` (`git_auth.SOURCE_UNKNOWN`, for the event only, not in `SOURCE_NAMES`), so the log tells an unreadable
  source from a non-GitHub origin; the first `origin` call stops the run with the `GitError` that names the key (D15;
  section 7, C2, C4, Testing strategy).

## Next step

A human approves this spec (`Status: proposed` → `approved`), then `writing-plans`.
The work touches the security overlay's paths (`layers.py`) and handles a credential, so the plan adds
`security-and-hardening` and the review uses the `security-auditor` agent.
