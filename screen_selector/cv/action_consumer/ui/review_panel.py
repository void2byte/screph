"""Minimal review panel for Action CV candidates."""

from __future__ import annotations

from ui_common.compact_icons import set_compact_icon

import json
import logging
from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QScrollArea,
    QSpinBox,
    QSplitter,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..domain.manifests import (
    ActionCvArtifactLayout,
    compact_action_artifact_filename as _compact_artifact_filename,
    compact_action_path_name as _compact_path_name,
)
from ..domain.models import ActionBundle, ActionCvRun, ActionTargetCandidate, Rect
from ..exports import ActionCvAcceptedCandidateExporter
from ..review import ActionCvReviewStore
from ...llm_model_selector import CvLlmModelSelector
from ...llm_debug import LlmCvDecisionDebugView
from .debug_adapter import build_action_cv_llm_debug_payload
from .status_model import ActionCvActionUiStatus, ActionCvSessionUiStatus, build_action_cv_status


logger = logging.getLogger(__name__)


class ActionCvReviewPanel(QWidget):
    decision_recorded = Signal(object)
    retry_requested = Signal(object)
    cancel_requested = Signal(object)
    project_import_requested = Signal(object)
    selection_changed = Signal(object)
    status_changed = Signal(object)
    settings_requested = Signal(object)
    # Emitted when the set of completed process checkpoints or its projection
    # changes.  The global history registry listens to this signal; selecting a
    # checkpoint itself remains a local, non-project transition.
    local_history_changed = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        settings_manager=None,
    ) -> None:
        super().__init__(parent)
        self._settings_manager = settings_manager
        self._recording_dir: Path | None = None
        self._store: ActionCvReviewStore | None = None
        self._session_status: ActionCvSessionUiStatus | None = None
        self._items_by_action: dict[str, ActionCvActionUiStatus] = {}
        self._preview_pixmap: QPixmap | None = None
        self._preview_path: Path | None = None
        self._preview_paths: dict[str, Path] = {}
        self._preview_pixmaps: dict[str, QPixmap] = {}
        self._preview_labels: dict[str, QLabel] = {}
        self._preview_scroll_areas: dict[str, QScrollArea] = {}
        self._preview_tab_keys = ("overlay", "action", "before", "after", "mask")
        self._preview_fit = True
        self._preview_zoom = 1.0
        self._bbox_space = "capture_frame_px"
        self._current_candidates: tuple[ActionTargetCandidate, ...] = ()
        self._action_filter = "all"
        self._last_export_error = ""
        self._build_ui()
        self._connect_signals()
        self.retranslate_ui()
        self._set_empty_state()

    def _build_ui(self) -> None:
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        self.main_splitter = splitter

        actions_panel = QWidget(splitter)
        actions_layout = QVBoxLayout(actions_panel)
        actions_layout.setContentsMargins(0, 0, 0, 0)
        actions_layout.setSpacing(6)

        self.actions_header_label = QLabel(actions_panel)
        self.actions_header_label.setWordWrap(True)
        actions_layout.addWidget(self.actions_header_label)

        self.action_filter_combo = QComboBox(actions_panel)
        actions_layout.addWidget(self.action_filter_combo)

        self.actions_list = QListWidget(self)
        self.actions_list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.actions_list.setMinimumWidth(220)
        actions_layout.addWidget(self.actions_list, 1)

        self.actions_footer_label = QLabel(actions_panel)
        self.actions_footer_label.setWordWrap(True)
        actions_layout.addWidget(self.actions_footer_label)
        splitter.addWidget(actions_panel)

        detail = QWidget(self)
        detail_layout = QVBoxLayout(detail)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(6)

        self.summary_label = QLabel(detail)
        self.summary_label.setWordWrap(True)
        self.summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self.summary_label)

        model_controls = QHBoxLayout()
        model_controls.setContentsMargins(0, 0, 0, 0)
        model_controls.setSpacing(6)
        self.cv_model_label = QLabel(detail)
        self.cv_model_selector = CvLlmModelSelector(
            detail,
            settings_manager=self._settings_manager,
        )
        self.open_llm_settings_button = QPushButton(detail)
        set_compact_icon(
            self.open_llm_settings_button,
            self.tr("Настройки VLM-разметки действий"),
            glyph="settings",
        )
        model_controls.addWidget(self.cv_model_label)
        model_controls.addWidget(self.cv_model_selector, 1)
        model_controls.addWidget(self.open_llm_settings_button)
        detail_layout.addLayout(model_controls)

        action_controls = QHBoxLayout()
        action_controls.setContentsMargins(0, 0, 0, 0)
        action_controls.setSpacing(4)
        self.previous_action_button = QPushButton(detail)
        set_compact_icon(
            self.previous_action_button,
            self.tr("Предыдущее действие"),
            glyph="chevron-left",
        )
        self.next_action_button = QPushButton(detail)
        set_compact_icon(
            self.next_action_button,
            self.tr("Следующее действие"),
            glyph="chevron-right",
        )
        self.next_review_button = QPushButton(detail)
        action_controls.addWidget(self.previous_action_button)
        action_controls.addWidget(self.next_action_button)
        action_controls.addWidget(self.next_review_button)
        navigation_row = QHBoxLayout()
        navigation_row.setContentsMargins(0, 0, 0, 0)
        navigation_row.setSpacing(12)
        navigation_row.addLayout(action_controls)
        navigation_row.addStretch(1)
        detail_layout.addLayout(navigation_row)

        preview_controls = QHBoxLayout()
        preview_controls.setContentsMargins(0, 0, 0, 0)
        preview_controls.setSpacing(4)
        self.zoom_out_button = QPushButton(detail)
        set_compact_icon(
            self.zoom_out_button, self.tr("Уменьшить масштаб"), glyph="zoom-out"
        )
        self.zoom_fit_button = QPushButton(detail)
        set_compact_icon(
            self.zoom_fit_button, self.tr("Вписать предпросмотр"), glyph="fit"
        )
        self.zoom_in_button = QPushButton(detail)
        set_compact_icon(
            self.zoom_in_button, self.tr("Увеличить масштаб"), glyph="zoom-in"
        )
        self.zoom_value_label = QLabel(detail)
        self.zoom_value_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.zoom_value_label.setMinimumWidth(48)
        preview_controls.addWidget(self.zoom_out_button)
        preview_controls.addWidget(self.zoom_fit_button)
        preview_controls.addWidget(self.zoom_in_button)
        preview_controls.addWidget(self.zoom_value_label)
        navigation_row.addLayout(preview_controls)

        self.evidence_tabs = QTabWidget(detail)
        self.preview_page = QWidget(self.evidence_tabs)
        preview_page_layout = QVBoxLayout(self.preview_page)
        preview_page_layout.setContentsMargins(0, 0, 0, 0)
        preview_page_layout.setSpacing(0)

        self.preview_tabs = QTabWidget(self.preview_page)
        for key in self._preview_tab_keys:
            scroll_area = QScrollArea(self.preview_tabs)
            scroll_area.setWidgetResizable(False)
            scroll_area.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label = QLabel(scroll_area)
            label.setAlignment(Qt.AlignmentFlag.AlignCenter)
            label.setMinimumHeight(180)
            label.setWordWrap(True)
            label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            self._preview_labels[key] = label
            self._preview_scroll_areas[key] = scroll_area
            scroll_area.setWidget(label)
            self.preview_tabs.addTab(scroll_area, key)
        self.preview_label = self._preview_labels["overlay"]
        preview_page_layout.addWidget(self.preview_tabs, 1)
        self.evidence_tabs.addTab(self.preview_page, self.tr("Кадры"))
        self.decision_debug_view = LlmCvDecisionDebugView(self.evidence_tabs)
        self.evidence_tabs.addTab(self.decision_debug_view, self.tr("VLM/CV"))
        detail_layout.addWidget(self.evidence_tabs, 2)

        self.details_label = QLabel(detail)
        self.details_label.setWordWrap(True)
        self.details_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        detail_layout.addWidget(self.details_label)

        candidate_layout = QHBoxLayout()
        candidate_layout.setContentsMargins(0, 0, 0, 0)
        candidate_layout.setSpacing(6)
        self.candidate_label = QLabel(detail)
        self.candidate_combo = QComboBox(detail)
        self.candidate_combo.setMinimumWidth(220)
        candidate_layout.addWidget(self.candidate_label)
        candidate_layout.addWidget(self.candidate_combo, 1)
        detail_layout.addLayout(candidate_layout)

        bbox_layout = QHBoxLayout()
        bbox_layout.setContentsMargins(0, 0, 0, 0)
        bbox_layout.setSpacing(4)
        self.bbox_title_label = QLabel(detail)
        self.bbox_x_label = QLabel(detail)
        self.bbox_y_label = QLabel(detail)
        self.bbox_w_label = QLabel(detail)
        self.bbox_h_label = QLabel(detail)
        self.bbox_x_spin = QSpinBox(detail)
        self.bbox_y_spin = QSpinBox(detail)
        self.bbox_w_spin = QSpinBox(detail)
        self.bbox_h_spin = QSpinBox(detail)
        for spin in (
            self.bbox_x_spin,
            self.bbox_y_spin,
            self.bbox_w_spin,
            self.bbox_h_spin,
        ):
            spin.setRange(0, 999999)
            spin.setAccelerated(True)
            spin.setMinimumWidth(72)
        self.bbox_w_spin.setMinimum(1)
        self.bbox_h_spin.setMinimum(1)
        self.bbox_reset_button = QPushButton(detail)
        set_compact_icon(
            self.bbox_reset_button, self.tr("Сбросить BBox"), glyph="reset"
        )
        bbox_layout.addWidget(self.bbox_title_label)
        bbox_layout.addWidget(self.bbox_x_label)
        bbox_layout.addWidget(self.bbox_x_spin)
        bbox_layout.addWidget(self.bbox_y_label)
        bbox_layout.addWidget(self.bbox_y_spin)
        bbox_layout.addWidget(self.bbox_w_label)
        bbox_layout.addWidget(self.bbox_w_spin)
        bbox_layout.addWidget(self.bbox_h_label)
        bbox_layout.addWidget(self.bbox_h_spin)
        bbox_layout.addWidget(self.bbox_reset_button)
        bbox_layout.addStretch(1)
        detail_layout.addLayout(bbox_layout)

        self.notes_edit = QLineEdit(detail)
        detail_layout.addWidget(self.notes_edit)

        buttons = QHBoxLayout()
        buttons.setContentsMargins(0, 0, 0, 0)
        buttons.setSpacing(6)
        self.accept_button = QPushButton(detail)
        self.reject_button = QPushButton(detail)
        self.import_project_button = QPushButton(detail)
        self.retry_button = QPushButton(detail)
        set_compact_icon(
            self.retry_button, self.tr("Повторить выбранное действие"), glyph="refresh"
        )
        self.retry_failed_button = QPushButton(detail)
        self.cancel_button = QPushButton(detail)
        buttons.addWidget(self.accept_button)
        buttons.addWidget(self.reject_button)
        buttons.addWidget(self.import_project_button)
        buttons.addWidget(self.retry_button)
        buttons.addWidget(self.retry_failed_button)
        buttons.addWidget(self.cancel_button)
        detail_layout.addLayout(buttons)

        splitter.addWidget(detail)
        splitter.setStretchFactor(0, 0)
        splitter.setStretchFactor(1, 1)
        splitter.setSizes([260, 760])
        root.addWidget(splitter, 1)

    def _connect_signals(self) -> None:
        self.actions_list.currentItemChanged.connect(self._on_current_item_changed)
        self.action_filter_combo.currentIndexChanged.connect(self._on_filter_changed)
        self.previous_action_button.clicked.connect(self.select_previous_action)
        self.next_action_button.clicked.connect(self.select_next_action)
        self.next_review_button.clicked.connect(self.select_next_review_action)
        self.preview_tabs.currentChanged.connect(self._on_preview_tab_changed)
        self.zoom_out_button.clicked.connect(self.zoom_out_preview)
        self.zoom_fit_button.clicked.connect(self.fit_preview)
        self.zoom_in_button.clicked.connect(self.zoom_in_preview)
        self.accept_button.clicked.connect(self.accept_current)
        self.reject_button.clicked.connect(self.reject_current)
        self.import_project_button.clicked.connect(self.request_project_import)
        self.retry_button.clicked.connect(self.request_retry)
        self.retry_failed_button.clicked.connect(self.request_retry_failed)
        self.cancel_button.clicked.connect(self.request_cancel)
        self.open_llm_settings_button.clicked.connect(self.request_llm_settings)
        self.bbox_reset_button.clicked.connect(self.reset_bbox_editor)
        self.candidate_combo.currentIndexChanged.connect(self._on_candidate_changed)

    def retranslate_ui(self) -> None:
        self._set_preview_tab_text("overlay", self.tr("Оверлей"))
        self._set_preview_tab_text("action", self.tr("Действие"))
        self._set_preview_tab_text("before", self.tr("До"))
        self._set_preview_tab_text("after", self.tr("После"))
        self._set_preview_tab_text("mask", self.tr("Маска"))
        self.cv_model_label.setText(self.tr("CV-модель VLM"))
        self.cv_model_selector.setToolTip(
            self.tr(
                "Эта модель выбрана для CV и используется при повторном запуске Action CV."
            )
        )
        set_compact_icon(
            self.open_llm_settings_button,
            self.tr("Настройки VLM-разметки действий"),
            glyph="settings",
            tooltip=self.tr(
                "Открыть настройки захвата на вкладке VLM-разметки действий"
            ),
        )
        self.evidence_tabs.setTabText(
            self.evidence_tabs.indexOf(self.preview_page),
            self.tr("Кадры"),
        )
        self.evidence_tabs.setTabText(
            self.evidence_tabs.indexOf(self.decision_debug_view),
            self.tr("VLM/CV"),
        )
        self.decision_debug_view.retranslate_ui()
        self.actions_header_label.setText(self.tr("Действия"))
        self._populate_filter_combo()
        self.next_review_button.setText(self.tr("К review"))
        set_compact_icon(
            self.previous_action_button,
            self.tr("Предыдущее действие"),
            glyph="chevron-left",
            tooltip=self.tr("Перейти к предыдущему действию"),
        )
        set_compact_icon(
            self.next_action_button,
            self.tr("Следующее действие"),
            glyph="chevron-right",
            tooltip=self.tr("Перейти к следующему действию"),
        )
        self.next_review_button.setToolTip(
            self.tr("Перейти к следующему действию, которое ожидает review")
        )
        set_compact_icon(
            self.zoom_out_button,
            self.tr("Уменьшить масштаб"),
            glyph="zoom-out",
            tooltip=self.tr("Уменьшить preview"),
        )
        set_compact_icon(
            self.zoom_fit_button,
            self.tr("Вписать предпросмотр"),
            glyph="fit",
            tooltip=self.tr("Подогнать preview к области просмотра"),
        )
        set_compact_icon(
            self.zoom_in_button,
            self.tr("Увеличить масштаб"),
            glyph="zoom-in",
            tooltip=self.tr("Увеличить preview"),
        )
        self._update_zoom_value_label()
        self.candidate_label.setText(self.tr("Кандидат"))
        self.candidate_combo.setToolTip(
            self.tr("Выбрать альтернативного CV-кандидата для принятия или отклонения")
        )
        self.bbox_title_label.setText(self.tr("BBox"))
        self.bbox_x_label.setText("X")
        self.bbox_y_label.setText("Y")
        self.bbox_w_label.setText("W")
        self.bbox_h_label.setText("H")
        bbox_tooltip = self.tr(
            "Редактирует bbox, который будет сохранён при принятии кандидата"
        )
        self.bbox_x_spin.setToolTip(bbox_tooltip)
        self.bbox_y_spin.setToolTip(bbox_tooltip)
        self.bbox_w_spin.setToolTip(bbox_tooltip)
        self.bbox_h_spin.setToolTip(bbox_tooltip)
        set_compact_icon(
            self.bbox_reset_button,
            self.tr("Сбросить BBox"),
            glyph="reset",
            tooltip=self.tr("Вернуть bbox текущего CV-кандидата"),
        )
        self.notes_edit.setPlaceholderText(self.tr("Заметка к решению"))
        self.accept_button.setText(self.tr("Принять"))
        self.reject_button.setText(self.tr("Отклонить"))
        self.import_project_button.setText(self.tr("В проект"))
        self.retry_failed_button.setText(self.tr("Повторить ошибки"))
        self.cancel_button.setText(self.tr("Отмена"))
        self.accept_button.setToolTip(self.tr("Подтвердить текущего CV-кандидата"))
        self.reject_button.setToolTip(self.tr("Отклонить текущего CV-кандидата"))
        self.import_project_button.setToolTip(
            self.tr("Добавить экспортированные Action CV targets в текущий граф проекта")
        )
        set_compact_icon(
            self.retry_button,
            self.tr("Повторить выбранное действие"),
            glyph="refresh",
            tooltip=self.tr(
                "Повторно запустить Action CV consumer для выбранного действия"
            ),
        )
        self.retry_failed_button.setToolTip(
            self.tr("Повторно запустить Action CV consumer для действий с ошибкой")
        )
        self.cancel_button.setToolTip(
            self.tr("Запросить остановку текущей обработки между действиями")
        )
        if self._session_status is None:
            self._set_empty_state()
        else:
            self._refresh_labels()

    def set_recording_dir(self, recording_dir: str | Path | None) -> None:
        self._recording_dir = Path(recording_dir) if recording_dir else None
        self._store = (
            ActionCvReviewStore.for_recording(self._recording_dir)
            if self._recording_dir is not None
            else None
        )
        self.reload()

    def set_settings_manager(self, settings_manager) -> None:
        self._settings_manager = settings_manager
        self.cv_model_selector.set_settings_manager(settings_manager)

    def set_action_payload(self, payload: object) -> bool:
        if not isinstance(payload, dict):
            return False
        return self.select_action(str(payload.get("action_id") or ""))

    def reload(self) -> None:
        preferred_action_id = self.selected_action_id()
        if self._recording_dir is None:
            self._session_status = None
            self._items_by_action = {}
            self.actions_list.clear()
            self._set_empty_state()
            self.local_history_changed.emit()
            return
        self._session_status = build_action_cv_status(self._recording_dir)
        self._items_by_action = {
            item.action_id: item for item in self._session_status.items
        }
        self._populate_actions(preferred_action_id)
        self._refresh_labels()
        self.local_history_changed.emit()

    def select_action(self, action_id: str) -> bool:
        normalized = str(action_id or "")
        for row in range(self.actions_list.count()):
            item = self.actions_list.item(row)
            if item.data(Qt.ItemDataRole.UserRole) == normalized:
                self.actions_list.setCurrentRow(row)
                return True
        return False

    def selected_action_id(self) -> str:
        item = self.actions_list.currentItem()
        if item is None:
            return ""
        return str(item.data(Qt.ItemDataRole.UserRole) or "")

    def current_preview_path(self) -> Path | None:
        return self._preview_path

    def current_preview_key(self) -> str:
        return self._current_preview_key()

    def select_preview_tab(self, key: str) -> bool:
        normalized = str(key or "")
        if normalized not in self._preview_tab_keys:
            return False
        self.preview_tabs.setCurrentIndex(self._preview_tab_keys.index(normalized))
        return True

    def preview_zoom_factor(self) -> float:
        return self._preview_zoom

    def preview_fit_enabled(self) -> bool:
        return self._preview_fit

    def select_previous_action(self) -> bool:
        row = self.actions_list.currentRow()
        if row <= 0:
            return False
        self.actions_list.setCurrentRow(row - 1)
        return True

    def select_next_action(self) -> bool:
        row = self.actions_list.currentRow()
        if row < 0 or row + 1 >= self.actions_list.count():
            return False
        self.actions_list.setCurrentRow(row + 1)
        return True

    def select_next_review_action(self) -> bool:
        if self._session_status is None:
            return False
        current_id = self.selected_action_id()
        items = list(self._filtered_items())
        if not any(item.needs_review for item in items):
            items = [item for item in self._session_status.items if item.needs_review]
        if not items:
            return False
        start_index = -1
        for index, item in enumerate(items):
            if item.action_id == current_id:
                start_index = index
                break
        ordered = items[start_index + 1 :] + items[: start_index + 1]
        for item in ordered:
            if item.needs_review and self.select_action(item.action_id):
                return True
        return False

    def zoom_in_preview(self) -> None:
        self._preview_fit = False
        self._preview_zoom = min(4.0, self._preview_zoom * 1.25)
        self._update_zoom_value_label()
        self._refresh_preview_pixmap()

    def zoom_out_preview(self) -> None:
        self._preview_fit = False
        self._preview_zoom = max(0.25, self._preview_zoom / 1.25)
        self._update_zoom_value_label()
        self._refresh_preview_pixmap()

    def fit_preview(self) -> None:
        self._preview_fit = True
        self._update_zoom_value_label()
        self._refresh_preview_pixmap()

    def accept_current(self) -> None:
        self._record_decision("accepted")

    def reject_current(self) -> None:
        self._record_decision("rejected")

    def reset_bbox_editor(self) -> None:
        self._populate_bbox_editor(self._selected_candidate())

    def request_retry(self) -> None:
        if self._recording_dir is None:
            return
        self.retry_requested.emit(
            {
                "recording_dir": str(self._recording_dir),
                "action_id": self.selected_action_id(),
            }
        )

    def request_retry_failed(self) -> None:
        if self._recording_dir is None:
            return
        action_ids = self._failed_action_ids()
        if not action_ids:
            return
        self.retry_requested.emit(
            {
                "recording_dir": str(self._recording_dir),
                "action_ids": action_ids,
                "scope": "failed",
            }
        )

    def request_cancel(self) -> None:
        if self._recording_dir is None:
            return
        self.cancel_requested.emit(
            {
                "recording_dir": str(self._recording_dir),
                "action_id": self.selected_action_id(),
            }
        )

    def request_project_import(self) -> bool:
        if self._recording_dir is None:
            return False
        export_result = self._refresh_downstream_exports()
        if export_result is None:
            self._set_project_import_button_enabled(False)
            self._refresh_labels()
            return False
        self._session_status = build_action_cv_status(
            self._recording_dir,
            write_projection=True,
        )
        self._items_by_action = {
            entry.action_id: entry for entry in self._session_status.items
        }
        self._populate_actions(self.selected_action_id())
        self._refresh_labels()
        self.project_import_requested.emit(
            {
                "recording_dir": str(self._recording_dir),
                "patch_path": str(export_result.project_graph_patch_path),
                "review_revision": export_result.review_revision,
                "status_projection": self._session_status.to_dict(),
            }
        )
        return True

    def request_llm_settings(self) -> None:
        self.settings_requested.emit({"target": "capture_action_cv_llm"})

    def set_project_import_result(self, payload: object) -> None:
        result = dict(payload or {}) if isinstance(payload, dict) else {}
        if result.get("success") is False:
            error = str(result.get("error") or self.tr("Импорт не выполнен"))
            self.import_project_button.setToolTip(error)
            self._set_status_message_for_import_error(error)
            return
        self.import_project_button.setToolTip(
            self.tr(
                "Импортировано в проект: добавлено={added}, обновлено={updated}, пропущено={skipped}"
            ).format(
                added=int(result.get("added_total") or 0),
                updated=int(result.get("updated_total") or 0),
                skipped=int(result.get("skipped_total") or 0),
            )
        )

    def set_consumer_command_result(self, payload: object) -> None:
        result = dict(payload or {}) if isinstance(payload, dict) else {}
        command = str(result.get("command") or "")
        if command == "retry":
            started = bool(result.get("started"))
            action_ids = result.get("action_ids")
            button = (
                self.retry_failed_button
                if isinstance(action_ids, list) and len(action_ids) > 1
                else self.retry_button
            )
            set_compact_icon(
                self.retry_button,
                self.tr("Повторить выбранное действие"),
                glyph="refresh",
                tooltip=(
                    self.tr("Повторный запуск Action CV consumer начат")
                    if started
                    else self.tr("Повторный запуск Action CV consumer не начат")
                ),
            )
            button.setToolTip(self.retry_button.toolTip())
        elif command == "cancel":
            cancelled = bool(result.get("cancelled"))
            self.cancel_button.setToolTip(
                self.tr("Запрос отмены Action CV consumer отправлен")
                if cancelled
                else self.tr("Нет активной обработки Action CV consumer")
            )

    def _record_decision(self, status: str) -> None:
        item = self._selected_status()
        candidate = self._selected_candidate()
        candidate_id = candidate.candidate_id if candidate is not None else (
            item.primary_candidate_id if item is not None else ""
        )
        if item is None or self._store is None or not candidate_id:
            return
        if status == "accepted":
            decision = self._store.accept(
                action_id=item.action_id,
                candidate_id=candidate_id,
                bbox=self._edited_bbox(candidate, item),
                notes=self.notes_edit.text().strip(),
            )
        else:
            decision = self._store.reject(
                action_id=item.action_id,
                candidate_id=candidate_id,
                notes=self.notes_edit.text().strip(),
            )
        self.notes_edit.clear()
        self._refresh_downstream_exports()
        self._session_status = build_action_cv_status(
            self._recording_dir,
            write_projection=True,
        )
        self._items_by_action = {
            entry.action_id: entry for entry in self._session_status.items
        }
        self._populate_actions(item.action_id)
        self.decision_recorded.emit(decision.to_dict())
        self.status_changed.emit(self._session_status.to_dict())
        self.local_history_changed.emit()

    def _populate_actions(self, preferred_action_id: str = "") -> None:
        self.actions_list.clear()
        if self._session_status is None:
            self._update_action_navigation()
            self._update_actions_footer()
            return
        for item in self._filtered_items():
            list_item = QListWidgetItem(self._action_list_text(item), self.actions_list)
            list_item.setToolTip(item.tooltip)
            list_item.setData(Qt.ItemDataRole.UserRole, item.action_id)
        if self.actions_list.count() <= 0:
            self._show_action_details(None)
            self._update_action_navigation()
            self._update_actions_footer()
            return
        if preferred_action_id and self.select_action(preferred_action_id):
            self._update_action_navigation()
            self._update_actions_footer()
            return
        self.actions_list.setCurrentRow(0)
        self._update_action_navigation()
        self._update_actions_footer()

    def _action_list_text(self, item: ActionCvActionUiStatus) -> str:
        return self.tr("{action} · {status} · {candidates} кандидатов").format(
            action=item.action_id,
            status=item.label,
            candidates=item.candidates_total,
        )

    def _refresh_labels(self) -> None:
        session = self._session_status
        if session is None:
            self._set_empty_state()
            return
        summary = (
            self.tr(
                "{status}: действий={actions}, к review={review}, принято={accepted}, ошибок={failed}"
            ).format(
                status=session.label,
                actions=session.actions_total,
                review=session.review_total,
                accepted=session.accepted_total,
                failed=session.failed_total,
            )
        )
        if self._last_export_error:
            summary += "\n" + self.tr("Ошибка экспорта: {error}").format(
                error=self._last_export_error
            )
        self.summary_label.setText(summary)
        self._update_actions_footer()
        self._show_action_details(self._selected_status())

    def _on_current_item_changed(
        self,
        current: QListWidgetItem | None,
        previous: QListWidgetItem | None,
    ) -> None:
        del previous
        action_id = str(current.data(Qt.ItemDataRole.UserRole) or "") if current else ""
        action_status = self._items_by_action.get(action_id)
        self._show_action_details(action_status)
        self._update_action_navigation()
        self.selection_changed.emit(action_status.to_dict() if action_status else {})

    def _on_filter_changed(self, index: int) -> None:
        action_filter = str(self.action_filter_combo.itemData(index) or "all")
        if action_filter == self._action_filter:
            return
        self._action_filter = action_filter
        self._populate_actions(self.selected_action_id())
        self._refresh_labels()

    def _show_action_details(self, item: ActionCvActionUiStatus | None) -> None:
        if item is None:
            self.details_label.setText(self._empty_details_text())
            self._show_preview(None)
            self._show_decision_debug(None)
            self._populate_candidate_selector(None)
            self._populate_bbox_editor(None)
            self._set_review_buttons_enabled(False)
            self._update_action_navigation()
            return
        self._show_preview(item)
        self._show_decision_debug(item)
        self._populate_candidate_selector(item)
        candidate = self._selected_candidate()
        candidate_id = candidate.candidate_id if candidate is not None else item.primary_candidate_id
        self.details_label.setText(
            self.tr(
                "Действие: {action}\n"
                "Статус: {status}\n"
                "Кандидат: {candidate}\n"
                "Кандидатов: {candidates}\n"
                "План: {plan}\n"
                "Методы: {methods}\n"
                "Уверенность: {confidence}\n"
                "BBox: {bbox}\n"
                "Фаза кадра: {phase}\n"
                "Риски: {risks}\n"
                "Ошибок: {errors}, предупреждений: {warnings}"
            ).format(
                action=item.action_id,
                status=item.label,
                candidate=candidate_id or "-",
                candidates=item.candidates_total,
                plan=item.latest_plan_id or "-",
                methods=self._method_summary(item, candidate),
                confidence=_format_score(
                    candidate.score if candidate is not None else item.metadata.get("primary_candidate_score")
                ),
                bbox=_format_bbox(_candidate_bbox_payload(candidate, item)),
                phase=(
                    candidate.frame_phase
                    if candidate is not None
                    else str(item.metadata.get("primary_candidate_frame_phase") or "-")
                ),
                risks=self._risk_summary(item, candidate),
                errors=item.diagnostics_errors,
                warnings=item.diagnostics_warnings,
            )
        )
        self._populate_bbox_editor(candidate or item)
        self._set_review_buttons_enabled(bool(candidate_id))
        self._set_project_import_button_enabled(self._has_exported_candidates())
        self._update_action_navigation()

    def _selected_status(self) -> ActionCvActionUiStatus | None:
        action_id = self.selected_action_id()
        return self._items_by_action.get(action_id)

    def _set_empty_state(self) -> None:
        self.summary_label.setText(self.tr("Проверка разметки действий"))
        self.details_label.setText(self.tr("Нет предложений разметки действий для проверки"))
        self._show_preview(None)
        self._show_decision_debug(None)
        self._set_review_buttons_enabled(False)
        self._set_retry_buttons_enabled(False)
        self._populate_candidate_selector(None)
        self._populate_bbox_editor(None)
        self._update_action_navigation()
        self._update_actions_footer()

    def _set_review_buttons_enabled(self, enabled: bool) -> None:
        self.accept_button.setEnabled(bool(enabled))
        self.reject_button.setEnabled(bool(enabled))
        if not enabled:
            self._set_bbox_editor_enabled(False)
        self._set_project_import_button_enabled(self._has_exported_candidates())
        self._set_retry_buttons_enabled(self._recording_dir is not None)

    def _populate_candidate_selector(self, item: ActionCvActionUiStatus | None) -> None:
        preferred_candidate_id = self.selected_candidate_id()
        candidates = self._candidates_for_action(item) if item is not None else ()
        if not preferred_candidate_id and item is not None:
            preferred_candidate_id = item.primary_candidate_id
        self._current_candidates = tuple(candidates)
        self.candidate_combo.blockSignals(True)
        self.candidate_combo.clear()
        for index, candidate in enumerate(self._current_candidates, start=1):
            self.candidate_combo.addItem(_candidate_combo_label(candidate, index), candidate.candidate_id)
        selected_index = -1
        for index, candidate in enumerate(self._current_candidates):
            if candidate.candidate_id == preferred_candidate_id:
                selected_index = index
                break
        if selected_index < 0 and self._current_candidates:
            selected_index = 0
        if selected_index >= 0:
            self.candidate_combo.setCurrentIndex(selected_index)
        self.candidate_combo.blockSignals(False)
        self.candidate_combo.setEnabled(len(self._current_candidates) > 1)

    def selected_candidate_id(self) -> str:
        return str(self.candidate_combo.currentData() or "")

    def _selected_candidate(self) -> ActionTargetCandidate | None:
        candidate_id = self.selected_candidate_id()
        for candidate in self._current_candidates:
            if candidate.candidate_id == candidate_id:
                return candidate
        return self._current_candidates[0] if self._current_candidates else None

    def _on_candidate_changed(self, index: int) -> None:
        del index
        item = self._selected_status()
        if item is None:
            self._populate_bbox_editor(None)
            return
        self._show_action_details(item)

    def _populate_bbox_editor(
        self,
        source: ActionTargetCandidate | ActionCvActionUiStatus | None,
    ) -> None:
        bbox = _rect_from_bbox_payload(_bbox_payload_from_source(source))
        candidate_id = _candidate_id_from_source(source)
        enabled = bool(candidate_id and bbox is not None)
        if bbox is not None:
            self._bbox_space = bbox.space
            values = (
                int(round(max(0.0, bbox.x))),
                int(round(max(0.0, bbox.y))),
                max(1, int(round(bbox.width))),
                max(1, int(round(bbox.height))),
            )
        else:
            values = (0, 0, 1, 1)
        for spin, value in zip(
            (
                self.bbox_x_spin,
                self.bbox_y_spin,
                self.bbox_w_spin,
                self.bbox_h_spin,
            ),
            values,
        ):
            spin.blockSignals(True)
            spin.setValue(value)
            spin.blockSignals(False)
        self._set_bbox_editor_enabled(enabled)

    def _set_bbox_editor_enabled(self, enabled: bool) -> None:
        for widget in (
            self.bbox_x_label,
            self.bbox_y_label,
            self.bbox_w_label,
            self.bbox_h_label,
            self.bbox_x_spin,
            self.bbox_y_spin,
            self.bbox_w_spin,
            self.bbox_h_spin,
            self.bbox_reset_button,
        ):
            widget.setEnabled(bool(enabled))

    def _edited_bbox(
        self,
        candidate: ActionTargetCandidate | None,
        item: ActionCvActionUiStatus,
    ) -> Rect | None:
        if not self.bbox_x_spin.isEnabled():
            return _rect_from_bbox_payload(_candidate_bbox_payload(candidate, item))
        return Rect(
            float(self.bbox_x_spin.value()),
            float(self.bbox_y_spin.value()),
            float(max(1, self.bbox_w_spin.value())),
            float(max(1, self.bbox_h_spin.value())),
            self._bbox_space or "capture_frame_px",
        )

    def _set_project_import_button_enabled(self, enabled: bool) -> None:
        self.import_project_button.setEnabled(bool(enabled))

    def _set_retry_buttons_enabled(self, enabled: bool) -> None:
        self.retry_button.setEnabled(bool(enabled))
        self.retry_failed_button.setEnabled(bool(enabled and self._failed_action_ids()))
        self.cancel_button.setEnabled(bool(enabled))

    def _update_action_navigation(self) -> None:
        row = self.actions_list.currentRow()
        count = self.actions_list.count()
        self.previous_action_button.setEnabled(row > 0)
        self.next_action_button.setEnabled(0 <= row < count - 1)
        self.next_review_button.setEnabled(self._has_next_review_action())

    def _has_next_review_action(self) -> bool:
        if self._session_status is None:
            return False
        current_id = self.selected_action_id()
        return any(
            item.needs_review and item.action_id != current_id
            for item in self._session_status.items
        )

    def _update_actions_footer(self) -> None:
        session = self._session_status
        if session is None:
            self.actions_footer_label.setText(self.tr("0 действий"))
            return
        visible = len(tuple(self._filtered_items()))
        self.actions_footer_label.setText(
            self.tr("Показано {visible} из {total}").format(
                visible=visible,
                total=session.actions_total,
            )
        )

    def _populate_filter_combo(self) -> None:
        current = self._action_filter
        self.action_filter_combo.blockSignals(True)
        self.action_filter_combo.clear()
        self.action_filter_combo.addItem(self.tr("Все действия"), "all")
        self.action_filter_combo.addItem(self.tr("К review"), "review")
        self.action_filter_combo.addItem(self.tr("Принятые"), "accepted")
        self.action_filter_combo.addItem(self.tr("Ошибки"), "failed")
        index = self.action_filter_combo.findData(current)
        self.action_filter_combo.setCurrentIndex(max(0, index))
        self.action_filter_combo.blockSignals(False)

    def _filtered_items(self) -> tuple[ActionCvActionUiStatus, ...]:
        session = self._session_status
        if session is None:
            return ()
        if self._action_filter == "review":
            return tuple(item for item in session.items if item.needs_review)
        if self._action_filter == "accepted":
            return tuple(
                item
                for item in session.items
                if item.status in {"accepted", "exported"}
            )
        if self._action_filter == "failed":
            return tuple(item for item in session.items if item.failed)
        return session.items

    def _empty_details_text(self) -> str:
        if self._session_status is None:
            return self.tr("Нет данных для разметки")
        if self.actions_list.count() <= 0:
            return self.tr("В выбранном фильтре нет действий")
        return self.tr("Нет выбранного действия")

    def _failed_action_ids(self) -> list[str]:
        session = self._session_status
        if session is None:
            return []
        return [
            item.action_id
            for item in session.items
            if item.failed and item.action_id
        ]

    def _has_exported_candidates(self) -> bool:
        session = self._session_status
        if session is None:
            return False
        return any(item.exported_total > 0 for item in session.items)

    def _candidates_for_action(
        self,
        item: ActionCvActionUiStatus,
    ) -> tuple[ActionTargetCandidate, ...]:
        if self._recording_dir is None:
            return ()
        layout = ActionCvArtifactLayout.for_recording(self._recording_dir)
        run = _read_latest_action_run(layout, item.action_id, item.latest_run_id)
        if run is None:
            return ()
        return tuple(run.candidates)

    def _refresh_downstream_exports(self):
        if self._recording_dir is None:
            return None
        try:
            result = ActionCvAcceptedCandidateExporter.for_recording(
                self._recording_dir
            ).export()
        except Exception as exc:
            logger.exception(
                "Action CV downstream export failed: recording_dir=%s",
                self._recording_dir,
            )
            self._last_export_error = str(exc) or type(exc).__name__
            self.import_project_button.setToolTip(
                self.tr("Импорт заблокирован: экспорт не обновлён — {error}").format(
                    error=self._last_export_error
                )
            )
            self._set_project_import_button_enabled(False)
            return None
        self._last_export_error = ""
        self.import_project_button.setToolTip(
            self.tr("Добавить экспортированные Action CV targets в текущий граф проекта")
        )
        return result

    def _set_status_message_for_import_error(self, error: str) -> None:
        self._last_export_error = str(error or self.tr("Импорт не выполнен"))
        self._set_project_import_button_enabled(False)
        self._refresh_labels()

    def _show_preview(self, item: ActionCvActionUiStatus | None) -> None:
        paths = self._preview_paths_for_item(item)
        self._set_preview_sources(paths)

    def _show_decision_debug(self, item: ActionCvActionUiStatus | None) -> None:
        if item is None or self._recording_dir is None:
            self.decision_debug_view.set_empty_message(
                self.tr("Выберите действие, чтобы увидеть запрос, ответ VLM и trace")
            )
            return
        try:
            payload = build_action_cv_llm_debug_payload(
                self._recording_dir,
                item.action_id,
                latest_plan_id=item.latest_plan_id,
                latest_run_id=item.latest_run_id,
            )
        except Exception as exc:
            self.decision_debug_view.set_payload(
                {
                    "runtime_trace": {
                        "title": self.tr("Не удалось прочитать debug-артефакты"),
                        "text": str(exc),
                    }
                }
            )
            return
        self.decision_debug_view.set_empty_message(self.tr("Нет данных"))
        self.decision_debug_view.set_payload(payload)

    def _set_preview_sources(self, paths: dict[str, Path]) -> None:
        preferred_key = self._current_preview_key()
        self._preview_paths = {}
        self._preview_pixmaps = {}
        for key in self._preview_tab_keys:
            path = paths.get(key)
            label = self._preview_labels[key]
            label.clear()
            label.setToolTip("")
            if path is None:
                label.setText(self.tr("Артефакт недоступен"))
                self._fit_empty_label(key)
                continue
            pixmap = QPixmap(str(path))
            if pixmap.isNull():
                label.setText(self.tr("Артефакт недоступен"))
                self._fit_empty_label(key)
                continue
            self._preview_paths[key] = path
            self._preview_pixmaps[key] = pixmap
            label.setText("")
            label.setToolTip(str(path))

        selected_key = self._preferred_preview_key(preferred_key)
        self.preview_tabs.blockSignals(True)
        self.preview_tabs.setCurrentIndex(self._preview_tab_keys.index(selected_key))
        self.preview_tabs.blockSignals(False)
        self._sync_current_preview()
        self._refresh_preview_pixmap()

    def _refresh_preview_pixmap(self) -> None:
        for key, pixmap in self._preview_pixmaps.items():
            if pixmap.isNull():
                continue
            label = self._preview_labels[key]
            scroll_area = self._preview_scroll_areas[key]
            if self._preview_fit:
                target_size = scroll_area.viewport().contentsRect().size()
                scaled = _scaled_to_fit(pixmap, target_size)
            else:
                scaled = pixmap.scaled(
                    max(1, int(round(pixmap.width() * self._preview_zoom))),
                    max(1, int(round(pixmap.height() * self._preview_zoom))),
                    Qt.AspectRatioMode.KeepAspectRatio,
                    Qt.TransformationMode.SmoothTransformation,
                )
            if scaled.isNull():
                label.setPixmap(pixmap)
                label.setFixedSize(pixmap.size())
                continue
            label.setPixmap(scaled)
            label.setFixedSize(scaled.size())

    def _preview_paths_for_item(
        self,
        item: ActionCvActionUiStatus | None,
    ) -> dict[str, Path]:
        if item is None or self._recording_dir is None:
            return {}
        layout = ActionCvArtifactLayout.for_recording(self._recording_dir)
        paths: dict[str, Path] = {}
        refs = item.metadata.get("latest_run_artifact_refs", {})
        if isinstance(refs, dict):
            overlay = _resolve_artifact_ref(layout.root, refs.get("overlay"))
            mask = _resolve_artifact_ref(layout.root, refs.get("candidate_bbox_mask"))
            if overlay is not None:
                paths["overlay"] = overlay
            if mask is not None:
                paths["mask"] = mask
        paths.update(self._bundle_frame_paths(layout, item.action_id))
        return paths

    def _bundle_frame_paths(
        self,
        layout: ActionCvArtifactLayout,
        action_id: str,
    ) -> dict[str, Path]:
        bundle = _read_action_bundle(layout, action_id)
        if bundle is None:
            return {}
        paths: dict[str, Path] = {}
        for key in ("before", "action", "after"):
            for frame in bundle.frames_for_phase(key):
                path = _resolve_artifact_ref(layout.root, frame.path)
                if path is not None:
                    paths[key] = path
                    break
        return paths

    def _method_summary(
        self,
        item: ActionCvActionUiStatus,
        candidate: ActionTargetCandidate | None = None,
    ) -> str:
        methods = self._plan_step_types(item)
        primary_method = str(
            candidate.method
            if candidate is not None
            else item.metadata.get("primary_candidate_method")
            or ""
        ).strip()
        if primary_method:
            methods.append(primary_method)
        deduped = []
        for method in methods:
            if method and method not in deduped:
                deduped.append(method)
        return ", ".join(deduped) if deduped else "-"

    def _plan_step_types(self, item: ActionCvActionUiStatus) -> list[str]:
        if self._recording_dir is None:
            return []
        refs = item.metadata.get("latest_run_artifact_refs", {})
        if not isinstance(refs, dict):
            return []
        layout = ActionCvArtifactLayout.for_recording(self._recording_dir)
        plan_path = _resolve_artifact_ref(layout.root, refs.get("plan"))
        if plan_path is None:
            return []
        try:
            payload = json.loads(plan_path.read_text(encoding="utf-8"))
        except Exception:
            return []
        if not isinstance(payload, dict):
            return []
        return [
            str(step.get("step_type") or step.get("type") or "").strip()
            for step in payload.get("steps", [])
            if isinstance(step, dict)
            and str(step.get("step_type") or step.get("type") or "").strip()
        ]

    def _risk_summary(
        self,
        item: ActionCvActionUiStatus,
        candidate: ActionTargetCandidate | None = None,
    ) -> str:
        risks: list[str] = []
        evidence = (
            dict(candidate.evidence)
            if candidate is not None
            else item.metadata.get("primary_candidate_evidence")
        )
        if isinstance(evidence, dict):
            if evidence.get("contains_action_point") is False:
                risks.append(self.tr("точка вне bbox"))
            distance = evidence.get("distance_to_action_point_px")
            if distance not in (None, ""):
                try:
                    if float(distance) > 24.0:
                        risks.append(self.tr("далеко от действия"))
                except (TypeError, ValueError):
                    pass
        labels = (
            dict(candidate.labels)
            if candidate is not None
            else item.metadata.get("primary_candidate_labels")
        )
        if isinstance(labels, dict):
            target_kind = str(labels.get("target_kind") or "").strip()
            if target_kind in {"unknown", "ambiguous"}:
                risks.append(self.tr("тип цели не определен"))
        diagnostic_codes = (
            [diagnostic.code for diagnostic in candidate.diagnostics]
            if candidate is not None
            else item.metadata.get("primary_candidate_diagnostic_codes")
        )
        if isinstance(diagnostic_codes, list):
            risks.extend(str(code) for code in diagnostic_codes if code)
        if item.diagnostics_errors:
            risks.append(self.tr("есть ошибки diagnostics"))
        elif item.diagnostics_warnings:
            risks.append(self.tr("есть предупреждения diagnostics"))
        return ", ".join(dict.fromkeys(risks)) if risks else self.tr("нет")

    def _preferred_preview_key(self, preferred_key: str) -> str:
        if preferred_key in self._preview_paths:
            return preferred_key
        for key in ("overlay", "action", "before", "after", "mask"):
            if key in self._preview_paths:
                return key
        return "overlay"

    def _current_preview_key(self) -> str:
        index = self.preview_tabs.currentIndex()
        if 0 <= index < len(self._preview_tab_keys):
            return self._preview_tab_keys[index]
        return "overlay"

    def _sync_current_preview(self) -> None:
        key = self._current_preview_key()
        self._preview_path = self._preview_paths.get(key)
        self._preview_pixmap = self._preview_pixmaps.get(key)

    def _on_preview_tab_changed(self, index: int) -> None:
        del index
        self._sync_current_preview()
        self._refresh_preview_pixmap()

    def _fit_empty_label(self, key: str) -> None:
        label = self._preview_labels[key]
        scroll_area = self._preview_scroll_areas[key]
        size = scroll_area.viewport().contentsRect().size()
        if size.width() <= 0 or size.height() <= 0:
            size = QSize(240, 180)
        label.setFixedSize(size)

    def _update_zoom_value_label(self) -> None:
        if self._preview_fit:
            self.zoom_value_label.setText(self.tr("Вписано"))
        else:
            self.zoom_value_label.setText(f"{int(round(self._preview_zoom * 100))}%")

    def _set_preview_tab_text(self, key: str, text: str) -> None:
        if key not in self._preview_tab_keys:
            return
        self.preview_tabs.setTabText(self._preview_tab_keys.index(key), text)

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        self._refresh_preview_pixmap()


