"""This repository's own guard rails: the Claude Code hooks in `.claude/hooks/` and the CI policy
checks in `.github/scripts/policy_checks.py`. They enforce CLAUDE.md's hard rules, not engine behaviour."""
import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REPO = Path(__file__).resolve().parents[2]
HOOKS = REPO / ".claude" / "hooks"


def _load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


sys.path.insert(0, str(HOOKS))
hooklib = _load("hooklib", HOOKS / "hooklib.py")
bash_guard = _load("bash_guard", HOOKS / "bash_guard.py")
after_edit = _load("after_edit", HOOKS / "after_edit.py")
policy = _load("policy_checks", REPO / ".github" / "scripts" / "policy_checks.py")


def run_hook(script, payload, tmp_path, **env):
    full_env = {k: v for k, v in os.environ.items() if k != "AGENTFLOW_RUN"}
    full_env.update({"CLAUDE_PRIVATE_NAMES_FILE": str(tmp_path / "none.txt"), **env})
    return subprocess.run([sys.executable, str(HOOKS / script)], input=json.dumps(payload),
                          capture_output=True, text=True, env=full_env)


def bash(command, cwd):
    return {"tool_name": "Bash", "tool_input": {"command": command}, "cwd": str(cwd), "session_id": "t"}


# ---- hooklib ----

def test_split_commands_separates_compound_and_multiline_commands():
    cmd = "cd x && git add a\nFOO=1 git commit -m \"$(cat <<'EOF'\nDo it.\nEOF\n)\"; echo ok | tail"
    assert hooklib.split_commands(cmd) == [["cd", "x"], ["git", "add", "a"],
                                           ["git", "commit", "-m", "$(cat <<'EOF'\nDo it.\nEOF\n)"],
                                           ["echo", "ok"], ["tail"]]


def test_private_terms_skip_comments_and_blanks(tmp_path, monkeypatch):
    f = tmp_path / "names.txt"
    f.write_text("# comment\n\nContoso Secret\n")
    monkeypatch.setenv("CLAUDE_PRIVATE_NAMES_FILE", str(f))
    assert hooklib.private_terms() == ["Contoso Secret"]
    assert hooklib.find_private_term("a contoso secret here", hooklib.private_terms()) == "Contoso Secret"


# ---- bash_guard: pure rules ----

@pytest.mark.parametrize("message,ok", [
    ("Do it.\n\nCo-Authored-By: A <a@b>", True),
    ("Do it.", False),
    ("Do it.\n\nCo-Authored-By: A <a@b>\nConstraints-Approved-By: me", False),
    (None, True),  # an editor or --no-edit: nothing to check
])
def test_commit_message_rules(message, ok):
    assert (bash_guard.check_commit_message(message, "Co-Authored-By: X") is None) == ok


def test_commit_message_reads_every_form(tmp_path):
    (tmp_path / "msg.txt").write_text("From a file")
    assert bash_guard.commit_message(["-m", "One", "--message=Two"], str(tmp_path)) == "One\n\nTwo"
    assert bash_guard.commit_message(["-F", "msg.txt"], str(tmp_path)) == "From a file"
    assert bash_guard.commit_message(["--amend", "--no-edit"], str(tmp_path)) is None


@pytest.mark.parametrize("args,force", [
    (["origin", "main"], False), (["-u", "origin", "x"], False), (["--follow-tags"], False),
    (["-f"], True), (["-uf", "origin", "x"], True), (["--force-with-lease"], True), (["origin", "+main"], True),
    (["-o", "ci.skip", "origin", "x"], False),
])
def test_force_push_forms(args, force):
    assert bash_guard.is_force_push(args) == force


def test_git_subcommand_follows_dash_c(tmp_path):
    assert bash_guard.git_subcommand(["git", "-C", "sub", "reset", "--hard"], str(tmp_path)) == \
        ("reset", ["--hard"], os.path.join(str(tmp_path), "sub"))


@pytest.mark.parametrize("command,blocked", [
    ("bin/agentflow run feature --issue 12", True),
    ("agentflow -C /x run feature --issue=12", True),
    ("bin/agentflow run feature --work-item 12", True),
    ("bin/agentflow run feature --issue 12 --module issue-12", False),
    ("bin/agentflow run feature --issue 12 --dry-run", False),
    ("bin/agentflow run bug --issue 12", False),
])
def test_feature_run_needs_a_module(command, blocked):
    assert (bash_guard.check_agentflow_run(hooklib.split_commands(command)[0]) is not None) == blocked


UV_PYTEST = "uv run --no-project --with pyyaml --with pytest pytest"


