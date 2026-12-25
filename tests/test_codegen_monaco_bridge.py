from pathlib import Path
import shutil
import uuid

import pytest

from ide_interaction.codegen.editor_documents import DocumentStore
from ide_interaction.codegen.editor_host import (
    MONACO_EDITOR_CONTRACT_VERSION,
    MONACO_EMBEDDED_LANGUAGE_WORKERS,
    MonacoBridge,
    MonacoEditorConfiguration,
    MonacoLanguageServiceRegistry,
)


def _make_workspace_temp_dir(prefix: str) -> Path:
    root = Path.cwd() / ".tmp" / f"{prefix}{uuid.uuid4().hex}"
    root.mkdir(parents=True, exist_ok=True)
    return root


def test_monaco_bridge_builds_open_document_command():
    root = _make_workspace_temp_dir("monaco-bridge-open-")
    store = DocumentStore()
    try:
        target = root / "demo.py"
        snapshot = store.open_document("print('ok')", file_path=target)
        bridge = MonacoBridge(document_store=store)

        command = bridge.open_document_command(snapshot)

        assert command["type"] == "openDocument"
        assert command["document"]["filePath"] == str(target.resolve())
        assert command["document"]["language"] == "python"
        assert command["document"]["text"] == "print('ok')"
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_monaco_bridge_builds_typed_configuration_command():
    bridge = MonacoBridge(document_store=DocumentStore())
    configuration = MonacoEditorConfiguration(
        theme="vs",
        font_size=14,
        tab_size=2,
    )

    command = bridge.configure_editor_command(
        configuration,
        MonacoLanguageServiceRegistry().capabilities(),
    )

    assert command["type"] == "configureEditor"
    assert command["contractVersion"] == MONACO_EDITOR_CONTRACT_VERSION
    assert command["configuration"]["theme"] == "vs"
    assert command["configuration"]["fontSize"] == 14
    assert command["configuration"]["tabSize"] == 2
    assert any(
        item["capabilityId"] == "monaco.typescript.worker"
        for item in command["languageServices"]
    )
    assert any(
        item["capabilityId"] == "screph.external_lsp"
        and item["mode"] == "unavailable"
        for item in command["languageServices"]
    )


def test_monaco_bridge_builds_python_owned_navigation_label_command():
    command = MonacoBridge.configure_navigation_command(
        show_linked_objects="Связанные объекты"
    )

    assert command == {
        "type": "configureNavigation",
        "labels": {"showLinkedObjects": "Связанные объекты"},
    }
    with pytest.raises(ValueError, match="non-empty"):
        MonacoBridge.configure_navigation_command(show_linked_objects=" ")


def test_monaco_bridge_binds_inline_navigation_links_to_current_publication():
    store = DocumentStore()
    snapshot = store.open_document("item = 1\n", clean=True)
    bridge = MonacoBridge(document_store=store)
    bridge.open_document_command(snapshot)

    command = bridge.set_navigation_links_command(
        snapshot,
        [{"line": 1, "column": 1, "title": "Canvas · Item", "tooltip": "Item"}],
    )

    assert command["type"] == "setNavigationLinks"
    assert command["document"] == bridge.document_binding(snapshot.document_id)
    assert command["links"][0]["line"] == 1


def test_monaco_bridge_handles_ready_and_document_changed():
    store = DocumentStore()
    initial = store.open_document("old", clean=True)
    bridge = MonacoBridge(document_store=store)
    published = bridge.open_document_command(initial)["document"]

    ready = bridge.handle_event(
        {
            "type": "ready",
            "payload": {
                "contractVersion": MONACO_EDITOR_CONTRACT_VERSION,
                "embeddedLanguageWorkers": sorted(
                    MONACO_EMBEDDED_LANGUAGE_WORKERS
                ),
            },
        }
    )
    changed = bridge.handle_event(
        {"type": "documentChanged", "payload": {**published, "text": "new text"}}
    )

    snapshot = store.snapshot()
    assert ready.kind == "ready"
    assert changed.kind == "documentChanged"
    assert bridge.is_ready is True
    assert set(bridge.frontend_language_workers) == set(
        MONACO_EMBEDDED_LANGUAGE_WORKERS
    )
    assert snapshot is not None
    assert snapshot.current_text == "new text"
    assert snapshot.dirty is True


