from datetime import datetime
import os

from sqlalchemy import or_
from auth.tenant import current_tenant_user_id
from bot.support_media import (
    SupportMediaError,
    is_uploaded_media_ref,
    validate_uploaded_media_ref,
)
from utils.redaction import is_masked_secret, redact_sensitive_text

from db.database import SessionLocal
from db.models import (
    BotAccount,
    SupportConversation,
    SupportCustomer,
    SupportCustomerTag,
    SupportMessage,
    SupportQuickReply,
    SupportSetting,
    SupportTag,
    SupportBot,
)


DEFAULT_SUPPORT_SETTINGS = {
    "support_bot_id": "",
    "support_bot_token": os.getenv("TELEGRAM_BOT_TOKEN", ""),
    "support_polling_enabled": "0",
    "support_group_chat_id": os.getenv("TELEGRAM_SUPPORT_GROUP_CHAT_ID", ""),
    "support_backend_base_url": os.getenv("ADMIN_PUBLIC_URL", "http://127.0.0.1:5173"),
    "welcome_message": "您好，欢迎咨询，请直接发送您的问题，客服会尽快回复您。",
    "off_hours_message": "您好，当前客服不在线，我们会尽快回复您。",
    "business_hours_enabled": "0",
    "business_start_hour": "9",
    "business_end_hour": "22",
}

DEFAULT_TAGS = ["新客户", "意向客户", "已成交", "无效", "黑名单"]


_TENANT_EMPTY_SUPPORT_SETTING_KEYS = {
    "support_bot_id",
    "support_bot_token",
    "support_group_chat_id",
}


def now():
    return datetime.utcnow()


def resolve_support_owner(db, *, support_bot_id=None, customer_id=None, conversation_id=None):
    if conversation_id not in (None, ""):
        owner_user_id = db.query(SupportConversation.owner_user_id).filter(
            SupportConversation.id == int(conversation_id)
        ).scalar()
        if owner_user_id is not None:
            return owner_user_id
    if customer_id not in (None, ""):
        owner_user_id = db.query(SupportCustomer.owner_user_id).filter(
            SupportCustomer.id == int(customer_id)
        ).scalar()
        if owner_user_id is not None:
            return owner_user_id
    if support_bot_id not in (None, ""):
        owner_user_id = db.query(SupportBot.owner_user_id).filter(
            SupportBot.id == int(support_bot_id)
        ).scalar()
        if owner_user_id is not None:
            return owner_user_id
    return current_tenant_user_id()


def as_bool(value):
    return str(value).strip().lower() in {"1", "true", "yes", "on"}


def business_hour(value, default):
    # The legacy settings table stores strings, SupportBot stores integers.
    return default if value is None or value == "" else int(value)


def normalize_welcome_text_type(value):
    return "html" if str(value or "").strip().lower() == "html" else "plain"


def _support_owner_id(owner_user_id=None):
    value = current_tenant_user_id() if owner_user_id is None else owner_user_id
    return int(value) if value not in (None, "", 0, "0") else None


def _owned_query(query, model, owner_user_id):
    if owner_user_id is None:
        return query.filter(model.owner_user_id.is_(None))
    return query.filter(model.owner_user_id == int(owner_user_id))


def _support_default_value(key, value, owner_user_id):
    if owner_user_id is not None and key in _TENANT_EMPTY_SUPPORT_SETTING_KEYS:
        return ""
    return value


def _validated_welcome_media_ref(value, owner_user_id):
    media_ref = str(value or "").strip()
    if not is_uploaded_media_ref(media_ref):
        return media_ref
    try:
        validate_uploaded_media_ref(media_ref, owner_user_id=owner_user_id)
    except SupportMediaError as exc:
        raise ValueError("welcome media is unavailable for the current owner") from exc
    return media_ref


def set_support_setting(key, value, remark="", owner_user_id=None):
    owner_user_id = _support_owner_id(owner_user_id)
    stored = "" if value is None else str(value)
    db = SessionLocal()
    try:
        setting = _owned_query(
            db.query(SupportSetting).filter(SupportSetting.key == key),
            SupportSetting,
            owner_user_id,
        ).first()
        if not setting:
            setting = SupportSetting(
                owner_user_id=owner_user_id,
                key=key,
                value=stored,
                remark=remark,
                updated_at=now(),
            )
            db.add(setting)
        else:
            setting.value = stored
            setting.updated_at = now()
            if remark:
                setting.remark = remark
        db.commit()
        db.refresh(setting)
        return setting
    finally:
        db.close()