@pytest.mark.parametrize("command,cwd,blocked", [
    (f"{UV_PYTEST} agentflow/tests --import-mode=prepend -q", "", True),
    (f"{UV_PYTEST} ./agentflow/tests/ -q -n auto", "", True),
    (f"{UV_PYTEST} --import-mode=prepend", "", True),             # no path from the root collects everything
    ("python3 -m pytest .", "agentflow/tests", True),
    ("pytest", "agentflow", True),
    (f"{UV_PYTEST} agentflow/tests/test_pack.py --import-mode=prepend -q", "", False),
    (f"{UV_PYTEST} agentflow/tests/test_pack.py::test_x -k agentflow/tests", "", False),
    ("pytest test_pack.py", "agentflow/tests", False),
    ("grep -rn pytest .", "", False),
    ("python3 pytest_helper.py .", "", False),
])
def test_full_suite_runs_in_ci_only(tmp_path, command, cwd, blocked):
    (tmp_path / "agentflow" / "tests").mkdir(parents=True)
    tokens = hooklib.split_commands(command)[0]
    problem = bash_guard.check_full_suite(tokens, str(tmp_path / cwd), str(tmp_path))
    assert (problem is not None) == blocked


def test_worktree_target_skips_options():
    assert bash_guard.worktree_target(["add", "-b", "topic", "--detach", "../wt", "HEAD"]) == "../wt"
    assert bash_guard.worktree_target(["list"]) is None


# ---- bash_guard: end to end ----

def _repo(tmp_path):
    repo = tmp_path / "repo"
    repo.mkdir()
    subprocess.run(["git", "init", "-q"], cwd=repo, check=True)
    (repo / ".gitignore").write_text(".claude/worktrees/\n")
    return repo


@pytest.mark.parametrize("command,blocked", [
    ("git status", False),
    ("git -C . reset --hard HEAD", True),
    ("git push -f origin x", True),
    ("gitleaks detect --source .", True),
    ("gitleaks detect --source . --redact", False),
    ("git worktree add tree-here", True),
    ("git worktree add .claude/worktrees/x", False),
    ("git worktree add ../outside", False),
    ("git commit -m 'No trailer'", True),
])
def test_bash_guard_blocks(tmp_path, command, blocked):
    repo = _repo(tmp_path)
    result = run_hook("bash_guard.py", bash(command, repo), tmp_path)
    assert (result.returncode == 2) == blocked, result.stderr


def test_bash_guard_is_off_inside_a_run(tmp_path):
    result = run_hook("bash_guard.py", bash("git push -f", _repo(tmp_path)), tmp_path, AGENTFLOW_RUN="r1")
    assert result.returncode == 0


def test_private_term_blocks_a_pr_body_and_a_file_edit(tmp_path):
    names = tmp_path / "names.txt"
    names.write_text("Wingtip Secret Org\n")
    repo = _repo(tmp_path)
    pr = run_hook("bash_guard.py", bash("gh pr create --body 'for wingtip secret org'", repo), tmp_path,
                  CLAUDE_PRIVATE_NAMES_FILE=str(names))
    assert pr.returncode == 2 and "Wingtip" not in pr.stderr
    edit = {"tool_name": "Edit", "cwd": str(repo),
            "tool_input": {"file_path": str(repo / "doc.md"), "old_string": "a", "new_string": "WINGTIP secret org"}}
    assert run_hook("file_guard.py", edit, tmp_path, CLAUDE_PRIVATE_NAMES_FILE=str(names),
                    CLAUDE_PROJECT_DIR=str(repo)).returncode == 2
    outside = dict(edit, tool_input=dict(edit["tool_input"], file_path=str(tmp_path / "scratch.md")))
    assert run_hook("file_guard.py", outside, tmp_path, CLAUDE_PRIVATE_NAMES_FILE=str(names),
                    CLAUDE_PROJECT_DIR=str(repo)).returncode == 0


def test_pr_create_needs_the_changelog_file(tmp_path):
    if shutil.which("uv") is None:
        pytest.skip("uv is not installed")
    repo = _repo(tmp_path)

    def git(*args):
        subprocess.run(["git", *args], cwd=repo, check=True, capture_output=True)

    def write(path, text):
        target = repo / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8")
        git("add", "-A")
        git("commit", "-qm", path)

    write("pyproject.toml", '[project]\nversion = "3.1"\n')
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    write("agentflow/new.py", "x = 1\n")
    assert bash_guard.check_pr_changelog([], str(repo)) is None  # the base has no changelog.d/README.md yet
    write("changelog.d/README.md", "how\n")
    git("update-ref", "refs/remotes/origin/main", "HEAD")
    write("agentflow/new.py", "x = 2\n")
    assert "add changelog.d/<name>.md" in bash_guard.check_pr_changelog([], str(repo))
    write("changelog.d/new.md", "### Fixed\n- x\n")
    assert bash_guard.check_pr_changelog(["--base", "main"], str(repo / "agentflow")) is None
    write("pyproject.toml", '[project]\nversion = "3.2"\n')
    assert "version changed from 3.1 to 3.2" in bash_guard.check_pr_changelog([], str(repo))


# ---- after_edit ----

def test_overlay_paths_reads_the_flow_list():
    text = "overlays:\n  security:\n    when_paths: [agentflow/guards.py,\n                 agentflow/brief.py]\n"
    assert after_edit.overlay_paths(text) == {"agentflow/guards.py", "agentflow/brief.py"}


def test_this_packs_overlay_is_parsed():
    paths = after_edit.overlay_paths((REPO / ".agentflow" / "config.yaml").read_text())
    assert "agentflow/guards.py" in paths and len(paths) >= 10


