"""Exercise the regular startup migration with a pre-attachment task table."""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, inspect

import init_db
from db.models import Base


class ScheduledVideoMigrationTests(unittest.TestCase):
    def setUp(self):
        self.path = Path(self.enterContext(tempfile.TemporaryDirectory())) / "old.db"
        self.engine = create_engine(f"sqlite:///{self.path}")
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(init_db, "engine", self.engine))
        self.enterContext(patch.object(init_db, "ensure_defaults"))
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("DROP TABLE scheduled_requests")
            conn.exec_driver_sql("ALTER TABLE scheduled_tasks DROP COLUMN delivery_binding")
            conn.exec_driver_sql("ALTER TABLE scheduled_tasks DROP COLUMN video")
            conn.exec_driver_sql(
                "INSERT INTO scheduled_tasks(id,owner_user_id,my_channel_id,target_channel,content,buttons,"
                "clone_config,repeat,schedule_date,send_time,status,last_error,created_at,updated_at) "
                "VALUES(?,1,5,'@sample',?,'[]',?,'once','2030-01-05','08:00','paused','',"
                "CURRENT_TIMESTAMP,CURRENT_TIMESTAMP)",
                [(10, "old text", None), (11, "", '{"settings":{"account_id":2}}')],
            )

    def test_startup_preserves_old_rows_and_backup_is_restorable(self):
        init_db.init_db()
        init_db.init_db()
        with self.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("SELECT count(*) FROM scheduled_requests").scalar(), 0)
            self.assertEqual(conn.exec_driver_sql("SELECT count(delivery_binding) FROM scheduled_tasks").scalar(), 0)
            self.assertEqual(conn.exec_driver_sql(
                "SELECT id,content,clone_config,status,video FROM scheduled_tasks ORDER BY id"
            ).all(), [
                (10, "old text", None, "paused", None),
                (11, "", '{"settings":{"account_id":2}}', "paused", None),
            ])
        backup, = self.path.parent.glob("old.db.bak_init_db_*")
        with closing(sqlite3.connect(backup)) as src, closing(sqlite3.connect(":memory:")) as restored:
            src.backup(restored)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(restored.execute("SELECT count(*) FROM scheduled_tasks").fetchone(), (2,))
            self.assertNotIn("video", [col[1] for col in restored.execute("PRAGMA table_info(scheduled_tasks)")])
            self.assertNotIn("delivery_binding", [col[1] for col in restored.execute("PRAGMA table_info(scheduled_tasks)")])
            self.assertFalse(restored.execute("PRAGMA table_info(scheduled_requests)").fetchall())

    def test_failed_backup_stops_before_adding_column(self):
        with patch.object(init_db, "backup_database_if_needed", side_effect=RuntimeError("backup failed")):
            with self.assertRaisesRegex(RuntimeError, "backup failed"):
                init_db.init_db()
        self.assertNotIn("video", [col["name"] for col in inspect(self.engine).get_columns("scheduled_tasks")])
        self.assertFalse(inspect(self.engine).has_table("scheduled_requests"))
