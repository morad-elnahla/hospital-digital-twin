import { useState } from "react";
import { FileDown } from "lucide-react";
import { toast } from "sonner";
import { useApp, useHdt } from "@/lib/app-state";
import type { Capacity } from "@/types/operations";

export function DailyReport({ shortages }: { shortages: Record<string, number | null> }) {
  const { lang } = useApp();
  const { data } = useHdt<Capacity>("capacity");
  const [busy, setBusy] = useState(false);
  const ar = lang === "ar";
  async function download() {
    if (!data || busy) return;
    setBusy(true);
    try {
      const { PDFDocument } = await import("pdf-lib");
      await document.fonts.ready;
      // Render through the browser for Arabic shaping and mixed-direction numerals.
      const canvas = document.createElement("canvas");
      canvas.width = 1240;
      canvas.height = 1754;
      const ctx = canvas.getContext("2d")!;
      const label = (value: string, y: number, size = 32, color = "#15384a", bold = false) => {
        ctx.font =
          (bold ? "bold " : "") + size + "px " + getComputedStyle(document.body).fontFamily;
        ctx.direction = ar ? "rtl" : "ltr";
        ctx.textAlign = ar ? "right" : "left";
        ctx.fillStyle = color;
        ctx.fillText(value, ar ? 1140 : 100, y, 1040);
      };
      ctx.fillStyle = "white";
      ctx.fillRect(0, 0, 1240, 1754);
      ctx.fillStyle = "#103444";
      ctx.fillRect(0, 0, 1240, 325);
      label(ar ? "التوأم الرقمي للمستشفى" : "Hospital Digital Twin", 95, 32, "#96e3d9");
      label(ar ? "ملخص التشغيل اليومي" : "Daily operations report", 185, 56, "white", true);
      label(data.as_of.slice(0, 16).replace("T", " ") + "  UTC+02", 260, 32, "white");
      const names: Record<string, string> = {
        ER: "الطوارئ",
        ICU: "العناية المركزة",
        WARD: "القسم الداخلي",
      };
      Object.entries(names).forEach(([unit, name], i) => {
        const row = data.units[unit];
        const y = 435 + i * 330;
        label(ar ? name : unit, y, 42, "#006e70", true);
        if (!row) {
          label(ar ? "البيانات غير متاحة" : "Unavailable", y + 75);
          return;
        }
        const rate = row.occupancy_now_pct == null ? "—" : row.occupancy_now_pct + "%";
        label(
          ar
            ? "الإشغال " + rate + " · " + row.occupied_now + " من " + row.beds_total + " سرير"
            : "Occupancy " + rate + " · " + row.occupied_now + " of " + row.beds_total + " beds",
          y + 74,
        );
        label((ar ? "التمريض في الوردية  " : "Nurses on shift  ") + row.nurses_on_shift, y + 134);
        label(
          (ar ? "عجز الأسرّة المتوقع خلال ٧ أيام  " : "Projected bed shortage over 7 days  ") +
            (shortages[unit] ?? (ar ? "غير متاح" : "Unavailable")),
          y + 194,
        );
        ctx.fillStyle = "#d3e6e7";
        ctx.fillRect(100, y + 246, 1040, 2);
      });
      label(
        ar
          ? "المصدر · إشغال الأسرّة والورديات والتوقعات عند وقت المحاكاة"
          : "Source · replay occupancy, shifts and forecasts",
        1490,
        28,
      );
      label(
        ar
          ? "بيانات اصطناعية وتقديرات استكشافية للأغراض التعليمية"
          : "Synthetic data · exploratory estimates for demonstration",
        1560,
        28,
        "#006e70",
      );
      const pdf = await PDFDocument.create();
      const page = pdf.addPage([595, 842]);
      page.drawImage(await pdf.embedPng(canvas.toDataURL()), {
        x: 0,
        y: 0,
        width: 595,
        height: 842,
      });
      const url = URL.createObjectURL(
        new Blob([new Uint8Array(await pdf.save())], { type: "application/pdf" }),
      );
      const link = document.createElement("a");
      link.href = url;
      link.download = "hospital-" + data.as_of.slice(0, 16).replace(":", "-") + ".pdf";
      link.click();
      setTimeout(() => URL.revokeObjectURL(url), 30000);
    } catch {
      toast.error(
        ar ? "تعذّر إنشاء التقرير. حاول مرة أخرى." : "Could not create the report. Please retry.",
      );
    } finally {
      setBusy(false);
    }
  }
  return (
    <button
      disabled={!data || busy}
      onClick={download}
      className="mt-1 inline-flex w-fit items-center gap-2 rounded-xl bg-primary px-4 py-2 text-sm font-semibold text-primary-foreground disabled:opacity-50"
    >
      <FileDown className="size-4" />
      {busy ? "…" : ar ? "تحميل ملخص اليوم PDF" : "Download daily PDF"}
    </button>
  );
}
