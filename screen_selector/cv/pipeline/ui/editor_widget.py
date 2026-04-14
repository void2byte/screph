from __future__ import annotations

import logging
from typing import Any, Dict, List, Optional

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QAbstractItemView,
    QCheckBox,
    QComboBox,
    QHBoxLayout,
    QListWidget,
    QListWidgetItem,
    QMenu,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..auto_tune import auto_tune_step, get_step_auto_button_text
from ..compatibility import (
    analyze_pipeline_spec,
    get_insertion_candidate_reports,
)
from ..models import PipelineSpec, StepSpec, new_step
from ...panel.constants import (
    get_current_algo_mode_key,
)
from ..persistence import (
    load_pipeline_spec,
    save_pipeline_spec,
    save_user_pipeline_preset,
)
from ..registry import (
    get_step_definitions_from_registry,
    get_step_descriptors_from_registry,
    merge_params_with_defaults,
)
from ...auto_tune.ui import open_llm_settings
from ...widgets import CollapsibleGroup
from . import editor_auto_tune
from . import editor_presets
from . import editor_step_windows
from .descriptor_presenter import build_descriptor_tooltip
from .step_card import StepCardWidget
from .step_previews import StepPreviewsPanel
from .steps_list import StepsListWidget

logger = logging.getLogger(__name__)


