import type { Decision, DecisionItemData, Sandbox } from "@/types/scenario";
import { selectSavedDecision } from "@/lib/assistant-context";
import { formatScenarioAction } from "@/lib/scenario-ui";
import { ScenarioResult } from "@/components/hdt/scenario-result";
import { createFileRoute } from "@tanstack/react-router";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Check, RotateCcw, X } from "lucide-react";
import { toast } from "sonner";
import { api } from "@/lib/api";
import { useApp, useHdt } from "@/lib/app-state";
import {
  canActOnDecision,
  decidePayload,
  noActionDisplay,
  statusLabelKey,
  statusTone,
} from "@/lib/decision-ui";
import { fmtWhen } from "@/lib/i18n";
import { cn } from "@/lib/utils";
import { Empty, ErrorBox, PageHead, PageSkeleton, Panel, Pill } from "@/components/hdt/kit";
import { DecisionView } from "@/components/hdt/decision-view";

export const Route = createFileRoute("/decisions")({
  head: () => ({
    meta: [
      { title: "Decisions · Hospital Digital Twin" },
      {
        name: "description",
        content: "Review, approve, reject and roll back agent decisions in the sandbox.",
      },
      { property: "og:title", content: "Human-reviewed decisions" },
      {
        property: "og:description",
        content: "Every agent decision with approval, sandbox state and audit trail.",
      },
    ],
  }),
  component: Decisions,
});

/** Precise NO_ACTION cause in the list, from the item's `no_action_code` + confirmed `unmet`. */
function NoActionLine({ x }: { x: DecisionItemData }) {
  const { t } = useApp();
  if (x.status === "ESCALATE") {
    const residual = Object.entries(x.scenario_core?.bed_demand ?? {}).filter(
      ([, row]) => Number(row?.residual_shortfall_beds) > 0,
    );
    return (
      <div className="mt-1 text-[11px] leading-snug text-bad" data-testid="list-escalation">
        {t("st_ESCALATE")}
        {residual.map(([unit, row]) => (
          <span key={unit} className="num">
            {" "}
            · {t("unit_" + unit)}: {row.residual_shortfall_beds} {t("shortfall_beds")}
          </span>
        ))}
      </div>
    );
  }
  const disp = noActionDisplay(x);
  if (!disp)
    return x.note ? (
      <div className="mt-1 text-[11px] leading-snug text-muted-foreground">{x.note}</div>
    ) : null;
  return (
    <div
      className="mt-1 text-[11px] leading-snug text-muted-foreground"
      data-testid={`list-no-action-${disp.kind}`}
    >
      {t(disp.labelKey)}
      {disp.unmet > 0 && (
        <span className="num font-semibold text-bad">
          {" "}
          · {t("unmet_short")}: {disp.unmet}
        </span>
      )}
    </div>
  );
}

function DecisionItem({
  x,
  open,
  onOpen,
}: {
  x: DecisionItemData;
  open: boolean;
  onOpen: () => void;
}) {
  const { t, lang } = useApp();
  return (
    <li>
      <button
        onClick={onOpen}
        className={cn(
          "w-full rounded-xl border p-3 text-start hover:bg-muted",
          open && "border-primary bg-primary-soft",
        )}
      >
        <div className="flex items-center justify-between gap-2">
          <b className="num truncate text-xs" dir="ltr">
            {x.id}
          </b>
          <Pill tone={statusTone(x.status)}>{t(statusLabelKey(x))}</Pill>
        </div>
        <div className="mt-1 text-xs text-muted-foreground">
          {x.scenario?.unit} ×{x.scenario?.demand_multiplier} · {fmtWhen(lang, x.as_of)} ·{" "}
          {t("counts", { a: x.accepted ?? 0, r: x.rejected ?? 0 })}
        </div>
        {x.status === "NO_ACTION" && <NoActionLine x={x} />}
        {x.stale && <div className="mt-1 text-[11px] text-warn">{x.stale_reason}</div>}
      </button>
    </li>
  );
}

