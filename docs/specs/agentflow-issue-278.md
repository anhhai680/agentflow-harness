# Spec: GitLab L0: the shared HTTP and token code moves into `host_http.py` and `token_store.py` — V1

Status: proposed

**Depends on:** none

Module `issue-278`, from GitHub issue #278. It is slice **L0** of the approved
[`agentflow-gitlab.md`](agentflow-gitlab.md) ("the GitLab spec": Rollout, D3, D20, D22 and §10), and it adds no GitLab
code. The answers to the five idea questions are settled and recorded as D1–D5. D6–D14 are derived from the issue, the
GitLab spec and the code at `3ab94442`. Line numbers are from that commit.

In short:

- `agentflow/host_http.py` gets the host-neutral parts of `ado_http.py`.
- `agentflow/token_store.py` gets the keychain and token-file code that `ado_auth.py` and `ghe_auth.py` each hold a copy
  of. It becomes the one place that says which keychain tool a machine has.
- Azure DevOps and GitHub Enterprise use both modules and behave as they do today, with one deliberate exception: an
  auth error no longer carries a chained exception that can hold a token (D3).

## Objective

**The problem.** The GitLab client and token sources (L1) need code that lives inside the Azure and GitHub Enterprise
modules. The keychain and token-file code already exists twice there, nearly word for word. Without this move, GitLab
would add a third copy of security-sensitive code, and a fix in one copy could miss the others.

**Who benefits:** contributors, and the agents of later runs, who build L1 or fix how a token is read or stored.
Operators should notice nothing.

**What "done" means:** each piece of shared code is defined once, the existing tests keep their assertions, and a real
owner-only token file is written, read and refused in CI's `windows` job.

## Assumptions

1. Stored tokens must survive the update. A token saved by 3.106 is found, replaced and forgotten by the new version,
   and the other way round, so the item shapes and file names below are exact.
2. `github_auth.py` stays as it is, with its own copy of the keychain code (D3 of the GitLab spec).
3. No pack, prompt or skill names a moved function: a pack is config only.

## What must not change

The two hosts differ today, so the shared code takes each difference from its caller:

| | Azure DevOps | GitHub Enterprise | Where it lives after |
|---|---|---|---|
| Keychain service | `agentflow-ado` | `agentflow-ghe` | host, in `KeychainItem.service` |
| macOS account | `<org>` | `<hostname>/<organization>` | host, in `KeychainItem.account` |
| `secret-tool` attributes | `service`, `org` | `service`, `host`, `org` | host, in `KeychainItem.attributes` |
| `secret-tool` label | `agentflow Azure DevOps <org>` | `agentflow GitHub Enterprise <hostname>/<organization>` | host, in `KeychainItem.label` |
| Forget on Linux | looks the item up, then clears it | clears it, and never reads a token | host, in `KeychainItem.lookup_before_clear` |
| Token file | `ado-<org>.token` | `ghe-<hostname>-<organization>.token` | host: `token_file` |
| Token shape, read | 1–4096 letters and digits | 1–255 letters, digits, `_`, `-` | host: `_checked` |
| Token shape, store | 20–256 letters and digits | as read, with no leading `-` | host: `store` |
| Trailing newline in `env:NAME` | refused as `malformed` | one is dropped | host (D8) |
| Caching | only the Entra token of `az_cli` | every token found, keyed on the user file's mtime | host |
| Errors | `AdoAuthError` | `GhEnterpriseAuthError` | host: `_error`, `_fix`, `_REASONS` |

These are the same for both today and become shared: the 10-second tool timeout, the 4096-byte file limit, the minimal
environment of the tool, the refusal of a relative `PATH` entry, the checks around the file read, and the owner-only
write.

## Contracts

There is no route, message, event or config key. The contracts are two Python modules.

### Contracts this module provides

**C1: `agentflow.token_store`.** An actor module: it reads files and runs the platform's keychain tool. It imports the
stdlib, `platform_compat` and `safeio`, and nothing else from the engine.

