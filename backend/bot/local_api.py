"""Private Local Bot API routing for large task uploads.

Only a task file staged from data/downloads can trigger migration. Keep no
tokens on disk here, only the public bot ID and the result of cloud logOut.
"""
from contextlib import contextmanager
from pathlib import Path
import json
import os
import re
import shutil
import threading
import uuid

import requests

from bot.media_timeouts import MIB

CLOUD = "https://api.telegram.org"
LOCAL = "http://tg-task-api:8081"
ROOT = Path("data/local-api")
DOWNLOADS = Path("data/downloads")
CLOUD_LIMIT = 50 * MIB
FILE_LIMIT = 2000 * MIB
RESERVE = 2048 * MIB
_locks = [threading.Lock() for _ in range(64)]


class LocalApiError(Exception):
    pass


def _id(token):
    prefix, sep, _ = token.partition(":")
    if sep and re.fullmatch(r"[1-9][0-9]{0,18}", prefix):
        return prefix
    return None


def endpoint(token, *, migrate=False):
    ident = _id(token)
    if not ident or os.getenv("TG_LOCAL_TASK_API") != "1":
        if migrate:
            raise LocalApiError("大文件服务未启用，本次没有上传")
        return CLOUD
    marker = ROOT / "routes" / ident
    with _locks[int(ident) % len(_locks)]:
        if marker.is_file():
            if marker.read_text() != "local":
                raise LocalApiError("Bot 切换结果未确认，请联系管理员核对，未自动重试")
            return LOCAL
        if not migrate:
            return CLOUD
        marker.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        with requests.Session() as session:
            session.trust_env = False

            def call(base, method):
                try:
                    res = session.post(f"{base}/bot{token}/{method}", timeout=(5, 25), allow_redirects=False)
                    payload = res.json()
                    if res.status_code == 200 and payload.get("ok") is True:
                        return payload["result"]
                except (requests.RequestException, KeyError, ValueError, AttributeError):
                    pass
                raise LocalApiError(f"Bot 切换时 {method} 未成功，请检查服务状态") from None

            try:
                health = session.get(LOCAL + "/", timeout=5, allow_redirects=False)
                if health.status_code != 404:
                    raise LocalApiError("大文件服务未就绪，未切换 Bot")
            except requests.RequestException:
                raise LocalApiError("大文件服务不可达，未切换 Bot") from None
            webhook = call(CLOUD, "getWebhookInfo")
            if not isinstance(webhook, dict) or webhook.get("url") != "":
                raise LocalApiError("该 Bot 绑定了外部 Webhook，未切换或上传，请更换分发 Bot")
            # Fail closed across a crash or a lost logOut response. Never guess a
            # backend or repeat the same upload after an ambiguous response.
            with marker.open("x") as stream:
                stream.write("pending")
                stream.flush()
                os.fsync(stream.fileno())
            if call(CLOUD, "logOut") is not True:
                raise LocalApiError("云端退出结果未确认，请联系管理员核对")
            me = call(LOCAL, "getMe")
            if not isinstance(me, dict) or str(me.get("id")) != ident:
                raise LocalApiError("本地 Bot 身份验证失败，未上传")
            temp = marker.with_suffix(".tmp")
            temp.write_text("local")
            temp.replace(marker)
        return LOCAL


def check_file_fields(data):
    # In local mode file: is a filesystem operation. Only staged() may
    # introduce such a URL, never a user-supplied media ID or attachment.
    for key in ("photo", "video", "document", "animation", "audio", "voice", "video_note",
                "sticker", "thumbnail", "cover", "media"):
        value = data.get(key)
        if not isinstance(value, str):
            continue
        if value.lstrip().lower().startswith("file:"):
            raise LocalApiError("不允许直接指定本地文件路径")
        if value.lstrip().startswith(("{", "[")):
            try:
                items = json.loads(value)
            except ValueError:
                raise LocalApiError("媒体参数无效") from None
            for item in items if isinstance(items, list) else [items]:
                if isinstance(item, dict):
                    check_file_fields(item)


def _task_file(handle):
    try:
        path = Path(handle.name).resolve(strict=True)
        info = os.fstat(handle.fileno())
        if not path.is_relative_to(DOWNLOADS.resolve()) or not path.is_file() or not os.path.samestat(info, path.stat()):
            raise ValueError
    except (ValueError, AttributeError, OSError, TypeError):
        raise LocalApiError("大文件不在任务下载目录，已阻止上传") from None
    if not 0 < info.st_size <= FILE_LIMIT:
        raise LocalApiError("媒体文件为空或超过 2000 MB，未上传")
    return path


@contextmanager
def staged(data, files, method):
    """Read-only, same-filesystem hard links; no multipart buffering or copies."""
    folder = ROOT / "outbox" / uuid.uuid4().hex
    folder.mkdir(mode=0o755, parents=True)
    try:
        urls = {}
        for index, (key, handle) in enumerate(files.items()):
            path = _task_file(handle)
            suffix = path.suffix.lower()
            safe = suffix if re.fullmatch(r"\.[a-z0-9]{1,12}", suffix) else ".bin"
            link = folder / f"{index}{safe}"
            os.link(path, link)
            if not os.path.samestat(os.fstat(handle.fileno()), link.stat()) or not (link.stat().st_mode & 0o004):
                raise LocalApiError("大文件服务无法读取该任务文件")
            urls[key] = f"file:///dispatch/{folder.name}/{link.name}"
        fields = dict(data)
        if method == "sendMediaGroup":
            media = json.loads(fields["media"])
            for item in media:
                item["media"] = urls[item["media"].removeprefix("attach://")]
            fields["media"] = json.dumps(media, ensure_ascii=False)
        else:
            fields.update(urls)
        yield fields
    finally:
        shutil.rmtree(folder, ignore_errors=True)


def cached_photo(file_path, token):
    """getFile returns an absolute path in --local mode. Only read this bot's avatar."""
    path = Path(file_path)
    if not path.is_relative_to("/bot-files") or len(path.parts) < 4 or path.parts[2] != token:
        raise LocalApiError("头像文件位置无效")
    base = (ROOT / "cache" / token).resolve()
    file = base.joinpath(*path.parts[3:]).resolve()
    if not file.is_relative_to(base) or not file.is_file() or file.stat().st_size > 10 * MIB:
        raise LocalApiError("头像文件不可用")
    return {"content": file.read_bytes(), "content_type": "image/jpeg"}
