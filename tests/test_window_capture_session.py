"""Bounded session ownership without Qt, X11, real capture or platform routing."""
from __future__ import annotations

from collections import deque
from dataclasses import replace
from pathlib import Path
import subprocess
import sys
import threading
import time
import uuid
import weakref

import pytest

from screph_capture import window_capture_session as module
from screph_capture.contracts import (
    CaptureBackendUnavailableError, CaptureCancelledError, CaptureFramePendingError,
    CaptureFrameTimeoutError, CaptureTargetUnavailableError, FramePacket, PhysicalRect,
)
from screph_capture.window_contracts import MAX_WINDOW_ROWS, WindowFrame, WindowInfo
from screph_capture.window_target import WindowReference


def wait_until(predicate, *, timeout=2.0):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("bounded fixture deadline expired")
        time.sleep(.002)


def ready(ticket):
    wait_until(lambda: ticket.done)
    result = ticket.poll()
    assert result is not None
    assert (result.request_id, result.operation, result.epoch, result.selection_revision) == (
        ticket.request_id, ticket.operation, ticket.epoch, ticket.selection_revision,
    )
    return result


def stopped(session):
    wait_until(lambda: not session.snapshot()["thread_alive"])
    return session.snapshot()


class FakeProvider:
    error_codes = frozenset({"fixture_pending", "fixture_stale", "fixture_backend", "fixture_terminal"})

    def __init__(self, *, authority=None, close_outcomes=()):
        self.authority = authority or uuid.uuid4().hex
        self.windows = {
            number: WindowInfo(
                WindowReference("x11", self.authority, f"{number:032x}", number),
                20, f"Fixture {number}", "Fixture", True, False,
                PhysicalRect(-20, 15, 3, 2), 1,
            )
            for number in (10, 11)
        }
        self.calls = []
        self.handlers = {}
        self.close_outcomes = deque(close_outcomes)
        self.sequence = 0
        self.frame_waits = []

    def _called(self, operation, *, timeout, cancelled=None, **arguments):
        self.calls.append((operation, threading.get_ident(), timeout, arguments))
        if operation in self.handlers:
            return self.handlers[operation](timeout=timeout, cancelled=cancelled, **arguments)

    def open(self, *, timeout, cancelled):
        self._called("open", timeout=timeout, cancelled=cancelled)

    def enumerate_windows(self, exclude_process_id=None, *, timeout, cancelled):
        result = self._called("enumerate", timeout=timeout, cancelled=cancelled,
                              exclude_process_id=exclude_process_id)
        return list(self.windows.values()) if result is None else result

    def foreground_window(self, exclude_process_id=None, *, timeout, cancelled):
        result = self._called("foreground", timeout=timeout, cancelled=cancelled,
                              exclude_process_id=exclude_process_id)
        return self.windows[10] if result is None else result

    def resolve(self, reference, *, timeout, cancelled):
        result = self._called("resolve", timeout=timeout, cancelled=cancelled, reference=reference)
        if result is not None:
            return result
        window = self.windows.get(reference.native_id)
        if window is None or window.reference != reference:
            error = CaptureTargetUnavailableError("private native details")
            error.code = "fixture_stale"
            raise error
        return window

    def capture(self, reference, *, cursor_capture, timeout, cancelled, after_ns=0, frame_wait=0.0):
        self.frame_waits.append(frame_wait)
        result = self._called("capture", timeout=timeout, cancelled=cancelled,
                              reference=reference, cursor_capture=cursor_capture, after_ns=after_ns)
        return self.frame(reference) if result is None else result

    def suspend_capture(self, *, timeout, cancelled):
        return self._called("suspend_capture", timeout=timeout, cancelled=cancelled)

    def frame(self, reference, *, frame_type=WindowFrame):
        self.sequence += 1
        window = self.windows[reference.native_id]
        return frame_type(window, FramePacket(
            self.sequence, 50 + self.sequence, 3, 2, 12, b"\x00" * 24,
            "window", reference.source_id,
        ))

    def close(self, timeout):
        self._called("close", timeout=timeout)
        outcome = self.close_outcomes.popleft() if self.close_outcomes else True
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class BlockingCall:
    def __init__(self, *, result=None, cancelled_error=True):
        self.entered = threading.Event()
        self.release = threading.Event()
        self.cancel_observed = threading.Event()
        self.result = result
        self.cancelled_error = cancelled_error

    def __call__(self, *, timeout, cancelled, **_arguments):
        self.entered.set()
        deadline = time.monotonic() + timeout
        while not self.release.wait(.003):
            if cancelled is not None and cancelled():
                self.cancel_observed.set()
                if self.cancelled_error:
                    raise CaptureCancelledError("private cancellation details")
            if time.monotonic() >= deadline:
                raise CaptureFrameTimeoutError("private timeout details")
        return self.result


