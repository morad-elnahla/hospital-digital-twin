import type {
  Preview,
  Draft,
  Decision,
  Unit,
  Intervention,
  BedState,
  BedAssumption,
} from "@/types/scenario";
import type { OperatingRooms } from "@/types/operations";
import { ScenarioResult } from "@/components/hdt/scenario-result";
import { createFileRoute, useNavigate } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { motion } from "framer-motion";
import { useMemo, useState } from "react";
import { FlaskConical, Plus, Save, Trash2 } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useApp, useHdt } from "@/lib/app-state";
import { fmt, fmtWhen } from "@/lib/i18n";
import {
  formatIntervention,
  formatScenarioAction,
  scenarioBedViews,
  scenarioMessage,
} from "@/lib/scenario-ui";
import { cn } from "@/lib/utils";
import { Empty, ErrorBox, PageHead, PageSkeleton, Panel, Pill } from "@/components/hdt/kit";
import { DecisionView, UnavailableList } from "@/components/hdt/decision-view";
import { selectPreview, selectSavedDecision } from "@/lib/assistant-context";
import { DemandMultiplierControl } from "@/components/hdt/demand-multiplier-control";

export const Route = createFileRoute("/simulator")({
  head: () => ({
    meta: [
      { title: "Scenario Lab · Hospital Digital Twin" },
      {
        name: "description",
        content: "Compose and review operational scenarios against the hospital data.",
      },
    ],
  }),
  component: Simulator,
});

type InterventionType = Intervention["type"];
const UNITS = ["ER", "ICU", "WARD"] as const;
const TYPES: InterventionType[] = [
  "demand_change",
  "er_arrivals_surge",
  "staff_change",
  "bed_change",
  "or_closed",
  "reschedule_surgery",
];
const blank = (type: InterventionType, day: string): Intervention =>
  ({
    demand_change: { type, unit: "ICU", x: 1.2 },
    er_arrivals_surge: { type, x: 1.2 },
    staff_change: { type, unit: "ICU", role: "NURSE", delta: 1 },
    bed_change: { type, unit: "ICU", delta: 1 },
    or_closed: { type, or_id: null, dates: [day] },
    reschedule_surgery: {
      type,
      booking_id: "",
      target: { domain: "OR", resource_id: "", start: "" },
    },
  })[type];

