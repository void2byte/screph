"""
Settings tab for the speech recognition graphical interface.
"""

from ui_common import notifications
from ui_common.palette import make_secondary

import logging
import importlib.util
from contextvars import copy_context
from settings_modules.history_ui_actions import user_settings_action
from typing import Any, Dict, Optional

from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QCheckBox,
    QHBoxLayout,
    QWidget,
    QVBoxLayout,
    QLabel,
    QComboBox,
    QDoubleSpinBox,
    QGroupBox,
    QLineEdit,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QSpinBox,
    QStackedWidget,
)
from PySide6.QtCore import Qt, QTimer, Signal, QSize
from voice_control.ui.settings_tab_models import (
    VoiceRecognizerSelectionViewModel,
    VoiceRecognizerSettingsTabService,
)
from voice_control.settings_access import get_voice_settings_backend
from voice_control.ui.provider_usage import ProviderUsageControl

# Configure logging through the global configuration
logger = logging.getLogger(__name__)


_SENSITIVE_CONFIG_KEYS = {
    "api_key",
    "provider_api_key",
    "voice_api_key_override",
    "iam_token",
    "token",
    "secret",
    "password",
}


def _is_vosk_available() -> bool:
    return importlib.util.find_spec("vosk") is not None


def _mask_sensitive_config(value: Any):
    if isinstance(value, dict):
        masked = {}
        for key, item in value.items():
            key_text = str(key or "")
            if key_text.lower() in _SENSITIVE_CONFIG_KEYS and item:
                masked[key] = "***"
            else:
                masked[key] = _mask_sensitive_config(item)
        return masked
    if isinstance(value, list):
        return [_mask_sensitive_config(item) for item in value]
    return value


class _ProviderSettingsStack(QStackedWidget):
    """Hidden provider pages must not impose their minimum on the active page."""

    def sizeHint(self):
        page = self.currentWidget()
        if page is None:
            return super().sizeHint()
        return page.sizeHint() + QSize(2 * self.frameWidth(), 2 * self.frameWidth())

    def minimumSizeHint(self):
        page = self.currentWidget()
        if page is None:
            return super().minimumSizeHint()
        return page.minimumSizeHint() + QSize(2 * self.frameWidth(), 2 * self.frameWidth())

