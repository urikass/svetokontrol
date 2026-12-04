"""ИИ-модуль #1: RapidOCR — чтение даты/времени со штампа OSD на кадре + высота солнца (astral)."""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass
from typing import Optional
from zoneinfo import ZoneInfo

import cv2
import numpy as np
from astral import LocationInfo
from astral.sun import elevation as sun_elevation


@dataclass
class OsdResult:
    raw_text: str
    parsed_dt: Optional[dt.datetime]
    iso_str: Optional[str]
    sun_elevation_deg: Optional[float]
    sun_period: Optional[str]  # night | twilight | day | None
    clock_fault: bool          # True если год не совпадает с upload_year (например, 2000 год!)


_OCR_INSTANCE = None


def _get_ocr():
    global _OCR_INSTANCE
    if _OCR_INSTANCE is None:
        from rapidocr_onnxruntime import RapidOCR
        _OCR_INSTANCE = RapidOCR()
    return _OCR_INSTANCE


# Форматы дат, реально встречающиеся на камерах «Безопасного города» КО:
# 1) YYYY-MM-DD HH:MM:SS  или  YYYY/MM/DD HH:MM:SS   (напр. KH1 2026-11-27 02:51:51, 2026/11/26 02:55:39)
# 2) DD-MM-YYYY [Mon] HH:MM:SS  или  DD/MM/YYYY HH:MM:SS  (напр. 30-11-2026 Mon 05:50:47, 30/11/2026 01:15:33)
# 3) MM-DD-YYYY [Thu] HH:MM:SS  (напр. 11-26-2026 Thu 04:14:19 — американский формат на части камер!)
_RE_YMD = re.compile(
    r"(?P<y>\d{4})[-/.](?P<m>\d{1,2})[-/.](?P<d>\d{1,2})\D{1,10}(?P<H>\d{1,2})[:.](?P<M>\d{2})(?:[:.](?P<S>\d{2}))?"
)
_RE_DMY_OR_MDY = re.compile(
    r"(?P<a>\d{1,2})[-/.](?P<b>\d{1,2})[-/.](?P<y>\d{4})\D{1,12}(?P<H>\d{1,2})[:.](?P<M>\d{2})(?:[:.](?P<S>\d{2}))?"
)


def parse_osd_datetime(text: str) -> Optional[dt.datetime]:
    """Извлекает дату и время из сырой строки OCR (поддерживает YYYY-MM-DD, DD-MM-YYYY и MM-DD-YYYY)."""
    if not text:
        return None
    cleaned = text.replace("O", "0").replace("o", "0")

    m = _RE_YMD.search(cleaned)
    if m:
        try:
            return dt.datetime(
                int(m.group("y")), int(m.group("m")), int(m.group("d")),
                int(m.group("H")), int(m.group("M")), int(m.group("S") or 0),
            )
        except ValueError:
            pass

    m = _RE_DMY_OR_MDY.search(cleaned)
    if m:
        a, b, y = int(m.group("a")), int(m.group("b")), int(m.group("y"))
        H, M, S = int(m.group("H")), int(m.group("M")), int(m.group("S") or 0)
        # Если b > 12 (как 11-26-2026), то это точно MM-DD-YYYY; иначе DD-MM-YYYY
        if b > 12 and 1 <= a <= 12:
            month, day = a, b
        elif a > 12 and 1 <= b <= 12:
            day, month = a, b
        else:
            # Оба <= 12: в РФ стандарт DD-MM-YYYY
            day, month = a, b
        try:
            return dt.datetime(y, month, day, H, M, S)
        except ValueError:
            pass

    return None


def compute_sun_info(local_dt: dt.datetime, cfg: dict) -> tuple[float, str]:
    loc_cfg = cfg["location"]
    tz = ZoneInfo(loc_cfg["timezone"])
    aware = local_dt.replace(tzinfo=tz)
    loc = LocationInfo(
        loc_cfg["city"], "Russia", loc_cfg["timezone"],
        float(loc_cfg["lat"]), float(loc_cfg["lon"]),
    )
    elev = float(sun_elevation(loc.observer, aware))
    if elev <= float(cfg["regime"]["sun_night_max_deg"]):
        period = "night"
    elif elev >= float(cfg["regime"]["sun_day_min_deg"]):
        period = "day"
    else:
        period = "twilight"
    return round(elev, 2), period


def read_osd_from_bgr(bgr: np.ndarray, cfg: dict) -> OsdResult:
    """Вырезает верхнюю и нижнюю полосы OSD (11% высоты) и распознаёт штамп через RapidOCR."""
    h, w = bgr.shape[:2]
    strip_h = max(36, int(h * 0.11))
    top_strip = bgr[:strip_h, :]
    bot_strip = bgr[h - strip_h :, :]

    ocr = _get_ocr()
    texts: list[str] = []
    parsed: Optional[dt.datetime] = None

    for strip in (top_strip, bot_strip):
        # Лёгкое увеличение мелкого шрифта повышает точность OCR цифр на штампах
        if strip.shape[0] < 70:
            strip = cv2.resize(strip, None, fx=1.6, fy=1.6, interpolation=cv2.INTER_CUBIC)
        res, _ = ocr(strip)
        if not res:
            continue
        joined = " ".join(str(item[1]) for item in res if len(item) >= 2)
        if joined.strip():
            texts.append(joined.strip())
            if parsed is None:
                parsed = parse_osd_datetime(joined)

    raw_text = " | ".join(texts)
    if parsed is None:
        return OsdResult(raw_text=raw_text, parsed_dt=None, iso_str=None, sun_elevation_deg=None, sun_period=None, clock_fault=False)

    upload_year = int(cfg["location"].get("upload_year", 2026))
    clock_fault = abs(parsed.year - upload_year) > 1
    elev, period = compute_sun_info(parsed, cfg)
    return OsdResult(
        raw_text=raw_text,
        parsed_dt=parsed,
        iso_str=parsed.isoformat(),
        sun_elevation_deg=elev,
        sun_period=period,
        clock_fault=clock_fault,
    )
