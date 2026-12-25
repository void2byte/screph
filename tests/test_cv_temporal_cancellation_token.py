"""Stop is idempotent, reentrant and releases completed run resources."""

from concurrent.futures import ThreadPoolExecutor
import gc
from threading import Barrier, Thread
import weakref

import pytest

from screen_selector.cv.temporal import TemporalCancellationToken
from tests.test_cv_temporal_runner import _Processor, _Reader, _run, _snapshot


def test_repeated_stop_notifies_registered_callback_once():
    token, calls = TemporalCancellationToken(), []
    token.register(lambda: calls.append("closed"))
    token.cancel()
    requested_at = token.cancel_requested_at
    token.cancel()
    assert token.is_cancelled
    assert calls == ["closed"]
    assert token.cancel_requested_at == requested_at


def test_concurrent_stop_notifies_registered_callback_once():
    token, calls, barrier = TemporalCancellationToken(), [], Barrier(4)
    token.register(lambda: calls.append("closed"))

    def stop():
        barrier.wait(timeout=5)
        token.cancel()

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [pool.submit(stop) for _ in range(4)]
        for future in futures:
            future.result(timeout=5)
    assert token.is_cancelled and token.cancel_requested_at is not None
    assert calls == ["closed"]


def test_stop_callback_can_register_a_late_callback():
    token, calls = TemporalCancellationToken(), []

    def close():
        calls.append("first")
        token.register(lambda: calls.append("late"))

    token.register(close)
    worker = Thread(target=token.cancel, daemon=True)
    worker.start()
    worker.join(timeout=5)
    assert not worker.is_alive(), "Stop callbacks must execute outside the token lock"
    assert calls == ["first", "late"]


@pytest.mark.parametrize("fail_at", [None, 0])
def test_terminal_run_releases_reader_even_when_token_is_retained(fail_at):
    snapshot, token = _snapshot(1), TemporalCancellationToken()
    reader, processor = _Reader(snapshot, fail_at=fail_at), _Processor()
    ref = weakref.ref(reader)
    _run(snapshot, reader, processor, token=token)
    assert len(reader.close_reasons) == 1
    del reader
    gc.collect()
    assert ref() is None
    assert not token.is_cancelled
