"""`untrusted` parses YAML and dates that nobody vouches for: two exception types, whatever the text holds."""

from argparse import Namespace
from datetime import UTC, date, datetime
from types import SimpleNamespace

import pytest
import yaml
from test_layers import merge_chain, nested_alias_bomb
from test_retro import _apply, _finished, _lesson

from agentflow import backlog_file, ci_tools, claims, claims_boards, config, dashboard, detect, detect_gitlab
from agentflow import doctor_gitlab, events, gitlab_issues, hitl, layers, lessons, untrusted, views_cli

BAD_VALUES = [("a: 2001-99-99", ValueError), ("a: !!int zz", ValueError), ("a: !!bool x", KeyError),
              ("a: !!timestamp foo", AttributeError), ("a: !!int ''", IndexError)]
BIG_ESCAPE = 'a: "\\UFFFFFFFF"'          # OverflowError on Python 3.12, ValueError on later ones: accept both
DEEP = "[" * 5000
READERS = {"parse": lambda t, n=10_000: untrusted.parse_yaml(t, n),
           "compose": lambda t, n=10_000: untrusted.compose_yaml(t, n),
           "events": lambda t, n=10_000: list(untrusted.yaml_events(t, n))}

MERGE_TEXT = "expands to more than 100000 values (merge keys)"
ALIAS_TEXT = "expands to more than 100000 values (nested aliases)"


class Mark:
    """A placeholder a tag builds."""


@pytest.mark.parametrize(("text", "kind"), BAD_VALUES)
def test_a_bad_value_is_unreadable(text, kind):
    with pytest.raises(untrusted.Unreadable) as err:
        untrusted.parse_yaml(text, 10_000)
    assert type(err.value.__cause__) is kind
    assert str(err.value) == str(err.value.__cause__)


@pytest.mark.parametrize("reader", READERS)
def test_a_huge_escape_is_unreadable(reader):
    with pytest.raises(untrusted.Unreadable) as err:
        READERS[reader](BIG_ESCAPE)
    assert isinstance(err.value.__cause__, (OverflowError, ValueError))


@pytest.mark.parametrize(("reader", "text"), [
    *[(reader, text) for reader in READERS for text in ("a: \x00", "a: \ud800", "a: [b")],
    *[(reader, text) for reader in ("parse", "compose") for text in ("a: *x", "a: 1\n---\nb: 2")],
    ("parse", "a: !nope x"),
])
def test_malformed_text_is_a_yaml_error(reader, text):
    with pytest.raises(yaml.YAMLError) as err:
        READERS[reader](text)
    assert not isinstance(err.value, untrusted.Refused)


def test_events_cover_every_document():
    events = list(untrusted.yaml_events("a: 1\n---\nb: 2", 100))
    assert sum(isinstance(event, yaml.DocumentStartEvent) for event in events) == 2


@pytest.mark.parametrize("reader", ["parse", "compose"])
def test_deep_text_is_refused(reader):
    with pytest.raises(untrusted.Refused) as err:
        READERS[reader](DEEP)
    assert str(err.value) == "is nested too deeply to read"


def test_deep_text_through_the_events_raises_only_the_two_types():
    with pytest.raises((untrusted.Refused, yaml.YAMLError)):
        READERS["events"](DEEP)


@pytest.mark.parametrize("read", [untrusted.parse_yaml, untrusted.compose_yaml])
@pytest.mark.parametrize("text", ["", "# only\n"])
def test_an_empty_text_is_none(read, text):
    assert read(text, 100) is None


@pytest.mark.parametrize("reader", READERS)
def test_the_byte_limit_is_exact(reader):
    READERS[reader]("k: éé", 7)
    with pytest.raises(untrusted.Refused) as err:
        READERS[reader]("k: éé", 6)
    assert str(err.value) == "is larger than 6 bytes"


def test_a_lone_surrogate_counts_three_bytes():
    with pytest.raises(untrusted.Refused):
        untrusted.parse_yaml("\ud800", 2)
    with pytest.raises(yaml.YAMLError) as err:
        untrusted.parse_yaml("\ud800", 3)
    assert not isinstance(err.value, untrusted.Refused)


