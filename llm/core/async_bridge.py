"""Owned coroutine execution for synchronous and cancellable LLM adapters."""

from __future__ import annotations

import asyncio
from contextlib import suppress


def run_sync(coroutine):
    try:
        asyncio.get_running_loop()
    except RuntimeError:
        return asyncio.run(coroutine)
    coroutine.close()
    raise RuntimeError("Use the asynchronous LLM API inside a running event loop")


async def await_with_cancellation(coroutine, cancel_requested=None):
    task = asyncio.create_task(coroutine)
    try:
        while True:
            if cancel_requested is not None and cancel_requested():
                raise asyncio.CancelledError()
            done, _ = await asyncio.wait({task}, timeout=0.2)
            if done:
                return task.result()
    finally:
        if not task.done():
            task.cancel()
            with suppress(asyncio.CancelledError, Exception):
                await _await_owned_task(task)


async def finish_cleanup(coroutine):
    """Finish resource cleanup before propagating any caller cancellation."""
    return await _await_owned_task(asyncio.create_task(coroutine))


async def _await_owned_task(task):
    interrupted = False
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError:
            # A second cancel must not be delivered into a provider's finally
            # block, nor let the owner return while that cleanup still runs.
            interrupted = True
        except Exception:
            break
    if interrupted:
        with suppress(asyncio.CancelledError, Exception):
            task.result()
        raise asyncio.CancelledError()
    return task.result()
