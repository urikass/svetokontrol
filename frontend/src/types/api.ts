// Зеркало backend/app/schemas.py и contracts/API_CONTRACT.md.
// При изменении поля обновлять синхронно в schema.sql, schemas.py и этом файле.

export type LocationType =
  | "park"
  | "street"
  | "sidewalk"
  | "plaza"
  | "embankment"
  | "yard"
  | "unknown";

export type Jurisdiction = "municipal" | "uk_yard" | "unknown";
export type SeriesQuality = "timeseries" | "snapshot" | "insufficient" | "broken";
export type TsSource = "osd" | "filename_verified" | "unknown";
export type Regime = "unscanned" | "day" | "night_color" | "night_ir" | "invalid";
export type ZoneType = "sidewalk" | "roadway" | "path" | "plaza" | "ignore";
export type GostClass = "P1" | "P2" | "P3" | "P4" | "P5" | "P6" | "ROAD";
export type ZoneSource = "segformer" | "manual" | "fallback_bottom55";
export type IncidentType =
  | "chronic_dark"
  | "lamp_outage"
  | "line_outage"
  | "daytime_burning"
  | "camera_fault";
export type IncidentStatus = "open" | "acknowledged" | "in_act" | "resolved" | "dismissed";
export type Severity = "critical" | "high" | "medium" | "low";
export type Confidence = "high" | "medium" | "low";
export type DeploymentMode = "on_premise" | "cloud";

export interface BenchmarkStats {
  last_stage: string | null;
  frames_processed: number;
  duration_sec: number | null;
  ms_per_frame: number | null;
  est_city_daily_minutes: number | null;
  device: string | null;
}

export interface OverviewResponse {
  cameras_total: number;
  cameras_by_quality: Record<SeriesQuality, number>;
  cameras_by_jurisdiction: Record<Jurisdiction, number>;
  night_ir_share_avg: number | null;
  incidents_open_by_type: Record<IncidentType, number>;
  economics_observed: {
    underpayment_rub: number;
    penalty_44fz_rub: number;
    energy_loss_rub: number;
  };
  economics_extrapolated_annual: {
    city_factor: number;
    annual_effect_rub: number;
    annual_system_cost_rub: number;
    payback_months: number | null;
  };
  benchmark: BenchmarkStats;
}

export interface SiteSummary {
  site_code: string;
  display_name: string;
  location_type: LocationType;
  jurisdiction: Jurisdiction;
  default_gost_class: GostClass;
  lat: number | null;
  lon: number | null;
  cameras_total: number;
  cameras_timeseries: number;
  cameras_broken: number;
  night_ir_share_avg: number | null;
  risk_score_avg: number | null;
  incidents_open: number;
}

export interface ZoneItem {
  id: number;
  camera_key: string;
  name: string;
  zone_type: ZoneType;
  gost_class: GostClass;
  jurisdiction: Jurisdiction;
  polygon: [number, number][];
  source: ZoneSource;
  is_primary: boolean;
  length_m: number | null;
}

export interface CameraNightPoint {
  night_date: string;
  frames_count: number;
  ir_share: number | null;
  e_night_median: number | null;
  u0_median: number | null;
  dark_share_median: number | null;
  lamp_blobs_median: number | null;
  d_night_median: number | null;
  persons_mean: number | null;
  baseline_e: number | null;
  baseline_ir_share: number | null;
  baseline_lamp_blobs: number | null;
  is_anomalous: boolean;
  representative_frame_id: number | null;
}

export interface CameraSummary {
  camera_key: string;
  camera_id: string;
  site_code: string;
  site_display_name: string;
  location_type: LocationType;
  jurisdiction: Jurisdiction;
  series_quality: SeriesQuality;
  ts_source: TsSource;
  frames_total: number;
  frames_valid: number;
  distinct_nights: number;
  has_osd: boolean;
  fault_flags: string[];
  night_ir_share: number | null;
  u0_median: number | null;
  dark_share_median: number | null;
  d_cam: number | null;
  persons_mean: number | null;
  traffic_norm: number | null;
  risk_score: number | null;
  lamp_blobs_baseline: number | null;
  incidents_open: number;
  preview_night_frame_id: number | null;
  preview_day_frame_id: number | null;
}

export interface CameraListResponse {
  total: number;
  items: CameraSummary[];
}

