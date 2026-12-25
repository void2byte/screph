"""Lazy ROS settings owner. Opening settings never launches a ROS process."""

from PySide6.QtCore import QSignalBlocker
from PySide6.QtWidgets import QFrame, QScrollArea, QWidget

from gui.base_tab import BaseTab
from ros_integration.service import RosIntegrationService
from ros_integration.settings_schema import read_config
from .dialog import RosIntegrationDialog


class RosSettingsPage(BaseTab):
    def __init__(self, settings_manager, parent=None, *, deliver_frame=None, service=None):
        super().__init__(parent, settings_manager=settings_manager)
        self.settings_manager = settings_manager
        self._reload_pending = False
        self._subjects_reload_pending = False
        self.setObjectName("rosSettingsPage")
        self.scroll = QScrollArea(self)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        self.panel = RosIntegrationDialog(
            self, settings_manager=settings_manager,
            service=service or RosIntegrationService(settings_manager),
            deliver_frame=deliver_frame, embedded=True,
        )
        self.scroll.setWidget(self.panel)
        self.layout.addWidget(self.scroll)
        self.panel.jobs.finished.connect(self._load_when_idle)
        self.panel.jobs.finished.connect(self._refresh_subjects_when_idle)

    def load_config(self, _config=None):
        self._reload_pending = True
        self._load_when_idle()

    def _load_when_idle(self, _result=None):
        if not self._reload_pending or self.panel.jobs.is_running or self.panel._closing:
            return
        config = read_config(self.settings_manager)
        blockers = [QSignalBlocker(widget) for widget in [self.panel, *self.panel.findChildren(QWidget)]]
        try:
            self.panel._project_changed()
            self.panel._load_config(config)
            self.panel._show_code_subjects(config.code_subject_id, notify=False)
            self.panel.evaluate_checkbox.setChecked(False)
        finally:
            del blockers
        self._reload_pending = False
        # The running session keeps its admitted config. The new draft is
        # applied explicitly after Stop, exactly like edits in the form.
        self.refresh_subjects_when_idle()
        self.panel._update_controls()

    def refresh_subjects_when_idle(self):
        self._subjects_reload_pending = True
        self._refresh_subjects_when_idle()

    def _refresh_subjects_when_idle(self, _result=None):
        if (not self._subjects_reload_pending or self.panel.jobs.is_running
                or self.panel._closing or self.panel._live):
            return
        self._subjects_reload_pending = False
        self.panel._refresh_subjects()

    def retranslate_ui(self):
        if hasattr(self, "panel"):
            self.panel.retranslate_ui()

    def cleanup(self):
        self.panel.cleanup()

    @property
    def cleanup_complete(self):
        return self.panel.cleanup_complete
