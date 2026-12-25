"""Explicit static Learning UI bindings; data and editor contents stay with owners."""
from PySide6.QtCore import QCoreApplication, QEvent, QObject, QSignalBlocker, Signal
from shiboken6 import isValid
from ui_common.compact_icons import set_compact_icon


class UiTranslations(QObject):
    retranslated = Signal()

    def __init__(self, owner, context):
        super().__init__(owner)
        self.context = context
        self.bindings = []
        self.compact_bindings = []
        owner.installEventFilter(self)

    def bind(self, target, property_name, source, *, index=None):
        if target is None:
            raise RuntimeError("A static Learning translation requires its UI target")
        if property_name not in {"text", "title", "toolTip", "accessibleName", "placeholderText", "itemText", "tabText"}:
            raise ValueError("Unsupported static Learning translation property")
        value = (target.itemText(index) if property_name == "itemText" else
                 target.tabText(index) if property_name == "tabText" else target.property(property_name))
        self.bindings.append([target, property_name, source, index, value])

    def bind_compact(self, target, source, *, glyph, tooltip_source=None):
        self.compact_bindings.append((target, source, glyph, tooltip_source))
        self._translate_compact(target, source, glyph, tooltip_source)

    def _translate_compact(self, target, source, glyph, tooltip_source):
        set_compact_icon(
            target, QCoreApplication.translate(self.context, source), glyph=glyph,
            tooltip=(QCoreApplication.translate(self.context, tooltip_source)
                     if tooltip_source else None),
        )

    def eventFilter(self, watched, event):
        if event.type() == QEvent.Type.LanguageChange:
            for binding in self.bindings:
                target, property_name, source, index, previous = binding
                if not isValid(target):
                    continue
                current = (target.itemText(index) if property_name == "itemText" else
                           target.tabText(index) if property_name == "tabText" else target.property(property_name))
                if current != previous:
                    continue
                text = QCoreApplication.translate(self.context, source)
                with QSignalBlocker(target):
                    if property_name == "itemText":
                        target.setItemText(index, text)
                    elif property_name == "tabText":
                        target.setTabText(index, text)
                    else:
                        target.setProperty(property_name, text)
                binding[4] = text
            for binding in self.compact_bindings:
                if isValid(binding[0]):
                    self._translate_compact(*binding)
            self.retranslated.emit()
        return False
