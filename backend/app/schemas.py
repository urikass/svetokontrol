"""Единые Pydantic v2 схемы REST API «Светоконтроль».
Синхронизированы с db/schema.sql, contracts/API_CONTRACT.md и frontend/src/types/api.ts.
"""

from __future__ import annotations

from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

# ---------- Literal enums ----------

LocationType = Literal["park", "street", "sidewalk", "plaza", "embankment", "yard", "unknown"]
Jurisdiction = Literal["municipal", "uk_yard", "unknown"]
SeriesQuality = Literal["timeseries", "snapshot", "insufficient", "broken"]
TsSource = Literal["osd", "filename_verified", "unknown"]
Regime = Literal["unscanned", "day", "night_color", "night_ir", "invalid"]
ZoneType = Literal["sidewalk", "roadway", "path", "plaza", "ignore"]
GostClass = Literal["P1", "P2", "P3", "P4", "P5", "P6", "ROAD"]
ZoneSource = Literal["segformer", "manual", "fallback_bottom55"]
IncidentType = Literal["chronic_dark", "lamp_outage", "line_outage", "daytime_burning", "camera_fault"]
IncidentStatus = Literal["open", "acknowledged", "in_act", "resolved", "dismissed"]
Severity = Literal["critical", "high", "medium", "low"]
Confidence = Literal["high", "medium", "low"]
DeploymentMode = Literal["on_premise", "cloud"]


# ---------- Overview & Sites ----------

class BenchmarkStats(BaseModel):
    last_stage: Optional[str] = None
    frames_processed: int = 0
    duration_sec: Optional[float] = None
    ms_per_frame: Optional[float] = None
    est_city_daily_minutes: Optional[float] = None
    device: Optional[str] = None


class ObservedEconomicsBrief(BaseModel):
    underpayment_rub: float = 0.0
    penalty_44fz_rub: float = 0.0
    energy_loss_rub: float = 0.0


class ExtrapolatedEconomicsBrief(BaseModel):
    city_factor: float = 1.0
    annual_effect_rub: float = 0.0
    annual_system_cost_rub: float = 0.0
    payback_months: Optional[float] = None


class OverviewResponse(BaseModel):
    cameras_total: int
    cameras_by_quality: dict[SeriesQuality, int]
    cameras_by_jurisdiction: dict[Jurisdiction, int]
    night_ir_share_avg: Optional[float] = None
    incidents_open_by_type: dict[IncidentType, int]
    economics_observed: ObservedEconomicsBrief
    economics_extrapolated_annual: ExtrapolatedEconomicsBrief
    benchmark: BenchmarkStats


class SiteSummary(BaseModel):
    site_code: str
    display_name: str
    location_type: LocationType
    jurisdiction: Jurisdiction
    default_gost_class: GostClass
    lat: Optional[float] = None
    lon: Optional[float] = None
    cameras_total: int = 0
    cameras_timeseries: int = 0
    cameras_broken: int = 0
    night_ir_share_avg: Optional[float] = None
    risk_score_avg: Optional[float] = None
    incidents_open: int = 0


# ---------- Cameras & Zones ----------

class ZoneItem(BaseModel):
    id: int
    camera_key: str
    name: str
    zone_type: ZoneType
    gost_class: GostClass
    jurisdiction: Jurisdiction
    polygon: list[list[float]] = Field(description="Нормированные вершины [[x,y], ...] в [0..1]")
    source: ZoneSource
    is_primary: bool = True
    length_m: Optional[float] = None


class ZoneUpdateRequest(BaseModel):
    name: Optional[str] = None
    zone_type: Optional[ZoneType] = None
    gost_class: Optional[GostClass] = None
    jurisdiction: Optional[Jurisdiction] = None
    polygon: Optional[list[list[float]]] = None
    length_m: Optional[float] = Field(default=None, ge=0.0)


class CameraNightPoint(BaseModel):
    night_date: str
    frames_count: int
    ir_share: Optional[float] = None
    e_night_median: Optional[float] = None
    u0_median: Optional[float] = None
    dark_share_median: Optional[float] = None
    lamp_blobs_median: Optional[float] = None
    d_night_median: Optional[float] = None
    persons_mean: Optional[float] = None
    baseline_e: Optional[float] = None
    baseline_ir_share: Optional[float] = None
    baseline_lamp_blobs: Optional[float] = None
    is_anomalous: bool = False
    representative_frame_id: Optional[int] = None


