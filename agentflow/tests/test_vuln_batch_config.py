"""The `vuln.batch` key: whether the open alerts share one Backlog card and one run (on by default)."""
import pytest

from agentflow.config import ConfigError, load_config


def test_batch_is_on_by_default(sparse_repo):
    assert load_config(sparse_repo / ".agentflow/config.yaml").vuln.batch is True


@pytest.mark.parametrize("value", [True, False])
def test_batch_takes_the_configured_bool(tmp_cfg, value):
    assert load_config(tmp_cfg({"vuln": {"batch": value}})).vuln.batch is value


@pytest.mark.parametrize("value", ["yes please", 1, []])
def test_batch_must_be_a_bool(tmp_cfg, value):
    messages = {}
    for key in ("sync", "batch"):
        with pytest.raises(ConfigError) as refused:
            load_config(tmp_cfg({"vuln": {key: value}}))
        messages[key] = str(refused.value)
    assert "vuln.batch" in messages["batch"]
    assert messages["batch"] == messages["sync"].replace("vuln.sync", "vuln.batch")


def test_a_null_batch_is_the_default_as_a_null_sync_is(tmp_cfg):
    path = tmp_cfg(lambda data: data.setdefault("vuln", {}).update(sync=None, batch=None))
    cfg = load_config(path)
    assert (cfg.vuln.sync, cfg.vuln.batch) == (False, True)
