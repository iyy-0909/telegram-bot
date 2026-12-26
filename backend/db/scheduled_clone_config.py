"""Content settings shared with historical clones and the scheduled post boundary."""
import json
import re
from typing import Literal, Optional

from bot.watermark_config import WatermarkSettings
from pydantic import BaseModel, ConfigDict, Field, PositiveInt

from auth.runtime_access import get_owner_runtime_access
from bot.channel_utils import channel_identifier_key
from db.ai_profiles import bind_task_provider, validate_provider
from db.models import Account, AiPromptTemplate, BotAccount, ContentTemplate
from db.scheduled_request import bot_binding


class CloneContentOptions(BaseModel):
    blocked_keywords: str = "[]"
    replace_words: str = "{}"
    footer: str = ""

    remove_contact_lines: bool = True
    filter_qr_code: bool = True
    filter_chat_screenshot: bool = False
    video_watermark: Optional[WatermarkSettings] = None
    ai_rewrite_enabled: bool = False
    ai_rewrite_provider: str = "grok"
    ai_rewrite_model: str = ""
    ai_rewrite_prompt: str = ""
    ai_prompt_template_id: Optional[int] = None
    ai_prompt_mode: Literal["fixed", "auto", "routed"] = "auto"
    ai_rewrite_max_chars: int = 800
    ai_rewrite_ratio: int = 70
    ai_rewrite_failure_mode: str = "fallback"

    use_random_head: bool = False
    use_random_body: bool = False
    use_random_footer: bool = False
    footer_leading_blank_line: bool = True
    selected_head_template_group_id: Optional[int] = None
    selected_body_template_group_id: Optional[int] = None
    selected_footer_template_group_id: Optional[int] = None
    selected_filter_template_group_id: Optional[int] = None
    selected_link_template_group_id: Optional[int] = None
    selected_contact_template_group_id: Optional[int] = None
    selected_head_template_id: Optional[int] = None
    selected_body_template_id: Optional[int] = None
    selected_footer_template_id: Optional[int] = None


class SingleClone(CloneContentOptions):
    model_config = ConfigDict(extra="forbid", strict=True)
    name: str = Field(default="", max_length=100)
    source_url: str = Field(max_length=512)
    account_id: PositiveInt
    bot_id: PositiveInt | None = None
    additional_channel_ids: list[PositiveInt] = Field(default_factory=list)
    target_delay: int = Field(default=2, ge=1)
    filter_dates_holidays: bool = False
    # An album stays intact unless the customer explicitly enables an image filter.
    filter_qr_code: bool = False


def parse_source(url):
    match = re.fullmatch(
        r"(?i)(?:https?://)?(?:t\.me|telegram\.me)/"
        r"(?:(?:s/)?([a-z][a-z0-9_]{3,31})|c/([1-9][0-9]{0,13}))/"
        r"([1-9][0-9]{0,9})/?(?:\?(?:single|t=[0-9]+|embed=1))?", url.strip(),
    )
    if not match or int(match[3]) > 2147483647:
        raise ValueError("请输入具体的频道帖子链接，如 https://t.me/example/123")
    return (f"@{match[1]}" if match[1] else int("-100" + match[2])), int(match[3])


def check_access(db, owner, now=None):
    for feature in ("scheduled_tasks", "clone_tasks"):
        access = get_owner_runtime_access(owner, feature, db=db, now=now)
        if not access.allowed:
            raise ValueError(access.message)


def get_options(db, owner):
    check_access(db, owner)

    def rows(model, keys):
        columns = [getattr(model, key) for key in keys.split()]
        return [dict(row._mapping) for row in db.query(*columns).filter(
            model.owner_user_id == owner, model.enabled.is_(True)
        ).order_by(model.id)]

    return {
        "bots": [
            {"id": bot.id, "name": bot.name, "username": bot.username, "binding": bot_binding(bot)}
            for bot in db.query(BotAccount).filter_by(owner_user_id=owner, enabled=True).order_by(BotAccount.id)
            if (bot.token or "").strip()
        ],
        "accounts": rows(Account, "id name is_default"),
        "templates": rows(ContentTemplate, "id parent_id name type content enabled"),
        "prompts": rows(AiPromptTemplate, "id name content_type enabled is_default updated_at"),
    }


