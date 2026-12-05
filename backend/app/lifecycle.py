"""Жизненный цикл инцидента без спама (требования 2-й, 3-й и 4-й консультаций).

Обнаружили → ПОДТВЕРДИЛИ серией кадров (фильтр фар/вспышек, confirm.py) → 1 уведомление подрядчику →
таймер по ТЗ → повторная проверка через recheck_hours (по умолчанию 24 ч = СЛЕДУЮЩИМ ВЕЧЕРОМ: лампу меняют днём,
для замены обесточивают всю линию, поэтому результат виден только при следующем включении) →
«Решён в срок» / «Решён с просрочкой» / «Претензия» (одно претензионное уведомление).
Давно висящие претензии поднимаются наверх списка.

ВАЖНО (честность для жюри): архив — разовый снимок, многосуточного ряда нет. Поэтому исход
перепроверки в демо МОДЕЛИРУЕТСЯ (флаг is_simulated) либо задаётся оператором вручную
(кнопки «свет восстановлен / всё ещё темно»). В бою вместо модели — новый кадр с камеры.
"""

from __future__ import annotations

import datetime as dt
import json
import math
import random
import sqlite3
from typing import Any

from ml.economics import calc_outage_financials

from .db import get_cfg
from . import confirm as confirmmod, tz as tzmod

ISO = "%Y-%m-%dT%H:%M:%S"


def _parse(ts: str) -> dt.datetime:
    return dt.datetime.strptime(ts[:19], ISO)


def _fmt(d: dt.datetime) -> str:
    return d.strftime(ISO)


# ---------- демо-часы ----------

def sim_now(conn: sqlite3.Connection) -> dt.datetime:
    row = conn.execute("SELECT value FROM sim_state WHERE key = 'now'").fetchone()
    if row:
        return _parse(row["value"])
    start = _parse(get_cfg()["lifecycle"]["sim_start"])
    conn.execute("INSERT OR REPLACE INTO sim_state(key, value) VALUES ('now', ?)", (_fmt(start),))
    conn.commit()
    return start


def _set_now(conn: sqlite3.Connection, now: dt.datetime) -> None:
    conn.execute("INSERT OR REPLACE INTO sim_state(key, value) VALUES ('now', ?)", (_fmt(now),))


def is_night(now: dt.datetime) -> bool:
    s = get_cfg()["series"]
    start_h, end_h = int(s["night_start_hour"]), int(s["night_end_hour"])
    return now.hour >= start_h or now.hour < end_h


def align_to_night(t: dt.datetime) -> dt.datetime:
    """Проверка возможна только при включённом освещении: дневное время сдвигаем на вечернее включение."""
    if is_night(t):
        return t
    start_h = int(get_cfg()["series"]["night_start_hour"])
    return t.replace(hour=start_h, minute=0, second=0)


def _recheck_hours(rules: dict[str, Any]) -> float:
    return float(rules.get("recheck_hours") or get_cfg()["tz_default"]["recheck_hours"])


# ---------- вспомогательные ----------

def _camera_gost_class(conn: sqlite3.Connection, inc: sqlite3.Row) -> str:
    if inc["zone_id"]:
        z = conn.execute("SELECT gost_class FROM zones WHERE id = ?", (inc["zone_id"],)).fetchone()
        if z and z["gost_class"]:
            return z["gost_class"]
    s = conn.execute("SELECT default_gost_class FROM sites WHERE site_code = ?", (inc["site_code"],)).fetchone()
    return s["default_gost_class"] if s else str(get_cfg()["incidents"]["default_gost_class"])


def _deadline_for(rules: dict[str, Any], gost_class: str, incident_type: str) -> tuple[str, float]:
    if incident_type == "line_outage" and rules.get("line_outage_hours"):
        return "Полное погасание линии / участка", float(rules["line_outage_hours"])
    for d in rules.get("deadlines", []):
        if gost_class in d.get("applies_to", []):
            return d["category"], float(d["hours"])
    dl = rules.get("deadlines") or [{"category": "По умолчанию", "hours": 24.0 * float(get_cfg()["economics"]["repair_deadline_days"])}]
    longest = max(dl, key=lambda x: float(x["hours"]))
    return longest["category"], float(longest["hours"])