@pytest.fixture
def sessions():
    owners = []

    def create(provider=None, **options):
        provider = provider or FakeProvider()
        session = module.WindowCaptureSession(provider_factory=lambda: provider, **options)
        owners.append(session)
        return session, provider

    yield create
    for session in owners:
        session.request_close()
        stopped(session)
        if not session.snapshot()["cleanup_complete"]:
            assert session.retry_cleanup(timeout=.1)
            stopped(session)
        assert session.snapshot()["cleanup_complete"]


def opened(sessions, provider=None, **options):
    session, provider = sessions(provider, **options)
    assert ready(session.open()).ok
    return session, provider


def selected(sessions, provider=None, **options):
    session, provider = opened(sessions, provider, **options)
    reference = provider.windows[10].reference
    assert ready(session.select(reference)).ok
    return session, provider, reference


def raises(error):
    def fail(**_arguments):
        raise error
    return fail


def test_selected_info_is_cached_only_for_current_acknowledged_selection(sessions):
    session, provider, reference = selected(sessions)
    assert session.snapshot()["selected_info"] is provider.windows[10]
    provider.windows[11] = replace(provider.windows[11], geometry_revision=5)
    assert ready(session.resolve(provider.windows[11].reference)).ok
    assert session.snapshot()["selected_info"] is provider.windows[10]
    provider.windows[10] = replace(provider.windows[10], geometry_revision=2)
    assert ready(session.resolve(reference)).ok
    assert session.snapshot()["selected_info"] is provider.windows[10]
    provider.windows[10] = replace(provider.windows[10], geometry_revision=3)
    assert ready(session.capture()).ok
    assert session.snapshot()["selected_info"] is provider.windows[10]
    assert ready(session.select(None)).ok
    assert session.snapshot()["selected_info"] is None


def test_frame_boundary_is_forwarded_and_provider_cannot_publish_an_older_frame(sessions):
    session, provider, reference = selected(sessions)
    assert ready(session.capture(after_ns=50)).ok
    assert provider.calls[-1][3]["after_ns"] == 50
    result = ready(session.capture(after_ns=100))
    assert not result.ok and result.terminal
    assert result.value is None


@pytest.mark.parametrize("boundary", [-1, True, 1.0, float("inf"), 2**63])
def test_invalid_frame_boundary_never_reaches_provider(sessions, boundary):
    session, provider, reference = selected(sessions)
    before = len(provider.calls)
    with pytest.raises(ValueError, match="boundary"):
        session.capture(after_ns=boundary)
    assert len(provider.calls) == before


def test_late_resolve_cannot_refresh_new_selection_metadata(sessions):
    session, provider, reference = selected(sessions)
    old = BlockingCall(result=replace(provider.windows[10], geometry_revision=8))
    provider.handlers["resolve"] = old
    resolving = session.resolve(reference)
    assert old.entered.wait(.5)
    selecting = session.select(provider.windows[11].reference)
    assert session.snapshot()["selected_info"] is None
    del provider.handlers["resolve"]
    old.release.set()
    assert ready(resolving).ok
    assert ready(selecting).ok
    assert session.snapshot()["selected_info"] is provider.windows[11]


@pytest.mark.parametrize("changed", ["epoch", "revision", "reference"])
def test_capture_expectations_reject_before_queue_or_native_io(sessions, changed):
    session, provider, reference = selected(sessions)
    state = session.snapshot()
    arguments = {
        "expected_epoch": state["epoch"],
        "expected_selection_revision": state["selection_revision"],
        "expected_reference": reference,
    }
    if changed == "epoch":
        arguments["expected_epoch"] += 1
    elif changed == "revision":
        arguments["expected_selection_revision"] += 1
    else:
        arguments["expected_reference"] = replace(reference, token="f" * 32)
    calls = tuple(provider.calls)
    ticket = session.capture(**arguments)
    assert ticket.done and ticket.poll().error_kind == "stale"
    assert not session.snapshot()["capture_pending"] and tuple(provider.calls) == calls


def test_capture_requires_complete_expectation_and_rejects_same_reference_reselection(sessions):
    session, provider, reference = selected(sessions)
    state = session.snapshot()
    with pytest.raises(ValueError):
        session.capture(expected_reference=reference)
    assert ready(session.select(reference)).ok
    assert ready(session.capture(
        expected_epoch=state["epoch"], expected_selection_revision=state["selection_revision"],
        expected_reference=reference,
    )).error_code == "window_selection_changed"
    current = session.snapshot()
    assert ready(session.capture(
        expected_epoch=current["epoch"], expected_selection_revision=current["selection_revision"],
        expected_reference=reference,
    )).ok