def test_security_reminder_comes_once_per_session(tmp_path):
    payload = {"tool_name": "Edit", "session_id": "s1", "cwd": str(REPO),
               "tool_input": {"file_path": str(REPO / "agentflow" / "guards.py")}}
    env = {"CLAUDE_PROJECT_DIR": str(REPO), "TMPDIR": str(tmp_path)}  # the once-per-session marker goes here
    first = run_hook("after_edit.py", payload, tmp_path, **env)
    second = run_hook("after_edit.py", payload, tmp_path, **env)
    assert "security-auditor" in json.loads(first.stdout)["hookSpecificOutput"]["additionalContext"]
    assert second.stdout == ""


# ---- policy_checks ----

def test_pack_schema_version_is_left_alone():
    assert policy.check_pack_schema_version("version: 2\n", "version: 2\n") == []
    assert policy.check_pack_schema_version("version: 2\n", "version: 3\n")


def test_ruff_may_tighten_but_not_loosen():
    base = '[tool.ruff.lint]\nselect = ["E4", "F"]\n'
    assert policy.check_ruff_not_loosened(base, '[tool.ruff.lint]\nselect = ["E4", "F", "B"]\n') == []
    assert policy.check_ruff_not_loosened(base, '[tool.ruff.lint]\nselect = ["F"]\n')
    assert policy.check_ruff_not_loosened(base, base + 'ignore = ["F401"]\n')
    assert policy.check_ruff_not_loosened(base, base + '[tool.ruff.lint.per-file-ignores]\n"x.py" = ["E7"]\n')
    assert policy.check_ruff_not_loosened(base, '[tool.ruff]\nextend-exclude = ["x"]\n' + base)


def test_golden_files_never_change():
    assert policy.check_golden_unchanged({"agentflow/tests/fixtures/explain/feature.txt", "README.md"})
    assert policy.check_golden_unchanged({"README.md"}) == []


def test_reworded_prompt_needs_pack_fix():
    diff = "--- a/agentflow/prompts/x.md\n+++ b/agentflow/prompts/x.md\n@@ -1 +1 @@\n-Old words.\n+New words.\n"
    moved = "@@ -1,2 +1,2 @@\n-Line A.\n Line B.\n+Line A.\n"
    assert policy.check_retired_entry(diff, set())
    assert policy.check_retired_entry(diff, {"agentflow/pack_fix.py"}) == []
    assert policy.check_retired_entry(moved, set()) == []
    assert policy.check_retired_entry("@@ -1 +1,2 @@\n Same.\n+Added.\n", set()) == []


def test_feature_ids_never_disappear():
    base = "### `run-start`: Start\n### `setup`: Set up\n"
    assert policy.check_feature_ids_kept(base, base + "### `new`: New\n") == []
    assert policy.check_feature_ids_kept(base, "### `run-begin`: Start\n### `setup`: Set up\n")


def test_ruff_pins_agree():
    assert policy.check_ruff_pin("uvx ruff@0.17.4 check", "run: uvx ruff@0.17.4 check .", "uvx ruff@0.17.4") == []
    assert policy.check_ruff_pin("uvx ruff@0.17.4 check", "run: uvx ruff@0.18.0 check .", "")
    assert policy.check_ruff_pin("uvx ruff@0.17.4 check", "run: uvx ruff@0.17.4 check .", "run: uvx ruff@0.18.0")


def test_file_size_limit():
    big = "x\n" * 1001
    assert policy.check_file_size("a.py", "", big)
    assert policy.check_file_size("a.py", big + "x\n", big) == []  # shrinking a large file is fine
    assert policy.check_file_size("a.md", "", big) == []


def test_pack_is_config_only():
    assert policy.check_pack_config_only([".agentflow/config.yaml", ".agentflow/prompts/x.md"]) == []
    assert policy.check_pack_config_only([".agentflow/hook.py"])


def test_doubt_skill_stays_out_of_agents():
    agent = "---\nname: a\nskills: [doubt-driven-development]\n---\nbody\n"
    assert policy.check_no_doubt_in_agents({"a.md": agent})
    assert policy.check_no_doubt_in_agents({"a.md": "---\nname: a\n---\nsee doubt-driven-development\n"}) == []


def test_plan_header():
    good = "# X Implementation Plan\n\n> **For agentic workers:** REQUIRED SUB-SKILL: ...\n"
    assert policy.check_plan_header("docs/plans/p.md", good) == []
    assert policy.check_plan_header("docs/plans/p.md", "# X plan\n")
    assert policy.check_plan_header("docs/plans/p.md", "# X Implementation Plan\n\nGoal: y\n")


def test_private_names_report_place_not_term():
    diff = "+++ b/doc.md\n@@ -0,0 +1,2 @@\n+fine\n+at Wingtip Org\n"
    fails = policy.check_private_names(["Wingtip Org"], diff, [("abc123", "mentions wingtip org")])
    assert fails == ["doc.md:2 names a private term (see the PRIVATE_NAMES secret): use a placeholder",
                     "commit abc123's message names a private term: use a placeholder"]
    assert policy.check_private_names([], diff, []) == []
