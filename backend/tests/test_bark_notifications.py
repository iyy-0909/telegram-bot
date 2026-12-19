import base64
import json
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock, patch

from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth.tenant import tenant_scope
from db import crud_notification as store
from db.models import Account, NotificationAccountSetting
from migrate_bark_notifications import migrate
from notification.bark_client import BarkClient, BarkPublishError, telegram_link
from notification.client import create_push_client
from notification.config import NotificationConfig
from notification.service import NotificationService


def config(server="http://bark:8080"):
    return NotificationConfig(False, "https://ntfy.sh", "", True, bark_server=server,
                              bark_user="operator", bark_password="example")


def setting(**extra):
    return dict({
        "has_setting": True, "provider": "bark", "enabled": True, "account_enabled": True,
        "configured": True, "account_id": 3, "ntfy_url": "old", "bark_key": "test_device_key",
        "bark_sound": "minuet",
    }, **extra)


class BarkTests(unittest.IsolatedAsyncioTestCase):
    @patch("notification.bark_client.requests.post")
    async def test_account_delivery(self, post):
        post.return_value = Mock(status_code=200, json=lambda: {"code": 200})
        service = NotificationService(config(), setting_loader=lambda _: setting(),
                                      access_loader=lambda _: SimpleNamespace(allowed=True))
        event = SimpleNamespace(
            chat_id=42, is_private=True, is_channel=False, is_group=False,
            client=SimpleNamespace(get_me=AsyncMock(return_value=SimpleNamespace(username="collector"))),
            message=SimpleNamespace(id=6, message="hello"),
            get_chat=AsyncMock(return_value=SimpleNamespace(username="someone")),
            get_sender=AsyncMock(return_value=SimpleNamespace(username="someone")),
        )
        with patch("notification.service.is_chat_muted", AsyncMock(side_effect=[True, False])):
            await service.handle_event(3, event)
            post.assert_not_called()
            await service.handle_event(3, event)
        post.assert_called_once()
        self.assertEqual(post.call_args.args, ("http://bark:8080/push",))
        self.assertFalse(post.call_args.kwargs["allow_redirects"])
        self.assertEqual(post.call_args.kwargs["auth"], ("operator", "example"))
        payload = post.call_args.kwargs["json"]
        self.assertEqual(payload["device_key"], "test_device_key")
        self.assertEqual(payload["group"], "Telegram-3")
        self.assertEqual(payload["title"], "@collector")
        self.assertEqual(payload["url"], "https://t.me/someone")
        self.assertEqual(payload["level"], "timeSensitive")
        self.assertEqual(payload["sound"], "minuet")
        self.assertIn("hello", payload["body"])

    def test_message_links(self):
        event = SimpleNamespace(is_private=False, is_channel=True, message=SimpleNamespace(id=42))
        self.assertEqual(telegram_link(event, SimpleNamespace(id=19)), "https://t.me/c/19/42")
        self.assertEqual(telegram_link(event, SimpleNamespace(username="group")), "https://t.me/group/42")
        event.is_private = True
        self.assertEqual(telegram_link(event, SimpleNamespace()), "")

    async def test_invalid_destination_and_no_silent_fallback(self):
        for overrides in ({"bark_key": "https://wrong.host/key"}, {"bark_encryption_key": "short"},
                          {"provider": "unknown"}):
            with self.assertRaises(ValueError):
                create_push_client(config(), setting(**overrides))
        with self.assertRaises(ValueError):
            create_push_client(config(""), setting())
        for status, data in [(403, {}), (200, {"code": 400, "message": "test_device_key"}), (200, [])]:
            response = Mock(status_code=status, json=lambda: data)
            with patch("notification.bark_client.requests.post", return_value=response) as send:
                with self.assertRaises(BarkPublishError) as caught:
                    await BarkClient(config(), setting()).publish("title", "text", "default")
                send.assert_called_once()
                self.assertNotIn("test_device_key", str(caught.exception))

    def test_gcm_random_iv_and_roundtrip(self):
        key = "12345678" * 4
        client = BarkClient(config(), setting(bark_encryption_key=key))
        args = ("账号", "保密" * 2000, "default", "https://t.me/example")
        data = client._payload(*args)
        self.assertNotEqual(data["iv"], client._payload(*args)["iv"])
        self.assertEqual(set(data), {"iv", "ciphertext", "device_key"})
        self.assertLess(len(json.dumps(data)), 3900)
        raw = AESGCM(key.encode()).decrypt(data["iv"].encode(), base64.b64decode(data["ciphertext"]), None)
        content = json.loads(raw)
        self.assertTrue(content["body"].startswith("保密"))
        self.assertEqual(content["level"], "active")
        self.assertEqual(content["url"], args[3])


