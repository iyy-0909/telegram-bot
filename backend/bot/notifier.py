import asyncio
import json
import time

from auth.tenant import tenant_scope
from db.crud_users import get_single_active_admin
from bot.bot_sender import BotApiError, request_post
from bot.control_config import control_config
from bot.logger import logger
from db.crud_control_alerts import (
    acknowledge_ack_alert,
    acknowledge_pending_support_alerts,
    get_pending_ack_alerts_due,
    mark_ack_alert_sent,
    upsert_ack_alert,
)
from utils.time_utils import format_app_time


ALERT_COOLDOWN_SECONDS = 300
ACK_ALERT_REPEAT_SECONDS = 600
LEVEL_ORDER = {
    "info": 10,
    "warning": 20,
    "error": 30,
}

_alert_last_sent = {}
_missing_token_logged = False
_missing_chat_logged = False
_ack_alert_task = None


def should_send_alert(key: str) -> bool:
    now = time.time()
    last_time = _alert_last_sent.get(key, 0)

    if now - last_time < ALERT_COOLDOWN_SECONDS:
        logger.warning(
            f"告警限流跳过 | key={key} | cooldown={ALERT_COOLDOWN_SECONDS}s"
        )
        return False

    _alert_last_sent[key] = now
    return True


def should_notify_level(level, min_level):
    return LEVEL_ORDER.get(level, 30) >= LEVEL_ORDER.get(min_level, 30)


def _send_message_sync(text: str, thread_id: str = ""):
    global _missing_token_logged
    global _missing_chat_logged

    config = control_config()

    if not config["enabled"] or not config["alerts_enabled"]:
        return False

    if not config["token"]:
        if not _missing_token_logged:
            _missing_token_logged = True
            logger.warning("CONTROL_BOT_TOKEN 未配置，云台告警通知已禁用。")
        return False

    if not config["chat_id"]:
        if not _missing_chat_logged:
            _missing_chat_logged = True
            logger.warning("CONTROL_CHAT_ID 未配置，云台告警通知已禁用。")
        return False

    data = {
        "chat_id": config["chat_id"],
        "text": text,
        "disable_web_page_preview": True,
    }

    target_thread_id = thread_id or config.get("alert_thread_id") or ""
    if target_thread_id:
        data["message_thread_id"] = target_thread_id

    try:
        request_post(config["token"], "sendMessage", data, None)
        return True
    except BotApiError as e:
        logger.warning(f"云台告警发送失败，已忽略 | {e}")
        return False


def _send_ack_alert_sync(alert):
    config = control_config()

    if not config["enabled"] or not config["alerts_enabled"]:
        return None

    if not config["token"] or not config["chat_id"]:
        return None

    repeat_count = int(alert.get("repeat_count") or 0)
    title = alert.get("title") or "客服机器人警告"
    detail = alert.get("detail") or ""
    lines = [
        f"【待确认告警】{title}",
        "级别：WARNING",
        f"时间：{format_app_time()}",
        f"告警ID：{alert.get('id')}",
    ]

    if repeat_count:
        lines.append(f"提醒次数：{repeat_count + 1}")

    for label, key in [
        ("模块", "module"),
        ("SupportBot ID", "support_bot_id"),
        ("客户ID", "customer_id"),
        ("会话ID", "conversation_id"),
    ]:
        value = alert.get(key)
        if value not in (None, ""):
            lines.append(f"{label}：{value}")

    if detail:
        lines.extend(["", "详情：", str(detail)[:3000]])

    lines.extend(["", "请点击下方「已读」确认；未确认会每 10 分钟重复提醒。"])

    data = {
        "chat_id": config["chat_id"],
        "text": "\n".join(lines),
        "disable_web_page_preview": True,
        "reply_markup": json.dumps(
            {
                "inline_keyboard": [
                    [
                        {
                            "text": "已读",
                            "callback_data": f"ack_alert:{alert.get('id')}",
                        }
                    ]
                ]
            },
            ensure_ascii=False,
        ),
    }

    target_thread_id = config.get("alert_thread_id") or ""
    if target_thread_id:
        data["message_thread_id"] = target_thread_id

    try:
        result = request_post(config["token"], "sendMessage", data, None)
        message = result.get("result") or {}
        mark_ack_alert_sent(
            alert.get("id"),
            message.get("chat", {}).get("id") or config["chat_id"],
            message.get("message_id"),
        )
        return result
    except BotApiError as e:
        logger.warning(f"需确认云台告警发送失败，已忽略 | {e}")
        return None


