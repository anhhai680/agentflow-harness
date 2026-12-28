"""`detect` on a GitLab repository: the gates it reads from `.gitlab-ci.yml` at the base branch."""

from __future__ import annotations

import shlex
import sys
import textwrap

import pytest
import yaml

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
    assert list(found.gates) == ["good"]  # the gate's command differs under `variables:`, which it exports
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


# --- which jobs count -----------------------------------------------------------------------------------------------

def with_job(extra: str, top: str = "") -> str:
    """A job `t` with `extra`'s lines (a later key replaces an earlier one), beside a job `ok` that always counts."""
    return f"{top}t:\n  script: [npm test]\n{textwrap.indent(extra, '  ')}\nok:\n  script: [ruff check .]\n"


def file_notes(found: Detected) -> list[str]:
    return [n for n in found.notes if n.startswith(".gitlab-ci.yml")]


@pytest.mark.parametrize("extra", [
    "services: [postgres]",
    "when: manual", "when: delayed", "when: on_failure", "when: never", "when: sometimes", "when: !reference [.r, when]",
    "allow_failure: true", "allow_failure: {exit_codes: 3}", "allow_failure: !reference [.r, allow_failure]",
    "environment: production",
    "trigger: other/project",
    "extends: .base\nscript: null",
    "parallel: {matrix: [{A: [x]}]}", "parallel: true", "parallel: 0", "parallel: 201",
    "parallel: !reference [.r, parallel]",
    "variables: !reference [.r, variables]", "variables: {A: !reference [.r, a]}", "variables: [A]",
    'variables: {"A B": x}',
    f"variables: {{A: 0x{'f' * 5000}}}",
], ids=lambda extra: extra[:50])
def test_a_job_that_cannot_run_as_gates_is_skipped(make, extra):
    found = read(make, with_job(extra))
    assert gate_runs(found) == {"ok": "ruff check ."}
    notes = file_notes(found)
    assert len(notes) == 1 and notes[0].startswith(".gitlab-ci.yml/t: skipped, ")


@pytest.mark.parametrize("extra", ["stage: test", "when: on_success", "when: always", "allow_failure: false"])
def test_a_plain_job_is_read_without_a_note(make, extra):
    found = read(make, with_job(extra))
    assert gate_runs(found) == {"t": "npm test", "ok": "ruff check ."}
    assert file_notes(found) == []


IMAGE = ".gitlab-ci.yml: these jobs run in an `image:`, so its tools must be installed on this machine: "
SERVICES = (".gitlab-ci.yml: the file starts `services:`, which a gate does not; check that these jobs work without "
            "them: ")
RULES = ".gitlab-ci.yml: these jobs have `rules:`, `only:` or `except:`; check them before `gates_confirmed: true`: "
EXTENDS = ".gitlab-ci.yml: what these jobs inherit with `extends:` is not read: "
BEFORE = ".gitlab-ci.yml: what `before_script:` does besides installing is not part of the gates: "
PARALLEL = (".gitlab-ci.yml: GitLab reports each copy of a numbered `parallel:` job by its own name; add the names to "
            "`verify.ci_checks` after you see them on a merge request: ")
VARIABLES = ".gitlab-ci.yml: these variables hold a `$` and are left out of the gates: "


@pytest.mark.parametrize("top, extra, note", [
    ("", "image: node:22", IMAGE + "t"),
    ("image: node:22\n", "", IMAGE + "t, ok"),
    ("default: {image: node:22}\n", "", IMAGE + "t, ok"),
    ("services: [postgres]\n", "", SERVICES + "t, ok"),
    ("default: {services: [postgres]}\n", "", SERVICES + "t, ok"),
    ("", "rules: [{when: manual}]", RULES + "t"),
    ("", "only: [main]", RULES + "t"),
    ("", "except: [tags]", RULES + "t"),
    ("", "rules: !reference [.r, rules]", RULES + "t"),
    ("", "extends: .base", EXTENDS + "t"),
    ("", "parallel: 5", PARALLEL + "t 1/5 to t 5/5"),
])
def test_a_job_that_is_read_with_a_grouped_note(make, top, extra, note):
    found = read(make, with_job(extra, top))
    assert gate_runs(found) == {"t": "npm test", "ok": "ruff check ."}
    assert file_notes(found) == [note]


