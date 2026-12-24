import asyncio
import ast
import hashlib
import json
from datetime import datetime

from auth.tenant import current_tenant_user_id
from bot.channel_utils import channel_identifier_key
from db.database import SessionLocal
from db.models import (
    Account,
    BotAccount,
    CloneTask,
    ListenerTask,
    BulkReplaceJob,
    BulkReplaceJobItem,
    CloneSendEvent,
    ListenerSendEvent,
    MyChannel,
)
from bot.bot_sender import (
    BotApiError,
    bot_delete_message,
    bot_edit_message_caption,
    bot_edit_message_text,
    request_post,
)
from bot.logger import logger
from utils.redaction import redact_sensitive_text


SOURCE_MODELS = {
    "clone": CloneSendEvent,
    "listener": ListenerSendEvent,
}
ACTION_REPLACE = "replace"
ACTION_DELETE_MESSAGE = "delete_message"


def normalize_action_type(value):
    return ACTION_DELETE_MESSAGE if value == ACTION_DELETE_MESSAGE else ACTION_REPLACE


def normalize_key(value):
    return channel_identifier_key(str(value or ""))


def channel_keys(channel):
    keys = {
        normalize_key(channel.username),
        normalize_key(channel.chat_id),
    }
    return {item for item in keys if item}


def record_target_keys(record):
    keys = {
        normalize_key(getattr(record, "target", "")),
        normalize_key(getattr(record, "target_chat_id", "")),
    }
    return {item for item in keys if item}


def extract_edit_text(record):
    text = getattr(record, "text", "") or ""
    caption = getattr(record, "caption", "") or ""

    if text:
        return "text", text

    if caption:
        return "caption", caption

    return "", ""


def replace_text(original, old_text, new_text):
    return (original or "").replace(old_text, new_text)


def serialize_channel_ids(channel_ids):
    return json.dumps(channel_ids or [], ensure_ascii=False)


def get_selected_channels(db, channel_ids):
    ids = []
    for item in channel_ids or []:
        try:
            ids.append(int(item))
        except (TypeError, ValueError):
            continue

    if not ids:
        return []

    owner = current_tenant_user_id()
    if owner is None:
        raise PermissionError("缺少批量操作所属用户")
    return db.query(MyChannel).filter(
        MyChannel.id.in_(ids), MyChannel.owner_user_id == owner,
    ).all()


def record_matches_channels(record, channel_key_set):
    return bool(record_target_keys(record) & channel_key_set)


def build_preview_item(record, source_type, channel, old_text, new_text, action_type=ACTION_REPLACE):
    action_type = normalize_action_type(action_type)
    content_type, original_text = extract_edit_text(record)
    target_message_id = getattr(record, "target_message_id", None)
    target_chat_id = (
        getattr(record, "target_chat_id", "")
        or getattr(record, "target", "")
        or getattr(channel, "chat_id", "")
        or getattr(channel, "username", "")
    )
    bot_id = getattr(record, "bot_id", None) or getattr(channel, "bot_id", None)
    can_edit = True
    reason = ""

    if not channel or channel.status == "disabled":
        can_edit = False
        reason = "频道不存在或已停用"
    elif normalize_key(target_chat_id) not in channel_keys(channel):
        can_edit = False
        reason = "消息目标与所选频道不一致"
    elif not target_chat_id:
        can_edit = False
        reason = "缺少 target_chat_id"
    elif not target_message_id:
        can_edit = False
        reason = "缺少 target_message_id"
    elif not content_type or not original_text:
        can_edit = False
        reason = "本地记录未保存文本或 caption，无法安全替换"
    elif old_text not in original_text:
        can_edit = False
        reason = "本地记录未命中旧内容"
    elif not bot_id:
        can_edit = False
        reason = "缺少发送 Bot"

    snapshot = [
        record.owner_user_id, source_type, record.id, getattr(channel, "id", None), target_chat_id,
        target_message_id, bot_id, content_type, original_text, action_type, old_text, new_text,
    ]
    return {
        "preview_id": hashlib.sha256(json.dumps(snapshot).encode()).hexdigest(),
        "record_id": record.id,
        "source_type": source_type,
        "action_type": action_type,
        "target_chat_id": target_chat_id,
        "target_message_id": target_message_id,
        "channel_id": channel.id if channel else None,
        "channel_title": (
            getattr(channel, "title", "")
            or getattr(channel, "username", "")
            or getattr(channel, "chat_id", "")
            or getattr(record, "target", "")
        ),
        "message_type": content_type or getattr(record, "message_type", "") or "",
        "original_text": original_text,
        "replaced_text": (
            ""
            if action_type == ACTION_DELETE_MESSAGE
            else replace_text(original_text, old_text, new_text)
        ),
        "action_label": "删除整条内容" if action_type == ACTION_DELETE_MESSAGE else "替换内容",
        "created_at": str(getattr(record, "created_at", "") or ""),
        "can_edit": can_edit,
        "reason": reason,
        "bot_id": bot_id,
    }


