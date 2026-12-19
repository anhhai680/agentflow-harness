"""The verify step's proof check, and the `{features}` slot of its prompt. `ProofLane` is a mixin of `Executor`.

- `set_features` runs once per verify step run, when a fresh session's prompt is built and `verify.feature_map` is set.
  It reads the map from the run's fork commit (`state["base_sha"]`, through `gitops.read_blob`: never the work tree, so
  the step's own edits cannot change it), parses it and keeps the features whose Code links the branch changed since
  that commit. Their `feature_map.block` goes in `{features}`. A map that is not a file there, or holds no feature,
  is one `feature_map_unread` event and no block.
- `check_proof` runs when verify's gates have passed, just before the step finishes. It reads the story verify wrote,
  the gate results on the tree they judged, the spec's numbered success criteria (read at the step's start commit) and
  this step's own transcripts, and judges them with `verify_proof.check`. A claim nothing backs earns one reminder turn
  per step run (`result_reminded`, `kind: "proof"`); then it records `verify_proof` and goes on.

Neither ever stops the step: a failed read leaves the claim out or the block empty, and the `proven` obligation
(`conformance`) is what reports a story the runner could not back.
"""

from __future__ import annotations

import contextlib
from typing import TYPE_CHECKING

from agentflow import feature_map, gitops, verification, verify_proof
from agentflow.gitops import GitError

if TYPE_CHECKING:
    from pathlib import Path

    from agentflow.conditions import Ctx
    from agentflow.config import Config
    from agentflow.lanes import _StepRun
    from agentflow.state import Run

UNBACKED = "verify's evidence has unbacked claims"
MAP_NOT_A_FILE = "not a file at the fork commit"
MAP_EMPTY = "no feature in it"


class ProofLane:
    """Checks verify's evidence against what ran; a mixin of `Executor` (uses `cfg`, `run`, `ctx`, `worktree` and
    `_StepRun`'s `features`, `proof_reminded`, `start_head`, `agent_name` and `extra`)."""

    cfg: Config
    run: Run
    ctx: Ctx
    worktree: Path

    def set_features(self, sr: _StepRun) -> None:
        """The touched features of `verify.feature_map` for step run `sr`, as ids in `sr.features` and their block in
        `sr.extra["features"]`. Does nothing off the verify step, with the key unset, or once `sr.features` is set."""
        path = self.cfg.verify.feature_map
        if sr.key != verification.VERIFY_KEY or not path or sr.features is not None:
            return
        base = self.run.state.get("base_sha")
        raw = gitops.read_blob(self.worktree, base, path, feature_map.MAP_MAX) if isinstance(base, str) else None
        found = feature_map.parse(raw.decode("utf-8", errors="replace"), path) if raw is not None else ()
        if not found:
            self.run.emit("feature_map_unread", key=sr.key, path=path,
                          reason=MAP_NOT_A_FILE if raw is None else MAP_EMPTY)
            sr.features = ()
            return
        try:
            changed = gitops.changed_since(self.worktree, base)
        except GitError:
            sr.features = ()
            return
        hit = feature_map.touched(found, changed)
        sr.features = tuple(f.id for f in hit)
        sr.extra = {**sr.extra, "features": feature_map.block(hit)}

    def _spec_numbers(self, sr: _StepRun) -> int:
        """How many numbered success criteria the spec holds at the step's start commit; 0 with no spec to read."""
        spec = self.ctx.values.get("spec")
        if not isinstance(spec, str) or not spec or not sr.start_head:
            return 0
        raw = gitops.read_blob(self.worktree, sr.start_head, spec, verify_proof.SPEC_MAX)
        return verify_proof.numbered_criteria(raw.decode("utf-8", errors="replace")) if raw is not None else 0

    def _commands(self, sr: _StepRun, sessions: list[tuple[int, str]]) -> verify_proof.Commands | None:
        """The Bash calls of the step's sessions; None when one of them ran on an agent whose stream is not read."""
        if any(agent != verify_proof.CLAUDE_AGENT for _, agent in sessions):
            return None
        with contextlib.ExitStack() as stack:
            streams = []
            for attempt, _ in sessions:
                try:
                    streams.append(stack.enter_context(self.run.transcript_path(sr.key, attempt).open("rb")))
                except OSError:
                    continue
            return verify_proof.read_commands(streams, (str(self.run.agent_dir),))

    def check_proof(self, sr: _StepRun) -> str | None:
        """The reminder text when one is due (it is sent once per step run), else None after recording `verify_proof`."""
        events = self.run.events.read()
        sessions = verify_proof.step_sessions(events, sr.key)
        commands = self._commands(sr, sessions)
        tree = verify_proof.verified_tree(events, sr.key)
        outcomes = verify_proof.gate_outcomes(events, tree)
        _, story = verification.read_story(self.run, set(self.cfg.gates))
        if sr.features is None:
            self.set_features(sr)
        proof = verify_proof.check(story, outcomes, commands, self._spec_numbers(sr), sr.features or ())
        if verify_proof.unbacked(proof) and not sr.proof_reminded:
            sr.proof_reminded = True
            self.run.emit("result_reminded", key=sr.key, kind="proof", error=UNBACKED)
            return verify_proof.reminder(proof)
        agent = sessions[-1][1] if sessions else sr.agent_name
        self.run.emit("verify_proof", key=sr.key,
                      **verify_proof.event_fields(proof, tree=tree, agent=agent, reminded=sr.proof_reminded))
        return None
