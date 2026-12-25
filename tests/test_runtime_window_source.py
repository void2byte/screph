"""Exact window binding and consumer cleanup, without native capture."""
from dataclasses import replace
import threading
import time
from types import SimpleNamespace

import pytest

from runtime.sources import (
    SourceFrame, SourceGap, SourceKind,
    SourceResolutionError, SourceUnavailableError,
)
from screen_selector.capture.application import window_source as adapter
from screen_selector.capture.application.source_provider import CaptureSourceProvider
from screen_selector.capture.application.source_resolver import CaptureSourceSnapshotService
from screph_capture.window_capture_session import WindowCaptureSession
from screph_capture.window_capture_usage import WindowCaptureUsage
from window_capture_test_support import FakeWindowProvider


def wait_until(predicate, timeout=3):
    deadline = time.monotonic() + timeout
    while not predicate():
        if time.monotonic() >= deadline:
            pytest.fail("bounded fixture deadline expired")
        time.sleep(.002)


def ready(ticket):
    wait_until(lambda: ticket.done)
    return ticket.poll()


@pytest.fixture
def owners():
    sessions = []

    def create(provider="x11", *, selected=True):
        native = FakeWindowProvider(provider)
        session = WindowCaptureSession(provider_factory=lambda: native)
        sessions.append((session, native))
        assert ready(session.open()).ok
        if selected:
            assert ready(session.select(native.window.reference)).ok
        usage = WindowCaptureUsage(session)
        return session, native, usage

    yield create
    for session, native in sessions:
        native.close_complete = True
        for gate in (native.capture_release, native.suspend_release):
            if gate is not None:
                gate.set()
        session.request_close()
        wait_until(lambda: not session.snapshot()["thread_alive"])
        if not session.snapshot()["cleanup_complete"]:
            assert session.retry_cleanup()
        wait_until(lambda: session.snapshot()["cleanup_complete"]
                   and not session.snapshot()["thread_alive"])


def snapshot_service(session, *, mode="selected_window", state="stopped"):
    return CaptureSourceSnapshotService(
        frame_manager=SimpleNamespace(has_external_source=lambda: False),
        capture_settings=SimpleNamespace(
            source_settings=SimpleNamespace(source_type="screen"), fps=60,
            capture_scope_settings=SimpleNamespace(mode=mode, window_capture_cursor=True),
        ),
        capture_region_provider=lambda: pytest.fail("Window snapshot must not probe desktop geometry"),
        recording_state_provider=lambda: state,
        window_session=session,
    )


def open_source(session, usage, *, spec=None, session_id="runtime-window"):
    spec = spec or snapshot_service(session).snapshot_current()
    provider = CaptureSourceProvider(window_session=session, window_usage=usage)
    return provider.open_source(spec, session_id=session_id)


def read_frame(source):
    deadline = time.monotonic() + 2
    while time.monotonic() < deadline:
        packet = source.read_next(timeout=.2)
        if isinstance(packet, SourceFrame):
            return packet
        assert isinstance(packet, SourceGap)
    pytest.fail("bounded fixture did not deliver a frame")


def test_window_provider_requires_matching_original_session_and_usage(owners):
    session, native, usage = owners()
    assert SourceKind.WINDOW not in CaptureSourceProvider().supported_kinds()
    bound = CaptureSourceProvider(window_session=session, window_usage=usage)
    assert bound.supported_kinds() == (*CaptureSourceProvider().supported_kinds(), SourceKind.WINDOW)
    for arguments in (
        {"window_session": session}, {"window_usage": usage},
        {"window_session": session, "window_usage": WindowCaptureUsage(object())},
    ):
        with pytest.raises(ValueError, match="matching"):
            CaptureSourceProvider(**arguments)


