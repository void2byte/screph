"""Decide what happens to markup that does not fit an edited frame."""

from __future__ import annotations

from typing import Callable

from PySide6.QtCore import Qt
from PySide6.QtWidgets import (
    QButtonGroup,
    QDialog,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QRadioButton,
    QSpinBox,
    QVBoxLayout,
)

from screen_selector.selector.application.image_edit_markup_transfer import (
    MarkupTransferPlan,
)
from screen_selector.selector.domain.image_edit_markup import (
    OUTSIDE_RESOLUTIONS,
    PARTIAL_RESOLUTIONS,
    MarkupTransferDecision,
    Placement,
    Resolution,
)

TRANSFER, NO_TRANSFER, CANCEL = "transfer", "no_transfer", "cancel"


class ImageEditMarkupDialog(QDialog):
    """Window-modal choice before the edited frame is added to the timeline."""

    def __init__(self, plan: MarkupTransferPlan, parent=None) -> None:
        super().__init__(parent)
        self.setObjectName("imageEditMarkupDialog")
        self.setWindowModality(Qt.WindowModality.WindowModal)
        self.plan = plan
        self.outcome = CANCEL
        layout = QVBoxLayout(self)

        self.summary = QLabel(self)
        self.summary.setObjectName("imageEditMarkupSummary")
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)

        self.partial_box, self.partial_group = self._choices(
            "imageEditMarkupPartial", PARTIAL_RESOLUTIONS, Resolution.CLIP)
        layout.addWidget(self.partial_box)
        self.outside_box, self.outside_group = self._choices(
            "imageEditMarkupOutside", OUTSIDE_RESOLUTIONS, Resolution.KEEP)
        layout.addWidget(self.outside_box)

        threshold = QHBoxLayout()
        self.threshold_label = QLabel(self)
        self.threshold = QSpinBox(self)
        self.threshold.setObjectName("imageEditMarkupMinVisible")
        self.threshold.setRange(0, 100)
        self.threshold.setValue(10)
        self.threshold.setSuffix(" %")
        self.threshold_label.setBuddy(self.threshold)
        threshold.addWidget(self.threshold_label, 1)
        threshold.addWidget(self.threshold)
        layout.addLayout(threshold)

        # Read-only text, not item widgets: the same list reaches the agent
        # dialog tools, and refreshes create no item wrappers.
        self.objects = QPlainTextEdit(self)
        self.objects.setObjectName("imageEditMarkupList")
        self.objects.setReadOnly(True)
        self.objects.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.objects.setMinimumHeight(140)
        layout.addWidget(self.objects, 1)

        self.excluded = QLabel(self)
        self.excluded.setObjectName("imageEditMarkupExcluded")
        self.excluded.setWordWrap(True)
        layout.addWidget(self.excluded)

        buttons = QHBoxLayout()
        buttons.addStretch(1)
        self.apply_button = QPushButton(self)
        self.apply_button.setObjectName("imageEditMarkupApply")
        self.apply_button.setDefault(True)
        self.skip_button = QPushButton(self)
        self.skip_button.setObjectName("imageEditMarkupSkip")
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("imageEditMarkupCancel")
        for button in (self.apply_button, self.skip_button, self.cancel_button):
            buttons.addWidget(button)
        layout.addLayout(buttons)
        self.apply_button.clicked.connect(lambda: self._finish(TRANSFER))
        self.skip_button.clicked.connect(lambda: self._finish(NO_TRANSFER))
        self.cancel_button.clicked.connect(lambda: self._finish(CANCEL))
        for group in (self.partial_group, self.outside_group):
            group.idToggled.connect(lambda _id, checked: checked and self.refresh())
        self.threshold.valueChanged.connect(self.refresh)
        self.retranslate_ui()
        self.resize(560, 520)

    def _choices(self, name: str, resolutions, default: Resolution):
        box = QGroupBox(self)
        box.setObjectName(name)
        box_layout = QVBoxLayout(box)
        group = QButtonGroup(box)
        for index, resolution in enumerate(resolutions):
            button = QRadioButton(box)
            button.setObjectName(f"{name}_{resolution.value}")
            button.setProperty("resolution", resolution.value)
            button.setChecked(resolution is default)
            group.addButton(button, index)
            box_layout.addWidget(button)
        return box, group

    @staticmethod
    def _selected(group: QButtonGroup) -> Resolution:
        return Resolution(group.checkedButton().property("resolution"))

    def decision(self) -> MarkupTransferDecision:
        return MarkupTransferDecision(
            partial=self._selected(self.partial_group),
            outside=self._selected(self.outside_group),
            min_visible_percent=int(self.threshold.value()),
        )

    def _finish(self, outcome: str) -> None:
        self.outcome = outcome
        self.accept() if outcome != CANCEL else self.reject()

    def retranslate_ui(self) -> None:
        self.setWindowTitle(self.tr("Разметка на изменённом кадре"))
        tips = {
            Resolution.CLIP: self.tr("Рамка совпадает с видимой частью объекта и отмечается как усечённая."),
            Resolution.FIT: self.tr("Рамка помещается в кадр, но больше не совпадает с прежними пикселями."),
            Resolution.KEEP: self.tr("Объект остаётся на исходном кадре таймлайна без изменений."),
            Resolution.DELETE: self.tr("Объект удаляется вместе со своими связями."),
        }
        partial = {
            Resolution.CLIP: self.tr("Обрезать по краю кадра (рекомендуется)"),
            Resolution.FIT: self.tr("Сдвинуть внутрь, при необходимости уменьшить"),
            Resolution.KEEP: self.tr("Оставить на исходном кадре"),
            Resolution.DELETE: self.tr("Удалить"),
        }
        outside = dict(partial)
        outside[Resolution.KEEP] = self.tr("Оставить на исходном кадре (рекомендуется)")
        for group, labels in ((self.partial_group, partial), (self.outside_group, outside)):
            for button in group.buttons():
                resolution = Resolution(button.property("resolution"))
                button.setText(labels[resolution])
                button.setToolTip(tips[resolution])
        self.threshold_label.setText(self.tr("Считать объект вне кадра, если на новом кадре видно меньше:"))
        self.threshold.setToolTip(self.tr("Узкие полоски у края обычно бесполезны для поиска и обучения."))
        self.objects.setAccessibleName(self.tr("Объекты разметки и действия"))
        self.apply_button.setText(self.tr("Перенести и добавить кадр"))
        self.apply_button.setToolTip(self.tr(
            "Добавить новый кадр и перенести на него разметку одной записью истории (Ctrl+Z вернёт её)."))
        self.skip_button.setText(self.tr("Добавить кадр без переноса"))
        self.skip_button.setToolTip(self.tr("Вся разметка останется на исходном кадре."))
        self.cancel_button.setText(self.tr("Вернуться к правке"))
        self.refresh()

    def refresh(self) -> None:
        decision = self.decision()
        counts = self.plan.counts(decision)
        width, height = self.plan.result_size
        self.summary.setText(self.tr(
            "Новый кадр {width}×{height}. Объекты внутри него ({inside}) переносятся "
            "с пересчётом координат. Частично за границей: {partial}. Вне нового "
            "кадра: {outside}."
        ).format(width=width, height=height, inside=counts["inside"],
                 partial=counts["partial"], outside=counts["outside"]))
        self.partial_box.setTitle(self.tr("Частично за границей: {count}").format(count=counts["partial"]))
        self.outside_box.setTitle(self.tr("Вне нового кадра: {count}").format(count=counts["outside"]))
        self.partial_box.setVisible(counts["partial"] > 0)
        self.outside_box.setVisible(counts["outside"] > 0)
        placements = {
            Placement.INSIDE: self.tr("внутри"),
            Placement.PARTIAL: self.tr("на границе"),
            Placement.OUTSIDE: self.tr("вне кадра"),
        }
        actions = {
            Resolution.CLIP: self.tr("обрезать по краю"),
            Resolution.FIT: self.tr("сдвинуть внутрь"),
            Resolution.KEEP: self.tr("остаётся на исходном"),
            Resolution.DELETE: self.tr("удалить"),
        }
        lines = []
        for item in self.plan.items:
            placement = item.placement_for(decision)
            resolution = decision.resolution_for(placement)
            action = self.tr("перенести") if resolution is None else actions[resolution]
            lines.append(self.tr("{name} — {placement}, видно {visible} %: {action}").format(
                name=item.name, placement=placements[placement],
                visible=round(item.visible * 100), action=action))
        for item in self.plan.excluded:
            lines.append(self.tr("{name} — не переносится: {reason}").format(
                name=item.name, reason=item.reason))
        self.objects.setPlainText("\n".join(lines))
        self.excluded.setVisible(bool(self.plan.excluded))
        self.excluded.setText(self.tr(
            "Остаются на исходном кадре без изменений: {count} (заблокированные, области датасета)."
        ).format(count=len(self.plan.excluded)))


def request_markup_transfer_decision(
    parent, plan: MarkupTransferPlan,
    done: Callable[[str, MarkupTransferDecision | None], None],
) -> ImageEditMarkupDialog:
    """Open the dialog without blocking the event loop; ``done`` gets the outcome."""
    dialog = ImageEditMarkupDialog(plan, parent)
    dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)

    def finished(_result: int) -> None:
        done(dialog.outcome, dialog.decision() if dialog.outcome == TRANSFER else None)

    dialog.finished.connect(finished)
    dialog.open()
    return dialog
