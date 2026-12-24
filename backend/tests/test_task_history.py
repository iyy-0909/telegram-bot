import unittest
from datetime import datetime, timedelta
from unittest.mock import patch

from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import task_history
from api.task_history import HistoryQuery, query_history
from auth.tenant import tenant_scope
from db.models import CloneSendEvent, CloneTask, ListenerSendEvent, ListenerTask


class TaskHistoryTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        self.enterContext(patch.object(task_history, "SessionLocal", sessionmaker(bind=engine)))
        self.enterContext(tenant_scope(1))
        start = datetime(2026, 12, 16, 16)
        for task, event in ((CloneTask, CloneSendEvent), (ListenerTask, ListenerSendEvent)):
            task.__table__.create(engine)
            event.__table__.create(engine)
            with engine.begin() as db:
                db.execute(task.__table__.insert(), [
                    dict(id=i, owner_user_id=i, name="早报" if i == 1 else "其他用户",
                         account_id=i, source_channel="@news_abc", target_channels="[]")
                    for i in (1, 2)
                ])
                db.execute(event.__table__.insert(), [
                    dict(id=i, owner_user_id=1, task_id=1, target="@target", source_message_id=i,
                         message="旧记录 100%_命中" if i == 1 else "已完成",
                         event_type="failed" if i==1 else "success",
                         created_at=start + timedelta(days=1) if i>2 else start + timedelta(seconds=i-2))
                    for i in range(1, 226)
                ])
                db.execute(event.__table__.insert(), [
                    dict(id=i, owner_user_id=owner, task_id=tid, target=target,
                         source_message_id=i, grouped_id="88", message="相册",
                         created_at=start + timedelta(days=2))
                    for i, owner, tid, target in [
                        (226, 1, 1, "a"), (227, 1, 1, "a"), (228, 1, 1, "b"),
                        (229, 2, 2, "c"), (230, 2, 1, "d"), (231, 1, 900, "deleted"),
                    ]
                ])

    def test_no_condition_never_opens_database(self):
        with patch.object(task_history, "SessionLocal", side_effect=AssertionError):
            for listener in [True, False]:
                data = query_history(HistoryQuery(keyword="  ", event_type=" ", page=2), listener=listener)
                self.assertEqual((data["total"], data["events"]), (0, []))

    def test_older_than_previous_limit_and_literal_search(self):
        for listener in [True, False]:
            for word in ("100%_", "命中", "旧记录"):
                result = query_history(HistoryQuery(keyword=word, event_type="failed", task_id=1), listener=listener)
                self.assertEqual([x["id"] for x in result["events"]], [1])
            self.assertEqual(query_history(HistoryQuery(keyword="100%X"), listener=listener)["total"], 0)
            self.assertEqual(query_history(HistoryQuery(keyword="早报"), listener=listener)["total"], 227)
            self.assertEqual(query_history(HistoryQuery(keyword="https://t.me/NEWS_ABC"), listener=listener)["total"], 227)

    def test_pagination_time_boundary_and_duplicates(self):
        for listener in [True, False]:
            def page(**params):
                return query_history(HistoryQuery(**params), listener=listener)
            self.assertEqual([x["id"] for x in page(day="2026-12-17")["events"]], [2])
            first, second = page(task_id=1), page(task_id=1, page=2)
            self.assertEqual((first["total"], second["total"]), (227, 227))
            self.assertEqual([x["id"] for x in first["events"] + second["events"]],
                             [228, 227] + list(range(225, 187, -1)))
            self.assertEqual(page(task_id=900)["total"], 1)
            self.assertEqual(page(task_id=2)["events"], [])
            self.assertEqual(page(keyword="其他用户")["events"], [])
            self.assertEqual(page(keyword="相册")["total"], 3)
            with tenant_scope(2):
                self.assertEqual(page(keyword="相册")["total"], 2)
                self.assertEqual(page(keyword="早报")["total"], 0)

    def test_request_bounds(self):
        for data in ({"day":"bad"}, {"task_id":0}, {"page":0}, {"limit":101}, {"keyword":"x"*121}):
            with self.assertRaises(ValidationError):
                HistoryQuery(**data)
