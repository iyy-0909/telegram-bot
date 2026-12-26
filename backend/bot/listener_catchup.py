import hashlib
import json

from sqlalchemy import func

from accounts.manager import account_manager
from bot.channel_utils import channel_identifier_key, is_same_channel_identifier
from bot.clone_scan import ALBUM_NEIGHBOURHOOD
from bot.clone_send_events import delivered_targets
from bot.listener_scan import next_cursor, page_boundary, read_cursor
from bot.listener_delivery import HANDLED, delivery_evidence, delivery_state
from db.channel_overview import disabled_target_keys
from bot.content_processor import get_message_text, process_content_async
from bot.logger import logger
from bot.sender import cleanup_prepared, prepare_album, prepare_single_message
from db.crud_bot import normalize_target_channel
from db.crud_listener import parse_target_channels
from db.database import SessionLocal
from db.models import ListenerSendEvent, ListenerSentMessage
from utils.redaction import redact_sensitive_text


MAX_AUTO_CATCHUP_ITEMS = 500


def normalize_compare_text(value: str) -> str:
    lines = [line.strip() for line in (value or "").splitlines()]
    lines = [line for line in lines if line]
    return "\n".join(lines).strip()


def get_target_message_text(message):
    return (
        getattr(message, "message", None)
        or getattr(message, "text", None)
        or ""
    )


def message_has_media(message) -> bool:
    return bool(getattr(message, "media", None))


async def ensure_client_connected(client):
    if hasattr(client, "is_connected") and not client.is_connected():
        await client.connect()


async def get_latest_message(client, channel):
    await ensure_client_connected(client)

    async for message in client.iter_messages(channel, limit=1):
        return message

    return None


async def get_latest_source_messages(client, channel):
    latest = await get_latest_message(client, channel)

    if not latest:
        return []

    grouped_id = getattr(latest, "grouped_id", None)

    if not grouped_id:
        return [latest]

    messages = []

    async for message in client.iter_messages(channel, limit=20):
        if getattr(message, "grouped_id", None) == grouped_id:
            messages.append(message)

    messages.sort(key=lambda item: item.id)
    return messages or [latest]


async def get_recent_source_content_items(client, channel, limit=1):
    await ensure_client_connected(client)

    limit = max(min(int(limit or 1), 100), 1)
    fetch_limit = max(limit * 20, 20)
    recent_messages = []
    groups = set()
    lookahead = ALBUM_NEIGHBOURHOOD

    async for message in client.iter_messages(channel, limit=fetch_limit):
        key = ("album", message.grouped_id) if getattr(message, "grouped_id", None) else ("single", message.id)
        if len(groups) >= limit:
            # A single post can sit between members of the oldest album.
            # Finish that album without adding any older content to the window.
            if not lookahead:
                break
            lookahead -= 1
            if key not in groups:
                continue
        groups.add(key)
        recent_messages.append(message)
        if len(groups) == limit and not any(getattr(m, "grouped_id", None)
                                            for m in recent_messages[-ALBUM_NEIGHBOURHOOD:]):
            break

    items = []
    seen_grouped_ids = set()

    for message in recent_messages:
        grouped_id = getattr(message, "grouped_id", None)

        if grouped_id:
            grouped_key = str(grouped_id)

            if grouped_key in seen_grouped_ids:
                continue

            seen_grouped_ids.add(grouped_key)
            messages = [
                item
                for item in recent_messages
                if getattr(item, "grouped_id", None) == grouped_id
            ]
            messages.sort(key=lambda item: item.id)
        else:
            messages = [message]

        items.append({
            "messages": messages,
            "source_message_id": max(item.id for item in messages),
            "grouped_id": grouped_id,
        })

        if len(items) >= limit:
            break

    items.sort(key=lambda item: item["source_message_id"])
    return items


async def get_source_content_items_after(client, channel, after_message_id=0, limit=MAX_AUTO_CATCHUP_ITEMS):
    await ensure_client_connected(client)

    after_message_id = max(int(after_message_id or 0), 0)
    # An extra item distinguishes a full final page from an unfinished
    # scan. Read a small overlap for albums with interleaved single posts.
    limit = max(1, min(int(limit or MAX_AUTO_CATCHUP_ITEMS), MAX_AUTO_CATCHUP_ITEMS + 1))
    groups = {}
    lookahead = None
    async for message in client.iter_messages(
        channel, min_id=after_message_id, limit=limit * 20, reverse=True,
    ):
        if message.id <= after_message_id:
            continue
        group_id = getattr(message, "grouped_id", None)
        key = ("album", str(group_id)) if group_id else ("single", message.id)
        if key in groups or len(groups) < limit:
            item = groups.setdefault(key, {"messages": [], "grouped_id": group_id})
            item["messages"].append(message)
            item["source_message_id"] = message.id
        if len(groups) == limit:
            if lookahead is None:
                recent = list(groups.values())[-ALBUM_NEIGHBOURHOOD:]
                lookahead = ALBUM_NEIGHBOURHOOD if any(i["grouped_id"] for i in recent) else 0
            if not lookahead:
                break
            lookahead -= 1
    return list(groups.values())


