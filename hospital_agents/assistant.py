"""AI Assistant: answers questions about the hospital from the backend's own data.

How it stays trustworthy
  1. Understanding and numbers are deterministic. The question is routed to an intent (English or Arabic keywords),
     and the backend gathers *evidence*: numbered, localized sentences computed from the CSV data, the forecast
     module, the agents' baseline run, stored decisions, data-quality checks or the policy corpus, each with its
     source table and period. This works with no API key.
  2. If an LLM is configured it may only re-word and combine that evidence into an answer to the question. Every
     sentence must cite evidence ids and pass the same support check as the executive summary (numbers, wording,
     no clinical language). Otherwise the local answer is returned and the reason is reported.
  3. It never executes anything and never gives clinical advice; it says so when asked.
Conversation context (the last turns, the unit and topic) is kept per signed-in user for follow-up questions.
"""
from __future__ import annotations
from hospital_agents.sql_backend import connect as sql_connect

from .transfer_review import comparison_text, option_text
from . import conversation

import asyncio
import json
import re
from contextlib import closing
from datetime import datetime
from typing import Any

from . import insights, llm
from .explain import parse_structured, validate_structured_detailed
from .messages import plural

MAX_TURNS = 16
UNITS = {"ICU": r"\bicu\b|intensive|عناي[ةه]", "WARD": r"\bwards?\b|inpatient|داخل[يى]", "ER": r"\b(?:er|ed)\b|emergency|طوار[ئيى]"}

INTENTS = [
    ("actions", r"\b(approve|apply|execute|roll ?back|reject|delete|confirm)\b|اعتمد|نفّ?ذ|طبّ?ق|تراجع عن|ارفض|احذف"),
    ("clinical", r"diagnos|treat|medicat|dose|dosage|prescri|symptom|تشخيص|علاج|دواء|جرعة|أعراض"),
    ("glossary", r"\bwhat (is|are|does)\b|\bdefine\b|\bmeaning\b|explain the (term|metric)|ما هو|ما هي|ماذا يعني|يعني إيه|معنى|اشرح لي"),
    # Requesting the source of a data answer must NOT reroute the question to the policy corpus.
    ("sources", r"polic|guideline|protocol|escalat|nurse ratio|سياسة|إرشاد|بروتوكول|تصعيد"),
    ("attention", r"attention|alert|problem|issue|urgent|critical|worr|wrong|تنبيه|مشكل|عاجل|حرج|انتباه|خطر"),
    ("recommend", r"recommend|suggest|what should|proposal|agents?\b|اقتراح|توصي|وكيل|الوكلاء|ماذا نفعل|ماذا يجب"),
    ("decisions", r"decision|pending|approved|sandbox|قرار|معلق|معتمد"),
    ("forecast", r"forecast|predict|accura|wape|mape|backtest|توقع|دقة|تنبؤ"),
    ("er", r"\ber\b|emergency|wait|queue|طوارئ|انتظار"),
    ("staff", r"staff|nurse|doctor|overtime|workload|shift|طاقم|تمريض|ممرض|طبيب|أطباء|إضافي|ورديات|وردية"),
    ("or", r"operating|surger|theat|\bor\b|عمليات|جراح"),
    ("beds", r"\bbeds?\b|occupan|\bicu\b|ward|capacity|bottleneck|أسرة|سرير|إشغال|عناية|داخلي|سعة|اختناق"),
    ("quality", r"quality|data pack|llm|groq|system|status|available|جودة|بيانات|النظام|حالة"),
]

DATA_INTENTS = {"occupancy", "free_beds", "transfer_result", "shortages", "feasibility", "attention", "recommend", "decisions", "forecast", "er", "staff", "or", "beds", "quality", "sources", "surgeries_count"}

GLOSSARY = {
    "wape": ("WAPE: total absolute forecast error divided by total actual value. Lower is better; above 1 means the forecast missed by more than the quantity itself. It inflates when actual values are tiny, as with ICU occupancy.",
             "WAPE: مجموع الخطأ المطلق للتوقع مقسومًا على مجموع القيم الفعلية. الأقل أفضل، وأكبر من 1 يعني أن الخطأ أكبر من الكمية نفسها. ويتضخم عندما تكون القيم الفعلية صغيرة جدًا كما في إشغال العناية المركزة."),
    "mape": ("MAPE: the average of each day's absolute error as a share of that day's actual value. Days with an actual value of zero are skipped.", "MAPE: متوسط الخطأ المطلق لكل يوم كنسبة من القيمة الفعلية لذلك اليوم. تُتخطى الأيام التي قيمتها الفعلية صفر."),
    "occupancy": ("Occupancy is occupied beds divided by the unit's beds, from the bed-stay intervals active at the chosen moment.", "الإشغال هو الأسرة المشغولة مقسومة على أسرة القسم، من فترات الإقامة النشطة في اللحظة المختارة."),
    "utilisation": ("OR utilisation is the share of operating-room time that was used on a day, as recorded in the daily metrics.", "استخدام غرف العمليات هو نسبة وقت الغرف المستخدم في اليوم كما تسجله المؤشرات اليومية."),
    "nurse": ("Occupied beds per nurse is an observed ratio at the chosen moment. It is not a policy limit; the limit comes from a nurse-ratio policy an Operations Manager enters.", "الأسرة المشغولة لكل ممرض نسبة مرصودة في اللحظة المختارة وليست حدًا تنظيميًا؛ الحد يأتي من سياسة نسبة التمريض التي يدخلها مدير التشغيل."),
    "replay": ("Replay moment: the dashboard rebuilds the hospital as it stood then and forecasts using only earlier data, so later days can check the forecast.", "لحظة إعادة التشغيل: تعيد اللوحة بناء المستشفى كما كان وقتها وتتوقع باستخدام بيانات أسبق فقط، فيمكن للأيام اللاحقة اختبار التوقع."),
    "baseline": ("The forecast compares a weekday trend-seasonal model with a same-weekday historical average. It uses the trend-seasonal model only when rolling-origin MAE and WAPE both beat that baseline. No prediction interval is calibrated.", "يقارن التوقع نموذجًا موسميًا مع اتجاه وأثر يوم الأسبوع بمتوسط تاريخي لليوم نفسه. ولا يستخدم النموذج إلا إذا تفوق في متوسط الخطأ المطلق وWAPE باختبار زمني متحرك. لم تُعاير فترات التوقع."),
    "constraint": ("Hard constraints are checks no agent can override: pool limits, slot availability and nurse-ratio policy. A proposal that cannot be verified is rejected.", "القيود الصارمة فحوص لا يستطيع أي وكيل تجاوزها: حدود الموارد وتوفر المواعيد وسياسة نسبة التمريض. الاقتراح الذي لا يمكن التحقق منه يُرفض."),
    "sandbox": ("The sandbox is a copy of the twin where approved decisions are applied. Nothing is ever sent to a real hospital system.", "الـ sandbox نسخة من التوأم تُطبَّق عليها القرارات المعتمدة. لا يُرسل أي شيء إلى نظام مستشفى حقيقي."),
    "confidence": ("Confidence is shown only when the forecast supplies one and a simulator verified the impact. Otherwise it is unavailable; it is never estimated.", "درجة الثقة تظهر فقط عندما يوفرها التوقع ويتحقق المحاكي من الأثر. وإلا فهي غير متاحة ولا تُقدَّر."),
    "shortfall": ("Shortfall is the beds needed at the forecast peak minus the beds available.", "العجز هو الأسرة المطلوبة عند ذروة التوقع ناقص الأسرة المتاحة."),
    "lwbs": ("Left without being seen: ER visits where the patient left before being examined, as recorded in the visits table.", "غادر قبل أن يُفحص: زيارات الطوارئ التي غادر فيها المريض قبل الفحص كما في جدول الزيارات."),
}
GLOSSARY_KEYS = {"wape": r"wape", "mape": r"mape", "occupancy": r"occupan|إشغال", "utilisation": r"utili[sz]ation|استخدام", "nurse": r"per nurse|nurse ratio|لكل ممرض|نسبة التمريض",
                 "replay": r"replay|إعادة التشغيل", "baseline": r"baseline|خط الأساس|خطوط الأساس", "constraint": r"constraint|قيد|قيود", "sandbox": r"sandbox", "confidence": r"confidence|ثقة",
                 "shortfall": r"shortfall|عجز", "lwbs": r"lwbs|without being seen|قبل الفحص"}

SUGGESTIONS = {
    "en": ["What needs attention right now?", "How is ICU occupancy?", "How is the ER doing?", "Which staff are most loaded?", "How accurate are the forecasts?", "What do the agents recommend?", "What does WAPE mean?"],
    "ar": ["ما الذي يحتاج انتباهي الآن؟", "كيف حال إشغال العناية المركزة؟", "كيف حال الطوارئ؟", "من هو الطاقم الأكثر ضغطًا؟", "ما مدى دقة التوقعات؟", "ماذا يقترح الوكلاء؟", "ماذا يعني WAPE؟"],
}