def get_support_setting(key, default="", owner_user_id=None):
    owner_user_id = _support_owner_id(owner_user_id)
    db = SessionLocal()
    try:
        setting = _owned_query(
            db.query(SupportSetting).filter(SupportSetting.key == key),
            SupportSetting,
            owner_user_id,
        ).first()
        return setting.value if setting else default
    finally:
        db.close()


def ensure_support_defaults(owner_user_id=None):
    owner_user_id = _support_owner_id(owner_user_id)
    if owner_user_id is None:
        # Global polling/listing may span tenants, but it must never seed
        # ownerless data. Tenant defaults are created at registration/migration.
        return False
    db = SessionLocal()
    try:
        for key, value in DEFAULT_SUPPORT_SETTINGS.items():
            exists = _owned_query(
                db.query(SupportSetting).filter(SupportSetting.key == key),
                SupportSetting,
                owner_user_id,
            ).first()
            if not exists:
                db.add(SupportSetting(
                    owner_user_id=owner_user_id,
                    key=key,
                    value=str(_support_default_value(key, value, owner_user_id)),
                    updated_at=now(),
                ))

        for tag_name in DEFAULT_TAGS:
            exists = _owned_query(
                db.query(SupportTag).filter(SupportTag.name == tag_name),
                SupportTag,
                owner_user_id,
            ).first()
            if not exists:
                db.add(SupportTag(
                    owner_user_id=owner_user_id,
                    name=tag_name,
                    updated_at=now(),
                ))

        db.commit()
    finally:
        db.close()

    ensure_default_support_bot(owner_user_id)
    return True


def support_bot_to_dict(bot, include_secret=False, include_internal=False):
    # Some legacy rows carry both identities. Never expose a dormant token as usable.
    bot_token = "" if bot.bot_id is not None else bot.bot_token or ""
    bot_available = bool(bot_token) and not is_masked_secret(bot_token)
    bot_name = ""
    bot_username = ""
    bot_link = ""

    if bot.bot_id:
        db = SessionLocal()
        try:
            bot_account = db.query(BotAccount).filter_by(
                id=bot.bot_id, owner_user_id=bot.owner_user_id,
            ).first()
            if bot_account:
                bot_available = bool(bot_account.enabled and (bot_account.token or "").strip())
                bot_name = bot_account.name or ""
                bot_username = bot_account.username or ""
                bot_link = bot_account.bot_link or ""
        finally:
            db.close()

    result = {
        "id": bot.id,
        "name": bot.name or "",
        "bot_id": bot.bot_id,
        "bot_name": bot_name,
        "bot_available": bot_available,
        "bot_username": normalize_bot_username(bot_username, bot_link),
        "bot_link": bot_link,
        "bot_token": bot_token if include_secret else mask_secret(bot_token),
        "has_bot_token": bool(bot_token),
        "price": getattr(bot, "price", "") or "",
        "support_group_chat_id": bot.support_group_chat_id or "",
        "polling_enabled": bool(bot.polling_enabled),
        "welcome_message": bot.welcome_message or "",
        "welcome_text_type": bot.welcome_text_type or "plain",
        "welcome_media_type": bot.welcome_media_type or "text",
        "welcome_media_file_id": bot.welcome_media_file_id or "",
        "off_hours_message": bot.off_hours_message or "",
        "off_hours_is_html": bool(getattr(bot, "off_hours_is_html", False)),
        "business_hours_enabled": bool(bot.business_hours_enabled),
        "business_start_hour": business_hour(bot.business_start_hour, 9),
        "business_end_hour": business_hour(bot.business_end_hour, 22),
        "backend_base_url": bot.backend_base_url or "",
        "status": bot.status or "enabled",
        "last_error": redact_sensitive_text(bot.last_error),
        "created_at": str(bot.created_at) if bot.created_at else "",
        "updated_at": str(bot.updated_at) if bot.updated_at else "",
    }
    if include_internal:
        result["_owner_user_id"] = getattr(bot, "owner_user_id", None)
    return result


def mask_secret(value):
    text = str(value or "")

    if not text:
        return ""
    return "******"


def normalize_bot_username(username="", bot_link=""):
    text = str(username or "").strip()

    if text:
        return text if text.startswith("@") else f"@{text}"

    link = str(bot_link or "").strip()
    if "t.me/" in link:
        name = link.rsplit("t.me/", 1)[-1].split("/", 1)[0].split("?", 1)[0].strip()
        return f"@{name}" if name else ""

    return ""


