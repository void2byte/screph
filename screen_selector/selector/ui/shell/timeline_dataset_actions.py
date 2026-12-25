"""Connect the shared Capture selection to Learning's existing task owner."""

from PySide6.QtCore import QObject, Slot
from shiboken6 import isValid


class TimelineDatasetActions(QObject):
    def __init__(self, main_window):
        super().__init__(main_window)
        self._window = main_window
        self._host = None

    def bind(self, host):
        if host is self._host:
            return
        previous, self._host = self._host, host
        if previous is not None and isValid(previous):
            previous.annotate_selected_frames_requested.disconnect(self.open_annotation)
            previous.set_dataset_annotation_available(False)
        if host is not None:
            host.annotate_selected_frames_requested.connect(self.open_annotation)
            workspace = getattr(self._window, "learning_workspace", None)
            host.set_dataset_annotation_available(
                getattr(workspace, "dataset_assistant", None) is not None
            )

    @Slot()
    def open_annotation(self):
        workspace = getattr(self._window, "learning_workspace", None)
        if workspace is None:
            return
        # Capture the selection before changing presentation or opening a dialog.
        workspace.dataset_assistant.open_timeline_selection()
        page = getattr(self._window, "learning_workspace_tab", None)
        if page is not None:
            self._window.capture_tabs.setCurrentWidget(page)
