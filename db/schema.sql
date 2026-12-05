-- «Светоконтроль» — единая схема SQLite (WAL).
-- Единственный источник правды между ml/, backend/ и frontend/.

PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

-- 1. Журнал прогонов конвейера + реальный бенчмарк скорости (для слайда про 1 сервер)
CREATE TABLE IF NOT EXISTS pipeline_runs (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    stage           TEXT    NOT NULL, -- scout | full | masks | metrics | traffic | detect | economics | all
    started_at      TEXT    NOT NULL,
    finished_at     TEXT,
    status          TEXT    NOT NULL DEFAULT 'running', -- running | completed | failed
    frames_processed INTEGER NOT NULL DEFAULT 0,
    cameras_processed INTEGER NOT NULL DEFAULT 0,
    duration_sec    REAL,
    ms_per_frame    REAL,
    device          TEXT,             -- cpu | cuda:0
    notes           TEXT
);

-- 2. Площадки (10 локаций + одиночные камеры из архива)
CREATE TABLE IF NOT EXISTS sites (
    site_code           TEXT PRIMARY KEY,
    display_name        TEXT NOT NULL,
    location_type       TEXT NOT NULL DEFAULT 'unknown', -- park | street | sidewalk | plaza | embankment | yard | unknown
    jurisdiction        TEXT NOT NULL DEFAULT 'municipal', -- municipal | uk_yard | unknown
    default_gost_class  TEXT NOT NULL DEFAULT 'P4',      -- P1..P6 | ROAD
    lat                 REAL,
    lon                 REAL
);

