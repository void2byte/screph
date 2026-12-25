from __future__ import annotations

import hashlib
import subprocess
import sys
import threading
import time
from dataclasses import replace
from types import SimpleNamespace

import cv2
import numpy as np
import pytest

from runtime.inspection import EphemeralPayloadHandle
from runtime.sources import (
    BackpressurePolicy,
    CoordinateSpace,
    SourceKind,
    SourceResolutionCancelled,
    SourceResolutionError,
    SourceSpec,
    SourceUnavailableError,
    SourceTimingMode,
)
from runtime.workbench import (
    RuntimeCatalogContext,
    RuntimeTargetCatalog,
    RunInspectionController,
    WorkbenchLifecycle,
)
from screen_selector.capture.application.runtime_preview_target import (
    CaptureSourcePreviewRuntimeTargetProvider,
    SOURCE_BASE_FRAME_CHANNEL,
)
from screen_selector.capture.application.source_provider import (
    CaptureSourceProvider,
)
from screen_selector.capture.application.source_resolver import (
    CaptureSourceSnapshotService,
    CaptureSourceResolver,
)
from screph_capture.contracts import FramePacket


def _sha256(path) -> str:
    return "sha256:" + hashlib.sha256(path.read_bytes()).hexdigest()


def _image_spec(path, *, source_id="image-source") -> SourceSpec:
    return SourceSpec(
        source_id=source_id,
        kind=SourceKind.CURRENT_IMAGE,
        source_ref=str(path.resolve()),
        source_revision=_sha256(path),
        coordinate_space=CoordinateSpace(
            coordinate_space_id=f"{source_id}.pixels",
            revision=f"{source_id}.space.v1",
            width=4,
            height=3,
        ),
        color_space="BGRA",
        timing=SourceTimingMode.NATIVE,
        backpressure=BackpressurePolicy.REJECT,
    )


def _write_image(path) -> np.ndarray:
    image = np.zeros((3, 4, 3), dtype=np.uint8)
    image[:, :, 0] = 10
    image[:, :, 1] = 80
    image[:, :, 2] = 200
    assert cv2.imwrite(str(path), image)
    return image


def test_default_workbench_composition_catalog_import_stays_lightweight():
    code = """
import sys
from runtime.workbench.composition import build_default_runtime_target_catalog

catalog = build_default_runtime_target_catalog()
assert catalog.provider_ids == (
    "screph.capture",
    "screph.codegen",
    "screph.cv",
    "screph.cv.temporal",
    "screph.gui_automation",
    "screph.ml",
    "screph.ml.training",
)
blocked = ("PySide6", "cv2", "numpy", "torch")
loaded = sorted(name for name in sys.modules if name.startswith(blocked))
if loaded:
    raise SystemExit("unexpected composition imports: " + ", ".join(loaded))
"""
    result = subprocess.run(
        [sys.executable, "-c", code],
        check=False,
        capture_output=True,
        text=True,
    )

    assert result.returncode == 0, result.stderr or result.stdout


def test_capture_source_provider_reads_exact_digest_checked_image(tmp_path):
    path = tmp_path / "frame.png"
    _write_image(path)
    spec = _image_spec(path)
    provider = CaptureSourceProvider()
    session = provider.open_source(spec, session_id="session-image")

    frame = session.read_next()

    assert frame.width == 4
    assert frame.height == 3
    assert frame.stride == 16
    assert frame.pixel_format == "bgra8"
    assert frame.frame_ref.session_id == "session-image"
    assert frame.frame_ref.sequence == 0
    assert len(frame.pixels) == 4 * 3 * 4
    assert session.read_next() is None
    session.close("test")

    invalid = SourceSpec(
        source_id=spec.source_id,
        kind=spec.kind,
        source_ref=spec.source_ref,
        source_revision="sha256:" + "0" * 64,
        coordinate_space=spec.coordinate_space,
        color_space=spec.color_space,
    )
    with pytest.raises(SourceUnavailableError, match="digest mismatch"):
        provider.open_source(invalid, session_id="session-invalid")


