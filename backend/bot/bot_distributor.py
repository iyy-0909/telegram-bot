from auth.tenant import current_tenant_user_id
from db.crud_bot import (
    get_bot,
    get_bot_for_target,
    normalize_target_channel,
    update_bot_error,
)
from bot.bot_sender import BotApiError, BotApiNetworkError, bot_send_prepared
from bot.local_api import LocalApiError
from bot.logger import logger
from bot.message_links import build_message_urls, extract_message_ids
from bot.notifier import notify_error
from utils.redaction import redact_sensitive_text


def is_network_error(error: str) -> bool:
    lowered = (error or "").lower()
    return (
        "bot api 网络异常" in lowered
        or "ssl 连接被中断" in lowered
        or "sslerror" in lowered
        or "connectionerror" in lowered
        or "proxyerror" in lowered
        or "timeout" in lowered
        or "网络连接失败" in lowered
        or "请求超时" in lowered
    )


def is_permission_error(error: str) -> bool:
    lowered = (error or "").lower()
    return (
        "403" in lowered
        or "forbidden" in lowered
        or "bot is not a member of the channel chat" in lowered
        or "not enough rights" in lowered
    )


def _update_bot_health(bot_id, error):
    # An unavailable status database must never turn a confirmed post into a retry.
    for attempt in (1, 2):
        try:
            update_bot_error(bot_id, error)
            return
        except Exception as exc:
            logger.warning("更新 Bot 状态失败，不改变投递结果 | bot_id=%s | attempt=%s | %s",
                           bot_id, attempt, redact_sensitive_text(exc))


def _uncertain_response(exc):
    if isinstance(exc, BotApiNetworkError):
        return True
    if isinstance(exc, BotApiError):
        return exc.error_code is None or exc.error_code >= 500
    if isinstance(exc, LocalApiError):
        return "回执" in str(exc) or "上传结果未知" in str(exc)
    # Preflight validation and rejected permissions occur before the write.
    return not isinstance(exc, (ValueError, PermissionError, FileNotFoundError))


def build_error_detail(
    bot,
    raw_target_channel,
    target_channel,
    error,
    error_type,
):
    return redact_sensitive_text(
        f"Bot ID：{bot.id}\n"
        f"Bot 名称：{bot.name}\n"
        f"原始目标频道：{raw_target_channel}\n"
        f"目标频道：{target_channel}\n"
        f"错误类型：{error_type}\n"
        f"错误信息：{error}"
    )


