"""Клиент GigaChat API (Сбер) — 2-й уровень ИИ системы «Светоконтроль».

Используется для двух задач (согласно config/settings.toml -> [gigachat]):
  1. parse_tz_with_gigachat(tz_text) — извлечение правил контракта (сроки, категории,
     порог ≥95%, формулы санкций) из любого загруженного ТЗ (.docx/.txt) в JSON.
  2. verify_photo_with_gigachat(image_path, cv_summary) — визуальная перепроверка
     спорных/претензионных кадров и тестовых фото жюри (дождь, мокрый асфальт,
     водяные знаки, архитектурная подсветка) + текст дефекта для акта МКУ «КСЗ».

Зависимости: только стандартная библиотека Python (работает на Windows и macOS).
Ключ берётся из переменной окружения GIGACHAT_CREDENTIALS или локального файла .env.
"""

from __future__ import annotations

import json
import mimetypes
import os
import pathlib
import re
import ssl
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from typing import Any

from .config import PROJECT_ROOT, load_config

OAUTH_URL = "https://ngw.devices.sberbank.ru:9443/api/v2/oauth"
API_BASE = "https://gigachat.devices.sberbank.ru/api/v1"

_TOKEN_CACHE: dict[str, Any] = {"access_token": None, "expires_at_s": 0.0, "scope": None}


def _load_credentials() -> str | None:
    """Читает GIGACHAT_CREDENTIALS из env или из локального файла .env."""
    env_val = os.environ.get("GIGACHAT_CREDENTIALS", "").strip()
    if env_val:
        return env_val

    for fname in (".env", ".env.txt"):
        p = PROJECT_ROOT / fname
        if not p.exists():
            continue
        for raw_line in p.read_text(encoding="utf-8-sig").splitlines():
            line = raw_line.strip()
            if not line or line.startswith("#"):
                continue
            if "=" in line:
                k, v = line.split("=", 1)
                if k.strip() == "GIGACHAT_CREDENTIALS":
                    val = v.strip().strip('"').strip("'")
                    if val:
                        return val
    return None


def _make_ssl_context(verify_ssl: bool) -> ssl.SSLContext:
    if verify_ssl:
        return ssl.create_default_context()
    return ssl._create_unverified_context()


def get_access_token(cfg: dict[str, Any] | None = None) -> str:
    """Получает и кэширует OAuth access_token GigaChat."""
    cfg = cfg or load_config()
    gc = cfg.get("gigachat", {})
    scope = str(gc.get("scope", "GIGACHAT_API_PERS"))
    verify_ssl = bool(gc.get("verify_ssl_certs", False))

    now = time.time()
    if (
        _TOKEN_CACHE["access_token"]
        and _TOKEN_CACHE["scope"] == scope
        and now < _TOKEN_CACHE["expires_at_s"] - 60.0
    ):
        return str(_TOKEN_CACHE["access_token"])

    creds = _load_credentials()
    if not creds:
        raise RuntimeError("GIGACHAT_CREDENTIALS не задан (ни в env, ни в локальном .env).")

    req = urllib.request.Request(
        OAUTH_URL,
        data=urllib.parse.urlencode({"scope": scope}).encode("utf-8"),
        headers={
            "Content-Type": "application/x-www-form-urlencoded",
            "Accept": "application/json",
            "RqUID": str(uuid.uuid4()),
            "Authorization": f"Basic {creds}",
        },
        method="POST",
    )
    ctx = _make_ssl_context(verify_ssl)
    with urllib.request.urlopen(req, context=ctx, timeout=20) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    token = data.get("access_token")
    if not token:
        raise RuntimeError(f"GigaChat OAuth не вернул access_token: {data}")

    # expires_at приходит в миллисекундах
    expires_raw = float(data.get("expires_at", (now + 1500) * 1000))
    expires_s = expires_raw / 1000.0 if expires_raw > 1e11 else expires_raw
    _TOKEN_CACHE["access_token"] = token
    _TOKEN_CACHE["expires_at_s"] = expires_s
    _TOKEN_CACHE["scope"] = scope
    return str(token)


