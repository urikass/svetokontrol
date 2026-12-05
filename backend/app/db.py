"""Подключение к data/svetokontrol.db + аддитивная миграция таблиц этапа 3 (жизненный цикл, ТЗ, уведомления).

Новые таблицы продублированы в db/schema.sql (единый источник правды).
"""

from __future__ import annotations

import os
import pathlib
import sqlite3
import sys

# Загрузчик xet у Hugging Face зависает на этой сети — качаем веса обычным HTTP
os.environ.setdefault("HF_HUB_DISABLE_XET", "1")
from functools import lru_cache
from typing import Any

PROJECT_ROOT = pathlib.Path(__file__).resolve().parents[2]
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from ml.config import load_config  # noqa: E402

STAGE3_SQL = """
CREATE TABLE IF NOT EXISTS tz_profiles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    source_filename TEXT,
    parser          TEXT    NOT NULL DEFAULT 'default', -- default | rules | gigachat | manual
    rules_json      TEXT    NOT NULL,
    quotes_json     TEXT    NOT NULL DEFAULT '[]',
    is_active       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS incident_lifecycle (
    incident_id         INTEGER PRIMARY KEY REFERENCES incidents(id) ON DELETE CASCADE,
    lifecycle_status    TEXT    NOT NULL DEFAULT 'notified', -- unconfirmed | notified | claim | resolved_on_time | resolved_overdue
    tz_category         TEXT,
    deadline_hours      REAL    NOT NULL,
    notified_at         TEXT    NOT NULL,
    deadline_at         TEXT    NOT NULL,
    rechecks_count      INTEGER NOT NULL DEFAULT 0,
    last_recheck_at     TEXT,
    last_observation    TEXT,                                -- dark | lit | skipped_day
    resolved_at         TEXT,
    reaction_hours      REAL,
    overdue_days        INTEGER NOT NULL DEFAULT 0,
    claim_opened_at     TEXT,
    underpayment_rub    REAL    NOT NULL DEFAULT 0.0,
    penalty_rub         REAL    NOT NULL DEFAULT 0.0,
    manual_observation  TEXT,                                -- lit | dark (ручная перепроверка оператора)
    sim_repair_hours    REAL,                                -- моделируемое время ремонта (NULL = не чинят)
    is_simulated        INTEGER NOT NULL DEFAULT 1,
    tz_profile_id       INTEGER REFERENCES tz_profiles(id),
    next_check_at       TEXT,                                -- следующая повторная проверка (вечер, при включённом свете)
    confirm_status      TEXT,                                -- confirmed | unconfirmed (серия кадров, фильтр фар)
    confirm_json        TEXT
);

CREATE INDEX IF NOT EXISTS idx_lc_status ON incident_lifecycle(lifecycle_status);

CREATE TABLE IF NOT EXISTS notifications (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id     INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    kind            TEXT    NOT NULL,                        -- notify | claim
    sent_at         TEXT    NOT NULL,
    recipient       TEXT    NOT NULL,
    payload_json    TEXT    NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_notif_unique ON notifications(incident_id, kind);

CREATE TABLE IF NOT EXISTS recheck_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sim_time        TEXT    NOT NULL,
    is_night        INTEGER NOT NULL,
    checked         INTEGER NOT NULL DEFAULT 0,
    still_dark      INTEGER NOT NULL DEFAULT 0,
    resolved        INTEGER NOT NULL DEFAULT 0,
    new_claims      INTEGER NOT NULL DEFAULT 0,
    new_notifications INTEGER NOT NULL DEFAULT 0,
    duplicates_suppressed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sim_state (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_checks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    original_name   TEXT,
    mode            TEXT    NOT NULL,                        -- ai | fast
    gost_class      TEXT    NOT NULL,
    verdict_code    TEXT,
    verdict_ru      TEXT,
    result_json     TEXT    NOT NULL DEFAULT '{}',
    card_path       TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS photo_incidents (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    street_key            TEXT    NOT NULL,
    street_name           TEXT    NOT NULL,
    gost_class            TEXT    NOT NULL DEFAULT 'P4',
    status                TEXT    NOT NULL DEFAULT 'notified', -- notified | claim | resolved_on_time | resolved_overdue | ok
    deadline_seconds      REAL    NOT NULL DEFAULT 10.0,
    detected_at           TEXT    NOT NULL,
    deadline_at           TEXT    NOT NULL,
    last_checked_at       TEXT    NOT NULL,
    resolved_at           TEXT,
    reaction_seconds      REAL,
    overdue_seconds       REAL    NOT NULL DEFAULT 0.0,
    checks_count          INTEGER NOT NULL DEFAULT 1,
    notifications_sent    INTEGER NOT NULL DEFAULT 1,
    duplicates_suppressed INTEGER NOT NULL DEFAULT 0,
    points_affected       INTEGER NOT NULL DEFAULT 1,
    underpayment_rub      REAL    NOT NULL DEFAULT 0.0,
    penalty_rub           REAL    NOT NULL DEFAULT 0.0,
    first_verdict_ru      TEXT,
    last_verdict_ru       TEXT,
    first_card_path       TEXT,
    last_card_path        TEXT,
    notes                 TEXT
);

CREATE INDEX IF NOT EXISTS idx_photo_inc_key ON photo_incidents(street_key, status);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token        TEXT PRIMARY KEY,
    username     TEXT NOT NULL,
    full_name    TEXT NOT NULL,
    role         TEXT NOT NULL,
    role_label   TEXT NOT NULL,
    logged_in_at TEXT NOT NULL
);
"""


@lru_cache(maxsize=1)
def get_cfg() -> dict[str, Any]:
    return load_config()


def db_path() -> pathlib.Path:
    cfg = get_cfg()
    p = pathlib.Path(cfg.get("paths", {}).get("db_path") or "")
    if not p.is_file():
        p = PROJECT_ROOT / "data" / "svetokontrol.db"
    return p


def path_from_cfg(key: str, fallback: str) -> pathlib.Path:
    p = pathlib.Path(get_cfg().get("paths", {}).get(key) or (PROJECT_ROOT / fallback))
    p.mkdir(parents=True, exist_ok=True)
    return p


def connect() -> sqlite3.Connection:
    conn = sqlite3.connect(db_path(), check_same_thread=False, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def get_conn():
    """FastAPI dependency: одно соединение на запрос."""
    conn = connect()
    try:
        yield conn
    finally:
        conn.close()


def migrate() -> None:
    conn = connect()
    try:
        conn.executescript(STAGE3_SQL)
        have = {r[1] for r in conn.execute("PRAGMA table_info(incident_lifecycle)")}
        for col in ("next_check_at", "confirm_status", "confirm_json"):
            if col not in have:
                conn.execute(f"ALTER TABLE incident_lifecycle ADD COLUMN {col} TEXT")
        conn.commit()
    finally:
        conn.close()
