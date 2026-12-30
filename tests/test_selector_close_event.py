from types import SimpleNamespace

import pytest
from PySide6.QtWidgets import QLineEdit, QWidget

from screen_selector.selector.ui.shell import main_window_events


class _DummyEvent:
    def __init__(self):
        self._accepted = True

    def accept(self):
        self._accepted = True

    def ignore(self):
        self._accepted = False

    def isAccepted(self):
        return self._accepted


class _DummyUIManager:
    def __init__(self):
        self.cleaned = False

    def cleanup_resources(self):
        self.cleaned = True


class _DummyCaptureWidget:
    def __init__(self):
        self.cleaned = False
        self.pending_import = False
        self.wait_calls = []
        self.cancel_calls = []
        self.wait_result = True
        self.cancel_result = True

    def cleanup(self):
        self.cleaned = True

    def has_pending_media_import(self):
        return self.pending_import

    def pending_media_import_summary(self):
        return "checking 1/1" if self.pending_import else ""

    def wait_for_pending_media_import_before_close(self, *, timeout_ms):
        self.wait_calls.append(timeout_ms)
        self.pending_import = not self.wait_result
        return self.wait_result

    def cancel_pending_media_import_before_close(self, *, timeout_ms):
        self.cancel_calls.append(timeout_ms)
        self.pending_import = not self.cancel_result
        return self.cancel_result


class _DummyMainWindow:
    def __init__(self, *, unsaved_changes=False, data_manager=None):
        self.unsaved_changes = unsaved_changes
        self.ui_manager = _DummyUIManager()
        self._closing_for_update = False
        self.disconnect_calls = 0
        self.cv_panel_widget = None
        self.screen_capture_widget = _DummyCaptureWidget()
        if data_manager is not None:
            self.canvas_controller = type(
                "_Canvas",
                (),
                {"data_manager": data_manager},
            )()

    def disconnect_voice_annotation_signals(self):
        self.disconnect_calls += 1


def test_handle_close_event_saves_window_state_when_close_is_accepted(monkeypatch):
    saved = {"called": False}
    cv_shutdown = []

    def _mark_saved(_main_window):
        saved["called"] = True

    monkeypatch.setattr(main_window_events, "save_window_state", _mark_saved)

    window = _DummyMainWindow()
    window.cv_panel_widget = type(
        "_CvPanel",
        (),
        {"shutdown": lambda _self: cv_shutdown.append(True)},
    )()
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted() is True
    assert window.disconnect_calls == 1
    assert window.ui_manager.cleaned is True
    assert window.screen_capture_widget.cleaned is True
    assert cv_shutdown == [True]
    assert saved["called"] is True


def test_handle_close_event_writes_autosave_without_exit_prompt(monkeypatch):
    calls = []

    class _DataManager:
        def save_auto_save_now(self, *, skip_unchanged):
            calls.append("save")
            return True, "C:/tmp/autosave_session.json"

        def stop_auto_save(self):
            calls.append("stop")

    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    prompts = []
    monkeypatch.setattr(
        main_window_events.QMessageBox,
        "question",
        lambda *_args, **_kwargs: prompts.append(True),
    )

    window = _DummyMainWindow(unsaved_changes=True, data_manager=_DataManager())
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert calls == ["save", "stop"]
    assert prompts == []
    assert event.isAccepted() is True


@pytest.mark.parametrize("local_editor", [True, False])
def test_close_commits_only_the_closing_windows_editor_before_autosave(qtbot, monkeypatch, local_editor):
    calls = []

    def save(*, skip_unchanged):
        calls.append("save")
        return True, "autosave_session.json"

    window = QWidget()
    qtbot.addWidget(window)
    # Both cases save the same dirty project, including when another window
    # has focus and the closing window has no pending editor to commit.
    window.unsaved_changes = True
    window.disconnect_voice_annotation_signals = lambda: None
    window.ui_manager = _DummyUIManager()
    window.screen_capture_widget = _DummyCaptureWidget()
    window.canvas_controller = SimpleNamespace(
        data_manager=SimpleNamespace(save_auto_save_now=save, stop_auto_save=lambda: None),
    )
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    host = window if local_editor else QWidget()
    if host is not window:
        qtbot.addWidget(host)
    editor = QLineEdit(host)
    editor.editingFinished.connect(lambda: calls.append(editor.text()))
    host.show()
    host.activateWindow()
    editor.setFocus()
    qtbot.waitUntil(editor.hasFocus)
    editor.insert("edited")
    event = _DummyEvent()
    main_window_events.handle_close_event(window, event)
    assert event.isAccepted()
    assert calls == (["edited", "save"] if local_editor else ["save"])
    assert editor.hasFocus() is not local_editor


