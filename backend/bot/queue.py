import asyncio

from bot.logger import logger
from bot.worker_health import send_heartbeat


send_queue = asyncio.Queue()


async def add_send_task(func, *args, **kwargs):
    await send_queue.put((func, args, kwargs))


async def send_worker():
    logger.info("发送队列已启动")
    with send_heartbeat.running():
        while True:
            try:
                # Idle is healthy. Never time out the delivery itself.
                async with asyncio.timeout(5):
                    func, args, kwargs = await send_queue.get()
            except TimeoutError:
                send_heartbeat.beat()
                continue
            send_heartbeat.beat(busy=True)
            try:
                await func(*args, **kwargs)
            except Exception as e:
                logger.exception(e)
            finally:
                send_queue.task_done()
                send_heartbeat.beat()

            await asyncio.sleep(2)
