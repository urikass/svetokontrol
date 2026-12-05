"""ИИ-модуль #2: CLIP Zero-Shot Vision AI (семантическое распознавание времени суток и освещённости).

Модель: openai/clip-vit-base-patch32 (локально на GPU/CPU).
Решает главную проблему простых формул OpenCV:
  - отличает освещённый прожектором двор в 04:00 ночи от дня;
  - отличает затенённый парк днём от ночи;
  - даёт семантическую оценку темноты (darkness_prob) независимо от автоэкспозиции.
"""

from __future__ import annotations

from dataclasses import dataclass

import cv2
import numpy as np
import torch
from PIL import Image


@dataclass
class SceneAiResult:
    scene_period: str        # night | twilight | day
    night_prob: float        # 0..1
    day_prob: float          # 0..1
    twilight_prob: float     # 0..1
    ai_darkness_prob: float  # 0..1 (семантическая вероятность недостатка освещения)


_CLIP_MODEL = None
_CLIP_PROC = None
_CLIP_DEVICE = None
_TIME_PROMPTS = [
    "a nighttime outdoor security camera photo in the dark with artificial street lights or lamps",
    "a nighttime black and white infrared CCTV security camera photo",
    "a daytime outdoor security camera photo in natural daylight or overcast day",
    "a sunrise or sunset twilight outdoor photo with bright glowing sky",
]
_LIGHT_PROMPTS = [
    "a very dark poorly lit street, sidewalk or courtyard at night with insufficient lighting",
    "a well-lit street, sidewalk or courtyard at night with bright working street lamps",
]


def _get_clip():
    global _CLIP_MODEL, _CLIP_PROC, _CLIP_DEVICE
    if _CLIP_MODEL is None:
        from transformers import CLIPModel, CLIPProcessor
        model_id = "openai/clip-vit-base-patch32"
        _CLIP_DEVICE = "cuda" if torch.cuda.is_available() else "cpu"
        _CLIP_PROC = CLIPProcessor.from_pretrained(model_id)
        _CLIP_MODEL = CLIPModel.from_pretrained(model_id).to(_CLIP_DEVICE)
        _CLIP_MODEL.eval()
    return _CLIP_PROC, _CLIP_MODEL, _CLIP_DEVICE


def classify_scene_clip(bgr: np.ndarray) -> SceneAiResult:
    """Классифицирует время суток и общую освещённость кадра нейросетью CLIP."""
    proc, model, device = _get_clip()
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    pil_img = Image.fromarray(rgb)

    with torch.no_grad():
        # 1. Время суток (ночь vs день vs сумерки)
        inp_t = proc(text=_TIME_PROMPTS, images=pil_img, return_tensors="pt", padding=True).to(device)
        logits_t = model(**inp_t).logits_per_image[0]
        probs_t = torch.softmax(logits_t, dim=0).cpu().numpy()

        night_p = float(probs_t[0] + probs_t[1])
        day_p = float(probs_t[2])
        twilight_p = float(probs_t[3])

        if night_p >= day_p and night_p >= twilight_p:
            period = "night"
        elif twilight_p > day_p and twilight_p > night_p:
            period = "twilight"
        else:
            period = "day"

        # 2. Семантическая оценка темноты (для ночных кадров)
        inp_l = proc(text=_LIGHT_PROMPTS, images=pil_img, return_tensors="pt", padding=True).to(device)
        logits_l = model(**inp_l).logits_per_image[0]
        probs_l = torch.softmax(logits_l, dim=0).cpu().numpy()
        dark_p = float(probs_l[0])

    return SceneAiResult(
        scene_period=period,
        night_prob=round(night_p, 4),
        day_prob=round(day_p, 4),
        twilight_prob=round(twilight_p, 4),
        ai_darkness_prob=round(dark_p, 4),
    )
