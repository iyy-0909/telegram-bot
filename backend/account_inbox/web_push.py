"""Per-device Web Push for incoming account messages."""
import base64
import hashlib
import json
import os
import re
import tempfile
from collections import OrderedDict
from datetime import datetime
from functools import lru_cache
from pathlib import Path
from threading import Lock
from time import monotonic
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid
from pywebpush import WebPushException, webpush
from sqlalchemy import case
from sqlalchemy.dialects.sqlite import insert

from bot.logger import logger
from db.database import SessionLocal
from db.models import InboxPushSubscription, UserSession


class _RecentViews:
    """Keep per-chat high-water marks while other chats replace the persistent pointer."""

    def __init__(self, capacity=4096, ttl=30):
        self._capacity, self._ttl = capacity, ttl
        self._seen = OrderedDict()
        self._lock = Lock()

    def _expire(self, now):
        while self._seen and next(iter(self._seen.values()))[0] <= now:
            self._seen.popitem(last=False)

    def mark(self, key, message_id):
        with self._lock:
            now = monotonic()
            self._expire(now)
            _, previous = self._seen.pop(key, (0, 0))
            self._seen[key] = now + self._ttl, max(previous, message_id)
            while len(self._seen) > self._capacity:
                self._seen.popitem(last=False)

    def covers(self, key, message_id):
        with self._lock:
            self._expire(monotonic())
            return self._seen.get(key, (0, 0))[1] >= message_id


_recent_views = _RecentViews()


@lru_cache(maxsize=1)
def signing_key():
    path = Path(os.getenv("WEB_PUSH_KEY_FILE", "data/webpush/vapid.pem"))
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        key = Vapid()
        key.generate_keys()
        with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
            f.write(key.private_pem())
        try:
            os.link(f.name, path)
        except FileExistsError:
            pass
        finally:
            Path(f.name).unlink(missing_ok=True)
    return Vapid.from_pem(path.read_bytes())


def public_key():
    point = signing_key().public_key.public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return base64.urlsafe_b64encode(point).decode().rstrip("=")


def endpoint_hash(endpoint):
    return hashlib.sha256(endpoint.encode()).hexdigest()


def validate_subscription(endpoint, keys):
    url = urlsplit(endpoint)
    host = url.hostname or ""
    services = ("push.apple.com", "push.services.mozilla.com", "notify.windows.com")
    if (len(endpoint) > 4096 or not re.fullmatch(r"[a-z0-9.-]+", host)
            or any(ord(c) < 33 or c == "\\" for c in endpoint)
            or url.scheme != "https" or url.username or url.password
            or url.port not in (None, 443) or url.fragment or not url.path.strip("/")
            or not (host == "fcm.googleapis.com" or any(host.endswith("." + s) for s in services))):
        raise ValueError("不支持此浏览器的推送地址")
    def decode(name, length):
        value = keys.get(name, "")
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,100}={0,2}", value):
            raise ValueError("浏览器订阅密钥无效")
        raw = base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))
        if len(raw) != length:
            raise ValueError("浏览器订阅密钥无效")
        return raw
    ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode("p256dh", 65))
    decode("auth", 16)


def preference(account, session_id, endpoint, keys=None, *, change=False):
    with SessionLocal() as db:
        table = InboxPushSubscription
        match = db.query(table).filter_by(account_id=account.id, owner_user_id=account.owner_user_id,
                                          endpoint_hash=endpoint_hash(endpoint), session_id=session_id)
        if not change:
            return {"enabled": bool(endpoint and match.first()), "public_key": public_key()}
        if keys is None:
            match.delete(synchronize_session=False)
        else:
            validate_subscription(endpoint, keys)
            values = dict(account_id=account.id, owner_user_id=account.owner_user_id, session_id=session_id,
                          endpoint_hash=endpoint_hash(endpoint), endpoint=endpoint,
                          p256dh=keys["p256dh"], auth=keys["auth"])
            same_session = table.session_id == session_id
            result = db.execute(insert(table).values(**values).on_conflict_do_update(
                index_elements=["account_id", "endpoint_hash"], set_={
                    **values, "seen_peer_id": case((same_session, table.seen_peer_id), else_=0),
                    "seen_message_id": case((same_session, table.seen_message_id), else_=0),
                },
                where=table.owner_user_id == account.owner_user_id))
            if not result.rowcount:
                raise ValueError("浏览器订阅归属不符")
        db.commit()
    return {"enabled": keys is not None}


class PushTransport(requests.Session):
    def request(self, method, url, **kwargs):
        return super().request(method, url, **{**kwargs, "allow_redirects": False})


def notify_incoming(account, message):
    with SessionLocal() as db:
        devices = db.query(InboxPushSubscription).join(UserSession, UserSession.id == InboxPushSubscription.session_id).filter(
            InboxPushSubscription.account_id == account.id, InboxPushSubscription.owner_user_id == account.owner_user_id,
            UserSession.user_id == account.owner_user_id, UserSession.revoked_at.is_(None),
            UserSession.expires_at > datetime.utcnow(),
            (InboxPushSubscription.seen_peer_id != message["peer_id"]) |
            (InboxPushSubscription.seen_message_id < message["id"])).all()
        payload = json.dumps({"account": account.id, "peer": message["peer_id"],
                              "message": message["id"], "label": (account.name or "Telegram 账号")[:80]}, ensure_ascii=False)
        for device in devices:
            key = (device.owner_user_id, device.account_id, device.session_id, device.endpoint_hash, message["peer_id"])
            if _recent_views.covers(key, message["id"]):
                continue
            try:
                with PushTransport() as transport:
                    webpush(subscription_info={"endpoint": device.endpoint, "keys": {"p256dh": device.p256dh, "auth": device.auth}},
                            data=payload, vapid_private_key=signing_key(), ttl=300, timeout=8,
                            vapid_claims={"sub": os.getenv("WEB_PUSH_SUBJECT", "mailto:postmaster@localhost")},
                            requests_session=transport)
            except WebPushException as exc:
                status = getattr(exc.response, "status_code", None)
                if status in (404, 410):
                    db.query(InboxPushSubscription).filter_by(id=device.id, session_id=device.session_id,
                                                              auth=device.auth).delete(synchronize_session=False)
                    db.commit()
                else:
                    logger.warning("浏览器私信推送失败 | account_id=%s | status=%s", account.id, status)
            except Exception:
                logger.warning("浏览器私信推送连接失败 | account_id=%s", account.id)


def mark_visible(account, session_id, endpoint, peer_id, message_id):
    digest = endpoint_hash(endpoint)
    key = account.owner_user_id, account.id, session_id, digest, peer_id
    with SessionLocal() as db:
        table = InboxPushSubscription
        newer = table.seen_message_id < message_id
        # A lower message id in another dialog still needs a temporary marker.
        matched = db.query(table).filter_by(
            owner_user_id=account.owner_user_id, account_id=account.id, session_id=session_id,
            endpoint_hash=digest,
        ).update({"seen_peer_id": case((newer, peer_id), else_=table.seen_peer_id),
                  "seen_message_id": case((newer, message_id), else_=table.seen_message_id)},
                 synchronize_session=False)
        db.commit()
        if matched:
            _recent_views.mark(key, message_id)
