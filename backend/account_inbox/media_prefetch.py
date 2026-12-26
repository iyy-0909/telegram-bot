"""Small, best-effort attachment downloads for the live inbox."""
import asyncio

from bot.logger import logger


class MediaPrefetch:
    """Bound queued and active jobs together. A full queue falls back to on-demand loading."""

    def __init__(self, *, capacity=16, concurrency=2, timeout=15, max_bytes=4 * 1024 * 1024):
        self.capacity = capacity
        self.max_bytes = max_bytes
        self.timeout = timeout
        self._slots = asyncio.Semaphore(concurrency)
        self._pending = {}

    def submit(self, key, size, download):
        if type(size) is not int or not 0 < size <= self.max_bytes:
            return
        if key in self._pending or len(self._pending) >= self.capacity:
            return
        deadline = asyncio.get_running_loop().time() + self.timeout
        task = asyncio.create_task(self._run(download, deadline))
        self._pending[key] = task
        # Also releases a job cancelled before it first runs.
        task.add_done_callback(lambda done: self._release(key, done))

    async def _run(self, download, deadline):
        try:
            # Queue wait and transfer share one budget.
            async with asyncio.timeout_at(deadline):
                async with self._slots:
                    if asyncio.get_running_loop().time() >= deadline:
                        return ""
                    return await download()
        except Exception as exc:
            logger.warning("私信附件预取未完成，打开时可重试 | error=%s", type(exc).__name__)
            return ""

    def _release(self, key, task):
        if self._pending.get(key) is task:
            del self._pending[key]

    def pending(self, key):
        return self._pending.get(key)

    def discard_account(self, account_id):
        for key, task in list(self._pending.items()):
            if key[1] == account_id:
                task.cancel()
                self._release(key, task)

    async def close(self):
        tasks = list(self._pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
