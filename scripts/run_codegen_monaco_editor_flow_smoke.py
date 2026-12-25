from __future__ import annotations

import json
import os
import sys
import uuid
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))


def main(argv: list[str] | None = None) -> int:
    _args = list(argv or sys.argv[1:])

    from ide_interaction.codegen.editor_documents import DocumentStore
    from ide_interaction.codegen.editor_host import MonacoEditorHost
    from ide_interaction.codegen.editor_host.monaco_widget import monaco_runtime_assets_ready

    class MonacoEditorWidget:
        def __init__(self) -> None:
            self.commands: list[dict[str, object]] = []
            self.qt_bridge = None

        def dispatch_command(self, command: dict[str, object]) -> None:
            self.commands.append(dict(command or {}))

        def set_qt_bridge(self, qt_bridge) -> None:
            self.qt_bridge = qt_bridge

    MonacoEditorHost.is_available = classmethod(lambda cls: True)  # type: ignore[method-assign]
    editor = MonacoEditorWidget()
    store = DocumentStore()
    host = MonacoEditorHost(editor=editor, document_store=store)
    temp_root = PROJECT_ROOT / ".tmp"
    temp_root.mkdir(parents=True, exist_ok=True)
    temp_dir = temp_root / f"screph-monaco-flow-{uuid.uuid4().hex}"
    temp_dir.mkdir(parents=True, exist_ok=True)

    target = temp_dir / "flow.py"
    host.set_text("print('flow')\n", file_path=target, clean=True)
    published = next(command["document"] for command in reversed(editor.commands) if command["type"] == "openDocument")
    host.qt_bridge.postEvent(
        json.dumps(
            {
                "type": "documentChanged",
                "payload": {**published, "text": "print('changed')\n"},
            }
        )
    )
    host.bind_file(target, text="print('changed')\n")
    published = next(command["document"] for command in reversed(editor.commands) if command["type"] == "openDocument")
    host.qt_bridge.postEvent(
        json.dumps(
            {
                "type": "selectionChanged",
                "payload": {**published, "selectedText": "print", "start": 0, "end": 5},
            }
        )
    )
    snapshot = store.snapshot()
    payload = {
        "requested": True,
        "preload_available": True,
        "runtime_ready": monaco_runtime_assets_ready(),
        "host_type": type(host).__name__,
        "editor_type": type(editor).__name__,
        "current_text": snapshot.current_text if snapshot is not None else "",
        "file_path": str(snapshot.file_path or "") if snapshot is not None else "",
        "dirty": bool(snapshot.dirty) if snapshot is not None else False,
        "selected_text": host.capture_selection(),
        "dispatched_command_count": len(editor.commands),
    }

    print(json.dumps(payload, ensure_ascii=False))

    if payload["editor_type"] != "MonacoEditorWidget":
        return 2
    if payload["host_type"] != "MonacoEditorHost":
        return 3
    if payload["dirty"]:
        return 4
    if payload["selected_text"] != "print":
        return 5
    return 0


if __name__ == "__main__":
    code = int(main())
    try:
        sys.stdout.flush()
        sys.stderr.flush()
    finally:
        os._exit(code)
