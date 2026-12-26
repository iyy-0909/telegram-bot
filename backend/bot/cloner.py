import asyncio
import json
from datetime import datetime
from math import ceil
from types import SimpleNamespace

from auth.access import FREE_PLAN_TASK_OVERRIDES, plan_content_processing_enabled
from auth.runtime_access import evaluate_user_runtime_access
from auth.tenant import tenant_scope
from bot.send_queue import send_queue, wait_or_stop
from bot.runtime_queue import runtime_queue_state
from accounts.manager import account_manager
from db.crud_clone import effective_clone_limit, update_clone_progress, update_clone_task
from db.crud_bot import normalize_target_channel
from bot.channel_utils import channel_identifier_key
from bot.clone_send_events import (
    PendingDelivery, add_clone_send_event, delivered_targets,
    latest_delivered_source_id, pending_delivery_message,
)
from bot.clone_scan import iter_clone_groups
from bot.date_holiday_filter import find_date_or_holiday
from db.channel_overview import disabled_target_keys
from db.crud_sent import (
    is_message_sent,
    is_album_sent,
    mark_message_sent,
)
from bot.content_processor import (
    compose_content_templates_html,
    get_message_text,
    process_content_async,
)
from bot.entity_formatter import (
    format_prepared_text,
    html_to_plain_text,
    restore_source_links_as_html,
)
from bot.message_links import album_source_ids, build_message_url, resolve_range_source, validate_message_range
from bot.handlers import reload_handlers
from bot.listener_catchup import check_latest_content_consistency
from bot.sender import (
    has_downloadable_media,
    prepare_single_message,
    prepare_album,
    cleanup_prepared,
)

from bot.bot_distributor import send_prepared_by_bot
from bot.logger import logger
from bot.notifier import notify_error, notify_task_event
from bot.video_policy import send_with_video_refresh, video_pending, video_enabled
from bot.media_policy import filter_task_media, is_empty_caption, media_filter_enabled, scan_task_media
from db.crud_listener import sync_clone_task_to_listener_tasks
from db.crud_my_channels import update_my_channel_clone_status
from db.database import SessionLocal
from db.models import CloneSendEvent, CloneTask, SentMessage, UserAccount
from utils.redaction import redact_sensitive_text


def get_targets(task):
    """解析多个目标频道"""
    try:
        targets = json.loads(task.target_channels or "[]")

        if not isinstance(targets, list):
            return []

        return [
            normalize_target_channel(target)
            for target in targets
            if normalize_target_channel(target)
        ]

    except Exception:
        return []


def _apply_runtime_content_policy(task, user):
    """Apply the owner's current plan without trusting persisted task fields."""
    role = str(getattr(user, "role", "") or "").strip().lower()
    content_processing_enabled = role == "admin" or plan_content_processing_enabled(
        getattr(user, "plan_tier", None)
    )
    setattr(task, "_runtime_content_processing_enabled", content_processing_enabled)
    if not content_processing_enabled:
        for field, value in FREE_PLAN_TASK_OVERRIDES.items():
            if hasattr(task, field):
                setattr(task, field, value)
    return task


def _clone_content_policy_signature(task):
    # A date match is rechecked against the source at send time. Toggling it
    # must not invalidate cleaned text or cause a fallback to the raw caption.
    return (
        bool(getattr(task, "_runtime_content_processing_enabled", True)),
        *(getattr(task, field, None) for field in FREE_PLAN_TASK_OVERRIDES
          if field not in {"filter_dates_holidays", "filter_chat_screenshot", "video_watermark"}),
    )


def _clone_route_signature(task):
    return (
        getattr(task, "owner_user_id", None),
        getattr(task, "account_id", None),
        str(getattr(task, "source_channel", "") or ""),
    )


def _passthrough_task_view(task):
    """Build a detached view that cannot apply paid filters or templates."""
    values = {
        key: value
        for key, value in vars(task).items()
        if key != "_sa_instance_state"
    }
    view = SimpleNamespace(**values)
    for field, value in FREE_PLAN_TASK_OVERRIDES.items():
        if hasattr(view, field):
            setattr(view, field, value)
    view._runtime_content_processing_enabled = False
    return view


def load_current_clone_runtime_task(task, *, persist_stop=True):
    """Load a fresh task and owner snapshot and enforce runtime access.

    A running worker may refresh targets, bot selection and delay settings, but
    it must never reuse messages already fetched from a different source route.
    """
    if not isinstance(task, CloneTask):
        # Production workers always pass CloneTask ORM objects. Lightweight
        # test doubles remain compatible with focused sender tests.
        return task

    task_id = getattr(task, "id", None)
    if task_id is None:
        return None

    expected_route = _clone_route_signature(task)
    db = SessionLocal()
    try:
        row = (
            db.query(CloneTask, UserAccount)
            .outerjoin(UserAccount, UserAccount.id == CloneTask.owner_user_id)
            .filter(CloneTask.id == int(task_id))
            .first()
        )
    except Exception as exc:
        logger.error(
            "failed to refresh clone task; stale worker rejected | "
            f"task_id={task_id} | error={redact_sensitive_text(exc)}"
        )
        return None
    finally:
        db.close()

    if not row:
        return None

    current_task, user = row
    if _clone_route_signature(current_task) != expected_route:
        logger.warning(
            "clone source route changed; stale worker rejected | "
            f"task_id={task_id}"
        )
        return None

    if not bool(getattr(current_task, "enabled", False)):
        return None
    if str(getattr(current_task, "status", "") or "") in {
        "paused",
        "stopped",
        "error",
    }:
        return None

    access = evaluate_user_runtime_access(user, "clone_tasks")
    if not access.allowed:
        if persist_stop:
            update_clone_task(current_task.id, {"status": "stopped"})
        logger.warning(
            "clone task blocked by fresh runtime access | "
            f"task_id={current_task.id} | reason={access.reason}"
        )
        return None

    return _apply_runtime_content_policy(current_task, user)


