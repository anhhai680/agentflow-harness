"""`agentflow backlog import`: the first `backlog.yml`, written from a capability map or from spec files."""

from __future__ import annotations

import dataclasses
import json
import os
from pathlib import Path

import pytest
from agentflow import backlog_cards, backlog_file, backlog_import, finished, module_queue, platform_compat, work_source
from agentflow.flow import main
from agentflow.state import runs_root

from conftest import ENGINE, land_on_origin, run_git
from fake_ado import FakeAdo, relation
from test_backlog_boards import PRED, rig

GH_BIN = ENGINE / "tests" / "bin"
MAP = """# Capability map

| Module id | Responsibility | Depends on | Spec |
|---|---|---|---|
| `platform` | The base layer | — | SPEC-platform |
| `staff-auth` | Staff sign-in | platform | SPEC-staff-auth |
| `crm` | The customer record | platform | SPEC-crm |
| `settings` | Settings | staff-auth | SPEC-settings |
"""
PLAN_DONE = "# Plan\n\n**Spec:** `docs/specs/{spec}`\n\n### Task 1: One\n\n- [x] done\n"
PLAN_OPEN = "# Plan\n\n**Spec:** `docs/specs/{spec}`\n\n### Task 1: One\n\n- [x] done\n\n### Task 2: Two\n\n- [ ] open\n"


def write(root: Path, rel: str, text: str) -> None:
    target = root / rel
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")


