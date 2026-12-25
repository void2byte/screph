"""Temporarily prepare an existing demo button for presentation motion."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QObject, Qt
from PySide6.QtWidgets import QBoxLayout, QGridLayout, QLayout, QPushButton, QWidget
from shiboken6 import isValid

from screen_selector.cv.widgets.flow_layout import FlowLayout
from screph_character.presentation.host import PresentationHost


def _owning_layout(layout: QLayout, control: QWidget) -> QLayout | None:
    for index in range(layout.count()):
        item = layout.itemAt(index)
        if item.widget() is control:
            return layout
        child = item.layout()
        if child is not None:
            found = _owning_layout(child, control)
            if found is not None:
                return found
    return None


def _insert_flow_widget(layout: FlowLayout, index: int, widget: QWidget, alignment) -> None:
    # Keep item ownership alive while rebuilding only the tail through public
    # APIs. takeAt removes FlowLayout's style/translation event filters.
    tail = [layout.takeAt(index) for _ in range(max(0, layout.count() - index))]
    layout.addWidget(widget)
    layout.setAlignment(widget, alignment)
    for item in tail:
        child = item.widget()
        if child is not None:
            child.installEventFilter(layout)
        layout.addItem(item)


def _replace_widget(layout: QLayout, original: QWidget, replacement: QWidget):
    if isinstance(layout, FlowLayout):
        index = layout.indexOf(original)
        if index < 0:
            return None
        item = layout.takeAt(index)
        _insert_flow_widget(layout, index, replacement, item.alignment())
        return item
    return layout.replaceWidget(original, replacement, Qt.FindChildOption.FindDirectChildrenOnly)


class BorrowedControl(QObject):
    """Borrow one real QPushButton and restore its layout slot on ``close``.

    The caller registers ``host`` with its RobotActor. This adapter starts no
    timer and sends no input. Box, grid and CV FlowLayout retain item metadata;
    unsupported layouts are rejected before the button is reparented.
    """

    def __init__(self, control: QPushButton):
        if not isinstance(control, QPushButton) or not isValid(control):
            raise ValueError("BorrowedControl requires a live QPushButton")
        parent = control.parentWidget()
        root = parent.layout() if parent is not None else None
        layout = _owning_layout(root, control) if root is not None else None
        if not isinstance(layout, (QBoxLayout, QGridLayout, FlowLayout)):
            raise ValueError("BorrowedControl requires a box, grid or CV FlowLayout slot")
        super().__init__()
        self.control = control
        self._parent = parent
        self._layout = layout
        self._index = layout.indexOf(control)
        self._alignment = layout.itemAt(self._index).alignment()
        self._stretch = layout.stretch(self._index) if isinstance(layout, QBoxLayout) else None
        self._grid_position = (layout.getItemPosition(self._index)
                               if isinstance(layout, QGridLayout) else None)
        self._hidden = control.isHidden()
        self._geometry = control.geometry()
        self._flags = control.windowFlags()
        self._focus_proxy = control.focusProxy()
        self._closed = False

        # Reparenting removes a widget from its layout. Reserve its item first,
        # so PresentationHost cannot collapse the original index/grid cell.
        placeholder = QWidget(parent)
        old_item = _replace_widget(layout, control, placeholder)
        if old_item is None:
            placeholder.deleteLater()
            raise RuntimeError("Could not reserve the button layout slot")
        try:
            self.host = PresentationHost(control, parent)
            replaced = _replace_widget(layout, placeholder, self.host)
            if replaced is None:
                raise RuntimeError("Could not install the presentation host")
            self.host.installEventFilter(self)
            self.host.setVisible(not self._hidden)
        except Exception:
            control.setParent(parent, self._flags)
            _replace_widget(layout, placeholder, control)
            control.setGeometry(self._geometry)
            control.setVisible(not self._hidden)
            host = getattr(self, "host", None)
            if host is not None and isValid(host):
                host.close()
                host.deleteLater()
            raise
        finally:
            placeholder.deleteLater()

    def eventFilter(self, watched, event):
        if watched is self.host and event.type() in {
            QEvent.Type.Close, QEvent.Type.DeferredDelete,
        }:
            self.close()
        return False

    def close(self) -> None:
        """Return the same control, safely tolerating deleted Qt objects."""
        if self._closed:
            return
        self._closed = True
        host = self.host
        if isValid(host):
            host.removeEventFilter(self)
            host.reset()
            host.setFocusProxy(None)
        if isValid(self.control) and isValid(self._parent):
            self.control.setParent(self._parent, self._flags)
            if isValid(self._layout):
                item = (_replace_widget(self._layout, host, self.control) if isValid(host) else None)
                if item is None:
                    if isinstance(self._layout, QBoxLayout):
                        self._layout.insertWidget(self._index, self.control,
                                                  self._stretch, self._alignment)
                    elif isinstance(self._layout, QGridLayout):
                        self._layout.addWidget(self.control, *self._grid_position,
                                               self._alignment)
                    else:
                        _insert_flow_widget(self._layout, min(self._index, self._layout.count()),
                                            self.control, self._alignment)
                self._layout.setAlignment(self.control, self._alignment)
                if isinstance(self._layout, QBoxLayout):
                    self._layout.setStretch(self._layout.indexOf(self.control), self._stretch)
            proxy = self._focus_proxy
            self.control.setFocusProxy(proxy if proxy is not None and isValid(proxy) else None)
            self.control.setGeometry(self._geometry)
            self.control.setVisible(not self._hidden)
        if isValid(host):
            if isValid(self._layout):
                self._layout.removeWidget(host)
            host.close()
            host.deleteLater()