def test_snapshot_uses_acknowledged_cache_without_native_observation(owners):
    session, native, usage = owners()
    calls = tuple(native.calls)
    spec = snapshot_service(session).snapshot_current()
    assert tuple(native.calls) == calls
    assert spec.kind is SourceKind.WINDOW
    assert spec.source_ref == native.window.reference.source_id
    assert spec.details["epoch"] == session.snapshot()["epoch"]
    assert spec.details["selection_revision"] == session.snapshot()["selection_revision"]
    assert spec.details["geometry_revision"] == native.window.geometry_revision
    assert spec.details["physical_rect"] == {"left": -600, "top": 120, "width": 5, "height": 4}
    assert (spec.coordinate_space.width, spec.coordinate_space.height) == (5, 4)
    assert usage.snapshot()["users"] == 0


def test_current_window_requires_an_acknowledged_selection_and_stopped_recording(owners):
    session, native, _usage = owners(selected=False)
    with pytest.raises(SourceResolutionError, match="Select a window"):
        snapshot_service(session).snapshot_current()
    with pytest.raises(SourceResolutionError, match="Select a window"):
        snapshot_service(None).snapshot_current()
    assert ready(session.select(native.window.reference)).ok
    with pytest.raises(SourceResolutionError, match="Stop the active"):
        snapshot_service(session, state="recording").snapshot_current()


@pytest.mark.parametrize("field", ["epoch", "selection_revision", "geometry_revision", "source_ref", "physical_rect", "coordinate_space"])
def test_fabricated_binding_is_rejected_before_usage_or_native_capture(owners, field):
    session, native, usage = owners()
    spec = snapshot_service(session).snapshot_current()
    if field == "source_ref":
        spec = replace(spec, source_ref=replace(native.window.reference, token="f" * 32).source_id)
    elif field == "coordinate_space":
        spec = replace(spec, coordinate_space=replace(spec.coordinate_space, width=6))
    else:
        details = dict(spec.details)
        if field == "physical_rect":
            details[field] = {**details[field], "left": details[field]["left"] + 1}
        else:
            details[field] += 1
        spec = replace(spec, details=details)
    calls = tuple(native.calls)
    with pytest.raises(SourceUnavailableError, match="snapshot"):
        open_source(session, usage, spec=spec)
    assert usage.snapshot()["users"] == 0 and tuple(native.calls) == calls


def test_other_session_with_same_native_id_cannot_adopt_snapshot(owners):
    first, native, _usage = owners()
    saved = snapshot_service(first).snapshot_current()
    second, another, usage = owners()
    assert native.window.reference.native_id == another.window.reference.native_id
    with pytest.raises(SourceUnavailableError, match="snapshot"):
        open_source(second, usage, spec=saved)
    assert usage.snapshot()["users"] == 0
    assert not any(call[0] == "capture" for call in another.calls)


@pytest.mark.parametrize("provider", ["x11", "win32"])
def test_exact_frames_and_last_consumer_suspension_preserve_shared_selection(owners, provider):
    session, native, usage = owners(provider)
    native.captured_at_ns = 987654
    spec = snapshot_service(session).snapshot_current()
    first = open_source(session, usage, spec=spec, session_id="first")
    second = open_source(session, usage, spec=spec, session_id="second")
    frame = read_frame(first)
    assert frame.frame_ref.source_id == spec.source_id
    assert frame.frame_ref.session_id == "first"
    assert frame.frame_ref.coordinate_space_revision == spec.coordinate_space.revision
    assert frame.metadata["window"]["reference"] == native.window.reference.to_dict()
    assert frame.metadata["native_sequence"] == 1
    assert frame.frame_ref.captured_at_ns == 987654
    assert (frame.width, frame.height, frame.stride, len(frame.pixels)) == (5, 4, 20, 80)
    read_frame(second)
    first.close("first_done")
    assert first.cleanup_complete and usage.snapshot()["users"] == 1
    assert not native.suspend_entered.is_set()
    second.close("second_done")
    assert second.cleanup_complete and usage.snapshot()["users"] == 0
    assert native.suspend_entered.is_set()
    assert session.snapshot()["state"] == "active"
    assert session.snapshot()["selected_info"] == native.window
    resumed = open_source(session, usage, spec=spec)
    read_frame(resumed)
    resumed.close("resume_done")
    assert resumed.cleanup_complete and not native.closed


