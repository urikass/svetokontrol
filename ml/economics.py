"""Расчёт экономики по 3 «карманам» бюджета ГО «Город Калининград» (44-ФЗ / МКУ «КСЗ»).

Используется как в ML-пайплайне (заполнение полей инцидентов в SQLite),
так и напрямую в FastAPI бэкенде (/api/v1/economics) с поддержкой интерактивных параметров «что если».
"""

from __future__ import annotations

import math
import sqlite3
from typing import Any


def calc_outage_financials(
    nights_count: int,
    points_affected: int,
    cfg_eco: dict[str, Any],
    cb_key_rate: float | None = None,
    repair_deadline_days: int | None = None,
) -> tuple[int, float, float]:
    """Возвращает (overdue_days, underpayment_rub, penalty_44fz_rub) по ч. 7 ст. 34 и ст. 94 44-ФЗ."""
    deadline = repair_deadline_days if repair_deadline_days is not None else int(cfg_eco["repair_deadline_days"])
    key_rate = cb_key_rate if cb_key_rate is not None else float(cfg_eco["cb_key_rate"])
    divisor = float(cfg_eco.get("penalty_44fz_divisor", 300.0))

    c_point_day = (
        float(cfg_eco["contract_price_rub"])
        / float(cfg_eco["n_points_city"])
        / float(cfg_eco["contract_days"])
    )
    overdue = max(0, int(nights_count) - deadline)
    underpayment = round(overdue * max(1, int(points_affected)) * c_point_day, 2)
    # Линейный расчёт пени по ч. 7 ст. 34 44-ФЗ без квадрата просрочки (underpayment уже пропорционален overdue)
    penalty = round((1.0 / divisor) * key_rate * underpayment, 2)
    return overdue, underpayment, penalty


def calc_daytime_energy_loss(
    confirming_frames: int,
    lamps_count: int,
    cfg: dict[str, Any],
    tariff_day_rub_kwh: float | None = None,
) -> tuple[float, float]:
    """Возвращает (burning_hours, energy_loss_rub) для «залипшего» дневного освещения (Карман 2)."""
    eco = cfg["economics"]
    cadence_h = float(cfg["pipeline"].get("cadence_hours", 2.0))
    factor = float(eco.get("daytime_interval_factor", 0.5))
    tariff = tariff_day_rub_kwh if tariff_day_rub_kwh is not None else float(eco["tariff_day_rub_kwh"])
    lamp_kw = float(eco.get("lamp_kw", 0.10))

    burning_hours = round(max(1, confirming_frames) * cadence_h * factor, 2)
    loss_rub = round(burning_hours * max(1, lamps_count) * lamp_kw * tariff, 2)
    return burning_hours, loss_rub


