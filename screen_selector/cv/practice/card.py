"""One compact next-action card, not a second CV parameter editor."""
from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal, QSignalBlocker
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import QCheckBox, QComboBox, QDockWidget, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from screen_selector.cv.widgets.flow_layout import FlowLayout
from .content import step_content, lesson_title, rubric_labels
from .catalog import EXERCISE, EXERCISES
from .presentation import RectangleGesture
from .pictures import PracticePicture


class PracticeDock(QDockWidget):
    closed = Signal()

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("cvPracticeDock")
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setWindowTitle(QCoreApplication.translate("CVPractice", "Практика CV"))

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()

    def closeEvent(self, event):
        self.closed.emit()
        super().closeEvent(event)


class PracticeCard(QFrame):
    action = Signal(str)
    language_changed = Signal()
    lesson_selected = Signal(str)

    def __init__(self, parent):
        super().__init__(parent)
        self.setObjectName("cvPracticeCard")
        self.exercise = EXERCISE
        self.setFrameShape(QFrame.Shape.StyledPanel)
        root = QVBoxLayout(self)
        root.setContentsMargins(8, 8, 8, 8)
        root.setAlignment(Qt.AlignmentFlag.AlignTop)
        self.lesson_label = self._label(root)
        self.lesson_box = QComboBox(self)
        self.lesson_box.setObjectName("cvPracticeLesson")
        root.addWidget(self.lesson_box)
        self.lesson_label.setBuddy(self.lesson_box)
        self.lesson_box.activated.connect(lambda _: self.lesson_selected.emit(self.lesson_box.currentData()))
        self.title = self._label(root)
        font = self.title.font()
        font.setBold(True)
        self.title.setFont(font)
        self.body = self._label(root)
        self.status = self._label(root)
        self.history = self._label(root)
        self.explanation = self._label(root)
        self.explanation.hide()
        self.comparison = QFrame(self)
        comparison = QHBoxLayout(self.comparison)
        comparison.setContentsMargins(0, 0, 0, 0)
        self.before_caption, self.before = self._image_column(comparison)
        self.after_caption, self.after = self._image_column(comparison)
        root.addWidget(self.comparison)
        self.comparison.hide()
        self.boundary = QCheckBox(self)
        self.noise = QCheckBox(self)
        self.boundary.setObjectName("cvPracticeBoundaryCheck")
        self.noise.setObjectName("cvPracticeNoiseCheck")
        root.addWidget(self.boundary)
        root.addWidget(self.noise)
        self.gesture = RectangleGesture(self)
        self.gesture_caption = self._label(root)
        self.gesture_caption.hide()
        root.addWidget(self.gesture)
        self.reduced_motion = QCheckBox(self)
        self.reduced_motion.setChecked(True)
        self.reduced_motion.toggled.connect(self._motion_changed)
        root.addWidget(self.reduced_motion)
        controls = FlowLayout()
        root.addLayout(controls)
        self.buttons = {}
        for key in ("example", "demo", "where", "gesture", "pause", "why", "rebind", "review",
                    "practice", "finish", "resume", "forget", "close"):
            button = QPushButton(self)
            button.setObjectName("cvPractice_" + key)
            button.clicked.connect(lambda _checked=False, action=key: self.action.emit(action))
            controls.addWidget(button)
            self.buttons[key] = button
        self.boundary.toggled.connect(self._review_enabled)
        self.noise.toggled.connect(self._review_enabled)
        escape = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        escape.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        escape.activated.connect(lambda: self.action.emit("close"))
        self.step = "source"
        self.retranslate_ui()

    def _image_column(self, layout):
        column = QWidget(self.comparison)
        content = QVBoxLayout(column)
        content.setContentsMargins(0, 0, 0, 0)
        caption = QLabel(column)
        picture = PracticePicture(column)
        picture.setMaximumHeight(self.fontMetrics().height() * 8)
        content.addWidget(caption)
        content.addWidget(picture)
        layout.addWidget(column)
        return caption, picture

    def _motion_changed(self, reduced):
        if reduced and not self.gesture.isHidden():
            self.gesture.play(reduced_motion=True)

    def _label(self, layout):
        label = QLabel(self)
        label.setTextFormat(Qt.TextFormat.PlainText)
        label.setWordWrap(True)
        label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        layout.addWidget(label)
        return label

    def _review_enabled(self):
        enabled = self.boundary.isChecked() and self.noise.isChecked()
        self.buttons["review"].setEnabled(enabled)
        self.buttons["finish"].setEnabled(enabled)

    def clear_review(self):
        self.boundary.setChecked(False)
        self.noise.setChecked(False)

    def render(self, step, *, has_comparison=False):
        self.step = step
        title, body, _ = step_content(self.exercise)[step]
        self.title.setText(title)
        self.body.setText(body)
        review = step in {"review", "independent"}
        self.boundary.setVisible(review)
        self.noise.setVisible(review)
        self.comparison.setVisible(has_comparison and step in {"compare", "review", "complete"})
        visibility = {
            "example": step in {"source", "roi", "complete", "independent"},
            "demo": step not in {"independent", "changed", "unavailable"},
            "where": step in {"source", "roi", "method", "calculate", "compare", "review"},
            "gesture": step == "roi", "pause": step == "roi" and not self.gesture.isHidden(),
            "why": step not in {"changed", "independent", "complete", "attempt_done", "unavailable"},
            "rebind": step == "changed", "review": step == "review",
            "practice": step == "complete", "finish": step == "independent",
            "resume": step == "independent", "close": True,
            "forget": step != "independent",
        }
        for key, button in self.buttons.items():
            button.setVisible(visibility[key])
        self.reduced_motion.setVisible(step == "roi")
        self.lesson_box.setEnabled(step != "independent")
        if step != "roi":
            self.gesture.hide()
        self.gesture_caption.setVisible(step == "roi" and not self.gesture.isHidden())
        if step == "independent":
            self.explanation.hide()
        self._review_enabled()

    def set_images(self, before, after):
        for label, image in ((self.before, before), (self.after, after)):
            label.setMaximumHeight(self.fontMetrics().height() * 8)
            label.set_image(image)

    def retranslate_ui(self):
        with QSignalBlocker(self.lesson_box):
            self.lesson_box.clear()
            for exercise in EXERCISES:
                self.lesson_box.addItem(lesson_title(exercise), exercise.guide_id)
            self.lesson_box.setCurrentIndex(self.lesson_box.findData(self.exercise.guide_id))
        self.lesson_label.setText(QCoreApplication.translate("CVPractice", "Упражнение"))
        self.lesson_box.setAccessibleName(self.lesson_label.text())
        labels = {
            "example": QCoreApplication.translate("CVEdgesPractice", "Открыть учебное изображение"),
            "demo": QCoreApplication.translate("CVPractice", "Показать на примере"),
            "where": QCoreApplication.translate("CVEdgesPractice", "Где это?"),
            "gesture": QCoreApplication.translate("CVEdgesPractice", "Показать жест / повторить"),
            "pause": QCoreApplication.translate("CVEdgesPractice", "Пауза / продолжить"),
            "why": QCoreApplication.translate("CVEdgesPractice", "Почему?"),
            "rebind": QCoreApplication.translate("CVEdgesPractice", "Продолжить с текущим источником"),
            "review": QCoreApplication.translate("CVEdgesPractice", "Проверил результат"),
            "practice": QCoreApplication.translate("CVEdgesPractice", "Без подсказок"),
            "finish": QCoreApplication.translate("CVEdgesPractice", "Завершить попытку"),
            "resume": QCoreApplication.translate("CVEdgesPractice", "Вернуться к помощи"),
            "forget": QCoreApplication.translate("CVEdgesPractice", "Сбросить историю упражнения"),
            "close": QCoreApplication.translate("CVEdgesPractice", "Закончить упражнение"),
        }
        for key, text in labels.items():
            self.buttons[key].setText(text)
        boundary, noise = rubric_labels(self.exercise)
        self.boundary.setText(boundary)
        self.noise.setText(noise)
        self.reduced_motion.setText(QCoreApplication.translate("CVEdgesPractice", "Без анимации"))
        self.gesture.setAccessibleName(QCoreApplication.translate("CVEdgesPractice", "Схема жеста: нажать, протянуть рамку, отпустить"))
        self.gesture_caption.setText(self.gesture.accessibleName())
        self.before.setAccessibleName(QCoreApplication.translate("CVEdgesPractice", "Первый результат"))
        self.after.setAccessibleName(QCoreApplication.translate("CVEdgesPractice", "Текущий результат"))
        self.before_caption.setText(self.before.accessibleName())
        self.after_caption.setText(self.after.accessibleName())
        self.buttons["example"].setToolTip(QCoreApplication.translate("CVEdgesPractice", "Открывает встроенный кадр в текущем проекте через обычный импорт Capture. Параметры CV сохраняются как обычно."))
        self.render(self.step, has_comparison=not self.comparison.isHidden())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
            self.language_changed.emit()
