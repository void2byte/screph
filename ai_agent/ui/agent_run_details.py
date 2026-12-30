"""The settings one CV run was started with, read-only, and what the CV editor holds instead of them now.

The source is a record of the run journal, so it also tells about an outdated run. A record keeps the keys
of the parameters; their names and units come from the definitions that the editors use.
"""

from __future__ import annotations

import json
from collections.abc import Callable, Mapping, Sequence
from typing import NamedTuple

from PySide6.QtCore import QCoreApplication, QSize, Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView, QHeaderView, QLabel, QSizePolicy, QToolButton, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget)

from screen_selector.cv.methods.core.registry import get_method, get_method_by_step_type
from screen_selector.cv.methods.core.schema import ParamDef

translate = QCoreApplication.translate
_VALUE_CHARS = 200
_NOW = 2
_KEY = Qt.ItemDataRole.UserRole
_ADDED = Qt.ItemDataRole.UserRole + 1


def _value_text(value: object, param: ParamDef | None) -> str:
    if param is not None:
        choice = next((choice for choice in param.choices if choice.value == value), None)
        if choice is not None:
            return str(choice.label)
    if isinstance(value, bool):
        return translate("AgentRunDetails", "да") if value else translate("AgentRunDetails", "нет")
    if value is None or value == "":
        return "—"
    text = str(value) if isinstance(value, (str, int, float)) else json.dumps(value, ensure_ascii=False)
    if param is not None and isinstance(value, (int, float)):
        text += param.suffix
    return text if len(text) <= _VALUE_CHARS else text[:_VALUE_CHARS - 1] + "…"


def _param_rows(params: Mapping, schema: Sequence[ParamDef]) -> list[tuple[str, str, str]]:
    """``(key, label, value)`` in the order of the editor, then whatever its definition does not know."""
    known = {param.name: param for param in schema}
    keys = [key for key in known if key in params] + [key for key in params if key not in known]
    return [(key, known[key].label if key in known else key, _value_text(params[key], known.get(key)))
            for key in keys]


def _step_state(outcome: Mapping | None, enabled: bool, running: bool) -> str:
    if not enabled:
        return translate("AgentRunDetails", "выключен")
    if outcome is None:
        return "" if running else translate("AgentRunDetails", "не выполнялся")
    if outcome["failed"]:
        reasons = [issue["message"] or issue["code"] for issue in outcome["issues"]]
        return ": ".join(filter(None, (translate("AgentRunDetails", "ошибка"), "; ".join(reasons))))
    if outcome["empty"]:
        return translate("AgentRunDetails", "пустой результат")
    return translate("AgentRunDetails", "выполнен")


class RunStep(NamedTuple):
    key: str
    title: str
    state: str  # how it ended
    trouble: bool  # the trouble of the run began here
    params: list[tuple[str, str, str]]


class RunChanges(NamedTuple):
    """What the editor holds instead, by ``(step, parameter)``; the parameter of a step itself is empty."""
    cells: dict[tuple[str, str], str]
    added: dict[tuple[str, str], str]  # the titles of the cells that the run did not have
    summary: str


def _operations(recipe: Mapping, mode: str, method: str) -> list[tuple[Mapping, str, Sequence[ParamDef]]]:
    """``(operation, title, definitions of its parameters)``; one method without a scheme is one operation."""
    cv_mode = recipe.get("cv_mode") or "general"
    operations = recipe.get("nodes") or recipe.get("steps")
    if not operations:
        owner = get_method(mode, cv_mode=cv_mode)
        schema = owner.get_params_schema(None) if owner is not None else ()
        return [({"id": "", "enabled": True, "params": recipe.get("params")}, method, schema)]
    found = []
    for operation in operations:
        kind = _kind(operation)
        owner = get_method_by_step_type(kind, cv_mode=cv_mode)  # not the whole registry: it is asked on every edit
        definition = owner.get_step_definition() if owner is not None else None
        found.append((operation, operation.get("title") or (definition.title if definition is not None else kind),
                      definition.params if definition is not None else ()))
    return found