def _sim_repair_hours(incident_id: int) -> float | None:
    lc = get_cfg()["lifecycle"]
    rnd = random.Random(int(lc["sim_seed"]) * 100003 + incident_id)
    if rnd.random() < float(lc["sim_never_repaired_share"]):
        return None
    return round(rnd.uniform(float(lc["sim_repair_hours_min"]), float(lc["sim_repair_hours_max"])), 1)


def _money(conn: sqlite3.Connection, lc: sqlite3.Row, inc: sqlite3.Row, rules: dict[str, Any], overdue_days: int) -> tuple[float, float]:
    eco = dict(get_cfg()["economics"])
    eco["penalty_44fz_divisor"] = float(rules.get("penalty_divisor", eco.get("penalty_44fz_divisor", 300.0)))
    deadline_days = max(1, math.ceil(float(lc["deadline_hours"]) / 24.0))
    _, u, p = calc_outage_financials(
        deadline_days + overdue_days,
        int(inc["points_affected"] or 1),
        eco,
        cb_key_rate=float(rules.get("key_rate", eco["cb_key_rate"])),
        repair_deadline_days=deadline_days,
    )
    return u, p


def _notification_payload(conn: sqlite3.Connection, inc: sqlite3.Row, lc_row: dict[str, Any], kind: str) -> dict[str, Any]:
    site = conn.execute("SELECT display_name FROM sites WHERE site_code = ?", (inc["site_code"],)).fetchone()
    cam = conn.execute("SELECT camera_id FROM cameras WHERE camera_key = ?", (inc["camera_key"],)).fetchone()
    ev = inc["evidence_after_path"]
    return {
        "kind": kind,
        "incident_type": inc["incident_type"],
        "address": site["display_name"] if site else inc["site_code"],
        "coordinates": None,  # будут из паспорта камер АПК БГ / OSM (в архиве координат нет)
        "camera_id": cam["camera_id"] if cam else inc["camera_key"],
        "started_at": lc_row["notified_at"],
        "deadline_at": lc_row["deadline_at"],
        "tz_category": lc_row["tz_category"],
        "screenshot_url": f"/api/v1/evidence/{ev}" if ev else None,
        "summary": inc["summary"],
    }


# ---------- публичные операции ----------

def ensure_started(conn: sqlite3.Connection) -> int:
    """Ставит на контроль муниципальные инциденты подрядчика (идемпотентно): сначала подтверждение серией кадров,
    уведомление уходит только по подтверждённым. Возвращает число новых."""
    cfg = get_cfg()
    types = list(cfg["lifecycle"]["contractor_types"])
    profile_id, rules = tzmod.active_rules(conn)
    now = sim_now(conn)
    q = f"""SELECT i.* FROM incidents i LEFT JOIN incident_lifecycle l ON l.incident_id = i.id
            WHERE l.incident_id IS NULL AND i.jurisdiction = 'municipal' AND i.status != 'dismissed'
            AND i.incident_type IN ({','.join('?' * len(types))})"""
    created = 0
    for inc in conn.execute(q, types).fetchall():
        cat, hours = _deadline_for(rules, _camera_gost_class(conn, inc), inc["incident_type"])
        conf = confirmmod.confirm_camera(conn, inc["camera_key"])
        confirmed = conf["status"] == "confirmed"
        row = {"notified_at": _fmt(now), "deadline_at": _fmt(now + dt.timedelta(hours=hours)), "tz_category": cat}
        nxt = align_to_night(now + dt.timedelta(hours=_recheck_hours(rules) if confirmed else 24.0))
        conn.execute(
            """INSERT INTO incident_lifecycle (incident_id, lifecycle_status, tz_category, deadline_hours,
               notified_at, deadline_at, sim_repair_hours, is_simulated, tz_profile_id, next_check_at, confirm_status, confirm_json)
               VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?, ?)""",
            (inc["id"], "notified" if confirmed else "unconfirmed", cat, hours, row["notified_at"], row["deadline_at"],
             _sim_repair_hours(inc["id"]), profile_id, _fmt(nxt), conf["status"], json.dumps(conf, ensure_ascii=False)),
        )
        if confirmed:
            payload = _notification_payload(conn, inc, row, "notify") | {"confirmation": conf["note"]}
            conn.execute(
                "INSERT OR IGNORE INTO notifications (incident_id, kind, sent_at, recipient, payload_json) VALUES (?, 'notify', ?, ?, ?)",
                (inc["id"], row["notified_at"], "Оператор АПК «Безопасный город» → диспетчерская подрядчика", json.dumps(payload, ensure_ascii=False)),
            )
            conn.execute("UPDATE incidents SET status = 'acknowledged', updated_at = datetime('now') WHERE id = ? AND status = 'open'", (inc["id"],))
        created += 1
    conn.commit()
    return created


