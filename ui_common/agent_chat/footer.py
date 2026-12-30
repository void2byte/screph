"""A single row of chat controls. A narrow row moves the actual controls into «Ещё»."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QSize, Qt, QTimer
from PySide6.QtWidgets import QAbstractButton, QHBoxLayout, QLabel, QLayout, QSizePolicy, QToolButton, QVBoxLayout, QWidget

from .controls import ChatIconButton, ChatOptionsMenu


class ChatFooter(QWidget):
    """Keep primary actions in sight. A higher priority stays in the row longer."""

    def __init__(self, parent, *, spacing=4):
        super().__init__(parent)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        self._row = QHBoxLayout(self)
        self._row.setSizeConstraint(QLayout.SizeConstraint.SetNoConstraint)
        self._row.setProperty("screph_keep_spread_row", True)
        self._row.setContentsMargins(0, 0, 0, 0)
        self._row.setSpacing(spacing)
        self._row.addStretch()
        self.more = ChatIconButton("more", self)
        self.more.setObjectName("chatFooterMore")
        self.more.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.popup = ChatOptionsMenu(self.more)
        self.more.setMenu(self.popup)
        self._row.addWidget(self.more)
        self.more.hide()
        self._start = []
        self._end = []
        self._choices = {}
        self._folded = set()
        self._update = QTimer(self)
        self._update.setSingleShot(True)
        self._update.timeout.connect(self._arrange)
        self.popup.aboutToShow.connect(self._captions)
        self._captions()

    def add(self, widget, *, leading=False, priority=None, field=None, before=None):
        """Unranked controls are pinned. The owner still decides availability and visibility.

        ``before``: a pinned control on the right which the new one precedes.
        """
        group = self._start if leading else self._end
        position = sum(w not in self._folded for w in group) if leading else -1
        if before is None:
            group.append(widget)
        else:
            position = self._row.indexOf(before)
            group.insert(group.index(before), widget)
        if priority is None:
            self._row.insertWidget(position, widget)
        else:
            # The host can move even while its child has been hidden by the domain.
            # Its own visibility never overrides e.g. the choice of backend or the busy state.
            host = QWidget(self)
            box = QVBoxLayout(host)
            box.setContentsMargins(0, 0, 0, 0)
            box.setSpacing(2)
            caption = QLabel(host)
            caption.setTextFormat(Qt.TextFormat.PlainText)
            caption.setBuddy(field if field is not None else widget)
            caption.hide()
            box.addWidget(caption)
            box.addWidget(widget)
            self._choices[widget] = (priority, host, caption)
            if isinstance(widget, QAbstractButton):
                widget.clicked.connect(self.popup.close)
            widget.installEventFilter(self)
            host.installEventFilter(self)
            self._row.insertWidget(position, host)
        self._update.start(0)

    def _captions(self):
        self.more.set_label(self.tr("Ещё"))
        for _, _, caption in self._choices.values():
            caption.setText(caption.buddy().accessibleName())
        # Qt caches the geometry of the single QWidgetAction between openings.
        action, = self.popup.actions()
        self.popup.removeAction(action)
        self.popup.addAction(action)

    def _present(self):
        return [w for w in self._start + self._end if not w.isHidden()]

    def _size(self, controls):
        sizes = [w.sizeHint().expandedTo(w.minimumSizeHint()).expandedTo(w.minimumSize()) for w in controls]
        return QSize(sum(s.width() for s in sizes) + self._row.spacing() * max(0, len(sizes) - 1),
                     max((s.height() for s in sizes), default=0))

    def sizeHint(self):
        return self._size(self._present())

    def minimumSizeHint(self):
        controls = self._present()
        pinned = [w for w in controls if w not in self._choices]
        if len(pinned) < len(controls):
            pinned.append(self.more)
        return self._size(pinned)

    def _arrange(self):
        if not self.isVisible():
            return
        controls = self._present()
        folded = set()
        if self._size(controls).width() > self.width():
            candidates = sorted((w for w in controls if w in self._choices), key=lambda w: self._choices[w][0])
            for widget in candidates:
                folded.add(widget)
                if self._size([w for w in controls if w not in folded] + [self.more]).width() <= self.width():
                    break
        if folded != self._folded:
            self.popup.close()
            self._folded = folded
        self.more.setVisible(bool(folded))
        for widget, (_, host, caption) in self._choices.items():
            in_menu = widget in folded
            caption.setVisible(in_menu and bool(caption.buddy().accessibleName())
                               and not (isinstance(widget, QAbstractButton) and widget.text()))
            if in_menu and host.parentWidget() is self:
                self.popup.content_layout.addWidget(host)
            elif not in_menu and host.parentWidget() is not self:
                # Restore registration order on either side of the spacer.
                order = self._start if widget in self._start else self._end
                previous = sum(w not in folded for w in order[:order.index(widget)])
                index = previous if widget in self._start else self._row.indexOf(self.more) + 1 + previous
                self._row.insertWidget(index, host)
            host.setVisible(not widget.isHidden())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._arrange()

    def showEvent(self, event):
        super().showEvent(event)
        self._arrange()

    def eventFilter(self, source, event):
        if event.type() in (QEvent.Type.ShowToParent, QEvent.Type.HideToParent, QEvent.Type.LayoutRequest):
            if source in self._choices and event.type() != QEvent.Type.LayoutRequest:
                self._choices[source][1].setVisible(not source.isHidden())
            self._update.start(0)
        return False

    def event(self, event):
        if event.type() == QEvent.Type.LayoutRequest:
            self._update.start(0)
        elif event.type() == QEvent.Type.LanguageChange:
            self._captions()
        return super().event(event)
