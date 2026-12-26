"""One scheduled occurrence. No history cursor, listener or historical sent marker."""
import asyncio
import json
from types import SimpleNamespace

from telethon import types

from accounts.manager import account_manager
from bot import cloner
from bot.local_api import LocalApiError
from bot.bot_sender import MessageLengthError, REQUEST_TIMEOUT, bot_send_prepared, request_post
from bot.channel_utils import channel_identifier_key
from bot.media_policy import scan_task_media
from bot.media_timeouts import CONNECT_TIMEOUT, MAX_POST_PROCESSING, download_seconds, files_upload_seconds
from bot.message_links import extract_message_ids
from bot.sender import get_media_size, has_downloadable_media, MAX_MEDIA_SIZE
from bot.video_policy import video_pending
from db.crud_scheduled_tasks import AllTargetsDisabled, validate_clone
from db.crud_users import lock_access_changes
from db.database import SessionLocal
from db.models import ScheduledTask
from db.scheduled_clone_config import parse_source
from utils.redaction import redact_sensitive_text


class CloneError(Exception):
    """Only display errors written here, never upstream exceptions or post bodies."""


async def read_post(account_id, source, message_id, targets):
    client = account_manager.get_client(account_id)
    if not client and await account_manager.load_account(account_id):
        client = account_manager.get_client(account_id)
    if not client:
        raise CloneError("采集账号不可用，请检查账号登录状态")
    entity = await client.get_entity(source)
    if not isinstance(entity, types.Channel):
        raise CloneError("只支持频道或超级群的帖子链接")
    source_keys = {f"-100{entity.id}", channel_identifier_key(entity.username)}
    if any(channel_identifier_key(t) in source_keys for t in targets):
        raise CloneError("源频道不能同时作为目标频道")
    post = await client.get_messages(entity, ids=message_id)
    if not post or post.id != message_id or getattr(post, "action", None):
        raise CloneError("源帖子不存在或无法读取，请检查链接和采集权限")
    if not post.grouped_id:
        return post
    # Get neighbours of this specific ID, even for an old album. Never use the
    # newest messages in the channel or send an unrelated neighbouring post.
    ids = list(range(max(1, message_id - 15), message_id + 16))
    neighbours = await client.get_messages(entity, ids=ids)
    album = {m.id: m for m in neighbours if m and m.grouped_id == post.grouped_id}
    album[post.id] = post
    if not 2 <= len(album) <= 10:
        raise CloneError("无法取得完整相册，已停止发送")
    return [album[key] for key in sorted(album)]


def current_bot(owner, task_id, claimed_at, channel_id, target, *, preflight=False):
    with SessionLocal() as db:
        task = db.query(ScheduledTask).filter_by(
            id=task_id, owner_user_id=owner, status="sending", claimed_at=claimed_at,
        ).first()
        if not task:
            raise CloneError("任务已结束，已停止发送")
        try:
            selected, override = validate_clone(db, task, require_enabled=preflight)
        except AllTargetsDisabled:
            raise
        except ValueError as exc:
            raise CloneError(str(exc)) from None
        for channel, bot, current in selected:
            if channel.id == channel_id and current == target:
                return None if channel.status == "disabled" else (override or bot).token
        raise CloneError("目标频道已变化，已停止发送")


def _record_target(owner, task_id, claimed_at, result):
    """Commit a compact result before moving to the next target or delay."""
    with SessionLocal.begin() as db:
        lock_access_changes(db)
        query = db.query(ScheduledTask).filter_by(
            id=task_id, owner_user_id=owner, status="sending", claimed_at=claimed_at,
        )
        task = query.with_for_update().first()
        if not task:
            raise CloneError("任务已结束，已停止发送")
        config = task.clone_config
        results = list(config.get("last_target_results", []))
        index = result["position"] - 1
        if index == len(results):
            results.append(result)
        elif (index == len(results) - 1 and result["status"] == results[index]["status"] == "sent"
              and result["message_id"] == results[index]["message_id"]):
            # An album gets a second write for the keyboard on its last message.
            results[index] = result
        else:
            raise CloneError("目标回执顺序不符，已停止发送")
        updates = {"clone_config": {**config, "last_target_results": results}}
        if result["status"] == "sent":
            updates["last_message_id"] = result["message_id"]
        # Do not revalidate foreign keys that may have changed since dispatch.
        query.update(updates, synchronize_session=False)


