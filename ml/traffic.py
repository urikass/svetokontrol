"""ИИ-модуль #4: YOLO11n — обезличенный подсчёт пешеходов (152-ФЗ) и исключение машин из маски света."""

from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import torch


@dataclass
class TrafficResult:
    persons_count: int
    vehicles_count: int
    person_boxes: list[tuple[int, int, int, int, float]] = field(default_factory=list)
    vehicle_boxes: list[tuple[int, int, int, int, float]] = field(default_factory=list)


_YOLO_MODEL = None
_YOLO_DEVICE = None


def _get_yolo(model_name: str = "yolo11n.pt"):
    global _YOLO_MODEL, _YOLO_DEVICE
    if _YOLO_MODEL is None:
        from ultralytics import YOLO
        _YOLO_DEVICE = 0 if torch.cuda.is_available() else "cpu"
        _YOLO_MODEL = YOLO(model_name)
    return _YOLO_MODEL, _YOLO_DEVICE


def detect_persons_and_vehicles(bgr: np.ndarray, cfg: dict) -> TrafficResult:
    """Находит пешеходов (class 0) и транспорт (classes 2, 5, 7). Лица не распознаются, кропы не сохраняются."""
    t_cfg = cfg["traffic"]
    model, device = _get_yolo(t_cfg.get("model_name", "yolo11n.pt"))
    conf = float(t_cfg.get("conf_min", 0.35))
    imgsz = int(t_cfg.get("imgsz", 960))

    preds = model.predict(
        source=bgr,
        classes=[0, 2, 5, 7],  # person, car, bus, truck
        conf=conf,
        imgsz=imgsz,
        device=device,
        verbose=False,
    )
    persons: list[tuple[int, int, int, int, float]] = []
    vehicles: list[tuple[int, int, int, int, float]] = []

    if preds and preds[0].boxes is not None:
        boxes = preds[0].boxes
        xyxy = boxes.xyxy.cpu().numpy()
        cls_ids = boxes.cls.cpu().numpy().astype(int)
        confs = boxes.conf.cpu().numpy()
        for (x1, y1, x2, y2), cid, cf in zip(xyxy, cls_ids, confs):
            box = (int(x1), int(y1), int(x2), int(y2), round(float(cf), 3))
            if cid == 0:
                persons.append(box)
            else:
                vehicles.append(box)

    return TrafficResult(
        persons_count=len(persons),
        vehicles_count=len(vehicles),
        person_boxes=persons,
        vehicle_boxes=vehicles,
    )
