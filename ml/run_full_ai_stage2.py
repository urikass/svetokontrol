"""ШАГ 2: Полный ИИ-прогон всех 562 камер архива (RapidOCR + CLIP + SegFormer + YOLO11n + Экономика 44-ФЗ).

Заполняет data/svetokontrol.db всеми метриками, масками зон, трафиком пешеходов,
индексом риска R, инцидентами по 3 карманам бюджета и сохраняет топ-30 ИИ-улик в data/evidence/.

Запуск:
  .venv\\Scripts\\python.exe -m ml.run_full_ai_stage2
"""

from __future__ import annotations

import concurrent.futures
import json
import math
import os
import pathlib
import sqlite3
import sys
import time
from collections import Counter, defaultdict
from typing import Any

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")

import cv2
import numpy as np
import torch
from PIL import Image

from .ai_pipeline import _resolve_regime, render_ai_diagnostic_card, FullAiAudit
from .config import PROJECT_ROOT, load_config
from .economics import calc_daytime_energy_loss, calc_outage_financials, compute_economics_summary
from .ingest import run_ingest
from .lighting_core import (
    analyze_lighting,
    build_median_composite,
    check_frame_qc,
    dhash_hamming,
)
from .masks import MaskResult, segment_walkable_surface
from .ocr_osd import OsdResult, read_osd_from_bgr
from .scene_ai import SceneAiResult, _LIGHT_PROMPTS, _TIME_PROMPTS, _get_clip
from .tario import TarFrameReader
from .traffic import TrafficResult, detect_persons_and_vehicles


def _batch_classify_clip(bgr_list: list[np.ndarray], batch_size: int = 32) -> list[SceneAiResult]:
    """Пакетный прогон CLIP (в 3–4 раза быстрее поштучного вызова на CPU/GPU)."""
    proc, model, device = _get_clip()
    results: list[SceneAiResult] = []

    for start in range(0, len(bgr_list), batch_size):
        chunk = bgr_list[start : start + batch_size]
        pil_imgs = [Image.fromarray(cv2.cvtColor(im, cv2.COLOR_BGR2RGB)) for im in chunk]

        with torch.no_grad():
            inp_t = proc(text=_TIME_PROMPTS, images=pil_imgs, return_tensors="pt", padding=True).to(device)
            probs_t = torch.softmax(model(**inp_t).logits_per_image, dim=1).cpu().numpy()

            inp_l = proc(text=_LIGHT_PROMPTS, images=pil_imgs, return_tensors="pt", padding=True).to(device)
            probs_l = torch.softmax(model(**inp_l).logits_per_image, dim=1).cpu().numpy()

        for pt, pl in zip(probs_t, probs_l):
            night_p = float(pt[0] + pt[1])
            day_p = float(pt[2])
            twilight_p = float(pt[3])
            if night_p >= day_p and night_p >= twilight_p:
                period = "night"
            elif twilight_p > day_p and twilight_p > night_p:
                period = "twilight"
            else:
                period = "day"
            results.append(
                SceneAiResult(
                    scene_period=period,
                    night_prob=round(night_p, 4),
                    day_prob=round(day_p, 4),
                    twilight_prob=round(twilight_p, 4),
                    ai_darkness_prob=round(float(pl[0]), 4),
                )
            )
    return results


def _mask_to_norm_polygon(mask: np.ndarray, default_poly: list[list[float]]) -> list[list[float]]:
    """Преобразует бинарную маску SegFormer в компактный нормированный полигон для хранения в zones."""
    h, w = mask.shape[:2]
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return default_poly
    largest = max(contours, key=cv2.contourArea)
    if cv2.contourArea(largest) < 200:
        return default_poly
    eps = 0.012 * cv2.arcLength(largest, True)
    approx = cv2.approxPolyDP(largest, eps, True)
    pts = [[round(float(pt[0][0]) / w, 4), round(float(pt[0][1]) / h, 4)] for pt in approx]
    return pts if len(pts) >= 3 else default_poly


