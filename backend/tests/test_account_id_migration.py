import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, event, inspect, MetaData
from sqlalchemy.exc import IntegrityError

import init_db
from db.models import Account, Base, ScheduledTask
from migrate_account_ids import needs_account_id_upgrade


class AccountIdMigrationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.path = root / "legacy.db"
        self.engine = create_engine(f"sqlite:///{self.path}")
        self.addCleanup(self.engine.dispose)
        self.enterContext(patch.object(init_db, "engine", self.engine))
        self.enterContext(patch.object(init_db, "ensure_defaults"))
        legacy = Account.__table__.to_metadata(MetaData())
        legacy.dialect_options["sqlite"]["autoincrement"] = False
        legacy.create(self.engine)
        Base.metadata.create_all(self.engine)
        with self.engine.begin() as conn:
            conn.exec_driver_sql("CREATE INDEX legacy_name ON accounts(name)")
            conn.exec_driver_sql("INSERT INTO accounts(id,owner_user_id,name,session_path) VALUES(5,1,'keep','a')")
            conn.exec_driver_sql("INSERT INTO account_private_peers(owner_user_id,account_id,telegram_user_id) "
                                 "VALUES(2,19,'test')")

    def test_backup_can_be_restored_and_restart_does_not_reuse_ids(self):
        self.assertTrue(needs_account_id_upgrade(self.engine))
        init_db.init_db()
        self.assertFalse(needs_account_id_upgrade(self.engine))
        self.assertTrue(inspect(self.engine).has_index("accounts", "legacy_name"))
        with self.engine.begin() as conn:
            self.assertEqual(conn.exec_driver_sql("SELECT id,owner_user_id,name FROM accounts").one(),
                             (5, 1, "keep"))
            with self.assertRaises(IntegrityError):
                conn.exec_driver_sql("INSERT INTO accounts(owner_user_id,name,session_path) VALUES(1,'dup','a')")
            new_id = conn.exec_driver_sql("INSERT INTO accounts(owner_user_id,name,session_path) "
                                          "VALUES(2,'new','a')").lastrowid
            self.assertGreater(new_id, 19)
            conn.exec_driver_sql("DELETE FROM accounts WHERE id=?", (new_id,))
        self.engine.dispose()
        init_db.init_db()
        with self.engine.begin() as conn:
            result = conn.exec_driver_sql("INSERT INTO accounts(owner_user_id,name,session_path) VALUES(1,'next','b')")
            self.assertGreater(result.lastrowid, new_id)
        backup, = self.path.parent.glob("legacy.db.bak_init_db_*")
        with closing(sqlite3.connect(backup)) as source, closing(sqlite3.connect(":memory:")) as restored:
            source.backup(restored)
            self.assertEqual(restored.execute("PRAGMA integrity_check").fetchone(), ("ok",))
            self.assertEqual(restored.execute("SELECT id,name FROM accounts").fetchall(), [(5, "keep")])
            self.assertNotIn("AUTOINCREMENT", restored.execute(
                "SELECT sql FROM sqlite_master WHERE name='accounts'").fetchone()[0].upper())

    def test_empty_account_table_still_skips_referenced_ids(self):
        with self.engine.begin() as conn:
            conn.exec_driver_sql("DELETE FROM accounts")
            conn.execute(ScheduledTask.__table__.insert().values(
                owner_user_id=1, my_channel_id=2, content="", target_channel="@offline",
                repeat="once", schedule_date="2026-12-20", send_time="10:00",
                clone_config={"settings": {"account_id": 25}},
            ))
        init_db.init_db()
        with self.engine.begin() as conn:
            result = conn.exec_driver_sql("INSERT INTO accounts(owner_user_id,name,session_path) VALUES(3,'new','b')")
            self.assertGreater(result.lastrowid, 25)

    def test_interrupted_rebuild_rolls_back_the_original_table_and_indexes(self):
        @event.listens_for(self.engine, "before_cursor_execute")
        def stop_before_rename(conn, cursor, sql, params, context, many):
            if sql.startswith("ALTER TABLE accounts_with_sequence"):
                raise RuntimeError("simulated interruption")

        with self.assertRaisesRegex(RuntimeError, "simulated interruption"):
            init_db.init_db()
        self.assertTrue(needs_account_id_upgrade(self.engine))
        self.assertTrue(inspect(self.engine).has_index("accounts", "legacy_name"))
        self.assertFalse(inspect(self.engine).has_table("accounts_with_sequence"))
        with self.engine.connect() as conn:
            self.assertEqual(conn.exec_driver_sql("SELECT id,name FROM accounts").all(), [(5, "keep")])

    def test_failed_backup_stops_before_table_change(self):
        with patch.object(init_db, "backup_database_if_needed", side_effect=RuntimeError("backup failed")):
            with self.assertRaisesRegex(RuntimeError, "backup failed"):
                init_db.init_db()
        self.assertTrue(needs_account_id_upgrade(self.engine))