def legacy_settings_to_support_bot_data(owner_user_id=None):
    owner_user_id = _support_owner_id(owner_user_id)
    settings = {
        key: get_support_setting(
            key,
            _support_default_value(key, default, owner_user_id),
            owner_user_id=owner_user_id,
        )
        for key, default in DEFAULT_SUPPORT_SETTINGS.items()
    }
    return {
        "name": "默认客服 Bot",
        "bot_id": int(settings["support_bot_id"]) if str(settings.get("support_bot_id") or "").isdigit() else None,
        "bot_token": "" if str(settings.get("support_bot_id") or "").isdigit() else settings.get("support_bot_token") or "",
        "support_group_chat_id": settings.get("support_group_chat_id") or "",
        "polling_enabled": as_bool(settings.get("support_polling_enabled")),
        "welcome_message": settings.get("welcome_message") or "",
        "welcome_text_type": "plain",
        "welcome_media_type": "text",
        "welcome_media_file_id": "",
        "off_hours_message": settings.get("off_hours_message") or "",
        "business_hours_enabled": as_bool(settings.get("business_hours_enabled")),
        "business_start_hour": business_hour(settings.get("business_start_hour"), 9),
        "business_end_hour": business_hour(settings.get("business_end_hour"), 22),
        "backend_base_url": settings.get("support_backend_base_url") or "",
        "status": "enabled",
    }


def ensure_default_support_bot(owner_user_id=None):
    owner_user_id = _support_owner_id(owner_user_id)
    if owner_user_id is None:
        return None
    db = SessionLocal()
    try:
        query = db.query(SupportBot)
        if owner_user_id is None:
            exists = query.first()
        else:
            exists = query.filter(SupportBot.owner_user_id == owner_user_id).first()
        if exists:
            return exists

        bot = SupportBot(
            owner_user_id=owner_user_id,
            **legacy_settings_to_support_bot_data(owner_user_id),
            created_at=now(),
            updated_at=now(),
        )
        db.add(bot)
        db.commit()
        db.refresh(bot)
        return bot
    finally:
        db.close()


def list_support_bots(include_disabled=True, include_secret=False, include_internal=False):
    owner_user_id = current_tenant_user_id()
    if owner_user_id is not None:
        ensure_support_defaults(owner_user_id)
    db = SessionLocal()
    try:
        query = db.query(SupportBot)
        if not include_disabled:
            query = query.filter(
                SupportBot.polling_enabled == True,
                SupportBot.status != "disabled",
            )
        return [
            support_bot_to_dict(
                bot,
                include_secret=include_secret,
                include_internal=include_internal,
            )
            for bot in query.order_by(SupportBot.id.asc()).all()
        ]
    finally:
        db.close()


def get_support_bot_config(support_bot_id, include_secret=True):
    db = SessionLocal()
    try:
        bot = db.query(SupportBot).filter(SupportBot.id == int(support_bot_id)).first()
        return (
            support_bot_to_dict(bot, include_secret=include_secret, include_internal=True)
            if bot
            else None
        )
    finally:
        db.close()


def _support_identity(db, owner, data, current=None):
    """An omitted binding preserves the mode. Explicit null selects independent mode."""
    token = str(data.get("bot_token") or "").strip()
    if is_masked_secret(token):
        token = ""
    if current is not None and "bot_id" not in data:
        if not token:
            return None
        if current.bot_id is not None:
            raise ValueError("当前复用已有 Bot，请先切换为独立 Bot 并填写新 Token")

    bot_id = data.get("bot_id")
    if bot_id is not None:
        if token:
            raise ValueError("请只选择一种客服机器人来源")
        bound = db.query(BotAccount).filter_by(id=bot_id, owner_user_id=owner).first()
        if not bound or not bound.enabled or not (bound.token or "").strip() or is_masked_secret(bound.token):
            raise ValueError("复用的 Bot 不存在或未启用，请重新选择")
        return bound.id, ""

    if not token and current is not None and current.bot_id is None:
        token = (current.bot_token or "").strip()
    if not token or is_masked_secret(token):
        raise ValueError("请填写独立客服 Bot 的 Token")
    return None, token