function Decisions() {
  const { t, lang, can, mode, user } = useApp();
  const qc = useQueryClient();
  const list = useHdt<DecisionItemData[]>("decisions", { scoped: false });
  const sb = useHdt<Sandbox>("sandbox", { scoped: false });
  const [open, setOpen] = useState<string | null>(() =>
    typeof window === "undefined" ? null : sessionStorage.getItem("selectedDecision"),
  );
  const detail = useQuery({
    queryKey: ["decision", open, lang],
    queryFn: () =>
      api<Decision>("/api/decisions/" + open + (mode === "live" ? "?lang=" + lang : "")),
    enabled: !!open,
  });
  const selectDecision = (id: string) => {
    selectSavedDecision(id);
    setAckId(null);
    setOpen(id);
  };
  const [ackId, setAckId] = useState<string | null>(null);
  const review = detail.data?.scenario_core?.transfer_review;
  const qty = review?.selected_beds ?? review?.review_quantity;
  const override = !!review && (review.recommended_beds == null || review.recommended_beds !== qty);
  const [note, setNote] = useState("");
  const refresh = () => qc.invalidateQueries({ queryKey: ["hdt"] }).then(() => detail.refetch());
  const act = useMutation({
    mutationFn: ({
      kind,
    }: {
      kind: "approve" | "reject" | "rollback" | "acknowledge-escalation";
    }) =>
      kind === "rollback"
        ? api<Decision>("/api/rollback", {
            note,
            decision_id: sb.data?.applied.at(-1)?.decision_id,
          })
        : api<Decision>(
            `/api/decisions/${open}/${kind}`,
            kind === "acknowledge-escalation"
              ? { note }
              : {
                  ...decidePayload(kind, note),
                  override_acknowledgment:
                    kind === "approve" && override
                      ? { decision_id: open, beds: qty, acknowledged: ackId === open }
                      : undefined,
                },
          ),
    onSuccess: (d, { kind }) => {
      toast.success(
        kind === "rollback"
          ? t("rolled_back")
          : kind === "approve"
            ? t("applied_ok")
            : kind === "acknowledge-escalation"
              ? t("st_ESCALATE")
              : t("rejected_ok"),
      );
      if (d?.status) toast.info(t("st_" + d.status));
      setAckId(null);
      setNote("");
      refresh();
    },
    onError: (e) => toast.error(e.message),
  });
  if (list.error) return <ErrorBox error={list.error} />;
  if (!list.data) return <PageSkeleton />;
  const d = detail.data;
  const pending = list.data.filter((x) => x.status === "PENDING");
  const history = list.data.filter((x) => x.status !== "PENDING");
  const escalationGroups = new Map<string, typeof history>();
  for (const record of history.filter((record) => record.status === "ESCALATE")) {
    const key = JSON.stringify([
      record.as_of,
      record.scenario.unit,
      record.scenario.demand_multiplier,
      record.unmet,
    ]);
    escalationGroups.set(key, [...(escalationGroups.get(key) ?? []), record]);
  }
  const actionable = canActOnDecision(d, user?.permissions);
  return (
    <div className="space-y-5">
      <PageHead title={t("nav_decisions")} sub={t("decisions_sub")} />
      {history.length > 0 && (
        <details className="surface p-4" open>
          <summary className="cursor-pointer font-semibold">
            {lang === "ar" ? "سجل القرارات السابقة" : "Decision history"} · {history.length}
          </summary>
          <div className="mt-3 max-h-60 overflow-auto">
            <table className="w-full text-start text-sm">
              <thead className="sticky top-0 bg-muted text-xs">
                <tr>
                  {(lang === "ar"
                    ? [
                        "القرار",
                        "وقت المحاكاة",
                        "السيناريو",
                        "صاحب الموافقة",
                        "النتيجة في بيئة المحاكاة",
                      ]
                    : ["Decision", "Replay time", "Scenario", "Approved by", "Sandbox outcome"]
                  ).map((label) => (
                    <th key={label} className="p-2 text-start">
                      {label}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {history.map((x) => {
                  const approved = x.status === "APPLIED" || x.status === "ROLLED_BACK";
                  const review = x.scenario_core?.transfer_review;
                  const beds = review?.selected_beds ?? review?.review_quantity;
                  return (
                    <tr key={x.id} className={cn("border-b", open === x.id && "bg-primary-soft")}>
                      <td className="p-2">
                        <button
                          className="font-semibold text-primary underline"
                          dir="ltr"
                          onClick={() => {
                            selectDecision(x.id);
                            document.getElementById("decision-detail")?.scrollIntoView();
                          }}
                        >
                          {x.id}
                        </button>
                      </td>
                      <td className="p-2">{fmtWhen(lang, x.as_of)}</td>
                      <td className="p-2" dir="ltr">
                        {x.scenario.unit} ×{x.scenario.demand_multiplier}
                      </td>
                      <td className="p-2">
                        {approved
                          ? x.approved_by || (lang === "ar" ? "غير مسجّل" : "Unrecorded")
                          : "—"}
                      </td>
                      <td className="p-2">
                        <Pill tone={statusTone(x.status)}>{t(statusLabelKey(x))}</Pill>
                        {approved && beds && review?.donor && review.receiver ? (
                          <bdi className="ms-2" dir="ltr">
                            {review.donor} → {review.receiver} · {beds}
                          </bdi>
                        ) : null}
                        {x.escalation_note && <div>{x.escalation_note}</div>}
                      </td>
                    </tr>
                  );
                })}
              </tbody>
            </table>
          </div>
        </details>
      )}
      <div className="grid gap-4 xl:grid-cols-3">
        <div className="space-y-4">
          <Panel title={t("pending_review")} prov="agent">
            {list.data.length === 0 ? (
              <Empty>{t("no_decisions")}</Empty>
            ) : pending.length === 0 ? (
              <Empty>{t("pending_empty")}</Empty>
            ) : (
              <ul className="space-y-1.5">
                {pending.map((x) => (
                  <DecisionItem
                    key={x.id}
                    x={x}
                    open={open === x.id}
                    onOpen={() => selectDecision(x.id)}
                  />
                ))}
              </ul>
            )}
          </Panel>
          {history.length > 0 && (
            <Panel title={t("history")} prov="agent">
              <ul className="space-y-1.5">
                {history
                  .filter((x) => x.status !== "ESCALATE")
                  .map((x) => (
                    <DecisionItem
                      key={x.id}
                      x={x}
                      open={open === x.id}
                      onOpen={() => selectDecision(x.id)}
                    />
                  ))}
              </ul>
              {Array.from(escalationGroups.entries()).map(([key, records]) => (
                <details key={key}>
                  <summary>
                    {t("st_ESCALATE")} · {records[0].scenario.unit} ({records.length})
                  </summary>
                  <ul>
                    {records.map((x) => (
                      <DecisionItem
                        key={x.id}
                        x={x}
                        open={open === x.id}
                        onOpen={() => selectDecision(x.id)}
                      />
                    ))}
                  </ul>
                </details>
              ))}
            </Panel>
          )}
        </div>
        <Panel
          className="xl:col-span-2"
          title={t("sandbox")}
          sub={t("sandbox_sub")}
          prov="simulation"
          right={
            <button
              disabled={!can("decide") || !sb.data?.applied?.length}
              onClick={() => act.mutate({ kind: "rollback" })}
              className="inline-flex items-center gap-1.5 rounded-lg border border-bad/30 px-3 py-1.5 text-xs font-semibold text-bad hover:bg-bad/5 disabled:opacity-40"
            >
              <RotateCcw className="size-3.5" /> {t("rollback_last")}
            </button>
          }
        >
          {sb.data?.capacities && (
            <div className="mb-3">
              <b>{lang === "en" ? "Current Sandbox capacity" : "السعة الحالية في بيئة المحاكاة"}</b>
              <ul className="flex flex-wrap gap-3">
                {Object.entries(sb.data.capacities).map(([u, n]) => (
                  <li key={u}>
                    {t("unit_" + u)} · {n}
                  </li>
                ))}
              </ul>
            </div>
          )}
          {sb.data?.applied?.length ? (
            <ul className="space-y-1 text-sm">
              {sb.data.applied.map((a, i: number) => (
                <li key={i} className="num rounded-lg bg-muted/60 px-3 py-1.5 text-xs">
                  <ScenarioResult
                    applied
                    seed={a.seed}
                    review={a.transfer_review}
                    flow={a.er_flow}
                    rows={a.bed_demand}
                    unit={a.unit}
                  />
                  {a.actions.map((action, index: number) => (
                    <div key={index}>{formatScenarioAction(action, lang, t)}</div>
                  ))}
                </li>
              ))}
            </ul>
          ) : (
            <Empty>{t("sandbox_empty")}</Empty>
          )}
        </Panel>
      </div>
      <div id="decision-detail" className="scroll-mt-32" />
      {open && detail.isLoading && <PageSkeleton />}
      {d && (
        <div className="space-y-4">
          {d.status === "ROLLED_BACK" && (
            <p>{lang === "ar" ? "نتيجة تاريخية قبل التراجع" : "Historical proposal before undo"}</p>
          )}
          {d.status !== "APPLIED" && (
            <ScenarioResult
              seed={d.scenario.seed}
              review={d.scenario_core?.transfer_review}
              flow={d.scenario_core?.er_flow}
              decisionStatus={d.status}
              rows={d.scenario_core?.bed_demand}
              unit={d.scenario.unit}
            />
          )}
          {d.status === "PENDING" && (
            <div className="surface space-y-3 p-4">
              <p className="text-xs leading-relaxed text-muted-foreground">{t("approve_note")}</p>
              {d.scenario_core?.transfer_review && (
                <p className="text-sm font-semibold text-warn">
                  {d.scenario_core.transfer_review.summary[lang]}
                </p>
              )}
              {override && (
                <label className="flex items-start gap-2 rounded-lg border p-3">
                  <input
                    type="checkbox"
                    checked={ackId === d.id}
                    onChange={(e) => setAckId(e.target.checked ? d.id : null)}
                  />
                  <span>
                    {lang === "ar"
                      ? "أقرّ بمخاطر التجاوز اليدوي داخل بيئة المحاكاة"
                      : "I acknowledge the risks of this manual Sandbox override"}{" "}
                    · {qty} {t("beds")} ·{" "}
                    {review?.donor && review.receiver
                      ? t("unit_" + review.donor) + " → " + t("unit_" + review.receiver)
                      : review?.selected_actions
                          ?.map(
                            (a) =>
                              t("unit_" + a.pool.split(":")[0]) +
                              " " +
                              (a.delta > 0 ? "+" : "") +
                              a.delta,
                          )
                          .join(" · ")}
                  </span>
                </label>
              )}
              {d.stale && (
                <p className="text-xs font-semibold text-warn">
                  {t("stale_msg")} {d.stale_reason}
                </p>
              )}
              <div className="flex flex-wrap items-center gap-3">
                <input
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={t("note_ph")}
                  className="min-w-48 flex-1 rounded-lg border bg-card px-3 py-2 text-sm"
                />
                <button
                  disabled={!actionable || d.stale || act.isPending || (override && ackId !== d.id)}
                  title={!can("decide") ? t("no_permission") : undefined}
                  onClick={() => act.mutate({ kind: "approve" })}
                  className="bg-brand inline-flex items-center gap-1.5 rounded-lg px-4 py-2 text-sm font-bold text-primary-foreground disabled:opacity-50"
                >
                  <Check className="size-4" /> {t("approve")}
                </button>
                <button
                  disabled={!actionable}
                  title={!can("decide") ? t("no_permission") : undefined}
                  onClick={() => act.mutate({ kind: "reject" })}
                  className="inline-flex items-center gap-1.5 rounded-lg border px-4 py-2 text-sm font-semibold hover:bg-muted disabled:opacity-50"
                >
                  <X className="size-4" /> {t("reject")}
                </button>
              </div>
            </div>
          )}
          {d.status === "ESCALATE" && (
            <div className="surface space-y-3 p-4">
              <p className="text-xs leading-relaxed text-muted-foreground">
                {t("escalation_cannot_apply")}
              </p>
              <div className="flex flex-wrap items-center gap-3">
                <input
                  value={note}
                  onChange={(e) => setNote(e.target.value)}
                  placeholder={t("escalation_note_label")}
                  className="min-w-48 flex-1 rounded-lg border bg-card px-3 py-2 text-sm"
                />
                <button
                  disabled={!can("decide") || !note.trim()}
                  title={!can("decide") ? t("no_permission") : undefined}
                  onClick={() => act.mutate({ kind: "acknowledge-escalation" })}
                  className="rounded-lg border px-4 py-2 text-sm font-semibold disabled:opacity-50"
                >
                  {t("acknowledge_escalation")}
                </button>
              </div>
            </div>
          )}
          <details>
            <summary>{lang === "en" ? "View details" : "عرض التفاصيل"}</summary>
            <DecisionView d={d} />
          </details>
        </div>
      )}
    </div>
  );
}
