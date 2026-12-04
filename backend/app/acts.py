"""Ежемесячный претензионный отчёт для МКУ «КСЗ» (DOCX + XLSX).

Не логи, а юридически значимые поля по каждому инциденту на контроле: камера, адрес, тип, дата начала
(уведомления подрядчика), предельный срок по ТЗ, дата устранения, дни просрочки, статус, суммы.
В акт попадают ТОЛЬКО муниципальные зоны (jurisdiction = 'municipal').
"""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import sqlite3
from typing import Any

from docx import Document
from docx.enum.section import WD_ORIENT
from docx.enum.text import WD_ALIGN_PARAGRAPH
from docx.shared import Cm, Pt, RGBColor
from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from .db import PROJECT_ROOT, get_cfg, path_from_cfg
from . import lifecycle, tz as tzmod

STATUS_RU = {
    "unconfirmed": "Не подтверждено (повторная выборка)",
    "notified": "В работе (таймер идёт)",
    "claim": "Претензия (срок истёк)",
    "resolved_on_time": "Устранено в срок",
    "resolved_overdue": "Устранено с просрочкой",
}
TYPE_RU = {
    "lamp_outage": "Подозрение на отказ светильников",
    "line_outage": "Отказ линии",
    "daytime_burning": "Горение днём",
    "chronic_dark": "Хронически тёмная зона",
    "camera_fault": "Неисправность камеры",
}


def _fmt_dt(s: str | None) -> str:
    if not s:
        return "—"
    return dt.datetime.strptime(s[:19], "%Y-%m-%dT%H:%M:%S").strftime("%d.%m.%Y %H:%M")


def _rub(v: float) -> str:
    return f"{v:,.2f}".replace(",", " ").replace(".", ",") + " ₽"


def _collect(conn: sqlite3.Connection, req: dict[str, Any]) -> dict[str, Any]:
    rows = [r for r in lifecycle.lifecycle_rows(conn)]
    ids = req.get("incident_ids")
    if ids:
        rows = [r for r in rows if r["incident_id"] in set(ids)]
    jur = req.get("jurisdiction", "municipal")
    allowed = {r["id"] for r in conn.execute("SELECT id FROM incidents WHERE jurisdiction = ?", (jur,))}
    rows = [r for r in rows if r["incident_id"] in allowed and r["lifecycle_status"] != "unconfirmed"]
    # фильтр по периоду: инцидент был открыт хотя бы часть отчётного периода
    ps, pe = str(req["period_start"])[:10], str(req["period_end"])[:10]
    rows = [r for r in rows if r["notified_at"][:10] <= pe and (not r["resolved_at"] or r["resolved_at"][:10] >= ps)]
    dark = []
    if req.get("include_chronic_dark", True):
        dark = [dict(r) for r in conn.execute(
            """SELECT i.id, i.camera_key, c.camera_id, s.display_name AS site, i.risk_score, i.d_value, i.u0_value,
                      i.traffic_value, i.summary FROM incidents i LEFT JOIN cameras c ON c.camera_key = i.camera_key
               LEFT JOIN sites s ON s.site_code = i.site_code
               WHERE i.incident_type = 'chronic_dark' AND i.jurisdiction = ? AND i.status != 'dismissed'
               ORDER BY i.risk_score DESC""", (jur,))]
    stats = lifecycle.reaction_stats(conn)
    _, rules = tzmod.active_rules(conn)
    return {"rows": rows, "dark": dark, "stats": stats, "rules": rules}