def _extract_json_block(text: str) -> dict[str, Any]:
    """Аккуратно извлекает JSON-объект из ответа LLM (в т.ч. внутри ```json ... ```)."""
    s = text.strip()
    m = re.search(r"```(?:json)?\s*(\{.*?\})\s*```", s, flags=re.DOTALL)
    if m:
        s = m.group(1)
    else:
        start = s.find("{")
        end = s.rfind("}")
        if start != -1 and end != -1 and end > start:
            s = s[start : end + 1]
    return json.loads(s)


def _chat_completion(
    messages: list[dict[str, Any]],
    cfg: dict[str, Any],
    temperature: float = 0.1,
    max_tokens: int = 900,
) -> str:
    gc = cfg.get("gigachat", {})
    model = str(gc.get("model", "GigaChat-2-Pro"))
    verify_ssl = bool(gc.get("verify_ssl_certs", False))
    token = get_access_token(cfg)

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    req = urllib.request.Request(
        f"{API_BASE}/chat/completions",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    ctx = _make_ssl_context(verify_ssl)
    with urllib.request.urlopen(req, context=ctx, timeout=45) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return str(body["choices"][0]["message"]["content"])


def _upload_file_for_vision(image_path: pathlib.Path, cfg: dict[str, Any]) -> str:
    """Загружает изображение в GigaChat (/api/v1/files, purpose=general) и возвращает file_id."""
    gc = cfg.get("gigachat", {})
    verify_ssl = bool(gc.get("verify_ssl_certs", False))
    token = get_access_token(cfg)

    mime_type, _ = mimetypes.guess_type(str(image_path))
    if mime_type not in ("image/jpeg", "image/png", "image/webp", "image/bmp"):
        mime_type = "image/jpeg"

    img_bytes = image_path.read_bytes()
    boundary = f"----SvetokontrolBoundary{uuid.uuid4().hex}"
    parts: list[bytes] = []

    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="purpose"\r\n\r\n'
            f"general\r\n"
        ).encode("utf-8")
    )
    parts.append(
        (
            f"--{boundary}\r\n"
            f'Content-Disposition: form-data; name="file"; filename="{image_path.name}"\r\n'
            f"Content-Type: {mime_type}\r\n\r\n"
        ).encode("utf-8")
        + img_bytes
        + b"\r\n"
    )
    parts.append(f"--{boundary}--\r\n".encode("utf-8"))
    body = b"".join(parts)

    req = urllib.request.Request(
        f"{API_BASE}/files",
        data=body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "Accept": "application/json",
            "Authorization": f"Bearer {token}",
        },
        method="POST",
    )
    ctx = _make_ssl_context(verify_ssl)
    with urllib.request.urlopen(req, context=ctx, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8"))

    file_id = data.get("id")
    if not file_id:
        raise RuntimeError(f"GigaChat /files не вернул id: {data}")
    return str(file_id)


def _fallback_parse_tz(tz_text: str) -> dict[str, Any]:
    """Надёжный локальный парсер ТЗ (fallback, если нет ключа GigaChat API)."""
    low = tz_text.lower()

    price_m = re.search(r"(\d[\d\s.,]{0,12})\s*(млн|миллион)", low)
    price_rub = 989_000_000.0
    if price_m:
        num = float(price_m.group(1).replace(" ", "").replace(",", "."))
        price_rub = round(num * 1_000_000.0, 2)

    pct_m = re.search(r"не\s+менее\s+(\d{2,3})\s*%", low)
    min_pct = float(pct_m.group(1)) if pct_m else 95.0

    pts_m = re.search(r"(\d[\d\s]{2,6})\s*(светоточ|светильник|ламп|опор)", low)
    n_points = int(pts_m.group(1).replace(" ", "")) if pts_m else 40000

    return {
        "source": "fallback_regex",
        "contract_name": "Муниципальный контракт на содержание сетей наружного освещения",
        "contract_period": "2026–2028",
        "contract_price_rub": price_rub,
        "n_points": n_points,
        "min_working_share_pct": min_pct,
        "deadlines_days": {
            "crosswalk": 1,
            "line_outage": 1,
            "cat_ab": 1,
            "cat_vg": 2,
            "local": 3,
            "architectural": 2,
        },
        "penalty_rules": {
            "underpayment_basis": "ст. 94 44-ФЗ (единичные расценки за неоказанные светоточко-сутки)",
            "daily_penalty_divisor": 300,
            "pp1042_rate_pct": 0.4,
        },
        "architectural_lighting_included": ("архитектур" in low or "подсветк" in low),
        "notes_ru": "Распознано локальным резервным парсером (задайте GIGACHAT_CREDENTIALS для ИИ-разбора).",
    }


def parse_tz_with_gigachat(tz_text: str, cfg: dict[str, Any] | None = None) -> dict[str, Any]:
    """Отправляет текст ТЗ контракта в GigaChat-2-Pro и извлекает структурированные критерии SLA."""
    cfg = cfg or load_config()
    if not _load_credentials():
        return _fallback_parse_tz(tz_text)

    # Обрезаем слишком длинный текст до ~18 тыс. символов, сохраняя начало и конец
    snippet = tz_text if len(tz_text) <= 18000 else (tz_text[:12000] + "\n...\n" + tz_text[-6000:])

    system_prompt = (
        "Ты — юридический и технический аналитик муниципальных контрактов по 44-ФЗ на содержание "
        "наружного освещения. Извлеки из текста ТЗ ключевые параметры для автоматического контроля SLA. "
        "Ответь СТРОГО одним валидным JSON-объектом без лишнего текста со следующими полями:\n"
        "{\n"
        '  "contract_name": string,\n'
        '  "contract_period": string,\n'
        '  "contract_price_rub": number | null,\n'
        '  "n_points": integer | null,\n'
        '  "min_working_share_pct": number,\n'
        '  "deadlines_days": {\n'
        '    "crosswalk": integer,\n'
        '    "line_outage": integer,\n'
        '    "cat_ab": integer,\n'
        '    "cat_vg": integer,\n'
        '    "local": integer,\n'
        '    "architectural": integer\n'
        "  },\n"
        '  "penalty_rules": {\n'
        '    "underpayment_basis": string,\n'
        '    "daily_penalty_divisor": integer,\n'
        '    "pp1042_rate_pct": number\n'
        "  },\n"
        '  "architectural_lighting_included": boolean,\n'
        '  "notes_ru": string\n'
        "}\n"
        "Если какой-то срок не указан явно, используй ГОСТ Р 50597-2017 (табл. 6.8: переход/линия/АБ = 1 сут, "
        "ВГ = 2 сут, местные = 3 сут) и укажи это в notes_ru. По ПП РФ № 1042 для 500 млн–1 млрд ₽ ставка 0.4%."
    )

    try:
        raw = _chat_completion(
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Текст технического задания:\n\n{snippet}"},
            ],
            cfg=cfg,
            temperature=0.05,
            max_tokens=900,
        )
        parsed = _extract_json_block(raw)
        # Подстраховка от null в необязательных числовых полях
        dd = parsed.setdefault("deadlines_days", {})
        for k, v in (("crosswalk", 1), ("line_outage", 1), ("cat_ab", 1), ("cat_vg", 2), ("local", 3), ("architectural", 2)):
            if dd.get(k) is None:
                dd[k] = v
        pr = parsed.setdefault("penalty_rules", {})
        if pr.get("daily_penalty_divisor") is None:
            pr["daily_penalty_divisor"] = 300
        if pr.get("pp1042_rate_pct") is None:
            pr["pp1042_rate_pct"] = 0.4
        parsed["source"] = f"gigachat:{cfg.get('gigachat', {}).get('model', 'GigaChat-2-Pro')}"
        return parsed
    except Exception as exc:
        fb = _fallback_parse_tz(tz_text)
        fb["notes_ru"] = f"Ошибка GigaChat ({type(exc).__name__}: {exc}); использован локальный fallback."
        return fb