def create_support_bot(data):
    owner_user_id = _support_owner_id()
    db = SessionLocal()
    try:
        bot_id, bot_token = _support_identity(db, owner_user_id, data)
        bot = SupportBot(
            owner_user_id=owner_user_id,
            name=str(data.get("name") or "").strip() or "客服 Bot",
            bot_id=bot_id,
            bot_token=bot_token,
            price=str(data.get("price") or "").strip(),
            support_group_chat_id=str(data.get("support_group_chat_id") or "").strip(),
            polling_enabled=bool(data.get("polling_enabled", False)),
            welcome_message=data.get("welcome_message") or "",
            welcome_text_type=normalize_welcome_text_type(data.get("welcome_text_type")),
            welcome_media_type=data.get("welcome_media_type") or "text",
            welcome_media_file_id=_validated_welcome_media_ref(
                data.get("welcome_media_file_id"),
                owner_user_id,
            ),
            off_hours_message=data.get("off_hours_message") or "",
            off_hours_is_html=bool(data.get("off_hours_is_html")),
            business_hours_enabled=bool(data.get("business_hours_enabled", False)),
            business_start_hour=business_hour(data.get("business_start_hour"), 9),
            business_end_hour=business_hour(data.get("business_end_hour"), 22),
            backend_base_url=data.get("backend_base_url") or "",
            status=data.get("status") or "enabled",
            created_at=now(),
            updated_at=now(),
        )
        db.add(bot)
        db.commit()
        db.refresh(bot)
        return support_bot_to_dict(bot)
    finally:
        db.close()


def update_support_bot(support_bot_id, data):
    db = SessionLocal()
    try:
        bot = db.query(SupportBot).filter(SupportBot.id == int(support_bot_id)).first()
        if not bot:
            return None

        owner_user_id = getattr(bot, "owner_user_id", None) or _support_owner_id()

        identity = _support_identity(db, owner_user_id, data, bot)
        if identity is not None:
            bot.bot_id, bot.bot_token = identity

        bool_fields = {"polling_enabled", "business_hours_enabled", "off_hours_is_html"}
        int_fields = {"business_start_hour", "business_end_hour"}
        for key, value in (data or {}).items():
            if key in {"bot_id", "bot_token"} or not hasattr(bot, key) or value is None:
                continue
            if key == "last_error":
                value = redact_sensitive_text(value)
            if key == "welcome_media_file_id":
                value = _validated_welcome_media_ref(value, owner_user_id)
            if key in bool_fields:
                value = bool(value)
            elif key == "welcome_text_type":
                value = normalize_welcome_text_type(value)
            elif key in int_fields and value != "":
                value = int(value)
            elif key in int_fields:
                value = None
            setattr(bot, key, value)
        bot.updated_at = now()
        db.commit()
        db.refresh(bot)
        return support_bot_to_dict(bot)
    finally:
        db.close()


def delete_support_bot(support_bot_id):
    db = SessionLocal()
    try:
        bot = db.query(SupportBot).filter(SupportBot.id == int(support_bot_id)).first()
        if not bot:
            return False
        db.delete(bot)
        db.commit()
        return True
    finally:
        db.close()


def update_support_bot_error(support_bot_id, error):
    return update_support_bot(
        support_bot_id,
        {
            "last_error": error or "",
            "status": "error" if error else "enabled",
        },
    )


def get_support_settings():
    ensure_support_defaults()
    return {
        key: get_support_setting(key, default)
        for key, default in DEFAULT_SUPPORT_SETTINGS.items()
    }


def update_support_settings(data):
    ensure_support_defaults()
    allowed = set(DEFAULT_SUPPORT_SETTINGS.keys())
    for key, value in (data or {}).items():
        if key in allowed and value is not None:
            set_support_setting(key, value)
    return get_support_settings()


def get_customer_tags(customer_id):
    db = SessionLocal()
    try:
        rows = (
            db.query(SupportTag)
            .join(SupportCustomerTag, SupportCustomerTag.tag_id == SupportTag.id)
            .filter(SupportCustomerTag.customer_id == customer_id)
            .order_by(SupportTag.id.asc())
            .all()
        )
        return [tag_to_dict(tag) for tag in rows]
    finally:
        db.close()


def customer_to_dict(customer):
    return {
        "id": customer.id,
        "support_bot_id": getattr(customer, "support_bot_id", None),
        "telegram_user_id": customer.telegram_user_id,
        "telegram_chat_id": customer.telegram_chat_id,
        "username": customer.username or "",
        "first_name": customer.first_name or "",
        "last_name": customer.last_name or "",
        "language_code": customer.language_code or "",
        "source": customer.source or "",
        "status": customer.status or "",
        "blocked": bool(customer.blocked),
        "created_at": str(customer.created_at) if customer.created_at else "",
        "updated_at": str(customer.updated_at) if customer.updated_at else "",
        "last_message_at": str(customer.last_message_at) if customer.last_message_at else "",
        "tags": get_customer_tags(customer.id),
    }