def uses_fixed_prompt(config):
    return config.get("ai_rewrite_enabled") and config.get("ai_prompt_mode", "fixed") == "fixed"


def validate_resources(db, owner, config, now=None, *, new_prompt=False):
    check_access(db, owner, now)
    if not db.query(Account.id).filter_by(
        id=config["account_id"], owner_user_id=owner, enabled=True,
    ).first():
        raise ValueError("请选择当前用户已启用的采集账号")
    bot = None
    if config.get("bot_id"):
        bot = db.query(BotAccount).filter_by(id=config["bot_id"], owner_user_id=owner, enabled=True).first()
        if not bot or not (bot.token or "").strip():
            raise ValueError("指定的分发 Bot 不可用，请重新选择")
    if config.get("ai_rewrite_enabled"):
        validate_provider(db, owner, config.get("ai_rewrite_provider", "grok"))
    prompt_id = config["ai_prompt_template_id"]
    if prompt_id is not None and (new_prompt or uses_fixed_prompt(config)) and not db.query(AiPromptTemplate.id).filter_by(
        id=prompt_id, owner_user_id=owner, enabled=True,
    ).first():
        raise ValueError("改写提示词不可用，请重新选择")
    for kind in ("head", "body", "footer", "filter", "link", "contact"):
        group = config[f"selected_{kind}_template_group_id"]
        item = config.get(f"selected_{kind}_template_id")
        templates = db.query(ContentTemplate).filter_by(owner_user_id=owner, type=kind, enabled=True)
        if group is not None and not templates.filter_by(id=group, parent_id=None).first():
            raise ValueError("模板组不可用，请重新选择")
        if item is not None and (not group or not templates.filter_by(id=item, parent_id=group).first()):
            raise ValueError("模板不可用，请重新选择")
    return bot


def build_config(db, owner, config, targets, now=None, *, previous=None):
    previous = previous or {}
    config = dict(config)
    config.setdefault("ai_rewrite_provider", previous.get("ai_rewrite_provider", ""))
    bind_task_provider(db, owner, config, creating=not previous, locked=True)
    source, _ = parse_source(config["source_url"])
    keys = [channel_identifier_key(target) for target in targets]
    if len(keys) != len(set(keys)):
        raise ValueError("请勿重复选择目标频道")
    if channel_identifier_key(source) in keys:
        raise ValueError("源频道不能同时作为目标频道")
    if (len(targets) - 1) * config["target_delay"] >= 540:
        raise ValueError("目标间隔合计须小于 9 分钟，请缩短间隔或拆分任务")
    try:
        keywords = json.loads(config["blocked_keywords"])
        rules = json.loads(config["replace_words"])
        if not isinstance(keywords, list) or not all(isinstance(k, str) for k in keywords) or not isinstance(rules, dict):
            raise ValueError
    except ValueError:
        raise ValueError("请检查屏蔽词和替换规则格式") from None
    if config["ai_rewrite_failure_mode"] not in ("fallback", "skip"):
        raise ValueError("请选择可用的改写模型和失败处理方式")
    if not 100 <= config["ai_rewrite_max_chars"] <= 4000 or not 0 <= config["ai_rewrite_ratio"] <= 100:
        raise ValueError("请检查 AI 最大字数和改写比例")
    new_prompt = config["ai_prompt_template_id"] != previous.get("ai_prompt_template_id")
    validate_resources(db, owner, config, now, new_prompt=new_prompt)
    if not uses_fixed_prompt(config):
        config["ai_prompt_template_id"] = None
    return {"settings": config, "targets": targets}