def test_constructor_and_poll_are_inert_and_never_inspect_provider(sessions):
    factory_calls = []
    session = module.WindowCaptureSession(provider_factory=lambda: factory_calls.append(True))
    assert session.snapshot()["state"] == "new"
    assert session.snapshot()["cleanup_complete"] is True
    assert session.snapshot()["thread_alive"] is False
    assert session.snapshot()["selected_info"] is None
    assert ready(session.capture()).error_code == "window_open_required"
    session.request_close()
    assert session.snapshot()["state"] == "closed"
    assert factory_calls == []
    assert ready(session.reopen()).error_code == "window_session_closed"


def test_all_operations_use_one_worker_and_tickets_do_not_execute_callbacks(sessions):
    factory_threads = []
    provider = FakeProvider()
    session, _ = sessions(provider)
    original = session._factory
    session._factory = lambda: (factory_threads.append(threading.get_ident()), original())[1]
    caller = threading.get_ident()
    assert ready(session.open()).ok
    catalogue = ready(session.enumerate_windows(exclude_process_id=70)).value
    assert isinstance(catalogue, tuple)
    assert ready(session.foreground_window(exclude_process_id=70)).value == provider.windows[10]
    reference = catalogue[0].reference
    assert ready(session.resolve(reference)).value.reference == reference
    assert ready(session.select(reference)).ok
    assert isinstance(ready(session.capture(cursor_capture=True)).value, WindowFrame)
    suspended = ready(session.suspend_capture())
    assert suspended.ok and suspended.value is None
    session.request_close()
    assert stopped(session)["cleanup_complete"]
    thread_ids = {call[1] for call in provider.calls}
    assert len(thread_ids) == 1
    assert caller not in thread_ids
    assert factory_threads == list(thread_ids)
    assert [call[0] for call in provider.calls] == ["open", "enumerate", "foreground", "resolve", "resolve", "capture", "suspend_capture", "close"]


def test_gui_admission_snapshot_and_poll_do_not_wait_for_blocked_native_call(sessions):
    session, provider = opened(sessions)
    blocked = BlockingCall()
    provider.handlers["enumerate"] = blocked
    ticket = session.enumerate_windows()
    assert blocked.entered.wait(.5)
    before = time.monotonic()
    assert ticket.poll() is None
    assert session.snapshot()["thread_alive"] is True
    queued = session.foreground_window()
    assert not queued.done
    assert time.monotonic() - before < .2
    blocked.release.set()
    assert ready(ticket).ok
    assert ready(queued).ok


def test_queue_bound_and_one_pending_capture_apply_before_native_dispatch(sessions):
    session, provider, _reference = selected(sessions, max_pending_requests=2)
    blocked = BlockingCall()
    provider.handlers["capture"] = blocked
    capture = session.capture()
    assert blocked.entered.wait(.5)
    assert ready(session.capture()).error_code == "window_capture_busy"
    first, second = session.enumerate_windows(), session.foreground_window()
    assert ready(session.resolve(provider.windows[11].reference)).error_code == "window_queue_full"
    assert session.snapshot()["queued_count"] == 2
    blocked.release.set()
    assert ready(capture).ok
    assert ready(first).ok and ready(second).ok
    assert sum(call[0] == "capture" for call in provider.calls) == 1


def test_queue_deadline_does_not_dispatch_or_poison_healthy_epoch(sessions):
    session, provider = opened(sessions)
    blocked = BlockingCall()
    provider.handlers["enumerate"] = blocked
    active = session.enumerate_windows(timeout=1)
    assert blocked.entered.wait(.5)
    expired = session.foreground_window(timeout=.015)
    wait_until(lambda: time.monotonic() > expired.deadline)
    blocked.release.set()
    assert ready(active).ok
    result = ready(expired)
    assert result.error_code == "window_request_expired" and not result.terminal
    assert not any(call[0] == "foreground" for call in provider.calls)
    assert session.snapshot()["state"] == "active"


def test_queue_delay_reduces_the_timeout_passed_to_provider(sessions):
    session, provider = opened(sessions)
    blocked = BlockingCall()
    provider.handlers["enumerate"] = blocked
    first = session.enumerate_windows(timeout=1)
    assert blocked.entered.wait(.5)
    queued = session.foreground_window(timeout=.5)
    wait_until(lambda: time.monotonic() > queued.deadline - .45)
    blocked.release.set()
    assert ready(first).ok and ready(queued).ok
    timeout = next(call[2] for call in provider.calls if call[0] == "foreground")
    assert 0 < timeout < .46


