import copy

import pytest
from pydantic import ValidationError

from reconix.config.loader import load_config, to_yaml


def test_example_valid(example_config):
    cfg = load_config(example_config)
    assert cfg.stage_order()[:4] == ["switch_raw", "switch_approved", "cbs", "scheme"]
    assert [l.name for l in cfg.legs] == ["switch_vs_cbs", "unposted_vs_scheme"]
    # yaml round trip
    assert load_config(to_yaml(cfg)).model_dump() == cfg.model_dump()


def test_leg_reference_must_exist(example_config):
    bad = copy.deepcopy(example_config)
    bad["legs"][0]["right"] = "does_not_exist"
    with pytest.raises(ValidationError, match="not a dataset/view produced earlier"):
        load_config(bad)


def test_chained_leg_order(example_config):
    bad = copy.deepcopy(example_config)
    bad["legs"] = list(reversed(bad["legs"]))  # chained leg before its producer
    with pytest.raises(ValidationError):
        load_config(bad)


def test_connector_requirements(example_config):
    bad = copy.deepcopy(example_config)
    bad["datasets"][0] = {"name": "x", "connector": "jdbc", "options": {"url": "jdbc:x"}}
    with pytest.raises(ValidationError, match="jdbc needs query or table"):
        load_config(bad)


def test_unknown_field_rejected(example_config):
    bad = copy.deepcopy(example_config)
    bad["legs"][0]["dirction"] = "both"
    with pytest.raises(ValidationError):
        load_config(bad)
