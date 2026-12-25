"""Translate a settled, live Qt widget tree into a bounded, inert web document.

Only explicit adapters read values. Python source, callable objects, arbitrary
properties and signal/slot implementations never enter the output.
"""
from __future__ import annotations

import hashlib
import inspect
import json
from pathlib import Path

from PySide6 import __version__ as pyside_version
from PySide6.QtCore import QBuffer, QIODevice, QPoint, QThread, Qt, qVersion
from PySide6 import QtWidgets as W

from .values import appearance, leaf, number

FORMAT = "screph.qt-web.v1"


def dimensions(size):
    return [size.width(), size.height()]


def margins(value):
    return [value.left(), value.top(), value.right(), value.bottom()]


class WidgetExporter:
    def __init__(self, directory: Path, *, source_root: Path | None = None, max_nodes=2000, max_items=500):
        self.directory = Path(directory)
        self.source_root = Path(source_root).resolve() if source_root else None
        self.max_nodes, self.max_items = max_nodes, max_items
        self._ids = {}
        self._visited = set()
        self._sources = {}
        self._root = None
        self._diagnostics = []
        self._assets = {}

    def identity(self, obj, path):
        return self._ids.setdefault(id(obj), path)

    def reference(self, widget):
        if id(widget) not in self._visited:
            raise ValueError("UI relation target was not exported")
        return self._ids[id(widget)]

    def diagnostic(self, path, code, message):
        self._diagnostics.append({"id": path, "code": code, "message": message})

    def image(self, image):
        buffer = QBuffer()
        buffer.open(QIODevice.OpenModeFlag.WriteOnly)
        if not image.save(buffer, "PNG"):
            raise RuntimeError("Could not encode a Qt image")
        data = bytes(buffer.data())
        digest = hashlib.sha256(data).hexdigest()
        name = f"images/{digest}.png"
        target = self.directory / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)
        self._assets[name] = {"path": name, "sha256": digest, "bytes": len(data)}
        return name

    def export(self, widget, *, scene_id, theme="light", language="ru"):
        app = W.QApplication.instance()
        if app is None or QThread.currentThread() != app.thread():
            raise RuntimeError("Widget export must run on the QApplication GUI thread")
        self._ids, self._visited, self._sources = {}, set(), {}
        self._diagnostics, self._assets, self._root = [], {}, widget
        widget.ensurePolished()
        root = self.widget(widget, "root")
        reference = self.image(widget.grab().toImage())
        return {"format": FORMAT, "scene": {"id": scene_id, "theme": theme, "language": language,
                "size": dimensions(widget.size()), "reference": reference}, "root": root,
                "runtime": {"qt": qVersion(), "pyside": pyside_version},
                "sources": list(self._sources.values()), "assets": list(self._assets.values()),
                "diagnostics": self._diagnostics}

    def write(self, widget, filename, **kwargs):
        if Path(filename).name != filename or not filename.endswith(".json"):
            raise ValueError("Expected a JSON filename inside the export directory")
        self.directory.mkdir(parents=True, exist_ok=True)
        document = self.export(widget, **kwargs)
        (self.directory / filename).write_text(json.dumps(document, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8")
        return document

    def widget(self, widget, path):
        if id(widget) in self._visited:
            raise ValueError(f"{path}: repeated widget in the public layout tree")
        self._visited.add(id(widget))
        if len(self._visited) > self.max_nodes:
            raise ValueError(f"Export exceeds {self.max_nodes} widgets")
        path = self.identity(widget, path)
        position = widget.mapTo(self._root, QPoint(0, 0))
        policy = widget.sizePolicy()
        content = widget.contentsRect()
        node = {"id": path, "class": type(widget).__name__, "objectName": widget.objectName(),
                "bounds": [position.x(), position.y(), widget.width(), widget.height()],
                "minimum": dimensions(widget.minimumSize()), "minimumHint": dimensions(widget.minimumSizeHint()),
                "maximum": dimensions(widget.maximumSize()), "hint": dimensions(widget.sizeHint()),
                "contentInsets": [content.x(), content.y(), widget.width() - content.right() - 1, widget.height() - content.bottom() - 1],
                "policy": {"horizontal": policy.horizontalPolicy().name, "vertical": policy.verticalPolicy().name,
                           "horizontalStretch": policy.horizontalStretch(), "verticalStretch": policy.verticalStretch(),
                           "retainHidden": policy.retainSizeWhenHidden(), "heightForWidth": widget.hasHeightForWidth()},
                "hidden": widget.isHidden(), "enabled": widget.isEnabled(),
                "accessibleName": widget.accessibleName(), "toolTip": widget.toolTip(), **appearance(widget)}
        self._source(type(widget))
        adapted = leaf(widget, self, path)
        if adapted:
            node["kind"], node["props"] = adapted
            return node
        node["props"] = {}
        if isinstance(widget, W.QScrollArea):
            node["kind"] = "scroll"
            node["props"] = {"resizable": widget.widgetResizable(),
                             "horizontalPolicy": widget.horizontalScrollBarPolicy().name,
                             "verticalPolicy": widget.verticalScrollBarPolicy().name,
                             "scroll": [widget.horizontalScrollBar().value(), widget.verticalScrollBar().value()],
                             "frameWidth": widget.frameWidth(),
                             "scrollbarExtent": widget.style().pixelMetric(W.QStyle.PixelMetric.PM_ScrollBarExtent, None, widget)}
            node["children"] = [self.widget(widget.widget(), path + "/content")] if widget.widget() else []
        elif isinstance(widget, W.QTabWidget):
            node["kind"] = "tabs"
            node["props"] = {"index": widget.currentIndex(), "position": widget.tabPosition().name,
                             "tabs": [{"text": widget.tabText(i), "enabled": widget.isTabEnabled(i),
                                       "visible": widget.isTabVisible(i)} for i in range(widget.count())]}
            node["children"] = [self.widget(widget.widget(i), f"{path}/tab-{i}") for i in range(widget.count())]
        elif isinstance(widget, W.QStackedWidget):
            node["kind"] = "stack"
            node["props"] = {"index": widget.currentIndex()}
            node["children"] = [self.widget(widget.widget(i), f"{path}/page-{i}") for i in range(widget.count())]
        elif isinstance(widget, W.QSplitter):
            node["kind"] = "splitter"
            node["props"] = {"orientation": "horizontal" if widget.orientation() == Qt.Orientation.Horizontal else "vertical",
                             "sizes": widget.sizes(), "handleWidth": widget.handleWidth(),
                             "collapsible": [widget.isCollapsible(i) for i in range(widget.count())]}
            node["children"] = [self.widget(widget.widget(i), f"{path}/pane-{i}") for i in range(widget.count())]
        else:
            layout = W.QWidget.layout(widget)  # BaseTab shadows layout() with its layout attribute.
            if isinstance(widget, W.QGroupBox):
                node["kind"] = "group"
                node["props"] = {"title": widget.title(), "checkable": widget.isCheckable(),
                                 "checked": widget.isChecked(), "flat": widget.isFlat()}
                option = W.QStyleOptionGroupBox()
                widget.initStyleOption(option)
                for name, subcontrol in (("titleRect", W.QStyle.SubControl.SC_GroupBoxLabel), ("frameRect", W.QStyle.SubControl.SC_GroupBoxFrame)):
                    rect = widget.style().subControlRect(W.QStyle.ComplexControl.CC_GroupBox, option, subcontrol, widget)
                    node["props"][name] = [rect.x(), rect.y(), rect.width(), rect.height()]
            elif layout is not None or type(widget) in (W.QWidget, W.QDialog, W.QFrame):
                node["kind"] = "container"
            else:
                node["kind"] = "unsupported"
                node["props"] = {"asset": self.image(widget.grab().toImage()), "text": widget.accessibleName() or type(widget).__name__}
                self.diagnostic(path, "unsupported-widget", type(widget).__name__)
            if layout is not None:
                node["layout"] = self.layout(layout, path + "/layout")
            elif node["kind"] == "container":
                direct = widget.findChildren(W.QWidget, options=Qt.FindChildOption.FindDirectChildrenOnly)
                node["children"] = [self.widget(child, f"{path}/child-{i}") for i, child in enumerate(direct) if not child.isWindow()]
                node["absoluteChildren"] = True
        return node

    def layout(self, layout, path):
        result = {"class": type(layout).__name__, "margins": margins(layout.contentsMargins()),
                  "spacing": layout.spacing(), "constraint": layout.sizeConstraint().name, "items": []}
        if isinstance(layout, W.QBoxLayout):
            result["kind"] = "box"
            result["direction"] = layout.direction().name
        elif isinstance(layout, W.QGridLayout):
            result.update(kind="grid", columns=layout.columnCount(), rows=layout.rowCount(),
                          horizontalSpacing=layout.horizontalSpacing(), verticalSpacing=layout.verticalSpacing(),
                          columnStretch=[layout.columnStretch(i) for i in range(layout.columnCount())],
                          rowStretch=[layout.rowStretch(i) for i in range(layout.rowCount())],
                          columnMinimum=[layout.columnMinimumWidth(i) for i in range(layout.columnCount())],
                          rowMinimum=[layout.rowMinimumHeight(i) for i in range(layout.rowCount())])
        elif isinstance(layout, W.QFormLayout):
            result.update(kind="form", horizontalSpacing=layout.horizontalSpacing(), verticalSpacing=layout.verticalSpacing(),
                          labelAlignment=number(layout.labelAlignment()), formAlignment=number(layout.formAlignment()),
                          fieldGrowth=layout.fieldGrowthPolicy().name, rowWrap=layout.rowWrapPolicy().name)
        else:
            raise ValueError(f"{path}: unsupported layout {type(layout).__name__}")
        for index in range(layout.count()):
            item = layout.itemAt(index)
            record = {"alignment": number(item.alignment()), "empty": item.isEmpty(),
                      "expanding": number(item.expandingDirections()),
                      "hint": dimensions(item.sizeHint()), "minimum": dimensions(item.minimumSize()),
                      "maximum": dimensions(item.maximumSize()),
                      "stretch": layout.stretch(index) if isinstance(layout, W.QBoxLayout) else 0}
            if isinstance(layout, W.QGridLayout):
                record["cell"] = list(layout.getItemPosition(index))
            if isinstance(layout, W.QFormLayout):
                row, role = layout.getItemPosition(index)
                record["cell"] = [row, 0 if role != W.QFormLayout.ItemRole.FieldRole else 1, 1,
                                  2 if role == W.QFormLayout.ItemRole.SpanningRole else 1]
            if item.widget() is not None:
                record["node"] = self.widget(item.widget(), f"{path}/{index}")
            elif item.layout() is not None:
                record["layout"] = self.layout(item.layout(), f"{path}/{index}")
            else:
                spacer = item.spacerItem()
                if spacer is not None:
                    record["spacer"] = {"hint": dimensions(spacer.sizeHint()),
                        "horizontal": spacer.sizePolicy().horizontalPolicy().name,
                        "vertical": spacer.sizePolicy().verticalPolicy().name}
                else:
                    raise ValueError(f"{path}/{index}: unknown layout item")
            result["items"].append(record)
        return result

    def _source(self, cls):
        if self.source_root is None:
            return
        try:
            source = Path(inspect.getfile(cls)).resolve()
        except (TypeError, OSError):
            return
        if source.is_relative_to(self.source_root) and source.suffix == ".py":
            name = source.relative_to(self.source_root).as_posix()
            if name not in self._sources:
                self._sources[name] = {"path": name, "sha256": hashlib.sha256(source.read_bytes()).hexdigest()}