class BarkStorageTests(unittest.TestCase):
    def test_startup_adds_templates_to_existing_settings_after_backup(self):
        import init_db

        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "settings.db"
            engine = create_engine("sqlite:///" + path.as_posix())
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql(
                        "CREATE TABLE notification_account_settings (id INTEGER PRIMARY KEY, "
                        "owner_user_id INTEGER NOT NULL, account_id INTEGER, enabled BOOLEAN, ntfy_url TEXT, "
                        "provider TEXT, bark_key TEXT, bark_sound TEXT, bark_encryption_key TEXT)"
                    )
                    conn.exec_driver_sql(
                        "INSERT INTO notification_account_settings VALUES (1,1,3,1,'topic','bark','sample','','')"
                    )
                with patch.object(init_db, "engine", engine), patch.object(init_db, "ensure_defaults"):
                    init_db.init_db()
                    init_db.init_db()
                backup, = Path(folder).glob("settings.db.bak_init_db_*")
                with closing(sqlite3.connect(backup)) as old:
                    self.assertNotIn("title_template", {r[1] for r in old.execute("pragma table_info(notification_account_settings)")})
                with engine.connect() as conn:
                    self.assertEqual(tuple(conn.exec_driver_sql(
                        "SELECT enabled, ntfy_url, bark_key, title_template, body_template, filters_json "
                        "FROM notification_account_settings"
                    ).one()), (1, "topic", "sample", "", "", "{}"))
            finally:
                engine.dispose()

    def test_filter_api_roundtrip_isolated_and_preserved_on_legacy_updates(self):
        from api.server import NotificationSettingUpdate, api_update_notification_setting

        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Account.__table__.create(engine)
        NotificationAccountSetting.__table__.create(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as db:
            for i in [3, 4]:
                db.add(Account(id=i, owner_user_id=1, name="test", session_path=f"test-{i}"))
        with patch.object(store, "SessionLocal", sessions), tenant_scope(1):
            defaults = store.get_notification_setting(4)["filters"]
            self.assertEqual(defaults, dict(private="bots", group="none", channel="none",
                                            forwarded=False, via_bot=False, keywords=""))
            rules = dict(private="none", group="bots", channel="all", forwarded=True,
                         via_bot=True, keywords="  优惠 \n\n SALE ")
            saved = api_update_notification_setting(3, NotificationSettingUpdate(
                enabled=True, ntfy_url="demo", filters=rules))
            self.assertEqual(saved["filters"], dict(rules, keywords="优惠\nSALE"))
            store.upsert_notification_setting(3, "", True, provider="bark", bark_key="sample_device")
            store.update_notification_test_result(3, "success", "OK")
            self.assertEqual(store.get_notification_setting(3)["filters"], saved["filters"])
            self.assertEqual(store.get_notification_setting(4)["filters"], defaults)
            with tenant_scope(2):
                self.assertIsNone(store.upsert_notification_setting(3, "demo", True, filters={}))
                self.assertEqual(store.list_notification_settings(), [])
            for invalid in ({"group": "invalid"}, {"bad_key": True}, {"via_bot": "false"},
                            {"keywords": "x\n" * 51}, {"keywords": "x" * 2001}):
                with self.assertRaises(ValueError):
                    NotificationSettingUpdate(filters=invalid)
            self.assertEqual(store.get_notification_setting(3)["filters"], saved["filters"])
            reset = api_update_notification_setting(3, NotificationSettingUpdate(ntfy_url="demo", filters={}))
            self.assertEqual(reset["filters"], defaults)

    def test_template_roundtrip_reset_and_legacy_update(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Account.__table__.create(engine)
        NotificationAccountSetting.__table__.create(engine)
        sessions = sessionmaker(bind=engine)
        with sessions.begin() as db:
            for i in [3, 4]:
                db.add(Account(id=i, owner_user_id=1, name="test", session_path=f"test-{i}"))
        with patch.object(store, "SessionLocal", sessions), tenant_scope(1):
            store.upsert_notification_setting(3, "old", True, title_template="{sender}", body_template="{text}")
            store.update_notification_test_result(3, "success", "ntfy OK")
            saved = store.upsert_notification_setting(3, "old", True, body_template="新消息")
            self.assertIsNone(saved["last_test_at"])
            switched = store.upsert_notification_setting(3, "", True, provider="bark", bark_key="device")
            self.assertEqual(switched["title_template"], "{sender}")
            self.assertEqual(switched["body_template"], "新消息")
            self.assertEqual(store.get_notification_setting(4)["body_template"], "")
            with self.assertRaises(ValueError):
                store.upsert_notification_setting(3, "old", True, body_template="{bark_key}")
            self.assertEqual(store.get_notification_setting(3)["provider"], "bark")
            store.upsert_notification_setting(3, "old", True, title_template="", body_template="")
            self.assertEqual(store.list_notification_settings()[0]["title_template"], "")
            self.assertEqual(store.get_notification_setting(3)["body_template"], "")

    def test_upgrade_is_backed_up_and_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.db"
            engine = create_engine("sqlite:///" + path.as_posix())
            try:
                with engine.begin() as conn:
                    conn.exec_driver_sql("CREATE TABLE notification_account_settings(ntfy_url TEXT, enabled BOOLEAN)")
                    conn.exec_driver_sql("INSERT INTO notification_account_settings VALUES ('original', 1)")
                backup = migrate(engine)
                with closing(sqlite3.connect(backup)) as old:
                    self.assertEqual(old.execute("SELECT * FROM notification_account_settings").fetchone(),
                                     ("original", 1))
                self.assertIsNone(migrate(engine))
                with engine.connect() as conn:
                    self.assertEqual(tuple(conn.exec_driver_sql(
                        "SELECT provider, ntfy_url, enabled, bark_key FROM notification_account_settings"
                    ).one()), ("ntfy", "original", 1, ""))
            finally:
                engine.dispose()

    def test_switch_preserves_topics_and_secrets_and_clears_stale_test(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        Account.__table__.create(engine)
        NotificationAccountSetting.__table__.create(engine)
        sessions = sessionmaker(bind=engine)
        with sessions() as db:
            db.add(Account(id=3, owner_user_id=1, name="test", session_path="test"))
            db.commit()
        with patch.object(store, "SessionLocal", sessions), tenant_scope(1):
            store.upsert_notification_setting(3, "old", True)
            store.update_notification_test_result(3, "success", "ntfy OK")
            row = store.upsert_notification_setting(3, "", True, provider="bark", bark_key="test_device_key",
                                                    bark_encryption_key="x" * 32)
            self.assertIsNone(row["last_test_at"])
            self.assertTrue(row["bark_encrypted"])
            self.assertNotIn("test_device_key", repr(store.list_notification_settings()))
            self.assertNotIn("x" * 32, repr(store.get_notification_setting(3)))
            self.assertEqual(row["ntfy_url"], "old")
            store.upsert_notification_setting(3, "old", True)
            store.upsert_notification_setting(3, "", True, provider="bark")
            self.assertEqual(store.get_notification_setting(3, include_secret=True)["bark_key"], "test_device_key")
            with tenant_scope(2):
                self.assertEqual(store.list_notification_settings(), [])
                self.assertIsNone(store.get_notification_setting(3, include_secret=True))
                self.assertIsNone(store.upsert_notification_setting(3, "other", True))
            self.assertEqual(store.get_notification_setting(3)["provider"], "bark")
