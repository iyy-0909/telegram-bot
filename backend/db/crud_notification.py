from datetime import datetime

from sqlalchemy.exc import IntegrityError

from db.database import SessionLocal
from db.models import Account, NotificationAccountSetting
from notification.bark_client import validate_destination
from notification.filters import NotificationFilters
from notification.formatter import validate_template
from notification.ntfy_client import normalize_ntfy_topic


def _display_topic(value):
    raw_value = (value or "").strip()
    if not raw_value:
        return ""
    try:
        return normalize_ntfy_topic(raw_value)
    except ValueError:
        return raw_value


def notification_setting_to_dict(account, setting, *, include_secret=False):
    provider = (setting.provider or "ntfy") if setting else "ntfy"
    key = (setting.bark_key or "") if setting else ""
    encryption = (setting.bark_encryption_key or "") if setting else ""
    topic = _display_topic(setting.ntfy_url) if setting else ""
    result = {
        "account_id": account.id,
        "account_name": account.name,
        "account_username": account.username or "",
        "account_enabled": bool(account.enabled),
        "has_setting": setting is not None,
        "configured": bool(key if provider == "bark" else topic),
        "provider": provider,
        "has_bark_key": bool(key),
        "bark_key_hint": ("****" + key[-4:] if len(key) > 8 else "****") if key else "",
        "bark_sound": (setting.bark_sound or "") if setting else "",
        "bark_encrypted": bool(encryption),
        "enabled": bool(setting.enabled) if setting else False,
        "ntfy_url": topic,
        "title_template": (setting.title_template or "") if setting else "",
        "body_template": (setting.body_template or "") if setting else "",
        "filters": NotificationFilters.model_validate_json(
            setting.filters_json if setting and setting.filters_json else "{}"
        ).model_dump(),
        "last_test_status": (setting.last_test_status or "") if setting else "",
        "last_test_message": (setting.last_test_message or "") if setting else "",
        "last_test_at": setting.last_test_at.isoformat() if setting and setting.last_test_at else None,
        "updated_at": setting.updated_at.isoformat() if setting and setting.updated_at else None,
    }
    if include_secret:
        result.update(bark_key=key, bark_encryption_key=encryption)
    return result


def list_notification_settings():
    db = SessionLocal()
    try:
        rows = (
            db.query(Account, NotificationAccountSetting)
            .outerjoin(
                NotificationAccountSetting,
                (NotificationAccountSetting.account_id == Account.id)
                & (NotificationAccountSetting.owner_user_id == Account.owner_user_id),
            )
            .order_by(Account.id.asc())
            .all()
        )
        return [notification_setting_to_dict(account, setting) for account, setting in rows]
    finally:
        db.close()


def _setting_for_account(db, account):
    # The notification worker runs without a request tenant. Old SQLite
    # databases may still have settings for a different owner at this ID.
    return db.query(NotificationAccountSetting).filter_by(
        account_id=account.id, owner_user_id=account.owner_user_id,
    ).first()


def get_notification_setting(account_id: int, *, include_secret=False):
    db = SessionLocal()
    try:
        account = db.query(Account).filter(Account.id == account_id).first()
        if not account:
            return None
        setting = _setting_for_account(db, account)
        return notification_setting_to_dict(account, setting, include_secret=include_secret)
    finally:
        db.close()


def upsert_notification_setting(
    account_id: int, ntfy_url: str, enabled: bool, *, provider="ntfy",
    bark_key=None, bark_sound=None, bark_encryption_key=None,
    title_template=None, body_template=None, filters=None,
):
    db = SessionLocal()
    try:
        account = db.query(Account).filter(Account.id == account_id).first()
        if not account:
            return None

        setting = _setting_for_account(db, account)
        if not setting:
            setting = NotificationAccountSetting(account_id=account_id, owner_user_id=account.owner_user_id)
            db.add(setting)

        if provider == "bark":
            key = (bark_key or "").strip() or setting.bark_key or ""
            sound = (setting.bark_sound or "") if bark_sound is None else bark_sound.strip()
            encryption = (setting.bark_encryption_key or "") if bark_encryption_key is None else bark_encryption_key
            validate_destination(key, sound, encryption)
            changed = (key, sound, encryption) != (setting.bark_key, setting.bark_sound, setting.bark_encryption_key)
            setting.bark_key, setting.bark_sound, setting.bark_encryption_key = key, sound, encryption
        elif provider == "ntfy":
            changed = setting.ntfy_url != ntfy_url
            setting.ntfy_url = (ntfy_url or "").strip()
        else:
            raise ValueError("不支持的推送渠道")
        for field, value in (("title_template", title_template), ("body_template", body_template)):
            if value is not None:
                value = validate_template(value, title=field == "title_template")
                if value != getattr(setting, field):
                    setattr(setting, field, value)
                    changed = True
        if filters is not None:
            setting.filters_json = NotificationFilters.model_validate(filters).model_dump_json()
        if changed or setting.provider != provider:
            setting.last_test_status = ""
            setting.last_test_message = ""
            setting.last_test_at = None
        setting.provider = provider
        setting.enabled = bool(enabled)
        setting.updated_at = datetime.utcnow()
        try:
            db.commit()
        except IntegrityError as exc:
            db.rollback()
            raise ValueError("账号通知配置冲突，请刷新后重试，仍有冲突请联系管理员") from exc
        db.refresh(setting)
        return notification_setting_to_dict(account, setting)
    finally:
        db.close()


def update_notification_test_result(
    account_id: int,
    status: str,
    message: str,
):
    db = SessionLocal()
    try:
        account = db.query(Account).filter(Account.id == account_id).first()
        if not account:
            return None
        setting = _setting_for_account(db, account)
        if not setting:
            return None

        setting.last_test_status = status
        setting.last_test_message = message
        setting.last_test_at = datetime.utcnow()
        setting.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(setting)
        return notification_setting_to_dict(account, setting)
    finally:
        db.close()