def test_capture_source_session_uses_verified_snapshot_after_path_changes(tmp_path):
    path = tmp_path / "mutable-frame.png"
    _write_image(path)
    spec = _image_spec(path)
    session = CaptureSourceProvider().open_source(
        spec,
        session_id="session-frozen-image",
    )
    snapshot_path = session._path
    replacement = np.full((3, 4, 3), (1, 2, 3), dtype=np.uint8)
    assert cv2.imwrite(str(path), replacement)

    frame = session.read_next()

    assert frame.pixels[:4] == bytes((10, 80, 200, 255))
    assert snapshot_path != path.resolve()
    assert snapshot_path.exists()
    session.close("test")
    assert not snapshot_path.exists()


def test_source_snapshot_does_not_follow_a_growing_file(monkeypatch, tmp_path):
    from pathlib import Path

    path = tmp_path / "growing.png"
    _write_image(path)
    spec = _image_spec(path)
    initial_size = path.stat().st_size
    original_open = Path.open
    read_sizes = []

    class GrowingStream:
        def __init__(self, stream):
            self.stream = stream

        def __enter__(self):
            return self

        def __exit__(self, *args):
            self.stream.close()

        def fileno(self):
            return self.stream.fileno()

        def read(self, size):
            chunk = self.stream.read(size)
            read_sizes.append(len(chunk))
            if len(read_sizes) <= 3:
                with original_open(path, "ab") as writer:
                    writer.write(b"x" * 1024)
            return chunk

    def open_path(current, mode="r", *args, **kwargs):
        stream = original_open(current, mode, *args, **kwargs)
        return GrowingStream(stream) if current == path and mode == "rb" else stream

    monkeypatch.setattr(Path, "open", open_path)
    with pytest.raises(SourceUnavailableError, match="grew"):
        CaptureSourceProvider().open_source(spec, session_id="growing-source")
    assert sum(read_sizes) <= initial_size + 1


def test_capture_source_provider_rejects_relative_file_identity(tmp_path):
    path = tmp_path / "relative-frame.png"
    _write_image(path)
    spec = SourceSpec(
        source_id="relative-source",
        kind=SourceKind.CURRENT_IMAGE,
        source_ref=path.name,
        source_revision=_sha256(path),
        coordinate_space=CoordinateSpace(
            coordinate_space_id="relative-source.pixels",
            revision="relative-source.space.v1",
            width=4,
            height=3,
        ),
        color_space="BGRA",
    )

    with pytest.raises(SourceUnavailableError, match="absolute path"):
        CaptureSourceProvider().open_source(
            spec,
            session_id="session-relative",
        )


def test_capture_source_provider_reads_video_without_guessing_timing(tmp_path):
    path = tmp_path / "frames.avi"
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"MJPG"),
        10.0,
        (16, 12),
    )
    assert writer.isOpened()
    writer.write(np.full((12, 16, 3), (10, 20, 30), dtype=np.uint8))
    writer.write(np.full((12, 16, 3), (40, 50, 60), dtype=np.uint8))
    writer.release()
    spec = SourceSpec(
        source_id="video-source",
        kind=SourceKind.VIDEO,
        source_ref=str(path.resolve()),
        source_revision=_sha256(path),
        coordinate_space=CoordinateSpace(
            coordinate_space_id="video.pixels",
            revision="video.space.v1",
            width=16,
            height=12,
        ),
        color_space="BGRA",
        timing=SourceTimingMode.FASTEST,
    )
    session = CaptureSourceProvider().open_source(
        spec,
        session_id="session-video",
    )

    first = session.read_next()
    second = session.read_next()

    assert first.frame_ref.sequence == 0
    assert second.frame_ref.sequence == 1
    assert first.frame_ref.session_id == second.frame_ref.session_id == "session-video"
    assert session.read_next() is None
    session.close("test")