def generate(conn: sqlite3.Connection, req: dict[str, Any]) -> dict[str, Any]:
    cfg = get_cfg()
    acts_dir = path_from_cfg("acts_dir", "data/acts")
    data = _collect(conn, req)
    rows, stats, rules = data["rows"], data["stats"], data["rules"]
    n = conn.execute("SELECT COUNT(*) FROM acts").fetchone()[0] + 1
    act_number = f"СК-{dt.date.today():%Y%m}-{n:03d}"
    total_u = round(sum(r["underpayment_rub"] for r in rows), 2)
    total_p = round(sum(r["penalty_rub"] for r in rows), 2)
    pp1042 = round(float(cfg["economics"]["pp1042_monthly_stage_rub"]) * float(cfg["economics"]["pp1042_monthly_stage_rate"]), 2)
    tz_profile, _ = tzmod.active_rules(conn)
    tz_src = "загруженное ТЗ контракта" if tz_profile else "ориентиры по умолчанию (ТЗ контракта ещё не загружено)"

    docx_path = acts_dir / f"{act_number}.docx"
    xlsx_path = acts_dir / f"{act_number}.xlsx"
    _write_docx(docx_path, act_number, req, data, total_u, total_p, pp1042, tz_src)
    _write_xlsx(xlsx_path, act_number, req, data, total_u, total_p)

    cur = conn.execute(
        """INSERT INTO acts (act_number, period_start, period_end, jurisdiction, incidents_count, total_underpayment_rub,
           total_penalty_rub, total_energy_loss_rub, pp1042_potential_rub, docx_path, xlsx_path, params_snapshot_json, notes)
           VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?, ?, ?, ?, ?)""",
        (act_number, req["period_start"], req["period_end"], req.get("jurisdiction", "municipal"), len(rows), total_u, total_p,
         pp1042, str(docx_path.relative_to(PROJECT_ROOT)), str(xlsx_path.relative_to(PROJECT_ROOT)),
         json.dumps({"rules": rules, "stats": stats}, ensure_ascii=False), req.get("notes")),
    )
    act_id = cur.lastrowid
    for r in rows:
        conn.execute("INSERT OR IGNORE INTO act_incidents (act_id, incident_id) VALUES (?, ?)", (act_id, r["incident_id"]))
    conn.commit()
    return get_act(conn, act_id)


def get_act(conn: sqlite3.Connection, act_id: int) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM acts WHERE id = ?", (act_id,)).fetchone()
    if not r:
        raise KeyError(act_id)
    return {
        "id": r["id"], "act_number": r["act_number"], "period_start": r["period_start"], "period_end": r["period_end"],
        "jurisdiction": r["jurisdiction"], "incidents_count": r["incidents_count"],
        "total_underpayment_rub": r["total_underpayment_rub"], "total_penalty_rub": r["total_penalty_rub"],
        "total_energy_loss_rub": r["total_energy_loss_rub"], "pp1042_potential_rub": r["pp1042_potential_rub"],
        "docx_url": f"/api/v1/acts/{r['id']}/download?format=docx", "xlsx_url": f"/api/v1/acts/{r['id']}/download?format=xlsx",
        "notes": r["notes"], "created_at": r["created_at"],
    }


def act_file(conn: sqlite3.Connection, act_id: int, fmt: str) -> pathlib.Path:
    r = conn.execute("SELECT docx_path, xlsx_path FROM acts WHERE id = ?", (act_id,)).fetchone()
    if not r:
        raise KeyError(act_id)
    return PROJECT_ROOT / (r["docx_path"] if fmt == "docx" else r["xlsx_path"])


# ---------- DOCX ----------

def _cell(cell, text: str, bold: bool = False, size: int = 8) -> None:
    cell.text = ""
    run = cell.paragraphs[0].add_run(text)
    run.bold = bold
    run.font.size = Pt(size)


