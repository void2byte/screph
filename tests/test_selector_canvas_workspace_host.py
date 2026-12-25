from __future__ import annotations

import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtCore import QSize, Qt
from PySide6.QtWidgets import (
    QApplication,
    QMainWindow,
    QScrollArea,
    QSplitter,
    QWidget,
)

from screen_selector.selector.ui.canvas.workspace import (
    CanvasPaneWidget,
    CanvasWorkspaceWidget,
)


_APP = QApplication.instance() or QApplication([])


class _SizedCanvas(QWidget):
    def sizeHint(self) -> QSize:  # noqa: N802 - Qt API
        return QSize(640, 480)


def _single_workspace():
    canvas = _SizedCanvas()
    canvas.resize(canvas.sizeHint())
    scroll = QScrollArea()
    scroll.setWidget(canvas)
    scroll.setWidgetResizable(False)
    pane = CanvasPaneWidget(
        pane_id="primary",
        canvas_view=canvas,
        scroll_area=scroll,
    )
    workspace = CanvasWorkspaceWidget(primary_pane=pane)
    return canvas, scroll, pane, workspace


def test_pane_preserves_existing_canvas_and_scroll_area() -> None:
    canvas, scroll, pane, _workspace = _single_workspace()

    assert pane.pane_id == "primary"
    assert pane.canvas_view is canvas
    assert pane.scroll_area is scroll
    assert scroll.widget() is canvas
    assert scroll.widgetResizable() is False
    assert pane.presentation_status is None
    assert pane.linked is True
    assert pane.link_button.isEnabled() is False
    assert "всегда синхронизировано" in pane.link_button.toolTip()
    assert pane.header.isHidden()
    assert pane.focusPolicy() == Qt.FocusPolicy.NoFocus
    assert pane.focusProxy() is scroll

    status = object()
    pane.set_presentation_status(status)
    assert pane.presentation_status is status


def test_pane_configure_cv_button_emits_its_pane_identity(qtbot) -> None:
    _canvas, _scroll, pane, workspace = _single_workspace()
    qtbot.addWidget(workspace)
    requested = []
    pane.configure_cv_requested.connect(requested.append)
    pane.set_presentation_processing_enabled(True)

    qtbot.mouseClick(pane.configure_cv_button, Qt.MouseButton.LeftButton)

    assert requested == ["primary"]


def test_pane_settings_button_uses_gear_and_emits_its_identity(qtbot) -> None:
    _canvas, _scroll, pane, workspace = _single_workspace()
    qtbot.addWidget(workspace)
    requested = []
    pane.settings_requested.connect(requested.append)

    qtbot.mouseClick(pane.settings_button, Qt.MouseButton.LeftButton)

    assert requested == ["primary"]
    assert pane.settings_button.icon().isNull() is False
    assert pane.settings_button.iconSize() == QSize(14, 14)


def test_pane_controls_have_descriptive_tooltips_and_local_display_modes(qtbot) -> None:
    _canvas, _scroll, pane, workspace = _single_workspace()
    qtbot.addWidget(workspace)

    assert pane.title_label.toolTip()
    assert pane.presentation_selector.toolTip()
    assert pane.presentation_display_selector.toolTip()
    for button in (
        pane.link_button,
        pane.configure_cv_button,
        pane.settings_button,
        pane.activate_button,
        pane.close_button,
    ):
        assert button.toolTip()
        assert button.text() == ""
        assert button.icon().isNull() is False
        assert button.accessibleName()
    assert all(
        pane.presentation_display_selector.itemData(
            index,
            Qt.ItemDataRole.ToolTipRole,
        )
        for index in range(pane.presentation_display_selector.count())
    )

    events = []
    pane.presentation_display_mode_changed.connect(
        lambda pane_id, mode: events.append((pane_id, mode))
    )
    pane.set_presentation_display_available(True)
    pane.presentation_display_selector.setCurrentIndex(
        pane.presentation_display_selector.findData("false_color")
    )

    assert pane.presentation_display_mode == "false_color"
    assert events == [("primary", "false_color")]


def test_pane_rejects_invalid_identity_and_mismatched_scroll_content() -> None:
    with pytest.raises(ValueError, match="pane_id"):
        CanvasPaneWidget(
            pane_id=" ",
            canvas_view=QWidget(),
            scroll_area=QScrollArea(),
        )

    scroll = QScrollArea()
    scroll.setWidget(QWidget())
    with pytest.raises(ValueError, match="must contain"):
        CanvasPaneWidget(
            pane_id="primary",
            canvas_view=QWidget(),
            scroll_area=scroll,
        )


def test_workspace_exposes_one_primary_active_pane_without_startup_events() -> None:
    _canvas, _scroll, pane, workspace = _single_workspace()
    active_events: list[object] = []
    layout_events: list[str] = []
    workspace.active_pane_changed.connect(active_events.append)
    workspace.layout_changed.connect(layout_events.append)

    workspace.set_single_layout()
    _APP.processEvents()

    assert workspace.primary_pane() is pane
    assert workspace.active_pane() is pane
    assert workspace.pane("primary") is pane
    assert workspace.pane("missing") is None
    assert workspace.panes() == (pane,)
    assert workspace.layout_mode == "single"
    assert workspace.header.isHidden()
    assert active_events == []
    assert layout_events == []


