"""Grok writing instructions and checks shared by fixed and routed rewrites."""
from collections import Counter
import html
import re
import unicodedata

from bot.ai_rewrite_protection import protected_fragments, validate_protected_details


def grok_ratio_directive(ratio, *, label="Grok "):
    if ratio == 0:
        instruction = "仅排版。原文措辞、标点、信息顺序不变，只整理换行、空行、加粗和装饰表情，不新增栏目文字。"
    elif ratio <= 20:
        instruction = "轻微润色。保留原句和叙述顺序，仅修正生硬、重复或不通顺的表达。"
    elif ratio <= 40:
        instruction = "优化措辞和语序。可调整句子内部顺序、拆分长句、改善衔接，让文字自然顺口。"
    elif ratio <= 60:
        instruction = "明显改写。用新的句式重述可改写的正文，调整信息重心、节奏和衔接，突出原有重点。"
    elif ratio < 100:
        instruction = "深度改写。先理解原意，再以不同的句式和叙述节奏写出正文。可在同一对象内重组介绍顺序，拆分或合并句子，改变切入角度。越接近 100%，越充分重构表达。"
    else:
        instruction = "保留事实重新创作。从原文事实、语气和观点重新构思行文，用全新的开篇表达、句式和篇章结构讲清同一件事。不能增加新的事实或情节。"
    if ratio > 40:
        instruction += "有可改写的叙述时，单靠加粗、换行、表情、调换栏目或零星替词不合格。纯固定信息无需凑改动。"
    return (f"【{label}改写比例：{ratio}%】{instruction}\n"
            "比例只控制可改写文字的表达力度，不要求按字数替换。若旧模板要求仅做排版或指定其他强度，以本次比例为准。"
            "任何强度均逐字保留受保护片段、敏感原词、价格、完整地址与联系方式，保留条件、归属和事实关系。"
            "原始立场、人物、事件顺序和信息量不变。不要编造新卖点、删改信息或添加原文没有的评价。")


def required_terms(rules):
    """Optional literal locks in the existing common rules, e.g. 原词保护：甲|乙."""
    return tuple(dict.fromkeys(
        term.strip()
        for line in re.findall(r"(?m)^[ \t]*原词保护[：:]([^\r\n]+)", rules)
        for term in line.split("|") if term.strip()
    ))


def _plain(text):
    return html.unescape(re.sub(r"<[^>]+>", "", text))


def grok_fragments(text, terms):
    visible = _plain(text)
    return list(dict.fromkeys(protected_fragments(text) + [t for t in terms if t in visible]))


def validate_grok_details(source, output, terms):
    from bot.grok_rewriter import AI_HASHTAG_PATTERN

    if not output.strip() or "[[SKIP]]" in output or re.match(
        r"^(?:很抱歉|对不起|抱歉|作为(?:一个)?AI|我(?:不能|无法|不便))[^。\n]{0,35}(?:改写|处理|协助|提供|生成|帮助)", _plain(output).strip()
    ):
        raise ValueError("模型未返回可用正文")
    validate_protected_details(source, output)
    before, after = _plain(source), _plain(output)
    if Counter(AI_HASHTAG_PATTERN.findall(before)) != Counter(AI_HASHTAG_PATTERN.findall(after)):
        raise ValueError("改写改变了原文标签或出现次数")
    if terms:
        if any(before.count(term) != after.count(term) for term in terms):
            raise ValueError("原词保护清单中的内容发生变化")


def _editable_text(text, locks):
    from bot.grok_rewriter import AI_HASHTAG_PATTERN

    # Plain URL lines are already required verbatim by validate_rewrite.
    plain = re.sub(r"(?im)^.*(?:https?://|t\.me/|telegram\.me/|www\.).*$", "", _plain(text))
    plain = AI_HASHTAG_PATTERN.sub("", plain)
    for literal in sorted(set(locks), key=len, reverse=True):
        if literal:
            plain = plain.replace(literal, "")
    plain = re.sub(r"(?im)^\s*(?:地址|位置|费用|价格|联系方式|联系|电话|微信|TG|预约|评分|营业时间)[：:]?\s*$", "", plain)
    return "".join(c for c in unicodedata.normalize("NFKC", plain).casefold() if c.isalpha())


def validate_grok_depth(segments, ratio):
    """Compare editable prose only, within original IDs, before layout reordering."""
    if ratio == 0:
        return
    total = copied = 0
    for source, output, locks in segments:
        before = _editable_text(source, locks)
        after = _editable_text(output, locks)
        # Short headings and price/contact-only fragments have little room for edits.
        if len(before) < 8:
            continue
        if len(after) * 3 < len(before):
            raise ValueError("可改写正文缺失过多，请完整保留原意和信息")
        pairs = Counter(zip(before, before[1:]))
        total += len(before) - 1
        copied += sum((pairs & Counter(zip(after, after[1:]))).values())
    # Adaptive editing has no global novelty target. The omission check above still applies.
    if ratio is None or ratio <= 40 or not total:
        return
    # A conservative guard against copy-through, not a requested edit percentage.
    limit = 0.93 if ratio <= 60 else (0.62 if ratio == 100 else 0.84 - (ratio - 61) * 0.004)
    if copied >= total * limit:
        raise ValueError("正文改写不足，请保留受保护信息，重新组织句式和表达，不能只换排版或表情")
