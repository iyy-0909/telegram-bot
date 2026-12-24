from datetime import datetime, timedelta

from sqlalchemy.exc import IntegrityError

from auth.access import PLAN_PAID, dump_feature_keys_json, plan_feature_keys, utc_datetime_text
from db.crud_users import AccessConflict, lock_access_changes
from db.database import SessionLocal
from db.models import PlanRequest, UserAccount


def serialize(row):
    return {
        "id": row.id,
        "kind": "renew" if row.previous_plan == PLAN_PAID else "upgrade",
        "days": row.days,
        "status": row.status,
        "created_at": utc_datetime_text(row.created_at),
        "reviewed_at": utc_datetime_text(row.reviewed_at),
        "previous_expiry": utc_datetime_text(row.previous_expiry),
        "granted_until": utc_datetime_text(row.granted_until),
        "reason": row.reason,
    }


def my_requests(user_id):
    with SessionLocal() as db:
        rows = db.query(PlanRequest).filter(
            PlanRequest.owner_user_id == user_id,
        ).order_by(PlanRequest.id.desc()).limit(20)
        return [serialize(row) for row in rows]


def admin_requests():
    with SessionLocal() as db:
        db.info["review_plans"] = True
        rows = db.query(PlanRequest, UserAccount.username).join(
            UserAccount, UserAccount.id == PlanRequest.owner_user_id,
        ).order_by((PlanRequest.status == "pending").desc(), PlanRequest.id.desc())
        return [
            {**serialize(row), "username": username, "user_id": row.owner_user_id,
             "reviewer_id": row.reviewer_id}
            for row, username in rows
        ]


def create_request(user_id, days):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        user = db.query(UserAccount).filter_by(id=user_id).with_for_update().first()
        if not user or user.role != "user" or user.status != "active":
            raise AccessConflict("当前账号无法申请付费版")
        if user.plan_tier == PLAN_PAID and user.access_expires_at is None:
            raise AccessConflict("付费版已永久有效，无需续期")
        row = PlanRequest(
            owner_user_id=user.id, days=days, previous_plan=user.plan_tier,
            previous_expiry=user.access_expires_at,
        )
        db.add(row)
        try:
            db.flush()
        except IntegrityError as exc:
            raise AccessConflict("已有待审核申请，请刷新查看进度") from exc
        return serialize(row)


def decide_request(request_id, action, actor_id, reason=""):
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        if action in ("approved", "rejected"):
            db.info["review_plans"] = True
        query = db.query(PlanRequest).filter_by(id=request_id)
        if action == "cancelled":
            query = query.filter_by(owner_user_id=actor_id)
        row = query.with_for_update().first()
        if not row or row.status != "pending":
            raise AccessConflict("申请不存在或已处理，请刷新列表")
        now = datetime.utcnow()
        if action == "approved":
            user = db.query(UserAccount).filter_by(id=row.owner_user_id).with_for_update().first()
            if not user or user.role != "user" or user.status != "active":
                raise AccessConflict("账号不存在或已停用，不能开通")
            if (user.plan_tier, user.access_expires_at) != (row.previous_plan, row.previous_expiry):
                raise AccessConflict("账号版本或期限已变更，请拒绝旧申请并让用户重新提交")
            # Only unused paid time carries over; a permanent free plan has no paid balance.
            start = now
            if row.previous_plan == PLAN_PAID:
                if row.previous_expiry is None:
                    raise AccessConflict("付费版已永久有效，无需续期")
                start = max(now, row.previous_expiry)
            row.granted_until = start + timedelta(days=row.days)
            user.plan_tier = PLAN_PAID
            user.feature_keys_json = dump_feature_keys_json(plan_feature_keys(PLAN_PAID))
            user.access_expires_at = row.granted_until
            user.updated_at = now
        elif action == "rejected":
            if not reason.strip():
                raise ValueError("请填写拒绝原因")
            row.reason = reason.strip()
        elif action != "cancelled":
            raise ValueError("不支持的审核操作")
        row.status = action
        row.reviewed_at = now
        row.reviewer_id = None if action == "cancelled" else actor_id
        db.flush()
        return serialize(row)
