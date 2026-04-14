from __future__ import annotations

from typing import Callable, List, Optional

from PySide6.QtCore import Qt
from PySide6.QtWidgets import QListWidget, QWidget


class StepsListWidget(QListWidget):
    def __init__(
        self,
        on_reordered: Callable[[List[str], List[str]], None],
        parent: Optional[QWidget] = None,
    ):
        super().__init__(parent)
        self._on_reordered = on_reordered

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