@pytest.mark.parametrize(("text", "message"), [
    (merge_chain(16_000), MERGE_TEXT),
    ("a: &a {<<: *a, k: x}", "holds a YAML merge key (<<) that merges itself"),
    ("a: &a [*a]", "holds a YAML anchor that refers to itself"),
    ("a: " + "[" * 64 + "x" + "]" * 64, "is nested more than 64 levels deep"),
    (nested_alias_bomb(6), ALIAS_TEXT),
], ids=["merge", "merge-itself", "anchor-itself", "deep", "aliases"])
def test_the_refusals_word_for_word(text, message):
    with pytest.raises(untrusted.Refused) as err:
        untrusted.parse_yaml(text, 100_000)
    assert str(err.value) == message


def test_64_levels_load():
    loaded = untrusted.parse_yaml("a: " + "[" * 63 + "x" + "]" * 63, 1000)  # the mapping is the 64th level
    assert list(loaded) == ["a"]


def test_the_order_of_the_checks():
    with pytest.raises(untrusted.Refused, match="is larger than 2 bytes"):
        untrusted.parse_yaml("a: [b", 2)
    with pytest.raises(untrusted.Refused) as err:
        untrusted.parse_yaml(merge_chain(16_000) + "z: 2001-99-99\n", 100_000)
    assert str(err.value) == MERGE_TEXT
    with pytest.raises(untrusted.Unreadable):
        untrusted.parse_yaml("a: &a [*a]\nz: 2001-99-99", 100)


def test_each_limit_turns_off_alone():
    # one mapping of 200 keys merged 600 times: the merges build too much, the value they end in is small. (A
    # `merge_chain` over the merge limit builds too many values as well, so it can't tell the two limits apart.)
    repeats = (f"a: &a {{{', '.join(f'k{i}: x' for i in range(200))}}}\n"
               f"b: {{<<: [{', '.join(['*a'] * 600)}]}}\n")
    bomb = nested_alias_bomb(6)
    assert untrusted.parse_yaml(repeats, 100_000, merge_limit=False) == yaml.safe_load(repeats)
    with pytest.raises(untrusted.Refused, match="nested aliases"):
        untrusted.parse_yaml(bomb, 100_000, merge_limit=False)
    assert untrusted.parse_yaml(bomb, 100_000, value_limits=False) == yaml.safe_load(bomb)
    with pytest.raises(untrusted.Refused, match="merge keys"):
        untrusted.parse_yaml(repeats, 100_000, value_limits=False)


def test_a_merge_bomb_is_refused_before_it_is_built(monkeypatch):
    def built(*args, **kwargs):
        raise AssertionError("the merge key chain was handed to the constructor")

    monkeypatch.setattr(yaml.SafeLoader, "construct_document", built)
    with pytest.raises(untrusted.Refused, match="merge keys"):
        untrusted.parse_yaml(merge_chain(16_000), 100_000)


def test_events_check_nothing_until_asked():
    events = untrusted.yaml_events("xx", 1)
    with pytest.raises(untrusted.Refused):
        next(events)


def test_a_callers_error_passes_through_the_events():
    mine = KeyError("mine")
    with pytest.raises(KeyError) as err:
        for _ in untrusted.yaml_events("a: 1", 100):
            raise mine
    assert err.value is mine


def test_an_error_not_about_the_text_passes(monkeypatch):
    def out_of_memory(self):
        raise MemoryError

    monkeypatch.setattr(yaml.SafeLoader, "get_single_node", out_of_memory)
    with pytest.raises(MemoryError):
        untrusted.parse_yaml("a: 1", 100)


def test_a_tag_holds_for_one_call():
    text = "a: !reference [x, y]"
    assert isinstance(untrusted.parse_yaml(text, 100, tags={"!reference": Mark})["a"], Mark)
    with pytest.raises(yaml.YAMLError):
        untrusted.parse_yaml(text, 100)
    assert "!reference" not in yaml.SafeLoader.yaml_constructors


def test_the_merge_limit_counts_inside_a_tag():
    chain = "".join(f"  {line}\n" for line in merge_chain(16_000).splitlines())
    with pytest.raises(untrusted.Refused) as err:
        untrusted.parse_yaml("a: !reference\n" + chain, 100_000, tags={"!reference": Mark})
    assert str(err.value) == MERGE_TEXT


