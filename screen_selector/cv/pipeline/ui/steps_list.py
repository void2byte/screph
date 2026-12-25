from __future__ import annotations

from typing import Callable, List, Optional

from PySide6.QtCore import QSize, Qt, QTimer
from PySide6.QtWidgets import QListWidget, QWidget


class StepsListWidget(QListWidget):
    def __init__(
        self,
        on_reordered: Callable[[List[str], List[str]], None],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._on_reordered = on_reordered
        self._syncing_card_sizes = False
        self._card_size_timer = QTimer(self)
        self._card_size_timer.setSingleShot(True)
        self._card_size_timer.timeout.connect(self.sync_card_sizes)

    def sync_card_sizes(self) -> None:
        if self._syncing_card_sizes:
            self._card_size_timer.start(0)
            return
        self._card_size_timer.stop()
        self._syncing_card_sizes = True
        try:
            available_width = max(1, self.viewport().width() - 2 * self.spacing())
            changed = False
            for index in range(self.count()):
                item = self.item(index)
                card = self.itemWidget(item)
                if card is not None:
                    card.prepare_for_width(available_width)
                    width = max(available_width, card.minimumSizeHint().width())
                    height = max(card.minimumSizeHint().height(), card.heightForWidth(width))
                    size = QSize(width, height)
                    if item.sizeHint() != size:
                        item.setSizeHint(size)
                        changed = True
            if changed:
                self.doItemsLayout()
        finally:
            self._syncing_card_sizes = False

    def resizeEvent(self, event) -> None:
        super().resizeEvent(event)
        # A relayout may change scrollbars and resize the viewport again.  Wait
        # until Qt finishes that event before measuring the resulting width.
        self._card_size_timer.start(0)

    def dropEvent(self, event) -> None:
        before = []
        try:
            before = [
                str(self.item(i).data(Qt.ItemDataRole.UserRole) or "")
                for i in range(self.count())
            ]
        except Exception:
            before = []

        super().dropEvent(event)

        after = []
        try:
            after = [
                str(self.item(i).data(Qt.ItemDataRole.UserRole) or "")
                for i in range(self.count())
            ]
        except Exception:
            after = []

        if before and after and before != after:
            try:
                self._on_reordered(before, after)
            except Exception:
                pass