class Assistant:
    def __init__(self, app: Any) -> None:
        self.app = app
        self.previews = {}
        self.sessions: dict[str, list[dict]] = {}

    # ── conversation ──
    def history(self, user: str) -> list[dict]:
        return self.sessions.get(user, [])

    def reset(self, user: str) -> None:
        self.sessions.pop(user, None)
        self.previews.pop(user, None)

    def _remember(self, user: str, **turn) -> None:
        h = self.sessions.setdefault(user, [])
        h.append(turn)
        del h[:-MAX_TURNS]

    # ── routing ──
    @staticmethod
    def route(message: str, last: dict | None) -> tuple[str, str | None]:
        m = message.lower()
        clean = conversation.normalized(message)
        units = [u for u, rx in UNITS.items() if re.search(rx, clean)]
        unit = units[0] if units else None
        if re.search(r"patient.{0,30}(name|identity)|name.{0,30}patient|اسم.{0,20}(مريض|المريض)|هوية.{0,20}مريض", m):
            return "identity", unit
        if re.search(r"phone|patient.{0,30}(address|identity)|هوية.{0,20}مريض|رقم ملف",m):
            return "identity", unit
        if re.search(r"^(?:please |من فضلك |لو سمحت )?(?:approve|reject|apply|undo|roll back|اعتمد|ارفض|تراجع|الغ|ألغي|طبّق|طبق)\b",m):
            return "actions", unit
        if re.search(INTENTS[1][1],m):
            return "clinical", unit
        if re.search(r"patient|مريض",m) and re.search(r"identity|address|medical record|هوي|عنوان|تليفون|رقم ملف",m):
            return "identity", unit
        if re.search(r"تقدر (?:تعمل|تساعدني في|تجاوب على) ايه|تساعدني ازاي|اسالك (?:(?:في|عن) )?(?:ايه|حاجة|حاجه)|بتعمل ايه|انت مين|"
                     r"what can (?:you|i) (?:do|ask|help)|who are you|can i ask you (?:a question|something)|^(?:help|مساعدة|ساعدني)[؟?!. ]*$", clean):
            return "help", None
        if re.fullmatch(r"(?:hi|hello|hey|مرحبا|اهلا|اهلين|هلا|السلام عليكم|ازيك|عامل ايه|صباح الخير|مساء الخير|(?:هل )?انت (?:شغال|معايا|موجود))(?: يا مساعد)?[ !؟?.،]*", clean):
            return "greeting", None
        if re.fullmatch(r"(?:شكرا|متشكر|تسلم|ميرسي|thanks|thank you)(?: جدا| يا مساعد)?[ !؟?.]*", clean):
            return "thanks", None
        previous = last.get("intent") if last else None
        if last and re.fullmatch(r"(?:طب |طيب )?(?:مصدر(?:ك| الكلام ده| الارقام دي| البيانات)?(?: ايه)?|"
                                 r"(?:جبت|عرفت) .{1,40} منين|ايه (?:ال)?مصدر.{0,30}|"
                                 r"(?:what(?:'s| is) (?:your|the) )?sources?|where did (?:that|you) .{1,40})[ ؟?!.]*", clean):
            return "evidence_source", last.get("unit")
        if (unit and previous in ("occupancy", "free_beds", "staff", "beds", "forecast", "nurse_policy")
                and conversation.is_unit_followup(clean, UNITS[unit])):
            return previous, unit
        if re.search(r"\b(?:مين|من|who)\b.{0,20}\b(?:وافق|اعتمد|approved|authorized)\b", clean):
            return "approval", unit
        if re.search(r"مرضى لكل ممرض|مريض لكل ممرض|سياسة التمريض|نسبة التمريض|patients? per nurse|nurse ratio", clean) and not re.search(r"يعني|معنى|meaning|define|what does", clean):
            return "nurse_policy", unit
        percent = conversation.PERCENT.search(clean)
        if percent and not re.search(INTENTS[0][1], m):
            # The unit mentioned in "impact on ER" may differ from the demand target.
            # Prefer departments in the clause that introduces the percentage.
            # A prefix such as "30% more demand in ER" puts the unit after it.
            prefix = clean[:percent.start()]
            demand = re.split(r"[,،;؛؟?!]|تاثير|اثر |impact|effect of|نقل |transfer ", clean[percent.end():], maxsplit=1)[0]
            targets = [u for u, rx in UNITS.items() if re.search(rx, prefix)]
            if not targets:
                targets = [u for u, rx in UNITS.items() if re.search(rx, demand)]
            demand = prefix + " " + demand
            if re.search(r"غياب|غاب|يتغيب|متغيب|absen[ct]|off sick", clean) and re.search(
                    r"تمريض|ممرض|طبيب|اطباء|دكاترة|دكتور|nurs|doctor|physician", clean):
                return "staff_absence", unit if len(units) == 1 else None
            if re.search(r"ممرض|تمريض|nurses?|nursing", demand) and not re.search(r"طلب|demand", demand):
                return "staff_percentage", unit
            if (re.search(r"طلب|ضغط|demand|لو |اذا |what if|زيادة|زودنا|انخفاض|increase|decrease", clean)
                    or previous == "what_if" or (last and last.get("awaiting_scenario"))):
                if len(targets) > 1:
                    return "ambiguous_demand", None
                return "what_if", targets[0] if targets else unit
        if not percent and not re.search(INTENTS[0][1], m) and (
                conversation.NO_TRANSFER.search(clean) or conversation.bed_count(clean) == 0):
            return "proposed_transfer", last.get("unit") if last else unit
        if previous in ("what_if", "transfer_options", "decision_impact", "proposed_transfer", "constraint_explanation"):
            if re.fullmatch(r"(?:طب |طيب |و)?(?:ليه|وليه|why|why so)[ ؟?!.]*", clean) and previous != "decision_impact":
                return "constraint_explanation", last.get("unit")
            if re.search(r"بدائل|خيارات|alternatives|other options", clean) and not percent:
                return "transfer_options", last.get("unit")
            if re.fullmatch(r"(?:(?:طب|طيب)\s*)?و?(?:ال)?(?:انتظار|طوابير|طابور|عجز)|(?:and |what about )?(?:the )?(?:queues?|wait(?:ing time)?|shortage)", clean.strip(" ؟?!. ")):
                return "transfer_options", last.get("unit")
            if conversation.bed_count(clean) is not None and len(units) < 2 and re.search(
                    r"لو |بدل|what if|instead|how about|what about", clean):
                return "proposed_transfer", last.get("unit")
        topic = conversation.operational_intent(message, last)
        if topic:
            return topic, unit
        if re.search(r"اتلغى|متطبق|بعد التراجع|was .*(?:undone|applied|rolled back)|(?:current|total).*capacity|سعة.*(?:دلوقتي|حالي|sandbox)|(?:كام|إجمالي).*سعة",m):
            return "sandbox_state", unit
        if re.search(r"لو.*(?:زودنا|زدنا|زاد|ضفنا).*ممرض|what if.*(?:add|more).*nurs",m):
            return "nurse_scenario", unit
        if re.search(r"ممرض|تمريض|دكتور|دكاترة|اطباء|طبيب|nurses?|nursing|doctors?|physicians?",clean) and re.search(r"كام|كم |عدد|how many|on shift|موجود|شغال", clean) and not re.search(r"سياس|نسبة|لكل|policy|ratio|per nurse",clean):
            return "staff", unit
        if re.search(r"(?:لو|إذا|اذا|if).*(?:زودنا|increase|زاد|ارتفع|انخفض|زادت|double|طلب|demand)",m):
            target = re.search(r"(?:طلب(?: على)?|demand (?:in|for))\s+(.+?)(?:\d|%|٪| by | يوم| on |$)",m)
            if target:
                unit = next((u for u,rx in UNITS.items() if re.search(rx,target[1])),unit)
            return "what_if", unit
        if re.search(INTENTS[0][1],m):
            return "actions",unit
        if re.search(INTENTS[1][1],m):
            return "clinical",unit
        if re.search(r"(?:compar|option|alternative|best|recommend).*(?:transfer|bed move)|(?:transfer|bed).*(?:alternative|option)|بدائل النقل|خيارات النقل|أنقل كام|أفضل.*نقل",m):
            return "transfer_options", unit
        if re.search(r"compare.*scenario|قارن|مقارنة",m) and not re.search(r"اشغال|occupancy|مشغول|فاضي",clean):
            return "compare",unit
        if re.search(r"ليه اختر|why.*(?:not|instead)|مش كفاي|مش كفاية",m):
            return "constraint_explanation",unit
        if re.search(r"ولو نقلنا|لو نقلنا|if we (?:move|transfer)",m):
            return ("feasibility" if sum(bool(re.search(rx,m)) for rx in UNITS.values())>=2 else "proposed_transfer"),unit
        if re.search(r"what if|what happens if|لو .*زاد|لو .*\bقل\b|لو .*نقص|تضاعف|doubles?|(?:increase|decrease|reduce).*[%٪]",m):
            return "what_if",unit
        if last and last.get("awaiting_scenario") and (unit or re.search(r"[٪%]",m)):
            return "what_if", unit
        if re.search(r"عاملين إيه|عاملين ايه",m):
            return "attention",unit
        if re.search(r"patient|مريض",m) and re.search(r"identity|phone|address|medical record|هوي|عنوان|تليفون|رقم ملف",m):
            return "identity",unit
        if re.search(r"cover|solv|that transfer|غط|حل.{0,12}(العجز|المشكلة)|نتيجة النقل|لماذا لم", m) and re.search(r"shortage|transfer|problem|عجز|نقل|المشكلة", m):
            return "transfer_result", unit
        if re.search(r"largest|biggest|أكبر|اكبر", m) and re.search(r"short|deficit|عجز|نقص", m):
            return "shortages", unit
        if re.search(r"can we|can i|is it possible|هل يمكن|هل نستطيع|ينفع", m) and re.search(r"move|transfer|نقل|ننقل", m):
            return "feasibility", unit
        if re.search(r"(?:اعلى|اكبر|اكتر|اكثر|اشد).{0,18}(?:اشغال|ضغط|مضغوط)|(?:busiest|highest occupancy|most crowded)",clean) and not re.search(r"تمريض|موظف|طاقم|staff|nurs|workload",clean):
            return "peak_occupancy", None
        if re.search(r"مشاكل|حاج[ةه] محتاج[ةه] اهتمام", clean):
            return "attention", unit
        if re.search(r"free|vacant|empty|available|شاغر|فارغ|متاح|فاضي|فاضى", clean) and (
                re.search(r"bed|سرير|اسر", clean) or (last and previous in ("beds", "occupancy", "free_beds"))):
            return "free_beds", unit or (last and last.get("unit"))
        if unit and re.search(r"اشغال|occupancy", clean) and not re.search(r"معنى|يعني|meaning|define|what does|توقع|forecast",clean):
            if re.search(r"^(what is|what's|ما هو|ما هي)|نسب[ةه]|كام|كم", clean):
                return "occupancy", unit
        if re.search(r"occupan|occupied|اشغال|مشغول", clean) and (unit == "ER" or re.search(r"\bnow\b|الان|دلوقتي|حاليا|كام|مشغول|how many|كل قسم|كل الاقسام|قارن|compare", clean)):
            if not unit and previous in ("beds","occupancy","free_beds") and re.search(r"فيهم|منهم|هناك|there|of them",clean):
                unit = last.get("unit")
            return "occupancy", unit
        intent = next((name for name, rx in INTENTS if re.search(rx, m)), None)
        if (re.search(r"(?:كام|كم|عدد|إجمالي|اجمالي|how many|total|count|number of)", m)
                and re.search(r"عملي|جراح|surger|operations?", m)):
            intent = "or" if re.search(r"تاخ|اتلغ|ملغا|الغيت|delay|cancel|upcoming|محجوز|قادمة|الجاي",clean) else "surgeries_count"
        if intent == "glossary" and not any(re.search(rx, m) for rx in GLOSSARY_KEYS.values()):
            intent = next((name for name, rx in INTENTS[3:] if re.search(rx, m)), None)
        if intent is None and last and last.get("intent") in DATA_INTENTS and len(m.split()) <= 6 and re.search(r"^(and|what about|how about|why|طب|طيب|وماذا|ليه|وبالنسبة)",m):
            intent = last["intent"]
        if unit is None and last and last.get("unit") and re.search(r"\b(and|what about|how about|it|there)\b|وماذا|و ?ال|عنها|بالنسبة", m):
            unit = last["unit"]
        return intent or "unknown", unit

    def _selected_preview(self, simulation_id, selected_time):
        path = getattr(self.app.twin.t, "path", None)
        if not path:
            return None
        with closing(sql_connect(path)) as db:
            hit = db.execute("SELECT results_json FROM simulation_runs WHERE simulation_id=? AND start_time=?",
                             (simulation_id, selected_time)).fetchone()
        if not hit:
            return None
        preview = json.loads(hit[0])
        if (preview.get("as_of") == selected_time and preview.get("simulation_id") == simulation_id
                and preview.get("sandbox_rev") == self.app.store.revision
                and preview.get("policy_fp") == self.app.policy_fingerprint()):
            return preview
        return None

    # ── public ──
    def ask(self, user: str, message: str, as_of: datetime, language: str, decision_id: str | None = None, simulation_id: str | None = None, can_preview: bool = False, selected_beds: int | None = None) -> dict:
        message = message.strip()[:500]
        lang = language if language in ("ar", "en") else "ar"
        T = lambda en, ar: ar if lang == "ar" else en
        selected_time = as_of.isoformat()
        history = self.history(user)
        # A new selection must not inherit the referent of an older chat or another tab.
        if decision_id:
            simulation_id = None
        if not simulation_id:
            selected_beds = None
        selection = (selected_time, simulation_id, decision_id, selected_beds)
        last = history[-1] if history and tuple(history[-1].get(key) for key in (
            "selected_time", "simulation_id", "decision_id", "selected_beds")) == selection else None
        intent, unit = self.route(message, last)
        clean = conversation.normalized(message)
        if simulation_id and intent == "unknown" and re.search(
                r"السرير ده|الخيار ده|المعاين[ةه]|this (?:transfer|option|preview|bed)", clean):
            intent = "proposed_transfer"
        record = None
        evidence: list[dict] = []
        notes: list[str] = []
        validation_failures: list[dict] = []
        mode, answer = "local", ""
        awaiting_scenario = False
        chat_preview = False
        horizon = 7
        quantity = None
        if intent == "unknown" and llm.config()["configured"] and not re.search(r"patient|مريض|اسم|هوية",message,re.I):
            try:
                context = {k:last.get(k) for k in ("unit","intent")} if last else {}
                intent, unit = llm.client.select_read_tool(message,context,sorted(DATA_INTENTS | {"unknown","greeting","help","thanks","what_if","compare","hospital_summary","decision_impact","sandbox_state","undo_preview","approval","nurse_policy","peak_occupancy","transfer_options"}))
            except llm.LLMError as exc:
                notes.append("llm_"+exc.category)
                mode = "llm_fallback"
        if intent=="decisions" and not conversation.asks_for_history(message):
            # A record count only answers an inventory question. Resolve a reference
            # to its saved analysis, or clarify what the manager wants to inspect.
            if conversation.REFERENCE.search(conversation.normalized(message)):
                intent="decision_impact"
            else:
                intent="unknown"
        explicit_history = bool(conversation.LATEST.search(clean) and conversation.REFERENCE.search(clean))
        if simulation_id and not explicit_history:
            if intent in ("decision_impact", "transfer_result") or (
                    intent in ("recommend", "unknown", "beds", "what_if") and
                    not conversation.PERCENT.search(clean) and not re.search(r"طلب|demand", clean) and
                    re.search(r"بالنقل|السرير ده|الخيار ده|المعاين[ةه]|this (?:transfer|option|preview|bed)", clean)):
                intent = "proposed_transfer"
        if intent in ("decision_impact","undo_preview","sandbox_state","approval") and (not simulation_id or explicit_history):
            record = conversation.transfer_record(self.app.store.records, message, decision_id,
                                                  last.get("subject_id") if last else None, selected_time)
        if intent == "recommend" and not re.search(r"agents?|وكلاء|الوكلاء", message, re.I) and (
                simulation_id or decision_id or (last and last.get("intent") in ("what_if","transfer_options"))):
            intent = "transfer_options"
        nursing_followup = (last and last.get("awaiting_nurses")
                            and bool(re.fullmatch(r"[\s\w+؟?.-]{1,80}", message))
                            and re.search(r"\d+", message) and intent in ("unknown", "nurse_scenario", "staff", "er", "beds"))
        awaiting_nurses = False
        if intent == "ambiguous_demand":
            answer = T("Which single department should I use for the demand change? Include its percentage.",
                       "تقصد تغيير الطلب في أنهي قسم؟ حدّد قسم واحد ونسبة التغيير، ونقدر نقارن بعدها.")
            awaiting_scenario = True
        elif intent == "evidence_source":
            evidence = last.get("evidence", [])
            sources = list(dict.fromkeys(f"{e['table']} · {e['period']}" if e.get("period") else e["table"]
                                         for e in evidence if e.get("table")))
            answer = (T("Sources for my previous answer", "مصادر الرد السابق") + "\n" + "\n".join(sources) if sources
                      else T("My previous reply didn't use hospital records.", "الرد السابق لم يعتمد على سجلات المستشفى."))
        elif intent == "staff_absence":
            nurses = bool(re.search(r"تمريض|ممرض|nurs", clean))
            doctors = bool(re.search(r"طبيب|اطباء|دكاترة|دكتور|doctor|physician", clean))
            percentages = conversation.PERCENT.findall(clean)
            pct = float("".join(percentages[0].split()).replace("٫",".").replace("−","-")) if len(percentages) == 1 else None
            if not can_preview:
                answer = T("Your role cannot run previews.", "هذه الصلاحية لا تتيح تشغيل المعاينة.")
            elif not unit or nurses == doctors or pct is None or not 0 <= pct <= 100:
                answer = T("Specify one department, one staff role and an absence percentage from 0 to 100.",
                           "حدّد قسمًا واحدًا وفئة واحدة من الطاقم ونسبة غياب من 0 إلى 100٪.")
            else:
                change = {"type":"staff_change", "role":"NURSE" if nurses else "DOCTOR", "unit":unit, "absent_pct":pct}
                preview = self.app.simulate({"unit":unit, "as_of":selected_time, "interventions":[change]}, persist=False)
                delta = preview["core"]["staff_delta"].get(unit + (":nurses" if nurses else ":doctors"))
                role = T("nurses", "التمريض") if nurses else T("doctors", "الأطباء")
                if delta is None:
                    answer = T(f"The {pct:g}% absence scenario for {role} in {unit} did not pass the shift constraints. No change was applied.",
                               f"لم تجتز معاينة غياب {pct:g}٪ من {role} في {unit} قيود الوردية. لم يتغير الطاقم.")
                else:
                    answer = T(f"With {pct:g}% absence among {role} in {unit}, the simulated shift loses {abs(delta)} staff after rounding down to whole people. The effect on waiting is unknown.",
                               f"غياب {pct:g}٪ من {role} في {unit} يعني نقص عدد أفراد الوردية بمقدار {abs(delta)} في المعاينة بعد تقريب الغياب لأسفل. أثره على الانتظار غير معلوم.")
                evidence.append(self._ev("E1", T("Shift preview","معاينة الوردية"), answer, "isolated scenario preview", selected_time))
        elif intent == "staff_percentage":
            answer = T("Give the department and the number of nurses to add for the shift, for example “What if we add 2 nurses in ER?”",
                       "معاينة الوردية محتاجة اسم القسم وعدد الممرضين الإضافيين. مثلاً «لو زودنا ٢ ممرض في الطوارئ؟».")
            awaiting_nurses = True
        elif intent == "nurse_scenario" or nursing_followup:
            intent = "nurse_scenario"
            if nursing_followup:
                unit = unit or last.get("unit")
            quantity = re.search(r"[+-]?\d+",message)
            count = int(quantity[0]) if quantity else None
            if count is None:
                if re.search(r"\b(?:ممرضين|ممرضتين|two (?:more )?nurses)\b", clean):
                    count = 2
                elif re.search(r"\b(?:ممرض واحد|ممرضة واحدة|one (?:more )?nurse)\b", clean):
                    count = 1
            if not can_preview:
                answer = T("Your role cannot run previews.","هذه الصلاحية لا تتيح تشغيل المعاينة.")
            elif count is None or not unit:
                awaiting_nurses = True
                answer = T("Which unit and how many additional nurses should I test on the selected shift?", "لأي قسم، وعايز تجرّب إضافة كام ممرض في الوردية المختارة؟")
            elif not 1 <= count <= 1000:
                answer = T("Choose an addition between 1 and 1000 nurses.", "اختر عددًا للإضافة بين 1 و1000 ممرض.")
            else:
                change_request = {"type":"staff_change","unit":unit,"role":"NURSE","delta":count}
                preview = self.app.simulate({"unit":unit,"as_of":selected_time,"interventions":[change_request]},persist=False)
                change = preview["core"]["staff_delta"].get(unit+":nurses")
                if change is None:
                    answer = T(f"The simulator could not verify adding {count} nurses in {unit} under the current constraints. Coverage stays unchanged.",
                               f"تعذّر التحقق من إضافة {count} ممرض في {unit} وفق القيود الحالية. تظل تغطية الوردية كما هي.")
                else:
                    answer = T(f"Shift preview for {unit}: nursing coverage increases by {change}. Its waiting-time effect is unverified.",
                               f"معاينة الوردية في {unit}: يزيد عدد الممرضين بمقدار {change}. أثر ذلك على الانتظار غير متحقق منه.")
                evidence.append(self._ev("E1", T("Shift preview","معاينة الوردية"), answer, "isolated scenario preview", selected_time))
        elif intent == "greeting":
            answer = T("Hi! I can check occupancy, staffing and operating rooms at the selected time, or explain a decision. What would you like to explore?",
                       "أهلًا! أقدر أراجع معاك الإشغال والورديات والعمليات في الوقت المختار، أو أشرح لك قرار. تحب نبدأ بإيه؟")
        elif intent == "help":
            answer = T("Ask about available beds, staff on shift, OR delays, forecasts or saved decisions. I can show the data behind each answer.",
                       "تقدر تسألني عن الأسرّة الفاضية، والتمريض في الوردية، وتأخير العمليات، والتوقعات أو القرارات المحفوظة. هتلاقي مصدر الأرقام في التفاصيل.")
            if can_preview:
                answer += T(" Try “What if ward demand rises by 20%?” Then ask “What are the alternatives?”",
                            " جرّب «لو زاد طلب القسم الداخلي ٢٠٪؟» وبعدها اسأل «إيه البدائل؟».")
        elif intent == "thanks":
            answer = T("You're welcome! What else would you like to check?", "العفو! تحب نراجع حاجة تانية؟")
        elif intent in ("what_if","compare","constraint_explanation","proposed_transfer","transfer_options"):
            context_time = selected_time
            if intent in ("compare","constraint_explanation","transfer_options","proposed_transfer") and last:
                context_time = last.get("as_of", selected_time)
            recent = [p for p in self.previews.get(user,[]) if p["as_of"] == context_time
                      and p.get("_selection") == selection
                      and p["sandbox_rev"] == self.app.store.revision and p["policy_fp"] == self.app.policy_fingerprint()]
            continuing_chat = bool(recent and last and last.get("chat_preview"))
            if intent in ("constraint_explanation","proposed_transfer","what_if","transfer_options") and (simulation_id or decision_id) and not continuing_chat:
                recent = []
                rec = self.app.store.records.get(decision_id,{}) if decision_id else {}
                if rec.get("as_of") == as_of.isoformat() and rec.get("scenario_core"):
                    record = rec
                elif simulation_id:
                    selected = self._selected_preview(simulation_id, selected_time)
                    if selected:
                        recent = [selected]
                    elif intent != "what_if":
                        answer = T("That preview is no longer valid for this time, capacity or policy. Run the preview again.",
                                   "المعاينة دي غير متاحة أو مبقتش مطابقة للوقت أو السعة أو السياسات الحالية. شغّل المعاينة من جديد.")
            if intent in ("constraint_explanation","transfer_options","proposed_transfer") and not recent and not (decision_id or simulation_id):
                records = [r for r in self.app.store.records.values() if r.get("as_of") == context_time and (r.get("scenario_core") or {}).get("transfer_review")]
                if records:
                    record = max(records, key=lambda r: (r["status"] == "APPLIED", r.get("seq", 0)))
            if record and intent != "what_if":
                recent = [{"core":record["scenario_core"], "as_of":record["as_of"], "scenario":record["scenario"],
                           "decision":self.app.view(record["id"],lang), "source_id":record["id"]}]
            if intent == "what_if":
                if not unit and record:
                    unit = record["scenario"]["unit"]
                record = None
                if not unit and last:
                    unit = last.get("unit")
                if not unit and recent:
                    unit = recent[-1]["scenario"]["unit"]
                previous = last or {}
                specification = message
                if previous.get("awaiting_scenario") and previous.get("as_of") == as_of.isoformat() and len(history) > 1:
                    prior = history[-2]["text"]
                    if not (conversation.PERCENT.search(prior) and conversation.PERCENT.search(message)):
                        specification = prior + " " + message
                scale = conversation.demand_scale(specification)
                if not can_preview:
                    answer = T("Your role cannot run previews.","هذه الصلاحية لا تتيح تشغيل المعاينة.")
                elif len(conversation.PERCENT.findall(conversation.normalized(specification))) > 1:
                    awaiting_scenario = True
                    answer = T("Please give one department and one percentage per preview. I can compare the last two previews.",
                               "حدّد قسم واحد ونسبة واحدة لكل معاينة، وبعدها أقدر أقارن آخر معاينتين.")
                elif not unit or not scale or not 0.1 <= scale <= 50:
                    awaiting_scenario = True
                    answer = T("Which unit and what percentage change should I preview?", "أي قسم تقصد، وعايز تجرّب تغيّر الطلب بنسبة كام؟")
                else:
                    normalized = conversation.normalized(specification)
                    horizon_text = re.search(r"(\d+)\s*(days?|ايام|يوم|weeks?|اسابيع|اسبوع)", normalized)
                    followup = (previous.get("intent") == "what_if" and previous.get("unit") == unit
                                and not re.search(r"طلب|ضغط|demand|pressure", normalized))
                    horizon = previous.get("horizon", 7) if followup else 7
                    if horizon_text:
                        horizon = int(horizon_text[1]) * (7 if horizon_text[2].startswith(("week","اس")) else 1)
                    elif re.search(r"اسبوعين|two weeks", normalized):
                        horizon = 14
                    elif re.search(r"يومين|two days", normalized):
                        horizon = 2
                    elif re.search(r"\b(?:يوم واحد|لمدة يوم|ليوم|one day|for a day)\b", normalized):
                        horizon = 1
                    elif re.search(r"\b(?:اسبوع واحد|لمدة اسبوع|لاسبوع|one week|for a week)\b", normalized):
                        horizon = 7
                    if not 1 <= horizon <= 30:
                        return {"answer":T("Choose a horizon from 1 to 30 days.","اختر مدة بين يوم و30 يومًا."),"mode":"local","intent":intent,"evidence":[],"notes":[]}
                    months = "يناير فبراير مارس أبريل مايو يونيو يوليو أغسطس سبتمبر أكتوبر نوفمبر ديسمبر".split()
                    import calendar
                    names = {name.lower(): i for i, name in enumerate(calendar.month_name) if i}
                    names.update({name:i for i,name in enumerate(months,1)})
                    pattern = "|".join(names)
                    stamp = re.search(r"(\d{1,2})\s+("+pattern+r")\s+(\d{4})",specification,re.I)
                    us = re.search(r"("+pattern+r")\s+(\d{1,2}),?\s+(\d{4})",specification,re.I)
                    iso = re.search(r"\b(\d{4}-\d{2}-\d{2})\b",specification)
                    hour = re.search(r"(?:الساعة|\bat\b)\s*(\d{1,2})(?::(\d{2}))?",specification,re.I)
                    from .service import ApiError
                    try:
                        if followup and not (stamp or us or iso):
                            as_of = self.app.parse_as_of(previous["as_of"])
                        if stamp or us:
                            m = stamp or us
                            as_of = as_of.replace(year=int(m[3]),month=names[m[2 if stamp else 1].lower()],day=int(m[1 if stamp else 2]))
                        elif iso:
                            as_of = datetime.combine(datetime.fromisoformat(iso[1]).date(), as_of.time())
                        if hour:
                            as_of = as_of.replace(hour=int(hour[1]),minute=int(hour[2] or 0))
                        as_of = self.app.parse_as_of(as_of.isoformat())
                    except (ValueError, RuntimeError, ApiError):
                        return {"answer":T("Choose a valid date in the replay period.","اختر تاريخًا صحيحًا ضمن فترة السجل."),"mode":"local","intent":intent,"notes":[],"evidence":[]}
                    arrival_request = unit == "ER" and re.search(r"\barrivals?\b|وافدي|الوافد|وصول المرضى", normalized)
                    if followup and not re.search(r"اسرة|سرير|beds?", normalized) and recent:
                        arrival_request = arrival_request or recent[-1].get("_arrival_request")
                    request = {"as_of": as_of.isoformat(), "unit": unit, "multiplier": scale,
                               "horizon": horizon, "language": lang}
                    if arrival_request:
                        request.update(multiplier=1, interventions=[{"type": "er_arrivals_surge", "x": scale}])
                    preview = self.app.simulate(request, persist=False)
                    if arrival_request:
                        preview["_arrival_request"] = True
                    preview = {**preview, "_selection": selection}
                    recent = [p for p in recent if p["as_of"] == preview["as_of"] and "_selection" in p] + [preview]
                    self.previews[user] = recent[-2:]
            if intent == "compare" and len(recent)<2:
                answer = T("Which two demand scenarios should I compare? Give the unit and increase for each.", "عايز تقارن أنهي سيناريوهين؟ حدد القسم ونسبة الزيادة لكل واحد.")
            if not answer:
                for preview in (recent[-2:] if intent=="compare" else recent[-1:]):
                    chat_preview = "_selection" in preview
                    as_of = self.app.parse_as_of(preview["as_of"])
                    u = preview["scenario"]["unit"]
                    unit = u
                    if u == "CLINIC":
                        moves = len(preview.get("scenario_relevant_actions", []))
                        text = T(f"Clinic scheduling preview: {moves} proposed appointment moves. This preview does not change bed capacity.",
                                 f"معاينة جدولة العيادات تقترح تغيير {moves} موعدًا. لا تتغير سعة الأسرّة في هذه المعاينة.")
                        evidence.append(self._ev(f"E{len(evidence)+1}", u, text, "simulator preview", as_of.isoformat()))
                        continue
                    if preview.get("_arrival_request"):
                        a = preview["core"]["er_arrivals"]
                        before, after = a["baseline_mean"], a["scenario_mean"]
                        horizon = preview["scenario"]["horizon"]
                        if before is None or after is None:
                            text = T("Insufficient history to estimate ER arrivals.", "السجل غير كافٍ لتقدير عدد وافدي الطوارئ.")
                        else:
                            text = T(f"Mean daily ER arrivals over {horizon} days: {before} → {after}. The effect on bed demand and waiting is not calibrated.",
                                     f"متوسط وافدي الطوارئ يوميًا خلال {horizon} أيام يتغير من {before} إلى {after}. لم تتم معايرة أثر ذلك على طلب الأسرّة أو الانتظار.")
                        evidence.append(self._ev(f"E{len(evidence)+1}", u, text, "isolated scenario preview", as_of.isoformat()))
                        continue
                    row = preview["core"]["bed_demand"].get(u,{})
                    if row.get("demand") is None:
                        evidence.append(self._ev(f"E{len(evidence)+1}",u,
                            T(f"No demand estimate is available for {u}.",f"لا يتوفر تقدير طلب لقسم {u}."),
                            "scenario preview",as_of.isoformat()))
                        continue
                    days = horizon = preview["scenario"]["horizon"]
                    head = f"{u} ×{preview['scenario']['demand_multiplier']:g}"
                    duration = T("1 day", "يوم واحد") if days == 1 else T(f"{days} days", f"{days} أيام" if days <= 10 else f"{days} يومًا")
                    line = T(f"{head} over {duration}. Projected demand {row['demand']}, transfer evaluated {row['verified_action_beds']}, remaining shortage {row['residual_shortfall_beds']}.",
                             f"{head} خلال {duration}. الطلب المتوقع {row['demand']}، النقل قيد التقييم {row['verified_action_beds']}، والعجز المتبقي {row['residual_shortfall_beds']}.")
                    review = preview["core"].get("transfer_review")
                    source = "isolated scenario preview"
                    quantity = conversation.bed_count(message)
                    if preview.get("simulation_id"):
                        source = "simulator preview"
                        label = T("Preview", "معاينة") + f" · {as_of:%Y-%m-%d %H:%M} · {head} · {duration}"
                        line = label + "\n" + T(
                            f"Projected demand {row['demand']}, remaining shortage {row['residual_shortfall_beds']}.",
                            f"الطلب المتوقع {row['demand']}، والعجز المتبقي {row['residual_shortfall_beds']}.")
                    if preview.get("source_id"):
                        source = "saved decision / " + record["status"]
                        line = T("Saved comparison", "المقارنة المحفوظة") + " · " + line
                    elif not review:
                        # Replaying an already applied transfer starts with the new capacity.
                        # Keep the live result and label the original alternatives separately.
                        applied = conversation.matching_applied(self.app.store.records, self.app.applied, preview)
                        if applied:
                            record = applied
                            review = applied["scenario_core"]["transfer_review"]
                            moved = review.get("selected_beds", review.get("review_quantity"))
                            line = T(
                                f"{head} over {days} days. The Sandbox already includes {moved} beds transferred from {review['donor']} to {review['receiver']}. Projected demand {row['demand']}, additional transfer evaluated {row['verified_action_beds']}, remaining shortage {row['residual_shortfall_beds']}.",
                                f"{head} خلال {days} أيام. بيئة المحاكاة تشمل بالفعل نقل {moved} أسرّة من {review['donor']} إلى {review['receiver']}. الطلب المتوقع {row['demand']}، النقل الإضافي قيد التقييم {row['verified_action_beds']}، والعجز المتبقي {row['residual_shortfall_beds']}.")
                            evidence.append(self._ev(f"E{len(evidence)+1}",u,line,source,as_of.isoformat()))
                            source = "saved transfer comparison"
                            line = T("Original alternatives before applying that decision", "البدائل المحفوظة قبل تطبيق القرار")
                    if review:
                        detail_followup = intent == "constraint_explanation" or (
                            intent == "transfer_options" and re.search(r"انتظار|طوابير|طابور|عجز|queues?|wait|shortage", clean))
                        if quantity is None and detail_followup:
                            quantity = (last or {}).get("quantity")
                        if quantity is None and (intent == "proposed_transfer" or detail_followup):
                            if preview.get("simulation_id"):
                                quantity = selected_beds
                            if quantity is None:
                                quantity = review.get("selected_beds", review.get("review_quantity"))
                        # A reviewed quantity may be smaller than the maximum feasible move.
                        # Never prefix its outcome with the maximum move's residual shortage.
                        if quantity is not None and source in ("simulator preview", "isolated scenario preview") and intent != "compare":
                            if not preview.get("simulation_id"):
                                label = f"{head} · {as_of:%Y-%m-%d %H:%M}"
                            line = label + "\n" + option_text(review, quantity, lang)
                            if intent == "what_if" or re.search(r"بدائل|خيارات|alternatives|options", clean):
                                line += "\n" + comparison_text(review, lang)
                            elif any(o["beds"] == quantity for o in review["options"]) and (quantity or intent == "constraint_explanation"):
                                line += "\n" + review["summary"][lang]
                            line += "\n" + T("Exploratory estimates. No transfer was applied by this preview.",
                                             "تقديرات استكشافية. المعاينة لم تنفّذ أي نقل.")
                            evidence.append(self._ev(f"E{len(evidence)+1}",u,line,source,as_of.isoformat()))
                            continue
                        if quantity is not None and intent in ("what_if", "proposed_transfer", "transfer_options"):
                            line += "\n" + option_text(review, quantity, lang)
                        line += "\n" + comparison_text(review, lang)
                    elif intent in ("transfer_options","proposed_transfer","constraint_explanation") or conversation.TRANSFER_WORDS.search(conversation.normalized(message)):
                        line += " " + T("No paired transfer comparison is available for these inputs.",
                                        "لا توجد مقارنة نقل محسوبة لهذه المدخلات.")
                    if not review and row.get("transfer_limit"):
                        line += " " + row["transfer_limit"][lang]
                    flow = preview["core"].get("er_flow")
                    if flow and not review:
                        w = flow["metrics"]["wait_min"]
                        line += T(f" Exploratory ER bed wait: {w['before']:.1f} to {w['after']:.1f} min.",
                                  f" انتظار سرير الطوارئ في المحاكاة الاستكشافية: من {w['before']:.1f} إلى {w['after']:.1f} دقيقة.")
                    if intent=="constraint_explanation" and review:
                        line += T(" The largest feasible quantity is a capacity limit. The manager chooses whether to transfer beds.", "أكبر كمية ممكنة حد للسعة. اختيار النقل يرجع إلى المدير.")
                    elif intent=="constraint_explanation":
                        line += " "+" ".join(str(reason) for p in preview["decision"].get("accepted",[]) for reason in p.get("rationale",[]))
                        line += " "+" ".join(str(reason) for p in preview["decision"].get("rejected",[]) for reason in p.get("reasons",[]))
                        if re.search(r"تمريض|nurs",message,re.I):
                            line += T(" Verify on-shift staffing before testing a smaller transfer or an additional staffed shift.",
                                      " راجع عدد الممرضين الحاضرين ثم جرّب نقل عدد أقل أو سيناريو وردية إضافية بتمريض متاح.")
                    evidence.append(self._ev(f"E{len(evidence)+1}",u,line,source,as_of.isoformat()))
                answer = "\n\n".join(e["text"] for e in evidence) or answer or T("Which scenario should I explain?", "تقصد أنهي سيناريو؟")
        elif intent == "identity":
            answer = T("I cannot provide a patient's name or identity.", "لا أستطيع تقديم اسم المريض أو هويته.")
        elif intent == "actions":
            answer = T("I cannot approve, apply, reject or roll back anything. An Operations Manager does that on the Decisions page, with a documented approval, and only in the sandbox.",
                       "لا أستطيع اعتماد أو تطبيق أو رفض أو التراجع عن أي شيء. مدير التشغيل يقوم بذلك من صفحة القرارات باعتماد موثق وداخل الـ sandbox فقط.")
        elif intent == "clinical":
            answer = T("I cannot give clinical advice or discuss individual patients. I only explain the operational data of the hospital.",
                       "لا أستطيع تقديم نصيحة طبية أو مناقشة مرضى بعينهم. أشرح فقط البيانات التشغيلية للمستشفى.")
        elif intent == "glossary":
            key = next(k for k, rx in GLOSSARY_KEYS.items() if re.search(rx, message.lower()))
            en, ar = GLOSSARY[key]
            evidence = [self._ev("E1", T("Built-in glossary", "قاموس المصطلحات المدمج"), T(en, ar), "glossary", None)]
            answer = evidence[0]["text"] + " [E1]"
        elif intent == "unknown":
            answer = T("I could not match that to the data in this system. Ask about beds and ICU, the ER, staff, operating rooms, forecasts, agents' recommendations, decisions, data quality or policies.",
                       "لم أستطع ربط السؤال بالبيانات الموجودة في النظام. اسأل عن الأسرة والعناية المركزة أو الطوارئ أو الطاقم أو غرف العمليات أو التوقعات أو توصيات الوكلاء أو القرارات أو جودة البيانات أو السياسات.")
        else:
            evidence = self._gather(intent, unit, message, as_of, lang, decision_id, simulation_id, record)
            local = " ".join(f"{e['text']} [{e['id']}]" for e in evidence)
            answer = local or T("No data is available for that question at this moment.", "لا تتوفر بيانات لهذا السؤال في هذه اللحظة.")
            if evidence and intent not in ("transfer_result","sandbox_state","decision_impact","undo_preview","approval","nurse_policy","feasibility","peak_occupancy") and llm.config()["configured"]:
                result = self._ask_llm(user, message, history, evidence, lang, as_of, unit, require_all=intent in ("hospital_summary","occupancy","free_beds","shortages"))
                if result["answer"]:
                    answer, mode = result["answer"], "llm"
                else:
                    mode = "llm_fallback"
                    notes.append(result["note"])
                    validation_failures = result.get("validation_failures", [])
        if intent=="hospital_summary" and conversation.GREETING.search(conversation.normalized(message)):
            answer = T("Hi! ", "أهلًا! ") + answer
        out = {"answer": answer, "mode": mode, "intent": intent, "unit": unit, "evidence": evidence, "notes": notes,
               "validation_failures": validation_failures,
               "fallback": "template" if mode == "llm_fallback" else None,
               "suggestions": SUGGESTIONS[lang] if intent in ("unknown", "actions", "clinical","help") else [], "as_of": as_of.isoformat()}
        self._remember(user, role="user", text=message, intent=intent, unit=unit)
        self._remember(user, subject_id=record["id"] if record else None, awaiting_nurses=awaiting_nurses, simulation_id=simulation_id, decision_id=decision_id, selected_time=selected_time, as_of=as_of.isoformat(), awaiting_scenario=awaiting_scenario, role="assistant", text=answer, intent=intent, unit=unit,
                       selected_beds=selected_beds, chat_preview=chat_preview,
                       horizon=horizon, quantity=quantity if intent in ("what_if", "proposed_transfer", "transfer_options", "constraint_explanation") else None,
                       evidence=[{k:v for k,v in item.items() if k != "text"} for item in evidence], mode=mode, suggestions=out["suggestions"])
        return out

    # ── LLM path ──
    def _ask_llm(self, user: str, message: str, history: list[dict], evidence: list[dict], lang: str, as_of: datetime, unit: str | None, require_all=False) -> dict:
        by_id = {e["id"]: e["text"] for e in evidence}
        system = ("You answer questions for a hospital operations dashboard. Use ONLY the evidence sentences provided. Reply with ONLY JSON: "
                  '{"sentences":[{"text":"...","evidence":["E1"]}]} with at most 6 sentences. Every sentence must cite the evidence ids it uses, may only restate or combine them, '
                  "must not add facts or numbers, must not give clinical advice or assurances, and must not claim any action was taken. Use the conversation only to understand the question. "
                  f"Write in {'Arabic' if lang == 'ar' else 'English'}.")
        payload = json.dumps({"question": message, "selected_time": as_of.isoformat(), "unit": unit, "conversation": [{"role": h["role"], "text": h["text"][:300]} for h in history[-4:] if h.get("intent") != "identity"],
                              "evidence": [{"id": k, "text": v} for k, v in by_id.items()]}, ensure_ascii=False)
        try:
            text = asyncio.run(llm.completion(structured=True)(system, payload))
        except llm.LLMError as e:
            return {"answer": None, "note": f"llm_{e.category}"}
        except Exception:
            return {"answer": None, "note": "llm_error"}
        for attempt in range(2):
            items = parse_structured(text)
            sentences, failures = validate_structured_detailed(items, by_id, max_sentences=6, raw_response=text)
            if sentences and require_all and {eid for i in items for eid in i["evidence"]} != set(by_id):
                failures = [{"reason":"incomplete coverage of the operational summary"}]
            if sentences and not failures:
                break
            if attempt == 0:
                try:
                    text = asyncio.run(llm.completion(structured=True)(system + " Copy the evidence sentences accurately, citing each supplied ID. Return only the requested JSON.", payload))
                except llm.LLMError as exc:
                    return {"answer":None,"note":f"llm_{exc.category}"}
                except Exception:
                    break
        if not sentences or failures:
            llm.client._failed("fallback")
            safe = [{"index": f.get("index"), "claim": f.get("claim"), "reason": f["reason"], "evidence": f.get("evidence", [])}
                    for f in failures]
            for failure in safe:
                self.app.log(user, "llm.unsupported", validator="assistant_evidence_v1", **failure)
            return {"answer": None, "note": "llm_unsupported", "validation_failures": safe}
        return {"answer": " ".join(f"{s} [{', '.join(i['evidence'])}]" for s, i in zip(sentences, items)), "note": None}

    # ── evidence ──
    @staticmethod
    def _ev(id_: str, label: str, text: str, table: str, period: str | None) -> dict:
        return {"id": id_, "label": label, "text": text, "table": table, "period": period}

    def _gather(self, intent: str, unit: str | None, message: str, as_of: datetime, lang: str, decision_id=None, simulation_id=None, record=None) -> list[dict]:
        td, T = self.app.twin, (lambda en, ar: ar if lang == "ar" else en)
        items: list[tuple[str, str, str, str | None]] = []                    # label, text, table, period
        add = lambda label, text, table, period=None: items.append((label, text, table, period))
        def period(p):
            if p and p.get("from") and p.get("to") and p["from"] <= p["to"]:
                return f"{p['from']} – {p['to']}"
            return None

        no_history = T("There is no complete day of data before the selected time.",
                       "لا توجد بيانات يوم كامل قبل وقت العرض المحدد.")
        units = [unit] if unit else ["ER", "ICU", "WARD"]
        nm = {"ER": T("ER", "الطوارئ"), "ICU": T("ICU", "العناية المركزة"), "WARD": T("Ward", "القسم الداخلي")}
        if intent in ("free_beds", "occupancy", "staff", "nurse_policy", "beds"):
            units = [u for u,rx in UNITS.items() if re.search(rx, message, re.I)] or units
        if intent == "peak_occupancy":
            pools = td.snapshot(as_of).pools
            data = {u: pools[f"{u}:beds"] for u in nm if pools[f"{u}:beds"].total}
            for u in sorted(data, key=lambda name: data[name].committed / data[name].total, reverse=True):
                pool = data[u]
                pct = 100 * pool.committed / pool.total
                add(nm[u], T(f"{nm[u]} bed occupancy: {pct:.1f}% ({pool.committed}/{pool.total}).",
                             f"إشغال الأسرّة في {nm[u]}: {pct:.1f}٪ ({pool.committed}/{pool.total})."),
                    "beds, bed_stays", as_of.isoformat())
        elif intent == "nurse_policy":
            policies = {p["unit"]: p for p in self.app.policies()["nurse_ratio"]}
            for u in units:
                policy = policies.get(u)
                if not policy or policy["value"] is None:
                    text = T(f"{nm[u]} has no entered ratio.", f"لم تُدخل نسبة تمريض في {nm[u]}.")
                else:
                    value = policy["value"]
                    state = T("active in the simulation", "مفعّلة في المحاكاة") if policy["approved"] else T("draft", "مسودة")
                    text = T(f"{nm[u]}: {value:g} patients per nurse ({state}).", f"{nm[u]}: {value:g} مرضى لكل ممرض ({state}).")
                add(T("Simulation policy", "سياسة المحاكاة"), text, "nurse.max_patients_per_nurse")
        elif intent == "approval":
            approver = None
            if record and record["status"] in ("APPLIED", "ROLLED_BACK"):
                approver = record.get("approved_by") or (record.get("override_acknowledgment") or {}).get("actor")
                if not approver and record["status"] == "APPLIED":
                    approver = record.get("decided_by")
            text = (T(f"Transfer approved by {approver}.", f"وافق على النقل {approver}.") if approver else
                    T("I found no recorded approver for this transfer.", "لم أجد اسم صاحب الموافقة على هذا النقل في السجل."))
            add(T("Approval", "الموافقة"), text, "decision history", record.get("as_of") if record else None)
        elif intent=="hospital_summary":
            stamp=as_of.isoformat()
            warnings=[a for a in self.app._alerts_for(as_of)["alerts"] if a["severity"]!="info"]
            if warnings:
                first=warnings[0]
                add(T("Priority","الأولوية"),T(first["title"]+". "+first["detail"],first["title_ar"]+". "+first["detail_ar"]), "alerts",stamp)
            else:
                add(T("Priority","الأولوية"),T("The baseline has no active operational warning at this time.","في الوقت المختار مفيش تنبيه تشغيلي قائم محتاج تدخلك."),"alerts",stamp)
            pools=td.snapshot(as_of).pools
            census = "، ".join(f"{nm[u]} {pools[u+':beds'].committed}/{pools[u+':beds'].total}" for u in nm)
            add(T("Bed occupancy","إشغال الأسرّة"),T("Occupied / recorded beds: ","المشغول من الأسرّة المسجلة: ")+census, "beds, bed_stays",stamp)
        elif intent in ("decision_impact","undo_preview","sandbox_state"):
            sandbox=self.app.sandbox()
            states={"ROLLED_BACK":("rolled back","تم التراجع عنه"),"APPLIED":("applied in Sandbox","مطبّق داخل بيئة المحاكاة"),"PENDING":("pending","بانتظار الاعتماد"),"REJECTED":("rejected","مرفوض"),"SUPERSEDED":("superseded","استُبدل بقرار أحدث")}
            if record:
                state=T(*states.get(record["status"],(record["status"],record["status"])))
                audit=next((e for e in self.app.audit_tail() if e.get("detail",{}).get("decision")==record["id"] and e.get("action") in ("decision.rolled_back","decision.approved_and_applied_in_sandbox","decision.rejected")),None)
                add(T("Recorded transfer","قرار النقل المسجل"),T(f"The transfer is {state}.",f"قرار النقل المسجل: {state}."), "decision history"+(" / "+audit["action"] if audit else ""),record.get("decided_at") or record.get("as_of"))
            elif intent!="sandbox_state" or conversation.REFERENCE.search(conversation.normalized(message)):
                add(T("Decision history","سجل القرارات"),T("I could not find a matching saved transfer. Which transfer do you mean?","لم أجد قرار نقل مسجلًا مطابقًا. تقصد أي عملية نقل؟"),"decision history")
            if intent=="sandbox_state":
                caps=sandbox["capacities"]
                wanted=[u for u,rx in UNITS.items() if re.search(rx,message,re.I)] or list(caps)
                total=sum(caps[u] for u in wanted)
                parts="، ".join(f"{nm.get(u,u)} {caps[u]}" for u in wanted)
                number=len(sandbox["applied"])
                add(T("Sandbox","بيئة المحاكاة"),T(f"Current capacity: {parts}. Total {total} beds. Applied decisions: {number}.",f"السعة الحالية: {parts}. الإجمالي {total} سريرًا. عدد القرارات المطبقة حاليًا: {number}."),"current Sandbox")
            elif record and intent=="undo_preview":
                applied=sandbox["applied"]
                if not applied or applied[-1]["decision_id"]!=record["id"]:
                    text=T("Only the latest currently applied decision can be undone.","التراجع متاح لآخر قرار مطبّق حاليًا فقط.")
                else:
                    after=dict(sandbox["capacities"])
                    for action in applied[-1]["actions"]:
                        if action.get("pool","").endswith(":beds"):
                            after[action["pool"].split(":")[0]]-=action["delta"]
                    parts="، ".join(f"{nm.get(u,u)} {v}" for u,v in after.items() if sandbox["capacities"][u]!=v)
                    text=T("Undo would restore capacity to ","لو رجّعنا القرار، السعة هترجع إلى ")+parts+"."
                add(T("Undo preview","أثر التراجع"),text,"current Sandbox / recorded actions")
            elif record:
                review=(record.get("scenario_core") or {}).get("transfer_review") or {}
                qty=review.get("selected_beds",review.get("review_quantity"))
                opt=next((o for o in review.get("options",[]) if o["beds"]==qty),None)
                if opt:
                    for u,v in opt["units"].items():
                        wait=v.get("wait")
                        if wait:
                            add(nm.get(u,u),T(f"{u} mean bed wait: {wait['before']:.1f} → {wait['after']:.1f} min.",f"متوسط انتظار سرير في {nm.get(u,u)}: من {wait['before']:.1f} إلى {wait['after']:.1f} دقيقة."),"saved transfer comparison",record["as_of"])
                    dest=review["receiver"]
                    v=opt["units"][dest]
                    if v["shortage_before"] is not None and v["shortage_after"] is not None:
                        add(nm.get(dest,dest),T(f"{dest} shortage: {v['shortage_before']} → {v['shortage_after']} beds.",f"عجز {nm.get(dest,dest)}: من {v['shortage_before']} إلى {v['shortage_after']} أسرّة."),"saved transfer comparison",record["as_of"])
                    add(T("Hospital impact","الأثر على المستشفى"),review["summary"][lang]+T(" These are exploratory estimates without clinical validation."," دي تقديرات استكشافية لم يُتحقق منها سريريًا."),"saved transfer review",record["as_of"])
                else:
                    add(T("Comparison","المقارنة"),T("Comparable saved outcomes are unavailable for this transfer.","لا تتوفر نتائج محاكاة محفوظة قابلة للمقارنة لهذا النقل."),"decision history")
        elif intent in ("occupancy", "free_beds"):
            snapshot = td.snapshot(as_of)
            for u in units:
                pool = snapshot.pools[f"{u}:beds"]
                pct = round(100 * pool.committed / pool.total, 1) if pool.total else 0
                free = pool.total - pool.committed
                text = (T(f"{nm[u]} has {free} free beds.", f"عدد الأسرة الشاغرة في {nm[u]} هو {free}.")
                        if intent == "free_beds" else T(f"{nm[u]} occupancy is {pool.committed} of {pool.total} beds ({pct:g}%).",
                        f"إشغال {nm[u]} هو {pool.committed} من {pool.total} سريرًا ({pct:g}٪)."))
                add(nm[u], text, "observed beds and stays", as_of.isoformat())
        elif intent == "shortages":
            import math
            inputs = self.app._inputs(as_of, self.app.parse_scenario({}))
            available, missing = {}, []
            for u in nm:
                peak = inputs.forecast.peak(f"{u}:beds:demand", "upper")
                if peak is None:
                    missing.append(nm[u])
                else:
                    available[u] = max(0, math.ceil(peak - 1e-9) - inputs.twin.pools[f"{u}:beds"].total)
            maximum = max(available.values(), default=0)
            leaders = ", ".join(nm[u] for u in available if available[u] == maximum)
            if available:
                add(T("Next week", "الأسبوع القادم"), T(f"Largest projected shortage: {leaders}, {maximum} beds.", f"أكبر عجز متوقع: {leaders}، وعدد الأسرة {maximum}.") if maximum else T("No shortage in the available seven-day forecasts.", "لا يوجد عجز في التوقعات المتاحة للأيام السبعة."), "validated forecasts", as_of.isoformat())
            if missing:
                add(T("Unavailable", "غير متاح"), T("Forecast unavailable for ", "لا يتوفر توقع لقسم ") + ", ".join(missing), "validated forecasts", as_of.isoformat())
        elif intent == "feasibility":
            import math
            from .contracts import Proposal, PoolAdjustment
            from .arbitration import Arbitrator
            from .config import Settings
            matches = sorted((match.start(), u) for u, rx in UNITS.items() if (match := re.search(rx, message.lower())))
            quantity = conversation.bed_count(message) or 0
            if len(matches) != 2 or quantity <= 0:
                text = T("Which unit will donate one bed, and which unit will receive it?", "ما القسم المانح لسرير واحد وما القسم المستقبِل؟")
            else:
                donor, recipient = [u for _, u in matches]
                inputs = self.app._inputs(as_of, self.app.parse_scenario({}))
                pool = inputs.twin.pools[f"{donor}:beds"]
                peak = inputs.forecast.peak(f"{donor}:beds:demand", "upper")
                if peak is None or pool.total - quantity < max(pool.committed, math.ceil(peak - 1e-9)):
                    text = T("Donor headroom cannot be verified against occupancy and forecast demand.", "لا يمكن تأكيد وجود سعة فائضة في القسم المانح بعد احتساب الإشغال والطلب المتوقع.")
                else:
                    actions = (PoolAdjustment(pool.key, -quantity), PoolAdjustment(f"{recipient}:beds", quantity))
                    policies = asyncio.run(self.app.retriever().values([donor, recipient], as_of))
                    gate = Arbitrator(Settings()).resolve(inputs.twin, policies, (Proposal("check", "bed", "check", actions, ()),))
                    text = (T("Yes, one bed can move", "نعم، يمكن نقل سرير واحد") if quantity == 1 else T(f"Feasible transfer: {quantity} beds",f"النقل الممكن: {quantity} أسرّة")) if gate.accepted else T("Transfer blocked", "تعذر النقل")
                    text += f" ({nm[donor]} → {nm[recipient]})."
                    if gate.rejected:
                        from .messages import render
                        text += " " + " ".join(render(r, lang) for r in gate.rejected[0].reasons)
            add(T("Feasibility", "إمكانية النقل"), text, "sandbox and operational policies", as_of.isoformat())
        elif intent == "transfer_result":
            records = [r for r in self.app.store.records.values() if r.get("as_of") == as_of.isoformat() and r.get("status") in ("APPLIED", "ESCALATE", "ROLLED_BACK")]
            rec = max(records, key=lambda r: r.get("seq", 0), default={})
            if decision_id:
                selected = self.app.store.records.get(decision_id, {})
                rec = selected if selected.get("as_of") == as_of.isoformat() else {}
            elif simulation_id:
                rec = {}
                preview = self._selected_preview(simulation_id, as_of.isoformat())
                if preview:
                    rec = {"status": "PREVIEW", "scenario_core": preview.get("core"), "scenario": preview.get("scenario", {}),
                           "rejected": preview.get("decision", {}).get("rejected", [])}
            u = rec.get("scenario", {}).get("unit")
            row = (rec.get("scenario_core") or {}).get("bed_demand", {}).get(u, {})
            moved, left = row.get("verified_action_beds", 0), row.get("residual_shortfall_beds")
            if rec.get("status") == "ROLLED_BACK":
                text = T("That decision was undone.", "تم التراجع عن ذلك القرار.")
            elif left is None:
                text = T("No matching transfer result at the selected time.", "لا توجد نتيجة نقل مطابقة في الوقت المحدد.")
            else:
                text = T(f"{moved} beds moved to {nm[u]}. Remaining projected shortage: {left} beds.",
                         f"عدد الأسرة المنقولة إلى {nm[u]} هو {moved}. العجز المتوقع المتبقي: {left}.")
                if rec.get("status") in ("PENDING", "PREVIEW"):
                    text = T(f"The proposal would add {moved} beds to {nm[u]}, leaving a projected shortage of {left}. It has not been applied.",
                             f"الزيادة المقترحة في {nm[u]} هي {moved}، والعجز المتوقع بعدها {left}. لم يُطبّق الإجراء.")
                if rec.get("status") == "ESCALATE" or (rec.get("status") == "PREVIEW" and not moved):
                    reasons = self.app.view(rec["id"], lang)["rejected"] if rec.get("id") else rec.get("rejected", [])
                    text += " " + " ".join(str(s) for p in reasons for s in p["reasons"])
            if row.get("transfer_limit") and rec.get("status") != "ROLLED_BACK":
                text += " " + row["transfer_limit"][lang]
            flow = (rec.get("scenario_core") or {}).get("er_flow")
            if flow and rec.get("status") in ("APPLIED","PREVIEW","PENDING"):
                wait = flow["metrics"]["wait_min"]
                text += T(f" ER time to a bed in the exploratory replay: {wait['before']:.1f} to {wait['after']:.1f} min.",
                          f" زمن الحصول على سرير طوارئ في المحاكاة الاستكشافية: من {wait['before']:.1f} إلى {wait['after']:.1f} دقيقة.")
            review = (rec.get("scenario_core") or {}).get("transfer_review")
            if review and rec.get("status") != "ROLLED_BACK":
                text += "\n" + comparison_text(review, lang)
            add(T("Decision", "القرار"), text, "decision and sandbox", as_of.isoformat())
        elif intent == "surgeries_count":
            rows = td.t["surgeries"]
            start_dates = [r["planned_start"][:10] for r in rows if r.get("planned_start")]
            days = f"{min(start_dates)} – {max(start_dates)}" if start_dates else None
            add(T("Recorded surgery rows", "عدد العمليات المسجلة"),
                T(f"The surgeries.csv file contains {len(rows):,} recorded surgery rows (all statuses).",
                  f"يحتوي ملف surgeries.csv على {len(rows):,} سجل عملية جراحية بجميع الحالات."),
                "surgeries.csv", days)
        elif intent == "beds":
            cap = insights.capacity(td, as_of)
            for u in units:
                d = cap["units"][u]
                add(T(f"{u} beds", f"أسرة {nm[u]}"), T(f"{nm[u]}: {d['occupied_now']} of {d['beds_total']} {plural(d['beds_total'], 'bed')} {plural(d['occupied_now'], 'is', 'are')} occupied ({d['occupancy_now_pct']}%), with {d['nurses_on_shift']} {plural(d['nurses_on_shift'], 'nurse')} on shift.",
                    f"{nm[u]}: {d['occupied_now']} من {d['beds_total']} أسرة مشغولة ({d['occupancy_now_pct']}٪) مع {d['nurses_on_shift']} ممرض في الوردية."), "beds, bed_stays, staff_shifts", as_of.isoformat())
                if d["peak_forecast_upper_pct"] is not None:
                    add(T(f"{u} forecast", f"توقع {nm[u]}"), T(f"The point forecast peak for {nm[u]} over the next days is {d['peak_forecast_upper_pct']:.1f}% occupancy. A calibrated prediction interval is unavailable.",
                        f"ذروة التوقع النقطي لـ{nm[u]} خلال الأيام القادمة {d['peak_forecast_upper_pct']:.1f}٪ إشغال. فترة التوقع المعايرة غير متاحة."), "daily_metrics", None)
            unmet = self.app._alerts_for(as_of)["unmet"]
            incomplete = any(cap["units"][u]["peak_forecast_upper_pct"] is None for u in units)
            add(T("Capacity check", "فحص السعة"), (T("The agents found a shortfall: " + ", ".join(f"{k} {v}" for k, v in unmet.items()) + ".", "وجد الوكلاء عجزًا: " + "، ".join(f"{k} {v}" for k, v in unmet.items()) + ".") if unmet
                else T("Insufficient forecast data to rule out a shortfall.", "بيانات التوقع غير كافية لاستبعاد وجود عجز.") if incomplete
                else T("No bed shortfall is forecast at the baseline.", "لا يوجد عجز متوقع في الأسرة في الوضع الأساسي.")), "agents baseline run", as_of.isoformat())
        elif intent == "er":
            cap = insights.capacity(td, as_of)["units"]["ER"]
            f = cap["flow"]
            if any(not f[key] or f[key][-1] is None for key in ("wait_avg_history", "wait_p90_history", "arrivals_history")):
                reason = no_history if as_of.date().isoformat() <= td.first_day else T(
                    "ER waiting or arrival data is incomplete for the last day.",
                    "بيانات انتظار الطوارئ أو أعداد الوافدين غير مكتملة لليوم السابق.")
                return [self._ev("E1", T("ER waiting", "انتظار الطوارئ"), reason, "daily_metrics", as_of.isoformat())]
            add(T("ER waiting", "انتظار الطوارئ"), T(f"On the last complete day the ER averaged {f['wait_avg_history'][-1]} {plural(f['wait_avg_history'][-1], 'minute')} of waiting (90th percentile {f['wait_p90_history'][-1]}) with {int(f['arrivals_history'][-1])} arrivals.",
                f"في آخر يوم كامل بلغ متوسط الانتظار في الطوارئ {f['wait_avg_history'][-1]} دقيقة (النسبة المئوية ٩٠: {f['wait_p90_history'][-1]}) مع {int(f['arrivals_history'][-1])} وافدًا."), "daily_metrics", None)
            if f["visits_in_window"]:
                busiest = max(range(24), key=lambda h: f["arrivals_by_hour"][h])
                add(T("ER arrivals by hour", "الوافدون حسب الساعة"), T(f"Arrivals peak around {busiest:02d}:00, about {f['arrivals_by_hour'][busiest]} patients per hour on average.", f"تبلغ ذروة الوافدين قرابة الساعة {busiest:02d}:00 بمتوسط {f['arrivals_by_hour'][busiest]} مريض في الساعة."), "visits", period(f["window"]))
                add(T("ER outcomes", "نتائج الطوارئ"), T(f"{f['left_without_being_seen_pct']}% of ER visits ended with the patient leaving before being seen.", f"{f['left_without_being_seen_pct']}٪ من زيارات الطوارئ انتهت بمغادرة المريض قبل الفحص."), "visits", period(f["window"]))
        elif intent == "staff":
            s = insights.staff(td, as_of)
            on = {(x["unit"], x["kind"]): x["count"] for x in s["on_shift_now"]}
            for u in units:
                add(T(f"{u} staff", f"طاقم {nm[u]}"), T(f"{nm[u]} has {on.get((u, 'nurses'), 0)} {plural(on.get((u, 'nurses'), 0), 'nurse')} and {on.get((u, 'doctors'), 0)} {plural(on.get((u, 'doctors'), 0), 'doctor')} on shift at this moment.", f"في {nm[u]} {on.get((u, 'nurses'), 0)} ممرض و{on.get((u, 'doctors'), 0)} طبيب في الوردية في هذه اللحظة."), "staff_shifts", as_of.isoformat())
            if as_of.date().isoformat() > td.first_day and s["overtime_hours"]["values"][-1] is not None:
                add(T("Overtime", "العمل الإضافي"), T(f"Overtime on the last complete day was {s['overtime_hours']['values'][-1]} {plural(s['overtime_hours']['values'][-1], 'hour')}.", f"بلغ العمل الإضافي في آخر يوم كامل {s['overtime_hours']['values'][-1]} ساعة."), "daily_metrics", period(s["history_period"]))
            top = max(s["workload_by_unit"], key=lambda w: w["mean_pct"], default=None)
            if top and as_of.date().isoformat() > td.first_day:
                add(T("Workload", "الحمل"), T(f"The most loaded department by contracted hours is {top['unit']} at {top['mean_pct']}% on average; {top['at_or_above_90_pct']} staff are at 90% or more.", f"أكثر الأقسام حملًا بحسب الساعات التعاقدية هو {top['unit']} بمتوسط {top['mean_pct']}٪ ويوجد {top['at_or_above_90_pct']} من الطاقم عند ٩٠٪ أو أكثر."), "staff, staff_shifts", None)
        elif intent == "or":
            o = insights.operating_rooms(td, as_of)
            if as_of.date().isoformat() <= td.first_day:
                return [self._ev("E1", T("OR activity", "حركة العمليات"), no_history, "surgeries", as_of.isoformat())]
            if re.search(r"كام|كم |عدد|how many|count|number of", message, re.I) and re.search(r"تاخ|اتلغ|ملغا|الغيت|delay|cancel", conversation.normalized(message)):
                counts = o["status_counts"]
                total, delayed, cancelled = o["surgeries_in_window"], counts.get("DELAYED",0), counts.get("CANCELLED",0)
                window = period(o["history_period"])
                text = T(f"{window}: of {total} planned surgeries, {delayed} were delayed and {cancelled} cancelled.",
                         f"خلال الفترة {window} تأخرت {delayed} عملية وأُلغيت {cancelled} من أصل {total} عملية مخططة.")
                return [self._ev("E1", T("OR activity", "حركة العمليات"), text, "surgeries", window)]
            if not o["surgeries_in_window"]:
                add(T("OR rates", "معدلات العمليات"), T("No planned operations in this period to calculate rates.", "لا توجد عمليات مخططة خلال الفترة لحساب المعدلات."), "surgeries", period(o["history_period"]))
            else:
                add(T("OR rates", "معدلات العمليات"), T(f"Over the period {o['delay_rate_pct']}% of planned surgeries were delayed and {o['cancel_rate_pct']}% cancelled, with an expected margin of {o['cancelled_expected_margin_egp']:,.0f} EGP on the cancelled cases.",
                f"خلال الفترة تأخرت {o['delay_rate_pct']}٪ من العمليات المخططة وأُلغيت {o['cancel_rate_pct']}٪ بهامش متوقع {o['cancelled_expected_margin_egp']:,.0f} جنيه للحالات الملغاة."), "surgeries", period(o["history_period"]))
            if o["utilisation_history_pct"][-1] is not None:
                add(T("OR utilisation", "استخدام الغرف"), T(f"OR utilisation on the last complete day was {o['utilisation_history_pct'][-1]}%.", f"بلغ استخدام غرف العمليات في آخر يوم كامل {o['utilisation_history_pct'][-1]}٪."), "daily_metrics", None)
            add(T("Booked ahead", "المحجوز قادمًا"), T(f"{sum(o['upcoming']['bookings'])} {plural(sum(o['upcoming']['bookings']), 'surgery', 'surgeries')} {plural(sum(o['upcoming']['bookings']), 'is', 'are')} booked after this moment, {sum(o['upcoming']['movable_elective'])} of them elective.", f"يوجد {sum(o['upcoming']['bookings'])} عملية محجوزة بعد هذه اللحظة منها {sum(o['upcoming']['movable_elective'])} اختيارية."), "surgeries", None)
        elif intent == "forecast":
            f = insights.forecasts(td, as_of)
            wanted = {"ICU": "icu_occ", "WARD": "ward_occ", "ER": "er_wait"}.get(unit or "", None)
            missing = []
            for s in f["series"]:
                if wanted and s["key"] != wanted:
                    continue
                r = s["rolling"]
                chosen = s["selected_model"] or "weekday_mean"
                score = r["methods"].get(chosen, {})
                if score.get("mae") is None or score.get("wape") is None:
                    missing.append(s["title"])
                    continue
                add(T(s["title"], s["title"]), T(f"{s['title']}: over the rolling-origin validation window the selected method was {chosen.replace('_', ' ')} (MAE {score.get('mae')}, WAPE {score.get('wape')}). Trend-seasonal is used only when both beat weekday mean. No calibrated prediction interval is available.",
                    f"{s['title']}: خلال نافذة التحقق المتحرك كانت الطريقة المختارة {chosen.replace('_', ' ')} (متوسط الخطأ المطلق {score.get('mae')} وWAPE {score.get('wape')}). لا يُستخدم النموذج الموسمي إلا إذا تفوق في كليهما على متوسط يوم الأسبوع. فترة التوقع المعايرة غير متاحة."), s["table"], period(r["window"]))
            if missing:
                detail = " (" + ", ".join(missing) + ")" if items else ""
                add(T("Forecast accuracy", "دقة التوقعات"), T(
                    "Not enough validation data to report both MAE and WAPE" + detail + ".",
                    "بيانات التحقق غير كافية لعرض متوسط الخطأ المطلق وWAPE معًا" + detail + "."),
                    "daily_metrics", as_of.isoformat())
        elif intent in ("attention", "recommend"):
            al = self.app._alerts_for(as_of)
            if intent == "attention":
                for a in al["alerts"]:
                    if a["severity"] != "info":
                        add(T(a["source"], a["source"]), (a["title_ar"] + ". " + a["detail_ar"]) if lang == "ar" else (a["title"] + ". " + a["detail"]), "alerts", as_of.isoformat())
                if not items:
                    add(T("Alerts", "التنبيهات"), T("Nothing needs attention at this moment.", "لا شيء يحتاج انتباهك في هذه اللحظة."), "alerts", as_of.isoformat())
            else:
                d = al["baseline"]
                add(T("Agents", "الوكلاء"), T(f"At the baseline the agents proposed {d['accepted']} {plural(d['accepted'], 'action')} that {plural(d['accepted'], 'passes', 'pass')} every hard constraint and {d['rejected']} that {plural(d['rejected'], 'was', 'were')} rejected.", f"في الوضع الأساسي اقترح الوكلاء {d['accepted']} إجراء يجتاز كل القيود الصارمة ورُفض {d['rejected']}."), "agents baseline run", as_of.isoformat())
                for r in al["recommendations"][:3]:
                    add(T(r["agent"], r["agent"]), T(f"The {r['agent']} agent proposes: {r['summary']}.", f"يقترح وكيل {r['agent']}: {r['summary']}."), "agents baseline run", as_of.isoformat())
        elif intent == "decisions":
            ds = self.app.decisions()
            from collections import Counter
            c = Counter(d["status"] for d in ds)
            add(T("Decisions", "القرارات"), T("Stored decisions: " + (", ".join(f"{n} {k.lower().replace('_', ' ')}" for k, n in c.items()) or "none") + f". The sandbox holds {len(self.app.applied)} applied {plural(len(self.app.applied), 'decision')}.",
                "القرارات المحفوظة: " + ("، ".join(f"{n} {k}" for k, n in c.items()) or "لا شيء") + f". يحتوي الـ sandbox على {len(self.app.applied)} قرار مطبق."), "decisions store", None)
        elif intent == "quality":
            q = self.app.quality()
            add(T("Data quality", "جودة البيانات"), T(f"Data checks: {q['summary'].get('pass', 0)} passed, {q['summary'].get('warn', 0)} to watch, {q['summary'].get('fail', 0)} failed. The data is a synthetic demo pack.",
                f"فحوص البيانات: {q['summary'].get('pass', 0)} ناجح و{q['summary'].get('warn', 0)} للمتابعة و{q['summary'].get('fail', 0)} فاشل. البيانات حزمة تجريبية اصطناعية."), "data/*.csv", period(q["period"]))
            live = llm.status()["state"] == "responding"
            add(T("LLM", "النموذج اللغوي"), T(
                "The last live inference succeeded." if live else "Live inference is unconfirmed. Local answers are available.",
                "آخر استجابة حية نجحت." if live else "لم يتأكد نجاح الاستجابة الحية. تتوفر إجابات محلية."), "system", None)
        elif intent == "sources":
            k = self.app.knowledge({"q": [message]})
            for i, p in enumerate(k["passages"][:3], 1):
                add(p["source"], p["text"][:280], "policy corpus", None)
            if not items:
                add(T("Sources", "المصادر"), T("No passage in the policy corpus matches that question.", "لا يوجد مقطع في مكتبة السياسات يطابق هذا السؤال."), "policy corpus", None)
        return [self._ev(f"E{i}", label, text, table, per) for i, (label, text, table, per) in enumerate(items, 1)]