def _kind(operation: Mapping) -> str:
    return str(operation.get("type") or operation.get("node_type") or "")


def run_rows(record: Mapping, method: str) -> list[RunStep]:
    """The steps of the run in the order of the work."""
    recipe = record["recipe"] or {}
    operations = _operations(recipe, record["mode"], method)
    outcomes = {step["id"]: step for step in record["steps"]}
    problem = (record["problem_step"] or {}).get("id")
    if recipe.get("nodes"):  # a graph keeps them in no order, a chain in its own
        order = {key: index for index, key in enumerate(outcomes)}
        operations.sort(key=lambda found: order.get(found[0]["id"], len(order)))
    scheme = bool(recipe.get("nodes") or recipe.get("steps"))
    return [RunStep(
        operation["id"], title,
        _step_state(outcomes.get(operation["id"]), operation["enabled"], record["outcome"] == "running")
        if scheme else "",
        scheme and operation["id"] == problem, _param_rows(operation.get("params") or {}, schema))
        for operation, title, schema in operations]


def _shape(recipe: Mapping) -> str:
    return next((key for key in ("nodes", "steps") if key in recipe), "params")


def run_changes(record: Mapping, now: Mapping) -> RunChanges:
    """The settings of the run against those of the editor. Nothing is called equal that was not compared."""
    ran, current = record["recipe"], now["recipe"]
    source = "" if now["same_source"] else translate("AgentRunDetails", "Источник сейчас другой.")
    if not ran:
        return RunChanges({}, {}, source)
    shape = _shape(ran)
    if shape != _shape(current) or shape == "params" and record["mode"] != now["mode"]:
        # The editor itself turns a chain of one step into a single method, so it is not called another one.
        other = translate("AgentRunDetails", "Сейчас в редакторе: {method}. По параметрам не сравнить.").format(
            method=now["method"])
        return RunChanges({}, {}, " ".join(filter(None, (other, source))))
    complete = ran.get("complete", True) and current.get("complete", True)
    cells: dict[tuple[str, str], str] = {}
    added: dict[tuple[str, str], str] = {}
    steps = params = 0
    if not (now["same_recipe"] and complete):
        before = {found[0]["id"]: found for found in _operations(ran, record["mode"], "")}
        after = {found[0]["id"]: found for found in _operations(current, now["mode"], now["method"])}
        for key, (operation, title, schema) in after.items():
            old = before.get(key)
            if old is None or _kind(old[0]) != _kind(operation):
                steps += 1
                if old is not None:
                    cells[key, ""] = translate("AgentRunDetails", "другой шаг: {title}").format(title=title)
                    continue
                cells[key, ""], added[key, ""] = translate("AgentRunDetails", "добавлен"), title
                for name, label, value in _param_rows(operation.get("params") or {}, schema):
                    cells[key, name], added[key, name] = value, label
                continue
            if old[0]["enabled"] != operation["enabled"]:
                steps += 1
                cells[key, ""] = (translate("AgentRunDetails", "включён") if operation["enabled"]
                                  else translate("AgentRunDetails", "выключен"))
            was, has = old[0].get("params"), operation.get("params")
            if was is None or has is None:  # too large a recipe keeps no values
                continue
            shown = {name: value for name, _label, value in _param_rows(was, schema)}
            for name, label, value in _param_rows(has, schema):
                if name in was and was[name] == has[name] or name not in was and not ran.get("complete", True):
                    continue
                params += 1
                # Two long values may differ beyond the part that is shown.
                cells[key, name] = value if value != shown.get(name) else translate(
                    "AgentRunDetails", "другое значение")
                if name not in was:
                    added[key, name] = label
            # A limited record does not prove that a parameter was absent.
            for name in was.keys() - has.keys() if current.get("complete", True) else ():
                params += 1
                cells[key, name] = translate("AgentRunDetails", "не задан")
        for key in before.keys() - after.keys():
            steps += 1
            cells[key, ""] = translate("AgentRunDetails", "убран")
    changed = []
    if params:
        changed.append(translate("AgentRunDetails", "параметров: {count}").format(count=params))
    if steps:
        changed.append(translate("AgentRunDetails", "шагов: {count}").format(count=steps))
    if changed:
        summary = translate("AgentRunDetails", "В редакторе изменено {what}.").format(what=", ".join(changed))
    elif not now["same_recipe"] and complete:
        summary = translate("AgentRunDetails", "В редакторе изменён порядок или связи шагов.")
    elif complete:
        summary = translate("AgentRunDetails", "Настройки в редакторе те же.")
    else:
        summary = translate("AgentRunDetails", "В записанной части отличий нет, но записаны не все значения.")
    return RunChanges(cells, added, " ".join(filter(None, (summary, source))))


