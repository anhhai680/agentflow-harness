# Spec: GitLab L7: set up a GitLab repository with `init`, and document GitLab — V1

Status: proposed

**Depends on:** issue-284

Module `issue-285`, from GitHub issue #285. It is slice **L7**, the last one, of the approved
[`agentflow-gitlab.md`](agentflow-gitlab.md) ("the GitLab spec": §9, §10, D8, D20, D21). Line numbers are from `744d57a0`.
D1–D7 are the developer's answers to the seven idea questions. D8–D24 are derived from the issue, that spec and the code,
and D25–D28 come from the API review.

In short:

- `agentflow init` in a GitLab repository writes the lines a GitLab pack needs, and proposes gates from the job scripts of
  `.gitlab-ci.yml` on the base branch.
- The reader takes one file, follows no `include:`, and runs nothing. What it can't read becomes a note.
- `agentflow doctor` lists a GitLab job's command that no gate covers, as it does for workflow steps.
- Playbook §21 takes a developer from no token to a passing `doctor`. The other docs that list the hosts name GitLab.
- No config key is added, renamed or removed.
- **Two questions are open.** Q1: a pack without the `vuln` lane doesn't pass `validate` today, and a GitLab pack may not have that
  lane. Q2: which name `ci_checks` gets for a job with a numeric `parallel:`.

## Objective

**The problem.** GitLab runs work since L6, but setting up the pack doesn't. On a toy repository with a GitLab `origin` and the
switch on, today's `init` ignores `.gitlab-ci.yml` and writes a pack that `validate` refuses: `backlog.claim_ref` must be
`branch`, and the `vuln` lane can't run on GitLab. The setup text is spread over playbook §8, §12, §13 and §14.

**Who benefits:** a developer whose code is on `gitlab.com` or a self-managed GitLab and who has no pack yet.

**What "done" means:** in a repository with a GitLab `origin` and a connection, `init` and the next steps it prints end with
`agentflow validate` at 0 warnings, and §21 is enough to get there without reading another section first.

## Assumptions

1. L6 is merged with its contracts: the Connect form, `cfg.hosts.forge` and `integrations.GITLAB_KINDS`.
2. **Nothing here was tried on a real GitLab** (D7). See "Checks by hand".
3. Read on 2026-12-28 in GitLab's public docs (`/ci/yaml/`, `/ci/jobs/`, `/ci/yaml/yaml_optimization/`, `/ci/yaml/script/`):
   - a job whose name starts with `.` is hidden and never runs;
   - `default`, `include`, `stages`, `variables` and `workflow` are global keywords, and a `spec` header stands above a `---`;
     `image`, `services`, `cache`, `before_script` and `after_script` at the top level are deprecated but still work;
   - `before_script` runs in the same shell as `script`, right before it; `after_script` runs in a new shell;
   - `extends` merges maps but not arrays, so a job's own `script` replaces the inherited one;
   - `!reference` may stand in `script`, `rules`, `services` and other keys;
   - `parallel` is a number from 1 to 200 or a `matrix`, and a numbered job runs as `<job> 1/N` to `<job> N/N`;
   - `allow_failure` is `true`, `false` or a map with `exit_codes`.
4. Not confirmed there, so assumed:
   - a job's `when:` is one of `on_success`, `always`, `manual`, `delayed`, `on_failure` and `never`;
   - a variable is a string, a number, or a map with a `value`;
   - the runner's shell stops at the first failing command, as `bash -eo pipefail` does.

   The reader skips a value it doesn't know with a note, so a wrong assumption costs a gate, not a crash.
5. A project whose CI file isn't `.gitlab-ci.yml` can't be recognised without the API. `init` then finds no jobs.

## What changes

| Today | After L7 |
|---|---|
| `init` ignores `.gitlab-ci.yml` | on a GitLab `origin` its job scripts are read first |
| `init` writes no `backlog.claim_ref` and no `lanes` for GitLab | it writes `claim_ref: branch` and `lanes: [feature, bug]` |
| `init` proposes `vuln.sync` advice and an audit probe on GitLab | it says in one note that the vuln lane isn't available there |
| `doctor`'s `ci checks` row knows workflows and Azure pipelines | on a GitLab forge it knows `.gitlab-ci.yml` too |
| GitLab setup text is in playbook §8, §12, §13 and §14 | it is in §21; §14 keeps one line per key |
| `README.md` and `SETUP.md` ask for the `gh` login only | they say what a GitLab repository needs instead |

## Contracts

