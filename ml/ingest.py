"""Инициализация SQLite из db/schema.sql и импорт индекса tar_index.csv (166 920 кадров)."""

from __future__ import annotations

import csv
import json
import pathlib
import sqlite3
import time

from .config import PROJECT_ROOT, camera_id_to_key, extract_site_code, load_config


def init_db(db_path: pathlib.Path, schema_path: pathlib.Path) -> sqlite3.Connection:
    db_path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(db_path))
    conn.execute("PRAGMA journal_mode = WAL;")
    conn.execute("PRAGMA synchronous = NORMAL;")
    conn.execute("PRAGMA foreign_keys = ON;")
    schema_sql = schema_path.read_text(encoding="utf-8")
    conn.executescript(schema_sql)
    return conn


def run_ingest(cfg: dict | None = None, reset: bool = False) -> dict:
    t0 = time.perf_counter()
    cfg = cfg or load_config()
    db_path = pathlib.Path(cfg["paths"]["db_path"])
    index_path = pathlib.Path(cfg["paths"]["tar_index_csv"])
    schema_path = PROJECT_ROOT / "db" / "schema.sql"

    if reset and db_path.exists():
        db_path.unlink()

    conn = init_db(db_path, schema_path)
    sites_cfg = cfg.get("sites", {})

    # 1. Заполняем справочник площадок из settings.toml
    for site_code, sc in sites_cfg.items():
        conn.execute(
            """
            INSERT INTO sites (site_code, display_name, location_type, jurisdiction, default_gost_class)
            VALUES (?, ?, ?, ?, ?)
            ON CONFLICT(site_code) DO UPDATE SET
                display_name = excluded.display_name,
                location_type = excluded.location_type,
                jurisdiction = excluded.jurisdiction,
                default_gost_class = excluded.default_gost_class
            """,
            (
                site_code,
                sc.get("display_name", site_code),
                sc.get("location_type", "unknown"),
                sc.get("jurisdiction", "municipal"),
                sc.get("default_gost_class", "P4"),
            ),
        )

    # 2. Читаем tar_index.csv и группируем камеры + кадры
    cam_counts: dict[str, int] = {}
    frame_rows: list[tuple] = []

    with open(index_path, "r", encoding="utf-8", newline="") as f:
        reader = csv.DictReader(f)
        for row in reader:
            cam_id = row["camera_id"]
            cam_key = camera_id_to_key(cam_id)
            cam_counts[cam_id] = cam_counts.get(cam_id, 0) + 1
            fn_ts = row["timestamp"].replace(" ", "T")
            frame_rows.append(
                (
                    cam_key,
                    row["filename"],
                    int(row["offset"]),
                    int(row["size"]),
                    fn_ts,
                )
            )

    # 3. Создаём камеры и базовую fallback-зону (нижние 55% кадра без OSD-полосы)
    default_poly = json.dumps([[0.03, 0.45], [0.97, 0.45], [0.97, 0.95], [0.03, 0.95]])
    for cam_id, cnt in cam_counts.items():
        cam_key = camera_id_to_key(cam_id)
        site_code = extract_site_code(cam_id)
        if site_code not in sites_cfg:
            conn.execute(
                "INSERT OR IGNORE INTO sites (site_code, display_name) VALUES (?, ?)",
                (site_code, site_code),
            )
        sc = sites_cfg.get(site_code, {})
        loc_type = sc.get("location_type", "unknown")
        juris = sc.get("jurisdiction", "municipal")
        gost_cls = sc.get("default_gost_class", "P4")

        conn.execute(
            """
            INSERT INTO cameras (camera_key, camera_id, site_code, location_type, jurisdiction, frames_total)
            VALUES (?, ?, ?, ?, ?, ?)
            ON CONFLICT(camera_key) DO UPDATE SET
                frames_total = excluded.frames_total,
                site_code = excluded.site_code,
                location_type = excluded.location_type,
                jurisdiction = excluded.jurisdiction
            """,
            (cam_key, cam_id, site_code, loc_type, juris, cnt),
        )
        existing_zone = conn.execute(
            "SELECT id FROM zones WHERE camera_key = ? AND is_primary = 1", (cam_key,)
        ).fetchone()
        if existing_zone is None:
            zone_type = "path" if loc_type == "park" else "sidewalk"
            conn.execute(
                """
                INSERT INTO zones (camera_key, name, zone_type, gost_class, jurisdiction, polygon_json, source, is_primary)
                VALUES (?, ?, ?, ?, ?, ?, 'fallback_bottom55', 1)
                """,
                (cam_key, "Основная зона (тротуар/дорожка)", zone_type, gost_cls, juris, default_poly),
            )

    # 4. Массовая вставка 166 920 кадров
    conn.executemany(
        """
        INSERT OR IGNORE INTO frames (camera_key, filename, tar_offset, tar_size, filename_ts)
        VALUES (?, ?, ?, ?, ?)
        """,
        frame_rows,
    )

    dt = time.perf_counter() - t0
    conn.execute(
        """
        INSERT INTO pipeline_runs (stage, started_at, finished_at, status, frames_processed, cameras_processed, duration_sec, ms_per_frame, device, notes)
        VALUES ('ingest', datetime('now'), datetime('now'), 'completed', ?, ?, ?, ?, 'cpu', 'Индексация tar_index.csv без распаковки 126 ГБ')
        """,
        (len(frame_rows), len(cam_counts), round(dt, 3), round(dt * 1000 / max(1, len(frame_rows)), 4)),
    )
    conn.commit()
    conn.close()
    return {
        "cameras": len(cam_counts),
        "frames": len(frame_rows),
        "duration_sec": round(dt, 2),
        "db_path": str(db_path),
    }


if __name__ == "__main__":
    res = run_ingest(reset=True)
    print("INGEST OK:", res)
