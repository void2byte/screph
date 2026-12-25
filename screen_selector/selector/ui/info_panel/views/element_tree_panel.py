"""Tree toolbar and transient search state, independent of inspector selection."""

from PySide6.QtCore import QCoreApplication, QEvent, Qt
from PySide6.QtGui import QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QHBoxLayout, QLabel, QLineEdit, QSizePolicy, QStyle, QToolButton,
    QVBoxLayout, QWidget,
)

from ui_common.assets import load_icon
from .element_tree_widget import ElementTreeWidget


class ElementTreePanel(QWidget):
    def __init__(self, tree: ElementTreeWidget, parent=None):
        super().__init__(parent)
        self.tree = tree
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(0)

        toolbar = QWidget(self)
        toolbar_layout = QHBoxLayout(toolbar)
        toolbar_layout.setContentsMargins(6, 4, 6, 2)
        toolbar_layout.setSpacing(4)
        self.status_label = QLabel(toolbar)
        self.status_label.setObjectName("InfoPanelTreeFilterStatus")
        self.status_label.setWordWrap(True)
        toolbar_layout.addWidget(self.status_label, 1)

        self.search_edit = QLineEdit(self)
        self.search_edit.setObjectName("InfoPanelTreeSearch")
        self.search_edit.setClearButtonEnabled(True)
        self.search_edit.textChanged.connect(tree.set_filter_text)
        self.search_edit.returnPressed.connect(tree.setFocus)
        self.search_edit.hide()

        self.search_button = QToolButton(toolbar)
        self.search_button.setObjectName("InfoPanelTreeSearchToggle")
        self.search_button.setIcon(load_icon("magnifier_tool.svg"))
        self.search_button.setAutoRaise(True)
        self.search_button.setCheckable(True)
        self.search_button.toggled.connect(self._set_search_visible)
        toolbar_layout.addWidget(self.search_button)
        self.expand_button = QToolButton(toolbar)
        self.expand_button.setObjectName("InfoPanelTreeExpand")
        self.collapse_button = QToolButton(toolbar)
        self.collapse_button.setObjectName("InfoPanelTreeCollapse")
        for button, icon, callback in (
            (self.expand_button, QStyle.StandardPixmap.SP_ArrowDown, tree.expandAll),
            (self.collapse_button, QStyle.StandardPixmap.SP_ArrowRight, tree.collapseAll),
        ):
            button.setIcon(self.style().standardIcon(icon))
            button.setAutoRaise(True)
            button.clicked.connect(callback)
            toolbar_layout.addWidget(button)

        self.search_shortcut = QShortcut(QKeySequence.StandardKey.Find, self)
        self.search_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.search_shortcut.activated.connect(self.focus_search)
        self.close_shortcut = QShortcut(QKeySequence(Qt.Key.Key_Escape), self)
        self.close_shortcut.setContext(Qt.ShortcutContext.WidgetWithChildrenShortcut)
        self.close_shortcut.setEnabled(False)
        self.close_shortcut.activated.connect(self.clear_search)
        tree.filter_counts_changed.connect(self._update_status)
        layout.addWidget(toolbar)
        layout.addWidget(self.search_edit)
        layout.addWidget(tree)
        self.retranslate_ui()

    def focus_search(self) -> None:
        self.search_button.setChecked(True)
        self.search_edit.setFocus(Qt.FocusReason.ShortcutFocusReason)
        self.search_edit.selectAll()

    def clear_search(self) -> None:
        self.search_button.setChecked(False)
        self.search_edit.clear()

    def _set_search_visible(self, visible: bool) -> None:
        restore_tree_focus = self.search_edit.hasFocus() or self.search_button.hasFocus()
        self.search_edit.setVisible(visible)
        self.close_shortcut.setEnabled(visible)
        if visible:
            self.search_edit.setFocus(Qt.FocusReason.OtherFocusReason)
            self.search_edit.selectAll()
        else:
            self.search_edit.clear()
            if restore_tree_focus:
                self.tree.setFocus(Qt.FocusReason.OtherFocusReason)

    def _update_status(self, matched: int, total: int) -> None:
        if self.search_edit.text().strip():
            text = QCoreApplication.translate("MainInfoPanelView", "Найдено: {matched} из {total}").format(matched=matched, total=total)
        elif total:
            text = QCoreApplication.translate("MainInfoPanelView", "Объектов: {total}").format(total=total)
        else:
            text = QCoreApplication.translate("MainInfoPanelView", "Создайте область на Canvas, чтобы увидеть её в дереве.")
        self.status_label.setText(text)
        self.expand_button.setEnabled(total > 0)
        self.collapse_button.setEnabled(total > 0)

    def retranslate_ui(self) -> None:
        # Existing catalogs own these strings in the main view's context.
        self.tree.retranslate_ui()
        self.search_edit.setPlaceholderText(QCoreApplication.translate("MainInfoPanelView", "Найти по имени, аннотации или ID…"))
        search_name = QCoreApplication.translate("MainInfoPanelView", "Поиск в дереве элементов")
        self.search_edit.setAccessibleName(search_name)
        self.search_edit.setToolTip(QCoreApplication.translate("MainInfoPanelView", "Поиск в дереве элементов (Ctrl+F)"))
        self.search_button.setAccessibleName(search_name)
        self.search_button.setToolTip(QCoreApplication.translate("MainInfoPanelView", "Показать или закрыть поиск (Ctrl+F / Escape)"))
        for button, text in (
            (self.expand_button, QCoreApplication.translate("MainInfoPanelView", "Развернуть дерево")),
            (self.collapse_button, QCoreApplication.translate("MainInfoPanelView", "Свернуть дерево")),
        ):
            button.setToolTip(text)
            button.setAccessibleName(text)
        self._update_status(*self.tree.filter_counts())

    def changeEvent(self, event) -> None:
        super().changeEvent(event)
        if event.type() == QEvent.Type.LanguageChange:
            self.retranslate_ui()