def test_suspend_is_serialized_between_old_and_resumed_capture_without_rebinding(sessions):
    session, provider, reference = selected(sessions)
    blocked_capture = BlockingCall(result=provider.frame(reference))
    blocked_suspend = BlockingCall()
    provider.handlers.update(capture=blocked_capture, suspend_capture=blocked_suspend)
    old_capture = session.capture(timeout=1)
    assert blocked_capture.entered.wait(.5)
    del provider.handlers["capture"]
    snapshot = session.snapshot()
    before = time.monotonic()
    suspension = session.suspend_capture(timeout=1)
    assert time.monotonic() - before < .2 and suspension.poll() is None
    assert not blocked_suspend.entered.is_set()
    blocked_capture.release.set()
    assert blocked_suspend.entered.wait(.5)
    assert ready(old_capture).value.window.reference == reference
    resumed = session.capture(timeout=1)
    assert resumed.poll() is None and sum(call[0] == "capture" for call in provider.calls) == 1
    for field in ("selected_reference", "selection_revision", "epoch", "authority"):
        assert session.snapshot()[field] == snapshot[field]
    assert session.snapshot()["state"] == "active" and not session.snapshot()["cleanup_complete"]
    blocked_suspend.release.set()
    result = ready(suspension)
    assert result.ok and result.value is None and result.operation == "suspend_capture"
    frame = ready(resumed).value
    assert frame.window.reference == reference and frame.packet.sequence > old_capture.poll().value.packet.sequence
    assert [call[0] for call in provider.calls] == ["open", "resolve", "capture", "suspend_capture", "capture"]


def test_queued_suspend_is_not_selection_staled_by_a_new_explicit_selection(sessions):
    session, provider, old = selected(sessions)
    blocked = BlockingCall()
    provider.handlers["enumerate"] = blocked
    running = session.enumerate_windows(timeout=1)
    assert blocked.entered.wait(.5)
    suspension = session.suspend_capture(timeout=1)
    changed = session.select(provider.windows[11].reference, timeout=1)
    assert suspension.selection_revision < changed.selection_revision and not suspension.done
    blocked.release.set()
    assert ready(running).ok and ready(suspension).ok and ready(changed).ok
    assert session.snapshot()["selected_reference"] == provider.windows[11].reference
    assert session.snapshot()["authority"] == old.authority
    assert [call[0] for call in provider.calls][-3:] == ["enumerate", "suspend_capture", "resolve"]


def test_successful_suspend_is_not_full_cleanup_proof_and_does_not_require_selection(sessions):
    provider = FakeProvider(close_outcomes=[False, True])
    session, _ = opened(sessions, provider)
    snapshot = session.snapshot()
    assert ready(session.suspend_capture()).ok
    assert ready(session.suspend_capture()).ok
    for field in ("selected_reference", "selection_revision", "epoch", "authority"):
        assert session.snapshot()[field] == snapshot[field]
    assert session.snapshot()["provider_retained"] and not session.snapshot()["cleanup_complete"]
    assert session.snapshot()["state"] == "active"
    assert [call[0] for call in provider.calls] == ["open", "suspend_capture", "suspend_capture"]
    session.request_close()
    assert stopped(session)["provider_retained"] and not session.snapshot()["cleanup_complete"]
    assert session.retry_cleanup(timeout=.2)
    assert stopped(session)["cleanup_complete"]


@pytest.mark.parametrize("bad_ack", [False, True, 0, {"complete": True}])
def test_invalid_provider_suspend_ack_fails_epoch_and_retains_failed_cleanup(sessions, bad_ack):
    provider = FakeProvider(close_outcomes=[False, True])
    session, provider, _reference = selected(sessions, provider)
    provider.handlers["suspend_capture"] = lambda **_options: bad_ack
    result = ready(session.suspend_capture())
    assert result.error_code == "window_provider_failed" and result.terminal and result.value is None
    snapshot = stopped(session)
    assert snapshot["state"] == "failed" and snapshot["authority"] is None
    assert snapshot["selected_reference"] is None
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]
    assert ready(session.reopen()).error_code == "window_cleanup_incomplete"