def target_lookup_keys(target):
    raw = str(target or "").strip()
    normalized = normalize_target_channel(raw)
    keys = {raw.lower(), normalized.lower()}
    return [key for key in keys if key]


def get_last_success_by_target(task_id, targets, task=None):
    db = SessionLocal()
    result = {}

    try:
        for target in targets:
            keys = target_lookup_keys(target)
            if not keys:
                result[target] = None
                continue

            query = (
                db.query(ListenerSendEvent)
                .filter(
                    ListenerSendEvent.task_id == task_id,
                    ListenerSendEvent.status == "success",
                    ListenerSendEvent.source_message_id.isnot(None),
                    func.lower(func.trim(ListenerSendEvent.target)).in_(keys),
                )
            )
            if task is not None:
                query = query.filter(
                    ListenerSendEvent.source_channel == task.source_channel,
                    ListenerSendEvent.owner_user_id == task.owner_user_id,
                    ListenerSendEvent.created_at >= task.created_at,
                )
            event = (
                query.order_by(
                    ListenerSendEvent.source_message_id.desc(),
                    ListenerSendEvent.id.desc(),
                )
                .first()
            )
            if task is not None:
                receipt = db.query(ListenerSentMessage).filter(
                    ListenerSentMessage.listener_task_id == task_id,
                    ListenerSentMessage.owner_user_id == task.owner_user_id,
                    ListenerSentMessage.created_at >= task.created_at,
                    func.lower(ListenerSentMessage.target_channel).in_(keys),
                ).order_by(ListenerSentMessage.source_message_id.desc()).first()
                if receipt and (not event or receipt.source_message_id > event.source_message_id):
                    event = receipt
            result[target] = event

        return result
    finally:
        db.close()


def build_target_states(task, targets, last_success_map):
    states = []

    for target in targets:
        event = last_success_map.get(target)
        states.append({
            "target": target,
            "last_source_message_id": getattr(event, "source_message_id", None),
            "last_grouped_id": getattr(event, "grouped_id", None),
            "last_target_message_url": getattr(event, "target_message_url", "") or "",
            "last_success_at": str(getattr(event, "created_at", "") or ""),
        })

    return states


def targets_needing_item(target_states, item, evidence):
    needed = []
    for state in target_states:
        target = state["target"]
        status, _ = delivery_state(evidence, target, item)
        if status in HANDLED:
            continue
        # Do not turn a new task into a historical clone. Earlier gaps need
        # evidence of a failed attempt or a prior successful delivery.
        first = state.get("first_source_message_id")
        if first and item["source_message_id"] < first and status == "missing":
            continue
        needed.append(target)
    return needed


