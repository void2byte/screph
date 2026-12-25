"""Compact next-action projection over existing Canvas, capture and CV owners."""

from PySide6.QtCore import QPoint, Qt
from PySide6.QtWidgets import QApplication, QHBoxLayout, QLabel, QMenu, QToolButton, QWidget
from shiboken6 import isValid

from screen_selector.selector.application.authoring.cv_state import CanvasCVLifecycle
from screen_selector.selector.application.creation_tools import (
    CreationIntent,
    creation_spec_for_mode,
    learning_handoff_route_from_properties,
)
from screen_selector.selector.domain.selection_area import is_selection_area
from screen_selector.cv.panel.constants import (
    UI_MODE_SINGLE_METHOD,
    find_algo_mode_index,
    set_current_algo_mode,
)
from ui_common.interaction_policy import is_simplified_mode


class WorkflowLabel(QLabel):
    """Keep the complete route accessible without forcing a wide toolbar."""

    def set_route(self, text):
        self._route = text
        self.setToolTip(text)
        self.setAccessibleDescription(text)
        self.setText(self.fontMetrics().elidedText(text, Qt.TextElideMode.ElideRight, max(1, self.width())))

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self.set_route(getattr(self, "_route", ""))

    def sizeHint(self):
        hint = super().sizeHint()
        hint.setWidth(min(hint.width(), self.fontMetrics().averageCharWidth() * 36))
        return hint