def source_types_for_filter(source_type):
    if source_type in SOURCE_MODELS:
        return [source_type]
    return list(SOURCE_MODELS.keys())


def preview_bulk_replace(
    *,
    channel_ids,
    old_text,
    new_text,
    message_type="all",
    source_type="all",
    start_time=None,
    end_time=None,
    limit=500,
    action_type=ACTION_REPLACE,
):
    action_type = normalize_action_type(action_type)
    old_text = old_text or ""
    if not old_text:
        raise ValueError("old_text 不能为空")

    try:
        limit = max(1, min(int(limit or 500), 5000))
    except (TypeError, ValueError):
        limit = 500

    db = SessionLocal()

    try:
        channels = get_selected_channels(db, channel_ids)
        channel_key_set = set()
        channel_by_key = {}

        for channel in channels:
            for key in channel_keys(channel):
                channel_key_set.add(key)
                channel_by_key[key] = channel

        if not channel_key_set:
            return {
                "total": 0,
                "items": [],
                "unavailable_count": 0,
                "message": "未选择有效频道",
            }

        items = []
        unavailable_count = 0

        for current_source_type in source_types_for_filter(source_type):
            model = SOURCE_MODELS[current_source_type]
            query = db.query(model).filter_by(owner_user_id=current_tenant_user_id()).order_by(model.id.desc())

            if start_time:
                query = query.filter(model.created_at >= start_time)

            if end_time:
                query = query.filter(model.created_at <= end_time)

            for record in query.limit(limit).all():
                matching_keys = record_target_keys(record) & channel_key_set
                if not matching_keys:
                    continue

                destination = getattr(record, "target_chat_id", "") or getattr(record, "target", "")
                channel = channel_by_key.get(normalize_key(destination)) or channel_by_key[sorted(matching_keys)[0]]
                content_type, original_text = extract_edit_text(record)

                if message_type in ["text", "caption"] and content_type != message_type:
                    continue

                if not original_text or old_text not in original_text:
                    if not original_text:
                        unavailable_count += 1
                    continue

                items.append(
                    build_preview_item(
                        record,
                        current_source_type,
                        channel,
                        old_text,
                        new_text,
                        action_type,
                    )
                )

                if len(items) >= limit:
                    break

            if len(items) >= limit:
                break

        return {
            "total": len(items),
            "items": items,
            "unavailable_count": unavailable_count,
        }

    finally:
        db.close()


def parse_retry_after(error):
    try:
        payload = ast.literal_eval(str(error))
        parameters = payload.get("parameters") or {}
        retry_after = parameters.get("retry_after")
        return int(retry_after) if retry_after else None
    except Exception:
        return None


def error_text(error):
    return redact_sensitive_text(error)[:1000]


