import logging
from PySide6.QtWidgets import QWidget
from PySide6.QtGui import QFocusEvent
from PySide6.QtCore import Qt, QTimer


class FocusHandler:
    """Инкапсулирует обработку потери фокуса для VoiceAnnotationWidget.

    Ответственности:
    - Загрузка настроек поведения (auto_hide_on_focus_loss, focus_loss_scope)
    - Проверка контекста (настройки/скрин‑селектор)
    - Безопасная обработка focusOutEvent с вызовом нужных действий у виджета
    """

    def __init__(self, widget: QWidget, config_helper):
        self.widget = widget
        self.config_helper = config_helper
        self.logger = getattr(widget, "logger", logging.getLogger(__name__))
        self.auto_hide_on_focus_loss: bool = True
        self.focus_loss_scope: str = (
            "screen_selector_only"  # screen_selector_only | any
        )

    # --- Настройки поведения ---
    def load_settings(self) -> None:
        try:
            value = self.config_helper.get("ui_behavior.auto_hide_on_focus_loss", True)
            self.auto_hide_on_focus_loss = bool(value)
            self.logger.debug(
                self.widget.tr("Настройка auto_hide_on_focus_loss={}.").format(
                    self.auto_hide_on_focus_loss
                )
            )
            scope_value = self.config_helper.get(
                "ui_behavior.focus_loss_scope", "screen_selector_only"
            )
            self.focus_loss_scope = str(scope_value)
            self.logger.debug(
                self.widget.tr("Настройка focus_loss_scope='{}'.").format(
                    self.focus_loss_scope
                )
            )
        except Exception as e:
            self.logger.warning(
                self.widget.tr(
                    "Не удалось загрузить настройки потери фокуса: {}"
                ).format(e)
            )
            self.auto_hide_on_focus_loss = True
            self.focus_loss_scope = "screen_selector_only"

    # --- Обработка события ---
    def handle_focus_out(self, event: QFocusEvent) -> None:
        # Обновим настройки (на случай горячего изменения файла конфигурации)
        try:
            self.load_settings()
        except Exception:
            pass

        # Если выключено — ничего не делаем
        if not self.auto_hide_on_focus_loss:
            self.logger.debug(
                self.widget.tr(
                    "Потеря фокуса: auto_hide_on_focus_loss выключен — ничего не делаем."
                )
            )
            QWidget.focusOutEvent(self.widget, event)
            return

        # Обрабатываем потерю фокуса только в допустимом контексте (по умолчанию — окно скрин‑селектора)
        try:
            if (
                self.focus_loss_scope == "screen_selector_only"
                and not self._is_in_screen_selector_context()
            ):
                self.logger.debug(
                    self.widget.tr(
                        "Потеря фокуса: вне контекста скрин‑селектора — ничего не делаем."
                    )
                )
                QWidget.focusOutEvent(self.widget, event)
                return
        except Exception:
            pass

        # Если в контексте настроек — игнорируем потерю фокуса
        if self._is_in_settings_context():
            self.logger.debug(
                self.widget.tr(
                    "Потеря фокуса в контексте настроек — не скрываем виджет."
                )
            )
            QWidget.focusOutEvent(self.widget, event)
            return

        self.logger.debug(
            self.widget.tr("VoiceAnnotationWidget потерял фокус (reason: {}).").format(
                event.reason()
            )
        )

        try:
            if (
                hasattr(self.widget, "_is_streaming_mode_selected")
                and self.widget._is_streaming_mode_selected()
            ):
                if (
                    hasattr(self.widget, "streaming_controller")
                    and hasattr(self.widget.streaming_controller, "is_streaming_active")
                    and self.widget.streaming_controller.is_streaming_active()
                ):
                    if event.reason() == Qt.FocusReason.MouseFocusReason:

                        def _delayed_stop():
                            try:
                                if (
                                    self.widget.streaming_controller.is_streaming_active()
                                ):
                                    self.widget.streaming_controller.stop_streaming()
                            except Exception:
                                pass

                            # Дадим стриму время прислать финальные результаты, затем финализируем
                            def _delayed_finalize():
                                try:
                                    txt = getattr(self.widget.model, "current_text", "")
                                    if isinstance(txt, str) and txt.strip():
                                        if hasattr(self.widget, "_emit_and_hide"):
                                            self.widget._emit_and_hide()
                                except Exception:
                                    pass

                            QTimer.singleShot(180, _delayed_finalize)

                        QTimer.singleShot(150, _delayed_stop)
                        QWidget.focusOutEvent(self.widget, event)
                        return
                    else:
                        self.logger.debug(
                            self.widget.tr(
                                "Потеря фокуса: останавливаем стриминговую сессию."
                            )
                        )
                        try:
                            self.widget.streaming_controller.stop_streaming()
                        except Exception:
                            pass

                        # Финализируем после небольшой задержки
                        def _finalize_after_stop():
                            try:
                                txt = getattr(self.widget.model, "current_text", "")
                                if isinstance(txt, str) and txt.strip():
                                    if hasattr(self.widget, "_emit_and_hide"):
                                        self.widget._emit_and_hide()
                            except Exception:
                                pass

                        QTimer.singleShot(150, _finalize_after_stop)
                        QWidget.focusOutEvent(self.widget, event)
                        return
        except Exception:
            pass

        # Иначе: если идёт запись или распознавание — финализируем, иначе сбрасываем и скрываем
        try:
            is_cap_recording = bool(
                getattr(self.widget, "audio_capture", None)
                and getattr(self.widget.audio_capture, "is_recording", False)
            )
        except Exception:
            is_cap_recording = False

        try:
            if (
                getattr(self.widget.model, "is_recording", False)
                or getattr(self.widget.model, "is_recognizing", False)
                or is_cap_recording
            ):
                if event.reason() == Qt.FocusReason.MouseFocusReason:

                    def _delayed_finalize():
                        try:
                            try:
                                rec_cap = bool(
                                    getattr(self.widget, "audio_capture", None)
                                    and getattr(
                                        self.widget.audio_capture, "is_recording", False
                                    )
                                )
                            except Exception:
                                rec_cap = False
                            if (
                                getattr(self.widget.model, "is_recording", False)
                                or getattr(self.widget.model, "is_recognizing", False)
                                or rec_cap
                            ):
                                if hasattr(self.widget, "_finalize_annotation"):
                                    self.widget._finalize_annotation()
                        except Exception:
                            pass

                    QTimer.singleShot(120, _delayed_finalize)
                else:
                    self.logger.debug(
                        self.widget.tr(
                            "Потеря фокуса во время активности — вызываем _finalize_annotation."
                        )
                    )
                    if hasattr(self.widget, "_finalize_annotation"):
                        self.widget._finalize_annotation()
            else:
                self.logger.debug(
                    self.widget.tr("Активность отсутствует — ничего не делаем.")
                )
        finally:
            QWidget.focusOutEvent(self.widget, event)

    # --- Контекстные проверки ---
    def _is_in_settings_context(self) -> bool:
        parent = self.widget.parentWidget()
        while parent:
            try:
                parent_class_name = parent.__class__.__name__
                if parent_class_name in ("SettingsTab", "QTabWidget", "QDialog"):
                    self.logger.debug(
                        self.widget.tr(
                            "VoiceAnnotationWidget находится в контексте настроек: {}"
                        ).format(parent_class_name)
                    )
                    return True
                if (
                    hasattr(parent, "objectName")
                    and "settings" in parent.objectName().lower()
                ):
                    self.logger.debug(
                        self.widget.tr(
                            "VoiceAnnotationWidget находится в контексте настроек по имени объекта: {}"
                        ).format(parent.objectName())
                    )
                    return True
            except Exception:
                pass
            parent = parent.parentWidget()
        return False

    def _is_in_screen_selector_context(self) -> bool:
        parent = self.widget.parentWidget()
        while parent:
            try:
                module_name = getattr(parent.__class__, "__module__", "")
                class_name = parent.__class__.__name__
                obj_name = parent.objectName() if hasattr(parent, "objectName") else ""
                if (
                    "screen_selector" in module_name
                    or "screen_selector" in class_name.lower()
                    or (
                        isinstance(obj_name, str)
                        and "screen_selector" in obj_name.lower()
                    )
                ):
                    return True
            except Exception:
                pass
            parent = parent.parentWidget()
        return False
