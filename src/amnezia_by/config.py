"""Load and validate YAML configs from config/."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml
from pydantic import ValidationError

from amnezia_by.models import BlacklistConfig, CdnAsnConfig, Settings

ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG_DIR = ROOT / "config"


def _load_yaml(path: Path) -> Any:
    if not path.is_file():
        raise FileNotFoundError(f"config file not found: {path}")
    with path.open(encoding="utf-8") as fh:
        data = yaml.safe_load(fh)
    if data is None:
        raise ValueError(f"config file is empty: {path}")
    return data


def load_settings(path: Path | None = None) -> Settings:
    cfg_path = path or (DEFAULT_CONFIG_DIR / "settings.yaml")
    try:
        return Settings.model_validate(_load_yaml(cfg_path))
    except ValidationError as exc:
        raise ValueError(f"invalid settings config {cfg_path}: {exc}") from exc


def load_cdn_asn(path: Path | None = None) -> CdnAsnConfig:
    cfg_path = path or (DEFAULT_CONFIG_DIR / "cdn_asn.yaml")
    try:
        return CdnAsnConfig.model_validate(_load_yaml(cfg_path))
    except ValidationError as exc:
        raise ValueError(f"invalid CDN ASN config {cfg_path}: {exc}") from exc


def load_blacklist(path: Path | None = None) -> BlacklistConfig:
    cfg_path = path or (DEFAULT_CONFIG_DIR / "blacklist.yaml")
    try:
        return BlacklistConfig.model_validate(_load_yaml(cfg_path))
    except ValidationError as exc:
        raise ValueError(f"invalid blacklist config {cfg_path}: {exc}") from exc


def load_all_configs(
    config_dir: Path | None = None,
) -> tuple[Settings, CdnAsnConfig, BlacklistConfig]:
    """Load settings.yaml, cdn_asn.yaml and blacklist.yaml from config_dir."""
    base = config_dir or DEFAULT_CONFIG_DIR
    return (
        load_settings(base / "settings.yaml"),
        load_cdn_asn(base / "cdn_asn.yaml"),
        load_blacklist(base / "blacklist.yaml"),
    )
