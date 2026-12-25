"""Contextual beginner help for the Learning workspace."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import StrEnum

from PySide6.QtCore import QCoreApplication, QT_TRANSLATE_NOOP, Qt
from PySide6.QtWidgets import (
    QDialog,
    QDialogButtonBox,
    QLabel,
    QToolButton,
    QVBoxLayout,
)


class LearningHelpTopic(StrEnum):
    DATASET = "dataset"
    DEMO = "demo"
    TRAINING = "training"
    RESULTS = "results"
    MODEL = "model"
    APPLICATION_PROFILE = "application_profile"


@dataclass(frozen=True, slots=True)
class LearningHelpContent:
    title: str
    introduction: str
    steps: tuple[str, ...]
    note: str


def _content(topic: LearningHelpTopic) -> LearningHelpContent:
    if topic is LearningHelpTopic.DATASET:
        source = LearningHelpContent(
            QT_TRANSLATE_NOOP("LearningQuickHelp", "Как подготовить датасет"),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Слева находятся изображения и их правильные ответы для обучения.",
            ),
            (
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Выберите существующий датасет или создайте новый.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "В упрощённом режиме используйте меню «Добавить данные»; в расширенном все источники показаны отдельно.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Выделите миниатюры и назначьте им класс либо разметьте объекты на Canvas.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Следуйте одному действию в блоке «Следующий шаг» справа.",
                ),
            ),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Отключённая кнопка показывает в подсказке, чего именно сейчас не хватает.",
            ),
        )
    elif topic is LearningHelpTopic.DEMO:
        source = LearningHelpContent(
            QT_TRANSLATE_NOOP("LearningQuickHelp", "Учебный Flowers mini"),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Это обычная редактируемая копия из 300 цветных фотографий пяти классов: ромашки, одуванчики, розы, подсолнухи и тюльпаны.",
            ),
            (
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Нажмите миниатюру и посмотрите уже назначенный класс.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Менять классы перед запуском не требуется; учебную копию можно редактировать только если вы хотите попробовать разметку.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Нажмите «Начать обучение». Если среда не готова, Screph сам откроет отдельное окно только для PyTorch, TorchVision и ML-компонентов. Ручная проверка находится в меню вкладки.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Вернитесь в Learning и нажмите «Запустить два учебных варианта»; повторно открывать датасет или нажимать F8 не нужно.",
                ),
            ),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Расширенный режим сохраняет команду F8 как горячую клавишу того же реального сравнения двух CPU-запусков.",
            ),
        )
    elif topic is LearningHelpTopic.TRAINING:
        source = LearningHelpContent(
            QT_TRANSLATE_NOOP("LearningQuickHelp", "Подготовка и запуск обучения"),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Сначала Screph отдельно проверяет данные, среду обучения, выбранную архитектуру и локальные веса.",
            ),
            (
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "В упрощённом режиме выполняйте действие из блока «Следующий шаг».",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Для первого опыта оставьте режим «Сбалансированно» и автоматический выбор устройства.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Кнопка «Начать обучение» сначала проверяет среду, фиксирует данные и готовит предпросмотр; фактическое обучение начнётся после подтверждения предпросмотра.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Просмотрите исходное и преобразованное изображение на Canvas, затем нажмите «Начать обучение».",
                ),
            ),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Расширенный режим показывает архитектуру, split, seed, executor, Ray и точную итоговую конфигурацию.",
            ),
        )
    elif topic is LearningHelpTopic.RESULTS:
        source = LearningHelpContent(
            QT_TRANSLATE_NOOP("LearningQuickHelp", "Результаты и проверка"),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Эта страница заполняется после подготовки или завершения хотя бы одного запуска.",
            ),
            (
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Выберите запуск в истории, чтобы увидеть его метрики и артефакты.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Сравнивайте только совместимые запуски на одной версии данных.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Откройте ошибки и создайте черновик исправлений, если модель путает примеры.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "В расширенном режиме при необходимости выполните отдельную финальную проверку на locked test.",
                ),
            ),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "В упрощённом режиме отдельная финальная проверка скрыта: после просмотра метрик кандидата можно сразу выпустить.",
            ),
        )
    elif topic is LearningHelpTopic.MODEL:
        source = LearningHelpContent(
            QT_TRANSLATE_NOOP("LearningQuickHelp", "Выпуск и применение модели"),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Кнопки этой страницы включаются по мере появления кандидата и выпущенной модели.",
            ),
            (
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "После успешного обучения выпустите кандидата и заполните назначение и ограничения модели.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Сделайте проверенную модель основной для её типа задачи.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Проверьте модель на изображениях или откройте её в окне «Запуск и проверка».",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Экспортируйте модель только после проверки метрик и профиля применения.",
                ),
            ),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "В упрощённом режиме страница сначала показывает одно пустое состояние, а действия раскрываются по мере готовности модели.",
            ),
        )
    else:
        source = LearningHelpContent(
            QT_TRANSLATE_NOOP("LearningQuickHelp", "Зачем описывать модель и её роль"),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Описание помогает кодовому агенту понять смысл результата модели и желаемое место модели в программе.",
            ),
            (
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Описание модели и её роль необязательны: технические данные, веса и классы Screph приложит автоматически.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Источник входа и использование результата нужны при включении модели, чтобы обозначить точку подключения к программе.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Если сейчас оставить описание и роль пустыми, их можно добавить позже в этом профиле.",
                ),
                QT_TRANSLATE_NOOP(
                    "LearningQuickHelp",
                    "Также желаемое поведение можно описать прямо в задаче или чате с кодовым агентом во время разработки программы.",
                ),
            ),
            QT_TRANSLATE_NOOP(
                "LearningQuickHelp",
                "Пустые описание и роль не мешают включить модель в конечную программу.",
            ),
        )
    return LearningHelpContent(
        QCoreApplication.translate("LearningQuickHelp", source.title),
        QCoreApplication.translate("LearningQuickHelp", source.introduction),
        tuple(
            QCoreApplication.translate("LearningQuickHelp", step)
            for step in source.steps
        ),
        QCoreApplication.translate("LearningQuickHelp", source.note),
    )


class LearningQuickHelpDialog(QDialog):
    def __init__(
        self,
        topic: LearningHelpTopic | None = None,
        parent=None,
        *,
        content: LearningHelpContent | None = None,
        content_id: str = "context",
    ) -> None:
        super().__init__(parent)
        if content is None:
            if topic is None:
                raise ValueError("topic or content is required")
            content = _content(topic)
        self.topic = topic
        object_suffix = topic.value if topic is not None else str(content_id)
        self.setObjectName(f"learningQuickHelpDialog_{object_suffix}")
        self.setWindowTitle(content.title)
        self.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(12)

        title = QLabel(f"<b>{content.title}</b>", self)
        title.setTextFormat(Qt.TextFormat.RichText)
        title.setObjectName("learningQuickHelpTitle")
        layout.addWidget(title)

        introduction = QLabel(content.introduction, self)
        introduction.setWordWrap(True)
        layout.addWidget(introduction)

        steps = QLabel(
            "<ol>" + "".join(f"<li>{step}</li>" for step in content.steps) + "</ol>",
            self,
        )
        steps.setTextFormat(Qt.TextFormat.RichText)
        steps.setWordWrap(True)
        steps.setObjectName("learningQuickHelpSteps")
        layout.addWidget(steps)

        note = QLabel(content.note, self)
        note.setWordWrap(True)
        note.setObjectName("learningQuickHelpNote")
        layout.addWidget(note)

        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Close, self)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)

        working_width = self.fontMetrics().horizontalAdvance(
            QCoreApplication.translate(
                "LearningMessages",
                "Подготовка датасета, запуск обучения, проверка результатов и выпуск модели",
            )
        )
        self.setMinimumWidth(working_width + layout.contentsMargins().left() * 2)


class LearningHelpButton(QToolButton):
    def __init__(
        self,
        topic: LearningHelpTopic | None,
        *,
        object_name: str,
        tooltip: str,
        content_provider: Callable[[], tuple[str, LearningHelpContent]] | None = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._topic = topic
        self._content_provider = content_provider
        self._dialog: LearningQuickHelpDialog | None = None
        self._dialog_content_id = ""
        self.setObjectName(object_name)
        self.setText("?")
        self.setAutoRaise(True)
        self.setToolTip(tooltip)
        self.setAccessibleName(tooltip)
        self.setAccessibleDescription(tooltip)
        self.clicked.connect(self.open_help)

    def open_help(self) -> None:
        dialog = self._dialog
        resolved_content: tuple[str, LearningHelpContent] | None = None
        if self._content_provider is not None:
            resolved_content = self._content_provider()
            if dialog is not None and self._dialog_content_id != resolved_content[0]:
                dialog.destroyed.disconnect(self._forget_dialog)
                dialog.close()
                dialog = None
                self._dialog = None
        if dialog is None:
            if resolved_content is None:
                dialog = LearningQuickHelpDialog(self._topic, self.window())
                self._dialog_content_id = ""
            else:
                content_id, content = resolved_content
                dialog = LearningQuickHelpDialog(
                    None,
                    self.window(),
                    content=content,
                    content_id=content_id,
                )
                self._dialog_content_id = content_id
            self._dialog = dialog
            dialog.destroyed.connect(self._forget_dialog)
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    def _forget_dialog(self) -> None:
        self._dialog = None
        self._dialog_content_id = ""


__all__ = [
    "LearningHelpButton",
    "LearningHelpContent",
    "LearningHelpTopic",
    "LearningQuickHelpDialog",
]
