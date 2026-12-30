"""Real Capture storage, Canvas handoff and close/open selection resume."""

from types import SimpleNamespace

import pytest
from PySide6.QtCore import QObject, QTimer, Signal
from PySide6.QtGui import QColor, QPixmap
from PySide6.QtWidgets import QWidget

from screen_selector.capture import controller as capture_controller
from screen_selector.capture.application import export_controller
from screen_selector.capture.widget import ScreenCaptureWidget
from screen_selector.selector.application.capture_bridge import CaptureBridge
from settings_modules.settings_manager import SettingsManager
from i18n.translation_manager import TranslationManager


def frame(color):
    pixmap = QPixmap(32, 24)
    pixmap.fill(QColor(color))
    return pixmap


@pytest.fixture
def capture_factory(qtbot, tmp_path, monkeypatch):
    # Keep actual storage, autosave and media history outside user runtime data.
    monkeypatch.setattr(capture_controller, "get_runtime_file", lambda *_: tmp_path / "autosave")
    monkeypatch.setattr(export_controller, "get_runtime_file", lambda *_: tmp_path / "autosave")
    owned = []

    def create():
        index = len(owned)
        settings = SettingsManager(settings_file=str(tmp_path / f"settings_{index}.json"))
        translations = TranslationManager(settings)
        widget = ScreenCaptureWidget(translations, settings_manager=settings)
        qtbot.addWidget(widget)
        widget.controller.model.frame_manager.configure_storage(output_dir=tmp_path / f"storage_{index}")
        owned.append((widget, translations))
        return widget

    yield create
    for widget, translations in reversed(owned):
        widget.cleanup()
        translations.cleanup()


class Canvas(QObject):
    source_image_changed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.primary_view = QWidget(parent)
        self.image_source = None
        self.context = {}
        self.data_manager = SimpleNamespace(
            build_capture_context=self._build_context,
            set_current_capture_context=self._set_context,
        )

    def _build_context(self, *, base_image, prepared_image_digest, capture_metadata):
        return {
            **capture_metadata,
            "raw_size_px": {"w": base_image.width(), "h": base_image.height()},
            "source_image_hash": prepared_image_digest,
        }

    def _set_context(self, context, *, sync_canvas):
        assert not sync_canvas
        self.context = context

    def set_image_source(self, source):
        self.image_source = source
        self.source_image_changed.emit()


def test_initial_screenshot_reaches_canvas_with_exact_timeline_binding(capture_factory, qtbot):
    capture = capture_factory()
    root = QWidget()
    qtbot.addWidget(root)
    canvas = Canvas(root)
    bridge = CaptureBridge(SimpleNamespace(screen_capture_widget=capture, canvas_controller=canvas))
    capture.frame_selected.connect(bridge.on_screen_frame_selected)
    metadata = {"capture_origin": {"x": -100, "y": 25}, "capture_provenance": "selector_screenshot"}
    try:
        assert capture.add_initial_frame(frame("royalblue"), metadata=metadata)
        metadata["capture_origin"]["x"] = 999  # Caller no longer owns stored context.
        qtbot.waitUntil(lambda: canvas.image_source is not None)
        manager = capture.controller.model.frame_manager
        placement = manager.timeline_mapping_service().resolve_placement(0)
        source_ref = placement.source_frame_ref
        assert capture.get_frame_count() == 1
        assert canvas.image_source.image.pixelColor(0, 0) == QColor("royalblue")
        assert canvas.image_source.source_ref == f"{source_ref.asset_id}@{source_ref.asset_revision_id}"
        assert canvas.context["capture_timeline_placement"] == placement.to_dict()
        assert canvas.image_source.context.capture_origin == {"x": -100, "y": 25}
        assert canvas.context["source_image_hash"]
    finally:
        if bridge._preview_preparer is not None:
            bridge._preview_preparer.close()
            qtbot.waitUntil(lambda: bridge._preview_preparer._running is None)


def test_republishing_current_frame_does_not_move_selection(capture_factory, qtbot):
    capture = capture_factory()
    manager = capture.controller.model.frame_manager
    for color in ("red", "green", "blue"):
        manager.add_frame(frame(color))
    manager.flush_storage()
    capture.go_to_frame(1)
    selected = []
    capture.frame_selected.connect(selected.append)
    assert capture.show_current_frame()
    assert selected == [1]
    assert capture.get_current_frame_number() == 1
    assert capture.get_current_frame().toImage().pixelColor(0, 0) == QColor("green")


