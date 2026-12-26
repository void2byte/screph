"""Typed port-matrix editor for programmable CV operation contracts."""

from __future__ import annotations

from dataclasses import dataclass
from functools import partial

from PySide6.QtCore import QCoreApplication, QSignalBlocker, Signal
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QLineEdit, QToolButton, QWidget


@dataclass
class _PortRow:
    kind: str
    enabled: QCheckBox
    key: QLineEdit
    optional: QCheckBox | None
    multiple: QCheckBox | None
    action: QToolButton

    def controls(self) -> tuple:
        return tuple(w for w in (self.enabled, self.key, self.optional, self.multiple, self.action) if w is not None)


class ContractPortMatrix(QWidget):
    """Keep row identities independent from editable port keys."""

    changed = Signal()

    def __init__(self, *, kinds: tuple[str, ...], inputs: bool,
                 allow_lists: bool = False, parent=None) -> None:
        super().__init__(parent)
        self._kinds = tuple(kinds)
        self._inputs = inputs
        self._allow_lists = inputs and allow_lists
        self._rows: dict[str, _PortRow] = {}
        self._grid = QGridLayout(self)
        self._grid.setContentsMargins(0, 0, 0, 0)
        self._headers = [QLabel(self), QLabel(self)]
        if self._inputs:
            self._headers.append(QLabel(self))
            if self._allow_lists:
                self._headers.append(QLabel("×N", self))
        for column, header in enumerate(self._headers):
            self._grid.addWidget(header, 0, column)
        self.set_ports([])

    def _create_row(self, kind: str, ident: str) -> _PortRow:
        prefix = "cvProgrammableInput" if self._inputs else "cvProgrammableOutput"
        enabled = QCheckBox(self)
        enabled.setObjectName(f"{prefix}_{ident}")
        enabled.toggled.connect(self.changed)
        key = QLineEdit(kind, self)
        key.setObjectName(f"{prefix}Key_{ident}")
        key.textChanged.connect(self.changed)
        optional = None
        if self._inputs:
            optional = QCheckBox(self)
            optional.setObjectName(f"{prefix}Optional_{ident}")
            optional.toggled.connect(self.changed)
        multiple = None
        if self._allow_lists:
            multiple = QCheckBox(self)
            multiple.setObjectName(f"{prefix}Multiple_{ident}")
            multiple.toggled.connect(self.changed)
        action = QToolButton(self)
        if ident == kind:
            action.setText("+")
            action.setObjectName(f"{prefix}Add_{ident}")
            action.setEnabled(False)
            enabled.toggled.connect(action.setEnabled)
            action.clicked.connect(partial(self._add, kind))
        else:
            action.setText("−")
            action.setObjectName(f"{prefix}Remove_{ident}")
            action.clicked.connect(partial(self._remove, ident))
        return _PortRow(kind, enabled, key, optional, multiple, action)

    def _layout_rows(self) -> None:
        for number, row in enumerate(self._rows.values(), 1):
            for column, control in enumerate(row.controls()):
                self._grid.addWidget(control, number, column)
        self.retranslate_ui()

    def _add(self, kind: str) -> None:
        used = {row.key.text().strip() for row in self._rows.values()}
        index = 2
        while f"{kind}_{index}" in self._rows or f"{kind}_{index}" in used:
            index += 1
        ident = f"{kind}_{index}"
        row = self._create_row(kind, ident)
        with QSignalBlocker(self):
            row.key.setText(ident)
            row.enabled.setChecked(True)
        self._rows[ident] = row
        self._layout_rows()
        row.key.setFocus()
        row.key.selectAll()
        self.changed.emit()

    def _discard_row(self, ident: str) -> None:
        for control in self._rows.pop(ident).controls():
            self._grid.removeWidget(control)
            control.setObjectName("")
            control.hide()
            control.deleteLater()

    def _remove(self, ident: str) -> None:
        self._discard_row(ident)
        self._layout_rows()
        self.changed.emit()

    @property
    def rows(self) -> dict[str, tuple]:
        """Stable test/automation handles; contract state remains in the owner."""
        return {ident: row.controls() for ident, row in self._rows.items()}

    def set_ports(self, ports: list[dict]) -> None:
        # Keep the declared order across edits, including interleaved kinds.
        declarations = {}
        counts = dict.fromkeys(self._kinds, 0)
        for port in ports:
            kind = str(port.get("kind") or "")
            if kind not in counts:
                continue
            counts[kind] += 1
            ident = f"{kind}_{counts[kind]}" if counts[kind] > 1 else kind
            declarations[ident] = (kind, port)
        for kind in self._kinds:
            declarations.setdefault(kind, (kind, {}))
        for ident in self._rows.keys() - declarations.keys():
            self._discard_row(ident)
        rows = {}
        with QSignalBlocker(self):
            for ident, (kind, port) in declarations.items():
                row = self._rows.get(ident) or self._create_row(kind, ident)
                row.enabled.setChecked(bool(port))
                row.key.setText(str(port.get("key") or kind))
                if row.optional is not None:
                    row.optional.setChecked(bool(port.get("optional", False)))
                if row.multiple is not None:
                    row.multiple.setChecked(bool(port.get("multi_input", False)))
                rows[ident] = row
        self._rows = rows
        self._layout_rows()

    def ports(self) -> list[dict]:
        result = []
        for row in self._rows.values():
            if row.enabled.isChecked():
                port = {
                    "key": row.key.text().strip(),
                    "kind": row.kind,
                    "optional": row.optional.isChecked() if row.optional is not None else False,
                }
                if row.multiple is not None and row.multiple.isChecked():
                    port["multi_input"] = True
                result.append(port)
        return result

    def retranslate_ui(self) -> None:
        self._headers[0].setText(self.tr("Входы") if self._inputs else self.tr("Выходы"))
        self._headers[1].setText(self.tr("Имя"))
        if self._inputs:
            self._headers[2].setText(self.tr("Необязательный"))
        for ident, row in self._rows.items():
            label = _kind_label(self, row.kind)
            row.enabled.setText(label)
            if row.multiple is not None:
                hint = self.tr("Передать данные нескольких связей списком через один вход")
                row.multiple.setToolTip(hint)
                row.multiple.setAccessibleName(hint)
            if ident == row.kind:
                hint = self.tr("Добавить вход типа {kind} в графе") if self._inputs else self.tr("Добавить выход типа {kind} в графе")
            else:
                hint = self.tr("Удалить вход типа {kind}") if self._inputs else self.tr("Удалить выход типа {kind}")
            row.action.setToolTip(hint.format(kind=label))
            row.action.setAccessibleName(row.action.toolTip())


def _kind_label(owner: QWidget, kind: str) -> str:
    labels = {
        "image": QCoreApplication.translate("ContractPortMatrix", "Image"), "mask": QCoreApplication.translate("ContractPortMatrix", "Mask"),
        "contours": QCoreApplication.translate("ContractPortMatrix", "Contours"), "detections": QCoreApplication.translate("ContractPortMatrix", "Detections"),
        "values": QCoreApplication.translate("ContractPortMatrix", "Данные"), "elements": QCoreApplication.translate("ContractPortMatrix", "Elements"), "text": QCoreApplication.translate("ContractPortMatrix", "Text"),
    }
    return labels[kind]