async def build_listener_catchup_plan(task, limit=MAX_AUTO_CATCHUP_ITEMS, *, scan_cursor=""):
    if not getattr(task, "enabled", True):
        return {"ok": False, "message": "任务未启用，无法补齐", "items": [], "targets": []}
    client = account_manager.get_client(task.account_id)

    if not client:
        return {
            "ok": False,
            "message": f"监听账号不存在：account_id={task.account_id}",
            "targets": [],
            "items": [],
        }

    disabled = disabled_target_keys("listener", task, SessionLocal)
    targets = [t for t in parse_target_channels(task.target_channels)
               if channel_identifier_key(t) not in disabled]

    if not targets:
        return {
            "ok": False,
            "message": "没有可用目标频道，请检查频道是否已停用",
            "targets": [],
            "items": [],
        }

    limit = max(1, min(int(limit), MAX_AUTO_CATCHUP_ITEMS))
    last_success_map = get_last_success_by_target(task.id, targets, task)
    target_states = build_target_states(task, targets, last_success_map)
    # Look behind the high-water mark for unresolved holes. Keep the window
    # bounded even if the listener has been running for years.
    with SessionLocal() as db:
        for state in target_states:
            keys = target_lookup_keys(state["target"])
            if not state["last_source_message_id"]:
                continue
            recent = db.query(ListenerSentMessage.source_message_id).filter(
                ListenerSentMessage.listener_task_id == task.id,
                ListenerSentMessage.owner_user_id == task.owner_user_id,
                ListenerSentMessage.created_at >= task.created_at,
                func.lower(ListenerSentMessage.target_channel).in_(keys),
            ).order_by(ListenerSentMessage.source_message_id.desc()).limit(100).all()
            first = recent[-1][0] if recent else state["last_source_message_id"]
            # Leave room for new posts even when successful receipts are sparse.
            lower_bound = max(1, state["last_source_message_id"] - 250)
            failed = db.query(func.min(ListenerSendEvent.source_message_id)).filter(
                ListenerSendEvent.task_id == task.id,
                ListenerSendEvent.owner_user_id == task.owner_user_id,
                ListenerSendEvent.source_channel == task.source_channel,
                ListenerSendEvent.created_at >= task.created_at,
                ListenerSendEvent.event_type.in_(("failed", "error")),
                func.lower(ListenerSendEvent.target).in_(keys),
                ListenerSendEvent.source_message_id >= lower_bound,
            ).scalar()
            state["first_source_message_id"] = first
            state["scan_after"] = max(lower_bound, min(first, failed or first)) - 1
    known_last_ids = [
        int(state["scan_after"])
        for state in target_states
        if state.get("last_source_message_id")
    ]
    latest_first = not known_last_ids
    after_message_id = min(known_last_ids, default=0)
    if scan_cursor:
        after_message_id = read_cursor(scan_cursor, task, targets)
        if after_message_id is None or latest_first:
            return {"ok": False, "message": "检查进度已失效，请重新检查", "targets": [], "items": []}

    has_more = False
    scan_forward = not latest_first
    try:
        if len(known_last_ids) < len(target_states):
            # A new target must not expand a history scan to the beginning
            # of the channel, or hide older gaps for existing destinations.
            recent = await get_recent_source_content_items(client, task.source_channel, limit=100)
            if latest_first or not recent:
                # Without a recent boundary a second, inconsistent read
                # must not offer the channel history to a new destination.
                content_items = recent
                scan_forward = False
            else:
                floor = min(item["source_message_id"] for item in recent)
                for state in target_states:
                    if not state["last_source_message_id"]:
                        state["first_source_message_id"] = floor
                if not scan_cursor:
                    start = min((m.id for item in recent for m in item["messages"]), default=floor)
                    after_message_id = min(after_message_id, start - 1)
        if scan_forward:
            scanned = await get_source_content_items_after(
                client, task.source_channel, after_message_id=after_message_id,
                limit=MAX_AUTO_CATCHUP_ITEMS + 1,
            )
            content_items, has_more = page_boundary(scanned, MAX_AUTO_CATCHUP_ITEMS)
            content_items.sort(key=lambda item: item["source_message_id"])
    except Exception as e:
        safe_error = redact_sensitive_text(e)
        logger.warning(
            f"监听一键补齐计划失败：读取源频道异常 | "
            f"task_id={task.id} | source={task.source_channel} | {safe_error}"
        )
        return {
            "ok": False,
            "message": f"读取源频道失败：{safe_error}",
            "targets": target_states,
            "items": [],
        }

    pending_items = []
    with SessionLocal() as db:
        evidence = delivery_evidence(db, task, content_items)

    for item in content_items:
        source_message_id = item["source_message_id"]
        needed_targets = targets_needing_item(target_states, item, evidence)

        if not needed_targets:
            continue

        pending_items.append({
            "source_message_id": source_message_id,
            "grouped_id": str(item["grouped_id"]) if item.get("grouped_id") else None,
            "targets": needed_targets,
            "failed_targets": [t for t in needed_targets if delivery_state(evidence, t, item)[0] in {"failed", "error"}],
            "_messages": item["messages"],
            "_grouped_id": item.get("grouped_id"),
        })

    pending_items = pending_items[-limit:] if latest_first else pending_items[:limit]
    public_items = [
        {
            "source_message_id": item["source_message_id"],
            "grouped_id": item["grouped_id"],
            "targets": item["targets"],
            "failed_targets": item["failed_targets"],
        }
        for item in pending_items
    ]

    # Preview and submit are separate requests. Detect changes before queueing
    # rather than replacing the operator's selection with newly arrived posts.
    scanned_ids = [m.id for item in content_items for m in item["messages"]]
    if not scanned_ids:
        scanned_ids = [item["source_message_id"] for item in content_items]
    through = max(scanned_ids, default=None)
    snapshot = [task.owner_user_id, task.id, task.account_id, task.source_channel, getattr(task, "bot_id", None),
                scan_cursor, targets,
                latest_first, public_items, [
                    [(getattr(m, "id", None), str(getattr(m, "edit_date", ""))) for m in item["_messages"]]
                    for item in pending_items
                ]]
    return {
        "ok": True,
        "plan_id": hashlib.sha256(json.dumps(snapshot, sort_keys=True).encode()).hexdigest(),
        "selection_order": "latest" if latest_first else "earliest",
        "message": (
            f"检测到可补齐 {len(pending_items)} 条内容"
            if pending_items
            else ("本页没有待补内容，请继续检查" if has_more else "未检测到需要补齐的内容")
        ),
        "scan_cursor": scan_cursor,
        "next_cursor": next_cursor(task, targets, through) if has_more else "",
        "has_more": has_more,
        "scanned_from": min(scanned_ids, default=None),
        "scanned_through": through,
        "scan_count": len(scanned_ids),
        "task_id": task.id,
        "task_name": task.name,
        "source_channel": task.source_channel,
        "targets": target_states,
        "catchup_count": len(pending_items),
        "after_message_id": after_message_id,
        "limit": limit,
        "items": public_items,
        "_pending_items": pending_items,
    }


