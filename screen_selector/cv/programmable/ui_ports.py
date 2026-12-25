"""Typed port-matrix editor for programmable CV operation contracts."""

from __future__ import annotations

from PySide6.QtCore import QCoreApplication, Signal
from PySide6.QtWidgets import QCheckBox, QGridLayout, QLabel, QLineEdit, QWidget


class ContractPortMatrix(QWidget):
    """Edits a fixed set of kinds while preserving each enabled port key."""

    changed = Signal()

    def __init__(self, *, title: str, kinds: tuple[str, ...], inputs: bool, parent=None) -> None:
        super().__init__(parent)
        self._title = title
        self._kinds = tuple(kinds)
        self._inputs = bool(inputs)
        self._headers: list[QLabel] = []
        self._rows: dict[str, tuple] = {}
        grid = QGridLayout(self)
        grid.setContentsMargins(0, 0, 0, 0)
        self._headers = [QLabel(self), QLabel(self)]
        grid.addWidget(self._headers[0], 0, 0)
        grid.addWidget(self._headers[1], 0, 1)
        if self._inputs:
            self._headers.append(QLabel(self))
            grid.addWidget(self._headers[2], 0, 2)
        for number, kind in enumerate(self._kinds, 1):
            enabled = QCheckBox(self)
            enabled.setObjectName(f"cvProgrammable{'Input' if inputs else 'Output'}_{kind}")
            key = QLineEdit(kind, self)
            key.setObjectName(f"cvProgrammable{'Input' if inputs else 'Output'}Key_{kind}")
            grid.addWidget(enabled, number, 0)
            grid.addWidget(key, number, 1)
            if self._inputs:
                optional = QCheckBox(self)
                optional.setObjectName(f"cvProgrammableInputOptional_{kind}")
                grid.addWidget(optional, number, 2)
                controls = (enabled, key, optional)
            else:
                controls = (enabled, key)
            self._rows[kind] = controls
            for control in controls:
                signal = getattr(control, "textChanged", None) or getattr(control, "toggled", None)
                if signal is not None:
                    signal.connect(self.changed)
        self.retranslate_ui()

    @property
    def rows(self) -> dict[str, tuple]:
        """Stable test/automation handles; contract state remains in the owner."""
        return self._rows

    def set_ports(self, ports: list[dict]) -> None:
        by_kind = {str(port.get("kind") or ""): dict(port) for port in ports}
        for kind, row in self._rows.items():
            port = by_kind.get(kind, {})
            for control in row:
                control.blockSignals(True)
            row[0].setChecked(bool(port))
            row[1].setText(str(port.get("key") or kind))
            if self._inputs:
                row[2].setChecked(bool(port.get("optional", False)))
            for control in row:
                control.blockSignals(False)

    def ports(self) -> list[dict]:
        result = []
        for kind, row in self._rows.items():
            if row[0].isChecked():
                result.append({
                    "key": row[1].text().strip(),
                    "kind": kind,
                    "optional": row[2].isChecked() if self._inputs else False,
                })
        return result

    def retranslate_ui(self) -> None:
        self._headers[0].setText(self.tr("Входы") if self._inputs else self.tr("Выходы"))
        self._headers[1].setText(self.tr("Имя"))
        if self._inputs:
            self._headers[2].setText(self.tr("Необязательный"))
        for kind, row in self._rows.items():
            row[0].setText(_kind_label(self, kind))


def _kind_label(owner: QWidget, kind: str) -> str:
    labels = {
        "image": QCoreApplication.translate("ContractPortMatrix", "Image"), "mask": QCoreApplication.translate("ContractPortMatrix", "Mask"),
        "contours": QCoreApplication.translate("ContractPortMatrix", "Contours"), "detections": QCoreApplication.translate("ContractPortMatrix", "Detections"),
        "values": QCoreApplication.translate("ContractPortMatrix", "Данные"), "elements": QCoreApplication.translate("ContractPortMatrix", "Elements"), "text": QCoreApplication.translate("ContractPortMatrix", "Text"),
    }
    return labels[kind]