```python
TOOL_TIMEOUT_S = 10
FILE_MAX_BYTES = 4096

Fail = Callable[[str], Exception]     # a kind -> the host's own error; it returns the error, and this module raises it

@dataclass(frozen=True)
class KeychainItem:
    """Where one host keeps one token. It holds names only, never a token."""
    service: str
    account: str                              # macOS: `-a`
    attributes: tuple[tuple[str, str], ...]   # Linux: the pairs after `service <service>`, in order
    label: str                                # Linux: `--label`
    lookup_before_clear: bool = False         # Linux: `forget` looks the item up before it clears it

def platform_name() -> str                                       # `sys.platform`, read at each call
def keychain_tool(platform: str | None = None) -> str | None     # None asks about this machine

def read_keychain(item: KeychainItem, fail: Fail) -> str
def save_keychain(item: KeychainItem, secret: str, fail: Fail) -> None
def clear_keychain(item: KeychainItem, fail: Fail) -> bool       # see the table for what False means

def read_file(path: Path, fail: Fail) -> str
def write_file(path: Path, secret: str, fail: Fail) -> None
def remove_file(path: Path, fail: Fail) -> bool                  # False when there was none
```

**The platform.** `keychain_tool` answers `security` for `darwin`, `secret-tool` for a name that starts with `linux`, and
None for anything else, as `integrations.keychain_tool` does today. It doesn't check that the tool is installed. With no
argument it asks `platform_name()`.

**The patch points.** This module calls `platform_name()` and `keychain_tool()` through its own globals, the second always
with no argument. Every other module calls them as `token_store.<name>()` and never imports the bare name. So one patch
of `token_store.platform_name` or `token_store.keychain_tool` reaches every caller.

**The commands.** The tool runs by its absolute path, with these arguments and nothing else. `S`, `A` and `L` are the
item's `service`, `account` and `label`, and `ATTRS` is its `attributes` flattened to `name value name value`:

| Function | `security` (macOS) | `secret-tool` (Linux) |
|---|---|---|
| `read_keychain` | `find-generic-password -s S -a A -w`; exit 44 is `missing` | `lookup service S ATTRS`; exit 1 with an empty stdout is `missing` |
| `save_keychain` | `-i`, with stdin `add-generic-password -U -s S -a A -w <secret>\n` | `store --label L service S ATTRS`, with stdin `<secret>` and no newline |
| `clear_keychain` | `delete-generic-password -s S -a A`; exit 44 returns False | `clear service S ATTRS`. With `lookup_before_clear`, the `lookup` runs first, and its "missing" returns False without a `clear` |

- Any other exit status that is not 0 is `tool_failed`. Exit 0 from the last command makes `clear_keychain` return True.
- **On Linux without `lookup_before_clear`, `clear_keychain` never returns False.** It returns True or raises
  `tool_failed`, because no token may be read to find out. That is how GitHub Enterprise behaves today.
- The value that `lookup_before_clear` reads is dropped: it is not decoded, checked or returned.
- The environment is built from scratch: `PATH` (empty when unset), `HOME` when it is set, and for `secret-tool` only,
  `DBUS_SESSION_BUS_ADDRESS` and `XDG_RUNTIME_DIR` when they are set. Stdin is closed when the table gives none.

**The kinds.** `fail` is called with one of these, exactly where today's code uses it. The set is closed: each host looks a
kind up in its own `_REASONS`, so a later change that adds a kind teaches it to every caller in the same change.

| Kind | When | Raised by |
|---|---|---|
| `no_tool` | the platform has no keychain, or the tool is not at an absolute path on `PATH` | the three keychain functions |
| `tool_failed` | the tool can't start, times out or exits with an error; or removing the file gets an `OSError` | the three keychain functions, `remove_file` |
| `missing` | the keychain has no such item, or there is no such file | `read_keychain`, `read_file` |
| `malformed` | the stored bytes are not ASCII; or `save_keychain` refuses an input (D9) | `read_keychain`, `read_file`, `save_keychain` |
| `refused_file` | the file is not a regular file, not owner-only, too large, or was swapped during the read; or it can't be written | `read_file`, `write_file` |

