"""Follow an article through rewriting and the per-owner history API."""
import asyncio
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import Response
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import rewrite_history, server
from auth.tenant import tenant_scope
from bot import content_processor, grok_rewriter
from db import crud_rewrite_history
from db.models import AiRewriteHistory, Base, CloneTask, ListenerTask, UserAccount


class ComparisonFlowTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        engine = create_engine(f"sqlite:///{directory / 'isolated.db'}")
        self.addCleanup(engine.dispose)
        session = sessionmaker(bind=engine)
        Base.metadata.create_all(engine, tables=[AiRewriteHistory.__table__, UserAccount.__table__])
        with session.begin() as db:
            db.add(UserAccount(id=12, username="fixture", password_hash="disabled", plan_tier="paid"))
        for module in (crud_rewrite_history, rewrite_history):
            self.enterContext(patch.object(module, "SessionLocal", session))
        self.enterContext(tenant_scope(12))
        self.enterContext(patch("db.crud_settings.get_ai_provider_config",
                                return_value={"api_key": "offline-fixture-only", "model": "default-test"}))
        self.enterContext(patch("db.crud_settings.get_ai_common_rewrite_rules", return_value="保留事实"))
        self.enterContext(patch("db.crud_ai_prompts.get_prompt_content_for_task", return_value="语句通顺"))
        self.enterContext(patch("db.crud_ai_prompts.get_routing_prompts", return_value={}))
        self.enterContext(patch.object(content_processor, "get_template_part", return_value=""))
        self.enterContext(patch.object(content_processor, "process_content",
                                     side_effect=lambda *a, **k: {"blocked": False, "text": "明天营业"}))
        self.request = self.enterContext(patch.object(grok_rewriter, "_request_completion"))
        self.addCleanup(grok_rewriter.reset_rewrite_runtime_state)

    def task(self, cls=CloneTask, **values):
        return cls(**{"name": "读书会", "owner_user_id": 12, "ai_rewrite_enabled": True,
                      "ai_rewrite_provider": "deepseek", "ai_rewrite_model": "task-test",
                      "ai_prompt_mode": "fixed", "ai_rewrite_failure_mode": "fallback", **values})

    def latest(self):
        row = rewrite_history.list_history(Response())["items"][0]
        return rewrite_history.history_detail(Response(), row["id"])

    async def test_fixed_preserves_full_original_before_cleanup_and_actual_prompt(self):
        self.request.return_value = ("明天正常营业", None)
        for task, kind in [(self.task(), "clone"), (self.task(ListenerTask), "listener"),
                           (self.task(SimpleNamespace, scheduled_id=3), "scheduled")]:
            grok_rewriter.reset_rewrite_runtime_state()
            source = "📚 读书会\n\n明天营业\n  "
            result = await content_processor.process_content_async(source, task)
            self.assertTrue(result["ai_rewritten"])
            self.assertNotIn("calls", result)
            record = self.latest()
            self.assertEqual(record["source_kind"], kind)
            self.assertEqual(record["original_text"], source)
            self.assertEqual(record["input_text"], "明天营业")
            self.assertEqual(record["rewritten_text"], "明天正常营业")
            self.assertEqual(record["model"], "task-test")
            self.assertEqual(record["calls"][0]["messages"], self.request.await_args.args[2]["messages"])
            self.assertTrue(record["calls"][0]["selected"])
            self.assertNotIn("offline-fixture-only", str(record))
        self.assertEqual(rewrite_history.list_history(Response())["total"], 3)

    async def test_preview_round_trip_analysis_and_rewrite(self):
        from bot.ai_prompt_routing import fallback_analysis, split_source
        text = "明天营业"
        analysis = fallback_analysis(split_source(text)[1])
        analysis["segments"][0].update(content_type="product", confidence=0.9, action="rewrite", facts=[])
        self.request.side_effect = [(json.dumps(analysis), None),
                                    (json.dumps({"segments": [{"id": 1, "text": "明天正常营业"}]}), None)]
        preview = await server.api_ai_rewrite_preview(server.AiRewritePreview(text=text, provider="deepseek"))
        saved = self.latest()
        self.assertEqual(saved["source_kind"], "preview")
        self.assertEqual(saved["status"], "rewritten")
        self.assertEqual(saved["model"], "default-test")
        self.assertEqual(saved["rewritten_text"], "明天正常营业")
        self.assertEqual(saved["calls"], preview["calls"])
        self.assertEqual([c["stage"] for c in saved["calls"]], ["analysis", "rewrite"])
        self.assertEqual(self.request.await_count, 2)

    async def test_no_ai_or_failed_rewrite_does_not_invent_an_output(self):
        await content_processor.process_content_async("原始正文", self.task(ai_rewrite_enabled=False))
        self.assertEqual(rewrite_history.list_history(Response())["total"], 0)
        self.request.return_value = ("", "offline")
        for mode, expected in [("skip", "skipped"), ("fallback", "fallback")]:
            await content_processor.process_content_async("原始正文", self.task(ai_rewrite_failure_mode=mode))
            stored = self.latest()
            self.assertEqual(stored["status"], expected)
            self.assertEqual(stored["rewritten_text"], "")
            self.assertFalse(any(c["selected"] for c in stored["calls"]))

    async def test_history_failure_does_not_retry_or_disrupt_delivery(self):
        self.request.return_value = ("明天正常营业", None)
        with patch("bot.rewrite_comparison.save_rewrite_history", side_effect=RuntimeError("private-value")), \
             patch("bot.rewrite_comparison.logger.warning") as warning:
            result = await content_processor.process_content_async("原始正文", self.task())
        self.assertIn("明天正常营业", result["text"])
        self.assertNotIn("private-value", str(warning.call_args))
        self.request.assert_awaited_once()

    async def test_history_requires_ai_permission_not_just_task_access(self):
        self.request.return_value = ("明天正常营业", None)
        await content_processor.process_content_async("原始正文", self.task())
        record_id = self.latest()["id"]
        for path in ("/api/ai/rewrite-history", f"/api/ai/rewrite-history/{record_id}"):
            self.assertEqual(server.request_required_features("GET", path), {"ai_settings"})
            self.assertTrue(server.is_content_processing_api(path))
            for owner, expected in ((None, 401), ({"id": 12, "role": "admin"}, 200)):
                messages = []
                complete = asyncio.Event()

                async def receive():
                    await complete.wait()
                    return {"type": "http.disconnect"}

                async def send(message):
                    messages.append(message)
                    if message["type"] == "http.response.body" and not message.get("more_body"):
                        complete.set()

                headers = [(b"authorization", b"Bearer offline-test")] if owner else []
                with patch.object(server, "get_user_by_session_token", return_value=(owner, 1)):
                    await asyncio.wait_for(server.app({
                        "type": "http", "method": "GET", "scheme": "http", "path": path,
                        "query_string": b"", "headers": headers, "http_version": "1.1",
                        "server": ("testserver", 80), "client": ("127.0.0.1", 1234),
                    }, receive, send), 5)
                self.assertEqual(messages[0]["status"], expected)
                if owner:
                    payload = json.loads(b"".join(m.get("body", b"") for m in messages))
                    if path.endswith("history"):
                        self.assertEqual(payload["items"][0]["id"], record_id)
                    else:
                        self.assertEqual(payload["original_text"], "原始正文")
