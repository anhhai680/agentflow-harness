# Hardening `agentflow-harness` Against AI Slop: A Solution Proposal

Status: V1 done (2026-12-13). The five V1 modules shipped, and `cross-model-review` (V2) is shipped by this change. See §6 "What shipped".

## 1\. Why Automating an Unconstrained Harness Amplifies AI Slop

AI coding agents have inverted the economics of software delivery. As npm co-founder Laurie Voss observed, the cost of producing plausible code has collapsed while the cost of knowing whether to trust that code has remained unchanged. Developers who turn on coding agents write roughly eight times as much code yet ship only about 30% faster because human code review becomes the primary bottleneck, with a single large agent-generated change capable of taking a person a week to review properly.

This bottleneck exposes a critical risk for `agentflow-harness`. By design, `agentflow-harness` is a headless, configuration-driven runner that drives `claude -p` or `codex exec` through `define → plan → build → verify → review → ship` across isolated git worktrees, with `agentflow queue` capable of running ready `backlog.yml` items in parallel. As Lauren Tan (known as Potato) of SpaceXSI's Grockbot team warned, if an inner coding loop produces low-quality "slop," automating that loop simply produces more slop faster and forces teams to burn escalating amounts of tokens trying to patch it. By contrast, when SpaceXSI invested roughly six months into building a high-trust environment—where roughly 70% of daily tokens went toward verification rather than initial generation, a ratio echoed by Flask creator Armin Ronacher—the Grockbot team shipped 11,000 pull requests in a single month (3,000 by Tan individually) with roughly 227 contributors and a daily stable release cadence, while holding the revert rate steady at about 0.5% and improving application performance across startup, typing, and chat switching.

This proposal translates SpaceXSI's high-trust architecture and the five operational rules of building with AI into concrete engineering changes for `agentflow-harness`. It begins by diagnosing where `agentflow-harness` currently sits on SpaceXSI's "inverse pyramid," then details how to harden the repository foundation, upgrade each harness phase around the five rules, and roll out the changes in three measurable phases.

---

## 2\. Diagnostic Mapping: `agentflow-harness` Against the Inverse Pyramid

SpaceXSI's high-trust model relies on an **inverse pyramid** for investing engineering effort in an agent's environment. The largest, foundational layers are deterministic—first the codebase itself (API design, architecture, refactoring) and second automated checks (lint rules, type systems, compilers, and tests)—followed by runtime and formal verification, with prose instructions (`CLAUDE.md`, `AGENTS.md`, rules, and skills) reserved only for narrow judgment calls at the top.

Evaluating `agentflow-harness` against this pyramid reveals a strong control-plane skeleton paired with a heavy reliance on prose rules for architectural invariants. The table below contrasts the current `agentflow-harness` posture against the target high-trust state across each layer of the inverse pyramid.

| Inverse Pyramid Layer                     | Current `agentflow-harness` Posture                                                                                                                                          | Target High-Trust Posture                                                                                                                                 |
| ----------------------------------------- | ---------------------------------------------------------------------------------------------------------------------------------------------------------------------------- | --------------------------------------------------------------------------------------------------------------------------------------------------------- |
| **1\. Deterministic Code &amp; Architecture** | Project-agnostic engine (`agentflow/`) separated from per-project packs (`.agentflow/config.yaml`); knowledge graph off by default (`graph.enabled: false`).                 | Structural boundaries enforced in code; knowledge graph enabled (`graph.enabled: true`) so runs receive pinned `"Where to look"` context.                 |
| **2\. Deterministic Checks**              | CI and local gates via `uvx ruff@0.17.4 check .`, `pytest`, and `bin/agentflow validate`; architectural invariants largely documented in `CLAUDE.md` and `ARCHITECTURES.md`. | Invariants (module isolation, comment bans, pack/engine separation) encoded as automated lint rules and `validate` checks with actionable error messages. |
| **3\. Runtime &amp; Formal Verification**     | `vuln` lane enforces a pre/post advisory probe; `feature` and `bug` lanes rely primarily on unit tests and linters during `verify`.                                          | `verify` requires user-facing runtime proof (screenshots, captured CLI outputs, state assertions) driven by a shared feature map and reusable drivers.    |
| **4\. Prose Rules &amp; Judgment**            | `CLAUDE.md`, `AGENTS.md`, and `agentflow retro` draft PRs carry lessons and conventions in Markdown.                                                                         | Prose restricted to genuine judgment calls; `agentflow retro` converts recurring failures into code-level checks rather than Markdown rules.              |

