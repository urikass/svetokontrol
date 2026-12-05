"""Ядро определения недостатка освещения БЕЗ датчика люменов.

Реализует 4 физически корректных метода (см. docs/METRICS.md и Светоконтроль_полный_план_КантКод.docx):
  1. Равномерность U0 = Emin / E_mean в линейной яркости (инвариантна к автоэкспозиции).
  2. Ровная темнота без фонарей: оценка цифрового шума (зерна) + отсутствие ярких пятен (lamp_blobs == 0).
  3. Перепроверка ИК-камер («эффект фонарика»): спад яркости на дальнем плане + проверка горящих опор.
  4. Медианный композит серии кадров (стирает проезжающие машины и фары).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

import cv2
import numpy as np


@dataclass
class FrameQC:
    is_valid: bool
    fault_flags: list[str]
    chroma: float
    y_mean: float
    y_p15: float
    y_p50: float
    y_p995: float
    laplacian_var: float
    dhash: str
    regime: str  # day | night_color | night_ir | invalid
    is_ir: bool


@dataclass
class LightingResult:
    regime: str
    is_ir: bool
    e_mean: float
    e_min: float
    u0_img: float
    u0_norm: float
    dark_share: float
    lamp_blobs_count: int
    lamp_blobs: list[dict[str, Any]]
    noise_sigma: float
    far_near_ratio: float
    far_black_share: float
    ir_flashlight_effect: bool
    ir_has_working_lights: bool
    flat_zero_light: bool
    d_frame: float
    verdict_code: str
    verdict_ru: str
    explanation_ru: str
    extra: dict[str, Any] = field(default_factory=dict)


def srgb_to_linear(y_srgb: np.ndarray) -> np.ndarray:
    """Снятие sRGB-гаммы для физически корректного отношения яркостей U0."""
    return np.where(
        y_srgb <= 0.04045,
        y_srgb / 12.92,
        np.power(np.clip((y_srgb + 0.055) / 1.055, 0.0, 1.0), 2.4),
    )


def compute_y_srgb(bgr: np.ndarray) -> np.ndarray:
    """Яркость Y' в диапазоне [0, 1] из BGR uint8."""
    b = bgr[:, :, 0].astype(np.float32) * (0.0722 / 255.0)
    g = bgr[:, :, 1].astype(np.float32) * (0.7152 / 255.0)
    r = bgr[:, :, 2].astype(np.float32) * (0.2126 / 255.0)
    return np.clip(r + g + b, 0.0, 1.0)


def compute_dhash(bgr: np.ndarray) -> str:
    """64-битный перцептивный dHash (16 hex-символов)."""
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    small = cv2.resize(gray, (9, 8), interpolation=cv2.INTER_AREA)
    diff = small[:, 1:] > small[:, :-1]
    bits = 0
    for val in diff.flatten():
        bits = (bits << 1) | int(val)
    return f"{bits:016x}"


def dhash_hamming(h1: str, h2: str) -> int:
    return (int(h1, 16) ^ int(h2, 16)).bit_count()


def check_frame_qc(bgr: np.ndarray | None, file_size: int, cfg: dict) -> FrameQC:
    qc_cfg = cfg["qc"]
    reg_cfg = cfg["regime"]

    if bgr is None or file_size < qc_cfg["min_file_bytes"]:
        return FrameQC(
            is_valid=False,
            fault_flags=["no_signal"],
            chroma=0.0,
            y_mean=0.0,
            y_p15=0.0,
            y_p50=0.0,
            y_p995=0.0,
            laplacian_var=0.0,
            dhash="0" * 16,
            regime="invalid",
            is_ir=False,
        )

    y = compute_y_srgb(bgr)
    y_mean = float(y.mean())
    y_std = float(y.std())
    y_p15, y_p50, y_p995 = [float(v) for v in np.percentile(y, [15, 50, 99.5])]

    # Хроматичность в шкале 0..255 (для ИК почти 0)
    bf = bgr[:, :, 0].astype(np.float32)
    gf = bgr[:, :, 1].astype(np.float32)
    rf = bgr[:, :, 2].astype(np.float32)
    chroma = float(np.mean(np.abs(rf - gf) + np.abs(gf - bf)) * 0.5)

    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    lap_var = float(cv2.Laplacian(gray, cv2.CV_32F).var())
    dhash = compute_dhash(bgr)

    faults: list[str] = []
    if y_mean < qc_cfg["black_mean_max"] and y_std < qc_cfg["black_std_max"]:
        faults.append("black")
    if y_mean > qc_cfg["blank_mean_min"]:
        faults.append("blank")

    if faults:
        return FrameQC(
            is_valid=False,
            fault_flags=faults,
            chroma=chroma,
            y_mean=y_mean,
            y_p15=y_p15,
            y_p50=y_p50,
            y_p995=y_p995,
            laplacian_var=lap_var,
            dhash=dhash,
            regime="invalid",
            is_ir=False,
        )

    is_ir = chroma < reg_cfg["ir_chroma_max"]
    # Верхние 25% кадра (небо): на рассвете/закате больше половины верха светлое (P50 >= 0.32),
    # а ночью даже при 20 ярких фонарях медиана верха остаётся тёмной!
    h_img = y.shape[0]
    top_band = y[: max(1, int(h_img * 0.28)), :]
    top_p50 = float(np.percentile(top_band, 50))
    bright_sky = top_p50 >= 0.32

    if is_ir:
        # Даже если камера осталась в ИК на рассвете со светлым небом — не путаем с ночью
        regime = "day" if (bright_sky and y_p50 >= 0.22) else "night_ir"
    else:
        is_night = (not bright_sky) and (
            (y_p50 < reg_cfg["night_p50_max"]) or (y_p15 < 0.045 and y_mean < 0.45)
        )
        regime = "night_color" if is_night else "day"

    return FrameQC(
        is_valid=True,
        fault_flags=[],
        chroma=chroma,
        y_mean=y_mean,
        y_p15=y_p15,
        y_p50=y_p50,
        y_p995=y_p995,
        laplacian_var=lap_var,
        dhash=dhash,
        regime=regime,
        is_ir=is_ir,
    )


