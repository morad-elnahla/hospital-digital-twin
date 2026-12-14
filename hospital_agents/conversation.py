"""Resolve operational questions and their referents before retrieving evidence."""
import re


def normalized(text):
    text = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", text.casefold())
    return text.translate(str.maketrans("أإآ٠١٢٣٤٥٦٧٨٩", "ااا0123456789"))


PERCENT = re.compile(r"((?:[+−-]\s*)?\d+(?:[.٫]\d+)?)\s*(?:[%٪]|per\s*cent\b|في\s*(?:المية|الميه|المائة)|بالمية|بالميه)")
DECREASE = re.compile(
    r"\b(?:decreas\w*|reduc\w*|falls?|drops?|fell|fewer|down|lower\w*|declin\w*|"
    r"[وف]?(?:قل|يقل|قلت|يقلل|قللنا|نقلل|تقليل|اقل|نقص|نقصت|ينقص|نقصنا|"
    r"انخفض|انخفضت|ينخفض|انخفاض|تراجع|هبط|خفضنا|خفض|تخفيض))\b"
)
TRANSFER_WORDS = re.compile(r"نقل|تحويل|حولنا|بدائل|خيارات|transfer|alternatives?|bed move|moving beds")
BED_COUNT = re.compile(r"(\d+)\s*[- ]*(?:اسر|سرير|beds?)")
NO_TRANSFER = re.compile(
    r"(?:م(?:ا)?\s*(?:نقلنا|ننقل|نقل|حولنا|حركنا)ش|(?:بدون|من غير|عدم)\s+(?:ما\s+)?(?:نقل|ننقل|تحويل)|"
    r"(?:لم|لن)\s+ننقل|(?:صفر|ولا)\s+(?:سرير|اسر)|"
    r"\b(?:no|zero|without)\s+(?:transfers?\b|moving beds|transferring beds)|"
    r"\b(?:move|transfer)\s+(?:no|zero)\s+beds?\b|(?:^|\bwhat about )zero beds?\b|"
    r"\b(?:do not|don['’]t|didn['’]t|not)\s+(?:move|transfer)\b|\b(?:move|transfer)\s+(?:nothing|none)\b)"
)


def demand_scale(text):
    """Only modifiers of the demand percentage determine its sign."""
    m = normalized(text)
    percentages = list(PERCENT.finditer(m))
    if not percentages:
        return 2.0 if re.search(r"\bdouble[ds]?\b|ضعف|تضاعف", m) else None
    if len(percentages) != 1:
        return None  # Ask for one scenario instead of combining unrelated percentages.
    pct = percentages[0]
    number = "".join(pct[1].split()).replace("٫", ".").replace("−", "-")
    change = float(number)
    clause = re.split(r"[,،;؛؟?!\n]", m[:pct.start()])[-1]
    if not number.startswith(("+", "-")) and (DECREASE.search(clause) or re.match(
            r"\s*(?:less\b|lower\b|decrease\b|اقل\b|انخفاض\b)", m[pct.end():])):
        change = -change
    return (100 + change) / 100


def bed_count(text):
    m = normalized(text)
    choice = re.split(r"\b(?:بدل|instead of)\b", m, maxsplit=1)
    if len(choice) == 2 and (new_count := bed_count(choice[0])) is not None:
        return new_count
    if NO_TRANSFER.search(m):
        return 0
    if match := BED_COUNT.search(m):
        return int(match[1])
    if re.search(r"\b(?:سريرين|سريران|two beds)\b", m):
        return 2
    if re.search(r"\b(?:سرير(?:ا)? واحد(?:ا)?|one bed|a bed|this bed|that bed|السرير ده|نقل سرير|ننقل سرير|نقلنا سرير)\b", m):
        return 1
    return None


def matching_applied(records, applied, preview):
    """Find the review that established this scenario's current Sandbox capacity."""
    scenario = preview["scenario"]
    for decision_id, _ in reversed(applied):
        record = records.get(decision_id)
        if not record or record["status"] != "APPLIED" or record["as_of"] != preview["as_of"]:
            continue
        saved = record["scenario"]
        if any(saved.get(k) != scenario.get(k) for k in ("unit", "demand_multiplier", "horizon", "seed")):
            continue
        if (saved.get("interventions") or []) != (scenario.get("interventions") or []):
            continue
        review = (record.get("scenario_core") or {}).get("transfer_review")
        if review and review.get("options") and review.get("receiver") == scenario["unit"]:
            return record
    return None


def is_unit_followup(text, unit_pattern):
    """An isolated department name can take the metric from the previous turn."""
    remainder = re.sub(unit_pattern, "", text).strip(" ?!؟،,.")
    return bool(re.fullmatch(
        r"(?:(?:طب|طيب)\s*)?و?(?:بالنسبة\s*ل?|عن\s+|في\s+)?(?:القسم\s+)?(?:ال)?(?:\s*المركز[ةه])?"
        r"|(?:(?:and|what about|how about)\s*)?(?:the\s*)?(?:now)?", remainder))


