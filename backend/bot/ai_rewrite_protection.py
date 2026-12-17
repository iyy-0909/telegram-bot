"""Local, source-based checks shared by fixed and routed Grok rewrites."""
import re
from collections import Counter
from html.parser import HTMLParser


_LINK = r"(?:https?://|tg://|t\.me/|telegram\.me/|www\.)"
_PHONE = r"(?<!\d)\+?\d(?:[ ()-]?\d){6,14}(?!\d)"
_CONTACT = re.compile(
    rf"{_LINK}[^\s<>，。；！？]+"
    r"|(?<![\w.+-])[a-z0-9._%+-]{1,64}@[a-z0-9.-]{1,180}\.[a-z]{2,24}"
    r"|@[a-z0-9_]+"
    rf"|{_PHONE}"
    r"|(?P<label>微信号?|加微|加V|电报号?|企鹅|电话|手机号?|邮箱|账号|QQ号|(?:联系|预订|预约|客服|投诉|咨询|合作)(?=[:： ]+@?[a-z0-9])"
    r"|(?<![a-z])(?:wechat|wx|vx|qq|tg|telegram|whatsapp|line)\b|(?<![a-z])v(?=[:： ]))"
    rf"\s*(?:[:：]\s*)?(?!{_LINK})(?P<account>{_PHONE}|@?[a-z0-9][a-z0-9_.+-]{{2,}}(?:@[a-z0-9.-]+)?)"
    r"|(?:联系人|负责人|姓名)\s*(?:[:：]\s*)?[\u4e00-\u9fff]{2,6}"
    r"|(?:联系|预订|预约|找)\s*(?:[:：]\s*)?(?:[\u4e00-\u9fff]{1,3}(?:经理|先生|女士|姐|哥|总)|[小阿老][\u4e00-\u9fff])",
    re.I | re.ASCII,
)
_PLACE = r"地址|地点|位置|坐标|定位|导航|区域|商圈"
_PRIVATE = r"联系人|联络人|对接人|负责人|姓名|店名|门店名称|场所名称|身份证号?|证件号|银行卡号?|卡号|暗号|口令|密码|邀请码"
_FIELD = re.compile(rf"({_PLACE}|{_PRIVATE})(?:[ \t]*[:：=][ \t]*|[ \t]+)(.+)")
_STREET = re.compile(
    r"(?:位于|坐落在|地址在|位置在|📍)\s*(.+)"
    r"|(?:在|到|去)([\w·]{1,14}(?:路|街|大道|巷)\d+号(?:[\w·-]{1,12}(?:楼|室|栋|层|座|门))?)"
    r"|^((?:[东南西北][门侧口]|正门|后门)(?:对面|旁|附近)?)$"
    r"|^([\w·]{1,20}(?:路|街|大道|巷|胡同|大厦|广场|地铁站)(?:[\w· -]{0,20}"
    r"(?:号|楼|层|座|口|门|旁|附近|对面|交叉口|中心|大厦|广场))?)$"
)
_VENUE = re.compile(
    r"^[^\w]*(?:店名|门店名称|场所名称|门店)\s*[:：】]\s*([^\s:：]+)"
    r"|^[^\w]*((?:门店|店)\s*[A-Za-z0-9甲乙丙丁]+|[A-Za-z0-9甲乙丙丁一二三四五]+店|[\w·]{1,10}(?:分店|旗舰店|总店|店(?=[:：])))"
    r"(?=$|[\s:：】]|包厢|人均|低消|价格|费用|活动|套餐|\d)"
    r"|^[^\w]*([\w·]{2,12}(?:音乐馆|音乐会所|娱乐会所|夜总会|俱乐部|KTV))[^\w]*$"
)
_TERMS = (
    r"小时场|商务场|素场|荤场|商[Kk]|商务[Kk]|夜场|夜总会|女演员|男演员|佳丽|模特|妹妹|妈咪|公关|"
    r"驻场|出勤|管家|低消|抵消|台费|小费|坐台|上台|出台|带出|"
    r"陪侍|陪酒|陪唱|陪玩|陪睡|过夜|包夜|全套|半套|大尺度|真空|上钟|下钟|加钟|点台|订台|选台"
)
_GOODS = r"包厢|包间|包房|酒水|果盘"
_TERM = re.compile(rf"(?:不允许|不提供|不支持|不含|不能|不可|禁止|可以|可|不|无|含)?(?:{_TERMS})"
                   rf"|(?:包含|含|送|赠|免)(?:{_GOODS})")
