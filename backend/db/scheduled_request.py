"""Durable confirmation keys and opaque versions for scheduled posts."""
from datetime import datetime
from hashlib import sha256
import json

from sqlalchemy import Column, DateTime, Integer, String, UniqueConstraint

from db.database import Base


class ScheduledRequest(Base):
    """Retain the confirmation even after deletion. Never persist a second copy of the draft."""

    __tablename__ = "scheduled_requests"
    __table_args__ = (UniqueConstraint("owner_user_id", "request_id"),)

    id = Column(Integer, primary_key=True)
    owner_user_id = Column(Integer, nullable=False, index=True)
    request_id = Column(String(32), nullable=False)
    fingerprint = Column(String(64), nullable=False)
    task_id = Column(Integer, nullable=False)
    task_created_at = Column(DateTime, nullable=False)
    created_at = Column(DateTime, default=datetime.utcnow, nullable=False)


def digest(*values):
    return sha256(json.dumps(values, sort_keys=True, default=str).encode()).hexdigest()


def bot_binding(bot):
    # A replacement credential can change the sending identity without changing
    # the local id, display name or updated_at. Expose only the opaque version.
    return digest("bot", bot.owner_user_id, bot.id, bot.created_at, bot.username, (bot.token or "").strip())


def target_binding(channel, bot, target):
    return digest("target", channel.id, channel.created_at, target, bot_binding(bot))


def revision(task):
    return digest("task", task.owner_user_id, task.id, task.created_at, task.updated_at, task.status)
