"""Goal-first creation wizard for an image-learning dataset draft."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum

from PySide6.QtCore import QCoreApplication, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QButtonGroup,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QListWidget,
    QPushButton,
    QRadioButton,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWizard,
    QWizardPage,
    QWidget,
)
from ui_common.voice_input import VoiceInputRow

from learning_data import (
    CLASSIFICATION_TASK_REF,
    DETECTION_TASK_REF,
    INSTANCE_SEGMENTATION_TASK_REF,
    MAX_DATASET_DESCRIPTION_LENGTH,
    normalize_dataset_description,
)

class DatasetSourceChoice(StrEnum):
    CANVAS_AREA = "canvas_area"
    FILES = "files"
    FOLDER = "folder"
    CAPTURE_TIMELINE = "capture_timeline"
    ANNOTATIONS = "annotations"


@dataclass(frozen=True, slots=True)
class LearningDatasetWizardResult:
    name: str
    task_ref: str
    source: DatasetSourceChoice
    class_names: tuple[str, ...]
    description: str = ""

    def __post_init__(self) -> None:
        name = str(self.name).strip()
        if not name or len(name) > 160:
            raise ValueError("Dataset name must contain 1..160 characters")
        object.__setattr__(self, "name", name)
        object.__setattr__(
            self,
            "description",
            normalize_dataset_description(self.description),
        )
        if self.task_ref not in {
            CLASSIFICATION_TASK_REF,
            DETECTION_TASK_REF,
            INSTANCE_SEGMENTATION_TASK_REF,
        }:
            raise ValueError("Unsupported image-learning task")
        object.__setattr__(self, "source", DatasetSourceChoice(self.source))
        names = tuple(str(value).strip() for value in self.class_names)
        if (
            any(not value or len(value) > 160 for value in names)
            or len({value.casefold() for value in names}) != len(names)
        ):
            raise ValueError("Initial class names are invalid or not unique")
        object.__setattr__(self, "class_names", names)
        if (
            self.source is DatasetSourceChoice.ANNOTATIONS
            and self.task_ref == CLASSIFICATION_TASK_REF
        ):
            raise ValueError("Classification has no supported annotation import")



def _description(text: str, parent: QWidget) -> QLabel:
    label = QLabel(text, parent)
    label.setWordWrap(True)
    label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
    return label


class _GoalPage(QWizardPage):
    description_voice_requested = Signal(object)

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle(QCoreApplication.translate('LearningDatasetWizard', "Что должна делать модель?"))
        self.setSubTitle(
            QCoreApplication.translate('LearningDatasetWizard',
                "Выберите результат понятными словами. Техническое название показано только как справка."
            )
        )

        layout = QVBoxLayout(self)
        name_label = QLabel(QCoreApplication.translate('LearningDatasetWizard', "Название датасета"), self)
        self.name_edit = QLineEdit(self)
        self.name_edit.setObjectName("learningDatasetWizardName")
        self.name_edit.setAccessibleName(QCoreApplication.translate('LearningDatasetWizard', "Название нового датасета"))
        self.name_edit.setPlaceholderText(QCoreApplication.translate('LearningDatasetWizard', "Например: Детали на конвейере"))
        self.name_edit.setMaxLength(160)
        name_label.setBuddy(self.name_edit)
        layout.addWidget(name_label)
        layout.addWidget(self.name_edit)

        description_label = QLabel(QCoreApplication.translate('LearningDatasetWizard', "Описание датасета"), self)
        self.description_edit = QTextEdit(self)
        self.description_edit.setObjectName("learningDatasetWizardDescription")
        self.description_edit.setAccessibleName(QCoreApplication.translate('LearningDatasetWizard', "Описание нового датасета"))
        self.description_edit.setPlaceholderText(
            QCoreApplication.translate('LearningDatasetWizard',
                "Что содержат изображения, откуда они получены и для какой задачи собираются"
            )
        )
        self.description_edit.setMinimumHeight(84)
        self.description_edit.setSizePolicy(
            QSizePolicy.Policy.Expanding,
            QSizePolicy.Policy.Expanding,
        )
        description_label.setBuddy(self.description_edit)
        layout.addWidget(description_label)
        self.description_voice_row = VoiceInputRow(
            self.description_edit,
            tooltip=QCoreApplication.translate('LearningDatasetWizard', "Ввести описание датасета голосом"),
            accessible_name=QCoreApplication.translate('LearningDatasetWizard', "Голосовой ввод описания датасета"),
            parent=self,
        )
        self.description_voice_button = self.description_voice_row.voice_button
        self.description_voice_button.setObjectName(
            "learningDatasetWizardDescriptionVoice"
        )
        self.description_voice_row.requested.connect(
            self.description_voice_requested.emit
        )
        layout.addWidget(self.description_voice_row, 1)
        self.description_counter = QLabel(
            f"0 / {MAX_DATASET_DESCRIPTION_LENGTH}", self
        )
        self.description_counter.setObjectName(
            "learningDatasetWizardDescriptionCounter"
        )
        self.description_counter.setAlignment(Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.description_counter)

        self.task_group = QButtonGroup(self)
        self.task_group.setExclusive(True)
        choices = (
            (
                CLASSIFICATION_TASK_REF,
                QCoreApplication.translate('LearningDatasetWizard', "Разделять изображения по категориям"),
                QCoreApplication.translate('LearningDatasetWizard', "Один класс для каждого изображения · классификация"),
            ),
            (
                DETECTION_TASK_REF,
                QCoreApplication.translate('LearningDatasetWizard', "Находить и считать объекты"),
                QCoreApplication.translate('LearningDatasetWizard', "Прямоугольники вокруг объектов · детекция"),
            ),
            (
                INSTANCE_SEGMENTATION_TASK_REF,
                QCoreApplication.translate('LearningDatasetWizard', "Выделять точную форму объектов"),
                QCoreApplication.translate('LearningDatasetWizard', "Полигоны и маски на изображении · сегментация экземпляров"),
            ),
        )
        self.task_buttons: dict[str, QRadioButton] = {}
        for index, (task_ref, title, detail) in enumerate(choices):
            card = QGroupBox(self)
            card_layout = QVBoxLayout(card)
            button = QRadioButton(title, card)
            button.setAccessibleDescription(detail)
            card_layout.addWidget(button)
            card_layout.addWidget(_description(detail, card))
            self.task_group.addButton(button, index)
            self.task_buttons[task_ref] = button
            layout.addWidget(card)
        self.task_buttons[CLASSIFICATION_TASK_REF].setChecked(True)
        layout.addStretch(1)

        self.name_edit.textChanged.connect(lambda _value: self.completeChanged.emit())
        self.description_edit.textChanged.connect(self._sync_description_state)
        self.task_group.buttonToggled.connect(
            lambda _button, _checked: self.completeChanged.emit()
        )

    def _sync_description_state(self) -> None:
        length = len(self.description_edit.toPlainText().strip())
        self.description_counter.setText(
            f"{length} / {MAX_DATASET_DESCRIPTION_LENGTH}"
        )
        self.completeChanged.emit()

    @property
    def task_ref(self) -> str:
        for task_ref, button in self.task_buttons.items():
            if button.isChecked():
                return task_ref
        return ""

    def isComplete(self) -> bool:  # noqa: N802 - Qt API
        return bool(
            self.name_edit.text().strip()
            and self.task_ref
            and len(self.description_edit.toPlainText().strip())
            <= MAX_DATASET_DESCRIPTION_LENGTH
        )


class _SourcePage(QWizardPage):
    def __init__(
        self,
        *,
        capture_available: bool,
        capture_frame_count: int,
        canvas_area_available: bool,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setTitle(QCoreApplication.translate('LearningDatasetWizard', "Откуда взять изображения?"))
        self.setSubTitle(
            QCoreApplication.translate('LearningDatasetWizard',
                "После создания Screph откроет выбранный GUI-импорт и сначала покажет проверку файлов."
            )
        )
        self._capture_available = bool(capture_available)
        self._canvas_area_available = bool(canvas_area_available)
        self._capture_frame_count = max(0, int(capture_frame_count))
        self._task_ref = CLASSIFICATION_TASK_REF

        layout = QVBoxLayout(self)
        self.source_group = QButtonGroup(self)
        self.source_group.setExclusive(True)
        self.source_buttons: dict[DatasetSourceChoice, QRadioButton] = {}
        choices = (
            (
                DatasetSourceChoice.CANVAS_AREA,
                QCoreApplication.translate('LearningDatasetWizard', "Текущий кадр с разметкой или результат ROI"),
                QCoreApplication.translate('LearningDatasetWizard',
                    "Прямой путь сохранит полный кадр и уже нарисованную область как разметку; сохранённый результат Анализа ROI станет отдельным производным изображением."
                ),
            ),
            (
                DatasetSourceChoice.FILES,
                QCoreApplication.translate('LearningDatasetWizard', "Выбрать отдельные изображения"),
                QCoreApplication.translate('LearningDatasetWizard', "Подходит для файлов из нескольких папок."),
            ),
            (
                DatasetSourceChoice.FOLDER,
                QCoreApplication.translate('LearningDatasetWizard', "Импортировать папку"),
                QCoreApplication.translate('LearningDatasetWizard', "Screph проверит изображения, дубликаты и предлагаемые классы."),
            ),
            (
                DatasetSourceChoice.CAPTURE_TIMELINE,
                QCoreApplication.translate('LearningDatasetWizard', "Взять кадры из Capture / Timeline"),
                QCoreApplication.translate('LearningDatasetWizard', "Использует уже открытые кадры и сохраняет их происхождение."),
            ),
            (
                DatasetSourceChoice.ANNOTATIONS,
                QCoreApplication.translate('LearningDatasetWizard', "Импортировать изображения с разметкой"),
                QCoreApplication.translate('LearningDatasetWizard', "COCO или Screph-manifest YOLO для поддерживаемых задач."),
            ),
        )
        for index, (choice, title, detail) in enumerate(choices):
            card = QGroupBox(self)
            card_layout = QVBoxLayout(card)
            button = QRadioButton(title, card)
            button.setAccessibleDescription(detail)
            card_layout.addWidget(button)
            card_layout.addWidget(_description(detail, card))
            self.source_group.addButton(button, index)
            self.source_buttons[choice] = button
            layout.addWidget(card)
        self.source_buttons[DatasetSourceChoice.FILES].setChecked(True)
        canvas_button = self.source_buttons[DatasetSourceChoice.CANVAS_AREA]
        canvas_button.setEnabled(self._canvas_area_available)
        self.capture_status = _description("", self)
        layout.addWidget(self.capture_status)
        layout.addStretch(1)
        self.source_group.buttonToggled.connect(
            lambda _button, _checked: self.completeChanged.emit()
        )
        self.update_for_task(CLASSIFICATION_TASK_REF)

    @property
    def source(self) -> DatasetSourceChoice | None:
        for choice, button in self.source_buttons.items():
            if button.isChecked() and button.isEnabled():
                return choice
        return None

    def update_for_task(self, task_ref: str) -> None:
        self._task_ref = task_ref
        annotation_button = self.source_buttons[DatasetSourceChoice.ANNOTATIONS]
        annotation_button.setEnabled(task_ref != CLASSIFICATION_TASK_REF)
        capture_button = self.source_buttons[DatasetSourceChoice.CAPTURE_TIMELINE]
        capture_button.setEnabled(self._capture_available)
        if self._capture_available:
            self.capture_status.setText(
                QCoreApplication.translate('LearningDatasetWizard', "В Capture / Timeline доступно кадров: {count}.").format(
                    count=self._capture_frame_count
                )
            )
        else:
            self.capture_status.setText(
                QCoreApplication.translate('LearningDatasetWizard',
                    "Capture / Timeline сейчас пуст или недоступен; его можно открыть и добавить кадры позже."
                )
            )
        selected = self.source
        if selected is None:
            self.source_buttons[DatasetSourceChoice.FILES].setChecked(True)
        self.completeChanged.emit()

    def isComplete(self) -> bool:  # noqa: N802 - Qt API
        return self.source is not None


class _ClassesPage(QWizardPage):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setTitle(QCoreApplication.translate('LearningDatasetWizard', "Какие классы уже известны?"))
        self.setSubTitle(
            QCoreApplication.translate('LearningDatasetWizard',
                "Добавьте только известные сейчас названия или продолжите без них. Цвета назначатся автоматически."
            )
        )
        self._task_ref = CLASSIFICATION_TASK_REF
        self._source = DatasetSourceChoice.FILES

        layout = QVBoxLayout(self)
        entry_row = QHBoxLayout()
        self.class_name_edit = QLineEdit(self)
        self.class_name_edit.setObjectName("learningDatasetWizardClassName")
        self.class_name_edit.setAccessibleName(QCoreApplication.translate('LearningDatasetWizard', "Название нового класса"))
        self.class_name_edit.setPlaceholderText(QCoreApplication.translate('LearningDatasetWizard', "Например: Царапина"))
        self.class_name_edit.setMaxLength(160)
        self.add_button = QPushButton(QCoreApplication.translate('LearningDatasetWizard', "Добавить"), self)
        self.add_button.setObjectName("learningDatasetWizardAddClass")
        entry_row.addWidget(self.class_name_edit, 1)
        entry_row.addWidget(self.add_button)
        layout.addLayout(entry_row)

        self.class_list = QListWidget(self)
        self.class_list.setObjectName("learningDatasetWizardClasses")
        self.class_list.setAccessibleName(QCoreApplication.translate('LearningDatasetWizard', "Начальные классы датасета"))
        self.class_list.setSelectionMode(
            QAbstractItemView.SelectionMode.SingleSelection
        )
        layout.addWidget(self.class_list, 1)
        self.remove_button = QPushButton(QCoreApplication.translate('LearningDatasetWizard', "Удалить выбранный"), self)
        self.remove_button.setEnabled(False)
        layout.addWidget(self.remove_button)
        self.requirement_label = _description("", self)
        self.requirement_label.setObjectName("learningDatasetWizardClassRequirement")
        layout.addWidget(self.requirement_label)
        self.issue_label = _description("", self)
        self.issue_label.setObjectName("learningDatasetWizardClassIssue")
        layout.addWidget(self.issue_label)

        self.add_button.clicked.connect(self._add_class)
        self.class_name_edit.returnPressed.connect(self._add_class)
        self.remove_button.clicked.connect(self._remove_selected)
        self.class_list.itemSelectionChanged.connect(
            lambda: self.remove_button.setEnabled(
                self.class_list.currentItem() is not None
            )
        )
        self.update_for_context(
            CLASSIFICATION_TASK_REF,
            DatasetSourceChoice.FILES,
        )

    @property
    def class_names(self) -> tuple[str, ...]:
        return tuple(
            self.class_list.item(index).text()
            for index in range(self.class_list.count())
        )

    @property
    def minimum_class_count(self) -> int:
        return 0

    def update_for_context(
        self,
        task_ref: str,
        source: DatasetSourceChoice,
    ) -> None:
        self._task_ref = task_ref
        self._source = source
        if self._source is DatasetSourceChoice.ANNOTATIONS:
            self.requirement_label.setText(
                QCoreApplication.translate('LearningDatasetWizard',
                    "Классы будут прочитаны из файла разметки. Здесь можно заранее добавить только нужные дополнительные классы."
                )
            )
        elif self._source is DatasetSourceChoice.CANVAS_AREA:
            self.requirement_label.setText(
                QCoreApplication.translate('LearningDatasetWizard',
                    "Можно добавить только класс текущего выделения или продолжить без него. Остальные классы добавляются позже по мере разметки изображений."
                )
            )
        else:
            self.requirement_label.setText(
                QCoreApplication.translate('LearningDatasetWizard',
                    "Начальный список необязателен. Добавляйте классы по мере появления новых типов на изображениях."
                )
            )
        self.completeChanged.emit()

    def _add_class(self) -> None:
        name = self.class_name_edit.text().strip()
        if not name:
            self.issue_label.setText(QCoreApplication.translate('LearningDatasetWizard', "Введите название класса."))
            return
        if name.casefold() in {value.casefold() for value in self.class_names}:
            self.issue_label.setText(
                QCoreApplication.translate('LearningDatasetWizard', "Такой класс уже добавлен. Названия не зависят от регистра.")
            )
            return
        self.class_list.addItem(name)
        self.class_name_edit.clear()
        self.issue_label.clear()
        self.completeChanged.emit()

    def _remove_selected(self) -> None:
        row = self.class_list.currentRow()
        if row >= 0:
            self.class_list.takeItem(row)
            self.completeChanged.emit()

    def isComplete(self) -> bool:  # noqa: N802 - Qt API
        return True


class LearningDatasetWizard(QWizard):
    """Collect a beginner-facing dataset setup without creating another editor."""

    voice_input_requested = Signal(object)

    def __init__(
        self,
        *,
        capture_available: bool,
        capture_frame_count: int = 0,
        canvas_area_available: bool = False,
        fixed_source: DatasetSourceChoice | None = None,
        program_mode: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("learningDatasetWizard")
        self.setWindowTitle(QCoreApplication.translate('LearningDatasetWizard', "Новый датасет для разметки и обучения"))
        self.setWizardStyle(QWizard.WizardStyle.ModernStyle)
        self.setOption(QWizard.WizardOption.NoBackButtonOnStartPage, True)
        self.setButtonText(QWizard.WizardButton.BackButton, QCoreApplication.translate('LearningDatasetWizard', "Назад"))
        self.setButtonText(QWizard.WizardButton.NextButton, QCoreApplication.translate('LearningDatasetWizard', "Далее"))
        self._fixed_source = (
            DatasetSourceChoice(fixed_source) if fixed_source is not None else None
        )
        finish_text = (
            QCoreApplication.translate('LearningDatasetWizard', "Создать датасет и добавить выделение")
            if self._fixed_source is DatasetSourceChoice.CANVAS_AREA
            else QCoreApplication.translate('LearningDatasetWizard', "Создать и добавить данные")
        )
        self.setButtonText(QWizard.WizardButton.FinishButton, finish_text)
        self.setButtonText(QWizard.WizardButton.CancelButton, QCoreApplication.translate('LearningDatasetWizard', "Отмена"))

        self.goal_page = _GoalPage(self)
        if program_mode is not None:
            from training_experiments.training_mode_policy import training_mode_policy, TrainingModelExposure
            policy = training_mode_policy(program_mode)
            for task_ref, button in self.goal_page.task_buttons.items():
                task = policy.task_policy(task_ref)
                button.setEnabled(task.exposure is not TrainingModelExposure.UNAVAILABLE)
                if not button.isEnabled():
                    button.setToolTip(task.reason_code)
            if not self.goal_page.task_buttons[self.goal_page.task_ref].isEnabled():
                next(button for button in self.goal_page.task_buttons.values() if button.isEnabled()).setChecked(True)
        self.goal_page.description_voice_requested.connect(
            self.voice_input_requested.emit
        )
        self.source_page: _SourcePage | None = None
        if self._fixed_source is None:
            self.source_page = _SourcePage(
                capture_available=capture_available,
                capture_frame_count=capture_frame_count,
                canvas_area_available=canvas_area_available,
                parent=self,
            )
        elif (
            self._fixed_source is DatasetSourceChoice.CANVAS_AREA
            and not canvas_area_available
        ) or (
            self._fixed_source is DatasetSourceChoice.CAPTURE_TIMELINE
            and not capture_available
        ):
            raise ValueError("Fixed dataset source is unavailable")
        self.classes_page = _ClassesPage(self)
        pages = [self.goal_page]
        if self.source_page is not None:
            pages.append(self.source_page)
        pages.append(self.classes_page)
        for page in pages:
            self.addPage(page)
            page.ensurePolished()

        # The widest source page and the wizard header/button chrome define the
        # usable floor.  Keep the content above its own minimumSizeHint instead
        # of allowing QWizard to compress card layouts and wrapped labels.
        page_minimum_width = max(page.minimumSizeHint().width() for page in pages)
        page_minimum_height = max(page.minimumSizeHint().height() for page in pages)
        self.setMinimumSize(
            max(640, page_minimum_width + 50),
            max(520, page_minimum_height + 130),
        )
        self.resize(
            max(760, self.minimumWidth()),
            max(590, self.minimumHeight()),
        )
        self.currentIdChanged.connect(self._sync_task_dependent_pages)

    def _sync_task_dependent_pages(self, _page_id: int) -> None:
        task_ref = self.goal_page.task_ref
        if self.source_page is not None:
            self.source_page.update_for_task(task_ref)
        self.classes_page.update_for_context(
            task_ref,
            self.source,
        )

    @property
    def source(self) -> DatasetSourceChoice:
        if self._fixed_source is not None:
            return self._fixed_source
        if self.source_page is None or self.source_page.source is None:
            raise RuntimeError("Dataset source page has no available selection")
        return self.source_page.source

    def values(self) -> LearningDatasetWizardResult:
        return LearningDatasetWizardResult(
            name=self.goal_page.name_edit.text(),
            task_ref=self.goal_page.task_ref,
            source=self.source,
            class_names=self.classes_page.class_names,
            description=self.goal_page.description_edit.toPlainText(),
        )

__all__ = [
    "DatasetSourceChoice",
    "LearningDatasetWizard",
    "LearningDatasetWizardResult",
]
