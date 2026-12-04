"""Быстрый аудит освещённости всех 562 камер напрямую из 126 ГБ .tar + генерация наглядных примеров.

Запуск:
  .venv\\Scripts\\python.exe -m ml.run_demo_audit
"""

from __future__ import annotations

import concurrent.futures
import json
import pathlib
import sqlite3
import time
from collections import Counter
from typing import Any

import cv2
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from .config import PROJECT_ROOT, load_config
from .ingest import run_ingest
from .lighting_core import (
    LightingResult,
    analyze_lighting,
    build_median_composite,
    check_frame_qc,
    compute_y_srgb,
    srgb_to_linear,
)
from .tario import TarFrameReader


def _load_font(size: int, bold: bool = False) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [r"C:\Windows\Fonts\arialbd.ttf", r"C:\Windows\Fonts\segoeuib.ttf",
         "/System/Library/Fonts/Supplemental/Arial Bold.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"]
        if bold
        else [r"C:\Windows\Fonts\arial.ttf", r"C:\Windows\Fonts\segoeui.ttf",
              "/System/Library/Fonts/Supplemental/Arial.ttf", "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    )
    for p in candidates:
        if pathlib.Path(p).exists():
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


def render_diagnostic_card(
    bgr: np.ndarray,
    res: LightingResult,
    cam_id: str,
    site_name: str,
    gost_class: str,
    out_path: pathlib.Path,
    polygon_norm: list[list[float]] | None = None,
) -> None:
    """Рисует наглядную карточку: слева кадр с ROI и опорами, справа тепловая карта света, снизу цифры и вердикт."""
    h, w = bgr.shape[:2]
    target_w = 640
    target_h = max(1, int(round(h * (target_w / float(w)))))
    left_bgr = cv2.resize(bgr, (target_w, target_h), interpolation=cv2.INTER_AREA)

    # 1. Рисуем полигон зоны контроля и обнаруженные фонари на левом кадре
    if polygon_norm is None:
        polygon_norm = [[0.03, 0.45], [0.97, 0.45], [0.97, 0.94], [0.03, 0.94]]
    pts = np.array([[int(x * target_w), int(y * target_h)] for x, y in polygon_norm], dtype=np.int32)
    cv2.polylines(left_bgr, [pts], isClosed=True, color=(80, 230, 120), thickness=2)

    for b in res.lamp_blobs:
        cx = int(b["x"] * target_w)
        cy = int(b["y"] * target_h)
        cv2.circle(left_bgr, (cx, cy), max(8, int(b["radius"] * target_w / w)), (0, 180, 255), 2)

    # 2. Правая панель — тепловая карта линейной яркости (наглядно показывает тёмные провалы!)
    y_srgb = compute_y_srgb(left_bgr)
    lin = srgb_to_linear(y_srgb)
    # Нормируем по P98 кадра, чтобы тёмные провалы и конус ИК читались глазами
    hi = max(float(np.percentile(lin, 98)), 0.05)
    norm_u8 = np.clip((lin / hi) * 255.0, 0, 255).astype(np.uint8)
    heat_bgr = cv2.applyColorMap(norm_u8, cv2.COLORMAP_INFERNO)
    # Затемняем верх вне ROI для акцента на тротуаре/дороге
    roi_mask = np.zeros((target_h, target_w), dtype=np.uint8)
    cv2.fillPoly(roi_mask, [pts], 1)
    heat_dim = (heat_bgr.astype(np.float32) * 0.45).astype(np.uint8)
    right_bgr = np.where(roi_mask[:, :, None] > 0, heat_bgr, heat_dim)
    cv2.polylines(right_bgr, [pts], isClosed=True, color=(255, 255, 255), thickness=2)

    # 3. Собираем итоговый холст в Pillow (чистая кириллица!)
    pad = 12
    header_h = 46
    footer_h = 132
    canvas_w = target_w * 2 + pad * 3
    canvas_h = header_h + target_h + footer_h + pad * 2
    canvas = Image.new("RGB", (canvas_w, canvas_h), (15, 23, 42))
    draw = ImageDraw.Draw(canvas)

    f_title = _load_font(20, bold=True)
    f_sub = _load_font(15, bold=False)
    f_bold = _load_font(16, bold=True)
    f_small = _load_font(14, bold=False)

    # Цвет бейджа вердикта
    is_ok = res.verdict_code in ("ok_lit", "ir_ok_lights_working", "day")
    badge_bg = (22, 101, 52) if is_ok else (185, 28, 28)

    # Шапка (обрезаем длинное название, чтобы не налезало на правую подпись)
    short_site = site_name if len(site_name) <= 26 else site_name[:25] + "…"
    draw.text((pad, 12), f"{cam_id} | {short_site} | ГОСТ {gost_class}", fill=(241, 245, 249), font=f_bold)
    draw.text((target_w + pad * 2, 14), "Тепловая карта линейной яркости (зона тротуара/дороги)", fill=(148, 163, 184), font=f_sub)

    # Вставляем изображения
    left_rgb = Image.fromarray(cv2.cvtColor(left_bgr, cv2.COLOR_BGR2RGB))
    right_rgb = Image.fromarray(cv2.cvtColor(right_bgr, cv2.COLOR_BGR2RGB))
    canvas.paste(left_rgb, (pad, header_h))
    canvas.paste(right_rgb, (target_w + pad * 2, header_h))

    # Нижняя панель с метриками и вердиктом
    fy = header_h + target_h + pad
    draw.rounded_rectangle([pad, fy, canvas_w - pad, fy + 34], radius=6, fill=badge_bg)
    draw.text((pad + 12, fy + 7), f"ВЕРДИКТ: {res.verdict_ru}", fill=(255, 255, 255), font=f_bold)

    m_line1 = (
        f"Режим: {res.regime}   |   "
        f"Равномерность U0: {res.u0_img:.2f} (норма ГОСТ >= {res.u0_norm:.2f})   |   "
        f"Провалы (dark_share): {res.dark_share*100:.0f}%   |   "
        f"Дефицит D: {res.d_frame:.2f}"
    )
    m_line2 = (
        f"Видимых опор (lamp_blobs): {res.lamp_blobs_count}   |   "
        f"Шум матрицы (зерно): {res.noise_sigma:.2f}   |   "
        f"Дальний спад (far/near): {res.far_near_ratio:.2f}   |   "
        f"Чернота вдали: {res.far_black_share*100:.0f}%"
    )
    draw.text((pad + 4, fy + 44), m_line1, fill=(226, 232, 240), font=f_sub)
    draw.text((pad + 4, fy + 68), m_line2, fill=(148, 163, 184), font=f_sub)
    draw.text((pad + 4, fy + 94), f"Пояснение: {res.explanation_ru}", fill=(253, 224, 71), font=f_small)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path), quality=92)