Made exact by the API review of 2026-12-28. The module has no route, message, event, stored model or config key. Its contracts are
Python functions and the text `init` writes. Every change is additive: a new keyword is keyword-only and off by default.

### Contracts this module provides

**P1. `detect_gitlab.py`** (new)

```python
FILE = ".gitlab-ci.yml"

def job_gates(src: detect._Source, notes: list[str], gates: detect._Gates) -> None
```

- It reads `FILE` with `src.read` and nothing else. It calls `gates.add` for each command it takes and appends to `notes`. It
  returns nothing and never raises for anything the file holds: a `detect._Skip` or one of `detect.UNPARSABLE` becomes a note.
- A missing file adds nothing, not even a note. A file that is broken, has a value in the file's `variables:` that `_env_of`
  refuses, or passes `MAX_JOBS` or `MAX_STEPS`, adds one note and no gate. Those limits are checked before the first `gates.add`.
- `script:` is text or a list, nested or not, of texts. A job whose `script:` holds anything else is skipped with a note.
- What it hands to `_Gates.add(name, run, cwd, step, job)`:

| Argument | Value |
|---|---|
| `name` | `""` for a command that is no check, and `detect.AUDIT` for an audit scanner, both as `_step_gate` returns them; otherwise the name below |
| `run`, `cwd` | as `_step_gate` returns them; `cwd` is always None |
| `step` | `("", <the command without its installs>)`: a GitLab command has no name of its own (section 6) |
| `job` | the job's key as text, untouched, for `Detected.ci_test_jobs`. For a job with a numeric `parallel:`, see Q2 |

- The name is `_slug(job)` when one command of the job is a check, and `_slug(job) + "_" + word` when several are. `word` is the
  first match of `detect._GATE_WORDS` in the command, in lower case. When `_slug(job)` is empty, the name `_step_gate` gave stands.
- Notes start with `.gitlab-ci.yml: ` for the file and for a grouped note, and with `.gitlab-ci.yml/<job>: skipped, ` for one job, as
  the workflow reader's do. Their wording is for people and no code may read it. `job_gates` doesn't cap them: `detect` does.

**P2. `detect.py`** (additive)

```python
def detect(repo: Path, starter: str | None = None, *, gitlab: bool = False) -> Detected
def ci_steps(repo: Path, *, gitlab: bool = False) -> tuple[list[tuple[str, str, str]], _Source]
def _ci_gates(src: _Source, notes: list[str], gates: _Gates, *, gitlab: bool = False) -> None
```

- With `gitlab=False` all three do exactly what they do today, and `detect_gitlab` isn't imported. `_ci_gates` imports it inside the
  function, because `detect_gitlab` imports `detect`.
- With `gitlab=True`, `_ci_gates` returns after `job_gates` when `gates.items` or `gates.audit` is set. Otherwise it goes on with the
  other CI files.
- `Detected` gains no field. `gate_source` stays `"ci"` for a gate from a GitLab job, so the pack and the printed text say "read
  from the CI workflows", as they do for an Azure pipeline.
- `detect(gitlab=True)` never gives an audit gate: `gates` has no `AUDIT`, `probe` is None, and one note replaces today's audit
  notes. This holds whichever file the scanner was found in. `lockfile_gates` is filled as today; P3 leaves it out of the pack.
- `ci_steps` returns `(name, command, folder)` rows as today. For a GitLab command, `name` and `folder` are `""`.

**P3. `init.py`** (additive)

```python
def pack_data(d, *, base, red=frozenset(), azure_repos=False, gitlab=False, alert_sync=False) -> dict
def render_pack(d, *, base, red=frozenset(), azure_repos=False, gitlab=False, alert_sync=False) -> str
```

- With `gitlab=True` the data gains `backlog: {claim_ref: branch}` and `lanes: [feature, bug]`, in that order and after `dashboard`.
  It never has `vuln` or `gate_sets.lockfiles`, whatever `base` and `d` hold. `render_pack` writes the two comments of section 5.
- `d` comes from `detect(gitlab=True)`. At most one of `azure_repos` and `gitlab` is true: both come from the one `hosts.forge`.
- With `gitlab=False` the output is byte-identical to today's.
- `init()` keeps its signature and exit codes. It passes one value, `hosts.forge in integrations.GITLAB_KINDS`, to `detect`,
  `pack_data` and both `render_pack` calls (the provisional pack and the written one).

**P4. `vuln_setup.init_note(forge, data, base, checks) -> str | None`** keeps its signature. It returns None for a forge in
`GITLAB_KINDS`, as for `azure_repos`. `alert_sync` is already False there.