**Reading.** `read_keychain` and `read_file` return ASCII text with at most one trailing `\n` dropped. The text can be
empty: `empty` is the host's kind, and the host then checks the token's shape.

**Saving.** `save_keychain` checks `service`, `account` and `secret` against D9 on every platform, before it looks for a
tool. An empty value is refused too. It doesn't check `label` or `attributes`, which only ever become separate arguments
of `secret-tool`. It doesn't refuse a leading `-` either: that stays the host's rule.

**The file.**

- `write_file` creates the parent folder when needed and makes it owner-only. It then writes `secret` plus one `\n` as a
  new owner-only file, or replaces whatever is at `path`.
- `write_file` does **not** check `secret`. The host must pass non-empty ASCII with no newline, as `store` in both hosts
  already ensures.
- `remove_file` removes whatever is at `path` without following a link, and returns False when nothing is there.

**Errors.**

- A fault of the tool or the file system reaches the caller only as what `fail` returns.
- **No error is raised from inside an `except` block, and `fail` is not called from inside one**, so the raised error has
  `__cause__` and `__context__` both None (D3, D7). This holds as long as the caller isn't itself handling an exception.
- A token reaches a tool only through its stdin, never argv.

**Importing it is always allowed**, even with every host switched off: it loads no host module and reads nothing at import.

**C2: `agentflow.host_http`.** Everything about an HTTPS exchange that does not depend on the host. It imports the
stdlib and `forge.HostError`, and nothing else from the engine.

```python
TIMEOUT_S = 30
DEPTH_MAX = 64
RETRY_AFTER_MAX_S = 60

Fail = Callable[[str], HostError]     # called with "refused" or "network"

def segment(text: object) -> str                                       # was `_segment`
def redact(text: str, secrets: Iterable[str]) -> str                   # an empty secret is skipped
def depth_ok(data: object) -> bool                                     # was `_depth_ok`
def parse_json(body: bytes, secrets: Iterable[str]) -> tuple[bool, object]    # was `_json`
def retry_after(headers: http.client.HTTPMessage) -> int | None        # was `_wait`
def exchange(request: urllib.request.Request, cap: int, fail: Fail, *,
             direct: bool = False) -> tuple[int, http.client.HTTPMessage, bytes]    # was `_exchange`
```

- `segment` quotes one path segment whole, so `/` becomes `%2F`; `.` and `..` become `%2E` and `%2E%2E`. Anything but a
  non-empty string is a `ValueError`.
- `redact` replaces each secret it is given with `[redacted]`, in the order given. Which strings those are is the host's
  business: Azure's `_forms` (the token and its two base64 forms) stays in `ado_http.py`. **`secrets` is a collection of
  strings, never one bare string**: Python would accept that and redact its single characters. `ado_http.redact(text,
  token)` keeps taking one token.
- `depth_ok` is True when lists and objects nest at most `DEPTH_MAX` deep. A bare value has depth 0.
- `parse_json` returns `(ok, data)`. An empty or all-whitespace body is `(True, None)`. A body that is not UTF-8 JSON, or
  nests too deep, is `(False, None)`. The text is redacted before it is parsed.
- `retry_after` returns whole seconds from 0 to `RETRY_AFTER_MAX_S`, and a larger number becomes that maximum. It returns
  None when the header is absent or is not 1 to 6 ASCII digits, such as a date or a negative number.
- `exchange` makes one round trip and returns `(status, headers, body)`:
  - It never retries, sleeps or judges a status. An HTTP error status is a reply, not a fault.
  - It verifies TLS with the default context, and `TIMEOUT_S` limits each socket operation, not the whole call.
  - `body` is at most `cap + 1` bytes. **The caller must check `len(body) > cap`**: that is how it learns the reply was
    too large.
  - A body that ends before its `Content-Length` is returned short, not reported. `parse_json` then refuses it as JSON.
  - It doesn't check the URL. The host builds it from a fixed origin.
  - `direct=True` ignores the proxy settings. Azure passes it only while its loopback test seam is on, as today.
