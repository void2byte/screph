"""An opt-in character presentation beside actual, still usable Qt controls."""
from __future__ import annotations

from PySide6.QtCore import QEvent, QPointF, Qt
from PySide6.QtWidgets import (
    QApplication, QGridLayout, QHBoxLayout, QLabel, QLineEdit,
    QPushButton, QSizePolicy, QVBoxLayout, QWidget,
)

from screph_character.presentation.host import PresentationHost
from screph_character.robot_actor import RobotActor


class PresentationPlayground(QWidget):
    """Manual component fixture; actions never start an automatic playlist."""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("robotPresentationPlayground")
        self.resize(1000, 720)
        self.setMinimumSize(760, 620)
        self.click_count = 0
        self._placed = False
        self._state = "idle"
        layout = QVBoxLayout(self)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        self.title = QLabel(self)
        font = self.title.font()
        font.setPointSize(font.pointSize() + 7)
        font.setBold(True)
        self.title.setFont(font)
        layout.addWidget(self.title)
        self.caption = QLabel(self)
        self.caption.setWordWrap(True)
        layout.addWidget(self.caption)

        self.stage = QWidget(self)
        self.stage.setObjectName("robotPresentationStage")
        self.stage.setAutoFillBackground(True)
        self.stage.setMinimumSize(680, 360)
        layout.addWidget(self.stage, 1)
        stage_layout = QVBoxLayout(self.stage)
        stage_layout.setContentsMargins(28, 26, 28, 24)
        stage_layout.setSpacing(14)
        self.source_label = QLabel(self.stage)
        stage_layout.addWidget(self.source_label, 0, Qt.AlignmentFlag.AlignHCenter)
        targets = QHBoxLayout()
        targets.setSpacing(32)
        targets.addStretch()
        self.button = QPushButton(self.stage)
        self.button.setObjectName("robotPresentationSourceButton")
        self.button.setSizePolicy(QSizePolicy.Policy.Fixed, QSizePolicy.Policy.Fixed)
        self.button.clicked.connect(self._pressed)
        self.button_host = PresentationHost(self.button, self.stage, margin=12)
        targets.addWidget(self.button_host, 0, Qt.AlignmentFlag.AlignTop)
        self.field = QLineEdit(self.stage)
        self.field.setObjectName("robotPresentationSourceField")
        self.field.setText(self.tr("Привет, Screph!"))
        # A short, editable source has a content-derived compact width.
        self.field.setMinimumWidth(self.field.fontMetrics().horizontalAdvance("Привет, Screph!  ") + 20)
        self.field.setMaximumWidth(self.field.minimumWidth())
        self.field_host = PresentationHost(self.field, self.stage, margin=12)
        targets.addWidget(self.field_host, 0, Qt.AlignmentFlag.AlignTop)
        targets.addStretch()
        stage_layout.addLayout(targets)
        stage_layout.addStretch(1)

        self.actor = RobotActor(self.stage, base_scale=1.65)
        # Leave room above the sources for the approaching character's head.
        headroom = round(-self.actor.robot.boundingRect().top() * self.actor.character_scale) + 16
        stage_layout.setContentsMargins(28, headroom, 28, 24)
        self.actor.presentationChanged.connect(self._presentation_changed)
        self.actor.show()
        self.actor.raise_()

        actions = QGridLayout()
        actions.setSpacing(10)
        self.push_action = self._action("robotPresentationPush", self.run_push)
        self.button_action = self._action("robotPresentationButton", self.run_button)
        self.field_action = self._action("robotPresentationField", self.run_field)
        self.depth_action = self._action("robotPresentationDepth", self.run_depth)
        self.cancel_action = self._action("robotPresentationCancel", self.cancel)
        for column, action in enumerate((self.push_action, self.button_action, self.field_action)):
            actions.addWidget(action, 0, column)
        actions.addWidget(self.depth_action, 1, 0)
        actions.addWidget(self.cancel_action, 1, 1, 1, 2)
        layout.addLayout(actions)
        self.status = QLabel(self)
        self.status.setObjectName("robotPresentationStatus")
        self.status.setWordWrap(True)
        layout.addWidget(self.status)
        self.retranslate_ui()

    def _action(self, name, callback):
        button = QPushButton(self)
        button.setObjectName(name)
        button.setFocusPolicy(Qt.FocusPolicy.StrongFocus)
        button.clicked.connect(callback)
        return button

    def _pressed(self):
        self.click_count += 1
        self.button.setText(self.tr("Нажатий: {0}").format(self.click_count))

    def _presentation_changed(self, state):
        self._state = state
        self._update_status()
        # Disabling the focused action would move focus back to a source
        # control, suppressing its opted-in push. A new action replaces the
        # existing presentation through the actor's public session contract.
        self.cancel_action.setEnabled(self.actor.presentation.busy)

    def _update_status(self):
        labels = {
            "idle": self.tr("Готов к следующему действию"),
            "push": self.tr("Толкает кнопку"),
            "approach": self.tr("Приближается к зрителю"),
            "settle": self.tr("Кнопка возвращается на место"),
            "grip": self.tr("Берёт изображение элемента"),
            "forward": self.tr("Несёт элемент к зрителю"),
            "hold": self.tr("Показывает элемент"),
            "back": self.tr("Несёт элемент обратно"),
            "release": self.tr("Возвращает изображение элемента"),
            "return": self.tr("Возвращается на площадку"),
            "recover": self.tr("Отпускает элемент и плавно возвращается на площадку"),
        }
        self.status.setText(labels.get(self._state, self.tr("Выполняет действие")))

    def run_push(self):
        return self.actor.push_widget(self.button)

    def run_button(self):
        return self.actor.present_widget(self.button, hold=1.5, scale=2.0)

    def run_field(self):
        return self.actor.present_widget(self.field, hold=1.5, scale=2.0)

    def run_depth(self):
        return self.actor.approach_viewer(hold=1.2, scale=2.0)

    def cancel(self):
        self.actor.cancel_presentation()

    def place_actor(self):
        """Place feet in the free lower region, after the actual layout exists."""
        self.actor.place(QPointF(
            self.stage.width() * .30,
            self.stage.height() - 36 - self.actor.FOOT_Y * self.actor.character_scale,
        ))
        self.actor.raise_()
        self._placed = True

    def showEvent(self, event):
        super().showEvent(event)
        self.layout().activate()
        self.stage.layout().activate()
        if not self._placed:
            self.place_actor()
            self.push_action.setFocus(Qt.FocusReason.OtherFocusReason)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if self._placed and not self.actor.presentation.busy:
            self.layout().activate()
            self.place_actor()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Screph — робот и элементы интерфейса"))
        self.title.setText(self.tr("Робот показывает интерфейс"))
        self.caption.setText(self.tr(
            "Выберите действие. Кнопка остаётся доступной, а текст в поле можно менять во время показа."
        ))
        self.source_label.setText(self.tr("Настоящие элементы интерфейса"))
        self.button.setText(self.tr("Кнопка") if not self.click_count else self.tr("Нажатий: {0}").format(self.click_count))
        self.field.setAccessibleName(self.tr("Редактируемое поле для показа"))
        self.push_action.setText(self.tr("Толкнуть кнопку"))
        self.button_action.setText(self.tr("Показать кнопку"))
        self.field_action.setText(self.tr("Показать поле"))
        self.depth_action.setText(self.tr("Подойти к зрителю"))
        self.cancel_action.setText(self.tr("Вернуться / отменить"))
        self._update_status()
        self.cancel_action.setEnabled(self.actor.presentation.busy)

    def closeEvent(self, event):
        self.actor.stop()
        super().closeEvent(event)


def main():
    from screph_character.demos.preview import configure_preview

    app = QApplication.instance() or QApplication([])
    configure_preview(app)
    window = PresentationPlayground()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
