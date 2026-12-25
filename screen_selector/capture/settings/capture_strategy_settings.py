"""Settings widgets for capture recording strategy and action logging."""

from __future__ import annotations

import logging
import os
from dataclasses import asdict, replace
from types import SimpleNamespace

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from screen_selector.cv.llm_model_selector import CvLlmModelSelector
from ui_common.combobox import set_combo_item_enabled
from screen_selector.shared.frame_bound_delete_policy import (
    FRAME_BOUND_DELETE_POLICY_ASK,
    FRAME_BOUND_DELETE_POLICY_DELETE,
    FRAME_BOUND_DELETE_POLICY_DETACH,
    FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
)
from screen_selector.selector.application.mode_feature_profiles import (
    selector_capability_allowed_for_owner,
)
from screen_selector.selector.application.selector_mode import SelectorCapability
from screph_process.platform_support import supports_screen_capture, supports_action_recording, supports_window_capture, capture_scope_supported
from screph_capture.contracts import CaptureTargetUnavailableError

from screph_capture.desktop_targets import enumerate_monitors
from screph_capture.window_contracts import WindowInfo
from ..ui.window_target_catalogue import WindowTargetCatalogue
from ..domain.capture_settings import (
    ActionCvConsumerSettings,
    ActionSequenceSettings,
    ActionTimelineSettings,
    AutomationContextSettings,
    CaptureScopeSettings,
    CapturePrivacySettings,
    InputDiagnosticsSettings,
    UserActionLoggingSettings,
)
from ..ui.mode_catalog import (
    combo_current_recording_strategy,
    populate_recording_strategy_combo,
)
from ..platform_messages import screen_capture_unavailable_message

logger = logging.getLogger(__name__)


