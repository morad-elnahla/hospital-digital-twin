import { useState } from "react";
import type { Forecasts } from "@/types/operations";
import { createFileRoute } from "@tanstack/react-router";
import { AlertTriangle } from "lucide-react";
import { useApp, useHdt } from "@/lib/app-state";
import { fmt } from "@/lib/i18n";
import { ErrorBox, PageHead, PageSkeleton, Panel } from "@/components/hdt/kit";
import { ForecastChart } from "@/components/hdt/charts";

export const Route = createFileRoute("/forecasts")({
  head: () => ({
    meta: [
      { title: "Forecasts · Hospital Digital Twin" },
      {
        name: "description",
        content: "Baseline forecasts for ER, ICU, ward and OR checked against what happened.",
      },
      { property: "og:title", content: "Hospital demand forecasts" },
      {
        property: "og:description",
        content: "Operational and nursing forecasts with uncertainty bands and backtests.",
      },
    ],
  }),
  component: Forecasts,
});

const KEY: Record<string, string> = {
  er_arrivals: "fc_er_arrivals",
  er_wait: "fc_er_wait",
  er_occ: "fc_er_occ",
  icu_occ: "fc_icu_occ",
  ward_occ: "fc_ward_occ",
  or_util: "fc_or_util",
};

function Forecasts() {
  const { t, asOf, lang } = useApp();
  const [series, setSeries] = useState("er_arrivals");
  const q = useHdt<Forecasts>("forecasts");
  if (q.error) return <ErrorBox error={q.error} retry={() => q.refetch()} />;
  if (!q.data) return <PageSkeleton />;
  return (
    <div className="space-y-5">
      <PageHead
        title={t("nav_forecast")}
        sub={
          lang === "ar"
            ? "توقعات الطلب والإشغال والعمليات وتغطية التمريض."
            : "Demand, occupancy, operating-room and nurse coverage forecasts."
        }
      />
      <section className="surface p-4">
        <h2 className="font-bold">
          {lang === "ar" ? "ما الذي يستحق المتابعة؟" : "Where to watch"}
        </h2>
        {q.data.series
          .filter((s) => s.key.endsWith("_occ"))
          .map((s) => (
            <p key={s.key}>
              {t(KEY[s.key])} · {lang === "ar" ? "أعلى إشغال متوقع" : "peak projected occupancy"}{" "}
              {s.forecast.length
                ? Math.round(Math.max(...s.forecast.map((v) => v.predicted ?? 0))) + "%"
                : "—"}
            </p>
          ))}
        {q.data.series
          .filter((s) => s.key === "er_wait" && s.backtest?.days)
          .map((s) => (
            <p key={s.key} className="mt-2 text-warn">
              {lang === "ar"
                ? "انتظار مقابلة الطبيب بالطوارئ: الخطأ المطلق كنسبة من إجمالي الانتظار المرصود"
                : "ER wait to be seen: absolute error relative to total observed wait"}{" "}
              {s.backtest?.wape != null ? Math.round(s.backtest.wape * 100) + "%" : "—"} ·{" "}
              {s.backtest?.days}{" "}
              {lang === "ar"
                ? "أيام تقييم فقط. لا يكفي وحده لاتخاذ قرار تشغيلي."
                : "evaluation days. Use additional evidence before making an operational decision."}
            </p>
          ))}
      </section>
      {q.data.historical_capacity && (
        <div className="surface p-3 text-sm">
          <strong>
            {lang === "ar"
              ? "السعة التاريخية / سعة المحاكاة الحالية"
              : "Historical / current Sandbox bed capacity"}
          </strong>
          <p>
            {Object.entries(q.data.historical_capacity)
              .map(([u, n]) => `${t("unit_" + u)} ${n} / ${q.data?.sandbox_capacity?.[u] ?? "—"}`)
              .join(" · ")}
          </p>
        </div>
      )}
      <div className="flex items-start gap-3 rounded-xl border border-warn/30 bg-warn/10 p-3 text-sm">
        <AlertTriangle className="mt-0.5 size-4 shrink-0 text-warn" /> {t("fc_warning")}
      </div>
      <div className="grid gap-4">
        <label>
          {lang === "ar" ? "اختر التوقع" : "Choose a forecast"}{" "}
          <select value={series} onChange={(e) => setSeries(e.target.value)}>
            {q.data.series.map((s) => (
              <option key={s.key} value={s.key}>
                {KEY[s.key]
                  ? t(KEY[s.key])
                  : t("unit_" + s.key.split("_")[0].toUpperCase()) +
                    " · " +
                    (lang === "ar" ? "التمريض" : "Nursing")}
              </option>
            ))}
          </select>
        </label>
        {q.data.series
          .filter((s) => s.key === series)
          .map((s, i: number) => {
            const rows = [
              ...s.history.dates.map((date: string, j: number) => ({
                date,
                observed: s.history.values[j],
              })),
              ...s.forecast.map((f) => ({
                date: f.date,
                predicted: f.predicted,
                lower: f.lower,
                upper: f.upper,
                actual: f.actual,
              })),
            ];
            return (
              <Panel
                key={s.key}
                delay={i * 0.05}
                title={
                  KEY[s.key]
                    ? t(KEY[s.key])
                    : s.key.endsWith("_nurses")
                      ? t("unit_" + s.key.split("_")[0].toUpperCase()) +
                        " · " +
                        (lang === "ar" ? "التمريض المطلوب لكل وردية" : "Nurses required per shift")
                      : s.title
                }
                sub={
                  s.unit === "nurses"
                    ? lang === "ar"
                      ? "ممرضون لكل وردية"
                      : "Nurses per shift"
                    : t("u_" + s.unit)
                }
                prov="forecast"
                source={s.table}
              >
                <ForecastChart
                  data={rows}
                  unit={
                    s.unit === "nurses"
                      ? lang === "ar"
                        ? "ممرضون لكل وردية"
                        : "Nurses per shift"
                      : t("u_" + s.unit)
                  }
                  marker={asOf.slice(0, 10)}
                />
                <details>
                  <summary>
                    {lang === "ar" ? "عرض تفاصيل التقييم" : "View evaluation details"}
                  </summary>
                  <p className="mt-2 text-xs text-muted-foreground">
                    {s.backtest?.days
                      ? t("backtest_line", {
                          w: fmt(s.backtest.wape, 2),
                          m: fmt(s.backtest.mape, 2),
                          n: s.backtest.days,
                        })
                      : t("backtest_days", { n: 0 })}
                  </p>
                </details>
              </Panel>
            );
          })}
      </div>
    </div>
  );
}