class CameraSummary(BaseModel):
    camera_key: str
    camera_id: str
    site_code: str
    site_display_name: str
    location_type: LocationType
    jurisdiction: Jurisdiction
    series_quality: SeriesQuality
    ts_source: TsSource
    frames_total: int
    frames_valid: int
    distinct_nights: int
    has_osd: bool
    fault_flags: list[str] = Field(default_factory=list)
    night_ir_share: Optional[float] = None
    u0_median: Optional[float] = None
    dark_share_median: Optional[float] = None
    d_cam: Optional[float] = None
    persons_mean: Optional[float] = None
    traffic_norm: Optional[float] = None
    risk_score: Optional[float] = None
    lamp_blobs_baseline: Optional[float] = None
    incidents_open: int = 0
    preview_night_frame_id: Optional[int] = None
    preview_day_frame_id: Optional[int] = None


class CameraListResponse(BaseModel):
    total: int
    items: list[CameraSummary]


class CameraPatchRequest(BaseModel):
    jurisdiction: Optional[Jurisdiction] = None
    location_type: Optional[LocationType] = None
    lux_calibration_factor: Optional[float] = Field(default=None, gt=0.0)


# ---------- Incidents ----------

class IncidentItem(BaseModel):
    id: int
    incident_type: IncidentType
    camera_key: Optional[str] = None
    camera_id: Optional[str] = None
    site_code: str
    site_display_name: str
    zone_id: Optional[int] = None
    jurisdiction: Jurisdiction
    status: IncidentStatus
    severity: Severity
    confidence: Confidence
    started_at: Optional[str] = None
    ended_at: Optional[str] = None
    nights_count: int = 0
    overdue_days: int = 0
    points_affected: int = 1
    risk_score: float = 0.0
    d_value: Optional[float] = None
    u0_value: Optional[float] = None
    traffic_value: Optional[float] = None
    underpayment_rub: float = 0.0
    penalty_44fz_rub: float = 0.0
    energy_loss_rub: float = 0.0
    before_frame_id: Optional[int] = None
    after_frame_id: Optional[int] = None
    evidence_before_url: Optional[str] = None
    evidence_after_url: Optional[str] = None
    summary: str
    details: dict[str, Any] = Field(default_factory=dict)
    created_at: str
    updated_at: str


class IncidentListResponse(BaseModel):
    total: int
    items: list[IncidentItem]


class IncidentPatchRequest(BaseModel):
    status: Optional[IncidentStatus] = None
    notes: Optional[str] = None


class CameraDetailResponse(CameraSummary):
    width: Optional[int] = None
    height: Optional[int] = None
    sun_consistency: Optional[float] = None
    lux_calibration_factor: Optional[float] = None
    lux_calibrated_at: Optional[str] = None
    zones: list[ZoneItem] = Field(default_factory=list)
    nights: list[CameraNightPoint] = Field(default_factory=list)
    incidents: list[IncidentItem] = Field(default_factory=list)


# ---------- Economics (3 Pockets) ----------

class Pocket1Contract(BaseModel):
    scope: Literal["observed", "extrapolated"]
    contract_price_rub: float
    contract_days: int
    point_day_cost_rub: float
    repair_deadline_days: int
    cb_key_rate: float
    outage_incidents_count: int
    total_overdue_point_days: int
    underpayment_rub: float
    penalty_44fz_rub: float
    pp1042_stage_potential_rub: float = Field(
        description="Справочный потенциал штрафа по ПП № 1042 при системном нарушении (не включается в базовый ROI)"
    )


class Pocket2Energy(BaseModel):
    scope: Literal["observed", "extrapolated"]
    tariff_day_rub_kwh: float
    lamp_kw: float
    daytime_incidents_count: int
    total_burning_hours: float
    energy_loss_rub: float


class Pocket3NewPoles(BaseModel):
    chronic_dark_zones_count: int
    top_priority_cameras: int
    estimated_poles_needed: Optional[int] = None
    estimated_capex_rub: Optional[float] = None