@pytest.mark.parametrize("error_type,error_code,error_kind", [
    (CaptureBackendUnavailableError, "fixture_backend", "backend"),
    (CaptureFramePendingError, "fixture_pending", "pending"),
    (CaptureTargetUnavailableError, "fixture_stale", "target"),
    (RuntimeError, "private_native_error", "terminal"),
])
def test_any_admitted_suspend_error_fails_epoch_even_if_native_error_is_nonterminal(sessions, error_type, error_code, error_kind):
    provider = FakeProvider(close_outcomes=[False, True])
    session, provider, _reference = selected(sessions, provider)
    error = error_type("private native cleanup details")
    error.code, error.terminal = error_code, False
    provider.handlers["suspend_capture"] = raises(error)
    result = ready(session.suspend_capture())
    assert result.terminal and result.error_kind == error_kind
    assert result.error_code == ("window_provider_failed" if error_kind == "terminal" else error_code)
    assert "private" not in repr(result)
    snapshot = stopped(session)
    assert snapshot["state"] == "failed" and snapshot["selected_reference"] is None
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]
    assert ready(session.capture()).error_code == "window_reopen_required"


def test_queued_suspend_expiry_fails_epoch_and_drains_later_requests_for_cleanup(sessions):
    provider = FakeProvider(close_outcomes=[False, True])
    session, provider, reference = selected(sessions, provider)
    blocked = BlockingCall(result=provider.frame(reference))
    provider.handlers["capture"] = blocked
    capture = session.capture(timeout=1)
    assert blocked.entered.wait(.5)
    expired = session.suspend_capture(timeout=.015)
    later = session.enumerate_windows(timeout=1)
    wait_until(lambda: time.monotonic() >= expired.deadline)
    blocked.release.set()
    assert ready(capture).ok
    result = ready(expired)
    assert result.terminal and result.error_code == "window_request_expired" and result.error_kind == "deadline"
    assert ready(later).error_code == "window_epoch_failed"
    snapshot = stopped(session)
    assert snapshot["state"] == "failed" and snapshot["selected_reference"] is None
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]
    assert not any(call[0] in {"suspend_capture", "enumerate"} for call in provider.calls)


def test_queue_full_suspend_fails_epoch_cancels_running_capture_and_retains_cleanup(sessions):
    provider = FakeProvider(close_outcomes=[False, True])
    session, provider, _reference = selected(sessions, provider, max_pending_requests=1)
    blocked = BlockingCall()
    provider.handlers["capture"] = blocked
    capture = session.capture(timeout=1)
    assert blocked.entered.wait(.5)
    queued = session.enumerate_windows(timeout=1)
    before = time.monotonic()
    result = ready(session.suspend_capture(timeout=1))
    assert time.monotonic() - before < .2
    assert result.terminal and result.error_code == "window_queue_full" and result.error_kind == "admission"
    assert ready(queued).error_code == "window_epoch_failed"
    assert ready(capture).terminal and blocked.cancel_observed.is_set()
    snapshot = stopped(session)
    assert snapshot["state"] == "failed" and snapshot["error_code"] == "window_queue_full"
    assert snapshot["authority"] is None and snapshot["selected_reference"] is None
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]
    assert not any(call[0] == "suspend_capture" for call in provider.calls)


def test_queue_full_suspend_never_publishes_late_open_ack_from_provider_ignoring_cancellation(sessions):
    provider = FakeProvider(close_outcomes=[False, True])
    blocked = BlockingCall(cancelled_error=False)
    provider.handlers["open"] = blocked
    session, _ = sessions(provider, max_pending_requests=1)
    opening = session.open(timeout=1)
    assert blocked.entered.wait(.5)
    queued = session.enumerate_windows(timeout=1)
    suspension = session.suspend_capture(timeout=1)
    assert ready(suspension).terminal and ready(queued).error_code == "window_epoch_failed"
    blocked.release.set()
    assert ready(opening).error_code == "window_epoch_failed"
    snapshot = stopped(session)
    assert snapshot["state"] == "failed" and snapshot["authority"] is None
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]


def test_selection_replacement_discards_running_frame_without_cancelling_provider(sessions):
    session, provider, old = selected(sessions)
    blocked = BlockingCall(result=provider.frame(old))
    provider.handlers["capture"] = blocked
    frame_ticket = session.capture()
    assert blocked.entered.wait(.5)
    new = provider.windows[11].reference
    select_ticket = session.select(new)
    assert session.snapshot()["selected_reference"] is None
    assert session.snapshot()["selected_info"] is None
    assert not blocked.cancel_observed.is_set()
    blocked.release.set()
    result = ready(frame_ticket)
    assert result.error_kind == "stale" and result.value is None
    assert ready(select_ticket).ok
    assert session.snapshot()["selected_reference"] == new
    assert not blocked.cancel_observed.is_set()
    assert session.snapshot()["state"] == "active"


