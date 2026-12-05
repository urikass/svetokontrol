"""Проверка работы «Светоконтроля» (4 нейросети: RapidOCR + CLIP + SegFormer + YOLO11n)
на ЛЮБЫХ своих фото или кадрах из 126 ГБ .tar.

Примеры запуска из папки svetokontrol:
  .venv\\Scripts\\python.exe -m ml.check_photo "MOSKOVSKAYA9#37_2026_11_02_19_09_40.jpeg"
  .venv\\Scripts\\python.exe -m ml.check_photo "MOSKOVSKAYA9#37"
  .venv\\Scripts\\python.exe -m ml.check_photo "C:\\Users\\olesa\\Downloads\\моё_фото.jpg" --gost P4
  .venv\\Scripts\\python.exe -m ml.check_photo "C:\\Users\\olesa\\Downloads\\фото.jpg" --no-ai   (быстрый OpenCV-режим)
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sqlite3
import sys

os.environ.setdefault("HF_HUB_DISABLE_SYMLINKS_WARNING", "1")
os.environ.setdefault("OMP_NUM_THREADS", "4")

import cv2
import numpy as np

from .config import PROJECT_ROOT, camera_id_to_key, load_config
from .lighting_core import analyze_lighting, build_median_composite, check_frame_qc
from .run_demo_audit import render_diagnostic_card
from .tario import TarFrameReader

IMG_EXTS = {".jpg", ".jpeg", ".png", ".bmp", ".webp"}


def read_image_unicode(path: pathlib.Path, work_width: int = 960) -> tuple[np.ndarray | None, int]:
    """Чтение картинки с поддержкой кириллицы в пути (Windows-safe)."""
    raw = path.read_bytes()
    arr = np.frombuffer(raw, dtype=np.uint8)
    img = cv2.imdecode(arr, cv2.IMREAD_COLOR)
    if img is None:
        return None, len(raw)
    h, w = img.shape[:2]
    if work_width > 0 and w != work_width:
        new_h = max(1, int(round(h * (work_width / float(w)))))
        interp = cv2.INTER_AREA if w > work_width else cv2.INTER_LINEAR
        img = cv2.resize(img, (work_width, new_h), interpolation=interp)
    return img, len(raw)


def _process_and_report(
    bgr: np.ndarray | None,
    size: int,
    label_name: str,
    cam_id: str,
    site_name: str,
    gost: str,
    out_card: pathlib.Path,
    cfg: dict,
    use_ai: bool,
    osd_bgr: np.ndarray | None = None,
) -> None:
    if bgr is None:
        print(f"[БИТОЕ] {label_name} -> не удалось декодировать")
        return

    if use_ai:
        from .ai_pipeline import render_ai_diagnostic_card, run_full_ai_audit
        audit = run_full_ai_audit(bgr, size, cfg, gost_class=gost, osd_bgr=osd_bgr)
        if not audit.qc.is_valid:
            print(f"[БИТОЕ] {label_name} -> {audit.qc.fault_flags}")
            return
        render_ai_diagnostic_card(bgr, audit, cam_id, site_name, gost, out_card)
        res = audit.lighting
        osd_s = audit.osd.iso_str or "нет штампа"
        print(
            f"[{res.verdict_ru}]\n"
            f"  Файл/Камера: {label_name} ({site_name})\n"
            f"  Режим (ИИ): {res.regime} [{audit.regime_reason}] | OSD: {osd_s}\n"
            f"  Маска покрытия: {audit.mask.source} ({audit.mask.coverage_share*100:.0f}% кадра) | "
            f"Люди (YOLO): {audit.traffic.persons_count} | Авто: {audit.traffic.vehicles_count}\n"
            f"  U0: {res.u0_img:.2f} (норма {res.u0_norm:.2f}) | Провалы: {res.dark_share*100:.0f}% | "
            f"Опоры: {res.lamp_blobs_count} | Шум: {res.noise_sigma:.2f} | Чернота вдали: {res.far_black_share*100:.0f}% | D={res.d_frame:.2f}\n"
            f"  Карточка: {out_card}\n"
        )
    else:
        qc = check_frame_qc(bgr, size, cfg)
        if not qc.is_valid:
            print(f"[БИТОЕ] {label_name} -> {qc.fault_flags}")
            return
        res = analyze_lighting(bgr, qc, cfg, gost_class=gost)
        render_diagnostic_card(bgr, res, cam_id, site_name, gost, out_card)
        print(
            f"[{res.verdict_ru}]\n"
            f"  Файл: {label_name} ({site_name})\n"
            f"  Режим: {res.regime} | U0: {res.u0_img:.2f} (норма {res.u0_norm:.2f}) | Провалы: {res.dark_share*100:.0f}% | "
            f"Опоры: {res.lamp_blobs_count} | Шум: {res.noise_sigma:.2f} | Чернота вдали: {res.far_black_share*100:.0f}% | D={res.d_frame:.2f}\n"
            f"  Карточка: {out_card}\n"
        )


def _check_from_tar(query: str, gost_override: str | None, out_dir: pathlib.Path, cfg: dict, use_ai: bool) -> bool:
    """Если файла нет на диске — ищем по имени файла или camera_id в 126 ГБ .tar (через БД)."""
    db_path = pathlib.Path(cfg["paths"]["db_path"])
    if not db_path.exists():
        return False

    conn = sqlite3.connect(str(db_path))
    conn.row_factory = sqlite3.Row
    reader = TarFrameReader(cfg["paths"]["tar_path"])
    work_w = cfg["pipeline"]["work_width"]

    row = conn.execute(
        """
        SELECT f.id, f.filename, f.tar_offset, f.tar_size,
               c.camera_id, s.display_name AS site_name, z.gost_class
        FROM frames f
        JOIN cameras c ON c.camera_key = f.camera_key
        JOIN sites s ON s.site_code = c.site_code
        JOIN zones z ON z.camera_key = c.camera_key AND z.is_primary = 1
        WHERE f.filename = ?
        LIMIT 1
        """,
        (query,),
    ).fetchone()

    if row is not None:
        print("Найдено в 126 ГБ .tar! Запускаю ИИ-анализ..." if use_ai else "Найдено в 126 ГБ .tar!")
        bgr, _ = reader.read_bgr(row["tar_offset"], row["tar_size"], work_width=work_w, reduced=False)
        gost = gost_override or row["gost_class"]
        safe_stem = pathlib.Path(row["filename"]).stem.replace("#", "_")
        suffix = "_ai_result.jpg" if use_ai else "_result.jpg"
        _process_and_report(
            bgr, row["tar_size"], row["filename"], row["camera_id"], row["site_name"],
            gost, out_dir / f"{safe_stem}{suffix}", cfg, use_ai,
        )
        reader.close()
        conn.close()
        return True

    ckey = camera_id_to_key(query)
    cam = conn.execute(
        """
        SELECT c.camera_key, c.camera_id, s.display_name AS site_name, z.gost_class
        FROM cameras c
        JOIN sites s ON s.site_code = c.site_code
        JOIN zones z ON z.camera_key = c.camera_key AND z.is_primary = 1
        WHERE c.camera_key = ? OR c.camera_id = ?
        LIMIT 1
        """,
        (ckey, query),
    ).fetchone()

    if cam is not None:
        flist = conn.execute(
            "SELECT tar_offset, tar_size, filename FROM frames WHERE camera_key = ? ORDER BY id",
            (cam["camera_key"],),
        ).fetchall()
        idxs = np.linspace(0, len(flist) - 1, min(len(flist), 5), dtype=int)
        bgrs, sizes = [], []
        for idx in sorted(set(idxs)):
            fr = flist[int(idx)]
            im, _ = reader.read_bgr(fr["tar_offset"], fr["tar_size"], work_width=work_w, reduced=False)
            if im is not None:
                bgrs.append(im)
                sizes.append(fr["tar_size"])
        if bgrs:
            print(f"Найдена камера в 126 ГБ .tar (медиана по {len(bgrs)} кадрам)! Запускаю анализ...")
            med, _, _ = build_median_composite(bgrs)
            gost = gost_override or cam["gost_class"]
            suffix = "_ai_median_result.jpg" if use_ai else "_median_result.jpg"
            _process_and_report(
                med, sizes[0], cam["camera_id"], cam["camera_id"], cam["site_name"],
                gost, out_dir / f"{cam['camera_key']}{suffix}", cfg, use_ai, osd_bgr=bgrs[0],
            )
        reader.close()
        conn.close()
        return True

    reader.close()
    conn.close()
    return False


def main() -> None:
    parser = argparse.ArgumentParser(description="ИИ-проверка своих фото или кадров из 126 ГБ .tar")
    parser.add_argument("targets", nargs="+", help="Один или несколько путей к фото/папкам ИЛИ имён файлов/камер из .tar")
    parser.add_argument("--gost", default=None, choices=["P1", "P2", "P3", "P4", "P5", "P6", "ROAD"], help="Класс ГОСТ")
    parser.add_argument("--out", default=str(PROJECT_ROOT / "data" / "my_tests"), help="Папка для карточек")
    parser.add_argument("--no-ai", action="store_true", help="Отключить нейросети (быстрый OpenCV-режим)")
    args = parser.parse_args()

    cfg = load_config()
    out_dir = pathlib.Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    use_ai = not args.no_ai

    for raw_target in args.targets:
        target = pathlib.Path(raw_target)
        if not target.exists():
            if _check_from_tar(raw_target, args.gost, out_dir, cfg, use_ai):
                continue
            print(f"Ошибка: путь не найден на диске и не найден в .tar -> {raw_target}")
            continue

        gost = args.gost or "P4"
        files = [target] if target.is_file() else sorted(p for p in target.iterdir() if p.is_file() and p.suffix.lower() in IMG_EXTS)
        if not files:
            print(f"В папке нет изображений: {target}")
            continue

        print(f"Проверяю {len(files)} фото (ГОСТ {gost}, режим={'ИИ: 4 нейросети' if use_ai else 'OpenCV'})...\n")
        for p in files:
            bgr, size = read_image_unicode(p, work_width=cfg["pipeline"]["work_width"])
            suffix = "_ai_result.jpg" if use_ai else "_result.jpg"
            _process_and_report(bgr, size, p.name, p.stem, "Ручная проверка", gost, out_dir / f"{p.stem}{suffix}", cfg, use_ai)

    print(f"Готово! Все карточки сохранены в: {out_dir}", flush=True)
    # На Windows совместная выгрузка DLL onnxruntime + torch иногда зависает при teardown процесса
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(0)


if __name__ == "__main__":
    main()
