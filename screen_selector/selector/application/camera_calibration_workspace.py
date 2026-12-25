"""Selector composition for the independent optical calibration workspace."""
from __future__ import annotations

from dataclasses import asdict, is_dataclass
import hashlib
import json

from PySide6.QtCore import QObject, QCoreApplication
from ui_common.application_shutdown import application_shutdown_barrier


def source_context_key(source, *, consumer_scope=""):
    """Lease acquisition identity/geometry, never the next frame's pixel content."""
    geometry = source.get("geometry") if source else None
    if is_dataclass(geometry):
        geometry = asdict(geometry)
    payload = {"consumer_scope": consumer_scope, "source_id": source.get("source_id", "") if source else "",
        "source_revision": source.get("source_revision", "") if source else "", "geometry": geometry}
    return "source-context:" + hashlib.sha256(json.dumps(payload,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


class CameraCalibrationWorkspace(QObject):
    """One retained window, one mode projection, Capture remains device owner."""

    ALLOWED_MODES = {"general", "industrial", "uav", "ground_robotics"}

    def __init__(self, owner, capture, source_panel):
        super().__init__(owner)
        self.owner = owner
        self.capture = capture
        self.source_panel = source_panel
        self.dialog = None
        self._mode = ""
        self._consumer_target = None
        self._source_lease = ""
        self._refreshing_source_lease = False
        self.program_mode_projection_revision = 0
        from .camera_calibration_project_service import install_camera_calibration_project_service
        self.project_service = install_camera_calibration_project_service(owner.canvas_controller, admission=self.admitted)
        source_panel.calibration_requested.connect(self.open_for_capture)
        inspector = getattr(owner, "image_analysis_widget", None)
        if inspector is not None:
            inspector.calibration_requested.connect(self.open_for_inspector)
        source_panel.source_type_changed.connect(self._source_changed)
        capture.controller.model.capture_settings.source_settings_changed.connect(self._source_changed)
        canvas_changed = getattr(owner.canvas_controller, "source_image_changed", None)
        if canvas_changed is not None:
            canvas_changed.connect(self._source_changed)
        application_shutdown_barrier().watch_tasks(self, self.active_task_descriptions, window=owner)
        service = getattr(owner, "program_mode_transition_service", None)
        result = getattr(service, "last_result", None)
        self.refresh_program_mode_context(program_mode=getattr(result, "effective_mode", ""),
                                          projection_revision=getattr(service, "projection_revision", 0))

    def admitted(self):
        service = getattr(self.owner, "program_mode_transition_service", None)
        return self._mode in self.ALLOWED_MODES and not getattr(service, "projection_error", "")

    def open(self):
        if not self.admitted():
            return False
        if self.dialog is None:
            from camera_calibration.ui.dialog import CalibrationDialog
            from camera_calibration.assistant.port import resolve_camera_agent_runtime
            source_provider = self._source_context
            self.dialog = CalibrationDialog(self.owner, frame_provider=self._frame_provider(), admission=self.admitted,
                project_service=self.project_service, source_provider=source_provider,
                agent_runtime=resolve_camera_agent_runtime(self.owner))
            self.dialog.extensions.timeline_provider = self._timeline_input
            self.dialog.extensions.presentation.activate_persistence()
            library = self.dialog.extensions.library
            if library is not None:
                library.use_visual_odometry.connect(self._use_visual_odometry)
                library.use_uav.connect(self._use_uav)
            manager = getattr(self.owner, "translation_manager", None)
            if manager is not None:
                manager.register_widget(self.dialog)
        self.dialog.set_action_admission(True)
        self._source_context()
        self.dialog.extensions.assistant.resume_for_owner_show()
        self.dialog.extensions.library.set_source_context()
        self.dialog.show()
        self.dialog.raise_()
        self.dialog.activateWindow()
        return True

    def open_for_capture(self):
        self._consumer_target = None
        return self.open()

    def _timeline_input(self, start=None, end=None, stride=1):
        """Freeze metadata on the GUI thread; file reads belong to its worker."""
        from uuid import uuid4
        if not self.admitted():
            raise ValueError("Calibration is unavailable in this mode")
        count = self.capture.get_frame_count()
        if start is None:
            return count
        if any(type(v) is not int for v in (start, end, stride)) or not 0 <= start <= end < count or stride < 1:
            raise ValueError("Invalid Capture frame range")
        indices = range(start, end + 1, stride)
        if len(indices) > 200:
            raise ValueError("Select at most 200 frames by increasing the stride")
        service = self.capture.temporal_source_service()
        before = service.revision_snapshot()
        manager = self.capture.controller.model.frame_manager
        specs = tuple(manager.get_timeline_media_source_specs())
        if not specs:
            raise ValueError(QCoreApplication.translate("CalibrationDialog", "Сначала экспортируйте записанные кадры Capture в папку и откройте её как источник."))
        entries = [asdict(service.freeze_range(index, index).entries[0]) for index in indices]
        if before != service.revision_snapshot():
            raise ValueError("Capture changed while freezing the range")
        needed = {row["source_frame_ref"]["asset_id"] for row in entries}
        return {"entries": entries, "sources": [asdict(spec) for spec in specs if spec.asset_id in needed],
                "snapshot_id": "calibration-" + uuid4().hex, "timeline_id": before["timeline_id"],
                "timeline_revision": before["timeline_revision"]}

    def open_for_inspector(self):
        self._consumer_target = ("inspector", None, None)
        return self.open()

    def open_for_sequence(self, host):
        self._consumer_target = ("sequence", host, host._editor_context_key())
        result = self.open()
        if result:
            self.dialog.extensions.library.set_source_context()
        return result

    def open_for_uav(self, panel):
        from screen_selector.cv.panel.calibration_profiles import uav_calibration_source
        source = uav_calibration_source(panel)
        self._consumer_target = ("uav", panel, source["source_revision"] if source else None)
        result = self.open()
        if result:
            self.dialog.extensions.library.set_source_context()
        return result

    def _current_source_context(self):
        from .camera_calibration_source import current_capture_calibration_source, current_canvas_calibration_source
        target = self._consumer_target
        if target is not None and target[0] == "sequence":
            from screen_selector.cv.panel.calibration_profiles import sequence_calibration_source
            return sequence_calibration_source(target[1])
        if target is not None and target[0] == "uav":
            from screen_selector.cv.panel.calibration_profiles import uav_calibration_source
            return uav_calibration_source(target[1])
        if target is not None and target[0] == "inspector":
            return current_canvas_calibration_source(self.owner.canvas_controller)
        return current_capture_calibration_source(self.owner) or current_canvas_calibration_source(self.owner.canvas_controller)

    def _source_context(self):
        source = self._current_source_context()
        self._refresh_source_lease(source)
        return source

    def _refresh_source_lease(self, source):
        target = self._consumer_target
        scope = target[0] + ":" + str(id(target[1])) if target and target[0] in {"sequence", "uav"} else target[0] if target else "capture"
        key = source_context_key(source, consumer_scope=scope)
        previous = self._source_lease
        self._source_lease = key
        dialog = self.dialog
        if dialog is None or self._refreshing_source_lease:
            return
        dialog._active_source_key = key
        if not previous or previous == key:
            return
        self._refreshing_source_lease = True
        try:
            # Frozen dataset identity is retained separately. Active model,
            # image/research and pending native leases belong to the old source.
            dialog.cancel_work()
            dialog.raw_confirmed.setChecked(False)
            panel = dialog.extensions.assistant
            panel.pause_for_owner_hide()
            panel.adapter.refresh_equipment_context()
            if dialog.extensions.library is not None:
                dialog.extensions.library.set_source_context(source)
            if dialog.isVisible() and self.admitted():
                panel.resume_for_owner_show()
        finally:
            self._refreshing_source_lease = False

    def _use_visual_odometry(self, profile):
        from screen_selector.cv.panel.calibration_profiles import set_sequence_camera_profile
        try:
            if not self.admitted() or self._consumer_target is None or self._consumer_target[0] != "sequence":
                raise ValueError(self.tr("Откройте калибровку из выбранной визуальной одометрии."))
            _, host, context = self._consumer_target
            set_sequence_camera_profile(host, profile, expected_context=context)
            self.dialog.extensions.library.status.setText(self.tr("Точная версия включена в рецепт визуальной одометрии."))
        except (ValueError, RuntimeError) as exc:
            self.dialog.extensions.library.status.setText(str(exc))

    def _use_uav(self, profile):
        from screen_selector.cv.panel.calibration_profiles import set_uav_camera_profile
        try:
            if not self.admitted() or self._consumer_target is None or self._consumer_target[0] != "uav":
                raise ValueError(self.tr("Откройте калибровку из выбранного источника UAV."))
            _, panel, source = self._consumer_target
            set_uav_camera_profile(panel, profile, expected_source=source)
            self.dialog.extensions.library.status.setText(self.tr("Точная версия назначена материалу UAV; выполните preflight."))
        except (ValueError, RuntimeError) as exc:
            self.dialog.extensions.library.status.setText(str(exc))

    def _frame_provider(self):
        if self.source_panel.current_source_type() in {"camera", "stream"}:
            return self.capture.controller.source_controller.calibration_frame_snapshot
        return None

    def _source_changed(self, *_args):
        self._source_context()
        if self.dialog is not None:
            provider = self._frame_provider()
            if provider != self.dialog._frame_provider:
                self.dialog.set_frame_provider(provider)

    def program_mode_transition_blocker(self):
        if self.dialog is not None and (self.dialog.is_busy or self.dialog.extensions.assistant.is_busy):
            return "camera_calibration_operation_active"
        return None

    def validate_program_mode_projection(self, mode):
        if mode not in {"general", "gui_automation", "industrial", "uav", "ground_robotics"}:
            raise ValueError("Unknown camera calibration program mode")

    def refresh_program_mode_context(self, *, program_mode, projection_revision):
        if program_mode:
            self.validate_program_mode_projection(program_mode)
        self._mode = program_mode
        self.program_mode_projection_revision = projection_revision
        self.refresh_action_admission()
        if not self.admitted() and self.dialog is not None:
            self.dialog.extensions.assistant.pause_for_owner_hide()
            self.dialog.hide()

    def refresh_action_admission(self):
        allowed = self.admitted()
        self.source_panel.set_calibration_available(allowed)
        inspector = getattr(self.owner, "image_analysis_widget", None)
        if inspector is not None:
            inspector.set_calibration_available(allowed)
        if self.dialog is not None:
            self.dialog.set_action_admission(allowed)

    def active_task_descriptions(self):
        result = []
        if self.dialog is not None and (self.dialog.is_busy or self.dialog.extensions.assistant.is_busy):
            result.append(self.tr("Калибровка камеры будет отменена; приложение дождётся остановки расчёта."))
        if self.dialog is not None and self.dialog.has_unsaved_dataset:
            result.append(self.tr("Набор калибровки камеры не сохранён. При закрытии программы его принятые кадры будут удалены; для продолжения позже сохраните набор в окне калибровки."))
        return result
