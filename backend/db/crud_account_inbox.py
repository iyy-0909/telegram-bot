from datetime import datetime, timedelta, timezone
from sqlalchemy import func

from auth.tenant import current_tenant_user_id
from db.database import SessionLocal
from db.models import Account, AccountPrivateMessage, AccountPrivatePeer

PRIVATE_HISTORY_LIMIT = 50
LIVE_HISTORY_WINDOW = timedelta(seconds=60)


def private_history_limit(value):
    return max(1, min(int(value or PRIVATE_HISTORY_LIMIT), PRIVATE_HISTORY_LIMIT))


def _owner_id(owner_user_id=None):
    value = owner_user_id or current_tenant_user_id()
    return int(value) if value not in (None, "", 0, "0") else None


def _naive_datetime(value):
    if value is None:
        return datetime.utcnow()
    if getattr(value, "tzinfo", None) is not None:
        return value.astimezone().replace(tzinfo=None)
    return value


def _utc_stamp(value):
    if value and value.tzinfo is not None:
        return value.astimezone(timezone.utc).replace(tzinfo=None)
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


def _merge_private_messages(db, account, telegram_user_id, rows, *, profile=None, unread_count=None,
                            count_incoming=False):
    """Merge one Telegram dialog in message order, in a single transaction."""
    telegram_user_id = str(telegram_user_id)
    peer = db.query(AccountPrivatePeer).filter_by(
        owner_user_id=account.owner_user_id, account_id=account.id, telegram_user_id=telegram_user_id,
    ).first()
    if peer is None:
        peer = AccountPrivatePeer(owner_user_id=account.owner_user_id, account_id=account.id,
                                  telegram_user_id=telegram_user_id, unread_count=0)
        db.add(peer)
        db.flush()
    for field, value in (profile or {}).items():
        if value:
            setattr(peer, field, value)
    peer.display_name = (" ".join(filter(None, (peer.first_name, peer.last_name)))
                         or peer.username or peer.display_name or telegram_user_id)

    model = AccountPrivateMessage
    latest = db.query(func.max(model.telegram_message_id)).filter_by(
        owner_user_id=account.owner_user_id, account_id=account.id, peer_id=peer.id,
    ).scalar() or 0
    ids = [row["telegram_message_id"] for row in rows]
    existing = {m.telegram_message_id: m for m in db.query(model).filter(
        model.owner_user_id == account.owner_user_id,
        model.account_id == account.id, model.telegram_message_id.in_(ids)
    ).all()}
    results = []
    for row in sorted(rows, key=lambda r: r["telegram_message_id"]):
        mid = row["telegram_message_id"]
        message = existing.get(mid)
        created = message is None
        revision = _utc_stamp(row.get("telegram_edited_at"))
        if created:
            message = model(owner_user_id=account.owner_user_id, account_id=account.id, peer_id=peer.id,
                            telegram_user_id=telegram_user_id, telegram_message_id=mid,
                            live_received=count_incoming)
            db.add(message)
            existing[mid] = message
            if count_incoming and row["direction"] == "incoming":
                peer.unread_count = (peer.unread_count or 0) + 1
        elif message.peer_id != peer.id or message.telegram_user_id != telegram_user_id:
            raise ValueError("私信消息与会话不匹配")
        elif message.ai_excluded or (message.telegram_edited_at and
                                     (not revision or revision < message.telegram_edited_at)):
            # Do not roll a received edit back with an older dialog snapshot.
            results.append((message, False))
            continue
        for field, value in row.items():
            if field == "sent_at":
                message.sent_at = _naive_datetime(value)
            elif field == "telegram_edited_at":
                message.telegram_edited_at = revision
            elif field.startswith("media_") and (value is None or value == "" or
                                                   (field == "media_path" and message.media_path)):
                continue
            else:
                setattr(message, field, value)
        if mid >= latest:
            peer.last_message_text = message.text
            peer.last_message_at = message.sent_at
            latest = mid
        results.append((message, created))
    if unread_count is not None and ids and max(ids) >= latest:
        peer.unread_count = int(unread_count)
    db.flush()
    return results


def merge_private_history(account, peer, rows, unread_count=None):
    if not rows:
        return
    profile = {field: getattr(peer, field, "") for field in ("username", "first_name", "last_name")}
    with SessionLocal.begin() as db:
        _merge_private_messages(db, account, peer.id, rows, profile=profile, unread_count=unread_count)