def test_initial_screenshot_does_not_replace_an_imported_source(capture_factory, qtbot, tmp_path):
    capture = capture_factory()
    source = tmp_path / "imported.png"
    assert frame("green").save(str(source))
    assert capture.import_media_sources([str(source)], append=False)
    qtbot.waitUntil(lambda: capture.get_frame_count() == 1 and not capture.is_media_import_pending())
    manager = capture.controller.model.frame_manager
    identity = (manager.timeline_id, manager.timeline_revision)
    assert not capture.add_initial_frame(frame("red"))
    assert (manager.timeline_id, manager.timeline_revision) == identity
    assert capture.get_frame(0).toImage().pixelColor(0, 0) == QColor("green")


@pytest.mark.parametrize("busy", ["import", "recording", "paused", "stream"])
def test_initial_frame_rejects_an_active_acquisition(capture_factory, monkeypatch, busy):
    capture = capture_factory()
    controller = capture.controller
    with monkeypatch.context() as patch:
        if busy == "import":
            patch.setattr(type(controller.source_controller), "is_media_update_pending", property(lambda _: True))
        elif busy == "stream":
            patch.setattr(type(controller.source_controller), "is_stream_active", property(lambda _: True))
        else:
            patch.setattr(controller, "is_recording" if busy == "recording" else "is_paused", lambda: True)
        assert not capture.add_initial_frame(frame("red"))
        assert capture.get_frame_count() == 0


def test_close_autosave_reopens_the_last_selected_frame(capture_factory, qtbot, tmp_path):
    original = capture_factory()
    manager = original.controller.model.frame_manager
    for color in ("red", "green", "blue"):
        manager.add_frame(frame(color))
    manager.flush_storage()
    original.go_to_frame(1)
    ok, error = original.auto_save_recording_before_close(closing_window=original)
    assert ok, error
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state, write_project_timeline_state
    project = tmp_path / "project" / "project.json"
    selected = manager.timeline_mapping_service().resolve_placement(1).to_dict()
    snapshot = original.get_project_timeline_state()
    original.cleanup()
    write_project_timeline_state(project, snapshot)
    state = read_project_timeline_state(project)
    assert state.kind == "recorded"
    restored = capture_factory()
    assert restored.restore_project_timeline_state(state)
    qtbot.waitUntil(lambda: restored.get_frame_count() == 3 and not restored.is_media_import_pending())
    assert restored.get_current_frame_number() == 1
    assert restored.get_current_frame().toImage().pixelColor(0, 0) == QColor("green")
    assert restored.controller.model.frame_manager.timeline_mapping_service().resolve_placement(1).to_dict() == selected