export interface IncidentItem {
  id: number;
  incident_type: IncidentType;
  camera_key: string | null;
  camera_id: string | null;
  site_code: string;
  site_display_name: string;
  zone_id: number | null;
  jurisdiction: Jurisdiction;
  status: IncidentStatus;
  severity: Severity;
  confidence: Confidence;
  started_at: string | null;
  ended_at: string | null;
  nights_count: number;
  overdue_days: number;
  points_affected: number;
  risk_score: number;
  d_value: number | null;
  u0_value: number | null;
  traffic_value: number | null;
  underpayment_rub: number;
  penalty_44fz_rub: number;
  energy_loss_rub: number;
  before_frame_id: number | null;
  after_frame_id: number | null;
  evidence_before_url: string | null;
  evidence_after_url: string | null;
  summary: string;
  details: Record<string, unknown>;
  created_at: string;
  updated_at: string;
}

export interface IncidentListResponse {
  total: number;
  items: IncidentItem[];
}

export interface CameraDetailResponse extends CameraSummary {
  width: number | null;
  height: number | null;
  sun_consistency: number | null;
  lux_calibration_factor: number | null;
  lux_calibrated_at: string | null;
  zones: ZoneItem[];
  nights: CameraNightPoint[];
  incidents: IncidentItem[];
}

export interface Pocket1Contract {
  scope: "observed" | "extrapolated";
  contract_price_rub: number;
  contract_days: number;
  point_day_cost_rub: number;
  repair_deadline_days: number;
  cb_key_rate: number;
  outage_incidents_count: number;
  total_overdue_point_days: number;
  underpayment_rub: number;
  penalty_44fz_rub: number;
  pp1042_stage_potential_rub: number;
}

export interface Pocket2Energy {
  scope: "observed" | "extrapolated";
  tariff_day_rub_kwh: number;
  lamp_kw: number;
  daytime_incidents_count: number;
  total_burning_hours: number;
  energy_loss_rub: number;
}

export interface Pocket3NewPoles {
  chronic_dark_zones_count: number;
  top_priority_cameras: number;
  estimated_poles_needed: number | null;
  estimated_capex_rub: number | null;
}

export interface SystemCostBlock {
  deployment_mode: DeploymentMode;
  city_cameras_total: number;
  frames_per_camera_day: number;
  frames_per_day_total: number;
  effective_fps: number;
  capex_rub: number;
  amortization_years: number;
  opex_rub_year: number;
  annual_total_cost_rub: number;
}

export interface EconomicsResponse {
  period_days: number;
  jurisdiction: Jurisdiction;
  cameras_observed: number;
  points_observed: number;
  city_factor: number;
  pocket1_observed: Pocket1Contract;
  pocket1_extrapolated_annual: Pocket1Contract;
  pocket2_observed: Pocket2Energy;
  pocket2_extrapolated_annual: Pocket2Energy;
  pocket3_new_poles: Pocket3NewPoles;
  system_cost: SystemCostBlock;
  annual_effect_observed_rub: number;
  annual_effect_extrapolated_rub: number;
  payback_months_extrapolated: number | null;
  disclaimer: string;
}

export interface DarkPriorityItem {
  rank: number;
  camera_key: string;
  camera_id: string;
  site_code: string;
  site_display_name: string;
  zone_name: string;
  gost_class: GostClass;
  jurisdiction: Jurisdiction;
  d_cam: number;
  u0_median: number | null;
  night_ir_share: number | null;
  persons_mean: number | null;
  risk_score: number;
  length_m: number | null;
  poles_needed: number | null;
  preview_night_frame_id: number | null;
}

export interface ActGenerateRequest {
  period_start: string;
  period_end: string;
  jurisdiction?: Jurisdiction;
  incident_ids?: number[] | null;
  include_chronic_dark?: boolean;
  notes?: string | null;
}

export interface ActSummary {
  id: number;
  act_number: string;
  period_start: string;
  period_end: string;
  jurisdiction: Jurisdiction;
  incidents_count: number;
  total_underpayment_rub: number;
  total_penalty_rub: number;
  total_energy_loss_rub: number;
  pp1042_potential_rub: number;
  /** Справочно: возможная экономия при подтверждении комиссией (программа не начисляет удержания и пени). */
  potential_savings_ref_rub?: number;
  docx_url: string | null;
  xlsx_url: string | null;
  notes: string | null;
  created_at: string;
}

// ---------- Этап 3: жизненный цикл, ТЗ, проверка фото (синхронно с schema.sql и schemas.py) ----------

export type LifecycleStatus = "unconfirmed" | "notified" | "claim" | "resolved_on_time" | "resolved_overdue";
export type TzParser = "default" | "rules" | "gigachat" | "manual";

export interface TzDeadline {
  category: string;
  hours: number;
  applies_to: string[]; // ROAD | P1..P6 | ARCH
}

