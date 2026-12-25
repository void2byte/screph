"""The Selector header keeps every control reachable with plain Qt layouts."""

from PySide6.QtCore import QPoint, QRect
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QLabel, QMainWindow, QToolBar, QToolButton, QWidget,
)

from screen_selector.selector.ui.canvas.workspace.authoring_status_bar import HeaderMessages, IntentLabel
from screen_selector.selector.ui.shell.header_strip import HINT_MIN_WIDTH, install_header_strip, toolbar_frame_extent


class _Status(QToolBar):
    """The commands of the Canvas status row around the real hint label."""

    def __init__(self, parent):
        super().__init__(parent)
        self.label = IntentLabel(self)
        self.label.setMinimumWidth(0)
        from PySide6.QtWidgets import QSizePolicy
        self.label.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Preferred)
        self.messages = HeaderMessages(self)
        self.messages.set_hint(self.label)
        self.addWidget(self.messages)
        self.buttons = []
        for text in ("CV", "Tools", "Capture", "Info"):
            button = QToolButton(self)
            button.setText(text)
            self.addWidget(button)
            self.buttons.append(button)
        self.label.set_full_text("Select an element on the canvas or create one, then drag a frame.")

    def width_without_hint(self):
        spacing = max(0, self.layout().spacing())
        widths = [widget.sizeHint().width() for widget in (self.messages, *self.buttons)]
        return toolbar_frame_extent(self) + sum(widths) + spacing * (len(widths) - 1)


def _inside_window(window, widget):
    bounds = QRect(widget.mapTo(window, QPoint(0, 0)), widget.size())
    return widget.isVisible() and window.rect().contains(bounds)


def _settle(qtbot):
    for _ in range(4):
        QApplication.processEvents()
        qtbot.wait(20)


def test_a_message_of_a_loading_window_does_not_lie_over_the_hint(qtbot):
    messages, hint = HeaderMessages(None), QLabel("Select an element")
    qtbot.addWidget(messages)
    messages.set_hint(hint)
    messages.showMessage("Loading the project")
    messages.show()
    _settle(qtbot)
    assert hint.isHidden()
    messages.clearMessage()
    assert hint.isVisible()


def test_header_strip_keeps_controls_visible_hides_hint_then_wraps(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    menu_bar = window.menuBar()
    for title in ("View", "Edit", "File", "Interface context"):
        menu_bar.addMenu(title)
    toolbar = QToolBar(menu_bar)
    controls = QWidget(toolbar)
    controls.setFixedSize(124, 24)
    combo = QComboBox(toolbar)
    combo.setMinimumWidth(150)
    combo.addItem("Automation")
    chip = QToolButton(toolbar)
    chip.setText("MCP")
    assistant = QCheckBox("AI", toolbar)
    for widget in (controls, combo, assistant):
        toolbar.addWidget(widget)
    chip_action = toolbar.insertWidget(toolbar.actions()[-1], chip)
    chip_action.setVisible(False)
    window.program_mode_toolbar = toolbar
    window.canvas_authoring_status = _Status(window)
    strip = install_header_strip(window)
    status = window.canvas_authoring_status
    window.show()
    try:
        window.resize(1600, 400)
        _settle(qtbot)
        assert not strip.wrapped
        assert status.label.text()
        single_height = menu_bar.height()
        status.messages.showMessage("Saved")
        _settle(qtbot)
        assert status.label.isHidden() and menu_bar.height() == single_height
        status.messages.clearMessage()
        _settle(qtbot)
        assert status.label.text()
        for widget in (controls, combo, assistant, *status.buttons):
            assert _inside_window(window, widget), widget

        # A chip that appears later must not push the group into the overflow.
        chip_action.setVisible(True)
        _settle(qtbot)
        assert not strip.wrapped
        for widget in (controls, combo, chip, assistant):
            assert _inside_window(window, widget), widget

        # Short row: the hint gives up its room before anything wraps.
        one_row = status.minimumWidth() + strip.mode_row.minimumSizeHint().width() + 6
        menus = window.width() - strip.available_width()
        window.resize(menus + one_row + HINT_MIN_WIDTH // 2, 400)
        _settle(qtbot)
        assert not strip.wrapped
        assert status.label.width() < HINT_MIN_WIDTH and status.label.text() == ""
        assert status.label.toolTip()
        for widget in (controls, combo, chip, assistant, *status.buttons):
            assert _inside_window(window, widget), widget

        # Too short for one row: the status wraps under the mode row.
        window.resize(menus + one_row - 40, 400)
        _settle(qtbot)
        assert strip.wrapped
        assert menu_bar.height() > single_height
        for widget in (controls, combo, chip, assistant, *status.buttons):
            assert _inside_window(window, widget), widget
    finally:
        window.close()
