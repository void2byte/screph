"""Live Screph Code workspace-layout journey without agent or model execution."""

from __future__ import annotations

from pathlib import Path

from PySide6.QtCore import QPoint, Qt
from PySide6.QtTest import QTest

from .base import PrerequisiteUnavailable


FIXTURE_TEXT = """value = 3
print(value)
"""


def _restore_file(path: Path, payload: bytes | None) -> None:
    if payload is None:
        path.unlink(missing_ok=True)
        return
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(payload)


def _close_window(window) -> None:
    if window is None:
        return
    try:
        window.close()
    except RuntimeError:
        pass


def _window_screenshot(ex, window, name: str) -> str:
    path = ex.output / f"{name}.png"
    if not window.grab().save(str(path)):
        raise RuntimeError("Could not save the Screph Code workspace screenshot")
    return str(path)


def _footer_button(dock, index: int):
    """Return the actual footer button for an output-page action.

    The page tab bar is intentionally hidden; this keeps the live journey on
    the same controls a person can use, rather than driving QTabWidget state.
    """
    action = dock.output_actions[index]
    button = dock.footer.widgetForAction(action)
    if button is None:
        raise AssertionError(f"Output footer has no button for page {index}")
    if not button.isVisible():
        raise AssertionError(f"Output footer button for page {index} is not visible")
    return button


def _click_footer_page(dock, index: int) -> None:
    button = _footer_button(dock, index)
    QTest.mouseClick(button, Qt.MouseButton.LeftButton, pos=button.rect().center())