def build_median_composite(frames_bgr: list[np.ndarray]) -> tuple[np.ndarray, int, float]:
    """Попиксельная медиана по серии кадров: стирает проезжающие машины и фары.
    Возвращает (median_bgr, индекс кадра с макс. отличием от медианы, max_diff_score).
    """
    if len(frames_bgr) == 1:
        return frames_bgr[0].copy(), 0, 0.0
    stack = np.stack(frames_bgr, axis=0)
    med = np.median(stack, axis=0).astype(np.uint8)
    diffs = [float(np.mean(np.abs(f.astype(np.float32) - med.astype(np.float32)))) for f in frames_bgr]
    max_idx = int(np.argmax(diffs))
    return med, max_idx, diffs[max_idx]


def _osd_exclusion_mask(h: int, w: int) -> np.ndarray:
    """Маска, исключающая углы со штампами OSD (чтобы белый текст даты не считался фонарём)."""
    mask = np.ones((h, w), dtype=np.uint8)
    # Компактные углы для OSD (не перекрываем центр верха, где бывают уличные фонари!)
    top_h = int(h * 0.07)
    bot_y = int(h * 0.92)
    mask[:top_h, : int(w * 0.36)] = 0
    mask[:top_h, int(w * 0.72) :] = 0
    mask[bot_y:, : int(w * 0.36)] = 0
    mask[bot_y:, int(w * 0.72) :] = 0
    return mask


def detect_lamp_blobs(y_srgb: np.ndarray, cfg: dict) -> list[dict[str, Any]]:
    """Поиск видимых горящих плафонов и ярких источников света (исключая зоны OSD и просветы неба)."""
    m_cfg = cfg["metrics"]
    h, w = y_srgb.shape
    osd_ok = _osd_exclusion_mask(h, w)
    # Плафоны и ореолы обычно в верхних 80% кадра
    bright = ((y_srgb >= m_cfg["blob_y_min"]) & (osd_ok > 0)).astype(np.uint8)
    bright[int(h * 0.85) :, :] = 0

    num_labels, _, stats, centroids = cv2.connectedComponentsWithStats(bright, connectivity=8)
    blobs: list[dict[str, Any]] = []
    min_a = m_cfg["blob_area_min_px"]
    max_a = m_cfg["blob_area_max_px"]

    for i in range(1, num_labels):
        area = int(stats[i, cv2.CC_STAT_AREA])
        if area < min_a or area > max_a:
            continue
        x0 = int(stats[i, cv2.CC_STAT_LEFT])
        y0 = int(stats[i, cv2.CC_STAT_TOP])
        bw = int(stats[i, cv2.CC_STAT_WIDTH])
        bh = int(stats[i, cv2.CC_STAT_HEIGHT])
        aspect = min(bw, bh) / max(1, max(bw, bh))
        fill = area / max(1, bw * bh)
        # Отсекаем тонкие штрихи текста/водяных знаков (у реального плафона плотная форма и мягкий ореол)
        if aspect < 0.30 or fill < 0.35:
            continue

        # Проверка окружения: настоящий ночной фонарь окружён тёмным фоном, но имеет яркий ореол (гало)
        pad = max(12, int(max(bw, bh) * 0.8))
        rx0, ry0 = max(0, x0 - pad), max(0, y0 - pad)
        rx1, ry1 = min(w, x0 + bw + pad), min(h, y0 + bh + pad)
        ring = y_srgb[ry0:ry1, rx0:rx1]
        ring_dark_p30 = float(np.percentile(ring, 30))
        ring_halo_p85 = float(np.percentile(ring, 85))
        if ring_dark_p30 > 0.42 or ring_halo_p85 < 0.35:
            continue

        cx, cy = float(centroids[i][0]), float(centroids[i][1])
        blobs.append(
            {
                "x": round(cx / w, 4),
                "y": round(cy / h, 4),
                "px": int(cx),
                "py": int(cy),
                "area": area,
                "radius": int(max(6, np.sqrt(area / np.pi) + 4)),
            }
        )
    return blobs


