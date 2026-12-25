"""Selector composition of recordings of user actions into folders: mode, project folder and window."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QObject

from screen_selector.capture.application.folder_recordings import FolderRecordings
from screen_selector.selector.application.mode_feature_profiles import selector_capability_allowed_for_owner
from screen_selector.selector.application.selector_mode import SelectorCapability
from screen_selector.selector.application.snip_placement import project_folder
from ui_common.application_shutdown import application_shutdown_barrier


class ActionRecordingWorkspace(QObject):
    """Available only while the program automates graphical interfaces, like the recording itself."""

    def __init__(self, owner, capture, source_panel):
        super().__init__(owner)
        self.owner, self.source_panel = owner, source_panel
        self.window = None
        self.recordings = FolderRecordings(capture.controller, project_folder=self.project_folder,
                                           allowed=self.admitted, frame_pending=self.frame_pending, parent=self)
        source_panel.action_recording_requested.connect(self.open)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions, window=owner)
        self.refresh_program_mode_context()

    def admitted(self) -> bool:
        return selector_capability_allowed_for_owner(
            self.owner, SelectorCapability.WINDOWS_UI_AUTOMATION, context="ActionRecordingWorkspace")

    def project_folder(self) -> Path | None:
        return project_folder(getattr(self.owner, "canvas_controller", None))

    def frame_pending(self) -> bool:
        bridge = getattr(self.owner, "capture_bridge", None)
        return bridge is not None and bridge.pending_frame_publication() is not None

    def refresh_program_mode_context(self) -> None:
        """The mode changed: running recordings go on and can still be stopped, new ones are refused."""
        self.source_panel.set_action_recording_available(not self.recordings.blocker())
        if self.window is not None:
            self.window._sync_actions()

    def open(self) -> bool:
        if self.recordings.blocker():
            return False
        if self.window is None:
            from screen_selector.capture.ui.folder_recording_window import FolderRecordingWindow

            self.window = FolderRecordingWindow(self.recordings, self.owner)
            manager = getattr(self.owner, "translation_manager", None)
            if manager is not None:
                manager.register_widget(self.window)
        self.window.show()
        self.window.raise_()
        self.window.activateWindow()
        return True

    def active_task_descriptions(self) -> list[str]:
        running = [row for row in self.recordings.recordings() if row["running"]]
        return [self.tr("Запись действий в папку продолжится без Screph; на таймлайн она сама не попадёт.")
                ] if running else []
