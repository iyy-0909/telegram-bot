"""Paged management views. The legacy list and selector APIs remain independent."""
from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, text

from db.channel_activity import activity_fields
from db.channel_reads import collection_rows
from db.crud_managed_channels import require_owner

from db.crud_managed_channels import enrich_channels
from db.crud_my_channels import channel_bots, get_channel_collections, my_channel_to_dict
from db.database import SessionLocal
from db.models import MyChannel
from db.search_utils import build_channel_search_terms


class ChannelPageQuery(BaseModel):
    compact: bool = False
    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=50)
    disabled: bool = False
    order: Literal["id", "recent"] = "id"
    keyword: str = Field(default="", max_length=512)
    group_name: str = ""
    status: Literal["", "enabled", "pending", "error"] = ""
    problem: bool = False
    collection_status: Literal["", "已收录", "审核中", "未收录"] = ""
    managed_account_id: Optional[int] = None
    managed_role: Literal["", "creator", "administrator"] = ""


def _matches(item, terms):
    fields = ("id", "title", "username", "chat_id", "group_name", "bot_name", "bot_username",
              "bot_link", "creator_username", "status", "delivery_status", "collection_status", "remark")
    values = [str(item[key] or "") for key in fields]
    labels = {"enabled": "正常 已启用", "disabled": "已禁用 已停用", "error": "错误 异常",
              "pending": "待处理 待审核", "unknown": "未知", "normal": "正常", "failed": "失败",
              "success": "成功", "running": "运行中", "stopped": "已停止"}
    values.extend(labels.get(item[key], "") for key in ("status", "delivery_status"))
    for bot in item["collected_bots"]:
        values.extend(str(bot.get(key) or "") for key in ("username", "account_username", "telegram_user_id"))
        if not bot.get("username"):
            values.append(f"系统 #{bot['search_bot_id']}")
    text = " ".join(values).casefold()
    return any(term.casefold() in text for term in terms)


