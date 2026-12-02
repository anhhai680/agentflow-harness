"""The pure rules of `agentflow ask`: the question limits, the claim check and the renderers.

A session's answer is untrusted model text. Only a claim whose every cited node id exists in the run's
pinned graph copy, is a node the engine itself indexed (never `model` trust, never an `answer` or `pr`
node) and is well formed survives; the path and line printed with a claim come from the checked node,
never from the claim's own text. This module reads no file and no clock: the caller passes in a
`lookup` for node ids and the cost figures.
"""

from __future__ import annotations

import hashlib
import json
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

from agentflow.context_pack import SAFE_ID
from agentflow.graph_model import Node

MAX_QUESTION = 2000
MAX_CLAIMS = 20
MAX_CITES = 5
MAX_TEXT = 500

HIDDEN_KINDS = ("answer", "pr")
DROP_REASONS = ("unknown_node", "bad_id", "model_node", "no_cites", "bad_text", "over_cap")

NOT_FOUND = "not found in the index"
HEADING = "answer (model text, checked citations only):"


@dataclass(frozen=True)
class Cite:
    id: str
    path: str
    line: int | None


@dataclass(frozen=True)
class Claim:
    text: str
    cites: tuple[Cite, ...]


@dataclass(frozen=True)
class Dropped:
    reason: str


@dataclass(frozen=True)
class Answer:
    question_sha: str
    commit: str
    claims: tuple[Claim, ...]
    dropped: tuple[Dropped, ...]
    cost: dict
    record: str

    @property
    def found(self) -> bool:
        return bool(self.claims)


def clean(text: str) -> str:
    """Drop every control character (category `Cc`), then strip the ends."""
    return "".join(c for c in text if unicodedata.category(c) != "Cc").strip()


def check_question(text: str) -> bool:
    """A question is 1 to `MAX_QUESTION` characters, not only whitespace, with no control character but a newline."""
    if not isinstance(text, str) or not 1 <= len(text) <= MAX_QUESTION or not text.strip():
        return False
    return all(c == "\n" or unicodedata.category(c) != "Cc" for c in text)


def question_sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def parse_claims(result: object) -> list:
    """The `signals.claims` list of a `done` result; anything else gives `[]`."""
    if not isinstance(result, dict) or result.get("status") != "done":
        return []
    signals = result.get("signals")
    if not isinstance(signals, dict):
        return []
    claims = signals.get("claims")
    return claims if isinstance(claims, list) else []


def _check_one(item: object, lookup: Callable[[str], Node | None]) -> Claim | str:
    """The checked claim, or the reason it is dropped. The first failing check names the reason."""
    if not isinstance(item, dict):
        return "bad_text"
    raw = item.get("text")
    text = clean(raw) if isinstance(raw, str) else ""
    if not 1 <= len(text) <= MAX_TEXT:
        return "bad_text"
    cites = item.get("cites")
    if not isinstance(cites, list) or not cites:
        return "no_cites"
    if len(cites) > MAX_CITES or not all(isinstance(c, str) and SAFE_ID.fullmatch(c) for c in cites):
        return "bad_id"
    out: list[Cite] = []
    seen: set[str] = set()
    for cite_id in cites:
        if cite_id in seen:
            continue
        seen.add(cite_id)
        found = lookup(cite_id)
        if found is None:
            return "unknown_node"
        if found.trust == "model" or found.kind in HIDDEN_KINDS:
            return "model_node"
        out.append(Cite(cite_id, clean(found.path), found.line if found.line > 0 else None))
    return Claim(text, tuple(out))


def check_claims(
    claims: list, lookup: Callable[[str], Node | None], *, cap: int = MAX_CLAIMS
) -> tuple[list[Claim], list[Dropped]]:
    """Keep the claims whose every citation is a checked node; drop the rest with a reason. Never raises on shape."""
    kept: list[Claim] = []
    dropped: list[Dropped] = []
    for index, item in enumerate(claims):
        if index >= cap:
            dropped.append(Dropped("over_cap"))
            continue
        result = _check_one(item, lookup)
        if isinstance(result, Claim):
            kept.append(result)
        else:
            dropped.append(Dropped(result))
    return kept, dropped


def _tokens(count: int) -> str:
    return f"{round(count / 1000)}k" if count >= 1000 else str(count)


def format_cost(cost: dict) -> str:
    turns = cost.get("turns", 0)
    return (
        f"cost: ${cost.get('usd', 0.0):.2f} · {_tokens(cost.get('tokens', 0))} tokens"
        f" · {turns} {'turn' if turns == 1 else 'turns'}"
    )


def _dropped_line(dropped: tuple[Dropped, ...]) -> str:
    reasons = {d.reason for d in dropped}
    names = ", ".join(r for r in DROP_REASONS if r in reasons)
    n = len(dropped)
    return f"dropped: {n} {'claim' if n == 1 else 'claims'} ({names})"


def render_text(answer: Answer) -> str:
    lines: list[str] = []
    if answer.found:
        lines.append(HEADING)
        for claim in answer.claims:
            lines.append(f"  - {claim.text}")
            for cite in claim.cites:
                where = clean(cite.path) + (f":{cite.line}" if cite.line else "")
                lines.append(f"      {where}")
    else:
        lines.append(NOT_FOUND)
    if answer.dropped:
        lines.append(_dropped_line(answer.dropped))
    lines.append(format_cost(answer.cost))
    return "\n".join(lines)


def render_json(answer: Answer) -> str:
    data = {
        "question_sha": answer.question_sha,
        "commit": answer.commit,
        "claims": [
            {"text": c.text, "cites": [{"id": x.id, "path": clean(x.path), "line": x.line} for x in c.cites]}
            for c in answer.claims
        ],
        "dropped": [{"reason": d.reason} for d in answer.dropped],
        "found": answer.found,
        "cost": answer.cost,
        "record": answer.record,
    }
    return json.dumps(data, ensure_ascii=False)
