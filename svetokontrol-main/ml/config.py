"""Загрузка единого конфига config/settings.toml."""

from __future__ import annotations

import pathlib
import tomllib
from typing import Any

PROJECT_ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "config" / "settings.toml"


def load_config(path: pathlib.Path | str = DEFAULT_CONFIG_PATH) -> dict[str, Any]:
    with open(path, "rb") as f:
        cfg = tomllib.load(f)
    # Относительные пути в [paths] разрешаем от PROJECT_ROOT (кроссплатформенно: Windows и macOS)
    paths = cfg.get("paths")
    if isinstance(paths, dict):
        for key in ("db_path", "evidence_dir", "acts_dir", "tar_index_csv", "checks_dir", "uploads_dir", "my_tests_dir"):
            val = paths.get(key)
            if isinstance(val, str) and val and not pathlib.Path(val).is_absolute():
                paths[key] = str((PROJECT_ROOT / val).resolve())
    return cfg


def camera_id_to_key(camera_id: str) -> str:
    """URL-безопасный ключ: CENTRALPARK#10 -> CENTRALPARK-10."""
    return camera_id.replace("#", "-").strip()


def extract_site_code(camera_id: str) -> str:
    return camera_id.split("#", 1)[0].strip()