**P5. `doctor_ci.checks(cfg, repo) -> list[Check]`** keeps its signature. The row stays `ci checks`, `warn`, with today's text and fix.

**P6. `connect_gitlab._OLD_SERVER`**, a fix text that Connect's answer carries, ends in "(playbook §21)." instead of "(playbook §14).".

**P7. `validate`'s step-lane check** (`config_validate_steps.py`, the error "lane '…' is not in `lanes`") is open: its contract is the
answer to Q1.

No other spec's "Contracts this module needs" names `issue-285` (checked 2026-12-28).

### Contracts this module needs

None of these changes.

- `integrations_run.resolve` through `init._origin_hosts(repo) -> Hosts`, which never raises, and `integrations.GITLAB_KINDS` (L0).
- `gitlab_later` and `gitlab_vuln` of `config_validate_gitlab.py` (L2).
- From `detect.py`:
  - `_Source.read(path) -> str | None`, `_Skip`, `UNPARSABLE`, `AUDIT`, `_GATE_WORDS`, `MAX_JOBS`, `MAX_STEPS` and
    `_slug(text) -> str` (at most 30 characters).
  - `_step_gate(label, step, env, shell, working_dir)`, called with `step={"run": <command>}`, `shell="bash"` and
    `working_dir=None`. It returns None for a command that only installs and raises `_Skip` for one it refuses.
  - `_env_of(owner, what)` reads `owner["env"]`, not a key of the caller's choice. The reader turns each `variables:` map into plain
    values first and calls it with `{"env": <values>}` and `"variables"`.
- `evidence_rows` in `gitlab_checks.py` (L3): `verify.ci_checks` matches a job by the exact name GitLab reports.

## Design

### 1. Which files are read

`init` resolves the host before it detects (today `detect.detect` runs first, `init.py:767`), and passes `gitlab=True` for both
kinds. `_ci_gates` (`detect.py:733`) then calls `job_gates` first. When that found a gate or an audit step, no other CI file is
read. Otherwise the workflow and Azure readers run as today (D5).

A self-managed host that no connection names resolves to GitHub, as everywhere else in agentflow, so `init` treats it as today.
§21 therefore connects first and runs `init` second. A parked GitLab repository is refused before anything is written, which is
today's behaviour.

The file is read with `_Source.read`: from the base ref, through git, with today's size cap, never from the working tree.

### 2. Parsing the file

- The loader is a subclass of `yaml.SafeLoader` with one added constructor: `!reference` gives an inert marker. Every other
  unknown tag stays an error (D9).
- The same class stops a chain of merge keys (`<<: [*a, *a, …]`), which GitLab files use a lot: when a map grows past a fixed
  number of entries while its merges are resolved, that is broken YAML. PyYAML 6.0.5 drops the repeats itself. 6.0.3 does
  not: a 327-byte file grew to 531,441 entries there (tried 2026-12-28), and the engine accepts any `pyyaml>=6`.
- Broken YAML, several documents in one file (a `spec:` header) or a top level that isn't a map: one note, and the other sources
  are tried.
- `include:` gives one note: jobs from included files aren't read. No path or URL in it is opened, printed or fetched.
- A top-level key that is a global keyword isn't a job: `default`, `include`, `stages`, `variables`, `workflow`, `spec`, `image`,
  `services`, `cache`, `before_script`, `after_script`, `types`. A key that starts with `.` is a hidden job; one note names them.
- Every other top-level map is a job. Names, commands and notes pass through the same cleaning as those of workflow files.
- The limits are today's: `MAX_JOBS` jobs, `MAX_STEPS` commands over the whole file and `MAX_NOTES` notes. Nested `script:`
  lists (YAML anchors make them) are flattened by a walk that counts every node it visits against `MAX_STEPS`, so an alias bomb
  ends in a note.

### 3. Which jobs are read

| The job has | What happens |
|---|---|
| a plain `script:` | read |
| `image:`, its own or the file's | read; one note says the image's tools must be installed on this machine (D1) |
| `services:`, its own | skipped with a note (D1) |
| `services:` of the file | read, with a note, because the job may need them |
| `rules:`, `only:` or `except:` | read; one note names the jobs to check before `gates_confirmed: true` (D2) |
| `when:` other than `on_success` or `always` | skipped with a note (D2) |
| `allow_failure:` other than `false` | skipped with a note (D2) |
| `environment:` | skipped with a note (D2) |
| `extends:` and its own `script:` | read; one note says the inherited part isn't read (D4) |
| `extends:` and no `script:` | skipped with a note (D4) |
| `trigger:`, or no `script:` at all | skipped with a note |
| `parallel:` with a `matrix` | skipped with a note, as a matrix workflow job is |
| `parallel:` with a number | read as one job |
| `!reference` in its `script:` or `variables:` | skipped with a note; other jobs go on |
| `!reference` in another key of this table | counts as present, with an unknown value |