def test_capture_runtime_resolver_hashes_probes_and_bounds_video_segment(tmp_path):
    path = tmp_path / "resolved-frames.avi"
    writer = cv2.VideoWriter(
        str(path),
        cv2.VideoWriter_fourcc(*"MJPG"),
        10.0,
        (16, 12),
    )
    assert writer.isOpened()
    writer.write(np.full((12, 16, 3), (10, 20, 30), dtype=np.uint8))
    writer.write(np.full((12, 16, 3), (40, 50, 60), dtype=np.uint8))
    writer.release()

    resolved = CaptureSourceResolver().resolve_file(
        str(path.resolve()),
        timing=SourceTimingMode.FASTEST,
    )
    segment = replace(
        resolved,
        details={**dict(resolved.details), "start_frame": 1, "frame_count": 1},
    )
    session = CaptureSourceProvider().open_source(
        segment,
        session_id="session-segment",
    )

    frame = session.read_next()

    assert resolved.kind is SourceKind.VIDEO
    assert resolved.source_ref == str(path.resolve())
    assert resolved.source_revision == _sha256(path)
    assert resolved.coordinate_space.width == 16
    assert resolved.coordinate_space.height == 12
    assert frame.frame_ref.sequence == 0
    assert frame.metadata["source_frame_ordinal"] == 1
    assert session.read_next() is None
    session.close("test")


def test_capture_runtime_resolver_cancels_before_file_probe(tmp_path):
    path = tmp_path / "cancelled-frame.png"
    _write_image(path)

    with pytest.raises(SourceResolutionCancelled):
        CaptureSourceResolver().resolve_file(
            str(path.resolve()),
            timing=SourceTimingMode.NATIVE,
            is_cancelled=lambda: True,
        )


def test_capture_current_region_snapshot_has_exact_physical_identity():
    from screph_capture.contracts import PhysicalRect

    service = CaptureSourceSnapshotService(
        frame_manager=SimpleNamespace(has_external_source=lambda: False),
        capture_settings=SimpleNamespace(
            source_settings=SimpleNamespace(source_type="screen"),
            capture_scope_settings=SimpleNamespace(mode="selected_region"),
            fps=30,
        ),
        capture_region_provider=lambda: PhysicalRect(10, 20, 320, 200),
        recording_state_provider=lambda: "stopped",
    )

    source = service.snapshot_current()

    assert source.kind is SourceKind.REGION
    assert source.coordinate_space.width == 320
    assert source.coordinate_space.height == 200
    assert source.details["backend_id"] == "windows-capture-desktop"
    assert source.details["target_fps"] == 30
    assert source.details["physical_rect"] == {
        "left": 10,
        "top": 20,
        "width": 320,
        "height": 200,
    }
    assert source.source_revision.startswith("capture-config-sha256:")


def test_capture_current_screen_snapshot_rejects_unsupported_desktop_before_probe(
    monkeypatch,
):
    import screen_selector.capture.application.source_resolver as module

    monkeypatch.setattr(module, "supports_screen_capture", lambda: False)
    service = CaptureSourceSnapshotService(
        frame_manager=SimpleNamespace(has_external_source=lambda: False),
        capture_settings=SimpleNamespace(
            source_settings=SimpleNamespace(source_type="screen"),
            capture_scope_settings=SimpleNamespace(mode="selected_region"),
            fps=30,
        ),
        capture_region_provider=lambda: pytest.fail(
            "desktop geometry must not be probed on an unsupported platform"
        ),
        recording_state_provider=lambda: "stopped",
    )

    with pytest.raises(SourceResolutionError, match="unavailable on this platform"):
        service.snapshot_current()


class _FakeLiveBackend:
    def __init__(self):
        self.targets = []
        self.closed = False

    def capture(self, target):
        self.targets.append(target)
        return FramePacket(
            sequence=len(self.targets),
            captured_at_ns=123_000_000 + len(self.targets),
            width=2,
            height=2,
            stride=8,
            pixels=bytes([1, 2, 3, 255] * 4),
            source_kind=target.kind,
            source_id=target.source_id,
        )

    def close(self):
        self.closed = True