def estimate_sensor_noise(bgr: np.ndarray, roi_mask: np.ndarray) -> float:
    """Оценка цифрового зерна (шума матрицы) по методу Immerkaer на гладких участках ROI.
    Возвращает sigma в шкале 0..255. При выкрученном Gain/ISO в темноте заметно растёт.
    """
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY).astype(np.float32)
    kernel = np.array([[1, -2, 1], [-2, 4, -2], [1, -2, 1]], dtype=np.float32)
    conv = np.abs(cv2.filter2D(gray, cv2.CV_32F, kernel))

    # Берём только самые гладкие участки внутри ROI (нижние 20% по градиенту), чтобы не путать текстуру травы/плитки с шумом
    gx = cv2.Sobel(gray, cv2.CV_32F, 1, 0, ksize=3)
    gy = cv2.Sobel(gray, cv2.CV_32F, 0, 1, ksize=3)
    grad = np.hypot(gx, gy)

    roi_bool = roi_mask > 0
    if int(roi_bool.sum()) < 100:
        return 0.0
    grad_vals = grad[roi_bool]
    thr = float(np.percentile(grad_vals, 20))
    smooth = roi_bool & (grad <= max(thr, 1.0))
    if int(smooth.sum()) < 50:
        smooth = roi_bool

    sigma = float(np.mean(conv[smooth]) * np.sqrt(np.pi / 2.0) / 6.0)
    return round(sigma, 3)


def polygon_to_mask(h: int, w: int, polygon_norm: list[list[float]]) -> np.ndarray:
    pts = np.array([[int(x * w), int(y * h)] for x, y in polygon_norm], dtype=np.int32)
    mask = np.zeros((h, w), dtype=np.uint8)
    cv2.fillPoly(mask, [pts], 1)
    return mask


