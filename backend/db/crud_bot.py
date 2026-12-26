from auth.tenant import current_tenant_user_id
from db.database import SessionLocal
from db.models import BotAccount, MyChannel, SupportBot, TargetBotBinding
from bot.channel_utils import channel_identifier_key
from sqlalchemy import func
from utils.redaction import is_masked_secret, redact_sensitive_text


def normalize_target_channel(target_channel: str) -> str:
    """
    Normalize target channel keys used for Bot binding lookup.

    Supported:
    @channel
    https://t.me/channel
    http://t.me/channel
    t.me/channel
    -100xxxxxxxxxx
    """
    value = (target_channel or "").strip()

    if not value:
        return ""

    for prefix in [
        "https://t.me/",
        "http://t.me/",
        "t.me/",
    ]:
        if value.startswith(prefix):
            name = value.replace(prefix, "", 1).strip("/")
            name = name.split("?", 1)[0].split("#", 1)[0].strip("/")

            if "/" in name:
                name = name.split("/", 1)[0]

            if not name:
                return ""

            if name.startswith("+") or name in ["c", "joinchat"]:
                return value

            return f"@{name.lower()}"

    if value.startswith("@"):
        return f"@{value[1:].strip().lower()}"

    return value


def build_target_lookup_keys(target_channel: str):
    raw_target = str(target_channel or "").strip()
    normalized_target = normalize_target_channel(raw_target)

    keys = {
        raw_target.lower(),
        raw_target.rstrip("/").lower(),
        normalized_target.lower(),
    }

    if normalized_target.startswith("@"):
        username = normalized_target[1:]

        keys.update(
            {
                f"https://t.me/{username}",
                f"http://t.me/{username}",
                f"t.me/{username}",
                f"https://t.me/{username}/",
                f"http://t.me/{username}/",
                f"t.me/{username}/",
            }
        )

    return [
        key
        for key in keys
        if key
    ]


# =========================
# Bot 账号管理
# =========================

def get_all_bots():
    db = SessionLocal()

    try:
        return db.query(BotAccount).all()
    finally:
        db.close()


def get_enabled_bots():
    db = SessionLocal()

    try:
        return (
            db.query(BotAccount)
            .filter(BotAccount.enabled == True)
            .all()
        )
    finally:
        db.close()


def get_bot(bot_id: int):
    db = SessionLocal()

    try:
        return (
            db.query(BotAccount)
            .filter(BotAccount.id == bot_id)
            .first()
        )
    finally:
        db.close()


def create_bot(data: dict):
    db = SessionLocal()

    try:
        bot = BotAccount(
            name=data.get("name", ""),
            token=(data.get("token", "") or "").strip(),
            username=(data.get("username", "") or "").strip(),
            bot_link=(data.get("bot_link", "") or "").strip(),
            enabled=data.get("enabled", True),
            remark=data.get("remark", ""),
            last_error=redact_sensitive_text(data.get("last_error", "")),
        )

        db.add(bot)
        db.commit()
        db.refresh(bot)

        return bot

    finally:
        db.close()


def update_bot(bot_id: int, data: dict):
    db = SessionLocal()

    try:
        bot = (
            db.query(BotAccount)
            .filter(BotAccount.id == bot_id)
            .first()
        )

        if not bot:
            return None

        for key, value in data.items():
            if key == "token":
                value = (value or "").strip()
                if not value or is_masked_secret(value):
                    continue

            if hasattr(bot, key):
                setattr(bot, key, value)

        db.commit()
        db.refresh(bot)

        return bot

    finally:
        db.close()


def delete_bot(bot_id: int):
    db = SessionLocal()

    try:
        from db.crud_users import lock_access_changes
        lock_access_changes(db)
        bot = (
            db.query(BotAccount)
            .filter(BotAccount.id == bot_id)
            .first()
        )

        if not bot:
            return False

        if db.query(SupportBot.id).filter_by(owner_user_id=bot.owner_user_id, bot_id=bot.id).first():
            raise ValueError("该 Bot 仍被客服机器人复用，请先在客服设置中切换身份")

        # 删除 Bot 时，同时删除目标频道绑定
        db.query(TargetBotBinding).filter(
            TargetBotBinding.bot_id == bot_id
        ).delete()

        db.delete(bot)
        db.commit()

        return True

    finally:
        db.close()


def update_bot_error(bot_id: int, error: str):
    db = SessionLocal()

    try:
        bot = (
            db.query(BotAccount)
            .filter(BotAccount.id == bot_id)
            .first()
        )

        if not bot:
            return False

        bot.last_error = redact_sensitive_text(error)
        db.commit()

        return True

    finally:
        db.close()


