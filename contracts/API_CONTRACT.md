# REST API контракт «Светоконтроль» (v1)

Базовый префикс: `/api/v1`. Формат: JSON (UTF-8), даты — ISO 8601 (`YYYY-MM-DD` или `YYYY-MM-DDTHH:MM:SS`).
Зеркальные типы: [../backend/app/schemas.py](../backend/app/schemas.py) и [../frontend/src/types/api.ts](../frontend/src/types/api.ts).
Все `camera_key` — URL-безопасные (`CENTRALPARK-10`, без `#`).

---

## 1. Обзор и бенчмарк

### `GET /api/v1/overview`
Сводные KPI для верхней панели дашборда.

**Ответ `200 OK`:**
```json
{
  "cameras_total": 562,
  "cameras_by_quality": {
    "timeseries": 120,
    "snapshot": 390,
    "insufficient": 37,
    "broken": 15
  },
  "cameras_by_jurisdiction": {
    "municipal": 522,
    "uk_yard": 0,
    "unknown": 40
  },
  "night_ir_share_avg": 0.39,
  "incidents_open_by_type": {
    "chronic_dark": 84,
    "lamp_outage": 12,
    "line_outage": 1,
    "daytime_burning": 3,
    "camera_fault": 15
  },
  "economics_observed": {
    "underpayment_rub": 48200.0,
    "penalty_44fz_rub": 1940.0,
    "energy_loss_rub": 6420.0
  },
  "economics_extrapolated_annual": {
    "city_factor": 18.2,
    "annual_effect_rub": 3620000.0,
    "annual_system_cost_rub": 383333.0,
    "payback_months": 1.27
  },
  "benchmark": {
    "last_stage": "scout",
    "frames_processed": 13488,
    "duration_sec": 214.5,
    "ms_per_frame": 15.9,
    "est_city_daily_minutes": 6.1,
    "device": "cuda:0"
  }
}
```

### `GET /api/v1/sites`
Список площадок (`CENTRALPARK`, `SOVETSKAYA12P`, `DVORSERV`, ...) со сводкой по темноте, риску и инцидентам.

---

## 2. Камеры и зоны

### `GET /api/v1/cameras`
Список камер с фильтрацией и сортировкой.

**Query-параметры:**
- `site_code` (опц.)
- `series_quality`: `timeseries | snapshot | insufficient | broken`
- `jurisdiction`: `municipal | uk_yard | unknown`
- `has_incidents`: `true | false`
- `q`: поиск по `camera_id` / названию площадки
- `sort_by`: `risk_score | d_cam | night_ir_share | persons_mean | camera_key` (по умолчанию `risk_score`)
- `order`: `desc | asc`
- `limit` (1..500, default 50), `offset` (default 0)

**Ответ `200 OK`:** `{ "total": 562, "items": [ CameraSummary, ... ] }`

### `GET /api/v1/cameras/{camera_key}`
Полная карточка камеры: метаданные, зоны контроля, последние инциденты, сводка по 30 ночам (`nights`) и превью-кадры (`preview_night_frame_id`, `preview_day_frame_id`).

### `GET /api/v1/cameras/{camera_key}/nights`
Временной ряд по ночам (`camera_nights`) для графика яркости `e_night_median`, `baseline_e`, `u0_median`, `ir_share`, `persons_mean`.

### `PATCH /api/v1/cameras/{camera_key}`
Ручная правка метаданных для демо (например, уточнение `jurisdiction` для `DVORSERV` или калибровка `lux_calibration_factor`).

### `PUT /api/v1/cameras/{camera_key}/zones/{zone_id}`
Обновление полигона зоны, класса ГОСТ (`P1..P6 | ROAD`) или `length_m` (длина участка для Кармана 3).

---

## 3. Инциденты

### `GET /api/v1/incidents`
Реестр инцидентов с фильтрами.

**Query-параметры:**
- `incident_type`: `chronic_dark | lamp_outage | line_outage | daytime_burning | camera_fault`
- `status`: `open | acknowledged | in_act | resolved | dismissed`
- `severity`: `critical | high | medium | low`
- `confidence`: `high | medium | low`
- `jurisdiction`: `municipal | uk_yard | unknown`
- `site_code`, `camera_key`
- `sort_by`: `risk_score | underpayment_rub | nights_count | created_at`
- `limit`, `offset`

**Ответ `200 OK`:** `{ "total": 115, "items": [ IncidentItem, ... ] }`

### `GET /api/v1/incidents/{incident_id}`
Детальная карточка инцидента со ссылками на фото «до / после» (`/api/v1/frames/{id}/image` или `/api/v1/evidence/{filename}`) и расшифровкой формулы расчёта (`details`).

