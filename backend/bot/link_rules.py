import json
import re
from urllib.parse import parse_qs, urlparse

from sqlalchemy import func, or_

from bot.message_links import build_message_url
from db.database import SessionLocal
from db.models import CloneSendEvent, ListenerSendEvent
from db.crud_templates import get_enabled_template_items_by_group, get_template
from bot.logger import logger


ACTION_TARGET_LINK = "target_link"
ACTION_DOWNGRADE = "downgrade"
ACTION_KEEP = "keep"
ACTION_DELETE = "delete"
ACTION_REPLACE = "replace"

DEFAULT_LINK_RULES = {
    "source_message_link": ACTION_TARGET_LINK,
    "missing_mapping": ACTION_DOWNGRADE,
    "target_channel_link": ACTION_KEEP,
    "external_channel_link": ACTION_DOWNGRADE,
    "username_link": ACTION_DOWNGRADE,
    "bot_link": ACTION_DOWNGRADE,
    "external_url": ACTION_DOWNGRADE,
    "invite_link": ACTION_DOWNGRADE,
}

REPLACEMENT_FIELDS = {
    f"{key}_replacement"
    for key in DEFAULT_LINK_RULES
}

VALID_ACTIONS = {
    ACTION_TARGET_LINK,
    ACTION_DOWNGRADE,
    ACTION_KEEP,
    ACTION_DELETE,
    ACTION_REPLACE,
}


def normalize_action(value, fallback=ACTION_DOWNGRADE):
    value = str(value or "").strip()
    return value if value in VALID_ACTIONS else fallback


def normalize_link_rules(value, *, stored=False):
    if isinstance(value, str):
        try:
            value = json.loads(value or "{}")
        except Exception:
            value = {}

    if not isinstance(value, dict):
        value = {}

    # Upgrade stored templates without rewriting the user's database. Keep
    # compatibility for callers passing individual legacy actions directly.
    if stored or "unmatched_action" in value or "source_message_link" in value:
        fallback = value.get("unmatched_action", value.get("missing_mapping"))
        if fallback not in (ACTION_KEEP, ACTION_DELETE):
            fallback = value.get("external_channel_link")
        return {
            "source_message_link": ACTION_TARGET_LINK,
            "unmatched_action": ACTION_DELETE if fallback == ACTION_DELETE else ACTION_KEEP,
        }

    rules = dict(DEFAULT_LINK_RULES)

    for key in DEFAULT_LINK_RULES:
        if key in value:
            action = normalize_action(value.get(key), DEFAULT_LINK_RULES[key])
            rules[key] = action

    for key in REPLACEMENT_FIELDS:
        rules[key] = str(value.get(key) or "").strip()

    return rules


def get_link_rules(selected_group_id):
    if not selected_group_id:
        return None

    try:
        group = get_template(int(selected_group_id))

        if (
            not group
            or not group.enabled
            or group.type != "link"
            or group.parent_id is not None
        ):
            logger.warning(f"链接配置不可用，跳过 | group_id={selected_group_id}")
            return None

        items = [
            item
            for item in get_enabled_template_items_by_group("link", int(selected_group_id))
            if (item.content or "").strip()
        ]

        if not items and not (group.content or "").strip():
            return None
        return normalize_link_rules(items[0].content if items else group.content, stored=True)
    except Exception as e:
        logger.warning(f"读取链接配置失败，跳过 | group_id={selected_group_id} | {e}")
        return None


# Fallback for visible URLs without a Telegram entity. Explicit entity bounds
# always win, especially for embedded labels and Unicode URLs.
VISIBLE_URL = re.compile(
    r"(?<![a-z0-9_./@-])(?:https?://|tg://|www\.|t\.me/|telegram\.me/)"
    r"[^\s<>\"'，。；：！？、（）【】《》\u4e00-\u9fff]+(?<![.,;:!?)\]])",
    re.I | re.ASCII,
)


def normalize_channel_key(value):
    text = str(value or "").strip().lower().strip("/")
    text = re.sub(r"^(?:https?://)?(?:www\.)?(?:t|telegram)\.me/(?:s/)?", "", text)
    text = re.split(r"[?#]", text)[0].lstrip("@")
    if text.startswith("-100") and text[4:].isdigit():
        return f"c/{text[4:]}"
    if re.match(r"^c/[0-9]+(?:/|$)", text):
        return "/".join(text.split("/")[:2])
    return text.split("/")[0]