class RecordingStrategySettingsWidget(QWidget):
    """Settings form for selecting how recording is triggered."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)
        self.strategy_combo = QComboBox(self)
        populate_recording_strategy_combo(self.strategy_combo, self.tr, "timed")
        form.addRow(self.tr("Стратегия записи:"), self.strategy_combo)

        self.note_label = QLabel(
            self.tr(
                "Стратегия определяет, когда создаются кадры; режим хранения "
                "по-прежнему выбирается отдельно."
            ),
            self,
        )
        self.note_label.setWordWrap(True)
        form.addRow(self.note_label)
        layout.addStretch(1)

        self._apply_tooltips()
        self._apply_platform_availability()
        self.strategy_combo.currentIndexChanged.connect(self._emit_settings)

    def _apply_platform_availability(self) -> None:
        available = supports_screen_capture()
        reason = screen_capture_unavailable_message()
        self.setEnabled(available)
        self.setToolTip("" if available else reason)
        self.strategy_combo.setToolTip(
            self.strategy_combo.toolTip() if available else reason
        )

    def _apply_tooltips(self) -> None:
        tooltip = self.tr(
            "Обычная стратегия пишет кадры по таймеру FPS. Action sequence пишет кадры вокруг действий "
            "пользователя и требует источника «Экран»."
        )
        self.strategy_combo.setToolTip(tooltip)
        self.strategy_combo.setWhatsThis(tooltip)
        self.note_label.setToolTip(
            self.tr(
                "Стратегия управляет моментом создания кадров, а режим хранения ниже управляет тем, "
                "будут кадры держаться в RAM или записываться на диск."
            )
        )

    def get_strategy(self) -> str:
        return combo_current_recording_strategy(self.strategy_combo)

    def set_strategy(self, strategy_name: str) -> None:
        self._updating_ui = True
        try:
            populate_recording_strategy_combo(
                self.strategy_combo, self.tr, strategy_name
            )
        finally:
            self._updating_ui = False

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit({"recording_strategy": self.get_strategy()})


class ActionSequenceSettingsWidget(QWidget):
    """Settings form for action-triggered capture policy."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        self._folder_recording: dict[str, str] = {}  # chosen in the recording window, kept as they are
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.addWidget(self._build_phase_group())
        layout.addWidget(self._build_policy_group())
        layout.addStretch(1)
        self._apply_tooltips()
        self._connect_signals()

    def _build_phase_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Фазы захвата"), self)
        form = QFormLayout(group)

        self.enabled_checkbox = QCheckBox(self.tr("Включить action sequence"))
        self.mouse_down_checkbox = QCheckBox(self.tr("Кадр на mouse down"))
        self.mouse_up_checkbox = QCheckBox(self.tr("Кадр на mouse up"))
        self.mouse_click_checkbox = QCheckBox(self.tr("Кадр на mouse click"))
        self.key_down_checkbox = QCheckBox(self.tr("Кадр на key down"))
        self.key_up_checkbox = QCheckBox(self.tr("Кадр на key up"))
        self.key_click_checkbox = QCheckBox(self.tr("Кадр на key click"))
        self.session_start_checkbox = QCheckBox(self.tr("Кадр в начале записи"))
        self.session_stop_checkbox = QCheckBox(self.tr("Кадр при остановке записи"))

        for checkbox in (
            self.enabled_checkbox,
            self.mouse_down_checkbox,
            self.mouse_up_checkbox,
            self.mouse_click_checkbox,
            self.key_down_checkbox,
            self.key_up_checkbox,
            self.key_click_checkbox,
            self.session_start_checkbox,
            self.session_stop_checkbox,
        ):
            form.addRow(checkbox)
        return group

    def _build_policy_group(self) -> QGroupBox:
        group = QGroupBox(self.tr("Политика кадров"), self)
        form = QFormLayout(group)

        self.before_strategy_combo = QComboBox(group)
        self.before_strategy_combo.addItem(self.tr("Предыдущий after"), "previous_after")
        self.before_strategy_combo.addItem(self.tr("Ring buffer"), "ring_buffer")
        self.before_strategy_combo.addItem(self.tr("Синхронный hook"), "sync_hook")

        self.after_delay_spin = QSpinBox(group)
        # These owner settings only have minima; the ceiling is QSpinBox's int.
        self.after_delay_spin.setRange(0, 2**31 - 1)
        self.after_delay_spin.setSuffix(self.tr(" мс"))

        self.state_change_delay_spin = QSpinBox(group)
        self.state_change_delay_spin.setRange(0, 2**31 - 1)
        self.state_change_delay_spin.setSuffix(self.tr(" мс"))

        self.max_frames_per_action_spin = QSpinBox(group)
        self.max_frames_per_action_spin.setRange(1, 2**31 - 1)

        self.min_gap_spin = QSpinBox(group)
        self.min_gap_spin.setRange(0, 2**31 - 1)
        self.min_gap_spin.setSuffix(self.tr(" мс"))

        self.ring_buffer_interval_spin = QSpinBox(group)
        self.ring_buffer_interval_spin.setRange(20, 2**31 - 1)
        self.ring_buffer_interval_spin.setSuffix(self.tr(" мс"))

        self.ring_buffer_max_age_spin = QSpinBox(group)
        self.ring_buffer_max_age_spin.setRange(0, 2**31 - 1)
        self.ring_buffer_max_age_spin.setSuffix(self.tr(" мс"))

        self.classify_mouse_clicks_checkbox = QCheckBox(
            self.tr("Отделять mouse click от down/up")
        )
        self.mouse_click_duration_spin = QSpinBox(group)
        self.mouse_click_duration_spin.setRange(1, 2**31 - 1)
        self.mouse_click_duration_spin.setSuffix(self.tr(" мс"))

        self.classify_key_clicks_checkbox = QCheckBox(
            self.tr("Отделять key click от down/up")
        )
        self.key_click_duration_spin = QSpinBox(group)
        self.key_click_duration_spin.setRange(1, 2**31 - 1)
        self.key_click_duration_spin.setSuffix(self.tr(" мс"))

        self.group_key_repeats_checkbox = QCheckBox(self.tr("Группировать key repeat"))
        self.group_text_input_checkbox = QCheckBox(
            self.tr("Буферизовать ввод до Enter/клика")
        )
        self.pointer_markers_checkbox = QCheckBox(self.tr("Маркеры движения указателя"))
        self.mouse_move_frames_checkbox = QCheckBox(
            self.tr("Сохранять кадры на mouse move")
        )

        self.overlay_checkbox = QCheckBox(self.tr("Показывать на экране, что идёт запись"))
        self.overlay_notice_spin = QSpinBox(group)
        self.overlay_notice_spin.setRange(0, 600)
        self.overlay_notice_spin.setSuffix(self.tr(" с"))
        self.overlay_notice_spin.setSpecialValueText(self.tr("не показывать"))

        self.filename_template_edit = QLineEdit(group)
        self.filename_template_edit.setPlaceholderText(
            ActionSequenceSettings().frame_filename_template
        )

        form.addRow(self.tr("Before strategy:"), self.before_strategy_combo)
        form.addRow(self.tr("After delay:"), self.after_delay_spin)
        form.addRow(self.tr("State-change delay:"), self.state_change_delay_spin)
        form.addRow(self.tr("Max frames/action:"), self.max_frames_per_action_spin)
        form.addRow(self.tr("Min gap:"), self.min_gap_spin)
        form.addRow(self.tr("Ring interval:"), self.ring_buffer_interval_spin)
        form.addRow(self.tr("Max before age:"), self.ring_buffer_max_age_spin)
        form.addRow(self.classify_mouse_clicks_checkbox)
        form.addRow(self.tr("Mouse click ≤"), self.mouse_click_duration_spin)
        form.addRow(self.classify_key_clicks_checkbox)
        form.addRow(self.tr("Key click ≤"), self.key_click_duration_spin)
        form.addRow(self.group_key_repeats_checkbox)
        form.addRow(self.group_text_input_checkbox)
        form.addRow(self.pointer_markers_checkbox)
        form.addRow(self.mouse_move_frames_checkbox)
        form.addRow(self.overlay_checkbox)
        form.addRow(self.tr("Подсказка на экране:"), self.overlay_notice_spin)
        form.addRow(self.tr("Шаблон имени файла:"), self.filename_template_edit)
        return group

    def _apply_tooltips(self) -> None:
        self.enabled_checkbox.setToolTip(
            self.tr(
                "Включает action-driven capture: контроллер будет добавлять кадры, привязанные к действиям пользователя."
            )
        )
        self.mouse_down_checkbox.setToolTip(
            self.tr("Создавать action-кадр в момент нажатия кнопки мыши.")
        )
        self.mouse_up_checkbox.setToolTip(
            self.tr("Создавать action-кадр в момент отпускания кнопки мыши.")
        )
        self.mouse_click_checkbox.setToolTip(
            self.tr(
                "Создавать action-кадр для короткого нажатия мыши, которое классифицировано как mouse click."
            )
        )
        self.key_down_checkbox.setToolTip(
            self.tr("Создавать action-кадр в момент нажатия клавиши.")
        )
        self.key_up_checkbox.setToolTip(
            self.tr("Создавать action-кадр в момент отпускания клавиши.")
        )
        self.key_click_checkbox.setToolTip(
            self.tr(
                "Создавать action-кадр для короткого нажатия клавиши, которое классифицировано как key click."
            )
        )
        self.session_start_checkbox.setToolTip(
            self.tr(
                "Добавлять отдельный кадр в начале записи, чтобы у timeline был стартовый контекст."
            )
        )
        self.session_stop_checkbox.setToolTip(
            self.tr(
                "Добавлять отдельный кадр при остановке записи, чтобы закрыть последовательность действий."
            )
        )
        self.before_strategy_combo.setToolTip(
            self.tr(
                "Источник кадра «до действия». «Предыдущий after» переиспользует прошлый after-кадр, "
                "Ring buffer берет свежий кадр из памяти, Sync hook пока зарезервирован и не добавляет "
                "отдельный before-кадр в текущем runtime."
            )
        )
        self.after_delay_spin.setToolTip(
            self.tr(
                "Пауза после действия перед созданием after-кадра. Увеличьте значение, если интерфейс не успевает обновиться."
            )
        )
        self.state_change_delay_spin.setToolTip(
            self.tr(
                "Сохраняемая задержка для будущих кадров изменения состояния. Сейчас реальную задержку "
                "after-кадра задает поле After delay."
            )
        )
        self.max_frames_per_action_spin.setToolTip(
            self.tr(
                "Целевой лимит кадров на одно действие для политики action sequence. Текущий runtime "
                "в основном ограничивает поток через Min gap."
            )
        )
        self.min_gap_spin.setToolTip(
            self.tr(
                "Минимальный интервал между action-кадрами. Помогает подавить дребезг и слишком частые события."
            )
        )
        self.ring_buffer_interval_spin.setToolTip(
            self.tr(
                "Как часто ring buffer обновляет in-memory кадр «до действия». Меньше значение точнее, но дороже для CPU."
            )
        )
        self.ring_buffer_max_age_spin.setToolTip(
            self.tr(
                "Максимальный возраст кадра из ring buffer для фазы before. Если кадр старше, он помечается как менее надежный."
            )
        )
        self.classify_mouse_clicks_checkbox.setToolTip(
            self.tr(
                "Если кнопка мыши была нажата и отпущена быстрее порога, запись получит одно событие mouse click. "
                "Более длинное удержание сохраняется как отдельные mouse down и mouse up."
            )
        )
        self.mouse_click_duration_spin.setToolTip(
            self.tr(
                "Максимальная длительность между нажатием и отпусканием кнопки мыши, которая считается кликом."
            )
        )
        self.classify_key_clicks_checkbox.setToolTip(
            self.tr(
                "Если клавиша была нажата и отпущена быстрее порога, запись получит одно событие key click. "
                "Более длинное удержание сохраняется как отдельные key down и key up."
            )
        )
        self.key_click_duration_spin.setToolTip(
            self.tr(
                "Максимальная длительность между нажатием и отпусканием клавиши, которая считается key click."
            )
        )
        self.group_key_repeats_checkbox.setToolTip(
            self.tr(
                "Сохраняет политику группировки key repeat для downstream-обработки; низкоуровневый "
                "поток событий может всё ещё отдавать нажатия раздельно."
            )
        )
        self.group_text_input_checkbox.setToolTip(
            self.tr(
                "По умолчанию не сохраняет кадры на каждую клавишу. Последовательный текстовый ввод "
                "буферизуется, а после Enter или клика в запись попадает до трех кадров одного действия: "
                "начало, промежуточное состояние и финал ввода."
            )
        )
        self.pointer_markers_checkbox.setToolTip(
            self.tr(
                "Зарезервировано для отдельной дорожки маркеров движения указателя. Для реальных кадров "
                "движения используйте «Сохранять кадры на mouse move»."
            )
        )
        self.mouse_move_frames_checkbox.setToolTip(
            self.tr(
                "Сохранять отдельные кадры на mouse move. Полезно для диагностики, но быстро увеличивает объем записи."
            )
        )
        self.overlay_checkbox.setToolTip(
            self.tr(
                "Пунктирная рамка вокруг записываемого окна или области. Она коротко мигает, когда сделан "
                "снимок, пропускает клики и не попадает в кадры."
            )
        )
        self.overlay_notice_spin.setToolTip(
            self.tr(
                "Сколько секунд в начале записи видна подсказка о том, что записывается и какие сочетания "
                "клавиш работают. Пока на ней курсор, она не исчезает."
            )
        )
        self.filename_template_edit.setToolTip(
            self.tr(
                "Шаблон имени action-кадров. Можно использовать {action_id}, {phase} и {frame_index}."
            )
        )

    def _connect_signals(self) -> None:
        for checkbox in (
            self.enabled_checkbox,
            self.mouse_down_checkbox,
            self.mouse_up_checkbox,
            self.mouse_click_checkbox,
            self.key_down_checkbox,
            self.key_up_checkbox,
            self.key_click_checkbox,
            self.session_start_checkbox,
            self.session_stop_checkbox,
            self.classify_mouse_clicks_checkbox,
            self.classify_key_clicks_checkbox,
            self.group_key_repeats_checkbox,
            self.group_text_input_checkbox,
            self.pointer_markers_checkbox,
            self.mouse_move_frames_checkbox,
            self.overlay_checkbox,
        ):
            checkbox.toggled.connect(self._emit_settings)
        for spinbox in (
            self.after_delay_spin,
            self.state_change_delay_spin,
            self.max_frames_per_action_spin,
            self.min_gap_spin,
            self.ring_buffer_interval_spin,
            self.ring_buffer_max_age_spin,
            self.mouse_click_duration_spin,
            self.key_click_duration_spin,
            self.overlay_notice_spin,
        ):
            spinbox.valueChanged.connect(self._emit_settings)
        self.before_strategy_combo.currentIndexChanged.connect(self._emit_settings)
        self.filename_template_edit.textChanged.connect(self._emit_settings)

    def get_settings(self) -> ActionSequenceSettings:
        template = self.filename_template_edit.text().strip()
        if not template:
            template = ActionSequenceSettings().frame_filename_template
        return ActionSequenceSettings(
            enabled=self.enabled_checkbox.isChecked(),
            capture_on_mouse_down=self.mouse_down_checkbox.isChecked(),
            capture_on_mouse_up=self.mouse_up_checkbox.isChecked(),
            capture_on_mouse_click=self.mouse_click_checkbox.isChecked(),
            capture_on_key_down=self.key_down_checkbox.isChecked(),
            capture_on_key_up=self.key_up_checkbox.isChecked(),
            capture_on_key_click=self.key_click_checkbox.isChecked(),
            capture_session_start_frame=self.session_start_checkbox.isChecked(),
            capture_session_stop_frame=self.session_stop_checkbox.isChecked(),
            capture_before_strategy=str(
                self.before_strategy_combo.currentData() or "previous_after"
            ),
            capture_after_delay_ms=self.after_delay_spin.value(),
            capture_state_change_delay_ms=self.state_change_delay_spin.value(),
            max_frames_per_action=self.max_frames_per_action_spin.value(),
            min_ms_between_action_frames=self.min_gap_spin.value(),
            ring_buffer_interval_ms=self.ring_buffer_interval_spin.value(),
            ring_buffer_max_age_ms=self.ring_buffer_max_age_spin.value(),
            classify_mouse_clicks=self.classify_mouse_clicks_checkbox.isChecked(),
            mouse_click_max_duration_ms=self.mouse_click_duration_spin.value(),
            classify_key_clicks=self.classify_key_clicks_checkbox.isChecked(),
            key_click_max_duration_ms=self.key_click_duration_spin.value(),
            group_key_repeats=self.group_key_repeats_checkbox.isChecked(),
            group_text_input=self.group_text_input_checkbox.isChecked(),
            include_pointer_move_markers=self.pointer_markers_checkbox.isChecked(),
            include_mouse_move_frames=self.mouse_move_frames_checkbox.isChecked(),
            show_overlay=self.overlay_checkbox.isChecked(),
            overlay_notice_seconds=self.overlay_notice_spin.value(),
            **self._folder_recording,
            frame_filename_template=template,
        )

    def set_settings(self, settings: ActionSequenceSettings) -> None:
        self._folder_recording = {"folder_path": settings.folder_path, "folder_machine": settings.folder_machine}
        self._updating_ui = True
        try:
            self.enabled_checkbox.setChecked(settings.enabled)
            self.mouse_down_checkbox.setChecked(settings.capture_on_mouse_down)
            self.mouse_up_checkbox.setChecked(settings.capture_on_mouse_up)
            self.mouse_click_checkbox.setChecked(settings.capture_on_mouse_click)
            self.key_down_checkbox.setChecked(settings.capture_on_key_down)
            self.key_up_checkbox.setChecked(settings.capture_on_key_up)
            self.key_click_checkbox.setChecked(settings.capture_on_key_click)
            self.session_start_checkbox.setChecked(
                settings.capture_session_start_frame
            )
            self.session_stop_checkbox.setChecked(settings.capture_session_stop_frame)
            before_index = self.before_strategy_combo.findData(
                settings.capture_before_strategy
            )
            self.before_strategy_combo.setCurrentIndex(max(0, before_index))
            self.after_delay_spin.setValue(settings.capture_after_delay_ms)
            self.state_change_delay_spin.setValue(
                settings.capture_state_change_delay_ms
            )
            self.max_frames_per_action_spin.setValue(settings.max_frames_per_action)
            self.min_gap_spin.setValue(settings.min_ms_between_action_frames)
            self.ring_buffer_interval_spin.setValue(
                settings.ring_buffer_interval_ms
            )
            self.ring_buffer_max_age_spin.setValue(settings.ring_buffer_max_age_ms)
            self.classify_mouse_clicks_checkbox.setChecked(
                settings.classify_mouse_clicks
            )
            self.mouse_click_duration_spin.setValue(
                settings.mouse_click_max_duration_ms
            )
            self.classify_key_clicks_checkbox.setChecked(settings.classify_key_clicks)
            self.key_click_duration_spin.setValue(settings.key_click_max_duration_ms)
            self.group_key_repeats_checkbox.setChecked(settings.group_key_repeats)
            self.group_text_input_checkbox.setChecked(settings.group_text_input)
            self.pointer_markers_checkbox.setChecked(
                settings.include_pointer_move_markers
            )
            self.mouse_move_frames_checkbox.setChecked(
                settings.include_mouse_move_frames
            )
            self.overlay_checkbox.setChecked(settings.show_overlay)
            self.overlay_notice_spin.setValue(settings.overlay_notice_seconds)
            self.filename_template_edit.setText(settings.frame_filename_template)
        finally:
            self._updating_ui = False

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))