@pytest.mark.parametrize(("read", "real", "text"), [
    (untrusted.iso_date, date.fromisoformat, "2026-13-01"),
    (untrusted.iso_date, date.fromisoformat, "2026-02-30"),
    (untrusted.iso_date, date.fromisoformat, "0000-01-01"),
    (untrusted.iso_datetime, datetime.fromisoformat, "2026-01-01T25:00"),
    (untrusted.iso_datetime, datetime.fromisoformat, "2026-01-01T00:00+24:00"),
])
def test_a_date_that_is_no_date(read, real, text):
    with pytest.raises(ValueError) as expected:
        real(text)
    with pytest.raises(ValueError) as err:
        read(text)
    assert str(err.value) == str(expected.value)


def test_the_date_length_is_exact():
    text = "2026-12-11T14:20:00." + "0" * 43 + "Z"
    assert len(text) == 64
    assert untrusted.iso_datetime(text).minute == 20
    with pytest.raises(ValueError) as err:
        untrusted.iso_datetime(text.replace("Z", "0Z"))
    assert str(err.value) == "a date is at most 64 characters"
    assert untrusted.iso_date("2026-12-11", 10) == date(2026, 12, 11)
    with pytest.raises(ValueError) as err:
        untrusted.iso_date("2026-12-11", 9)
    assert str(err.value) == "a date is at most 9 characters"


@pytest.mark.parametrize("read", [untrusted.iso_date, untrusted.iso_datetime])
@pytest.mark.parametrize("value", [None, 3, date(2026, 1, 1), b"2026-01-01"])
def test_a_date_must_be_text(read, value):
    with pytest.raises(ValueError) as err:
        read(value)
    assert str(err.value) == "a date must be text"


def test_a_naive_time_stays_naive():
    assert untrusted.iso_datetime("2026-01-01T00:00").tzinfo is None


T64 = "2026-12-11T14:20:00." + "0" * 43 + "Z"   # 64 characters, a valid time
T65 = "2026-12-11T14:20:00." + "0" * 44 + "Z"   # 65 characters: `fromisoformat` alone reads it
AT = datetime(2026, 12, 11, 14, 20, tzinfo=UTC)
NOT_A_TIME = [T65, "", None, 3, "2026-13-01T00:00:00Z"]


def test_event_and_deps_times_have_the_limit():
    now = datetime(2027, 1, 1, tzinfo=UTC)
    assert events.parse_iso(T64) == AT
    assert gitlab_issues._read_at(T64, now) == AT
    for value in NOT_A_TIME:
        assert events.parse_iso(value) is None, value
        assert gitlab_issues._read_at(value, now) is None, value
    assert events.parse_iso("2026-12-11T14:20:00") == AT


def test_a_claim_time_keeps_its_rules():
    text = "2026-12-11T14:20:00." + "0" * 19 + "Z"
    assert len(text) == 40
    assert claims._when(text) == AT
    for value in (text.replace("Z", "0Z"), "2026-12-11T14:20:00", "2026-12-11\n14:20:00Z", "2026-12-1١T14:20:00Z",
                  ""):
        assert claims._when(value) is None, value


def test_a_boards_time_is_cut_as_today():
    assert claims_boards._utc(T64) == "2026-12-11 14:20 UTC"
    for value in (T65, "Z" * 64, "0001-01-01T00:00:00+05:00"):
        assert claims_boards._utc(value) == claims_boards.UNKNOWN, value


def test_a_day_is_ten_characters():
    assert doctor_gitlab._expiry("2026-12-11") == date(2026, 12, 11)
    assert doctor_gitlab._expiry("2026-12-11" + " " * 55) is None
    assert doctor_gitlab._expiry("2026-02-30") is None
    for raw in ("2026-12-11" + "0" * 55, "2026-02-30"):
        found, problems = lessons.parse(f"## L-0001 A title\n- review_by: {raw}\nA body.\n", "L")
        assert found == [] and len(problems) == 1
        assert "is not a date (YYYY-MM-DD)" in problems[0]


