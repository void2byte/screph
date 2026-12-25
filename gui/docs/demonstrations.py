"""Native actions for demonstrations associated with a documentation topic."""

from PySide6.QtCore import QCoreApplication, QEvent, Qt, Signal
from PySide6.QtWidgets import QComboBox, QGridLayout, QLabel, QPushButton, QWidget
from ui_common.compact_icons import set_compact_icon

from application_test_lab.demonstrations import DEMONSTRATIONS
from application_test_lab.distribution import missing_demo_assets


class RelatedDemonstrations(QWidget):
    run_requested = Signal(object)
    stop_requested = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("documentation_related_demonstrations")
        self._definitions = {demo.scenario_id: demo for demo in DEMONSTRATIONS}
        self._ids = ()
        self._title = ""
        self._busy = False
        self._message = ""
        self._available = False
        layout = QGridLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        self.title = QLabel(self)
        self.title.setTextFormat(Qt.TextFormat.PlainText)
        self.title.setWordWrap(True)
        layout.addWidget(self.title, 0, 0)
        self.choices = QComboBox(self)
        self.choices.setObjectName("documentation_demo_choice")
        self.choices.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.choices.setMinimumContentsLength(16)
        self.choices.currentIndexChanged.connect(self._describe_choice)
        layout.addWidget(self.choices, 0, 1)
        self.run_button = QPushButton(self)
        self.run_button.setObjectName("documentation_run_demo")
        self.run_button.clicked.connect(self._run)
        layout.addWidget(self.run_button, 0, 2)
        self.stop_button = QPushButton(self)
        self.stop_button.setObjectName("documentation_stop_demo")
        self.stop_button.clicked.connect(self.stop_requested)
        layout.addWidget(self.stop_button, 0, 3)
        layout.setColumnStretch(0, 1)
        layout.setColumnStretch(1, 2)
        self.status = QLabel(self)
        self.status.setObjectName("documentation_demo_status")
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        self.status.setWordWrap(True)
        layout.addWidget(self.status, 1, 0, 1, 4)
        self.retranslate_ui()

    def set_topic(self, scenario_ids, title):
        self._ids = tuple(scenario_ids)
        self._title = title
        self.retranslate_ui()

    def set_playback_state(self, busy, message):
        self._busy, self._message = bool(busy), str(message)
        self._sync_controls()

    def refresh(self):
        self._available = not missing_demo_assets()
        self._sync_controls()

    def _sync_controls(self):
        has_demos = bool(self._ids)
        self.title.setVisible(has_demos)
        self.choices.setVisible(has_demos)
        self.choices.setEnabled(not self._busy)
        self.run_button.setVisible(has_demos)
        self.run_button.setEnabled(has_demos and self._available and not self._busy)
        self.stop_button.setVisible(self._busy)
        self.status.setText(self.tr(
            "Учебные демонстрации не установлены или их файлы неполны. "
            "Выберите компонент «Учебные демонстрации» в установщике Screph."
        ) if has_demos and not self._available and not self._busy else self._message)
        self.status.setVisible(bool(self.status.text()))
        self.setVisible(has_demos or self._busy or bool(self._message))

    def _describe_choice(self):
        definition = self._definitions.get(self.choices.currentData())
        description = (QCoreApplication.translate("ApplicationTestLabCatalog", definition.description)
                       if definition else "")
        self.choices.setToolTip(description)
        set_compact_icon(self.run_button, self.tr("Посмотреть выбранную демонстрацию"),
                         glyph="play", tooltip=description)

    def _run(self):
        self.refresh()
        identity = self.choices.currentData()
        if self.run_button.isEnabled() and identity in self._ids:
            self.run_requested.emit((identity,))

    def retranslate_ui(self):
        selected = self.choices.currentData()
        self.choices.blockSignals(True)
        try:
            self.choices.clear()
            for identity in self._ids:
                definition = self._definitions[identity]
                self.choices.addItem(QCoreApplication.translate("ApplicationTestLabCatalog", definition.title), identity)
            index = self.choices.findData(selected)
            if index >= 0:
                self.choices.setCurrentIndex(index)
        finally:
            self.choices.blockSignals(False)
        self.title.setText(self.tr("Демонстрации к разделу «%1»").replace("%1", self._title))
        self.choices.setAccessibleName(self.title.text())
        set_compact_icon(self.stop_button, self.tr("Остановить демонстрацию"), glyph="stop")
        self._describe_choice()
        self._sync_controls()

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() in (QEvent.Type.LanguageChange, QEvent.Type.StyleChange) and hasattr(self, "status"):
            self.retranslate_ui()

    def showEvent(self, event):
        super().showEvent(event)
        self.refresh()
