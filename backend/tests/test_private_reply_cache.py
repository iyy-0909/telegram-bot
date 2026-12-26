"""Incremental draft summaries, using ordered synthetic messages only."""
import asyncio
import os
import re
import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from account_inbox import reply_context, service
from account_inbox.reply_context import ReplySummaryCache


def message(i, size=100):
    return SimpleNamespace(id=i, telegram_message_id=i, direction="incoming", sent_at=None,
                           text=f"M{i:04d}" + "字" * size, media_type="", media_name="")


def markers(value):
    return re.findall(r"M\d{4}", value)


def combine(previous, segment):
    return " ".join(markers(previous) + markers(segment))


class ReplySummaryCacheTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.enterContext(patch.object(reply_context, "HISTORY_CHARS", 330))
        self.cache = ReplySummaryCache()
        self.dialog = 11, 1, 7
        self.rows = [message(i) for i in range(12)]
        self.summarize = AsyncMock(side_effect=combine)

    async def context(self, *, dialog=None, settings=()):
        result = await self.cache.context(self.rows, self.summarize, dialog=dialog or self.dialog, settings=settings)
        # Every input occurs exactly once in message order before the explicit quote.
        transcript, last = result.split("最后一条客户消息")
        self.assertEqual(markers(transcript), [row.text[:5] for row in self.rows])
        newest = next(row for row in reversed(self.rows) if row.direction == "incoming")
        self.assertIn(newest.text, last)
        return result

    async def test_append_only_newly_displaced_rows_and_reuse_an_unchanged_prefix(self):
        self.rows[-1].direction = "outgoing"
        first = await self.context()
        self.assertGreater(self.summarize.await_count, 2)
        self.summarize.reset_mock()
        self.assertEqual(await self.context(), first)
        self.summarize.assert_not_awaited()
        self.rows.append(message(12))
        await self.context()
        self.summarize.assert_awaited_once()
        prior, segment = self.summarize.await_args.args
        self.assertEqual(markers(segment), ["M0010"])
        self.assertEqual(markers(prior), [row.text[:5] for row in self.rows[:10]])
        self.rows[-1].text = "M9912" + "更" * 100
        self.summarize.reset_mock()
        self.assertIn(self.rows[-1].text, await self.context())
        self.summarize.assert_not_awaited()

    async def test_old_edits_deletion_and_identity_changes_invalidate_affected_summaries(self):
        await self.context()
        for attribute, replacement in [
            ("text", "M9001" + "新" * 100), ("direction", "outgoing"), ("telegram_message_id", 101),
            ("id", 909), ("media_type", "photo"), ("media_name", "demo.jpg"), ("sent_at", "later"),
        ]:
            self.summarize.reset_mock()
            setattr(self.rows[1], attribute, replacement)
            await self.context()
            self.assertEqual(self.summarize.await_args_list[0].args[0], "")
        del self.rows[1]
        self.summarize.reset_mock()
        await self.context()
        self.assertGreater(self.summarize.await_count, 0)
        self.rows.insert(0, message(91))
        await self.context()

    async def test_no_reuse_across_owner_account_dialog_or_prompt_and_model(self):
        for dialog in (self.dialog, (22, 1, 7), (11, 2, 7), (11, 1, 8)):
            self.summarize.reset_mock()
            await self.context(dialog=dialog)
            self.assertEqual(self.summarize.await_args_list[0].args[0], "")
        self.summarize.reset_mock()
        await self.context()
        self.summarize.assert_not_awaited()
        for settings in (("model A", "style"), ("model B", "style"), ("model B", "revised")):
            self.summarize.reset_mock()
            await self.context(settings=settings)
            self.assertEqual(self.summarize.await_args_list[0].args[0], "")

    async def test_concurrent_identical_requests_share_work_different_dialogs_never_wait_on_each_other(self):
        started, release = asyncio.Event(), asyncio.Event()
        async def delayed(previous, segment):
            started.set()
            await release.wait()
            return combine(previous, segment)
        self.summarize.side_effect = delayed
        tasks = [asyncio.create_task(self.context()) for _ in range(4)]
        await asyncio.wait_for(started.wait(), 2)
        other = AsyncMock(side_effect=combine)
        await asyncio.wait_for(self.cache.context(self.rows, other, dialog=(11, 2, 7), settings=()), 2)
        release.set()
        results = await asyncio.gather(*tasks)
        self.assertEqual(len(set(results)), 1)
        self.assertEqual(self.summarize.await_count, other.await_count)

    async def test_failed_or_cancelled_summary_is_not_published(self):
        for failure in (" ", RuntimeError("offline failure"), asyncio.CancelledError()):
            self.summarize.side_effect = ["incomplete", failure]
            with self.assertRaises((ValueError, RuntimeError, asyncio.CancelledError)):
                await self.context()
            self.assertFalse(self.cache._entries)
        self.summarize = AsyncMock(side_effect=combine)
        await self.context()
        self.assertEqual(self.summarize.await_args_list[0].args[0], "")

    async def test_lru_expiry_and_account_removal_clear_private_data(self):
        clock = self.enterContext(patch.object(reply_context, "time"))
        clock.monotonic.return_value = 100
        self.cache = ReplySummaryCache(capacity=2, ttl=10)
        await self.context()
        await self.context(dialog=(11, 2, 7))
        await self.context(dialog=(11, 3, 7))
        self.assertNotIn(self.dialog, self.cache._entries)
        self.assertEqual(len(self.cache._entries), 2)
        self.cache.discard_account(2)
        self.assertEqual(list(self.cache._entries), [(11, 3, 7)])
        clock.monotonic.return_value = 110
        self.cache.expire()
        self.assertFalse(self.cache._entries)
        async def unload(previous, segment):
            self.cache.discard_account(1)
            return combine(previous, segment)
        self.summarize.side_effect = unload
        await self.context()
        self.assertFalse(self.cache._entries)