def _page_number(filters, total):
    return min(filters.page, max(1, (total + filters.page_size - 1) // filters.page_size))


def channel_page(filters, account_manager):
    # Derived filters (collection/role/search) must match across all pages.
    # For normal browsing only materialize the requested SQL slice.
    if filters.compact:
        return _compact_page(filters, account_manager)
    terms = build_channel_search_terms(filters.keyword)
    derived = terms or filters.collection_status or filters.managed_account_id is not None or filters.managed_role
    with SessionLocal() as db:
        tab = db.query(MyChannel).filter(
            MyChannel.status == "disabled" if filters.disabled else
            or_(MyChannel.status != "disabled", MyChannel.status.is_(None))
        )
        groups = tab.with_entities(MyChannel.group_name, func.count(MyChannel.id)).group_by(MyChannel.group_name).all()
        query = tab
        if filters.group_name:
            query = query.filter(func.trim(MyChannel.group_name) == filters.group_name.strip())
        if filters.status:
            query = query.filter(MyChannel.status == filters.status)
        if filters.problem:
            query = query.filter(or_(MyChannel.status == "error", MyChannel.last_error != ""))
        if filters.order == "recent":
            query = query.order_by(func.coalesce(MyChannel.last_content_at, MyChannel.updated_at,
                                                 MyChannel.last_check_at).desc())
        query = query.order_by(MyChannel.id.desc())
        if not derived:
            total = (query.order_by(None).count() if filters.status or filters.problem or filters.group_name
                     else sum(count for _, count in groups))
            page = _page_number(filters, total)
            query = query.offset((page - 1) * filters.page_size).limit(filters.page_size)
        channels = query.all()

    collections = get_channel_collections([c.id for c in channels])
    bots = channel_bots(channels)
    items = enrich_channels(channels, [
        {**my_channel_to_dict(c, bots=bots), **collections[c.id]} for c in channels
    ], account_id=filters.managed_account_id, role=filters.managed_role, account_manager=account_manager)
    if derived:
        if filters.collection_status:
            items = [item for item in items if item["collection_status"] == filters.collection_status]
        if terms:
            items = [item for item in items if _matches(item, terms)]
        total = len(items)
        page = _page_number(filters, total)
        start = (page - 1) * filters.page_size
        items = items[start:start + filters.page_size]
    return {"items": items, "total": total, "page": page, "page_size": filters.page_size,
            "groups": sorted({name.strip() for name, _ in groups if name and name.strip()})}


def _compact_page(filters, account_manager):
    """Read only the table columns. SQL fragments below are constants, never request text."""
    terms = build_channel_search_terms(filters.keyword)
    managed = filters.managed_account_id is not None or bool(filters.managed_role)
    derived = bool(terms or filters.collection_status or managed)
    tab = "c.status='disabled'" if filters.disabled else "(c.status IS NULL OR c.status!='disabled')"
    base = "c.owner_user_id=:owner AND " + tab
    params = {"owner": require_owner()}
    where = base
    if filters.group_name:
        where += " AND trim(c.group_name)=:grp"
        params["grp"] = filters.group_name.strip()
    if filters.status:
        where += " AND c.status=:status"
        params["status"] = filters.status
    if filters.problem:
        where += " AND (c.status='error' OR c.last_error!='')"
    order = "coalesce(c.last_content_at,c.updated_at,c.last_check_at) DESC," if filters.order == "recent" else ""
    with SessionLocal() as db:
        groups = db.execute(text(f"""SELECT c.group_name,count(*) FROM my_channels c
            WHERE {base} GROUP BY c.group_name"""), params).all()
        limit = ""
        if not derived:
            total = sum(n for _, n in groups) if where == base else db.scalar(
                text(f"SELECT count(*) FROM my_channels c WHERE {where}"), params)
            page = _page_number(filters, total)
            params.update(size=filters.page_size, start=(page - 1) * filters.page_size)
            limit = "LIMIT :size OFFSET :start"
        rows = db.execute(text(f"""
            SELECT c.id,c.owner_user_id,c.title,c.username,c.chat_id,c.group_name,c.status,c.remark,c.bot_id,
                   c.delivery_status,b.name bot_name,b.username bot_username,b.bot_link,
                   s.member_count,s.creator_username,s.can_view_member_count,s.can_view_creator,
                   s.updated_at,s.last_content_at,s.last_check_at
            FROM my_channels c
            JOIN channel_statistics s ON s.id=c.id AND s.owner_user_id=c.owner_user_id
            LEFT JOIN bot_accounts b ON b.id=c.bot_id AND b.owner_user_id=c.owner_user_id
            WHERE {where} ORDER BY {order} c.id DESC {limit}
        """), params).all()
        collections = collection_rows(db, [r.id for r in rows])
    items = []
    for row in rows:
        item = dict(row._mapping)
        item.update(collections[row.id])
        item.update(activity_fields(datetime.fromisoformat(row.last_content_at) if row.last_content_at else None))
        items.append(item)
    if managed:
        items = enrich_channels(rows, items, account_id=filters.managed_account_id,
                                role=filters.managed_role, account_manager=account_manager)
    if derived:
        if filters.collection_status:
            items = [item for item in items if item["collection_status"] == filters.collection_status]
        if terms:
            items = [item for item in items if _matches(item, terms)]
        total = len(items)
        page = _page_number(filters, total)
        start = (page - 1) * filters.page_size
        items = items[start:start + filters.page_size]
    for item in items:
        for key in ("owner_user_id", "delivery_status", "managed_accounts", "managed_accounts_status"):
            item.pop(key, None)
        item["can_view_creator"] = bool(item["can_view_creator"])
        item["can_view_member_count"] = bool(item["can_view_member_count"])
    return {"items": items, "total": total, "page": page, "page_size": filters.page_size,
            "groups": sorted({name.strip() for name, _ in groups if name and name.strip()})}
