"""Реестр и ведомость технического обслуживания камер для службы эксплуатации АПК «Безопасный город».

Камеры с паутиной в ИК-подсветке, запотевшим/грязным куполом или перекрытием ветками исключаются
из оценки наружного освещения (подрядчик по свету за них НЕ отвечает) и автоматически направляются
в отдельную ведомость ТО камер (DOCX с фото + XLSX).
"""

from __future__ import annotations

import datetime as dt
import io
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

from .db import get_cfg, path_from_cfg

RECOMMENDED_ACTION_RU: dict[str, str] = {
    "cobweb_ir": "Очистить купол/объектив от паутины и посторонних предметов (ИК-засвет)",
    "fog_dirty_lens": "Протереть защитный купол, проверить герметичность и фокусировку камеры",
    "branches_blocking_lens": "Опилить ветки в зоне обзора камеры или скорректировать ракурс",
    "ir_foreground_glare_blur": "Убрать ближнюю помеху перед ИК-подсветкой и очистить объектив",
}


def list_camera_faults(conn: sqlite3.Connection) -> list[dict[str, Any]]:
    names = {r["site_code"]: r["display_name"] for r in conn.execute("SELECT site_code, display_name FROM sites")}
    ev_dir = path_from_cfg("evidence_dir", "data/evidence")
    rows = conn.execute(
        """SELECT i.id, i.camera_key, c.camera_id, i.site_code, i.status, i.severity, i.summary,
                  i.details_json, i.after_frame_id, i.evidence_after_path, i.created_at,
                  c.preview_night_frame_id, c.night_ir_share
           FROM incidents i
           LEFT JOIN cameras c ON c.camera_key = i.camera_key
           WHERE i.incident_type = 'camera_fault' AND i.status != 'dismissed'
           ORDER BY i.site_code, c.camera_id"""
    ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        details = json.loads(r["details_json"] or "{}")
        fault_code = str(details.get("fault_code") or "fog_dirty_lens")
        fid = r["after_frame_id"] or r["preview_night_frame_id"]
        ev = r["evidence_after_path"]
        ev_url = f"/api/v1/evidence/{ev}" if (ev and (ev_dir / ev).is_file()) else None
        out.append({
            "id": r["id"],
            "camera_key": r["camera_key"],
            "camera_id": r["camera_id"] or r["camera_key"],
            "site_code": r["site_code"],
            "site_display_name": names.get(r["site_code"], r["site_code"]),
            "status": r["status"],
            "severity": r["severity"],
            "fault_code": fault_code,
            "fault_ru": r["summary"],
            "recommended_action_ru": RECOMMENDED_ACTION_RU.get(fault_code, "Провести осмотр и очистку объектива камеры"),
            "is_ir": bool((r["night_ir_share"] or 0) >= 0.5),
            "metrics": details,
            "frame_id": fid,
            "image_url": f"/api/v1/frames/{fid}/image?width=720" if fid else ev_url,
            "evidence_url": ev_url,
            "created_at": r["created_at"],
        })
    return out


def export_maintenance_xlsx(conn: sqlite3.Connection) -> bytes:
    items = list_camera_faults(conn)
    wb = Workbook()
    ws = wb.active
    ws.title = "ТО камер (АПК БГ)"
    hdr_fill = PatternFill("solid", fgColor="1E3A5F")
    hdr_font = Font(bold=True, color="FFFFFF", size=10)

    ws.append(["Ведомость технического обслуживания камер АПК «Безопасный город» (закрытый контур «Светоконтроль»)"])
    ws["A1"].font = Font(bold=True, size=12)
    ws.append([
        f"Сформировано: {dt.datetime.now():%d.%m.%Y %H:%M} | Выявлено камер, требующих ТО: {len(items)} | "
        "Указанные камеры исключены из оценки освещения до устранения перекрытия/загрязнения."
    ])
    ws["A2"].font = Font(italic=True, color="4B5563")
    ws.append([])

    headers = ["№", "Камера", "Площадка / адрес", "Режим", "Выявленный дефект", "Рекомендуемые работы ТО", "Резкость (Laplacian)", "Уверенность ИИ"]
    ws.append(headers)
    for c in ws[4]:
        c.fill = hdr_fill
        c.font = hdr_font
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)

    for idx, it in enumerate(items, 1):
        m = it.get("metrics") or {}
        conf = round((1.0 - float(m.get("lens_ok_prob", 0.0))) * 100.0, 1) if "lens_ok_prob" in m else "—"
        ws.append([
            idx,
            it["camera_id"],
            it["site_display_name"],
            "ИК-ночь" if it["is_ir"] else "Цветная ночь",
            it["fault_ru"],
            it["recommended_action_ru"],
            m.get("laplacian_var", "—"),
            f"{conf}%" if isinstance(conf, float) else conf,
        ])

    widths = [5, 22, 28, 14, 42, 46, 18, 15]
    for i, w in enumerate(widths, 1):
        ws.column_dimensions[get_column_letter(i)].width = w
    ws.freeze_panes = "A5"

    buf = io.BytesIO()
    wb.save(buf)
    return buf.getvalue()


