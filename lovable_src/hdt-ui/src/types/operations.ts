// Aggregate response fields consumed by the dashboard.
export type Overview = {
  projected_shortages: Record<string, number | null>;
  as_of: string;
  bed_use: { available: number; closed: number; used: number };
  cards: Array<{
    delta_pct: number;
    key: string;
    label: string;
    source: string;
    spark: Array<number>;
    sub: { doctors: number; nurses: number; occupancy_pct: number; occupied: number };
    tone: string;
    unit: string;
    value: number;
  }>;
  departments: Array<{
    absences: number;
    arrivals: number;
    avg_wait_min: number;
    id: string;
    name: string;
    name_ar: string;
    occupancy_pct: number;
    overtime_hours: number;
    type: string;
  }>;
  er: {
    arrivals: Array<number>;
    dates: Array<string>;
    wait_avg: Array<number>;
    wait_p90: Array<number>;
  };
  finance: { dates: Array<string>; revenue_egp: Array<number>; risk_egp: Array<number> };
  forecast_occupancy: Record<
    string,
    Array<{
      actual: number;
      date: string;
      lower: number | null;
      predicted: number;
      upper: number | null;
    }>
  >;
  inpatient: { beds_total: number; occupancy_now_pct: number; occupied_now: number };
  latest_day: string;
  occupancy: {
    dates: Array<string>;
    er_pct: Array<number>;
    icu_pct: Array<number>;
    ward_pct: Array<number>;
  };
  performance: {
    er_wait_min: number;
    lwbs_pct: number;
    or_cancel_pct: number;
    or_delay_pct: number;
  };
  period: { from: string; to: string };
  pressure: Array<{
    delta_pct: number;
    id: string;
    metric: string;
    name: string;
    name_ar: string;
    type: string;
    unit: string;
  }>;
};
export type Capacity = {
  as_of: string;
  history_period: { from: string; to: string };
  sources: Array<string>;
  units: Record<
    string,
    {
      backtest: { days: number; mape: number; wape: number };
      beds_occupied_per_nurse: number;
      beds_total: number;
      flow: {
        acuity: { 1: number; 2: number; 3: number; 4: number; 5: number };
        arrivals_by_hour: Array<number>;
        dispositions: { LEFT_WITHOUT_BEING_SEEN: number };
        left_without_being_seen_pct: number;
        queue_peak_history: Array<number>;
        visits_in_window: number;
        wait_avg_history: Array<number>;
        wait_p90_history: Array<number>;
        window: { from: string; to: string };
      };
      forecast_pct: Array<{
        actual: number;
        date: string;
        lower: number | null;
        predicted: number;
        upper: number | null;
      }>;
      nurses_on_shift: number;
      occupancy_history_pct: Array<number>;
      occupancy_now_pct: number;
      occupied_now: number;
    }
  >;
};
export type Staff = {
  absent_shifts_per_day: { dates: Array<string>; values: Array<number> };
  as_of: string;
  history_period: { from: string; to: string };
  observed_beds_per_nurse: Record<string, number>;
  on_shift_now: Array<{ count: number; kind: string; unit: string }>;
  overtime_cost_egp: { dates: Array<string>; values: Array<number> };
  overtime_hours: { dates: Array<string>; values: Array<number> };
  shifts_per_day: { dates: Array<string>; values: Array<number> };
  sources: Array<string>;
  workload_by_unit: Array<{
    at_or_above_90_pct: number;
    mean_pct: number;
    staff: number;
    unit: string;
  }>;
  workload_distribution: { buckets: Array<string>; staff: Array<number> };
};
export type OperatingRooms = {
  as_of: string;
  by_room: Array<{
    name: string;
    or_id: string;
    planned_utilisation_pct: number;
    specialty: string;
  }>;
  cancel_rate_pct: number;
  cancelled_expected_margin_egp: number;
  dates: Array<string>;
  delay_rate_pct: number;
  history_period: { from: string; to: string };
  rooms: number;
  sources: Array<string>;
  status_counts: Record<string, number>;
  surgeries_in_window: number;
  upcoming: {
    bookings: Array<number>;
    dates: Array<string>;
    load_pct: Array<number>;
    movable_elective: Array<number>;
  };
  utilisation_history_pct: Array<number>;
};
export type Alerts = {
  alerts: Array<{
    detail: string;
    detail_ar: string;
    evidence: { days: number; units: Array<string> };
    id: string;
    page: string;
    severity: string;
    source: string;
    title: string;
    title_ar: string;
  }>;
  as_of: string;
  baseline: { accepted: number; bottleneck: unknown; rejected: number };
  needs_attention: number;
  rejected: Array<unknown>;
  unmet: Record<string, unknown>;
};
export type Forecasts = {
  historical_capacity?: Record<string, number>;
  sandbox_capacity?: Record<string, number>;
  as_of: string;
  evidence: { unavailable: Array<string> };
  series: Array<{
    backtest: { days: number; mape: number; wape: number };
    forecast: Array<{
      actual: number;
      date: string;
      lower: number | null;
      predicted: number;
      upper: number | null;
    }>;
    history: { dates: Array<string>; values: Array<number> };
    key: string;
    table: string;
    title: string;
    unit: string;
  }>;
};
export type Quality = {
  checks: Array<{ detail: string; name: string; status: string; value: number }>;
  days: number;
  period: { from: string; to: string };
  summary: Record<string, number>;
  tables: Record<string, number>;
};
export type SystemStatus = {
  data: { days: number; period: { from: string; to: string }; tables: Record<string, number> };
  features: Array<{ available: boolean; name: string; note: string }>;
  llm: { state: string; configured: boolean; env: Array<string>; model: string; provider: string };
  quality: Record<string, number>;
};
export type Policies = {
  fingerprint: string;
  nurse_ratio: Array<{ approved: boolean; source: string; unit: string; value: number | null }>;
};
export type Knowledge = {
  pack_policies: Array<{ id: string; source: string; text: string }>;
  passages: Array<{ title?: string; source: string; text: string }>;
  query: string;
  sources: Array<{ country: string; id: string; status: string; title: string; version: string }>;
};
