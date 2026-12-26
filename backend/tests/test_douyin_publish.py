"""Offline channel delivery with an isolated, file-backed SQLite database."""
import io
import json
from datetime import datetime, timedelta
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response, UploadFile
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import douyin_publish as api
from auth.tenant import tenant_scope
from db.database import Base
from db.models import BotAccount, DouyinDelivery, MyChannel, UserAccount


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        temp = self.enterContext(tempfile.TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(temp)/'test.db'}")
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine, tables=[t.__table__ for t in
            (BotAccount, MyChannel, DouyinDelivery, UserAccount)])
        self.db = sessionmaker(bind=engine)
        self.enterContext(patch.object(api, "SessionLocal", self.db))
        with self.db.begin() as db:
            for i in [1, 2, 3]:
                db.add(UserAccount(id=i, username=f'user{i}', password_hash='offline',
                                   plan_tier="free" if i == 3 else "paid"))
                db.add(BotAccount(id=i, owner_user_id=i, name=f"Demo {i}", token=f"private-test-{i}"))
                db.flush()
                db.add(MyChannel(id=i, owner_user_id=i, bot_id=i, chat_id=f"-10000000000{i}",
                                 channel_type="channel", title=f"频道 {i}"))
        self.enterContext(tenant_scope(1))
        self.send = self.enterContext(patch.object(api.bot_sender, "request_post",
            return_value={"ok": True, "result": {"message_id": 17}}))
        self.options = api.channels()["channels"]
        self.data = dict(request_id="d"*32, channel_id=1, binding=self.options[0]["binding"],
                         text="测试正文", mode="text", confirmed=True)

    def submit(self, **kw):
        return api.publish(json.dumps({**self.data, **kw}), video=None)

    def test_only_current_tenant_and_no_secret(self):
        self.assertEqual([o["id"] for o in self.options], [1])
        self.assertNotIn("private-test", json.dumps(self.options))
        with self.assertRaises(HTTPException):
            self.submit(channel_id=2)
        with tenant_scope(3), self.assertRaises(HTTPException):
            api.channels()
        self.send.assert_not_called()

    def test_idempotent_text_and_receipt(self):
        expected = {"status": "sent", "message_id": 17}
        self.assertEqual(self.submit(), expected)
        self.assertEqual(self.submit(), expected)
        self.send.assert_called_once()
        self.assertEqual(self.send.call_args.args[1:], ("sendMessage", {
            "chat_id": "-100000000001", "text": "测试正文", "disable_web_page_preview": True}))
        query = api.Receipt(request_id=self.data["request_id"])
        self.assertEqual(api.receipt(query), expected)
        with tenant_scope(2):
            self.assertEqual(api.receipt(query), {"status": "unknown"})
        with self.assertRaises(HTTPException):
            self.submit(text="另一条内容")
        self.send.assert_called_once()

    def test_declined_or_mismatched_data(self):
        for values in [dict(confirmed=False), dict(text=" "), dict(mode="video"),
                       dict(mode="video", text="🙂"*513), dict(text="🙂"*2049)]:
            with self.assertRaises(HTTPException):
                self.submit(**values)
        with self.assertRaises(HTTPException):
            api.publish(json.dumps(self.data), video=UploadFile(io.BytesIO(b"video")))
        self.send.assert_not_called()

    def test_receipts_survive_relogin_without_revealing_target_or_repeating_publication(self):
        with self.db.begin() as db:
            db.get(MyChannel, 1).username = "@maskedchannel"
        binding = api.channels()["channels"][0]["binding"]
        self.send.side_effect = TimeoutError("lost response")
        self.assertEqual(self.submit(binding=binding)["status"], "unknown")
        with self.db.begin() as db:
            db.get(MyChannel, 1).username = "@replacement"
        response = Response()
        with tenant_scope(1):
            recent = api.recent_receipts(response)
        self.assertIn("no-store", response.headers["Cache-Control"])
        self.assertEqual(recent["request_scope"], api.channels()["request_scope"])
        original, = recent["items"]
        self.assertEqual(original["status"], "unknown")
        self.assertEqual(original["target_summary"], "频道 #1 · @ma…l")
        self.assertEqual(original["request_id"], self.data["request_id"])
        self.assertTrue(original["created_at"].endswith("Z"))
        for value in ("-100000000001", "@maskedchannel", "replacement", "private-test", "fingerprint", "测试正文"):
            self.assertNotIn(value, json.dumps(recent, ensure_ascii=False))
        with tenant_scope(2):
            other = api.recent_receipts(Response())
            self.assertEqual(other["items"], [])
            self.assertNotEqual(other["request_scope"], recent["request_scope"])
        with tenant_scope(3), self.assertRaises(HTTPException) as denied:
            api.recent_receipts(Response())
        self.assertEqual(denied.exception.status_code, 403)
        self.assertEqual(self.submit(binding=binding)["status"], "unknown")
        self.send.assert_called_once()

    def test_recent_receipts_prioritize_pending_and_keep_legacy_claims_idempotent(self):
        now = datetime.utcnow()
        with self.db.begin() as db:
            for i in range(16):
                db.add(DouyinDelivery(
                    owner_user_id=1, request_id=f"{i:032x}", fingerprint="a"*64,
                    status="sending" if i < 3 else "sent",
                    created_at=now - (timedelta(days=8) if i == 0 else timedelta(minutes=7 if i == 1 else 1)),
                ))
        rows = api.recent_receipts(Response())["items"]
        self.assertEqual(len(rows), 12)
        self.assertEqual([x["status"] for x in rows[:2]], ["sending", "unknown"])
        self.assertIn("未记录目标", rows[0]["target_summary"])
        with self.assertRaises(HTTPException) as conflict:
            self.submit(request_id="0"*32)
        self.assertEqual(conflict.exception.status_code, 409)
        self.send.assert_not_called()

    def test_earlier_unresolved_pages_are_scoped_and_do_not_hide_confirmed_posts(self):
        with self.db.begin() as db:
            for i in range(26):
                db.add(DouyinDelivery(owner_user_id=1, request_id=f"{i:032x}", fingerprint="a"*64,
                                      status="unknown" if i else "sent"))
        first = api.recent_receipts(Response())
        second = api.recent_receipts(Response(), before=first["next_cursor"])
        self.assertEqual([len(page["items"]) for page in (first, second)], [21, 5])
        self.assertEqual(second["next_cursor"], "")
        self.assertEqual(len({item["request_id"] for p in (first, second) for item in p["items"]}), 26)
        with tenant_scope(2), self.assertRaises(HTTPException):
            api.recent_receipts(Response(), before=first["next_cursor"])
        self.send.assert_not_called()

    def test_changed_channel(self):
        with self.db.begin() as db:
            db.get(MyChannel, 1).chat_id = "-100888999000"
        with self.assertRaises(HTTPException) as changed:
            self.submit()
        self.assertEqual(changed.exception.status_code, 409)
        self.assertEqual(changed.exception.detail["code"], "binding_changed")
        self.assertEqual(api.recent_receipts(Response())["items"], [])
        self.send.assert_not_called()

    def test_disabled_bot(self):
        with self.db.begin() as db:
            db.get(BotAccount, 1).enabled = False
        with self.assertRaises(HTTPException):
            self.submit()
        self.send.assert_not_called()

    def test_rejected_and_unknown_are_not_repeated(self):
        for i, (error, expected) in enumerate([
                (api.bot_sender.BotApiError("blocked", error_code=403), "rejected"),
                (api.bot_sender.BotApiNetworkError("timeout"), "unknown"),
                (TimeoutError(), "unknown")]):
            self.send.side_effect = error
            for _ in range(2):
                self.assertEqual(self.submit(request_id=str(i)*32)["status"], expected)
            self.assertEqual(self.send.call_count, i+1)

    def test_reentrant_request_observes_committed_claim(self):
        def in_flight(*args):
            self.assertEqual(self.submit()["status"], "sending")
            return {"result": {"message_id": 17}}
        self.send.side_effect = in_flight
        self.assertEqual(self.submit()["status"], "sent")
        self.send.assert_called_once()

    def test_video_caption_single_call(self):
        import av
        data = io.BytesIO()
        with av.open(data, "w", format="mp4") as container:
            s = container.add_stream("mpeg4", rate=10)
            s.width = s.height = 64
            frame = av.VideoFrame(64, 64, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            for packet in s.encode(frame) + s.encode():
                container.mux(packet)
        size = data.tell()
        upload = self.enterContext(tempfile.SpooledTemporaryFile(max_size=1024*1024))
        upload.write(data.getvalue())
        upload.seek(0)
        video = UploadFile(upload, size=size, filename="demo.mp4")
        payload = json.dumps(dict(self.data, mode="video"))
        self.assertEqual(api.publish(payload, video=video)["status"], "sent")
        self.send.assert_called_once()
        _, method, fields, files = self.send.call_args.args
        self.assertEqual(method, "sendVideo")
        self.assertEqual(fields["caption"], "测试正文")
        self.assertEqual(files["video"].tell(), 0)

    def test_invalid_video_blocked(self):
        payload = json.dumps(dict(self.data, mode="video"))
        with self.assertRaises(HTTPException):
            api.publish(payload, UploadFile(io.BytesIO(b"not an mp4"), size=10))
        self.send.assert_not_called()
