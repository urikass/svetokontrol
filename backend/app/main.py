"""FastAPI-бэкенд «Светоконтроль» (Этап 3) поверх data/svetokontrol.db и data/evidence/.

Запуск из корня проекта:  .venv/bin/uvicorn backend.app.main:app --port 8000
Дашборд (собранный frontend/dist) отдаётся на «/», API — на «/api/v1/*», Swagger — на «/docs».
"""

from __future__ import annotations

import datetime as dt
import json
import math
import pathlib
import secrets
import sqlite3
from typing import Any, Optional

from fastapi import Body, Depends, FastAPI, File, Form, Header, HTTPException, Query, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles

from .db import PROJECT_ROOT, connect, get_cfg, get_conn, migrate, path_from_cfg
from . import acts as actsmod, gigachat, lifecycle, maintenance, photo, tz as tzmod
from .schemas import ActGenerateRequest, CameraPatchRequest, IncidentPatchRequest, ZoneUpdateRequest

from ml.economics import compute_economics_summary

app = FastAPI(title="Светоконтроль API", version="1.1", description="Контроль наружного освещения в закрытом контуре АПК «Безопасный город»")
app.add_middleware(CORSMiddleware, allow_origins=["*"], allow_methods=["*"], allow_headers=["*"])
API = "/api/v1"

# ---------- 0. Авторизация (закрытая система, не проходной двор) ----------

_DEMO_USERS: dict[str, dict[str, str]] = {
    "operator": {
        "password": "sveto2026",
        "username": "operator",
        "full_name": "Смирнова Е.А.",
        "role": "operator",
        "role_label": "Инженер-оператор МКУ «КСЗ»",
    },
    "director": {
        "password": "sveto2026",
        "username": "director",
        "full_name": "Петров А.В.",
        "role": "director",
        "role_label": "Руководитель отдела контроля МКУ «КСЗ»",
    },
    "admin": {
        "password": "admin",
        "username": "admin",
        "full_name": "Администратор АПК «БГ»",
        "role": "admin",
        "role_label": "Администратор закрытого контура",
    },
}
_AUTH_PUBLIC_PREFIXES = (
    f"{API}/auth/",
    f"{API}/health",
)


def _extract_token(authorization: Optional[str]) -> Optional[str]:
    if not authorization:
        return None
    parts = authorization.strip().split(" ", 1)
    if len(parts) == 2 and parts[0].lower() == "bearer":
        return parts[1].strip()
    return authorization.strip()


def _session_user(conn: sqlite3.Connection, token: Optional[str]) -> Optional[dict[str, Any]]:
    if not token:
        return None
    r = conn.execute("SELECT username, full_name, role, role_label, logged_in_at FROM auth_sessions WHERE token = ?", (token,)).fetchone()
    return dict(r) if r else None


@app.middleware("http")
async def _auth_guard(request: Request, call_next):
    """Если в [security] settings.toml включён require_auth = true, защищает все /api/v1/* Bearer-токеном
    (или query-параметром ?token=... для <img> и прямых ссылок на выгрузки)."""
    path = request.url.path
    if (
        get_cfg().get("security", {}).get("require_auth", False)
        and path.startswith(f"{API}/")
        and not any(path.startswith(p) for p in _AUTH_PUBLIC_PREFIXES)
        and request.method != "OPTIONS"
    ):
        tok = _extract_token(request.headers.get("authorization")) or request.query_params.get("token")
        conn = connect()
        try:
            user = _session_user(conn, tok)
        finally:
            conn.close()
        if not user:
            return JSONResponse({"detail": "Требуется вход в систему (Bearer-токен)"}, status_code=401)
    return await call_next(request)