- `exchange` calls `fail` with one of two kinds, and a transport fault reaches the caller only as what `fail` returns. As
  in C1, `fail` is called and its error raised outside any `except`, so nothing is chained.

| Kind | When |
|---|---|
| `refused` | the reply is a redirect that `urllib` would follow. Nothing is sent to the new address |
| `network` | anything else that kept a reply from arriving: DNS, a refused connection, TLS, a timeout, an error while reading the body, or a URL or header that Python refuses to send |

- **A 3xx that `urllib` would not follow is returned as a status**: a 300 or a 304, one with no `Location`, or one that
  points to a scheme other than HTTP, HTTPS or FTP. The host must refuse it, as Azure's `_status_error` does.
- The two kinds are a closed set. `AdoError` looks a kind up in `MESSAGES`, so an unknown one would be a `KeyError`. When
  L1 adds `tls`, the same change must keep an untrusted certificate `network` for Azure, or give Azure a `tls` message.
- The redirect handler and the opener are private to this module.

### Contracts this module needs

`safeio` (`ensure_dir`, `write_new`, `replace_file`, `remove`, `read_bytes`), `platform_compat` (`owner_only`,
`make_owner_only`) and `forge.HostError`, all unchanged. `owner_only` answers False when it can't tell, and
`make_owner_only` raises `OSError`, on every platform.

What later slices need is in the GitLab spec, §3, §7 and §10. C1 and C2 fit it: L1 can name its own service, account and
file, and can turn `refused` into its "this project has moved" text. No other spec names a contract it needs from
`issue-278`.

## Design

### 1. `ado_auth.py` and `ghe_auth.py`

Each keeps its docstring's rules, its public functions, its error class, message texts and token shapes, and gains one
small function that builds its `KeychainItem` from a connection. Each passes `lambda kind: _error(kind, conn)` as `fail`.

- **Removed from both:** `_platform`, `_tool_name`, `_find`, `_run`, `_keychain_get`, `_read_file`, `_store_file`,
  `_MAC_MISSING` and `_BUS`, with no alias left behind. The `no_tool` fix text asks `token_store.keychain_tool()`.
- `ado_auth.py` also drops its own `TOOL_TIMEOUT_S` and `FILE_MAX_BYTES`, which nothing outside it reads. Its
  `refused_file` text uses `token_store.FILE_MAX_BYTES`.
- **Kept in `ado_auth.py`:** the whole `az_cli` path, with its own `_az_exe` and `_az`; `git_env`; `stop_text`.
- **Kept in `ghe_auth.py`:** the cache, `gh_env` and the source names, plus `TOOL_TIMEOUT_S` and `FILE_MAX_BYTES` as
  one-line aliases of the shared values, because its tests read them.
- The order of checks in `store`, `forget` and `token` does not change. A bad token is still refused before any process
  runs or file is made.

### 2. `ado_http.py`

It keeps `AdoError`, `KINDS`, `MESSAGES`, the policy patterns, the origins, the test seam, `base_url`, `_url`, the
authorization header, the retry on a 429, `_status_error`, `request`, `pages`, `redact(text, token)` and `_redact`.
It passes `AdoError` itself as `fail`. `git_auth.py`, `doctor.py` and `finding_issues.py`, which use `redact`,
`_seam_port` and `_ORIGINS`, need no change.

`TIMEOUT_S`, `DEPTH_MAX`, `RETRY_AFTER_MAX_S`, `_RETRY_AFTER`, `_REDACTED`, `_Refuse`, `_opener`, `_segment`, `_depth_ok`,
`_json`, `_wait` and `_exchange` leave `ado_http.py` with no alias (D12). No other module or test reads them.

### 3. One answer about the keychain

- `integrations.keychain_tool` is removed (D2). `integrations.py` stays pure.
- `config_validate_rules._keychain_problem` calls `token_store.keychain_tool()`, and `token_store.platform_name()` for
  the words "native Windows". Its own `_platform` is removed. Its messages do not change. Its docstring, which says it
  imports only `config`, `integrations` and the stdlib, gains `token_store`.
