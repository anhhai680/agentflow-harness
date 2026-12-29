# Vendored skills

These project skills replace three Claude Code plugins for this repo. The plugins are turned off in `.claude/settings.local.json` so their duplicate skills and the superpowers SessionStart hook don't load (see "Why vendor" below). The order in which they're used: `CLAUDE.md` → "Agent workflow".

All three sources are MIT-licensed; their notices are in `LICENSES/`.

| Source | Version | Upstream path in the plugin cache |
|---|---|---|
| obra/superpowers | 7.0.2 (tag `v7.0.2`) | `~/.claude/plugins/cache/anthropic-plugin-directory/superpowers/<version>/skills/` |
| addyosmani/agent-skills | 0.6.19 (tag `0.6.19`) | `~/.claude/plugins/cache/addy-agent-skills/agent-skills/0.6.19/skills/` |
| mattpocock/skills | 1.3.1 (tag `1.3.1`) | `~/.claude/plugins/cache/claude-plugins-official/mattpocock-skills/1.3.1/skills/` |

## Skills

| Skill | Source | Mode | Local edits (besides the `## Next step` footer every skill has) |
|---|---|---|---|
| `grilling` | mattpocock `productivity/` | auto | — |
| `domain-modeling` | mattpocock `engineering/` | auto | — |
| `codebase-design` | mattpocock `engineering/` | auto | — |
| `improve-codebase-architecture` | mattpocock `engineering/` | user-only | Reads the design docs' decision logs as well as ADRs |
| `writing-for-agents` | mattpocock `productivity/` | user-only | — |
| `spec-driven-development` | agent-skills | auto | Plan/task phases handed to `writing-plans`; no `tasks/` folder; the two `/build` mentions removed (no such command here); a "This repo" note puts specs in `docs/specs/`; the stop-after-spec gate stated without caps |
| `api-and-interface-design` | agent-skills | auto | Deprecation bullet made generic (expand-then-contract) |
| `constraint-driven-development` | agent-skills | user-only | Commands and skill names mapped to the kept skills |
| `doubt-driven-development` | agent-skills | user-only | `/review` and dropped skills mapped to `requesting-code-review`, `systematic-debugging`, context7 |
| `security-and-hardening` | agent-skills | auto | `debugging-and-error-recovery` → `systematic-debugging` |
| `frontend-ui-engineering` | agent-skills | auto | — |
| `writing-plans` | superpowers | auto | Saves to `docs/plans/`; task = one testable slice/commit; recommend inline for ≤ 3 tasks; a new package's File Structure uses `codebase-design` |
| `executing-plans` | superpowers | auto | `superpowers:` prefixes removed; dropped `using-superpowers` reference; narration line has no numeric cap; the full suite runs in CI only |
| `subagent-driven-development` | superpowers | auto | Prefixes removed; "brainstorm first" → `spec-driven-development`; narration line has no numeric cap; the implementer runs its task's tests, never the whole suite |
| `test-driven-development` | superpowers | auto | `writing-skills` → `writing-for-agents`; emphasis ("Violating the letter…", "MANDATORY", "Delete means delete") restated plainly, rules kept |
| `systematic-debugging` | superpowers | auto | Prefixes removed; dropped `CREATION-LOG.md` and `test-*.md` (authoring artifacts); core principle and phase rule restated without caps |
| `verification-before-completion` | superpowers | auto | Emphasis and "tired" lines removed; "When To Apply" in one sentence; every check kept |
| `requesting-code-review` | superpowers | auto | Plan path example → `docs/plans/` |
| `receiving-code-review` | superpowers | auto | Banned-phrase lists replaced by one positive line each |
| `using-git-worktrees` | superpowers | user-only | — |
| `finishing-a-development-branch` | superpowers | auto | This repo's base branch, commit rules and verify gates; the full suite runs in CI only |
| `next-step` | **local** (not vendored) | auto + `/next-step` | Canonical handoff map; lanes read `docs/plans/` and `docs/agentflow-*-proposal.md` |

