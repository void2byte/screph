"""Explicit public-widget adapters; never serialize arbitrary QObject properties."""
from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QFontMetrics, QPalette, QTextDocument
from PySide6 import QtWidgets as W


def number(value):
    return value.value if hasattr(value, "value") else int(value)


def plain_text(value: str) -> str:
    document = QTextDocument()
    document.setHtml(value)
    return document.toPlainText()


def appearance(widget):
    font, palette = widget.font(), widget.palette()
    group = QPalette.ColorGroup.Active if widget.isEnabled() else QPalette.ColorGroup.Disabled
    roles = {"window": "Window", "text": "WindowText", "base": "Base", "inputText": "Text",
             "button": "Button", "buttonText": "ButtonText", "highlight": "Highlight",
             "highlightText": "HighlightedText", "placeholder": "PlaceholderText", "border": "Mid"}
    return {
        "font": {"family": font.family(), "pixels": font.pixelSize() if font.pixelSize() > 0 else
                 round(font.pointSizeF() * widget.logicalDpiY() / 72, 3),
                 "weight": font.weight(), "italic": font.italic(), "lineHeight": QFontMetrics(font).height()},
        "colors": {key: palette.color(group, getattr(QPalette.ColorRole, role)).name()
                   for key, role in roles.items()},
    }


