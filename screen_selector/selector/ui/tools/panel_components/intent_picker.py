"""Readable creation-intent rows with a separate shortcut column."""

from PySide6.QtCore import QCoreApplication, QSize, Qt
from PySide6.QtGui import QPalette
from PySide6.QtWidgets import QComboBox, QStyle, QStylePainter, QStyleOptionComboBox, QStyledItemDelegate, QStyleOptionViewItem

SHORTCUT_ROLE = Qt.ItemDataRole.UserRole + 1
COMPACT_LABEL_ROLE = Qt.ItemDataRole.UserRole + 2
GROUP_ROLE = Qt.ItemDataRole.UserRole + 3


def group_start(intent):
    return {"element": "objects", "dataset_area": "learning", "feature_pixel": "features"}.get(intent, "")


def group_label(group):
    return {
        "objects": QCoreApplication.translate("ToolsPanel", "Объекты и структура"),
        "learning": QCoreApplication.translate("ToolsPanel", "Данные для обучения"),
        "features": QCoreApplication.translate("ToolsPanel", "Признаки элемента"),
    }[group]


class CreationIntentCombo(QComboBox):
    """Short closed label; full names/headers in the popup and accessibility."""
    def paintEvent(self, event):
        option = QStyleOptionComboBox()
        self.initStyleOption(option)
        option.currentText = self.currentData(COMPACT_LABEL_ROLE) or option.currentText
        with QStylePainter(self) as painter:
            painter.drawComplexControl(QStyle.ComplexControl.CC_ComboBox, option)
            painter.drawControl(QStyle.ControlElement.CE_ComboBoxLabel, option)



class CreationIntentDelegate(QStyledItemDelegate):
    def sizeHint(self, option, index):
        hint = super().sizeHint(option, index)
        shortcut = index.data(SHORTCUT_ROLE) or ""
        return QSize(
            hint.width()
            + (option.fontMetrics.horizontalAdvance(shortcut) + 24 if shortcut else 0),
            hint.height(),
        )

    def paint(self, painter, option, index):
        shortcut = index.data(SHORTCUT_ROLE) or ""
        if not shortcut:
            return super().paint(painter, option, index)
        opt = QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        label, opt.text = opt.text, ""
        style = opt.widget.style()
        style.drawControl(
            QStyle.ControlElement.CE_ItemViewItem, opt, painter, opt.widget
        )
        text_rect = style.subElementRect(
            QStyle.SubElement.SE_ItemViewItemText, opt, opt.widget
        )
        shortcut_width = opt.fontMetrics.horizontalAdvance(shortcut)
        label_rect = text_rect.adjusted(0, 0, -shortcut_width - 24, 0)
        group = (
            QPalette.ColorGroup.Active
            if opt.state & QStyle.StateFlag.State_Enabled
            else QPalette.ColorGroup.Disabled
        )
        role = (
            QPalette.ColorRole.HighlightedText
            if opt.state & QStyle.StateFlag.State_Selected
            else QPalette.ColorRole.Text
        )
        painter.save()
        painter.setFont(opt.font)
        painter.setPen(opt.palette.color(group, role))
        painter.drawText(
            label_rect,
            Qt.AlignmentFlag.AlignLeft | Qt.AlignmentFlag.AlignVCenter,
            opt.fontMetrics.elidedText(
                label, Qt.TextElideMode.ElideRight, label_rect.width()
            ),
        )
        painter.drawText(
            text_rect,
            Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter,
            shortcut,
        )
        painter.restore()
