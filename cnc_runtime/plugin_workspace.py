"""Plugin-owned Qt controls mounted through the public extension host."""
from PySide6.QtCore import QEvent
from PySide6.QtWidgets import QGroupBox, QVBoxLayout, QLabel, QPushButton
from screen_selector.cv.widgets.flow_layout import FlowLayout


class CNCWorkspace(QGroupBox):
    def __init__(self, host, open_runtime):
        super().__init__(host.parent)
        self.open_runtime = open_runtime
        self.setObjectName("cncPlanarWorkspace")
        layout = QVBoxLayout(self)
        self.note = QLabel(self)
        self.note.setWordWrap(True)
        layout.addWidget(self.note)
        actions = FlowLayout()
        self.buttons = {}
        for role in ("work_area", "stock", "fixture", "exclusion"):
            button = QPushButton(self)
            button.setObjectName("cncConfigure_" + role)
            button.clicked.connect(lambda _checked=False, selected=role: self.open_runtime(selected))
            self.buttons[role] = button
            actions.addWidget(button)
        self.runtime = QPushButton(self)
        self.runtime.setObjectName("cncOpenRuntime")
        self.runtime.clicked.connect(lambda: self.open_runtime())
        actions.addWidget(self.runtime)
        layout.addLayout(actions)
        self.retranslate_ui()

    def retranslate_ui(self):
        self.setTitle(self.tr("Плоская обработка ЧПУ · CNC Runtime"))
        self.note.setText(self.tr(
            "Настройте распознавание на кадре камеры CNC Runtime. Стол, заготовки, крепления и "
            "исключённые области используют отдельные обработки. Калибровка камеры остаётся общей."
        ))
        for key, text in (("work_area", self.tr("Стол")), ("stock", self.tr("Заготовки")),
                          ("fixture", self.tr("Крепления")), ("exclusion", self.tr("Исключённые области"))):
            self.buttons[key].setText(text)
            self.buttons[key].setToolTip(self.tr("Настроить обработку: {entity}").format(entity=text))
        self.runtime.setText(self.tr("Открыть CNC Runtime"))

    def changeEvent(self, event):
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
        super().changeEvent(event)

