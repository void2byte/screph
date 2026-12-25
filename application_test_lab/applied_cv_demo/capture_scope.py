"""One owner for importing and releasing a photo in an initially empty Capture.

Only a single image file is accepted: its native import commits synchronously.
Video/folder jobs need their own cancellable operation owner and are excluded.
"""
from copy import deepcopy
from dataclasses import asdict
from hashlib import sha256
import json
from pathlib import Path

from screen_selector.capture.domain.external_sources import media_source_spec_from_path,SOURCE_KIND_IMAGE_FILE
from ..journeys.base import PrerequisiteUnavailable


class OwnedPhotoCaptureScope:
    def __init__(self,ex,*,audit_name="applied_photo_capture"):
        self.ex = ex
        self.widget = ex.selector.screen_capture_widget
        self.capture = self.widget.controller
        self.source = self.capture.source_controller
        self.frames = self.capture.model.frame_manager
        self.settings = self.capture.model.capture_settings
        self.closed = False
        self._requested_path = None
        self._owned_binding = None
        self._owned_source_settings = None
        self._framing = None
        self._require_idle()
        self._require_empty()
        if self.settings.source_settings.source_type not in {"screen","media_files"} or self.settings.source_settings.auto_start_stream:
            raise PrerequisiteUnavailable("Импорт учебной фотографии требует неактивный экранный или файловый источник")
        self._original_settings = deepcopy(asdict(self.settings.source_settings))
        self._original_selection = deepcopy(self.widget.get_timeline_selection_snapshot())
        ex.audit.watch(audit_name+".frames",self.widget.get_frame_count)
        ex.audit.watch(audit_name+".source_settings",self.source_settings_signature)
        ex.audit.watch(audit_name+".selection",self.selection_signature)
        ex.defer(self.close)

    def _require_idle(self):
        if (self.capture.is_recording() or self.capture.is_paused()
                or self.capture.playback_controller.is_playing or self.source.is_stream_active
                or self.widget.has_pending_media_import() or self.source.is_media_update_pending
                or self.source.has_active_media_import()):
            raise PrerequisiteUnavailable("Учебная фотография требует свободный Capture без записи, playback и импорта")

    def _require_empty(self):
        if self.widget.get_frame_count() or self.frames.get_timeline_media_source_specs():
            raise PrerequisiteUnavailable("Учебная фотография требует пустую временную ленту без чужих источников")

    def source_settings_signature(self):
        values = asdict(self.settings.source_settings)
        # Audit exact settings without printing prior paths or dormant URLs.
        encoded = json.dumps(values,ensure_ascii=False,sort_keys=True,separators=(",",":")).encode("utf-8")
        return dict(source_type=values["source_type"],sha256=sha256(encoded).hexdigest())

    def selection_signature(self):
        return asdict(self.widget.get_timeline_selection_snapshot())

    def set_framing(self, framing):
        if self.closed or self._framing is not None:
            raise RuntimeError("Владелец фотографии уже получил подгонку Canvas или закрыт")
        self._framing = framing

    def close_framing(self):
        if self._framing is not None:
            self._framing.close()

    def _binding(self):
        specs = self.frames.get_timeline_media_source_specs()
        return (self.frames.timeline_id,self.frames.external_source_generation,
                self.widget.get_frame_count(),
                tuple((spec.asset_id,spec.asset_revision_id,spec.clip_id,str(Path(spec.path).resolve())) for spec in specs))

    def _settings_binding(self):
        values = deepcopy(asdict(self.settings.source_settings))
        # Native fingerprint completion enriches the same asset's persisted
        # verification. It does not replace the selected source or clip.
        for spec in values["source_paths"]:
            for field in ("fingerprint_algorithm", "fingerprint_digest", "fingerprint_size_bytes",
                          "fingerprint_modified_ns", "fingerprint_verification_level"):
                spec.pop(field, None)
        return values

    def replace_photo(self,path):
        """The actual source operation; callers retain their normal frame-ready wait."""
        if self.closed or self._requested_path is not None:
            raise RuntimeError("Контекст фотографии уже закрыт или использован")
        self._require_idle()
        self._require_empty()
        path = Path(path).resolve(strict=True)
        try:
            path.relative_to(self.ex.output.resolve())
        except ValueError as error:
            raise ValueError("Учебный импорт должен находиться в собственном каталоге показа") from error
        spec = media_source_spec_from_path(path)
        if spec.kind != SOURCE_KIND_IMAGE_FILE:
            raise ValueError("Контекст предназначен для одной фотографии, не видео или папки")
        self._requested_path = path
        accepted = self.source.replace_media_sources([str(path)])
        self._owned_source_settings = self._settings_binding()
        specs = self.frames.get_timeline_media_source_specs()
        if (len(specs) == 1 and Path(specs[0].path).resolve() == path
                and self.widget.get_frame_count() == 1 and not self.source.is_media_update_pending):
            self._owned_binding = self._binding()
        if not accepted or self._owned_binding is None:
            raise RuntimeError("Capture не подтвердил синхронный импорт единственной учебной фотографии")
        return True

    def close(self):
        if self.closed:
            return
        try:
            self.close_framing()
            jobs = getattr(getattr(getattr(self.ex, "panel", None), "context_ports", None), "jobs", None)
            if jobs is not None and jobs.is_running:
                raise RuntimeError("CV-задача ещё выполняется; источник фотографии не освобождается")
            self._require_idle()
            if self._owned_binding is not None:
                if self._binding() != self._owned_binding:
                    raise RuntimeError("Источник учебной фотографии заменён; чужие кадры не очищаются")
            else:
                self._require_empty()
            if (self._owned_source_settings is not None
                    and self._settings_binding() != self._owned_source_settings):
                raise RuntimeError("Настройки источника учебной фотографии заменены; чужое состояние не очищается")
            if self._requested_path is None:
                if asdict(self.settings.source_settings) != self._original_settings:
                    raise RuntimeError("Неиспользованный контекст не владеет изменёнными настройками Capture")
            else:
                # Revoke decoder/fingerprint publication and release this exact
                # frame manager source; do not merely empty its frame cache.
                self.capture.clear_project_timeline()
                if not self.settings.update_source_settings(**deepcopy(self._original_settings)):
                    raise RuntimeError("Capture не сохранил восстановленные настройки источника")
                self.capture.apply_timeline_selection_snapshot(deepcopy(self._original_selection))
                self._require_idle()
                self._require_empty()
                if asdict(self.settings.source_settings) != self._original_settings:
                    raise RuntimeError("Исходные настройки источника Capture не восстановлены")
                if self.widget.get_timeline_selection_snapshot() != self._original_selection:
                    raise RuntimeError("Исходный выбор таймлайна Capture не восстановлен")
            self.closed = True
        except Exception:
            self.ex.context.session_tainted = True
            raise


