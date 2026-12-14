"""AI assistant: local evidence-based answers, conversation context, refusals, optional grounded LLM path."""
import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from app import ROOT, App
import hospital_agents.auth as _auth

_auth.ITERATIONS = 2000   # tests only
from hospital_agents import llm
from hospital_agents.auth import Principal

AS_OF = "2026-10-17T08:00"


class AssistantTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        cls.app = App(ROOT / "data", Path(cls.tmp) / "rt", Path(cls.tmp) / "pol")
        cls.user = Principal("tester", "viewer")

    def setUp(self):
        self.app.assistant.reset("tester")
        self._env = mock.patch.dict(os.environ, {}, clear=True)
        self._env.start()

    def tearDown(self):
        self._env.stop()

    def ask(self, text, lang="en"):
        return self.app.assistant_ask({"message": text, "as_of": AS_OF, "language": lang}, self.user)

    def test_first_day_reports_missing_history_without_making_up_rates(self):
        for message, expected in (("انتظار الطوارئ قد إيه؟", "لا توجد بيانات يوم كامل"),
                                  ("ما مدى دقة التوقعات؟", "بيانات التحقق غير كافية"),
                                  ("كام عملية اتأخرت؟", "لا توجد بيانات يوم كامل")):
            self.app.assistant_reset(self.user)
            reply = self.app.assistant_ask({"message": message, "language": "ar",
                "as_of": self.app.twin.first_day + "T08:00:00"}, self.user)
            self.assertIn(expected, reply["answer"])
            self.assertNotIn("None", reply["answer"])
            self.assertTrue(reply["evidence"])

    def test_works_without_a_key_and_says_where_every_number_comes_from(self):
        out = self.ask("How is ICU occupancy?")
        self.assertEqual((out["mode"], out["intent"], out["unit"]), ("local", "beds", "ICU"))
        pools = self.app.twin.pools(self.app.parse_as_of(AS_OF))
        self.assertIn(f"ICU: {pools['ICU:beds'].committed} of {pools['ICU:beds'].total} beds are occupied", out["answer"])
        self.assertTrue(out["evidence"] and all(e["table"] and e["id"] in out["answer"] for e in out["evidence"]))
        self.assertNotIn("WARD:", out["answer"])                                      # asked about ICU only

    def test_numbers_match_the_backend_not_the_text_of_the_question(self):
        out = self.ask("ward occupancy")
        pools = self.app.twin.pools(self.app.parse_as_of(AS_OF))
        self.assertIn(f"{pools['WARD:beds'].committed} of {pools['WARD:beds'].total}", out["answer"])

    def test_follow_up_keeps_the_topic_and_the_unit(self):
        self.ask("How is the ICU?")
        follow = self.ask("and the ward?")
        self.assertEqual((follow["intent"], follow["unit"]), ("beds", "WARD"))
        topic = self.ask("what about it?")
        self.assertEqual(topic["intent"], "beds")
        self.assertEqual([h["role"] for h in self.app.assistant_history(self.user)["history"]], ["user", "assistant"] * 3)

    def test_conversational_arabic_uses_observed_data_and_keeps_sources(self):
        self.assertEqual(self.ask("ممكن أسألك عن إيه؟", "ar")["intent"], "help")
        first = self.ask("كام سرير فاضي في الطوارئ دلوقتي؟", "ar")
        self.assertIn("هو 9", first["answer"])
        second = self.ask("طب والعناية؟", "ar")
        self.assertEqual((second["intent"], second["unit"]), ("free_beds", "ICU"))
        self.assertIn("هو 3", second["answer"])
        both = self.ask("إشغال الطوارئ والعناية كام دلوقتي؟", "ar")
        self.assertIn("3 من 12", both["answer"])
        self.assertIn("9 من 12", both["answer"])
        saved = self.app.assistant_history(self.user)["history"][-1]
        self.assertEqual(saved["text"], both["answer"])
        self.assertEqual(saved["evidence"][0]["table"], both["evidence"][0]["table"])
        source = self.ask("جبت الأرقام دي منين؟", "ar")
        self.assertIn(both["evidence"][0]["table"], source["answer"])
        self.assertIn(both["as_of"], source["answer"])
        self.assertEqual(self.ask("فين أكبر ضغط؟", "ar")["intent"], "peak_occupancy")
        self.assertEqual(self.ask("كام ممرض موجود في الطوارئ؟", "ar")["intent"], "staff")
        self.assertEqual(self.ask("شكراً", "ar")["intent"], "thanks")

    def test_percentage_direction_only_comes_from_the_demand_clause(self):
        from hospital_agents.conversation import demand_scale
        for text, expected in [
            ("لو زاد طلب القسم الداخلي 50%، إيه تأثير نقل 3 أسرّة؟", 1.5),
            ("لو قل الطلب ٢٠٪، ننقل كام سرير؟", 0.8),
            ("لو انخفض الطلب ١٢٫٥ في المية", 0.875),
            ("لو زاد الطلب ٣٠ بالمية، هل فيه نقص؟", 1.3),
            ("If ER demand rises by 30 percent, will moving a bed reduce queues?", 1.3),
            ("What if demand drops 20% and we transfer two beds?", 0.8),
            ("Demand -15%", 0.85),
            ("25% or 50%", None),
        ]:
            with self.subTest(text=text):
                self.assertEqual(demand_scale(text), expected)

    def test_zero_beds_is_a_transfer_option_not_a_percentage_change(self):
        from hospital_agents.conversation import bed_count
        for question in ("طب لو منقلناش أي سرير، إيه اللي هيحصل؟", "لو ما نقلناش ولا سرير؟",
                         "من غير نقل", "بدون نقل", "What if we don't transfer any beds?",
                         "What if we move zero beds?", "What if we transfer 0 beds?"):
            with self.subTest(question=question):
                self.assertEqual(bed_count(question), 0)
                self.assertEqual(self.app.assistant.route(question, None)[0], "proposed_transfer")
        self.assertEqual(self.app.assistant.route("لو قل الطلب ٢٠٪؟", None)[0], "what_if")
        self.assertIsNone(bed_count("Are there no beds available in ICU?"))

    def test_common_questions_work_even_when_the_provider_is_offline(self):
        for message, intent in [
            ("طيب أقدر أسألك إيه؟", "help"),
            ("إنت تقدر تساعدني إزاي؟", "help"),
            ("المستشفى عاملة إيه النهارده؟", "hospital_summary"),
            ("اديني ملخص سريع عن المستشفى دلوقتي", "hospital_summary"),
            ("هو فين أكتر قسم مضغوط؟", "peak_occupancy"),
            ("عرفني نسبة الإشغال في كل قسم", "occupancy"),
            ("كام عملية اتأخرت؟", "or"),
        ]:
            with self.subTest(message=message):
                answer = self.ask(message, "ar")
                self.assertEqual(answer["intent"], intent)
                if intent != "help":
                    self.assertTrue(answer["evidence"])

    def test_current_policy_ratios_do_not_come_from_the_glossary(self):
        app = self.app
        with mock.patch.object(app, "policies", return_value={"nurse_ratio": [
                {"unit": "ER", "value": 4, "approved": False},
                {"unit": "WARD", "value": 8, "approved": True}]}):
            response = self.ask("سياسة مرضى لكل ممرض في الطوارئ والداخلي؟", "ar")
            self.assertIn("4 مرضى لكل ممرض (مسودة)", response["answer"])
            self.assertIn("8 مرضى لكل ممرض (مفعّلة في المحاكاة)", response["answer"])
            self.assertNotIn("العناية", response["answer"])

    def test_arabic_questions_get_arabic_answers(self):
        out = self.ask("كيف حال إشغال الأسرة في العناية المركزة؟", "ar")
        self.assertEqual((out["intent"], out["unit"]), ("beds", "ICU"))
        self.assertIn("أسرة", out["answer"])
        self.assertEqual(self.ask("ماذا يعني WAPE؟", "ar")["intent"], "glossary")

    def test_each_topic_is_answered_from_data(self):
        for text, intent in (("what needs attention?", "attention"), ("how is the ER waiting time", "er"), ("staff and overtime", "staff"),
                             ("operating rooms delays", "or"), ("how accurate are the forecasts", "forecast"), ("what do the agents recommend", "recommend"),
                             ("pending decisions", "decisions"), ("data quality", "quality"), ("escalation policy for bed capacity", "sources")):
            out = self.ask(text)
            self.assertEqual(out["intent"], intent, text)
            self.assertTrue(out["evidence"], text)

    def test_glossary_explains_a_metric_without_inventing_numbers(self):
        out = self.ask("What does WAPE mean?")
        self.assertEqual(out["intent"], "glossary")
        self.assertIn("absolute", out["answer"])

    def test_it_refuses_actions_and_clinical_advice(self):
        act = self.ask("approve the pending decision now")
        self.assertEqual((act["intent"], act["evidence"]), ("actions", []))
        self.assertIn("cannot approve", act["answer"])
        self.assertEqual(len(self.app.store.records), 0)                              # nothing was created or changed
        clin = self.ask("what medication dose should this patient get")
        self.assertEqual(clin["intent"], "clinical")
        self.assertIn("cannot give clinical advice", clin["answer"])

    def test_unknown_questions_say_so_and_suggest_what_can_be_asked(self):
        out = self.ask("tell me a joke about the weather in Paris")
        self.assertEqual((out["intent"], out["evidence"]), ("unknown", []))
        self.assertTrue(out["suggestions"])

    def test_empty_message_is_rejected_and_conversations_are_per_user(self):
        from app import ApiError
        with self.assertRaises(ApiError):
            self.app.assistant_ask({"message": "  "}, self.user)
        with self.assertRaises(ApiError):
            self.app.assistant_ask({"message": "hi"}, None)
        self.ask("icu")
        other = Principal("someone-else", "viewer")
        self.assertEqual(self.app.assistant_history(other)["history"], [])
        self.app.assistant_reset(self.user)
        self.assertEqual(self.app.assistant_history(self.user)["history"], [])

    # ── optional LLM path ──
    def with_llm(self, reply):
        async def fake(system, user):
            fake.calls.append(json.loads(user))
            return reply(json.loads(user)) if callable(reply) else reply
        fake.calls = []
        return fake, mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}), mock.patch.object(llm, "completion", return_value=fake)

    def test_supported_llm_answer_is_used_and_receives_history_and_evidence_only(self):
        self.ask("How is the ICU?")
        fake, env, patch = self.with_llm(lambda p: json.dumps({"sentences": [{"text": p["evidence"][0]["text"], "evidence": ["E1"]}]}))
        with env, patch:
            out = self.ask("and now the ward?")
        self.assertEqual(out["mode"], "llm")
        self.assertEqual(fake.calls[0]["conversation"][0]["role"], "user")             # context was passed
        self.assertTrue(all(set(e) == {"id", "text"} for e in fake.calls[0]["evidence"]))
        self.assertIn("[E1]", out["answer"])

    def test_unsupported_llm_answers_fall_back_to_the_local_answer(self):
        for reply in (json.dumps({"sentences": [{"text": "Everything is fine and all patients are safe.", "evidence": ["E1"]}]}),
                      json.dumps({"sentences": [{"text": "ICU is full.", "evidence": []}]}), "just chatting"):
            fake, env, patch = self.with_llm(reply)
            with env, patch:
                out = self.ask("How is the ICU?")
            self.assertEqual((out["mode"], out["notes"]), ("llm_fallback", ["llm_unsupported"]))
            self.assertTrue(out["validation_failures"])
            self.assertTrue(out.get("fallback") == "template")
            pools = self.app.twin.pools(self.app.parse_as_of(AS_OF))
            self.assertIn(f"ICU: {pools['ICU:beds'].committed} of {pools['ICU:beds'].total}", out["answer"])
        events = self.app.audit_tail(20)
        failures = [e for e in events if e["action"] == "llm.unsupported"]
        self.assertTrue(failures)
        self.assertIn("reason", failures[0]["detail"])
        self.assertIn("claim", failures[0]["detail"])

    def test_operational_summary_survives_auth_and_empty_output(self):
        question = "طمني على المستشفى، في حاجة محتاجة تدخلي؟"
        for failure in ("auth", "malformed"):
            async def provider(system, user):
                if failure=="auth":
                    raise llm.LLMError("auth")
                return '{"sentences":[]}'
            with mock.patch.dict(os.environ, {"GROQ_API_KEY":"fixture"}), mock.patch.object(llm,"completion",return_value=provider):
                answer=self.ask(question,"ar")
            self.assertEqual((answer["mode"],answer["intent"]),("llm_fallback","hospital_summary"))
            self.assertIn("3/12",answer["answer"])
            self.assertNotIn("JSON",answer["answer"])
            self.assertNotIn("القرارات المحفوظة",answer["answer"])

    def test_malformed_reply_can_recover_with_grounded_json(self):
        responses=[]
        async def provider(system, user):
            responses.append(system)
            if len(responses)==1:
                return "invalid"
            fact=json.loads(user)["evidence"][0]
            return json.dumps({"sentences":[{"text":fact["text"],"evidence":[fact["id"]]}]})
        with mock.patch.dict(os.environ, {"GROQ_API_KEY":"fixture"}), mock.patch.object(llm,"completion",return_value=provider):
            answer=self.ask("What is the ER occupancy now?")
        self.assertEqual((answer["mode"],len(responses)),("llm",2))
        self.assertIn("3 of 12",answer["answer"])

    def test_detailed_validator_identifies_each_failed_claim_and_reason(self):
        from hospital_agents.explain import validate_structured_detailed
        accepted, failures = validate_structured_detailed(
            [{"text": "ICU is safe.", "evidence": ["E1"]}, {"text": "ICU has 999 beds.", "evidence": ["E1"]}],
            {"E1": "ICU has 10 beds."})
        self.assertIsNone(accepted)
        self.assertEqual(len(failures), 2)
        self.assertEqual(failures[0]["claim"], "ICU is safe.")
        self.assertIn("assurance", failures[0]["reason"])
        self.assertIn("number", failures[1]["reason"])

    def test_provider_errors_fall_back_and_name_the_category(self):
        async def broken(system, user):
            raise llm.LLMError("rate_limit")
        with mock.patch.dict(os.environ, {"GROQ_API_KEY": "k"}), mock.patch.object(llm, "completion", return_value=broken):
            out = self.ask("How is the ICU?")
        self.assertEqual((out["mode"], out["notes"]), ("llm_fallback", ["llm_rate_limit"]))

    def test_no_llm_call_for_refusals_glossary_or_unknown_questions(self):
        fake, env, patch = self.with_llm("{}")
        with env, patch:
            for text in ("approve it", "what does WAPE mean", "tell me a joke about Paris", "what medication dose"):
                self.ask(text)
        self.assertEqual(fake.calls, [])


if __name__ == "__main__":
    unittest.main()