def _check_one(conn: sqlite3.Connection, lc: sqlite3.Row, now: dt.datetime, rules: dict[str, Any], stat: dict[str, int]) -> None:
    stat["checked"] += 1
    notified = _parse(lc["notified_at"])
    deadline = _parse(lc["deadline_at"])
    nxt = _fmt(align_to_night(now + dt.timedelta(hours=_recheck_hours(rules))))
    if lc["manual_observation"]:
        lit = lc["manual_observation"] == "lit"
    else:
        rh = lc["sim_repair_hours"]
        lit = rh is not None and now >= notified + dt.timedelta(hours=float(rh))
    if lit:
        reaction = round((now - notified).total_seconds() / 3600.0, 1)
        overdue = max(0, math.ceil((now - deadline).total_seconds() / 86400.0)) if now > deadline else 0
        status = "resolved_on_time" if overdue == 0 else "resolved_overdue"
        u, p = _money(conn, lc, lc, rules, overdue) if overdue else (0.0, 0.0)
        conn.execute(
            """UPDATE incident_lifecycle SET lifecycle_status = ?, resolved_at = ?, reaction_hours = ?, overdue_days = ?,
               underpayment_rub = ?, penalty_rub = ?, rechecks_count = rechecks_count + 1, last_recheck_at = ?,
               last_observation = 'lit', next_check_at = NULL WHERE incident_id = ?""",
            (status, _fmt(now), reaction, overdue, u, p, _fmt(now), lc["incident_id"]),
        )
        # детекторные поля incidents (overdue_days и т.п.) не трогаем — итог живёт в incident_lifecycle
        conn.execute("UPDATE incidents SET status = 'resolved', ended_at = ?, updated_at = datetime('now') WHERE id = ?",
                     (_fmt(now), lc["incident_id"]))
        stat["resolved"] += 1
        return
    stat["still_dark"] += 1
    stat["duplicates_suppressed"] += 1  # повторное «не горит» — уведомление НЕ отправляем
    if now > deadline:
        overdue = max(1, math.ceil((now - deadline).total_seconds() / 86400.0))
        u, p = _money(conn, lc, lc, rules, overdue)
        if lc["lifecycle_status"] != "claim":
            conn.execute("UPDATE incident_lifecycle SET lifecycle_status = 'claim', claim_opened_at = ? WHERE incident_id = ?",
                         (_fmt(now), lc["incident_id"]))
            payload = _notification_payload(conn, lc, dict(lc), "claim") | {"overdue_days": overdue}
            cur = conn.execute(
                "INSERT OR IGNORE INTO notifications (incident_id, kind, sent_at, recipient, payload_json) VALUES (?, 'claim', ?, ?, ?)",
                (lc["incident_id"], _fmt(now), "МКУ «КСЗ» — претензионная работа", json.dumps(payload, ensure_ascii=False)),
            )
            stat["new_claims"] += 1
            stat["new_notifications"] += cur.rowcount
        conn.execute("UPDATE incident_lifecycle SET overdue_days = ?, underpayment_rub = ?, penalty_rub = ? WHERE incident_id = ?",
                     (overdue, u, p, lc["incident_id"]))
    conn.execute(
        "UPDATE incident_lifecycle SET rechecks_count = rechecks_count + 1, last_recheck_at = ?, last_observation = 'dark', next_check_at = ? WHERE incident_id = ?",
        (_fmt(now), nxt, lc["incident_id"]),
    )