@pytest.fixture
def fr(flow_repo, monkeypatch, tmp_path):
    """`flow_repo` with the fake `gh` first on PATH (nothing merged) and the pack installed for the CLI."""
    monkeypatch.setenv("PATH", f"{GH_BIN}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("FAKE_GH_LOG", str(tmp_path / "gh.log"))
    monkeypatch.delenv("FAKE_GH_FAIL", raising=False)
    monkeypatch.delenv("FAKE_GH_JSON", raising=False)
    flow_repo.install_pack()
    return flow_repo


@pytest.fixture
def cm(fr):
    """A repository whose work source is a capability map of four modules."""
    write(fr.root, "docs/specs/CAPABILITY-MAP.md", MAP)
    return fr


@pytest.fixture
def sp(fr):
    """A repository whose work source is `specs`: `b` and `c` have no dependencies, `a` depends on `c`."""
    fr.configure({"work_source": {"kind": "specs", "path": None}})
    fr.install_pack()
    write(fr.root, "docs/specs/SPEC-a.md", "# Spec: A\n\nDepends on: c\n\n## Goal\n")
    write(fr.root, "docs/specs/SPEC-b.md", "# Spec: B\n\nDepends on: none\n\n## Goal\n")
    write(fr.root, "docs/specs/SPEC-c.md", "# Spec: C\n\nDepends on: none\n\n## Goal\n")
    return fr


def built(fr):
    items, notes = backlog_import.build(fr.cfg, fr.root)
    return {i.id: i for i in items}, [i.id for i in items], notes


# --------------------------------------------------------------------------- from a capability map


def test_a_capability_map_gives_open_items_in_row_order_then_done_alphabetically(cm):
    finished.mark(cm.root, "settings", "me")
    finished.mark(cm.root, "crm", "me")
    by_id, order, _ = built(cm)
    assert order == ["platform", "staff-auth", "crm", "settings"]
    assert [by_id[i].status for i in order] == ["ready", "ready", "done", "done"]
    assert by_id["staff-auth"].deps == ["platform"]
    assert by_id["staff-auth"].title == "Staff sign-in"  # the row's responsibility


def test_row_order_is_kept_when_it_is_not_alphabetical(cm):
    write(cm.root, "docs/specs/CAPABILITY-MAP.md", MAP.replace("`crm`", "`aaa`", 1))
    _, order, _ = built(cm)
    assert order == ["platform", "staff-auth", "aaa", "settings"]


def test_a_module_the_last_assessment_recorded_done_is_done(cm, tmp_path):
    land_on_origin(cm, tmp_path, {"docs/specs/SPEC-platform.md": "# Spec: Platform\n\nStatus: shipped\n"})
    by_id, order, _ = built(cm)
    assert by_id["platform"].status == "done"
    assert order == ["staff-auth", "crm", "settings", "platform"]
    assert finished.recorded(cm.root)["platform"] == finished.SPEC_SAYS


def test_spec_and_plan_are_set_when_the_files_exist(cm):
    write(cm.root, "docs/specs/SPEC-crm.md", "# Spec: CRM\n\nbody\n")
    write(cm.root, "docs/plans/2026-10-01-crm.md", PLAN_OPEN.format(spec="SPEC-crm.md"))
    write(cm.root, "docs/plans/2026-11-01-crm-later.md", PLAN_DONE.format(spec="SPEC-crm.md"))
    write(cm.root, "docs/plans/2026-12-01-other.md", PLAN_DONE.format(spec="SPEC-other.md"))
    by_id, _, _ = built(cm)
    assert (by_id["crm"].spec, by_id["crm"].plan) == ("docs/specs/SPEC-crm.md", "docs/plans/2026-11-01-crm-later.md")
    assert (by_id["settings"].spec, by_id["settings"].plan) == ("", "")


def test_past_the_listing_limit_the_newest_plans_are_kept(cm, monkeypatch):
    from agentflow import sources

    write(cm.root, "docs/specs/SPEC-crm.md", "# Spec: CRM\n")
    for day in ("01", "02", "03"):
        write(cm.root, f"docs/plans/2026-10-{day}-crm.md", PLAN_OPEN.format(spec="SPEC-crm.md"))
    monkeypatch.setattr(sources, "SPECS_MAX", 2)
    by_id, _, _ = built(cm)
    assert by_id["crm"].plan == "docs/plans/2026-10-03-crm.md"


def test_a_symlinked_spec_is_not_followed(cm, tmp_path):
    outside = tmp_path / "outside.md"
    outside.write_text("# Outside\n", encoding="utf-8")
    (cm.root / "docs/specs/SPEC-crm.md").symlink_to(outside)
    by_id, _, _ = built(cm)
    assert by_id["crm"].spec == ""


def test_the_capability_map_file_and_readmes_are_not_orphans(cm):
    write(cm.root, "docs/specs/README.md", "# Readme\n")
    by_id, _, notes = built(cm)
    assert set(by_id) == {"platform", "staff-auth", "crm", "settings"}
    assert any("README.md" in n for n in notes)


# --------------------------------------------------------------------------- from specs


def test_specs_give_dependency_order_then_done(sp):
    _, order, _ = built(sp)
    assert order == ["b", "c", "a"]
    finished.mark(sp.root, "b", "me")
    by_id, order, _ = built(sp)
    assert order == ["c", "a", "b"]
    assert by_id["a"].deps == ["c"]
    assert by_id["b"].title == "Spec: B"  # the spec's first heading
    assert by_id["b"].status == "done"
    assert by_id["b"].spec == "docs/specs/SPEC-b.md"


def test_a_dependency_cycle_is_listed_last_with_a_note(sp):
    write(sp.root, "docs/specs/SPEC-c.md", "# Spec: C\n\nDepends on: a\n\n## Goal\n")
    _, order, notes = built(sp)
    assert order == ["b", "a", "c"]
    assert any("cycle" in n for n in notes)


def test_a_dependency_that_is_done_does_not_hold_an_item_back(sp):
    finished.mark(sp.root, "c", "me")
    _, order, _ = built(sp)
    assert order == ["a", "b", "c"]


# --------------------------------------------------------------------------- orphans


def test_orphan_specs_follow_the_source_open_items(sp):
    write(sp.root, "docs/specs/notes-on-x.md", "# Notes on X\n\nStatus: done\n")
    write(sp.root, "docs/specs/y-idea.md", "# The Y idea\n")
    write(sp.root, "docs/specs/z-sub/z-plan.md", "# Z\n\n## Goal\n")
    write(sp.root, "docs/plans/2026-10-01-y.md", PLAN_OPEN.format(spec="y-idea.md"))
    by_id, order, notes = built(sp)
    assert order == ["b", "c", "a", "y-idea", "z-plan", "notes-on-x"]
    assert (by_id["y-idea"].status, by_id["y-idea"].title) == ("ready", "The Y idea")
    assert by_id["y-idea"].spec == "docs/specs/y-idea.md"
    assert by_id["y-idea"].plan == "docs/plans/2026-10-01-y.md"
    assert by_id["notes-on-x"].status == "done"  # its header says so
    assert not any(i.spec.startswith("docs/plans") for i in by_id.values())  # a plan is not an orphan
    assert any("3 spec file" in n for n in notes)


def test_an_orphan_is_done_when_every_plan_naming_it_is_ticked(sp):
    write(sp.root, "docs/specs/y-idea.md", "# Y\n")
    write(sp.root, "docs/specs/w-idea.md", "# W\n")
    write(sp.root, "docs/specs/v-idea.md", "# V\n")
    write(sp.root, "docs/plans/2026-10-01-y-one.md", PLAN_DONE.format(spec="y-idea.md"))
    write(sp.root, "docs/plans/2026-10-02-y-two.md", PLAN_DONE.format(spec="y-idea.md"))
    write(sp.root, "docs/plans/2026-10-01-w-one.md", PLAN_DONE.format(spec="w-idea.md"))
    write(sp.root, "docs/plans/2026-10-02-w-two.md", PLAN_OPEN.format(spec="w-idea.md"))
    by_id, _, _ = built(sp)
    assert (by_id["y-idea"].status, by_id["w-idea"].status, by_id["v-idea"].status) == ("done", "ready", "ready")


def test_an_orphan_id_comes_from_the_spec_file_pattern_and_is_made_unique(sp):
    write(sp.root, "docs/specs/z/SPEC-b.md", "# Another B\n")  # fits spec_file: id `b`, which is taken
    write(sp.root, "docs/specs/My Notes_v2.md", "# Notes\n")
    by_id, order, notes = built(sp)
    assert "b-2" in by_id and "my-notes_v2" in by_id
    assert by_id["b-2"].spec == "docs/specs/z/SPEC-b.md"
    assert any("b-2" in n for n in notes)
    assert len(set(order)) == len(order)


def test_an_orphan_whose_path_an_item_cannot_name_is_left_out_with_a_note(sp, capsys):
    write(sp.root, "docs/specs/back\\slash.md", "# Back\n")
    write(sp.root, "docs/specs/-dash.md", "# Dash\n")
    write(sp.root, "docs/specs/" + "/".join(["l" * 100] * 3) + "/long.md", "# Long\n")  # over PATH_MAX
    by_id, order, notes = built(sp)
    assert order == ["b", "c", "a", "dash"]  # `docs/specs/-dash.md` starts with `d`: only a leading `-` is refused
    assert sum("is left out: an item's spec can't name it" in n for n in notes) == 2
    assert not any("would carry" in n for n in notes)
    assert main(["backlog", "import", "--dry-run"]) == 0  # the command too: a note, never a traceback
    assert "can't name it" in capsys.readouterr().err


def test_a_problem_the_rendered_file_would_carry_is_a_note(sp, monkeypatch):
    real = backlog_file.parse

    def parse(text):
        items, problems = real(text)
        return items, [*problems, backlog_file.Problem("error", "items[0].lane", "x"),
                       backlog_file.Problem("warning", "items[1].owner", "y")]

    monkeypatch.setattr(backlog_file, "parse", parse)
    _, _, notes = built(sp)
    assert "note: the file would carry an error: items[0].lane: x" in notes
    assert "note: the file would carry a warning: items[1].owner: y" in notes


# --------------------------------------------------------------------------- form cards


def add_card(repo: Path, card_id: str, label: str, new_module: dict | None = None, then: tuple[str, ...] = ()) -> None:
    from agentflow.events import EventLog

    log = EventLog(runs_root(repo) / backlog_cards.LOG_NAME)
    log.append("item_added", id=card_id, lane="feature", kind="module", label=label, source="form",
               params={"module": (new_module or {}).get("module", "x")}, new_module=new_module)
    for kind in then:
        log.append(kind, id=card_id)


def test_a_card_with_a_new_module_becomes_a_backlog_item_and_another_is_left_out_with_a_note(sp):
    add_card(sp.root, "card-1", "idea-x — try X", {"module": "idea-x", "responsibility": "try X", "deps": ["b"]})
    add_card(sp.root, "card-2", "fix the thing")
    add_card(sp.root, "card-3", "started", {"module": "idea-y", "responsibility": "y", "deps": []}, ("item_started",))
    by_id, order, notes = built(sp)
    assert order[-1] == "idea-x"
    assert (by_id["idea-x"].status, by_id["idea-x"].title, by_id["idea-x"].deps) == ("backlog", "idea-x — try X", ["b"])
    assert "idea-y" not in by_id
    assert any("card-2" in n for n in notes) and any("card-3" in n for n in notes)


# --------------------------------------------------------------------------- the queue lock


def test_a_queue_that_holds_the_lock_is_not_waited_for(cm):
    finished.mark(cm.root, "crm", "me")
    with module_queue.queue_lock(cm.root):
        # flock is per open file description, so a second open in this process finds the lock held
        by_id, _, notes = built(cm)
    assert by_id["crm"].status == "done"
    assert any("queue lock" in n for n in notes)


# --------------------------------------------------------------------------- the command


def read(root: Path) -> list[backlog_file.BacklogItem]:
    found, problems = backlog_file.read(root / "backlog.yml")
    assert problems == []
    return found


def test_dry_run_prints_the_file_and_creates_nothing(cm, capsys):
    assert main(["backlog", "import", "--dry-run"]) == 0
    out, err = capsys.readouterr()
    assert out.startswith(backlog_file.HEADER)
    assert [i.id for i in backlog_file.parse(out)[0]] == ["platform", "staff-auth", "crm", "settings"]
    assert err == ""
    assert not (cm.root / "backlog.yml").exists()


def test_dry_run_puts_the_notes_on_stderr(sp, capsys):
    write(sp.root, "docs/specs/README.md", "# Readme\n")
    assert main(["backlog", "import", "--dry-run"]) == 0
    out, err = capsys.readouterr()
    assert "README" not in out
    assert "note: " in err


def test_the_real_run_writes_the_file_and_prints_the_line_to_switch_to(cm, capsys):
    assert main(["backlog", "import"]) == 0
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"wrote {cm.root / 'backlog.yml'}")
    assert out[-1] == "work_source: {kind: backlog, path: backlog.yml}"
    assert [i.id for i in read(cm.root)] == ["platform", "staff-auth", "crm", "settings"]
    assert "capability_map" in (cm.root / ".agentflow/config.yaml").read_text(encoding="utf-8")  # the config is not edited