### `PATCH /api/v1/incidents/{incident_id}`
Смена статуса (`open → acknowledged → in_act | resolved | dismissed`) и правка комментария.

---

## 4. Кадры и улики (чтение из `.tar` без распаковки)

### `GET /api/v1/frames/{frame_id}/image`
Отдаёт `image/jpeg` напрямую из 126 ГБ `.tar` по `(tar_offset, tar_size)` через `seek+read` с опциональным ресайзом:
- Query `width`: `320 | 640 | 960 | 1280` (по умолчанию `960`, `0` = оригинал).
- Query `overlay`: `none | zone | heatmap` (по умолчанию `none`; `zone` рисует полигон тротуара, `heatmap` — карту провалов яркости поверх кадра).
- Заголовок `Cache-Control: public, max-age=86400`.

### `GET /api/v1/evidence/{path}`
Отдаёт сохранённые превью-улики из `data/evidence/` (`image/jpeg`).

---

## 5. Экономика (3 кармана бюджета) и калькулятор «что если»

### `GET /api/v1/economics`
Возвращает полный расчёт по трём карманам с явной пометкой `scope: "observed" | "extrapolated"`, сметой затрат системы (On-Premise и Облако) и окупаемостью.

**Query-параметры (опциональные, для живого калькулятора на защите):**
- `cb_key_rate` (по умолчанию `0.16`)
- `repair_deadline_days` (по умолчанию `2`)
- `tariff_day_rub_kwh` (по умолчанию `7.48`)
- `jurisdiction` (по умолчанию `municipal` — исключает `uk_yard` из акта КСЗ!)
- `deployment_mode`: `on_premise | cloud`

### `GET /api/v1/economics/dark-priority`
Карман 3: ранжированный список зон `chronic_dark` по индексу риска `R` с оценкой числа требуемых опор (если задана `length_m`) для планирования бюджета на освещение тёмных тротуаров.

---

## 6. Генерация и скачивание актов (МКУ «КСЗ», 44-ФЗ)

### `GET /api/v1/acts`
Список ранее сформированных актов.

### `POST /api/v1/acts/generate`
Генерирует новый акт в форматах **DOCX** (с фотофиксацией «до/после», таблицей простоев и юридической ссылкой на ст. 34, 94 44-ФЗ и ПП РФ № 1042) и **XLSX** (ведомость по камерам).

**Body:**
```json
{
  "period_start": "2026-10-26",
  "period_end": "2026-11-25",
  "jurisdiction": "municipal",
  "incident_ids": null,
  "include_chronic_dark": true,
  "notes": "Пилотный аудит по архиву АПК Безопасный город"
}
```
Если `incident_ids` равен `null`, берутся все `open` / `acknowledged` инциденты указанной юрисдикции за период.

**Ответ `201 Created`:** объект `ActSummary` со ссылками на скачивание.

### `GET /api/v1/acts/{act_id}/download?format=docx|xlsx`
Возвращает файл (`application/vnd.openxmlformats-officedocument.wordprocessingml.document` или `.spreadsheetml.sheet`).

---

## 7. Новые эндпоинты после консультации жюри (ТЗ, жизненный цикл, статистика, проверка фото)

### `POST /api/v1/tz/parse`
Загрузка файла ТЗ контракта (`.docx` / `.txt`) или сырого текста. ИИ (GigaChat API + парсер правил) извлекает параметры контракта: сумму, период, норматив горения (`≥95%`), сроки устранения по категориям улиц и подсветке, формулу штрафов/пеней.

### `POST /api/v1/tz/apply`
Применяет извлечённые из ТЗ критерии к активной конфигурации и пересчитывает предельные сроки (`deadline_at`) и суммы претензий по открытым инцидентам.

### `POST /api/v1/incidents/recheck`
Имитация/выполнение периодической перепроверки (раз в 2 часа) с **дедупликацией**:
- если проблема уже открыта по `(camera_key, zone_id, incident_type)` → **новое уведомление НЕ создаётся**, увеличивается `rechecks_count`, таймер продолжает идти;
- если срок по ТЗ истёк и свет не появился → статус переходит в `claim` (**Претензия**);
- если свет восстановился → статус `resolved_on_time` (**Решён в срок**, фиксируется `reaction_hours`) или `resolved_overdue` (**Решён с просрочкой**, фиксируется `overdue_days`).

### `GET /api/v1/stats/reaction`
Статистика реагирования подрядчика: среднее время устранения (MTTR, часы), число и % решённых в срок, число просроченных, число активных претензий, текущий % действующих светильников vs норматив ТЗ (95%).

