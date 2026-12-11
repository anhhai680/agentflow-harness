"""A scripted Azure Repos forge for the lane tests of issue-158 (`docs/agentflow-issue-158-proposal.md`).

`ScriptedForge` answers the calls the queue and the `ci` step make from fields a test sets, and records each call in
`calls`, so a test asserts what the lane asked and in what order, not what Azure would answer (that is
`test_forge_azure.py`). A method the lane has no business calling is a `HostError`, as `test_azure_lane.StubForge`
does, so a run that strays stops there and the test reads the events so far."""

from __future__ import annotations

from agentflow import forge
from agentflow.forge import Check, CommitChecks, HostError, MergeState, Policy, Requeue

HEAD = "a" * 40


class ScriptedForge:
    name = forge.AZURE_REPOS

    def __init__(self, name: str = forge.AZURE_REPOS) -> None:
        self.name = name
        # a MergeState, or an exception to raise from `pr_merge_state`
        self.state: MergeState | Exception = MergeState("MERGEABLE", "CLEAN", HEAD, "t", 7, "OPEN", draft=True)
        # the policies `policies` lists: None means none are listed yet, an exception is raised
        self.listed: list[Policy] | None | Exception = None
        # the replies of `requeue`, per evaluation, taken from the front; an exception is raised; none left = queued
        self.verdicts: dict[str, list[Requeue | Exception]] = {}
        self.calls: list[tuple] = []
        self.publish_error: Exception | None = None
        # what `checks` answers, one entry per call (the last one repeats); an exception is raised
        self.checks_seq: list[list[Check] | None | Exception] = [None]
        self.at: CommitChecks = CommitChecks(None, None)

    def made(self, method: str) -> list[tuple]:
        """The calls of one method, each as its recorded tuple."""
        return [call for call in self.calls if call[0] == method]

    def pr_merge_state(self, wt, url, *, policies=False):
        self.calls.append(("pr_merge_state", url))
        if isinstance(self.state, Exception):
            raise self.state
        return self.state

    def policies(self, wt, url):
        self.calls.append(("policies", url))
        if isinstance(self.listed, Exception):
            raise self.listed
        return self.listed

    def requeue(self, wt, url, evaluation):
        self.calls.append(("requeue", evaluation))
        replies = self.verdicts.get(evaluation) or []
        reply = replies.pop(0) if replies else Requeue("queued")
        if isinstance(reply, Exception):
            raise reply
        return reply

    def publish_wip(self, wt, url, title):
        self.calls.append(("publish_wip", url, title))
        if self.publish_error is not None:
            raise self.publish_error

    def mark_ready(self, wt, url, *, title=None):
        self.calls.append(("mark_ready", url, title))

    def update_pr_body(self, wt, url, body_file):
        self.calls.append(("update_pr_body", url))

    def checks(self, wt, url):
        self.calls.append(("checks", url))
        reply = self.checks_seq.pop(0) if len(self.checks_seq) > 1 else self.checks_seq[0]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def checks_at(self, wt, sha, *, url=""):
        self.calls.append(("checks_at", sha, url))
        return self.at

    def job_of(self, check):
        return None

    def failed_log(self, wt, check):
        return ""

    def body_thread(self, wt, url):
        return ""

    def pr_head(self, wt, url):
        if isinstance(self.state, Exception):
            raise self.state
        return self.state.head

    def pr_mergeable(self, wt, url):
        return "UNKNOWN" if isinstance(self.state, Exception) else self.state.mergeable

    def __getattr__(self, name):
        def refuse(*args, **kwargs):
            raise HostError(f"the scripted forge has no {name}")

        return refuse
