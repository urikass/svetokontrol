# План реализации по этапам (Этапы 1–5) и распределение по ИИ

> **Общее правило для всех этапов:** перед началом работы модель читает `docs/ARCHITECTURE.md`, `docs/METRICS.md`, `docs/DATA_FINDINGS.md`, `config/settings.toml` и `db/schema.sql`. Не распаковываем 126 ГБ `.tar` — читаем кадры строго по `tar_offset` / `tar_size`.

---

## Этап 1. Разведка архива, QC и реальные временные ряды (`ml/scout`)
**Модель:** **Claude Sonnet 5.5 (High)** или **Carbon (High)**  
**Цель:** понять, сколько из 562 камер имеют реальные многосуточные ряды (`timeseries`), сколько — `snapshot` / `broken`, отсеять битые камеры и штамп 2000 г., записать реальный бенчмарк скорости.

**Что создать:**
- `svetokontrol/ml/tario.py` — потокобезопасное чтение JPEG по `(tar_offset, tar_size)`.
- `svetokontrol/ml/config.py` — загрузка `config/settings.toml` (`tomllib`).
- `svetokontrol/ml/ingest.py` — инициализация `data/svetokontrol.db` из `db/schema.sql`, заполнение `sites`, `cameras`, `frames` из `tar_index.csv` (166 920 строк).
- `svetokontrol/ml/ocr_osd.py` — вырезание верхней/нижней полосы OSD + `rapidocr-onnxruntime` + парсер дат (вкл. `30-11-2026 Mon 05:50:47`, `2026-11-27 02:51:51`, год 2000).
- `svetokontrol/ml/qc.py` + `svetokontrol/ml/series.py` — прогон **24 равномерно распределённых кадров на камеру** (~13,5 тыс. кадров): `dHash`, `chroma`, `Y'`, `Laplacian`, `astral`, `sun_consistency`, `series_quality`.
- `svetokontrol/ml/run_pipeline.py` (`--stage ingest|scout|full`).

**Критерий готовности:** в консоли короткая сводка: распределение `series_quality` (сколько `timeseries` / `snapshot` / `broken`), топ-10 битых камер, среднее `ms_per_frame` (записано в `pipeline_runs`).

**Готовый промпт для старта Этапа 1:**
```text
Открываем проект C:\Users\olesa\.gemini\antigravity\scratch\kantkod\svetokontrol.
Прочитай docs/ARCHITECTURE.md, docs/DATA_FINDINGS.md, docs/METRICS.md (§1–4), config/settings.toml и db/schema.sql.
Выполни Этап 1: настрой Python venv (проверь поддержку torch/ultralytics/rapidocr под py 3.14 или поставь 3.12), реализуй ml/tario.py, ml/config.py, ml/ingest.py, ml/ocr_osd.py, ml/qc.py, ml/series.py и CLI ml/run_pipeline.py.
Запусти ingest + scout (24 кадра на камеру, без распаковки .tar!) и выведи компактную сводку: сколько камер timeseries/snapshot/insufficient/broken, какие fault_flags нашлись и реальную скорость ms_per_frame.
```

---

## Этап 2. CV-математика: маски, ГОСТ `U0`, трафик (YOLO) и детекция инцидентов
**Модель:** **Neon (High / Extra High)** или **Claude Opus 5.5 (High)**  
**Цель:** получить чистые метрики `u0_img`, `d_cam`, `persons_mean`, `risk_score`, реальные инциденты (поломки, тёмные тротуары, залипший свет), сохранённые улики `data/evidence/` и посчитанные 3 кармана экономики.

**Что создать:**
- `svetokontrol/ml/masks.py` — генерация базовых зон (SegFormer-b0 по дневному кадру, fallback нижние 55% кадра для камер без дня).
- `svetokontrol/ml/metrics.py` — линейная яркость `L`, `e_mean`, `e_min`, `u0_img`, `dark_share`, `lamp_blobs`, `d_frame` строго по `docs/METRICS.md` §6–7.
- `svetokontrol/ml/traffic.py` — `YOLO11n` (`person`, `conf ≥ 0.35`, CUDA на RTX 3050 Ti) → только счётчик `persons_count` и `traffic_norm`.
- `svetokontrol/ml/detect.py` — агрегация `camera_nights`, скользящий `baseline` (7 ночей), правила 5 типов инцидентов (§10), сохранение JPEG-улик «до/после» в `data/evidence/`.
- `svetokontrol/ml/economics.py` — расчёт `underpayment_rub`, `penalty_44fz_rub`, `energy_loss_rub` для каждого инцидента (§11).