def _passthrough_content_result(raw_text, *, policy_signature=None):
    return {
        "blocked": False,
        "text": raw_text,
        "_runtime_raw_text": raw_text,
        "_runtime_passthrough": True,
        "_runtime_policy_signature": policy_signature,
    }


def _clone_date_filter(task, raw_text, album_messages=None):
    if not getattr(task, "filter_dates_holidays", False):
        return None
    # The outgoing caption uses only the first text, but the entire album is one post.
    texts = (get_message_text(m) for m in album_messages) if album_messages else (raw_text,)
    for text in texts:
        keyword = find_date_or_holiday(text)
        if keyword:
            return {
                "blocked": True, "reason": "date_or_holiday", "text": raw_text,
                "filter_keyword": keyword, "filter_detail": f"命中日期或节日“{keyword}”",
            }
    return None


async def process_clone_content(raw_text, task, *, album_messages=None, has_media=None):
    blocked = _clone_date_filter(task, raw_text, album_messages)
    if blocked:
        return blocked

    with tenant_scope(
        getattr(task, "owner_user_id", None),
        is_admin=False,
    ):
        if has_media is None:
            return await process_content_async(raw_text, task)
        return await process_content_async(raw_text, task, has_media=has_media)


async def process_current_clone_content(raw_text, task, *, album_messages=None, has_media=None):
    """Process content against fresh policy and revalidate after awaited AI."""
    current_task = load_current_clone_runtime_task(task, persist_stop=True)
    if current_task is None:
        return None, None

    signature = _clone_content_policy_signature(current_task)
    if not bool(
        getattr(current_task, "_runtime_content_processing_enabled", True)
    ):
        return current_task, _passthrough_content_result(
            raw_text,
            policy_signature=signature,
        )

    result = await process_clone_content(
        raw_text, current_task, album_messages=album_messages, has_media=has_media,
    )

    refreshed_task = load_current_clone_runtime_task(
        current_task,
        persist_stop=True,
    )
    if refreshed_task is None:
        return None, None

    refreshed_signature = _clone_content_policy_signature(refreshed_task)
    if refreshed_signature != signature:
        logger.warning(
            "clone content policy changed during processing; using original content | "
            f"task_id={refreshed_task.id}"
        )
        return refreshed_task, _passthrough_content_result(
            raw_text,
            policy_signature=refreshed_signature,
        )

    result = dict(result or {})
    result["_runtime_raw_text"] = raw_text
    result["_runtime_passthrough"] = False
    result["_runtime_policy_signature"] = signature
    return refreshed_task, result


def get_album_text(messages):
    """Get the first non-empty text from album messages."""
    for message in messages:
        text = get_message_text(message)

        if text:
            return text

    return ""


def should_stop(stop_event):
    """判断是否收到停止信号"""
    return bool(stop_event and stop_event.is_set())


def build_processed_text_payload(result):
    if not result.get("parse_mode"):
        payload = {
            "text": result.get("text") or "",
            "plain_text": result.get("text") or "",
        }
    else:
        payload = {
            "text": result.get("text") or "",
            "plain_text": result.get("plain_text") or result.get("text") or "",
            "parse_mode": result.get("parse_mode"),
            "html_text": result.get("html_text") or result.get("text") or "",
            "format_level": result.get("format_level") or "template_html",
            "kept_entities_count": 0,
            "dropped_entities_count": 0,
        }

    for key in (
        "_protect_caption",
        "_link_source_text",
        "content_html",
        "template_head_html",
        "template_body_html",
        "template_footer_html",
        "footer_leading_blank_line",
        "_runtime_raw_text",
        "_runtime_passthrough",
        "_runtime_policy_signature",
    ):
        if key in result:
            payload[key] = result.get(key)
    return payload


def _record_clone_content_filter(task, targets, mid, group, reason):
    for target in targets:
        add_clone_send_event(
            task_id=task.id, target=target, source_message_id=mid, grouped_id=group,
            source_message_url=build_message_url(task.source_channel, mid),
            target_message_url="", event_type="filtered", status="filtered", message=reason,
        )


def _record_clone_media_filter(task, target, payload, source_message_id, grouped_id):
    add_clone_send_event(
        task_id=task.id,
        target=target,
        source_message_id=source_message_id,
        grouped_id=grouped_id,
        source_message_url=build_message_url(task.source_channel, source_message_id),
        target_message_url="",
        target_chat_id=target,
        message_type="caption" if payload.get("files") else "text",
        text="",
        caption=payload.get("text") or "",
        bot_id=getattr(task, "bot_id", None),
        event_type="filtered",
        status="filtered",
        message=payload.get("_media_filter_message") or "图片已过滤",
    )


def describe_clone_content_filter(result, *, album=False):
    detail = result.get("filter_detail") or ""

    if detail:
        prefix = "克隆跳过：相册消息被过滤" if album else "克隆跳过：消息被过滤"
        return f"{prefix}：{detail}"

    if result.get("reason") == "empty_after_process":
        return "克隆跳过：相册内容处理后为空" if album else "克隆跳过：内容处理后为空"

    return "克隆跳过：相册关键词过滤" if album else "克隆跳过：关键词过滤"


def mark_stopped(task_id):
    update_clone_task(task_id, {"status": "stopped"})
    logger.warning(f"克隆任务已停止 | task_id={task_id}")