def select_catchup_items(plan, limit):
    if plan["selection_order"] == "latest":
        return plan["_pending_items"][-limit:]
    return plan["_pending_items"][:limit]


def compare_latest_content(source_text, source_has_media, target_text, target_has_media):
    if source_text != target_text:
        return False, "源频道和目标频道最新文本不一致"

    if source_has_media or target_has_media:
        return False, "最新内容包含媒体，无法仅通过文本安全判断一致"

    return True, "一致"


async def check_latest_content_consistency(task):
    """
    Check whether the latest source content matches the latest target content.

    Kept for API compatibility. The admin catchup flow no longer depends on
    this check before asking the user for a catchup count.
    """
    client = account_manager.get_client(task.account_id)

    if not client:
        return {
            "ok": False,
            "consistent": False,
            "message": f"监听账号不存在：account_id={task.account_id}",
            "targets": [],
        }

    disabled = disabled_target_keys("clone", task, SessionLocal)
    targets = [
        target for target in parse_target_channels(task.target_channels)
        if channel_identifier_key(target) not in disabled
        and not is_same_channel_identifier(target, task.source_channel)
    ]

    if not targets:
        return {
            "ok": False,
            "consistent": False,
            "message": "无可用的监听目标，请检查是否停用或与源频道相同",
            "targets": [],
        }

    try:
        source_message = await get_latest_message(client, task.source_channel)
    except Exception as e:
        safe_error = redact_sensitive_text(e)
        logger.warning(
            f"监听补齐检测失败：读取源频道异常 | "
            f"task_id={task.id} | source={task.source_channel} | {safe_error}"
        )
        return {
            "ok": False,
            "consistent": False,
            "message": f"读取源频道失败：{safe_error}",
            "targets": [],
        }

    if not source_message:
        return {
            "ok": False,
            "consistent": False,
            "message": "源频道没有可读取内容",
            "targets": [],
        }

    # A media album or randomized footer cannot be validated by comparing text.
    handled = delivered_targets(
        task, source_message.id, getattr(source_message, "grouped_id", None), include_filtered=True,
    )
    if all(channel_identifier_key(t) in handled for t in targets):
        return {
            "ok": True, "consistent": True, "message": "最新源内容已在全部可用目标处理",
            "source_channel": task.source_channel, "source_message_id": source_message.id,
            "targets": [{"target": t, "consistent": True} for t in targets],
        }

    raw_source_text = get_message_text(source_message)
    source_has_media = message_has_media(source_message)
    processed = await process_content_async(raw_source_text, task, has_media=source_has_media)
    source_text = normalize_compare_text(processed.get("text") or "")

    target_results = []
    all_consistent = True

    for target in targets:
        if channel_identifier_key(target) in handled:
            target_results.append({"target": target, "consistent": True, "message": "已有处理记录"})
            continue
        try:
            target_message = await get_latest_message(client, target)
        except Exception as e:
            safe_error = redact_sensitive_text(e)
            logger.warning(
                f"监听补齐检测失败：读取目标频道异常 | "
                f"task_id={task.id} | target={target} | {safe_error}"
            )
            target_results.append({
                "target": target,
                "consistent": False,
                "message": f"读取目标频道失败：{safe_error}",
                "source_message_id": source_message.id,
                "target_message_id": None,
            })
            all_consistent = False
            continue

        if not target_message:
            target_results.append({
                "target": target,
                "consistent": False,
                "message": "目标频道没有可读取内容",
                "source_message_id": source_message.id,
                "target_message_id": None,
            })
            all_consistent = False
            continue

        target_text = normalize_compare_text(get_target_message_text(target_message))
        target_has_media = message_has_media(target_message)
        consistent, message = compare_latest_content(
            source_text,
            source_has_media,
            target_text,
            target_has_media,
        )

        if not consistent:
            all_consistent = False

        target_results.append({
            "target": target,
            "consistent": consistent,
            "message": message,
            "source_message_id": source_message.id,
            "target_message_id": target_message.id,
            "source_has_media": source_has_media,
            "target_has_media": target_has_media,
        })

    return {
        "ok": True,
        "consistent": all_consistent,
        "message": (
            "源频道和目标频道最新内容一致"
            if all_consistent
            else "存在目标频道最新内容不一致"
        ),
        "source_channel": task.source_channel,
        "source_message_id": source_message.id,
        "source_has_media": source_has_media,
        "targets": target_results,
    }


