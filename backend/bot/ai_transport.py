"""Stateless Chat Completions transport for OpenAI and user-configured gateways."""
import asyncio
import ipaddress
import json
import re

import aiohttp


OPENAI_BASE_URL = "https://api.openai.com/v1"
_CHAT_PATH = "/chat/completions"
_MAX_RESPONSE = 2 * 1024 * 1024
_ENDPOINT = re.compile(
    r"https://(\[[0-9a-f:.]+\]|[a-z0-9.-]+)(?::([1-9][0-9]{0,4}))?"
    r"((?:/[a-z0-9._~+-]+)*/?)", re.ASCII | re.I,
)
_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_BAD_URL = "请填写公网 HTTPS 接口地址，不含账号、密钥、查询参数或片段"


class _InvalidEndpoint(ValueError):
    pass


def _public(ip):
    return (ip.is_global and not ip.is_multicast and not ip.is_reserved
            and not getattr(ip, "is_site_local", False))


def normalize_base_url(value: str) -> str:
    """Validate at save time and again before use. No DNS or HTTP during editing."""
    value = value.strip() if isinstance(value, str) else ""
    match = _ENDPOINT.fullmatch(value) if len(value) <= 2048 else None
    if not match:
        raise _InvalidEndpoint(_BAD_URL)
    raw, port, path = match.groups()
    host = raw.lower()
    if (port and int(port) > 65535) or any(segment in (".", "..") for segment in path.split("/")):
        raise _InvalidEndpoint(_BAD_URL)

    # aiohttp can skip the resolver for IP literals, so check them independently.
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        labels = host.split(".")
        if (len(host) > 253 or len(labels) < 2 or not labels[-1][:1].isalpha()
                or labels[-1] in {"localhost", "local", "internal", "lan", "home", "onion"}
                or not all(_LABEL.fullmatch(label) for label in labels)):
            raise _InvalidEndpoint(_BAD_URL) from None
    else:
        if not _public(ip) or (ip.version == 6) != host.startswith("["):
            raise _InvalidEndpoint(_BAD_URL)
        host = f"[{ip}]" if ip.version == 6 else str(ip)

    path = path.rstrip("/").removesuffix(_CHAT_PATH)
    if path.endswith(_CHAT_PATH):
        raise _InvalidEndpoint(_BAD_URL)
    authority = f"{host}:{port}" if port and port != "443" else host
    return f"https://{authority}{path}"


class _PublicResolver(aiohttp.ThreadedResolver):
    async def resolve(self, *args, **kwargs):
        # The connector dials these exact numeric results. No second lookup after
        # the check, and a mixed public/private answer fails before any connection.
        rows = await super().resolve(*args, **kwargs)
        if not rows or not all(_public(ipaddress.ip_address(row["host"])) for row in rows):
            raise _InvalidEndpoint("模型接口未解析到可用的公网地址")
        return rows


def _completion(data, require_stop):
    invalid = ("", "模型未返回有效正文")
    if not isinstance(data, dict):
        return invalid
    if data.get("error") is not None:
        error = data["error"]
        code = error.get("code") if isinstance(error, dict) else None
        if isinstance(code, (int, str)) and re.fullmatch("[45][0-9]{2}", str(code)):
            return "", f"HTTP {code}"
        return "", "模型接口返回错误"
    choices = data.get("choices")
    if not isinstance(choices, list) or not choices or not isinstance(choices[0], dict):
        return invalid
    choice = choices[0]
    message = choice.get("message")
    if isinstance(message, dict) and message.get("refusal"):
        return "", "content_filter"
    reason = choice.get("finish_reason")
    # An old gateway can omit the reason. Explicit truncation is never success.
    if reason != "stop" and (require_stop or "finish_reason" in choice):
        return "", reason if reason in ("length", "content_filter") else "incomplete"
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str) or not content.strip() or re.search(r"[\ud800-\udfff]", content):
        return invalid
    return content, None


async def request_chat(config: dict, payload: dict, *, require_stop=True) -> tuple[str, str | None]:
    """One non-streaming request. Never expose exception text or provider error bodies."""
    kind = config.get("kind")
    if kind not in ("openai", "compatible"):
        return "", "不支持的模型接口"
    key = config.get("api_key")
    if not isinstance(key, str) or not re.fullmatch(r"[!-~]+", key):
        return "", "请检查模型密钥是否已配置且不含空格"
    model = payload.get("model") or config.get("model")
    if not isinstance(model, str) or not model.strip() or not payload.get("messages"):
        return "", "缺少模型名称或消息内容"

    # Allow only common Chat Completions parameters. Some OpenAI reasoning
    # models reject nondefault temperatures, even on the same endpoint.
    body = {"model": model.strip(), "messages": payload["messages"]}
    limit = payload.get("max_completion_tokens", payload.get("max_tokens"))
    if limit is not None:
        body["max_completion_tokens" if kind == "openai" else "max_tokens"] = limit
    if kind == "compatible" and payload.get("temperature") is not None:
        body["temperature"] = payload["temperature"]

    try:
        base = OPENAI_BASE_URL if kind == "openai" else normalize_base_url(config.get("base_url"))
        if key.startswith("sk-or-") and base != "https://openrouter.ai/api/v1":
            return "", "OpenRouter 密钥与当前接口不匹配，已取消请求"
        async with aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(resolver=_PublicResolver(), use_dns_cache=False),
            cookie_jar=aiohttp.DummyCookieJar(), trust_env=False, auto_decompress=False,
            timeout=aiohttp.ClientTimeout(total=300, connect=20),
        ) as session:
            async with session.post(
                base + _CHAT_PATH, json=body, allow_redirects=False,
                headers={"Authorization": f"Bearer {key}", "Accept-Encoding": "identity"},
            ) as response:
                if response.status != 200:
                    return "", f"HTTP {response.status}"
                raw = bytearray()
                async for chunk in response.content.iter_chunked(65536):
                    if len(raw) + len(chunk) > _MAX_RESPONSE:
                        return "", "模型返回内容过大"
                    raw.extend(chunk)
        text, error = _completion(json.loads(raw), require_stop)
        if key in text:
            return "", "模型返回内容异常"
        return text, error
    except _InvalidEndpoint as exc:
        return "", str(exc)
    except asyncio.TimeoutError:
        return "", "模型请求超时，请稍后重试"
    except (ValueError, TypeError, RecursionError):
        return "", "模型接口返回格式无效"
    except (aiohttp.ClientError, OSError):
        return "", "无法连接模型服务，请检查接口地址和网络"
