"""Choose an image relation or a dataset's future active-model relation."""

from collections.abc import Iterable
from copy import deepcopy
from enum import StrEnum

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QLabel,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from settings_core import SettingsAccessBoundary

from screen_selector.selector.application.dataset_area_policy import (
    DATASET_RELATION_PREFER_MODEL_KEY,
    DATASET_RELATION_WARNING_SUPPRESSED_KEY,
    DEFAULT_DATASET_RELATION_PREFER_MODEL,
    DEFAULT_DATASET_RELATION_WARNING_SUPPRESSED,
    is_dataset_area,
)
from screen_selector.selector.domain.dataset_relations import (
    DATASET_MODEL_RELATION_KEY,
    DATASET_MODEL_RELATION_FORMAT,
    dataset_binding,
    dataset_model_properties,
)
from screen_selector.selector.domain.models import EdgeType

_SETTINGS = SettingsAccessBoundary(store="user_settings", owner="screen_selector")
_SETTINGS_CONTEXT = "dataset_area_relation_warning"


class DatasetRelationChoice(StrEnum):
    IMAGE = "image"
    DATASET = "dataset"


def relation_for_dataset_choice(
    choice, source, target, edge_type, elements, properties=None, *, dataset_bindings=None
):
    result = deepcopy(dict(properties or {}))
    if any(endpoint.kind == "dataset_model" for endpoint in (source, target)):
        previous = result.pop(DATASET_MODEL_RELATION_KEY, {})
        bindings, anchors = {}, {}
        for role, endpoint in (("source", source), ("target", target)):
            binding = None
            if endpoint.kind == "dataset_model":
                binding = previous.get("endpoints", {}).get(role)
                if not binding or binding.get("dataset_id") != endpoint.id:
                    binding = (dataset_bindings or {}).get(endpoint.id)
                if not binding:
                    raise ValueError("Dataset endpoint has no project binding.")
                old_anchor = previous.get("canvas_anchors", {}).get(role)
                if old_anchor and previous.get("endpoints", {}).get(role) == binding:
                    anchors[role] = old_anchor
            elif choice == DatasetRelationChoice.DATASET and endpoint.kind == "element":
                binding = dataset_binding(elements.get(endpoint.id))
            if binding:
                bindings[role] = binding
        result[DATASET_MODEL_RELATION_KEY] = {
            "format": DATASET_MODEL_RELATION_FORMAT,
            "model_selection": "active_for_dataset", "endpoints": bindings,
        }
        if anchors:
            result[DATASET_MODEL_RELATION_KEY]["canvas_anchors"] = anchors
        return EdgeType.DATASET_MODEL, result
    result.pop(DATASET_MODEL_RELATION_KEY, None)
    has_dataset = any(
        endpoint.kind.value == "element" and is_dataset_area(elements.get(endpoint.id))
        for endpoint in (source, target)
    )
    if choice == DatasetRelationChoice.DATASET and has_dataset:
        result.update(dataset_model_properties(source, target, elements))
        return EdgeType.DATASET_MODEL, result
    return (
        EdgeType.ASSOCIATION if edge_type == EdgeType.DATASET_MODEL else edge_type
    ), result


