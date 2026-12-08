import asyncio
import logging
import time
from concurrent.futures import ThreadPoolExecutor
from typing import Any, Callable

log = logging.getLogger(__name__)

# Priority constants — lower number runs first
PRIORITY_STATS   = 1
PRIORITY_WELCOME = 2

# Timeouts
_RENDER_TIMEOUT  = 45   # seconds before a single render is force-cancelled
_STUCK_THRESHOLD = 120  # seconds before a worker is considered stuck by the watchdog

# Dedicated DB thread pool — never shared with image rendering
_DB_EXECUTOR = ThreadPoolExecutor(max_workers=18, thread_name_prefix="db_worker")


class _PriorityImageQueue:
    """
    3-worker priority queue for Pillow rendering.

    Callers with priority=PRIORITY_STATS (1) are served before
    priority=PRIORITY_WELCOME (2) when the queue has backlog.

    Each render is wrapped in asyncio.wait_for(_RENDER_TIMEOUT) so a hung
    PIL call frees the worker coroutine after 45 s.  A background watchdog
    checks every 30 s and cancels + restarts any worker that has been
    running longer than _STUCK_THRESHOLD, replacing the thread executor if
    all threads appear exhausted.
    """

    MAX_WORKERS = 3

    def __init__(self) -> None:
        self._executor   = ThreadPoolExecutor(max_workers=self.MAX_WORKERS, thread_name_prefix="img_render")
        self._queue: asyncio.PriorityQueue | None = None
        self._seq        = 0
        self.active_count = 0
        self.peak_active  = 0
        self._worker_tasks:      list[asyncio.Task]        = []
        self._worker_started_at: list[float | None]        = []

    def start(self) -> None:
        """Spin up worker coroutines + watchdog. Call once from setup_hook."""
        self._queue = asyncio.PriorityQueue()
        self._worker_started_at = [None] * self.MAX_WORKERS
        self._worker_tasks = [
            asyncio.create_task(self._worker(i), name=f"img_worker_{i}")
            for i in range(self.MAX_WORKERS)
        ]
        asyncio.create_task(self._watchdog(), name="img_watchdog")

    async def _worker(self, idx: int) -> None:
        while True:
            priority, seq, renderer, data, fut = await self._queue.get()
            if fut.cancelled():
                self._queue.task_done()
                continue

            self.active_count += 1
            if self.active_count > self.peak_active:
                self.peak_active = self.active_count
            self._worker_started_at[idx] = time.monotonic()
            loop = asyncio.get_running_loop()
            try:
                result = await asyncio.wait_for(
                    loop.run_in_executor(self._executor, renderer, data),
                    timeout=_RENDER_TIMEOUT,
                )
                if not fut.cancelled():
                    fut.set_result(result)
            except asyncio.TimeoutError:
                log.error("worker %d: render timed out after %ds — skipping", idx, _RENDER_TIMEOUT)
                if not fut.cancelled():
                    fut.set_exception(RuntimeError(f"Render timed out after {_RENDER_TIMEOUT}s"))
            except Exception as exc:
                if not fut.cancelled():
                    fut.set_exception(exc)
            finally:
                self._worker_started_at[idx] = None
                self.active_count -= 1
                self._queue.task_done()

    async def _watchdog(self) -> None:
        """Every 30 s, cancel and restart any worker stuck beyond _STUCK_THRESHOLD."""
        while True:
            await asyncio.sleep(30)
            now       = time.monotonic()
            stuck_ids = [
                i for i, t in enumerate(self._worker_started_at)
                if t is not None and (now - t) > _STUCK_THRESHOLD
            ]
            for i in stuck_ids:
                elapsed = round(now - self._worker_started_at[i], 1)
                log.warning("worker %d stuck for %.1fs — cancelling and restarting", i, elapsed)
                self._worker_tasks[i].cancel()
                self._worker_tasks[i] = asyncio.create_task(
                    self._worker(i), name=f"img_worker_{i}"
                )

            if len(stuck_ids) >= self.MAX_WORKERS:
                # All threads are likely exhausted — replace the executor so new
                # threads can be created (stuck threads keep running in the bg).
                log.warning("all image workers stuck — replacing thread executor")
                old = self._executor
                self._executor = ThreadPoolExecutor(
                    max_workers=self.MAX_WORKERS, thread_name_prefix="img_render"
                )
                old.shutdown(wait=False)

    def status(self) -> dict:
        """Return a health snapshot — useful for /about or admin diagnostics."""
        now = time.monotonic()
        workers = []
        for i, started in enumerate(self._worker_started_at):
            if started is None:
                workers.append({"id": i, "state": "idle"})
            else:
                elapsed = round(now - started, 1)
                state   = "stuck" if elapsed > _STUCK_THRESHOLD else "running"
                workers.append({"id": i, "state": state, "elapsed_s": elapsed})
        return {
            "queue_pending": self._queue.qsize() if self._queue else 0,
            "active":        self.active_count,
            "peak_active":   self.peak_active,
            "workers":       workers,
            "healthy":       all(w["state"] != "stuck" for w in workers),
        }

    async def render(
        self,
        renderer: Callable,
        data: Any,
        priority: int = PRIORITY_STATS,
    ) -> Any:
        if self._queue is None:
            raise RuntimeError("PriorityImageQueue not started — call start() in setup_hook")
        self._seq += 1
        loop = asyncio.get_running_loop()
        fut  = loop.create_future()
        await self._queue.put((priority, self._seq, renderer, data, fut))
        return await fut


IMAGE_QUEUE = _PriorityImageQueue()

# Direct executor reference kept for backward compat (help card, etc.)
_EXECUTOR = IMAGE_QUEUE._executor


async def render_image_async(
    renderer: Callable,
    data: Any,
    priority: int = PRIORITY_STATS,
) -> Any:
    return await IMAGE_QUEUE.render(renderer, data, priority)