@pytest.mark.parametrize("raw", ["2027-01-01" + "0" * 55, "2026-02-30"], ids=["long", "no-such-day"])
def test_a_renewal_whose_date_is_no_date_is_dropped(tmp_git, cfg, raw):
    _finished(tmp_git, gate_fail="unit")
    current = [_lesson("L-0001")]
    found, dropped = _apply(tmp_git, cfg, current=current, renews=[{"id": "L-0001", "review_by": raw}])
    assert found == current
    assert len(dropped) == 1 and dropped[0].endswith("review_by is not a date (YYYY-MM-DD)")


class _Stub:
    """What a date route reads from its handler; it keeps the replies."""

    def __init__(self) -> None:
        self._ctx = SimpleNamespace(cfg=SimpleNamespace(lanes={}), repo=None)
        self.errors: list[tuple[int, str]] = []

    def _error(self, status: int, message: str) -> None:
        self.errors.append((status, message))


@pytest.mark.parametrize("name", ["from", "to"])
@pytest.mark.parametrize("route", [dashboard._Handler._metrics, dashboard._Handler._scorecard],
                         ids=["metrics", "scorecard"])
def test_a_long_date_in_a_query_is_a_400(route, name):
    stub = _Stub()
    route(stub, {name: [T65]})
    assert stub.errors == [(400, "bad date range: a date is at most 64 characters")]
    stub = _Stub()
    route(stub, {name: ["2026-13-01"]})
    [(status, message)] = stub.errors
    assert status == 400 and message.startswith("bad date range: ")


@pytest.mark.parametrize("name", ["date_from", "date_to"])
@pytest.mark.parametrize("command", [views_cli.cmd_metrics, views_cli.cmd_scorecard], ids=["metrics", "scorecard"])
def test_a_long_date_on_the_command_line_is_an_error(command, name, monkeypatch, capsys):
    monkeypatch.setattr(views_cli, "_find_repo", lambda: None)
    monkeypatch.setattr(views_cli, "_load_cfg", lambda args: None)
    args = Namespace(run=None, lane=None, date_from=None, date_to=None, all=False, json=False, csv=False,
                     replace=False, freeze=False)
    setattr(args, name, T65)
    assert command(args) == 1
    assert capsys.readouterr().out == "error: a date is at most 64 characters\n"


def test_layers_shares_the_names():
    assert layers.ConfigRefused is untrusted.Refused
    assert layers.expanded_size is untrusted.expanded_size
    assert layers.expansion_problem is untrusted.expansion_problem
    assert layers.MAX_DEPTH is untrusted.MAX_DEPTH
    assert layers.MAX_EXPANDED_NODES is untrusted.MAX_EXPANDED_NODES


def test_parse_config_has_the_byte_limit():
    with pytest.raises(layers.ConfigRefused):
        layers.parse_config("#" * (layers.MAX_CONFIG_BYTES + 1))


@pytest.mark.parametrize("text", [*[text for text, _ in BAD_VALUES], BIG_ESCAPE, DEEP],
                         ids=["date", "int", "bool", "timestamp", "empty-int", "escape", "deep"])
def test_a_bad_value_in_a_config_names_the_file(tmp_path, text):
    path = tmp_path / "config.yaml"
    path.write_text(text, encoding="utf-8")
    with pytest.raises(config.ConfigError) as err:
        config.load_config(path)
    assert str(path) in str(err.value)
    with pytest.raises(layers.LayerError) as err:
        layers.load_user_settings(path)
    assert str(path) in str(err.value)


class _Src:
    def __init__(self, text: str) -> None:
        self.text = text

    def read(self, path: str) -> str:
        return self.text


def _gitlab(text: str) -> tuple[dict, list[str]]:
    notes, gates = [], detect._Gates(set())
    detect_gitlab.job_gates(_Src(text), notes, gates)
    return gates.items, notes


GOOD_JOB = "test:\n  script: pytest -q\n"
UNREADABLE_NOTE = (".gitlab-ci.yml: skipped, it can't be read (broken YAML, several documents, an unknown tag or merge "
                   "keys that build too much)")


@pytest.mark.parametrize("beside", [nested_alias_bomb(6), "deep: " + "[" * 70 + "x" + "]" * 70 + "\n"],
                         ids=["aliases", "deep"])
def test_gitlab_ci_keeps_its_limits(beside):
    items, _ = _gitlab(beside + GOOD_JOB)
    assert items == {"test": {"run": "pytest -q"}}