def photo_capture_cleanup_result(ex, error, details, *, blocked=False):
    """Release owned Capture before LiveJourney restores its CanvasScene."""
    from time import monotonic
    from PySide6.QtCore import QTimer
    from ..runtime_cleanup import runtime_cleanup_result

    scope = getattr(getattr(ex, "navigation", None), "capture_scope", None)
    if scope is None:
        return error, details, blocked
    result = runtime_cleanup_result(ex, error, details, blocked=blocked)
    if result is None:
        return None
    error, details, blocked = result
    outcome = getattr(ex, "_photo_capture_finish", None)
    if outcome is not None:
        error, details, blocked = outcome
    panel = getattr(ex, "panel", None)
    policy = getattr(panel, "automatic_compute", None)
    if policy is not None:
        policy.invalidate()
    jobs = getattr(getattr(panel, "context_ports", None), "jobs", None)
    if jobs is not None and jobs.is_running:
        ex.timer.stop()
        voice = getattr(ex, "demo_narration", None)
        if voice is not None:
            voice.stop()
        if outcome is None:
            ex._photo_capture_finish = error, details, blocked
            ex._photo_capture_deadline = monotonic()+8
            jobs.cancel("Release applied photo Capture before Canvas restoration")
        if monotonic() < ex._photo_capture_deadline:
            QTimer.singleShot(50, lambda: ex._finish(*ex._photo_capture_finish[:2],
                                                   blocked=ex._photo_capture_finish[2]))
            return None
        ex.context.session_tainted = True
        error = (error+"; CV worker did not stop before photo Capture release").lstrip("; ")
        blocked = False
        scope.close_framing()
        return error, details, blocked
    try:
        scope.close()
    except Exception as failure:
        ex.context.session_tainted = True
        error = (error+"; owned photo Capture cleanup failed: "+str(failure)).lstrip("; ")
        blocked = False
    return error, details, blocked
