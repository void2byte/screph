"""Current Selector persistence/history adapter for the independent catalog owner."""
from PySide6.QtCore import QObject, Signal

from camera_calibration.application.library import CalibrationLibrary
from vision.calibration import CalibrationError
from .undo.canvas_project_participants import install_canvas_project_participant_registry
from .undo.snapshot_project_commands import SnapshotProjectMutationGateway


class CameraCalibrationProjectService(QObject):
    changed = Signal()

    def __init__(self, canvas, *, admission=None):
        window = getattr(canvas, "main_window_logic", None)
        super().__init__(window if isinstance(window, QObject) else None)
        self.canvas = canvas
        self.admission = admission or (lambda: False)
        self.library = CalibrationLibrary()
        registry = install_canvas_project_participant_registry(canvas)
        registry.register("camera_calibration_library", capture=self.snapshot,
                          restore=self.restore, owner=self)

    def snapshot(self):
        return self.library.to_dict()

    def replace_library_silently(self, library: CalibrationLibrary) -> None:
        if not isinstance(library, CalibrationLibrary):
            raise TypeError("library must be CalibrationLibrary")
        self.library = library

    def publish_library(self) -> None:
        self.changed.emit()

    def restore(self, value):
        # Validation finishes before replacing the live owner.
        library = CalibrationLibrary.from_dict(value) if value is not None else CalibrationLibrary()
        self.library = library
        self.changed.emit()

    def _mutate(self, action, *, label):
        if not self.admission():
            raise CalibrationError("Calibration authoring is unavailable in this program mode")
        before = self.snapshot()
        candidate = CalibrationLibrary.from_dict(before)
        result = action(candidate)
        after = candidate.to_dict()
        if before == after:
            return result
        window = getattr(self.canvas, "main_window_logic", None)
        history = getattr(window, "project_undo_service", None)
        self.restore(after)
        if history is not None:
            gateway = SnapshotProjectMutationGateway(history, restore_callback=self.restore)
            gateway.record_applied(before, after, label=label)
        else:
            marker = getattr(window, "mark_dirty", None)
            if callable(marker):
                marker()
        return result

    def publish(self, profile):
        return self._mutate(lambda library: library.add(profile), label=self.tr("Сохранить профиль камеры"))

    def publish_advanced(self, artifact):
        return self._mutate(lambda library: library.add_advanced(artifact), label=self.tr("Сохранить пространственную калибровку"))

    def bind(self, binding):
        return self._mutate(lambda library: library.bind(binding), label=self.tr("Назначить профиль источнику"))

    def unbind(self, source_id):
        return self._mutate(lambda library: library.unbind(source_id), label=self.tr("Убрать привязку калибровки"))

    def resolve(self, ref):
        return self.library.resolve(ref)

    def resolve_for_source(self, ref, **source):
        if not self.admission():
            raise CalibrationError("Calibration application is unavailable in this program mode")
        return self.library.resolve_for_source(ref, **source)

    def binding_for_source(self, source_id):
        return self.library.binding_for_source(source_id)


def install_camera_calibration_project_service(canvas, *, admission=None):
    existing = getattr(canvas, "camera_calibration_project_service", None)
    if existing is not None:
        if not isinstance(existing, CameraCalibrationProjectService):
            raise CalibrationError("Incompatible calibration project owner")
        if admission is not None:
            existing.admission = admission
        return existing
    service = CameraCalibrationProjectService(canvas, admission=admission)
    canvas.camera_calibration_project_service = service
    return service