def parse_tg_url(url):
    text = str(url or "").strip()
    external = {"kind": "external_url"}
    if text.lower().startswith(("mailto:", "tel:", "tg://user")):
        return {"kind": "username_link"}
    try:
        parsed = urlparse(text if "://" in text else "https://" + text)
    except ValueError:
        return external
    host = parsed.netloc.lower()
    if parsed.scheme == "tg":
        args = parse_qs(parsed.query)
        if host == "resolve":
            key = args.get("domain", [""])[0].lower()
        elif host == "privatepost":
            key = "c/" + args.get("channel", [""])[0]
        else:
            return external
        post = args.get("post", [""])[0]
    elif parsed.scheme in ("http", "https") and host in ("t.me", "telegram.me", "www.t.me", "www.telegram.me"):
        parts = parsed.path.strip("/").split("/")
        if parts[0].lower() == "joinchat" or parts[0].startswith("+"):
            return {"kind": "invite_link"}
        if parts[0].lower() == "s" and len(parts) >= 3:
            parts = parts[1:]
        if parts[0].lower() == "c" and len(parts) >= 3:
            parts = ["c/" + parts[1], *parts[2:]]
        key = parts[0].lower()
        if len(parts) == 3 and parts[1].isdigit():
            parts = [key, parts[2]]
        post = parts[1] if len(parts) == 2 else ""
    else:
        return external

    if not re.fullmatch(r"(?:[a-z][a-z0-9_]*|c/[0-9]+)", key):
        return external
    if re.fullmatch(r"[1-9][0-9]{0,9}", post) and int(post) <= 2147483647:
        return {"kind": "message_link", "channel_key": key, "message_id": int(post)}
    return {"kind": "bot_link" if key.endswith("bot") else "username_link", "channel_key": key}


def get_rule_key_for_url(url, task, target, source_keys=()):
    parsed = parse_tg_url(url)
    kind = parsed.get("kind")

    if kind == "message_link":
        link_key = parsed.get("channel_key") or ""

        if link_key == normalize_channel_key(getattr(task, "source_channel", "")) or link_key in source_keys:
            return "source_message_link", parsed

        if link_key == normalize_channel_key(target):
            return "target_channel_link", parsed

        return "external_channel_link", parsed

    return kind or "external_url", parsed


def find_target_message_url(task, source_message_id, target):
    task_id = getattr(task, "id", None)
    owner_id = getattr(task, "owner_user_id", None)
    source = normalize_channel_key(getattr(task, "source_channel", ""))
    destination = normalize_channel_key(target)
    if not all((task_id, owner_id, source_message_id, source, destination)):
        return ""

    # Task IDs are table-local. Only a listener explicitly attached to a
    # clone can also use that clone's historical deliveries.
    if hasattr(task, "clone_task_id"):
        lookups = [(ListenerSendEvent, task_id)]
        if task.clone_task_id:
            lookups.append((CloneSendEvent, task.clone_task_id))
    else:
        lookups = [(CloneSendEvent, task_id)]

    with SessionLocal() as db:
        for model, lookup_id in lookups:
            events = db.query(model).filter(
                model.owner_user_id == owner_id,
                model.task_id == lookup_id,
                model.status == "success",
                func.lower(model.target).in_({str(target).lower(), destination, "@" + destination}),
                or_(
                    model.source_message_id == source_message_id,
                    model.album_source_ids.contains(f",{int(source_message_id)},"),
                ),
            ).order_by(model.id.desc())
            for event in events:
                original = parse_tg_url(event.source_message_url)
                if event.source_message_url:
                    if original.get("channel_key") != source or original.get("message_id") != event.source_message_id:
                        continue
                elif normalize_channel_key(getattr(event, "source_channel", "")) != source:
                    continue
                url = event.target_message_url or build_message_url(target, event.target_message_id)
                parsed = parse_tg_url(url)
                if parsed.get("kind") == "message_link" and parsed.get("channel_key") == destination:
                    return url
    return ""
