import json
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from bot import grok_rewriter as ai
from bot.grok_contacts import CLEANUP_RULE


SOURCE = "明天营业"
EDIT = "明天正常营业"


class RewriteTraceTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.task = SimpleNamespace(
            owner_user_id=7, ai_rewrite_enabled=True, ai_rewrite_provider="deepseek",
            ai_prompt_mode="fixed", ai_rewrite_model="task-model",
        )
        self.details = {}
        self.config = {"api_key": "fake-offline-secret", "model": "fallback-model"}
        self.enterContext(patch("db.crud_settings.get_ai_provider_config", return_value=self.config))
        self.enterContext(patch("db.crud_settings.get_ai_common_rewrite_rules", return_value="保留事实"))
        self.enterContext(patch("db.crud_ai_prompts.get_prompt_content_for_task", return_value="轻微润色"))
        self.enterContext(patch("db.crud_ai_prompts.get_routing_prompts", return_value={}))
        self.request = self.enterContext(patch.object(ai, "_request_completion"))
        self.addCleanup(ai.reset_rewrite_runtime_state)

    def assert_trace(self, stages, selected):
        calls = self.details["calls"]
        self.assertEqual([c["stage"] for c in calls], stages)
        self.assertEqual([c["selected"] for c in calls], selected)
        self.assertNotIn(self.config["api_key"], str(self.details))
        self.assertEqual(self.details["provider"], self.task.ai_rewrite_provider)
        for record, request in zip(calls, self.request.await_args_list, strict=True):
            payload = request.args[2]
            self.assertEqual(set(record), {"stage", "model", "messages", "selected"})
            self.assertEqual(record["model"], self.details["model"])
            self.assertEqual(record["model"], payload["model"])
            self.assertEqual(record["messages"], payload["messages"])
            self.assertIsNot(record["messages"][0], payload["messages"][0])

    async def test_fixed_selects_first_when_layout_retry_is_worse(self):
        self.request.side_effect = [(EDIT, None), ("明天开始营业", None)]
        with patch.object(ai, "max_recent_output_similarity", side_effect=[0.9, 0.98]):
            result = await ai.rewrite_text(self.task, SOURCE, details=self.details)
        self.assertEqual(result, (EDIT, None))
        self.assert_trace(["rewrite", "rewrite"], [True, False])
        self.assertEqual(self.details["model"], "task-model")
        first, retry = self.details["calls"]
        self.assertNotEqual(first["messages"], retry["messages"])
        self.assertEqual(first["messages"][0]["content"], self.details["rewrite_prompt"])

    async def test_fixed_includes_contact_system_message_and_resolved_model(self):
        self.task.ai_rewrite_provider = "grok"
        self.task.remove_contact_lines = True
        self.task.ai_rewrite_model = "grok-4.3"
        self.config["api_key"] = "sk-or-simulated"
        self.request.return_value = (EDIT, None)
        result = await ai.rewrite_text(self.task, SOURCE + "\n预约：@example", details=self.details)
        self.assertEqual(result, (EDIT, None))
        self.assertEqual(self.details["input_text"], SOURCE)
        self.assertEqual(self.details["model"], "x-ai/grok-4.3")
        self.assert_trace(["rewrite"], [True])
        self.assertEqual(self.details["calls"][0]["messages"][0], {"role": "system", "content": CLEANUP_RULE})

    async def test_adaptive_records_tidy_input_and_retry(self):
        self.task.ai_rewrite_provider = "grok"
        self.task.ai_prompt_mode = "auto"
        self.task.ai_rewrite_model = ""
        self.request.side_effect = [(EDIT + " 999元", None), (EDIT, None)]
        result = await ai.rewrite_text(self.task, "😀😀" + SOURCE, details=self.details)
        self.assertEqual(result, (EDIT, None))
        self.assert_trace(["rewrite", "rewrite"], [False, True])
        self.assertEqual(self.details["model"], "fallback-model")
        self.assertEqual(self.details["input_text"], "😀" + SOURCE)
        self.assertEqual(self.details["input_text"], self.details["calls"][0]["messages"][1]["content"])
        self.assertIn("上一次未通过", self.details["calls"][1]["messages"][0]["content"])

    async def test_routed_records_analysis_fallback_and_corrected_attempt(self):
        self.task.ai_prompt_mode = "routed"
        answer = json.dumps({"segments": [{"id": 1, "text": EDIT}]}, ensure_ascii=False)
        self.request.side_effect = [TimeoutError(), ("invalid-response", None), (answer, None)]
        self.assertEqual(await ai.rewrite_text(self.task, SOURCE, details=self.details), (EDIT, None))
        self.assertTrue(self.details["analysis_fallback"])
        self.assert_trace(["analysis", "rewrite", "rewrite"], [False, False, True])
        self.assertIn("纠正上次试写", self.details["calls"][-1]["messages"][0]["content"])
        self.assertNotIn("invalid-response", str(self.details))

    async def test_routed_preserved_only_has_analysis(self):
        self.task.ai_prompt_mode = "auto"
        segment = dict(id=1, content_type="notice", action="preserve", facts=[], confidence=1)
        self.request.return_value = (json.dumps({"segments": [segment]}), None)
        self.assertEqual(await ai.rewrite_text(self.task, SOURCE, details=self.details), (SOURCE, None))
        self.assertEqual(self.details["rewrite_status"], "preserved")
        self.assert_trace(["analysis"], [False])

    async def test_failed_request_is_not_selected(self):
        self.request.return_value = ("failed-raw-message", "HTTP 402")
        result, error = await ai.rewrite_text(self.task, SOURCE, details=self.details)
        self.assertTrue(error)
        self.assertEqual(result, SOURCE)
        self.assert_trace(["rewrite"], [False])
        self.assertNotIn("failed-raw-message", str(self.details))

    async def test_no_call_before_validation(self):
        self.task.ai_prompt_mode = "routed"
        await ai.rewrite_text(self.task, "原" * 16001, details=self.details)
        self.request.assert_not_awaited()
        self.assertEqual(self.details["calls"], [])