function Simulator() {
  const { t, asOf, setAsOf, lang, can, mode, user } = useApp();
  const nav = useNavigate();
  const qc = useQueryClient();
  const previous = qc.getQueryData<{ key: string; preview: Preview; beds?: number }>([
    "manager-preview",
  ]);
  const [unit, setUnit] = useState<Unit>(previous?.preview.scenario.unit ?? "ICU");
  const [mult, setMult] = useState(previous?.preview.scenario.demand_multiplier ?? 1.3);
  const [horizon, setHorizon] = useState(previous?.preview.scenario.horizon ?? 7);
  const [seed, setSeed] = useState(previous?.preview.scenario.seed ?? 0);
  const [interventions, setInterventions] = useState<Intervention[]>(
    previous?.preview.scenario.interventions ?? [],
  );
  const [selectedBeds, selectBeds] = useState<number | undefined>(previous?.beds);
  const [previewKey, setPreviewKey] = useState<string | null>(previous?.key ?? null);
  const rooms = useHdt<OperatingRooms>("or").data?.by_room ?? [];
  const drafts = useQuery({
    queryKey: ["scenario-drafts", mode, user?.username],
    queryFn: () => api<Draft[]>("/api/scenario-drafts"),
    enabled: mode === "live" && !!user?.permissions.includes("preview"),
  });
  const body = useMemo(
    () => ({
      as_of: asOf,
      unit,
      multiplier: unit === "CLINIC" ? 1 : mult,
      horizon,
      seed,
      interventions: unit === "CLINIC" ? [] : interventions,
      language: lang,
      scenario_lab: true,
    }),
    [asOf, unit, mult, horizon, seed, interventions, lang],
  );
  const currentKey = JSON.stringify(body);
  const sim = useMutation({
    mutationFn: (request: typeof body) => api<Preview>("/api/simulate", request),
    onSuccess: (preview, request) => {
      selectPreview(preview.simulation_id, preview.core?.transfer_review?.review_quantity);
      qc.setQueryData(["manager-preview"], { key: JSON.stringify(request), preview });
      selectBeds(undefined);
      setPreviewKey(JSON.stringify(request));
      qc.invalidateQueries({ queryKey: ["hdt", mode, "/api/sandbox"] });
      qc.invalidateQueries({ queryKey: ["hdt", mode, "/api/policies"] });
    },
  });
  const preview = sim.data ?? previous?.preview;
  const run = useMutation({
    mutationFn: () =>
      api<Decision>("/api/run", {
        ...body,
        selected_beds: selectedBeds,
        simulation_id: preview?.simulation_id,
        policy_fp: preview?.policy_fp,
        sandbox_rev: preview?.sandbox_rev,
      }),
    onSuccess: (d) => {
      selectSavedDecision(d.id);
      qc.invalidateQueries({ queryKey: ["hdt"] });
      toast.success(`${t("scenario_decision_created")} · ${d.status}`);
      nav({ to: "/decisions" });
    },
    onError: (e) => {
      if (e.message.includes("Run preview again")) setPreviewKey(null);
      toast.error(e.message);
    },
  });
  const save = useMutation({
    mutationFn: () => api<Draft>("/api/scenario-drafts", body),
    onSuccess: (d) => {
      toast.success(t("draft_saved", { id: String(d.id).slice(0, 8) }));
      qc.invalidateQueries({ queryKey: ["scenario-drafts"] });
    },
    onError: (e) => toast.error(e.message),
  });
  const context = useHdt<{ revision: number }>("sandbox", { scoped: false });
  const policy = useHdt<{ fingerprint: string }>("policies", {
    scoped: false,
    enabled: can("policy"),
  });
  const previewValid =
    previewKey === currentKey &&
    (!context.data || context.data.revision === preview?.sandbox_rev) &&
    (!policy.data || policy.data.fingerprint === preview?.policy_fp?.slice(0, 12));
  const staleReason =
    context.data && context.data.revision !== preview?.sandbox_rev
      ? lang === "en"
        ? "Sandbox capacity changed after this preview."
        : "تغيرت سعة بيئة المحاكاة بعد المعاينة."
      : policy.data && policy.data.fingerprint !== preview?.policy_fp.slice(0, 12)
        ? lang === "en"
          ? "Operational policies changed after this preview."
          : "تغيرت السياسات التشغيلية بعد المعاينة."
        : t("preview_stale");
  const r = previewValid ? preview : null;
  const decisionLabel = t(r?.status === "ESCALATE" ? "record_escalation" : "submit_for_approval");
  const setInt = (i: number, patch: Partial<Intervention>) =>
    setInterventions((xs) => xs.map((x, n) => (n === i ? { ...x, ...patch } : x)));
  const reviewDraft = (d: Draft) => {
    const s = d.scenario;
    setAsOf(String(s.as_of ?? asOf));
    setUnit(s.unit);
    setMult(s.demand_multiplier);
    setHorizon(s.horizon ?? 7);
    setSeed(s.seed ?? 0);
    setInterventions(s.interventions ?? []);
    setPreviewKey(null);
    sim.reset();
    window.scrollTo({ top: 0, behavior: "smooth" });
  };

  return (
    <div className="space-y-5">
      <PageHead title={t("nav_simulator")} sub={t("sim_sub")} />
      <Panel prov="simulation" title={t("scenario_lab")} sub={t("scenario_lab_sub")}>
        <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
          <label className="space-y-1 text-xs font-semibold">
            {t("as_of")}
            <input
              lang={lang}
              type="datetime-local"
              value={asOf.slice(0, 16)}
              onChange={(e) => setAsOf(e.target.value ? `${e.target.value}:00` : asOf)}
              className="num block w-full rounded-lg border bg-card px-3 py-2"
            />
          </label>
          <label className="space-y-1 text-xs font-semibold">
            {t("horizon_days")}
            <input
              type="number"
              min={1}
              max={30}
              value={horizon}
              onChange={(e) => setHorizon(Number(e.target.value))}
              className="num block w-full rounded-lg border bg-card px-3 py-2"
            />
          </label>
          <label className="space-y-1 text-xs font-semibold">
            {t("scenario_unit")}
            <select
              value={unit}
              onChange={(e) => setUnit(e.target.value as Unit)}
              className="block w-full rounded-lg border bg-card px-3 py-2"
            >
              {[...UNITS, "CLINIC"].map((u) => (
                <option key={u} value={u}>
                  {t("unit_" + u)}
                </option>
              ))}
            </select>
          </label>
        </div>
        {unit === "CLINIC" ? (
          <p className="mt-4 text-sm">{t("clinic_scope")}</p>
        ) : (
          <div className="mt-4 max-w-2xl">
            <DemandMultiplierControl
              value={mult}
              onChange={setMult}
              label={t("demand_multiplier")}
              lang={lang}
              t={t}
            />
          </div>
        )}
        <details className="mt-3 rounded-xl border p-3 text-sm">
          <summary className="cursor-pointer font-semibold">{t("advanced_settings")}</summary>
          <label className="mt-3 block max-w-sm space-y-1 text-xs font-semibold">
            {t("repeatability_number")}
            <span
              className="ms-2 cursor-help text-muted-foreground"
              title={t("repeatability_tooltip")}
              aria-label={t("repeatability_tooltip")}
            >
              ⓘ
            </span>
            <input
              type="number"
              min={0}
              max={2147483647}
              value={seed}
              onChange={(e) => setSeed(Number(e.target.value))}
              className="num block w-full rounded-lg border bg-card px-3 py-2"
            />
          </label>
        </details>
        {unit !== "CLINIC" && (
          <div className="mt-5 space-y-3">
            {interventions.map((x, i) => (
              <InterventionEditor
                key={i}
                value={x}
                index={i}
                rooms={rooms}
                onChange={(p) => setInt(i, p)}
                onType={(type) =>
                  setInterventions((xs) =>
                    xs.map((x, n) => (n === i ? blank(type, asOf.slice(0, 10)) : x)),
                  )
                }
                onRemove={() => setInterventions((xs) => xs.filter((_, n) => n !== i))}
              />
            ))}
            <div className="flex flex-wrap items-center gap-2">
              <select
                id="intervention-type"
                className="rounded-lg border bg-card px-3 py-2 text-sm"
              >
                {TYPES.map((type) => (
                  <option key={type} value={type}>
                    {t(`intervention_${type}`)}
                  </option>
                ))}
              </select>
              <button
                onClick={() => {
                  const el = document.getElementById("intervention-type") as HTMLSelectElement;
                  setInterventions((xs) => [
                    ...xs,
                    blank(el.value as InterventionType, asOf.slice(0, 10)),
                  ]);
                  setPreviewKey(null);
                }}
                className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm font-semibold hover:bg-muted"
              >
                <Plus className="size-4" />
                {t("add_intervention")}
              </button>
            </div>
          </div>
        )}
        <div className="mt-5 flex flex-wrap gap-2">
          <button
            disabled={!can("preview") || sim.isPending}
            onClick={() => sim.mutate(body)}
            className="bg-brand inline-flex items-center gap-2 rounded-xl px-5 py-2.5 text-sm font-bold text-primary-foreground disabled:opacity-50"
          >
            <FlaskConical className="size-4" />
            {sim.isPending
              ? t("loading")
              : preview && !previewValid
                ? lang === "en"
                  ? "Run preview again"
                  : "إعادة تشغيل المعاينة"
                : t("run_preview")}
          </button>
          <button
            disabled={!previewValid || !can("preview") || save.isPending}
            onClick={() => save.mutate()}
            title={!previewValid ? t("preview_stale") : undefined}
            className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm font-semibold disabled:opacity-50"
          >
            <Save className="size-4" />
            {t("save_scenario_draft")}
          </button>
        </div>
        <p className="mt-3 text-xs text-muted-foreground">
          {t("scenario_lab_note")} · {t("schematic")}
        </p>
        {preview && !previewValid && (
          <p className="mt-2 text-xs font-semibold text-warn">{staleReason}</p>
        )}
        {sim.error && (
          <div className="mt-3">
            <ErrorBox error={sim.error} />
          </div>
        )}
      </Panel>

      {drafts.data && (
        <Panel title={t("scenario_drafts")} sub={t("draft_review_help")} prov="agent">
          {user?.role === "clinician" && (
            <p className="mb-3 rounded-lg bg-muted/60 p-3 text-xs">{t("draft_clinician_note")}</p>
          )}
          {drafts.data.length ? (
            <ul className="space-y-2">
              {drafts.data.map((d) => (
                <li
                  key={d.id}
                  className="flex flex-wrap items-center gap-3 rounded-lg border p-3 text-sm"
                >
                  <span className="num text-xs">{String(d.id).slice(0, 8)}</span>
                  <div className="min-w-48 flex-1">
                    <b>
                      {t(`unit_${d.scenario?.unit}`)} ×{d.scenario?.demand_multiplier}
                    </b>
                    {d.scenario?.interventions?.length > 0 && (
                      <ul className="mt-1 list-disc ps-5 text-xs text-muted-foreground">
                        {d.scenario.interventions.map((item, i: number) => (
                          <li key={i}>{formatIntervention(item, lang, t)}</li>
                        ))}
                      </ul>
                    )}
                  </div>
                  <span className="text-xs text-muted-foreground">
                    {fmtWhen(lang, d.scenario?.as_of)} · {d.status} · {d.created_by}
                  </span>
                  <button
                    onClick={() => reviewDraft(d)}
                    className="ms-auto rounded-lg border px-3 py-1.5 text-xs font-semibold"
                  >
                    {t("review_draft")}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <Empty>{t("no_scenario_drafts")}</Empty>
          )}
          {drafts.error && <ErrorBox error={drafts.error} />}
        </Panel>
      )}

      {r && (
        <motion.div
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          className="space-y-4"
        >
          {r.scenario.unit === "CLINIC" && (
            <section className="surface p-5" aria-live="polite">
              <b>{t("clinic_moves", { count: r.scenario_relevant_actions?.length ?? 0 })}</b>
              <p className="mt-1 text-sm">{t("clinic_scope")}</p>
            </section>
          )}
          <ScenarioResult
            selected={selectedBeds}
            onSelect={(beds) => {
              selectBeds(beds);
              selectPreview(r.simulation_id, beds);
              qc.setQueryData(["manager-preview"], { key: currentKey, preview: r, beds });
            }}
            seed={r.scenario.seed}
            review={r.core?.transfer_review}
            flow={r.core?.er_flow}
            rows={r.core?.bed_demand}
            unit={r.scenario.unit}
          />
          {Object.entries(r.core.staff_delta ?? {}).map(([key, delta]) => {
            const [department, role] = key.split(":");
            return (
              <p className="surface p-4 text-sm" key={key} dir="auto">
                {t("staff_effect", {
                  unit: t("unit_" + department),
                  role: t(role),
                  delta: delta > 0 ? "+" + delta : delta,
                })}
              </p>
            );
          })}
          {r.core?.notes?.length > 0 && (
            <Panel title={t("scenario_warnings")} prov="simulation">
              <ul className="list-disc space-y-1 ps-5 text-sm">
                {r.core.notes.map((n, i: number) => (
                  <li key={i} dir="auto">
                    {scenarioMessage({ code: n.warning_code, params: n.warning_params }, t)}
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          {r.core?.rejected?.length > 0 && (
            <Panel title={t("intervention_rejections")} prov="simulation">
              <ul className="list-disc space-y-1 ps-5 text-sm">
                {r.core.rejected.map((n, i: number) => (
                  <li key={i} dir="auto">
                    {formatIntervention(n.intervention, lang, t)} —{" "}
                    {scenarioMessage({ code: n.reason_code, params: n.reason_params }, t)}
                  </li>
                ))}
              </ul>
            </Panel>
          )}
          {r.status !== "NO_ACTION" && (
            <button
              disabled={
                !previewValid ||
                selectedBeds === 0 ||
                preview?.status === "NO_ACTION" ||
                !can("run") ||
                run.isPending
              }
              onClick={() => run.mutate()}
              title={!can("run") ? t("no_permission") : decisionLabel}
              className="inline-flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm font-semibold disabled:opacity-50"
            >
              {decisionLabel}
            </button>
          )}
          {r.status === "ESCALATE" && <p className="text-sm font-medium">{t("escalation_hint")}</p>}
          <button
            onClick={() => {
              selectPreview(
                r.simulation_id,
                selectedBeds ?? r.core?.transfer_review?.review_quantity,
              );
              nav({ to: "/assistant" });
            }}
          >
            {t("nav_assistant")}
          </button>
          <details className="space-y-4">
            <summary>{lang === "en" ? "View details" : "عرض التفاصيل"}</summary>
            <div className="surface flex flex-wrap items-center gap-3 p-4">
              <Pill tone="info">
                {t("as_of")}: <bdi className="num">{fmtWhen(lang, r.as_of)}</bdi>
              </Pill>

              <span className="text-xs text-muted-foreground">
                {t(`unit_${r.scenario?.unit}`)} ×{r.scenario?.demand_multiplier} ·{" "}
                {t("horizon_days")}: {r.scenario?.horizon}
              </span>
            </div>
            {r.core.transfer_review?.review_quantity != null && (
              <p>
                {lang === "ar"
                  ? "تقرير اختبار أكبر كمية ممكنة"
                  : "Feasibility report for the maximum transfer"}{" "}
                · {r.core.transfer_review.review_quantity}
              </p>
            )}
            {r.scenario.unit !== "CLINIC" && <ScenarioCore r={r} />}
            {r.scenario?.interventions?.length > 0 && (
              <Panel title={t("scenario_interventions")} prov="simulation">
                <ul className="list-disc space-y-1 ps-5 text-sm">
                  {r.scenario.interventions.map((item, i: number) => (
                    <li key={i} dir="auto">
                      {formatIntervention(item, lang, t)}
                    </li>
                  ))}
                </ul>
              </Panel>
            )}
            {r.scenario.unit !== "CLINIC" && (
              <Panel title={t("before_after")} sub={t("capacity_arith")} prov="simulation">
                <div className="grid gap-3 md:grid-cols-3">
                  {UNITS.map((u) => {
                    const view = scenarioBedViews(u, r.before[u], r.after[u], r.core);
                    return (
                      <BeforeAfter
                        key={u}
                        unit={u}
                        b={view.before}
                        a={view.after}
                        change={r.bed_change[u]}
                        bedAssumption={r.core?.bed_demand?.[u]?.bed_addition_assumption}
                      />
                    );
                  })}
                </div>
                <div className="mt-3 grid grid-cols-2 gap-3 md:grid-cols-4">
                  <Fact
                    l={t("cost")}
                    v={`${fmt(r.capacity_cost_change_egp_per_day, 0)} ${t("u_EGP/day")}`}
                  />
                  <Fact l={t("rescheduled")} v={fmt(r.rescheduled_bookings, 0)} />
                </div>
              </Panel>
            )}
            <Panel title={t("proposed_actions")} sub={t("proposed_actions_sub")} prov="agent">
              {r.scenario_relevant_actions?.length ? (
                <ul className="list-disc space-y-1 ps-5 text-sm">
                  {r.scenario_relevant_actions.map((a, i: number) => (
                    <li key={i} dir="auto">
                      {t(`agent_${a.agent}`)}: {formatScenarioAction(a.action, lang, t)}
                    </li>
                  ))}
                </ul>
              ) : (
                <Empty>{t("no_scenario_actions")}</Empty>
              )}
              {!!r.not_related_actions?.length && (
                <details className="mt-3 rounded-lg border p-3 text-sm">
                  <summary className="cursor-pointer font-semibold">
                    {t("unrelated_suggestions_not_scenario", { n: r.not_related_actions.length })}
                  </summary>
                  <ul className="mt-2 list-disc space-y-1 ps-5 text-xs text-muted-foreground">
                    {r.not_related_actions.map((a, i: number) => (
                      <li key={`${a.proposal_id}-${i}`} dir="auto">
                        {t(a.label_code)}: {formatScenarioAction(a.action, lang, t)}
                      </li>
                    ))}
                  </ul>
                </details>
              )}
            </Panel>
            <UnavailableList items={r.unavailable} />
            {r.core?.wait_revenue_overtime && (
              <Panel title={t("unavailable_metrics")} prov="simulation">
                <ul className="space-y-1 text-sm">
                  {Object.entries(r.core.wait_revenue_overtime).map(([k, v]) => (
                    <li key={k}>
                      <b>{t(`metric_${k}`)}</b>: {t(`status_${v.status}`)} —{" "}
                      {scenarioMessage({ code: v.reason_code, params: v.reason_params }, t)}
                    </li>
                  ))}
                </ul>
              </Panel>
            )}
            <DecisionView d={r.decision} />
          </details>
        </motion.div>
      )}
    </div>
  );
}

function InterventionEditor({
  value: x,
  index,
  rooms,
  onChange,
  onType,
  onRemove,
}: {
  value: Intervention;
  index: number;
  rooms: OperatingRooms["by_room"];
  onChange: (p: Partial<Intervention>) => void;
  onType: (t: InterventionType) => void;
  onRemove: () => void;
}) {
  const { t } = useApp();
  const field = (
    label: string,
    value: string | number | undefined,
    change: (v: string) => void,
    type = "text",
    extra: React.InputHTMLAttributes<HTMLInputElement> = {},
  ) => (
    <label className="min-w-32 flex-1 space-y-1 text-[11px] font-semibold">
      {label}
      <input
        type={type}
        value={value ?? ""}
        onChange={(e) => change(e.target.value)}
        className="block w-full rounded-lg border bg-card px-2.5 py-2 text-sm"
        {...extra}
      />
    </label>
  );
  const unitField = (
    <label className="min-w-32 flex-1 space-y-1 text-[11px] font-semibold">
      {t("scenario_unit")}
      <select
        value={x.unit ?? "ICU"}
        onChange={(e) => onChange({ unit: e.target.value })}
        className="block w-full rounded-lg border bg-card px-2.5 py-2 text-sm"
      >
        {UNITS.map((u) => (
          <option key={u}>{u}</option>
        ))}
      </select>
    </label>
  );
  const roomField = (
    <label className="min-w-32 flex-1 space-y-1 text-[11px] font-semibold">
      {t("operating_room")}
      <select
        value={x.or_id ?? ""}
        onChange={(e) => onChange({ or_id: e.target.value || null })}
        className="block w-full rounded-lg border bg-card px-2.5 py-2 text-sm"
      >
        <option value="">{t("all_rooms")}</option>
        {rooms.map((r) => (
          <option key={r.or_id} value={r.or_id}>
            {r.name} · {r.or_id}
          </option>
        ))}
      </select>
    </label>
  );
  let inputs: React.ReactNode;
  if (x.type === "demand_change")
    inputs = (
      <>
        {unitField}
        {field(t("multiplier_x"), x.x, (v) => onChange({ x: Number(v) }), "number", {
          min: 0.1,
          max: 50,
          step: 0.1,
        })}
      </>
    );
  else if (x.type === "er_arrivals_surge")
    inputs = field(t("multiplier_x"), x.x, (v) => onChange({ x: Number(v) }), "number", {
      min: 0.1,
      max: 50,
      step: 0.1,
    });
  else if (x.type === "staff_change")
    inputs = (
      <>
        {unitField}
        <label className="min-w-32 flex-1 space-y-1 text-[11px] font-semibold">
          {t("staff_role")}
          <select
            value={x.role}
            onChange={(e) => onChange({ role: e.target.value })}
            className="block w-full rounded-lg border bg-card px-2.5 py-2 text-sm"
          >
            <option>NURSE</option>
            <option>DOCTOR</option>
          </select>
        </label>
        <label className="min-w-32 flex-1 space-y-1 text-[11px] font-semibold">
          {t("staff_change_mode")}
          <select
            value={x.absent_pct != null ? "absence" : "delta"}
            onChange={(e) =>
              onChange(
                e.target.value === "absence"
                  ? { absent_pct: 0, delta: undefined }
                  : { delta: 0, absent_pct: undefined },
              )
            }
            className="block w-full rounded-lg border bg-card px-2.5 py-2 text-sm"
          >
            <option value="delta">{t("staff_delta")}</option>
            <option value="absence">{t("staff_absence")}</option>
          </select>
        </label>
        {field(
          t(x.absent_pct != null ? "staff_absence" : "staff_delta"),
          x.delta ?? x.absent_pct,
          (v) =>
            onChange(
              x.absent_pct != null
                ? { absent_pct: Number(v), delta: undefined }
                : { delta: Number(v), absent_pct: undefined },
            ),
          "number",
          x.absent_pct != null
            ? { min: 0, max: 100, step: "any" }
            : { min: -1000, max: 1000, step: 1 },
        )}
      </>
    );
  else if (x.type === "bed_change")
    inputs = (
      <>
        {unitField}
        {field(t("bed_delta"), x.delta, (v) => onChange({ delta: Number(v) }), "number", {
          step: 1,
        })}
      </>
    );
  else if (x.type === "or_closed")
    inputs = (
      <>
        {roomField}
        {(x.dates ?? []).map((date, i, dates) => (
          <div key={i} className="flex items-end gap-1">
            {field(
              t("closure_dates"),
              date,
              (v) => onChange({ dates: dates.map((old, n) => (i === n ? v : old)) }),
              "date",
            )}
            {dates.length > 1 && (
              <button
                type="button"
                aria-label={t("remove_closure_date")}
                className="p-2 text-bad"
                onClick={() => onChange({ dates: dates.filter((_, n) => i !== n) })}
              >
                <Trash2 className="size-4" />
              </button>
            )}
          </div>
        ))}
        <button
          type="button"
          className="self-end rounded-lg border px-3 py-2 text-sm"
          onClick={() => onChange({ dates: [...(x.dates ?? []), ""] })}
        >
          {t("add_closure_date")}
        </button>
      </>
    );
  else
    inputs = (
      <>
        {field(t("booking_id"), x.booking_id, (v) => onChange({ booking_id: v }), "text", {
          placeholder: "surgery_id",
        })}
        {field(
          t("target_or"),
          x.target?.resource_id ?? "",
          (v) => onChange({ target: { ...x.target, domain: "OR", resource_id: v } }),
          "text",
          { placeholder: "OR ID" },
        )}
        {field(
          t("target_start"),
          String(x.target?.start ?? "").slice(0, 16),
          (v) =>
            onChange({
              target: { ...x.target, domain: "OR", start: v.length === 16 ? v + ":00" : v },
            }),
          "datetime-local",
        )}
      </>
    );
  return (
    <div className="rounded-xl border bg-muted/20 p-3">
      <div className="mb-2 flex items-center gap-2">
        <b className="text-xs">{t("intervention_n", { n: index + 1 })}</b>
        <select
          value={x.type}
          onChange={(e) => onType(e.target.value as InterventionType)}
          className="rounded-lg border bg-card px-2 py-1.5 text-xs"
        >
          {TYPES.map((type) => (
            <option key={type} value={type}>
              {t(`intervention_${type}`)}
            </option>
          ))}
        </select>
        <button
          onClick={onRemove}
          className="ms-auto grid size-8 place-items-center rounded-lg text-bad hover:bg-bad/10"
          aria-label={t("remove_intervention")}
        >
          <Trash2 className="size-4" />
        </button>
      </div>
      <div className="flex flex-wrap gap-2">{inputs}</div>
    </div>
  );
}

function ScenarioCore({ r }: { r: Preview }) {
  const { t, lang } = useApp();
  const core = r.core ?? {};
  return (
    <Panel title={lang === "en" ? "Scenario calculations" : "حسابات السيناريو"} prov="simulation">
      <div className="overflow-x-auto">
        <table className="w-full text-start text-xs">
          <thead>
            <tr className="border-b text-muted-foreground">
              <th className="p-2">{t("department")}</th>
              <th className="p-2">{t("baseline")}</th>
              <th className="p-2">{t("scenario_demand")}</th>
              <th className="p-2" title={t("change_explainer")}>
                {t("delta")} ⓘ
              </th>
              <th className="p-2">{t("shortfall")}</th>
              <th className="p-2">{t("nurse_need")}</th>
              <th className="p-2">{t("nurse_available")}</th>
            </tr>
          </thead>
          <tbody>
            {UNITS.map((u) => {
              const d = core.bed_demand?.[u] ?? {};
              const n = d.nurse_demand;
              const delta = core.before_after_delta?.[u] ?? {};
              return (
                <tr key={u} className="border-b">
                  <th className="p-2">{t("unit_" + u)}</th>
                  <td className="num p-2">{fmt(d.baseline, 1)}</td>
                  <td className="num p-2">{fmt(d.demand, 1)}</td>
                  <td className="num p-2">
                    {fmt(d.demand == null ? null : d.demand - d.baseline, 1)}
                  </td>
                  <td className="num p-2 text-bad">{fmt(d.shortfall, 0)}</td>
                  <td className="num p-2">{fmt(n?.required, 1)}</td>
                  <td className="num p-2">{fmt(n?.available, 0)}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
      <p className="mt-1 text-[11px] text-muted-foreground">{t("change_explainer")}</p>

      {core.er_arrivals && (
        <p className="mt-2 text-xs" dir="auto">
          {t("arrivals_transition", {
            before: fmt(core.er_arrivals.baseline_mean, 1),
            after: fmt(core.er_arrivals.scenario_mean, 1),
          })}{" "}
          · {t("assumption_label")}
          {r.scenario?.interventions?.some((x) => x.type === "er_arrivals_surge") && (
            <>
              <br />
              {t("er_bed_impact_line", { reason: scenarioMessage(core.er_arrivals.bed_impact, t) })}
            </>
          )}
        </p>
      )}
      <div className="mt-2 text-xs text-muted-foreground">
        {[
          ...Object.entries(core.doctor_demand ?? {}),
          ...Object.entries(core.resource_demand ?? {}),
        ].map(([u, d]) => (
          <p key={`${u}-${d.reason_code}`} dir="auto">
            {t(`unit_${u}`)}: {t(`status_${d.status}`)} —{" "}
            {scenarioMessage({ code: d.reason_code, params: d.reason_params }, t)}
          </p>
        ))}
      </div>
      <div className="mt-2 space-y-1 text-xs">
        {UNITS.map((u) => {
          const d = core.bed_demand?.[u] ?? {};
          const unit = t(`unit_${u}`);
          return (
            <div key={u} dir="auto">
              {d.status === "abstain" && (
                <p>
                  {t("scenario_unit_reason_line", {
                    unit,
                    reason: scenarioMessage({ code: d.reason_code, params: d.reason_params }, t),
                  })}
                </p>
              )}
              {d.why_nothing_moved && (
                <p>
                  {t("scenario_unit_why_line", {
                    unit,
                    label: t("why_nothing_moved"),
                    reason: d.transfer_limit?.[lang] ?? scenarioMessage(d.why_nothing_moved, t),
                  })}
                </p>
              )}
              {(d.what_would_help ?? []).map((x, i: number) => (
                <p key={i}>
                  {t("scenario_unit_help_line", {
                    unit,
                    label: t("what_would_help"),
                    reason: scenarioMessage(x, t),
                  })}
                </p>
              ))}
            </div>
          );
        })}
      </div>
    </Panel>
  );
}

function Fact({ l, v }: { l: string; v: string }) {
  return (
    <div className="surface p-3">
      <div className="num text-lg font-bold">{v}</div>
      <div className="truncate text-[11px] text-muted-foreground">{l}</div>
    </div>
  );
}

function BeforeAfter({
  unit,
  b,
  a,
  change,
  bedAssumption,
}: {
  unit: string;
  b: BedState;
  a: BedState;
  change: number;
  bedAssumption?: BedAssumption;
}) {
  const { t } = useApp();
  const max = Math.max(b.beds, a.beds, b.peak_demand_beds ?? 0, a.peak_demand_beds ?? 0, 1);
  const row = (label: string, s: BedState, tone: string) => (
    <div>
      <div className="mb-1 flex justify-between text-xs">
        <span className="text-muted-foreground">{label}</span>
        <span className="num">
          {s.beds} {t("u_beds")}
        </span>
      </div>
      <div className="relative h-3 rounded-full bg-muted">
        <motion.div
          className="absolute inset-y-0 start-0 rounded-full"
          style={{ background: tone }}
          initial={{ width: 0 }}
          animate={{ width: `${(100 * s.beds) / max}%` }}
          transition={{ duration: 0.9 }}
        />
        {s.peak_demand_beds != null && (
          <motion.div
            className="absolute inset-y-[-3px] w-0.5 bg-bad"
            initial={{ insetInlineStart: 0 }}
            animate={{ insetInlineStart: `${(100 * s.peak_demand_beds) / max}%` }}
            transition={{ duration: 0.9 }}
          />
        )}
      </div>
    </div>
  );
  const over = (s: BedState) =>
    s.beds > 0 && (s.peak_utilisation_pct ?? 0) > 100
      ? t("demand_exceeds_capacity", { n: fmt((s.peak_demand_beds ?? 0) / s.beds - 1, 1) })
      : null;
  return (
    <div className="surface space-y-3 p-4">
      <div className="flex items-center justify-between">
        <b>{t("unit_" + unit)}</b>
        {change !== 0 && (
          <Pill tone={change > 0 ? "good" : "warn"}>
            <span className="num">
              {change > 0 ? "+" : ""}
              {change}
            </span>
          </Pill>
        )}
      </div>
      {row(t("before"), b, "var(--observed)")}
      {row(t("after"), a, "var(--agent)")}
      <div className="grid grid-cols-2 gap-2 text-xs">
        <div className="rounded-lg bg-muted/60 p-2">
          <div className="num font-bold">
            {b.peak_utilisation_pct == null ? "—" : fmt(b.peak_utilisation_pct) + "%"} →{" "}
            {a.peak_utilisation_pct == null ? "—" : fmt(a.peak_utilisation_pct) + "%"}
          </div>
          {(over(b) || over(a)) && (
            <div className="space-y-0.5 text-bad">
              {over(b) && (
                <p>
                  {t("before")}: {over(b)}
                </p>
              )}
              {over(a) && (
                <p>
                  {t("after")}: {over(a)}
                </p>
              )}
            </div>
          )}
          <div className="text-muted-foreground">{t("utilisation")}</div>
        </div>
        <div className="rounded-lg bg-muted/60 p-2">
          <div className={cn("num font-bold", a.shortfall_beds ? "text-bad" : "")}>
            {a.shortfall_beds ?? "—"}
          </div>
          <div className="text-muted-foreground">{t("shortfall_beds")}</div>
        </div>
      </div>
      {bedAssumption && (
        <div className="rounded-lg border border-warn/40 bg-warn/5 p-2 text-xs text-warn">
          <b>
            {t("bed_addition_assumption", {
              n: bedAssumption.added_beds,
              shortfall: bedAssumption.shortfall,
            })}
          </b>
          {bedAssumption.template_ratio ? (
            <p>
              {t("nurse_whatif", {
                unit: t(`unit_${unit}`),
                beds: a.beds + bedAssumption.added_beds,
                nurses: bedAssumption.nurses_on_shift ?? "—",
                observed:
                  bedAssumption.hypothetical_beds_per_nurse ??
                  (bedAssumption.nurses_on_shift
                    ? Math.round(
                        (10 * (a.beds + bedAssumption.added_beds)) / bedAssumption.nurses_on_shift,
                      ) / 10
                    : "—"),
                needed: bedAssumption.nurses_needed,
                ratio: bedAssumption.template_ratio,
              })}
            </p>
          ) : (
            <p>{t("nurse_whatif_unavailable")}</p>
          )}
        </div>
      )}
      {a.assumed_relief_beds != null && (
        <div className="text-[11px] text-warn">
          {t("if_assumed", { r: a.assumed_relief_beds, n: a.shortfall_if_assumed_beds ?? "—" })}
        </div>
      )}
    </div>
  );
}
