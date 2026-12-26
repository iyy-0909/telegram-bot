"""Exercise the scheduler routes through the real ASGI auth and tenant middleware."""
import asyncio
import io
import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch
from uuid import uuid4

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import server
from bot import scheduled_video
from db import crud_scheduled_tasks, crud_users
from db.database import Base
from db.models import Account, AiPromptTemplate, ContentTemplate, BotAccount, MyChannel, ScheduledTask, UserAccount, UserSession
from db.scheduled_request import ScheduledRequest


class ScheduledTasksApiTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        self.videos = Path(directory) / "videos"
        self.enterContext(patch.object(scheduled_video, "ROOT", self.videos))
        path = Path(directory) / "schedule.db"
        engine = create_engine(f"sqlite:///{path.as_posix()}", connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        models = (Account, ContentTemplate, AiPromptTemplate, UserAccount, UserSession,
                  BotAccount, MyChannel, ScheduledTask, ScheduledRequest)
        Base.metadata.create_all(engine, tables=[model.__table__ for model in models])
        self.Session = sessionmaker(bind=engine, autoflush=False)
        for module in (crud_users, crud_scheduled_tasks):
            self.enterContext(patch.object(module, "SessionLocal", self.Session))

        with self.Session.begin() as db:
            for owner, tier in [(1, "paid"), (2, "paid"), (3, "free")]:
                db.add(Account(id=owner, owner_user_id=owner, name=f"采集{owner}", session_path="private-test-session"))
                db.add(UserAccount(id=owner, username=f"user{owner}", password_hash="unused", plan_tier=tier))
                db.add(BotAccount(id=owner, owner_user_id=owner, name=f"bot{owner}", token=f"private-test-{owner}"))
            db.flush()
            for channel, owner, bot, status in [
                (11, 1, 1, "enabled"), (12, 1, 1, "disabled"),
                (13, 1, None, "enabled"), (21, 2, 2, "enabled"),
            ]:
                db.add(MyChannel(
                    id=channel, owner_user_id=owner, bot_id=bot, status=status,
                    title=f"频道{channel}", chat_id=f"-10000000000{channel}",
                    bot_is_member=True, bot_is_admin=True, can_post_messages=True,
                ))
        self.tokens = {owner: crud_users.create_user_session(owner)[0] for owner in (1, 2, 3)}
        tomorrow = datetime.now(timezone(timedelta(hours=8))).date() + timedelta(days=1)
        self.payload = {
            "my_channel_id": 11, "content": "活动通知 🗓️\n请查看详情", "repeat": "once",
            "schedule_date": tomorrow.isoformat(), "send_time": "09:30", "end_time": "10:00",
            "buttons": [
                {"text": "查看详情", "url": "https://example.org/events?x=1&y=2"},
                {"text": "联系", "url": "tg://resolve?domain=example"},
            ],
            "enabled": True,
        }

    async def request(self, method="GET", suffix="", data=None, *, user=1, expected=200,
                      path="/api/scheduled-tasks", upload=None, preview=True):
        # Older scenarios use a fresh preview. Conflict tests pass the original
        # request unchanged, even when a second tab has edited the same data.
        if (preview and user and data and path == "/api/scheduled-tasks"
                and method in ("POST", "PUT", "PATCH") and suffix != "/receipt"):
            listing = crud_scheduled_tasks.list_tasks(user)
            data = data.copy()
            if method != "POST":
                task_id = int(suffix.split("/")[1])
                data.setdefault("revision", next((t["revision"] for t in listing["items"] if t["id"] == task_id), None))
            if method != "PATCH":
                bindings = {c["id"]: c["binding"] for c in listing["channels"]}
                ids = [data.get("my_channel_id"), *(data.get("clone") or {}).get("additional_channel_ids", [])]
                data.setdefault("target_bindings", [bindings[i] for i in ids if i in bindings])
                if data.get("send_now"):
                    data.setdefault("request_id", uuid4().hex)
        # In-process ASGI requests keep the test offline and avoid an httpx dependency.
        body = json.dumps(data).encode() if data else b""
        if upload is None:
            headers = [(b"content-type", b"application/json")]
        else:
            headers = [(b"content-type", b"multipart/form-data; boundary=upload-video")]
            body = (b'--upload-video\r\nContent-Disposition: form-data; name="payload"\r\n\r\n'
                    + body + b'\r\n--upload-video\r\nContent-Disposition: form-data; name="video"; '
                    b'filename="clip.mp4"\r\nContent-Type: video/mp4\r\n\r\n'
                    + upload + b'\r\n--upload-video--\r\n')
        if user:
            headers.append((b"authorization", f"Bearer {self.tokens[user]}".encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": method, "path": path + suffix, "scheme": "http",
            "query_string": b"", "headers": headers, "server": ("testserver", 80),
            "client": ("127.0.0.1", 9000),
        }
        incoming = asyncio.Queue()
        incoming.put_nowait({"type": "http.request", "body": body})
        messages = []

        async def send(message):
            messages.append(message)

        await asyncio.wait_for(server.app(scope, incoming.get, send), 5)
        raw = b"".join(m.get("body", b"") for m in messages)
        self.assertNotIn(b"private-test-", raw)
        self.assertEqual(messages[0]["status"], expected, raw[:300])
        video_preview = path == "/api/video-watermark/source" or (method == "GET" and suffix.endswith("/video"))
        if video_preview and expected == 200:
            self.assertIn(b"no-store", dict(messages[0]["headers"])[b"cache-control"])
            self.assertEqual(dict(messages[0]["headers"])[b"content-type"], b"video/mp4")
            return raw
        return json.loads(raw)

    @staticmethod
    def video_bytes():
        import av
        buf = io.BytesIO()
        with av.open(buf, "w", format="mp4") as container:
            stream = container.add_stream("mpeg4", rate=10)
            stream.width = stream.height = 64
            frame = av.VideoFrame(64, 64, "yuv420p")
            for plane in frame.planes:
                plane.update(bytes(plane.buffer_size))
            for packet in stream.encode(frame) + stream.encode():
                container.mux(packet)
        return buf.getvalue()

    async def test_ordinary_video_round_trip_preserve_replace_remove_delete(self):
        clip = self.video_bytes()
        values = dict(self.payload, content="<b>测试</b>", content_is_html=True, enabled=False)
        item = (await self.request("POST", "/video", values, upload=clip))["item"]
        path = f"/{item['id']}"
        self.assertIsNone(item["clone"])
        self.assertEqual(item["status"], "paused")
        self.assertIsNone(item["next_run_at"])
        self.assertEqual(item["video"], {"name": "clip.mp4", "size": len(clip)})
        self.assertTrue(item["content_is_html"])
        self.assertEqual(item["buttons"], values["buttons"])
        self.assertEqual((await self.request())["items"], [item])
        self.assertEqual(await self.request(suffix=path + "/video"), clip)
        old, = self.videos.rglob("*.mp4")
        changes = dict(values, content="🙂"*512, repeat="interval", interval_minutes=30, end_time=None)
        saved = (await self.request("PUT", path, changes))["item"]
        self.assertEqual(saved["video"], item["video"])
        self.assertTrue(old.exists())
        await self.request("PUT", path, dict(changes, content="🙂"*513), expected=400)
        await self.request("PUT", path + "/video", values, upload=clip)
        self.assertFalse(old.exists())
        replacement, = self.videos.rglob("*.mp4")
        await self.request("PATCH", path + "/enabled", {"enabled": True})
        self.assertEqual((await self.request())["items"][0]["status"], "pending")
        deleted = await self.request("PUT", path, dict(values, remove_video=True, content="a"*4096))
        self.assertIsNone(deleted["item"]["video"])
        self.assertFalse(replacement.exists())
        await self.request(suffix=path + "/video", expected=404)
        await self.request("PUT", path + "/video", values, upload=clip)
        await self.request("DELETE", path)
        self.assertEqual(list(self.videos.rglob("*.mp4")), [])

    async def test_video_edit_without_enabled_preserves_current_state(self):
        clip = self.video_bytes()
        item = (await self.request("POST", data=dict(self.payload, enabled=False)))["item"]
        path = f"/{item['id']}"
        values = self.payload.copy()
        del values["enabled"]
        for suffix, payload, file in [
            ("/video", values, clip), ("", dict(values, content="更正文案"), None),
            ("/video", values, clip), ("", dict(values, remove_video=True), None),
        ]:
            saved = (await self.request("PUT", path + suffix, payload, upload=file))["item"]
            self.assertEqual(saved["status"], "paused")
            self.assertFalse(saved["enabled"])
            self.assertIsNone(saved["next_run_at"])
            self.assertEqual(saved["video"] is None, bool(payload.get("remove_video")))
        await self.request("PATCH", path + "/enabled", {"enabled": True})
        active = (await self.request("PUT", path + "/video", values, upload=clip))["item"]
        self.assertEqual(active["status"], "pending")
        self.assertIsNotNone(active["next_run_at"])

    async def test_video_scope_authorization_and_busy_guard(self):
        clip = self.video_bytes()
        item = (await self.request("POST", "/video", self.payload, upload=clip))["item"]
        path = f"/{item['id']}/video"
        for user, status in ((None, 401), (3, 403), (2, 404)):
            await self.request(suffix=path, user=user, expected=status)
            await self.request("PUT", path, dict(self.payload, my_channel_id=21),
                               upload=clip, user=user, expected=status)
        with self.Session.begin() as db:
            db.get(ScheduledTask, item["id"]).status = "sending"
        await self.request("PUT", path, self.payload, upload=clip, expected=409)
        await self.request("POST", "/video", dict(self.payload, my_channel_id=21), upload=clip, expected=400)
        self.assertEqual(len(list(self.videos.rglob("*.mp4"))), 1)

    async def test_access_revoked_during_video_processing_keeps_original(self):
        clip = self.video_bytes()
        original = (await self.request("POST", "/video", dict(self.payload, enabled=False), upload=clip))["item"]
        old, = self.videos.rglob("*.mp4")

        def revoke_after_upload(*args):
            video = scheduled_video.store_video(*args)
            with self.Session.begin() as db:
                db.get(UserAccount, 1).plan_tier = "free"
            return video

        with patch.object(crud_scheduled_tasks, "store_video", side_effect=revoke_after_upload):
            await self.request("PUT", f"/{original['id']}/video", self.payload, upload=clip, expected=403)
        self.assertEqual(list(self.videos.rglob("*.mp4")), [old])
        with self.Session.begin() as db:
            db.get(UserAccount, 1).plan_tier = "paid"
        self.assertEqual((await self.request())["items"], [original])

    async def test_permissions_rechecked_under_lock_for_all_schedule_writes(self):
        original = (await self.request("POST", data=self.payload))["item"]
        path = f"/{original['id']}"
        # Simulate permission loss after the request passed the auth middleware.
        with patch.object(crud_scheduled_tasks, "owner_has_runtime_access", return_value=False):
            await self.request("POST", data=self.payload, expected=403)
            await self.request("PUT", path, dict(self.payload, content="更新"), expected=403)
            for enabled in (True, False):
                await self.request("PATCH", path + "/enabled", {"enabled": enabled}, expected=403)
            await self.request("DELETE", path, expected=403)
        self.assertEqual((await self.request())["items"], [original])

    async def test_video_upload_failure_keeps_previous_file_and_schedule(self):
        clip = self.video_bytes()
        values = dict(self.payload, enabled=False)
        item = (await self.request("POST", "/video", values, upload=clip))["item"]
        path = f"/{item['id']}"
        old, = self.videos.rglob("*.mp4")
        clone = dict(values, content="", clone={"account_id": 1, "source_url": "https://t.me/example/123"})
        await self.request("PUT", path, clone, expected=400)
        for bad in (clone, dict(values, content=""), dict(values, remove_video=True),
                    dict(values, content="🙂"*513), dict(values, schedule_date="2000-01-01")):
            await self.request("PUT", path + "/video", bad, upload=clip, expected=400)
        await self.request("PUT", path + "/video", values, upload=b"fake", expected=400)
        forged = dict(values, video={"key": "forged-key"})
        await self.request("PUT", path + "/video", forged, upload=clip, expected=422)
        await self.request("PUT", path, forged, expected=422)
        self.assertEqual(list(self.videos.rglob("*.mp4")), [old])
        self.assertEqual((await self.request())["items"], [item])
        old.unlink()
        await self.request("PATCH", path + "/enabled", {"enabled": True}, expected=400)
        await self.request("PUT", path, self.payload, expected=400)
        self.assertEqual((await self.request())["items"], [item])
        await self.request("PUT", path + "/video", values, upload=clip)

    async def source_video(self, *, user=1, expected=200, account_id=1, link="https://t.me/example/123"):
        with patch("api.watermark_source.SessionLocal", self.Session):
            return await self.request("POST", path="/api/video-watermark/source", user=user, expected=expected,
                                      data={"account_id": account_id, "source_url": link})

    async def test_source_download_requires_clone_access_and_owned_account_before_read(self):
        with patch("api.watermark_source.read_post") as read:
            await self.source_video(user=None, expected=401)
            await self.source_video(user=3, account_id=3, expected=403)
            await self.source_video(account_id=2, expected=400)
            await self.source_video(link="https://example.com/example/123", expected=400)
            with self.Session.begin() as db:
                db.get(Account, 1).enabled = False
            await self.source_video(expected=400)
            read.assert_not_awaited()

    async def test_source_download_prefers_linked_video_without_creating_a_task(self):
        first = SimpleNamespace(id=122, document=SimpleNamespace(mime_type="video/mp4", size=7),
                                download_media=AsyncMock())
        linked = SimpleNamespace(id=123, document=SimpleNamespace(mime_type="video/mp4", size=4),
                                 download_media=AsyncMock(side_effect=lambda file: file.write(b"test")))
        with self.Session.begin() as db:
            db.get(Account, 1).is_default = True
        with patch("api.watermark_source.read_post", return_value=[first, linked]) as read:
            self.assertEqual(await self.source_video(account_id=None), b"test")
            read.assert_awaited_once_with(1, "@example", 123, ())
            first.download_media.assert_not_awaited()
            linked.download_media.assert_awaited_once()
        with self.Session() as db:
            self.assertEqual(db.query(ScheduledTask).count(), 0)

    async def test_source_download_bounds_and_errors(self):
        post = SimpleNamespace(id=123, document=None, download_media=AsyncMock())
        with patch("api.watermark_source.read_post", return_value=post) as read:
            await self.source_video(expected=422)
            post.document = SimpleNamespace(mime_type="video/mp4", size=2000*1024*1024+1)
            await self.source_video(expected=413)
            post.download_media.assert_not_awaited()
            post.document.size = 6
            await self.source_video(expected=502)
            post.download_media.side_effect = lambda file: file.write(b"oversize")
            with patch("api.watermark_source.MAX_MEDIA_SIZE", 6):
                await self.source_video(expected=413)
            read.side_effect = asyncio.TimeoutError()
            await self.source_video(expected=504)
            read.side_effect = ValueError("private-test-raw")
            await self.source_video(expected=502)

    async def test_auth_and_plan_apply_to_every_method(self):
        for method, suffix, data in [
            ("GET", "", None), ("POST", "", self.payload), ("PUT", "/1", self.payload),
            ("PATCH", "/1/enabled", {"enabled": False}), ("DELETE", "/1", None),
        ]:
            with self.subTest(method=method):
                await self.request(method, suffix, data, user=None, expected=401)
                error = await self.request(method, suffix, data, user=3, expected=403)
                self.assertEqual(error["required_features"], ["scheduled_tasks"])
        with self.Session.begin() as db:
            db.get(UserAccount, 1).access_expires_at = datetime(2000, 1, 1)
        self.assertEqual((await self.request(expected=403))["code"], "ACCESS_EXPIRED")

    async def test_create_edit_pause_resume_delete(self):
        listing = await self.request()
        self.assertEqual(listing["items"], [])
        self.assertEqual([c["id"] for c in listing["channels"]], [11])
        item = (await self.request("POST", data=self.payload))["item"]
        for field, value in self.payload.items():
            self.assertEqual(item[field], value)
        self.assertEqual(item["status"], "pending")
        self.assertEqual(item["next_run_at"], self.payload["schedule_date"] + " 09:30:00")
        self.assertEqual(item["channel_title"], "频道11")
        self.assertIsNone(item["last_status"])
        self.assertIsNone(item["last_message_id"])
        self.assertEqual((await self.request())["items"], [item])
        with self.Session() as db:
            saved = db.get(ScheduledTask, item["id"])
            self.assertEqual(saved.owner_user_id, 1)
            self.assertEqual(saved.next_run_at.isoformat(), self.payload["schedule_date"] + "T01:30:00")

        path = f"/{item['id']}"
        update = dict(self.payload, repeat="daily", send_time="18:15", end_time=None, buttons=[])
        updated = (await self.request("PUT", path, update))["item"]
        self.assertEqual(updated["next_run_at"], self.payload["schedule_date"] + " 18:15:00")
        self.assertEqual(updated["repeat"], "daily")
        self.assertEqual(updated["buttons"], [])
        for enabled, status in [(False, "paused"), (True, "pending")]:
            result = await self.request("PATCH", path + "/enabled", {"enabled": enabled})
            self.assertEqual(result["item"]["status"], status)
            self.assertEqual(result["item"]["enabled"], enabled)
            self.assertEqual((await self.request())["items"], [result["item"]])
        await self.request("DELETE", path)
        self.assertEqual((await self.request())["items"], [])

    async def test_paused_task_cannot_resume_after_bot_was_disabled(self):
        item = (await self.request("POST", data=dict(self.payload, enabled=False)))["item"]
        self.assertEqual(item["status"], "paused")
        with self.Session.begin() as db:
            db.get(BotAccount, 1).enabled = False
        self.assertEqual((await self.request())["channels"], [])
        path = f"/{item['id']}/enabled"
        await self.request("PATCH", path, {"enabled": True}, expected=400)
        self.assertEqual((await self.request())["items"][0]["status"], "paused")

    async def test_inflight_send_cannot_be_overwritten_paused_or_deleted(self):
        item = (await self.request("POST", data=self.payload))["item"]
        path = f"/{item['id']}"
        with self.Session.begin() as db:
            task = db.get(ScheduledTask, item["id"])
            task.status = "sending"
            task.claimed_at = datetime.now(timezone.utc).replace(tzinfo=None)
        await self.request("PUT", path, dict(self.payload, content="修改"), expected=409)
        await self.request("PATCH", path + "/enabled", {"enabled": False}, expected=409)
        await self.request("DELETE", path, expected=409)
        current = (await self.request())["items"][0]
        self.assertEqual(current["status"], "sending")
        self.assertEqual(current["content"], self.payload["content"])

    async def test_tenants_cannot_see_modify_or_bind_foreign_resources(self):
        item = (await self.request("POST", data=self.payload))["item"]
        path = f"/{item['id']}"
        other_listing = await self.request(user=2)
        self.assertEqual(other_listing["items"], [])
        self.assertEqual([c["id"] for c in other_listing["channels"]], [21])
        other_payload = dict(self.payload, my_channel_id=21)
        await self.request("PUT", path, other_payload, user=2, expected=404)
        await self.request("PATCH", path + "/enabled", {"enabled": False}, user=2, expected=404)
        await self.request("DELETE", path, user=2, expected=404)
        await self.request("POST", data=dict(other_payload, owner_user_id=2), expected=422)
        for channel_id in [12, 13, 21, 999]:
            invalid = dict(self.payload, my_channel_id=channel_id)
            await self.request("POST", data=invalid, expected=400)
            await self.request("PUT", path, invalid, expected=400)
        self.assertEqual((await self.request())["items"], [item])

    async def test_invalid_times_content_and_buttons_are_not_saved(self):
        await self.request("POST", data=dict(self.payload, repeat="weekly"), expected=422)
        for change in [
            {"schedule_date": "2000-01-01"}, {"schedule_date": "2030-02-30"},
            {"send_time": "24:00"}, {"end_time": "09:30"}, {"end_time": "09:29"},
            {"content": "   "}, {"content": "🙂" * 2049},
            {"buttons": [{"text": "", "url": "https://example.org"}]},
            {"buttons": [{"text": "长" * 65, "url": "https://example.org"}]},
            {"buttons": [{"text": "查看", "url": "javascript:alert(1)"}]},
            {"buttons": [{"text": "查看", "url": "https://"}]},
            {"buttons": [{"text": "查看", "url": "https://user@example.org"}]},
            {"buttons": [{"text": "查看", "url": "https://example.org"}] * 9},
        ]:
            with self.subTest(field=next(iter(change))):
                await self.request("POST", data={**self.payload, **change}, expected=400)
        self.assertEqual((await self.request())["items"], [])

    async def test_mixed_schedule_list_preserves_order_and_checks_clone_access_on_existing_rows(self):
        text = (await self.request("POST", data=self.payload))["item"]
        values = dict(self.payload, clone={"account_id": 1, "source_url": "https://t.me/example/123"})
        del values["content"]
        clone = (await self.request("POST", data=values))["item"]
        path = f"/{clone['id']}"
        self.assertEqual(clone["content"], "")
        self.assertEqual((await self.request())["items"], [clone, text])
        with patch.object(crud_scheduled_tasks, "owner_has_runtime_access", return_value=False):
            self.assertEqual((await self.request())["items"], [text])
            await self.request("PUT", path, self.payload, expected=404)
            await self.request("PATCH", path + "/enabled", {"enabled": False}, expected=404)
            await self.request("DELETE", path, expected=404)
        self.assertEqual((await self.request())["items"], [clone, text])

    async def test_existing_schedule_source_is_not_replaced_by_other_editor(self):
        manual = dict(self.payload, enabled=False)
        clone = dict(manual, content="", clone={"account_id": 1, "source_url": "https://t.me/example/123"})
        text_item = (await self.request("POST", data=manual))["item"]
        clone_item = (await self.request("POST", data=clone))["item"]
        await self.request("PUT", f"/{text_item['id']}", clone, expected=400)
        await self.request("PUT", f"/{clone_item['id']}", manual, expected=400)
        await self.request("PUT", f"/{clone_item['id']}/video", manual, upload=self.video_bytes(), expected=400)
        self.assertEqual(list(self.videos.rglob("*.mp4")), [])
        self.assertEqual((await self.request())["items"], [clone_item, text_item])

    async def test_single_post_options_and_resource_isolation(self):
        opts = await self.request(suffix="/clone-options")
        self.assertEqual(opts["accounts"], [{"id": 1, "name": "采集1", "is_default": False}])
        await self.request(suffix="/clone-options", user=3, expected=403)
        settings = {"account_id": 1, "source_url": "https://t.me/c/567/123?single"}
        values = dict(self.payload, content="", clone=settings)
        saved = (await self.request("POST", data=values))["item"]
        self.assertEqual(saved["clone"]["source_url"], settings["source_url"])
        self.assertNotIn("enable_listener", saved["clone"])
        self.assertEqual((await self.request(user=2))["items"], [])
        for changes in (
            {"account_id": 2}, {"bot_id": 1}, {"bot_id": 2},
            {"additional_channel_ids": [13]}, {"additional_channel_ids": [21]}, {"additional_channel_ids": [11]},
            {"selected_link_template_group_id": 4}, {"ai_prompt_template_id": 9},
            {"source_url": "https://t.me/source"}, {"source_url": "https://t.me/abcde/1?comment=2"},
            {"source_url": "https://malicious.example/source/4"}, {"source_url": "https://t.me/c/1/0"},
        ):
            await self.request("POST", data=dict(values, clone={**settings, **changes}), expected=400)
        await self.request("POST", data=dict(values, content="不得同时发送"), expected=400)
        for field in ("enable_listener", "end_message_url", "targets", "bot_id"):
            await self.request("POST", data=dict(values, clone={**settings, field: True}), expected=422)
        await self.request("PATCH", f"/{saved['id']}/enabled", {"enabled": False})
        with self.Session.begin() as db:
            db.get(Account, 1).enabled = False
        await self.request("PATCH", f"/{saved['id']}/enabled", {"enabled": True}, expected=400)

    async def test_immediate_single_clone_without_time_checks_targets_and_edit(self):
        clone = {"account_id": 1, "source_url": "https://t.me/example/123"}
        payload = {"my_channel_id": 11, "clone": clone, "repeat": "once", "send_now": True}
        for change in ({"repeat": "daily"}, {"repeat": "interval", "interval_minutes": 5},
                       {"clone": None, "content": "text"}, {"enabled": False}, {"send_now": False},
                       {"send_time": "00:01"}, {"end_time": "23:59"}, {"interval_minutes": 1},
                       {"my_channel_id": 13}, {"my_channel_id": 21},
                       {"clone": {**clone, "additional_channel_ids": [13]}}):
            await self.request("POST", data={**payload, **change}, expected=400)
        await self.request("POST", data=payload, user=3, expected=403)
        self.assertFalse((await self.request())["items"])
        saved = (await self.request("POST", data=payload))["item"]
        self.assertEqual(saved["status"], "pending")
        self.assertTrue(saved["send_now"])
        self.assertEqual(saved["next_run_at"][:16], saved["schedule_date"] + " " + saved["send_time"])
        self.assertIsNone(saved["end_time"])
        self.assertFalse((await self.request(user=2))["items"])
        path = f"/{saved['id']}"
        timed = dict(self.payload, clone=clone, content="")
        edited = (await self.request("PUT", path, timed))["item"]
        self.assertFalse(edited["send_now"])
        self.assertEqual(edited["schedule_date"], self.payload["schedule_date"])
        changed = (await self.request("PUT", path, payload))["item"]
        self.assertTrue(changed["send_now"])
        self.assertEqual(len((await self.request())["items"]), 1)

    async def immediate_preview(self, user=1, key="a" * 32):
        channel, = (await self.request(user=user))["channels"]
        return {
            "my_channel_id": channel["id"], "target_bindings": [channel["binding"]],
            "clone": {"account_id": user, "source_url": "https://t.me/example/123"},
            "repeat": "once", "send_now": True, "request_id": key,
        }

    async def test_concurrent_confirmation_timeout_and_refresh_return_one_task_per_owner(self):
        payload = await self.immediate_preview()
        key = {"request_id": payload["request_id"]}
        self.assertIsNone((await self.request("POST", "/receipt", key))["item"])
        responses = await asyncio.gather(*(self.request("POST", data=payload, preview=False) for _ in range(4)))
        self.assertTrue(all(r == responses[0] for r in responses))
        item = responses[0]["item"]
        self.assertEqual((await self.request())["items"], [item])
        self.assertIsNone((await self.request("POST", "/receipt", key, user=2))["item"])
        other = await self.request("POST", data=await self.immediate_preview(2), user=2, preview=False)
        self.assertNotEqual(other["item"]["id"], item["id"])
        await self.request("POST", "/receipt", key, user=3, expected=403)
        with self.Session.begin() as db:
            db.get(ScheduledTask, item["id"]).status = "sending"
        retry = await self.request("POST", data=payload, preview=False)
        self.assertEqual(retry["item"]["status"], "sending")
        self.assertEqual(retry, await self.request("POST", "/receipt", key))
        different = dict(payload, clone={**payload["clone"], "name": "另一个确认"})
        await self.request("POST", data=different, preview=False, expected=409)
        await self.request("POST", data=dict(payload, request_id=None), preview=False, expected=400)
        with self.Session.begin() as db:
            db.get(ScheduledTask, item["id"]).status = "completed"
        again = await self.request("POST", data=dict(payload, request_id="b" * 32), preview=False)
        self.assertNotEqual(again["item"]["id"], item["id"])
        self.assertEqual(len((await self.request())["items"]), 2)

    async def test_immediate_edit_replays_before_version_check_and_never_recreates_deleted_task(self):
        payload = await self.immediate_preview()
        created = (await self.request("POST", data=payload, preview=False))["item"]
        path = f"/{created['id']}"
        update = dict(payload, request_id="b" * 32, revision=created["revision"])
        edited = await self.request("PUT", path, update, preview=False)
        self.assertEqual(edited, await self.request("PUT", path, update, preview=False))
        self.assertEqual(len((await self.request())["items"]), 1)
        await self.request("DELETE", path)
        await self.request("POST", data=payload, preview=False, expected=409)
        self.assertFalse((await self.request())["items"])
        # A restored or legacy database might reuse a deleted local identifier.
        new = (await self.request("POST", data=self.payload))["item"]
        with self.Session.begin() as db:
            db.get(ScheduledTask, new["id"]).id = created["id"]
        await self.request("POST", "/receipt", {"request_id": payload["request_id"]}, expected=409)
        await self.request("PUT", path, update, preview=False, expected=409)

    async def test_old_editor_cannot_resume_paused_task_or_replace_latest_text(self):
        item = (await self.request("POST", data=self.payload))["item"]
        target = (await self.request())["channels"][0]["binding"]
        path = f"/{item['id']}"
        edit = {"revision": item["revision"], "content": "本地文案", "target_bindings": [target]}
        paused = (await self.request("PATCH", path + "/enabled", {"enabled": False}))["item"]
        for values in (edit, dict(edit, enabled=True), dict(edit, revision=None)):
            await self.request("PUT", path, values, preview=False, expected=409)
        await self.request("PUT", path + "/video", edit, upload=self.video_bytes(), preview=False, expected=409)
        self.assertFalse(list(self.videos.rglob("*.mp4")))
        self.assertEqual((await self.request())["items"], [paused])
        changed = (await self.request("PUT", path, dict(edit, revision=paused["revision"]), preview=False))["item"]
        self.assertEqual(changed["status"], "paused")
        self.assertIsNone(changed["next_run_at"])
        self.assertEqual(changed["buttons"], self.payload["buttons"])
        self.assertEqual(changed["content"], edit["content"])
        await self.request("PATCH", path + "/enabled", {"enabled": True, "revision": paused["revision"]},
                           expected=409, preview=False)
        await self.request("PUT", path, dict(edit, enabled=True, revision=changed["revision"]),
                           expected=409, preview=False)
        resumed = await self.request("PATCH", path + "/enabled", {"enabled": True, "revision": changed["revision"]})
        self.assertEqual(resumed["item"]["status"], "pending")

    async def test_a_channel_or_sender_rebound_after_preview_cannot_receive_a_post(self):
        payload = await self.immediate_preview()
        await self.request("POST", data=self.payload, preview=False, expected=409)
        with self.Session.begin() as db:
            db.add(BotAccount(id=4, name="另一个", owner_user_id=1, token="private-test-4"))
            db.get(MyChannel, 12).status = "enabled"
        bindings = {c["id"]: c["binding"] for c in (await self.request())["channels"]}
        payload["target_bindings"].append(bindings[12])
        payload["clone"]["additional_channel_ids"] = [12]
        for model, key, field, replacement in (
            (MyChannel, 11, "chat_id", "-1005555"), (MyChannel, 12, "chat_id", "-1006666"),
            (MyChannel, 11, "bot_id", 4), (MyChannel, 12, "bot_id", 4),
            (MyChannel, 12, "status", "disabled"),
            (BotAccount, 1, "token", "private-test-replaced"),
        ):
            with self.Session.begin() as db:
                before = getattr(db.get(model, key), field)
                setattr(db.get(model, key), field, replacement)
            await self.request("POST", data=payload, preview=False, expected=409)
            self.assertFalse((await self.request())["items"])
            with self.Session.begin() as db:
                setattr(db.get(model, key), field, before)
        item = (await self.request("POST", data=payload, preview=False))["item"]
        bots = (await self.request(suffix="/clone-options"))["bots"]
        override = dict(payload, request_id="e" * 32, revision=item["revision"],
                        clone={**payload["clone"], "bot_id": 4}, bot_binding=bots[-1]["binding"])
        with self.Session.begin() as db:
            db.get(BotAccount, 4).token = "private-test-replaced"
        await self.request("PUT", f"/{item['id']}", override, preview=False, expected=409)
        self.assertEqual((await self.request())["items"], [item])

    async def test_single_clone_text_watermark_round_trip(self):
        mark = {"enabled": True, "method": "text", "mode": "manual", "target_text": "频道名\nDemo TV",
                "regions": [{"x": .4, "y": .2, "w": .3, "h": .1}]}
        settings = {"account_id": 1, "source_url": "https://t.me/example/123", "video_watermark": mark}
        values = dict(self.payload, content="", clone=settings)
        await self.request("POST", data=values)
        loaded = (await self.request())["items"][0]["clone"]["video_watermark"]
        for key in mark:
            self.assertEqual(loaded[key], mark[key])
        self.assertEqual((await self.request(user=2))["items"], [])
        mark["target_text"] = "a"*257
        await self.request("POST", data=values, expected=422)

    async def test_interval_validation_round_trip_edit_and_reset(self):
        data = dict(self.payload, repeat="interval", end_time=None, interval_minutes=90)
        item = (await self.request("POST", data=data))["item"]
        self.assertEqual(item["interval_minutes"], 90)
        self.assertEqual((await self.request())["items"], [item])
        self.assertEqual((await self.request(user=2))["items"], [])
        path = f"/{item['id']}"
        for invalid in (True, 0, -10, 1.5, "30", 2147483648):
            await self.request("PUT", path, dict(data, interval_minutes=invalid), expected=422)
        for invalid in (dict(data, end_time="12:00"), dict(data, interval_minutes=None),
                        dict(self.payload, interval_minutes=1)):
            await self.request("PUT", path, invalid, expected=400)
        self.assertEqual((await self.request())["items"], [item])
        updated = (await self.request("PUT", path, dict(data, interval_minutes=2880)))["item"]
        self.assertEqual(updated["interval_minutes"], 2880)
        once = (await self.request("PUT", path, self.payload))["item"]
        self.assertIsNone(once["interval_minutes"])
        self.assertEqual(once["repeat"], "once")
