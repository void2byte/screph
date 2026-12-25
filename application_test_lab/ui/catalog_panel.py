"""Scenario selection and grouping; no application execution state."""

from PySide6.QtCore import QT_TRANSLATE_NOOP

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView, QComboBox, QHeaderView, QLabel, QLineEdit,
    QTreeWidget, QTreeWidgetItem, QVBoxLayout, QWidget,
)

from ..catalog import scenario_catalog
from ..plans import profile_scenarios

ROLE_ID = Qt.ItemDataRole.UserRole


class ScenarioPanel(QWidget):
    selection_changed = Signal()
    current_changed = Signal(str)

    def __init__(self, parent=None, *, include_demonstrations=True):
        super().__init__(parent)
        self.setObjectName("applicationTestLabScenarioPanel")
        self.setMinimumWidth(360)
        from ..demonstrations import DEMONSTRATIONS
        excluded = set() if include_demonstrations else {item.scenario_id for item in DEMONSTRATIONS}
        self.definitions = {item.scenario_id: item for item in scenario_catalog()
                            if item.scenario_id not in excluded}
        self.items = {}
        layout = QVBoxLayout(self)
        self.profile = QComboBox(self)
        self.profile.setObjectName("applicationTestLabProfile")
        for title, key in ((QT_TRANSLATE_NOOP("ScenarioPanel", "Быстрый набор"), "quick"), (QT_TRANSLATE_NOOP("ScenarioPanel", "Все тесты Canvas"), "canvas"),
                           (QT_TRANSLATE_NOOP("ScenarioPanel", "Устойчивость и сохранение"), "reliability"),
                           (QT_TRANSLATE_NOOP("ScenarioPanel", "Нагрузка"), "stress"),
                           (QT_TRANSLATE_NOOP("ScenarioPanel", "Внешние интеграции"), "external"),
                           (QT_TRANSLATE_NOOP("ScenarioPanel", "Полный ML"), "ml"), ("ML + Runtime", "ml-runtime"),
                           (QT_TRANSLATE_NOOP("ScenarioPanel", "Все сценарии"), "all"), (QT_TRANSLATE_NOOP("ScenarioPanel", "Снять выбор"), "none")):
            self.profile.addItem(self.tr(title), key)
        self.profile.activated.connect(lambda: self.select_profile(self.profile.currentData()))
        layout.addWidget(self.profile)
        self.search = QLineEdit(self)
        self.search.setObjectName("applicationTestLabSearch")
        self.search.setPlaceholderText(self.tr("Найти тест по названию или ID"))
        self.search.textChanged.connect(self._filter)
        layout.addWidget(self.search)
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("applicationTestLabScenarioTree")
        self.tree.setHeaderLabels([self.tr("Проверка"), self.tr("Время"), self.tr("Результат")])
        self.tree.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.tree.header().setStretchLastSection(False)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        groups = {}
        for definition in self.definitions.values():
            group = groups.get(definition.group)
            if group is None:
                group = QTreeWidgetItem([definition.group])
                group.setFlags(group.flags() | Qt.ItemFlag.ItemIsAutoTristate | Qt.ItemFlag.ItemIsUserCheckable)
                self.tree.addTopLevelItem(group)
                groups[definition.group] = group
            item = QTreeWidgetItem([QCoreApplication.translate("ApplicationTestLabCatalog", definition.title), f"~{definition.estimated_seconds}s", "—"])
            item.setData(0, ROLE_ID, definition.scenario_id)
            item.setToolTip(0, definition.scenario_id)
            item.setCheckState(0, Qt.CheckState.Unchecked)
            group.addChild(item)
            self.items[definition.scenario_id] = item
        self.tree.expandAll()
        self.tree.itemChanged.connect(self._changed)
        self.tree.currentItemChanged.connect(self._current)
        layout.addWidget(self.tree, 1)
        self.summary = QLabel(self)
        self.summary.setWordWrap(True)
        layout.addWidget(self.summary)
        self.select_profile("canvas")
        self.tree.setCurrentItem(self.items[profile_scenarios("canvas")[0]])

    def retranslate_ui(self):
        self.profile.setItemText(0, self.tr("Быстрый набор"))
        self.profile.setItemText(1, self.tr("Все тесты Canvas"))
        self.profile.setItemText(self.profile.findData("reliability"), self.tr("Устойчивость и сохранение"))
        self.profile.setItemText(self.profile.findData("stress"), self.tr("Нагрузка"))
        self.profile.setItemText(self.profile.findData("external"), self.tr("Внешние интеграции"))
        self.profile.setItemText(self.profile.findData("ml"), self.tr("Полный ML"))
        self.profile.setItemText(self.profile.findData("ml-runtime"), self.tr("ML + Runtime"))
        self.profile.setItemText(self.profile.findData("all"), self.tr("Все сценарии"))
        self.profile.setItemText(self.profile.findData("none"), self.tr("Снять выбор"))
        self.search.setPlaceholderText(self.tr("Найти тест по названию или ID"))
        self.tree.setHeaderLabels([self.tr("Проверка"), self.tr("Время"), self.tr("Результат")])
        with QSignalBlocker(self.tree):
            for key, item in self.items.items():
                item.setText(0, QCoreApplication.translate("ApplicationTestLabCatalog", self.definitions[key].title))
                item.parent().setText(0, QCoreApplication.translate("ApplicationTestLabCatalog", self.definitions[key].group))
                status = item.data(2, ROLE_ID)
                if status:
                    self.set_result(key, status)
        self._changed()
        self._filter(self.search.text())

    def selected_ids(self) -> tuple[str, ...]:
        return tuple(key for key, item in self.items.items() if item.checkState(0) == Qt.CheckState.Checked)

    def current_id(self) -> str:
        item = self.tree.currentItem()
        return str(item.data(0, ROLE_ID) or "") if item is not None else ""

    def select_ids(self, ids) -> None:
        selected = set(ids)
        with QSignalBlocker(self.tree):
            for key, item in self.items.items():
                item.setCheckState(0, Qt.CheckState.Checked if key in selected else Qt.CheckState.Unchecked)
                if key in selected:
                    item.parent().setExpanded(True)
        self._changed()

    def select_profile(self, profile: str) -> None:
        self.select_ids(profile_scenarios(profile))
        self.profile.setCurrentIndex(self.profile.findData(profile))
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            group.setExpanded(group.checkState(0) != Qt.CheckState.Unchecked)

    def set_result(self, scenario_id: str, status: str) -> None:
        item = self.items.get(scenario_id)
        if item is not None:
            item.setData(2, ROLE_ID, status)
            label = {"queued": QT_TRANSLATE_NOOP("ScenarioPanel", "В очереди"), "running": QT_TRANSLATE_NOOP("ScenarioPanel", "Выполняется"), "passed": QT_TRANSLATE_NOOP("ScenarioPanel", "Пройден"), "failed": QT_TRANSLATE_NOOP("ScenarioPanel", "Ошибка"), "blocked": QT_TRANSLATE_NOOP("ScenarioPanel", "Нет условий для проверки"), "cancelled": QT_TRANSLATE_NOOP("ScenarioPanel", "Отменён")}.get(status, status)
            item.setText(2, QCoreApplication.translate("ScenarioPanel", label))
            if status == "running":
                self.tree.scrollToItem(item)

    def _changed(self, *_args) -> None:
        ids = self.selected_ids()
        seconds = sum(self.definitions[key].estimated_seconds for key in ids)
        self.summary.setText(self.tr("Выбрано: {count} · примерно {seconds} с").format(count=len(ids), seconds=seconds))
        self.selection_changed.emit()

    def _current(self, *_args) -> None:
        self.current_changed.emit(self.current_id())

    def _filter(self, text: str) -> None:
        needle = text.casefold().strip()
        for key, item in self.items.items():
            item.setHidden(needle not in (key + " " + item.text(0)).casefold())
        for index in range(self.tree.topLevelItemCount()):
            group = self.tree.topLevelItem(index)
            group.setHidden(all(group.child(i).isHidden() for i in range(group.childCount())))
