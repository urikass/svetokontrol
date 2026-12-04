"""Загрузка единого конфига config/settings.toml."""

from __future__ import annotations

import pathlib
import tomllib
from typing import Any

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "settings.toml"


def load_config(path: pathlib.Path | str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    with open(path, "rb") as f:
        return tomllib.load(f)


def camera_id_to_key(camera_id: str) -> str:
    """URL-безопасный ключ: CENTRALPARK#10 -> CENTRALPARK-10."""
    return camera_id.replace("#", "-").strip()


def extract_site_code(camera_id: str) -> str:
    return camera_id.split("#", 1)[0].strip()