@pytest.mark.parametrize("entry_kind", ["result-descriptor", "canonical"])
def test_project_open_resolves_canonical_thirteen_frame_timeline(
    capture_factory, qtbot, tmp_path, monkeypatch, entry_kind,
):
    import json
    from pathlib import Path
    from unittest.mock import Mock
    from screen_selector.capture.domain.project_timeline_state import (
        project_timeline_state_path, read_project_timeline_state, write_project_timeline_state,
    )
    from screen_selector.selector.application import project_timeline_state_service as service
    from screen_selector.selector.persistence.project_package_reader import ProjectPackageReader

    root = tmp_path / "projects" / "scene"
    canonical = root / "SCREPH_SOURCE_PROJECT" / "scene.json"
    canonical.parent.mkdir(parents=True)
    canonical.write_text('{"json_role": "canonical_project"}', encoding="utf-8")
    descriptor = root / "scene.json"
    descriptor.write_text(json.dumps({
        "json_role": "result_project", "schema_version": "1.0.0",
        "source_project_ref": "SCREPH_SOURCE_PROJECT/scene.json",
    }), encoding="utf-8")
    sources = []
    for index in range(13):
        path = canonical.parent / f"frame_{index:02d}.png"
        assert frame(QColor(index, 20, 40)).save(str(path))
        sources.append(str(path))
    capture = capture_factory()
    assert capture.import_media_sources(sources, append=False)
    qtbot.waitUntil(lambda: capture.get_frame_count() == 13 and not capture.is_media_import_pending())
    capture.go_to_frame(9)
    manager = capture.controller.model.frame_manager
    placement = manager.timeline_mapping_service().resolve_placement(9).to_dict()
    write_project_timeline_state(canonical, capture.get_project_timeline_state())
    saved = read_project_timeline_state(canonical)
    assert saved.frame_count == 13 and saved.current_frame == 9
    assert not project_timeline_state_path(descriptor).exists()
    before = {p: p.read_bytes() for p in (canonical, descriptor, project_timeline_state_path(canonical))}
    capture.go_to_frame(0)

    # Recovery belongs to the completed project load, not to sidecar lookup.
    package_read = Mock(side_effect=AssertionError("Timeline lookup must not re-read/recover the package"))
    monkeypatch.setattr(ProjectPackageReader, "read", package_read)
    dialog = Mock()
    monkeypatch.setattr(service, "show_non_blocking_message_box", dialog)
    entry = descriptor if entry_kind == "result-descriptor" else canonical
    canvas = SimpleNamespace(
        current_project_file_path=str(entry), current_project_name="scene",
        base_pixmap=frame("orange"), data_manager=SimpleNamespace(current_project_id="loaded-project"),
    )
    cancel = Mock()
    window = SimpleNamespace(
        canvas_controller=canvas, screen_capture_widget=capture, update_status_bar=Mock(),
        frame_service=SimpleNamespace(startup_pending=False, cancel_pending_capture=cancel),
    )
    assert service.restore_project_timeline_state(window)
    qtbot.waitUntil(lambda: capture.get_frame_count() == 13 and not capture.is_media_import_pending())
    source = capture.controller.source_controller
    qtbot.waitUntil(lambda: not source.has_active_media_import())
    assert not source.is_media_update_pending
    assert capture.get_current_frame_number() == 9
    assert capture.get_current_frame().toImage().pixelColor(0, 0) == QColor(9, 20, 40)
    assert [Path(spec.path) for spec in manager.get_timeline_media_source_specs()] == [Path(p) for p in sources]
    assert manager.timeline_mapping_service().resolve_placement(9).to_dict() == placement
    assert (manager.timeline_id, manager.timeline_revision) == (saved.timeline_id, saved.timeline_revision)
    assert canvas.current_project_file_path == str(entry)
    assert canvas.current_project_name == "scene" and canvas.data_manager.current_project_id == "loaded-project"
    assert all(p.read_bytes() == content for p, content in before.items())
    cancel.assert_called_once()
    package_read.assert_not_called()
    dialog.assert_not_called()


def test_empty_pixmap_cannot_create_a_timeline_frame(capture_factory):
    capture = capture_factory()
    with pytest.raises(ValueError, match="nonempty"):
        capture.add_initial_frame(QPixmap())
    assert capture.get_frame_count() == 0


def test_explicit_still_appends_selects_and_requires_external_replacement(capture_factory, qtbot, tmp_path):
    capture = capture_factory()
    assert capture.add_captured_frame(frame("green"), metadata={"explicit": 1})
    manager = capture.controller.model.frame_manager
    asset = manager.timeline_mapping_service().resolve_placement(0).source_frame_ref.asset_id
    manager.finish_storage()
    manager.flush_storage()
    assert capture.add_captured_frame(frame("blue"), metadata={"explicit": 2})
    assert capture.get_current_frame_number() == 1
    assert manager.timeline_mapping_service().resolve_placement(1).source_frame_ref.asset_id == asset
    source = tmp_path / "external.png"
    frame("red").save(str(source))
    assert capture.import_media_sources([str(source)])
    qtbot.waitUntil(lambda: not capture.is_media_import_pending())
    with pytest.raises(RuntimeError, match="explicit"):
        manager.add_frame(frame("yellow"))
    assert not capture.add_captured_frame(frame("yellow"))
    assert capture.add_captured_frame(frame("yellow"), replace_external=True)
    assert capture.get_frame_count() == 1
    assert not manager.has_external_source()


def test_external_replacement_admission_failure_retains_source(capture_factory, qtbot, tmp_path, monkeypatch):
    from screen_selector.capture.domain.frame_store import CapturedFrameStore
    capture = capture_factory()
    source = tmp_path / "external.png"
    frame("red").save(str(source))
    assert capture.import_media_sources([str(source)])
    qtbot.waitUntil(lambda: not capture.is_media_import_pending())
    def reject(*_args):
        raise BufferError("Admission full")
    monkeypatch.setattr(CapturedFrameStore, "append", reject)
    with pytest.raises(BufferError):
        capture.add_captured_frame(frame("blue"), replace_external=True)
    assert capture.controller.model.frame_manager.has_external_source()
    assert capture.get_current_frame().toImage().pixelColor(0, 0) == QColor("red")