def render_median_comparison(
    raw_bgr: np.ndarray,
    med_bgr: np.ndarray,
    cam_id: str,
    site_name: str,
    diff_score: float,
    out_path: pathlib.Path,
) -> None:
    """Наглядный пример: слева сырой кадр с фарами/транспортом, справа очищенный медианный композит."""
    h, w = raw_bgr.shape[:2]
    tw = 640
    th = max(1, int(round(h * (tw / float(w)))))
    r_img = cv2.resize(raw_bgr, (tw, th), interpolation=cv2.INTER_AREA)
    m_img = cv2.resize(med_bgr, (tw, th), interpolation=cv2.INTER_AREA)

    pad = 12
    header_h = 46
    footer_h = 64
    canvas = Image.new("RGB", (tw * 2 + pad * 3, header_h + th + footer_h + pad), (15, 23, 42))
    draw = ImageDraw.Draw(canvas)
    f_title = _load_font(19, bold=True)
    f_sub = _load_font(15, bold=False)

    draw.text((pad, 12), f"Сырой кадр (есть фары / движение) — {cam_id}", fill=(252, 165, 165), font=f_title)
    draw.text((tw + pad * 2, 12), "Медианный композит (фары и машины стёрты)", fill=(134, 239, 172), font=f_title)
    canvas.paste(Image.fromarray(cv2.cvtColor(r_img, cv2.COLOR_BGR2RGB)), (pad, header_h))
    canvas.paste(Image.fromarray(cv2.cvtColor(m_img, cv2.COLOR_BGR2RGB)), (tw + pad * 2, header_h))

    fy = header_h + th + 12
    draw.text(
        (pad, fy),
        f"Площадка: {site_name}  |  Отличие сырого кадра от медианы (MAD): {diff_score:.1f}/255. "
        f"Серия кадров с шагом 2 с позволяет полностью очистить дорогу от случайных фар.",
        fill=(226, 232, 240),
        font=f_sub,
    )
    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path), quality=92)


