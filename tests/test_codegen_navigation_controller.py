from types import SimpleNamespace
import sys

import pytest
from PySide6.QtGui import QAction
from PySide6.QtCore import Qt
from PySide6.QtWidgets import QWidget, QTabWidget

from ide_interaction.codegen.editor_documents import DocumentStore, EditorDocumentController
from ide_interaction.codegen.editor_host import MonacoEditorHost
from ide_interaction.codegen.gui.code_navigation_controller import CodeNavigationController
from ide_interaction.codegen.gui.navigation_widgets import ObjectsPanel
from ide_interaction.codegen.navigation.contracts import CodeAnchor, CodeLink, NavigationOutcome, ObjectCatalog, ObjectNode, ObjectRef, OwnerCodeAnchor, SourceRange, text_digest
from ide_interaction.codegen.navigation.index import NavigationIndex


class Editor:
    def __init__(self):
        self.commands = []
    def dispatch_command(self, command):
        self.commands.append(command)
    def set_qt_bridge(self, bridge):
        self.bridge = bridge


@pytest.fixture
def surface(qtbot, tmp_path, monkeypatch):
    from ide_interaction.codegen.editor_host.configuration import MonacoLanguageServiceRegistry
    import ide_interaction.codegen.editor_host.monaco_host as host_module
    monkeypatch.setattr(host_module, "build_python_lsp_provider", lambda: None)
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    widget = QWidget()
    qtbot.addWidget(widget)
    widget.project_panel = QWidget(widget)
    widget.project_tabs = QTabWidget(widget)
    widget.objects_panel = ObjectsPanel(widget)
    widget.project_tabs.addTab(QWidget(), "Files")
    widget.project_tabs.addTab(widget.objects_panel, "Objects")
    widget.navigation_back_action = QAction(widget)
    widget.navigation_forward_action = QAction(widget)
    widget._document_store = DocumentStore()
    editor = Editor()
    host = MonacoEditorHost(editor=editor, document_store=widget._document_store,
                            language_service_registry=MonacoLanguageServiceRegistry())
    host.initialize()
    documents = EditorDocumentController(host=host, store=widget._document_store)
    widget.editor_session_controller = SimpleNamespace(host=host, active_snapshot=host.snapshot,
                                                        open_path=documents.open_path)
    controller = CodeNavigationController(widget)
    controller.root = tmp_path
    ref = ObjectRef("project", "element", "uuid")
    node = ObjectNode(ref, "Region")
    controller.index = NavigationIndex(ObjectCatalog("project", (node,)))
    controller.panel.set_index(controller.index)
    yield widget, controller, host, editor, ref
    controller.close()


def acknowledge(editor, command, success=True):
    editor.bridge.postEvent({"type": "rangeRevealed", "payload": {**command["request"], "success": success}})


def test_dirty_navigation_preserves_buffer_and_records_only_acknowledged_jump(surface, tmp_path):
    widget, controller, host, editor, ref = surface
    path = tmp_path / "main.py"
    path.write_text("disk text", encoding="utf-8")
    dirty = "# dirty\nmask = 1\n"
    snapshot = host.set_text(dirty, file_path=path, clean=False)
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(2, 1, 2, 9), text_digest(dirty)), "read", "python_ast")
    controller.show_from_selector(ref)
    controller.open_code(link)
    assert not controller.history.points
    command = next(value for value in reversed(editor.commands) if value["type"] == "revealRange")
    acknowledge(editor, command)
    assert widget._document_store.document_snapshot(snapshot.document_id).current_text == dirty
    assert widget._document_store.document_snapshot(snapshot.document_id).dirty
    assert controller.history.points[0].object_ref == ref
    assert controller.history.points[-1].anchor.range.start_line == 2
    assert path.read_text(encoding="utf-8") == "disk text"


def test_stale_link_never_opens_at_old_line(surface, tmp_path, monkeypatch):
    _widget, controller, host, editor, ref = surface
    path = tmp_path / "main.py"
    path.write_text("mask = 1\n", encoding="utf-8")
    host.set_text("# inserted\nmask = 1\n", file_path=path, clean=False)
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(1, 1, 1, 9), text_digest("mask = 1\n")), "read", "generated")
    monkeypatch.setattr(controller, "refresh", lambda: None)
    controller.open_code(link)
    assert not any(command["type"] == "revealRange" for command in editor.commands)
    assert not controller.history.points