@pytest.mark.parametrize("frame_count", [0, 3], ids=["cleared-timeline", "selected-frame"])
def test_close_finishes_capture_before_saving_clean_project_selection(monkeypatch, frame_count):
    calls = []

    class Capture(_DummyCaptureWidget):
        def auto_save_recording_before_close(self, *, closing_window):
            assert closing_window is window
            calls.append("finish_capture")
            return True, ""

        def get_frame_count(self):
            return frame_count

        def get_project_timeline_state(self):
            return {"kind": "recorded" if frame_count else "empty", "frame_count": frame_count}

    class DataManager:
        def save_auto_save_now(self, *, skip_unchanged):
            assert calls == ["cancel_pending_shot", "finish_capture"]
            calls.append("save_current_frame")
            return True, "autosave_session.json"

        def stop_auto_save(self):
            calls.append("stop")

    class FrameService:
        def cancel_pending_capture(self):
            calls.append("cancel_pending_shot")

    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    window = _DummyMainWindow(unsaved_changes=False, data_manager=DataManager())
    window.isEnabled = lambda: True
    window.setEnabled = lambda enabled: calls.append(("enabled", enabled))
    window.screen_capture_widget = Capture()
    window.frame_service = FrameService()
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted()
    assert calls == ["cancel_pending_shot", "finish_capture", "save_current_frame", "stop"]


def test_close_before_startup_does_not_overwrite_unloaded_autosave(monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import Mock

    manager = SimpleNamespace(save_auto_save_now=Mock(), stop_auto_save=Mock())
    window = _DummyMainWindow(unsaved_changes=True, data_manager=manager)
    window.frame_service = SimpleNamespace(startup_pending=True, cancel_pending_capture=Mock())
    window.screen_capture_widget.get_project_timeline_state = Mock(return_value={"kind": "empty"})
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted()
    manager.save_auto_save_now.assert_not_called()
    manager.stop_auto_save.assert_called_once()
    window.frame_service.cancel_pending_capture.assert_called_once()


def test_close_transaction_rejects_reentrant_close_and_releases_guard(monkeypatch):
    window = _DummyMainWindow()
    nested = _DummyEvent()
    calls = []

    class Capture(_DummyCaptureWidget):
        def auto_save_recording_before_close(self, *, closing_window):
            calls.append("finish_capture")
            main_window_events.handle_close_event(window, nested)
            assert window._selector_closing
            return True, ""

    window.screen_capture_widget = Capture()
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    outer = _DummyEvent()

    main_window_events.handle_close_event(window, outer)

    assert not nested.isAccepted()
    assert outer.isAccepted()
    assert not window._selector_closing
    assert calls == ["finish_capture"]


def test_handle_close_event_commits_pending_geometry_without_exit_prompt(monkeypatch):
    calls = []

    class _Canvas:
        def finalize_pending_geometry_edit(self, *, trigger, decision):
            calls.append((trigger, decision.commit, decision.refresh_targets))
            return True

    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    window = _DummyMainWindow()
    window.canvas_controller = _Canvas()
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert calls == [("window_close", True, ())]
    assert event.isAccepted() is True


def test_handle_close_event_blocks_close_when_autosave_fails(monkeypatch):
    class _DataManager:
        current_save_diagnostics = {"error": "access denied"}

        def save_auto_save_now(self, *, skip_unchanged):
            return False, "C:/tmp/autosave_session.json"

    prompts = []
    monkeypatch.setattr(
        main_window_events,
        "_confirm_close_despite_failed_autosave",
        lambda _window, **kwargs: prompts.append(kwargs) or False,
    )

    window = _DummyMainWindow(unsaved_changes=True, data_manager=_DataManager())
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert len(prompts) == 1
    assert "access denied" in prompts[0]["text"]
    assert event.isAccepted() is False
    assert window.disconnect_calls == 0
    assert window.ui_manager.cleaned is False
    assert window.screen_capture_widget.cleaned is False


def test_handle_close_event_can_force_close_when_autosave_fails(monkeypatch):
    class _DataManager:
        current_save_diagnostics = {"error": "access denied"}

        def save_auto_save_now(self, *, skip_unchanged):
            return False, "C:/tmp/autosave_session.json"

    prompts = []
    monkeypatch.setattr(
        main_window_events,
        "_confirm_close_despite_failed_autosave",
        lambda _window, **kwargs: prompts.append(kwargs) or True,
    )
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)

    window = _DummyMainWindow(unsaved_changes=True, data_manager=_DataManager())
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert len(prompts) == 1
    assert prompts[0]["force_button_text"] == "Закрыть без сохранения проекта"
    assert event.isAccepted() is True
    assert window.ui_manager.cleaned is True
    assert window.screen_capture_widget.cleaned is True


