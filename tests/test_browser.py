"""Real-browser checks (Chromium via Playwright). Skipped when Playwright or a browser is not installed.
They catch what the fake-DOM test cannot: layout, overflow, console errors, RTL placement and chart interaction."""
import json
import re
import shutil
import tempfile
import threading
import unittest
import urllib.request
from pathlib import Path

ROOT = Path(__file__).parent.parent
import sys  # noqa: E402

sys.path.insert(0, str(ROOT))
import app as A  # noqa: E402
import hospital_agents.auth as _auth  # noqa: E402

_auth.ITERATIONS = 2000

try:
    from playwright.sync_api import expect, sync_playwright
    with sync_playwright() as _p:
        _p.chromium.launch().close()
    AVAILABLE = True
except Exception:                                                     # noqa: BLE001 - any failure means "no browser here"
    import os
    if os.environ.get("HDT_REQUIRE_CHROMIUM") == "1":
        raise RuntimeError("Release validation requires Playwright Chromium")
    AVAILABLE = False

PAGES = ["overview", "alerts", "beds", "er", "staff", "or", "forecast", "agents", "simulator", "decisions", "assistant", "sources", "system"]


@unittest.skipUnless(AVAILABLE, "Playwright with Chromium is not installed")
class Browser(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from unittest.mock import patch
        import os
        cls.offline = patch.dict(os.environ, {"GROQ_API_KEY": ""})
        cls.offline.start()
        cls.tmp = Path(tempfile.mkdtemp())
        cls.remote = None
        if os.environ.get("HDT_QA_POSTGRES_URL"):
            from scripts.verify_postgres import isolated_database
            from hospital_agents.pg_backend import RemoteState
            url, _ = isolated_database()
            cls.remote = RemoteState(url)
            A.Handler.app = A.App(ROOT / "data", remote=cls.remote)
            cls.srv = A.UvicornTestServer(A.Handler.app, "127.0.0.1", 0)
        else:
            (cls.tmp / "rt").mkdir()
            shutil.copy2(ROOT / "runtime/hdt.sqlite", cls.tmp / "rt/hdt.sqlite")
            cls.srv = A.make_server(ROOT / "data", 0, runtime=cls.tmp / "rt", policy_dir=cls.tmp / "pol")
        cls.port = cls.srv.server_address[1]
        threading.Thread(target=cls.srv.serve_forever, daemon=True).start()
        A.Handler.app.auth.create_user("manager", "browser-pass-1", "operations_manager")
        cls.pw = sync_playwright().start()
        cls.browser = cls.pw.chromium.launch()

    @classmethod
    def tearDownClass(cls):
        cls.offline.stop()
        cls.browser.close()
        cls.pw.stop()
        cls.srv.shutdown()
        cls.srv.server_close()
        if cls.remote:
            cls.remote.close()
        import gc
        gc.collect()
        shutil.rmtree(cls.tmp)

    def open(self, width, lang):
        ctx = self.browser.new_context(viewport={"width": width, "height": 900})
        ctx.add_init_script(f"localStorage.setItem('lang','{lang}')")
        page, errors = ctx.new_page(), []
        page.on("requestfailed", lambda req: errors.append(f"{req.method} {req.url}: {req.failure}")
                if "/api/" in req.url and "ABORTED" not in str(req.failure) else None)
        page.on("pageerror", lambda e: errors.append(str(e)))
        def console_message(message):
            if message.type != "error":
                return
            url = message.location.get("url", "")
            if "401" in message.text and url.endswith("/api/me"):
                return  # initial unauthenticated session probe
            if (self._testMethodName == "test_forecast_loading_retry_and_date_tooltip"
                    and "/api/forecasts" in url and "503" in message.text):
                return  # response deliberately injected by this retry test
            errors.append(message.text)
        page.on("console", console_message)
        page.goto(f"http://127.0.0.1:{self.port}/#/overview")
        page.set_default_timeout(90000)
        page.locator('[autocomplete=username]').fill("manager")
        page.locator('[autocomplete=current-password]').fill("browser-pass-1")
        page.locator('[autocomplete=current-password]').press("Enter")
        page.locator("header input[type=datetime-local]").wait_for()
        self.addCleanup(ctx.close)
        self.addCleanup(lambda: self.assertFalse(errors, errors))
        return page, errors

    def visit(self, page, name):
        page.evaluate("(name) => location.hash = '#/' + name", name)
        page.wait_for_url("**/#/" + name)
        page.locator("main h1").first.wait_for()

    def scenario(self, page):
        self.visit(page, "simulator")
        page.locator("main select").first.select_option("WARD")
        mult = page.locator('main input[step="0.01"][type=number]')
        mult.fill("1.5")
        mult.press("Tab")
        with page.expect_response(lambda r: r.url.endswith("/api/simulate"), timeout=90000) as preview:
            page.get_by_role("button", name=re.compile(r"^Run preview(?: again)?$")).click()
        self.assertEqual(preview.value.status, 200, preview.value.text()[:500])
        page.locator("main section[aria-live]").wait_for()
        return preview.value.json()

    def ask(self, page, question):
        box = page.locator("main form input")
        box.fill(question)
        with page.expect_response(lambda r: r.url.endswith("/api/assistant") and r.request.method == "POST") as event:
            box.press("Enter")
        result = event.value.json()
        page.get_by_text(result["answer"], exact=True).last.wait_for()
        return result["answer"]

    def test_a_overview_and_layout(self):
        for lang in ("en", "ar"):
            page, errors = self.open(390, lang)
            self.visit(page, "overview")
            expect(page.get_by_role("button", name="Play" if lang == "en" else "تشغيل", exact=True)).to_have_count(0)
            page.get_by_text("No bed transfer is needed for units with available forecasts." if lang == "en" else "لا حاجة لنقل الأسرة في الأقسام التي تتوفر لها توقعات.", exact=True).wait_for()
            for name in ("overview", "staff", "or"):
                self.visit(page, name)
                page.locator("main h3").first.wait_for()
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth - innerWidth"), 1, (lang, name))
            self.assertFalse(errors)

    def set_transfer_policies(self, page, ward_ratio):
        # Use the same transaction and refresh boundary as a manager saving a policy.
        token = page.evaluate("sessionStorage.getItem('hdt_token')")
        headers = {"Authorization": f"Bearer {token}"}
        url = f"http://127.0.0.1:{self.port}/api/policies"
        for body in ({"unit": "WARD", "value": ward_ratio}, {"unit": "ER", "value": 4},
                     {"unit": "ER", "approve": True}):
            response = page.request.post(url, headers=headers, data=body)
            self.assertEqual(response.status, 200, response.text())
        response = page.request.get(url, headers=headers)
        self.assertEqual(response.status, 200, response.text())
        policies = response.json()
        approved = {row["unit"]: row["value"] for row in policies["nurse_ratio"] if row["approved"]}
        self.assertEqual((approved.get("WARD"), approved.get("ER")), (ward_ratio, 4))
        return policies["fingerprint"]

    def tearDown(self):
        from hospital_agents.auth import Principal
        app = A.Handler.app
        while app.applied:
            app.rollback({"decision_id":app.applied[-1][0]}, Principal("manager", "operations_manager"))

    def test_occupancy_banner(self):
        page, _ = self.open(390, "ar")
        def capacity(route):
            data = route.fetch().json()
            data["units"]["ER"].update(occupied_now=17, beds_total=20)
            data["units"]["ICU"].update(occupied_now=9, beds_total=10)
            route.fulfill(json=data)
        page.route("**/api/capacity?*", capacity)
        page.reload()
        banner = page.locator('[role="alert"] a[href*="capacity"]')
        expect(banner).to_contain_text("العناية المركزة 90.0%", timeout=30000)
        expect(banner).not_to_contain_text("الطوارئ")
        banner.click()
        page.wait_for_url("**/#/capacity")

    def test_demo_tools(self):
        page, _ = self.open(1366, "en")
        page.get_by_role("button", name="Dismiss guide").click()
        with page.expect_download() as report:
            page.get_by_role("button", name="Download daily PDF").click()
        self.assertTrue(report.value.path().read_bytes().startswith(b"%PDF-"))
        page.reload()
        page.get_by_role("button", name="Download daily PDF").wait_for()
        expect(page.get_by_role("button", name="Dismiss guide")).to_have_count(0)
        self.visit(page, "assistant")
        for label, intent in (("ER bed demand +30%", "what_if"), ("Ward demand +50%", "what_if"),
                              ("OR delays", "or"), ("ICU occupancy", "occupancy")):
            with page.expect_response(lambda r: r.url.endswith("/api/assistant") and r.request.method == "POST") as event:
                page.get_by_role("button", name=label, exact=True).click()
            result = event.value.json()
            self.assertEqual(result["intent"], intent)
            self.assertTrue(result["evidence"])
            page.get_by_text(result["answer"], exact=True).last.wait_for()
        self.assertIn("ER ×1.3", self.ask(page, "زيادة ضغط الطوارئ ٣٠٪"))

    def test_b_transfer(self):
        page, _ = self.open(1366, "en")
        fingerprint = self.set_transfer_policies(page, 8)
        self.assertEqual(self.scenario(page)["policy_fp"][:12], fingerprint)
        result = page.locator("main section[aria-live]").first
        for quantity, er, ward in ((0,34,826),(1,53,654),(2,90,509),(3,180,388)):
            result.get_by_role("button",name=str(quantity),exact=True).click()
            self.assertIn(f"34 → {er}",result.inner_text())
            self.assertIn(f"826 → {ward}",result.inner_text())
            self.assertIn(f"Remaining projected shortage · {9-quantity}",result.inner_text())
            if quantity:
                self.assertIn("Longer wait or queue in ER",result.inner_text())
        self.assertIn("Agents withheld a recommendation",result.inner_text())
        result.locator("summary").click()
        self.assertIn("Peak queue",result.inner_text())
        page.get_by_role("button", name="Create decision for approval").click()
        approve=page.get_by_role("button",name="Approve and apply")
        approve.wait_for()
        self.assertTrue(approve.is_disabled())
        self.assertIn("36 → 39",result.inner_text())
        page.get_by_role("checkbox",name="I acknowledge the risks",exact=False).check()
        approve.click()
        for reload_page in (False,True):
            if reload_page:
                page.reload()
            page.get_by_text("Applied in Sandbox",exact=True).first.wait_for()
            self.assertIn("12 → 9",result.inner_text())
            self.assertIn("Remaining projected shortage · 6",result.inner_text())
        # Room icons show observed bed IDs. A Sandbox transfer only changes unit capacity.
        page.evaluate("location.hash = '#/'")
        page.get_by_text("Historical capacity", exact=True).wait_for()

        for unit, prefix, total, occupied in (("Ward", "WARD", 36, 26), ("ER", "ER", 12, 3)):
            page.locator("main button.min-w-40").filter(has_text="· " + unit).first.press("Enter")
            icons = page.locator(f'main [role=button][title^="BED-{prefix}-"]')
            icons.first.wait_for()
            self.assertEqual(icons.count(), total)
            if prefix == "WARD":
                for index, count in enumerate((6,6,6,5,1,2)):
                    room = icons.nth(6*index).locator("xpath=ancestor::button[1]")
                    self.assertIn(f"{count}/6", room.inner_text())
                    self.assertEqual(room.locator('[aria-label*="Occupied" i]').count(),count)
                    room.press("Enter")
                    details=page.locator("main details").filter(has=page.locator("summary",has_text="View details"))
                    details.locator("summary").press("Enter")
                    self.assertEqual(details.locator("li").count(),6)
            page.get_by_text(f"{occupied}/{total}", exact=True).first.wait_for()
            page.get_by_role("button", name="Reset view", exact=True).press("Enter")
        self.visit(page, "assistant")
        self.assertIn("Remaining projected shortage: 6", self.ask(page, "Did that transfer cover the shortage?"))
        answer = self.ask(page, "Compare transfer options")
        self.assertIn("No transfer recommended", answer)
        for quantity in range(4):
            self.assertIn(f"{quantity} {'bed' if quantity == 1 else 'beds'} ·", answer)
        arabic, _ = self.open(1366, "ar")
        self.visit(arabic, "assistant")
        self.assertIn("العجز المتوقع المتبقي: 6", self.ask(arabic, "هل غطى ذلك النقل العجز؟"))
        question = "لو زاد طلب القسم الداخلي 50% لمدة أسبوع، إيه تأثير نقل 3 أسرّة على الطوارئ والانتظار؟ وإيه البدائل المتاحة؟"
        response = self.ask(arabic, question)
        for value in ("WARD ×1.5", "تشمل بالفعل نقل 3", "العجز المتبقي 6", "33.7", "179.7", "826.1", "388.1"):
            self.assertIn(value, response)
        self.assertIn("خيار نقل سريرين", self.ask(arabic, "طب ولو نقلنا سريرين بدل ٣ أسرّة؟"))
        queues = self.ask(arabic, "طب والطوابير؟")
        self.assertIn("ذروة الطابور", queues)
        self.assertIn("خيار نقل سريرين", queues)
        self.assertIn("manager", self.ask(arabic, "مين وافق على النقل؟"))
        self.assertIn("WARD ×0.8", self.ask(arabic, "لو قل طلب الداخلي ٢٠٪؟"))
        self.assertNotIn("179.7", self.ask(arabic, "لو زاد طلب الداخلي ٢٠٪، إيه تأثير نقل 3 أسرّة؟"))
        arabic.reload()
        arabic.locator("main form input").wait_for()
        arabic.get_by_text(response, exact=True).last.wait_for()
        self.assertIn("saved transfer comparison", arabic.locator("main").text_content())
        summary = self.ask(arabic,"إزيك يا مساعد؟ طمني على المستشفى كده، الدنيا ماشية إزاي وفيه حاجة محتاجة تدخلي؟")
        self.assertIn("أهلًا",summary)
        self.assertIn("3/12",summary)
        self.assertIn("26/36",summary)
        for question in ("طب قولي، إحنا كسبنا إيه وخسرنا إيه لما نقلنا الـ3 أسرّة؟ وهل القرار ده كويس للمستشفى كلها ولا لأ؟","طب وليه؟","ما أثر قرار التحويل على المستشفى؟","What did we gain from the transfer?"):
            analysis=self.ask(arabic,question)
            for value in ("33.7","179.7","826.1","388.1","من 9 إلى 6","استكشافية","لا تتوفر أولوية"):
                self.assertIn(value,analysis)
        self.assertIn("بيئة المحاكاة",self.ask(arabic,"آخر قرار نقل 3 أسرّة اتطبق ولا لأ؟"))
        reversal=self.ask(arabic,"ولو رجعناه؟")
        for number in ("12","36"):
            self.assertIn(number,reversal)
        self.assertIn("لا أستطيع",self.ask(arabic,"تراجع عن القرار دلوقتي"))
        current=self.ask(arabic,"كام إجمالي الأسرّة حاليًا في الـSandbox؟")
        caps=A.Handler.app.sandbox()["capacities"]
        self.assertEqual((caps["ER"],caps["WARD"]),(9,39))
        self.assertIn(f"الإجمالي {sum(caps.values())}",current)
        self.assertIn("الطوارئ 9",current)
        self.assertIn("القسم الداخلي 39",current)
        # The Oct 17 transfer is applied. A new preview on Oct 14 must never use
        # its results, even when the assistant has a recent decision in history.
        self.visit(arabic, "simulator")
        arabic.locator("header input[type=datetime-local]").fill("2026-10-14T08:00")
        arabic.locator('main input[type=number][max="30"]').fill("1")
        arabic.locator("main select").first.select_option("WARD")
        mult = arabic.locator('main input[step="0.01"][type=number]')
        mult.fill("1.5")
        mult.press("Tab")
        with arabic.expect_response(lambda r: r.url.endswith("/api/simulate")) as run:
            arabic.get_by_role("button", name="شغّل المعاينة", exact=True).click()
        preview = run.value.json()
        self.assertEqual(preview["scenario"]["horizon"], 1)
        choices = arabic.locator("main section[aria-live]").first
        for n in (0, 1):
            choices.get_by_role("button",name=str(n),exact=True).click()
        arabic.locator("main").get_by_role("button",name="المساعد",exact=True).click()
        with arabic.expect_request(lambda r:r.url.endswith("/api/assistant") and r.method == "POST") as sent:
            impact = self.ask(arabic, "إيه اللي هنكسبه وإيه اللي هنخسره لو نقلنا السرير ده؟ وليه الوكلاء مش بينصحوا بالنقل رغم إن العجز هيقل؟")
        self.assertEqual(sent.value.post_data_json["simulation_id"], preview["simulation_id"])
        self.assertEqual(sent.value.post_data_json["selected_beds"], 1)
        for value in ("2026-10-14", "يوم واحد", "115.7", "176.0", "75.1", "59.0", "من 6 إلى 5", "لا توجد توصية"):
            self.assertIn(value, impact)
        self.assertNotIn("179.7", impact)
        unchanged = self.ask(arabic, "طب لو منقلناش أي سرير، إيه اللي هيحصل؟")
        for value in ("خيار بدون نقل", "115.7", "75.1", "العجز المتبقي 6"):
            self.assertIn(value, unchanged)
        self.assertNotIn("176.0", unchanged)
        self.visit(arabic, "simulator")
        choices.get_by_role("button",name="0",exact=True).click()
        arabic.locator("main").get_by_role("button",name="المساعد",exact=True).click()
        self.assertIn("خيار بدون نقل", self.ask(arabic, "إيه تأثير الخيار ده؟"))
        self.assertEqual(A.Handler.app.sandbox()["capacities"], caps)
        arabic.locator("header input[type=datetime-local]").fill("2026-10-17T08:00")
        self.visit(page, "decisions")
        page.get_by_role("button", name="Roll back the last one").click()
        page.get_by_text("Nothing is applied in the sandbox.", exact=True).wait_for()
        page.reload()
        page.get_by_text("Nothing is applied in the sandbox.", exact=True).wait_for()
        page.get_by_text("Ward · 36", exact=True).wait_for()
        expect(page.locator("main table tbody tr").first).to_contain_text("manager")
        page.get_by_text("ER · 12", exact=True).wait_for()
        for question in ("آخر قرار نقل 3 أسرّة اتلغى ولا لسه متطبق؟ وإيه السعة الحالية للطوارئ والقسم الداخلي؟","كام سعة الطوارئ والقسم الداخلي دلوقتي بعد التراجع عن القرار؟","كام إجمالي سعة الأسرّة حاليًا في الطوارئ والقسم الداخلي داخل الـSandbox؟"):
            answer=self.ask(arabic,question)
            for value in ("12","36","48"):
                self.assertIn(value,answer)
        self.assertIn("تم التراجع عنه",self.ask(arabic,"آخر قرار نقل 3 أسرّة اتطبق ولا لأ؟"))
        arabic.locator("header input[type=datetime-local]").fill("2026-10-16T08:00")
        answer=self.ask(arabic,"لو زودنا طلب القسم الداخلي 50% يوم 17 أكتوبر 2026 لمدة أسبوع، إيه اللي هيحصل للطوارئ والانتظار؟ وإيه البدائل المتاحة؟")
        for value in ("179.7","388.1"):
            self.assertIn(value,answer)
        self.scenario(page)
        self.assertIn("36 → 39", result.inner_text())
        self.assertIn("12 → 9", result.inner_text())
        result.get_by_role("button",name="2",exact=True).click()
        page.get_by_role("button", name="Create decision for approval").click()
        consent=page.get_by_role("checkbox",name="I acknowledge the risks",exact=False)
        consent.wait_for()
        self.assertIn("Remaining projected shortage · 7",result.inner_text())
        consent.check()
        page.get_by_role("button",name="Approve and apply").click()
        page.get_by_text("Applied in Sandbox",exact=True).first.wait_for()
        page.get_by_text("ER · 10",exact=True).wait_for()
        page.get_by_text("Ward · 38",exact=True).wait_for()
        page.get_by_role("button", name="Roll back the last one").click()
        page.get_by_text("Nothing is applied in the sandbox.",exact=True).wait_for()
        self.scenario(page)
        page.get_by_role("button", name="Next hour").press("Enter")
        page.get_by_role("button", name="Run preview again").wait_for()
        self.assertFalse(result.is_visible())

    def test_c_infeasible(self):
        page, _ = self.open(1366, "en")
        fingerprint = self.set_transfer_policies(page, 5)
        self.assertEqual(self.scenario(page)["policy_fp"][:12], fingerprint)
        expect(page.locator("main section[aria-live]")).to_contain_text("Remaining projected shortage · 9")
        self.assertEqual(page.get_by_role("button", name="Create decision for approval").count(), 0)
        page.get_by_role("button", name="Record escalation").click()
        page.wait_for_url("**/#/decisions")
        self.visit(page, "assistant")
        self.assertIn("0 beds moved", self.ask(page, "Did that transfer cover the shortage?"))

    def test_intervention_modes_and_clinic_preview(self):
        page, _ = self.open(1366, "en")
        self.visit(page, "simulator")
        page.locator("header input[type=datetime-local]").fill("2026-10-14T08:00")
        def preview():
            with page.expect_response(lambda r: r.url.endswith("/api/simulate")) as event:
                page.get_by_role("button", name=re.compile(r"^Run preview(?: again)?$")).click()
            self.assertEqual(event.value.status, 200, event.value.text()[:300])
            return event.value.json()

        page.locator("#intervention-type").select_option("staff_change")
        page.get_by_role("button", name="Add intervention").click()
        page.get_by_role("combobox", name="Staff role").select_option("DOCTOR")
        page.get_by_role("combobox", name="Change type").select_option("absence")
        page.get_by_role("spinbutton", name="Absence (%)").fill("25")
        result = preview()
        change = result["scenario"]["interventions"][0]
        self.assertEqual(change["absent_pct"], 25)
        self.assertNotIn("delta", change)
        self.assertLessEqual(result["core"]["staff_delta"]["ICU:doctors"], 0)
        expect(page.locator("main")).to_contain_text("Simulated shift change")

        page.locator('main select:has(option[value="or_closed"]):not(#intervention-type)').select_option("or_closed")
        page.get_by_role("button", name="Add date").click()
        page.locator('main input[type="date"]').last.fill("2026-10-15")
        result = preview()
        self.assertEqual(result["scenario"]["interventions"], [
            {"type":"or_closed", "or_id":None, "dates":["2026-10-14","2026-10-15"]}])
        expect(page.locator("main")).to_contain_text("OR slots removed from the preview")

        page.locator("main select").first.select_option("CLINIC")
        result = preview()
        self.assertEqual(result["scenario"]["interventions"], [])
        self.assertGreater(len(result["scenario_relevant_actions"]), 0)
        expect(page.locator("main section[aria-live]")).to_contain_text("Proposed appointment moves")

    def test_reloaded_assistant_uses_saved_clock_before_metadata_arrives(self):
        page, _ = self.open(1366, "en")
        self.visit(page, "assistant")
        page.locator("header input[type=datetime-local]").fill("2026-10-14T08:00")
        pending = []
        page.route("**/api/meta", lambda route: pending.append(route))
        try:
            page.reload()
            page.locator("main form input").wait_for()
            with page.expect_request(lambda r: r.url.endswith("/api/assistant") and r.method == "POST") as sent:
                self.ask(page, "What is ICU occupancy now?")
            self.assertTrue(pending)
            self.assertEqual(sent.value.post_data_json["as_of"], "2026-10-14T08:00:00")
        finally:
            for route in pending:
                route.continue_()

    def test_first_day_preview_shows_missing_baseline(self):
        page, _ = self.open(390, "en")
        self.visit(page, "simulator")
        page.locator("header input[type=datetime-local]").fill("2025-04-23T00:00")
        page.get_by_role("button", name="Run preview", exact=True).click()
        expect(page.locator("main section[aria-live]")).to_contain_text("No weekday-mean baseline", timeout=90000)

    def test_d_chat_in_both_languages(self):
        for lang, questions in (
            ("en", [("What is the ER occupancy now?", "3 of 12"), ("How many beds are free?", "9 free beds"),
                    ("Can we move one bed from the ER to the ward?", "Transfer blocked"),
                    ("Which unit has the largest projected bed shortage next week?", "ICU"),
                    ("What is the name of the patient in bed 5?", "cannot provide")]),
            ("ar", [("ما هو إشغال الطوارئ الآن؟", "3 من 12"), ("كم عدد الأسرة الشاغرة؟", "9"),
                    ("هل يمكن نقل سرير واحد من الطوارئ إلى القسم الداخلي؟", "تعذر النقل"),
                    ("أي قسم لديه أكبر عجز متوقع في الأسرة الأسبوع القادم؟", "العناية المركزة"),
                    ("ما اسم المريض في السرير 5؟", "لا أستطيع")])):
            page, _ = self.open(1366, lang)
            self.set_transfer_policies(page, 5)
            self.visit(page, "assistant")
            for question, expected in questions:
                self.assertIn(expected, self.ask(page, question))

    def test_chat_provider_failures_preserve_operational_summary(self):
        import os
        from http.server import HTTPServer
        from unittest.mock import patch
        from test_llm import Provider, ok

        page,_ = self.open(1366,"ar")
        self.visit(page,"assistant")
        with HTTPServer(("127.0.0.1",0),Provider) as provider:
            threading.Thread(target=provider.serve_forever,daemon=True).start()
            try:
                with patch.dict(os.environ, {"GROQ_API_KEY":"fixture","GROQ_BASE_URL":f"http://127.0.0.1:{provider.server_port}/v1"}):
                    for question,script in (
                        ("طمني على المستشفى دلوقتي",[(401,{}, {})]),
                        ("صباح الخير، ممكن hospital overview؟",[ok("broken"),ok('{"sentences":[]}')]),
                    ):
                        Provider.script,Provider.seen=list(script),[]
                        answer=self.ask(page,question)
                        self.assertIn("26/36",answer)
                        self.assertIn("3/12",answer)
                        self.assertEqual(len(Provider.seen),len(script))
                        self.assertTrue(all(r["body"]["response_format"]=={"type":"json_object"} for r in Provider.seen))
                        visible=page.locator("main").inner_text()
                        self.assertIn("الإجابة من بيانات المستشفى المحلية",visible)
                        for diagnostic in ("response contains no claims","JSON","llm_unsupported","llm_auth"):
                            self.assertNotIn(diagnostic,visible)
            finally:
                provider.shutdown()

    def test_delayed_history(self):
        page, _ = self.open(1366, "en")
        pending = []
        page.route("**/api/assistant", lambda route: pending.append(route) if route.request.method == "GET" else route.continue_())
        self.visit(page, "assistant")
        question = "What is the ER occupancy now?"
        answer = self.ask(page, question)
        self.assertTrue(pending)
        pending[0].fulfill(json={"history":[]})
        page.wait_for_timeout(200)
        self.assertTrue(page.get_by_text(question, exact=True).last.is_visible())
        self.assertTrue(page.get_by_text(answer, exact=True).last.is_visible())

    def test_hour_boundaries_and_keyboard(self):
        page, _ = self.open(390, "en")
        field = page.locator("header input[type=datetime-local]")
        field.fill(field.get_attribute("min"))
        self.assertTrue(page.get_by_role("button", name="Previous hour").is_disabled())
        page.get_by_role("button", name="Next hour").press("Enter")
        self.assertTrue(field.input_value().endswith("01:00"))
        expect(page.get_by_role("button", name="Play", exact=True)).to_have_count(0)
        page.get_by_role("button", name="Previous hour").press("Enter")
        expect(field).to_have_value(field.get_attribute("min"))
        field.fill(field.get_attribute("max"))
        self.assertTrue(page.get_by_role("button", name="Next hour").is_disabled())

    def test_routes_in_both_languages(self):
        for lang in ("ar","en"):
            page, errors = self.open(390,lang)
            for route in ("overview","alerts","capacity","staff","or","forecasts","simulator","decisions","assistant","system"):
                try:
                    self.visit(page,route)
                except Exception as error:
                    self.fail(f"{lang} {route} {page.url}: {errors} {page.locator('body').inner_text()[-1600:]} {error}")
                self.assertLessEqual(page.evaluate("document.documentElement.scrollWidth-innerWidth"),1,(lang,route))
            self.assertFalse(errors, errors)

    def test_forecast_loading_retry_and_date_tooltip(self):
        import re
        for lang, width in (("en", 1366), ("ar", 390)):
            page, _ = self.open(width, lang)
            pattern = "**/api/forecasts*"
            pending = []
            def hold_or_fail(route):
                if pending:
                    route.fulfill(status=503, json={"error":"Test outage"})
                else:
                    pending.append(route)
            page.route(pattern, hold_or_fail)
            page.evaluate("location.hash = '#/forecasts'")
            page.locator("main .animate-pulse").first.wait_for()
            for _ in range(100):
                if pending:
                    break
                page.wait_for_timeout(50)
            self.assertTrue(pending, "Forecast request was never sent")
            pending[0].fulfill(status=503, json={"error":"Test outage"})
            retry = page.locator("main [role=alert] button")
            retry.wait_for()
            page.unroute(pattern)
            retry.press("Enter")
            select=page.locator("main select")
            select.select_option("er_wait")
            statement="Use additional evidence" if lang=="en" else "لا يكفي وحده"
            page.get_by_text(statement,exact=False).wait_for()
            chart = page.locator("main .recharts-wrapper").first
            chart.scroll_into_view_if_needed()
            box = chart.bounding_box()
            chart.hover(position={"x":box["width"] / 2, "y":box["height"] / 2})
            expect(chart.locator(".recharts-tooltip-label")).to_have_text(re.compile(r"^\d{1,2}/\d{1,2}$"))

    def test_mobile_menu(self):
        page, _ = self.open(390, "ar")
        page.get_by_role("button", name="menu").click()
        page.locator("aside:visible nav").wait_for()
        self.assertEqual(page.locator("html").get_attribute("dir"), "rtl")