def test_failed_reveal_and_foreign_project_never_enter_history(surface, tmp_path):
    _widget, controller, host, editor, ref = surface
    path = tmp_path / "main.py"
    path.write_text("text\n", encoding="utf-8")
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(1, 1, 1, 5), text_digest("text\n")), "read", "generated")
    controller.open_code(link)
    command = next(value for value in reversed(editor.commands) if value["type"] == "revealRange")
    acknowledge(editor, command, success=False)
    assert not controller.history.points
    before = len(editor.commands)
    controller.reveal_object(ObjectRef("foreign", "element", "uuid"))
    assert len(editor.commands) == before


def test_common_list_opens_for_one_link_without_implicit_navigation(surface, tmp_path):
    _widget, controller, _host, editor, ref = surface
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(1, 1, 1, 2), text_digest("x")), "read", "generated")
    controller.index = NavigationIndex(controller.index.catalog, (link,))
    before = len(editor.commands)
    controller.show_object(ref)
    assert controller.dialog.isVisible()
    assert len(editor.commands) == before


def test_owner_code_routes_to_exact_owner_and_never_opens_a_file(surface):
    _widget, controller, _host, editor, ref = surface
    operation = ObjectRef(ref.project_id, "operation", '["run","node"]', "digest")
    revealed = []
    controller.adapter = SimpleNamespace(reveal=lambda value: revealed.append(value) or NavigationOutcome("revealed"))
    anchor = OwnerCodeAnchor(operation, SourceRange(1, 1, 1, 5), text_digest("text"), "Код операции", "text")
    before = len(editor.commands)
    controller.open_code(CodeLink(ref, anchor, "implementation", "owner_snapshot", indirect=True))
    assert revealed == [operation] and len(editor.commands) == before
    assert controller.history.points[-1].object_ref == operation


def test_manual_link_rejects_stale_selection_after_buffer_change(surface, tmp_path):
    widget, controller, host, _editor, ref = surface
    snapshot = host.set_text("mask = 1\n", file_path=tmp_path / "main.py", clean=False)
    widget._document_store.set_active_selection(selected_text="mask", start=0, end=4)
    widget._document_store.update_document_text(snapshot.document_id, "other = 1\n")
    controller._save_selection_link(ref, host.snapshot())
    assert not (tmp_path / ".screph/object_links.json").exists()


def test_selector_registry_never_routes_to_a_destroyed_window(qtbot):
    from shiboken6 import delete
    from ide_interaction.codegen.navigation.registry import selector_for_project
    from screen_selector.selector.application.code_navigation import install_code_navigation
    window = QWidget()
    window.canvas_controller = SimpleNamespace(data_manager=SimpleNamespace(current_project_id="lifecycle-project"))
    adapter = install_code_navigation(window)
    assert selector_for_project("lifecycle-project") is adapter
    delete(window)
    # Keep the Python adapter alive deliberately: QObject destruction, rather
    # than a future garbage-collection pass, must retire the endpoint.
    assert adapter is not None and selector_for_project("lifecycle-project") is None