def _live_spec():
    return SourceSpec(
        source_id="live-region",
        kind=SourceKind.REGION,
        source_ref="virtual-desktop:10,20,2,2",
        source_revision="capture-target-revision-1",
        coordinate_space=CoordinateSpace(
            coordinate_space_id="live-region.pixels",
            revision="live-region.space.v1",
            width=2,
            height=2,
        ),
        color_space="BGRA",
        details={
            "backend_id": "test-live",
            "physical_rect": {"left": 10, "top": 20, "width": 2, "height": 2},
        },
    )


@pytest.mark.parametrize("backend_id", ["windows-capture-desktop", "mss"])
def test_runtime_provider_rejects_builtin_backends_without_desktop_session(
    monkeypatch, backend_id
):
    import screen_selector.capture.application.source_provider as module

    monkeypatch.setattr(module, "supports_screen_capture", lambda: False)
    spec = replace(
        _live_spec(),
        details={**_live_spec().details, "backend_id": backend_id},
    )
    provider = CaptureSourceProvider(
        live_backend_factories={backend_id: lambda: pytest.fail("backend must not load")}
    )

    with pytest.raises(SourceUnavailableError, match="unavailable on this platform"):
        provider.open_source(spec, session_id="unsupported-desktop")


def test_x11_window_support_never_admits_windows_graphics_capture(monkeypatch):
    from screph_process import platform_support

    monkeypatch.setattr(platform_support, "current_platform", lambda: "linux")
    monkeypatch.setenv("DISPLAY", ":fixture")
    monkeypatch.setenv("XDG_SESSION_TYPE", "x11")
    monkeypatch.delenv("WAYLAND_DISPLAY", raising=False)
    assert platform_support.supports_window_capture()
    spec = replace(_live_spec(), details={**_live_spec().details, "backend_id": "windows-capture-desktop"})
    provider = CaptureSourceProvider(
        live_backend_factories={"windows-capture-desktop": lambda: pytest.fail("Windows backend must not load")}
    )
    with pytest.raises(SourceUnavailableError, match="only on Windows"):
        provider.open_source(spec, session_id="x11-desktop")


@pytest.mark.parametrize("stop_during_read", [False, True])
def test_temporal_adapter_closes_native_source_on_reader_after_external_stop(stop_during_read):
    from screen_selector.capture.application.source_temporal_reader import SourceTemporalFrameReader
    from screen_selector.capture.application.temporal_reader import TemporalInputSnapshot, TemporalReadSpec

    entered, release = threading.Event(), threading.Event()
    close_threads, errors, packets = [], [], []

    class Backend(_FakeLiveBackend):
        def capture(self, target):
            if stop_during_read:
                entered.set()
                assert release.wait(2)
            return super().capture(target)

        def close(self):
            close_threads.append(threading.current_thread())
            super().close()

    backend = Backend()
    adapter = SourceTemporalFrameReader(
        source_provider=CaptureSourceProvider(live_backend_factories={"test-live": lambda: backend}),
        source_spec=_live_spec(), session_id="temporal-source",
    )
    read_spec = TemporalReadSpec(TemporalInputSnapshot("live-snapshot", ()), adapter.implementation_id)

    def read():
        try:
            adapter.open(read_spec)
            packets.append(adapter.read_next())
            entered.set()
            assert release.wait(2)
        except Exception as exc:
            errors.append(exc)
        finally:
            try:
                adapter.close("reader_finished")
            except Exception as exc:
                errors.append(exc)

    worker = threading.Thread(target=read)
    worker.start()
    try:
        assert entered.wait(2)
        adapter.close("outside_stop")
        assert not backend.closed
    finally:
        release.set()
        worker.join(3)
    assert not worker.is_alive() and not errors
    assert backend.closed and close_threads == [worker]
    assert (packets[0] is None) == stop_during_read