def code_workspace_ux(ex):
    """Exercise the public file entrypoint and visible Qt-style workspace chrome."""
    from PySide6.QtWidgets import QApplication
    from ide_interaction.codegen.editor_host.monaco_widget import (
        inspect_monaco_widget_prerequisites,
    )
    from ide_interaction.codegen.gui.codegen_window import CodegenWindow
    from ide_interaction.codegen.local_state_service import get_codegen_local_state_path
    from ide_interaction.codegen.workspace_entry import open_codegen_workspace_file

    if QApplication.platformName() != "windows":
        raise PrerequisiteUnavailable(
            "code.workspace-ux requires the real Windows Qt/Monaco surface"
        )
    if any(
        isinstance(candidate, CodegenWindow)
        for candidate in QApplication.topLevelWidgets()
    ):
        raise PrerequisiteUnavailable(
            "Close an existing Screph Code window before running code.workspace-ux"
        )
    if not inspect_monaco_widget_prerequisites().ready_for_runtime:
        raise PrerequisiteUnavailable(
            "Prepared local QtWebEngine and Monaco assets are required"
        )

    workspace = ex.output / "workspace"
    workspace.mkdir()
    source = workspace / "layout_fixture.py"
    source.write_text(FIXTURE_TEXT, encoding="utf-8")

    local_state_path = Path(get_codegen_local_state_path())
    local_state_before = (
        local_state_path.read_bytes() if local_state_path.is_file() else None
    )
    window = open_codegen_workspace_file(
        workspace,
        source,
        settings_manager=ex.selector.settings_manager,
    )
    state_restored = {"done": False}

    def restore_state(*_args) -> None:
        if not state_restored["done"]:
            _restore_file(local_state_path, local_state_before)
            state_restored["done"] = True

    window.destroyed.connect(restore_state)
    ex.defer(_close_window, window)
    widget = window.codegen_widget
    host = widget.editor_session_controller.host
    window.resize(1100, 740)
    window.show()
    window.raise_()
    window.activateWindow()

    yield ex.wait(
        lambda: bool(host.bridge.is_ready and host.bridge.applied_configuration),
        "Monaco is ready and has applied its configuration",
        30,
    )
    yield ex.wait(
        lambda: widget.editor_session_controller.is_bound_to_path(source),
        "The public workspace entrypoint opened the existing file in Monaco",
        20,
    )
    snapshot = widget.editor_session_controller.active_snapshot()
    ex.check(
        "Monaco document belongs to the owned workspace fixture",
        str(source.resolve()),
        str(Path(snapshot.file_path).resolve()) if snapshot and snapshot.file_path else "",
        matches=bool(snapshot and snapshot.file_path and Path(snapshot.file_path).resolve() == source.resolve()),
    )
    ex.check(
        "Fixture text is present in Monaco",
        FIXTURE_TEXT,
        snapshot.current_text if snapshot else "",
        matches=bool(snapshot and snapshot.current_text == FIXTURE_TEXT),
    )
    ex.check(
        "No agent request was started",
        False,
        widget._tasks.any_running(),
        matches=not widget._tasks.any_running(),
    )

    yield ex.settle()
    viewport_1100 = window.width() >= 1100 and window.height() >= 740
    ex.check("Workspace uses the supported 1100×740 viewport", True, viewport_1100, matches=viewport_1100)
    editor_view = widget.result_text.widget()
    editor_visible = editor_view.isVisible()
    ex.check("Central Monaco editor is visible", True, editor_visible, matches=editor_visible)
    useful_editor_height = editor_view.height() >= editor_view.fontMetrics().lineSpacing() * 5
    ex.check("Central Monaco editor has useful height", True, useful_editor_height, matches=useful_editor_height)

    dock = window.runtime_console_dock
    tools = widget.workspace_tools_tabs
    toggle_dock = window._runtime_console_toggle
    if not dock.isVisible():
        toggle_dock.trigger()
        yield ex.wait(dock.isVisible, "View menu showed the bottom tools dock", 5)
    ex.check(
        "Bottom dock contains the workspace tools host",
        "codegenWorkspaceTools",
        dock.widget().objectName() if dock.widget() is not None else "",
        matches=dock.widget() is tools,
    )
    center_host = widget.workspace_center_host
    dock_top_left = dock.mapToGlobal(QPoint(0, 0))
    center_top_left = center_host.mapToGlobal(QPoint(0, 0))
    dock_inside_center = (
        center_top_left.x() <= dock_top_left.x()
        and dock_top_left.x() + dock.width()
        <= center_top_left.x() + center_host.width()
    )
    # The journal's own screenshot shows the Selector. Keep the Code window
    # and the compared rectangles, so a failure of this layout check can be
    # read without running the scenario again.
    if ex.parameters.get("screenshots", True):
        window.grab().save(str(ex.output / "code-window.png"))
    ex.check(
        "Bottom tools dock is bounded by the center workspace",
        True,
        dock_inside_center if dock_inside_center else {
            "dock": [dock_top_left.x(), dock.width()],
            "center": [center_top_left.x(), center_host.width()],
            "window": [window.width(), window.height()],
            # The dock takes the largest minimum of all its pages.
            "page_minimums": {tools.tabText(index): tools.widget(index).minimumSizeHint().width()
                              for index in range(tools.count())},
        },
        matches=dock_inside_center,
    )
    code_height = widget.code_panel.height()
    side_panels_full_height = (
        widget.project_panel.height() > code_height
        and widget.agent_panel.height() > code_height
    )
    ex.check(
        "Explorer and agent panels remain taller than the center editor",
        True,
        side_panels_full_height,
        matches=side_panels_full_height,
    )

    footer = dock.footer
    runtime_index = widget._tools_runtime_index
    runtime_button = _footer_button(dock, runtime_index)
    ex.check(
        "Visible output footer controls the bottom workspace tools",
        True,
        footer.isVisible() and runtime_button.isVisible(),
        matches=footer.isVisible() and runtime_button.isVisible(),
    )
    if dock.isHidden() or tools.currentIndex() != runtime_index:
        _click_footer_page(dock, runtime_index)
        yield ex.wait(
            lambda: dock.isVisible() and tools.currentIndex() == runtime_index,
            "Footer opens the Runtime output page",
            5,
        )
    _click_footer_page(dock, runtime_index)
    yield ex.wait(dock.isHidden, "Clicking the current footer page hides the output dock", 5)
    ex.check(
        "Output footer remains available when its dock is hidden",
        True,
        footer.isVisible(),
        matches=footer.isVisible(),
    )
    _click_footer_page(dock, runtime_index)
    yield ex.wait(
        lambda: dock.isVisible() and tools.currentIndex() == runtime_index,
        "Footer reopens the hidden Runtime output page",
        5,
    )

    QTest.mouseClick(dock.close_button, Qt.MouseButton.LeftButton, pos=dock.close_button.rect().center())
    yield ex.wait(dock.isHidden, "Output header close button hides the dock", 5)
    ex.check(
        "Footer remains visible after the output header closes the dock",
        True,
        footer.isVisible(),
        matches=footer.isVisible(),
    )
    _click_footer_page(dock, runtime_index)
    yield ex.wait(dock.isVisible, "Footer reopens the dock after header close", 5)

    # At 1100 pixels some footer actions may overflow.  Keep the small-window
    # geometry evidence here, then select every page with visible real buttons
    # at the normal viewport where all six controls fit.
    compact_screenshot = _window_screenshot(ex, window, "code-workspace-ux-1100x740")
    window.resize(1440, 900)
    yield ex.settle(0.3)
    for name in ("runtime", "plan", "tasks", "requests", "changes", "materials"):
        expected_index = getattr(widget, "_tools_" + name + "_index")
        # Runtime was exercised through its visible footer button above.  A
        # second click on the selected page deliberately closes the dock.
        if tools.currentIndex() != expected_index or dock.isHidden():
            _click_footer_page(dock, expected_index)
        yield ex.wait(
            lambda index=expected_index: dock.isVisible() and tools.currentIndex() == index,
            f"Footer selects {name}",
            5,
        )
        ex.check(
            f"Footer selects {name}",
            expected_index,
            tools.currentIndex(),
            matches=tools.currentIndex() == expected_index,
        )
        ex.check(
            f"Monaco remains visible while {name} is selected",
            True,
            editor_view.isVisible(),
            matches=editor_view.isVisible(),
        )

    maximize_height = dock.height()
    QTest.mouseClick(dock.maximize_button, Qt.MouseButton.LeftButton, pos=dock.maximize_button.rect().center())
    yield ex.wait(lambda: not widget.code_panel.isVisible(), "Output maximize hides the center editor", 5)
    ex.check(
        "Output maximize leaves the explorer and agent panels visible",
        True,
        widget.project_panel.isVisible() and widget.agent_panel.isVisible(),
        matches=widget.project_panel.isVisible() and widget.agent_panel.isVisible(),
    )
    QTest.mouseClick(dock.maximize_button, Qt.MouseButton.LeftButton, pos=dock.maximize_button.rect().center())
    yield ex.wait(widget.code_panel.isVisible, "Output restore returns the center editor", 5)
    ex.check(
        "Output restore keeps the saved dock height",
        True,
        dock.normal_height() == maximize_height,
        matches=dock.normal_height() == maximize_height,
    )

    for panel in (widget.project_panel, widget.agent_panel):
        action = widget.workspace_panel_actions[panel.objectName()]
        action.trigger()
        yield ex.wait(panel.isHidden, f"View menu hides {panel.objectName()}", 5)
        action.trigger()
        yield ex.wait(panel.isVisible, f"View menu restores {panel.objectName()}", 5)
        ex.check(
            f"View menu restores {panel.objectName()}",
            True,
            panel.isVisible(),
            matches=panel.isVisible(),
        )

    toggle_dock.trigger()
    yield ex.wait(dock.isHidden, "View menu hides the bottom tools dock", 5)
    ex.check(
        "Monaco remains visible when tools dock is hidden",
        True,
        editor_view.isVisible(),
        matches=editor_view.isVisible(),
    )
    toggle_dock.trigger()
    yield ex.wait(dock.isVisible, "View menu restores the bottom tools dock", 5)

    save_calls = []
    widget.save_file_btn.clicked.connect(lambda: save_calls.append("clicked"))
    editor_focus = editor_view.focusProxy() or editor_view
    editor_focus.setFocus()
    QTest.keyClick(editor_focus, Qt.Key.Key_S, Qt.KeyboardModifier.ControlModifier)
    yield ex.wait(lambda: len(save_calls) == 1, "Ctrl+S reaches the workspace Save command from Monaco", 5)
    ex.check("Ctrl+S invokes Save once", 1, len(save_calls), matches=len(save_calls) == 1)

    editor_focus.setFocus()
    QTest.keyClick(editor_focus, Qt.Key.Key_J, Qt.KeyboardModifier.ControlModifier)
    yield ex.wait(dock.isHidden, "Ctrl+J hides the bottom tools dock from Monaco", 5)
    ex.check("Ctrl+J hides the bottom tools dock once", True, dock.isHidden(), matches=dock.isHidden())
    toggle_dock.trigger()
    yield ex.wait(dock.isVisible, "View menu restores the tools dock after Ctrl+J", 5)

    normal_screenshot = _window_screenshot(ex, window, "code-workspace-ux-1440x900")
    normal_editor_visible = editor_view.isVisible()
    ex.check("Central Monaco remains visible at normal viewport", True, normal_editor_visible, matches=normal_editor_visible)
    ex.final_evidence.update(
        code_workspace_window_screenshots=[compact_screenshot, normal_screenshot],
        fixture=str(source),
        viewport=[window.width(), window.height()],
        tool_tabs=[tools.tabText(index) for index in range(tools.count())],
        footer_actions=[action.text() for action in dock.output_actions],
        agent_tasks_running=widget._tasks.any_running(),
        model_dispatch="not_requested",
    )

    window.close()
    yield ex.wait(
        lambda: state_restored["done"],
        "Screph Code closed and restored the owned workspace state",
        15,
    )