def analyze_lighting(
    bgr: np.ndarray,
    qc: FrameQC,
    cfg: dict,
    gost_class: str = "P4",
    polygon_norm: list[list[float]] | None = None,
    roi_mask: np.ndarray | None = None,
    regime_override: str | None = None,
    mask_source: str = "segformer",
) -> LightingResult:
    """Полный анализ освещённости зоны на ночном кадре (цветном или ИК).
    Если передан roi_mask (например, от нейросети SegFormer без крыш и машин),
    расчёт U0 и dark_share выполняется строго по пикселям тротуара/дороги!
    """
    h, w = bgr.shape[:2]
    y_srgb = compute_y_srgb(bgr)
    lin_l = srgb_to_linear(y_srgb)

    if roi_mask is not None:
        roi = (roi_mask > 0).astype(np.uint8)
        if roi.shape[:2] != (h, w):
            roi = cv2.resize(roi, (w, h), interpolation=cv2.INTER_NEAREST)
    else:
        if polygon_norm is None:
            polygon_norm = [[0.03, 0.45], [0.97, 0.45], [0.97, 0.94], [0.03, 0.94]]
        roi = polygon_to_mask(h, w, polygon_norm)

    effective_regime = regime_override or qc.regime
    effective_is_ir = qc.is_ir if effective_regime != "day" else False

    m_cfg = cfg["metrics"]
    valid_px = (roi > 0) & (y_srgb <= m_cfg["luminaire_clip_y"])
    vals = lin_l[valid_px]
    if vals.size < 50:
        vals = lin_l[roi > 0]

    blobs = detect_lamp_blobs(y_srgb, cfg)

    # Защита от ДОЖДЯ / мокрого асфальта (зеркальные блики фонарей на мокрой дороге
    # завышают среднюю яркость и роняют U0 — работает даже если столбы выше верхнего края кадра!)
    p5, p10, p50, p85, p90, p95 = (
        [float(v) for v in np.percentile(vals, [5, 10, 50, 85, 90, 95])]
        if vals.size
        else [0.0, 0.0, 0.0, 0.0, 0.0, 0.0]
    )
    wet_glare_ratio = p95 / max(p50, 1e-4)
    specular_share = float(np.mean(vals > 0.35)) if vals.size else 0.0
    # Фильтр мокрого асфальта срабатывает на реально освещённых дорогах (p50 >= 0.045),
    # чтобы не маскировать по-настоящему тёмные дворы/площади с одним ярким углом
    is_wet_asphalt = (
        effective_regime != "day"
        and wet_glare_ratio >= 5.0
        and specular_share >= 0.025
        and p50 >= 0.045
    )

    # При мокром асфальте отбрасываем верхние 15% зеркальных бликов и берём устойчивый p10 вместо краевой тени p5
    if is_wet_asphalt and vals.size >= 100:
        trimmed = vals[vals <= p85]
        e_mean = float(np.mean(trimmed)) if trimmed.size else float(np.mean(vals))
        e_min = p10
    else:
        e_mean = float(np.mean(vals)) if vals.size else 0.0
        e_min = p5

    u0_img = float(np.clip(e_min / max(e_mean, 1e-6), 0.0, 1.0))
    dark_share = float(np.mean(vals < (m_cfg["dark_pixel_ratio"] * e_mean))) if vals.size else 1.0

    gost_info = cfg["gost"].get(gost_class, cfg["gost"]["P4"])
    u0_norm = float(gost_info["u0_min"])

    noise_sigma = estimate_sensor_noise(bgr, roi)

    # Анализ дальнего плана vs ближнего плана («эффект фонарика» для ИК-камер)
    far_band = lin_l[int(h * 0.30) : int(h * 0.56), int(w * 0.05) : int(w * 0.95)]
    near_band = lin_l[int(h * 0.68) : int(h * 0.92), int(w * 0.05) : int(w * 0.95)]
    far_mean = float(np.mean(far_band)) if far_band.size else 0.0
    near_mean = float(np.mean(near_band)) if near_band.size else 0.0
    far_near_ratio = float(far_mean / max(near_mean, 1e-5))
    far_black_share = float(np.mean(far_band < 0.012)) if far_band.size else 1.0

    # 1) Перепроверка ИК-режима (ИК != отсутствие света!)
    # «Эффект фонарика» фиксируем ТОЛЬКО когда дальний план реально темнее ближнего (far_near_ratio <= 0.55)
    ir_flashlight_effect = False
    ir_has_working_lights = False
    if effective_is_ir:
        if len(blobs) == 0 and far_near_ratio <= 0.55 and (far_black_share >= 0.40 or far_near_ratio <= 0.35):
            ir_flashlight_effect = True
        elif len(blobs) >= 1 and far_black_share < 0.40 and u0_img >= u0_norm * 0.75:
            ir_has_working_lights = True

    # 2) Признак «ровной темноты без фонарей» (0 опор + реально темно; текстуру травы при светлом дальнем плане не считаем шумом темноты!)
    flat_zero_light = (
        len(blobs) == 0
        and (
            (e_mean < 0.022)
            or (e_mean < 0.045 and noise_sigma >= 2.4 and far_black_share >= 0.35)
            or (far_black_share >= 0.55 and e_mean < 0.045)
        )
    )

    # 3) Итоговый дефицит света D_frame (0..1) по обновлённой формуле METRICS.md
    w_cfg = cfg["deficit_weights"]
    ir_unlit = 1.0 if (effective_is_ir and len(blobs) == 0 and not ir_has_working_lights) else 0.0
    u0_term = max(0.0, 1.0 - (u0_img / max(u0_norm, 0.05)))
    ds_term = max(0.0, (dark_share - w_cfg["dark_share_baseline"]) / (1.0 - w_cfg["dark_share_baseline"]))
    d_base = w_cfg["ir_unlit"] * ir_unlit + w_cfg["u0"] * u0_term + w_cfg["dark_share"] * ds_term

    if flat_zero_light or ir_flashlight_effect:
        d_base = max(d_base, 0.72)
    d_frame = float(np.clip(d_base, 0.0, 1.0))

    # 4) Человекочитаемый вердикт для жюри и дашборда
    frame_p85 = float(np.percentile(lin_l[int(h * 0.12) : int(h * 0.92), :], 85))
    if effective_regime == "day":
        verdict_code = "day"
        verdict_ru = "Дневной кадр (ночной аудит не применяется)"
        explanation_ru = "На кадре дневное естественное освещение."
    elif mask_source == "lawn_park_scene" and far_black_share < 0.28 and (len(blobs) >= 1 or frame_p85 >= 0.18):
        verdict_code = "lawn_skip_need_day_mask"
        verdict_ru = "ПРОПУСК: в кадре газон/парк (нужна дневная маска дорожки)"
        explanation_ru = (
            f"Газон и растительность исключены из тревог (чернота вдали всего {far_black_share*100:.0f}%, "
            f"видимых опор: {len(blobs)}). Для оценки парковой дорожки нужен дневной эталон зоны."
        )
        d_frame = round(min(d_frame, 0.25), 4)
    elif effective_is_ir and ir_has_working_lights:
        verdict_code = "ir_ok_lights_working"
        verdict_ru = "ИК перепроверен: фонари ГОРЯТ (норма)"
        explanation_ru = (
            f"Камера в ИК, но перепроверка показала {len(blobs)} горящих опор и свет на дальнем плане "
            f"(U0={u0_img:.2f} при норме {u0_norm:.2f}). Ложная тревога подавлена."
        )
    elif effective_is_ir and ir_flashlight_effect:
        verdict_code = "ir_zero_light_flashlight"
        verdict_ru = "ДЕФИЦИТ (ИК): света 0 — эффект фонарика"
        explanation_ru = (
            f"0 горящих опор; дальний план обрывается в черноту ({far_black_share*100:.0f}% чёрного, "
            f"отношение дальний/ближний={far_near_ratio:.2f}). Освещает только ближняя ИК-подсветка камеры."
        )
    elif flat_zero_light:
        verdict_code = "flat_zero_light"
        verdict_ru = "ДЕФИЦИТ (ИК): темнота на покрытии" if effective_is_ir else "ДЕФИЦИТ: нет фонарей (темнота / шум)"
        explanation_ru = (
            f"Низкая линейная яркость покрытия (E={e_mean:.3f}), чернота вдали {far_black_share*100:.0f}%, "
            f"шум матрицы={noise_sigma:.2f}, видимых опор в ракурсе: {len(blobs)}."
        )
    elif u0_img < u0_norm and dark_share >= 0.30:
        verdict_code = "uniformity_drop"
        verdict_ru = f"ДЕФИЦИТ: провал равномерности (U0={u0_img:.2f} < {u0_norm:.2f})"
        explanation_ru = (
            f"На тротуаре контрастные тёмные провалы: U0={u0_img:.2f} ниже ГОСТ ({u0_norm:.2f}), "
            f"доля тёмных участков {dark_share*100:.0f}%. Автоэкспозиция не скрывает провал."
        )
    elif d_frame >= 0.50:
        verdict_code = "chronic_dark"
        verdict_ru = "ДЕФИЦИТ ОСВЕЩЕНИЯ"
        explanation_ru = f"Высокий индекс дефицита D={d_frame:.2f} (U0={u0_img:.2f}, провалы {dark_share*100:.0f}%)."
    else:
        verdict_code = "ok_lit"
        verdict_ru = "НОРМА: освещение достаточное и ровное"
        explanation_ru = (
            f"Равномерность U0={u0_img:.2f} (норма {u0_norm:.2f}), видимых опор: {len(blobs)}, "
            f"доля тёмных провалов {dark_share*100:.0f}%, шум={noise_sigma:.2f}."
        )

    wet_note = " (обнаружен мокрый асфальт — зеркальные блики отфильтрованы)" if is_wet_asphalt else ""
    return LightingResult(
        regime=effective_regime,
        is_ir=effective_is_ir,
        e_mean=round(e_mean, 5),
        e_min=round(e_min, 5),
        u0_img=round(u0_img, 4),
        u0_norm=u0_norm,
        dark_share=round(dark_share, 4),
        lamp_blobs_count=len(blobs),
        lamp_blobs=blobs,
        noise_sigma=noise_sigma,
        far_near_ratio=round(far_near_ratio, 4),
        far_black_share=round(far_black_share, 4),
        ir_flashlight_effect=ir_flashlight_effect,
        ir_has_working_lights=ir_has_working_lights,
        flat_zero_light=flat_zero_light,
        d_frame=round(d_frame, 4),
        verdict_code=verdict_code,
        verdict_ru=verdict_ru,
        explanation_ru=explanation_ru + wet_note,
        extra={
            "far_mean": round(far_mean, 5),
            "near_mean": round(near_mean, 5),
            "is_wet_asphalt": is_wet_asphalt,
            "wet_glare_ratio": round(wet_glare_ratio, 2),
        },
    )
