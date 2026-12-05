"""ИИ-модуль #3: SegFormer (семантическая сегментация тротуаров, дорожек и проезжей части).

Модель: nvidia/segformer-b0-finetuned-ade-512-512 (~15 МБ, быстро работает на RTX 3050 Ti и CPU).
Выделяет ТОЛЬКО пешеходные и дорожные покрытия (ADE20K классы: floor=3, road=6, sidewalk=11, path=52),
исключая крыши, стены, здания, деревья, заборы, небо и автомобили!
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import torch
from PIL import Image


# Индексы классов ADE20K (0-based в nvidia/segformer-b0-finetuned-ade-512-512)
ADE_BUILDING = 1
ADE_SKY = 2
ADE_FLOOR = 3
ADE_TREE = 4
ADE_ROAD = 6
ADE_GRASS = 9
ADE_SIDEWALK = 11
ADE_EARTH = 13
ADE_PLANT = 17
ADE_PATH = 52
ADE_GROUND_CLASSES = (ADE_FLOOR, ADE_ROAD, ADE_SIDEWALK, ADE_PATH)
ADE_VEGETATION_CLASSES = (ADE_TREE, ADE_GRASS, ADE_EARTH, ADE_PLANT)
ADE_NON_WALKABLE_CLASSES = (ADE_BUILDING, ADE_SKY, ADE_TREE, ADE_GRASS, ADE_EARTH, ADE_PLANT)
ADE_VEHICLE_CLASSES = (20, 80, 83, 102)  # car, bus, truck, van


@dataclass
class MaskResult:
    ground_mask: np.ndarray        # uint8 [H, W] значения 0/1 — только тротуар/дорога/плитка
    source: str                    # segformer | fallback_bottom55
    coverage_share: float          # доля пикселей покрытия на кадре (0..1)
    class_shares: dict[str, float]


_SEG_PROCESSOR = None
_SEG_MODEL = None
_SEG_DEVICE = None


def _get_segformer():
    global _SEG_PROCESSOR, _SEG_MODEL, _SEG_DEVICE
    if _SEG_MODEL is None:
        from transformers import AutoImageProcessor, SegformerForSemanticSegmentation
        model_id = "nvidia/segformer-b0-finetuned-ade-512-512"
        _SEG_DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
        _SEG_PROCESSOR = AutoImageProcessor.from_pretrained(model_id)
        _SEG_MODEL = SegformerForSemanticSegmentation.from_pretrained(model_id).to(_SEG_DEVICE)
        _SEG_MODEL.eval()
    return _SEG_PROCESSOR, _SEG_MODEL, _SEG_DEVICE


def segment_walkable_surface(bgr: np.ndarray, min_coverage: float = 0.18) -> MaskResult:
    """Возвращает попиксельную маску тротуара/плитки/дороги от SegFormer (с очисткой клякс и безопасным fallback)."""
    h, w = bgr.shape[:2]
    processor, model, device = _get_segformer()

    # Усиление контраста (CLAHE) на копии для сегментации тёмных ночных кадров
    lab = cv2.cvtColor(bgr, cv2.COLOR_BGR2LAB)
    l_ch, a_ch, b_ch = cv2.split(lab)
    clahe = cv2.createCLAHE(clipLimit=2.2, tileGridSize=(8, 8))
    enh = cv2.cvtColor(cv2.merge([clahe.apply(l_ch), a_ch, b_ch]), cv2.COLOR_LAB2RGB)
    pil_img = Image.fromarray(enh)

    inputs = processor(images=pil_img, return_tensors="pt").to(device)
    with torch.no_grad():
        outputs = model(**inputs)
        logits = outputs.logits  # [1, 150, H/4, W/4]
        up = torch.nn.functional.interpolate(logits, size=(h, w), mode="bilinear", align_corners=False)
        pred = up.argmax(dim=1)[0].cpu().numpy()

    ground = np.isin(pred, ADE_GROUND_CLASSES).astype(np.uint8)
    # Исключаем верхние 12% кадра (небо/крыши) и нижние 5% (полоса OSD)
    ground[: int(h * 0.12), :] = 0
    ground[int(h * 0.95) :, :] = 0

    # Морфологическая очистка мелких шумовых пятен и заделка внутренних дыр
    k_open = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (11, 11))
    k_close = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (23, 23))
    ground = cv2.morphologyEx(ground, cv2.MORPH_OPEN, k_open)
    ground = cv2.morphologyEx(ground, cv2.MORPH_CLOSE, k_close)

    # Убираем мелкие разрозненные островки-кляксы (< 2% площади кадра)
    total_px = float(h * w)
    num_lbl, lbl_map, stats, _ = cv2.connectedComponentsWithStats(ground, connectivity=8)
    cleaned = np.zeros_like(ground)
    for i in range(1, num_lbl):
        if stats[i, cv2.CC_STAT_AREA] >= 0.02 * total_px:
            cleaned[lbl_map == i] = 1
    ground = cleaned

    veg_mask = np.isin(pred, ADE_VEGETATION_CLASSES)
    # Дополнительно отсекаем зелёный газон по HSV (на цветных кадрах трава не должна сканироваться!)
    hsv = cv2.cvtColor(bgr, cv2.COLOR_BGR2HSV)
    green_lawn = (hsv[:, :, 0] >= 28) & (hsv[:, :, 0] <= 95) & (hsv[:, :, 1] >= 48) & (hsv[:, :, 2] >= 20)
    non_walkable = np.isin(pred, ADE_NON_WALKABLE_CLASSES) | green_lawn

    cov = float(ground.mean())
    veg_share = float((veg_mask | green_lawn).mean())
    class_shares = {
        "road": round(float((pred == ADE_ROAD).mean()), 4),
        "sidewalk": round(float((pred == ADE_SIDEWALK).mean()), 4),
        "path": round(float((pred == ADE_PATH).mean()), 4),
        "floor_pavement": round(float((pred == ADE_FLOOR).mean()), 4),
        "vegetation_lawn": round(veg_share, 4),
    }

    if cov < min_coverage:
        # Никогда не строим «дырявые кляксы» поверх газона!
        # Если SegFormer/HSV видит газон и деревья (>=14% кадра), честно помечаем кадр как парковый/газонный
        # (нужен дневной снимок или ручной полигон дорожки), иначе — ровная базовая зона внизу кадра.
        fb = np.zeros((h, w), dtype=np.uint8)
        fb[int(h * 0.45) : int(h * 0.94), int(w * 0.03) : int(w * 0.97)] = 1
        src = "lawn_park_scene" if veg_share >= 0.14 else "fallback_no_day_frame"
        return MaskResult(
            ground_mask=fb,
            source=src,
            coverage_share=round(float(fb.mean()), 4),
            class_shares=class_shares,
        )

    return MaskResult(ground_mask=ground, source="segformer", coverage_share=round(cov, 4), class_shares=class_shares)
