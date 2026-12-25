"""Qt settings tab for semantic selector commands."""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from typing import Callable

from PySide6.QtCore import Qt, QSignalBlocker, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

from llm.core.profiles import LLMProfileService
from ui_common.scroll_area import install_scroll_area_content_guard
from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from settings_modules.tabs.base_settings_tab import BaseSettingsTab

from .diagnostics import diagnostic
from .matcher import match_text
from .rules import load_rule_catalog_file, rules_from_catalog
from .settings_schema import (
    DECISION_MODES,
    VOICE_ANNOTATION_SEMANTIC_POLICIES,
    VISUAL_CONTEXT_INPUT_MODES,
)
from .settings_view_model import SelectionSemanticsSettingsViewModel
from .visual_context_preview import build_visual_context_preview_payload

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class _NumericParam:
    name: str
    label: str
    kind: str
    default: float
    min_value: float
    max_value: float
    step: float
    decimals: int = 2
    help: str = ""


class SemanticSelectionSettingsTab(BaseSettingsTab):
    """Settings tab for semantic selection commands."""

    llm_settings_requested = Signal()

    def __init__(
        self,
        settings_manager,
        parent=None,
        visual_context_preview_provider: Callable[[], object] | None = None,
    ):
        super().__init__(settings_manager, parent)
        self.profile_service = LLMProfileService(settings_manager=settings_manager)
        self.visual_context_preview_provider = visual_context_preview_provider
        self._loading = True
        self._context_include_full_map = False
        self._context_recent_element_limit = 5
        self._init_ui()
        self._load_settings()
        self._loading = False

    def _init_ui(self):
        main_layout = QVBoxLayout(self)
        main_layout.setContentsMargins(0, 0, 0, 0)

        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QScrollArea.Shape.NoFrame)
        main_layout.addWidget(scroll)

        content = QWidget()
        scroll.setWidget(content)
        install_scroll_area_content_guard(scroll, content)
        layout = QVBoxLayout(content)
        layout.setContentsMargins(12, 12, 12, 12)
        layout.setSpacing(10)

        self.processing_group = QGroupBox(self.tr("Обработка команд"))
        processing_layout = QFormLayout(self.processing_group)
        processing_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.enabled_checkbox = QCheckBox(self.tr("Включить семантические команды"))
        self.voice_checkbox = QCheckBox(self.tr("Обрабатывать голосовые аннотации"))
        self.manual_text_checkbox = QCheckBox(self.tr("Обрабатывать ручной текст"))
        processing_layout.addRow(self.enabled_checkbox)
        processing_layout.addRow(self.voice_checkbox)
        processing_layout.addRow(self.manual_text_checkbox)
        self.voice_policy_combo = QComboBox()
        self._configure_combo(self.voice_policy_combo)
        self.voice_policy_combo.addItem(
            self.tr("Быстро пропускать обычные аннотации"),
            "fast_skip_non_commands",
        )
        self.voice_policy_combo.addItem(
            self.tr("Не запускать семантику для аннотаций"),
            "disabled",
        )
        self.voice_policy_combo.addItem(
            self.tr("Только правила для аннотаций"),
            "rules_only",
        )
        self.voice_policy_combo.addItem(
            self.tr("Как общий режим принятия решений"),
            "decision_mode",
        )
        self.voice_policy_combo.addItem(
            self.tr("LLM в фоне после сохранения аннотации"),
            "async_decision_mode",
        )
        self.voice_policy_label = QLabel(self.tr("Голосовые аннотации:"))
        processing_layout.addRow(self.voice_policy_label, self.voice_policy_combo)
        layout.addWidget(self.processing_group)

        self.decision_group = QGroupBox(self.tr("Принятие решений"))
        decision_layout = QFormLayout(self.decision_group)
        decision_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.decision_mode_combo = QComboBox()
        self._configure_combo(self.decision_mode_combo)
        self.decision_mode_combo.addItem(self.tr("Только правила"), "rules_only")
        self.decision_mode_combo.addItem(
            self.tr("Правила + LLM для неоднозначных случаев"),
            "rules_then_llm_assistive",
        )
        self.decision_mode_combo.addItem(self.tr("LLM обязательна"), "llm_required")
        self.decision_mode_label = QLabel(self.tr("Режим:"))
        decision_layout.addRow(self.decision_mode_label, self.decision_mode_combo)
        layout.addWidget(self.decision_group)

        self.rules_group = QGroupBox(self.tr("Правила"))
        rules_layout = QFormLayout(self.rules_group)
        rules_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.rules_catalog_path_edit = QLineEdit()
        self.rules_catalog_path_edit.setPlaceholderText(
            self.tr("Пусто: встроенный каталог")
        )
        self.rules_catalog_path_label = QLabel(self.tr("Путь к JSON-каталогу:"))
        rules_layout.addRow(
            self.rules_catalog_path_label,
            self.rules_catalog_path_edit,
        )
        layout.addWidget(self.rules_group)

        self.llm_group = QGroupBox(self.tr("LLM"))
        llm_layout = QFormLayout(self.llm_group)
        llm_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.llm_status_label = QLabel("")
        self.llm_status_label.setWordWrap(True)
        self.llm_status_label.setTextFormat(Qt.TextFormat.PlainText)
        self.refresh_llm_status_btn = QPushButton(self.tr("Обновить статус"))
        self.open_llm_settings_btn = QPushButton(self.tr("Открыть подключения к моделям"))
        # The status gets a row of its own: a wrapped label in a row with the
        # buttons got the height of one line less than its text and cut the
        # model name. The buttons follow under it, packed to the left.
        self.llm_role_label = QLabel(self.tr("Модель семантики выделения:"))
        llm_layout.addRow(self.llm_role_label, self.llm_status_label)
        llm_actions_row = QHBoxLayout()
        llm_layout.addRow("", llm_actions_row)
        llm_actions_row.addWidget(self.refresh_llm_status_btn)
        llm_actions_row.addWidget(self.open_llm_settings_btn)
        llm_actions_row.addStretch(1)
        layout.addWidget(self.llm_group)

        self.diagnostics_group = QGroupBox(self.tr("Диагностика"))
        diagnostics_layout = QFormLayout(self.diagnostics_group)
        diagnostics_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.show_diagnostics_checkbox = QCheckBox(
            self.tr("Показывать диагностику пользователю")
        )
        diagnostics_layout.addRow(self.show_diagnostics_checkbox)
        self.test_text_edit = QTextEdit()
        self.test_text_edit.setAcceptRichText(False)
        self.test_text_edit.setPlaceholderText(self.tr("Это область выделения элементов"))
        self.test_text_edit.setMaximumHeight(70)
        self.analyze_test_btn = QPushButton(self.tr("Анализировать"))
        test_row = QHBoxLayout()
        test_row.addWidget(self.test_text_edit, 1)
        test_row.addWidget(self.analyze_test_btn)
        self.test_text_label = QLabel(self.tr("Тестовая фраза:"))
        diagnostics_layout.addRow(self.test_text_label, test_row)
        self.preview_edit = QTextEdit()
        self.preview_edit.setReadOnly(True)
        self.preview_edit.setAcceptRichText(False)
        self.preview_edit.setMinimumHeight(160)
        self.preview_edit.setPlaceholderText(
            self.tr("Здесь появится результат анализа тестовой фразы.")
        )
        self.preview_label = QLabel(self.tr("Предпросмотр:"))
        diagnostics_layout.addRow(self.preview_label, self.preview_edit)
        self.visual_context_preview_edit = QTextEdit()
        self.visual_context_preview_edit.setReadOnly(True)
        self.visual_context_preview_edit.setAcceptRichText(False)
        self.visual_context_preview_edit.setMinimumHeight(180)
        self.visual_context_preview_edit.setPlaceholderText(
            self.tr("Нажмите «Обновить визуальный контекст», чтобы увидеть, что получит модель.")
        )
        self.refresh_visual_context_preview_btn = QPushButton(
            self.tr("Обновить визуальный контекст")
        )
        visual_preview_row = QVBoxLayout()
        visual_preview_row.addWidget(
            self.refresh_visual_context_preview_btn, 0, Qt.AlignmentFlag.AlignLeft
        )
        visual_preview_row.addWidget(self.visual_context_preview_edit)
        self.visual_context_preview_label = QLabel(
            self.tr("Визуальный контекст:")
        )
        diagnostics_layout.addRow(
            self.visual_context_preview_label,
            visual_preview_row,
        )
        layout.addWidget(self.diagnostics_group)

        self.advanced_group = QGroupBox(self.tr("Расширенные параметры"))
        self.advanced_group.setCheckable(True)
        self.advanced_group.setChecked(False)
        advanced_outer_layout = QVBoxLayout(self.advanced_group)
        advanced_outer_layout.setContentsMargins(8, 8, 8, 8)
        self.advanced_content_widget = QWidget()
        advanced_outer_layout.addWidget(self.advanced_content_widget)
        advanced_layout = QFormLayout(self.advanced_content_widget)
        advanced_layout.setLabelAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.rule_confidence_control = NumericParamControl(
            _numeric_confidence_param(
                "min_rule_confidence_to_apply",
                self.tr("Порог правил"),
                0.72,
            ),
            0.72,
            self,
        )
        self.llm_confidence_control = NumericParamControl(
            _numeric_confidence_param(
                "min_llm_confidence_to_apply",
                self.tr("Порог LLM"),
                0.72,
            ),
            0.72,
            self,
        )
        self.rule_confidence_label = QLabel(self.tr("Порог правил"))
        self.llm_confidence_label = QLabel(self.tr("Порог LLM"))
        advanced_layout.addRow(self.rule_confidence_label, self.rule_confidence_control)
        advanced_layout.addRow(self.llm_confidence_label, self.llm_confidence_control)

        self.auto_apply_checkbox = QCheckBox(
            self.tr("Автоматически применять уверенно распознанное намерение")
        )
        self.confirm_llm_checkbox = QCheckBox(
            self.tr("Требовать подтверждение для LLM-решений")
        )
        self.confirm_conflict_checkbox = QCheckBox(
            self.tr("Требовать подтверждение при расхождении правил и LLM")
        )
        advanced_layout.addRow(self.auto_apply_checkbox)
        advanced_layout.addRow(self.confirm_llm_checkbox)
        advanced_layout.addRow(self.confirm_conflict_checkbox)
        self.store_last_decision_checkbox = QCheckBox(
            self.tr("Сохранять последнее решение для отладки")
        )
        self.visual_context_input_mode_combo = QComboBox()
        self._configure_combo(self.visual_context_input_mode_combo)
        self.visual_context_input_mode_combo.addItem(
            self.tr("Отключено: визуальный контекст не анализируется"),
            "disabled_diagnostic",
        )
        self.visual_context_input_mode_combo.addItem(
            self.tr("LLM-анализ визуального контекста без передачи пикселей"),
            "llm_visual_context_analysis",
        )
        self.visual_context_input_mode_label = QLabel(
            self.tr("Анализ визуального контекста:")
        )
        advanced_layout.addRow(self.store_last_decision_checkbox)
        advanced_layout.addRow(
            self.visual_context_input_mode_label,
            self.visual_context_input_mode_combo,
        )
        layout.addWidget(self.advanced_group)
        self._set_advanced_visible(False)
        layout.addStretch()

        for widget in (
            self.enabled_checkbox,
            self.voice_checkbox,
            self.manual_text_checkbox,
            self.auto_apply_checkbox,
            self.confirm_llm_checkbox,
            self.confirm_conflict_checkbox,
            self.show_diagnostics_checkbox,
            self.store_last_decision_checkbox,
        ):
            widget.stateChanged.connect(self._on_settings_changed)
        self.rules_catalog_path_edit.textChanged.connect(self._on_settings_changed)
        for combo in (
            self.voice_policy_combo,
            self.decision_mode_combo,
            self.visual_context_input_mode_combo,
        ):
            combo.currentIndexChanged.connect(self._on_settings_changed)
        self.rule_confidence_control.valueChanged.connect(self._on_settings_changed)
        self.llm_confidence_control.valueChanged.connect(self._on_settings_changed)
        self.advanced_group.toggled.connect(self._set_advanced_visible)
        self.refresh_llm_status_btn.clicked.connect(self._refresh_llm_status)
        self.open_llm_settings_btn.clicked.connect(self.llm_settings_requested.emit)
        self.analyze_test_btn.clicked.connect(self._analyze_test_text)
        self.refresh_visual_context_preview_btn.clicked.connect(
            self._refresh_visual_context_preview
        )

    def _configure_combo(self, combo: QComboBox) -> None:
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.setMinimumWidth(260)

    def _set_advanced_visible(self, visible: bool) -> None:
        self.advanced_content_widget.setVisible(bool(visible))

    def _load_settings(self):
        self._apply_view_model(
            SelectionSemanticsSettingsViewModel.load(self.settings_manager)
        )
        self._refresh_llm_status()

    def _apply_view_model(self, view_model: SelectionSemanticsSettingsViewModel):
        blockers = [
            QSignalBlocker(widget)
            for widget in (
                self.enabled_checkbox,
                self.voice_checkbox,
                self.manual_text_checkbox,
                self.voice_policy_combo,
                self.decision_mode_combo,
                self.auto_apply_checkbox,
                self.confirm_llm_checkbox,
                self.confirm_conflict_checkbox,
                self.show_diagnostics_checkbox,
                self.store_last_decision_checkbox,
                self.visual_context_input_mode_combo,
                self.rules_catalog_path_edit,
            )
        ]
        _ = blockers
        self.enabled_checkbox.setChecked(view_model.enabled)
        self.voice_checkbox.setChecked(view_model.process_voice_annotations)
        self.manual_text_checkbox.setChecked(view_model.process_manual_text)
        _set_combo_data(
            self.voice_policy_combo,
            view_model.voice_annotation_semantic_policy,
        )
        _set_combo_data(self.decision_mode_combo, view_model.decision_mode)
        self.auto_apply_checkbox.setChecked(view_model.auto_apply_high_confidence)
        self.confirm_llm_checkbox.setChecked(view_model.require_confirmation_for_llm)
        self.confirm_conflict_checkbox.setChecked(
            view_model.require_confirmation_on_conflict
        )
        self.show_diagnostics_checkbox.setChecked(view_model.show_diagnostics)
        self.store_last_decision_checkbox.setChecked(view_model.store_last_decision)
        self._context_include_full_map = bool(view_model.context_include_full_map)
        self._context_recent_element_limit = int(view_model.context_recent_element_limit)
        self.rules_catalog_path_edit.setText(view_model.rules_catalog_path)
        _set_combo_data(
            self.visual_context_input_mode_combo,
            view_model.visual_context_input_mode,
        )
        self.rule_confidence_control.set_value(
            view_model.min_rule_confidence_to_apply
        )
        self.llm_confidence_control.set_value(view_model.min_llm_confidence_to_apply)

    def _on_settings_changed(self, *_args):
        if self._loading:
            return
        self.settings_changed.emit(self.get_settings())

    def get_settings(self) -> dict:
        return self._current_view_model().to_settings_dict()

    def _current_view_model(self) -> SelectionSemanticsSettingsViewModel:
        decision_mode = str(
            self.decision_mode_combo.currentData()
            or DECISION_MODES[0]
        )
        visual_context_mode = str(
            self.visual_context_input_mode_combo.currentData()
            or VISUAL_CONTEXT_INPUT_MODES[0]
        )
        voice_policy = str(
            self.voice_policy_combo.currentData()
            or VOICE_ANNOTATION_SEMANTIC_POLICIES[0]
        )
        return SelectionSemanticsSettingsViewModel(
            enabled=self.enabled_checkbox.isChecked(),
            process_voice_annotations=self.voice_checkbox.isChecked(),
            voice_annotation_semantic_policy=voice_policy,
            process_manual_text=self.manual_text_checkbox.isChecked(),
            decision_mode=decision_mode,
            auto_apply_high_confidence=self.auto_apply_checkbox.isChecked(),
            min_rule_confidence_to_apply=float(self.rule_confidence_control.value()),
            min_llm_confidence_to_apply=float(self.llm_confidence_control.value()),
            require_confirmation_for_llm=self.confirm_llm_checkbox.isChecked(),
            require_confirmation_on_conflict=self.confirm_conflict_checkbox.isChecked(),
            show_diagnostics=self.show_diagnostics_checkbox.isChecked(),
            visual_context_input_mode=visual_context_mode,
            rules_catalog_path=self.rules_catalog_path_edit.text().strip(),
            context_include_full_map=self._context_include_full_map,
            context_recent_element_limit=self._context_recent_element_limit,
            store_last_decision=self.store_last_decision_checkbox.isChecked(),
        )

    def _refresh_llm_status(self):
        try:
            selection = self.profile_service.get_role_selection("semantic_selection")
            profile_id = str(selection.profile_id or "").strip()
            model_id = str(selection.model_id or "").strip()
            if not profile_id:
                self.llm_status_label.setText(self.tr("Не настроено"))
                self.llm_status_label.setStyleSheet("color: #c62828;")
                return
            try:
                profile = self.profile_service.get_profile(profile_id)
                model_text = model_id or profile.model
                self.llm_status_label.setText(
                    self.tr("{profile} / {model}").format(
                        profile=profile.label,
                        model=model_text,
                    )
                )
                self.llm_status_label.setStyleSheet("color: #2e7d32;")
            except Exception as exc:
                self.llm_status_label.setText(
                    self.tr("Профиль {profile_id} недоступен: {error}").format(
                        profile_id=profile_id,
                        error=exc,
                    )
                )
                self.llm_status_label.setStyleSheet("color: #c62828;")
        except Exception as exc:
            logger.exception("Failed to refresh semantic_selection LLM status")
            self.llm_status_label.setText(str(exc))
            self.llm_status_label.setStyleSheet("color: #c62828;")

    def _analyze_test_text(self):
        text = self.test_text_edit.toPlainText()
        rules = None
        catalog_path = self.rules_catalog_path_edit.text().strip()
        if catalog_path:
            try:
                rules = rules_from_catalog(load_rule_catalog_file(catalog_path))
            except Exception as exc:
                self.preview_edit.setPlainText(
                    json.dumps(
                        {
                            "diagnostics": [
                                diagnostic(
                                    "selection_semantics.rule_catalog_load_failed",
                                    str(exc),
                                    severity="error",
                                    rules_catalog_path=catalog_path,
                                )
                            ]
                        },
                        ensure_ascii=False,
                        indent=2,
                    )
                )
                return
        result = match_text(
            text,
            {
                "target_kind": "element",
                "target_id": "preview",
                "source": "settings_test",
            },
            rules=rules,
        )
        self.preview_edit.setPlainText(
            json.dumps(result.to_dict(), ensure_ascii=False, indent=2)
        )

    def set_visual_context_preview_provider(
        self,
        provider: Callable[[], object] | None,
    ) -> None:
        self.visual_context_preview_provider = provider

    def set_visual_context_preview_payload(self, payload: object) -> None:
        self.visual_context_preview_edit.setPlainText(
            json.dumps(
                build_visual_context_preview_payload(payload),
                ensure_ascii=False,
                indent=2,
            )
        )

    def _refresh_visual_context_preview(self):
        provider = self.visual_context_preview_provider
        if not callable(provider):
            self.visual_context_preview_edit.setPlainText(
                json.dumps(
                    {
                        "diagnostics": [
                            diagnostic(
                                "selection_semantics.visual_context_preview_unavailable",
                                (
                                    "Visual context preview is unavailable for this "
                                    "settings window."
                                ),
                                severity="warning",
                            )
                        ]
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )
            return
        try:
            self.set_visual_context_preview_payload(provider())
        except Exception as exc:
            logger.exception("selection_semantics.visual_context_preview_failed")
            self.visual_context_preview_edit.setPlainText(
                json.dumps(
                    {
                        "diagnostics": [
                            diagnostic(
                                "selection_semantics.visual_context_preview_failed",
                                str(exc),
                                severity="error",
                            )
                        ]
                    },
                    ensure_ascii=False,
                    indent=2,
                )
            )

    def retranslate_ui(self):
        self.processing_group.setTitle(self.tr("Обработка команд"))
        self.enabled_checkbox.setText(self.tr("Включить семантические команды"))
        self.voice_checkbox.setText(self.tr("Обрабатывать голосовые аннотации"))
        self.manual_text_checkbox.setText(self.tr("Обрабатывать ручной текст"))
        self.voice_policy_label.setText(self.tr("Голосовые аннотации:"))
        _set_combo_text(
            self.voice_policy_combo,
            "fast_skip_non_commands",
            self.tr("Быстро пропускать обычные аннотации"),
        )
        _set_combo_text(
            self.voice_policy_combo,
            "disabled",
            self.tr("Не запускать семантику для аннотаций"),
        )
        _set_combo_text(
            self.voice_policy_combo,
            "rules_only",
            self.tr("Только правила для аннотаций"),
        )
        _set_combo_text(
            self.voice_policy_combo,
            "decision_mode",
            self.tr("Как общий режим принятия решений"),
        )
        _set_combo_text(
            self.voice_policy_combo,
            "async_decision_mode",
            self.tr("LLM в фоне после сохранения аннотации"),
        )
        self.decision_group.setTitle(self.tr("Принятие решений"))
        self.decision_mode_label.setText(self.tr("Режим:"))
        _set_combo_text(self.decision_mode_combo, "rules_only", self.tr("Только правила"))
        _set_combo_text(
            self.decision_mode_combo,
            "rules_then_llm_assistive",
            self.tr("Правила + LLM для неоднозначных случаев"),
        )
        _set_combo_text(
            self.decision_mode_combo,
            "llm_required",
            self.tr("LLM обязательна"),
        )
        self.rule_confidence_label.setText(self.tr("Порог правил"))
        self.llm_confidence_label.setText(self.tr("Порог LLM"))
        self.auto_apply_checkbox.setText(
            self.tr("Автоматически применять уверенно распознанное намерение")
        )
        self.confirm_llm_checkbox.setText(
            self.tr("Требовать подтверждение для LLM-решений")
        )
        self.confirm_conflict_checkbox.setText(
            self.tr("Требовать подтверждение при расхождении правил и LLM")
        )
        self.rules_group.setTitle(self.tr("Правила"))
        self.rules_catalog_path_label.setText(self.tr("Путь к JSON-каталогу:"))
        self.rules_catalog_path_edit.setPlaceholderText(
            self.tr("Пусто: встроенный каталог")
        )
        self.llm_group.setTitle(self.tr("LLM"))
        self.llm_role_label.setText(self.tr("Модель семантики выделения:"))
        self.refresh_llm_status_btn.setText(self.tr("Обновить статус"))
        self.open_llm_settings_btn.setText(self.tr("Открыть подключения к моделям"))
        self.diagnostics_group.setTitle(self.tr("Диагностика"))
        self.show_diagnostics_checkbox.setText(
            self.tr("Показывать диагностику пользователю")
        )
        self.store_last_decision_checkbox.setText(
            self.tr("Сохранять последнее решение для отладки")
        )
        self.test_text_label.setText(self.tr("Тестовая фраза:"))
        self.test_text_edit.setPlaceholderText(
            self.tr("Это область выделения элементов")
        )
        self.analyze_test_btn.setText(self.tr("Анализировать"))
        self.preview_label.setText(self.tr("Предпросмотр:"))
        self.preview_edit.setPlaceholderText(
            self.tr("Здесь появится результат анализа тестовой фразы.")
        )
        self.visual_context_preview_label.setText(
            self.tr("Визуальный контекст:")
        )
        self.visual_context_preview_edit.setPlaceholderText(
            self.tr("Нажмите «Обновить визуальный контекст», чтобы увидеть, что получит модель.")
        )
        self.refresh_visual_context_preview_btn.setText(
            self.tr("Обновить визуальный контекст")
        )
        self.advanced_group.setTitle(self.tr("Расширенные параметры"))
        self.visual_context_input_mode_label.setText(
            self.tr("Анализ визуального контекста:")
        )
        _set_combo_text(
            self.visual_context_input_mode_combo,
            "disabled_diagnostic",
            self.tr("Отключено: визуальный контекст не анализируется"),
        )
        _set_combo_text(
            self.visual_context_input_mode_combo,
            "llm_visual_context_analysis",
            self.tr("LLM-анализ визуального контекста без передачи пикселей"),
        )
        self._refresh_llm_status()


def _numeric_confidence_param(name: str, label: str, default: float) -> _NumericParam:
    return _NumericParam(
        name=name,
        label=label,
        kind="float",
        default=default,
        min_value=0.0,
        max_value=1.0,
        step=0.01,
        decimals=2,
    )


def _set_combo_data(combo: QComboBox, value: str) -> None:
    index = combo.findData(str(value or ""))
    combo.setCurrentIndex(max(0, index))


def _set_combo_text(combo: QComboBox, data: str, text: str) -> None:
    index = combo.findData(str(data or ""))
    if index >= 0:
        combo.setItemText(index, text)