_NO_WINDOW_DRAFT = object()


class CaptureScopeSettingsWidget(QWidget):
    """Settings form for screen capture scope selection."""

    settings_changed = Signal(dict)
    window_selection_confirmed = Signal(object)

    def __init__(self, parent=None, *, window_session=None, transactional=False):
        super().__init__(parent)
        self._updating_ui = False
        self.transactional = bool(transactional)
        self._window_draft = _NO_WINDOW_DRAFT
        self._window_draft_revision = None
        self._settings = CaptureScopeSettings()
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)

        self.scope_combo = QComboBox(self)
        self.scope_combo.addItem(self.tr("Выбранная область"), "selected_region")
        self.scope_combo.addItem(self.tr("Выбранный монитор"), "selected_monitor")
        self.scope_combo.addItem(self.tr("Активный монитор"), "active_monitor")
        self.scope_combo.addItem(self.tr("Выбранное окно"), "selected_window")
        self.scope_combo.addItem(
            self.tr("Следовать за активным окном"), "follow_active_window"
        )
        # No caption of its own: the capture settings form that hosts this
        # widget labels the row "Capture area", and a second caption
        # repeated it right next to the first one.
        form.addRow(self.scope_combo)

        self.window_target_label = QLabel(self.tr("Окно:"), self)
        self.window_target_row = QWidget(self)
        window_layout = QHBoxLayout(self.window_target_row)
        window_layout.setContentsMargins(0, 0, 0, 0)
        self.window_combo = QComboBox(self.window_target_row)
        self.window_combo.setSizeAdjustPolicy(
            QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon
        )
        self.window_combo.setMinimumContentsLength(28)
        self.refresh_windows_button = QPushButton(
            self.tr("Обновить"),
            self.window_target_row,
        )
        window_layout.addWidget(self.window_combo, 1)
        window_layout.addWidget(self.refresh_windows_button)
        form.addRow(self.window_target_label, self.window_target_row)

        self.monitor_target_label = QLabel(self.tr("Монитор:"), self)
        self.monitor_target_row = QWidget(self)
        monitor_layout = QHBoxLayout(self.monitor_target_row)
        monitor_layout.setContentsMargins(0, 0, 0, 0)
        self.monitor_combo = QComboBox(self.monitor_target_row)
        self.monitor_combo.setMinimumContentsLength(24)
        self.refresh_monitors_button = QPushButton(
            self.tr("Обновить"),
            self.monitor_target_row,
        )
        monitor_layout.addWidget(self.monitor_combo, 1)
        monitor_layout.addWidget(self.refresh_monitors_button)
        form.addRow(self.monitor_target_label, self.monitor_target_row)

        self.window_options_row = QWidget(self)
        window_options_layout = QHBoxLayout(self.window_options_row)
        window_options_layout.setContentsMargins(0, 0, 0, 0)
        self.window_cursor_checkbox = QCheckBox(
            self.tr("Захватывать курсор"),
            self.window_options_row,
        )
        self.window_cursor_checkbox.setChecked(True)
        window_options_layout.addWidget(self.window_cursor_checkbox)
        window_options_layout.addStretch(1)
        form.addRow(self.window_options_row)

        self.target_status_label = QLabel(self)
        self.target_status_label.setWordWrap(True)
        self.target_status_label.setStyleSheet("color: palette(highlight);")
        form.addRow(self.target_status_label)

        layout.addStretch(1)
        self._apply_tooltips()
        self.scope_combo.currentIndexChanged.connect(self._on_scope_changed)
        self.window_catalogue = WindowTargetCatalogue(self, session=window_session)
        self.window_catalogue.changed.connect(self._render_windows)
        self.window_catalogue.selection_changed.connect(self._window_selected)
        self.window_combo.setObjectName("captureSettingsWindowCombo")
        self.refresh_windows_button.setObjectName("refreshCaptureSettingsWindows")
        self.window_combo.currentIndexChanged.connect(self._on_window_changed)
        self.monitor_combo.currentIndexChanged.connect(self._emit_settings)
        self.window_cursor_checkbox.toggled.connect(self._emit_settings)
        self.refresh_windows_button.clicked.connect(self.refresh_windows)
        self.refresh_monitors_button.clicked.connect(self.refresh_monitors)
        self._set_empty_window_target()
        self._set_empty_monitor_target()
        self._apply_platform_availability()
        self._sync_target_controls()

    def _apply_platform_availability(self) -> None:
        available = supports_screen_capture()
        reason = screen_capture_unavailable_message()
        self.setEnabled(available)
        self.setToolTip("" if available else reason)
        for index in range(self.scope_combo.count()):
            enabled = capture_scope_supported(self.scope_combo.itemData(index))
            set_combo_item_enabled(self.scope_combo, index, enabled)
            self.scope_combo.setItemData(
                index,
                "" if enabled else self.tr("Этот режим захвата недоступен на этой платформе"),
                Qt.ItemDataRole.ToolTipRole,
            )
        self.refresh_windows_button.setEnabled(supports_window_capture())
        self.window_target_row.setEnabled(supports_window_capture())
        self.window_options_row.setEnabled(supports_window_capture())
        if not available:
            self.scope_combo.setToolTip(reason)

    def _apply_tooltips(self) -> None:
        self.scope_combo.setToolTip(
            self.tr(
                "Выберите область screen capture. Выбранная область повторяет рамку селектора; активный монитор "
                "и активное окно задают политику для автоматического выбора области. "
                "Выбранное окно и выбранный монитор используют явно сохраненную цель."
            )
        )
        self.window_combo.setToolTip(
            self.tr(
                "Выберите окно для текущего сеанса. После перезапуска или потери окна "
                "сохранённая подсказка потребует нового выбора."
            )
        )
        self.monitor_combo.setToolTip(
            self.tr(
                "Выберите монитор из списка. Отсутствующий монитор "
                "не заменяется другим автоматически."
            )
        )
        self.window_cursor_checkbox.setToolTip(
            self.tr("Добавлять указатель мыши в кадры выбранного окна.")
        )

    def get_settings(self) -> CaptureScopeSettings:
        monitor_target = self.monitor_combo.currentData()
        if not isinstance(monitor_target, dict):
            monitor_target = {}
        return CaptureScopeSettings(
            mode=str(self.scope_combo.currentData() or "selected_region"),
            window_hint=self._settings.window_hint,
            monitor_device_name=str(monitor_target.get("device_name") or ""),
            window_capture_cursor=self.window_cursor_checkbox.isChecked(),
        )

    def set_settings(self, settings: CaptureScopeSettings) -> None:
        self._updating_ui = True
        self._window_draft = _NO_WINDOW_DRAFT
        self._window_draft_revision = None
        self._settings = replace(settings)
        try:
            self._clear_target_status()
            index = self.scope_combo.findData(settings.mode)
            self.scope_combo.setCurrentIndex(max(0, index))
            self._set_window_target(settings)
            self._set_monitor_target(settings)
            self.window_cursor_checkbox.setChecked(settings.window_capture_cursor)
            self._sync_target_controls()
        finally:
            self._updating_ui = False

    def set_window_capture_session(self, session) -> None:
        if session is not self.window_catalogue.session:
            self._window_draft = _NO_WINDOW_DRAFT
            self._window_draft_revision = None
        self.window_catalogue.set_session(session)

    def refresh_windows(self) -> None:
        if supports_window_capture():
            self.window_catalogue.refresh()

    def _on_window_changed(self) -> None:
        if self._updating_ui:
            return
        data = self.window_combo.currentData()
        if data is None or isinstance(data, WindowInfo):
            if self.transactional:
                session = self.window_catalogue.session
                if session is None:
                    return
                state = session.snapshot()
                self._window_draft = data
                self._window_draft_revision = state["epoch"], state["selection_revision"]
                self._settings = replace(self._settings, window_hint=data.hint if data else None)
                self._render_windows()
                self._emit_settings()
                return
            self.window_catalogue.choose(data)

    def window_choice_to_apply(self):
        """Validate a transaction's observation before any model changes."""
        if self._window_draft is _NO_WINDOW_DRAFT or self.get_settings().mode != "selected_window":
            return False, None
        session = self.window_catalogue.session
        state = session.snapshot() if session is not None else {}
        if not self._window_draft_current(state):
            raise CaptureTargetUnavailableError(self.tr("Выбор окна изменился. Обновите список и выберите окно заново."))
        return True, self._window_draft

    def _window_draft_current(self, state):
        return (state.get("state") == "active"
                and self._window_draft_revision == (state.get("epoch"), state.get("selection_revision"))
                and self.window_catalogue.observation_epoch(self._window_draft) == state.get("epoch"))

    def apply_window_choice(self, window) -> None:
        self._window_draft = _NO_WINDOW_DRAFT
        self._window_draft_revision = None
        self.window_catalogue.choose(window)

    def _window_selected(self, window) -> None:
        self.window_selection_confirmed.emit(window)
        self._settings = replace(self._settings, window_hint=window.hint if window else None)
        self._render_windows()
        if not self.transactional:
            self._emit_settings()

    def _render_windows(self) -> None:
        was_updating, self._updating_ui = self._updating_ui, True
        try:
            self._set_empty_window_target()
            session = self.window_catalogue.session
            stale_draft = (self._window_draft is not _NO_WINDOW_DRAFT
                           and not self._window_draft_current(session.snapshot() if session else {}))
            selected = (self._window_draft if self._window_draft is not _NO_WINDOW_DRAFT
                        else self.window_catalogue.pending_window or self.window_catalogue.selected_window)
            if stale_draft:
                selected = None
            selected_index = -1
            for window in self.window_catalogue.windows:
                self.window_combo.addItem(
                    self.tr("{title} | {provider} | PID {process_id}").format(
                        title=window.title or self.tr("Окно без заголовка"),
                        provider=window.reference.provider, process_id=window.process_id,
                    ), window,
                )
                if selected is not None and selected.reference == window.reference:
                    selected_index = self.window_combo.count() - 1
            if selected is not None and selected_index < 0:
                self.window_combo.addItem(selected.title, selected)
                selected_index = self.window_combo.count() - 1
            if selected_index >= 0:
                self.window_combo.setCurrentIndex(selected_index)
            elif self._settings.window_hint is not None:
                self.window_combo.addItem(
                    self.tr("{title} (требуется выбор окна)").format(title=self._settings.window_hint.title),
                    {"window_hint": self._settings.window_hint.to_dict()},
                )
                self.window_combo.setCurrentIndex(self.window_combo.count() - 1)
            if stale_draft:
                self._show_target_status(self.tr("Выбор окна изменился. Обновите список и выберите окно заново."))
            elif self.window_catalogue.loading:
                self._show_target_status(self.tr("Получение списка окон…"))
            elif self.window_catalogue.error:
                self._show_target_status(self.tr("Не удалось выбрать окно: {error}").format(error=self.window_catalogue.error))
            elif selected is None and self._settings.window_hint is not None:
                self._show_target_status(self.tr("Сохранена подсказка окна. Выберите окно заново."))
            else:
                self._clear_target_status()
        finally:
            self._updating_ui = was_updating

    def refresh_monitors(self) -> None:
        if not supports_screen_capture():
            return
        current = self.get_settings()
        self._updating_ui = True
        try:
            self._set_empty_monitor_target()
            monitors = enumerate_monitors()
            target_missing = False
            for monitor in monitors:
                rect = monitor.rect
                primary = self.tr(" (основной)") if monitor.primary else ""
                label = self.tr(
                    "{device}: {width}x{height} @ ({left}, {top}){primary}"
                ).format(
                    device=monitor.device_name,
                    width=rect.width,
                    height=rect.height,
                    left=rect.left,
                    top=rect.top,
                    primary=primary,
                )
                self.monitor_combo.addItem(
                    label,
                    {"device_name": monitor.device_name},
                )
            if current.monitor_device_name:
                index = self._find_monitor_index(current.monitor_device_name)
                if index >= 0:
                    self.monitor_combo.setCurrentIndex(index)
                else:
                    target_missing = True
                    self._append_unavailable_monitor(current.monitor_device_name)
            if not monitors and not target_missing:
                self._show_target_status(self.tr("Подключенные мониторы не найдены."))
            elif not target_missing:
                self._clear_target_status()
        except Exception as exc:
            logger.exception("Failed to enumerate capture monitors")
            self._set_monitor_target(current)
            self._show_target_status(
                self.tr("Не удалось получить список мониторов: {error}").format(
                    error=exc
                )
            )
        finally:
            self._updating_ui = False
        self._emit_settings()

    def _set_empty_window_target(self) -> None:
        self.window_combo.clear()
        self.window_combo.addItem(self.tr("Окно не выбрано"), None)

    def _set_empty_monitor_target(self) -> None:
        self.monitor_combo.clear()
        self.monitor_combo.addItem(self.tr("Монитор не выбран"), None)

    def _set_window_target(self, settings: CaptureScopeSettings) -> None:
        self._render_windows()

    def _set_monitor_target(self, settings: CaptureScopeSettings) -> None:
        self._set_empty_monitor_target()
        if settings.monitor_device_name:
            self.monitor_combo.addItem(
                settings.monitor_device_name,
                {"device_name": settings.monitor_device_name},
            )
            self.monitor_combo.setCurrentIndex(1)

    def _append_unavailable_monitor(self, device_name: str) -> None:
        self.monitor_combo.addItem(
            self.tr("{device} (недоступен)").format(device=device_name),
            {"device_name": device_name},
        )
        self.monitor_combo.setCurrentIndex(self.monitor_combo.count() - 1)
        self._show_target_status(
            self.tr("Сохраненный монитор недоступен. Выберите монитор заново.")
        )

    def _find_monitor_index(self, device_name: str) -> int:
        normalized = device_name.casefold()
        for index in range(self.monitor_combo.count()):
            data = self.monitor_combo.itemData(index)
            if (
                isinstance(data, dict)
                and str(data.get("device_name") or "").casefold() == normalized
            ):
                return index
        return -1

    def _on_scope_changed(self) -> None:
        self._sync_target_controls()
        self._emit_settings()

    def _sync_target_controls(self) -> None:
        mode = str(self.scope_combo.currentData() or "selected_region")
        window_visible = mode == "selected_window"
        monitor_visible = mode == "selected_monitor"
        window_options_visible = mode in {
            "selected_window",
            "follow_active_window",
        }
        self.window_target_label.setVisible(window_visible)
        self.window_target_row.setVisible(window_visible)
        self.monitor_target_label.setVisible(monitor_visible)
        self.monitor_target_row.setVisible(monitor_visible)
        self.window_options_row.setVisible(window_options_visible)
        self.target_status_label.setVisible(
            bool(self.target_status_label.text())
            and (window_visible or monitor_visible)
        )

    def _show_target_status(self, message: str) -> None:
        self.target_status_label.setText(message)
        self._sync_target_controls()

    def _clear_target_status(self) -> None:
        self.target_status_label.clear()
        self._sync_target_controls()

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self._settings = self.get_settings()
        self.settings_changed.emit(self._settings.to_dict())


