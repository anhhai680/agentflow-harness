"""`detect` on a GitLab repository: the gates it reads from `.gitlab-ci.yml` at the base branch."""

from __future__ import annotations

import sys
import textwrap

import pytest

import agentflow
from agentflow import detect
from agentflow.detect import Detected
from agentflow.tests.test_detect import ci, gate_runs, make, notes_text

__all__ = ["make"]  # fixtures

SKIPPED = ".gitlab-ci.yml: skipped, "
GOOD = "good:\n  script: npm test\n"


def read(make, text: str, files: dict[str, str] | None = None) -> Detected:
    return detect.detect(make({".gitlab-ci.yml": textwrap.dedent(text), **(files or {})}), gitlab=True)


# --- gates and names ------------------------------------------------------------------------------------------------

def test_a_job_with_one_check_names_its_gate(make):
    found = read(make, "unit-tests:\n  script:\n    - npm ci\n    - npm test\n")
    assert gate_runs(found) == {"unit_tests": "npm test"}
    assert found.gate_source == "ci" and found.ci_test_jobs == ("unit-tests",)


def test_a_job_with_several_checks_adds_the_word(make):
    assert gate_runs(read(make, "ci:\n  script: [npm run lint, [npm test, npm run build]]\n")) == {
        "ci_lint": "npm run lint", "ci_test": "npm test"}


def test_one_check_written_twice_is_still_one_check(make):
    assert gate_runs(read(make, "ci:\n  script: [npm test, npm test]\n")) == {"ci": "npm test"}


@pytest.mark.parametrize("job, name", [('"測試"', "npm_test"), ("audit", "audit_2"), ("42", "42")])
def test_odd_job_names(make, job, name):
    found = read(make, f"{job}:\n  script: npm test\n")
    assert gate_runs(found) == {name: "npm test"} and found.probe is None


def test_the_same_command_in_two_jobs_is_one_gate(make):
    assert gate_runs(read(make, "a:\n  script: npm test\nb:\n  script: npm test\n")) == {"a": "npm test"}


def test_ci_steps_have_no_name_and_no_folder(make):
    repo = make({".gitlab-ci.yml": "ci:\n  script: [npm ci, npm test, npm run build]\n"})
    assert detect.ci_steps(repo, gitlab=True)[0] == [("", "npm test", ""), ("", "npm run build", "")]


def test_an_item_of_several_lines_is_one_gate(make):
    runs = gate_runs(read(make, "t:\n  script:\n    - |\n      npm run lint\n      npm test\n"))
    assert list(runs) == ["t"]
    assert runs["t"].startswith("bash --noprofile --norc -eo pipefail -c ")
    assert "npm run lint\nnpm test" in runs["t"]


@pytest.mark.parametrize("keyword", ["default", "include", "stages", "variables", "workflow", "spec", "image",
                                     "services", "cache", "before_script", "after_script", "types"])
def test_a_global_keyword_is_no_job(make, keyword):
    found = read(make, f"{keyword}:\n  script: npm run lint\n{GOOD}")
    assert gate_runs(found) == {"good": "npm test"}
    assert f".gitlab-ci.yml/{keyword}" not in notes_text(found)


def test_hidden_jobs_give_no_gate_and_one_note_that_lists_them(make):
    found = read(make, f".base:\n  script: npm run lint\n.other:\n  script: tox\n{GOOD}")
    assert gate_runs(found) == {"good": "npm test"}
    notes = [n for n in found.notes if ".base" in n or ".other" in n]
    assert len(notes) == 1 and ".base" in notes[0] and ".other" in notes[0]


def test_a_long_list_of_hidden_jobs_is_cut(make):
    found = read(make, "".join(f".h{n}: {{}}\n" for n in range(13)) + GOOD)
    note = next(n for n in found.notes if ".h0" in n)
    assert ".h9" in note and ".h10" not in note and "and 3 more" in note


def test_include_is_one_note_without_its_paths(make):
    text = f"include:\n  - local: ci/more.yml\n  - remote: https://ci.example.invalid/t.yml\n{GOOD}"
    found = read(make, text)
    assert len([n for n in found.notes if "include:" in n]) == 1
    assert "more.yml" not in notes_text(found) and "example.invalid" not in notes_text(found)


# --- which files are read -------------------------------------------------------------------------------------------

def test_gitlab_jobs_come_before_the_workflow(make):
    text, flow = "t:\n  script: npm test\n", ci("- run: pytest -q")
    assert gate_runs(read(make, text, flow)) == {"t": "npm test"}
    assert "npm test" not in gate_runs(detect.detect(make({".gitlab-ci.yml": text, **flow}))).values()


def test_the_workflow_is_read_when_gitlab_gives_no_gate(make):
    found = read(make, "t:\n  script: echo hello\n", ci("- run: pytest -q"))
    assert list(gate_runs(found).values()) == ["pytest -q"]


def test_without_the_flag_the_reader_is_not_imported(make, monkeypatch):
    monkeypatch.delitem(sys.modules, "agentflow.detect_gitlab", raising=False)
    monkeypatch.delattr(agentflow, "detect_gitlab", raising=False)
    detect.detect(make({".gitlab-ci.yml": "t:\n  script: npm test\n"}))
    assert "agentflow.detect_gitlab" not in sys.modules


