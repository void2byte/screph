"""Immediate Qt interactions for presentation-free functional journeys."""
from PySide6.QtCore import QObject, Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QScrollArea, QToolButton
from shiboken6 import isValid


class NativeQtActions:
    def __init__(self, ex):
        self.ex = ex

    def reveal(self, widget):
        from screen_selector.cv.panel.panel_block import PanelBlock
        if widget is None or not isValid(widget):
            raise RuntimeError("Functional action target is unavailable")
        modal = QApplication.activeModalWidget()
        ancestors = []
        parent = widget.parentWidget()
        while parent is not None:
            ancestors.append(parent)
            parent = parent.parentWidget()
        # QWidget.isAncestorOf stops at child windows; a modeless editor owned
        # by the modal is still an accessible part of that modal's UI.
        if modal is not None and widget is not modal and modal not in ancestors:
            raise RuntimeError("Functional action cannot bypass an active modal")
        self.ex.panel_focus.focus(widget)
        for parent in reversed(ancestors):
            if isinstance(parent, PanelBlock) and parent.display_mode() == "collapsed":
                toggle = parent.findChild(QToolButton, options=Qt.FindChildOption.FindDirectChildrenOnly)
                if toggle is not None and toggle is not widget:
                    QTest.mouseClick(toggle, Qt.MouseButton.LeftButton)
        # Moving an inner viewport changes the target's outer coordinates.
        # Reveal inside-out after expanded blocks have received their layout.
        for parent in ancestors:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(widget, 12, 12)
        if not widget.isVisible() or not widget.isEnabled():
            raise RuntimeError("Functional action target is hidden or disabled: " + widget.objectName())

    def move(self, widget):
        self.reveal(widget)
        QTest.mouseMove(widget, widget.rect().center())
        if False:
            yield

    def click(self, widget, *, position=None, modifiers=Qt.KeyboardModifier.NoModifier,
              after_click=None, feedback=True):
        from application_test_lab.demo_gestures import _click_point
        self.reveal(widget)
        try:
            point = _click_point(widget, widget.window(), position)
        except RuntimeError:
            # A mode change can post a Qt layout update. Wait for an actual
            # clickable target, never replace layout readiness with a hold.
            points = []
            def ready():
                self.reveal(widget)
                try:
                    point = _click_point(widget, widget.window(), position)
                except RuntimeError:
                    return False
                points[:] = [point]
                return True
            yield self.ex.wait(ready, "Контрол готов к вводу: " + widget.objectName(), 5)
            point = points[0]
        QTest.mouseClick(widget, Qt.MouseButton.LeftButton, modifiers, pos=point)
        if after_click is not None:
            after_click()
        if False:
            yield

    def key(self, widget, key, *, modifiers=Qt.KeyboardModifier.NoModifier):
        self.reveal(widget)
        widget.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(widget, key, modifiers)
        if False:
            yield

    def choose(self, widget, value, *, role=Qt.ItemDataRole.UserRole, index=None,
               add=False, accepted=None):
        from mode_plugins.qt_picker import ContextPicker
        if isinstance(widget, ContextPicker):
            yield from self._choose_program_mode(widget, value, role=role, index=index)
            return
        from application_test_lab.demo_choices import ItemTarget, _choice_index
        self.reveal(widget)
        index, model_index = _choice_index(widget, value, role, index)
        widget.setFocus(Qt.FocusReason.OtherFocusReason)
        QTest.keyClick(widget, Qt.Key.Key_F4)
        view = widget.view()
        try:
            yield self.ex.wait(view.isVisible, "Открыт список выбора", 5)
            index, model_index = _choice_index(widget, value, role)
            view.doItemsLayout()
            view.scrollTo(model_index)
            target = ItemTarget(view, model_index, add=add, operation=hasattr(widget, "addRequested"))
            rectangle = target.item_rect().intersected(view.viewport().rect())
            if rectangle.isEmpty():
                raise RuntimeError("Functional choice is outside the popup")
            QTest.mouseClick(view.viewport(), Qt.MouseButton.LeftButton, pos=rectangle.center())
        finally:
            if isValid(widget):
                widget.hidePopup()
        if not (accepted() if accepted is not None else widget.currentData(role) == value):
            raise AssertionError("Native choice did not accept " + str(value))

    def _choose_program_mode(self, widget, value, *, role, index):
        index = widget.findData(value, role) if index is None else index
        if index < 0:raise ValueError("Unknown program mode/submode")
        yield from self.key(widget, Qt.Key.Key_F4)
        menu = widget.mode_menu
        yield self.ex.wait(menu.isVisible, "Открыто меню режимов", 5)
        parent = next(a for a in menu.actions() if any(c.data() == index for c in a.menu().actions()))
        yield from self.click(menu, position=lambda:menu.actionGeometry(parent).center())
        submenu = parent.menu()
        yield self.ex.wait(submenu.isVisible, "Открыт список подрежимов", 5)
        action = next(a for a in submenu.actions() if a.data() == index)
        yield from self.click(submenu, position=lambda:submenu.actionGeometry(action).center())
        if widget.currentIndex() != index:raise AssertionError("Program context was not accepted")

    def processing_method(self, panel, key):
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_algo_ui_mode, get_current_single_method_key
        if get_current_algo_ui_mode(panel) in ("pipeline_linear", "pipeline_graph"):
            yield from self.choose(panel.single_method_box, "no_processing", role=MODE_KEY_ROLE,
                                  accepted=lambda: get_current_algo_ui_mode(panel) == "no_processing")
        yield from self.choose(panel.single_method_box, key, role=MODE_KEY_ROLE,
            accepted=lambda: get_current_algo_ui_mode(panel) == "no_processing" if key == "no_processing"
            else get_current_algo_ui_mode(panel) == "single_method" and get_current_single_method_key(panel) == key)
        mode = get_current_algo_ui_mode(panel)
        if not (mode == "no_processing" if key == "no_processing" else
                mode == "single_method" and get_current_single_method_key(panel) == key):
            raise AssertionError("Native processing picker did not accept " + key)

    def processing_view(self, panel, key):
        from screen_selector.cv.panel.constants import MODE_KEY_ROLE, get_current_algo_ui_mode
        if key not in ("pipeline_linear", "pipeline_graph"):
            raise ValueError("Unknown processing view: " + key)
        mode = get_current_algo_ui_mode(panel)
        if mode == "no_processing":
            yield from self.processing_method(panel, "Edges")
        if key == "pipeline_linear" and mode in ("no_processing", "single_method"):
            yield from self.choose(panel.single_method_box, "Edges", role=MODE_KEY_ROLE, add=True,
                                  accepted=lambda: len(panel.pipeline_editor.get_spec().steps) == 2)
        tabs, index = panel.processing_view_tabs, 0 if key == "pipeline_linear" else 1
        if not tabs.isTabEnabled(index):
            raise RuntimeError("Processing view is disabled")
        yield from self.click(tabs, position=lambda: tabs.tabRect(index).center())
        if get_current_algo_ui_mode(panel) != key:
            raise AssertionError("Native processing view did not accept " + key)


