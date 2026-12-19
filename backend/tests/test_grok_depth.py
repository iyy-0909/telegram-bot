import json
from contextlib import ExitStack
from types import SimpleNamespace
from unittest import IsolatedAsyncioTestCase
from unittest.mock import AsyncMock, patch

from bot import grok_rewriter as gr
from bot.ai_prompt_routing import fallback_analysis, prompt_presets, split_source
from bot.ai_rewrite_depth import required_terms, validate_grok_depth
from bot.content_processor import compose_content_templates_html, process_content_async
from db.crud_settings import (
    DEFAULT_AI_COMMON_REWRITE_RULES, DEFAULT_AI_REWRITE_PROMPT,
    DEEPSEEK_COMMON_RULES, DEEPSEEK_FIXED_STYLE,
)


PROSE = "以前朋友来这里唱歌，经常担心声音太吵，聊起天来得一直扯着嗓子喊。"
NEW = "想边唱边聊的朋友，过去总怕这里太闹，说句话都得靠喊。"
INFO = "小包厢 680元/场\n大包厢 980元/场\n酒水另算\n地址：青石路云朵广场\n预约：@example_demo\n暗号：蓝桔灯"
SOURCE = PROSE + "\n微醺局\n" + INFO
GOOD = NEW + "\n微醺局\n" + INFO
RULES = DEFAULT_AI_COMMON_REWRITE_RULES + "\n原词保护：微醺局|蓝桔灯\n保留自定义口吻。"


def task(ratio=80, mode="fixed", provider="grok", **options):
    return SimpleNamespace(ai_rewrite_enabled=True, ai_prompt_mode=mode, ai_rewrite_provider=provider,
                           ai_rewrite_ratio=ratio, ai_rewrite_max_chars=800, owner_user_id=1, **options)


def reply(text):
    return json.dumps({"segments": [{"id": 1, "text": text}]}, ensure_ascii=False), None


def analysis_of(text):
    return json.dumps(fallback_analysis(split_source(text)[1]), ensure_ascii=False), None