class AutomationContextSettingsWidget(QWidget):
    """Settings form for automation-context artifact exports."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None, *, settings_manager=None):
        super().__init__(parent)
        self._updating_ui = False
        self._settings_manager = settings_manager
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)

        self.enabled_checkbox = QCheckBox(self.tr("Писать automation_context"))
        self.capture_windows_ui_checkbox = QCheckBox(self)
        self.capture_windows_ui_checkbox.setObjectName("captureWindowsUiCheckbox")
        self.raw_events_checkbox = QCheckBox(self.tr("Писать raw events"))
        self.agent_context_checkbox = QCheckBox(self.tr("Писать agent/context.json"))

        self.agent_export_mode_combo = QComboBox(self)
        self.agent_export_mode_combo.addItem(self.tr("Отключить agent export"), "disabled")
        self.agent_export_mode_combo.addItem(self.tr("С фильтрацией"), "redacted")
        self.agent_export_mode_combo.addItem(self.tr("Без фильтрации"), "unfiltered")

        form.addRow(self.enabled_checkbox)
        form.addRow(self.capture_windows_ui_checkbox)
        form.addRow(self.raw_events_checkbox)
        form.addRow(self.agent_context_checkbox)
        form.addRow(self.tr("Agent export:"), self.agent_export_mode_combo)
        layout.addStretch(1)

        self._apply_tooltips()
        self._connect_signals()
        self.refresh_windows_ui_mode_gate()

    def _apply_tooltips(self) -> None:
        self.capture_windows_ui_checkbox.setText(
            self.tr("Записывать контекст Windows UI")
        )
        self.capture_windows_ui_checkbox.setToolTip(
            self.tr(
                "Сохраняет цель действия и ограниченный путь предков Windows UI. "
                "Может содержать подписи интерфейса; запись локальная, экспорт для "
                "агента настраивается отдельно. Применяется к следующей записи."
            )
        )
        self.enabled_checkbox.setToolTip(
            self.tr(
                "Включает экспорт automation_context рядом с записью: события, кадры и производные данные для анализа."
            )
        )
        self.raw_events_checkbox.setToolTip(
            self.tr(
                "Сохранять raw-события ввода и захвата в служебную папку raw для диагностики и воспроизводимости."
            )
        )
        self.agent_context_checkbox.setToolTip(
            self.tr(
                "Создавать agent/context.json — компактный контекст для ИИ-агента на основе action trace."
            )
        )
        self.agent_export_mode_combo.setToolTip(
            self.tr(
                "Agent export по умолчанию отключён. «С фильтрацией» применяет privacy-политику перед записью agent/context.json; режим без фильтрации требует явного выбора."
            )
        )

    def _connect_signals(self) -> None:
        for checkbox in (
            self.enabled_checkbox,
            self.capture_windows_ui_checkbox,
            self.raw_events_checkbox,
            self.agent_context_checkbox,
        ):
            checkbox.toggled.connect(self._emit_settings)
        self.agent_export_mode_combo.currentIndexChanged.connect(self._emit_settings)

    def get_settings(self) -> AutomationContextSettings:
        return AutomationContextSettings(
            enabled=self.enabled_checkbox.isChecked(),
            capture_windows_ui=self.capture_windows_ui_checkbox.isChecked(),
            write_raw_events=self.raw_events_checkbox.isChecked(),
            write_agent_context=self.agent_context_checkbox.isChecked(),
            agent_export_mode=str(
                self.agent_export_mode_combo.currentData() or "disabled"
            ),
        )

    def set_settings(self, settings: AutomationContextSettings) -> None:
        self._updating_ui = True
        try:
            self.enabled_checkbox.setChecked(settings.enabled)
            self.capture_windows_ui_checkbox.setChecked(settings.capture_windows_ui)
            self.raw_events_checkbox.setChecked(settings.write_raw_events)
            self.agent_context_checkbox.setChecked(settings.write_agent_context)
            index = self.agent_export_mode_combo.findData(settings.agent_export_mode)
            self.agent_export_mode_combo.setCurrentIndex(max(0, index))
        finally:
            self._updating_ui = False

    def refresh_windows_ui_mode_gate(self) -> bool:
        allowed = selector_capability_allowed_for_owner(
            SimpleNamespace(settings_manager=self._settings_manager),
            SelectorCapability.WINDOWS_UI_AUTOMATION,
            context="AutomationContextSettingsWidget.windows_ui",
        )
        self.capture_windows_ui_checkbox.setVisible(allowed)
        available = allowed and supports_action_recording()
        self.capture_windows_ui_checkbox.setEnabled(available)
        return available

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._apply_tooltips()


class ActionTimelineSettingsWidget(QWidget):
    """Settings form for action-sequence timeline overlays."""

    settings_changed = Signal(dict)
    storage_settings_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)

        self.show_track_checkbox = QCheckBox(self)
        self.show_derived_before_checkbox = QCheckBox(self)
        self.show_quality_warnings_checkbox = QCheckBox(self)
        self.reorder_on_grouping_checkbox = QCheckBox(self)
        self.reorder_on_grouping_checkbox.setObjectName("timelineReorderOnGroupingCheckbox")
        self.bound_data_policy_label = QLabel(self)
        self.bound_data_policy_combo = QComboBox(self)
        self.reset_bound_data_policy_button = QPushButton(self)
        self._populate_bound_data_policy_combo()
        form.addRow(self.show_track_checkbox)
        form.addRow(self.show_derived_before_checkbox)
        form.addRow(self.show_quality_warnings_checkbox)
        form.addRow(self.reorder_on_grouping_checkbox)
        form.addRow(self.bound_data_policy_label, self.bound_data_policy_combo)
        form.addRow("", self.reset_bound_data_policy_button)
        # Where timeline frames go when they age: the project storage page of the settings window.
        self.storage_settings_button = QPushButton(self)
        self.storage_settings_button.setObjectName("timelineProjectStorageLink")
        self.storage_settings_button.setFlat(True)
        self.storage_settings_button.clicked.connect(self.storage_settings_requested.emit)
        form.addRow("", self.storage_settings_button)
        layout.addStretch(1)

        self._retranslate_ui()
        for checkbox in (
            self.show_track_checkbox,
            self.show_derived_before_checkbox,
            self.show_quality_warnings_checkbox,
            self.reorder_on_grouping_checkbox,
        ):
            checkbox.toggled.connect(self._emit_settings)
        self.bound_data_policy_combo.currentIndexChanged.connect(self._emit_settings)
        self.reset_bound_data_policy_button.clicked.connect(
            self._reset_bound_data_policy
        )

    def _retranslate_ui(self) -> None:
        self.show_track_checkbox.setText(self.tr("Показывать дорожку действий"))
        self.show_derived_before_checkbox.setText(
            self.tr("Показывать переиспользованные before")
        )
        self.show_quality_warnings_checkbox.setText(
            self.tr("Подсвечивать предупреждения качества")
        )
        self.reorder_on_grouping_checkbox.setText(
            self.tr("Переставлять кадры при группировке")
        )
        self.bound_data_policy_label.setText(self.tr("Данные при удалении кадров"))
        self.reset_bound_data_policy_button.setText(self.tr("Снова показывать диалог"))
        self.storage_settings_button.setText(self.tr("Хранилище проектов: место на диске и старые кадры…"))
        self.storage_settings_button.setToolTip(self.tr(
            "Открыть настройки хранилища: какие кадры и сколько хранятся, корзина проектов. "
            "Кадры, которые использует таймлайн, очистка не трогает."))
        policy = self.bound_data_policy_combo.currentData()
        self.bound_data_policy_combo.blockSignals(True)
        try:
            self._populate_bound_data_policy_combo()
            self.bound_data_policy_combo.setCurrentIndex(
                max(0, self.bound_data_policy_combo.findData(policy))
            )
        finally:
            self.bound_data_policy_combo.blockSignals(False)
        self._apply_tooltips()

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self._retranslate_ui()

    def _populate_bound_data_policy_combo(self) -> None:
        self.bound_data_policy_combo.clear()
        self.bound_data_policy_combo.addItem(
            self.tr("Спрашивать при каждом конфликте"),
            FRAME_BOUND_DELETE_POLICY_ASK,
        )
        self.bound_data_policy_combo.addItem(
            self.tr("Удалять данные удаляемых кадров"),
            FRAME_BOUND_DELETE_POLICY_DELETE,
        )
        self.bound_data_policy_combo.addItem(
            self.tr("Оставлять без привязки к кадру"),
            FRAME_BOUND_DELETE_POLICY_DETACH,
        )
        self.bound_data_policy_combo.addItem(
            self.tr("Оставлять старую невалидную привязку"),
            FRAME_BOUND_DELETE_POLICY_KEEP_INVALID,
        )

    def _apply_tooltips(self) -> None:
        self.show_track_checkbox.setToolTip(
            self.tr(
                "Показывать отдельную дорожку action sequence на timeline, чтобы видеть действия поверх кадров."
            )
        )
        self.show_derived_before_checkbox.setToolTip(
            self.tr(
                "Отображать before-кадры, которые были не сняты заново, а выведены из previous after или ring buffer."
            )
        )
        self.show_quality_warnings_checkbox.setToolTip(
            self.tr(
                "Подсвечивать кадры с предупреждениями качества: устаревший before, пропущенные события или fallback input provider."
            )
        )
        self.reorder_on_grouping_checkbox.setToolTip(
            self.tr(
                "При изменении клипов разделов ставить клипы каждой группы подряд в порядке групп; клипы без группы идут следом."
            )
        )
        self.bound_data_policy_combo.setToolTip(
            self.tr(
                "Что делать с action/CV данными, которые привязаны к кадрам внутри удаляемого диапазона."
            )
        )
        self.reset_bound_data_policy_button.setToolTip(
            self.tr(
                "Сбросить автоприменение и снова показывать диалог при следующем конфликте."
            )
        )

    def get_settings(self) -> ActionTimelineSettings:
        return ActionTimelineSettings(
            show_action_track=self.show_track_checkbox.isChecked(),
            show_derived_before=self.show_derived_before_checkbox.isChecked(),
            show_quality_warnings=self.show_quality_warnings_checkbox.isChecked(),
            reorder_on_grouping=self.reorder_on_grouping_checkbox.isChecked(),
            bound_data_delete_policy=str(
                self.bound_data_policy_combo.currentData()
                or FRAME_BOUND_DELETE_POLICY_ASK
            ),
        )

    def set_settings(self, settings: ActionTimelineSettings) -> None:
        self._updating_ui = True
        try:
            self.show_track_checkbox.setChecked(settings.show_action_track)
            self.show_derived_before_checkbox.setChecked(settings.show_derived_before)
            self.show_quality_warnings_checkbox.setChecked(
                settings.show_quality_warnings
            )
            self.reorder_on_grouping_checkbox.setChecked(settings.reorder_on_grouping)
            policy = str(
                getattr(settings, "bound_data_delete_policy", "")
                or FRAME_BOUND_DELETE_POLICY_ASK
            )
            index = self.bound_data_policy_combo.findData(policy)
            self.bound_data_policy_combo.setCurrentIndex(max(0, index))
        finally:
            self._updating_ui = False

    def _reset_bound_data_policy(self) -> None:
        index = self.bound_data_policy_combo.findData(FRAME_BOUND_DELETE_POLICY_ASK)
        self.bound_data_policy_combo.setCurrentIndex(max(0, index))
        self._emit_settings()

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))


class InputDiagnosticsSettingsWidget(QWidget):
    """Settings form for input diagnostics and fallback policy."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)

        self.show_stream_warnings_checkbox = QCheckBox(
            self.tr("Показывать предупреждения input stream")
        )
        self.save_diagnostics_checkbox = QCheckBox(
            self.tr("Сохранять diagnostics в manifest")
        )

        self.provider_fallback_combo = QComboBox(self)
        self.provider_fallback_combo.addItem(self.tr("Без fallback"), "disabled")
        self.provider_fallback_combo.addItem(self.tr("Автоматический fallback"), "auto")

        form.addRow(self.show_stream_warnings_checkbox)
        form.addRow(self.save_diagnostics_checkbox)
        form.addRow(self.tr("Fallback provider:"), self.provider_fallback_combo)
        layout.addStretch(1)

        self._apply_tooltips()
        self.show_stream_warnings_checkbox.toggled.connect(self._emit_settings)
        self.save_diagnostics_checkbox.toggled.connect(self._emit_settings)
        self.provider_fallback_combo.currentIndexChanged.connect(self._emit_settings)

    def _apply_tooltips(self) -> None:
        self.show_stream_warnings_checkbox.setToolTip(
            self.tr(
                "Показывать предупреждения, если поток событий ввода отстает, теряет события или переключился на fallback."
            )
        )
        self.save_diagnostics_checkbox.setToolTip(
            self.tr(
                "Записывать состояние input stream в manifest, чтобы позже понять provider, задержки и drop reasons."
            )
        )
        self.provider_fallback_combo.setToolTip(
            self.tr(
                "Что делать, если выбранный provider ввода недоступен. Auto пробует безопасный fallback, disabled оставляет ошибку явной."
            )
        )

    def get_settings(self) -> InputDiagnosticsSettings:
        return InputDiagnosticsSettings(
            show_stream_warnings=self.show_stream_warnings_checkbox.isChecked(),
            save_diagnostics_in_manifest=self.save_diagnostics_checkbox.isChecked(),
            provider_fallback=str(
                self.provider_fallback_combo.currentData() or "disabled"
            ),
        )

    def set_settings(self, settings: InputDiagnosticsSettings) -> None:
        self._updating_ui = True
        try:
            self.show_stream_warnings_checkbox.setChecked(
                settings.show_stream_warnings
            )
            self.save_diagnostics_checkbox.setChecked(
                settings.save_diagnostics_in_manifest
            )
            index = self.provider_fallback_combo.findData(settings.provider_fallback)
            self.provider_fallback_combo.setCurrentIndex(max(0, index))
        finally:
            self._updating_ui = False

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))