class AgentRunDetails(QWidget):
    """A folded line under the frame. The record is asked for once, when the person unfolds it."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setObjectName("agentRunDetails")
        self.setSizePolicy(QSizePolicy.Policy.Preferred, QSizePolicy.Policy.Maximum)
        self._read: Callable[[], tuple[Mapping | None, str]] | None = None
        self._compare: Callable[[], tuple[Mapping | None, str]] | None = None
        self._record: Mapping | None = None
        self._method = ""
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(2)
        self.toggle = QToolButton(self)
        self.toggle.setObjectName("agentRunDetailsToggle")
        self.toggle.setCheckable(True)
        self.toggle.setAutoRaise(True)
        self.toggle.setToolButtonStyle(Qt.ToolButtonStyle.ToolButtonTextBesideIcon)
        self.toggle.toggled.connect(self._unfold)
        self.note = QLabel(self)
        self.note.setObjectName("agentRunDetailsNote")
        self.note.setTextFormat(Qt.TextFormat.PlainText)
        self.note.setWordWrap(True)
        self.comparison = QLabel(self)
        self.comparison.setObjectName("agentRunComparison")
        self.comparison.setTextFormat(Qt.TextFormat.PlainText)
        self.comparison.setWordWrap(True)
        self.tree = _RunTree(self)
        self.tree.setObjectName("agentRunDetailsTree")
        for widget in (self.toggle, self.note, self.comparison, self.tree):
            layout.addWidget(widget)
        self.close_run()

    def set_run(self, method: str, read: Callable[[], tuple[Mapping | None, str]],
                compare: Callable[[], tuple[Mapping | None, str]]) -> None:
        """Another run is folded again: its settings are read only on request."""
        self.close_run()
        self._method, self._read, self._compare = method, read, compare
        self.toggle.setText(translate("AgentRunDetails", "Параметры запуска"))
        self.toggle.setToolTip(translate(
            "AgentRunDetails", "Настройки, с которыми выполнен этот запуск. Редактор CV не изменится"))
        self.tree.setAccessibleName(self.toggle.text())
        self.tree.setHeaderLabels([translate("AgentRunDetails", "Шаг и параметр"),
                                   translate("AgentRunDetails", "Значение"),
                                   translate("AgentRunDetails", "Сейчас в редакторе")])
        self.show()

    def read_again(self) -> None:
        """The run came to its end while its settings were open."""
        self.tree.clear()
        self._unfold(self.toggle.isChecked())

    def close_run(self) -> None:
        self._read = self._compare = self._record = None
        self.tree.clear()
        self.note.clear()
        self.comparison.clear()
        self.toggle.setChecked(False)
        self._unfold(False)
        self.hide()

    @Slot(bool)
    def _unfold(self, opened: bool) -> None:
        self.toggle.setArrowType(Qt.ArrowType.DownArrow if opened else Qt.ArrowType.RightArrow)
        if opened and self._read is not None and not self.tree.topLevelItemCount():
            self._fill(*self._read())
        self.tree.setVisible(opened and self.tree.topLevelItemCount() > 0)
        self.note.setVisible(opened and bool(self.note.text()))
        self.compare_again()

    @Slot()
    def compare_again(self) -> None:
        """The editor changed. The rows of the run stay as they are, with their folding, selection and focus."""
        opened = self.toggle.isChecked() and self._record is not None and self._compare is not None
        now, summary = self._compare() if opened else (None, "")
        changes = run_changes(self._record, now) if now is not None else RunChanges({}, {}, summary)
        self.tree.show_changes(changes)
        self.comparison.setText(changes.summary)
        self.comparison.setVisible(bool(changes.summary))

    def _fill(self, record: Mapping | None, reason: str) -> None:
        self.tree.clear()
        self.note.setText(reason)
        self._record = record
        if record is None:
            return
        notes = [(record["error"] or {}).get("message", "")]
        if not (record["recipe"] or {}).get("complete", True):
            notes.append(translate("AgentRunDetails", "Длинные значения сокращены или не вошли в журнал."))
        self.note.setText("\n".join(filter(None, notes)))
        for row in run_rows(record, self._method):
            step = self.tree.add_row(self.tree.invisibleRootItem(), row.key, row.title, row.state)
            font = step.font(0)
            font.setBold(row.trouble)
            for column in (0, 1):
                step.setFont(column, font)
            for key, name, value in row.params:
                self.tree.add_row(step, key, name, value)
        self.tree.expandAll()


class _RunTree(QTreeWidget):
    """Nothing here is edited, and the picture above keeps most of the window."""

    def __init__(self, parent: QWidget) -> None:
        super().__init__(parent)
        self.setColumnCount(3)
        self.setColumnHidden(_NOW, True)
        self.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.setUniformRowHeights(True)
        self.header().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.header().setStretchLastSection(False)
        for column in (1, _NOW):
            self.header().setSectionResizeMode(column, QHeaderView.ResizeMode.Stretch)

    def add_row(self, parent: QTreeWidgetItem, key: str, name: str, value: str) -> QTreeWidgetItem:
        item = QTreeWidgetItem(parent, [name, value])
        item.setData(0, _KEY, key)
        item.setToolTip(1, value)
        return item

    def show_changes(self, changes: RunChanges) -> None:
        self.setColumnHidden(_NOW, not changes.cells)
        root = self.invisibleRootItem()
        steps = self._show_level(root, {key: (key, "") for key, name in changes.cells if not name}, changes)
        for key, step in steps.items():
            self._show_level(step, {name: (key, name) for owner, name in changes.cells if owner == key and name},
                             changes)

    def _show_level(self, parent: QTreeWidgetItem, cells: Mapping[str, tuple[str, str]],
                    changes: RunChanges) -> dict[str, QTreeWidgetItem]:
        """Rows that the run did not have come and go, the rest only change their last column."""
        rows = {}
        for item in [parent.child(index) for index in range(parent.childCount())]:
            key = item.data(0, _KEY)
            if item.data(0, _ADDED) and cells.get(key) not in changes.added:
                parent.removeChild(item)
                continue
            rows[key] = item
        for key, cell in cells.items():
            if key not in rows:
                rows[key] = self.add_row(parent, key, changes.added[cell], "")
                rows[key].setData(0, _ADDED, True)
                if parent.data(0, _ADDED):
                    parent.setExpanded(True)
        for key, item in rows.items():
            text = changes.cells.get(cells.get(key), "")
            item.setText(_NOW, text)
            item.setToolTip(_NOW, text)
        return rows

    def sizeHint(self) -> QSize:
        return QSize(super().sizeHint().width(), self.header().sizeHint().height() + 7 * self.sizeHintForRow(0))


__all__ = ["AgentRunDetails", "run_changes", "run_rows"]
