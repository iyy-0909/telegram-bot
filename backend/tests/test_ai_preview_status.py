import asyncio
import json
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from api.server import AiRewritePreview, api_ai_rewrite_preview, _preview_chunks, stream_ai_rewrite_preview
from auth.tenant import current_tenant_user_id, tenant_scope


class AiPreviewStatusTests(unittest.IsolatedAsyncioTestCase):
    async def test_preview_heartbeat_preserves_json_and_tenant_without_resubmitting(self):
        release = asyncio.Event()
        owners = []

        async def rewrite(task, text, *, details):
            owners.append((task.owner_user_id, current_tenant_user_id()))
            await release.wait()
            details.update(rewrite_status="changed")
            return "📚 " + text, None

        with patch("bot.grok_rewriter.rewrite_text", side_effect=rewrite), tenant_scope(7):
            stream = _preview_chunks(AiRewritePreview(text="读书会"), interval=0.01)
            first = await anext(stream)
            self.assertEqual(first, b" ")
            release.set()
            body = first + b"".join([part async for part in stream])
        self.assertEqual(owners, [(7, 7)])
        result = json.loads(body)
        self.assertEqual(result["original_text"], "读书会")
        self.assertEqual(result["text"], "📚 读书会")
        self.assertEqual(result["rewritten_text"], result["text"])
        self.assertEqual(result["rewrite_status"], "changed")
        self.assertIsNone(result["error"])

    async def test_invalid_request_is_rejected_before_starting_stream(self):
        with self.assertRaises(HTTPException) as exc:
            await stream_ai_rewrite_preview(AiRewritePreview(text="   "))
        self.assertEqual(exc.exception.status_code, 422)

    async def test_failed_model_keeps_specific_error_and_no_cache(self):
        with patch("bot.grok_rewriter.rewrite_text", return_value=("原文", "模型额度不足（402）")), tenant_scope(1):
            response = await stream_ai_rewrite_preview(AiRewritePreview(text="原文"))
            body = json.loads(b"".join([chunk async for chunk in response.body_iterator]))
        self.assertEqual(response.media_type, "application/json")
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertEqual(response.headers["x-accel-buffering"], "no")
        self.assertEqual(body["error"], "模型额度不足（402）")
        self.assertEqual(body["text"], "")
        self.assertEqual(body["rewritten_text"], "")
        self.assertEqual(body["status"], "failed")

    async def test_disconnect_and_deadline_both_stop_pending_preview(self):
        for disconnect in (True, False):
            stopped = asyncio.Event()

            async def rewrite(*args, **kwargs):
                try:
                    await asyncio.Event().wait()
                finally:
                    stopped.set()

            with self.subTest(disconnect=disconnect), tenant_scope(1), patch(
                "bot.grok_rewriter.rewrite_text", side_effect=rewrite
            ):
                stream = _preview_chunks(AiRewritePreview(text="原文"), interval=0.01,
                                         deadline=10 if disconnect else 0.05)
                if disconnect:
                    self.assertEqual(await anext(stream), b" ")
                    await stream.aclose()
                else:
                    result = json.loads(b"".join([part async for part in stream]))
                    self.assertIn("超时", result["error"])
                    self.assertEqual(result["text"], "")
                self.assertTrue(stopped.is_set())

    async def test_preview_unexpected_errors_do_not_leak_input_or_internal_messages(self):
        for failure in (RuntimeError("private-value"), ("bad" + chr(0xd800), None)):
            with self.subTest(failure=type(failure).__name__), tenant_scope(2), patch(
                "bot.grok_rewriter.rewrite_text", side_effect=[failure]
            ):
                stream = _preview_chunks(AiRewritePreview(text="原文"))
                result = json.loads(b"".join([part async for part in stream]))
                self.assertEqual(result["rewrite_status"], "failed")
                self.assertEqual(result["text"], "")
                self.assertNotIn("private-value", str(result))

    async def test_failed_or_unchanged_preview_never_labels_original_as_a_result(self):
        for status in ("unchanged", "failed"):
            with self.subTest(status=status):
                async def rewrite(_task, text, *, details):
                    details.update(rewrite_status=status, rewrite_attempts=2,
                                   rewrite_error="第 2 段未保留原文数字")
                    return text, "未生成有效改写，请检查原文数字"

                with patch("bot.grok_rewriter.rewrite_text", side_effect=rewrite), tenant_scope(1):
                    response = await api_ai_rewrite_preview(AiRewritePreview(text="原文100元"))
                self.assertEqual(response["text"], "")
                self.assertTrue(response["error"])
                self.assertEqual(response["rewrite_status"], status)
                self.assertEqual(response["rewrite_attempts"], 2)

    async def test_intentional_preservation_has_explicit_status_and_reason(self):
        async def rewrite(_task, text, *, details):
            details.update(rewrite_status="preserved", rewrite_reason="分析识别为无需整理的固定信息，按规则保留原文")
            return text, None

        with patch("bot.grok_rewriter.rewrite_text", side_effect=rewrite), tenant_scope(1):
            response = await api_ai_rewrite_preview(AiRewritePreview(text="原文100元", rewrite_ratio=0))
        self.assertEqual(response["text"], "原文100元")
        self.assertIsNone(response["error"])
        self.assertEqual(response["rewrite_status"], "preserved")
        self.assertIn("固定信息", response["rewrite_reason"])

    async def test_changed_preview_passes_diagnostics_without_losing_output(self):
        async def rewrite(task, _text, *, details):
            self.assertEqual(task.owner_user_id, 1)
            details.update(rewrite_status="changed", analysis_fallback=True,
                           analysis_error="分析返回的段落编号不匹配")
            return "每份100元，欢迎了解。", None

        with patch("bot.grok_rewriter.rewrite_text", side_effect=rewrite), tenant_scope(1):
            response = await api_ai_rewrite_preview(AiRewritePreview(text="价格100元"))
        self.assertEqual(response["rewrite_status"], "changed")
        self.assertEqual(response["text"], "每份100元，欢迎了解。")
        self.assertTrue(response["analysis_fallback"])
        self.assertIn("段落编号", response["analysis_error"])


if __name__ == "__main__":
    unittest.main()
