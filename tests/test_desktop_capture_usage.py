"""One desktop owner shared by recording and short-lived screenshot requests."""
import threading
import time

import pytest

from screph_capture.desktop_capture_usage import DesktopCaptureUsage
from screph_capture.contracts import FramePacket, PhysicalRect


RECT = PhysicalRect(0, 0, 2, 2)


class Session:
    backend_id = "windows-capture-desktop"

    def __init__(self):
        self.prepares = []
        self.closes = 0
        self.packet = FramePacket(1, 20_000_000_000, 2, 2, 8, bytes(16), "region", "")
        self.entered = threading.Event()

    def set_target_fps(self, fps):
        self.fps = fps

    def prepare_rect(self, rect, **kwargs):
        self.prepares.append(rect)
        self.entered.set()
        return self.packet is not None

    def capture_rect(self, rect, *, after_ns=0, **kwargs):
        return self.packet if self.packet is not None and self.packet.captured_at_ns > after_ns else None

    def request_close(self):
        pass

    def close(self):
        self.closes += 1

    def get_diagnostics(self):
        return {}


def wait_for(predicate):
    deadline = time.monotonic()+2
    while not predicate():
        assert time.monotonic() < deadline
        time.sleep(.005)


def test_repeated_screenshots_reuse_owner_until_bounded_expiry():
    session = Session()
    usage = DesktopCaptureUsage(session, warm_seconds=.05)
    try:
        for _ in range(2):
            lease = usage.lease(fps=4)
            assert lease.capture_rect(RECT) is session.packet
            lease.release(warm=True)
        assert session.closes == 0 and usage.snapshot()["warm_pending"]
        wait_for(lambda: session.closes == 1 and not usage.snapshot()["closing"])
        assert not usage.snapshot()["source_owned"]
    finally:
        assert usage.close()


def test_recording_and_screenshot_release_independently_and_conflicting_target_is_rejected():
    session = Session()
    usage = DesktopCaptureUsage(session)
    record = usage.lease(fps=4)
    screenshot = usage.lease(fps=4)
    try:
        assert record.prepare_rect(RECT)
        assert screenshot.capture_rect(RECT) is session.packet
        screenshot.release(warm=True)
        usage.cancel_warm()
        assert session.closes == 0 and usage.snapshot()["users"] == 1
        with pytest.raises(RuntimeError, match="different target"):
            usage.lease(fps=4).prepare_rect(PhysicalRect(1, 1, 2, 2))
        with pytest.raises(RuntimeError, match="frame rate"):
            usage.lease(fps=8).prepare_rect(RECT)
        assert record.capture_rect(RECT) is session.packet
        record.close()
        wait_for(lambda: session.closes == 1)
    finally:
        assert usage.close()


def test_source_change_revokes_existing_lease_and_ends_warm_acquisition():
    session = Session()
    usage = DesktopCaptureUsage(session)
    lease = usage.lease()
    lease.prepare_rect(RECT)
    usage.invalidate()
    wait_for(lambda: not usage.snapshot()["closing"])
    try:
        with pytest.raises(RuntimeError, match="invalidated"):
            lease.capture_rect(RECT)
        assert session.closes == 1
        lease.close()
        assert usage.lease().capture_rect(RECT) is session.packet
    finally:
        assert usage.close()


@pytest.mark.parametrize("ending", ["success", "cancel", "timeout", "invalidate"])
def test_single_shot_waits_after_hide_and_releases_only_its_scoped_lease(monkeypatch, ending):
    from screen_selector.capture.application import single_shot_capture as shot

    session = Session()
    session.packet = None
    usage = DesktopCaptureUsage(session)
    snapshot = shot.ScreenshotTarget(shot.CaptureTarget("region", RECT), "selected_region", (),
                                     session.backend_id, 4)
    # Windows Python3.12 monotonic uses GetTickCount64; native WGC is QPC.
    monkeypatch.setattr(shot.time, "monotonic_ns", lambda: 9_000_000_000)
    monkeypatch.setattr(shot.time, "perf_counter_ns", lambda: 10_000_000_000)
    flush = lambda: 0
    monkeypatch.setattr(shot.os, "name", "nt")
    import ctypes
    monkeypatch.setattr(ctypes.windll.dwmapi, "DwmFlush", flush)
    job = shot.SingleShotCapture(snapshot, desktop_usage=usage, timeout_seconds=.08)
    try:
        job.start()
        assert session.entered.wait(1)
        if ending == "success":
            # A delayed callback with native pre-hide pixels must remain inadmissible.
            session.packet = FramePacket(1, 9_500_000_000, 2, 2, 8, bytes(16), "region", "")
            time.sleep(.02)
            assert not job.done.is_set()
            session.packet = FramePacket(2, 10_020_000_000, 2, 2, 8, bytes(16), "region", "")
        elif ending == "cancel":
            job.cancel()
        elif ending == "invalidate":
            usage.invalidate()
        assert job.done.wait(1)
        job.thread.join(1)
        assert job.released.is_set() and not job.thread.is_alive()
        assert usage.snapshot()["users"] == 0
        if ending == "success":
            assert job.frame is session.packet and job.error is None
            assert job.retained_source["source_owned"] and job.retained_source["warm_pending"]
            assert session.closes == 0
        else:
            assert job.frame is None and job.error is not None
            wait_for(lambda: not usage.snapshot()["closing"])
    finally:
        job.cancel()
        job.thread.join(1)
        assert usage.close()


def test_cancelled_expiry_callback_cannot_close_a_new_warm_lease(monkeypatch):
    from screph_capture import desktop_capture_usage as module

    timers = []
    class Timer:
        def __init__(self, delay, callback, args):
            self.callback, self.args = callback, args
            timers.append(self)
        def start(self): pass
        def cancel(self): pass  # Model an already entered Timer callback.
    monkeypatch.setattr(module.threading, "Timer", Timer)
    session = Session()
    usage = DesktopCaptureUsage(session)
    first = usage.lease()
    first.prepare_rect(RECT)
    first.release(warm=True)
    second = usage.lease()
    second.prepare_rect(RECT)
    second.release(warm=True)
    timers[0].callback(*timers[0].args)
    assert session.closes == 0 and usage.snapshot()["warm_pending"]
    timers[1].callback(*timers[1].args)
    wait_for(lambda: not usage.snapshot()["closing"])
    assert session.closes == 1 and not usage.snapshot()["source_owned"]
    assert usage.close()


def test_failed_close_is_bounded_retains_owner_and_requires_explicit_retry():
    session = Session()
    def close():
        session.closes += 1
        if session.closes == 1:
            raise RuntimeError("driver still owns source")
    session.close = close
    usage = DesktopCaptureUsage(session)
    lease = usage.lease()
    lease.prepare_rect(RECT)
    lease.close()
    wait_for(lambda: not usage.snapshot()["closing"])
    time.sleep(.03)
    assert session.closes == 1
    assert usage.snapshot()["source_owned"]
    assert usage.snapshot()["cleanup_error"] == "driver still owns source"
    with pytest.raises(RuntimeError, match="cleanup unresolved"):
        usage.lease().prepare_rect(RECT)
    assert usage.close()  # Explicit owner retry; no automatic background retry.
    assert session.closes == 2 and not usage.snapshot()["source_owned"]
