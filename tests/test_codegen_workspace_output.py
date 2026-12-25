from __future__ import annotations

import pytest
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QMainWindow, QToolBar, QWidget

from ide_interaction.codegen.gui.workspace_output import WorkspaceOutputDock
from ide_interaction.codegen.gui.workspace_tabs import CodeWorkspaceTabs


@pytest.fixture
def output_dock(qtbot):
    host = QMainWindow()
    host.resize(900, 700)
    editor = QWidget()
    editor.setObjectName("editor")
    host.setCentralWidget(editor)

    pages = CodeWorkspaceTabs()
    for title in ("Plan", "Tasks", "Changes"):
        pages.addTab(QWidget(), title)

    output = WorkspaceOutputDock(host, pages, editor)
    host.show()
    qtbot.addWidget(host)
    qtbot.wait(0)
    yield host, pages, editor, output
    host.close()


def test_output_actions_mirror_pages_and_toolbar_survives_dock_close(output_dock):
    host, pages, _editor, output = output_dock

    assert len(output.output_actions) == pages.count()
    assert [action.text() for action in output.output_actions] == [
        f"{index + 1} {pages.tabText(index)}"
        for index in range(pages.count())
    ]
    assert [action.shortcut().toString() for action in output.output_actions] == [
        "Alt+1",
        "Alt+2",
        "Alt+3",
    ]

    assert isinstance(output.footer, QToolBar)
    toolbar = output.footer
    assert toolbar.isVisible()

    output.close()

    assert not output.isVisible()
    assert toolbar.isVisible()


def test_output_actions_switch_pages_and_toggle_same_page_visibility(output_dock, qtbot):
    host, pages, _editor, output = output_dock

    output.output_actions[1].trigger()
    assert output.isVisible()
    assert pages.currentIndex() == 1

    output.output_actions[2].trigger()
    assert output.isVisible()
    assert pages.currentIndex() == 2

    output.output_actions[2].trigger()
    assert not output.isVisible()

    output.output_actions[2].trigger()
    assert output.isVisible()
    assert pages.currentIndex() == 2
    output.output_actions[2].trigger()
    assert not output.isVisible()

    host.activateWindow()
    host.raise_()
    host.setFocus()
    qtbot.keyClick(host, Qt.Key.Key_2, Qt.KeyboardModifier.AltModifier)
    qtbot.wait(10)
    assert output.isVisible()
    assert pages.currentIndex() == 1
    assert output.output_actions[1].isChecked()


def test_output_maximize_restore_and_close_restore_editor(output_dock, qtbot):
    _host, _pages, editor, output = output_dock
    normal_height = output.height()

    output.toggle_maximized()
    qtbot.wait(10)
    assert not editor.isVisible()
    assert output.normal_height() == normal_height

    output.toggle_maximized()
    qtbot.wait(10)
    assert editor.isVisible()
    assert output.normal_height() == normal_height

    output.toggle_maximized()
    qtbot.wait(10)
    assert not editor.isVisible()
    output.close()
    qtbot.wait(10)
    assert editor.isVisible()

    output.show()
    qtbot.wait(10)
    assert output.normal_height() == normal_height


def test_output_retranslate_refreshes_page_labels(output_dock):
    _host, pages, _editor, output = output_dock
    pages.setTabText(0, "Updated plan")
    pages.setTabText(1, "Updated tasks")
    pages.setTabText(2, "Updated changes")

    output.retranslate_ui()

    assert [action.text() for action in output.output_actions] == [
        f"{index + 1} {pages.tabText(index)}"
        for index in range(pages.count())
    ]


def test_plugin_pages_are_reachable_and_removed_actions_cannot_select_shifted_pages(output_dock, qtbot):
    from ide_interaction.codegen.plugin_host import _tab_slot, _tab_surface

    host, pages, _editor, output = output_dock
    first, second = QWidget(), QWidget()
    unmount_first = _tab_slot(pages, output.refresh_pages)(first, "Plugin one")
    unmount_second = _tab_slot(pages, output.refresh_pages)(second, "Plugin two")
    first_action, second_action = output.output_actions[-2:]
    output.close()
    qtbot.mouseClick(output.footer.widgetForAction(first_action), Qt.MouseButton.LeftButton)
    assert output.isVisible() and pages.currentWidget() is first
    visibility = _tab_surface(pages, first, output.refresh_pages)
    visibility(False)
    assert not first_action.isVisible()
    output.toggle_page(pages.indexOf(first))
    assert pages.currentWidget() is not first
    visibility(True)
    assert first_action.isVisible()
    unmount_first()
    assert first_action not in output.footer.actions() and first_action not in host.actions()
    assert output.output_actions[-1] is second_action
    output.close()
    qtbot.mouseClick(output.footer.widgetForAction(second_action), Qt.MouseButton.LeftButton)
    assert pages.currentWidget() is second and output.isVisible()
    assert second_action.shortcut().toString() == "Alt+4"
    unmount_second()
    assert len(output.output_actions) == pages.count() == 3
