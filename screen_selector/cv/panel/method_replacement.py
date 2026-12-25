"""Confirmed replacement of a selected step through its authoring authority."""

from copy import deepcopy

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtWidgets import QCheckBox, QMessageBox

from ..pipeline.models import pipeline_spec_semantic_digest
from ..pipeline.registry import get_step_title
from ..pipeline.method_graph_ui.catalog import build_graph_node
from ..pipeline.method_graph_ui.lock_state import is_graph_node_locked
from ..pipeline.method_graph_ui.models import graph_spec_semantic_digest
from .constants import UI_MODE_PIPELINE_GRAPH, get_current_algo_ui_mode
from .settings_access import (
    confirm_method_replacement_for_panel,
    save_confirm_method_replacement_for_panel,
)


class MethodReplacementDialog(QMessageBox):
    def __init__(self, parent, old_title: str, new_title: str, removed_links: int):
        super().__init__(parent)
        self.setObjectName("cvMethodReplacementDialog")
        self.setIcon(QMessageBox.Icon.Question)
        self.setTextFormat(Qt.TextFormat.PlainText)
        self._old_title = old_title
        self._new_title = new_title
        self._removed_links = removed_links
        self.dont_ask = QCheckBox(self)
        self.dont_ask.setObjectName("cvMethodReplacementDontAskAgain")
        self.setCheckBox(self.dont_ask)
        self.replace_button = self.addButton("", QMessageBox.ButtonRole.AcceptRole)
        self.replace_button.setObjectName("cvMethodReplacementAccept")
        self.cancel_button = self.addButton("", QMessageBox.ButtonRole.RejectRole)
        self.cancel_button.setObjectName("cvMethodReplacementCancel")
        self.setDefaultButton(self.cancel_button)
        self.setEscapeButton(self.cancel_button)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Заменить шаг?"))
        self.setText(self.tr("Заменить «{old}» на «{new}» в выбранном блоке?").format(
            old=self._old_title, new=self._new_title,
        ))
        details = self.tr("Будут использованы начальные параметры новой операции.")
        if self._removed_links:
            details += "\n" + self.tr(
                "Несовместимые соединения будут удалены: {count}."
            ).format(count=self._removed_links)
        self.setInformativeText(details)
        self.dont_ask.setText(self.tr("Больше не спрашивать"))
        self.replace_button.setText(self.tr("Заменить"))
        self.cancel_button.setText(self.tr("Отмена"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()


def _replace_graph_node(candidate, target, step):
    if is_graph_node_locked(target):
        raise ValueError(QCoreApplication.translate(
            "MethodReplacementDialog", "Сначала разблокируйте выбранный блок графа."
        ))
    node = build_graph_node(
        step.type, node_id=target.id, enabled=target.enabled, params=step.params,
        position=target.position, cv_mode=candidate.cv_mode,
        metadata={key: deepcopy(target.metadata[key]) for key in ("layout", "locked") if key in target.metadata},
    )
    # Retain only links whose named port still has the same data contract.
    inputs = {port.key for port in node.inputs if any(
        old.key == port.key and old.kind == port.kind and old.multi_input == port.multi_input
        for old in target.inputs
    )}
    outputs = {port.key for port in node.outputs if any(
        old.key == port.key and old.kind == port.kind for old in target.outputs
    )}
    before_count = len(candidate.edges)
    candidate.edges = [edge for edge in candidate.edges if (
        (edge.source_node_id != target.id or edge.source_port_key in outputs)
        and (edge.target_node_id != target.id or edge.target_port_key in inputs)
    )]
    candidate.nodes[candidate.nodes.index(target)] = node
    return before_count - len(candidate.edges)


def replace_selected_method(panel, step_id: str, step, title: str) -> bool:
    workspace = panel.pipeline_editor
    mode = get_current_algo_ui_mode(panel)
    graph = mode == UI_MODE_PIPELINE_GRAPH
    owner = workspace.graph_host if graph else workspace
    original = owner.get_graph_spec() if graph else owner.get_spec()
    generation = owner.get_graph_authority_generation() if graph else owner.get_pipeline_authority_generation()
    candidate = deepcopy(original)
    items = candidate.nodes if graph else candidate.steps
    target = next((item for item in items if item.id == step_id), None)
    if target is None:
        raise ValueError(QCoreApplication.translate(
            "MethodReplacementDialog", "Выбранный блок больше не существует."
        ))
    if graph:
        old_title = target.title
        removed_links = _replace_graph_node(candidate, target, step)
    else:
        old_title = get_step_title(target.type, cv_mode=candidate.cv_mode)
        target.type = step.type
        target.params = deepcopy(step.params)
        removed_links = 0

    dont_ask = False
    if confirm_method_replacement_for_panel(panel):
        dialog = MethodReplacementDialog(panel, old_title, title, removed_links)
        try:
            dialog.exec()
            if dialog.clickedButton() is not dialog.replace_button:
                return False
            dont_ask = dialog.dont_ask.isChecked()
        finally:
            dialog.deleteLater()

    # A nested dialog loop must not overwrite a draft edited while it was open.
    if get_current_algo_ui_mode(panel) != mode:
        raise ValueError(QCoreApplication.translate(
            "MethodReplacementDialog", "Обработка изменилась. Выберите блок заново."
        ))
    expected = dict(
        expected_spec_id=original.spec_id,
        expected_revision=original.revision,
        expected_authority_generation=generation,
        mutation_origin="ui",
        mutation_operation="replace_catalog_method",
    )
    if graph:
        owner.apply_graph_spec_transition(
            candidate, **expected, expected_semantic_digest=graph_spec_semantic_digest(original),
            mutation_message=QCoreApplication.translate("MethodReplacementDialog", "Заменить шаг"),
        )
        owner.graph_view.select_node(step_id)
    else:
        owner.apply_spec_transition(
            candidate, **expected, expected_semantic_digest=pipeline_spec_semantic_digest(original),
        )
        owner.linear_editor._close_step_settings_window(step_id)
        owner.linear_editor._select_step_id(step_id)
    if dont_ask:
        save_confirm_method_replacement_for_panel(panel, False)
    return True
