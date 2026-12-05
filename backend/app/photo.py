"""Живая проверка любого фото в закрытом контуре (100% локально, без внешних облачных API):
4 локальные нейросети («Подробный») или быстрый CV-режим («Быстрый»), авто-подбор ГОСТ-класса по объекту/настройкам,
отдельная таблица photo_incidents с автозакрытием ДО→ПОСЛЕ и выгрузкой ведомости фактов (DOCX/XLSX)."""

from __future__ import annotations

import datetime as dt
import io
import json
import math
import pathlib
import re
import sqlite3
import threading
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.shared import Cm, Pt
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .db import get_cfg, path_from_cfg
from . import gigachat

_LOCK = threading.Lock()
_BUSY = False
_AI_OK: bool | None = None

OK_VERDICTS = {"day", "ok_lit", "ir_ok_lights_working", "lawn_skip_need_day_mask", "camera_fault"}

PHOTO_STATUS_RU = {
    "notified": "В работе (срок идёт)",
    "claim": "Просрочено (на комиссию)",
    "resolved_on_time": "Выполнено в срок",
    "resolved_overdue": "Выполнено с просрочкой",
    "ok": "Норма (без нарушений)",
}

MODE_LABEL_RU = {
    "ai": "Подробный (локальный ИИ)",
    "fast": "Быстрый",
}


def is_busy() -> bool:
    return _BUSY


def normalize_mode(mode: str | None) -> str:
    m = (mode or "").strip().lower()
    if m in ("fast", "quick", "light", "быстрый", "лёгкий", "легкий"):
        return "fast"
    return "ai"


def get_app_settings(conn: sqlite3.Connection) -> dict[str, Any]:
    """Глобальные настройки системы (задаются один раз в разделе «Настройки», а не на каждом фото)."""
    cfg = get_cfg()
    sec = cfg.get("security", {})
    defaults: dict[str, Any] = {
        "photo_mode": "fast" if normalize_mode(sec.get("default_photo_mode", "detailed")) == "fast" else "detailed",
        "photo_deadline_seconds": float(sec.get("default_photo_deadline_seconds", 10.0)),
        "auto_gost_by_camera": True,
        "default_gost_class": "P4",
        "closed_contour": bool(sec.get("closed_contour", True)),
        "contour_label": str(sec.get("contour_label", "Закрытый контур · локальный ИИ")),
    }
    row = conn.execute("SELECT value FROM sim_state WHERE key = 'app_settings'").fetchone()
    if row and row["value"]:
        try:
            saved = json.loads(row["value"])
            if isinstance(saved, dict):
                for k in ("photo_mode", "photo_deadline_seconds", "auto_gost_by_camera", "default_gost_class"):
                    if k in saved and saved[k] is not None:
                        defaults[k] = saved[k]
        except json.JSONDecodeError:
            pass
    defaults["photo_deadline_seconds"] = max(1.0, float(defaults["photo_deadline_seconds"]))
    return defaults


def save_app_settings(conn: sqlite3.Connection, patch: dict[str, Any]) -> dict[str, Any]:
    cur = get_app_settings(conn)
    if "photo_mode" in patch and patch["photo_mode"] is not None:
        cur["photo_mode"] = "fast" if normalize_mode(str(patch["photo_mode"])) == "fast" else "detailed"
    if "photo_deadline_seconds" in patch and patch["photo_deadline_seconds"] is not None:
        cur["photo_deadline_seconds"] = max(1.0, float(patch["photo_deadline_seconds"]))
    if "auto_gost_by_camera" in patch and patch["auto_gost_by_camera"] is not None:
        cur["auto_gost_by_camera"] = bool(patch["auto_gost_by_camera"])
    if "default_gost_class" in patch and patch["default_gost_class"]:
        g = str(patch["default_gost_class"]).strip().upper()
        if g in ("P1", "P2", "P3", "P4", "P5", "P6", "ROAD"):
            cur["default_gost_class"] = g
    to_store = {k: cur[k] for k in ("photo_mode", "photo_deadline_seconds", "auto_gost_by_camera", "default_gost_class")}
    conn.execute(
        "INSERT OR REPLACE INTO sim_state (key, value) VALUES ('app_settings', ?)",
        (json.dumps(to_store, ensure_ascii=False),),
    )
    conn.commit()
    return cur