def test_a_default_that_is_no_map_counts_as_absent(make):
    assert file_notes(read(make, with_job("", "default: [image, services]\n"))) == []


def test_grouped_notes_name_only_jobs_that_are_read(make):
    found = read(make, with_job("image: node:22\nrules: []\nwhen: manual"))
    assert [n for n in file_notes(found) if "`image:`" in n or "`rules:`" in n] == []


def test_twelve_jobs_with_rules_give_one_line(make):
    found = read(make, "".join(f"j{n}:\n  rules: []\n  script: npm run lint{n}\n" for n in range(12)))
    assert file_notes(found) == [RULES + "j0, j1, j2, j3, j4, j5, j6, j7, j8, j9 and 2 more"]


def test_a_grouped_note_is_not_lost_behind_many_others(make):
    fixes = "".join(f"    - ruff check d{n} --fix\n" for n in range(detect.MAX_NOTES + 5))
    found = read(make, f"t:\n  rules: []\n  script:\n    - npm test\n{fixes}")
    assert RULES + "t" in found.notes


def test_a_numbered_parallel_job_is_left_out_of_ci_checks(make):
    found = read(make, "t:\n  parallel: 5\n  script: npm test\n")
    assert gate_runs(found) == {"t": "npm test"} and found.ci_test_jobs == ()


# --- which commands count -------------------------------------------------------------------------------------------

@pytest.mark.parametrize("first", ["cd web", "pushd web", "popd", "export A=1", "source .env", ". .env", "unset A",
                                   "alias t=x", "set -e", "eval x", "A=1", "true && cd web", "test -d web || cd web",
                                   "if [ -d web ]; then cd web; fi", "echo hi\ncd web", "{ cd web; }", 'A="x y"',
                                   "A=1 B+=2", "A=$(cat VERSION)", "A=$(basename $(pwd))", "A=`cat VERSION`",
                                   "A=(x y)", "A=1  # why"])
def test_a_job_that_changes_its_shell_is_skipped(make, first):
    found = read(make, yaml.safe_dump({"t": {"script": [first, "npm test"]}, "ok": {"script": ["ruff check ."]}}))
    assert gate_runs(found) == {"ok": "ruff check ."}
    assert notes_text(found).count(".gitlab-ci.yml/t: skipped, ") == 1


@pytest.mark.parametrize("script", [["npm ci", "cd web && npm test"], ["(cd web && npm test)", "echo done"],
                                    ["A=1 npm test", "echo done"], ["A=$(cat x) npm test", "echo done"],
                                    ["npm test", "export A=1"]])
def test_a_job_that_keeps_its_shell_is_read(make, script):
    assert "t" in read(make, yaml.safe_dump({"t": {"script": script}})).gates


@pytest.mark.parametrize("used", ["$CI_COMMIT_SHA", "${CI_COMMIT_SHA}", "$GITLAB_USER_ID", "$[[ inputs.x ]]"])
def test_a_command_with_a_ci_value_is_skipped_alone(make, used):
    found = read(make, yaml.safe_dump({"t": {"script": [f"npm test {used}", "npm run lint"]}}))
    assert gate_runs(found) == {"t": "npm run lint"} and ".gitlab-ci.yml/t/1: skipped, " in notes_text(found)


def test_a_command_that_rewrites_files_is_skipped(make):
    found = read(make, "t:\n  script: [eslint --fix, npm test]\n")
    assert gate_runs(found) == {"t": "npm test"}
    assert any(n.startswith(".gitlab-ci.yml/t/1: skipped, ") for n in found.notes)


# --- variables ------------------------------------------------------------------------------------------------------

def test_variables_become_the_gates_environment(make):
    run = read(make, "variables: {A: 1, B: {value: two, description: d}}\nt:\n  variables: {A: x y}\n  "
                     "script: npm test\n").gates["t"]["run"]
    assert "export A='x y'" in shlex.split(run)[-1] and "export B=two" in shlex.split(run)[-1]


