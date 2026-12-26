"""Measure the complete prompt list on isolated SQLite, including scheduled clones."""
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from auth.tenant import tenant_scope
from db import crud_ai_prompts as prompts
from db.models import AiPromptTemplate, CloneTask, ListenerTask, ScheduledTask, SystemSetting


def template(prompt_id, owner=1, *, default=False, enabled=True):
    return AiPromptTemplate(id=prompt_id, owner_user_id=owner, name=f"模板{prompt_id}",
                            content=f"规则{prompt_id}", is_default=default, enabled=enabled)


def task(model, prompt_id, owner=1, *, enabled=True):
    return model(owner_user_id=owner, name="离线任务", source_channel="@demo",
                 enabled=enabled, ai_rewrite_enabled=True, ai_prompt_mode="fixed",
                 ai_prompt_template_id=prompt_id)


def schedule(prompt_id, owner=1, *, mode="fixed", rewrite=True, status="pending"):
    settings = {"ai_rewrite_enabled": rewrite, "ai_prompt_template_id": prompt_id}
    if mode is not None:
        settings["ai_prompt_mode"] = mode
    return ScheduledTask(owner_user_id=owner, my_channel_id=1, target_channel="@demo", content="",
                         repeat="once", schedule_date="2099-04-01", send_time="10:00", status=status,
                         clone_config={"settings": settings, "targets": ["@demo", "@another"]})


class PromptUsageQueriesTest(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://")
        self.addCleanup(self.engine.dispose)
        for model in (AiPromptTemplate, CloneTask, ListenerTask, ScheduledTask, SystemSetting):
            model.__table__.create(self.engine)
        self.db = sessionmaker(bind=self.engine, autoflush=False)
        self.enterContext(patch.object(prompts, "SessionLocal", self.db))

    def measured_list(self, owner):
        selects = []

        def record(_connection, _cursor, statement, *_args):
            if statement.lstrip().upper().startswith("SELECT"):
                selects.append(statement)

        event.listen(self.engine, "before_cursor_execute", record)
        try:
            with tenant_scope(owner):
                rows = prompts.list_ai_prompts()
        finally:
            event.remove(self.engine, "before_cursor_execute", record)
        self.assertGreater(len(selects), 0)
        self.assertLessEqual(len(selects), 5)
        return rows

    def assert_usage(self, row, clones, listeners, scheduled):
        self.assertEqual(
            (row["clone_task_count"], row["listener_task_count"], row["scheduled_task_count"], row["usage_count"]),
            (clones, listeners, scheduled, clones + listeners + scheduled),
        )

    def test_select_budget_with_existing_default_and_all_three_reference_types(self):
        previous = 0
        for size in (1, 10, 50, 100):
            with self.subTest(size=size):
                with self.db.begin() as db:
                    db.add_all(template(i, default=i == 1) for i in range(previous + 1, size + 1))
                    db.flush()
                    db.add_all([task(CloneTask, size), task(ListenerTask, size), schedule(size)])
                rows = self.measured_list(1)
                self.assertEqual(len(rows), size)
                self.assertEqual(rows[0]["id"], 1)
                self.assertTrue(rows[0]["is_default"])
                for row in rows:
                    used = int(row["id"] in (1, 10, 50, 100))
                    self.assert_usage(row, used, used, used)
                previous = size

    def test_empty_library_initializes_one_default_and_null_references_do_not_count(self):
        with tenant_scope(1):
            first, = prompts.list_ai_prompts()
        self.assertTrue(first["is_default"] and first["enabled"] and first["content"])
        self.assert_usage(first, 0, 0, 0)
        with self.db.begin() as db:
            plain = schedule(None)
            plain.clone_config = None
            db.add_all([plain, schedule(None), task(CloneTask, None), task(ListenerTask, None)])
        again, = self.measured_list(1)
        self.assertEqual(again["id"], first["id"])
        self.assert_usage(again, 0, 0, 0)

    def test_nondefault_and_disabled_templates_keep_distinct_task_references(self):
        with self.db.begin() as db:
            db.add_all([template(1, default=True), template(2), template(3, enabled=False), template(4)])
            db.flush()
            db.add_all([
                task(CloneTask, 1), task(ListenerTask, 1),
                task(CloneTask, 2), task(CloneTask, 2, enabled=False), task(ListenerTask, 2),
                schedule(2, status="paused"), schedule(2, mode=None),  # Legacy fixed selection.
                schedule(2, mode="auto"), schedule(2, mode="routed"), schedule(2, rewrite=False),
                task(ListenerTask, 3, enabled=False),
            ])
        rows = {row["id"]: row for row in self.measured_list(1)}
        self.assertTrue(rows[1]["is_default"])
        self.assert_usage(rows[1], 1, 1, 0)
        self.assertFalse(rows[2]["is_default"])
        self.assert_usage(rows[2], 2, 1, 2)
        self.assertFalse(rows[3]["enabled"])
        self.assert_usage(rows[3], 0, 1, 0)
        self.assert_usage(rows[4], 0, 0, 0)

    def test_owners_are_isolated_even_with_stale_cross_user_references(self):
        with self.db.begin() as db:
            db.add_all([template(1, default=True), template(2, owner=2, default=True)])
            db.flush()
            db.add_all([task(CloneTask, 1), task(ListenerTask, 2, owner=2),
                        schedule(2, owner=2), schedule(1, owner=2)])
        # Seed invalid legacy references directly in this synthetic fixture.
        # Regular writes reject them, but list counts must still ignore them.
        with self.engine.begin() as conn:
            for model in (CloneTask, ListenerTask):
                conn.execute(model.__table__.insert().values(
                    owner_user_id=2, ai_prompt_template_id=1, name="旧任务", source_channel="@demo",
                ))
        with tenant_scope(1, is_admin=True):
            first, = prompts.list_ai_prompts()
        second, = self.measured_list(2)
        self.assertEqual((first["id"], second["id"]), (1, 2))
        self.assert_usage(first, 1, 0, 0)
        self.assert_usage(second, 0, 1, 1)
        # Background callers pass the owner explicitly without request-level filters.
        for owner, expected in ((1, first), (2, second)):
            self.assertEqual(prompts.list_ai_prompts(owner), [expected])
