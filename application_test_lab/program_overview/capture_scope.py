"""Own the Capture timeline restored by the overview's copied project."""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path
from time import monotonic

from PySide6.QtCore import QCoreApplication, QTimer

from screen_selector.capture.domain.external_sources import SOURCE_KIND_IMAGE_FILE
from screen_selector.capture.domain.project_timeline_state import read_project_timeline_state
from screen_selector.selector.persistence.project_location import resolve_project_location
from ..journeys.base import PrerequisiteUnavailable


class ProjectCaptureScope:
    """Load synchronous image timelines only, starting from an idle empty owner."""

    def __init__(self, ex):
        self.ex = ex
        self.widget = ex.selector.screen_capture_widget
        self.capture = self.widget.controller
        self.source = self.capture.source_controller
        self.frames = self.capture.model.frame_manager
        self.settings = self.capture.model.capture_settings
        self.closed = False
        self._owned_binding = None
        self._owned_settings = None
        self._require_idle()
        self._require_empty()
        if (self.settings.source_settings.source_type not in {"screen", "media_files"}
                or self.settings.source_settings.auto_start_stream):
            raise PrerequisiteUnavailable(QCoreApplication.translate("ApplicationTestLabCatalog", "Обзор проекта требует неактивный экранный или файловый источник"))
        self._original_timeline = deepcopy(self.widget.get_project_timeline_state())
        self._original_settings = deepcopy(asdict(self.settings.source_settings))
        self._original_selection = deepcopy(self.widget.get_timeline_selection_snapshot())
        self._original_binding = self._binding()
        ex.audit.watch("overview_capture.timeline", self.timeline_signature)
        ex.audit.watch("overview_capture.source", self.source_signature)
        ex.audit.watch("overview_capture.selection", self.selection_signature)
        ex.defer(self.close)

    def _require_idle(self):
        if (self.capture.is_recording() or self.capture.is_paused()
                or self.capture.playback_controller.is_playing or self.source.is_stream_active
                or self.widget.has_pending_media_import() or self.source.is_media_update_pending
                or self.source.has_active_media_import()):
            raise PrerequisiteUnavailable(QCoreApplication.translate("ApplicationTestLabCatalog", "Обзор проекта требует свободный Capture без записи, воспроизведения и импорта"))

    def _require_empty(self):
        if self.widget.get_frame_count() or self.frames.get_timeline_media_source_specs():
            raise PrerequisiteUnavailable(QCoreApplication.translate("ApplicationTestLabCatalog", "Обзор проекта требует пустую временную ленту без чужих источников"))

    def timeline_signature(self):
        return {"timeline_id": self.frames.timeline_id,
                "timeline_revision": self.frames.timeline_revision,
                "frames": self.widget.get_frame_count(),
                "sources": len(self.frames.get_timeline_media_source_specs())}

    def source_signature(self):
        encoded = json.dumps(asdict(self.settings.source_settings), sort_keys=True,
                             ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        return sha256(encoded).hexdigest()

    def selection_signature(self):
        return asdict(self.widget.get_timeline_selection_snapshot())

    def _binding(self):
        return (self.frames.timeline_id, self.frames.timeline_revision,
                self.frames.external_source_generation, self.widget.get_frame_count(),
                tuple((spec.asset_id, spec.asset_revision_id, spec.clip_id,
                       str(Path(spec.path).resolve()))
                      for spec in self.frames.get_timeline_media_source_specs()))

    def _settings_binding(self):
        values = deepcopy(asdict(self.settings.source_settings))
        for spec in values["source_paths"]:
            for field in ("fingerprint_algorithm", "fingerprint_digest", "fingerprint_size_bytes",
                          "fingerprint_modified_ns", "fingerprint_verification_level"):
                spec.pop(field, None)
        return values

    def load_project(self, descriptor):
        if self.closed or self._owned_binding is not None:
            raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog", "Контекст обзорного проекта уже использован или закрыт"))
        self._require_idle()
        self._require_empty()
        descriptor = Path(descriptor).resolve(strict=True)
        descriptor.relative_to(self.ex.output.resolve())
        state = read_project_timeline_state(resolve_project_location(descriptor).canonical_path)
        if state is not None:
            if state.kind not in {"empty", "media"} or any(
                    spec.kind != SOURCE_KIND_IMAGE_FILE for spec in state.sources):
                raise PrerequisiteUnavailable(QCoreApplication.translate("ApplicationTestLabCatalog", "Обзорный проект требует синхронную ленту изображений"))
            for spec in state.sources:
                Path(spec.path).resolve(strict=True).relative_to(self.ex.output.resolve())
        try:
            return self.ex.canvas.load_project(str(descriptor))
        finally:
            # Image-file imports commit synchronously, even if a later Canvas
            # check fails. Retain ownership so that failure can release them.
            self._owned_binding = self._binding()
            self._owned_settings = self._settings_binding()

    def close(self):
        if self.closed:
            return
        try:
            self._require_idle()
            if self._owned_binding is None:
                self._require_empty()
                if (self._binding() != self._original_binding
                        or asdict(self.settings.source_settings) != self._original_settings):
                    raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog", "Неиспользованный обзор не владеет изменённым Capture"))
            else:
                if self._binding() != self._owned_binding or self._settings_binding() != self._owned_settings:
                    raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog", "Лента обзорного проекта заменена; чужое состояние не очищается"))
                if not self.widget.restore_project_timeline_state(deepcopy(self._original_timeline)):
                    raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog", "Исходная пустая лента Capture не восстановлена"))
                if not self.settings.update_source_settings(**deepcopy(self._original_settings)):
                    raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog", "Исходные настройки источника Capture не восстановлены"))
                self.capture.apply_timeline_selection_snapshot(deepcopy(self._original_selection))
                self._require_idle()
                self._require_empty()
                if (self.widget.get_project_timeline_state() != self._original_timeline
                        or asdict(self.settings.source_settings) != self._original_settings
                        or self.widget.get_timeline_selection_snapshot() != self._original_selection):
                    raise RuntimeError(QCoreApplication.translate("ApplicationTestLabCatalog", "Состояние Capture после обзора не совпадает с исходным"))
            self.closed = True
        except Exception:
            self.ex.context.session_tainted = True
            raise


def project_capture_cleanup_result(ex, error, details, *, blocked=False):
    """Drain jobs and release the project's Capture before Canvas restoration."""
    nav = getattr(ex, "navigation", None)
    scope = getattr(nav, "capture_scope", None)
    if not isinstance(scope, ProjectCaptureScope):
        return error, details, blocked
    from ..runtime_cleanup import runtime_cleanup_result
    result = runtime_cleanup_result(ex, error, details, blocked=blocked)
    if result is None:
        return None
    error, details, blocked = result
    policy = getattr(getattr(ex, "panel", None), "automatic_compute", None)
    if policy is not None:
        policy.invalidate()
    jobs = getattr(getattr(getattr(ex, "panel", None), "context_ports", None), "jobs", None)
    if jobs is not None and jobs.is_running:
        ex.timer.stop()
        outcome = getattr(ex, "_project_capture_finish", None)
        if outcome is None:
            ex._project_capture_finish = error, details, blocked
            ex._project_capture_deadline = monotonic() + 8
            jobs.cancel("Release overview project Capture before Canvas restoration")
        if monotonic() < ex._project_capture_deadline:
            QTimer.singleShot(50, lambda: ex._finish(*ex._project_capture_finish[:2],
                                                   blocked=ex._project_capture_finish[2]))
            return None
        ex.context.session_tainted = True
        return (error + "; " + QCoreApplication.translate("ApplicationTestLabCatalog", "CV-задача не завершилась до освобождения обзорной ленты")).lstrip("; "), details, False
    try:
        nav.restore_capture_source()
        scope.close()
    except Exception as failure:
        ex.context.session_tainted = True
        error = (error + "; " + QCoreApplication.translate("ApplicationTestLabCatalog", "Не удалось освободить Capture обзорного проекта") + ": " + str(failure)).lstrip("; ")
        blocked = False
    return error, details, blocked
