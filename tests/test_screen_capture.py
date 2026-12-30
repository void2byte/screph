#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Smoke tests for the public screen capture widget API."""

import unittest
from unittest.mock import patch

from PySide6.QtCore import QObject, Signal
from PySide6.QtWidgets import QApplication, QLabel

from screen_selector.capture.widget import ScreenCaptureWidget


class _DummyTranslationManager:
    def translate(self, text: str) -> str:
        return text

    def register_widget(self, widget) -> None:
        del widget


class _DummyView(QObject):
    storage_settings_clicked = Signal()

    def bind_clip_groups(self, controller):
        self.clip_group_controller = controller


class _DummyController(QObject):
    timeline_selection_changed = Signal()
    frame_captured = Signal(object)
    frame_selected = Signal(int)
    media_import_state_changed = Signal(object)
    recording_started = Signal()
    recording_stopped = Signal()
    recording_paused = Signal()
    recording_resumed = Signal()
    export_finished = Signal(str)
    error_occurred = Signal(str)
    timeline_track_item_clicked = Signal(str, object)
    timeline_clip_remove_requested = Signal(object)
    timeline_clip_reorder_requested = Signal(object)

    def __init__(self, parent, translation_manager, *, settings_manager=None):
        super().__init__(parent)
        del translation_manager, settings_manager
        self.view = _DummyView(self)
        self.recording = False
        self.paused = False
        self.frame_count = 0
        self.compact_mode_calls = []
        self.timeline_refresh_calls = 0
        self.media_import_calls = []

    def setup_ui(self, layout):
        layout.addWidget(QLabel("capture smoke"))

    def retranslate_ui(self):
        return None

    def set_compact_mode(self, enabled: bool = True) -> None:
        self.compact_mode_calls.append(bool(enabled))

    def refresh_timeline_implementation(self) -> None:
        self.timeline_refresh_calls += 1

    def start_recording(self) -> bool:
        self.recording = True
        self.paused = False
        self.recording_started.emit()
        return True

    def pause_recording(self) -> bool:
        self.paused = True
        self.recording_paused.emit()
        return True

    def resume_recording(self) -> bool:
        self.paused = False
        self.recording_resumed.emit()
        return True

    def stop_recording(self) -> bool:
        self.recording = False
        self.paused = False
        self.recording_stopped.emit()
        return True

    def is_recording(self) -> bool:
        return self.recording

    def get_frame_count(self) -> int:
        return self.frame_count

    def cleanup(self):
        return None

    def delete_selected_frames(self, *, confirm: bool = True):
        del confirm
        return 0

    def auto_save_recording_before_close(self, *, closing_window):
        self.closing_window = closing_window
        return True, "C:/tmp/capture_autosave"

    def restore_project_timeline_state(self, state):
        self.restored_state = state
        return True

    def import_media_sources(
        self,
        source_paths,
        *,
        append: bool = False,
        focus_frame_index: int | None = None,
        timeline_id: str | None = None,
        timeline_revision: int | None = None,
    ):
        self.media_import_calls.append(
            (
                source_paths,
                bool(append),
                focus_frame_index,
                timeline_id,
                timeline_revision,
            )
        )
        return True


class ScreenCaptureTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self._controller_patch = patch(
            "screen_selector.capture.widget.ScreenCaptureController",
            _DummyController,
        )
        self._controller_patch.start()
        self.addCleanup(self._controller_patch.stop)
        plugins = patch("screen_selector.capture.plugin_host.install_capture_plugins")
        plugins.start()
        self.addCleanup(plugins.stop)
        self.widget = ScreenCaptureWidget(_DummyTranslationManager())

    def test_capture_forwards_storage_and_timeline_requests(self):
        requests = []
        self.widget.storage_settings_requested.connect(lambda: requests.append("storage"))
        self.widget.timeline_selection_changed.connect(lambda: requests.append("selection"))
        self.widget.controller.view.storage_settings_clicked.emit()
        self.widget.controller.timeline_selection_changed.emit()
        self.assertEqual(requests, ["storage", "selection"])

    def test_initial_state(self):
        self.assertFalse(self.widget.is_recording())
        self.assertEqual(self.widget.get_frame_count(), 0)
        self.assertTrue(self.widget.compact_mode)
        self.assertIs(self.widget.controller.view.clip_group_controller, self.widget.controller)
        self.assertEqual(self.widget.controller.compact_mode_calls, [True])

    def test_recording_control(self):
        self.assertFalse(self.widget.is_recording())

        self.assertTrue(self.widget.start_recording())
        self.assertTrue(self.widget.is_recording())

        self.assertTrue(self.widget.pause_recording())
        self.assertTrue(self.widget.controller.paused)

        self.assertTrue(self.widget.resume_recording())
        self.assertFalse(self.widget.controller.paused)

        self.assertTrue(self.widget.stop_recording())
        self.assertFalse(self.widget.is_recording())

    def test_auto_save_recording_before_close_delegates_to_controller(self):
        owner = QLabel()
        self.assertEqual(
            self.widget.auto_save_recording_before_close(closing_window=owner),
            (True, "C:/tmp/capture_autosave"),
        )
        self.assertIs(self.widget.controller.closing_window, owner)

    def test_restore_project_timeline_state_delegates_to_controller(self):
        state = {"kind": "empty"}
        self.assertTrue(self.widget.restore_project_timeline_state(state))
        self.assertEqual(self.widget.controller.restored_state, state)

    def test_import_media_sources_delegates_to_controller(self):
        self.assertTrue(
            self.widget.import_media_sources(
                ["C:/tmp/clip.mp4"],
                append=True,
                focus_frame_index=12,
            )
        )
        self.assertEqual(
            self.widget.controller.media_import_calls,
            [(["C:/tmp/clip.mp4"], True, 12, None, None)],
        )

    def tearDown(self):
        self.widget.cleanup()
        self.widget.deleteLater()
        self.app.processEvents()


if __name__ == "__main__":
    unittest.main()