class NativeModalOwner(QObject):
    """Use the existing modal click lifecycle with immediate native actions."""
    def __init__(self, ex, actions):
        super().__init__(ex)
        self.ex, self.clock, self.actions = ex, ex.clock, actions

    def _click_widget(self, widget, *, feedback=True):
        for wait in self.actions.click(widget):
            yield wait.predicate, wait.label, wait.deadline


class NativePanelFocus:
    """Reveal existing lower controls immediately and restore the Canvas space."""
    def __init__(self, ex):
        self.ex, self.dock = ex, ex.selector.capture_dock
        self.original_height = None
        self.after_resize = None
        ex.defer(self.close)

    def _resize(self, height):
        self.ex.selector.resizeDocks([self.dock], [height], Qt.Orientation.Vertical)
        if self.after_resize is not None:
            self.after_resize()

    def focus(self, widget):
        if not isValid(self.dock) or self.dock.isFloating():
            return
        if widget is self.dock or self.dock.isAncestorOf(widget):
            if self.original_height is None:
                self.original_height = self.dock.height()
                self._resize(max(self.original_height, round(self.ex.selector.height() * .58)))
        elif self.ex.selector.isAncestorOf(widget):
            self.close()

    def restore(self):
        self.close()
        if False:
            yield

    def close(self):
        if self.original_height is not None and isValid(self.dock):
            height, self.original_height = self.original_height, None
            self._resize(height)
