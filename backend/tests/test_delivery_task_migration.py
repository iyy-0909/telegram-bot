"""Build and restore only synthetic legacy databases."""
from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import MetaData, create_engine, event, inspect

import init_db
from db.channel_reads import VIEWS
from db.models import Base, CloneTask, ListenerTask
from migrate_task_ids import needs_task_id_upgrade


class ReceiptAndInboxMigrationTests(unittest.TestCase):
    def test_old_drafts_and_confirmation_keys_survive_two_upgrades_and_restore(self):
        folder = self.enterContext(tempfile.TemporaryDirectory())
        path = Path(folder) / "legacy.db"
        engine = create_engine(f"sqlite:///{path}")
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(init_db, "engine", engine))
        self.enterContext(patch.object(init_db, "ensure_defaults"))
        init_db.init_db()
        with engine.begin() as conn:
            sql = conn.exec_driver_sql
            sql("ALTER TABLE douyin_deliveries DROP COLUMN target_summary")
            for field in ("ai_excluded", "live_received", "telegram_edited_at"):
                sql(f"ALTER TABLE account_private_messages DROP COLUMN {field}")
            sql("INSERT INTO douyin_deliveries(owner_user_id,request_id,fingerprint,status,created_at) "
                "VALUES(1,?,?,'unknown',datetime('now'))", ("c" * 32, "d" * 64))
            sql("INSERT INTO account_private_messages(owner_user_id,account_id,peer_id,telegram_user_id,"
                "telegram_message_id,direction,text) VALUES(1,2,3,'4',5,'incoming','fixture')")
        previous = set(path.parent.glob("legacy.db.bak_init_db_*"))
        for _ in range(2):
            init_db.init_db()
            with engine.connect() as conn:
                self.assertEqual(conn.exec_driver_sql(
                    "SELECT request_id,status,target_summary FROM douyin_deliveries"
                ).one(), ("c" * 32, "unknown", None))
                self.assertEqual(conn.exec_driver_sql(
                    "SELECT text,ai_excluded,live_received,telegram_edited_at FROM account_private_messages"
                ).one(), ("fixture", None, None, None))
        backup, = set(path.parent.glob("legacy.db.bak_init_db_*")) - previous
        with closing(sqlite3.connect(backup)) as saved, closing(sqlite3.connect(":memory:")) as restored:
            saved.backup(restored)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(restored.execute("SELECT request_id FROM douyin_deliveries").fetchone(), ("c" * 32,))
            self.assertEqual(restored.execute("SELECT text FROM account_private_messages").fetchone(), ("fixture",))
            for table, field in (("douyin_deliveries", "target_summary"), ("account_private_messages", "live_received")):
                self.assertNotIn(field, {r[1] for r in restored.execute(f"PRAGMA table_info({table})")})


