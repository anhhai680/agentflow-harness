# Spec: GitLab and GitLab Enterprise as code hosts and issue trackers — V1

Status: approved (2026-12-23)

Builds on `docs/specs/agentflow-azure-devops-proposal.md` (the forge and tracker seams, one switch per host, parking, the
stdlib HTTPS client) and `docs/specs/agentflow-github-enterprise-proposal.md` (connections by hostname, required
settings, per-connection tokens, the scoped git header). Their rules apply unchanged unless this spec says otherwise.
It names only what is new for GitLab.

## Objective

### The problem

agentflow runs on GitHub, GitHub Enterprise and Azure DevOps. A repository on `gitlab.com` or on a company's own GitLab
can't finish a run:

- `forge.Remote.parse` doesn't recognise a GitLab `origin`, so `integrations.resolve_hosts` treats it as `github`, and
  the first `gh` call fails.
- The runner's git calls get no token for a GitLab host.
- GitLab issues can't become Backlog cards or start a run.
- There is no switch, no doctor row and no badge that says any of this.

### What we build

1. **Two integration switches**, `gitlab.enabled` (for `gitlab.com`) and `gitlab_enterprise.enabled` (for any other
   GitLab host), both `false` by default. They behave like the other three: off means absent, a repository that needs an
   off host is parked, and switching off mid-run holds the run.
2. **GitLab as a forge:** a draft merge request (MR), its description, CI jobs and logs, the fix loop, mark ready,
   `ci.auto_merge` and `sync-prs`.
3. **GitLab as a tracker:** `--issue N`, issue cards, labels, blockers, closing links, and residual findings as issues.
4. **One client for both**, `gitlab_http.py`, over GitLab's REST API v4 with the Python standard library.
5. **Settings, doctor, dashboard and docs** at the same level as GitHub Enterprise.

### Who it is for, and what success looks like

A developer whose code is at `https://gitlab.contoso.com/fabrikam/platform/api`:

- turns on GitLab Enterprise in Your settings → Integrations, enters `gitlab.contoso.com`, `fabrikam` and a token,
  passes Test connection and saves;
- sees every `gitlab` row of `agentflow doctor` green;
- starts an issue from the Backlog and gets a ready MR with its pipeline green and the issue linked;
- keeps GitHub and Azure DevOps repositories in the same workspace, unchanged.

A developer on `gitlab.com` does the same with the GitLab switch and no hostname to enter.

## Assumptions

Correct any of these now; the design depends on them.

1. **"GitLab Enterprise" means any GitLab host other than `gitlab.com`:** self-managed (Community or Enterprise Edition)
   and GitLab Dedicated. The edition isn't checked, because every API call V1 needs is in the Free tier.
2. **Features that need Premium are used when present and never required:** blocking issue links, merged results
   pipelines and approval rules.
3. **A personal, group or project access token with the `api` scope is enough.** GitLab documents that `api` also grants
   git over HTTPS. The docs recommend a group or project token, which acts as a bot user, so the developer can still
   approve the MR. A personal token works too, with no warning (D8). The token's role must be at least Developer, or whatever the target branch requires for merging.
4. **The host is at the root of a DNS name, on port 443, with a certificate that both Python and git trust.** What each
   one trusts depends on the operating system (section 10). Relative URLs (`https://host/gitlab`, which GitLab marks
   Beta) and custom HTTPS ports are deferred.
5. **The vuln lane stays on `github.com`**, as for the other hosts.
6. **Platforms are the ones agentflow supports today:** macOS, Linux and WSL in full, and native Windows with the
   weaker guarantees that playbook §12 lists. GitLab works on all of them and changes no platform guarantee
   (section 10).

## Design

### 1. Switches and connections

```yaml
# ~/.config/agentflow/config.yaml (user file only; a pack that sets any of this is a validate error)
gitlab:
  enabled: false
  connections:
    - path: fabrikam                   # a group, user, subgroup or one project, as in the URL
      token: keychain                  # keychain (not on native Windows) | file | env:NAME; never the token itself
      git_auth: token                  # token (default) | credential_manager
gitlab_enterprise:
  enabled: false
  connections:
    - hostname: gitlab.contoso.com     # a DNS name: no scheme, port, path or userinfo; never gitlab.com
      path: fabrikam/platform
      token: env:CONTOSO_GITLAB_TOKEN
```

- `path` and `token` are required, and so is `hostname` for GitLab Enterprise. With a switch on, `validate` refuses an
  empty list or an incomplete entry.
- `gitlab.com` needs a connection too. Unlike `github.com`, there is no CLI login to borrow.
- **Matching a repository.** `path` matches the project it names, or every project in that group **and its subgroups**
  (D12). It compares whole path segments, ignoring case: `fabrikam` matches `fabrikam/platform/api` but never
  `fabrikam-labs/api`. The longest matching `path` wins, so a project's own token beats its group's. A repeated
  (hostname, path) pair is an error, so there is never a tie.
- A repository that no connection matches is parked, so a token is never used outside the path it was made for.
- A hostname can't appear in both `github_enterprise.connections` and `gitlab_enterprise.connections`: `validate` error.
- **At least one of the five switches must stay on.**
- Turning a switch off, or removing a connection, with runs in flight reuses `host_disabled`, `cause: no_connection` and
  `host_write_pending`.

### 2. Recognising a repository

- `gitlab.com` becomes a built-in host in `forge.Remote.parse`, like `github.com`. Other hosts are recognised only when a
  GitLab Enterprise connection names them, by exact hostname.
- Accepted forms are `https://<host>/<group>[/<subgroup>…]/<project>[.git]`, `ssh://git@<host>[:port]/…` and
  `git@<host>:…`. All hostile-form rules stay. A path segment equal to `-` is refused, because GitLab reserves it.
- `Remote.owner` holds the full group path (`fabrikam/platform`) and `Remote.name` the project.
- `forge.host` and `tracker.kind` accept `gitlab` and `gitlab_enterprise`. With `auto`, both follow `origin`.
- **Accepted pairs:** a GitLab tracker only with the same GitLab forge, and a GitLab forge only with its own tracker. Any
  other pair is a `validate` error, Azure Boards included: we know of no GitLab integration that completes a work item on
  merge (D5).