`rules:` and `workflow:` are never evaluated. A `when: manual` inside a `rules:` entry doesn't skip the job; the note does the work.

Notes of one kind are one line that lists the jobs, at most 10 names and then "and N more", so a large file doesn't bury the rest.

### 4. From a script to gates

- Each item of the job's own `script:` is one command, and each command that isn't an install becomes one gate (D3). An item of
  several lines is one command, as a workflow `run:` block is.
- `before_script:` is never a gate. When it does more than install, a note says what it does isn't part of the gates (D4). This
  covers the job's own and the file's. `after_script:` is ignored.
- **State between commands.** GitLab runs the items in one shell, but each gate starts its own. When a command changes that shell
  (`cd`, `pushd`, `popd`, `export`, `source`, `.`, `unset`, `alias`, `set`, `eval`, or a bare `NAME=value`) and another command
  follows it, the whole job is skipped with a note to add its gates by hand (D3). `cd web && npm test` as the last item is fine, and
  so is a subshell, `(cd web && npm test)`.
- **Values only CI has.** A command that uses `$CI_…`, `$GITLAB_…` or `$[[ … ]]` is skipped with a note, and the job's other
  commands go on. That is today's rule for `${{ … }}` in a workflow.
- **Variables.** The file's and the job's `variables:` become the gate's environment, as `env:` does for a workflow step. A value
  that itself holds `$` is left out with a note, and a command that uses it is skipped.
- Today's refusals stay: a command with `--fix` or `--write`, a NUL byte, a line that mixes an install with a check.
- Gates run with the shell that workflow `bash` steps get (`-eo pipefail`, `CI=true`).

**Names.** One gate from a job takes the job's name. Several take `<job>_<word>`, with today's gate words. A job name that gives no
usable letters falls back to the command's first two words. Clashes get today's number suffix. P1 has the exact rule.

The commented `ci_checks` proposal at the end of the pack lists the job names as GitLab shows them, which is what
`verify.ci_checks` matches on GitLab. A job with a numeric `parallel:` has no single name there (Q2).

### 5. What `init` writes for GitLab

```yaml
# this engine keeps a GitLab claim on a branch, and `agentflow validate` asks for this line (playbook section 21)
backlog:
  claim_ref: branch

# the vuln lane is not available on GitLab
lanes: [feature, bug]
```

- Both kinds get both blocks (D8).
- No `vuln` block, no `gates.audit` and no `gate_sets.lockfiles`, because only the vuln lane uses them. When a job runs an audit
  scanner, one note says it was seen and that the lane isn't available. `vuln_setup.init_note` prints nothing, as on Azure Repos.
- `gates_confirmed: false` and the printed next steps stay. "0 warnings" is measured after those steps: the gates are confirmed
  and the bug-lane rule that `init` prints is added.
- `lanes: [feature, bug]` alone fails `validate` today with 16 errors. See Q1; this section assumes its option A.

### 6. `doctor`

`doctor_ci.checks` passes `gitlab=cfg.hosts.forge in GITLAB_KINDS` to `detect.ci_steps`. The `ci checks` row then lists a GitLab
command that no gate covers. It stays a warning (D6). A step from a GitLab job has no name of its own, so the row shows the
command. The tool-version row still reads workflow files only.

### 7. Playbook §21 "GitLab"

It has the shape of §19 and §20: an introduction, the Connect form, then numbered parts for doing it by hand.

| Part | Holds |
|---|---|
| Connect with the form | the three steps, what a failed check does, that it was tested with stand-ins only |
| 1. Turning it on | the two switches, which hosts each covers, what "off" and "parked" mean |
| 2. The token | the `api` scope; group or project token recommended, personal works (D8 of the GitLab spec); roles and tiers |
| 3. Connections and where the token is kept | `hostname`, `path`, longest match; keychain, file or `env:NAME` per platform; storing one by hand |
| 4. Git over HTTPS | `git_auth: token` or `credential_manager` |
| 5. Private certificates | the `tls` error, Python's and git's trust stores, `SSL_CERT_FILE` |
| 6. The pack | `init`, what it reads and skips in `.gitlab-ci.yml`, `claim_ref`, `lanes`, `verify.ci_checks` with job names |
| 7. Issues, claims and findings | short, with links to §8 and §16 |
| 8. CI, manual jobs and merging | `ci_manual_job`, `allow_failure`, child pipelines, the merge settings auto-merge needs |
| 9. Troubleshooting with `doctor` | one row per `gitlab …` check, with its fix |
| 10. Limits | the GitLab spec's "Out of scope", in the operator's words |