_LIMIT = re.compile(
    r"(?:不?仅限|只限|限于|不含|不包含|不包括|不包|不接|不支持|不提供|不允许|"
    r"不能|不可|禁止|不得|不退|不送|不?需要?提前|须提前|必须|至少|最多|最低消费|起订)[\w、/]{0,14}"
    r"|(?:周末|工作日|节假日|平日|平时|周[一二三四五六日天])(?=.{0,8}(?:可能|需|须|排队|预约|等位|免|仅|不))"
    r"|买[\d一二两三四五六七八九十]{1,4}[送赠][\d一二两三四五六七八九十]{1,4}"
    r"|(?:(?:酒水|果盘|房费|包厢|小费|服务费|节假日|周末)(?:消费|费用|费)?)?不?(?:另算|另收|另付|自理|除外)"
    r"|不一定|(?:不太?)?可能|看当天|视当天|暂定|以\w{1,10}为准"
)

# A generic label such as 价格 may be rephrased. The item, amount, currency,
# billing unit and qualifiers such as 起 must remain bound to each other.
_ITEM = re.compile(
    rf"((?:(?:标准|豪华|普通|商务|豪华大|特大|迷你|小|大|中|豪|VIP)(?:包厢|包间|包房|包|房)(?:低消|抵消|最低消费)?|"
    rf"{_TERMS}|{_GOODS}|啤酒|红酒|白酒|洋酒|"
    r"[A-Za-z甲乙丙丁]套餐|(?:^[\w·]{1,5})?(?:套餐|项目)[A-Za-z甲乙丙丁一二三四五六七八九十]?|"
    r"人均|总价|原价|现价|起步价|起价|活动|优惠|会员|定金|订金|押金|门票|每人|每位|每桌|每小时|每场|每次|"
    r"报名费|服务费|开瓶费|包厢费|包房费|房费|入场费|管理费|停车费|最低消费)(?:[+➕](?:管家|酒水|包厢))?)"
    r"(?:价格|售价|价|收费|为|是)?(每小时|每位|每人|每桌|每场)?[ \t:：（(]*$"
)
_TABLE_ITEM = re.compile(r"^([\w·➕+]{1,10})(?:[ \t]*[:：][ \t]*|[ \t]+)$")
_NUMBER = r"(?:\d{1,12}(?:,\d{3}){0,3}(?:\.\d+)?|[零〇一二两三四五六七八九十百千万亿壹贰叁肆伍陆柒捌玖拾佰仟]{1,12})"
_CURRENCY = r"人民币|港币|港元|美金|美元|台币|日元|欧元|泰铢|万元|元|块钱?|[￥¥$€]|RMB|CNY|USD"
_PRICE = re.compile(
    rf"(?P<sign>[＋−－+-])?(?P<prefix>(?:{_CURRENCY})[ \t]*[＋−－+-]?)?[(（]?{_NUMBER}"
    rf"(?:[ \t]*[/~～至—-][ \t]*{_NUMBER}){{0,5}}[)）]?"
    rf"(?P<unit>[ \t]*(?:{_CURRENCY}|[kK]|折))?"
    r"(?P<rate>[ \t]*(?:[/／每][ \t]*)?(?:小时|分钟|位|人|次|桌|场|晚|天|瓶|套|间|台))?"
    r"(?P<qualifier>[ \t]*(?:起步|起价|起|以上|以下|左右|封顶))?"
)


