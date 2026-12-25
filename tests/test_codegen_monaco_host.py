from pathlib import Path
import shutil
import uuid

import pytest

from ide_interaction.codegen.editor_documents import DirtyDocumentError, DocumentStore
from ide_interaction.codegen.editor_host import (
    MonacoEditorConfiguration,
    MonacoEditorHost,
)


class _FakeMonacoEditor:
    def __init__(self) -> None:
        self.commands = []
        self.qt_bridge = None

    def dispatch_command(self, command):
        self.commands.append(command)

    def set_qt_bridge(self, qt_bridge) -> None:
        self.qt_bridge = qt_bridge


class _FakeExternalLspController:
    def __init__(self) -> None:
        self.closed_uris = []

    def handle_bridge_event(self, _event) -> None:
        return None

    def close_document(self, uri) -> None:
        self.closed_uris.append(uri)


def _make_workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_monaco_host_set_text_updates_store_and_dispatches_open_document(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    editor = _FakeMonacoEditor()
    store = DocumentStore()
    host = MonacoEditorHost(editor=editor, document_store=store)
    root = _make_workspace_temp_dir("monaco-host-")
    target = root / "demo.py"

    try:
        snapshot = host.set_text("print('hello')", file_path=target, clean=True)

        assert editor.qt_bridge is host.qt_bridge
        assert snapshot.current_text == "print('hello')"
        assert snapshot.file_path == str(target.resolve())
        open_command = next(
            command
            for command in editor.commands
            if command.get("type") == "openDocument"
        )
        assert open_command["document"]["language"] == "python"
        assert [command["type"] for command in editor.commands[-2:]] == [
            "setDiagnostics",
            "setDecorations",
        ]
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_monaco_host_capture_selection_reads_bridge_state(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    store = DocumentStore()
    host = MonacoEditorHost(editor=_FakeMonacoEditor(), document_store=store)
    host.set_text("abcdef", clean=True)

    host.bridge.handle_event(
        {
            "type": "selectionChanged",
            "payload": {"documentId": host.snapshot().document_id, "uri": host.snapshot().uri,
                        "selectedText": "bcd", "start": 1, "end": 4},
        }
    )

    assert host.capture_selection() == "bcd"


def test_monaco_host_configures_the_single_editor_and_publishes_capabilities(
    monkeypatch,
):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    editor = _FakeMonacoEditor()
    host = MonacoEditorHost(editor=editor, document_store=DocumentStore())
    configuration = MonacoEditorConfiguration(theme="vs", font_size=18)

    returned = host.configure_editor(configuration)

    assert returned is configuration
    command = editor.commands[-1]
    assert command["type"] == "configureEditor"
    assert command["configuration"]["theme"] == "vs"
    assert command["configuration"]["fontSize"] == 18
    assert host.language_service_capabilities()


def test_monaco_host_retranslates_python_owned_navigation_label(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    editor = _FakeMonacoEditor()
    host = MonacoEditorHost(editor=editor, document_store=DocumentStore())

    host.set_navigation_labels(show_linked_objects="Связанные объекты")

    assert editor.commands[-1] == {
        "type": "configureNavigation",
        "labels": {"showLinkedObjects": "Связанные объекты"},
    }
    monkeypatch.setattr(
        MonacoEditorHost,
        "_translated_navigation_label",
        staticmethod(lambda: "Objets liés"),
    )

    host.retranslate_ui()

    assert editor.commands[-1] == {
        "type": "configureNavigation",
        "labels": {"showLinkedObjects": "Objets liés"},
    }


def test_monaco_host_publishes_one_bound_inline_navigation_link_per_line(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    editor = _FakeMonacoEditor()
    store = DocumentStore()
    host = MonacoEditorHost(editor=editor, document_store=store)
    snapshot = host.set_text("😀 item\n", file_path="main.py", clean=True)

    host.set_navigation_links(
        snapshot.document_id,
        [{"line": 1, "column": 4, "title": "Canvas · Item", "tooltip": "Item"}],
        expected_version=snapshot.version,
    )

    command = editor.commands[-1]
    assert command["type"] == "setNavigationLinks"
    assert command["document"]["documentVersion"] == snapshot.version
    assert command["links"] == [{"line": 1, "column": 4, "title": "Canvas · Item", "tooltip": "Item"}]

    with pytest.raises(ValueError, match="grouped by start line"):
        host.set_navigation_links(
            snapshot.document_id,
            [
                {"line": 1, "column": 1, "title": "Canvas · One", "tooltip": "One"},
                {"line": 1, "column": 4, "title": "Canvas · Two", "tooltip": "Two"},
            ],
            expected_version=snapshot.version,
        )
    with pytest.raises(ValueError, match="changed before"):
        host.set_navigation_links(snapshot.document_id, [], expected_version=snapshot.version + 1)


def test_monaco_host_switches_tabs_and_publishes_diff(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    editor = _FakeMonacoEditor()
    store = DocumentStore()
    host = MonacoEditorHost(editor=editor, document_store=store)

    first = host.set_text("first", file_path="first.py", clean=True)
    second = host.set_text("second", file_path="second.py", clean=True)
    restored = host.activate_document(first.document_id)
    preview = host.show_diff(
        original_text="first",
        modified_text="changed",
        file_path="first.py",
    )
    after_diff = host.close_diff()

    assert [item.document_id for item in host.documents()] == [
        first.document_id,
        second.document_id,
    ]
    assert restored.document_id == first.document_id
    assert preview.language == "python"
    assert after_diff.document_id == first.document_id
    assert any(command["type"] == "showDiff" for command in editor.commands)
    assert any(command["type"] == "closeDiff" for command in editor.commands)


def test_monaco_host_reveals_a_dirty_unicode_range_in_an_open_inactive_document(
    monkeypatch,
):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    editor = _FakeMonacoEditor()
    store = DocumentStore()
    host = MonacoEditorHost(editor=editor, document_store=store)
    first = host.set_text("alpha\r\nкириллица 😀", file_path="first.py", clean=False)
    second = host.set_text("other", file_path="second.py", clean=True)

    request_id = host.reveal_range(
        first.document_id,
        2,
        11,
        2,
        13,
        expected_version=first.version,
    )

    command = editor.commands[-1]
    request = command["request"]
    assert command["type"] == "revealRange"
    assert request["requestId"] == request_id
    assert request["documentId"] == first.document_id
    assert request["uri"] == first.uri
    assert request["generation"] == host.bridge.document_binding(first.document_id)["generation"]
    assert request["version"] == first.version
    assert request["startColumn"] == 11  # UTF-16 column after the Cyrillic text.
    assert store.document_snapshot(first.document_id).dirty is True
    assert store.snapshot().document_id == second.document_id


@pytest.mark.parametrize(
    ("start_line", "start_column", "end_line", "end_column"),
    [
        (0, 1, 1, 1),
        (1, 2, 1, 1),
        (1, 1, 1, 4),
    ],
)
def test_monaco_host_rejects_stale_or_out_of_range_reveal_requests(
    monkeypatch,
    start_line,
    start_column,
    end_line,
    end_column,
):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    host = MonacoEditorHost(editor=_FakeMonacoEditor(), document_store=DocumentStore())
    snapshot = host.set_text("😀", clean=True)

    with pytest.raises(ValueError):
        host.reveal_range(
            snapshot.document_id,
            start_line,
            start_column,
            end_line,
            end_column,
            expected_version=snapshot.version,
        )
    with pytest.raises(ValueError, match="changed"):
        host.reveal_range(
            snapshot.document_id,
            1,
            1,
            1,
            1,
            expected_version=snapshot.version + 1,
        )


def test_monaco_host_notifies_lsp_only_after_dirty_close_is_confirmed(monkeypatch):
    monkeypatch.setattr(MonacoEditorHost, "is_available", classmethod(lambda cls: True))
    store = DocumentStore()
    snapshot = store.open_document("draft", file_path="draft.py", clean=False)
    external_lsp = _FakeExternalLspController()
    host = MonacoEditorHost(
        editor=_FakeMonacoEditor(),
        document_store=store,
        external_lsp_controller=external_lsp,
    )

    with pytest.raises(DirtyDocumentError):
        host.close_document(snapshot.document_id)

    assert external_lsp.closed_uris == []

    host.close_document(snapshot.document_id, discard_dirty=True)

    assert external_lsp.closed_uris == [snapshot.uri]