def test_only_the_one_file_is_read(make, monkeypatch):
    reads: list[str] = []
    real = detect._Source.read

    def record(self, path):
        reads.append(path)
        return real(self, path)

    monkeypatch.setattr(detect._Source, "read", record)
    read(make, f"include:\n  local: ci/more.yml\n{GOOD}", {"ci/more.yml": "more:\n  script: tox\n"})
    assert ".gitlab-ci.yml" in reads and "ci/more.yml" not in reads


# --- audit ----------------------------------------------------------------------------------------------------------

def _no_audit(found: Detected) -> None:
    assert "audit" not in found.gates and found.probe is None
    notes = [n for n in found.notes if "audit" in n]
    assert len(notes) == 1 and "vuln lane isn't available on GitLab" in notes[0]
    assert "gates.audit" not in notes_text(found)


def test_an_audit_job_gives_no_audit_gate(make):
    _no_audit(read(make, "audit:\n  script: [pip-audit]\n"))


def test_an_audit_step_of_a_workflow_gives_no_audit_gate_either(make):
    _no_audit(read(make, "t:\n  script: echo hello\n", ci("- run: pip-audit")))


def test_an_audit_scanner_does_not_make_a_job_one_with_several_checks(make):
    assert gate_runs(read(make, "t:\n  script: [npm audit, npm test]\n")) == {"t": "npm test"}


# --- what can't be read ---------------------------------------------------------------------------------------------

def _merge_bomb() -> str:
    lines = ["m0: &m0 {k: v}"]
    lines += [f"m{n}: &m{n}\n  <<: [*m{n - 1}, *m{n - 1}, *m{n - 1}]" for n in range(1, 13)]
    return "\n".join(lines) + "\n"


def _alias_bomb() -> str:
    lines = [".l0: &l0 [npm test]"]
    lines += [f".l{n}: &l{n} [{', '.join([f'*l{n - 1}'] * 9)}]" for n in range(1, 10)]
    return "\n".join(lines) + "\nbomb:\n  script: *l9\n"


BAD: dict[str, str] = {
    "broken YAML": "a: [",
    "second document": f"spec: {{}}\n---\n{GOOD}",
    "not a map": "- a",
    "unknown tag": "a: !vault x",
    "Python tag": "a: !!python/object/apply:os.system [x]",
    "deep nesting": f"a: {'[' * 5000}",
    "merge-key bomb": _merge_bomb(),
    "merge of a reference": "a: {<<: !reference [.b]}",
    "alias bomb in `script:`": _alias_bomb(),
    "a list that holds itself": "a:\n  script: &a [*a]\n",
    "too many jobs": GOOD + "".join(f"j{n}:\n  script: echo {n}\n" for n in range(detect.MAX_JOBS)),
    "too many commands": GOOD + "big:\n  script:\n" + "".join(
        f"    - echo {n}\n" for n in range(detect.MAX_STEPS + 1)),
}


@pytest.mark.parametrize("text", BAD.values(), ids=BAD.keys())
def test_a_file_that_cannot_be_read_is_one_note_and_no_gate(make, text):
    found = read(make, text)
    assert found.gate_source != "ci"
    assert len([n for n in found.notes if n.startswith(SKIPPED)]) == 1


def test_the_most_commands_allowed_are_read(make):
    text = "big:\n  script:\n    - npm test\n" + "".join(f"    - echo {n}\n" for n in range(detect.MAX_STEPS - 1))
    assert gate_runs(read(make, text)) == {"big": "npm test"}


@pytest.mark.parametrize("script", ["[npm test, !reference [.a, script]]", "[npm test, 3]", "{run: npm test}",
                                    "3"])
def test_a_script_that_is_not_text_skips_only_its_job(make, script):
    found = read(make, f"odd:\n  script: {script}\n{GOOD}")
    assert gate_runs(found) == {"good": "npm test"}
    assert any(n.startswith(".gitlab-ci.yml/odd: skipped, ") for n in found.notes)


@pytest.mark.parametrize("job", ["{stage: test}", "{script: []}", "{script: null}"])
def test_a_job_without_a_script_is_skipped(make, job):
    found = read(make, f"none: {job}\n{GOOD}")
    assert gate_runs(found) == {"good": "npm test"}
    assert any(n.startswith(".gitlab-ci.yml/none: skipped, ") for n in found.notes)


def test_a_command_that_cannot_be_a_gate_is_a_note_with_its_number(make):
    found = read(make, "t:\n  script: [npm ci, ruff check --fix, npm test]\n")
    assert gate_runs(found) == {"t": "npm test"}
    assert any(n.startswith(".gitlab-ci.yml/t/2: skipped, ") for n in found.notes)


def test_a_job_name_that_cannot_be_text_is_a_note_not_a_crash(make):
    found = read(make, f"? 0x{'f' * 5000}\n: {{script: npm test}}\n")
    assert len([n for n in found.notes if n.startswith(SKIPPED)]) == 1
