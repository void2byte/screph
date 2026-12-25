"""Temporary fixed-image CV practice window using presentation-scoped ports."""
from __future__ import annotations

from uuid import uuid4

from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSize, Qt
from PySide6.QtGui import QImage
from PySide6.QtWidgets import (QApplication, QCheckBox, QComboBox, QDialog, QFrame,
                              QHBoxLayout, QLabel, QPushButton, QScrollArea,
                              QSplitter, QVBoxLayout, QWidget)

from screen_selector.cv.demo_images import load_demo_image_bgr
from screen_selector.cv.panel.context_adapters import build_presentation_panel_ports
from screen_selector.cv.panel.context_ports import CVPanelInputSnapshot
from screen_selector.cv.panel.execution_context import CVExecutionContextToken, CVPanelExecutionContext
from screen_selector.cv.widgets.flow_layout import FlowLayout
from .content import lesson_title, lesson_explanation
from ui_common.presentation_cursor import DemoCursor
from .demo_playback import DemoPlayback
from .pictures import PracticePicture


def narration_texts(exercise) -> dict:
    """Explain the actual parameter and comparison, not an internal field ID."""
    method_names = {
        "Edges": QCoreApplication.translate('CVPracticeDemo', "Canny — границы изображения"),
        "Color": QCoreApplication.translate('CVPracticeDemo', "Цветовая маска — диапазон HSV"),
        "AdaptiveThreshold": QCoreApplication.translate('CVPracticeDemo', "Адаптивный порог — локальные детали"),
    }
    captions = {
        "mode": QCoreApplication.translate('CVPracticeDemo', "Выбираем одну операцию, чтобы сравнить её параметры без других шагов схемы."),
        "method": QCoreApplication.translate('CVPracticeDemo', "Выбираем «{method}». Входом остаётся одно и то же учебное изображение.").format(method=method_names[exercise.method_id]),
        "defaults": QCoreApplication.translate('CVPracticeDemo', "Сбрасываем параметры перед сравнением, чтобы прежние настройки не повлияли на пример."),
    }
    parameters = {
        "Edges": {
            "threshold1": QCoreApplication.translate('CVPracticeDemo', "Нижний порог — {value}. Он ограничивает слабые границы, которые Canny может продолжить от сильных."),
            "threshold2": QCoreApplication.translate('CVPracticeDemo', "Верхний порог — {value}. Он определяет сильные границы. Понижение порога может вернуть и полезные детали, и текстуру фона."),
            "blur": QCoreApplication.translate('CVPracticeDemo', "Сглаживание — {value}. Оно уменьшает мелкие перепады перед поиском границ; после расчёта проверим, не потеряны ли нужные детали."),
        },
        "Color": {
            "h_min": QCoreApplication.translate('CVPracticeDemo', "Нижняя граница цветового тона — {value}. Вместе с верхней она задаёт включённый диапазон цветов."),
            "h_max": QCoreApplication.translate('CVPracticeDemo', "Верхняя граница цветового тона — {value}. Маска отбирает пиксели по цвету, а не распознаёт чашку как объект."),
            "s_min": QCoreApplication.translate('CVPracticeDemo', "Минимальная насыщенность — {value}. Повышая её, исключаем менее насыщенные пиксели; проверим, не исчезла ли нужная часть объекта."),
            "s_max": QCoreApplication.translate('CVPracticeDemo', "Максимальная насыщенность — {value}. Пиксели выше этой границы не попадут в маску."),
            "v_min": QCoreApplication.translate('CVPracticeDemo', "Минимальная яркость — {value}. Этот порог исключает более тёмные пиксели."),
            "v_max": QCoreApplication.translate('CVPracticeDemo', "Максимальная яркость — {value}. Этот порог исключает более светлые пиксели."),
        },
        "AdaptiveThreshold": {
            "block_size": QCoreApplication.translate('CVPracticeDemo', "Размер окрестности — {value}. Порог рассчитывается по соседним пикселям: важно сохранить детали букв и не захватить фон."),
            "c_value": QCoreApplication.translate('CVPracticeDemo', "Смещение C — {value}. Оно вычитается из локального порога. После расчёта проверяем разрывы букв и помехи вокруг них."),
        },
    }
    def step(item):
        action, value = item
        if action == "calculate":
            if value == "first":
                return QCoreApplication.translate('CVPracticeDemo', "Вычисляем первую маску. Она останется слева как исходный результат для следующего сравнения.")
            if value == "repeat":
                return QCoreApplication.translate('CVPracticeDemo', "Вычисляем новую маску после изменения параметров. Справа появится текущий результат; сравним полезные детали и фон с первой маской слева.")
            raise ValueError("Calculation narration requires first or repeat phase")
        if action == "parameter":
            name, number = value
            return parameters[exercise.method_id][name].format(value=number)
        return captions[action]
    return {
        "introduction": {
            "Edges": QCoreApplication.translate('CVPracticeDemo', "На фотографии сравним чувствительность Canny: сохранилась ли полезная граница и сколько текстуры фона появилось в маске. Контур не является заполненной маской объекта."),
            "Color": QCoreApplication.translate('CVPracticeDemo', "На фотографии с кофе зададим диапазон цвета и повысим минимальную насыщенность. Проверим одновременно нужный цвет и лишние области фона."),
            "AdaptiveThreshold": QCoreApplication.translate('CVPracticeDemo', "На изображении текста сравним локальное выделение деталей при разном размере окрестности и смещении C. Важны читаемые буквы, а не просто больше белых пикселей."),
        }[exercise.method_id],
        "step": step,
        "complete": {
            "Edges": QCoreApplication.translate('CVPracticeDemo', "Сравните полезные границы и мелкую текстуру в первом и текущем результатах. Затем меняйте по одному порогу. Более подробная маска не обязательно лучше для вашей задачи."),
            "Color": QCoreApplication.translate('CVPracticeDemo', "Проверьте, какие области фона исключил порог насыщенности и сохранился ли нужный цвет. Цветовая маска не отличает предмет от другого предмета такого же цвета. Попробуйте изменить один диапазон самостоятельно."),
            "AdaptiveThreshold": QCoreApplication.translate('CVPracticeDemo', "Сравните разрывы букв и помехи фона. В этом показе изменены и окрестность, и C; для проверки вклада каждого меняйте их по одному и пересчитывайте маску."),
        }[exercise.method_id],
    }