def _load_camera_frames(
    cam: dict[str, Any],
    sample_frames: list[dict[str, Any]],
    reader: TarFrameReader,
    work_w: int,
    cfg: dict,
) -> dict[str, Any]:
    """Читает 5 кадров камеры из .tar (в пуле потоков) и строит медианный композит + сырой первый/последний кадр."""
    decoded = []
    qc_records = []
    orig_wh = None

    for fr in sample_frames:
        # Читаем без понижения разрешения для чёткого OCR штампа времени!
        bgr, wh = reader.read_bgr(fr["tar_offset"], fr["tar_size"], work_width=work_w, reduced=False)
        qc = check_frame_qc(bgr, fr["tar_size"], cfg)
        qc_records.append((fr, qc))
        if bgr is not None and qc.is_valid:
            if orig_wh is None:
                orig_wh = wh
            decoded.append((fr, bgr, qc))

    if not decoded:
        faults = sorted({fl for _, q in qc_records for fl in q.fault_flags}) or ["no_signal"]
        return {"cam": cam, "valid": False, "faults": faults, "qc_records": qc_records}

    bgrs = [x[1] for x in decoded]
    med_bgr, max_idx, max_diff = build_median_composite(bgrs)
    med_qc = check_frame_qc(med_bgr, decoded[0][0]["tar_size"], cfg)
    if not med_qc.is_valid:
        med_qc = decoded[0][2]

    hashes = [x[2].dhash for x in decoded]
    frozen = len(decoded) >= 3 and len(set(hashes)) == 1 and max_diff < 0.12

    return {
        "cam": cam,
        "valid": True,
        "orig_wh": orig_wh,
        "decoded": decoded,
        "med_bgr": med_bgr,
        "med_qc": med_qc,
        "first_bgr": decoded[0][1],
        "last_bgr": decoded[-1][1],
        "first_fr": decoded[0][0],
        "last_fr": decoded[-1][0],
        "max_diff": max_diff,
        "frozen": frozen,
        "qc_records": qc_records,
    }