def build_clone_limit_waiting_meta(task, targets, next_item, wait_seconds):
    messages = next_item.get("messages") or []
    source_message_id = None

    if messages:
        source_message_id = max(message.id for message in messages)

    return {
        "source_type": "clone",
        "task_id": task.id,
        "task_name": task.name,
        "source_channel": task.source_channel,
        "target_channel": ", ".join(targets),
        "source_message_id": source_message_id,
        "grouped_id": next_item.get("grouped_id"),
        "message_type": next_item.get("type") or "",
        "reason": "克隆任务限流等待中",
        "estimated_send_remaining_seconds": wait_seconds,
    }


def remaining_clone_interval(task, *, now=None):
    """Only restore the gap after a completed item, not a partially sent batch."""
    if not task.last_message_id:
        return 0
    with SessionLocal() as db:
        completed = db.query(SentMessage.created_at).filter_by(
            owner_user_id=task.owner_user_id, task_id=task.id,
            source_message_id=task.last_message_id,
        ).order_by(SentMessage.created_at.desc()).first()
        if not completed or not completed.created_at:
            return 0
        # Keyword skips advance the cursor without a cooldown. The event cache
        # is bounded, so keep the durable receipt as fallback after eviction.
        statuses = {status for status, in db.query(CloneSendEvent.status).filter_by(
            owner_user_id=task.owner_user_id, task_id=task.id,
            source_message_id=task.last_message_id,
        )}
        if statuses == {"filtered"}:
            return 0
    elapsed = max(0, ((now or datetime.utcnow()) - completed.created_at).total_seconds())
    return max(0, ceil(max(int(task.single_delay or 1), 1) - elapsed))


async def wait_clone_limit_for_next_item(task, targets, next_item, wait_seconds, stop_event=None):
    if not next_item or wait_seconds <= 0:
        return False

    queue_item_id = runtime_queue_state.add_waiting(
        build_clone_limit_waiting_meta(
            task,
            targets,
            next_item,
            wait_seconds,
        )
    )

    try:
        return await wait_or_stop(wait_seconds, stop_event)
    finally:
        runtime_queue_state.remove_waiting(queue_item_id)


async def enter_listener_after_clone(task):
    if not getattr(task, "enable_listener", False):
        return {"consistent": False, "message": "未启用克隆后监听"}
    check_result = await check_latest_content_consistency(task)
    current = load_current_clone_runtime_task(task, persist_stop=True)
    if current is None:
        return {"consistent": False, "cancelled": True}
    if not getattr(current, "enable_listener", False):
        return {"consistent": False, "message": "已关闭克隆后监听"}
    if set(get_targets(current)) != set(get_targets(task)):
        check_result = {"consistent": False, "message": "核对期间目标频道发生变化，请重新核对"}

    if not check_result.get("consistent"):
        logger.warning(
            f"克隆完成但最新内容未确认一致，暂不进入监听 | "
            f"task_id={task.id} | result={check_result}"
        )
        await notify_error(
            title="克隆完成但未转入监听", task_id=task.id,
            detail=check_result.get("message") or "未能确认所有目标已处理最新内容",
        )
        return check_result

    latest_task = update_clone_task(task.id, {"status": "done"})
    if not latest_task:
        return {"consistent": False, "cancelled": True}
    sync_result = sync_clone_task_to_listener_tasks(latest_task)
    if not sync_result.get("ok"):
        await notify_error(
            title="克隆后同步监听失败", task_id=task.id,
            detail=sync_result.get("message") or "同步监听配置失败",
        )
        return {**check_result, "listener_sync": sync_result}
    reload_handlers()

    logger.info(
        f"克隆完成并已同步监听配置 | task_id={task.id} | "
        f"listener_sync={sync_result}"
    )

    return {
        **check_result,
        "listener_sync": sync_result,
    }


def get_clone_message_range(task):
    start_url = getattr(task, "start_message_url", "") or ""
    end_url = getattr(task, "end_message_url", "") or ""

    if not (start_url.strip() or end_url.strip()):
        return None, None
    return validate_message_range(
        task.source_channel, start_url, end_url, owner_user_id=getattr(task, "owner_user_id", None),
    )


def _refresh_clone_send_state(task, state):
    current_task = load_current_clone_runtime_task(task, persist_stop=True)
    if current_task is None:
        return None

    current_signature = _clone_content_policy_signature(current_task)
    expected_signature = state.get("policy_signature")
    if (
        expected_signature is not None
        and current_signature != expected_signature
    ):
        state["passthrough"] = True
        logger.warning(
            "clone content policy changed before send; using original content | "
            f"task_id={getattr(current_task, 'id', None)}"
        )
    if not bool(
        getattr(current_task, "_runtime_content_processing_enabled", True)
    ):
        state["passthrough"] = True

    state["policy_signature"] = current_signature
    state["task"] = current_task
    return current_task