class InboxDraftReuseTest(unittest.IsolatedAsyncioTestCase):
    async def test_1000_messages_reuse_only_summaries_and_invalidate_on_effective_config_change(self):
        rows = [message(i, 500) for i in range(1000)]
        account = SimpleNamespace(id=5, owner_user_id=10)
        peer = SimpleNamespace(telegram_user_id="22")
        profile = dict(kind="compatible", base_url="https://example.invalid/v1",
                       api_key="offline", model="example", inbox_prompt="demo")
        preferences = {"prompt": "格式一"}
        self.enterContext(patch.dict(os.environ, INBOX_PARLANT_URL=""))
        for method, value in (
            ("get_owned_account", account), ("get_private_peer", peer), ("read_reply_history", rows),
            ("get_default_ai_provider", "ai_offline"), ("get_ai_provider_config", profile),
            ("get_setting", ""), ("get_preferences", preferences),
        ):
            self.enterContext(patch.object(service, method, return_value=value))
        drafts, summaries = [], []
        async def completion(provider, config, payload):
            text = payload["messages"][-1]["content"]
            if payload["max_completion_tokens"] == 1500:
                summaries.append(len(markers(text)))
                return "历史摘要", None
            drafts.append(text)
            return f"草稿{len(drafts)}", None
        self.enterContext(patch.object(service, "request_provider_completion", completion))
        svc = service.AccountInboxService()
        async def generate():
            return (await svc.generate_ai_reply(5, 7, 10))["draft"]
        self.assertEqual(await generate(), "草稿1")
        self.assertGreater(len(summaries), 10)
        self.assertEqual(sum(summaries) + len(markers(drafts[0].split("最后一条客户消息")[0])), 1000)
        summaries.clear()
        self.assertEqual(await generate(), "草稿2")
        self.assertFalse(summaries)
        self.assertEqual(drafts[0], drafts[1])
        rows.append(message(1000, 500))
        await generate()
        self.assertEqual(summaries, [1])
        self.assertIn(rows[-1].text, drafts[-1])
        for source, key, value in [
            (profile, "model", "changed"), (profile, "base_url", "https://new.invalid/v1"),
            (profile, "inbox_prompt", "new style"), (preferences, "prompt", "格式二"),
        ]:
            summaries.clear()
            source[key] = value
            await generate()
            self.assertGreater(len(summaries), 10)
