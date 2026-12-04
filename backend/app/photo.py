"""Живая проверка любого фото (жюри / группа «Освещение города»): 4 локальные нейросети или быстрый OpenCV-режим,
+ опционально GigaChat Vision (если задан GIGACHAT_CREDENTIALS)."""

from __future__ import annotations

import datetime as dt
import json
import pathlib
import re
import sqlite3
import threading
from typing import Any

from .db import get_cfg, path_from_cfg
from . import gigachat

_LOCK = threading.Lock()
_AI_OK: bool | None = None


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


def check(conn: sqlite3.Connection, filename: str, data: bytes, gost_class: str, mode: str, use_gigachat: bool) -> dict[str, Any]:
    from ml.check_photo import read_image_unicode
    from ml.lighting_core import analyze_lighting, check_frame_qc
    from ml.run_demo_audit import render_diagnostic_card

    cfg = get_cfg()
    up = path_from_cfg("uploads_dir", "data/uploads")
    out_dir = path_from_cfg("checks_dir", "data/checks")
    stamp = dt.datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    src = up / f"{stamp}_{_safe(filename)}"
    src.write_bytes(data)
    bgr, size = read_image_unicode(src, int(cfg["pipeline"]["work_width"]))
    if bgr is None:
        raise ValueError("Не удалось декодировать изображение")
    card = out_dir / f"{stamp}_card.jpg"
    use_ai = mode == "ai" and ai_available()
    result: dict[str, Any] = {"mode": "ai" if use_ai else "fast", "gost_class": gost_class, "filename": filename}

    with _LOCK:
        if use_ai:
            from ml.ai_pipeline import render_ai_diagnostic_card, run_full_ai_audit
            audit = run_full_ai_audit(bgr, size, cfg, gost_class=gost_class)
            res = audit.lighting
            render_ai_diagnostic_card(bgr, audit, "Загруженное фото", filename, gost_class, card)
            result.update({
                "regime": audit.final_regime, "regime_reason": audit.regime_reason,
                "osd_time": audit.osd.iso_str, "mask_source": audit.mask.source,
                "mask_coverage": audit.mask.coverage_share, "persons": audit.traffic.persons_count,
                "vehicles": audit.traffic.vehicles_count, "qc_valid": audit.qc.is_valid, "qc_flags": audit.qc.fault_flags,
                "clip_night_prob": round(float(audit.scene.night_prob), 3),
            })
        else:
            qc = check_frame_qc(bgr, size, cfg)
            res = analyze_lighting(bgr, qc, cfg, gost_class=gost_class)
            render_diagnostic_card(bgr, res, "Загруженное фото", filename, gost_class, card)
            result.update({"regime": res.regime, "qc_valid": qc.is_valid, "qc_flags": qc.fault_flags})

    result.update({
        "verdict_code": res.verdict_code, "verdict_ru": res.verdict_ru, "explanation_ru": res.explanation_ru,
        "u0_img": round(res.u0_img, 3), "u0_norm": res.u0_norm, "dark_share": round(res.dark_share, 3),
        "lamp_blobs": res.lamp_blobs_count, "d_frame": round(res.d_frame, 3), "is_ir": res.is_ir,
        "far_black_share": round(res.far_black_share, 3), "noise_sigma": round(res.noise_sigma, 3),
        "card_url": f"/api/v1/checks/{card.name}",
    })

    result["gigachat"] = {"available": gigachat.available(), "used": False}
    if use_gigachat and gigachat.available() and cfg["gigachat"].get("use_for_disputed_vision", True):
        try:
            fid = gigachat.upload_image(src)
            v = gigachat.chat_json(gigachat.PHOTO_SYSTEM, "Оцени освещение на этом фото.", attachments=[fid] if fid else None)
            result["gigachat"] = {"available": True, "used": True, "verdict": v}
        except Exception as e:
            result["gigachat"] = {"available": True, "used": False, "error": e.__class__.__name__}

    cur = conn.execute(
        "INSERT INTO photo_checks (original_name, mode, gost_class, verdict_code, verdict_ru, result_json, card_path) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (filename, result["mode"], gost_class, res.verdict_code, res.verdict_ru, json.dumps(result, ensure_ascii=False, default=str), card.name),
    )
    conn.commit()
    result["id"] = cur.lastrowid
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
