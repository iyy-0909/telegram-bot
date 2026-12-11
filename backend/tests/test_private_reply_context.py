import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock

from account_inbox.reply_context import build_reply_context


def message(text, direction="incoming"):
    return SimpleNamespace(text=text, direction=direction, media_type="", media_name="", sent_at=None)


class ReplyContextTest(unittest.IsolatedAsyncioTestCase):
    async def test_earlier_details_and_later_corrections_reach_draft(self):
        rows = [message("周五六人，浦东")] + [message("收到", "outgoing") for _ in range(22)]
        rows.append(message("改成八个人，地址还是那里"))
        summarize = AsyncMock()
        result = await build_reply_context(rows, summarize)
        summarize.assert_not_awaited()
        self.assertLess(result.index("周五六人，浦东"), result.index("改成八个人"))
        self.assertEqual(result.count("收到"), 22)

    async def test_long_history_is_covered_in_order_and_latest_text_is_verbatim(self):
        rows = [message(f"标记{i:03d} " + "早" * 1200) for i in range(62)]
        summarize = AsyncMock(side_effect=lambda previous, segment: previous + "摘要")
        result = await build_reply_context(rows, summarize)
        self.assertGreater(summarize.await_count, 1)
        parts = []
        for i, call in enumerate(summarize.await_args_list):
            previous, part = call.args
            self.assertEqual(previous, "摘要" * i)
            parts.append(part)
        combined = "\n".join(parts + [result.split("最后一条客户消息")[0]])
        offsets = [combined.index(f"标记{i:03d}") for i in range(len(rows))]
        self.assertEqual(offsets, sorted(offsets))
        self.assertIn(rows[-1].text, result)
