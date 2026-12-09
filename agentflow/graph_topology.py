"""Names and proposals of the workspace's topology: what a gateway's cluster name names, and which `workspace.calls`
lines the index proposes (K9d-topology, `docs/agentflow-issue-146-proposal.md` §5).

Pure: labels, endpoints and calls go in as values, `Proposals` come out. It reads no file, no store and no clock, and
imports only `graph_link` and `graph_http`. Every name here is data of a repository, so the only characters that
survive a name are the ASCII letters and digits its tokens hold.

A name and a member's label are reduced the same way (`tokens`): split on `-`, `_`, `.`, space and lower-to-upper case
boundaries, lower-cased, the workspace's common prefix dropped, then a trailing `service` token and a leading `api` token
dropped (each only when another token remains). The reduced name names a member when the token lists are equal.
"""

from __future__ import annotations

import hashlib
import re
from collections import Counter
from collections.abc import Collection, Sequence
from dataclasses import dataclass

from agentflow.graph_http import CALL, CROSS_LITERALS, literal_segments, split_key
from agentflow.graph_link import GatewayEndpoint, Want, gateway_holds, gw_key

PROPOSALS_MAX = 200  # most proposals kept; `Proposals.more` counts the rest
EVIDENCE_MAX = 5  # most evidence lines kept for one proposal; `Proposal.more` counts the rest
UNMATCHED_MAX = 50  # most unmatched cluster names kept; `Proposals.unmatched_more` counts the rest
EVIDENCE_KINDS = ("name", "gateway")  # this slice's kinds of K9 C5's `Evidence.kind`
COMMON_MIN_LABELS = 3  # a common prefix needs this many labels
_PARTS = re.compile(r"[-_. ]+")
_WORDS = re.compile(r"[A-Z]+(?![a-z])|[A-Z]?[a-z0-9]+")


@dataclass(frozen=True)
class Evidence:
    kind: str  # one of EVIDENCE_KINDS
    ref: str  # "name": the cluster name; "gateway": the endpoint's `gw:` key
    repo: str  # the label of the repository the evidence was read in
    path: str  # repository-relative
    line: int


@dataclass(frozen=True)
class Proposal:
    n: str  # `proposal_id(consumer, provider)`
    consumer: str  # labels, as a `workspace.calls` line names them
    provider: str
    evidence: tuple[Evidence, ...]  # sorted by (kind, repo, path, line, ref), at most EVIDENCE_MAX
    more: int = 0  # evidence lines past EVIDENCE_MAX


@dataclass(frozen=True)
class Unmatched:
    name: str  # the cluster name
    reason: str  # "none" | "ambiguous"
    candidates: tuple[str, ...]  # the labels it names, sorted; () for "none"
    repo: str  # the gateway's label
    path: str
    line: int


@dataclass(frozen=True)
class Resolution:
    label: str  # the one label the name names, or ""
    reason: str  # "" when resolved, else "none" | "ambiguous"
    candidates: tuple[str, ...]


@dataclass(frozen=True)
class Proposals:
    proposals: tuple[Proposal, ...]  # sorted by (consumer, provider), at most PROPOSALS_MAX
    more: int  # proposals past PROPOSALS_MAX
    unmatched: tuple[Unmatched, ...]  # sorted by (repo, path, line, name), at most UNMATCHED_MAX
    unmatched_more: int


EMPTY = Proposals((), 0, (), 0)


def proposal_id(consumer: str, provider: str) -> str:
    """A proposal's id (Decision 48): the first 6 hex digits of the sha256 of its `workspace.calls` line's words."""
    return hashlib.sha256(f"{consumer} -> {provider}".encode()).hexdigest()[:6]


def tokens(name: str, common: str) -> tuple[str, ...]:
    """`name` reduced to its lower-case tokens: a leading token equal to `common` dropped (`common == ""` drops none),
    then a trailing `service`, then a leading `api`, each only when another token remains."""
    found = [word.lower() for part in _PARTS.split(name) for word in _WORDS.findall(part)]
    if common and len(found) > 1 and found[0] == common:
        found = found[1:]
    if len(found) > 1 and found[-1] == "service":
        found = found[:-1]
    if len(found) > 1 and found[0] == "api":
        found = found[1:]
    return tuple(found)