def _build_clone_target_payload(
    prepared,
    source_payload,
    text,
    task,
    target,
    *,
    raw_text,
    passthrough,
):
    target_prepared = dict(prepared)
    format_task = _passthrough_task_view(task) if passthrough else task

    if passthrough:
        target_formatted_text = format_prepared_text(
            source_payload,
            raw_text,
            task=format_task,
            target=target,
        )
    elif isinstance(text, dict) and text.get("parse_mode"):
        target_formatted_text = dict(text)
        content_html = target_formatted_text.get("content_html")
        restored_html = restore_source_links_as_html(
            source_payload,
            content_html
            if content_html is not None
            else target_formatted_text.get("html_text")
            or target_formatted_text.get("text")
            or "",
            task=task,
            target=target,
            cleaned_text=target_formatted_text.get("_link_source_text"),
        )
        restored_html = compose_content_templates_html(
            target_formatted_text,
            restored_html,
        )
        target_formatted_text["text"] = restored_html
        target_formatted_text["html_text"] = restored_html
        target_formatted_text["plain_text"] = html_to_plain_text(restored_html)
    else:
        processed_text = (
            text.get("text") or ""
            if isinstance(text, dict)
            else text
        )
        target_formatted_text = format_prepared_text(
            source_payload,
            processed_text,
            task=task,
            target=target,
        )

    target_send_text = target_formatted_text.get("text") or ""
    if not passthrough and isinstance(text, dict) and text.get("_protect_caption"):
        target_prepared["_protect_caption"] = True
    target_prepared["text"] = target_send_text
    target_prepared["plain_text"] = target_formatted_text.get("plain_text", target_send_text)
    target_prepared["format_level"] = target_formatted_text.get("format_level")
    target_prepared["kept_entities_count"] = target_formatted_text.get(
        "kept_entities_count",
        0,
    )
    target_prepared["dropped_entities_count"] = target_formatted_text.get(
        "dropped_entities_count",
        0,
    )

    if target_formatted_text.get("entities"):
        target_prepared["entities"] = target_formatted_text.get("entities")
    else:
        target_prepared.pop("entities", None)

    if target_formatted_text.get("html_text"):
        target_prepared["html_text"] = target_formatted_text.get("html_text")
    else:
        target_prepared.pop("html_text", None)

    if target_formatted_text.get("parse_mode"):
        target_prepared["parse_mode"] = target_formatted_text.get("parse_mode")
    else:
        target_prepared.pop("parse_mode", None)

    return filter_task_media(target_prepared, task)


async def _send_clone_prepared_with_runtime_guard(
    target,
    target_prepared,
    *,
    task,
    state,
    source_payload,
    text,
    raw_text,
):
    """Final network-boundary guard, including waits inside SendQueue."""
    current_task = _refresh_clone_send_state(state.get("task") or task, state)
    if current_task is None:
        return False
    source_prepared = state.get("source_prepared") or target_prepared
    while await scan_task_media(source_prepared, current_task, include_video=False):
        current_task = _refresh_clone_send_state(current_task, state)
        if current_task is None:
            return False
    if isinstance(current_task, CloneTask) and target not in get_targets(current_task):
        logger.warning(
            "clone target removed before send; skipped | "
            f"task_id={current_task.id} | target={target}"
        )
        return False

    if channel_identifier_key(target) in disabled_target_keys("clone", current_task):
        return {"filtered": True, "disabled": True, "message": "频道已停用，跳过发送"}

    # The flag can be enabled while waiting in the global send queue.
    album = source_payload if isinstance(source_payload, (list, tuple)) else None
    blocked = _clone_date_filter(current_task, raw_text, album)
    if blocked:
        return {"filtered": True, "content_filter": describe_clone_content_filter(blocked, album=bool(album))}

    if video_pending(source_prepared, current_task):
        return {"filtered": True, "reprepare_video": True, "message": "视频设置已更新，重新处理"}

    actual_payload = _build_clone_target_payload(
        source_prepared,
        source_payload,
        text,
        current_task,
        target,
        raw_text=raw_text,
        passthrough=bool(state.get("passthrough")),
    )
    target_prepared.clear()
    target_prepared.update(actual_payload)
    if target_prepared.get("_media_filter_blocked"):
        return {"filtered": True, "message": target_prepared.get("_media_filter_message")}
    if (
        getattr(current_task, "selected_link_template_group_id", None)
        and not target_prepared.get("files")
        and not (target_prepared.get("plain_text") or "").strip()
    ):
        return {"filtered": True, "content_filter": "链接处理后无可发送内容"}
    # Only persist an intent after every cancellable queue wait and policy
    # check. It survives service cancellation and ambiguous network responses.
    if isinstance(current_task, CloneTask):
        try:
            intent = add_clone_send_event(
                task_id=current_task.id, expected_owner=current_task.owner_user_id,
                target=target, source_message_id=state["source_message_id"],
                grouped_id=state["grouped_id"], source_message_url=state["source_message_url"],
                target_message_url="", bot_id=current_task.bot_id,
                album_source_ids=album_source_ids(source_payload),
                event_type="unconfirmed", status="sending", durable=True,
                message="正在等待目标频道回执，中断后请先核对频道",
            )
        except PendingDelivery as exc:
            target_prepared["_pending_delivery"] = str(exc)
            return False
        if intent.get("status") == "cancelled":
            return False
        if intent.get("status") == "success":
            return {"target_message_ids": [intent["target_message_id"]], "already_delivered": True}

    state["dispatched"] = True
    try:
        with tenant_scope(getattr(current_task, "owner_user_id", None)):
            return await send_prepared_by_bot(
                target, target_prepared, bot_id=getattr(current_task, "bot_id", None),
            )
    except Exception as exc:
        # Once the request may have started the queue cannot safely repeat it.
        target_prepared["_last_error"] = "投递结果待核对。" + redact_sensitive_text(exc)
        target_prepared["_delivery_uncertain"] = True
        return False