def test_capture_source_provider_uses_exact_live_backend_and_physical_rect():
    backend = _FakeLiveBackend()
    spec = _live_spec()
    provider = CaptureSourceProvider(
        live_backend_factories={"test-live": lambda: backend}
    )
    session = provider.open_source(spec, session_id="session-live")

    frame = session.read_next()

    assert frame.frame_ref.sequence == 1
    assert frame.frame_ref.captured_at_ns == 123_000_001
    assert backend.targets[0].rect.left == 10
    assert backend.targets[0].rect.top == 20
    session.close("test")
    assert backend.closed


def test_live_source_cancel_waits_for_reader_and_closes_on_owning_thread():
    entered, release = threading.Event(), threading.Event()
    closed_threads = []

    class BlockingBackend(_FakeLiveBackend):
        def capture(self, target):
            entered.set()
            assert release.wait(2)
            return super().capture(target)

        def close(self):
            closed_threads.append(threading.current_thread())
            super().close()

    backend = BlockingBackend()
    session = CaptureSourceProvider(
        live_backend_factories={"test-live": lambda: backend},
    ).open_source(_live_spec(), session_id="cancel-source")
    results, errors = [], []

    def reader():
        try:
            results.append(session.read_next())
        except Exception as exc:
            errors.append(exc)
        finally:
            session.close("reader_finally")

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        assert entered.wait(1)
        with pytest.raises(RuntimeError, match="owning thread"):
            session.read_next()
        session.close("user_stop")
        assert not backend.closed and session._backend is backend
    finally:
        release.set()
        thread.join(2)
    assert not thread.is_alive() and not errors
    assert results == [None] and closed_threads == [thread]
    assert session._backend is None


def test_video_pacing_is_cancelled_and_resources_close_on_reader(monkeypatch, tmp_path):
    path = tmp_path / "paced.avi"
    writer = cv2.VideoWriter(str(path), cv2.VideoWriter_fourcc(*"MJPG"), 10.0, (16, 12))
    assert writer.isOpened()
    for value in (20, 80):
        writer.write(np.full((12, 16, 3), value, dtype=np.uint8))
    writer.release()
    spec = CaptureSourceResolver().resolve_file(
        str(path.resolve()), timing=SourceTimingMode.FASTEST,
    )
    session = CaptureSourceProvider().open_source(
        replace(spec, timing=SourceTimingMode.FIXED_FPS, fixed_fps=0.001),
        session_id="paced-source",
    )
    waiting = threading.Event()
    original_wait = session._close_requested.wait

    def tracked_wait(timeout):
        waiting.set()
        return original_wait(timeout)

    monkeypatch.setattr(session._close_requested, "wait", tracked_wait)
    frames, errors = [], []

    def reader():
        try:
            frames.extend((session.read_next(), session.read_next()))
        except Exception as exc:
            errors.append(exc)
        finally:
            session.close("reader_finally")

    thread = threading.Thread(target=reader)
    thread.start()
    try:
        assert waiting.wait(2)
        session.close("cancel_pacing")
    finally:
        session.close("test_cleanup")
        thread.join(2)
    assert not thread.is_alive() and not errors
    assert len(frames) == 2 and frames[0] is not None and frames[1] is None
    assert session._capture is None and not session._path.exists()


@pytest.mark.parametrize("fps", [float("nan"), float("inf"), -float("inf")])
def test_source_rejects_nonfinite_pacing(fps):
    with pytest.raises(ValueError, match="finite positive"):
        replace(_live_spec(), timing=SourceTimingMode.FIXED_FPS, fixed_fps=fps)


def test_source_rejects_fractional_physical_coordinates():
    spec = _live_spec()
    details = dict(spec.details)
    details["physical_rect"] = {**details["physical_rect"], "left": 10.5}
    session = CaptureSourceProvider(
        live_backend_factories={"test-live": _FakeLiveBackend},
    ).open_source(replace(spec, details=details), session_id="fractional-source")
    try:
        with pytest.raises(SourceUnavailableError, match="malformed"):
            session.read_next()
    finally:
        session.close("test")


