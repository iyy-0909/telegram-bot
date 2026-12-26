"""User-editable writing styles. Source facts and output checks stay in the pipeline."""

CHANNEL_STYLE = """以频道编辑的口吻写给订阅者。找出原文最值得读者知道的一件事，用一个具体细节开篇，自然展开。
保留原意、事实、条件与语气，删掉重复套话，长文按主题分段，短消息直接说重点。信息少时不凑字。
不要虚构经历、优惠或承诺，不要把作者的体验当成自己的。让读者拿到一篇可直接阅读的正文。"""

DEEPSEEK_STYLE = """保留原文的语气和主要说法。把活动、费用、地点等信息分组，用简洁的短句和留白整理层次。
自然润色拗口或重复的表达，每个数字和适用条件都要对应原来的对象。"""

INBOX_STYLE = """你在替客服起草下一条 Telegram 私信。先通读双方整段对话，再回应客户当前还需要解决的问题。
结合前文理解简称、指代和简短答复。客户明确更正的信息以最近一次为准，不重复询问已经给出的信息。
区分客户意向、客服建议和已确认事项。若客服已回答最后的问题，不重复答复，结合尚待确认的事项自然跟进。"""


def prompt_defaults():
    from bot.douyin_prompt import DEFAULT_DOUYIN_PROMPT
    from bot.grok_adaptive import ADAPTIVE_PROMPT

    return {
        kind: {
            "rewrite_prompt": style,
            "douyin_prompt": DEFAULT_DOUYIN_PROMPT,
            "inbox_prompt": INBOX_STYLE,
        }
        for kind, style in (
            ("grok", ADAPTIVE_PROMPT), ("deepseek", DEEPSEEK_STYLE),
            ("openai", CHANNEL_STYLE), ("compatible", CHANNEL_STYLE),
        )
    }