def conversation_to_dict(conversation, customer=None):
    if customer is None:
        customer = get_customer(conversation.customer_id)
    return {
        "id": conversation.id,
        "support_bot_id": getattr(conversation, "support_bot_id", None),
        "customer_id": conversation.customer_id,
        "status": conversation.status or "",
        "assigned_admin_id": conversation.assigned_admin_id,
        "support_thread_id": getattr(conversation, "support_thread_id", None),
        "support_topic_name": getattr(conversation, "support_topic_name", "") or "",
        "support_topic_created_at": str(getattr(conversation, "support_topic_created_at", "") or ""),
        "last_message": conversation.last_message or "",
        "last_message_at": str(conversation.last_message_at) if conversation.last_message_at else "",
        "unread_count": conversation.unread_count or 0,
        "created_at": str(conversation.created_at) if conversation.created_at else "",
        "updated_at": str(conversation.updated_at) if conversation.updated_at else "",
        "customer": customer_to_dict(customer) if customer else None,
    }


def message_to_dict(message):
    return {
        "id": message.id,
        "support_bot_id": getattr(message, "support_bot_id", None),
        "conversation_id": message.conversation_id,
        "customer_id": message.customer_id,
        "sender_type": message.sender_type,
        "sender_id": message.sender_id or "",
        "message_type": message.message_type or "",
        "text": message.text or "",
        "caption": getattr(message, "caption", "") or "",
        "file_id": message.file_id or "",
        "file_unique_id": getattr(message, "file_unique_id", "") or "",
        "file_name": getattr(message, "file_name", "") or "",
        "mime_type": getattr(message, "mime_type", "") or "",
        "file_size": getattr(message, "file_size", None),
        "width": getattr(message, "width", None),
        "height": getattr(message, "height", None),
        "duration": getattr(message, "duration", None),
        "telegram_message_id": message.telegram_message_id,
        "support_group_message_id": getattr(message, "support_group_message_id", None),
        "reply_to_support_group_message_id": getattr(message, "reply_to_support_group_message_id", None),
        "send_status": getattr(message, "send_status", None) or message.status or "",
        "error_message": redact_sensitive_text(
            getattr(message, "error_message", None) or message.error
        ),
        "status": message.status or "",
        "error": redact_sensitive_text(message.error),
        "created_at": str(message.created_at) if message.created_at else "",
    }


def get_customer(customer_id):
    db = SessionLocal()
    try:
        return db.query(SupportCustomer).filter(SupportCustomer.id == customer_id).first()
    finally:
        db.close()


def get_customer_detail(customer_id):
    customer = get_customer(customer_id)
    return customer_to_dict(customer) if customer else None


def get_customer_by_telegram_user_id(telegram_user_id):
    db = SessionLocal()
    try:
        return (
            db.query(SupportCustomer)
            .filter(SupportCustomer.telegram_user_id == str(telegram_user_id))
            .first()
        )
    finally:
        db.close()


def upsert_customer(user, chat_id, source="", support_bot_id=None):
    db = SessionLocal()
    try:
        owner_user_id = resolve_support_owner(db, support_bot_id=support_bot_id)
        telegram_user_id = str(user.get("id") or "")
        customer = (
            db.query(SupportCustomer)
            .filter(SupportCustomer.telegram_user_id == telegram_user_id)
            .filter(SupportCustomer.support_bot_id == support_bot_id)
            .first()
        )
        if not customer and support_bot_id is not None:
            customer = (
                db.query(SupportCustomer)
                .filter(SupportCustomer.telegram_user_id == telegram_user_id)
                .filter(SupportCustomer.support_bot_id == None)
                .first()
            )
        created = False
        if not customer:
            customer = SupportCustomer(
                owner_user_id=owner_user_id,
                support_bot_id=support_bot_id,
                telegram_user_id=telegram_user_id,
                telegram_chat_id=str(chat_id),
                created_at=now(),
                status="active",
                blocked=False,
            )
            db.add(customer)
            created = True

        if support_bot_id:
            customer.support_bot_id = support_bot_id
        customer.telegram_chat_id = str(chat_id)
        customer.username = user.get("username") or ""
        customer.first_name = user.get("first_name") or ""
        customer.last_name = user.get("last_name") or ""
        customer.language_code = user.get("language_code") or ""
        if source:
            customer.source = source
        customer.last_message_at = now()
        customer.updated_at = now()
        db.commit()
        db.refresh(customer)
        return customer, created
    finally:
        db.close()


