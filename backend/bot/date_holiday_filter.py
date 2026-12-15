"""Recognize explicit calendar references in clone source text, not its timestamp."""

import re
from datetime import date
from unicodedata import normalize


_LINK = re.compile(r"(?i)(?:https?://|www\.|t\.me/|telegram\.me/|@)[a-z0-9_:/?&=.#%+~-]+")
_HOLIDAY = re.compile(
    r"元旦|跨年|新年|春节|新春|过年|除夕|大年(?:初[一二三四五六七八九十]|三十)|元宵|小年夜|腊八|"
    r"春節|國慶|聖誕|勞動節|情人節|中元节|寒食节|龙抬头|"
    r"清明节?|劳动节|端午节?|七夕节?|中秋节?|国庆节?|重阳节?|冬至|"
    r"情人节|妇女节|女神节|女生节|植树节|愚人节|青年节|儿童节|母亲节|父亲节|"
    r"建党节|建军节|教师节|万圣节|感恩节|平安夜|圣诞节?|复活节|光棍节|双十一|双十二|"
    r"(?<![周期一二三四五六七八九十])五一(?![一二三四五六七八九十]|广场|大?路|大道|街|店)|"
    r"十一(?:长假|黄金周|假期)|六一(?:快乐|活动|特惠)|三八(?:节|妇女节|女神节)|"
    r"双(?:11|12)(?!\d)|(?<!\d)520(?:节|快乐|活动|特惠|表白|限定)|"
    r"(?<![a-z])(?:christmas|new year(?:'s day)?|halloween|thanksgiving|valentine's day)(?![a-z])",
    re.IGNORECASE,
)
_NUMERIC = re.compile(
    r"(?<![\d._a-zA-Z/¥$])(?:(?P<year>\d{4})[ \t]*[-./][ \t]*)?"
    r"(?P<month>\d{1,2})[ \t]*[./-][ \t]*(?P<day>\d{1,2})(?!\d|[./]\d)"
)
_NUMBER = r"(?:\d{1,2}|[二三]?十[一二三四五六七八九]?|[一二三四五六七八九])"
_CHINESE = re.compile(
    rf"(?<!\d)(?:(?P<year>\d{{4}})[ \t]*年[ \t]*)?(?P<month>{_NUMBER})[ \t]*月[ \t]*"
    rf"(?P<day>{_NUMBER})(?![\d一二三四五六七八九十])(?:日|号)?"
)
_DAY = re.compile(rf"(?<![\d一二三四五六七八九十])(?P<day>{_NUMBER})[日号]")
_LUNAR = re.compile(
    r"(?:农历|農曆|阴历)?(?:正|腊|臘|冬|十一?|十二|[一二三四五六七八九]|1[012]|0?[1-9])月"
    r"(?:初[一二三四五六七八九十]|廿[一二三四五六七八九])"
    r"|(?:农历|農曆|阴历)?(?:正|腊|臘|冬)月(?:十[一二三四五六七八九]?|二十[一二三四五六七八九]?|三十)"
)
_NON_DATE_PREFIX = re.compile(
    r"(?:价格|售价|人均|单价|特价|费用|折扣|版本|[¥$￥]|[vV]|满|仅需|低至)[：: ]*$"
)
_UNIT = re.compile(
    r"\s*(?:[元块折万亿千%米斤吨克层楼室桌位人个岁分秒]|"
    r"小时|公里|公斤|平方|平米|厘米|毫升|[wWkKmMgG](?:[bB]|2)?(?![a-zA-Z])|号[楼线房店门包桌厅院馆车座])"
)
_TENS = ("", "十", "二十", "三十")
_ONES = ("", *"一二三四五六七八九")
_NUMBERS = {_TENS[n // 10] + _ONES[n % 10]: n for n in range(1, 32)}


def _number(value):
    return int(value) if value.isdecimal() else _NUMBERS.get(value, 0)


def _valid_date(match):
    parts = match.groupdict()
    # Without an explicit year, February 29 is a possible date.
    try:
        date(int(parts.get("year") or 2000), _number(parts.get("month", "1")), _number(parts["day"]))
        return True
    except ValueError:
        return False


def find_date_or_holiday(text):
    text = normalize("NFKC", text or "").replace("\u200b", "").replace("\ufe0f\u20e3", "")
    text = _LINK.sub(" ", text)
    holiday = _HOLIDAY.search(text) or _LUNAR.search(text)
    if holiday:
        return holiday.group()
    for pattern in (_CHINESE, _NUMERIC, _DAY):
        for match in pattern.finditer(text):
            if not _valid_date(match):
                continue
            before = text[max(0, match.start() - 12):match.start()]
            after = text[match.end():match.end() + 12]
            if pattern is _DAY:
                # Do not reinterpret just the day of an invalid month/day pair.
                if re.search(rf"{_NUMBER}\s*月\s*$", before):
                    continue
                if before.rstrip().endswith(("路", "街", "道", "巷", "弄", "每", "当", "次", "今", "明", "昨", "周", "期")):
                    continue
                if after.startswith(("楼", "线", "房", "店", "门", "包", "桌", "厅", "院", "馆", "车", "座", "常", "游", "均", "三餐")):
                    continue
            elif pattern is _NUMERIC or not match.group().endswith(("号", "日")):
                if _UNIT.match(after) or _NON_DATE_PREFIX.search(before):
                    continue
            return match.group()
    return ""
