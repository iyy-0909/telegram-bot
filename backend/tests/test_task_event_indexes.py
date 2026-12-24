import sqlite3
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

import init_db
from auth.tenant import tenant_scope
from db import task_overview
from db.models import CloneTask, CloneSendEvent, ListenerTask, ListenerSendEvent, TASK_EVENT_INDEXES
from migrate_task_event_indexes import migrate, missing_indexes


class TaskIndexTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / 'test.db'
        self.engine = create_engine('sqlite:///' + str(self.path))
        self.addCleanup(self.engine.dispose)
        for model in (ListenerTask, CloneTask, ListenerSendEvent, CloneSendEvent):
            model.__table__.create(self.engine)
        self.now = datetime(2026, 12, 17, 11, tzinfo=timezone(timedelta(hours=8)))
        start = datetime(2026, 12, 16, 16)
        with self.engine.begin() as conn:
            for cls in (ListenerTask, CloneTask):
                conn.execute(cls.__table__.insert(), [
                    dict(id=i, owner_user_id=owner, source_channel="@source", account_id=1,
                         name="Task", target_channels="[]", created_at=start-timedelta(days=2))
                    for i, owner in [(1, 1), (2, 2), (3, 1), (4, 1)]
                ])
            for i, task, owner, source, delta, kind in [
                (1, 1, 1, "@source", 0, "success"),
                (2, 1, 1, "@source", 0, "filtered"),
                (3, 1, 1, "@other", 10, "error"),
                (4, 1, 2, "@source", 20, "error"),
                (5, 2, 2, "@source", 30, "failed"),
                (6, 3, 1, "@source", -1, "success"),
                (7, 4, 1, "@source", -300000, "success"),
            ]:
                row = dict(id=i, task_id=task, owner_user_id=owner, created_at=start+timedelta(seconds=delta),
                           event_type=kind, message="event "+str(i))
                conn.execute(ListenerSendEvent.__table__.insert(), dict(row, source_channel=source))
                conn.execute(CloneSendEvent.__table__.insert(), row)

    def test_backup_before_upgrade_and_no_repeated_changes(self):
        for index in TASK_EVENT_INDEXES:
            index.drop(self.engine)
        with patch.object(init_db, "engine", self.engine), patch.object(init_db, "get_sqlite_db_path", return_value=self.path):
            backup = migrate()
            self.assertTrue(backup.is_file())
            self.assertIsNone(migrate())
            self.assertEqual(missing_indexes(self.engine), [])
            with closing(sqlite3.connect(backup)) as old, closing(sqlite3.connect(self.path)) as new:
                for idx in TASK_EVENT_INDEXES:
                    self.assertNotIn(idx.name, {x[1] for x in old.execute(f'pragma index_list({idx.table.name})')})
                    query = f"select * from {idx.table.name} order by id"
                    self.assertEqual(old.execute(query).fetchall(), new.execute(query).fetchall())

    def test_latest_per_task_and_tenant_boundaries(self):
        tasks = [SimpleNamespace(id=n) for n in range(1, 5)]
        with patch.object(task_overview, 'SessionLocal', sessionmaker(bind=self.engine)), \
                patch.object(task_overview, 'app_now', return_value=self.now), tenant_scope(1):
            stats, latest = task_overview.event_overview(tasks, listener=True)
            self.assertEqual(stats[1], dict(success=1, skipped=1, failed=0))
            self.assertEqual(set(latest), {1, 3})
            self.assertEqual(latest[1]['message'], 'event 2')
            self.assertEqual(stats[3]['success'], 0)
            self.assertEqual(stats[2]['failed'], 0)
            clones, latest = task_overview.event_overview(tasks, listener=False)
            self.assertEqual(clones[1], dict(success=1, skipped=1, failed=1))
            self.assertEqual(clones[2]['failed'], 0)
            self.assertEqual(latest, {})
            self.assertEqual(task_overview.event_overview([], listener=True), ({}, {}))
