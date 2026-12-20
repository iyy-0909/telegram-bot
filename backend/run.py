import asyncio
import os
import uvicorn

from bot.queue import send_worker
from bot.clone_manager import clone_manager
from accounts.manager import account_manager
from bot.handlers import register_handlers
from bot.logger import logger
from bot.support_bot import start_support_polling
from bot.control_bot import start_control_polling
from bot.listener_health import start_listener_health_worker
from bot.free_plan_ads import start_free_plan_advertisement_worker
from bot.scheduled_tasks import scheduled_task_worker
from bot.runtime_access_guard import (
    enforce_runtime_access_state,
    start_runtime_access_guard,
)
from notification import start_notification_service
from auto_reply import start_account_auto_reply_service
from account_inbox import start_account_inbox_service
from init_db import init_db
from utils.proxy_utils import cleanup_local_proxy_env_vars


async def start_bot():
    await account_manager.load_accounts()
    start_notification_service(account_manager)
    start_account_auto_reply_service(account_manager)
    start_account_inbox_service(account_manager)

    logger.info("账号池加载完成")

    register_handlers()

    logger.info("实时监听已启动")


async def start_api():
    config = uvicorn.Config(
        "api.server:app",
        host=os.getenv("APP_HOST", "0.0.0.0"),
        port=int(os.getenv("APP_PORT", "8000")),
        reload=False,
        access_log=False,
    )

    server = uvicorn.Server(config)

    await server.serve()


async def main():
    cleanup_local_proxy_env_vars()
    init_db()
    enforce_runtime_access_state()

    await start_bot()

    asyncio.create_task(send_worker())
    await clone_manager.restore_running_tasks()
    start_support_polling()
    start_control_polling()
    start_listener_health_worker()
    start_free_plan_advertisement_worker()
    start_runtime_access_guard()

    scheduler = asyncio.create_task(scheduled_task_worker())
    try:
        await start_api()
    finally:
        scheduler.cancel()
        await asyncio.gather(scheduler, return_exceptions=True)


if __name__ == "__main__":
    asyncio.run(main())