class PracticeDemonstration(QDialog):
    def __init__(self, parent, exercise, *, reduced_motion=True):
        image = load_demo_image_bgr(exercise.training_image)
        super().__init__(parent)
        self.setObjectName("cvPracticeDemonstration")
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)
        self.setWindowModality(Qt.WindowModality.NonModal)
        self.exercise = exercise
        self._disposed = False
        self._first_image = QImage()
        root = QVBoxLayout(self)
        self.description = QLabel(self)
        self.description.setWordWrap(True)
        root.addWidget(self.description)
        controls = FlowLayout()
        root.addLayout(controls)
        self.play = QPushButton(self)
        self.pause = QPushButton(self)
        self.stop = QPushButton(self)
        self.close_button = QPushButton(self)
        for name, button in (("play", self.play), ("pause", self.pause), ("stop", self.stop), ("close", self.close_button)):
            button.setObjectName("cvDemo_" + name)
            button.setAutoDefault(False)
            controls.addWidget(button)
        self.speed_label = QLabel(self)
        self.speed = QComboBox(self)
        self.speed.setObjectName("cvDemoSpeed")
        for speed in (0.5, 1.0, 2.0):
            self.speed.addItem(f"{speed:g}×", speed)
        self.speed.setCurrentIndex(1)
        self.speed_label.setBuddy(self.speed)
        controls.addWidget(self.speed_label)
        controls.addWidget(self.speed)
        self.reduced_motion = QCheckBox(self)
        self.reduced_motion.setChecked(reduced_motion)
        controls.addWidget(self.reduced_motion)
        self.status = QLabel(self)
        self.status.setObjectName("cvDemoStatus")
        self.status.setWordWrap(True)
        root.addWidget(self.status)
        splitter = QSplitter(Qt.Orientation.Horizontal, self)
        splitter.setChildrenCollapsible(False)
        root.addWidget(splitter, 1)
        pictures = QWidget(splitter)
        images = QVBoxLayout(pictures)
        self.source_caption, self.source = self._picture(images, pictures)
        rgb = image[:, :, ::-1].copy()
        self.source.set_image(QImage(rgb.data, rgb.shape[1], rgb.shape[0], rgb.strides[0], QImage.Format.Format_RGB888).copy())
        comparisons = QHBoxLayout()
        images.addLayout(comparisons, 1)
        self.before_caption, self.before = self._picture(comparisons, pictures)
        self.after_caption, self.after = self._picture(comparisons, pictures)
        self.explanation = QLabel(pictures)
        self.explanation.setWordWrap(True)
        images.addWidget(self.explanation)
        self.scroll = QScrollArea(splitter)
        self.scroll.setWidgetResizable(True)
        self.scroll.setFrameShape(QFrame.Shape.NoFrame)
        owner_id = "cv-demo:" + uuid4().hex
        token = CVExecutionContextToken(owner_id, 1, 1, 0, owner_id, 1)
        context = CVPanelExecutionContext.presentation_full_image(
            owner_id=owner_id, context_token=token, settings_snapshot={"cv": {"runtime": {"backend": "cpu"}}})
        snapshot = CVPanelInputSnapshot(image, (0., 0., float(image.shape[1]), float(image.shape[0])),
                                        "demo:" + exercise.training_image, 1, 1,
                                        presentation_id=owner_id, material_revision=1, applied_pipeline_revision=1)
        from screen_selector.selector.ui.cv_panel import CVPanel
        self.panel = CVPanel(self, execution_context=context, context_ports=build_presentation_panel_ports(
            context=context, input_provider=lambda: snapshot))
        self.panel.cv_delivery_bar.hide()
        self.scroll.setWidget(self.panel)
        self.cursor = DemoCursor(self)
        self.playback = DemoPlayback(self.panel, exercise, self.cursor, self._reveal, self)
        self.playback.reduced_motion = reduced_motion
        self.cursor.timing = self.playback._timing()
        self.playback.changed.connect(self._render)
        self.playback.result_captured.connect(self._capture)
        self.play.clicked.connect(self._play)
        self.pause.clicked.connect(self.playback.pause)
        self.stop.clicked.connect(lambda: self.playback.stop())
        self.close_button.clicked.connect(self.close)
        self.speed.currentIndexChanged.connect(self._preferences)
        self.reduced_motion.toggled.connect(self._preferences)
        QApplication.instance().installEventFilter(self)
        self.retranslate_ui()
        available = self.screen().availableGeometry().size()
        desired = QSize(self.fontMetrics().averageCharWidth() * 150, self.fontMetrics().height() * 42)
        self.resize(desired.boundedTo(available * 0.9))
        splitter.setSizes([self.width() * 2 // 5, self.width() * 3 // 5])

    def _picture(self, layout, parent):
        column = QWidget(parent)
        content = QVBoxLayout(column)
        content.setContentsMargins(0, 0, 0, 0)
        caption = QLabel(column)
        caption.setWordWrap(True)
        picture = PracticePicture(column)
        content.addWidget(caption)
        content.addWidget(picture, 1)
        layout.addWidget(column, 1)
        return caption, picture

    def _reveal(self, target):
        self.scroll.ensureWidgetVisible(target, 16, 16)

    def _preferences(self, *_args):
        self.playback.speed = self.speed.currentData()
        self.playback.reduced_motion = self.reduced_motion.isChecked()
        self.cursor.timing = self.playback._timing()
        self.cursor.reduced_motion = self.playback.reduced_motion
        self.cursor.update()

    def _play(self):
        if self.playback.state != "paused" and not self.panel.context_ports.jobs.is_running:
            self._first_image = QImage()
            self.before.set_image(QImage())
            self.after.set_image(QImage())
        self.playback.play()

    def set_narration(self, narration) -> None:
        """Inject the optional asynchronous narrator owned by the caller."""
        self.playback.set_narration(narration, narration_texts(self.exercise) if narration is not None else None)

    def _capture(self, receipt, image):
        del receipt
        if self._first_image.isNull():
            self._first_image = image.copy()
            self.before.set_image(image)
        self.after.set_image(image)

    def _render(self):
        state = self.playback.state
        self.play.setText(QCoreApplication.translate("CVPracticeDemo", "Продолжить") if state == "paused"
                          else QCoreApplication.translate("CVPracticeDemo", "Показать / повторить"))
        self.play.setEnabled(state not in {"running", "narrating", "finishing"})
        self.pause.setEnabled(state in {"running", "narrating", "finishing"})
        self.stop.setEnabled(state in {"running", "narrating", "paused", "finishing"})
        messages = {
            "idle": QCoreApplication.translate("CVPracticeDemo", "Запустите показ или измените параметры самостоятельно."),
            "paused": QCoreApplication.translate("CVPracticeDemo", "Показ на паузе. Расчёт, если он уже начался, может завершиться."),
            "stopped": QCoreApplication.translate("CVPracticeDemo", "Показ остановлен. Результаты остались в этом окне."),
            "manual": QCoreApplication.translate("CVPracticeDemo", "Управление передано вам. Повтор начнёт показ с исходных параметров."),
            "complete": narration_texts(self.exercise)["complete"],
            "error": QCoreApplication.translate("CVPracticeDemo", "Показ остановлен: актуальный результат не получен или элемент управления недоступен. Можно повторить показ."),
            "closed": "",
        }
        if state in {"narrating", "finishing"}:
            message = self.playback.presentation_text
        elif state == "running":
            item = self.playback.steps[self.playback.index]
            message = QCoreApplication.translate("CVPracticeDemo", "Шаг {step} из {total}: {action}").format(
                step=self.playback.index + 1, total=len(self.playback.steps),
                action=narration_texts(self.exercise)["step"](item))
        else:
            message = messages[state]
        self.status.setText(message)

    def retranslate_ui(self):
        self.setWindowTitle(QCoreApplication.translate("CVPracticeDemo", "Учебный пример — {lesson}").format(lesson=lesson_title(self.exercise)))
        self.description.setText(narration_texts(self.exercise)["introduction"])
        self.pause.setText(QCoreApplication.translate("CVPracticeDemo", "Пауза"))
        self.stop.setText(QCoreApplication.translate("CVPracticeDemo", "Стоп"))
        self.close_button.setText(QCoreApplication.translate("CVPracticeDemo", "Закрыть"))
        self.speed_label.setText(QCoreApplication.translate("CVPracticeDemo", "Скорость"))
        self.speed.setAccessibleName(self.speed_label.text())
        self.reduced_motion.setText(QCoreApplication.translate("CVEdgesPractice", "Без анимации"))
        self.source_caption.setText(QCoreApplication.translate("CVPracticeDemo", "Исходный кадр: {image}").format(image=self.exercise.training_image.title()))
        self.before_caption.setText(QCoreApplication.translate("CVEdgesPractice", "Первый результат"))
        self.after_caption.setText(QCoreApplication.translate("CVEdgesPractice", "Текущий результат"))
        for caption, picture in ((self.source_caption, self.source), (self.before_caption, self.before), (self.after_caption, self.after)):
            picture.setAccessibleName(caption.text())
        self.explanation.setText(lesson_explanation(self.exercise))
        self._render()

    def eventFilter(self, watched, event):
        # Match the borrowed-wrapper guard used by GUI crash diagnostics.
        if not isinstance(watched, QObject) or not isinstance(event, QEvent):
            return False
        if not self._disposed and event.type() in {
            QEvent.Type.MouseButtonPress, QEvent.Type.KeyPress, QEvent.Type.Wheel,
            QEvent.Type.TouchBegin, QEvent.Type.TabletPress,
        }:
            current = watched
            while current is not None:
                if current is self.panel:
                    self.playback.takeover()
                    break
                current = current.parent()
        return False

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "playback"):
            self.retranslate_ui()

    def done(self, result):
        if not self._disposed:
            self._disposed = True
            QApplication.instance().removeEventFilter(self)
            self.playback.close()
            self.panel.shutdown()
        super().done(result)
