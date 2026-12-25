"""Editable presentation timeline, separate from original scene actions."""
from copy import deepcopy
from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import QComboBox, QDoubleSpinBox, QFormLayout, QHBoxLayout, QLabel, QListWidget, QPushButton, QVBoxLayout, QWidget
from screph_character.action_catalog import ACTION_CATALOG, ACTION_BY_NAME, TARGET_ACTIONS
from screph_character.action_picker import AnimatedActionPicker
from .demo_character_actions import action_label


class DemoMotionEditor(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("demoSceneMotionEditor")
        self._gestures, self._loading = [], False
        layout = QVBoxLayout(self)
        self.notice = QLabel(self)
        self.notice.setWordWrap(True)
        layout.addWidget(self.notice)
        self.list = QListWidget(self)
        self.list.setObjectName("demoSceneGestures")
        self.list.currentRowChanged.connect(self._select)
        layout.addWidget(self.list)
        self.target = QLabel(self)
        self.target.setWordWrap(True)
        self.target.setTextFormat(Qt.TextFormat.PlainText)
        layout.addWidget(self.target)
        self.form, self.fields = QFormLayout(), {}
        for name, maximum in (("at_seconds", 3600.), ("seconds", 30.), ("scale", 4.), ("hold_seconds", 60.)):
            spin = QDoubleSpinBox(self)
            spin.setRange(1. if name == "scale" else .1 if name == "seconds" else 0., maximum)
            spin.setDecimals(2)
            spin.setSingleStep(.25)
            spin.setObjectName("demoGesture" + name)
            spin.valueChanged.connect(self._edit)
            self.form.addRow(QLabel(self), spin)
            self.fields[name] = spin
        layout.addLayout(self.form)
        self.action_choice = AnimatedActionPicker(self)
        self.action_choice.setObjectName("demoCharacterActionChoice")
        self.form.addRow(QLabel(self), self.action_choice)
        self.action_choice.currentIndexChanged.connect(self._edit_action)
        row = QHBoxLayout()
        self.delete, self.clear = QPushButton(self), QPushButton(self)
        self.delete.setObjectName("demoGestureDelete")
        self.clear.setObjectName("demoGestureClear")
        self.delete.clicked.connect(self._delete)
        self.clear.clicked.connect(self._clear)
        row.addWidget(self.delete)
        row.addWidget(self.clear)
        row.addStretch()
        layout.addLayout(row)
        self.retranslate_ui()

    def set_gestures(self, values):
        self._gestures = deepcopy(values)
        self._refresh(0)

    def gestures(self):
        return deepcopy(self._gestures)

    def _refresh(self, row):
        self._loading = True
        try:
            self.list.clear()
            names = {"cursor": self.tr("Курсор"), "character": self.tr("Персонаж"), "zoom": self.tr("Зум элемента"),
                     "focus": self.tr("Указание элемента"), "press": self.tr("Отметка нажатия"), "character_action": self.tr("Действие персонажа")}
            for value in self._gestures:
                self.list.addItem(self.tr("{time} с · {kind} · {duration} с").format(
                    time=f'{value["at_seconds"]:.2f}', kind=(action_label(value["action"]) if value["kind"] == "character_action" else names[value["kind"]]), duration=f'{value["seconds"]:.2f}'))
            self.list.setCurrentRow(min(row, len(self._gestures) - 1))
        finally:
            self._loading = False
        self._select(self.list.currentRow())

    def _select(self, row):
        if self._loading:
            return
        value = self._gestures[row] if 0 <= row < len(self._gestures) else None
        self._loading = True
        try:
            self.action_choice.clear()
            is_action = value is not None and value["kind"] == "character_action"
            self.action_choice.setEnabled(is_action)
            if is_action:
                for action in ACTION_CATALOG:
                    if (action.name in TARGET_ACTIONS) == ("target" in value):
                        self.action_choice.addItem(action_label(action.name), action.name)
                self.action_choice.setCurrentIndex(self.action_choice.findData(value["action"]))
            for name, spin in self.fields.items():
                spin.setEnabled(value is not None and name in value)
                spin.setValue(value.get(name, spin.minimum()) if value else spin.minimum())
            self.delete.setEnabled(value is not None)
            self.clear.setEnabled(bool(self._gestures))
            if value is None:
                self.target.clear()
            elif "target" in value:
                target = value["target"]["path"][-1]
                self.target.setText(self.tr("Элемент: {name}").format(name=target["name"] or target["class"]))
            elif "points" in value:
                self.target.setText(self.tr("Точек пути: {count}; координаты относительно окна").format(count=len(value["points"])))
            else:
                self.target.setText(action_label(value["action"]))
        finally:
            self._loading = False

    def _edit_action(self, *_):
        row = self.list.currentRow()
        if self._loading or not 0 <= row < len(self._gestures):
            return
        value = self._gestures[row]
        name = self.action_choice.currentData()
        if value["kind"] == "character_action" and name and name != value["action"]:
            value["action"], value["seconds"] = name, ACTION_BY_NAME[name].seconds
            self._refresh(row)
            self.changed.emit()

    def _edit(self, *_):
        row = self.list.currentRow()
        if self._loading or not 0 <= row < len(self._gestures):
            return
        value = self._gestures[row]
        for name, spin in self.fields.items():
            if name in value:
                value[name] = spin.value()
        self.changed.emit()

    def _delete(self):
        row = self.list.currentRow()
        if 0 <= row < len(self._gestures):
            del self._gestures[row]
            self._refresh(row)
            self.changed.emit()

    def _clear(self):
        self._gestures.clear()
        self._refresh(0)
        self.changed.emit()

    def retranslate_ui(self):
        self.notice.setText(self.tr("Пробел останавливает показ. Клик по указателю включает запись вашего курсора; повторный пробел сохраняет путь. Ctrl + колесо увеличивает элемент. Правый клик открывает действия элемента или Скрепа. Здесь можно изменить время, длительность и масштаб или удалить жест."))
        for name, label in (("at_seconds", self.tr("Начало в сцене")), ("seconds", self.tr("Длительность движения")),
                            ("scale", self.tr("Масштаб")), ("hold_seconds", self.tr("Удержание зума"))):
            spin = self.fields[name]
            self.form.labelForField(spin).setText(label)
            spin.setAccessibleName(label)
            spin.setSuffix(self.tr(" ×") if name == "scale" else self.tr(" с"))
        self.delete.setText(self.tr("Удалить жест"))
        self.clear.setText(self.tr("Очистить движения сцены"))
        self.list.setAccessibleName(self.tr("Записанные движения сцены"))
        label = self.tr("Действие персонажа")
        self.form.labelForField(self.action_choice).setText(label)
        self.action_choice.setAccessibleName(label)
        self._refresh(self.list.currentRow())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