export interface TzRules {
  burning_norm: number;
  recheck_hours: number; // повторная проверка инцидента, ч (рекомендуем 24 — следующим вечером)
  line_outage_hours: number;
  key_rate: number;
  penalty_divisor: number;
  pp1042_rate: number;
  deadlines: TzDeadline[];
  contract_price_rub?: number | null;
  period_start?: string | null;
  period_end?: string | null;
}

export interface TzParseResponse {
  profile_id: number;
  parser: TzParser;
  gigachat_available: boolean;
  error: string | null;
  extracted: Partial<TzRules>;
  effective_rules: TzRules;
  found_fields: string[];
  missing_fields: string[];
  quotes: string[];
  chars: number;
}

export interface TzProfile {
  id: number;
  name: string;
  source_filename: string | null;
  parser: TzParser;
  is_active: number;
  created_at: string;
  rules: Partial<TzRules>;
  quotes: string[];
}

export interface TzStateResponse {
  active_profile_id: number | null;
  rules: TzRules;
  profiles: TzProfile[];
  gigachat_available: boolean;
}

export interface NotificationItem {
  id: number;
  kind: "notify" | "claim";
  sent_at: string;
  recipient: string;
  payload: {
    kind: string;
    incident_type: IncidentType;
    address: string;
    coordinates: [number, number] | null;
    camera_id: string;
    started_at: string;
    deadline_at: string;
    tz_category: string;
    screenshot_url: string | null;
    summary: string;
    overdue_days?: number;
  };
}

export interface ConfirmationFrame {
  frame_id: number;
  y_mean: number;
  y_p995: number;
  regime: string;
  excluded: boolean;
  reason: string | null;
}

export interface Confirmation {
  status: "confirmed" | "unconfirmed";
  plan: string;
  source: string;
  valid: number;
  total: number;
  glare: number;
  cv?: number;
  frames: ConfirmationFrame[];
  note: string;
}

export interface LifecycleItem {
  incident_id: number;
  lifecycle_status: LifecycleStatus;
  tz_category: string | null;
  deadline_hours: number;
  notified_at: string;
  deadline_at: string;
  rechecks_count: number;
  last_recheck_at: string | null;
  last_observation: "dark" | "lit" | null;
  resolved_at: string | null;
  reaction_hours: number | null;
  overdue_days: number;
  claim_opened_at: string | null;
  underpayment_rub: number;
  penalty_rub: number;
  manual_observation: "dark" | "lit" | null;
  sim_repair_hours: number | null;
  is_simulated: number;
  tz_profile_id: number | null;
  next_check_at: string | null;
  confirm_status: "confirmed" | "unconfirmed" | null;
  confirmation: Confirmation;
  is_stale: boolean;
  incident_type: IncidentType;
  camera_key: string;
  camera_id: string | null;
  site_code: string;
  site_display_name: string | null;
  summary: string;
  points_affected: number;
  severity: Severity;
  risk_score: number;
  evidence_url: string | null;
  notifications: NotificationItem[];
}

export interface ReactionStats {
  sim_now: string;
  is_night: boolean;
  incidents_on_control: number;
  unconfirmed: number;
  glare_frames_excluded: number;
  recheck_hours: number;
  next_check_at: string | null;
  stale_claims: number;
  active: number;
  resolved_total: number;
  resolved_on_time: number;
  resolved_overdue: number;
  on_time_share: number | null;
  active_claims: number;
  mttr_hours: number | null;
  burning_share_observed: number;
  burning_norm: number;
  points_observed: number;
  notifications_sent: Partial<Record<"notify" | "claim", number>>;
  duplicates_suppressed: number;
  rechecks_done: number;
  claims_underpayment_rub: number;
  claims_penalty_rub: number;
  is_simulated: boolean;
}

export interface RecheckLogItem {
  id: number;
  sim_time: string;
  is_night: number;
  checked: number;
  still_dark: number;
  resolved: number;
  new_claims: number;
  new_notifications: number;
  duplicates_suppressed: number;
}

export interface LifecycleResponse {
  stats: ReactionStats;
  items: LifecycleItem[];
  recheck_log: RecheckLogItem[];
}

export interface RecheckResponse {
  steps: number;
  checked: number;
  still_dark: number;
  resolved: number;
  new_claims: number;
  new_notifications: number;
  duplicates_suppressed: number;
  check_rounds: number;
  sim_now: string;
  is_night: boolean;
  next_check_at: string | null;
  stats: ReactionStats;
}