def test_latest_selection_wins_over_running_and_queued_old_selects(sessions):
    session, provider = opened(sessions)
    old, new = provider.windows[10].reference, provider.windows[11].reference
    blocked = BlockingCall(result=provider.windows[10])
    provider.handlers["resolve"] = blocked
    first = session.select(old)
    assert blocked.entered.wait(.5)
    queued = session.select(old)
    latest = session.select(new)
    assert ready(queued).error_kind == "stale"
    # Only the running resolve is blocked. The next resolve has ordinary proof.
    del provider.handlers["resolve"]
    blocked.release.set()
    assert ready(first).error_kind == "stale"
    assert ready(latest).value.reference == new
    assert session.snapshot()["selection_revision"] == latest.selection_revision
    assert session.snapshot()["selected_reference"] == new


def test_clear_selection_is_immediate_and_drops_queued_capture_without_native_io(sessions):
    session, provider, _reference = selected(sessions)
    blocked = BlockingCall()
    provider.handlers["enumerate"] = blocked
    running = session.enumerate_windows()
    assert blocked.entered.wait(.5)
    capture = session.capture()
    revision = session.snapshot()["selection_revision"]
    clear = session.select(None)
    assert clear.done and clear.poll().ok
    assert session.snapshot()["selected_reference"] is None
    assert session.snapshot()["selection_revision"] == revision + 1
    assert ready(capture).error_kind == "stale"
    assert not session.snapshot()["capture_pending"]
    blocked.release.set()
    assert ready(running).ok
    assert not any(call[0] == "capture" for call in provider.calls)


def test_unissued_token_and_foreign_epoch_cannot_bind_even_with_same_native_id(sessions):
    session, provider, old = selected(sessions)
    invented = replace(old, token="f" * 32)
    result = ready(session.select(invented))
    assert result.error_code == "fixture_stale" and result.error_kind == "target"
    assert session.snapshot()["selected_reference"] is None
    foreign = replace(old, authority="f" * 32)
    calls = len(provider.calls)
    assert ready(session.select(foreign)).error_kind == "target"
    assert len(provider.calls) == calls
    assert session.snapshot()["state"] == "active"


def test_pending_frame_preserves_claim_and_recovers_with_same_reference(sessions):
    session, provider, reference = selected(sessions)
    pending = CaptureFramePendingError("secret native title")
    pending.code = "fixture_pending"
    provider.handlers["capture"] = raises(pending)
    revision = session.snapshot()["selection_revision"]
    result = ready(session.capture())
    assert result.error_code == "fixture_pending" and result.error_kind == "pending"
    assert not result.terminal
    assert session.snapshot()["selected_reference"] == reference
    assert session.snapshot()["selection_revision"] == revision
    del provider.handlers["capture"]
    assert ready(session.capture()).value.window.reference == reference


def test_destroyed_selected_claim_clears_only_selection_and_allows_other_window(sessions):
    session, provider, reference = selected(sessions)
    unavailable = CaptureTargetUnavailableError("private details")
    unavailable.code = "fixture_stale"
    provider.handlers["capture"] = raises(unavailable)
    assert ready(session.capture()).error_kind == "target"
    assert session.snapshot()["selected_reference"] is None
    assert session.snapshot()["selected_info"] is None
    assert session.snapshot()["state"] == "active"
    assert ready(session.select(provider.windows[11].reference)).ok


@pytest.mark.parametrize("terminal", [False, True])
def test_backend_error_preserves_category_and_terminal_owner_contract(sessions, terminal):
    session, provider, reference = selected(sessions)
    error = CaptureBackendUnavailableError("private backend details")
    error.code, error.terminal = "fixture_backend", terminal
    provider.handlers["capture"] = raises(error)
    result = ready(session.capture())
    assert result.error_code == "fixture_backend" and result.error_kind == "backend"
    assert result.terminal is terminal
    if terminal:
        assert stopped(session)["state"] == "failed"
        assert session.snapshot()["selected_reference"] is None
        assert session.snapshot()["selected_info"] is None
    else:
        assert session.snapshot()["selected_reference"] == reference


def test_unknown_native_error_code_and_text_never_escape_result_or_snapshot(sessions):
    session, provider = opened(sessions)
    error = RuntimeError("private native path / title / account")
    error.code = "private_native_path"
    provider.handlers["enumerate"] = raises(error)
    result = ready(session.enumerate_windows())
    assert result.error_code == "window_provider_failed" and result.terminal
    assert "private" not in repr(result)
    snapshot = stopped(session)
    assert snapshot["error_code"] == "window_provider_failed"
    assert "private" not in repr(snapshot)


