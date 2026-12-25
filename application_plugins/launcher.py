"""Lazy, retained modeless entry from the main application and Selector."""
def open_plugin_manager(parent=None, *, settings_manager=None, page=""):
    """``page`` is "view"; without it the window keeps its section."""
    from .manager_widget import PluginManagerDialog
    from PySide6.QtWidgets import QApplication
    from utils.qt_threading import require_qt_gui_thread
    owner = QApplication.instance()
    if not isinstance(owner, QApplication):
        raise RuntimeError("plugin_manager_requires_application")
    if not require_qt_gui_thread("application_plugins.manager"):
        raise RuntimeError("plugin_manager_requires_gui_thread")
    if settings_manager is None and parent is not None:
        settings_manager = getattr(parent, "settings_manager", None)
    dialog = getattr(owner, "_application_plugin_manager", None)
    if dialog is None:
        # A Selector window may close while a contribution drains. Keep this
        # top-level owner independent of that source window's destruction.
        dialog = PluginManagerDialog(settings_manager=settings_manager)
        owner._application_plugin_manager = dialog
        dialog.destroyed.connect(lambda *_: setattr(owner, "_application_plugin_manager", None))
    dialog.show_page(page)
    dialog.show()
    dialog.raise_()
    dialog.activateWindow()
    return dialog


__all__ = ["open_plugin_manager"]
