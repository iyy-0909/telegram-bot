"""End-to-end profile selection with isolated tenants and mocked model transports."""
import asyncio
import json
import os
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from account_inbox import service as inbox
from api import douyin_copy, server
from auth.tenant import tenant_scope
from bot import ai_transport, grok_rewriter
from bot.ai_prompt_routing import fallback_analysis, split_source
from db import (crud_ai_prompts, crud_clone, crud_listener, crud_rewrite_history, crud_settings,
                crud_scheduled_tasks, crud_users, scheduled_clone_config)
from db.database import Base
from db.models import (Account, AiPromptTemplate, AiRewriteHistory, BotAccount, MyChannel, ScheduledTask,
                       SystemSetting, UserAccount)


class ProviderTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = self.enterContext(tempfile.TemporaryDirectory())
        engine = create_engine(f"sqlite:///{Path(directory) / 'profiles.db'}",
                               connect_args={"check_same_thread": False})
        self.addCleanup(engine.dispose)
        Base.metadata.create_all(engine)
        self.db = sessionmaker(bind=engine, autoflush=False)
        for module in (crud_users, crud_settings, crud_ai_prompts, crud_clone, crud_listener, crud_rewrite_history,
                       crud_scheduled_tasks):
            self.enterContext(patch.object(module, "SessionLocal", self.db))
        with self.db.begin() as db:
            for owner, tier in [(1, "paid"), (2, "paid"), (3, "free")]:
                db.add(UserAccount(id=owner, username=f"editor{owner}", password_hash="unused", plan_tier=tier))
                db.add(Account(id=owner, name="离线演示", owner_user_id=owner, session_path="unused", enabled=True))
            db.add(BotAccount(id=1, name="演示", owner_user_id=1, token="unused"))
            db.flush()
            db.add(MyChannel(id=1, owner_user_id=1, status="enabled", bot_id=1, title="演示",
                             chat_id="-1001234567890", bot_is_member=True, bot_is_admin=True, can_post_messages=True))
        self.tokens = {i: crud_users.create_user_session(i)[0] for i in (1, 2, 3)}
        self.enterContext(patch.dict(os.environ, INBOX_PARLANT_URL="", XAI_API_KEY="", DEEPSEEK_API_KEY=""))
        self.native = self.enterContext(patch.object(grok_rewriter, "_request_completion", new_callable=AsyncMock))
        self.chat = self.enterContext(patch.object(ai_transport, "request_chat", new_callable=AsyncMock))
        self.chat.return_value = ("到西湖学摄影，周六见。", None)
        grok_rewriter.reset_rewrite_runtime_state()
        self.addCleanup(grok_rewriter.reset_rewrite_runtime_state)
        self.profile = {
            "kind": "openai", "name": "周末频道", "api_key": "offline-model-key-one",
            "model": "demo-vision", "rewrite_prompt": "频道正文要从地点写起",
            "douyin_prompt": "配文用一句邀请收尾", "inbox_prompt": "私信先回应时间",
        }

    def save(self, owner=1, **changes):
        return crud_settings.update_ai_settings({"profile": {**self.profile, **changes}}, owner)

    def task(self, **changes):
        return SimpleNamespace(**{
            "owner_user_id": 1, "ai_rewrite_enabled": True, "ai_rewrite_provider": "openai",
            "ai_prompt_mode": "auto", "ai_rewrite_ratio": 0, **changes,
        })

    async def request(self, data=None, *, owner=1, status=200):
        # Run the real permission and validation middleware without an HTTP server.
        headers = [(b"content-type", b"application/json")]
        if owner:
            headers.append((b"authorization", f"Bearer {self.tokens[owner]}".encode()))
        scope = {
            "type": "http", "asgi": {"version": "3.0"}, "http_version": "1.1",
            "method": "GET" if data is None else "PUT", "path": "/api/settings/ai",
            "scheme": "http", "query_string": b"", "headers": headers,
            "server": ("testserver", 80), "client": ("127.0.0.1", 9000),
        }
        queue = asyncio.Queue()
        queue.put_nowait({"type": "http.request", "body": json.dumps(data).encode() if data else b""})
        events = []

        async def send(event):
            events.append(event)

        await asyncio.wait_for(server.app(scope, queue.get, send), 10)
        raw = b"".join(event.get("body", b"") for event in events)
        self.assertNotIn(self.profile["api_key"].encode(), raw)
        self.assertEqual(events[0]["status"], status, raw[:120])
        if status == 200:
            self.assertIn(b"no-store", dict(events[0]["headers"])[b"cache-control"])
        return json.loads(raw)

    async def test_api_roundtrip_and_validation_never_echo_key_or_create_template(self):
        await self.request(owner=None, status=401)
        await self.request({"profile": self.profile}, owner=3, status=403)
        initial = await self.request()
        self.assertEqual(set(initial["profiles"]), {"grok", "deepseek"})
        self.assertIn("频道发布者", initial["prompt_defaults"]["openai"]["douyin_prompt"])
        saved = await self.request({"profile": dict(self.profile, make_default=True)})
        self.assertEqual(saved["default_provider"], "openai")
        self.assertEqual(saved["profiles"]["openai"]["base_url"], "https://api.openai.com/v1")
        self.assertEqual(saved["profiles"]["openai"]["rewrite_prompt"], self.profile["rewrite_prompt"])
        self.assertNotIn("api_key", saved["profiles"]["openai"])
        self.assertNotIn("openai", (await self.request(owner=2))["profiles"])
        await self.request({"profile": dict(self.profile, kind="bad")}, status=422)
        await self.request({"profile": {**self.profile, "api_key": self.profile["api_key"] * 400}}, status=422)
        await self.request({"profile": dict(self.profile, name=self.profile["api_key"])}, status=400)
        await self.request({"profile": {"id": "openai", "model": "other"}}, owner=2, status=400)
        self.assertEqual(await self.request(), saved)
        with self.db() as db:
            self.assertEqual(db.query(AiPromptTemplate).count(), 0)
            metadata = db.query(SystemSetting).filter_by(key="ai_provider_profile.openai").one()
            self.assertNotIn(self.profile["api_key"], metadata.value)
        self.chat.assert_not_awaited()
        self.native.assert_not_awaited()

    def test_multiple_profiles_can_share_a_vendor_and_never_share_secrets_or_styles(self):
        self.save(make_default=True)
        second = self.save(name="快讯", api_key="offline-model-key-two", rewrite_prompt="先写变动")
        other_id, = set(second["profiles"]) - {"grok", "deepseek", "openai"}
        self.assertRegex(other_id, r"^ai_[0-9a-f]{16}$")
        self.save(owner=2, name="另一个站点", api_key="offline-model-key-three")
        with tenant_scope(1):
            changed = crud_settings.update_ai_settings({"profile": {
                "id": other_id, "douyin_prompt": "三句以内", "api_key": "",
            }})
            self.assertNotIn("offline-model-key", str(changed))
            self.assertEqual(changed["profiles"][other_id]["rewrite_prompt"], "先写变动")
            self.assertEqual(crud_settings.get_ai_provider_config(other_id)["api_key"], "offline-model-key-two")
            self.assertEqual(crud_settings.get_ai_provider_config("openai")["api_key"], self.profile["api_key"])
            self.assertEqual(crud_settings.get_default_ai_provider(), "openai")
            with self.assertRaisesRegex(ValueError, "默认"):
                crud_settings.update_ai_settings({"remove_provider": "openai"})
            crud_settings.update_ai_settings({"remove_provider": other_id})
            self.assertIsNone(crud_settings.get_ai_provider_config(other_id))
            with self.db() as db:
                self.assertFalse(any(other_id in row.key for row in db.query(SystemSetting)))
        with tenant_scope(2):
            self.assertEqual(crud_settings.get_ai_provider_config("openai")["api_key"], "offline-model-key-three")
            self.assertIsNone(crud_settings.get_ai_provider_config(other_id))
            self.assertEqual(crud_settings.get_default_ai_provider(), "grok")

    def test_compatible_url_requires_key_rotation_and_rejected_updates_are_atomic(self):
        saved = self.save(kind="compatible", base_url="https://models.example/v1/chat/completions/")
        key, = set(saved["profiles"]) - {"grok", "deepseek"}
        self.assertEqual(saved["profiles"][key]["base_url"], "https://models.example/v1")
        for change in [
            {"id": key, "base_url": "https://other.example/v1"},
            {"id": key, "kind": "openai"},
            {"id": key, "douyin_prompt": self.profile["api_key"]},
            {"id": key, "make_default": True, "clear_api_key": True},
            {"id": key, "rewrite_prompt": "长" * 8001},
            {"id": key, "model": "two words"}, {"id": key, "api_key": "bad key"},
            {"id": key, "api_key": "abc", "clear_api_key": True},
            {"kind": "openai", "name": "缺少密钥"},
            {"kind": "openai", "base_url": "https://other.example", "api_key": "demo"},
            {"id": "grok", "base_url": "https://other.example"},
            {"kind": "compatible", "name": "内部", "api_key": "demo", "base_url": "https://127.0.0.1"},
        ]:
            with self.subTest(fields=list(change)), self.assertRaises(ValueError):
                crud_settings.update_ai_settings({"profile": change}, 1)
        with self.assertRaises(ValueError):
            crud_settings.update_ai_settings({"profile": {"id": key, "name": "撤销"}, "default_provider": "bad"}, 1)
        self.assertEqual(saved, crud_settings.get_ai_settings(1))
        crud_settings.update_ai_settings({"profile": {
            "id": key, "base_url": "https://other.example/v1", "api_key": "replacement",
        }}, 1)
        self.assertEqual(crud_settings.get_ai_provider_config(key, 1)["api_key"], "replacement")

    async def test_automatic_rewrite_uses_only_the_chosen_style_and_respects_model_override(self):
        self.save()
        self.save(owner=2, rewrite_prompt="另一个用户的语气")
        source = "周六到西湖学摄影。"
        for provider in ("openai", "grok", "deepseek"):
            with self.subTest(provider=provider):
                if provider != "openai":
                    crud_settings.update_ai_settings({"profile": {
                        "id": provider, "rewrite_prompt": "只用短句写" + provider, "api_key": "offline",
                    }}, 1)
                self.native.return_value = self.chat.return_value
                result, error = await grok_rewriter.rewrite_text(self.task(
                    ai_rewrite_provider=provider, ai_rewrite_model="task-overrides-model",
                ), source)
                self.assertIsNone(error)
                self.assertEqual(result, self.chat.return_value[0])
                payload = (self.chat if provider == "openai" else self.native).await_args.args[-1]
                self.assertEqual(payload["model"], "task-overrides-model")
                messages = payload["messages"]
                system = messages[0]["content"]
                style = self.profile["rewrite_prompt"] if provider == "openai" else "只用短句写" + provider
                self.assertEqual(system.count(style), 1)
                for other in ("再放开约", "装饰表情建议", "另一个用户的语气", self.profile["douyin_prompt"],
                              self.profile["inbox_prompt"], self.profile["api_key"]):
                    self.assertNotIn(other, system)
                self.assertEqual(messages[1]["content"], source)
        self.assertEqual(self.chat.await_count, 1)
        self.assertEqual(self.native.await_count, 2)

    async def test_fixed_and_routed_add_provider_prompt_only_to_writing_stage(self):
        self.save()
        source = "周六到西湖学摄影。"
        self.chat.return_value = (source, None)
        _, error = await grok_rewriter.rewrite_text(self.task(ai_prompt_mode="fixed", ai_rewrite_prompt="固定写法"), source)
        self.assertIsNone(error)
        fixed = self.chat.await_args.args[-1]["messages"][-1]["content"]
        self.assertIn("固定写法", fixed)
        self.assertEqual(fixed.count(self.profile["rewrite_prompt"]), 1)
        self.chat.reset_mock()
        analysis = fallback_analysis(split_source(source)[1])
        self.chat.side_effect = [(json.dumps(analysis), None), ("", "HTTP 401")]
        _, error = await grok_rewriter.rewrite_text(self.task(ai_prompt_mode="routed"), source)
        self.assertTrue(error)
        self.assertEqual(self.chat.await_count, 2)
        first, second = [call.args[-1]["messages"][0]["content"] for call in self.chat.await_args_list]
        self.assertNotIn(self.profile["rewrite_prompt"], first)
        self.assertEqual(second.count(self.profile["rewrite_prompt"]), 1)
        self.native.assert_not_awaited()

    async def test_preview_checks_facts_and_uses_the_selected_profile_even_on_retry(self):
        self.save()
        source, revised = "周六的摄影课收费20元。", "周六来学摄影，收费20元。"
        self.chat.side_effect = [(revised.replace("20", "50"), None), (revised, None)]
        with tenant_scope(1):
            response = await server.api_ai_rewrite_preview(server.AiRewritePreview(text=source, provider="openai"))
        self.assertFalse(response["error"])
        self.assertEqual(response["text"], revised)
        self.assertEqual(response["rewrite_attempts"], 2)
        self.assertEqual(response["provider"], self.profile["name"])
        self.assertEqual(response["model"], self.profile["model"])
        self.assertEqual([call["selected"] for call in response["calls"]], [False, True])
        with self.db() as db:
            row = db.query(AiRewriteHistory).one()
            self.assertEqual(row.calls, response["calls"])
            self.assertEqual(row.provider, self.profile["name"])
        self.assertNotIn(self.profile["api_key"], str(response))
        for call in self.chat.await_args_list:
            cfg, payload = call.args
            self.assertEqual(cfg["api_key"], self.profile["api_key"])
            self.assertEqual(payload["model"], "demo-vision")
            self.assertIn(self.profile["rewrite_prompt"], payload["messages"][0]["content"])
        self.native.assert_not_awaited()

    async def test_failed_or_cleared_provider_never_sends_to_another_service(self):
        self.save(make_default=True)
        self.chat.return_value = ("", "HTTP 401")
        source = "周六到西湖学摄影。"
        original, error = await grok_rewriter.rewrite_text(self.task(ai_rewrite_provider=""), source)
        self.assertEqual(original, source)
        self.assertTrue(error)
        self.chat.assert_awaited_once()
        self.chat.reset_mock()
        for provider in ("openai", "grok"):
            crud_settings.update_ai_settings({"profile": {"id": provider, "clear_api_key": True}}, 1)
        with patch.dict(os.environ, XAI_API_KEY="offline-global-key"):
            for provider in ("openai", "grok", "ai_deadbeefdeadbeef", "other"):
                _, error = await grok_rewriter.rewrite_text(self.task(ai_rewrite_provider=provider), source)
                self.assertTrue(error)
        self.native.assert_not_awaited()
        self.chat.assert_not_awaited()

    async def test_douyin_and_inbox_use_distinct_prompts_and_same_default_service(self):
        self.save(make_default=True)
        self.chat.side_effect = [
            ("这个视频主要讲了周六的摄影课。", None), ("想学手机摄影？周六来西湖一起练。", None),
            ("周六开课，我先帮你确认名额。", None),
        ]
        data = douyin_copy.Caption(provider="openai", title="摄影课", sheets=["offline"])
        with tenant_scope(1):
            result = await douyin_copy._write_caption(data, crud_settings.get_ai_provider_config("openai"))
        self.assertEqual(result["text"], "想学手机摄影？周六来西湖一起练。")
        row = SimpleNamespace(direction="incoming", text="哪天开课？", media_type="", media_name="", sent_at=None)
        with (patch.object(inbox, "get_owned_account", return_value=SimpleNamespace(owner_user_id=1)),
              patch.object(inbox, "get_private_peer", return_value=True),
              patch.object(inbox, "read_reply_history", return_value=[row]),
              patch.object(inbox, "get_preferences", return_value={"prompt": "称呼同学"})):
            reply = await inbox.account_inbox_service.generate_ai_reply(1, 1, 1)
        self.assertEqual(reply["provider"], "openai")
        self.assertEqual(reply["model"], "demo-vision")
        systems = [call.args[-1]["messages"][0]["content"] for call in self.chat.await_args_list]
        self.assertEqual(len(systems), 3)
        for prompt in systems[:2]:
            self.assertIn(self.profile["douyin_prompt"], prompt)
            self.assertNotIn(self.profile["inbox_prompt"], prompt)
            self.assertNotIn(self.profile["rewrite_prompt"], prompt)
        self.assertIn("本次修正", systems[1])
        self.assertIn("称呼同学", systems[2])
        self.assertIn(self.profile["inbox_prompt"], systems[2])
        self.assertNotIn(self.profile["douyin_prompt"], systems[2])
        self.native.assert_not_awaited()

    def test_listener_and_clone_keep_default_binding_after_switch_and_guard_removal(self):
        self.save(make_default=True)
        other = self.save(owner=2, kind="compatible", base_url="https://other.example/v1")
        other_id, = set(other["profiles"]) - {"grok", "deepseek"}
        with tenant_scope(1):
            data = {"owner_user_id": 1, "name": "演示", "source_channel": "@origin",
                    "target_channels": "[]", "account_id": 1, "ai_rewrite_enabled": True}
            for create, update in (
                (crud_listener.create_listener_task, crud_listener.update_listener_task),
                (crud_clone.create_clone_task, crud_clone.update_clone_task),
            ):
                with self.assertRaisesRegex(ValueError, "供应商"):
                    create(dict(data, ai_rewrite_provider=other_id))
                crud_settings.update_ai_settings({"default_provider": "openai"})
                task = create(dict(data, ai_rewrite_model="model-override"))
                self.assertEqual(task.ai_rewrite_provider, "openai")
                crud_settings.update_ai_settings({"default_provider": "deepseek", "deepseek_api_key": "offline"})
                same = update(task.id, {"name": "更名"})
                self.assertEqual(same.ai_rewrite_provider, "openai")
                with self.assertRaisesRegex(ValueError, "供应商"):
                    update(task.id, {"ai_rewrite_provider": other_id})
                with self.assertRaisesRegex(ValueError, "任务"):
                    crud_settings.update_ai_settings({"remove_provider": "openai"})
                updated = update(task.id, {"ai_rewrite_provider": "deepseek"})
                self.assertEqual(updated.ai_rewrite_provider, "deepseek")
                self.assertEqual(updated.ai_rewrite_model, "")
            self.assertNotIn("openai", crud_settings.update_ai_settings({"remove_provider": "openai"})["profiles"])

    def test_scheduled_clone_protects_only_used_prompt_and_preserves_old_provider(self):
        from api.scheduled_tasks import EditSchedule, Schedule

        self.save(make_default=True)
        with tenant_scope(1):
            crud_ai_prompts.list_ai_prompts()
            prompt = crud_ai_prompts.create_ai_prompt({"name": "活动通知", "content": "先写时间"})
            options = crud_scheduled_tasks.clone_options(1)
            self.assertTrue(all(item["updated_at"] for item in options["prompts"]))
            binding = crud_scheduled_tasks.list_tasks(1)["channels"][0]["binding"]
            data = dict(my_channel_id=1, target_bindings=[binding], repeat="once",
                        schedule_date="2099-04-01", send_time="10:00",
                        clone=dict(account_id=1, source_url="https://t.me/publicnews/1",
                                   ai_rewrite_enabled=True, ai_prompt_mode="fixed", ai_prompt_template_id=prompt["id"]))
            saved = crud_scheduled_tasks.save_task(1, Schedule(**data).save_values())
            self.assertEqual(saved["clone"]["ai_rewrite_provider"], "openai")
            crud_settings.update_ai_settings({"default_provider": "grok", "grok_api_key": "offline"})
            with self.assertRaisesRegex(ValueError, "任务"):
                crud_settings.update_ai_settings({"remove_provider": "openai"})
            used = next(p for p in crud_ai_prompts.list_ai_prompts() if p["id"] == prompt["id"])
            self.assertEqual((used["scheduled_task_count"], used["usage_count"]), (1, 1))
            with self.assertRaisesRegex(ValueError, "任务"):
                crud_ai_prompts.delete_ai_prompt(prompt["id"])
            with self.assertRaisesRegex(ValueError, "定时任务"):
                crud_ai_prompts.update_ai_prompt(prompt["id"], {"enabled": False})
            data["clone"]["ai_prompt_mode"] = "auto"
            changed = EditSchedule(**data, revision=saved["revision"]).changes()
            updated = crud_scheduled_tasks.save_task(1, changed, saved["id"])
            self.assertIsNone(updated["clone"]["ai_prompt_template_id"])
            self.assertEqual(updated["clone"]["ai_rewrite_provider"], "openai")
            self.assertTrue(crud_ai_prompts.delete_ai_prompt(prompt["id"])["ok"])
            # Pre-upgrade rows can have a leftover template ID after the switch to auto.
            with self.db() as db:
                clone = db.get(ScheduledTask, saved["id"]).clone_config["settings"]
                for mode, enabled in (("auto", True), ("routed", True), ("fixed", False)):
                    scheduled_clone_config.validate_resources(
                        db, 1, dict(clone, ai_rewrite_enabled=enabled, ai_prompt_mode=mode,
                                    ai_prompt_template_id=prompt["id"]),
                    )
                with self.assertRaisesRegex(ValueError, "提示词"):
                    scheduled_clone_config.validate_resources(
                        db, 1, dict(clone, ai_prompt_mode="fixed", ai_prompt_template_id=prompt["id"]),
                    )
            data["clone"].update(ai_rewrite_provider="grok", ai_prompt_template_id=None)
            changed = EditSchedule(**data, revision=updated["revision"]).changes()
            crud_scheduled_tasks.save_task(1, changed, saved["id"])
            crud_settings.update_ai_settings({"remove_provider": "openai"})
