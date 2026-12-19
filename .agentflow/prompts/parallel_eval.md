Use the `writing-plans` skill's rules for task bodies, but this step does not write a plan.

Goal: decide which tasks of the plan `{plan_target}` for module `{module}` can be built at the same time, and mark them. The plan was just written; you are a fresh session that did not write it, and you read it with no stake in its order. The build phase builds the tasks of one `**Parallel group:** <letter>` together as a wave of sub-agents (at most 3 at once); a task with no group, or a task the runner turns away, is built alone, in plan order. Your marks are the only way a task joins a wave, so a missed pair costs build time, and a wrong pair costs a revert.

Read `{plan_target}`, the approved spec `{spec}` and the repository's agent instructions. Then, for every open task (a task whose steps have checkboxes, not one that starts with `> **Deferred`), decide from the plan's text and the code it names:

1. **Real dependencies.** A `**Depends on:**` line may name a task only for order's sake (it was written as a chain). Open the tasks, find what each one needs from another (a function, a type, a file, a config key, a fixture, a test helper it adds) and cut a dependency that is only habit. Keep every dependency where the later task reads, imports, extends or tests something the earlier one creates or changes. A task with no `**Depends on:**` line depends on the previous task, so give it a line.
2. **Shared files.** Two tasks that name the same file, or the same test file, can't share a group. The runner compares the declared paths exactly, so a task must name every file it changes. Add a file a task clearly needs and did not name; never split one file's work across two members.
3. **Shared hot files.** Never group a task that touches `CHANGELOG.md`, `pyproject.toml`, `agentflow/pack.py`'s version, `docs/feature-map.md`, a lockfile, `agentflow/defaults/config.yaml`, a golden file under `agentflow/tests/fixtures/explain/`, or the playbook with a task that also touches one of those. These are where parallel work collides.
4. **Shared contracts.** Two tasks that change, or one that changes and one that uses, the same function signature, event shape, config key, result schema or CLI flag are not independent, even with disjoint files. When it is unclear, check the code with a read.
5. **Order inside a module.** A task that wires, integrates or documents what others build comes after them and stays out of their group.

Then write the marks:

- Put `**Parallel group:** <letter>` right under `**Depends on:**` for each task of a group, one letter per group (`A`, `B`, ...). A group has two to three tasks; when more are independent, make a second group. A group's tasks all depend only on tasks outside the group, and every one of those is in an earlier group or ungrouped.
- Remove a `**Parallel group:**` line that fails the checks above, and fix a wrong `**Depends on:**` line.
- Leave a task with no group when it has none of its own; one lone task is never a group.
- Do not change anything else in the plan: not a task's goal, steps, tests or order. Edit only `{plan_target}`. Do not write code and do not run commands that write files.

When two tasks are independent in files and order but you are not sure about a contract, group them if a read of the code settles it. If it can't be settled, leave them ungrouped; a task built alone is safe.

Put your reasoning in the result's `summary`, not in the plan: one line per group (which tasks, and why they are independent) and one line for each pair of tasks you looked at and kept apart (and why). Return `done` also when you changed nothing, and say that no tasks are independent.