def test_inline_links_group_sources_and_reveal_selected_object_from_code(surface, tmp_path, qtbot, monkeypatch):
    widget, controller, host, editor, region = surface
    model = ObjectRef(region.project_id, "model", "model-id", "revision-7")
    text = "mask = result; model = trained\nconsume(mask)\n"
    snapshot = host.set_text(text, file_path=tmp_path / "main.py", clean=False)
    widget._document_store.set_active_selection(selected_text="", start=len(text) - 1, end=len(text) - 1)
    catalog = ObjectCatalog(region.project_id, (ObjectNode(region, "Region"), ObjectNode(model, "Model M7")))
    first = CodeLink(region, CodeAnchor("main.py", SourceRange(1, 8, 1, 14), text_digest(text)), "output_use", "python_ast")
    second = CodeLink(model, CodeAnchor("main.py", SourceRange(1, 23, 1, 30), text_digest(text)), "read", "manual")
    repeated = CodeLink(region, first.anchor, "read", "python_ast")
    stale = CodeLink(region, CodeAnchor("main.py", SourceRange(2, 1, 2, 8), text_digest("old text")), "read", "generated")
    monkeypatch.setattr(controller, "_ensure_client", lambda: None)
    controller._indexed(SimpleNamespace(ok=True, value=NavigationIndex(catalog, (first, second, repeated, stale))))
    command = next(value for value in reversed(editor.commands) if value["type"] == "setNavigationLinks")
    assert len(command["links"]) == 1
    assert command["links"][0]["line"] == 1
    assert "Region" in command["links"][0]["title"] and "Model M7" in command["links"][0]["title"]
    assert "revision-7" in command["links"][0]["tooltip"]
    before = len(editor.commands)
    controller._publish_inline_links()
    assert len(editor.commands) == before  # Tab snapshots do not churn CodeLens.

    revealed = []
    controller.adapter = SimpleNamespace(reveal=lambda ref: revealed.append(ref) or NavigationOutcome("revealed"))
    editor.bridge.postEvent({"type": "domainNavigationRequested", "payload": {
        **host.bridge.document_binding(snapshot.document_id), "line": 1, "column": 8, "inline": True,
    }})
    assert controller.dialog.isVisible() and not revealed
    assert controller.dialog.model.rowCount() == 3
    assert controller.dialog.model.index(1, 1).data() == "Model M7"
    controller.dialog.table.setCurrentIndex(controller.dialog.model.index(1, 0))
    qtbot.mouseClick(controller.dialog.reveal_button, Qt.MouseButton.LeftButton)
    assert revealed == [model]
    assert controller.history.points[0].anchor.range.start_line == 1
    assert controller.history.points[-1].object_ref == model
    assert host.snapshot().current_text == text and host.snapshot().dirty


def test_inline_links_clear_on_edit_and_reject_previous_buffer_ranges(surface, tmp_path, monkeypatch):
    _widget, controller, host, editor, ref = surface
    snapshot = host.set_text("mask = 1\n", file_path=tmp_path / "main.py", clean=False)
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(1, 1, 1, 5), text_digest(snapshot.current_text)), "read", "generated")
    index = NavigationIndex(controller.index.catalog, (link,))
    monkeypatch.setattr(controller, "_ensure_client", lambda: None)
    controller._indexed(SimpleNamespace(ok=True, value=index))
    binding = host.bridge.document_binding(snapshot.document_id)
    editor.bridge.postEvent({"type": "documentChanged", "payload": {**binding, "text": "# changed\nmask = 1\n"}})
    command = next(value for value in reversed(editor.commands) if value["type"] == "setNavigationLinks")
    assert command["links"] == []
    assert controller.debounce.isActive()
    # Even if a previous producer map is supplied again, its old digest is
    # never painted onto the current buffer.
    controller.debounce.stop()
    controller._indexed(SimpleNamespace(ok=True, value=index))
    assert editor.commands[-1]["type"] == "setNavigationLinks" and editor.commands[-1]["links"] == []
    before = len(controller.history.points)
    editor.bridge.postEvent({"type": "domainNavigationRequested", "payload": {**binding, "line": 1, "column": 1, "inline": True}})
    assert not controller.dialog.isVisible() and len(controller.history.points) == before


def test_snapshot_after_host_text_replacement_requests_new_navigation_index(surface, tmp_path, monkeypatch):
    _widget, controller, host, editor, ref = surface
    snapshot = host.set_text("mask = 1\n", file_path=tmp_path / "main.py", clean=False)
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(1, 1, 1, 5), text_digest(snapshot.current_text)), "read", "generated")
    monkeypatch.setattr(controller, "_ensure_client", lambda: None)
    controller._indexed(SimpleNamespace(ok=True, value=NavigationIndex(controller.index.catalog, (link,))))
    controller._document_versions[snapshot.document_id] = (snapshot.file_path, snapshot.version)
    replacement = host.set_text("# inserted\nmask = 1\n", file_path=tmp_path / "main.py", clean=False)
    editor.bridge.postEvent({"type": "snapshot", "payload": {
        **host.bridge.document_binding(replacement.document_id), "text": replacement.current_text,
    }})
    assert controller.debounce.isActive()
    assert not controller._inline_current
    assert editor.commands[-1]["links"] == []