def test_short_poll_retains_one_ticket_and_unique_gap_frame_publications(owners):
    session, native, usage = owners()
    native.captured_at_ns = 123456
    native.capture_release = threading.Event()
    source = open_source(session, usage)
    first = source.read_next(timeout=.01)
    ticket = source._capture_ticket
    assert native.capture_entered.wait(.2)
    second = source.read_next(timeout=.01)
    assert source._capture_ticket is ticket
    assert isinstance(first, SourceGap) and isinstance(second, SourceGap)
    assert (first.sequence, second.sequence) == (0, 1)
    assert [call[0] for call in native.calls].count("capture") == 1
    native.capture_release.set()
    frame = read_frame(source)
    assert frame.frame_ref.sequence == 2
    assert frame.metadata["native_sequence"] == 1
    assert frame.frame_ref.captured_at_ns == 123456
    source.close("done")
    assert source.cleanup_complete


def test_pending_same_window_is_a_gap_and_recovers_without_foreground_substitution(owners):
    session, native, usage = owners()
    source = open_source(session, usage)
    native.windows = (replace(native.window, minimized=True),)
    assert isinstance(source.read_next(timeout=.2), SourceGap)
    native.windows = (native.window,)
    assert read_frame(source).metadata["window"]["reference"] == native.window.reference.to_dict()
    assert not any(call[0] == "foreground" for call in native.calls)
    source.close("done")


@pytest.mark.parametrize("change", ["move", "resize", "revision"])
def test_current_ack_geometry_change_requires_resnapshot_before_pixels(owners, change):
    session, native, usage = owners()
    source = open_source(session, usage)
    if change == "move":
        rect = replace(native.window.rect, left=native.window.rect.left + 10)
        native.window = replace(native.window, rect=rect)
    elif change == "resize":
        rect = replace(native.window.rect, width=6)
        native.window = replace(native.window, rect=rect)
    else:
        native.window = replace(native.window, geometry_revision=2)
    native.windows = (native.window,)
    with pytest.raises(SourceUnavailableError, match="geometry changed"):
        source.read_next(timeout=.2)
    assert session.snapshot()["selected_info"] == native.window
    source.close("geometry_changed")
    rebound = open_source(session, usage)
    frame = read_frame(rebound)
    assert (frame.width, frame.height) == (native.window.rect.width, native.window.rect.height)
    rebound.close("done")


def test_selection_race_is_rejected_by_common_prequeue_guard(owners, monkeypatch):
    session, native, usage = owners()
    source = open_source(session, usage)
    other = native.make_window(native_id=124)
    native.windows = (native.window, other)
    original_capture = session.capture
    admitted = []

    def race(**arguments):
        session.select(other.reference)
        ticket = original_capture(**arguments)
        admitted.append(ticket)
        return ticket

    monkeypatch.setattr(session, "capture", race)
    with pytest.raises(SourceUnavailableError, match="snapshot"):
        source.read_next(timeout=.2)
    assert admitted[0].done and admitted[0].poll().error_code == "window_selection_changed"
    assert not any(call[0] == "capture" for call in native.calls)
    source.close("selection_changed")


def test_target_loss_clears_cache_and_never_selects_another_window(owners):
    session, native, usage = owners()
    source = open_source(session, usage)
    native.windows = ()
    with pytest.raises(SourceUnavailableError, match="Select a window"):
        source.read_next(timeout=.2)
    assert session.snapshot()["selected_reference"] is None
    assert session.snapshot()["selected_info"] is None
    assert not any(call[0] in {"foreground", "enumerate"} for call in native.calls)
    source.close("target_lost")
    assert source.cleanup_complete and session.snapshot()["state"] == "active"


