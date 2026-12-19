import unittest
from datetime import datetime, timedelta
from unittest.mock import AsyncMock, patch

from telethon.errors import (
    FloodWaitError,
    PasswordHashInvalidError,
    PhoneCodeExpiredError,
    PhoneCodeInvalidError,
    SessionPasswordNeededError,
)

from bot.account_login import AccountLoginManager, PendingAccountLogin


class AccountLoginFeedbackTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.manager = AccountLoginManager()
        self.client = AsyncMock()
        self.session = PendingAccountLogin(
            login_id="test", client=self.client, phone="+10000000000", name="test",
            session_path="data/sessions/user_7/test", proxy="", remark="",
            account_id=None, owner_user_id=7, created_at=datetime.utcnow(),
        )
        self.manager.sessions["test"] = self.session

    async def verify(self, password=""):
        return await self.manager.verify_code(
            login_id="test", owner_user_id=7, code=" 12345 ", password=password,
        )

    async def test_password_retry_keeps_exact_spaces_and_does_not_repeat_code(self):
        self.client.sign_in.side_effect = [
            SessionPasswordNeededError(None), PasswordHashInvalidError(None), None,
        ]
        self.assertTrue((await self.verify())["need_password"])
        self.client.sign_in.assert_awaited_once_with(self.session.phone, "12345")
        result = await self.verify("wrong")
        self.assertFalse(result["ok"])
        self.assertTrue(result["need_password"])
        self.assertEqual(result["code"], "password_invalid")
        self.assertIn("二步验证密码错误", result["message"])
        self.assertNotIn("wrong", str(result))
        with patch.object(self.manager, "save_account", return_value=None):
            self.assertTrue((await self.verify("  有空格  "))["ok"])
        self.client.sign_in.assert_awaited_with(password="  有空格  ")
        self.assertNotIn("test", self.manager.sessions)

    async def test_inline_password_keeps_all_whitespace(self):
        self.client.sign_in.side_effect = [SessionPasswordNeededError(None), PasswordHashInvalidError(None)]
        result = await self.verify("   ")
        self.assertEqual(result["code"], "password_invalid")
        self.client.sign_in.assert_awaited_with(password="   ")

    async def test_verify_flood_wait_uses_remaining_login_lifetime(self):
        self.session.needs_password = True
        self.session.created_at -= timedelta(minutes=9)
        for wait, restart in [(3, False), (61, True), (3307, True)]:
            self.client.sign_in.side_effect = FloodWaitError(None, capture=wait)
            result = await self.verify("test")
            self.assertFalse(result["ok"])
            self.assertEqual(result["code"], "flood_wait")
            self.assertEqual(result["retry_after"], wait)
            self.assertEqual(result["restart_required"], restart)
            self.assertIn(f"{wait} 秒", result["message"])
            self.assertTrue(self.session.needs_password)

    async def test_send_flood_wait_disconnects_and_releases_path(self):
        self.client.is_user_authorized.return_value = False
        self.client.send_code_request.side_effect = FloodWaitError(None, capture=12)
        with (
            patch("bot.account_login.TelegramClient", return_value=self.client) as factory,
            patch("bot.account_login.resolve_owner_session_path", return_value="test"),
            patch.object(self.manager, "next_session_path", return_value="test"),
            patch.object(self.manager, "find_account_by_session_path", return_value=None),
        ):
            result = await self.manager.start_login(phone=self.session.phone, owner_user_id=7)
        self.assertEqual(factory.call_args.kwargs["flood_sleep_threshold"], 0)
        self.assertEqual(result["code"], "flood_wait")
        self.assertEqual(result["retry_after"], 12)
        self.client.disconnect.assert_awaited_once()
        self.assertFalse(self.manager.reserved_session_paths)

    async def test_invalid_and_expired_codes(self):
        self.client.sign_in.side_effect = [PhoneCodeInvalidError(None), PhoneCodeExpiredError(None)]
        self.assertEqual((await self.verify())["code"], "code_invalid")
        self.assertEqual((await self.verify())["code"], "login_expired")
        self.assertNotIn("test", self.manager.sessions)
        self.client.disconnect.assert_awaited_once()
