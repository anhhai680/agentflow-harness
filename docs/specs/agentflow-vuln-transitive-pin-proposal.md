# Proposal: fix vulnerable transitive packages by pinning the patched version in the manifest, checked by the runner

Status: proposed (2026-12-22; every open question resolved the same day, awaiting approval)

Builds on the `vuln` lane (`docs/specs/agentflow-vuln-fix-proposal.md`, approved), its major-bump path
(`docs/specs/agentflow-issue-191.md`), the policy and conformance audit
(`docs/specs/agentflow-conformance-proposal.md`) and the settings rules in `CLAUDE.md`. It changes how the lane treats
a vulnerable package that the repository does not depend on directly. It adds no lane and no step.

## Objective

The `vuln` lane already patches a Dependabot alert, and it proves the fix with the repository's own scanner. For a
**transitive** package (one a dependency pulls in) it is weak in four ways:

1. **The rule is prose, not a check.** The triage prompt and the `agentflow-patch` skill say "use an override or
   resolution only for a transitive dependency no parent upgrade can reach". Nothing in the runner reads the manifest.
   A session can clear the audit by refreshing the lockfile alone, and the run is green and conformant.
2. **A lockfile-only fix is invisible and may not last.** A patch to a transitive package often changes only the
   lockfile, a diff of thousands of lines that records no decision. The next regeneration, or a parent's new release,
   can bring the vulnerable version back. A pin in the manifest is the one line a reviewer can read, and where the
   package manager honours it (Yarn and pnpm do, npm does not) it is also what makes the floor durable.
3. **The skill's table is wrong or missing for some managers.** It has `overrides` for npm and `pnpm.overrides` for
   pnpm, and nothing for NuGet, Maven or Gradle. `vuln.dependency_files` does not list `*.csproj`,
   `Directory.Packages.props` or `packages.lock.json`, so a NuGet patch is reported as "code changed outside
   dependency files".
4. **Nothing says which version the pin holds.** The triage names a `target_version`, but no later step compares it
   with what the manifest ended up saying.

**Who it's for:** a maintainer whose alerts are mostly transitive (typical for npm and NuGet) and who wants each
fix to be a small, readable, durable change, not a lockfile churn.

## The requirement

> For an npm package, agentflow MUST add the patched version into the `resolutions` object of `package.json`
> whenever it patches the package's version.

Settled with the requester (2026-12-22):

- `packages.json` is `package.json`.
- **Scope: only a bump labelled `patch`.** The pin is required for a transitive package whose fix is a patch bump
  (`4.17.20` to `4.17.21`). A minor or major bump of a transitive package is not checked for a pin.
- **Field: `resolutions` in `package.json`, for every npm-family repository.** No other field is required. That
  includes npm, which reads `overrides` and not `resolutions`, and pnpm, which does read `resolutions` (below). "Native field `resolutions`" means this field whatever the manager (confirmed 2026-12-22).

What each manager does with `resolutions` (checked 2026-12-22 against the managers' docs and pnpm's source):

- **Yarn** forces the version.
- **pnpm** v9 and v10 also force it: pnpm reads Yarn's `resolutions` for compatibility and merges it with
  `pnpm.overrides`, which wins on a conflict. pnpm v10 also reads `overrides` in `pnpm-workspace.yaml`. The current
  pnpm docs (a later major) say settings are no longer read from the `pnpm` field of `package.json`; I did not check
  whether that version still reads `resolutions`.
- **npm** reads only `overrides`; its docs never mention `resolutions`, so I take it to be ignored (inferred from the
  v11 docs, not stated by them). There the pin is a **record** of the patched version, and the audit is cleared by the
  parent upgrade or the lockfile refresh.