class SimplifiedWorkflow(QWidget):
    """Navigation only; publication and computation remain with their owners."""

    def __init__(self, owner, parent=None):
        super().__init__(parent)
        self.owner = owner
        self.setObjectName("selectorSimplifiedWorkflow")
        layout = QHBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.route = WorkflowLabel(self)
        self.route.setObjectName("simplifiedWorkflowRoute")
        self.route.setTextFormat(Qt.TextFormat.PlainText)
        self.next_button = QToolButton(self)
        self.next_button.setObjectName("simplifiedWorkflowNext")
        self.quick_menu = QMenu(self.next_button)
        self.quick_menu.setObjectName("simplifiedWorkflowProcessingChoices")
        self.configure_button = QToolButton(self)
        self.configure_button.setObjectName("simplifiedWorkflowConfigure")
        layout.addWidget(self.route, 1)
        layout.addWidget(self.next_button)
        layout.addWidget(self.configure_button)
        self.next_button.clicked.connect(self._advance)
        self.configure_button.clicked.connect(self._configure)
        self._enabled = False
        self._selection_id = ""
        self._subject_identity = None
        self._action = "source"
        self._automatic_previous_tab = None
        self._automatic_tab = None
        self._automatic_dock_visible = None
        self._navigating = False
        tabs = getattr(owner, "capture_tabs", None)
        if tabs is not None:
            tabs.currentChanged.connect(self._tab_changed)

    def _normal_element(self):
        canvas = self.owner.canvas_controller
        spec = creation_spec_for_mode(canvas.mode)
        if spec is not None and spec.purpose != "element":
            return None
        subject = canvas.selection_subject
        if subject.kind.value != "element":
            return None
        item = canvas.elements_cache.get(subject.id)
        if item is None or is_selection_area(item):
            return None
        if learning_handoff_route_from_properties(item.properties):
            return None
        return item

    def _current_state(self, item):
        adapter = getattr(self.owner, "deferred_cv_binding", None)
        if adapter is None or item is None:
            return None
        state = adapter.state_for(item.id)
        if state is None:
            return None
        token = self.owner.cv_panel_widget.current_selection_context_token()
        if str(token.element_id) != str(item.id) or token.stable_key != state.context_key:
            return None
        return state

    def refresh(self):
        subject = self.owner.canvas_controller.selection_subject
        subject_identity = (subject.kind.value, str(subject.id))
        enabled = is_simplified_mode(getattr(self.owner, "settings_manager", None))
        if not enabled:
            if self._enabled:
                self._restore_automatic_tab()
            self._enabled = False
            self._selection_id = ""
            self._subject_identity = subject_identity
            return False
        item = self._normal_element()
        selected = str(item.id) if item is not None else ""
        if self._enabled and selected and subject_identity != self._subject_identity:
            self._reveal(self.owner.cv_panel_scroll, automatic=True)
        self._enabled = enabled
        self._selection_id = selected
        self._subject_identity = subject_identity
        state = self._current_state(item)
        status = ""
        if self.owner.canvas_controller.image_source is None:
            self._action, text = "source", self.tr("Выбрать источник")
        elif item is None:
            self._action, text = "region", self.tr("Создать область")
        elif state is None:
            self._action, text = "configure", self.tr("Выбрать обработку")
        elif state.state in {CanvasCVLifecycle.PENDING, CanvasCVLifecycle.RUNNING}:
            self._action, text = "wait", self.tr("Обработка ожидается") if state.state is CanvasCVLifecycle.PENDING else self.tr("Выполняется обработка")
        elif state.state is CanvasCVLifecycle.READY:
            self._action, text = "result", self.tr("Показать результат")
            status = self.tr("Результат сохранён") if state.result_saved else self.tr("Предпросмотр результата")
        else:
            self._action, text = "run", self.tr("Рассчитать область")
        self.next_button.setText(text)
        self.next_button.setAccessibleName(text)
        self.next_button.setEnabled(self._action != "wait")
        if self._action == "configure":
            self.next_button.setEnabled(bool(self._processing_choices()))
        self.configure_button.setText(self.tr("Настроить вручную"))
        self.configure_button.setAccessibleName(self.configure_button.text())
        route = self.tr("Источник → Область → Обработка → Результат")
        stage = {
            "source": self.tr("Источник"),
            "region": self.tr("Область"),
            "configure": self.tr("Обработка"),
            "wait": self.tr("Обработка"),
            "run": self.tr("Обработка"),
            "result": self.tr("Результат"),
        }[self._action]
        self.route.set_route(self.tr("Сейчас: {stage}").format(stage=stage) + " · " + route + (" · " + status if status else ""))
        return True

    def _processing_choices(self):
        panel = self.owner.cv_panel_widget
        mode_box = getattr(panel, "mode_box", None)
        method_box = getattr(panel, "single_method_box", None)
        if mode_box is None or method_box is None:
            return ()
        if find_algo_mode_index(mode_box, UI_MODE_SINGLE_METHOD) < 0:
            return ()
        choices = (
            ("Edges", self.tr("Найти границы")),
            ("Color", self.tr("Выделить цвет")),
            ("AdaptiveThreshold", self.tr("Получить адаптивную маску")),
        )
        return tuple((key, text) for key, text in choices if find_algo_mode_index(method_box, key) >= 0)

    def _choose_processing(self, mode_key, element_id):
        if not self.refresh() or self._selection_id != element_id:
            return
        if mode_key not in dict(self._processing_choices()):
            return
        # The normal selector owns cached parameters, mode persistence and auto
        # recalculation. This explicit task choice never resets its parameters.
        self._reveal(self.owner.cv_panel_scroll, automatic=True)
        set_current_algo_mode(self.owner.cv_panel_widget, mode_key)

    def _show_processing_choices(self):
        self.quick_menu.clear()
        element_id = self._selection_id
        for mode_key, text in self._processing_choices():
            action = self.quick_menu.addAction(text)
            action.setData(mode_key)
            action.triggered.connect(lambda _checked=False, key=mode_key: self._choose_processing(key, element_id))
        if not self.quick_menu.isEmpty():
            self.quick_menu.popup(self.next_button.mapToGlobal(QPoint(0, self.next_button.height())))

    def _tab_changed(self, _index):
        if not self._navigating:
            self._automatic_previous_tab = self._automatic_tab = None
            self._automatic_dock_visible = None

    def _reveal(self, widget, *, automatic=False):
        tabs = self.owner.capture_tabs
        if automatic:
            if tabs.currentWidget() is widget and self.owner.capture_dock.isVisible():
                return
            if self._automatic_previous_tab is None:
                self._automatic_previous_tab = tabs.currentWidget()
                self._automatic_dock_visible = self.owner.capture_dock.isVisible()
            self._automatic_tab = widget
        else:
            self._automatic_previous_tab = self._automatic_tab = None
            self._automatic_dock_visible = None
        focus = QApplication.focusWidget()
        self._navigating = True
        try:
            self.owner.capture_dock.show()
            tabs.setCurrentWidget(widget)
        finally:
            self._navigating = False
        if automatic and focus is not None and isValid(focus):
            focus.setFocus(Qt.FocusReason.OtherFocusReason)

    def _restore_automatic_tab(self):
        tabs = self.owner.capture_tabs
        previous = self._automatic_previous_tab
        if previous is not None and isValid(previous) and tabs.currentWidget() is self._automatic_tab:
            self._navigating = True
            try:
                tabs.setCurrentWidget(previous)
                if self._automatic_dock_visible is False:
                    self.owner.capture_dock.hide()
            finally:
                self._navigating = False
        self._automatic_previous_tab = self._automatic_tab = None
        self._automatic_dock_visible = None

    def _configure(self):
        self._reveal(self.owner.cv_panel_scroll)
        group = getattr(self.owner.cv_panel_widget, "algo_group", None)
        if group is not None:
            self.owner.cv_panel_scroll.ensureWidgetVisible(group)

    def _advance(self):
        # Revalidate on click rather than dispatching a 300ms-old projection.
        if not self.refresh():
            return
        if self._action == "source":
            self._reveal(self.owner.screen_capture_widget)
        elif self._action == "region":
            tools = self.owner.tools_panel
            if tools.select_creation_intent(CreationIntent.ELEMENT):
                tools.select_creation_shape("rect")
        elif self._action == "configure":
            self._show_processing_choices()
        elif self._action == "run":
            self.owner.deferred_cv_binding.run(self._selection_id)
        elif self._action == "result":
            self._reveal(self.owner.cv_panel_scroll)
            self.owner.cv_panel_widget.preview.show_large_preview()
