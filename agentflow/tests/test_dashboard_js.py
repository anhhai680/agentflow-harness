"""The dashboard's plan task board: its pure helpers, run with node and no DOM."""
from __future__ import annotations

import json
import re
from pathlib import Path

import pytest
from conftest import ENGINE, NODE, js, js_async, walk

from agentflow import config_edit, repo_context

pytestmark = pytest.mark.skipif(NODE is None, reason="node is not on PATH")

T = lambda n, status, **kw: {"n": n, "status": status, "wave": kw.get("wave", 0), "blocks": kw.get("blocks", []),  # noqa: E731
                             "blocked_by": kw.get("blocked_by", []), "review": kw.get("review")}
PLAN = {"summary": {"total": 5, "committed": 1, "blocked": 1, "parked": 0, "running": 0, "failed": 0,
                    "waiting": 2, "independent": 1, "deferred": 0},
        "tasks": [T(1, "committed"), T(2, "blocked", wave=1, blocks=[3, 4]), T(3, "waiting", wave=2, blocked_by=[2]),
                  T(4, "waiting", wave=2, blocked_by=[2]), T(5, "independent", wave=1,
                  review={"findings": [{"text": "x"}]})]}


def test_the_summary_line_reads_like_the_spec():
    assert js(["plan.js"], "taskSummary(args)", PLAN) == \
        "5 tasks · 1 committed · 1 blocked · 2 waiting on it · 1 independent"


def test_ranges_compress_runs():
    assert js(["plan.js"], "ranges(args)", [10, 11, 12, 20, 22, 24]) == "10–12, 20, 22, 24"
    assert js(["plan.js"], "ranges(args)", [3, 4]) == "3, 4"
    assert js(["plan.js"], "ranges(args)", []) == ""


def test_grouping_and_filters():
    by_status = js(["plan.js"], "groupTasks(args, 'status').map(g => [g.label, g.tasks.map(t => t.n)])", PLAN["tasks"])
    assert [g[1] for g in by_status] == [[2], [3, 4], [5], [1]]
    by_wave = js(["plan.js"], "groupTasks(args, 'wave').map(g => [g.label, g.tasks.map(t => t.n)])",
                 PLAN["tasks"] + [T(6, "pending", wave=None)])
    assert by_wave == [["Wave 1", [1]], ["Wave 2", [2, 5]], ["Wave 3", [3, 4]], ["Cycle", [6]]]
    assert js(["plan.js"], "filterTasks(args, 'stopped').map(t => t.n)", PLAN["tasks"]) == [2]
    assert js(["plan.js"], "filterTasks(args, 'findings').map(t => t.n)", PLAN["tasks"]) == [5]


def test_the_plan_mode_follows_the_route():
    for sub, started, mode in [("tasks", False, "tasks"), ("task-12", False, "tasks"), ("document", True, "document"),
                               ("docs/plan.md", True, "document"), (None, True, "tasks"), (None, False, "document")]:
        assert js(["plan.js"], "planMode(args[0], args[1])", [sub, started]) == mode, (sub, started)


def test_a_task_row_reads_its_numbers():
    assert js(["plan.js"], "tries(args)", {"attempts": 1}) == "1 try"
    assert js(["plan.js"], "tries(args)", {"attempts": 3, "resolvers": 2}) == "3 tries · 2 resolvers"
    assert js(["plan.js"], "args.map(reviewText)", [None, {"skipped": True}, {"blocking": 2}, {"blocking": 0}]) == \
        ["—", "skipped", "2 blocking", "✓ 0"]
    assert js(["plan.js"], "statusText(args)", T(3, "waiting", blocked_by=[2])) == "○ waiting on 2"


FILES = [{"name": "issue.md", "group": "request", "size": 6}, {"name": "handoffs/plan.md", "group": "handoffs", "size": 2048},
         {"name": "handoffs/build.md", "group": "handoffs", "size": 20000}, {"name": "pr.md", "group": "pull request", "size": 10}]


def test_the_file_list_groups_in_order_and_sizes_read_short():
    groups = js(["files.js"], "groupFiles(args).map(g => [g.group, g.files.map(f => f.name)])", FILES)
    assert groups == [["request", ["issue.md"]], ["handoffs", ["handoffs/plan.md", "handoffs/build.md"]], ["pull request", ["pr.md"]]]
    assert js(["files.js"], "args.map(fileSize)", [0, 6, 2048, 20000, 3 * 1024 * 1024]) == ["0 B", "6 B", "2.0 KB", "19.5 KB", "3.0 MB"]


def test_the_chosen_file_defaults_to_the_first():
    assert js(["files.js"], "pickFile(args[0], args[1])", [FILES, None]) == "issue.md"
    assert js(["files.js"], "pickFile(args[0], args[1])", [FILES, "handoffs/build.md"]) == "handoffs/build.md"
    assert js(["files.js"], "pickFile(args[0], args[1])", [[], None]) is None


def test_the_changes_summary_totals_added_and_deleted():
    changes = {"files": [{"path": "a", "status": "M", "added": 3, "deleted": 1}, {"path": "b", "status": "A", "added": None, "deleted": None},
                         {"path": "c", "status": "D", "added": 0, "deleted": 7}]}
    assert js(["files.js"], "changesSummary(args)", changes) == "Changes since the base: 3 files, +3 −8"
    assert js(["files.js"], "changesSummary(args)", {"files": [{"path": "a", "status": "M", "added": 1, "deleted": 0}]}) == \
        "Changes since the base: 1 file, +1 −0"


def test_a_deep_link_to_a_hidden_task_resets_the_filter():
    tasks = PLAN["tasks"]
    pick = "filterForTask(args[0], args[1], args[2])"
    assert js(["plan.js"], pick, [tasks, "stopped", "task-1"]) == "all"
    assert js(["plan.js"], pick, [tasks, "stopped", "task-2"]) == "stopped"
    assert js(["plan.js"], pick, [tasks, "stopped", "tasks"]) == "stopped"
    assert js(["plan.js"], pick, [tasks, "stopped", "task-99"]) == "stopped"


def test_the_truncation_note_counts_bytes_rounded_up():
    kb = "shownKb(args)"
    assert js(["artifact.js", "files.js"], kb, "a" * 1025) == 2
    assert js(["artifact.js", "files.js"], kb, "é" * 1024) == 2   # 2048 bytes, 1024 chars
    assert js(["artifact.js", "files.js"], kb, "") == 1


def test_only_a_run_without_a_branch_reads_no_branch_yet():
    none = "changesNone(args)"
    assert js(["files.js"], none, {"facts": {"branch": None}}) is True
    assert js(["files.js"], none, {"facts": {"branch": "flow/x"}}) is False
    assert js(["files.js"], none, None) is True  # no detail to say otherwise: the old answer


def test_tool_results_attach_to_their_call_across_pages():
    have = js(["sessions.js"], "mergeTurns([], args)", [{"kind": "tool", "id": "t1", "line": "Bash: ls"},
                                                       {"kind": "wait", "records": 2, "seconds": 5}])
    merged = js(["sessions.js"], "mergeTurns(args.have, args.page)",
                {"have": have, "page": [{"kind": "wait", "records": 3, "seconds": 40},
                                        {"kind": "tool_result", "id": "t1", "text": "a b", "is_error": False},
                                        {"kind": "tool_result", "id": "zz", "text": "orphan", "is_error": True}]})
    assert merged[0]["result"] == "a b" and merged[1] == {"kind": "wait", "records": 5, "seconds": 40}
    assert [t["kind"] for t in merged] == ["tool", "wait", "tool_result"]
    assert js(["sessions.js"], "waitText(args)", {"kind": "wait", "records": 4, "seconds": None}) == "waited (4 updates)"


def test_sessions_group_live_first_then_by_phase_and_filter():
    rows = [{"id": "s9", "phase": "build", "live": True, "exit_code": None, "role": "build"},
            {"id": "s8", "phase": "build", "live": False, "exit_code": 1, "role": "build"},
            {"id": "s5", "phase": "plan", "live": False, "exit_code": 0, "role": "plan"},
            {"id": "s3", "phase": "build", "live": False, "exit_code": 0, "role": "review"}]
    groups = js(["sessions.js"], "groupSessions(args).map(g => [g.phase, g.rows.map(r => r.id)])", rows)
    assert groups == [["live", ["s9"]], ["build", ["s8", "s3"]], ["plan", ["s5"]]]
    failed = js(["sessions.js"], "filterSessions(args, {phase: null, role: null, failed: true}).map(r => r.id)", rows)
    assert failed == ["s8"]


# A fake `api` whose answers the test hands out one by one: each call waits on its own deferred promise.
READS = """
var ui = {run: null, sessions: null};
var toast = () => {};
var runPath = (id) => "/api/runs/" + id;
var calls = [];
var api = (path) => new Promise((resolve) => calls.push({path: path, resolve: resolve}));
const tick = async () => { for (let i = 0; i < 20; i++) await null; };  // the vm has no timers: let the reads settle
const page = (texts, next) => ({turns: texts.map((t) => ({kind: "text", text: t})), next: next, size: 900, done: false});
const shown = (st) => ({open: st.open, loaded: st.loaded, next: st.next, turns: st.turns.map((t) => t.text)});
"""


def test_a_session_opened_while_another_is_read_is_read_too():
    got = js_async(["sessions.js"], READS + """(async () => {
        const st = sessionsState("r1");
        openTranscript(st, "s1");
        openTranscript(st, "s2");  // s1's read is still out
        const paths = calls.map((c) => c.path);
        calls[0].resolve(page(["from s1"], 500));
        await tick();
        const meanwhile = shown(st);
        calls[calls.length - 1].resolve(page(["from s2"], 300));
        await tick();
        return {paths: paths, meanwhile: meanwhile, after: shown(st)};
    })()""", None)
    assert got["paths"] == ["/api/runs/r1/sessions/s1/transcript?after=0", "/api/runs/r1/sessions/s2/transcript?after=0"]
    assert got["meanwhile"] == {"open": "s2", "loaded": False, "next": 0, "turns": []}  # s1's page is not s2's
    assert got["after"] == {"open": "s2", "loaded": True, "next": 300, "turns": ["from s2"]}


def test_a_reopened_session_drops_a_page_read_before_it_was_closed():
    got = js_async(["sessions.js"], READS + """(async () => {
        const st = sessionsState("r1");
        openTranscript(st, "s1");
        calls[0].resolve(page(["first"], 500));
        await tick();
        readTranscript(st, false);  // a follow read from 500, still out when the reader leaves
        openTranscript(st, null);
        openTranscript(st, "s1");  // read again from the start
        const paths = calls.map((c) => c.path);
        calls[1].resolve(page(["late"], 900));
        await tick();
        if (calls[2]) calls[2].resolve(page(["first"], 500));  // no third read: the reopened session is stranded
        await tick();
        return {paths: paths, after: shown(st)};
    })()""", None)
    assert got["paths"][1:] == ["/api/runs/r1/sessions/s1/transcript?after=500", "/api/runs/r1/sessions/s1/transcript?after=0"]
    assert got["after"] == {"open": "s1", "loaded": True, "next": 500, "turns": ["first"]}


def test_load_more_is_not_offered_when_a_read_finds_no_complete_line():
    got = js_async(["sessions.js"], READS + """(async () => {
        const st = sessionsState("r1");
        openTranscript(st, "s1");
        calls[0].resolve(page(["a"], 500));
        await tick();
        const first = st.stalled;
        readTranscript(st, false);  // the last line has no newline yet: nothing comes back and `next` stays
        calls[1].resolve({turns: [], next: 500, size: 900, done: false});
        await tick();
        const stuck = st.stalled;
        readTranscript(st, false);
        calls[2].resolve(page(["b"], 900));
        await tick();
        return {first: first, stuck: stuck, moved: st.stalled};
    })()""", None)
    assert got == {"first": False, "stuck": True, "moved": False}


def test_agents_group_by_run_with_idle_rows_first():
    rows = [{"run_id": "r1", "module": "a", "idle": False, "age_s": 50}, {"run_id": "r2", "module": "b", "idle": False, "age_s": 9},
            {"run_id": "r1", "module": "a", "idle": True, "age_s": 10}]
    got = js(["agents.js"], "agentsByRun(args).map(g => [g.run_id, g.rows.map(r => r.age_s)])", rows)
    assert got == [["r1", [10, 50]], ["r2", [9]]]


def test_a_repeated_block_cannot_be_approved_without_a_note():   # spec Verification U4, Review Focus 1
    item = {"run_id": "r", "kind": "blocked_repeat", "key": "build/x", "approve_note": "required"}
    refused = js(["inbox.js"], "approvePayload(args, {note: '   '})", item)
    assert refused["ok"] is False and "blocked again" in refused["error"]
    assert js(["inbox.js"], "approvePayload(args, {note: 'fixed the fixture'})", item) == \
        {"ok": True, "body": {"target": "build/x", "note": "fixed the fixture"}}


def test_a_phase_approval_never_sends_a_note():
    item = {"run_id": "r", "kind": "phase_approval", "phase": "define", "key": "define_approved", "approve_note": "none"}
    assert js(["inbox.js"], "approvePayload(args, {note: 'x'})", item) == {"ok": True, "body": {"target": "define"}}


def test_an_optional_note_is_sent_only_when_written():
    item = {"run_id": "r", "kind": "blocked", "key": "build/x", "approve_note": "optional"}
    assert js(["inbox.js"], "approvePayload(args, {note: ' '})", item) == {"ok": True, "body": {"target": "build/x"}}
    assert js(["inbox.js"], "approvePayload(args, {note: ' go '})", item) == \
        {"ok": True, "body": {"target": "build/x", "note": "go"}}


def test_a_phase_approval_carries_what_the_page_showed():
    item = {"run_id": "r", "kind": "phase_approval", "phase": "plan", "key": "plan_approved", "approve_note": "none"}
    got = js(["inbox.js"], "(viewedList = (id) => [{path: 'p.md', sha: 'abcdef1', run: id}], approvePayload(args, {note: ''}))", item)
    assert got == {"ok": True, "body": {"target": "plan", "viewed": [{"path": "p.md", "sha": "abcdef1", "run": "r"}]}}


def approval(run, **kw):
    return {"run_id": run, "kind": "phase_approval", "group": "approval", "phase": "define", "key": "define_approved",
            "actions": ["approve", "reject"], "approve_note": "none", **kw}


def test_batch_approvals_keeps_the_approvals_that_take_no_note():
    items = [approval("r1"), approval("r2", phase="plan"),
             {"run_id": "r1", "kind": "blocked", "group": "stop", "key": "build/x", "actions": ["approve", "reject"],
              "approve_note": "optional"},
             approval("r3", approve_note="required"),
             approval("r4", actions=["reject"]),
             {"run_id": "r5", "kind": "parked", "group": "stop", "key": "build/y", "actions": ["approve"],
              "approve_note": "optional"}]
    assert js(["inbox.js"], "batchApprovals(args).map(i => i.run_id)", items) == ["r1", "r2"]


def test_approve_all_sends_only_the_approvals_shown_when_it_armed():
    """An approval that arrives between the arming press and the confirming one is not approved unseen."""
    got = js_async(["inbox.js"], """(async () => {
      var sent = [];
      setTimeout = () => 0; clearTimeout = () => {};
      renderInbox = () => {};
      act = async (run, action, body) => { sent.push(run + ":" + action); return true; };
      viewedList = () => [];
      ui = {inbox: {view: {items: args.slice(0, 2)}, armed: null, armedAt: 0, drafts: new Map(), busy: new Set(),
                    sent: new Set()}};
      approveAllItems();  // arms over r1 and r2
      ui.inbox.view = {items: args};  // r3 arrives in the 4 seconds
      approveAllItems();  // confirms
      for (let i = 0; i < 50; i++) await null;
      return sent;
    })()""", [approval("r1"), approval("r2", phase="plan"), approval("r3")])
    assert got == ["r1:approve", "r2:approve"]


def test_a_constraint_approval_sends_the_flag_and_still_needs_a_required_note():
    item = {"run_id": "r", "kind": "gate_failed", "key": "build/build/task-2/commit", "approve_note": "optional",
            "actions": ["approve", "reject", "approve_constraint"]}
    assert js(["inbox.js"], "constraintPayload(args, {note: ' '})", item) == \
        {"ok": True, "body": {"target": "build/build/task-2/commit", "constraint": True}}
    again = dict(item, approve_note="required")
    assert js(["inbox.js"], "constraintPayload(args, {note: ''})", again)["ok"] is False


def test_questions_start_on_their_recommended_option():           # spec Verification U4
    qs = [{"id": "q1", "options": [{"key": "A"}, {"key": "B", "recommended": True}]}, {"id": "q2", "options": []}]
    assert js(["inbox.js"], "answerDefaults(args)", qs) == {"q1": "B", "q2": ""}


def test_an_answer_posts_its_own_key_and_prefers_written_text():  # Review Focus 2
    item = {"key": "build/build/task-4/implement"}
    got = js(["inbox.js"], "answerPayload(args, {q1: {choice: 'B', other: ''}, q2: {choice: '', other: ' pg '}})", item)
    assert got == {"ok": True, "body": {"key": "build/build/task-4/implement", "answers": {"q1": "B", "q2": "pg"}}}
    empty = js(["inbox.js"], "answerPayload(args, {q1: {choice: '', other: ' '}})", item)
    assert empty == {"ok": False, "error": "Choose or write at least one answer."}


def test_a_rejection_needs_a_note():
    item = {"kind": "phase_approval", "phase": "define", "key": "define_approved"}
    assert js(["inbox.js"], "rejectPayload(args, ' ')", item) == {"ok": False, "error": "A rejection needs a note."}
    assert js(["inbox.js"], "rejectPayload(args, 'cut scope')", item) == {"ok": True, "body": {"target": "define", "note": "cut scope"}}
    stop = {"kind": "blocked", "key": "build/x"}
    assert js(["inbox.js"], "rejectPayload(args, 'no')", stop)["body"]["target"] == "build/x"


def test_a_partial_answer_keeps_its_draft_and_others_forget_it():
    # `/answer` succeeds with complete: false when a question is still blank; the draft must keep the picks
    assert js(["inbox.js"], "inboxForgets('answer')", None) is False
    assert js(["inbox.js"], "['approve', 'reject'].map(inboxForgets)", None) == [True, True]


def test_items_group_by_run_or_by_kind():
    items = [{"run_id": "r1", "run_label": "a", "group": "stop", "key": "1"},
             {"run_id": "r2", "run_label": "b", "group": "approval", "key": "2"},
             {"run_id": "r1", "run_label": "a", "group": "question", "key": "3"}]
    by_run = js(["inbox.js"], "groupItems(args, 'run').map(g => [g.label, g.items.map(i => i.key)])", items)
    by_kind = js(["inbox.js"], "groupItems(args, 'kind').map(g => [g.label, g.items.map(i => i.key)])", items)
    assert by_run == [["a", ["1", "3"]], ["b", ["2"]]]
    assert by_kind == [["Approvals", ["2"]], ["Questions", ["3"]], ["Stops", ["1"]]]
    assert js(["inbox.js"], "groupItems(args, 'kind').map(g => g.key)", items[:1]) == ["stop"]
    assert js(["inbox.js"], "groupItems(args, 'run')", []) == []


def test_a_card_decided_elsewhere_says_by_whom():                  # spec Verification U4, Review Focus 3
    item = {"run_id": "r", "kind": "phase_approval", "phase": "define", "key": "define_approved"}
    recent = [{"run_id": "r", "phase": "define", "key": None, "action": "approved", "by": "alex",
               "ts": "2026-11-16T14:02:10+00:00"}]
    text = js(["inbox.js"], "goneText(args.item, args.recent)", {"item": item, "recent": recent})
    assert text.startswith("Approved from the CLI by alex at ")
    assert js(["inbox.js"], "goneText(args, [])", item) == "No longer waiting on you"


def test_an_answer_filled_into_questions_md_is_named_as_such():
    item = {"run_id": "r", "kind": "parked", "key": "build/x"}
    recent = [{"run_id": "r", "phase": "build", "key": "build/x", "action": "approved", "by": "questions.md",
               "ts": "2026-11-16T14:02:10+00:00"}]
    text = js(["inbox.js"], "goneText(args.item, args.recent)", {"item": item, "recent": recent})
    assert text.startswith("Answered in questions.md at ") and "CLI" not in text


def test_a_key_that_comes_back_as_a_new_item_drops_the_old_draft():
    pair = {"kept": {"since": "2026-11-16T10:00:00+00:00"}, "live": {"since": "2026-11-16T11:00:00+00:00"}}
    assert js(["inbox.js"], "inboxReturned(args.kept, args.live)", pair) is True
    same = {"kept": pair["kept"], "live": dict(pair["kept"])}
    assert js(["inbox.js"], "inboxReturned(args.kept, args.live)", same) is False


def test_the_gone_text_names_where_and_picks_the_newest_matching_entry():
    stop = {"run_id": "r", "kind": "blocked", "key": "build/build/task-1/implement"}
    other = {"run_id": "r2", "key": "build/build/task-1/implement", "action": "answered", "by": "zed", "ts": "2026-11-16T15:00:00+00:00"}
    mine = lambda action, by, ts: {"run_id": "r", "key": stop["key"], "phase": "build", "action": action, "by": by, "ts": ts}  # noqa: E731
    pick = "goneText(args.item, args.recent)"
    got = js(["inbox.js"], pick, {"item": stop, "recent": [other, mine("approved", "dashboard", "2026-11-16T14:00:00+00:00")]})
    assert got.startswith("Approved from the dashboard at ") and len(got.split(" at ")[1]) == 5
    got = js(["inbox.js"], pick, {"item": stop, "recent": [mine("answered", "runner", "2026-11-16T14:00:00+00:00")]})
    assert got.startswith("Answered by the runner at ")
    got = js(["inbox.js"], pick, {"item": stop, "recent": [mine("rejected", "sam", "2026-11-16T14:00:00+00:00"),
                                                           mine("approved", "alex", "2026-11-16T14:05:00+00:00")]})
    assert got.startswith("Approved from the CLI by alex at ")  # the newest entry of the two
    assert js(["inbox.js"], pick, {"item": stop, "recent": [other]}) == "No longer waiting on you"  # another run's key
    approval = {"run_id": "r", "kind": "phase_approval", "phase": "build", "key": "build_approved"}
    assert js(["inbox.js"], pick, {"item": approval, "recent": [mine("approved", "sam", "2026-11-16T14:00:00+00:00")]}) == \
        "No longer waiting on you"  # a phase approval matches its phase's entry, not a step's key inside that phase
    phase_entry = {"run_id": "r", "key": "build", "phase": "build", "action": "rejected", "by": "sam", "ts": "2026-11-16T14:00:00+00:00"}
    assert js(["inbox.js"], pick, {"item": approval, "recent": [phase_entry]}).startswith("Rejected from the CLI by sam at ")



def test_the_activity_query_reads_its_state():
    q = lambda s: js(["activity.js"], "activityQuery(args)", s)  # noqa: E731
    assert q({"filter": "all", "before": None, "turns": False}) == "?limit=200"
    assert q({"filter": "decisions", "before": 812, "turns": True}) == "?limit=200&kinds=decisions&before=812&turns=1"


def test_pages_merge_by_seq_newest_first_without_duplicates():
    have = [{"seq": 9, "headline": "old"}, {"seq": 5}]
    got = js(["activity.js"], "mergePages(args.have, args.page).map(e => [e.seq, e.headline || ''])",
             {"have": have, "page": [{"seq": 12}, {"seq": 9, "headline": "new"}]})
    assert got == [[12, ""], [9, "new"], [5, ""]]


CARDS = [{"run_id": "20261116-0900-feature-crm", "lane": "feature", "status": "running", "module": "crm", "issue": "81",
          "branch": "flow/feature/crm", "waiting": None},
         {"run_id": "20261116-0800-bug-auth", "lane": "bug", "status": "waiting_human", "module": "auth[v2]", "issue": None,
          "branch": "flow/bug/auth", "waiting": {"kind": "blocked"}}]
VIEWS_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_views_stub.js")


@pytest.mark.parametrize("query, expected", [
    ({}, ["crm", "auth[v2]"]),
    ({"lane": "bug"}, ["auth[v2]"]),
    ({"needs": True}, ["auth[v2]"]),
    ({"q": "#81"}, ["crm"]), ({"q": "81"}, ["crm"]),
    ({"q": "[v2"}, ["auth[v2]"]), ({"q": "(*"}, []), ({"q": "<b>"}, []),            # a search is plain text
    ({"status": "nope"}, ["crm", "auth[v2]"]), ({"lane": "nope"}, ["crm", "auth[v2]"]),  # an unknown value filters nothing
])
def test_cards_filter_by_lane_status_needs_and_plain_text(query, expected):
    got = js(["board.js"], "filterCards(args.cards, args.query, ['feature', 'bug'], ['running', 'waiting_human']).map(c => c.module)",
             {"cards": CARDS, "query": query})
    assert got == expected


def test_the_board_query_round_trips_through_the_hash():
    parse = lambda h: js([VIEWS_STUB, "run.js"], "parseRoute(args).query", h)  # noqa: E731
    assert parse("#/board?status=nope&x=1&needs=1&q=a%20b") == {"lane": None, "status": "nope", "needs": True, "q": "a b"}
    assert parse("#/board?needs=yes")["needs"] is False and parse("#/board") == {"lane": None, "status": None, "needs": False, "q": None}
    assert js([VIEWS_STUB, "run.js"], "parseRoute(args).view", "#/board?lane=bug") == "board"
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'board', query: {lane: 'bug', needs: true, q: ''}})", None) == "#/board?lane=bug&needs=1"
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'board', query: {lane: 'bug', status: 'running', needs: true, q: 'a b&c'}})", None) == \
        "#/board?lane=bug&status=running&needs=1&q=a+b%26c"
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'board', query: {}})", None) == "#/board"
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'board'})", None) == "#/board"
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'agents', query: {lane: 'bug'}})", None) == "#/agents"
    assert js([VIEWS_STUB, "run.js"], "parseRoute(args).view", "#/run/r1/gates") == "run"


def test_parked_labels_name_each_parked_step():
    card = {"parked": [{"key": "build/build/task-3/implement", "label": "Task 3 · implement", "kind": "needs_human",
                        "summary": "needs a decision", "since": "2026-11-22T00:00:00+00:00"},
                       {"key": "build/build/task-2/implement", "label": "", "kind": "blocked", "summary": "", "since": None}]}
    assert js(["board.js"], "parkedLabels(args.card)", {"card": card}) == [
        {"text": "parked: Task 3 · implement", "title": "needs a decision"},
        {"text": "parked: build/build/task-2/implement", "title": ""}]
    assert js(["board.js"], "parkedLabels(args.card)", {"card": {"parked": []}}) == []
    assert js(["board.js"], "parkedLabels(args.card)", {"card": {}}) == []


def test_done_shows_the_newest_first_up_to_the_cap():
    done = [{"run_id": f"r{i}", "ended_at": f"2026-11-{10 + i:02d}T00:00:00+00:00"} for i in range(5)]
    got = js(["board.js"], "doneCards(args, 3, false)", done)
    assert [c["run_id"] for c in got["cards"]] == ["r4", "r3", "r2"] and got["hidden"] == 2
    assert js(["board.js"], "doneCards(args, 3, true).hidden", done) == 0
    tied = [{"run_id": "a", "ended_at": None}, {"run_id": "b", "ended_at": None}, {"run_id": "c", "ended_at": "2026-11-10T00:00:00+00:00"}]
    assert [c["run_id"] for c in js(["board.js"], "doneCards(args, 9, false).cards", tied)] == ["c", "b", "a"]


def test_the_token_table_reads_one_row_per_step_kind():
    rows = js(["tokens.js"], "tokenRows(args)", [{"kind": "build.implement", "sessions": 101, "cost_usd": 48.2,
              "usd": {"cache_write": 23.73, "cache_read": 12.4, "output": 11.98, "input": 0},
              "turns_p50": 16, "turns_p90": 37, "prefix_write_p50": 25404, "tool_output_chars": 5950000}])
    assert rows == [["build.implement", "101", "$48.20", "$23.73", "$12.40", "$11.98", "16 · 37", "25.4K", "6.0M chars"]]


def test_compact_and_an_empty_table():
    assert js(["tokens.js"], "[compact(999), compact(1000), compact(2500000)]", None) == ["999", "1.0K", "2.5M"]
    assert js(["tokens.js"], "tokenRows(args)", []) == []


DOM_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_dom_stub.js")


def test_a_number_map_sends_numbers_and_skips_an_empty_value():
    """`session_budget_usd` is a `number` map: the Settings page must send numbers, which the server's check requires."""
    values = js([DOM_STUB, "settings.js"], "args.map(v => mapValue({value: v}, 'number'))", ["7.5", "10", "0", "", "  ", "abc"])
    assert values == [7.5, 10, 0, None, None, "abc"]  # `undefined` (an empty value: no entry) comes back as null; text stays text
    assert js([DOM_STUB, "settings.js"], "mapValue({value: '3'}, 'int')", None) == 3
    assert js([DOM_STUB, "settings.js"], "mapValue({value: ''}, 'int')", None) is None  # an `int` map still sends null for an empty value
    assert js([DOM_STUB, "settings.js"], "mapValue({value: '7'}, 'text')", None) == "7"
    assert js([DOM_STUB, "settings.js"], "args.map(v => mapValue({value: v}, 'number') === undefined)", ["", "5"]) == [True, False]


def test_the_usage_pill_reads_short():
    usage = {"mode": "on", "level": "soft", "waiting": 2, "note": None, "error": None,
             "windows": {"five_hour": {"utilization": 0.82, "resets_at": 1800000000, "stale": False},
                         "seven_day": {"utilization": 0.41, "resets_at": 1800300000, "stale": False}}}
    label = js(["board.js"], "usageLabel(args)", usage)
    assert label["text"] == "5h 82% · 7d 41%" and label["level"] == "soft" and label["title"].endswith(" · 2 runs wait")
    assert label["title"].startswith("resets ") and label["note"] == ""
    assert js(["board.js"], "usageLabel(args).text", {**usage, "windows": {}}) == ""
    assert js(["board.js"], "usageLabel(args).note", {**usage, "error": "bad json"}) == \
        "usage window file unreadable: bad json"
    assert js(["board.js"], "usageLabel(args).note", {**usage, "note": "rose", "error": "x"}) == "rose"


def test_the_usage_pill_leaves_out_stale_windows_and_names_the_mode():
    stale = {"utilization": 0.9, "resets_at": 1800000000, "stale": True}
    fresh = {"utilization": 0.3, "resets_at": 1800000000, "stale": False}
    usage = {"mode": "observe", "level": "clear", "waiting": 1, "note": None, "error": None,
             "windows": {"five_hour": stale, "seven_day": fresh}}
    label = js(["board.js"], "usageLabel(args)", usage)
    assert label["text"] == "7d 30% · observe" and label["title"].endswith(" · 1 run waits")
    assert js(["board.js"], "usageLabel(args).text", {**usage, "mode": "off"}) == "7d 30% · off"
    assert js(["board.js"], "usageLabel(args).title", {**usage, "waiting": 0}).count("·") == 0


def test_severity_class_knows_the_four_and_nothing_else():
    got = js(["board.js"], "['low','medium','high','critical','urgent','<b>',null].map(severityClass)", {})
    assert got == ["sev-low", "sev-medium", "sev-high", "sev-critical", None, None, None]


def test_alert_lines_count_and_name_dependabot_prs():
    item = {"alerts": [42, 43], "manifest": "requirements.txt", "dependabot_prs": [7]}
    assert js(["board.js"], "alertLines(args)", item) == ["2 alerts · requirements.txt", "Dependabot PR #7 open"]
    assert js(["board.js"], "alertLines(args)", {**item, "alerts": [42], "dependabot_prs": []}) == [
        "1 alert · requirements.txt"]


# `board.js` loads with no DOM, so these tests swap `el` for one that records its props and children as plain data.
FAKE_EL = ("el = (tag, p, ...c) => ({tag, p: p || {}, c: c.flat().filter((x) => x), addEventListener() {}});"
           "globalThis.Node = Object;")


def test_backlog_mark_names_the_alert_statuses():
    assert js(["board.js"], FAKE_EL + "backlogMark({status: 'no_fix'}).p", {}) == {"class": "badge lock", "text": "No fix yet"}
    assert js(["board.js"], FAKE_EL + "backlogMark({status: 'in_progress'}).p", {}) == {"class": "badge", "text": "In progress"}


ALERT = {"kind": "alert", "key": "alert:42", "label": "<b>requests</b> (pip)", "status": "ready", "severity": "high",
         "manifest": "requirements.txt", "alerts": [42], "dependabot_prs": [7], "blocked_by": [], "blocks": [],
         "parallel_with": [], "note": "", "failure": "", "removable": False,
         "url": "https://github.com/acme/app/security/dependabot/42"}


def test_an_alert_card_draws_its_pill_lines_and_link_as_text():
    node = js(["board.js"], FAKE_EL + "backlogNode(args)", ALERT)
    kids = node["c"]
    assert kids[0]["p"] == {"class": "title", "text": "<b>requests</b> (pip)"}
    assert kids[1]["p"] == {"class": "pill sev-high", "text": "high"}
    assert [k["p"] for k in kids[3:5]] == [{"class": "sub", "text": "1 alert · requirements.txt"},
                                           {"class": "sub", "text": "Dependabot PR #7 open"}]
    link = kids[5]["c"][0]
    assert link["p"]["text"] == "Alert ↗" and link["p"]["href"] == ALERT["url"]
    assert all("innerHTML" not in k["p"] for k in kids)


def test_an_alert_card_with_an_unknown_severity_draws_no_pill_and_an_issue_keeps_its_link_text():
    node = js(["board.js"], FAKE_EL + "backlogNode(args)", {**ALERT, "severity": "<b>", "url": ""})
    assert not [k for k in node["c"] if "pill" in (k["p"].get("class") or "")]
    assert not [k for k in node["c"] if k["tag"] == "div" and k["c"] and k["c"][0]["tag"] == "a"]  # no url: no link
    issue = {**ALERT, "kind": "issue", "key": "issue:1", "label": "#1 · x"}
    link = js(["board.js"], FAKE_EL + "backlogNode(args)", issue)["c"][2]["c"][0]
    assert link["p"]["text"] == "Issue ↗"


IDEA = {**ALERT, "kind": "module", "key": "module:i", "id": "i", "label": "An idea", "title": "An idea", "status": "ready",
        "planning": "backlog", "startable": True, "severity": None, "alerts": [], "dependabot_prs": [], "url": ""}


def _chips(item: dict) -> list:
    return [k["p"].get("text") for k in js(["board.js"], FAKE_EL + "backlogNode(args)", item)["c"]]


def test_an_idea_card_has_an_idea_chip_and_a_ready_one_does_not():
    assert "idea" in _chips(IDEA) and "idea" not in _chips({**IDEA, "planning": "ready"})
    assert "Start" in [b["p"].get("text") for k in js(["board.js"], FAKE_EL + "backlogNode(args)", IDEA)["c"]
                       for b in k["c"] if k["p"].get("class") == "moves"]


def test_an_item_that_is_not_startable_has_a_disabled_start_with_the_note():
    note = "runs in bug: only dashboard.backlog.module_lane items start from the Board"
    node = js(["board.js"], FAKE_EL + "backlogNode(args)", {**IDEA, "planning": "ready", "startable": False, "note": note})
    start = next(b for k in node["c"] if k["p"].get("class") == "moves" for b in k["c"])
    assert start["p"]["text"] == "Start" and start["p"]["disabled"] == "disabled" and start["p"]["title"] == note


def test_an_armed_idea_card_says_confirm_start():
    node = js(["board.js"], FAKE_EL + "backlogNode(args)", {**IDEA, "armed": True})
    assert [b["p"]["text"] for k in node["c"] if k["p"].get("class") == "moves" for b in k["c"]] == ["Confirm start"]


BOARDS_CARD = {**ALERT, "kind": "issue", "key": "issue:7", "label": "AB#7 · A story", "epic": False, "status": "ready",
               "url": "https://dev.azure.com/acme/proj/_workitems/edit/7"}


def _texts(node: dict) -> list:
    return [k["p"].get("text") for k in node["c"]]


def test_a_boards_epic_card_has_an_epic_badge_and_a_non_epic_one_has_none():
    epic = js(["board.js"], FAKE_EL + "backlogNode(args)", {**BOARDS_CARD, "epic": True})
    plain = js(["board.js"], FAKE_EL + "backlogNode(args)", BOARDS_CARD)
    assert {"tag": "span", "p": {"class": "badge", "text": "Epic"}} == {k: v for k, v in
        next(c for c in epic["c"] if c["p"].get("text") == "Epic").items() if k in ("tag", "p")}
    assert "Epic" not in _texts(plain)


def test_a_card_with_an_epic_key_links_the_work_item_and_a_github_card_keeps_its_issue_link():
    boards = js(["board.js"], FAKE_EL + "backlogNode(args)", BOARDS_CARD)
    links = [k["c"][0]["p"] for k in boards["c"] if k["c"] and k["c"][0]["tag"] == "a"]
    link = {"href": BOARDS_CARD["url"], "target": "_blank", "rel": "noopener noreferrer"}
    assert links == [{**link, "text": "AB#7 · A story"}, {**link, "text": "Work item ↗"}]  # the title is a link too (issue-162)
    github = {k: v for k, v in BOARDS_CARD.items() if k != "epic"}
    gh = js(["board.js"], FAKE_EL + "backlogNode(args)", github)
    assert [k["c"][0]["p"]["text"] for k in gh["c"] if k["c"] and k["c"][0]["tag"] == "a"] == ["Issue ↗"]


def test_a_card_without_epic_draws_what_it_drew_before():
    github = {k: v for k, v in BOARDS_CARD.items() if k != "epic"}
    node = js(["board.js"], FAKE_EL + "backlogNode(args)", github)
    assert node["p"]["class"] == "card backlog ready"
    assert [k["p"].get("class") for k in node["c"]] == ["title", "badge ready-mark", None, "moves"]


def test_a_taken_boards_card_shows_its_claim_as_text_and_a_stale_one_is_marked():
    taken = {**BOARDS_CARD, "status": "taken", "note": "Taken elsewhere", "by": "<img src=x onerror=alert(1)>",
             "run": "r1", "phase": "build", "updated": "2026-12-01T00:00:00Z", "age_s": 7200, "stale": False}
    node = js(["board.js"], FAKE_EL + "backlogNode(args)", taken)
    assert node["p"]["class"] == "card backlog taken"
    claim = [k for k in node["c"] if k["p"].get("class") == "sub" and "onerror" in k["p"]["text"]]
    assert [k["p"]["text"] for k in claim] == ["by <img src=x onerror=alert(1)> · build · 2 h"]
    assert claim[0]["c"] == [] and not [k for k in node["c"] if k["tag"] == "img"]
    notes = [k["p"]["text"] for k in node["c"] if k["p"].get("class") == "sub"]
    assert notes.index("Taken elsewhere") < notes.index(claim[0]["p"]["text"])
    assert "stale" not in _texts(node)
    stale = js(["board.js"], FAKE_EL + "backlogNode(args)", {**taken, "stale": True})
    assert stale["p"]["class"] == "card backlog taken stale"
    mark = next(k for k in stale["c"] if k["p"].get("text") == "stale")
    assert mark["p"]["class"] == "badge stale-mark"


ARM_STUBS = ("ui = {board: null, backlogArm: null, backlogArmAt: 0}; var sent = [], timers = [], now = 1000;"
             "setTimeout = (fn, ms) => { timers.push(ms); return 1; }; clearTimeout = () => {}; Date.now = () => now;"
             "toast = () => {}; refreshAfter = () => {}; api = async (url, body) => { sent.push([url, body]); return {}; };")


def test_an_idea_cards_start_arms_on_the_first_click_and_confirms_on_the_second_within_four_seconds():
    got = js_async(["board.js"], ARM_STUBS + """(async () => {
      await startItem(args);  // arms
      const first = [sent.length, ui.backlogArm];
      now += 3999;
      await startItem(args);  // confirms
      return [first, sent, ui.backlogArm, timers];
    })()""", IDEA)
    assert got == [[0, "module:i"], [["/api/backlog/start", {"module": "i", "confirm": True}]], None, [4000]]


def test_an_idea_cards_arming_lapses_after_four_seconds():
    got = js_async(["board.js"], ARM_STUBS + """(async () => {
      await startItem(args);
      now += 4001;
      await startItem(args);  // too late: it arms again and sends nothing
      return [sent, ui.backlogArm];
    })()""", IDEA)
    assert got == [[], "module:i"]


def test_a_ready_item_starts_on_one_click_with_no_confirm():
    got = js_async(["board.js"], ARM_STUBS + "(async () => { await startItem(args); return sent; })()",
                   {**IDEA, "planning": "ready"})
    assert got == [["/api/backlog/start", {"module": "i"}]]


def test_the_skipped_list_is_headed_not_on_the_backlog_for_a_backlog_pack():
    stubs = FAKE_EL + "ui = {skippedOpen: false};"
    node = js(["board.js"], stubs + "skippedNode(args, 'backlog')", ["a.md", "<b>b</b>.md"])
    assert node["tag"] == "details" and node["c"][0]["p"]["text"] == "Not on the backlog (2)"
    assert [c["p"]["text"] for c in node["c"][1:]] == ["a.md", "<b>b</b>.md"]
    other = js(["board.js"], stubs + "skippedNode(args, 'specs')", ["a.md"])
    assert other["p"]["text"] == "Not modules: a.md"


def test_dropped_items_fold_under_a_counted_heading_and_draw_their_titles_as_text():
    node = js(["board.js"], FAKE_EL + "ui = {droppedOpen: false}; droppedNode(args)",
              [{"id": "z", "title": "<b>Gone</b>"}, {"id": "y", "title": ""}])
    assert node["tag"] == "details" and node["c"][0]["p"]["text"] == "Dropped (2)"
    assert [c["p"] for c in node["c"][1:]] == [{"class": "muted", "text": "z · <b>Gone</b>"}, {"class": "muted", "text": "y"}]
    assert js(["board.js"], FAKE_EL + "ui = {}; droppedNode(args)", []) is None


# ------------------------------------------------------------------ the backlog file on the Board

FILE_ITEM = {"title": "An idea", "lane": "", "status": "backlog", "depends_on": ["a", "b"], "issue": None, "spec": "docs/specs/i.md",
             "notes": "keep this"}
FILE_CARD = {**IDEA, "item": FILE_ITEM, "local": False}
SHA = "ab" * 32
NEW_SHA = "cd" * 32
BOARD = "ui = {board: {backlog_sha256: '" + NEW_SHA + "', modules: ['a', 'b', 'i']}};"  # a refresh has moved it since the card was drawn


def _buttons(node: dict) -> list:
    return [b["p"]["text"] for k in node["c"] if k["p"].get("class") == "moves" for b in k["c"]]


def test_edit_sends_only_the_changed_fields_with_the_sha():
    form = {"title": "An idea", "lane": "", "status": "ready", "depends_on": ["b", "a"], "issue": "12", "spec": "docs/specs/i.md",
            "notes": "keep this"}
    got = js(["board.js"], BOARD + "editBody(args.card, args.form, '" + SHA + "')", {"card": FILE_CARD, "form": form})
    assert got == {"op": "edit", "id": "i", "fields": {"status": "ready", "issue": 12}, "sha256": SHA}  # the dependencies are the same set
    form = {"title": " New ", "lane": "bug", "status": "backlog", "depends_on": ["b"], "issue": "", "spec": "", "notes": ""}
    got = js(["board.js"], BOARD + "editBody(args.card, args.form, '" + SHA + "')", {"card": FILE_CARD, "form": form})
    assert got["fields"] == {"title": "New", "lane": "bug", "depends_on": ["b"], "spec": "", "notes": ""}
    unchanged = {**FILE_ITEM}
    assert js(["board.js"], BOARD + "editBody(args.card, args.form, '" + SHA + "').fields", {"card": FILE_CARD, "form": unchanged}) == {}
    cleared = js(["board.js"], BOARD + "editBody(args.card, args.form, '" + SHA + "').fields",
                 {"card": {**FILE_CARD, "item": {**FILE_ITEM, "issue": 7}}, "form": {**FILE_ITEM, "issue": ""}})
    assert cleared == {"issue": None}


def test_move_and_add_bodies_carry_the_sha():
    assert js(["board.js"], BOARD + "moveBody(args, true, '" + SHA + "')", FILE_CARD) == {"op": "move", "id": "i", "direction": "up", "sha256": SHA}
    assert js(["board.js"], BOARD + "moveBody(args, false, '" + SHA + "')", FILE_CARD)["direction"] == "down"
    assert js(["board.js"], BOARD + "addFromSpecBody(args, '" + SHA + "')", "docs/specs/x.md") == {
        "op": "add", "item": {"spec": "docs/specs/x.md", "status": "backlog"}, "sha256": SHA}


def test_move_buttons_only_on_open_file_cards():
    on = _buttons(js(["board.js"], FAKE_EL + "backlogNode(args)", FILE_CARD))
    assert "Move up" in on and "Move down" in on and "Edit" in on
    form_card = {**IDEA, "kind": "card", "key": "card:c1", "removable": True}
    issue_card = {**IDEA, "kind": "issue", "key": "issue:7"}
    for card in (form_card, issue_card, IDEA):
        shown = _buttons(js(["board.js"], FAKE_EL + "backlogNode(args)", card))
        assert "Move up" not in shown and "Move down" not in shown and "Edit" not in shown
    done = {**FILE_CARD, "item": {**FILE_ITEM, "status": "done"}}
    assert "Move up" not in _buttons(js(["board.js"], FAKE_EL + "backlogNode(args)", done))


def test_a_local_card_has_a_local_badge():
    def badges(card):
        return [k["p"].get("text") for k in js(["board.js"], FAKE_EL + "backlogNode(args)", card)["c"]]
    assert "local: commit to share" in badges({**FILE_CARD, "local": True})
    assert "local: commit to share" not in badges(FILE_CARD)
    assert "local: commit to share" not in badges({**IDEA, "local": True})  # only a card read from the file has an item


def test_not_on_the_backlog_entries_have_an_add_button_that_sends_the_spec():
    stubs = FAKE_EL + "ui = {skippedOpen: false};"
    node = js(["board.js"], stubs + "skippedNode(args, 'backlog')", ["a.md", "<b>b</b>.md"])
    rows = node["c"][1:]
    assert [r["p"]["text"] for r in rows] == ["a.md", "<b>b</b>.md"]
    assert [[b["p"]["text"] for b in r["c"]] for r in rows] == [["Add"], ["Add"]]
    other = js(["board.js"], stubs + "skippedNode(args, 'specs')", ["a.md"])
    assert other["p"]["text"] == "Not modules: a.md" and not other.get("c")
    got = js_async(["board.js"], BOARD + "var sent = []; toast = () => {}; refreshAfter = () => {};"
                   "api = async (url, body) => { sent.push([url, body]); return {ok: true}; };"
                   "(async () => { await addSpec(args, '" + SHA + "'); return sent; })()", "docs/specs/x.md")
    assert got == [["/api/backlog/file", {"op": "add", "item": {"spec": "docs/specs/x.md", "status": "backlog"}, "sha256": SHA}]]


ISSUE_CARD = {**IDEA, "kind": "issue", "key": "issue:7", "id": "7", "label": "#7 · <b>hostile</b>", "addable": True, "sha": SHA}
CLICKABLE_EL = ("el = (tag, p, ...c) => ({tag, p: p || {}, c: c.flat().filter((x) => x), addEventListener() {}});"
                "globalThis.Node = Object;")


def _add_issue_run(card: dict) -> list:
    """Draw `card`, click its **Add to backlog** button once if it has one, and return the texts of its buttons and the posts."""
    return js_async(["board.js"], BOARD + CLICKABLE_EL + "var sent = []; toast = () => {}; refreshAfter = () => {};"
                    "api = async (url, body) => { sent.push([url, body]); return {ok: true}; };"
                    """(async () => {
      const node = backlogNode(args);
      const moves = node.c.filter((k) => k.p.class === "moves").flatMap((k) => k.c);
      const add = moves.find((b) => b.p.text === "Add to backlog");
      if (add) await add.p.onclick({ stopPropagation() {} });
      return [moves.map((b) => b.p.text), sent];
    })()""", card)


def test_an_addable_issue_card_posts_add_issue_once_with_its_number_and_sha():
    texts, sent = _add_issue_run(ISSUE_CARD)
    assert "Add to backlog" in texts
    assert sent == [["/api/backlog/file", {"op": "add_issue", "number": "7", "sha256": SHA}]]  # the render's sha, not NEW_SHA


def test_the_add_issue_button_is_fixed_text_and_only_on_an_addable_issue_card():
    texts, sent = _add_issue_run({**ISSUE_CARD, "addable": False})
    assert "Add to backlog" not in texts and sent == []
    texts, _ = _add_issue_run({k: v for k, v in ISSUE_CARD.items() if k != "addable"})
    assert "Add to backlog" not in texts
    texts, _ = _add_issue_run({**IDEA, "addable": True})  # only an issue card has it
    assert "Add to backlog" not in texts
    texts, _ = _add_issue_run({**ISSUE_CARD, "label": "Add to backlog"})
    assert texts.count("Add to backlog") == 1
    texts, _ = _add_issue_run({**ISSUE_CARD, "label": "<img src=x onerror=alert(1)>"})
    assert not any("<img" in t for t in texts)


NEW_DATA = {"work_source_kind": "backlog", "new_task": {"feature": ["issue", "new_module"], "bug": ["issue", "task"]},
            "modules": ["a", "b"], "lane_phases": {"feature": ["define", "plan"], "bug": ["debug"]}, "after_choices": [{"key": "x", "label": "x"}]}


def _ids(nodes) -> list:
    return [n["p"]["id"] for n in walk(nodes) if "id" in n.get("p", {})]


def test_the_new_task_form_in_a_backlog_pack_adds_to_the_file_and_hides_stop_and_after():
    parts = js(["board.js"], FAKE_EL + "taskFormParts(args, 'feature', {})", NEW_DATA)
    ids = _ids(parts)
    assert ids == ["nt-issue", "nt-module", "nt-resp", "nt-deps"]
    # other kinds of work and other packs keep today's form
    assert "nt-stop" in _ids(js(["board.js"], FAKE_EL + "taskFormParts(args, 'bug', {})", NEW_DATA))
    other = js(["board.js"], FAKE_EL + "taskFormParts(args, 'feature', {})", {**NEW_DATA, "work_source_kind": "specs"})
    assert "nt-stop" in _ids(other)
    body = js(["board.js"], "newModuleBody(args, '" + SHA + "')",
              {"module": " crm ", "responsibility": "Does the  CRM\n  thing", "deps": ["a"], "issue": "12"})
    assert body == {"op": "add", "item": {"id": "crm", "title": "Does the CRM thing", "depends_on": ["a"], "status": "ready", "issue": 12},
                    "sha256": SHA}
    no_issue = js(["board.js"], "newModuleBody(args, '" + SHA + "')", {"module": "m", "responsibility": "x" * 300, "deps": [], "issue": ""})
    assert "issue" not in no_issue["item"] and len(no_issue["item"]["title"]) == 200 and no_issue["item"]["title"].endswith("…")


STALE = "backlog.yml changed on disk since the page read it: reload"
WRITE_STUBS = ("var said = [], reloads = 0; toast = (t) => said.push(t); refreshAfter = () => { reloads++; };"
               "var fail = (status, message) => { api = async () => { const e = new Error(message); e.status = status; throw e; }; };")


def test_a_409_tells_the_person_to_reload():
    got = js_async(["board.js"], WRITE_STUBS + """(async () => {
      fail(409, "backlog.yml changed on disk since the page read it: reload");
      const first = await writeBacklogFile({op: "move"}, "ok");
      fail(409, "HTTP 409");
      const second = await writeBacklogFile({op: "move"}, "ok");
      fail(409, "crm has a live run, r1 (running); cancel it first or let it finish");
      await writeBacklogFile({op: "edit"}, "ok");
      fail(400, "already first");
      const third = await writeBacklogFile({op: "move"}, "ok");
      return [first, second, third, said, reloads];
    })()""", None)
    assert got == ["stale", "stale", "failed",
                   [STALE, STALE, "crm has a live run, r1 (running); cancel it first or let it finish", "Could not save: already first"], 4]


def test_a_saved_write_toasts_and_reloads():
    got = js_async(["board.js"], WRITE_STUBS + "api = async () => ({ok: true}); (async () => [await writeBacklogFile({}, 'Saved'), said, reloads])()", None)
    assert got == ["saved", ["Saved"], 1]


def test_the_run_card_shows_its_local_only_note_as_text():
    node = js(["board.js"], FAKE_EL + "ui = {}; money = limits = arrow = ago = dur = () => ''; goRun = openPeek = () => {}; cardNode(args)",
              {"run_id": "r", "module": "m", "status": "running", "badge": "b", "gates": [], "strip": [], "backlog_note": "<b>x</b> remove that entry",
               "agent": None, "agents": [], "time_in_phase_s": 1, "wall_s": 1})
    def texts(n):
        if isinstance(n, dict):
            yield n["p"].get("text")
            for child in n["c"]:
                yield from texts(child)
    notes = [t for t in texts(node) if t == "<b>x</b> remove that entry"]
    assert len(notes) == 1



def _gate_texts(n):
    if isinstance(n, dict):
        yield n["p"].get("text")
        for child in n["c"]:
            yield from _gate_texts(child)


def _gate_tags(n):
    if isinstance(n, dict):
        yield n["tag"]
        for child in n["c"]:
            yield from _gate_tags(child)


def test_running_line_is_text():
    gate = {"key": "verify/verify", "gate": "engine_tests", "tier": "full", "elapsed_s": 3780, "timeout_s": 5400,
            "expected_s": 4200, "last": "<img src=x onerror=alert(1)>"}
    card = {"run_id": "r", "module": "m", "status": "running", "badge": "b", "gates": [], "strip": [], "agent": None,
            "agents": [], "time_in_phase_s": 1, "wall_s": 1, "running_gate": gate}
    node = js(["board.js"], FAKE_EL + "ui = {}; money = limits = arrow = ago = dur = () => ''; goRun = openPeek = () => {}; cardNode(args)",
              card)
    lines = [t for t in _gate_texts(node) if t and t.startswith("engine_tests")]
    assert lines == ['engine_tests · full · 63 / 90 min · ~70 min expected · last: "<img src=x onerror=alert(1)>"']
    assert "img" not in set(_gate_tags(node))
    quiet = js(["board.js"], FAKE_EL + "ui = {}; money = limits = arrow = ago = dur = () => ''; goRun = openPeek = () => {}; cardNode(args)",
               {**card, "running_gate": None})
    assert not [t for t in _gate_texts(quiet) if t and t.startswith("engine_tests")]
    bare = {**gate, "expected_s": None, "last": ""}
    assert js(["board.js"], "gateLine(args)", bare) == "engine_tests · full · 63 / 90 min"


def test_board_card_shows_waiting_on_reviewers_as_text():
    card = {"run_id": "r", "module": "m", "status": "running", "badge": "b", "gates": [], "strip": [], "agent": None,
            "agents": [], "time_in_phase_s": 1, "wall_s": 1, "running_gate": None,
            "waiting_reviewers": "<b>x</b>, Work items"}
    stubs = FAKE_EL + "ui = {}; money = limits = arrow = ago = dur = () => ''; goRun = openPeek = () => {}; cardNode(args)"
    node = js(["board.js"], stubs, card)
    lines = [t for t in _gate_texts(node) if t and t.startswith("waiting on reviewers")]
    assert lines == ["waiting on reviewers: <b>x</b>, Work items"]
    assert "b" not in set(_gate_tags(node))
    quiet = js(["board.js"], stubs, {**card, "waiting_reviewers": ""})
    assert not [t for t in _gate_texts(quiet) if t and t.startswith("waiting on reviewers")]


def test_the_agents_table_shows_the_running_line_as_text():
    gate = {"key": "verify/verify", "gate": "lint", "tier": "full", "elapsed_s": 60, "timeout_s": 600,
            "expected_s": None, "last": "<b>x</b>"}
    row = {"run_id": "r", "module": "m", "label": "s", "place": "p", "idle": False, "subagents": [], "age_s": 1,
           "running_gate": gate}
    table = js(["board.js", "agents.js"], FAKE_EL + "ui = {}; money = ago = arrow = () => ''; routeHash = () => '#'; goRun = () => {}; SESSIONS_TAB = 'sessions'; agentTable(args, false, false)", [row])
    lines = [t for t in _gate_texts(table) if t and t.startswith("lint")]
    assert lines == ['lint · full · 1 / 10 min · last: "<b>x</b>"']
    assert "b" not in set(_gate_tags(table))


# A write carries the sha of the render that drew what the person acted on, not the one a later refresh brought.
CLICK_STUBS = (BOARD + "var sent = []; toast = () => {}; refreshAfter = () => {}; dialog = () => {};"
               "api = async (url, body) => { sent.push(body); return {ok: true}; };")


def test_a_save_carries_the_sha_from_when_the_dialog_opened():
    form = {**FILE_ITEM, "status": "ready"}
    got = js_async(["board.js"], CLICK_STUBS + "(async () => { await saveEdit(args.card, args.form, '" + SHA + "'); return sent; })()",
                   {"card": FILE_CARD, "form": form})  # ui.board now holds NEW_SHA
    assert got == [{"op": "edit", "id": "i", "fields": {"status": "ready"}, "sha256": SHA}]
    nothing = js_async(["board.js"], CLICK_STUBS + "(async () => { await saveEdit(args.card, args.form, '" + SHA + "'); return sent; })()",
                       {"card": FILE_CARD, "form": FILE_ITEM})
    assert nothing == []


def _click(card: dict, text: str):
    return js_async(["board.js"], FAKE_EL + CLICK_STUBS + """(async () => {
      const node = backlogNode(args);
      const button = node.c.filter((k) => k.p.class === "moves").flatMap((k) => k.c).find((b) => b.p.text === '""" + text + """');
      await button.p.onclick({stopPropagation() {}});
      return sent;
    })()""", card)


def test_move_and_edit_buttons_use_the_sha_of_the_render_that_drew_the_card():
    assert _click({**FILE_CARD, "sha": SHA}, "Move up") == [{"op": "move", "id": "i", "direction": "up", "sha256": SHA}]
    assert _click({**FILE_CARD, "sha": SHA}, "Move down")[0]["sha256"] == SHA


def test_the_add_button_uses_the_sha_of_the_render_that_drew_the_row():
    got = js_async(["board.js"], FAKE_EL + CLICK_STUBS + "ui.skippedOpen = false;"
                   "(async () => { const row = skippedNode(args, 'backlog', '" + SHA + "').c[1]; await row.c[0].p.onclick(); return sent; })()", ["a.md"])
    assert got == [{"op": "add", "item": {"spec": "a.md", "status": "backlog"}, "sha256": SHA}]


def test_a_refresh_that_changes_the_file_redraws_the_backlog_cards():
    # the entry's data holds the sha, so `patchChildren` builds the card again instead of keeping one that carries the old sha
    source = Path(__file__).resolve().parent.parent.joinpath("dashboard_ui", "board.js").read_text(encoding="utf-8")
    assert source.count("sha: data.backlog_sha256") == 2


def test_the_edit_dialogs_lane_choices_are_the_packs_lanes():
    """Every lane of the pack, not only the New task form's, and the item's own lane even when the pack has dropped it."""
    stubs = ("el = (tag, p, ...c) => { const kids = c.flat().filter((x) => x);"
             " const n = {tag, p: p || {}, c: kids, addEventListener() {}, setAttribute(k, v) { n.p[k] = v; }};"
             " if (tag === 'select') n.options = kids; return n; }; globalThis.Node = Object;"
             "workLabel = (l) => l; var body; dialog = (title, b) => { body = b; };"
             "ui = {board: {backlog_sha256: 'x', modules: ['a', 'i'], lanes: ['feature', 'bug', 'vuln'],"
             " lane_phases: {feature: ['define']}}};")
    got = js(["board.js"], stubs + """editDialog(args);
      body.find((n) => n.p.id === 'ei-lane').c.map((o) => o.p.value)""", {**FILE_CARD, "item": {**FILE_ITEM, "lane": "old"}})
    assert got == ["", "feature", "bug", "vuln", "old"]


# ---- another machine's claim: a read-only card in its phase column

CLAIM = {"key": "claim:crm", "id": "crm", "title": "CRM sync", "lane": "feature", "column": "build", "phase": "build",
         "status": "running", "by": "Dana", "run": "20261125-120000-crm", "updated": "2026-11-22T12:00:00+00:00",
         "age_s": 3 * 86400 + 600, "stale": False, "unreadable": ""}


def _texts(node: dict) -> list:
    return [n["p"].get("text") for n in walk([node]) if n["p"].get("text") is not None]


def test_a_remote_claim_card_is_text_only():
    markup = "<img src=x onerror=1>"
    node = js(["board.js"], FAKE_EL + "remoteClaimNode(args)",
              {**CLAIM, "by": markup, "run": "<b>r</b>", "title": "<script>x</script>"})
    assert node["tag"] == "article" and "draggable" not in node["p"]
    assert not [n for n in walk([node]) if n["tag"] in ("button", "a", "input") or "onclick" in n["p"]]
    assert markup in " ".join(_texts(node))  # it is shown, as a text node, never parsed
    assert all(set(n["p"]) <= {"class", "text", "title", "role", "aria-label"} for n in walk([node]))
    # the run id reaches the page only as a tooltip, a text-valued property
    assert "<b>r</b>" in [n["p"].get("title") for n in walk([node])]


def test_the_card_names_the_claimant_phase_status_and_age():
    texts = " | ".join(_texts(js(["board.js"], FAKE_EL + "remoteClaimNode(args)", CLAIM)))
    for want in ("crm", "Dana", "build · running", "3 d"):
        assert want in texts
    assert "stale" not in texts
    ages = js(["board.js"], "args.map(claimAge)", [None, 30, 600, 7200, 86400 * 2 + 5])
    assert ages == ["", "just now", "10 min", "2 h", "2 d"]


def test_remote_cards_sit_in_their_phase_column():
    data = {"columns": ["Backlog", "plan", "build", "Done"], "backlog": [], "remote_claims": [
        CLAIM, {**CLAIM, "key": "claim:bad", "id": "bad", "column": "Backlog", "phase": "", "status": "",
                "by": "", "unreadable": "no claim.json", "age_s": None},
        {**CLAIM, "key": "claim:odd", "id": "odd", "column": "retired-phase"}]}
    stubs = FAKE_EL + "ui = {}; entry = (key, data, build) => ({key, data, build}); "

    def keys(column):
        return js(["board.js"], stubs + "columnEntries(args, " + repr(column) + ", []).map((e) => e.key)", data)

    assert keys("build") == ["col-head", "claim:crm"]
    assert keys("plan") == ["col-head"]
    # an unreadable claim, and one whose column the pack does not have, are in Backlog: never dropped
    assert keys("Backlog") == ["col-head", "claim:bad", "claim:odd"]
    head = js(["board.js"], stubs + "columnEntries(args, 'Backlog', [])[0].data", data)
    assert head["count"] == 2
    bad = js(["board.js"], stubs + "remoteClaimNode(args.remote_claims[1])", data)
    assert "no claim.json" in _texts(bad) and not [t for t in _texts(bad) if " · " in t]


def test_the_card_says_stale_and_the_note_shows():
    texts = _texts(js(["board.js"], FAKE_EL + "remoteClaimNode(args)", {**CLAIM, "stale": True}))
    assert "stale" in texts
    got = js(["board.js"], """
      var shown = {}; $ = (id) => (shown[id] = shown[id] || {hidden: false, textContent: ""});
      showClaimsNote(args); [shown["claims-note"].hidden, shown["claims-note"].textContent]""", "<b>origin</b> could not be read")
    assert got == [False, "<b>origin</b> could not be read"]
    assert js(["board.js"], """var shown = {}; $ = (id) => (shown[id] = shown[id] || {hidden: false, textContent: "x"});
      showClaimsNote(args); [shown["claims-note"].hidden, shown["claims-note"].textContent]""", None) == [True, ""]
    html = (Path(__file__).resolve().parent.parent / "dashboard.html").read_text(encoding="utf-8")
    assert 'id="claims-note"' in html and html.index('id="backlog-note"') < html.index('id="claims-note"')


def test_a_saved_edit_shows_the_notes_the_server_sent_as_text():
    got = js_async(["board.js"], WRITE_STUBS + """api = async () => ({ok: true, notes: ["claim of crm freed", "<b>x</b>"]});
      (async () => { await writeBacklogFile({}, 'Saved'); return said; })()""", None)
    assert got == ["Saved. claim of crm freed. <b>x</b>"]


# ---- the repository switcher (W3): the path prefix, the route's repository, the selection, the chips and the title
PAGE_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_page_stub.js")
REPOS = {"repos": [{"id": "api-1a2b3c4d", "name": "api", "state": "live", "waiting": 2, "active": 1, "failed": 0, "error": None},
                   {"id": "web-5e6f7a8b", "name": "web", "state": "live", "waiting": 0, "active": 0, "failed": 0, "error": None},
                   {"id": "docs-9c0d1e2f", "name": "docs", "state": "not_set_up", "waiting": 0, "active": 0, "failed": 0, "error": None},
                   {"id": "lib-0a1b2c3d", "name": "lib", "state": "error", "waiting": 0, "active": 0, "failed": 0, "error": "bad pack"}],
         "skipped": [], "default": "web-5e6f7a8b"}


def test_repo_path_prefixes_only_with_a_repository():
    assert js([PAGE_STUB, "core.js"], "repoPath('/api/board', 'api-1a2b3c4d')", None) == "/api/repos/api-1a2b3c4d/board"
    assert js([PAGE_STUB, "core.js"], "repoPath('/api/runs/r/approve', 'a/../b')", None) == "/api/repos/a%2F..%2Fb/runs/r/approve"
    assert js([PAGE_STUB, "core.js"], "[repoPath('/api/board', null), repoPath('/api/board', undefined)]", None) == ["/api/board"] * 2


def test_a_run_is_keyed_by_its_repository_on_a_page_of_several():
    assert js([PAGE_STUB, "core.js"], "[runKey('a', 'r1'), runKey(null, 'r1'), runKey(undefined, 'r1')]", None) == \
        ["a\u0000r1", "r1", "r1"]
    assert js([PAGE_STUB, "core.js"], "[ui.repo, ui.repos, ui.multi, ui.allRepos]", None) == [None, None, False, True]


def test_api_sends_to_the_selected_repository_unless_told_otherwise():
    got = js_async([PAGE_STUB, "core.js"], """var asked = [];
      fetch = async (path) => { asked.push(path); return {ok: true, status: 200, text: async () => "{}"}; };
      (async () => {
        await api('/api/board'); ui.repo = 'web-5e6f7a8b'; await api('/api/board'); await api('/api/repos', undefined, null);
        await api('/api/runs/r/approve', {}, 'api-1a2b3c4d'); return asked; })()""", None)
    assert got == ["/api/board", "/api/repos/web-5e6f7a8b/board", "/api/repos", "/api/repos/api-1a2b3c4d/runs/r/approve"]


def test_an_action_posts_to_its_own_repository_and_refreshes_only_its_own_run():
    got = js_async([PAGE_STUB, "core.js"], """var asked = [], after = [];
      fetch = async (path) => { asked.push(path); return {ok: true, status: 200, text: async () => "{}"}; };
      toast = () => {}; refreshAfter = (runId, repo) => after.push([runId, repo === undefined ? "-" : repo]);
      ui.repo = 'web-5e6f7a8b';
      (async () => { await act('r1', 'pause'); await act('r1', 'pause', {}, 'api-1a2b3c4d'); return [asked, after]; })()""", None)
    assert got == [["/api/repos/web-5e6f7a8b/runs/r1/pause", "/api/repos/api-1a2b3c4d/runs/r1/pause"],
                   [["r1", "-"], ["r1", "api-1a2b3c4d"]]]


def test_a_one_repository_view_shows_no_switcher():
    one = {"repos": REPOS["repos"][:1], "skipped": [], "default": "api-1a2b3c4d"}
    assert js(["repos.js"], "[isMulti(args.one), isMulti({repos: []}), isMulti(null), isMulti(args.all)]",
              {"one": one, "all": REPOS}) == [False, False, False, True]


def test_a_route_carries_its_repository_both_ways():
    parse = lambda h: js([VIEWS_STUB, "run.js"], "parseRoute(args)", h)  # noqa: E731
    back = lambda h: js([VIEWS_STUB, "run.js"], "routeHash(parseRoute(args))", h)  # noqa: E731
    run = parse("#/repo/api-1a2b3c4d/run/20261127-1200-x/plan")
    assert run["repo"] == "api-1a2b3c4d" and run["view"] == "run" and run["tab"] == "plan" and run["run"] == "20261127-1200-x"
    assert back("#/repo/api-1a2b3c4d/run/20261127-1200-x/plan") == "#/repo/api-1a2b3c4d/run/20261127-1200-x/plan"
    board = parse("#/repo/api-1a2b3c4d/board?lane=bug")
    assert board["repo"] == "api-1a2b3c4d" and board["view"] == "board" and board["query"]["lane"] == "bug"
    assert back("#/repo/api-1a2b3c4d/board?lane=bug") == "#/repo/api-1a2b3c4d/board?lane=bug"
    assert back("#/repo/a%2F..%2Fb/inbox") == "#/repo/a%2F..%2Fb/inbox" and parse("#/repo/a%2F..%2Fb/inbox")["repo"] == "a/../b"
    assert parse("#/board")["repo"] is None and parse("#/run/r1/gates")["repo"] is None
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'inbox', repo: null})", None) == "#/inbox"
    for empty in ("#/repo/", "#/repo//board", "#/repo"):
        got = parse(empty)
        assert got["view"] == "board" and got["repo"] is None, empty
    assert parse("#/repo/%zz/board")["view"] == "board" and parse("#/repo/%zz/board")["repo"] is None  # a malformed %
    # a route with no `repo` key takes the page's selection; with no `ui` (this test) that is none
    assert js([VIEWS_STUB, "run.js"], "routeHash({view: 'run', run: 'r1', tab: 'gates'})", None) == "#/run/r1/gates"
    assert js([VIEWS_STUB, "run.js"], "ui = {repo: 'web-5e6f7a8b'}; routeHash({view: 'run', run: 'r1', tab: 'gates'})", None) == \
        "#/repo/web-5e6f7a8b/run/r1/gates"
    assert js([VIEWS_STUB, "run.js"], "ui = {repo: 'web-5e6f7a8b'}; routeHash({view: 'board', query: {lane: 'bug'}, repo: null})", None) == \
        "#/board?lane=bug"


def test_the_selection_takes_the_hash_then_the_session_then_the_default():
    pick = lambda h, s, view=REPOS: js(["repos.js"], "pickRepo(args.view, args.h, args.s)", {"view": view, "h": h, "s": s})  # noqa: E731
    assert pick("api-1a2b3c4d", "web-5e6f7a8b") == "api-1a2b3c4d"
    for bad in ("docs-9c0d1e2f", "lib-0a1b2c3d", "nope", "../../etc", "", None):
        assert pick(bad, "api-1a2b3c4d") == "api-1a2b3c4d", bad
    assert pick(None, "docs-9c0d1e2f") == "web-5e6f7a8b"
    assert pick(None, None, {**REPOS, "default": "docs-9c0d1e2f"}) == "api-1a2b3c4d"  # then the first live row
    assert pick(None, None, {**REPOS, "default": None}) == "api-1a2b3c4d"
    assert pick("api-1a2b3c4d", None, {"repos": REPOS["repos"][2:], "skipped": [], "default": None}) is None
    assert pick("api-1a2b3c4d", None, None) is None


def test_a_routed_repository_keeps_the_selection_unless_the_hash_names_a_live_one():
    route = lambda h, cur, s=None: js(["repos.js"], "routeRepo(args.view, args.h, args.cur, args.s)",  # noqa: E731
                                      {"view": REPOS, "h": h, "cur": cur, "s": s})
    assert route("api-1a2b3c4d", "web-5e6f7a8b") == "api-1a2b3c4d"
    assert route("nope", "web-5e6f7a8b") == "web-5e6f7a8b" and route(None, "web-5e6f7a8b") == "web-5e6f7a8b"
    assert route("nope", "lib-0a1b2c3d") == "lib-0a1b2c3d"  # the selected repository broke: the selection stays
    assert route(None, None, "api-1a2b3c4d") == "api-1a2b3c4d" and route(None, None, "docs-9c0d1e2f") == "web-5e6f7a8b"


def test_chips_put_not_set_up_last_and_disable_what_is_not_live():
    chips = js(["repos.js"], "chipModel(args, 'api-1a2b3c4d')", REPOS)
    assert [c["name"] for c in chips] == ["api", "web", "lib", "docs"]
    by = {c["name"]: c for c in chips}
    assert [by[n]["disabled"] for n in ("api", "web", "lib", "docs")] == [False, False, True, True]
    assert by["lib"]["note"] == "bad pack" and by["api"]["waiting"] == 2 and by["docs"]["state"] == "not_set_up"
    assert [c["selected"] for c in chips] == [True, False, False, False] and by["web"]["id"] == "web-5e6f7a8b"
    assert js(["repos.js"], "chipModel(null, null)", None) == []


def test_the_saved_default_comes_after_the_hash_and_the_session_and_before_the_servers():
    view = {**REPOS, "preferred": "api-1a2b3c4d"}
    assert js(["repos.js"], "pickRepo(args, null, null)", view) == "api-1a2b3c4d"
    assert js(["repos.js"], "pickRepo(args, null, 'web-5e6f7a8b')", view) == "web-5e6f7a8b"
    assert js(["repos.js"], "pickRepo(args, 'web-5e6f7a8b', null)", view) == "web-5e6f7a8b"
    # a saved default that is not live is passed over
    assert js(["repos.js"], "pickRepo(args, null, null)", {**REPOS, "preferred": "docs-9c0d1e2f"}) == "web-5e6f7a8b"
    rows = js(["repos.js"], "chipModel(args, 'web-5e6f7a8b')", view)
    assert [r["preferred"] for r in rows] == [True, False, False, False]
    assert not any(r["preferred"] for r in js(["repos.js"], "chipModel(args, null)", REPOS))


MANY = {"repos": [{"id": f"r{i}", "name": n, "state": s, "waiting": 0}
                  for i, (n, s) in enumerate([("Tiva.PGB.Client", "live"), ("Tiva.PGB.Customer", "live"),
                                              ("tivacare", "live"), ("Tiva.Core", "error"),
                                              ("claude-howto", "not_set_up")])], "skipped": [], "default": "r0"}


def test_the_filter_keeps_the_rows_whose_name_holds_every_word_in_any_case():
    def names(query):
        return [r["name"] for r in js(["repos.js"], "filterRepos(chipModel(args.view, null), args.q)", {"view": MANY, "q": query})]

    assert names("") == names("   ") == names(None) == ["Tiva.PGB.Client", "Tiva.PGB.Customer", "tivacare", "Tiva.Core",
                                                          "claude-howto"]
    assert names("pgb") == ["Tiva.PGB.Client", "Tiva.PGB.Customer"]
    assert names("client PGB") == ["Tiva.PGB.Client"]
    assert names("TIVA c") == ["Tiva.PGB.Client", "Tiva.PGB.Customer", "tivacare", "Tiva.Core"]
    assert names("howto") == ["claude-howto"] and names("nothing") == []
    assert js(["repos.js"], "filterRepos(null, 'a')", None) == []


def test_the_arrow_keys_skip_what_cant_be_selected_and_wrap():
    def move(active, step, query=""):
        return js(["repos.js"], "moveActive(filterRepos(chipModel(args.view, null), args.q), args.a, args.s)",
                  {"view": MANY, "q": query, "a": active, "s": step})

    assert move(None, 1) == "r0" and move(None, -1) == "r2"
    assert move("r0", 1) == "r1" and move("r2", 1) == "r0" and move("r0", -1) == "r2"
    assert move("r3", 1) == "r0"  # a row that can't be selected is never active: the move starts over
    assert move("r0", 1, "core") is None and move(None, 1, "zzz") is None


def test_enter_picks_the_active_row_or_the_only_one_that_can_be_picked():
    def enter(active, query=""):
        return js(["repos.js"], "enterPick(filterRepos(chipModel(args.view, null), args.q), args.a)",
                  {"view": MANY, "q": query, "a": active})

    assert enter("r1") == "r1" and enter(None) is None and enter("r3") is None
    assert enter(None, "client") == "r0" and enter("r1", "client") == "r0"
    assert enter(None, "tiva") is None and enter(None, "core") is None  # several, or only one that is broken


def test_the_star_saves_or_clears_the_default_and_lists_the_repositories_again():
    got = js_async(["repos.js"], """(async () => {
      var asked = [], said = [], loads = 0;
      api = async (path, body, repo) => { asked.push([path, body, repo]); return {ok: true}; };
      toast = (text) => said.push(text); loadRepos = async () => { loads++; };
      ui = {repos: {repos: [{id: "a", name: "api", state: "live"}, {id: "d", name: "docs", state: "not_set_up"}],
                    preferred: null}, repo: "a"};
      await toggleDefault();
      ui.repos.preferred = "a"; await toggleDefault();
      ui.repo = "d"; await toggleDefault();  // not live: nothing is asked
      api = async () => { throw new Error("boom"); }; ui.repo = "a"; await toggleDefault();
      return [asked, said, loads]; })()""", None)
    asked, said, loads = got
    assert asked == [["/api/user-config/default", {"repo": "a"}, None], ["/api/user-config/default", {"repo": None}, None]]
    assert said[0] == "api is your default repository" and said[1].startswith("No default repository")
    assert said[2] == "Could not save the default: boom" and loads == 2


def test_the_tab_title_names_the_repository_or_counts_them():
    assert js(["repos.js"], "tabTitle(args)", REPOS) == "agentflow · 4 repositories"
    assert js(["repos.js"], "tabTitle(args)", {"repos": REPOS["repos"][:1], "skipped": [], "default": None}) == "agentflow · api"
    assert js(["repos.js"], "[tabTitle({repos: []}), tabTitle(null)]", None) == ["agentflow", "agentflow"]


def test_a_message_of_another_repository_is_not_the_pages_own():
    assert js(["repos.js"], "[streamOwn({repo: 'a'}, true, 'b'), streamOwn({repo: 'a'}, true, 'a'), streamOwn({repo: 'a'}, false, null)]",
              None) == [False, True, True]
    assert js(["repos.js"], "[streamOwn({}, true, 'a'), streamOwn({}, false, null)]", None) == [False, True]


def test_waiting_total_sums_every_row():
    assert js(["repos.js"], "waitingTotal(args)", REPOS) == 2
    assert js(["repos.js"], "[waitingTotal(null), waitingTotal({repos: [{waiting: null}, {}]})]", None) == [0, 0]


def test_a_repository_name_comes_from_the_list_else_the_id():
    assert js(["repos.js"], "ui = {repos: args}; [repoName('lib-0a1b2c3d'), repoName('nope')]", REPOS) == ["lib", "nope"]
    assert js(["repos.js"], "ui = {repos: null}; repoName('x')", None) == "x"


def test_only_an_empty_list_or_no_selection_shows_no_repository():
    broken = {**REPOS["repos"][3]}
    cases = [({"repos": []}, False, None), ({"repos": [broken]}, False, None), ({"repos": REPOS["repos"][:1]}, False, None),
             (REPOS, True, None), (REPOS, True, "lib-0a1b2c3d"), (REPOS, True, "api-1a2b3c4d"), (None, False, None)]
    got = js(["repos.js"], "args.map(([view, multi, repo]) => nothingToShow(view, multi, repo))", cases)
    # a page of one whose repository is broken asks the legacy route and shows its reason, as before
    assert got == [True, False, False, True, False, False, False]


def test_leaving_a_repository_asks_before_dropping_unsaved_settings():
    stubs = ("ui = {repos: null, repo: 'a'}; var asked = []; settings = {edits: new Map([['k', 1]]), yamlDirty: false};"
             "confirm = (text) => { asked.push(text); return answer; };")
    no = js(["repos.js"], stubs + "var answer = false; [settingsMayLeave(), settings.edits.size, asked]", None)
    assert no == [False, 1, ["Discard the unsaved Settings changes in a?"]]
    yes = js(["repos.js"], stubs + "var answer = true; [settingsMayLeave(), settings.edits.size, settingsMayLeave(), asked.length]", None)
    assert yes == [True, 0, True, 1]  # once let go, the route that follows does not ask again
    clean = js(["repos.js"], stubs + "settings.edits.clear(); var answer = false; [settingsMayLeave(), asked.length]", None)
    assert clean == [True, 0]


def test_a_late_config_answer_of_another_load_is_dropped():
    got = js_async([DOM_STUB, "settings.js"], """var rendered = [], answers = {};
      api = (path) => new Promise((resolve) => { answers[Object.keys(answers).length] = resolve; });
      var renderSettingsPage = () => rendered.push(settings.data.name);
      (async () => {
        const first = loadSettings(); const second = loadSettings();
        answers[1]({name: 'new'}); await second; answers[0]({name: 'old'}); await first;
        const third = loadSettings(); settings.request++; answers[2]({name: 'switched away'}); await third;
        return [rendered, settings.data.name]; })()""", None)
    assert got == [["new"], "new"]


# ---- the All-repositories Inbox and Agents: each item acts on its own repository (Review Focus 1 and 5)
def test_items_of_two_repositories_with_one_run_id_have_two_keys():
    pair = {"a": {"repo": "a", "run_id": "r", "key": "k"}, "b": {"repo": "b", "run_id": "r", "key": "k"},
            "none": {"run_id": "r", "key": "k"}}
    got = js([PAGE_STUB, "core.js", "inbox.js"], "[inboxItemKey(args.a), inboxItemKey(args.b), inboxItemKey(args.none)]", pair)
    assert got[0] != got[1] and got[2] == "r\u0000k"
    assert js(["inbox.js"], "[inboxItemKey(args.a), inboxItemKey(args.none)]", pair) == [got[0], "r\u0000k"]  # no core.js: same keys


def test_items_group_by_repository_and_run():
    items = [{"repo": "a", "run_id": "r", "run_label": "x", "group": "stop", "key": "1"},
             {"repo": "b", "run_id": "r", "run_label": "x", "group": "stop", "key": "1"},
             {"repo": "a", "run_id": "r", "run_label": "x", "group": "question", "key": "2"}]
    got = js([PAGE_STUB, "core.js", "inbox.js"], "groupItems(args, 'run').map(g => [g.repo, g.items.map(i => i.key)])", items)
    assert got == [["a", ["1", "2"]], ["b", ["1"]]]
    keys = js([PAGE_STUB, "core.js", "inbox.js"], "groupItems(args, 'run').map(g => g.key)", items)
    assert keys[0] != keys[1]


def test_gone_text_reads_only_its_own_repositorys_recent():
    item = {"repo": "a", "run_id": "r", "kind": "blocked", "key": "build/x"}
    other = {"repo": "b", "run_id": "r", "key": "build/x", "phase": "build", "action": "approved", "by": "dashboard",
             "ts": "2026-11-16T14:00:00+00:00"}
    mine = {**other, "repo": "a"}
    pick = "goneText(args.item, args.recent)"
    assert js(["inbox.js"], pick, {"item": item, "recent": [other]}) == "No longer waiting on you"
    assert js(["inbox.js"], pick, {"item": item, "recent": [other, mine]}).startswith("Approved from the dashboard at ")
    untagged = {"run_id": "r", "kind": "blocked", "key": "build/x"}
    assert js(["inbox.js"], pick, {"item": untagged, "recent": [{**other, "repo": None}]}).startswith("Approved from the dashboard")


SEND_STUBS = """var recorded = []; toast = () => {}; refreshAfter = () => {};
  fetch = async (path) => { recorded.push(path); return {ok: true, status: 200, text: async () => '{"ok": true}'}; };"""


def test_an_inbox_action_posts_to_the_items_repository_not_the_selected_one():  # spec Testing strategy; Review Focus 1
    item = {"run_id": "20261127-1200-same", "key": "plan_approved", "kind": "phase_approval", "phase": "plan"}
    got = js_async([PAGE_STUB, "core.js", "inbox.js"], SEND_STUBS + """(async () => {
      ui.repo = "b"; ui.multi = true;
      await inboxSend({repo: "a", ...args}, "approve", {target: "plan"});
      return recorded; })()""", item)
    assert got == ["/api/repos/a/runs/20261127-1200-same/approve"]
    one = js_async([PAGE_STUB, "core.js", "inbox.js"], SEND_STUBS + """(async () => {
      ui.repo = null; ui.multi = false;
      await inboxSend(args, "approve", {target: "plan"});
      return recorded; })()""", item)
    assert one == ["/api/runs/20261127-1200-same/approve"]
    refused = js_async([PAGE_STUB, "core.js", "inbox.js"], SEND_STUBS + """(async () => {
      ui.repo = "b"; ui.multi = true;
      const sent = await inboxSend(args, "approve", {target: "plan"});
      return [sent, recorded, inboxDraft(args).error]; })()""", item)
    assert refused == [False, [], "This card names no repository; reload the page."]


def test_typing_and_arming_one_card_never_touch_the_other_with_the_same_run_and_key():
    item = {"run_id": "r", "key": "k", "kind": "blocked", "approve_note": "optional", "actions": ["approve"]}
    got = js([PAGE_STUB, "core.js", "inbox.js"], """(() => {
      const a = {repo: "a", ...args}, b = {repo: "b", ...args};
      inboxDraft(a).note = "only for a"; ui.inbox.armed = inboxItemKey(a);
      return [inboxDraft(b).note, ui.inbox.armed === inboxItemKey(b), inboxDraft(a).note, ui.inbox.drafts.size]; })()""", item)
    assert got == ["", False, "only for a", 2]


def test_approve_all_posts_each_approval_to_its_own_repository():
    got = js_async(["inbox.js"], """(async () => {
      var sent = [];
      setTimeout = () => 0; clearTimeout = () => {};
      renderInbox = () => {};
      act = async (run, action, body, repo) => { sent.push(run + ":" + repo); return true; };
      viewedList = () => [];
      ui = {multi: true, repo: "c", inbox: {view: {items: args}, armed: null, armedAt: 0, drafts: new Map(), busy: new Set(),
                    sent: new Set()}};
      approveAllItems(); approveAllItems();
      for (let i = 0; i < 50; i++) await null;
      return sent;
    })()""", [approval("r1", repo="a"), approval("r2", phase="plan", repo="b")])
    assert got == ["r1:a", "r2:b"]


def test_a_phase_approval_carries_what_its_own_repository_showed():
    item = {"repo": "a", "run_id": "r", "kind": "phase_approval", "phase": "plan", "key": "plan_approved", "approve_note": "none"}
    got = js(["inbox.js"], "(viewedList = (id, repo) => [{path: id, sha: 'abcdef1', repo: repo}], approvePayload(args, {note: ''}))", item)
    assert got["body"]["viewed"] == [{"path": "r", "sha": "abcdef1", "repo": "a"}]


def test_agents_of_two_repositories_with_one_run_id_are_two_groups():
    rows = [{"repo": "a", "run_id": "r", "module": "x", "idle": False, "age_s": 5},
            {"repo": "b", "run_id": "r", "module": "x", "idle": False, "age_s": 9},
            {"repo": "a", "run_id": "r", "module": "x", "idle": True, "age_s": 1}]
    got = js([PAGE_STUB, "core.js", "agents.js"], "agentsByRun(args).map(g => [g.repo, g.rows.map(r => r.age_s)])", rows)
    assert got == [["a", [1, 5]], ["b", [9]]]


def test_the_header_inbox_count_is_only_set_from_a_view_on_a_page_of_one():
    assert js(["inbox.js"], "[inboxBadgeCount({items: [1, 2]}, false), inboxBadgeCount({items: [1, 2]}, true)]", None) == [2, None]


def test_the_inbox_badge_is_the_bare_number_and_the_tab_says_it():
    got = js(["inbox.js"], """var made = {"inbox-count": {textContent: "", hidden: true}, "tab-inbox": {title: "Inbox"}};
      $ = (id) => made[id] || null;
      const seen = () => [made["inbox-count"].textContent, made["inbox-count"].hidden, made["tab-inbox"].title];
      setInboxBadge(3); const three = seen(); setInboxBadge(0); const zero = seen(); setInboxBadge(1234);
      [three, zero, seen()]""", None)
    assert got == [["3", False, "Inbox: 3 waiting on you"], ["", True, "Inbox: nothing waiting on you"],
                   ["1234", False, "Inbox: 1234 waiting on you"]]
    assert js(["inbox.js"], "$ = () => null; setInboxBadge(2); 'ok'", None) == "ok"  # no header: no throw


def test_a_repositorys_failed_read_is_a_line_of_text_naming_it():
    errors = [{"repo": "a", "error": "events.jsonl: bad line 3"}, {"repo": "gone", "error": "<b>x</b>"}]
    got = js([PAGE_STUB, "core.js", "repos.js"], """(() => {
      ui.repos = {repos: [{id: "a", name: "api", state: "live"}]};
      return [viewErrorLines(args), viewErrorLines(undefined), viewErrorLines([])]; })()""", errors)
    assert got == [["api: events.jsonl: bad line 3", "gone: <b>x</b>"], [], []]


def test_the_agents_table_leads_with_the_repository_only_when_asked():
    rows = [{"repo": "a", "run_id": "r", "module": "m", "idle": False, "age_s": 5, "place": "build", "subagents": []}]
    got = js([PAGE_STUB, "core.js", "repos.js", "agents.js"], """(() => {
      routeHash = () => "#"; goRun = () => {}; SESSIONS_TAB = "sessions";
      el = (tag, attrs, ...kids) => ({tag: tag, attrs: attrs || {}, kids: kids.flat(Infinity)});
      ui.repos = {repos: [{id: "a", name: "api", state: "live"}]};
      const text = (n) => (n && typeof n === "object" ? (n.attrs && n.attrs.text) || "" : "") + (n && n.kids ? n.kids.map(text).join("|") : "");
      const heads = (t) => t.kids[0].kids[0].kids.map(text);
      return [heads(agentTable(args, false, true)), heads(agentTable(args, false, false)), heads(agentTable(args, false))]; })()""", rows)
    assert got[0][0] == "Repository" and got[0][1] == "Session" and len(got[0]) == len(got[1]) + 1
    assert got[1] == got[2] and got[1][0] == "Session"


# ---- the final fix wave: a broken Board never freezes the merged Inbox and Agents; a switch closes a modal; a rescan refetches tagged
def test_a_failing_board_does_not_stop_the_merged_inbox_from_drawing():  # Review Focus 4
    got = js_async(["repos.js"], """(async () => {
      const dirty = {board: false, agents: false, inbox: false}, drawn = [], failed = [];
      const draw = {board: (v) => drawn.push("board"), inbox: (v) => drawn.push("inbox:" + v.items.length), agents: (v) => drawn.push("agents"),
                    workflow: (v) => drawn.push("workflow"), fail: (name, err) => failed.push(name + ":" + err.message)};
      const conflict = () => { const e = new Error("pack broke on line 3"); e.status = 409; return Promise.reject(e); };
      const got = await settleRound({board: conflict(), agents: Promise.resolve({live: []}), workflow: conflict(), inbox: Promise.resolve({items: [1]})});
      drawRound(got, dirty, draw, true);
      return [drawn, failed, dirty]; })()""", None)
    assert got == [["agents", "inbox:1"], ["board:pack broke on line 3", "workflow:pack broke on line 3"],
                   {"board": True, "agents": False, "inbox": False}]


def test_a_page_of_one_keeps_a_failed_round_whole():
    got = js_async(["repos.js"], """(async () => {
      const dirty = {board: false, agents: false, inbox: false}, drawn = [], failed = [];
      const draw = {board: () => drawn.push("board"), inbox: () => drawn.push("inbox"), agents: () => drawn.push("agents"),
                    workflow: () => drawn.push("workflow"), fail: (name, err) => failed.push(name + ":" + err.message)};
      const got = await settleRound({board: Promise.resolve({}), agents: Promise.reject(new Error("HTTP 500")), workflow: null, inbox: Promise.resolve({})});
      drawRound(got, dirty, draw, false);
      return [drawn, failed, dirty]; })()""", None)
    assert got == [[], ["board:HTTP 500"], {"board": True, "agents": True, "inbox": True}]  # nothing drawn, all asked marked again


def test_a_part_that_throws_while_drawing_is_that_parts_failure_only():
    got = js(["repos.js"], """(() => {
      const dirty = {board: false, agents: false, inbox: false}, drawn = [], failed = [];
      const draw = {board: () => { throw new Error("bad card"); }, inbox: () => drawn.push("inbox"), agents: () => {}, workflow: () => {},
                    fail: (name, err) => failed.push(name + ":" + err.message)};
      drawRound({board: {v: {}}, inbox: {v: {}}}, dirty, draw, true);
      return [drawn, failed, dirty]; })()""", None)
    assert got == [["inbox"], ["board:bad card"], {"board": True, "agents": False, "inbox": False}]


APPLY_STUBS = """var settings = {request: 0, data: null, edits: new Map(), yamlDirty: false}, lastActivity = new Map(), dirty = {runs: new Set()};
  var closed = [], els = {dlg: {open: true, close() { this.open = false; closed.push("dlg"); }}, columns: {replaceChildren() {}},
    needs: {replaceChildren() {}}, summary: {classList: {toggle() {}}}};
  document.getElementById = (id) => els[id] || null;
  closePeek = () => {}; disarmBacklog = () => {}; renderRepos = () => {}; loadInfo = () => {}; boardRefresh = () => {}; showHostBadges = () => {};"""

SUMMARY_NODE = """var made = {summary: {textContent: "", title: "", cls: new Set(),
    classList: {toggle(c, on) { on ? made.summary.cls.add(c) : made.summary.cls.delete(c); }}}};
  document.getElementById = (id) => made[id] || null;
  const seen = () => [made.summary.textContent, made.summary.title, [...made.summary.cls]];"""


def test_set_summary_shows_a_notice_as_text_and_never_cuts_it():
    got = js([PAGE_STUB, "core.js"], SUMMARY_NODE + """
      setSummary("Could not load: HTTP 500"); seen()""", None)
    assert got == ["Could not load: HTTP 500", "", ["notice"]]


def test_set_summary_renders_the_segments_by_key():
    got = js([PAGE_STUB, "core.js"], SUMMARY_NODE + FAKE_EL + """
      var drawn; patchChildren = (parent, items, keyOf, render) => { drawn = items.map((i) => [keyOf(i), render(i)]); };
      setSummary(args); [[...made.summary.cls], drawn.map(([k, n]) => [k, n.p.class, n.p.title || null,
        n.c.map((item) => [item.p.class, item.c.map((x) => x.tag === "b" ? "b:" + x.p.text : x.p.class === "hdot" ? "dot" : x.p.text)])])]""",
             [{"key": "runs", "items": [{"cls": "st-run", "value": "1", "label": "running"}]},
              {"key": "spend", "level": "soft", "title": "t", "items": [{"label": "per run"}]}])
    assert got == [[], [["runs", "pill hseg", None, [["hk st-run", ["dot", "b:1", "running"]]]],
                        ["spend", "pill hseg soft", "t", [["hk", ["per run"]]]]]]


BOARD_STATS = {"counts": {"done": 30, "cancelled": 1, "running": 1, "waiting_human": 2, "odd_state": 4, "held": 1},
               "agents_running": {"total": 3, "by_agent": {}, "by_model": {"claude-opus-5-5": 2, "claude-sonnet-5-5": 1}},
               "spend_today": 60.84, "run_budget_usd": 8, "run_budget_hard_usd": 12}


def test_stats_parts_orders_the_statuses_and_keeps_every_fact():
    runs, agents, spend = js([PAGE_STUB, "core.js", "board.js"], "statsParts(args)", BOARD_STATS)
    assert runs["key"] == "runs" and [(i["label"], i["value"], i["cls"]) for i in runs["items"]] == [
        ("running", "1", "st-run"), ("held", "1", "st-warn"), ("waiting human", "2", "st-wait"),
        ("done", "30", "st-ok"), ("cancelled", "1", "st-muted"), ("odd state", "4", "st-muted")]  # an unknown status comes last
    assert agents == {"key": "agents", "title": "claude-opus-5-5 2 · claude-sonnet-5-5 1",
                      "items": [{"value": "3", "label": "agents running"}, {"label": "(opus-5-5 2 · sonnet-5-5 1)"}]}
    assert spend == {"key": "spend", "items": [{"value": "$60.84", "label": "today"},
                                               {"label": "per run: soft $8.00 · hard $12.00"}]}


def test_stats_parts_says_no_runs_one_agent_and_an_unset_budget():
    data = {"counts": {}, "agents_running": {"total": 1, "by_agent": {}, "by_model": {}},
            "spend_today": 0, "run_budget_usd": None, "run_budget_hard_usd": None}
    runs, agents, spend = js([PAGE_STUB, "core.js", "board.js"], "statsParts(args)", data)
    assert runs["items"] == [{"label": "no runs"}]
    assert agents == {"key": "agents", "title": "", "items": [{"value": "1", "label": "agent running"}]}
    assert spend["items"] == [{"value": "$0.00", "label": "today"}, {"label": "per run: soft - · hard -"}]


def test_the_board_hands_the_strip_to_set_summary_and_cuts_nothing():
    source = (ENGINE / "dashboard_ui" / "board.js").read_text(encoding="utf-8")
    assert "setSummary(statsParts(data));" in source and "…" not in source[source.index("function statsParts"):source.index("function renderBoard")]
    core = (ENGINE / "dashboard_ui" / "core.js").read_text(encoding="utf-8")
    setter = core[core.index("function setSummary"):core.index("\n}\n", core.index("function setSummary"))]
    assert "title = " not in setter and '"cut"' not in setter


def test_a_repository_switch_leaves_no_summary_tooltip():
    got = js([PAGE_STUB, "core.js", "repos.js"], APPLY_STUBS + """
      els.summary = {textContent: "", title: "", c: new Set(), classList: {toggle(k, on) { on ? els.summary.c.add(k) : els.summary.c.delete(k); }}};
      ui.repo = "a"; setSummary("done 3 · running 1"); applyRepo("b");
      [els.summary.textContent.startsWith("loading"), els.summary.title, [...els.summary.c]]""", None)
    assert got == [True, "", ["notice"]]


def test_no_ui_script_writes_the_summary_but_set_summary():
    for name in ("core.js", "board.js", "repos.js", "main.js"):
        source = (ENGINE / "dashboard_ui" / name).read_text(encoding="utf-8")
        assert '$("summary").textContent' not in source, name
    assert "setSummary(" in (ENGINE / "dashboard_ui" / "board.js").read_text(encoding="utf-8")


def test_the_board_filters_show_on_the_board_only():
    src = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    part = src[src.index("const VIEWS"):src.index("\n}\n", src.index("function show(")) + 2]
    got = js([PAGE_STUB, "core.js"], """var nodes = {};
      document.getElementById = (id) => (nodes[id] = nodes[id] || {hidden: false, a: {}, setAttribute(k, v) { this.a[k] = v; }});
      var setInboxKeys = () => {};
      """ + part + """
      ["board", "inbox", "settings", "graph", "run"].map((v) => { show(v);
        return [v, nodes["board-filters"].hidden, nodes["tab-inbox"].a["aria-pressed"], nodes["tab-settings"].a["aria-pressed"]]; })""", None)
    assert got == [["board", False, "false", "false"], ["inbox", True, "true", "false"],
                   ["settings", True, "false", "true"], ["graph", True, "false", "false"],
                   ["run", True, "false", "false"]]


def test_a_repository_switch_closes_an_open_dialog():
    got = js([PAGE_STUB, "core.js", "repos.js"], APPLY_STUBS + """
      (() => {
        ui.repo = "a"; applyRepo("b"); const first = [els.dlg.open, closed.length];
        els.dlg.open = false; applyRepo("a");  // a closed dialog is left alone
        return [first, closed.length]; })()""", None)
    assert got == [[False, 1], 1]


def test_a_dialogs_answer_after_a_switch_closes_nothing_and_still_floats_its_message():
    got = js_async([PAGE_STUB, "core.js", "dialogs.js"], """(async () => {
      const made = {};
      const node = (id) => ({id: id, textContent: "", hidden: false, open: false, classList: {toggle() {}}, replaceChildren() {}, replaceWith(n) { made[id] = n; },
        cloneNode() { const c = node(id); c.handlers = {}; c.addEventListener = (t, f) => { c.handlers[t] = f; }; return c; },
        showModal() { this.open = true; }, close() { this.open = false; }});
      for (const id of ["dlg", "dlg-title", "dlg-body", "dlg-ok", "dlg-cancel", "dlg-msg"]) made[id] = node(id);
      document.getElementById = (id) => made[id];
      var floated = [], closes = 0, release;
      toast = (t) => floated.push(t);
      const dlg = made.dlg; const realClose = dlg.close; dlg.close = function () { closes++; realClose.call(this); };
      dialog("t", [], () => new Promise((resolve) => { release = resolve; }), "OK");
      const click = made["dlg-ok"].handlers.click();  // OK pressed: the action is in flight
      dlg.close();  // the repository switch closes the dialog
      dialogSaid = "recorded elsewhere";  // what the in-flight action said meanwhile
      release(true);
      await click;
      return [dlg.open, closes, floated]; })()""", None)
    assert got == [False, 1, ["recorded elsewhere"]]  # the late answer closed nothing again and threw nothing


def test_a_rescan_that_adds_a_second_repository_refetches_the_inbox_tagged():
    got = js_async([PAGE_STUB, "core.js", "repos.js"], """var dirty = {inbox: false, agents: false, board: false, runs: new Set()}, refreshed = 0;
    (async () => {
      parseRoute = () => ({repo: null}); setInboxBadge = () => {}; renderRepos = () => {}; renderAllChips = () => {}; routeHash = () => "#/inbox";
      boardRefresh = () => { refreshed++; };
      const one = {repos: [{id: "a", name: "a", state: "live", waiting: 0}], skipped: [], default: "a"};
      const two = {repos: [{id: "a", name: "a", state: "live", waiting: 0}, {id: "b", name: "b", state: "live", waiting: 0}], skipped: [], default: "a"};
      var answer = one; api = async () => answer;
      await loadRepos();  // the page's first answer: nothing to refetch
      const first = [dirty.inbox, dirty.agents, refreshed];
      answer = two; await loadRepos();
      return [first, [dirty.inbox, dirty.agents, refreshed], ui.repo, ui.multi]; })()""", None)
    assert got == [[False, False, 0], [True, True, 1], "a", True]


# ---- the Settings page's addresses and remembered places (SU2)
SETTINGS_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_settings_stub.js")
SP = [SETTINGS_STUB, "settings_page.js"]
PAGE = [VIEWS_STUB, SETTINGS_STUB, "repos.js", "run.js", "folder_picker.js", "settings.js", "user_settings.js", "ghe_settings.js", "connect.js", "settings_page.js"]


def test_a_settings_route_parses_and_formats_both_ways():
    def parse(h):
        return js([VIEWS_STUB, "run.js"], "parseRoute(args)", h)

    def back(h):
        return js([VIEWS_STUB, "run.js"], "routeHash(parseRoute(args))", h)

    for h in ("#/settings", "#/settings/you", "#/settings/repo/run-defaults", "#/settings/repo/protected",
              "#/settings/repo/yaml", "#/settings/repo/ci?key=ci.poll_s", "#/settings/you/agent-my-agent-2",
              "#/repo/api-1a2b3c4d/settings/repo/ci?key=ci.poll_s", "#/settings/repo?q=budget",
              "#/settings/you/budgets?key=defaults.run_budget_usd&q=budget&show=changed"):
        assert back(h) == h, h
    got = parse("#/repo/api-1a2b3c4d/settings/repo/ci?key=ci.poll_s&q=x&show=set")
    assert {k: got[k] for k in ("view", "repo", "scope", "section", "key", "q", "show")} == \
        {"view": "settings", "repo": "api-1a2b3c4d", "scope": "repo", "section": "ci", "key": "ci.poll_s", "q": "x", "show": "set"}
    assert back("#/settings/repo/ci?q=x&show=set") == "#/settings/repo/ci?q=x&show=set"

    def pick(h):
        return [parse(h)[k] for k in ("scope", "section", "key")]

    assert parse("#/settings/repo?show=other")["show"] is None  # only set and changed are filters
    assert parse("#/settings/repo?q=%20%20")["q"] is None  # a blank query is no query
    assert parse("#/settings?q=x")["q"] is None  # a query needs a scope

    assert pick("#/settings/them/ci") == [None, None, None]  # an unknown scope: the page decides
    assert pick("#/settings/repo/ci/extra") == ["repo", "ci", None]
    assert pick("#/settings/repo/ci?key=") == ["repo", "ci", None]
    assert pick("#/settings/repo?key=a.b") == ["repo", None, None]  # a key needs a section
    assert parse("#/settings/you/%zz")["view"] == "board"  # a malformed %, as for every route


PLACES = "readPlaces(args)"


def test_remembered_places_read_whatever_the_storage_holds():
    empty = {"you": {"section": None, "open": None}, "repo": {"section": None, "open": None}}
    for bad in (None, "", "nope", "[]", '{"you": 3}', '{"repo": {"section": 7, "open": "x"}}'):
        assert js(SP, PLACES, bad) == empty, bad
    good = '{"you": {"section": "budgets", "open": ["runs", "runs", 4]}, "repo": {"section": "ci", "open": []}}'
    assert js(SP, PLACES, good) == {"you": {"section": "budgets", "open": ["runs"]},
                                    "repo": {"section": "ci", "open": []}}


SECS = [{"id": "run-defaults", "group": "runs"}, {"id": "recovery", "group": "runs"},
        {"id": "agent-claude", "group": "agents"}, {"id": "ci", "group": "github"}]
GIDS = ["runs", "agents", "github"]
SETTLE = "settle(args.place, args.scope, args.route, args.secs, args.gids, args.narrow)"


def _settle(place, route, scope="repo", narrow=False):
    return js(SP, SETTLE, {"place": place, "scope": scope, "route": route, "secs": SECS, "gids": GIDS,
                           "narrow": narrow})


def test_the_open_groups_follow_the_route_and_the_remembered_set():
    nothing = {"section": None, "open": None}
    first = _settle(nothing, {"section": None, "key": None})
    assert first == {"section": "run-defaults", "group": "runs", "open": ["runs"], "rewrite": True}  # only the current group
    ci = _settle({"section": "run-defaults", "open": ["runs"]}, {"section": "ci", "key": None})
    assert ci["open"] == ["runs", "github"] and ci["rewrite"] is False  # a route opens its group, the rest stay
    reload = _settle({"section": "ci", "open": []}, {"section": "ci", "key": None})
    assert reload["open"] == []  # collapsed, then reloaded: stays collapsed
    keyed = _settle({"section": "ci", "open": []}, {"section": "ci", "key": "ci.poll_s"})
    assert keyed["open"] == ["github"]  # a key to focus opens its group
    gone = _settle({"section": "agent-codex", "open": ["nope", "agents"]}, {"section": None, "key": None})
    assert gone["section"] == "run-defaults" and gone["open"] == ["runs", "agents"] and gone["rewrite"] is True
    unknown = _settle({"section": "ci", "open": ["github"]}, {"section": "agent-codex", "key": None})
    assert unknown["section"] == "run-defaults" and unknown["rewrite"] is True  # an unknown section: the first, not the remembered
    assert _settle({"section": "ci", "open": []}, {"section": "yaml", "key": None})["group"] is None
    assert _settle(nothing, {"section": "yaml", "key": None}, scope="you")["section"] == "run-defaults"  # no yaml in Your settings
    narrow = _settle({"section": "run-defaults", "open": ["runs", "agents"]}, {"section": "ci", "key": None}, narrow=True)
    assert narrow["open"] == ["github"]  # a narrow screen keeps only the current group open after a move


def test_the_scope_the_page_opens_on():
    pick = "[pickScope(null, true), pickScope('you', true), pickScope('repo', false), pickScope('them', true)]"
    assert js(SP, pick, None) == ["repo", "you", "you", "repo"]


def test_a_heading_toggles_its_group_and_a_dot_carries_the_strongest_mark():
    assert js(SP, "toggleOpen(['github'], 'runs', ['runs', 'agents', 'github'])", None) == ["runs", "github"]
    assert js(SP, "toggleOpen(['runs', 'github'], 'runs', ['runs', 'agents', 'github'])", None) == ["github"]
    assert js(SP, "[dotOf([]), dotOf([null, 'pend']), dotOf(['pend', 'bad', null])]", None) == [None, "pend", "bad"]


def _repo_data():  # three groups; the page must render one
    def f(k, present=False, **kw):
        return {"key": k, "label": ".".join(k), "kind": "int", "value": 1, "present": present,
                "source": "project" if present else "engine", "target": "project", "help": "", **kw}

    return {"path": "/r/.agentflow/config.yaml", "sha256": "a" * 64, "text": "version: 1\n", "protected": ["version"],
            "protected_sources": {}, "groups": [{"id": "runs", "title": "Runs"}, {"id": "agents", "title": "Agents and models"},
                                               {"id": "github", "title": "GitHub"}],
            "sections": [{"id": "run-defaults", "group": "runs", "title": "Run defaults", "note": "", "fields": [f(["defaults", "a"], True), f(["defaults", "b"])]},
                         {"id": "recovery", "group": "runs", "title": "Recovery", "note": "", "fields": [f(["recovery", "c"])]},
                         {"id": "agent-claude", "group": "agents", "title": "Agent: claude", "note": "", "fields": [f(["agents", "claude", "d"])]},
                         {"id": "ci", "group": "github", "title": "CI", "note": "", "fields": [f(["ci", "poll_s"], True), f(["ci", "e"])]}]}


ROWS = "walkAll(nodes['set-body']).filter((n) => /^frow/.test(n.p && n.p.class || '')).map((n) => n.c[0].c.find((k) => k.p.class === 'key').p.text)"
HEADS = "walkAll(nodes['set-nav']).filter((n) => n.p && n.p.class === 'gh').map((n) => [n.p['aria-expanded'], n.c.map((k) => k.p ? k.p.text : k)])"


def test_the_page_renders_one_group_and_the_nav_opens_only_its_group():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: null, section: null, key: null}); [ROWS_, HEADS_, replaced, localStorage.getItem('agentflow-settings')]"""
             .replace("ROWS_", ROWS).replace("HEADS_", HEADS), _repo_data())
    rows, heads, replaced, stored = got
    assert rows == ["defaults.a", "defaults.b", "recovery.c"]  # the Runs group only
    assert [h[0] for h in heads] == ["true", "false", "false"] and heads[0][1][-1] == "1/3" and heads[2][1][-1] == "1/2"
    assert replaced == ["#/settings/repo/run-defaults"]  # #/settings reopened on the first section, the address rewritten
    assert json.loads(stored)["repo"] == {"section": "run-defaults", "open": ["runs"]}


def test_an_edit_survives_navigation_and_dots_a_collapsed_group():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      const ctl = settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0]; ctl.value = '7'; ctl.on.input();
      openSettings({scope: 'repo', section: 'run-defaults', key: null});
      const toggle = walkAll(nodes['set-nav']).find((n) => n.p && n.p.class === 'gh' && n.c.includes('GitHub')); toggle.p.onclick();
      const dots = walkAll(nodes['set-nav']).filter((n) => n.p && n.p.class === 'gh').map((n) => walkAll(n).some((k) => k.p && k.p.class === 'pend'));
      openSettings({scope: 'repo', section: 'ci', key: null});
      [String(settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0].p.value), dots, nodes['set-count-repo'].textContent]""",
             _repo_data())
    assert got == ["7", [False, False, True], "1"]  # kept in its control; GitHub collapsed shows the dot


def test_settings_loads_on_entering_or_with_no_data_never_on_a_section_click():
    got = js(SP, """const s = (data, n, dirty) => ({data, edits: new Map(Array.from({length: n}, (_, i) => [i, 1])), yamlDirty: dirty});
      [needsLoad(true, s({}, 0, false)), needsLoad(false, s({}, 0, false)), needsLoad(false, s(null, 0, false)),
       needsLoad(true, s({}, 1, false)), needsLoad(true, s({}, 0, true))]""", None)
    assert got == [True, False, True, False, False]


def test_a_key_in_the_address_focuses_its_field_once():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: 'ci.poll_s'});
      const entry = settings.rows.get(keyId(['ci', 'poll_s'])); const first = [entry.row.scrolled, entry.row.c[1].c[0].focused, replaced.length];
      renderSettingsPage(); [first, !!settings.rows.get(keyId(['ci', 'poll_s'])).row.scrolled]""", _repo_data())
    assert got == [[True, True, 0], False]  # focused, the address kept as is; a later render does not focus it again


# ---- find and filter (SU3)
def test_search_matches_label_key_help_and_titles_as_plain_text():
    f = {"key": ["defaults", "run_budget_usd"], "label": "Run budget (USD)", "help": "soft cap per run"}
    cases = [("budget", True), ("RUN_BUDGET", True), ("soft cap", True), ("run defaults", True), ("runs", True),
             ("budget poll", False), ("(usd)", True), ("*", False), ("", True)]
    got = js(SP, "args.cases.map(([q]) => fieldMatches(args.f, {title: 'Run defaults'}, {title: 'Runs'}, matchWords(q)))", {"f": f, "cases": cases})
    assert got == [want for _, want in cases]
    assert js(SP, "hitParts(args, matchWords('(min) a.b'))", "Step timeout (min) for a.b and A.B") == \
        [["Step timeout ", False], ["(min)", True], [" for ", False], ["a.b", True], [" and ", False], ["A.B", True]]


def test_a_search_opens_exactly_the_groups_with_a_match_until_it_is_cleared():
    ids = ["runs", "agents", "github"]
    got = js(SP, "[filterOpen(args.ids, args.n, []), filterOpen(args.ids, args.n, [['runs', false], ['github', true]])]",
             {"ids": ids, "n": {"runs": 2, "agents": 1, "github": 0}})
    assert got == [["runs", "agents"], ["agents", "github"]]


def test_slash_finds_a_setting_unless_the_reader_is_typing():
    evs = [{"key": "/", "target": {"tagName": "BODY"}}, {"key": "/", "target": {"tagName": "INPUT"}},
           {"key": "/", "ctrlKey": True, "target": {"tagName": "BODY"}}, {"key": "/", "target": {"tagName": "DIV", "isContentEditable": True}},
           {"key": "?", "target": {"tagName": "BODY"}}]
    assert js(SP, "args.map(isFindKey)", evs) == [True, False, False, False, False]


KEYS = ("(() => { const flat = (n) => (typeof n === 'string' ? n : ((n.p && n.p.text) || '') + (n.c || []).map(flat).join('')); "
        "return walkAll(nodes['set-body']).filter((n) => /^frow/.test(n.p && n.p.class || '')).map((n) => flat(n.c[0].c.find((k) => k.p.class === 'key'))); })()")
GHEADS = "walkAll(nodes['set-nav']).filter((n) => n.p && /^gh\\b/.test(n.p.class || '')).map((n) => [n.p['aria-expanded'], n.p.class, n.c[n.c.length - 1].p.text])"


def _budget_data():
    repo = _repo_data()
    repo["sections"][0]["fields"].append({"key": ["defaults", "run_budget_usd"], "label": "Run budget (USD)", "kind": "number", "value": 25,
                                          "present": False, "source": "engine", "target": "project", "help": ""})
    repo["protected"] = ["version", "agents.<name> (all but session_budget_usd)"]
    user = {"path": "/u/c.yaml", "sha256": "b" * 64, "exists": True, "editable": True, "groups": [{"id": "runs", "title": "Runs"}],
            "sections": [{"id": "budgets", "group": "runs", "title": "Budgets", "note": "", "fields": [
                {"key": ["defaults", "run_budget_usd"], "label": "Run budget (USD)", "kind": "number", "value": 25, "present": False,
                 "source": "engine", "target": "user", "optional": True}]}]}
    return {"repo": repo, "user": user}


def test_a_search_lists_both_files_and_an_edit_counts_toward_its_own_file():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user;
      openSettings({scope: 'repo', section: 'ci', key: null, q: 'budget', show: null});
      const heads = walkAll(nodes['set-body']).filter((n) => n.p && n.p.class === 'resgrp').map((n) => n.p.text);
      const keys = KEYS_; const prot = texts(nodes['set-body']).filter((t) => t.startsWith('agents.<name>')).length;
      const marks = walkAll(nodes['set-body']).filter((n) => n.tag === 'mark').length > 0; const nav = GHEADS_;
      const ctl = userSettings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0]; ctl.value = '30'; ctl.on.input();
      [heads, keys, prot, marks, nav, nodes['set-count-you'].textContent, nodes['set-count-repo'].hidden, nodes['set-foot-other'].textContent]"""
             .replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), _budget_data())
    heads, keys, prot, marks, nav, you, repo_hidden, other = got
    assert heads == ["Your settings", "Repository · a", "Protected (read-only here)"]
    assert keys == ["defaults.run_budget_usd", "defaults.run_budget_usd"] and prot >= 1 and marks
    assert [n[0] for n in nav] == ["true", "false", "false"] and [n[2] for n in nav] == ["1", "0", "0"]
    assert "dim" in nav[1][1] and "dim" not in nav[0][1]  # groups with no match are collapsed and dimmed
    assert you == "1" and repo_hidden is True and other == "1 unsaved in Your settings ▸"


def test_the_set_filter_lists_what_the_file_states_in_every_group():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user;
      openSettings({scope: 'repo', section: 'run-defaults', key: null, q: null, show: 'set'});
      const c = settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0]; c.value = '7'; c.on.input();
      [KEYS_, GHEADS_.map((n) => n[2]), nodes['set-show-set'].textContent, nodes['set-show-set']['aria-pressed'],
       nodes['set-show-changed'].textContent, nodes['set-foot-other'].href]""".replace("KEYS_", KEYS).replace("GHEADS_", GHEADS), _budget_data())
    assert got[0] == ["defaults.a", "ci.poll_s"] and got[1] == ["1", "0", "1"]  # the counts are the fields the file states
    assert got[2:5] == ["Set in this pack", "true", "Unsaved (1)"]
    assert got[5] == "#/settings/you?show=changed"  # the other scope's link opens its Unsaved filter (§4.4)


def test_a_search_while_the_text_holds_edits_leaves_repository_rows_read_only():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user; settings.yamlDirty = true;
      openSettings({scope: 'repo', section: 'ci', key: null, q: 'budget', show: null});
      [settings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0].p.disabled,
       userSettings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0].p.disabled]""", _budget_data())
    assert got == [True, False]


def test_clearing_the_search_restores_the_address_and_the_remembered_groups():
    got = js(PAGE, """settings.data = args.repo; userSettings.data = args.user;
      openSettings({scope: 'repo', section: 'ci', key: null}); setSearch('budget'); const during = replaced[replaced.length - 1];
      setSearch('  '); [during, replaced[replaced.length - 1], GHEADS_.map((n) => n[0]), settingsPage.q]"""
             .replace("GHEADS_", GHEADS), _budget_data())
    assert got == ["#/settings/repo/ci?q=budget", "#/settings/repo/ci", ["false", "false", "true"], None]


def test_a_section_the_new_pack_lacks_falls_back_and_rewrites_the_address():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'agent-codex', key: null}); [settingsPage.section, replaced]""", _repo_data())
    assert got == ["run-defaults", ["#/settings/repo/run-defaults"]]


def test_a_clicked_group_heading_keeps_the_cursor_and_names_its_list():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'run-defaults', key: null});
      const head = () => walkAll(nodes['set-nav']).find((n) => n.p && n.p.class === 'gh' && n.p['data-g'] === 'github');
      head().p.onclick();
      const now = head(); const list = walkAll(nodes['set-nav']).find((n) => n.p && n.p.id === 'set-ng-repo-github');
      [now.focused, now.p['aria-expanded'], now.p['aria-controls'], !!list, list.hidden]""", _repo_data())
    assert got == [True, "true", "set-ng-repo-github", True, False]  # the redrawn heading is the focused node, its list opened


def test_a_section_in_the_route_scrolls_into_view_the_first_scrolls_to_the_top():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      const tops = []; window.scrollTo = (x, y) => tops.push([x, y]);
      openSettings({scope: 'repo', section: 'recovery', key: null});
      const recovery = walkAll(nodes['set-body']).filter((n) => n.p && /^set-sec-/.test(n.p.id || '')).map((n) => [n.p.id, n.scrolled]);
      const afterSecond = tops.length;
      openSettings({scope: 'repo', section: 'run-defaults', key: null});
      renderSettingsPage(); [recovery, afterSecond, tops]""", _repo_data())
    assert got == [[["set-sec-repo-run-defaults", False], ["set-sec-repo-recovery", True]], 0, [[0, 0]]]  # a redraw adds no scroll


def test_a_route_opened_before_the_data_loads_scrolls_on_the_first_drawing_with_data():
    got = js(PAGE, """userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      const tops = []; window.scrollTo = (x, y) => tops.push([x, y]);
      settings.data = null; openSettings({scope: 'repo', section: 'recovery', key: null});
      settings.data = args; renderSettingsPage();
      const scrolled = () => walkAll(nodes['set-body']).filter((n) => n.p && /^set-sec-/.test(n.p.id || '')).map((n) => [n.p.id, !!n.scrolled]);
      const first = scrolled(); renderSettingsPage(); [first, scrolled(), tops]""", _repo_data())
    assert got == [[["set-sec-repo-run-defaults", False], ["set-sec-repo-recovery", True]],
                   [["set-sec-repo-run-defaults", False], ["set-sec-repo-recovery", False]], []]  # spent once, a redraw adds none


def test_the_footer_shows_a_scopes_problem_in_red():
    got = js(PAGE, """settings.data = args; settings.failed = 'the repository did not answer';
      userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b', path: '/u/c.yaml', error: 'bad yaml'};
      openSettings({scope: 'you', section: null, key: null});
      const you = [nodes['set-foot-status'].textContent, nodes['set-foot-status'].classList['st-bad']];
      userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b', path: '/u/c.yaml'};
      renderSettingsPage(); const clean = [nodes['set-foot-status'].textContent, nodes['set-foot-status'].classList['st-bad']];
      openSettings({scope: 'repo', section: null, key: null});
      [you, clean, nodes['set-foot-status'].textContent, nodes['set-foot-status'].classList['st-bad']]""", _repo_data())
    assert got[0] == ["Your user config does not load: bad yaml · No unsaved changes · /u/c.yaml · sha256 b", True]
    assert got[1][1] is False and "does not load" not in got[1][0]
    assert got[2].startswith("the repository did not answer · ") and got[3] is True  # a failed load shows over the data it kept


def test_the_marks_of_a_section_and_the_pending_count():
    got = js(SP, """const sec = {fields: [{key: ['a', 'b'], present: true}, {key: ['a', 'c'], present: false}]};
      [sectionMarks(sec, new Map()), sectionMarks(sec, new Map([[JSON.stringify(['a', 'c']), {}]])), sectionMarks({}, new Map()),
       pendingOf(new Map([[1, 1], [2, 2]]), false), pendingOf(new Map(), true),
       sectionMarks(sec, new Map(), (f) => f.key[1] === 'c')]""", None)
    assert got == [{"set": 1, "total": 2, "dot": None}, {"set": 1, "total": 2, "dot": "pend"}, {"set": 0, "total": 0, "dot": None}, 2, 1,
                   {"set": 1, "total": 2, "dot": "bad"}]


BOUNDS = [  # (field definition, value): the page and _check_value must agree on accept or refuse
    ({"kind": "int", "min": 1}, 1), ({"kind": "int", "min": 1}, 0), ({"kind": "int", "min": 1}, 1.5), ({"kind": "int", "min": 1}, "x"),
    ({"kind": "int", "min": 0, "max": 1000000}, 1000000), ({"kind": "int", "min": 0, "max": 1000000}, 1000001),
    ({"kind": "number", "min": 0, "exclusive_min": True}, 0), ({"kind": "number", "min": 0, "exclusive_min": True}, 0.01),
    ({"kind": "number"}, "abc"), ({"kind": "text"}, ""), ({"kind": "text", "allow_empty": True}, ""), ({"kind": "text"}, "x" * 501),
    ({"kind": "map", "value_kind": "int", "min": 0}, {"a": -1}), ({"kind": "map", "value_kind": "number", "min": 0}, {"a": 0.5}),
    ({"kind": "enum", "options": ["a", "b"]}, "a"), ({"kind": "bool"}, True),
]


def test_the_page_and_the_server_agree_on_a_value_out_of_bounds():
    def check(f, v):
        return js([DOM_STUB, "settings.js"], "problemOf(args.f, args.v)", {"f": {"key": ["a"], "target": "project", **f}, "v": v})

    for fdef, value in BOUNDS:
        assert (check(fdef, value) is None) == (config_edit._check_value({"label": "X", **fdef}, value) is None), (fdef, value)
    assert check({"kind": "int", "min": 1}, 0) == "must be at least 1"
    assert check({"kind": "number", "min": 0, "exclusive_min": True}, 0) == "must be more than 0"
    assert check({"kind": "int", "max": 10}, 11) == "must be at most 10"
    assert check({"kind": "int"}, "1.5") == "must be a whole number"
    assert check({"kind": "map", "value_kind": "int", "min": 0}, {"a": -1}) == "each value must be at least 0"
    assert [check({"kind": "int"}, None), check({"kind": "int", "optional": True}, None),
            check({"kind": "int", "inherited_source": "engine"}, None), check({"kind": "int", "target": "user"}, None)] == \
        ["needs a value", None, None, None]


def test_an_issue_finds_the_field_it_names():
    secs = [{"fields": [{"key": ["ci", "poll_s"]}, {"key": ["agents", "claude", "models"]}]}]
    issues = [{"level": "error", "path": "ci.poll_s", "message": "a"}, {"level": "error", "path": "ci.poll_s", "message": "b"},
              {"level": "error", "path": "agents.claude.models.build", "message": "c"}, {"level": "error", "path": "agents.claude", "message": "d"},
              {"level": "warning", "path": "ci.poll_s", "message": "w"}, {"level": "error", "path": "", "message": "e"},
              {"level": "error", "path": "ci.poll", "message": "f"}]
    got = js([DOM_STUB, "settings.js"], "[...issueKeys(args.i, args.s)]", {"i": issues, "s": secs})
    assert got == [['["ci","poll_s"]', "a; b"], ['["agents","claude","models"]', "c"]]


def test_an_out_of_range_edit_is_marked_on_its_row_and_holds_review_back():
    data = _repo_data()
    data["sections"][0]["fields"][0].update({"label": "Step timeout", "min": 1})
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'run-defaults', key: null});
      const entry = settings.rows.get(keyId(['defaults', 'a'])); const ctl = entry.row.c[1].c[0];
      ctl.value = '0'; ctl.on.input();
      const bad = [entry.row.p.class, texts(entry.err), nodes['set-review'].disabled, nodes['set-foot-fix'].hidden,
                   nodes['set-foot-fix'].textContent, nodes['set-foot-fix'].href,
                   walkAll(nodes['set-nav']).some((n) => n.p && n.p.class === 'bad-dot')];
      ctl.value = '5'; ctl.on.input();
      [settings.rows.get(keyId(['defaults', 'a'])).row === entry.row, bad, entry.row.p.class, entry.err.hidden,
       nodes['set-review'].disabled, nodes['set-foot-fix'].hidden]""", data)
    assert got[0] is True  # typed twice, never rebuilt
    assert got[1] == ["frow changed invalid", ["must be at least 1"], True, False, "Fix 1 field first ▸",
                      "#/settings/repo/run-defaults?key=defaults.a", True]
    assert got[2:] == ["frow changed", True, False, True]


def test_a_review_issue_marks_its_row_until_the_field_is_edited():
    got = js_async(PAGE, """(async () => { settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      const e = settings.rows.get(keyId(['ci', 'e'])).row.c[1].c[0]; e.value = '3'; e.on.input();
      api = async () => ({changed: true, ok: false, diff: '', issues: [{level: 'error', path: 'ci.poll_s', message: 'must be a finite number, 0 or more'},
        {level: 'warning', path: 'ci.e', message: 'w'}, {level: 'error', path: 'gates', message: 'g'}]});
      await reviewSettings();
      const row = () => settings.rows.get(keyId(['ci', 'poll_s'])).row;
      const marked = [row().p.class, texts(row()).includes('must be a finite number, 0 or more'),
                      settings.rows.get(keyId(['ci', 'e'])).row.p.class, nodes['set-foot-fix'].textContent, nodes['set-review'].disabled, dialogs.length];
      const c = row().c[1].c[0]; c.value = '9'; c.on.input();
      return [marked, row().p.class, nodes['set-foot-fix'].hidden]; })()""", _repo_data())
    assert got == [["frow invalid", True, "frow changed", "Fix 1 field first ▸", False, 1], "frow changed", True]


def test_your_settings_review_keeps_its_own_issues():
    data = {"path": "/u/c.yaml", "sha256": "b", "editable": True, "groups": [{"id": "runs", "title": "Runs"}],
            "sections": [{"id": "budgets", "group": "runs", "title": "Budgets", "note": "", "fields": [
                {"key": ["defaults", "run_budget_usd"], "label": "Run budget", "kind": "number", "value": None, "present": False,
                 "source": "user", "target": "user", "optional": True, "help": ""}]}]}
    got = js_async(PAGE, """(async () => { userSettings.data = args;
      openSettings({scope: 'you', section: 'budgets', key: null});
      const c = userSettings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0]; c.value = '3'; c.on.input();
      api = async () => ({changed: true, ok: false, diff: '', issues: [{level: 'error', path: 'defaults.run_budget_usd', message: 'bad'}]});
      await reviewUserSettings();
      const entry = () => userSettings.rows.get(keyId(['defaults', 'run_budget_usd']));
      const shown = [entry().row.p.class, texts(entry().err), entry().err.hidden];
      const d = entry().row.c[1].c[0]; d.value = '4'; d.on.input();
      return [[...userSettings.issues], shown, entry().row.p.class, entry().err.hidden]; })()""", data)
    # the issue names a field that was edited (the value is in bounds, the server still refused it): its row says so
    assert got == [[], ["frow changed invalid", ["bad"], False], "frow changed", True]


def test_a_review_issue_on_an_edited_field_marks_its_row_until_it_is_edited_again():
    got = js_async(PAGE, """(async () => { settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      const e = () => settings.rows.get(keyId(['ci', 'e']));
      const c = e().row.c[1].c[0]; c.value = '3'; c.on.input();
      api = async () => ({changed: true, ok: false, diff: '', issues: [{level: 'error', path: 'ci.e', message: 'refused'}]});
      await reviewSettings();
      const marked = [e().row.p.class, texts(e().err), e().err.hidden, nodes['set-foot-fix'].textContent,
                      walkAll(nodes['set-nav']).some((n) => n.p && n.p.class === 'bad-dot')];
      const d = e().row.c[1].c[0]; d.value = '4'; d.on.input();
      return [marked, e().row.p.class, e().err.hidden, nodes['set-foot-fix'].hidden]; })()""", _repo_data())
    assert got == [["frow changed invalid", ["refused"], False, "Fix 1 field first ▸", True], "frow changed", True, True]


def test_the_footer_names_the_file_and_the_other_scope():
    line = "footLine(args)"
    assert js(SP, line, {"pending": 0, "text": False, "file": "/r/c.yaml", "sha": "a" * 64, "problem": None}) == \
        "No unsaved changes · /r/c.yaml · sha256 aaaaaaaaaaaa"
    assert js(SP, line, {"pending": 3, "text": False, "file": "/r/c.yaml", "sha": "a" * 64, "problem": None}) == \
        "3 unsaved changes → /r/c.yaml"
    assert js(SP, line, {"pending": 1, "text": True, "file": "/r/c.yaml", "sha": "a" * 64, "problem": None}) == \
        "Unsaved edits in the text → /r/c.yaml"
    assert js(SP, line, {"pending": 0, "text": False, "file": "/u/c.yaml", "sha": None, "problem": "it is a symlink"}) == \
        "it is a symlink · No unsaved changes · /u/c.yaml · the file does not exist yet"
    assert js(SP, "[otherLine('repo', 1), otherLine('you', 2), otherLine('repo', 0)]", None) == \
        ["1 unsaved in Your settings ▸", "2 unsaved in the repository ▸", None]


# ---- two-level Settings: Your settings, the save badges and the empty start (W4)
USER_UI = [DOM_STUB, "repos.js", "folder_picker.js", "settings.js", "user_settings.js", "ghe_settings.js"]
ROW_UI = [VIEWS_STUB, DOM_STUB, "run.js", "repos.js", "folder_picker.js", "settings.js", "user_settings.js", "ghe_settings.js"]
FORM_STUB = str(Path(__file__).parent / "fixtures" / "js" / "_form_stub.js")
USER_FORM = [FORM_STUB, "repos.js", "folder_picker.js", "settings.js", "user_settings.js", "ghe_settings.js"]
FP = [SETTINGS_STUB, "folder_picker.js"]
# An element that keeps its listeners, so a test can type into a field and read the edit it makes.
REC_EL = ("el = (tag, p, ...c) => { const n = {tag, p: p || {}, c: c.flat().filter((x) => x), on: {}, classList: {toggle() {}},"
          " addEventListener(t, f) { n.on[t] = f; }, replaceChildren(...k) { n.c = k.flat().filter((x) => x); }, replaceWith() {}};"
          " return n; }; globalThis.Node = Object;"
          "var updated = 0; var scope = {edits: new Map(), rows: new Map(), update: () => { updated++; }};")


def test_a_lines_field_sends_one_entry_per_line():
    assert js([DOM_STUB, "settings.js"], "linesValue(args)", " ~/a \n\n/b\n") == ["~/a", "/b"]
    assert js([DOM_STUB, "settings.js"], "linesValue(args)", "") == []


def test_an_empty_workspace_starts_on_settings():
    got = js(USER_UI, "[emptyStart({repos: []}), emptyStart({repos: [{id: 'a'}]}), emptyStart(null), emptyStart({})]", None)
    assert got == [True, False, False, False]


def test_a_user_save_says_what_needs_a_restart():
    port = js(USER_UI, "userSaveNote({restart: ['dashboard.port'], rescanned: false})", None)
    assert "dashboard.port" in port and "restart" in port
    assert "scanned" in js(USER_UI, "userSaveNote({restart: [], rescanned: true})", None)
    assert js(USER_UI, "userSaveNote({restart: [], rescanned: false})", None) == "Saved to your user config"


def test_unsaved_user_edits_never_hold_up_a_repository_switch():
    got = js(USER_UI, """ui = {repos: null, repo: 'a'}; userSettings.edits.set('k', {key: ['dashboard', 'port'], value: 1});
      confirm = () => { throw new Error('asked'); }; [settingsMayLeave(), userSettings.edits.size, settings.edits.size]""", None)
    assert got == [True, 1, 0]


def test_a_lines_field_is_a_textarea_that_sends_its_lines_to_its_own_scope():
    field = {"key": ["notes", "lines"], "label": "Notes", "kind": "list", "lines": True, "value": ["~/a"], "present": True,
             "source": "user", "optional": True, "target": "user"}
    got = js(USER_UI, REC_EL + """const row = fieldRow(args, scope); const box = row.c[1].c[0];
      box.value = " ~/a \\n\\n/b\\n"; box.on.input(); const sent = [...scope.edits.values()];
      box.value = "~/a"; box.on.input(); const back = scope.edits.size;
      box.value = ""; box.on.input();
      [box.tag, box.p.class, box.p.id, sent, back, [...scope.edits.values()], settings.edits.size, updated]""", field)
    assert got[:3] == ["textarea", "lines", "ucfg-notes-lines"]
    assert got[3] == [{"key": ["notes", "lines"], "value": ["~/a", "/b"]}]
    assert got[4] == 0  # back to the value it had: no edit
    assert got[5] == [{"key": ["notes", "lines"], "value": None}]  # cleared: your value is deleted
    assert got[6:] == [0, 3]  # the repository form's edits are untouched


def test_a_cleared_user_field_the_file_does_not_set_is_not_sent():
    field = {"key": ["notes", "lines"], "label": "Notes", "kind": "list", "lines": True, "value": [], "present": False,
             "source": "engine", "optional": True, "target": "user"}
    got = js(USER_UI, REC_EL + """const box = fieldRow(args, scope).c[1].c[0];
      box.value = "\\n  \\n"; box.on.input(); const blank = scope.edits.size;
      const port = fieldRow({key: ['dashboard', 'port'], label: 'Port', kind: 'int', value: 8765, present: false, source: 'engine',
                             optional: true, target: 'user'}, scope).c[1].c[0];
      port.value = ""; port.on.input(); [blank, scope.edits.size, updated]""", field)
    assert got == [0, 0, 2]


def test_layer_of_gives_the_chip_table():
    cases = [  # field -> [chip, text, action, actionText]
        ({"present": True, "inherited": 45, "inherited_source": "engine", "value": 45}, ["same", "this pack = default", "remove", "Remove the line"]),
        ({"present": True, "inherited": {"a": 1, "b": 2}, "inherited_source": "engine", "value": {"b": 2, "a": 1}}, ["same", "this pack = default", "remove", "Remove the line"]),
        ({"present": True, "inherited": 30, "inherited_source": "starter:python-uv", "value": 90}, ["pack", "this pack", "default", "Use default (30)"]),
        ({"present": True, "inherited": False, "inherited_source": "engine", "value": True}, ["pack", "this pack", "default", "Use default (off)"]),
        ({"present": True, "value": "x"}, ["pack", "this pack", None, None]),
        ({"present": False, "source": "engine", "value": 3}, ["layer", "engine default", None, None]),
        ({"present": False, "source": "starter:python-uv", "value": 3}, ["layer", "starter python-uv", None, None]),
        ({"present": False, "source": "project", "value": None}, ["builtin", "built-in default", None, None]),
        ({"present": False, "source": "user", "value": 2, "readonly": "set in your user config (/u), which overrides the pack"}, ["user", "your config", None, None]),
        ({"present": True, "inherited": 1, "inherited_source": "engine", "source": "project", "value": "@a.b", "readonly": "a reference"}, ["note", "read only", None, None]),
        ({"target": "user", "present": True, "value": 5}, ["mine", "set by you", "clear", "Clear mine"]),
        ({"target": "user", "present": True, "value": 5, "readonly": "locked"}, ["mine", "set by you", None, None]),
        ({"target": "user", "present": False, "value": 25}, ["unset", "not set", None, None]),
    ]
    for field, want in cases:
        got = js([DOM_STUB, "settings.js"], "(({chip, text, action, actionText}) => [chip, text, action, actionText || null])(layerOf(args))", field)
        assert got == want, field


def test_values_read_as_people_write_them():
    got = js([DOM_STUB, "settings.js"], "args.map(shown)", [None, [], ["a", "b"], {"build": "opus", "plan": "x"}, True, False, 0, "s"])
    assert got == ["not set", "none", "a, b", "build: opus, plan: x", "on", "off", "0", "s"]
    assert js([DOM_STUB, "settings.js"], "[sameValue({a: [1, {b: 2, c: 3}]}, {a: [1, {c: 3, b: 2}]}), sameValue(undefined, null), sameValue([1, 2], [2, 1])]", None) == [True, True, False]


def test_a_user_field_your_file_does_not_set_edits_against_nothing():
    field = {"key": ["dashboard", "port"], "label": "Port", "kind": "int", "value": 8765, "present": False, "source": "engine",
             "optional": True, "target": "user"}
    got = js(USER_UI, REC_EL + """const ctl = fieldRow(args, scope).c[1].c[0];
      const ph = ctl.p.placeholder, shownValue = String(ctl.p.value);
      ctl.value = "8765"; ctl.on.input(); const sent = [...scope.edits.values()];
      ctl.value = ""; ctl.on.input(); [ph, shownValue, sent, scope.edits.size]""", field)
    assert got == ["not set · repos use 8765", "", [{"key": ["dashboard", "port"], "value": 8765}], 0]
    flag = {**field, "key": ["workspace", "graph"], "kind": "bool", "value": False}
    sel = js(USER_UI, REC_EL + "const s = fieldRow(args, scope).c[1].c[0]; [s.tag, s.c.map((o) => [o.p.value, o.p.text])]", flag)
    assert sel == ["select", [["", "not set · repos use off"], ["true", "on"], ["false", "off"]]]


def test_use_default_removes_the_line_and_undo_brings_it_back():
    field = {"key": ["defaults", "gate_timeout_min"], "label": "Gate timeout", "kind": "int", "value": 90, "present": True,
             "source": "project", "inherited": 30, "inherited_source": "engine", "target": "project", "help": "h"}
    got = js(USER_UI, REC_EL + """const row = fieldRow(args, scope); const side = scope.rows.get(keyId(args.key)).side;
      const before = side.c.map((n) => n.p.text); side.c[1].p.onclick();
      const after = scope.rows.get(keyId(args.key)); const sent = [...scope.edits.values()];
      const notes = after.side.c.map((n) => n.p.text); const ph = after.row.c[1].c[0].p.placeholder;
      after.side.c[2].p.onclick(); [before, sent, notes, ph, scope.edits.size, row.p.class]""", field)
    assert got[0] == ["this pack", "Use default (30)"]
    assert got[1] == [{"key": ["defaults", "gate_timeout_min"], "value": None}]
    assert got[2] == ["this pack", "line removed: uses 30", "↺ Undo"] and got[3] == "line removed · uses 30"
    assert got[4] == 0 and got[5] == "frow"


def test_an_overridden_pack_field_links_to_its_your_settings_field():
    ro = "set in your user config (/home/u/.config/agentflow/config.yaml), which overrides the pack"
    field = {"key": ["hitl", "remind_after_h"], "label": "Remind after", "kind": "int", "value": 2, "present": True, "source": "user",
             "target": "project", "readonly": ro, "hint": "change it under Your settings", "pack_value": 4}
    user = {"sections": [{"id": "budgets", "fields": [{"key": ["defaults", "run_budget_usd"]}]},
                         {"id": "reminders", "fields": [{"key": ["hitl", "remind_after_h"]}]}]}
    got = js(ROW_UI, REC_EL + """ui = {repo: null}; userSettings.data = args.user; const row = fieldRow(args.field, scope);
      const over = row.c[3]; const all = []; const walk = (n) => { if (n && n.p && n.p.text !== undefined) all.push(n.p.text);
      ((n && n.c) || []).forEach((k) => typeof k === "string" ? all.push(k) : walk(k)); }; walk(over);
      [all.join(""), over.c.find((n) => n.tag === "a").p.href, row.c[1].c[0].p.disabled]""", {"field": field, "user": user})
    assert got[0] == "Your user config sets 2 over this pack's 4. Change it in Your settings ▸"
    assert got[1] == "#/settings/you/reminders?key=hitl.remind_after_h" and got[2] is True


def test_a_user_config_that_cannot_be_edited_renders_every_field_disabled():
    data = {"path": "/u/config.yaml", "sha256": "0" * 64, "exists": True, "editable": False, "error": "it is a symlink; fix it by hand",
            "rescans": True, "groups": [{"id": "workspace", "title": "Workspace"}],
            "sections": [{"id": "workspace", "group": "workspace", "title": "Workspace", "note": "n", "fields": [
                {"key": ["workspace", "roots"], "label": "Roots", "kind": "list", "lines": True, "value": [], "present": False,
                 "source": "engine", "optional": True, "target": "user"},
                {"key": ["dashboard", "port"], "label": "Port", "kind": "int", "value": 8765, "present": False,
                 "source": "engine", "optional": True, "target": "user"}]}]}
    got = js(PAGE, """userSettings.data = args; openSettings({scope: 'you', section: null, key: null});
      const rows = walkAll(nodes['set-body']).filter((n) => /^frow/.test(n.p && n.p.class || ''));
      const controls = (row) => walkAll(row.c[1]).filter((n) => ['input', 'textarea', 'select', 'button'].includes(n.tag));
      [rows.map((row) => controls(row).length > 0 && controls(row).every((i) => i.p.disabled === true)),
       nodes['set-foot-status'].textContent, nodes['set-review'].disabled, nodes['user-path'].textContent]""",
             data)
    assert got[0] == [True, True]
    assert "it is a symlink; fix it by hand" in got[1]
    assert got[2] is True and got[3] == "/u/config.yaml"


def test_hidden_user_fields_are_not_drawn():
    base = {"optional": True, "target": "user", "present": False, "source": "engine"}
    data = {"path": "/u/config.yaml", "sha256": "0" * 64, "exists": True, "editable": True, "rescans": True,
            "groups": [{"id": "workspace", "title": "Workspace"}],
            "sections": [{"id": "integrations", "group": "workspace", "title": "Integrations", "note": "n", "fields": [
                {"key": ["github", "enabled"], "label": "GitHub", "kind": "bool", "value": True, **base},
                {"key": ["github_enterprise", "enabled"], "label": "GitHub Enterprise", "kind": "bool", "value": False,
                 "hidden": True, **base},
                {"key": ["github_enterprise", "connections"], "label": "GitHub Enterprise connections",
                 "kind": "records", "fields": ["hostname", "organization", "token", "git_auth"], "max": 32,
                 "value": [], "hidden": True, **base}]}]}
    got = js(PAGE, """userSettings.data = args; openSettings({scope: 'you', section: null, key: null});
      const rows = walkAll(nodes['set-body']).filter((n) => /^frow/.test(n.p && n.p.class || ''));
      const ids = walkAll(nodes['set-body']).map((n) => n.p && n.p.id).filter((id) => /^ucfg-/.test(id || ''));
      [rows.length, ids.some((id) => /github_enterprise|github-enterprise/.test(id)), ids.some((id) => /ucfg-github-enabled/.test(id))]""",
             data)
    assert got == [1, False, True]
    found = js(PAGE, """userSettings.data = args; openSettings({scope: 'you', section: null, key: null, q: 'enterprise', show: null});
      const body = walkAll(nodes['set-body']);
      [body.filter((n) => /^frow/.test(n.p && n.p.class || '')).length,
       body.filter((n) => /\\bsec\\b/.test(n.p && n.p.class || '')).length,
       body.filter((n) => /\\bempty\\b/.test(n.p && n.p.class || '')).length > 0]""", data)
    assert found == [0, 0, True]  # no row, no Integrations section header, and the "no match" answer
    nav = js(PAGE, """userSettings.data = args; openSettings({scope: 'you', section: null, key: null});
      walkAll(nodes['set-nav']).filter((n) => /\\bn\\b/.test(n.p && n.p.class || '')).map((n) => n.p.text)""", data)
    assert nav == ["0/1", "0/1"]  # the group and its Integrations link count only the field the page draws


def test_only_the_workspace_folders_section_carries_the_restart_note():
    roots = {"key": ["workspace", "roots"], "label": "Roots", "kind": "list", "lines": True, "value": [], "present": False,
             "source": "engine", "optional": True, "target": "user"}
    cap = {"key": ["workspace", "max_active_runs"], "label": "Cap", "kind": "int", "min": 1, "max": 64, "value": None,
           "present": False, "source": "engine", "optional": True, "target": "user"}
    got = js(SP, "[sectionNote(args.a, false), sectionNote(args.b, false), sectionNote(args.a, true)]",
             {"a": {"note": "n1", "fields": [roots]}, "b": {"note": "n2", "fields": [cap]}})
    assert "only after a restart" in got[0] and got[0].startswith("n1")
    assert got[1] == "n2" and got[2] == "n1"  # a dashboard that rescans takes the change at once


def test_a_user_save_reloads_the_form_and_the_repositories_and_wakes_an_empty_page():
    got = js_async(PAGE, """var asked = [], calls = [], ok = null;
      ui = {repos: {repos: []}, multi: false, repo: null, workflow: {x: 1}, view: 'board'};
      diffNode = () => null; dialog = (title, body, onOk) => { ok = onOk; };
      renderSettingsPage = () => calls.push('render');
      loadRepos = async () => { calls.push('repos'); ui.repos = {repos: [{id: 'a', state: 'live'}]}; };
      loadInfo = () => calls.push('info'); boardRefresh = () => calls.push('board');
      api = async (path, body, repo) => { asked.push([path, repo === null]);
        if (path.endsWith('/preview')) return {changed: true, ok: true, diff: '', issues: []};
        if (path.endsWith('/save')) return {ok: true, sha256: 'b', restart: [], rescanned: true};
        return {sha256: 'b', editable: true, sections: []}; };
      (async () => {
        userSettings.data = {sha256: 'a', editable: true, sections: []};
        userSettings.edits.set('k', {key: ['workspace', 'roots'], value: ['~/code']});
        await reviewUserSettings(); const done = await ok();
        return [done, asked, toasts, calls, ui.workflow, userSettings.edits.size]; })()""", None)
    done, asked, toasts, calls, workflow, edits = got
    assert done is True and workflow is None and edits == 0
    assert asked == [["/api/user-config/preview", True], ["/api/user-config/save", True], ["/api/user-config", True]]
    assert toasts == ["Saved to your user config; the workspace was scanned again"]
    # none to some: the form loads, the list is read again, the page is drawn again (the folder prompt goes), then it wakes up
    # (the first render is the preview's: the rows show what it refused)
    assert calls == ["render", "render", "repos", "render", "info", "board"]


def test_an_empty_start_asks_for_a_folder_and_disables_the_repository_scope():
    data = {"path": "/u/config.yaml", "sha256": "0" * 64, "exists": False, "editable": True, "error": None, "rescans": True,
            "sections": [{"title": "Workspace", "note": "n", "fields": [
                {"key": ["workspace", "roots"], "label": "Roots", "kind": "list", "lines": True, "value": [], "present": False,
                 "source": "engine", "optional": True, "target": "user"}]}]}
    got = js(PAGE, """var calls = []; api = async (path) => { calls.push(path); return {}; };
      ui = {repos: {repos: []}, multi: false, repo: null, view: 'settings'}; userSettings.focusRoots = true;
      userSettings.data = args; openSettings({scope: 'repo', section: null, key: null}); showRepoSettings();
      const empty = [nodes['user-prompt'].hidden, !!nodes['ucfg-workspace-roots'].focused, userSettings.focusRoots,
                     nodes['set-scope-repo'].disabled, nodes['set-scope-repo'].title, nodes['set-repo-name'].textContent, calls.length];
      ui.repos = {repos: [{id: 'billing-1a2b', name: 'billing', state: 'live'}]}; ui.repo = 'billing-1a2b';
      openSettings({scope: 'repo', section: null, key: null});
      [empty, [nodes['user-prompt'].hidden, nodes['set-scope-repo'].disabled, nodes['set-repo-name'].textContent]]""", data)
    # no repository: the prompt, the cursor in the roots, the repository scope off, and no /api/config asked
    assert got[0] == [False, True, False, True, "no repository yet", "Repository", 0]
    assert got[1] == [True, False, "Repository · billing"]


def test_the_folder_prompt_goes_once_a_save_lists_a_repository():
    got = js_async(PAGE, """var ok = null;
      ui = {repos: {repos: []}, multi: false, repo: null, workflow: null, view: 'settings'};
      toast = () => {}; diffNode = () => null; dialog = (title, body, onOk) => { ok = onOk; };
      loadRepos = async () => { ui.repos = {repos: [{id: 'a', name: 'a', state: 'live'}]}; };
      loadInfo = () => {}; boardRefresh = () => {};
      api = async (path) => path.endsWith('/preview') ? {changed: true, ok: true, diff: '', issues: []}
        : path.endsWith('/save') ? {ok: true, sha256: 'b', restart: [], rescanned: true}
        : {sha256: 'b', exists: true, editable: true, error: null, rescans: true, sections: []};
      (async () => {
        userSettings.data = {sha256: 'a', exists: false, editable: true, error: null, rescans: true, sections: []};
        openSettings({scope: 'you', section: null, key: null}); const before = nodes['user-prompt'].hidden;
        userSettings.edits.set('k', {key: ['workspace', 'roots'], value: ['~/code']});
        await reviewUserSettings(); await ok();
        return [before, nodes['user-prompt'].hidden]; })()""", None)
    assert got == [False, True]  # asked for a folder; gone once the save listed its repository


# ---- the workspace's path lists, the typed input, the default select and the Review's repository lines (SU4)
def test_a_path_lists_statuses_read_each_answer():
    cases = [  # [picker, entry, answer, depth] -> [text, bad]
        (["roots", "~/code", {"found": 3, "repo": False, "pack": False}, 3], ["finds 3 repositories (3 levels)", False]),
        (["roots", "~/code", {"found": 1, "repo": False, "pack": False}, 1], ["finds 1 repository (1 level)", False]),
        (["roots", "~/code", {"found": None, "repo": False, "pack": False}, 3], ["not counted: too many folders", False]),
        (["roots", "~/code/a", {"found": None, "repo": True, "pack": True}, 3],
         ["a repository, not a folder of them: add it under Single repositories", True]),
        (["roots", "~/gone", "missing", 3], ["not a folder on this machine", True]),
        (["roots", "/Volumes/x", None, 3], ["an absolute path: not checked", False]),
        (["repos", "~/code/a", {"found": None, "repo": True, "pack": True}, 3], ["repository · agentflow pack", False]),
        (["repos", "~/code/b", {"found": None, "repo": True, "pack": False}, 3], ["repository", False]),
        (["repos", "~/code/c", {"found": 1, "repo": False, "pack": False}, 3], ["not a repository (no .git)", True]),
        (["exclude", "node_modules", None, 3], ["a folder name: left out wherever it appears", False]),
        (["exclude", "~/gone", "missing", 3], ["not a folder on this machine", False]),
        (["roots", "~/code", "failed", 3], ["could not be checked", False]),
        (["roots", "~/code", None, 3], ["checking…", False]),
    ]
    for (picker, entry, answer, depth), want in cases:
        got = js(FP, "(({text, bad}) => [text, bad])(entryStatus(...args))", [picker, entry, answer, depth])
        assert got == want, (picker, entry, answer)


def test_the_typed_input_takes_a_path_and_a_bare_name_only_for_exclude():
    def t(*a):
        return js(FP, "typedEntry(...args)", list(a))
    assert t("roots", " ~/code/ ", []) == {"value": "~/code", "error": None}
    assert t("roots", "/Volumes/x", []) == {"value": "/Volumes/x", "error": None}
    assert t("roots", "code", [])["error"] == "an absolute path, or one that starts with ~/"
    assert t("roots", "~root/x", [])["error"] == "an absolute path, or one that starts with ~/"
    assert t("exclude", "node_modules", []) == {"value": "node_modules", "error": None}
    assert t("roots", "~/code", ["~/code/"])["error"] == "already in the list"
    assert t("repos", "  ", [])["error"] == "type a path"
    assert t("roots", "~/code", ["~/other"]) == {"value": "~/code", "error": None}


def test_a_path_entry_is_told_apart_and_trimmed():
    got = js(FP, "args.map((e) => [entryKind(e), trimPath(e)])", ["~", "~/", "~/code//", "/", "/a/b/", "node_modules", "~root/x"])
    assert got == [["home", "~"], ["home", "~"], ["home", "~/code"], ["absolute", "/"], ["absolute", "/a/b"],
                   ["name", "node_modules"], ["name", "~root/x"]]


def test_the_folder_query_drops_a_trailing_slash_and_names_the_edited_depth():
    got = js(FP, "[folderQuery('~/my code/', true, 2), folderQuery('~', false, null)]", None)
    assert got == ["/api/user-config/folders?path=~%2Fmy%20code&stat=1&depth=2", "/api/user-config/folders?path=~"]
    depth = js(USER_UI, """const edit = (v) => ({edits: new Map([['k', {key: ['workspace', 'depth'], value: v}]])});
      [pickerDepth(edit(2)), pickerDepth(edit(null)), pickerDepth({edits: new Map()}),
       pickerDepth({edits: new Map([['o', {key: ['workspace', 'roots'], value: ['~/x']}]])})]""", None)
    assert depth == [2, None, None, None]


def test_the_default_select_keeps_a_value_no_longer_in_the_workspace():
    repos = [{"name": "a", "path": "~/c/a", "saved": True}, {"name": "b", "path": "~/c/b", "saved": False}]
    got = js(FP, "defaultOptions(args.repos, args.saved, args.current)",
             {"repos": repos, "saved": "/Users/x/c/a", "current": "/Users/x/c/a"})
    assert got == [{"value": "", "text": "the one you start it in"}, {"value": "/Users/x/c/a", "text": "a · ~/c/a"},
                   {"value": "~/c/b", "text": "b · ~/c/b"}]
    gone = js(FP, "defaultOptions(args.repos, args.saved, args.current)",
              {"repos": [{**r, "saved": False} for r in repos], "saved": None, "current": "~/old"})
    assert gone[-1] == {"value": "~/old", "text": "~/old (not in the workspace)"} and len(gone) == 4
    assert len(js(FP, "defaultOptions([], null, null)", None)) == 1


def test_the_review_lists_the_repositories_a_save_adds_and_drops():
    assert js(FP, "repoChanges(args)", {"repos_added": ["~/c/a"], "repos_dropped": []}) == \
        [{"title": "Repositories this adds", "paths": ["~/c/a"]}]
    assert js(FP, "repoChanges(args)", {"repos_added": ["~/c/a"], "repos_dropped": ["~/c/b", "~/c/c"]}) == \
        [{"title": "Repositories this adds", "paths": ["~/c/a"]}, {"title": "Repositories this drops", "paths": ["~/c/b", "~/c/c"]}]
    assert js(FP, "repoChanges(args)", {}) == []
    assert js(FP, "repoChanges(null)", None) == []


def test_a_path_list_adds_removes_and_checks_its_entries():
    field = {"key": ["workspace", "roots"], "label": "Roots", "kind": "list", "lines": True, "value": ["~/code", "/Volumes/x"],
             "present": True, "source": "user", "optional": True, "target": "user"}
    got = js_async(USER_UI, REC_EL + """var asked = [];
      api = async (path) => { asked.push(path); return {found: 3, repo: false, pack: false}; };
      const walk = (n) => [n].concat(((n && n.c) || []).flatMap((k) => (typeof k === 'string' ? [] : walk(k))));
      const row = () => scope.rows.get(keyId(args.key)).row;
      const find = (id) => walk(row()).find((n) => n.p && n.p.id === id);
      const btn = (text) => walk(row()).find((n) => n.tag === 'button' && n.p.text === text);
      const statuses = () => walk(row()).filter((n) => /pstat/.test(n.p.class || '')).map((n) => n.textContent);
      const edit = () => [...scope.edits.values()].map((e) => e.value);
      (async () => {
        scope.rows.clear(); fieldRow(args, scope);
        const choose = find('ucfg-workspace-roots');
        await Promise.all([...folderStats.values()]);
        const settled = statuses(); const once = asked.slice();
        const typed = find('ucfg-workspace-roots-typed'); typed.value = ' ~/w '; btn('Add').p.onclick();
        const added = edit();
        walk(row()).filter((n) => n.tag === 'button' && n.p.text === '×')[0].p.onclick();
        const removed = edit();
        walk(row()).filter((n) => n.tag === 'button' && n.p.text === '×').forEach((b) => b.p.onclick());
        walk(row()).filter((n) => n.tag === 'button' && n.p.text === '×').forEach((b) => b.p.onclick());
        return [choose.tag, choose.p.text, settled, once, added, removed, edit()]; })()""", field)
    assert got[:2] == ["button", "Choose a folder…"]
    assert got[2] == ["finds 3 repositories (3 levels)", "an absolute path: not checked"]
    assert got[3] == ["/api/user-config/folders?path=~%2Fcode&stat=1"]
    assert got[4] == [["~/code", "/Volumes/x", "~/w"]]
    assert got[5] == [["/Volumes/x", "~/w"]]
    assert got[6] == [None]  # every entry removed: the field is optional, so your value is deleted


def test_a_path_list_refuses_a_bad_typed_entry_and_says_why():
    field = {"key": ["workspace", "exclude"], "label": "Exclude", "kind": "list", "lines": True, "value": ["node_modules"],
             "present": True, "source": "user", "optional": True, "target": "user"}
    got = js_async(USER_UI, REC_EL + """api = async () => ({found: null, repo: false, pack: false});
      const walk = (n) => [n].concat(((n && n.c) || []).flatMap((k) => (typeof k === 'string' ? [] : walk(k))));
      const row = () => scope.rows.get(keyId(args.key)).row;
      (async () => {
        fieldRow(args, scope);
        const typed = walk(row()).find((n) => n.p && n.p.id === 'ucfg-workspace-exclude-typed');
        typed.value = 'node_modules'; walk(row()).find((n) => n.p && /padd/.test(n.p.class || '')).p.onclick();
        const err = walk(row()).filter((n) => /st-bad/.test(n.p.class || '') && n.p.text).map((n) => n.p.text);
        return [err, scope.edits.size, walk(row()).filter((n) => /prow/.test(n.p.class || '')).length]; })()""", field)
    assert got == [["already in the list"], 0, 1]


def test_the_review_dialog_names_the_repositories_a_save_adds_and_drops():
    got = js_async(PAGE, """var shown = null; diffNode = () => null; dialog = (title, body) => { shown = body; };
      api = async () => ({changed: true, ok: true, diff: '', issues: [], repos_added: ['~/c/a'], repos_dropped: ['~/c/b']});
      (async () => {
        userSettings.data = {sha256: 'a', editable: true, sections: []};
        userSettings.edits.set('k', {key: ['workspace', 'roots'], value: ['~/c']});
        await reviewUserSettings();
        return texts({p: {}, c: shown.filter(Boolean)}); })()""", None)
    assert got == ["It loads, with every repository.", "Repositories this adds", "~/c/a", "Repositories this drops", "~/c/b"]


def test_a_default_field_is_a_select_of_the_workspace_repositories():
    field = {"key": ["workspace", "default"], "label": "Default repository", "kind": "text", "value": "/Users/x/c/a", "present": True,
             "source": "user", "optional": True, "target": "user"}
    repos = [{"id": "a", "name": "a", "path": "~/c/a", "saved": True}, {"id": "b", "name": "b", "path": "~/c/b", "saved": False}]
    got = js(USER_UI, REC_EL + """userSettings.data = {repos: args.repos};
      const sel = fieldRow(args.field, scope).c[1].c[0];
      const opts = sel.c.map((o) => [o.p.value, o.p.text]); const shownValue = sel.value;
      sel.value = ''; sel.on.change(); const cleared = [...scope.edits.values()];
      sel.value = '~/c/b'; sel.on.change(); const other = [...scope.edits.values()];
      sel.value = '/Users/x/c/a'; sel.on.change();
      [sel.tag, opts, shownValue, cleared, other, scope.edits.size]""", {"field": field, "repos": repos})
    assert got[0] == "select"
    assert got[1] == [["", "the one you start it in"], ["/Users/x/c/a", "a · ~/c/a"], ["~/c/b", "b · ~/c/b"]]
    assert got[2] == "/Users/x/c/a"
    assert got[3] == [{"key": ["workspace", "default"], "value": None}]
    assert got[4] == [{"key": ["workspace", "default"], "value": "~/c/b"}]
    assert got[5] == 0  # back to the saved value: no edit


def test_user_settings_clear_the_folder_answers_they_loaded():
    got = js_async(USER_UI, """api = async () => ({sha256: 'a', editable: true, sections: [], repos: []});
      globalThis.renderSettingsPage = () => {};
      (async () => {
        folderStats.set('k', Promise.resolve(1)); folderAnswers.set('k', {found: 1});
        await loadUserSettings();
        return [folderStats.size, folderAnswers.size]; })()""", None)
    assert got == [0, 0]


# ---- the folder browser dialog (SU4)
def test_the_primary_button_per_field():
    def p(*a):
        return js(FP, "(({text, value, disabled}) => [text, value, disabled])(primaryOf(...args))", list(a))
    here = {"path": "~/code", "found": 3, "repo": False}
    assert p("roots", here, None, []) == ["Add ~/code", "~/code", False]
    assert p("roots", here, {"path": "~/code/a", "repo": True}, [])[2] is True  # a repository belongs under Single repositories
    assert p("roots", here, None, ["~/code/"]) == ["Add ~/code", "~/code", True]  # already added
    assert p("repos", here, None, []) == ["Add a repository", None, True]  # needs a selection
    assert p("repos", here, {"path": "~/code/a", "repo": True}, []) == ["Add ~/code/a", "~/code/a", False]
    assert p("exclude", here, None, []) == ["Leave out ~/code", "~/code", False]
    assert p("exclude", {"path": "~", "found": 3, "repo": False}, None, [])[2] is True
    notes = [js(FP, "primaryOf(...args).note", list(a)) for a in (("roots", here, None, []), ("roots", {**here, "found": None}, None, []))]
    assert notes == ["finds 3 repositories", "not counted"]


def test_crumbs_parent_and_child_paths():
    assert js(FP, "crumbsOf('~/a/b')", None) == [{"name": "~", "path": "~"}, {"name": "a", "path": "~/a"}, {"name": "b", "path": "~/a/b"}]
    assert js(FP, "args.map(parentOf)", ["~/a/b", "~/a", "~"]) == ["~/a", "~", None]
    assert js(FP, "childOf('~', 'x')", None) == "~/x"


def test_the_browser_starts_at_the_parent_of_the_last_path_that_exists():
    found = {"found": 1, "repo": False, "pack": False}
    got = js(FP, "startOf(args.entries, new Map(Object.entries(args.answers)))",
             {"entries": ["~/p/a", "/abs", "~/q/b", "~/gone/c"], "answers": {"~/p/a": found, "~/q/b": found, "~/gone/c": "missing"}})
    assert got == "~/q"
    assert js(FP, "startOf(args, new Map())", ["~/p/a"]) == "~"


def test_row_marks_and_the_filter():
    marks = js(FP, "[rowMarks({repo: true, pack: true, inside: null}, false), rowMarks({repo: false, inside: 2}, false),"
                   " rowMarks({repo: false, inside: 1}, false), rowMarks({repo: false, inside: null}, false),"
                   " rowMarks({repo: false, inside: 1}, true)]", None)
    assert marks == [["repository", "agentflow pack"], ["2 repositories inside"], ["1 repository inside"], ["not counted"],
                     ["1 repository inside", "added"]]
    assert js(FP, "filterEntries(['Alpha', 'beta'], 'AL')", None) == ["Alpha"]


# The browser's page: a tree of folders the stub api answers, the dialog's `showModal`/`close` recorded.
BROWSER_UI = [SETTINGS_STUB, "settings.js", "folder_picker.js"]
BROWSER = """var asked = []; var closed = 0; var shown = 0; var edits = [];
  const tick = async () => { for (let i = 0; i < 10; i++) await null; };
  const tree = {'~': {path: '~', parent: null, found: null, entries: [{name: 'code', repo: false, pack: false, inside: 3},
                                                                        {name: 'a', repo: true, pack: true, inside: null}]},
                '~/code': {path: '~/code', parent: '~', found: 3, entries: [{name: 'x', repo: true, pack: false, inside: null}]}};
  $('folder-dlg').showModal = () => { shown++; }; $('folder-dlg').close = () => { closed++; };
  setEdit = (f, v) => { edits.push(v); }; refreshRow = () => {};
  ['folder-rows', 'folder-crumbs'].forEach((id) => { $(id).replaceChildren = (...k) => {  // as the page's DOM: no flattening of an Array
    if (k.some(Array.isArray)) throw new Error('replaceChildren was given an Array'); $(id).c = k; }; });
  const field = {key: ['workspace', 'roots'], label: 'Roots', value: [], present: false, optional: true, target: 'user'}; const scope = {edits: new Map()};
  const rows = () => texts({p: {}, c: $('folder-rows').c}); const crumbs = () => texts({p: {}, c: $('folder-crumbs').c}).join(' ');
  const row = (name) => $('folder-rows').c.find((r) => r.c[1].p.text === name);
"""


def test_the_browser_opens_a_folder_selects_a_repository_and_adds_the_folder():
    got = js_async(BROWSER_UI, BROWSER + """api = async (url) => { asked.push(url); const q = decodeURIComponent(url.split('path=')[1]); return tree[q]; };
      (async () => {
        openFolderBrowser(field, scope, 'roots'); await tick();
        const first = [asked.slice(), $('folder-title').textContent];
        row('code').p.onclick(); await tick();
        const second = [asked.slice(), crumbs(), $('folder-note').textContent, $('folder-add').textContent, rows()];
        row('x').p.onclick();
        const picked = [$('folder-add').disabled, $('folder-note').textContent];
        row('x').p.onclick();
        const dropped = [$('folder-add').disabled, $('folder-note').textContent];
        $('folder-add').onclick();
        return [shown, first, second, picked, dropped, edits, closed]; })()""", None)
    shown, first, second, picked, dropped, edits, closed = got
    assert shown == 1
    assert first == [["/api/user-config/folders?path=~"], "Choose a folder of repositories"]
    assert second[0][1] == "/api/user-config/folders?path=~%2Fcode"
    assert second[1:4] == ["~ / code", "finds 3 repositories", "Add ~/code"]
    assert second[4] == ["⎇", "x", "repository"]
    assert picked == [True, "a repository: add it under Single repositories"]
    assert dropped == [False, "finds 3 repositories"]
    assert edits == [["~/code"]] and closed == 1


def test_a_late_listing_never_replaces_the_folder_opened_after_it():
    got = js_async(BROWSER_UI, BROWSER + """tree['~'].entries = [{name: 'a', repo: false, pack: false, inside: 0}, {name: 'b', repo: false, pack: false, inside: 0}];
      tree['~/a'] = {path: '~/a', found: 0, entries: [{name: 'from-a', repo: false, pack: false, inside: 0}]};
      tree['~/b'] = {path: '~/b', found: 0, entries: [{name: 'from-b', repo: false, pack: false, inside: 0}]};
      const waiting = {};
      api = (url) => { const q = decodeURIComponent(url.split('path=')[1]);
        return q === '~/a' ? new Promise((r) => { waiting.a = () => r(tree[q]); }) : Promise.resolve(tree[q]); };
      (async () => {
        openFolderBrowser(field, scope, 'roots'); await tick();
        row('a').p.onclick(); row('b').p.onclick(); await tick();
        waiting.a(); await tick();
        return [rows().includes('from-b'), rows().includes('from-a'), crumbs()]; })()""", None)
    assert got == [True, False, "~ / b"]


def test_a_folder_that_cannot_be_listed_keeps_the_last_listing():
    got = js_async(BROWSER_UI, BROWSER + """api = async (url) => { const q = decodeURIComponent(url.split('path=')[1]);
        if (q !== '~') { const e = new Error('gone'); e.status = 404; throw e; } return tree[q]; };
      (async () => {
        openFolderBrowser(field, scope, 'roots'); await tick();
        const before = rows();
        row('code').p.onclick(); await tick();
        return [before, rows(), crumbs(), $('folder-note').textContent]; })()""", None)
    assert got[0] == got[1] and "code" in got[0]
    assert got[2:] == ["~", "no such folder"]


def test_reopening_the_browser_shows_nothing_of_the_last_opening_until_its_listing_arrives():
    got = js_async(BROWSER_UI, BROWSER + """const waiting = {};
      api = (url) => { const q = decodeURIComponent(url.split('path=')[1]);
        return waiting.hold ? new Promise((r) => { waiting.release = () => r(tree[q]); }) : Promise.resolve(tree[q]); };
      let value = [];
      valueOf = () => value; setEdit = (f, v) => { value = v; };
      (async () => {
        openFolderBrowser(field, scope, 'roots'); await tick();
        row('code').p.onclick(); await tick();
        $('folder-add').onclick();
        waiting.hold = true;
        openFolderBrowser(field, scope, 'roots'); await tick();
        const loading = [rows(), crumbs(), $('folder-add').disabled, $('folder-note').textContent];
        $('folder-add').onclick();
        const early = value.slice();
        waiting.release(); await tick();
        return [loading, early, rows(), $('folder-add').disabled]; })()""", None)
    loading, early, rows, disabled = got
    assert loading == [[], "~", True, "loading…"]  # not the old "~ / code" folder, its rows or its "Add ~/code"
    assert early == ["~/code"] and "code" in rows and disabled is False


def test_a_start_folder_that_is_gone_falls_back_to_home():
    got = js_async(BROWSER_UI, BROWSER + """let value = ['~/gone/x'];
      valueOf = () => value;
      api = async (url) => { const q = decodeURIComponent(url.split('path=')[1]);
        if (q !== '~') { const e = new Error('gone'); e.status = 404; throw e; } return tree[q]; };
      (async () => {
        openFolderBrowser(field, scope, 'roots'); await tick();
        return [rows(), crumbs(), $('folder-add').disabled, $('folder-note').textContent]; })()""", None)
    assert got[1] == "~" and "code" in got[0]
    assert got[2] is False and got[3] != "loading…"


# An element tree a map field can add rows to and remove them from, with the props (`onclick` among them) kept on `p`.
TREE_EL = ("el = (tag, p, ...c) => { const n = {tag, p: p || {}, value: (p || {}).value, children: [], on: {}, classList: {toggle() {}},"
           " addEventListener(t, f) { n.on[t] = f; }, append(x) { x.parent = n; n.children.push(x); },"
           " remove() { const s = n.parent.children; s.splice(s.indexOf(n), 1); },"
           " querySelectorAll() { return n.children.filter((x) => x.tag === 'input'); }};"
           " c.flat().filter((x) => x).forEach((x) => n.append(x)); return n; }; globalThis.Node = Object;"
           "var scope = {edits: new Map(), rows: new Map(), update: () => {}};"
           "const emptied = (field) => { scope.edits.clear(); const rows = mapInput(field, 'id', scope).children[0];"
           " [...rows.children].forEach((row) => row.children[2].p.onclick()); return [...scope.edits.values()]; };")


def test_removing_every_row_of_a_user_models_map_deletes_your_key():
    field = {"key": ["agents", "codex", "models"], "label": "Models", "kind": "map", "value_kind": "text",
             "value": {"build": "x", "plan": "y"}, "optional": True}
    got = js(USER_UI, TREE_EL + """[emptied({...args, target: 'user', present: true}),
      emptied({...args, target: 'user', present: false}), emptied({...args, target: 'project', present: true})]""", field)
    assert got[0] == [{"key": ["agents", "codex", "models"], "value": None}]  # your key is deleted, and its empty parents
    assert got[1] == []  # your file does not set it: there is nothing to delete
    assert got[2] == [{"key": ["agents", "codex", "models"], "value": {}}]  # the pack form is as before


# ---- the Graph tab and the run page's Trace tab (K6)
# A page with no DOM: `el` and `document` record what they build, and an `innerHTML` write throws.
GRAPH_DOM = r"""
globalThis.Node = Object;
var made = (tag, ns) => {
  const n = {tag, ns, attrs: {}, c: [], on: {}, textContent: "", p: {}, value: "", classes: new Set(), setAttribute(k, v) { n.attrs[k] = String(v); },
             getAttribute(k) { return n.attrs[k]; }, focus() { n.focused = true; }, remove() {},
             append(...k) { n.c.push(...k.flat()); }, replaceChildren(...k) { n.c = k.flat(); }, addEventListener(t, f) { n.on[t] = f; },
             getBoundingClientRect: () => ({left: 0, top: 0, width: 1000, height: 640}),
             classList: {toggle(c, on) { if (on === undefined) on = !n.classes.has(c); if (on) n.classes.add(c); else n.classes.delete(c); },
                         add(c) { n.classes.add(c); }, remove(c) { n.classes.delete(c); }}};
  Object.defineProperty(n, "innerHTML", {set() { throw new Error("innerHTML written"); }, enumerable: false});
  return n;
};
document = {createElementNS: (ns, tag) => made(tag, ns), createElement: (tag) => made(tag, null), createTextNode: (t) => t};
el = (tag, p, ...c) => { const n = made(tag, null); n.p = p || {}; n.value = n.p.value || ""; n.c = c.flat().filter((x) => x);
  if (n.p.onclick) n.on.click = n.p.onclick; return n; };
toast = () => {}; copyText = () => {};
var walkAll = (n) => (typeof n === "object" && n ? [n, ...(n.c || []).flatMap(walkAll)] : []);
var texts = (n) => walkAll(n).flatMap((x) => [x.p && x.p.text, x.textContent]).concat(
  walkAll(n).flatMap((x) => (x.c || []).filter((k) => typeof k === "string"))).filter((t) => t);
var dump = (n) => (typeof n === "object" && n ? {tag: n.tag, attrs: n.attrs, p: n.p, text: n.textContent, c: n.c.map(dump)} : n);
var boxes = (count) => Array.from({length: count}, (_, i) => ({id: "n" + i, key: "", kind: "file", label: "f" + i, layer: i % 3, order: Math.floor(i / 3), group: "", current: false}));
"""


def test_graph_tab_hidden_when_disabled():
    shown = js(["graph.js"], "args.map(graphTabShown)", [
        {"graph": {"enabled": False, "repos": False}}, {"graph": {"enabled": True, "repos": False}}, {}, None, {"graph": None}])
    assert shown == [False, True, False, False, False]


GM = ["graph_map.js", "graph.js"]
GR = [VIEWS_STUB, "graph_map.js", "graph.js", "run.js"]  # the route tests: run.js reads graph.js's GRAPH_VIEWS and graphUi


def test_graph_views_and_the_lists_they_read():
    assert js(GM, "[GRAPH_VIEWS, GRAPH_LISTS]", None) == [
        ["repos", "module", "flow-out", "flow-in", "domain", "card", "trace"],
        {"module": "dirs", "flow-out": "entries", "flow-in": "targets", "domain": "entities"}]
    assert js(GM, "[graphViewNames(false), graphViewNames(true)]", None) == [
        ["module", "flow-out", "flow-in", "domain", "card", "trace"], ["repos", "module", "flow-out", "flow-in", "domain", "card", "trace"]]


def test_graph_route_round_trips():
    hash_ = "#/graph/flow-in?repo=r1&target=r1%3Asymbol%3Aa.py%23S"
    got = js(GR, "[parseRoute(args), viewHash(parseRoute(args))]", hash_)
    assert got[0] == {"view": "graph", "run": None, "tab": None, "sub": None, "repo": None,
                      "graph": {"view": "flow-in", "repos": [], "repo": "r1", "target": "r1:symbol:a.py#S", "cluster": "", "why": False}}
    assert got[1] == hash_
    # the workspace map repeats `repo`; the cluster is only ever `links`; the page's own repository prefix is the route's repo
    wide = "#/repo/p1/graph/repos?repo=a&repo=b&cluster=links"
    got = js(GR, "[parseRoute(args), viewHash(parseRoute(args))]", wide)
    assert got[0]["repo"] == "p1" and got[0]["graph"] == {"view": "repos", "repos": ["a", "b"], "repo": "", "target": "", "cluster": "links", "why": False}
    assert got[1] == "#/graph/repos?repo=a&repo=b&cluster=links"  # viewHash leaves the prefix to routeHash
    assert js(GR, "parseRoute(args).graph.cluster", "#/graph/module?cluster=dir") == ""
    assert js(GR, "viewHash({view: 'graph'})", None) == "#/graph"


def test_graph_route_unknown_view_becomes_module_or_repos_when_offered():
    assert js(GR, "parseRoute(args).graph.view", "#/graph/bogus") == "module"
    assert js(GR, "parseRoute(args).graph.view", "#/graph") == "module"
    assert js(GR, "graphUi.workspace = true; [parseRoute('#/graph/bogus').graph.view, parseRoute('#/graph').graph.view, parseRoute('#/graph/card').graph.view]",
              None) == ["repos", "repos", "card"]


def test_graph_queries_encode_hash_ids():
    assert js(GM, "graphApiQuery({view: 'module', target: 'r:file:a b.py#', cluster: 'links'})", None) == \
        "view=module&target=r%3Afile%3Aa+b.py%23&cluster=links"
    assert js(GM, "graphApiQuery({view: 'module', target: 'pkg/', cluster: ''})", None) == "view=module&target=pkg%2F"
    assert js(GM, "graphApiQuery({view: 'flow-out', target: 'r:route:a.py#h', cluster: 'links'})", None) == "view=flow&target=r%3Aroute%3Aa.py%23h"
    assert js(GM, "graphApiQuery({view: 'flow-in', target: 'r:symbol:a.py#S'})", None) == "view=flow&target=r%3Asymbol%3Aa.py%23S&direction=in"
    assert js(GM, "graphApiQuery({view: 'trace', target: 'item:web'})", None) == "view=trace&target=item%3Aweb"
    # the workspace map takes no target; `dir` is the server's default, so only `links` is sent
    assert js(GM, "graphApiQuery({view: 'repos', target: 'x', cluster: 'links'})", None) == "view=repos&cluster=links"
    assert js(GM, "graphApiQuery({view: 'repos', target: 'x', cluster: 'dir'})", None) == "view=repos"
    # the card is its own route, and a blank target asks nothing, except for the Module view: no target is the whole repository
    assert js(GM, "[graphApiQuery({view: 'card', target: 'x'}), graphApiQuery({view: 'flow-out', target: '  '}), graphApiQuery({view: 'flow-in'}), graphApiQuery({view: 'domain', target: 'x'})]",
              None) == [None, None, None, None]
    assert js(GM, "[graphApiQuery({view: 'module', target: ''}), graphApiQuery({view: 'module'})]", None) == ["view=module", "view=module"]


LISTS = {"repos": {"groups": [{"label": "pack", "rows": [{"id": "r1", "label": "web"}]}]},
         "dirs": {"groups": [{"label": "Directories", "rows": [{"id": "pkg/", "label": "pkg"}, {"id": "r1:file:pkg/a.py#", "label": "a.py"}]}]},
         "entries": {"groups": [{"label": "A", "rows": [{"id": "r1:route:a.py#h", "label": "h"}]}]},
         "targets": {"groups": [{"label": "T", "rows": [{"id": "r1:symbol:a.py#S", "label": "S"}]}]}}
SERVED = [{"id": "r1", "name": "web"}]


def test_graph_url_values_the_lists_lack_are_dropped():
    got = js(GM, """const kept = (c) => graphKeep(c, args.lists, args.served);
      [kept({view: 'module', repo: 'r1', repos: [], target: 'evil/', cluster: ''}),
       kept({view: 'module', repo: 'r1', repos: [], target: 'pkg/', cluster: ''}),
       kept({view: 'repos', repo: '', repos: ['r1', 'gone'], target: 'x', cluster: 'x'}),
       kept({view: 'module', repo: 'gone', repos: [], target: 'pkg/', cluster: 'links'}),
       kept({view: 'trace', repo: 'r1', repos: [], target: 'item:web', cluster: ''}),
       kept({view: 'flow-out', repo: 'r1', repos: [], target: 'r1:symbol:a.py#S', cluster: ''}),
       kept({view: 'flow-in', repo: 'r1', repos: [], target: 'r1:symbol:a.py#S', cluster: ''}),
       kept({view: 'flow-out', repo: 'r1', repos: [], target: 'pkg/', cluster: ''})]""", {"lists": LISTS, "served": SERVED})

    def want(**k):
        return {"view": "module", "repo": "r1", "repos": [], "target": "", "cluster": "", **k}
    assert got[0] == want()                                                        # a directory the list lacks
    assert got[1] == want(target="pkg/")
    assert got[2] == want(view="repos", repo="", repos=["r1"])                     # a repository the list lacks, a cluster that is not links
    assert got[3] == want(repo="", target="pkg/", cluster="links")                  # a repository the page does not serve
    assert got[4] == want(view="trace")                                            # no list holds a trace target
    assert got[5] == want(view="flow-out")                                         # an id of the other list
    assert got[6] == want(view="flow-in", target="r1:symbol:a.py#S")
    assert got[7] == want(view="flow-out")
    # the dropped values appear nowhere in what is sent
    sent = js(GM, "graphApiQuery(graphKeep({view: 'module', repo: 'r1', repos: [], target: 'evil/', cluster: 'x'}, args.lists, args.served))",
              {"lists": LISTS, "served": SERVED})
    assert sent == "view=module"  # a dropped directory leaves the whole repository, with no target to echo


def test_graph_picker_filters_and_facets():
    entries = [{"label": "Orders", "rows": [
        {"id": "e1", "key": "http:GET:/o", "label": "list orders", "kind": "route", "counts": {"tests": 2}},
        {"id": "e2", "key": "http:POST:/o", "label": "Create order", "kind": "route", "counts": {"tests": 0}},
        {"id": "e3", "key": "screen:/o", "label": "orders page", "kind": "route", "counts": {"tests": 0}}]},
        {"label": "Roots (inferred)", "rows": [{"id": "e4", "key": "", "label": "Program.cs", "kind": "file", "inferred": True, "counts": {"tests": 0}}]}]

    def ids(groups):
        return [[r["id"] for r in g["rows"]] for g in groups]

    def run(text, facets):
        return ids(js(GM, "filterRows(args.groups, args.text, args.facets)", {"groups": entries, "text": text, "facets": facets}))
    assert run("", {}) == [["e1", "e2", "e3"], ["e4"]]
    assert run("", {"family": "screen"}) == [["e3"]]                   # the key's prefix before the first ":"; an empty group is dropped
    assert run("", {"family": "http", "untested": True}) == [["e2"]]    # a tested route is dropped
    assert run("", {"untested": True}) == [["e2", "e3"], ["e4"]]        # a row that is no route is not an entry point to test
    assert run("ORDER", {}) == [["e1", "e2", "e3"]]                    # case-insensitive, on the label
    assert run("zzz", {}) == []
    repos = [{"label": "pack", "rows": [{"id": "a", "label": "Shop.Api", "language": "go", "has_pack": True, "cluster": ""},
                                        {"id": "b", "label": "Shop.Web", "language": "typescript", "has_pack": True, "cluster": ""}]},
             {"label": "git only", "rows": [{"id": "c", "label": "shop-go", "language": "go", "has_pack": False, "cluster": ""}]}]

    def runr(text, facets):
        return ids(js(GM, "filterRows(args.groups, args.text, args.facets)", {"groups": repos, "text": text, "facets": facets}))
    assert runr("", {"language": "go"}) == [["a"], ["c"]]
    assert runr("", {"language": "go", "pack": "git"}) == [["c"]]
    assert runr("", {"pack": "pack"}) == [["a", "b"]]
    assert runr("shop.", {"pack": ""}) == [["a", "b"]]
    got = js(GM, "[pickerFacets('repos', args.repos), pickerFacets('entries', args.entries)]", {"repos": repos, "entries": entries})
    assert got == [{"languages": ["go", "typescript"], "families": []}, {"languages": [], "families": ["http", "screen"]}]


def test_graph_picker_keys_move_pick_search_and_close():
    groups = [{"label": "G", "rows": [{"id": "a", "label": "alpha"}, {"id": "b", "label": "beta"}]}]
    got = js(GM, GRAPH_DOM + """var picked = [], searched = [];
      const box = pickerNode({label: 'Directory', groups: args, selected: '', onPick: (r) => picked.push(r.id), onSearch: (t) => searched.push(t)});
      const input = walkAll(box).find((n) => n.tag === 'input'); const key = (k) => input.on.keydown({key: k, preventDefault() {}});
      const opts = () => walkAll(box).filter((n) => n.p && n.p.role === 'option').map((n) => n.p.text);
      const open0 = opts(); input.value = 'a'; input.on.input(); const filtered = opts();
      key('ArrowDown'); key('ArrowDown'); key('ArrowDown'); key('ArrowDown'); key('Enter');   // alpha, beta, the search row, and no further
      input.value = 'be'; input.on.input(); key('ArrowDown'); key('ArrowDown'); key('ArrowUp'); key('Enter');
      input.value = 'x'; input.on.input(); key('Escape');
      [open0, filtered, picked, searched, input.value, opts()]""", groups)
    assert got[0] == ["alpha", "beta"] and got[1] == ["alpha", "beta", "Search the whole index for “a”"]
    assert got[3] == ["a"]                       # the last row of the list sends the typed text
    assert got[2] == ["b"]                       # a pick of a row sends the row
    assert got[4] == "" and got[5] == ["alpha", "beta"]  # Escape empties the box and the list is whole again


def test_graph_picker_is_a_button_that_opens_a_popover():
    groups = [{"label": "G", "rows": [{"id": "a", "label": "alpha"}, {"id": "b", "label": "beta"}]}]
    got = js(GM, GRAPH_DOM + """var picked = [];
      const box = pickerNode({label: 'Directory', groups: args, selected: 'pkg/', onPick: (r) => picked.push(r.id), onSearch: () => {}});
      const btn = walkAll(box).find((n) => n.tag === 'button'); const pop = walkAll(box).find((n) => n.p && n.p.role === 'dialog');
      const input = walkAll(box).find((n) => n.tag === 'input');
      const shut = [pop.hidden, btn.attrs['aria-expanded']]; btn.on.click();
      const open = [pop.hidden, btn.attrs['aria-expanded'], input.focused === true, graphUi.pop];
      input.on.keydown({key: 'ArrowDown', preventDefault() {}}); input.on.keydown({key: 'Enter', preventDefault() {}});
      [shut, open, [pop.hidden, graphUi.pop], picked, walkAll(btn).map((n) => n.p && n.p.text).filter((t) => t)]""", groups)
    assert got[0] == [True, "false"]                         # closed until its button is pressed
    assert got[1] == [False, "true", True, "Directory"]      # open, with the filter box focused
    assert got[2] == [True, ""] and got[3] == ["a"]          # choosing a row closes it
    assert got[4] == ["Directory", "pkg/", "\u25be"]        # the button says what it picks and what is chosen


def test_graph_popover_stays_open_across_a_redraw_of_the_bar():
    repos = {"groups": [{"label": "Repositories", "rows": [{"id": "r1", "label": "web", "language": "go"},
                                                            {"id": "r2", "label": "api", "language": "csharp"}]}]}
    got = js(GM, GRAPH_DOM + """var bar = made('div'); $ = (id) => (id === 'graph-bar' ? bar : null); history = {replaceState() {}};
      routeHash = () => '#'; graphUi.workspace = true; graphUi.view = 'repos'; graphUi.lists = {repos: args};
      renderGraphBar(); const btn = () => walkAll(bar).find((n) => n.tag === 'button' && (n.p['class'] || '') === 'graph-pick-btn');
      const pop = () => walkAll(bar).find((n) => n.p && n.p.role === 'dialog');
      const before = [btn().c.map((k) => k.p.text), pop().hidden]; btn().on.click();
      walkAll(bar).find((n) => n.tag === 'select' && n.p['aria-label'] === 'Language').on.change();   // a facet redraws the bar
      const after = pop().hidden; graphUi.repos = ['r1']; renderGraphBar();
      [before, after, btn().c.map((k) => k.p.text)[1], walkAll(bar).filter((n) => n.tag === 'button' && n.p.text === 'Workspace').length]""", repos)
    assert got[0] == [["Repositories", "All 2", "\u25be"], True]
    assert got[1] is False                 # still open after the redraw
    assert got[2] == "1 of 2" and got[3] == 1


def test_graph_indexed_line_is_one_line_for_many_repositories():
    one = js(GM, GRAPH_DOM + "const n = indexedLine(args); [n.tag, n.p.text]", {"indexed": [{"repo": "web", "commit": "abc", "indexed_on": "2026-12-01"}]})
    assert one == ["p", "Indexed: web @ abc on 2026-12-01"]
    many = {"indexed": [{"repo": "web", "commit": "abc", "indexed_on": "2026-12-01"}, {"repo": "api", "commit": "def", "indexed_on": "2026-12-06"}]}
    got = js(GM, GRAPH_DOM + "const n = indexedLine(args); [n.tag, n.c[0].p.text, n.c[1].p.text]", many)
    assert got == ["details", "Indexed: 2 repositories, newest on 2026-12-06", "web @ abc on 2026-12-01; api @ def on 2026-12-06"]
    assert js(GM, GRAPH_DOM + "indexedLine({indexed: []}).p.text", None) == "No index of this repository yet."


def test_graph_map_and_panel_are_two_columns_and_the_tools_sit_on_the_map():
    nodes = [{"id": "a", "key": "k:a", "kind": "file", "label": "file a", "layer": 0, "order": 0, "group": "", "current": False, "degree": 1,
              "cluster": "", "seed": [0, 0], "attrs": {}},
             {"id": "b", "key": "k:b", "kind": "file", "label": "file b", "layer": 1, "order": 0, "group": "", "current": False, "degree": 1,
              "cluster": "", "seed": [50, 0], "attrs": {}}]
    answer = {"view": "module", "indexed": [], "nodes": nodes, "groups": [], "more": 0, "more_plus": False, "mermaid": "flowchart LR\n", "clusters": [],
              "edges": [{"src": "a", "dst": "b", "label": "imports", "kind": "imports", "count": 1, "dashed": False, "cycle": False}]}
    got = js(GM, GRAPH_DOM + """api = async () => ({}); const into = made('div'); drawGraph(args, into);
      const cls = (n) => n.p['class'] || n.attrs['class'] || '';
      const two = walkAll(into).find((n) => cls(n) === 'graph-two');
      const bar = walkAll(into).find((n) => cls(n) === 'graph-map-bar');
      const a = walkAll(into).find((n) => n.tag === 'g' && cls(n).split(' ').includes('graph-node'));
      const hint = texts(two.c[1]);
      a.on.click({altKey: false}); const panel = texts(two.c[1]);
      [two.c.map(cls), walkAll(two.c[0]).some((n) => n.tag === 'svg'), hint, walkAll(bar).filter((n) => n.tag === 'select').map((n) => n.p['aria-label']),
       [...a.classes].includes('sel'), panel.includes('a'), panel.includes('Relationships out'), panel.includes('b')]""", answer)
    assert got[0] == ["graph-main", "graph-side"] and got[1] is True
    assert got[2] == ["Click a node to see its details. Alt-click expands it."]
    assert got[3] == ["Layout", "Colour by"]                 # the Graph tab's tools are in the map's toolbar
    assert got[4:] == [True, True, True, True]               # a click marks the node and fills the panel, with its relationships
    trace = js(GM, GRAPH_DOM + """const n = traceNode(args); walkAll(n).filter((x) => x.tag === 'select').length""", {**answer, "view": "trace"})
    assert trace == 0                                        # the run page's Trace tab has no Graph tab tools


def test_graph_js_labels_are_text():
    label = "<img onerror=a()>"  # short: a longer label is wrapped and cut in the drawing, and this one must arrive whole
    answer = {"view": "module", "indexed": [{"repo": "web", "commit": "abc1234", "indexed_on": "2026-12-01"}],
              "nodes": [{"id": "n0", "key": "a.py", "kind": "file", "label": label, "layer": 0, "order": 0, "group": "", "current": True,
                         "degree": 0, "cluster": "", "seed": [0, 0], "attrs": {}}],
              "groups": [], "edges": [], "more": 0, "more_plus": False, "mermaid": "flowchart LR\n", "clusters": []}
    got = js(GM, GRAPH_DOM + "const into = made('div'); drawGraph(args, into); walkAll(into).map(dump)", answer)
    circles = [n for n in got if n["tag"] == "circle"]
    words = [n["text"] for n in got if n["tag"] == "text" and ("<img" in n["text"] or "onerror" in n["text"])]
    assert circles and " ".join(words) == label  # the label is text nodes' content (wrapped to two lines), set as text
    for n in got:  # and is no attribute, id or class
        assert all("<" not in value for value in n["attrs"].values()), n
        assert all("<" not in str(value) for key, value in n["p"].items() if key != "text"), n


FRESH = {"running": True, "current": 15, "total": 17, "dropped": 12, "repos": [
    {"label": "Shop.Orders", "commit": "abcdef123456", "indexed_on": "2026-12-01", "behind": 3, "state": "moved"},
    {"label": "Shop.Pay", "commit": "abcdef123456", "indexed_on": "2026-12-01", "behind": None, "state": "failed"}]}


def test_freshness_line_text():
    got = js(["graph.js"], GRAPH_DOM + "dump(freshnessLine(args))", FRESH)
    assert got["tag"] == "p" and got["p"]["class"] == "muted graph-fresh"
    assert got["p"]["text"] == ("Indexes: 15 of 17 current \u00b7 Shop.Orders 3 commits behind \u00b7 Shop.Pay failed"
                                " \u00b7 a refresh pass is running \u00b7 12 names dropped")
    quiet = {**FRESH, "running": False, "dropped": 0, "repos": []}
    assert js(["graph.js"], GRAPH_DOM + "freshnessLine(args).p.text", quiet) == "Indexes: 15 of 17 current"
    one = {**quiet, "repos": [{"label": "a", "commit": "x", "indexed_on": "d", "behind": 1, "state": "moved"}]}
    assert js(["graph.js"], GRAPH_DOM + "freshnessLine(args).p.text", one) == "Indexes: 15 of 17 current \u00b7 a 1 commit behind"


def test_freshness_line_is_null_without_a_status():
    assert js(["graph.js"], GRAPH_DOM + "[freshnessLine(null), freshnessLine(undefined)]", None) == [None, None]


def test_freshness_line_sets_a_label_as_text():
    label = "<b>x</b>"
    bad = {**FRESH, "repos": [{"label": label, "commit": "x", "indexed_on": "d", "behind": 2, "state": "moved"}]}
    got = js(["graph.js"], GRAPH_DOM + "const n = freshnessLine(args); [n.p.text, n.textContent, n.innerHTML === undefined]", bad)
    assert label + " 2 commits behind" in got[0] and got[1] == ""  # carried as the `text` prop (set as textContent by `el`)
    # a label that is no markup is no attribute, id or class either
    assert js(["graph.js"], GRAPH_DOM + "Object.keys(freshnessLine(args).p).sort()", bad) == ["class", "text"]


def test_graph_info_keeps_the_freshness():
    got = js(["graph.js"], GRAPH_DOM + """var $ = () => null; renderGraphBar = () => {};
      graphInfo({graph: {enabled: true, repos: false, freshness: args}}); const a = graphUi.freshness;
      graphInfo({graph: {enabled: true, repos: false}}); [a.current, graphUi.freshness]""", FRESH)
    assert got == [15, None]


def test_graph_served_needs_live_and_graph_on():
    body = {"repos": [{"id": "a", "name": "Shop", "state": "live"}, {"id": "b", "name": "Off", "state": "live"},
                      {"id": "c", "name": "Broken", "state": "error"}, {"id": "d", "name": "Gone", "state": "missing"},
                      {"id": "e", "name": "New", "state": "not_set_up"}, {"id": "f", "state": "live"}]}
    infos = {"a": {"graph": {"enabled": True}}, "b": {"graph": {"enabled": False}}, "c": {"graph": {"enabled": True}},
             "d": {"graph": {"enabled": True}}, "e": {"graph": {"enabled": True}}, "f": {"graph": {"enabled": True}}}
    assert js(GM, "graphServed(args.body, args.infos)", {"body": body, "infos": infos}) == [{"id": "a", "name": "Shop"}, {"id": "f", "name": "f"}]
    # a row with no info (a failed read) is not served; a body with no rows serves none
    assert js(GM, "graphServed(args.body, {a: null})", {"body": body}) == []
    assert js(GM, "[graphServed(null, {}), graphServed({}, {}), graphServed({repos: 'x'}, {})]", None) == [[], [], []]


def test_graph_load_asks_the_chosen_repository_and_sends_no_stale_target():
    setup = """var calls = [], out = made('div'), drawn = [], LISTS = args; $ = () => out; history = {replaceState() {}};
      drawGraph = (a) => drawn.push(a.tag);
      api = async (path, body, repo) => { calls.push([path, repo]);
        if (!path.startsWith('/api/graph/choices')) return {tag: 'drawn', nodes: [], edges: []};
        const q = new URLSearchParams(path.split('?')[1]); const name = q.get('list');   // graph_view.choices: repos takes no repo, the rest exactly one
        if (name === 'repos' ? q.has('repo') : q.getAll('repo').length !== 1) throw new Error(name === 'repos' ? 'the repos list takes no repo' : 'send exactly one repo');
        return LISTS[name]; };
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'module';"""
    got = js_async(GR, GRAPH_DOM + setup + """
      graphUi.target = 'pkg/'; await_ = loadGraph(); await_.then(() => { const good = calls.slice(); calls.length = 0;
        graphUi.target = 'evil/'; graphUi.expand = []; return loadGraph().then(() => [good, calls.slice(), graphUi.target, texts(out), drawn]); })""", LISTS)
    good, stale, target, shown, drawn = got
    assert good == [["/api/graph/choices?list=dirs&repo=r1", "r1"], ["/api/graph?view=module&target=pkg%2F&expand=pkg%2F", "r1"]]
    # the list is read and the stale value dropped and never sent: the Module view then draws the whole repository
    assert stale == [["/api/graph/choices?list=dirs&repo=r1", "r1"], ["/api/graph?view=module", "r1"]] and target == ""
    assert drawn == ["drawn", "drawn"] and not any("evil" in t for t in shown)
    # the workspace map reads the repos list; a card reads the card route; neither carries a target
    got = js_async(GR, GRAPH_DOM + setup + """
      graphUi.workspace = true; graphUi.view = 'repos'; graphUi.cluster = 'links'; loadGraph().then(() => { const a = calls.slice(); calls.length = 0;
        graphUi.view = 'card'; graphUi.target = 'zzz'; return loadGraph().then(() => [a, calls.slice()]); })""", LISTS)
    assert got[0] == [["/api/graph/choices?list=repos", "r1"], ["/api/graph?view=repos&cluster=links", "r1"]]
    assert got[1] == [["/api/graph/card", "r1"]]
    # entries and targets name the repository too, and a server-side id is the member id of the one /api/repos gives
    for view, name in (("flow-out", "entries"), ("flow-in", "targets")):
        got = js_async(GR, GRAPH_DOM + setup + f"graphUi.view = '{view}'; loadGraph().then(() => calls)", LISTS)
        assert got[0] == [f"/api/graph/choices?list={name}&repo=r1", "r1"]


def test_graph_open_a_repository_goes_to_its_module_map_through_routehash():
    got = js(GR, """location = {hash: ''}; graphUi.served = [{id: 'a+b', name: 'web'}];
      graphAct({open: 'a+b'}, null); const opened = location.hash;
      location.hash = ''; graphAct({open: 'unknown'}, null);   // no served repository by that name: nowhere to go
      [opened, location.hash, parseRoute(opened).repo, parseRoute(opened).graph.view]""", None)
    assert got == ["#/repo/a%2Bb/graph/module", "", "a+b", "module"]


def test_graph_choices_ask_nothing_without_a_served_repository():
    got = js_async(GR, GRAPH_DOM + """var calls = [], out = made('div'); $ = () => out; history = {replaceState() {}};
      api = async (path) => { calls.push(path); return {}; }; graphUi.served = []; graphUi.repo = null; graphUi.view = 'module';
      loadGraph().then(() => [calls, texts(out)])""", None)
    assert got[0] == [] and any("Choose" in t for t in got[1])


def test_graph_member_id_matches_the_servers():
    ids = ["agentflow-harness-6b0d0320", "my repo-6b0d0320", "a/b-0123abcd", "ok_name.v2-ffffffff", "bad name-xyz"]
    assert js(GM, "args.map(graphMemberId)", ids) == ["agentflow-harness-6b0d0320", "repo-6b0d0320", "repo-0123abcd", "ok_name.v2-ffffffff", ""]
    assert js(GM, "graphChoicesPath('repos', 'x y')", None) == "/api/graph/choices?list=repos"
    assert js(GM, "graphChoicesPath('dirs', 'my repo-6b0d0320')", None) == "/api/graph/choices?list=dirs&repo=repo-6b0d0320"


# ---- K9e: the Domain tab, collapse and Expand, Why, relations

ENTITY_GROUPS = [{"label": "Entities", "rows": [{"id": "r1:symbol:m.py#Order", "label": "Order (orders)", "repo": "r1"}]},
                 {"label": "Tables", "rows": [{"id": "r1:table:db/m.sql#orders", "label": "orders", "repo": "r1"}]}]
ENTITY_ID = "r1:table:db/m.sql#orders"


def test_domain_url_round_trips_and_drops_unknown_values():
    hash_ = "#/graph/domain?repo=r1&target=r1%3Atable%3Adb%2Fm.sql%23orders&why=1"
    got = js(GR, "[parseRoute(args), viewHash(parseRoute(args))]", hash_)
    assert got[0]["graph"] == {"view": "domain", "repos": [], "repo": "r1", "target": ENTITY_ID, "cluster": "", "why": True}
    assert got[1] == hash_
    # why is only ever `1`, and only the domain view keeps it
    assert js(GR, "[parseRoute('#/graph/domain?why=2').graph.why, parseRoute('#/graph/module?why=1').graph.why]", None) == [False, False]
    assert js(GR, "viewHash({view: 'graph', graph: {view: 'module', repo: 'r1', target: '', cluster: '', why: true}})", None) == "#/graph/module?repo=r1"
    # a target the entity list lacks is dropped, and never reaches the query
    assert js(GM, "domainQuery({repo: 'r1', target: 'nope', why: true}, args)", ENTITY_GROUPS) == "view=domain&why=1"
    assert js(GM, "domainQuery({repo: 'r1', target: args.id, why: true}, args.groups)", {"id": ENTITY_ID, "groups": ENTITY_GROUPS}) == \
        "view=domain&target=r1%3Atable%3Adb%2Fm.sql%23orders&why=1"
    assert js(GM, "domainQuery({repo: 'r1', target: '', why: false}, args)", ENTITY_GROUPS) == "view=domain"


def test_all_entities_only_with_one_repository():
    one = js(GM, "entityOptions(['r1'], args)", ENTITY_GROUPS)
    assert one[0]["rows"] == [{"id": "", "label": "(all entities)", "repo": "r1"}] and one[1:] == ENTITY_GROUPS
    for chosen in (["r1", "r2"], []):
        assert js(GM, "entityOptions(args.chosen, args.groups)", {"chosen": chosen, "groups": ENTITY_GROUPS}) == ENTITY_GROUPS


def test_the_entity_rows_merge_each_chosen_repositorys_answer():
    answers = [{"repo": "r1", "body": {"groups": [{"label": "Entities", "rows": [{"id": "a", "label": "A"}]}], "more": 1}},
               {"repo": "r2", "body": {"groups": [{"label": "Entities", "rows": [{"id": "b", "label": "B"}]},
                                                  {"label": "Tables", "rows": [{"id": "t", "label": "t"}]}], "more": 2}},
               {"repo": "r3", "body": None}]
    got = js(GM, "entityMerge(args)", answers)
    assert got == {"groups": [{"label": "Entities", "rows": [{"id": "a", "label": "A", "repo": "r1"}, {"id": "b", "label": "B", "repo": "r2"}]},
                              {"label": "Tables", "rows": [{"id": "t", "label": "t", "repo": "r2"}]}], "more": 3}
    served = [{"id": "r1", "name": "a"}, {"id": "r2", "name": "b"}, {"id": "r3", "name": "c"}]
    got = js(GM, "[domainRepoIds(['r3', 'gone', 'r1'], args, 'r2'), domainRepoIds([], args, 'r2'), domainRepoIds(['gone'], args, 'zz'), domainRepoIds([], [], 'r2')]", served)
    assert got == [["r1", "r3"], ["r2"], ["r1"], []]  # the selection in served order; else the current repository; else the first served
    assert js(GM, "graphChoicesPath('entities', 'r1')", None) == "/api/graph/choices?list=entities"  # scoped to the repository: no `repo` parameter


def test_whole_repository_sends_no_target_and_dir_rows_send_expand():
    assert js(GM, "moduleQuery({dir: ''})", None) == "view=module"
    assert js(GM, "moduleQuery({dir: 'src/'})", None) == "view=module&target=src%2F&expand=src%2F"
    # a file row is a target and opens nothing; the directories already open follow the picked one, each once
    assert js(GM, "moduleQuery({dir: 'r1:file:a.py#', expand: ['x/']})", None) == "view=module&target=r1%3Afile%3Aa.py%23&expand=x%2F"
    assert js(GM, "moduleQuery({dir: 'src/', expand: ['x/', 'src/'], cluster: 'links'})", None) == "view=module&target=src%2F&cluster=links&expand=src%2F&expand=x%2F"
    assert js(GM, "moduleQuery({dir: '', expand: ['x/', 'y/']})", None) == "view=module&expand=x%2F&expand=y%2F"
    # typed search text is never opened as a directory
    assert js(GM, "moduleQuery({target: 'pkg/'})", None) == "view=module&target=pkg%2F"
    assert js(GM, "graphApiQuery({view: 'module', dir: 'src/'})", None) == "view=module&target=src%2F&expand=src%2F"
    assert js(GM, "moduleQuery({dir: 'src/', expand: Array.from({length: 12}, (_, i) => 'd' + i + '/')}).split('&expand=').length - 1", None) == 8


def test_expand_on_a_dir_adds_one_and_stops_at_eight():
    assert js(GM, "dirExpand({expand: ['a/']}, {kind: 'dir', attrs: {path: 'b/'}})", None) == {"expand": ["a/", "b/"]}
    assert js(GM, "dirExpand({expand: ['a/']}, {kind: 'dir', attrs: {path: 'a/'}})", None) == {"expand": ["a/"]}
    full = [f"d{i}/" for i in range(8)]
    assert js(GM, "dirExpand({expand: args}, {kind: 'dir', attrs: {path: 'z/'}})", full) == {"disabled": "At most 8 directories can be open."}
    assert js(GM, "[EXPAND_MAX, EXPAND_FULL]", None) == [8, "At most 8 directories can be open."]
    # a node with no path of its own opens nothing
    assert js(GM, "dirExpand({expand: ['a/']}, {kind: 'dir', attrs: {}})", None) == {"expand": ["a/"]}
    assert js(GM, "dirExpand({expand: ['a/']}, {kind: 'file', key: 'k', attrs: {path: 'b/'}})", None) == {"expand": ["a/"]}


def test_a_dir_node_panel_offers_expand_and_any_other_keyed_node_keeps_neighbours():
    dirn = {"kind": "dir", "key": "", "attrs": {"path": "b/"}}
    assert js(GM, "panelActions(args, [], [], ['a/'])", dirn) == [{"label": "Expand", "go": {"expandDir": True}}]
    full = [f"d{i}/" for i in range(8)]
    assert js(GM, "panelActions(args.node, [], [], args.expand)", {"node": dirn, "expand": full}) == \
        [{"label": "Expand", "disabled": "At most 8 directories can be open."}]
    table = {"kind": "table", "key": ENTITY_ID, "attrs": {}}
    assert js(GM, "panelActions(args, [], [], [])", table) == [{"label": "Copy key", "go": {"copy": ENTITY_ID}}, {"label": "Expand", "go": {"expand": ENTITY_ID}}]


def test_show_the_n_places_is_offered_only_for_a_listed_non_target_entity_with_uses():
    rows = [{"id": ENTITY_ID}]
    table = {"kind": "table", "key": ENTITY_ID, "source": "schema", "uses": 3, "attrs": {}}
    show = {"label": "Show the 3 places", "go": {"entity": ENTITY_ID}}
    copy_expand = [{"label": "Copy key", "go": {"copy": ENTITY_ID}}, {"label": "Expand", "go": {"expand": ENTITY_ID}}]
    call = "panelActions(args.node, [], [], [], args.domain)"
    assert js(GM, call, {"node": table, "domain": {"target": "", "rows": rows}}) == [show, *copy_expand]
    one = js(GM, call, {"node": {**table, "uses": 1}, "domain": {"target": "", "rows": rows}})
    assert one[0]["label"] == "Show the 1 place"
    for node, domain in (
        (table, {"target": ENTITY_ID, "rows": rows}),              # the target (D4)
        (table, {"target": "", "rows": []}),                       # not in the Entity list (D6)
        ({**table, "uses": 0}, {"target": "", "rows": rows}),      # zero (D7)
        ({**table, "uses": "3"}, {"target": "", "rows": rows}),    # not a whole number
        ({**table, "source": ""}, {"target": "", "rows": rows}),   # not a Domain entity
        ({**table, "repo": "api"}, {"target": "", "rows": rows}),  # a sibling's node: no buttons at all
    ):
        assert show not in js(GM, call, {"node": node, "domain": domain})
    assert js(GM, "panelActions(args, [], [], [])", table) == copy_expand  # no fifth argument: today's answer


def test_the_entity_go_draws_that_entity_through_graph_set_entity():
    got = js(GM, GRAPH_DOM + """var recorded = []; graphSetEntity = (row) => { recorded.push(row); };
      graphUi.repo = 'r1'; graphUi.lists = {entities: {groups: args.groups}};
      graphAct({entity: args.id}, null);
      const first = recorded.slice();
      graphAct({entity: 'r1:table:gone#x'}, null);
      const second = recorded.slice();
      graphUi.repo = 'r2';
      graphAct({entity: args.id}, null);
      [first, second, recorded]""", {"groups": ENTITY_GROUPS, "id": ENTITY_ID})
    row = {"id": ENTITY_ID, "label": "orders", "repo": "r1"}
    assert got == [[row], [row], [row]]  # an unlisted entity and another repository's answer draw nothing


def test_the_panel_shows_used_in_n_places_as_text_in_every_paint():
    run = GRAPH_DOM + """graphUi.repo = 'r1'; graphUi.view = 'domain'; graphUi.target = ''; graphUi.served = []; graphUi.live = [];
      graphUi.lists = {entities: {groups: args.groups}}; graphLive = null;
      const lines = (h) => walkAll(h).filter((n) => n.p && n.p['class'] === 'muted' && /^Used in /.test(n.p.text || '')).map((n) => n.p.text);
      const buttons = (h) => walkAll(h).filter((n) => n.tag === 'button').map((n) => n.p.text);
      const node = (uses) => ({kind: 'table', key: args.id, source: 'schema', uses: uses, attrs: {}});
      const out = [];
      api = async () => ({kind: 'table'});
      let host = made('div'); let p = showPanel(node(3), host); out.push([lines(host), buttons(host)]); await p; out.push([lines(host), buttons(host)]);
      host = made('div'); p = showPanel(node(1), host); await p; out.push([lines(host), buttons(host)]);
      host = made('div'); p = showPanel(node(0), host); await p; out.push([lines(host), buttons(host)]);
      api = async () => { throw new Error('boom'); };
      host = made('div'); await showPanel(node(3), host); out.push([lines(host), buttons(host)]);
      return out;"""
    got = js_async(GM, "(async () => {" + run + "})()", {"groups": ENTITY_GROUPS, "id": ENTITY_ID})
    assert got == [
        [["Used in 3 places"], ["Close", "Show the 3 places", "Copy key", "Expand"]],
        [["Used in 3 places"], ["Close", "Show the 3 places", "Copy key", "Expand"]],
        [["Used in 1 place"], ["Close", "Show the 1 place", "Copy key", "Expand"]],
        [[], ["Close", "Copy key", "Expand"]],
        [["Used in 3 places"], ["Close", "Show the 3 places", "Copy key", "Expand"]],
    ]


def test_expanding_a_dir_asks_again_with_one_more_expand_and_replaces_the_map():
    got = js_async(GR, GRAPH_DOM + """var calls = [], out = made('div'); $ = () => out; history = {replaceState() {}};
      drawGraph = () => {}; api = async (path, body, repo) => { calls.push([path, repo]); return path.startsWith('/api/graph/choices') ? args : {nodes: [], edges: []}; };
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'module'; graphUi.lists = {}; graphUi.target = '';
      graphUi.expand = ['a/'];
      graphLive = {panel: made('div')};
      (async () => { await graphExpandDir({kind: 'dir', attrs: {path: 'b/'}}); return [calls.filter((c) => c[0].startsWith('/api/graph?')), graphUi.expand]; })()""",
                   LISTS["dirs"])
    assert got == [[["/api/graph?view=module&expand=a%2F&expand=b%2F", "r1"]], ["a/", "b/"]]


def test_the_whole_repository_is_drawn_with_no_directory_chosen():
    got = js_async(GR, GRAPH_DOM + """var calls = [], out = made('div'); $ = () => out; history = {replaceState() {}};
      drawGraph = () => {}; api = async (path, body, repo) => { calls.push(path); return path.startsWith('/api/graph/choices') ? args : {nodes: [], edges: []}; };
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'module'; graphUi.lists = {}; graphUi.target = '';
      loadGraph().then(() => calls)""", LISTS["dirs"])
    assert got == ["/api/graph/choices?list=dirs&repo=r1", "/api/graph?view=module"]


def test_the_module_bar_leads_with_the_whole_repository_and_the_domain_bar_is_repositories_then_entity_and_why():
    got = js(GM, GRAPH_DOM + """var bar = made('div'); $ = (id) => (id === 'graph-bar' ? bar : null); history = {replaceState() {}};
      graphUi.repo = 'r1'; graphUi.lists = {dirs: args.dirs, entities: args.entities};
      const labels = () => walkAll(bar).filter((n) => n.p && n.p['class'] === 'graph-pick-label').map((n) => n.p.text);
      const options = () => walkAll(bar).filter((n) => n.p && n.p.role === 'option').map((n) => n.p.text);
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.view = 'module'; renderGraphBar();
      const module = [labels(), options()[0], walkAll(bar).some((n) => n.p && n.p['class'] === 'graph-pick-value' && n.p.text === '(whole repository)')];
      graphUi.served = [{id: 'r1', name: 'web'}, {id: 'r2', name: 'api'}]; graphUi.view = 'domain'; renderGraphBar();
      const why = walkAll(bar).some((n) => n.tag === 'input' && n.p['aria-label'] === 'Why');
      [module, labels(), options()[0], why, walkAll(bar).some((n) => n.p && n.p['class'] === 'graph-pick-value' && n.p.text === '(all entities)')]""",
              {"dirs": LISTS["dirs"], "entities": {"groups": ENTITY_GROUPS}})
    assert got[0] == [["Directory"], "(whole repository)", True]
    assert got[1] == ["Repositories", "Entity"] and got[2] == "(all entities)" and got[3] is True and got[4] is True


def test_choosing_the_why_toggle_asks_the_domain_again_with_why():
    got = js_async(GR, GRAPH_DOM + """var calls = [], out = made('div'), bar = made('div'); $ = (id) => (id === 'graph-bar' ? bar : out); history = {replaceState() {}};
      drawGraph = () => {}; api = async (path, body, repo) => { calls.push([path, repo]); return path.startsWith('/api/graph/choices') ? {groups: args} : {nodes: [], edges: []}; };
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'domain'; graphUi.lists = {}; graphUi.target = args[1].rows[0].id;
      (async () => { await loadGraph(); const why = walkAll(bar).find((n) => n.tag === 'input' && n.p['aria-label'] === 'Why'); why.checked = true;
        await why.on.change(); return calls; })()""", ENTITY_GROUPS)
    assert got == [["/api/graph/choices?list=entities", "r1"],
                   ["/api/graph?view=domain&target=r1%3Atable%3Adb%2Fm.sql%23orders", "r1"],
                   ["/api/graph/choices?list=entities", "r1"],
                   ["/api/graph?view=domain&target=r1%3Atable%3Adb%2Fm.sql%23orders&why=1", "r1"]]


def test_an_entity_row_draws_its_own_repositorys_domain():
    rows = [{"label": "Entities", "rows": [{"id": "x", "label": "X", "repo": "r2"}]}]
    got = js_async(GR, GRAPH_DOM + """var calls = [], out = made('div'), bar = made('div'); $ = (id) => (id === 'graph-bar' ? bar : out); history = {replaceState() {}};
      drawGraph = () => {}; api = async (path, body, repo) => { calls.push([path, repo]); return path.startsWith('/api/graph/choices') ? {groups: repo === 'r2' ? args : []} : {nodes: [], edges: []}; };
      graphUi.served = [{id: 'r1', name: 'web'}, {id: 'r2', name: 'api'}]; graphUi.repo = 'r1'; graphUi.view = 'domain'; graphUi.lists = {}; graphUi.domainRepos = ['r1', 'r2'];
      (async () => { await loadGraph(); calls.length = 0; await graphSetEntity({id: 'x', label: 'X', repo: 'r2'}); return [calls, graphUi.repo]; })()""", rows)
    assert got[1] == "r2" and got[0][-1] == ["/api/graph?view=domain&target=x", "r2"]


def test_relations_are_text_lines_out_then_in_by_kind():
    body = {"kind": "table", "relations": {
        "out": {"has": {"rows": [{"id": "", "kind": "symbol", "label": "<img onerror=a()>"}, {"id": "k", "kind": "table", "label": "items"}], "more": 3}},
        "in": {"stores": {"rows": [{"id": "", "kind": "symbol", "label": "Repo"}], "more": 0}, "maps": {"rows": [], "more": 0}}}}
    got = js(GM, "panelRows(args).filter((r) => /^(Out|In) /.test(r[0]))", body)
    assert got == [["Out · has", "symbol <img onerror=a()>; table items; and 3 more"], ["In · stores", "symbol Repo"]]
    assert js(GM, "panelRows(args).filter((r) => /^(Out|In) /.test(r[0]))", {"kind": "file", "relations": None}) == []
    assert js(GM, "panelRows(args).filter((r) => /^(Out|In) /.test(r[0]))", {"kind": "file"}) == []


def test_the_relations_panel_sets_every_label_as_text():
    body = {"kind": "state", "path": "", "line": 0, "repo": "", "indexed": {}, "degree": {}, "confidence": {},
            "relations": {"out": {}, "in": {"stores": {"rows": [{"id": "", "kind": "symbol", "label": "<img onerror=a()>"}], "more": 0}}}}
    got = js_async(GM, GRAPH_DOM + """api = async () => args; const host = made('div'); graphLive = null;
      showPanel({id: 'n0', key: 'r1:state:s', kind: 'state', label: 's', attrs: {}}, host).then(() => texts(host).filter((t) => t.includes('onerror')))""", body)
    assert got == ["symbol <img onerror=a()>"]


def test_the_cap_line_names_the_clusters_that_dropped_nodes_in_the_page():
    got = js(GM, "capLine(args)", {"more": 7, "more_plus": False, "clusters": [{"label": "p0/q", "more": 3}, {"label": "p1", "more": 0}, {"label": "r", "more": 4}]})
    assert got == "7 more not drawn (p0/q: 3, r: 4)"


def test_the_colour_choices_gain_source_and_the_domain_view_reads_the_entities_list():
    assert js(GM, "[GRAPH_VIEWS, GRAPH_LISTS.domain, GRAPH_COLOURS, GRAPH_VIEW_LABEL.domain, GRAPH_PICKER_LABEL.domain]", None) == [
        ["repos", "module", "flow-out", "flow-in", "domain", "card", "trace"], "entities",
        ["kind", "repository", "directory", "cluster", "source", "language", "pack", "indexed"], "Domain", "Entity"]


def test_graph_cluster_facet_is_filled_once_the_repos_answer_arrives():
    node = {"id": "n0", "key": "", "kind": "repo", "label": "web", "layer": 0, "order": 0, "group": "", "current": False,
            "degree": 1, "cluster": "c1", "seed": [0, 0], "attrs": {"id": "r1"}}
    answer = {"view": "repos", "nodes": [node], "edges": [], "more": 0, "more_plus": False, "clusters": [], "mermaid": "", "indexed": [], "groups": []}
    repos = {"list": "repos", "groups": [{"label": "Repositories", "rows": [{"id": "r1", "key": "", "label": "web", "kind": "repo"}]}], "more": 0}
    got = js_async(GR, GRAPH_DOM + """var out = made('div'), bar = made('div'), seen = []; $ = (id) => (id === 'graph-bar' ? bar : out); history = {replaceState() {}};
      drawGraph = () => {};
      api = async (path) => (path.startsWith('/api/graph/choices') ? args.repos : args.answer);
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'repos'; graphUi.workspace = true; graphUi.lists = {};
      loadGraph().then(() => walkAll(bar).filter((n) => n.tag === 'select' && n.p['aria-label'] === 'Cluster').flatMap((n) => walkAll(n).filter((o) => o.tag === 'option').map((o) => o.p.value)))""",
                   {"repos": repos, "answer": answer})
    assert "c1" in got


def test_graph_search_row_sends_the_typed_text_once():
    got = js_async(GR, GRAPH_DOM + """var calls = [], out = made('div'); $ = () => out; history = {replaceState() {}};
      drawGraph = () => {}; api = async (path, body, repo) => { calls.push([path, repo]); return {nodes: [], edges: []}; };
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'flow-in'; graphUi.lists = {};
      graphSearch('Order Service&x').then(() => [calls, graphUi.target, graphUi.search])""", None)
    assert got[0] == [["/api/graph?view=flow&target=Order+Service%26x&direction=in", "r1"]]  # today's route, the text as one parameter
    assert got[1] == "" and got[2] == "Order Service&x"  # the text is not a list value: it is not kept for the URL


def test_graph_late_answer_is_dropped():
    got = js_async(GR, GRAPH_DOM + """var out = made('div'), drawn = [], n = 0, release; $ = () => out; history = {replaceState() {}};
      const gate = new Promise((r) => { release = r; });
      drawGraph = (a) => drawn.push(a.tag);
      api = async (path) => { if (path.startsWith('/api/graph/choices')) return args;
        n++; if (n === 1) { await gate; return {tag: 'first', nodes: [], edges: []}; } return {tag: 'second', nodes: [], edges: []}; };
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'module'; graphUi.search = 'pkg';
      (async () => { const a = loadGraph(); const b = loadGraph(); await b; release(); await a; return drawn; })()""", LISTS["dirs"])
    assert got == ["second"]


def test_graph_empty_answer_says_nothing_to_draw():
    base = {"view": "module", "indexed": [], "nodes": [], "groups": [], "edges": [], "more": 0, "more_plus": False, "mermaid": "", "clusters": []}
    got = js(GM, GRAPH_DOM + "const into = made('div'); drawGraph(args, into); [texts(into), walkAll(into).filter((n) => n.tag === 'svg').length]", base)
    assert "Nothing to draw." in got[0] and got[1] == 0
    got = js(GM, GRAPH_DOM + "const into = made('div'); drawGraph(args, into); texts(into)", {**base, "more": 12, "more_plus": True})
    assert "12+ more not drawn" in got and "Nothing to draw." in got  # the cap line is capLine's, the answer's own count
    # with nodes the map itself shows the cap line, once
    node = {"id": "n0", "key": "a.py", "kind": "file", "label": "a", "layer": 0, "order": 0, "group": "", "current": False,
            "degree": 0, "cluster": "", "seed": [0, 0], "attrs": {}}
    got = js(GM, GRAPH_DOM + "const into = made('div'); drawGraph(args, into); texts(into).filter((t) => t.includes('more not drawn'))",
             {**base, "nodes": [node], "more": 3})
    assert got == ["3 more not drawn"]


def test_graph_card_is_drawn_as_a_grid_of_panels_not_one_text_block():
    rows = [{"key": f"http:GET:/r{i}", "path": "Api/Orders.cs", "line": 10 + i, "tests": 1} for i in range(30)]
    card = {"repo": "web", "commit": "abc1234", "indexed_on": "2026-12-01", "counts": {"files": 12, "routes": 30},
            "entry_points": [{"kind": "controller", "owner": "OrdersController", "path": "Api/Orders.cs", "rows": rows, "more": 0}],
            "owners_more": 0,
            "entities": [{"label": "Order", "path": "Data/Order.cs", "line": 5, "docs": ["docs/orders.md:12", "docs/api.md:3"]},
                         {"label": "Line", "path": "Data/Line.cs", "line": 9, "docs": []}], "entities_more": 0,
            "packages": ["Serilog", "Dapper"], "packages_more": 0, "tests": 7}
    got = js(GM, GRAPH_DOM + "graphUi.freshness = null; const into = made('div'); drawCard(args, into); "
                             "const all = walkAll(into); [all.map((n) => n.tag), all.map((n) => (n.p && n.p.class) || ''), "
                             "all.filter((n) => n.tag === 'h4').map((n) => n.p.text), texts(into)]", card)
    tags, classes, titles, shown = got
    assert "pre" not in tags                                              # not one monospace text block
    assert any("cardgrid" in c.split() for c in classes)                  # a grid of panels
    assert titles == ["Entry points", "Entities", "Packages", "Tests"]    # one titled panel each
    assert "docs: docs/orders.md:12, docs/api.md:3" in shown              # an entity's doc pointers are shown, separated
    assert len([t for t in shown if t.startswith("docs:")]) == 1          # an entity with no docs draws no docs line
    assert "http:GET:/r0" in shown and "http:GET:/r29" not in shown       # a controller shows its first routes, not every row


def test_graph_draws_through_the_map_in_the_layout_the_view_wants():
    nodes = [{"id": "a", "key": "k:a", "kind": "file", "label": "a", "layer": 0, "order": 0, "group": "", "current": True, "degree": 1, "cluster": "", "seed": [5, 6], "attrs": {}},
             {"id": "b", "key": "k:b", "kind": "file", "label": "b", "layer": 2, "order": 1, "group": "", "current": False, "degree": 1, "cluster": "", "seed": [9, 9], "attrs": {}}]
    edge = {"src": "a", "dst": "b", "label": "calls", "kind": "calls", "count": 1, "dashed": False, "cycle": False}
    base = {"indexed": [], "nodes": nodes, "groups": [], "edges": [edge], "more": 0, "more_plus": False, "mermaid": "flowchart LR\n", "clusters": []}
    code = GRAPH_DOM + """const into = made('div'); drawGraph(args, into);
      const at = (n) => n.attrs.transform; const gs = walkAll(into).filter((n) => n.tag === 'g' && (n.attrs['class'] || '').split(' ').includes('graph-node'));
      const lay = layeredPositions(args); const tr = (id) => 'translate(' + lay[id][0] + ' ' + lay[id][1] + ')';
      [gs.map(at), gs.map(at).every((t, i) => t === tr(args.nodes[i].id)),
       walkAll(into).filter((n) => n.tag === 'svg').length, walkAll(into).filter((n) => n.tag === 'pre').map((n) => n.p.text),
       walkAll(into).filter((n) => n.tag === 'button').map((n) => n.p.text), walkAll(into).filter((n) => n.tag === 'details').length]"""
    flow = js(GM, code, {**base, "view": "flow"})
    assert flow[1] is True and flow[2] == 1 and flow[3] == ["flowchart LR\n"] and flow[5] == 1  # layered, one svg, Mermaid in a details
    assert {"Copy SVG", "Copy Mermaid", "Download SVG", "Copy"} <= set(flow[4])
    module = js(GM, code, {**base, "view": "module"})
    assert module[1] is False  # the map layout moves nodes off the layered grid
    # "Layout: layers" on a module answer swaps in the browser, with no request
    got = js(GM, GRAPH_DOM + """api = () => { throw new Error('asked'); }; graphUi.layout = 'layers';
      const into = made('div'); drawGraph(args, into); const lay = layeredPositions(args);
      walkAll(into).filter((n) => n.tag === 'g' && (n.attrs['class'] || '').split(' ').includes('graph-node')).map((n) => n.attrs.transform) .every((t, i) => t === 'translate(' + lay[args.nodes[i].id][0] + ' ' + lay[args.nodes[i].id][1] + ')')""",
             {**base, "view": "module"})
    assert got is True
    noted = js(GM, GRAPH_DOM + """const into = made('div'); drawGraph(args, into);
      walkAll(into).filter((n) => n.p && (n.p.class || '').split(' ').includes('graph-note')).map((n) => n.p.text)""",
               {**base, "view": "repos", "note": "no service links: declare workspace.calls"})
    assert noted == ["no service links: declare workspace.calls"]


def _map_node(i, label, **kw):
    return {"id": f"n{i}", "key": f"k:{i}", "kind": "file", "label": label, "layer": 0, "order": i, "group": "", "current": False,
            "degree": 1, "cluster": "", "seed": [0, 0], "attrs": {}, **kw}


def test_map_labels_wrap_at_a_dot_and_repo_circles_grow_with_their_files():
    got = js(GM, "[wrapLabel(args[0]), wrapLabel('nospaceshere'), nodeRadius(args[1]), nodeRadius(args[2]), nodeRadius(args[3])]",
             ["agentflow.graph.walk", _map_node(1, "repo a", kind="repo", attrs={"files": 3}),
              _map_node(2, "repo b", kind="repo", attrs={"files": 3000}), _map_node(3, "f", degree=9)])
    assert got[0] == ["agentflow.", "graph.walk"] and got[1] == ["nospaceshere"]
    assert 10 <= got[2] < got[3] <= 22 and got[4] == 16


def test_uses_line_is_a_whole_positive_number_only():
    got = js(GM, "args.map((u) => usesLine({uses: u})).concat([usesLine(null), usesLine({})])",
             [0, 1, 3, -2, 1.5, "3", None])
    assert got == ["", "used in 1 place", "used in 3 places", "", "", "", "", "", ""]


def test_a_domain_entity_is_sized_by_uses_and_any_other_node_by_degree():
    def ent(u):
        return _map_node(1, "orders", kind="table", source="schema", uses=u, degree=9)
    got = js(GM, "[...args.ents.map(nodeRadius), nodeRadius(args.other), RADII]",
             {"ents": [ent(0), ent(3), ent(7), ent("x")], "other": _map_node(2, "f", uses=9, degree=0, source="")})
    radii = got[-1]
    assert got[:4] == [radii[0], radii[1], radii[2], radii[0]] and got[4] == radii[0]


def test_the_label_box_grows_by_one_line_with_uses():
    got = js(GM, "[labelBox(args[0]), labelBox(args[1]), LABEL_LINE, CHIP_CHAR]",
             [_map_node(1, "orders", kind="table", source="schema", uses=0),
              _map_node(1, "orders", kind="table", source="schema", uses=2)])
    plain, used, line, char = got
    assert used["h"] - plain["h"] == line  # same radius: uses 0 and 2 are both the smallest circle
    assert used["w"] >= len("used in 2 places") * char and used["w"] >= plain["w"]


def test_a_drawn_domain_entity_has_its_uses_line_as_text():
    def table(i, uses):
        return _map_node(i, f"t{i}", kind="table", source="schema", uses=uses, seed=[i * 60, 0])
    answer = {"view": "domain", "indexed": [], "nodes": [table(0, 3), table(1, 0)], "groups": [], "more": 0, "more_plus": False,
              "mermaid": "", "clusters": [], "edges": []}
    got = js(GM, GRAPH_DOM + """const into = made('div'); drawGraph(args, into);
      walkAll(into).filter((n) => n.tag === 'g' && (n.attrs['class'] || '').split(' ').includes('graph-node'))
        .map((g) => walkAll(g).filter((x) => x.tag === 'text').map((x) => x.textContent))""", answer)
    assert "used in 3 places" in got[0] and not any("used in" in t for t in got[1])


def test_expand_keeps_an_entitys_uses():
    old = {"view": "domain", "nodes": [_map_node(0, "orders", kind="table", source="schema", uses=4, degree=1)], "edges": [],
           "clusters": [], "more": 0, "more_plus": False}
    extra = {**old, "nodes": [_map_node(0, "orders", kind="table", source="schema", uses=0, degree=2),
                              _map_node(1, "cart", kind="state", key="k:9")]}
    got = js(GM, "const m = mergeAnswer(args.old, args.extra, {n0: [0, 0]}, 'n0'); m.answer.nodes.map((n) => [n.uses === undefined ? null : n.uses, usesLine(n)])",
             {"old": old, "extra": extra})
    assert got == [[4, "used in 4 places"], [None, ""]]


def test_map_layout_leaves_no_two_label_boxes_overlapping_and_is_deterministic():
    nodes = [_map_node(i, "repo " + "agentflow.service_name_%d_xxxxxxxx" % i, kind="repo", seed=[i % 2, 0],
                       attrs={"files": 10 ** (i % 4)}) for i in range(8)]
    edges = [{"src": f"n{i}", "dst": f"n{i + 1}", "label": "http", "kind": "link", "count": 1, "dashed": False, "cycle": False}
             for i in range(7)]
    got = js(GM, """const a = mapLayout(args, 200), b = mapLayout(args, 200); const ids = args.nodes.map((n) => n.id);
      const box = (nd) => { const q = labelBox(nd), p = a[nd.id]; return {x: p[0] + q.x, y: p[1] + q.y, w: q.w, h: q.h}; };
      let hits = 0; for (let i = 0; i < ids.length; i++) for (let j = i + 1; j < ids.length; j++)
        if (rectsMeet(box(args.nodes[i]), box(args.nodes[j]))) hits++;
      [JSON.stringify(a) === JSON.stringify(b), hits]""", {"nodes": nodes, "edges": edges})
    assert got == [True, 0]


def test_chip_placement_clears_both_circles_and_the_chips_do_not_overlap():
    got = js(GM, """const pa = [0, 0], pb = [args[0], 0];
      const s = chipPlacement(['http', 'grpc, message', '~ module'], pa, pb, 22, 16, []);
      const bad = s.rects.some((r) => rectMeetsCircle(r, 0, 0, 22) || rectMeetsCircle(r, pb[0], 0, 16));
      let overlap = 0; for (let i = 0; i < s.rects.length; i++) for (let j = i + 1; j < s.rects.length; j++) if (rectsMeet(s.rects[i], s.rects[j])) overlap++;
      [bad, overlap, JSON.stringify(s) === JSON.stringify(chipPlacement(['http', 'grpc, message', '~ module'], pa, pb, 22, 16, []))]""",
             [90])
    assert got == [False, 0, True]


def test_chip_placement_returns_null_when_every_spot_meets_an_obstacle():
    # A chip with no clear spot must not be drawn on top of another chip or node: the caller hides it until hover.
    got = js(GM, """const wall = {x: -1000, y: -1000, w: 2000, h: 2000};
      const none = chipPlacement(['http'], [0, 0], [args[0], 0], 22, 16, [wall]);
      const free = chipPlacement(['http'], [0, 0], [args[0], 0], 22, 16, []);
      [none, free !== null && free.rects.length]""", [200])
    assert got == [None, 1]


def test_graph_colour_by_directory_and_cluster_ask_again_kind_and_repository_do_not():
    got = js_async(GR, GRAPH_DOM + """var calls = 0, shown = [], out = made('div'); $ = () => out; history = {replaceState() {}};
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'module'; graphUi.target = 'pkg/';
      graphUi.lists = {dirs: args}; graphUi.answer = {nodes: [], edges: []};
      loadGraph = async () => { calls++; };
      const seen = []; const pick = (mode) => { chooseColour(mode); seen.push([graphUi.colour, graphUi.cluster, calls]); };
      pick('cluster'); pick('directory'); pick('kind'); pick('repository'); pick('bogus'); seen""", LISTS["dirs"])
    assert got == [["cluster", "links", 1], ["directory", "", 2], ["kind", "", 2], ["repository", "", 2], ["repository", "", 2]]


def test_graph_workspace_slice_filters_the_repos_answer_and_adds_neighbours():
    def repo(i):
        return {"id": f"n{i}", "key": "", "kind": "repo", "label": f"r{i}", "layer": 0, "order": i, "group": "", "current": False,
                "degree": 1, "cluster": "", "seed": [0, 0], "attrs": {"id": f"r{i}"}}
    answer = {"view": "repos", "nodes": [repo(i) for i in range(4)], "more": 0, "more_plus": False, "clusters": [],
              "edges": [{"src": "n0", "dst": "n1", "label": "package", "kind": "link", "count": 1, "dashed": False, "cycle": False},
                        {"src": "n1", "dst": "n2", "label": "package", "kind": "link", "count": 1, "dashed": False, "cycle": False}]}
    def ids(chosen, near):
        out = js(GM, "const s = workspaceSlice(args.a, args.chosen, args.near); [s.answer.nodes.map((n) => n.id), s.answer.edges.map((e) => e.src + e.dst), s.faint]",
                 {"a": answer, "chosen": chosen, "near": near})
        return out
    assert ids([], False) == [["n0", "n1", "n2", "n3"], ["n0n1", "n1n2"], []]  # nothing chosen: all are drawn
    assert ids(["r1"], False) == [["n1"], [], []]  # the chosen repositories only, and only the edges between them
    assert ids(["r0", "r1"], False) == [["n0", "n1"], ["n0n1"], []]
    assert ids(["r1"], True) == [["n0", "n1", "n2"], ["n0n1", "n1n2"], ["n0", "n2"]]  # one edge away, drawn faint; n3 is two away from nothing
    assert ids(["gone"], False) == [[], [], []]


def test_graph_workspace_neighbours_are_drawn_faint():
    def repo(i):
        return {"id": f"n{i}", "key": "", "kind": "repo", "label": f"r{i}", "layer": 0, "order": i, "group": "", "current": False,
                "degree": 1, "cluster": "", "seed": [i * 40, 0], "attrs": {"id": f"r{i}"}}
    answer = {"view": "repos", "indexed": [], "nodes": [repo(i) for i in range(3)], "groups": [], "more": 0, "more_plus": False, "mermaid": "",
              "clusters": [], "edges": [{"src": "n0", "dst": "n1", "label": "package", "kind": "link", "count": 1, "dashed": False, "cycle": False},
                                        {"src": "n1", "dst": "n2", "label": "package", "kind": "link", "count": 1, "dashed": False, "cycle": False}]}
    got = js(GM, GRAPH_DOM + """graphUi.repos = ['r0']; graphUi.neighbours = true;
      const into = made('div'); drawGraph(args, into);
      walkAll(into).filter((n) => n.tag === 'g' && (n.attrs['class'] || '').split(' ').includes('graph-node')).map((g) => [...g.classes].includes('faint'))""", answer)
    assert got == [False, True]  # r0 is chosen, r1 is one edge away, r2 is not drawn


def test_graph_click_and_candidate_ask_as_a_search_in_the_flow_out_view():
    got = js_async(GR, GRAPH_DOM + """var asked = 0; $ = () => null; loadGraph = async () => { asked++; };
      graphUi.view = 'module'; graphUi.target = 'pkg/';
      graphGo({view: 'flow', target: 'http:GET:/x'});
      [graphUi.view, graphUi.search, graphUi.target, graphUi.layout, asked]""", None)
    assert got == ["flow-out", "http:GET:/x", "", "auto", 1]


def test_graph_trace_tab_draws_through_the_map():
    nodes = [{"id": "a", "key": "", "kind": "item", "label": "<i>", "layer": 1, "order": 0, "group": "", "current": False, "degree": 1, "cluster": "", "seed": [0, 0], "attrs": {}},
             {"id": "b", "key": "", "kind": "run", "label": "r", "layer": 2, "order": 1, "group": "", "current": False, "degree": 1, "cluster": "", "seed": [0, 0], "attrs": {}}]
    data = {"view": "trace", "indexed": [], "nodes": nodes, "groups": [], "more": 0, "more_plus": False, "mermaid": "", "clusters": [],
            "edges": [{"src": "a", "dst": "b", "label": "", "kind": "references", "count": 1, "dashed": False, "cycle": False}]}
    got = js(GM, GRAPH_DOM + """const n = traceNode(args); const all = walkAll(n);
      const lay = layeredPositions(args);
      const gs = all.filter((x) => x.tag === 'g' && (x.attrs['class'] || '').split(' ').includes('graph-node'));
      [all.filter((x) => x.tag === 'svg').length, gs.map((g) => g.attrs.transform), ['a', 'b'].map((id) => 'translate(' + lay[id][0] + ' ' + lay[id][1] + ')'),
       all.filter((x) => x.tag === 'text').map((x) => x.textContent), all.some((x) => x.tag === 'rect' && x.attrs.width === '160')]""", data)
    assert got[0] == 1 and got[1] == got[2]  # the layered positions, not the map's
    assert "<i>" in got[3] and got[4] is False  # a label is text; no old boxes


def test_graph_source_scan():
    for name in ("graph.js", "graph_map.js"):
        text = (ENGINE / "dashboard_ui" / name).read_text()
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            assert banned not in text, (name, banned)
        for call in re.findall(r"setAttribute\(([^,)]*)", text):
            assert re.fullmatch(r'"[A-Za-z0-9:-]+"', call.strip()), (name, call)  # an attribute name is a literal, never built from data


def test_graph_click_routes():
    nodes = [{"kind": kind, "key": "k"} for kind in ("file", "doc", "package", "symbol", "route", "item", "run", "pr", "repo", "link",
                                                     "section", "requirement", "more")]
    got = js(["graph.js"], "args.map(graphClick)", [*nodes, {"kind": "file", "key": ""}, {"kind": "symbol"}])
    assert got == [{"view": "module", "target": "k"}] * 3 + [{"view": "flow", "target": "k"}] * 2 + [{"view": "trace", "target": "k"}] + \
        [None] * 9


NODE_BODY = {"id": "r1:symbol:a.py#S", "kind": "route", "label": "<b>S</b>", "path": "a.py", "line": 12, "key": "http:GET:/x", "signature": "",
             "repo": "", "indexed": {"repo": "web", "commit": "abc1234", "indexed_on": "2026-12-01"},
             "degree": {"in": {"calls": 3}, "out": {"handled_by": 1}}, "confidence": {"exact": 3, "heuristic": 1},
             "route": {"method": "GET", "template": "/x"}}


def test_panel_rows_are_text():
    body = {**NODE_BODY, "label": "<img onerror=x>", "path": "<b>a.py</b>"}
    rows = js(GM, GRAPH_DOM + "const rows = panelRows(args); [rows, rows.every((r) => typeof r[0] === 'string' && typeof r[1] === 'string')]", body)
    assert rows_to_dict(rows[0]) == {"Kind": "route", "Location": "<b>a.py</b>:12", "Repository": "this repository", "Indexed": "abc1234 on 2026-12-01",
                                     "Edges in": "calls 3", "Edges out": "handled_by 1", "Confidence": "exact 3, heuristic 1",
                                     "Method": "GET", "Template": "/x"}
    many = {**NODE_BODY, "degree": {"in": {"imports": 2, "calls": 3, "tests": 0}, "out": {}}}
    assert rows_to_dict(js(GM, "panelRows(args)", many))["Edges in"] == "calls 3 \u00b7 imports 2"  # one row a side, a zero count left out
    assert "Edges out" not in rows_to_dict(js(GM, "panelRows(args)", many))
    assert rows[1] is True
    # no innerHTML write over the DOM stub (it throws), and a path with no line is only the path
    got = js(GM, GRAPH_DOM + "const host = made('div'); showPanel(args.node, host, null); texts(host)", {"node": {"id": "n", "kind": "more", "key": "", "label": "<i>3 more</i>"}})
    assert "<i>3 more</i>" in got
    assert js(GM, "panelRows(args).find((r) => r[0] === 'Location')[1]", {**NODE_BODY, "line": 0}) == "a.py"
    assert js(GM, "panelRows(args).find((r) => r[0] === 'Repository')[1]", {**NODE_BODY, "repo": "other"}) == "other"


def rows_to_dict(rows):
    out = {}
    for label, value in rows:
        out.setdefault(label, value)
    return out


def test_panel_actions_route_by_kind():
    got = js(GM, """const n = (kind, key = 'k') => ({kind, key, id: 'x'});
      const acts = (kind, key) => panelActions(n(kind, key), [], []);
      ({file: acts('file'), doc: acts('doc'), package: acts('package'), symbol: acts('symbol'), route: acts('route'), item: acts('item'),
        more: acts('more'), call: acts('call'), nokey: acts('file', ''), run: acts('run'),
        queries: acts('symbol').concat(acts('file'), acts('route'), acts('item')).filter((a) => a.go.view).map((a) => graphApiQuery({...a.go, target: a.go.target}))})""", None)
    labels = {k: [a["label"] for a in v] for k, v in got.items() if k != "queries"}
    assert labels["file"] == labels["doc"] == labels["package"] == ["Module map", "Copy key", "Expand"]
    assert labels["symbol"] == ["Flow out", "Flow in", "Copy key", "Expand"]
    assert labels["route"] == ["Flow out", "Copy key", "Expand"]
    assert labels["item"] == ["Trace", "Copy key", "Expand"]
    assert labels["more"] == labels["call"] == labels["nokey"] == []
    assert labels["run"] == ["Copy key", "Expand"]  # a keyed node of any other kind can still be copied and expanded
    assert got["file"][0]["go"] == {"view": "module", "target": "k"}
    assert got["symbol"][1]["go"] == {"view": "flow-in", "target": "k"}
    assert got["queries"] == ["view=flow&target=k", "view=flow&target=k&direction=in", "view=module&target=k", "view=flow&target=k", "view=trace&target=k"]


def test_repo_actions_are_disabled_with_the_reason():
    node = {"kind": "repo", "key": "", "id": "repo:web", "attrs": {"id": "web"}}
    got = js(GM, "[panelActions(args, ['web'], ['web']), panelActions(args, [{id: 'web', name: 'w'}], []), panelActions(args, [], ['web']), panelActions(args, [], [])]", node)
    assert [a["label"] for a in got[0]] == ["Open", "Card", "Module map", "Flows"]
    assert all("disabled" not in a and a["go"] for a in got[0]) and all("disabled" not in a for a in got[1])
    assert {a["disabled"] for a in got[2]} == {"graph.enabled is off"} and len(got[2]) == 4
    assert {a["disabled"] for a in got[3]} == {"not set up here"} and len(got[3]) == 4
    assert js(GM, "NOT_SERVED", None) == {"not_set_up": "not set up here", "graph_off": "graph.enabled is off"}


def test_attr_rows_are_readable():
    repo = {"kind": "repo", "attrs": {"routes": 2, "id": "web", "has_pack": True, "files": 9, "links_http": 1, "links_module": 174,
                                      "links_proto": 0, "commit": "ba534477", "indexed_on": "2026-12-06", "language": "csharp", "extra": "x",
                                      "role": "service"}}
    assert js(GM, "attrRows(args)", repo) == [["Role", "service"], ["Language", "csharp"], ["Files", "9"], ["Routes", "2"], ["Pack", "yes"],
                                              ["Indexed", "ba534477 on 2026-12-06"], ["Links", "module 174 \u00b7 http 1"]]
    bare = {"kind": "repo", "attrs": {"id": "web", "has_pack": False, "links_package": 0}}
    assert js(GM, "attrRows(args)", bare) == [["Role", "no role"], ["Pack", "no, read from git"], ["Links", "none"]]  # the id is the key line, not a row
    link = {"kind": "link", "attrs": {"rows": 4, "provider": "api", "grain": "http", "consumer_path": "a.py", "line": 7, "package_path": ""}}
    assert js(GM, "attrRows(args)", link) == [["Provider", "api"], ["Grain", "http"], ["Consumer path", "a.py:7"], ["Rows", "4"]]
    assert js(GM, "attrRows(args)", {"kind": "file", "attrs": {"id": "x"}}) == []


def test_edge_chip_text_from_grains():
    got = js(GM, "args.map(edgeChipText)", [
        {"label": "module x400, package x1", "grains": {"package": 1, "module": 400}},
        {"label": "http x9", "grains": {"http": 9, "bogus": 2, "grpc": 1.5, "proto": "3", "message": 0}},
        {"label": "fallback", "grains": {"__proto__": 3}}, {"label": "arr", "grains": [1]},
        {"label": "nul", "grains": None}, {"label": "imports"}])
    assert got == ["module ×400 · package ×1", "http ×9", "fallback", "arr", "nul", "imports"]
    # bundleEdges' chip label uses it, and a dashed chip in a solid bundle keeps the "~ " mark
    bundled = js(GM, "const b = bundleEdges(args)[0]; [b.chips.map((c) => c.label), b.dashed]", [
        {"src": "a", "dst": "b", "kind": "link", "label": "http x2", "count": 2, "grains": {"http": 2}},
        {"src": "a", "dst": "b", "kind": "imports", "label": "imports", "count": 1, "dashed": True}])
    assert bundled == [["imports", "http ×2"], False]


def test_role_key_colour_and_class():
    roles = ["service", "web", "library", "contracts", "deploy"]
    nodes = [{"kind": "repo", "attrs": {"role": r}} for r in roles]
    got = js(GM, """[args.nodes.map((n) => colourKey(n, "kind")), args.roles.map((r, i) => mapClassFor("kind", r, []) === MAP_CLASSES[i]),
                    args.nodes.map(roleKey)]""", {"nodes": nodes, "roles": roles})
    assert got == [roles, [True] * 5, roles]
    odd = [{"kind": "repo", "attrs": {"role": ""}}, {"kind": "repo", "attrs": {"role": "toString"}}, {"kind": "repo", "attrs": {"role": 7}},
           {"kind": "repo", "attrs": {}}, {"kind": "repo"}, {"kind": "repo", "attrs": {"role": "__proto__"}}]
    got = js(GM, """[args.map((n) => colourKey(n, "kind")), args.map((n) => mapClassFor("kind", colourKey(n, "kind"), [])), NO_ROLE]""", odd)
    assert got == [["no role"] * 6, ["graph-c-none"] * 6, "no role"]
    # a non-repo node keeps its kind, a sibling repository's node keeps "link", and other modes are as they were
    got = js(GM, "args.map((n) => colourKey(n, 'kind'))", [
        {"kind": "file", "attrs": {"role": "web"}}, {"kind": "repo", "repo": "other", "attrs": {"role": "web"}}])
    assert got == ["file", "link"]
    assert js(GM, "colourKey(args, 'language')", {"kind": "repo", "attrs": {"role": "web", "language": "go"}}) == "go"


def test_repo_badge_from_fixed_table():
    cases = {"csharp": "C#", "typescript": "TS", "tsx": "TS", "javascript": "JS", "python": "Py", "go": "Go", "java": "Jv",
             "rust": "", "": "", "constructor": "", "__proto__": ""}
    nodes = [{"kind": "repo", "attrs": {"language": lang}} for lang in cases]
    assert js(GM, "args.map(repoBadge)", nodes) == list(cases.values())
    assert js(GM, "repoBadge(args)", {"kind": "file", "attrs": {"language": "python"}}) == ""
    assert js(GM, "repoBadge(args)", {"kind": "repo"}) == ""


def _repo_node(i, role, language, **extra):
    attrs = {"id": "r%d" % i, "files": 20}
    if role is not None:
        attrs["role"] = role
    if language is not None:
        attrs["language"] = language
    return {"id": "n%d" % i, "key": "", "kind": "repo", "label": "repo r%d" % i, "layer": 0, "order": i, "group": "", "current": False,
            "degree": 0, "cluster": "", "seed": [i * 10, 0], "attrs": attrs, **extra}


def _repos_answer(nodes):
    return {"view": "repos", "indexed": [], "nodes": nodes, "groups": [], "edges": [], "more": 0, "more_plus": False,
            "mermaid": "flowchart LR\n", "clusters": []}


def test_hiding_a_role_hides_only_those_repositories():
    answer = _repos_answer([_repo_node(0, "service", "csharp"), _repo_node(1, "web", "tsx"), _repo_node(2, "", "go"),
                            _repo_node(3, None, None), {"id": "n4", "kind": "file", "label": "f", "attrs": {"role": "service"}},
                            _repo_node(5, "service", "python", repo="sib")])
    got = js(GM, "[visibleIds(args, ['service']), visibleIds(args, ['no role']), visibleIds(args, ['repo']), visibleIds(args, [])]", answer)
    # the node of a sibling repository (a `repo` field) and a non-repo node are never hidden by a role
    assert got == [["n1", "n2", "n3", "n4", "n5"], ["n0", "n1", "n4", "n5"], ["n4"], ["n0", "n1", "n2", "n3", "n4", "n5"]]


def test_repos_legend_lists_roles_in_order_and_draws_badges():
    nodes = [_repo_node(0, "web", "csharp"), _repo_node(1, "", "rust"), _repo_node(2, "service", "tsx"), _repo_node(3, "web", "python")]
    got = js(GM, GRAPH_DOM + """const into = made('div'); drawGraph(args, into);
      const items = walkAll(into).filter((x) => x.tag === 'g' && (x.attrs['class'] || '').split(' ').includes('graph-legend-item'));
      const badges = walkAll(into).filter((x) => x.tag === 'text' && (x.attrs['class'] || '') === 'graph-badge');
      [items.map((g) => walkAll(g).filter((x) => x.tag === 'text').map((x) => x.textContent).join('')),
       items.map((g) => walkAll(g).find((x) => x.tag === 'circle').attrs['class']),
       badges.map((b) => b.textContent),
       walkAll(into).filter((x) => x.tag === 'g' && (x.attrs['class'] || '').split(' ').includes('graph-node')).map((g) =>
         walkAll(g).filter((x) => x.tag === 'text' && x.attrs['class'] === 'graph-badge').length)]""", _repos_answer(nodes))
    assert got[0] == ["service", "web", "no role"]
    assert got[1] == ["graph-dot graph-c0", "graph-dot graph-c1", "graph-dot graph-c-none"]
    assert got[2] == ["C#", "TS", "Py"]
    assert got[3] == [1, 0, 1, 1]  # the rust repository has no badge


def test_node_labels_drop_the_kind_they_start_with():
    got = js(GM, "args.map(mapLabel)", [{"kind": "repo", "label": "repo Tiva.Core"}, {"kind": "file", "label": "file a b.py"},
                                        {"kind": "symbol", "label": "repo x"}, {"kind": "repo", "label": "repo"}, {"label": None}])
    assert got == ["Tiva.Core", "a b.py", "repo x", "repo", ""]


def test_node_relations_list_the_drawn_edges_out_then_in():
    answer = {"nodes": [{"id": "a", "kind": "repo", "label": "repo A"}, {"id": "b", "kind": "repo", "label": "repo B"},
                        {"id": "c", "kind": "repo", "label": "repo C"}],
              "edges": [{"src": "c", "dst": "a", "label": "module x3", "kind": "link"}, {"src": "a", "dst": "b", "label": "", "kind": "link"},
                        {"src": "a", "dst": "gone", "label": "x", "kind": "link"}]}
    got = js(GM, "nodeRelations(args, {id: 'a'}).map((r) => [r.dir, r.label, r.other.id])", answer)
    assert got == [["out", "link", "b"], ["in", "module x3", "c"]]  # an edge to a node not drawn is no relation


def test_panel_reads_the_node_route_for_a_keyed_node():
    got = js_async(GM, GRAPH_DOM + """var paths = []; api = async (path) => { paths.push(path); return args; };
      (async () => { const host = made('div');
      await showPanel({id: 'n1', key: 'r1:symbol:a b.py#S', kind: 'symbol', label: 'S'}, host);
      await showPanel({id: 'repo:web', key: '', kind: 'repo', label: 'web', attrs: {id: 'web', files: 3}}, host);
      return [paths, texts(host)]; })()""", NODE_BODY)
    assert got[0] == ["/api/graph/node?id=r1%3Asymbol%3Aa+b.py%23S"]  # once, for the keyed node; the repo node asks nothing
    assert "Files" in got[1] and any("3" == t for t in got[1])


def test_flow_panel_lists_tests():
    got = js(GM, "flowTestLines(args)", {"view": "flow", "tests": ["t.py:3"], "tests_total": 4})
    assert got == ["4 tests reach this flow", "t.py:3"]
    assert js(GM, "flowTestLines(args)", {"view": "flow", "tests": ["t.py:3"], "tests_total": 1}) == ["1 test reaches this flow", "t.py:3"]
    assert js(GM, "flowTestLines(args)", {"view": "flow", "tests": [], "tests_total": 0}) == ["No test reaches this flow"]
    assert js(GM, "flowTestLines(args)", {"view": "module", "tests": ["t.py:3"], "tests_total": 4}) == []
    # drawn as text beside the map
    answer = {"view": "flow", "indexed": [], "nodes": boxes_nodes(2), "edges": [], "clusters": [], "groups": [], "more": 0, "more_plus": False,
              "mermaid": "", "tests": ["<b>t.py:3</b>"], "tests_total": 4}
    drawn = js(GM, GRAPH_DOM + "const into = made('div'); drawGraph(args, into); texts(into)", answer)
    assert "4 tests reach this flow" in drawn and "<b>t.py:3</b>" in drawn


def boxes_nodes(count, key="k"):
    return [{"id": f"n{i}", "key": f"{key}{i}", "kind": "symbol", "label": f"f{i}", "layer": i % 3, "order": i // 3, "group": "", "current": False,
             "degree": 0, "cluster": "", "seed": [i * 10, 0], "attrs": {}} for i in range(count)]


def test_expand_merges_and_refuses_past_the_cap():
    base = {"view": "flow", "indexed": [], "nodes": boxes_nodes(2), "edges": [{"src": "n0", "dst": "n1", "label": "", "kind": "calls", "count": 1, "dashed": False, "cycle": False}],
            "clusters": [], "groups": [], "more": 0, "more_plus": False, "mermaid": ""}
    extra = {**base, "nodes": [*boxes_nodes(2)[:1], {**boxes_nodes(3, "z")[2], "id": "e1"}],
             "edges": [{"src": "n0", "dst": "e1", "label": "", "kind": "calls", "count": 1, "dashed": False, "cycle": False}]}
    got = js_async(GM, GRAPH_DOM + """var paths = []; api = async (path) => { paths.push(path); return args.extra; };
      graphUi.repo = 'r1'; graphUi.answer = args.base; (async () => { const into = made('div'); drawGraph(args.base, into);
      const before = {...graphLive.view.positions};
      await graphExpand(graphLive.answer.nodes[0]);
      const ids = graphUi.answer.nodes.map((nd) => nd.id);
      return [paths, ids, ids.filter((id) => id in before).every((id) => graphLive.view.positions[id][0] === before[id][0] && graphLive.view.positions[id][1] === before[id][1]),
       Object.keys(graphLive.view.positions).length]; })()""", {"base": base, "extra": extra})
    assert got[0] == ["/api/graph?view=neighbours&target=k0"]
    assert len(got[1]) == 3 and got[1][:2] == ["n0", "n1"]
    assert got[2] is True and got[3] == 3
    # a 299-node map and two new nodes: refused, the map is as it was
    big = {**base, "nodes": boxes_nodes(299), "edges": []}
    more = {**base, "nodes": [{**boxes_nodes(1)[0], "key": "new1", "id": "a"}, {**boxes_nodes(1)[0], "key": "new2", "id": "b"}],
            "edges": []}
    refused = js_async(GM, GRAPH_DOM + """api = async () => args.extra; graphUi.answer = args.base; (async () => { const into = made('div'); drawGraph(args.base, into);
      const nodes = graphUi.answer.nodes; await graphExpand(nodes[0]);
      return [graphUi.answer.nodes === nodes, graphUi.answer.nodes.length, texts(graphLive.panel)]; })()""", {"base": big, "extra": more})
    assert refused[0] is True and refused[1] == 299
    assert "Expanding this node would draw more than 300 nodes. Open its own view instead." in refused[2]


def test_expand_in_layers_puts_a_colliding_new_node_clear_of_the_old_ones():
    base = {"view": "flow", "indexed": [], "nodes": boxes_nodes(2), "edges": [], "clusters": [], "groups": [], "more": 0, "more_plus": False, "mermaid": ""}
    # the new node's own layer and order (1, 0) are n1's: relative to the neighbours answer, not to this map
    clash = {**boxes_nodes(1, "z")[0], "id": "e1", "layer": 1, "order": 0}
    extra = {**base, "nodes": [boxes_nodes(2)[0], clash], "edges": []}
    got = js_async(GM, GRAPH_DOM + """api = async () => args.extra; graphUi.answer = args.base; (async () => { const into = made('div'); drawGraph(args.base, into);
      await graphExpand(graphLive.answer.nodes[0]);
      const at = graphLive.view.positions; const spots = Object.values(at).map((p) => p.join(','));
      return [Object.keys(at).length, new Set(spots).size]; })()""", {"base": base, "extra": extra})
    assert got == [3, 3]


def test_expand_on_the_map_pins_the_old_nodes_and_starts_the_new_one_beside_the_expanded_node():
    base = {"view": "module", "indexed": [], "nodes": boxes_nodes(3), "clusters": [], "groups": [], "more": 0, "more_plus": False, "mermaid": "",
            "edges": [{"src": "n0", "dst": "n1", "label": "", "kind": "imports", "count": 1, "dashed": False, "cycle": False},
                      {"src": "n1", "dst": "n2", "label": "", "kind": "imports", "count": 1, "dashed": False, "cycle": False}]}
    twin = {**boxes_nodes(2)[1], "id": "t", "seed": [0, 0]}
    new = {**boxes_nodes(1, "z")[0], "id": "e1", "seed": [60, 0]}
    extra = {**base, "nodes": [twin, new], "edges": [{"src": "t", "dst": "e1", "label": "", "kind": "imports", "count": 1, "dashed": False, "cycle": False}]}
    got = js_async(GM, GRAPH_DOM + """api = async () => args.extra; graphUi.answer = args.base; graphUi.layout = 'map';
      (async () => { const into = made('div'); drawGraph(args.base, into);
      const before = JSON.parse(JSON.stringify(graphLive.view.positions)); const layout = graphLive.layout;
      await graphExpand(graphLive.answer.nodes[1]);
      const at = graphLive.view.positions; const fresh = graphLive.answer.nodes.find((nd) => !(nd.id in before));
      return [layout, ['n0', 'n1', 'n2'].every((id) => at[id][0] === before[id][0] && at[id][1] === before[id][1]),
              Math.hypot(at[fresh.id][0] - before.n1[0], at[fresh.id][1] - before.n1[1])]; })()""", {"base": base, "extra": extra})
    assert got[0] == "map" and got[1] is True  # the old nodes stay where they were
    assert 0 < got[2] < 200  # the new one settled near n1, not at the origin or the map's edge


def test_graph_js_sibling_node_is_not_clickable():
    answer = {"view": "flow", "indexed": [], "groups": [], "edges": [], "more": 0, "more_plus": False, "mermaid": "",
              "nodes": [{"id": "n0", "key": "r:route:a.cs#msg:x", "kind": "route", "label": "route msg:x", "layer": 0, "order": 0,
                         "group": "", "current": False, "repo": ""},
                        {"id": "n1", "key": "r:route:b.cs#msg:x", "kind": "route", "label": "[backend] route msg:x", "layer": 1,
                         "order": 0, "group": "", "current": False, "repo": "backend"}]}
    assert js(GM, "args.map(graphClick)", answer["nodes"]) == [{"view": "flow", "target": "r:route:a.cs#msg:x"}, None]
    got = js(GM, GRAPH_DOM + "const into = made('div'); drawGraph(args, into); "
             "walkAll(into).filter((n) => n.tag === 'g' && /^graph-node( |$)/.test(String(n.attrs.class || ''))).map((n) => n.attrs.class)", answer)
    assert got == ["graph-node clickable", "graph-node"]  # a sibling repository's node routes no click
    # coloured as a link node is (K9d), and by its own repository; no panel action for a key that means nothing here
    assert js(GM, "[colourKey(args[1], 'kind'), colourKey(args[1], 'repository'), colourKey(args[0], 'kind')]", answer["nodes"]) == [
        "link", "backend", "route"]
    assert js(GM, "panelActions(args, [], [])", answer["nodes"][1]) == []


def test_graph_candidates_are_buttons():
    answer = {"candidates": ["web:file:a.py", "web:file:b.py"]}
    got = js(GM, GRAPH_DOM + """var sent = []; graphGo = (query) => sent.push(query); graphUi.view = 'flow';
      const into = made('div'); drawGraph(args, into);
      const buttons = walkAll(into).filter((n) => n.tag === 'button'); buttons[1].on.click();
      [buttons.map((n) => n.p.text), sent, walkAll(into).filter((n) => n.tag === 'svg').length]""", answer)
    assert got == [["web:file:a.py", "web:file:b.py"], [{"view": "flow", "target": "web:file:b.py"}], 0]


def test_run_trace_tab_shows_note_and_indexed():
    assert js([VIEWS_STUB, "run.js"], "[RUN_TABS.includes('trace'), RUN_TAB_LABEL.trace]", None) == [True, "Trace"]
    empty = {"view": "trace", "indexed": [{"repo": "web", "commit": "abc1234", "indexed_on": "2026-12-01"}], "nodes": [], "groups": [],
             "edges": [], "more": 0, "more_plus": False, "mermaid": "", "clusters": [], "note": "This run's item is not in the index."}
    got = js(GM, GRAPH_DOM + "const n = traceNode(args); [texts(n), walkAll(n).filter((x) => x.tag === 'svg').length]", empty)
    assert any("This run's item is not in the index." in t for t in got[0])
    assert any("abc1234" in t and "2026-12-01" in t for t in got[0]) and got[1] == 0  # no nodes: no drawing
    full = {**empty, "nodes": [{"id": "n0", "key": "", "kind": "item", "label": "web", "layer": 1, "order": 0, "group": "", "current": True, "degree": 0, "cluster": "", "seed": [0, 0], "attrs": {}}]}
    assert js(GM, GRAPH_DOM + "walkAll(traceNode(args)).filter((x) => x.tag === 'svg').length", full) == 1
    # the tab asks for the run's trace once, keeps it, and redraws only while it is the open tab
    seen = js_async(GM, GRAPH_DOM + """var paths = [], drawn = 0; runPath = (id) => '/api/runs/' + id;
      api = async (path) => { paths.push(path); return args; }; renderRun = () => { drawn++; };
      ui = {run: {id: 'r1', tab: 'trace', detail: {run_id: 'r1'}}};
      loadRunTrace('r1').then(() => [paths, ui.trace.runId, ui.trace.data.note, drawn])""", empty)
    assert seen == [["/api/runs/r1/trace"], "r1", "This run's item is not in the index.", 1]


def test_the_inbox_card_draws_each_precedent_line_as_text():
    item = {"precedents": [{"question": "q1", "lines": ["Precedent: option B, <b>run</b>", "> x", "Model's reason: y"]}]}
    node = js(["inbox.js"], FAKE_EL + "inboxPrecedents(args)", item)
    (one,) = node["c"]
    assert one["p"]["data-question"] == "q1"
    rows = one["c"]
    assert [r["p"]["text"] for r in rows] == ["Precedent: option B, <b>run</b>", "> x", "Model's reason: y"]
    assert all("innerHTML" not in r["p"] for r in rows)
    assert js(["inbox.js"], FAKE_EL + "inboxPrecedents(args)", {"precedents": []}) is None
    assert js(["inbox.js"], FAKE_EL + "inboxPrecedents(args)", {}) is None


def test_the_gone_text_names_a_precedent_answer():
    stop = {"run_id": "r", "kind": "blocked", "key": "build/x"}
    recent = [{"run_id": "r", "key": "build/x", "phase": "build", "action": "answered", "by": "precedent",
               "ts": "2026-11-16T14:00:00+00:00"}]
    got = js(["inbox.js"], "goneText(args.item, args.recent)", {"item": stop, "recent": recent})
    assert got.startswith("Answered from a precedent at ") and "CLI" not in got


# ---- the Protected page, the YAML entry and its guard, Cmd-S and the unsaved warning (SU2)


def test_protected_rows_say_where_each_comes_from_and_how_to_change_it():
    data = {"protected": ["version", "workspace", "agents.<name> (all but models)"],
            "protected_sources": {"version": "engine", "workspace": "user"}}
    got = js([SETTINGS_STUB, "settings.js", "settings_page.js"], "protectedRows(args).map((r) => [r.key, r.from, r.chip, r.how])", data)
    assert got == [["version", "engine default", "layer", "edit .agentflow/config.yaml, commit, push"],
                   ["workspace", "your config", "user", "edit your user config by hand"],
                   ["agents.<name> (all but models)", "this pack", "pack", "edit .agentflow/config.yaml, commit, push"]]


def test_yaml_and_form_edits_block_each_other():
    got = js(SP, "[guardOf('yaml', 2, false), guardOf('yaml', 0, true), guardOf('ci', 0, true), guardOf('protected', 0, true), guardOf('ci', 1, false)]", None)
    assert got == ["form-waits", None, "text-waits", None, None]
    body = """settings.data = {sha256: 's'}; nodes['settings-yaml'].value = 'new: 1\\n';
      const a = settingsBody(); settings.yamlDirty = true; const b = settingsBody();
      settings.edits.set('k', {key: ['ci', 'poll_s'], value: 7}); [a, b, settingsBody()]"""
    assert js(PAGE, body, None) == [None, {"base_sha256": "s", "text": "new: 1\n"},
                                    {"base_sha256": "s", "changes": [{"key": ["ci", "poll_s"], "value": 7}]}]


def test_the_yaml_entry_waits_while_form_edits_do_and_a_form_section_locks_while_text_does():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      settings.edits.set(keyId(['ci', 'poll_s']), {key: ['ci', 'poll_s'], value: 7}); settings.edits.set('x', {key: ['ci', 'e'], value: 2});
      openSettings({scope: 'repo', section: 'yaml', key: null});
      const waiting = [nodes['settings-text'].hidden, texts(nodes['set-body']).some((t) => t.startsWith('2 form changes are waiting.'))];
      settings.edits.clear(); settings.yamlDirty = true; openSettings({scope: 'repo', section: 'ci', key: null});
      [waiting, nodes['settings-text'].hidden, settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0].p.disabled,
       walkAll(nodes['set-nav']).some((n) => n.p && n.p.class === 'pend')]""", _repo_data())
    assert got == [[True, True], True, True, True]  # the YAML entry carries the dot


def test_the_text_waits_banner_offers_review_and_discard_and_discard_restores_the_file():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      nodes['settings-yaml'].value = 'edited: 1\\n'; settings.yamlDirty = true;
      openSettings({scope: 'repo', section: 'ci', key: null});
      const buttons = walkAll(nodes['set-body']).filter((n) => n.tag === 'button' && n.p.class !== 'key');
      const names = buttons.map((b) => b.p.text);
      const banner = texts(nodes['set-body']).some((t) => t.startsWith('Unsaved edits in the text are waiting.'));
      buttons.find((b) => b.p.text === 'Discard the text').on.click();
      [banner, names, nodes['settings-yaml'].value, settings.yamlDirty]""", _repo_data())
    assert got == [True, ["Review and save the text", "Discard the text"], "version: 1\n", False]


def test_discarding_the_waiting_form_edits_shows_the_text_editor():
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      settings.edits.set('x', {key: ['ci', 'e'], value: 2});
      openSettings({scope: 'repo', section: 'yaml', key: null});
      const names = walkAll(nodes['set-body']).filter((n) => n.tag === 'button').map((b) => b.p.text);
      walkAll(nodes['set-body']).find((n) => n.p && n.p.text === 'Discard them').on.click();
      [names, settings.edits.size, nodes['settings-text'].hidden, nodes['set-body'].hidden]""", _repo_data())
    assert got == [["Review and save the form's changes", "Discard them"], 0, False, True]


def test_save_key_and_unsaved_warning():
    keys = [{"key": "s", "metaKey": True}, {"key": "S", "ctrlKey": True}, {"key": "s"}, {"key": "s", "metaKey": True, "shiftKey": True},
            {"key": "s", "ctrlKey": True, "altKey": True}]
    assert js(SP, "args.map(isSaveKey)", keys) == [True, True, False, False, False]
    assert js(SP, "[anyUnsaved(0, false, 0), anyUnsaved(1, false, 0), anyUnsaved(0, true, 0), anyUnsaved(0, false, 2)]", None) == \
        [False, True, True, True]


# ---- the Phases table (SU3)
def _phase(row, col, leaf, **kw):
    base = {"key": ["phases", row, leaf], "label": f"{row}: {col}", "kind": "bool", "value": True, "present": True,
            "source": "project", "target": "project", "row": row, "column": col}
    return {**base, **kw}


PHASES = {"id": "phases", "group": "approvals", "title": "Phases", "note": "", "layout": "table", "fields": [
    _phase("define", "A human approves", "needs_approval"), _phase("define", "Resolver first", "resolve"),
    _phase("define", "Model (by role)", "model", kind="text", optional=True, value=None, present=False),
    _phase("build", "A human approves", "needs_approval"),
    _phase("build", "Model (by role)", "model", kind="map", value_kind="text", value={"default": "opus", "build": "sonnet"})]}


def test_table_of_builds_rows_and_columns_from_the_fields_alone():
    got = js([DOM_STUB, "settings.js"], "(({columns, rows}) => [columns, rows.map((r) => [r.name, r.cells.map((f) => f && f.key.join('.'))])])(tableOf(args))", PHASES["fields"])
    assert got == [["A human approves", "Resolver first", "Model (by role)"],
                   [["define", ["phases.define.needs_approval", "phases.define.resolve", "phases.define.model"]],
                    ["build", ["phases.build.needs_approval", None, "phases.build.model"]]]]
    assert js([DOM_STUB, "settings.js"], "tableOf(args)", [{"key": ["a"], "row": "x"}]) is None


def test_phases_are_one_table_and_plain_rows_under_a_search_or_a_mark():
    data = _repo_data()
    data["groups"].append({"id": "approvals", "title": "Approvals and autonomy"})
    data["sections"].append(PHASES)
    got = js(PAGE, """settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'phases', key: null});
      const table = () => walkAll(nodes['set-body']).find((n) => n.tag === 'table');
      const t = table(); const head = texts(t.c[0]); const trs = walkAll(t).filter((n) => n.tag === 'tr').length;
      const entry = settings.rows.get(keyId(['phases', 'define', 'resolve']));
      const box = walkAll(entry.ctl).find((n) => n.tag === 'input'); box.checked = false; box.on.change();
      const summary = texts(walkAll(t).find((n) => n.tag === 'summary'));
      openSettings({scope: 'repo', section: 'phases', key: null, q: 'define', show: null}); const searched = !!table();
      settings.issues.set(keyId(['phases', 'build', 'model']), 'm'); openSettings({scope: 'repo', section: 'phases', key: null, q: null, show: null});
      [head, trs, entry.row.p.class, summary, searched, !!table()]""", data)
    assert got == [["A human approves", "Resolver first", "Model (by role)"], 3, "changed", ["default: opus, build: sonnet"], False, False]


# ---- a conflict reloads and keeps the edits that still apply (SU3)
def test_a_reload_keeps_only_the_edits_that_still_apply():
    data = {"sections": [{"fields": [
        {"key": ["a"], "value": 5, "present": True, "target": "project"},
        {"key": ["b"], "value": 3, "present": True, "target": "project"},
        {"key": ["c"], "value": 1, "present": True, "target": "project", "readonly": "set in your user config"},
        {"key": ["d"], "value": 4, "present": False, "source": "engine", "target": "project"},
        {"key": ["e"], "value": 4, "present": True, "inherited": 2, "inherited_source": "engine", "target": "project"},
        {"key": ["u"], "value": 25, "present": False, "target": "user"}]}]}
    edits = [("a", 7), ("b", 3), ("c", 9), ("d", None), ("e", None), ("gone", 1), ("u", 30)]
    got = js([DOM_STUB, "settings.js"], "[...keptEdits(new Map(args.e.map(([k, v]) => [JSON.stringify([k]), {key: [k], value: v}])), args.d).values()]",
             {"e": edits, "d": data})
    assert got == [{"key": ["a"], "value": 7}, {"key": ["e"], "value": None}, {"key": ["u"], "value": 30}]


CONFLICT_TEXT = "config.yaml changed since the page loaded it; reload the Settings page and redo the change"


def test_a_conflict_reloads_and_keeps_the_edits_that_still_differ():
    fresh = _repo_data()
    fresh["sha256"] = "c" * 64
    fresh["sections"][3]["fields"][1]["value"] = 2  # ci.e now holds what was typed
    got = js_async(PAGE, """(async () => { settings.data = args.old; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      for (const [k, v] of [[['ci', 'poll_s'], '7'], [['ci', 'e'], '2']]) { const c = settings.rows.get(keyId(k)).row.c[1].c[0]; c.value = v; c.on.input(); }
      api = async (path) => { asked.push(path); if (path === '/api/config/preview') { const e = new Error(args.stale); e.status = 409; throw e; } return args.fresh; };
      await reviewSettings(); const d = dialogs[dialogs.length - 1]; const said = d.body.flatMap(texts);
      const closed = await d.onOk();
      return [d.title, d.okText, said.includes(args.stale), closed, [...settings.edits.values()], toasts[toasts.length - 1], settings.data.sha256,
       String(settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0].p.value)]; })()""", {"old": _repo_data(), "fresh": fresh, "stale": CONFLICT_TEXT})
    assert got == ["The file changed on disk", "Reload, keeping my edits", True, True, [{"key": ["ci", "poll_s"], "value": 7}],
                   "the file changed on disk; 1 of your edits still apply", "c" * 64, "7"]


def test_a_conflict_on_unsaved_text_says_it_cannot_keep_it():
    got = js_async(PAGE, """(async () => { settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'yaml', key: null}); settings.yamlDirty = true; nodes['settings-yaml'].value = 'x: 1\\n';
      api = async (path) => { if (path === '/api/config/preview') { const e = new Error('stale'); e.status = 409; throw e; } return args; };
      await reviewSettings(); const d = dialogs[dialogs.length - 1]; const said = d.body.flatMap(texts); await d.onOk();
      return [d.okText, said.includes("Your edits in the text can't be kept: copy them first if you need them."), settings.yamlDirty]; })()""", _repo_data())
    assert got == ["Reload the file", True, False]


def test_a_conflict_in_your_settings_keeps_its_edit_too():
    data = {"path": "/u/c.yaml", "sha256": "b", "editable": True, "groups": [{"id": "runs", "title": "Runs"}],
            "sections": [{"id": "budgets", "group": "runs", "title": "Budgets", "note": "", "fields": [
                {"key": ["defaults", "run_budget_usd"], "label": "Run budget", "kind": "number", "value": None, "present": False,
                 "source": "user", "target": "user", "optional": True, "help": ""}]}]}
    got = js_async(PAGE, """(async () => { userSettings.data = args.old;
      openSettings({scope: 'you', section: 'budgets', key: null});
      const c = userSettings.rows.get(keyId(['defaults', 'run_budget_usd'])).row.c[1].c[0]; c.value = '3'; c.on.input();
      api = async (path) => { if (path === '/api/user-config/preview') { const e = new Error('stale'); e.status = 409; throw e; } return args.fresh; };
      await reviewUserSettings(); const d = dialogs[dialogs.length - 1]; const closed = await d.onOk();
      return [d.title, d.okText, closed, [...userSettings.edits.values()], userSettings.data.sha256]; })()""",
                   {"old": data, "fresh": {**data, "sha256": "d"}})
    assert got == ["The file changed on disk", "Reload, keeping my edits", True, [{"key": ["defaults", "run_budget_usd"], "value": 3}], "d"]


def test_a_conflict_on_save_closes_the_review_and_opens_the_conflict_dialog():
    got = js_async(PAGE, """(async () => { settings.data = args; userSettings.data = {sections: [], groups: [], editable: true, sha256: 'b'};
      openSettings({scope: 'repo', section: 'ci', key: null});
      const c = settings.rows.get(keyId(['ci', 'poll_s'])).row.c[1].c[0]; c.value = '7'; c.on.input();
      let closes = 0; $('dlg').close = () => { closes++; };
      api = async (path) => { if (path === '/api/config/save') { const e = new Error('stale'); e.status = 409; throw e; }
        return {changed: true, ok: true, diff: '', issues: []}; };
      await reviewSettings(); const review = dialogs[dialogs.length - 1]; const kept = await review.onOk();
      return [review.title, kept, closes, dialogs.length, dialogs[dialogs.length - 1].title, toasts]; })()""", _repo_data())
    assert got == ["Save config.yaml?", False, 1, 2, "The file changed on disk", []]


def test_graph_entry_facets_are_the_flow_pickers_own():
    entries = {"list": "entries", "groups": [{"label": "Web", "rows": [
        {"id": "e1", "key": "http:GET:/a", "label": "GET /a", "kind": "route", "counts": {"tests": 0}},
        {"id": "e2", "key": "http:POST:/b", "label": "POST /b", "kind": "route", "counts": {"tests": 1}}]}], "more": 0}
    code = GRAPH_DOM + """var out = made('div'), bar = made('div'); $ = (id) => (id === 'graph-bar' ? bar : out); history = {replaceState() {}};
      drawGraph = () => {}; api = async (path) => (path.startsWith('/api/graph/choices') ? args : {nodes: [], edges: []});
      graphUi.served = [{id: 'r1', name: 'web'}]; graphUi.repo = 'r1'; graphUi.view = 'flow-out'; graphUi.lists = {};
      graphUi.repoFacets.language = 'python'; graphUi.repoFacets.cluster = 'c1'; graphUi.repoFacets.pack = 'pack'; graphUi.entryFacets.family = 'gone';
      loadGraph().then(() => [graphUi.entryFacets.family, walkAll(bar).filter((n) => n.p && n.p.role === 'option').map((n) => n.p.text)])"""
    family, options = js_async(GR, code, entries)
    assert family == ""  # a kind the new list lacks is reset
    assert any("/a" in o for o in options) and any("/b" in o for o in options)  # the Workspace's facets hide no entry point


def test_the_worktree_note():
    assert js([VIEWS_STUB, "run.js"], "worktreeNote(args.r, null)", {"r": {"freed_bytes": 28311552}}) == "worktree removed (27.0 MB freed)"
    assert js([VIEWS_STUB, "run.js"], "worktreeNote(args.r, null)", {"r": {"freed_bytes": None}}) == "worktree removed"
    assert js([VIEWS_STUB, "run.js"], "worktreeNote(args.r, null)", {"r": {"freed_bytes": 0}}) == "worktree removed"
    assert js([VIEWS_STUB, "run.js"], "worktreeNote(null, args.k)", {"k": {"reason": "dirty"}}) == "worktree kept: dirty"
    assert js([VIEWS_STUB, "run.js"], "worktreeNote(null, null)", None) == ""


PROPOSED_EDGE = {"src": "n0", "dst": "n1", "label": "proposed", "dashed": True, "kind": "link", "count": 1, "cycle": False,
                 "proposed": True,
                 "proposal": {"n": "abc123", "line": "gw -> bff", "evidence_more": 2, "command": "agentflow graph links confirm abc123",
                              "evidence": [{"kind": "name", "ref": "<img onerror=x>", "repo": "gw", "path": "<b>envoy.yaml</b>", "line": 12},
                                           {"kind": "gateway", "ref": "gw:/orders", "repo": "gw", "path": "envoy.yaml", "line": 30}]}}


def test_graph_proposed_edge_panel_sets_text_only():
    got = js(GM, GRAPH_DOM + """const host = made('div'); showProposal(args, host);
      const all = walkAll(host);
      [texts(host), all.filter((n) => n.tag === 'code').map((n) => n.p.text), all.filter((n) => n.tag === 'h3').map((n) => n.p.text),
       all.every((n) => Object.values(n.attrs).every((v) => !String(v).includes('<')) &&
                        Object.entries(n.p).every(([k, v]) => k === 'text' || !String(v).includes('<')))]""", PROPOSED_EDGE)
    seen, command, heading, attrs_ok = got
    assert command == ["agentflow graph links confirm abc123"] and heading == ["proposed gw -> bff"]
    assert "name  <img onerror=x>  gw  <b>envoy.yaml</b>:12" in seen  # one row a line, the markup held as text
    assert "gateway  gw:/orders  gw  envoy.yaml:30" in seen and "and 2 more" in seen
    assert attrs_ok is True
    # a proposal with every line shown says nothing of "more", and an edge with no proposal draws nothing
    full = {**PROPOSED_EDGE, "proposal": {**PROPOSED_EDGE["proposal"], "evidence_more": 0}}
    assert not any(t.startswith("and ") for t in js(GM, GRAPH_DOM + "const host = made('div'); showProposal(args, host); texts(host)", full))
    assert js(GM, GRAPH_DOM + "const host = made('div'); showProposal({proposed: true}, host); host.c.length", None) == 0


def test_graph_click_on_a_proposed_edge_opens_its_proposal_and_a_plain_edge_does_not():
    plain = {"src": "n0", "dst": "n2", "label": "http", "dashed": False, "kind": "link", "count": 1, "cycle": False, "proposed": False}
    answer = {"view": "repos", "indexed": [], "groups": [], "edges": [PROPOSED_EDGE, plain], "more": 0, "more_plus": False,
              "mermaid": "", "clusters": [],
              "nodes": [{"id": f"n{i}", "key": "", "kind": "repo", "label": f"repo r{i}", "layer": 0, "order": i, "group": "",
                         "current": False, "degree": 1, "cluster": "", "seed": [0, 0], "attrs": {}} for i in range(3)]}
    got = js(GM, GRAPH_DOM + """const sent = []; const into = made('div');
      drawMap(args, into, {onEdge: (edge) => sent.push(edge.proposal.n)});
      const chips = walkAll(into).filter((n) => n.tag === 'g' && /^graph-chip/.test(String(n.attrs.class || '')) && n.on.click);
      chips.forEach((n) => n.on.click());
      const lines = walkAll(into).filter((n) => n.tag === 'line' && / proposed/.test(String(n.attrs.class || '')));
      lines.forEach((n) => n.on.click());
      [sent, chips.map((n) => n.attrs.class), lines.length]""", answer)
    assert got == [["abc123", "abc123"], ["graph-chip proposed clickable"], 1]  # the chip and the line; the declared edge's chip is inert


def test_the_live_map_routes_an_edge_click_to_the_panel():
    got = js(GM, GRAPH_DOM + """graphLive = {panel: made('div'), view: {select(id) { graphLive.selected = id; }}};
      const opts = liveOpts('map', []); opts.onEdge(args);
      [typeof opts.onEdge, graphLive.selected, walkAll(graphLive.panel).filter((n) => n.tag === 'code').map((n) => n.p.text)]""",
             PROPOSED_EDGE)
    assert got == ["function", None, ["agentflow graph links confirm abc123"]]


# ---- integrations: the switches, the Azure DevOps panel, the parked badge and the hidden GitHub links (issue-156, A2 task 18)
AZ_EL = ("el = (tag, p, ...c) => { const n = {tag, p: p || {}, c: c.flat().filter((x) => x), on: {}, value: p && p.value !== undefined ? p.value : '',"
         " addEventListener(t, f) { n.on[t] = f; }, append(...k) { n.c.push(...k.flat().filter((x) => x)); },"
         " replaceChildren(...k) { n.c = k.flat().filter((x) => x); }, remove() {}, focus() {}, classList: {toggle() {}}};"
         " Object.defineProperty(n, 'innerHTML', {set() { throw new Error('innerHTML written'); }, enumerable: false}); return n; };"
         " globalThis.Node = Object; var toasts = []; toast = (t) => { toasts.push(t); };"
         " var updated = 0; var scope = {edits: new Map(), rows: new Map(), update: () => { updated++; }};")
AZ_URL = "https://dev.azure.com/acme/proj"
AZ_CONN = {"index": 0, "url": AZ_URL, "token": "keychain", "git_auth": "credential_manager", "stored": True,
           "checked_at": "2026-12-09T10:00:00+00:00", "scopes": ["Code", "Build", "Work Items"]}


def _user_data(azure_on: bool, conns=(AZ_CONN,)) -> dict:
    return {"sha256": "a" * 64, "editable": True, "sections": [],
            "integrations": {"github": {"enabled": True, "gh": "signed_in"},
                             "azure_devops": {"enabled": azure_on, "connections": list(conns) if azure_on else []}}}


CONN_FIELD = {"key": ["azure_devops", "connections"], "label": "Azure DevOps connections", "kind": "records",
              "fields": ["url", "token", "git_auth"], "max": 8, "value": [{"url": AZ_URL, "token": "keychain"}], "present": True,
              "source": "user", "optional": True, "target": "user"}


def _walk_tags(node, tag):
    return [n for n in walk([node]) if n["tag"] == tag]


def test_pat_field_is_write_only():
    text = (ENGINE / "dashboard_ui" / "user_settings.js").read_text()
    for line in text.splitlines():
        code = line.split("//")[0]
        if re.search(r"\bpat\w*\.value\s*=[^=]", code):
            assert re.search(r'\.value\s*=\s*"";', code), line  # the field is only ever cleared, never set from anything
        assert not re.search(r"\.value\s*=\s*(answer|failure|err|data|result)\b", code), line  # no field is filled from a reply
    assert "console." not in text  # the page never logs the field (or anything else)
    got = js_async(USER_UI, AZ_EL + """userSettings.data = args.data; var seen = []; var reloaded = 0;
      refreshIntegrations = async () => { reloaded++; };
      api = async (path, body) => { seen.push([path, body]); if (body.pat === 'rejectrejectreject1234') throw new Error('refused');
        return {ok: true, stored: true, checks: [], pat: 'LEAKED', value: 'LEAKED'}; };
      (async () => {
        const input = patInput(); const out = el('div', {});
        input.value = 'abcdefghijklmnopqrstuvwxyz12'; const wait = sendToken(args.conn, input, out); const during = input.value;
        await wait; const afterOk = input.value;
        input.value = 'rejectrejectreject1234'; await sendToken(args.conn, input, out); const afterFail = input.value;
        input.value = 'abcdefghijklmnopqrstuvwxyz12'; await sendTest(args.conn, input, out);
        const empty = patInput(); await sendToken(args.conn, empty, out);
        return [input.p.type, input.autocomplete, seen, during, afterOk, afterFail, input.value, reloaded]; })()""",
                   {"data": _user_data(True), "conn": AZ_CONN})
    assert got[0] == "password" and got[1] == "off"
    assert got[2] == [["/api/user-config/azure/token", {"url": AZ_URL, "pat": "abcdefghijklmnopqrstuvwxyz12"}],
                      ["/api/user-config/azure/token", {"url": AZ_URL, "pat": "rejectrejectreject1234"}],
                      ["/api/user-config/azure/test", {"url": AZ_URL, "pat": "abcdefghijklmnopqrstuvwxyz12"}]]  # an empty field sends nothing
    assert got[3:7] == ["abcdefghijklmnopqrstuvwxyz12", "", "", ""]  # cleared once the request is over, whatever it answered
    assert got[7] == 2  # the two answered requests redraw the status line; the refused one does not


def test_panel_hidden_with_azure_off():
    off = js(USER_UI, AZ_EL + "userSettings.data = args.data; recordsInput(args.field, 'f', scope)",
             {"data": _user_data(False), "field": CONN_FIELD})
    assert not _walk_tags(off, "input") and not _walk_tags(off, "button") and not _walk_tags(off, "select")
    assert "Azure DevOps" in off["c"][0]["p"]["text"]
    on = js(USER_UI, AZ_EL + "userSettings.data = args.data; recordsInput(args.field, 'f', scope)",
            {"data": _user_data(True), "field": CONN_FIELD})
    labels = [n["p"].get("aria-label") for n in _walk_tags(on, "input")]
    assert "Personal access token" in labels and "Azure DevOps URL" in labels
    assert [b["p"]["text"] for b in _walk_tags(on, "button")] == ["Test", "Save token", "Remove", "+ Add a connection"]
    assert js(USER_UI, "[azureOn(args), azureOn({}), azureOn(null)]", _user_data(False)) == [False, False, False]


def test_labels_are_text():
    for name in ("user_settings.js", "repos.js", "board.js", "run.js"):
        text = (ENGINE / "dashboard_ui" / name).read_text()
        for banned in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval(", "new Function"):
            assert banned not in text, (name, banned)
    hostile = {**AZ_CONN, "url": "<img src=x onerror=alert(1)>"}  # the stub's innerHTML throws, so a write would fail here
    field = {**CONN_FIELD, "value": [{"url": "<img src=x onerror=alert(1)>"}]}
    node = js(USER_UI, AZ_EL + "userSettings.data = args.data; recordsInput(args.field, 'f', scope)",
              {"data": _user_data(True, [hostile]), "field": field})
    texts = [n["p"]["text"] for n in walk([node]) if "text" in n["p"]]
    assert "a token is stored, last checked 2026-12-09, scopes OK" in texts
    assert all(n["tag"] in ("div", "input", "select", "option", "button", "datalist") for n in walk([node]))  # nothing is parsed into markup


def test_a_connection_line_says_what_is_stored_and_what_passed():
    line = "connectionLine(args)"
    assert js(USER_UI, line, AZ_CONN) == "a token is stored, last checked 2026-12-09, scopes OK"
    assert js(USER_UI, line, {**AZ_CONN, "stored": False, "checked_at": None, "scopes": None}) == "no token stored"
    assert js(USER_UI, line, {**AZ_CONN, "scopes": ["Code"]}) == \
        "a token is stored, last checked 2026-12-09, scopes OK: Code (missing Build, Work Items)"
    assert js(USER_UI, line, {**AZ_CONN, "checked_at": None, "scopes": []}) == "a token is stored, no scope passed"


AZ_CLI_CONN = {**AZ_CONN, "token": "az_cli", "stored": False, "checked_at": None, "scopes": None}
AZ_CLI_FIELD = {**CONN_FIELD, "value": [{"url": AZ_URL, "token": "az_cli"}]}


def test_token_field_offers_az_cli():
    node = js(USER_UI, AZ_EL + "userSettings.data = args.data; recordsInput(args.field, 'f', scope)",
              {"data": _user_data(True), "field": CONN_FIELD})
    (datalist,) = _walk_tags(node, "datalist")
    options = [(o["p"]["value"], o["p"].get("label")) for o in _walk_tags(datalist, "option")]
    assert options == [("keychain", None), ("file", None), ("az_cli", "Azure CLI sign-in")]
    (field,) = [n for n in _walk_tags(node, "input") if n["p"].get("aria-label") == "Token source"]
    assert field["p"]["list"] == datalist["p"]["id"] == "conn-token-sources"
    assert field["p"]["placeholder"] == "keychain, file, az_cli or env:NAME"


def test_an_az_cli_row_has_no_pat_and_no_save_token():
    node = js(USER_UI, AZ_EL + "userSettings.data = args.data; recordsInput(args.field, 'f', scope)",
              {"data": _user_data(True, [AZ_CLI_CONN]), "field": AZ_CLI_FIELD})
    assert "Personal access token" not in [n["p"].get("aria-label") for n in _walk_tags(node, "input")]
    assert not [n for n in _walk_tags(node, "input") if n["p"].get("type") == "password"]
    assert [b["p"]["text"] for b in _walk_tags(node, "button")] == ["Test", "Remove", "+ Add a connection"]
    texts = [n["p"]["text"] for n in walk([node]) if "text" in n["p"]]
    assert "Azure CLI sign-in; nothing is stored" in texts
    line = "connectionLine(args)"
    assert js(USER_UI, line, AZ_CLI_CONN) == "Azure CLI sign-in; nothing is stored"
    assert js(USER_UI, line, {**AZ_CLI_CONN, "checked_at": "2026-12-09T10:00:00+00:00"}) == \
        "Azure CLI sign-in; nothing is stored, last checked 2026-12-09"
    assert js(USER_UI, line, {**AZ_CLI_CONN, "checked_at": None}) == "Azure CLI sign-in; nothing is stored"


def test_a_keychain_row_keeps_the_pat_input_and_save_token():
    node = js(USER_UI, AZ_EL + "userSettings.data = args.data; recordsInput(args.field, 'f', scope)",
              {"data": _user_data(True), "field": CONN_FIELD})
    assert [n["p"]["type"] for n in _walk_tags(node, "input") if n["p"].get("aria-label") == "Personal access token"] == ["password"]
    assert "Save token" in [b["p"]["text"] for b in _walk_tags(node, "button")]


def test_az_cli_test_sends_no_pat():
    got = js_async(USER_UI, AZ_EL + """userSettings.data = args.data; var seen = []; refreshIntegrations = async () => {};
      api = async (path, body) => { seen.push([path, body]); return {ok: true, checks: []}; };
      (async () => {
        const node = recordsInput(args.field, 'f', scope);
        const test = (function find(n) { if (n.p && n.p.text === 'Test') return n; for (const k of n.c || []) { const f = find(k); if (f) return f; } return null; })(node);
        test.p.onclick(); for (let i = 0; i < 10; i++) await null;
        return seen; })()""", {"data": _user_data(True, [AZ_CLI_CONN]), "field": AZ_CLI_FIELD})
    assert got == [["/api/user-config/azure/test", {"url": AZ_URL}]]


def test_removing_an_az_cli_connection_says_removed():
    run = AZ_EL + """userSettings.data = args.data; var ok = null; dialog = (title, body, onOk) => { ok = onOk; };
      afterUserSave = async () => {}; api = async () => args.answer;
      (async () => { removeConnection(args.conn); await ok(); return toasts; })()"""
    got = js_async(USER_UI, run, {"data": _user_data(True), "conn": AZ_CLI_CONN, "answer": {"ok": True, "token_forgotten": False}})
    assert got == ["Connection removed"]
    failed = js_async(USER_UI, run, {"data": _user_data(True), "conn": AZ_CONN,
                                    "answer": {"ok": True, "token_forgotten": False, "error": "the keychain tool failed"}})
    assert failed == ["Connection removed; its token could not be forgotten: the keychain tool failed"]


def test_the_connections_field_sends_the_list_it_shows():
    got = js(USER_UI, AZ_EL + """userSettings.data = args.data; const node = recordsInput(args.field, 'f', scope);
      const find = (label) => { const out = []; const go = (n) => { if (n.p && n.p['aria-label'] === label) out.push(n); (n.c || []).forEach(go); };
        go(node); return out; };
      const url = find('Azure DevOps URL')[0]; const auth = find('Git sign-in')[0];
      url.value = 'https://dev.azure.com/acme/other'; url.on.input(); const renamed = [...scope.edits.values()];
      auth.value = 'pat'; auth.on.change(); const signed = [...scope.edits.values()];
      const add = node.c.flatMap((k) => k.c || []).concat(node.c).find((n) => n.p && n.p.text === '+ Add a connection'); add.p.onclick();
      const urls = find('Azure DevOps URL'); urls[1].value = 'https://dev.azure.com/acme/new'; urls[1].on.input();
      [renamed, signed, [...scope.edits.values()], updated]""",
             {"data": _user_data(True), "field": CONN_FIELD})
    assert got[0] == [{"key": ["azure_devops", "connections"], "value": [{"url": "https://dev.azure.com/acme/other", "token": "keychain"}]}]
    assert got[1][0]["value"] == [{"url": "https://dev.azure.com/acme/other", "token": "keychain", "git_auth": "pat"}]
    assert got[2][0]["value"] == [{"url": "https://dev.azure.com/acme/other", "token": "keychain", "git_auth": "pat"},
                                  {"url": "https://dev.azure.com/acme/new"}]  # an added row carries only what was typed
    assert got[3] == 3


def test_turning_azure_on_the_first_time_opens_the_connection_form():
    cases = [(False, _user_data(True, []), True), (False, _user_data(True), False), (True, _user_data(True, []), False),
             (False, _user_data(False), False)]
    for was_on, data, want in cases:
        assert js(USER_UI, "azureFirstOn(args.was, args.data)", {"was": was_on, "data": data}) is want
    got = js(USER_UI, AZ_EL + "userSettings.data = args.data; userSettings.openAzureForm = true;"
             " const node = recordsInput(args.field, 'f', scope); [node.c.length, userSettings.openAzureForm, scope.edits.size]",
             {"data": _user_data(True, []), "field": {**CONN_FIELD, "value": [], "present": False}})
    assert got[1:] == [False, 0]  # the blank row is drawn once and is no edit until something is typed


def test_removing_a_connection_asks_first_and_then_posts_the_hash_and_the_url():
    got = js_async(USER_UI, AZ_EL + """userSettings.data = args.data; var seen = []; var ok = null; var shown = null; var after = 0;
      dialog = (title, body, onOk, label) => { shown = [title, label]; ok = onOk; };
      afterUserSave = async () => { after++; };
      api = async (path, body) => { seen.push([path, body]); return {ok: true, token_forgotten: true}; };
      (async () => { removeConnection(args.conn); const before = seen.length; const done = await ok();
        return [shown, before, done, seen, after]; })()""", {"data": _user_data(True), "conn": AZ_CONN})
    assert got[0] == ["Remove this connection?", "Remove"] and got[1] == 0 and got[2] is True
    assert got[3] == [["/api/user-config/azure/remove", {"base_sha256": "a" * 64, "url": AZ_URL, "confirm": True}]] and got[4] == 1


def test_parked_badge():
    badge = "parkedBadge(args)"
    assert js(["repos.js"], badge, "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations.") == \
        "needs Azure DevOps (off)"
    assert js(["repos.js"], badge, "This repository uses GitHub (off). Turn it on in Your settings → Integrations.") == "needs GitHub (off)"
    assert js(["repos.js"], badge, "Azure DevOps is on, but no connection matches this repository. Add one in Your settings → Integrations.") \
        == "needs an Azure DevOps connection"
    assert js(["repos.js"], badge, None) is None and js(["repos.js"], badge, "") is None
    rows = js(["repos.js"], "chipModel(args, null)", {"repos": [
        {"id": "a", "name": "a", "state": "live", "parked": "This repository uses GitHub (off). Turn it on in Your settings → Integrations."},
        {"id": "b", "name": "b", "state": "live", "parked": None}]})
    assert [r["parked"] for r in rows] == ["needs GitHub (off)", None]
    node = js(["repos.js"], AZ_EL + "picker.active = null; repoOptionNode(chipModel(args, null)[0])",
              {"repos": [{"id": "a", "name": "a", "state": "live",
                          "parked": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations."}]})
    badge_node = next(n for n in node["c"] if n["p"].get("class") == "repo-note")
    assert badge_node["p"]["text"] == "needs Azure DevOps (off)"


def test_the_backlog_start_is_disabled_with_the_parked_line_as_its_title():
    line = "This repository uses GitHub (off). Turn it on in Your settings → Integrations."
    node = js(["board.js"], FAKE_EL + "ui = {board: {parked: args.line}}; backlogNode(args.item)", {"line": line, "item": {**IDEA, "planning": "ready"}})
    start = next(b for k in node["c"] if k["p"].get("class") == "moves" for b in k["c"])
    assert start["p"]["text"] == "Start" and start["p"]["disabled"] == "disabled" and start["p"]["title"] == line
    free = js(["board.js"], FAKE_EL + "ui = {board: {parked: null}}; backlogNode(args)", {**IDEA, "planning": "ready"})
    assert "disabled" not in next(b for k in free["c"] if k["p"].get("class") == "moves" for b in k["c"])["p"]
    banner = js(["board.js"], FAKE_EL + "parkedNote(args)", line)
    assert banner["p"]["class"] == "muted parked-note" and banner["p"]["text"] == line
    assert js(["board.js"], FAKE_EL + "parkedNote(args)", None) is None


def test_pr_link_text_when_github_off():
    files = [VIEWS_STUB, DOM_STUB, "repos.js", "run.js"]
    url = "https://github.com/acme/app/pull/7"
    on = js(files, FAKE_EL + "runPrNode(args)", url)
    assert on["tag"] == "a" and on["p"]["href"] == url and on["p"]["text"] == "PR ↗"
    off = js(files, FAKE_EL + "setHostSwitches({integrations: {github: false, azure_devops: true}}); runPrNode(args)", url)
    assert off["tag"] == "span" and off["p"]["text"] == "PR " + url and "href" not in off["p"]
    assert js(files, FAKE_EL + "setHostSwitches({integrations: {github: false}}); setHostSwitches({}); runPrNode(args).tag", url) == "span"  # no answer: unchanged
    assert js(files, FAKE_EL + "setHostSwitches({integrations: {github: false}}); setHostSwitches({integrations: {github: true}}); runPrNode(args).tag", url) == "a"


def test_board_pr_node_survives_run_js_loaded_after_it():
    """The page loads every script into one global scope, so a name declared twice is silently replaced by the later file."""
    url = "https://github.com/acme/app/pull/7"
    got = js([VIEWS_STUB, DOM_STUB, "repos.js", "board.js", "run.js"], FAKE_EL + "const n = prNode(args); [n.tag, n.c.map((k) => [k.tag, k.p.href])]",
             {"pr_link": url})
    assert got == ["div", [["a", url]]]


# ---- host badges: the forge and the tracker a repository uses (issue-162, A8 task 8)
def test_host_badges():
    badges = "hostBadges(args)"
    assert js(["repos.js"], badges, {"forge": "github", "tracker": "github"}) == ["GitHub"]
    assert js(["repos.js"], badges, {"forge": "github", "tracker": "azure_boards"}) == ["GitHub", "Azure Boards"]
    assert js(["repos.js"], badges, {"forge": "azure_repos", "tracker": "azure_boards"}) == ["Azure Repos", "Azure Boards"]
    assert js(["repos.js"], badges, {"forge": "azure_repos", "tracker": "bitbucket"}) == ["Azure Repos"]  # an unknown host draws nothing
    for odd in ({"forge": "bitbucket"}, None, "x", {}, ["github"]):
        assert js(["repos.js"], badges, odd) == []


def test_host_labels_equal_the_python_table():
    assert js(["repos.js"], "HOST_LABELS", None) == dict(repo_context.HOST_LABELS)


def test_chip_rows_carry_hosts_and_parked():
    view = {"repos": [
        {"id": "a", "name": "a", "state": "live", "hosts": {"forge": "github", "tracker": "github"}, "parked": None},
        {"id": "b", "name": "b", "state": "live", "hosts": {"forge": "azure_repos", "tracker": "azure_boards"},
         "parked": "This repository uses Azure DevOps (off). Turn it on in Your settings → Integrations."}]}
    rows = js(["repos.js"], "chipModel(args, 'a')", view)
    assert [r["hosts"] for r in rows] == [["GitHub"], ["Azure Repos", "Azure Boards"]]
    assert [r["parked"] for r in rows] == [None, "needs Azure DevOps (off)"]
    assert [(r["id"], r["name"], r["selected"], r["disabled"]) for r in rows] == [("a", "a", True, False), ("b", "b", False, False)]
    node = js(["repos.js"], AZ_EL + "picker.active = null; repoOptionNode(chipModel(args, null)[1])", view)
    kids = [(n["p"].get("class"), n["p"].get("text")) for n in node["c"]]
    assert kids == [("repo-name", "b"), ("badge host", "Azure Repos"), ("badge host", "Azure Boards"),
                    ("repo-note", "needs Azure DevOps (off)")]
    assert all(set(n["p"]) == {"class", "text"} for n in node["c"] if n["p"].get("class") == "badge host")  # text only, never markup
    assert js(["repos.js"], "chipModel(args, null).map((r) => r.hosts)", {"repos": [{"id": "x", "state": "live"}]}) == [[]]


def test_run_head_draws_host_badges():
    detail = {"label": "L", "lane": "feature", "status": "done", "facts": {"spend_usd": 1.0}, "metrics": None}
    got = js([VIEWS_STUB, DOM_STUB, "repos.js", "run.js"], FAKE_EL + """
      var money = () => ""; var limits = () => ""; var dur = () => ""; var workLabel = (x) => x; var STATUS_CLASS = {};
      var ui = {hosts: args.hosts}; var title = runHeadNodes(args.detail)[0];
      title.c.filter((n) => n.p.class === "badge host").map((n) => [n.tag, n.p.text])""",
             {"detail": detail, "hosts": {"forge": "azure_repos", "tracker": "azure_boards"}})
    assert got == [["span", "Azure Repos"], ["span", "Azure Boards"]]
    none = js([VIEWS_STUB, DOM_STUB, "repos.js", "run.js"], FAKE_EL + """
      var money = () => ""; var limits = () => ""; var dur = () => ""; var workLabel = (x) => x; var STATUS_CLASS = {};
      var ui = {hosts: null}; runHeadNodes(args)[0].c.filter((n) => n.p.class === "badge host").length""", detail)
    assert none == 0


def test_host_badges_follow_the_picked_repository():
    source = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    load_info = source[source.index("async function loadInfo()"):source.index("\n}\n", source.index("async function loadInfo()")) + 2]
    hosts = {"a": {"forge": "github", "tracker": "github"}, "b": {"forge": "azure_repos", "tracker": "azure_boards"}}
    got = js_async([PAGE_STUB, "core.js", "repos.js"], APPLY_STUBS + """
      var console = {warn() {}}; var seen = []; var last = null; els.version = {};
      (0, eval)(args.src);
      const real = loadInfo; loadInfo = () => { last = real(); return last; };
      showHostBadges = (h) => seen.push(h);
      api = async (path) => ({version: "1", name: "agentflow", hosts: args.hosts[ui.repo]});
      (async () => {
        ui.repo = "a"; await loadInfo(); const first = ui.hosts;
        applyRepo("b"); const cleared = ui.hosts; await last; const second = ui.hosts;
        return [first, cleared, second, seen]; })()""", {"src": load_info, "hosts": hosts})
    assert got == [hosts["a"], None, hosts["b"], [hosts["a"], None, hosts["b"]]]


def test_host_badges_ignore_an_answer_for_a_repository_no_longer_shown():
    source = (ENGINE / "dashboard_ui" / "main.js").read_text(encoding="utf-8")
    load_info = source[source.index("async function loadInfo()"):source.index("\n}\n", source.index("async function loadInfo()")) + 2]
    got = js_async([PAGE_STUB, "core.js", "repos.js"], APPLY_STUBS + """
      var console = {warn() {}}; els.version = {}; (0, eval)(args.src); showHostBadges = () => {};
      var release = null;
      api = () => new Promise((resolve) => { release = () => resolve({version: "1", name: "agentflow", hosts: {forge: "github", tracker: "github"}}); });
      (async () => { ui.repo = "a"; ui.hosts = null; const pending = loadInfo(); ui.repo = "b"; release(); await pending; return ui.hosts; })()""",
                   {"src": load_info})
    assert got is None  # a's answer arrived after the page moved to b: it is dropped


BOARDS_LABEL_ITEM = {"kind": "issue", "label": "Fix login", "epic": False, "url": "https://dev.azure.com/c/P/_workitems/edit/4",
                     "status": "ready", "blocked_by": [], "parallel_with": [], "blocks": []}


def test_boards_card_label_links_only_https():
    link = "boardsLink(args)"
    assert js(["board.js"], link, BOARDS_LABEL_ITEM) == BOARDS_LABEL_ITEM["url"]
    assert js(["board.js"], link, {**BOARDS_LABEL_ITEM, "url": "http://127.0.0.1/_workitems/edit/4"}) is None
    assert js(["board.js"], link, {**BOARDS_LABEL_ITEM, "url": "javascript:alert(1)"}) is None
    assert js(["board.js"], link, {**BOARDS_LABEL_ITEM, "url": None}) is None
    github = {k: v for k, v in BOARDS_LABEL_ITEM.items() if k != "epic"}
    assert js(["board.js"], link, {**github, "url": "https://github.com/acme/app/issues/4"}) is None  # a GitHub card keeps its title as text
    assert js(["board.js"], link, None) is None
    node = js(["board.js"], FAKE_EL + "ui = {board: {parked: null}}; backlogNode(args)", BOARDS_LABEL_ITEM)
    title = next(n for n in node["c"] if n["p"].get("class") == "title")
    anchor = next(n for n in walk([title]) if n["tag"] == "a")
    assert anchor["p"]["text"] == "Fix login" and anchor["p"]["href"] == BOARDS_LABEL_ITEM["url"]
    assert anchor["p"]["target"] == "_blank" and anchor["p"]["rel"] == "noopener noreferrer"
    stopped = js(["board.js"], FAKE_EL + """ui = {board: {parked: null}}; var calls = 0;
      const t = backlogNode(args).c.find((n) => n.p.class === "title"); const a = (function find(n) { return n.tag === "a" ? n : (n.c || []).map(find).find(Boolean); })(t);
      a.p.onclick({stopPropagation() { calls++; }}); calls""", BOARDS_LABEL_ITEM)
    assert stopped == 1
    plain = js(["board.js"], FAKE_EL + "ui = {board: {parked: null}}; backlogNode(args)", {**BOARDS_LABEL_ITEM, "url": "http://127.0.0.1/x"})
    title = next(n for n in plain["c"] if n["p"].get("class") == "title")
    assert title["p"]["text"] == "Fix login" and not title["c"]  # not https: the title stays text, as before


def test_enforcement_text_names_the_check():
    assert js(["lessons.js"], "enforcementText(args)", {"enforcement": "lint", "check": "check-l-0002"}) == "lint → check-l-0002"
    assert js(["lessons.js"], "enforcementText(args)", {"enforcement": "prose", "check": None}) == "prose"


def test_no_top_level_function_is_declared_in_two_page_scripts():
    seen: dict[str, str] = {}
    for path in sorted((ENGINE / "dashboard_ui").glob("*.js")):
        for name in re.findall(r"^(?:async )?function\s+(\w+)\s*\(", path.read_text(), re.M):
            assert name not in seen, f"{name} is declared in {seen[name]} and {path.name}"
            seen[name] = path.name


REVERT_STUBS = (FAKE_EL + 'table = (head, rows) => ({tag: "table", head, c: rows}); workLabel = (x) => x;')
REVERT_LANE = {"lane": "bug", "listed": True, "merged": 25, "settled": 21, "reverted": 1, "pending": 4, "rate": 0.047619,
               "auto_merged": {"merged": 5, "settled": 5, "reverted": 0, "pending": 0, "rate": 0.0},
               "verdict": "eligible", "unknown": None, "bar": 0.05, "minimum": 20, "horizon": 100, "window_days": 30}
REVERT_FILES = [DOM_STUB, "metrics.js"]


def _revert(revert):
    return js(REVERT_FILES, REVERT_STUBS + "renderRevertRate(args)", revert)


def test_revert_rate_table_renders_as_text():
    nodes = _revert({"bug": REVERT_LANE})
    assert nodes[0]["tag"] == "h3" and nodes[0]["p"]["text"] == "Revert rate"
    note = nodes[1]["p"]["text"]
    assert nodes[1]["p"]["class"] == "muted"
    assert all(x in note for x in ("100", "30 days", "20", "5.0%"))
    table = nodes[2]
    assert table["head"] == ["Lane", "Listed", "Merged", "Settled", "Reverted", "Pending", "Rate", "Auto-merged", "Verdict"]
    cells = table["c"][0]["c"]
    assert [c["p"]["text"] for c in cells] == ["bug", "yes", "25", "21", "1", "4", "4.8%", "0 of 5 settled (0.0%)", "eligible"]
    assert cells[-1]["p"]["class"] == "st-ok"


def test_revert_rate_verdict_classes():
    def verdict(**kw):
        cell = _revert({"bug": {**REVERT_LANE, **kw}})[2]["c"][0]["c"][-1]["p"]
        return cell["class"], cell["text"]
    assert verdict(verdict="over_bar") == ("st-bad", "over_bar")
    assert verdict(verdict="too_few") == ("muted", "too_few")
    assert verdict(verdict="unknown", unknown="cut") == ("muted", "unknown (cut)")


def test_revert_rate_empty():
    nodes = _revert({})
    assert any(n["tag"] == "p" and n["p"].get("text") == "No merged PRs yet." for n in nodes)
    assert not any(n["tag"] == "table" for n in nodes)


def test_revert_rate_lane_name_is_text():
    nodes = js(REVERT_FILES, REVERT_STUBS + "renderRevertRate(args)", {"<img src=x>": {**REVERT_LANE, "lane": "<img src=x>"}})
    assert nodes[2]["c"][0]["c"][0]["p"] == {"text": "<img src=x>"}


def test_render_scorecard_appends_revert_rate(tmp_path):
    stub = tmp_path / "capture_dom.js"
    stub.write_text("var got = null; var $ = () => ({addEventListener() {}, replaceChildren: (...n) => { got = n; }});")
    expr = REVERT_STUBS + "renderScorecard(args); got.map((n) => n.p.text || n.tag)"
    files = [str(stub), "metrics.js"]
    shown = js(files, expr, {"baseline": False, "lanes": {}, "revert_rate": {}})
    assert shown[0].startswith("No baseline") and shown[1] == "Revert rate"
    assert "Revert rate" not in js(files, expr, {"baseline": False, "lanes": {}})


ENUM_MAP = {"kind": "map", "value_kind": "enum", "options": ["human", "runner"], "label": "L", "key": ["checkpoints"]}


def test_an_enum_map_value_outside_its_options_is_a_problem():
    got = js([DOM_STUB, "settings.js"], "[problemOf(args, {a: 'runner'}), problemOf(args, {a: 'ask'}),"
              " problemOf({...args, value_kind: 'text', options: undefined}, {a: 'ask'})]", ENUM_MAP)
    assert got == [None, "each value must be one of human, runner", None]


def test_an_enum_map_renders_a_select_and_keeps_an_unknown_value():
    tree = TREE_EL.replace("x.tag === 'input'", "x.tag === 'input' || x.tag === 'select'")
    assert tree != TREE_EL
    field = {**ENUM_MAP, "value": {"idea_answers": "ask", "plan_review": "runner"}, "target": "project", "present": True}
    got = js(USER_UI, tree + """(() => {
      const rows = [...mapInput(args, 'id', scope).children[0].children];
      const selects = rows.map((row) => row.children[1]);
      const seen = {tags: selects.map((s) => s.tag), options: selects.map((s) => s.children.map((o) => o.p.text)),
                    invalid: selects.map((s) => s.p['aria-invalid'] || null)};
      selects[0].value = 'human'; selects[0].on.change();
      seen.edits = [...scope.edits.values()].map((e) => e.value);
      return seen; })()""", field)
    assert got["tags"] == ["select", "select"]
    assert got["options"] == [["ask", "human", "runner"], ["human", "runner"]]
    assert got["invalid"] == ["true", None]
    assert got["edits"] == [{"idea_answers": "human", "plan_review": "runner"}]


PRICE_COLUMNS = ["input", "output", "cache_read", "cache_write_5m", "cache_write_1h"]
PRICE_ROW = dict(zip(PRICE_COLUMNS, [3, 15, 0.3, 3.75, 6]))
PRICES = {"key": ["agents", "claude", "prices"], "label": "Prices (USD per 1M tokens)", "kind": "table", "columns": PRICE_COLUMNS,
          "value_kind": "number", "min": 0, "target": "project"}
# TREE_EL with a focus() on every element, which the table's add button calls.
PRICE_TREE = TREE_EL.replace("classList:", "focus() {}, classList:")
# A price table as a plain structure: header texts, and per row its name input, cell inputs and the text of its last cell.
PRICE_TREE += """var shape = (field) => {
  const root = tableInput(field, 'id', scope);
  const table = root.children[0];
  const kids = (n) => n.children;
  const header = kids(kids(table.children[0])[0]).map((th) => th.p.text);
  const rows = () => kids(table.children[1]).map((tr) => { const cells = kids(tr);
    return {name: kids(cells[0])[0], cells: cells.slice(1, -1).map((td) => kids(td)[0]), last: kids(cells[cells.length - 1]),
            tr: tr}; });
  return {root, header, rows};
};
var typed = (input, text) => { input.value = text; input.on.input(); };
var edits = () => [...scope.edits.values()].map((e) => e.value);
"""


def test_a_price_table_problem_mirrors_the_server():
    def row(**kw):
        return {**PRICE_ROW, **kw}

    cases = [{"m": row()}, {"m": row(input=None)}, {"m": row(input=-1)}, {"m": row(input="abc")}, {"m": {**row(), "batch": 1}},
             {"m": {k: v for k, v in PRICE_ROW.items() if k != "output"}}, [], {}]
    got = js([DOM_STUB, "settings.js"], "args.cases.map((c) => problemOf(args.field, c))", {"field": PRICES, "cases": cases})
    assert got == [None, "m input needs a value", "m input must be at least 0", "m input must be a number",
                   "m has an unknown column batch", "m must hold exactly " + ", ".join(PRICE_COLUMNS), "must map names to rows", None]


def test_the_price_table_collects_every_cell_it_shows():
    field = {**PRICES, "value": {"a": PRICE_ROW}, "present": False}
    got = js(USER_UI, PRICE_TREE + """(() => {
      const t = shape(args); const seen = {header: t.header};
      const first = t.rows()[0];
      seen.first = {name: first.name.value, cells: first.cells.map((c) => c.value), last: first.last.map((x) => x.tag + ':' + (x.p.text || ''))};
      const add = t.root.children[1].children[0];
      seen.add = add.p.text;
      add.p.onclick();
      const fresh = t.rows()[1];
      typed(fresh.name, 'm');
      fresh.cells.forEach((c, i) => typed(c, String(i + 1)));
      seen.full = edits();
      typed(fresh.cells[2], '');
      seen.blank = edits();
      typed(fresh.name, '');
      seen.nameless = edits();
      return seen; })()""", field)
    assert got["header"] == ["model", *PRICE_COLUMNS, ""]
    assert got["first"]["name"] == "a" and got["first"]["cells"] == ["3", "15", "0.3", "3.75", "6"]
    assert got["first"]["last"] == ["span:inherited"]  # a row of a lower layer has no remove button
    assert got["add"] == "+ Add a model"
    assert got["full"] == [{"a": PRICE_ROW, "m": dict(zip(PRICE_COLUMNS, [1, 2, 3, 4, 5]))}]
    assert got["blank"] == [{"a": PRICE_ROW, "m": {**dict(zip(PRICE_COLUMNS, [1, 2, 3, 4, 5])), "cache_read": None}}]
    assert got["nameless"] == []  # a row with no name is left out, so the edit is the table as it was


def test_a_pack_price_row_can_be_removed():
    field = {**PRICES, "value": {"a": PRICE_ROW, "b": PRICE_ROW}, "inherited": {"a": PRICE_ROW}, "present": True}
    got = js(USER_UI, PRICE_TREE + """(() => {
      const t = shape(args);
      const before = t.rows().map((r) => r.last.map((x) => x.tag));
      t.rows()[1].last[0].p.onclick();
      return {before, after: t.rows().length, edits: edits()}; })()""", field)
    assert got["before"] == [["span"], ["button"]]  # `a` is below the pack's file: no remove button
    assert got["after"] == 1 and got["edits"] == [{"a": PRICE_ROW}]


def test_price_table_labels_are_text():
    name = "<img src=x>"
    field = {**PRICES, "value": {name: PRICE_ROW}, "present": True}
    got = js(USER_UI, PRICE_TREE + """(() => { const first = shape(args).rows()[0];
      return {name: first.name.value, labels: first.cells.map((c) => c.p['aria-label'])}; })()""", field)
    assert got["name"] == name
    assert got["labels"][0] == "Prices (USD per 1M tokens): <img src=x> input"
    assert got["labels"] == [f"Prices (USD per 1M tokens): {name} {c}" for c in PRICE_COLUMNS]