def get_record(db, source_type, record_id):
    model = SOURCE_MODELS.get(source_type)
    if not model:
        return None
    try:
        record_id = int(record_id)
    except (TypeError, ValueError):
        return None
    return db.query(model).filter_by(id=record_id, owner_user_id=current_tenant_user_id()).first()


def get_bot_for_record(db, record, channel):
    owner = current_tenant_user_id()
    if not owner or record.owner_user_id != owner or channel.owner_user_id != owner:
        return None
    # A stale reference would otherwise fail at flush, after a Telegram edit.
    task_model = ListenerTask if isinstance(record, ListenerSendEvent) else CloneTask
    for model, value in ((task_model, record.task_id), (Account, getattr(record, "account_id", None))):
        if value and not db.query(model.id).filter_by(id=value, owner_user_id=owner).first():
            return None
    bot_id = record.bot_id or channel.bot_id
    if not bot_id:
        return None
    return db.query(BotAccount).filter_by(id=bot_id, owner_user_id=owner, enabled=True).first()


async def check_edit_permission(bot, chat_id):
    try:
        me = await asyncio.to_thread(request_post, bot.token, "getMe", {}, None)
        bot_user_id = (me.get("result") or {}).get("id")
        member_result = await asyncio.to_thread(
            request_post,
            bot.token,
            "getChatMember",
            {
                "chat_id": chat_id,
                "user_id": bot_user_id,
            },
            None,
        )
        member = member_result.get("result") or {}
        status = member.get("status")
        is_admin = status in ["administrator", "creator"]
        can_edit = bool(member.get("can_edit_messages") or status == "creator")

        if not is_admin:
            return False, "Bot 不是频道管理员"

        if not can_edit:
            return False, "Bot 缺少编辑消息权限"

        return True, ""

    except Exception as e:
        return False, error_text(e)


async def check_delete_permission(bot, chat_id):
    try:
        me = await asyncio.to_thread(request_post, bot.token, "getMe", {}, None)
        bot_user_id = (me.get("result") or {}).get("id")
        member_result = await asyncio.to_thread(
            request_post,
            bot.token,
            "getChatMember",
            {
                "chat_id": chat_id,
                "user_id": bot_user_id,
            },
            None,
        )
        member = member_result.get("result") or {}
        status = member.get("status")
        is_admin = status in ["administrator", "creator"]
        can_delete = bool(member.get("can_delete_messages") or status == "creator")

        if not is_admin:
            return False, "Bot 不是频道管理员"

        if not can_delete:
            return False, "Bot 缺少删除消息权限"

        return True, ""

    except Exception as e:
        return False, error_text(e)