export interface PhotoCheckResponse {
  id: number;
  mode: "ai" | "fast";
  gost_class: string;
  filename: string;
  regime: string;
  regime_reason?: string;
  osd_time?: string | null;
  mask_source?: string;
  mask_coverage?: number;
  persons?: number;
  vehicles?: number;
  clip_night_prob?: number;
  qc_valid: boolean;
  qc_flags: string[];
  verdict_code: string;
  verdict_ru: string;
  explanation_ru: string;
  u0_img: number;
  u0_norm: number;
  dark_share: number;
  lamp_blobs: number;
  d_frame: number;
  is_ir: boolean;
  far_black_share: number;
  noise_sigma: number;
  card_url: string;
  /** В закрытом контуре всегда available=false, used=false. */
  gigachat: { available: boolean; used: boolean; verdict?: Record<string, unknown> | null; error?: string };
  mode_label_ru?: string;
  street_name?: string;
  closed_contour?: boolean;
  incident_record?: PhotoIncident;
  incident_action_ru?: string;
}

// ---------- Закрытый контур: авторизация, настройки, дашборд руководителя, журнал фото ----------

export type UserRole = "operator" | "director" | "admin";

export interface AuthUser {
  username: string;
  full_name: string;
  role: UserRole;
  role_label: string;
  logged_in_at?: string;
}

export interface LoginResponse {
  token: string;
  user: AuthUser;
}

/** GET /auth/demo-accounts — без паролей. */
export interface DemoAccount {
  username: string;
  full_name: string;
  role: UserRole;
  role_label: string;
}

export interface HealthResponse {
  ok: boolean;
  ai_available: boolean;
  ai_busy?: boolean;
  closed_contour?: boolean;
  contour_label?: string;
  gigachat_available: boolean;
}

/** GET/PUT /settings — задаётся один раз по ТЗ. */
export interface AppSettings {
  photo_mode: "detailed" | "fast";
  photo_deadline_seconds: number;
  auto_gost_by_camera: boolean;
  default_gost_class: string;
  closed_contour?: boolean;
  contour_label?: string;
}

export interface KpiTrigger {
  key: string;
  label: string;
  count: number;
  severity: "critical" | "warning" | "ok" | "info";
  /** Например «/incidents?incident_type=lamp_outage» или «/control?status=claim». */
  route: string;
}

export interface SystemActivity {
  active_users_online: number;
  ai_load_percent: number;
  ai_status_ru: string;
  queue_pending: number;
  cameras_monitored: number;
  capacity_recommendation_ru: string;
}

export interface PeriodComparison {
  current_period_label: string;
  previous_period_label: string;
  burning_share_current_pct: number;
  burning_norm_pct: number;
  outages_current: number;
  outages_previous_ref: number;
  resolved_on_time_current: number;
  resolved_overdue_current: number;
  overdue_open_current: number;
  mttr_hours_current: number | null;
  /** true — прошлый период смоделирован (на UI подписывать «ориентир / моделирование»). */
  is_previous_simulated: boolean;
}

export interface WorkFacts {
  on_control: number;
  in_progress: number;
  resolved_on_time: number;
  resolved_overdue: number;
  overdue_open: number;
  potential_savings_ref_rub: number;
  disclaimer_ru: string;
}

export interface ManagementBlock {
  kpi_triggers: KpiTrigger[];
  system_activity: SystemActivity;
  period_comparison: PeriodComparison;
  work_facts: WorkFacts;
}

/** Поля /overview (/dashboard), добавленные для закрытого контура. */
export interface OverviewManagementFields {
  management: ManagementBlock;
  closed_contour: boolean;
  contour_label: string;
}

export type PhotoIncidentStatus = "notified" | "claim" | "resolved_on_time" | "resolved_overdue" | "ok";

export interface PhotoIncident {
  id: number;
  street_key: string;
  street_name: string;
  gost_class: string;
  status: PhotoIncidentStatus;
  status_ru: string;
  deadline_seconds: number;
  detected_at: string;
  deadline_at: string;
  last_checked_at: string;
  resolved_at: string | null;
  reaction_seconds: number | null;
  overdue_seconds: number;
  remaining_seconds: number;
  checks_count: number;
  notifications_sent: number;
  duplicates_suppressed: number;
  points_affected: number;
  first_verdict_ru: string | null;
  last_verdict_ru: string | null;
  first_card_url: string | null;
  last_card_url: string | null;
  notes: string | null;
}

export interface PhotoIncidentsResponse {
  total: number;
  summary: {
    resolved_on_time: number;
    resolved_overdue: number;
    overdue_open: number;
    in_progress: number;
    ok: number;
    total_overdue_seconds: number;
  };
  items: PhotoIncident[];
}