class DatasetAreaRelationWarning(QDialog):
    def __init__(
        self,
        area_names: tuple[str, ...],
        *,
        model_available: bool,
        parent: QWidget | None = None,
    ):
        super().__init__(parent)
        self.setObjectName("dataset_area_relation_warning")
        self.choice = None
        self._area_names = area_names
        self._model_available = model_available
        layout = QVBoxLayout(self)
        self.prompt = QLabel(self)
        self.prompt.setWordWrap(True)
        self.prompt.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.prompt)
        self.image_caption = QLabel(self)
        self.dataset_caption = QLabel(self)
        self.image_caption.setWordWrap(True)
        self.dataset_caption.setWordWrap(True)
        layout.addWidget(self.image_caption)
        layout.addWidget(self.dataset_caption)
        self.help_button = QToolButton(self)
        self.help_button.setObjectName("dataset_area_relation_help")
        self.help_button.setCheckable(True)
        self.help_button.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.help_button.setArrowType(Qt.ArrowType.RightArrow)
        layout.addWidget(self.help_button, 0, Qt.AlignmentFlag.AlignLeft)
        self.help_text = QLabel(self)
        self.help_text.setObjectName("dataset_area_relation_help_text")
        self.help_text.setWordWrap(True)
        self.help_text.setVisible(False)
        layout.addWidget(self.help_text)
        self.help_button.toggled.connect(self._toggle_help)
        self.dont_show_again = QCheckBox(self)
        self.dont_show_again.setObjectName("dataset_area_relation_dont_show_again")
        self.always_dataset = QCheckBox(self)
        self.always_dataset.setObjectName("dataset_area_relation_always_dataset")
        self.always_dataset.setEnabled(model_available)
        layout.addWidget(self.dont_show_again)
        layout.addWidget(self.always_dataset)
        self.buttons = QDialogButtonBox(self)
        self.image_button = self.buttons.addButton(
            "", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.image_button.setObjectName("dataset_area_relation_image")
        self.dataset_button = self.buttons.addButton(
            "", QDialogButtonBox.ButtonRole.ActionRole
        )
        self.dataset_button.setObjectName("dataset_area_relation_dataset")
        self.dataset_button.setEnabled(model_available)
        self.cancel_button = self.buttons.addButton(
            QDialogButtonBox.StandardButton.Cancel
        )
        self.cancel_button.setObjectName("dataset_area_relation_cancel")
        self.cancel_button.setDefault(True)
        self.image_button.setAutoDefault(False)
        self.dataset_button.setAutoDefault(False)
        self.image_button.clicked.connect(
            lambda: self._choose(DatasetRelationChoice.IMAGE)
        )
        self.dataset_button.clicked.connect(
            lambda: self._choose(DatasetRelationChoice.DATASET)
        )
        self.buttons.rejected.connect(self.reject)
        self.always_dataset.toggled.connect(
            lambda checked: self.image_button.setEnabled(not checked)
        )
        layout.addWidget(self.buttons)
        self.retranslate_ui()

    def _choose(self, choice: DatasetRelationChoice) -> None:
        self.choice = choice
        self.accept()

    def _toggle_help(self, expanded: bool) -> None:
        self.help_text.setVisible(expanded)
        self.help_button.setArrowType(
            Qt.ArrowType.DownArrow if expanded else Qt.ArrowType.RightArrow
        )
        self.adjustSize()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Связь с областью для датасета"))
        self.prompt.setText(
            self.tr("Вы назначаете связь с областью для датасета: {areas}.").format(
                areas=", ".join(self._area_names)
            )
        )
        self.image_caption.setText(self.tr("Изображение — только выделенный пример."))
        self.dataset_caption.setText(
            self.tr("Датасет — источник будущей основной модели.")
        )
        self.help_button.setText(self.tr("Как работает связь"))
        self.help_button.setAccessibleName(self.tr("Справка о связи с датасетом"))
        self.help_text.setText(
            self.tr(
                "Связь с изображением применяется к этой области. Связь с датасетом "
                "не включает изображение в иерархию: агент использует основную модель, "
                "обученную именно на этом датасете. До её появления связь ожидает обучения. "
                "Смена основной модели обновляет выбор. Передача весов в программу "
                "требует включения модели в профиле применения."
            )
        )
        self.dont_show_again.setText(self.tr("Больше не показывать это предупреждение"))
        self.dont_show_again.setToolTip(
            self.tr("Для следующих связей использовать выбранный вариант.")
        )
        self.always_dataset.setText(self.tr("Всегда связывать с датасетом"))
        self.image_button.setText(self.tr("Изображение"))
        self.dataset_button.setText(self.tr("Датасет → модель"))
        self.cancel_button.setText(self.tr("Отмена"))
        unavailable = self.tr("Сначала добавьте выделенную область в датасет.")
        if not self._model_available:
            self.dataset_caption.setText(
                self.dataset_caption.text() + "\n" + unavailable
            )
        self.dataset_button.setToolTip("" if self._model_available else unavailable)
        self.always_dataset.setToolTip("" if self._model_available else unavailable)

    def changeEvent(self, event: QEvent) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(
            self, "cancel_button"
        ):
            self.retranslate_ui()


def choose_dataset_area_relation(
    *,
    parent: QWidget | None,
    elements: Iterable[object],
    settings_manager: object,
    force_prompt: bool = False,
):
    areas = {element.id: element for element in elements if is_dataset_area(element)}
    if not areas:
        return DatasetRelationChoice.IMAGE
    model_available = all(
        dataset_binding(element) is not None for element in areas.values()
    )
    prefer_model = _SETTINGS.load_value(
        settings_manager,
        key=DATASET_RELATION_PREFER_MODEL_KEY,
        default=DEFAULT_DATASET_RELATION_PREFER_MODEL,
        expected_type=bool,
        context=_SETTINGS_CONTEXT,
    )
    suppressed = _SETTINGS.load_value(
        settings_manager,
        key=DATASET_RELATION_WARNING_SUPPRESSED_KEY,
        default=DEFAULT_DATASET_RELATION_WARNING_SUPPRESSED,
        expected_type=bool,
        context=_SETTINGS_CONTEXT,
    )
    if not force_prompt and (suppressed or prefer_model):
        if prefer_model and model_available:
            return DatasetRelationChoice.DATASET
        if not prefer_model:
            return DatasetRelationChoice.IMAGE
    dialog = DatasetAreaRelationWarning(
        tuple(str(element.name or element.id) for element in areas.values()),
        model_available=model_available,
        parent=parent,
    )
    try:
        if dialog.exec() != QDialog.DialogCode.Accepted:
            return None
        remember = (
            dialog.dont_show_again.isChecked() or dialog.always_dataset.isChecked()
        )
        # Store the target first: a partial settings write must not silently
        # suppress the dialog while retaining a different remembered target.
        saved_target = _SETTINGS.save_value(
            settings_manager,
            key=DATASET_RELATION_PREFER_MODEL_KEY,
            value=remember and dialog.choice == DatasetRelationChoice.DATASET,
            context=_SETTINGS_CONTEXT,
        )
        if saved_target:
            _SETTINGS.save_value(
                settings_manager,
                key=DATASET_RELATION_WARNING_SUPPRESSED_KEY,
                value=remember,
                context=_SETTINGS_CONTEXT,
            )
        return dialog.choice
    finally:
        dialog.deleteLater()
