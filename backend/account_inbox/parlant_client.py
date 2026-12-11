import asyncio
import logging
from urllib.parse import quote

import aiohttp


AGENT_ID = "inbox-draft"
logger = logging.getLogger(__name__)


async def wait_for_accounting(client, session_url, trace_id):
    # "ready" precedes Parlant's final session write. Wait for its usage record
    # before releasing the session, so finalization can complete normally.
    for _ in range(20):
        async with client.get(session_url, timeout=3, raise_for_status=True) as response:
            if trace_id in (await response.json()).get("usage", {}):
                return
        await asyncio.sleep(0.5)


async def generate_with_parlant(base_url, instructions, transcript, token=None):
    """Run one isolated draft turn. Nothing from the session is sent to Telegram."""
    sessions_url = base_url.rstrip("/") + "/sessions"
    headers = {"Authorization": f"Bearer {token}"} if token else {}
    timeout = aiohttp.ClientTimeout(total=65, connect=5)
    try:
        async with aiohttp.ClientSession(headers=headers, timeout=timeout) as client:
            async with client.post(sessions_url, params={"allow_greeting": "false"}, json={
                "agent_id": AGENT_ID,
                "metadata": {"operator_instructions": instructions, "transcript": transcript},
            }, raise_for_status=True) as response:
                session_id = (await response.json())["id"]
            session_url = sessions_url + "/" + quote(session_id, safe="")
            events_url = session_url + "/events"
            trace_id = None
            try:
                async with asyncio.timeout(210):
                    async with client.post(events_url, json={
                        "source": "customer", "kind": "message",
                        "message": "请按客服主管的任务要求，使用本次提供的对话记录生成结果。只输出最终正文。",
                    }, raise_for_status=True) as response:
                        offset = (await response.json())["offset"] + 1
                    parts = []
                    while True:
                        async with client.get(events_url, params={
                            "min_offset": offset, "kinds": "message,status", "wait_for_data": 40,
                        }) as response:
                            if response.status == 504:
                                continue
                            response.raise_for_status()
                            events = await response.json()
                        for event in events:
                            offset = event["offset"] + 1
                            data = event["data"]
                            if event["kind"] == "message" and event["source"] == "ai_agent":
                                if message := (data.get("message") or "").strip():
                                    parts.append(message)
                            elif event["kind"] == "status":
                                if data.get("status") in {"error", "cancelled"}:
                                    raise ValueError("Parlant 生成失败，请检查 Agent 的模型配置")
                                if data.get("status") == "ready":
                                    trace_id = event.get("trace_id")
                                    if not parts:
                                        raise ValueError("Parlant 没有生成回复")
                                    return "\n".join(parts)
            finally:
                # Dispose only of the transient draft session created by this request.
                try:
                    if trace_id:
                        await wait_for_accounting(client, session_url, trace_id)
                except (aiohttp.ClientError, TimeoutError):
                    logger.warning("无法获取 Parlant 草稿会话结束状态")
                try:
                    async with client.delete(session_url, timeout=5) as response:
                        if response.status != 404:
                            response.raise_for_status()
                except (aiohttp.ClientError, TimeoutError):
                    logger.warning("Parlant 临时草稿会话回收失败")
    except TimeoutError as exc:
        raise ValueError("Parlant 生成超时，请重试") from exc
    except aiohttp.ClientResponseError as exc:
        raise ValueError(f"Parlant 服务请求失败（HTTP {exc.status}）") from exc
    except aiohttp.ClientError as exc:
        raise ValueError("无法连接 Parlant，请检查服务地址和运行状态") from exc