# =========================
# 目标频道绑定 Bot
# =========================

def get_all_bindings():
    db = SessionLocal()

    try:
        return db.query(TargetBotBinding).all()
    finally:
        db.close()


def get_binding(binding_id: int):
    db = SessionLocal()

    try:
        return (
            db.query(TargetBotBinding)
            .filter(TargetBotBinding.id == binding_id)
            .first()
        )
    finally:
        db.close()


def get_binding_by_target(target_channel: str):
    db = SessionLocal()

    try:
        lookup_keys = build_target_lookup_keys(target_channel)

        return (
            db.query(TargetBotBinding)
            .filter(
                func.lower(func.trim(TargetBotBinding.target_channel)).in_(
                    lookup_keys
                ),
                TargetBotBinding.enabled == True,
            )
            .first()
        )
    finally:
        db.close()


def create_binding(data: dict):
    db = SessionLocal()

    try:
        binding = TargetBotBinding(
            target_channel=normalize_target_channel(
                data.get("target_channel", "")
            ),
            bot_id=data.get("bot_id"),
            enabled=data.get("enabled", True),
            remark=data.get("remark", ""),
        )

        db.add(binding)
        db.commit()
        db.refresh(binding)

        return binding

    finally:
        db.close()


def update_binding(binding_id: int, data: dict):
    db = SessionLocal()

    try:
        binding = (
            db.query(TargetBotBinding)
            .filter(TargetBotBinding.id == binding_id)
            .first()
        )

        if not binding:
            return None

        for key, value in data.items():
            if key == "target_channel":
                value = normalize_target_channel(value)

            if hasattr(binding, key):
                setattr(binding, key, value)

        db.commit()
        db.refresh(binding)

        return binding

    finally:
        db.close()


def delete_binding(binding_id: int):
    db = SessionLocal()

    try:
        binding = (
            db.query(TargetBotBinding)
            .filter(TargetBotBinding.id == binding_id)
            .first()
        )

        if not binding:
            return False

        db.delete(binding)
        db.commit()

        return True

    finally:
        db.close()


# =========================
# 分发时查询 Bot
# =========================

def target_lookup_keys(target_channel):
    key = channel_identifier_key(target_channel)
    return set(build_target_lookup_keys(key)) | {key, key.lstrip("@")} if key else set()


def get_bot_for_target(target_channel: str):
    """任务未指定 Bot 时优先使用频道配置，不猜测或绕过失效的绑定。"""
    key = channel_identifier_key(target_channel)
    if current_tenant_user_id() is None or not key:
        return None
    with SessionLocal() as db:
        keys = target_lookup_keys(key)
        channels = db.query(MyChannel).filter(
            func.lower(func.trim(MyChannel.username)).in_(keys)
            | func.trim(MyChannel.chat_id).in_(keys)
        ).all()
        if len(channels) > 1 or (channels and channels[0].status == "disabled"):
            return None
        channel = channels[0] if channels else None
        bot_id = channel.bot_id if channel else None
        if not bot_id:
            if channel:
                for alias in (channel.username, channel.chat_id):
                    if alias:
                        keys.update(build_target_lookup_keys(alias))
            bindings = db.query(TargetBotBinding).filter(
                func.lower(func.trim(TargetBotBinding.target_channel)).in_(keys),
                TargetBotBinding.enabled.is_(True),
            )
            if channel:
                bindings = bindings.filter_by(owner_user_id=channel.owner_user_id)
            ids = {item.bot_id for item in bindings}
            if len(ids) != 1:
                return None
            bot_id = ids.pop()
        bots = db.query(BotAccount).filter_by(id=bot_id, enabled=True)
        if channel:
            bots = bots.filter_by(owner_user_id=channel.owner_user_id)
        return bots.first()


def validate_new_task_bindings(targets, bot_id=None):
    """Use the same tenant-scoped channel bindings as delivery, including legacy aliases."""
    if bot_id is not None:
        raise ValueError("新建任务使用各目标频道绑定的 Bot，请勿单独指定分发 Bot")
    if not targets:
        raise ValueError("请至少选择一个目标频道")
    missing = []
    for target in targets:
        bot = get_bot_for_target(target)
        if not bot or not (bot.token or "").strip():
            missing.append(target)
    if missing:
        raise ValueError("以下目标频道未绑定可用的 Bot，请先绑定后再创建任务：" + "、".join(missing))
