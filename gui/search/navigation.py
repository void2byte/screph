"""Resolve stable translation identities against the live settings widget tree."""
from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Qt, QTimer
from PySide6.QtGui import QPainter, QPalette, QPen
from PySide6.QtWidgets import (
    QAbstractButton, QGroupBox, QLabel, QLineEdit, QScrollArea,
    QTabWidget, QWidget,
)

from gui.search.index import SearchEntry


class SearchHighlight(QWidget):
    """Short-lived overlay; never overwrites the target's palette or stylesheet."""

    def __init__(self, target: QWidget):
        super().__init__(target)
        self.setObjectName("settings_search_highlight")
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setAttribute(Qt.WidgetAttribute.WA_NoSystemBackground)
        self.setGeometry(target.rect())
        self.show()
        self.raise_()
        self._timer = QTimer(self)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self.deleteLater)
        self._timer.start(2500)

    def paintEvent(self, event):
        with QPainter(self) as painter:
            painter.setPen(QPen(self.palette().color(QPalette.ColorRole.Highlight), 3))
            painter.drawRect(self.rect().adjusted(2, 2, -2, -2))


def _in_context(widget: QWidget, root: QWidget, context: str) -> bool:
    current = widget
    while current is not None:
        if any(cls.__name__ == context for cls in type(current).__mro__):
            return True
        if current is root:
            break
        current = current.parentWidget()
    return False


def resolve_target(root: QWidget, entry: SearchEntry) -> QWidget | None:
    """Exact matches only; duplicates are unavailable, never first-match wins."""
    contexts = entry.target_contexts
    # These owners expose an explicit, finite lazy-subpage navigation contract.
    lazy_pages = {"SamModelsTab": "models_tab", "OmniParserModelsTab": "omniparser_tab"}
    lazy_attrs = {lazy_pages[c] for c in contexts if c in lazy_pages}
    if len(lazy_attrs) == 1 and type(root).__name__ == "CVSettingsTab":
        root.ensure_settings_subpage(next(iter(lazy_attrs)))

    primary, secondary = set(), set()
    for context in contexts:
        translated = QCoreApplication.translate(context, entry.source_text)
        for widget in [root, *root.findChildren(QWidget)]:
            if not _in_context(widget, root, context):
                continue
            text = None
            if isinstance(widget, (QLabel, QAbstractButton)):
                text = widget.text()
            elif isinstance(widget, QGroupBox):
                text = widget.title()
            elif isinstance(widget, QLineEdit):
                text = widget.placeholderText()
            if text == translated:
                primary.add(widget)
            if widget.toolTip() == translated and translated:
                secondary.add(widget)
            if isinstance(widget, QTabWidget):
                for index in range(widget.count()):
                    if widget.tabText(index) == translated:
                        primary.add(widget.widget(index))
    # A label's declared buddy is an exact control binding. Composite controls
    # may repeat their tooltip on a parent: prefer the contained target only
    # when ancestry proves the relationship; separate duplicates stay ambiguous.
    candidates = {
        widget.buddy() if isinstance(widget, QLabel) and widget.buddy() is not None else widget
        for widget in (primary or secondary)
    }
    candidates = {widget for widget in candidates
                  if not any(widget is not other and widget.isAncestorOf(other)
                             for other in candidates)}
    return next(iter(candidates)) if len(candidates) == 1 else None


def reveal_target(target: QWidget) -> None:
    """Reveal ancestors outside-in, then scroll and decorate after layout."""
    ancestors = []
    current = target.parentWidget()
    while current is not None:
        ancestors.append(current)
        current = current.parentWidget()
    from gui.ui_helpers import CollapsibleSection
    for parent in reversed(ancestors):
        if isinstance(parent, QTabWidget):
            for index in range(parent.count()):
                page = parent.widget(index)
                if page is target or page.isAncestorOf(target):
                    parent.setCurrentIndex(index)
                    break
        elif isinstance(parent, CollapsibleSection):
            parent.set_expanded(True)

    # A target-owned timer cancels safely if the lazy page/window is destroyed.
    timer = QTimer(target)
    timer.setSingleShot(True)

    def finish():
        for parent in ancestors:
            if isinstance(parent, QScrollArea):
                parent.ensureWidgetVisible(target, 24, 24)
        focus = target.buddy() if isinstance(target, QLabel) else target
        if focus is not None and focus.focusPolicy() != Qt.FocusPolicy.NoFocus:
            focus.setFocus(Qt.FocusReason.OtherFocusReason)
        for previous in target.findChildren(SearchHighlight):
            previous.deleteLater()
        SearchHighlight(target)
        timer.deleteLater()

    timer.timeout.connect(finish)
    timer.start(0)
