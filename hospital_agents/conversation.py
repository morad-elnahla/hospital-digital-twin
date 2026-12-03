"""Resolve operational questions and their referents before retrieving evidence."""
import re


def normalized(text):
    text = re.sub(r"[\u064b-\u065f\u0670\u0640]", "", text.casefold())
    return text.translate(str.maketrans("أإآ٠١٢٣٤٥٦٧٨٩", "ااا0123456789"))


GREETING = re.compile(r"^(?:hi\b|hello\b|hey\b|اهلا|مرحبا|ازيك|السلام عليكم|صباح الخير|مساء الخير)")
REFERENCE = re.compile(r"قرار|نقل|حولنا|تحويل|transfer|decision|bed move")
BENEFIT = re.compile(r"كسب|خسر|مكسب|خسار|فايد|فائد|ضرر|اضرار|اثر|تاثير|استفاد|استفد|استفادت|اتضر|كويس|مفيد|تقييم|benefit|harm|gain|lose|lost|trade.?off|worth|impact|help or hurt")
STATE = re.compile(r"اتطبق|متطبق|اتلغي|اتلغى|الغاؤه|تطبيقه|تفعيله|تنفيذه|بعد التراجع|ما زال سار|لسه شغال|still active|still in effect|(?:was|is|did|has).*(?:applied|apply|undone|rolled back|reversed)")
UNDO_PREVIEW = re.compile(r"(?:لو|اذا|if).*(?:رجعناه|تراجعنا|الغينا|undo|roll.?back|reverse)")
SUMMARY = re.compile(r"طمني|محتاج.{0,10}تدخل|تحتاج.{0,12}تدخل|الدنيا ماشيه|الدنيا ماشية|وضع المستشفى|حال المستشفى|احوال المستشفى|hospital (?:summary|status|overview|doing)|how (?:is|are) (?:the hospital|things)|give me (?:an )?overview")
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
                           and not re.search(r"free|vacant|شاغر|فاضي",m)):
        return "sandbox_state"
    if SUMMARY.search(m):
        return "hospital_summary"
    return None


def asks_for_history(message):
    m = normalized(message)
    return bool(re.search(r"قرار|قرارات|decision|sandbox",m) and re.search(r"how many|count|list|history|show|saved|stored|pending|decisions$|كام|عدد|اعرض|سجل|قائمه|قائمة|محفوظ|معلق", m))


def transfer_record(records, message, selected_id, history_id):
    m = normalized(message)
    amount = re.search(r"(\d+)\s*[- ]*(?:اسر|سرير|beds?)",m)
    def transferred(record):
        return sum(-a["delta"] for p in record.get("accepted",()) for a in p.get("actions",())
                   if a.get("pool","").endswith(":beds") and a.get("delta",0)<0)
    def matches(record):
        qty = transferred(record)
        return qty and (not amount or qty==int(amount[1]))
    if not LATEST.search(m):
        for ref in (history_id, selected_id):
            if ref and ref in records and matches(records[ref]):
                return records[ref]
        if selected_id and not amount:
            return None
    candidates = [r for r in records.values() if matches(r)]
    if re.search(r"نقلنا|لما حولنا|we (?:moved|transferred)",m):
        candidates = [r for r in candidates if r["status"] in ("APPLIED","ROLLED_BACK")]
    return max(candidates, key=lambda r:r.get("seq",0), default=None)