def recheck(conn: sqlite3.Connection, advance_hours: float | None = None, steps: int = 1, until_next: bool = False) -> dict[str, Any]:
    """Двигает демо-часы и выполняет все наступившие повторные проверки (только при включённом освещении).

    until_next=True — прыжок к ближайшей запланированной проверке («Следующая проверка»).
    Иначе — сдвиг на advance_hours (или steps × demo_step_hours) с проходом по часам.
    """
    cfg = get_cfg()
    ensure_started(conn)
    _, rules = tzmod.active_rules(conn)
    totals = {"steps": 0, "checked": 0, "still_dark": 0, "resolved": 0, "new_claims": 0,
              "new_notifications": 0, "duplicates_suppressed": 0, "check_rounds": 0}
    now = sim_now(conn)
    if until_next:
        r = conn.execute("SELECT MIN(next_check_at) FROM incident_lifecycle WHERE lifecycle_status IN ('notified','claim')").fetchone()[0]
        target = max(_parse(r), now) if r else now + dt.timedelta(hours=24)
    else:
        hours = float(advance_hours) if advance_hours is not None else float(cfg["lifecycle"]["demo_step_hours"]) * max(1, int(steps))
        target = now + dt.timedelta(hours=hours)
    step = dt.timedelta(hours=float(cfg["lifecycle"]["demo_step_hours"]))
    t = now
    while True:
        t = min(t + step, target)
        due = conn.execute(
            """SELECT l.*, i.points_affected, i.incident_type, i.camera_key, i.site_code, i.summary, i.evidence_after_path, i.zone_id
               FROM incident_lifecycle l JOIN incidents i ON i.id = l.incident_id
               WHERE l.lifecycle_status IN ('notified', 'claim') AND l.next_check_at <= ?""", (_fmt(t),)
        ).fetchall() if is_night(t) else []
        if due:
            stat = dict(checked=0, still_dark=0, resolved=0, new_claims=0, new_notifications=0, duplicates_suppressed=0)
            for lc in due:
                _check_one(conn, lc, t, rules, stat)
            conn.execute(
                """INSERT INTO recheck_log (sim_time, is_night, checked, still_dark, resolved, new_claims, new_notifications, duplicates_suppressed)
                   VALUES (?, 1, ?, ?, ?, ?, ?, ?)""",
                (_fmt(t), stat["checked"], stat["still_dark"], stat["resolved"], stat["new_claims"], stat["new_notifications"], stat["duplicates_suppressed"]),
            )
            totals["check_rounds"] += 1
            for k in stat:
                totals[k] += stat[k]
        totals["steps"] += 1
        if t >= target:
            break
    _set_now(conn, target)
    conn.commit()
    nxt = conn.execute("SELECT MIN(next_check_at) FROM incident_lifecycle WHERE lifecycle_status IN ('notified','claim')").fetchone()[0]
    totals["sim_now"] = _fmt(target)
    totals["is_night"] = is_night(target)
    totals["next_check_at"] = nxt
    return totals


def set_manual_observation(conn: sqlite3.Connection, incident_id: int, observation: str | None) -> None:
    conn.execute("UPDATE incident_lifecycle SET manual_observation = ? WHERE incident_id = ?", (observation, incident_id))
    conn.commit()


