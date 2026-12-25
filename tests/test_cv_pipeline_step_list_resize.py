from PySide6.QtCore import QSize
from PySide6.QtGui import QResizeEvent
from PySide6.QtWidgets import QApplication, QListWidgetItem, QWidget

from screen_selector.cv.pipeline.ui.steps_list import StepsListWidget


class _Card(QWidget):
    def prepare_for_width(self, width):
        self.measured_width = width

    def minimumSizeHint(self):
        return QSize(100, 50)

    def heightForWidth(self, width):
        return 72


def test_layout_triggered_resize_does_not_reenter_card_layout(qtbot, monkeypatch):
    steps = StepsListWidget(lambda *_args: None)
    qtbot.addWidget(steps)
    item = QListWidgetItem(steps)
    card = _Card(steps)
    steps.setItemWidget(item, card)
    layout_calls = []

    def layout_with_viewport_resize():
        layout_calls.append(item.sizeHint())
        if len(layout_calls) == 1:
            # Scrollbar/layout changes can deliver a resize before layout returns.
            QApplication.sendEvent(
                steps, QResizeEvent(steps.size(), steps.size())
            )

    monkeypatch.setattr(steps, "doItemsLayout", layout_with_viewport_resize)
    steps.sync_card_sizes()
    QApplication.processEvents()

    assert len(layout_calls) == 1
    assert item.sizeHint() == QSize(card.measured_width, 72)
    assert steps.itemWidget(item) is card