- `dashboard.py:835` calls `token_store.keychain_tool()`. The import joins an existing line, because the file is over
  1,000 lines and may not grow.
- `doctor` already gets its answer through the auth modules' errors, so it needs no change.
- `github_auth.py` keeps its own copy, and a test keeps the two equal.

### 4. The chained exception (D3)

When a keychain tool prints a token and then hangs, `subprocess.TimeoutExpired` holds that output, and today's
`raise ... from exc` ties it to the auth error. `UnicodeDecodeError` does the same with the bytes it could not decode,
and `from None` only hides it from a traceback: it stays in `__context__`. The shared code therefore notes the fault
inside the `except` and raises after it, as `ado_http._exchange` already does:

```python
done = None
try:
    done = subprocess.run([exe, *args], capture_output=True, timeout=TOOL_TIMEOUT_S, env=env, **feed)
except (subprocess.SubprocessError, OSError):
    pass  # raised below: the exception can hold the tool's output, and so a token
if done is None:
    raise fail("tool_failed")
return done
```

`ado_auth._az` gets the same fix. Kinds and messages stay the same.

### 5. Tests

**Existing tests** change only where they patch, never in what they assert:

| File | Change |
|---|---|
| `test_ado_auth.py`, `test_ghe_auth.py`, `test_dashboard.py` | `_platform` is patched as `token_store.platform_name` |
| `test_dashboard.py` (`test_token_route_tool_errors`) | `ado_auth._tool_name` is patched as `token_store.keychain_tool` |
| `test_ghe_auth.py` | `subprocess.run` is patched through `token_store` |
| `test_dashboard_js_keychain.py` | calls `token_store.keychain_tool` |
| `test_validate_keychain.py` | patches `token_store.platform_name`; the equality test compares `github_auth._tool_name()` with `token_store.keychain_tool()`, for the same four platforms |

`ado_auth` and `ghe_auth` leave that equality test because they no longer have an answer of their own. A new seam test
replaces it.

**New `test_token_store.py`** passes on macOS, Linux and native Windows:

- *The real file:* write, read back and replace an owner-only file; refuse one that others can read (mode `0644` on
  POSIX, a read grant to Users through `icacls` on Windows); refuse a folder, a symlink and a file over 4096 bytes;
  report `missing`; remove. This part must not be skipped on Windows.
- *The keychain tool,* with `subprocess.run` recorded and the platform name patched, so it needs no shell script: the
  exact argv and stdin of read, save and clear for an Azure-shaped and a GitHub Enterprise-shaped item on both tools,
  including which one looks up before it clears, and that the other never answers False on Linux; the minimal
  environment; a relative `PATH` entry; exit status 44 on macOS and 1 on Linux; no tool on Windows.
- *Newlines:* `tok\n` reads as `tok`, and `tok\n\n` keeps one newline, so the host refuses it.
- *Errors:* for each kind, `__cause__` and `__context__` are None. A sentinel token in a timeout's output, or beside a
  byte that is not ASCII, is nowhere in the error.
- *Inputs:* `save_keychain` refuses an account or secret with a space, a quote or a newline before any process runs.

**Also new:**

- `test_ado_auth.py`: a timed-out `az` whose output holds a sentinel leaves nothing chained to the error.
- `test_ghe_auth.py`: a keychain value that ends in two newlines is still `malformed` (D8).
- `test_host_seams.py`: `host_http.py` and `token_store.py` import only the engine modules named in C1 and C2; only
  `token_store.py` and `github_auth.py` hold the string `secret-tool` as a value.

`host_http.py` gets no test file of its own. `test_ado_http.py` runs every function of it against a real loopback
server and does not change at all.

### 6. CI, docs and version

- `.github/workflows/ci.yml`: `agentflow/tests/test_token_store.py` joins the `windows` job's list. Nothing else in the
  workflow changes (D5).