The setup text that is in §14 now moves here. §14 keeps one line per key and points to §21. §8 and §12 keep what a run does. Text
about how the code behaves is checked against the code, not copied from a spec. Where the two differ, the docs describe the code
and the gap gets its own issue.

Commands are written `agentflow …`, and examples use `contoso` and `fabrikam`.

### 8. Other docs

| File | Change |
|---|---|
| Playbook §12 | "GitLab (section 14)" becomes section 21; troubleshooting entries for a parked GitLab repository, a refused token and a stopped `ci_manual_job`, where they are missing |
| Playbook §13 | step 2 names `.gitlab-ci.yml` beside the workflow files |
| Playbook §14 | `lanes` and `claim_ref` say what `init` writes on GitLab; the four `gitlab*` lines are checked against `config_keys.py` |
| `ARCHITECTURES.md` | `detect_gitlab.py` in the Setup row; one sentence in the setup and safety sections on what the reader refuses |
| `CLAUDE.md` | `detect_gitlab.py` beside `detect.py` in the setup sentence. It makes no request, so the seam rule doesn't change |
| `docs/feature-map.md` | `setup` and `gitlab` say what `init` and `doctor` do on GitLab, and link the module. No id changes |
| `README.md`, `SETUP.md` | the prerequisite is `gh` for GitHub and a connection for GitLab; `SETUP.md` looks for `.gitlab-ci.yml` too |
| `connect_gitlab.py:36` | the "write the connection by hand" fix names playbook §21, with its test |
| `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py` | one `Added` line and the next minor version |

`README.md` and `SETUP.md` name neither Azure DevOps nor GitHub Enterprise today. One sentence points to §19 and §20 for them;
their setup isn't written out here.

### 9. Settings page

No config key is added, renamed or removed, so there is no field, `Locked` entry or `_PROTECTED_KEYS` change. `lanes`,
`backlog.claim_ref` and the four `gitlab*` keys keep the entries they have.

### 10. Tests

Everything runs on toy repositories. No test calls a real GitLab.

| File | Covers |
|---|---|
| `test_detect_gitlab.py` (new) | each row of the table in section 3, each rule of section 4, the parse failures and limits of section 2 |
| `test_init_gitlab.py` (new) | the two blocks for both kinds, no vuln output, the order "host first", other hosts byte-identical |
| `fixtures/repos/gitlab/` (new), `test_plug_and_play.py` | `init` → next steps → `validate` with 0 warnings → `explain` → `run --dry-run` |
| `test_doctor_ci.py` | the row on a GitLab forge, and no read of `.gitlab-ci.yml` on another forge |
| the steps check's test file | Q1's change |
| `test_connect_gitlab.py` | the new playbook section number |

`test_init.py` is over 1,000 lines and `test_detect.py` close to it, so the new cases go in new files.

A sentinel test proves that nothing from the repository runs: the toy `.gitlab-ci.yml`, its `include:` and its scripts would each
create a file if run or followed, and no such file exists after `init` and `doctor`.

## Size limits

`detect.py` has 990 lines and may not pass 1,000. It gets only the flag and the call. If that takes more than 10 lines, code moves
out of it in the same change. `detect_gitlab.py` aims for 300 lines.

## Security

`init.py` and `detect.py` are on the security overlay's list. `.gitlab-ci.yml` is untrusted: anyone who can merge to the base
branch writes it.

| Threat | Answer |
|---|---|
| A YAML tag builds an object | `SafeLoader` plus one inert marker; any other tag is an error, then a note |
| Aliases, merge keys or nesting exhaust memory or the stack | the file's size cap, the node count and the merge limit in section 2, and a `RecursionError` treated as broken YAML |
| `include:` makes `init` open a file or URL | the key is only looked at for presence |
| A script runs during `init` or `doctor` | nothing is run. `--baseline`, which a person asks for, runs the proposed gates as it does today |
| A hostile command becomes a gate unseen | `gates_confirmed: false` stays until a person reviews the gates; the command is written as it stands in the file |
| A job name or command breaks out of the pack's YAML or comments, or prints control characters | the same dump, name check and cleaning as for workflow files; no repository text in the two new comments |
| A secret in `variables:` is copied into the pack | the value is already in the repository in plain text; `_env_of`'s rules apply as for `env:` |
| Docs lead a developer to a weak setup | §21 recommends a group or project token, never puts a token on a command line, and offers no way to turn TLS checks off |