def test_the_written_file_is_a_work_source_that_reads_back(cm):
    finished.mark(cm.root, "platform", "me")
    assert main(["backlog", "import"]) == 0
    cm.configure({"work_source": {"kind": "backlog", "path": None}})
    assert [i.id for i in work_source.items(cm.cfg, cm.root)] == ["staff-auth", "crm", "settings", "platform"]
    assert work_source.item(cm.cfg, cm.root, "platform").status == "done"
    assert work_source.problems(cm.cfg, cm.root) == []


def test_an_existing_backlog_file_is_refused_and_left_alone(cm, capsys):
    write(cm.root, "backlog.yml", "mine\n")
    finished.mark(cm.root, "crm", "me")
    assert main(["backlog", "import"]) == 1
    assert capsys.readouterr().out.startswith("error: ")
    assert (cm.root / "backlog.yml").read_text(encoding="utf-8") == "mine\n"
    assert (runs_root(cm.root) / finished.MARKS).exists()  # nothing moved


def test_a_backlog_pack_has_nothing_to_import(cm, capsys):
    cm.configure({"work_source": {"kind": "backlog", "path": None}})
    cm.install_pack()
    assert main(["backlog", "import"]) == 1
    assert "nothing to import" in capsys.readouterr().out
    assert not (cm.root / "backlog.yml").exists()


