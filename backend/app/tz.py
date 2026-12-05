"""Загрузка ТЗ контракта в закрытом контуре: локальный детерминированный парсер правил с цитатами
(или ручной ввод параметров один раз в год). Внешние облачные API в закрытом контуре не вызываются.

Правила ТЗ хранятся в таблице tz_profiles; активный профиль управляет дедлайнами и контролем сроков.
Пока ТЗ не загружено — используются ориентиры из [tz_default] settings.toml (помечены как «по умолчанию»).
"""

from __future__ import annotations

import io
import json
import re
import sqlite3
from typing import Any

from .db import get_cfg
from . import gigachat

CATEGORY_PATTERNS: list[tuple[str, list[str], str]] = [
    ("line", ["полное погас", "погасани", "отключени линии", "участк"], "Полное погасание линии / участка"),
    ("ARCH", ["подсвет", "архитектур", "праздничн", "иллюминац"], "Архитектурная и праздничная подсветка"),
    ("ROAD", ["магистрал", "проспект", "пешеходн", "переход", "площад"], "Магистральные улицы, проспекты, пешеходные переходы"),
    ("P5", ["парк", "сквер", "аллей", "аллея", "двор", "бульвар"], "Парки, скверы, боковые аллеи"),
    ("P4", ["улиц", "тротуар", "проезд", "подход"], "Улицы, тротуары, подходы к домам и школам"),
]
APPLIES = {"ROAD": ["ROAD", "P1", "P2"], "P4": ["P3", "P4"], "P5": ["P5", "P6"], "ARCH": ["ARCH"]}


def default_rules() -> dict[str, Any]:
    d = get_cfg()["tz_default"]
    return {
        "burning_norm": float(d["burning_norm"]),
        "recheck_hours": float(d["recheck_hours"]),
        "line_outage_hours": float(d["line_outage_hours"]),
        "key_rate": float(d["key_rate"]),
        "penalty_divisor": float(d["penalty_divisor"]),
        "pp1042_rate": float(d["pp1042_rate"]),
        "deadlines": [dict(x) for x in d["deadlines"]],
        "contract_price_rub": float(get_cfg()["economics"]["contract_price_rub"]),
        "period_start": get_cfg()["economics"]["contract_start"],
        "period_end": get_cfg()["economics"]["contract_end"],
    }


def active_rules(conn: sqlite3.Connection) -> tuple[int | None, dict[str, Any]]:
    row = conn.execute("SELECT id, rules_json FROM tz_profiles WHERE is_active = 1 ORDER BY id DESC LIMIT 1").fetchone()
    if not row:
        return None, default_rules()
    rules = default_rules()
    rules.update({k: v for k, v in json.loads(row["rules_json"]).items() if v not in (None, [], "")})
    return row["id"], rules


def extract_text(filename: str, data: bytes) -> str:
    name = (filename or "").lower()
    if name.endswith(".docx"):
        import docx  # python-docx
        d = docx.Document(io.BytesIO(data))
        parts = [p.text for p in d.paragraphs]
        for t in d.tables:
            for row in t.rows:
                parts.append(" | ".join(c.text for c in row.cells))
        return "\n".join(p for p in parts if p.strip())
    for enc in ("utf-8", "cp1251"):
        try:
            return data.decode(enc)
        except UnicodeDecodeError:
            continue
    return data.decode("utf-8", errors="ignore")


def _to_hours(num: str, unit: str) -> float:
    v = float(num.replace(",", "."))
    u = unit.lower()
    if u.startswith(("сут", "дн", "ден")):
        return v * 24.0
    if u.startswith("мин"):
        return v / 60.0
    return v


_DUR = re.compile(r"(\d+(?:[.,]\d+)?)\s*\(?[а-яё ]*\)?\s*(час(?:а|ов)?|ч\.|суток|сутки|сут\.|дн(?:я|ей)?|рабочих дн|минут)", re.I)


def parse_rules_local(text: str) -> dict[str, Any]:
    """Детерминированный разбор ТЗ регулярными выражениями: каждый параметр подтверждается цитатой."""
    quotes: list[str] = []
    out: dict[str, Any] = {"deadlines": []}
    sentences = re.split(r"(?<=[.;\n])\s+", text)

    for s in sentences:
        low = s.lower()
        m = re.search(r"не\s+менее\s+(\d{2}(?:[.,]\d+)?)\s*%", low)
        if m and any(k in low for k in ("гор", "исправн", "работ", "светильник", "светоточ")) and "burning_norm" not in out:
            out["burning_norm"] = float(m.group(1).replace(",", ".")) / 100.0
            quotes.append(s.strip()[:300])
        if "1/300" in low and "penalty_divisor" not in out:
            out["penalty_divisor"] = 300.0
            quotes.append(s.strip()[:300])
        m = re.search(r"(\d[\d\s]{5,}(?:[.,]\d{2})?)\s*(?:руб|₽)", s)
        if m and "contract_price_rub" not in out and any(k in low for k in ("цена", "стоимост", "сумм")):
            out["contract_price_rub"] = float(re.sub(r"\s", "", m.group(1)).replace(",", "."))
            quotes.append(s.strip()[:300])
        if "повторн" in low and ("провер" in low or "контрол" in low) and "recheck_hours" not in out:
            rm = _DUR.search(s)
            if rm:
                out["recheck_hours"] = _to_hours(rm.group(1), rm.group(2))
                quotes.append(s.strip()[:300])
                continue
        dm = _DUR.search(s)
        if not dm or not any(k in low for k in ("устран", "восстанов", "замен", "срок")):
            continue
        hours = _to_hours(dm.group(1), dm.group(2))
        for code, keys, title in CATEGORY_PATTERNS:
            if any(k in low for k in keys):
                if code == "line":
                    out.setdefault("line_outage_hours", hours)
                elif not any(d["category"] == title for d in out["deadlines"]):
                    out["deadlines"].append({"category": title, "hours": hours, "applies_to": APPLIES[code]})
                quotes.append(s.strip()[:300])
                break
    out["quotes"] = list(dict.fromkeys(quotes))
    return out


