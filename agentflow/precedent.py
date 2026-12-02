"""Precedents, the pure rules (K4, observe mode): which hits are candidates, whether a proposal is accepted, and the
inbox lines that show an accepted one.

The retrieval and the session that proposes live in `precedent_lane.py`. This module reads no file and no clock: the
lane hands it plain values (hits, the run's changed paths, today's date), and it never raises on model text. A
proposal is untrusted. It is checked against the candidates the runner handed over, never believed.
"""
from __future__ import annotations

import re
import string
import unicodedata
from collections.abc import Collection, Iterable, Mapping, Sequence
from dataclasses import dataclass
from datetime import date, timedelta

from agentflow.context_pack import SAFE_ID
from agentflow.graph_model import SECTION_TEXT_MAX
from agentflow.graph_runs import is_run_id
from agentflow.graph_store import Hit

CANDIDATES_PER_QUESTION = 3
PRECEDENT_WHY_MAX = 200  # characters of a model's one-line reason kept
PRECEDENT_MARK = "/precedent"  # the precedent session's key is f"{key}{PRECEDENT_MARK}"
PRECEDENT_EDIT = "precedent_edit"  # the guard violation of a precedent session that changed the tree
PRECEDENT_MAX_TURNS = 8  # turns of the read-only precedent session
PRECEDENT_TIMEOUT_S = 180  # seconds it may run

# The reasons a proposal is refused, in the order `dispose` checks them (the first failing check names the verdict).
REASONS = ("not_a_candidate", "not_human", "superseded", "absent", "unknown_option", "reserved_kind")

_RUN_DAY = re.compile(r"(\d{4})(\d{2})(\d{2})-\d{4}-")
_NO_VERDICT = ("none", None, None, "")


@dataclass(frozen=True)
class Candidate:
    node: str
    kind: str  # "decision" | "answer"
    trust: str
    path: str
    line: int
    text: str  # decision: its section text; answer: the question's text
    chose: str  # answer: the option text it took (the node's signature); decision: ""
    run_id: str | None  # answer only, from the node's path
    day: date | None  # answer only, from the run id's prefix
    present: bool  # decision: its path is unchanged since the fork commit; answer: True
    score: float  # bm25: the lower, the better


@dataclass(frozen=True)
class Verdict:
    verdict: str  # "accepted" | "none" | "refused:<reason>"
    node: str | None
    option: str | None
    why: str  # one cut line, kept only for an accepted proposal


def run_date(run_id: str) -> date | None:
    """The day a run started, from its id's `YYYYMMDD-HHMM-` prefix; None when the prefix is no real date."""
    match = _RUN_DAY.match(run_id) if isinstance(run_id, str) else None
    if match is None:
        return None
    try:
        return date(int(match.group(1)), int(match.group(2)), int(match.group(3)))
    except ValueError:
        return None


def candidate(hit: Hit, changed: Collection[str] | None) -> Candidate | None:
    """A decision or run answer hit as a candidate. None for any other kind, or a path that fails `SAFE_ID` (the node id may hold spaces and is never shown to a model).

    `changed` is the paths the run has changed since its fork commit; None means they could not be read, and then no
    doc decision is trusted to be present.
    """
    node = hit.node
    if node.kind not in ("decision", "answer"):
        return None
    if not SAFE_ID.fullmatch(node.path):  # the id may hold spaces (a prose decision's title); it is never echoed to a model
        return None
    if node.kind == "decision":
        present = changed is not None and node.path not in changed
        return Candidate(node.id, "decision", node.trust, node.path, node.line, node.text, "", None, None, present, hit.score)
    run_id = node.path.rsplit("/", 1)[-1]
    return Candidate(node.id, "answer", node.trust, node.path, node.line, node.text, node.signature, run_id,
                     run_date(run_id), True, hit.score)


def select_candidates(hits: Iterable[Hit], changed: Collection[str] | None, today: date, max_age_days: int) -> list[Candidate]:
    """The candidates of one question: the best `CANDIDATES_PER_QUESTION` by `(score, node)` across both kinds.

    Dropped first: an answer a person did not give, one of a run that does not have a run id's shape or is more than
    `max_age_days` old, and a doc decision whose path the run has changed.
    """
    kept: list[Candidate] = []
    for hit in hits:
        c = candidate(hit, changed)
        if c is None:
            continue
        if c.kind == "answer":
            if c.trust != "human" or c.run_id is None or not is_run_id(c.run_id) or c.day is None:
                continue
            if today - c.day > timedelta(days=max_age_days):
                continue
        elif not c.present:
            continue
        kept.append(c)
    kept.sort(key=lambda c: (c.score, c.node))
    return kept[:CANDIDATES_PER_QUESTION]


