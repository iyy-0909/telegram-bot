from datetime import datetime
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from auth.tenant import tenant_scope
from db import channel_overview, crud_my_channels
from db.models import (
    Account,
    AccountManagedChannel,
    Base,
    BotAccount,
    CloneTask,
    ListenerTask,
    MyChannel,
    SearchBot,
    SearchBotChannelSubmission,
    SentMessage,
    TaskChannelLink,
)
from migrate_task_channel_links import migrate


class ChannelOverviewTests(unittest.TestCase):
    def setUp(self):
        self.database_dir = tempfile.TemporaryDirectory()
        self.engine = create_engine(f"sqlite:///{(Path(self.database_dir.name) / 'overview.db').as_posix()}")
        Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, autoflush=False)
        self.patches = [
            patch.object(channel_overview, "SessionLocal", self.factory),
            patch.object(crud_my_channels, "SessionLocal", self.factory),
        ]
        for item in self.patches:
            item.start()

    def tearDown(self):
        for item in reversed(self.patches):
            item.stop()
        self.engine.dispose()
        self.database_dir.cleanup()

    def test_links_survive_rename_and_overview_stays_with_owner(self):
        with self.factory() as db:
            channel = MyChannel(owner_user_id=1, title="资讯", username="@news_old", chat_id="-100123")
            other_channel = MyChannel(owner_user_id=2, title="他人", username="@news_old", chat_id="-100999")
            bot = BotAccount(owner_user_id=1, name="发布 Bot", username="@publisher", token="test-only")
            account = Account(owner_user_id=1, name="采集账号", session_path="test-one.session")
            other_account = Account(owner_user_id=2, name="他人账号", session_path="test-two.session")
            db.add_all([account, other_account])
            db.flush()
            search_bot = SearchBot(owner_user_id=1, name="搜索 Bot", username="@searcher")
            task = CloneTask(
                owner_user_id=1, name="克隆资讯", source_channel="@source",
                target_channels=json.dumps(["https://t.me/news_old"]), bot_id=None,
                status="running", last_message_id=42, account_id=account.id,
            )
            other_task = CloneTask(
                owner_user_id=2, name="他人任务", source_channel="@source",
                target_channels=json.dumps(["@news_old"]), account_id=other_account.id,
            )
            db.add_all([channel, other_channel, bot, search_bot, task, other_task])
            db.flush()
            task.bot_id = bot.id
            channel.bot_id = bot.id
            channel_id, task_id = channel.id, task.id
            channel_overview.reconcile_task_links(db, "clone", task)
            channel_overview.reconcile_task_links(db, "clone", other_task)
            db.add(SentMessage(owner_user_id=1, task_id=task.id, source_message_id=40))
            db.add_all([
                SearchBotChannelSubmission(
                    owner_user_id=1, my_channel_id=channel.id, search_bot_id=search_bot.id,
                    collection_status="collected", is_current=False,
                ),
                SearchBotChannelSubmission(
                    owner_user_id=1, my_channel_id=channel.id, search_bot_id=search_bot.id,
                    review_status="reviewing", collection_status="not_collected", is_current=False,
                ),
            ])
            db.commit()

            channel.username = "@news_new"
            channel_overview.reconcile_task_links(db, "clone", task)
            db.commit()
            links = db.query(TaskChannelLink).filter(TaskChannelLink.task_id == task_id).all()
            self.assertEqual([(link.my_channel_id, link.role) for link in links], [(channel_id, "target")])

        overview = channel_overview.get_channel_overview(channel_id)
        self.assertEqual(overview["collection_status"], "审核中")
        self.assertEqual([task["name"] for task in overview["tasks"]], ["克隆资讯"])
        self.assertEqual(overview["tasks"][0]["sent_count"], 1)
        self.assertEqual(overview["tasks"][0]["last_message_id"], 42)
        self.assertEqual([bot["name"] for bot in overview["bots"]], ["发布 Bot"])
        self.assertEqual(crud_my_channels.get_channel_collection_status_map([channel_id])[channel_id], "审核中")
        hidden = channel_overview.get_channel_overview(channel_id, include_clone=False)
        self.assertEqual(hidden["tasks"], [])
        self.assertFalse(hidden["permissions"]["clone_tasks"])

        with tenant_scope(2):
            self.assertIsNone(channel_overview.get_channel_overview(channel_id))

    def test_channel_activity_uses_live_workers_and_registered_listeners(self):
        with self.factory.begin() as db:
            db.add_all([
                Account(id=1, owner_user_id=1, name="采集", session_path="test"),
                MyChannel(id=1, owner_user_id=1, username="@source"),
                MyChannel(id=2, owner_user_id=1, username="@target"),
                MyChannel(id=3, owner_user_id=1, username="@disabled", status="disabled"),
            ])
            db.flush()
            def add(model, mid, **fields):
                task = model(
                    id=mid, owner_user_id=1, account_id=1, name=f"任务{mid}", source_channel="@source",
                    target_channels=json.dumps(["@target", "@disabled"] + (["@source"] if model == CloneTask else [])),
                    **fields,
                )
                db.add(task)
                db.flush()
                channel_overview.reconcile_task_links(db, "clone" if model == CloneTask else "listener", task)
            add(CloneTask, 1, status="running")
            add(CloneTask, 2, status="running")
            add(CloneTask, 3, status="done")
            add(CloneTask, 4, status="paused")
            add(ListenerTask, 1, status="running", clone_task_id=3)
            add(ListenerTask, 2, status="running")
            add(ListenerTask, 3, status="stopped", enabled=False)

        def get(connected=True, listener=True, clone=True):
            return channel_overview.channel_task_activity(
                [1, 2, 3], include_listener=listener, include_clone=clone,
                registrations=[{"source": "@source", "account_id": 1, "task_ids": [1, 3]}],
                client_for_account=lambda _: SimpleNamespace(is_connected=lambda: connected),
                workers={1, 4},
            )

        with tenant_scope(1):
            activity = get()
            for cid in (1, 2):
                active = {key for key, row in activity[cid].items() if row["is_running"]}
                self.assertEqual(active, {("listener", 1), ("clone", 1)})
                overview = channel_overview.get_channel_overview(cid, activity=activity[cid])
                self.assertEqual([(r["type"], r["id"]) for r in overview["tasks"] if r["is_running"]],
                                 [("listener", 1), ("clone", 1)])
            self.assertEqual(activity[1][("listener", 1)]["runtime_status"], "waiting")
            self.assertFalse(any(row["is_running"] for row in activity[3].values()))
            self.assertFalse(get(connected=False)[1][("listener", 1)]["is_running"])
            self.assertNotIn(("listener", 1), get(listener=False)[2])
            self.assertNotIn(("clone", 1), get(clone=False)[2])
            self.assertFalse(get(listener=False, clone=False))
        with tenant_scope(2):
            self.assertFalse(get())

    def test_card_matches_bot_to_submitter_without_reviving_old_or_blocked_results(self):
        with self.factory() as db:
            db.add_all([
                MyChannel(id=1, owner_user_id=1, username="@news"),
                MyChannel(id=2, owner_user_id=2, username="@other"),
                Account(id=3, owner_user_id=1, username="editor", name="运营", session_path="editor"),
                *[SearchBot(id=i, owner_user_id=1, name=str(i), username=f"@bot{i}") for i in range(1, 5)],
            ])
            db.flush()
            db.add(AccountManagedChannel(owner_user_id=1, account_id=3, chat_id="-1001",
                                         telegram_user_id="9876543210", role="creator", checked_at=datetime(2026, 9, 1)))
            for bot, values in [
                (1, {"manual_account_id": "111"}),
                (1, {"account_id": 3}),
                (2, {"manual_account_id": "12345678901234567890"}),
                (3, {"block_status": "blocked"}),
                (4, {"collection_status": "not_collected", "review_status": "reviewing"}),
            ]:
                db.add(SearchBotChannelSubmission(**{
                    "owner_user_id": 1, "my_channel_id": 1, "search_bot_id": bot,
                    "collection_status": "collected", **values,
                }))
            db.commit()
        with tenant_scope(1):
            result = crud_my_channels.get_channel_collections([1, 2])
            self.assertEqual(result[1]["collection_status"], "已收录")
            self.assertEqual([(r["username"], r["telegram_user_id"]) for r in result[1]["collected_bots"]],
                             [("@bot2", "12345678901234567890"), ("@bot1", "9876543210")])
            self.assertEqual(result[2]["collected_bots"], [])
            self.assertEqual(channel_overview.get_channel_overview(1)["collection_status"], "已收录")
        with tenant_scope(2):
            self.assertEqual(crud_my_channels.get_channel_collections([1])[1]["collected_bots"], [])

    def test_migration_backs_up_existing_database_and_backfills(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "channels.db"
            engine = create_engine(f"sqlite:///{path.as_posix()}")
            for table in (MyChannel.__table__, CloneTask.__table__, ListenerTask.__table__):
                table.create(engine)
            factory = sessionmaker(bind=engine)
            with factory() as db:
                db.add(MyChannel(owner_user_id=7, username="@channel"))
                db.add(CloneTask(owner_user_id=7, name="旧任务", source_channel="@source", target_channels='["@channel"]'))
                db.commit()

            backup = migrate(engine)
            self.assertTrue(backup and backup.exists())
            with factory() as db:
                links = db.query(TaskChannelLink).all()
                self.assertEqual([(row.owner_user_id, row.role) for row in links], [(7, "target")])
                db.query(TaskChannelLink).delete()
                db.commit()
            self.assertIsNone(migrate(engine))
            with factory() as db:
                self.assertEqual(db.query(TaskChannelLink).count(), 1)
            engine.dispose()


if __name__ == "__main__":
    unittest.main()
