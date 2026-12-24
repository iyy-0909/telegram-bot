import base64
import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

import http_ece
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from requests import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from account_inbox import web_push as push
from db.models import InboxPushSubscription, UserSession


class InboxPushTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for table in (InboxPushSubscription, UserSession):
            table.__table__.create(engine)
        sessions = sessionmaker(bind=engine)
        self.enterContext(patch.object(push, "SessionLocal", sessions))
        self.enterContext(patch.dict(os.environ, WEB_PUSH_KEY_FILE=str(Path(tmp.name) / "vapid.pem")))
        push.signing_key.cache_clear()
        self.addCleanup(push.signing_key.cache_clear)
        self.account = SimpleNamespace(id=10, owner_user_id=1, name="测试账号")
        self.message = {"peer_id": 5, "id": 6, "text": "消息正文"}
        self.device = "https://fcm.googleapis.com/fcm/send/device"
        self.private = ec.generate_private_key(ec.SECP256R1())
        p256 = self.private.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        self.auth = os.urandom(16)
        self.keys = {k: base64.urlsafe_b64encode(v).decode().rstrip("=") for k, v in (("p256dh", p256), ("auth", self.auth))}
        with sessions() as db:
            for i in range(1, 4):
                db.add(UserSession(id=i, user_id=1, token_hash=str(i), revoked_at=datetime.utcnow() if i == 2 else None,
                                   expires_at=datetime.utcnow() + timedelta(days=-1 if i == 3 else 1)))
            db.commit()

    def test_delivery_encrypted_and_lock_screen_has_no_message_text(self):
        push.preference(self.account, 1, self.device, self.keys, change=True)
        accepted = Response()
        accepted.status_code = 201
        with patch.object(push.PushTransport, "send", return_value=accepted) as send:
            push.notify_incoming(self.account, self.message)
        request = send.call_args.args[0]
        payload = json.loads(http_ece.decrypt(request.body, private_key=self.private, auth_secret=self.auth))
        self.assertEqual(payload, {"account": 10, "peer": 5, "message": 6, "label": "测试账号"})
        self.assertFalse(send.call_args.kwargs["allow_redirects"])

    def test_active_session_device_and_visible_chat_isolation(self):
        for i in range(1, 4):
            push.preference(self.account, i, self.device + str(i), self.keys, change=True)
        push.mark_visible(self.account, 1, self.device + "1", 5, 6)
        with patch.object(push, "webpush") as send:
            push.notify_incoming(self.account, self.message)
            send.assert_not_called()
            push.notify_incoming(self.account, {**self.message, "peer_id": 8})
            self.assertEqual(send.call_count, 1)
            self.assertEqual(send.call_args.kwargs["subscription_info"]["endpoint"], self.device + "1")

    def test_reused_legacy_account_id_cannot_take_over_another_owners_subscription(self):
        push.preference(self.account, 1, self.device, self.keys, change=True)
        other = SimpleNamespace(id=self.account.id, owner_user_id=2)
        with self.assertRaises(ValueError):
            push.preference(other, 4, self.device, self.keys, change=True)
        self.assertTrue(push.preference(self.account, 1, self.device)["enabled"])
        self.assertFalse(push.preference(other, 4, self.device)["enabled"])

    def test_unknown_endpoint_and_expired_subscription(self):
        with self.assertRaises(ValueError):
            push.preference(self.account, 1, "https://localhost/device", self.keys, change=True)
        push.preference(self.account, 1, self.device, self.keys, change=True)
        gone = Response()
        gone.status_code = 410
        with patch.object(push, "webpush", side_effect=push.WebPushException("expired", response=gone)):
            push.notify_incoming(self.account, self.message)
        self.assertFalse(push.preference(self.account, 1, self.device)["enabled"])
