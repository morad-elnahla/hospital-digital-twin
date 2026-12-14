import type { ErFlow, TransferReview } from "@/types/scenario";
import { useApp } from "@/lib/app-state";

type BedResult = {
  beds: number;
  occupied_now?: number;
  model?: string;
  transfer_limit?: { en: string; ar: string };
  demand: number;
  shortfall: number;
  capacity_after: number;
  residual_shortfall_beds: number;
};
export function ScenarioResult({
  rows,
  unit,
  selected,
  onSelect,
  seed,
  applied = false,
  decisionStatus,
  review,
  flow,
}: {
  rows?: Record<string, BedResult>;
  unit: string;
  selected?: number;
  onSelect?: (beds: number) => void;
  seed?: number;
  applied?: boolean;
  decisionStatus?: string;
  review?: TransferReview | null;
  flow?: ErFlow | null;
}) {
  const { lang, t } = useApp();
  const row = rows?.[unit];
  if (!row) return null;
  if (row.demand == null)
    return (
      <section className="surface p-5" aria-live="polite">
        {t("unit_" + unit)} · {t("scenario_no_weekday_mean_baseline")}
      </section>
    );
  const quantity = selected ?? review?.selected_beds ?? review?.review_quantity;
  const option = review?.options.find((o) => o.beds === quantity);
  const ar = lang === "ar";
  if (review && option && review.receiver && review.donor) {
    const receiver = option.units[review.receiver];
    const donor = t("unit_" + review.donor),
      destination = t("unit_" + review.receiver);
    const remaining = receiver.shortage_after;
    return (
      <section className="surface overflow-hidden" aria-live="polite">
        <div className="border-b bg-primary-soft p-5">
          <p className="text-sm font-semibold text-primary">
            {applied
              ? ar
                ? "تم التطبيق في بيئة المحاكاة"
                : "Applied in Sandbox"
              : decisionStatus
                ? t("st_" + decisionStatus)
                : ar
                  ? "تقييم نقل السعة"
                  : "Capacity transfer review"}
          </p>
          <h2 className="mt-1 text-xl font-bold">
            {destination} · {ar ? "العجز قبل النقل" : "Shortage before transfer"}{" "}
            {receiver.shortage_before}
          </h2>
          <p>
            {ar ? "مسار تحويل السعة" : "Capacity transfer route"} · {donor} → {destination}
          </p>
        </div>
        <div className="space-y-4 p-5">
          {onSelect && (
            <fieldset>
              <legend className="mb-2 font-semibold">
                {ar ? "قارن عدد الأسرّة المنقولة" : "Compare beds transferred"}
              </legend>
              <div className="flex flex-wrap gap-2">
                {review.options.map((o) => (
                  <button
                    type="button"
                    key={o.beds}
                    aria-pressed={quantity === o.beds}
                    onClick={() => onSelect(o.beds)}
                    className={
                      quantity === o.beds
                        ? "bg-brand rounded-lg px-4 py-2 font-bold text-primary-foreground"
                        : "rounded-lg border px-4 py-2"
                    }
                  >
                    {o.beds}
                  </button>
                ))}
              </div>
            </fieldset>
          )}
          <b>
            {ar ? "الخيار المحدد" : "Selected transfer"} · {quantity}{" "}
            {quantity === 1 ? (ar ? "سرير" : "bed") : ar ? "أسرّة" : "beds"}
          </b>
          <div className="grid gap-3 sm:grid-cols-2">
            {Object.entries(option.units).map(([u, v]) => {
              const delta = u === review.donor ? -option.beds : option.beds;
              return (
                <div className="rounded-xl border bg-card p-4" key={u}>
                  <strong>{t("unit_" + u)}</strong>
                  <p className="text-xs text-muted-foreground">
                    {ar ? "متوسط انتظار السرير · دقيقة" : "Mean wait for a bed · minutes"}
                  </p>
                  <bdi
                    className={
                      "block text-2xl font-bold " +
                      (!v.wait?.delta ? "" : v.wait.delta > 0 ? "text-bad" : "text-good")
                    }
                  >
                    {v.wait ? Math.round(v.wait.before) + " → " + Math.round(v.wait.after) : "—"}
                  </bdi>
                  <p className="text-xs">
                    {ar ? "السعة" : "Capacity"} ·{" "}
                    <bdi>
                      {rows?.[u].beds} → {(rows?.[u].beds ?? 0) + delta}
                    </bdi>
                  </p>
                </div>
              );
            })}
          </div>
          <p className="font-bold">
            {ar ? "العجز المتوقع المتبقي" : "Remaining projected shortage"} · {remaining ?? "—"}
          </p>
          {option.worsening.length > 0 && (
            <p className="rounded-xl border border-warn/40 bg-warn/10 p-3 font-semibold">
              {ar ? "يزداد الانتظار أو الطابور في " : "Longer wait or queue in "}
              {option.worsening.map((u) => t("unit_" + u)).join(", ")}.
            </p>
          )}
          <p>
            {review.recommended_beds == null
              ? applied
                ? ar
                  ? "اختار المدير النقل كتجاوز يدوي بعد الإقرار بالمخاطر."
                  : "The manager applied a manual override after acknowledging the risk."
                : ar
                  ? "لم يوصِ الوكلاء بالنقل. لا توجد سياسة معتمدة للمفاضلة بين أثره على القسمين."
                  : "Agents withheld a recommendation. No approved hospital-wide policy ranks these outcomes."
              : review.summary[lang]}
          </p>
          <p className="text-xs text-muted-foreground">
            {ar
              ? "تقديرات تشغيلية استكشافية. لم يُتحقق من الأثر سريريًا."
              : "Exploratory operational estimates. Clinical effects are unvalidated."}
          </p>
          <details>
            <summary>{ar ? "عرض التفاصيل" : "View details"}</summary>
            <div className="space-y-2 pt-3 text-sm">
              <p>{review.summary[lang]}</p>
              <p>{row.transfer_limit?.[lang]}</p>
              <p>
                {ar ? "تكرارات مزدوجة / بذرة المحاكاة" : "Paired replays / seed"} ·{" "}
                {flow?.replicates ?? "—"} / {seed ?? "—"}
              </p>
              {Object.entries(option.units).map(([u, v]) => (
                <div key={u}>
                  <strong>{t("unit_" + u)}</strong>
                  {v.capacity_before != null && v.capacity_after != null && (
                    <p>
                      {ar ? "سعة القسم الافتراضية" : "Virtual unit capacity"} ·{" "}
                      <bdi>
                        {v.capacity_before} → {v.capacity_after}
                      </bdi>
                    </p>
                  )}
                  {(["wait", "queue"] as const).map((k) => (
                    <p key={k}>
                      {k === "wait"
                        ? ar
                          ? "انتظار السرير بالدقائق"
                          : "Bed wait, min"
                        : ar
                          ? "ذروة الطابور"
                          : "Peak queue"}{" "}
                      ·{" "}
                      <bdi>
                        {v[k]
                          ? `${v[k].before} → ${v[k].after} (Δ P10–P90 ${v[k].p10} … ${v[k].p90})`
                          : "—"}
                      </bdi>
                    </p>
                  ))}
                  {Object.entries({
                    p90_wait_min: ar
                      ? "المئين ٩٠ للانتظار بالدقائق"
                      : "90th percentile bed wait, min",
                    utilization_pct: ar ? "استخدام الأسرة ٪" : "Bed utilization, %",
                    departures: ar ? "حالات مغادرة السرير" : "Bed departures",
                    mean_occupied: ar ? "متوسط الأسرة المشغولة" : "Mean occupied beds",
                  }).map(([key, label]) => {
                    const metric = v.metrics?.[key];
                    return (
                      metric && (
                        <p key={key}>
                          {label} ·{" "}
                          <bdi>
                            {metric.before} → {metric.after}
                          </bdi>
                        </p>
                      )
                    );
                  })}
                </div>
              ))}
              <p>
                {ar ? "الطلب المتوقع عند الذروة" : "Projected peak demand"} · {row.demand}
              </p>
              {flow && (
                <>
                  <p>{ar ? "أيام التحقق من خط الأساس" : "Baseline validation days"}</p>
                  {[
                    ["ER", flow],
                    ["WARD", flow.ward_standard],
                  ].map(
                    ([u, h]) =>
                      typeof h === "object" &&
                      h && (
                        <p key={String(u)}>
                          {String(u)} ·{" "}
                          {h.holdouts
                            .map(
                              (d) =>
                                d.day +
                                " (" +
                                d.observed.wait_min.toFixed(1) +
                                " / " +
                                d.predicted.wait_min.toFixed(1) +
                                ")",
                            )
                            .join(", ")}{" "}
                          · {ar ? "مرصود / متوقع بالدقائق" : "observed / predicted minutes"}
                        </p>
                      ),
                  )}
                </>
              )}
            </div>
          </details>
        </div>
      </section>
    );
  }
  const moved = Object.entries(rows ?? {}).filter(
    ([, r]) => r.capacity_after != null && r.capacity_after !== r.beds,
  );
  return (
    <section className="surface space-y-2 p-4 text-sm" aria-live="polite">
      <strong>
        {applied
          ? lang === "en"
            ? "Applied in Sandbox"
            : "تم التطبيق في بيئة المحاكاة"
          : t("unit_" + unit)}
      </strong>
      <p>
        {lang === "en" ? "Projected demand" : "الطلب المتوقع"} · {row.demand} / {row.beds}{" "}
        {lang === "en" ? "beds" : "سريرًا"}
      </p>
      {row.occupied_now != null && (
        <p>
          {lang === "en" ? "Observed occupied beds" : "الأسرة المشغولة المرصودة"} ·{" "}
          {row.occupied_now}
        </p>
      )}
      {row.model === "weekday_mean_assumption" && <p>{t("assumption_label")}</p>}
      {row.shortfall > 0 && (
        <p>
          {lang === "en" ? "Initial projected shortage" : "العجز المتوقع الأولي"} · {row.shortfall}
        </p>
      )}
      {review && (
        <aside className="space-y-2 rounded-lg border p-3">
          <strong>{lang === "ar" ? "تقييم الأثر على المستشفى" : "Hospital impact review"}</strong>
          <p className="font-semibold text-warn">{review.summary[lang]}</p>
          {review.options.length > 0 && (
            <>
              <p>
                {lang === "ar"
                  ? "قبل النقل ← بعده. النطاق بين المئينين ١٠ و٩٠ للتغير في ٢٤ محاكاة مزدوجة. العجز محسوب عند ذروة الطلب المتوقع."
                  : "Before → after. Ranges show the 10th–90th percentiles of paired changes. Shortages use peak forecast demand."}
              </p>
              {review.options.map((o) => (
                <div key={o.beds} className="rounded border p-2">
                  <b>
                    {lang === "ar" ? "عدد الأسرّة المنقولة" : "Beds transferred"} · {o.beds} (
                    {t("unit_" + review.donor)} → {t("unit_" + review.receiver)})
                  </b>
                  {o.worsening.length > 0 && (
                    <p className="text-warn">
                      {lang === "ar"
                        ? "زيادة متوقعة في الانتظار أو الطابور"
                        : "Projected longer wait or queue"}{" "}
                      · {o.worsening.map((u) => t("unit_" + u)).join(", ")}
                    </p>
                  )}
                  {Object.entries(o.units).map(([u, v]) => (
                    <div key={u} className="mt-1">
                      <strong>{t("unit_" + u)}</strong>
                      {v.capacity_before != null && v.capacity_after != null && (
                        <p>
                          {lang === "ar" ? "سعة القسم الافتراضية" : "Virtual unit capacity"} ·{" "}
                          <bdi>
                            {v.capacity_before} → {v.capacity_after}
                          </bdi>
                        </p>
                      )}
                      {(["wait", "queue"] as const).map((k) => (
                        <p key={k}>
                          {k === "wait"
                            ? lang === "ar"
                              ? "متوسط انتظار السرير بالدقائق"
                              : "Mean bed wait (min)"
                            : lang === "ar"
                              ? "ذروة طابور الأسرّة"
                              : "Peak bed queue"}{" "}
                          ·{" "}
                          <bdi>
                            {v[k]
                              ? `${v[k].before.toFixed(1)} → ${v[k].after.toFixed(1)} (Δ ${v[k].p10.toFixed(1)} … ${v[k].p90.toFixed(1)})`
                              : "—"}
                          </bdi>
                        </p>
                      ))}
                      <p>
                        {lang === "ar" ? "عجز الأسرّة" : "Bed shortage"} ·{" "}
                        <bdi>
                          {v.shortage_before ?? "—"} → {v.shortage_after ?? "—"}
                        </bdi>
                      </p>
                    </div>
                  ))}
                </div>
              ))}
              <p>
                {lang === "ar"
                  ? "الأرقام التالية تخص خيار السعة المعروض للمراجعة اليدوية."
                  : "The capacity figures below describe the option submitted for manager review."}
              </p>
            </>
          )}
        </aside>
      )}
      {row.transfer_limit && <p>{row.transfer_limit[lang]}</p>}
      {moved.map(([u, r]) => (
        <p key={u}>
          {t("unit_" + u)} · {lang === "en" ? "Simulated capacity" : "السعة في المحاكاة"}{" "}
          <bdi>
            {r.beds} → {r.capacity_after} ({r.capacity_after > r.beds ? "+" : ""}
            {r.capacity_after - r.beds})
          </bdi>
        </p>
      ))}
      <p>
        {row.shortfall
          ? (lang === "en" ? "Remaining projected shortage" : "العجز المتوقع المتبقي") +
            " · " +
            row.residual_shortfall_beds
          : lang === "en"
            ? "No bed shortage projected in this unit."
            : "لا يُتوقع عجز في أسرة هذا القسم."}
      </p>
      {flow && (
        <div className="space-y-1 border-t pt-2">
          <strong>
            {lang === "ar" ? "أثر القرار على انتظار سرير الطوارئ" : "Effect on time to an ER bed"}
          </strong>
          <p>
            <bdi>
              {flow.metrics.wait_min.before.toFixed(1)} → {flow.metrics.wait_min.after.toFixed(1)}
            </bdi>{" "}
            {lang === "ar"
              ? "دقيقة في المتوسط للزيارة التي تستخدم سرير طوارئ"
              : "minutes on average for visits using an ER bed"}
          </p>
          {flow.ward_standard && (
            <p>
              {lang === "ar"
                ? "انتظار سرير داخلي عادي، بالدقائق"
                : "Time to a standard ward bed, minutes"}{" "}
              ·{" "}
              <bdi>
                {flow.ward_standard.metrics.wait_min.before.toFixed(1)} →{" "}
                {flow.ward_standard.metrics.wait_min.after.toFixed(1)}
              </bdi>
            </p>
          )}
          <details>
            <summary>
              {lang === "ar" ? "تفاصيل المحاكاة والتحقق" : "Simulation and validation details"}
            </summary>
            <p>
              {lang === "ar"
                ? "نطاق التغير بين المئينين 10 و90، بالدقائق"
                : "10th–90th percentile of paired changes, minutes"}{" "}
              ·{" "}
              <bdi>
                {flow.metrics.wait_min.p10} … {flow.metrics.wait_min.p90}
              </bdi>
            </p>
            <p>
              {lang === "ar"
                ? "محاكاة استكشافية بافتراض تجهيز الأسرة وتوافر الطاقم. لم يُتحقق من الأثر السببي للنقل أو أثره المالي."
                : "Exploratory replay assumes equipped and staffed beds. The causal transfer effect and financial impact are unvalidated."}
            </p>
            {flow.ward_standard && (
              <p>
                {lang === "ar"
                  ? "يفترض السيناريو تجهيز السعة المضافة كأسرّة عادية. تبقى سعة العزل ثابتة. لا توجد بيانات لربط سرير طوارئ فعلي بغرفة داخلية."
                  : "Added ward capacity is assumed equipped for standard beds. Isolation capacity is fixed. A physical conversion is not verified."}
              </p>
            )}
            {[
              { unit: t("unit_ER"), result: flow },
              ...(flow.ward_standard ? [{ unit: t("unit_WARD"), result: flow.ward_standard }] : []),
            ].map(({ unit, result }) => (
              <div key={unit} className="mt-2">
                <strong>{unit}</strong>
                {[
                  [
                    "p90_wait_min",
                    lang === "ar"
                      ? "المئين 90 لزمن انتظار السرير، دقائق"
                      : "90th percentile bed wait, min",
                  ],
                  ["peak_bed_queue", lang === "ar" ? "ذروة عدد المنتظرين لسرير" : "Peak bed queue"],
                  ["utilization_pct", lang === "ar" ? "استخدام الأسرّة ٪" : "Bed utilization, %"],
                  ["departures", lang === "ar" ? "حالات مغادرة السرير" : "Bed departures"],
                ].map(
                  ([key, label]) =>
                    result.metrics[key] && (
                      <p key={key}>
                        {label} ·{" "}
                        <bdi>
                          {result.metrics[key].before.toFixed(1)} →{" "}
                          {result.metrics[key].after.toFixed(1)}
                        </bdi>
                      </p>
                    ),
                )}
                {result.holdouts.map((h) => (
                  <p key={h.day}>
                    <bdi>{h.day}</bdi> ·{" "}
                    {lang === "ar"
                      ? "انتظار مرصود / متوقع بالدقائق"
                      : "Observed / predicted bed wait, minutes"}{" "}
                    ·{" "}
                    <bdi>
                      {h.observed.wait_min.toFixed(1)} / {h.predicted.wait_min.toFixed(1)}
                    </bdi>
                  </p>
                ))}
              </div>
            ))}
          </details>
        </div>
      )}
    </section>
  );
}