def parse(conn: sqlite3.Connection, filename: str, text: str) -> dict[str, Any]:
    g = get_cfg()["gigachat"]
    text = text[: int(g.get("tz_max_chars", 60000))]
    parser, rules, error = "rules", None, None
    if gigachat.available() and g.get("use_for_tz_parsing", True):
        try:
            rules = gigachat.chat_json(gigachat.TZ_SYSTEM, text)
            if rules:
                parser = "gigachat"
        except Exception as e:  # сеть/ключ — честно сообщаем и уходим в fallback
            error = f"GigaChat недоступен: {e.__class__.__name__}"
    if not rules:
        rules = parse_rules_local(text)
    quotes = rules.pop("quotes", []) or []
    cur = conn.execute(
        "INSERT INTO tz_profiles (name, source_filename, parser, rules_json, quotes_json, is_active) VALUES (?, ?, ?, ?, ?, 0)",
        (f"ТЗ: {filename or 'текст'}", filename, parser, json.dumps(rules, ensure_ascii=False), json.dumps(quotes, ensure_ascii=False)),
    )
    conn.commit()
    merged = default_rules()
    merged.update({k: v for k, v in rules.items() if v not in (None, [], "")})
    found = [k for k, v in rules.items() if v not in (None, [], "")]
    return {
        "profile_id": cur.lastrowid,
        "parser": parser,
        "gigachat_available": gigachat.available(),
        "error": error,
        "extracted": rules,
        "effective_rules": merged,
        "found_fields": found,
        "missing_fields": [k for k in ("burning_norm", "deadlines", "line_outage_hours", "recheck_hours", "penalty_divisor", "contract_price_rub") if k not in found],
        "quotes": quotes,
        "chars": len(text),
    }


def apply(conn: sqlite3.Connection, profile_id: int, overrides: dict[str, Any] | None = None) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM tz_profiles WHERE id = ?", (profile_id,)).fetchone()
    if not row:
        raise KeyError(profile_id)
    if overrides:
        rules = json.loads(row["rules_json"])
        rules.update(overrides)
        conn.execute("UPDATE tz_profiles SET rules_json = ? WHERE id = ?", (json.dumps(rules, ensure_ascii=False), profile_id))
    conn.execute("UPDATE tz_profiles SET is_active = 0")
    conn.execute("UPDATE tz_profiles SET is_active = 1 WHERE id = ?", (profile_id,))
    conn.commit()
    return dict(active_rules(conn)[1])


MANUAL_KEYS = {"burning_norm", "recheck_hours", "line_outage_hours", "key_rate", "penalty_divisor", "pp1042_rate",
               "deadlines", "contract_price_rub", "period_start", "period_end"}


def save_manual(conn: sqlite3.Connection, rules: dict[str, Any], name: str | None = None) -> int:
    clean = {k: v for k, v in rules.items() if k in MANUAL_KEYS and v not in (None, "")}
    for k in ("burning_norm", "recheck_hours", "line_outage_hours", "key_rate", "penalty_divisor", "pp1042_rate", "contract_price_rub"):
        if k in clean:
            clean[k] = float(clean[k])
    if "deadlines" in clean:
        clean["deadlines"] = [{"category": str(d["category"]), "hours": float(d["hours"]), "applies_to": list(d["applies_to"])}
                              for d in clean["deadlines"] if d.get("category") and d.get("hours")]
    cur = conn.execute(
        "INSERT INTO tz_profiles (name, source_filename, parser, rules_json, quotes_json, is_active) VALUES (?, NULL, 'manual', ?, '[]', 0)",
        (name or "ТЗ: ручной ввод", json.dumps(clean, ensure_ascii=False)),
    )
    conn.execute("UPDATE tz_profiles SET is_active = 0")
    conn.execute("UPDATE tz_profiles SET is_active = 1 WHERE id = ?", (cur.lastrowid,))
    conn.commit()
    return cur.lastrowid


def deactivate(conn: sqlite3.Connection) -> None:
    conn.execute("UPDATE tz_profiles SET is_active = 0")
    conn.commit()


def list_profiles(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    return [
        dict(r) | {"rules": json.loads(r["rules_json"]), "quotes": json.loads(r["quotes_json"])}
        for r in conn.execute("SELECT id, name, source_filename, parser, rules_json, quotes_json, is_active, created_at FROM tz_profiles ORDER BY id DESC")
    ]