class UserActionSettingsWidget(QWidget):
    """Settings form for legacy user-action documents and input provider."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)

        self.enabled_checkbox = QCheckBox(self.tr("Записывать действия пользователя"))
        self.summary_checkbox = QCheckBox(self.tr("Упрощенный JSON"))
        self.full_checkbox = QCheckBox(self.tr("Полный JSON"))
        self.mouse_moves_checkbox = QCheckBox(self.tr("Mouse moves в полном JSON"))

        self.poll_interval_spin = QSpinBox(self)
        # No owner maximum; keep the native QSpinBox integer ceiling.
        self.poll_interval_spin.setRange(5, 2**31 - 1)
        self.poll_interval_spin.setSuffix(self.tr(" мс"))

        self.provider_combo = QComboBox(self)
        self.provider_combo.addItem(self.tr("Provider не выбран"), "disabled")
        self.provider_combo.addItem(self.tr("Low-level hooks"), "ll_hooks")
        self.provider_combo.addItem(self.tr("Raw Input"), "raw_input")
        self.provider_combo.addItem(self.tr("Polling fallback"), "polling")

        form.addRow(self.enabled_checkbox)
        form.addRow(self.summary_checkbox)
        form.addRow(self.full_checkbox)
        form.addRow(self.mouse_moves_checkbox)
        form.addRow(self.tr("Polling interval:"), self.poll_interval_spin)
        form.addRow(self.tr("Provider:"), self.provider_combo)
        layout.addStretch(1)

        self._apply_tooltips()
        self._connect_signals()

    def _apply_tooltips(self) -> None:
        self.enabled_checkbox.setToolTip(
            self.tr(
                "Вести отдельный журнал действий пользователя рядом с записью. Используется для trace и диагностики."
            )
        )
        self.summary_checkbox.setToolTip(
            self.tr(
                "Сохранять краткий JSON с основными действиями без подробного потока низкоуровневых событий."
            )
        )
        self.full_checkbox.setToolTip(
            self.tr(
                "Сохранять полный JSON событий. Полезно для отладки, но файл будет заметно больше."
            )
        )
        self.mouse_moves_checkbox.setToolTip(
            self.tr(
                "Включать mouse move события в полный JSON. Обычно нужно только для диагностики точного движения указателя."
            )
        )
        self.poll_interval_spin.setToolTip(
            self.tr(
                "Интервал опроса очереди событий для fallback-провайдеров. Меньше значение снижает задержку, но повышает нагрузку."
            )
        )
        self.provider_combo.setToolTip(
            self.tr(
                "Источник событий ввода. Low-level hooks дают низкую задержку на Windows, Raw Input полезен для устройств, Polling — запасной режим."
            )
        )

    def _connect_signals(self) -> None:
        for checkbox in (
            self.enabled_checkbox,
            self.summary_checkbox,
            self.full_checkbox,
            self.mouse_moves_checkbox,
        ):
            checkbox.toggled.connect(self._emit_settings)
        self.poll_interval_spin.valueChanged.connect(self._emit_settings)
        self.provider_combo.currentIndexChanged.connect(self._emit_settings)

    def get_settings(self) -> UserActionLoggingSettings:
        return UserActionLoggingSettings(
            enabled=self.enabled_checkbox.isChecked(),
            summary_document=self.summary_checkbox.isChecked(),
            full_document=self.full_checkbox.isChecked(),
            mouse_moves_in_full_document=self.mouse_moves_checkbox.isChecked(),
            poll_interval_ms=self.poll_interval_spin.value(),
            provider=str(self.provider_combo.currentData() or "disabled"),
        )

    def set_settings(self, settings: UserActionLoggingSettings) -> None:
        self._updating_ui = True
        try:
            self.enabled_checkbox.setChecked(settings.enabled)
            self.summary_checkbox.setChecked(settings.summary_document)
            self.full_checkbox.setChecked(settings.full_document)
            self.mouse_moves_checkbox.setChecked(
                settings.mouse_moves_in_full_document
            )
            self.poll_interval_spin.setValue(settings.poll_interval_ms)
            provider_index = self.provider_combo.findData(settings.provider)
            self.provider_combo.setCurrentIndex(max(0, provider_index))
        finally:
            self._updating_ui = False

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))


class ActionCvConsumerSettingsWidget(QWidget):
    """Settings form for post-recording action CV labeling."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None, *, settings_manager=None):
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._updating_ui = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        group = QGroupBox(self.tr("Разметка при помощи VLM"), self)
        form = QFormLayout(group)

        self.delegate_checkbox = QCheckBox(self.tr("Делегировать разметку VLM"))
        self.auto_run_checkbox = QCheckBox(self.tr("Запускать после остановки записи"))
        self.cache_checkbox = QCheckBox(self.tr("Кэшировать ответы VLM на диске"))
        self.execute_plans_checkbox = QCheckBox(self.tr("Выполнять CV-планы VLM"))
        self.future_search_checkbox = QCheckBox(
            self.tr("Просить рекомендацию для будущего поиска")
        )
        self.alternative_methods_checkbox = QCheckBox(
            self.tr("Просить альтернативные методы")
        )
        self.require_review_checkbox = QCheckBox(self.tr("Всегда требовать review"))

        self.method_catalog_combo = QComboBox(self)
        self.method_catalog_combo.addItem(self.tr("Безопасные локальные методы"), "safe_local")
        self.method_catalog_combo.addItem(self.tr("Все pipeline-методы"), "all_pipeline")

        self.response_contract_combo = QComboBox(self)
        self.response_contract_combo.addItem(
            self.tr("Объект и будущий поиск"),
            "object_descriptor",
        )
        self.response_contract_combo.addItem(self.tr("CV-план"), "cv_plan")
        self.response_contract_combo.addItem(
            self.tr("Объект + CV-план"),
            "hybrid_plan_and_descriptor",
        )

        self.image_privacy_combo = QComboBox(self)
        self.image_privacy_combo.addItem(self.tr("Блокировать без redaction"), "block_unredacted")
        self.image_privacy_combo.addItem(self.tr("Только ROI после redaction"), "roi_only")
        self.image_privacy_combo.addItem(self.tr("Разрешить без redaction"), "allow_unredacted")

        self.cv_model_selector = CvLlmModelSelector(
            self,
            settings_manager=self._settings_manager,
        )

        self.descriptor_detail_combo = QComboBox(self)
        self.descriptor_detail_combo.addItem(self.tr("Кратко"), "compact")
        self.descriptor_detail_combo.addItem(self.tr("Обычно"), "normal")
        self.descriptor_detail_combo.addItem(self.tr("Подробно"), "verbose")

        self.max_images_spin = QSpinBox(self)
        self.max_images_spin.setRange(1, 10)
        self.retry_count_spin = QSpinBox(self)
        self.retry_count_spin.setRange(0, 5)
        self.roi_hint_size_spin = QSpinBox(self)
        self.roi_hint_size_spin.setRange(32, 1024)
        self.roi_hint_size_spin.setSingleStep(16)
        self.redaction_padding_spin = QSpinBox(self)
        self.redaction_padding_spin.setRange(0, 512)
        self.redaction_padding_spin.setSingleStep(4)

        form.addRow(self.delegate_checkbox)
        form.addRow(self.auto_run_checkbox)
        form.addRow(self.cache_checkbox)
        form.addRow(self.execute_plans_checkbox)
        form.addRow(self.future_search_checkbox)
        form.addRow(self.alternative_methods_checkbox)
        form.addRow(self.require_review_checkbox)
        form.addRow(self.tr("CV-модель VLM:"), self.cv_model_selector)
        form.addRow(self.tr("Контракт ответа:"), self.response_contract_combo)
        form.addRow(self.tr("Каталог методов:"), self.method_catalog_combo)
        form.addRow(self.tr("Изображения для VLM:"), self.image_privacy_combo)
        form.addRow(self.tr("Детальность описания:"), self.descriptor_detail_combo)
        form.addRow(self.tr("Кадров на действие:"), self.max_images_spin)
        form.addRow(self.tr("Повторов при ошибке:"), self.retry_count_spin)
        form.addRow(self.tr("Размер ROI hint:"), self.roi_hint_size_spin)
        form.addRow(self.tr("Padding redaction:"), self.redaction_padding_spin)
        layout.addWidget(group)
        layout.addStretch(1)

        self._apply_tooltips()
        self._connect_signals()

    def _apply_tooltips(self) -> None:
        self.delegate_checkbox.setToolTip(
            self.tr(
                "Включает batch-разметку действий через VLM после записи action sequence. "
                "Работает только для источника «Экран» и записей с action-кадрами."
            )
        )
        self.auto_run_checkbox.setToolTip(
            self.tr(
                "Если включено, consumer можно запускать автоматически после stop recording. "
                "Реальный provider adapter подключается отдельным слоем."
            )
        )
        self.cache_checkbox.setToolTip(
            self.tr(
                "Сохранять валидные ответы VLM в action_cv/llm/responses/cache с учетом prompt, "
                "catalog profile, privacy policy и content hash изображений."
            )
        )
        self.execute_plans_checkbox.setToolTip(
            self.tr(
                "Если включено, разобранный CV-план сразу выполняется runtime. "
                "В режиме «Объект и будущий поиск» выполнение принудительно отключается."
            )
        )
        self.future_search_checkbox.setToolTip(
            self.tr(
                "Просить VLM явно вернуть, каким методом и с какими параметрами лучше искать "
                "тот же объект в будущих кадрах."
            )
        )
        self.alternative_methods_checkbox.setToolTip(
            self.tr(
                "Просить несколько запасных методов с параметрами, чтобы сравнивать гипотезы "
                "в debug view и будущих экспериментах."
            )
        )
        self.require_review_checkbox.setToolTip(
            self.tr(
                "Помечать VLM-результаты как требующие просмотра человеком, даже если confidence высокий."
            )
        )
        self.response_contract_combo.setToolTip(
            self.tr(
                "Что должна вернуть VLM: только описание объекта и рекомендацию поиска, "
                "исполняемый CV-план или оба варианта сразу."
            )
        )
        self.cv_model_selector.setToolTip(
            self.tr(
                "Используется общая CV-модель для изображений. Здесь она работает как VLM: "
                "получает кадры действий и возвращает описание объекта или CV-план."
            )
        )
        self.method_catalog_combo.setToolTip(
            self.tr(
                "Safe local отдает VLM только быстрые локальные методы без point-prompt/model-heavy шагов. "
                "All pipeline предназначен для диагностики и будущих capability flags."
            )
        )
        self.image_privacy_combo.setToolTip(
            self.tr(
                "Политика подготовки изображений перед VLM. По умолчанию отправка блокируется, "
                "если redaction не подтверждён явно."
            )
        )
        self.max_images_spin.setToolTip(
            self.tr(
                "Сколько кадров одного действия передавать в request: обычно action, after и before."
            )
        )
        self.retry_count_spin.setToolTip(
            self.tr("Сколько раз повторять VLM-вызов после временной ошибки клиента.")
        )
        self.roi_hint_size_spin.setToolTip(
            self.tr(
                "Размер квадратного ROI вокруг точки действия, который передается VLM как подсказка."
            )
        )
        self.redaction_padding_spin.setToolTip(
            self.tr(
                "Сколько пикселей оставить вокруг ROI при подготовке приватного изображения для VLM."
            )
        )
        self.descriptor_detail_combo.setToolTip(
            self.tr(
                "Насколько подробно VLM должна описывать объект, его размеры, признаки и параметры поиска."
            )
        )

    def _connect_signals(self) -> None:
        for checkbox in (
            self.delegate_checkbox,
            self.auto_run_checkbox,
            self.cache_checkbox,
            self.execute_plans_checkbox,
            self.future_search_checkbox,
            self.alternative_methods_checkbox,
            self.require_review_checkbox,
        ):
            checkbox.toggled.connect(self._emit_settings)
        self.response_contract_combo.currentIndexChanged.connect(
            self._sync_contract_dependent_controls
        )
        self.response_contract_combo.currentIndexChanged.connect(self._emit_settings)
        self.method_catalog_combo.currentIndexChanged.connect(self._emit_settings)
        self.image_privacy_combo.currentIndexChanged.connect(self._emit_settings)
        self.descriptor_detail_combo.currentIndexChanged.connect(self._emit_settings)
        self.max_images_spin.valueChanged.connect(self._emit_settings)
        self.retry_count_spin.valueChanged.connect(self._emit_settings)
        self.roi_hint_size_spin.valueChanged.connect(self._emit_settings)
        self.redaction_padding_spin.valueChanged.connect(self._emit_settings)
        self.cv_model_selector.selection_changed.connect(
            lambda *_args: self._emit_settings()
        )

    def set_settings_manager(self, settings_manager) -> None:
        self._settings_manager = settings_manager
        self.cv_model_selector.set_settings_manager(settings_manager)

    def get_settings(self) -> ActionCvConsumerSettings:
        return ActionCvConsumerSettings(
            delegate_labeling_llm=self.delegate_checkbox.isChecked(),
            auto_run_on_recording_stop=self.auto_run_checkbox.isChecked(),
            cache_llm_responses_on_disk=self.cache_checkbox.isChecked(),
            execute_llm_plans=self.execute_plans_checkbox.isChecked(),
            include_future_search_recommendation=self.future_search_checkbox.isChecked(),
            include_alternative_methods=self.alternative_methods_checkbox.isChecked(),
            require_review_default=self.require_review_checkbox.isChecked(),
            method_catalog_profile=str(
                self.method_catalog_combo.currentData() or "safe_local"
            ),
            llm_response_contract=str(
                self.response_contract_combo.currentData() or "object_descriptor"
            ),
            image_privacy_mode=str(
                self.image_privacy_combo.currentData() or "block_unredacted"
            ),
            descriptor_detail_level=str(
                self.descriptor_detail_combo.currentData() or "normal"
            ),
            max_images_per_action=self.max_images_spin.value(),
            llm_queue_retry_count=self.retry_count_spin.value(),
            roi_hint_size_px=self.roi_hint_size_spin.value(),
            redaction_padding_px=self.redaction_padding_spin.value(),
        )

    def set_settings(self, settings: ActionCvConsumerSettings) -> None:
        self._updating_ui = True
        try:
            self.delegate_checkbox.setChecked(settings.delegate_labeling_llm)
            self.auto_run_checkbox.setChecked(settings.auto_run_on_recording_stop)
            self.cache_checkbox.setChecked(settings.cache_llm_responses_on_disk)
            self.execute_plans_checkbox.setChecked(settings.execute_llm_plans)
            self.future_search_checkbox.setChecked(
                settings.include_future_search_recommendation
            )
            self.alternative_methods_checkbox.setChecked(
                settings.include_alternative_methods
            )
            self.require_review_checkbox.setChecked(settings.require_review_default)
            contract_index = self.response_contract_combo.findData(
                settings.llm_response_contract
            )
            self.response_contract_combo.setCurrentIndex(max(0, contract_index))
            catalog_index = self.method_catalog_combo.findData(
                settings.method_catalog_profile
            )
            self.method_catalog_combo.setCurrentIndex(max(0, catalog_index))
            privacy_index = self.image_privacy_combo.findData(
                settings.image_privacy_mode
            )
            self.image_privacy_combo.setCurrentIndex(max(0, privacy_index))
            detail_index = self.descriptor_detail_combo.findData(
                settings.descriptor_detail_level
            )
            self.descriptor_detail_combo.setCurrentIndex(max(0, detail_index))
            self.max_images_spin.setValue(settings.max_images_per_action)
            self.retry_count_spin.setValue(settings.llm_queue_retry_count)
            self.roi_hint_size_spin.setValue(settings.roi_hint_size_px)
            self.redaction_padding_spin.setValue(settings.redaction_padding_px)
            self._sync_contract_dependent_controls()
        finally:
            self._updating_ui = False

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))

    def _sync_contract_dependent_controls(self) -> None:
        descriptor_only = (
            str(self.response_contract_combo.currentData() or "object_descriptor")
            == "object_descriptor"
        )
        self.execute_plans_checkbox.setEnabled(not descriptor_only)
        if descriptor_only and self.execute_plans_checkbox.isChecked():
            self.execute_plans_checkbox.setChecked(False)