def _wait_for_terminal(controller, qt_application=None, timeout=5.0):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if qt_application is not None:
            qt_application.processEvents()
        state = controller.refresh_state()
        owner_state = str(state.control_snapshot.state.get("state") or "")
        if owner_state in {"finished", "stopped", "error"}:
            return state
        time.sleep(0.01)
    raise AssertionError("source preview did not reach a terminal state")


def test_source_preview_target_publishes_resolvable_base_frame(tmp_path):
    path = tmp_path / "frame.png"
    _write_image(path)
    source = _image_spec(path)
    provider = CaptureSourcePreviewRuntimeTargetProvider()
    context = RuntimeCatalogContext(program_mode="general", source=source)
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)),
        context,
    )
    assert controller.state.selected_target_id == "screph.capture.source_preview"
    attached = controller.open_selected(configuration={}, source=source)
    assert attached.lifecycle is WorkbenchLifecycle.ATTACHED
    assert controller.action_availability()["start"] == (True, "")

    controller.submit_action("start")
    terminal = _wait_for_terminal(controller)

    assert terminal.control_snapshot.state["state"] == "finished"
    samples = {
        sample.channel_id: sample
        for sample in terminal.inspection_snapshot.latest_samples
    }
    base = samples[SOURCE_BASE_FRAME_CHANNEL]
    assert isinstance(base.payload_ref, EphemeralPayloadHandle)
    assert len(controller.resolve_inspection_payload(base.payload_ref)) == 4 * 3 * 4
    controller.close()


def test_source_preview_reports_cleanup_failure_as_error():
    allow_close = threading.Event()
    reader_thread = []
    owner_close_threads = []

    def read_next(**kwargs):
        reader_thread.append(threading.get_ident())
        return None

    def fail_close(_reason):
        if threading.get_ident() != reader_thread[0]:
            return
        owner_close_threads.append(threading.get_ident())
        if not allow_close.is_set():
            raise OSError("native close failed")

    session = SimpleNamespace(read_next=read_next, close=fail_close)
    source = _live_spec()
    provider = CaptureSourcePreviewRuntimeTargetProvider(
        SimpleNamespace(
            provider_id="tests.failing-close",
            supported_kinds=lambda: (source.kind,),
            open_source=lambda spec, **kwargs: session,
        )
    )
    controller = RunInspectionController(
        RuntimeTargetCatalog((provider,)), RuntimeCatalogContext(program_mode="general", source=source),
    )
    try:
        controller.open_selected(configuration={}, source=source)
        controller.submit_action("start")
        terminal = _wait_for_terminal(controller)
        assert terminal.control_snapshot.state["state"] == "error"
        assert "native close failed" in terminal.control_snapshot.state["error"]
        assert controller.action_availability()["start"][0] is False
        assert controller.action_availability()["stop"][0] is True
    finally:
        allow_close.set()
        controller.close()
    assert owner_close_threads == reader_thread * 2