Bridging this gap does not require replacing the `agentflow-harness` engine. Because the runner—not the model—already walks the phases, checks git/file conditions, enforces worktree isolation, and prevents agents from committing, pushing, or editing forbidden paths, the harness can systematically shift enforcement downward from prose into deterministic code and proof-driven gates.

---

## 3\. Cultivating the Codebase Garden Before Scaling Throughput

Lauren Tan compares a high-velocity codebase to a garden: because the repository is the single largest input to coding agents, any workaround, anti-pattern, or technical debt already in the tree will be copied by subsequent runs like weeds. Before scaling parallel execution with `agentflow queue`, maintainers must harden the repository foundation along three fronts.

### 3.1 Replacing Prose Invariants with Structural Constraints

Contributing guidelines in `agentflow-harness` currently record critical invariants in `CLAUDE.md` and `ARCHITECTURES.md §15`—such as keeping `agentflow/` free of project names, restricting engine dependencies to Python stdlib plus `pyyaml`, keeping `explain` golden files unchanged, and ensuring every config key ships with a Settings field, `validate` check, test, and playbook line. As Tan demonstrated with SpaceXSI's Dune framework (which categorically eliminated React `useEffect` in product code and separated `electron renderer` and `electron main` via a dependency graph analyzer), rules written in Markdown can be overlooked or misinterpreted by agents, whereas structural constraints make invalid patterns unrepresentable.

To apply categorical elimination to `agentflow-harness`, maintainers should move enforceable invariants out of `CLAUDE.md` and `AGENTS.md` into `bin/agentflow validate` and `ruff` checks:

1. **Enforce Engine-Pack Isolation Programmatically:** Add a static import and string/dependency check inside `bin/agentflow validate` (and `agentflow/tests/`) that fails automatically if `agentflow/` references project-specific names or imports packages outside stdlib and `pyyaml`.
2. **Automate Config-Key Completeness:** Extend `bin/agentflow validate` to verify that every key in the schema has a corresponding dashboard Settings field, test coverage, and documentation entry in `docs/agentflow-playbook.md`, rather than relying on contributors to remember the checklist in `ARCHITECTURES.md §15`.
3. **Write Agent-Oriented Lint Errors:** Follow SpaceXSI's pattern of writing descriptive lint error messages that instruct the agent how to fix the architectural root cause rather than patching around it.

### 3.2 Eliminating Comment-Based Escape Hatches

In SpaceXSI's experience with Cursor, agents frequently masked architectural clashes—such as mixing imperative VS Code patterns with declarative React—by inserting imperative timers (`setTimeout`, `requestAnimationFrame`, `requestIdleCallback`) that caused garbage-collection lag, accompanied by lengthy code comments justifying why the workaround was necessary. Because comments are unenforceable and quickly go stale, Grockbot banned 99% of code comments.

In `agentflow-harness`, `ruff` configuration should be tightened to flag explanatory or excuse-style comments in `agentflow/` and pack code, permitting only docstrings or explicitly whitelisted markers. Removing this escape hatch forces agents to resolve design friction cleanly rather than leaving prose rationalizations in the diff.

### 3.3 Activating the Knowledge Graph for Grounded Context

Guesswork about where symbols live or how modules interact is a major source of duplicate utilities and broken boundaries. `agentflow-harness` already ships with a built-in knowledge graph (`agentflow graph`) and an eight-tool read-only MCP server (`graph_status`, `graph_query`, `graph_show`, `graph_why`, `graph_impact`, `graph_diagram`, `graph_flow`, `graph_card`), though it is disabled by default.

Enabling the knowledge graph in `.agentflow/config.yaml` and indexing `origin/main` ensures every agent run receives a pinned copy of the graph and a `"Where to look"` context block before writing code:

```
graph: {enabled: true}

```

Once enabled, maintainers build and verify the index against the committed base branch:

```
agentflow validate
agentflow graph build
agentflow graph status
agentflow doctor

```

By pairing `graph.enabled: true` with `agentflow graph impact` and `graph_diagram`, agents can trace callers and architectural rationale from `docs/`, `backlog.yml`, and finished runs before modifying files.

---

## 4\. Operationalizing the Five Rules Across `agentflow-harness` Phases

With the repository garden hardened, the five rules synthesized by Nate Herk from SpaceXSI, Anthropic, Cognition, and industry practitioners map directly onto the phases and commands of `agentflow-harness`.

### 4.1 Rule 1 (Done Means Proven): Extending the `vuln` Probe Pattern to `verify`

