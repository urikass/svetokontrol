"""Единый ИИ-конвейер «Светоконтроля» (4 локальные нейросети + физика ГОСТ):
  1. RapidOCR      — читает реальное время со штампа OSD + высота солнца (astral)
  2. CLIP          — семантически определяет Ночь / Сумерки / День и темноту сцены
  3. SegFormer     — вырезает попиксельно ТОЛЬКО тротуар, плитку и дорогу (без крыш, будок, стен)
  4. YOLO11n       — считает обезличенных пешеходов (152-ФЗ) и вычитает машины из маски света
"""

from __future__ import annotations

import pathlib
from dataclasses import dataclass

import cv2
import numpy as np
from PIL import Image, ImageDraw

from .lighting_core import (
    FrameQC,
    LightingResult,
    analyze_lighting,
    check_frame_qc,
    compute_y_srgb,
    srgb_to_linear,
)
from .masks import MaskResult, segment_walkable_surface
from .ocr_osd import OsdResult, read_osd_from_bgr
from .run_demo_audit import _load_font
from .scene_ai import SceneAiResult, classify_scene_clip
from .traffic import TrafficResult, detect_persons_and_vehicles


@dataclass
class FullAiAudit:
    qc: FrameQC
    osd: OsdResult
    scene: SceneAiResult
    mask: MaskResult
    traffic: TrafficResult
    lighting: LightingResult
    final_regime: str
    regime_reason: str


def _resolve_regime(qc: FrameQC, osd: OsdResult, scene: SceneAiResult) -> tuple[str, str]:
    """Объединяет показания RapidOCR+astral, CLIP и хроматичности ИК.
    Приоритет:
      1) Если штамп OSD валиден (не 2000 год) и солнце однозначно ночью (<= -6°), это НОЧЬ.
      2) Если штампа нет или он в сумерках/сломан — решающее слово у нейросети CLIP!
      3) Если CLIP уверенно видит ночь (night_prob >= 0.55) даже при сбитом штампе — это НОЧЬ.
    """
    is_ir = qc.is_ir
    night_label = "night_ir" if is_ir else "night_color"

    # 1. Явная ночь по достоверному OSD-штампу и положению солнца
    if osd.parsed_dt is not None and not osd.clock_fault and osd.sun_period == "night":
        return night_label, f"OSD {osd.parsed_dt.strftime('%H:%M')} (солнце {osd.sun_elevation_deg}°) + CLIP ночь {scene.night_prob*100:.0f}%"

    # 2. Явный день по достоверному OSD, если только CLIP не кричит о 95% ночи (значит часы сбиты!)
    if osd.parsed_dt is not None and not osd.clock_fault and osd.sun_period == "day":
        if scene.night_prob >= 0.85:
            return night_label, f"CLIP ночь {scene.night_prob*100:.0f}% (вероятно сбит часовой пояс OSD {osd.parsed_dt.strftime('%H:%M')})"
        return "day", f"OSD {osd.parsed_dt.strftime('%H:%M')} (солнце {osd.sun_elevation_deg}°) + CLIP день {scene.day_prob*100:.0f}%"

    # 3. Штампа нет / сумерки / сбит год → доверяем нейросети CLIP
    if scene.scene_period == "night" or scene.night_prob >= 0.52:
        return night_label, f"CLIP: ночь {scene.night_prob*100:.0f}%"
    return "day", f"CLIP: {scene.scene_period} (день {scene.day_prob*100:.0f}%, сумерки {scene.twilight_prob*100:.0f}%)"