def test_monaco_bridge_rejects_stale_frontend_contract():
    bridge = MonacoBridge(document_store=DocumentStore())

    with pytest.raises(ValueError, match="contract version"):
        bridge.handle_event(
            {
                "type": "ready",
                "payload": {
                    "contractVersion": 0,
                    "embeddedLanguageWorkers": [],
                },
            }
        )

    assert bridge.is_ready is False


def test_monaco_bridge_tracks_configuration_ack_and_rejection():
    bridge = MonacoBridge(document_store=DocumentStore())

    applied = bridge.handle_event(
        {
            "type": "configurationApplied",
            "payload": {
                "contractVersion": MONACO_EDITOR_CONTRACT_VERSION,
                "configuration": {"theme": "vs-dark", "fontSize": 13},
            },
        }
    )

    assert applied.kind == "configurationApplied"
    assert bridge.applied_configuration == {
        "theme": "vs-dark",
        "fontSize": 13,
    }

    with pytest.raises(ValueError, match="rejected editor configuration"):
        bridge.handle_event(
            {
                "type": "configurationRejected",
                "payload": {"message": "invalid settings"},
            }
        )


def test_monaco_bridge_snapshot_cannot_declare_unsaved_bytes_clean():
    root = _make_workspace_temp_dir("monaco-bridge-snapshot-")
    store = DocumentStore()
    try:
        bridge = MonacoBridge(document_store=store)
        target = root / "script.py"
        published = bridge.open_document_command(store.open_document("", file_path=target))["document"]

        bridge.handle_event(
            {
                "type": "snapshot",
                "payload": {
                    **published,
                    "text": "print('ok')",
                    "filePath": str(target),
                    "clean": True,
                },
            }
        )

        snapshot = store.snapshot()
        assert snapshot is not None
        assert snapshot.file_path == str(target.resolve())
        assert snapshot.language == "python"
        assert snapshot.dirty is True
        assert snapshot.saved_text == ""
        assert not target.exists()
    finally:
        shutil.rmtree(root, ignore_errors=True)


def test_monaco_bridge_accepts_dirty_snapshot_contract():
    store = DocumentStore()
    bridge = MonacoBridge(document_store=store)
    published = bridge.open_document_command(store.open_document("saved"))["document"]

    bridge.handle_event(
        {
            "type": "snapshot",
            "payload": {
                **published,
                "text": "saved",
                "filePath": None,
                "dirty": False,
            },
        }
    )
    clean_snapshot = store.snapshot()

    bridge.handle_event(
        {
            "type": "snapshot",
            "payload": {
                **published,
                "text": "changed",
                "filePath": None,
                "dirty": True,
            },
        }
    )
    dirty_snapshot = store.snapshot()

    assert clean_snapshot is not None
    assert clean_snapshot.dirty is False
    assert clean_snapshot.saved_text == "saved"
    assert dirty_snapshot is not None
    assert dirty_snapshot.dirty is True
    assert dirty_snapshot.current_text == "changed"


def test_monaco_bridge_handles_selection_changed():
    store = DocumentStore()
    initial = store.open_document("abcdef", clean=True)
    bridge = MonacoBridge(document_store=store)
    published = bridge.open_document_command(initial)["document"]

    bridge.handle_event(
        {
            "type": "selectionChanged",
            "payload": {**published, "selectedText": "bcd", "start": 1, "end": 4},
        }
    )

    snapshot = store.snapshot()
    assert snapshot is not None
    assert snapshot.selection is not None
    assert snapshot.selection.selected_text == "bcd"
    assert snapshot.selection.start == 1
    assert snapshot.selection.end == 4