async def execute_bulk_replace(
    *,
    records,
    old_text,
    new_text,
    channel_ids=None,
    message_type="all",
    source_type="all",
    dry_run=False,
    action_type=ACTION_REPLACE,
):
    action_type = normalize_action_type(action_type)
    old_text = old_text or ""
    if not old_text:
        raise ValueError("old_text 不能为空")

    db = SessionLocal()

    try:
        if not current_tenant_user_id():
            raise PermissionError("缺少批量操作所属用户")
        job = BulkReplaceJob(
            old_text=old_text,
            new_text=new_text or "",
            channel_ids=serialize_channel_ids(channel_ids or []),
            message_type=message_type or "all",
            source_type=source_type or "all",
            status="running",
            total_count=len(records or []),
            created_at=datetime.utcnow(),
            updated_at=datetime.utcnow(),
        )
        db.add(job)
        db.commit()
        db.refresh(job)

        channel_map = {
            channel.id: channel
            for channel in get_selected_channels(db, channel_ids or [])
        }
        permission_cache = {}
        destinations = set()

        for record_ref in records or []:
            current_source_type = record_ref.get("source_type")
            source_record_id = record_ref.get("record_id") or record_ref.get("source_record_id")
            record = get_record(db, current_source_type, source_record_id)

            if not record:
                item = BulkReplaceJobItem(
                    job_id=job.id,
                    source_type=current_source_type or "",
                    source_record_id=int(source_record_id or 0),
                    status="failed",
                    error_message="发送记录不存在",
                    created_at=datetime.utcnow(),
                    updated_at=datetime.utcnow(),
                )
                db.add(item)
                job.failed_count += 1
                db.commit()
                continue

            channel = None
            if record_ref.get("channel_id"):
                channel = channel_map.get(int(record_ref["channel_id"]))

            content_type, original_text = extract_edit_text(record)
            target_chat_id = (
                getattr(record, "target_chat_id", "")
                or getattr(record, "target", "")
                or getattr(channel, "chat_id", "")
                or getattr(channel, "username", "")
            )
            target_message_id = getattr(record, "target_message_id", None)
            replaced_text = (
                ""
                if action_type == ACTION_DELETE_MESSAGE
                else replace_text(original_text, old_text, new_text or "")
            )
            item = BulkReplaceJobItem(
                job_id=job.id,
                source_type=current_source_type or "",
                source_record_id=record.id,
                target_chat_id=target_chat_id or "",
                target_message_id=target_message_id,
                message_type=content_type or "",
                original_text=original_text or "",
                replaced_text=replaced_text or "",
                status="running",
                created_at=datetime.utcnow(),
                updated_at=datetime.utcnow(),
            )
            db.add(item)
            db.commit()
            db.refresh(item)

            try:
                if not channel or current_source_type not in source_types_for_filter(source_type):
                    raise ValueError("记录不属于所选范围，请重新扫描")
                db.refresh(channel)
                db.refresh(record)
                current = build_preview_item(
                    record, current_source_type, channel, old_text, new_text, action_type,
                )
                if not current["can_edit"]:
                    raise ValueError(current["reason"])
                if (record_ref.get("preview_id") != current["preview_id"]
                        or original_text != current["original_text"]
                        or target_chat_id != current["target_chat_id"]
                        or target_message_id != current["target_message_id"]
                        or (message_type in ("text", "caption") and message_type != content_type)):
                    raise ValueError("预览已失效，请重新扫描")
                destination = (channel.id, target_message_id)
                if destination in destinations:
                    raise ValueError("重复选择同一条消息")
                destinations.add(destination)
                if not target_chat_id or not target_message_id:
                    raise ValueError("缺少 target_chat_id 或 target_message_id")

                if not content_type or not original_text:
                    raise ValueError("本地记录未保存文本或 caption")

                if old_text not in original_text:
                    item.status = "skipped"
                    item.error_message = "当前记录已不再包含旧内容"
                    job.skipped_count += 1
                    db.commit()
                    continue

                bot = get_bot_for_record(db, record, channel)
                if not bot or not bot.enabled:
                    raise ValueError("缺少可用 Bot")

                if action_type == ACTION_DELETE_MESSAGE:
                    permission_key = ("delete", bot.id, target_chat_id)
                    if permission_key not in permission_cache:
                        permission_cache[permission_key] = await check_delete_permission(
                            bot,
                            target_chat_id,
                        )

                    has_delete_permission, delete_reason = permission_cache[permission_key]
                    if not has_delete_permission:
                        raise ValueError(delete_reason or "Bot 无删除权限")

                    if dry_run:
                        item.status = "skipped"
                        item.error_message = "dry_run 未执行 Telegram 删除"
                        job.skipped_count += 1
                        db.commit()
                        continue

                    await bot_delete_message(
                        bot.token,
                        target_chat_id,
                        target_message_id,
                    )

                    if content_type == "text":
                        record.text = ""
                    else:
                        record.caption = ""

                    item.status = "success"
                    item.error_message = ""
                    item.updated_at = datetime.utcnow()
                    job.success_count += 1
                    db.commit()
                    await asyncio.sleep(0.8)
                    continue

                permission_key = (bot.id, target_chat_id)
                if permission_key not in permission_cache:
                    permission_cache[permission_key] = await check_edit_permission(
                        bot,
                        target_chat_id,
                    )

                has_permission, reason = permission_cache[permission_key]
                if not has_permission:
                    raise ValueError(reason or "Bot 无编辑权限")

                if dry_run:
                    item.status = "skipped"
                    item.error_message = "dry_run 未执行 Telegram 编辑"
                    job.skipped_count += 1
                    db.commit()
                    continue

                try:
                    if content_type == "text":
                        await bot_edit_message_text(
                            bot.token,
                            target_chat_id,
                            target_message_id,
                            replaced_text,
                        )
                    else:
                        await bot_edit_message_caption(
                            bot.token,
                            target_chat_id,
                            target_message_id,
                            replaced_text,
                        )
                except BotApiError as e:
                    retry_after = parse_retry_after(e)
                    if retry_after:
                        await asyncio.sleep(min(retry_after, 60))
                        if content_type == "text":
                            await bot_edit_message_text(
                                bot.token,
                                target_chat_id,
                                target_message_id,
                                replaced_text,
                            )
                        else:
                            await bot_edit_message_caption(
                                bot.token,
                                target_chat_id,
                                target_message_id,
                                replaced_text,
                            )
                    elif "message is not modified" in str(e).lower():
                        item.status = "skipped"
                        item.error_message = "Telegram 返回：消息未变化"
                        job.skipped_count += 1
                        db.commit()
                        continue
                    else:
                        raise

                if content_type == "text":
                    record.text = replaced_text
                else:
                    record.caption = replaced_text

                item.status = "success"
                item.error_message = ""
                item.updated_at = datetime.utcnow()
                job.success_count += 1
                db.commit()
                await asyncio.sleep(0.8)

            except Exception as e:
                item.status = "failed"
                safe_error = error_text(e)
                item.error_message = safe_error
                item.updated_at = datetime.utcnow()
                job.failed_count += 1
                db.commit()
                logger.warning(
                    f"批量替换单条失败 | job_id={job.id} | "
                    f"source={current_source_type}:{source_record_id} | {safe_error}"
                )

        job.status = ("partial" if job.success_count else "failed") if job.failed_count else "done"
        job.updated_at = datetime.utcnow()
        db.commit()
        db.refresh(job)

        return job_to_dict(job, include_items=True, db=db)

    finally:
        db.close()


