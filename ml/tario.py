"""Прямое чтение JPEG-кадров из 126 ГБ .tar по байтовому смещению (без распаковки)."""

from __future__ import annotations

import pathlib
import threading
from typing import Optional

import cv2
import numpy as np


class TarFrameReader:
    """Потокобезопасный ридер кадров из .tar по (offset, size)."""

    def __init__(self, tar_path: str | pathlib.Path):
        self.tar_path = str(tar_path)
        self._local = threading.local()

    def _get_file(self):
        f = getattr(self._local, "fp", None)
        if f is None or f.closed:
            f = open(self.tar_path, "rb")
            self._local.fp = f
        return f

    def read_bytes(self, offset: int, size: int) -> bytes:
        f = self._get_file()
        f.seek(offset)
        return f.read(size)

    def read_bgr(
        self,
        offset: int,
        size: int,
        work_width: int = 960,
        reduced: bool = True,
    ) -> tuple[Optional[np.ndarray], Optional[tuple[int, int]]]:
        """Читает и декодирует кадр. Возвращает (bgr_work, (orig_w_est, orig_h_est))."""
        raw = self.read_bytes(offset, size)
        if not raw:
            return None, None
        arr = np.frombuffer(raw, dtype=np.uint8)
        flag = cv2.IMREAD_REDUCED_COLOR_2 if reduced else cv2.IMREAD_COLOR
        img = cv2.imdecode(arr, flag)
        if img is None:
            img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
        if img is None:
            return None, None

        h, w = img.shape[:2]
        scale_factor = 2 if (reduced and flag == cv2.IMREAD_REDUCED_COLOR_2) else 1
        orig_wh = (w * scale_factor, h * scale_factor)

        if work_width > 0 and w != work_width:
            new_h = max(1, int(round(h * (work_width / float(w)))))
            interp = cv2.INTER_AREA if w > work_width else cv2.INTER_LINEAR
            img = cv2.resize(img, (work_width, new_h), interpolation=interp)

        return img, orig_wh

    def close(self) -> None:
        f = getattr(self._local, "fp", None)
        if f is not None and not f.closed:
            f.close()
            self._local.fp = None