class DeliveryTaskMigrationTests(unittest.TestCase):
    def setUp(self):
        tmp = self.enterContext(tempfile.TemporaryDirectory())
        self.path = Path(tmp) / "old.db"
        self.engine = create_engine(f"sqlite:///{self.path}")
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(init_db, "engine", self.engine))
        self.enterContext(patch.object(init_db, "ensure_defaults"))
        for model in (CloneTask, ListenerTask):
            table = model.__table__.to_metadata(MetaData())
            table.dialect_options["sqlite"]["autoincrement"] = False
            table.create(self.engine)
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            sql = conn.exec_driver_sql
            for column in ("clone_limit_explicit", "clone_delivered_count"):
                sql(f"ALTER TABLE clone_tasks DROP COLUMN {column}")
            sql("CREATE INDEX legacy_clone_source ON clone_tasks(source_channel)")
            sql("CREATE VIEW task_runtime AS " + VIEWS["task_runtime"])
            sql("INSERT INTO clone_tasks(id,owner_user_id,name,source_channel,clone_limit,"
                "filter_dates_holidays,filter_chat_screenshot,ai_prompt_mode) "
                "VALUES(6,1,'history','@demo',2,0,0,'auto'),(10,2,'original','@example',100,0,0,'auto')")
            sql("INSERT INTO listener_tasks(id,owner_user_id,name,source_channel,filter_chat_screenshot,ai_prompt_mode) "
                "VALUES(4,1,'listener','@demo',0,'auto')")
            sql("INSERT INTO sent_messages(owner_user_id,task_id,source_message_id,grouped_id) "
                "VALUES(1,6,20,'123'),(1,6,22,'123'),(1,6,23,NULL),(1,6,24,NULL),(1,32,123,NULL)")
            sql("INSERT INTO listener_sent_messages(owner_user_id,listener_task_id,source_message_id,target_channel) "
                "VALUES(1,42,123,'@target')")
            sql("INSERT INTO clone_send_events(owner_user_id,task_id,source_message_id,status) "
                "VALUES(1,6,23,'success'),(1,6,23,'filtered'),(1,6,24,'filtered'),(2,6,25,'success')")

    def test_backup_preservation_high_water_mark_and_second_run(self):
        self.assertTrue(needs_task_id_upgrade(self.engine))
        init_db.init_db()
        self.assertFalse(needs_task_id_upgrade(self.engine))
        with self.engine.begin() as conn:
            self.assertEqual(conn.exec_driver_sql(
                "SELECT id,name,clone_limit,clone_limit_explicit,clone_delivered_count "
                "FROM clone_tasks ORDER BY id").all(),
                [(6, "history", 2, None, 2), (10, "original", 100, None, 0)])
            self.assertEqual(conn.exec_driver_sql("SELECT count(*) FROM task_runtime").scalar(), 3)
            self.assertTrue(inspect(conn).has_index("clone_tasks", "legacy_clone_source"))
            for model, old_max in ((CloneTask, 32), (ListenerTask, 42)):
                insert = model.__table__.insert().values(owner_user_id=1, name="next", source_channel="@new")
                new = conn.execute(insert).lastrowid
                self.assertGreater(new, old_max)
                conn.execute(model.__table__.delete().where(model.id == new))
                self.assertGreater(conn.execute(insert).lastrowid, new)
            conn.exec_driver_sql("UPDATE clone_tasks SET clone_delivered_count=0 WHERE id=6")
        init_db.init_db()
        with self.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql(
                "SELECT clone_delivered_count FROM clone_tasks WHERE id=6").scalar(), 0)
            self.assertEqual(conn.exec_driver_sql("SELECT count(*) FROM sent_messages").scalar(), 5)
        backup, = self.path.parent.glob("old.db.bak_init_db_*")
        with closing(sqlite3.connect(backup)) as read, closing(sqlite3.connect(":memory:")) as restored:
            read.backup(restored)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(restored.execute("SELECT count(*) FROM task_runtime").fetchone(), (3,))
            self.assertNotIn("clone_delivered_count", [r[1] for r in restored.execute("PRAGMA table_info(clone_tasks)")])

    def test_interrupted_rebuild_retains_history_and_can_retry(self):
        def interrupt(conn, cursor, sql, params, context, many):
            if "ALTER TABLE listener_tasks_with_sequence RENAME" in sql:
                raise RuntimeError("simulated interruption")
        event.listen(self.engine, "before_cursor_execute", interrupt)
        try:
            with self.assertRaisesRegex(RuntimeError, "simulated interruption"):
                init_db.init_db()
        finally:
            event.remove(self.engine, "before_cursor_execute", interrupt)
        self.assertTrue(needs_task_id_upgrade(self.engine))
        with self.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("SELECT count(*) FROM task_runtime").scalar(), 3)
            self.assertEqual(conn.exec_driver_sql("PRAGMA legacy_alter_table").scalar(), 0)
        init_db.init_db()
        self.assertFalse(needs_task_id_upgrade(self.engine))
