"""Per-hover inspector explanations; no full-tree recomputation on every paint."""

from PySide6.QtCore import QCoreApplication, QObject, QEvent, Qt
from PySide6.QtWidgets import QToolTip

from screen_selector.selector.ui.authoring.presentation import cv_state_label
from screen_selector.selector.ui.canvas.interaction.visibility import (
    visibility_explanation,
)


class AuthoringInspectorTooltips(QObject):
    def __init__(self, main_window, parent=None):
        super().__init__(parent or main_window)
        self.owner = main_window
        self.canvas = main_window.canvas_controller
        inspector = getattr(main_window, "info_panel_controller", None)
        view = getattr(inspector, "view", None)
        self._trees = {}
        if view is not None:
            for tree in (view.element_tree, view.dataset_areas.tree):
                self._trees[tree.viewport()] = tree
                tree.viewport().installEventFilter(self)

    def eventFilter(self, watched, event):
        if event.type() != QEvent.Type.ToolTip or watched not in self._trees:
            return False
        tree = self._trees[watched]
        index = tree.indexAt(event.pos()).siblingAtColumn(0)
        data = index.data(Qt.ItemDataRole.UserRole)
        if isinstance(data, (tuple, list)) and len(data) == 2:
            kind, identifier = data
        else:
            identifier = str(data or "")
            kind = "feature" if identifier in self.canvas.features_cache else "element"
        item = (
            self.canvas.features_cache
            if kind == "feature"
            else self.canvas.elements_cache
        ).get(identifier)
        if item is None:
            return False
        details = [
            str(item.name or identifier),
            visibility_explanation(self.canvas, item, kind=kind),
        ]
        adapter = getattr(self.owner, "deferred_cv_binding", None)
        if adapter is not None and kind == "element":
            state = adapter.state_for(identifier)
            if state is not None:
                details.append("CV · " + cv_state_label(state.state))
                if state.result_saved:
                    details.append(
                        QCoreApplication.translate(
                            "CanvasAuthoring", "Результат сохранён"
                        )
                    )
                if state.result_applied:
                    details.append(
                        QCoreApplication.translate(
                            "CanvasAuthoring", "Разметка применена"
                        )
                    )
        QToolTip.showText(event.globalPos(), "\n".join(details), tree)
        return True
