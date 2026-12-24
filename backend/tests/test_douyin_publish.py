"""Offline channel delivery with an isolated, file-backed SQLite database."""
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException, UploadFile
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

    def test_changed_channel(self):
        with self.db.begin() as db:
            db.get(MyChannel, 1).chat_id = "-100888999000"
        with self.assertRaises(HTTPException):
            self.submit()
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