@pytest.mark.parametrize("cancel", [False, True])
def test_recorded_restore_rejects_tamper_and_cancel_has_no_late_commit(capture_factory, qtbot, tmp_path, monkeypatch, cancel):
    from threading import Event
    from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state, write_project_timeline_state
    from screen_selector.capture.application import recorded_timeline_restore as jobs
    original = capture_factory()
    original.add_captured_frame(frame("red"))
    project = tmp_path / "main.json"
    write_project_timeline_state(project, original.get_project_timeline_state())
    state = read_project_timeline_state(project)
    restored = capture_factory()
    restored.add_captured_frame(frame("blue"))
    errors, done = [], []
    restored.error_occurred.connect(errors.append)
    restored.media_import_state_changed.connect(done.append)
    if cancel:
        entered, release = Event(), Event()
        original_verify = jobs.verify_recorded_files
        def delayed(payload, *, checkpoint):
            entered.set()
            assert release.wait(5)
            original_verify(payload, checkpoint=checkpoint)
        monkeypatch.setattr(jobs, "verify_recorded_files", delayed)
        assert restored.restore_project_timeline_state(state)
        assert entered.wait(5)
        assert not restored.add_captured_frame(frame("green"))
        with pytest.raises(RuntimeError, match="не восстановлен"):
            restored.get_project_timeline_state()
        assert restored.cancel_pending_media_import_before_close()
        with pytest.raises(RuntimeError, match="не восстановлен"):
            restored.get_project_timeline_state()
        restored.clear_project_timeline()
        release.set()
        qtbot.waitUntil(lambda: not jobs._RUNNING)
        assert restored.get_frame_count() == 0
        assert restored.get_project_timeline_state()["kind"] == "empty"
        assert not errors
    else:
        from pathlib import Path
        Path(state.recorded["frames"][0]["path"]).write_bytes(b"corrupted")
        assert restored.restore_project_timeline_state(state)
        qtbot.waitUntil(lambda: bool(errors))
        assert not restored.is_media_import_pending()
        assert restored.get_current_frame().toImage().pixelColor(0, 0) == QColor("blue")
        with pytest.raises(RuntimeError, match="не восстановлен"):
            restored.get_project_timeline_state()
        assert restored.add_captured_frame(frame("yellow"))
        assert restored.get_project_timeline_state()["kind"] == "recorded"


def test_sync_restore_failure_requires_explicit_replacement_and_import_success(capture_factory, qtbot, tmp_path):
    capture = capture_factory()
    capture.report_project_timeline_restore_failure("missing source")
    with pytest.raises(RuntimeError, match="missing source"):
        capture.get_project_timeline_state()
    source = tmp_path / "frames"
    source.mkdir()
    frame("green").save(str(source / "one.png"))
    assert capture.import_media_sources([str(source)])
    with pytest.raises(RuntimeError, match="не восстановлен"):
        capture.get_project_timeline_state()
    qtbot.waitUntil(lambda: not capture.is_media_import_pending())
    assert capture.get_project_timeline_state()["kind"] == "media"
    assert not capture.import_media_sources([str(tmp_path / "missing.png")])
    assert capture.get_project_timeline_state()["kind"] == "media"


def test_recording_confirmation_keeps_external_until_accept_and_rejects_stale(capture_factory, qtbot, tmp_path, monkeypatch):
    from PySide6.QtWidgets import QMessageBox
    from unittest.mock import Mock
    import ui_common.non_blocking_dialogs as dialogs
    capture = capture_factory()
    source = tmp_path / "external.png"
    frame("red").save(str(source))
    assert capture.import_media_sources([str(source)])
    qtbot.waitUntil(lambda: not capture.is_media_import_pending())
    controller = capture.controller
    controller.model.capture_settings.update_source_settings(source_type="screen")
    calls = []
    monkeypatch.setattr(dialogs, "show_non_blocking_dialog", lambda dialog, **kwargs: calls.append(kwargs["on_finished"]))
    start = Mock()
    monkeypatch.setattr(controller.recording_controller, "start_recording", start)
    assert controller.start_recording()
    start.assert_not_called()
    assert controller.model.frame_manager.has_external_source()
    calls.pop()(QMessageBox.StandardButton.No)
    start.assert_not_called()
    assert controller.start_recording()
    controller.model.frame_manager._bump_timeline_revision("test_stale")
    calls.pop()(QMessageBox.StandardButton.Yes)
    start.assert_not_called()
    assert controller.start_recording()
    calls.pop()(QMessageBox.StandardButton.Yes)
    start.assert_called_once_with(replace_external=True)