def job_item_to_dict(item):
    return {
        "id": item.id,
        "job_id": item.job_id,
        "source_type": item.source_type,
        "source_record_id": item.source_record_id,
        "target_chat_id": item.target_chat_id,
        "target_message_id": item.target_message_id,
        "message_type": item.message_type,
        "original_text": item.original_text,
        "replaced_text": item.replaced_text,
        "status": item.status,
        "error_message": redact_sensitive_text(item.error_message),
        "created_at": str(item.created_at) if item.created_at else "",
        "updated_at": str(item.updated_at) if item.updated_at else "",
    }


def job_to_dict(job, include_items=False, db=None):
    status = job.status
    if status == "done" and job.failed_count:
        status = "partial" if job.success_count else "failed"
    data = {
        "id": job.id,
        "old_text": job.old_text,
        "new_text": job.new_text,
        "channel_ids": job.channel_ids,
        "message_type": job.message_type,
        "source_type": job.source_type,
        "status": status,
        "total_count": job.total_count,
        "success_count": job.success_count,
        "failed_count": job.failed_count,
        "skipped_count": job.skipped_count,
        "created_by": job.created_by,
        "created_at": str(job.created_at) if job.created_at else "",
        "updated_at": str(job.updated_at) if job.updated_at else "",
    }

    if include_items and db is not None:
        items = (
            db.query(BulkReplaceJobItem)
            .filter(BulkReplaceJobItem.job_id == job.id)
            .order_by(BulkReplaceJobItem.id.asc())
            .all()
        )
        data["items"] = [job_item_to_dict(item) for item in items]

    return data
