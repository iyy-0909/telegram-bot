import asyncio
import base64
import json
import re
import secrets
from urllib.parse import urlsplit

import requests
from cryptography.hazmat.primitives.ciphers.aead import AESGCM


class BarkPublishError(RuntimeError):
    def __init__(self, message, status_code=None):
        self.status_code = status_code
        super().__init__(message)


def validate_destination(key, sound, encryption_key):
    if not re.fullmatch(r"[a-zA-Z0-9_-]{1,128}", key):
        raise ValueError("请填写 Bark 设备 Key，不要填写网址或推送内容")
    if sound and not re.fullmatch(r"[a-zA-Z0-9_-]{1,64}", sound):
        raise ValueError("Bark 铃声名称无效")
    if encryption_key and not re.fullmatch(r"[!-~]{32}", encryption_key):
        raise ValueError("AES-256-GCM 密钥需为 32 位可见 ASCII 字符，不含空格")


def validate_server(config):
    server = urlsplit(config.bark_server)
    if (server.scheme not in {"http", "https"} or not server.hostname
            or server.username is not None or server.query or server.fragment):
        raise ValueError("请先在服务端配置 BARK_SERVER")
    if bool(config.bark_user) != bool(config.bark_password):
        raise ValueError("Bark 服务端认证账号和密码必须同时配置")


def telegram_link(event, chat):
    username = getattr(chat, "username", "") or ""
    public = re.fullmatch(r"[A-Za-z0-9_]+", username)
    if event.is_private:
        return f"https://t.me/{username}" if public else ""
    if not (event.is_channel or event.is_group):
        return ""
    mid = getattr(event.message, "id", None)
    if not isinstance(mid, int) or mid <= 0:
        return ""
    if public:
        return f"https://t.me/{username}/{mid}"
    if event.is_channel and isinstance(getattr(chat, "id", None), int):
        return f"https://t.me/c/{chat.id}/{mid}"
    return ""


class BarkClient:
    def __init__(self, config, setting):
        validate_server(config)
        self.url = config.bark_server.rstrip("/") + "/push"
        self.auth = (config.bark_user, config.bark_password) if config.bark_user else None
        self.timeout = config.request_timeout
        self.key = setting["bark_key"]
        self.sound = setting.get("bark_sound") or ""
        self.encryption_key = setting.get("bark_encryption_key") or ""
        self.group = f"Telegram-{setting['account_id']}"
        validate_destination(self.key, self.sound, self.encryption_key)

    def _payload(self, title, message, priority, link):
        # Leave room in the APNs payload for JSON, metadata and optional base64.
        body = message.encode("utf-8")
        if len(body) > 2000:
            message = body[:2000].decode("utf-8", errors="ignore") + "…"
        content = {
            "title": title,
            "body": message,
            "level": "timeSensitive" if priority == "high" else "active",
            "group": self.group,
        }
        if self.sound:
            content["sound"] = self.sound
        if link:
            content["url"] = link
        if self.encryption_key:
            iv = secrets.token_urlsafe(9)
            raw = json.dumps(content, ensure_ascii=False, separators=(",", ":")).encode()
            encrypted = AESGCM(self.encryption_key.encode()).encrypt(iv.encode(), raw, None)
            content = {"ciphertext": base64.b64encode(encrypted).decode(), "iv": iv}
        return {"device_key": self.key, **content}

    async def publish(self, title, message, priority, *, link=""):
        try:
            response = await asyncio.to_thread(
                requests.post, self.url, json=self._payload(title, message, priority, link),
                timeout=self.timeout, auth=self.auth, allow_redirects=False,
            )
        except requests.RequestException:
            raise BarkPublishError("无法连接 Bark，请检查服务地址、证书和网络") from None
        if not 200 <= response.status_code < 300:
            raise BarkPublishError("请检查 Bark 服务、认证和设备注册状态", response.status_code)
        try:
            result = response.json()
        except ValueError:
            raise BarkPublishError("响应不是 JSON，请检查 Bark 服务地址", response.status_code) from None
        if not isinstance(result, dict) or result.get("code") != 200:
            # Remote error text can contain the device key; never persist it.
            raise BarkPublishError("Bark 未接受推送，请核对设备 Key 和注册服务器", response.status_code)
        return response.status_code
