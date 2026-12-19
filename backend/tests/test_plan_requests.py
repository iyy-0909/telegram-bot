import asyncio
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timedelta
from pathlib import Path
from unittest.mock import AsyncMock, patch

from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from api import server
from auth.security import hash_password
from db import crud_users, plan_requests
from db.crud_users import AccessConflict
from db.models import PlanRequest, UserAccount, UserSession


class PlanRequestTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        engine = create_engine(f"sqlite:///{Path(tmp.name).as_posix()}/plans.db")
        self.addCleanup(engine.dispose)
        for model in (UserAccount, UserSession, PlanRequest):
            model.__table__.create(engine)
        self.db = sessionmaker(bind=engine)
        for module in (plan_requests, crud_users):
            self.enterContext(patch.object(module, "SessionLocal", self.db))
        self.member = crud_users.create_user("member", "test").id
        self.other = crud_users.create_user("other", "test").id

    def test_duplicate_ownership_and_history(self):
        row = plan_requests.create_request(self.member, 30)
        with self.assertRaises(AccessConflict):
            plan_requests.create_request(self.member, 90)
        with self.assertRaises(AccessConflict):
            plan_requests.decide_request(row["id"], "cancelled", self.other)
        self.assertFalse(plan_requests.my_requests(self.other))
        plan_requests.decide_request(row["id"], "cancelled", self.member)
        with self.assertRaises(AccessConflict):
            plan_requests.decide_request(row["id"], "approved", 12)
        row = plan_requests.create_request(self.member, 90)
        with self.assertRaises(ValueError):
            plan_requests.decide_request(row["id"], "rejected", 12, " ")
        plan_requests.decide_request(row["id"], "rejected", 12, "  请核对期限 ")
        history = plan_requests.my_requests(self.member)
        self.assertEqual(history[0]["reason"], "请核对期限")
        self.assertNotIn("reviewer_id", history[0])
        self.assertEqual(plan_requests.admin_requests()[0]["reviewer_id"], 12)
        self.assertEqual(crud_users.get_user_by_id(self.member)["plan_tier"], "free")

    def test_concurrent_approval_and_manual_edit_conflict(self):
        original = crud_users.get_user_by_id(self.member)
        row = plan_requests.create_request(self.member, 30)
        def approve(actor):
            try:
                return plan_requests.decide_request(row["id"], "approved", actor)
            except AccessConflict:
                return None
        with ThreadPoolExecutor(2) as pool:
            results = list(filter(None, pool.map(approve, (10, 11))))
        self.assertEqual(len(results), 1)
        updated = crud_users.get_user_by_id(self.member)
        self.assertEqual(updated["access_expires_at"], results[0]["granted_until"])
        self.assertIn("channels", updated["feature_keys"])
        self.assertIn("notifications", updated["feature_keys"])
        with self.assertRaises(AccessConflict):
            crud_users.update_user_access(self.member, plan_tier="free",
                                          expected_revision=original["access_revision"])
        renewal = plan_requests.create_request(self.member, 90)
        result = plan_requests.decide_request(renewal["id"], "approved", 12)
        self.assertEqual(datetime.fromisoformat(result["granted_until"]) -
                         datetime.fromisoformat(results[0]["granted_until"]), timedelta(days=90))

    def test_stale_application_and_permanent_paid(self):
        row = plan_requests.create_request(self.member, 30)
        crud_users.update_user_access(self.member, plan_tier="paid")
        with self.assertRaises(AccessConflict):
            plan_requests.decide_request(row["id"], "approved", 12)
        self.assertEqual(plan_requests.my_requests(self.member)[0]["status"], "pending")
        plan_requests.decide_request(row["id"], "cancelled", self.member)
        with self.assertRaises(AccessConflict):
            plan_requests.create_request(self.member, 30)
        self.assertIsNone(crud_users.get_user_by_id(self.member)["access_expires_at"])

    def test_login_does_not_invalidate_an_open_access_form(self):
        revision = crud_users.get_user_by_id(self.member)["access_revision"]
        crud_users.record_login_success(self.member)
        result = crud_users.update_user_access(self.member, plan_tier="paid", expected_revision=revision)
        self.assertNotEqual(revision, result["access_revision"])
        self.assertTrue(result["last_login_at"].endswith("Z"))

    def test_expired_member_can_only_access_self_service_then_renew(self):
        user = crud_users.create_user("expired", hash_password("secure123"))
        crud_users.update_user_access(user.id, plan_tier="paid", access_expires_at_provided=True,
                                      access_expires_at=datetime.utcnow() - timedelta(days=12))
        def request(path, method, token=""):
            return Request({"type": "http", "method": method, "path": path,
                            "headers": [(b"authorization", f"Bearer {token}".encode())],
                            "client": ("127.0.0.1", 10), "query_string": b""})
        login = asyncio.run(server.api_auth_login(
            server.LoginRequest(username="expired", password="secure123"),
            request("/api/auth/login", "POST")))
        self.assertEqual(login["user"]["access_state"], "expired")
        for method, path, expected in [
            ("GET", "/api/plan-requests", 204), ("POST", "/api/plan-requests", 204),
            ("POST", "/api/plan-requests/1/cancel", 204), ("GET", "/api/listener-tasks", 403),
            ("GET", "/api/notification-settings", 403), ("POST", "/api/notification-settings/1/test", 403),
            ("GET", "/api/admin/plan-requests", 403), ("POST", "/api/plan-requests/1/review", 403),
        ]:
            result = asyncio.run(server.require_admin_auth(
                request(path, method, login["token"]), AsyncMock(return_value=server.Response(status_code=204))))
            self.assertEqual(result.status_code, expected, path)
        row = plan_requests.create_request(user.id, 365)
        result = plan_requests.decide_request(row["id"], "approved", 12)
        self.assertEqual(datetime.fromisoformat(result["granted_until"]) -
                         datetime.fromisoformat(result["reviewed_at"]), timedelta(days=365))
        renewed = crud_users.get_user_by_session_token(login["token"])[0]
        self.assertTrue(renewed["available"])
        self.assertIn("notifications", renewed["feature_keys"])
