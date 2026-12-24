import json
from datetime import datetime, timedelta

from sqlalchemy import func, or_
from sqlalchemy.exc import IntegrityError

from auth.access import PLAN_FREE
from bot.channel_utils import channel_identifier_key
from db.channel_overview import disabled_target_keys
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.crud_bot import build_target_lookup_keys
from db.models import (
    BotAccount,
    CloneTask,
    DailyAdvertisementDelivery,
    ListenerTask,
    TargetBotBinding,
    UserAccount,
)
from utils.redaction import redact_sensitive_text


MAX_DAILY_ATTEMPTS = 5


def _eligible_users(db, now):
    return db.query(UserAccount).filter(
        UserAccount.role == "user", UserAccount.status == "active",
        UserAccount.plan_tier == PLAN_FREE,
        or_(UserAccount.access_expires_at.is_(None), UserAccount.access_expires_at > now),
    )


def _existing_deliveries(db, user_id, date):
    # A channel can appear in several tasks or switch Bot during the day.
    return db.query(DailyAdvertisementDelivery).filter_by(user_id=user_id, delivery_date=date)


def _parse_targets(value):
    if isinstance(value, list):
        items = value
    else:
        try:
            items = json.loads(value or "[]")
        except (TypeError, ValueError, json.JSONDecodeError):
            return []
    if not isinstance(items, list):
        return []
    return [str(item).strip() for item in items if str(item).strip()]


def _resolve_owned_bot(db, *, owner_user_id, bot_id, target_channel):
    """Resolve a sender without ever leaving the owning tenant's DB scope."""
    base_filter = (
        BotAccount.owner_user_id == owner_user_id,
        BotAccount.enabled == True,
        func.length(func.trim(BotAccount.token)) > 0,
    )
    if bot_id not in (None, "", 0, "0"):
        return (
            db.query(BotAccount)
            .filter(BotAccount.id == int(bot_id), *base_filter)
            .first()
        )

    lookup_keys = build_target_lookup_keys(target_channel)
    binding = (
        db.query(TargetBotBinding)
        .filter(
            TargetBotBinding.owner_user_id == owner_user_id,
            func.lower(func.trim(TargetBotBinding.target_channel)).in_(lookup_keys),
            TargetBotBinding.enabled == True,
        )
        .first()
    )
    if binding:
        bound_bot = (
            db.query(BotAccount)
            .filter(BotAccount.id == binding.bot_id, *base_filter)
            .first()
        )
        if bound_bot:
            return bound_bot

    return (
        db.query(BotAccount)
        .filter(*base_filter)
        .order_by(BotAccount.id.asc())
        .first()
    )


def list_due_advertisement_targets(now=None):
    current = now or datetime.now()
    access_current = now or datetime.utcnow()
    current_time = current.strftime("%H:%M")
    current_date = current.strftime("%Y-%m-%d")
    db = SessionLocal()
    try:
        users = _eligible_users(db, access_current).filter(
            UserAccount.advertisement_send_time <= current_time,
        ).all()
        items = []
        for user in users:
            task_rows = [
                (kind, task)
                for kind, model in (("listener", ListenerTask), ("clone", CloneTask))
                for task in db.query(model.id, model.owner_user_id, model.bot_id, model.target_channels)
                .filter_by(owner_user_id=user.id, enabled=True)
            ]
            seen = {
                channel_identifier_key(row.target_channel)
                for row in _existing_deliveries(db, user.id, current_date)
                if row.status == "sent" or row.attempt_count >= MAX_DAILY_ATTEMPTS
            }
            for kind, task in task_rows:
                for target_channel in _parse_targets(task.target_channels):
                    target_key = channel_identifier_key(target_channel)
                    if not target_key or target_key in seen:
                        continue
                    bot = _resolve_owned_bot(
                        db,
                        owner_user_id=user.id,
                        bot_id=task.bot_id,
                        target_channel=target_channel,
                    )
                    if (
                        not bot
                        or int(getattr(bot, "owner_user_id", 0) or 0) != int(user.id)
                        or not bool(getattr(bot, "enabled", False))
                        or not str(getattr(bot, "token", "") or "").strip()
                    ):
                        continue

                    resolved_bot_id = int(bot.id)
                    seen.add(target_key)

                    items.append(
                        {
                            "user_id": user.id,
                            "task_type": kind,
                            "task_id": task.id,
                            "delivery_date": current_date,
                            "bot_id": resolved_bot_id,
                            "bot_token": bot.token,
                            "target_channel": target_channel,
                            "advertisement_text": user.advertisement_text,
                            "advertisement_is_html": bool(user.advertisement_is_html),
                        }
                    )
        return items
    finally:
        db.close()


def reserve_advertisement_delivery(item):
    db = SessionLocal()
    try:
        lock_access_changes(db)
        now = datetime.utcnow()
        user = _eligible_users(db, now).filter_by(id=item["user_id"]).first()
        if (not user or user.advertisement_text != item["advertisement_text"]
                or bool(user.advertisement_is_html) != bool(item.get("advertisement_is_html"))):
            return None
        model = ListenerTask if item["task_type"] == "listener" else CloneTask
        task = db.query(model).filter_by(
            id=item["task_id"], owner_user_id=user.id, enabled=True,
        ).first()
        target = item["target_channel"]
        key = channel_identifier_key(target)
        if not task or target not in _parse_targets(task.target_channels):
            return None
        if key in disabled_target_keys(item["task_type"], task, SessionLocal):
            return None
        bot = _resolve_owned_bot(db, owner_user_id=user.id, bot_id=task.bot_id, target_channel=target)
        if not bot or bot.id != item["bot_id"] or bot.token != item["bot_token"]:
            return None
        deliveries = [
            row for row in _existing_deliveries(db, user.id, item["delivery_date"])
            if channel_identifier_key(row.target_channel) == key
        ]
        if any(row.status == "sent" or (
            row.status == "pending" and row.updated_at > now - timedelta(minutes=10)
        ) for row in deliveries) or sum(row.attempt_count for row in deliveries) >= MAX_DAILY_ATTEMPTS:
            return None
        delivery = next((row for row in deliveries if row.bot_id == bot.id), None)
        if not delivery:
            delivery = DailyAdvertisementDelivery(
                user_id=item["user_id"],
                delivery_date=item["delivery_date"],
                bot_id=item["bot_id"],
                target_channel=item["target_channel"],
                status="pending",
            )
            db.add(delivery)
        delivery.status = "pending"
        delivery.attempt_count = int(delivery.attempt_count or 0) + 1
        delivery.updated_at = datetime.utcnow()
        try:
            db.commit()
        except IntegrityError:
            db.rollback()
            return None
        db.refresh(delivery)
        return delivery.id
    finally:
        db.close()


def finish_advertisement_delivery(delivery_id, *, sent, error=""):
    db = SessionLocal()
    try:
        delivery = (
            db.query(DailyAdvertisementDelivery)
            .filter(DailyAdvertisementDelivery.id == delivery_id)
            .first()
        )
        if not delivery:
            return False
        delivery.status = "sent" if sent else "error"
        delivery.last_error = "" if sent else redact_sensitive_text(error)
        delivery.sent_at = datetime.utcnow() if sent else None
        delivery.updated_at = datetime.utcnow()
        db.commit()
        return True
    finally:
        db.close()
