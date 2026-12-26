"""Store the two articles and prompt messages, never an entire provider request."""
import re

from auth.tenant import current_tenant_user_id
from db.database import SessionLocal
from db.models import AiRewriteHistory
from utils.redaction import redact_sensitive_text


def _text(value):
    if not isinstance(value, str):
        return ""
    return re.sub(r"\bsk-[a-zA-Z0-9_-]{16,}", "<hidden>", redact_sensitive_text(value))


def _prompt_calls(calls):
    return [
        {
            "stage": call["stage"],
            "model": _text(call.get("model")),
            "selected": call.get("selected") is True,
            "messages": [
                {"role": msg["role"], "content": _text(msg.get("content"))}
                for msg in call.get("messages") or []
                if isinstance(msg, dict) and msg.get("role") in ("system", "user", "assistant", "developer")
            ],
        }
        for call in calls or []
        if isinstance(call, dict) and call.get("stage") in ("analysis", "rewrite")
    ]


def save_rewrite_history(*, owner_user_id, task_name, source_kind, provider, model, mode,
                         status, original_text, input_text, rewritten_text, calls):
    # Background workers may have no bound tenant. Never infer ownership from
    # titles, task IDs, the first user, or the last user to visit the UI.
    if not owner_user_id or current_tenant_user_id() not in (None, owner_user_id):
        raise PermissionError("无法确认改写记录归属")
    record = AiRewriteHistory(
        owner_user_id=owner_user_id, task_name=_text(task_name), source_kind=source_kind,
        provider=_text(provider), model=_text(model), mode=mode, status=status,
        original_text=_text(original_text), input_text=_text(input_text),
        rewritten_text=_text(rewritten_text), calls=_prompt_calls(calls),
    )
    with SessionLocal.begin() as db:
        db.add(record)
        db.flush()
        return record.id