def _write_docx(path: pathlib.Path, act_number: str, req: dict[str, Any], data: dict[str, Any],
                total_u: float, total_p: float, pp1042: float, tz_src: str) -> None:
    rows, stats, rules = data["rows"], data["stats"], data["rules"]
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(1.5))
    st = doc.styles["Normal"]
    st.font.name = "Arial"
    st.font.size = Pt(10)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("МКУ «Калининградская служба заказчика»\n")
    r.bold = True
    r.font.size = Pt(12)
    p.add_run("Ежемесячный претензионный отчёт по контракту на содержание сетей наружного освещения").font.size = Pt(11)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(f"№ {act_number} · период {req['period_start']} — {req['period_end']} · сформирован системой «Светоконтроль»")
    r.font.size = Pt(9)

    warn = doc.add_paragraph()
    wr = warn.add_run(
        "Пилотный отчёт по архиву АПК «Безопасный город» (разовый снимок камер). Факт неисправности определён по кадру "
        "(«подозрение на отказ»), ход устранения и перепроверки в пилоте МОДЕЛИРУЮТСЯ демо-часами. В боевом режиме каждая "
        "строка подтверждается кадрами камеры «до/после» с отметкой времени. Перед выставлением претензии — проверка комиссией заказчика."
    )
    wr.italic = True
    wr.font.size = Pt(8)
    wr.font.color.rgb = RGBColor(0x99, 0x33, 0x00)

    doc.add_heading("1. Сводка", level=2)
    summary = [
        ("Инцидентов на контроле (подтверждены серией кадров)", str(stats["incidents_on_control"])),
        ("Исключено кадров-засветов (фары, вспышки)", str(stats["glare_frames_excluded"])),
        ("Повторная проверка", f"через {stats['recheck_hours']:.0f} ч (вечером, при включённом освещении)"),
        ("Устранено в срок / с просрочкой", f"{stats['resolved_on_time']} / {stats['resolved_overdue']}"),
        ("Активных претензий", str(stats["active_claims"])),
        ("Среднее время устранения (MTTR)", f"{stats['mttr_hours']} ч" if stats["mttr_hours"] is not None else "—"),
        ("Доля горящих в зоне камер / норматив ТЗ", f"{stats['burning_share_observed']*100:.1f}% / {stats['burning_norm']*100:.0f}%"),
        ("Уведомлений подрядчику (1 на инцидент) / подавлено дублей", f"{stats['notifications_sent'].get('notify', 0)} / {stats['duplicates_suppressed']}"),
        ("Удержание (ст. 94 44-ФЗ, оплата по факту)", _rub(total_u)),
        ("Пени (ч. 7 ст. 34 44-ФЗ, 1/300 ключевой ставки)", _rub(total_p)),
        ("Справочно: штраф ПП РФ № 1042 при системном нарушении (этап)", _rub(pp1042)),
        ("Источник сроков", tz_src),
    ]
    t = doc.add_table(rows=0, cols=2)
    t.style = "Light Grid Accent 1"
    for k, v in summary:
        c = t.add_row().cells
        _cell(c[0], k, True, 9)
        _cell(c[1], v, False, 9)

    doc.add_heading("2. Нарушения сроков и ход устранения", level=2)
    head = ["№", "Камера", "Адрес / площадка", "Тип", "Категория ТЗ (срок)", "Начало (уведомление)",
            "Предельный срок", "Устранено", "Просрочка, дн.", "Статус", "Удержание", "Пени"]
    t = doc.add_table(rows=1, cols=len(head))
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(head):
        _cell(t.rows[0].cells[i], h, True, 7)
    for i, r in enumerate(rows, 1):
        c = t.add_row().cells
        vals = [str(i), r.get("camera_id") or r["camera_key"], r.get("site_display_name") or r["site_code"],
                TYPE_RU.get(r["incident_type"], r["incident_type"]), f"{r['tz_category']} ({r['deadline_hours']:.0f} ч)",
                _fmt_dt(r["notified_at"]), _fmt_dt(r["deadline_at"]), _fmt_dt(r["resolved_at"]),
                str(r["overdue_days"]), STATUS_RU.get(r["lifecycle_status"], r["lifecycle_status"]),
                _rub(r["underpayment_rub"]), _rub(r["penalty_rub"])]
        for j, v in enumerate(vals):
            _cell(c[j], v, False, 7)
    c = t.add_row().cells
    _cell(c[0], "Итого", True, 8)
    _cell(c[10], _rub(total_u), True, 8)
    _cell(c[11], _rub(total_p), True, 8)

    claims = [r for r in rows if r["lifecycle_status"] in ("claim", "resolved_overdue") and r.get("evidence_after_path")]
    if claims:
        doc.add_heading("3. Фотофиксация по претензиям", level=2)
        ev_dir = path_from_cfg("evidence_dir", "data/evidence")
        for r in claims[:12]:
            f = ev_dir / r["evidence_after_path"]
            if not f.is_file():
                continue
            doc.add_paragraph(f"{r.get('camera_id') or r['camera_key']} · {r.get('site_display_name')} · "
                              f"{STATUS_RU.get(r['lifecycle_status'])} · просрочка {r['overdue_days']} дн.").runs[0].font.size = Pt(9)
            doc.add_picture(str(f), width=Cm(16))

    if data["dark"]:
        doc.add_heading("4. Приложение: хронически тёмные зоны (не претензия подрядчику, а план доосвещения — Карман 3)", level=2)
        t = doc.add_table(rows=1, cols=5)
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(["Ранг", "Камера", "Площадка", "Индекс риска R", "Вывод ИИ"]):
            _cell(t.rows[0].cells[i], h, True, 8)
        for i, r in enumerate(data["dark"][:40], 1):
            c = t.add_row().cells
            for j, v in enumerate([str(i), r.get("camera_id") or r["camera_key"], r.get("site") or "", f"{r['risk_score']:.1f}", r["summary"][:120]]):
                _cell(c[j], v, False, 7)

    doc.add_heading("Правовые основания", level=2)
    for line in [
        "Ст. 94 Федерального закона № 44-ФЗ — приёмка и оплата фактически оказанных услуг (удержание за неоказанные светоточко-сутки).",
        f"Ч. 7 ст. 34 Федерального закона № 44-ФЗ — пеня 1/{rules.get('penalty_divisor', 300):.0f} ключевой ставки ЦБ РФ ({rules.get('key_rate', 0.16)*100:.2f}%) за каждый день просрочки.",
        f"Постановление Правительства РФ № 1042 — штраф за ненадлежащее исполнение (п. 3: 0,4% для цены контракта 500 млн – 1 млрд ₽; для этапа 3–50 млн ₽ — 5%). Применяется решением заказчика, в итог не включён.",
        "Окончательные суммы определяются заказчиком по условиям контракта и ТЗ; расчёт системы — информационный.",
    ]:
        doc.add_paragraph(line, style="List Bullet").runs[0].font.size = Pt(8)
    doc.add_paragraph("\nОтветственный специалист МКУ «КСЗ»: ____________________ / ____________ /     «___» ____________ 20__ г.")
    doc.save(path)