def quote(text: str, limit: int) -> str:
    """`text` as one line that is safe to show: whitespace collapsed, control and format characters dropped, backticks
    turned into `'`, cut to `limit` characters."""
    kept = []
    for char in str(text):
        if char.isspace():
            kept.append(" ")
        elif unicodedata.category(char) not in ("Cc", "Cf"):
            kept.append("'" if char == "`" else char)
    return " ".join("".join(kept).split())[: max(limit, 0)].rstrip()


def _text(value: object) -> str | None:
    return value if isinstance(value, str) and value else None


def parse_proposals(raw: object, asked: Collection[str]) -> list[dict]:
    """The model's `signals.precedents`, as one clean entry per asked question.

    A non-list, a non-dict entry, a question that was not asked and a second entry for a question are dropped. A
    `node` or `option` that is not a string is null, and `why` is cut to one line of at most `PRECEDENT_WHY_MAX`.
    """
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: set[str] = set()
    for entry in raw:
        if not isinstance(entry, dict):
            continue
        qid = entry.get("question")
        if not isinstance(qid, str) or qid not in asked or qid in seen:
            continue
        seen.add(qid)
        why = entry.get("why")
        out.append({"question": qid, "node": _text(entry.get("node")), "option": _text(entry.get("option")),
                    "why": quote(why, PRECEDENT_WHY_MAX) if isinstance(why, str) else ""})
    return out


def _stamp(c: Candidate) -> tuple[date, str]:
    return (c.day or date.min, c.run_id or "")


def _superseded(c: Candidate, pool: list[Candidate]) -> bool:
    """An answer is superseded by a doc decision, or by a later answer a person gave to the same question. Nothing is
    read from a candidate's text."""
    if c.kind != "answer":
        return False
    for other in pool:
        if other.node == c.node:
            continue
        if other.kind == "decision":
            return True
        if other.kind == "answer" and other.trust == "human" and _stamp(other) > _stamp(c):
            return True
    return False


def _option_keys(question: dict) -> set[str]:
    options = question.get("options")
    keys = set()
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and isinstance(option.get("key"), str):
                keys.add(option["key"])
    return keys


def handle(index: int) -> str:
    """The opaque handle of the candidate at `index` of a question's pool: `c1`, `c2`, ..."""
    return f"c{index + 1}"


def dispose(questions: list[dict], candidates: dict[str, list[Candidate]], proposals: list[dict],
            human_kinds: tuple[str, ...]) -> dict[str, Verdict]:
    """One verdict per question: `accepted`, `none` or `refused:<reason>` (the first failing check in `REASONS`).

    A proposal's `node` is a candidate handle (`handle`), never a node id. `Verdict.node` is the matched candidate's node
    id, or the proposal's own value (cleaned) when it matched none."""
    by_question = {p["question"]: p for p in proposals if isinstance(p, dict) and isinstance(p.get("question"), str)}
    verdicts: dict[str, Verdict] = {}
    for q in questions:
        qid = q.get("id")
        if not isinstance(qid, str):
            continue
        proposal = by_question.get(qid)
        node, option = (proposal.get("node"), proposal.get("option")) if proposal else (None, None)
        if proposal is None or node is None:
            verdicts[qid] = Verdict(*_NO_VERDICT)
            continue
        pool = candidates.get(qid, [])
        chosen = next((c for i, c in enumerate(pool) if handle(i) == node), None)
        if chosen is not None:
            node = chosen.node
        else:
            node = quote(node, 40)

        def refuse(reason: str, node=node, option=option) -> Verdict:
            return Verdict(f"refused:{reason}", node, option, "")

        if chosen is None:
            verdicts[qid] = refuse("not_a_candidate")
        elif chosen.trust != "human":
            verdicts[qid] = refuse("not_human")
        elif _superseded(chosen, pool):
            verdicts[qid] = refuse("superseded")
        elif not chosen.present:
            verdicts[qid] = refuse("absent")
        elif option not in _option_keys(q):
            verdicts[qid] = refuse("unknown_option")
        elif q.get("kind") in human_kinds:
            verdicts[qid] = refuse("reserved_kind")
        else:
            verdicts[qid] = Verdict("accepted", node, option, str(proposal.get("why") or ""))
    return verdicts


def citation(c: Candidate) -> tuple[str, str]:
    """`(source, quote line)` of a candidate, built from checked values: a doc decision's path and line and its cleaned
    text, or a run answer's id and date and the option it took."""
    if c.kind == "decision":
        return f"previously decided at {c.path}:{c.line}", quote(c.text, SECTION_TEXT_MAX)
    day = c.day.isoformat() if c.day else ""
    return f"run {c.run_id}, answered {day}", f'chose: "{quote(c.chose, SECTION_TEXT_MAX)}"'


def inbox_lines(option: str, cite: str, quoted: str, why: str) -> list[str]:
    """The lines of the inbox's precedent block. The model's reason is labelled as model text, never as a citation."""
    lines = [f"Precedent: option {option}, {cite}", f"> {quoted}"]
    if why:
        lines.append(f"Model's reason (model text, not a citation): {why}")
    return lines


