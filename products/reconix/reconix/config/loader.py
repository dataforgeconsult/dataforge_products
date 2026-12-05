"""Load / dump recon configurations from YAML or JSON."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Union

import yaml

from .models import ReconConfig


def parse_config_text(text: str) -> dict[str, Any]:
    text = text.strip()
    if text.startswith("{"):
        return json.loads(text)
    data = yaml.safe_load(text)
    if not isinstance(data, dict):
        raise ValueError("configuration must be a mapping")
    return data


def load_config(source: Union[str, Path, dict]) -> ReconConfig:
    if isinstance(source, dict):
        return ReconConfig.model_validate(source)
    text = str(source)
    if "\n" in text or len(text) > 1024:
        return ReconConfig.model_validate(parse_config_text(text))
    p = Path(source)
    if p.exists():
        return ReconConfig.model_validate(parse_config_text(p.read_text(encoding="utf-8")))
    return ReconConfig.model_validate(parse_config_text(str(source)))


def to_yaml(cfg: ReconConfig) -> str:
    data = cfg.model_dump(mode="json", by_alias=True, exclude_none=True, exclude_defaults=True)
    data = {"recon_id": cfg.recon_id, "name": cfg.name, **data}
    return yaml.safe_dump(data, sort_keys=False, allow_unicode=True, width=120)


def config_json_schema() -> dict[str, Any]:
    return ReconConfig.model_json_schema(by_alias=True)