def _store_delivery(task, target, state, payload, result, source_payload):
    """Retry only the local write. Never re-enter the network sender here."""
    if payload.get("_pending_delivery"):
        raise PendingDelivery(payload["_pending_delivery"])
    mid = state["source_message_id"]
    response = result if isinstance(result, dict) else {}
    ids = response.get("target_message_ids") or []
    if result and not ids:
        payload["_delivery_uncertain"] = True
        result = False
    uncertain = bool(payload.get("_delivery_uncertain"))
    status = "success" if result else ("unknown" if uncertain else "failed")
    caption = bool(payload.get("files"))
    text = payload.get("text") or ""
    if result:
        message = "Bot API 已成功发送到目标频道"
        if payload.get("_media_filter_message"):
            message += "；" + payload["_media_filter_message"]
    else:
        message = "投递结果待核对，已阻止自动重发" if uncertain else "Bot API 发送失败"
    for attempt in range(2):
        try:
            add_clone_send_event(
                task_id=task.id, expected_owner=getattr(task, "owner_user_id", None),
                target=target, source_message_id=mid, grouped_id=state["grouped_id"],
                source_message_url=state["source_message_url"],
                target_message_url=response.get("target_message_url") or "",
                album_source_ids=album_source_ids(source_payload),
                target_chat_id=target, target_message_id=ids[0] if ids else None,
                message_type="caption" if caption else "text",
                text="" if caption else text, caption=text if caption else "",
                bot_id=response.get("bot_id", getattr(task, "bot_id", None)),
                bot_name=response.get("bot_name") or "",
                event_type="unconfirmed" if status == "unknown" else status, status=status, durable=True,
                message=message, error="" if result else redact_sensitive_text(payload.get("_last_error") or message),
            )
            break
        except Exception as exc:
            logger.error("克隆回执保存失败 | task_id=%s | target=%s | source=%s | receipts=%s | %s",
                         task.id, target, mid, ids, redact_sensitive_text(exc))
            if attempt:
                raise PendingDelivery(
                    f"源消息 {mid} 到 {target} 的回执 {ids} 未能写入，请核对频道，已阻止自动重发"
                ) from exc
    if uncertain:
        raise PendingDelivery(f"源消息 {mid} 到 {target} 的投递结果待核对，已阻止自动重发")