class _VisibleHTML(HTMLParser):
    def __init__(self, text):
        super().__init__()
        self.parts = []
        self.links = []
        self.feed(text)
        self.close()
        self.text = "".join(self.parts)

    def handle_data(self, data):
        self.parts.append(data)

    def handle_starttag(self, tag, attrs):
        if tag == "a":
            self.links.append(dict(attrs).get("href"))


def _details(plain):
    # Keep a separate heading and its value together when layout adds a newline.
    plain = re.sub(rf"(?m)^([^\w\n]*(?:{_PLACE}))[ \t]*[:：]?[ \t]*\r?\n[ \t]*", r"\1：", plain)
    venue = ""
    for clause in re.split(r"[\n，。；;！？|｜]+|,(?!\d)|(?<![ \t])[ \t]+(?=(?:预约|预订|联系|电话|微信|TG)\s*[:：])", plain):
        clause = clause.strip().lstrip("✅▫️•🎤💰✨ ").strip()
        if not clause:
            continue
        entries = []
        store = _VENUE.match(clause)
        if store:
            venue = store[store.lastindex]
            entries.append((*store.span(store.lastindex), "门店", venue))
        field = _FIELD.search(clause)
        if field:
            label, value = field.groups()
            if re.fullmatch(_PLACE, label):
                entries.append((*field.span(2), "地址", value))
            else:
                entries.append((*field.span(), "敏感信息", (label, value)))
        elif street := _STREET.search(clause):
            entries.append((*street.span(street.lastindex), "地址", street[street.lastindex]))
        elif re.fullmatch(r"[\w·]{2,10}(?:市|区|县|镇|村|街道)", clause):
            entries.append((0, len(clause), "地址", clause))

        for pattern, kind in ((_CONTACT, "联系方式或链接"), (_TERM, "行业用词"), (_LIMIT, "条件或限制")):
            for match in pattern.finditer(clause):
                key = match.groups() if pattern is _CONTACT and match["label"] else match[0]
                entries.append((*match.span(), kind, key))
        for price in _PRICE.finditer(clause):
            item = _ITEM.search(clause, max(0, price.start() - 24), price.start())
            # Ordinary 一起 / 一位 and the ordinal in 套餐一 are not amounts.
            if not (price["prefix"] or price["unit"] or re.search(r"\d", price[0]) or (item and len(price[0]) > 1)):
                continue
            # Compact menu rows also use arbitrary names (红酒 100元, A场 800).
            if not item and not field and price.end() == len(clause) and (
                price["unit"] or price["rate"] or re.fullmatch(r"\d{2,6}", price[0])
            ):
                item = _TABLE_ITEM.match(clause, 0, price.start())
            if item or any(price.groups()):
                start = item.start() if item else price.start()
                key = (item.groups() if item else (), price[0])
                entries.append((start, price.end(), "价格、项目或单位", key))

        # Keep all checks, but do not repeat nested fragments in the prompt.
        end = 0
        for left, right, kind, key in sorted(entries, key=lambda part: (part[0], -part[1])):
            yield (kind, venue, key), clause[left:right] if right > end else ""
            end = max(end, right)


def protected_fragments(text: str) -> list[str]:
    """Return short verbatim pieces of visible source text, retaining repeats."""
    return [value for _, value in _details(_VisibleHTML(text).text) if value]


def validate_protected_details(source: str, rewritten: str) -> None:
    """Compare both directions so additions, omissions and duplicates all fail."""
    original, candidate = _VisibleHTML(source), _VisibleHTML(rewritten)
    if original.links != candidate.links:
        raise ValueError("改写改变了原文链接地址或出现次数")
    before = Counter(key for key, _ in _details(original.text))
    after = Counter(key for key, _ in _details(candidate.text))
    for kind, _, _ in (before - after) or (after - before):
        raise ValueError(f"改写改变了原文{kind}、出现次数或所属门店")