def _process_one_camera(
    cam_row: dict[str, Any],
    sample_frames: list[dict[str, Any]],
    reader: TarFrameReader,
    cfg: dict,
) -> dict[str, Any]:
    work_w = cfg["pipeline"]["work_width"]
    decoded: list[tuple[dict, np.ndarray, Any]] = []
    orig_wh = None
    qc_list = []

    for fr in sample_frames:
        bgr, wh = reader.read_bgr(fr["tar_offset"], fr["tar_size"], work_width=work_w, reduced=True)
        qc = check_frame_qc(bgr, fr["tar_size"], cfg)
        qc_list.append((fr, qc))
        if bgr is not None and qc.is_valid:
            if orig_wh is None:
                orig_wh = wh
            decoded.append((fr, bgr, qc))

    if not decoded:
        faults = sorted({fl for _, q in qc_list for fl in q.fault_flags}) or ["no_signal"]
        return {
            "camera_key": cam_row["camera_key"],
            "camera_id": cam_row["camera_id"],
            "site_code": cam_row["site_code"],
            "site_name": cam_row["site_name"],
            "gost_class": cam_row["gost_class"],
            "status": "broken",
            "fault_flags": faults,
            "frames_scanned": len(sample_frames),
            "frames_valid": 0,
            "qc_list": qc_list,
        }

    # Делим валидные кадры по режиму
    night_items = [x for x in decoded if x[2].regime in ("night_color", "night_ir")]
    day_items = [x for x in decoded if x[2].regime == "day"]

    target_items = night_items if night_items else day_items
    target_bgrs = [x[1] for x in target_items]
    med_bgr, max_diff_idx, max_diff_score = build_median_composite(target_bgrs)
    rep_fr, _, rep_qc = target_items[0]

    # Пересчитываем QC на медианном кадре для чистоты режима
    med_qc = check_frame_qc(med_bgr, rep_fr["tar_size"], cfg)
    if not med_qc.is_valid:
        med_qc = rep_qc

    res = analyze_lighting(med_bgr, med_qc, cfg, gost_class=cam_row["gost_class"])

    # Проверка статичности всей серии (потенциально зависшая камера)
    hashes = [x[2].dhash for x in decoded]
    all_identical = len(decoded) >= 3 and len(set(hashes)) == 1 and max_diff_score < 0.15

    return {
        "camera_key": cam_row["camera_key"],
        "camera_id": cam_row["camera_id"],
        "site_code": cam_row["site_code"],
        "site_name": cam_row["site_name"],
        "gost_class": cam_row["gost_class"],
        "zone_id": cam_row["zone_id"],
        "status": "ok",
        "fault_flags": ["possibly_frozen"] if all_identical else [],
        "orig_wh": orig_wh,
        "frames_scanned": len(sample_frames),
        "frames_valid": len(decoded),
        "night_count": len(night_items),
        "day_count": len(day_items),
        "night_ir_share": (
            sum(1 for x in night_items if x[2].is_ir) / len(night_items) if night_items else None
        ),
        "rep_frame_id": rep_fr["id"],
        "day_frame_id": day_items[0][0]["id"] if day_items else None,
        "max_diff_frame_id": target_items[max_diff_idx][0]["id"],
        "max_diff_score": round(max_diff_score, 3),
        "lighting": res,
        "qc_list": qc_list,
    }


