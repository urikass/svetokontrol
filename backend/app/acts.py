"""Ежемесячный отчёт о фактах исполнения работ для МКУ «КСЗ» (DOCX + XLSX).

Фиксирует доказательную базу по каждому инциденту: камера, адрес, тип, время фиксации
(уведомления подрядчика), предельный срок по ТЗ, время устранения, просрочка в часах и сутках, статус работ.
Программа НЕ начисляет удержания и пени автоматически — возможная экономия приводится строго справочно
для рассмотрения комиссией заказчика. В отчёт попадают ТОЛЬКО муниципальные зоны (jurisdiction = 'municipal').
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
    "notified": "В работе (срок идёт)",
    "claim": "Просрочено (на комиссию)",
    "resolved_on_time": "Выполнено в срок",
    "resolved_overdue": "Выполнено с просрочкой",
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


def _overdue_hours(r: dict[str, Any], sim_now: str | None) -> float:
    """Точная просрочка в часах: по дате устранения или по текущему времени проверки."""
    dl_s = r.get("deadline_at")
    if not dl_s:
        return round(float(r.get("overdue_days") or 0) * 24.0, 1)
    dl = dt.datetime.strptime(dl_s[:19], "%Y-%m-%dT%H:%M:%S")
    end_s = r.get("resolved_at") or sim_now
    if not end_s:
        return round(float(r.get("overdue_days") or 0) * 24.0, 1)
    end = dt.datetime.strptime(end_s[:19], "%Y-%m-%dT%H:%M:%S")
    diff_h = max(0.0, (end - dl).total_seconds() / 3600.0)
    if diff_h == 0.0 and (r.get("overdue_days") or 0) > 0:
        return round(float(r["overdue_days"]) * 24.0, 1)
    return round(diff_h, 1)


def _fmt_overdue(hours: float, days: int) -> str:
    if hours <= 0 and days <= 0:
        return "0 ч (в срок)"
    return f"{hours:.1f} ч ({days} сут.)".replace(".", ",")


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
    from . import maintenance as maint_mod
    cam_faults = maint_mod.list_camera_faults(conn)
    stats = lifecycle.reaction_stats(conn)
    _, rules = tzmod.active_rules(conn)
    return {"rows": rows, "dark": dark, "cam_faults": cam_faults, "stats": stats, "rules": rules}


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
    potential_savings = round(float(r["total_underpayment_rub"] or 0.0) + float(r["total_penalty_rub"] or 0.0), 2)
    return {
        "id": r["id"], "act_number": r["act_number"], "period_start": r["period_start"], "period_end": r["period_end"],
        "jurisdiction": r["jurisdiction"], "incidents_count": r["incidents_count"],
        "total_underpayment_rub": r["total_underpayment_rub"], "total_penalty_rub": r["total_penalty_rub"],
        "potential_savings_ref_rub": potential_savings,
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
    p.add_run("Ежемесячный отчёт о фактах исполнения работ по содержанию наружного освещения").font.size = Pt(11)
    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run(f"№ {act_number} · период {req['period_start']} — {req['period_end']} · сформирован системой «Светоконтроль» (закрытый контур)")
    r.font.size = Pt(9)

    warn = doc.add_paragraph()
    wr = warn.add_run(
        "Отчёт содержит фактические данные о выявленных нарушениях освещения и сроках их устранения для передачи на рассмотрение "
        "комиссии заказчика. Программа НЕ начисляет удержания, штрафы и пени автоматически — решение о финансовых санкциях "
        "выносится отдельным документом с учётом процедур, актов приёмки и возможных форс-мажорных обстоятельств. "
        "В пилотном режиме ход устранения моделируется демо-часами по архиву АПК «Безопасный город»."
    )
    wr.italic = True
    wr.font.size = Pt(8)
    wr.font.color.rgb = RGBColor(0x99, 0x33, 0x00)

    sim_now = stats.get("sim_now")
    total_ov_hours = round(sum(_overdue_hours(r, sim_now) for r in rows), 1)
    total_ov_days = sum(int(r.get("overdue_days") or 0) for r in rows)
    potential_savings = round(total_u + total_p, 2)

    doc.add_heading("1. Сводка по исполнению работ", level=2)
    summary = [
        ("Инцидентов на контроле (подтверждены серией кадров)", str(stats["incidents_on_control"])),
        ("Исключено кадров-засветов (фары, вспышки)", str(stats["glare_frames_excluded"])),
        ("Интервал повторной проверки", f"через {stats['recheck_hours']:.0f} ч (в вечернее время при включённом освещении)"),
        ("Выполнено в срок / выполнено с просрочкой", f"{stats['resolved_on_time']} / {stats['resolved_overdue']}"),
        ("Не устранено в установленный срок (на комиссию)", str(stats["active_claims"])),
        ("В работе (срок по ТЗ ещё не истёк)", str(stats["active"])),
        ("Суммарная зафиксированная просрочка", _fmt_overdue(total_ov_hours, total_ov_days)),
        ("Среднее время устранения (MTTR)", f"{stats['mttr_hours']} ч" if stats["mttr_hours"] is not None else "—"),
        ("Доля горящих в зоне камер / норматив ТЗ", f"{stats['burning_share_observed']*100:.1f}% / {stats['burning_norm']*100:.0f}%"),
        ("Уведомлений подрядчику (1 на инцидент) / подавлено дублей", f"{stats['notifications_sent'].get('notify', 0)} / {stats['duplicates_suppressed']}"),
        ("Источник контрольных сроков", tz_src),
        ("Справочно: возможная экономия при рассмотрении комиссией", f"до {_rub(potential_savings)} (не является начислением удержания/пени)"),
    ]
    t = doc.add_table(rows=0, cols=2)
    t.style = "Light Grid Accent 1"
    for k, v in summary:
        c = t.add_row().cells
        _cell(c[0], k, True, 9)
        _cell(c[1], v, False, 9)

    doc.add_heading("2. Факты нарушений сроков и ход устранения работ", level=2)
    head = ["№", "Камера", "Адрес / площадка", "Тип события", "Срок по ТЗ", "Фиксация (уведомление)",
            "Предельный срок", "Устранено", "Просрочка, ч (сут.)", "Статус работ"]
    t = doc.add_table(rows=1, cols=len(head))
    t.style = "Light Grid Accent 1"
    for i, h in enumerate(head):
        _cell(t.rows[0].cells[i], h, True, 7)
    for i, r in enumerate(rows, 1):
        ov_h = _overdue_hours(r, sim_now)
        c = t.add_row().cells
        vals = [str(i), r.get("camera_id") or r["camera_key"], r.get("site_display_name") or r["site_code"],
                TYPE_RU.get(r["incident_type"], r["incident_type"]), f"{r['deadline_hours']:.0f} ч",
                _fmt_dt(r["notified_at"]), _fmt_dt(r["deadline_at"]), _fmt_dt(r["resolved_at"]),
                _fmt_overdue(ov_h, int(r.get("overdue_days") or 0)),
                STATUS_RU.get(r["lifecycle_status"], r["lifecycle_status"])]
        for j, v in enumerate(vals):
            _cell(c[j], v, False, 7)
    c = t.add_row().cells
    _cell(c[0], "Итого", True, 8)
    _cell(c[1], f"Объектов: {len(rows)}", True, 8)
    _cell(c[8], _fmt_overdue(total_ov_hours, total_ov_days), True, 8)
    _cell(c[9], f"В срок: {stats['resolved_on_time']} · Проср.: {stats['resolved_overdue'] + stats['active_claims']}", True, 7)

    ref_p = doc.add_paragraph()
    ref_r = ref_p.add_run(
        f"Справочно (для оценки экономического эффекта комиссией): при подтверждении указанных фактов просрочки "
        f"ориентировочная возможная экономия бюджета по контракту может составить до {_rub(potential_savings)} "
        f"(в т.ч. без учёта возможных штрафов по ПП РФ № 1042 — до {_rub(pp1042)} при системном нарушении). "
        f"Данная оценка носит исключительно информационный характер и не является платёжным или претензионным требованием."
    )
    ref_r.italic = True
    ref_r.font.size = Pt(8)

    claims = [r for r in rows if r["lifecycle_status"] in ("claim", "resolved_overdue") and r.get("evidence_after_path")]
    if claims:
        doc.add_heading("3. Фотофиксация по просроченным работам", level=2)
        ev_dir = path_from_cfg("evidence_dir", "data/evidence")
        for r in claims[:12]:
            f = ev_dir / r["evidence_after_path"]
            if not f.is_file():
                continue
            ov_h = _overdue_hours(r, sim_now)
            doc.add_paragraph(f"{r.get('camera_id') or r['camera_key']} · {r.get('site_display_name')} · "
                              f"{STATUS_RU.get(r['lifecycle_status'])} · просрочка {_fmt_overdue(ov_h, int(r.get('overdue_days') or 0))}").runs[0].font.size = Pt(9)
            doc.add_picture(str(f), width=Cm(16))

    if data["dark"]:
        doc.add_heading("4. Приложение: хронически тёмные зоны (не нарушение подрядчика, а план доосвещения)", level=2)
        t = doc.add_table(rows=1, cols=5)
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(["Ранг", "Камера", "Площадка", "Индекс риска R", "Вывод ИИ"]):
            _cell(t.rows[0].cells[i], h, True, 8)
        for i, r in enumerate(data["dark"][:40], 1):
            c = t.add_row().cells
            for j, v in enumerate([str(i), r.get("camera_id") or r["camera_key"], r.get("site") or "", f"{r['risk_score']:.1f}", r["summary"][:120]]):
                _cell(c[j], v, False, 7)

    if data.get("cam_faults"):
        doc.add_heading("5. Приложение: камеры, исключённые из контроля света (заявка на ТО в АПК «Безопасный город»)", level=2)
        t = doc.add_table(rows=1, cols=4)
        t.style = "Light Grid Accent 1"
        for i, h in enumerate(["№", "Камера", "Площадка", "Выявленный дефект / рекомендация ТО"]):
            _cell(t.rows[0].cells[i], h, True, 8)
        for i, cf in enumerate(data["cam_faults"], 1):
            c = t.add_row().cells
            for j, v in enumerate([str(i), cf["camera_id"], cf["site_display_name"], f"{cf['fault_ru']} ({cf['recommended_action_ru']})"]):
                _cell(c[j], v, False, 7)

    doc.add_heading("Нормативная база алгоритма и порядок рассмотрения", level=2)
    for line in [
        "ГОСТ Р 55706-2023 и СП 52.13330 (табл. 7.21) — нормативы равномерности наружного освещения проезжей части и тротуаров (U0).",
        "ГОСТ Р 50597-2017 (табл. 6.8) и техническое задание контракта — нормативные сроки устранения неисправностей и доля действующих светильников.",
        "Настоящий отчёт фиксирует исключительно факты работы освещения и длительность просрочек. Решение о применении удержаний/санкций (ст. 94, ч. 7 ст. 34 44-ФЗ, ПП РФ № 1042) принимается комиссией заказчика отдельным документом.",
    ]:
        doc.add_paragraph(line, style="List Bullet").runs[0].font.size = Pt(8)
    doc.add_paragraph("\nОтветственный специалист МКУ «КСЗ»: ____________________ / ____________ /     «___» ____________ 20__ г.")
    doc.save(path)


# ---------- XLSX ----------

def _write_xlsx(path: pathlib.Path, act_number: str, req: dict[str, Any], data: dict[str, Any], total_u: float, total_p: float) -> None:
    wb = Workbook()
    ws = wb.active
    ws.title = "Факты работ"
    hdr_fill = PatternFill("solid", fgColor="1F3864")
    ref_fill = PatternFill("solid", fgColor="F3F4F6")
    ws.append([f"Отчёт о фактах исполнения работ № {act_number} · {req['period_start']} — {req['period_end']} · МКУ «КСЗ»"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append(["Программа фиксирует факты нарушений и часы просрочки. Удержания и пени не начисляются — решение принимает комиссия отдельным документом."])
    ws["A2"].font = Font(italic=True, color="993300")
    head = ["№", "ID инцидента", "Камера", "Адрес / площадка", "Тип события", "Категория ТЗ", "Срок по ТЗ, ч",
            "Фиксация (уведомление)", "Предельный срок", "Устранено", "Время реакции, ч", "Просрочка, ч",
            "Просрочка, дн.", "Статус работ", "Перепроверок", "Скриншот"]
    ws.append(head)
    for c in ws[3]:
        c.font = Font(bold=True, color="FFFFFF")
        c.fill = hdr_fill
        c.alignment = Alignment(wrap_text=True, vertical="center")
    sim_now = data["stats"].get("sim_now")
    total_ov_hours = 0.0
    total_ov_days = 0
    for i, r in enumerate(data["rows"], 1):
        ov_h = _overdue_hours(r, sim_now)
        ov_d = int(r.get("overdue_days") or 0)
        total_ov_hours += ov_h
        total_ov_days += ov_d
        ws.append([i, r["incident_id"], r.get("camera_id") or r["camera_key"], r.get("site_display_name"),
                   TYPE_RU.get(r["incident_type"], r["incident_type"]), r["tz_category"], r["deadline_hours"],
                   _fmt_dt(r["notified_at"]), _fmt_dt(r["deadline_at"]), _fmt_dt(r["resolved_at"]), r["reaction_hours"],
                   round(ov_h, 1), ov_d, STATUS_RU.get(r["lifecycle_status"]), r["rechecks_count"],
                   r.get("evidence_after_path") or ""])
    ws.append([])
    ws.append(["Итого по работам", f"Объектов: {len(data['rows'])}", "", "", "", "", "", "", "", "", "",
               round(total_ov_hours, 1), total_ov_days,
               f"В срок: {data['stats']['resolved_on_time']} | Проср.: {data['stats']['resolved_overdue'] + data['stats']['active_claims']}"])
    ws.cell(ws.max_row, 1).font = Font(bold=True)
    ws.cell(ws.max_row, 12).font = Font(bold=True)
    ws.cell(ws.max_row, 13).font = Font(bold=True)

    potential_savings = round(total_u + total_p, 2)
    ws.append([])
    ws.append([
        "Справочно:",
        "Возможная экономия при подтверждении просрочек комиссией (не является начислением удержания/пени)",
        "", "", "", "", "", "", "", "", "", "", "",
        f"до {_rub(potential_savings)}",
    ])
    for c in ws[ws.max_row]:
        c.fill = ref_fill
        c.font = Font(italic=True, color="374151")

    widths = [5, 12, 18, 30, 26, 34, 12, 18, 18, 18, 14, 13, 13, 28, 12, 34]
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

    if data.get("cam_faults"):
        cm = wb.create_sheet("ТО камер (АПК БГ)")
        cm.append(["№", "Камера", "Площадка", "Дефект объектива", "Рекомендуемые работы ТО"])
        for c in cm[1]:
            c.font = Font(bold=True)
        for i, cf in enumerate(data["cam_faults"], 1):
            cm.append([i, cf["camera_id"], cf["site_display_name"], cf["fault_ru"], cf["recommended_action_ru"]])
        for col, w in zip("ABCDE", [6, 22, 28, 42, 48]):
            cm.column_dimensions[col].width = w

    t = wb.create_sheet("Правила ТЗ")
    for k, v in data["rules"].items():
        t.append([k, json.dumps(v, ensure_ascii=False) if isinstance(v, (dict, list)) else v])
    t.column_dimensions["A"].width = 24
    t.column_dimensions["B"].width = 100
    wb.save(path)
