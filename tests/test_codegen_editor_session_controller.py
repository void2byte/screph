from pathlib import Path
from types import SimpleNamespace
import json
import pytest

from PySide6.QtWidgets import QApplication, QTabBar, QWidget

from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host import MonacoEditorHost
from ide_interaction.codegen.gui.editor_session_controller import (
    CodegenEditorSessionController,
)


pytestmark = pytest.mark.usefixtures("qt_application")


class _FakeMonacoEditor:
    def __init__(self) -> None:
        self.commands = []
        self.qt_bridge = None

    def dispatch_command(self, command):
        self.commands.append(command)

    def set_qt_bridge(self, qt_bridge) -> None:
        self.qt_bridge = qt_bridge


def _controller(monkeypatch, tmp_path):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    # These fake-editor tests own document/session state, not the real LSP
    # lifecycle exercised by test_codegen_external_lsp/test_codegen_lsp_shutdown.
    monkeypatch.setattr(
        "ide_interaction.codegen.editor_host.monaco_host.build_python_lsp_provider",
        lambda: None,
    )
    store = DocumentStore()
    host = MonacoEditorHost(editor=_FakeMonacoEditor(), document_store=store)
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.editor_session_controller.inspect_editor_host_selection",
        lambda **_kwargs: SimpleNamespace(
            selected_host="monaco",
            requested=True,
            monaco_ready=True,
            widget_supported=True,
            reasons=("monaco_ready",),
        ),
    )
    monkeypatch.setattr(
        "ide_interaction.codegen.gui.editor_session_controller.create_editor_host",
        lambda **_kwargs: host,
    )
    parent = QWidget()
    tabs = QTabBar(parent)
    active = []
    statuses = []
    selected_paths = []
    controller = CodegenEditorSessionController(
        parent=parent,
        editor=host.editor,
        document_tabs=tabs,
        document_store=store,
        default_projects_dir=tmp_path,
        translate=lambda text: text,
        on_active_document=active.append,
        set_status=lambda text, **kwargs: statuses.append((text, kwargs)),
        select_explorer_path=selected_paths.append,
    )
    return controller, store, tabs, active


def test_editor_session_controller_tracks_tabs_and_dirty_labels(monkeypatch, tmp_path, qtbot):
    controller, store, tabs, active = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    first_path = tmp_path / "first.py"
    second_path = tmp_path / "second.py"

    controller.initialize()
    first = controller.set_text("first", file_path=first_path, clean=True)
    published = next(c["document"] for c in reversed(controller.host.editor.commands) if c["type"] == "openDocument")
    second = controller.set_text("second", file_path=second_path, clean=True)
    controller.host.qt_bridge.postEvent(json.dumps({"type":"documentChanged", "payload":{**published, "text":"late first edit"}}))
    first_index = next(index for index in range(tabs.count()) if tabs.tabData(index) == first.document_id)
    assert tabs.tabText(first_index) == "first.py *"
    assert store.active_document_id == second.document_id
    store.activate_document(first.document_id)
    dirty = store.update_active_text("first changed")
    controller.refresh_tabs()

    first_index = next(
        index
        for index in range(tabs.count())
        if tabs.tabData(index) == first.document_id
    )
    assert tabs.tabText(first_index) == "first.py *"
    assert tabs.count() == 3

    controller.on_tab_changed(first_index)

    assert controller.active_snapshot().document_id == first.document_id
    assert controller.active_text() == "first changed"
    assert active[-1].document_id == first.document_id
    assert dirty.dirty is True
    assert second.document_id != first.document_id


def test_editor_session_controller_routes_diff_to_monaco_host(monkeypatch, tmp_path):
    controller, store, _tabs, _active = _controller(monkeypatch, tmp_path)
    controller.initialize()

    controller.show_diff(
        original_text="before",
        modified_text="after",
        file_path=Path("demo.py"),
        title="Change",
    )

    assert store.diff_preview is not None
    assert store.diff_preview.title == "Change"
    assert any(
        command.get("type") == "showDiff"
        for command in controller.host.editor.commands
    )


def test_editor_language_refresh_translates_automatic_titles_and_preserves_documents(monkeypatch, tmp_path, qtbot):
    controller, store, tabs, _active = _controller(monkeypatch, tmp_path)
    qtbot.addWidget(controller.parent)
    untitled = controller.initialize()
    named = controller.set_text("user text", file_path=tmp_path / "Мой файл.py", clean=False)
    before = store.snapshots()
    assert tabs.tabText(0) == "Без имени 1"
    controller.translate = lambda source: "Untitled {number}" if source == "Без имени {number}" else source
    controller.refresh_tabs()
    assert tabs.tabText(0) == "Untitled 1"
    assert tabs.tabText(1) == "Мой файл.py *"
    assert store.snapshots() == before
    assert store.active_document_id == named.document_id
    assert tabs.tabData(0) == untitled.document_id
    assert tabs.tabData(tabs.currentIndex()) == named.document_id