def reset(conn: sqlite3.Connection) -> None:
    ids = [r["incident_id"] for r in conn.execute("SELECT incident_id FROM incident_lifecycle")]
    conn.execute("DELETE FROM notifications")
    conn.execute("DELETE FROM recheck_log")
    conn.execute("DELETE FROM incident_lifecycle")
    conn.execute("DELETE FROM sim_state WHERE key = 'now'")
    if ids:
        conn.execute(f"UPDATE incidents SET status = 'open', ended_at = NULL, updated_at = datetime('now') WHERE id IN ({','.join('?' * len(ids))})", ids)
    conn.commit()


def retime_after_tz(conn: sqlite3.Connection) -> int:
    """Применение нового ТЗ: пересчитать категории и дедлайны у ещё не закрытых инцидентов."""
    profile_id, rules = tzmod.active_rules(conn)
    n = 0
    for lc in conn.execute(
        """SELECT l.*, i.incident_type, i.zone_id, i.site_code, i.points_affected FROM incident_lifecycle l
           JOIN incidents i ON i.id = l.incident_id WHERE l.lifecycle_status IN ('notified', 'claim')"""
    ).fetchall():
        cat, hours = _deadline_for(rules, _camera_gost_class(conn, lc), lc["incident_type"])
        deadline = _parse(lc["notified_at"]) + dt.timedelta(hours=hours)
        base = _parse(lc["last_recheck_at"] or lc["notified_at"])
        nxt = align_to_night(base + dt.timedelta(hours=_recheck_hours(rules)))
        conn.execute("UPDATE incident_lifecycle SET tz_category = ?, deadline_hours = ?, deadline_at = ?, tz_profile_id = ?, next_check_at = ? WHERE incident_id = ?",
                     (cat, hours, _fmt(deadline), profile_id, _fmt(nxt), lc["incident_id"]))
        n += 1
    conn.commit()
    return n


def reaction_stats(conn: sqlite3.Connection) -> dict[str, Any]:
    _, rules = tzmod.active_rules(conn)
    rows = [dict(r) for r in conn.execute(
        "SELECT l.*, i.points_affected FROM incident_lifecycle l JOIN incidents i ON i.id = l.incident_id")]
    resolved = [r for r in rows if r["lifecycle_status"].startswith("resolved")]
    on_time = [r for r in resolved if r["lifecycle_status"] == "resolved_on_time"]
    overdue = [r for r in resolved if r["lifecycle_status"] == "resolved_overdue"]
    claims = [r for r in rows if r["lifecycle_status"] == "claim"]
    active = [r for r in rows if r["lifecycle_status"] in ("notified", "claim")]
    unconfirmed = [r for r in rows if r["lifecycle_status"] == "unconfirmed"]
    glare_excluded = sum(json.loads(r["confirm_json"] or "{}").get("glare", 0) for r in rows)
    next_checks = [r["next_check_at"] for r in active if r["next_check_at"]]
    mttr = round(sum(r["reaction_hours"] for r in resolved) / len(resolved), 1) if resolved else None

    eco = get_cfg()["economics"]
    pts_obs = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN lamp_blobs_baseline > 0 THEN lamp_blobs_baseline ELSE ? END), 0) FROM cameras WHERE jurisdiction = 'municipal' AND series_quality != 'broken'",
        (int(eco["points_per_camera_assumed"]),),
    ).fetchone()[0] or 1
    dark_pts = sum(int(r["points_affected"] or 1) for r in active)
    burning = round(1.0 - dark_pts / float(pts_obs), 4)
    notif = conn.execute("SELECT kind, COUNT(*) AS n FROM notifications GROUP BY kind").fetchall()
    rl = conn.execute("SELECT COALESCE(SUM(duplicates_suppressed),0), COUNT(*) FROM recheck_log").fetchone()
    return {
        "sim_now": _fmt(sim_now(conn)),
        "is_night": is_night(sim_now(conn)),
        "incidents_on_control": len(rows) - len(unconfirmed),
        "unconfirmed": len(unconfirmed),
        "glare_frames_excluded": int(glare_excluded),
        "recheck_hours": _recheck_hours(rules),
        "next_check_at": min(next_checks) if next_checks else None,
        "stale_claims": sum(1 for r in claims if r["overdue_days"] >= int(get_cfg()["lifecycle"]["stale_overdue_days"])),
        "active": len(active),
        "resolved_total": len(resolved),
        "resolved_on_time": len(on_time),
        "resolved_overdue": len(overdue),
        "on_time_share": round(len(on_time) / len(resolved), 3) if resolved else None,
        "active_claims": len(claims),
        "mttr_hours": mttr,
        "burning_share_observed": burning,
        "burning_norm": float(rules.get("burning_norm", 0.95)),
        "points_observed": int(pts_obs),
        "notifications_sent": {r["kind"]: r["n"] for r in notif},
        "duplicates_suppressed": int(rl[0]),
        "rechecks_done": int(rl[1]),
        "claims_underpayment_rub": round(sum(r["underpayment_rub"] for r in rows), 2),
        "claims_penalty_rub": round(sum(r["penalty_rub"] for r in rows), 2),
        "is_simulated": True,
    }


