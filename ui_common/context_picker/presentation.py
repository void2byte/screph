"""Small controls and non-interactive highlight for a picker session."""

from __future__ import annotations

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QComboBox, QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class PickerPanel(QFrame):
    done_requested = Signal()
    cancel_requested = Signal()
    pause_requested = Signal()
    resume_requested = Signal()
    candidate_requested = Signal(int)
    toggle_requested = Signal()

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("contextPickerPanel")
        self.setFrameShape(QFrame.Shape.StyledPanel)
        self.setAutoFillBackground(True)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(8, 5, 8, 5)
        self.hint = QLabel(self)
        self.hint.setObjectName("contextPickerHint")
        self.hint.setWordWrap(True)
        self.hint.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.hint)
        self.candidate_row = QWidget(self)
        candidate_layout = QHBoxLayout(self.candidate_row)
        candidate_layout.setContentsMargins(0, 0, 0, 0)
        self.candidates = QComboBox(self.candidate_row)
        self.candidates.setObjectName("contextPickerCandidates")
        self.candidates.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.candidates.setMinimumContentsLength(12)
        self.candidates.currentIndexChanged.connect(self.candidate_requested)
        self.toggle_button = QPushButton(self.candidate_row)
        self.toggle_button.setObjectName("contextPickerToggleCandidate")
        self.toggle_button.clicked.connect(self.toggle_requested)
        candidate_layout.addWidget(self.candidates, 1)
        candidate_layout.addWidget(self.toggle_button)
        layout.addWidget(self.candidate_row)
        self.candidate_row.hide()
        controls = QHBoxLayout()
        layout.addLayout(controls)
        self.pause_button = QPushButton(self)
        self.pause_button.setObjectName("contextPickerPause")
        self.pause_button.clicked.connect(self.pause_requested)
        controls.addWidget(self.pause_button)
        self.resume_button = QPushButton(self)
        self.resume_button.setObjectName("contextPickerResume")
        self.resume_button.clicked.connect(self.resume_requested)
        controls.addWidget(self.resume_button)
        self.done_button = QPushButton(self)
        self.done_button.setObjectName("contextPickerDone")
        self.done_button.clicked.connect(self.done_requested)
        controls.addWidget(self.done_button)
        self.cancel_button = QPushButton(self)
        self.cancel_button.setObjectName("contextPickerCancel")
        self.cancel_button.clicked.connect(self.cancel_requested)
        controls.addWidget(self.cancel_button)
        self._count = 0
        self._candidate = ""
        self._suspended = False
        self.retranslate_ui()

    def set_presentation(self, count: int, candidate: str, suspended: bool) -> None:
        self._count = count
        self._candidate = candidate
        self._suspended = suspended
        self._update_text()

    def set_candidates(self, labels: tuple[str, ...], index: int) -> None:
        self.candidates.blockSignals(True)
        if tuple(self.candidates.itemText(i) for i in range(self.candidates.count())) != labels:
            self.candidates.clear()
            self.candidates.addItems(labels)
        self.candidates.setCurrentIndex(index)
        self.candidates.blockSignals(False)
        self.candidate_row.setVisible(bool(labels) and not self._suspended)

    def _update_text(self) -> None:
        if self._suspended:
            text = self.tr("Selection paused · {count} selected").format(count=self._count)
        else:
            text = self.tr("Choose objects · {count} selected · {candidate}").format(
                count=self._count, candidate=self._candidate or self.tr("Move the pointer over an element"))
        self.hint.setText(text)
        if not self._suspended:
            self.hint.setText(text + "\n" + self.tr("Right-click: object list · Tab: next · Space: add / remove"))
        self.pause_button.setVisible(not self._suspended)
        self.resume_button.setVisible(self._suspended)
        self.candidate_row.setVisible(self.candidates.count() > 0 and not self._suspended)
        parent = self.parentWidget()
        if parent is not None:
            self.setFixedWidth(min(440, max(1, parent.width() - 16)))
            self.adjustSize()
            self.move(max(0, (parent.width() - self.width()) // 2),
                      max(0, parent.height() - self.height() - 8))
        self.raise_()

    def retranslate_ui(self) -> None:
        for button, name in (
            (self.pause_button, self.tr("Continue working")),
            (self.resume_button, self.tr("Resume selection")),
            (self.done_button, self.tr("Done")),
            (self.cancel_button, self.tr("Cancel")),
        ):
            button.setText(name)
            button.setAccessibleName(name)
        self.hint.setAccessibleName(self.tr("Context selection status"))
        self.candidates.setAccessibleName(self.tr("Objects under the pointer"))
        self.toggle_button.setText(self.tr("Add / remove"))
        self._update_text()

    def event(self, event: QEvent) -> bool:
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        return super().event(event)