def leaf(widget, exporter, path):
    """Return kind/properties, or None for a container/custom control."""
    if isinstance(widget, W.QLabel):
        pixmap = widget.pixmap()
        if pixmap is not None and not pixmap.isNull():
            return "image", {"asset": exporter.image(pixmap.toImage()), "text": widget.accessibleName()}
        text = widget.text()
        rich = widget.textFormat() == Qt.TextFormat.RichText or (
            widget.textFormat() == Qt.TextFormat.AutoText and "<" in text and ">" in text)
        return "label", {"text": plain_text(text) if rich else text, "wordWrap": widget.wordWrap(),
                         "alignment": number(widget.alignment())}
    if isinstance(widget, W.QCheckBox):
        return "check", {"text": widget.text(), "checked": widget.isChecked(),
                         "checkState": number(widget.checkState()), "tristate": widget.isTristate()}
    if isinstance(widget, W.QRadioButton):
        group = widget.group()
        group_id = exporter.identity(group, path + "/radio-group") if group else exporter.identity(widget.parentWidget(), path + "/parent")
        return "radio", {"text": widget.text(), "checked": widget.isChecked(), "group": group_id}
    if isinstance(widget, W.QAbstractButton):
        icon = widget.icon()
        props = {"text": widget.text(), "checkable": widget.isCheckable(), "checked": widget.isChecked()}
        group = widget.group()
        if group is not None:
            props.update(group=exporter.identity(group, path + "/button-group"), exclusive=group.exclusive())
        elif widget.autoExclusive():
            props.update(group=exporter.identity(widget.parentWidget(), path + "/parent"), exclusive=True)
        if not icon.isNull():
            props["icon"] = exporter.image(icon.pixmap(widget.iconSize()).toImage())
        return "button", props
    if isinstance(widget, W.QComboBox):
        model = widget.model()
        if widget.count() > exporter.max_items:
            raise ValueError(f"{path}: combo exceeds {exporter.max_items} items")
        items = []
        for index in range(widget.count()):
            item = model.index(index, widget.modelColumn(), widget.rootModelIndex())
            items.append({"text": widget.itemText(index),
                          "enabled": bool(model.flags(item) & Qt.ItemFlag.ItemIsEnabled)})
        return "combo", {"items": items, "index": widget.currentIndex(), "editable": widget.isEditable(),
                         "text": widget.currentText(), "maxVisibleItems": widget.maxVisibleItems()}
    if isinstance(widget, (W.QSpinBox, W.QDoubleSpinBox)):
        return "spin", {"value": widget.value(), "minimum": widget.minimum(), "maximum": widget.maximum(),
                        "step": widget.singleStep(), "decimals": widget.decimals() if isinstance(widget, W.QDoubleSpinBox) else 0,
                        "prefix": widget.prefix(), "suffix": widget.suffix(), "readOnly": widget.isReadOnly(),
                        "wrapping": widget.wrapping(), "specialValueText": widget.specialValueText()}
    if isinstance(widget, W.QSlider):
        return "slider", {"value": widget.value(), "minimum": widget.minimum(), "maximum": widget.maximum(),
                          "step": widget.singleStep(), "pageStep": widget.pageStep(),
                          "orientation": "horizontal" if widget.orientation() == Qt.Orientation.Horizontal else "vertical",
                          "inverted": widget.invertedAppearance()}
    if isinstance(widget, W.QLineEdit):
        secret = widget.echoMode() != W.QLineEdit.EchoMode.Normal
        if secret:
            exporter.diagnostic(path, "redacted", "Password/NoEcho field omitted")
        return "line", {"text": "" if secret else widget.text(), "readOnly": widget.isReadOnly() or secret,
                        "password": secret, "placeholder": "" if secret else widget.placeholderText(),
                        "maxLength": widget.maxLength(), "alignment": number(widget.alignment())}
    if isinstance(widget, (W.QTextEdit, W.QPlainTextEdit)):
        return "text", {"text": widget.toPlainText(), "readOnly": widget.isReadOnly(),
                        "placeholder": widget.placeholderText()}
    if isinstance(widget, W.QProgressBar):
        return "progress", {"value": widget.value(), "minimum": widget.minimum(), "maximum": widget.maximum(),
                            "text": widget.text(), "textVisible": widget.isTextVisible()}
    if isinstance(widget, W.QListWidget):
        if widget.count() > exporter.max_items:
            raise ValueError(f"{path}: list exceeds {exporter.max_items} rows")
        rows = []
        for index in range(widget.count()):
            item = widget.item(index)
            cell = {"text": item.text()}
            if item.flags() & Qt.ItemFlag.ItemIsUserCheckable:
                cell["checkState"] = number(item.checkState())
            rows.append({"cells": [cell], "selected": item.isSelected(), "children": []})
        exporter.diagnostic(path, "read-only-model", "Item data is exported; model actions need an adapter")
        return "items", {"rows": rows, "columns": 1, "headers": [], "tree": False}
    if isinstance(widget, W.QAbstractItemView):
        model = widget.model()
        if model is None:
            return "items", {"rows": [], "headers": [], "columns": 0}
        rows_seen = [0]

        def rows(parent):
            result = []
            for row in range(model.rowCount(parent)):
                rows_seen[0] += 1
                if rows_seen[0] > exporter.max_items:
                    raise ValueError(f"{path}: item view exceeds {exporter.max_items} rows")
                cells = []
                for column in range(model.columnCount(parent)):
                    index = model.index(row, column, parent)
                    text = model.data(index, Qt.ItemDataRole.DisplayRole)
                    state = model.data(index, Qt.ItemDataRole.CheckStateRole)
                    cell = {"text": str(text) if text is not None else ""}
                    if state is not None:
                        cell["checkState"] = number(state)
                    cells.append(cell)
                first = model.index(row, 0, parent)
                record = {"cells": cells, "selected": widget.selectionModel().isSelected(first), "children": rows(first)}
                if isinstance(widget, W.QTreeView):
                    record["expanded"] = widget.isExpanded(first)
                result.append(record)
            return result

        parent = widget.rootIndex()
        columns = model.columnCount(parent)
        if columns > 100:
            raise ValueError(f"{path}: too many model columns")
        exporter.diagnostic(path, "read-only-model", "Item data is exported; model actions need an adapter")
        return "items", {"rows": rows(parent), "columns": columns,
                         "headers": [str(model.headerData(c, Qt.Orientation.Horizontal) or "") for c in range(columns)],
                         "tree": isinstance(widget, W.QTreeView)}
    return None