def test_terminal_failure_drains_old_epoch_and_explicit_reopen_uses_new_factory(sessions):
    first, second = FakeProvider(), FakeProvider()
    created = []
    session, _ = sessions(first)
    session._factory = lambda: (created.append(first if not created else second), created[-1])[1]
    assert ready(session.open()).ok
    assert ready(session.select(first.windows[10].reference)).ok
    blocked = BlockingCall()
    first.handlers["capture"] = blocked
    capture = session.capture(timeout=.08)
    assert blocked.entered.wait(.5)
    queued = session.enumerate_windows()
    assert ready(capture).terminal
    assert ready(queued).error_kind == "stale"
    snapshot = stopped(session)
    assert snapshot["state"] == "failed" and snapshot["cleanup_complete"]
    assert snapshot["selected_reference"] is None
    assert snapshot["selected_info"] is None
    assert ready(session.open()).error_code == "window_reopen_required"
    old_epoch = snapshot["epoch"]
    assert ready(session.reopen()).ok
    assert session.snapshot()["selected_info"] is None
    assert session.snapshot()["epoch"] == old_epoch + 1
    assert created == [first, second]
    assert ready(session.capture()).error_code == "window_selection_required"
    assert ready(session.select(first.windows[10].reference)).error_kind == "target"
    assert ready(session.select(second.windows[10].reference)).ok


@pytest.mark.parametrize("operation", ["capture", "suspend_capture"])
def test_close_cancels_running_call_and_finishes_queue_without_waiting(sessions, operation):
    session, provider, _reference = selected(sessions)
    blocked = BlockingCall()
    provider.handlers[operation] = blocked
    active = getattr(session, operation)()
    assert blocked.entered.wait(.5)
    queued = session.enumerate_windows()
    before = time.monotonic()
    session.request_close()
    assert time.monotonic() - before < .2
    assert queued.done and queued.poll().error_kind == "cancelled"
    assert ready(active).error_kind == "cancelled"
    assert blocked.cancel_observed.is_set()
    snapshot = stopped(session)
    assert snapshot["state"] == "closed" and snapshot["cleanup_complete"]
    assert ready(session.open()).error_code == "window_session_closed"
    assert ready(session.reopen()).error_code == "window_session_closed"


@pytest.mark.parametrize("outcome, expected_code", [
    (False, "window_cleanup_incomplete"),
    (None, "window_cleanup_incomplete"),
    (1, "window_cleanup_incomplete"),
    (RuntimeError("private close details"), "window_cleanup_failed"),
])
def test_false_or_exception_close_retains_owner_until_explicit_retry(sessions, outcome, expected_code):
    provider = FakeProvider(close_outcomes=[outcome, True])
    session, provider = opened(sessions, provider)
    session.request_close()
    snapshot = stopped(session)
    assert snapshot["state"] == "closed"
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]
    assert snapshot["cleanup_error_code"] == expected_code
    assert session.retry_cleanup(timeout=.2) is True
    snapshot = stopped(session)
    assert snapshot["cleanup_complete"] and not snapshot["provider_retained"]
    assert snapshot["cleanup_error_code"] == expected_code  # Preserve failure evidence.
    assert not session.retry_cleanup()


def test_reopen_cannot_discard_incomplete_provider_and_retry_never_runs_concurrently(sessions):
    provider = FakeProvider(close_outcomes=[False, True])
    session, _ = opened(sessions, provider)
    provider.handlers["enumerate"] = raises(RuntimeError("secret"))
    assert ready(session.enumerate_windows()).terminal
    snapshot = stopped(session)
    assert snapshot["provider_retained"] and not snapshot["cleanup_complete"]
    assert ready(session.reopen()).error_code == "window_cleanup_incomplete"
    blocked_close = BlockingCall(cancelled_error=False)
    provider.handlers["close"] = blocked_close
    assert session.retry_cleanup(timeout=1)
    assert blocked_close.entered.wait(.5)
    before = time.monotonic()
    assert not session.retry_cleanup(timeout=.1)
    assert session.snapshot()["thread_alive"]
    assert time.monotonic() - before < .2
    del provider.handlers["close"]
    blocked_close.release.set()
    assert stopped(session)["cleanup_complete"]
    assert sum(call[0] == "close" for call in provider.calls) == 2


def test_close_during_open_never_publishes_active_epoch(sessions):
    provider = FakeProvider()
    blocked = BlockingCall()
    provider.handlers["open"] = blocked
    session, _ = sessions(provider)
    ticket = session.open()
    assert blocked.entered.wait(.5)
    session.request_close()
    assert ready(ticket).error_kind == "cancelled"
    snapshot = stopped(session)
    assert snapshot["authority"] is None and snapshot["state"] == "closed"
    assert snapshot["cleanup_complete"]


