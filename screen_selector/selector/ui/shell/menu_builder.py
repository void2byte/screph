from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtCore import QCoreApplication
from PySide6.QtWidgets import QMenu

from .settings_access import tooltip_settings_for_window


class MenuBuilder:
    def build(self, mw):
        # File, Edit, View: the order of every desktop program. The menus
        # used to be created as they were filled below: View, Edit, File.
        file_menu = mw.menuBar().addMenu(
            QCoreApplication.translate("MenuBuilder", "&Файл")
        )
        mw._selector_file_menu = file_menu
        edit_menu = mw.menuBar().addMenu(
            QCoreApplication.translate("MenuBuilder", "&Правка")
        )
        mw._selector_edit_menu = edit_menu
        view_menu = mw.menuBar().addMenu(
            QCoreApplication.translate("MenuBuilder", "&Вид")
        )
        mw._selector_view_menu = view_menu
        tools_action = mw.tools_dock.toggleViewAction()
        mw._selector_tools_dock_action = tools_action
        tools_action.setText(
            QCoreApplication.translate("MenuBuilder", "Панель инструментов")
        )
        tools_action.setShortcut(QKeySequence("Ctrl+T"))
        view_menu.addAction(tools_action)
        info_action = mw.info_dock.toggleViewAction()
        mw._selector_info_dock_action = info_action
        info_action.setText(
            QCoreApplication.translate("MenuBuilder", "Информационная панель")
        )
        info_action.setShortcut(QKeySequence("Ctrl+I"))
        view_menu.addAction(info_action)
        capture_action = mw.capture_dock.toggleViewAction()
        mw._selector_capture_dock_action = capture_action
        capture_action.setText(
            QCoreApplication.translate("MenuBuilder", "Панель захвата экрана")
        )
        capture_action.setShortcut(QKeySequence("Ctrl+Shift+C"))
        view_menu.addAction(capture_action)
        review_dock = getattr(mw, "action_cv_review_dock", None)
        if review_dock is not None:
            view_menu.addAction(review_dock.toggleViewAction())
        sequence_tab_action = getattr(
            mw,
            "sequence_tab_action",
            None,
        )
        if sequence_tab_action is not None:
            view_menu.addSeparator()
            view_menu.addAction(sequence_tab_action)
        from screen_selector.selector.ui.tools.panel_components.interaction_settings import (
            add_cursor_hints_action,
            create_interaction_menu,
        )

        mw._selector_interaction_menu = create_interaction_menu(mw.tools_panel, mw)
        view_menu.addSeparator()
        view_menu.addMenu(mw._selector_interaction_menu)
        mw._selector_cursor_hints_action = add_cursor_hints_action(
            mw._selector_interaction_menu,
            mw.settings_manager,
        )
        mw.magnifier_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Лупа"), mw
        )
        mw.magnifier_action.setCheckable(True)
        mw.magnifier_action.setShortcut(QKeySequence("Ctrl+M"))
        mw.magnifier_action.triggered.connect(mw.action_handler.toggle_magnifier_action)
        view_menu.addAction(mw.magnifier_action)
        view_menu.addSeparator()
        mw.fit_image_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Вписать изображение"), mw
        )
        mw.fit_image_action.triggered.connect(mw.fit_zoom)
        view_menu.addAction(mw.fit_image_action)
        mw.pixel_grid_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Сетка пикселей"), mw
        )
        mw.pixel_grid_action.setCheckable(True)
        mw.pixel_grid_action.setChecked(True)
        mw.pixel_grid_action.triggered.connect(mw.set_pixel_grid_enabled)
        view_menu.addAction(mw.pixel_grid_action)
        mw.fullscreen_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Полноэкранный режим"), mw
        )
        mw.fullscreen_action.setShortcut(QKeySequence("F11"))
        mw.fullscreen_action.triggered.connect(mw.toggle_full_screen_mode)
        view_menu.addAction(mw.fullscreen_action)
        mw.tooltips_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Показывать подсказки"), mw
        )
        mw.tooltips_action.setCheckable(True)
        mw.tooltips_action.setChecked(
            tooltip_settings_for_window(mw, context="MenuBuilder").enabled
        )
        mw.tooltips_action.triggered.connect(mw._on_tooltips_toggled)
        view_menu.addAction(mw.tooltips_action)
        undo_router = getattr(mw, "undo_router", None)
        if undo_router is not None:
            edit_menu.addAction(undo_router.undo_action)
            edit_menu.addAction(undo_router.redo_action)
            from .edit_menu import EditMenu

            mw._selector_edit_commands = EditMenu(mw, edit_menu)
        # The project commands come first, in the order of a project's life:
        # new, open, save, look at the result. Extensions, settings and the
        # commands of mode plugins follow after a separator.
        new_project_action = QAction(self._new_project_text(), mw)
        mw._selector_new_project_action = new_project_action
        new_project_action.setObjectName("selectorNewProjectAction")
        new_project_action.triggered.connect(mw.action_handler.initiate_new_project)
        file_menu.addAction(new_project_action)
        load_project_action = QAction(
            QCoreApplication.translate("MenuBuilder", "&Загрузить проект"), mw
        )
        mw._selector_load_project_action = load_project_action
        load_project_action.setShortcut(QKeySequence("Ctrl+O"))
        load_project_action.triggered.connect(mw.action_handler.open_project_manager)
        file_menu.addAction(load_project_action)
        # Kept on the window and read through menuAction(): in PySide 6.6
        # QAction.menu() invalidates the wrapper of a submenu.
        recent_menu = QMenu(file_menu)
        recent_menu.setObjectName("selectorRecentProjectsMenu")
        recent_menu.setToolTipsVisible(True)
        # Saving and opening change the list, so it is read when it opens.
        recent_menu.aboutToShow.connect(mw.action_handler.refresh_recent_projects_menu)
        mw._selector_recent_projects_menu = recent_menu
        file_menu.addMenu(recent_menu)
        panel = mw.tools_panel
        mw._selector_open_project_file_action = self._add_panel_command(
            file_menu, "selectorOpenProjectFileAction", panel.open_project_file_requested)
        file_menu.addSeparator()
        save_project_action = QAction(
            QCoreApplication.translate("MenuBuilder", "&Сохранить проект"), mw
        )
        mw._selector_save_project_action = save_project_action
        save_project_action.setShortcut(QKeySequence("Ctrl+S"))
        save_project_action.triggered.connect(mw.action_handler.quick_save)
        file_menu.addAction(save_project_action)

        save_as_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Настройки &сохранения..."), mw
        )
        mw._selector_save_settings_action = save_as_action
        save_as_action.triggered.connect(mw.action_handler.open_save_settings)
        file_menu.addAction(save_as_action)
        file_menu.addSeparator()
        mw._selector_project_folder_action = self._add_panel_command(
            file_menu, "selectorProjectFolderAction", panel.current_project_requested)
        mw._selector_open_result_action = self._add_panel_command(
            file_menu, "selectorOpenResultAction", panel.open_result_requested)
        file_menu.addSeparator()
        from application_plugins.launcher import open_plugin_manager
        mw._selector_plugins_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Расширения…"), mw
        )
        mw._selector_plugins_action.setObjectName("applicationPluginsAction")
        mw._selector_plugins_action.triggered.connect(
            lambda: open_plugin_manager(mw, settings_manager=mw.settings_manager)
        )
        file_menu.addAction(mw._selector_plugins_action)
        if getattr(mw, "on_settings_requested_callback", None):
            # Without the main program the same request opens settings of the Selector only.
            mw._selector_program_settings_action = self._add_panel_command(
                file_menu, "selectorProgramSettingsAction", panel.settings_requested)
        file_menu.addSeparator()
        file_menu.setToolTipsVisible(True)
        file_menu.aboutToShow.connect(lambda: self.refresh_file_menu(mw))
        self._retranslate_project_commands(mw)
        from gui.crash_diagnostics_action import install_detailed_crash_diagnostics_action
        mw._selector_crash_diagnostics_action = install_detailed_crash_diagnostics_action(
            file_menu, mw.settings_manager, mw
        )
        from mode_plugins.qt_host import attach_panel_actions
        attach_panel_actions(getattr(mw, "cv_panel_widget", None))
        from screen_selector.selector.ui.tools.shortcut_catalog import get_shortcut_service
        from screen_selector.selector.ui.tools.shortcut_definitions import WINDOW_COMMANDS
        service = get_shortcut_service(mw.settings_manager)
        for action_id, _default, attribute in WINDOW_COMMANDS:
            action = getattr(mw, attribute)
            action.setShortcutVisibleInContextMenu(True)
            service.bind(action, action_id)

    @staticmethod
    def _add_panel_command(menu, name: str, requested) -> QAction:
        """An entry that sends the same request as the button of the tools panel."""
        action = menu.addAction("")
        action.setObjectName(name)
        action.triggered.connect(lambda _checked=False: requested.emit())
        return action

    @staticmethod
    def refresh_file_menu(mw) -> None:
        """Disable the commands that have nothing to show yet and say why."""
        from screen_selector.selector.application.external_tool_service import (
            project_folder_blocker,
        )
        from screen_selector.selector.application.result_open_service import (
            open_result_blocker,
        )

        for action, reason in (
            (mw._selector_project_folder_action, project_folder_blocker(mw)),
            (mw._selector_open_result_action, open_result_blocker(mw.action_handler)),
        ):
            action.setEnabled(not reason)
            action.setToolTip(reason)

    @staticmethod
    def _retranslate_project_commands(mw) -> None:
        # A command that the tools panel also has keeps its caption.
        for attribute, title in (
            ("_selector_open_project_file_action",
             QCoreApplication.translate("ToolsPanel", "Открыть файл проекта…")),
            ("_selector_project_folder_action",
             QCoreApplication.translate("MenuBuilder", "Показать папку проекта")),
            ("_selector_open_result_action",
             QCoreApplication.translate("ToolsPanel", "Открыть результат")),
            ("_selector_program_settings_action",
             QCoreApplication.translate("MenuBuilder", "Настройки программы…")),
        ):
            action = getattr(mw, attribute, None)
            if action is not None:
                action.setText(title)
        recent_menu = getattr(mw, "_selector_recent_projects_menu", None)
        if recent_menu is not None:
            recent_menu.setTitle(QCoreApplication.translate("ToolsPanel", "Недавние проекты"))
        edit_commands = getattr(mw, "_selector_edit_commands", None)
        if edit_commands is not None:
            edit_commands.retranslate_ui()

    @staticmethod
    def _new_project_text() -> str:
        # The caption of the tools panel button with the same command, in its
        # translation context: one string for one command.
        return QCoreApplication.translate("ToolsPanel", "Новый проект")

    @staticmethod
    def retranslate(mw) -> None:
        new_project_action = getattr(mw, "_selector_new_project_action", None)
        if new_project_action is not None:
            new_project_action.setText(MenuBuilder._new_project_text())
        MenuBuilder._retranslate_project_commands(mw)
        menu_titles = (
            ("_selector_view_menu", "&Вид"),
            ("_selector_edit_menu", "&Правка"),
            ("_selector_file_menu", "&Файл"),
        )
        action_labels = (
            ("_selector_tools_dock_action", "Панель инструментов"),
            ("_selector_info_dock_action", "Информационная панель"),
            ("_selector_capture_dock_action", "Панель захвата экрана"),
            ("magnifier_action", "Лупа"),
            ("fit_image_action", "Вписать изображение"),
            ("pixel_grid_action", "Сетка пикселей"),
            ("fullscreen_action", "Полноэкранный режим"),
            ("tooltips_action", "Показывать подсказки"),
            ("_selector_save_project_action", "&Сохранить проект"),
            ("_selector_save_settings_action", "Настройки &сохранения..."),
            ("_selector_load_project_action", "&Загрузить проект"),
            ("_selector_plugins_action", "Расширения…"),
        )
        for attribute, source in menu_titles:
            menu = getattr(mw, attribute, None)
            if menu is not None:
                menu.setTitle(QCoreApplication.translate("MenuBuilder", source))
        for attribute, source in action_labels:
            action = getattr(mw, attribute, None)
            if action is not None:
                action.setText(QCoreApplication.translate("MenuBuilder", source))
        crash_diagnostics_action = getattr(mw, "_selector_crash_diagnostics_action", None)
        if crash_diagnostics_action is not None:
            crash_diagnostics_action.refresh()
        interaction_menu = getattr(mw, "_selector_interaction_menu", None)
        if interaction_menu is not None:
            from screen_selector.selector.ui.tools.panel_components.interaction_settings import (
                retranslate_interaction_menu,
            )

            retranslate_interaction_menu(interaction_menu)