def run_stage2(samples_per_camera: int = 5) -> dict[str, Any]:
    t_start = time.perf_counter()
    cfg = load_config()
    db_path = pathlib.Path(cfg["paths"]["db_path"])
    if not db_path.exists():
        run_ingest(cfg, reset=True)

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL;")

    cam_rows = [
        dict(r)
        for r in conn.execute(
            """
            SELECT c.camera_key, c.camera_id, c.site_code, c.location_type, c.jurisdiction,
                   s.display_name AS site_name,
                   z.id AS zone_id, z.gost_class, z.polygon_json
            FROM cameras c
            JOIN sites s ON s.site_code = c.site_code
            JOIN zones z ON z.camera_key = c.camera_key AND z.is_primary = 1
            ORDER BY c.camera_key
            """
        )
    ]

    frames_by_cam: dict[str, list[dict]] = defaultdict(list)
    for r in conn.execute("SELECT id, camera_key, tar_offset, tar_size, filename FROM frames ORDER BY camera_key, id"):
        frames_by_cam[r["camera_key"]].append(dict(r))

    tasks = []
    total_frames = 0
    for c in cam_rows:
        flist = frames_by_cam[c["camera_key"]]
        if not flist:
            continue
        idxs = np.linspace(0, len(flist) - 1, min(len(flist), samples_per_camera), dtype=int)
        picked = [flist[int(i)] for i in sorted(set(idxs))]
        total_frames += len(picked)
        tasks.append((c, picked))

    print(f"[1/5] Чтение {total_frames} кадров по {len(tasks)} камерам из 126 ГБ .tar + медианные композиты...", flush=True)
    t0 = time.perf_counter()
    reader = TarFrameReader(cfg["paths"]["tar_path"])
    work_w = int(cfg["pipeline"]["work_width"])
    loaded: list[dict[str, Any]] = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=6) as ex:
        futs = [ex.submit(_load_camera_frames, c, frs, reader, work_w, cfg) for c, frs in tasks]
        for f in concurrent.futures.as_completed(futs):
            loaded.append(f.result())
    reader.close()
    loaded.sort(key=lambda x: x["cam"]["camera_key"])
    valid_items = [x for x in loaded if x["valid"]]
    broken_items = [x for x in loaded if not x["valid"]]
    print(f"      Готово за {time.perf_counter()-t0:.1f} с: валидных камер={len(valid_items)}, битых={len(broken_items)}", flush=True)

    # 2. Пакетная классификация сцен нейросетью CLIP по всем валидным камерам
    print(f"[2/5] ИИ #2 (CLIP): семантическая классификация Ночь/Сумерки/День для {len(valid_items)} камер...", flush=True)
    t0 = time.perf_counter()
    clip_results = _batch_classify_clip([x["med_bgr"] for x in valid_items], batch_size=32)
    for item, sc in zip(valid_items, clip_results):
        item["scene"] = sc
    print(f"      CLIP завершён за {time.perf_counter()-t0:.1f} с", flush=True)

    # 3. ИИ #1 (RapidOCR) на первом кадре (а если есть штамп и кадры менялись — проверяем и последний кадр на разные даты!)
    print(f"[3/5] ИИ #1 (RapidOCR + astral): чтение штампов времени и проверка сбитых часов...", flush=True)
    t0 = time.perf_counter()
    osd_found = 0
    clock_faults = 0
    multi_night_cams = 0
    for idx_i, item in enumerate(valid_items, 1):
        osd1 = read_osd_from_bgr(item["first_bgr"], cfg)
        item["osd"] = osd1
        distinct_nights = 1
        if osd1.parsed_dt is not None:
            osd_found += 1
            if osd1.clock_fault:
                clock_faults += 1
            elif len(item["decoded"]) >= 2:
                osd2 = read_osd_from_bgr(item["last_bgr"], cfg)
                if osd2.parsed_dt is not None and not osd2.clock_fault:
                    if osd2.parsed_dt.date() != osd1.parsed_dt.date():
                        distinct_nights = max(2, abs((osd2.parsed_dt.date() - osd1.parsed_dt.date()).days) + 1)
                        multi_night_cams += 1
        item["distinct_nights"] = distinct_nights
        final_reg, reg_reason = _resolve_regime(item["med_qc"], osd1, item["scene"])
        item["final_regime"] = final_reg
        item["regime_reason"] = reg_reason
        if idx_i % 150 == 0:
            print(f"      OCR: {idx_i}/{len(valid_items)} камер...", flush=True)
    print(
        f"      RapidOCR завершён за {time.perf_counter()-t0:.1f} с: штамп найден у {osd_found} камер, "
        f"сбитые часы={clock_faults}, многосуточных={multi_night_cams}",
        flush=True,
    )

    # 4. ИИ #3 (SegFormer) + ИИ #4 (YOLO11n по серии кадров) для всех НОЧНЫХ камер + проверка утреннего света днём
    night_items = [x for x in valid_items if x["final_regime"] in ("night_color", "night_ir")]
    day_items = [x for x in valid_items if x["final_regime"] == "day"]
    print(
        f"[4/5] ИИ #3 (SegFormer) + ИИ #4 (YOLO11n) для {len(night_items)} ночных камер "
        f"(и проверка {len(day_items)} дневных)...",
        flush=True,
    )
    t0 = time.perf_counter()

    for idx_n, item in enumerate(night_items, 1):
        med_bgr = item["med_bgr"]
        mask_res = segment_walkable_surface(med_bgr)

        # Прогоняем YOLO11n по 3 сырым кадрам для честного потока пешеходов,
        # а из маски медианного кадра вычитаем ТОЛЬКО стоящие авто на самом med_bgr (проехавшие медиана уже стёрла!)
        dec = item["decoded"]
        yolo_frames = [dec[0][1], dec[len(dec) // 2][1], dec[-1][1]] if len(dec) >= 3 else [dec[0][1]]
        p_counts = []
        rep_traffic: TrafficResult | None = None
        for yf in yolo_frames:
            tr = detect_persons_and_vehicles(yf, cfg)
            p_counts.append(tr.persons_count)
            if rep_traffic is None or tr.persons_count > rep_traffic.persons_count:
                rep_traffic = tr

        med_traffic = detect_persons_and_vehicles(med_bgr, cfg)
        clean_mask = mask_res.ground_mask.copy()
        for x1, y1, x2, y2, _ in med_traffic.vehicle_boxes:
            clean_mask[max(0, y1) : y2, max(0, x1) : x2] = 0
        if int(clean_mask.sum()) < 200:
            clean_mask = mask_res.ground_mask

        clean_mask_res = MaskResult(
            ground_mask=clean_mask,
            source=mask_res.source,
            coverage_share=round(float(clean_mask.mean()), 4),
            class_shares=mask_res.class_shares,
        )

        lighting = analyze_lighting(
            med_bgr,
            item["med_qc"],
            cfg,
            gost_class=item["cam"]["gost_class"],
            roi_mask=clean_mask,
            regime_override=item["final_regime"],
            mask_source=clean_mask_res.source,
        )
        item["mask"] = clean_mask_res
        item["traffic"] = rep_traffic or TrafficResult(0, 0)
        item["persons_mean"] = round(float(np.mean(p_counts)), 3)
        item["lighting"] = lighting

        if idx_n % 40 == 0:
            print(f"      SegFormer+YOLO: {idx_n}/{len(night_items)} ночных камер...", flush=True)

    # Для дневных камер — быстрый базовый расчёт + проверка «залипшего» света при достоверном дневном OSD
    default_poly = [[0.03, 0.45], [0.97, 0.45], [0.97, 0.94], [0.03, 0.94]]
    for item in day_items:
        lighting = analyze_lighting(
            item["med_bgr"],
            item["med_qc"],
            cfg,
            gost_class=item["cam"]["gost_class"],
            regime_override="day",
        )
        item["mask"] = None
        item["traffic"] = TrafficResult(0, 0)
        item["persons_mean"] = 0.0
        item["lighting"] = lighting

    print(f"      SegFormer+YOLO завершены за {time.perf_counter()-t0:.1f} с", flush=True)

    # 5. Нормировка трафика T, Индекс риска R, классификация инцидентов, запись в SQLite и рендер улик
    print("[5/5] Расчёт риска R, экономики 3 карманов (44-ФЗ), запись в SQLite и генерация ИИ-улик...", flush=True)

    # Определяем, какие площадки оборудованы работающей сетью освещения (есть >=2 ночных камер с горящими опорами)
    lit_cams_by_site: Counter[str] = Counter()
    for item in night_items:
        lr = item["lighting"]
        if lr.verdict_code in ("ok_lit", "ir_ok_lights_working") or lr.lamp_blobs_count >= 2:
            lit_cams_by_site[item["cam"]["site_code"]] += 1

    # Нормировка пешеходного трафика по METRICS.md §8
    p_vals = [x["persons_mean"] for x in night_items if x["persons_mean"] > 0]
    p95 = max(float(np.percentile(p_vals, 95)) if p_vals else 2.0, 2.0)

    loc_weights = cfg["risk"]["location_weight"]
    base_sh = float(cfg["risk"]["base_share"])
    traf_sh = float(cfg["risk"]["traffic_share"])
    eco_cfg = cfg["economics"]

    conn.execute("DELETE FROM act_incidents")
    conn.execute("DELETE FROM acts")
    conn.execute("DELETE FROM incidents")
    conn.execute("DELETE FROM frame_metrics")
    conn.execute("DELETE FROM camera_nights")

    # Записываем битые камеры
    for b_item in broken_items:
        c = b_item["cam"]
        ckey = c["camera_key"]
        for fr, qc in b_item["qc_records"]:
            conn.execute(
                """
                UPDATE frames SET regime='invalid', is_valid=0, fault_flags_json=?, processed_stage='full'
                WHERE id=?
                """,
                (json.dumps(qc.fault_flags, ensure_ascii=False), fr["id"]),
            )
        conn.execute(
            """
            UPDATE cameras SET series_quality='broken', frames_scanned=?, frames_valid=0,
                fault_flags_json=?, risk_score=50.0, updated_at=datetime('now')
            WHERE camera_key=?
            """,
            (len(b_item["qc_records"]), json.dumps(b_item["faults"], ensure_ascii=False), ckey),
        )
        conn.execute(
            """
            INSERT INTO incidents (incident_type, camera_key, site_code, jurisdiction, severity, confidence, risk_score, summary, details_json)
            VALUES ('camera_fault', ?, ?, ?, 'medium', 'high', 50.0, ?, ?)
            """,
            (
                ckey,
                c["site_code"],
                c["jurisdiction"],
                f"Неисправная камера ({', '.join(b_item['faults'])})",
                json.dumps({"fault_flags": b_item["faults"]}, ensure_ascii=False),
            ),
        )

    evidence_dir = pathlib.Path(cfg["paths"]["evidence_dir"])
    evidence_dir.mkdir(parents=True, exist_ok=True)
    incident_render_queue: list[tuple[float, int, dict[str, Any]]] = []

    for item in valid_items:
        c = item["cam"]
        ckey = c["camera_key"]
        osd: OsdResult = item["osd"]
        sc: SceneAiResult = item["scene"]
        lr = item["lighting"]
        f_reg = item["final_regime"]

        fault_flags: list[str] = []
        if item["frozen"]:
            fault_flags.append("possibly_frozen")
        if osd.clock_fault:
            fault_flags.append("clock_wrong")

        ts_src = "osd" if (osd.parsed_dt is not None and not osd.clock_fault) else "unknown"
        ser_qual = "timeseries" if item["distinct_nights"] >= 7 else ("snapshot" if len(item["decoded"]) >= 3 else "insufficient")

        # Обновляем просканированные кадры
        for idx_f, (fr, qc) in enumerate(item["qc_records"]):
            osd_iso = osd.iso_str if idx_f == 0 else None
            osd_raw = osd.raw_text[:120] if (idx_f == 0 and osd.raw_text) else None
            conn.execute(
                """
                UPDATE frames SET
                    osd_ts = COALESCE(?, osd_ts),
                    osd_raw = COALESCE(?, osd_raw),
                    effective_ts = COALESCE(?, effective_ts),
                    ts_source = ?,
                    sun_elevation_deg = ?,
                    regime = ?,
                    is_ir = ?,
                    chroma = ?,
                    y_mean = ?,
                    y_p50 = ?,
                    y_p995 = ?,
                    laplacian_var = ?,
                    dhash = ?,
                    fault_flags_json = ?,
                    is_valid = ?,
                    processed_stage = 'full'
                WHERE id = ?
                """,
                (
                    osd_iso,
                    osd_raw,
                    osd_iso if not osd.clock_fault else None,
                    ts_src if idx_f == 0 else "unknown",
                    osd.sun_elevation_deg if idx_f == 0 else None,
                    f_reg if qc.is_valid else "invalid",
                    int(lr.is_ir),
                    round(qc.chroma, 3),
                    round(qc.y_mean, 5),
                    round(qc.y_p50, 5),
                    round(qc.y_p995, 5),
                    round(qc.laplacian_var, 2),
                    qc.dhash,
                    json.dumps(fault_flags if idx_f == 0 else qc.fault_flags, ensure_ascii=False),
                    int(qc.is_valid),
                    fr["id"],
                ),
            )

        # Обновляем полигон зоны от SegFormer (если ночная камера и SegFormer сработал)
        mask_obj: MaskResult | None = item.get("mask")
        if mask_obj is not None and mask_obj.source == "segformer":
            poly_norm = _mask_to_norm_polygon(mask_obj.ground_mask, default_poly)
            conn.execute(
                "UPDATE zones SET polygon_json = ?, source = 'segformer' WHERE id = ?",
                (json.dumps(poly_norm), c["zone_id"]),
            )

        if f_reg in ("night_color", "night_ir"):
            p_mean = float(item["persons_mean"])
            t_norm = float(np.clip(math.log1p(p_mean) / math.log1p(p95), 0.0, 1.0))
            w_loc = float(loc_weights.get(c["location_type"], 1.0))
            risk = round(float(np.clip(100.0 * lr.d_frame * (base_sh + traf_sh * t_norm) * w_loc, 0.0, 100.0)), 2)
            ir_share = 1.0 if lr.is_ir else 0.0
            prev_night_id = item["first_fr"]["id"]
            prev_day_id = None
            d_val = lr.d_frame
        else:
            p_mean = None
            t_norm = None
            risk = 0.0
            ir_share = None
            prev_night_id = None
            prev_day_id = item["first_fr"]["id"]
            d_val = None

        w_orig, h_orig = item["orig_wh"] if item.get("orig_wh") else (None, None)
        conn.execute(
            """
            UPDATE cameras SET
                series_quality = ?,
                ts_source = ?,
                frames_scanned = ?,
                frames_valid = ?,
                distinct_nights = ?,
                width = ?,
                height = ?,
                has_osd = ?,
                fault_flags_json = ?,
                night_ir_share = ?,
                u0_median = ?,
                dark_share_median = ?,
                d_cam = ?,
                persons_mean = ?,
                traffic_norm = ?,
                risk_score = ?,
                lamp_blobs_baseline = ?,
                preview_night_frame_id = ?,
                preview_day_frame_id = ?,
                updated_at = datetime('now')
            WHERE camera_key = ?
            """,
            (
                ser_qual,
                ts_src,
                len(item["qc_records"]),
                len(item["decoded"]),
                item["distinct_nights"],
                w_orig,
                h_orig,
                int(osd.parsed_dt is not None),
                json.dumps(fault_flags, ensure_ascii=False),
                ir_share,
                lr.u0_img if f_reg != "day" else None,
                lr.dark_share if f_reg != "day" else None,
                d_val,
                p_mean,
                round(t_norm, 4) if t_norm is not None else None,
                risk,
                float(lr.lamp_blobs_count) if f_reg != "day" else None,
                prev_night_id,
                prev_day_id,
                ckey,
            ),
        )

        conn.execute(
            """
            INSERT OR REPLACE INTO frame_metrics
                (frame_id, zone_id, e_mean, e_min, u0_img, dark_share, lamp_blobs_count, lamp_blobs_json, d_frame, persons_count)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                item["first_fr"]["id"],
                c["zone_id"],
                lr.e_mean,
                lr.e_min,
                lr.u0_img,
                lr.dark_share,
                lr.lamp_blobs_count,
                json.dumps(lr.lamp_blobs, ensure_ascii=False),
                lr.d_frame,
                int(round(p_mean)) if p_mean is not None else None,
            ),
        )

        # Запись camera_nights для ночных камер
        if f_reg in ("night_color", "night_ir"):
            ndate = osd.parsed_dt.strftime("%Y-%m-%d") if (osd.parsed_dt and not osd.clock_fault) else "2026-11-26"
            conn.execute(
                """
                INSERT OR REPLACE INTO camera_nights
                    (camera_key, night_date, frames_count, ir_share, e_night_median, u0_median,
                     dark_share_median, lamp_blobs_median, d_night_median, persons_mean, is_anomalous, representative_frame_id)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    ckey,
                    ndate,
                    len(item["decoded"]),
                    ir_share,
                    lr.e_mean,
                    lr.u0_img,
                    lr.dark_share,
                    float(lr.lamp_blobs_count),
                    lr.d_frame,
                    p_mean,
                    int(lr.d_frame >= 0.50),
                    item["first_fr"]["id"],
                ),
            )

        # --- ФОРМИРОВАНИЕ ИНЦИДЕНТОВ ---
        # A) Технический сбой камеры (сбитые часы 2000 г. или зависший поток)
        if fault_flags:
            cur = conn.execute(
                """
                INSERT INTO incidents (
                    incident_type, camera_key, site_code, zone_id, jurisdiction, severity, confidence,
                    risk_score, after_frame_id, summary, details_json
                )
                VALUES ('camera_fault', ?, ?, ?, ?, 'medium', 'high', 45.0, ?, ?, ?)
                """,
                (
                    ckey,
                    c["site_code"],
                    c["zone_id"],
                    c["jurisdiction"],
                    item["first_fr"]["id"],
                    f"Технический сбой камеры: {', '.join(fault_flags)} (OSD: {osd.raw_text[:40] or '—'})",
                    json.dumps({"fault_flags": fault_flags, "osd_raw": osd.raw_text}, ensure_ascii=False),
                ),
            )
            if osd.clock_fault:
                incident_render_queue.append((95.0, cur.lastrowid, item))

        # Б) Ночные нарушения освещённости
        if f_reg in ("night_color", "night_ir") and lr.verdict_code in (
            "uniformity_drop",
            "ir_zero_light_flashlight",
            "flat_zero_light",
            "chronic_dark",
        ):
            site_has_network = lit_cams_by_site[c["site_code"]] >= 2 and c["location_type"] in ("street", "plaza", "embankment")
            severe_outage = lr.verdict_code in ("ir_zero_light_flashlight", "flat_zero_light") or (
                lr.u0_img < 0.06 and lr.dark_share >= 0.65
            )

            if site_has_network and severe_outage:
                # Оборудованная улица/площадь (соседние камеры с работающими фонарями), но здесь темно -> подозрение на отказ
                itype = "lamp_outage"
                est_nights = 7  # МОДЕЛИРОВАНИЕ простоя (в архиве разовый снимок ~10 мин, не многосуточный ряд)
                pts_aff = 2 if lr.lamp_blobs_count == 0 else 1
                ov_days, u_rub, p_rub = calc_outage_financials(est_nights, pts_aff, eco_cfg)
                sev = "critical" if risk >= 35.0 or lr.d_frame >= 0.70 else "high"
                conf = "high" if item["distinct_nights"] >= 2 else "low"
                summary_txt = f"Подозрение на отказ освещения (по 1 снимку; 7 ночей — моделирование): {lr.verdict_ru}"
            else:
                # Хронически тёмный тротуар / парковая дорожка -> Карман 3 (приоритет установки новых опор)
                itype = "chronic_dark"
                est_nights = 1
                pts_aff = 1
                ov_days, u_rub, p_rub = 0, 0.0, 0.0
                sev = "critical" if risk >= 45.0 else ("high" if lr.d_frame >= 0.65 else "medium")
                conf = "medium"
                summary_txt = lr.verdict_ru

            cur = conn.execute(
                """
                INSERT INTO incidents (
                    incident_type, camera_key, site_code, zone_id, jurisdiction, status, severity, confidence,
                    started_at, nights_count, overdue_days, points_affected,
                    risk_score, d_value, u0_value, traffic_value,
                    underpayment_rub, penalty_44fz_rub, after_frame_id, summary, details_json
                )
                VALUES (?, ?, ?, ?, ?, 'open', ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    itype,
                    ckey,
                    c["site_code"],
                    c["zone_id"],
                    c["jurisdiction"],
                    sev,
                    conf,
                    osd.iso_str,
                    est_nights,
                    ov_days,
                    pts_aff,
                    risk,
                    lr.d_frame,
                    lr.u0_img,
                    round(t_norm, 4) if t_norm is not None else 0.0,
                    u_rub,
                    p_rub,
                    item["first_fr"]["id"],
                    summary_txt,
                    json.dumps(
                        {
                            "verdict_code": lr.verdict_code,
                            "explanation": lr.explanation_ru,
                            "regime_reason": item["regime_reason"],
                            "is_simulated_duration": itype == "lamp_outage" and item["distinct_nights"] < 2,
                            "detection_basis": "multi_night_series" if item["distinct_nights"] >= 2 else "single_snapshot_site_context",
                            "mask_source": mask_obj.source if mask_obj else "fallback_bottom55",
                            "mask_coverage": mask_obj.coverage_share if mask_obj else 0.50,
                            "persons_mean": p_mean,
                            "lamp_blobs": lr.lamp_blobs_count,
                            "noise_sigma": lr.noise_sigma,
                            "far_black_share": lr.far_black_share,
                            "clip_darkness_prob": sc.ai_darkness_prob,
                            "modeled_monthly_audit": itype == "lamp_outage",
                        },
                        ensure_ascii=False,
                    ),
                ),
            )
            priority_key = risk + (30.0 if itype == "lamp_outage" else 0.0)
            incident_render_queue.append((priority_key, cur.lastrowid, item))

    # Рендерим топ-30 самых важных ИИ-карточек в data/evidence/ и привязываем к incidents
    incident_render_queue.sort(key=lambda x: x[0], reverse=True)
    rendered_evidence = 0
    for _, inc_id, item in incident_render_queue[:30]:
        c = item["cam"]
        mask_obj = item.get("mask") or segment_walkable_surface(item["med_bgr"])
        audit_obj = FullAiAudit(
            qc=item["med_qc"],
            osd=item["osd"],
            scene=item["scene"],
            mask=mask_obj,
            traffic=item.get("traffic") or TrafficResult(0, 0),
            lighting=item["lighting"],
            final_regime=item["final_regime"],
            regime_reason=item["regime_reason"],
        )
        rel_name = f"inc_{inc_id}_{c['camera_key']}_ai.jpg"
        out_p = evidence_dir / rel_name
        render_ai_diagnostic_card(
            item["med_bgr"],
            audit_obj,
            c["camera_id"],
            c["site_name"],
            c["gost_class"],
            out_p,
        )
        conn.execute("UPDATE incidents SET evidence_after_path = ? WHERE id = ?", (rel_name, inc_id))
        rendered_evidence += 1

    total_dt = time.perf_counter() - t_start
    ms_frame = (total_dt * 1000.0) / max(1, total_frames)
    device_str = "cuda:0" if torch.cuda.is_available() else "cpu"
    conn.execute(
        """
        INSERT INTO pipeline_runs
            (stage, started_at, finished_at, status, frames_processed, cameras_processed, duration_sec, ms_per_frame, device, notes)
        VALUES ('full', datetime('now'), datetime('now'), 'completed', ?, ?, ?, ?, ?, ?)
        """,
        (
            total_frames,
            len(loaded),
            round(total_dt, 2),
            round(ms_frame, 2),
            device_str,
            f"Полный ИИ-аудит (RapidOCR+CLIP+SegFormer+YOLO11n): {len(night_items)} ночных камер, {rendered_evidence} улик",
        ),
    )
    conn.commit()

    # Считаем сводку экономики и статистику по БД
    eco_summary = compute_economics_summary(conn, cfg, jurisdiction="municipal")
    inc_by_type = dict(
        conn.execute("SELECT incident_type, COUNT(*) FROM incidents GROUP BY incident_type").fetchall()
    )
    reg_dist = Counter(x["final_regime"] for x in valid_items)
    top_inc = [
        dict(r)
        for r in conn.execute(
            """
            SELECT id, incident_type, camera_key, site_code, jurisdiction, severity,
                   risk_score, d_value, u0_value, underpayment_rub, penalty_44fz_rub,
                   evidence_after_path, summary
            FROM incidents
            ORDER BY CASE incident_type WHEN 'lamp_outage' THEN 0 WHEN 'chronic_dark' THEN 1 ELSE 2 END,
                     risk_score DESC
            LIMIT 10
            """
        )
    ]
    conn.close()

    report = {
        "duration_sec": round(total_dt, 1),
        "device": device_str,
        "cameras_total": len(loaded),
        "cameras_valid": len(valid_items),
        "cameras_broken": len(broken_items),
        "osd_timestamps_read": osd_found,
        "clock_faults_found": clock_faults,
        "regimes_ai": dict(reg_dist),
        "incidents_by_type": inc_by_type,
        "evidence_cards_saved": rendered_evidence,
        "economics_municipal": {
            "observed_underpayment_rub": eco_summary["pocket1_observed"]["underpayment_rub"],
            "observed_penalty_44fz_rub": eco_summary["pocket1_observed"]["penalty_44fz_rub"],
            "extrapolated_annual_effect_rub": eco_summary["annual_effect_extrapolated_rub"],
            "system_annual_cost_rub": eco_summary["system_cost"]["annual_total_cost_rub"],
            "payback_months": eco_summary["payback_months_extrapolated"],
            "chronic_dark_zones_municipal": eco_summary["pocket3_new_poles"]["chronic_dark_zones_count"],
        },
        "top_10_incidents": top_inc,
    }

    rep_path = PROJECT_ROOT / "data" / "stage2_ai_report.json"
    rep_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("\n=== ИТОГ ШАГА 2 (4 НЕЙРОСЕТИ + ЭКОНОМИКА 44-ФЗ) ===", flush=True)
    print(json.dumps(report, ensure_ascii=False, indent=2), flush=True)
    return report


if __name__ == "__main__":
    run_stage2(samples_per_camera=5)
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)