def _read_action_bundle(
    layout: ActionCvArtifactLayout,
    action_id: str,
) -> ActionBundle | None:
    paths = (
        layout.bundle_path(action_id),
        layout.bundles_dir / f"{_safe_name(action_id)}.json",
    )
    seen: set[Path] = set()
    for bundle_path in paths:
        if bundle_path in seen or not bundle_path.exists():
            continue
        seen.add(bundle_path)
        try:
            payload = json.loads(bundle_path.read_text(encoding="utf-8"))
        except Exception:
            continue
        if not isinstance(payload, dict):
            continue
        try:
            return ActionBundle.from_dict(payload)
        except Exception:
            continue
    return None


def _read_latest_action_run(
    layout: ActionCvArtifactLayout,
    action_id: str,
    run_id: str = "",
) -> ActionCvRun | None:
    if not run_id:
        return None
    run_dir_names = _unique_names(
        _compact_path_name(action_id),
        _safe_name(action_id),
    )
    run_file_names = _unique_names(
        _compact_artifact_filename(run_id, extension="json"),
        f"{_safe_name(run_id)}.json",
    )
    for run_dir_name in run_dir_names:
        run_dir = layout.runs_dir / run_dir_name
        if not run_dir.exists():
            continue
        for run_file_name in run_file_names:
            run = _read_action_run(run_dir / run_file_name)
            if run is not None:
                return run
    return None