def test_many_long_object_names_fit_monaco_utf16_marker_limits(surface, tmp_path, monkeypatch):
    _widget, controller, host, editor, ref = surface
    snapshot = host.set_text("mask", file_path=tmp_path / "main.py", clean=False)
    refs = [ObjectRef(ref.project_id, "model", f"model-{number}") for number in range(14)]
    catalog = ObjectCatalog(ref.project_id, tuple(ObjectNode(value, "😀" * 240) for value in refs))
    anchor = CodeAnchor("main.py", SourceRange(1, 1, 1, 5), text_digest(snapshot.current_text))
    links = tuple(CodeLink(value, anchor, "read", "manual") for value in refs)
    monkeypatch.setattr(controller, "_ensure_client", lambda: None)
    controller._indexed(SimpleNamespace(ok=True, value=NavigationIndex(catalog, links)))
    marker = editor.commands[-1]["links"][0]
    assert len(marker["title"].encode("utf-16-le")) // 2 <= 512
    assert len(marker["tooltip"].encode("utf-16-le")) // 2 <= 2048
    assert "(+12)" in marker["title"]


def test_reverse_navigation_failure_is_visible_without_opening_objects_tab(surface, tmp_path, qtbot):
    widget, controller, host, _editor, ref = surface
    snapshot = host.set_text("mask\nother", file_path=tmp_path / "main.py", clean=False)
    widget._document_store.set_active_selection(selected_text="", start=7, end=7)
    link = CodeLink(ref, CodeAnchor("main.py", SourceRange(1, 1, 1, 5), text_digest(snapshot.current_text)), "read", "manual")
    controller.index = NavigationIndex(controller.index.catalog, (link,))
    controller.adapter = SimpleNamespace(reveal=lambda value: NavigationOutcome("missing", "Источник удалён"))
    controller._show_context({"documentId": snapshot.document_id, "documentVersion": snapshot.version,
                              "line": 1, "column": 1, "inline": True})
    assert widget.project_tabs.currentIndex() == 0
    qtbot.mouseClick(controller.dialog.reveal_button, Qt.MouseButton.LeftButton)
    assert controller.dialog.isVisible()
    assert controller.dialog.status_label.text() == "Источник удалён"
    assert not controller.history.points
    controller.adapter = SimpleNamespace(reveal=lambda value: NavigationOutcome("revealed"))
    qtbot.mouseClick(controller.dialog.reveal_button, Qt.MouseButton.LeftButton)
    assert controller.history.points[0].anchor.range.start_line == 1


@pytest.mark.skipif(sys.platform != "win32", reason="Windows directory watchers block rename")
def test_navigation_releases_archived_python_watchers_before_resave_and_keeps_working_watch(surface, tmp_path, qtbot):
    _widget, controller, _host, _editor, _ref = surface
    artifact_root = tmp_path / "SCREPH_SOURCE_PROJECT" / "revision_artifacts"
    archived = artifact_root / "agent_documents" / "v2" / "archive" / "sha256" / "ab" / "snapshot.py"
    archived.parent.mkdir(parents=True)
    archived.write_text("snapshot = 1\n", encoding="utf-8")
    working = tmp_path / "cv_methods" / "current.py"
    working.parent.mkdir()
    working.write_text("current = 1\n", encoding="utf-8")

    # Simulate a controller which watched the archived source before the
    # navigation index was refreshed by a new delivery.
    assert controller.watcher.addPath(str(archived.parent))
    assert str(archived.parent) in controller.watcher.directories()
    controller.index = NavigationIndex(
        controller.index.catalog,
        source_paths=(archived.relative_to(tmp_path).as_posix(), working.relative_to(tmp_path).as_posix()),
    )
    controller._watch_sources()

    assert str(archived.parent) not in controller.watcher.directories()
    assert str(working.parent) in controller.watcher.directories()
    assert str(working) in controller.watcher.files()
    artifact_root.rename(artifact_root.with_name("revision_artifacts.__previous"))

    controller.debounce.stop()
    with qtbot.waitSignal(controller.watcher.fileChanged, timeout=3000) as changed:
        working.write_text("current = 2\n", encoding="utf-8")
    assert changed.args == [str(working)]
    assert controller.debounce.isActive()