@app.post(f"{API}/auth/login")
def auth_login(payload: dict[str, Any] = Body(...), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    username = str(payload.get("username") or "").strip().lower()
    password = str(payload.get("password") or "")
    u = _DEMO_USERS.get(username)
    if not u or u["password"] != password:
        raise HTTPException(401, "Неверный логин или пароль")
    token = secrets.token_urlsafe(24)
    logged_in_at = dt.datetime.now().isoformat(timespec="seconds")
    user_info = {
        "username": u["username"],
        "full_name": u["full_name"],
        "role": u["role"],
        "role_label": u["role_label"],
        "logged_in_at": logged_in_at,
    }
    conn.execute(
        "INSERT OR REPLACE INTO auth_sessions (token, username, full_name, role, role_label, logged_in_at) VALUES (?, ?, ?, ?, ?, ?)",
        (token, u["username"], u["full_name"], u["role"], u["role_label"], logged_in_at),
    )
    conn.commit()
    return {"token": token, "user": user_info}


@app.post(f"{API}/auth/logout")
def auth_logout(authorization: Optional[str] = Header(default=None), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    tok = _extract_token(authorization)
    if tok:
        conn.execute("DELETE FROM auth_sessions WHERE token = ?", (tok,))
        conn.commit()
    return {"ok": True}


@app.get(f"{API}/auth/me")
def auth_me(authorization: Optional[str] = Header(default=None), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    user = _session_user(conn, _extract_token(authorization))
    if not user:
        raise HTTPException(401, "Требуется вход в систему")
    return {"user": user}


@app.get(f"{API}/auth/demo-accounts")
def auth_demo_accounts() -> list[dict[str, str]]:
    """Список учётных записей закрытого контура (без паролей)."""
    return [
        {"username": u["username"], "full_name": u["full_name"], "role": u["role"], "role_label": u["role_label"]}
        for u in _DEMO_USERS.values()
    ]


# ---------- Настройки системы (задаются 1 раз по ТЗ, а не на каждом фото) ----------

@app.get(f"{API}/settings")
def get_settings(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return photo.get_app_settings(conn)


@app.put(f"{API}/settings")
def put_settings(payload: dict[str, Any] = Body(...), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return photo.save_app_settings(conn, payload)


@app.on_event("startup")
def _startup() -> None:
    migrate()
    import threading
    threading.Thread(target=photo.warmup, daemon=True).start()


# ---------- helpers ----------

def _site_names(conn: sqlite3.Connection) -> dict[str, str]:
    return {r["site_code"]: r["display_name"] for r in conn.execute("SELECT site_code, display_name FROM sites")}


def _ev_url(name: Optional[str]) -> Optional[str]:
    return f"{API}/evidence/{name}" if name else None


def _incident(conn: sqlite3.Connection, r: sqlite3.Row, names: dict[str, str]) -> dict[str, Any]:
    d = dict(r)
    cam = conn.execute("SELECT camera_id FROM cameras WHERE camera_key = ?", (d["camera_key"],)).fetchone()
    d["camera_id"] = cam["camera_id"] if cam else None
    d["site_display_name"] = names.get(d["site_code"], d["site_code"])
    d["details"] = json.loads(d.pop("details_json") or "{}")
    d["evidence_before_url"] = _ev_url(d.pop("evidence_before_path"))
    d["evidence_after_url"] = _ev_url(d.pop("evidence_after_path"))
    lc = conn.execute("SELECT * FROM incident_lifecycle WHERE incident_id = ?", (d["id"],)).fetchone()
    d["lifecycle"] = dict(lc) if lc else None
    return d


def _camera_summary(conn: sqlite3.Connection, r: sqlite3.Row, names: dict[str, str]) -> dict[str, Any]:
    d = dict(r)
    d["site_display_name"] = names.get(d["site_code"], d["site_code"])
    d["fault_flags"] = json.loads(d.pop("fault_flags_json") or "[]")
    d["has_osd"] = bool(d["has_osd"])
    d["incidents_open"] = conn.execute(
        "SELECT COUNT(*) FROM incidents WHERE camera_key = ? AND status IN ('open','acknowledged','in_act')", (d["camera_key"],)
    ).fetchone()[0]
    ev = conn.execute("SELECT evidence_after_path FROM incidents WHERE camera_key = ? AND evidence_after_path IS NOT NULL LIMIT 1", (d["camera_key"],)).fetchone()
    d["evidence_url"] = _ev_url(ev["evidence_after_path"]) if ev else None
    return d


def _eco(conn: sqlite3.Connection, **kw: Any) -> dict[str, Any]:
    clean = {k: v for k, v in kw.items() if v is not None}
    return compute_economics_summary(conn, get_cfg(), **clean)


# ---------- 1. Главная / управленческий дашборд ----------

@app.get(f"{API}/overview")
@app.get(f"{API}/dashboard")
def overview(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    cfg = get_cfg()
    sec = cfg.get("security", {})
    q = lambda sql: {r[0]: r[1] for r in conn.execute(sql)}  # noqa: E731
    eco = _eco(conn)
    lifecycle.ensure_started(conn)
    lc_stats = lifecycle.reaction_stats(conn)
    run = conn.execute("SELECT * FROM pipeline_runs WHERE stage = 'full' ORDER BY id DESC LIMIT 1").fetchone() \
        or conn.execute("SELECT * FROM pipeline_runs ORDER BY id DESC LIMIT 1").fetchone()
    scout = conn.execute("SELECT * FROM pipeline_runs WHERE stage = 'scout' ORDER BY id DESC LIMIT 1").fetchone()
    e = cfg["economics"]
    per_day = int(e["city_cameras_total"]) * int(e["frames_per_camera_day"])
    bench = None
    est_daily_min = 0.0
    if run:
        est_daily_min = round(per_day * (run["ms_per_frame"] or 0) / 60000.0, 1)
        bench = {
            "last_stage": run["stage"], "frames_processed": run["frames_processed"], "duration_sec": run["duration_sec"],
            "ms_per_frame": run["ms_per_frame"], "device": run["device"],
            "est_city_daily_minutes": est_daily_min,
            "scout_ms_per_frame": scout["ms_per_frame"] if scout else None,
            "frames_per_day_total": per_day,
        }
    regimes = q("SELECT regime, COUNT(DISTINCT camera_key) FROM frames WHERE processed_stage = 'full' GROUP BY regime")
    cameras_total = conn.execute("SELECT COUNT(*) FROM cameras").fetchone()[0]
    inc_by_type = q("SELECT incident_type, COUNT(*) FROM incidents WHERE status != 'dismissed' GROUP BY 1")
    lamp_outages = int(inc_by_type.get("lamp_outage", 0))
    chronic_dark = int(inc_by_type.get("chronic_dark", 0))
    camera_faults = int(inc_by_type.get("camera_fault", 0))

    # Загрузка ИИ и активность операторов для руководителя (понятным бизнес-языком, без CPU/GPU)
    ai_busy = photo.is_busy()
    base_load_pct = min(92, max(12, round((est_daily_min / 600.0) * 100))) if est_daily_min > 0 else 18
    ai_load_pct = 100 if ai_busy else base_load_pct
    sessions_cnt = conn.execute("SELECT COUNT(DISTINCT username) FROM auth_sessions").fetchone()[0]
    active_users = max(1, int(sessions_cnt or 0))
    potential_savings_ref = round(
        float(eco["pocket1_observed"]["underpayment_rub"]) + float(eco["pocket1_observed"]["penalty_44fz_rub"]), 2
    )

    management = {
        "kpi_triggers": [
            {
                "key": "lamp_outage",
                "label": "Подозрения на отказ освещения",
                "count": lamp_outages,
                "severity": "critical" if lamp_outages > 0 else "ok",
                "route": "/incidents?incident_type=lamp_outage",
            },
            {
                "key": "active_claims",
                "label": "Просроченные работы (на комиссию)",
                "count": int(lc_stats["active_claims"]),
                "severity": "warning" if lc_stats["active_claims"] > 0 else "ok",
                "route": "/control?status=claim",
            },
            {
                "key": "resolved_on_time",
                "label": "Выполнено в срок",
                "count": int(lc_stats["resolved_on_time"]),
                "severity": "ok",
                "route": "/control?status=resolved_on_time",
            },
            {
                "key": "chronic_dark",
                "label": "Тёмные участки (план доосвещения)",
                "count": chronic_dark,
                "severity": "info",
                "route": "/incidents?incident_type=chronic_dark",
            },
            {
                "key": "camera_fault",
                "label": "Камеры на ТО (АПК «БГ»)",
                "count": camera_faults,
                "severity": "warning" if camera_faults > 0 else "ok",
                "route": "/incidents?incident_type=camera_fault",
            },
        ],
        "system_activity": {
            "active_users_online": active_users,
            "ai_load_percent": ai_load_pct,
            "ai_status_ru": "В обработке фото" if ai_busy else f"Готов к работе (загрузка {ai_load_pct}%)",
            "queue_pending": 1 if ai_busy else 0,
            "cameras_monitored": cameras_total,
            "capacity_recommendation_ru": (
                "Высокая загрузка модуля ИИ — рекомендуется планировать расширение серверных мощностей."
                if ai_load_pct >= 75
                else f"Запас мощности достаточен ({100 - ai_load_pct}% свободно) — расширение сервера не требуется."
            ),
        },
        "period_comparison": {
            "current_period_label": "Текущий период (ноябрь 2026)",
            "previous_period_label": "Прошлый период (октябрь 2026, ориентир)",
            "burning_share_current_pct": round(float(lc_stats["burning_share_observed"]) * 100.0, 1),
            "burning_norm_pct": round(float(lc_stats["burning_norm"]) * 100.0, 1),
            "outages_current": lamp_outages,
            "outages_previous_ref": max(lamp_outages + 5, round(lamp_outages * 1.2)),
            "resolved_on_time_current": int(lc_stats["resolved_on_time"]),
            "resolved_overdue_current": int(lc_stats["resolved_overdue"]),
            "overdue_open_current": int(lc_stats["active_claims"]),
            "mttr_hours_current": lc_stats["mttr_hours"],
            "is_previous_simulated": True,
        },
        "work_facts": {
            "on_control": int(lc_stats["incidents_on_control"]),
            "in_progress": int(lc_stats["active"]),
            "resolved_on_time": int(lc_stats["resolved_on_time"]),
            "resolved_overdue": int(lc_stats["resolved_overdue"]),
            "overdue_open": int(lc_stats["active_claims"]),
            "potential_savings_ref_rub": potential_savings_ref,
            "disclaimer_ru": "Программа фиксирует факты нарушений и часы просрочки; решение об удержаниях принимает комиссия.",
        },
    }

    return {
        "cameras_total": cameras_total,
        "cameras_night": conn.execute("SELECT COUNT(*) FROM cameras WHERE d_cam IS NOT NULL").fetchone()[0],
        "cameras_by_quality": q("SELECT series_quality, COUNT(*) FROM cameras GROUP BY 1"),
        "cameras_by_jurisdiction": q("SELECT jurisdiction, COUNT(*) FROM cameras GROUP BY 1"),
        "regimes": regimes,
        "night_ir_share_avg": conn.execute("SELECT ROUND(AVG(night_ir_share), 3) FROM cameras WHERE night_ir_share IS NOT NULL").fetchone()[0],
        "incidents_open_by_type": inc_by_type,
        "incidents_by_site": [dict(r) for r in conn.execute(
            """SELECT s.site_code, s.display_name, SUM(i.incident_type = 'lamp_outage') AS lamp_outage,
                      SUM(i.incident_type = 'chronic_dark') AS chronic_dark
               FROM incidents i JOIN sites s ON s.site_code = i.site_code GROUP BY s.site_code ORDER BY COUNT(*) DESC""")],
        "economics_observed": {
            "underpayment_rub": eco["pocket1_observed"]["underpayment_rub"],
            "penalty_44fz_rub": eco["pocket1_observed"]["penalty_44fz_rub"],
            "potential_savings_ref_rub": potential_savings_ref,
            "energy_loss_rub": eco["pocket2_observed"]["energy_loss_rub"],
        },
        "economics_extrapolated_annual": {
            "city_factor": eco["city_factor"], "annual_effect_rub": eco["annual_effect_extrapolated_rub"],
            "annual_system_cost_rub": eco["system_cost"]["annual_total_cost_rub"],
            "payback_months": eco["payback_months_extrapolated"],
        },
        "benchmark": bench,
        "management": management,
        "closed_contour": bool(sec.get("closed_contour", True)),
        "contour_label": str(sec.get("contour_label", "Закрытый контур · локальный ИИ")),
        "gigachat_available": gigachat.available(),
        "ai_available": photo.ai_available(),
    }


@app.get(f"{API}/sites")
def sites(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict[str, Any]]:
    out = []
    for s in conn.execute("SELECT * FROM sites").fetchall():
        agg = conn.execute(
            """SELECT COUNT(*) n, SUM(series_quality='timeseries') ts, SUM(series_quality='broken') br,
                      AVG(night_ir_share) ir, AVG(risk_score) rk FROM cameras WHERE site_code = ?""", (s["site_code"],)).fetchone()
        inc = conn.execute("SELECT COUNT(*) FROM incidents WHERE site_code = ? AND status != 'dismissed'", (s["site_code"],)).fetchone()[0]
        out.append(dict(s) | {"cameras_total": agg["n"], "cameras_timeseries": agg["ts"] or 0, "cameras_broken": agg["br"] or 0,
                              "night_ir_share_avg": round(agg["ir"], 3) if agg["ir"] is not None else None,
                              "risk_score_avg": round(agg["rk"], 1) if agg["rk"] is not None else None, "incidents_open": inc})
    return out


# ---------- 2. Камеры ----------

CAM_SORT = {"risk_score", "d_cam", "night_ir_share", "persons_mean", "camera_key"}


@app.get(f"{API}/cameras")
def cameras(site_code: Optional[str] = None, series_quality: Optional[str] = None, jurisdiction: Optional[str] = None,
            has_incidents: Optional[bool] = None, q: Optional[str] = None, sort_by: str = "risk_score", order: str = "desc",
            limit: int = Query(50, ge=1, le=600), offset: int = Query(0, ge=0), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    where, args = ["1=1"], []
    for col, val in (("site_code", site_code), ("series_quality", series_quality), ("jurisdiction", jurisdiction)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if q:
        where.append("(camera_id LIKE ? OR site_code LIKE ?)")
        args += [f"%{q}%", f"%{q}%"]
    if has_incidents is not None:
        where.append(("" if has_incidents else "NOT ") + "EXISTS (SELECT 1 FROM incidents i WHERE i.camera_key = cameras.camera_key)")
    col = sort_by if sort_by in CAM_SORT else "risk_score"
    direction = "ASC" if order == "asc" else "DESC"
    w = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM cameras WHERE {w}", args).fetchone()[0]
    rows = conn.execute(f"SELECT * FROM cameras WHERE {w} ORDER BY {col} IS NULL, {col} {direction} LIMIT ? OFFSET ?", args + [limit, offset]).fetchall()
    names = _site_names(conn)
    return {"total": total, "items": [_camera_summary(conn, r, names) for r in rows]}


@app.get(f"{API}/cameras/{{camera_key}}")
def camera_detail(camera_key: str, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM cameras WHERE camera_key = ?", (camera_key,)).fetchone()
    if not r:
        raise HTTPException(404, f"Камера {camera_key} не найдена")
    names = _site_names(conn)
    d = _camera_summary(conn, r, names)
    d["zones"] = [dict(z) | {"polygon": json.loads(z["polygon_json"]), "is_primary": bool(z["is_primary"])}
                  for z in conn.execute("SELECT * FROM zones WHERE camera_key = ?", (camera_key,))]
    for z in d["zones"]:
        z.pop("polygon_json", None)
    d["nights"] = [dict(n) for n in conn.execute("SELECT * FROM camera_nights WHERE camera_key = ? ORDER BY night_date", (camera_key,))]
    d["incidents"] = [_incident(conn, i, names) for i in conn.execute("SELECT * FROM incidents WHERE camera_key = ?", (camera_key,))]
    return d


@app.get(f"{API}/cameras/{{camera_key}}/nights")
def camera_nights(camera_key: str, conn: sqlite3.Connection = Depends(get_conn)) -> list[dict[str, Any]]:
    return [dict(n) for n in conn.execute("SELECT * FROM camera_nights WHERE camera_key = ? ORDER BY night_date", (camera_key,))]


@app.patch(f"{API}/cameras/{{camera_key}}")
def camera_patch(camera_key: str, body: CameraPatchRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    upd = body.model_dump(exclude_none=True)
    if upd:
        conn.execute(f"UPDATE cameras SET {', '.join(f'{k} = ?' for k in upd)}, updated_at = datetime('now') WHERE camera_key = ?", [*upd.values(), camera_key])
        conn.commit()
    return camera_detail(camera_key, conn)


@app.put(f"{API}/cameras/{{camera_key}}/zones/{{zone_id}}")
def zone_put(camera_key: str, zone_id: int, body: ZoneUpdateRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    upd = body.model_dump(exclude_none=True)
    if "polygon" in upd:
        upd["polygon_json"] = json.dumps(upd.pop("polygon"))
    if upd:
        conn.execute(f"UPDATE zones SET {', '.join(f'{k} = ?' for k in upd)} WHERE id = ? AND camera_key = ?", [*upd.values(), zone_id, camera_key])
        conn.commit()
    return camera_detail(camera_key, conn)


# ---------- 3. Инциденты ----------

INC_SORT = {"risk_score", "underpayment_rub", "nights_count", "created_at"}


@app.get(f"{API}/incidents")
def incidents(incident_type: Optional[str] = None, status: Optional[str] = None, severity: Optional[str] = None,
              confidence: Optional[str] = None, jurisdiction: Optional[str] = None, site_code: Optional[str] = None,
              camera_key: Optional[str] = None, has_people: Optional[bool] = None, sort_by: str = "risk_score",
              limit: int = Query(50, ge=1, le=500), offset: int = Query(0, ge=0), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    where, args = ["1=1"], []
    for col, val in (("incident_type", incident_type), ("status", status), ("severity", severity), ("confidence", confidence),
                     ("jurisdiction", jurisdiction), ("site_code", site_code), ("camera_key", camera_key)):
        if val:
            where.append(f"{col} = ?")
            args.append(val)
    if has_people:
        where.append("COALESCE(json_extract(details_json, '$.persons_mean'), 0) > 0")
    col = sort_by if sort_by in INC_SORT else "risk_score"
    w = " AND ".join(where)
    total = conn.execute(f"SELECT COUNT(*) FROM incidents WHERE {w}", args).fetchone()[0]
    rows = conn.execute(
        f"SELECT * FROM incidents WHERE {w} ORDER BY (incident_type = 'lamp_outage') DESC, {col} DESC LIMIT ? OFFSET ?", args + [limit, offset]
    ).fetchall()
    names = _site_names(conn)
    return {"total": total, "items": [_incident(conn, r, names) for r in rows]}


@app.get(f"{API}/incidents/{{incident_id}}")
def incident_detail(incident_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    r = conn.execute("SELECT * FROM incidents WHERE id = ?", (incident_id,)).fetchone()
    if not r:
        raise HTTPException(404, f"Инцидент {incident_id} не найден")
    d = _incident(conn, r, _site_names(conn))
    d["notifications"] = [dict(n) | {"payload": json.loads(n["payload_json"])} for n in conn.execute(
        "SELECT * FROM notifications WHERE incident_id = ? ORDER BY id", (incident_id,))]
    return d


@app.patch(f"{API}/incidents/{{incident_id}}")
def incident_patch(incident_id: int, body: IncidentPatchRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    if body.status:
        conn.execute("UPDATE incidents SET status = ?, updated_at = datetime('now') WHERE id = ?", (body.status, incident_id))
    if body.notes:
        conn.execute("UPDATE incidents SET details_json = json_set(details_json, '$.notes', ?) WHERE id = ?", (body.notes, incident_id))
    conn.commit()
    return incident_detail(incident_id, conn)


# ---------- 4. Кадры и улики ----------

def _img(path: pathlib.Path) -> FileResponse:
    if not path.is_file():
        raise HTTPException(404, "Файл не найден")
    return FileResponse(path, media_type="image/jpeg", headers={"Cache-Control": "public, max-age=86400"})


def _inside(base: pathlib.Path, name: str) -> pathlib.Path:
    p = (base / name).resolve()
    if base.resolve() not in p.parents:
        raise HTTPException(400, "Недопустимый путь")
    return p


@app.get(f"{API}/evidence/{{path:path}}")
def evidence(path: str) -> FileResponse:
    return _img(_inside(path_from_cfg("evidence_dir", "data/evidence"), path))


@app.get(f"{API}/tests/{{path:path}}")
def tests_img(path: str) -> FileResponse:
    return _img(_inside(path_from_cfg("my_tests_dir", "data/my_tests"), path))


@app.get(f"{API}/checks/{{path:path}}")
def checks_img(path: str) -> FileResponse:
    return _img(_inside(path_from_cfg("checks_dir", "data/checks"), path))


@app.get(f"{API}/frames/{{frame_id}}/image")
def frame_image(frame_id: int, width: int = 960, conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    f = conn.execute("SELECT * FROM frames WHERE id = ?", (frame_id,)).fetchone()
    if not f:
        raise HTTPException(404, f"Кадр {frame_id} не найден")
    tar = pathlib.Path(get_cfg()["paths"].get("tar_path", ""))
    if tar.is_file():
        import cv2
        from ml.tario import TarFrameReader
        bgr, _ = TarFrameReader(tar).read_bgr(f["tar_offset"], f["tar_size"], work_width=width or 0)
        if bgr is not None:
            ok, buf = cv2.imencode(".jpg", bgr, [cv2.IMWRITE_JPEG_QUALITY, 85])
            if ok:
                return Response(buf.tobytes(), media_type="image/jpeg")
    ev = conn.execute("SELECT evidence_after_path FROM incidents WHERE (after_frame_id = ? OR before_frame_id = ?) AND evidence_after_path IS NOT NULL",
                      (frame_id, frame_id)).fetchone()
    if ev:
        return _img(path_from_cfg("evidence_dir", "data/evidence") / ev["evidence_after_path"])
    raise HTTPException(404, "Архив .tar недоступен на этом компьютере, а готовой карточки для кадра нет")


# ---------- 5. Экономика ----------

@app.get(f"{API}/economics")
def economics(cb_key_rate: Optional[float] = None, repair_deadline_days: Optional[int] = None, tariff_day_rub_kwh: Optional[float] = None,
              jurisdiction: str = "municipal", deployment_mode: str = "on_premise", conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return _eco(conn, cb_key_rate=cb_key_rate, repair_deadline_days=repair_deadline_days, tariff_day_rub_kwh=tariff_day_rub_kwh,
                jurisdiction=jurisdiction, deployment_mode=deployment_mode)


@app.get(f"{API}/economics/dark-priority")
def dark_priority(limit: int = Query(50, ge=1, le=500), conn: sqlite3.Connection = Depends(get_conn)) -> list[dict[str, Any]]:
    eco = get_cfg()["economics"]
    rows = conn.execute(
        """SELECT c.*, s.display_name AS site_display_name, z.name AS zone_name, z.gost_class, z.length_m, i.evidence_after_path
           FROM incidents i JOIN cameras c ON c.camera_key = i.camera_key JOIN sites s ON s.site_code = c.site_code
           LEFT JOIN zones z ON z.id = i.zone_id
           WHERE i.incident_type = 'chronic_dark' AND i.status != 'dismissed' ORDER BY i.risk_score DESC LIMIT ?""", (limit,)).fetchall()
    out = []
    for n, r in enumerate(rows, 1):
        poles = math.ceil(r["length_m"] / float(eco["pole_spacing_m"])) if r["length_m"] else None
        out.append({"rank": n, "camera_key": r["camera_key"], "camera_id": r["camera_id"], "site_code": r["site_code"],
                    "site_display_name": r["site_display_name"], "zone_name": r["zone_name"] or "Основная зона",
                    "gost_class": r["gost_class"] or "P4", "jurisdiction": r["jurisdiction"], "d_cam": r["d_cam"] or 0.0,
                    "u0_median": r["u0_median"], "night_ir_share": r["night_ir_share"], "persons_mean": r["persons_mean"],
                    "risk_score": r["risk_score"] or 0.0, "length_m": r["length_m"], "poles_needed": poles,
                    "preview_night_frame_id": r["preview_night_frame_id"], "evidence_url": _ev_url(r["evidence_after_path"])})
    return out


# ---------- 6. Акты / ежемесячный претензионный отчёт ----------

@app.get(f"{API}/acts")
def acts_list(conn: sqlite3.Connection = Depends(get_conn)) -> list[dict[str, Any]]:
    return [actsmod.get_act(conn, r["id"]) for r in conn.execute("SELECT id FROM acts ORDER BY id DESC")]


@app.post(f"{API}/acts/generate", status_code=201)
def acts_generate(body: ActGenerateRequest, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    lifecycle.ensure_started(conn)
    return actsmod.generate(conn, body.model_dump())


@app.get(f"{API}/acts/{{act_id}}/download")
def acts_download(act_id: int, format: str = "docx", conn: sqlite3.Connection = Depends(get_conn)) -> FileResponse:
    try:
        p = actsmod.act_file(conn, act_id, format)
    except KeyError:
        raise HTTPException(404, f"Акт {act_id} не найден")
    mt = ("application/vnd.openxmlformats-officedocument.wordprocessingml.document" if format == "docx"
          else "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    return FileResponse(p, media_type=mt, filename=p.name)


# ---------- 7. ТЗ, жизненный цикл, статистика, проверка фото ----------

@app.post(f"{API}/tz/parse")
async def tz_parse(file: Optional[UploadFile] = File(None), text: Optional[str] = Form(None), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    if file is not None:
        raw = await file.read()
        name, body = file.filename or "tz.txt", tzmod.extract_text(file.filename or "", raw)
    elif text:
        name, body = "вставленный текст", text
    else:
        raise HTTPException(422, "Передайте файл ТЗ (.docx/.txt) или текст")
    if not body.strip():
        raise HTTPException(422, "В файле не найден текст")
    return tzmod.parse(conn, name, body)


@app.post(f"{API}/tz/apply")
def tz_apply(payload: dict[str, Any] = Body(...), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    try:
        rules = tzmod.apply(conn, int(payload["profile_id"]), payload.get("overrides"))
    except KeyError:
        raise HTTPException(404, "Профиль ТЗ не найден")
    lifecycle.ensure_started(conn)
    return {"rules": rules, "retimed_incidents": lifecycle.retime_after_tz(conn)}


@app.post(f"{API}/tz/manual")
def tz_manual(payload: dict[str, Any] = Body(...), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    """Ручной ввод параметров ТЗ (раз в год, без ИИ): создаёт профиль parser='manual' и сразу применяет."""
    rules = payload.get("rules") or {}
    if not rules:
        raise HTTPException(422, "Передайте rules")
    pid = tzmod.save_manual(conn, rules, payload.get("name"))
    lifecycle.ensure_started(conn)
    return {"profile_id": pid, "rules": tzmod.active_rules(conn)[1], "retimed_incidents": lifecycle.retime_after_tz(conn)}


@app.post(f"{API}/tz/reset")
def tz_reset(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    tzmod.deactivate(conn)
    return {"rules": tzmod.default_rules(), "retimed_incidents": lifecycle.retime_after_tz(conn)}


@app.get(f"{API}/tz")
def tz_state(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    pid, rules = tzmod.active_rules(conn)
    return {"active_profile_id": pid, "rules": rules, "profiles": tzmod.list_profiles(conn), "gigachat_available": gigachat.available()}


@app.get(f"{API}/tz/sample")
def tz_sample() -> FileResponse:
    p = PROJECT_ROOT / "docs" / "demo_tz_fragment.txt"
    if not p.is_file():
        raise HTTPException(404, "Демо-фрагмент ТЗ не найден")
    return FileResponse(p, media_type="text/plain; charset=utf-8", filename=p.name)


@app.post(f"{API}/lifecycle/start")
def lifecycle_start(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return {"created": lifecycle.ensure_started(conn), "stats": lifecycle.reaction_stats(conn)}


@app.post(f"{API}/incidents/recheck")
def incidents_recheck(payload: dict[str, Any] = Body(default={}), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    res = lifecycle.recheck(conn, payload.get("advance_hours"), int(payload.get("steps", 1)), bool(payload.get("until_next", False)))
    return res | {"stats": lifecycle.reaction_stats(conn)}


@app.post(f"{API}/incidents/{{incident_id}}/observation")
def incident_observation(incident_id: int, payload: dict[str, Any] = Body(...), conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    obs = payload.get("observation")
    if obs not in ("lit", "dark", None):
        raise HTTPException(422, "observation: lit | dark | null")
    lifecycle.set_manual_observation(conn, incident_id, obs)
    return incident_detail(incident_id, conn)


@app.post(f"{API}/lifecycle/reset")
def lifecycle_reset(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    lifecycle.reset(conn)
    return {"ok": True, "stats": lifecycle.reaction_stats(conn)}


@app.get(f"{API}/lifecycle")
def lifecycle_list(status: Optional[str] = None, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    log = [dict(r) for r in conn.execute("SELECT * FROM recheck_log ORDER BY id DESC LIMIT 60")]
    return {"stats": lifecycle.reaction_stats(conn), "items": lifecycle.lifecycle_rows(conn, status), "recheck_log": log}


@app.get(f"{API}/stats/reaction")
def stats_reaction(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return lifecycle.reaction_stats(conn)


@app.post(f"{API}/check-photo")
async def check_photo(
    file: UploadFile = File(...),
    gost_class: Optional[str] = Form(None),
    mode: Optional[str] = Form(None),
    use_gigachat: bool = Form(False),
    deadline_seconds: Optional[float] = Form(None),
    street_name: Optional[str] = Form(None),
    conn: sqlite3.Connection = Depends(get_conn),
) -> dict[str, Any]:
    data = await file.read()
    if not data:
        raise HTTPException(422, "Пустой файл")
    try:
        return photo.check(
            conn,
            file.filename or "photo.jpg",
            data,
            gost_class=gost_class,
            mode=mode,
            use_gigachat=use_gigachat,
            deadline_seconds=deadline_seconds,
            street_name=street_name,
        )
    except ValueError as e:
        raise HTTPException(422, str(e))


@app.get(f"{API}/photo-incidents")
def photo_incidents_list(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    items = photo.refresh_photo_incidents(conn)
    tot_u = round(sum(float(x.get("underpayment_rub") or 0) for x in items), 2)
    tot_p = round(sum(float(x.get("penalty_rub") or 0) for x in items), 2)
    return {
        "total": len(items),
        "total_underpayment_rub": tot_u,
        "total_penalty_rub": tot_p,
        "potential_savings_ref_rub": round(tot_u + tot_p, 2),
        "summary": {
            "resolved_on_time": sum(1 for x in items if x.get("status") == "resolved_on_time"),
            "resolved_overdue": sum(1 for x in items if x.get("status") == "resolved_overdue"),
            "overdue_open": sum(1 for x in items if x.get("status") == "claim"),
            "in_progress": sum(1 for x in items if x.get("status") == "notified"),
            "ok": sum(1 for x in items if x.get("status") == "ok"),
            "total_overdue_seconds": round(sum(float(x.get("overdue_seconds") or 0) for x in items), 1),
        },
        "items": items,
    }


@app.delete(f"{API}/photo-incidents")
def photo_incidents_clear(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return {"deleted": photo.clear_photo_incidents(conn)}


@app.delete(f"{API}/photo-incidents/{{item_id}}")
def photo_incidents_delete_one(item_id: int, conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    return {"deleted": photo.delete_photo_incident(conn, item_id)}


@app.get(f"{API}/photo-incidents/export")
def photo_incidents_export(format: str = "xlsx", conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    if format == "docx":
        raw = photo.export_photo_incidents_docx(conn)
        return Response(
            content=raw,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": 'attachment; filename="svetokontrol_photo_report.docx"'},
        )
    raw = photo.export_photo_incidents_xlsx(conn)
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="svetokontrol_photo_report.xlsx"'},
    )


# ---------- 8. Ведомость ТО камер (АПК «Безопасный город») ----------

@app.get(f"{API}/camera-maintenance")
def camera_maintenance_list(conn: sqlite3.Connection = Depends(get_conn)) -> dict[str, Any]:
    items = maintenance.list_camera_faults(conn)
    return {
        "total": len(items),
        "recipient": "Служба эксплуатации камер АПК «Безопасный город»",
        "docx_url": f"{API}/camera-maintenance/export?format=docx",
        "xlsx_url": f"{API}/camera-maintenance/export?format=xlsx",
        "items": items,
    }


@app.get(f"{API}/camera-maintenance/export")
def camera_maintenance_export(format: str = "xlsx", conn: sqlite3.Connection = Depends(get_conn)) -> Response:
    if format == "docx":
        raw = maintenance.export_maintenance_docx(conn)
        return Response(
            content=raw,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": 'attachment; filename="svetokontrol_camera_maintenance.docx"'},
        )
    raw = maintenance.export_maintenance_xlsx(conn)
    return Response(
        content=raw,
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="svetokontrol_camera_maintenance.xlsx"'},
    )


@app.get(f"{API}/health")
def health() -> dict[str, Any]:
    sec = get_cfg().get("security", {})
    return {
        "ok": True,
        "ai_available": photo.ai_available(),
        "ai_busy": photo.is_busy(),
        "closed_contour": bool(sec.get("closed_contour", True)),
        "contour_label": str(sec.get("contour_label", "Закрытый контур · локальный ИИ")),
        "gigachat_available": gigachat.available(),
    }


# Временная локальная страница аудита (если файл review.py присутствует локально)
try:
    from . import review as _review_mod
    app.include_router(_review_mod.router)
except ImportError:
    pass

# ---------- статический дашборд ----------
_DIST = PROJECT_ROOT / "frontend" / "dist"
if _DIST.is_dir():
    app.mount("/", StaticFiles(directory=_DIST, html=True), name="dashboard")