def edit_private_message(account, telegram_user_id, telegram_message_id, *, direction, text, media, edited_at):
    """Apply an edit only to an existing message in the exact private dialog."""
    revision = _utc_stamp(edited_at) or datetime.utcnow()
    remote = str(telegram_user_id)
    model = AccountPrivateMessage
    with SessionLocal.begin() as db:
        peer = db.query(AccountPrivatePeer).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, telegram_user_id=remote,
        ).first()
        if peer is None:
            return None
        message = db.query(model).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, peer_id=peer.id, telegram_user_id=remote,
            telegram_message_id=telegram_message_id, direction=direction,
        ).first()
        if (message is None or message.ai_excluded
                or (message.telegram_edited_at and revision < message.telegram_edited_at)):
            return None
        message.telegram_edited_at = revision
        changed = message.text != text
        message.text = text
        if media and any(getattr(message, key) != value for key, value in media.items()):
            for field, value in media.items():
                setattr(message, field, value)
            message.media_path = ""
            changed = True
        if not changed:
            return None
        newer = db.query(model.id).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, peer_id=peer.id,
        ).filter(model.telegram_message_id > telegram_message_id).first()
        if not newer:
            peer.last_message_text = text
        return peer.id


def exclude_private_messages(account, message_ids):
    """Non-channel Telegram IDs are account-wide. Keep the local transcript intact."""
    ids = sorted({mid for mid in message_ids if isinstance(mid, int) and mid > 0})
    model = AccountPrivateMessage
    changed = set()
    with SessionLocal.begin() as db:
        for index in range(0, len(ids), 400):
            messages = db.query(model).filter_by(
                owner_user_id=account.owner_user_id, account_id=account.id,
            ).filter(model.telegram_message_id.in_(ids[index:index + 400]), model.ai_excluded.is_not(True))
            peers = messages.with_entities(model.peer_id).distinct().all()
            if peers:
                messages.update({"ai_excluded": True}, synchronize_session=False)
                changed.update(peer_id for peer_id, in peers)
    return changed


def _claim_history_delivery(db, message, sent_at):
    # NULL identifies pre-upgrade rows. Only a history-only row may transition
    # to a live delivery, once, without incrementing the dialog unread count.
    if message.live_received is not False or message.ai_excluded:
        return False
    model = AccountPrivateMessage
    claimed = db.query(model).filter_by(
        owner_user_id=message.owner_user_id, account_id=message.account_id, peer_id=message.peer_id,
        id=message.id, direction="incoming", live_received=False,
    ).filter(model.ai_excluded.is_not(True)).update({"live_received": True}, synchronize_session=False)
    now = datetime.utcnow()
    return bool(claimed and all(stamp and abs(now - stamp) <= LIVE_HISTORY_WINDOW
                                for stamp in (message.created_at, _utc_stamp(sent_at))))


def upsert_private_message(*, account, telegram_user_id, telegram_message_id, text="", direction="incoming",
                           sender_name="", username="", first_name="", last_name="", sent_at=None,
                           **media):
    row = dict(telegram_message_id=int(telegram_message_id), text=text, direction=direction,
               sender_name=sender_name, sent_at=sent_at, **media)
    with SessionLocal.begin() as db:
        [(message, created)] = _merge_private_messages(
            db, account, telegram_user_id, [row], count_incoming=True,
            profile=dict(username=username, first_name=first_name, last_name=last_name),
        )
        saved = {**message_to_dict(message), "created": created}
        if direction == "incoming":
            saved["first_live"] = created or _claim_history_delivery(db, message, sent_at)
        return saved