@pytest.mark.parametrize("beside", [merge_chain(16_000), *[text + "\n" for text, _ in BAD_VALUES]],
                         ids=["merge", "date", "int", "bool", "timestamp", "empty-int"])
def test_gitlab_ci_that_cannot_be_read_is_one_note(beside):
    assert _gitlab(beside + GOOD_JOB) == ({}, [UNREADABLE_NOTE])


EXTRA = [merge_chain(16_000), nested_alias_bomb(6), "deep: " + "[" * 70 + "]" * 70 + "\n"]
EXTRA_IDS = ["merge", "aliases", "deep"]


@pytest.mark.parametrize("extra", EXTRA, ids=EXTRA_IDS)
def test_the_backlog_has_no_expansion_limit(extra):
    items, problems = backlog_file.parse("version: 1\nitems:\n  - id: a\n    title: A\n" + extra)
    assert ([item.id for item in items], problems) == (["a"], [])


@pytest.mark.parametrize("extra", EXTRA, ids=EXTRA_IDS)
def test_the_digest_has_no_expansion_limit(tmp_path, extra):
    (tmp_path / ".agentflow").mkdir()
    (tmp_path / ".agentflow" / "config.yaml").write_text(extra, encoding="utf-8")
    assert hitl._uses_default_state(tmp_path) is True


WORKFLOW = ".github/workflows/ci.yml"
PIPELINE = "azure-pipelines.yml"
NODE_WORKFLOW = ("on: push\njobs:\n  test:\n    runs-on: x\n    steps:\n"
                 "      - uses: actions/setup-node@v4\n        with: {node-version: 22}\n"
                 "      - name: Tests\n        run: pytest\n")
CI_FILES = {WORKFLOW: (detect._workflow_gates, NODE_WORKFLOW),
            PIPELINE: (detect._pipeline_gates, "steps:\n- script: pytest\n  displayName: Tests\n")}


def _ci(name: str, text: str) -> tuple[dict, list[str]]:
    notes, gates = [], detect._Gates(set())
    CI_FILES[name][0](name, text, notes, gates)
    return gates.items, notes


def _stated(text: str) -> list[tuple[str, str]]:
    return [(entry.tool, entry.version) for entry in ci_tools.stated({WORKFLOW: text}, {}.get)]


@pytest.mark.parametrize("extra", EXTRA, ids=EXTRA_IDS)
@pytest.mark.parametrize("name", CI_FILES)
def test_ci_files_have_no_expansion_limit(name, extra):
    text = CI_FILES[name][1]
    items, notes = _ci(name, text)
    assert items == {"tests": {"run": "pytest"}}
    assert _ci(name, text + extra) == (items, notes)
    assert _stated(NODE_WORKFLOW + extra) == [("node", "22")]


@pytest.mark.parametrize(("text", "note"), [
    *[(text, "not valid YAML (") for text, _ in BAD_VALUES],
    (BIG_ESCAPE, "not valid YAML ("),
    (DEEP, "it is nested too deeply to read"),
    (None, "it is larger than 1048576 bytes"),  # None: the file's own good text, padded past the limit
], ids=["date", "int", "bool", "timestamp", "empty-int", "escape", "deep", "large"])
@pytest.mark.parametrize("name", CI_FILES)
def test_a_hostile_ci_file_is_one_note(name, text, note):
    if text is None:
        text = CI_FILES[name][1] + "#" * detect.MAX_BYTES
    items, notes = _ci(name, text)
    assert items == {} and len(notes) == 1
    if note.endswith("("):
        assert notes[0].startswith(f"{name}: skipped, {note}") and notes[0].endswith(")")
    else:
        assert notes == [f"{name}: skipped, {note}"]
    assert _stated(text) == []


def test_gitlab_ci_reads_anchors_merges_and_references():
    items, notes = _gitlab(
        ".defaults: &defaults\n"
        "  tags: [docker]\n"
        ".setup:\n"
        "  script: [pip install x]\n"
        "test:\n"
        "  <<: *defaults\n"
        "  before_script: !reference [.setup, script]\n"
        "  script: pytest -q\n"
    )
    assert items == {"test": {"run": "pytest -q"}}
    assert any("before_script" in note for note in notes)  # a `!reference` is no text: it counts as doing more