def run_full_ai_audit(
    bgr: np.ndarray,
    file_size: int,
    cfg: dict,
    gost_class: str = "P4",
    osd_bgr: np.ndarray | None = None,
) -> FullAiAudit:
    """Прогоняет один кадр через все 4 нейросети + физику освещённости."""
    qc = check_frame_qc(bgr, file_size, cfg)
    osd = read_osd_from_bgr(osd_bgr if osd_bgr is not None else bgr, cfg)
    scene = classify_scene_clip(bgr, is_ir=qc.is_ir)
    final_regime, regime_reason = _resolve_regime(qc, osd, scene)

    # Сегментация тротуара/дороги нейросетью SegFormer
    mask = segment_walkable_surface(bgr)

    # Детекция людей и машин нейросетью YOLO11n
    traffic = detect_persons_and_vehicles(bgr, cfg)

    # Вычитаем припаркованные машины из маски покрытия, чтобы фары/капоты не портили U0!
    clean_mask = mask.ground_mask.copy()
    for x1, y1, x2, y2, _ in traffic.vehicle_boxes:
        clean_mask[max(0, y1) : y2, max(0, x1) : x2] = 0
    if int(clean_mask.sum()) < 200:
        clean_mask = mask.ground_mask

    lighting = analyze_lighting(
        bgr,
        qc,
        cfg,
        gost_class=gost_class,
        roi_mask=clean_mask,
        regime_override=final_regime,
        mask_source=mask.source,
    )

    # Предфильтр пригодности камеры: при паутине/мутном куполе/ветках перед объективом
    # НЕ обвиняем подрядчика по свету — отправляем камеру в ведомость ТО АПК «Безопасный город»!
    if final_regime in ("night_color", "night_ir") and scene.lens_fault_code:
        if scene.lens_fault_code not in qc.fault_flags:
            qc.fault_flags.append(scene.lens_fault_code)
        lighting.verdict_code = "camera_fault"
        lighting.verdict_ru = f"ТО КАМЕРЫ (АПК «БГ»): {scene.lens_fault_ru}"
        lighting.explanation_ru = (
            "Контроль освещения невозможен из-за загрязнения/перекрытия объектива. "
            "Камера исключена из оценки света и направлена в ведомость обслуживания АПК «Безопасный город»."
        )
        lighting.d_frame = 0.0
        lighting.extra["camera_fault_code"] = scene.lens_fault_code
        lighting.extra["camera_fault_ru"] = scene.lens_fault_ru

    return FullAiAudit(
        qc=qc,
        osd=osd,
        scene=scene,
        mask=MaskResult(
            ground_mask=clean_mask,
            source=mask.source,
            coverage_share=round(float(clean_mask.mean()), 4),
            class_shares=mask.class_shares,
        ),
        traffic=traffic,
        lighting=lighting,
        final_regime=final_regime,
        regime_reason=regime_reason,
    )