class GrokDepthTests(IsolatedAsyncioTestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        gr.reset_rewrite_runtime_state()
        self.addCleanup(gr.reset_rewrite_runtime_state)
        self.config = stack.enter_context(patch("db.crud_settings.get_ai_provider_config",
                                                return_value={"api_key": "native-offline", "model": "grok-4.6"}))
        self.common = stack.enter_context(patch("db.crud_settings.get_ai_common_rewrite_rules", return_value=RULES))
        self.style = stack.enter_context(patch("db.crud_ai_prompts.get_prompt_content_for_task", return_value=DEFAULT_AI_REWRITE_PROMPT))
        stack.enter_context(patch("db.crud_ai_prompts.get_routing_prompts", return_value={}))
        self.request = stack.enter_context(patch("bot.grok_rewriter._request_completion", new_callable=AsyncMock))

    def test_grok_levels_remove_conflicting_builtins_without_replacing_owner_rules(self):
        for ratio, expected in [(0, "仅排版"), (1, "轻微润色"), (20, "轻微润色"), (21, "优化措辞"),
                                (40, "优化措辞"), (41, "明显改写"), (60, "明显改写"), (61, "深度改写"),
                                (70, "深度改写"), (80, "深度改写"), (99, "深度改写"), (100, "保留事实重新创作")]:
            for layout in gr.AI_LAYOUT_VARIANTS:
                with self.subTest(ratio=ratio, layout=layout["key"]):
                    prompt, _ = gr.build_prompt(task(ratio), SOURCE, layout)
                    self.assertIn(f"【Grok 改写比例：{ratio}%】{expected}", prompt)
                    self.assertIn("保留自定义口吻", prompt)
                    self.assertIn("青石路云朵广场", prompt)
                    self.assertEqual(prompt.count(PROSE), 1)
                    self.assertNotIn("不得大幅改写", prompt)
                    self.assertNotIn("不进行独立创作或大幅重写", prompt)
        original, _ = gr.build_prompt(task(100, provider="deepseek"), SOURCE)
        self.assertIn("不得大幅改写", original)
        self.assertNotIn("【Grok 改写比例", original)
        self.assertEqual(self.common.return_value, RULES)
        self.assertEqual(self.style.return_value, DEFAULT_AI_REWRITE_PROMPT)

    def test_saved_original_defaults_use_new_grok_style_and_keep_owner_additions(self):
        self.common.return_value = DEEPSEEK_COMMON_RULES + "\n原词保护：微醺局"
        self.style.return_value = DEEPSEEK_FIXED_STYLE
        prompt, _ = gr.build_prompt(task(70), SOURCE)
        self.assertIn("读者在手机上", prompt)
        self.assertIn("不要沿着原句逐词换近义词", prompt)
        self.assertIn("原词保护：微醺局", prompt)
        self.assertNotIn("不得大幅改写", prompt)
        self.assertNotIn("{{", prompt)
        self.assertEqual(prompt.count(PROSE), 1)

    async def test_grok_routed_uses_each_preset_and_shared_rules_once(self):
        expected = {"product": "起价", "promotion": "排除日期", "notice": "原安排",
                    "tutorial": "可选步骤", "story": "亲历", "general": "主题边界"}
        presets = {p["content_type"]: p["content"] for p in prompt_presets()}
        self.assertEqual(expected.keys(), presets.keys())
        for category, keyword in expected.items():
            with self.subTest(category=category):
                analysis = fallback_analysis(split_source(PROSE)[1])
                analysis["segments"][0].update(content_type=category, confidence=0.95)
                self.request.side_effect = [(json.dumps(analysis), None), reply(NEW)]
                result, error = await gr.rewrite_text(task(70, "routed"), PROSE)
                self.assertIsNone(error)
                self.assertEqual(result, NEW)
                messages = self.request.await_args.args[2]["messages"]
                system = messages[0]["content"]
                self.assertEqual(system.count("读者在手机上"), 1)
                self.assertIn("【Grok 改写比例：70%】深度改写", system)
                self.assertNotIn("{{", system)
                self.assertNotIn("不得大幅改写", system)
                rule = json.loads(messages[1]["content"])[0]["rule"]
                self.assertEqual(rule, presets[category])
                self.assertIn(keyword, rule)

    async def test_actual_default_provider_drives_both_modes_and_supports_user_templates(self):
        self.style.return_value = "店铺介绍用口语。{{content}}"
        with patch("db.crud_settings.get_default_ai_provider", return_value="grok"):
            self.request.side_effect = [(GOOD, None), analysis_of(SOURCE), reply(GOOD)]
            for mode in ("fixed", "routed"):
                details = {}
                output, error = await gr.rewrite_text(task(100, mode, ""), SOURCE, details=details)
                self.assertIsNone(error)
                self.assertEqual(output, GOOD)
                self.assertIn("保留事实重新创作", details["rewrite_prompt"])
                if mode == "fixed":
                    self.assertIn("店铺介绍用口语", details["rewrite_prompt"])
                else:
                    self.assertIn("protected_details", details["rewrite_prompt"])
                    self.assertNotIn("逐段保守润色", details["rewrite_prompt"])
                    self.assertNotIn("只有这些视觉变化", details["rewrite_prompt"])
        self.assertEqual(self.request.await_count, 3)

    async def test_deep_rewrites_reject_decoration_and_retry_once_in_both_modes(self):
        unchanged = "✨ <b>推荐</b>\n" + SOURCE.replace("，", "，\n")
        for mode in ("fixed", "routed"):
            with self.subTest(mode=mode):
                self.request.reset_mock()
                self.request.side_effect = ([(unchanged, None), (GOOD, None)] if mode == "fixed" else
                                            [analysis_of(SOURCE), reply(unchanged), reply(GOOD)])
                details = {}
                text, error = await gr.rewrite_text(task(80, mode), SOURCE, details=details)
                self.assertIsNone(error)
                self.assertEqual(text, GOOD)
                self.assertTrue(details["rewrite_retried"])
                self.assertIn("正文改写不足", details["rewrite_prompt"])
                self.assertNotIn("不必大改措辞", details["rewrite_prompt"])
                self.assertEqual(self.request.await_count, 2 if mode == "fixed" else 3)

    async def test_failed_analysis_and_fixed_mode_cannot_lose_protected_values(self):
        for mode in ("fixed", "routed"):
            for bad in (GOOD.replace("微醺局", "普通聚会"), GOOD.replace("蓝桔灯", "青灯"),
                        GOOD.replace("青石路", "青山路"), GOOD.replace("@example_demo", "@example_demoX"),
                        GOOD.replace("680", "TEMP").replace("980", "680").replace("TEMP", "980"),
                        GOOD.replace("酒水另算", "含酒水"), GOOD.replace("元/场", "元/位")):
                with self.subTest(mode=mode):
                    self.request.reset_mock()
                    self.request.side_effect = ([(bad, None)] * 2 if mode == "fixed" else
                                                [("bad json", None), reply(bad), reply(bad)])
                    details = {}
                    result, error = await gr.rewrite_text(task(100, mode), SOURCE, details=details)
                    self.assertEqual(result, SOURCE)
                    self.assertTrue(error)
                    self.assertNotIn("蓝桔灯", error)
                    self.assertTrue(details["rewrite_retried"])
                    if mode == "routed":
                        self.assertTrue(details["analysis_fallback"])
                        self.assertEqual(details["rewrite_status"], "failed")
                    self.assertEqual(self.request.await_count, 2 if mode == "fixed" else 3)

    async def test_fixed_empty_skip_refusal_and_lost_prose_never_pass(self):
        for bad in ("", "[[SKIP]]", "抱歉，我无法处理这段内容。", "微醺局\n" + INFO, ["invalid"]):
            with self.subTest(value=bad[:10]):
                self.request.side_effect = [(bad, None)] * 2
                text, error = await gr.rewrite_text(task(), SOURCE)
                self.assertEqual(text, SOURCE)
                self.assertTrue(error)

    async def test_bad_analysis_group_cannot_move_prices_to_another_venue(self):
        source = "甲店\n\n人均300元\n\n乙店\n\n人均500元"
        segments = split_source(source)[1]
        analysis = fallback_analysis(segments)
        for item in analysis["segments"]:
            item["layout_group"] = 1
        swapped = {"segments": segments, "layout": {"order": [1, 7, 5, 3], "separators": ["\n\n"] * 3}}
        self.request.side_effect = [(json.dumps(data), None) for data in (analysis, swapped, swapped)]
        text, error = await gr.rewrite_text(task(80, "routed"), source)
        self.assertEqual(text, source)
        self.assertIn("门店", error)

    async def test_metadata_is_checked_but_exempt_from_prose_novelty(self):
        source = "#夜场资讯 #包间选择 #消费指南\n联系方式及预约咨询：https://example.test/demo"
        self.request.side_effect = [(source.replace("#消费指南", "#消费指南甲"), None), ("🎤 " + source, None)]
        self.assertEqual(await gr.rewrite_text(task(100), source), ("🎤 " + source, None))
        self.assertEqual(self.request.await_count, 2)

    async def test_restoring_long_link_keeps_target_href_and_reservation(self):
        source = "点此查看\n预约：@example_demo"
        restored = '<a href="https://example.test/' + "a" * 1024 + '">点此查看</a>\n预约：@example_demo'
        with patch("bot.content_processor.process_content", return_value={"blocked": False, "text": source}), \
             patch("bot.content_processor.get_template_part", return_value=""), \
             patch.object(gr, "rewrite_text", return_value=(source, None)):
            result = await process_content_async(source, task(mode="auto"))
            self.assertEqual(compose_content_templates_html(result, restored), restored)

    async def test_valid_first_output_survives_invalid_layout_retry(self):
        self.request.side_effect = [(GOOD, None), (GOOD.replace("青石路", "新路"), None)]
        with patch.object(gr, "max_recent_output_similarity", return_value=1.0):
            text, error = await gr.rewrite_text(task(), SOURCE)
        self.assertIsNone(error)
        self.assertEqual(text, GOOD)
        self.assertEqual(self.request.await_count, 2)

    async def test_zero_keeps_words_and_contact_only_copy_does_not_require_novelty(self):
        self.request.side_effect = [(GOOD, None), ("✨ " + SOURCE, None), ("<b>微醺局</b>\n" + INFO, None)]
        self.assertEqual(await gr.rewrite_text(task(0), SOURCE), ("✨ " + SOURCE, None))
        self.assertEqual(await gr.rewrite_text(task(100), "微醺局\n" + INFO), ("<b>微醺局</b>\n" + INFO, None))

    def test_terms_are_literal_and_depth_is_measured_only_on_editable_prose(self):
        self.assertEqual(required_terms("原词保护： 甲 |乙| 乙 \n原词保护:丙|A+B"), ("甲", "乙", "丙", "A+B"))
        long_fact = "云朵广场" * 100
        validate_grok_depth([(PROSE + long_fact, NEW + long_fact, [long_fact])], 100)
        for variant in (PROSE, "💬<b>" + PROSE + "</b>", PROSE.replace("朋友", "好友")):
            with self.assertRaisesRegex(ValueError, "改写不足"):
                validate_grok_depth([(PROSE, variant, [])], 80)

    async def test_never_truncate_contacts_on_caption_limit(self):
        tail = "\n预约：@example_demo"
        for mode in ("fixed", "auto"):
            for policy in ("skip", "fallback"):
                with self.subTest(mode=mode, policy=policy), patch("bot.content_processor.get_template_part", return_value=""), \
                     patch("bot.content_processor.process_content", return_value={"blocked":False,"text":SOURCE}), \
                     patch.object(gr, "rewrite_text", return_value=("文"*1024+tail, None)):
                    result = await process_content_async("未经清洗的原始信息", task(80,mode,ai_rewrite_failure_mode=policy))
                    self.assertEqual(result["blocked"], policy == "skip")
                    self.assertEqual(result["text"], SOURCE)
                    self.assertFalse(result.get("ai_rewritten"))
            long_copy = "<b>店名</b>"+"文"*1024+tail
            with patch("bot.content_processor.process_content",return_value={"blocked":False,"text":long_copy}), \
                 patch("bot.content_processor.get_template_part", return_value=""), \
                 patch.object(gr, "rewrite_text",return_value=(long_copy, "校验失败")) as rewrite:
                result = await process_content_async("未清洗原文", task(80, mode))
                self.assertTrue(result["blocked"])
                self.assertIn("@example_demo",rewrite.await_args.args[1])
                self.assertIn("@example_demo",result["text"])
