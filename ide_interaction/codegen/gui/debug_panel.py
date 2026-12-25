"""Compact ordinary Python debugger: controls, frames, values and ordered stops."""
from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QGridLayout, QPushButton, QLabel, QCheckBox,
    QTabWidget, QListWidget, QTreeWidget, QLineEdit, QSpinBox,
    QPlainTextEdit, QSplitter,
)

# Buttons per row of the command grid. Eight buttons in one row needed
# 694 px; the tools dock takes the largest minimum of all its pages, also of
# hidden ones, so this page alone made the centre column of the Code window
# wider than its place (493 px in a 1100 px window) and clipped the editor.
_COMMANDS_PER_ROW = 4


class CodeDebugPanel(QWidget):
    command = Signal(str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName('codegenDebugPanel')
        layout = QVBoxLayout(self)
        layout.setContentsMargins(6, 4, 6, 4)
        controls = QGridLayout()
        layout.addLayout(controls)
        self.buttons = {}
        for index, name in enumerate(
                ('start', 'continue', 'pause', 'next', 'stepIn', 'stepOut', 'stop', 'toggle')):
            button = QPushButton(self)
            button.clicked.connect(lambda checked=False, n=name: self.command.emit(n))
            self.buttons[name] = button
            controls.addWidget(button, index // _COMMANDS_PER_ROW, index % _COMMANDS_PER_ROW)
        controls.setColumnStretch(_COMMANDS_PER_ROW, 1)
        settings = QHBoxLayout()
        layout.addLayout(settings)
        self.entry = QCheckBox(self)
        self.own_code = QCheckBox(self)
        self.exceptions = QCheckBox(self)
        for check in (self.entry, self.own_code, self.exceptions):
            check.setChecked(True)
            settings.addWidget(check)
        settings.addStretch(1)
        # The arguments take a row of their own: beside the three check boxes
        # they added their minimum to a row that is already as wide as the dock.
        self.arguments = QLineEdit(self)
        layout.addWidget(self.arguments)
        self.status = QLabel(self)
        self.status.setWordWrap(True)
        self.status.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.status)
        self.tabs = QTabWidget(self)
        self.stack = QListWidget(self)
        self.variables = QTreeWidget(self)
        self.variables.setColumnCount(3)
        self.links = QListWidget(self)
        self.context = QPlainTextEdit(self)
        self.context.setReadOnly(True)
        self.context.setMaximumBlockCount(200)
        split = QSplitter(Qt.Orientation.Horizontal, self)
        split.addWidget(self.stack)
        split.addWidget(self.variables)
        related = QWidget(self)
        related_layout = QVBoxLayout(related)
        related_layout.addWidget(self.links)
        related_layout.addWidget(self.context)
        split.addWidget(related)
        self.tabs.addTab(split, '')
        self.timeline = QListWidget(self)
        self.tabs.addTab(self.timeline, '')
        self.output = QPlainTextEdit(self)
        self.output.setReadOnly(True)
        self.output.setMaximumBlockCount(3000)
        self.tabs.addTab(self.output, '')
        self.breakpoints = QListWidget(self)
        self.tabs.addTab(self.breakpoints, '')
        layout.addWidget(self.tabs, 1)
        evaluate = QHBoxLayout()
        self.expression = QLineEdit(self)
        self.evaluate = QPushButton(self)
        evaluate.addWidget(self.expression, 1)
        evaluate.addWidget(self.evaluate)
        layout.addLayout(evaluate)
        self.retranslate_ui()
        self.set_status('idle')

    def retranslate_ui(self):
        labels = dict(start=self.tr('Отладка'), **{'continue': self.tr('Продолжить')},
            pause=self.tr('Пауза'), next=self.tr('Через'), stepIn=self.tr('Внутрь'),
            stepOut=self.tr('Наружу'), stop=self.tr('Остановить'), toggle=self.tr('Точка'))
        keys = dict(start='F6', **{'continue': 'F8'}, next='F10', stepIn='F11', stepOut='Shift+F11', toggle='F9', stop='Shift+F5')
        for name, label in labels.items():
            self.buttons[name].setText(label)
            self.buttons[name].setToolTip(f'{label} ({keys[name]})' if name in keys else label)
        self.entry.setText(self.tr('Остановка на входе'))
        self.own_code.setText(self.tr('Только мой код'))
        self.exceptions.setText(self.tr('Необработанные исключения'))
        self.arguments.setPlaceholderText(self.tr('Аргументы программы — JSON-массив строк: ["--dry-run"]'))
        self.variables.setHeaderLabels([self.tr('Имя'), self.tr('Значение'), self.tr('Тип')])
        for i, label in enumerate((self.tr('Стек / переменные / Canvas и CV'), self.tr('Последовательность остановок'),
                                    self.tr('Вывод'), self.tr('Точки останова'))):
            self.tabs.setTabText(i, label)
        self.expression.setPlaceholderText(self.tr('Выражение в выбранном кадре (может выполнить код)'))
        self.evaluate.setText(self.tr('Вычислить'))
        self.breakpoints.setToolTip(self.tr('F9 в редакторе добавляет или удаляет точку. Двойной щелчок удаляет её.'))

    def set_status(self, state):
        active = state not in ('idle', 'ended')
        paused = state == 'paused'
        self.buttons['start'].setEnabled(not active)
        self.buttons['stop'].setEnabled(active and state != 'stopping')
        for name in ('continue', 'next', 'stepIn', 'stepOut'):
            self.buttons[name].setEnabled(paused)
        self.buttons['pause'].setEnabled(state == 'running')
        self.evaluate.setEnabled(paused)
        for control in (self.entry, self.own_code, self.exceptions, self.arguments):
            control.setEnabled(not active)
        labels = dict(idle=self.tr('Готов к отладке'), starting=self.tr('Подготовка отладчика…'),
            configuring=self.tr('Настройка точек останова…'), running=self.tr('Программа выполняется'),
            paused=self.tr('Пауза Python. Внешнее приложение продолжает работать.'),
            stopping=self.tr('Остановка процессов…'), ended=self.tr('Сеанс завершён'))
        self.status.setText(labels.get(state, state))