def verify_photo_with_gigachat(
    image_path: str | pathlib.Path,
    cv_summary: str = "",
    cfg: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Загружает фото в GigaChat-2-Pro (Vision) для перепроверки спорного/жюрийного кадра."""
    cfg = cfg or load_config()
    p = pathlib.Path(image_path)
    if not p.exists():
        raise FileNotFoundError(f"Файл изображения не найден: {p}")

    if not _load_credentials():
        return {
            "source": "disabled_no_key",
            "verdict_ru": "GigaChat не подключён (нет GIGACHAT_CREDENTIALS), использован локальный CV-конвейер.",
        }

    file_id = _upload_file_for_vision(p, cfg)

    prompt = (
        "Ты — эксперт системы «Светоконтроль» (муниципальный контроль уличного освещения и архитектурной подсветки). "
        "Проанализируй прикреплённую фотографию с городской камеры или телефона. "
        "Обязательно ИГНОРИРУЙ водяные знаки, надписи даты/времени (OSD) и не путай блики на мокром асфальте от дождя "
        "с провалом освещения. Если есть сводка локального CV-анализа, учти её, но при явном противоречии верь глазам.\n"
        + (f"\nСводка локального CV: {cv_summary}\n" if cv_summary else "")
        + "\nОтветь СТРОГО одним JSON-объектом:\n"
        "{\n"
        '  "time_of_day": "night" | "twilight" | "day",\n'
        '  "lighting_status": "ok" | "outage" | "uneven" | "architectural_off" | "daytime_burning" | "unclear",\n'
        '  "has_rain_or_wet_glare": boolean,\n'
        '  "has_watermark_or_osd": boolean,\n'
        '  "has_architectural_lighting": boolean,\n'
        '  "visible_working_lamps": integer,\n'
        '  "is_false_alarm": boolean,\n'
        '  "confidence": "high" | "medium" | "low",\n'
        '  "verdict_ru": "краткий вердикт для диспетчера (1 предложение)",\n'
        '  "act_description_ru": "деловая формулировка факта для акта/претензии МКУ КСЗ (1–2 предложения)"\n'
        "}"
    )

    raw = _chat_completion(
        messages=[
            {
                "role": "user",
                "content": prompt,
                "attachments": [file_id],
            }
        ],
        cfg=cfg,
        temperature=0.1,
        max_tokens=700,
    )
    result = _extract_json_block(raw)
    result["source"] = f"gigachat_vision:{cfg.get('gigachat', {}).get('model', 'GigaChat-2-Pro')}"
    result["file_id"] = file_id
    return result


if __name__ == "__main__":
    import sys

    sample_tz = (
        "Муниципальный контракт МКУ «Калининградская служба заказчика» на содержание сетей "
        "наружного освещения и архитектурной подсветки на 2026–2028 гг. Цена контракта: 989 млн руб. "
        "Количество светоточек: 40 000. Доля действующих светильников: не менее 95%. "
        "Срок устранения неисправностей на пешеходных переходах, при отключении линий и на магистралях "
        "категории А и Б — 1 сутки; на улицах категории В и Г — 2 суток; на местных проездах — 3 суток. "
        "Неустойка по ч. 7 ст. 34 44-ФЗ — 1/300 ключевой ставки ЦБ РФ; штраф по ПП РФ № 1042 — 0,4%."
    )
    print("=== 1. Тест разбора ТЗ через GigaChat-2-Pro ===")
    tz_res = parse_tz_with_gigachat(sample_tz)
    print(json.dumps(tz_res, ensure_ascii=False, indent=2))

    if len(sys.argv) > 1:
        img = pathlib.Path(sys.argv[1])
        print(f"\n=== 2. Тест Vision-проверки фото ({img.name}) ===")
        vis_res = verify_photo_with_gigachat(img, cv_summary="ИК-камера, 0 видимых опор, 90% черноты вдали")
        print(json.dumps(vis_res, ensure_ascii=False, indent=2))