def test_workspace_control_block_exposes_tooltips_and_minimap_toggle(qtbot) -> None:
    _canvas, _scroll, _pane, workspace = _single_workspace()
    qtbot.addWidget(workspace)
    events: list[bool] = []
    workspace.navigator_toggled.connect(events.append)

    assert workspace.header.isHidden()
    assert workspace.layout().indexOf(workspace.header) == -1
    assert not hasattr(workspace, "title_label")
    icon_buttons = (
        workspace.fit_all_button,
        workspace.layout_button,
        workspace.reset_button,
        workspace.navigator_button,
    )
    assert all(button.text() == "" for button in icon_buttons)
    assert all(not button.icon().isNull() for button in icon_buttons)
    assert workspace.navigator_button.isChecked() is True
    assert workspace.layout_button.toolTip()
    assert [action.data() for action in workspace.layout_menu.actions()] == [
        "single",
        "split_vertical",
        "split_horizontal",
        "three_pane",
        "grid_2x2",
    ]
    assert all(action.toolTip() for action in workspace.layout_menu.actions())
    for button in (
        workspace.fit_all_button,
        workspace.reset_button,
        workspace.navigator_button,
    ):
        assert button.toolTip()

    qtbot.mouseClick(workspace.navigator_button, Qt.MouseButton.LeftButton)

    assert events == [False]
    workspace.set_navigator_enabled(True)
    assert workspace.navigator_button.isChecked() is True
    assert events == [False]

    assert not hasattr(workspace, "duplicate_settings_button")
    assert not hasattr(workspace, "swap_button")


def test_workspace_is_zero_margin_central_host_with_compatibility_aliases() -> None:
    canvas, scroll, pane, workspace = _single_workspace()
    window = QMainWindow()
    window.canvas_view = canvas
    window.scroll_area = scroll
    window.canvas_workspace = workspace
    window.setCentralWidget(workspace)

    assert window.centralWidget() is workspace
    assert workspace.primary_pane().canvas_view is window.canvas_view
    assert workspace.primary_pane().scroll_area is window.scroll_area
    assert workspace.layout().contentsMargins().left() == 0
    assert workspace.layout().contentsMargins().top() == 0
    assert pane.layout().contentsMargins().left() == 0
    assert pane.layout().contentsMargins().top() == 0
    assert workspace.focusProxy() is pane
    assert workspace.findChildren(QSplitter) == []

    window.close()
    window.deleteLater()
    _APP.processEvents()


def test_workspace_preserves_direct_scroll_area_geometry_and_ranges() -> None:
    direct_canvas = _SizedCanvas()
    direct_canvas.resize(direct_canvas.sizeHint())
    direct_scroll = QScrollArea()
    direct_scroll.setWidget(direct_canvas)
    direct_scroll.setWidgetResizable(False)
    direct_window = QMainWindow()
    direct_window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    direct_window.resize(420, 320)
    direct_window.setCentralWidget(direct_scroll)
    direct_window.show()
    _APP.processEvents()
    expected = (
        direct_scroll.size(),
        direct_scroll.viewport().size(),
        direct_scroll.horizontalScrollBar().maximum(),
        direct_scroll.verticalScrollBar().maximum(),
        direct_scroll.focusPolicy(),
    )

    _canvas, scroll, _pane, workspace = _single_workspace()
    workspace_window = QMainWindow()
    workspace_window.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    workspace_window.resize(420, 320)
    workspace_window.setCentralWidget(workspace)
    workspace_window.show()
    _APP.processEvents()
    actual = (
        scroll.size(),
        scroll.viewport().size(),
        scroll.horizontalScrollBar().maximum(),
        scroll.verticalScrollBar().maximum(),
        scroll.focusPolicy(),
    )

    assert actual == expected

    direct_window.close()
    workspace_window.close()
    direct_window.deleteLater()
    workspace_window.deleteLater()
    _APP.processEvents()


def test_main_window_setup_installs_workspace_as_central_widget() -> None:
    source = Path(
        "screen_selector/selector/ui/shell/main_window_setup.py"
    ).read_text(encoding="utf-8")

    assert "main_window.canvas_workspace = CanvasWorkspaceWidget(" in source
    assert "pane_id=\"primary\"" in source
    assert source.count("CanvasController(") == 1
    assert "view=main_window.canvas_view" in source
    assert "main_window.setCentralWidget(main_window.canvas_workspace)" in source
    assert "main_window.setCentralWidget(main_window.scroll_area)" not in source
    assert "main_window.canvas_workspace.controls_widget" in source
    assert "main_window.program_mode_toolbar.insertWidget" in source
    assert "is main_window.program_mode_combo" in source
    # One header row is laid out by Qt layouts (header_strip), not by hand.
    assert "install_header_strip(main_window)" in source
    assert "canvas_workspace_controls_center_spacer" not in source


def test_workspace_widget_state_is_not_part_of_project_persistence() -> None:
    persistence_sources = "\n".join(
        path.read_text(encoding="utf-8")
        for path in Path("screen_selector/selector/persistence").glob("*.py")
    )

    assert "canvas_workspace" not in persistence_sources
