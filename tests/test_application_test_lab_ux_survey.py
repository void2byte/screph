"""Facts the UX survey scenario records about an interface."""

import gc

from PySide6.QtGui import QIcon, QPixmap
from PySide6.QtWidgets import (
    QLabel,
    QMainWindow,
    QPushButton,
    QScrollArea,
    QToolButton,
    QVBoxLayout,
    QWidget,
)
from shiboken6 import isValid

from application_test_lab.journeys.catalog import SCENARIOS
from application_test_lab.journeys.registry import IDS
from application_test_lab.journeys.ux_survey import SCENARIO_ID, interface_facts, menu_structure


def test_the_survey_is_a_registered_reliability_scenario():
    definition = next(item for item in SCENARIOS if item.scenario_id == SCENARIO_ID)
    assert definition.group == "Reliability"
    assert SCENARIO_ID in IDS


def test_menu_structure_keeps_the_applications_menu_references_valid(qtbot):
    window = QMainWindow()
    qtbot.addWidget(window)
    file_menu = window.menuBar().addMenu("&Файл")
    file_menu.addAction("Новый проект")
    file_menu.addSeparator()
    recent = file_menu.addMenu("Недавние")
    recent.addAction("demo.screph").setShortcut("Ctrl+1")
    edit_menu = window.menuBar().addMenu("&Правка")
    edit_menu.addAction("Отменить").setEnabled(False)

    structure = menu_structure(window.menuBar())
    gc.collect()

    assert [menu["title"] for menu in structure] == ["&Файл", "&Правка"]
    assert [item.get("text", "---") for item in structure[0]["items"]] == ["Новый проект", "---", "Недавние"]
    assert structure[0]["items"][2]["submenu"][0]["shortcut"] == "Ctrl+1"
    assert structure[1]["items"][0]["enabled"] is False
    # QAction.menu() would have invalidated these wrappers (PySide 6.6).
    assert isValid(file_menu) and isValid(recent) and isValid(edit_menu)
    assert file_menu.actions()[0].text() == "Новый проект"


def test_interface_facts_name_what_a_reviewer_looks_for(qtbot):
    window = QWidget()
    qtbot.addWidget(window)
    layout = QVBoxLayout(window)
    stretched = QPushButton("Сохранить")
    layout.addWidget(stretched)  # a plain button in a column spans the window
    pixmap = QPixmap(16, 16)
    pixmap.fill()
    silent_icon = QToolButton()
    silent_icon.setIcon(QIcon(pixmap))
    layout.addWidget(silent_icon)
    named_icon = QToolButton()
    named_icon.setIcon(QIcon(pixmap))
    named_icon.setToolTip("Обновить")
    layout.addWidget(named_icon)
    layout.addWidget(QLabel("Запустить preflight"))
    layout.addWidget(QLabel("Цель: Screph CV / Python"))  # product names only
    layout.addWidget(QLabel("Порог яркости"))
    area = QScrollArea()
    wide = QWidget()
    wide.setMinimumSize(2000, 40)
    area.setWidget(wide)
    layout.addWidget(area)
    window.resize(900, 400)
    window.show()
    qtbot.waitExposed(window)

    facts = interface_facts(window, window, russian_interface=True)

    assert [row["text"] for row in facts["wide_buttons"]] == ["Сохранить"]
    assert len(facts["unnamed_icon_buttons"]) == 1
    assert [row["text"] for row in facts["foreign_captions"]] == ["Запустить preflight"]
    assert facts["foreign_captions"][0]["mixed"] is True
    assert len(facts["sideways_scrolls"]) == 1 and facts["sideways_scrolls"][0]["range"] > 0
    # Another interface language: Latin captions are its own text.
    assert interface_facts(window, window, russian_interface=False)["foreign_captions"] == []
