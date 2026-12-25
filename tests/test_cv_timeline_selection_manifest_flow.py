from pathlib import Path

from screen_selector.cv.timeline.selection import (
    IntervalSelectionController,
    TimelineSelectionCoordinator,
    TimelineSelectionTransferResult,
    build_timeline_selection_region_backend,
)
from screen_selector.cv.timeline.timeline_canvas import TimelineCanvas


def _path_ref(filename: str) -> Path:
    return Path("tests") / "_path_refs" / filename


class _SnapshotSink:
    def set_snapshot(self, snapshot) -> None:
        self.snapshot = snapshot


class _CanvasStub:
    INTERACTION_IDLE = TimelineCanvas.INTERACTION_IDLE

    def set_interval_selection(self, snapshot) -> None:
        self.snapshot = snapshot

    def set_interaction_mode(self, mode: str) -> None:
        self.mode = mode


class _HostStub:
    def __init__(self) -> None:
        self.timeline_canvas = _CanvasStub()
        self.selection_toolbar = _SnapshotSink()
        self.selection_summary = _SnapshotSink()
        self.selection_list_editor = _SnapshotSink()
        self._selection_controller = IntervalSelectionController(
            region_backend=build_timeline_selection_region_backend()
        )
        self._selection_state = None
        self._state = type(
            "_State",
            (),
            {
                "implementation": "advanced",
                "frame_count": 42,
                "frame_rate": 10.0,
                "current_frame": 7,
                "source_type": "screen",
            },
        )()
        self.status_messages = []
        self.plugin_events = []
        self.warning_messages = []
        self.error_messages = []
        self.selection_changes = []
        self.interval_selection_changed = self._SignalStub(self.selection_changes)

    def _set_selection_interaction_mode(self, mode: str) -> None:
        self.timeline_canvas.set_interaction_mode(mode)

    def _refresh_ui(self) -> None:
        return None

    def set_status_message(self, message: str) -> None:
        self.status_messages.append(message)

    def _dispatch_plugin_event(self, name: str, **payload) -> None:
        self.plugin_events.append((name, payload))

    class _SignalStub:
        def __init__(self, sink: list[str]) -> None:
            self._sink = sink

        def emit(self, message: str) -> None:
            self._sink.append(message)

    @property
    def warning_emitted(self):
        return self._SignalStub(self.warning_messages)

    @property
    def error_occurred(self):
        return self._SignalStub(self.error_messages)