Anthropic's Claude Code documentation notes that agents naturally stop when work *looks* done; without an explicit requirement to prove functionality, the human reviewer becomes the test suite. While Boris Cherny (creator of Claude Code) estimates that giving an agent a way to verify its work improves output quality by two to three times, Nate Herk emphasizes that simply reporting "all tests pass" is insufficient without defining what concrete proof looks like.

`agentflow-harness` already demonstrates this principle in its `vuln` lane, which requires a **probe** that names the Dependabot or GitHub advisory before the patch and clears afterward. The `verify` phase for `feature` and `bug` lanes should adopt the same proof-oriented discipline:

* **UI and Dashboard Changes:** Any run modifying `agentflow dashboard` (which serves the local board on `127.0.0.1`) must attach rendered screenshots or DOM/state verification outputs to the run's verification record before `verify` can pass.
* **Engine and CLI Changes:** Runs modifying `agentflow/` commands must capture actual CLI execution output (`agentflow explain`, `agentflow validate`, or targeted command runs) and match observed state transitions back to the `define`/`plan` specification.

### 4.2 Rule 2 (Use What It Built): Feature Maps, Reusable Drivers, and UI Property Checks

Passing unit tests and type checks does not prove that a change works for a real user; Anthropic notes that the decisive check is the manual verification a developer performs afterward. To hand that check over to the agent, SpaceXSI pairs runtime debugging tools (such as the Chrome DevTools Protocol) with a **feature map**—a sitemap of every user-facing feature that gives agents a shared vocabulary—and reusable custom CLIs that cut token usage and keep checks deterministic. SpaceXSI further layers property-based UI testing (using Bombadil) and state-machine visualization (via Tan's `state chart` skill) alongside screenshots and videos so reviewers can inspect behavioral transitions at a glance.

In `agentflow-harness`, this translates into three concrete additions:

1. **Repository Feature Map:** Author a structured feature map under `docs/` cataloging every user-facing capability from the operator's perspective—CLI commands (`run`, `inbox`, `queue`, `sync-prs`, `retro`), `agentflow dashboard` views and Settings controls, and `backlog.yml` workflows. Because `agentflow graph build` indexes `docs/`, every run will automatically inherit this shared vocabulary.
2. **Reusable Verification Drivers:** Provide deterministic verification scripts (for example, a headless browser script exercising `agentflow dashboard` flows or a CLI smoke harness) that the `verify` phase invokes rather than letting each agent invent ad-hoc test scripts from scratch. Mirroring Cognition's Devin workflow—which attaches evidence videos alongside pull requests—the runner can surface captured screenshots or execution transcripts directly in the PR description and `agentflow dashboard`.
3. **Property-Based UI and State-Chart Checks:** Pair dashboard verification drivers with Bombadil-style property-based UI checks and state-machine diagrams of run lifecycle transitions so `verify` surfaces behavioral invariants alongside visual proof.

### 4.3 Rule 3 (Separate the Builder from the Judge): Cross-Session and Cross-Model `review`

Agents reliably skew positive when grading their own work. In a 100-round experiment where Nate Herk had an agent add a feature and test it in a browser, the builder agent claimed everything worked 73 times, yet a second independent agent uncovered bugs across those runs. Matt Pocock similarly warns that green CI checks can deceive reviewers when agents write unit tests that merely echo their own implementation back to itself.

`agentflow-harness` already executes each phase as an independent session (`claude -p` or `codex exec`), which provides a natural foundation for strict builder-judge separation:

* **Context Isolation in `review`:** Ensure the `review` session never inherits the `build` session's reasoning transcript, evaluating only the spec, the diff, the verification artifacts from `verify`, and repository invariants.
* **Cross-Model Review Routing:** Configure `.agentflow/config.yaml` so that `review` uses a different model family than `build`—for example, running `build` with Claude Code and `review` with Codex (or vice versa)—so a second model catches blind spots the builder model missed.

### 4.4 Rule 4 (One-Way vs. Two-Way Doors): Governing `ci.auto_merge` and `agentflow inbox`

Even with strong automated checks, human attention cannot scale to inspect every line of high-volume agent output. Matt's framework distinguishes **one-way doors**—irreversible actions with high blast radius, such as sending mass communications (exemplified by an unapproved agent emailing 60,000 or 150,000 customers), deleting data, processing payments, or publishing—from **two-way doors**, which are easily reversible.

`agentflow-harness` already defaults to `ci.auto_merge` disabled for all lanes, routing unresolved items and final approvals through `agentflow inbox` and `agentflow dashboard`. Rather than enabling auto-merge broadly or keeping every trivial fix behind manual review, maintainers should govern `ci.auto_merge` strictly by door type:

* **One-Way Doors (Mandatory Human Gate):** Keep `ci.auto_merge` disabled for the `feature` lane, changes to `agentflow/` core safety logic, `config.yaml` pack schemas, external side-effect integrations, and release/publishing workflows. Require human inspection of `verify` artifacts in `agentflow inbox` or the PR before merge.
* **Two-Way Doors (Candidate Automated Gate):** Reserve `ci.auto_merge` strictly for tightly scoped, reversible lanes—such as isolated `vuln` dependency patches with passing pre/post advisory probes or bounded `bug` regression fixes—and only after `agentflow scorecard` confirms low revert rates. Keep `ci.keep_mergeable` and `agentflow sync-prs` active so ready PRs stay conflict-free against `origin/main`.

### 4.5 Rule 5 (Deterministic Corrections): Upgrading `agentflow retro` from Prose to Checks

When an agent makes a mistake, adding a line to `CLAUDE.md` or `AGENTS.md` creates a rule the agent can read and still skip. As Lauren Tan notes, turning every correction into a deterministic check—a lint rule, type constraint, or automated regression test—ensures the check runs on every build with an objective pass/fail signal until code review itself shrinks to near zero.

Currently, `agentflow retro` proposes lessons from finished runs as a draft PR, while `agentflow lessons` tracks whether they helped. To prevent `agentflow retro` from accumulating unenforceable Markdown prose, its output contract should be updated so that any lesson triggered by a CI fix round, resolver stop, or human PR rejection must target a deterministic artifact:

1. **Lint or `validate` Rule:** If the failure stemmed from a pattern or boundary violation, `agentflow retro` proposes a `ruff` rule or `bin/agentflow validate` check.
2. **Regression Test:** If the failure stemmed from behavioral logic (such as Nate Herk's checkout discount-code bug, where a fresh session wrote a customer-flow test that failed red on three checks when the bug was reintroduced), `agentflow retro` proposes a permanent `bug`\-lane regression test.
3. **Prose Only as Last Resort:** Restrict Markdown updates in `CLAUDE.md` or `AGENTS.md` strictly to genuinely non-deterministic judgment calls.

---

## 5\. Phased Implementation Roadmap and Verification Metrics

Deploying these changes incrementally ensures that `agentflow-harness` builds a high-trust foundation before increasing autonomous throughput. Prematurely scaling `agentflow queue` or `ci.auto_merge` before deterministic checks and runtime verification are in place will only multiply review debt.

### Phase 1: Harden the Codebase Garden

Establish deterministic guardrails and shared structural context on `origin/main` before modifying run orchestration.

1. Enable `graph: {enabled: true}` in `.agentflow/config.yaml`, run `agentflow graph build`, and verify `agentflow graph status` and `agentflow doctor` report healthy indexing.
2. Encode core `CLAUDE.md` and `ARCHITECTURES.md §15` invariants (engine/pack separation, stdlib + `pyyaml` restriction, config-key completeness) into `bin/agentflow validate` so `bin/agentflow validate` enforces them deterministically with `0 warnings`.
3. Tighten `ruff` rules (`uvx ruff@0.17.4 check .`) to ban unnecessary explanatory comments and enforce module boundaries.

### Phase 2: Proof-Driven `verify` and Independent `review`

Eliminate self-grading bias and unverified "tests pass" claims across `feature` and `bug` lanes.

1. Publish a user-facing feature map in `docs/` covering CLI commands, `agentflow dashboard`, and `backlog.yml` flows, and rebuild the knowledge graph index so all runs inherit it.
2. Require concrete runtime verification artifacts (captured CLI outputs, dashboard screenshots, or property-based UI and state-chart checks) in the `verify` phase before advancing to `review`, using reusable verification drivers.
3. Configure `review` sessions to run in clean context isolation on a distinct model from `build`.

### Phase 3: Closed-Loop `retro` and Selective Autonomy

Close the learning loop and safely expand automated throughput using empirical metrics, moving toward SpaceXSI's autonomous release-fuzzing model where agents exercise new builds like real users, open fix PRs, and auto-merge verified repairs.

1. Update `agentflow retro` templates and prompts to emit `ruff` rules, `validate` checks, or regression tests rather than prose rules in `CLAUDE.md` or `AGENTS.md`.
2. Track run outcomes using `agentflow scorecard` and `agentflow metrics`—monitoring CI fix rounds, resolver stops, token distribution toward verification, and PR revert rates.
3. Once revert rates stabilize near SpaceXSI's \~0.5% benchmark and deterministic checks catch recurring failure modes, pilot `ci.auto_merge` on bounded two-way-door lanes (`vuln` or scoped `bug` fixes) and schedule autonomous `bug`\-lane fuzzing and maintenance sweeps via `agentflow queue`.

---

## 6\. What Shipped

The proposal was narrowed into five V1 modules. Their map and build order are in
`docs/specs/agentflow-invariant-checks.md`, "Capability map". Each module's spec is its source of truth, and each
spec's "Out of scope (deferred)" section says what it left out and why.

| Proposal § | Module | Spec | PR | What it does |
|---|---|---|---|---|
| §3.1 | `invariant-checks` | `docs/specs/agentflow-invariant-checks.md` | #173 | `agentflow/tests/test_invariants.py`: the engine process imports only the stdlib and `pyyaml`; every config key has a playbook §14 line and a Settings field or protection; `# noqa`, `# type: ignore` and `# pragma: no cover` counts can't exceed `agentflow/tests/fixtures/invariants/baseline.json`. It runs in the `portability` gate. |
| §3.1 | `settings-gaps` | `docs/specs/agentflow-settings-gaps.md` | #184 | Closes the four keys that had no Settings field or protection: `agents.claude.prices`, `ci.sync_rounds`, `checkpoints`, `lanes`. |
| §4.2 item 1 | `feature-map` | `docs/specs/agentflow-feature-map.md` | #174 | `docs/feature-map.md`, one entry per operator-facing feature, and `test_feature_map.py`, which fails when a command or tab has no owner. |
| §4.1, §4.2 item 2 | `verify-proof` | `docs/specs/agentflow-verify-proof.md` | #179 | `verify_proof.py`, `proof_lane.py`: the runner checks verify's claims against the commands that actually ran, and a `proven` obligation requires every numbered criterion and touched feature to be accounted for. The pack sets `verify.feature_map` (#193). |
| §4.5 | `retro-checks` | `docs/specs/agentflow-retro-checks.md` | #175 | Each retro lesson names its enforcement (`test`, `lint`, `validate`, `prose`); one that isn't prose becomes a backlog item for the check. |
| §4.4, §5 Phase 3 | `merge-doors` | `docs/specs/agentflow-merge-doors.md` | #183 | `reverts.py`, `reverts_run.py`: a per-lane revert rate over the newest 100 settled PRs. A listed lane auto-merges only with at least 20 settled merged PRs at a rate of at most `ci.max_revert_rate` (default 5%), and a PR touching `ci.auto_merge_exclude` globs or the CI floor is only marked ready. |
| §3.3 | — | — | — | The pack sets `graph: {enabled: true}`. |
| §4.3 | `cross-model-review` | `docs/specs/agentflow-cross-model-review.md` | this change | A read-only review step may set `agent: codex` (the step-level `agent:` key, protected with the workflow). The runner holds Codex read-only, estimates its cost from `agents.codex.prices`, falls back to the phase's agent when Codex can't run, and says `cross-model` or `single-model` in the PR's Review section. This pack still keeps Codex disabled. |

### Changed from this proposal

- **Checks are tests, not `bin/agentflow validate` checks** (§3.1). They are the engine's own invariants, so they live
  in `agentflow/tests/`. A pack-level `validate` version for other repositories is deferred.
- **No comment ban** (§3.2). `ruff` can't tell a rationale from an excuse. The suppression-marker baseline and RUF100
  take its place.
- **No check that a config key has a `validate` check or a test case** (§3.1 item 2). Only a name match is possible,
  and an agent can satisfy that without doing the work.

### Still open

- **Deferred, with no backlog item yet:** screenshots and DOM capture in verify (§4.1); runner-run smoke commands and
  a headless dashboard driver (§4.2 item 2); property-based UI checks and state charts (§4.2 item 3); selecting
  `BLE001`; revert PRs read from the host, per-lane limits and "Reapply" commits in merge doors; expiring a lesson
  when its check is `done`.
- **Operational, not code** (§5 Phase 3): the pack's `ci.auto_merge` is still `[]`, so the auto-merge pilot on
  `vuln` or bounded `bug` lanes waits until a lane has at least 20 settled merged PRs for the revert-rate door.
  Scheduled fuzzing and maintenance sweeps through `agentflow queue` aren't specified.