**A behaviour change with default settings** (the other is the token floor, section 7): a `gitlab.com` repository resolves to `github` today and fails at its
first `gh` call. It will be parked instead, with a line that says which switch to turn on (D6).
A pack that wants today's behaviour sets `forge.host: github`.

### 3. The client: `gitlab_http.py`

It follows the same rules as `ado_http.py`, and both use the shared `host_http.py` (D3):

- **Fixed origin.** Every URL is `https://<hostname>/api/v4/…`, built from the connection. Each path segment is quoted
  whole, so a project is addressed as `projects/fabrikam%2Fplatform%2Fapi`. No URL from a reply is ever followed.
- **No redirects.** GitLab redirects reads of a moved project. That becomes one clear error: "GitLab says this project has
  moved; update the repository's `origin`."
- **Token** in the `PRIVATE-TOKEN` header, added inside the client. Replies are redacted before anything records them.
- **Limits:** a timeout, a reply cap, a JSON depth cap, at most 10 pages, and one retry on a 429 with `Retry-After`.
  Pages are followed by the number in `x-next-page`, never by the `Link` URL.
- **Errors** are one `GitLabError(HostError)` with a fixed message per kind.
- **Test seam:** `AGENTFLOW_GITLAB_BASE`, honoured only as `http://127.0.0.1:<port>/` with `AGENTFLOW_TESTING=1`.

### 4. The forge: `forge_gitlab.py`

One `GitLabForge` class serves both switches; only its name and connection differ.

| Engine call | GitLab REST | Notes |
|---|---|---|
| `create_draft_pr` | `POST merge_requests` | A draft is a title starting with `Draft: `; there is no draft field. `remove_source_branch: false`. The description limit is about 1 MB, so there is no cut and no body thread. |
| `mark_ready` | `PUT merge_requests/:iid` with the title minus its draft prefix | The reply must say `draft: false`, else `HostError`. |
| `update_pr_body`, `comment` | `PUT` description, `POST notes` | Text is made safe first (section 6). |
| `pr_head` | `GET`, field `sha` | |
| `pr_merge_state` | `GET`, table below | The title is returned **without** the draft prefix, because the merge commit uses it. |
| `checks` | the MR's `head_pipeline`, then its jobs, plus external commit statuses | See "CI". |
| `checks_at` | the same, only for a pipeline proven to be for that sha | Feeds `verify.evidence: ci`. |
| `failed_log` | `GET jobs/:id/trace` | Terminal codes and section markers removed; same tail length as today. |
| `rerun` | `POST pipelines/:id/retry`, once per pipeline | Retries only failed and cancelled jobs. For a failed child pipeline, the child is retried. Not sent when a manual job the run saw waiting has since failed or been cancelled (D32). |
| `merge` | `PUT merge_requests/:iid/merge` | See "Merging". |
| `merged_branches`, `branch_merged` | `GET merge_requests?state=merged` | MRs from forks are left out. |
| `policies`, `requeue`, `publish_wip` | not used | `None`, or `HostError`, as on GitHub. |

**Merge state.** `has_conflicts` is read first, because `detailed_merge_status` reports only one reason at a time.

| GitLab says | `mergeable` / `merge_state` |
|---|---|
| `has_conflicts: true`, `conflict` | `CONFLICTING` / `DIRTY` |
| `mergeable` | `MERGEABLE` / `CLEAN` |
| `need_rebase` | `MERGEABLE` / `BEHIND` |
| `draft_status` | `MERGEABLE` / `DRAFT` |
| `ci_still_running` | `MERGEABLE` / `PENDING` |
| `ci_must_pass` | `MERGEABLE` / `PENDING`, `FAILING` or `BLOCKED`, for a running, failed or any other pipeline |
| a rule a person or a project setting must satisfy (`not_approved`, `discussions_not_resolved`, `requested_changes`, `merge_request_blocked`, `status_checks_must_pass`, …) | `MERGEABLE` / `BLOCKED` |
| `checking`, `unchecked`, `preparing`, `approvals_syncing`, any value we don't know | `UNKNOWN` / `UNKNOWN` |

A server below 15.6 has no `detailed_merge_status`, so its state is always `UNKNOWN` unless it has conflicts: runs work
there, but never auto-merge (D17).

GitLab computes this in the background, so `UNKNOWN` right after a push is normal and is polled as it is today.

**CI.**

- GitLab runs the same pipelines for a draft as for a ready MR, so none of Azure's draft handling is needed.
- Only the head pipeline counts, because it is the one GitLab itself gates on.
- A job's name is the check's name. Its result maps as follows:

| Job | Check bucket |
|---|---|
| `success` | `pass` |
| `failed` | `fail`, or `skipping` when the job has `allow_failure`: no fix round, but listed in the CI summary (D10) |
| `canceled` | `cancel` |
| `skipped`, or `manual` with `allow_failure` | `skipping` |
| `manual` without `allow_failure` | `pending`, and see "Manual jobs" |
| anything else | `pending` |

- A pipeline that failed with no jobs (a broken `.gitlab-ci.yml`) becomes one failed check named `pipeline`, carrying
  GitLab's YAML error.
- **Manual jobs (D9, D13).** When a required manual job is all the pipeline is waiting for, the run stops at once with a
  new stop kind, `ci_manual_job`, that names the job. The kind joins `config.NEVER_RESOLVED`: the runner may try to settle
  a `blocked` stop itself, and no agent can start this job. agentflow never starts a manual job, which may be a
  deployment. After the person starts it and approves the stop, the watch continues. The same stop covers a required
  manual job that blocks a child pipeline (D33), and an optional one that `verify.ci_checks` names (D34).