def _read_action_run(path: Path) -> ActionCvRun | None:
    if not path.exists():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except Exception:
        return None
    if not isinstance(payload, dict):
        return None
    try:
        return ActionCvRun.from_dict(payload)
    except Exception:
        return None


def _resolve_artifact_ref(layout_root: Path, raw_ref: object) -> Path | None:
    raw = str(raw_ref or "").strip()
    if not raw:
        return None
    path = Path(raw)
    if not path.is_absolute():
        path = layout_root / path
    return path if path.exists() else None


def _scaled_to_fit(pixmap: QPixmap, target_size: QSize) -> QPixmap:
    if target_size.width() <= 0 or target_size.height() <= 0:
        return pixmap
    return pixmap.scaled(
        target_size,
        Qt.AspectRatioMode.KeepAspectRatio,
        Qt.TransformationMode.SmoothTransformation,
    )


def _format_score(raw_score: object) -> str:
    try:
        score = float(raw_score)
    except (TypeError, ValueError):
        return "-"
    return f"{score:.2f}"


def _format_bbox(raw_bbox: object) -> str:
    if not isinstance(raw_bbox, dict) or not raw_bbox:
        return "-"
    x = raw_bbox.get("x", "-")
    y = raw_bbox.get("y", "-")
    width = raw_bbox.get("width", raw_bbox.get("w", "-"))
    height = raw_bbox.get("height", raw_bbox.get("h", "-"))
    space = str(raw_bbox.get("space") or "").strip()
    suffix = f" {space}" if space else ""
    return f"x={x}, y={y}, w={width}, h={height}{suffix}"