def _read_camera_jpg(conn: sqlite3.Connection, item: dict[str, Any]) -> bytes | None:
    ev_dir = path_from_cfg("evidence_dir", "data/evidence")
    if item.get("evidence_url"):
        name = item["evidence_url"].rsplit("/", 1)[-1]
        p = ev_dir / name
        if p.is_file():
            return p.read_bytes()
    fid = item.get("frame_id")
    if not fid:
        return None
    f = conn.execute("SELECT tar_offset, tar_size FROM frames WHERE id = ?", (fid,)).fetchone()
    if not f:
        return None
    tar_path = pathlib.Path(get_cfg()["paths"].get("tar_path", ""))
    if not tar_path.is_file():
        return None
    import cv2
    from ml.tario import TarFrameReader

    bgr, _ = TarFrameReader(tar_path).read_bgr(f["tar_offset"], f["tar_size"], work_width=720)
    if bgr is None:
        return None
    ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 82])
    return buf.tobytes() if ok else None


def export_maintenance_docx(conn: sqlite3.Connection) -> bytes:
    items = list_camera_faults(conn)
    doc = Document()
    sec = doc.sections[0]
    sec.orientation = WD_ORIENT.LANDSCAPE
    sec.page_width, sec.page_height = sec.page_height, sec.page_width
    for side in ("left_margin", "right_margin", "top_margin", "bottom_margin"):
        setattr(sec, side, Cm(1.5))
    doc.styles["Normal"].font.name = "Arial"
    doc.styles["Normal"].font.size = Pt(9.5)

    p = doc.add_paragraph()
    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    r = p.add_run("Служба эксплуатации камер АПК «Безопасный город»\n")
    r.bold = True
    r.font.size = Pt(12)
    p.add_run("Ведомость технического обслуживания камер видеонаблюдения (выявлено системой «Светоконтроль»)").font.size = Pt(11)

    note = doc.add_paragraph()
    nr = note.add_run(
        f"Дата формирования: {dt.datetime.now():%d.%m.%Y %H:%M} · Выявлено камер, требующих ТО: {len(items)}. "
        "Указанные камеры временно исключены из контроля наружного освещения (подрядчик по освещению не уведомляется), "
        "так как загрязнение/запотевание купола, паутина в ИК-подсветке или ветки перед объективом не позволяют оценить освещённость."
    )
    nr.italic = True
    nr.font.size = Pt(8.5)
    nr.font.color.rgb = RGBColor(0x4B, 0x55, 0x63)

    cols = ["№", "Камера", "Площадка / адрес", "Выявленный дефект", "Рекомендуемые работы ТО"]
    tbl = doc.add_table(rows=1, cols=len(cols))
    tbl.style = "Light Grid Accent 1"
    for i, title in enumerate(cols):
        cell = tbl.rows[0].cells[i]
        cell.text = title
        for run in cell.paragraphs[0].runs:
            run.bold = True
            run.font.size = Pt(8.5)

    for idx, it in enumerate(items, 1):
        row = tbl.add_row().cells
        for i, val in enumerate([str(idx), it["camera_id"], it["site_display_name"], it["fault_ru"], it["recommended_action_ru"]]):
            row[i].text = val
            for run in row[i].paragraphs[0].runs:
                run.font.size = Pt(8)

    if items:
        doc.add_heading("Фотофиксация дефектов камер (примеры)", level=2)
        for idx, it in enumerate(items[:15], 1):
            raw_jpg = _read_camera_jpg(conn, it)
            if not raw_jpg:
                continue
            pp = doc.add_paragraph(f"{idx}. {it['camera_id']} · {it['site_display_name']} — {it['fault_ru']}")
            pp.runs[0].bold = True
            pp.runs[0].font.size = Pt(8.5)
            doc.add_picture(io.BytesIO(raw_jpg), width=Cm(13))

    buf = io.BytesIO()
    doc.save(buf)
    return buf.getvalue()
