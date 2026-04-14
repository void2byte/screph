from __future__ import annotations

import logging
from typing import Optional

from PySide6.QtCore import Signal
from PySide6.QtWidgets import (
    QApplication,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ...panel.constants import (
    UI_MODE_PIPELINE_GRAPH,
    UI_MODE_PIPELINE_LINEAR,
)
from ..models import PipelineSpec
from ..ui.editor_widget import PipelineEditor
from .host_widget import AdvancedCVMethodFlowHost
from .persistence import load_method_flow_state, save_method_flow_state

logger = logging.getLogger(__name__)


class CVMethodFlowWorkspace(QWidget):
    """Hosts linear pipeline and graph method flow as separate sections."""

    changed = Signal()

    def __init__(self, panel, parent: Optional[QWidget] = None):
        super().__init__(parent or panel)
        self._panel = panel
        self._syncing_graph = False
        self._graph_dirty = False
        self._cv_settings_signal_source = None
        self._runtime_mode_key = UI_MODE_PIPELINE_LINEAR

        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(6)

        self.mode_hint = QLabel("", self)
        self.mode_hint.setWordWrap(True)
        root.addWidget(self.mode_hint)

        self.linear_group = QGroupBox(self)
        linear_layout = QVBoxLayout(self.linear_group)
        linear_layout.setContentsMargins(6, 6, 6, 6)
        linear_layout.setSpacing(6)

        linear_header = QHBoxLayout()
        linear_header.setContentsMargins(0, 0, 0, 0)
        linear_header.setSpacing(6)
        self.linear_state_label = QLabel(self.linear_group)
        self.linear_state_label.setWordWrap(True)
        linear_header.addStretch()
        linear_header.addWidget(self.linear_state_label)
        linear_layout.addLayout(linear_header)

        self.linear_editor = PipelineEditor(panel, self.linear_group)
        linear_layout.addWidget(self.linear_editor)
        root.addWidget(self.linear_group)

        self.graph_group = QGroupBox(self)
        graph_layout = QVBoxLayout(self.graph_group)
        graph_layout.setContentsMargins(6, 6, 6, 6)
        graph_layout.setSpacing(6)

        graph_header = QHBoxLayout()
        graph_header.setContentsMargins(0, 0, 0, 0)
        graph_header.setSpacing(6)
        self.graph_state_label = QLabel(self.graph_group)
        self.graph_state_label.setWordWrap(True)
        self.apply_graph_btn = QPushButton(self.graph_group)
        graph_header.addWidget(self.graph_state_label, 1)
        graph_header.addWidget(self.apply_graph_btn)
        graph_layout.addLayout(graph_header)

        self.graph_host = AdvancedCVMethodFlowHost(panel, self.graph_group)
        graph_layout.addWidget(self.graph_host)
        root.addWidget(self.graph_group)

        self.linear_editor.changed.connect(self._on_linear_editor_changed)
        self.graph_host.changed.connect(self._on_graph_changed)
        self.graph_host.resyncRequested.connect(self._on_graph_resync_requested)
        self.graph_host.applyLinearRequested.connect(self._on_apply_graph_to_linear_requested)
        self.apply_graph_btn.clicked.connect(self._on_apply_graph_runtime_requested)

        self._sync_graph_from_linear(clear_dirty=True)
        self.restore_persisted_state()
        self._connect_cv_settings_changed()
        self.retranslate_texts()
        self._update_runtime_labels()

    def get_spec(self) -> PipelineSpec:
        return self.linear_editor.get_spec()

    def set_spec(self, spec: PipelineSpec, silent: bool = False) -> None:
        self.linear_editor.set_spec(spec, silent=silent)
        self._sync_graph_from_linear(clear_dirty=True)

    def refresh_selected_step_params(self) -> None:
        self.linear_editor.refresh_selected_step_params()
        if not self._graph_dirty:
            self._sync_graph_from_linear(clear_dirty=True)
        else:
            self.graph_host.bind_pipeline_spec(self.linear_editor.get_spec())
            self.graph_host.set_status_message(self.tr("Linear pipeline changed while graph has local edits"))
            self._update_hint()

    def get_graph_spec(self):
        return self.graph_host.get_graph_spec()

    def is_advanced_runtime_selected(self) -> bool:
        return self._runtime_mode_key == UI_MODE_PIPELINE_GRAPH

    def get_runtime_graph_spec(self):
        if self.is_advanced_runtime_selected():
            return self.graph_host.get_graph_spec()
        return None

    def get_runtime_mode_key(self) -> str:
        return self._runtime_mode_key

    def select_runtime_mode(self, mode_key: str) -> None:
        self._set_runtime_mode(mode_key, persist=True)

    def run_linear_pipeline(
        self,
        *,
        force_save: bool = True,
        show_warning_dialogs: bool | None = None,
    ) -> None:
        self._apply_runtime_mode(
            UI_MODE_PIPELINE_LINEAR,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
        )

    def run_graph_pipeline(
        self,
        *,
        force_save: bool = True,
        show_warning_dialogs: bool | None = None,
    ) -> None:
        self._apply_runtime_mode(
            UI_MODE_PIPELINE_GRAPH,
            force_save=force_save,
            show_warning_dialogs=show_warning_dialogs,
        )

    def restore_persisted_state(self) -> None:
        state = load_method_flow_state(self._panel)
        if state.graph_spec is not None:
            self._syncing_graph = True
            try:
                self.graph_host.set_graph_spec(state.graph_spec)
                self._set_graph_dirty(bool(state.graph_dirty))
                if state.graph_dirty:
                    self.graph_host.set_status_message(self.tr("Method-flow draft restored"))
                else:
                    self.graph_host.set_status_message(self.tr("Method flow restored"))
            finally:
                self._syncing_graph = False
        runtime_mode = (
            UI_MODE_PIPELINE_GRAPH
            if state.active_tab == "advanced"
            else UI_MODE_PIPELINE_LINEAR
        )
        self._set_runtime_mode(runtime_mode, persist=False)
        self.graph_host.refresh_view()
        self._update_hint()

    def retranslate_texts(self) -> None:
        self.linear_group.setTitle(self.tr("Линейный pipeline"))
        self.graph_group.setTitle(self.tr("Граф методов"))
        self.apply_graph_btn.setText(self.tr("Применить граф"))
        self._update_hint()
        self._update_runtime_labels()

    def _set_graph_dirty(self, value: bool) -> None:
        self._graph_dirty = bool(value)
        self._update_hint()
        self._update_runtime_labels()

    def _set_runtime_mode(
        self,
        mode_key: str,
        *,
        persist: bool,
    ) -> None:
        normalized = (
            UI_MODE_PIPELINE_GRAPH
            if str(mode_key) == UI_MODE_PIPELINE_GRAPH
            else UI_MODE_PIPELINE_LINEAR
        )
        self._runtime_mode_key = normalized
        self._update_runtime_labels()
        if persist:
            self._persist_method_flow_state()

    def _apply_runtime_mode(
        self,
        mode_key: str,
        *,
        force_save: bool,
        show_warning_dialogs: bool | None = None,
    ) -> None:
        self._set_runtime_mode(mode_key, persist=True)
        if self._panel is None:
            return
        previous_override = getattr(self._panel, "_runtime_algo_mode_override", None)
        try:
            setattr(self._panel, "_runtime_algo_mode_override", "Pipeline")
            self._panel.apply(
                force_save=force_save,
                show_warning_dialogs=show_warning_dialogs,
            )
        finally:
            setattr(self._panel, "_runtime_algo_mode_override", previous_override)

    def _connect_cv_settings_changed(self) -> None:
        source = None
        try:
            main_window = getattr(self._panel, "mw", None)
            if main_window is None:
                for widget in QApplication.topLevelWidgets():
                    if hasattr(widget, "cv_settings_tab"):
                        main_window = widget
                        break
            source = getattr(main_window, "cv_settings_tab", None)
        except Exception as exc:
            logger.debug("Method-flow workspace: failed to resolve CV settings tab source", exc_info=exc)
            source = None
        if source is None or not hasattr(source, "settings_changed"):
            return
        if self._cv_settings_signal_source is source:
            return
        if self._cv_settings_signal_source is not None:
            try:
                self._cv_settings_signal_source.settings_changed.disconnect(
                    self._on_external_cv_settings_changed
                )
            except Exception as exc:
                logger.debug("Method-flow workspace: failed to disconnect previous CV settings signal source", exc_info=exc)
        try:
            source.settings_changed.connect(self._on_external_cv_settings_changed)
            self._cv_settings_signal_source = source
        except Exception as exc:
            logger.debug("Method-flow workspace: failed to connect external CV settings signal", exc_info=exc)
            self._cv_settings_signal_source = None

    def _on_external_cv_settings_changed(self) -> None:
        self.graph_host.refresh_view()
        self.graph_host.set_status_message(self.tr("Method Flow settings updated"))
        self._persist_method_flow_state()

    def _persist_method_flow_state(self) -> None:
        active_tab = "advanced" if self.is_advanced_runtime_selected() else "linear"
        save_method_flow_state(
            self._panel,
            self.graph_host.get_graph_spec(),
            active_tab=active_tab,
            graph_dirty=self._graph_dirty,
        )

    def _update_hint(self) -> None:
        if self._graph_dirty:
            self.mode_hint.setText(
                self.tr(
                    "Graph method flow has local edits. Use \"Применить граф\" to run it directly "
                    "or export it back into the linear pipeline when the graph stays linearly compatible."
                )
            )
            return
        self.mode_hint.setText(
            self.tr(
                "Линейный pipeline и граф методов запускаются отдельно. "
                "Верхний список режимов выбирает активный runtime, а внутри блока доступны свои инструменты редактирования и запуска."
            )
        )

    def _update_runtime_labels(self) -> None:
        linear_active = self._runtime_mode_key == UI_MODE_PIPELINE_LINEAR
        graph_active = self._runtime_mode_key == UI_MODE_PIPELINE_GRAPH

        self.linear_state_label.setText(
            self.tr("Текущий runtime")
            if linear_active
            else self.tr("Запускается кнопкой «Применить»")
        )
        if self._graph_dirty:
            graph_state = self.tr("Черновик с локальными изменениями")
        elif graph_active:
            graph_state = self.tr("Текущий runtime")
        else:
            graph_state = self.tr("Запускается кнопкой «Применить граф»")
        self.graph_state_label.setText(graph_state)

    def _sync_graph_from_linear(self, *, clear_dirty: bool) -> None:
        if self._syncing_graph:
            return
        self._syncing_graph = True
        try:
            spec = self.linear_editor.get_spec()
            self.graph_host.bind_pipeline_spec(spec)
            self.graph_host.import_pipeline_spec(spec)
            if clear_dirty:
                self._set_graph_dirty(False)
                self.graph_host.set_status_message(self.tr("Method flow synced from linear"))
        finally:
            self._syncing_graph = False

    def _on_linear_editor_changed(self) -> None:
        if self._syncing_graph:
            return
        spec = self.linear_editor.get_spec()
        self.graph_host.bind_pipeline_spec(spec)
        if not self._graph_dirty:
            self._sync_graph_from_linear(clear_dirty=True)
            self._persist_method_flow_state()
        else:
            self.graph_host.set_status_message(
                self.tr("Linear pipeline changed while graph has local edits")
            )
            self._update_hint()
        self.changed.emit()

    def _on_graph_changed(self) -> None:
        if self._syncing_graph:
            return
        self._set_graph_dirty(True)
        self._persist_method_flow_state()

    def _on_graph_resync_requested(self) -> None:
        self._sync_graph_from_linear(clear_dirty=True)
        self._persist_method_flow_state()

    def _on_apply_graph_runtime_requested(self) -> None:
        self._persist_method_flow_state()
        self.run_graph_pipeline(force_save=True)

    def _on_apply_graph_to_linear_requested(self) -> None:
        conversion = self.graph_host.export_graph_to_pipeline()
        if not conversion.compatible or conversion.spec is None:
            self.graph_host.set_status_message(self.tr("Method flow cannot be applied to linear"))
            self.graph_host.show_linear_export_status()
            return
        self.linear_editor.set_spec(conversion.spec, silent=False)
        self._sync_graph_from_linear(clear_dirty=True)
        self._set_runtime_mode(UI_MODE_PIPELINE_LINEAR, persist=True)
        self.graph_host.set_status_message(self.tr("Method flow applied to linear pipeline"))
        try:
            QMessageBox.information(
                self,
                self.tr("Method Flow Applied"),
                self.tr(
                    "Advanced CV-method flow was exported back to the linear pipeline."
                ),
            )
        except Exception as exc:
            logger.debug("Method-flow workspace: failed to show graph-applied information dialog", exc_info=exc)


AdvancedPipelineWorkspace = CVMethodFlowWorkspace
