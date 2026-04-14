"""Вспомогательные функции для сборки секций MainWindow."""

import logging

from PySide6.QtCore import QPointF
from PySide6.QtWidgets import QScrollArea

from screen_selector.selector.application.capture_bridge import CaptureBridge
from screen_selector.selector.application.project_actions import ProjectActions
from screen_selector.selector.application.selection_coordinator import (
    SelectionCoordinator,
)
from screen_selector.selector.ui.canvas.controllers.canvas_controller import (
    CanvasController,
)
from screen_selector.selector.ui.canvas.views.canvas_widget_view import (
    CanvasWidgetView,
)
from screen_selector.selector.ui.info_panel import InfoPanelController
from screen_selector.selector.ui.shell.dock_builder import DockBuilder
from screen_selector.selector.ui.shell.menu_builder import MenuBuilder
from screen_selector.selector.ui.shell.window_mode_manager import WindowModeManager
from screen_selector.selector.ui.shell.window_state import load_window_state
from screen_selector.selector.ui.tools.panel import ToolsPanel
from screen_selector.selector.ui.view_transform_controller import (
    ViewTransformController,
)

logger = logging.getLogger(__name__)


def setup_tools_panel(main_window) -> None:
    """Создаёт ToolsPanel и подключает его основные действия."""
    main_window.tools_panel = ToolsPanel(
        main_window,
        translation_manager=main_window.translation_manager,
    )
    main_window.tools_panel.mode_changed.connect(main_window.set_mode)
    main_window.tools_panel.delete_requested.connect(
        main_window.action_handler.handle_delete_selected_element
    )
    main_window.tools_panel.screenshot_requested.connect(
        main_window.action_handler.initiate_new_project
    )
    main_window.tools_panel.update_background_requested.connect(
        main_window.screenshot_service.request_annotation_screenshot
    )
    main_window.tools_panel.save_requested.connect(
        main_window.action_handler.save_elements
    )

    if hasattr(main_window.tools_panel, "save_pyautogui_project_requested"):
        main_window.tools_panel.save_pyautogui_project_requested.connect(
            main_window.action_handler.save_pyautogui_project
        )
    if hasattr(main_window.tools_panel, "save_clickermann_project_requested"):
        main_window.tools_panel.save_clickermann_project_requested.connect(
            main_window.action_handler.save_clickermann_project
        )
    if hasattr(main_window.tools_panel, "quick_save_requested"):
        main_window.tools_panel.quick_save_requested.connect(
            main_window.action_handler.quick_save
        )
    if hasattr(main_window.tools_panel, "code_tool_toggled"):
        main_window.tools_panel.code_tool_toggled.connect(
            main_window.action_handler.set_code_tool_autostart_enabled
        )
    if hasattr(main_window.tools_panel, "code_tool_mode_changed"):
        main_window.tools_panel.code_tool_mode_changed.connect(
            main_window.action_handler.set_code_tool_mode
        )
    if hasattr(main_window.tools_panel, "set_code_tool_autostart_checked"):
        main_window.tools_panel.set_code_tool_autostart_checked(
            main_window.action_handler.code_tool_autostart_enabled
        )
    if hasattr(main_window.tools_panel, "code_tool_open_requested"):
        main_window.tools_panel.code_tool_open_requested.connect(
            main_window.action_handler.open_code_tool
        )
    if hasattr(main_window.tools_panel, "load_requested"):
        main_window.tools_panel.load_requested.connect(main_window.open_project)
    else:
        logger.warning(
            "ToolsPanel не имеет сигнала 'load_requested'. "
            "Открытие проекта через панель инструментов не будет работать."
        )
    if hasattr(main_window.tools_panel, "current_project_requested"):
        main_window.tools_panel.current_project_requested.connect(
            main_window.action_handler.open_current_project_folder
        )
    if hasattr(main_window.tools_panel, "automation_manager_requested"):
        main_window.tools_panel.automation_manager_requested.connect(
            main_window.action_handler.open_automation_manager
        )
    if hasattr(main_window.tools_panel, "settings_requested"):
        if main_window.on_settings_requested_callback:
            main_window.tools_panel.settings_requested.connect(
                main_window.on_settings_requested_callback
            )
        else:
            main_window.tools_panel.settings_requested.connect(
                main_window.show_selector_settings_dialog
            )

    main_window.tools_panel.voice_annotation_requested.connect(
        main_window._start_voice_annotation_safe
    )
    if hasattr(main_window.tools_panel, "magnifier_toggle_requested"):
        main_window.tools_panel.magnifier_toggle_requested.connect(
            main_window.ui_manager.toggle_magnifier
        )
    else:
        logger.warning("ToolsPanel не имеет сигнала 'magnifier_toggle_requested'.")
    if hasattr(main_window.tools_panel, "zoom_in_requested"):
        main_window.tools_panel.zoom_in_requested.connect(main_window.zoom_in)
    if hasattr(main_window.tools_panel, "zoom_out_requested"):
        main_window.tools_panel.zoom_out_requested.connect(main_window.zoom_out)
    if hasattr(main_window.tools_panel, "reset_zoom_requested"):
        main_window.tools_panel.reset_zoom_requested.connect(main_window.reset_zoom)