class SystemCostBlock(BaseModel):
    deployment_mode: DeploymentMode
    city_cameras_total: int
    frames_per_camera_day: int
    frames_per_day_total: int
    effective_fps: float
    capex_rub: float
    amortization_years: float
    opex_rub_year: float
    annual_total_cost_rub: float


class EconomicsResponse(BaseModel):
    period_days: int
    jurisdiction: Jurisdiction
    cameras_observed: int
    points_observed: int
    city_factor: float
    pocket1_observed: Pocket1Contract
    pocket1_extrapolated_annual: Pocket1Contract
    pocket2_observed: Pocket2Energy
    pocket2_extrapolated_annual: Pocket2Energy
    pocket3_new_poles: Pocket3NewPoles
    system_cost: SystemCostBlock
    annual_effect_observed_rub: float
    annual_effect_extrapolated_rub: float
    payback_months_extrapolated: Optional[float] = None
    disclaimer: str


class DarkPriorityItem(BaseModel):
    rank: int
    camera_key: str
    camera_id: str
    site_code: str
    site_display_name: str
    zone_name: str
    gost_class: GostClass
    jurisdiction: Jurisdiction
    d_cam: float
    u0_median: Optional[float] = None
    night_ir_share: Optional[float] = None
    persons_mean: Optional[float] = None
    risk_score: float
    length_m: Optional[float] = None
    poles_needed: Optional[int] = None
    preview_night_frame_id: Optional[int] = None


# ---------- Acts (МКУ «КСЗ») ----------

class ActGenerateRequest(BaseModel):
    period_start: str
    period_end: str
    jurisdiction: Jurisdiction = "municipal"
    incident_ids: Optional[list[int]] = None
    include_chronic_dark: bool = True
    notes: Optional[str] = None


class ActSummary(BaseModel):
    id: int
    act_number: str
    period_start: str
    period_end: str
    jurisdiction: Jurisdiction
    incidents_count: int
    total_underpayment_rub: float
    total_penalty_rub: float
    total_energy_loss_rub: float
    pp1042_potential_rub: float
    docx_url: Optional[str] = None
    xlsx_url: Optional[str] = None
    notes: Optional[str] = None
    created_at: str


# ---------- Этап 3: жизненный цикл, ТЗ, проверка фото (синхронно с schema.sql и api.ts) ----------

LifecycleStatus = Literal["unconfirmed", "notified", "claim", "resolved_on_time", "resolved_overdue"]
TzParser = Literal["default", "rules", "gigachat", "manual"]


class TzDeadline(BaseModel):
    category: str
    hours: float
    applies_to: list[str]


class TzRules(BaseModel):
    burning_norm: float
    recheck_hours: float = 24.0
    line_outage_hours: float
    key_rate: float
    penalty_divisor: float
    pp1042_rate: float
    deadlines: list[TzDeadline]
    contract_price_rub: Optional[float] = None
    period_start: Optional[str] = None
    period_end: Optional[str] = None


class TzApplyRequest(BaseModel):
    profile_id: int
    overrides: Optional[dict[str, Any]] = None


class RecheckRequest(BaseModel):
    advance_hours: Optional[float] = None
    steps: int = 1
    until_next: bool = False


class TzManualRequest(BaseModel):
    rules: dict[str, Any]
    name: Optional[str] = None


class ObservationRequest(BaseModel):
    observation: Optional[Literal["lit", "dark"]] = None


class ReactionStats(BaseModel):
    sim_now: str
    is_night: bool
    incidents_on_control: int
    unconfirmed: int = 0
    glare_frames_excluded: int = 0
    recheck_hours: float = 24.0
    next_check_at: Optional[str] = None
    stale_claims: int = 0
    active: int
    resolved_total: int
    resolved_on_time: int
    resolved_overdue: int
    on_time_share: Optional[float] = None
    active_claims: int
    mttr_hours: Optional[float] = None
    burning_share_observed: float
    burning_norm: float
    points_observed: int
    notifications_sent: dict[str, int]
    duplicates_suppressed: int
    rechecks_done: int
    claims_underpayment_rub: float
    claims_penalty_rub: float
    is_simulated: bool = True


# ---------- Этап 4: закрытый контур, авторизация, настройки, дашборд руководителя, журнал фото ----------

class AuthLoginRequest(BaseModel):
    username: str
    password: str