class PipelineEditor(QWidget):
    changed = Signal()

    def __init__(self, panel, parent: Optional[QWidget] = None):
        super().__init__(parent or panel)
        self._panel = panel
        self._spec = PipelineSpec()
        self._selected_step_id: Optional[str] = None
        self._apply_on_fly = True
        self._collapsed_steps: Dict[str, bool] = {}
        self._step_items: Dict[str, QListWidgetItem] = {}
        self._step_cards: Dict[str, StepCardWidget] = {}
        self._step_settings_windows: Dict[str, object] = {}
        self._step_compatibility: Dict[str, object] = {}

        root = QHBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        left = QVBoxLayout()
        left.setSpacing(4)
        root.addLayout(left, 1)

        presets_row = QHBoxLayout()
        presets_row.setSpacing(4)
        left.addLayout(presets_row)

        self.preset_box = QComboBox(self)
        self.save_preset_btn = QPushButton(self.tr("Сохранить пресет"), self)
        self.delete_preset_btn = QPushButton(self.tr("Удалить"), self)
        self.export_presets_btn = QPushButton(self.tr("Экспорт"), self)
        self.import_presets_btn = QPushButton(self.tr("Импорт"), self)
        presets_row.addWidget(self.preset_box, 1)
        presets_row.addWidget(self.save_preset_btn)
        presets_row.addWidget(self.delete_preset_btn)
        presets_row.addWidget(self.export_presets_btn)
        presets_row.addWidget(self.import_presets_btn)
        self.save_preset_btn.setText(self.tr("Сохранить пресет"))
        self.delete_preset_btn.setText(self.tr("Удалить пресет"))
        self.export_presets_btn.setText(self.tr("Экспорт пресетов"))
        self.import_presets_btn.setText(self.tr("Импорт пресетов"))
        presets_row.setContentsMargins(0, 0, 0, 0)
        presets_row.setSpacing(0)

        self.presets_group = CollapsibleGroup(self.tr("Пресеты пайплайна"), parent=self)
        self.presets_group.setExpanded(False)
        presets_body = QVBoxLayout()
        presets_body.setContentsMargins(0, 0, 0, 0)
        presets_body.setSpacing(4)

        presets_main_row = QHBoxLayout()
        presets_main_row.setContentsMargins(0, 0, 0, 0)
        presets_main_row.setSpacing(4)
        presets_main_row.addWidget(self.preset_box, 1)
        presets_main_row.addWidget(self.save_preset_btn)
        presets_main_row.addWidget(self.delete_preset_btn)
        presets_body.addLayout(presets_main_row)

        presets_io_row = QHBoxLayout()
        presets_io_row.setContentsMargins(0, 0, 0, 0)
        presets_io_row.setSpacing(4)
        presets_io_row.addWidget(self.export_presets_btn)
        presets_io_row.addWidget(self.import_presets_btn)
        presets_io_row.addStretch()
        presets_body.addLayout(presets_io_row)

        self.presets_group.setContentLayout(presets_body)
        left.addWidget(self.presets_group)

        auto_row = QHBoxLayout()
        auto_row.setSpacing(4)
        left.addLayout(auto_row)
        self.auto_apply_auto_tune_chk = QCheckBox(self.tr("Авто применять автоподбор"), self)
        auto_row.addWidget(self.auto_apply_auto_tune_chk)
        auto_row.addStretch()
        self.apply_pipeline_btn = QPushButton(self.tr("Применить"), self)
        self.apply_pipeline_btn.setMaximumWidth(110)
        auto_row.addWidget(self.apply_pipeline_btn)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(4)
        left.addLayout(btn_row)

        self.add_btn = QPushButton(self.tr("Добавить шаг"), self)
        self.remove_btn = QPushButton(self.tr("Удалить"), self)
        self.up_btn = QPushButton(self.tr("↑"), self)
        self.down_btn = QPushButton(self.tr("↓"), self)
        self.up_btn.setMaximumWidth(36)
        self.down_btn.setMaximumWidth(36)

        btn_row.addWidget(self.add_btn)
        btn_row.addWidget(self.remove_btn)
        btn_row.addStretch()
        btn_row.addWidget(self.up_btn)
        btn_row.addWidget(self.down_btn)

        self.steps_list = StepsListWidget(self._on_steps_reordered, self)
        self.steps_list.setSelectionMode(QListWidget.SelectionMode.SingleSelection)
        self.steps_list.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.steps_list.setDragDropMode(QAbstractItemView.DragDropMode.InternalMove)
        self.steps_list.setDragDropOverwriteMode(False)
        self.steps_list.setDefaultDropAction(Qt.DropAction.MoveAction)
        self.steps_list.setDragEnabled(True)
        self.steps_list.setAcceptDrops(True)
        self.steps_list.setDropIndicatorShown(True)
        self.steps_list.setSpacing(6)
        self.steps_list.setStyleSheet(
            """
            QListWidget {
                background: transparent;
                outline: none;
            }
            """
        )
        left.addWidget(self.steps_list, 1)

        right = QVBoxLayout()
        right.setSpacing(4)
        root.addLayout(right, 2)

        self.step_auto_btn = QPushButton(get_step_auto_button_text(self._panel), self)
        self.step_llm_btn = QPushButton(self.tr("LLM"), self)
        self.step_auto_btn.setMaximumWidth(110)
        self.step_llm_btn.setMaximumWidth(60)
        actions_row = QHBoxLayout()
        actions_row.setSpacing(4)
        actions_row.addStretch()
        actions_row.addWidget(self.step_auto_btn)
        actions_row.addWidget(self.step_llm_btn)
        right.addLayout(actions_row)

        self.step_previews = StepPreviewsPanel(self)
        right.addWidget(self.step_previews, 1)

        self.add_btn.clicked.connect(self._on_add_step_clicked)
        self.remove_btn.clicked.connect(self._on_remove_step_clicked)
        self.up_btn.clicked.connect(self._on_move_step_up)
        self.down_btn.clicked.connect(self._on_move_step_down)
        self.steps_list.currentItemChanged.connect(self._on_current_item_changed)
        self.steps_list.customContextMenuRequested.connect(self._on_steps_context_menu)
        self.preset_box.currentIndexChanged.connect(self._on_preset_changed)
        self.save_preset_btn.clicked.connect(self._on_save_preset_clicked)
        self.delete_preset_btn.clicked.connect(self._on_delete_preset_clicked)
        self.export_presets_btn.clicked.connect(self._on_export_presets_clicked)
        self.import_presets_btn.clicked.connect(self._on_import_presets_clicked)
        self.step_auto_btn.clicked.connect(self._on_step_auto_tune_clicked)
        self.step_llm_btn.clicked.connect(self._on_step_llm_settings_clicked)
        self.auto_apply_auto_tune_chk.toggled.connect(self._on_auto_apply_auto_tune_toggled)
        self.apply_pipeline_btn.clicked.connect(self._on_apply_pipeline_clicked)
        self.changed.connect(self._on_changed)

        self._delete_shortcut = QShortcut(QKeySequence.StandardKey.Delete, self.steps_list)
        self._delete_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self._delete_shortcut.activated.connect(self._on_remove_step_clicked)

        try:
            self._panel.result_ready.connect(self._on_panel_result_ready)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to connect panel.result_ready", exc_info=exc)

        self._load_initial()
        self._update_presets_group_title()

    def get_spec(self) -> PipelineSpec:
        return self._spec

    def set_spec(self, spec: PipelineSpec, silent: bool = False) -> None:
        self._close_all_step_settings_windows()
        self._spec = spec or PipelineSpec()
        self._enforce_text_ocr_last()
        self._sync_auto_apply_auto_tune_chk()
        self._reload_list(select_first=True)
        if not silent:
            self._notify_changed()

    def _sync_auto_apply_auto_tune_chk(self) -> None:
        self.auto_apply_auto_tune_chk.blockSignals(True)
        try:
            self.auto_apply_auto_tune_chk.setChecked(
                bool(getattr(self._spec, "auto_apply_auto_tune", False))
            )
        finally:
            self.auto_apply_auto_tune_chk.blockSignals(False)

    def _load_initial(self) -> None:
        self._load_apply_on_fly()
        self._load_collapsed_steps()
        spec = load_pipeline_spec(self._panel)
        if not spec.steps:
            defs = get_step_definitions_from_registry()
            spec.steps = [
                new_step("canny", dict(defs["canny"].default_params)),
                new_step("extract_contours", dict(defs["extract_contours"].default_params)),
            ]
            save_pipeline_spec(self._panel, spec)
        self.set_spec(spec, silent=True)
        editor_presets.reload_presets(self)
        editor_presets.try_restore_last_preset(self)
        self._update_presets_group_title()

    def _load_apply_on_fly(self) -> None:
        checked = True
        try:
            sm = getattr(getattr(self._panel, "mw", None), "settings_manager", None)
            if sm:
                checked = bool(sm.get_setting("cv_panel.pipeline.apply_on_fly", True))
        except Exception as exc:
            logger.debug("PipelineEditor: failed to load apply-on-fly setting", exc_info=exc)
            checked = True
        self._apply_on_fly = bool(checked)

    def _load_collapsed_steps(self) -> None:
        data = {}
        try:
            sm = getattr(getattr(self._panel, "mw", None), "settings_manager", None)
            if sm:
                data = sm.get_setting("cv_panel.pipeline.collapsed_steps", {}) or {}
        except Exception as exc:
            logger.debug("PipelineEditor: failed to load collapsed steps state", exc_info=exc)
            data = {}
        out: Dict[str, bool] = {}
        if isinstance(data, dict):
            for k, v in data.items():
                ks = str(k or "").strip()
                if ks:
                    out[ks] = bool(v)
        self._collapsed_steps = out

    def _save_collapsed_steps(self) -> None:
        try:
            sm = getattr(getattr(self._panel, "mw", None), "settings_manager", None)
            if sm:
                sm.set_setting("cv_panel.pipeline.collapsed_steps", dict(self._collapsed_steps))
        except Exception as exc:
            logger.debug("PipelineEditor: failed to save collapsed steps state", exc_info=exc)

    def _reload_presets(self) -> None:
        editor_presets.reload_presets(self)
        self._update_presets_group_title()

    def _try_restore_last_preset(self) -> None:
        editor_presets.try_restore_last_preset(self)

    def _get_selected_preset_data(self) -> Optional[Dict[str, Any]]:
        return editor_presets.get_selected_preset_data(self)

    def _apply_preset_data(self, data: Dict[str, Any], silent: bool = False) -> None:
        editor_presets.apply_preset_data(self, data, silent=silent)
        self._update_presets_group_title()

    def _update_presets_group_title(self) -> None:
        current_title = ""
        try:
            current_title = str(self.preset_box.currentText() or "").strip()
        except Exception as exc:
            logger.debug("PipelineEditor: failed to read current preset title", exc_info=exc)
            current_title = ""
        if current_title.startswith("★ "):
            current_title = current_title[2:].strip()
        if not current_title:
            current_title = self.tr("Текущий")
        self.presets_group.setTitle(
            self.tr("Пресеты пайплайна: {name}").format(name=current_title)
        )

    def _reload_list(self, select_first: bool = False) -> None:
        steps = list(self._spec.steps or [])
        self._step_compatibility = analyze_pipeline_spec(self._spec)
        step_ids = {str(s.id) for s in steps if getattr(s, "id", None)}
        self._close_missing_step_settings_windows(step_ids)
        self.steps_list.blockSignals(True)
        try:
            self.steps_list.clear()
            self._step_items = {}
            self._step_cards = {}
            last_id = str(steps[-1].id) if steps else ""
            for step in steps:
                item = QListWidgetItem("")
                item.setData(Qt.ItemDataRole.UserRole, step.id)
                item.setFlags(
                    item.flags()
                    | Qt.ItemFlag.ItemIsSelectable
                    | Qt.ItemFlag.ItemIsEnabled
                    | Qt.ItemFlag.ItemIsDragEnabled
                )
                self.steps_list.addItem(item)
                step_id = str(step.id)
                collapsed = self._collapsed_steps.get(step_id, True)
                card = StepCardWidget(self, step, collapsed, parent=self.steps_list)
                try:
                    card.set_is_last(step_id == last_id)
                except Exception:
                    pass
                report = self._step_compatibility.get(step_id)
                if report is not None:
                    try:
                        card.set_issue_text("; ".join(list(getattr(report, "issues", []) or [])))
                    except Exception:
                        pass
                    try:
                        warning_parts = []
                        warning_parts.extend(list(getattr(report, "warnings", []) or []))
                        warning_parts.extend(list(getattr(report, "adapters", []) or []))
                        card.set_warning_text("; ".join(warning_parts))
                    except Exception:
                        pass
                descriptor = get_step_descriptors_from_registry().get(step.type)
                if descriptor is not None:
                    try:
                        card.setToolTip(build_descriptor_tooltip(descriptor, compatibility=report))
                    except Exception:
                        pass
                self.steps_list.setItemWidget(item, card)
                item.setSizeHint(card.sizeHint())
                self._step_items[step_id] = item
                self._step_cards[step_id] = card
        finally:
            self.steps_list.blockSignals(False)

        if select_first and self.steps_list.count() > 0:
            self.steps_list.setCurrentRow(0)

    def _get_step_by_id(self, step_id: str) -> Optional[StepSpec]:
        sid = str(step_id or "").strip()
        if not sid:
            return None
        for s in (self._spec.steps or []):
            if str(getattr(s, "id", "") or "") == sid:
                return s
        return None

    def _close_missing_step_settings_windows(self, keep_ids: set[str]) -> None:
        editor_step_windows.close_missing_step_settings_windows(self, keep_ids)

    def _close_all_step_settings_windows(self) -> None:
        editor_step_windows.close_all_step_settings_windows(self)

    def _close_step_settings_window(self, step_id: str) -> None:
        editor_step_windows.close_step_settings_window(self, step_id)

    def toggle_step_settings_window(self, step_id: str) -> None:
        editor_step_windows.toggle_step_settings_window(self, step_id)

    def _find_step_index_by_id(self, step_id: str) -> int:
        for i, s in enumerate(self._spec.steps):
            if s.id == step_id:
                return i
        return -1

    def _text_ocr_step_type(self) -> str:
        return "text_ocr"

    def _get_insert_index_for_new_step(self) -> int:
        step = self._get_selected_step()
        if step is not None:
            idx = self._find_step_index_by_id(step.id)
            if idx >= 0:
                return idx + 1
        insert_at = len(self._spec.steps or [])
        try:
            steps = list(self._spec.steps or [])
            if steps and str(getattr(steps[-1], "type", "") or "") == self._text_ocr_step_type():
                insert_at = max(0, len(steps) - 1)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to compute insert index around OCR tail", exc_info=exc)
            insert_at = len(self._spec.steps or [])
        return insert_at

    def _family_menu_title(self, family: str) -> str:
        mapping = {
            "image_to_mask": self.tr("Изображение -> Маска"),
            "image_to_contours": self.tr("Изображение -> Контуры"),
            "image_to_detections": self.tr("Изображение -> Детекции"),
            "image_to_elements": self.tr("Изображение -> Элементы"),
            "image_to_text": self.tr("Изображение -> Текст"),
            "prompt_segmentation": self.tr("Point Prompt"),
            "mask_to_mask": self.tr("Маска -> Маска"),
            "mask_to_contours": self.tr("Маска -> Контуры"),
            "general": self.tr("Общие"),
        }
        return mapping.get(str(family or "").strip(), self.tr("Прочее"))

    def _enforce_text_ocr_last(self) -> None:
        steps = list(self._spec.steps or [])
        ocr_indices = [
            i
            for i, s in enumerate(steps)
            if str(getattr(s, "type", "") or "") == self._text_ocr_step_type()
        ]
        if not ocr_indices:
            self._spec.steps = steps
            return
        keep_idx = max(ocr_indices)
        keep_step = steps[keep_idx]
        for i in sorted([i for i in ocr_indices if i != keep_idx], reverse=True):
            try:
                steps.pop(i)
            except Exception:
                pass
        try:
            cur_idx = next(i for i, s in enumerate(steps) if s is keep_step)
        except Exception:
            cur_idx = -1
        if cur_idx >= 0 and cur_idx != len(steps) - 1:
            try:
                steps.pop(cur_idx)
            except Exception:
                pass
            steps.append(keep_step)
        self._spec.steps = steps

    def _on_steps_reordered(self, before: List[str], after: List[str]) -> None:
        by_id: Dict[str, StepSpec] = {s.id: s for s in (self._spec.steps or [])}
        new_steps: List[StepSpec] = []
        for step_id in after:
            s = by_id.get(step_id)
            if s is not None:
                new_steps.append(s)
        if len(new_steps) != len(self._spec.steps or []):
            for s in (self._spec.steps or []):
                if s.id not in after:
                    new_steps.append(s)
        self._spec.steps = new_steps
        self._enforce_text_ocr_last()
        self._notify_changed()

    def _get_selected_step(self) -> Optional[StepSpec]:
        item = self.steps_list.currentItem()
        step_id = item.data(Qt.ItemDataRole.UserRole) if item is not None else None
        if not step_id:
            step_id = self._selected_step_id
        if not step_id:
            return None
        idx = self._find_step_index_by_id(str(step_id))
        if idx < 0:
            return None
        return self._spec.steps[idx]

    def _update_step_selection_styles(self) -> None:
        selected_id = None
        try:
            item = self.steps_list.currentItem()
            selected_id = str(item.data(Qt.ItemDataRole.UserRole) or "") if item else ""
        except Exception:
            selected_id = ""
        for step_id, card in dict(self._step_cards).items():
            try:
                card.set_selected(step_id == selected_id)
            except Exception as exc:
                logger.debug("PipelineEditor: failed to update selection style step_id=%s", step_id, exc_info=exc)

    def _on_current_item_changed(self, current: QListWidgetItem, previous: QListWidgetItem) -> None:
        try:
            self.step_auto_btn.setText(get_step_auto_button_text(self._panel))
        except Exception as exc:
            logger.debug("PipelineEditor: failed to refresh step auto button text", exc_info=exc)
        step = self._get_selected_step()
        self._selected_step_id = step.id if step else None
        self._update_step_selection_styles()

    def _on_step_param_changed(self, step_id: str, name: str, value: Any) -> None:
        idx = self._find_step_index_by_id(str(step_id))
        if idx < 0:
            return
        step = self._spec.steps[idx]
        merged = merge_params_with_defaults(step.type, dict(step.params or {}))
        merged[name] = value
        step.params = merged
        self._notify_changed()

    def _on_step_enabled_changed(self, step_id: str, enabled: bool) -> None:
        idx = self._find_step_index_by_id(str(step_id))
        if idx < 0:
            return
        self._spec.steps[idx].enabled = bool(enabled)
        self._notify_changed()

    def _on_step_collapsed_changed(self, step_id: str, collapsed: bool) -> None:
        self._collapsed_steps[str(step_id)] = bool(collapsed)
        self._save_collapsed_steps()

    def _on_preset_changed(self, index: int) -> None:
        self._update_presets_group_title()
        data = self.preset_box.itemData(index)
        if data is None:
            editor_presets.set_preset_current(self)
            self._update_presets_group_title()
            return
        if isinstance(data, dict):
            self._apply_preset_data(data, silent=False)

    def _on_save_preset_clicked(self) -> None:
        editor_presets.save_current_preset(self)

    def _on_delete_preset_clicked(self) -> None:
        editor_presets.delete_selected_preset(self)
        self._update_presets_group_title()

    def _set_preset_current(self) -> None:
        editor_presets.set_preset_current(self)
        self._update_presets_group_title()

    def _on_step_llm_settings_clicked(self) -> None:
        try:
            open_llm_settings(self._panel)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to open LLM settings from step editor", exc_info=exc)
            return

    def _on_step_auto_tune_clicked(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        ok, _params = auto_tune_step(self._panel, step)
        if not ok:
            return
        self._set_preset_current()
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()
        self._run_linear_pipeline(force_save=True)

    def _on_auto_apply_auto_tune_toggled(self, checked: bool) -> None:
        try:
            self._spec.auto_apply_auto_tune = bool(checked)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to update auto-apply-auto-tune flag", exc_info=exc)
            return

        data = self._get_selected_preset_data()
        if data and bool(data.get("builtin", False)):
            self._set_preset_current()
        elif data:
            preset_name = str(data.get("name") or "").strip()
            if preset_name:
                try:
                    save_user_pipeline_preset(self._panel, preset_name, self._spec)
                except Exception as exc:
                    logger.debug("PipelineEditor: failed to persist auto-updated user preset %s", preset_name, exc_info=exc)

        self._notify_changed()

    def _on_apply_pipeline_clicked(self) -> None:
        try:
            save_pipeline_spec(self._panel, self._spec)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to save pipeline spec before manual apply", exc_info=exc)
        self._run_linear_pipeline(force_save=True, ensure_auto_save=True)

    def _on_steps_context_menu(self, pos) -> None:
        editor_auto_tune.open_steps_context_menu(self, pos)

    def _auto_tune_steps(
        self, start_idx: int, end_idx: int, continue_on_error: bool
    ) -> None:
        editor_auto_tune.auto_tune_steps(self, start_idx, end_idx, continue_on_error)

    def _on_export_presets_clicked(self) -> None:
        editor_presets.export_presets(self)

    def _on_import_presets_clicked(self) -> None:
        editor_presets.import_presets(self)

    def _on_add_step_clicked(self) -> None:
        candidate_reports = None
        try:
            candidate_reports = get_insertion_candidate_reports(
                self._spec,
                self._get_insert_index_for_new_step(),
            )
        except Exception as exc:
            logger.debug("PipelineEditor: failed to build insertion candidate reports", exc_info=exc)
            candidate_reports = None

        menu = QMenu(self)
        defs = get_step_definitions_from_registry()
        descriptors = get_step_descriptors_from_registry()
        family_menus: Dict[str, QMenu] = {}
        for step_type, d in defs.items():
            descriptor = descriptors.get(step_type)
            family = ""
            if descriptor is not None:
                family = str(
                    getattr(getattr(descriptor, "family", ""), "value", getattr(descriptor, "family", "")) or ""
                )
            menu_title = self._family_menu_title(family)
            submenu = family_menus.get(menu_title)
            if submenu is None:
                submenu = menu.addMenu(menu_title)
                family_menus[menu_title] = submenu
            act = submenu.addAction(d.title)
            act.setData(step_type)
            candidate = candidate_reports.get(step_type) if isinstance(candidate_reports, dict) else None
            if descriptor is not None:
                try:
                    act.setToolTip(build_descriptor_tooltip(descriptor, compatibility=candidate))
                except Exception:
                    pass
            if candidate is not None and not bool(getattr(candidate, "compatible", False)):
                act.setEnabled(False)
                try:
                    act.setToolTip(self.tr("Несовместимо с выходами выбранного шага"))
                except Exception:
                    pass
            if (
                candidate is not None
                and not bool(getattr(candidate, "compatible", False))
                and descriptor is not None
            ):
                try:
                    act.setToolTip(build_descriptor_tooltip(descriptor, compatibility=candidate))
                except Exception:
                    pass
        action = menu.exec(self.add_btn.mapToGlobal(self.add_btn.rect().bottomLeft()))
        if not action:
            return
        step_type = str(action.data() or "").strip()
        if not step_type:
            return
        defs = get_step_definitions_from_registry()
        d = defs.get(step_type)
        params = dict(getattr(d, "default_params", {}) or {})
        ocr_type = self._text_ocr_step_type()
        if step_type == ocr_type:
            existing = None
            for s in (self._spec.steps or []):
                if str(getattr(s, "type", "") or "") == ocr_type:
                    existing = s
                    break
            if existing is None:
                step = new_step(step_type, params)
                self._spec.steps.append(step)
            else:
                step = existing
                self._enforce_text_ocr_last()
            self._reload_list(select_first=False)
            self._select_step_id(step.id)
            self._notify_changed()
            return

        step = new_step(step_type, params)
        insert_at = self._get_insert_index_for_new_step()
        try:
            self._spec.steps.insert(insert_at, step)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to insert step at index=%s; appending instead", insert_at, exc_info=exc)
            self._spec.steps.append(step)
        self._enforce_text_ocr_last()
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()

    def _select_step_id(self, step_id: str) -> None:
        for i in range(self.steps_list.count()):
            item = self.steps_list.item(i)
            if str(item.data(Qt.ItemDataRole.UserRole) or "") == step_id:
                self.steps_list.setCurrentRow(i)
                return

    def _on_remove_step_clicked(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        self._close_step_settings_window(step.id)
        idx = self._find_step_index_by_id(step.id)
        if idx < 0:
            return
        self._spec.steps.pop(idx)
        self._reload_list(select_first=True)
        self._notify_changed()

    def _on_move_step_up(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        if str(getattr(step, "type", "") or "") == self._text_ocr_step_type():
            return
        idx = self._find_step_index_by_id(step.id)
        if idx <= 0:
            return
        self._spec.steps[idx - 1], self._spec.steps[idx] = (
            self._spec.steps[idx],
            self._spec.steps[idx - 1],
        )
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()

    def _on_move_step_down(self) -> None:
        step = self._get_selected_step()
        if step is None:
            return
        if str(getattr(step, "type", "") or "") == self._text_ocr_step_type():
            return
        idx = self._find_step_index_by_id(step.id)
        if idx < 0 or idx >= len(self._spec.steps) - 1:
            return
        if (
            str(getattr(self._spec.steps[idx + 1], "type", "") or "")
            == self._text_ocr_step_type()
        ):
            return
        self._spec.steps[idx + 1], self._spec.steps[idx] = (
            self._spec.steps[idx],
            self._spec.steps[idx + 1],
        )
        self._reload_list(select_first=False)
        self._select_step_id(step.id)
        self._notify_changed()

    def _notify_changed(self) -> None:
        if getattr(self._panel, "_restoring_ui_state", False):
            return
        self.changed.emit()

    def _on_changed(self) -> None:
        save_pipeline_spec(self._panel, self._spec)
        self._mark_panel_dirty(maybe_apply=True)

    def _mark_panel_dirty(self, *, maybe_apply: bool) -> None:
        try:
            setattr(self._panel, "_params_dirty", True)
        except Exception as exc:
            logger.debug("PipelineEditor: failed to mark panel params dirty", exc_info=exc)
        if maybe_apply and self._apply_on_fly:
            try:
                if self._panel.live_preview_chk.isChecked():
                    logger.info(
                        "PipelineEditor: apply-on-fly trigger force_save=False apply_to_full=%s",
                        bool(self._panel.apply_to_full_image_chk.isChecked()),
                    )
                    self._run_linear_pipeline(force_save=False)
            except Exception as exc:
                logger.debug("PipelineEditor: apply-on-fly trigger failed", exc_info=exc)

    def _run_linear_pipeline(
        self,
        *,
        force_save: bool,
        ensure_auto_save: bool | None = None,
    ) -> None:
        workspace = getattr(self._panel, "pipeline_editor", None)
        runner = getattr(workspace, "run_linear_pipeline", None)
        prev_auto_save = getattr(self._panel, "_auto_save_on_apply", True)
        try:
            if ensure_auto_save is not None:
                self._panel._auto_save_on_apply = bool(ensure_auto_save)
            if callable(runner):
                runner(force_save=force_save)
            else:
                self._panel.apply(force_save=force_save)
        except Exception as exc:
            logger.debug("PipelineEditor: linear pipeline run failed force_save=%s", force_save, exc_info=exc)
        finally:
            if ensure_auto_save is not None:
                try:
                    self._panel._auto_save_on_apply = prev_auto_save
                except Exception as exc:
                    logger.debug("PipelineEditor: failed to restore auto-save flag after run", exc_info=exc)

    def refresh_selected_step_params(self) -> None:
        try:
            self.step_auto_btn.setText(get_step_auto_button_text(self._panel))
        except Exception as exc:
            logger.debug("PipelineEditor: failed to refresh auto button text after params sync", exc_info=exc)
        step = self._get_selected_step()
        sel_id = step.id if step is not None else None
        self._reload_list(select_first=False)
        if sel_id:
            self._select_step_id(sel_id)

    def _on_panel_result_ready(self, *args) -> None:
        try:
            if (
                hasattr(self._panel, "mode_box")
                and get_current_algo_mode_key(self._panel) != "Pipeline"
            ):
                return
        except Exception as exc:
            logger.debug("PipelineEditor: failed to validate active mode before showing step previews", exc_info=exc)
        trace = getattr(self._panel, "_pipeline_step_previews", None)
        self.step_previews.set_trace(trace)