### `POST /api/v1/check-photo`
Живая проверка любого загруженного фото (`multipart/form-data`, для теста жюри / фото из группы «Освещение города»): прогон через 4 локальные нейросети + фильтр дождя/водяных знаков + опциональная верификация GigaChat Vision → возвращает JSON с вердиктом и готовую карточку-визуализацию (в т.ч. режим `street` или `architectural` подсветки).

### 7.1. Реализованные маршруты Этапа 3 (backend/app/main.py)
| Метод | Путь | Назначение |
|---|---|---|
| POST | `/api/v1/tz/parse` | multipart `file` (.docx/.txt) или form `text` → `TzParseResponse` (parser `gigachat`/`rules`, extracted, effective_rules, quotes) |
| POST | `/api/v1/tz/apply` | `{profile_id, overrides?}` → активирует профиль, пересчитывает `deadline_at` → `{rules, retimed_incidents}` |
| POST | `/api/v1/tz/manual` | `{rules, name?}` — ручной ввод параметров ТЗ (вкл. `recheck_hours`), сразу применяется |
| POST | `/api/v1/tz/reset` | вернуться к `[tz_default]` |
| GET | `/api/v1/tz` | `TzStateResponse` (активные правила, история профилей) |
| GET | `/api/v1/tz/sample` | демо-фрагмент ТЗ (txt) |
| POST | `/api/v1/lifecycle/start` | подтверждение серией кадров (фильтр фар) → постановка на контроль, 1 уведомление `notify` только по подтверждённым |
| POST | `/api/v1/incidents/recheck` | `{until_next?: bool, advance_hours?}` — прыжок к следующей вечерней проверке или сдвиг демо-часов → `RecheckResponse` |
| POST | `/api/v1/incidents/{id}/observation` | `{observation: "lit"/"dark"/null}` — ручная перепроверка оператора |
| GET | `/api/v1/lifecycle?status=` | `LifecycleResponse` (stats + items + recheck_log) |
| POST | `/api/v1/lifecycle/reset` | сброс демо-часов и уведомлений |
| GET | `/api/v1/stats/reaction` | `ReactionStats` |
| POST | `/api/v1/check-photo` | multipart `file`, опционально `mode` (`detailed`/`fast`), `gost_class`, `deadline_seconds`, `street_name` → `PhotoCheckResponse` + `card_url` + `incident_record` |
| GET | `/api/v1/photo-incidents` | `PhotoIncidentsResponse` (отдельный журнал проверенных фото, автозакрытие ДО→ПОСЛЕ, фактическая просрочка) |
| DELETE | `/api/v1/photo-incidents` / `/{id}` | очистить журнал фото / удалить одну запись |
| GET | `/api/v1/photo-incidents/export?format=xlsx|docx` | ведомость фактов по проверенным фото (DOCX с фото ДО/ПОСЛЕ или XLSX) |
| GET / PUT | `/api/v1/settings` | глобальные настройки проверки (`photo_mode`, `photo_deadline_seconds`, `auto_gost_by_camera`, `default_gost_class`, `closed_contour`) |
| POST | `/api/v1/auth/login` | `{username, password}` → `{token, user}` (сессия хранится в SQLite `auth_sessions`) |
| POST | `/api/v1/auth/logout` | закрыть сессию по Bearer-токену |
| GET | `/api/v1/auth/me` | текущий вошедший пользователь по Bearer-токену |
| GET | `/api/v1/auth/demo-accounts` | список учётных записей закрытого контура (без паролей) |
| GET | `/api/v1/dashboard` | синоним `/api/v1/overview`, включает блок `management` (`kpi_triggers`, `system_activity`, `period_comparison`, `work_facts`) и статус `closed_contour` |
| GET | `/api/v1/camera-maintenance` | реестр камер с загрязнением/паутиной/перекрытием ветками для службы ТО АПК «Безопасный город» (`camera_fault`) |
| GET | `/api/v1/camera-maintenance/export?format=docx|xlsx` | ведомость ТО камер для службы эксплуатации АПК «БГ» (DOCX с фото + XLSX) |
| GET | `/api/v1/checks/{name}`, `/api/v1/tests/{name}` | карточки проверок / my_tests |
| GET | `/api/v1/health` | `{ok, ai_available, ai_busy, closed_contour, contour_label, gigachat_available}` |

Уникальность уведомлений гарантирована индексом `notifications(incident_id, kind)`.
В режиме закрытого контура (`security.closed_contour = true`) внешние облачные API (включая GigaChat) отключены (`gigachat_available = false`). Отчёты DOCX/XLSX формируются строго по фактам исполнения работ и часам просрочки (возможная экономия указывается отдельной справочной строкой; программа не начисляет штрафы и пени).

---

## 8. Ошибки (единый формат)
`400 / 404 / 422 / 500`:
```json
{
  "detail": "Камера CENTRALPARK-999 не найдена"
}
```