def get_or_create_conversation(customer_id, support_bot_id=None):
    db = SessionLocal()
    try:
        owner_user_id = resolve_support_owner(
            db,
            support_bot_id=support_bot_id,
            customer_id=customer_id,
        )
        conversation = (
            db.query(SupportConversation)
            .filter(SupportConversation.customer_id == customer_id)
            .filter(SupportConversation.status == "open")
            .filter(SupportConversation.support_bot_id == support_bot_id)
            .order_by(SupportConversation.id.desc())
            .first()
        )
        if not conversation:
            conversation = SupportConversation(
                owner_user_id=owner_user_id,
                support_bot_id=support_bot_id,
                customer_id=customer_id,
                status="open",
                created_at=now(),
                updated_at=now(),
                last_message_at=now(),
            )
            db.add(conversation)
            db.commit()
            db.refresh(conversation)
        return conversation
    finally:
        db.close()


def add_support_message(
    *,
    support_bot_id=None,
    conversation_id,
    customer_id,
    sender_type,
    sender_id="",
    message_type="text",
    text="",
    caption="",
    file_id="",
    file_unique_id="",
    file_name="",
    mime_type="",
    file_size=None,
    width=None,
    height=None,
    duration=None,
    telegram_message_id=None,
    support_group_message_id=None,
    reply_to_support_group_message_id=None,
    send_status="success",
    error_message="",
    status="sent",
    error="",
    increment_unread=False,
):
    db = SessionLocal()
    try:
        owner_user_id = resolve_support_owner(
            db,
            support_bot_id=support_bot_id,
            customer_id=customer_id,
            conversation_id=conversation_id,
        )
        message = SupportMessage(
            owner_user_id=owner_user_id,
            support_bot_id=support_bot_id,
            conversation_id=conversation_id,
            customer_id=customer_id,
            sender_type=sender_type,
            sender_id=str(sender_id or ""),
            message_type=message_type or "text",
            text=text or "",
            caption=caption or "",
            file_id=file_id or "",
            file_unique_id=file_unique_id or "",
            file_name=file_name or "",
            mime_type=mime_type or "",
            file_size=file_size,
            width=width,
            height=height,
            duration=duration,
            telegram_message_id=telegram_message_id,
            support_group_message_id=support_group_message_id,
            reply_to_support_group_message_id=reply_to_support_group_message_id,
            send_status=send_status or ("failed" if status == "failed" else "success"),
            error_message=error_message or error or "",
            status=status,
            error=error or "",
            created_at=now(),
        )
        db.add(message)

        conversation = db.query(SupportConversation).filter(
            SupportConversation.id == conversation_id
        ).first()
        if conversation:
            conversation.last_message = text or caption or file_id or f"[{message_type}]"
            conversation.last_message_at = now()
            conversation.updated_at = now()
            if conversation.status == "closed" and sender_type == "customer":
                conversation.status = "open"
            if increment_unread:
                conversation.unread_count = int(conversation.unread_count or 0) + 1

        customer = db.query(SupportCustomer).filter(SupportCustomer.id == customer_id).first()
        if customer:
            customer.last_message_at = now()
            customer.updated_at = now()

        db.commit()
        db.refresh(message)
        return message
    finally:
        db.close()


def update_support_message_group_message_id(message_id, support_group_message_id):
    db = SessionLocal()
    try:
        message = db.query(SupportMessage).filter(SupportMessage.id == message_id).first()
        if not message:
            return None
        message.support_group_message_id = support_group_message_id
        db.commit()
        db.refresh(message)
        return message_to_dict(message)
    finally:
        db.close()


def update_conversation_topic(conversation_id, support_thread_id, support_topic_name):
    db = SessionLocal()
    try:
        conversation = db.query(SupportConversation).filter(
            SupportConversation.id == int(conversation_id)
        ).first()
        if not conversation:
            return None
        conversation.support_thread_id = int(support_thread_id)
        conversation.support_topic_name = support_topic_name or ""
        conversation.support_topic_created_at = now()
        conversation.updated_at = now()
        db.commit()
        db.refresh(conversation)
        return conversation
    finally:
        db.close()


