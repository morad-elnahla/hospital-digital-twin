export type Unit = "WARD" | "ER" | "ICU" | "CLINIC";
export type Params = Record<string, string | number>;
export type Reason = { code: string; params?: Params };
export type Slot = { resource_id?: string; domain?: string; start?: string };
export type Action = {
  pool?: string;
  delta?: number;
  booking_id?: string;
  from_slot?: Slot;
  to_slot?: Slot;
  detail?: string;
  code?: string;
};
export type Intervention = {
  type:
    | "demand_change"
    | "er_arrivals_surge"
    | "staff_change"
    | "bed_change"
    | "or_closed"
    | "reschedule_surgery";
  unit?: string;
  x?: number;
  role?: string;
  delta?: number;
  absent_pct?: number;
  or_id?: string | null;
  dates?: string[];
  booking_id?: string;
  target?: Slot;
};
export type Scenario = {
  unit: Unit;
  as_of: string;
  horizon: number;
  seed: number;
  interventions: Intervention[];
  demand_multiplier: number;
};
export type Draft = { id: string; scenario: Scenario; status: string; created_by: string };
export type BedState = {
  beds: number;
  peak_demand_beds?: number | null;
  peak_utilisation_pct?: number | null;
  shortfall_beds?: number | null;
  assumed_relief_beds?: number;
  shortfall_if_assumed_beds?: number;
};
export type BedAssumption = {
  added_beds: number;
  shortfall: number;
  template_ratio: number;
  nurses_on_shift: number;
  observed_patients_per_nurse: number | null;
  hypothetical_beds_per_nurse?: number | null;
  nurses_needed: number;
};
export type BedResult = {
  beds: number;
  demand: number;
  baseline: number;
  shortfall: number;
  capacity_after: number;
  residual_shortfall_beds: number;
  model?: string;
  occupied_now?: number;
  transfer_limit?: { en: string; ar: string };
  nurse_demand?: { required: number; available: number };
  status: string;
  reason_code: string;
  reason_params: Params;
  why_nothing_moved?: Reason;
  what_would_help?: Reason[];
  bed_addition_assumption?: BedAssumption;
};
type Unavailable = { status: string; reason_code: string; reason_params: Params };
export type TransferReview = {
  selected_beds?: number;
  selected_actions?: { pool: string; delta: number }[];
  review_quantity?: number;
  recommended_beds: number | null;
  summary: { en: string; ar: string };
  donor?: string;
  receiver?: string;
  options: Array<{
    beds: number;
    worsening: string[];
    improving: string[];
    units: Record<
      string,
      {
        capacity_before?: number;
        capacity_after?: number;
        shortage_before: number | null;
        shortage_after: number | null;
        wait: ErFlow["metrics"][string] | null;
        metrics?: ErFlow["metrics"] | null;
        queue: ErFlow["metrics"][string] | null;
      }
    >;
  }>;
};
export type ErFlow = {
  ward_standard?: Pick<ErFlow, "metrics" | "holdouts"> | null;
  metrics: Record<
    string,
    { before: number; after: number; delta: number; p10: number; p90: number }
  >;
  replicates: number;
  holdouts: { day: string; observed: Record<string, number>; predicted: Record<string, number> }[];
};
export type Core = {
  staff_delta?: Record<string, number>;
  er_flow?: ErFlow | null;
  transfer_review?: TransferReview | null;
  bed_demand: Record<string, BedResult>;
  before_after_delta: Record<string, { baseline_shortfall: number; scenario_shortfall: number }>;
  er_arrivals: { baseline_mean: number; scenario_mean: number; bed_impact: Reason };
  doctor_demand: Record<string, Unavailable>;
  resource_demand: Record<string, Unavailable>;
  notes: { warning_code: string; warning_params: Params }[];
  rejected: { intervention: Intervention; reason_code: string; reason_params: Params }[];
  wait_revenue_overtime: Record<string, Unavailable>;
};
export type DecisionStatus = {
  status?: string;
  no_action_code?: string | null;
  note?: string | null;
  no_action_reason?: string;
  unmet?: Record<string, number>;
  card?: { unmet?: Record<string, number> };
};
export type AgentReport = {
  agent: string;
  status?: string;
  proposals: unknown[];
  unavailable?: string[];
  findings?: { pool: string; projected: number; total: number }[];
};
type Card = {
  unmet?: Record<string, number>;
  unmet_if_assumed?: Record<string, number>;
  critical_bottleneck?: string | null;
  waiting_minutes_saved?: number | null;
  confidence?: number | string | null;
  summary?: string;
  assumptions?: string[];
  unverified?: string[];
  warnings?: string[];
};
export type DecisionViewData = DecisionStatus & {
  card?: Card;
  escalation_note?: string;
  scenario_core?: { bed_demand?: Record<string, { residual_shortfall_beds: number }> } | null;
  accepted?: { id: string; title: string; rationale?: string[] }[];
  rejected?: { proposal: { id: string; title: string }; reasons: string[] }[];
  reports?: AgentReport[];
};
type RecordFields = {
  id: string;
  scenario: Scenario;
  scenario_core?: Core;
  as_of: string;
  status: string;
  stale: boolean;
  stale_reason?: string;
};
export type Decision = RecordFields & DecisionViewData;
export type DecisionItemData = RecordFields &
  DecisionStatus & {
    accepted: number;
    rejected: number;
    approved_by?: string | null;
    created_at: string;
    decided_at?: string | null;
    escalation_note?: string | null;
  };
export type Sandbox = {
  capacities: Record<string, number>;
  revision: number;
  applied: {
    decision_id: string;
    seed?: number;
    unit: Unit;
    er_flow?: ErFlow | null;
    transfer_review?: TransferReview | null;
    bed_demand: Record<string, BedResult>;
    actions: Action[];
  }[];
};
type Suggestion = { proposal_id: string; agent: string; action: Action; label_code: string };
export type Preview = {
  scenario: Scenario;
  as_of: string;
  core: Core;
  status: string;
  sandbox_rev: number;
  policy_fp: string;
  simulation_id: string;
  decision: DecisionViewData;
  before: Record<string, BedState>;
  after: Record<string, BedState>;
  bed_change: Record<string, number>;
  capacity_cost_change_egp_per_day: number;
  rescheduled_bookings: number;
  scenario_relevant_actions: Suggestion[];
  not_related_actions: Suggestion[];
  unavailable: { metric: string; reason: string }[];
};
