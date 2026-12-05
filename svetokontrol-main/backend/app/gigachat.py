"""Минимальный клиент GigaChat API (Сбер) — 2-й уровень ИИ «Светоконтроля».

Ключ авторизации берётся ТОЛЬКО из переменной окружения GIGACHAT_CREDENTIALS (в git не хранится).
Без ключа функции возвращают None, а вызывающий код переключается на локальный fallback.
"""

from __future__ import annotations

import json
import os
import pathlib
import re
import time
import uuid
from typing import Any

import httpx

from .db import get_cfg

_TOKEN: dict[str, Any] = {"value": None, "expires_at": 0.0}


def available() -> bool:
    cfg = get_cfg()
    if cfg.get("security", {}).get("closed_contour", True):
        return False
    g = cfg.get("gigachat", {})
    return bool(g.get("enabled")) and bool(os.environ.get("GIGACHAT_CREDENTIALS"))


def _client() -> httpx.Client:
    g = get_cfg()["gigachat"]
    return httpx.Client(verify=bool(g.get("verify_ssl_certs", False)), timeout=float(g.get("timeout_sec", 60.0)))


def _token() -> str:
    if _TOKEN["value"] and time.time() < _TOKEN["expires_at"] - 60:
        return _TOKEN["value"]
    g = get_cfg()["gigachat"]
    with _client() as c:
        r = c.post(
            g["oauth_url"],
            headers={
                "Authorization": f"Basic {os.environ['GIGACHAT_CREDENTIALS']}",
                "RqUID": str(uuid.uuid4()),
                "Content-Type": "application/x-www-form-urlencoded",
                "Accept": "application/json",
            },
            data={"scope": g["scope"]},
        )
        r.raise_for_status()
        data = r.json()
    _TOKEN["value"] = data["access_token"]
    _TOKEN["expires_at"] = float(data.get("expires_at", 0)) / 1000.0 or (time.time() + 1500)
    return _TOKEN["value"]


def _extract_json(text: str) -> dict[str, Any] | None:
    m = re.search(r"\{.*\}", text, flags=re.S)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except json.JSONDecodeError:
        return None


def chat_json(system: str, user: str, attachments: list[str] | None = None) -> dict[str, Any] | None:
    if not available():
        return None
    g = get_cfg()["gigachat"]
    msg: dict[str, Any] = {"role": "user", "content": user}
    if attachments:
        msg["attachments"] = attachments
    with _client() as c:
        r = c.post(
            f"{g['api_url']}/chat/completions",
            headers={"Authorization": f"Bearer {_token()}", "Accept": "application/json"},
            json={"model": g["model"], "temperature": float(g.get("temperature", 0.1)),
                  "messages": [{"role": "system", "content": system}, msg]},
        )
        r.raise_for_status()
        content = r.json()["choices"][0]["message"]["content"]
    return _extract_json(content)


def upload_image(path: pathlib.Path) -> str | None:
    if not available():
        return None
    g = get_cfg()["gigachat"]
    with _client() as c, open(path, "rb") as f:
        r = c.post(
            f"{g['api_url']}/files",
            headers={"Authorization": f"Bearer {_token()}"},
            files={"file": (path.name, f, "image/jpeg")},
            data={"purpose": "general"},
        )
        r.raise_for_status()
        return r.json().get("id")


TZ_SYSTEM = (
    "Ты юрист-аналитик по 44-ФЗ. Из технического задания муниципального контракта на содержание наружного "
    "освещения извлеки параметры и верни ТОЛЬКО JSON без пояснений по схеме: "
    '{"contract_price_rub": number|null, "period_start": "YYYY-MM-DD"|null, "period_end": "YYYY-MM-DD"|null, '
    '"burning_norm": number (доля 0..1, напр. 0.95)|null, "line_outage_hours": number|null, "recheck_hours": number|null, '
    '"deadlines": [{"category": string, "hours": number, "applies_to": [коды из ROAD,P1,P2,P3,P4,P5,P6,ARCH]}], '
    '"penalty_divisor": number|null, "pp1042_rate": number|null, '
    '"quotes": [дословные короткие цитаты из ТЗ, на которых основан каждый параметр]}. '
    "Коды: ROAD/P1/P2 — магистрали, проспекты, переходы, площади; P3/P4 — улицы и тротуары; "
    "P5/P6 — парки, скверы, аллеи, дворы; ARCH — архитектурная и праздничная подсветка. "
    "Сутки переводи в часы (1 сутки = 24). Если параметра нет в тексте — null, ничего не придумывай."
)

PHOTO_SYSTEM = (
    "Ты эксперт по наружному освещению. По фото ночной улицы оцени освещение и верни ТОЛЬКО JSON: "
    '{"lights_visible": int, "lighting_ok": bool, "problem": "none|lamp_off|uneven|dark_area|architectural_off|unclear", '
    '"watermark_present": bool, "wet_asphalt_glare": bool, "comment": "1-2 предложения по-русски"}.'
)