GREETING = re.compile(r"^(?:hi\b|hello\b|hey\b|اهلا|مرحبا|ازيك|السلام عليكم|صباح الخير|مساء الخير)")
REFERENCE = re.compile(r"قرار|نقل|حولنا|تحويل|transfer|decision|bed move")
BENEFIT = re.compile(r"كسب|خسر|مكسب|خسار|فايد|فائد|ضرر|اضرار|اثر|تاثير|استفاد|استفد|استفادت|اتضر|كويس|مفيد|تقييم|benefit|harm|gain|lose|lost|trade.?off|worth|impact|help or hurt")
STATE = re.compile(r"اتطبق|متطبق|اتلغي|اتلغى|الغاؤه|تطبيقه|تفعيله|تنفيذه|بعد التراجع|ما زال سار|لسه شغال|still active|still in effect|(?:was|is|did|has).*(?:applied|apply|undone|rolled back|reversed)")
UNDO_PREVIEW = re.compile(r"(?:لو|اذا|if).*(?:رجعناه|تراجعنا|الغينا|undo|roll.?back|reverse)")
SUMMARY = re.compile(
    r"طمني|محتاج.{0,10}تدخل|تحتاج.{0,12}تدخل|الدنيا ماشي[ةه]|(?:وضع|حال|احوال|اخبار) المستشف[ىي]|"
    r"ملخص.{0,20}(?:المستشف[ىي]|لليوم)|المستشف[ىي] (?:عامل[ةه] ايه|اخبارها ايه)|"
    r"hospital (?:summary|status|overview|doing)|how (?:is|are) (?:the hospital|things)|give me (?:an )?overview"
)
CAPACITY = re.compile(r"سع[ةه]|capacity|اجمالي.*(?:اسر|سرير)|(?:total|how many).*beds|(?:كام|عدد).*(?:اسر|سرير)")
FOLLOWUP = re.compile(r"^(?:طب\s*|طيب\s*|و\s*|and\s*)*(?:ليه|لماذا|القرار ده|هذا القرار|why|why so|that decision|what about it)[؟?!.\s]*$")
LATEST = re.compile(r"اخر|احدث|latest|last|most recent")


def operational_intent(message, last):
    m = normalized(message)
    context = last and last.get("intent") in {"decision_impact", "undo_preview", "sandbox_state", "transfer_result"}
    # A demand scenario may mention transfers and their impact in a second clause.
    if re.search(r"(?:لو|اذا|if).*(?:طلب|demand|arrivals|الطلب)",m):
        return None
    if UNDO_PREVIEW.search(m):
        return "undo_preview"
    if (REFERENCE.search(m) or context) and BENEFIT.search(m):
        return "decision_impact"
    if context and FOLLOWUP.fullmatch(m):
        return "decision_impact"
    if re.search(r"(?:تم|جرى|سبق)\s+(?:اعتماد|تطبيق|الغاء|تنفيذ)|(?:هل|was|is|did).*(?:معتمد|approved|rejected)",m) and REFERENCE.search(m):
        return "sandbox_state"
    if REFERENCE.search(m) and re.search(r"بعد (?:الغاء|تطبيق|اعتماد)|after (?:undo|rollback|approval|rejection)|(?:why|when|who|explain|امتى|متي|متى|مين|ليه|لماذا|هل).*(?:approved|rejected|undone|اترفض|اتقبل|اعتمد|رفض|الغاء)",m):
        return "sandbox_state"
    if STATE.search(m) or (CAPACITY.search(m) and re.search(r"sandbox|دلوقتي|حاليا|بعد|current|now",m)
                           and not re.search(r"free|vacant|empty|available|occupied|شاغر|فاضي|فاضى|متاح|مشغول",m)):
        return "sandbox_state"
    if SUMMARY.search(m):
        return "hospital_summary"
    return None


def asks_for_history(message):
    m = normalized(message)
    return bool(re.search(r"قرار|قرارات|decision|sandbox",m) and re.search(r"how many|count|list|history|show|saved|stored|pending|decisions$|كام|عدد|اعرض|سجل|قائمه|قائمة|محفوظ|معلق", m))


def transfer_record(records, message, selected_id, history_id, as_of=None):
    m = normalized(message)
    amount = bed_count(m)
    def transferred(record):
        return sum(-a["delta"] for p in record.get("accepted",()) for a in p.get("actions",())
                   if a.get("pool","").endswith(":beds") and a.get("delta",0)<0)
    def matches(record):
        qty = transferred(record)
        return qty and (amount is None or qty == amount)
    if not LATEST.search(m):
        for ref in (history_id, selected_id):
            if ref and ref in records and matches(records[ref]):
                return records[ref]
        if selected_id and not amount:
            return None
    candidates = [r for r in records.values() if matches(r) and (
        not as_of or r.get("as_of") == as_of or LATEST.search(m))]
    if re.search(r"نقلنا|لما حولنا|we (?:moved|transferred)",m):
        candidates = [r for r in candidates if r["status"] in ("APPLIED","ROLLED_BACK")]
    return max(candidates, key=lambda r:r.get("seq",0), default=None)
