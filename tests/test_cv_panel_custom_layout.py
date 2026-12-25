from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QAction
from PySide6.QtWidgets import QLabel, QMenu, QScrollArea

from screen_selector.cv.panel.constants import MODE_KEY_ROLE, populate_algo_mode_box
from screen_selector.cv.panel.mode import update_visible_groups_for_mode
from screen_selector.cv.panel.panel_block import PanelBlock
from screen_selector.cv.panel.layout_state import PANEL_LAYOUT_KEY
from ui_common.scroll_area import install_scroll_area_content_guard
from test_cv_panel_layout_startup import (
    _build_panel_stub, _configured_layout_panel, _configure_layout_panel, layout_panel_lifetime,
)


def _open_panel(qtbot, panel, width=1500):
    scroll = QScrollArea()
    qtbot.addWidget(scroll)
    scroll.setWidgetResizable(True)
    scroll.setWidget(panel)
    install_scroll_area_content_guard(scroll, panel)
    panel.cv_columns_splitter.follow_viewport(scroll.viewport())
    scroll.resize(width, 820)
    scroll.show()
    qtbot.waitUntil(lambda: panel.isVisible())
    qtbot.waitUntil(lambda: bool(panel.extension_host.mounts) or bool(panel.extension_host.error))
    assert not panel.extension_host.error
    return scroll


def _choose_display(qtbot, panel, key, mode):
    controller = panel.layout_controller
    controller.menu.popup(controller.button.mapToGlobal(QPoint(0, controller.button.height())))
    submenu = controller.menu.findChild(QMenu, "cvBlockMenu_" + key)
    submenu.popup(controller.menu.pos())
    action = submenu.findChild(QAction, f"cvBlockDisplay_{key}_{mode}")
    qtbot.mouseClick(submenu, Qt.MouseButton.LeftButton, pos=submenu.actionGeometry(action).center())
    controller.menu.close()


def _set_mode(panel, mode):
    panel.mode_box.setCurrentIndex(panel.mode_box.findData(mode, MODE_KEY_ROLE))
    update_visible_groups_for_mode(panel)


def test_block_collapse_preserves_content_and_keyboard_reopens(qtbot):
    block = PanelBlock("Превью")
    content = QLabel("Готовый результат")
    block.setContent(content)
    qtbot.addWidget(block)
    block.show()
    assert content.isVisible()
    assert block._toggle.isHidden()
    block.set_display_mode("collapsed")
    assert not content.isVisible()
    block._toggle.setFocus()
    qtbot.keyClick(block._toggle, Qt.Key.Key_Space)
    assert block.isExpanded()
    assert content.text() == "Готовый результат"
    assert content.isVisible()


def test_layout_preferences_survive_modes_reopen_and_reset(monkeypatch, qtbot):
    panel = _configured_layout_panel(monkeypatch)
    scroll = _open_panel(qtbot, panel)
    populate_algo_mode_box(panel, panel.mode_box)
    panel.single_method_box.addItem("Canny")
    panel.single_method_box.setItemData(0, "Edges", MODE_KEY_ROLE)
    _set_mode(panel, "single_method")
    _choose_display(qtbot, panel, "method_params", "hidden")
    _choose_display(qtbot, panel, "mode_tools", "collapsed")
    for mode in ("pipeline_graph", "no_processing", "single_method"):
        _set_mode(panel, mode)
        assert panel.method_params_group.isHidden()
        assert panel.processing_agent_controls.bar.isVisible()
        assert panel.processing_agent_controls.dialog.isHidden()
    handle = panel.preview_stage.resize_handle
    scroll.ensureWidgetVisible(handle)
    handle.setFocus()
    qtbot.keyClick(handle, Qt.Key.Key_Down)
    preferred = panel.preview_stage.preferred_content_height()
    assert preferred > panel.preview_stage.minimum_content_height()
    controller = panel.layout_controller
    controller.set_arrangement("stacked")
    manager = panel.mw.settings_manager
    panel.close()  # Pending preference writes must survive immediate close.
    saved = manager.get_setting(PANEL_LAYOUT_KEY)
    assert saved["sections"]["method_params"] == "hidden"
    assert saved["heights"]["preview"] == preferred
    assert saved["arrangement"] == "stacked"

    reopened = _build_panel_stub()
    reopened.mw.settings_manager = manager
    _configure_layout_panel(reopened)
    _open_panel(qtbot, reopened)
    assert reopened.method_params_group.isHidden()
    assert reopened.mode_tools_section.display_mode() == "collapsed"
    assert reopened.preview_stage.preferred_content_height() == preferred
    assert reopened.cv_columns_splitter.orientation() == Qt.Orientation.Vertical
    controller = reopened.layout_controller
    controller.menu.popup(controller.button.mapToGlobal(QPoint()))
    action = controller.menu.findChild(QAction, "cvPanelResetLayout")
    qtbot.mouseClick(controller.menu, Qt.MouseButton.LeftButton,
                     pos=controller.menu.actionGeometry(action).center())
    assert all(block.isExpanded() for key, block in controller.blocks.items()
               if key not in {"point_prompt", "secondary"})
    assert reopened.point_prompt_group.display_mode() == "collapsed"
    assert reopened.preview_stage.preferred_content_height() == reopened.preview_stage.minimum_content_height()
    assert reopened.cv_columns_splitter.arrangement() == "auto"
    assert panel.single_method_box.currentData(MODE_KEY_ROLE) == "Edges"
    _choose_display(qtbot, reopened, "segments", "open")
    assert reopened.secondary_controls_group.isExpanded()
    assert reopened.save_segments_btn.isVisible()


def test_column_widths_survive_narrow_viewport_and_grid_reflows(monkeypatch, qtbot):
    panel = _configured_layout_panel(monkeypatch)
    scroll = _open_panel(qtbot, panel, width=1800)
    columns = panel.cv_columns_splitter
    qtbot.waitUntil(lambda: columns.orientation() == Qt.Orientation.Horizontal)
    handle = columns.handle(1)
    origin = handle.rect().center()
    qtbot.mousePress(handle, Qt.MouseButton.LeftButton, pos=origin)
    qtbot.mouseMove(handle, QPoint(origin.x() + 80, origin.y()))
    qtbot.mouseRelease(handle, Qt.MouseButton.LeftButton, pos=QPoint(origin.x() + 80, origin.y()))
    sizes = columns.column_sizes()
    assert sizes != [2, 1]
    grid = panel.cv_configuration_grid.grid_layout
    qtbot.waitUntil(lambda: grid.getItemPosition(grid.indexOf(panel.method_params_group))[1] > 0)
    scroll.resize(610, 680)
    qtbot.waitUntil(lambda: columns.orientation() == Qt.Orientation.Vertical)
    assert columns.column_sizes() == sizes
    scroll.resize(1800, 820)
    qtbot.waitUntil(lambda: columns.orientation() == Qt.Orientation.Horizontal)
    assert columns.column_sizes() == sizes
    assert panel.layout_controller.button.isVisible()


def test_hidden_pipeline_does_not_leave_empty_wrappers(monkeypatch, qtbot):
    panel = _configured_layout_panel(monkeypatch)
    _open_panel(qtbot, panel)
    assert "capture" not in panel.layout_controller.blocks
    panel.pipeline_stage.hide()
    qtbot.waitUntil(panel.pipeline_section.isHidden)
    panel.pipeline_stage.show()
    qtbot.waitUntil(panel.pipeline_section.isVisible)
    panel.pipeline_section.set_display_mode("collapsed")
    assert panel.pipeline_section.isVisible()
    assert panel.pipeline_stage.isHidden() is False
