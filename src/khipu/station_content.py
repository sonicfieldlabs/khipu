"""Bounded content work: fresh owner checks, no authorization cache or unbounded queue."""

from __future__ import annotations

import asyncio
import threading
import time
from concurrent.futures import ThreadPoolExecutor

WORKERS = 8
BUDGET_SECONDS = 4.0
_pool = ThreadPoolExecutor(max_workers=WORKERS, thread_name_prefix="station-content")
_slots = threading.BoundedSemaphore(WORKERS)


async def resolve(service, refs: list[dict], settings: dict, *, budget=BUDGET_SECONDS) -> dict:
    started = time.monotonic()
    end = started + budget
    results = [
        {"ref": ref, "state": "unavailable", "reason": "Content budget exhausted; retry"}
        for ref in refs
    ]
    pending = iter(enumerate(refs))

    def read(ref):
        service.reads.deadline.at = end
        try:
            return service.content(ref, settings)
        finally:
            service.reads.deadline.at = None
            _slots.release()

    async def worker():
        for index, ref in pending:
            if time.monotonic() >= end or not _slots.acquire(blocking=False):
                return
            try:
                future = _pool.submit(read, ref)
            except BaseException:
                _slots.release()
                raise
            try:
                # Shield keeps a submitted job responsible for releasing its slot.
                value = await asyncio.shield(asyncio.wrap_future(future))
                if time.monotonic() <= end:
                    results[index] = value
            except Exception:
                results[index] = {
                    "ref": ref,
                    "state": "unavailable",
                    "reason": "Content owner unavailable; retry",
                }

    tasks = [asyncio.create_task(worker()) for _ in range(min(WORKERS, len(refs)))]
    try:
        await asyncio.wait_for(asyncio.gather(*tasks), timeout=budget)
    except TimeoutError:
        pass
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    return {
        "contract": "telar/station-content/v1",
        "audience": "local",
        "items": results,
        "partial": any(row.get("state") == "unavailable" for row in results),
        "elapsed_ms": round((time.monotonic() - started) * 1000, 3),
        "budget_ms": budget * 1000,
    }