@pytest.mark.parametrize("top, own, kept", [("$CI_HOST", "local", True), ("local", "$CI_HOST", False)])
def test_a_job_variable_replaces_the_files(make, top, own, kept):
    found = read(make, yaml.safe_dump({"variables": {"DB": top},
                                       "t": {"variables": {"DB": own}, "script": ["npm test $DB"]}}))
    assert ("t" in found.gates) is kept
    if kept:
        assert "export DB=local" in found.gates["t"]["run"]


def test_only_a_command_that_uses_a_left_out_variable_is_skipped(make):
    found = read(make, "variables: {DB: 'x-$HOST'}\nt:\n  script: ['npm test ${DB}', npm run lint $DBX]\n")
    assert gate_runs(found) == {"t": "bash --noprofile --norc -eo pipefail -c 'export CI=true\nnpm run lint $DBX'"}
    assert any(n.startswith(".gitlab-ci.yml/t/1: skipped, ") for n in found.notes)
    assert VARIABLES + "DB" in found.notes


@pytest.mark.parametrize("text", ["variables:\nt:\n  variables:\n  script: npm test\n",
                                  "variables: {A: {description: d}}\nt:\n  script: npm test\n"])
def test_empty_variables_and_values(make, text):
    found = read(make, text)
    assert "npm test" in found.gates["t"]["run"] and file_notes(found) == []


@pytest.mark.parametrize("variables", ["[A]", "{A: [x]}", "{A: !reference [.r, a]}", '{"A B": x}',
                                       "!reference [.r, variables]", f"{{A: 0x{'f' * 5000}}}"],
                         ids=lambda v: v[:30])
def test_refused_variables_of_the_file_give_one_note_and_no_gate(make, variables):
    found = read(make, f"variables: {variables}\n{GOOD}")
    assert found.gate_source != "ci"
    assert len(file_notes(found)) == 1 and file_notes(found)[0].startswith(SKIPPED)


# --- before_script and after_script ---------------------------------------------------------------------------------

@pytest.mark.parametrize("place", ["job", "top", "default"])
@pytest.mark.parametrize("script, noted", [("[npm ci]", False), ("['npm ci\n\n      pip install x']", False),
                                           ("[npm ci, ./prepare.sh]", True), ("[[npm ci], [./prepare.sh]]", True),
                                           ("[!reference [.a, b]]", True)])
def test_a_before_script_that_does_more_than_install_is_noted(make, place, script, noted):
    line = f"before_script: {script}\n"
    top = {"job": "", "top": line, "default": f"default:\n  {line}"}[place]
    found = read(make, with_job(line if place == "job" else "", top))
    assert gate_runs(found) == {"t": "npm test", "ok": "ruff check ."}
    assert file_notes(found) == ([BEFORE + ("t" if place == "job" else "t, ok")] if noted else [])


def test_a_jobs_empty_before_script_replaces_the_inherited_one(make):
    assert file_notes(read(make, with_job("before_script: []", "before_script: [./prepare.sh]\n"))) == [BEFORE + "ok"]


@pytest.mark.parametrize("script", [f"[{', '.join(['npm ci'] * (detect.MAX_STEPS + 1))}]", "&a [*a]"],
                         ids=["long", "holds itself"])
def test_a_long_before_script_counts_as_more_and_refuses_nothing(make, script):
    found = read(make, with_job("", f"before_script: {script}\n"))
    assert list(gate_runs(found)) == ["t", "ok"] and file_notes(found) == [BEFORE + "t, ok"]


def test_after_script_gives_nothing(make):
    found = read(make, with_job("after_script: [./cleanup.sh, npm run build]", "after_script: [tox]\n"))
    assert gate_runs(found) == {"t": "npm test", "ok": "ruff check ."} and file_notes(found) == []


def test_only_skipped_jobs_leave_the_workflow_and_keep_the_notes(make):
    found = read(make, "t:\n  when: manual\n  script: npm test\n", ci("- run: pytest -q"))
    assert list(gate_runs(found).values()) == ["pytest -q"]
    assert any(n.startswith(".gitlab-ci.yml/t: skipped, ") for n in found.notes)