async def send_prepared_by_bot(target_channel: str, prepared: dict, bot_id=None):
    """
    官方 Bot API 分发入口。

    单个目标发送失败时返回 False，不向上抛出，避免整组任务中断。
    """
    prepared.pop("_delivery_uncertain", None)
    owner = current_tenant_user_id()
    if owner is None:
        raise PermissionError("缺少分发任务的所属用户")
    raw_target_channel = target_channel
    target_channel = normalize_target_channel(target_channel)
    bot = None

    if bot_id:
        bot = get_bot(int(bot_id))

        if bot and not bot.enabled:
            message = (
                "Bot 分发失败：任务指定的 Bot 未启用 | "
                f"bot_id={bot_id} | bot_name={bot.name} | "
                f"raw_target={raw_target_channel} | target={target_channel}"
            )
            logger.error(message)
            await notify_error(
                title="Bot 分发失败",
                detail=message,
                target=target_channel,
            )
            prepared["_last_error"] = message
            prepared["_last_error_target"] = target_channel
            return False

        if not bot:
            message = (
                "Bot 分发失败：任务指定的 Bot 不存在 | "
                f"bot_id={bot_id} | raw_target={raw_target_channel} | "
                f"target={target_channel}"
            )
            logger.error(message)
            await notify_error(
                title="Bot 分发失败",
                detail=message,
                target=target_channel,
            )
            prepared["_last_error"] = message
            prepared["_last_error_target"] = target_channel
            return False
    else:
        bot = get_bot_for_target(target_channel)

    if not bot:
        message = (
            "Bot 分发失败：请为任务指定可用 Bot 或检查频道绑定 | "
            f"raw_target={raw_target_channel} | target={target_channel}"
        )
        logger.error(message)
        await notify_error(
            title="Bot 分发失败",
            detail=message,
            target=target_channel,
        )
        prepared["_last_error"] = message
        prepared["_last_error_target"] = target_channel
        return False

    if bot.owner_user_id != owner:
        raise PermissionError("分发 Bot 归属不符")
    try:
        logger.info(
            f"Bot 分发开始 | bot_id={bot.id} | bot_name={bot.name} | "
            f"raw_target={raw_target_channel} | target={target_channel}"
        )

        result = await bot_send_prepared(
            token=bot.token,
            chat_id=target_channel,
            prepared=prepared,
        )

        message_ids = [mid for mid in extract_message_ids(result) if type(mid) is int and mid > 0]
        if not message_ids:
            if result is None and not prepared.get("files") and not (prepared.get("text") or "").strip():
                raise ValueError("没有可发送的内容")
            raise BotApiError("未收到有效的目标消息编号，请核对频道")

    except Exception as e:
        raw_error = str(e)
        network_error = is_network_error(raw_error)
        permission_error = is_permission_error(raw_error)
        safe_error = redact_sensitive_text(raw_error)
        error_type = (
            "网络异常"
            if network_error
            else "权限错误"
            if permission_error
            else "发送异常"
        )

        if _uncertain_response(e):
            prepared["_delivery_uncertain"] = True
            safe_error = f"投递结果待核对，请先检查目标频道。{safe_error}"
        prepared["_last_error"] = safe_error
        prepared["_last_error_target"] = target_channel
        _update_bot_health(bot.id, safe_error)

        if permission_error:
            logger.error(
                f"Bot 分发权限失败 | bot_id={bot.id} | bot_name={bot.name} | "
                f"raw_target={raw_target_channel} | target={target_channel} | "
                f"error={safe_error}"
            )
        elif network_error:
            logger.warning(
                f"Bot API 网络异常，发送失败但任务继续 | bot_id={bot.id} | "
                f"bot_name={bot.name} | raw_target={raw_target_channel} | "
                f"target={target_channel} | error={safe_error}"
            )
        else:
            logger.exception(
                f"Bot 分发异常 | bot_id={bot.id} | bot_name={bot.name} | "
                f"raw_target={raw_target_channel} | target={target_channel} | "
                f"{safe_error}"
            )

        try:
            await notify_error(
                title="Bot 分发失败",
                detail=build_error_detail(
                    bot=bot,
                    raw_target_channel=raw_target_channel,
                    target_channel=target_channel,
                    error=safe_error,
                    error_type=error_type,
                ),
                target=target_channel,
            )
        except Exception as exc:
            logger.warning("Bot 失败通知异常 | %s", redact_sensitive_text(exc))

        return False

    # The API already accepted the post. From here on only bookkeeping is allowed.
    _update_bot_health(bot.id, "")
    prepared.pop("_last_error", None)
    prepared.pop("_last_error_target", None)
    try:
        target_message_urls = build_message_urls(target_channel, message_ids)
    except Exception as exc:
        logger.warning("目标消息链接生成失败，保留消息编号 | %s", redact_sensitive_text(exc))
        target_message_urls = []
    logger.info("Bot 分发成功 | bot_id=%s | target=%s | target_message_ids=%s",
                bot.id, target_channel, message_ids)
    return {
        "ok": True,
        "bot_id": bot.id,
        "bot_name": bot.name,
        "target_channel": target_channel,
        "target_message_ids": message_ids,
        "target_message_url": target_message_urls[0] if target_message_urls else None,
        "target_message_urls": target_message_urls,
        "raw_result": result,
    }