def test_monaco_bridge_accepts_only_latest_range_reveal_acknowledgement():
    store = DocumentStore()
    first = store.open_document("first", file_path="first.py", clean=True)
    second = store.open_document("second", file_path="second.py", clean=True)
    bridge = MonacoBridge(document_store=store)
    bridge.open_document_command(first)
    bridge.open_document_command(second)

    first_request = bridge.reveal_range_command(
        first,
        request_id=1,
        start_line=1,
        start_column=1,
        end_line=1,
        end_column=2,
        focus=True,
    )["request"]
    second_request = bridge.reveal_range_command(
        second,
        request_id=2,
        start_line=1,
        start_column=1,
        end_line=1,
        end_column=2,
        focus=True,
    )["request"]

    assert bridge.handle_event({"type": "rangeRevealed", "payload": {**first_request, "success": True}}) is None
    acknowledged = bridge.handle_event(
        {"type": "rangeRevealed", "payload": {**second_request, "success": True}}
    )

    assert acknowledged is not None
    assert acknowledged.kind == "rangeRevealed"
    assert store.snapshot().document_id == second.document_id


def test_monaco_bridge_rejects_closed_or_stale_range_reveal_acknowledgement():
    store = DocumentStore()
    snapshot = store.open_document("one", clean=True)
    bridge = MonacoBridge(document_store=store)
    bridge.open_document_command(snapshot)
    request = bridge.reveal_range_command(
        snapshot,
        request_id=1,
        start_line=1,
        start_column=1,
        end_line=1,
        end_column=2,
        focus=True,
    )["request"]
    bridge.close_document_command(document_id=snapshot.document_id, next_document=None)

    assert bridge.handle_event(
        {"type": "rangeRevealed", "payload": {**request, "success": True}}
    ) is None


def test_monaco_bridge_ignores_reveal_ack_after_target_text_changes():
    store = DocumentStore()
    first = store.open_document("first", file_path="first.py", clean=True)
    second = store.open_document("second", file_path="second.py", clean=True)
    bridge = MonacoBridge(document_store=store)
    published_first = bridge.open_document_command(first)["document"]
    bridge.open_document_command(second)
    request = bridge.reveal_range_command(
        first,
        request_id=1,
        start_line=1,
        start_column=1,
        end_line=1,
        end_column=2,
        focus=True,
    )["request"]

    bridge.handle_event(
        {
            "type": "documentChanged",
            "payload": {**published_first, "text": "first changed"},
        }
    )

    assert bridge.handle_event(
        {"type": "rangeRevealed", "payload": {**request, "success": True}}
    ) is None
    assert store.snapshot().document_id == second.document_id


def test_monaco_bridge_ignores_reveal_ack_after_target_save_as():
    store = DocumentStore()
    first = store.open_document("first", file_path="first.py", clean=True)
    second = store.open_document("second", file_path="second.py", clean=True)
    bridge = MonacoBridge(document_store=store)
    bridge.open_document_command(first)
    bridge.open_document_command(second)
    request = bridge.reveal_range_command(
        first,
        request_id=1,
        start_line=1,
        start_column=1,
        end_line=1,
        end_column=2,
        focus=True,
    )["request"]

    store.activate_document(first.document_id)
    saved_as = store.mark_active_clean(file_path="renamed.py", text="first")
    bridge.saved_document_action(first.document_id, saved_as)
    store.activate_document(second.document_id)

    assert bridge.handle_event(
        {"type": "rangeRevealed", "payload": {**request, "success": True}}
    ) is None
    assert store.snapshot().document_id == second.document_id