def support_bot_is_disabled(support_bot_id):
    if not support_bot_id:
        return False

    try:
        from db.crud_support import get_support_bot_config

        config = get_support_bot_config(support_bot_id, include_secret=False)
        return bool(config and config.get("status") == "disabled")
    except Exception as e:
        logger.warning(f"检查客服机器人停用状态失败，按未停用处理 | support_bot_id={support_bot_id} | {e}")
        return False


async def notify_text(text: str):
    try:
        return await asyncio.to_thread(_send_message_sync, text)
    except Exception as e:
        logger.warning(f"云台告警发送失败，已忽略 | {type(e).__name__}: {e}")
        return False


async def notify_ack_alert(alert):
    try:
        return await asyncio.to_thread(_send_ack_alert_sync, alert)
    except Exception as e:
        logger.warning(f"需确认云台告警发送失败，已忽略 | {type(e).__name__}: {e}")
        return None


async def send_ack_required_alert(alert_key, title, detail="", module="", context=None):
    context = context or {}
    support_bot_id = context.get("support_bot_id")
    if support_bot_is_disabled(support_bot_id):
        return None

    alert, should_send_now = upsert_ack_alert(
        alert_key=alert_key,
        title=title,
        detail=detail,
        module=module,
        context=context,
        level="warning",
    )
    if should_send_now:
        logger.warning(
            "系统告警已创建 | "
            f"alert_id={alert.get('id')} | module={alert.get('module')} | title={alert.get('title')}"
        )
    return alert


async def resolve_support_bot_alerts(support_bot_id, bot_name=""):
    resolved_count = acknowledge_pending_support_alerts(support_bot_id, user_id="system")
    if not resolved_count:
        return 0

    name = bot_name or f"ID {support_bot_id}"
    upsert_ack_alert(
        alert_key=f"support_bot_recovered:{support_bot_id}",
        title=f"{name}：机器人已重连成功",
        detail=f"已自动处理关联告警 {resolved_count} 条。",
        module="客服机器人",
        context={
            "support_bot_id": support_bot_id,
            "bot_name": name,
            "recovered_count": resolved_count,
        },
        level="info",
    )
    return resolved_count


async def ack_alert(alert_id, user_id):
    alert = acknowledge_ack_alert(alert_id, user_id)
    return alert


async def _repeat_admin_alerts():
    admin = get_single_active_admin()
    if not admin or not admin.get("id"):
        return
    with tenant_scope(admin["id"]):
        for alert in get_pending_ack_alerts_due():
            if support_bot_is_disabled(alert.get("support_bot_id")):
                acknowledge_ack_alert(alert.get("id"), "system_disabled")
                continue
            await notify_ack_alert(alert)


async def ack_alert_repeat_worker():
    logger.info("需确认云台告警重复提醒 worker started")
    while True:
        try:
            await _repeat_admin_alerts()
        except Exception as e:
            logger.warning(f"需确认云台告警重复提醒失败，已忽略 | {e}")

        await asyncio.sleep(60)


def start_ack_alert_repeat_worker():
    global _ack_alert_task
    if _ack_alert_task and not _ack_alert_task.done():
        return _ack_alert_task
    _ack_alert_task = asyncio.create_task(ack_alert_repeat_worker())
    return _ack_alert_task


async def send_control_alert(title: str, message: str, level: str = "error", context=None):
    level = (level or "error").lower()

    context = context or {}
    key = context.get("alert_key") or f"{title}:{level}:{context.get('task_id')}:{context.get('target')}"
    alert, is_new = upsert_ack_alert(
        alert_key=key,
        title=title,
        detail=str(message or "")[:10000],
        module=context.get("module") or "系统",
        context=context,
        level=level,
    )
    if is_new:
        logger.warning(
            "系统告警已创建 | "
            f"alert_id={alert.get('id')} | level={level} | title={title}"
        )
    return alert


async def notify_error(title: str, detail: str = "", task_id=None, target=None):
    task_type = "clone" if task_id and "克隆" in str(title or "") else ""
    return await send_control_alert(
        title=title,
        message=detail,
        level="error",
        context={
            "task_id": task_id,
            "target": target,
            "task_type": task_type,
            "clone_task_id": task_id if task_type == "clone" else None,
            "module": task_type or "系统",
        },
    )


async def notify_task_event(title: str, task_id=None, task_name="", detail=""):
    return await send_control_alert(
        title=title,
        message=detail,
        level="info",
        context={
            "task_id": task_id,
            "clone_task_id": task_id,
            "task_name": task_name,
            "task_type": "clone",
            "module": "clone",
        },
    )
