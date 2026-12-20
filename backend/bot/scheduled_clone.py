"""One scheduled occurrence. No history cursor, listener or historical sent marker."""
import asyncio
import json
from types import SimpleNamespace

from telethon import types

from accounts.manager import account_manager
from bot import cloner
from bot.bot_sender import bot_send_prepared, request_post
from bot.message_links import extract_message_ids
from bot.channel_utils import channel_identifier_key
from db.crud_scheduled_tasks import resolve_target
from db.database import SessionLocal
from db.models import ScheduledTask
from db.scheduled_clone_config import parse_source, validate_resources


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


def current_bot(owner, task_id, claimed_at, settings, channel_id, target):
    with SessionLocal() as db:
        if not db.query(ScheduledTask.id).filter_by(
            id=task_id, owner_user_id=owner, status="sending", claimed_at=claimed_at,
        ).first():
            raise CloneError("任务已结束，已停止发送")
        try:
            override = validate_resources(db, owner, settings)
            _, bot, _ = resolve_target(db, owner, channel_id, target)
        except ValueError as exc:
            raise CloneError(str(exc)) from None
        return (override or bot).token


async def deliver(owner, task_id, claimed_at, first_id, config, markup):
    settings, targets = config["settings"], config["targets"]
    ids = [first_id, *settings["additional_channel_ids"]]
    source, mid = parse_source(settings["source_url"])
    task = SimpleNamespace(**settings, owner_user_id=owner, source_channel=str(source), id=None)
    try:
        post = await read_post(task.account_id, source, mid, targets)
    except CloneError:
        raise
    except Exception:
        raise CloneError("源帖子读取失败，请检查链接和采集账号的访问权限") from None

    album = post if isinstance(post, list) else None
    raw = cloner.get_album_text(post) if album else cloner.get_message_text(post)
    await asyncio.to_thread(current_bot, owner, task_id, claimed_at, settings, first_id, targets[0])
    result = await cloner.process_clone_content(raw, task, album_messages=album)
    if result.get("blocked"):
        if cloner.is_empty_caption(result, raw) and (album or post.media):
            result = {"text": ""}
        else:
            return None, "", True

    text = cloner.build_processed_text_payload(result)
    prepare = cloner.prepare_album if album else cloner.prepare_single_message
    prepared = await prepare(post, text["text"])
    try:
        if not prepared or not prepared.get("ok") or (album and len(prepared["files"]) != len(album)):
            raise CloneError("媒体准备失败，未发送，请检查源文件及大小限制")
        await cloner._ensure_qr_scan(prepared, task)
        sent, last_id, errors = 0, None, []
        for i, (channel_id, target) in enumerate(zip(ids, targets, strict=True)):
            if i:
                await asyncio.sleep(task.target_delay)
            try:
                token = await asyncio.to_thread(current_bot, owner, task_id, claimed_at, settings, channel_id, target)
                payload = cloner._build_clone_target_payload(
                    prepared, post, text, task, target, raw_text=raw, passthrough=False,
                )
                if payload["_qr_filter_blocked"] or not (payload["files"] or payload["text"].strip()):
                    return None, "", True
                grouped = len(payload["files"]) > 1
                if markup and not grouped:
                    payload["reply_markup"] = markup
                receipts = extract_message_ids(await bot_send_prepared(token, target, payload))
                if not receipts:
                    errors.append(f"目标 {i + 1} 未收到回执")
                    continue
                last_id = receipts[-1]
                sent += 1
                if grouped and markup:
                    # sendMediaGroup has no keyboard parameter. Edit the final
                    # item only. Button failure must never trigger another send.
                    try:
                        await asyncio.to_thread(request_post, token, "editMessageReplyMarkup", {
                            "chat_id": target, "message_id": last_id,
                            "reply_markup": json.dumps(markup, ensure_ascii=False),
                        })
                    except Exception:
                        errors.append(f"目标 {i + 1} 已发送相册，添加按钮失败")
            except CloneError as exc:
                errors.append(str(exc))
                break
            except Exception:
                errors.append(f"目标 {i + 1} 发送失败或结果未知")
        error = ""
        if errors:
            error = f"已确认 {sent}/{len(ids)} 个频道。请核对频道，本次不会自动重发。" + "。".join(errors)
        return last_id, error, False
    finally:
        if prepared:
            cloner.cleanup_prepared(prepared)