def setup_canvas_area(main_window) -> None:
    """Создаёт холст, контроллер обзора и проектные действия."""
    main_window.canvas_view = CanvasWidgetView(parent=main_window)
    main_window.canvas_controller = CanvasController(
        view=main_window.canvas_view,
        graph_manager=main_window.selection_manager,
        selection_manager=main_window.selection_manager,
        elements_cache=main_window.selection_manager.elements,
        main_window_logic=main_window,
        auto_save_base_dir=main_window.auto_save_base_dir,
        parent=main_window,
    )
    main_window.canvas_controller.mode_changed.connect(
        main_window.tools_panel.set_current_mode_display
    )

    main_window.scroll_area = QScrollArea()
    main_window.scroll_area.setWidget(main_window.canvas_view)
    main_window.scroll_area.setWidgetResizable(False)
    main_window.canvas_controller.update_view()

    main_window.view_transform = ViewTransformController(
        main_window,
        main_window.canvas_view,
        main_window.scroll_area,
        main_window.tools_panel,
        main_window.zoom_manager,
    )
    main_window.project_actions = ProjectActions(
        main_window,
        main_window.canvas_controller,
    )
    main_window.capture_bridge = CaptureBridge(main_window)

    try:
        main_window.tools_panel.zoom_value_changed.connect(
            lambda scale: main_window.view_transform.apply_zoom_with_anchor(
                float(scale),
                QPointF(
                    main_window.scroll_area.width() / 2,
                    main_window.scroll_area.height() / 2,
                ),
            )
        )
    except Exception:
        pass

    if hasattr(main_window.canvas_controller, "voice_annotation_requested_on_canvas"):
        main_window.canvas_controller.voice_annotation_requested_on_canvas.connect(
            main_window.on_voice_annotation_requested_on_canvas
        )
    else:
        logger.warning(
            "CanvasController не имеет сигнала voice_annotation_requested_on_canvas"
        )


def setup_info_panel_and_selection(main_window) -> None:
    """Создаёт информационную панель и настраивает координацию выбора."""
    main_window.info_panel_controller = InfoPanelController(
        main_window=main_window,
        selection_manager=main_window.selection_manager,
        parent=main_window,
    )
    main_window.info_panel_widget = main_window.info_panel_controller.get_view_widget()
    main_window.info_panel_controller.element_selected_in_panel.connect(
        main_window.canvas_controller.select_element_on_canvas
    )

    main_window.selection_coordinator = SelectionCoordinator(main_window)

    if hasattr(main_window.canvas_controller, "element_selected_on_canvas"):
        main_window.canvas_controller.element_selected_on_canvas.connect(
            main_window.selection_coordinator.on_element_selected
        )
    else:
        logger.warning(
            "CanvasController не имеет сигнала element_selected_on_canvas"
        )

    element_controller = getattr(main_window.canvas_controller, "element_controller", None)
    if hasattr(element_controller, "element_created"):
        element_controller.element_created.connect(
            main_window.selection_coordinator.on_element_created_on_canvas
        )
    if hasattr(element_controller, "element_removed"):
        element_controller.element_removed.connect(
            main_window.selection_coordinator.on_element_removed_from_canvas
        )

    main_window.canvas_controller.mode_changed.connect(
        main_window.selection_coordinator.update_after_mode_change
    )


def finalize_main_window_ui(main_window) -> None:
    """Собирает shell-часть окна и финальные подключения."""
    DockBuilder().build(main_window)

    main_window.screen_capture_widget.frame_captured.connect(
        main_window.capture_bridge.on_screen_frame_captured
    )
    main_window.screen_capture_widget.frame_selected.connect(
        main_window.capture_bridge.on_screen_frame_selected
    )

    main_window.tools_dock.setVisible(True)
    main_window.info_dock.setVisible(True)
    main_window.capture_dock.setVisible(True)

    MenuBuilder().build(main_window)

    if hasattr(main_window.canvas_controller, "project_data_loaded"):
        main_window.canvas_controller.project_data_loaded.connect(
            main_window.on_project_loaded
        )
    else:
        logger.warning(
            "CanvasController не имеет сигнала project_data_loaded. "
            "Обновления после загрузки могут быть неполными."
        )

    if hasattr(main_window.canvas_controller, "elements_changed_signal"):
        main_window.canvas_controller.elements_changed_signal.connect(
            main_window.mark_dirty_from_canvas
        )
    else:
        logger.warning(
            "CanvasController не имеет сигнала elements_changed_signal. "
            "Отслеживание несохранённых изменений может не работать."
        )

    main_window.setCentralWidget(main_window.scroll_area)
    main_window.statusBar().showMessage(main_window.tr("Готово"))
    main_window.set_mode("create")
    main_window.window_mode_manager = WindowModeManager()
    load_window_state(main_window)
