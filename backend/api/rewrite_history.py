"""Read-only comparison history for the signed-in AI settings owner."""
from datetime import timezone
from typing import Annotated

from fastapi import APIRouter, HTTPException, Path, Query, Response
from sqlalchemy import func

from auth.runtime_access import get_owner_runtime_access
from auth.tenant import current_tenant_user_id
from db.database import SessionLocal
from db.models import AiRewriteHistory as History

router = APIRouter(prefix="/api/ai/rewrite-history")


def _owner(db):
    owner = current_tenant_user_id()
    if not owner:
        raise HTTPException(401, "请先登录")
    if not get_owner_runtime_access(owner, "ai_settings", db=db).allowed:
        raise HTTPException(403, "当前账号没有查看 AI 改写记录的权限")
    return owner


def _summary(row):
    return {
        "id": row.id,
        "created_at": row.created_at.replace(tzinfo=timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z"),
        "task_name": row.task_name,
        "source_kind": row.source_kind,
        "provider": row.provider,
        "model": row.model,
        "mode": row.mode,
        "status": row.status,
        "excerpt": row.original_text[:100],
    }


@router.get("")
def list_history(response: Response, page: Annotated[int, Query(ge=1, le=2_147_483_647)] = 1,
                 page_size: Annotated[int, Query(ge=1, le=50)] = 10):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        owned = History.owner_user_id == _owner(db)
        total = db.query(func.count(History.id)).filter(owned).scalar()
        # Never materialize a page of full articles and multi-pass prompts.
        rows = db.query(
            History.id, History.created_at, History.task_name, History.source_kind,
            History.provider, History.model, History.mode, History.status,
            func.substr(History.original_text, 1, 100).label("original_text"),
        ).filter(owned).order_by(History.id.desc()).offset((page - 1) * page_size).limit(page_size)
        return {"items": [_summary(row) for row in rows], "total": total}


@router.get("/{record_id}")
def history_detail(response: Response, record_id: Annotated[int, Path(gt=0, le=2**63 - 1)]):
    response.headers["Cache-Control"] = "private, no-store"
    with SessionLocal() as db:
        record = db.query(History).filter_by(id=record_id, owner_user_id=_owner(db)).first()
        if record is None:
            raise HTTPException(404, "未找到这条改写记录")
        return {
            **_summary(record), "original_text": record.original_text, "input_text": record.input_text,
            "rewritten_text": record.rewritten_text, "calls": record.calls,
        }
