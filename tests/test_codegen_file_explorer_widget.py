from pathlib import Path

import pytest

from PySide6.QtWidgets import QApplication

from ide_interaction.codegen.gui.explorer.file_explorer_widget import FileExplorerWidget


pytestmark = pytest.mark.usefixtures("qt_application")


@pytest.fixture(autouse=True)
def _isolate_codegen_local_state(monkeypatch, tmp_path):
    monkeypatch.setenv("SCREPH_CONFIG_DIR", str(tmp_path))
    FileExplorerWidget._SHARED_LOCAL_STATE = None
    FileExplorerWidget._LOCAL_STATE_FACTORY = None
    yield
    FileExplorerWidget._SHARED_LOCAL_STATE = None
    FileExplorerWidget._LOCAL_STATE_FACTORY = None


def test_file_explorer_exposes_interactive_header_and_columns(tmp_path, qtbot):
    widget = FileExplorerWidget()
    qtbot.addWidget(widget)

    assert widget._view.isHeaderHidden() is False
    assert widget._view.isSortingEnabled() is True
    assert widget._view.header().sectionsMovable() is True
    assert widget._view.header().sectionsClickable() is True
    assert widget._view.header().isSortIndicatorShown() is True
    assert (
        widget._view.header().sectionResizeMode(0)
        == widget._view.header().ResizeMode.Interactive
    )
    assert widget._columns_btn.toolTip() == "Колонки и сортировка"
    assert (
        widget._view.selectionBehavior()
        == widget._view.SelectionBehavior.SelectRows
    )


def test_file_explorer_persists_column_visibility_and_order(tmp_path, qtbot, qt_application):
    widget = FileExplorerWidget()
    qtbot.addWidget(widget)
    root = tmp_path / "project"
    root.mkdir()
    (root / "main.py").write_text("print('ok')", encoding="utf-8")
    widget.set_root_path(root)
    qt_application.processEvents()

    widget._toggle_column_visibility(2, False)
    widget._view.header().moveSection(3, 1)
    widget._save_header_state()

    restored = FileExplorerWidget()
    qtbot.addWidget(restored)
    restored.set_root_path(root)
    qt_application.processEvents()

    assert restored._view.isColumnHidden(2) is True
    assert restored._view.header().visualIndex(3) == 1


def test_file_explorer_keeps_name_column_visible(tmp_path, qtbot):
    widget = FileExplorerWidget()
    qtbot.addWidget(widget)
    widget._toggle_column_visibility(0, False)

    assert widget._view.isColumnHidden(0) is False
