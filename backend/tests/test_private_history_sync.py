import asyncio
import unittest
from datetime import datetime, timezone
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from telethon.tl.types import PeerUser, UpdateReadHistoryInbox, UpdateReadHistoryOutbox, User

from account_inbox.service import AccountInboxService
from db import crud_account_inbox as inbox
from db.models import Account, AccountPrivateMessage, AccountPrivatePeer


class PrivateHistorySyncTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        for model in (Account, AccountPrivatePeer, AccountPrivateMessage):
            model.__table__.create(engine)
        self.sessions = sessionmaker(bind=engine)
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(inbox, "SessionLocal", self.sessions))
        self.account = SimpleNamespace(id=5, owner_user_id=10, name="Agent", enabled=True)
        with self.sessions.begin() as db:
            db.add(Account(id=5, owner_user_id=10, name="Agent", session_path="test"))
        self.peer = User(id=25, first_name="Customer")
        self.service = AccountInboxService()

    async def test_history_and_live_copies_merge_in_both_directions(self):
        stamp = datetime.now(timezone.utc)
        def message(mid, outgoing):
            return SimpleNamespace(id=mid, out=outgoing, message=str(mid), date=stamp)
        async def history(peer, *, limit, min_id, reverse):
            self.assertEqual(peer, self.peer)
            for row in (message(9, True), message(8, False)):
                yield row
        client = SimpleNamespace(iter_messages=history)
        with patch.object(self.service, "_get_client", AsyncMock(return_value=client)):
            await self.service._history_task(self.account, self.peer.id, 200, entity=self.peer)
        saved = inbox.upsert_private_message(account=self.account, telegram_user_id=self.peer.id,
                                             telegram_message_id=9, direction="outgoing", text="9", sent_at=stamp)
        self.assertFalse(saved["created"])
        with self.sessions() as db:
            peer = db.query(AccountPrivatePeer).one()
            self.assertEqual((peer.display_name, peer.last_message_text, peer.unread_count), ("Customer", "9", 0))
            rows = db.query(AccountPrivateMessage).order_by(AccountPrivateMessage.telegram_message_id).all()
            self.assertEqual([row.direction for row in rows], ["incoming", "outgoing"])

    async def test_older_dialog_snapshot_cannot_replace_newer_preview_or_unread(self):
        stamp = datetime.now(timezone.utc)
        inbox.upsert_private_message(account=self.account, telegram_user_id=self.peer.id,
                                     telegram_message_id=12, direction="incoming", text="latest", sent_at=stamp)
        older = dict(telegram_message_id=7, direction="outgoing", text="older", sent_at=stamp)
        inbox.merge_private_history(self.account, self.peer, [older], unread_count=0)
        with self.sessions() as db:
            peer = db.query(AccountPrivatePeer).one()
            self.assertEqual((peer.last_message_text, peer.unread_count), ("latest", 1))

    async def test_opening_an_already_handled_dialog_fetches_latest_50_both_directions(self):
        stamp = datetime(2020, 1, 1, tzinfo=timezone.utc)
        saved = inbox.upsert_private_message(account=self.account, telegram_user_id=self.peer.id,
                                             telegram_message_id=1, direction="outgoing", text="handled")

        async def history(entity, *, limit, min_id, reverse):
            self.assertEqual((limit, min_id, reverse), (50, 0, False))
            for mid in range(101, 101 - limit, -1):
                yield SimpleNamespace(id=mid, out=bool(mid % 2), message=str(mid), date=stamp)

        client = AsyncMock()
        client.get_entity.return_value = self.peer
        client.iter_messages = history
        dialog = SimpleNamespace(unread_count=0, top_message=101, read_inbox_max_id=101, read_outbox_max_id=101)
        client.return_value = SimpleNamespace(dialogs=[dialog])
        with patch.object(self.service, "_get_client", AsyncMock(return_value=client)), \
                patch("account_inbox.service.get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)):
            result = await self.service.load_messages_for_view(5, saved["peer_id"], 10, limit=200)
            self.assertIsNone(await self.service.load_messages_for_view(5, saved["peer_id"], 99))
        client.send_read_acknowledge.assert_not_awaited()
        rows = result["messages"]
        self.assertEqual([m["telegram_message_id"] for m in rows], list(range(52, 102)))
        self.assertEqual({m["direction"] for m in rows}, {"incoming", "outgoing"})
        self.assertTrue(all(m["is_read"] for m in rows))
        with self.sessions() as db:
            self.assertEqual(db.query(AccountPrivateMessage).count(), 51)

    async def test_external_read_and_offline_reconciliation_only_change_that_accounts_badge(self):
        for account in (self.account, SimpleNamespace(id=6, owner_user_id=11)):
            inbox.upsert_private_message(account=account, telegram_user_id=25, telegram_message_id=12, text="new")
        update = UpdateReadHistoryInbox(PeerUser(25), max_id=12, still_unread_count=0, pts=99, pts_count=1)
        with patch.object(self.service, "_get_account", return_value=self.account), \
                patch("account_inbox.service.get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)):
            self.service.handle_inbox_read(5, update)
        with self.sessions() as db:
            self.assertEqual([p.unread_count for p in db.query(AccountPrivatePeer).order_by(AccountPrivatePeer.account_id)], [0, 1])
        inbox.upsert_private_message(account=self.account, telegram_user_id=25, telegram_message_id=13, text="newer")
        with patch.object(self.service, "_get_account", return_value=self.account), \
                patch("account_inbox.service.get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)):
            self.service.handle_inbox_read(5, update)
        with self.sessions() as db:
            self.assertEqual(db.query(AccountPrivatePeer).filter_by(account_id=5).one().unread_count, 1)
        client = AsyncMock()
        dialog = SimpleNamespace(peer=PeerUser(25), unread_count=0, top_message=13)
        client.return_value = SimpleNamespace(dialogs=[dialog])
        await self.service._reconcile_unread(self.account, client)
        client.send_read_acknowledge.assert_not_awaited()
        with self.sessions() as db:
            self.assertEqual([p.unread_count for p in db.query(AccountPrivatePeer).order_by(AccountPrivatePeer.account_id)], [0, 1])

    def setup_dialog(self):
        saved = inbox.upsert_private_message(account=self.account, telegram_user_id=25,
                                             telegram_message_id=29, text="new")
        client = AsyncMock()
        client.get_entity.return_value = self.peer
        client.iter_messages = MagicMock()
        client.iter_messages.return_value.__aiter__.return_value = []
        client.return_value = SimpleNamespace(dialogs=[SimpleNamespace(
            unread_count=1, top_message=29, read_inbox_max_id=28, read_outbox_max_id=0)])
        self.enterContext(patch.object(self.service, "_get_client", AsyncMock(return_value=client)))
        self.enterContext(patch("account_inbox.service.get_owner_runtime_access",
                                return_value=SimpleNamespace(allowed=True)))
        return saved, client

    async def test_unchanged_polls_query_once_without_acknowledging(self):
        saved, client = self.setup_dialog()
        peer_id = saved["peer_id"]
        with patch("account_inbox.service.time") as clock:
            for i in range(24):
                clock.monotonic.return_value = 1000 + 2.5 * i
                data = await self.service.load_messages_for_view(5, peer_id, 10, polling=i > 0)
                self.assertEqual(data["peer"]["unread_count"], 1)
                self.assertFalse(data["messages"][0]["is_read"])
            client.assert_awaited_once()
            client.get_entity.assert_awaited_once()
            clock.monotonic.return_value = 1061
            await self.service.load_messages_for_view(5, peer_id, 10, polling=True)
            self.assertEqual(client.await_count, 2)
            self.assertEqual(client.get_entity.await_count, 2)
        client.send_read_acknowledge.assert_not_awaited()

    async def test_same_ack_coalesced_and_new_message_stays_unread(self):
        saved, client = self.setup_dialog()
        peer_id = saved["peer_id"]
        async def delayed(*args, **kwargs):
            await asyncio.sleep(0)
            inbox.upsert_private_message(account=self.account, telegram_user_id=25, telegram_message_id=30, text="next")
        client.send_read_acknowledge.side_effect = delayed
        ack = self.service.acknowledge_visible_message
        results = await asyncio.gather(*(ack(5, peer_id, saved["id"], 10) for _ in range(4)))
        self.assertEqual(results, [True] * 4)
        client.send_read_acknowledge.assert_awaited_once_with(25, max_id=29)
        rows = inbox.list_private_messages(5, peer_id, 10)
        self.assertGreater(rows["peer"]["unread_count"], 0)
        self.assertTrue(await ack(5, peer_id, rows["messages"][-1]["id"], 10))
        self.assertTrue(await ack(5, peer_id, saved["id"], 10))
        self.assertEqual(client.send_read_acknowledge.await_count, 2)
        self.assertEqual(inbox.list_private_messages(5, peer_id, 10)["peer"]["unread_count"], 0)

    async def test_only_received_messages_for_current_tenant_can_advance_read_cursor(self):
        saved, client = self.setup_dialog()
        other = inbox.upsert_private_message(account=self.account, telegram_user_id=26, telegram_message_id=41)
        outgoing = inbox.upsert_private_message(account=self.account, telegram_user_id=25, telegram_message_id=42,
                                                 direction="outgoing")
        ack = self.service.acknowledge_visible_message
        for account, peer, message, owner in [(5, saved["peer_id"], saved["id"], None),
                                              (5, saved["peer_id"], saved["id"], 11),
                                              (6, saved["peer_id"], saved["id"], 10),
                                              (5, saved["peer_id"], other["id"], 10),
                                              (5, saved["peer_id"], outgoing["id"], 10)]:
            self.assertIsNone(await ack(account, peer, message, owner))
        with patch("account_inbox.service.get_owner_runtime_access", return_value=SimpleNamespace(allowed=False)):
            self.assertFalse(await ack(5, saved["peer_id"], saved["id"], 10))
        client.send_read_acknowledge.assert_not_awaited()

    async def test_failed_ack_waits_before_retry_and_does_not_clear_unread(self):
        saved, client = self.setup_dialog()
        client.send_read_acknowledge.side_effect = [ConnectionError(), True]
        async def ack():
            return await self.service.acknowledge_visible_message(5, saved["peer_id"], saved["id"], 10)
        with patch("account_inbox.service.time") as clock:
            clock.monotonic.return_value = 100
            self.assertFalse(await ack())
            self.assertFalse(await ack())
            client.send_read_acknowledge.assert_awaited_once()
            self.assertEqual(inbox.list_private_messages(5, saved["peer_id"], 10)["peer"]["unread_count"], 1)
            clock.monotonic.return_value = 106
            self.assertTrue(await ack())
            self.assertTrue(await ack())
            self.assertEqual(client.send_read_acknowledge.await_count, 2)

    async def test_external_read_events_update_both_cursors_without_polling_telegram(self):
        saved, client = self.setup_dialog()
        inbox.upsert_private_message(account=self.account, telegram_user_id=25, telegram_message_id=30, direction="outgoing")
        await self.service.load_messages_for_view(5, saved["peer_id"], 10)
        with patch.object(self.service, "_get_account", return_value=self.account):
            self.service.handle_inbox_read(5, UpdateReadHistoryOutbox(PeerUser(25), max_id=30, pts=1, pts_count=1))
            self.service.handle_inbox_read(5, UpdateReadHistoryInbox(PeerUser(25), max_id=29,
                                                                   still_unread_count=0, pts=2, pts_count=1))
            self.service.handle_inbox_read(5, UpdateReadHistoryInbox(PeerUser(25), max_id=28,
                                                                   still_unread_count=1, pts=1, pts_count=1))
        self.assertTrue(await self.service.acknowledge_visible_message(5, saved["peer_id"], saved["id"], 10))
        data = await self.service.load_messages_for_view(5, saved["peer_id"], 10, polling=True)
        self.assertTrue(all(row["is_read"] for row in data["messages"]))
        self.assertEqual(data["peer"]["unread_count"], 0)
        client.assert_awaited_once()
        client.send_read_acknowledge.assert_not_awaited()
