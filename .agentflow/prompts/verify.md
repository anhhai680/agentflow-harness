Use the `verification-before-completion` skill.

Goal: prove the branch is done from the verify gates' output, not by assuming.

{earlier_findings}

{gate_evidence}

That output is fresh evidence for this exact tree, so do not run those gate commands again: read the logs and report each gate's command, result line and counts. Then run only what no gate covers: the plan's own verification commands that are not among the gates (name each one, with its result). If you change a file, the runner runs every gate again after you.
Finish your edits and delete your temporary files before you run the commands the result cites: a result from before the last change is not proof.
If a gate failed, stop the line and debug it: reproduce the failure, find where it comes from, fix the cause and guard it with a test. Say whether the cause is in the branch or in the environment (a clock, a database, a port, a flaky test the branch does not touch). Never weaken the repository's quality rules, skip a test or add a suppression to pass.
Do not judge the code by reading it against the spec: the review phase does that. For each acceptance criterion in the spec and each verification command in the plan, name the test or command that ran and its result. A criterion nothing ran for is not verified: list it with the reason, never as met.
Put that account in the result's `signals` as `{"verification": {"gates": [{"gate": "name", "cmd": "command", "result": "result line", "passed": true}], "criteria": [{"criterion": "Success Criterion 3", "number": 3, "gate": "name", "evidence": "the test that proves it", "ran": true, "passed": true}, {"criterion": "the board lists the card", "feature": "board", "cmd": "the exact command you ran", "evidence": "what its output showed", "ran": true, "passed": true}], "not_verified": [{"what": "Success Criterion 7", "number": 7, "why": "needs a browser"}]}}`. Bind each criterion that ran to exactly one `gate` (a gate of this run whose result proves it) or `cmd` (a command you ran in this session, copied exactly as you ran it): the runner checks each claim against the gate results and this session's commands, and marks a claim it cannot find as unproven. Give `number` for a numbered success criterion of the spec and `feature` for a feature id the runner lists.
When you write the result again after a fix, keep `signals.verification` and update it for the fixed tree.
No human reads this step before the run goes on. Put each gate or command that ran and failed, and each environment failure that breaks a gate and that you cannot fix in the worktree, in the result's `findings` as `{"severity": "blocking", "file": "path", "line": 1, "text": "what and why"}`, with the reason: a result that only mentions it in `summary` lets it through. A criterion that needs something outside the worktree (a browser, a running stack) is not blocking: list it in `not_verified` and add it to `findings` as `"severity": "minor"`, so it lands in the pull request. An observation that blocks nothing (a flaky test that passed, a gap outside this branch) is `"severity": "minor"` too. No other value: any other severity counts as blocking and sends the phase into another round.
Do not commit.

## The `verification-before-completion` skill

This is its full text, so you already have it: do not load it, follow it.

{brief}
