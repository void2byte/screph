from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

from ui_common import notifications

import logging

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QGridLayout,
    QHBoxLayout,
    QGroupBox,
    QLabel,
    QPushButton,
    QToolButton,
    QSizePolicy,
    QVBoxLayout,
)

from screen_selector.program_mode import ProgramMode, program_mode_profiles
from screen_selector.program_mode_presentation import program_mode_display_name
from screen_selector.program_mode_runtime import (
    program_mode_runtime_primary_blocking_code,
    program_mode_runtime_ready,
)
from screen_selector.program_mode_transition_service import (
    ProgramModeTransitionResult,
)
from settings_modules.tabs.base_settings_tab import BaseSettingsTab

logger = logging.getLogger(__name__)

class ProgramModeSettingsTab(BaseSettingsTab):
    """Settings tab for explicit whole-program mode transitions."""

    def __init__(
        self,
        settings_manager,
        *,
        active_element_selector=None,
        active_element_selector_provider=None,
        parent=None,
    ):
        self.active_element_selector = active_element_selector
        self.active_element_selector_provider = active_element_selector_provider
        self._loading_program_mode = False
        self._mode_buttons = {}
        self._mode_description_labels = {}
        self._display_result = None
        super().__init__(settings_manager, parent)
        self._init_ui()
        self._load_settings()

    def _init_ui(self):
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)

        self.mode_group = QGroupBox(self.tr("Платформа разработки"))
        self.mode_group.setSizePolicy(
            QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum
        )
        group_layout = QVBoxLayout(self.mode_group)
        group_layout.setSpacing(10)
        self.program_mode_intro_label = QLabel()
        self.program_mode_intro_label.setWordWrap(True)
        self.program_mode_intro_label.setTextFormat(Qt.TextFormat.PlainText)
        group_layout.addWidget(self.program_mode_intro_label)

        self.mode_button_group = QButtonGroup(self)
        self.mode_button_group.setExclusive(True)
        choices_layout = QGridLayout()
        choices_layout.setHorizontalSpacing(12)
        choices_layout.setVerticalSpacing(10)
        choices_layout.setColumnStretch(1, 1)
        for row, profile in enumerate(self._program_mode_choices()):
            mode = profile.mode
            button = QPushButton()
            button.setCheckable(True)
            button.setSizePolicy(QSizePolicy.Policy.Maximum, QSizePolicy.Policy.Fixed)
            button.setEnabled(bool(profile.selectable))
            button.clicked.connect(self._mode_request_handler(mode.value))
            description = QLabel()
            description.setWordWrap(True)
            description.setTextFormat(Qt.TextFormat.PlainText)
            choices_layout.addWidget(button, row, 0, Qt.AlignmentFlag.AlignVCenter)
            choices_layout.addWidget(description, row, 1)
            self.mode_button_group.addButton(button)
            self._mode_buttons[mode.value] = button
            self._mode_description_labels[mode.value] = description
        group_layout.addLayout(choices_layout)

        self.refresh_status_button = QPushButton(self.tr("Обновить статус"))
        set_compact_icon(self.refresh_status_button, self.tr("Обновить статус"), glyph='refresh')

        self.program_mode_status_label = QLabel("")
        self.program_mode_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.program_mode_status_label.setWordWrap(True)
        # State is stated in the text; use the current theme's readable color.
        self.program_mode_status_label.setStyleSheet("font-weight: bold;")
        status_row = QHBoxLayout()
        status_row.addWidget(self.program_mode_status_label, 1)
        status_row.addWidget(self.refresh_status_button)
        group_layout.addLayout(status_row)

        self.program_mode_details_label = QLabel("")
        self.program_mode_details_label.setTextFormat(Qt.TextFormat.PlainText)
        self.program_mode_details_label.setWordWrap(True)
        self.program_mode_details_label.hide()
        self.program_mode_details_button = QToolButton(self)
        self.program_mode_details_button.setObjectName("program_mode_details_toggle")
        self.program_mode_details_button.setCheckable(True)
        self.program_mode_details_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.program_mode_details_button.setArrowType(Qt.ArrowType.RightArrow)
        self.program_mode_details_button.toggled.connect(self._toggle_status_details)
        group_layout.addWidget(self.program_mode_details_button, alignment=Qt.AlignmentFlag.AlignLeft)
        group_layout.addWidget(self.program_mode_details_label)

        layout.addWidget(self.mode_group)
        layout.addStretch(1)
        self.refresh_status_button.clicked.connect(self._load_settings)
        self.retranslate_ui()

    def _program_mode_choices(self):
        return program_mode_profiles()

    def _mode_request_handler(self, mode_value: str):
        def request_mode() -> None:
            self._on_program_mode_requested(mode_value)

        return request_mode

    def _program_mode_label_for(self, mode: ProgramMode) -> str:
        return program_mode_display_name(mode)

    def _load_settings(self):
        self._loading_program_mode = True
        try:
            service = self._program_mode_service()
            if service is None:
                self._apply_missing_transition_service()
                return
            publish_current_state = getattr(service, "publish_current_state", None)
            if not callable(publish_current_state):
                logger.error(
                    "ProgramModeSettingsTab: transition service has no "
                    "publish_current_state()."
                )
                self._apply_missing_transition_service()
                return
            result = publish_current_state()
            if not isinstance(result, ProgramModeTransitionResult):
                logger.error(
                    "ProgramModeSettingsTab: publish_current_state() did not "
                    "return ProgramModeTransitionResult."
                )
                self._apply_missing_transition_service()
                return
            self._set_mode_buttons_enabled(True)
            self.refresh_status_button.setEnabled(True)
            self._set_selected_mode(self._mode_value_from_result(result))
            self._update_program_mode_status(result)
        finally:
            self._loading_program_mode = False

    def refresh_runtime_status(self) -> None:
        """Re-resolve the active Selector and refresh whole-program mode state."""
        self._load_settings()

    def _program_mode_service(self):
        owner = self._active_element_selector()
        service = getattr(owner, "program_mode_transition_service", None)
        transition = getattr(service, "transition", None)
        if callable(transition):
            return service
        return None

    def _active_element_selector(self):
        provider = self.active_element_selector_provider
        if callable(provider):
            try:
                return provider()
            except Exception:
                logger.exception("Program mode selector provider failed")
                return None
        return self.active_element_selector

    def _apply_missing_transition_service(self) -> None:
        self._display_result = None
        owner = self._active_element_selector()
        # The main settings page outlives Selector. An absent window during
        # startup/close is expected; a live owner without its service is a fault.
        report = logger.debug if owner is None else logger.error
        report(
            "ProgramModeSettingsTab: ProgramModeTransitionService is unavailable "
            "for active selector %r.",
            owner,
        )
        self._set_mode_buttons_enabled(False)
        self._set_selected_mode("")
        # The selector can be started after this settings page has already
        # been created. Keep the retry action available so the provider can
        # resolve the newly attached runtime even if a lifecycle notification
        # was missed.
        self.refresh_status_button.setEnabled(True)
        self._render_missing_transition_service()

    def _render_missing_transition_service(self):
        self.program_mode_status_label.setText(
            self.tr(
                "Платформа пока недоступна. Откройте окно разметки и обновите статус."
            )
        )
        self.program_mode_details_label.setText(
            self.tr(
                "ProgramModeTransitionService не подключён к активному окну разметки."
            )
        )

    def _set_selected_mode(self, mode_value: str) -> None:
        selected = str(mode_value or "")
        for value, button in self._mode_buttons.items():
            button.blockSignals(True)
            button.setChecked(value == selected)
            button.blockSignals(False)

    def _set_mode_buttons_enabled(self, enabled: bool) -> None:
        selectable = {profile.mode.value: profile.selectable for profile in self._program_mode_choices()}
        for value, button in self._mode_buttons.items():
            button.setEnabled(bool(enabled and selectable.get(value, False)))

    def _on_program_mode_requested(self, mode_value: str) -> None:
        if self._loading_program_mode:
            return
        service = self._program_mode_service()
        if service is None:
            self._apply_missing_transition_service()
            notifications.critical(
                self,
                self.tr("Ошибка режима программы"),
                self.tr(
                    "Не удалось переключить режим программы: "
                    "ProgramModeTransitionService не подключён."
                ),
            )
            return

        try:
            result = service.transition(mode_value)
        except RuntimeError as exc:
            logger.exception(
                "Program mode transition workspace refresh failed: "
                "requested=%s",
                mode_value,
            )
            rollback_result = getattr(service, "last_result", None)
            effective_mode = ""
            if isinstance(rollback_result, ProgramModeTransitionResult):
                self._set_selected_mode(
                    self._mode_value_from_result(rollback_result)
                )
                self._update_program_mode_status(rollback_result)
                effective_mode = rollback_result.effective_mode
            else:
                self._set_selected_mode(self._current_display_mode())
            self._show_program_mode_transition_error(
                requested=mode_value,
                effective=effective_mode,
                error=str(exc),
            )
            return
        self._update_program_mode_status(result)
        self._set_selected_mode(self._mode_value_from_result(result))
        if not result.ok:
            logger.error(
                "Program mode transition rejected: requested=%s effective=%s "
                "status=%s error=%s",
                result.requested_mode,
                result.effective_mode,
                result.status,
                result.error,
            )
            self._show_program_mode_transition_error(
                requested=result.requested_mode,
                effective=result.effective_mode,
                error=self._program_mode_error_text(result),
            )
            return

        self.settings_changed.emit({})

    def _show_program_mode_transition_error(
        self,
        *,
        requested: str,
        effective: str,
        error: str,
    ) -> None:
        notifications.critical(
            self,
            self.tr("Ошибка режима программы"),
            self.tr(
                "Не удалось переключить режим программы.\n\n"
                "Запрошен: {requested}\n"
                "Активен: {effective}\n"
                "Ошибка: {error}"
            ).format(
                requested=requested,
                effective=effective,
                error=error,
            ),
        )

    def _update_program_mode_status(
        self,
        result: ProgramModeTransitionResult,
    ) -> None:
        self._display_result = result
        if not result.ok:
            text = (self.tr("Переключение недоступно: завершите текущую операцию.")
                    if result.status == "busy" else self.tr("Не удалось применить платформу. Откройте подробности."))
        elif program_mode_runtime_ready(result.program_runtime):
            value = result.effective_mode or self._mode_value_from_result(result)
            try:
                mode_name = self._program_mode_label_for(ProgramMode(value))
            except ValueError:
                mode_name = value
            text = self.tr("Платформа готова: {mode}").format(mode=mode_name)
        else:
            text = self.tr("Платформа выбрана, но ещё не готова к работе. Откройте подробности.")
        self.program_mode_status_label.setText(text)
        details = self.tr(
            "CV: {cv}; selector: {selector}; transition: {status}; "
            "maturity: {maturity}; workflow_ready: {ready}"
        ).format(
            cv=result.mode_runtime.get("cv_mode", ""),
            selector=result.mode_runtime.get("selector_mode", ""),
            status=result.status,
            maturity=result.mode_profile.get("maturity", ""),
            ready=str(bool(result.mode_profile.get("workflow_ready"))).lower(),
        )
        reason = (self._program_mode_error_text(result) if not result.ok else
                  program_mode_runtime_primary_blocking_code(result.program_runtime))
        if reason:
            details += "\n" + self.tr("Причина: {reason}").format(reason=reason)
        rollback_error = self._program_mode_rollback_error_text(result)
        if rollback_error:
            details = (
                details
                + "; "
                + self.tr("rollback: {rollback}").format(
                    rollback=rollback_error
                )
            )
        self.program_mode_details_label.setText(details)

    def _mode_value_from_result(self, result: ProgramModeTransitionResult) -> str:
        program_mode = str(result.program_runtime.get("program_mode") or "")
        if program_mode:
            return program_mode
        if result.effective_mode:
            return result.effective_mode
        runtime = result.mode_runtime
        cv_mode = str(runtime.get("cv_mode") or "")
        selector_mode = str(runtime.get("selector_mode") or "")
        if cv_mode and cv_mode == selector_mode:
            return cv_mode
        return cv_mode or selector_mode or ""

    def _program_mode_error_text(self, result: ProgramModeTransitionResult) -> str:
        error = str(result.error or result.status or "program_mode_failed").strip()
        if result.status == "busy":
            return self.tr(
                "Есть незавершённая операция. Завершите её или остановите в её панели, "
                "затем повторите переключение. Причина: {reason}"
            ).format(reason=error)
        rollback_error = self._program_mode_rollback_error_text(result)
        if rollback_error:
            error = f"{error}; rollback={rollback_error}"
        return error

    def _program_mode_rollback_error_text(
        self,
        result: ProgramModeTransitionResult,
    ) -> str:
        rollback = result.rollback_result
        if not rollback or bool(rollback.get("ok", True)):
            return ""
        return str(
            rollback.get("error")
            or rollback.get("status")
            or "rollback_failed"
        ).strip()

    def _current_display_mode(self) -> str:
        for value, button in self._mode_buttons.items():
            if button.isChecked():
                return value
        return ""

    def get_settings(self) -> dict:
        return {}

    def _toggle_status_details(self, expanded):
        self.program_mode_details_label.setVisible(expanded)
        self.program_mode_details_button.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow)

    def retranslate_ui(self):
        self.mode_group.setTitle(self.tr("Платформа разработки"))
        self.program_mode_intro_label.setText(
            self.tr(
                "Выберите предметную платформу проекта. Переключение меняет "
                "рабочую среду Screph, доступные операции обработки и каталоги разметки."
            )
        )
        descriptions = {
            ProgramMode.GENERAL.value: self.tr(
                "Универсальная разработка анализа изображений и разметки без отраслевого профиля."
            ),
            ProgramMode.GUI_AUTOMATION.value: self.tr(
                "Разработка распознавания интерфейсов и сценариев GUI-автоматизации."
            ),
            ProgramMode.INDUSTRIAL.value: self.tr(
                "Разработка инспекции, измерений и сравнения объектов промышленного зрения."
            ),
            ProgramMode.UAV.value: self.tr(
                "Разработка анализа кадров и серий изображений для автономных беспилотников."
            ),
            ProgramMode.GROUND_ROBOTICS.value: self.tr(
                "Разработка анализа сцен для наземных роботов; режим пока отложен и недоступен."
            ),
        }
        for profile in self._program_mode_choices():
            mode = profile.mode
            button = self._mode_buttons[mode.value]
            button.setText(self._program_mode_label_for(mode))
            button.setToolTip(
                "" if profile.selectable else self.tr("Режим отложен и пока недоступен.")
            )
            self._mode_description_labels[mode.value].setText(
                descriptions.get(mode.value, "")
            )
        button_width = max(
            button.sizeHint().width() for button in self._mode_buttons.values()
        )
        for button in self._mode_buttons.values():
            button.setMinimumWidth(button_width)
        set_compact_icon(self.refresh_status_button, self.tr("Обновить статус"), glyph='refresh')
        self.program_mode_details_button.setText(self.tr("Технические подробности"))
        self.program_mode_details_button.setAccessibleName(self.tr("Технические подробности платформы"))
        if self._display_result is not None:
            self._update_program_mode_status(self._display_result)
        else:
            self._render_missing_transition_service()
