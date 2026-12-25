"""Project opening menu; the action handler supplies recent paths and folders."""
from PySide6.QtCore import QCoreApplication, QObject

from screen_selector.selector.project_io.file_lookup import look_for_files


class _MissingRows(QObject):
    """Disables the rows of one menu whose files are gone, once the disk has answered."""

    def __init__(self, menu, paths):
        super().__init__(menu)
        look_for_files(paths, self._show)

    def _show(self, values):
        found, = values
        for action in self.parent().actions():
            path = action.data()
            if path in found and not found[path]:
                action.setEnabled(False)
                action.setToolTip("\n".join((
                    path, QCoreApplication.translate("ProjectState", "Файл не найден"))))
        self.deleteLater()


def populate(panel, recent=(), workspaces=(), error=""):
    menu = panel.load_menu
    menu.clear()
    action = menu.addAction(QCoreApplication.translate("ToolsPanel", "Все проекты…"))
    action.setObjectName("SelectorBrowseProjects")
    action.triggered.connect(panel.load_requested.emit)
    action = menu.addAction(QCoreApplication.translate("ToolsPanel", "Открыть файл проекта…"))
    action.setObjectName("SelectorOpenProjectFile")
    action.triggered.connect(panel.open_project_file_requested.emit)
    if recent:
        menu.addSection(QCoreApplication.translate("ToolsPanel", "Недавние проекты"))
        _add_recent(menu, panel, recent)
    if workspaces:
        menu.addSection(QCoreApplication.translate("ToolsPanel", "Рабочие папки"))
        for name, path in workspaces:
            action = menu.addAction(name.replace("&", "&&"))
            action.setToolTip(path)
            action.triggered.connect(lambda checked=False, value=path:
                                     panel.browse_projects_requested.emit(value))
    if error:
        _add_error(menu, error)


def populate_recent(menu, panel, recent=(), error=""):
    """Fill the "Recent projects" submenu of the File menu; it is never empty."""
    menu.clear()
    _add_recent(menu, panel, recent)
    if error:
        _add_error(menu, error)
    elif not recent:
        menu.addAction(
            QCoreApplication.translate("ToolsPanel", "Недавних проектов нет")
        ).setEnabled(False)


def _add_recent(menu, panel, recent):
    for name, path in recent:
        action = menu.addAction(name.replace("&", "&&"))
        action.setData(path)
        action.setToolTip(path)
        action.triggered.connect(lambda checked=False, value=path:
                                 panel.open_project_path_requested.emit(value))
    # A drive that is still silent since the previous opening is not asked again.
    if recent and menu.findChild(_MissingRows) is None:
        _MissingRows(menu, [path for _name, path in recent])


def _add_error(menu, error):
    action = menu.addAction(
        QCoreApplication.translate("ToolsPanel", "Не удалось обновить список"))
    action.setEnabled(False)
    action.setToolTip(error)
