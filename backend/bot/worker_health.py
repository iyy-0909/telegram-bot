"""Process-local liveness. Only the worker itself advances its heartbeat."""
from contextlib import contextmanager
from datetime import datetime
from time import monotonic


HEARTBEAT_TIMEOUT = 30
SEND_TIMEOUT = 600
JOB_ERROR_WINDOW = 60
# This module loads with bot.queue, before recovery. The API is imported
# later, possibly after a restored clone has begun a legitimate delivery.
PROCESS_STARTED = datetime.utcnow()


class WorkerHeartbeat:
    def __init__(self):
        self.created_at = monotonic()
        self.last_tick = None
        self.stopped = False
        self.error = False
        self.busy = False
        self.job_error_until = None

    @contextmanager
    def running(self):
        self.stopped = False
        self.job_error_until = None
        self.beat()
        try:
            yield
        finally:
            self.stopped = True

    def beat(self, *, error=False, busy=False):
        self.last_tick = monotonic()
        self.error = error
        self.busy = busy

    def job_failed(self):
        # A healthy poll or a successful sibling does not resolve another
        # slot's exception. A delivery must never advance the polling clock.
        self.job_error_until = monotonic() + JOB_ERROR_WINDOW

    def snapshot(self):
        now = monotonic()
        age = None if self.last_tick is None else max(0, int(now - self.last_tick))
        if self.stopped:
            state = "stopped"
        elif age is None:
            state = "starting" if now - self.created_at < HEARTBEAT_TIMEOUT else "stopped"
        elif age >= (SEND_TIMEOUT if self.busy else HEARTBEAT_TIMEOUT):
            state = "stale"
        elif self.error or (self.job_error_until is not None and now < self.job_error_until):
            state = "error"
        else:
            state = "healthy"
        return {"state": state, "heartbeat_age_seconds": age}


send_heartbeat = WorkerHeartbeat()
scheduler_heartbeat = WorkerHeartbeat()
