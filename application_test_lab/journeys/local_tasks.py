"""Bounded local runtime work, independent of model profiles and token budgets."""
from concurrent.futures import ThreadPoolExecutor


def worker(ex, callback, *, operation, timeout_seconds=90):
    pool = ThreadPoolExecutor(max_workers=1, thread_name_prefix="live-local-task")
    # Callers supply a bounded operation. Keep its files and settings alive until
    # it has stopped, including when the presentation is cancelled.
    ex.defer(pool.shutdown, wait=True, cancel_futures=True)
    with ex.performance.measure(operation):
        future = pool.submit(callback)
        yield ex.wait(future.done, "Local runtime operation completed", timeout_seconds)
        return future.result()
