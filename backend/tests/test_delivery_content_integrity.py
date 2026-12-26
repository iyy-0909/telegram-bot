"""Check the content at the outgoing API boundary, not just the editor."""
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from bot import bot_sender, cloner, content_processor as processor, grok_rewriter


def completion(content, **choice):
    response = MagicMock()
    reply = response.__aenter__.return_value
    reply.status = 200
    reply.json = AsyncMock(return_value={"choices": [{"message": {"content": content}, **choice}]})
    return response


class MessageLengthTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.task = SimpleNamespace(owner_user_id=1, remove_contact_lines=False, ai_rewrite_enabled=False)
        self.enterContext(patch.object(processor, "get_filter_keywords", return_value=[]))
        self.post = self.enterContext(patch.object(bot_sender, "request_post",
                                                  return_value={"ok": True, "result": {"message_id": 91}}))

    async def test_plain_text_and_footer_survive_to_the_outgoing_request(self):
        raw = "文" * 1400 + "核对尾部"
        result = await processor.process_content_async(raw, self.task, has_media=False)
        await bot_sender.bot_send_prepared("fake", "@target", cloner.build_processed_text_payload(result))
        self.assertEqual(self.post.call_args.args[1], "sendMessage")
        self.assertEqual(self.post.call_args.args[2]["text"], raw)
        self.assertEqual(processor.process_content(raw, self.task)["text"], raw)
        with patch.object(processor, "get_template_part",
                          side_effect=lambda _, part: "<b>结尾</b>" if part == "footer" else ""):
            composed = await processor.process_content_async(raw, self.task, has_media=False)
        self.assertTrue(composed["text"].endswith("<b>结尾</b>"))
        self.assertIn(raw, composed["text"])

    async def test_long_link_destination_is_not_counted_as_visible_characters(self):
        html = '<a href="https://example.invalid/' + "x" * 5000 + '">正文 &amp; 预约</a>'
        parts = {"text": "原文", "content_html": "原文", "template_footer_html": "<b>底部</b>",
                 "parse_mode": "HTML", "_protect_caption": True}
        payload = cloner.build_processed_text_payload(parts)
        self.assertTrue(payload["_protect_caption"])
        restored = processor.compose_content_templates_html(payload, html)
        self.assertEqual(restored, html + "\n\n<b>底部</b>")
        await bot_sender.bot_send_prepared("fake", "@target", {"text": restored, "parse_mode": "HTML"})
        self.assertEqual(self.post.call_args.args[2]["text"], restored)
        self.assertEqual(processor.visible_length("🗓&amp;<b>字</b>", "HTML"), 4)

    async def test_oversize_text_and_album_are_not_cut_or_sent(self):
        for files, size in [([], 4096), (["one"], 1024), (["one", "two"], 1024)]:
            with self.subTest(files=files):
                with self.assertRaisesRegex(bot_sender.MessageLengthError, str(size)):
                    await bot_sender.bot_send_prepared("fake", "@target", {
                        "type": "album" if files else "text", "files": files,
                        "text": "<b>" + "文" * (size - 1) + "😀</b>", "parse_mode": "HTML",
                    })
        self.post.assert_not_called()
        text = "文" * 4094 + "😀"
        await bot_sender.bot_send_prepared("fake", "@target", {"text": text})
        self.assertEqual(self.post.call_args.args[2]["text"], text)
        with patch.object(bot_sender, "bot_send_album", new_callable=AsyncMock) as send:
            await bot_sender.bot_send_prepared("fake", "@target", {
                "type": "album", "files": ["a", "b"], "text": "字" * 1024,
            })
            self.assertEqual(send.call_args.kwargs["caption"], "字" * 1024)

    async def test_incomplete_answer_explicitly_skips_or_falls_back(self):
        task = self.task
        task.ai_rewrite_enabled = True
        task.ai_prompt_mode = "fixed"
        task.ai_rewrite_provider = "deepseek"
        with (patch("db.crud_settings.get_ai_provider_config",
                    return_value={"api_key": "offline", "model": "deepseek-chat"}),
              patch("db.crud_ai_prompts.get_prompt_content_for_task", return_value="保留原意"),
              patch.object(grok_rewriter, "build_common_rewrite_rules", return_value=""),
              patch("aiohttp.ClientSession.post", side_effect=lambda *a, **k: completion(
                  "文章只写到一半", finish_reason="length"))):
            for policy in ("skip", "fallback"):
                task.ai_rewrite_failure_mode = policy
                result = await processor.process_content_async("应保留的整篇原文", task, has_media=False)
                self.assertEqual(result["blocked"], policy == "skip")
                self.assertIn("length", result.get("filter_detail") or result.get("ai_rewrite_error") or "")
                self.assertEqual(result["text"], "应保留的整篇原文")
            self.post.assert_not_called()

    async def test_finish_reason_contract_allows_only_stop_or_legacy_omission(self):
        for reason in ("length", "content_filter", "aborted", "insufficient_system_resource", None, "tool_calls"):
            with self.subTest(reason=reason), patch("aiohttp.ClientSession.post", return_value=completion(
                "片段", finish_reason=reason,
            )):
                content, error = await grok_rewriter._request_completion("https://offline.invalid", "fake", {})
                self.assertEqual(content, "")
                self.assertTrue(error)
        for choice in ({}, {"finish_reason": "stop"}):
            with patch("aiohttp.ClientSession.post", return_value=completion("完整", **choice)):
                self.assertEqual(await grok_rewriter._request_completion(
                    "https://offline.invalid", "fake", {}), ("完整", None))
        with patch("aiohttp.ClientSession.post", return_value=completion("缺少状态")):
            self.assertTrue((await grok_rewriter._request_completion(
                "https://offline.invalid", "fake", {}, require_stop=True))[1])
