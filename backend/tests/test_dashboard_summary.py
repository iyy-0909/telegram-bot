import unittest
from datetime import datetime, timedelta
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import server
from auth.tenant import tenant_scope
from db import task_overview
from db.models import Account, CloneSendEvent, CloneTask, ListenerSendEvent, ListenerTask
from utils.time_utils import app_timezone


class DashboardSummaryTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.enterContext(tenant_scope(1))
        self.enterContext(patch.object(server.user_store, "SessionLocal", sessionmaker(bind=engine)))
        now = datetime(2026, 12, 18, 10, tzinfo=app_timezone())
        self.enterContext(patch.object(task_overview, "app_now", return_value=now))
        self.enterContext(patch.object(server.runtime_queue_state, "snapshot", side_effect=AssertionError))
        self.enterContext(patch.object(server.account_manager, "clients", {
            i: SimpleNamespace(is_connected=lambda: True) for i in (1, 2, 3)
        }))
        self.enterContext(patch.object(server.clone_manager, "snapshot", return_value={"running_task_ids": [1, 2]}))
        self.enterContext(patch.object(server, "get_registered_listener_snapshot", return_value=[
            dict(account_id=1, source="@source", task_ids=[1]),
        ]))
        start = datetime(2026, 12, 17, 16)
        with engine.begin() as db:
            Account.__table__.create(db)
            db.execute(Account.__table__.insert(), [
                dict(id=i, owner_user_id=2 if i == 2 else 1, name="demo", session_path=str(i), enabled=i != 3)
                for i in (1, 2, 3, 4)
            ])
            for model, event in [(ListenerTask, ListenerSendEvent), (CloneTask, CloneSendEvent)]:
                model.__table__.create(db)
                event.__table__.create(db)
                db.execute(model.__table__.insert(), [
                    dict(id=i, owner_user_id=owner, name="demo", enabled=True, source_channel="@source",
                         status="running", account_id=i, created_at=start - timedelta(days=8))
                    for i, owner in ((1, 1), (2, 2), (4, 1))
                ])
                for task, owner, source, when, kind in [
                    (1, 1, "@source", start, "success"),
                    (1, 1, "@source", start - timedelta(microseconds=1), "filtered"),
                    (1, 1, "@source", start - timedelta(days=6), "permission_error"),
                    (1, 1, "@source", start - timedelta(days=6, microseconds=1), "success"),
                    (1, 1, "@source", start, "received"),
                    (2, 2, "@source", start, "success"),
                    (1, 2, "@source", start, "success"),
                    (1, 1, "@old", start, "error"),
                    (99, 1, "@source", start, "success"),
                ]:
                    row = dict(owner_user_id=owner, task_id=task, event_type=kind, created_at=when)
                    if event == ListenerSendEvent:
                        row["source_channel"] = source
                    db.execute(event.__table__.insert(), row)

    def summary(self, *features):
        user = dict(role="user", feature_keys=["dashboard", *features])
        request = SimpleNamespace(state=SimpleNamespace(current_user=user))
        return server.api_runtime_dashboard(request, summary=True)

    def test_no_details_and_no_unauthorized_metrics(self):
        self.assertEqual(set(self.summary()), {"status", "checked_at"})
        data = self.summary("accounts", "bots", "listener_tasks")
        self.assertEqual(set(data), {"status", "checked_at", "accounts", "listener"})
        self.assertEqual(data["accounts"], {"enabled": 2, "online": 1})
        self.assertEqual(set(data["listener"]), {"running", "abnormal", "total", "days"})

    def test_beijing_boundaries_scope_and_active_tasks(self):
        data = self.summary("accounts", "bots", "listener_tasks", "clone_tasks")
        for key in ("listener", "clone"):
            task = data[key]
            self.assertEqual((task["total"], task["running"], task["abnormal"]), (2, 1, 1))
            days = task["days"]
            self.assertEqual(len(days), 7)
            self.assertEqual(days[0], dict(date="2026-12-12", success=0, skipped=0, failed=1))
            self.assertEqual(days[5], dict(date="2026-12-17", success=0, skipped=1, failed=0))
            self.assertEqual(days[6], dict(date="2026-12-18", success=1, skipped=0, failed=int(key == "clone")))
            self.assertEqual(sum(d["success"] for d in days), 1)

    def test_empty_tenant(self):
        with tenant_scope(3):
            data = self.summary("accounts", "bots", "clone_tasks")
            self.assertEqual(data["accounts"], dict(online=0, enabled=0))
            self.assertEqual(data["clone"]["total"], 0)
            self.assertEqual(sum(d["success"] for d in data["clone"]["days"]), 0)
