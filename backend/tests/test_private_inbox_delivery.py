"""Live inbox delivery with an isolated SQLite file and simulated Telegram/Web Push."""
import asyncio
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from account_inbox import media, service, web_push
from account_inbox.media_prefetch import MediaPrefetch
from db import crud_account_inbox as inbox
from db.models import Account, AccountPrivateMessage, AccountPrivatePeer, InboxPushSubscription, UserSession


class InboxDeliveryTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.root = tmp / "attachments"
        self.enterContext(patch.object(media, "PRIVATE_MEDIA_ROOT", self.root))
        engine = create_engine(f"sqlite:///{tmp / 'inbox.db'}")
        self.addCleanup(engine.dispose)
        self.db = sessionmaker(bind=engine)
        for model in (Account, AccountPrivatePeer, AccountPrivateMessage, UserSession, InboxPushSubscription):
            model.__table__.create(engine)
        for module in (service, inbox, web_push):
            self.enterContext(patch.object(module, "SessionLocal", self.db))
        self.endpoint = "https://example.invalid/test"
        with self.db.begin() as db:
            db.add(Account(id=1, owner_user_id=11, name="offline", session_path="offline"))
            db.add(UserSession(id=2, user_id=11, token_hash="unused",
                               expires_at=datetime.utcnow() + timedelta(hours=1)))
            db.add(InboxPushSubscription(owner_user_id=11, session_id=2, account_id=1,
                                         endpoint=self.endpoint, endpoint_hash=web_push.endpoint_hash(self.endpoint),
                                         p256dh="unused", auth="unused"))
        self.enterContext(patch.object(service, "get_owner_runtime_access", return_value=SimpleNamespace(allowed=True)))
        self.enterContext(patch.object(service, "VISIBLE_ACK_DELAY", 0))
        self.enterContext(patch.object(web_push, "signing_key", return_value="unused"))
        self.enterContext(patch.object(web_push, "_recent_views", web_push._RecentViews()))
        self.enterContext(patch.object(web_push, "PushTransport"))
        self.send = self.enterContext(patch.object(web_push, "webpush"))
        self.svc = service.AccountInboxService()
        self.addAsyncCleanup(self.svc._media_prefetch.close)
        self.account = inbox.get_owned_account(1, 11)
        self.started = asyncio.Event()
        self.release = asyncio.Event()
        self.event = self.make_event()

    def make_event(self, mid=45, size=4):
        async def download(*, file):
            path = Path(file)
            path.write_bytes(b"part")
            self.started.set()
            await self.release.wait()
            path.write_bytes(b"done")
            return file
        message = SimpleNamespace(
            id=mid, message="synthetic", date=datetime(2026, 1, 1), chat_id=85, media=True, video=True,
            file=SimpleNamespace(name="clip.mp4", size=size, mime_type="video/mp4"),
            download_media=AsyncMock(side_effect=download),
        )
        peer = SimpleNamespace(id=85, first_name="demo", username="offline")
        return SimpleNamespace(is_private=True, message=message, get_sender=AsyncMock(return_value=peer),
                               get_chat=AsyncMock(return_value=peer))

    def saved(self, mid=45):
        with self.db() as db:
            row = db.query(AccountPrivateMessage).filter_by(telegram_message_id=mid).one()
            return inbox.message_to_dict(row)

    async def test_dialog_sync_before_new_message_keeps_one_push_and_one_unread(self):
        stamp = datetime.now(timezone.utc)
        self.event.message.date = stamp
        self.event.message.media = None
        peer = self.event.get_sender.return_value
        row = dict(telegram_message_id=45, direction="incoming", text="synthetic", sent_at=stamp)
        inbox.merge_private_history(self.account, peer, [row], unread_count=1)
        self.send.assert_not_called()
        await asyncio.gather(*(self.svc.handle_event(1, self.event) for _ in range(2)))
        inbox.merge_private_history(self.account, peer, [row], unread_count=1)
        await self.svc.handle_event(1, self.event)
        self.send.assert_called_once()
        with self.db() as db:
            self.assertEqual(db.query(AccountPrivatePeer).one().unread_count, 1)
            self.assertTrue(db.query(AccountPrivateMessage).one().live_received)

    async def test_old_history_legacy_and_withdrawn_rows_are_not_replayed_as_new(self):
        now = datetime.now(timezone.utc)
        for mid, stamp in [(45, now - timedelta(days=1)), (46, now), (47, now), (48, now)]:
            event = self.make_event(mid, None)
            event.message.date = stamp
            peer = event.get_sender.return_value
            row = dict(telegram_message_id=mid, direction="incoming", text="synthetic", sent_at=stamp)
            inbox.merge_private_history(self.account, peer, [row], unread_count=0)
            with self.db.begin() as db:
                stored = db.query(AccountPrivateMessage).filter_by(telegram_message_id=mid).one()
                if mid == 46:
                    stored.live_received = None
                if mid == 47:
                    stored.ai_excluded = True
                if mid == 48:
                    stored.created_at = datetime.utcnow() - timedelta(hours=1)
            await self.svc.handle_event(1, event)
        self.send.assert_not_called()
        with self.db() as db:
            self.assertEqual(db.query(AccountPrivatePeer).one().unread_count, 0)

    async def test_slow_download_never_blocks_notification_or_duplicates_on_foreground_fetch(self):
        handler = asyncio.create_task(self.svc.handle_event(1, self.event))
        await asyncio.wait_for(self.started.wait(), 2)
        await asyncio.wait_for(handler, 2)
        self.send.assert_called_once()
        saved = self.saved()
        self.assertFalse(saved["media_path"])
        await self.svc.handle_event(1, self.event)
        self.send.assert_called_once()
        self.svc._get_client = AsyncMock(side_effect=AssertionError("duplicate download"))
        preview = asyncio.create_task(self.svc.fetch_history_media(self.account, saved))
        await asyncio.sleep(0)
        self.release.set()
        path = await preview
        self.assertEqual(path, self.saved()["media_path"])
        self.assertEqual(Path(path).read_bytes(), b"done")
        self.event.message.download_media.assert_awaited_once()
        with self.db() as db:
            self.assertEqual(db.query(AccountPrivatePeer).one().unread_count, 1)

    async def test_large_and_unsized_media_only_download_on_demand(self):
        events = [self.make_event(45 + i, size) for i, size in enumerate((100 * 1024**2, None, 0))]
        for event in events:
            await asyncio.wait_for(self.svc.handle_event(1, event), 2)
            event.message.download_media.assert_not_awaited()
        self.assertEqual(self.send.call_count, 3)
        self.assertFalse(self.root.exists())
        client = AsyncMock()
        client.get_messages.return_value = events[0].message
        self.svc._get_client = AsyncMock(return_value=client)
        previews = [asyncio.create_task(self.svc.fetch_history_media(self.account, self.saved())) for _ in range(2)]
        await asyncio.wait_for(self.started.wait(), 2)
        self.release.set()
        path, other = await asyncio.gather(*previews)
        self.assertEqual(path, other)
        client.get_messages.assert_awaited_once_with(85, ids=45)
        self.assertEqual(Path(path).read_bytes(), b"done")
        self.assertEqual(self.saved()["media_path"], path)

    async def test_visible_marker_during_grace_period_suppresses_only_that_message(self):
        self.event.message.media = None
        handler = asyncio.create_task(self.svc.handle_event(1, self.event))
        await asyncio.sleep(0)
        row = self.saved()
        web_push.mark_visible(self.account, 2, self.endpoint, row["peer_id"], row["id"])
        await handler
        self.send.assert_not_called()
        await self.svc.handle_event(1, self.make_event(46, None))
        await self.svc.handle_event(1, self.make_event(47, None), "outgoing")
        self.send.assert_called_once()

    async def test_failure_does_not_leak_text_or_publish_partial_file_or_suppress_push(self):
        async def fails(*, file):
            Path(file).write_bytes(b"part")
            raise RuntimeError("sensitive-test-message")
        self.event.message.download_media.side_effect = fails
        with patch.object(service.logger, "warning") as warning:
            await self.svc.handle_event(1, self.event)
            warning.assert_called_once()
            self.assertNotIn("sensitive-test-message", str(warning.call_args))
        self.send.assert_called_once()
        self.assertFalse(self.saved()["media_path"])
        self.assertFalse(list(self.root.rglob("*.mp4")))
        self.assertFalse(self.svc._media_prefetch.pending((11, 1, "85", 45)))
        self.release.set()
        await self.svc.handle_event(1, self.make_event(46))
        self.assertTrue(self.saved(46)["media_path"])
        self.assertEqual(self.send.call_count, 2)

    async def test_unload_cancels_transfer_and_removes_only_its_own_partial_file(self):
        client = Mock()
        self.svc.registrations[1] = client, [], []
        self.svc.account_manager = SimpleNamespace(clients={})
        await self.svc.handle_event(1, self.event)
        await asyncio.wait_for(self.started.wait(), 2)
        pending = self.svc._media_prefetch.pending((11, 1, "85", 45))
        self.assertIsNone(self.svc._media_prefetch.pending((22, 1, "85", 45)))
        self.svc.sync_clients()
        await asyncio.gather(pending, return_exceptions=True)
        self.assertTrue(pending.cancelled())
        self.assertIsNone(self.svc._media_prefetch.pending((11, 1, "85", 45)))
        self.assertFalse(self.saved()["media_path"])
        self.assertFalse(list(self.root.rglob("*.mp4")))

    async def test_callbacks_from_replaced_client_cannot_populate_new_inbox_or_notify(self):
        old = Mock()
        self.svc.account_manager = SimpleNamespace(clients={1: old})
        with patch.object(self.svc, "_sync_dialogs", AsyncMock()):
            self.svc.sync_clients()
            stale = self.svc.registrations[1][1][0]
            self.svc.account_manager.clients = {1: Mock()}
            self.svc.sync_clients()
            await stale(self.event)
            self.event.get_sender.assert_not_awaited()
            self.send.assert_not_called()
            self.svc.account_manager.clients = {}
            self.svc.sync_clients()

    async def test_changed_owner_or_dialog_cannot_take_an_inflight_download(self):
        await self.svc.handle_event(1, self.event)
        pending = self.svc._media_prefetch.pending((11, 1, "85", 45))
        with patch.object(self.svc, "_get_account", return_value=SimpleNamespace(enabled=True, owner_user_id=22)):
            self.release.set()
            self.assertFalse(await pending)
        self.assertFalse(list(self.root.rglob("*.mp4")))
        row = self.saved()
        self.assertFalse(inbox.cache_private_media_path(self.account, row["id"], "other",
                                                       expected={**row, "peer_id": row["peer_id"] + 1}))
        self.assertFalse(self.saved()["media_path"])

    async def test_timeout_releases_transfer_and_removes_partial_file(self):
        self.svc._media_prefetch.timeout = 0.1
        handler = asyncio.create_task(self.svc.handle_event(1, self.event))
        await asyncio.wait_for(self.started.wait(), 2)
        task = self.svc._media_prefetch.pending((11, 1, "85", 45))
        self.assertFalse(await asyncio.wait_for(task, 2))
        await handler
        self.assertFalse(self.saved()["media_path"])
        self.assertFalse(list(self.root.rglob("*.mp4")))
        self.send.assert_called_once()

    async def test_bounded_queue_counts_waiters_and_active_jobs_together(self):
        queue = MediaPrefetch(capacity=2, concurrency=1, timeout=5)
        self.addAsyncCleanup(queue.close)
        first, second, third = [(11, 1, "85", i) for i in (1, 2, 3)]
        begin = AsyncMock(side_effect=self.release.wait)
        skipped = AsyncMock()
        queue.submit(first, 2, begin)
        queue.submit(first, 2, skipped)
        await asyncio.sleep(0)
        begin.assert_awaited_once()
        queue.timeout = 0.05
        queue.submit(second, 2, skipped)
        queue.submit(third, 2, skipped)
        self.assertIsNone(queue.pending(third))
        self.assertFalse(await asyncio.wait_for(queue.pending(second), 2))
        skipped.assert_not_awaited()
        self.release.set()
        await queue.pending(first)
        await asyncio.sleep(0)
        queue.timeout = 5
        queue.submit(third, 2, skipped)
        await queue.pending(third)
        skipped.assert_awaited_once()