- **Child pipelines (D11).** A job that triggers a child pipeline counts as one check. When it fails, its report holds the
  child's failed job logs, one level deep and only for a child in the same project. Anything else is a link. The list
  comes from `pipelines/:id/trigger_jobs`, or `bridges` on servers older than 19.2.
- **Tying a pipeline to the pushed commit.** A normal MR or branch pipeline carries the pushed sha. A *merged results*
  pipeline (Premium) tests a temporary merge commit, so its sha may differ. It counts only when that commit's
  `parent_ids` contain the pushed sha. Otherwise it is never evidence, and it is ignored with `verify.evidence: local`
  too (D31).
- **No pipeline.** An MR with no pipeline and no commit status within `ci.appear_min` stops the run as `ci_failed` (D30).
  With commit statuses but no pipeline, passing ones pass only after `ci.appear_min`, and a failed one is acted on at
  once (D36).
- For `verify.evidence: ci`, a named job must be `success`. A failed job with `allow_failure` doesn't meet it. A commit
  status never meets a name; only a job or trigger job of the head pipeline does (D35).
- The `verify.ci_paths` floor gains `.gitlab-ci*.yml`, `.gitlab-ci/**` and `.gitlab/ci/**` on a GitLab forge.

**Merging** (only for a lane in `ci.auto_merge`).

- The call always sends `sha` (a moved head is a 409) and `should_remove_source_branch: false`. It never sends
  `auto_merge` or `merge_when_pipeline_succeeds`.
- **GitLab's merge method belongs to the project, not the call**; only squash can be chosen per MR. So `ci.merge_method`
  must agree with the project. `doctor` reports a mismatch beforehand, and the runner checks again before it merges:

| `ci.merge_method` | Sent | The project must have |
|---|---|---|
| `merge` | `squash: false` | a merge-commit method (plain or semi-linear), and squash not required |
| `squash` | `squash: true` | squash allowed |
| `rebase` | `squash: false` | the fast-forward method, and squash not required |