def test_a_symlinked_backlog_file_is_refused(cm, tmp_path, capsys):
    (cm.root / "backlog.yml").symlink_to(tmp_path / "elsewhere.yml")
    assert main(["backlog", "import"]) == 1
    assert capsys.readouterr().out.startswith("error: ")
    assert not (tmp_path / "elsewhere.yml").exists()


# --------------------------------------------------------------------------- the done marks


def test_import_moves_the_done_marks_aside_so_none_still_counts(cm):
    finished.mark(cm.root, "crm", "me")
    assert finished.recorded(cm.root)["crm"] == finished.BY_HAND
    assert main(["backlog", "import"]) == 0
    root = runs_root(cm.root)
    assert not (root / finished.MARKS).exists()
    assert json.loads((root / backlog_import.IMPORTED).read_text(encoding="utf-8"))["crm"]["state"] == "done"
    assert read(cm.root)[-1].id == "crm" and read(cm.root)[-1].status == "done"
    assert "crm" not in finished.recorded(cm.root)  # a mark-only module is no longer done


def test_a_mark_left_over_after_import_does_not_make_a_ready_item_done(cm):
    finished.mark(cm.root, "crm", "me")
    assert main(["backlog", "import"]) == 0
    backlog_file.set_fields(cm.root / "backlog.yml", "crm", {"status": "ready"})
    finished.mark(cm.root, "crm", "me")  # a stale mark written again (an old tool, or a copy of the state dir)
    cm.configure({"work_source": {"kind": "backlog", "path": None}})
    assert "crm" not in finished.recorded(cm.root, hand_marks=work_source.hand_marks(cm.cfg))
    assert work_source.item(cm.cfg, cm.root, "crm").status == "ready"


