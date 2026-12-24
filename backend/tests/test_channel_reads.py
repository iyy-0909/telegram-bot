import asyncio
import unittest
from datetime import datetime
from unittest.mock import patch

from sqlalchemy import create_engine, text
from sqlalchemy.orm import sessionmaker

from api import channel_pages
from auth.tenant import tenant_scope
from db import channel_overview, crud_my_channels, crud_managed_channels, models as m
from db.channel_reads import collection_rows, install_channel_reads, needs_channel_reads, runtime_rows


class ChannelReadsTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        m.Base.metadata.create_all(self.engine)
        self.factory = sessionmaker(bind=self.engine, autoflush=False)
        for module in (channel_overview, crud_my_channels, crud_managed_channels, channel_pages):
            self.enterContext(patch.object(module, "SessionLocal", self.factory))
        with self.factory.begin() as db:
            for i in [1, 2]:
                args = dict(id=i, owner_user_id=i)
                db.add_all([
                    m.Account(**args, name="a", session_path="test", username=f"account{i}"),
                    m.BotAccount(**args, name=f"bot{i}", token="test"),
                    m.SearchBot(**args, name=f"search{i}", username=f"search{i}"),
                ])
            db.flush()
            for i in [1, 2]:
                db.add_all([
                    m.MyChannel(id=i, owner_user_id=i, username="@same", chat_id="-1001", bot_id=i,
                                group_name=f"group{i}", member_count=300, can_view_member_count=i == 2,
                                creator_username="private", can_view_creator=False, delivery_status="hidden"),
                    m.AccountManagedChannel(owner_user_id=i, chat_id="-1001", account_id=i,
                                            role="creator", checked_at=datetime.utcnow()),
                    m.CloneTask(owner_user_id=i, id=i, account_id=i, name="demo",
                                source_channel="@source", target_channels='["@same"]', enabled=True, status="running"),
                ])
            db.flush()
            for i in [1, 2]:
                db.add_all([
                    m.TaskChannelLink(owner_user_id=i, my_channel_id=i, task_id=i,
                                      role="target", task_type="clone", channel_value="@same"),
                    m.SearchBotChannelSubmission(owner_user_id=i, my_channel_id=i, account_id=i,
                                                 search_bot_id=i, collection_status="collected", id=i),
                ])
        install_channel_reads(self.engine)

    def page(self, **filters):
        return channel_pages.channel_page(channel_pages.ChannelPageQuery(compact=True, **filters), None)

    def test_migration_repeat_and_newest_attempt(self):
        install_channel_reads(self.engine)
        self.assertFalse(needs_channel_reads(self.engine))
        with tenant_scope(1), self.factory.begin() as db:
            self.assertEqual(collection_rows(db, [1])[1]["collection_status"], "已收录")
            row = m.SearchBotChannelSubmission(id=7, owner_user_id=1, my_channel_id=1, search_bot_id=1,
                                               review_status="reviewing")
            db.add(row)
            db.flush()
            self.assertEqual(collection_rows(db, [1])[1]["collection_status"], "审核中")
            row.collection_status = "collected"
            row.block_status = "blocked"
            row.review_status = "rejected"
            db.flush()
            self.assertEqual(collection_rows(db, [1])[1]["collected_bots"], [])
            db.delete(row)
            db.flush()
            self.assertEqual(collection_rows(db, [1])[1]["collection_status"], "已收录")

    def test_move_and_rollback(self):
        with self.factory() as db:
            db.execute(text("UPDATE search_bot_channel_submissions SET my_channel_id=3 WHERE id=1"))
            self.assertEqual(db.scalar(text("SELECT my_channel_id FROM channel_collection_current WHERE submission_id=1")), 3)
            db.rollback()
            self.assertEqual(db.scalar(text("SELECT my_channel_id FROM channel_collection_current WHERE submission_id=1")), 1)

    def test_compact_list_and_runtime_never_cross_tenants(self):
        for i in (1, 2, 1, 2):
            with tenant_scope(i, is_admin=i == 1), self.factory() as db:
                data = self.page()
                self.assertEqual(data["groups"], [f"group{i}"])
                row, = data["items"]
                self.assertEqual(row["id"], i)
                self.assertEqual(row["bot_name"], f"bot{i}")
                self.assertEqual(row["collected_bots"][0]["account_username"], f"account{i}")
                self.assertIsNone(row["creator_username"])
                self.assertEqual(row["member_count"], 300 if i == 2 else None)
                self.assertFalse({"delivery_status", "managed_accounts", "tags", "owner_user_id"} & row.keys())
                self.assertEqual(self.page(managed_account_id=3-i)["total"], 0)
                self.assertEqual(self.page(managed_account_id=i, managed_role="creator")["total"], 1)
                self.assertEqual(self.page(keyword=f"account{3-i}")["total"], 0)
                self.assertEqual([r.id for r in runtime_rows(db, [1, 2], ["clone"])], [i])
                self.assertEqual([x.id for x in db.query(m.MyChannel)], [i])
        with self.assertRaises(PermissionError):
            self.page()

    def test_runtime_matches_legacy_and_ignores_disabled_targets(self):
        with tenant_scope(1, is_admin=True):
            kwargs = dict(include_listener=True, include_clone=True, workers={1, 2}, registrations=[],
                          client_for_account=lambda _: None)
            for status in ("enabled", "disabled"):
                crud_my_channels.update_my_channel(1, {"status": status})
                activity = channel_overview.channel_task_activity([1, 2], use_runtime_view=True, **kwargs)
                self.assertEqual(activity, channel_overview.channel_task_activity([1, 2], **kwargs))
                self.assertEqual(activity[1]["clone", 1]["is_running"], status == "enabled")

    def test_remark_skips_reconciliation_rename_keeps_original_link(self):
        with tenant_scope(1), patch.object(crud_my_channels, "reconcile_owner_tasks",
                                          wraps=channel_overview.reconcile_owner_tasks) as sync:
            crud_my_channels.update_my_channel(1, {"remark": "new"})
            sync.assert_not_called()
            crud_my_channels.update_my_channel(1, {"username": "@renamed"})
            sync.assert_called_once()
            with self.factory() as db:
                self.assertEqual(db.query(m.TaskChannelLink).one().my_channel_id, 1)

    def test_cached_scope_concurrent_owners(self):
        async def once(i):
            with tenant_scope(i, is_admin=i == 1):
                for _ in range(3):
                    await asyncio.sleep(0)
                    with self.factory() as db:
                        self.assertEqual([x.id for x in db.query(m.MyChannel)], [i])
        async def run():
            await asyncio.gather(once(1), once(2))
        asyncio.run(run())
