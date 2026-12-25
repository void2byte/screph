"""An accessible, viewport-clipped CV action anchored to a canvas region."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, QEvent, QPoint, QRect, Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QPushButton, QToolButton


class CVComputeCallout(QFrame):
    run_requested = Signal()
    dismissed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("canvasCVComputeCallout")
        self.setAutoFillBackground(True)
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self._reason = "time"
        layout = QHBoxLayout(self)
        layout.setContentsMargins(5, 4, 4, 4)
        layout.setSpacing(3)
        self.run_button = QPushButton(self)
        self.run_button.setObjectName("canvasCVComputeNow")
        self.run_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.run_button.setStyleSheet(
            "QPushButton { background: palette(highlight); color: palette(highlighted-text); "
            "border: 1px solid palette(highlight); border-radius: 3px; padding: 5px 9px; }"
            "QPushButton:hover { border-color: palette(highlighted-text); }"
        )
        self.run_button.clicked.connect(self.run_requested)
        self.dismiss_button = QToolButton(self)
        self.dismiss_button.setText("×")
        self.dismiss_button.setAutoRaise(True)
        self.dismiss_button.clicked.connect(self.dismissed)
        layout.addWidget(self.run_button)
        layout.addWidget(self.dismiss_button)
        self.retranslate_ui()
        self.hide()

    def set_reason(self, reason: str) -> None:
        self._reason = reason
        self.retranslate_ui()

    def retranslate_ui(self) -> None:
        self.run_button.setText(
            QCoreApplication.translate("CVComputeCallout", "Рассчитать сейчас")
        )
        reasons = {
            "time": QCoreApplication.translate(
                "CVComputeCallout", "Расчёт может занять время."
            ),
            "memory": QCoreApplication.translate(
                "CVComputeCallout", "Расчёт требует много памяти."
            ),
            "external": QCoreApplication.translate(
                "CVComputeCallout", "Метод использует модель или внешний обработчик."
            ),
            "unknown": QCoreApplication.translate(
                "CVComputeCallout", "Стоимость этого расчёта пока неизвестна."
            ),
        }
        hint = QCoreApplication.translate(
            "CVComputeCallout",
            "Можно сначала заполнить описание области. Кнопка доступна две минуты. "
            "Позже используйте «Рассчитать и применить CV» в контекстном меню рамки.",
        )
        self.run_button.setToolTip(reasons[self._reason] + "\n" + hint)
        self.run_button.setAccessibleName(self.run_button.text())
        self.run_button.setAccessibleDescription(self.run_button.toolTip())
        self.dismiss_button.setToolTip(
            QCoreApplication.translate("CVComputeCallout", "Отложить расчёт")
        )
        self.dismiss_button.setAccessibleName(self.dismiss_button.toolTip())
        self.adjustSize()

    def place_near(self, region: QRect, viewport_rect: QRect) -> bool:
        """Use viewport coordinates; never follow an offscreen frame to an edge."""
        if (
            not region.intersects(viewport_rect)
            or viewport_rect.width() < self.sizeHint().width()
        ):
            self.hide()
            return False
        self.adjustSize()
        x = max(
            viewport_rect.left() + 4,
            min(region.left(), viewport_rect.right() - self.width() - 4),
        )
        y = region.bottom() + 8
        if y + self.height() > viewport_rect.bottom() - 4:
            y = region.top() - self.height() - 8
        y = max(
            viewport_rect.top() + 4, min(y, viewport_rect.bottom() - self.height() - 4)
        )
        self.move(QPoint(x, y))
        self.show()
        self.raise_()
        return True

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() in {QEvent.Type.LanguageChange, QEvent.Type.FontChange}:
            self.retranslate_ui()
