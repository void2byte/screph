"""Translate operation-picker gestures into the existing processing owners."""

from copy import deepcopy

from PySide6.QtCore import QEvent, QObject, QSignalBlocker, Qt
from PySide6.QtGui import QFocusEvent, QMouseEvent
from PySide6.QtWidgets import QApplication, QWidget
from shiboken6 import isValid

from ui_common import notifications
from ui_common.widget_events import watch_widget_events
from ..methods.core.registry import get_method, get_method_by_step_type
from ..methods.core.params_store import save_method_params
from ..pipeline.models import PipelineSpec, new_step
from ..pipeline.mutation_service import PipelineMutationRejected
from ..pipeline.method_graph_ui.mutation_service import GraphMutationRejected
from ..pipeline.registry import normalize_step_params
from ..settings_access import cv_method_catalog_mode_for_panel
from .constants import (
    MODE_KEY_ROLE, UI_MODE_NO_PROCESSING, UI_MODE_SINGLE_METHOD,
    UI_MODE_PIPELINE_LINEAR, UI_MODE_PIPELINE_GRAPH, get_current_algo_ui_mode,
    get_current_single_method_key, set_current_algo_mode, set_current_algo_ui_mode,
)
from .method_picker import ADD_DISABLED_REASON_ROLE
from .method_replacement import replace_selected_method