## Commands

```bash
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_detect_gitlab.py agentflow/tests/test_init_gitlab.py agentflow/tests/test_plug_and_play.py agentflow/tests/test_doctor_ci.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_detect.py agentflow/tests/test_init.py agentflow/tests/test_feature_map.py agentflow/tests/test_packaging.py --import-mode=prepend -q
uv run --no-project --with pyyaml --with pytest pytest agentflow/tests/test_portability.py agentflow/tests/test_invariants.py --import-mode=prepend -q
uvx ruff@0.17.4 check .
bin/agentflow validate
```

The full suite runs in CI only.

## Project structure

```
agentflow/detect_gitlab.py                 new: reads .gitlab-ci.yml into gates and notes
agentflow/detect.py, doctor_ci.py          the `gitlab` flag
agentflow/init.py, vuln_setup.py           the pack lines, the order, the silent vuln note
agentflow/config_validate_steps.py         Q1, option A
agentflow/connect_gitlab.py                one section number
agentflow/tests/test_detect_gitlab.py, test_init_gitlab.py, fixtures/repos/gitlab/     new
docs/agentflow-playbook.md                 §21, and the lines that point to it
README.md, SETUP.md, ARCHITECTURES.md, CLAUDE.md, docs/feature-map.md, CHANGELOG.md
```

## Code style

```python
def _skip_reason(job: dict) -> str | None:
    """Why this job is no check that a merge request must pass, or None. Presence is enough for `environment` and
    `services`: a `!reference` there counts (D10)."""
    if "services" in job:
        return "it needs `services`"
    if job.get("when", "on_success") not in ("on_success", "always"):
        return "it does not start by itself on every pipeline"
    ...
```

Docstrings say what a reader can't see. A note names the file and the job, and says what to do.

## Boundaries

- **Always:** read the base branch through git; turn what can't be read into a note; keep the output for GitHub, GitHub
  Enterprise and Azure repositories as it is; check each sentence of §21 against the code.
- **Ask first:** a new config key; reading a second file; a request to GitLab from `init`; a change to what `validate` accepts
  beyond Q1's answer.
- **Never:** follow an `include:`; run anything from the repository; load YAML with anything but the safe loader; write to
  `.gitlab-ci.yml`; edit the explain golden files or `.agentflow/**`; fix a GitLab gap found while writing the docs here.

## Success criteria

**`init`**

- [ ] For a `gitlab.com` and a self-managed `origin`, the pack has `claim_ref: branch` and `lanes: [feature, bug]`. After the
      printed next steps `validate` prints 0 warnings, with each starter.
- [ ] The toy repository's gates come from its job scripts on the base branch. A different `.gitlab-ci.yml` in the working tree
      changes nothing.
- [ ] A file that gives no gate falls back to the workflow files, then the project's scripts, then the starter.
- [ ] No vuln block, audit gate, lockfile gate or `vuln.sync` advice is written or printed.
- [ ] For GitHub, GitHub Enterprise and Azure origins, the pack and the printed text are byte-identical to today's, also when the
      repository holds a `.gitlab-ci.yml`.

**The reader**

- [ ] Every row of the table in section 3 has a test.
- [ ] An `include:`, a hidden job, a `!reference`, broken YAML, a second document, an unknown tag, deep nesting, an alias bomb
      and a merge-key bomb each give a note and exit 0.
- [ ] A job that changes its shell for a later command gives no gate and one note.
- [ ] The sentinel test of section 10 passes.

**`doctor`**

- [ ] On a GitLab forge, a job command with no gate gives a `ci checks` warning, and none once a gate runs it.
- [ ] On another forge `.gitlab-ci.yml` isn't read.

**Docs**

- [ ] §21 exists with the ten parts. Every `gitlab …` row `doctor` can print is in its table, checked by a test.
- [ ] §21 says it was not tried on a real GitLab.
- [ ] Each of the four `gitlab*` keys has its §14 line, and no text sends a reader to §14 for the setup.
- [ ] `test_feature_map.py`, `test_portability.py`, `test_plug_and_play.py` and `test_packaging.py` pass; the explain golden files
      are byte-identical; `CHANGELOG.md` has the entry and the version is bumped.