class PrivacySettingsWidget(QWidget):
    """Settings form for automation-context privacy behavior."""

    settings_changed = Signal(dict)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._updating_ui = False
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        form = QFormLayout()
        # Added while empty: PySide wraps every item of a filled layout.
        layout.addLayout(form)

        self.redaction_checkbox = QCheckBox(
            self.tr("Фильтровать чувствительные поля в agent export")
        )
        self._apply_tooltips()
        form.addRow(self.redaction_checkbox)
        layout.addStretch(1)

        self.redaction_checkbox.toggled.connect(self._emit_settings)

    def _apply_tooltips(self) -> None:
        self.redaction_checkbox.setToolTip(
            self.tr(
                "Фильтрация выключена по умолчанию. Если включить этот пункт, typed text, clipboard, заголовки окон, URL, пути и password-поля маскируются перед записью agent/context.json."
            )
        )

    def get_settings(self) -> CapturePrivacySettings:
        return CapturePrivacySettings(
            redaction_enabled=self.redaction_checkbox.isChecked(),
        )

    def set_settings(self, settings: CapturePrivacySettings) -> None:
        self._updating_ui = True
        try:
            self.redaction_checkbox.setChecked(settings.redaction_enabled)
        finally:
            self._updating_ui = False

    def _emit_settings(self) -> None:
        if self._updating_ui:
            return
        self.settings_changed.emit(asdict(self.get_settings()))
