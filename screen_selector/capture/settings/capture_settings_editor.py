"""Shared editor for capture settings used by all capture settings entry points."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QT_TRANSLATE_NOOP, Qt, QTimer, Signal, QSignalBlocker
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QFrame,
    QLabel,
    QLineEdit,
    QScrollArea,
    QSpinBox,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from screph_process.platform_support import supports_screen_capture, supports_action_recording, supports_live_source_capture
from ui_common.combobox import clear_standard_combo_items, set_combo_item_enabled
from ui_common.scroll_area import install_scroll_area_content_guard

from ..domain.capture_settings import (
    ActionCvConsumerSettings,
    ActionSequenceSettings,
    ActionTimelineSettings,
    AutomationContextSettings,
    CapturePrivacySettings,
    CaptureScopeSettings,
    CaptureSettings,
    ImageSeriesSettings,
    InputDiagnosticsSettings,
    SourceSettings,
    UserActionLoggingSettings,
)
from ..ui.mode_catalog import (
    combo_current_recording_strategy,
    populate_recording_strategy_combo,
    set_combo_recording_strategy,
)
from ..platform_messages import screen_capture_unavailable_message, live_source_unavailable_message
from .capture_settings_resolver import (
    capture_controller_for_settings, resolve_capture_settings, window_capture_session_for_settings,
)
from .capture_strategy_settings import (
    ActionCvConsumerSettingsWidget,
    ActionSequenceSettingsWidget,
    ActionTimelineSettingsWidget,
    AutomationContextSettingsWidget,
    CaptureScopeSettingsWidget,
    InputDiagnosticsSettingsWidget,
    PrivacySettingsWidget,
    RecordingStrategySettingsWidget,
    UserActionSettingsWidget,
)
from .fast_capture_settings import FastCaptureSettingsWidget


class CaptureSettingsEditorWidget(QWidget):
    """One reusable capture settings editor for CV settings and capture dialogs."""

    settings_changed = Signal(dict)
    dirty_changed = Signal(bool)
    # The timeline section links to the project storage page of the main settings window.
    storage_settings_requested = Signal()
    ACTION_CV_LLM_TAB_KEY = "action_cv_llm"
    TIMELINE_PAGE_KEY = "timeline"

    SOURCE_TYPES = (
        ("screen", QT_TRANSLATE_NOOP("CaptureSettingsEditorWidget", "Экран")),
        ("camera", QT_TRANSLATE_NOOP("CaptureSettingsEditorWidget", "Камера")),
        (
            "media_files",
            QT_TRANSLATE_NOOP("CaptureSettingsEditorWidget", "Файлы / папки"),
        ),
        ("stream", QT_TRANSLATE_NOOP("CaptureSettingsEditorWidget", "Поток / URL")),
    )
    BACKENDS = (
        ("auto", "Auto"),
        ("msmf", "MSMF"),
        ("dshow", "DirectShow"),
        ("ffmpeg", "FFmpeg"),
        ("gstreamer", "GStreamer"),
    )
    ALIASED_WIDGET_NAMES = (
        "source_type_combo",
        "recording_strategy_combo",
        "recording_strategy_label",
        "capture_scope_combo",
        "capture_scope_label",
        "camera_index_spin",
        "backend_combo",
        "source_path_edit",
        "stream_url_edit",
        "auto_start_stream_chk",
        "fps_spin",
        "auto_save_chk",
        "playback_speed_spin",
        "loop_playback_chk",
        "timeline_legacy_chk",
        "timeline_thumbnail_markup_chk",
        "user_actions_enabled_chk",
        "user_actions_summary_chk",
        "user_actions_full_chk",
        "strategy_settings",
        "capture_scope_settings",
        "image_series_settings",
        "action_sequence_settings",
        "automation_context_settings",
        "user_action_settings",
        "privacy_settings",
        "action_cv_consumer_settings",
        "action_timeline_settings",
        "input_diagnostics_settings",
    )

    def __init__(
        self,
        capture_settings: CaptureSettings | None = None,
        parent=None,
        *,
        settings_manager=None,
        auto_apply: bool = False,
    ):
        super().__init__(parent)
        self.capture_settings = capture_settings or resolve_capture_settings(
            parent=parent,
            settings_manager=settings_manager,
        )
        self._settings_manager = settings_manager or getattr(
            self.capture_settings,
            "_settings_manager",
            None,
        )
        self.auto_apply = bool(auto_apply)
        self.has_unsaved_changes = False
        self.current_settings: dict[str, object] = {}
        self._building = False
        self._section_title_labels: list[tuple[QLabel, str]] = []
        self._form_label_widgets: list[tuple[QLabel, str]] = []
        self._form_labels_by_widget: dict[QWidget, QLabel] = {}
        self.intro_label: QLabel | None = None
        self.note_label: QLabel | None = None
        self.recording_strategy_label: QLabel | None = None
        self.capture_scope_label: QLabel | None = None

        self._setup_ui()
        self.load_settings()
        self._connect_signals()

    def _setup_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.settings_tabs = QTabWidget(self)
        layout.addWidget(self.settings_tabs)

        self.scroll_area = QScrollArea(self.settings_tabs)
        self.scroll_area.setWidgetResizable(True)

        content = QWidget(self.scroll_area)
        self.content_layout = QVBoxLayout(content)
        self.content_layout.setContentsMargins(12, 12, 12, 12)
        self.content_layout.setSpacing(8)

        self.intro_label = QLabel(
            self.tr(
                "Настройки захвата используются и в главном окне, и в панели захвата селектора."
            ),
            content,
        )
        self.intro_label.setWordWrap(True)
        self.intro_label.setContentsMargins(0, 0, 0, 4)
        self.content_layout.addWidget(self.intro_label)

        self._create_source_controls(content)
        self._create_recording_controls(content)
        self._create_playback_controls(content)
        self._create_advanced_widgets()

        self.content_layout.addWidget(self._build_source_section())
        self.content_layout.addWidget(self._build_recording_section())
        self.content_layout.addWidget(self._build_playback_section())
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Серия изображений"),
                [("", self.image_series_settings)],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Запись по действиям"),
                [("", self.action_sequence_settings)],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Automation context"),
                [("", self.automation_context_settings)],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Журналы действий"),
                [("", self.user_action_settings)],
            )
        )
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Приватность"),
                [("", self.privacy_settings)],
            )
        )
        self.timeline_section = self._build_section(
            self.tr("Timeline"),
            [
                ("", self.timeline_legacy_chk),
                ("", self.timeline_thumbnail_markup_chk),
                ("", self.action_timeline_settings),
            ],
        )
        self.content_layout.addWidget(self.timeline_section)
        self.content_layout.addWidget(
            self._build_section(
                self.tr("Диагностика ввода"),
                [("", self.input_diagnostics_settings)],
            )
        )

        self.note_label = QLabel(
            self.tr(
                "Для камеры, потока и внешних файлов стратегия записи принудительно переключается на обычную запись."
            ),
            content,
        )
        self.note_label.setWordWrap(True)
        self.content_layout.addWidget(self.note_label)
        self.content_layout.addStretch(1)
        self._apply_tooltips()

        self.scroll_area.setWidget(content)
        install_scroll_area_content_guard(self.scroll_area, content)
        self.settings_tabs.addTab(self.scroll_area, self.tr("Захват"))

        self.action_cv_llm_scroll_area = QScrollArea(self.settings_tabs)
        self.action_cv_llm_scroll_area.setWidgetResizable(True)
        self.action_cv_llm_tab_content = QWidget(self.action_cv_llm_scroll_area)
        self.action_cv_llm_tab_layout = QVBoxLayout(self.action_cv_llm_tab_content)
        self.action_cv_llm_tab_layout.setContentsMargins(12, 12, 12, 12)
        self.action_cv_llm_tab_layout.setSpacing(8)
        self.action_cv_llm_tab_layout.addWidget(self.action_cv_consumer_settings)
        self.action_cv_llm_tab_layout.addStretch(1)
        self.action_cv_llm_scroll_area.setWidget(self.action_cv_llm_tab_content)
        install_scroll_area_content_guard(
            self.action_cv_llm_scroll_area,
            self.action_cv_llm_tab_content,
        )
        self.settings_tabs.addTab(
            self.action_cv_llm_scroll_area,
            self.tr("VLM-разметка"),
        )

    def select_settings_page(self, page: str) -> bool:
        normalized = str(page or "").strip()
        if normalized == self.ACTION_CV_LLM_TAB_KEY:
            return self.select_action_cv_llm_settings_tab()
        if normalized in {"capture", "main", self.TIMELINE_PAGE_KEY}:
            index = self.settings_tabs.indexOf(self.scroll_area)
            if index >= 0:
                self.settings_tabs.setCurrentIndex(index)
                if normalized == self.TIMELINE_PAGE_KEY:
                    # Scroll once the window has laid out its content.
                    QTimer.singleShot(0, self._reveal_timeline_section)
                return True
        return False

    def _reveal_timeline_section(self) -> None:
        if self.timeline_section is None:
            return
        self.scroll_area.ensureWidgetVisible(self.timeline_section, 0, 0)
        self.action_timeline_settings.reorder_on_grouping_checkbox.setFocus(
            Qt.FocusReason.OtherFocusReason
        )

    def select_action_cv_llm_settings_tab(self) -> bool:
        index = self.settings_tabs.indexOf(self.action_cv_llm_scroll_area)
        if index < 0:
            return False
        self.settings_tabs.setCurrentIndex(index)
        return True

    def _create_source_controls(self, parent: QWidget) -> None:
        self.source_type_combo = QComboBox(parent)
        for key, label in self.SOURCE_TYPES:
            self.source_type_combo.addItem(
                QCoreApplication.translate("CaptureSettingsEditorWidget", label),
                key,
            )

        self.camera_index_spin = QSpinBox(parent)
        # The owner only sets a minimum; use QSpinBox's native integer ceiling.
        self.camera_index_spin.setRange(0, 2**31 - 1)

        self.backend_combo = QComboBox(parent)
        for key, label in self.BACKENDS:
            self.backend_combo.addItem(label, key)

        self.source_path_edit = QLineEdit(parent)
        self.stream_url_edit = QLineEdit(parent)
        self.auto_start_stream_chk = QCheckBox(
            self.tr("Автостарт live-источника"),
            parent,
        )
        self.strategy_settings = RecordingStrategySettingsWidget(parent)
        self.recording_strategy_combo = self.strategy_settings.strategy_combo
        # Only the combo goes into the source form below. The helper keeps
        # the strategy state and signals; shown, its own caption and note
        # lay over the top of the page outside any layout.
        self.strategy_settings.hide()
        self.capture_scope_settings = CaptureScopeSettingsWidget(parent, transactional=not self.auto_apply)
        self.capture_scope_combo = self.capture_scope_settings.scope_combo

    def _create_recording_controls(self, parent: QWidget) -> None:
        self.fps_spin = QSpinBox(parent)
        self.fps_spin.setRange(1, 60)

        self.storage_info_label = QLabel(parent)
        self.storage_info_label.setWordWrap(True)
        self.storage_info_label.setText(
            self.tr(
                "Автоматически: все кадры сохраняются на диск; кэш в памяти адаптируется к доступной памяти."
            )
        )
        self.auto_save_chk = QCheckBox(self.tr("Автосохранение"), parent)

    def _create_playback_controls(self, parent: QWidget) -> None:
        self.playback_speed_spin = QDoubleSpinBox(parent)
        self.playback_speed_spin.setRange(0.25, 5.0)
        self.playback_speed_spin.setSingleStep(0.25)
        self.playback_speed_spin.setSuffix("x")

        self.loop_playback_chk = QCheckBox(self.tr("Зациклить playback"), parent)

    def _create_advanced_widgets(self) -> None:
        self.image_series_settings = FastCaptureSettingsWidget(self)
        self.action_sequence_settings = ActionSequenceSettingsWidget(self)
        self.automation_context_settings = AutomationContextSettingsWidget(
            self,
            settings_manager=self._settings_manager,
        )
        self.user_action_settings = UserActionSettingsWidget(self)
        self.privacy_settings = PrivacySettingsWidget(self)
        self.action_cv_consumer_settings = ActionCvConsumerSettingsWidget(
            self,
            settings_manager=self._settings_manager,
        )
        self.action_timeline_settings = ActionTimelineSettingsWidget(self)
        self.action_timeline_settings.storage_settings_requested.connect(self.storage_settings_requested.emit)
        self.input_diagnostics_settings = InputDiagnosticsSettingsWidget(self)
        self.user_actions_enabled_chk = self.user_action_settings.enabled_checkbox
        self.user_actions_summary_chk = self.user_action_settings.summary_checkbox
        self.user_actions_full_chk = self.user_action_settings.full_checkbox
        self.timeline_legacy_chk = QCheckBox(
            self.tr("Включить старый упрощённый таймлайн"),
            self,
        )
        self.timeline_thumbnail_markup_chk = QCheckBox(
            self.tr("Показывать разметку на превью кадров"),
            self,
        )
        self.timeline_thumbnail_markup_chk.setObjectName("timelineThumbnailMarkupSetting")

    def _build_source_section(self) -> QWidget:
        return self._build_section(
            self.tr("Источник"),
            [
                (self.tr("Тип источника"), self.source_type_combo),
                (self.tr("Стратегия записи"), self.recording_strategy_combo),
                (self.tr("Область захвата"), self.capture_scope_settings),
                (self.tr("Индекс камеры"), self.camera_index_spin),
                (self.tr("Backend OpenCV"), self.backend_combo),
                (self.tr("Файлы / папки"), self.source_path_edit),
                (self.tr("URL потока"), self.stream_url_edit),
                ("", self.auto_start_stream_chk),
            ],
        )

    def _build_recording_section(self) -> QWidget:
        return self._build_section(
            self.tr("Запись"),
            [
                (self.tr("FPS"), self.fps_spin),
                (self.tr("Хранение кадров"), self.storage_info_label),
                ("", self.auto_save_chk),
            ],
        )

    def _build_playback_section(self) -> QWidget:
        return self._build_section(
            self.tr("Playback"),
            [
                (self.tr("Скорость"), self.playback_speed_spin),
                ("", self.loop_playback_chk),
            ],
        )

    def _build_section(self, title: str, rows: list[tuple[str, QWidget]]) -> QWidget:
        box = QFrame(self)
        box.setFrameShape(QFrame.Shape.StyledPanel)
        layout = QVBoxLayout(box)
        layout.setContentsMargins(10, 10, 10, 10)
        layout.setSpacing(8)
        heading = QLabel(box)
        heading.setText(title)
        heading.setWordWrap(True)
        heading.setMinimumHeight(22)
        heading.setStyleSheet("font-weight: 600;")
        self._section_title_labels.append((heading, title))
        layout.addWidget(heading)
        host = QWidget(box)
        form = QFormLayout(host)
        form.setContentsMargins(0, 0, 0, 0)
        form.setHorizontalSpacing(10)
        form.setVerticalSpacing(8)
        form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form.setLabelAlignment(
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter
        )
        for label, widget in rows:
            if label:
                label_widget = QLabel(host)
                label_widget.setText(label)
                label_widget.setMinimumHeight(22)
                self._form_label_widgets.append((label_widget, label))
                self._form_labels_by_widget[widget] = label_widget
                form.addRow(label_widget, widget)
                if widget is self.recording_strategy_combo:
                    self.recording_strategy_label = label_widget
                if widget is self.capture_scope_settings:
                    self.capture_scope_label = label_widget
            else:
                form.addRow("", widget)
        layout.addWidget(host)
        return box

    def _set_tooltip(self, widget: QWidget, text: str) -> None:
        widget.setToolTip(text)
        widget.setWhatsThis(text)
        label = self._form_labels_by_widget.get(widget)
        if label is not None:
            label.setToolTip(text)
            label.setWhatsThis(text)

    def _apply_tooltips(self) -> None:
        self._set_tooltip(
            self.source_type_combo,
            self.tr(
                "Выберите источник кадров. Для экрана доступны обычная запись и запись по действиям; "
                "для камеры, файлов/папок и потока используется обычная запись."
            ),
        )
        self._set_tooltip(
            self.recording_strategy_combo,
            self.tr(
                "Обычная запись создает кадры по FPS. Запись по действиям создает кадры вокруг "
                "кликов и нажатий клавиш, поэтому работает только с источником «Экран»."
            ),
        )
        self._set_tooltip(
            self.capture_scope_settings,
            self.tr(
                "Определяет, какую область экрана брать при screen capture: выбранную область, "
                "активный монитор или окно, за которым нужно следовать."
            ),
        )
        self._set_tooltip(
            self.camera_index_spin,
            self.tr(
                "Индекс камеры OpenCV. Обычно 0 — первая или встроенная камера, 1 и выше — внешние устройства."
            ),
        )
        self._set_tooltip(
            self.backend_combo,
            self.tr(
                "Backend OpenCV для камеры, видео и потоков. Auto подходит по умолчанию; MSMF или DirectShow "
                "могут помочь на Windows, если источник открывается нестабильно."
            ),
        )
        self._set_tooltip(
            self.source_path_edit,
            self.tr(
                "Служебное поле выбранных файлов, видео или папок с кадрами для источника «Файлы / папки»."
            ),
        )
        self._set_tooltip(
            self.stream_url_edit,
            self.tr(
                "URL live-потока, например RTSP, HTTP или другой адрес, который поддерживает выбранный backend."
            ),
        )
        self._set_tooltip(
            self.auto_start_stream_chk,
            self.tr(
                "Сохраняет предпочтение автостарта для камеры или потока. В текущей панели live-источник "
                "также можно запустить вручную кнопкой «Старт»."
            ),
        )
        self._set_tooltip(
            self.fps_spin,
            self.tr(
                "Целевая частота обычной записи. В режиме записи по действиям кадры создаются событиями, "
                "но FPS остается полезным ориентиром для preview и метаданных."
            ),
        )
        self._set_tooltip(
            self.auto_save_chk,
            self.tr(
                "Автоматически сохранять результаты записи после завершения сессии, если текущий режим "
                "захвата поддерживает сохранение."
            ),
        )
        self._set_tooltip(
            self.playback_speed_spin,
            self.tr("Скорость воспроизведения записанной последовательности кадров."),
        )
        self._set_tooltip(
            self.loop_playback_chk,
            self.tr(
                "Повторять playback по кругу, пока воспроизведение не будет остановлено вручную."
            ),
        )
        self._set_tooltip(
            self.timeline_legacy_chk,
            self.tr(
                "Включает старую упрощенную дорожку кадров вместо расширенного timeline с дорожками кадров, "
                "действий и CV-результатов."
            ),
        )
        self._set_tooltip(
            self.timeline_thumbnail_markup_chk,
            self.tr(
                "Рисует снимок разметки кадра на всех превью таймлайна: на миниатюрах ленты "
                "и во всплывающем превью. Снимок обновляется, когда кадр уходит с канваса, "
                "поэтому просмотр превью не загружает разметку."
            ),
        )
        if self.intro_label is not None:
            self.intro_label.setToolTip(
                self.tr(
                    "Это общий редактор настроек захвата: изменения применяются и к вкладке главного окна, "
                    "и к панели захвата селектора."
                )
            )
        if self.note_label is not None:
            self.note_label.setToolTip(
                self.tr(
                    "Запись по действиям зависит от событий мыши и клавиатуры, поэтому автоматически отключается "
                    "для внешних источников кадров."
                )
            )
        for widget in (
            self.strategy_settings,
            self.capture_scope_settings,
            self.image_series_settings,
            self.action_sequence_settings,
            self.automation_context_settings,
            self.user_action_settings,
            self.privacy_settings,
            self.action_cv_consumer_settings,
            self.action_timeline_settings,
            self.input_diagnostics_settings,
        ):
            apply_tooltips = getattr(widget, "_apply_tooltips", None)
            if callable(apply_tooltips):
                apply_tooltips()

    def _connect_signals(self) -> None:
        self.source_type_combo.currentIndexChanged.connect(self._on_source_type_changed)
        self.camera_index_spin.valueChanged.connect(self._mark_changed)
        self.backend_combo.currentIndexChanged.connect(self._mark_changed)
        self.source_path_edit.editingFinished.connect(self._mark_changed)
        self.stream_url_edit.editingFinished.connect(self._mark_changed)
        self.auto_start_stream_chk.toggled.connect(self._mark_changed)
        self.fps_spin.valueChanged.connect(self._mark_changed)
        self.strategy_settings.settings_changed.connect(self._mark_changed)
        self.capture_scope_settings.settings_changed.connect(self._mark_changed)
        self.capture_scope_settings.window_selection_confirmed.connect(self._confirm_window_selection)
        self.auto_save_chk.toggled.connect(self._mark_changed)
        self.playback_speed_spin.valueChanged.connect(self._mark_changed)
        self.loop_playback_chk.toggled.connect(self._mark_changed)
        self.timeline_legacy_chk.toggled.connect(self._mark_changed)
        self.timeline_thumbnail_markup_chk.toggled.connect(self._mark_changed)
        self.image_series_settings.settings_changed.connect(self._mark_changed)
        self.action_sequence_settings.settings_changed.connect(self._mark_changed)
        self.automation_context_settings.settings_changed.connect(self._mark_changed)
        self.user_action_settings.settings_changed.connect(
            self._on_user_actions_changed
        )
        self.privacy_settings.settings_changed.connect(self._mark_changed)
        self.action_cv_consumer_settings.settings_changed.connect(self._mark_changed)
        self.action_timeline_settings.settings_changed.connect(self._mark_changed)
        self.input_diagnostics_settings.settings_changed.connect(self._mark_changed)

    def load_settings(self) -> None:
        self._building = True
        try:
            settings = self.capture_settings
            self.strategy_settings.set_strategy(settings.recording_strategy)
            self.fps_spin.setValue(int(settings.fps))
            self.auto_save_chk.setChecked(bool(settings.auto_save))
            self.image_series_settings.set_settings(settings.image_series_settings)
            self.action_sequence_settings.set_settings(
                settings.action_sequence_settings
            )
            self.automation_context_settings.set_settings(
                settings.automation_context_settings
            )
            self.automation_context_settings.refresh_windows_ui_mode_gate()
            self.user_action_settings.set_settings(
                settings.user_action_logging_settings
            )
            self.privacy_settings.set_settings(settings.privacy_settings)
            self.action_cv_consumer_settings.set_settings(
                settings.action_cv_consumer_settings
            )
            self.action_timeline_settings.set_settings(
                settings.action_timeline_settings
            )
            self.input_diagnostics_settings.set_settings(
                settings.input_diagnostics_settings
            )
            self.playback_speed_spin.setValue(float(settings.playback_settings.speed))
            self.loop_playback_chk.setChecked(bool(settings.playback_settings.loop))

            self.timeline_settings = self._load_timeline_settings()
            self.timeline_legacy_chk.setChecked(
                self.timeline_settings.normalized_implementation() == "legacy"
            )
            self.timeline_thumbnail_markup_chk.setChecked(
                bool(self.timeline_settings.thumbnail_markup)
            )

            source_settings = settings.source_settings
            self._set_combo_value(self.source_type_combo, source_settings.source_type)
            self._set_combo_value(self.backend_combo, source_settings.backend)
            self.camera_index_spin.setValue(int(source_settings.camera_index))
            self.source_path_edit.setText(source_settings.source_path or "")
            self.stream_url_edit.setText(source_settings.stream_url or "")
            self.auto_start_stream_chk.setChecked(
                bool(source_settings.auto_start_stream)
            )
            self.capture_scope_settings.set_window_capture_session(
                window_capture_session_for_settings(settings)
            )
            self.capture_scope_settings.set_settings(settings.capture_scope_settings)
            self._sync_source_dependent_controls()
            self._sync_user_actions_controls()
            self._refresh_current_settings()
            self.has_unsaved_changes = False
            self.dirty_changed.emit(False)
        finally:
            self._building = False

    def apply_settings(self) -> dict:
        if self._building:
            return self._serialize_settings()

        has_window_choice, window_choice = self.capture_scope_settings.window_choice_to_apply()

        self.automation_context_settings.refresh_windows_ui_mode_gate()

        source_type = str(self.source_type_combo.currentData() or "screen")
        recording_strategy = (
            combo_current_recording_strategy(self.recording_strategy_combo)
            if source_type == "screen"
            else "timed"
        )
        self.capture_settings.set_fps(int(self.fps_spin.value()))
        self.capture_settings.set_recording_strategy(recording_strategy)
        self.capture_settings.auto_save = bool(self.auto_save_chk.isChecked())
        self.capture_settings.update_source_settings(
            source_type=source_type,
            source_path=self.source_path_edit.text().strip(),
            stream_url=self.stream_url_edit.text().strip(),
            camera_index=int(self.camera_index_spin.value()),
            backend=str(self.backend_combo.currentData() or "auto"),
            auto_start_stream=bool(self.auto_start_stream_chk.isChecked()),
        )
        scope_settings = self.capture_scope_settings.get_settings()
        self.capture_settings.update_capture_scope_settings(
            mode=scope_settings.mode,
            window_hint=scope_settings.window_hint,
            monitor_device_name=scope_settings.monitor_device_name,
            window_capture_cursor=scope_settings.window_capture_cursor,
        )
        if has_window_choice:
            self.capture_scope_settings.apply_window_choice(window_choice)
        self._apply_image_series_settings()
        self._apply_action_sequence_settings()
        self._apply_automation_context_settings()
        self._apply_user_action_settings()
        self._apply_privacy_settings()
        self._apply_action_cv_consumer_settings()
        self._apply_action_timeline_settings()
        self._apply_input_diagnostics_settings()
        self.capture_settings.update_playback_settings(
            speed=float(self.playback_speed_spin.value()),
            loop=bool(self.loop_playback_chk.isChecked()),
        )
        self._save_timeline_settings(
            "legacy" if self.timeline_legacy_chk.isChecked() else "advanced",
            thumbnail_markup=self.timeline_thumbnail_markup_chk.isChecked(),
        )
        self._refresh_runtime_timeline_implementation()
        self._refresh_current_settings()
        self.has_unsaved_changes = False
        self.dirty_changed.emit(False)
        serialized = self._serialize_settings()
        self.settings_changed.emit(serialized)
        return serialized

    def reset_to_defaults(self) -> None:
        self._building = True
        try:
            self.strategy_settings.set_strategy("timed")
            self.capture_scope_settings.set_settings(CaptureScopeSettings())
            self.image_series_settings.set_settings(ImageSeriesSettings())
            self.action_sequence_settings.set_settings(ActionSequenceSettings())
            self.automation_context_settings.set_settings(AutomationContextSettings())
            self.automation_context_settings.refresh_windows_ui_mode_gate()
            self.user_action_settings.set_settings(UserActionLoggingSettings())
            self.privacy_settings.set_settings(CapturePrivacySettings())
            self.action_cv_consumer_settings.set_settings(ActionCvConsumerSettings())
            self.action_timeline_settings.set_settings(ActionTimelineSettings())
            self.input_diagnostics_settings.set_settings(InputDiagnosticsSettings())
            self.fps_spin.setValue(4)
            self.auto_save_chk.setChecked(False)
            self.playback_speed_spin.setValue(1.0)
            self.loop_playback_chk.setChecked(False)
            self._set_combo_value(self.source_type_combo, "screen")
            self._set_combo_value(self.backend_combo, "auto")
            self.camera_index_spin.setValue(0)
            self.source_path_edit.setText("")
            self.stream_url_edit.setText("")
            self.auto_start_stream_chk.setChecked(False)
            self.timeline_legacy_chk.setChecked(False)
            self.timeline_thumbnail_markup_chk.setChecked(True)
            self._sync_source_dependent_controls()
            self._sync_user_actions_controls()
            self._refresh_current_settings_from_widgets()
        finally:
            self._building = False
        self.has_unsaved_changes = True
        self.dirty_changed.emit(True)

    def get_current_settings(self, name: str):
        return self.current_settings.get(name)

    def _apply_image_series_settings(self) -> None:
        settings = self.image_series_settings.get_settings()
        self.capture_settings.update_image_series_settings(
            format=settings.format,
            png_compression_level=settings.png_compression_level,
            jpg_quality=settings.jpg_quality,
            grayscale=settings.grayscale,
            channel=settings.channel,
            strip_alpha=settings.strip_alpha,
            max_frames=settings.max_frames,
            auto_cleanup=settings.auto_cleanup,
            filename_template=settings.filename_template,
        )

    def _apply_action_sequence_settings(self) -> None:
        settings = self.action_sequence_settings.get_settings()
        self.capture_settings.update_action_sequence_settings(
            enabled=settings.enabled,
            capture_on_mouse_down=settings.capture_on_mouse_down,
            capture_on_mouse_up=settings.capture_on_mouse_up,
            capture_on_mouse_click=settings.capture_on_mouse_click,
            capture_on_key_down=settings.capture_on_key_down,
            capture_on_key_up=settings.capture_on_key_up,
            capture_on_key_click=settings.capture_on_key_click,
            capture_session_start_frame=settings.capture_session_start_frame,
            capture_session_stop_frame=settings.capture_session_stop_frame,
            capture_before_strategy=settings.capture_before_strategy,
            capture_after_delay_ms=settings.capture_after_delay_ms,
            capture_state_change_delay_ms=settings.capture_state_change_delay_ms,
            max_frames_per_action=settings.max_frames_per_action,
            min_ms_between_action_frames=settings.min_ms_between_action_frames,
            ring_buffer_interval_ms=settings.ring_buffer_interval_ms,
            ring_buffer_max_age_ms=settings.ring_buffer_max_age_ms,
            classify_mouse_clicks=settings.classify_mouse_clicks,
            mouse_click_max_duration_ms=settings.mouse_click_max_duration_ms,
            classify_key_clicks=settings.classify_key_clicks,
            key_click_max_duration_ms=settings.key_click_max_duration_ms,
            group_key_repeats=settings.group_key_repeats,
            group_text_input=settings.group_text_input,
            include_pointer_move_markers=settings.include_pointer_move_markers,
            include_mouse_move_frames=settings.include_mouse_move_frames,
            show_overlay=settings.show_overlay,
            overlay_notice_seconds=settings.overlay_notice_seconds,
            frame_filename_template=settings.frame_filename_template,
        )

    def _apply_automation_context_settings(self) -> None:
        settings = self.automation_context_settings.get_settings()
        self.capture_settings.update_automation_context_settings(
            enabled=settings.enabled,
            capture_windows_ui=settings.capture_windows_ui,
            write_raw_events=settings.write_raw_events,
            write_agent_context=settings.write_agent_context,
            agent_export_mode=settings.agent_export_mode,
        )

    def _apply_user_action_settings(self) -> None:
        settings = self.user_action_settings.get_settings()
        self.capture_settings.update_user_action_logging_settings(
            enabled=settings.enabled,
            summary_document=settings.summary_document,
            full_document=settings.full_document,
            mouse_moves_in_full_document=settings.mouse_moves_in_full_document,
            poll_interval_ms=settings.poll_interval_ms,
            provider=settings.provider,
        )

    def _apply_privacy_settings(self) -> None:
        settings = self.privacy_settings.get_settings()
        self.capture_settings.update_privacy_settings(
            redaction_enabled=settings.redaction_enabled,
        )

    def _apply_action_cv_consumer_settings(self) -> None:
        settings = self.action_cv_consumer_settings.get_settings()
        self.capture_settings.update_action_cv_consumer_settings(
            delegate_labeling_llm=settings.delegate_labeling_llm,
            auto_run_on_recording_stop=settings.auto_run_on_recording_stop,
            cache_llm_responses_on_disk=settings.cache_llm_responses_on_disk,
            method_catalog_profile=settings.method_catalog_profile,
            image_privacy_mode=settings.image_privacy_mode,
            max_images_per_action=settings.max_images_per_action,
            llm_response_contract=settings.llm_response_contract,
            execute_llm_plans=settings.execute_llm_plans,
            llm_queue_retry_count=settings.llm_queue_retry_count,
            roi_hint_size_px=settings.roi_hint_size_px,
            redaction_padding_px=settings.redaction_padding_px,
            descriptor_detail_level=settings.descriptor_detail_level,
            include_future_search_recommendation=(
                settings.include_future_search_recommendation
            ),
            include_alternative_methods=settings.include_alternative_methods,
            require_review_default=settings.require_review_default,
        )

    def _apply_action_timeline_settings(self) -> None:
        settings = self.action_timeline_settings.get_settings()
        self.capture_settings.update_action_timeline_settings(
            show_action_track=settings.show_action_track,
            show_derived_before=settings.show_derived_before,
            show_quality_warnings=settings.show_quality_warnings,
            bound_data_delete_policy=settings.bound_data_delete_policy,
            reorder_on_grouping=settings.reorder_on_grouping,
        )

    def _apply_input_diagnostics_settings(self) -> None:
        settings = self.input_diagnostics_settings.get_settings()
        self.capture_settings.update_input_diagnostics_settings(
            show_stream_warnings=settings.show_stream_warnings,
            save_diagnostics_in_manifest=settings.save_diagnostics_in_manifest,
            provider_fallback=settings.provider_fallback,
        )

    def _confirm_window_selection(self, window) -> None:
        controller = capture_controller_for_settings(self.capture_settings)
        if controller is not None:
            controller.confirm_window_selection(window)

    def _mark_changed(self, *args) -> None:
        del args
        if self._building:
            return
        self.has_unsaved_changes = True
        self.dirty_changed.emit(True)
        if self.auto_apply:
            self.apply_settings()

    def _on_source_type_changed(self, *args) -> None:
        del args
        self._sync_source_dependent_controls()
        self._mark_changed()

    def _on_user_actions_changed(self, *args) -> None:
        del args
        self._sync_user_actions_controls()
        self._mark_changed()

    def _sync_user_actions_controls(self) -> None:
        enabled = bool(self.user_actions_enabled_chk.isChecked())
        self.user_actions_summary_chk.setEnabled(enabled)
        self.user_actions_full_chk.setEnabled(enabled)

    def _sync_source_dependent_controls(self) -> None:
        source_type = str(self.source_type_combo.currentData() or "screen")
        screen_selected = source_type == "screen"
        desktop_available = supports_screen_capture()
        live_available = supports_live_source_capture()
        for index in range(self.source_type_combo.count()):
            source_key = self.source_type_combo.itemData(index)
            enabled = (
                desktop_available if source_key == "screen"
                else live_available if source_key in {"camera", "stream"} else True
            )
            set_combo_item_enabled(self.source_type_combo, index, enabled)
            self.source_type_combo.setItemData(
                index,
                screen_capture_unavailable_message() if source_key == "screen"
                else live_source_unavailable_message() if source_key in {"camera", "stream"} else "",
                Qt.ItemDataRole.ToolTipRole,
            )
        self.auto_start_stream_chk.setEnabled(live_available)
        if self.recording_strategy_label is not None:
            self.recording_strategy_label.setVisible(screen_selected)
        if self.capture_scope_label is not None:
            self.capture_scope_label.setVisible(screen_selected)
        self.recording_strategy_combo.setVisible(screen_selected)
        self.capture_scope_settings.setVisible(screen_selected)
        unavailable_reason = screen_capture_unavailable_message()
        # The strategy combo lives in the source form, not in its helper.
        self.recording_strategy_combo.setEnabled(desktop_available)
        for widget in (
            self.strategy_settings,
            self.capture_scope_settings,
        ):
            widget.setEnabled(desktop_available)
            widget.setToolTip("" if desktop_available else unavailable_reason)
        action_recording_available = supports_action_recording()
        action_recording_reason = self.tr("Запись действий доступна только в Windows.")
        for widget in (
            self.action_sequence_settings,
            self.automation_context_settings,
            self.user_action_settings,
            self.input_diagnostics_settings,
        ):
            widget.setEnabled(action_recording_available)
            widget.setToolTip("" if action_recording_available else action_recording_reason)
        if not desktop_available:
            self.recording_strategy_combo.setToolTip(unavailable_reason)
        if not screen_selected:
            self.recording_strategy_combo.blockSignals(True)
            set_combo_recording_strategy(self.recording_strategy_combo, "timed")
            self.recording_strategy_combo.blockSignals(False)

    def _set_combo_value(self, combo: QComboBox, value: str) -> None:
        for index in range(combo.count()):
            if combo.itemData(index) == value:
                combo.setCurrentIndex(index)
                return

    def _refresh_current_settings(self) -> None:
        settings = self.capture_settings
        self.current_settings = {
            "recording_strategy": settings.recording_strategy,
            "source": SourceSettings(**dict(settings.source_settings.__dict__)),
            "capture_scope": CaptureScopeSettings(
                **dict(settings.capture_scope_settings.__dict__)
            ),
            "image_series": ImageSeriesSettings(
                **dict(settings.image_series_settings.__dict__)
            ),
            "action_sequence": ActionSequenceSettings(
                **dict(settings.action_sequence_settings.__dict__)
            ),
            "automation_context": AutomationContextSettings(
                **dict(settings.automation_context_settings.__dict__)
            ),
            "user_actions": UserActionLoggingSettings(
                **dict(settings.user_action_logging_settings.__dict__)
            ),
            "privacy": CapturePrivacySettings(
                **dict(settings.privacy_settings.__dict__)
            ),
            "action_cv_consumer": ActionCvConsumerSettings(
                **dict(settings.action_cv_consumer_settings.__dict__)
            ),
            "action_timeline": ActionTimelineSettings(
                **dict(settings.action_timeline_settings.__dict__)
            ),
            "input_diagnostics": InputDiagnosticsSettings(
                **dict(settings.input_diagnostics_settings.__dict__)
            ),
        }

    def _refresh_current_settings_from_widgets(self) -> None:
        self.current_settings = {
            "recording_strategy": self.strategy_settings.get_strategy(),
            "source": SourceSettings(
                source_type=str(self.source_type_combo.currentData() or "screen"),
                source_path=self.source_path_edit.text().strip(),
                stream_url=self.stream_url_edit.text().strip(),
                camera_index=int(self.camera_index_spin.value()),
                backend=str(self.backend_combo.currentData() or "auto"),
                auto_start_stream=bool(self.auto_start_stream_chk.isChecked()),
            ),
            "capture_scope": self.capture_scope_settings.get_settings(),
            "image_series": self.image_series_settings.get_settings(),
            "action_sequence": self.action_sequence_settings.get_settings(),
            "automation_context": self.automation_context_settings.get_settings(),
            "user_actions": self.user_action_settings.get_settings(),
            "privacy": self.privacy_settings.get_settings(),
            "action_cv_consumer": self.action_cv_consumer_settings.get_settings(),
            "action_timeline": self.action_timeline_settings.get_settings(),
            "input_diagnostics": self.input_diagnostics_settings.get_settings(),
        }

    def _serialize_settings(self) -> dict:
        settings_dict = {}
        for name, settings in self.current_settings.items():
            if isinstance(settings, CaptureScopeSettings):
                settings_dict[name] = settings.to_dict()
            elif hasattr(settings, "__dict__"):
                settings_dict[name] = dict(settings.__dict__)
            else:
                settings_dict[name] = settings
        return settings_dict

    def _refresh_runtime_timeline_implementation(self) -> None:
        for widget in QApplication.topLevelWidgets():
            direct_refresher = getattr(widget, "refresh_timeline_implementation", None)
            if callable(direct_refresher):
                direct_refresher()

            capture_widget = getattr(widget, "screen_capture_widget", None)
            if capture_widget is not None:
                refresher = getattr(
                    capture_widget,
                    "refresh_timeline_implementation",
                    None,
                )
                if callable(refresher):
                    refresher()

            cv_panel_widget = getattr(widget, "cv_panel_widget", None)
            if cv_panel_widget is not None:
                try:
                    from screen_selector.cv.panel.capture_bar import (
                        refresh_capture_bar,
                    )

                    refresh_capture_bar(cv_panel_widget)
                except Exception:
                    pass

    def _load_timeline_settings(self):
        from screen_selector.cv.timeline.settings import load_timeline_settings

        return load_timeline_settings()

    def _save_timeline_settings(self, implementation, *, thumbnail_markup=None):
        from screen_selector.cv.timeline.settings import save_timeline_settings_draft, TimelineSettingsError
        try:
            from settings_modules.change_history import user_settings_change
            with user_settings_change("Timeline settings"):
                saved = save_timeline_settings_draft(
                    implementation, self.timeline_settings, thumbnail_markup=thumbnail_markup)
        except TimelineSettingsError as exc:
            if str(exc) == "timeline.settings.draft_conflict":
                raise RuntimeError(self.tr("Настройки таймлайна изменились после открытия страницы. Обновите настройки и повторите изменение.")) from exc
            raise
        self.timeline_settings = saved
        with QSignalBlocker(self.timeline_legacy_chk):
            self.timeline_legacy_chk.setChecked(saved.implementation == "legacy")
        with QSignalBlocker(self.timeline_thumbnail_markup_chk):
            self.timeline_thumbnail_markup_chk.setChecked(bool(saved.thumbnail_markup))
        return saved

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self) -> None:
        if self.intro_label:
            self.intro_label.setText(
                self.tr(
                    "Настройки захвата используются и в главном окне, и в панели захвата селектора."
                )
            )
        if self.note_label:
            self.note_label.setText(
                self.tr(
                    "Для камеры, потока и внешних файлов стратегия записи принудительно переключается на обычную запись."
                )
            )

        self.settings_tabs.setTabText(
            self.settings_tabs.indexOf(self.scroll_area),
            self.tr("Захват"),
        )
        self.settings_tabs.setTabText(
            self.settings_tabs.indexOf(self.action_cv_llm_scroll_area),
            self.tr("VLM-разметка"),
        )

        for label_widget, text in self._section_title_labels:
            label_widget.setText(
                QCoreApplication.translate("CaptureSettingsEditorWidget", text)
            )
        for label_widget, text in self._form_label_widgets:
            label_widget.setText(
                QCoreApplication.translate("CaptureSettingsEditorWidget", text)
            )

        current_source_type = str(self.source_type_combo.currentData() or "screen")
        self.source_type_combo.blockSignals(True)
        # PySide keeps wrappers of items taken through model().item() after a plain clear().
        clear_standard_combo_items(self.source_type_combo)
        for key, label in self.SOURCE_TYPES:
            self.source_type_combo.addItem(
                QCoreApplication.translate("CaptureSettingsEditorWidget", label),
                key,
            )
        self._set_combo_value(self.source_type_combo, current_source_type)
        self.source_type_combo.blockSignals(False)

        current_backend = str(self.backend_combo.currentData() or "auto")
        self.backend_combo.blockSignals(True)
        self.backend_combo.clear()
        for key, label in self.BACKENDS:
            self.backend_combo.addItem(label, key)
        self._set_combo_value(self.backend_combo, current_backend)
        self.backend_combo.blockSignals(False)

        self.auto_start_stream_chk.setText(self.tr("Автостарт live-источника"))
        self.loop_playback_chk.setText(self.tr("Зациклить playback"))
        self.auto_save_chk.setText(self.tr("Автосохранение"))
        self.storage_info_label.setText(
            self.tr(
                "Автоматически: все кадры сохраняются на диск; кэш в памяти адаптируется к доступной памяти."
            )
        )
        self.timeline_legacy_chk.setText(
            self.tr("Включить старый упрощённый таймлайн")
        )
        self.timeline_thumbnail_markup_chk.setText(
            self.tr("Показывать разметку на превью кадров")
        )
        self._apply_tooltips()

        current_strategy = combo_current_recording_strategy(
            self.recording_strategy_combo
        )
        self.recording_strategy_combo.blockSignals(True)
        populate_recording_strategy_combo(
            self.recording_strategy_combo,
            self.tr,
            current_strategy,
        )
        self.recording_strategy_combo.blockSignals(False)
        self._sync_source_dependent_controls()