def compute_economics_summary(
    conn: sqlite3.Connection,
    cfg: dict[str, Any],
    jurisdiction: str = "municipal",
    cb_key_rate: float | None = None,
    repair_deadline_days: int | None = None,
    tariff_day_rub_kwh: float | None = None,
    deployment_mode: str = "on_premise",
    period_days: int = 30,
) -> dict[str, Any]:
    """Полный расчёт 3 карманов бюджета (observed в зоне камер + extrapolated на весь город)."""
    conn.row_factory = sqlite3.Row
    eco = cfg["economics"]

    key_rate = cb_key_rate if cb_key_rate is not None else float(eco["cb_key_rate"])
    deadline = repair_deadline_days if repair_deadline_days is not None else int(eco["repair_deadline_days"])
    tariff = tariff_day_rub_kwh if tariff_day_rub_kwh is not None else float(eco["tariff_day_rub_kwh"])

    c_point_day = float(eco["contract_price_rub"]) / float(eco["n_points_city"]) / float(eco["contract_days"])

    # Наблюдаемые исправные камеры и оценка светоточек в их поле зрения
    cam_stats = conn.execute(
        """
        SELECT COUNT(*) AS cams_cnt,
               COALESCE(SUM(CASE WHEN lamp_blobs_baseline > 0 THEN lamp_blobs_baseline ELSE ? END), 0) AS pts_obs
        FROM cameras
        WHERE series_quality != 'broken' AND (? = 'all' OR jurisdiction = ?)
        """,
        (int(eco["points_per_camera_assumed"]), jurisdiction, jurisdiction),
    ).fetchone()

    cameras_obs = int(cam_stats["cams_cnt"] or 0)
    points_obs = max(1, int(round(cam_stats["pts_obs"] or (cameras_obs * int(eco["points_per_camera_assumed"])))))
    city_factor = round(float(eco["n_points_city"]) / float(points_obs), 2)

    # Инциденты по выбранной юрисдикции (по умолчанию ТОЛЬКО municipal — не смешиваем с УК!)
    inc_rows = conn.execute(
        """
        SELECT incident_type, nights_count, points_affected, risk_score, details_json
        FROM incidents
        WHERE status != 'dismissed' AND (? = 'all' OR jurisdiction = ?)
        """,
        (jurisdiction, jurisdiction),
    ).fetchall()

    outage_cnt = 0
    total_overdue_pt_days = 0
    u_sum = 0.0
    p_sum = 0.0

    day_cnt = 0
    day_hours_sum = 0.0
    e_sum = 0.0

    chronic_cnt = 0
    top_priority_cnt = 0

    for r in inc_rows:
        itype = r["incident_type"]
        if itype in ("lamp_outage", "line_outage"):
            outage_cnt += 1
            ov, u_i, p_i = calc_outage_financials(
                r["nights_count"], r["points_affected"], eco, cb_key_rate=key_rate, repair_deadline_days=deadline
            )
            total_overdue_pt_days += ov * max(1, int(r["points_affected"]))
            u_sum += u_i
            p_sum += p_i
        elif itype == "daytime_burning":
            day_cnt += 1
            bh, e_i = calc_daytime_energy_loss(
                max(1, r["nights_count"]), r["points_affected"], cfg, tariff_day_rub_kwh=tariff
            )
            day_hours_sum += bh
            e_sum += e_i
        elif itype == "chronic_dark":
            chronic_cnt += 1
            if float(r["risk_score"] or 0.0) >= 45.0:
                top_priority_cnt += 1

    annual_mult = 365.0 / max(1.0, float(period_days))
    pp1042_stage_pot = round(float(eco["pp1042_monthly_stage_rub"]) * float(eco["pp1042_monthly_stage_rate"]), 2)

    pocket1_obs = {
        "scope": "observed",
        "contract_price_rub": float(eco["contract_price_rub"]),
        "contract_days": int(eco["contract_days"]),
        "point_day_cost_rub": round(c_point_day, 2),
        "repair_deadline_days": deadline,
        "cb_key_rate": key_rate,
        "outage_incidents_count": outage_cnt,
        "total_overdue_point_days": total_overdue_pt_days,
        "underpayment_rub": round(u_sum, 2),
        "penalty_44fz_rub": round(p_sum, 2),
        "pp1042_stage_potential_rub": pp1042_stage_pot,
    }
    pocket1_ext = {
        **pocket1_obs,
        "scope": "extrapolated",
        "outage_incidents_count": int(round(outage_cnt * city_factor)),
        "total_overdue_point_days": int(round(total_overdue_pt_days * city_factor * annual_mult)),
        "underpayment_rub": round(u_sum * city_factor * annual_mult, 2),
        "penalty_44fz_rub": round(p_sum * city_factor * annual_mult, 2),
    }

    pocket2_obs = {
        "scope": "observed",
        "tariff_day_rub_kwh": tariff,
        "lamp_kw": float(eco["lamp_kw"]),
        "daytime_incidents_count": day_cnt,
        "total_burning_hours": round(day_hours_sum, 1),
        "energy_loss_rub": round(e_sum, 2),
    }
    pocket2_ext = {
        **pocket2_obs,
        "scope": "extrapolated",
        "daytime_incidents_count": int(round(day_cnt * city_factor)),
        "total_burning_hours": round(day_hours_sum * city_factor * annual_mult, 1),
        "energy_loss_rub": round(e_sum * city_factor * annual_mult, 2),
    }

    # Карман 3: зоны с заданной длиной участка (или оценка по топ-приоритетным зонам)
    z_len = conn.execute(
        """
        SELECT SUM(z.length_m) AS total_m
        FROM zones z
        JOIN incidents i ON i.zone_id = z.id AND i.incident_type = 'chronic_dark'
        WHERE z.length_m IS NOT NULL AND (? = 'all' OR i.jurisdiction = ?)
        """,
        (jurisdiction, jurisdiction),
    ).fetchone()
    total_m = z_len["total_m"] if z_len and z_len["total_m"] else None
    poles_needed = math.ceil(total_m / float(eco["pole_spacing_m"])) if total_m else None
    poles_capex = round(poles_needed * float(eco["new_pole_cost_rub"]), 2) if poles_needed else None

    pocket3 = {
        "chronic_dark_zones_count": chronic_cnt,
        "top_priority_cameras": top_priority_cnt,
        "estimated_poles_needed": poles_needed,
        "estimated_capex_rub": poles_capex,
    }

    # Затраты самой системы «Светоконтроль»
    city_cams = int(eco["city_cameras_total"])
    f_day = int(eco["frames_per_camera_day"])
    total_f_day = city_cams * f_day
    eff_fps = round(total_f_day / 86400.0, 4)

    if deployment_mode == "cloud":
        capex = 0.0
        opex = float(eco["cloud_opex_rub_year"])
        annual_cost = opex
    else:
        capex = float(eco["system_capex_rub"])
        opex = float(eco["system_opex_rub_year"])
        annual_cost = round(capex / float(eco["amortization_years"]) + opex, 2)

    sys_cost = {
        "deployment_mode": deployment_mode,
        "city_cameras_total": city_cams,
        "frames_per_camera_day": f_day,
        "frames_per_day_total": total_f_day,
        "effective_fps": eff_fps,
        "capex_rub": capex,
        "amortization_years": float(eco["amortization_years"]),
        "opex_rub_year": opex,
        "annual_total_cost_rub": annual_cost,
    }

    obs_annual = round((u_sum + p_sum + e_sum) * annual_mult, 2)
    ext_annual = round(
        pocket1_ext["underpayment_rub"] + pocket1_ext["penalty_44fz_rub"] + pocket2_ext["energy_loss_rub"], 2
    )
    payback = round(12.0 * annual_cost / ext_annual, 2) if ext_annual > 0 else None

    return {
        "period_days": period_days,
        "jurisdiction": jurisdiction,
        "cameras_observed": cameras_obs,
        "points_observed": points_obs,
        "city_factor": city_factor,
        "pocket1_observed": pocket1_obs,
        "pocket1_extrapolated_annual": pocket1_ext,
        "pocket2_observed": pocket2_obs,
        "pocket2_extrapolated_annual": pocket2_ext,
        "pocket3_new_poles": pocket3,
        "system_cost": sys_cost,
        "annual_effect_observed_rub": obs_annual,
        "annual_effect_extrapolated_rub": ext_annual,
        "payback_months_extrapolated": payback,
        "disclaimer": (
            "Показатели observed рассчитаны по камерам архива (для разовых снимков длительность 7 ночей — моделирование); "
            "показатели extrapolated — модельная годовая оценка на всю сеть города (~36–40 тыс. светоточек). "
            "В боевом режиме используется опрос раз в 2 часа в ночное время (~6 кадров/сутки) с перепроверкой."
        ),
    }
