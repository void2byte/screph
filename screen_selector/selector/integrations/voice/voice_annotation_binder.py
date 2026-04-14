class VoiceAnnotationBinder:
    def __init__(self, main_window):
        self.mw = main_window

    def connect(self):
        handler = getattr(self.mw, "voice_annotation_handler", None)
        if not handler:
            return
        if hasattr(handler, "error_occurred"):
            handler.error_occurred.connect(self.mw._on_voice_annotation_error)
        if hasattr(handler, "recording_stopped"):
            handler.recording_stopped.connect(self.mw._on_recording_stopped_log)
        if hasattr(handler, "recognition_started"):
            handler.recognition_started.connect(self.mw._on_recognition_started_log)
        if hasattr(handler, "recognition_finished"):
            handler.recognition_finished.connect(self.mw._on_recognition_finished_log)
        if hasattr(handler, "annotation_updated"):
            handler.annotation_updated.connect(self.mw._on_annotation_updated_log)

    def disconnect(self):
        handler = getattr(self.mw, "voice_annotation_handler", None)
        if not handler:
            return
        try:
            if hasattr(handler, "error_occurred"):
                handler.error_occurred.disconnect(self.mw._on_voice_annotation_error)
        except Exception:
            logger.error("Ошибка отключения сигнала error_occurred", exc_info=True)
            pass
        try:
            if hasattr(handler, "recording_stopped"):
                handler.recording_stopped.disconnect(self.mw._on_recording_stopped_log)
        except Exception:
            logger.error("Ошибка отключения сигнала recording_stopped", exc_info=True)
            pass
        try:
            if hasattr(handler, "recognition_started"):
                handler.recognition_started.disconnect(
                    self.mw._on_recognition_started_log
                )
        except Exception:
            logger.error("Ошибка отключения сигнала recognition_started", exc_info=True)
            pass
        try:
            if hasattr(handler, "recognition_finished"):
                handler.recognition_finished.disconnect(
                    self.mw._on_recognition_finished_log
                )
        except Exception:
            pass
        try:
            if hasattr(handler, "annotation_updated"):
                handler.annotation_updated.disconnect(
                    self.mw._on_annotation_updated_log
                )
        except Exception:
            logger.error("Ошибка отключения сигнала annotation_updated", exc_info=True)
            pass
