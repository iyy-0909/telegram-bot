"""Owner-scoped article comparisons. All records and AI inputs are synthetic."""
from contextlib import closing
from datetime import datetime
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from fastapi import HTTPException, Response
from sqlalchemy import create_engine, inspect
from sqlalchemy.orm import sessionmaker

import init_db
from api import rewrite_history as api
from auth.tenant import tenant_scope
from db import crud_rewrite_history as history
from db.models import AiRewriteHistory, Base, UserAccount


class RewriteHistoryTests(unittest.TestCase):
    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.engine = create_engine(f"sqlite:///{directory / 'test.db'}")
        self.addCleanup(self.engine.dispose)
        self.db = sessionmaker(bind=self.engine)
        for module in (api, history):
            self.enterContext(patch.object(module, "SessionLocal", self.db))
        Base.metadata.create_all(self.engine, tables=[UserAccount.__table__, AiRewriteHistory.__table__])
        with self.db.begin() as db:
            for i in (1, 2, 3, 4):
                db.add(UserAccount(id=i, username=f"offline{i}", password_hash="disabled",
                                   plan_tier="free" if i == 3 else "paid",
                                   access_expires_at=datetime(2000, 1, 1) if i == 4 else None))
        self.enterContext(tenant_scope(1))

    def save(self, **changes):
        return history.save_rewrite_history(**{
            "owner_user_id": 1, "task_name": "演示任务", "source_kind": "clone",
            "provider": "grok", "model": "test-model", "mode": "auto", "status": "rewritten",
            "original_text": "原文\n\n📰", "input_text": "清洗后", "rewritten_text": "<b>正文</b>",
            "calls": [], **changes,
        })

    def test_original_prompt_and_rewrite_are_independent_of_future_edits(self):
        source = "  原文\n\n📰" * 500
        calls = [
            {"stage": stage, "model": "demo", "selected": i == 1, "messages": [
                {"role": "system", "content": "规则\n" * 1000},
                {"role": "user", "content": f"第 {i} 次\n{source}"},
            ]}
            for i, stage in enumerate(["analysis", "rewrite", "rewrite"])
        ]
        record_id = self.save(calls=calls, original_text=source)
        calls[1]["model"] = "changed"
        response = Response()
        record = api.history_detail(response, record_id)
        self.assertIn("no-store", response.headers["cache-control"])
        self.assertEqual(record["original_text"], source)
        self.assertEqual(record["input_text"], "清洗后")
        self.assertEqual(record["rewritten_text"], "<b>正文</b>")
        self.assertEqual(record["calls"][1]["messages"][1]["content"], f"第 1 次\n{source}")
        self.assertEqual(record["calls"][1]["model"], "demo")
        self.assertEqual([c["selected"] for c in record["calls"]], [False, True, False])
        self.assertTrue(record["created_at"].endswith("Z"))

    def test_whitelist_before_storage_and_no_fake_result_on_failure(self):
        calls = [{"stage": "rewrite", "model": "demo", "headers": {"authorization": "unsafe"},
                  "api_key": "unsafe", "raw_response": "unsafe", "selected": False,
                  "messages": [{"role": "system", "content": "仅输出文字", "other": "unsafe"},
                               {"role": "user", "content": "api_key=unsafe"},
                               {"role": "unknown", "content": "unsafe"}]}]
        record_id = self.save(status="failed", calls=calls, rewritten_text="")
        with self.db() as db:
            stored = db.get(AiRewriteHistory, record_id)
            self.assertNotIn("unsafe", json.dumps(stored.calls))
            self.assertEqual(len(stored.calls[0]["messages"]), 2)
        result = api.history_detail(Response(), record_id)
        self.assertEqual((result["status"], result["rewritten_text"]), ("failed", ""))

    def test_pagination_and_foreign_record_hidden_even_from_administrator(self):
        self.assertEqual(api.list_history(Response()), {"items": [], "total": 0})
        first = self.save(original_text="头" * 140)
        last = self.save(status="preserved")
        with tenant_scope(None):
            other = self.save(owner_user_id=2)
        with tenant_scope(1, is_admin=True):
            response = Response()
            page = api.list_history(response, page_size=1)
            self.assertIn("no-store", response.headers["cache-control"])
            self.assertEqual(page["total"], 2)
            self.assertEqual(page["items"][0]["id"], last)
            item, = api.list_history(Response(), page=2, page_size=1)["items"]
            self.assertEqual((item["id"], item["excerpt"]), (first, "头" * 100))
            self.assertFalse(set(item).intersection({"original_text", "input_text", "rewritten_text", "calls"}))
            for record_id in (other, 9999):
                with self.assertRaises(HTTPException) as error:
                    api.history_detail(Response(), record_id)
                self.assertEqual(error.exception.status_code, 404)
        with self.assertRaises(PermissionError):
            self.save(owner_user_id=2)
        with self.assertRaises(PermissionError):
            self.save(owner_user_id=None)

    def test_access_requires_current_owner_and_ai_entitlement(self):
        record_id = self.save()
        for owner, status in [(None, 401), (3, 403), (4, 403)]:
            with tenant_scope(owner):
                for endpoint, args in [(api.list_history, ()), (api.history_detail, (record_id,))]:
                    with self.assertRaises(HTTPException) as error:
                        endpoint(Response(), *args)
                    self.assertEqual(error.exception.status_code, status)


class RewriteHistoryUpgradeTests(unittest.TestCase):
    def test_startup_adds_empty_history_and_preserves_old_rows_and_new_entries(self):
        path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "legacy.db"
        engine = create_engine(f"sqlite:///{path}")
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(init_db, "engine", engine))
        self.enterContext(patch.object(init_db, "ensure_defaults"))
        old = [table for table in Base.metadata.sorted_tables if table is not AiRewriteHistory.__table__]
        Base.metadata.create_all(engine, tables=old)
        with engine.begin() as connection:
            connection.exec_driver_sql(
                "INSERT INTO ai_prompt_templates (owner_user_id,name,content,content_type)"
                " VALUES (1,'demo','原有提示词','')"
            )
        init_db.init_db()
        self.assertTrue(inspect(engine).has_table("ai_rewrite_history"))
        sessions = sessionmaker(bind=engine)
        with sessions() as db:
            self.assertEqual(db.query(AiRewriteHistory).count(), 0)
        with patch.object(history, "SessionLocal", sessions), tenant_scope(1):
            record_id = history.save_rewrite_history(
                owner_user_id=1, task_name="试写", source_kind="preview", provider="deepseek",
                model="demo", mode="auto", status="rewritten", original_text="天气晴",
                input_text="天气晴", rewritten_text="晴天", calls=[],
            )
        init_db.init_db()
        with sessions() as db:
            self.assertEqual(db.get(AiRewriteHistory, record_id).rewritten_text, "晴天")
        backup, = path.parent.glob("legacy.db.bak_init_db_*")
        with closing(sqlite3.connect(backup)) as saved, closing(sqlite3.connect(":memory:")) as restored:
            saved.backup(restored)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(restored.execute("SELECT content FROM ai_prompt_templates").fetchall(), [("原有提示词",)])
            self.assertIsNone(restored.execute("SELECT name FROM sqlite_master WHERE name='ai_rewrite_history'").fetchone())
