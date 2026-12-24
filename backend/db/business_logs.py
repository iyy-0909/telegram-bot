"""Expose only owned, structured events. Process logs have no reliable owner."""
from sqlalchemy import or_

from auth.tenant import current_tenant_user_id
from db.database import SessionLocal
from db.models import CloneSendEvent, ControlAckAlert, ListenerSendEvent
from utils.redaction import redact_sensitive_text


def recent_activity(limit, *, errors_only=False):
    if current_tenant_user_id() is None:
        return []
    limit = min(500, max(1, int(limit)))
    lines = []
    with SessionLocal() as db:
        for model, label in ((CloneSendEvent, "克隆"), (ListenerSendEvent, "监听")):
            query = db.query(model.created_at, model.task_id, model.status, model.error)
            if errors_only:
                query = query.filter(or_(model.error != "", model.status.in_(("failed", "error"))))
            for time, task_id, status, error in query.order_by(model.created_at.desc(), model.id.desc()).limit(limit):
                lines.append(f"{time} {label} #{task_id} {status} {error or ''}".rstrip())
        alert = ControlAckAlert
        query = db.query(alert.created_at, alert.level, alert.title)
        if errors_only:
            query = query.filter(alert.level.in_(("warning", "error", "critical")))
        for time, level, title in query.order_by(alert.created_at.desc(), alert.id.desc()).limit(limit):
            lines.append(f"{time} {level} {title}")
    return [redact_sensitive_text(line) for line in sorted(lines)[-limit:]]