@pytest.mark.parametrize("bad_result", ["duplicate", "oversized", "foreign", "wrong_frame"])
def test_invalid_provider_results_fail_epoch_without_publishing_payload(sessions, bad_result):
    session, provider, reference = selected(sessions)
    if bad_result == "wrong_frame":
        provider.handlers["capture"] = lambda **_args: provider.frame(provider.windows[11].reference)
        ticket = session.capture()
    else:
        window = provider.windows[10]
        rows = ([window, window] if bad_result == "duplicate" else
                [window] * (MAX_WINDOW_ROWS + 1) if bad_result == "oversized" else
                [replace(window, reference=replace(reference, authority="f" * 32))])
        provider.handlers["enumerate"] = lambda **_args: rows
        ticket = session.enumerate_windows()
    result = ready(ticket)
    assert result.terminal and result.value is None
    assert stopped(session)["state"] == "failed"


def test_completed_frame_and_ticket_are_not_retained_by_idle_session(sessions):
    class WeakFrame(WindowFrame):
        pass

    session, provider, reference = selected(sessions)
    provider.handlers["capture"] = lambda **_args: provider.frame(reference, frame_type=WeakFrame)
    ticket = session.capture()
    result = ready(ticket)
    frame_ref = weakref.ref(result.value)
    wait_until(lambda: session.snapshot()["pending_count"] == 0)
    del result, ticket
    import gc
    gc.collect()
    assert frame_ref() is None


def test_worker_start_failure_has_ready_ticket_and_no_unreleased_native_owner(monkeypatch):
    class BrokenThread:
        def __init__(self, **_kwargs): pass
        def start(self): raise RuntimeError("private thread details")
        def is_alive(self): return False

    monkeypatch.setattr(module.threading, "Thread", BrokenThread)
    created = []
    session = module.WindowCaptureSession(provider_factory=lambda: created.append(True))
    result = ready(session.open())
    assert result.error_code == "window_worker_start_failed" and result.terminal
    assert session.snapshot()["cleanup_complete"]
    assert session.snapshot()["state"] == "failed"
    assert created == []
    session.request_close()


@pytest.mark.parametrize("catalogue", [{"fixture_pending"}, frozenset({"private / path"}), frozenset({f"error_{n}" for n in range(257)})])
def test_invalid_error_catalogue_prevents_native_activation_and_still_closes_owner(sessions, catalogue):
    provider = FakeProvider()
    provider.error_codes = catalogue
    session, _ = sessions(provider)
    assert ready(session.open()).terminal
    assert stopped(session)["cleanup_complete"]
    assert [call[0] for call in provider.calls] == ["close"]


def test_shared_session_and_protocol_import_without_qt_or_concrete_platform_modules():
    script = r'''
import builtins, ctypes
original_import = builtins.__import__
def guarded(name, *args, **kwargs):
    if name.startswith(("PySide6", "screph_capture.x11_", "screph_capture.win32", "screph_capture.wgc")):
        raise AssertionError("unexpected platform/Qt import: " + name)
    if name.rsplit(".", 1)[-1] in {"x11_window_worker", "x11_window_provider", "x11_connection"}:
        raise AssertionError("unexpected relative platform import: " + name)
    return original_import(name, *args, **kwargs)
def denied(*args, **kwargs): raise AssertionError("native library activation during import")
builtins.__import__ = guarded
ctypes.CDLL = denied
from screph_capture.window_provider_protocol import WindowProvider
from screph_capture.window_capture_session import WindowCaptureSession
owner = WindowCaptureSession(provider_factory=lambda: None)
assert owner.suspend_capture().poll().error_code == "window_open_required"
owner.request_close()
assert owner.suspend_capture().poll().error_code == "window_session_closed"
assert owner.snapshot()["cleanup_complete"] is True
assert owner.snapshot()["thread_alive"] is False
'''
    result = subprocess.run([sys.executable, "-c", script], cwd=Path(__file__).resolve().parents[1],
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize("platform", ["x11", "win32"])
def test_platform_provider_declares_finite_error_catalogue_for_shared_owner(platform):
    from screph_capture.x11_window_provider import X11WindowProvider
    from screph_capture.win32_window_provider import Win32WindowProvider
    from screph_capture.window_worker_protocol import X11_PROTOCOL, WIN32_PROTOCOL
    provider, protocol = {"x11": (X11WindowProvider, X11_PROTOCOL),
                          "win32": (Win32WindowProvider, WIN32_PROTOCOL)}[platform]
    assert type(provider.error_codes) is frozenset
    assert protocol.error_codes <= provider.error_codes
    assert {protocol.code(name) for name in (
        "timeout", "cancelled", "transport_start_failed", "cleanup_incomplete",
    )} <= provider.error_codes