def test_selection_coordinator_exports_manifest(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    host._selection_controller.begin_interval(2, False)
    host._selection_controller.commit_interval(2, 5, False)

    target_path = _path_ref("selection_manifest.json")
    saved = {}
    monkeypatch.setattr(
        coordinator._transfer_service,
        "export_manifest",
        lambda host_arg, snapshot, context: saved.update(
            {"snapshot": snapshot, "path": target_path, "context": context}
        )
        or TimelineSelectionTransferResult(
            path=target_path,
            status_message="Manifest сохранён: selection_manifest.json",
            event_name="interval_selection_manifest_exported",
            event_payload={"path": str(target_path)},
        ),
    )

    coordinator.export_interval_selection_manifest()

    assert saved["path"] == Path(target_path)
    assert saved["context"]["implementation"] == "advanced"
    assert host.status_messages[-1] == "Manifest сохранён: selection_manifest.json"
    assert host.plugin_events[-1][0] == "interval_selection_manifest_exported"


def test_selection_coordinator_imports_manifest(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    source_path = _path_ref("selection_manifest.json")
    imported = host._selection_controller.commit_interval(11, 13, False)

    monkeypatch.setattr(
        coordinator._transfer_service,
        "import_manifest",
        lambda host_arg: TimelineSelectionTransferResult(
            path=source_path,
            snapshot=imported,
            status_message="Manifest загружен: selection_manifest.json",
            event_name="interval_selection_manifest_imported",
            event_payload={"path": str(source_path)},
        ),
    )
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: None,
    )

    coordinator.import_interval_selection_manifest()

    assert host.timeline_canvas.snapshot.active is not None
    assert host.timeline_canvas.snapshot.active.interval.normalized_start_frame == 11
    assert host.status_messages[-1] == "Manifest загружен: selection_manifest.json"
    assert host.plugin_events[-1][0] == "interval_selection_manifest_imported"


def test_selection_coordinator_exports_otio_like(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    host._selection_controller.begin_interval(2, False)
    host._selection_controller.commit_interval(2, 5, False)

    target_path = _path_ref("selection_otio_like.json")
    saved = {}
    monkeypatch.setattr(
        coordinator._transfer_service,
        "export_otio_like",
        lambda host_arg, snapshot, context: saved.update(
            {"snapshot": snapshot, "path": target_path, "context": context}
        )
        or TimelineSelectionTransferResult(
            path=target_path,
            status_message="OTIO-like экспорт сохранён: selection_otio_like.json",
            event_name="interval_selection_otio_like_exported",
            event_payload={"path": str(target_path)},
        ),
    )

    coordinator.export_interval_selection_otio_like()

    assert saved["path"] == Path(target_path)
    assert saved["context"]["frame_rate"] == 10.0
    assert host.status_messages[-1] == "OTIO-like экспорт сохранён: selection_otio_like.json"
    assert host.plugin_events[-1][0] == "interval_selection_otio_like_exported"


def test_selection_coordinator_empty_export_uses_service_feedback():
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)

    coordinator.export_interval_selection_manifest()

    assert host.status_messages[-1] == "Нет интервалов для экспорта в manifest."
    assert host.plugin_events == []
    assert host.warning_messages[-1] == "Нет интервалов для экспорта в manifest."


def test_selection_coordinator_imports_otio_like(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    source_path = _path_ref("selection_otio_like.json")

    imported = host._selection_controller.commit_interval(4, 9, False)
    monkeypatch.setattr(
        coordinator._transfer_service,
        "import_otio_like",
        lambda host_arg: TimelineSelectionTransferResult(
            path=source_path,
            snapshot=imported,
            status_message="OTIO-like импорт загружен: selection_otio_like.json",
            event_name="interval_selection_otio_like_imported",
            event_payload={"path": str(source_path)},
        ),
    )
    monkeypatch.setattr(
        "screen_selector.cv.timeline.selection.coordinator.save_timeline_selection_snapshot",
        lambda snapshot: None,
    )

    coordinator.import_interval_selection_otio_like()

    assert host.timeline_canvas.snapshot.active is not None
    assert host.timeline_canvas.snapshot.active.interval.normalized_start_frame == 4
    assert host.status_messages[-1] == "OTIO-like импорт загружен: selection_otio_like.json"
    assert host.plugin_events[-1][0] == "interval_selection_otio_like_imported"


def test_selection_coordinator_reports_cancelled_import_as_warning(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)

    monkeypatch.setattr(
        coordinator._transfer_service,
        "import_manifest",
        lambda host_arg: TimelineSelectionTransferResult(
            success=False,
            status_message="Импорт manifest отменён.",
            feedback_level="warning",
        ),
    )

    coordinator.import_interval_selection_manifest()

    assert host.status_messages[-1] == "Импорт manifest отменён."
    assert host.warning_messages[-1] == "Импорт manifest отменён."


def test_selection_coordinator_reports_transfer_errors(monkeypatch):
    host = _HostStub()
    coordinator = TimelineSelectionCoordinator(host)
    host._selection_controller.begin_interval(1, False)
    host._selection_controller.commit_interval(1, 2, False)

    monkeypatch.setattr(
        coordinator._transfer_service,
        "export_otio_like",
        lambda host_arg, snapshot, context: TimelineSelectionTransferResult(
            success=False,
            status_message="Не удалось выполнить 'Экспорт OTIO-like': boom",
            feedback_level="error",
        ),
    )

    coordinator.export_interval_selection_otio_like()

    assert host.status_messages[-1] == "Не удалось выполнить 'Экспорт OTIO-like': boom"
    assert host.error_messages[-1] == "Не удалось выполнить 'Экспорт OTIO-like': boom"