def get_conversation_by_thread_id(thread_id, support_bot_id=None):
    db = SessionLocal()
    try:
        query = db.query(SupportConversation).filter(
            SupportConversation.support_thread_id == int(thread_id)
        )
        if support_bot_id is not None:
            query = query.filter(SupportConversation.support_bot_id == int(support_bot_id))
        conversation = query.order_by(SupportConversation.id.desc()).first()
        if not conversation:
            return None
        customer = db.query(SupportCustomer).filter(
            SupportCustomer.id == conversation.customer_id
        ).first()
        return conversation_to_dict(conversation, customer)
    finally:
        db.close()


def get_message_by_support_group_message_id(group_message_id, support_bot_id=None):
    db = SessionLocal()
    try:
        query = db.query(SupportMessage).filter(
            SupportMessage.support_group_message_id == int(group_message_id)
        )
        if support_bot_id is not None:
            query = query.filter(SupportMessage.support_bot_id == int(support_bot_id))
        message = query.first()
        return message_to_dict(message) if message else None
    finally:
        db.close()


def list_customers(q="", limit=100):
    db = SessionLocal()
    try:
        query = db.query(SupportCustomer)
        q = str(q or "").strip()
        if q:
            like = f"%{q}%"
            query = query.filter(
                or_(
                    SupportCustomer.telegram_user_id.like(like),
                    SupportCustomer.username.like(like),
                    SupportCustomer.first_name.like(like),
                    SupportCustomer.last_name.like(like),
                    SupportCustomer.source.like(like),
                )
            )
        rows = (
            query.order_by(SupportCustomer.last_message_at.desc())
            .limit(max(min(int(limit or 100), 300), 1))
            .all()
        )
        return [customer_to_dict(customer) for customer in rows]
    finally:
        db.close()


def list_conversations(status=None, q="", limit=100):
    db = SessionLocal()
    try:
        query = db.query(SupportConversation, SupportCustomer).join(
            SupportCustomer,
            SupportConversation.customer_id == SupportCustomer.id,
        )

        if status and status != "all":
            mapped = {
                "unhandled": "open",
                "processing": "open",
                "closed": "closed",
                "blocked": "blocked",
            }.get(status, status)
            query = query.filter(SupportConversation.status == mapped)

        q = str(q or "").strip()
        if q:
            like = f"%{q}%"
            message_customer_ids = (
                db.query(SupportMessage.customer_id)
                .filter(SupportMessage.text.like(like))
                .subquery()
            )
            query = query.filter(
                or_(
                    SupportCustomer.telegram_user_id.like(like),
                    SupportCustomer.username.like(like),
                    SupportCustomer.first_name.like(like),
                    SupportCustomer.last_name.like(like),
                    SupportConversation.last_message.like(like),
                    SupportCustomer.id.in_(message_customer_ids),
                )
            )

        rows = (
            query.order_by(SupportConversation.last_message_at.desc())
            .limit(max(min(int(limit or 100), 200), 1))
            .all()
        )
        return [conversation_to_dict(conversation, customer) for conversation, customer in rows]
    finally:
        db.close()


def get_conversation_detail(conversation_id):
    db = SessionLocal()
    try:
        conversation = (
            db.query(SupportConversation)
            .filter(SupportConversation.id == conversation_id)
            .first()
        )
        if not conversation:
            return None

        customer = db.query(SupportCustomer).filter(
            SupportCustomer.id == conversation.customer_id
        ).first()
        messages = (
            db.query(SupportMessage)
            .filter(SupportMessage.conversation_id == conversation_id)
            .order_by(SupportMessage.id.asc())
            .all()
        )
        return {
            "conversation": conversation_to_dict(conversation, customer),
            "messages": [message_to_dict(message) for message in messages],
        }
    finally:
        db.close()


def list_messages(conversation_id=None, customer_id=None, limit=200):
    db = SessionLocal()
    try:
        query = db.query(SupportMessage)
        if conversation_id is not None:
            query = query.filter(SupportMessage.conversation_id == int(conversation_id))
        if customer_id is not None:
            query = query.filter(SupportMessage.customer_id == int(customer_id))
        rows = (
            query.order_by(SupportMessage.id.desc())
            .limit(max(min(int(limit or 200), 500), 1))
            .all()
        )
        return [message_to_dict(message) for message in reversed(rows)]
    finally:
        db.close()


def mark_conversation_read(conversation_id):
    db = SessionLocal()
    try:
        conversation = db.query(SupportConversation).filter(
            SupportConversation.id == conversation_id
        ).first()
        if conversation:
            conversation.unread_count = 0
            conversation.updated_at = now()
            db.commit()
        return conversation
    finally:
        db.close()


