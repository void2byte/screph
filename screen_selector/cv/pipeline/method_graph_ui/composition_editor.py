"""The existing graph editor with an explicit reusable input/output interface."""
from __future__ import annotations

import copy

from PySide6.QtCore import QEvent, Qt
from PySide6.QtWidgets import (QAbstractItemView, QCheckBox, QDialog, QDialogButtonBox,
    QFormLayout, QHeaderView, QLabel, QLineEdit, QTableWidget, QTableWidgetItem,
    QTabWidget, QVBoxLayout, QWidget)

from .composition_contracts import COMPOSITION_NODES, revise_definition, validate_definition


class GraphDefinitionEditor(QDialog):
    def __init__(self, definition, parent=None, *, node_type=None, invocation_params=None):
        super().__init__(parent)
        from .host_widget import AdvancedCVMethodFlowHost
        from ...panel.context_ports import InMemorySettingsManager
        from ..settings_access import CVPipelineSettingsContext
        self.previous, graph = validate_definition(definition)
        self.definition = None
        self.node_type, self.invocation_params = node_type, invocation_params
        self.setObjectName("cvGraphDefinitionEditor")
        self.resize(1180, 820)
        root = QVBoxLayout(self)
        self.tabs = QTabWidget(self)
        self.host = AdvancedCVMethodFlowHost(panel=None, parent=self,
            settings_context=CVPipelineSettingsContext(InMemorySettingsManager()))
        self.host.set_graph_spec(graph)
        self.host.withhold_advanced_actions(
            self.host.resync_btn, self.host.apply_to_linear_btn,
            self.host.workspace_settings_btn, self.host.exportability_btn)
        self.tabs.addTab(self.host, "")
        page = QWidget(self)
        layout = QVBoxLayout(page)
        form = QFormLayout()
        self.title_edit = QLineEdit(self.previous["title"], self)
        self.title_edit.setMaxLength(256)
        self.title_edit.setObjectName("cvDefinitionTitle")
        self.title_label = QLabel(self)
        self.title_label.setBuddy(self.title_edit)
        form.addRow(self.title_label, self.title_edit)
        layout.addLayout(form)
        self.help = QLabel(self)
        self.help.setWordWrap(True)
        layout.addWidget(self.help)
        self.tables = {}
        self.section_labels = {}
        for key, columns in (("inputs", 4), ("outputs", 3), ("parameters", 4)):
            label = QLabel(self)
            self.section_labels[key] = label
            layout.addWidget(label)
            table = QTableWidget(0, columns, self)
            table.setObjectName(f"cvDefinition_{key}")
            table.verticalHeader().hide()
            table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
            table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
            self.tables[key] = table
            layout.addWidget(table, 1)
        self.tabs.addTab(page, "")
        root.addWidget(self.tabs, 1)
        self.error = QLabel(self)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        self.error.setWordWrap(True)
        root.addWidget(self.error)
        self.buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel, self)
        self.buttons.accepted.connect(self.accept)
        self.buttons.rejected.connect(self.reject)
        root.addWidget(self.buttons)
        self._interface = {key: copy.deepcopy(self.previous[key]) for key in self.tables}
        self._refresh_interface()
        self.tabs.currentChanged.connect(self._tab_changed)
        self.retranslate_ui()

    def _tab_changed(self, index):
        if index == 1:
            self._remember_interface()
            self._refresh_interface()

    @staticmethod
    def _cell(table, row, column, text, *, editable=True, data=None):
        item = QTableWidgetItem(str(text))
        if not editable:
            item.setFlags(item.flags() & ~Qt.ItemFlag.ItemIsEditable)
        if data is not None:
            item.setData(Qt.ItemDataRole.UserRole, data)
        table.setItem(row, column, item)

    def _refresh_interface(self):
        graph = self.host.get_graph_spec()
        sources = [node for node in graph.nodes if node.enabled and node.node_type in {"source_image", "graph_input"}]
        table = self.tables["inputs"]
        previous = {entry["node_id"]: entry for entry in self._interface["inputs"]}
        table.setRowCount(len(sources))
        for row, node in enumerate(sources):
            key = node.params.get("name", "image")
            kind = node.params.get("kind", "image")
            saved = previous.get(node.id, {})
            # A graph-input name/type is authored at its source node.
            self._cell(table, row, 0, saved.get("key", key) if node.node_type == "source_image" else key,
                       editable=node.node_type == "source_image", data=node.id)
            self._cell(table, row, 1, saved.get("label", node.title or key))
            self._cell(table, row, 2, kind, editable=False)
            self._cell(table, row, 3, node.title, editable=False)
        sink_id = graph.output_binding.result_node_id if graph.output_binding else ""
        ports = list(dict.fromkeys(edge.target_port_key for edge in graph.edges if edge.enabled and edge.target_node_id == sink_id))
        table = self.tables["outputs"]
        previous = {entry["port"]: entry for entry in self._interface["outputs"]}
        table.setRowCount(len(ports))
        for row, kind in enumerate(ports):
            saved = previous.get(kind, {})
            self._cell(table, row, 0, saved.get("key", kind), data=kind)
            self._cell(table, row, 1, saved.get("label", kind))
            self._cell(table, row, 2, kind, editable=False)
        table = self.tables["parameters"]
        previous = {(entry["node_id"], entry["parameter"]): entry for entry in self._interface["parameters"]}
        candidates = [(node, key) for node in graph.nodes if node.enabled and node.node_type not in (*COMPOSITION_NODES, "graph_input", "python_code", "ai_request")
                      for key, value in node.params.items() if type(value) in (int, float, bool, str)]
        table.setRowCount(len(candidates))
        for row, (node, parameter) in enumerate(candidates):
            saved = previous.get((node.id, parameter))
            check = QTableWidgetItem()
            check.setFlags(Qt.ItemFlag.ItemIsUserCheckable | Qt.ItemFlag.ItemIsEnabled | Qt.ItemFlag.ItemIsSelectable)
            check.setCheckState(Qt.CheckState.Checked if saved else Qt.CheckState.Unchecked)
            check.setData(Qt.ItemDataRole.UserRole, (node.id, parameter))
            table.setItem(row, 0, check)
            self._cell(table, row, 1, f"{node.title} · {parameter}", editable=False)
            self._cell(table, row, 2, saved["key"] if saved else parameter)
            self._cell(table, row, 3, saved["label"] if saved else parameter)

    def _remember_interface(self):
        table = self.tables["inputs"]
        self._interface["inputs"] = [{"key": table.item(row, 0).text().strip(), "label": table.item(row, 1).text(),
            "kind": table.item(row, 2).text(), "node_id": table.item(row, 0).data(Qt.ItemDataRole.UserRole)} for row in range(table.rowCount())]
        table = self.tables["outputs"]
        self._interface["outputs"] = [{"key": table.item(row, 0).text().strip(), "label": table.item(row, 1).text(),
            "kind": table.item(row, 2).text(), "port": table.item(row, 0).data(Qt.ItemDataRole.UserRole)} for row in range(table.rowCount())]
        table = self.tables["parameters"]
        entries = []
        for row in range(table.rowCount()):
            if table.item(row, 0).checkState() == Qt.CheckState.Checked:
                node_id, parameter = table.item(row, 0).data(Qt.ItemDataRole.UserRole)
                entries.append({"key": table.item(row, 2).text().strip(), "label": table.item(row, 3).text(),
                                "node_id": node_id, "parameter": parameter})
        self._interface["parameters"] = entries

    def get_definition(self):
        self._remember_interface()
        self._refresh_interface()  # Account for edits made on the graph tab immediately before Save.
        self._remember_interface()
        return revise_definition(self.host.get_graph_spec(), title=self.title_edit.text().strip(),
                                 previous=self.previous, **self._interface)

    def accept(self):
        try:
            self.definition = self.get_definition()
            if self.node_type is not None:
                from .composition_contracts import validate_composition_params
                validate_composition_params(self.node_type, {**self.invocation_params, "definition": self.definition, "arguments": {}})
        except (ValueError, TypeError) as exc:
            self.error.setText(self.tr("Проверьте схему и её интерфейс: {error}").format(error=exc))
            return
        super().accept()

    def retranslate_ui(self):
        self.setWindowTitle(self.tr("Редактор вложенной схемы · {title}").format(title=self.previous["title"]))
        self.tabs.setTabText(0, self.tr("Схема"))
        self.tabs.setTabText(1, self.tr("Входы, выходы и параметры"))
        self.title_label.setText(self.tr("Название"))
        self.help.setText(self.tr("Подключите выходы к «Выходу результата». Дополнительные входы создайте операцией «Вход вложенной схемы». "
            "Имена портов и параметров: латинские буквы, цифры и _, начиная с буквы. Отметьте параметры, доступные снаружи."))
        self.section_labels["inputs"].setText(self.tr("Входы — все обязательны"))
        self.section_labels["outputs"].setText(self.tr("Выходы — подключённые каналы результата"))
        self.section_labels["parameters"].setText(self.tr("Параметры — отметьте для настройки снаружи"))
        self.tables["inputs"].setHorizontalHeaderLabels([self.tr("Имя порта"), self.tr("Подпись"), self.tr("Тип"), self.tr("Источник")])
        self.tables["outputs"].setHorizontalHeaderLabels([self.tr("Имя порта"), self.tr("Подпись"), self.tr("Тип")])
        self.tables["parameters"].setHorizontalHeaderLabels([self.tr("Доступен"), self.tr("Шаг · параметр"), self.tr("Имя"), self.tr("Подпись")])
        for key, table in self.tables.items():
            table.setAccessibleName(self.section_labels[key].text())

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "buttons"):
            self.retranslate_ui()