async def send_to_targets(
    client,
    task,
    targets,
    source_message_id,
    grouped_id,
    message_type,
    source_payload,
    text,
    delay: int = 2,
    stop_event=None,
    skip_initial_delay=False,
    empty_album_reason=None,
):
    """
    发送到多个目标频道。

    每个目标独立发送，单个目标失败不影响其他目标。
    各目标分别记录结果，全部处理完成后才写入 sent_messages。
    """
    if isinstance(text, dict) and "_runtime_raw_text" in text:
        raw_text = text.get("_runtime_raw_text")
    elif message_type == "album":
        raw_text = get_album_text(source_payload)
    else:
        raw_text = getattr(source_payload, "message", None)
        if raw_text is None:
            raw_text = (
                text.get("plain_text") or text.get("text") or ""
                if isinstance(text, dict)
                else text or ""
            )
    if raw_text is None:
        raw_text = ""

    state = {
        "policy_signature": (
            text.get("_runtime_policy_signature")
            if isinstance(text, dict)
            else None
        ),
        "passthrough": bool(
            isinstance(text, dict) and text.get("_runtime_passthrough")
        ),
        "task": task,
        "source_message_id": source_message_id,
        "grouped_id": grouped_id,
        "source_message_url": build_message_url(task.source_channel, source_message_id),
    }
    current_task = _refresh_clone_send_state(task, state)
    if current_task is None:
        return False
    task = current_task
    if state["policy_signature"] is None:
        state["policy_signature"] = _clone_content_policy_signature(task)
    if isinstance(task, CloneTask):
        targets = get_targets(task)

    if not targets:
        logger.warning(f"目标频道为空 | task_id={task.id}")
        return False

    # 去重判断
    if message_type == "album":
        if is_album_sent(task.id, grouped_id):
            logger.warning(
                f"跳过重复相册 | task_id={task.id} | grouped_id={grouped_id}"
            )
            return False
    else:
        if is_message_sent(task.id, source_message_id):
            logger.warning(
                f"跳过重复消息 | task_id={task.id} | "
                f"source_message_id={source_message_id}"
            )
            return False

    prepared = None
    sent_count = 0
    failed_count = 0
    filtered_count = 0
    source_message_url = state["source_message_url"]

    try:
        if state["passthrough"]:
            send_text = raw_text
        elif isinstance(text, dict):
            send_text = text.get("text") or ""
        else:
            send_text = text or ""

        # Prepare media only once and reuse it for all targets.
        if message_type == "album":
            prepared = await prepare_album(source_payload, send_text)
        else:
            prepared = await prepare_single_message(source_payload, send_text)

        if not prepared or not prepared.get("ok"):
            logger.warning(
                f"消息准备失败，跳过 | task_id={task.id} | "
                f"source_message_id={source_message_id} | grouped_id={grouped_id}"
            )
            return False

        state["source_prepared"] = prepared

        # Media preparation can download for a long time. Refresh task, owner,
        # plan and targets immediately after that await.
        current_task = _refresh_clone_send_state(state.get("task") or task, state)
        if current_task is None:
            return False
        task = current_task
        targets = get_targets(task) if isinstance(task, CloneTask) else targets
        if not targets:
            logger.warning(f"目标频道为空 | task_id={task.id}")
            return False

        while await scan_task_media(prepared, task):
            task = _refresh_clone_send_state(task, state)
            if task is None:
                return False
        targets = get_targets(task) if isinstance(task, CloneTask) else targets
        if not targets:
            return False
        media_payload = filter_task_media(prepared, task)
        if empty_album_reason and not (media_payload["_media_removed_files"] or media_payload.get("_video_processed")):
            _record_clone_content_filter(task, targets, source_message_id, grouped_id, empty_album_reason)
            mark_message_sent(task.id, source_message_id, grouped_id)
            return "filtered"
        if media_payload.get("_media_filter_blocked"):
            mark_message_sent(
                task_id=task.id,
                source_message_id=source_message_id,
                grouped_id=grouped_id if message_type == "album" else None,
            )
            for target in targets:
                _record_clone_media_filter(
                    task, target, media_payload, source_message_id, grouped_id,
                )
            return "filtered"

        delivered = delivered_targets(task, source_message_id, grouped_id)
        scheduled_targets = set(targets)
        for index, target in enumerate(targets):
            target_label = "主目标" if index == 0 else "附加目标"
            target_prepared = media_payload

            try:
                if should_stop(stop_event):
                    logger.warning(
                        f"收到停止信号，停止发送剩余目标 | "
                        f"task_id={task.id} | source_message_id={source_message_id}"
                    )
                    break

                logger.info(
                    f"开始发送{target_label} | task_id={task.id} | "
                    f"target={target} | source_message_id={source_message_id}"
                )

                current_task = _refresh_clone_send_state(
                    state.get("task") or task,
                    state,
                )
                if current_task is None:
                    return False
                task = current_task
                latest_targets = (
                    get_targets(task)
                    if isinstance(task, CloneTask)
                    else targets
                )
                for latest_target in latest_targets:
                    if latest_target not in scheduled_targets:
                        targets.append(latest_target)
                        scheduled_targets.add(latest_target)
                if isinstance(task, CloneTask) and target not in latest_targets:
                    logger.info(
                        "clone target removed before queue; skipped | "
                        f"task_id={task.id} | target={target}"
                    )
                    continue

                if channel_identifier_key(target) in delivered:
                    sent_count += 1
                    continue
                target_prepared = _build_clone_target_payload(
                    prepared,
                    source_payload,
                    text,
                    task,
                    target,
                    raw_text=raw_text,
                    passthrough=bool(state.get("passthrough")),
                )

                state["dispatched"] = False
                send_result = await send_with_video_refresh(
                    send_queue, prepared,
                    _send_clone_prepared_with_runtime_guard,
                    target,
                    target_prepared,
                    task_id=task.id,
                    target=target,
                    target_delay=getattr(task, "target_delay", delay),
                    owner_user_id=getattr(task, "owner_user_id", None),
                    skip_initial_delay=skip_initial_delay and index == 0,
                    stop_event=stop_event,
                    task=task,
                    state=state,
                    source_payload=source_payload,
                    text=text,
                    raw_text=raw_text,
                    queue_meta={
                        "source_type": "clone",
                        "task_id": task.id,
                        "task_name": task.name,
                        "source_channel": task.source_channel,
                        "target_channel": target,
                        "source_message_id": source_message_id,
                        "grouped_id": grouped_id,
                        "message_type": target_prepared.get("type") or message_type,
                    },
                )

                if isinstance(send_result, dict) and send_result.get("filtered"):
                    filtered_count += 1
                    if send_result.get("content_filter"):
                        _record_clone_content_filter(
                            task, [target], source_message_id, grouped_id, send_result["content_filter"],
                        )
                        continue
                    if send_result.get("disabled"):
                        add_clone_send_event(
                            task_id=task.id, target=target, source_message_id=source_message_id,
                            grouped_id=grouped_id, source_message_url=source_message_url,
                            target_message_url="", event_type="disabled", status="disabled",
                            message=send_result["message"],
                        )
                        continue
                    _record_clone_media_filter(
                        task, target, target_prepared, source_message_id, grouped_id,
                    )
                    continue

                if not send_result and not state["dispatched"] and not target_prepared.get("_pending_delivery"):
                    if should_stop(stop_event) or _refresh_clone_send_state(task, state) is None:
                        return False

                # Record against the identity at dispatch, even if pause/stop
                # changed the task while the Bot API response was in flight.
                _store_delivery(
                    state.get("task") or task, target, state, target_prepared, send_result, source_payload,
                )
                if send_result:
                    sent_count += 1
                    delivered.add(channel_identifier_key(target))
                else:
                    failed_count += 1

                post_send_task = _refresh_clone_send_state(
                    state.get("task") or task,
                    state,
                )
                if post_send_task is None:
                    return False
                task = post_send_task
                if isinstance(task, CloneTask):
                    for latest_target in get_targets(task):
                        if latest_target not in scheduled_targets:
                            targets.append(latest_target)
                            scheduled_targets.add(latest_target)

            except PendingDelivery:
                raise
            except Exception as e:
                failed_count += 1
                safe_error = redact_sensitive_text(e)

                logger.exception(
                    f"发送{target_label}异常，继续其他目标 | task_id={task.id} | "
                    f"target={target} | source_message_id={source_message_id} | {safe_error}"
                )
                add_clone_send_event(
                    task_id=task.id,
                    target=target,
                    source_message_id=source_message_id,
                    grouped_id=grouped_id,
                    source_message_url=source_message_url,
                    target_message_url="",
                    target_chat_id=target,
                    message_type="caption" if target_prepared.get("files") else "text",
                    text=(target_prepared.get("text") or "") if not target_prepared.get("files") else "",
                    caption=(target_prepared.get("text") or "") if target_prepared.get("files") else "",
                    bot_id=getattr(task, "bot_id", None),
                    event_type="failed",
                    status="failed",
                    message="克隆发送异常",
                    error=safe_error,
                )

        if should_stop(stop_event) or failed_count or not (sent_count or filtered_count):
            logger.warning(
                f"克隆未全部投递 | task_id={task.id} | source_message_id={source_message_id} | "
                f"success={sent_count} | failed={failed_count}"
            )
            return False
        mark_message_sent(
            task_id=task.id,
            source_message_id=source_message_id,
            grouped_id=grouped_id if message_type == "album" else None,
        )
        return True if sent_count else "filtered"

    except PendingDelivery:
        raise
    except Exception as e:
        safe_error = redact_sensitive_text(e)
        logger.exception(
            f"send_to_targets 异常 | task_id={task.id} | "
            f"source_message_id={source_message_id} | grouped_id={grouped_id} | {safe_error}"
        )
        return False

    finally:
        if prepared:
            cleanup_prepared(prepared)


