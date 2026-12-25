import logging
from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QFocusEvent
from PySide6.QtWidgets import QWidget


class FocusHandler:
    """Encapsulates focus loss handling for VoiceAnnotationWidget.

    Responsibilities:
    - Loading the behaviour settings (auto_hide_on_focus_loss, focus_loss_scope)
    - Checking the context (settings/screen selector)
    - Safe handling of focusOutEvent, calling the required actions on the widget
    """

    def __init__(self, widget: QWidget, settings_reader):
        self.widget = widget
        self.settings_reader = settings_reader
        self.logger = getattr(widget, "logger", logging.getLogger(__name__))
        self.auto_hide_on_focus_loss: bool = True
        self.focus_loss_scope: str = (
            "screen_selector_only"  # screen_selector_only | any
        )

    def _read_setting(self, key: str, default):
        getter = getattr(self.settings_reader, "get_setting", None)
        if callable(getter):
            return getter(key, default)
        getter = getattr(self.settings_reader, "get", None)
        if callable(getter):
            return getter(key, default)
        raise RuntimeError(
            f"Voice focus settings reader does not support get_setting/get: {type(self.settings_reader).__name__}"
        )

    # --- Behaviour settings ---
    def load_settings(self) -> None:
        try:
            value = self._read_setting("ui_behavior.auto_hide_on_focus_loss", True)
            self.auto_hide_on_focus_loss = bool(value)
            self.logger.debug(
                QCoreApplication.translate('FocusHandler', "Настройка auto_hide_on_focus_loss={}.").format(
                    self.auto_hide_on_focus_loss
                )
            )
            scope_value = self._read_setting(
                "ui_behavior.focus_loss_scope", "screen_selector_only"
            )
            self.focus_loss_scope = str(scope_value)
            self.logger.debug(
                QCoreApplication.translate('FocusHandler', "Настройка focus_loss_scope='{}'.").format(
                    self.focus_loss_scope
                )
            )
        except Exception as e:
            self.logger.warning(
                QCoreApplication.translate('FocusHandler',
                    "Не удалось загрузить настройки потери фокуса: {}"
                ).format(e)
            )
            self.auto_hide_on_focus_loss = True
            self.focus_loss_scope = "screen_selector_only"

    # --- Event handling ---
    def handle_focus_out(self, event: QFocusEvent) -> None:
        # Update the settings (in case the configuration file was hot-changed)
        try:
            self.load_settings()
        except Exception:
            pass

        # If disabled, do nothing
        if not self.auto_hide_on_focus_loss:
            self.logger.debug(
                QCoreApplication.translate('FocusHandler',
                    "Потеря фокуса: auto_hide_on_focus_loss выключен — ничего не делаем."
                )
            )
            QWidget.focusOutEvent(self.widget, event)
            return

        # Handle focus loss only in an allowed context (by default, the screen selector window)
        try:
            if (
                self.focus_loss_scope == "screen_selector_only"
                and not self._is_in_screen_selector_context()
            ):
                self.logger.debug(
                    QCoreApplication.translate('FocusHandler',
                        "Потеря фокуса: вне контекста скрин‑селектора — ничего не делаем."
                    )
                )
                QWidget.focusOutEvent(self.widget, event)
                return
        except Exception:
            pass

        # If in the settings context, ignore focus loss
        if self._is_in_settings_context():
            self.logger.debug(
                QCoreApplication.translate('FocusHandler',
                    "Потеря фокуса в контексте настроек — не скрываем виджет."
                )
            )
            QWidget.focusOutEvent(self.widget, event)
            return

        self.logger.debug(
            QCoreApplication.translate('FocusHandler', "VoiceAnnotationWidget потерял фокус (reason: {}).").format(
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

                            # Give the stream time to send the final results, then finalize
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
                            QCoreApplication.translate('FocusHandler',
                                "Потеря фокуса: останавливаем стриминговую сессию."
                            )
                        )
                        try:
                            self.widget.streaming_controller.stop_streaming()
                        except Exception:
                            pass

                        # Finalize after a short delay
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

        # Otherwise: if recording or recognition is in progress, finalize, else reset and hide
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
                                finalize = getattr(
                                    self.widget,
                                    "finish_annotation",
                                    None,
                                )
                                if callable(finalize):
                                    finalize()
                        except Exception:
                            pass

                    QTimer.singleShot(120, _delayed_finalize)
                else:
                    self.logger.debug(
                        QCoreApplication.translate('FocusHandler',
                            "Потеря фокуса во время активности — подтверждаем аннотацию."
                        )
                    )
                    finalize = getattr(
                        self.widget,
                        "finish_annotation",
                        None,
                    )
                    if callable(finalize):
                        finalize()
            else:
                self.logger.debug(
                    QCoreApplication.translate('FocusHandler', "Активность отсутствует — ничего не делаем.")
                )
        finally:
            QWidget.focusOutEvent(self.widget, event)

    # --- Context checks ---
    def _is_in_settings_context(self) -> bool:
        parent = self.widget.parentWidget()
        while parent:
            try:
                parent_class_name = parent.__class__.__name__
                if parent_class_name in ("SettingsTab", "QTabWidget", "QDialog"):
                    self.logger.debug(
                        QCoreApplication.translate('FocusHandler',
                            "VoiceAnnotationWidget находится в контексте настроек: {}"
                        ).format(parent_class_name)
                    )
                    return True
                if (
                    hasattr(parent, "objectName")
                    and "settings" in parent.objectName().lower()
                ):
                    self.logger.debug(
                        QCoreApplication.translate('FocusHandler',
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