def _candidate_combo_label(candidate: ActionTargetCandidate, index: int) -> str:
    score = _format_score(candidate.score)
    method = candidate.method or "-"
    bbox = _format_bbox(candidate.bbox.to_dict() if candidate.bbox is not None else {})
    return f"{index}. {score} · {method} · {bbox}"


def _candidate_bbox_payload(
    candidate: ActionTargetCandidate | None,
    item: ActionCvActionUiStatus,
) -> dict:
    if candidate is not None and candidate.bbox is not None:
        return candidate.bbox.to_dict()
    raw = item.metadata.get("primary_candidate_bbox")
    return dict(raw) if isinstance(raw, dict) else {}


def _bbox_payload_from_source(
    source: ActionTargetCandidate | ActionCvActionUiStatus | None,
) -> dict:
    if isinstance(source, ActionTargetCandidate):
        return source.bbox.to_dict() if source.bbox is not None else {}
    if isinstance(source, ActionCvActionUiStatus):
        raw = source.metadata.get("primary_candidate_bbox")
        return dict(raw) if isinstance(raw, dict) else {}
    return {}


def _candidate_id_from_source(
    source: ActionTargetCandidate | ActionCvActionUiStatus | None,
) -> str:
    if isinstance(source, ActionTargetCandidate):
        return source.candidate_id
    if isinstance(source, ActionCvActionUiStatus):
        return source.primary_candidate_id
    return ""


def _rect_from_bbox_payload(raw_bbox: object) -> Rect | None:
    if not isinstance(raw_bbox, dict) or not raw_bbox:
        return None
    try:
        return Rect.from_dict(raw_bbox)
    except Exception:
        return None


def _safe_name(value: str) -> str:
    cleaned = "".join(
        char if char.isalnum() or char in {"-", "_"} else "_"
        for char in str(value or "")
    )
    return cleaned.strip("_") or "item"
def _unique_names(*values: str) -> tuple[str, ...]:
    return tuple(dict.fromkeys(str(value) for value in values if str(value)))