async def _process_clone_group(client, task, item, *, stop_event, first_send):
    messages = item["messages"]
    album = item["type"] == "album"
    mid, group = messages[-1].id, item.get("grouped_id")
    payload = messages if album else messages[0]
    if album:
        raw_text = get_album_text(messages)
        task, result = await process_current_clone_content(
            raw_text, task, album_messages=messages, has_media=True,
        )
    else:
        raw_text = get_message_text(payload)
        task, result = await process_current_clone_content(
            raw_text, task, has_media=has_downloadable_media(payload),
        )
    if task is None or should_stop(stop_event):
        return None
    targets = get_targets(task)
    if not targets:
        return False

    # A media policy can create a sendable post even with an empty caption.
    empty_album_reason = None
    if is_empty_caption(result, raw_text):
        if album and media_filter_enabled(task):
            empty_album_reason = describe_clone_content_filter(result, album=True)
        elif not album and video_enabled(task) and (
            getattr(payload, "video", None)
            or str(getattr(getattr(payload, "file", None), "mime_type", "")).startswith("video/")
        ):
            result = {**result, "blocked": False, "text": ""}
    if result.get("blocked") and not empty_album_reason:
        reason = describe_clone_content_filter(result, album=album)
        _record_clone_content_filter(task, targets, mid, group, reason)
        mark_message_sent(task.id, mid, group)
        return "filtered"
    return await send_to_targets(
        client, task, targets, mid, group, item["type"], payload,
        build_processed_text_payload(result), empty_album_reason=empty_album_reason,
        delay=task.target_delay, stop_event=stop_event, skip_initial_delay=first_send,
    )