def resolve_gost_class(conn: sqlite3.Connection, display_street: str, explicit_gost: str | None) -> str:
    """Подбирает класс освещённости автоматически по камере/площадке или настройкам, чтобы оператор не учил ГОСТы."""
    settings = get_app_settings(conn)
    if explicit_gost and not settings.get("auto_gost_by_camera", True):
        return explicit_gost
    prefix = re.split(r"[#\s_\-]+", display_street.upper())[0]
    if prefix:
        row = conn.execute("SELECT default_gost_class FROM sites WHERE UPPER(site_code) = ?", (prefix,)).fetchone()
        if row and row["default_gost_class"]:
            return str(row["default_gost_class"])
    if explicit_gost:
        return explicit_gost
    return str(settings.get("default_gost_class", "P4"))


def ai_available() -> bool:
    global _AI_OK
    if _AI_OK is None:
        try:
            import torch, transformers, ultralytics, rapidocr_onnxruntime  # noqa: F401
            _AI_OK = True
        except Exception:
            _AI_OK = False
    return _AI_OK


def _safe(name: str) -> str:
    return re.sub(r"[^\w.\-]+", "_", name)[:80] or "photo.jpg"


def _normalize_street(filename: str, street_name: str | None) -> tuple[str, str]:
    raw = (street_name or "").strip()
    if not raw:
        stem = pathlib.Path(filename).stem.strip() or "Без названия"
        # Автоматически отрезаем хвост даты/времени в именах кадров камер БГ
        # (напр. POBEDI32#3_2026_10_31_15_09_40 -> POBEDI32#3), чтобы кадры одной камеры матчились сами!
        cleaned = re.sub(r"[\s_\-]+20\d{2}[\s_\-]?\d{2}[\s_\-]?\d{2}(?:[\s_\-]?\d{2}){0,3}$", "", stem)
        cleaned = re.sub(r"\s*\(\d+\)$", "", cleaned).strip(" _-")
        raw = cleaned or stem
    key = re.sub(r"[\s_\-]+", " ", raw.lower()).strip()
    return key, raw


def _now_iso() -> str:
    return dt.datetime.now().isoformat(timespec="milliseconds")


def _parse_iso(s: str | None) -> dt.datetime:
    if not s:
        return dt.datetime.now()
    return dt.datetime.fromisoformat(s)


def _calc_fines(overdue_seconds: float, deadline_seconds: float, points: int, cfg: dict[str, Any]) -> tuple[float, float, str]:
    """Фиксирует фактическую длительность просрочки для журнала проверок фото.
    При коротких тестовых интервалах (< 1 ч, напр. 10 с) суммы в рублях НЕ начисляются —
    фиксируется только фактическое время просрочки. При реальных сроках по ТЗ (>= 1 ч)
    возвращается справочная оценка возможной экономии для рассмотрения комиссией.
    """
    if overdue_seconds <= 0:
        return 0.0, 0.0, ""
    if deadline_seconds < 3600.0:
        return 0.0, 0.0, f"Фактическая просрочка +{_fmt_duration(overdue_seconds)} (ускоренный режим проверки)."
    eco = cfg["economics"]
    c_point_day = float(eco["contract_price_rub"]) / float(eco["n_points_city"]) / float(eco["contract_days"])
    key_rate = float(eco.get("cb_key_rate", 0.16))
    divisor = float(eco.get("penalty_44fz_divisor", 300.0))
    overdue_days_eq = max(1, math.ceil(overdue_seconds / 86400.0))
    note = f"Фактическая просрочка {_fmt_duration(overdue_seconds)} ({overdue_days_eq} сут.)."
    underpayment = round(overdue_days_eq * max(1, points) * c_point_day, 2)
    penalty = round((1.0 / divisor) * key_rate * underpayment, 2)
    return underpayment, penalty, note


def _fmt_duration(sec: float | None) -> str:
    if sec is None:
        return "—"
    s = max(0.0, float(sec))
    if s < 60:
        return f"{s:.1f} с"
    if s < 3600:
        return f"{int(s // 60)} м {int(s % 60)} с"
    return f"{s / 3600:.1f} ч"


