from PySide6.QtCore import Qt
from PySide6.QtWidgets import QApplication, QLabel, QScrollArea, QVBoxLayout, QWidget

from ui_common.scroll_area import install_scroll_area_content_guard


def test_queued_content_refresh_retires_when_content_is_destroyed(qtbot, qapp):
    from PySide6.QtCore import QCoreApplication, QEvent
    from shiboken6 import isValid
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    content = QWidget()
    scroll.setWidget(content)
    guard = install_scroll_area_content_guard(scroll, content)
    guard.schedule_refresh()
    content.deleteLater()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    assert not isValid(content) and guard._content is None
    qapp.processEvents()
    guard.refresh()
    assert not guard._pending


def test_content_guard_cyclic_wrapper_finalization_has_no_traceback(qapp, capfd):
    import gc
    from weakref import ref
    from shiboken6 import isValid
    from PySide6.QtCore import QCoreApplication, QEvent

    def owned_tree():
        scroll = QScrollArea()
        content = QWidget()
        scroll.setWidget(content)
        guard = install_scroll_area_content_guard(scroll, content)
        guard.schedule_refresh()
        return ref(scroll), ref(content), ref(guard)

    # The scroll/guard wrappers form a cycle; native child destruction can
    # emit destroyed after GC has cleared a receiver wrapper's Python state.
    references = [item for _ in range(3) for item in owned_tree()]
    gc.collect()
    QCoreApplication.sendPostedEvents(None, QEvent.Type.DeferredDelete)
    qapp.processEvents()
    gc.collect()
    assert all(item() is None or not isValid(item()) for item in references)
    captured = capfd.readouterr()
    assert "Traceback" not in captured.err
    assert "AttributeError" not in captured.err


def test_content_guard_does_not_dereference_a_foreign_qt_wrapper(qtbot):
    from PySide6.QtGui import QStandardItem

    class ForeignItem(QStandardItem):
        calls = 0

        def type(self):
            self.calls += 1
            return super().type()

    scroll = QScrollArea()
    content = QWidget()
    scroll.setWidget(content)
    qtbot.addWidget(scroll)
    guard = install_scroll_area_content_guard(scroll, content)
    item = ForeignItem()
    assert guard.eventFilter(content, item) is False
    assert item.calls == 0


_APP = QApplication.instance() or QApplication([])


def _drain_events() -> None:
    for _ in range(5):
        _APP.processEvents()


def test_scroll_area_content_guard_preserves_vertical_content_height():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    for index in range(18):
        label = QLabel(f"Row {index}", content)
        label.setFixedHeight(24)
        layout.addWidget(label)
    scroll.setWidget(content)
    install_scroll_area_content_guard(scroll, content)

    scroll.resize(180, 120)
    scroll.show()
    _drain_events()

    assert content.minimumHeight() >= content.layout().sizeHint().height()
    assert scroll.verticalScrollBar().maximum() > 0
    for label in content.findChildren(QLabel):
        assert label.height() == 24

    scroll.close()


def test_scroll_area_content_guard_tracks_dynamic_layout_growth():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    layout = QVBoxLayout(content)
    layout.setContentsMargins(0, 0, 0, 0)
    scroll.setWidget(content)
    install_scroll_area_content_guard(scroll, content)
    scroll.resize(180, 90)
    scroll.show()
    _drain_events()
    initial_min_height = content.minimumHeight()

    for index in range(12):
        label = QLabel(f"Dynamic {index}", content)
        label.setFixedHeight(22)
        layout.addWidget(label)
    _drain_events()

    assert content.minimumHeight() > initial_min_height
    assert scroll.verticalScrollBar().maximum() > 0

    scroll.close()


def test_scroll_area_content_guard_supports_widgets_with_layout_attribute():
    scroll = QScrollArea()
    scroll.setWidgetResizable(True)
    content = QWidget()
    content.layout = QVBoxLayout(content)
    content.layout.setContentsMargins(0, 0, 0, 0)
    for index in range(10):
        label = QLabel(f"Shadowed {index}", content)
        label.setFixedHeight(24)
        content.layout.addWidget(label)
    scroll.setWidget(content)
    install_scroll_area_content_guard(scroll, content)

    scroll.resize(180, 90)
    scroll.show()
    _drain_events()

    assert content.minimumHeight() >= content.layout.sizeHint().height()
    assert scroll.verticalScrollBar().maximum() > 0

    scroll.close()