# ---------- XLSX ----------

def _write_xlsx(path: pathlib.Path, act_number: str, req: dict[str, Any], data: dict[str, Any], total_u: float, total_p: float) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Претензии"
    hdr_fill = PatternFill("solid", fgColor="1F3864")
    ws.append([f"Ежемесячный претензионный отчёт № {act_number} · {req['period_start']} — {req['period_end']} · МКУ «КСЗ»"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(["Пилот: факт по кадру архива, ход устранения моделируется. Только муниципальные зоны."])
    ws["A2"].font = Font(italic=True, color="993300")
    head = ["№", "ID инцидента", "Камера", "Адрес / площадка", "Тип", "Категория ТЗ", "Срок по ТЗ, ч",
            "Начало (уведомление)", "Предельный срок", "Устранено", "Время реакции, ч", "Просрочка, дн.",
            "Статус", "Перепроверок", "Удержание, ₽", "Пени, ₽", "Скриншот"]
    ws.append(head)
    for c in ws[3]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hdr_fill
        c.alignment = Alignment(wrap_text=True, vertical="center")
    for i, r in enumerate(data["rows"], 1):
        ws.append([i, r["incident_id"], r.get("camera_id") or r["camera_key"], r.get("site_display_name"),
                   TYPE_RU.get(r["incident_type"], r["incident_type"]), r["tz_category"], r["deadline_hours"],
                   _fmt_dt(r["notified_at"]), _fmt_dt(r["deadline_at"]), _fmt_dt(r["resolved_at"]), r["reaction_hours"],
                   r["overdue_days"], STATUS_RU.get(r["lifecycle_status"]), r["rechecks_count"],
                   round(r["underpayment_rub"], 2), round(r["penalty_rub"], 2), r.get("evidence_after_path") or ""])
    ws.append([])
    ws.append(["Итого", "", "", "", "", "", "", "", "", "", "", "", "", "", total_u, total_p])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    widths = [5, 10, 18, 30, 26, 34, 10, 17, 17, 17, 10, 10, 24, 10, 13, 11, 34]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A4"

    s = wb.create_sheet("Статистика реакции")
    for k, v in data["stats"].items():
        s.append([k, json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v])
    s.column_dimensions["A"].width = 32
    s.column_dimensions["B"].width = 40

    d = wb.create_sheet("Тёмные зоны (Карман 3)")
    d.append(["Ранг", "Камера", "Площадка", "Риск R", "D", "U0", "Трафик T", "Вывод"])
    for c in d[1]:
        c.font = Font(bold=True)
    for i, r in enumerate(data["dark"], 1):
        d.append([i, r.get("camera_id") or r["camera_key"], r.get("site"), r["risk_score"], r["d_value"], r["u0_value"], r["traffic_value"], r["summary"]])
    for col, w in zip("ABCDEFGH", [6, 20, 34, 9, 8, 8, 9, 80]):
        d.column_dimensions[col].width = w

    t = wb.create_sheet("Правила ТЗ")
    for k, v in data["rules"].items():
        t.append([k, json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v])
    t.column_dimensions["A"].width = 24
    t.column_dimensions["B"].width = 100
    wb.save(path)
