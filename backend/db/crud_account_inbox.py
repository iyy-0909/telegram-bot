from datetime import datetime
from sqlalchemy import func

from auth.tenant import current_tenant_user_id
from db.database import SessionLocal
from db.models import Account, AccountPrivateMessage, AccountPrivatePeer
def _owner_id(owner_user_id=None):
    value = owner_user_id or current_tenant_user_id()
    return int(value) if value not in (None, "", 0, "0") else None


def _naive_datetime(value):
    if value is None:
        return datetime.utcnow()
    if getattr(value, "tzinfo", None) is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


def _account_query(db, account_id, owner_user_id=None):
    query = db.query(Account).filter(Account.id == int(account_id))
    owner_id = _owner_id(owner_user_id)
    if owner_id is not None:
        query = query.filter(Account.owner_user_id == owner_id)
    return query


def get_owned_account(account_id, owner_user_id=None):
    db = SessionLocal()
    try:
        return _account_query(db, account_id, owner_user_id).first()
    finally:
        db.close()

def peer_to_dict(peer):
    return {
        "id": peer.id,
        "account_id": peer.account_id,
        "telegram_user_id": str(peer.telegram_user_id),
        "username": peer.username or "",
        "first_name": peer.first_name or "",
        "last_name": peer.last_name or "",
        "display_name": peer.display_name or peer.username or str(peer.telegram_user_id),
        "unread_count": int(peer.unread_count or 0),
        "last_message_text": peer.last_message_text or "",
        "last_message_at": str(peer.last_message_at) if peer.last_message_at else "",
    }


def message_to_dict(message):
    return {
        "id": message.id,
        "account_id": message.account_id,
        "peer_id": message.peer_id,
        "telegram_user_id": str(message.telegram_user_id),
        "telegram_message_id": message.telegram_message_id,
        "direction": message.direction,
        "text": message.text or "",
        "sender_name": message.sender_name or "",
        "media_type": message.media_type or "",
        "media_name": message.media_name or "",
        "media_mime_type": message.media_mime_type or "",
        "media_size": message.media_size,
        "media_width": message.media_width,
        "media_height": message.media_height,
        "media_duration": message.media_duration,
        "media_path": message.media_path or "",
        "is_read": False,
        "sent_at": str(message.sent_at) if message.sent_at else "",
    }


def upsert_private_message(
    *,
    account,
    telegram_user_id,
    telegram_message_id,
    text="",
    direction="incoming",
    sender_name="",
    username="",
    first_name="",
    last_name="",
    sent_at=None,
    media_type="",
    media_name="",
    media_mime_type="",
    media_size=None,
    media_width=None,
    media_height=None,
    media_duration=None,
    media_path="",
):
    db = SessionLocal()
    try:
        message = (
            db.query(AccountPrivateMessage)
            .filter(
                AccountPrivateMessage.account_id == int(account.id),
                AccountPrivateMessage.telegram_message_id == int(telegram_message_id),
            )
            .first()
        )
        if message:
            if media_path and not message.media_path:
                message.media_path = media_path
                message.media_type = media_type or message.media_type or ""
                message.media_name = media_name or message.media_name or ""
                message.media_mime_type = media_mime_type or message.media_mime_type or ""
                message.media_size = media_size if media_size is not None else message.media_size
                message.media_width = media_width if media_width is not None else message.media_width
                message.media_height = media_height if media_height is not None else message.media_height
                message.media_duration = media_duration if media_duration is not None else message.media_duration
                db.commit()
            return {**message_to_dict(message), "created": False}

        telegram_user_id = str(telegram_user_id)
        peer = (
            db.query(AccountPrivatePeer)
            .filter(
                AccountPrivatePeer.account_id == int(account.id),
                AccountPrivatePeer.telegram_user_id == telegram_user_id,
            )
            .first()
        )
        display_name = " ".join(item for item in (first_name, last_name) if item).strip()
        if not display_name:
            display_name = username or telegram_user_id
        if not peer:
            peer = AccountPrivatePeer(
                owner_user_id=account.owner_user_id,
                account_id=account.id,
                telegram_user_id=telegram_user_id,
                username=username or "",
                first_name=first_name or "",
                last_name=last_name or "",
                display_name=display_name,
                unread_count=1 if direction == "incoming" else 0,
                last_message_text=text or "",
                last_message_at=_naive_datetime(sent_at),
            )
            db.add(peer)
            db.flush()
        else:
            peer.username = username or peer.username or ""
            peer.first_name = first_name or peer.first_name or ""
            peer.last_name = last_name or peer.last_name or ""
            peer.display_name = display_name
            peer.last_message_text = text or ""
            peer.last_message_at = _naive_datetime(sent_at)
            if direction == "incoming":
                peer.unread_count = int(peer.unread_count or 0) + 1

        message = AccountPrivateMessage(
            owner_user_id=account.owner_user_id,
            account_id=account.id,
            peer_id=peer.id,
            telegram_user_id=telegram_user_id,
            telegram_message_id=int(telegram_message_id),
            direction=direction if direction in {"incoming", "outgoing"} else "incoming",
            text=text or "",
            sender_name=sender_name or display_name,
            media_type=media_type or "",
            media_name=media_name or "",
            media_mime_type=media_mime_type or "",
            media_size=media_size,
            media_width=media_width,
            media_height=media_height,
            media_duration=media_duration,
            media_path=media_path or "",
            sent_at=_naive_datetime(sent_at),
        )
        db.add(message)
        db.commit()
        db.refresh(message)
        return {**message_to_dict(message), "created": True}
    finally:
        db.close()