@pytest.mark.parametrize("cancel_before_start", [False, True])
def test_source_preview_start_reservation_is_released_on_failure_or_detach(monkeypatch, cancel_before_start):
    from runtime.control import AckStatus, ControlCommandEnvelope
    from runtime.inspection import InProcessRuntimeInspectionHub
    from screen_selector.capture.application.runtime_preview_target import SourcePreviewControlBackend, SOURCE_PREVIEW_START

    opened = []
    hub = InProcessRuntimeInspectionHub()
    backend = SourcePreviewControlBackend(
        source_spec=_live_spec(), inspection_hub=hub,
        source_provider=SimpleNamespace(provider_id="tests.start", supported_kinds=lambda: (),
                                        open_source=lambda *args, **kwargs: opened.append(True)),
    )
    session, _ = backend.attach()
    command = ControlCommandEnvelope(command_id="start", correlation_id="start", session=session,
                                     capability_id=SOURCE_PREVIEW_START, capability_version="1.0", expected_state_revision=0)
    if cancel_before_start:
        backend.subscribe(session, lambda event: backend.detach(session) if event.payload["state"] == "starting" else None)
    else:
        def fail_start(_thread):
            raise RuntimeError("thread creation failed")
        monkeypatch.setattr(threading.Thread, "start", fail_start)
    try:
        ack = backend.submit(session, command)
        if cancel_before_start:
            assert ack.status is AckStatus.ACCEPTED
            backend.attach()
        else:
            assert ack.status is AckStatus.FAILED
            assert backend.get_state(session).state["state"] == "error"
            assert backend.describe_target().capabilities[0].available
            assert backend.submit(session, command) == ack
        assert backend._worker is None
        assert opened == []
    finally:
        backend.close()
        hub.close()


def test_source_preview_events_keep_order_when_observer_stops_during_start():
    from runtime.control import ControlCommandEnvelope
    from runtime.inspection import InProcessRuntimeInspectionHub
    from screen_selector.capture.application.runtime_preview_target import SourcePreviewControlBackend, SOURCE_PREVIEW_START, SOURCE_PREVIEW_STOP

    hub = InProcessRuntimeInspectionHub()
    opened = []
    backend = SourcePreviewControlBackend(
        source_spec=_live_spec(), inspection_hub=hub,
        source_provider=SimpleNamespace(provider_id="tests.stop", supported_kinds=lambda: (),
                                        open_source=lambda *args, **kwargs: opened.append(True)),
    )
    session, _ = backend.attach()
    events = []
    finished = threading.Event()

    def stop_on_start(event):
        if event.payload["state"] == "starting":
            current = backend.get_state(session).session
            backend.submit(current, ControlCommandEnvelope(command_id="stop", correlation_id="stop", session=current,
                capability_id=SOURCE_PREVIEW_STOP, capability_version="1.0", expected_state_revision=current.state_revision))

    def record(event):
        events.append((event.sequence, event.payload["state"]))
        if event.payload["state"] == "stopped":
            finished.set()

    backend.subscribe(session, stop_on_start)
    backend.subscribe(session, record)
    try:
        backend.submit(session, ControlCommandEnvelope(command_id="start", correlation_id="start", session=session,
            capability_id=SOURCE_PREVIEW_START, capability_version="1.0", expected_state_revision=0))
        assert finished.wait(2)
        assert events == [(1, "starting"), (2, "stopping"), (3, "stopped")]
        assert opened == []
    finally:
        backend.close()
        hub.close()


def test_source_preview_frame_is_rendered_in_workbench_viewport(
    tmp_path,
    qt_application,
    qtbot,
):
    from runtime.workbench.ui import RunInspectionWindow

    path = tmp_path / "frame.png"
    _write_image(path)
    source = _image_spec(path)
    controller = RunInspectionController(
        RuntimeTargetCatalog((CaptureSourcePreviewRuntimeTargetProvider(),)),
        RuntimeCatalogContext(program_mode="general", source=source),
    )
    window = RunInspectionWindow(controller)
    window.attach_button.click()
    qt_application.processEvents()
    assert window.start_button.isEnabled()

    window.start_button.click()
    terminal = _wait_for_terminal(controller, qt_application)
    qt_application.processEvents()

    assert terminal.control_snapshot.state["state"] == "finished"
    assert not window.viewport_title._image.isNull()
    assert window.viewport_title._image.width() == 4
    assert window.viewport_title._image.height() == 3
    window.close()
    qtbot.waitUntil(lambda: window._close_owner.is_stopped()
                    and controller.state.lifecycle is WorkbenchLifecycle.CLOSED)
    assert not window.isVisible()
    window.deleteLater()
    qt_application.processEvents()