def test_import_refuses_when_the_imported_marks_file_exists_and_writes_nothing(cm, capsys):
    finished.mark(cm.root, "crm", "me")
    imported = runs_root(cm.root) / backlog_import.IMPORTED
    imported.write_text("{}\n", encoding="utf-8")
    assert main(["backlog", "import"]) == 1
    assert "already exists" in capsys.readouterr().out
    assert not (cm.root / "backlog.yml").exists()
    assert imported.read_text(encoding="utf-8") == "{}\n"
    assert (runs_root(cm.root) / finished.MARKS).exists()


def test_a_dry_run_leaves_the_done_marks_in_place(cm, capsys):
    finished.mark(cm.root, "crm", "me")
    assert main(["backlog", "import", "--dry-run"]) == 0
    assert (runs_root(cm.root) / finished.MARKS).exists()
    assert "crm" in capsys.readouterr().out


def test_a_marks_file_that_is_a_directory_or_a_symlink_is_refused_before_anything_is_written(cm, capsys):
    marks = runs_root(cm.root) / finished.MARKS
    marks.mkdir(parents=True)
    assert main(["backlog", "import"]) == 1
    assert "not a regular file" in capsys.readouterr().out
    assert not (cm.root / "backlog.yml").exists()
    marks.rmdir()
    marks.symlink_to(cm.root / "README.md")
    assert main(["backlog", "import"]) == 1
    assert "not a regular file" in capsys.readouterr().out
    assert not (cm.root / "backlog.yml").exists()
    assert marks.is_symlink()


def test_a_symlinked_lock_file_is_refused_before_anything_is_written(cm, capsys):
    finished.mark(cm.root, "crm", "me")
    lock = runs_root(cm.root) / finished.LOCK
    lock.unlink()
    lock.symlink_to(cm.root / "README.md")
    assert main(["backlog", "import"]) == 1
    assert "symlink" in capsys.readouterr().out
    assert not (cm.root / "backlog.yml").exists()
    assert (runs_root(cm.root) / finished.MARKS).exists()


