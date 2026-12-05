"""Подтверждение инцидента серией кадров ДО уведомления подрядчика (требование 3-й консультации).

Логика: один кадр может обмануть — фары машины, вставшей у камеры, встречный поток, вспышка, автоэкспозиция.
Поэтому перед уведомлением берём серию кадров той же камеры, отбрасываем «засвеченные» (пик яркости или
средняя яркость резко выше медианы серии) и подтверждаем проблему, только если чистых кадров достаточно и
картина стабильна.

В бою: 3 выборки × 5 кадров с шагом 15 с (≈1 мин на ракурс). В пилоте: реальные кадры архивной серии камеры,
уже прогнанные полным ИИ-аудитом (5 кадров через ~3 мин) — без моделирования.
"""

from __future__ import annotations

import statistics
import sqlite3
from typing import Any

from .db import get_cfg


def confirm_camera(conn: sqlite3.Connection, camera_key: str) -> dict[str, Any]:
    c = get_cfg()["confirmation"]
    rows = conn.execute(
        """SELECT id, y_mean, y_p995, regime, is_valid FROM frames
           WHERE camera_key = ? AND processed_stage = 'full' AND y_mean IS NOT NULL ORDER BY tar_offset""",
        (camera_key,),
    ).fetchall()
    base = {
        "plan": f"{c['samples_planned']} выборки × {c['frames_per_sample']} кадров, шаг {c['sample_step_sec']} с",
        "source": "архивная серия камеры (пилот)",
    }
    if not rows:
        return base | {"status": "unconfirmed", "valid": 0, "total": 0, "glare": 0, "frames": [],
                       "note": "Нет обработанных кадров серии — нужна дополнительная выборка"}

    med_p = statistics.median(r["y_p995"] for r in rows)
    med_m = statistics.median(r["y_mean"] for r in rows)
    frames, clean = [], []
    for r in rows:
        reasons = []
        if not r["is_valid"]:
            reasons.append("кадр некачественный")
        if r["y_p995"] - med_p > float(c["glare_p995_jump"]):
            reasons.append("засвет: пик яркости (фары/вспышка)")
        if med_m > 0 and abs(r["y_mean"] - med_m) / med_m > float(c["glare_mean_jump_ratio"]):
            reasons.append("скачок средней яркости (фары/автоэкспозиция)")
        frames.append({"frame_id": r["id"], "y_mean": round(r["y_mean"], 3), "y_p995": round(r["y_p995"], 3),
                       "regime": r["regime"], "excluded": bool(reasons), "reason": "; ".join(reasons) or None})
        if not reasons:
            clean.append(r["y_mean"])

    glare = sum(1 for f in frames if f["reason"] and ("засвет" in f["reason"] or "скачок" in f["reason"]))
    cv = (statistics.pstdev(clean) / statistics.mean(clean)) if len(clean) > 1 and statistics.mean(clean) > 0 else 0.0
    ok = len(clean) >= int(c["min_valid_frames"]) and cv <= float(c["stable_mean_cv_max"])
    if ok:
        note = f"Подтверждено: {len(clean)} из {len(rows)} кадров показывают одну картину"
        if glare:
            note += f"; исключено засветов (фары/вспышки): {glare}"
    elif len(clean) < int(c["min_valid_frames"]):
        note = f"Мало чистых кадров ({len(clean)} из {len(rows)}) — повторная выборка, уведомление не отправляется"
    else:
        note = f"Картина нестабильна (разброс {cv:.0%}) — повторная выборка, уведомление не отправляется"
    return base | {"status": "confirmed" if ok else "unconfirmed", "valid": len(clean), "total": len(rows),
                   "glare": glare, "cv": round(cv, 3), "frames": frames, "note": note}