def update_conversation_status(conversation_id, status):
    db = SessionLocal()
    try:
        conversation = db.query(SupportConversation).filter(
            SupportConversation.id == conversation_id
        ).first()
        if not conversation:
            return None
        conversation.status = status
        conversation.updated_at = now()
        db.commit()
        db.refresh(conversation)
        return conversation
    finally:
        db.close()


def set_customer_blocked(customer_id, blocked=True):
    db = SessionLocal()
    try:
        customer = db.query(SupportCustomer).filter(SupportCustomer.id == customer_id).first()
        if not customer:
            return None
        customer.blocked = bool(blocked)
        customer.status = "blocked" if blocked else "active"
        customer.updated_at = now()
        conversations = db.query(SupportConversation).filter(
            SupportConversation.customer_id == customer.id
        ).all()
        for conversation in conversations:
            conversation.status = "blocked" if blocked else "open"
            conversation.updated_at = now()
        db.commit()
        db.refresh(customer)
        return customer
    finally:
        db.close()


def quick_reply_to_dict(reply):
    return {
        "id": reply.id,
        "title": reply.title,
        "content": reply.content or "",
        "sort": reply.sort or 0,
        "enabled": bool(reply.enabled),
        "created_at": str(reply.created_at) if reply.created_at else "",
        "updated_at": str(reply.updated_at) if reply.updated_at else "",
    }


def list_quick_replies(include_disabled=True):
    db = SessionLocal()
    try:
        query = db.query(SupportQuickReply)
        if not include_disabled:
            query = query.filter(SupportQuickReply.enabled == True)
        return [
            quick_reply_to_dict(reply)
            for reply in query.order_by(SupportQuickReply.sort.asc(), SupportQuickReply.id.desc()).all()
        ]
    finally:
        db.close()


def create_quick_reply(data):
    db = SessionLocal()
    try:
        reply = SupportQuickReply(
            title=str(data.get("title") or "").strip(),
            content=str(data.get("content") or ""),
            sort=int(data.get("sort") or 0),
            enabled=bool(data.get("enabled", True)),
            created_at=now(),
            updated_at=now(),
        )
        db.add(reply)
        db.commit()
        db.refresh(reply)
        return quick_reply_to_dict(reply)
    finally:
        db.close()


def update_quick_reply(reply_id, data):
    db = SessionLocal()
    try:
        reply = db.query(SupportQuickReply).filter(SupportQuickReply.id == reply_id).first()
        if not reply:
            return None
        for key in ["title", "content"]:
            if key in data and data[key] is not None:
                setattr(reply, key, str(data[key]))
        if "sort" in data and data["sort"] is not None:
            reply.sort = int(data["sort"] or 0)
        if "enabled" in data and data["enabled"] is not None:
            reply.enabled = bool(data["enabled"])
        reply.updated_at = now()
        db.commit()
        db.refresh(reply)
        return quick_reply_to_dict(reply)
    finally:
        db.close()


def delete_quick_reply(reply_id):
    db = SessionLocal()
    try:
        reply = db.query(SupportQuickReply).filter(SupportQuickReply.id == reply_id).first()
        if not reply:
            return False
        db.delete(reply)
        db.commit()
        return True
    finally:
        db.close()


def tag_to_dict(tag):
    return {
        "id": tag.id,
        "name": tag.name,
        "color": tag.color or "",
    }


def list_tags():
    ensure_support_defaults()
    db = SessionLocal()
    try:
        return [tag_to_dict(tag) for tag in db.query(SupportTag).order_by(SupportTag.id.asc()).all()]
    finally:
        db.close()


def create_tag(data):
    db = SessionLocal()
    try:
        tag = SupportTag(
            name=str(data.get("name") or "").strip(),
            color=str(data.get("color") or ""),
            updated_at=now(),
        )
        db.add(tag)
        db.commit()
        db.refresh(tag)
        return tag_to_dict(tag)
    finally:
        db.close()


def set_customer_tags(customer_id, tag_ids):
    db = SessionLocal()
    try:
        db.query(SupportCustomerTag).filter(
            SupportCustomerTag.customer_id == customer_id
        ).delete(synchronize_session=False)
        for tag_id in tag_ids or []:
            db.add(SupportCustomerTag(customer_id=customer_id, tag_id=int(tag_id)))
        db.commit()
        return get_customer_tags(customer_id)
    finally:
        db.close()
