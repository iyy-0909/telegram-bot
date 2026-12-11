import asyncio
import os
import unittest
from contextlib import ExitStack
from types import SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestServer

from account_inbox.service import AccountInboxService


class ParlantDraftTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.sessions = {}
        self.released = []
        self.fail = False
        app = web.Application()
        app.router.add_post("/sessions", self.create_session)
        app.router.add_post("/sessions/{sid}/events", self.post_event)
        app.router.add_get("/sessions/{sid}/events", self.get_events)
        app.router.add_get("/sessions/{sid}", self.get_session)
        app.router.add_delete("/sessions/{sid}", self.release)
        server = TestServer(app)
        await server.start_server()
        self.addAsyncCleanup(server.close)
        patches = ExitStack()
        self.addCleanup(patches.close)
        patches.enter_context(patch.dict(os.environ, INBOX_PARLANT_URL=str(server.make_url("/"))))
        def replace(name, **kwargs):
            return patches.enter_context(patch("account_inbox.service." + name, **kwargs))
        replace("get_owned_account", side_effect=lambda aid, owner: SimpleNamespace(id=aid, owner_user_id=owner))
        self.peer = replace("get_private_peer", return_value=True)
        replace("get_preferences", side_effect=lambda account: {"prompt": f"账号{account.id}专用要求"})
        replace("read_reply_history", side_effect=lambda account, peer: [
            SimpleNamespace(direction="incoming", text=f"客户{peer}周五六人，改成八人", media_type="", sent_at=None)
        ])
        self.legacy = replace("get_default_ai_provider", side_effect=AssertionError)
        self.service = AccountInboxService()

    async def create_session(self, request):
        sid = str(len(self.sessions) + 1)
        self.sessions[sid] = await request.json()
        return web.json_response({"id": sid})

    async def post_event(self, request):
        self.sessions[request.match_info["sid"]]["input"] = (await request.json())["message"]
        return web.json_response({"offset": 0})

    async def get_events(self, request):
        self.assertEqual(request.query["min_offset"], "1")
        events = [{"offset": 1, "kind": "message", "source": "ai_agent", "data": {"message": "草稿"}}]
        events.append({"offset": 2, "kind": "status", "source": "ai_agent", "trace_id": "draft-turn",
                       "data": {"status": "error" if self.fail else "ready"}})
        return web.json_response(events)

    async def get_session(self, request):
        return web.json_response({"usage": {"draft-turn": {}}})

    async def release(self, request):
        self.released.append(request.match_info["sid"])
        return web.Response(status=204)

    async def test_two_parallel_drafts_use_distinct_account_instructions_and_history(self):
        drafts = await asyncio.gather(self.service.generate_ai_reply(1, 31, 11),
                                      self.service.generate_ai_reply(2, 42, 12))
        self.assertEqual([r["draft"] for r in drafts], ["草稿", "草稿"])
        self.assertEqual({r["provider"] for r in drafts}, {"parlant"})
        for session in self.sessions.values():
            account = 1 if "客户31" in session["metadata"]["transcript"] else 2
            self.assertIn(f"账号{account}专用要求", session["metadata"]["operator_instructions"])
        self.assertCountEqual(self.released, ["1", "2"])
        self.legacy.assert_not_called()

    async def test_failure_discards_partial_reply(self):
        self.fail = True
        with self.assertRaisesRegex(ValueError, "生成失败"):
            await self.service.generate_ai_reply(1, 31, 11)
        self.assertEqual(self.released, ["1"])

    async def test_denied_peer_never_creates_a_session(self):
        self.peer.return_value = None
        with self.assertRaisesRegex(ValueError, "无权访问"):
            await self.service.generate_ai_reply(1, 31, 11)
        self.assertFalse(self.sessions)