class MethodSelectionController(QObject):
    def __init__(self, panel):
        super().__init__(panel)
        self.panel = panel
        self.picker = panel.single_method_box
        self.workspace = panel.pipeline_editor
        self.tabs = panel.processing_view_tabs
        self._mutating = False
        self._step_region_active = False
        self._settings_step_id = ""
        self._after_step_id = ""
        self.picker.activated.connect(self._choose_method)
        self.picker.addRequested.connect(self._add_method)
        self.picker.popupOpened.connect(self._prepare_popup)
        self.tabs.currentChanged.connect(self._choose_view)
        self.workspace.changed.connect(self._chain_changed)
        self.workspace.graph_host.changed.connect(self.sync)
        self.workspace.graph_host.layoutChanged.connect(self.sync)
        self.workspace.graph_host.apply_to_linear_btn.hide()
        self.workspace.graph_host.resync_btn.hide()
        watch_widget_events(QApplication.instance(), self, QEvent.Type.MouseButtonPress, QEvent.Type.FocusIn)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.tabs.setTabText(0, self.tr("Цепочка"))
        self.tabs.setTabText(1, self.tr("Граф"))
        self.tabs.setAccessibleName(self.tr("Представление схемы обработки"))
        self.picker.retranslate_ui()
        self.sync()

    def _catalog_mode(self):
        return cv_method_catalog_mode_for_panel(self.panel, context="MethodSelection")

    def _method(self, key):
        mode = self._catalog_mode()
        return get_method(key, cv_mode=mode) if mode is not None else None

    def _step(self, key, *, current=False):
        method = self._method(key)
        if method is None or not method.get_descriptor().supports_pipeline or not method.step_type:
            raise ValueError(self.tr("Операция недоступна для цепочки: {operation}").format(operation=key))
        params = self.panel.method_params_editor.get_params() if current else method.get_default_params(self.panel)
        return new_step(method.step_type, normalize_step_params(
            method.step_type, deepcopy(params), cv_mode=self._catalog_mode(),
        ))

    def eventFilter(self, watched, event):
        # Application filters also see teardown and model events. Validate
        # borrowed wrappers before calling through to their native objects.
        if not isinstance(watched, QWidget) or not isValid(watched):
            return False
        if not isinstance(event, (QMouseEvent, QFocusEvent)) or not isValid(event):
            return False
        if event.type() not in (QEvent.Type.MouseButtonPress, QEvent.Type.FocusIn):
            return False
        if not all(isValid(widget) for widget in (self.panel, self.picker, self.workspace)):
            return False
        if self._mutating or self.picker.view().isVisible() or watched == self.picker:
            return False
        editor = self.workspace.linear_editor
        graph = self.workspace.graph_host
        if not all(isValid(widget) for widget in (editor, editor.steps_list, graph)):
            return False
        self._step_region_active = watched == editor.steps_list or editor.steps_list.isAncestorOf(watched)
        self._step_region_active = self._step_region_active or graph.isAncestorOf(watched)
        self._settings_step_id = next((
            step_id for step_id, window in editor._step_settings_windows.items()
            if isValid(window) and (watched == window or window.isAncestorOf(watched))
        ), "")
        return False

    def _prepare_popup(self):
        editor = self.workspace.linear_editor
        selected = editor._get_selected_step() if self._step_region_active else None
        self._after_step_id = self._settings_step_id or (selected.id if selected is not None else "")
        if self._step_region_active and get_current_algo_ui_mode(self.panel) == UI_MODE_PIPELINE_GRAPH:
            self._after_step_id = self.workspace.graph_host.graph_view.get_selected_node_id()
        for index in range(self.picker.count()):
            key = self.picker.itemData(index, MODE_KEY_ROLE)
            if not key or key == UI_MODE_NO_PROCESSING:
                continue
            method = self._method(key)
            reason = ""
            if method is None or not method.get_descriptor().supports_pipeline or not method.step_type:
                reason = self.tr("Эта операция доступна только для одиночной обработки.")
            self.picker.setItemData(index, reason, ADD_DISABLED_REASON_ROLE)

    def _choose_method(self, index):
        key = self.picker.itemData(index, MODE_KEY_ROLE)
        if not key or self._mutating:
            return
        selected_id = self._replacement_target()
        if key != UI_MODE_NO_PROCESSING and selected_id:
            self._mutating = True
            try:
                if replace_selected_method(self.panel, selected_id, self._step(key), self.picker.itemText(index)):
                    self._after_step_id = selected_id
            except (ValueError, PipelineMutationRejected, GraphMutationRejected) as exc:
                message = str(exc)
                if getattr(exc, "code", "").startswith("stale_"):
                    message = self.tr("Схема изменилась, пока было открыто подтверждение. Выберите блок и повторите замену.")
                notifications.warning(self.panel, self.tr("Не удалось заменить шаг"), message)
            finally:
                self._mutating = False
                self.sync()
            return
        self._after_step_id = ""
        if key == UI_MODE_NO_PROCESSING:
            set_current_algo_ui_mode(self.panel, UI_MODE_NO_PROCESSING)
        else:
            set_current_algo_mode(self.panel, str(key))
        self.sync()

    def _replacement_target(self):
        mode = get_current_algo_ui_mode(self.panel)
        if mode == UI_MODE_PIPELINE_LINEAR:
            selected = self.workspace.linear_editor.steps_list.selectedItems()
            return str(selected[0].data(Qt.ItemDataRole.UserRole)) if len(selected) == 1 else ""
        if mode == UI_MODE_PIPELINE_GRAPH:
            from ..pipeline.method_graph_ui.catalog import get_graph_node_descriptor
            nodes = self.workspace.graph_host.graph_view.get_selected_nodes()
            if len(nodes) == 1:
                node = nodes[0]
                descriptor = get_graph_node_descriptor(node.node_type, cv_mode=self._catalog_mode(), params=node.params)
                if descriptor is not None and not descriptor.structural:
                    return node.id
        return ""

    def _new_chain(self):
        spec = PipelineSpec(cv_mode=self._catalog_mode())
        if get_current_algo_ui_mode(self.panel) == UI_MODE_SINGLE_METHOD:
            spec.steps.append(self._step(get_current_single_method_key(self.panel), current=True))
        return spec

    def _add_method(self, key):
        mode = get_current_algo_ui_mode(self.panel)
        self._mutating = True
        try:
            step = self._step(key)
            if mode in (UI_MODE_NO_PROCESSING, UI_MODE_SINGLE_METHOD):
                spec = self._new_chain()
                spec.steps.append(step)
                self.workspace.start_method_chain(spec)
            elif mode == UI_MODE_PIPELINE_GRAPH and not self.workspace.linear_view_available():
                self._add_graph_node(step)
                return
            else:
                if mode == UI_MODE_PIPELINE_GRAPH and not self.workspace.show_linear_view():
                    return
                spec = self.workspace.get_spec()
                insert_at = next((i + 1 for i, item in enumerate(spec.steps) if item.id == self._after_step_id), len(spec.steps))
                spec.steps.insert(insert_at, step)
                self.workspace.import_spec(spec, mutation_origin="ui", mutation_operation="add_catalog_method")
            self.workspace.linear_editor._select_step_id(step.id)
            self._after_step_id = step.id
            set_current_algo_ui_mode(self.panel, UI_MODE_PIPELINE_GRAPH if mode == UI_MODE_PIPELINE_GRAPH else UI_MODE_PIPELINE_LINEAR)
            self._use_single_step_if_possible()
        except ValueError as exc:
            notifications.warning(self.panel, self.tr("Не удалось добавить шаг"), str(exc))
        finally:
            self._mutating = False
            self.sync()

    def _add_graph_node(self, step):
        from ..pipeline.method_graph_ui.catalog import build_graph_node

        host = self.workspace.graph_host
        graph = host.get_graph_spec()
        selected = host.graph_view.get_selected_node()
        position = (selected.position[0] + 240, selected.position[1]) if selected else (260, 80 + len(graph.nodes) * 40)
        node = build_graph_node(step.type, node_id=step.id, params=step.params, position=position, cv_mode=graph.cv_mode)
        host.mutate_graph_spec(
            lambda candidate: candidate.nodes.append(node), mutation_origin="ui",
            mutation_operation="add_catalog_method", mutation_message=self.tr("Добавить шаг"),
        )
        host.graph_view.select_node(node.id)

    def _choose_view(self, index):
        if self._mutating:
            return
        self._mutating = True
        try:
            mode = get_current_algo_ui_mode(self.panel)
            if index == 1:
                if mode in (UI_MODE_NO_PROCESSING, UI_MODE_SINGLE_METHOD):
                    self.workspace.start_method_chain(self._new_chain())
                set_current_algo_ui_mode(self.panel, UI_MODE_PIPELINE_GRAPH)
            elif mode == UI_MODE_PIPELINE_GRAPH:
                if self.workspace.show_linear_view():
                    set_current_algo_ui_mode(self.panel, UI_MODE_PIPELINE_LINEAR)
                    self._use_single_step_if_possible()
        except ValueError as exc:
            notifications.warning(self.panel, self.tr("Не удалось изменить представление"), str(exc))
        finally:
            self._mutating = False
            self.sync()

    def _use_single_step_if_possible(self):
        # Explicit owner transactions retain the chosen execution mode. A
        # one-step draft must remain the target of its publication and review.
        if getattr(self.panel, "_restoring_selection_analysis_state", False):
            return
        if get_current_algo_ui_mode(self.panel) != UI_MODE_PIPELINE_LINEAR:
            return
        spec = self.workspace.get_spec()
        if not spec.steps:
            set_current_algo_ui_mode(self.panel, UI_MODE_NO_PROCESSING)
            return
        if len(spec.steps) != 1 or not spec.steps[0].enabled:
            return
        step = spec.steps[0]
        method = get_method_by_step_type(step.type, cv_mode=spec.cv_mode)
        if method is None or method.get_descriptor().pipeline_only:
            return
        if self.picker.findData(method.name, MODE_KEY_ROLE) < 0:
            return
        # Publish parameters before changing the mode, which may schedule a run.
        save_method_params(self.panel, method.name, deepcopy(step.params), cv_mode=spec.cv_mode)
        self.panel.method_params_editor.set_mode(method.name)
        self.panel.method_params_editor.update_params(deepcopy(step.params))
        set_current_algo_mode(self.panel, method.name)

    def _chain_changed(self):
        if not self._mutating:
            self._mutating = True
            try:
                self._use_single_step_if_possible()
            finally:
                self._mutating = False
        self.sync()

    def sync(self):
        mode = get_current_algo_ui_mode(self.panel)
        graph_active = mode == UI_MODE_PIPELINE_GRAPH
        method = self._method(get_current_single_method_key(self.panel)) if mode == UI_MODE_SINGLE_METHOD else None
        graph_available = mode != UI_MODE_SINGLE_METHOD or bool(
            method is not None and method.get_descriptor().supports_pipeline and method.step_type
        )
        with QSignalBlocker(self.tabs):
            self.tabs.setTabEnabled(0, not graph_active or self.workspace.linear_view_available())
            self.tabs.setTabEnabled(1, graph_available)
            self.tabs.setCurrentIndex(1 if graph_active else 0)
        self.tabs.setTabToolTip(0, "" if self.tabs.isTabEnabled(0) else self.tr(
            "Граф нельзя представить цепочкой без потери данных. Упростите соединения, чтобы открыть цепочку."
        ))
        self.tabs.setTabToolTip(1, "" if graph_available else self.tr("Эта операция доступна только для одиночной обработки."))
        self.tabs.setVisible(mode != UI_MODE_NO_PROCESSING)
        if mode == UI_MODE_NO_PROCESSING:
            summary = self.tr("Без обработки — выберите операцию")
        elif mode == UI_MODE_PIPELINE_LINEAR:
            summary = self.tr("Цепочка · шагов: {count}").format(count=len(self.workspace.get_spec().steps))
        elif graph_active:
            summary = self.tr("Граф · выбрать или добавить операцию")
        else:
            summary = ""
        self.picker.set_summary(summary)