async def clone_task(task, stop_event=None, *, restoring=False):
    """执行克隆任务"""

    if should_stop(stop_event):
        mark_stopped(task.id)
        return

    latest_task = load_current_clone_runtime_task(task, persist_stop=True)

    if latest_task is None:
        logger.warning(f"克隆任务启动前运行权限不可用 | task_id={task.id}")
        return
    task = latest_task

    client = account_manager.get_client(task.account_id)

    if not client:
        logger.info(
            f"克隆任务按需加载采集账号 | task_id={task.id} | account_id={task.account_id}"
        )
        loaded = await account_manager.load_account(task.account_id)
        client = account_manager.get_client(task.account_id) if loaded else None

        latest_task = load_current_clone_runtime_task(task, persist_stop=True)
        if latest_task is None:
            return
        task = latest_task

    if not client:
        message = (
            "克隆失败：账号不存在\n"
            f"任务ID：{task.id}\n"
            f"任务名称：{task.name}\n"
            f"账号ID：{task.account_id}"
        )

        logger.error(message)

        await notify_error(
            title="克隆任务失败：账号不存在",
            detail=message,
            task_id=task.id,
        )

        update_clone_task(task.id, {"status": "error"})
        return

    latest_task = load_current_clone_runtime_task(task, persist_stop=True)
    if latest_task is None:
        return
    task = latest_task
    targets = get_targets(task)

    if not targets:
        message = (
            "克隆失败：目标频道为空\n"
            f"任务ID：{task.id}\n"
            f"任务名称：{task.name}\n"
            f"源频道：{task.source_channel}"
        )

        logger.error(message)

        await notify_error(
            title="克隆任务失败：目标频道为空",
            detail=message,
            task_id=task.id,
        )

        update_clone_task(task.id, {"status": "error"})
        return

    if should_stop(stop_event):
        mark_stopped(task.id)
        return

    latest_task = load_current_clone_runtime_task(task, persist_stop=True)

    if latest_task is None:
        logger.warning(f"克隆任务启动前收到停止或权限状态 | task_id={task.id}")
        return
    task = latest_task

    update_clone_task(task.id, {"status": "running"})
    latest_task = load_current_clone_runtime_task(task, persist_stop=True)
    if latest_task is None:
        return
    task = latest_task
    targets = get_targets(task)

    logger.info(
        f"开始克隆 | task_id={task.id} | "
        f"{task.source_channel} -> {targets} | "
        f"last_message_id={task.last_message_id}"
    )

    await notify_task_event(
        title="克隆任务开始",
        task_id=task.id,
        task_name=task.name,
        detail=(
            f"源频道：{task.source_channel}\n"
            f"目标频道：{targets}\n"
            f"进度：{task.last_message_id}"
        ),
    )

    latest_task = load_current_clone_runtime_task(task, persist_stop=True)
    if latest_task is None:
        return
    task = latest_task
    targets = get_targets(task)

    try:
        start_message_id, end_message_id = get_clone_message_range(task)
        min_id = max(task.last_message_id or 0, (start_message_id or 1) - 1)
        max_id = end_message_id + 1 if end_message_id else 0
        limit = effective_clone_limit(task)
        used = int(getattr(task, "clone_delivered_count", 0) or 0)
        if isinstance(task, CloneTask):
            pending = pending_delivery_message(task)
            if pending:
                raise PendingDelivery(pending)
        recovery_only = bool(limit and used >= limit)
        if recovery_only:
            # A destination can have a committed receipt while the group marker
            # and cursor still lag. Finish only those groups, never a new one.
            recovery_end = latest_delivered_source_id(task) + 1
            max_id = min(max_id, recovery_end) if max_id else recovery_end

        logger.info(
            f"clone range | task_id={task.id} | min_id={min_id} | max_id={max_id} | "
            f"delivered={used} | limit={limit}"
        )
        wait_seconds = remaining_clone_interval(task) if restoring else 0
        first_send = True
        scanned = failures = 0
        first_failure = None
        skipped_for_limit = False
        source = await resolve_range_source(client, task)
        if should_stop(stop_event) or load_current_clone_runtime_task(task, persist_stop=True) is None:
            return

        async for item in iter_clone_groups(
            client, source, min_id=min_id, max_id=max_id,
            remaining=max(0, limit - used), stop_event=stop_event,
        ):
            if should_stop(stop_event):
                mark_stopped(task.id)
                return
            if wait_seconds and await wait_clone_limit_for_next_item(
                task, targets, item, wait_seconds, stop_event,
            ):
                mark_stopped(task.id)
                return
            wait_seconds = 0
            current = load_current_clone_runtime_task(task, persist_stop=True)
            if not current:
                return
            task = current
            targets = get_targets(task)
            used = max(used, int(getattr(task, "clone_delivered_count", 0) or 0))
            if not targets:
                logger.warning(f"目标频道为空 | task_id={task.id}")
                return

            scanned += 1
            mid, group = item["messages"][-1].id, item["grouped_id"]
            try:
                marked = is_album_sent(task.id, group) if group else is_message_sent(task.id, mid)
                if marked:
                    if not failures and not skipped_for_limit:
                        update_clone_progress(task.id, item["checkpoint"])
                    continue

                previous = delivered_targets(task, mid, group)
                if limit and used >= limit and not previous:
                    # An earlier start link can precede the last charged group.
                    # Leave that gap available if the operator raises the limit.
                    skipped_for_limit = True
                    continue
                if previous and all(channel_identifier_key(target) in previous for target in targets):
                    # The process stopped between the last receipt and group marker.
                    mark_message_sent(task.id, mid, group)
                    if not failures and not skipped_for_limit:
                        update_clone_progress(task.id, item["checkpoint"])
                    continue

                sent = await _process_clone_group(
                    client, task, item, stop_event=stop_event, first_send=first_send,
                )
                if should_stop(stop_event):
                    mark_stopped(task.id)
                    return
                current = load_current_clone_runtime_task(task, persist_stop=True)
                if current is None or sent is None:
                    return
                task = current
                targets = get_targets(task)
                if sent and sent != "filtered" and not previous:
                    used += 1
                used = max(used, int(getattr(task, "clone_delivered_count", 0) or 0))
                if sent != "filtered":
                    first_send = False
                    wait_seconds = max(int(task.single_delay or 1), 1)
                if sent:
                    if not failures and not skipped_for_limit:
                        update_clone_progress(task.id, item["checkpoint"])
                    if limit and used >= limit and not recovery_only:
                        break
                    continue
            except PendingDelivery:
                raise
            except Exception as exc:
                logger.exception(
                    "克隆单组处理失败 | task_id=%s | source=%s | %s",
                    task.id, mid, redact_sensitive_text(exc),
                )
            failures += 1
            first_failure = first_failure or mid
            # Do not spend the last slot past an incomplete earlier group.
            if limit:
                break

        if should_stop(stop_event):
            mark_stopped(task.id)
            return

        latest_task = load_current_clone_runtime_task(task, persist_stop=True)
        if latest_task is None:
            return
        task = latest_task
        targets = get_targets(task)

        if failures:
            update_clone_task(task.id, {"status": "error"})
            await notify_error(
                title="克隆任务存在未完成投递",
                detail=f"共 {failures} 条未完成，首条源消息 ID：{first_failure}。重新启动可重试未完成目标。",
                task_id=task.id,
            )
            return
        listener_result = await enter_listener_after_clone(task)

        if listener_result.get("cancelled"):
            return
        if not listener_result.get("consistent"):
            update_clone_task(task.id, {"status": "done"})

        if not scanned:
            await notify_task_event(
                title="克隆任务无新内容", task_id=task.id, task_name=task.name,
                detail=f"源频道：{task.source_channel}",
            )
            return

        latest_task = load_current_clone_runtime_task(task, persist_stop=False)
        if latest_task is not None:
            task = latest_task
            targets = get_targets(task)

        updated_channels = update_my_channel_clone_status(
            targets,
            task.source_channel,
            owner_user_id=getattr(task, "owner_user_id", None),
        )

        logger.info(f"克隆完成 | task_id={task.id}")
        logger.info(
            f"我的频道克隆状态已更新 | task_id={task.id} | "
            f"source={task.source_channel} | count={updated_channels}"
        )

        await notify_task_event(
            title="克隆任务完成",
            task_id=task.id,
            task_name=task.name,
            detail=f"源频道：{task.source_channel}",
        )

        return

    except PendingDelivery as exc:
        if load_current_clone_runtime_task(task, persist_stop=False) is not None:
            update_clone_task(task.id, {"status": "error"})
        await notify_error(
            title="克隆任务存在待核对投递，已阻止自动重发",
            detail=redact_sensitive_text(exc), task_id=task.id,
        )
        return

    except ValueError as e:
        safe_error = redact_sensitive_text(e)
        message = redact_sensitive_text(
            "克隆失败：源频道异常或链接范围错误\n"
            f"任务ID：{task.id}\n"
            f"任务名称：{task.name}\n"
            f"源频道：{task.source_channel}\n"
            f"错误：{safe_error}"
        )

        logger.error(message)

        await notify_error(
            title="克隆任务失败：源频道异常",
            detail=message,
            task_id=task.id,
        )

        update_clone_task(task.id, {"status": "error"})
        return

    except Exception as e:
        safe_error = redact_sensitive_text(e)
        message = redact_sensitive_text(
            "克隆任务异常\n"
            f"任务ID：{task.id}\n"
            f"任务名称：{task.name}\n"
            f"源频道：{task.source_channel}\n"
            f"错误：{safe_error}"
        )

        logger.exception(message)

        await notify_error(
            title="克隆任务异常",
            detail=message,
            task_id=task.id,
        )

        update_clone_task(task.id, {"status": "error"})
        return