def get_private_chat_list(account_id, owner_user_id=None):
    db = SessionLocal()
    try:
        account = _account_query(db, account_id, owner_user_id).first()
        if not account:
            return None
        peers = (
            db.query(AccountPrivatePeer)
            .filter_by(owner_user_id=account.owner_user_id, account_id=account.id)
            .order_by(AccountPrivatePeer.last_message_at.desc(), AccountPrivatePeer.id.desc())
            .all()
        )
        latest = func.max(AccountPrivatePeer.last_message_at)
        totals = (
            db.query(AccountPrivatePeer.account_id, func.sum(AccountPrivatePeer.unread_count), latest)
            .join(Account, Account.id == AccountPrivatePeer.account_id)
            .filter(Account.owner_user_id == account.owner_user_id,
                    AccountPrivatePeer.owner_user_id == account.owner_user_id,
                    Account.enabled.is_(True))
            .group_by(AccountPrivatePeer.account_id)
            .order_by(latest.desc(), AccountPrivatePeer.account_id.desc())
            .all()
        )
        return {"items": [peer_to_dict(peer) for peer in peers],
                "unread_by_account": {key: int(total) for key, total, _ in totals if (total or 0) > 0},
                "latest_account_id": next((key for key, _, stamp in totals if stamp is not None), None)}
    finally:
        db.close()


def unread_peers_after(account, after_id, batch_size=40):
    with SessionLocal() as db:
        peers = AccountPrivatePeer
        return db.query(peers.id, peers.telegram_user_id).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id,
        ).filter(peers.unread_count > 0, peers.id > after_id).order_by(peers.id).limit(batch_size).all()


def sync_unread_counts(account, counts):
    """Apply Telegram's counts to existing private dialogs for this specific account."""
    with SessionLocal.begin() as db:
        for telegram_user_id, unread_count, top_id in counts:
            peers = db.query(AccountPrivatePeer).filter_by(
                owner_user_id=account.owner_user_id, account_id=account.id, telegram_user_id=str(telegram_user_id),
            )
            if top_id is not None:
                newer = db.query(AccountPrivateMessage.id).filter(
                    AccountPrivateMessage.owner_user_id == account.owner_user_id,
                    AccountPrivateMessage.account_id == account.id,
                    AccountPrivateMessage.telegram_user_id == str(telegram_user_id),
                    AccountPrivateMessage.telegram_message_id > top_id,
                    AccountPrivateMessage.direction == "incoming",
                ).exists()
                peers = peers.filter(~newer)
            peers.filter(AccountPrivatePeer.unread_count != unread_count).update(
                {AccountPrivatePeer.unread_count: unread_count}, synchronize_session=False,
            )


def list_private_messages(account_id, peer_id, owner_user_id=None, limit=PRIVATE_HISTORY_LIMIT):
    db = SessionLocal()
    try:
        account = _account_query(db, account_id, owner_user_id).first()
        if not account:
            return None
        peer = (
            db.query(AccountPrivatePeer)
            .filter(
                AccountPrivatePeer.id == int(peer_id),
                AccountPrivatePeer.owner_user_id == account.owner_user_id,
                AccountPrivatePeer.account_id == int(account_id),
            )
            .first()
        )
        if not peer:
            return None
        rows = (
            db.query(AccountPrivateMessage)
            .filter(
                AccountPrivateMessage.owner_user_id == account.owner_user_id,
                AccountPrivateMessage.account_id == int(account_id),
                AccountPrivateMessage.peer_id == int(peer_id),
            )
            .order_by(AccountPrivateMessage.telegram_message_id.desc())
            .limit(private_history_limit(limit))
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
                AccountPrivatePeer.owner_user_id == account.owner_user_id,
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
        return db.query(message.id, message.telegram_message_id, message.direction, message.sent_at, message.text,
                        message.media_type, message.media_name).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, peer_id=peer_id,
        ).filter(message.ai_excluded.is_not(True)).order_by(message.telegram_message_id, message.id).all()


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
                AccountPrivateMessage.owner_user_id == account.owner_user_id,
                AccountPrivateMessage.account_id == int(account_id),
                AccountPrivateMessage.peer_id == int(peer_id),
            )
            .first()
        )
        return message_to_dict(message) if message else None
    finally:
        db.close()


def cache_private_media_path(account, message_id, path, *, expected=None):
    with SessionLocal.begin() as db:
        query = db.query(AccountPrivateMessage).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, id=message_id,
        )
        if expected:
            query = query.filter_by(peer_id=expected["peer_id"], telegram_user_id=expected["telegram_user_id"],
                                    telegram_message_id=expected["telegram_message_id"])
        # Publish only a finished file. Concurrent requests share the first successful write.
        field = AccountPrivateMessage.media_path
        query.filter(field.is_(None) | (field == "")).update({field: path}, synchronize_session=False)
        return query.with_entities(field).scalar() or ""

