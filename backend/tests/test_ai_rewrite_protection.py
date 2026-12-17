import json
import unittest

from bot.ai_rewrite_protection import protected_fragments, validate_protected_details


class ProtectedDetailsTests(unittest.TestCase):
    def reject(self, source, candidate, reason):
        with self.subTest(source=source, candidate=candidate):
            with self.assertRaisesRegex(ValueError, reason):
                validate_protected_details(source, candidate)

    def test_prompt_fragments_use_visible_source_and_keep_repeats(self):
        source = "一起唱歌，环境舒适。\n地址：<b>甲&amp;乙广场</b>\n包厢➕管家 (1290)\n@help\n@help"
        fragments = protected_fragments(source)
        self.assertEqual(json.loads(json.dumps(fragments)), ["甲&乙广场", "包厢➕管家 (1290)", "@help", "@help"])
        self.assertEqual(protected_fragments("大家一起去唱歌，路上见到一位朋友。"), [])

    def test_allows_paraphrasing_and_group_layout(self):
        for source, candidate in [
            ("本周六下午3点有读书会，报名费20元。", "📚 <b>读书会</b>\n本周六下午3点，报名费20元。"),
            ("环境舒适，活动价100元，仅限周末", "仅限周末，活动价格100元。坐着很舒服。"),
            ("门店A活动100元", "门店A活动价格100元"),
            ("包厢内隔音不错。📍 地址：星河广场", "📍星河广场\n包厢里聊天挺轻松，包厢隔音不错。"),
            ("电话：13800000000", "电话 13800000000"),
            ("云汀音乐馆", "🎤 云汀音乐馆 🎤"),
            ("地址:西湖路3号 预约: @first", "📍 西湖路3号\n预约：@first"),
            ("店名：星河\n地址：长寿路城市社交中心·THE CITY\n包厢500元",
             "店名：<b>星河</b>\n• 包厢<b>500元</b>\n📍 <b>地址</b>\n长寿路城市社交中心·THE CITY"),
            ('<a href="https://example.test/a?x=y&amp;t=xyz">欢迎咨询</a>',
             '<a href="https://example.test/a?x=y&t=xyz"><b>点击了解</b></a>'),
        ]:
            with self.subTest(candidate=candidate):
                validate_protected_details(source, candidate)

    def test_prices_stay_with_items_currency_and_units_even_without_model_facts(self):
        for source, candidate in [
            ("女演员 (500/600)小时\n抵消 (2000)\n包厢➕管家 (1290)",
             "女演员 (500/600)小时\n抵消 (1290)\n包厢➕管家 (2000)"),
            ("小包800，中包1200", "小包1200，中包800"),
            ("套餐A 399元/人，套餐B 599元/桌", "套餐A 599元/桌，套餐B 399元/人"),
            ("基础套餐100元，豪华套餐300元", "基础套餐300元，豪华套餐100元"),
            ("套餐一100元，套餐二300元", "套餐一300元，套餐二100元"),
            ("啤酒 50元，红酒 100元", "啤酒 100元，红酒 50元"),
            ("啤酒50元，红酒100元", "啤酒100元，红酒50元"),
            ("标准包厢 500元，豪华包厢 800元", "标准包厢 800元，豪华包厢 500元"),
            ("小包低消 500元，大包低消 800元", "小包低消 800元，大包低消 500元"),
            ("标准房：588/晚，豪华房：888/晚", "标准房：888/晚，豪华房：588/晚"),
            ("A场 800，B场 1200", "A场 1200，B场 800"),
            ("包厢每小时500元", "包厢500元"),
            ("人均￥1,288.50起", "人均￥1,288.50"),
            ("酒水五百元", "酒水五百美元"),
            ("报名费贰佰元", "报名费叁佰元"),
            ("每位三百块", "每位三百块起"),
            ("价格100元/小时", "价格100元/次"),
            ("+20元", "-20元"),
            ("人民币+500元", "港币+500元"),
        ]:
            self.reject(source, candidate, "价格")

    def test_separate_venues_cannot_exchange_facts(self):
        self.reject("云汀音乐馆", "云帆音乐馆", "门店")
        self.reject("【店名】甲乙音乐馆", "【店名】甲丙音乐馆", "门店")
        self.reject("门店A活动价100元，门店B活动价200元", "门店A活动价200元，门店B活动价100元", "价格")
        self.reject("门店A 100，门店B 300", "门店A 300，门店B 100", "价格")
        source = "甲店\n人均300元\n地址：长安街\n@first\n乙店\n人均500元\n地址：长寿路\n@second"
        for a, b, reason in [("300", "500", "价格"), ("长安街", "长寿路", "地址"), ("@first", "@second", "联系方式")]:
            self.reject(source, source.replace(a, "TEMP").replace(b, a).replace("TEMP", b), reason)

    def test_address_without_digits_and_sensitive_fields(self):
        for prefix in ("地址：", "地点 ", "位置：", "📍", "店铺位于", ""):
            self.reject(prefix + "静安区南京西路", prefix + "黄浦区南京东路", "地址")
        self.reject("在东湖路66号见", "在西湖路66号见", "地址")
        self.reject("地址：南京市，鼓楼区，软件大道 300 号", "地址：南京市，浦口区，天河大道 300 号", "地址")
        self.reject("地址：梅花路 A座，东门对面", "地址：梅花路 A座，西门对面", "地址")
        self.reject("暗号：青松", "暗号：翠柏", "敏感信息")
        self.reject("联系人：王经理", "联系人：李经理", "敏感信息|联系方式")
        self.reject("预订请联系小王", "预订请联系小李", "联系方式")

    def test_industry_terms_limitations_and_uncertainty(self):
        for source, candidate in [
            ("女演员，小时场", "工作人员，计时服务"), ("商务K，抵消", "商务K，低消"),
            ("不出台", "可出台"), ("不含酒水", "含酒水"), ("酒水另算", "酒水免费"),
            ("仅限周末", "不仅限周末"), ("需提前预约", "不需提前预约"),
            ("可能调整，看当天", "确定调整，看当天"), ("看当天安排", "随时安排"),
            ("节假日除外", "周末除外"), ("不可叠加", "可叠加"),
            ("酒水消费另算", "房费消费另算"), ("买一送一", "买一送三"),
            ("周末可能要等位", "平时可能要等位"),
        ]:
            self.reject(source, candidate, "行业用词|条件或限制")

    def test_changed_added_or_repeated_contacts_and_links(self):
        for source, candidate in [
            ("请找@Alpha", "请找@Alpha_new"), ("@Alpha\n@Alpha", "@Alpha"),
            ("预约：@first\n投诉：@second", "预约：@second\n投诉：@first"),
            ("电话 +86 138 1234 5678", "电话 -86 138 1234 5678"),
            ("微信：Sample_ABC", "微信：Sample_Abc"), ("VX: abc-user", "VX: abc-userX"),
            ("欢迎联系", "欢迎联系 TG: @newname"), ("详情见下方", "详情见下方 t.me/hidden"),
            ("邮箱 Book+ABC@x.test", "邮箱 Book+abc@x.test"),
            ("详情", "详情 guest@example.test"), ("详情", "详情 www.example.test/abc"),
            ("联系 @first", "联系 @first，另加 <b>@second</b>"),
            ('<a href="tg://resolve?domain=Abc">联系</a>', '<a href="tg://resolve?domain=abc">联系</a>'),
            ('<a href="https://x.test">联系</a>', '<a href="https://x.test">联系</a>' * 2),
            ("正文", '<a href="mailto:added@example.test">正文</a>'),
        ]:
            self.reject(source, candidate, "联系方式|链接")

    def test_failures_never_echo_values(self):
        with self.assertRaises(ValueError) as error:
            validate_protected_details("密码：source-private", "密码：response-private")
        self.assertNotIn("private", str(error.exception))