def test_late_suspend_ack_is_retained_and_release_occurs_once(owners, monkeypatch):
    monkeypatch.setattr(adapter, "_CLEANUP_TIMEOUT", .02)
    session, native, usage = owners()
    native.suspend_release = threading.Event()
    source = open_source(session, usage)
    read_frame(source)
    with pytest.raises(SourceUnavailableError, match="still pending"):
        source.close("done")
    ticket = source._suspension_ticket
    assert native.suspend_entered.is_set()
    assert not source.cleanup_complete and usage.snapshot()["users"] == 0
    with pytest.raises(SourceUnavailableError, match="still pending"):
        source.close("retry_pending")
    assert source._suspension_ticket is ticket
    assert [call[0] for call in native.calls].count("suspend") == 1
    native.suspend_release.set()
    assert ready(ticket).ok
    source.close("retry_acknowledged")
    assert source.cleanup_complete and session.snapshot()["state"] == "active"


def test_failed_suspend_retains_original_owner_until_final_cleanup_proof(owners):
    session, native, usage = owners()
    source = open_source(session, usage)
    read_frame(source)
    native.suspend_failure, native.close_complete = True, False
    with pytest.raises(SourceUnavailableError, match="release failed"):
        source.close("done")
    ticket = source._suspension_ticket
    wait_until(lambda: not session.snapshot()["thread_alive"])
    assert not source.cleanup_complete and session.snapshot()["provider_retained"]
    with pytest.raises(SourceUnavailableError, match="release failed"):
        source.close("retry_before_owner_cleanup")
    assert source._suspension_ticket is ticket
    assert [call[0] for call in native.calls].count("suspend") == 1
    native.close_complete = True
    assert session.retry_cleanup()
    wait_until(lambda: session.snapshot()["cleanup_complete"] and not session.snapshot()["thread_alive"])
    source.close("owner_cleanup_proven")
    assert source.cleanup_complete


def test_foreign_close_and_status_stay_nonblocking_during_reader_cleanup(owners):
    session, native, usage = owners()
    native.suspend_release = threading.Event()
    source = open_source(session, usage)
    errors = []

    def reader():
        try:
            read_frame(source)
            source.close("reader_finished")
        except Exception as exc:
            errors.append(exc)

    owner = threading.Thread(target=reader)
    owner.start()
    try:
        assert native.suspend_entered.wait(1)
        started = time.monotonic()
        source.close("ui_close")
        assert time.monotonic() - started < .2
        assert not source.cleanup_complete
    finally:
        native.suspend_release.set()
        owner.join(3)
    assert not owner.is_alive() and not errors and source.cleanup_complete


def test_cancel_during_pending_frame_discards_pixels_and_keeps_release_ack(owners):
    session, native, usage = owners()
    native.capture_release, native.suspend_release = threading.Event(), threading.Event()
    source = open_source(session, usage)
    packets, errors = [], []

    def reader():
        try:
            packets.append(source.read_next(timeout=1))
            source.close("reader_finished")
        except Exception as exc:
            errors.append(exc)

    owner = threading.Thread(target=reader)
    owner.start()
    try:
        assert native.capture_entered.wait(1)
        source.request_stop("cancel")
        assert not source.cleanup_complete
        native.capture_release.set()
        assert native.suspend_entered.wait(1)
        assert not source.cleanup_complete
    finally:
        native.capture_release.set()
        native.suspend_release.set()
        owner.join(3)
    assert packets == [None] and not errors and not owner.is_alive()
    assert source.cleanup_complete and usage.snapshot()["users"] == 0
    assert [call[0] for call in native.calls].count("suspend") == 1


def test_close_before_read_does_not_acquire_or_suspend_shared_session(owners):
    session, native, usage = owners()
    source = open_source(session, usage)
    calls = tuple(native.calls)
    source.close("never_started")
    assert source.cleanup_complete and usage.snapshot()["users"] == 0
    assert tuple(native.calls) == calls and session.snapshot()["state"] == "active"