async def catchup_latest_listener_message_legacy(task, force=True, limit=1):
    client = account_manager.get_client(task.account_id)

    if not client:
        return {
            "ok": False,
            "message": f"监听账号不存在：account_id={task.account_id}",
        }

    targets = parse_target_channels(task.target_channels)

    if not targets:
        return {
            "ok": False,
            "message": "目标频道为空",
        }

    try:
        content_items = await get_recent_source_content_items(
            client,
            task.source_channel,
            limit=limit,
        )
    except Exception as e:
        safe_error = redact_sensitive_text(e)
        logger.warning(
            f"监听补齐失败：读取源频道异常 | "
            f"task_id={task.id} | source={task.source_channel} | {safe_error}"
        )
        return {
            "ok": False,
            "message": f"读取源频道失败：{safe_error}",
        }

    if not content_items:
        return {
            "ok": False,
            "message": "源频道没有可读取内容",
        }

    from bot.handlers import send_prepared_to_tasks

    requested_limit = max(min(int(limit or 1), 100), 1)
    sent_count = 0
    failed_count = 0
    results = []
    force_send = True

    for item in content_items:
        messages = item["messages"]
        source_message_id = item["source_message_id"]
        grouped_id = item["grouped_id"]
        prepared = None
        raw_text = ""

        for message in messages:
            text = get_message_text(message)
            if text:
                raw_text = text
                break

        try:
            if grouped_id and len(messages) > 1:
                prepared = await prepare_album(messages, raw_text)
                source_payload = messages
            else:
                prepared = await prepare_single_message(messages[-1], raw_text)
                source_payload = messages[-1]

            if not prepared or not prepared.get("ok"):
                failed_count += 1
                results.append({
                    "source_message_id": source_message_id,
                    "grouped_id": str(grouped_id) if grouped_id else None,
                    "ok": False,
                    "message": "内容准备失败，未发送",
                })
                continue

            prepared["_raw_text"] = raw_text
            prepared["_source_payload"] = source_payload

            sent = await send_prepared_to_tasks(
                prepared=prepared,
                tasks=[task],
                source_message_id=source_message_id,
                grouped_id=grouped_id,
                force=force_send,
            )

            if sent:
                sent_count += 1
            else:
                failed_count += 1

            results.append({
                "source_message_id": source_message_id,
                "grouped_id": str(grouped_id) if grouped_id else None,
                "ok": bool(sent),
                "message": "已补齐发送" if sent else "未发送，可能发送失败或内容被过滤",
            })

        except Exception as e:
            failed_count += 1
            safe_error = redact_sensitive_text(e)
            logger.exception(
                f"listener catchup failed | task_id={task.id} | "
                f"source_message_id={source_message_id} | {safe_error}"
            )
            results.append({
                "source_message_id": source_message_id,
                "grouped_id": str(grouped_id) if grouped_id else None,
                "ok": False,
                "message": f"补齐失败：{safe_error}",
            })

        finally:
            if prepared:
                cleanup_prepared(prepared)

    return {
        "ok": sent_count > 0 and failed_count == 0,
        "message": (
            f"已补齐发送 {sent_count} 条"
            if failed_count == 0
            else f"补齐完成：成功 {sent_count} 条，失败 {failed_count} 条"
        ),
        "requested": requested_limit,
        "processed": len(content_items),
        "sent_count": sent_count,
        "failed_count": failed_count,
        "force": force_send,
        "results": results,
    }