class AuthUser(BaseModel):
    username: str
    full_name: str
    role: Literal["operator", "director", "admin"]
    role_label: str
    logged_in_at: Optional[str] = None


class AuthLoginResponse(BaseModel):
    token: str
    user: AuthUser


class AppSettings(BaseModel):
    photo_mode: Literal["detailed", "fast"] = "detailed"
    photo_deadline_seconds: float = Field(default=10.0, ge=1.0)
    auto_gost_by_camera: bool = True
    default_gost_class: GostClass = "P4"
    closed_contour: bool = True
    contour_label: str = "Закрытый контур · локальный ИИ"


class AppSettingsPatch(BaseModel):
    photo_mode: Optional[Literal["detailed", "fast", "ai"]] = None
    photo_deadline_seconds: Optional[float] = Field(default=None, ge=1.0)
    auto_gost_by_camera: Optional[bool] = None
    default_gost_class: Optional[GostClass] = None


class ManagementKpiTrigger(BaseModel):
    key: str
    label: str
    count: int
    severity: Literal["critical", "warning", "ok", "info"]
    route: str


class ManagementSystemActivity(BaseModel):
    active_users_online: int
    ai_load_percent: int
    ai_status_ru: str
    queue_pending: int
    cameras_monitored: int
    capacity_recommendation_ru: str


class ManagementPeriodComparison(BaseModel):
    current_period_label: str
    previous_period_label: str
    burning_share_current_pct: float
    burning_norm_pct: float
    outages_current: int
    outages_previous_ref: int
    resolved_on_time_current: int
    resolved_overdue_current: int
    overdue_open_current: int
    mttr_hours_current: Optional[float] = None
    is_previous_simulated: bool = True


class ManagementWorkFacts(BaseModel):
    on_control: int
    in_progress: int
    resolved_on_time: int
    resolved_overdue: int
    overdue_open: int
    potential_savings_ref_rub: float
    disclaimer_ru: str


class ManagementDashboard(BaseModel):
    kpi_triggers: list[ManagementKpiTrigger]
    system_activity: ManagementSystemActivity
    period_comparison: ManagementPeriodComparison
    work_facts: ManagementWorkFacts


PhotoIncidentStatus = Literal["notified", "claim", "resolved_on_time", "resolved_overdue", "ok"]


class PhotoIncidentItem(BaseModel):
    id: int
    street_key: str
    street_name: str
    gost_class: GostClass
    status: PhotoIncidentStatus
    status_ru: str
    deadline_seconds: float
    detected_at: str
    deadline_at: str
    last_checked_at: str
    resolved_at: Optional[str] = None
    reaction_seconds: Optional[float] = None
    overdue_seconds: float = 0.0
    remaining_seconds: float = 0.0
    checks_count: int = 1
    notifications_sent: int = 1
    duplicates_suppressed: int = 0
    points_affected: int = 1
    underpayment_rub: float = 0.0
    penalty_rub: float = 0.0
    first_verdict_ru: Optional[str] = None
    last_verdict_ru: Optional[str] = None
    first_card_url: Optional[str] = None
    last_card_url: Optional[str] = None
    notes: Optional[str] = None


class PhotoIncidentsSummary(BaseModel):
    resolved_on_time: int
    resolved_overdue: int
    overdue_open: int
    in_progress: int
    ok: int
    total_overdue_seconds: float


class PhotoIncidentsResponse(BaseModel):
    total: int
    total_underpayment_rub: float
    total_penalty_rub: float
    potential_savings_ref_rub: float
    summary: PhotoIncidentsSummary
    items: list[PhotoIncidentItem]


class CameraMaintenanceItem(BaseModel):
    id: int
    camera_key: str
    camera_id: str
    site_code: str
    site_display_name: str
    status: IncidentStatus
    severity: Severity
    fault_code: str
    fault_ru: str
    recommended_action_ru: str
    is_ir: bool
    metrics: dict[str, Any] = Field(default_factory=dict)
    frame_id: Optional[int] = None
    image_url: Optional[str] = None
    evidence_url: Optional[str] = None
    created_at: str


class CameraMaintenanceResponse(BaseModel):
    total: int
    recipient: str
    docx_url: str
    xlsx_url: str
    items: list[CameraMaintenanceItem]