def test_a_dry_run_says_when_a_real_import_would_be_refused(cm, capsys):
    finished.mark(cm.root, "crm", "me")
    (runs_root(cm.root) / backlog_import.IMPORTED).write_text("{}\n", encoding="utf-8")
    assert main(["backlog", "import", "--dry-run"]) == 0
    assert "a real import would be refused" in capsys.readouterr().err


def test_a_move_that_fails_after_the_write_names_the_file_the_notes_the_switch_line_and_the_failure(cm, monkeypatch, capsys):
    finished.mark(cm.root, "crm", "me")
    real = os.rename

    def refuse(src, dst, *args, **kwargs):
        if Path(src).name == finished.MARKS:
            raise PermissionError(13, "Permission denied")
        return real(src, dst, *args, **kwargs)

    monkeypatch.setattr(backlog_import.os, "rename", refuse)
    assert main(["backlog", "import"]) == 1
    out = capsys.readouterr().out.splitlines()
    assert out[0].startswith(f"wrote {cm.root / 'backlog.yml'}")
    assert any(line.startswith("note: ") for line in out)
    assert any("could not move" in line and "Permission denied" in line for line in out)
    assert out[-1] == "work_source: {kind: backlog, path: backlog.yml}"
    assert [i.id for i in read(cm.root)][-1] == "crm"  # the file is there and fine
    assert (runs_root(cm.root) / finished.MARKS).exists()
    assert not (runs_root(cm.root) / backlog_import.IMPORTED).exists()


def test_the_moved_line_is_printed_only_when_the_marks_were_moved(cm, capsys):
    assert main(["backlog", "import"]) == 0  # no marks file: nothing to move
    assert "moved runs/" not in capsys.readouterr().out


# --------------------------------------------------------------------------- from Azure Boards (issue-161, task 11)

BOARDS_BACKLOG = "version: 1\nitems:\n  - id: other\n    title: Other\n    status: ready\n"
NOTHING = "nothing to add: every synced work item is already in backlog.yml or skipped"


def boards_setup(flow_repo, monkeypatch, ado, extra=None, file=True):
    """An Azure Boards repository with a backlog work source, a bug (5), a story (7) that runs after the bug and an epic
    (9); `backlog.yml` is committed with one item unless `file` is false."""
    state = rig(flow_repo, ado, monkeypatch, {"work_source": {"kind": "backlog", "path": None}, **(extra or {})})
    state.add_item(5, kind="Bug", title="Crash on login")
    state.add_item(7, kind="User Story", title="Login with SSO", relations=[relation(PRED, 5)])
    state.add_item(9, kind="Epic", title="Single sign-on")
    if file:
        (flow_repo.root / "backlog.yml").write_text(BOARDS_BACKLOG, encoding="utf-8")
        run_git(flow_repo.root, "add", "backlog.yml")
        run_git(flow_repo.root, "commit", "-q", "-m", "backlog")
    return state


@pytest.fixture
def ado():
    with FakeAdo() as fake:
        yield fake


@pytest.fixture
def boards_flow(flow_repo, ado, monkeypatch):
    boards_setup(flow_repo, monkeypatch, ado)
    flow_repo.ado = ado
    return flow_repo


def sha_of(path: Path) -> str:
    import hashlib

    return hashlib.sha256(path.read_bytes()).hexdigest()