The agent may also add the manager's own override, which the check allows (and shape-checks) but never requires.
Sources: [pnpm `getOptionsFromRootManifest.ts`](https://raw.githubusercontent.com/pnpm/pnpm/v10.20.0/config/config/src/getOptionsFromRootManifest.ts),
[pnpm settings](https://pnpm.io/settings), [npm `overrides`](https://docs.npmjs.com/cli/v11/configuring-npm/package-json#overrides).

## Decided behaviour (proposed)

- **A transitive package fixed by a patch bump is pinned.** When the package is not a dependency the repository's
  root manifest lists, and the bump is a patch, the step is not done until `resolutions` holds the target version and
  the audit is clean. This holds even when a parent upgrade clears the alert.
- **The runner decides "transitive" and "patch", not the model.** The triage can add the pin but never remove it.
  Transitive: the runner reads the manifest at the fork commit, and a package that is in none of `dependencies`,
  `devDependencies`, `optionalDependencies` or `peerDependencies` is transitive whatever the triage says. Patch: the
  pin is required when the triage's `bump` label is `patch` **or** the triage's `current_version` and `target_version`
  both parse and agree on major and minor (`vuln_bump.parse_version`); it is dropped only when the label and the
  versions agree it is not a patch bump, and a case with no usable label and no usable versions is required. A missing
  or unreadable manifest fails toward the pin, as `vuln_bump.py` fails toward the long path.
- **The agent writes the pin and the runner checks it.** The agent edits `package.json` (the package manager can't
  write a `resolutions` entry) and lets the package manager rewrite the lockfile. The runner never edits a manifest.
  A missing or wrong pin is a failing "gate" for the patch step's existing fix loop, with a reason the agent can act
  on. After the fix loop's rounds, it is a stop for a human.
- **One version, exact, whenever the entry exists.** The pin's value is the triage's `target_version`, written as an
  exact version, at or above the alert's first patched version. A range, a tag (`latest`), a URL, a git or file spec,
  a `npm:` alias or a `workspace:` spec is refused, because a pin can redirect a package to other code. This shape rule
  applies to any `resolutions` entry for the run's package, also in a minor or major bump where no pin is required.
- **Raise, never lower, never remove.** An existing pin may be raised to the target. A pin that already satisfies it
  is left alone, and no other pin is changed.
- **The ladder for a transitive package.** 1. Upgrade the parent that pulls it in, when a parent version clears the
  advisory inside the manifest's ranges. 2. Add the pin (a patch bump). 3. If neither clears the audit, or the fix
  replaces the package, stop `needs_human`, as today. A minor or major bump takes steps 1 and 3 and may use an
  override as the skill says, with no pin check; a major bump keeps its plan path (issue #191).
- **The audit stays the judge of "fixed"; the pin check is the judge of "recorded".** Both must hold. Neither replaces
  the other.

## Design

### 1. Pin targets, by ecosystem

| Ecosystem | Where | Required pin (a patch bump of a transitive package) | Checked by the runner |
|---|---|---|---|
| npm, pnpm, Yarn | the root `package.json` | `resolutions["<pkg>"] = "<target>"` | yes, V1 |
| nuget | `Directory.Packages.props` (Central Package Management) | `<PackageVersion Include="<pkg>" Version="<v>" />`, with `CentralPackageTransitivePinningEnabled` true | no, V2 |
| nuget | per-project references | a top-level `<PackageReference Include="<pkg>" Version="<v>" />` in the project that pulls it in | no, V2 |
| Maven, Gradle, pip, uv, Go, Cargo, Ruby, Composer | the lockfile and manifests | the skill's table (a `dependencyManagement` entry, a `constraints` block, `constraint-dependencies`, a `require` line, and so on) | no, guidance only |

For NuGet, the order Microsoft documents is: find the top-level package that pulls the vulnerable one in and upgrade
it, else promote the transitive package to a top-level reference (or pin it with Central Package Management) at a
fixed version. A pin can't go below the version a dependency requests, and restore fails with NU1109 if it does. The
sources: [NuGet auditing](https://learn.microsoft.com/nuget/concepts/auditing-packages),
[Central Package Management](https://learn.microsoft.com/nuget/consume-packages/central-package-management).

Where the pin goes: the runner takes the `package.json` in the same folder as the alert's manifest. GitHub's docs don't
say whether an npm alert's `manifest_path` is the lockfile or `package.json` (the field is "the full path to the
dependency manifest file"), and either way the folder is the same, so the rule doesn't depend on it; it is worth one
live `gh api` call on a repository with npm alerts before the plan. `resolutions` counts only at a workspace's root. The
runner walks up from that folder, and if a `package.json` in an ancestor folder declares `workspaces` (an array, or an
object with `packages`) that lists the folder or a glob matching it, the pin would sit in the wrong file, so the step
stops `needs_human` and names the ancestor. A lone package, a workspace root and a root lockfile are checked as they
are. When no `package.json` sits beside the lockfile the check cannot run and the step also stops `needs_human`, and
never passes. The walk reads only `package.json` files, through the same capped JSON read, and never a glob match
on disk: it tests the folder's path against each pattern as text.

### 2. The rule module (pure) and its checks

A new module, `agentflow/transitive_pin.py`, reads no file, clock, git or `gh`, so it is unit-testable (the repository's
convention for a per-run rule). Its inputs are text and facts:

```python
@dataclass(frozen=True)
class PinRule:            # what must hold, or None when no pin is required
    package: str
    target: str           # exact version, from the human-approved triage
    first_patched: str    # from the validated alert
    required: bool        # False for a minor or major bump: only the shape rules apply to an entry that exists

def rule_for(ecosystem, triage_facts, base_manifest_text, package, first_patched) -> PinRule | None: ...   # None: not npm, or off, or a direct package
def check(rule: PinRule, head_manifest_text: str, base_manifest_text: str) -> Verdict: ...   # Verdict(ok, reason)
```

`rule_for` returns a rule when the ecosystem is `npm`, `vuln.transitive_pin` is `required` and the package is
transitive by the manifest or the triage; `required` is true when the bump is a patch by the rule above. `check`
passes only when all of these hold:

1. the manifest is JSON (`json.loads`, at most 1 MiB, duplicate keys refused), an object, and `resolutions` is an
   object when it exists;
2. when the rule is `required`, `resolutions` has a key for the package: the bare name (`lodash`, `@scope/pkg`) or
   `**/<name>`. A key that narrows it to a parent (`parent/lodash`) or to a range (`lodash@^4`) does not cover every
   path and does not count;
3. every entry for the package, in `resolutions` and in `overrides` or `pnpm.overrides` if the agent added one, has
   a value that is an exact version (`MAJOR.MINOR.PATCH` with an optional pre-release or build part, by the same
   pattern `vuln.py` uses for a version), equals `target`, and is at or above `first_patched` (compared with
   `vuln_bump.parse_version`);
4. no entry of `resolutions` in the base manifest was lowered or removed, and no entry for another package was added
   or changed.

The reason string names the field and the fact (`resolutions has no entry for lodash`, `resolutions["lodash"] is
"^4.17.21", not an exact version`), so the fix loop's feedback tells the agent what to do. Every string in a reason is
cut to 64 characters, as `vuln_bump.py` does.

Parsing JSON in the engine process is a new surface, so it is narrow: `json` from the standard library, a size cap,
a depth check, no `object_hook` that builds anything, and the text comes from the repository through `safeio` (no
symlink is followed: `safeio.read_bytes(path, limit)`) or `gitops.read_blob` at a commit. It is a manifest the package manager would read anyway. The
engine still parses no lockfile and no code.

### 3. Where the runner calls it

The patch step already ends with `expect: advisory_cleared`, whose evaluator is `bug_eval._check_cleared`. The
pin check joins it as a second failing "gate", so no new step, no new `expect` value and no change to the lane's
`explain` output (the golden files in `agentflow/tests/fixtures/explain/` cover `bug`, `design`, `eval` and `feature`,
not `vuln`, and they stay byte-identical):

- A new Executor mixin, `agentflow/pin_lane.py`, holds `_check_pinned(sr)`. `bug_eval._check_cleared` calls it after
  the probe is clean. A major bump never reaches it: it takes the plan path, whose `advisory_green` step stays as it
  is. A failing pin becomes
  `GateResult("transitive_pinned", False, False, <reason>)` for the fix loop. After the loop's rounds it stops the
  run `needs_human`, like a probe that still names an advisory.
- The mixin writes a `pin_checked` event (`ok`, `tree`, `package`, `fields`, `version`, `reason`), bound to the tree the
  same way the probe's `advisory_cleared` event is.
- `vuln.py` is over 1,000 lines and may not grow (`docs/large-files.md`), so none of this goes in it.

### 4. The audit: an obligation, bound to the tree

The policy gets one engine obligation, `transitive_pinned: {lanes: [vuln], when: transitive_pin, require:
["pin_checked"]}`, next to `vuln_reviewed`. A new condition `transitive_pin` (check `vuln_transitive_pin`,
`on_unknown: false`) is true when a `pin_checked` event, or the run's triage and manifest through `rule_for`, says a
pin is required (a transitive package and a patch bump). `conformance.py` accepts the obligation only with a passing `pin_checked` on exactly the tree
`finish` pushes. A later change to the tree (a CI fix round, a merge of the base) leaves it missing, and `finish`
runs the check again before the push, as it does for `advisory_cleared`. The item has no phase, so a mark-done never
waives it.

It is an ordinary engine obligation and not part of the engine floor: a pack can set `vuln.transitive_pin: off`,
and then `when` is false. Making it a floor was considered and rejected (Resolved below).

### 5. Triage, patch and review

- **`vuln_triage.md`**: the triage adds one fact to `signals.triage`: `parent` (for a transitive package, the one that
  pulls it in, from the lockfile). It also says that a patch bump of a transitive npm package gets a pin whatever the
  method. The runner renders the fact into `triage.md` for the approval page, and `_render_triage` cleans it to one
  line. `bump`, `current_version` and `target_version` are already there.
- **`vuln_patch.md` and the skill**: add the pin step ("for a patch bump of a transitive npm package, add the exact
  target version to `resolutions` in the root `package.json`, then let the package manager rewrite the lockfile; npm
  ignores `resolutions`, so the audit may also need its own override, at the same version"), and add NuGet,
  Maven and Gradle rows. These are additions. A change that drops or rewords existing prompt text also adds a `Retired` entry to
  `pack_fix.py` (`CLAUDE.md`).
- **`vuln_review.md`**: the reviewer checks that the pin names the package at the target version, that it is the only
  manifest change besides a parent upgrade the triage named, and that `.npmrc`, `.yarnrc.yml` and any release-age
  setting are untouched.

### 6. PR section

The "Security advisory" section that `finish` writes gets one line: `Pin: resolutions["lodash"] = 4.17.21
(transitive, via <parent>)`. It says `Pin: not required (direct dependency)` for a direct package, and
`Pin: not required (<bump> bump)` for a minor or major one, and `Pin: not checked (<ecosystem>)` where V1 doesn't
check. The parent comes from the triage, and the line is labelled as
the model's claim, like the release date.

### 7. NuGet (V2)

V1 gives NuGet the skill rows, the `dependency_files` globs and the review check, and the probe judges the fix. The
runner checks no NuGet pin in V1, because the engine has no safe XML reader to use: the standard library's
`xml.etree` is not hardened against entity expansion, and `dotnet msbuild -getProperty` would run the repository's
own MSBuild targets. V2 reads `Directory.Packages.props` and the project file with a small, DTD-refusing text check
and a size cap, or leaves it as review-only if that can't be made safe. The audit gate, a `dotnet` starter and
`init`/`detect` support belong to V2 as well. A candidate probe is `dotnet list package --vulnerable
--include-transitive`. I could not confirm from the docs I found that it exits non-zero on a finding, which
`gates.<name>.found_exit` and `ok_exit` need to say, and its availability starts at NuGet 6.14 / .NET SDK
9.0.300. Both are to be verified on a real repository before the starter ships. The probe matcher reads
advisory ids from output (`GHSA-…` in the advisory URLs), so a missing exit code is the only open part.

## Config (each key ships with its four obligations: `_PROTECTED_KEYS` entry, `validate`, a `test_config_edit` case, a playbook §14 line)

```yaml
vuln:
  transitive_pin: required     # required | off: a patch bump of a transitive package must put its version in package.json `resolutions` (npm family in V1)
  dependency_files: [...]      # adds: **/Directory.Packages.props, **/Directory.Build.props, **/*.csproj, **/*.fsproj,
                               #       **/*.vbproj, **/packages.lock.json, **/npm-shrinkwrap.json
```

`vuln.transitive_pin` is Protected: it is an audit setting, so Settings can't flip it. `validate` refuses any other
value, and it wants `vuln` in `lanes` for `required` to mean anything (a warning otherwise, not an error).
`dependency_files` changes what the PR names, and also what `ci.auto_merge` takes for a code change. MSBuild files
can run commands in a build, so the merge door counts every changed project, props or targets file as code, whatever
the list holds.

## Boundaries

- **Always:** pin a transitive npm package's patch bump at the exact target version in `resolutions`; write the pin in the manifest and let the
  package manager write the lockfile; treat the alert and the manifest as data; keep the audit as the judge of the
  fix.
- **Ask first (a stop for a human):** no `package.json` beside the lockfile; a monorepo child whose pin would have to
  go in a root the run doesn't own; the only fix is a pin to a version the repository's release-age setting
  refuses; the audit is still not clean after the pin and the parent upgrade.
- **Never:** hand-edit a lockfile; pin to a range, tag, URL, git or file spec or alias; lower or remove a pin; edit
  `.npmrc`, `.yarnrc.yml`, an ignore list, a scanner config, `dependabot.yml` or a workflow; let the runner edit a
  manifest; add a third-party import (`defusedxml` included).

## Testing

`agentflow/tests/test_transitive_pin.py` (the pure module) and `test_vuln_pin_lane.py` (the lane, with the fake agent
and the fixture repos). The cases:

| Case | Expected |
|---|---|
| a direct dependency | no pin required, patch passes as today |
| the triage says `direct`, the manifest doesn't list the package | pin required (the model can't remove it) |
| the triage says `transitive`, the manifest lists it | pin required |
| the triage says `bump: minor`, the versions say patch | pin required (either source can require it) |
| `bump: patch` with versions that say minor | pin required |
| `bump: minor` and versions agree | not required |
| no usable label and no usable versions | pin required |
| a patch bump: bare, `**/pkg` and scoped `resolutions` keys | pass |
| `parent/pkg` and `pkg@^4` keys | do not count as a pin |
| a patch bump with `overrides` only (no `resolutions`) | refused: `resolutions has no entry` |
| `resolutions` plus an `overrides` or `pnpm.overrides` entry at the same version | pass |
| an `overrides` entry with another value, or a `resolutions` entry for another package | refused |
| value `^4.17.21`, `latest`, `git+https://…`, `file:…`, `npm:other@1`, `workspace:*` | refused |
| value below `first_patched`, or not equal to `target` | refused |
| an existing pin lowered or removed | refused; one raised passes |
| unparseable JSON, oversize, duplicate keys, a non-object field | refused, no crash |
| no `package.json` beside the lockfile; a monorepo child | `needs_human` |
| the agent adds the pin on the second fix round | passes, with the loop's feedback naming the field |
| `vuln.transitive_pin: off` | no check, obligation `when` false |
| the tree changes after `pin_checked` | `finish` checks again; a stale event is not accepted |
| a minor bump with no `resolutions` entry | passes; a `resolutions` entry with a URL value is still refused |
| `validate` | `0 warnings` on this repository's pack and on both fixture packs |

Also: `test_portability.py` and `test_invariants.py` (no new third-party import, no project string),
`test_feature_map.py` (the vuln lane's entry names the pin), `test_packaging.py` (version and changelog), and
`uvx ruff@0.17.4 check .`. The full suite runs in CI only.

## Files

New: `agentflow/transitive_pin.py`, `agentflow/pin_lane.py`, `agentflow/tests/test_transitive_pin.py`,
`agentflow/tests/test_vuln_pin_lane.py`.

Changed: `bug_eval.py` (calls the pin check after a clean probe), `conformance.py` and `policy.py` (the obligation
and its evidence), `defaults/config.yaml` (the key, the obligation, the `transitive_pin` condition, the added
globs), `config.py` and `config_validate.py` (`validate`), `config_edit.py` (`_PROTECTED_KEYS`), `flow_control.py`
(`_render_triage` renders the new facts), `prompts/vuln_triage.md`, `prompts/vuln_patch.md`, `prompts/vuln_review.md`,
`skills/agentflow-patch/SKILL.md`, the `finish` PR section, `docs/feature-map.md`, playbook §10 and §14,
`CHANGELOG.md`, and the version bump in `pyproject.toml` and `agentflow/pack.py` (`CLAUDE.md`).

`config_trust.py`, `safeio.py` and `guards.py` are read, not changed. This change doesn't touch the
security-overlay paths in `CLAUDE.md`'s list, but it reads untrusted repository bytes and adds an audit obligation, so
plan and review it with `security-and-hardening` and the `security-auditor` agent anyway.

## Rollout

- **V1, npm family.** `transitive_pin.py`, `pin_lane.py`, the obligation, the key, the prompts and skill, the PR line,
  the NuGet skill rows and globs (review-only for NuGet), and the playbook note on lingering pins. One PR and a minor
  version bump. No `node-npm` or `node-yarn` starter: a pack that wants the lane writes its own `gates.audit` and
  `vuln.probe`, and the pin check works with any probe.
- **V2, NuGet.** The audit gate and starter, `detect`/`init` support, and a checked pin if a safe reader exists.
- **V3, the rest.** Maven, Gradle and the others from guidance to checks, only where an ecosystem's manifest is
  plain text the engine can read safely.

## Success criteria

- A transitive npm alert fixed by a patch bump becomes a PR whose manifest diff is a one-line `resolutions` entry,
  and the lockfile the package manager wrote. The probe is clean, and `pin_checked` passes on the pushed tree.
- Each bypass is caught by a test: a lockfile-only fix, a range or URL pin, a pin in `overrides` only, a lowered pin, a pin
  for another package, and a pin that goes stale after a later push.
- No change to the golden `explain` files, no new dependency, and `validate` prints `0 warnings`.

## Alternatives considered

- **Leave it to the prompt.** What exists today. A "MUST" the runner can't see is a wish, and the audit alone is
  satisfied by a lockfile refresh. Rejected.
- **Have the runner write the pin.** It would remove the model from the edit, but a JSON edit that keeps the file's
  indentation, key order and trailing newline is brittle, and the runner has never edited a manifest. Rejected: the
  agent edits and the runner checks.
- **Take the pin from the lockfile.** The check would parse `yarn.lock`, `package-lock.json` or
  `pnpm-lock.yaml`, which the lane's design rules out. Rejected: the probe already asks the scanner.
- **Pin only when no parent upgrade clears it.** It is the usual advice and makes less manifest noise, but it is not the
  requirement, and the pin is what survives a regeneration. Rejected: the requirement says every patch, and the lingering pin is noted in the playbook.
- **A per-manager pin field (`resolutions` for Yarn and pnpm, `overrides` for npm).** It would make the pin act in
  every manager. Not chosen: the requirement names `resolutions`, and the audit already shows when a
  pin does nothing. A pack that wants the native field can have the review ask for it.
- **Pin for every bump size.** Rejected by the requester: only a patch bump is pinned.

## Changes made by issue 266

The spec of the build, [`agentflow-issue-266.md`](agentflow-issue-266.md), records the answers to the questions this
proposal left open and the places where the code corrects it (D2–D24). **Where the two differ, that spec wins.**
Issue 299 changed D2 and D3 there: a consolidation of several locked major lines is a major bump that requires the pin.

## Changes made by issue 306

[Issue 306](agentflow-issue-306.md) amends this proposal. The pin of a pnpm workspace is checked for completeness: with a non-empty `resolutions`, `resolutions` must hold every override of `pnpm-workspace.yaml` with the same value, and an override of a target must be the exact target version. The workspace file does not have to carry an override for a target, and it may keep other packages' overrides: the branch may not add, remove or change one (a folder with a major target leaves that to the reviewer), and may not remove the file or its overrides. `package.json`'s npm `overrides` and `resolutions` must agree for a target.

## Open Questions

None.

**Resolved (2026-12-22)**
- Scope: only a bump labelled `patch` is pinned (a minor or major bump of a transitive package is not checked for a
  pin). The label is checked against the versions, and either one can require the pin.
- Field: `resolutions` in `package.json`, for every npm-family repository, and no other field is required. In npm
  repositories the agent may add `overrides` at the same version when the audit needs it; the check shape-checks it
  and never requires it. The engine reads `package.json` only, so `overrides` in `pnpm-workspace.yaml` is never checked.
- Parent upgrade: a transitive patch bump is pinned even when a parent upgrade clears the alert. The playbook notes
  that such a pin lingers and a human removes it.
- Value: an exact version only; ranges, tags and specs are refused.
- Obligation: `transitive_pinned` is a normal engine obligation, default on, that `vuln.transitive_pin: off`
  disables. It is not on the engine floor.
- NuGet: review-only in V1 (skill rows, globs, a review check); a runner-checked NuGet pin waits for V2 and a safe reader.
- Starters: no `node-npm` or `node-yarn` starter in V1.
- Monorepos: a workspace member whose pin would belong in an ancestor's `package.json` stops `needs_human`, naming the
  ancestor. Running the lane from the root is a later version.