def test_monaco_bridge_failed_reveal_does_not_change_active_document():
    store = DocumentStore()
    first = store.open_document("first", file_path="first.py", clean=True)
    second = store.open_document("second", file_path="second.py", clean=True)
    bridge = MonacoBridge(document_store=store)
    bridge.open_document_command(first)
    bridge.open_document_command(second)
    request = bridge.reveal_range_command(
        first,
        request_id=1,
        start_line=1,
        start_column=1,
        end_line=1,
        end_column=2,
        focus=True,
    )["request"]

    acknowledged = bridge.handle_event(
        {
            "type": "rangeRevealed",
            "payload": {**request, "success": False, "error": "range unavailable"},
        }
    )

    assert acknowledged is not None
    assert acknowledged.kind == "rangeRevealed"
    assert store.snapshot().document_id == second.document_id


def test_monaco_bridge_accepts_bound_domain_navigation_event():
    store = DocumentStore()
    snapshot = store.open_document("one", clean=True)
    bridge = MonacoBridge(document_store=store)
    document = bridge.open_document_command(snapshot)["document"]

    event = bridge.handle_event(
        {
            "type": "domainNavigationRequested",
            "payload": {
                **document,
                "line": 1,
                "column": 1,
            },
        }
    )

    assert event is not None
    assert event.kind == "domainNavigationRequested"


def test_monaco_bridge_accepts_only_boolean_inline_domain_navigation_flag():
    store = DocumentStore()
    snapshot = store.open_document("one", clean=True)
    bridge = MonacoBridge(document_store=store)
    document = bridge.open_document_command(snapshot)["document"]

    accepted = bridge.handle_event(
        {"type": "domainNavigationRequested", "payload": {**document, "line": 1, "column": 1, "inline": True}}
    )
    rejected = bridge.handle_event(
        {"type": "domainNavigationRequested", "payload": {**document, "line": 1, "column": 1, "inline": "true"}}
    )

    assert accepted is not None
    assert rejected is None


def test_monaco_bridge_rejects_event_without_type():
    bridge = MonacoBridge(document_store=DocumentStore())

    with pytest.raises(ValueError):
        bridge.handle_event({"payload": {}})


def test_monaco_bridge_builds_diagnostics_and_decorations_commands():
    bridge = MonacoBridge(document_store=DocumentStore())
    uri = "file:///demo.py"

    diagnostics = bridge.set_diagnostics_command(
        uri=uri,
        diagnostics=[{"message": "error", "startLineNumber": 1}],
    )
    decorations = bridge.set_decorations_command(
        uri=uri,
        decorations=[{"range": [1, 1, 1, 5], "className": "changed"}],
    )

    assert diagnostics["type"] == "setDiagnostics"
    assert diagnostics["uri"] == uri
    assert diagnostics["owner"] == "screph-codegen"
    assert decorations["type"] == "setDecorations"
    assert decorations["decorations"][0]["className"] == "changed"


def test_monaco_bridge_builds_close_and_diff_commands():
    store = DocumentStore()
    active = store.open_document("active", clean=True)
    preview = store.open_diff_preview(
        original_text="before",
        modified_text="after",
        file_path="demo.py",
        title="Preview",
    )
    bridge = MonacoBridge(document_store=store)

    close_document = bridge.close_document_command(
        document_id=active.document_id,
        next_document=active,
    )
    show_diff = bridge.show_diff_command(preview)
    close_diff = bridge.close_diff_command(active)

    assert close_document["type"] == "closeDocument"
    assert close_document["nextDocument"]["documentId"] == active.document_id
    assert show_diff["type"] == "showDiff"
    assert show_diff["preview"]["originalText"] == "before"
    assert show_diff["preview"]["modifiedText"] == "after"
    assert close_diff["type"] == "closeDiff"


def test_monaco_assets_exist():
    root = (
        Path(__file__).resolve().parents[1]
        / "ide_interaction"
        / "codegen"
        / "editor_host"
        / "monaco_assets"
    )

    assert (root / "README.md").exists()
    if not (root / "index.html").exists():
        pytest.skip("the editor is not built; see monaco_frontend/README.md")
    assert (root / "assets").exists()
