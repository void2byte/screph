"""Opening presents Capture; only explicit commands acquire another frame."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from PySide6.QtCore import QObject, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QMessageBox, QWidget

from screen_selector.selector import app as selector_app
from screen_selector.selector.application import frame_service


class Capture(QObject):
    media_import_state_changed = Signal(object)

    def __init__(self, parent):
        super().__init__(parent)
        self.frames = []
        self.pending = False
        self.acquiring = False
        self.displayed = []
        self.metadata = []
        self.replacements = []
        self.report_project_timeline_restore_failure = Mock()
        self.manager = SimpleNamespace(
            timeline_id="timeline-1", timeline_revision=2,
            external_source_generation=0, external=False, current_frame=0,
        )
        self.manager.has_external_source = lambda: self.manager.external
        self.manager.timeline_mapping_service = lambda: SimpleNamespace(
            resolve_placement=lambda index: SimpleNamespace(source_frame_ref=SimpleNamespace(
                asset_id="asset", asset_revision_id="revision", source_frame_ordinal=index
            ))
        )
        self.controller = SimpleNamespace(model=SimpleNamespace(frame_manager=self.manager))

    @property
    def current_frame(self):
        return self.manager.current_frame

    @current_frame.setter
    def current_frame(self, value):
        self.manager.current_frame = value

    def get_frame_count(self):
        return len(self.frames)

    def is_media_import_pending(self):
        return self.pending

    def is_acquiring_frames(self):
        return self.acquiring

    def show_current_frame(self):
        if self.frames and not self.acquiring:
            self.displayed.append(self.current_frame)
            return True
        return False

    def add_captured_frame(self, pixmap, *, metadata, replace_external):
        if replace_external:
            self.frames.clear()
            self.manager.external = False
        self.frames.append(pixmap)
        self.metadata.append(metadata)
        self.replacements.append(replace_external)
        self.current_frame = len(self.frames) - 1
        self.show_current_frame()
        return True


class Screenshots(QObject):
    screenshot_ready = Signal(QPixmap)
    screenshot_failed = Signal(str)
    screenshot_cancelled = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.prepare_screenshot_target = Mock(side_effect=lambda on_finished: (on_finished("frozen-target"), True)[1])
        self.request_screenshot = Mock(return_value=True)
        self.cancel_pending_screenshot = Mock()
        self.get_last_capture_context_hint = Mock(return_value={"capture_origin": {"x": -32, "y": 0}})


@pytest.fixture
def window_factory(qapp, qtbot):
    def create(*, startup_pending=False):
        window = QWidget()
        qtbot.addWidget(window)
        window.screen_capture_widget = Capture(window)
        window.screenshot_service = Screenshots(window)
        window.canvas_controller = SimpleNamespace(
            source_revision=1, _project_generation=0, data_manager=SimpleNamespace(current_project_id="project-1")
        )
        window.update_status_bar = Mock()
        window.screenshot_captured = SimpleNamespace(emit=Mock())
        window.unsaved_changes = True
        window.frame_service = frame_service.SelectorFrameService(window, startup_pending=startup_pending)
        window.show()
        return window
    return create


def test_empty_opening_never_requests_capture(window_factory):
    window = window_factory()
    window.frame_service.show_opening_frame()
    window.frame_service.show_opening_frame()
    window.screenshot_service.request_screenshot.assert_not_called()
    window.screenshot_service.prepare_screenshot_target.assert_not_called()
    assert not window.screen_capture_widget.frames
    assert window.unsaved_changes
    window.screenshot_captured.emit.assert_not_called()


def test_failed_startup_preserves_saved_timeline_until_explicit_replacement(window_factory):
    window = window_factory(startup_pending=True)
    window.frame_service.complete_startup(restore_ok=False)
    assert not window.frame_service.startup_pending
    window.screen_capture_widget.report_project_timeline_restore_failure.assert_called_once()
    window.screenshot_service.request_screenshot.assert_not_called()


def test_reopening_republishes_selected_frame(window_factory):
    window = window_factory()
    capture = window.screen_capture_widget
    capture.frames = [object(), object(), object()]
    capture.current_frame = 1
    window.frame_service.show_opening_frame()
    assert capture.displayed == [1]
    window.screenshot_service.request_screenshot.assert_not_called()
    window.screenshot_captured.emit.assert_not_called()


@pytest.mark.parametrize("state", ["ready", "completed"])
def test_opening_waits_for_pending_import_and_restored_focus(window_factory, qtbot, state):
    window = window_factory()
    capture = window.screen_capture_widget
    capture.pending = True
    window.frame_service.show_opening_frame()
    assert not capture.displayed
    capture.frames = [object(), object(), object()]
    capture.pending = False
    capture.media_import_state_changed.emit({"state": state})
    capture.current_frame = 2
    qtbot.waitUntil(lambda: capture.displayed == [2])
    window.screenshot_service.request_screenshot.assert_not_called()


@pytest.mark.parametrize("state", ["failed", "error", "cancelled"])
def test_failed_import_never_requests_capture(window_factory, qtbot, state):
    window = window_factory()
    capture = window.screen_capture_widget
    capture.pending = True
    window.frame_service.show_opening_frame()
    capture.pending = False
    capture.media_import_state_changed.emit({"state": state})
    qtbot.wait(10)
    assert not capture.frames
    window.screenshot_service.request_screenshot.assert_not_called()


@pytest.mark.parametrize("restore_ok", [False, True])
def test_startup_completion_never_implicitly_captures(window_factory, restore_ok):
    window = window_factory(startup_pending=True)
    completed = []
    window.frame_service.startup_completed.connect(
        lambda ok: completed.append((ok, window.frame_service.startup_pending)))
    window.frame_service.show_opening_frame()
    window.frame_service.complete_startup(restore_ok=restore_ok)
    window.screenshot_service.request_screenshot.assert_not_called()
    assert completed == [(restore_ok, False)]
    window.screenshot_captured.emit.assert_not_called()


def test_explicit_capture_appends_without_reset_and_publishes_metadata(window_factory):
    window = window_factory()
    capture = window.screen_capture_widget
    capture.frames = [object(), object()]
    assert window.frame_service.request_explicit_capture()
    assert len(capture.frames) == 2  # Mutation starts only after successful acquisition.
    request = window.screenshot_service.request_screenshot.call_args.kwargs
    assert request["frozen_target"] == "frozen-target"
    assert request["should_capture"]()
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    assert len(capture.frames) == 3
    assert capture.displayed == [2]
    assert capture.replacements == [False]
    assert capture.metadata == [{"capture_origin": {"x": -32, "y": 0}}]
    assert window.unsaved_changes
    window.screenshot_captured.emit.assert_called_once_with()


@pytest.mark.parametrize("changed", ["project", "image", "timeline", "revision"])
def test_explicit_capture_rejects_stale_result(window_factory, changed):
    window = window_factory()
    window.frame_service.request_explicit_capture()
    if changed == "project":
        window.canvas_controller.data_manager.current_project_id = "project-2"
    elif changed == "image":
        window.canvas_controller.source_revision += 1
    elif changed == "timeline":
        window.screen_capture_widget.manager.timeline_id = "timeline-2"
    else:
        window.screen_capture_widget.manager.timeline_revision += 1
    assert not window.screenshot_service.request_screenshot.call_args.kwargs["should_capture"]()
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    assert not window.screen_capture_widget.frames
    window.screenshot_captured.emit.assert_not_called()


def test_failed_explicit_capture_preserves_timeline_and_allows_retry(window_factory):
    window = window_factory()
    window.screen_capture_widget.frames = [object()]
    window.frame_service.request_explicit_capture()
    window.screenshot_service.screenshot_failed.emit("capture unavailable")
    assert len(window.screen_capture_widget.frames) == 1
    assert window.frame_service.request_explicit_capture()
    window.screenshot_captured.emit.assert_not_called()


def test_rejected_timeline_publication_never_emits_screenshot_event(window_factory):
    window = window_factory()
    assert window.frame_service.request_explicit_capture()
    window.screen_capture_widget.add_captured_frame = Mock(return_value=False)
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    window.screen_capture_widget.add_captured_frame.assert_called_once()
    window.screenshot_captured.emit.assert_not_called()
    assert not window.screen_capture_widget.frames


@pytest.mark.parametrize("confirmed", [False, True])
def test_external_replacement_requires_confirmation_before_capture(window_factory, monkeypatch, confirmed):
    window = window_factory()
    capture = window.screen_capture_widget
    capture.frames = [object(), object()]
    capture.manager.external = True
    callbacks = []
    monkeypatch.setattr(frame_service, "show_non_blocking_message_box",
                        lambda *_, **kwargs: callbacks.append(kwargs["on_button"]))
    assert window.frame_service.request_explicit_capture()
    assert len(capture.frames) == 2
    window.screenshot_service.request_screenshot.assert_not_called()
    callbacks[0](QMessageBox.StandardButton.Yes if confirmed else QMessageBox.StandardButton.No)
    assert window.screenshot_service.request_screenshot.called is confirmed
    if confirmed:
        assert len(capture.frames) == 2
        window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
        assert len(capture.frames) == 1
        assert capture.replacements == [True]
        window.screenshot_captured.emit.assert_called_once_with()
    else:
        window.screenshot_captured.emit.assert_not_called()


def test_unrequested_screenshot_result_never_emits_an_explicit_capture_event(window_factory):
    window = window_factory()
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    assert not window.screen_capture_widget.frames
    window.screenshot_captured.emit.assert_not_called()


def test_rejected_capture_request_never_emits_on_late_result(window_factory):
    window = window_factory()
    window.screenshot_service.request_screenshot.return_value = False
    window.frame_service.request_explicit_capture()
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    assert not window.screen_capture_widget.frames
    window.screenshot_captured.emit.assert_not_called()


def test_global_hotkey_waits_for_startup_with_target_frozen_before_show(window_factory):
    window = window_factory(startup_pending=True)
    assert window.frame_service.request_explicit_capture()
    window.screenshot_service.prepare_screenshot_target.assert_called_once()
    window.screenshot_service.request_screenshot.assert_not_called()
    window.frame_service.complete_startup(restore_ok=True)
    assert window.screenshot_service.request_screenshot.call_args.kwargs["frozen_target"] == "frozen-target"
    window.screenshot_service.prepare_screenshot_target.assert_called_once()


def test_cancel_before_close_rejects_late_result(window_factory):
    window = window_factory()
    window.frame_service.request_explicit_capture()
    window.frame_service.cancel_pending_capture()
    window._selector_close_accepted = True
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    assert not window.screen_capture_widget.frames
    window.screenshot_service.cancel_pending_screenshot.assert_called_once()
    window.screenshot_captured.emit.assert_not_called()


def test_launcher_reopens_selected_frame_preserving_maximized_state(window_factory, monkeypatch, qtbot, qapp):
    window = window_factory()
    capture = window.screen_capture_widget
    capture.frames = [object(), object()]
    capture.current_frame = 1
    window.showMaximized()
    window.showMinimized()
    monkeypatch.setattr(selector_app, "_main_window_instance", window)
    assert selector_app.launch_main_window(
        settings_manager=object(), q_application_instance=qapp, voice_session_runtime=object()
    ) is window
    qtbot.waitUntil(lambda: capture.displayed == [1])
    assert not window.isMinimized()
    assert window.windowState() & Qt.WindowState.WindowMaximized
    window.screenshot_service.request_screenshot.assert_not_called()


def test_async_same_selected_frame_preview_does_not_cancel_explicit_capture(window_factory):
    window = window_factory(startup_pending=True)
    window.screen_capture_widget.frames = [object()]
    window.frame_service.request_explicit_capture()
    window.frame_service.complete_startup(restore_ok=True)
    window.canvas_controller.source_revision += 1
    preview = {
        "timeline_id": "timeline-1", "timeline_revision": 2, "frame_index": 0,
        "source_ref": "asset@revision", "frame_ref": "asset@revision:0",
    }
    window.canvas_controller.image_source = SimpleNamespace(
        context=SimpleNamespace(metadata={"preview_timeline_context": preview}),
        source_ref="asset@revision", frame_ref="asset@revision:0",
    )
    assert window.screenshot_service.request_screenshot.call_args.kwargs["should_capture"]()
    window.screenshot_service.screenshot_ready.emit(QPixmap(4, 4))
    assert len(window.screen_capture_widget.frames) == 2


def test_selected_frame_change_invalidates_pending_capture(window_factory):
    window = window_factory()
    window.screen_capture_widget.frames = [object(), object()]
    window.frame_service.request_explicit_capture()
    window.screen_capture_widget.current_frame = 1
    assert not window.screenshot_service.request_screenshot.call_args.kwargs["should_capture"]()


def test_stale_screenshot_cancellation_allows_next_explicit_request(window_factory):
    window = window_factory()
    window.frame_service.request_explicit_capture()
    window.canvas_controller.source_revision += 1
    assert not window.screenshot_service.request_screenshot.call_args.kwargs["should_capture"]()
    window.screenshot_service.screenshot_cancelled.emit()
    assert window.frame_service.request_explicit_capture()
    assert window.screenshot_service.request_screenshot.call_count == 2


def test_cancel_invalidates_pending_replacement_confirmation(window_factory, monkeypatch):
    window = window_factory()
    window.screen_capture_widget.frames = [object()]
    window.screen_capture_widget.manager.external = True
    callbacks = []
    monkeypatch.setattr(frame_service, "show_non_blocking_message_box",
                        lambda *_, **kwargs: callbacks.append(kwargs["on_button"]))
    window.frame_service.request_explicit_capture()
    window.frame_service.cancel_pending_capture()
    callbacks[0](QMessageBox.StandardButton.Yes)
    window.screenshot_service.request_screenshot.assert_not_called()


def test_global_hotkey_waits_for_async_project_restore_before_acquiring(window_factory, qtbot):
    window = window_factory(startup_pending=True)
    capture = window.screen_capture_widget
    window.frame_service.request_explicit_capture()
    capture.pending = True
    capture.media_import_state_changed.emit({"state": "loading"})
    window.frame_service.complete_startup(restore_ok=True)
    window.screenshot_service.request_screenshot.assert_not_called()
    capture.frames = [object()]
    capture.pending = False
    capture.media_import_state_changed.emit({"state": "completed"})
    qtbot.waitUntil(lambda: window.screenshot_service.request_screenshot.called)
    window.screenshot_service.prepare_screenshot_target.assert_called_once()
    assert window.screenshot_service.request_screenshot.call_args.kwargs["frozen_target"] == "frozen-target"


def test_launcher_keeps_selector_hidden_until_async_foreground_freeze_completes(window_factory, monkeypatch, qapp):
    window = window_factory()
    window.hide()
    callbacks = []
    window.screenshot_service.prepare_screenshot_target.side_effect = lambda on_finished: (callbacks.append(on_finished), True)[1]
    activate = Mock(wraps=window.activateWindow)
    monkeypatch.setattr(window, "activateWindow", activate)
    monkeypatch.setattr(selector_app, "_main_window_instance", window)
    assert selector_app.launch_main_window(settings_manager=object(), q_application_instance=qapp,
        voice_session_runtime=object(), capture_requested=True) is window
    assert not window.isVisible() and not activate.called
    window.screenshot_service.request_screenshot.assert_not_called()
    callbacks[0]("frozen-target")
    assert window.isVisible() and activate.called
    assert window.screenshot_service.request_screenshot.call_args.kwargs["frozen_target"] == "frozen-target"


@pytest.mark.parametrize("change", ["cancel", "project"])
def test_async_preparation_rejects_stale_continuation(window_factory, change):
    window = window_factory()
    callbacks = []
    window.screenshot_service.prepare_screenshot_target.side_effect = lambda on_finished: (callbacks.append(on_finished), True)[1]
    assert window.frame_service.request_explicit_capture()
    if change == "cancel":
        window.frame_service.cancel_pending_capture()
    else:
        window.canvas_controller.data_manager.current_project_id = "other-project"
    callbacks[0]("frozen-target")
    window.screenshot_service.request_screenshot.assert_not_called()
    assert window.frame_service._frozen_target is None
    if change == "project":
        window.update_status_bar.assert_called_once_with(
            window.frame_service.tr("Не удалось подготовить снимок экрана. Повторите запрос.")
        )


@pytest.mark.parametrize("synchronous", [True, False])
def test_failed_preparation_preserves_specific_capture_status(window_factory, synchronous):
    window = window_factory()
    reason = "x11_property_invalid"
    callbacks = []

    def finish(on_finished):
        window.update_status_bar(reason)
        window.screenshot_service.screenshot_failed.emit(reason)
        on_finished(None)

    def fail(on_finished):
        if synchronous:
            finish(on_finished)
        else:
            callbacks.append(on_finished)
        return not synchronous

    window.screenshot_service.prepare_screenshot_target.side_effect = fail
    completed = []
    assert window.frame_service.prepare_explicit_capture(on_finished=completed.append) is not synchronous
    if callbacks:
        assert window.frame_service._prepare_pending
        finish(callbacks[0])
    assert completed == [False]
    assert not window.frame_service._prepare_pending
    assert window.frame_service._frozen_target is None
    window.update_status_bar.assert_called_once_with(reason)
    window.screenshot_service.request_screenshot.assert_not_called()
