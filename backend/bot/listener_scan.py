"""Bound a preview page without splitting albums or trusting a caller's offset."""
import hmac
import json
import secrets
import time


# Cursors refer only to a preview, never to the durable delivery state. A new
# process invalidates outstanding cursors and the user can check again.
_KEY = secrets.token_bytes(32)
_TTL_SECONDS = 30 * 60


def _signature(task, targets, after, expires):
    scope = [
        task.owner_user_id, task.id, str(task.created_at), task.account_id,
        task.source_channel, getattr(task, "bot_id", None), targets, after, expires,
    ]
    return hmac.digest(_KEY, json.dumps(scope).encode(), "sha256").hex()


def next_cursor(task, targets, after):
    expires = int(time.time()) + _TTL_SECONDS
    return f"{after}.{expires}.{_signature(task, targets, after, expires)}"


def read_cursor(cursor, task, targets):
    parts = cursor.split(".")
    if len(parts) != 3 or not cursor.isascii() or not all(x.isdecimal() for x in parts[:2]):
        return None
    after, expires = map(int, parts[:2])
    if after <= 0 or expires <= time.time():
        return None
    if hmac.compare_digest(parts[2], _signature(task, targets, after, expires)):
        return after
    return None


def page_boundary(items, limit):
    """The next request uses an exclusive min_id. Defer the entire album
    when one of its members lands on either side of the page boundary.
    Items are ordered by first message, delivery by last message.
    """
    if len(items) <= limit:
        return items, False
    high = cut = 0
    for index, item in enumerate(items[:limit], 1):
        high = max(high, item["source_message_id"])
        following = items[index]
        start = following["messages"][0].id if following["messages"] else following["source_message_id"]
        if high < start:
            cut = index
    if not cut:
        raise ValueError("相册跨度过大，暂时不能安全分页")
    return items[:cut], True