Since agent-skills 0.6.19 each skill carries its own copy of the shared checklists in `references/shared/`, and its links point there. Also vendored: `.claude/references/{security-checklist,orchestration-patterns,accessibility-checklist}.md` and `.claude/agents/security-auditor.md` from agent-skills, unchanged except in the agent: one dangling `docs/agents.md` link now points at `orchestration-patterns.md`, and its "Invoke via" line names the security overlay instead of `/ship` and personas this repo lacks. The agent's link is the reason `.claude/references/` stays; keep its files equal to the skills' `references/shared/` copies.

Workspace note: `subagent-driven-development` and `executing-plans` keep their scratch ledger in `.superpowers/sdd/<plan>/`, and the script writes a `.gitignore` there.

## Re-sync with upstream

A plain diff against the new upstream mixes upstream's changes with the local edits above, so merge three ways: base = upstream at the version in the table, ours = this folder, theirs = the new upstream. Do it in an interactive session on a branch: `.claude/**` is a forbidden path in agentflow runs.

1. Fetch base and new into an empty scratch directory: `git clone --depth 1 --branch <tag> https://github.com/<owner>/<repo>` for each (the plugin cache drops old versions). Check the new tag's `skills/` equals the plugin cache's copy (`diff -rq`), and that base→ours shows only the local edits above.
2. For every file of every vendored skill (and `.claude/references/`, `.claude/agents/security-auditor.md` from agent-skills' top-level `references/` and `agents/`): unchanged upstream → leave it; changed → `git merge-file <ours> <base> <theirs>`; new upstream → add it; deleted upstream and unedited here → delete it; a file this folder dropped stays dropped.
3. Resolve the conflicts by hand, keeping the local edits. Then check that no conflict markers, `superpowers:`, `agent-skills:` or `mattpocock-skills:` prefixes, names of skills not kept here (e.g. `debugging-and-error-recovery`), or upstream slash commands (`/build`, `/spec`) came back, and that every vendored skill still has its `## Next step` footer.
4. Read the whole diff of every file `.agentflow/config.yaml` names as a step's skill or `brief:`, and of every script: they become the prompts and tools of `bypassPermissions` run sessions, so upstream text is untrusted input.
5. Run `bin/agentflow validate` (a brief file upstream renamed fails it) and the tests that validate this repository's pack (`test_config.py`), bump the versions in the table at the top, and, when a file under `agentflow/` outside its tests changed, add a `changelog.d/` file.

Changing a stage's owner skill means updating `CLAUDE.md` → "Agent workflow", this file and `next-step` together.

Stage names, 2026-10-31: CLAUDE.md's Decide and Specify became Define, and Finish became Ship. No stage owner changed. `agentflow` runs the same stages as one workflow (`.agentflow/config.yaml`).

## Why vendor

- With all three plugins on, about 95 skills load, including 3 TDD, 4 code-review and 4 debugging skills. The model picks skills by their descriptions, so a precedence table can't stop the wrong one firing, and `skillOverrides` can't turn off plugin skills one by one.
- Turning the plugins off and copying one winner per stage into `.claude/skills/` removes every duplicate description and the superpowers SessionStart hook. `CLAUDE.md` replaces the hook as the router: it loads every session, survives compaction, and outranks skills.
- Heavy or rare skills are user-only (`skillOverrides: "user-invocable-only"`), so the agent doesn't load them on its own.

## Setup for another developer or machine

`.claude/settings.local.json` is git-ignored, so the plugin switches are per developer. Anyone with the plugins installed adds:

```json
"enabledPlugins": {
  "mattpocock-skills@claude-plugins-official": false,
  "superpowers@anthropic-plugin-directory": false,
  "agent-skills@addy-agent-skills": false,
  "engineering@synced": false
},
"skillOverrides": {
  "improve-codebase-architecture": "user-invocable-only",
  "writing-for-agents": "user-invocable-only",
  "constraint-driven-development": "user-invocable-only",
  "doubt-driven-development": "user-invocable-only",
  "using-git-worktrees": "user-invocable-only"
}
```

To check it works: `/skills` in a new session lists the project skills and no `superpowers:`, `agent-skills:`, `mattpocock-skills:` or `engineering:` entries.
