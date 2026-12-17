"""Telegram operations use fake clients only, never a live account."""
import unittest
from types import SimpleNamespace

from telethon import functions, types, utils
from telethon.errors import InviteRequestSentError, UserNotParticipantError

from bot.telegram_actions import ActionError, prepare


def channel(ident=111, name="ExampleName", **kwargs):
    fields = dict(title="Demo", username=name, broadcast=True, creator=True,
                  access_hash=12345678999, photo=types.ChatPhotoEmpty(), date=None)
    return types.Channel(ident, **{**fields, **kwargs})


class Client:
    def __init__(self):
        self.me = types.User(11, username="ExampleOwner", is_self=True, phone="not_public")
        self.user = types.User(22, username="TargetUser", access_hash=99999999999)
        self.member = types.ChannelParticipant(self.user.id, date=None)
        self.channel = channel()
        self.chats = [self.channel]
        self.about = "previous biography"
        self.writes = []
        self.needs_approval = False

    async def get_entity(self, ref):
        return self.user if ref == "@TargetUser" else self.channel

    async def iter_dialogs(self, limit=None):
        for entity in [self.user, *self.chats]:
            yield SimpleNamespace(entity=entity, message="private dialog message")

    async def __call__(self, request):
        if isinstance(request, functions.contacts.SearchRequest):
            return SimpleNamespace(chats=self.chats, users=[self.user])
        if isinstance(request, functions.users.GetFullUserRequest):
            return SimpleNamespace(full_user=SimpleNamespace(id=self.me.id, about=self.about))
        if isinstance(request, functions.channels.GetFullChannelRequest):
            return SimpleNamespace(full_chat=SimpleNamespace(id=self.channel.id, about=self.about))
        if isinstance(request, functions.channels.GetParticipantRequest):
            if self.member is None:
                raise UserNotParticipantError(request=request)
            return SimpleNamespace(participant=self.member)
        self.writes.append(request)
        if isinstance(request, functions.channels.JoinChannelRequest):
            if self.needs_approval:
                raise InviteRequestSentError(request=request)
            self.channel.left = False
        if isinstance(request, functions.account.UpdateProfileRequest):
            return self.me
        return SimpleNamespace(chats=self.chats)


class ActionTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.client = Client()

    async def plan(self, action, **params):
        return await prepare(self.client, self.client.me, action, params)

    async def rejected(self, action, **params):
        with self.assertRaises(ActionError):
            await self.plan(action, **params)
        self.assertEqual([], self.client.writes)

    async def test_search_and_dialogs_have_distinct_visibility(self):
        private = channel(112, name=None, title="Test 12345678901")
        group = channel(113, "GroupExample", creator=False, broadcast=False, megagroup=True)
        left = channel(114, "PublicExample", creator=False, left=True)
        self.client.chats.extend([private, group, left])
        account, _ = await self.plan("status")
        search, commit = await self.plan("search", query="Demo")
        self.assertIsNone(commit)
        self.assertEqual(["@ExampleName", "@GroupExample", "@PublicExample"],
                         [r["username"] for r in search["items"]])
        dialogs, commit = await self.plan("dialogs")
        self.assertIsNone(commit)
        self.assertEqual(["@ExampleName", ""], [r["username"] for r in dialogs["items"]])
        output = str((account, search, dialogs))
        for hidden in ("private dialog message", "not_public", "TargetUser", "12345678901", "access_hash"):
            self.assertNotIn(hidden, output)
        self.assertEqual([], self.client.writes)

    async def test_input_is_not_an_arbitrary_rpc(self):
        await self.rejected("search", query="ignored", limit=True)
        await self.rejected("dialogs", limit=101)
        await self.rejected("status", phone="hidden")
        await self.rejected("raw", method="deleteChannel")
        await self.rejected("create_channel", title="foo", megagroup=True)
        await self.rejected("create_channel", title="   ")
        await self.rejected("create_channel", title="invalid\x00")
        await self.rejected("create_channel", title="valid", about="password=secret")
        await self.rejected("edit_profile", first_name="", phone="other")
        await self.rejected("join", channel="https://t.me/+invite")
        await self.rejected("join", channel=["@ExampleName"])
        await self.rejected("inspect", channel="@TargetUser")
        await self.rejected("inspect", channel="@UnexpectedUser")
        await self.rejected("inspect", channel="-1000000000888")

    async def test_channel_creation_is_a_private_broadcast(self):
        review, commit = await self.plan("create_channel", title="新频道", about="简介")
        self.assertFalse(self.client.writes)
        self.assertEqual("private", review["visibility"])
        self.client.chats = [channel(313, name=None, title="新频道")]
        result = await commit()
        self.assertEqual("created", result["status"])
        self.assertEqual(str(utils.get_peer_id(self.client.chats[0])), result["channel"]["chat_id"])
        request, = self.client.writes
        self.assertIsInstance(request, functions.channels.CreateChannelRequest)
        self.assertTrue(request.broadcast)
        self.assertFalse(request.megagroup)
        self.assertEqual("简介", request.about)

    async def test_uncertain_creation_is_not_retried(self):
        _, commit = await self.plan("create_channel", title="test")
        self.client.chats = []
        with self.assertRaisesRegex(ActionError, "勿重复"):
            await commit()
        self.assertEqual(1, len(self.client.writes))

    async def test_join_pending_is_not_joined(self):
        await self.rejected("join", channel="@ExampleName")
        self.client.channel = channel(creator=False, left=True, join_request=True)
        self.client.chats = [self.client.channel]
        self.client.needs_approval = True
        review, commit = await self.plan("join", channel="@ExampleName")
        self.assertTrue(review["requires_approval"])
        self.assertFalse(self.client.writes)
        self.assertEqual("requested", (await commit())["status"])
        self.assertEqual(1, len(self.client.writes))

    async def test_join_then_inspect_by_marked_id(self):
        self.client.channel.left = True
        self.client.channel.creator = False
        review, commit = await self.plan("join", channel="@ExampleName")
        self.assertFalse(review["channel"]["joined"])
        self.assertEqual("joined", (await commit())["status"])
        current, commit = await self.plan("inspect", channel=review["channel"]["chat_id"])
        self.assertTrue(current["channel"]["joined"])
        self.assertIsNone(commit)
        self.assertEqual(1, len(self.client.writes))

    async def test_single_field_changes_only(self):
        await self.rejected("edit_channel", channel="@ExampleName", title="abc", about="def")
        await self.rejected("edit_channel", channel="@ExampleName", username="@no")
        for options, cls in [
            ({"title": "New"}, functions.channels.EditTitleRequest),
            ({"about": ""}, functions.messages.EditChatAboutRequest),
            ({"username": "@PublicName"}, functions.channels.UpdateUsernameRequest),
        ]:
            review, commit = await self.plan("edit_channel", channel="@ExampleName", **options)
            self.assertNotIn(self.client.about, str(review))
            self.assertEqual(next(iter(options)), review["field"])
            self.assertFalse(self.client.writes)
            await commit()
            self.assertIsInstance(self.client.writes.pop(), cls)

    async def test_permission_and_identity_changes_invalidate_review(self):
        first, _ = await self.plan("edit_channel", channel="@ExampleName", title="New title")
        self.client.channel = channel(555)
        changed, _ = await self.plan("edit_channel", channel="@ExampleName", title="New title")
        self.assertNotEqual(first, changed)
        self.client.channel.creator = False
        await self.rejected("edit_channel", channel="@ExampleName", title="New title")
        self.client.channel.admin_rights = types.ChatAdminRights(change_info=True)
        await self.rejected("edit_channel", channel="@ExampleName", username="@PublicName")
        changed, _ = await self.plan("edit_channel", channel="@ExampleName", title="New title")
        self.assertFalse(changed["channel"]["creator"])

    async def test_profile_binds_previous_values_and_sets_only_requested_fields(self):
        review, _ = await self.plan("edit_profile", first_name="New", about="简介")
        self.assertNotIn(self.client.about, str(review))
        self.client.about = "changed"
        updated, commit = await self.plan("edit_profile", first_name="New", about="简介")
        self.assertNotEqual(review, updated)
        self.assertFalse(self.client.writes)
        self.assertEqual("updated", (await commit())["status"])
        request, = self.client.writes
        self.assertIsInstance(request, functions.account.UpdateProfileRequest)
        self.assertIsNone(request.last_name)

    async def test_admin_disallows_unverified_and_extended_rights(self):
        target = dict(channel="@ExampleName", user="@TargetUser")
        for rights in (None, [], ["add_admins"], ["post_messages"] * 2, [{"delete_messages": True}]):
            await self.rejected("set_admin", **target, rights=rights)
        target["rights"] = ["post_messages"]
        self.client.member = None
        await self.rejected("set_admin", **target)
        self.client.member = types.ChannelParticipant(333, None)
        await self.rejected("set_admin", **target)
        self.client.member = types.ChannelParticipant(22, None)
        self.client.channel.creator = False
        await self.rejected("set_admin", **target)
        self.client.channel.creator = True
        self.client.user.deleted = True
        await self.rejected("set_admin", **target)

    async def test_admin_exact_rights_and_explicit_revoke(self):
        target = dict(channel="@ExampleName", user="@TargetUser")
        summary, commit = await self.plan("set_admin", **target, rights=["post_messages"])
        self.assertFalse(self.client.writes)
        self.assertEqual("22", summary["member_id"])
        await commit()
        request, = self.client.writes
        self.assertIsInstance(request, functions.channels.EditAdminRequest)
        self.assertTrue(request.admin_rights.post_messages)
        self.assertFalse(request.admin_rights.add_admins)
        self.client.member = types.ChannelParticipantAdmin(22, 11, None, request.admin_rights)
        revoke, commit = await self.plan("set_admin", **target, rights=[])
        self.assertEqual(["post_messages"], revoke["previous_rights"])
        self.assertEqual("revoke", revoke["change"])
        await commit()
        self.assertFalse(any(vars(self.client.writes[-1].admin_rights).values()))
