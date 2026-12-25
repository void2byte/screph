"""User-owned per-action restrictions over the published Agent registry."""
from PySide6.QtCore import Qt, Signal, QSignalBlocker
from PySide6.QtWidgets import (
    QWidget, QVBoxLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton,
    QTreeWidget, QTreeWidgetItem, QHeaderView,
)

from .action_registry import build_default_action_registry
from .settings_schema import valid_denied_actions


class ActionPermissionsWidget(QWidget):
    changed = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setObjectName("agentActionPermissions")
        layout = QVBoxLayout(self)
        self.explanation = QLabel(self)
        self.explanation.setWordWrap(True)
        layout.addWidget(self.explanation)
        controls = QHBoxLayout()
        self.search = QLineEdit(self)
        self.search.setObjectName("agentActionPermissionSearch")
        controls.addWidget(self.search, 1)
        self.allow_all = QPushButton(self)
        self.allow_all.setObjectName("agentAllowAllActions")
        controls.addWidget(self.allow_all)
        layout.addLayout(controls)
        self.tree = QTreeWidget(self)
        self.tree.setObjectName("agentActionPermissionList")
        self.tree.setColumnCount(3)
        self.tree.setRootIsDecorated(False)
        self.tree.setAlternatingRowColors(True)
        self.tree.header().setSectionResizeMode(0, QHeaderView.ResizeMode.Stretch)
        self.tree.header().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.tree.header().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        layout.addWidget(self.tree, 1)
        self.search.textChanged.connect(self._filter)
        self.tree.itemChanged.connect(lambda *_: self.changed.emit())
        self.allow_all.clicked.connect(self._allow_all)
        self.load([])
        self.retranslate_ui()

    def denied_actions(self):
        return sorted(self.tree.topLevelItem(i).data(0, Qt.ItemDataRole.UserRole)
                      for i in range(self.tree.topLevelItemCount())
                      if self.tree.topLevelItem(i).checkState(0) == Qt.CheckState.Unchecked)

    def load(self, denied):
        if not valid_denied_actions(denied):
            raise ValueError("Invalid agent action restrictions")
        specs = {spec.kind: spec for spec in build_default_action_registry().specs()}
        with QSignalBlocker(self.tree):
            self.tree.clear()
            for kind in sorted(set(specs) | set(denied)):
                spec = specs.get(kind)
                item = QTreeWidgetItem([spec.title if spec else kind,
                                        spec.competence if spec else "", kind])
                item.setData(0, Qt.ItemDataRole.UserRole, kind)
                item.setFlags(item.flags() | Qt.ItemFlag.ItemIsUserCheckable)
                item.setCheckState(0, Qt.CheckState.Unchecked if kind in denied else Qt.CheckState.Checked)
                if spec:
                    item.setToolTip(0, spec.summary)
                self.tree.addTopLevelItem(item)
        self._filter()

    def _allow_all(self):
        self.load([])
        self.changed.emit()

    def _filter(self, *_):
        text = self.search.text().casefold().strip()
        for index in range(self.tree.topLevelItemCount()):
            item = self.tree.topLevelItem(index)
            item.setHidden(text not in " ".join(item.text(column) for column in range(3)).casefold())

    def retranslate_ui(self):
        self.explanation.setText(self.tr(
            "По умолчанию разрешены все зарегистрированные действия. Снимите галочку, чтобы запретить действие. "
            "Запрет действует и для уже начатых задач. Доступность инструментов также зависит от включённых компетенций, "
            "настроек раздела «Действия» и текущего контекста приложения."))
        self.search.setPlaceholderText(self.tr("Найти действие по названию или идентификатору"))
        self.search.setAccessibleName(self.tr("Поиск действий агента"))
        self.allow_all.setText(self.tr("Разрешить все"))
        self.tree.setHeaderLabels([self.tr("Разрешённое действие"), self.tr("Компетенция"), self.tr("Идентификатор")])
        self.load(self.denied_actions())
