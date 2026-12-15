import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from sqlalchemy import create_engine, inspect, text

import init_db
from bot import cloner
from bot.date_holiday_filter import find_date_or_holiday


class DateHolidayFilterTests(unittest.TestCase):
    def test_dates_have_no_past_or_future_cutoff(self):
        for text in (
            "今天是12.15", "活动12.1开始", "12.20晚场", "12/24", "12-31", "１２．０１",
            "2026-12-01", "2024/02/29", "2025.01.01", "12月1日", "12月15号",
            "十二月十五日", "2026年1月2日", "1 月 3日", "12.1-12.15", "12.1 19:00",
            "农历八月初八", "正月十五", "本月3号", "腊月廿九",
            "15号当晚", "本月 20日", "2月29日", "1\ufe0f\u20e32\ufe0f\u20e3.1",
        ):
            with self.subTest(text=text):
                self.assertTrue(find_date_or_holiday(text))

    def test_calendar_keywords(self):
        for word in ("元旦", "春节", "情人节", "中秋", "国庆节", "圣诞", "端午",
                     "七夕", "五一", "平安夜", "跨年", "Christmas", "双十一", "双11", "三八节"):
            with self.subTest(word=word):
                self.assertTrue(find_date_or_holiday("今晚" + word + "活动"))

    def test_not_a_calendar_reference(self):
        for text in (
            "", "今天明天，今晚见！", "今夜 周末 周五一起", "全天营业 12:15",
            "12.1元", "￥12.15", "价格：12.10", "折扣 8.8 折", "人均 9.90 元",
            "面积12.15平方米", "版本 v1.2.3", "192.168.1.1", "电话 13800138000",
            "中山路12号", "地铁2号线", "五一广场", "1号楼", "一日游", "每日一日三餐",
            "https://t.me/event/12.1", "@test_12_1", "13.01", "02.30", "2025-02-29",
            "2月30日", "4月31日", "12.123", "123.12", "10-20人", "8-12位", "8-12人", "预算1.5w",
        ):
            with self.subTest(text=text):
                self.assertEqual(find_date_or_holiday(text), "")

    def test_filter_still_checks_text_after_price_and_url(self):
        self.assertEqual(find_date_or_holiday("12.1元起，12.15开业"), "12.15")
        self.assertEqual(find_date_or_holiday("https://t.me/test/123 春节"), "春节")

    def test_startup_backups_old_database_before_adding_disabled_flag(self):
        with tempfile.TemporaryDirectory() as folder:
            db_path = Path(folder) / "legacy.db"
            engine = create_engine("sqlite:///" + db_path.as_posix())
            try:
                with engine.begin() as conn:
                    conn.execute(text("CREATE TABLE clone_tasks (id INTEGER PRIMARY KEY, owner_user_id INTEGER NOT NULL, name TEXT)"))
                    conn.execute(text("INSERT INTO clone_tasks VALUES (1, 1, 'legacy')"))
                with patch.object(init_db, "engine", engine), patch.object(init_db, "ensure_defaults"):
                    init_db.init_db()
                    init_db.init_db()
                with engine.connect() as conn:
                    self.assertEqual(conn.execute(text("SELECT name, filter_dates_holidays FROM clone_tasks")).one(), ("legacy", 0))
                backup, = Path(folder).glob("legacy.db.bak_init_db_*")
                original = create_engine("sqlite:///" + backup.as_posix())
                try:
                    self.assertNotIn("filter_dates_holidays", {c["name"] for c in inspect(original).get_columns("clone_tasks")})
                finally:
                    original.dispose()
            finally:
                engine.dispose()


class CloneDatePolicyTests(unittest.IsolatedAsyncioTestCase):
    async def test_disabled_is_backward_compatible(self):
        task = SimpleNamespace(id=1)
        with patch.object(cloner, "process_content_async", return_value={"blocked": False}) as process:
            _, result = await cloner.process_current_clone_content("12.1开业", task)
        self.assertFalse(result["blocked"])
        process.assert_awaited_once()

    async def test_no_processing_for_blocked_date_or_secondary_caption(self):
        task = SimpleNamespace(id=1, filter_dates_holidays=True)
        album = [SimpleNamespace(message=caption) for caption in ("今晚", "圣诞狂欢")]
        with patch.object(cloner, "process_content_async") as process:
            _, single = await cloner.process_current_clone_content("12.1开业", task)
            _, group = await cloner.process_current_clone_content("今晚", task, album_messages=album)
        process.assert_not_awaited()
        self.assertEqual(single["filter_keyword"], "12.1")
        self.assertEqual(group["filter_keyword"], "圣诞")
        self.assertTrue(single["blocked"] and group["blocked"])

    async def test_filter_enabled_while_queued(self):
        task = SimpleNamespace(id=1, filter_dates_holidays=False, filter_qr_code=False)
        state = {"policy_signature": cloner._clone_content_policy_signature(task), "passthrough": False}
        task.filter_dates_holidays = True
        with (
            patch.object(cloner, "disabled_target_keys", return_value=set()),
            patch.object(cloner, "send_prepared_by_bot") as send,
        ):
            result = await cloner._send_clone_prepared_with_runtime_guard(
                "@destination", {}, task=task, state=state, source_payload=None,
                text="改写后内容", raw_text="12月15日",
            )
        self.assertTrue(result["filtered"])
        self.assertIn("12月15日", result["content_filter"])
        self.assertFalse(state["passthrough"])
        send.assert_not_awaited()
