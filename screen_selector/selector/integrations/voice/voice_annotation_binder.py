class VoiceAnnotationBinder:
    def __init__(self, main_window):
        self.mw = main_window

    def connect(self):
        handler = getattr(self.mw, "voice_annotation_handler", None)
        if not handler:
            return
        if hasattr(handler, "error_occurred"):
            handler.error_occurred.connect(self.mw._on_voice_annotation_error)
        if hasattr(handler, "recognition_error"):
            handler.recognition_error.connect(self.mw._on_voice_recognition_error)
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
            pass
        try:
            if hasattr(handler, "recognition_error"):
                handler.recognition_error.disconnect(
                    self.mw._on_voice_recognition_error
                )
        except Exception:
            pass
        try:
            if hasattr(handler, "annotation_updated"):
                handler.annotation_updated.disconnect(
                    self.mw._on_annotation_updated_log
                )
        except Exception:
            pass