## Checks by hand

None of these was run (D7). They need a scratch project on a real GitLab.

1. Follow §21 on `gitlab.com` from no token to a passing `agentflow doctor`, noting each step that is missing or wrong.
2. In the same project, run `agentflow init` on a real `.gitlab-ci.yml` with `rules:`, `extends:` and an `include:`, and compare the
   proposed gates with what the pipeline runs.
3. Compare the job names in the commented `ci_checks` with those the merge request's pipeline shows.

## For a person to do

**The security paths are still missing from the pack.** `overlays.security.when_paths` in `.agentflow/config.yaml` holds none of
the GitLab paths, and a run can't edit that file. The lists are in [`agentflow-issue-281.md`](agentflow-issue-281.md) and
[`agentflow-issue-284.md`](agentflow-issue-284.md), "For a person to do". Please also add `agentflow/detect_gitlab.py`. This slice
changes `init.py` and `detect.py`, which are listed, so the overlay starts for it either way.

## Out of scope (deferred)

| What | Why |
|---|---|
| Following `include:`, or reading `extends:` and `!reference` targets | the issue excludes the first; the others are the same kind of work |
| Evaluating `rules:`, `workflow:` or CI variables | the issue excludes it |
| Writing or changing `.gitlab-ci.yml` | the issue excludes it |
| Asking GitLab for the project's CI file path | `init` makes no request to GitLab for detection |
| Comparing tool versions with a job's `image:` | D6 |
| The vuln lane on GitLab | the GitLab spec defers it |
| Setup guides for Azure DevOps and GitHub Enterprise in `README.md` and `SETUP.md` | §19 and §20 hold them |
| A merge limit for the workflow and pipeline readers | they load YAML as today; if wanted, its own issue |
| `lanes` in the pack `init` writes for Azure Repos | it has the same gap, but its behaviour stays unchanged here; its own issue |

## Decisions

**Answered by the developer (2026-12-28)**

| # | Decision |
|---|---|
| D1 | Jobs with an `image:` are read, with one note that its tools must be installed locally. Jobs with `services:` are skipped with a note. |
| D2 | A job with `rules:`, `only:` or `except:` is read, with a note that names it. A job that is plainly no merge check is skipped with a note: `when: manual`, `delayed` or `on_failure`, `allow_failure`, or an `environment:`. |
| D3 | One gate per command, installs dropped. When a command changes things for the next ones, the job is skipped with a note. |
| D4 | Only the job's own `script:` is read. `extends:` gets a note, and the job is skipped when it has no script. `before_script:` is never a gate, and gets a note when it does more than install. |
| D5 | `.gitlab-ci.yml` is read only when `origin` is on GitLab. It comes first there; other CI files are read only when it gives no gate. |
| D6 | `doctor`'s `ci checks` row covers GitLab jobs, as a warning. Tool versions are not compared with an `image:`. |
| D7 | L7 ships on tests with stand-ins. One walk through §21 on a real GitLab is listed as not run, and §21 says so. |

**Derived**

| # | Decision | Why |
|---|---|---|
| D8 | Both GitLab kinds get `claim_ref: branch` and `lanes: [feature, bug]` | `validate` refuses the vuln lane on GitLab, and any other `claim_ref` when claims are on and work comes from `backlog.yml` |
| D9 | Only `!reference` is added to the safe loader | it is GitLab's own tag; accepting any tag would hide broken files |
| D10 | A `!reference` skips its job only when it stands in `script:` or `variables:`; elsewhere it counts as present | what the job runs is then still known, so a gate isn't lost for nothing |
| D11 | The reader is its own module, imported only for GitLab | `detect.py` has 10 lines left |
| D12 | `init` resolves the host before detecting | D5 needs to know the host |
| D13 | A changed shell matters only when another command follows it | `cd web && npm test` works by itself as one gate |
| D14 | A command that reads `$CI_…` or `$GITLAB_…` is skipped, not the job | today's rule for `${{ … }}` |
| D15 | `variables:` become the gate's environment | the workflow reader does the same with `env:` |
| D16 | Services, images and setup of the whole file are noted, not reasons to skip | they apply to every job, so skipping would give no gate at all |
| D17 | A matrix job is skipped, a numbered `parallel:` is one job | the numbered copies run the same script |
| D18 | Notes are grouped by kind, 10 names each | most real jobs have `rules:` |
| D19 | No audit gate, vuln block or lockfile gate on GitLab | only the vuln lane uses them |
| D20 | `workflow:` isn't read | it is `rules:` for the whole pipeline |
| D21 | An unknown self-managed host is treated as today | only a connection tells agentflow what it is |
| D22 | §21 owns the setup, §14 the keys, §8 and §12 the run | one place per question, as for the other hosts |
| D23 | `README.md` and `SETUP.md` gain GitLab and a pointer for the other hosts | they list `gh` as needed for everyone, which isn't true on GitLab |
| D24 | `gitlab` is a new keyword beside `azure_repos` | callers and tests that pass `azure_repos` stay as they are |