async def deliver(owner, task_id, claimed_at, first_id, config, markup, *, watchdog):
    settings, targets = config["settings"], config["targets"]
    ids = [first_id, *settings["additional_channel_ids"]]
    source, mid = parse_source(settings["source_url"])
    task = SimpleNamespace(**settings, owner_user_id=owner, source_channel=str(source),
                           id=None, scheduled_id=task_id)
    try:
        post = await read_post(task.account_id, source, mid, targets)
    except CloneError:
        raise
    except Exception:
        raise CloneError("源帖子读取失败，请检查链接和采集账号的访问权限") from None

    media_result = ""
    album = post if isinstance(post, list) else None
    raw = cloner.get_album_text(post) if album else cloner.get_message_text(post)
    await asyncio.to_thread(current_bot, owner, task_id, claimed_at, first_id, targets[0], preflight=True)
    result = await cloner.process_clone_content(
        raw, task, album_messages=album, has_media=bool(album) or has_downloadable_media(post),
    )
    # Recheck before filtering or downloading: AI work may have outlived the
    # last enabled destination, in which case a recurring task must pause.
    await asyncio.to_thread(current_bot, owner, task_id, claimed_at, first_id, targets[0], preflight=True)
    if result.get("blocked"):
        if cloner.is_empty_caption(result, raw) and (album or post.media):
            result = {"text": ""}
        else:
            return None, "", True, media_result

    text = cloner.build_processed_text_payload(result)
    prepare = cloner.prepare_album if album else cloner.prepare_single_message
    # Downloads are sequential. Allocate their own window, independent of AI
    # rewriting, then give video processing and actual sends separate windows.
    clock = asyncio.get_running_loop().time
    sizes = [get_media_size(m) for m in (album or [post]) if has_downloadable_media(m)]
    if any(size and size > MAX_MEDIA_SIZE for size in sizes):
        raise CloneError(f"源文件 {max(filter(None, sizes))/1048576:.2f} MB 超过单文件 2000 MB 限制，未发送")
    downloads = [download_seconds(size) for size in sizes]
    if downloads:
        watchdog.reschedule(clock() + 60 + sum(seconds + CONNECT_TIMEOUT for seconds in downloads))
    prepared = await prepare(post, text["text"])
    try:
        if not prepared or not prepared.get("ok") or (album and len(prepared["files"]) != len(album)):
            raise CloneError("媒体准备失败，未发送，请检查源文件及大小限制")
        if video_pending(prepared, task):
            task.video_deadline = clock() + MAX_POST_PROCESSING
            # Let the failure policy and file cleanup run even on a processing timeout.
            watchdog.reschedule(task.video_deadline + 60)
        await scan_task_media(prepared, task)
        sent, last_id, errors = 0, None, []
        wait_before_send = False
        filtered = False
        for i, (channel_id, target) in enumerate(zip(ids, targets, strict=True)):
            watchdog.reschedule(clock() + 60 + (task.target_delay if wait_before_send else 0))
            if wait_before_send:
                await asyncio.sleep(task.target_delay)
                wait_before_send = False
            outcome = {"position": i + 1, "target": target, "message_id": None, "status": "failed"}
            try:
                token = await asyncio.to_thread(current_bot, owner, task_id, claimed_at, channel_id, target)
                if token is None:
                    outcome.update(status="disabled", reason="频道已停用，本次跳过")
                    continue
                payload = cloner._build_clone_target_payload(
                    prepared, post, text, task, target, raw_text=raw, passthrough=False,
                )
                if payload.get("_video_processed"):
                    media_result = payload.get("_media_filter_message") or ""
                if payload["_media_filter_blocked"] or not (payload["files"] or payload["text"].strip()):
                    outcome.update(status="filtered", reason="内容被过滤")
                    filtered = True
                    continue
                grouped = len(payload["files"]) > 1
                if markup and not grouped:
                    payload["reply_markup"] = markup
                watchdog.reschedule(clock() + files_upload_seconds(payload["files"]) + 150)
                wait_before_send = True
                outcome["status"] = "unknown"
                response = await bot_send_prepared(token, target, payload)
                receipts = [mid for mid in extract_message_ids(response) if type(mid) is int and mid > 0]
                if not receipts:
                    outcome["reason"] = "未收到回执"
                    errors.append(f"目标 {i + 1} 未收到回执")
                    continue
                last_id = receipts[-1]
                sent += 1
                outcome.update(status="sent", message_id=last_id)
                if grouped:
                    outcome["message_ids"] = receipts
                if grouped and markup:
                    # sendMediaGroup has no keyboard parameter. Edit the final
                    # item only. Button failure must never trigger another send.
                    outcome["buttons"] = "pending"
                    try:
                        await asyncio.to_thread(_record_target, owner, task_id, claimed_at, dict(outcome))
                    except Exception:
                        outcome.update(buttons="skipped", reason="相册回执保存异常，未添加按钮")
                        errors.append(f'目标 {i + 1}：{outcome["reason"]}')
                        break
                    try:
                        watchdog.reschedule(clock() + REQUEST_TIMEOUT + 30)
                        await asyncio.to_thread(request_post, token, "editMessageReplyMarkup", {
                            "chat_id": target, "message_id": last_id,
                            "reply_markup": json.dumps(markup, ensure_ascii=False),
                        })
                        outcome["buttons"] = "applied"
                    except Exception:
                        outcome["buttons"] = "failed"
                        outcome["reason"] = "已发送相册，添加按钮失败"
                        errors.append(f"目标 {i + 1} 已发送相册，添加按钮失败")
            except (CloneError, LocalApiError, MessageLengthError) as exc:
                if not isinstance(exc, LocalApiError):
                    outcome["status"] = "failed"
                outcome["reason"] = redact_sensitive_text(exc)[:200]
                errors.append(f'目标 {i + 1}：{outcome["reason"]}')
                break
            except Exception:
                outcome["reason"] = "发送失败或结果未知"
                errors.append(f"目标 {i + 1} 发送失败或结果未知")
            finally:
                try:
                    await asyncio.to_thread(_record_target, owner, task_id, claimed_at, outcome)
                except Exception:
                    receipt = f'，已收到消息编号 {outcome["message_id"]}' if outcome["message_id"] else ""
                    raise CloneError(f"目标 {i + 1} 记录保存失败{receipt}。请核对频道，本次不会自动重发") from None
        error = ""
        if errors:
            error = f"已确认 {sent}/{len(ids)} 个频道。请核对频道，本次不会自动重发。" + "。".join(errors)
        elif not sent and not filtered:
            raise AllTargetsDisabled()
        return last_id, error, filtered and not sent, media_result
    finally:
        if prepared:
            cloner.cleanup_prepared(prepared)