class SettingsTabRecognizer(QWidget):
    """Settings tab for speech recognition."""

    settings_applied = Signal(object)
    runtime_dependencies_requested = Signal(str)
    _LIVE_APPLY_DELAY_MS = 450

    def __init__(self, settings_manager=None, parent=None):
        super().__init__(parent)
        self.settings_manager: Any = (
            settings_manager
            if settings_manager is not None
            else get_voice_settings_backend()
        )
        self._settings_service = VoiceRecognizerSettingsTabService(
            self.settings_manager
        )
        self._vosk_available = _is_vosk_available()
        self.recognizer: Optional[Any] = None
        self.settings_widgets: Dict[str, QWidget] = {}
        self._loading_settings = False
        self._live_signals_connected = False
        self._live_connected_widgets: set[str] = set()
        self._loaded_settings_widgets: set[str] = set()
        self._pending_recognizer_type = ""
        self._pending_settings_context = None
        self._usage_activated = False
        self._live_apply_timer = QTimer(self)
        self._live_apply_timer.setSingleShot(True)
        self._live_apply_timer.setInterval(self._LIVE_APPLY_DELAY_MS)
        self._live_apply_timer.timeout.connect(self._apply_live_settings)
        self.init_ui()
        self.load_settings()
        self._connect_live_settings_signals()

    def showEvent(self, event):
        super().showEvent(event)
        self._usage_activated = True
        self.provider_usage.refresh(self._provider_labels)
        self._notify_settings_widget_activated()

    def hideEvent(self, event):
        self._flush_pending_settings()
        super().hideEvent(event)

    def _flush_pending_settings(self):
        if self._live_apply_timer.isActive():
            self._live_apply_timer.stop()
            self._apply_live_settings()

    def retranslate_ui(self):
        self.settings_flow_hint_label.setText(
            self.tr(
                "Выберите распознаватель и обычный или потоковый режим. "
                "Страница облачного поставщика распознавания загружается только при выборе. "
                "Показатель справа открывает подробности использования."
            )
        )
        self.recognizer_type_group.setTitle(self.tr("Тип распознавателя"))
        labels = {
            "vosk": self.tr("Локальный (Vosk)"),
            "yandex": self.tr("Yandex SpeechKit"),
            "openai": self.tr("OpenAI Speech"),
            "chatgpt": self.tr("ChatGPT / Codex (экспериментально)"),
            "google": self.tr("Google Cloud Speech-to-Text"),
        }
        self._provider_labels = labels
        self.provider_usage.refresh(labels, read_account=self._usage_activated)
        # The monetization tab was removed

        self.apply_hint_label.setText(
            self.tr(
                "Изменения текущего распознавателя сохраняются и применяются автоматически."
            )
        )
        self._update_recognizer_description()

        # Retranslate child tabs
        for widget in self.settings_widgets.values():
            if hasattr(widget, "retranslate_ui"):
                widget.retranslate_ui()

    def init_ui(self):
        content_layout = QVBoxLayout(self)
        content_layout.setContentsMargins(12, 12, 12, 12)
        content_layout.setSpacing(10)

        self.settings_flow_hint_label = QLabel()
        self.settings_flow_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.settings_flow_hint_label.setWordWrap(True)
        make_secondary(self.settings_flow_hint_label)
        content_layout.addWidget(self.settings_flow_hint_label)

        self.recognizer_type_group = QGroupBox()
        recognizer_type_layout = QVBoxLayout(self.recognizer_type_group)
        recognizer_type_layout.setContentsMargins(8, 8, 8, 8)
        recognizer_type_layout.setSpacing(6)
        self.recognizer_type_combo = QComboBox()
        self.recognizer_type_combo.setObjectName("voiceRecognizerType")
        for recognizer_id in ("vosk", "yandex", "openai", "google", "chatgpt"):
            self.recognizer_type_combo.addItem("", recognizer_id)
        # The monetization tab was removed
        provider_row = QHBoxLayout()
        provider_row.setContentsMargins(0, 0, 0, 0)
        provider_row.addWidget(self.recognizer_type_combo, 1)
        self.provider_usage_button = QPushButton(self.recognizer_type_group)
        self.provider_usage_button.setObjectName("voiceProviderUsageButton")
        provider_row.addWidget(self.provider_usage_button)
        recognizer_type_layout.addLayout(provider_row)
        self.provider_usage = ProviderUsageControl(
            self.recognizer_type_combo,
            self.provider_usage_button,
            self.settings_manager,
        )
        self.recognizer_description_label = QLabel()
        self.recognizer_description_label.setTextFormat(Qt.TextFormat.PlainText)
        self.recognizer_description_label.setWordWrap(True)
        make_secondary(self.recognizer_description_label)
        recognizer_type_layout.addWidget(self.recognizer_description_label)
        content_layout.addWidget(self.recognizer_type_group)

        self.stacked_widget = _ProviderSettingsStack()
        self.stacked_widget.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        self.stacked_widget.currentChanged.connect(self.stacked_widget.updateGeometry)
        content_layout.addWidget(self.stacked_widget, 1)
        self.settings_pages: Dict[str, QWidget] = {}

        # The selected page is created in load_settings(). Other providers,
        # including Vosk, stay absent until the user selects them.

        # The monetization tab was removed - purchases are made through the web interface

        self.recognizer_type_combo.currentIndexChanged.connect(
            self.on_recognizer_type_changed
        )

        self.apply_hint_label = QLabel()
        self.apply_hint_label.setTextFormat(Qt.TextFormat.PlainText)
        self.apply_hint_label.setWordWrap(True)
        make_secondary(self.apply_hint_label)
        content_layout.addWidget(self.apply_hint_label)

        self.retranslate_ui()

    def _update_recognizer_description(self) -> None:
        current_id = str(self.recognizer_type_combo.currentData() or "").strip()
        descriptions = {
            "chatgpt": self.tr("Потоковая диктовка через аккаунт ChatGPT. Отдельный API-ключ не требуется."),
            "vosk": self.tr(
                "Локальное офлайн-распознавание. Нужна скачанная модель Vosk."
            ),
            "yandex": self.tr(
                "Yandex SpeechKit v3: обычное и потоковое распознавание."
            ),
            "openai": self.tr(
                "OpenAI file transcription и Realtime transcription."
            ),
            "google": self.tr(
                "Google Cloud Speech-to-Text: обычное и потоковое распознавание."
            ),
        }
        self.recognizer_description_label.setText(
            descriptions.get(
                current_id,
                self.tr("Настройки выбранного распознавателя будут показаны ниже."),
            )
        )

    def on_recognizer_type_changed(self, *_args):
        self._flush_pending_settings()
        # If recognizer_id_text is not passed (for example, on the first call from init_ui before connect)
        # or if currentData() returns None (although it should not for a QComboBox with items),
        # take the current value from the combo box.
        current_id = self.recognizer_type_combo.currentData()
        self._update_recognizer_description()
        self.provider_usage.refresh_selected()
        if not current_id:
            logger.warning(
                "recognizer_type_combo.currentData() returned None or an empty string."
            )
            # A default value can be set if necessary
            # current_id = "yandex" # For example
            # self.recognizer_type_combo.setCurrentIndex(self.recognizer_type_combo.findData(current_id))
            return  # or just return if there is no data to process

        logger.debug(f"Changing the recognizer type to: {current_id}")
        self._ensure_settings_page(str(current_id))
        if current_id in self.settings_pages:
            self.stacked_widget.setCurrentWidget(self.settings_pages[current_id])
            if self.isVisible():
                self._notify_settings_widget_activated(current_id)
            if self._live_signals_connected and not self._loading_settings:
                # A provider choice is a draft until its own settings pass
                # validation and the backend accepts the complete save.
                self._schedule_live_apply(str(current_id))
        else:
            logger.warning(f"Settings widget for '{current_id}' not found.")
            # You can hide the QStackedWidget or show an empty page
            # self.stacked_widget.setCurrentIndex(-1) # or some default index

    def _notify_settings_widget_activated(
        self, recognizer_type: Optional[str] = None
    ) -> None:
        current_id = str(
            recognizer_type or self.recognizer_type_combo.currentData() or ""
        ).strip()
        if not current_id:
            return
        widget = self.settings_widgets.get(current_id)
        refresh_hook = getattr(widget, "refresh_on_open", None)
        if callable(refresh_hook):
            try:
                refresh_hook()
            except Exception as exc:
                logger.debug(
                    "Failed to refresh data when opening the settings page '%s'",
                    current_id,
                    exc_info=exc,
                )

    def _connect_live_settings_signals(self) -> None:
        for recognizer_type, widget in self.settings_widgets.items():
            self._connect_widget_live_settings_signals(
                recognizer_type,
                widget,
            )
        self._live_signals_connected = True

    def _connect_widget_live_settings_signals(
        self,
        recognizer_type: str,
        widget: QWidget,
    ) -> None:
        if recognizer_type in self._live_connected_widgets:
            return
        schedule_live_apply = getattr(self, "_schedule_live_apply", None)
        if not callable(schedule_live_apply):

            def schedule_live_apply(rid, tab=self):
                return SettingsTabRecognizer._schedule_live_apply(tab, rid)

        def callback(
            *_args,
            rid=recognizer_type,
            schedule=schedule_live_apply,
        ):
            return schedule(rid)

        for line_edit in widget.findChildren(QLineEdit):
            if line_edit.isReadOnly() or isinstance(line_edit.parent(), (QAbstractSpinBox, QComboBox)):
                continue
            line_edit.textChanged.connect(callback)
        for combo in widget.findChildren(QComboBox):
            combo.currentIndexChanged.connect(callback)
            if combo.isEditable():
                combo.editTextChanged.connect(callback)
        for checkbox in widget.findChildren(QCheckBox):
            checkbox.toggled.connect(callback)
        for radio in widget.findChildren(QRadioButton):
            radio.toggled.connect(callback)
        for spin in widget.findChildren(QSpinBox):
            spin.valueChanged.connect(callback)
        for spin in widget.findChildren(QDoubleSpinBox):
            spin.valueChanged.connect(callback)
        self._live_connected_widgets.add(recognizer_type)

    @user_settings_action
    def _schedule_live_apply(self, recognizer_type: str = "") -> None:
        if self._loading_settings:
            return
        current_type = str(self.recognizer_type_combo.currentData() or "").strip()
        if recognizer_type and recognizer_type != current_type:
            return
        self.apply_hint_label.setText(self.tr("Применение изменений…"))
        self._pending_recognizer_type = current_type
        self._pending_settings_context = copy_context()
        self._live_apply_timer.start()

    def _apply_live_settings(self) -> None:
        pending = self._pending_recognizer_type
        context = getattr(self, "_pending_settings_context", None)
        self._pending_recognizer_type = ""
        self._pending_settings_context = None
        self._live_apply_in_progress = True
        try:
            if pending and pending != self.recognizer_type_combo.currentData():
                if context is None:
                    self.apply_settings(recognizer_type=pending)
                else:
                    context.run(self.apply_settings, recognizer_type=pending)
            else:
                if context is None:
                    self.apply_settings()
                else:
                    context.run(self.apply_settings)
        finally:
            self._live_apply_in_progress = False

    @user_settings_action
    def apply_settings(self, *, recognizer_type=None) -> bool:
        self._live_apply_timer.stop()
        self._pending_recognizer_type = ""
        self._pending_settings_context = None
        recognizer_type = recognizer_type or self.recognizer_type_combo.currentData()
        current_settings_widget = self.settings_widgets.get(recognizer_type)

        if not current_settings_widget:
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr("Не найден виджет настроек для {}").format(recognizer_type),
            )
            return False

        if not hasattr(current_settings_widget, "is_valid") or not hasattr(
            current_settings_widget, "get_settings"
        ):
            notifications.warning(
                self,
                self.tr("Ошибка"),
                self.tr(
                    "Виджет настроек для {} не реализует необходимые методы."
                ).format(recognizer_type),
            )
            return False

        if not current_settings_widget.is_valid(
            show_message=not getattr(self, "_live_apply_in_progress", False)
        ):
            # The error message should be shown inside is_valid()
            self.apply_hint_label.setText(
                self.tr("Изменения не применены: проверьте поля. Активный распознаватель не изменён.")
            )
            return False

        config = current_settings_widget.get_settings()
        logger.info(
            "Applying settings for %s with configuration: %s",
            recognizer_type,
            _mask_sensitive_config(config),
        )

        try:
            self.save_settings(recognizer_type=recognizer_type)
        except Exception as error:
            logger.error(
                "Error saving recognizer settings: %s",
                error,
                exc_info=True,
            )
            self.apply_hint_label.setText(
                self.tr("Изменения не сохранены: {}").format(error)
            )
            return False

        # Settings are not a provider owner. The host runtime captures this
        # persisted snapshot and constructs the provider for the next session.
        self.recognizer = None
        self.settings_applied.emit(None)
        self.apply_hint_label.setText(
            self.tr("Настройки сохранены для следующего сеанса распознавания.")
        )
        logger.info("Settings saved without creating a provider instance.")
        return True

    def save_settings(self, *, recognizer_type=None):
        """Saving settings using SettingsManager."""
        current_recognizer_type = recognizer_type or self.recognizer_type_combo.currentData()
        active_widget = self.settings_widgets.get(current_recognizer_type)
        self._settings_service.save_active_widget_settings(
            current_recognizer_type,
            active_widget,
        )

        logger.info(
            f"General settings saved. Current recognizer type: '{current_recognizer_type}'."
        )

    def load_settings(self):
        """Loading settings using SettingsManager."""
        self._loading_settings = True
        try:
            view_model = VoiceRecognizerSelectionViewModel.load(
                self.settings_manager,
                available_types=tuple(
                    self.recognizer_type_combo.itemData(index)
                    for index in range(self.recognizer_type_combo.count())
                ),
            )
            if view_model.notice_message:
                notice_title = str(
                    view_model.notice_title or self.tr("Настройки распознавания")
                )
                notice_message = str(view_model.notice_message or "")
                notifications.information(self, notice_title, notice_message)
                self._settings_service.persist_selection(view_model.recognizer_type)

            index = self.recognizer_type_combo.findData(view_model.recognizer_type)
            if index != -1:
                self.recognizer_type_combo.setCurrentIndex(index)
            elif self.recognizer_type_combo.count() <= 0:
                logger.warning(
                    "No recognizer types are available. Settings cannot be loaded."
                )
                return

            self._ensure_settings_page(view_model.recognizer_type)
            for r_type, widget in tuple(self.settings_widgets.items()):
                if r_type in self._loaded_settings_widgets:
                    continue
                try:
                    self._settings_service.load_widget_settings(r_type, widget)
                    self._loaded_settings_widgets.add(r_type)
                except Exception as e:
                    logger.error(
                        f"Error loading specific settings for '{r_type}': {e}",
                        exc_info=True,
                    )
        finally:
            self._loading_settings = False

        logger.info(
            f"Settings loaded. Active recognizer type: '{self.recognizer_type_combo.currentData()}'."
        )

    def get_recognizer(self) -> Optional[Any]:
        """
        Getting the current speech recognizer instance.
        The instance is created or updated when apply_settings is called.

        Returns:
            Speech recognizer (an instance of BaseRecognizer or its subclass)
            or None if it was not initialized successfully.
        """
        return self.recognizer

    def _ensure_settings_page(self, recognizer_type: str) -> QWidget | None:
        existing = self.settings_widgets.get(recognizer_type)
        if existing is not None:
            return existing

        # Keep these imports lazy, but explicit: Nuitka cannot discover modules
        # whose names are passed to __import__ as strings.
        if recognizer_type == "vosk":
            from voice_control.ui.settings_tabs.vosk_settings_tab import (
                VoskSettingsTab,
            )

            widget_type = VoskSettingsTab
        elif recognizer_type == "yandex":
            from voice_control.ui.settings_tabs.yandex_settings_tab import (
                YandexSettingsTab,
            )

            widget_type = YandexSettingsTab
        elif recognizer_type == "google":
            from voice_control.ui.settings_tabs.google_settings_tab import (
                GoogleSettingsTab,
            )

            widget_type = GoogleSettingsTab
        elif recognizer_type == "openai":
            from voice_control.ui.settings_tabs.openai_settings_tab import (
                OpenAISettingsTab,
            )

            widget_type = OpenAISettingsTab
        elif recognizer_type == "chatgpt":
            from voice_control.ui.settings_tabs.chatgpt_settings_tab import ChatGPTVoiceSettingsTab

            widget_type = ChatGPTVoiceSettingsTab
        else:
            return None

        widget = (
            widget_type(settings_manager=self.settings_manager, parent=self)
            if recognizer_type == "vosk"
            else widget_type(parent=self)
        )
        if recognizer_type == "vosk":
            self.vosk_settings_tab = widget
            widget.runtime_dependencies_requested.connect(
                self.runtime_dependencies_requested.emit
            )
        self.stacked_widget.addWidget(widget)
        self.settings_widgets[recognizer_type] = widget
        self.settings_pages[recognizer_type] = widget
        if recognizer_type == "chatgpt":
            widget.connection_changed.connect(
                lambda: self.provider_usage.refresh(self._provider_labels)
            )
        try:
            self._settings_service.load_widget_settings(
                recognizer_type,
                widget,
            )
            self._loaded_settings_widgets.add(recognizer_type)
        except Exception:
            logger.exception(
                "Failed to load settings page for '%s'",
                recognizer_type,
            )
        if self._live_signals_connected:
            self._connect_widget_live_settings_signals(
                recognizer_type,
                widget,
            )
        return widget