- GitLab ignores `squash: false`: the merge call can turn a squash on, never off. So with `merge` or `rebase`, an MR that
  GitLab would squash (a project default, or a person's tick) isn't merged either (D44).
- agentflow never calls GitLab's rebase endpoint: it would rewrite the branch and unpin the sha. A branch that is behind
  goes through the existing sync, which merges the target in.
- A project that uses merge trains is never auto-merged, because a direct merge would skip the train. D37 says how a
  missing setting is read.
- When the settings fit and GitLab still refuses, the run stops as `merge_failed` (D38).
- The runner sends the commit messages itself (D40).
- **When the settings don't fit, the run doesn't stop (D14).** It finishes with the MR ready for review and records
  `auto_merge_skipped` with the reason `project_settings` or `merge_train`.
- The runner polls until `state: merged`, within `ci.timeout_min`; running out of time is `MergeTimeout`.

### 5. The tracker: `tracker_gitlab.py`

A GitLab issue is close to a GitHub one, so the `issues.*` keys keep their meaning and there is no new block.

| Engine call | GitLab | Notes |
|---|---|---|
| `issue`, `issue_state` | `GET issues/:iid` | Returned in the shape callers read today. |
| `open_issues` | `GET issues?state=opened&issue_type=issue&labels=…` | At most 100, as today. |
| blockers | `GET issues/:iid/links`, type `is_blocked_by` | Blocking links are Premium; on Free the list is simply empty. One read per card; after a 429 the rest are marked unknown. |
| `add_label`, `remove_label` | `PUT` with `add_labels` / `remove_labels` | A label name with a comma is a `validate` error, because GitLab splits on commas. |
| `closing_line` | `Closes #N`; `Related to #N` for an epic | GitLab closes only on a merge into the default branch. |
| `link_pr` | `GET merge_requests/:iid/closes_issues` | `keyword` when listed. Otherwise `mention`, a new value: GitLab has no call that adds a closing link. The issue then stays open after the merge, and agentflow doesn't close it (D15). |
| `file_finding` | `POST issues`, then a `relates_to` link to the run's issue | A failed link is `Filed.link == "failed"`, never a raise. |

- Issue URLs may read `/-/issues/N` or `/-/work_items/N`; both are accepted, on the connection's host only.
- **Confidential issues** are left out of the cards, and `--issue N` refuses one. A run would copy its title and text into
  a branch name, an MR and commits that more people can read. No setting overrides this in V1 (D4).
- **Claims** stay git refs on `origin`. GitLab doesn't document custom refs, so `validate` requires
  `backlog.claim_ref: branch`, as on Azure Repos, until check 2 below passes. Claim pushes use `-o ci.skip`, so a claim
  branch starts no pipeline.

### 6. Quick actions: a risk only GitLab has

GitLab **executes** lines such as `/merge`, `/approve`, `/close` or `/assign` found in an MR description, an issue or a
comment, with the permissions of the token that posted them. agentflow posts text written by a model or copied from the
repository. Without a guard, one line in a plan could merge an MR past every check.

So all text sent to GitLab as a description or note goes through one pure function, `gitlab_text.safe`. It escapes the
leading `/` of any line that starts with optional whitespace, `/` and a letter. It applies inside code blocks too, so that
safety never depends on reading Markdown exactly as GitLab does (D16). Nothing else in the engine may build such a field, and a test enforces it.

### 7. Tokens and git

`gitlab_auth.py` follows `ghe_auth.py`: the same three sources, caching rule and errors that never hold a value. It is a
thin module over the shared `token_store.py` (D3).

| Source | Where |
|---|---|
| `keychain` | macOS Keychain (`security`) or the Linux keyring (`secret-tool`): service `agentflow-gitlab`, account `<hostname>/<path>`. Not on native Windows (D20) |
| `file` | under `<user state root>/secrets/`, readable by its owner only, through `platform_compat`: mode `0600`, or an owner-only ACL on Windows. The name is `gitlab-<hash>.token`, a hash of the lower-case (hostname, path), so slashes, letter case and names Windows reserves never matter |
| `env:NAME` | a variable of the runner's process |

- **`token` has no default**, because no source exists on every platform. The dashboard preselects `keychain` where the
  machine has one, and `file` elsewhere.
- **Token shape.** GitLab administrators can change the `glpat-` prefix, so a token is checked only for safe characters
  and length. `validate` still refuses any GitLab key whose value starts with a known prefix (`glpat-`, `gldt-`, …).
- **Agents and gates never see one.** `GITLAB_TOKEN`, `GITLAB_ACCESS_TOKEN`, `GITLAB_PRIVATE_TOKEN`, `GL_TOKEN` and
  `CI_JOB_TOKEN` join `run_env.TOKEN_FLOOR`, as does every `env:NAME` a connection names. They are dropped even with
  GitLab off (D7). A gate that uses `GITLAB_TOKEN` today (say, for a private package registry) needs another variable name;
  the changelog says so.
- **Git over HTTPS.** `git_auth: token` sends `Basic base64("oauth2:" + token)` as a `GIT_CONFIG_*` header scoped to
  `https://<hostname>/`, on that one subprocess. SSH remotes and `credential_manager` get nothing.

### 8. Doctor

For each repository on a GitLab forge or tracker, in this order. A failure in the first three ends the list.

| Row | Fails (or warns) when |
|---|---|
| `gitlab connection` | the switch is off, or no connection matches |
| `gitlab token` | the source yields no token |
| `gitlab token valid` | expired, revoked or refused, or the certificate isn't trusted (the fix is the one for this platform, section 10); **warns** within 7 days of its expiry |
| `gitlab scopes` | `api` is missing |
| `gitlab project` | the project can't be seen, the role is below Developer, or MRs (or issues) are disabled |
| `gitlab version` | **warns** below 15.6, the release that added `detailed_merge_status` |
| `gitlab git auth` | `git ls-remote origin HEAD` fails |
| `gitlab merge settings` | with `ci.auto_merge`: the project's method, squash setting or merge trains don't fit section 4; **warns** when `merge` or `rebase` meets a project that turns squash on by default (D44) |
| `gitlab ci config` | **warns** when the project's CI file path is one the `verify.ci_paths` floor doesn't cover |

No row writes anything to GitLab.

### 9. Dashboard, `init` and detection

- **Your settings → Integrations** gains two toggles and one line per saved connection. A connection is added, and its token
  replaced, in the shared Connect form (`agentflow-connect-hosts.md`): the form offers which path the token covers (D49),
  checks the token, stores it and turns the switch on, and saves nothing when a check fails (D51). A toggle turns on only when
  a listed connection has passed a check (D50). The last connection can't be removed while its switch is on.
- Routes: `POST /api/user-config/connect` takes both kinds, and `POST /api/user-config/gitlab/test|remove` serve a saved
  connection. The body names which of the two switches it is for. There is no `gitlab/token` route (D53).
- Badges read `GitLab` and `GitLab Enterprise`. MR links render for `https://<hostname>/<group…>/<project>/-/merge_requests/N`.
- Dashboard pages about one GitLab run or repository say "merge request" (D54). Event names, config keys and function names
  keep `pr`.
- `init` proposes `backlog.claim_ref: branch`, and `detect.py` reads `.gitlab-ci.yml` job scripts to propose gates, as it
  reads workflow steps today. It reads that one file from the base branch and never follows an `include:`. Which jobs become
  gates is settled in `agentflow-issue-285.md` (D56–D61).
- The GitLab pack keeps only the `feature` and `bug` lanes, and `validate` accepts the engine's default steps without
  `vuln` (D63). A numbered `parallel:` job is not proposed in `ci_checks` (D64).

### 10. macOS and Windows

agentflow supports macOS, Linux and WSL in full, and native Windows with the weaker guarantees that playbook §12 lists.
Everything in this spec is plain Python, git and HTTPS, so it behaves the same on each, apart from two things.

**Where the token is kept.**

| | macOS | Linux, WSL | Native Windows |
|---|---|---|---|
| `keychain` | yes | yes, with `secret-tool` | **no** |
| `file` | yes | yes | yes, with an owner-only ACL |
| `env:NAME` | yes | yes | yes |
| `git_auth: credential_manager` | the user's git helper | the user's git helper | the user's git helper |

- On native Windows, `token: keychain` is a `validate` error that says to use `file` or `env:NAME`. It never names a tool
  that Windows doesn't have. The dashboard doesn't offer it there.
- Windows Credential Manager isn't needed: Azure DevOps and GitHub Enterprise already work on native Windows with `file`
  or `env:NAME`, and GitLab does the same (D20). D5 of `agentflow-issue-208.md` defers it for every host.
- `token_store.py` alone answers "does this machine have a keychain, and which tool?". `validate`, `doctor` and the
  dashboard ask it; none of them tests `sys.platform` itself.

**Which certificates are trusted.** This matters for a self-managed host with a private certificate authority (CA). The
API client is Python and the git calls are git, and they don't share one trust store (D21):

| | API calls (Python) | git calls |
|---|---|---|
| macOS | OpenSSL's file, `/etc/ssl/cert.pem`. **A CA added to Keychain is not seen**; set `SSL_CERT_FILE` | git's own settings (`http.sslCAInfo`) |
| Linux, WSL | OpenSSL's default paths, or `SSL_CERT_FILE` | git's own settings |
| Native Windows | the Windows certificate store | the Windows store when `http.sslBackend` is `schannel`; otherwise `http.sslCAInfo` |

- `SSL_CERT_FILE` replaces the default file, so it must hold the public CAs as well as the company's.
- The client reports an untrusted certificate as its own error kind, `tls`, never as a general network error. `doctor`
  then prints the fix for this platform. `gitlab token valid` covers Python's side and `gitlab git auth` covers git's, so
  a machine where only one of them trusts the host is told which.
- agentflow never turns certificate checks off, on any platform.

**Rules for the code.** Any file lock, process or owner-only call goes through `platform_compat` (invariant rule 5). Text
from GitLab and from a checkout may end lines with CRLF. Docs say `agentflow`, not `bin/agentflow`, which native Windows
doesn't have.

## Security

This work touches token handling, `run_env.py`, `git_auth.py`, `layers.py`, `init.py`, `detect.py` and `intake.py`, so it
triggers the security overlay. Add `forge_gitlab.py`, `tracker_gitlab.py`, `gitlab_*.py`, `integrations_gitlab.py`,
`git_auth.py` and `run_env.py` to `overlays.security.when_paths`, together with L0's five files (D25). Plan and review every slice with `security-and-hardening` and the `security-auditor`
agent.

| Threat | Mitigation |
|---|---|
| Model or repository text runs a quick action (`/merge`) | `gitlab_text.safe` on every description and note, with a test that no other path exists |
| The token leaks into YAML, argv, events, logs or a prompt | the three sources only; sent as a header; replies redacted; a sentinel-token scan in tests |
| The token goes to another host | exact hostname match, no redirects, no URL from a reply followed, git header scoped to the host |
| The token is used outside its path | whole-segment path matching; anything else is parked |
| A confidential issue becomes public | not synced, and refused at intake |
| Merging past a rule | `sha` always sent, auto-merge flags never sent, merge trains never skipped, only `ci.auto_merge` lanes |
| CI evidence from the wrong commit | a pipeline counts only when it is proven to test the pushed sha |
| Hostile issue text or job logs | handled as untrusted text, as issue bodies and logs are today |

## Tech stack

Python 3.12+, standard library plus `pyyaml>=6`. No new dependency, and no `glab`.

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_gitlab_http.py agentflow/tests/test_forge_gitlab.py agentflow/tests/test_tracker_gitlab.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q   # the build gate
uvx ruff@0.17.4 check .          # must print "All checks passed!"
bin/agentflow validate           # must print "0 warnings"
```

The full suite runs in CI only.

## Project structure

| Path | Change |
|---|---|
| `agentflow/host_http.py`, `token_store.py` (new) | the host-neutral parts of `ado_http.py`, `ado_auth.py` and `ghe_auth.py`; those modules keep their names and behaviour |
| `agentflow/gitlab_http.py`, `gitlab_auth.py`, `gitlab_text.py` (new) | the client, the token sources, the quick-action guard |
| `agentflow/gitlab_checks.py` (new, pure) | the merge-state and job tables, and tying a pipeline to a sha |
| `agentflow/forge_gitlab.py`, `tracker_gitlab.py` (new) | the two seams |
| `agentflow/integrations_gitlab.py` (new, pure) | connection parsing and path matching |
| `agentflow/config_validate_gitlab.py`, `doctor_gitlab.py`, `gitlab_view.py` (new) | checks, doctor rows, dashboard routes |
| `agentflow/dashboard_ui/gitlab_settings.js` (new) | the two panels |
| `integrations.py`, `integrations_run.py`, `forge.py`, `tracker.py`, `layers.py`, `git_auth.py`, `run_env.py`, `ci_evidence.py`, `host_lane.py`, `detect.py`, `init.py` | a GitLab branch each |
| `agentflow/tests/fake_gitlab.py` (new) | a loopback server, in the style of `fake_ado.py` |
| `docs/` | playbook §14 lines and a new §21, feature map, `ARCHITECTURES.md`, `CLAUDE.md` seam rules |

**Size limits shape this.** `config.py`, `config_edit.py`, `backlog.py`, `doctor.py`, `dashboard.py`, `feature_lane.py` and
`pipeline.py` are over 1,000 lines and may not grow, and `ci_lane.py` is at 991. Any line added there is paid for by moving
code out in the same change. One known case: the issue URL patterns in `backlog.py` accept only `owner/repo`, so they move
behind the tracker. Another: `ci_manual_job` adds to
`NEVER_RESOLVED` in `config.py`.

## Code style

Pure rules take values and return values; the actor does the reading:

```python
def match_path(conns: Sequence[GitLabConnection], hostname: str, project: str) -> GitLabConnection | None:
    """The connection for `project` (its full path): same host, and the longest `path` that equals it or is a
    whole-segment prefix of it, ignoring case. None when no connection covers it."""
    host, wanted = hostname.lower(), project.lower() + "/"
    found = [c for c in conns if c.hostname == host and wanted.startswith(c.path + "/")]
    return max(found, key=lambda c: len(c.path), default=None)
```

Messages are one plain sentence with one fix, kept as constants and shared by every caller.

## Testing strategy

- **Pure tables:** remote forms with nested groups and hostile look-alikes; path matching (group, subgroup, project); every `detailed_merge_status`
  value plus an unknown one; every job status; `gitlab_text.safe`, including indented, CRLF and in-fence lines.
- **Shared code:** the extraction changes no behaviour. Azure and GitHub Enterprise tests keep their assertions; only
  tests that patch a moved internal name change, and only in where they patch it.
- **Fake server:** `fake_gitlab.py` records each request and whether a token was present, never its value. No test calls
  a real GitLab.
- **Parity:** one feature-lane scenario gives the same event sequence on fake GitHub, `gitlab.com` and an Enterprise host,
  apart from host fields.
- **Switches:** with both GitLab switches off, no `gitlab_http`, `gitlab_auth`, `forge_gitlab` or `tracker_gitlab` is in
  `sys.modules` after a full lane, and the fake server sees no request.
- **Seams:** `test_host_seams.py` gains the list of modules that may import the GitLab client.
- **Platforms:** the token-source table and the `tls` fixes are tested for macOS, Linux and Windows on any machine, by
  patching the platform name. CI's `windows` job runs a fixed list of tests, so `test_token_store.py`,
  `test_gitlab_auth.py` and `test_gitlab_http.py` are added to it: a real owner-only file is written, read and
  refused there (D22). From L2, `test_windows_e2e.py` also runs one feature run against `fake_gitlab.py` with
  `token: file`, up to a ready MR.
- **Secrets:** the sentinel token appears in no file, argv, event, or agent or gate environment.
- Existing tests that use `gitlab` as their "unknown host" move to another word.
- The explain golden files stay byte-identical.

## Rollout

Each slice is one PR on the feature lane, with its own version bump.

| Slice | What | Done when |
|---|---|---|
| **L0** shared code | `host_http.py` and `token_store.py`; Azure and GitHub Enterprise use them; no GitLab code; `github_auth.py` is untouched | no behaviour change; the existing tests pass, and `test_token_store.py` passes in CI's `windows` job |
| **L1** switches and settings | both switches, connections, `validate`, tokens, the client, token floor, parking, the first six doctor rows; runs are refused until L2 | defaults change nothing but the token floor (section 7) and `gitlab.com` parking (section 2); doctor is green on the fake server; `keychain` is refused on native Windows; the client and token tests pass in CI's `windows` job |
| **L2** forge: open the MR | git auth, draft MR, description, notes, ready, merge state, links, the quick-action guard, the two claim rules (D28); the `ci` step doesn't watch CI yet (D26) | a run without CI ends with a ready MR, on native Windows too (CI's `windows` job) |
| **L3** forge: CI | checks, evidence, logs, child pipelines, `ci_manual_job`, retry, the `ci_paths` floor | the fix loop and `verify.evidence: ci` pass |
| **L4** forge: merge | `ci.auto_merge`, `sync-prs`, worktree cleanup, the merge-settings row | auto-merge works, and is skipped with a reason for a mismatch or a merge train |
| **L5** tracker | intake, cards, blockers, labels, links, findings, custom claim refs | an issue card starts a run and is released at its end |
| **L6** dashboard | the Connect form for GitLab, routes, badges | a switch turns on only after a check passed (D50) |
| **L7** setup and docs | `init`, `detect.py`, playbook §21, feature map, `ARCHITECTURES.md` | `test_feature_map.py` passes |

L6 can run in parallel with L2–L5 once L1 is merged.

Until L2, the parked and no-connection lines also say that GitLab runs aren't available yet. L2 drops that sentence, and
L6 points the lines at Your settings (D23).

Until L3 a GitLab MR can be marked ready while its pipeline is failing, and its description says so (D26). Until L5 every
GitLab pack must set `autonomy.residual_findings` to `human` or `carry` (D27).

### Checks by hand (before L3)

GitLab's docs don't settle these. The developer provides a scratch project on a real server, and the results are recorded
here (D19). Check 1 needs GitLab Premium. Each check has a safe fallback, so none blocks L0–L2.

1. **Merged results pipelines:** which sha does the pipeline carry, and can the API read that commit's `parent_ids`?
   *Fallback:* such a pipeline is never evidence, unless the API shows the pushed commit among its commit's parents.
2. **Custom refs:** do push, `ls-remote`, fetch and leased delete work on `refs/agentflow/claims/*`?
   *Fallback:* claim branches.
3. **Commit statuses:** does the list also hold CI jobs? *Fallback:* rows whose id is a known job are dropped.
4. **Job logs:** does the trace call ever redirect to object storage? *Fallback:* the report says the log couldn't be read.

**Result (2026-12-25): none of the four was run.** L3 is built on the fallbacks (D29). A check run later can only loosen
one, and its result is recorded here.

### Checks by hand (L4)

**None was run (2026-12-25).** L4 is built on the fake server's tests (D43). The list is in `agentflow-issue-282.md`, "Checks
by hand": the settings reply on Free and Premium, one merge per method, a merge-train project, how squash behaves, and a
token that may not merge. A result is recorded here.

### Checks by hand (L5)

**None was run (2026-12-26).** L5 is built on the fake server's tests, and claims stay on branches because check 2 above was
not run. The list is in `agentflow-issue-283.md`, "Checks by hand": which issue types the API returns, a confidential issue the
token may not read, when `closes_issues` is complete, labels, and the roles a token needs. A result is recorded here.

### Checks by hand (L6)

**None was run (2026-12-27).** L6 is built on the fake server's tests (D55). The list is in `agentflow-issue-284.md`, "Checks
by hand": one connect on gitlab.com, one on a self-managed server, and the token page links. A result is recorded here.

### Checks by hand (L7)

**None was run (2026-12-28).** L7 is built on tests with stand-ins (D62). The list is in `agentflow-issue-285.md`, "Checks by
hand": one walk through playbook §21 from no token to a passing `doctor`, and `init` on a real `.gitlab-ci.yml`. A result is
recorded here.

## Boundaries

- **Always:**
  - the runner is the only writer to GitLab;
  - GitHub, GitHub Enterprise and Azure behaviour stays unchanged;
  - every new config key ships with its Settings field, `validate` check, test and playbook §14 line.
- **Ask first:** using `glab` or any dependency; GraphQL calls; writing to issues other than the run's own and its
  findings; any change to the engine floor.
- **Never:**
  - post unescaped text to GitLab;
  - set auto-merge, call the rebase endpoint, or skip a merge train;
  - follow a redirect with the token, or add a switch that turns TLS checks off;
  - let an agent or gate see a GitLab token.

## Success criteria

- [ ] With default switches, the explain golden files are unchanged, and the only behaviour changes are `gitlab.com`
      parking (section 2) and the token floor (section 7).
- [ ] A switch that is on with no connection, or with one that lacks a required value, is a `validate` error. All five
      switches off is refused by `validate` and by the dashboard.
- [ ] On the fake server, for `gitlab.com` and for an Enterprise host, a feature run in a nested subgroup opens a draft
      MR, fixes a failed job, and marks the MR ready.
- [ ] An MR description containing a `/merge` line reaches the server escaped.
- [ ] A pipeline that can't be tied to the pushed sha never satisfies `verify.evidence: ci`.
- [ ] Auto-merge sends the pushed sha. When the project's settings don't fit, the run finishes with the MR ready and an
      `auto_merge_skipped` reason.
- [ ] A pipeline waiting only for a required manual job stops the run as `ci_manual_job`, and the runner never settles it.
- [ ] A failed child pipeline's job logs reach the fix session.
- [ ] A connection whose `path` is one project serves that project and no other.
- [ ] An issue card starts a run; the issue gets its label and link, and is released at the end.
- [ ] A token for `fabrikam` is never sent for a repository in `fabrikam-labs`.
- [ ] On native Windows, a run with `token: file` ends with a ready MR on the fake server, a token file that another user
      can read is refused, and `token: keychain` is a `validate` error that names `file` and `env:NAME`.
- [ ] An untrusted certificate gives a `tls` error, and `doctor` prints the fix for the platform it runs on.
- [ ] The sentinel token appears nowhere it shouldn't, and no GitLab module loads with both switches off.

## Out of scope (deferred)

- **The vuln lane on GitLab:** its vulnerability API is Ultimate-only and shaped differently.
- **Relative URLs, custom HTTPS ports and `altssh.gitlab.com`:** they complicate exact host matching; add on demand (D18).
- **Windows Credential Manager as a `keychain` source:** deferred for every host (D20); it belongs in `token_store.py`, so
  that Azure and GitHub Enterprise gain it too.
- **Reading certificates from the macOS Keychain:** Python doesn't, and V1 adds no code for it; `SSL_CERT_FILE` works.
- **Logs deeper than one child level, or of a pipeline in another project:** V1 links to them.
- **GitLab code with Azure Boards:** refused in V1 (D5).
- **Moving `github_auth.py` onto the shared token code:** it serves every current user, so it is a separate change.
- **Joining a merge train:** V1 refuses to skip one.
- **Epics, iterations, weights and the work items API (Beta):** issues cover V1.
- **OAuth or device login:** token only, like the other hosts.
- **Approvals or reviewer assignment by the runner:** a person's job.

## Decisions

| # | Decision |
|---|---|
| D1 | Two switches, `gitlab` and `gitlab_enterprise`, sharing one client and one set of modules (developer, 2026-12-23). |
| D2 | A stdlib REST client, not the `glab` CLI (developer, 2026-12-23). |
| D3 | The first PR extracts the shared HTTP and token code and moves Azure and GitHub Enterprise onto it, with no behaviour change. `github_auth.py` stays as it is. |
| D4 | Confidential issues are never cards, and `--issue N` refuses them. |
| D5 | GitLab code with Azure Boards is a `validate` error in V1. |
| D6 | A `gitlab.com` repository is parked while the GitLab switch is off. |
| D7 | GitLab's token variables are always hidden from agents and gates, even with both switches off. |
| D8 | Personal, group and project tokens all work; the docs recommend a group or project one. |
| D9 | A required manual job stops the run as soon as nothing else is running. agentflow never starts one. |
| D10 | A failed `allow_failure` job doesn't fail CI and uses no fix round, but is listed. A job named in `verify.ci_checks` must still succeed. |
| D11 | A failed child pipeline's job logs are read, one level deep, in the same project. |
| D12 | A connection's `path` names a group, a subgroup or one project; the longest match wins. |
| D13 | The manual-job stop is its own kind, `ci_manual_job`, that only a person can clear. |
| D14 | Project settings that don't fit auto-merge never stop the run: the MR is left ready, with the reason recorded. |
| D15 | When the merge doesn't target the default branch, the issue is recorded as mentioned and left open. |
| D16 | A line starting with `/` is escaped everywhere, including inside code blocks. |
| D17 | GitLab below 15.6 gets a `doctor` warning; runs start, but never auto-merge. |
| D18 | Custom HTTPS ports and relative URLs are out of V1. |
| D19 | The developer provides a scratch project for the checks by hand before L3. |
| D20 | Native Windows uses `file` or `env:NAME`, as Azure DevOps and GitHub Enterprise do. `keychain` is refused there, and Credential Manager is not needed (developer, 2026-12-23). |
| D21 | Python and git each keep their own certificate trust. agentflow explains a failure per platform and never bypasses it. |
| D22 | The shared token code, the GitLab client and one full GitLab run are tested in CI's `windows` job. |
| D23 | Until the Settings toggles exist, the parked and no-connection lines name the config key and the user config, and say that GitLab runs aren't available yet (developer, 2026-12-24). |
| D24 | Until the Settings panel exists, `doctor`'s `gitlab token` fix gives the exact file path or keychain names, and the playbook shows the keychain commands. No new command (developer, 2026-12-24). |
| D25 | A person adds the security paths, `integrations_gitlab.py` and L0's five files included, in one separate change before L2 (developer, 2026-12-24). |
| D26 | Until L3 the `ci` step doesn't watch CI on GitLab: it marks the MR ready, records `ci_not_watched`, and the MR description tells the reviewer to check the pipeline (developer, 2026-12-24). |
| D27 | Until L5 `autonomy.residual_findings: issue` is a `validate` error on a GitLab forge; use `human` or `carry` (developer, 2026-12-24). |
| D28 | The claim rules of section 5 (`backlog.claim_ref: branch`, and `ci.skip` on claim pushes) come with L2, not L5 (developer, 2026-12-24). |
| D29 | L3 is built on the fallbacks of the checks by hand, which were not run (developer, 2026-12-25). |
| D30 | From L3 on, an MR with no pipeline and no commit status within `ci.appear_min` stops the run as `ci_failed` and stays a draft. L2 marked it ready (developer, 2026-12-25). |
| D31 | A pipeline that can't be tied to the pushed commit is ignored in both `verify.evidence` modes (developer, 2026-12-25). |
| D32 | A pipeline isn't retried when a job the run saw waiting as `manual` in it has since failed or been cancelled. The run stops as `ci_failed` naming the job (developer, 2026-12-25). |
| D33 | A child pipeline blocked by a required manual job stops the run as `ci_manual_job`, one level deep and in the same project (developer, 2026-12-25). |
| D34 | With `verify.evidence: ci`, an optional manual job named in `verify.ci_checks` counts as required (developer, 2026-12-25). |
| D35 | With `verify.evidence: ci`, a commit status never meets a name in `verify.ci_checks`, unlike on GitHub and Azure. It still has to pass before the MR is ready (developer, 2026-12-25). |
| D36 | An MR with commit statuses but no head pipeline passes only after `ci.appear_min` (developer, 2026-12-25). |
| D37 | A settings reply without `merge_trains_enabled` means no merge train, but only when the merge method and the squash option are readable. A value that isn't true or false is an `unknown` skip (developer, 2026-12-25). |
| D38 | When the settings fit and GitLab still refuses the merge, the run stops as `merge_failed` with the likely cause. The MR and the settings are read again first, and a moved head, a mismatch or a merge train found then is a skip (developer, 2026-12-25). |
| D39 | Before a merge, a pipeline GitLab still reports as running is waited out for at most `ci.timeout_min`, then stops the run as `ci_failed`. An `UNKNOWN` state gets a few short tries, then is a skip (developer, 2026-12-25). |
| D40 | The runner sends `<MR title> (!N)` and the commit trailer for every commit GitLab will create, and nothing for `rebase`. This overrides the project's templates (developer, 2026-12-25). |
| D41 | Only the project's own merge settings are checked. A branch rule's squash option is a documented limit (developer, 2026-12-25). |
| D42 | Only an MR merged into `project.fork_from` counts as merged, as on Azure (developer, 2026-12-25). |
| D43 | L4 ships on the fake server's tests, with its checks by hand listed as not run (developer, 2026-12-25). |
| D44 | GitLab ignores `squash: false`, so with `ci.merge_method: merge` or `rebase` an MR that GitLab would squash isn't merged. It is left ready with a `project_settings` skip, and nothing is written to the MR to turn squash off. This narrows the table in section 4 (developer, 2026-12-25). |
| D45 | When merging the MR won't close the issue (D15), one line in the MR description says so and that someone has to close it by hand. Nothing extra is posted on the issue (developer, 2026-12-26). |
| D46 | `--issue N` accepts any type GitLab's issues API returns for that number, unless it is confidential. A number it doesn't return, such as an epic's, gets a clear "not found" error. Cards are type `issue` only (developer, 2026-12-26). |
| D47 | A card's blockers are read at most once every 10 minutes. A card marked unknown is tried again at the next refresh, and a start still checks the current state. The interval is fixed, with no setting (developer, 2026-12-26). |
| D48 | An issue's confidentiality is checked once more right before the run's branch is first pushed. If it is confidential, or GitLab can't be read, the run stops as `blocked` with nothing pushed, and a retry checks again. There is no check after that push (developer, 2026-12-26). |
| D49 | The Connect form offers a choice of path, with the group that directly holds the project preselected. The developer can pick that project alone or a group further up (developer, 2026-12-27). |
| D50 | A toggle turns on when at least one listed connection has passed a check. A token stored by Connect counts, because Connect checks it first. A variable that is only set doesn't count (developer, 2026-12-27). |
| D51 | A failed check always stops Connect, and so does a token, scope or access that couldn't be checked. Expiry within 7 days, a GitLab older than 15.6 and no local repository to try git on are shown and don't stop it (developer, 2026-12-27). |
| D52 | The form links to the personal token page with the `api` scope filled in and to the chosen group's or project's token page, and recommends the second where it is available (developer, 2026-12-27). |
| D53 | There is no `gitlab/token` route: tokens go only through the shared `connect` route. This narrows the route list first written in section 9 (developer, 2026-12-27). |
| D54 | Dashboard pages about one GitLab run or repository say "merge request", with "MR" on short links. Shared command-line and Inbox texts, and totals that can mix hosts, keep "pull request" (developer, 2026-12-27). |
| D55 | L6 ships on the fake server's tests, with its checks by hand listed as not run (developer, 2026-12-27). |
| D56 | `init` reads a `.gitlab-ci.yml` job with an `image:`, with one note that the image's tools must be installed locally. A job with `services:` is skipped with a note (developer, 2026-12-28). |
| D57 | A job with `rules:`, `only:` or `except:` is read, with a note that names it. A job that is plainly no merge check is skipped with a note: `when: manual`, `delayed` or `on_failure`, `allow_failure`, or an `environment:` (developer, 2026-12-28). |
| D58 | Each command of a script is one gate, without the installs. When a command changes things for the next ones, the job is skipped with a note (developer, 2026-12-28). |
| D59 | Only a job's own `script:` is read. `extends:` gets a note, and `before_script:` is never a gate (developer, 2026-12-28). |
| D60 | `.gitlab-ci.yml` is read only when `origin` is on GitLab. It comes first there, and other CI files are read only when it gives no gate (developer, 2026-12-28). |
| D61 | `doctor`'s `ci checks` row covers GitLab jobs, as a warning. Tool versions are not compared with a job's `image:` (developer, 2026-12-28). |
| D62 | L7 ships on tests with stand-ins, with one walk through playbook §21 on a real GitLab listed as not run. §21 says so (developer, 2026-12-28). |
| D63 | On every host, `validate` reports no step-lane error for the engine's default steps when a pack leaves out a lane they name, such as `vuln`. A pack's own steps are still checked (developer, 2026-12-28). |
| D64 | A job with a numeric `parallel:` is left out of the commented `ci_checks` line, and one note gives the names GitLab reports for it (developer, 2026-12-28). |

D20–D22 come from the macOS and Windows review on 2026-12-23, after the first approval; the developer approved them the
same day. D23–D25 answer the idea questions of L1 (`agentflow-issue-279.md`), D26–D28 those of L2
(`agentflow-issue-280.md`), D29–D36 those of L3 (`agentflow-issue-281.md`, D35–D36 from its API review), D37–D44 those of
L4 (`agentflow-issue-282.md`, which records D44 as its D32), D45–D48 those of L5 (`agentflow-issue-283.md`), D49–D55 those
of L6 (`agentflow-issue-284.md`), and D56–D64 those
of L7 (`agentflow-issue-285.md`, D63–D64 from the questions its API review left).

D3–D19 were put to the developer with a recommendation, and each was accepted (grilling, 2026-12-23).

## Open Questions

None.