# --- the event rules: what the run's own log says about a raise's precedents (plain event dicts, no I/O) ---

ANSWERED = ("hitl_answered", "checkpoint_cleared")  # the events that settle a raise


def _last_index(events: list[dict], key: str, kind: str) -> int | None:
    found = None
    for i, event in enumerate(events):
        if isinstance(event, dict) and event.get("type") == kind and event.get("key") == key:
            found = i
    return found


def _after(events: list[dict], start: int, key: str, kinds: Collection[str]) -> bool:
    return any(isinstance(e, dict) and e.get("type") in kinds and e.get("key") == key for e in events[start + 1:])


def current_found(events: list[dict], key: str) -> dict | None:
    """The last `precedent_found` on `key` when nothing has settled the raise since."""
    at = _last_index(events, key, "precedent_found")
    if at is None or _after(events, at, key, ANSWERED):
        return None
    return events[at]


def _entries(found: dict) -> list[dict]:
    entries = found.get("entries")
    return [e for e in entries if isinstance(e, dict)] if isinstance(entries, list) else []


def held(events: list[dict], key: str) -> bool:
    """Whether the raise on `key` has an accepted precedent, which a person answers."""
    found = current_found(events, key)
    return found is not None and any(e.get("verdict") == "accepted" for e in _entries(found))


def reusable(events: list[dict], key: str, qids: Sequence[str]) -> dict | None:
    """The `precedent_found` of the raise being resumed: no new `hitl_raised` on `key` since, and the same questions."""
    at = _last_index(events, key, "precedent_found")
    if at is None or _after(events, at, key, ANSWERED + ("hitl_raised",)):
        return None
    ids = [e.get("question") for e in _entries(events[at])]
    return events[at] if ids == list(qids) else None


def open_session(events: list[dict], key: str) -> dict | None:
    """The last `precedent_started` on `key` that no `precedent_found` followed: a session that began and never ended."""
    at = _last_index(events, key, "precedent_started")
    if at is None or _after(events, at, key, ("precedent_found",)):
        return None
    return events[at]


CITE_MAX = 400  # characters of a stored citation line shown
OPTION_MAX = 40


def shown(found: dict | None) -> dict[str, list[str]]:
    """The inbox lines of each accepted entry of a `precedent_found`, by question id. Every value passes `quote` again
    here, so a line stays one clean line and can never read as a `###` heading or an `Answer:` line, whatever the log
    holds. A refused or empty entry gives none."""
    out: dict[str, list[str]] = {}
    for entry in _entries(found) if isinstance(found, dict) else []:
        qid = entry.get("question")
        proposed = entry.get("proposed") if isinstance(entry.get("proposed"), dict) else {}
        if entry.get("verdict") != "accepted" or not isinstance(qid, str) or not isinstance(proposed.get("option"), str):
            continue
        out[qid] = inbox_lines(quote(proposed["option"], OPTION_MAX), quote(entry.get("cite") or "", CITE_MAX),
                               quote(entry.get("quote") or "", SECTION_TEXT_MAX),
                               quote(entry.get("why") or "", PRECEDENT_WHY_MAX))
    return out


def answer_key(answer: str, keys: Sequence[str]) -> str | None:
    """The option key a free-text answer starts with (`b.`, `B, because ...`), as the key is written; None otherwise."""
    words = answer.split() if isinstance(answer, str) else []
    if not words:
        return None
    head = words[0].casefold().rstrip(string.punctuation)
    return next((k for k in keys if k.casefold() == head), None)


def agreements(events: list[dict], key: str, answers: Mapping[str, str]) -> list[dict]:
    """One `precedent_agreed` payload per accepted precedent the answers cover, once per `precedent_found` on `key`."""
    at = _last_index(events, key, "precedent_found")
    if at is None or _after(events, at, key, ("precedent_agreed",)):
        return []
    raised = _last_index(events, key, "hitl_raised")
    keys: dict[str, list[str]] = {}
    if raised is not None and isinstance(events[raised].get("questions"), list):
        for q in events[raised]["questions"]:
            if isinstance(q, dict) and isinstance(q.get("id"), str):
                keys[q["id"]] = sorted(_option_keys(q))
    out = []
    for entry in _entries(events[at]):
        qid = entry.get("question")
        if entry.get("verdict") != "accepted" or not isinstance(qid, str) or qid not in answers:
            continue
        proposed = entry.get("proposed") if isinstance(entry.get("proposed"), dict) else {}
        option = proposed.get("option")
        given = answer_key(answers[qid], keys.get(qid, []))
        out.append({"key": key, "question": qid, "node": proposed.get("node"), "option": option, "answered": given,
                    "agreed": given is not None and given == option})
    return out