def test_handle_close_event_blocks_close_when_capture_autosave_fails(monkeypatch):
    class _CaptureWidget:
        def __init__(self):
            self.cleaned = False

        def auto_save_recording_before_close(self, *, closing_window):
            return False, "disk full"

        def cleanup(self):
            self.cleaned = True

    prompts = []
    monkeypatch.setattr(
        main_window_events,
        "_confirm_close_despite_failed_autosave",
        lambda _window, **kwargs: prompts.append(kwargs) or False,
    )

    window = _DummyMainWindow()
    window.screen_capture_widget = _CaptureWidget()
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert len(prompts) == 1
    assert prompts[0]["force_button_text"] == "Закрыть без сохранения записи"
    assert event.isAccepted() is False
    assert window.screen_capture_widget.cleaned is False


def test_handle_close_event_blocks_close_when_capture_import_is_active(monkeypatch):
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    monkeypatch.setattr(
        main_window_events,
        "_ask_pending_capture_import_close_action",
        lambda _window, _summary: main_window_events._CAPTURE_IMPORT_STAY,
    )
    window = _DummyMainWindow()
    window.screen_capture_widget.pending_import = True
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted() is False
    assert window.screen_capture_widget.cleaned is False


def test_handle_close_event_waits_for_active_capture_import(monkeypatch):
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    monkeypatch.setattr(
        main_window_events,
        "_ask_pending_capture_import_close_action",
        lambda _window, _summary: main_window_events._CAPTURE_IMPORT_WAIT,
    )
    window = _DummyMainWindow()
    window.screen_capture_widget.pending_import = True
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted() is True
    assert window.screen_capture_widget.wait_calls == [60_000]
    assert window.screen_capture_widget.cancel_calls == []
    assert window.screen_capture_widget.cleaned is True


def test_handle_close_event_cancels_active_capture_import(monkeypatch):
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    monkeypatch.setattr(
        main_window_events,
        "_ask_pending_capture_import_close_action",
        lambda _window, _summary: main_window_events._CAPTURE_IMPORT_CANCEL,
    )
    window = _DummyMainWindow()
    window.screen_capture_widget.pending_import = True
    window.screen_capture_widget.wait_result = False
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted() is True
    assert window.screen_capture_widget.wait_calls == []
    assert window.screen_capture_widget.cancel_calls == [5_000]
    assert window.screen_capture_widget.cleaned is True


def test_handle_close_event_blocks_close_when_capture_import_cancel_fails(monkeypatch):
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    monkeypatch.setattr(
        main_window_events,
        "_ask_pending_capture_import_close_action",
        lambda _window, _summary: main_window_events._CAPTURE_IMPORT_CANCEL,
    )
    confirmations = []
    monkeypatch.setattr(
        main_window_events,
        "_confirm_close_despite_active_capture_import",
        lambda _window, summary: confirmations.append(summary) or False,
    )
    window = _DummyMainWindow()
    window.screen_capture_widget.pending_import = True
    window.screen_capture_widget.cancel_result = False
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted() is False
    assert window.screen_capture_widget.cancel_calls == [5_000]
    assert confirmations == ["checking 1/1"]
    assert window.screen_capture_widget.cleaned is False


def test_handle_close_event_can_force_close_when_capture_import_cancel_fails(
    monkeypatch,
):
    monkeypatch.setattr(main_window_events, "save_window_state", lambda _window: None)
    monkeypatch.setattr(
        main_window_events,
        "_ask_pending_capture_import_close_action",
        lambda _window, _summary: main_window_events._CAPTURE_IMPORT_CANCEL,
    )
    confirmations = []
    monkeypatch.setattr(
        main_window_events,
        "_confirm_close_despite_active_capture_import",
        lambda _window, summary: confirmations.append(summary) or True,
    )
    window = _DummyMainWindow()
    window.screen_capture_widget.pending_import = True
    window.screen_capture_widget.cancel_result = False
    event = _DummyEvent()

    main_window_events.handle_close_event(window, event)

    assert event.isAccepted() is True
    assert window.screen_capture_widget.cancel_calls == [5_000]
    assert confirmations == ["checking 1/1"]
    assert window.screen_capture_widget.cleaned is True