def lifecycle_rows(conn: sqlite3.Connection, status: str | None = None) -> list[dict[str, Any]]:
    q = """SELECT l.*, i.incident_type, i.camera_key, i.site_code, i.summary, i.points_affected, i.evidence_after_path,
                  i.severity, i.risk_score, s.display_name AS site_display_name, c.camera_id
           FROM incident_lifecycle l JOIN incidents i ON i.id = l.incident_id
           LEFT JOIN sites s ON s.site_code = i.site_code LEFT JOIN cameras c ON c.camera_key = i.camera_key"""
    args: list[Any] = []
    if status:
        q += " WHERE l.lifecycle_status = ?"
        args.append(status)
    # давно висящие претензии — наверх (накопительный эффект), затем идущие таймеры по близости срока
    q += """ ORDER BY CASE l.lifecycle_status WHEN 'claim' THEN 0 WHEN 'notified' THEN 1 WHEN 'unconfirmed' THEN 2
             WHEN 'resolved_overdue' THEN 3 ELSE 4 END, l.overdue_days DESC, l.deadline_at"""
    now = sim_now(conn)
    out = []
    for r in conn.execute(q, args).fetchall():
        d = dict(r)
        d["evidence_url"] = f"/api/v1/evidence/{d['evidence_after_path']}" if d.get("evidence_after_path") else None
        d["confirmation"] = json.loads(d.pop("confirm_json") or "{}")
        dl = _parse(d["deadline_at"]) if d.get("deadline_at") else None
        end = _parse(d["resolved_at"]) if d.get("resolved_at") else now
        ov_h = round(max(0.0, (end - dl).total_seconds() / 3600.0), 1) if dl else round(float(d.get("overdue_days") or 0) * 24.0, 1)
        if ov_h == 0.0 and (d.get("overdue_days") or 0) > 0:
            ov_h = round(float(d["overdue_days"]) * 24.0, 1)
        d["overdue_hours"] = ov_h
        d["is_stale"] = d["lifecycle_status"] == "claim" and d["overdue_days"] >= int(get_cfg()["lifecycle"]["stale_overdue_days"])
        d["notifications"] = [dict(n) | {"payload": json.loads(n["payload_json"])} for n in conn.execute(
            "SELECT id, kind, sent_at, recipient, payload_json FROM notifications WHERE incident_id = ? ORDER BY id", (d["incident_id"],))]
        for n in d["notifications"]:
            n.pop("payload_json", None)
        out.append(d)
    return out
