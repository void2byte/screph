"""Typed forms and pinned fragment reuse for bounded graph composition."""
from __future__ import annotations

import copy
from pathlib import Path

from PySide6.QtCore import QEvent, Qt, Signal
from PySide6.QtWidgets import (QCheckBox, QComboBox, QDialog, QDoubleSpinBox, QFileDialog,
    QFormLayout, QHBoxLayout, QLabel, QLineEdit, QPushButton, QSpinBox, QTabWidget,
    QVBoxLayout, QWidget)

from screen_selector.shared.widgets.scrub_spinbox import NumericParamControl
from ..registry import get_step_definitions_from_registry
from .composition_contracts import (COMPOSITION_NODES, INPUT_KINDS, composition_defaults, copy_definition,
    default_definition, validate_composition_params, validate_definition)
from .control_settings import GraphControlSettings


class GraphCompositionSettings(QWidget):
    changed = Signal()

    @staticmethod
    def supports(node_type):
        return node_type in (*COMPOSITION_NODES, "graph_input")

    def __init__(self, node_type, params, parent=None, *, cv_mode="general"):
        super().__init__(parent)
        self.node_type, self.cv_mode = node_type, cv_mode
        self._loading = True
        self._initial_error = ""
        self._definition = None
        self.widgets, self.labels, self.arguments = {}, {}, {}
        self.setObjectName("cvGraphCompositionSettings")
        root = QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        self.help = QLabel(self)
        self.help.setWordWrap(True)
        self.help.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.help)
        self.error = QLabel(self)
        self.error.setWordWrap(True)
        self.error.setTextFormat(Qt.TextFormat.PlainText)
        root.addWidget(self.error)
        if node_type == "graph_input":
            self.form = QFormLayout()
            root.addLayout(self.form)
            name = QLineEdit(self)
            name.setMaxLength(64)
            self._add("name", name)
            self._add("kind", QComboBox(self))
        else:
            self.tabs = QTabWidget(self)
            root.addWidget(self.tabs)
            page = QWidget(self)
            layout = QVBoxLayout(page)
            self.summary = QLabel(self)
            self.summary.setWordWrap(True)
            self.summary.setTextFormat(Qt.TextFormat.PlainText)
            self.summary.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
            layout.addWidget(self.summary)
            buttons = QHBoxLayout()
            self.edit_btn = QPushButton(self)
            self.copy_btn = QPushButton(self)
            self.edit_btn.setObjectName("cvCompositionEditBody")
            self.copy_btn.setObjectName("cvCompositionIndependentCopy")
            buttons.addWidget(self.edit_btn)
            buttons.addWidget(self.copy_btn)
            layout.addLayout(buttons)
            library = QHBoxLayout()
            self.load_btn, self.save_btn = QPushButton(self), QPushButton(self)
            self.load_btn.setObjectName("cvCompositionLoadVersion")
            self.save_btn.setObjectName("cvCompositionSaveVersion")
            library.addWidget(self.load_btn)
            library.addWidget(self.save_btn)
            layout.addLayout(library)
            self.argument_form = QFormLayout()
            self.argument_form.setFieldGrowthPolicy(QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
            layout.addLayout(self.argument_form)
            self.no_arguments = QLabel(self)
            self.no_arguments.setWordWrap(True)
            layout.addWidget(self.no_arguments)
            layout.addStretch(1)
            self.tabs.addTab(page, "")
            limits = QWidget(self)
            limits_layout = QVBoxLayout(limits)
            self.form = QFormLayout()
            limits_layout.addLayout(self.form)
            timeout = QSpinBox(self)
            timeout.setRange(1, 600000)
            timeout.setSingleStep(1000)
            self._add("timeout_ms", timeout)
            if node_type == "roi_map":
                limit = QSpinBox(self)
                limit.setRange(1, 1000)
                self._add("max_items", limit)
                padding = QSpinBox(self)
                padding.setRange(0, 4096)
                self._add("padding", padding)
                self._add("on_error", QComboBox(self))
            if node_type == "graph_repeat":
                limit = QSpinBox(self)
                limit.setRange(1, 1000)
                self._add("max_iterations", limit)
                self.stop_check = QCheckBox(self)
                self.stop_check.setObjectName("cvCompositionStopCondition")
                limits_layout.addWidget(self.stop_check)
                self.stop_form = GraphControlSettings("condition_value", {}, self)
                limits_layout.addWidget(self.stop_form)
                self.stop_check.toggled.connect(self._stop_changed)
                self.stop_form.changed.connect(self._changed)
            self.limits_help = QLabel(self)
            self.limits_help.setWordWrap(True)
            limits_layout.addWidget(self.limits_help)
            limits_layout.addStretch(1)
            self.tabs.addTab(limits, "")
            self.edit_btn.clicked.connect(self._edit_body)
            self.copy_btn.clicked.connect(self._copy_body)
            self.load_btn.clicked.connect(self._load_fragment)
            self.save_btn.clicked.connect(self._save_fragment)
        self.retranslate_ui()
        self.set_params(params)
        for widget in self.widgets.values():
            signal = (widget.currentIndexChanged if isinstance(widget, QComboBox) else widget.textChanged if isinstance(widget, QLineEdit) else widget.valueChanged)
            signal.connect(self._changed)

    def _add(self, key, widget):
        label = QLabel(self)
        label.setBuddy(widget)
        widget.setObjectName(f"cvComposition_{key}")
        self.widgets[key], self.labels[key] = widget, label
        self.form.addRow(label, widget)

    def _changed(self, *_):
        if not self._loading:
            self.changed.emit()

    def _stop_changed(self, enabled):
        self.stop_form.setVisible(enabled)
        self._changed()

    def set_value_fields(self, fields):
        # An outer result's fields must not be presented as the repeat body's fields.
        pass

    def set_params(self, params):
        self._loading = True
        self._initial_error = ""
        self._params = {**composition_defaults(self.node_type), **copy.deepcopy(params)}
        try:
            self._params = validate_composition_params(self.node_type, self._params)
        except (ValueError, TypeError) as exc:
            self._initial_error = str(exc)
        self.error.setText(self.tr("Сохранённые настройки некорректны: {error}. Нажмите «Сбросить» или загрузите версию.").format(error=self._initial_error) if self._initial_error else "")
        self.error.setVisible(bool(self._initial_error))
        defaults = composition_defaults(self.node_type)
        for key, widget in self.widgets.items():
            value = self._params.get(key, defaults[key]) if not self._initial_error else defaults[key]
            if isinstance(widget, QComboBox):
                widget.setCurrentIndex(max(0, widget.findData(value)))
            elif isinstance(widget, QLineEdit):
                widget.setText(str(value))
            else:
                widget.setValue(value)
        if self.node_type != "graph_input":
            self._definition = copy.deepcopy(self._params.get("definition")) if not self._initial_error else None
            self._refresh_definition()
            self._rebuild_arguments(self._params.get("arguments", {}) if not self._initial_error else {})
            if self.node_type == "graph_repeat":
                condition = self._params.get("stop_condition") if not self._initial_error else None
                self.stop_check.setChecked(condition is not None)
                self.stop_form.set_params(condition or {})
                self.stop_form.setVisible(condition is not None)
        self._loading = False

    def _refresh_definition(self):
        definition = self._definition
        self.edit_btn.setEnabled(definition is not None)
        self.copy_btn.setEnabled(definition is not None)
        self.save_btn.setEnabled(definition is not None)
        if self.node_type == "graph_repeat":
            has_values = definition is not None and any(entry["key"] == "values" and entry["kind"] == "values" for entry in definition["outputs"])
            self.stop_check.setEnabled(has_values)
            self.stop_check.setToolTip(self.tr("Сначала добавьте выход values во вложенную схему.") if not has_values else "")
        if definition is None:
            self.summary.setText(self.tr("Нет корректной вложенной схемы"))
            return
        binding = self.tr("Независимая копия") if self._params.get("binding") == "copy" else self.tr("Закреплённая версия")
        self.summary.setText(self.tr("{title} · версия {revision}\n{binding} · {digest}\nВходы: {inputs}\nВыходы: {outputs}").format(
            title=definition["title"], revision=definition["revision"], binding=binding, digest=definition["digest"][:12],
            inputs=", ".join(f"{entry['key']}: {entry['kind']}" for entry in definition["inputs"]),
            outputs=", ".join(f"{entry['key']}: {entry['kind']}" for entry in definition["outputs"])))

    def _rebuild_arguments(self, values):
        while self.argument_form.rowCount():
            self.argument_form.removeRow(0)
        self.arguments.clear()
        if self._definition is None:
            self.no_arguments.show()
            return
        _, graph = validate_definition(self._definition)
        nodes = {node.id: node for node in graph.nodes}
        definitions = get_step_definitions_from_registry(cv_mode=graph.cv_mode)
        for entry in self._definition["parameters"]:
            node, key = nodes[entry["node_id"]], entry["key"]
            value = values.get(key, node.params[entry["parameter"]])
            param = next((p for p in getattr(definitions.get(node.node_type), "params", ()) if p.name == entry["parameter"]), None)
            if param is not None and param.kind in {"int", "float"}:
                widget = NumericParamControl(param, value, self)
                widget.valueChanged.connect(self._changed)
            elif type(value) is bool:
                widget = QCheckBox(self)
                widget.setChecked(value)
                widget.toggled.connect(self._changed)
            elif param is not None and param.kind == "choice":
                widget = QComboBox(self)
                for choice in param.choices:
                    widget.addItem(choice.label, choice.value)
                widget.setCurrentIndex(widget.findData(value))
                widget.currentIndexChanged.connect(self._changed)
            else:
                widget = QLineEdit(str(value), self)
                widget.setMaxLength(4096)
                widget.textChanged.connect(self._changed)
            widget.setObjectName(f"cvCompositionArgument_{key}")
            widget.setAccessibleName(entry["label"])
            label = QLabel(entry["label"], self)
            label.setTextFormat(Qt.TextFormat.PlainText)
            label.setBuddy(widget)
            self.argument_form.addRow(label, widget)
            self.arguments[key] = (widget, type(node.params[entry["parameter"]]))
        self.no_arguments.setVisible(not self.arguments)

    def _argument_values(self):
        result = {}
        for key, (widget, kind) in self.arguments.items():
            if isinstance(widget, NumericParamControl):
                result[key] = widget.value()
            elif isinstance(widget, QCheckBox):
                result[key] = widget.isChecked()
            elif isinstance(widget, QComboBox):
                result[key] = widget.currentData()
            else:
                try:
                    result[key] = kind(widget.text())
                except ValueError as exc:
                    raise ValueError(self.tr("Параметр {key}: требуется число.").format(key=key)) from exc
        return result

    def get_params(self):
        if self._initial_error:
            raise ValueError(self._initial_error)
        params = copy.deepcopy(self._params)
        for key, widget in self.widgets.items():
            params[key] = widget.currentData() if isinstance(widget, QComboBox) else widget.text() if isinstance(widget, QLineEdit) else widget.value()
        if self.node_type != "graph_input":
            params["definition"], params["arguments"] = copy.deepcopy(self._definition), self._argument_values()
            if self.node_type == "graph_repeat":
                params["stop_condition"] = self.stop_form.get_params() if self.stop_check.isChecked() else None
        return validate_composition_params(self.node_type, params)

    def reset(self):
        params = composition_defaults(self.node_type)
        if self.node_type != "graph_input":
            params["definition"] = default_definition(self.node_type, cv_mode=self.cv_mode)
        self.set_params(params)
        self.changed.emit()

    def _edit_body(self):
        from .composition_editor import GraphDefinitionEditor
        dialog = None
        try:
            dialog = GraphDefinitionEditor(self._definition, self, node_type=self.node_type, invocation_params=self.get_params())
            if dialog.exec() == QDialog.DialogCode.Accepted:
                self._replace_definition(dialog.definition, binding=self._params["binding"])
        except (ValueError, TypeError) as exc:
            self._show_error(exc)
        finally:
            if dialog is not None:
                dialog.deleteLater()

    def _replace_definition(self, definition, *, binding):
        # Preserve argument overrides only while their target and type remain the same.
        old_values = self._argument_values()
        old_entries = {entry["key"]: entry for entry in (self._definition or {}).get("parameters", [])}
        values = {entry["key"]: old_values[entry["key"]] for entry in definition["parameters"]
                  if entry == old_entries.get(entry["key"]) and entry["key"] in old_values}
        candidate = {**self.get_params(), "definition": definition, "binding": binding, "arguments": values}
        validate_composition_params(self.node_type, candidate)
        self.set_params(candidate)
        self.changed.emit()

    def _copy_body(self):
        try:
            self._replace_definition(copy_definition(self._definition), binding="copy")
        except (ValueError, TypeError) as exc:
            self._show_error(exc)

    def _show_error(self, error):
        self.error.setText(str(error))
        self.error.show()

    def import_fragment(self, path):
        from .user_snippets import read_user_method_flow_snippet
        record = read_user_method_flow_snippet(path)
        candidates = [node for node in record.package.nodes if node.node_type in COMPOSITION_NODES]
        if len(candidates) != 1:
            raise ValueError(self.tr("Выберите фрагмент с одной вложенной схемой."))
        definition, _ = validate_definition(candidates[0].params.get("definition"))
        params = {**composition_defaults(self.node_type), "definition": definition, "binding": "reference"}
        validate_composition_params(self.node_type, params)
        self.set_params(params)
        self.changed.emit()

    def export_fragment(self, directory):
        from .catalog import build_graph_node
        from .clipboard import MethodFlowClipboardPackage
        from .user_snippets import save_user_method_flow_snippet
        params = self.get_params()
        definition = params["definition"]
        node = build_graph_node(self.node_type, params={**params, "binding": "reference"}, cv_mode=self.cv_mode)
        return save_user_method_flow_snippet(snippets_dir=directory,
            snippet_id=f"scheme-{definition['id']}-v{definition['revision']}", title=definition["title"],
            category="composition", package=MethodFlowClipboardPackage(nodes=[node]))

    def _load_fragment(self):
        path, _ = QFileDialog.getOpenFileName(self, self.tr("Загрузить закреплённую версию схемы"), "", self.tr("Фрагменты схем (*.json)"))
        if path:
            try:
                self.import_fragment(Path(path))
            except (ValueError, TypeError, OSError) as exc:
                self._show_error(exc)

    def _save_fragment(self):
        directory = QFileDialog.getExistingDirectory(self, self.tr("Папка фрагментов схем"))
        if directory:
            try:
                record = self.export_fragment(directory)
                self._show_error(self.tr("Версия сохранена: {path}").format(path=record.path))
            except (ValueError, TypeError, OSError) as exc:
                self._show_error(exc)

    def retranslate_ui(self):
        labels = {"name": self.tr("Имя входа"), "kind": self.tr("Тип данных"), "timeout_ms": self.tr("Лимит времени"),
                  "max_items": self.tr("Максимум объектов"), "padding": self.tr("Отступ вокруг объекта"),
                  "on_error": self.tr("При ошибке объекта"), "max_iterations": self.tr("Максимум повторов")}
        for key, label in self.labels.items():
            label.setText(labels[key])
            self.widgets[key].setAccessibleName(labels[key])
        self.help.setText({"graph_input": self.tr("Объявляет дополнительный вход только внутри вложенной схемы. Для ROI или повторов вход item типа «Данные» содержит контекст объекта или итерации."),
            "graph_subgraph": self.tr("Настройте вынесенные параметры или откройте схему. Блок использует сохранённую версию; обновление файла библиотеки не меняет его."),
            "roi_map": self.tr("Обрезает изображение по каждому объекту и запускает вложенную схему. Результат: таблица с ID, областью, статусом и выходами каждого объекта."),
            "graph_repeat": self.tr("Передаёт изображение в следующую итерацию. Остановится по лимиту повторов или по условию в данных вложенной схемы.")}[self.node_type])
        if self.node_type == "graph_input":
            kinds = [self.tr("Изображение"), self.tr("Маска"), self.tr("Контуры"), self.tr("Объекты"), self.tr("Элементы"), self.tr("Текст"), self.tr("Данные"), self.tr("Логическое")]
            self._choices("kind", list(zip(INPUT_KINDS, kinds)))
            self.widgets["name"].setPlaceholderText(self.tr("Например: item или reference"))
            return
        self.tabs.setTabText(0, self.tr("Схема и параметры"))
        self.tabs.setTabText(1, self.tr("Выполнение"))
        self.edit_btn.setText(self.tr("Редактировать схему…"))
        self.copy_btn.setText(self.tr("Независимая копия"))
        self.load_btn.setText(self.tr("Загрузить версию…"))
        self.save_btn.setText(self.tr("Сохранить фрагмент…"))
        self.no_arguments.setText(self.tr("Внешних параметров нет. Выберите их в редакторе схемы на вкладке «Входы, выходы и параметры»."))
        self.widgets["timeout_ms"].setSuffix(self.tr(" мс"))
        if "padding" in self.widgets:
            self.widgets["padding"].setSuffix(self.tr(" пикс."))
            self._choices("on_error", [("stop", self.tr("Остановить весь запуск")), ("collect", self.tr("Сохранить ошибку и продолжить"))])
        if self.node_type == "graph_repeat":
            self.stop_check.setText(self.tr("Остановить при выполнении условия в выходе values"))
        self.limits_help.setText(self.tr("Общий бюджет: до 10 000 шагов, 256 млн входных пикселей и 32 МиБ собранных результатов; до 4 уровней вложения. "
            "Время проверяется между шагами: уже выполняющийся CV-метод завершится перед остановкой. Превышение лимита объектов — ошибка; используйте фильтр перед ROI."))
        if hasattr(self, "_params"):
            self._refresh_definition()

    def _choices(self, key, choices):
        widget = self.widgets[key]
        value = widget.currentData()
        blocked = widget.blockSignals(True)
        widget.clear()
        for data, label in choices:
            widget.addItem(label, data)
        widget.setCurrentIndex(max(0, widget.findData(value)))
        widget.blockSignals(blocked)

    def changeEvent(self, event):
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange and hasattr(self, "_params"):
            self.retranslate_ui()