-- 3. Камеры (562 штуки в части 5 из 6)
CREATE TABLE IF NOT EXISTS cameras (
    camera_key              TEXT PRIMARY KEY, -- URL-safe: CENTRALPARK#10 -> CENTRALPARK-10
    camera_id               TEXT NOT NULL UNIQUE, -- исходный ID из tar_index.csv
    site_code               TEXT NOT NULL REFERENCES sites(site_code),
    location_type           TEXT NOT NULL DEFAULT 'unknown',
    jurisdiction            TEXT NOT NULL DEFAULT 'municipal', -- municipal | uk_yard | unknown
    series_quality          TEXT NOT NULL DEFAULT 'insufficient', -- timeseries | snapshot | insufficient | broken
    ts_source               TEXT NOT NULL DEFAULT 'unknown',      -- osd | filename_verified | unknown
    frames_total            INTEGER NOT NULL DEFAULT 0,
    frames_scanned          INTEGER NOT NULL DEFAULT 0,
    frames_valid            INTEGER NOT NULL DEFAULT 0,
    distinct_nights         INTEGER NOT NULL DEFAULT 0,
    sun_consistency         REAL,
    width                   INTEGER,
    height                  INTEGER,
    has_osd                 INTEGER NOT NULL DEFAULT 0,
    fault_flags_json        TEXT    NOT NULL DEFAULT '[]', -- ["black","frozen","clock_wrong",...]
    lux_calibration_factor  REAL,             -- якорная калибровка люксметром (NULL в MVP)
    lux_calibrated_at       TEXT,
    night_ir_share          REAL,             -- доля ИК среди ночных кадров (0..1)
    u0_median               REAL,             -- медианная равномерность U0 на основной зоне
    dark_share_median       REAL,
    d_cam                   REAL,             -- дефицит света D_cam (0..1)
    persons_mean            REAL,             -- среднее число людей в вечерних/ночных кадрах
    traffic_norm            REAL,             -- нормированный трафик T (0..1)
    risk_score              REAL,             -- индекс риска R (0..100)
    lamp_blobs_baseline     REAL,             -- медианное число видимых светильников
    preview_night_frame_id  INTEGER,
    preview_day_frame_id    INTEGER,
    updated_at              TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_cameras_site ON cameras(site_code);
CREATE INDEX IF NOT EXISTS idx_cameras_quality ON cameras(series_quality);
CREATE INDEX IF NOT EXISTS idx_cameras_risk ON cameras(risk_score DESC);
CREATE INDEX IF NOT EXISTS idx_cameras_jurisdiction ON cameras(jurisdiction);

-- 4. Зоны контроля внутри кадра (тротуар, дорога, дорожка, площадь)
CREATE TABLE IF NOT EXISTS zones (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_key      TEXT    NOT NULL REFERENCES cameras(camera_key) ON DELETE CASCADE,
    name            TEXT    NOT NULL DEFAULT 'Основная зона',
    zone_type       TEXT    NOT NULL DEFAULT 'sidewalk', -- sidewalk | roadway | path | plaza | ignore
    gost_class      TEXT    NOT NULL DEFAULT 'P4',       -- P1..P6 | ROAD
    jurisdiction    TEXT    NOT NULL DEFAULT 'municipal',
    polygon_json    TEXT    NOT NULL,                    -- [[x,y], ...] в координатах [0..1]
    source          TEXT    NOT NULL DEFAULT 'fallback_bottom55', -- segformer | manual | fallback_bottom55
    is_primary      INTEGER NOT NULL DEFAULT 1,
    length_m        REAL                                 -- длина зоны в метрах для Кармана 3 (опц.)
);

CREATE INDEX IF NOT EXISTS idx_zones_camera ON zones(camera_key);

-- 5. Индекс кадров (из tar_index.csv + результаты QC/OCR)
CREATE TABLE IF NOT EXISTS frames (
    id                  INTEGER PRIMARY KEY AUTOINCREMENT,
    camera_key          TEXT    NOT NULL REFERENCES cameras(camera_key) ON DELETE CASCADE,
    filename            TEXT    NOT NULL,
    tar_offset          INTEGER NOT NULL,
    tar_size            INTEGER NOT NULL,
    filename_ts         TEXT    NOT NULL, -- ISO: 2026-11-10T21:09:40
    osd_ts              TEXT,             -- распознанное время со штампа (ISO)
    osd_raw             TEXT,             -- сырая строка OCR для отладки
    effective_ts        TEXT,             -- итоговое время съёмки (OSD или verified filename)
    ts_source           TEXT    NOT NULL DEFAULT 'unknown', -- osd | filename_verified | unknown
    night_date          TEXT,             -- YYYY-MM-DD (15:00 дня D .. 09:00 дня D+1)
    sun_elevation_deg   REAL,
    sun_consistent      INTEGER,          -- 1 = согласовано, 0 = противоречие, NULL = сумерки/нет времени
    regime              TEXT    NOT NULL DEFAULT 'unscanned', -- unscanned | day | night_color | night_ir | invalid
    is_ir               INTEGER NOT NULL DEFAULT 0,
    chroma              REAL,
    y_mean              REAL,
    y_p50               REAL,
    y_p995              REAL,
    laplacian_var       REAL,
    dhash               TEXT,             -- 16-символьный hex (64 бита)
    fault_flags_json    TEXT    NOT NULL DEFAULT '[]',
    is_valid            INTEGER NOT NULL DEFAULT 1,
    processed_stage     TEXT    NOT NULL DEFAULT 'ingested' -- ingested | scout | full
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_frames_cam_file ON frames(camera_key, filename);
CREATE INDEX IF NOT EXISTS idx_frames_cam_regime ON frames(camera_key, regime);
CREATE INDEX IF NOT EXISTS idx_frames_cam_night ON frames(camera_key, night_date);
CREATE INDEX IF NOT EXISTS idx_frames_stage ON frames(processed_stage);

-- 6. Метрики освещённости и трафика по паре (кадр × зона)
CREATE TABLE IF NOT EXISTS frame_metrics (
    frame_id            INTEGER NOT NULL REFERENCES frames(id) ON DELETE CASCADE,
    zone_id             INTEGER NOT NULL REFERENCES zones(id) ON DELETE CASCADE,
    e_mean              REAL,    -- средняя линейная яркость L (0..1)
    e_min               REAL,    -- P5 линейной яркости L
    u0_img              REAL,    -- e_min / e_mean (0..1)
    dark_share          REAL,    -- доля пикселей < 0.4 * e_mean
    lamp_blobs_count    INTEGER, -- число ярких источников света в кадре
    lamp_blobs_json     TEXT,    -- [{"x":0.42,"y":0.18,"area":120}, ...]
    d_frame             REAL,    -- дефицит света кадра (0..1)
    persons_count       INTEGER, -- число человек в зоне (NULL если YOLO не прогонялся)
    PRIMARY KEY (frame_id, zone_id)
);

CREATE INDEX IF NOT EXISTS idx_fm_zone ON frame_metrics(zone_id);

-- 7. Посуточная агрегация по ночам (для графика 30 ночей и детекции поломок)
CREATE TABLE IF NOT EXISTS camera_nights (
    camera_key              TEXT    NOT NULL REFERENCES cameras(camera_key) ON DELETE CASCADE,
    night_date              TEXT    NOT NULL, -- YYYY-MM-DD
    frames_count            INTEGER NOT NULL DEFAULT 0,
    ir_share                REAL,
    e_night_median          REAL,
    u0_median               REAL,
    dark_share_median       REAL,
    lamp_blobs_median       REAL,
    d_night_median          REAL,
    persons_mean            REAL,
    baseline_e              REAL,   -- скользящая медиана по 7 предыдущим ночам
    baseline_ir_share       REAL,
    baseline_lamp_blobs     REAL,
    is_anomalous            INTEGER NOT NULL DEFAULT 0,
    representative_frame_id INTEGER REFERENCES frames(id),
    PRIMARY KEY (camera_key, night_date)
);

CREATE INDEX IF NOT EXISTS idx_cn_night ON camera_nights(night_date);

-- 8. Инциденты (5 типов из METRICS.md §10)
CREATE TABLE IF NOT EXISTS incidents (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_type           TEXT    NOT NULL, -- chronic_dark | lamp_outage | line_outage | daytime_burning | camera_fault
    camera_key              TEXT    REFERENCES cameras(camera_key) ON DELETE CASCADE,
    site_code               TEXT    NOT NULL REFERENCES sites(site_code),
    zone_id                 INTEGER REFERENCES zones(id) ON DELETE SET NULL,
    jurisdiction            TEXT    NOT NULL DEFAULT 'municipal', -- municipal | uk_yard | unknown
    status                  TEXT    NOT NULL DEFAULT 'open',      -- open | acknowledged | in_act | resolved | dismissed
    severity                TEXT    NOT NULL DEFAULT 'medium',    -- critical | high | medium | low
    confidence              TEXT    NOT NULL DEFAULT 'medium',    -- high | medium | low
    started_at              TEXT,
    ended_at                TEXT,
    nights_count            INTEGER NOT NULL DEFAULT 0,
    overdue_days            INTEGER NOT NULL DEFAULT 0,
    points_affected         INTEGER NOT NULL DEFAULT 1,
    risk_score              REAL    NOT NULL DEFAULT 0.0,
    d_value                 REAL,
    u0_value                REAL,
    traffic_value           REAL,
    underpayment_rub        REAL    NOT NULL DEFAULT 0.0, -- Карман 1: недоплата по акту U_i
    penalty_44fz_rub        REAL    NOT NULL DEFAULT 0.0, -- Карман 1: пени ч.7 ст.34 44-ФЗ P_i
    energy_loss_rub         REAL    NOT NULL DEFAULT 0.0, -- Карман 2: перерасход кВт·ч E_i
    before_frame_id         INTEGER REFERENCES frames(id),
    after_frame_id          INTEGER REFERENCES frames(id),
    evidence_before_path    TEXT,   -- относительный путь в data/evidence/
    evidence_after_path     TEXT,
    summary                 TEXT    NOT NULL,
    details_json            TEXT    NOT NULL DEFAULT '{}',
    created_at              TEXT    NOT NULL DEFAULT (datetime('now')),
    updated_at              TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE INDEX IF NOT EXISTS idx_inc_type_status ON incidents(incident_type, status);
CREATE INDEX IF NOT EXISTS idx_inc_cam ON incidents(camera_key);
CREATE INDEX IF NOT EXISTS idx_inc_site ON incidents(site_code);
CREATE INDEX IF NOT EXISTS idx_inc_risk ON incidents(risk_score DESC);
CREATE INDEX IF NOT EXISTS idx_inc_jurisdiction ON incidents(jurisdiction);

-- 9. Сформированные акты для МКУ «КСЗ» (DOCX / XLSX)
CREATE TABLE IF NOT EXISTS acts (
    id                      INTEGER PRIMARY KEY AUTOINCREMENT,
    act_number              TEXT    NOT NULL UNIQUE,
    period_start            TEXT    NOT NULL,
    period_end              TEXT    NOT NULL,
    jurisdiction            TEXT    NOT NULL DEFAULT 'municipal',
    incidents_count         INTEGER NOT NULL DEFAULT 0,
    total_underpayment_rub  REAL    NOT NULL DEFAULT 0.0,
    total_penalty_rub       REAL    NOT NULL DEFAULT 0.0,
    total_energy_loss_rub   REAL    NOT NULL DEFAULT 0.0,
    pp1042_potential_rub    REAL    NOT NULL DEFAULT 0.0,
    docx_path               TEXT,
    xlsx_path               TEXT,
    params_snapshot_json    TEXT    NOT NULL DEFAULT '{}',
    notes                   TEXT,
    created_at              TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS act_incidents (
    act_id      INTEGER NOT NULL REFERENCES acts(id) ON DELETE CASCADE,
    incident_id INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    PRIMARY KEY (act_id, incident_id)
);

-- 10. Этап 3: ТЗ контракта, жизненный цикл инцидента без дублей, уведомления, демо-часы, проверки фото
-- (создаются также автоматически при старте бэкенда: backend/app/db.py::migrate)
CREATE TABLE IF NOT EXISTS tz_profiles (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    name            TEXT    NOT NULL,
    source_filename TEXT,
    parser          TEXT    NOT NULL DEFAULT 'default', -- default | rules | gigachat
    rules_json      TEXT    NOT NULL,
    quotes_json     TEXT    NOT NULL DEFAULT '[]',
    is_active       INTEGER NOT NULL DEFAULT 0,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS incident_lifecycle (
    incident_id         INTEGER PRIMARY KEY REFERENCES incidents(id) ON DELETE CASCADE,
    lifecycle_status    TEXT    NOT NULL DEFAULT 'notified', -- notified | claim | resolved_on_time | resolved_overdue
    tz_category         TEXT,
    deadline_hours      REAL    NOT NULL,
    notified_at         TEXT    NOT NULL,
    deadline_at         TEXT    NOT NULL,
    rechecks_count      INTEGER NOT NULL DEFAULT 0,
    last_recheck_at     TEXT,
    last_observation    TEXT,                                -- dark | lit | skipped_day
    resolved_at         TEXT,
    reaction_hours      REAL,
    overdue_days        INTEGER NOT NULL DEFAULT 0,
    claim_opened_at     TEXT,
    underpayment_rub    REAL    NOT NULL DEFAULT 0.0,
    penalty_rub         REAL    NOT NULL DEFAULT 0.0,
    manual_observation  TEXT,                                -- lit | dark (ручная перепроверка оператора)
    sim_repair_hours    REAL,                                -- моделируемое время ремонта (NULL = не чинят)
    is_simulated        INTEGER NOT NULL DEFAULT 1,
    tz_profile_id       INTEGER REFERENCES tz_profiles(id)
);

CREATE INDEX IF NOT EXISTS idx_lc_status ON incident_lifecycle(lifecycle_status);

CREATE TABLE IF NOT EXISTS notifications (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    incident_id     INTEGER NOT NULL REFERENCES incidents(id) ON DELETE CASCADE,
    kind            TEXT    NOT NULL,                        -- notify | claim
    sent_at         TEXT    NOT NULL,
    recipient       TEXT    NOT NULL,
    payload_json    TEXT    NOT NULL
);

CREATE UNIQUE INDEX IF NOT EXISTS idx_notif_unique ON notifications(incident_id, kind);

CREATE TABLE IF NOT EXISTS recheck_log (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    sim_time        TEXT    NOT NULL,
    is_night        INTEGER NOT NULL,
    checked         INTEGER NOT NULL DEFAULT 0,
    still_dark      INTEGER NOT NULL DEFAULT 0,
    resolved        INTEGER NOT NULL DEFAULT 0,
    new_claims      INTEGER NOT NULL DEFAULT 0,
    new_notifications INTEGER NOT NULL DEFAULT 0,
    duplicates_suppressed INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS sim_state (
    key     TEXT PRIMARY KEY,
    value   TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS photo_checks (
    id              INTEGER PRIMARY KEY AUTOINCREMENT,
    original_name   TEXT,
    mode            TEXT    NOT NULL,                        -- ai | fast
    gost_class      TEXT    NOT NULL,
    verdict_code    TEXT,
    verdict_ru      TEXT,
    result_json     TEXT    NOT NULL DEFAULT '{}',
    card_path       TEXT,
    created_at      TEXT    NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS photo_incidents (
    id                    INTEGER PRIMARY KEY AUTOINCREMENT,
    street_key            TEXT    NOT NULL,
    street_name           TEXT    NOT NULL,
    gost_class            TEXT    NOT NULL DEFAULT 'P4',
    status                TEXT    NOT NULL DEFAULT 'notified', -- notified | claim | resolved_on_time | resolved_overdue | ok
    deadline_seconds      REAL    NOT NULL DEFAULT 10.0,
    detected_at           TEXT    NOT NULL,
    deadline_at           TEXT    NOT NULL,
    last_checked_at       TEXT    NOT NULL,
    resolved_at           TEXT,
    reaction_seconds      REAL,
    overdue_seconds       REAL    NOT NULL DEFAULT 0.0,
    checks_count          INTEGER NOT NULL DEFAULT 1,
    notifications_sent    INTEGER NOT NULL DEFAULT 1,
    duplicates_suppressed INTEGER NOT NULL DEFAULT 0,
    points_affected       INTEGER NOT NULL DEFAULT 1,
    underpayment_rub      REAL    NOT NULL DEFAULT 0.0,
    penalty_rub           REAL    NOT NULL DEFAULT 0.0,
    first_verdict_ru      TEXT,
    last_verdict_ru       TEXT,
    first_card_path       TEXT,
    last_card_path        TEXT,
    notes                 TEXT
);

CREATE INDEX IF NOT EXISTS idx_photo_inc_key ON photo_incidents(street_key, status);

CREATE TABLE IF NOT EXISTS auth_sessions (
    token        TEXT PRIMARY KEY,
    username     TEXT NOT NULL,
    full_name    TEXT NOT NULL,
    role         TEXT NOT NULL,
    role_label   TEXT NOT NULL,
    logged_in_at TEXT NOT NULL
);
