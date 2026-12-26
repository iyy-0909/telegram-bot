"""Drive installed Telethon raw builders with synthetic, local-only events."""
import asyncio
import os
import re
import unittest
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from telethon import events, types

from account_inbox import reply_context, service
from db import crud_account_inbox as inbox
from db.models import Account, AccountPrivateMessage, AccountPrivatePeer


class InboxRevisionTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.db = sessionmaker(bind=engine)
        for model in (Account, AccountPrivatePeer, AccountPrivateMessage):
            model.__table__.create(engine)
        for module in (service, inbox):
            self.enterContext(patch.object(module, "SessionLocal", self.db))
        self.enterContext(patch.object(service, "get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)))
        self.push = self.enterContext(patch.object(service, "notify_incoming"))
        self.enterContext(patch.object(reply_context, "HISTORY_CHARS", 250))
        self.enterContext(patch.dict(os.environ, INBOX_PARLANT_URL="https://example.invalid"))
        self.enterContext(patch.object(service, "get_preferences", return_value={"prompt": ""}))
        self.complete = self.enterContext(patch.object(service, "generate_with_parlant", AsyncMock()))
        self.complete.side_effect = self.model_reply
        self.stamp = datetime.now(timezone.utc)
        with self.db.begin() as db:
            for aid, owner in ((1, 11), (2, 11), (3, 22)):
                db.add(Account(id=aid, owner_user_id=owner, name="offline", session_path=f"test-{aid}"))
        self.account = inbox.get_owned_account(1, 11)
        self.peer = types.User(id=85, first_name="offline")
        self.rows = [dict(telegram_message_id=i, direction="outgoing" if i == 2 else "incoming",
                          text=f"TXT{i} " + "字" * 100, sent_at=self.stamp) for i in range(1, 8)]
        inbox.merge_private_history(self.account, self.peer, self.rows, unread_count=3)
        with self.db() as db:
            self.peer_id = db.query(AccountPrivatePeer).one().id
        self.dialog = 11, 1, self.peer_id
        self.svc = service.AccountInboxService()
        client = Mock()
        self.svc.account_manager = SimpleNamespace(clients={1: client})
        self.enterContext(patch.object(self.svc, "_sync_dialogs", AsyncMock()))
        self.svc.sync_clients()
        await asyncio.gather(*self.svc._dialog_tasks.values())
        self.handler, self.builder = next(
            call.args for call in client.add_event_handler.call_args_list if isinstance(call.args[1], events.Raw))
        await self.builder.resolve(client)

    @staticmethod
    def model_reply(url, instructions, content, key):
        if instructions == service.SUMMARY_INSTRUCTIONS:
            return " ".join(re.findall(r"TXT\d+", content))
        return "模拟草稿"

    def edit(self, mid=1, text="TXT100", *, out=False, peer=None, revision=None):
        message = types.Message(id=mid, peer_id=peer or types.PeerUser(85), out=out, message=text,
                                date=self.stamp, edit_date=revision or self.stamp + timedelta(seconds=3))
        return types.UpdateEditMessage(message=message, pts=1, pts_count=1)

    async def dispatch(self, update):
        raw = self.builder.build(update)
        self.assertIs(self.builder.filter(raw), update)
        await self.handler(raw)

    async def draft(self):
        self.complete.reset_mock()
        await self.svc.generate_ai_reply(1, self.peer_id, 11)
        return self.complete.await_args.args[2]

    async def test_live_edit_and_withdrawal_rebuild_the_real_draft_preserving_local_history(self):
        self.assertIn("TXT1 ", await self.draft())
        self.assertIn(self.dialog, self.svc._reply_summaries._entries)
        await self.draft()
        self.complete.assert_awaited_once()
        await self.dispatch(self.edit())
        self.assertNotIn(self.dialog, self.svc._reply_summaries._entries)
        await self.dispatch(self.edit(text="TXT99", revision=self.stamp))
        await self.dispatch(self.edit(2, "TXT200", out=True))
        await self.dispatch(self.edit(7, "TXT700"))
        inbox.merge_private_history(self.account, self.peer, self.rows)
        content = await self.draft()
        self.assertIn("TXT100 TXT200", content)
        self.assertIn("TXT700", content)
        self.assertNotIn("TXT99", content)
        await self.dispatch(types.UpdateDeleteMessages(messages=[1, 1, 2, 999], pts=2, pts_count=1))
        self.assertNotIn(self.dialog, self.svc._reply_summaries._entries)
        await self.dispatch(self.edit(1, "TXT999"))
        inbox.merge_private_history(self.account, self.peer, self.rows)
        content = await self.draft()
        self.assertNotIn("TXT100", content)
        self.assertNotIn("TXT200", content)
        self.assertIn("TXT3", content)
        with self.db() as db:
            peer = db.query(AccountPrivatePeer).one()
            self.assertEqual((peer.last_message_text, peer.unread_count), ("TXT700", 3))
            stored = db.query(AccountPrivateMessage).order_by(AccountPrivateMessage.telegram_message_id).all()
            self.assertEqual(len(stored), 7)
            self.assertEqual([(m.text, m.ai_excluded) for m in stored[:2]], [("TXT100", True), ("TXT200", True)])
        self.push.assert_not_called()

    async def test_channel_ids_other_dialogs_accounts_owners_and_replaced_clients_are_isolated(self):
        for aid, owner in ((2, 11), (3, 22)):
            inbox.merge_private_history(inbox.get_owned_account(aid, owner), self.peer, self.rows[:1])
        channel = self.edit(peer=types.PeerChannel(85))
        for update in (types.UpdateEditChannelMessage(message=channel.message, pts=1, pts_count=1),
                       types.UpdateDeleteChannelMessages(channel_id=85, messages=[1], pts=1, pts_count=1)):
            self.assertFalse(self.builder.filter(update))
            await self.handler(update)
        for update in (channel, self.edit(peer=types.PeerChat(85)), self.edit(peer=types.PeerUser(86)),
                       self.edit(out=True), self.edit(99)):
            await self.dispatch(update)
        with self.db() as db:
            self.assertEqual(db.query(AccountPrivateMessage).count(), 9)
            self.assertEqual(db.query(AccountPrivatePeer).count(), 3)
            self.assertEqual(db.query(AccountPrivateMessage).filter_by(text=self.rows[0]["text"]).count(), 3)
        await self.dispatch(types.UpdateDeleteMessages(messages=[1], pts=2, pts_count=1))
        with patch.object(self.svc, "_get_account", return_value=inbox.get_owned_account(3, 22)):
            await self.dispatch(self.edit())
        self.svc.account_manager.clients = {}
        self.svc.sync_clients()
        await self.dispatch(types.UpdateDeleteMessages(messages=[2], pts=3, pts_count=1))
        with self.db() as db:
            excluded = db.query(AccountPrivateMessage).filter_by(ai_excluded=True).one()
            self.assertEqual((excluded.owner_user_id, excluded.account_id, excluded.telegram_message_id), (11, 1, 1))
            self.assertEqual(db.query(AccountPrivateMessage).filter_by(text=self.rows[0]["text"]).count(), 3)
        self.push.assert_not_called()

    async def test_edit_during_summary_or_final_completion_discards_stale_draft(self):
        for target, mid in (("summary", 1), ("draft", 2)):
            async def interrupted(url, instructions, content, key):
                if (instructions == service.SUMMARY_INSTRUCTIONS) == (target == "summary"):
                    await self.dispatch(types.UpdateDeleteMessages(messages=[mid], pts=2, pts_count=1))
                return self.model_reply(url, instructions, content, key)

            self.complete.side_effect = interrupted
            with self.assertRaisesRegex(ValueError, "对话已更新"):
                await self.draft()
            self.assertNotIn(self.dialog, self.svc._reply_summaries._entries)
        self.complete.side_effect = self.model_reply
        self.assertNotRegex(await self.draft(), r"TXT[12]\b")