def _row_to_dict(r: sqlite3.Row, now: dt.datetime) -> dict[str, Any]:
    d = dict(r)
    d["status_ru"] = PHOTO_STATUS_RU.get(d["status"], d["status"])
    d["first_card_url"] = f"/api/v1/checks/{d['first_card_path']}" if d.get("first_card_path") else None
    d["last_card_url"] = f"/api/v1/checks/{d['last_card_path']}" if d.get("last_card_path") else None
    dl = _parse_iso(d["deadline_at"])
    if d["status"] in ("notified", "claim"):
        rem = (dl - now).total_seconds()
        d["remaining_seconds"] = round(rem, 1)
    else:
        d["remaining_seconds"] = 0.0
    return d


def refresh_photo_incidents(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    """Обновляет истёкшие таймеры в таблице photo_incidents и возвращает актуальный список."""
    cfg = get_cfg()
    now = dt.datetime.now()
    rows = conn.execute("SELECT * FROM photo_incidents ORDER BY id DESC").fetchall()
    changed = False
    for r in rows:
        if r["status"] in ("notified", "claim"):
            dl = _parse_iso(r["deadline_at"])
            if now > dl:
                ov_sec = round((now - dl).total_seconds(), 2)
                u, p, note = _calc_fines(ov_sec, float(r["deadline_seconds"]), int(r["points_affected"]), cfg)
                conn.execute(
                    """UPDATE photo_incidents
                       SET status='claim', overdue_seconds=?, underpayment_rub=?, penalty_rub=?, notes=?
                       WHERE id=?""",
                    (ov_sec, u, p, note, r["id"]),
                )
                changed = True
    if changed:
        conn.commit()
        rows = conn.execute("SELECT * FROM photo_incidents ORDER BY id DESC").fetchall()
    return [_row_to_dict(r, now) for r in rows]


def clear_photo_incidents(conn: sqlite3.Connection) -> int:
    cur = conn.execute("DELETE FROM photo_incidents")
    conn.commit()
    return cur.rowcount


def delete_photo_incident(conn: sqlite3.Connection, item_id: int) -> bool:
    cur = conn.execute("DELETE FROM photo_incidents WHERE id = ?", (item_id,))
    conn.commit()
    return cur.rowcount > 0


def _update_photo_incident(
    conn: sqlite3.Connection,
    filename: str,
    street_name: str | None,
    gost_class: str,
    deadline_seconds: float,
    is_lit: bool,
    verdict_ru: str,
    card_name: str,
    lamp_blobs: int,
    cfg: dict[str, Any],
) -> tuple[dict[str, Any], str]:
    """Обновляет отдельную таблицу photo_incidents:
    - тёмное фото на новой улице → открывает инцидент и запускает таймер на deadline_seconds;
    - повторное тёмное фото на той же улице → подавляет дубль, обновляет счётчик и проверяет просрочку;
    - освещённое фото на той же улице → АВТОМАТИЧЕСКИ закрывает инцидент (Решён в срок / с просрочкой) и сохраняет фото ПОСЛЕ!
    """
    refresh_photo_incidents(conn)
    street_key, display_name = _normalize_street(filename, street_name)
    now = dt.datetime.now()
    now_s = now.isoformat(timespec="milliseconds")
    dl_sec = max(1.0, float(deadline_seconds))

    active = conn.execute(
        "SELECT * FROM photo_incidents WHERE street_key = ? AND status IN ('notified', 'claim') ORDER BY id DESC LIMIT 1",
        (street_key,),
    ).fetchone()

    if active is not None:
        detected = _parse_iso(active["detected_at"])
        deadline = _parse_iso(active["deadline_at"])
        checks_n = int(active["checks_count"]) + 1

        if is_lit:
            reaction_s = round(max(0.0, (now - detected).total_seconds()), 2)
            if now <= deadline:
                new_status = "resolved_on_time"
                ov_s, u_rub, p_rub = 0.0, 0.0, 0.0
                note = f"Свет восстановлен в срок за {_fmt_duration(reaction_s)} (лимит {_fmt_duration(float(active['deadline_seconds']))})."
                action = f"ВЫПОЛНЕНО В СРОК: свет на «{display_name}» появился через {_fmt_duration(reaction_s)} (лимит {_fmt_duration(float(active['deadline_seconds']))}). Инцидент закрыт."
            else:
                new_status = "resolved_overdue"
                ov_s = round((now - deadline).total_seconds(), 2)
                u_rub, p_rub, fine_note = _calc_fines(ov_s, float(active["deadline_seconds"]), int(active["points_affected"]), cfg)
                note = f"Свет восстановлен с просрочкой (+{_fmt_duration(ov_s)}). {fine_note}"
                action = f"ВЫПОЛНЕНО С ПРОСРОЧКОЙ: свет на «{display_name}» появился через {_fmt_duration(reaction_s)} (+{_fmt_duration(ov_s)} сверх срока). Факт просрочки зафиксирован в ведомости для комиссии."

            conn.execute(
                """UPDATE photo_incidents
                   SET status=?, last_checked_at=?, resolved_at=?, reaction_seconds=?, overdue_seconds=?,
                       checks_count=?, underpayment_rub=?, penalty_rub=?, last_verdict_ru=?, last_card_path=?, notes=?
                   WHERE id=?""",
                (new_status, now_s, now_s, reaction_s, ov_s, checks_n, u_rub, p_rub, verdict_ru, card_name, note, active["id"]),
            )
            conn.commit()
            row = conn.execute("SELECT * FROM photo_incidents WHERE id=?", (active["id"],)).fetchone()
            return _row_to_dict(row, now), action

        # Всё ещё темно -> дедупликация, новое уведомление НЕ отправляем
        dups = int(active["duplicates_suppressed"]) + 1
        if now > deadline:
            new_status = "claim"
            ov_s = round((now - deadline).total_seconds(), 2)
            u_rub, p_rub, fine_note = _calc_fines(ov_s, float(active["deadline_seconds"]), int(active["points_affected"]), cfg)
            note = f"Повторная проверка: света всё ещё нет (дублей подавлено: {dups}). {fine_note}"
            action = f"ПРОСРОЧЕНО (дубль уведомления подавлен): на «{display_name}» по-прежнему темно, срок истёк (+{_fmt_duration(ov_s)}). Факт передан в ведомость для комиссии."
        else:
            new_status = "notified"
            ov_s, u_rub, p_rub = 0.0, 0.0, 0.0
            rem = (deadline - now).total_seconds()
            note = f"Повторная проверка: темно, таймер идёт (осталось {_fmt_duration(rem)}; дублей подавлено: {dups})."
            action = f"ДЕДУПЛИКАЦИЯ: по «{display_name}» инцидент уже открыт, новое уведомление НЕ отправлено (осталось {_fmt_duration(rem)})."

        conn.execute(
            """UPDATE photo_incidents
               SET status=?, last_checked_at=?, overdue_seconds=?, checks_count=?, duplicates_suppressed=?,
                   underpayment_rub=?, penalty_rub=?, last_verdict_ru=?, last_card_path=?, notes=?
               WHERE id=?""",
            (new_status, now_s, ov_s, checks_n, dups, u_rub, p_rub, verdict_ru, card_name, note, active["id"]),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM photo_incidents WHERE id=?", (active["id"],)).fetchone()
        return _row_to_dict(row, now), action

    # Активного инцидента по этой улице нет
    pts = 2 if lamp_blobs == 0 else 1
    if is_lit:
        cur = conn.execute(
            """INSERT INTO photo_incidents
               (street_key, street_name, gost_class, status, deadline_seconds, detected_at, deadline_at,
                last_checked_at, resolved_at, reaction_seconds, checks_count, notifications_sent,
                points_affected, first_verdict_ru, last_verdict_ru, first_card_path, last_card_path, notes)
               VALUES (?, ?, ?, 'ok', ?, ?, ?, ?, ?, 0.0, 1, 0, ?, ?, ?, ?, ?, ?)""",
            (street_key, display_name, gost_class, dl_sec, now_s, now_s, now_s, now_s, pts,
             verdict_ru, verdict_ru, card_name, card_name, "Освещение в норме — нарушение не зафиксировано."),
        )
        conn.commit()
        row = conn.execute("SELECT * FROM photo_incidents WHERE id=?", (cur.lastrowid,)).fetchone()
        return _row_to_dict(row, now), f"НОРМА: освещение на «{display_name}» в порядке, инцидент не открыт."

    dl_iso = (now + dt.timedelta(seconds=dl_sec)).isoformat(timespec="milliseconds")
    cur = conn.execute(
        """INSERT INTO photo_incidents
           (street_key, street_name, gost_class, status, deadline_seconds, detected_at, deadline_at,
            last_checked_at, checks_count, notifications_sent, points_affected,
            first_verdict_ru, last_verdict_ru, first_card_path, last_card_path, notes)
           VALUES (?, ?, ?, 'notified', ?, ?, ?, ?, 1, 1, ?, ?, ?, ?, ?, ?)""",
        (street_key, display_name, gost_class, dl_sec, now_s, dl_iso, now_s, pts,
         verdict_ru, verdict_ru, card_name, card_name,
         f"Открыт инцидент, запущен таймер на {_fmt_duration(dl_sec)}. Загрузите освещённое фото с тем же именем «{display_name}» для проверки исправления."),
    )
    conn.commit()
    row = conn.execute("SELECT * FROM photo_incidents WHERE id=?", (cur.lastrowid,)).fetchone()
    return _row_to_dict(row, now), f"ОТКРЫТ ИНЦИДЕНТ по «{display_name}»: запущен таймер на {_fmt_duration(dl_sec)}. Отправлено 1 уведомление."


def export_photo_incidents_xlsx(conn: sqlite3.Connection) -> bytes:
    """Экспортирует отдельную ведомость фактов по проверенным фото в XLSX (без начисления штрафов/пеней)."""
    items = refresh_photo_incidents(conn)
    wb = Workbook()
    ws = wb.active
    ws.title = "Факты проверок фото"
    head_fill = PatternFill("solid", fgColor="1E3A5F")
    head_font = Font(bold=True, color="FFFFFF", size=10)
    total_fill = PatternFill("solid", fgColor="E5E7EB")
    ref_fill = PatternFill("solid", fgColor="F3F4F6")

    ws.append(["«Светоконтроль» — Отдельная ведомость фактов исполнения работ по загруженным фото"])
    ws["A1"].font = Font(bold=True, size=13)
    ws.append([f"Сформировано: {dt.datetime.now():%d.%m.%Y %H:%M:%S} | Записей: {len(items)} | Программа фиксирует факты и время просрочки; удержания не начисляются автоматически."])
    ws["A2"].font = Font(italic=True, color="4B5563")
    ws.append([])

    headers = [
        "№", "Улица / Объект", "Дата/время обнаружения", "Срок по настройкам",
        "Предельный срок", "Дата/время устранения", "Время реакции", "Просрочка",
        "Проверок", "Дублей подавлено", "Статус работ", "Вердикт ДО", "Вердикт ПОСЛЕ", "Примечание",
    ]
    ws.append(headers)
    h_row = ws.max_row
    for idx in range(1, len(headers) + 1):
        cell = ws.cell(h_row, idx)
        cell.fill = head_fill
        cell.font = head_font
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    tot_u = 0.0
    tot_p = 0.0
    tot_ov_sec = 0.0
    on_time_cnt = 0
    overdue_cnt = 0
    for idx, it in enumerate(items, 1):
        u = float(it.get("underpayment_rub") or 0.0)
        p = float(it.get("penalty_rub") or 0.0)
        ov_s = float(it.get("overdue_seconds") or 0.0)
        tot_u += u
        tot_p += p
        tot_ov_sec += ov_s
        if it.get("status") == "resolved_on_time":
            on_time_cnt += 1
        elif it.get("status") in ("claim", "resolved_overdue"):
            overdue_cnt += 1
        ws.append([
            idx,
            it["street_name"],
            it["detected_at"][:19].replace("T", " "),
            _fmt_duration(it["deadline_seconds"]),
            it["deadline_at"][:19].replace("T", " "),
            it["resolved_at"][:19].replace("T", " ") if it.get("resolved_at") else "—",
            _fmt_duration(it.get("reaction_seconds")),
            _fmt_duration(ov_s) if ov_s > 0 else "0",
            it["checks_count"],
            it["duplicates_suppressed"],
            it["status_ru"],
            it.get("first_verdict_ru") or "—",
            it.get("last_verdict_ru") or "—",
            it.get("notes") or "",
        ])

    ws.append([
        "", "ИТОГО ПО РАБОТАМ", f"Записей: {len(items)}", "", "", "", "",
        _fmt_duration(tot_ov_sec) if tot_ov_sec > 0 else "0", "", "",
        f"В срок: {on_time_cnt} | Просрочено: {overdue_cnt}", "", "", "",
    ])
    t_row = ws.max_row
    for idx in range(1, len(headers) + 1):
        c = ws.cell(t_row, idx)
        c.fill = total_fill
        c.font = Font(bold=True)

    potential_savings = round(tot_u + tot_p, 2)
    ws.append([])
    if potential_savings > 0:
        ws.append([
            "",
            "Справочно: возможная экономия при подтверждении просрочек комиссией (не является начислением штрафа/пени)",
            "", "", "", "", "", "", "", "",
            f"до {potential_savings:,.2f} ₽".replace(",", " ").replace(".", ","),
            "", "", "",
        ])
    else:
        ws.append([
            "",
            "Примечание: программа фиксирует факты и длительность просрочки; решение об удержаниях принимается комиссией отдельным документом.",
            "", "", "", "", "", "", "", "", "", "", "", "",
        ])
    r_row = ws.max_row
    for idx in range(1, len(headers) + 1):
        c = ws.cell(r_row, idx)
        c.fill = ref_fill
        c.font = Font(italic=True, color="374151")

    widths = [5, 24, 20, 16, 20, 20, 14, 15, 10, 12, 26, 28, 28, 38]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def export_photo_incidents_docx(conn: sqlite3.Connection) -> bytes:
    """Экспортирует отдельную ведомость фактов по проверенным фото в DOCX с фото ДО/ПОСЛЕ (без начисления штрафов)."""
    items = refresh_photo_incidents(conn)
    checks_dir = path_from_cfg("checks_dir", "data/checks")
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    sec.left_margin = sec.right_margin = Cm(1.5)
    sec.top_margin = sec.bottom_margin = Cm(1.5)

    h = doc.add_heading("ВЕДОМОСТЬ ФАКТОВ ПО ПРОВЕРЕННЫМ ФОТОГРАФИЯМ (ОТДЕЛЬНЫЙ ЖУРНАЛ)", level=1)
    for r in h.runs:
        r.font.name = "Arial"
    p0 = doc.add_paragraph(
        f"Система «Светоконтроль» (закрытый контур) · Сформировано: {dt.datetime.now():%d.%m.%Y %H:%M:%S} · "
        f"Объектов в журнале: {len(items)} (отдельно от основного архива камер). "
        f"Программа фиксирует факты нарушений и время просрочки; решение об удержаниях принимается комиссией отдельным документом."
    )
    p0.runs[0].font.size = Pt(9)

    cols = [
        "№", "Улица / Объект", "Начало", "Срок", "Устранено",
        "Реакция / Просрочка", "Статус работ",
    ]
    tbl = doc.add_table(rows=1, cols=len(cols))
    tbl.style = "Table Grid"
    for i, title in enumerate(cols):
        cell = tbl.rows[0].cells[i]
        cell.text = title
        for run in cell.paragraphs[0].runs:
            run.bold = True
            run.font.size = Pt(8.5)

    tot_u, tot_p, tot_ov_sec = 0.0, 0.0, 0.0
    on_time_cnt, overdue_cnt = 0, 0
    for idx, it in enumerate(items, 1):
        u = float(it.get("underpayment_rub") or 0.0)
        p = float(it.get("penalty_rub") or 0.0)
        ov_s = float(it.get("overdue_seconds") or 0.0)
        tot_u += u
        tot_p += p
        tot_ov_sec += ov_s
        if it.get("status") == "resolved_on_time":
            on_time_cnt += 1
        elif it.get("status") in ("claim", "resolved_overdue"):
            overdue_cnt += 1
        ov_txt = f"проср. +{_fmt_duration(ov_s)}" if ov_s > 0 else "в срок"
        react_txt = f"{_fmt_duration(it.get('reaction_seconds'))} ({ov_txt})" if it.get("resolved_at") else ov_txt
        vals = [
            str(idx),
            it["street_name"],
            it["detected_at"][:19].replace("T", " "),
            _fmt_duration(it["deadline_seconds"]),
            it["resolved_at"][:19].replace("T", " ") if it.get("resolved_at") else "—",
            react_txt,
            it["status_ru"],
        ]
        row = tbl.add_row().cells
        for i, v in enumerate(vals):
            row[i].text = v
            for run in row[i].paragraphs[0].runs:
                run.font.size = Pt(8.5)

    tot_row = tbl.add_row().cells
    tot_row[1].text = f"ИТОГО ({len(items)} записей)"
    tot_row[5].text = f"Просрочка: {_fmt_duration(tot_ov_sec)}" if tot_ov_sec > 0 else "Просрочек нет"
    tot_row[6].text = f"В срок: {on_time_cnt} · Проср.: {overdue_cnt}"
    for c_idx in (1, 5, 6):
        for run in tot_row[c_idx].paragraphs[0].runs:
            run.bold = True
            run.font.size = Pt(9)

    potential_savings = round(tot_u + tot_p, 2)
    ref_p = doc.add_paragraph()
    if potential_savings > 0:
        ref_txt = (
            f"Справочно: при подтверждении указанных просрочек комиссией ориентировочная возможная экономия "
            f"может составить до {potential_savings:,.2f} ₽ ".replace(",", " ").replace(".", ",")
            + "(расчёт справочный, программа не начисляет удержания и пени)."
        )
    else:
        ref_txt = (
            "Примечание: в ведомости зафиксированы факты нарушений и длительность просрочки. "
            "Программа не начисляет удержания и пени автоматически — решение выносится комиссией отдельным документом."
        )
    ref_r = ref_p.add_run(ref_txt)
    ref_r.italic = True
    ref_r.font.size = Pt(8.5)

    # Приложение с карточками ДО и ПОСЛЕ
    doc.add_heading("Фотоматериалы (ДО и ПОСЛЕ)", level=2)
    for idx, it in enumerate(items, 1):
        doc.add_paragraph(
            f"{idx}. {it['street_name']} — {it['status_ru']} | {it.get('notes') or ''}"
        ).runs[0].bold = True
        first_p = checks_dir / it["first_card_path"] if it.get("first_card_path") else None
        last_p = checks_dir / it["last_card_path"] if it.get("last_card_path") else None
        if first_p and first_p.is_file():
            doc.add_paragraph(f"ДО ({it.get('first_verdict_ru') or '—'}):")
            doc.add_picture(str(first_p), width=Cm(17))
        if last_p and last_p.is_file() and (not first_p or last_p.name != first_p.name):
            doc.add_paragraph(f"ПОСЛЕ ({it.get('last_verdict_ru') or '—'}):")
            doc.add_picture(str(last_p), width=Cm(17))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()


def check(
    conn: sqlite3.Connection,
    filename: str,
    data: bytes,
    gost_class: str | None = None,
    mode: str | None = None,
    use_gigachat: bool = False,
    deadline_seconds: float | None = None,
    street_name: str | None = None,
) -> dict[str, Any]:
    global _BUSY
    from ml.check_photo import read_image_unicode
    from ml.lighting_core import analyze_lighting, check_frame_qc
    from ml.run_demo_audit import render_diagnostic_card

    cfg = get_cfg()
    app_settings = get_app_settings(conn)
    up = path_from_cfg("uploads_dir", "data/uploads")
    out_dir = path_from_cfg("checks_dir", "data/checks")
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    src = up / f"{stamp}_{_safe(filename)}"
    src.write_bytes(data)
    bgr, size = read_image_unicode(src, int(cfg["pipeline"]["work_width"]))
    if bgr is None:
        raise ValueError("Не удалось декодировать изображение")
    card = out_dir / f"{stamp}_card.jpg"

    effective_mode = normalize_mode(mode or app_settings.get("photo_mode", "detailed"))
    use_ai = effective_mode == "ai" and ai_available()
    _, display_street = _normalize_street(filename, street_name)
    resolved_gost = resolve_gost_class(conn, display_street, gost_class)
    effective_deadline = float(deadline_seconds) if deadline_seconds is not None else float(app_settings.get("photo_deadline_seconds", 10.0))

    result: dict[str, Any] = {
        "mode": "ai" if use_ai else "fast",
        "mode_label_ru": MODE_LABEL_RU["ai" if use_ai else "fast"],
        "gost_class": resolved_gost,
        "filename": filename,
        "street_name": display_street,
        "closed_contour": bool(cfg.get("security", {}).get("closed_contour", True)),
    }

    with _LOCK:
        _BUSY = True
        try:
            if use_ai:
                from ml.ai_pipeline import render_ai_diagnostic_card, run_full_ai_audit
                audit = run_full_ai_audit(bgr, size, cfg, gost_class=resolved_gost)
                res = audit.lighting
                render_ai_diagnostic_card(bgr, audit, display_street, filename, resolved_gost, card)
                result.update({
                    "regime": audit.final_regime, "regime_reason": audit.regime_reason,
                    "osd_time": audit.osd.iso_str, "mask_source": audit.mask.source,
                    "mask_coverage": audit.mask.coverage_share, "persons": audit.traffic.persons_count,
                    "vehicles": audit.traffic.vehicles_count, "qc_valid": audit.qc.is_valid, "qc_flags": audit.qc.fault_flags,
                    "clip_night_prob": round(float(audit.scene.night_prob), 3),
                })
            else:
                qc = check_frame_qc(bgr, size, cfg)
                res = analyze_lighting(bgr, qc, cfg, gost_class=resolved_gost)
                render_diagnostic_card(bgr, res, display_street, filename, resolved_gost, card)
                result.update({"regime": res.regime, "qc_valid": qc.is_valid, "qc_flags": qc.fault_flags})
        finally:
            _BUSY = False

    result.update({
        "verdict_code": res.verdict_code, "verdict_ru": res.verdict_ru, "explanation_ru": res.explanation_ru,
        "u0_img": round(res.u0_img, 3), "u0_norm": res.u0_norm, "dark_share": round(res.dark_share, 3),
        "lamp_blobs": res.lamp_blobs_count, "d_frame": round(res.d_frame, 3), "is_ir": res.is_ir,
        "far_black_share": round(res.far_black_share, 3), "noise_sigma": round(res.noise_sigma, 3),
        "card_url": f"/api/v1/checks/{card.name}",
    })

    # В закрытом контуре gigachat.available() == False, внешние вызовы гарантированно не выполняются
    result["gigachat"] = {"available": gigachat.available(), "used": False}
    gc_says_ok = False
    if use_gigachat and gigachat.available() and cfg["gigachat"].get("use_for_disputed_vision", False):
        try:
            fid = gigachat.upload_image(src)
            v = gigachat.chat_json(gigachat.PHOTO_SYSTEM, "Оцени освещение на этом фото.", attachments=[fid] if fid else None)
            result["gigachat"] = {"available": True, "used": True, "verdict": v}
            if isinstance(v, dict) and (v.get("status") == "ok" or v.get("lighting_status") == "ok" or v.get("is_false_alarm") is True):
                gc_says_ok = True
        except Exception as e:
            result["gigachat"] = {"available": True, "used": False, "error": e.__class__.__name__}

    cur = conn.execute(
        "INSERT INTO photo_checks (original_name, mode, gost_class, verdict_code, verdict_ru, result_json, card_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (filename, result["mode"], resolved_gost, res.verdict_code, res.verdict_ru, json.dumps(result, ensure_ascii=False, default=str), card.name),
    )
    conn.commit()
    result["id"] = cur.lastrowid

    # Обновляем отдельную таблицу photo_incidents (живой цикл ДО/ПОСЛЕ и ведомость фактов)
    if res.verdict_code == "camera_fault":
        result["incident_record"] = None
        result["incident_action_ru"] = (
            f"ЗАЯВКА НА ТО КАМЕРЫ (АПК «БГ»): «{display_street}» — {res.verdict_ru}. "
            f"Оценка освещения пропущена, подрядчик по свету не уведомляется."
        )
        return result

    is_lit = (res.verdict_code in OK_VERDICTS) or gc_says_ok
    inc_item, inc_action = _update_photo_incident(
        conn=conn,
        filename=filename,
        street_name=street_name,
        gost_class=resolved_gost,
        deadline_seconds=effective_deadline,
        is_lit=is_lit,
        verdict_ru=res.verdict_ru,
        card_name=card.name,
        lamp_blobs=res.lamp_blobs_count,
        cfg=cfg,
    )
    result["incident_record"] = inc_item
    result["incident_action_ru"] = inc_action
    return result


def warmup() -> None:
    """Фоновая загрузка 4 нейросетей при старте сервера, чтобы первая проверка на защите шла ~1–2 с, а не ~45 с."""
    if not ai_available():
        return
    try:
        import numpy as np
        from ml.ai_pipeline import run_full_ai_audit
        rng = np.random.default_rng(0)
        img = (rng.random((540, 960, 3)) * 40).astype("uint8")
        with _LOCK:
            run_full_ai_audit(img, 200_000, get_cfg(), gost_class="P4")
    except Exception as e:  # прогрев не должен ронять сервер
        print(f"[warmup] пропущен: {e.__class__.__name__}: {e}")