def common_prefix(labels: Sequence[str]) -> str:
    """The first token that more than half of `labels` start with, when there are `COMMON_MIN_LABELS` or more; else `""`."""
    if len(labels) < COMMON_MIN_LABELS:
        return ""
    first = Counter(found[0] for label in labels if (found := tokens(label, "")))
    for token, count in sorted(first.items()):
        if count * 2 > len(labels):
            return token
    return ""


class _Names:
    """The labels reduced once: each token list to the labels (one entry per member) that reduce to it."""

    def __init__(self, labels: Sequence[str]) -> None:
        self.common = common_prefix(labels)
        self.by_tokens: dict[tuple[str, ...], list[str]] = {}
        for label in labels:
            found = tokens(label, self.common)
            if found:
                self.by_tokens.setdefault(found, []).append(label)
        self.memo: dict[str, Resolution] = {}

    def resolve(self, name: str) -> Resolution:
        if name not in self.memo:
            matches = self.by_tokens.get(tokens(name, self.common), []) if name else []
            if len(matches) == 1:
                self.memo[name] = Resolution(matches[0], "", ())
            elif matches:
                self.memo[name] = Resolution("", "ambiguous", tuple(sorted(set(matches))))
            else:
                self.memo[name] = Resolution("", "none", ())
        return self.memo[name]


def resolve(name: str, labels: Sequence[str]) -> Resolution:
    """The member `name` names: its label when exactly one entry of `labels` matches, else `none` or `ambiguous` (two
    entries match, even when they are equal strings) with the distinct matching labels, sorted."""
    return _Names(labels).resolve(name)


def propose(endpoints: Sequence[tuple[str, GatewayEndpoint]], calls: Sequence[tuple[str, Want]],
            labels: Sequence[str], declared: Collection[tuple[str, str]]) -> Proposals:
    """The `workspace.calls` lines the endpoints and calls suggest. `endpoints` are `(gateway label, endpoint)`, `calls`
    `(consumer label, a `call:` want)`, `labels` the linked members' labels and `declared` the `(consumer, provider)`
    pairs to leave out. A `name` proposal is `<gateway> -> <member the cluster names>`; a `gateway` proposal is
    `<consumer> -> <gateway>` for a call an endpoint holds (the step 8 rule: a prefix of `CROSS_LITERALS` literal
    segments). A pair of one label with itself and a declared pair are never proposed; a cluster that names no member
    or two is listed as unmatched."""
    names = _Names(labels)
    found: dict[tuple[str, str], set[Evidence]] = {}
    lost: set[Unmatched] = set()

    def add(consumer: str, provider: str, evidence: Evidence) -> None:
        if consumer != provider and (consumer, provider) not in declared:
            found.setdefault((consumer, provider), set()).add(evidence)

    for gateway, endpoint in endpoints:
        resolution = names.resolve(endpoint.cluster)
        if resolution.label:
            add(gateway, resolution.label, Evidence("name", endpoint.cluster, gateway, endpoint.path, endpoint.line))
        else:
            lost.add(Unmatched(endpoint.cluster, resolution.reason, resolution.candidates, gateway, endpoint.path,
                               endpoint.line))
    long_enough = [(gateway, endpoint) for gateway, endpoint in endpoints
                   if len(literal_segments(endpoint.prefix)) >= CROSS_LITERALS]
    for consumer, want in calls:
        pair = split_key(want.key, CALL)
        if pair is None:
            continue
        for gateway, endpoint in long_enough:
            if consumer != gateway and gateway_holds(endpoint, pair[1]):
                add(consumer, gateway, Evidence("gateway", gw_key(endpoint.match, endpoint.prefix), consumer, want.path,
                                                want.line))
    ordered = sorted(found.items())
    kept = []
    for (consumer, provider), evidence in ordered[:PROPOSALS_MAX]:
        lines = sorted(evidence, key=lambda e: (e.kind, e.repo, e.path, e.line, e.ref))
        kept.append(Proposal(proposal_id(consumer, provider), consumer, provider, tuple(lines[:EVIDENCE_MAX]),
                             max(len(lines) - EVIDENCE_MAX, 0)))
    unmatched = sorted(lost, key=lambda u: (u.repo, u.path, u.line, u.name))
    return Proposals(tuple(kept), max(len(ordered) - PROPOSALS_MAX, 0), tuple(unmatched[:UNMATCHED_MAX]),
                     max(len(unmatched) - UNMATCHED_MAX, 0))