**From the API review** (2026-12-28; precision that follows from the decisions above and the code)

| # | Decision | Why |
|---|---|---|
| D25 | `detect(gitlab=True)` drops the audit gate and its probe itself, and `pack_data(gitlab=True)` writes no `vuln` and no lockfile set whatever the starter holds | D19; three starters set `vuln.probe`, so leaving out the detected gate alone would still write the lockfile gates |
| D26 | A GitLab command's step has an empty name, and its gate name is worked out apart from it | section 6 wants the command in `doctor`'s row, and section 4 wants the job in the gate's name |
| D27 | `gate_source` stays `"ci"` with today's words | Azure pipelines already use them, and a new value would reach every reader of the field |
| D28 | A file over a limit gives no gate at all | the workflow reader does the same, and half a file would look like a whole one |

## Open Questions

- **Q1 — How does a GitLab pack without the `vuln` lane pass `validate`?** `validate` refuses `vuln` in `lanes` on GitLab
  (`config_validate_gitlab.py:56`), and the engine's default `lanes` has it (`defaults/config.yaml:278`). But when a pack writes
  `lanes: [feature, bug]`, `validate` gives 16 errors, "lane 'vuln' is not in `lanes`" (`config_validate_steps.py:233`), because the
  engine's default steps name `vuln` and the pack inherits them. Tried on a toy repository on 2026-12-28, with today's code.
  Without a change here, `init` can't meet the issue's "0 warnings". The issue didn't foresee it, and the idea step took
  `lanes: [feature, bug]` to be enough. The fix touches what `validate` accepts, so a person should decide.
  - **A (recommended).** `validate` stops reporting this when the steps come from the engine's defaults and the lane is one the
    engine's own `lanes` names. Such a step is never picked, so the error is false. A pack that writes its own steps keeps the error,
    so a misspelt lane is still found. The cost: it holds for every host, so a GitHub or Azure pack that drops a lane now validates
    too. No pack that passes today fails.
  - **B.** The same, but only on a GitLab forge. Other hosts stay exactly as they are, but `validate` then judges the same lines
    differently per host, and Azure packs keep the false error.
  - **C.** `init` writes the whole workflow into the pack without the vuln steps. `validate` doesn't change, but the pack grows by
    every phase, and later improvements to the engine's steps no longer reach it.

  What the answer fixes in P7. With A, the check adds no error when `layers.origin_of(cfg.layer_origins, "phases.<phase>.steps")` is
  `"engine"` and the engine layer's own `lanes` holds the lane. With B, the same and `cfg.hosts.forge` is in `GITLAB_KINDS`. With C, the
  check stays, and P3's data also gains `phases`. The API review saw the same 16 errors again (2026-12-28).
- **Q2 — Which name does the commented `ci_checks` line get for a job with a numeric `parallel:`?** Section 4 says the line lists the
  names as GitLab shows them. For `test` with `parallel: 5` these are `test 1/5` to `test 5/5` (GitLab's `/ci/yaml/`, read
  2026-12-28), and D17 reads the job as one, `test`. `verify.ci_checks` matches exact names (`gitlab_checks.py:278`), so `test` would
  never report. A run would wait `ci.appear_min` minutes and then run the full suite locally.
  - **A (recommended).** Such a job is left out of the line: `job_gates` passes `job=None` to `_Gates.add`. Its gates are still
    proposed. The person adds the names by hand after seeing them on a merge request, which the line's comment already asks for.
  - **B.** The line lists all N names. It is then right as written, but goes stale when N changes, and the ten names the line may hold
    (`detect_folders.MAX_CI_JOBS`) are soon used up.
  - **C.** The line lists `test`, with a note that the name must be corrected.

## Next step

The contracts were reviewed on 2026-12-28; P7 and one cell of P1 wait for Q1 and Q2. After both are answered and a person has
approved this spec: `writing-plans` with `security-and-hardening` (lane: feature).
