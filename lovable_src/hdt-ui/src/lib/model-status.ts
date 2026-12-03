export function modelStatus(state: string | undefined, lang: string) {
  const labels: Record<string, [string, string]> = {
    responding: ["Live inference succeeded", "نجحت الاستجابة الحية"],
    authenticated: ["API authenticated", "تم التحقق من المفتاح"],
    configured: ["Configured · inference untested", "المفتاح مضبوط · الاستجابة غير مختبرة"],
    fallback: ["Local fallback active", "الإجابة المحلية نشطة"],
    unconfigured: ["Model unconfigured", "لم يُضبط النموذج"],
  };
  return (labels[state ?? ""] ?? ["Live inference unavailable", "الاستجابة الحية غير متاحة"])[
    lang === "ar" ? 1 : 0
  ];
}