- `ARCHITECTURES.md` §5: one row for `host_http.py` and `token_store.py`; the `ado_auth.py`, `ado_http.py` and
  `ghe_auth.py` rows say what they use.
- `CHANGELOG.md`: a `Changed` line for the move and a `Fixed` line for the chained exception. Then the version bump, to
  `3.107` or past `main` if it has moved on.
- Unchanged: `docs/feature-map.md`, playbook §14 (no config key) and `pack_fix.py` (no engine prompt changes).

## Security

This is token handling, so the plan and the review use `security-and-hardening` and the `security-auditor` agent. The
overlay's path list does not name these modules, so **the plan states in its own words that this work moves the owner-only
file permission checks**; the word "permission" triggers the overlay (D4).

| Threat | Mitigation |
|---|---|
| The move loses a stored token | exact argv, attribute and file-name tests for both hosts |
| A token leaks through an error | the kinds carry no value; nothing is chained; sentinel tests |
| A token leaks through argv | tokens go through stdin only; tests check each argv |
| A name or token breaks out of the `security -i` command line | each host checks first, as today, and `save_keychain` refuses as well (D9) |
| A planted tool runs | only an absolute path found on `PATH` |
| Another user reads or swaps the file | the checks before and after the read, and the owner-only write, move unchanged |
| A host that is off gets loaded | the shared modules import no host module, and a test checks it |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_token_store.py agentflow/tests/test_ado_auth.py agentflow/tests/test_ghe_auth.py agentflow/tests/test_ado_http.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_validate_keychain.py agentflow/tests/test_dashboard_js_keychain.py agentflow/tests/test_validate_ghe.py agentflow/tests/test_dashboard_ghe.py agentflow/tests/test_integrations.py agentflow/tests/test_host_seams.py agentflow/tests/test_github_auth.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_dashboard.py -k "azure or token or integrations or remove" --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
```

No step runs the full suite by hand. The runner runs it once, because this run edits a workflow file (D5).

## Project structure

- New: `agentflow/host_http.py`, `agentflow/token_store.py`, `agentflow/tests/test_token_store.py`.
- Edited, code: `ado_http.py`, `ado_auth.py`, `ghe_auth.py`, `integrations.py`, `config_validate_rules.py`,
  `dashboard.py`, and `pack.py` (the version only).
- Edited, tests: the files in Design §5.
- Edited, other: `.github/workflows/ci.yml`, `ARCHITECTURES.md`, `CHANGELOG.md`, `pyproject.toml`.

## Boundaries

- **Always:** move a check with its order and its comment intact; pass each host difference in as a value; raise outside
  the `except`; keep a token out of argv, messages and `repr`.
- **Ask first:** any other behaviour change, including one the Windows test shows to be needed outside
  `token_store.py`; moving code that this spec doesn't name.
- **Never:** import a host module from the shared ones; name a host in them; change a keychain item's shape, a token
  file's name, or an error's kind or text; edit `github_auth.py`, `.agentflow/**`, the `explain` goldens or the
  invariants baseline; change an existing assertion; skip the real-file tests on Windows.

## Success criteria

- [ ] `host_http.py` and `token_store.py` provide C1 and C2, and import only what those allow.
- [ ] `ado_auth.py` and `ghe_auth.py` define none of the names Design §1 removes, and neither runs a keychain tool.
- [ ] `integrations.keychain_tool` is gone. `validate` and the dashboard ask `token_store`.
- [ ] Existing tests changed only as Design §5 lists, and `test_ado_http.py` and `test_github_auth.py` not at all.
- [ ] No error from `token_store`, `ado_auth` or `ghe_auth` carries a chained exception that holds a token.
- [ ] CI is green, and the `windows` job's log shows the real-file tests of `test_token_store.py` as run, not skipped.
- [ ] `agentflow/tests/fixtures/explain/*.txt` and the invariants baseline are byte-identical, and `dashboard.py` has no
      more lines than before.
- [ ] The plan and the review ran with the security overlay.
- [ ] The module map, the changelog and the version are updated, and `uvx ruff@0.17.4 check .` prints
      `All checks passed!`.

## For a person to do

The run can't do these, so the PR body lists them:

1. Add `ado_http.py`, `ado_auth.py`, `ghe_auth.py`, `host_http.py` and `token_store.py` to the pack's
   `overlays.security.when_paths` in a separate change (D4).
2. File a follow-up issue for the same chained exception in `github_auth.py`, at lines 207 and 263 (D3).

## Out of scope (deferred)

- All GitLab code, config keys and switches, and the `tls` error kind of `host_http`: L1.
- `github_auth.py`: it serves every current user, so it moves in its own change.
- Windows Credential Manager as a `keychain` source (D20 of the GitLab spec). It would go in `token_store.py`.
- The Azure CLI token path, apart from the small fix of D3.
- Sharing the retry loop, the paging or the status mapping of `ado_http.py`: they encode Azure's rules.

## Decisions

From the idea questions, each answered as recommended:

- **D1 (q1).** The whole keychain and token-file lifecycle moves, including the keychain save and delete and the file
  delete that the issue does not list. L1 then adds no third copy.
- **D2 (q2).** `integrations.keychain_tool` is removed. The two tests that call it keep their expected values and
  change only the module they call.
- **D3 (q3).** The chained-exception leak is closed in the shared code and in `ado_auth._az`. It is the one behaviour
  change. `github_auth.py` gets a follow-up issue.
- **D4 (q4).** The developer adds the five modules to the security list in a separate change. In this run, the plan's
  wording triggers the overlay.
- **D5 (q5).** The run edits `ci.yml`, and the full local suite that follows from it is accepted once.

Derived while drafting:

- **D6.** The shared code takes a `fail` function instead of raising its own error for the host to translate. A
  translation would have to happen inside an `except`, which is how an exception gets chained.
- **D7.** D3 also covers `UnicodeDecodeError`, which holds the raw bytes of a stored value. The question named only the
  timeout, but the issue's rule is that no chained exception holds a token.
- **D8.** The shared read drops the one trailing newline, so `ghe_auth._checked` must stop dropping one for the keychain
  and file sources, and keep doing it for `env:NAME`. Otherwise a value with two trailing newlines would start to be
  accepted.
- **D9.** `save_keychain` builds a command line for `security -i`, so it refuses a service, account or secret that is
  not made only of ASCII letters, digits, `.`, `_`, `-` and `/`. Every value the two hosts accept passes, so nothing
  changes for them. It protects a later host that forgets its own check.
- **D10.** `parse_json` moves with the depth check, though the issue names only the check. It is host-neutral, and it
  holds the rule that a reply is redacted before it is parsed.
- **D11.** `keychain_tool` keeps its platform argument, now optional, so one function serves the callers and the tests.
- **D12.** A moved private name leaves no alias. A test that still patched the old name would pass without testing
  anything.
- **D13.** `_az_exe` stays a near-copy of the shared tool lookup. It belongs to the `az_cli` path, which the issue keeps
  in `ado_auth.py`.
- **D14.** This is one spec and one PR. The two modules are independent, but the rollout makes L0 a single slice.

## Open Questions

None. The idea questions are answered (D1–D5), and the issue, the GitLab spec and the code settle the rest.

**Resolved (2026-12-23, API review)**

1. Checked C1 and C2 against `ado_auth.py`, `ghe_auth.py`, `ado_http.py`, `integrations.py` and their tests, and against
   what the GitLab spec expects of both modules (§3, §7, §10). There is no route, message or stored model. The signatures
   did not change. The contracts now also state what today's code does at the edges: the exact commands and exit
   statuses, who raises each kind, what `clear_keychain` answers on Linux, which 3xx replies come back as a status, the
   `cap + 1` rule, the preconditions on `secret` and `secrets`, the patch points, and that both sets of kinds are closed.
   These describe today's behaviour and D1–D14, so nothing needed a new question, and no decision record changes.

## Next step

The API review is done. A human approves this spec (edit `Status: proposed` to `approved`), then `writing-plans` writes
the plan with `security-and-hardening`.
