"""Remove source contacts before fact locking and before adding destination templates."""
import re
from html import unescape

CLEANUP_RULE = """【任务已选择删除旧联系方式，优先于其他联系方式保留要求】
逐段检查正文和上下文，识别并删除残留的旧联系方式，包括变体、谐音、分隔书写的电话、微信、QQ、邮箱、电报账号、客服链接、二维码引导。删掉只为引流的句子，不能留下“请联系”“加下面的”“点头像”等空指代。不要恢复、替换或编造联系方式。
通读删除位置前后两句。若主宾缺失、指代落空或逻辑断裂，用原文已有事实补写一句自然的过渡，必要时合并相邻句子。比如“周末场次有限，想订请联系。人数要提前确认。”可写成“周末场次有限，人数要提前确认。”原本通顺就不硬加内容。不要说明清理过程。保留价格、地址、时间、预约条件、非联系链接和标签。"""

# Restrict identifiers to ASCII so a Chinese phrase after a handle survives.
_PHONE = r"(?<!\d)(?:\+?86[- ]?)?1[3-9]\d[- ]?\d{4}[- ]?\d{4}(?!\d)"
_EMAIL = r"(?<![a-z0-9._%+-])[a-z0-9._%+-]{1,64}@[a-z0-9.-]+\.[a-z]{2,}"
_HANDLE = r"@[a-z0-9_]+"
# A Telegram post permalink is a reference, not an account link.
_LINK = (r"(?:https?://)?(?:(?:t|telegram)\.me/(?:joinchat/)?[+a-z0-9_-]+/?(?![a-z0-9_/-]|\d)"
         r"|wa\.me/\+?\d+|weixin\.qq\.com/[a-z0-9_/-]+|t\.qq\.com/[a-z0-9_-]+)"
         r"(?:\?[a-z0-9%_=&+.-]+)?|(?:tg://(?:resolve|user)\?|mailto:|tel:)[a-z0-9%_=&+@.-]+")
_LABEL = (r"(?:[微薇威v][ ·.❤️-]*[信芯鑫x]|微信号?|微号|(?<![a-z])(?:vx|wx|we ?chat|qq|tg|telegram|whatsapp|line|v)(?![a-z])"
          r"|纸飞机|电报|客服|联系方式|联系(?=[:： ])|电话|手机|热线|邮箱|☎|📞|✈|🛰)号?")
_PREFIX = r"(?:(?:有意者?|想订|详情)?(?:请|可|直接)?(?:添加|联系|私聊|私信|咨询|加我|加|预约(?=[：:]))[ ：:\t]{0,8})?"
_SEP = r"[ \t:：=➕+👉☎️-]*"
_TOKEN = re.compile(
    _PREFIX + "(?:" + _LABEL + _SEP + ")?(?:" + "|".join((_LINK, _EMAIL, _HANDLE, _PHONE)) + ")"
    + "|" + _PREFIX + _LABEL + _SEP + r"(?:[a-z][a-z0-9_-]{3,}|\d[\d -]{4,}\d)(?![a-z0-9]|元|块|人|号|点)",
    re.I,
)
_ORPHAN = re.compile(r"(?<![一-龥])(?:如需预约|有意者?|想预约|详情|想订|感兴趣的朋友)?(?:可以|请|可|直接)?"
                     r"(?:加我|私信我?|私聊我?|联系(?:我|客服)?|扫码咨询|点击头像|戳头像)"
                     r"(?:咨询|预约|了解详情)?[ ：:👇👉]*([，,。！!？?]|$)")
# These describe a medium in a sentence, not a contact field. Only mask them
# when evaluating the built-in keyword list, never in the actual source text.
_MENTION = re.compile(
    r"(?:微信|手机|电话|telegram|tg|纸飞机)(?=上|里|中|支付|聊天|消息|屏幕|铃声)"
    r"|(?:加个|加了|交换|互加|打个|接了|接个)(?:微信|电话)(?=[，。！？、,])"
    r"|微(?=笑|风|醺|妙|小|调)|稍微|保持联系|失去联系",
    re.I,
)


def mask_narrative_mentions(line):
    return _MENTION.sub(" ", line)


_TAG = re.compile(r"<[^>]+>")
_INVISIBLE = re.compile("[\u200b-\u200f\u2060\ufeff]")
_FULLWIDTH = str.maketrans({i:i-0xfee0 for i in range(0xff01, 0xff5f)})


def _normalized(value):
    return _INVISIBLE.sub("", value).translate(_FULLWIDTH)


def is_contact_link(url):
    return bool(_TOKEN.search(_normalized(unescape(url or ""))))


def enabled(task):
    if not getattr(task, "remove_contact_lines", False) or not getattr(task, "ai_rewrite_enabled", False):
        return False
    from bot.grok_rewriter import resolve_rewrite_provider
    return resolve_rewrite_provider(task) != "deepseek"


def clean_source(text):
    lines = []
    for line in text.split("\n"):
        normalized = _normalized(line)
        # Keep the original typography of surviving content.
        plain = _INVISIBLE.sub("", line)
        spans = list(_TOKEN.finditer(normalized))
        for match in reversed(spans):
            plain = plain[:match.start()] + plain[match.end():]
        cleaned = _ORPHAN.sub(r"\1", plain)
        if spans or cleaned != plain:
            cleaned = re.sub(r"[，,、；;：: ]+([，,。！!？?])", r"\1", cleaned)
            cleaned = cleaned.strip(" \t，,、；;：:|👉👇")
            if not re.search(r"\w", cleaned) or re.fullmatch(
                r"[^\w]*(?:预订|预约|咨询|客服|联系|详情|报名|订房|加我|频道|双向|同)[^\w]*", cleaned
            ):
                continue
            line = cleaned
        lines.append(line)
    return "\n".join(lines).strip()


def validate_clean_output(output):
    raw = unescape(output)
    visible = _TAG.sub("", raw)
    if (is_contact_link(raw) or is_contact_link(visible)
            or any(_ORPHAN.search(line) for line in visible.splitlines())):
        raise ValueError("正文仍含旧联系方式或悬空的联系引导，请删除并根据上下文补写通顺的句子")
