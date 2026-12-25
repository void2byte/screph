"""Finite, validated rigid rotation settings shared by both workflows."""
from PySide6.QtCore import QCoreApplication
import math
from PySide6 import QtWidgets as W

def control(parent, profile, changed, name):
    combo=W.QComboBox(parent);combo.setObjectName(name);combo.setEditable(True)
    combo.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(22)
    for values in ([0],[0,180],[0,90,180,270],list(range(0,360,15))):
        combo.addItem(", ".join(map(str,values)))
    def display():
        combo.setCurrentText(", ".join(map(str,profile().placement_angles_deg)))
    def commit(*_):
        try:
            values=list(dict.fromkeys(float(x.strip()) for x in combo.currentText().split(",")))
            if not 1<=len(values)<=73 or not all(math.isfinite(x) for x in values):raise ValueError()
        except ValueError:
            display();return
        if values!=profile().placement_angles_deg:
            profile().placement_angles_deg=values;changed()
        display()
    combo.activated.connect(commit);combo.lineEdit().editingFinished.connect(commit)
    display()
    combo.setToolTip(QCoreApplication.translate('Window', "Конечный набор углов обработки относительно детали, в градусах через запятую (1–73). Без масштабирования."))
    return combo
