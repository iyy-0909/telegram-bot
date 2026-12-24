import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from bot import support_bot
from bot.content_processor import has_template_html, sanitize_template_html


class EditorDeliveryTests(unittest.IsolatedAsyncioTestCase):
    def test_template_keeps_only_well_formed_custom_emoji_and_encodes_link_once(self):
        emoji = '<tg-emoji emoji-id="5368324170671202286">⭐</tg-emoji>'
        self.assertTrue(has_template_html(emoji))
        self.assertEqual(sanitize_template_html(emoji), emoji)
        self.assertEqual(sanitize_template_html('<a href="https://example.org?a=1&b=2">详情</a>'),
                         '<a href="https://example.org?a=1&amp;b=2">详情</a>')
        for bad in ['-1', '0', '1" href="bad', '9223372036854775808']:
            self.assertNotIn("<tg-emoji", sanitize_template_html(emoji.replace("5368324170671202286", bad)))

    async def test_welcome_and_off_hours_modes_are_independent(self):
        customer = SimpleNamespace(id=1, blocked=False, telegram_chat_id=11, telegram_user_id=11)
        settings = support_bot.support_bot_settings(dict(
            welcome_message="<b>原样发送</b>", welcome_text_type="plain",
            off_hours_message="<b>稍后回复</b>", off_hours_is_html=True,
        ))
        with (
            patch.object(support_bot, "upsert_customer", return_value=(customer, False)),
            patch.object(support_bot, "get_or_create_conversation", return_value=SimpleNamespace(id=2)),
            patch.object(support_bot, "add_support_message"),
            patch.object(support_bot, "forward_customer_message_to_group", new=AsyncMock()),
            patch.object(support_bot, "is_outside_business_hours", return_value=True),
            patch.object(support_bot, "send_telegram_by_type", new=AsyncMock(return_value={})) as send,
        ):
            for text in ("/start", "你好"):
                await support_bot.handle_private_customer_message(
                    {"chat": {"id": 11}, "from": {"id": 11}, "text": text}, settings, "dummy"
                )
        self.assertEqual([call.args[3] for call in send.await_args_list], [
            {"text": "<b>原样发送</b>"}, {"text": "<b>稍后回复</b>", "parse_mode": "HTML"},
        ])