def test_first_run_appends_and_counts(boards_flow):
    head = run_git(boards_flow.root, "rev-parse", "HEAD")
    out, err, code = backlog_import.run_boards(boards_flow.cfg, boards_flow.root, False)
    assert (code, err) == (0, [])
    assert out == [
        "wrote backlog.yml (2 items added, 1 skipped; not committed)",
        "AB#5 runs in bug: it stays a Backlog card",
        "AB#7: its predecessor AB#5 is not in backlog.yml, so depends_on leaves it out",
    ]
    items = {i.id: i for i in read(boards_flow.root)}
    assert list(items) == ["other", "ab-7", "ab-9"]
    assert (items["ab-7"].title, items["ab-7"].issue, items["ab-7"].lane, items["ab-7"].status, items["ab-7"].deps) == (
        "Login with SSO", 7, "feature", "backlog", [])
    assert (items["ab-9"].issue, items["ab-9"].status) == (9, "backlog")
    assert run_git(boards_flow.root, "status", "--porcelain", "--", "backlog.yml") == " M backlog.yml\n"
    assert run_git(boards_flow.root, "rev-parse", "HEAD") == head  # nothing is committed


def test_second_run_adds_nothing_bytes_unchanged(boards_flow):
    backlog_import.run_boards(boards_flow.cfg, boards_flow.root, False)
    path = boards_flow.root / "backlog.yml"
    before = path.read_bytes()
    out, err, code = backlog_import.run_boards(boards_flow.cfg, boards_flow.root, False)
    assert (code, err) == (0, [])
    assert out == [NOTHING, "AB#5 runs in bug: it stays a Backlog card", "AB#7 is already item ab-7",
                   "AB#9 is already item ab-9"]
    assert path.read_bytes() == before


def test_a_predecessor_added_by_the_same_import_is_a_dependency(flow_repo, ado, monkeypatch):
    state = boards_setup(flow_repo, monkeypatch, ado)
    state.add_item(11, kind="User Story", title="After SSO", relations=[relation(PRED, 7)])
    out, _, _ = backlog_import.run_boards(flow_repo.cfg, flow_repo.root, False)
    assert out[0] == "wrote backlog.yml (3 items added, 1 skipped; not committed)"
    assert {i.id: i.deps for i in read(flow_repo.root)}["ab-11"] == ["ab-7"]


def test_dry_run_writes_nothing(boards_flow):
    path = boards_flow.root / "backlog.yml"
    before = sha_of(path)
    out, err, code = backlog_import.run_boards(boards_flow.cfg, boards_flow.root, True)
    assert code == 0
    assert [i.id for i in backlog_file.parse("\n".join(out) + "\n")[0]] == ["ab-7", "ab-9"]
    assert err == ["AB#5 runs in bug: it stays a Backlog card",
                   "AB#7: its predecessor AB#5 is not in backlog.yml, so depends_on leaves it out"]
    assert sha_of(path) == before


def test_no_file_creates_it(flow_repo, ado, monkeypatch):
    boards_setup(flow_repo, monkeypatch, ado, file=False)
    assert not (flow_repo.root / "backlog.yml").exists()
    out, _, code = backlog_import.run_boards(flow_repo.cfg, flow_repo.root, False)
    assert code == 0 and out[0] == "wrote backlog.yml (2 items added, 1 skipped; not committed)"
    assert [i.id for i in read(flow_repo.root)] == ["ab-7", "ab-9"]


@pytest.mark.parametrize("extra, text", [
    ({"tracker": {"kind": "github"}}, "backlog import --from azure-boards needs tracker.kind azure_boards"),
    ({"work_source": {"kind": "specs", "path": None}}, "this needs work_source kind backlog (it is spec files here)"),
    ({"dashboard": {"backlog": {"module_lane": None}}},
     "set dashboard.backlog.module_lane to the lane imported items run in"),
    ({"azure_boards": {"sync_tag": ""}}, 'set azure_boards.sync_tag to a tag, or "*", to choose what to import'),
], ids=["tracker", "work_source", "module_lane", "sync_tag"])
def test_refusals(flow_repo, ado, monkeypatch, extra, text):
    boards_setup(flow_repo, monkeypatch, ado, extra)
    before, requests = sha_of(flow_repo.root / "backlog.yml"), len(ado.requests)
    with pytest.raises(ValueError) as caught:
        backlog_import.run_boards(flow_repo.cfg, flow_repo.root, False)
    assert str(caught.value) == text
    assert len(ado.requests) == requests
    assert sha_of(flow_repo.root / "backlog.yml") == before


