"""One header selector with keyboard-accessible mode/submode submenus."""
from PySide6.QtCore import QCoreApplication, QPoint, Qt
from PySide6.QtWidgets import QComboBox, QMenu

from mode_plugins.catalog import get_registry
from screen_selector.program_mode_presentation import plugin_display_name, program_context_display_name

CONTEXT_ROLE = int(Qt.ItemDataRole.UserRole) + 1


class ContextPicker(QComboBox):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.mode_menu = QMenu(self)
        self.mode_menu.setObjectName("programModeMenu")
        self.mode_menus = {}
        self.context_actions = {}
        self.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.setMinimumContentsLength(22)
        for profile in get_registry().modes():
            if profile.selectable:
                for submode in get_registry().contexts(profile.mode):
                    if not submode.selectable:
                        continue
                    self.addItem("", profile.mode)
                    self.setItemData(self.count() - 1, submode.context, CONTEXT_ROLE)
        self.retranslate_ui()

    def retranslate_ui(self):
        for profile in get_registry().modes():
            if not profile.selectable:
                continue
            menu = self.mode_menus.get(profile.mode)
            if menu is None:
                # Own the Python-created submenu explicitly. In PySide 6.6 the
                # addMenu(title) overload can invalidate its returned wrapper
                # when QAction.menu() is subsequently read while opening it.
                menu = QMenu(self.mode_menu)
                self.mode_menu.addMenu(menu)
                menu.setObjectName("programMode_" + profile.mode)
                self.mode_menus[profile.mode] = menu
            menu.setTitle(plugin_display_name(profile))
            for submode in get_registry().contexts(profile.mode):
                if not submode.selectable:
                    continue
                index = self.context_index(profile.mode, submode.context)
                self.setItemText(index, program_context_display_name(profile.mode, submode.context))
                action = self.context_actions.get(index)
                if action is None:
                    action = menu.addAction("")
                    action.setObjectName("programContext_" + profile.mode + "_" + submode.context)
                    action.setData(index)
                    action.setCheckable(True)
                    action.triggered.connect(lambda _checked=False, row=index: self.setCurrentIndex(row))
                    self.context_actions[index] = action
                action.setText((QCoreApplication.translate("ProgramModePresentation", "Все инструменты режима")
                                if submode.context == "default" else plugin_display_name(submode)))
        self.setAccessibleName(QCoreApplication.translate("ProgramModePicker", "Режим и подрежим программы"))
        self.setToolTip(QCoreApplication.translate("ProgramModePicker", "Выберите режим, затем подрежим в его вложенном меню."))

    def selection(self, index):
        return self.itemData(index), self.itemData(index, CONTEXT_ROLE)

    @staticmethod
    def state_label(state):
        return program_context_display_name(state.effective_mode, state.effective_submode)

    def apply_state(self, state):
        index = self.context_index(getattr(state, "effective_mode", ""), getattr(state, "effective_submode", ""))
        self.setPlaceholderText(self.tr("Режим недоступен"))
        self.setCurrentIndex(index)

    def request_transition(self, index, transition):
        mode, context = self.selection(index)
        return transition(mode, submode=context)

    def context_index(self, mode, submode="default"):
        return next((i for i in range(self.count()) if self.itemData(i) == mode
                     and self.itemData(i, CONTEXT_ROLE) == submode), -1)

    def showPopup(self):
        for parent in self.mode_menu.actions():
            for action in parent.menu().actions():
                action.setChecked(action.data() == self.currentIndex())
        self.mode_menu.popup(self.mapToGlobal(QPoint(0, self.height())))

    def hidePopup(self):
        self.mode_menu.close()
        super().hidePopup()

    def wheelEvent(self, event):
        # A wheel over the header must not silently switch the entire workflow.
        event.ignore()