def test_close_cancels_starting_owner_before_project_snapshot(capture_factory, monkeypatch):
    from unittest.mock import Mock
    capture = capture_factory()
    controller = capture.controller
    owner = controller.recording_controller
    owner._recording_state = "starting"
    monkeypatch.setattr(controller, "is_recording", lambda: False)
    cancel = Mock(side_effect=lambda: setattr(owner, "_recording_state", "stopped"))
    monkeypatch.setattr(owner, "stop_recording", cancel)
    with pytest.raises(RuntimeError, match="Остановите запись"):
        capture.get_project_timeline_state()
    assert capture.auto_save_recording_before_close(closing_window=capture) == (True, "")
    cancel.assert_called_once()
    assert capture.get_project_timeline_state()["kind"] == "empty"


def test_idle_close_checks_storage_errors_without_toggling_window(capture_factory, monkeypatch):
    capture = capture_factory()
    changes = []
    monkeypatch.setattr(capture, "setEnabled", changes.append)
    assert capture.auto_save_recording_before_close(closing_window=capture) == (True, "")
    manager = capture.controller.model.frame_manager
    monkeypatch.setattr(manager, "storage_diagnostics", lambda: {"error": "disk full"})
    assert capture.auto_save_recording_before_close(closing_window=capture) == (False, "disk full")
    assert changes == []


def test_close_guards_selector_while_stopping_all_producers(capture_factory, qtbot, monkeypatch):
    capture = capture_factory()
    selector = QWidget()
    qtbot.addWidget(selector)
    controller = capture.controller
    stopped = []

    def stop(owner):
        stopped.append((owner, selector.isEnabled(), capture.isEnabled()))
        owner._recording_state = "stopped"

    owners = (controller.recording_controller, controller.action_sequence_controller, controller.source_controller)
    for owner, state in zip(owners, ("starting", "paused", "recording")):
        monkeypatch.setattr(owner, "_recording_state", state)
        monkeypatch.setattr(owner, "stop_recording", lambda owner=owner: stop(owner))
    assert capture.auto_save_recording_before_close(closing_window=selector) == (True, "")
    assert stopped == [(owner, False, True) for owner in owners]
    assert selector.isEnabled()


@pytest.mark.parametrize("waiting_for", ["storage", "stopping"])
def test_close_guards_selector_through_nested_wait(capture_factory, qtbot, monkeypatch, waiting_for):
    capture = capture_factory()
    selector = QWidget()
    qtbot.addWidget(selector)
    controller = capture.controller
    manager = controller.model.frame_manager
    owner = controller.source_controller
    pending = waiting_for == "storage"
    monkeypatch.setattr(type(manager), "storage_pending", property(lambda self: pending))
    if waiting_for == "stopping":
        monkeypatch.setattr(owner, "_recording_state", "stopping")
        monkeypatch.setattr(owner, "stop_recording", lambda: pytest.fail("already stopping"))
    observed = []

    def finish():
        nonlocal pending
        observed.append((selector.isEnabled(), capture.isEnabled()))
        pending = False
        owner._recording_state = "stopped"

    QTimer.singleShot(0, selector, finish)
    assert capture.auto_save_recording_before_close(closing_window=selector) == (True, "")
    assert observed == [(False, True)]
    assert selector.isEnabled()


@pytest.mark.parametrize("enabled", [True, False])
def test_failed_stop_restores_original_window_state(capture_factory, monkeypatch, enabled):
    capture = capture_factory()
    capture.setEnabled(enabled)
    owner = capture.controller.recording_controller

    def fail():
        raise OSError("stop failed")

    with monkeypatch.context() as patch:
        patch.setattr(owner, "_recording_state", "starting")
        patch.setattr(owner, "stop_recording", fail)
        assert capture.auto_save_recording_before_close(closing_window=capture) == (False, "stop failed")
    assert capture.isEnabled() is enabled