def get_private_chat_list(account_id, owner_user_id=None):
    db = SessionLocal()
    try:
        account = _account_query(db, account_id, owner_user_id).first()
        if not account:
            return None
        peers = (
            db.query(AccountPrivatePeer)
            .filter(AccountPrivatePeer.account_id == int(account_id))
            .order_by(AccountPrivatePeer.last_message_at.desc(), AccountPrivatePeer.id.desc())
            .all()
        )
        totals = (
            db.query(AccountPrivatePeer.account_id, func.sum(AccountPrivatePeer.unread_count))
            .join(Account, Account.id == AccountPrivatePeer.account_id)
            .filter(Account.owner_user_id == account.owner_user_id,
                    AccountPrivatePeer.owner_user_id == account.owner_user_id,
                    Account.enabled.is_(True), AccountPrivatePeer.unread_count > 0)
            .group_by(AccountPrivatePeer.account_id)
            .all()
        )
        return {"items": [peer_to_dict(peer) for peer in peers],
                "unread_by_account": {key: int(total) for key, total in totals}}
    finally:
        db.close()


def list_private_messages(account_id, peer_id, owner_user_id=None, limit=200):
    db = SessionLocal()
    try:
        account = _account_query(db, account_id, owner_user_id).first()
        if not account:
            return None
        peer = (
            db.query(AccountPrivatePeer)
            .filter(
                AccountPrivatePeer.id == int(peer_id),
                AccountPrivatePeer.account_id == int(account_id),
            )
            .first()
        )
        if not peer:
            return None
        peer.unread_count = 0
        db.commit()
        rows = (
            db.query(AccountPrivateMessage)
            .filter(
                AccountPrivateMessage.account_id == int(account_id),
                AccountPrivateMessage.peer_id == int(peer_id),
            )
            .order_by(AccountPrivateMessage.sent_at.desc(), AccountPrivateMessage.id.desc())
            .limit(max(1, min(int(limit or 200), 500)))
            .all()
        )
        rows.reverse()
        return {"peer": peer_to_dict(peer), "messages": [message_to_dict(row) for row in rows]}
    finally:
        db.close()


def get_private_peer(account_id, peer_id, owner_user_id=None):
    db = SessionLocal()
    try:
        account = _account_query(db, account_id, owner_user_id).first()
        if not account:
            return None
        return (
            db.query(AccountPrivatePeer)
            .filter(
                AccountPrivatePeer.id == int(peer_id),
                AccountPrivatePeer.account_id == int(account_id),
            )
            .first()
        )
    finally:
        db.close()


def read_reply_history(account, peer_id):
    """Read only fields needed for an AI draft, without changing unread state."""
    with SessionLocal() as db:
        message = AccountPrivateMessage
        return db.query(message.direction, message.sent_at, message.text,
                        message.media_type, message.media_name).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, peer_id=peer_id,
        ).order_by(message.telegram_message_id, message.id).all()


def get_private_message(account_id, peer_id, message_id, owner_user_id=None):
    db = SessionLocal()
    try:
        account = _account_query(db, account_id, owner_user_id).first()
        if not account:
            return None
        message = (
            db.query(AccountPrivateMessage)
            .filter(
                AccountPrivateMessage.id == int(message_id),
                AccountPrivateMessage.account_id == int(account_id),
                AccountPrivateMessage.peer_id == int(peer_id),
            )
            .first()
        )
        return message_to_dict(message) if message else None
    finally:
        db.close()

