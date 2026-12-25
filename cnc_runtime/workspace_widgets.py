"""Sizing for the daily inspector; no process or machining state lives here."""
from PySide6 import QtCore, QtWidgets as W
from shiboken6 import isValid


class ActionButton(W.QPushButton):
    """A command occupies its content width, including after a font/language change."""
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self.setSizePolicy(W.QSizePolicy.Fixed, W.QSizePolicy.Fixed)


class TextBindings(QtCore.QObject):
    """Refresh composed controls without rebuilding the active process window."""
    def __init__(self, owner):
        super().__init__(owner)
        self.callbacks=[]
        self.owner=owner
        owner._cnc_text_bindings=self
        owner.installEventFilter(self)

    def add(self, callback):
        self.callbacks.append(callback)
        callback()

    def bind(self, target, property_name, source, *, context=None, index=None):
        """Bind a finite source to one static property, preserving live values."""
        context = context or self.parent().metaObject().className()
        def current():
            if property_name == "itemText":
                return target.itemText(index)
            if property_name == "tabText":
                return target.tabText(index)
            return target.property(property_name)
        previous = [current()]
        def update():
            if not isValid(target):
                return
            if current() != previous[0]:
                return
            text = QtCore.QCoreApplication.translate(context, source)
            blocker = QtCore.QSignalBlocker(target)
            if property_name == "itemText":
                target.setItemText(index, text)
            elif property_name == "tabText":
                target.setTabText(index, text)
            else:
                target.setProperty(property_name, text)
            previous[0] = text
            del blocker
        self.add(update)

    def capture_static(self, root=None, *, context=None):
        """Register built static controls from this owner's finite source list.

        Only exact declared source labels are eligible. Data cells, edit text,
        dynamic tree nodes, diagnostic labels and nested binding owners are not
        inspected. Capture runs once after construction; language changes use
        the explicit property bindings, without rescanning or rebuilding UI.
        """
        from .ui_sources import SOURCES
        from .diagnostic_presentation import DiagnosticLabel
        context = context or type(self.owner).__name__
        root = root or self.owner
        sources = SOURCES.get(context, ())
        originals = {QtCore.QCoreApplication.translate(context, source): source for source in sources}
        originals.update({source: source for source in sources})
        for target in [root, *root.findChildren(W.QWidget)]:
            ancestor = target
            nested = False
            while ancestor is not None and ancestor is not self.owner:
                bindings = getattr(ancestor, "_cnc_text_bindings", None)
                if bindings is not None and bindings is not self:
                    nested = True
                    break
                ancestor = ancestor.parentWidget()
            if nested:
                continue
            properties = ["toolTip", "accessibleName"]
            if isinstance(target, (W.QAbstractButton, W.QLabel)) and not isinstance(target, DiagnosticLabel):
                properties.append("text")
            if isinstance(target, W.QGroupBox):
                properties.append("title")
            if target.isWindow():
                properties.append("windowTitle")
            if isinstance(target, (W.QSpinBox, W.QDoubleSpinBox)):
                properties.extend(("prefix", "suffix"))
            for prop in properties:
                value = target.property(prop)
                if value in originals:
                    self.bind(target, prop, originals[value], context=context)
            if isinstance(target, W.QComboBox):
                mirrored_tooltip = bool(target.currentText()) and target.toolTip() == target.currentText()
                for index in range(target.count()):
                    if target.itemText(index) in originals:
                        self.bind(target, "itemText", originals[target.itemText(index)], context=context, index=index)
                if mirrored_tooltip:
                    self.add(lambda combo=target:combo.setToolTip(combo.currentText()))
            if isinstance(target, W.QTabWidget):
                for index in range(target.count()):
                    if target.tabText(index) in originals:
                        self.bind(target, "tabText", originals[target.tabText(index)], context=context, index=index)
            if isinstance(target, W.QTableWidget):
                for index in range(target.columnCount()):
                    item = target.horizontalHeaderItem(index)
                    if item is not None and item.text() in originals:
                        source = originals[item.text()]
                        self.add(lambda table=target, col=index, text=source:
                            table.horizontalHeaderItem(col).setText(QtCore.QCoreApplication.translate(context, text)))
            if isinstance(target, W.QTreeWidget):
                for index in range(target.columnCount()):
                    source = originals.get(target.headerItem().text(index))
                    if source is not None:
                        self.add(lambda tree=target, col=index, text=source:
                            tree.headerItem().setText(col, QtCore.QCoreApplication.translate(context, text)))

    def eventFilter(self, obj, event):
        if event.type()==QtCore.QEvent.LanguageChange:
            for callback in self.callbacks:callback()
        return False


def compact_choice(combo, characters=20):
    """Keep the closed field compact; its popup still shows full option names."""
    combo.setSizeAdjustPolicy(W.QComboBox.AdjustToMinimumContentsLengthWithIcon)
    combo.setMinimumContentsLength(characters)
    combo.setToolTip(combo.currentText())
    combo.currentTextChanged.connect(combo.setToolTip)


def set_choice_enabled(combo, row, enabled):
    """Switch one row through the model, never through ``model().item()``.

    PySide keeps the wrapper of a native row registered after Qt deletes it; the
    next Qt object at that address then reaches Python with the row's type.
    """
    model = combo.model()
    index = model.index(row, combo.modelColumn(), combo.rootModelIndex())
    flags = model.flags(index)
    wanted = flags | QtCore.Qt.ItemFlag.ItemIsEnabled if enabled else flags & ~QtCore.Qt.ItemFlag.ItemIsEnabled
    if wanted != flags:
        # QStandardItem stores its flags as the data of this role.
        model.setData(index, wanted.value, QtCore.Qt.ItemDataRole.UserRole - 1)


class InspectorForm(W.QScrollArea):
    """Scroll long forms vertically without donating their height to the window."""
    def __init__(self, content, parent=None):
        super().__init__(parent)
        self.setFrameShape(W.QFrame.NoFrame)
        self.setWidgetResizable(True)
        self.setWidget(content)
        self.setObjectName(content.objectName() + "Scroll")

    def minimumSizeHint(self):
        # Preserve the actual form minimum. Six text rows remain usable when
        # the application is small; the remaining fields are reached by scroll.
        width = self.widget().minimumSizeHint().width()
        width += self.style().pixelMetric(W.QStyle.PM_ScrollBarExtent)
        return QtCore.QSize(width, self.fontMetrics().height() * 6)

    def sizeHint(self):
        return self.minimumSizeHint()


def action_row(parent, *buttons):
    row = W.QHBoxLayout()
    for button in buttons:
        button.setSizePolicy(W.QSizePolicy.Fixed, W.QSizePolicy.Fixed)
        row.addWidget(button)
    row.addStretch()
    parent.addLayout(row)
    return row