def render_ai_diagnostic_card(
    bgr: np.ndarray,
    audit: FullAiAudit,
    cam_id: str,
    site_name: str,
    gost_class: str,
    out_path: pathlib.Path,
) -> None:
    """Рисует профессиональную ИИ-карточку: контур SegFormer, боксы YOLO, круги фонарей, тепловая карта + вердикт."""
    h, w = bgr.shape[:2]
    target_w = 640
    target_h = max(1, int(round(h * (target_w / float(w)))))
    left_bgr = cv2.resize(bgr, (target_w, target_h), interpolation=cv2.INTER_AREA)
    mask_resized = cv2.resize(audit.mask.ground_mask, (target_w, target_h), interpolation=cv2.INTER_NEAREST)

    # Полупрозрачная зелёная заливка + яркий контур сегментации SegFormer (тротуар/дорога без крыш и будок!)
    overlay = left_bgr.copy()
    overlay[mask_resized > 0] = (
        overlay[mask_resized > 0].astype(np.float32) * 0.78 + np.array([60, 210, 100], dtype=np.float32) * 0.22
    ).astype(np.uint8)
    left_bgr = overlay
    contours, _ = cv2.findContours(mask_resized, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(left_bgr, contours, -1, (80, 240, 120), 2)

    # Рисуем обнаруженные фонари (оранжевые круги)
    res = audit.lighting
    for b in res.lamp_blobs:
        cx = int(b["x"] * target_w)
        cy = int(b["y"] * target_h)
        cv2.circle(left_bgr, (cx, cy), max(7, int(b["radius"] * target_w / w)), (0, 180, 255), 2)

    # Рисуем пешеходов YOLO (голубые рамки) и исключённые авто (серые пунктиры)
    sx, sy = target_w / float(w), target_h / float(h)
    for x1, y1, x2, y2, _ in audit.traffic.person_boxes:
        cv2.rectangle(left_bgr, (int(x1 * sx), int(y1 * sy)), (int(x2 * sx), int(y2 * sy)), (255, 220, 0), 2)
    for x1, y1, x2, y2, _ in audit.traffic.vehicle_boxes:
        cv2.rectangle(left_bgr, (int(x1 * sx), int(y1 * sy)), (int(x2 * sx), int(y2 * sy)), (140, 140, 255), 1)

    # Правая панель — тепловая карта линейной яркости строго внутри маски SegFormer
    y_srgb = compute_y_srgb(cv2.resize(bgr, (target_w, target_h), interpolation=cv2.INTER_AREA))
    lin = srgb_to_linear(y_srgb)
    hi = max(float(np.percentile(lin, 98)), 0.05)
    norm_u8 = np.clip((lin / hi) * 255.0, 0, 255).astype(np.uint8)
    heat_bgr = cv2.applyColorMap(norm_u8, cv2.COLORMAP_INFERNO)
    heat_dim = (heat_bgr.astype(np.float32) * 0.35).astype(np.uint8)
    right_bgr = np.where(mask_resized[:, :, None] > 0, heat_bgr, heat_dim)
    cv2.drawContours(right_bgr, contours, -1, (255, 255, 255), 2)

    # Компоновка карточки в Pillow
    pad = 12
    header_h = 46
    footer_h = 158
    canvas_w = target_w * 2 + pad * 3
    canvas_h = header_h + target_h + footer_h + pad * 2
    canvas = Image.new("RGB", (canvas_w, canvas_h), (15, 23, 42))
    draw = ImageDraw.Draw(canvas)

    f_bold = _load_font(16, bold=True)
    f_sub = _load_font(14, bold=False)
    f_small = _load_font(13, bold=False)

    is_ok = res.verdict_code in ("ok_lit", "ir_ok_lights_working", "day", "lawn_skip_need_day_mask")
    if res.verdict_code == "camera_fault":
        badge_bg = (180, 83, 9)  # янтарный: заявка на ТО камеры АПК «БГ», не подрядчик по свету
    else:
        badge_bg = (22, 101, 52) if is_ok else (185, 28, 28)

    short_site = site_name if len(site_name) <= 22 else site_name[:21] + "…"
    draw.text((pad, 12), f"{cam_id} | {short_site} | ГОСТ {gost_class} [AI]", fill=(241, 245, 249), font=f_bold)
    draw.text((target_w + pad * 2, 14), f"Тепловая карта покрытия ({audit.mask.source}, {audit.mask.coverage_share*100:.0f}% кадра)", fill=(148, 163, 184), font=f_sub)

    canvas.paste(Image.fromarray(cv2.cvtColor(left_bgr, cv2.COLOR_BGR2RGB)), (pad, header_h))
    canvas.paste(Image.fromarray(cv2.cvtColor(right_bgr, cv2.COLOR_BGR2RGB)), (target_w + pad * 2, header_h))

    fy = header_h + target_h + pad
    draw.rounded_rectangle([pad, fy, canvas_w - pad, fy + 34], radius=6, fill=badge_bg)
    draw.text((pad + 12, fy + 7), f"ВЕРДИКТ ИИ: {res.verdict_ru}", fill=(255, 255, 255), font=f_bold)

    osd_txt = audit.osd.iso_str.replace("T", " ") if audit.osd.iso_str else "нет штампа"
    if audit.osd.clock_fault:
        osd_txt += " [СБИТЫ ЧАСЫ!]"

    line1 = (
        f"Режим: {res.regime} ({audit.regime_reason})   |   OSD: {osd_txt}   |   "
        f"Люди (YOLO): {audit.traffic.persons_count}   |   Авто: {audit.traffic.vehicles_count}"
    )
    line2 = (
        f"Равномерность U0 (по маске SegFormer): {res.u0_img:.2f} (норма ГОСТ >= {res.u0_norm:.2f})   |   "
        f"Провалы: {res.dark_share*100:.0f}%   |   Дефицит D: {res.d_frame:.2f}   |   CLIP темнота: {audit.scene.ai_darkness_prob*100:.0f}%"
    )
    line3 = (
        f"Опоры (lamp_blobs): {res.lamp_blobs_count}   |   Шум матрицы: {res.noise_sigma:.2f}   |   "
        f"Дальний спад: {res.far_near_ratio:.2f}   |   Чернота вдали: {res.far_black_share*100:.0f}%"
    )
    draw.text((pad + 4, fy + 42), line1, fill=(125, 211, 252), font=f_sub)
    draw.text((pad + 4, fy + 64), line2, fill=(226, 232, 240), font=f_sub)
    draw.text((pad + 4, fy + 86), line3, fill=(148, 163, 184), font=f_sub)
    draw.text((pad + 4, fy + 114), f"Пояснение: {res.explanation_ru}", fill=(253, 224, 71), font=f_small)

    out_path.parent.mkdir(parents=True, exist_ok=True)
    canvas.save(str(out_path), quality=92)
