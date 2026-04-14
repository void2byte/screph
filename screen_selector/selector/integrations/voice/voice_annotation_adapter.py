"""Адаптер для интеграции новой версии voice_control с голосовой аннотацией."""

import logging
from collections import deque
from PySide6.QtCore import QObject, Signal, QPoint
from voice_control.utils.widget_positioning import WidgetPositioningHelper

# Импорт новой версии voice_control
from voice_control.voice_annotation_widget import (
    VoiceAnnotationWidget as FullVoiceAnnotationWidget,
)

# Экспортируем под именем, ожидаемым старым кодом
VoiceAnnotationWidget = FullVoiceAnnotationWidget

logger = logging.getLogger(__name__)


# Упрощённый виджет удалён. Используется полный `VoiceAnnotationWidget` из voice_control.


class VoiceAnnotationHandler(QObject):
    annotation_updated = Signal(str, str)
    recording_stopped = Signal()
    recognition_finished = Signal(str)
    recognition_started = Signal()
    recognition_error = Signal(str)

    def __init__(
        self,
        main_window_ref,
        settings_manager,
        translation_manager=None,
        q_object_parent=None,
    ):
        super().__init__(q_object_parent)
        self.main_window_ref = main_window_ref
        self.settings_manager = settings_manager
        self.widget = None
        self.target_element = None
        self._pending_id = None

    def _emit_error(self, code: str, detail: str, exc: Exception | None = None):
        """Локализованная отправка ошибок наружу и в лог."""
        if exc:
            logger.exception(f"{code}: {detail}")
        else:
            logger.error(f"{code}: {detail}")
        try:
            self.error_occurred.emit(code, detail)
        except Exception:
            # Если не удалось отправить сигнал ошибок, хотя бы залогируем
            logger.exception(f"{code}: Не удалось отправить сигнал ошибки: {detail}")

    def retranslate_ui(self):
        """Обновляет тексты внутри виджета, если поддерживается."""
        try:
            if self.widget and hasattr(self.widget, "retranslate_ui"):
                self.widget.retranslate_ui()
        except Exception as e:
            # Переводы не критичны для работы обработчика, но логируем для диагностики
            self._emit_error(
                "VA-010", "Ошибка обновления переводов виджета голосовой аннотации", e
            )

    def set_annotation_update_callback(self, callback):
        """Устанавливает функцию обратного вызова для обновления аннотации."""
        self.annotation_update_callback = callback

    def start_annotation(self, target_element, pos: QPoint):
        if not target_element:
            return
        self.target_element = target_element
        if self.widget is None:
            self.widget = FullVoiceAnnotationWidget(parent=self.main_window_ref)
            self.widget.annotation_ready.connect(self._on_ready)
            try:
                self.widget.recognition_finished.connect(self.recognition_finished.emit)
            except Exception:
                pass
            try:
                if hasattr(self.widget, "model") and hasattr(
                    self.widget.model, "is_recognizing_changed"
                ):
                    self.widget.model.is_recognizing_changed.connect(
                        self._on_recognizing_changed
                    )
            except Exception:
                pass
            try:
                if hasattr(self.widget, "audio_capture") and hasattr(
                    self.widget.audio_capture, "recording_stopped"
                ):
                    self.widget.audio_capture.recording_stopped.connect(
                        self.recording_stopped.emit
                    )
            except Exception:
                pass

        try:
            if hasattr(self.target_element, "id") and self.target_element.id:
                self._pending_id = self.target_element.id
        except Exception:
            self._pending_id = None

        initial_text = ""
        try:
            initial_text = (
                getattr(target_element, "description_human", None)
                or getattr(target_element, "main_annotation", None)
                or ""
            )
        except Exception:
            initial_text = ""

        try:
            self.widget._set_annotation_text(initial_text)
            parent = (
                self.main_window_ref
                if hasattr(self, "main_window_ref")
                else self.widget.parentWidget()
            )
            local_pos = WidgetPositioningHelper.compute_safe_local_pos(
                pos, self.widget, parent
            )
            self.widget.move(local_pos)
            self.widget.start_recording_and_show()
        except Exception:
            try:
                self.widget.show()
            except Exception:
                pass

    def _on_recognizing_changed(self, status: bool):
        if status:
            try:
                self.recognition_started.emit()
            except Exception:
                pass

    def _on_annotation_ready(self, text: str):
        pass

    def _on_ready(self, text: str):
        try:
            eid = (
                self._pending_id
                if self._pending_id
                else (self.target_element.id if self.target_element else None)
            )
        except Exception:
            eid = self.target_element.id if self.target_element else None
        self._pending_id = None
        if eid:
            try:
                self.annotation_updated.emit(eid, text)
            except Exception:
                pass
        self.target_element = None

    def _on_annotation_ready(self, text: str):
        pass

    def stop_annotation(self):
        if not self.widget:
            return
        try:
            if getattr(self.widget.model, "is_recording", False):
                self.widget.stop_recording()
        except Exception:
            pass
        try:
            self.widget.hide()
        except Exception:
            pass
        self._pending_id = None
        self.target_element = None

    def is_widget_visible(self) -> bool:
        """Проверяет, видим ли виджет голосовой аннотации."""
        return self.widget is not None and self.widget.isVisible()

    # Логика расчёта безопасной позиции вынесена в WidgetPositioningHelper

    def get_target_element_id(self) -> str | None:
        """Возвращает ID текущего целевого элемента или None."""
        return self.target_element.id if self.target_element else None

    def finalize_annotation(self) -> bool:
        if not self.widget or not self.widget.isVisible():
            return False
        try:
            if hasattr(self.widget, "_emit_and_hide"):
                self.widget._emit_and_hide()
                return True
            self.widget.hide()
            return True
        except Exception:
            return False

    def force_finalize_annotation(self) -> bool:
        return self.finalize_annotation()

    def set_current_text_in_widget(self, text: str):
        if self.widget:
            try:
                if (
                    text.strip() == "..."
                    and getattr(self.widget.model, "current_text", "").strip()
                ):
                    return
                self.widget._set_annotation_text(text)
            except Exception:
                pass

    def hide_widget(self):
        if self.widget:
            try:
                if getattr(self.widget.model, "is_recording", False):
                    self.widget.stop_recording()
            except Exception:
                pass
            try:
                self.widget.hide()
            except Exception:
                pass
            self._pending_id = None

    def stop_recording(self):
        if self.widget:
            try:
                if getattr(self.widget.model, "is_recording", False):
                    self.widget.stop_recording()
            except Exception:
                pass

    def cleanup_resources(self):
        if self.widget:
            try:
                if getattr(self.widget, "model", None) and getattr(
                    self.widget.model, "is_recording", False
                ):
                    self.widget.stop_recording()
            except Exception:
                pass
            try:
                self.widget.hide()
            except Exception:
                pass
            try:
                self.widget.deleteLater()
            except Exception:
                pass
            self.widget = None
        self.target_element = None