def test_azure_off_is_the_parked_line(boards_flow):
    from agentflow.integrations import PARKED_LINE, Switches

    off = dataclasses.replace(boards_flow.cfg, switches=Switches(github=True, azure_devops=False))
    requests = len(boards_flow.ado.requests)
    with pytest.raises(ValueError) as caught:
        backlog_import.run_boards(off, boards_flow.root, False)
    assert str(caught.value) == PARKED_LINE["azure_devops"]
    assert len(boards_flow.ado.requests) == requests


def test_changed_between_read_and_write_is_stale(boards_flow, monkeypatch):
    from agentflow import tracker_azure

    path = boards_flow.root / "backlog.yml"
    edited = BOARDS_BACKLOG.replace("title: Other", "title: Edited by hand")
    real = tracker_azure.AzureTracker.read_cards

    def read_then_edit(self):
        found = real(self)
        path.write_text(edited, encoding="utf-8")  # an editor saves while the work items are being read
        return found

    monkeypatch.setattr(tracker_azure.AzureTracker, "read_cards", read_then_edit)
    with pytest.raises(backlog_file.Stale):
        backlog_import.run_boards(boards_flow.cfg, boards_flow.root, False)
    assert path.read_text(encoding="utf-8") == edited


def test_read_failure_is_kind_only(boards_flow):
    path = boards_flow.root / "backlog.yml"
    before = sha_of(path)
    state = boards_flow.ado.boards()
    state.fail("POST", "wit/wiql", 503)
    with pytest.raises(ValueError) as caught:
        backlog_import.run_boards(boards_flow.cfg, boards_flow.root, False)
    assert str(caught.value) == "could not read Azure Boards: server"
    assert sha_of(path) == before


def test_import_from_boards_refuses_a_symlinked_backlog_file(boards_flow):
    path = boards_flow.root / "backlog.yml"
    path.unlink()
    (boards_flow.root / "elsewhere.yml").write_text(BOARDS_BACKLOG, encoding="utf-8")
    path.symlink_to("elsewhere.yml")
    with pytest.raises(ValueError, match="symlink"):
        backlog_import.run_boards(boards_flow.cfg, boards_flow.root, False)
    assert (boards_flow.root / "elsewhere.yml").read_text(encoding="utf-8") == BOARDS_BACKLOG


def test_cli_from_choices(boards_flow, capsys):
    boards_flow.install_pack()
    with pytest.raises(SystemExit) as caught:
        main(["backlog", "import", "--from", "jira"])
    assert caught.value.code == 2
    capsys.readouterr()
    assert main(["backlog", "import", "--from", "azure-boards", "--dry-run"]) == 0
    out, err = capsys.readouterr()
    assert [i.id for i in backlog_file.parse(out)[0]] == ["ab-7", "ab-9"]
    assert "AB#5 runs in bug" in err
    assert main(["backlog", "import", "--from", "azure-boards"]) == 0
    assert capsys.readouterr().out.splitlines()[0] == "wrote backlog.yml (2 items added, 1 skipped; not committed)"
    assert main(["backlog", "import", "--from", "azure-boards"]) == 0  # a second run has nothing to add
    assert capsys.readouterr().out.splitlines()[0] == NOTHING


def test_moving_the_hand_marks_takes_their_lock_through_the_platform_seam(tmp_path, monkeypatch):
    taken = []
    real = platform_compat.lock

    def spy(target, *, blocking=True):
        taken.append(blocking)
        real(target, blocking=blocking)

    monkeypatch.setattr(platform_compat, "lock", spy)
    root = runs_root(tmp_path)
    root.mkdir(parents=True)
    (root / finished.MARKS).write_text("{}", encoding="utf-8")
    assert backlog_import._move_marks(tmp_path) is True
    assert taken == [True]
    assert (root / backlog_import.IMPORTED).is_file()