def run_demo_audit(samples_per_camera: int = 5) -> dict[str, Any]:
    cfg = load_config()
    db_path = pathlib.Path(cfg["paths"]["db_path"])
    if not db_path.exists():
        print("БД не найдена — запускаю ingest из tar_index.csv...")
        run_ingest(cfg, reset=True)

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")

    # Загружаем камеры + основную зону
    cam_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT c.camera_key, c.camera_id, c.site_code, c.location_type, c.jurisdiction,
                   s.display_name AS site_name,
                   z.id AS zone_id, z.gost_class
            FROM cameras c
            JOIN sites s ON s.site_code = c.site_code
            JOIN zones z ON z.camera_key = c.camera_key AND z.is_primary = 1
            ORDER BY c.camera_key
            """
        )
    ]

    # Выбираем по N равномерно распределённых кадров для каждой камеры
    frames_by_cam: dict[str, list[dict]] = {}
    for r in conn.execute(
        "SELECT id, camera_key, tar_offset, tar_size, filename FROM frames ORDER BY camera_key, id"
    ):
        frames_by_cam.setdefault(r["camera_key"], []).append(dict(r))

    tasks: list[tuple[dict, list[dict]]] = []
    total_sampled = 0
    for c in cam_rows:
        flist = frames_by_cam.get(c["camera_key"], [])
        if not flist:
            continue
        if len(flist) <= samples_per_camera:
            picked = flist
        else:
            idxs = np.linspace(0, len(flist) - 1, samples_per_camera, dtype=int)
            picked = [flist[int(i)] for i in sorted(set(idxs))]
        total_sampled += len(picked)
        tasks.append((c, picked))

    print(f"Старт быстрого аудита: {len(tasks)} камер, {total_sampled} кадров напрямую из 126 ГБ .tar...")
    t0 = time.perf_counter()
    reader = TarFrameReader(cfg["paths"]["tar_path"])
    results: list[dict[str, Any]] = []

    workers = min(8, int(cfg["pipeline"].get("workers", 6)))
    with concurrent.futures.ThreadPoolExecutor(max_workers=workers) as ex:
        futs = [ex.submit(_process_one_camera, c, frs, reader, cfg) for c, frs in tasks]
        for f in concurrent.futures.as_completed(futs):
            results.append(f.result())

    dt = time.perf_counter() - t0
    ms_per_frame = (dt * 1000.0) / max(1, total_sampled)
    city_daily_min = (5800 * 4 * ms_per_frame) / 60000.0
    print(
        f"Готово за {dt:.2f} с ({ms_per_frame:.1f} мс/кадр) -> "
        f"прогноз на 5 800 камер × 4 кадра = {city_daily_min:.1f} мин/сутки на этом CPU!"
    )

    # Сохраняем результаты в SQLite
    conn.execute("DELETE FROM incidents")
    conn.execute("DELETE FROM frame_metrics")

    verdict_counts = Counter()
    regime_counts = Counter()
    broken_list: list[str] = []

    for r in results:
        ckey = r["camera_key"]
        for fr, qc in r["qc_list"]:
            conn.execute(
                """
                UPDATE frames SET
                    regime = ?, is_ir = ?, chroma = ?, y_mean = ?, y_p50 = ?, y_p995 = ?,
                    laplacian_var = ?, dhash = ?, fault_flags_json = ?, is_valid = ?, processed_stage = 'scout'
                WHERE id = ?
                """,
                (
                    qc.regime,
                    int(qc.is_ir),
                    round(qc.chroma, 3),
                    round(qc.y_mean, 5),
                    round(qc.y_p50, 5),
                    round(qc.y_p995, 5),
                    round(qc.laplacian_var, 2),
                    qc.dhash,
                    json.dumps(qc.fault_flags, ensure_ascii=False),
                    int(qc.is_valid),
                    fr["id"],
                ),
            )

        if r["status"] == "broken":
            verdict_counts["broken"] += 1
            broken_list.append(r["camera_id"])
            conn.execute(
                """
                UPDATE cameras SET
                    series_quality = 'broken', frames_scanned = ?, frames_valid = 0,
                    fault_flags_json = ?, updated_at = datetime('now')
                WHERE camera_key = ?
                """,
                (r["frames_scanned"], json.dumps(r["fault_flags"], ensure_ascii=False), ckey),
            )
            conn.execute(
                """
                INSERT INTO incidents (incident_type, camera_key, site_code, jurisdiction, severity, confidence, risk_score, summary, details_json)
                VALUES ('camera_fault', ?, ?, 'municipal', 'medium', 'high', 50.0, ?, ?)
                """,
                (
                    ckey,
                    r["site_code"],
                    f"Неисправная камера ({', '.join(r['fault_flags'])})",
                    json.dumps({"fault_flags": r["fault_flags"]}, ensure_ascii=False),
                ),
            )
            continue

        lr: LightingResult = r["lighting"]
        verdict_counts[lr.verdict_code] += 1
        regime_counts[lr.regime] += 1
        w_orig, h_orig = r["orig_wh"] if r.get("orig_wh") else (None, None)
        risk = round(100.0 * lr.d_frame * 0.5, 1) if lr.regime != "day" else 0.0

        conn.execute(
            """
            UPDATE cameras SET
                series_quality = 'snapshot',
                frames_scanned = ?, frames_valid = ?, width = ?, height = ?,
                fault_flags_json = ?, night_ir_share = ?, u0_median = ?, dark_share_median = ?,
                d_cam = ?, risk_score = ?, lamp_blobs_baseline = ?,
                preview_night_frame_id = ?, preview_day_frame_id = ?, updated_at = datetime('now')
            WHERE camera_key = ?
            """,
            (
                r["frames_scanned"],
                r["frames_valid"],
                w_orig,
                h_orig,
                json.dumps(r["fault_flags"], ensure_ascii=False),
                r["night_ir_share"],
                lr.u0_img,
                lr.dark_share,
                lr.d_frame if lr.regime != "day" else None,
                risk,
                float(lr.lamp_blobs_count),
                r["rep_frame_id"] if lr.regime != "day" else None,
                r["day_frame_id"],
                ckey,
            ),
        )

        conn.execute(
            """
            INSERT OR REPLACE INTO frame_metrics
                (frame_id, zone_id, e_mean, e_min, u0_img, dark_share, lamp_blobs_count, lamp_blobs_json, d_frame)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                r["rep_frame_id"],
                r["zone_id"],
                lr.e_mean,
                lr.e_min,
                lr.u0_img,
                lr.dark_share,
                lr.lamp_blobs_count,
                json.dumps(lr.lamp_blobs, ensure_ascii=False),
                lr.d_frame,
            ),
        )

        if lr.verdict_code in ("uniformity_drop", "ir_zero_light_flashlight", "flat_zero_light", "chronic_dark"):
            sev = "critical" if lr.d_frame >= 0.72 else "high"
            conn.execute(
                """
                INSERT INTO incidents (
                    incident_type, camera_key, site_code, zone_id, jurisdiction, severity, confidence,
                    risk_score, d_value, u0_value, after_frame_id, summary, details_json
                )
                VALUES ('chronic_dark', ?, ?, ?, 'municipal', ?, 'medium', ?, ?, ?, ?, ?, ?)
                """,
                (
                    ckey,
                    r["site_code"],
                    r["zone_id"],
                    sev,
                    risk,
                    lr.d_frame,
                    lr.u0_img,
                    r["rep_frame_id"],
                    lr.verdict_ru,
                    json.dumps(
                        {
                            "verdict_code": lr.verdict_code,
                            "explanation": lr.explanation_ru,
                            "lamp_blobs": lr.lamp_blobs_count,
                            "noise_sigma": lr.noise_sigma,
                            "far_near_ratio": lr.far_near_ratio,
                            "far_black_share": lr.far_black_share,
                        },
                        ensure_ascii=False,
                    ),
                ),
            )

    conn.execute(
        """
        INSERT INTO pipeline_runs
            (stage, started_at, finished_at, status, frames_processed, cameras_processed, duration_sec, ms_per_frame, device, notes)
        VALUES ('scout', datetime('now'), datetime('now'), 'completed', ?, ?, ?, ?, 'cpu', ?)
        """,
        (
            total_sampled,
            len(results),
            round(dt, 2),
            round(ms_per_frame, 2),
            f"5 кадров/камера, медианный композит. Прогноз 5800×4 = {city_daily_min:.1f} мин/сут",
        ),
    )
    conn.commit()

    # ---------- Подбор и рендер 6 показательных примеров для демонстрации ----------
    demo_dir = PROJECT_ROOT / "data" / "demo_examples"
    demo_dir.mkdir(parents=True, exist_ok=True)
    ok_night = [r for r in results if r["status"] == "ok" and r["lighting"].regime != "day"]

    def pick_best(predicate, sort_key, reverse=True):
        cands = [r for r in ok_night if predicate(r)]
        if not cands:
            return None
        cands.sort(key=sort_key, reverse=reverse)
        return cands[0]

    picks = [
        (
            "01_norma_ok_lit.jpg",
            "Норма (ровное цветное освещение)",
            pick_best(
                lambda r: r["lighting"].verdict_code == "ok_lit" and not r["lighting"].is_ir and 1 <= r["lighting"].lamp_blobs_count <= 20,
                lambda r: (r["lighting"].u0_img, r["lighting"].e_mean),
            )
            or pick_best(
                lambda r: r["lighting"].verdict_code == "ok_lit" and not r["lighting"].is_ir,
                lambda r: r["lighting"].u0_img,
            ),
        ),
        (
            "02_uniformity_drop_u0.jpg",
            "Провал равномерности U0 (цветная камера)",
            pick_best(
                lambda r: r["lighting"].verdict_code == "uniformity_drop" and not r["lighting"].is_ir and 1 <= r["lighting"].lamp_blobs_count <= 15,
                lambda r: (r["lighting"].dark_share, 1.0 - r["lighting"].u0_img),
            )
            or pick_best(
                lambda r: r["lighting"].verdict_code == "uniformity_drop" and not r["lighting"].is_ir,
                lambda r: r["lighting"].dark_share,
            ),
        ),
        (
            "03_ir_zero_light_flashlight.jpg",
            "ИК + света 0 (эффект фонарика)",
            pick_best(
                lambda r: r["lighting"].verdict_code == "ir_zero_light_flashlight" and r["lighting"].far_near_ratio < 0.45,
                lambda r: (r["lighting"].far_black_share, 1.0 - r["lighting"].far_near_ratio),
            )
            or pick_best(
                lambda r: r["lighting"].verdict_code == "ir_zero_light_flashlight",
                lambda r: r["lighting"].far_black_share,
            ),
        ),
        (
            "04_ir_verified_lights_ok.jpg",
            "ИК перепроверен: фонари ГОРЯТ (нет ложной тревоги!)",
            pick_best(
                lambda r: r["lighting"].verdict_code == "ir_ok_lights_working" and 1 <= r["lighting"].lamp_blobs_count <= 15,
                lambda r: (r["lighting"].u0_img, r["lighting"].lamp_blobs_count),
            )
            or pick_best(
                lambda r: r["lighting"].verdict_code == "ir_ok_lights_working",
                lambda r: r["lighting"].u0_img,
            ),
        ),
        (
            "05_flat_zero_light_noise.jpg",
            "Ровная темнота без фонарей (0 опор + шум)",
            pick_best(
                lambda r: r["lighting"].verdict_code == "flat_zero_light" and not r["lighting"].is_ir,
                lambda r: (r["lighting"].noise_sigma, r["lighting"].far_black_share),
            )
            or pick_best(
                lambda r: r["lighting"].verdict_code == "flat_zero_light",
                lambda r: r["lighting"].noise_sigma,
            ),
        ),
    ]

    generated_cards: list[dict[str, Any]] = []
    for fname, label, chosen in picks:
        if chosen is None:
            print(f"[SKIP] {label}: не найдено подходящей камеры")
            continue
        # Пересобираем чистый медианный кадр выбранной камеры
        flist = frames_by_cam[chosen["camera_key"]]
        idxs = np.linspace(0, len(flist) - 1, min(len(flist), samples_per_camera), dtype=int)
        bgrs = []
        for idx in sorted(set(idxs)):
            fr = flist[int(idx)]
            im, _ = reader.read_bgr(fr["tar_offset"], fr["tar_size"], work_width=960, reduced=True)
            if im is not None:
                bgrs.append(im)
        med_bgr, _, _ = build_median_composite(bgrs)
        out_p = demo_dir / fname
        render_diagnostic_card(
            med_bgr,
            chosen["lighting"],
            chosen["camera_id"],
            chosen["site_name"],
            chosen["gost_class"],
            out_p,
        )
        generated_cards.append(
            {
                "file": str(out_p),
                "label": label,
                "camera_id": chosen["camera_id"],
                "site": chosen["site_name"],
                "regime": chosen["lighting"].regime,
                "u0": chosen["lighting"].u0_img,
                "dark_share": chosen["lighting"].dark_share,
                "blobs": chosen["lighting"].lamp_blobs_count,
                "noise": chosen["lighting"].noise_sigma,
                "far_near": chosen["lighting"].far_near_ratio,
                "far_black": chosen["lighting"].far_black_share,
                "d": chosen["lighting"].d_frame,
                "verdict": chosen["lighting"].verdict_ru,
            }
        )

    # 6-й пример: лучший случай стирания фар/движения медианным композитом на ночной дороге
    motion_cand = pick_best(
        lambda r: not r["lighting"].is_ir and r["frames_valid"] >= 4 and r["max_diff_score"] >= 2.0,
        lambda r: r["max_diff_score"],
    ) or pick_best(
        lambda r: r["frames_valid"] >= 4 and r["max_diff_score"] >= 1.5,
        lambda r: r["max_diff_score"],
    )
    if motion_cand is not None:
        flist = frames_by_cam[motion_cand["camera_key"]]
        idxs = np.linspace(0, len(flist) - 1, min(len(flist), samples_per_camera), dtype=int)
        bgrs = []
        for idx in sorted(set(idxs)):
            fr = flist[int(idx)]
            im, _ = reader.read_bgr(fr["tar_offset"], fr["tar_size"], work_width=960, reduced=True)
            if im is not None:
                bgrs.append(im)
        med_bgr, max_i, max_d = build_median_composite(bgrs)
        out_m = demo_dir / "06_headlight_removal_median.jpg"
        render_median_comparison(
            bgrs[max_i],
            med_bgr,
            motion_cand["camera_id"],
            motion_cand["site_name"],
            max_d,
            out_m,
        )
        generated_cards.append(
            {
                "file": str(out_m),
                "label": "Очистка от фар/движения (медианный композит)",
                "camera_id": motion_cand["camera_id"],
                "site": motion_cand["site_name"],
                "max_diff_score": round(max_d, 2),
            }
        )

    reader.close()
    conn.close()

    summary = {
        "cameras_total": len(results),
        "frames_scanned": total_sampled,
        "duration_sec": round(dt, 2),
        "ms_per_frame": round(ms_per_frame, 2),
        "est_city_5800x4_minutes": round(city_daily_min, 1),
        "regimes": dict(regime_counts),
        "verdicts": dict(verdict_counts),
        "broken_cameras": broken_list[:20],
        "demo_cards": generated_cards,
    }
    summary_path = demo_dir / "audit_summary.json"
    summary_path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== СВОДКА АУДИТА 562 КАМЕР ===")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return summary


if __name__ == "__main__":
    run_demo_audit(samples_per_camera=5)
