import json
import os
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from account_inbox.service import AccountInboxService
from api import server
from auth.tenant import tenant_scope
from bot import grok_rewriter
from db import crud_ai_prompts, crud_settings
from db.models import AiPromptTemplate, SystemSetting


ROUTER = "https://openrouter.ai/api/v1/chat/completions"
FAKE_KEY = "sk-or-v1-offline-placeholder"
SOURCE = "本周六下午3点有读书会，报名费20元。"
REWRITTEN = "📚 <b>读书会</b>\n本周六下午3点，报名费20元。"
ANALYSIS = {"segments": [{"id": 1, "content_type": "notice", "action": "rewrite",
                          "confidence": 0.95, "facts": ["本周六下午3点", "20元"]}]}


def response(content="", *, status=200, body=None):
    context = MagicMock()
    reply = context.__aenter__.return_value
    reply.status = status
    if isinstance(content, dict):
        content = json.dumps(content, ensure_ascii=False)
    reply.json = AsyncMock(return_value=body or {"choices": [{"message": {"content": content}}]})
    return context


class GrokOpenRouterTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        engine = create_engine("sqlite:///:memory:")
        stack.callback(engine.dispose)
        for model in (SystemSetting, AiPromptTemplate):
            model.__table__.create(engine)
        for module in (crud_settings, crud_ai_prompts):
            stack.enter_context(patch.object(module, "SessionLocal", sessionmaker(bind=engine)))
        stack.enter_context(tenant_scope(1))
        stack.enter_context(patch.dict(os.environ, INBOX_PARLANT_URL="", XAI_BASE_URL="https://native.invalid/chat"))
        self.post = stack.enter_context(patch("aiohttp.ClientSession.post"))
        grok_rewriter.reset_rewrite_runtime_state()
        stack.callback(grok_rewriter.reset_rewrite_runtime_state)
        # The provider is explicitly selected in the preview, even if not the default.
        settings = server.api_update_ai_settings(server.AiSettingsUpdate(
            default_provider="deepseek", grok_api_key=FAKE_KEY, grok_model="grok-4.6",
        ))
        self.assertNotIn(FAKE_KEY, str(settings))
        self.assertEqual(settings["providers"]["grok"], {"configured": True, "model": "grok-4.6"})

    def check_requests(self, count, model="x-ai/grok-4.6"):
        self.assertEqual(self.post.call_count, count)
        for call in self.post.call_args_list:
            self.assertEqual(call.args[0], ROUTER)
            self.assertEqual(call.kwargs["json"]["model"], model)
            if model != "x-ai/grok-4.3":
                self.assertNotIn("reasoning", call.kwargs["json"])
            self.assertEqual(call.kwargs["headers"]["Authorization"], "Bearer " + FAKE_KEY)
            self.assertFalse(call.kwargs["allow_redirects"])
            self.assertNotIn(FAKE_KEY, str(call.kwargs["json"]))

    async def test_43_defaults_and_explicit_override_disable_reasoning(self):
        self.assertEqual(grok_rewriter.PROVIDERS["grok"]["default_model"], "grok-4.3")
        self.assertEqual(crud_settings.get_ai_provider_config("grok", owner_user_id=2)["model"], "grok-4.3")
        task = SimpleNamespace(owner_user_id=1, ai_rewrite_enabled=True, ai_rewrite_provider="grok",
                               ai_prompt_mode="auto", ai_rewrite_model="x-ai/grok-4.3")
        self.post.side_effect = [response(REWRITTEN.replace("20元", "30元")), response(REWRITTEN)]
        text, error = await grok_rewriter.rewrite_text(task, SOURCE)
        self.assertIsNone(error)
        self.check_requests(2, "x-ai/grok-4.3")
        for call in self.post.call_args_list:
            self.assertEqual(call.kwargs["json"]["reasoning"], {"effort": "none"})
            self.assertTrue(call.kwargs["json"]["provider"]["require_parameters"])

    async def test_native_43_and_unaffected_models(self):
        self.post.return_value = response(REWRITTEN)
        for model in ("grok-4.3", "grok-4.6", "deepseek-v4-flash"):
            await grok_rewriter._request_completion("https://native.invalid/chat", "offline", {"model": model})
            payload = self.post.call_args.kwargs["json"]
            self.assertNotIn("reasoning", payload)
            self.assertEqual(payload.get("reasoning_effort"), "none" if model == "grok-4.3" else None)

    async def test_preview_analysis_rewrite_and_correction_use_same_route(self):
        self.post.side_effect = [
            response(ANALYSIS),
            response({"segments": [{"id": 1, "text": REWRITTEN.replace("20元", "30元")}]}),
            response({"segments": [{"id": 1, "text": REWRITTEN}]}),
        ]
        result = await server.api_ai_rewrite_preview(server.AiRewritePreview(provider="grok", prompt_mode="routed", text=SOURCE))
        self.check_requests(3)
        self.assertFalse(result["analysis_fallback"])
        self.assertTrue(result["rewrite_retried"])
        self.assertEqual(result["text"], REWRITTEN)
        self.assertNotIn(FAKE_KEY, str(result))

    async def test_fixed_task_override_and_layout_retry_do_not_double_prefix(self):
        task = SimpleNamespace(ai_rewrite_enabled=True, ai_rewrite_provider="grok",
                               ai_rewrite_model="x-ai/grok-4.7", owner_user_id=1)
        self.post.side_effect = [response(REWRITTEN), response(REWRITTEN)]
        with patch.object(grok_rewriter, "max_recent_output_similarity", side_effect=[1.0, 0.0]):
            text, error = await grok_rewriter.rewrite_text(task, SOURCE)
        self.assertIsNone(error)
        self.assertEqual(text, REWRITTEN)
        self.check_requests(2, "x-ai/grok-4.7")

    async def test_status_code_stops_preview_without_retry_or_disclosing_error_body(self):
        for status in (401, 402, 403, 404, 429):
            with self.subTest(status=status):
                self.post.reset_mock()
                self.post.return_value = response(status=status, body={"error": {"message": FAKE_KEY}})
                result = await server.api_ai_rewrite_preview(server.AiRewritePreview(text=SOURCE))
                self.check_requests(1)
                self.assertIn(str(status), result["error"])
                self.assertNotIn(FAKE_KEY, str(result))
                self.assertEqual(result["text"], "")
                self.post.return_value.__aenter__.return_value.json.assert_not_awaited()

    async def test_provider_error_after_http_success_does_not_return_content(self):
        self.post.side_effect = [response(ANALYSIS), response(body={"error": {"message": FAKE_KEY}})]
        result = await server.api_ai_rewrite_preview(server.AiRewritePreview(prompt_mode="routed", text=SOURCE))
        self.check_requests(2)
        self.assertEqual(result["rewrite_status"], "failed")
        self.assertNotIn(FAKE_KEY, str(result))

    async def test_analysis_provider_error_after_http_success_stops_on_quota_error(self):
        self.post.return_value = response(body={"error": {"code": 402, "message": FAKE_KEY}})
        result = await server.api_ai_rewrite_preview(server.AiRewritePreview(text=SOURCE))
        self.check_requests(1)
        self.assertIn("402", result["error"])
        self.assertNotIn(FAKE_KEY, str(result))

    async def test_native_key_is_never_routed_by_model_name_or_another_tenants_key(self):
        with tenant_scope(2):
            server.api_update_ai_settings(server.AiSettingsUpdate(
                grok_api_key="native-placeholder", grok_model="x-ai/grok-4.6",
            ))
            self.post.return_value = response(status=401)
            result = await server.api_ai_rewrite_preview(server.AiRewritePreview(prompt_mode="routed", text=SOURCE))
            self.assertTrue(result["analysis_fallback"])
            self.assertEqual(self.post.call_count, 2)
            self.assertEqual(self.post.call_args.args[0], "https://native.invalid/chat")
            self.assertEqual(self.post.call_args.kwargs["headers"]["Authorization"], "Bearer native-placeholder")
        with patch.dict(os.environ, DEEPSEEK_BASE_URL="https://deepseek.invalid/chat"):
            self.assertEqual(grok_rewriter.resolve_chat_target("deepseek", "native", "deepseek-chat"),
                             ("https://deepseek.invalid/chat", "deepseek-chat"))

    async def test_wrong_model_does_not_send_any_request(self):
        server.api_update_ai_settings(server.AiSettingsUpdate(grok_model="other/model"))
        result = await server.api_ai_rewrite_preview(server.AiRewritePreview(text=SOURCE))
        self.assertIn("Grok", result["error"])
        self.post.assert_not_called()

    async def test_duplicate_key_does_not_leave_the_application(self):
        server.api_update_ai_settings(server.AiSettingsUpdate(grok_api_key=FAKE_KEY * 2))
        result = await server.api_ai_rewrite_preview(server.AiRewritePreview(text=SOURCE))
        self.assertIn("重复", result["error"])
        self.post.assert_not_called()

    async def test_redirect_is_not_followed(self):
        self.post.return_value = response(status=307)
        text, error = await grok_rewriter._request_completion(ROUTER, FAKE_KEY, {"model": "x-ai/grok-4.6"})
        self.check_requests(1)
        self.assertEqual((text, error), ("", "HTTP 307"))

    async def test_openrouter_key_is_not_sent_to_other_endpoints(self):
        text, error = await grok_rewriter._request_completion("https://native.invalid/chat", FAKE_KEY, {})
        self.assertEqual(text, "")
        self.assertIn("接口不匹配", error)
        self.post.assert_not_called()

    async def test_inbox_summary_and_draft_use_the_same_openrouter_model(self):
        server.api_update_ai_settings(server.AiSettingsUpdate(default_provider="grok"))
        history = [SimpleNamespace(direction="incoming", text=text, media_type="", sent_at=None)
                   for text in ("读书会活动", "费用多少？")]
        self.post.side_effect = [response("活动咨询"), response("报名费20元。")]
        with (
            patch("account_inbox.service.get_owned_account", return_value=SimpleNamespace(owner_user_id=1)),
            patch("account_inbox.service.get_private_peer", return_value=True),
            patch("account_inbox.service.read_reply_history", return_value=history),
            patch("account_inbox.service.get_preferences", return_value={"prompt": ""}),
            patch("account_inbox.reply_context.HISTORY_CHARS", 60),
        ):
            draft = await AccountInboxService().generate_ai_reply(1, 2, 1)
        self.check_requests(2)
        self.assertEqual(draft["draft"], "报名费20元。")
        self.assertEqual(draft["model"], "x-ai/grok-4.6")
