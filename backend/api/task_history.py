"""Read-only, scoped execution history for both task pages."""
from datetime import date, datetime, time, timedelta, timezone
import re

from pydantic import BaseModel, Field
from sqlalchemy import String, and_, case, cast, func, or_

from bot.clone_send_events import event_to_dict as clone_event
from bot.listener_events import event_to_dict as listener_event
from db.database import SessionLocal
from db.models import CloneSendEvent, CloneTask, ListenerSendEvent, ListenerTask
from utils.redaction import redact_sensitive_data
from utils.time_utils import app_timezone


class HistoryQuery(BaseModel):
    task_id: int | None = Field(default=None, gt=0, le=2**63 - 1)
    keyword: str = Field(default="", max_length=120)
    event_type: str = Field(default="", max_length=40)
    day: date | None = Field(default=None, ge=date(1970, 1, 1), le=date(9999, 12, 30))
    page: int = Field(default=1, ge=1, le=1000000)
    limit: int = Field(default=20, ge=1, le=100)


def _matches(event, task, word, listener):
    fields = [
        event.time, event.target, event.source_message_url, event.target_message_url,
        event.grouped_id, event.event_type, event.status, event.message_type,
        event.bot_name, event.message, event.error, event.text, event.caption,
        task.name, task.source_channel,
        cast(event.task_id, String), cast(event.source_message_id, String),
        cast(event.target_message_id, String),
    ]
    if listener:
        fields.extend([event.task_name, event.source_channel])
    # Treat wildcard characters in channel usernames as literal text.
    link = re.fullmatch(r"(?i)(?:https?://)?(?:www\.)?(?:t\.me|telegram\.me)/(?:s/)?@?(\w+)/?", word)
    term = link[1] if link else (word[1:] if word.startswith("@") and len(word) > 1 else word)
    return or_(*(column.icontains(term, autoescape=True) for column in fields))


def query_history(filters: HistoryQuery, *, listener: bool):
    word = filters.keyword.strip()
    kind = filters.event_type.strip()
    result = {"events": [], "page": filters.page, "limit": filters.limit, "total": 0}
    if not (filters.task_id or word or kind or filters.day):
        return result

    event, task = (ListenerSendEvent, ListenerTask) if listener else (CloneSendEvent, CloneTask)
    task_match = and_(event.task_id == task.id, event.owner_user_id == task.owner_user_id)
    conditions = []
    if filters.task_id:
        conditions.append(event.task_id == filters.task_id)
    if kind:
        conditions.append(func.coalesce(func.nullif(event.event_type, ""), event.status) == kind)
    if filters.day:
        start = datetime.combine(filters.day, time.min, tzinfo=app_timezone())
        stop = start + timedelta(days=1)
        conditions.extend([event.created_at >= start.astimezone(timezone.utc).replace(tzinfo=None),
                           event.created_at < stop.astimezone(timezone.utc).replace(tzinfo=None)])
    if word:
        conditions.append(_matches(event, task, word, listener))

    # Group album receipts before pagination. Separate owners, targets and sources,
    # and retain unrelated events that have no message or album identifier.
    album = func.nullif(event.grouped_id, "")
    identity = [event.owner_user_id, event.task_id, event.target, album,
                case((album.is_(None), event.source_message_id)),
                case((and_(album.is_(None), event.source_message_id.is_(None)), event.id))]
    if listener:
        identity.append(event.source_channel)
    order = (event.created_at.desc(), event.id.desc())
    with SessionLocal() as db:
        matches = db.query(
            event.id, event.created_at,
            func.row_number().over(partition_by=identity, order_by=order).label("position"),
        )
        if word:
            matches = matches.outerjoin(task, task_match)
        ranked = matches.filter(*conditions).subquery()
        page = (
            db.query(ranked.c.id, func.count().over().label("total"))
            .filter(ranked.c.position == 1)
            .order_by(ranked.c.created_at.desc(), ranked.c.id.desc())
            .offset((filters.page - 1) * filters.limit).limit(filters.limit).subquery()
        )
        rows = (
            db.query(event, page.c.total, task.name, task.source_channel)
            .join(page, page.c.id == event.id).outerjoin(task, task_match)
            .order_by(*order)
        )
        for row, total, name, source in rows:
            item = listener_event(row) if listener else clone_event(row)
            item.update(id=row.id, task_name=item.get("task_name") or name or "",
                        source_channel=item.get("source_channel") or source or "")
            result["total"] = total
            result["events"].append(redact_sensitive_data(item))
    return result
