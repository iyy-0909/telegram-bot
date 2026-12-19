import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from auth.tenant import tenant_scope
from bot.grok_rewriter import rewrite_text
from bot.grok_adaptive import ADAPTIVE_PROMPT


SOURCE = "朋友来这里聚会，聊到一半想唱歌，包厢里就有音响。"
EDIT = "聊着聊着想唱歌？朋友聚会的包厢里就有音响。"
CONTACT = "小包厢 680元/场\n酒水另算\n地址：青石路云朵广场\n预约：@example_demo\nhttps://t.me/demo\n#聚会"


class AdaptiveTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(tenant_scope(22))
        stack.enter_context(patch("db.crud_settings.get_ai_provider_config",
                                  return_value={"api_key": "offline", "model": "grok-4.6"}))
        self.common = stack.enter_context(patch("db.crud_settings.get_ai_common_rewrite_rules",
            return_value="高比例也只轻微润色\n原词保护：蓝桔灯"))
        self.templates = stack.enter_context(patch("db.crud_ai_prompts.get_routing_prompts"))
        self.request = stack.enter_context(patch("bot.grok_rewriter._request_completion", new_callable=AsyncMock))
        self.task = SimpleNamespace(ai_rewrite_enabled=True, owner_user_id=22, ai_prompt_mode="auto",
                                    ai_rewrite_provider="grok", ai_rewrite_max_chars=800)

    async def test_full_body_is_one_input_and_ratio_does_not_leak_into_prompt(self):
        source = SOURCE + "\n\n蓝桔灯\n" + CONTACT
        expected = source.replace(SOURCE, EDIT)
        self.request.return_value = (expected, None)
        for ratio in (0, 70, 100):
            self.task.ai_rewrite_ratio = ratio
            details = {}
            self.assertEqual(await rewrite_text(self.task, source, details=details), (expected, None))
            self.assertEqual(details["rewrite_mode"], "adaptive")
            system, user = self.request.await_args.args[2]["messages"]
            self.assertTrue(system["content"].startswith(ADAPTIVE_PROMPT))
            self.assertIn("蓝桔灯", system["content"])
            self.assertNotIn("高比例也只轻微润色", system["content"])
            self.assertNotIn("70%", system["content"])
            self.assertEqual(user, {"role": "user", "content": source})
        self.assertEqual(self.request.await_count, 3)
        self.common.assert_called_with(owner_user_id=22)
        self.templates.assert_not_called()

    async def test_retry_keeps_the_new_voice_and_protects_serious_details(self):
        self.request.side_effect = [(EDIT + " 3", None), (EDIT, None)]
        self.assertEqual(await rewrite_text(self.task, SOURCE), (EDIT, None))
        self.assertEqual(self.request.await_count, 2)
        for call in self.request.await_args_list:
            system, user = call.args[2]["messages"]
            self.assertIn("反差或自嘲", system["content"])
            self.assertIn("严肃通知、投诉、风险提醒和纯资料保持直接克制", system["content"])
            self.assertIn("不新增露骨细节", system["content"])
            self.assertEqual(user["content"], SOURCE)
        self.assertIn("风趣", self.request.await_args.args[2]["messages"][0]["content"])

    async def test_plain_preview_needs_no_layout_or_emoji(self):
        from api.server import AiRewritePreview, api_ai_rewrite_preview
        text = "\n\n".join([SOURCE + "\n朋友聚会。"] * 5)
        changed = text.replace("朋友来这里", "朋友到这里", 1)
        self.request.return_value = changed, None
        result = await api_ai_rewrite_preview(AiRewritePreview(text=text))
        self.assertEqual(result["text"], changed)
        self.assertEqual(result["rewrite_attempts"], 1)
        self.assertEqual(result["rewrite_status"], "changed")

    async def test_unchanged_data_is_not_marked_as_a_rewrite(self):
        self.request.return_value = CONTACT, None
        details = {}
        self.assertEqual(await rewrite_text(self.task, CONTACT, details=details), (CONTACT, None))
        self.assertEqual(details["rewrite_status"], "preserved")

    async def test_retry_preserves_facts_terms_and_contacts(self):
        source = SOURCE + "\n蓝桔灯\n" + CONTACT
        expected = source.replace(SOURCE, EDIT)
        for before, after in [("680元", "680美元"), ("小包厢", "大包厢"), ("另算", "包含"),
                              ("蓝桔灯", "蓝灯"), ("青石路", "白石路"), ("#聚会", "#聚餐"),
                              ("@example_demo", "@example_demo2"), ("t.me/demo", "t.me/other")]:
            with self.subTest(before=before):
                self.request.side_effect = [(expected.replace(before, after), None), (expected, None)]
                details = {}
                self.assertEqual(await rewrite_text(self.task, source, details=details), (expected, None))
                self.assertEqual(details["rewrite_attempts"], 2)
                self.assertIn(details["retry_reason"], details["rewrite_prompt"])

    async def test_failure_never_sends_invalid_content_or_raw_errors(self):
        for bad in ("", "[[SKIP]]", "抱歉，我无法处理", '{"segments":[]}', "短", "正文" * 450):
            self.request.return_value = bad, None
            result, error = await rewrite_text(self.task, SOURCE)
            self.assertEqual(result, SOURCE)
            self.assertTrue(error)
        self.request.side_effect = RuntimeError("private")
        self.assertNotIn("private", (await rewrite_text(self.task, SOURCE))[1])

    def prepare_cleanup(self):
        self.task.remove_contact_lines = True
        self.enterContext(patch("bot.content_processor.get_filter_keywords", return_value=[]))
        self.enterContext(patch("bot.content_processor.get_contact_rule_config",
                                return_value={"keywords": ["电话", "微信", "联系"]}))

    async def test_clean_before_locking_facts_then_repair_and_append_new_footer(self):
        from bot.content_processor import process_content_async
        self.prepare_cleanup()
        self.task.selected_link_template_group_id = 7
        self.request.return_value = "周末场次有限，人数要提前确认。\n小包厢 680元/场，酒水另算。", None
        source = ("周末场次有限，想订请联系 @old_shop。人数要提前确认。\n"
                  "小包厢 680元/场，微信：demo_123，酒水另算。\n电话：138 0013 8000")
        with patch("bot.content_processor.get_template_part", side_effect=["", "", "新客服 @new_shop"]):
            result = await process_content_async(source, self.task)
        self.assertTrue(result["ai_rewritten"], result)
        self.assertEqual(result["text"], self.request.return_value[0] + "\n\n新客服 @new_shop")
        system, user = self.request.await_args.args[2]["messages"]
        self.assertIn("补写一句自然的过渡", system["content"])
        self.assertNotIn("保留所有账号", system["content"])
        self.assertEqual(user["content"], result["_link_source_text"])
        for token in ("old_shop", "demo_123", "138", "new_shop"):
            self.assertNotIn(token, str([system, user]))

    async def test_cleanup_only_contacts_no_post_even_with_footer(self):
        from bot.content_processor import process_content_async
        self.prepare_cleanup()
        for raw in ("预约：@old_shop", "加微 信：a123456", "QQ：789123456",
                    "old@site.example", "https://t.me/demo_bot?start=abc", "私信我", "ＶＸ：ｂｏｏｋ１２３"):
            with self.subTest(raw=raw):
                self.assertTrue((await process_content_async(raw, self.task))["blocked"])
        self.request.assert_not_awaited()

    async def test_contact_regeneration_retries_then_obeys_failure_policy(self):
        from bot.content_processor import process_content_async
        self.prepare_cleanup()
        for policy in ("fallback", "skip"):
            self.task.ai_rewrite_failure_mode = policy
            self.request.side_effect = [(EDIT + " 薇信：new_shop", None), (EDIT + " 请私聊", None)]
            result = await process_content_async(SOURCE + "\nVX：old_shop", self.task)
            self.assertEqual(result["blocked"], policy == "skip")
            self.assertEqual(result["text"], SOURCE)
            self.assertIn("仍含旧联系方式", self.request.await_args.args[2]["messages"][0]["content"])
        self.assertEqual(self.request.await_count, 4)

    async def test_cleanup_disabled_preserves_source_contact(self):
        from bot.content_processor import process_content_async
        self.prepare_cleanup()
        self.task.remove_contact_lines = False
        self.request.return_value = CONTACT, None
        result = await process_content_async(CONTACT, self.task)
        self.assertEqual(result["text"], CONTACT)
        self.assertNotIn("任务已选择删除", self.request.await_args.args[2]["messages"][0]["content"])

    async def test_fixed_mode_does_not_send_destination_template_to_cleanup(self):
        from bot.content_processor import process_content_async
        self.prepare_cleanup()
        self.task.ai_prompt_mode = "fixed"
        self.task.ai_rewrite_ratio = 10
        self.request.return_value = EDIT, None
        with patch("bot.content_processor.get_template_part", side_effect=["", "", "新客服 @new_shop"]), \
             patch("db.crud_ai_prompts.get_prompt_content_for_task", return_value="编辑 {{content}}"):
            result = await process_content_async(SOURCE + "\n@old_shop", self.task)
        self.assertTrue(result["text"].endswith("新客服 @new_shop"))
        messages = self.request.await_args.args[2]["messages"]
        self.assertIn("任务已选择删除", messages[0]["content"])
        self.assertNotIn("_shop", str(messages))

    def test_hidden_source_contact_cannot_be_recovered_by_link_mapping(self):
        from bot.entity_formatter import _post_link_edits, should_suppress_source_link_restore
        from telethon.tl.types import MessageEntityTextUrl
        self.prepare_cleanup()
        url = "https://t.me/old_shop"
        post = url + "/128"
        entities = [MessageEntityTextUrl(0, 2, url), MessageEntityTextUrl(2, 2, post)]
        def render():
            return _post_link_edits("咨询文章", "咨询文章", entities, self.task, "@target",
                                    {"unmatched_action": "keep"}, ())

        text, links = render()
        self.assertEqual(text, "文章")
        self.assertEqual([item["url"] for item in links], [post])
        self.assertTrue(should_suppress_source_link_restore({"url": url}, self.task, {"remove_links": False}))
        self.task.remove_contact_lines = False
        self.assertEqual(len(render()[1]), 2)

    def test_narrative_mentions_survive_default_rules_but_not_custom_filters(self):
        from bot.content_processor import process_content
        from db.crud_templates import DEFAULT_CONTACT_RULE_CONFIG
        self.prepare_cleanup()
        line = "在TG上看到的消息，说朋友加了微信，当天稍微有点冷。"
        source = line + "\n🤖双向：@service123\n🌐 频道：https://t.me/old_shop"
        with patch("bot.content_processor.get_contact_rule_config", return_value=DEFAULT_CONTACT_RULE_CONFIG):
            self.assertEqual(process_content(source, self.task, apply_templates=False)["text"], line)
        with patch("bot.content_processor.get_contact_rule_config", return_value={"keywords": ["微信"]}):
            self.assertTrue(process_content(source, self.task, apply_templates=False)["blocked"])
