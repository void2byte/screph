"""Code tab availability and plugin presentation have independent ownership."""
from PySide6.QtWidgets import QTabWidget


class CodeWorkspaceTabs(QTabWidget):
    def __init__(self, parent=None):
        super().__init__(parent)
        self._owner_visibility = {}
        self._plugin_allowed = {}

    def setTabVisible(self, index, visible):
        page = self.widget(index)
        if page is None:
            return
        self._owner_visibility[page] = bool(visible)
        super().setTabVisible(index, bool(visible) and self._plugin_allowed.get(page, True))

    def set_plugin_tab_allowed(self, index, allowed):
        page = self.widget(index)
        if page is None:
            return
        visible = self._owner_visibility.setdefault(page, super().isTabVisible(index))
        self._plugin_allowed[page] = bool(allowed)
        super().setTabVisible(index, visible and bool(allowed))

    def removeTab(self, index):
        page = self.widget(index)
        super().removeTab(index)
        self._owner_visibility.pop(page, None)
        self._plugin_allowed.pop(page, None)


__all__ = ["CodeWorkspaceTabs"]
