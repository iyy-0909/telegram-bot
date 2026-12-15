import unittest
from types import SimpleNamespace as NS
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from telethon.tl.types import MessageEntityTextUrl, MessageEntityUrl

from bot import cloner, handlers
from bot.content_processor import process_content, process_content_async
from bot.entity_formatter import format_prepared_text, restore_source_links_as_html, utf16_len
from bot.link_rules import find_target_message_url, get_link_rules, normalize_link_rules, parse_tg_url
from bot.message_links import album_source_ids
from db.models import CloneSendEvent, ContentTemplate, ListenerSendEvent


SOURCE = "https://t.me/KTV8899899/3"
TARGET = "https://t.me/tianjin_ktv3/2"
DEST = "@tianjin_ktv3"


class PostLinkRulesTest(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        engine = create_engine("sqlite://")
        self.addCleanup(engine.dispose)
        for model in (CloneSendEvent, ListenerSendEvent, ContentTemplate):
            model.__table__.create(engine)
        self.sessions = sessionmaker(bind=engine)
        for name in ("bot.link_rules.SessionLocal", "db.crud_templates.SessionLocal"):
            self.enterContext(patch(name, self.sessions))
        config = {"remove_links": True, "keywords": ["电话", "tg", "telegram"]}
        for module in ("bot.content_processor", "bot.entity_formatter"):
            self.enterContext(patch(module + ".get_contact_rule_config", return_value=config))
        self.task = NS(id=58, owner_user_id=4, source_channel="@ktv8899899",
                       selected_link_template_group_id=131, remove_contact_lines=True)
        with self.sessions.begin() as db:
            db.add(ContentTemplate(id=131, owner_user_id=4, type="link", name="天津"))
        with self.sessions.begin() as db:
            db.add(ContentTemplate(id=132, owner_user_id=4, type="link", parent_id=131,
                                   content='{"source_message_link":"target_link","missing_mapping":"delete",'
                                           '"target_channel_link":"keep","external_url":"delete"}'))
        self.event()

    def event(self, model=CloneSendEvent, **changes):
        fields = dict(task_id=58, owner_user_id=4, source_message_id=3, source_message_url=SOURCE,
                      target=DEST, target_message_url=TARGET, status="success")
        with self.sessions.begin() as db:
            db.add(model(**{**fields, **changes}))

    def test_old_template_and_new_editor(self):
        self.assertEqual(get_link_rules(131), {"source_message_link": "target_link", "unmatched_action": "delete"})
        self.assertEqual(normalize_link_rules({"source_message_link": "target_link",
                                               "missing_mapping": "keep"})["unmatched_action"], "keep")
        self.assertEqual(normalize_link_rules({"unmatched_action": "bogus"})["unmatched_action"], "keep")

    def test_strict_post_parsing(self):
        for url in (SOURCE, "telegram.me/KTV8899899/3?single", "https://t.me/s/ktv8899899/3#abc",
                    "tg://resolve?domain=KTV8899899&post=3", "t.me/ktv8899899/5/3"):
            self.assertEqual(parse_tg_url(url), {"kind": "message_link", "message_id": 3,
                                                 "channel_key": "ktv8899899"})
        for url in ("https://t.me/ktv8899899", "https://t.me.evil.test/ktv8899899/3",
                    "https://else.test/t.me/KTV8899899/3", SOURCE + "/bad", "t.me/ktv8899899/0",
                    "https://[invalid", "tg://resolve?domain=ktv8899899"):
            self.assertNotEqual(parse_tg_url(url)["kind"], "message_link")
        self.assertEqual(parse_tg_url("t.me/c/12345/3?single")["channel_key"], "c/12345")
        self.assertEqual(parse_tg_url("tg://privatepost?channel=12345&post=3")["channel_key"], "c/12345")

    def test_no_wrong_mapping_between_owners_tasks_or_targets(self):
        for invalid in (dict(owner_user_id=7), dict(status="failed"), dict(task_id=8),
                        dict(source_message_url="https://t.me/other/3"), dict(target="@different")):
            self.event(**invalid, target_message_url="https://t.me/tianjin_ktv3/99")
        self.assertEqual(find_target_message_url(self.task, 3, DEST.upper()), TARGET)
        self.assertEqual(find_target_message_url(self.task, 3, "@other"), "")
        listener = NS(**vars(self.task), clone_task_id=None)
        self.assertEqual(find_target_message_url(listener, 3, DEST), "")
        listener.clone_task_id = 58
        self.assertEqual(find_target_message_url(listener, 3, DEST), TARGET)
        self.event(ListenerSendEvent, target_message_url=TARGET+"1")
        self.assertEqual(find_target_message_url(listener, 3, DEST), TARGET+"1")
        self.assertEqual(find_target_message_url(self.task, 3, DEST), TARGET)

    def test_album_only_matches_actual_member_ids(self):
        ids = album_source_ids([NS(id=12), NS(id=14), NS(id=15)])
        self.event(source_message_id=15, source_message_url="https://t.me/ktv8899899/15",
                   album_source_ids=ids, grouped_id="333")
        for mid in (12, 14, 15):
            self.assertEqual(find_target_message_url(self.task, mid, DEST), TARGET)
        for mid in (2, 13, 1):
            self.assertEqual(find_target_message_url(self.task, mid, DEST), "")

    def test_private_link_requires_actual_source_chat_id(self):
        raw = "正文 t.me/c/12345/3?single t.me/c/22345/3"
        src = NS(message=raw, chat_id=-10012345)
        result = format_prepared_text(src, raw, self.task, DEST)
        self.assertEqual(result["plain_text"].strip(), "正文 " + TARGET)
        self.assertEqual(result["entities"][0]["url"], TARGET)

    def test_ai_reordered_visible_urls_with_common_prefix(self):
        raw = f"{SOURCE}\n{SOURCE}1"
        html = f"<b>正文</b>\n{SOURCE}1\n{SOURCE}"
        result = restore_source_links_as_html(NS(message=raw), html, self.task, DEST)
        self.assertEqual(result.count(TARGET), 2)
        self.assertNotIn(SOURCE, result)
        self.assertNotIn("</a>1", result)

    def test_ai_edited_hidden_label_deleted_without_touching_other_anchors(self):
        raw = "正文 点击咨询"
        src = NS(message=raw, entities=[MessageEntityTextUrl(3, 4, "https://t.me/other_bot")])
        html = '改写正文 <a href="https://t.me/other_bot">立即预约</a> <a href="https://t.me/my_bot">点击咨询</a>'
        result = restore_source_links_as_html(src, html, self.task, DEST)
        self.assertEqual(result, '改写正文  <a href="https://t.me/my_bot">点击咨询</a>')

    async def test_only_unmatched_link_skips_network(self):
        raw = "https://example.org"
        self.task.target_channels = '["@tianjin_ktv3"]'
        with (
            patch.object(cloner, "_refresh_clone_send_state", return_value=self.task),
            patch.object(cloner, "disabled_target_keys", return_value=set()),
            patch.object(cloner, "send_prepared_by_bot") as send_clone,
            patch.object(handlers, "_refresh_listener_send_state", return_value=self.task),
            patch.object(handlers, "disabled_target_keys", return_value=set()),
            patch.object(handlers, "send_prepared_by_bot") as send_listener,
        ):
            clone = await cloner._send_clone_prepared_with_runtime_guard(
                DEST, {}, task=self.task, state={}, source_payload=NS(message=raw),
                text={"text": raw}, raw_text=raw)
            listener = await handlers._send_listener_prepared_with_runtime_guard(
                DEST, {}, task=self.task, state={}, prepared={"_source_payload": NS(message=raw)},
                result={"text": raw}, raw_text=raw)
        self.assertTrue(clone["filtered"])
        self.assertEqual(listener["skip"], "filtered")
        send_clone.assert_not_called()
        send_listener.assert_not_called()

    def test_contact_filter_defers_visible_urls_not_phones(self):
        text = f"正文：{SOURCE}?single\ntelegram.me/KTV8899899/3\n电话 13800000000\nhttps://example.org"
        cleaned = process_content(text, self.task)["text"]
        self.assertNotIn("电话", cleaned)
        self.assertIn(SOURCE, cleaned)
        out = format_prepared_text(NS(message=text), cleaned, self.task, DEST)
        self.assertEqual(out["plain_text"].strip(), f"正文：{TARGET}\n{TARGET}")
        self.assertEqual(len(out["entities"]), 2)
        self.task.selected_link_template_group_id = None
        self.assertTrue(process_content("正文 " + SOURCE, self.task)["blocked"])

    def test_visible_and_hidden_links_are_target_specific(self):
        external = "https://example.org"
        prefix = "🎉前文 "
        raw = prefix + "查看 查看 " + SOURCE + " 结尾"
        src = NS(message=raw, entities=[
            MessageEntityTextUrl(utf16_len(prefix), 2, external),
            MessageEntityTextUrl(utf16_len(prefix + "查看 "), 2, SOURCE),
            MessageEntityUrl(utf16_len(prefix + "查看 查看 "), len(SOURCE)),
        ])
        for dest, mapped in ((DEST, TARGET), ("@second", "https://t.me/second/15")):
            if dest != DEST:
                self.event(target=dest, target_message_url=mapped)
            out = format_prepared_text(src, raw, self.task, dest)
            self.assertEqual(out["plain_text"], prefix + " 查看 " + mapped + " 结尾")
            self.assertEqual([e["url"] for e in out["entities"]], [mapped, mapped])
            self.assertEqual(out["entities"][0]["offset"], utf16_len(prefix+" "))
            self.assertEqual(restore_source_links_as_html(src, raw, self.task, dest), out["html_text"])

    def test_keep_other_and_missing_links(self):
        with self.sessions.begin() as db:
            db.get(ContentTemplate, 132).content = '{"unmatched_action":"keep"}'
        raw = f"查看 {SOURCE} https://example.org"
        src = NS(message=raw, entities=[MessageEntityTextUrl(0, 2, "https://t.me/other/3")])
        out = format_prepared_text(src, raw, self.task, "@second")
        self.assertEqual(out["plain_text"], raw)
        self.assertEqual(out["entities"][0]["url"], "https://t.me/other/3")
        self.assertEqual(out["entities"][1]["url"], SOURCE)

    async def test_ai_and_template_do_not_bypass_delete(self):
        footer = '<a href="https://t.me/our_bot">咨询</a>'
        raw = "查看，咨询 " + SOURCE
        src = NS(message=raw, entities=[MessageEntityTextUrl(0, 2, SOURCE),
                                       MessageEntityTextUrl(3, 2, "https://t.me/other_bot")])
        self.task.ai_rewrite_enabled = True
        self.task.ai_prompt_mode = "fixed"
        self.task.use_random_footer = True
        with (
            patch("bot.content_processor.get_template_part", side_effect=["", "", footer]),
            patch("bot.grok_rewriter.rewrite_text", return_value=(f"改写：{raw}\n{footer}", "")),
        ):
            result = await process_content_async(raw, self.task)
        out = cloner._build_clone_target_payload({}, src, cloner.build_processed_text_payload(result),
                                                 self.task, DEST, raw_text=raw, passthrough=False)
        self.assertIn(f'<a href="{TARGET}">查看</a>', out["text"])
        self.assertNotIn(SOURCE, out["text"])
        self.assertEqual(out["text"].count("咨询"), 1)
        self.assertIn(footer, out["text"])

    async def test_same_link_in_footer_is_independent_of_body(self):
        footer = '<a href="https://example.org">查看</a>'
        raw = "正文 查看"
        src = NS(message=raw, entities=[MessageEntityTextUrl(3, 2, "https://example.org")])
        with patch("bot.content_processor.get_template_part", side_effect=["", "", footer]):
            result = await process_content_async(raw, self.task)
        out = cloner._build_clone_target_payload({}, src, cloner.build_processed_text_payload(result),
                                                 self.task, DEST, raw_text=raw, passthrough=False)
        self.assertIn(footer, out["text"])
        self.assertEqual(out["text"].count("查看"), 1)

    async def test_ai_does_not_append_links_removed_by_delete_line(self):
        raw = "正文\n旧信息 " + SOURCE
        self.task.replace_words = {"delete_lines": ["旧信息"]}
        self.task.ai_rewrite_enabled = True
        with patch("bot.grok_rewriter.rewrite_text", return_value=("<b>新正文</b>", "")):
            result = await process_content_async(raw, self.task)
        out = cloner._build_clone_target_payload({}, NS(message=raw), cloner.build_processed_text_payload(result),
                                                 self.task, DEST, raw_text=raw, passthrough=False)
        self.assertEqual(out["text"], "<b>新正文</b>")

    def test_deleted_caption_does_not_reappear_in_listener_or_remove_media(self):
        raw = "https://example.org"
        out = handlers._build_listener_target_payload(
            {"_source_payload": NS(message=raw), "files": ["picture.jpg"]}, {"text": raw},
            NS(**vars(self.task), clone_task_id=None), DEST, raw_text=raw, passthrough=False)
        self.assertEqual(out["text"], "")
        self.assertEqual(out["plain_text"], "")
        self.assertEqual(out["files"], ["picture.jpg"])
