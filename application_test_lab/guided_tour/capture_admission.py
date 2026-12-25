"""Admit a tour only before it can claim an empty, idle Capture owner."""
from PySide6.QtCore import QCoreApplication

from ..journeys.base import PrerequisiteUnavailable


def require_empty_capture(widget):
    capture = widget.controller
    frames = capture.model.frame_manager
    source = capture.source_controller
    settings = capture.model.capture_settings.source_settings
    if (widget.get_frame_count() or frames.get_timeline_media_source_specs()
            or capture.is_recording() or capture.is_paused()
            or capture.playback_controller.is_playing or source.is_stream_active
            or widget.has_pending_media_import() or source.is_media_update_pending
            or source.has_active_media_import() or settings.auto_start_stream
            or settings.source_type not in {'screen', 'media_files'}):
        raise PrerequisiteUnavailable(QCoreApplication.translate('ApplicationTestLabCatalog',
            'Демонстрация требует пустой Capture без записи, воспроизведения, потока и импорта'))
