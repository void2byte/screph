from PySide6.QtGui import QAction, QKeySequence
from PySide6.QtCore import QCoreApplication


class MenuBuilder:
    def build(self, mw):
        view_menu = mw.menuBar().addMenu(
            QCoreApplication.translate("MenuBuilder", "&Вид")
        )
        tools_action = mw.tools_dock.toggleViewAction()
        tools_action.setText(
            QCoreApplication.translate("MenuBuilder", "Панель инструментов")
        )
        tools_action.setShortcut(QKeySequence("Ctrl+T"))
        view_menu.addAction(tools_action)
        info_action = mw.info_dock.toggleViewAction()
        info_action.setText(
            QCoreApplication.translate("MenuBuilder", "Информационная панель")
        )
        info_action.setShortcut(QKeySequence("Ctrl+I"))
        view_menu.addAction(info_action)
        capture_action = mw.capture_dock.toggleViewAction()
        capture_action.setText(
            QCoreApplication.translate("MenuBuilder", "Панель захвата экрана")
        )
        capture_action.setShortcut(QKeySequence("Ctrl+C"))
        view_menu.addAction(capture_action)
        mw.magnifier_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Лупа"), mw
        )
        mw.magnifier_action.setCheckable(True)
        mw.magnifier_action.setShortcut(QKeySequence("Ctrl+M"))
        mw.magnifier_action.triggered.connect(mw.action_handler.toggle_magnifier_action)
        view_menu.addAction(mw.magnifier_action)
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
            bool(
                mw.settings_manager.get_setting(
                    "ui.tooltips_enabled", True, expected_type=bool
                )
            )
        )
        mw.tooltips_action.triggered.connect(mw._on_tooltips_toggled)
        view_menu.addAction(mw.tooltips_action)
        file_menu = mw.menuBar().addMenu(
            QCoreApplication.translate("MenuBuilder", "&Файл")
        )
        save_project_action = QAction(
            QCoreApplication.translate("MenuBuilder", "&Сохранить проект"), mw
        )
        save_project_action.setShortcut(QKeySequence("Ctrl+S"))
        save_project_action.triggered.connect(mw.action_handler.quick_save)
        file_menu.addAction(save_project_action)

        save_as_action = QAction(
            QCoreApplication.translate("MenuBuilder", "Сохранить &как..."), mw
        )
        save_as_action.setShortcut(QKeySequence("Ctrl+Shift+S"))
        save_as_action.triggered.connect(mw.action_handler.save_elements)
        file_menu.addAction(save_as_action)
        load_project_action = QAction(
            QCoreApplication.translate("MenuBuilder", "&Загрузить проект"), mw
        )
        load_project_action.setShortcut(QKeySequence("Ctrl+O"))
        load_project_action.triggered.connect(mw.canvas_controller.load_project)
        file_menu.addAction(load_project_action)