**Критерий готовности:** заполненная БД `data/svetokontrol.db`, минимум 15–20 наглядных кейсов с уликами «до/после» в `data/evidence/`, проверенных глазами (без ложных срабатываний на фары/снег), записан бенчмарк скорости GPU.

**Готовый промпт для старта Этапа 2:**
```text
Продолжаем проект C:\Users\olesa\.gemini\antigravity\scratch\kantkod\svetokontrol.
Прочитай docs/METRICS.md (§5–11), db/schema.sql и config/settings.toml.
Выполни Этап 2: реализуй ml/masks.py, ml/metrics.py, ml/traffic.py (CUDA на RTX 3050 Ti, только класс person), ml/detect.py и ml/economics.py.
Прогони полный пайплайн по валидным камерам, сохрани улики в data/evidence/ и выведи топ-10 самых сильных инцидентов (по risk_score и по удержаниям в рублях) для визуальной проверки.
```

---

## Этап 3. Бэкенд FastAPI + Генератор актов 44-ФЗ (DOCX/XLSX)
**Модель:** **Claude Sonnet 5.5 (Med–High)** или **Carbon (Med–High)**  
**Цель:** поднять REST API строго по `contracts/API_CONTRACT.md` и `backend/app/schemas.py`, стримить кадры из `.tar` по `offset` с оверлеем зон/тепловой карты, и по кнопке генерировать настоящий акт для МКУ «КСЗ».

**Что создать:**
- `svetokontrol/backend/app/db.py` — пул/подключение SQLite (WAL), загрузка `settings.toml`.
- `svetokontrol/backend/app/images.py` — чтение кадра из `.tar` по `frame_id`, ресайз, рендер `overlay=zone|heatmap`.
- `svetokontrol/backend/app/economics_api.py` — интерактивный пересчёт 3 карманов (`observed` vs `extrapolated`) с query-переопределениями параметров.
- `svetokontrol/backend/app/acts.py` — генерация **DOCX-акта** (шапка МКУ «КСЗ», сводка нарушений, фото «до/после», расчёт недоплаты ст. 94 и пеней ч. 7 ст. 34 44-ФЗ, справка ПП № 1042) и **XLSX-ведомости**.
- `svetokontrol/backend/app/main.py` — все роуты из `contracts/API_CONTRACT.md` + CORS.

**Критерий готовности:** `uvicorn app.main:app` поднимается, `/docs` открывается, pytest проходит smoke-тесты всех эндпоинтов, акт DOCX и XLSX скачиваются и открываются без ошибок.

---

## Этап 4. Веб-дашборд для защиты (React + Vite + Tailwind)
**Модель:** **Claude Sonnet 5.5 (High)** (каркас и экраны) + **Hydrogen (Med)** (мелкие компоненты, стили, тексты)  
**Цель:** чистый, убедительный интерфейс для 2-минутного живого демо перед жюри.

**4 главных экрана (+ живая песочница жюри и загрузка ТЗ):**
1. **Живая проверка фото жюри + Обзор:** drag-and-drop любого фото (с водяным знаком, в дождь, из группы «Освещение города» / MAX, уличный свет или архитектурная подсветка) → 4 локальные нейросети + опц. GigaChat Vision; KPI по 562 камерам + карта Калининграда (OSM с координатами и азимутом).
2. **Загрузка ТЗ контракта (ИИ-настройка):** загрузка `.docx`/`.txt` ТЗ → GigaChat/парсер вытаскивает сроки по категориям, ≥95% и санкции → пересчёт всей системы под любой контракт/регион.
3. **Жизненный цикл инцидента + дедупликация:** 1 уведомление со скриншотом (6 полей), симуляция повторной проверки (+2 ч без спама, таймер тикает), автозакрытие (`Решён в срок` / `С просрочкой`) или `Претензия`.
4. **Статистика реагирования + Ежемесячный претензионный отчёт:** MTTR, % в срок vs просрочено, таблица для претензии (дата начала, дата завершения, дни просрочки, сумма) + скачивание `.docx` и `.xlsx`.

---

## Этап 5. Интеграция, сквозная проверка и синхронизация цифр с презентацией
**Модель:** **Orchestrator** (координация) + **Hydrogen (Low–Med)** (правки, README, скрипт запуска)  
**Цель:** скрипт запуска одной командой (`start_demo.ps1`), e2e-прогон сценария защиты за 2 минуты, перенос **реальных** цифр из БД (а не оценок!) на 10 слайдов презентации.
