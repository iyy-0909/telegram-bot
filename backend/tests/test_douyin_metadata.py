"""Offline tests for the metadata and pasted share text belonging to one video."""
import json
import unittest
from unittest.mock import AsyncMock, patch

from yarl import URL

from bot import douyin_video as dy


SHORT = "https://v.douyin.com/demo123/"
PAGE = URL("https://www.iesdouyin.com/share/video/1234567890123/")
MEDIA = "https://cdn.douyinvod.com/video.mp4"
MP4 = b"1234ftypfixture"


def page_data(**fields):
    item = {"aweme_id": 1234567890123, "video": {"play_addr": {"url_list": [MEDIA]}}, **fields}
    other = {"aweme_id": "1234567890124", "title": "推荐标题", "desc": "无关正文",
             "video": {"play_addr": {"url_list": ["https://cdn.douyinvod.com/other.mp4"]}}}
    data = {"loaderData": {"layout": None,
                           "page": {"videoInfoRes": {"item_list": [None, other, item]}}}}
    return "<script>window._ROUTER_DATA = " + json.dumps(data) + "</script>"


class MetadataTests(unittest.IsolatedAsyncioTestCase):
    async def test_download_request_count_and_legacy_bytes(self):
        page = page_data(title="周六预订", desc="海棠店晚场，订了 9 间。#本地观察")
        for function, expected in [
            (dy.fetch_video_with_metadata, (MP4, "周六预订", "海棠店晚场，订了 9 间。#本地观察")),
            (dy.fetch_video, MP4),
        ]:
            with patch.object(dy, "_read", new=AsyncMock(side_effect=[
                (page.encode(), PAGE), (MP4, URL(MEDIA)),
            ])) as read:
                self.assertEqual(await function(SHORT), expected)
                self.assertEqual([(args[1], kw["media"]) for args, kw in read.await_args_list],
                                 [(SHORT, False), (MEDIA, True)])

    def test_metadata_stays_with_matching_video(self):
        page = page_data(title=None, preview_title="  订房有变化  ", desc={"text": "无效"},
                         caption="店长说\n下周六目前只订了 3 间。", share_info=True)
        self.assertEqual(dy._playback_details(page, PAGE),
                         (MEDIA, "订房有变化", "店长说\n下周六目前只订了 3 间。"))
        self.assertEqual(dy.playback_url(page, PAGE), MEDIA)
        with self.assertRaises(dy.VideoUnavailable):
            dy.playback_url(page, PAGE.with_path("/share/video/1234567890125/"))
        self.assertEqual(dy._playback_details(page_data(), PAGE), (MEDIA, "", ""))

    def test_fallback_limits_and_malformed_fields(self):
        page = page_data(title=" ", desc="https://example.org/", share_info={
            "share_title": "看看【老陈的作品】晚场预订", "share_desc": "原配文 #预订"})
        self.assertEqual(dy._playback_details(page, PAGE), (MEDIA, "晚场预订", "原配文 #预订"))
        page = page_data(title="长" * 1030, desc="文" * 8001)
        self.assertEqual(dy._playback_details(page, PAGE), (MEDIA, "长" * 1024, "文" * 8000))
        page = page_data(title=[1], desc={"html": "无效"}, share_info="无效")
        self.assertEqual(dy._playback_details(page, PAGE), (MEDIA, "", ""))


class ShareTextTests(unittest.TestCase):
    def test_copy_codes_topic_numbers_and_dates(self):
        expected = "海棠店 12/26 晚场，9.9 元 #本地观察"
        for text in (
            f"3.78 复制打开抖音，看看【阿海的作品】{expected} {SHORT} 12/01 k@W.mj YkL:/",
            f"3.78 xSQ:/ u@S.qv 09/06 复制打开抖音，看看【阿海的作品】{expected} {SHORT}",
            f"{expected} {SHORT}?tracking=1 复制此链接，打开抖音，直接观看视频！",
        ):
            self.assertEqual(dy.clean_share_text(text), expected)
        self.assertEqual(dy.clean_share_text("9.99 元的早餐 12/26 开售"), "9.99 元的早餐 12/26 开售")

    def test_keep_text_after_url_and_ignore_bare_links(self):
        self.assertEqual(dy.clean_share_text(SHORT + "?track=1"), "")
        self.assertEqual(dy.clean_share_text("标题 " + SHORT + "\n仅统计晚场"), "标题\n仅统计晚场")
        self.assertEqual(dy.clean_share_text(SHORT + " 12/26 才开放预订"), "12/26 才开放预订")
        self.assertEqual(dy.clean_share_text(SHORT + "，限晚场"), "限晚场")
        self.assertEqual(dy.clean_post_text("例子\nhttps://example.org/a\n后续经过"), "例子\n后续经过")

    def test_keep_real_numbers_and_line_breaks_while_removing_platform_instructions(self):
        self.assertEqual(dy.clean_share_text(f"标题，{SHORT}，正文\r仅统计晚场"), "标题，正文\n仅统计晚场")
        self.assertEqual(dy.clean_share_text(f"{SHORT} 复制此链接，打开抖音搜索，直接观看视频！"), "")
        self.assertEqual(dy.clean_share_text("9.99 复制版玩具"), "9.99 复制版玩具")
        self.assertEqual(dy.clean_share_text("12.88 复制此链接，打开抖音"), "12.88")
        self.assertEqual(dy.clean_post_text("我今天打开抖音搜索上海美食"), "我今天打开抖音搜索上海美食")
