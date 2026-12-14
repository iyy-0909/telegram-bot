"""Shared per-destination delivery evidence for catch-up and health checks."""

from sqlalchemy import or_

from bot.channel_utils import channel_identifier_key
from db.models import ListenerSendEvent, ListenerSentMessage


def delivery_key(target, message_id, group_id):
    return channel_identifier_key(target), ("album", str(group_id)) if group_id else ("single", message_id)


def delivery_evidence(db, task, items):
    ids = {item["source_message_id"] for item in items}
    groups = {str(item["grouped_id"]) for item in items if item.get("grouped_id")}
    outcomes = {}
    if not ids:
        return outcomes
    for model, task_field, target in (
        (ListenerSendEvent, ListenerSendEvent.task_id, ListenerSendEvent.target),
        (ListenerSentMessage, ListenerSentMessage.listener_task_id, ListenerSentMessage.target_channel),
    ):
        is_event = model is ListenerSendEvent
        fields = [target, model.source_message_id, model.grouped_id]
        if is_event:
            fields.extend([model.event_type, model.target_message_url])
        query = db.query(*fields).filter(
            task_field == task.id,
            model.owner_user_id == task.owner_user_id,
            or_(model.source_message_id.in_(ids), model.grouped_id.in_(groups)),
        )
        if is_event:
            query = query.filter(ListenerSendEvent.source_channel == task.source_channel)
        if task.created_at:
            query = query.filter(model.created_at >= task.created_at)
        for destination, mid, gid, *detail in query.order_by(model.id):
            if not destination:
                continue
            key = delivery_key(destination, mid, gid)
            if outcomes.get(key, (None,))[0] == "success":
                continue
            outcomes[key] = tuple(detail) if is_event else ("success", "")
    return outcomes


def delivery_state(outcomes, target, item):
    return outcomes.get(delivery_key(target, item["source_message_id"], item.get("grouped_id")), ("missing", ""))


HANDLED = {"success", "filtered", "empty", "deduped"}
